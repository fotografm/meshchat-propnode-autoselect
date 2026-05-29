#!/usr/bin/env python3
import json, base64, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

try:
    import msgpack
except ImportError:
    print("msgpack not found - activate venv first"); sys.exit(1)

MESHCHAT_URL = "http://localhost:8000"
MIN_HOPS = 2
MAX_STALE_DAYS = 7
# Don't switch away from a still-fresh current node unless a strictly closer one exists.
CURRENT_NODE_STALE_HOURS = 3
# LXMF address to notify (this node's own address)
NOTIFY_HASH = "9845aed67ab981c008f6c387aa2e97b9"


def get(path):
    return json.loads(urllib.request.urlopen(MESHCHAT_URL + path).read())


def patch(path, data):
    req = urllib.request.Request(
        MESHCHAT_URL + path,
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
        method="PATCH"
    )
    return json.loads(urllib.request.urlopen(req).read())


def post(path, data):
    req = urllib.request.Request(
        MESHCHAT_URL + path,
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    return json.loads(urllib.request.urlopen(req).read())


def notify(msg):
    try:
        post("/api/v1/lxmf-messages/send", {
            "lxmf_message": {
                "destination_hash": NOTIFY_HASH,
                "content": msg,
            }
        })
    except Exception as e:
        print("notify failed: " + str(e))


def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print("[" + ts + "] " + msg)


ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

announces = get("/api/v1/announces").get("announces", [])
pnodes = [a for a in announces if a.get("aspect") == "lxmf.propagation"]
current = get("/api/v1/config")["config"]["lxmf_preferred_propagation_node_destination_hash"]

stale_cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_STALE_DAYS)
current_node_stale_cutoff = datetime.now(timezone.utc) - timedelta(hours=CURRENT_NODE_STALE_HOURS)

candidates = []
for a in pnodes:
    hops = a.get("hops") or 99
    if hops < MIN_HOPS:
        continue
    updated_str = a.get("updated_at", "")
    updated_dt = None
    try:
        updated_dt = datetime.fromisoformat(updated_str.replace("Z", "+00:00"))
        if updated_dt.tzinfo is None:
            updated_dt = updated_dt.replace(tzinfo=timezone.utc)
        if updated_dt < stale_cutoff:
            continue
    except Exception:
        pass
    try:
        decoded = msgpack.unpackb(base64.b64decode(a["app_data"]))
        if decoded[2]:
            candidates.append({
                "hash": a["destination_hash"],
                "hops": hops,
                "updated": updated_str,
                "updated_dt": updated_dt,
            })
    except Exception:
        pass

if not candidates:
    msg = "[PropNode] " + ts + " | No enabled propagation nodes found. Current node unchanged: " + str(current) + " | DB nodes: " + str(len(pnodes))
    log(msg)
    notify(msg)
    sys.exit(0)

# Sort: fewest hops first, then most recently announced within same hop count
candidates.sort(key=lambda x: x["updated"], reverse=True)
candidates.sort(key=lambda x: x["hops"])
best = candidates[0]

# Check if the current node is still healthy (announced within CURRENT_NODE_STALE_HOURS)
current_entry = next((c for c in candidates if c["hash"] == current), None)
current_still_fresh = (
    current_entry is not None
    and current_entry["updated_dt"] is not None
    and current_entry["updated_dt"] >= current_node_stale_cutoff
)

if best["hash"] == current:
    msg = "[PropNode] " + ts + " | Current node is still the best: " + best["hash"] + " (" + str(best["hops"]) + " hops) | Candidates: " + str(len(candidates))
    log(msg)
    notify(msg)
    sys.exit(0)

# Stick with the current node if it's still fresh and the best isn't strictly fewer hops
if current_still_fresh and current_entry["hops"] <= best["hops"]:
    msg = ("[PropNode] " + ts + " | Keeping current node (still fresh): " + current + " (" + str(current_entry["hops"]) + " hops)"
           + " | Best available: " + best["hash"] + " (" + str(best["hops"]) + " hops)"
           + " | Candidates: " + str(len(candidates)))
    log(msg)
    notify(msg)
    sys.exit(0)

reason = "went stale (no announce in " + str(CURRENT_NODE_STALE_HOURS) + "h)" if not current_still_fresh else "better hops (" + str(best["hops"]) + " vs " + str(current_entry["hops"] if current_entry else "?") + ")"
patch("/api/v1/config", {"lxmf_preferred_propagation_node_destination_hash": best["hash"]})
msg = ("[PropNode] " + ts + " | Switched to: " + best["hash"] + " (" + str(best["hops"]) + " hops)"
       + " | Was: " + str(current) + " (" + reason + ")"
       + " | Candidates: " + str(len(candidates)))
log(msg)
time.sleep(5)
notify(msg)

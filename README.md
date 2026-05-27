# meshchat-propnode-autoselect

Automatically selects the best LXMF propagation node for a [MeshChat](https://github.com/liamcottle/reticulum-meshchat) instance, runs hourly via a systemd timer, and sends you an LXMF message each run to report what it did.

## Background

MeshChat communicates over the [Reticulum](https://reticulum.network/) mesh network using the LXMF (Lightweight Extensible Message Format) protocol. When a direct path to a recipient is not available, messages are submitted to an **LXMF propagation node** — a store-and-forward relay that holds messages until the recipient syncs.

MeshChat lets you configure a single preferred propagation node. If that node goes offline, messages queue up undelivered until you manually switch to another. This script automates that selection, choosing the best available node every hour and falling back gracefully when the current one disappears.

## How it works

Each run the script:

1. **Fetches all known propagation node announces** from MeshChat's local REST API (`/api/v1/announces`). These are stored by Reticulum as peers announce themselves across the mesh.

2. **Filters candidates** to only those that are:
   - At least `MIN_HOPS` (default: 2) hops away — nodes at 1 hop or fewer are typically on the same local network and may not have wide mesh connectivity
   - Have announced within `MAX_STALE_DAYS` (default: 7 days)
   - Have propagation enabled (decoded from their msgpack `app_data` field — `decoded[2] == True`)

3. **Ranks candidates** by fewest hops first, then most recently announced within the same hop count.

4. **Applies hysteresis** before switching:
   - If the current node is still in the candidate list *and* announced within `CURRENT_NODE_STALE_HOURS` (default: 3 hours), it is kept — even if a different node ranks slightly better by recency. This prevents constant hourly churn as different nodes happen to announce at different times.
   - The only reasons to switch are: the current node has gone stale (likely offline), or a node with strictly fewer hops is available.

5. **Switches the preferred node** via a PATCH to `/api/v1/config` if a switch is warranted.

6. **Sends an LXMF message** to the configured `NOTIFY_HASH` address (typically the node's own address, so the message appears in your own inbox) reporting what happened — switched, kept, or no candidates found.

### Selection decision tree

```
Any enabled candidates within MAX_STALE_DAYS?
  No  → notify "no candidates", exit (no change)
  Yes → rank by hops asc, then updated_at desc

Best candidate == current node?
  Yes → notify "current node is still the best", exit

Current node still announced within CURRENT_NODE_STALE_HOURS?
  Yes, and current hops <= best hops → notify "keeping current node (still fresh)", exit
  No, or best has strictly fewer hops → switch to best, notify with reason
```

## Files

| File | Purpose |
|---|---|
| `auto_propagation_node.py` | The selector script |
| `auto-propnode.service` | Systemd oneshot service that runs the script |
| `auto-propnode.timer` | Systemd timer that fires the service every hour (and 2 min after boot) |

## Requirements

- Python 3.10+
- `msgpack` Python package (used to decode propagation node `app_data`)
- MeshChat running and accessible at `http://localhost:8000`
- The Python environment that has `msgpack` installed (e.g. the MeshChat virtualenv)

## Installation

### 1. Copy the script

```bash
cp auto_propagation_node.py ~/auto_propagation_node.py
```

### 2. Configure constants

Edit the top of `auto_propagation_node.py`:

```python
MESHCHAT_URL = "http://localhost:8000"  # MeshChat API base URL
MIN_HOPS = 2                            # Ignore nodes closer than this
MAX_STALE_DAYS = 7                      # Ignore nodes that haven't announced in this many days
CURRENT_NODE_STALE_HOURS = 3           # Switch away from current node if it hasn't announced in this long
NOTIFY_HASH = "9845aed67ab981c008f6c387aa2e97b9"  # LXMF address to notify (set to your own)
```

To find your own LXMF address hash:
```bash
curl -s http://localhost:8000/api/v1/config | python3 -c \
  'import json,sys; print(json.load(sys.stdin)["config"]["lxmf_address_hash"])'
```

### 3. Install systemd units

Edit `auto-propnode.service` to match your username and Python path:

```ini
[Service]
User=your_username
ExecStart=/path/to/your/venv/bin/python /home/your_username/auto_propagation_node.py
```

Then install and enable:

```bash
sudo cp auto-propnode.service auto-propnode.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now auto-propnode.timer
```

Check it's running:

```bash
systemctl status auto-propnode.timer
journalctl -u auto-propnode.service -n 20
```

### 4. Test manually

```bash
/path/to/venv/bin/python ~/auto_propagation_node.py
```

You should see a log line and receive an LXMF message in MeshChat within a few seconds.

## Example log output

```
[2026-05-27 08:21:39] [PropNode] Current node is still the best: 15b14a32... (2 hops) | Candidates: 744
[2026-05-27 09:21:50] [PropNode] Keeping current node (still fresh): 15b14a32... (2 hops) | Best available: 383c8351... (2 hops) | Candidates: 743
[2026-05-27 12:21:52] [PropNode] Switched to: bfbc8405... (2 hops) | Was: 15b14a32... (went stale (no announce in 3h)) | Candidates: 745
```

## Notes

- The script uses only Python standard library plus `msgpack` — no other dependencies.
- It talks to MeshChat's REST API over localhost; no direct Reticulum or LXMF library calls are made.
- If MeshChat is not running, the script will fail with a connection error and systemd will log it. The timer will retry at the next scheduled interval.
- Propagation node `app_data` is a msgpack-encoded list; index `[2]` is the boolean flag indicating whether the node has propagation enabled. This is an LXMF internal convention and may change with future LXMF versions.

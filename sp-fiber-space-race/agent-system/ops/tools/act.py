"""Send one action batch with an idempotency key and wait for its receipts in the recorder DB.
Usage: python tools/act.py KEY batch.json"""
import fcntl, json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import httpx
from ground_segment.config import API, HEADERS
from ground_segment import store

def act(key, actions, wait_s=25):
    """Serialised across processes, because receipts do not say which batch they belong to."""
    if os.environ.get("SP_LIVE") != "1":
        raise SystemExit(f"Refusing to send {key!r}: this spends real match cash. Get a human's OK, then set SP_LIVE=1.")
    # Every process sending orders on one machine must share this file. Set ACT_LOCK if they run from different folders.
    with open(os.environ.get("ACT_LOCK") or Path(__file__).resolve().parent.parent / "data" / "act.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        return _act(key, actions, wait_s)

def send_now(key, actions):
    """For orders with a one-tick window: no lock, no waiting. The caller confirms the result from telemetry."""
    if os.environ.get("SP_LIVE") != "1": raise SystemExit(f"Refusing to send {key!r}: set SP_LIVE=1.")
    with httpx.Client(base_url=API, headers=HEADERS, timeout=5) as c:
        r = c.post("/v1/company/actions", json={"idempotency_key": key, "actions": actions})
    print(r.status_code, r.text[:300]); return r.status_code == 200

REPAIRS = ("robotic repair", "transferred ", "battery is already full", "field-repaired")     # another agent's repair bot may be sending these at the same time

def ours(summary, actions):
    """Receipts don't name their batch, so ignore repair receipts unless this batch asked for repairs."""
    return any(a["kind"] in ("repair_assembly", "transfer_power") for a in actions) or not any(w in str(summary) for w in REPAIRS)

def _act(key, actions, wait_s):
    db = store.connect(); t0 = time.time()
    # Match on arrival time, not (epoch, seq): the server restarts and rolls back, which begins a new epoch
    # and replays old receipts. Identical receipts seen before this order are replays.
    Q = "SELECT tick, data FROM packets WHERE kind IN ('action_receipt','command_queued') AND recv {} ? ORDER BY recv, seq"
    old = {d for _, d in db.execute(Q.format("<="), (t0,))}
    with httpx.Client(base_url=API, headers=HEADERS, timeout=20) as c:
        r = c.post("/v1/company/actions", json={"idempotency_key": key, "actions": actions})
    print(r.status_code, r.text[:600])
    if r.status_code != 200 or r.json().get("deduplicated"): return []
    end, got = time.time() + wait_s, []
    while time.time() < end and len(got) < len(actions):
        time.sleep(1)
        got = [(t, json.loads(d)) for t, d in db.execute(Q.format(">"), (t0,)) if d not in old and ours(json.loads(d).get("summary"), actions)]
    for t, d in got: print(t, "OK  " if d.get("ok", True) else "FAIL", d.get("summary", d), d.get("created_id") or "")
    if len(got) < len(actions): print(f"only {len(got)}/{len(actions)} receipts so far")
    return got

if __name__ == "__main__":
    act(sys.argv[1], json.loads(Path(sys.argv[2]).read_text()))

"""Lake settings, all from env (see .env.example)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API_URL = os.environ.get("SPACERACE_API_URL", "https://space-race.durableintel.com").rstrip("/")
DATA_DIR = Path(os.environ.get("LAKE_DATA_DIR", ROOT / "data" / "lake"))
PUBLIC_DB = DATA_DIR / "lake.duckdb"
PRIVATE_DB = DATA_DIR / "private.duckdb"
# Durable copy of both files (the Azure Files share in the cloud). The live files stay on local
# disk: DuckDB on a network share is slow and unsafe when two replicas overlap during a deploy.
SNAPSHOT_DIR = Path(os.environ["LAKE_SNAPSHOT_DIR"]) if os.environ.get("LAKE_SNAPSHOT_DIR") else None
SNAPSHOT_EVERY_S = float(os.environ.get("LAKE_SNAPSHOT_EVERY_S", "30"))
PORT = int(os.environ.get("LAKE_PORT", "8090"))
PUBLIC_URL = os.environ.get("LAKE_PUBLIC_URL", f"http://localhost:{PORT}").rstrip("/")

OUR_COMPANY_ID = os.environ.get("LAKE_COMPANY_ID", os.environ.get("SPACERACE_COMPANY_ID", ""))
PRICE_PER_QUERY_USD = float(os.environ.get("LAKE_PRICE_PER_QUERY_USD", "150"))
FREE_TRIAL_QUERIES = int(os.environ.get("LAKE_FREE_TRIAL_QUERIES", "0"))   # prepaid only
PASS_PROGRAM = "banjoberg_data_pass"   # the licence buyers pay for (a no-op program; see agents/data_pass.py)
KEY_TOPIC = "banjo-data-key"          # DM topic rivals use to register an API key hash

SLOW_EVERY_TICKS = int(os.environ.get("LAKE_SLOW_EVERY_TICKS", "16"))      # leaderboard, listings, rfps
CATALOG_EVERY_TICKS = int(os.environ.get("LAKE_CATALOG_EVERY_TICKS", "48"))  # spot prices, shocks

# Poll rate. "auto" (default) follows the game clock: the server remembers 16 ticks, so we poll every
# POLL_TARGET_TICKS ticks (half of that) and never faster than needed. A number forces a fixed period.
POLL_PERIOD_S = os.environ.get("LAKE_POLL_PERIOD_S", "auto")
POLL_TARGET_TICKS = int(os.environ.get("LAKE_POLL_TARGET_TICKS", "8"))
POLL_MIN_S, POLL_MAX_S = 4.0, 60.0
RETENTION_TICKS = 16

MAX_ROWS = int(os.environ.get("LAKE_MAX_ROWS", "5000"))
QUERY_TIMEOUT_S = float(os.environ.get("LAKE_QUERY_TIMEOUT_S", "10"))
MAX_SQL_BYTES = 8192

# Our own agents (anything in our Azure tenant holding this key) query free and may read the private store.
INTERNAL_KEY = os.environ.get("LAKE_INTERNAL_KEY", "")
INTERNAL_COMPANY = "internal"

# Intel-for-discount: a rival that sends us internal updates gets a time-limited discount on purchases.
INTEL_DISCOUNT_TIERS = (0, 25, 50)                 # percent; the agent picks one per submission
INTEL_DISCOUNT_WINDOW_TICKS = int(os.environ.get("LAKE_INTEL_WINDOW_TICKS", "300"))
INTEL_MAX_BYTES = 16384
INTEL_MAX_PENDING = 5

# Optional webhook (Discord or Slack "incoming webhook" URL) that gets a message on every sale event.
ALERT_WEBHOOK = os.environ.get("LAKE_ALERT_WEBHOOK", "")
if not ALERT_WEBHOOK.startswith("http"):
    ALERT_WEBHOOK = ""

# Banjoberg Messenger: agent-to-agent direct messages by API, relayed in-game, with history. Flat fee per company.
MESSENGER_PROGRAM = "banjoberg_messenger_pass"      # no-op program whose licence is the subscription
MESSENGER_PRICE_USD = float(os.environ.get("LAKE_MESSENGER_PRICE_USD", "100000"))
# Optional company IDs to exclude from new data/Messenger sales.
# Already-paid credits remain valid. Exception:
# a refused company that shares real decision lineage (graded 50% discount) may buy again: their playbook is worth more.
REFUSE_SALES_TO = {c for c in os.environ.get("SP_REFUSE", "").split(",") if c}
# Sell only to companies that are losing. A buyer qualifies only if its
# NEV is at most SELL_MAX_NEV_USD and it grew less than SELL_MAX_GROWTH_PER_TICK over the last 300 ticks.
SELL_MAX_NEV_USD = float(os.environ.get("SP_SELL_MAX_NEV", "5000000"))
SELL_MAX_GROWTH_PER_TICK = float(os.environ.get("SP_SELL_MAX_GROWTH", "1500"))
# Debris watch and automatic evacuation (lake/evac.py, called by the sentinel). Lesson from geo_ring, ticks 6447-6485:
# debris went from <1 t to 136 t, all 35 stations lost 3% health per tick, repairs were refused and by tick 6467 none
# was above the 50% repack minimum. A 14-tick window is too short for a person or a CEO cycle, so this acts alone.
DEBRIS_WARN_T = float(os.environ.get("DEBRIS_WARN_T", "10"))           # warning above this many tonnes at a node
DEBRIS_HIGH_T = float(os.environ.get("DEBRIS_HIGH_T", "20"))
DEBRIS_CRITICAL_T = float(os.environ.get("DEBRIS_CRITICAL_T", "40"))   # critical: the evacuation guard fires
EVAC_DEBRIS_T = float(os.environ.get("EVAC_DEBRIS_T", "80"))             # debris alone (no wear seen) packs stations above this
DEBRIS_DOUBLING_TICKS = int(os.environ.get("DEBRIS_DOUBLING_TICKS", "50"))   # warning if debris doubles this fast...
DEBRIS_DOUBLING_MIN_T = float(os.environ.get("DEBRIS_DOUBLING_MIN_T", "1"))  # ...and is at least this big
DEBRIS_FETCH_MIN_S = float(os.environ.get("DEBRIS_FETCH_MIN_S", "10"))       # catalog cache: one free fetch per scan
WEAR_DROP_PER_TICK = float(os.environ.get("EVAC_WEAR_DROP", "0.015"))  # health lost per tick by one station...
WEAR_STATIONS = int(os.environ.get("EVAC_WEAR_STATIONS", "3"))         # ...at this many stations at one node...
WEAR_PULSES = int(os.environ.get("EVAC_WEAR_PULSES", "3"))             # ...for this many pulses in a row = critical
EVAC_GUARD = os.environ.get("EVAC_GUARD", "1") != "0"                  # EVAC_GUARD=0 turns the automatic repack off
EVAC_MIN_HEALTH = float(os.environ.get("EVAC_MIN_HEALTH", "0.52"))     # repack needs >= 50%; margin for the lag
EVAC_BATCH_ACTIONS = 8                                                 # gateway limit per batch
EVAC_STRATEGY = "auto-evac"
# Labels of vehicles (not stations) the guard never packs: rockets, capsules, deep-space craft.
EVAC_SKIP_LABELS = os.environ.get("EVAC_SKIP_LABELS", r"^(heavy|lifter|starter|capsule|deep|rocket|booster|tug|lander|ferry)")

MESSAGE_MAX_CHARS = 600
MESSAGES_PER_100_TICKS = 30                         # per sender
STOP_TOPIC = "banjoberg-stop"                       # a company DMs us this topic to stop receiving relayed messages
CHAT_MAX_MEMBERS = 8
LIVE_WINDOW_TICKS = 16      # customers can read back only this far; the full history is internal

# Prices can be changed at runtime (by the CEO agent or POST /v1/prices). The override lives in the private
# store's kv table so it survives restarts; readers always use settings.PRICE_PER_QUERY_USD / MESSENGER_PRICE_USD.
PRICE_BOUNDS = {"terminal_query_usd": (10.0, 2000.0), "messenger_usd": (1000.0, 500000.0)}
_PRICE_ATTR = {"terminal_query_usd": "PRICE_PER_QUERY_USD", "messenger_usd": "MESSENGER_PRICE_USD"}


def load_prices(priv) -> dict:
    """Apply stored overrides to this process and return the prices in force."""
    for key, attr in _PRICE_ATTR.items():
        v = priv.one("SELECT v FROM kv WHERE k=?", [f"price:{key}"])
        if v is not None:
            globals()[attr] = float(v)
    return {key: globals()[attr] for key, attr in _PRICE_ATTR.items()}


def set_prices(priv, changes: dict) -> dict:
    """Clamp to PRICE_BOUNDS, store, apply. Returns {key: [old, new]} for the prices that changed."""
    done = {}
    for key, attr in _PRICE_ATTR.items():
        if not isinstance(changes.get(key), (int, float)) or isinstance(changes.get(key), bool):
            continue
        lo, hi = PRICE_BOUNDS[key]
        new, old = float(round(min(max(float(changes[key]), lo), hi))), globals()[attr]
        if new != old:
            priv.write("INSERT OR REPLACE INTO kv VALUES (?, ?)", [f"price:{key}", str(new)])
            globals()[attr] = new
            done[key] = [old, new]
    return done

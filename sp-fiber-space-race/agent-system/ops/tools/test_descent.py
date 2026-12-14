"""One landing test on the official stand ($2,000). Usage: test_descent.py FILE body payload_t fuel_fraction seed"""
import json, os, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
import httpx
from ground_segment.config import API, HEADERS
if os.environ.get("SP_LIVE") != "1": raise SystemExit("Refusing: costs match cash. Set SP_LIVE=1.")
f, body, p, ff, seed = sys.argv[1:]
r = httpx.post(API + "/v1/company/test-stand/flight", headers=HEADERS, timeout=90, json={"blueprint_id": "Banjo-Heavy-A", "phase": "powered_descent",
    "script": Path(f).read_text(), "body_node_id": body, "payload_mass_t": float(p), "fuel_fraction": float(ff), "dispersion_seed": int(seed)})
d = r.json(); tel = d.pop("telemetry", []) or []; d.pop("booster_telemetry", None)
print(r.status_code, json.dumps(d)[:1500])
keys = [k for k in ("t", "alt_m", "v_radial_ms", "v_rel_tangential_ms", "v_tangential_ms", "speed_ms", "throttle", "mass_t", "fuel_t") if tel and k in tel[0]]
print(len(tel), list(tel[0]) if tel else "")
for x in tel[:4] + tel[4:-4:max(1, len(tel) // 14)] + tel[-4:]: print({k: round(x[k], 2) for k in keys})

"""Test flight code on the official stand ($2,000 a run), then upload it only if every run reaches orbit.
Usage: python ops/tools/upload_flight.py FILE NAME BLUEPRINT payload_t[,payload_t]"""
import json, os, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
import httpx
from ground_segment.config import API, HEADERS
from tools.act import act
from tools.mission import ok

def main(path, name, bp, loads):
    if os.environ.get("SP_LIVE") != "1": raise SystemExit("Refusing: the stand costs match cash. Set SP_LIVE=1.")
    src = Path(path).read_text()
    for i, p in enumerate(loads):
        with httpx.Client(base_url=API, headers=HEADERS, timeout=90) as c:
            r = c.post("/v1/company/test-stand/flight", json={"blueprint_id": bp, "phase": "ascent", "script": src, "payload_mass_t": p,
                "spaceport_id": "earth_uchinoura", "launch_azimuth_deg": 46.55, "fuel_fraction": 1.0, "dispersion_seed": 11 + i, "wind_shear_ms": 15.0})
        d = r.json(); print(p, "t:", r.status_code, json.dumps({k: v for k, v in d.items() if not isinstance(v, (list, dict))})[:900])
        good = r.status_code == 200 and d.get("outcome") == "success"
        if not good: raise SystemExit("test not clearly passed, nothing uploaded")
    ok(act(f"upload-{name}", [{"kind": "upload_flight_software", "phase": "ascent", "name": name, "source": src}]), 1, "upload")

if __name__ == "__main__": main(sys.argv[1], sys.argv[2], sys.argv[3], [float(x) for x in sys.argv[4].split(",")])

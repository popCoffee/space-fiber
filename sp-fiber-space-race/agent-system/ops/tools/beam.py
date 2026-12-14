"""Fly power-beaming stations to leo_return: python ops/tools/beam.py ROCKET_N FIRST_LABEL_N COUNT [kit:label,...already built kits to add]
Earth only builds designs with ONE transmitter (Beam-O1: 7.8 t, about $101,000). Keep the total under 51 t, so at most six."""
import os, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.clean_orbit import check, up, wait
from tools.mission import ok, pulse

def main(n, first, count, extra=()):
    check(540_000 + 105_000 * count)
    new = [(f"beam-kit-{k}", f"beam-{k}") for k in range(first, first + count)]
    ok(act(f"beam-{n}-kits", [{"kind": "build_assembly", "blueprint_id": "Beam-O1", "node_id": "earth_uchinoura", "packed": True, "label": k} for k, _ in new], 20), count, "kits")
    kits = new + list(extra)
    up(n, [k for k, _ in kits], {})
    ok(act(f"beam-{n}-deploy", [{"kind": "deploy_kit", "kit_id": k, "label": l} for k, l in kits], 25), len(kits), "deploy")
    s = []
    for _, l in kits:
        wait(l, "leo_return", 60)
        s += [{"kind": "bind_site_autonomy", "assembly_id": l, "program_id": "ken_beam_v1"}, {"kind": "set_policy", "assembly_id": l, "enabled": True, "duty_cycle": 1.5, "priority": 1}]
    ok(act(f"beam-{n}-start", s + [{"kind": "scrap_assembly", "assembly_id": f"heavy-{n}"}], 30), len(s) + 1, "start")
    print("BEAMING", len(kits), "stations at tick", pulse()[0], flush=True)

if __name__ == "__main__":
    if os.environ.get("SP_LIVE") != "1": raise SystemExit("Refusing: live orders. Set SP_LIVE=1.")
    a = sys.argv[1:]; main(a[0], int(a[1]), int(a[2]), [tuple(x.split(":")) for x in a[3].split(",")] if len(a) > 3 else ())

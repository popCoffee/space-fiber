"""Text NEV report for agents: `uv run python -m dashboard.report`.

Reads the running dashboard (http://127.0.0.1:8090/api/state). If it isn't
running, does one direct poll of the free endpoints instead (no history, so
trend numbers will be missing).
"""
from __future__ import annotations

import json
import sys
import urllib.request

from dashboard.advisor import analyze


def fetch(port: int = 8090) -> dict:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=3) as r:
            return json.load(r)
    except OSError:
        from dashboard.collector import Collector
        col = Collector()
        col.poll_once()
        s = col.snapshot()
        out = analyze(s)
        out.update({"changes": s.get("changes", [])[-15:][::-1], "decisions": s.get("decisions", [])[-15:][::-1],
                    "board": (s.get("board") or [])[:5], "events": (s.get("events") or [])[-10:][::-1]})
        return out


def money(v) -> str:
    return "–" if v is None else f"${v:,.0f}"


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8090
    s = fetch(port)
    m = s["metrics"]
    w = m.get("windows") or {}
    print(f"tick {m['tick']}  rank #{m.get('rank')}/{m.get('n_companies')}  NEV {money(m['nev'])}  cash {money(m['cash'])}"
          f"  debt {money(m.get('debt'))}  DSN fees {money(m.get('dsn_cost'))}")
    print(f"15:00 in {m['ticks_to_deadline']} ticks; match end in {m['ticks_to_end']} ticks")
    for k in ("1m", "5m", "15m"):
        x = w.get(k) or {}
        print(f"  {k:>3}: NEV {money(x.get('nev_rate'))}/t  revenue {money(x.get('rev_rate'))}/t  spend {money(x.get('spend_rate'))}/t")
    print("stations by orbit:", m.get("stations_by_node"))
    if m.get("shocks"):
        print("shocks:", [(x.get("kind"), x.get("end_tick")) for x in m["shocks"]])
    mc = (s.get("market") or {}).get("marginal", {}).get("compute_cluster") or {}
    la = s.get("launch") or {}
    if mc:
        print(f"compute ${mc.get('price_now', 0):.0f}/PFLOP, our share {100 * mc.get('our_share', 0):.0f}%, "
              f"next kit +{money(mc.get('delta_rev_per_tick'))}/t, cash payback {la.get('cash_payback_ticks') or 0:.0f} t")
    print("\nRECOMMENDATIONS")
    for r in s.get("recommendations") or []:
        print(f"  [{r['level']}] {r['title']}\n      {r['detail']}")
    print("\nRECENT CHANGES")
    for c in (s.get("changes") or [])[:10]:
        print(f"  {c['tick']} {c['kind']}: {c['text']}")
    unhealthy = [a for a in s.get("assemblies") or [] if (a.get("health") or 1) < 0.85 or a.get("thermal") != "ok"]
    if unhealthy:
        print("\nASSETS NEEDING ATTENTION")
        for a in unhealthy:
            print(f"  {a['label']} @ {a['node']}: health {a['health']}, {a.get('temp_k')} K ({a['thermal']}), "
                  f"trend {a.get('health_slope')}")


if __name__ == "__main__":
    main()

import math
import sqlite3

from astro.kepler import solve_kepler
from astro.lambert import lambert
from astro.launch import inclination
from ground import db
from gnc.lint_vm import lint, load_controller
from gnc.twin import simulate


def test_kepler_roundtrip():
    for e in (0.0, 0.1, 0.7):
        for M in (0.1, 1.0, 3.0):
            E = solve_kepler(M, e)
            assert abs(E - e * math.sin(E) - M) < 1e-10


def test_lambert_circular_quarter_orbit():
    mu, r = 398600.4418, 7000.0
    v = math.sqrt(mu / r)
    T = 2 * math.pi * math.sqrt(r**3 / mu)
    v1, _ = lambert((r, 0, 0), (0, r, 0), T / 4, mu)
    assert abs(v1[1] - v) < 1e-3 and abs(v1[0]) < 1e-3


def test_inclination_formula():
    assert abs(inclination(31.251, 90.0) - 31.251) < 1e-6


def test_lint_rejects_banned():
    bad = "def step(telem, mem):\n    x = None\n    if x is None:\n        return {}\n    return [i for i in range(3)]\n"
    errs = lint(bad)
    assert any("== None" in e for e in errs) and any("comprehension" in e for e in errs)


def test_ascent_v1_reaches_orbit():
    step, _ = load_controller("gnc/flight_sw/ascent_v1.py")
    r = simulate(step, az=46.55)
    assert r.outcome == "success", r.diagnostic
    assert r.peri_m >= 145_000


def test_db_dedup(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    p = {"seq": 5, "tick": 1, "kind": "event", "data": {"severity": "info", "category": "x", "message": "m"}}
    assert db.store_packet(conn, 0, p) is True
    assert db.store_packet(conn, 0, p) is False
    assert db.get_cursor(conn) == (0, 5)


def test_interplanetary_burn_includes_escape_from_earth():
    """A probe leaving low orbit must at least reach escape speed (about 3.2 km/s more than orbital speed)."""
    from astro.lambert import transfer_dv
    for dst, tick, days in (("low_mars_orbit", 3485, 200), ("nea_ryugu", 3985, 470)):
        r = transfer_dv("leo_return", dst, tick, days * 24)
        assert 3.15 < r["dv_depart_kms"] < 5 and 4 < r["dv_total_kms"] < 7

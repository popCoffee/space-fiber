"""Vehicle models for the local twin, derived from PHYSICS_SPEC §3 dry-mass floor."""
from __future__ import annotations

import math
from dataclasses import dataclass

PROP = {  # base vac Isp, tank_mass_frac
    "kerolox": (342.0, 0.042),
    "methalox": (378.0, 0.048),
    "hydrolox": (455.0, 0.075),
}


@dataclass
class Stage:
    name: str
    propellant: str
    prop_t: float
    n_engines: int
    f_vac_kn: float  # per engine
    eps: float
    reusable: bool = False

    @property
    def isp_vac(self) -> float:
        eps_norm = min(1.0, max(0.0, math.log(self.eps / 8.0) / math.log(15.0)))
        return PROP[self.propellant][0] * (0.91 + 0.13 * eps_norm)

    @property
    def dry_t(self) -> float:
        f_total = self.n_engines * self.f_vac_kn
        m_eng = max(f_total / 1150.0, 0.08 * self.n_engines)
        m_reu = min(4.5, 0.6 + 0.012 * self.prop_t) if self.reusable else 0.0
        return max(0.6, self.prop_t * PROP[self.propellant][1] + m_eng + 0.004 * (self.eps - 8) + m_reu + 0.45)

    def eta_p(self, p_amb: float) -> float:
        loss = min(0.72, max(0.0, (p_amb / 101325.0) * (0.045 + 0.0072 * self.eps)))
        return max(0.20, 1.0 - loss)


@dataclass
class Vehicle:
    blueprint_id: str
    stages: list[Stage]
    fairing_d_m: float = 4.8
    fairing_l_m: float = 12.5
    max_q_pa: float = 52_000.0
    payload_t: float = 0.0


# Starter Lifter Mk-I (bp_starter_lifter_mk1), from /quickstart.
STARTER_LIFTER = Vehicle(
    "bp_starter_lifter_mk1",
    [
        Stage("Booster-S1", "methalox", 410.0, 9, 890.0, 16.0, reusable=True),
        Stage("Upper-S2", "hydrolox", 110.0, 2, 580.0, 78.0),
    ],
)

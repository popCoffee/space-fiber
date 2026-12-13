# Physics review of today's flights

**Reviewer: physics lead. December 12, around 1:20 PM Pacific.** This review covers the ascent program `flight/ascent_v1.py`, the station keepers `flight/station_fdir_v1.py` and `v6`, and the runbook `groundseg/mission.py` on `feat/controller`. The evidence is the server's own `flight_playback`, `event` and `action_receipt` packets saved by the recorder. Lines marked `djdj` are not yet verified.

## Ascent and orbit: sound

| Flight | Orbit (km) | Δv used | Max-Q | Peak g |
| --- | --- | --- | --- | --- |
| Starter Lifter Mk-I | 179 × 221 | 9.54 km/s | 19.4 kPa | 4.7 |
| atlantis-heavy-1 | 156 × 413 | 9.40 km/s | 28.7 kPa | 4.5 |
| atlantis-heavy-2 | 158 × 430 | 9.40 km/s | 29.5 kPa | 4.5 |

- **Δv** is inside the real-world range of 9.3–10 km/s to low Earth orbit.
- **Azimuth:** 137.3° from latitude −23.86° gives cos i = 0.9145 × 0.6782, so i = 51.7°. The server needed only a 4 m/s plane change to reach the 51.6° node.
- **Max-Q** stays far under the 52 kPa design limit, so the throttle-down at 72% of the limit never engages. A faster pitch-over could save a little gravity loss. Changing a qualified ascent during the match is not worth the risk.
- **The guidance is physically sound.** The booster limits angle of attack using air-relative velocity. The upper stage holds a vertical-speed profile using inertial velocity and the centripetal term v²/r. It cuts the engine when periapsis passes 152 km.
- `djdj` Both heavies were accepted at `leo_return` with a periapsis near 156 km. Confirm the sim does not decay low orbits after arrival.
- Neither booster was recovered. The organizers quote a 62% stage-one saving for `booster_landing`. That is worth pursuing only if launches continue.

## The loss: after arrival, not during the flight

The Starter Lifter's spent stage stayed in orbit with no keeper bound:

| Tick | Event |
| --- | --- |
| 2602 | Reached `leo_return` |
| 2604 | Cryogenic tank self-pressurizing, 315 kPa |
| 2607 | Coolant loop A leaking, 32 kPa per tick |
| 2630, 2657 | Radiation upsets in avionics memory |
| **2677** | **Thermal runaway at 403.6 K (limit 395 K). Avionics destroyed.** |

A wreck counts at 0.05× in net economic value, against 1.10× for an active asset. Keeper v6 handles all three warnings: it vents, isolates the leaking loop and scrubs the memory errors. At tick 2804 every remaining asset showed health 0.99–1.0 at 265–315 K.

## Judgements

1. **Blocking: bind a keeper to everything that stays in orbit, on arrival.** `groundseg/mission.py` still uploads and binds `station_fdir_v1`. Switch it to v6 before the next launch, and cover spent stages too.
2. **Guard v6 venting before any depot or tanker.** It dumps all oxygen and hydrogen above 240 kPa ullage. That is right for a spent stage. It is wrong for stored propellant, which counts toward net economic value.
3. **Repairs in orbit should now be possible.** A repair at tick 2673 failed for lack of a fabricator, shipyard or rover at the node. Shipyard `joabin-1` has been there since tick 2734. `djdj` Test one repair.
4. **Insurance pays off only above roughly 18% loss probability** (8% premium ÷ 45% payout). With keepers bound, thermal loss should be rare. The rate of debris strikes is the open question.
5. **Low priority:** v6 sets compute to zero in eclipse even with charged batteries. It trades a little revenue for thermal and power safety.

## How to use this

Treat the server's flight and event packets as the ground truth for physics claims. The local twin passed 150 of 150 ascents and the real ascents also succeeded, but the twin does not model what happens after arrival. Add an on-orbit soak test to the twin or the autonomy test stand before the next new asset type flies.

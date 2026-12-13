# Lessons from space settlement competitions

**For the operator, strategy and demo.** This page distils our team's guide to real-world space settlement competitions into what helps us today. Those competitions judge settlement designs and business plans over years. Space Race scores net economic value at match end, so use these lessons as a judging lens and a story for the demo, not as a build list. Lines marked `djdj` need checking.

## The competitions

| Competition | Who runs it | What it judges |
| --- | --- | --- |
| Martine Rothblatt Space Settlement in Our Lifetime Business Plan Competition | National Space Society (NSS), annual | Complete business plans that advance commerce and settlement off Earth. The 2026 winner was a "Lunar Economy Simulation". |
| Space Settlement Design Competitions (SSDC) and Global Future Space Scholars Meet (GFSSM) | High-school industry simulation | Teams act as aerospace contractors answering a long request for proposals |
| Gerard K. O'Neill Space Settlement Contest | NSS, since 1994 (formerly with NASA Ames) | Permanent free-space orbiting settlements, not surface bases |
| Orbital Space Settlement Design project | NSS, five-year initiative | Engineering design of the first rotating settlement in cislunar space |

## Lesson 1: show judges what design judges look for

The design competitions score four things. Each has a direct counterpart in our demo.

| Criterion | What to show at the 3 PM walkthrough |
| --- | --- |
| Thoroughness | The whole loop: recorded state, decision, receipt and measured change in value |
| Rationality: scientific and engineering plausibility | The [physics review](physics-review.md): Δv, inclination from azimuth and max-Q margin, all taken from the server's flight records |
| Systematic problem-solving | The single writer, idempotent orders, the keeper added after our first loss, and recovery without duplicates |
| Economy and resource efficiency | Revenue per dollar launched, leaks avoided (polling, test stands, credit) and reinvestment above a cash floor |

## Lesson 2: tell it as a business plan

The business-plan competition rewards a credible path from capital to revenue. Our pitch fits that shape. Starting capital becomes orbital hardware. That hardware earns from orbital compute and beamed energy, and the earnings are reinvested under explicit limits. The 2026 winner simulated a lunar economy, which is what our swarm runs live.

## Lesson 3: the contest scenarios map onto the sim

| Scenario | Theme | Counterpart in Space Race |
| --- | --- | --- |
| Galileo (2027) | Europa base making liquid oxygen and hydrogen from subsurface ocean water | The Europa node and the water-ice electrolysis recipe (8:1 oxygen to hydrogen) |
| Demeter (2026) | Asteroid-belt city for mining, precision processing, trade and resupply | Main-belt nodes such as Vesta, Ceres and Psyche, and the rare-metals demand |
| Vulcan (2025) | Industrial city in Mars orbit with solar or small-reactor power and closed-loop life support | Low Mars orbit, reactor modules and beamed energy |
| O'Neill contest | Free-space orbital settlements rather than surface bases | Our orbital hub at `leo_return`. Orbital assets avoid landing risk, and next steps are the cislunar nodes (EML-1, EML-4 shipyard). |

`djdj` Outer-system builds like Galileo or Demeter take long transfers. Check whether one can pay back in the remaining match ticks before committing cash. Cislunar expansion is the plausible next step. Deep-space bases are the pitch, not the plan.

## Lesson 4: free space first

O'Neill's central argument is that free-space settlements beat planetary surfaces: continuous sunlight, no gravity well to climb out of, and materials delivered from low-gravity sources. In the sim that favours orbital stations, depots and shipyards, which count at 1.10× in net economic value while active, over surface bases that need landing, site autonomy and dust and thermal management.

## Further reading

Gerard K. O'Neill, *The High Frontier: Human Colonies in Space*. T. A. Heppenheimer, *Colonies in Space*. NSS, *A Dream Renewed: Space Settlement in the 21st Century*. The NSS Space Settlement Library and the SSDC curriculum guides cover vehicle sizing, cost estimation and orbital mechanics.

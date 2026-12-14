"""Decision lineage: why something was done, what it produced, and how it ended up.

Three layers, all in the private store and all queryable with SQL:

1. `decisions`       who decided what, and why (POST /v1/decisions, or lineage.record()).
2. `decision_links`  the action receipts each decision produced (matched by tick window + action kind).
3. the entity graph  every id the game mentions (asm-, kit-, flt-, ...) and which ids appear together,
                     so a kit can be followed to the assembly it became, the rocket that flew it,
                     the orbit that flight reached and the money each step cost.

Views and macros (see LINEAGE_SCHEMA): receipts, flights, finance, events, entity_mentions,
entity_edges, lineage_of(id), trace(id), decision_trace, decision_outcomes, decision_lineage(id).
"""
from __future__ import annotations

import json
import re

from .store import Store

ID = r"(?:asm|kit|flt|gnc|edge|bp|lst|msg|qcmd|cmd|ord|p2p|rfp|con)-[0-9]+"

LINEAGE_SCHEMA = rf"""
CREATE SEQUENCE IF NOT EXISTS decision_seq;
CREATE TABLE IF NOT EXISTS decisions (
  id BIGINT PRIMARY KEY DEFAULT nextval('decision_seq'),
  tick BIGINT NOT NULL,              -- sim tick when the decision was recorded
  actor VARCHAR NOT NULL,            -- which agent, daemon or person decided
  decision VARCHAR NOT NULL,         -- what was decided, in one line
  rationale VARCHAR,                 -- why
  action_kinds VARCHAR[],            -- action kinds submitted because of it, in order
  entity_ids VARCHAR[],              -- ids it targeted, if known (asm-..., kit-...)
  inputs JSON,                       -- the evidence it was based on
  expected JSON,                     -- what the decider expected to happen
  parent_id BIGINT,                  -- the earlier decision this one follows from
  linked BOOLEAN DEFAULT false,
  created_at TIMESTAMP DEFAULT now()
);
CREATE TABLE IF NOT EXISTS decision_links (
  decision_id BIGINT NOT NULL, stream_epoch BIGINT NOT NULL, seq BIGINT NOT NULL, how VARCHAR,
  PRIMARY KEY (stream_epoch, seq)
);
-- Our own leaderboard row per sample (the public lake has everyone's; this copy lets private SQL join it).
CREATE TABLE IF NOT EXISTS own_score (
  tick BIGINT PRIMARY KEY, rank INTEGER, net_economic_value DOUBLE, cash DOUBLE, fleet_value DOUBLE,
  infrastructure_value DOUBLE, inventory_value DOUBLE, orbital_compute_revenue_usd DOUBLE,
  dsn_downlink_cost DOUBLE, score JSON
);

-- Lineage other companies sent us for a discount (their decisions and reasons). UNVERIFIED claims.
CREATE TABLE IF NOT EXISTS rival_decisions (
  intel_id BIGINT NOT NULL, company_id VARCHAR NOT NULL, tick BIGINT, decision VARCHAR, rationale VARCHAR,
  entity_ids VARCHAR[], outcome VARCHAR, detail JSON
);

CREATE OR REPLACE VIEW receipts AS
  SELECT stream_epoch, seq, tick, CAST(data->>'ok' AS BOOLEAN) AS ok, data->>'summary' AS summary,
         data->>'created_id' AS created_id,
         TRY_CAST(replace(nullif(regexp_extract(data->>'summary', '\$([0-9][0-9,]*(?:\.[0-9]+)?)', 1), ''), ',', '') AS DOUBLE) AS cost_usd
  FROM company_packets WHERE kind = 'action_receipt';

CREATE OR REPLACE VIEW flights AS
  SELECT stream_epoch, seq, tick, data->>'id' AS flight_id, data->>'assembly_id' AS assembly_id,
         data->>'assembly_label' AS label, data->>'phase' AS phase, data->>'outcome' AS outcome,
         data->>'from_node' AS from_node,
         CAST(data->>'achieved_apoapsis_m' AS DOUBLE) / 1000 AS apoapsis_km,
         CAST(data->>'achieved_periapsis_m' AS DOUBLE) / 1000 AS periapsis_km,
         CAST(data->>'delta_v_expended_ms' AS DOUBLE) AS delta_v_ms,
         CAST(data->>'flight_time_s' AS DOUBLE) AS flight_time_s,
         CAST(data->>'propellant_used_t' AS DOUBLE) AS propellant_used_t,
         CAST(data->>'peak_q_pa' AS DOUBLE) AS peak_q_pa, CAST(data->>'peak_g_load' AS DOUBLE) AS peak_g,
         CAST(data->>'booster_recovered' AS BOOLEAN) AS booster_recovered, data->>'diagnostic' AS diagnostic
  FROM company_packets WHERE kind = 'flight_playback';

CREATE OR REPLACE VIEW finance AS
  SELECT tick, cash, credit_debt, compute_revenue_usd, beamed_revenue_usd, assemblies,
         cash - lag(cash) OVER (ORDER BY tick) AS cash_delta,
         compute_revenue_usd - lag(compute_revenue_usd) OVER (ORDER BY tick) AS compute_revenue_delta
  FROM (SELECT tick, max(CAST(data->>'cash' AS DOUBLE)) AS cash, max(CAST(data->>'credit_debt' AS DOUBLE)) AS credit_debt,
               max(CAST(data->>'orbital_compute_revenue_usd' AS DOUBLE)) AS compute_revenue_usd,
               max(CAST(data->>'beamed_power_revenue_usd' AS DOUBLE)) AS beamed_revenue_usd,
               max(json_array_length(data->'assemblies')) AS assemblies
        FROM company_packets WHERE kind = 'telemetry_pulse' GROUP BY tick);

CREATE OR REPLACE VIEW events AS
  SELECT stream_epoch, seq, tick, data->>'severity' AS severity, data->>'category' AS category,
         data->>'message' AS message
  FROM company_packets WHERE kind = 'event';

-- Every game id mentioned by a receipt, flight or event.
CREATE OR REPLACE VIEW entity_mentions AS
  SELECT stream_epoch, seq, tick, kind, unnest(ids) AS entity_id FROM (
    SELECT stream_epoch, seq, tick, kind, list_distinct(regexp_extract_all(
      CASE kind WHEN 'action_receipt' THEN concat_ws(' ', data->>'summary', data->>'created_id', data->>'command_id')
                WHEN 'flight_playback' THEN concat_ws(' ', data->>'id', data->>'assembly_id', data->>'diagnostic')
                ELSE concat_ws(' ', data->>'message', data->>'id') END, '{ID}')) AS ids
    FROM company_packets WHERE kind IN ('action_receipt', 'flight_playback', 'event'));

-- Two ids in the same packet are related (a kit and the assembly it became, a rocket and its flight).
CREATE OR REPLACE VIEW entity_edges AS
  SELECT DISTINCT a.entity_id AS a, b.entity_id AS b, a.tick, a.seq
  FROM entity_mentions a JOIN entity_mentions b USING (stream_epoch, seq) WHERE a.entity_id <> b.entity_id;

-- Everything reachable from one id. Shared programs and blueprints (gnc-, edge-, bp-) are reported
-- but not walked through, otherwise one flight program would connect every rocket ever built.
CREATE OR REPLACE MACRO lineage_of(root) AS TABLE
  WITH RECURSIVE walk(entity_id, depth) AS (
    SELECT root, 0
    UNION
    SELECT e.b, w.depth + 1 FROM walk w JOIN entity_edges e ON e.a = w.entity_id
    WHERE w.depth < 6 AND (w.depth = 0 OR NOT regexp_matches(w.entity_id, '^(gnc|edge|bp)-'))
  )
  SELECT entity_id, min(depth) AS depth FROM walk GROUP BY 1;

-- The full story of one id: every packet that touches anything in its lineage, in order, with money and flight metrics.
CREATE OR REPLACE MACRO trace(root) AS TABLE
  SELECT DISTINCT p.tick, p.seq, p.kind,
         COALESCE(p.data->>'summary', p.data->>'diagnostic', p.data->>'message') AS what,
         CAST(p.data->>'ok' AS BOOLEAN) AS ok, r.cost_usd, f.outcome, f.apoapsis_km, f.periapsis_km, f.delta_v_ms,
         fin.cash AS cash_after
  FROM lineage_of(root) l
  JOIN entity_mentions m ON m.entity_id = l.entity_id
       AND (l.depth = 0 OR NOT regexp_matches(l.entity_id, '^(gnc|edge|bp)-'))
  JOIN company_packets p ON p.stream_epoch = m.stream_epoch AND p.seq = m.seq
  LEFT JOIN receipts r ON r.stream_epoch = p.stream_epoch AND r.seq = p.seq
  LEFT JOIN flights f ON f.stream_epoch = p.stream_epoch AND f.seq = p.seq
  LEFT JOIN finance fin ON fin.tick = p.tick
  ORDER BY p.seq;

-- Decision -> the receipts it produced.
CREATE OR REPLACE VIEW decision_trace AS
  SELECT d.id AS decision_id, d.tick AS decided_tick, d.actor, d.decision, d.rationale, d.parent_id,
         r.tick AS receipt_tick, r.seq, r.ok, r.summary, r.created_id, r.cost_usd, l.how
  FROM decisions d LEFT JOIN decision_links l ON l.decision_id = d.id
  LEFT JOIN receipts r ON r.stream_epoch = l.stream_epoch AND r.seq = l.seq;

-- Decision -> everything downstream of what it created or touched.
CREATE OR REPLACE MACRO decision_lineage(did) AS TABLE
  WITH roots AS (
    SELECT DISTINCT m.entity_id FROM decision_links l JOIN entity_mentions m USING (stream_epoch, seq)
    WHERE l.decision_id = did AND NOT regexp_matches(m.entity_id, '^(gnc|edge|bp)-')
    UNION SELECT unnest(entity_ids) FROM decisions WHERE id = did
  ), reach AS (
    SELECT DISTINCT e2.entity_id FROM roots r, LATERAL (SELECT entity_id FROM lineage_of(r.entity_id)) e2
  )
  SELECT DISTINCT p.tick, p.seq, p.kind,
         COALESCE(p.data->>'summary', p.data->>'diagnostic', p.data->>'message') AS what,
         CAST(p.data->>'ok' AS BOOLEAN) AS ok, r.cost_usd, f.outcome, f.apoapsis_km, f.periapsis_km, f.delta_v_ms,
         fin.cash AS cash_after
  FROM reach x JOIN entity_mentions m ON m.entity_id = x.entity_id AND NOT regexp_matches(x.entity_id, '^(gnc|edge|bp)-')
  JOIN company_packets p ON p.stream_epoch = m.stream_epoch AND p.seq = m.seq
  LEFT JOIN receipts r ON r.stream_epoch = p.stream_epoch AND r.seq = p.seq
  LEFT JOIN flights f ON f.stream_epoch = p.stream_epoch AND f.seq = p.seq
  LEFT JOIN finance fin ON fin.tick = p.tick
  WHERE p.tick >= (SELECT tick FROM decisions WHERE id = did)
  ORDER BY p.seq;

-- One row per decision: what it cost directly, and where the company stood then and now.
CREATE OR REPLACE VIEW decision_outcomes AS
  WITH direct AS (
    SELECT decision_id, count(seq) AS receipts, count(*) FILTER (WHERE ok = false) AS failed,
           COALESCE(sum(cost_usd), 0) AS direct_spend_usd, list(created_id) FILTER (WHERE created_id IS NOT NULL) AS created
    FROM decision_trace GROUP BY 1)
  SELECT d.id AS decision_id, d.tick, d.actor, d.decision, d.rationale, d.parent_id, d.expected,
         x.receipts, x.failed, x.direct_spend_usd, x.created,
         f0.cash AS cash_at_decision, f1.cash AS cash_latest,
         s0.net_economic_value AS nev_at_decision, s1.net_economic_value AS nev_latest, s0.rank AS rank_at_decision, s1.rank AS rank_latest
  FROM decisions d LEFT JOIN direct x ON x.decision_id = d.id
  LEFT JOIN finance f0 ON f0.tick = (SELECT max(tick) FROM finance WHERE tick <= d.tick)
  LEFT JOIN finance f1 ON f1.tick = (SELECT max(tick) FROM finance)
  LEFT JOIN own_score s0 ON s0.tick = (SELECT max(tick) FROM own_score WHERE tick <= d.tick)
  LEFT JOIN own_score s1 ON s1.tick = (SELECT max(tick) FROM own_score);
"""

# How each action kind shows up in a successful receipt's summary (lower-cased prefix/regex).
RECEIPT_PATTERNS = {
    "build_assembly": r"^(built|packed payload kit)", "deploy_kit": r"^deployed kit", "repack_assembly": r"^repack",
    "scrap_assembly": r"^scrapped", "repair_assembly": r"repair", "refuel_assembly": r"^refuel",
    "transfer_propellant": r"transfer", "dock_assemblies": r"dock", "undock_assembly": r"undock",
    "spot_trade": r"^(bought|sold)", "post_market_order": r"order", "cancel_market_order": r"cancel",
    "draw_credit": r"credit", "repay_credit": r"(repaid|credit)", "submit_rfp_bid": r"bid",
    "launch_transit": r"(launch|orbit|transit|scrub|hold|rud|queued for pass|departed|arriv)",
    "upload_flight_software": r"^compiled & uploaded", "upload_site_autonomy": r"^compiled & uploaded",
    "bind_flight_software": r"^bound", "bind_site_autonomy": r"^bound", "set_policy": r"^updated policy",
    "register_blueprint": r"(registered|blueprint)", "design_parametric_vehicle": r"^designed",
    "publish_service_listing": r"^published service listing", "cancel_listing": r"listing",
    "send_comms": r"^sent comms", "accept_p2p_contract": r"contract", "propose_p2p_contract": r"contract",
    "scan_surface_swathe": r"scan", "build_earth_pad": r"pad",
}
LINK_WINDOW_TICKS = 4


def record(priv: Store, tick: int, actor: str, decision: str, rationale: str | None = None, *,
           action_kinds: list[str] | None = None, entity_ids: list[str] | None = None, inputs=None,
           expected=None, parent_id: int | None = None) -> int:
    row = priv.write(
        "INSERT INTO decisions(tick, actor, decision, rationale, action_kinds, entity_ids, inputs, expected, parent_id) "
        "VALUES (?,?,?,?,?,?,?,?,?) RETURNING id",
        [int(tick), str(actor)[:80], str(decision)[:500], (rationale or None) and str(rationale)[:4000],
         [str(k) for k in (action_kinds or [])][:64], [str(e) for e in (entity_ids or [])][:64],
         json.dumps(inputs) if inputs is not None else None,
         json.dumps(expected) if expected is not None else None, parent_id]).fetchone()
    return int(row[0])


def link(priv: Store, now_tick: int) -> int:
    """Attach receipts to decisions whose window has closed. Returns how many links were written."""
    n = 0
    todo = priv.cursor().execute(
        "SELECT id, tick, action_kinds, entity_ids FROM decisions WHERE NOT linked AND tick + ? <= ? ORDER BY id",
        [LINK_WINDOW_TICKS, now_tick]).fetchall()
    for did, tick, kinds, ents in todo:
        free = priv.cursor().execute(
            "SELECT r.stream_epoch, r.seq, r.ok, lower(r.summary) FROM receipts r "
            "LEFT JOIN decision_links l ON l.stream_epoch = r.stream_epoch AND l.seq = r.seq "
            "WHERE l.seq IS NULL AND r.tick BETWEEN ? AND ? ORDER BY r.seq", [tick, tick + LINK_WINDOW_TICKS]).fetchall()
        taken: set[int] = set()
        for kind in kinds or []:
            pat = re.compile(RECEIPT_PATTERNS.get(kind, r"."))
            for i, (epoch, seq, ok, summary) in enumerate(free):
                if i in taken:
                    continue
                by_entity = any(e.lower() in (summary or "") for e in ents or [])
                if by_entity or pat.search(summary or "") or (ok is False and not ents):
                    priv.write("INSERT OR IGNORE INTO decision_links VALUES (?,?,?,?)",
                               [did, epoch, seq, "entity" if by_entity else ("kind" if ok is not False else "failed-in-window")])
                    taken.add(i)
                    n += 1
                    break
        priv.write("UPDATE decisions SET linked = true WHERE id = ?", [did])
    return n


def record_rival(priv: Store, intel_id: int, company_id: str, data) -> int:
    """Flatten a rival's lineage submission ({"decisions": [...]}) into rival_decisions."""
    items = data.get("decisions") if isinstance(data, dict) else data
    n = 0
    for d in (items if isinstance(items, list) else [])[:100]:
        if not isinstance(d, dict) or not (d.get("decision") or d.get("rationale")):
            continue
        tick = d.get("tick")
        priv.write("INSERT INTO rival_decisions VALUES (?,?,?,?,?,?,?,?)",
                   [intel_id, company_id, int(tick) if isinstance(tick, (int, float)) else None,
                    str(d.get("decision") or "")[:500], str(d.get("rationale") or d.get("why") or "")[:2000],
                    [str(e) for e in (d.get("entity_ids") or [])][:32], str(d.get("outcome") or "")[:500] or None,
                    json.dumps(d)])
        n += 1
    return n


def live_tick(http, fallback: int = 0) -> int:
    """The server's tick right now (free, unauthenticated). Decisions must be stamped with this, not with
    the last tick we happened to ingest, or their receipts fall outside the link window."""
    try:
        return int(http.get("/v1/health", timeout=4.0).json()["tick"])
    except Exception:
        return int(fallback)

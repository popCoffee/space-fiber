"""Durable Intelligence (Nenya staging) client with a usage log.

Standalone and optional. Nothing here sends game actions. Every HTTP call is
appended to data/durable_usage.jsonl with timing and status, never with the
token or request and response bodies.

Environment, from the process or the private .env file:
    DURABLE_API_URL    e.g. https://di.staging.nenya.durableintel.com
    DURABLE_API_TOKEN  bearer key issued by Durable staff

Usage:
    python -m groundseg.durable probe    # read-only check of routes and MCP tools
    python -m groundseg.durable report   # summarize the usage log

From code:
    from groundseg.durable import DurableClient
    d = DurableClient()
    if d.enabled:
        status, body = d.call("GET", "/v1/models", purpose="probe")
        tools = d.mcp("tools/list", purpose="probe")
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USAGE_LOG = ROOT / "data" / "durable_usage.jsonl"
ALLOWED_HOST_SUFFIX = ".durableintel.com"
# Routes that answered 401 rather than 404 to an unauthenticated probe on Dec 12.
KNOWN_GET_ROUTES = ("/v1/models", "/v1/usage", "/v1/agents", "/v1/swarms", "/v1/runs", "/v1/events")


def _load_env(url_key="DURABLE_API_URL", token_key="DURABLE_API_TOKEN"):
    values = {}
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, val = line.partition("=")
                values[key.strip()] = val.strip().strip('"').strip("'")
    url = os.environ.get(url_key) or values.get(url_key, "")
    token = os.environ.get(token_key) or values.get(token_key, "")
    return url.rstrip("/"), token


class DurableClient:
    service = "nenya"
    env_keys = ("DURABLE_API_URL", "DURABLE_API_TOKEN")

    def __init__(self, timeout=20.0, log_path=USAGE_LOG):
        self.base, self._token = _load_env(*self.env_keys)
        self.timeout = timeout
        self.log_path = Path(log_path)
        self._mcp_session = None
        self._mcp_id = 0
        parsed = urllib.parse.urlparse(self.base) if self.base else None
        self._host_ok = bool(
            parsed and parsed.scheme == "https" and (parsed.hostname or "").endswith(ALLOWED_HOST_SUFFIX)
        )

    @property
    def enabled(self):
        """True only with an https durableintel.com URL and a token."""
        return bool(self._host_ok and self._token)

    def _log(self, **row):
        row["at"] = round(time.time(), 3)
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a") as fh:
                fh.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError:
            pass

    def call(self, method, path, body=None, purpose="", headers=None, meta=None):
        """One HTTP call. Returns (status, parsed_json_or_text). Never raises on HTTP errors."""
        if not self._host_ok:
            raise RuntimeError("DURABLE_API_URL must be an https durableintel.com address")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Accept", "application/json, text/event-stream")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self._token:
            req.add_header("Authorization", "Bearer " + self._token)
        for key, val in (headers or {}).items():
            req.add_header(key, val)
        started = time.perf_counter()
        status, raw, err, resp_headers = 0, b"", None, {}
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                status, raw, resp_headers = resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            status, raw, resp_headers = exc.code, exc.read(), dict(exc.headers)
        except Exception as exc:  # network, timeout
            err = type(exc).__name__
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        parsed = _parse(raw)
        if err is None and status >= 400:
            err = _error_code(parsed) or "http_%d" % status
        row = {
            "service": self.service, "method": method, "path": path, "purpose": purpose, "status": status,
            "latency_ms": latency_ms, "req_bytes": len(data or b""), "resp_bytes": len(raw),
            "error": err, "request_id": resp_headers.get("x-request-id") or resp_headers.get("X-Request-Id"),
        }
        usage = parsed.get("usage") if isinstance(parsed, dict) else None
        if isinstance(usage, dict):
            row["usage"] = {k: v for k, v in usage.items() if isinstance(v, (int, float))}
        if meta:
            row["meta"] = meta
        self._log(**row)
        self._last_headers = resp_headers
        return status, parsed

    def mcp(self, rpc_method, params=None, purpose=""):
        """JSON-RPC call to the Durable MCP endpoint. Initializes the session on first use."""
        if self._mcp_session is None and rpc_method != "initialize":
            self.mcp("initialize", {
                "protocolVersion": "2025-03-26", "capabilities": {},
                "clientInfo": {"name": "new-atlantis-groundseg", "version": "1"},
            }, purpose="mcp-init")
        self._mcp_id += 1
        payload = {"jsonrpc": "2.0", "id": self._mcp_id, "method": rpc_method}
        if params is not None:
            payload["params"] = params
        headers = {"Mcp-Session-Id": self._mcp_session} if self._mcp_session else {}
        meta = {"rpc": rpc_method}
        if rpc_method == "tools/call" and params:
            meta["tool"] = params.get("name")
        status, parsed = self.call("POST", "/mcp", payload, purpose=purpose, headers=headers, meta=meta)
        if rpc_method == "initialize":
            hdrs = getattr(self, "_last_headers", {})
            self._mcp_session = hdrs.get("mcp-session-id") or hdrs.get("Mcp-Session-Id") or ""
        return status, parsed


# Space Race MCP tools that only read and are never metered.
SAFE_TOOLS = frozenset((
    "get_event_info", "get_company_whoami", "get_leaderboard", "get_rfps",
    "get_p2p_market", "get_orderbook", "get_submission", "get_catalog", "get_flight_computer_spec",
))


class SpaceRaceMCP(DurableClient):
    """Read-only view of the Durable-hosted Space Race MCP, using the team token.

    Refuses every tool outside SAFE_TOOLS, so it cannot send orders, run a paid
    qualification, spend telemetry quota or move the stream cursor. Writes stay
    with the single live controller.
    """
    service = "spacerace-mcp"
    env_keys = ("SPACERACE_API_URL", "SPACERACE_API_TOKEN")

    def tool(self, name, arguments=None, purpose=""):
        if name not in SAFE_TOOLS:
            raise PermissionError("%s is not a read-only tool" % name)
        status, parsed = self.mcp("tools/call", {"name": name, "arguments": arguments or {}}, purpose=purpose)
        result = parsed.get("result") if isinstance(parsed, dict) else None
        if isinstance(result, dict):
            if "structuredContent" in result:
                return status, result["structuredContent"]
            for item in result.get("content") or []:
                if item.get("type") == "text":
                    try:
                        return status, json.loads(item["text"])
                    except ValueError:
                        return status, item["text"]
        return status, parsed

    def mcp(self, rpc_method, params=None, purpose=""):
        if rpc_method == "tools/call" and (params or {}).get("name") not in SAFE_TOOLS:
            raise PermissionError("write and metered tools are blocked in this client")
        return super().mcp(rpc_method, params, purpose)


def _parse(raw):
    text = raw.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except ValueError:
        pass
    for line in text.splitlines():  # server-sent events framing
        if line.startswith("data:"):
            try:
                return json.loads(line[5:].strip())
            except ValueError:
                continue
    return text


def _error_code(parsed):
    if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
        return str(parsed["error"].get("code"))
    return None


def _shape(value, depth=0):
    """Describe a response without printing its values."""
    if isinstance(value, dict):
        if depth >= 2:
            return "{%d keys}" % len(value)
        return {k: _shape(v, depth + 1) for k, v in list(value.items())[:20]}
    if isinstance(value, list):
        return ["%d items" % len(value)] + ([_shape(value[0], depth + 1)] if value else [])
    return type(value).__name__


def probe():
    client = DurableClient()
    if not client.enabled:
        print("Durable is not configured. Set DURABLE_API_URL and DURABLE_API_TOKEN in the private .env file.")
        return 1
    for route in KNOWN_GET_ROUTES:
        status, body = client.call("GET", route, purpose="probe")
        print(route, status, json.dumps(_shape(body))[:400])
    status, body = client.mcp("tools/list", purpose="probe")
    tools = body.get("result", {}).get("tools", []) if isinstance(body, dict) else []
    print("/mcp tools/list", status)
    for tool in tools:
        print("  -", tool.get("name"), "|", (tool.get("description") or "").split("\n")[0][:110])
    return 0


def report(log_path=USAGE_LOG):
    path = Path(log_path)
    if not path.exists():
        print("No Durable calls logged yet.")
        return 0
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not rows:
        print("No Durable calls logged yet.")
        return 0
    lat = sorted(r["latency_ms"] for r in rows)
    errors = [r for r in rows if r.get("error")]
    print("calls %d | errors %d (%.0f%%) | span %.0f min" % (
        len(rows), len(errors), 100.0 * len(errors) / len(rows), (rows[-1]["at"] - rows[0]["at"]) / 60))
    print("latency ms  p50 %.0f  p95 %.0f  max %.0f" % (
        lat[len(lat) // 2], lat[min(len(lat) - 1, int(len(lat) * 0.95))], lat[-1]))
    groups = {}
    for r in rows:
        key = (r.get("purpose") or "-", r.get("service", "nenya") + " " + r["method"] + " " + r["path"], (r.get("meta") or {}).get("tool") or "")
        g = groups.setdefault(key, [0, 0, 0.0])
        g[0] += 1
        g[1] += 1 if r.get("error") else 0
        g[2] += r["latency_ms"]
    for (purpose, route, tool), (n, bad, total) in sorted(groups.items(), key=lambda kv: -kv[1][0]):
        print("  %4d  err %-3d avg %6.0f ms  %-14s %s %s" % (n, bad, total / n, purpose, route, tool))
    kinds = {}
    for r in errors:
        kinds[r["error"]] = kinds.get(r["error"], 0) + 1
    if kinds:
        print("errors:", kinds)
    return 0


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "report"
    sys.exit(probe() if command == "probe" else report())

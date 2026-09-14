#!/usr/bin/env python3
"""
Reusable MCP client for testing an IDIG-published MCP server.

Handles both auth models seen in practice:
  - Subscription (X-IBM-Client-Id / X-IBM-Client-Secret)
  - OAuth2 (Authorization: Bearer <token>)

Handles the session lifecycle (initialize -> Mcp-Session-Id ->
notifications/initialized -> tools/call), the required SSE Accept
header, and parses both plain-JSON and SSE-wrapped responses.

Usage as a library:

    from mcp_client import MCPSession

    # Subscription auth
    s = MCPSession(endpoint, client_id=..., client_secret=...)
    # OAuth2 auth
    s = MCPSession(endpoint, bearer_token=...)

    status, result = s.initialize()
    s.notify_initialized()
    status, result = s.list_tools()
    status, result = s.call_tool("some-tool-<hash>", {"arg": "value"})

    # Checking whether a call was denied — HTTP status alone is NOT
    # reliable; MCP-level rejections are often HTTP 200 + isError: true.
    if MCPSession.is_denied(result):
        ...

Usage as a CLI smoke test:

    python3 mcp_client.py --endpoint https://.../1.0/mcp \\
        --client-id <id> --client-secret <secret> \\
        --list-tools

    python3 mcp_client.py --endpoint https://.../1.0/mcp \\
        --bearer <token> \\
        --call-tool listtasks-<hash> --args '{"pageSize": 1}'
"""

import argparse
import json
import ssl
import sys
import time
import urllib.error
import urllib.request


def _ctx():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def parse_sse_or_json(raw):
    """Parse a response body that may be plain JSON or SSE-wrapped."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if "data:" in raw:
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                data_str = line[len("data:"):].strip()
                if not data_str:
                    continue
                try:
                    return json.loads(data_str)
                except json.JSONDecodeError:
                    continue
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


class MCPSession:
    def __init__(self, endpoint, client_id=None, client_secret=None,
                 bearer_token=None, timeout=20):
        self.endpoint = endpoint
        self.client_id = client_id
        self.client_secret = client_secret
        self.bearer_token = bearer_token
        self.timeout = timeout
        self.session_id = None
        self._id_counter = 0

    def _next_id(self):
        self._id_counter += 1
        return self._id_counter

    def _auth_headers(self, client_id=None, client_secret=None, bearer_token=None):
        """Build auth headers, allowing per-call overrides (for negative tests)."""
        headers = {}
        cid = client_id if client_id is not None else self.client_id
        csec = client_secret if client_secret is not None else self.client_secret
        tok = bearer_token if bearer_token is not None else self.bearer_token
        if cid is not None:
            headers["X-IBM-Client-Id"] = cid
        if csec is not None:
            headers["X-IBM-Client-Secret"] = csec
        if tok is not None:
            headers["Authorization"] = f"Bearer {tok}"
        return headers

    def raw_call(self, payload, session_id=None, extra_headers=None,
                 client_id=None, client_secret=None, bearer_token=None):
        """Low-level call, for negative-auth testing (bad/missing credentials)."""
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        headers.update(self._auth_headers(client_id, client_secret, bearer_token))
        sid = session_id if session_id is not None else self.session_id
        if sid:
            headers["Mcp-Session-Id"] = sid
        if extra_headers:
            headers.update(extra_headers)

        body = json.dumps(payload).encode()
        req = urllib.request.Request(self.endpoint, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=_ctx()) as resp:
                raw = resp.read().decode(errors="replace")
                return resp.status, dict(resp.getheaders()), raw
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")
            return e.code, dict(e.headers), raw
        except Exception as e:
            return None, {}, str(e)

    def initialize(self, retries=1, retry_delay=5):
        """
        Call `initialize`. Retries on connection failure/5xx to absorb
        scale-from-zero cold starts (see idig-diagnostics/references/
        rollout-health.md) — does NOT retry on 401/403/406, which are
        real rejections, not transient cold-start noise.
        """
        payload = {
            "jsonrpc": "2.0", "id": self._next_id(), "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "idig-diagnostics-client", "version": "1.0.0"},
            },
        }
        last = (None, None)
        for attempt in range(1, retries + 1):
            status, headers, raw = self.raw_call(payload)
            if status == 200:
                self.session_id = headers.get("mcp-session-id")
                return status, parse_sse_or_json(raw)
            if status in (401, 403, 406):
                return status, parse_sse_or_json(raw)  # real rejection, don't retry
            last = (status, raw)
            if attempt < retries:
                time.sleep(retry_delay)
        return last[0], parse_sse_or_json(last[1]) if last[1] else None

    def notify_initialized(self):
        payload = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        return self.raw_call(payload)

    def request(self, method, params=None):
        payload = {
            "jsonrpc": "2.0", "id": self._next_id(), "method": method,
            "params": params or {},
        }
        status, headers, raw = self.raw_call(payload)
        return status, parse_sse_or_json(raw)

    def list_tools(self):
        return self.request("tools/list")

    def call_tool(self, name, arguments=None):
        return self.request("tools/call", {"name": name, "arguments": arguments or {}})

    @staticmethod
    def is_denied(result):
        """
        Check whether an MCP result represents a denial/error.
        Checks BOTH shapes seen in practice:
          - JSON-RPC level error (result["error"] present)
          - MCP tool-level error wrapped in a 200 (result["result"]["isError"] is True)
        Never rely on HTTP status alone for this — see smoke-tests.md.
        """
        if not isinstance(result, dict):
            return None
        if "error" in result:
            return True
        return result.get("result", {}).get("isError") is True

    @staticmethod
    def error_text(result):
        """Best-effort extraction of the human-readable error text, for logging."""
        if not isinstance(result, dict):
            return None
        if "error" in result:
            return result["error"].get("message")
        content = result.get("result", {}).get("content", [])
        if content and isinstance(content, list):
            return content[0].get("text")
        return None


def _cli():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--endpoint", required=True)
    p.add_argument("--client-id")
    p.add_argument("--client-secret")
    p.add_argument("--bearer")
    p.add_argument("--list-tools", action="store_true")
    p.add_argument("--call-tool")
    p.add_argument("--args", default="{}", help="JSON string of tool arguments")
    p.add_argument("--retries", type=int, default=8, help="initialize retry count (cold start)")
    args = p.parse_args()

    s = MCPSession(args.endpoint, client_id=args.client_id,
                    client_secret=args.client_secret, bearer_token=args.bearer)

    status, result = s.initialize(retries=args.retries)
    print(f"initialize: HTTP {status}")
    if status != 200:
        print(json.dumps(result, indent=2))
        sys.exit(1)
    s.notify_initialized()

    if args.list_tools:
        status, result = s.list_tools()
        print(f"tools/list: HTTP {status}")
        for t in result.get("result", {}).get("tools", []):
            print(f"  - {t['name']}")

    if args.call_tool:
        tool_args = json.loads(args.args)
        status, result = s.call_tool(args.call_tool, tool_args)
        denied = MCPSession.is_denied(result)
        print(f"tools/call {args.call_tool}: HTTP {status}, denied={denied}")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    _cli()

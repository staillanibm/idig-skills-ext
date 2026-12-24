# Post-Publish Smoke Tests

Run this checklist after confirming rollout health (`rollout-health.md`),
before declaring any secured MCP server or LLM/API proxy done.

## The one rule that undoes most naive test scripts

**MCP tool-level rejections (auth denial, rate limit, scope mismatch) are
frequently returned as `HTTP 200` with `result.isError: true` in the
JSON-RPC body — not as a transport-level error code.** Confirmed live,
repeatedly: a rate-limited or scope-denied `tools/call` returns:

```json
{
  "jsonrpc": "2.0", "id": 5,
  "result": {
    "content": [{"type": "text", "text": "{\"Error\":\"Rate or count limit exceeded: 429 Too Many Requests\"}"}],
    "isError": true
  }
}
```

A test script that only checks `response.status == 429` (or `!= 200`)
will silently report a working rate limit or scope check as broken — this
happened more than once in practice before being caught. **Always check
`result.isError` and/or search the response text, never rely on the HTTP
status code alone**, for anything MCP-tool-level.

Plain transport-level auth (missing/invalid credentials on `initialize`
itself, before any tool is even reached) *does* return real HTTP status
codes (`401`, `406`) — this distinction matters: the further into the
assembly a rejection happens, the more likely it's wrapped as
`isError: true` inside a `200` rather than a raw status code.

## Backend error bodies are relayed as `isError: false` — and inconsistently at that

Distinct from the rejection case above: when the **backend REST API**
itself returns a 4xx (e.g. its own `404 NOT_FOUND` or `422
VALIDATION_ERROR`), the `Invoke` policy relays that response body
verbatim as normal tool `content` — with `isError: false`, not `true`.
This is expected, correct passthrough for a REST-backed MCP tool (the
caller/LLM still sees the backend's real error code and message in the
payload) and is a different code path from the gateway's own
schema-validation rejections (a missing required field on the *tool's
own* `inputSchema` correctly sets `isError: true` before `Invoke` ever
runs — that check happens earlier in the assembly). Don't write a test
that asserts `isError: true` for a backend-originated error; assert on
the response body/error code instead, e.g. by searching
`MCPSession.error_text(result)` for the backend's error `code`.

**This passthrough is not consistent across HTTP methods on the same
resource.** Confirmed: a `GET`/`PUT` tool backed by an operation with a
documented error-response schema (e.g. `404` → `ErrorResponse` in the
OpenAPI spec) relays the backend's error body faithfully. A `DELETE`
tool backed by an operation whose *only* documented success response has
no body (e.g. `204 No Content`, the common REST shape for delete) can
instead return empty `content: []` on a backend 404 — silently dropping
the error body that the equivalent GET/PUT call would have preserved.
Verify this per-tool rather than assuming it: call the same nonexistent
resource ID through both a read tool and the delete tool and diff the
`content` shape. If delete drops the body, note it as a known limitation
in the test report rather than treating it as a test bug (see the
`deleteTask` case in `troubleshooting-signatures.md`) — a caller cannot
distinguish "deleted" from "already gone" by content alone for that one
tool, though this is an observability gap, not a security issue (no
data exposure, no auth bypass).

## Required headers for any raw MCP call

```
Content-Type: application/json
Accept: application/json, text/event-stream
```

Omitting `Accept: text/event-stream` returns `HTTP 406 Not Acceptable:
Client must accept both application/json and text/event-stream` — easy to
miss since it's the natural default for a JSON POST.

Plus whichever auth headers the deployment uses:
- Subscription-based: `X-IBM-Client-Id`, `X-IBM-Client-Secret`
- OAuth2: `Authorization: Bearer <token>`

IDIG's MCP endpoints use the Streamable HTTP transport, which is
session-scoped: the `initialize` response carries an `Mcp-Session-Id`
response header, and every call after that in the same session —
`notifications/initialized`, `tools/list`, `tools/call` — must echo it
back as a request header (`Mcp-Session-Id: <value>`). Omitting it on any
call after `initialize` returns `HTTP 422 Unexpected message, expect
initialize request`, as if no session existed yet, even though one does
— easy to hit on the very first follow-up call in a hand-rolled test
script before the header-capture step is wired in. Capture the header
from the `initialize` response once per session and reuse it for every
subsequent call in that session; a fresh `initialize` call always starts
a new session with a new ID.

## The checklist

1. **No credentials → expect rejection.**
   - Subscription auth: `initialize` with no `X-IBM-Client-*` headers.
   - OAuth2: `initialize` with no `Authorization` header. Expect a bare
     `401` (transport-level, empty body) — this happens before the
     assembly's own policies even run.

2. **Valid credentials → expect success.**
   `initialize` returns `HTTP 200` and a `result.protocolVersion` +
   `result.serverInfo`. Capture the `Mcp-Session-Id` response header — it
   must be sent back on every subsequent call in the same session
   (`notifications/initialized`, `tools/list`, `tools/call`).

3. **`tools/list` → confirm the tool set.**
   Confirm the expected count, and use the names it returns for every
   subsequent `tools/call`. On 12.1.1.4 these are the source names
   (`listTasks`); earlier versions returned renamed `listtasks-<hash>`
   names (see `idig-architecture.md`).

   For any GET-mapped tool whose `inputSchema` includes query-type
   arguments (`x-parameter-location: query` — filters, pagination, sort
   order, etc.), don't stop at confirming the call succeeds: make one
   call with a filter/pagination argument set and one without, and
   confirm the **results actually differ**. A call that "succeeds" with
   query arguments present isn't proof they had any effect. Query
   arguments were ignored on earlier versions and are passed through on
   12.1.1.4 — see the matching entry in `troubleshooting-signatures.md`.

4. **Per scope/permission tier: one allowed call, one denied call.**
   For each distinct tier configured (e.g. read-only vs. read-write), get
   a credential/token scoped to *only* that tier, and confirm:
   - A call requiring that tier's scope succeeds
   - A call requiring a *different* tier's scope is denied
   Never assume a broad-scope credential proves narrow-scope enforcement
   — test each tier in isolation, not just the union.

5. **Audience validation (OAuth2 deployments only).**
   Get a token that's otherwise valid (correctly signed, unexpired, same
   issuer) but audienced for a *different* client. Confirm `initialize`
   is rejected with `401` before any other policy runs. This is easy to
   under-test because a token minted by the same realm/client used for
   everything else will usually carry the right audience by default —
   deliberately obtain a token from a *different* client in the same
   realm to get a genuinely wrong-audience token for this test.

6. **Rate limiting — only if the user actually asked to verify it.**
   Skip this by default. `RestToMCPGenerator` gives every MCP project a
   `Quota` (default `maxRequest: 1000` / `1m`, attached to the generated
   `Plan`) whether or not anyone asked
   for rate-limit behavior — its mere presence is not a signal that
   verifying it is in scope. Run this check only when the user explicitly
   asks to test/verify rate limiting, or when they deliberately set a
   non-default threshold as part of this session's work (a sign someone
   tuned it on purpose). Don't add it to the checklist on your own
   initiative just because a `Quota`/`RateLimit` object exists — burning
   requests against a shared threshold to test something nobody asked
   about is itself a cost the user didn't sign up for.

   When it is in scope: enough rapid calls to cross the configured
   threshold, watching for the `isError`/body signature above, not the
   HTTP status. If the assembly also has a global `Quota` in addition to a
   per-subscriber `RateLimit`, remember they're independent, stacked
   limits — whichever is hit first wins, so size your test run past
   whichever threshold you're actually trying to verify.

## LLM proxy checklist (apiRouter mode)

Plain HTTP, not MCP: callers send `X-IBM-Client-Id` / `X-IBM-Client-Secret`
(subscription) and the body of the provider's API (`/chat/completions` for
OpenAI-compatible providers, `/v1/messages` for native Anthropic). Here a
rejection is a real HTTP status, unlike MCP.

1. **No credentials → `401`. Unconfigured model → `400 llmRouter: model '<id>' is
   not a configured model`.**
2. **One real call per configured model.** Don't stop at one model: on native
   Anthropic, models offered by the catalogue can still get `400 Unsupported model`
   (see `troubleshooting-signatures.md`). Use a small `max_tokens`, and a
   non-reasoning model for echo tests.
3. **Streaming**, if the router has `streaming: true`: send `"stream": true` and
   check that `Content-Type` is `text/event-stream` and that several events arrive.
   A single JSON body means streaming was silently downgraded.
4. **`ResponseCache`**, if present: send the same unique prompt twice to the
   *same* model (second call: same `id`, much faster), then once to a *different*
   model. If the answer comes back with the first model's `id`/`model`, the cache
   is mixing models.
5. **`PIIRedaction`**, if present: ask the model to repeat the prompt verbatim,
   with one sample per rule (and one per country format for phones). Check for
   `[REDACTED:<rule>]` markers, and for false positives on harmless 10-digit numbers.
6. **Token quota**, only if asked: the plan quota is **global to the plan**. Test
   it with two subscriptions to see that one exhausts it for both. The 429 body is
   plain text with `retry-after`.

## After testing: clean up test data

If any smoke test created real backend data (e.g. a `createtask` call to
prove the write-scope path works), delete it through the same MCP
tool/API before calling the session done — leave the backend in the state
it was in before testing started.

## Minimal Python pattern for MCP calls

```python
import json, ssl, urllib.request

def call(endpoint, payload, headers, session_id=None):
    h = dict(headers)
    h["Content-Type"] = "application/json"
    h["Accept"] = "application/json, text/event-stream"
    if session_id:
        h["Mcp-Session-Id"] = session_id
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(endpoint, data=json.dumps(payload).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
            return resp.status, dict(resp.getheaders()), resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()

def parse(raw):
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("data:") and line[5:].strip():
            return json.loads(line[5:].strip())
    return json.loads(raw) if raw.strip() else None

def is_denied(result):
    # Check BOTH shapes: transport-level errors and isError-wrapped ones
    if not isinstance(result, dict):
        return None
    if "error" in result:  # JSON-RPC level error
        return True
    return result.get("result", {}).get("isError") is True
```

# Reading IDIG's Analytics Traces

IDIG ships a built-in analytics UI (Dashboards → Discover) that records
one event per transaction, including a **policy-flow latency breakdown**
showing which policy ran, in what order, and — critically — which one
rejected the call and why. This is often faster than reasoning about the
compiled assembly abstractly, and is the only way to see the exact runtime
error text a policy produced without adding a temporary diagnostic `Throw`
(see `routing-and-jsonata.md`).

## Where to look

In the IDIG admin UI: **Analytics → Discover → API event**, then open a
specific transaction. Three tabs matter:

- **Policy flow latencies** — a visual timeline of every policy in the
  assembly, with per-policy duration and, on the policy that failed, the
  actual error text inline (e.g. `Error: Rate or count limit exceeded:
  429 Too Many Requests`, or `Error: Rate limit alias '...' cannot be
  used...`).
- **Backend request and response** — the raw request sent to (and
  response received from) the real backend, if the transaction got that
  far. Useful for confirming a call reached the backend at all vs. being
  rejected earlier in the assembly.
- **Event record** — the full structured JSON event (see fields below).

## Key fields in the raw event record

```json
{
  "mcp_tool_name": "listtasks-<hash>",
  "mcp_method_name": "tools/call",
  "mcp_session_id": "...",
  "client_id": "...",
  "plan_name": "...",
  "status_code": "200 OK",
  "latency_info": [
    {"task": "Start", "started": 0},
    {"title": "rateLimit", "task": "rateLimit", "started": 1},
    {"title": "authorize", "task": "authorize", "started": 1},
    {
      "title": "rateLimit", "task": "rateLimit", "started": 2,
      "error_message": "Rate or count limit exceeded: 429 Too Many Requests"
    }
  ],
  "rate_limit": {
    "plan-limit": {
      "limit": 50, "count": 0, "period": 60, "unit": "minute",
      "sec_remaining": 48, "reject": true
    }
  }
}
```

Notes on interpreting this:

- **`status_code` can read `"200 OK"` even when a policy rejected the
  call** — this is the same `isError`-not-HTTP-status behavior documented
  in `smoke-tests.md`, visible here at the transport level too. Always
  check `latency_info[].error_message`, not just `status_code`, to know
  whether a transaction actually succeeded end-to-end.
- **`latency_info` shows the policy chain in execution order**, with the
  failing policy's entry carrying an `error_message`. This is the fastest
  way to confirm *which* policy rejected a call (`rateLimit` vs.
  `authorize` vs. something else) without re-instrumenting anything.
- **`mcp_tool_name` here is the same value `$telemetry('mcp_tool_name')`
  reads inside the assembly** (see `routing-and-jsonata.md`) — useful for
  confirming what a `Switch` condition actually saw for a specific
  transaction.
- **`rate_limit` object, when present, shows the live counter state** —
  `count`, `limit`, `reject`. Note `count: 0` was observed on the
  transaction that actually *triggered* the rejection in testing — don't
  assume `count` reflects "how many calls got through before this one";
  treat it as a snapshot of the counter's internal state at
  evaluation time, not a running tally to eyeball.

## Practical use: confirming a rate limit is real, not silently inert

This is the fastest live confirmation that a `RateLimit` policy is
actually enforcing (as opposed to the crash-free-but-inert failure mode
documented in `idig-architecture.md`'s rate-limiting notes / the wider
skill collection's rate-limiting reference): make enough rapid calls to
cross the configured threshold, then open the transaction that should
have been rejected in Discover and confirm `latency_info` shows a
`rateLimit` entry with a populated `error_message`. If every transaction's
`rateLimit` entry has no `error_message`, the policy ran but never
rejected anything — treat that as confirmation the limit is inert, not as
"the test didn't hit the threshold" (re-verify the call count before
concluding either way).

## Access note

Reaching the Discover UI requires whatever credentials/network access the
IDIG admin console itself needs (separate from the `oc`/cluster access
this skill otherwise assumes, and separate from the gateway/API caller
credentials used for the actual test calls). If that access isn't
available, the `oc logs`-based approach in `troubleshooting-signatures.md`
and the diagnostic-`Throw` technique in `routing-and-jsonata.md` cover
most of the same ground without it — slower, but don't require the admin
UI specifically.

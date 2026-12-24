# Routing and JSONata — Tracing Assembly-Level Decisions

For diagnosing *why* a request was routed a certain way (or wasn't), not
for basic policy authoring — see `asset-manager` for how to write
`Switch`/`OperationSwitch` policies in the first place. If a `Switch` or
`OperationSwitch` policy is crash-looping the pod outright (rather than
just routing to the wrong branch), see the mode-gating signature in
`troubleshooting-signatures.md` first — that's a policy/mode mismatch, not
a JSONata problem, and belongs there.

## Routing on which MCP tool was called — use `$telemetry`, not `$body`

The intuitive approach for a `Switch` condition — reading the tool name
out of the JSON-RPC request body — does not work in MCP Server mode.

**What actually happens:** at the point in the assembly where `Switch`
runs (after `Authenticate`, before the backend call), `$body('request')`
resolves to **only the tool's `arguments` object** — e.g. `{"pageSize":1}`
for a `listtasks` call. The tool name (`params.name` in the JSON-RPC
envelope) is not part of that body at all. Neither `$body('request').name`
nor `$body('request').params.name` will ever match anything — both fail
**silently**, falling through to the `Switch`'s `otherwise` branch with no
error. This is a routing bug that ships undetected: the assembly publishes
and runs fine, it just never routes correctly.

**What works:**
```jsonata
$telemetry('mcp_tool_name')
```
This reads the tool name directly from the current OpenTelemetry span's
attributes. On earlier versions it returned the gateway-assigned name
(e.g. `listtasks-<hash>`). On 12.1.1.4 tools keep their source name in
`tools/list`, but what `$telemetry('mcp_tool_name')` returns there has
**not** been re-verified — dump it with the diagnostic `Throw` below
before writing conditions against it. It's populated at the point `Switch`
runs and is gateway-authoritative, independent of JSON-RPC body shape.

Worked example (written for the hashed names of earlier versions) —
routing write-tools to a stricter `Authorize`, everything else to a
default one. A case-insensitive match
(`$contains($lowercase($telemetry('mcp_tool_name')), 'createtask')`) works
with either naming:
```yaml
spec:
  cases:
    - condition: >-
        $contains($telemetry('mcp_tool_name'), 'createtask-') or
        $contains($telemetry('mcp_tool_name'), 'updatetask-') or
        $contains($telemetry('mcp_tool_name'), 'deletetask-')
      execute:
        - $ref: <namespace>:<write-scope-authorize>:<version>
  otherwise:
    - $ref: <namespace>:<read-scope-authorize>:<version>
```

## JSONata functions confirmed unavailable in MCP Server mode

Both of these are documented as supported DataPower Nano Gateway JSONata
extensions, but throw `[T1006] Unrecognized Function` at publish/runtime
when used inside an MCP Server mode assembly (context this was confirmed
in: a `Switch` condition and a diagnostic `Throw` message):

- `$path()`
- `$relativeUrl(message_name)`

Treat the general JSONata function reference doc as
necessary-but-not-sufficient for MCP Server mode specifically — verify
empirically (see technique below) before depending on a function not
already confirmed working elsewhere.

## Fast diagnostic technique: dump a JSONata expression into a live error

The fastest way to confirm what an expression actually evaluates to at a
given point in the assembly — much faster than guess-and-republish cycles
— is a temporary diagnostic `Throw` policy:

```yaml
kind: Throw
apiVersion: api.ibm.com/v1
metadata:
  name: <name>
  namespace: <namespace>
  version: <version>
  tags: []
  labels:
    gatewayTypes:
      - nano
spec:
  error:
    CustomError:
      message: >-
        'DEBUG bodyType=' & $bodyType('request') &
        ' body=' & $string($body('request')) &
        ' tool=' & $string($telemetry('mcp_tool_name'))
      messageType: jsonata
      status: 403
```

Wire it into the `otherwise` branch of the `Switch`/`OperationSwitch` (or
wherever the routing decision is being made), publish, make one live test
call that should hit that branch, and read the resulting 403 error text —
it will contain the actual runtime values of every expression you dumped.

This exact technique is how the `$body('request')` vs `$telemetry(...)`
distinction above was discovered, and how a rate-limit body-shape question
(see `smoke-tests.md`) was separately resolved.

**Always remove the diagnostic `Throw` once you're done** — it's a
debugging aid, never a permanent fixture, and its `otherwise` placement
usually means it's sitting in a security-relevant fallback path.

## `target.url` JSONata: trailing slash on the base host doubles up with `$pathAndQuery()`

`$pathAndQuery()` already returns a leading-slash path (e.g. `/tasks`).
If the literal base URL in `target.url` also ends in `/`:
```jsonata
'https://backend-host.example.com/' & $pathAndQuery()
```
the result is a doubled slash (`.../` + `/tasks`), which most backend
routers treat as unmatched and answer with a 404 — passed straight back
through the gateway as a normal (non-error) MCP tool result. `initialize`
and `tools/list` are unaffected (they don't reach `Invoke`), so this
signature is easy to mistake for something else; it isolates cleanly once
you notice every `tools/call` fails identically regardless of tool. See
the full signature and fix in `troubleshooting-signatures.md`.

## `$pathAndQuery()` carries the operation path, not query-type tool arguments

> **Earlier versions only.** On 12.1.1.4 the compiled `MCPTool` assembly
> adds query-type arguments to the request itself before `Invoke`
> (`transform.messageUriQuery`), so `'https://host' & $pathAndQuery()`
> reaches the backend with the query string. Confirmed live with
> `pageSize` and `status`.

For an MCP tool built from a GET operation with query parameters (e.g. a
`listTasks`-style operation with `assignee`, `status`, `pageSize`,
`offset`), `$pathAndQuery()` in a `target.url` JSONata expression resolves
to the path only — the segment derived from the tool's
`x-api-binding.operationPath`, with any path parameters substituted. Any
argument marked `x-parameter-location: query` in the tool's
`inputSchema` is **not** appended as a query string automatically.

Confirmed with the diagnostic `Throw` technique above, on a `listTasks`
call carrying `assignee`, `status`, `pageSize`, and `offset`:
```
pathAndQuery=/tasks
body={"assignee":"...","status":"...","pageSize":10,"offset":0}
```
`$body('request')` correctly holds all four arguments; `$pathAndQuery()`
does not reflect any of them. The call still succeeds and returns a
result — it just runs the operation as if none of those arguments were
supplied, so filtering/pagination requests silently return the full,
unfiltered result set. There is no error, so this needs a targeted test
(supply a filter that should shrink the result set, confirm it doesn't)
to catch — it will not surface on `initialize`, `tools/list`, or a
no-argument smoke call.

Because `target.url` accepts only `jsonata`, `plain`, `variables`, or
`distributedVariable` as its `urlType`, and this gateway's JSONata
dialect has a narrower function/syntax surface than general JSONata (see
above), building the query string back onto the URL needs to stay within
that confirmed-available subset. Before depending on any construct here,
verify it directly — see the next section for a safe way to do that
without risking a live rollout.

### Verify JSONata syntax changes to `target.url` before publishing

An expression that lints cleanly (schema-valid YAML) can still fail
at Runtime pod startup, because JSONata parsing/compilation happens at
that point, not at lint time. Two constructs observed to fail this way
on this gateway, each surfacing as the Runtime pod entering
`CrashLoopBackOff` immediately (`oc logs` showing the compiler error
before any request is ever handled):

- Object-iteration functions such as `$keys`, `$map`, `$lookup`, and
  `$encodeUrlComponent` — `[T1006] Unrecognized Function <name>`, the
  same class of restriction already noted above for `$path()` and
  `$relativeUrl()`.
- Deeply nested ternary (`? :`) expressions combined with multiple
  levels of parentheses — a bare `Invalid Token` parse error, with no
  further detail about which token or nesting level triggered it.

Because this failure mode only appears once a `Runtime` pod actually
tries to start, a change to `target.url` (or any other JSONata-typed
field) should be treated the same as any other production change:
confirm rollout health immediately after publishing (see
`rollout-health.md`), and have the previous, working YAML ready to
restore and republish without delay if the new pod does not come up
healthy. Prefer testing an unfamiliar construct in a lower-stakes
environment first when one is available, and favor simpler,
flatter expressions (fewer nested conditionals, fewer function calls)
over what would be idiomatic in general-purpose JSONata.

## `Authorize.requiredScopes` is AND-only — there's no native OR

`Authorize.spec.operation.oauth2.requiredScopes` — whether scopes are
listed together in one entry's `scopes` array, or split across multiple
entries — is **AND-only**: every scope listed must be present on the
token. There is no field-level way to express "any one of these scopes is
enough."

To require scope A **or** scope B, don't list them together in one
`Authorize`. Instead, create one single-scope `Authorize` policy per
acceptable scope, and combine them with an `Or` policy:

```yaml
kind: Or
apiVersion: api.ibm.com/v1
spec:
  options:
    - $ref: <namespace>:<authorize-scope-a>:<version>
    - $ref: <namespace>:<authorize-scope-b>:<version>
```

Symptom if this is missed: a schema-valid multi-scope `Authorize` publishes
and runs without error, but rejects a token that should be accepted, with
an unexplained `HTTP 401` and an **empty response body** — no distinguishing
error text pointing at the AND/OR semantics at all.

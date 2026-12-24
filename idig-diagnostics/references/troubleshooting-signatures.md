# Troubleshooting Signatures

Known error signatures, mapped to root cause and fix. Check here before
treating an error as novel — most of what's below was only diagnosed the
first time by manual `oc`/`curl` spelunking; the point of this file is to
skip that the next time.

## Why runtime verification is a required step, not an optional extra

`apic lint`, `apic build`, and `PublishProject` confirm that an assembly is
well-formed — correct schema shape, resolvable `$ref`s. That's a necessary
check, and a project should always pass it before moving on. It's a
different check, though, from confirming the assembly does what it's
meant to do once it's actually running — mode-specific policy behavior,
the exact runtime value of a JSONata expression at a given point in the
assembly, or a field's precise semantics (like `RateLimit`'s `operation`
field, below) are runtime concerns, not authoring-time ones. Every
signature catalogued in this file describes a project that built and
published cleanly, where the two runtime verification steps in the main
`SKILL.md` — rollout health (Step 0) and smoke testing (Step 5) — are what
actually surfaced the issue, via one of:

1. A **pod crash-loop**, found by checking rollout health
   (`rollout-health.md`) and reading `oc logs`.
2. A **healthy pod with an unexpected response** — every request gets an
   answer, but it's the wrong one (routes to the wrong branch, doesn't
   enforce a configured limit, rejects a token that should pass) — found
   by testing actual behavior (`smoke-tests.md`) or reading a live
   analytics trace (`analytics-traces.md`).

**Practical consequence:** treat a successful publish as confirmation of
well-formed YAML, and treat Step 0 (rollout health) and Step 5 (smoke
tests) in the main `SKILL.md` as the steps that confirm correct behavior —
always run both, every time, regardless of how confident the authoring
step feels.

Each entry below is tagged with **when it's actually detectable**:

| Tag | Meaning |
|---|---|
| 🔴 `runtime-crash` | Pod crash-loops — confirm via rollout health (Step 0) and `oc logs`. |
| 🟠 `deploy-blocked` | No pod is ever created at all — the `IdigRuntime`/`MCPTool`/`API` CR is stuck in an error state, or traffic never reaches the gateway so nothing scales up. Confirm via `status.conditions` on the relevant CR and the entry layer (`rollout-health.md`, Step 0), not `oc logs` (there's no pod to have logs). |
| 🟡 `runtime-silent` | Pod stays healthy but the behavior is unexpected — confirm via smoke testing (Step 5) or an analytics trace. |
| ⚪ `client-side` | Not a policy defect — the calling code or test script needs adjusting, not the assembly. |

---

### 🔴 `Operation Switch can only be configured while in Api gateway mode`

**Where seen:** pod crash-loop logs, immediately after publish.
**Cause:** an `OperationSwitch` policy was included in an MCP Server mode
assembly. `OperationSwitch` is valid only in apiRouter mode — `Switch`
(arbitrary JSONata condition) is the MCP-Server-mode equivalent. This is a
mode-gating restriction that `apic schema get OperationSwitch` does not
express at all — the schema is identical regardless of target mode, and
`apic lint`/`apic build`/`PublishProject` all accept it without complaint.
**Fix:** replace with a `Switch` policy using an explicit JSONata
condition. See `routing-and-jsonata.md`.

---

### 🔴 `Rate limit definition '<name>' is not found in Runtime configuration`

**Where seen:** pod crash-loop logs, after publishing a `RateLimit` policy
on an MCP Server.
**Cause:** `dp-nano-gateway.spec.limits[]` used `globalLimit` (any name),
or `aliasLimit` with a name other than the literal string `plan-limit`.
MCP Server mode has no path to register a "rate limit definition" at the
Runtime level the way apiRouter mode's `Product`/`Plan` does.
**Fix:** use `aliasLimit` with the name **literally** `plan-limit`, and
set `limitDef.operation: consume` (not `update` — see the separate
signature below). Full working YAML shape: `idig-field-notes/NOTES.md`,
"Per-consumer rate limiting" *(not re-verified on 12.1.1.4)*.

---

### 🟡 `runtime-silent` — Rate limit publishes and runs without crashing, but never rejects any call

**Where seen:** no error anywhere — the pod is healthy, calls just never
get a `429`/`isError` no matter how many are made.
**Cause:** `limitDef.operation: update` was used instead of `consume`.
`update` is documented (by IBM's own `RateLimit` policy reference) as
*"unconditionally update the count remaining... never returns a
LimitExceeded error"* — it's a passive counter, not an enforced limit, by
design. This is not a bug; the official example that shows `update` is
demonstrating the policy's field shape, not a working blocking limit.
**Fix:** use `operation: consume` for any rate limit meant to actually
reject calls. Confirm via `smoke-tests.md`'s checklist item 6 and/or
`analytics-traces.md`'s rate-limit confirmation technique — checking HTTP
status alone will not reveal this failure mode.

---

### 🟡 `runtime-silent` — `Security failure: No matching plans.`

**Where seen:** every `tools/call` (or `initialize`) with freshly-issued
subscription credentials, immediately after a successful subscribe.
**Cause:** `CreateSubscriptionForPublishedAsset` guessed a plan name from
a naming convention (e.g. `<server>-plan:<version>`) instead of reading
the real one, and that guess was wrong.
**Fix:** read `spec.mode.mcpServer.plans[].name` off the live `IdigRuntime`
CR (see `idig-architecture.md`; on 12.1.1.4 it is the name of the generated
`Plan` asset) and re-subscribe passing that exact `plan_name` explicitly.
Passing `plan_name` and `mcpserver_version` up front avoids this entirely.

---

### 🔴 `runtime-crash` (cause 1) / 🟡 `runtime-silent` (cause 2) — Bare `HTTP 401` with a completely **empty** response body

**Where seen:** every call, right after subscribing — no JSON-RPC error,
no message at all.
**Two distinct possible causes, same symptom:**
1. **Version mismatch** — `mcpserver_version` at subscribe time silently
   defaulted to (or was given) a version that doesn't match what's
   actually published. Fix: always pass `mcpserver_version` explicitly,
   read from the published asset's own `metadata.version`.
2. **OAuth2 `Authorize.requiredScopes` AND/OR confusion** — a multi-scope
   `Authorize` was written expecting OR semantics ("any one of these
   scopes"), but `requiredScopes` is AND-only. Fix: restructure using an
   `Or` policy wrapping single-scope `Authorize` policies — see
   `routing-and-jsonata.md`.
**How to tell them apart:** check pod logs for an `extract_identity`-type
error line on the *first* attempt only, then silence on retries (even
retries with a deliberately bogus credential) — this pattern points at
(1), a version/plan mismatch rejecting before identity extraction even
completes meaningfully. If logs show identity extraction succeeding
consistently and the rejection is happening later in the chain, suspect
(2).

---

### 🟡 `runtime-silent` — `Internal Server Error: Failed to retrieve message` (inside `setAuthorization`)

**Where seen:** every `tools/call` to a tool whose assembly includes a
`SetAuthorization` policy — deterministic, 100% reproducible, no
crash-loop, pod stays healthy. Devportal / MCP client sees `HTTP 200` with
JSON-RPC `isError: true` and this exact text in `result.content`. The
gateway's own `error` log level shows nothing at all for the failing
request — this signature is invisible in `oc logs` and only surfaces via
an analytics trace (`analytics-traces.md`) or the Devportal "Try" tool.
**Cause:** `SetAuthorization.spec.message` was left as an empty string
(`message: ""`) instead of `"request"`. This field tells the policy which
message object to attach the `Authorization` header to; with it blank, the
policy tries to retrieve a message named `""`, fails immediately, and
never reaches the `invoke` step — so the backend is never actually called.
This is easy to produce by accident in API Studio: the "Message" field on
the `SetAuthorization` policy editor has no default and shows only a
greyed-out placeholder (`Enter your message`) when empty, which reads as
"optional, defaults to request" but is not — nothing is pre-filled.
**How this was isolated (useful as a general pattern, not just for this
policy):** the backend itself tested perfectly healthy in isolation
(direct `curl` with the same Basic-auth secret's credentials returned a
clean `200`), which ruled out the backend, TLS trust, and the credential
values themselves before ever looking at the gateway side — the failure
had to be *before* `invoke` fired. The analytics trace's **Policy flow
latencies** tab then confirmed this directly: the `setAuthorization` step
itself carries the `Error: Failed to retrieve message` text inline, with
no later steps (`invoke`, `parse`) appearing in the flow at all — proof
the request never left the gateway.
**Fix:** set `SetAuthorization.spec.message` to `request` explicitly (not
blank) in the policy's source kind file, then republish. If the policy is
a shared `$ref`'d asset used by multiple tools/operations, fixing the one
source file and republishing fixes all of them at once — no need to edit
each tool individually.

---

### ⚪ `client-side` (not a defect, if it happens once) — `SSL_ERROR_SYSCALL` / "socket disconnected before secure TLS connection was established"

**Where seen:** the very first request to a freshly published (or idle)
endpoint.
**Cause:** scale-from-zero cold start — the `IdigRuntime` has 0 replicas
until the first request triggers a scale-up. On earlier versions that first
request was frequently reset; on 12.1.1.4 it was served normally.
**Fix:** retry once after ~15–20 seconds. If **every** request keeps failing
this way and no pod ever appears, it is not cold start: see "Gateway never
programmed" below and `rollout-health.md` Step 0.

---

### ⚪ `client-side` — `HTTP 406 Not Acceptable: Client must accept both application/json and text/event-stream`

**Where seen:** any raw/manual MCP call, typically the first one someone
writes by hand.
**Cause:** missing `Accept: application/json, text/event-stream` header —
easy to omit since `Content-Type: application/json` is the natural
default for a JSON POST.
**Fix:** always send both headers on every MCP call. See
`smoke-tests.md`.

---

### 🟡 `runtime-silent` (benign) — `AssemblyContext is missing GTID`

**Where seen:** `ERROR`-level log line around `LuaScript`'s
`context:run_action("invoke-...")` calls.
**Cause:** unknown / benign. Did not correlate with any actual failure in
testing — the invoked action completed normally and returned a correct
response every time this line was observed.
**Fix:** don't chase it as a root cause. Check the actual HTTP
status/body of the target message (via `context:get_message(...)`) after
`run_action` returns instead.

---

### 🟡 `runtime-silent` (benign, transient) — `IdigRuntime` shows `DependencyNotReady` / "status not reconciled" right after publish

**Where seen:** `oc get irt <name> -n <namespace> -o
jsonpath='{.status.conditions}'` in the first ~60 seconds after a fresh
`PublishProject` on a brand-new MCP server: `Ready=False DependencyNotReady:
child CRD not ready: ... MCPTool <tool> not deployable: status not reconciled
(... code: 422 ...)`, repeated as a `WARN` in the `idig-gw-operator` logs.
(Earlier versions showed the same on the `Runtime` CR, for ~15 s.)
**Cause:** the `IdigRuntime` starts reconciling before its child `MCPTool`
CRs have finished their first pass — they have no `status` at all yet.
Normal ordering during initial publish, not a fault.
**Confirm it's benign, don't just wait it out:** check each `MCPTool` CR
directly rather than re-polling the `IdigRuntime` and hoping —
```bash
oc get mcptools <tool-name> -n <namespace> -o jsonpath='{.status.conditions}'
```
An empty `[]` on every `MCPTool` (with `status.dependencies` populated) is
the real signal that the tools resolved; the `IdigRuntime` turns
`Ready=True Reconciled` on its next pass (≤ 60 s). If a `MCPTool` shows a
real condition, or nothing changes after ~2 minutes, treat it as a genuine
block.
**Fix:** none needed — don't chase it as a root cause or hold up
testing for it. Move straight to the standard rollout-health check
(`status.deployment.conditions`: `Available`/`Progressing` both `True`)
once the `MCPTool` CRs come back clean.

---

### 🟠 `deploy-blocked` — Every call is cut at the TLS layer, `IdigRuntime` stays at 0 replicas (`Gateway` never programmed)

**Where seen:** every call to any published MCP server, with or without
credentials, fails before any HTTP exchange: `SSL: UNEXPECTED_EOF_WHILE_READING`
(Python), `SSL_ERROR_SYSCALL` (curl). Retrying for minutes changes nothing.
The `IdigRuntime` stays `REPLICAS 0` and no pod ever appears — the
scale-up never triggers because no request reaches the gateway.
**Cause:** the wildcard route `idig-nanogw-nanogw` targets the Service
`idig-nanogw-nanogw-svc`, which does not exist. That Service is created
when the Gateway API `Gateway` `idig-nanogw` is programmed by the
`nano.datapower.ibm.com/gateway-controller` running inside
`idig-gw-operator`. The `Gateway` is created by `mgmt-proxy` at the first
publish on a fresh install; the long-running operator never picked it up,
and it stayed at `Accepted=Unknown / Programmed=Unknown — Waiting for controller`.
**Confirm:**
```bash
oc get gateways.gateway.networking.k8s.io -n <namespace>   # PROGRAMMED Unknown
oc get svc idig-nanogw-nanogw-svc -n <namespace>            # NotFound
oc get route idig-nanogw-nanogw -n <namespace> -o jsonpath='{.spec.to.name}'
```
**Fix (a cluster write — confirm with the user first):**
```bash
oc rollout restart deploy/idig-gw-operator -n <namespace>
```
Within seconds the `Gateway` becomes `Programmed=True`, the Service appears
and the entry runtime `gw-idig-nanogw` starts. Restarting the management
deployment `dpn-mt-idig-nanogw` does **not** help. Likely to recur on any
fresh install, at the first publish.

---

### 🔴 `runtime-crash` — `TLS client profile '<name>': no CA bundle at '.../ca.crt'`

*IBM documents this behavior for 12.1.1.4 ("Enforced TLS server certificate
verification for client profiles"). For an LLM proxy the client sees
`HTTP 503` with body `Connection error`. IBM's fixes: configure a
truststore on the profile, or set `insecureSkipVerify: true` (UI: *Allow
insecure server connections*).*

**Where seen:** `oc logs <pod> --previous` of a crash-looping MCP server pod,
right after it scales up:
```
Error: Creating runtime services
  0: Loading TLS client profiles
  1: TLS client profile 'sample-tls-cl-<hash>': no CA bundle at '/opt/ibm/dpn/crypto/tls/client/sample-tls-cl-<hash>/ca.crt';
     set insecureSkipVerify: true in config.json to opt in to skipping server certificate verification
```
**Cause:** an `Invoke` references a `TlsClientProfile` whose CR has no CA
source (`spec.secret` or `spec.serverAuth.caSourceRefs`) and
`insecureSkipVerify: false`. There is no implicit fallback to system CAs.
On the environment tested, the IDIG-provided `sample-tls-client-profile:1.0.0`
was in exactly that state, so every generated MCP server crashed. Lint,
build and publish all succeed.
**Fix:** give the profile a CA. On OpenShift, a ConfigMap labelled
`config.openshift.io/inject-trusted-cabundle: "true"` is filled with the
public/cluster CA bundle (key `ca-bundle.crt`):
```bash
oc patch tlscp <cr-name> -n <namespace> --type=merge \
  -p '{"spec":{"serverAuth":{"caSourceRefs":[{"configMap":{"name":"public-ca-bundle","keys":["ca-bundle.crt"]}}]}}}'
```
The patch survived a republish, but the CR is managed by `mgmt-proxy` and
may be overwritten by a resync from the IDIG console; the durable fix is a
profile with a CA configured on the IDIG side. Don't "fix" it by removing
`tlsClientProfile` from the `Invoke` — see the next entry.

---

### ⚪ `client-side` (transient) — Bare `HTTP 404` / `Not Found` on a brand-new host right after its first publish

**Where seen:** every call, with or without credentials, for ~30 s after
the first publish of a new asset (✅ observed on 12.1.1.4 with an LLM
proxy). The `IdigRuntime` is `Ready` with 0 replicas and its
`HTTPRoute` exists, but no pod starts.
**Cause:** the 404 comes from the shared entry runtime `gw-idig-nanogw`,
which has not loaded the new `HTTPRoute` yet; it does so by rolling all
its `dpn-rt-gw-idig-nanogw` pods. The request never reaches the
`IdigRuntime`, so scale-from-zero isn't triggered either.
**Fix:** wait until the `dpn-rt-gw-idig-nanogw` pods are fresh and
`oc get gateway idig-nanogw -n idig -o jsonpath='{.status.listeners[0].attachedRoutes}'`
counts the new route, then retry. Don't confuse with the older
`deploy-blocked` 404 below (missing secret key), which never clears.

---

### 🟡 `runtime-silent` — `LLMProviderGenerator` / `ListLLMProviderTypeModels` fail for a `custom` provider

**Where seen:** MCP tool results "No models were found for the given LLM
provider type" / "There was an error generating the LLM Provider
documents", although the LLM secret exists and the key works (✅ Interact
Gateway MCP server 0.0.1 against IDIG 12.1.1.4).
**Cause:** the tools send `providerUrl`; the broker wants `baseUrl`.
**Confirm:** `oc logs deploy/idig-idig-broker -n idig | grep -A3 discover-models`
shows `400 … baseUrl is required for custom provider configs`.
**Fix:** register the provider with `interact-gateway-cli settings
llm-providers add … -t custom -u <url>`, then use `LLMProxyGenerator`
normally. See `idig-field-notes/NOTES.md`, "LLM provider configuration".

---

### 🟠 `deploy-blocked` — LLM proxy from 12.1.1.3 republished on 12.1.1.4 without migration

**Where seen:** a project whose `LLMProxy` still has `spec.providers` /
`spec.providerType` and an `OperationSwitch` file. *(From IBM's 12.1.1.4
upgrade docs; the exact failure on publish was not observed.)*
**Fix:** `interact-gateway-cli manage-projects migrate <dir> --backup
<empty-dir>`, `--preview`, then the migration (interactive `y/n`
prompt), then republish. If the result reports `not a recognisable
v12.1.1.3 proxy`, the project mixes both formats: restore the backup.
See `idig-field-notes/NOTES.md`, "LLM provider configuration".

---

### 🟡 `runtime-silent` — `Internal Server Error: HTTPS request without TLS configuration`

**Where seen:** every `tools/call`; `HTTP 200`, `result.isError: true`,
this text in `result.content`. `initialize` and `tools/list` work.
**Cause:** the `Invoke` targets an `https://` backend with no
`tlsClientProfile`. On 12.1.1.4 an HTTPS backend call always needs a
profile — even for a publicly trusted certificate.
**Fix:** set `spec.endpoint.http.target.tlsClientProfile` to a profile that
has a CA (see the previous entry), then republish.

---

### 🟡 `runtime-silent` — `Response is not JSON: expected value at line 1 column 1` (LLM provider proxy)

*(12.1.1.3 `InvokeOpenai*` policies. ✅ On 12.1.1.4 the gateway does not
append `/v1`: `https://openrouter.ai/api/v1` is the right provider URL.)*

**Where seen:** `dpn_runtime::gateway` pod logs, calling an LLM provider
proxy (e.g. `InvokeOpenAiChatCompletions`).
**Cause:** duplicated path segment between `providerUrl` and the policy's
own appended `/v1/{endpoint}` path — e.g. `providerUrl:
https://<provider-host>/api/v1` plus the policy's own
`/v1/chat/completions` produces `.../api/v1/v1/chat/completions`, which
some providers serve as a plain HTML 404 page (not a JSON error), so the
gateway fails one step downstream trying to parse it as JSON.
**Fix:** set `providerUrl` **without** the version segment the policy
appends automatically (e.g. `https://<provider-host>/api`, not
`.../api/v1`) — check the specific provider's expected base URL shape
before assuming this convention.

---

### 🟡 `runtime-silent` (benign, but asymmetric) — `deleteTask`-shaped tool returns empty `content: []` instead of the backend's 404 body

**Where seen:** a `tools/call` to a DELETE-mapped tool for a resource ID
that doesn't exist on the backend. Directly comparable `GET`/`PUT` calls
on the same nonexistent ID *do* return the backend's structured error
(e.g. `{"code":"NOT_FOUND","message":"..."}`) wrapped in `content`, with
`isError: false` — see `smoke-tests.md`'s "Backend error bodies are
relayed" section for that baseline. The DELETE tool instead returns
`HTTP 200`, `isError: false`, `content: []` — no error text at all,
even though a direct `curl DELETE` to the same backend endpoint confirms
the backend itself does return a `404` + `NOT_FOUND` body.
**Cause:** believed to be that the DELETE operation's OpenAPI spec
declares only a bodyless success response (`204 No Content`), leaving
the compiled tool with no response-content shape prepared for a non-2xx
outcome on that specific operation — unlike GET/PUT, whose success
response schemas give the compiler a content shape to reuse for the
error case too. Not confirmed against gateway source, only observed
consistently across a full CRUD test pass.
**Practical effect:** a caller cannot distinguish "successfully deleted"
from "was already gone" by tool output alone for this one operation.
Not a security issue (no data exposure, no auth bypass) — an
observability gap specific to delete-shaped tools.
**Fix:** none at the kind-file level currently known. When writing
tests, don't assert the delete-on-missing-id case returns an error body
the way GET/PUT do — assert the weaker `HTTP 200, isError: false,
content: []` shape instead, and call it out explicitly as a known
limitation in any test report rather than silently softening the
assertion.

---

### 🟡 `runtime-silent` — A `listTasks`-shaped tool (GET with query parameters) ignores its filter/pagination arguments

> **Fixed on 12.1.1.4:** the compiled `MCPTool` assembly now adds every
> `x-parameter-location: query` argument to the request itself
> (`transform.messageUriQuery`, one `if` per argument). Confirmed live:
> `pageSize=100` → 3 tasks, `pageSize=1` → 1, `status=done` → 0. Keep the
> filtered-vs-unfiltered test assertion; the entry below describes earlier
> versions.

**Where seen:** a `tools/call` to a GET-mapped tool whose `inputSchema`
includes query-type arguments (`x-parameter-location: query` — e.g.
`assignee`, `status`, `pageSize`, `offset` on a `listTasks`-style
operation). The call succeeds (`HTTP 200`, `isError: false`) and returns
a well-formed result, but the result is identical regardless of which
filter/pagination values are supplied — the same full, unfiltered result
set comes back whether the arguments are present or omitted entirely. A
direct `curl` to the same backend endpoint with the same query string
does apply the filter correctly, confirming the backend itself is not
the source.
**Cause:** in MCP Server mode, `$pathAndQuery()` (used in the `Invoke`
policy's `target.url` JSONata expression) resolves to the operation's
path only — it does not serialize query-type tool arguments into a query
string. See `routing-and-jsonata.md`'s `$pathAndQuery()` section for how
this was isolated with the diagnostic `Throw` technique, and for what to
verify before attempting to build the query string back in manually (an
unfamiliar JSONata construct there can fail only at Runtime pod startup,
not at lint time).
**Practical effect:** any GET operation with query parameters works
correctly with no arguments (returns everything), but filtering,
sorting, and pagination arguments have no effect — easy to miss unless a
test specifically compares filtered vs. unfiltered results, since there
is no error and the response shape is valid either way.
**Fix:** none at the kind-file level currently confirmed safe and
general — see `routing-and-jsonata.md` for what has and hasn't worked so
far, and the safety practices for testing further attempts. When writing
tests for a GET-with-query-parameters tool, always include an assertion
that a filtered call returns a *different* result than an unfiltered
one, not just that both calls succeed — call out unfiltered-only
behavior explicitly as a known limitation in any test report rather than
treating "the call didn't error" as sufficient coverage.

---

### 🟠 `deploy-blocked` — Bare `HTTP 404` on every call to a just-published LLM provider proxy, no pod ever appears

**Where seen:** any call to the proxy's endpoint, immediately after a
publish that itself reported success.
*(Observed before 12.1.1.4, with `API`/`Runtime` CRs; not re-verified —
LLM proxies are now generated as LLM Routers by `LLMProxyGenerator` and may
run on `IdigRuntime`.)*
*(On 12.1.1.4 the secret is an LLM secret picked when registering the
provider deployment; the required data keys per provider type are in
`idig-field-notes/NOTES.md`, "LLM provider configuration".)*
**Cause:** the `apiKeySecret` referenced by the `InvokeOpenai*`/
`InvokeAzureOpenai*`/etc. policy doesn't have the required data key. This
blocks the **API CR itself** from ever becoming deployable — no `Runtime`
pod is created at all, so this doesn't look like a crash-loop (nothing to
`oc logs`) or scale-from-zero cold start (retrying doesn't help, no
matter how long you wait). The 404 is the gateway's generic
"nothing is routed here" response, with no indication a missing secret
key is the cause.
**Confirm via the `API` CR's own status, not pod logs:**
```bash
oc get api <api-name> -n <namespace> -o jsonpath='{.status.conditions}'
```
Look for `"reason":"ApiNotDeployable"` with a message like `"Secret
<name> is invalid: missing required data keys: [\"openAiApiKey\"]"`. The
`Runtime` CR's own `status.conditions` shows the same underlying error
(`"API <api-name> not deployable: Secret ... is invalid: ..."`).
**Fix:** add the missing key to the secret (see
`reading-secrets-safely.md` for how to inspect a secret's keys without
exposing its values), then republish to force re-reconciliation — fixing
the secret alone, without a republish, was observed to leave the `API` CR
stuck on its old, stale status condition rather than being picked up
automatically.

---

### 🔴 `runtime-crash` — `deserialize error: expected value at line 1 column 1` (inside a `LuaScript`)

**Where seen:** `json.decode(...)` call inside a `LuaScript` policy,
processing an HTTP response body.
**Cause:** `Message.body:read()` returned a `Buffer` object, and the
global `tostring()` function was called on it (producing a useless
pointer-shaped string like `"userdata: 0x..."`), which was then fed to
`json.decode()`.
**Fix:** use the `Buffer`'s own `:tostring()` **method**, not the global
`tostring()` **function**:
```lua
local body = msg.body:read()
local body_str = (type(body) == "string") and body or body:tostring()
```

---

### 🔴 `runtime-crash` — `error converting Lua userdata to string` (inside a `LuaScript`)

**Where seen:** `context:create_message(name).headers:set(key, value)`.
**Cause:** calling `:set()` on the `headers` of a message that was just
created via `create_message` — its headers aren't initialized as a
settable object yet.
**Fix:** assign a full table instead of calling `:set()`:
```lua
local msg = context:create_message("name")
msg.headers = { ["Content-Type"] = "application/x-www-form-urlencoded" }
```
`:set()` works fine on an *existing* message (e.g. the real `request`).

---

### 🟡 `runtime-silent` — Every `tools/call` returns `{"detail":"Not Found"}`, but `initialize`/`tools/list` work fine

**Where seen:** MCP handshake succeeds (`initialize` returns 200 with
server info, `tools/list` returns the full tool catalog), but every
`tools/call` — regardless of which tool, read or write — comes back
`isError: false` with `content` literally `{"detail":"Not Found"}`. The
pod stays healthy throughout; there's nothing to see in `oc logs`.
**Cause:** the `Invoke` policy's `target.url` (JSONata-typed,
`urlType: jsonata`) has a trailing slash on the base host, e.g.:
```jsonata
'https://backend-host.example.com/' & $pathAndQuery()
```
`$pathAndQuery()` itself already returns a leading-slash path (e.g.
`/tasks`), so the concatenation produces a **doubled slash**
(`https://backend-host.example.com//tasks`), which the backend's own
router treats as an unmatched path and answers with a plain 404 — a
response the gateway faithfully passes back as a well-formed
(non-error) MCP tool result, so it never looks like a gateway fault.
**How this was isolated:** confirmed the MCP protocol layer was healthy
(clean `initialize` + `tools/list`), then confirmed the 404 was
backend-side and path-shaped, not an MCP/auth issue, by hitting the
backend host directly with `curl` at a few candidate paths (`/`, root
API prefix, a guessed resource path) and getting the same bare
`{"detail":"Not Found"}`/404 shape back independent of MCP entirely.
**Fix:** drop the trailing slash from the literal base URL in the
`Invoke` policy's `target.url` JSONata expression:
```jsonata
'https://backend-host.example.com' & $pathAndQuery()
```
Republish. This is a one-character diff with a 100%-of-calls blast
radius — worth grepping every `Invoke` kind file's `target.url` for a
trailing slash before the base string whenever this signature shows up.

---

### 🟡 `runtime-silent` — `Unsupported model: <id>` on a native Anthropic LLM proxy

**Where seen:** `POST /v1/messages` returns `400 {"type":"error","error":{"type":
"invalid_request_error","message":"API error for anthropic (status 400): Unsupported
model: claude-…"}}` for a model that the catalogue offers and that is configured
in the router (✅ runtime 12.1.1.4.90, 2026-12-24).
**Cause:** the runtime's embedded model registry (`idig-litellm-rs`) doesn't know
the model and rejects it before calling Anthropic. The registry is frozen at
build time, while discovery is live.
**Confirm:** the same key and model work against `api.anthropic.com` directly,
and an older model (e.g. `claude-sonnet-5-5`) works through the proxy.
**Fix:** none on the gateway side. Use a model the runtime knows, wait for a
runtime upgrade, or try a `custom` provider on Anthropic's OpenAI-compatible
endpoint (untested). See `idig-field-notes/NOTES.md`, "Native Anthropic provider".

---

### 🟡 `runtime-silent` — `"stream": true` gets a single JSON response (native Anthropic)

**Where seen:** a streaming `/v1/messages` request answered with HTTP 200, one
complete message, no `Content-Type` header and no SSE events, although the
router has `streaming: true`.
**Cause:** not determined. Streaming works on OpenAI-compatible providers.
**Fix:** none known. Tell callers that streaming isn't available on this provider type.

---

### ⚪ `client-side` — `429 Token limit exceeded (plan-quota-token-limit): N tokens per window`

**Where seen:** an LLM proxy with the generated plan `Quota`. The body is plain
text, with `retry-after` and `connection: close`.
**Cause:** the plan quota is working as configured, but it is **one counter for
the whole plan**, not one per subscriber, and it counts input + output tokens.
A subscriber that has barely made any calls can get this 429 because another
application used the window.
**Fix:** size the plan quota as a global ceiling. Per-consumer token limits are
not possible on 12.1.1.4 (see next entry).

---

### 🟡 `runtime-silent` (fail closed) — Every LLM proxy call returns `500` after adding a `TokenLimit` with `dynamicValue`

**Where seen:** a `TokenLimit` in an LLM proxy sequence with `dynamicValue` set to
`$header('request','X-IBM-Client-Id')` or `$variable('agw_subscribed_escaped')`.
Runtime log: `JSONata expression (dynamicValue for limit <name>) resulted in no match`.
**Cause:** the expression is evaluated when the tokens are recorded, after the
upstream call, where these values are not available. The model has already been
called and billed when the 500 is returned.
**Fix:** remove the `dynamicValue` (or the policy) and republish. No working
per-consumer key was found.

---

### 🟡 `runtime-silent` — MCP tool error `dynamicValue for limit quota-rate-limit … resulted in no match`

**Where seen:** an MCP server published without a `Plan` and secured by OAuth (no
subscription). Every `tools/call` returns this as `isError: true`.
**Cause:** publish adds a "Default Plan" whose quota is keyed on `$groupId()`,
which is empty without a subscription.
**Fix:** add an explicit `Plan` (`qos.withQuota.unlimited: {}` or a real quota) and republish.

---

### 🟡 `runtime-silent` — Backend says `Missing bearer token` after a successful `TokenExchange`

**Where seen:** MCP server with `TokenExchange` before `Invoke` (✅ 12.1.1.4). The
exchange succeeds, but the backend receives no `Authorization` header.
**Cause:** the MCP `Invoke` doesn't forward the header set by `TokenExchange`.
**Fix:** a `Set` right after `TokenExchange`: `messageHeader` `action: set`,
`headerName: Authorization`, `value: "$header('request', 'Authorization')"`,
`valueType: jsonata`. See Pattern 3b in `idig-field-notes/NOTES.md`.

---

### 🟡 `runtime-silent` — `401 Token is not active` for a valid Keycloak token (OAuth2 introspection)

**Where seen:** `Authenticate` (oauth2) on an `IdigOAuthProvider` that uses Keycloak
introspection. The token is valid, unexpired and has the right audience.
**Cause:** Keycloak answers `active=false` when the introspecting client is not in
the token's audience.
**Fix:** use introspection credentials of a client that is in the audience. Then
restart the runtime deployment: running pods keep the old secret.

---

### 🟠 `deploy-blocked` — Bare `500` on every call, `IdigRuntime` `DependencyNotReady: TlsClientProfile … not found`

**Where seen:** an MCP server referencing an `IdigOAuthProvider` created through the
broker route `/idig-broker/oauth-provider-create`. The provider itself shows `Ready`.
**Cause:** the provider CR got a wrong technical TLS profile name (e.g.
`sample-tls-cl-<wrong-hash>`).
**Confirm:** `oc get idigoauthprovider <name> -o yaml | grep -i tls` vs `oc get tlscp`.
**Fix:** patch both `tlsClientProfile` fields of the provider to the real CR name.

---

### 🟡 `runtime-silent` — `401 agentDispatcher: a verified Agentic-Token is required`

**Where seen:** a partner whose `API` CR was hand-patched to `identityMode: token`
with `extractIdentity`/`authenticate` jwt steps, and a valid JWT in `Agentic-Token`.
**Cause:** the dispatcher doesn't find the verified identity without
`identityNamespace` (undocumented) matching the namespace of the jwt steps.
**Fix:** add `identityNamespace: <namespace>` to `agentDispatcher` and
`namespace: <namespace>` to both jwt steps. The patch is lost on every republish.

---

### ⚪ `client-side` (transient) — `500 Internal Server Error` on every call to a just-published LLM proxy

**Where seen:** the first calls right after the first publish, even without
credentials. The `IdigRuntime` is `Ready` with 0 replicas.
**Cause:** the runtime was still starting from zero. About 30–40 s later the
same calls gave the expected 200/401/400.
**Fix:** wait and retry. If it lasts more than a minute, check rollout health and
the `IdigRuntime` conditions.

---

### ⚪ `client-side` — RFC 8693 token-exchange call rejected by the identity provider

**Where seen:** any deployment built with the `oauth2-token-exchange`
skill's `LuaScript`-based delegated-exchange pattern (Pattern 3 in
`idig-field-notes/NOTES.md`), where the exchange call to the identity
provider fails. On `apic` ≥ 12.1.23 / IDIG 12.1.1.4 the native
`TokenExchange` policy + `IdigOAuthProvider` replace that pattern; this
entry only applies to deployments still using the `LuaScript` version.
**Not covered here:** this failure mode is specific to the token-exchange
pattern and its identity-provider configuration, not general IDIG
behavior — see `oauth2-token-exchange/SKILL.md`'s Step 4/5 warnings and
`oauth2-token-exchange/references/keycloak-setup.md`'s "Common failure
points" table for the full diagnosis (missing audience-granting scope at
the caller's own token request, the two exchange-scope values being
mixed up, or `Invoke`'s HTTP verb not set to `POST`).

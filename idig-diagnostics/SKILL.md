---
name: idig-diagnostics
description: Diagnose IBM DataPower Interact Gateway (IDIG) deployments after publish — MCP servers and LLM proxies alike. Use this skill whenever a just-published or just-republished IDIG asset needs to be confirmed healthy before testing, when a live call is failing or being routed unexpectedly, when a policy crash-loops a pod, or when you need to understand IDIG's own cluster-side behavior (IdigRuntime/MCPTool/Gateway custom resources, scale-from-zero, assembly compilation, analytics). Triggers on phrases like "check if the deployment is ready", "why is this call failing", "diagnose this MCP server", "the pod is crash-looping", "check the rollout", "read the logs for this runtime", "why was this request routed here", "check the analytics trace for this call". Requires direct `oc`/`kubectl` access to the OpenShift/Kubernetes cluster hosting IDIG — this skill cannot function through MCP tools alone, unlike every other skill in this collection.
---

# IDIG Diagnostics

> **Revalidated** on IDIG 12.1.1.4 (console) / NanoGatewayCluster 12.1.1.5,
> OpenShift, 2026-12-24. Key changes from earlier versions: MCP servers run
> on an **`IdigRuntime`** (`irt`), not a `Runtime`; traffic enters through a
> Gateway API `Gateway` that must be programmed; tools keep their source
> names; query parameters are passed through.

Post-publish verification and live troubleshooting for anything running on
IBM DataPower Interact Gateway (IDIG) — MCP servers and LLM/API proxies
alike. This is the only skill in this collection that requires direct
`oc`/`kubectl` access to the cluster hosting IDIG; every other skill works
through `apic`/MCP tools alone. Without cluster access, the Interact
Gateway MCP server's `GetAIInventory` (status and diagnostics per asset)
is the best available signal.

> **Hard requirement:** confirm `oc whoami` (or `kubectl` equivalent)
> succeeds against the right context before starting. If cluster access
> isn't available, say so explicitly and fall back to whatever the MCP
> tools can report (which is currently very little — see
> [`references/idig-architecture.md`](references/idig-architecture.md) for
> the known gap) rather than guessing.

> **Read-only by default.** This skill inspects cluster state; it does not
> modify it. If a fix requires changing a Kubernetes resource directly
> (not through republishing a project), stop and confirm with the user
> first — the normal path for any config change is still to edit the
> project's kind files and republish, not to hand-edit the cluster.

---

## The iteration loop — run this as one sequence, not three separate checks

When iterating on a policy fix (edit a kind file → republish → verify),
run Steps 0 and 5 below as a **single uninterrupted sequence** once the
user confirms a republish happened — don't treat rollout health, log
reading, and smoke testing as three separate things to be asked about
individually. Concretely, on being told "republished" / "done" / "fait":

1. Poll rollout health (Step 0) until converged or clearly stuck — no
   need to report back after just this step if it converges normally.
2. If stuck (crash-loop), go straight to reading logs (Step 3) and report
   the actual error — don't re-poll rollout health hoping it resolves on
   its own.
3. If converged, immediately run the relevant smoke test(s) (Step 5) —
   don't wait for a separate "now test it" prompt.
4. Report the *outcome* of the whole sequence in one message: converged
   status, test result(s), and next step if something's still wrong.

This loop is the expected default behavior after every republish in this
skill's scope — treating each of the three checks as independent,
separately-confirmed steps is slower and produces the same result with
more back-and-forth.

---

## Step 0 — Never test a deployment without confirming it's actually live

**This is the single most important rule in this skill.** A `PublishProject`
success response only means the API call succeeded — it says nothing about
whether the resulting pod(s) ever became healthy. Testing against a
deployment that's still rolling out (or stuck) produces a **false
negative that looks exactly like a passing baseline** — a stale pod
serving old code returns normal `200`s, giving zero indication anything is
wrong. Load [`references/rollout-health.md`](references/rollout-health.md)
and follow it — in short:

1. Once per cluster, check the entry layer: the `Gateway` `idig-nanogw`
   must be `PROGRAMMED True` and the Service `idig-nanogw-nanogw-svc` must
   exist. Otherwise every call is cut at the TLS layer.
2. Find the `IdigRuntime` for the MCP server
   (`oc get irt -n <namespace> -l apic.ibm.com/mcp-server-name=<name>`).
3. Wait for `Ready=True`, a pod `1/1 Running`, and `status.hash` equal to
   the Deployment's `config-hash` annotation. If a new pod isn't `Ready`
   yet while an old one is still `Running`, assume traffic is still being
   served by the **old** code.
4. Only once fully converged, treat any test result as evidence about the
   newly published behavior.

Don't skip this even for a "quick check" — it's the fastest way to burn an
entire debugging session chasing a bug that isn't there.

---

## Step 1 — Identify what you're diagnosing

| You have | Find the runtime with |
|---|---|
| A gateway endpoint URL | The subdomain segment matches `spec.mode.mcpServer.routing.subdomain` on the `IdigRuntime` (MCP) or `spec.mode.apiRouter.routing.subdomain` (API/LLM proxy) |
| An MCP server name | `oc get irt -n <namespace> -l apic.ibm.com/mcp-server-name=<name>` |
| A `client_id` that's failing | Not visible on the `IdigRuntime` directly — check the plan/subscription first (see [`references/idig-architecture.md`](references/idig-architecture.md#plans-and-subscriptions)) |

Determine the asset's **mode** — it changes which policies are even valid
and how routing works:

- **MCP Server mode** (`spec.mode.mcpServer`, on an `IdigRuntime`) — tools
  are separate `MCPTool` CRs, each with its own compiled per-tool assembly
  (`oc get mcptools -n <namespace>`); the server-level part
  (`ExtractIdentity`, `Authenticate`) sits on the `IdigRuntime`. Routing
  by tool identity must use `$telemetry('mcp_tool_name')`, never
  `$body('request')` — see
  [`references/routing-and-jsonata.md`](references/routing-and-jsonata.md).
  `OperationSwitch` is **not usable** in this mode (confirmed: publish
  fails with `"Operation Switch can only be configured while in Api
  gateway mode"`).
- **API Router / apiRouter mode** (`spec.mode.apiRouter`) — the classic
  REST/LLM-proxy shape *(12.1.1.3; ✅ on 12.1.1.4 an LLM proxy is an `IdigRuntime` in
  `apiRouter` mode, routed internally by an `LLMRouter` policy — no
  `OperationSwitch` or `InvokeOpenai*` policies; find it with
  `oc get irt -l apic.ibm.com/product-name=<proxy>`)*. Routing is via `OperationSwitch` on `verbPath`
  (path + HTTP verb), and the compiled assembly lives directly on the
  `API` CR (`oc get api -n <namespace>`).

---

## Step 2 — Read the compiled assembly, not just your source YAML

The kind files you authored are a *request*; the cluster's compiled
assembly (on the `MCPTool` CR for MCP mode, or the `API` CR for apiRouter
mode) is what's *actually running*, after `$ref` resolution, defaults, and
gateway-specific compilation. These frequently differ from what you'd
expect — always check the compiled version when a live call doesn't behave
as the source YAML suggests.

```bash
# MCP mode — server-level assembly, plans, routing
oc get irt <irt-name> -n <namespace> -o yaml

# MCP mode — per-tool compiled assembly
oc get mcptools <tool-cr-name> -n <namespace> -o yaml

# apiRouter mode — whole-API compiled assembly
oc get api <api-name> -n <namespace> -o yaml
```

Things only visible here, not in your source kind files:
- The real, enforced plan name (`spec.mode.mcpServer.plans[].name` on the
  `IdigRuntime`) — on 12.1.1.4 it is the generated `Plan` asset's name
- The real TLS client profile CR behind a published profile name (e.g.
  `sample-tls-client-profile:1.0.0` → `sample-tls-cl-<hash>`)
- `status.dependencies` — which secrets, TLS profiles, OAuth providers,
  rate-limit aliases this asset actually resolved, and whether resolution
  succeeded
- `status.conditions` — deployment-blocking errors (e.g. a secret missing
  a required key) that never surface through the publish response at all

---

## Step 3 — If a pod is crash-looping, read its logs

```bash
oc get pods -n <namespace> | grep <irt-name>
oc logs <pod-name> -n <namespace> --previous --tail=50
```

A crash-looping pod means the **compiled assembly itself is invalid at
runtime** — this is distinct from a request-time failure (Step 4). Common
causes and their exact log signatures are catalogued in
[`references/troubleshooting-signatures.md`](references/troubleshooting-signatures.md) —
check there before treating an error as novel. Two easy traps:

- **A crash at startup that names a TLS client profile** (`no CA bundle at
  .../ca.crt`) means the profile referenced by an `Invoke` has no CA — see
  `troubleshooting-signatures.md`.
- **`AssemblyContext is missing GTID`** is a benign `ERROR`-level line seen
  around `LuaScript`'s `context:run_action("invoke-...")` calls. It does not
  correlate with actual failure — don't chase it.
- Log level: `IdigRuntime` defaults to `logLevel.all: info` on 12.1.1.4.
  The older `Runtime` defaulted to `error` only, which silently dropped
  `console.info(...)` from a `LuaScript`. Check `spec.logLevel` before
  relying on `console.info`.

---

## Step 4 — If a request fails or routes unexpectedly, trace it end-to-end

A request that returns an unexpected result (wrong tool routed to, wrong
scope enforced, silently no-op rate limit, etc.) without crashing the pod
needs a different technique than Step 3 — the assembly is valid, it's just
not doing what you expect.

1. **Check the response body, not just the HTTP status.** MCP tool errors
   (auth denial, rate limit exceeded, scope mismatch) are frequently
   returned as `HTTP 200` with `result.isError: true` in the JSON-RPC
   body — never assume a `200` means success, or that a non-`429` means a
   rate limit didn't trigger. See
   [`references/smoke-tests.md`](references/smoke-tests.md).
2. **Pull the live analytics trace for that exact transaction** — this is
   the fastest way to see *which policy* rejected the call and why,
   without redeploying anything. See
   [`references/analytics-traces.md`](references/analytics-traces.md).
3. **If you need to know what a JSONata expression actually evaluates to
   at a given point in the assembly** (e.g. "does `$telemetry(...)`
   really return what I think it does here?"), the fastest live technique
   is a temporary diagnostic `Throw` policy with `messageType: jsonata`
   whose `message` dumps the expression(s) in question, wrapped in
   `$string(...)`, into the error text — then read that error text from a
   live test call. This is dramatically faster than guess-and-republish
   cycles. Full pattern in
   [`references/routing-and-jsonata.md`](references/routing-and-jsonata.md).
   **Remove the diagnostic `Throw` once done** — it's a debugging aid, not
   a permanent fixture.

---

## Step 5 — Run the standard smoke-test checklist

Once the rollout is confirmed healthy (Step 0), run this before declaring
a secured MCP server or LLM proxy done. Full checklist with copy-adapt
test code in [`references/smoke-tests.md`](references/smoke-tests.md):

1. No credentials → expect rejection
2. Valid credentials → expect success + (for MCP) a `Mcp-Session-Id`
   response header
3. `tools/list` (MCP) → confirm tool count and the callable names (on
   12.1.1.4, the source names)
4. Per scope/permission tier: one call that should succeed, one that
   should be denied, using a credential scoped to *only* that tier
5. Rate limiting — **only if the user explicitly asked to verify it**, not
   merely because a `Quota`/`RateLimit` object exists (every generated MCP
   project gets a default `Quota` whether or not anyone asked for
   rate-limit testing). When it's actually in scope: enough rapid calls to
   cross the threshold — checking the response **body**, not the HTTP
   status (see Step 4.1)

---

## Reference files

- [`references/idig-architecture.md`](references/idig-architecture.md) —
  how IDIG actually works under the hood: `IdigRuntime`/`MCPTool`/`Gateway`
  CRs, split assembly, scale-from-zero, plans/subscriptions, tool names,
  what's available without cluster access
- [`references/rollout-health.md`](references/rollout-health.md) — Step 0
  in full: entry-layer check, `IdigRuntime` convergence, scale-from-zero
- [`references/routing-and-jsonata.md`](references/routing-and-jsonata.md) —
  how to trace and debug assembly-level routing decisions (`Switch`,
  `OperationSwitch`), the `$telemetry('mcp_tool_name')` vs
  `$body('request')` distinction, and which JSONata functions are
  confirmed unavailable in MCP Server mode
- [`references/analytics-traces.md`](references/analytics-traces.md) —
  reading IDIG's own Discover/analytics UI and API event records to see
  exactly which policy handled or rejected a specific transaction
- [`references/smoke-tests.md`](references/smoke-tests.md) — the full
  post-publish smoke-test checklist with copy-adapt test code, including
  the `isError`-not-HTTP-status rate-limit signature, and a separate
  checklist for LLM proxies (one call per model, streaming, cache mixing
  models, PII, the global plan token quota)
- [`scripts/mcp_client.py`](scripts/mcp_client.py) — reusable MCP client
  (session lifecycle, both auth models, SSE parsing, cold-start-aware
  retry on `initialize`) — use this directly instead of rewriting an MCP
  test client from scratch; usable both as a library and as a standalone
  CLI smoke-test tool
- [`references/reading-secrets-safely.md`](references/reading-secrets-safely.md) —
  how to inspect or extract a Kubernetes secret's value (e.g. for a
  negative-auth test) without ever printing it to the terminal
- [`references/troubleshooting-signatures.md`](references/troubleshooting-signatures.md) —
  catalogue of known error signatures (crash-loop messages, TLS profile
  without CA, `Gateway` never programmed, empty-body 401s, Anthropic
  `Unsupported model`, `TokenLimit`/`dynamicValue` 500s, `TokenExchange`
  token not forwarded, Keycloak introspection, etc.) mapped to
  root cause and fix

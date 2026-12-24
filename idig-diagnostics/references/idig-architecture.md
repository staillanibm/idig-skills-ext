# IDIG Architecture — What's Actually Running on the Cluster

Background knowledge for making sense of `oc get`/`oc logs` output when
diagnosing an IDIG deployment. This is about the platform's own behavior,
not about how to write kind files (see `asset-manager` and the Interact
Gateway MCP server's `RestToMCPGenerator` for that).

> **Revalidated** on IDIG 12.1.1.4 (console) / NanoGatewayCluster 12.1.1.5,
> OpenShift, 2026-12-24, with a subscription-secured MCP server. Statements
> marked *(not re-verified)* come from an earlier version and have not been
> checked again.

## The compiled assembly vs. your source kind files

What you author (`invoke-xxxx.yaml`, `Authorize-xxxx.yaml`, etc.) is a
*request*. What actually runs is compiled onto cluster resources after
`$ref` resolution. For an MCP server, the assembly is **split in two**:

| Where | What it holds |
|---|---|
| `IdigRuntime` → `spec.mode.mcpServer.assembly` | The server-level part of the policy sequence (observed: `ExtractIdentity`, `Authenticate`), plus `plans`, `routing`, `subscriptionService`, `tools` |
| `MCPTool` (one CR per tool) → `spec.assembly` | The per-tool part: the plan `Quota` compiled as a `rateLimit`, the request mapping generated from the tool's `x-api-binding` (path, method, query parameters, `Accept` header), then `Authorize`, `SetAuthorization`, `Invoke` and a final `parse` |
| `API` (apiRouter mode, LLM/API proxies) | The compiled API. ✅ On 12.1.1.4 an LLM proxy runs on its own `IdigRuntime` in `spec.mode.apiRouter` (label `apic.ibm.com/product-name=<proxy>`, routing subdomain `<proxy>-<catalog>-<org>`, base path `/1.0.0` + the proxy's `basePath`), autoscaled like MCP servers. The `API` CR (same name as the `IdigRuntime`) carries the assembly, a ConfigMap with the OpenAPI definition (`/chat/completions`, `/responses`, `/embeddings`, `/models`, …) and `status.dependencies` (required secret keys, TLS profiles, plans). |

Read the compiled version when a live call doesn't behave as the source
YAML suggests:
```bash
oc get irt <irt-name> -n <namespace> -o yaml          # server level, plans, routing
oc get mcptools <tool-cr-name> -n <namespace> -o yaml  # per-tool assembly
```

It is the only authoritative source for:
- the real plan name (`spec.mode.mcpServer.plans[].name` on the `IdigRuntime`);
- the real TLS client profile CR name (the published name
  `sample-tls-client-profile:1.0.0` compiles to `sample-tls-cl-<hash>`);
- `status.dependencies` on each `MCPTool` — which secrets (with their
  required/optional keys), TLS profiles, OAuth providers and rate-limit
  aliases the tool resolved;
- `status.conditions` — deployment-blocking errors that never surface
  through the publish response.

## Custom resources you'll encounter

| CR | What it represents |
|---|---|
| `IdigRuntime` (`irt`, `idig.datapower.ibm.com`) | One per published MCP server. Owns the Deployment, Service and pods (same name as the CR). Config comes from `IdigRuntimeConfig` `idig-nanogw-proxy-runtime-config`. `status.replicas` is top level; `status.hash` must match the Deployment's `idig.datapower.ibm.com/config-hash` annotation once a change has rolled out. Reconciled by `idig-gw-operator` every 60 s. Default `logLevel.all: info`. |
| `MCPTool` (`mcpt`) | One per tool, owned by the `IdigRuntime` (`ownerReferences`). CR name is the truncated, lowercased tool name plus a hash (e.g. `listtasks-7d5ac-4928ce4e29e997ac`); the `apic.ibm.com/mcp-tool-name` label carries another hashed form. These are internal identifiers only — see "Tool names" below. |
| `Runtime` (`rt`, `nano.datapower.ibm.com`) | On 12.1.1.4 only the shared entry runtime `gw-idig-nanogw` (Deployment `dpn-rt-gw-idig-nanogw`), created when the `Gateway` is programmed. MCP servers no longer run on `Runtime`. LLM/API proxies may still use `Runtime`/`API` *(not re-verified)*. |
| `Gateway` / `GatewayClass` (`gateway.networking.k8s.io`) | Entry layer. `GatewayClass` `idig-nanogw-idig-gateway` (controller `nano.datapower.ibm.com/gateway-controller`, running inside `idig-gw-operator`). `Gateway` `idig-nanogw` (HTTPS listener 443, TLS server profile `idig-nanogw-tls-server-profile`) is created by `mgmt-proxy` at the first publish; once programmed, it creates the Service `idig-nanogw-nanogw-svc` that the wildcard route `idig-nanogw-nanogw` targets. |
| `AutoScaleConfig` (`asc`) | `nanogw-idigruntime-default-asc` governs every `IdigRuntime` (from zero to 1, HPA 1–3, to zero after 60 s idle). `nanogw-default-asc` governs `Runtime`s. |
| `Assembly` (`asm`) | A separately tracked compiled policy chain, one per published server. Can accumulate stale entries across repeated publishes *(not re-verified)*. |
| `TlsClientProfile` (`tlscp`) | Cluster-side TLS profile. The CR name (`sample-tls-cl-<hash>`) is not derivable from the published-asset name used in kind files (`sample-tls-client-profile:1.0.0`); read it from the compiled `MCPTool`. **A profile with no CA source (`secret` or `serverAuth.caSourceRefs`) and `insecureSkipVerify: false` crash-loops every runtime that references it** — there is no implicit fallback to system CAs. On the environment tested, the IDIG-provided sample profile was in that state. The CR is managed by `mgmt-proxy` (server-side apply). |
| `OAuthProvider` (`oap`, `nano.datapower.ibm.com`) | Cluster-side OAuth provider for `Authenticate`/`Authorize`. Not creatable by any skill here. **Two names are in play:** the technical CR name (`metadata.name`, often hash-suffixed) vs. the logical name used in kind files. A logical name differing from the CR name has been observed to resolve correctly at compile time; the mechanism is not understood. Never substitute the technical CR name for the logical name; ask for the logical name *(not re-verified on 12.1.1.4)*. |
| `IdigOAuthProvider` (`ioap`, `idig.datapower.ibm.com`) | Same fields as `OAuthProvider` plus `spec.tokenExchange` (STS token endpoint, actor credential). Referenced by the native `TokenExchange` policy (`apic` ≥ 12.1.23). |
| `AgentConfig` (`agc`) | Per-agent assembly, dispatched on the `Agentic-Caller-ID` header (or a configured override). New on 12.1.1.4; not exercised yet. |
| `IdigRuntimeConfig` (`irtc`), `RuntimeConfig` (`rtc`) | Image and base config for `IdigRuntime` / `Runtime`. |

## Tool names (MCP Server mode)

On 12.1.1.4 the callable tool name **is the source name** from the
`MCPTools` kind file (the OpenAPI `operationId`): `listTasks` stays
`listTasks` in `tools/list` and in `tools/call`. Earlier versions renamed
every tool (`listtasks-<hash>`); code, `Switch` conditions or tests written
for that renaming must be revisited. Always confirm the callable names with
a live `tools/list`.

What `$telemetry('mcp_tool_name')` returns on 12.1.1.4 (source name or an
internal hashed name) has **not** been re-verified — check it with the
diagnostic `Throw` technique (`routing-and-jsonata.md`) before relying on it.

## Plans and subscriptions

- The generator now emits an explicit `Plan` asset (e.g.
  `tasks-mcp-plan-k0riz`) referenced by the `MCPServer`; that asset name is
  the real, enforced plan name (`spec.mode.mcpServer.plans[].name` on the
  `IdigRuntime`, with one tool selector per tool).
- Pass `plan_name` and `mcpserver_version` explicitly to
  `CreateSubscriptionForPublishedAsset`. Doing so worked first time. On
  earlier versions, omitting them led to a guessed plan name
  (`Security failure: No matching plans.` at call time) or a version
  mismatch (bare `401` with an empty body).
- The subscription service is reached by the runtime itself
  (`spec.mode.mcpServer.subscriptionService`); invalid or missing
  subscription credentials get a transport-level `401` on `initialize`.

## Two MCP servers exposing the same operation *(not re-verified)*

On an earlier version, two projects wrapping the same operation collapsed
onto the same `MCPTool` CR, with both owners in `ownerReferences` and the
last publish winning. On 12.1.1.4 `MCPTool` names include a hash and each
tool is owned by a single `IdigRuntime`; whether the collision still
happens is unknown. Check `ownerReferences` if two projects might share
operations.

## Without cluster access

- The Interact Gateway MCP server's `GetAIInventory` lists every deployed
  asset with its status (`in-progress`, `published`, `failed`),
  diagnostics and endpoint — a first signal, but it says nothing about pods
  or the entry layer.
- `interact-gateway-cli` (`mcp-servers list`, `manage-projects publish|delete`)
  covers listing and (re)publishing.
- An MCP handshake via `MCPToolsList` can indicate liveness, but a failure
  there cannot distinguish a misconfiguration from a cold start or a broken
  entry layer. Say so explicitly rather than treating an ambiguous result as
  a diagnosis.

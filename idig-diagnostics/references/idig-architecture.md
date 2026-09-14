# IDIG Architecture — What's Actually Running on the Cluster

Background knowledge for making sense of `oc get`/`oc logs` output when
diagnosing an IDIG deployment. This is about the platform's own behavior,
not about how to write kind files (see `asset-manager`/`rest-to-mcp-
generator` for that).

## The compiled assembly vs. your source kind files

What you author (`Invoke-xxxx.yml`, `Authorize-xxxx.yml`, etc.) is a
*request*. What actually runs is compiled onto a cluster resource after
`$ref` resolution:

| Mode | Where the compiled assembly lives |
|---|---|
| MCP Server (`spec.mode.mcpServer`) | One `MCPTool` custom resource **per tool** — `oc get mcptools -n <namespace>` |
| API Router / apiRouter (`spec.mode.apiRouter`) | One `API` custom resource for the whole API — `oc get api -n <namespace>` |

These frequently differ from naive expectations of the source YAML. Always
read the compiled version (`oc get <mcptools|api> <name> -n <namespace> -o
yaml`) when a live call doesn't behave as expected — it's the only
authoritative source for:

- The real gateway-assigned tool name (see "Tool name rewriting" below)
- The real enforced plan name (`spec.mode.mcpServer.plans[].name`)
- `status.dependencies` — which secrets, TLS profiles, OAuth providers,
  rate-limit aliases actually resolved
- `status.conditions` — deployment-blocking errors invisible from the
  publish response itself (e.g. `"Secret X is invalid: missing required
  data keys: [...]"`)

## Custom resources you'll encounter

| CR | What it represents |
|---|---|
| `Runtime` (`rt`) | One per published MCP server or API. Owns the Deployment/pods. `spec.mode.mcpServer` or `spec.mode.apiRouter` tells you which mode. `status.deployment` is the rollout status (see `rollout-health.md`). |
| `MCPTool` | One per tool, in MCP Server mode only. Owned by the `Runtime` (`ownerReferences`) — deleting the `Runtime` cascades to delete all its `MCPTool`s. **CR names/identity appear to be derived from the operation itself (path/method/spec), not from the project or namespace publishing it** — two distinct projects exposing the same underlying operation (e.g. two MCP servers both wrapping `GET /tasks`) have been observed to collapse onto the *same* `MCPTool` CR, with both `Runtime`s listed in `ownerReferences`. The most recently published project's compiled assembly wins on the shared CR — meaning publishing a second, unrelated project can silently change what an existing, already-published project actually serves. Confirm via `ownerReferences` and the compiled `spec.assembly` on the CR if two projects might share operations; don't assume project boundaries on the gateway match project boundaries in the workspace. |
| `API` | The whole compiled API, in apiRouter mode only. |
| `Assembly` | A separately-tracked compiled policy chain. Can accumulate stale entries across repeated publish attempts of the same project (owned by the shared gateway resource, not by your `Runtime`, so they aren't cleaned up automatically when a `Runtime` is deleted). |
| `TlsClientProfile` | Cluster-side TLS profile. The CR name is an auto-generated hash (e.g. `sample-tls-cl-<hash>`) that is **not** derivable from the *published-asset* name you reference in a kind file (e.g. `sample-tls-client-profile:1.0.0`) — there is no confirmed mapping from one to the other. Don't guess a `tlsClientProfile` value from `oc get tlsclientprofile` output; ask the user or reuse a previously-confirmed value. |
| `OAuthProvider` (`oauthproviders.nano.datapower.ibm.com`) | Cluster-side OAuth provider config. Not listed by `apic schema list`, not creatable by any skill here, must be pre-provisioned out-of-band. **Two distinct names are in play, and they can differ:** the technical CR name (`metadata.name`, e.g. `sttlab-keyclo-8686144be54acd46`, what `oc get oauthprovider` shows) vs. the logical name that kind files actually put in `Authenticate.spec.operation.oauth2.providers` / `Authorize...requiredScopes[].provider`. A logical name confirmed to differ from the technical CR name has been observed to still resolve correctly at compile time (verified via the compiled `MCPTool`'s assembly, which showed the real technical CR name in its `provider:` field) — but the resolution mechanism itself is not understood. Never substitute the technical CR name for the logical name when generating a kind file; if the logical name isn't already known, it must be asked for explicitly. See `asset-manager/references/security-analysis.md`'s "Two names, not one" box for the full guidance. |

## Tool name rewriting (MCP Server mode)

The gateway renames every MCP tool at publish time — it does **not**
expose the source OpenAPI `operationId` as the callable tool name.
Observed pattern: lowercase, truncated, plus an appended hash suffix
derived from the tool's origin.

```
listTasks   →  listtasks-<hash>
createTask  →  createtask-<hash>
```

Always confirm real callable names via a live `tools/list` call (or by
reading the compiled `MCPTool` CR names directly:
`oc get mcptools -n <namespace>`) — never assume the source `operationId`
is callable as-is.

## Plans and subscriptions

- Each `Runtime` in MCP Server mode carries `spec.mode.mcpServer.plans[]`
  — this is the **real, gateway-enforced** plan name. The subscription
  tool (`CreateSubscriptionForPublishedAsset`) can construct a *guessed*
  plan name from a naming convention and report success even when that
  guess is wrong — the only way to confirm the real name is reading this
  field directly off the `Runtime` CR.
- A subscription against a wrong (guessed) plan name produces
  well-formed, real-looking `client_id`/`client_secret` that fail at
  *call* time with `"Security failure: No matching plans."` — not at
  subscribe time. If you see this error, re-check
  `spec.mode.mcpServer.plans[].name` on the live `Runtime` rather than
  assuming the credentials themselves are broken.
- Similarly, `mcpserver_version` defaults can silently diverge from the
  actually-published version if the two were derived independently
  somewhere upstream. Symptom: a bare `HTTP 401` with an **empty**
  response body (no JSON-RPC error at all) on every call, with no
  `extract_identity`-type log line on retries. Always pass
  `mcpserver_version` explicitly when subscribing, read from the
  just-published asset's own `metadata.version` — never rely on a tool's
  default.

## How to check rollout/readiness state

Direct cluster access (`oc`) is the reliable way to check rollout health —
replica count, rollout status, whether an asset is still starting up (see
`rollout-health.md` for the exact commands). This skill assumes that
access is available. If it isn't, an MCP handshake via `MCPToolsList` can
indirectly indicate liveness, though a failure there won't distinguish a
genuine misconfiguration from the asset simply not being ready yet — treat
it as a weaker signal than a direct cluster check, and say so explicitly
rather than treating an ambiguous result as a confirmed diagnosis.

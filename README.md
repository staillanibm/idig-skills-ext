# IBM DataPower Interact Gateway skills extension

> [!WARNING]
> **Use these skills only on development environments.** Never point them at a gateway or cluster
> used in production: the AI assistant publishes projects, runs live calls and reads cluster state on
> the environment it is given.

IBM publishes AI skills for API Connect and DataPower Interact Gateway (IDIG) under the name
**API Connect Flow Pilot**. This repository extends them.

- It does not replace or modify any IBM file.
- It adds three skills that you install next to the IBM skills.
- API Connect Flow Pilot has no extension hook yet, so these are separate skills, not overrides.

---

## Ambition

IBM's skills generate, lint, build and publish API Connect projects: MCP servers, LLM providers, API
proxies and their policies. This extension goes further:

1. **A feedback loop after publish.** The assistant confirms the deployment is really live, runs smoke
   tests, reads the compiled assembly, the pod logs and the analytics traces, then fixes and
   republishes on its own. A successful publish is not taken as proof that anything works.
2. **Security recipes that work end to end**: subscription, OAuth2 with per-tool scopes, OAuth2 with
   RFC 8693 token exchange (Keycloak), LLM proxy. All confirmed on a live gateway.
3. **Do's and don'ts** so the assistant gets it right the first time and diagnoses problems fast:
   lint false positives, documentation that does not match the runtime, and mistakes that pass lint,
   build and publish but fail at runtime. Each one comes with its symptom and fix.
4. **The developer keeps control.** The assistant only reads the cluster, never writes to it. It
   generates manifests for the user to apply, never prints a secret, and asks for names instead of
   guessing them.

---

## Prerequisites

### API Connect Flow Pilot

**➡ [Download Flow Pilot from IBM](https://www.ibm.com/resources/mrs/assets/DownloadList?source=WebMtds_FlowPilot&lang=en_US)**

These skills refer to IBM's skills by name (`asset-manager`, `build-project`, `lint-project`…)
and to the tools of IBM's Interact Gateway MCP server (`RestToMCPGenerator`, `PublishProject`,
`CreateSubscriptionForPublishedAsset`…). Install them in the **same skills folder**, and configure
the MCP server shipped in the Flow Pilot package (`mcp-servers/interact-gateway-onprem`).

Last revalidated on IDIG 12.1.1.4 / NanoGatewayCluster 12.1.1.5 with `apic` 12.1.23
(2026-12-24): see the markers in `idig-field-notes/NOTES.md`. `oauth2-token-exchange` still
describes the `LuaScript` approach; on IDIG 12.1.1.4 use the native `TokenExchange` policy.

### Also needed

- Everything the IBM skills need, including the **`apic` CLI**.
- For `idig-diagnostics`: **read access to the OpenShift or Kubernetes cluster** hosting IDIG
  (`oc` or `kubectl`).
- For `oauth2-token-exchange`: a **Keycloak** realm. The skill is designed for Keycloak, but it could
  be adapted to another identity provider: only the way the token exchange requests an audience is
  Keycloak-specific.
- `python3`, for the MCP test client.

---

## Installation

```bash
git clone https://github.com/staillanibm/idig-skills-ext.git
cd idig-skills-ext
cp -R idig-diagnostics idig-field-notes oauth2-token-exchange <path-to-skills>/
```

`<path-to-skills>` is the folder where the IBM skills are installed, for example `~/.bob/skills` or
`~/.claude/skills`. Repeat for each AI tool.

### Check

Ask the assistant to publish or test an MCP server. Before acting, it should read the relevant
section of `idig-field-notes/NOTES.md`.

---

## The skills

| Skill | What it does |
|---|---|
| [`idig-diagnostics`](idig-diagnostics/SKILL.md) | **Checking a deployment after publish.** Waits until the new version is really serving, reads the compiled assembly (what actually runs, not your source files), reads the logs of a crash-looping pod, traces why a request was rejected or routed elsewhere, and runs a standard smoke-test checklist. Read-only on the cluster. |
| [`oauth2-token-exchange`](oauth2-token-exchange/SKILL.md) | **Securing an MCP server with OAuth2 and token exchange (Keycloak).** Gathers the scopes per tool, generates the policies and the token-exchange script, prepares the `OAuthProvider` manifest and a Keycloak checklist for the user to apply, then tests each permission level live. |
| [`idig-field-notes`](idig-field-notes/SKILL.md) | **Field notes.** Loaded whenever an IBM API Connect skill is in use. Points the assistant to the relevant section of [`NOTES.md`](idig-field-notes/NOTES.md). |

### What the field notes cover

| Section of `NOTES.md` | About |
|---|---|
| `apic` CLI | Two `apic` binaries shadowing each other on the PATH. A lint error that is a false positive. |
| TLS Client Profile | The default profile can lack a CA: every runtime using it crash-loops (12.1.1.4 enforces server certificate checks). |
| LLM provider configuration | A working 12.1.1.4 recipe (LLM secret → provider → `LLMProxy` + `LLMRouter`, subscription-secured), declarative prices and timeouts, workarounds for an MCP tool bug with `custom` providers and for `apic` not knowing the new LLM kinds, `LLMRouter` pitfalls, migrating 12.1.1.3 projects. The native Anthropic provider: current models refused by the runtime, streaming downgraded. |
| LLM proxy policies | `ResponseCache` (mixes models, semantic threshold pitfalls), `PIIRedaction` (schema drift, US-centric phone rule, why LLM detection is weak), the plan `TokenLimit` (one counter per plan) and the failed per-consumer `TokenLimit`. |
| Partners | Header identity is only a declaration, per-agent quotas work but there is no partner-wide quota, JWT identity only through a hand patch, deleting a partner. |
| Publishing and subscribing to IDIG standalone | Publish parameters, which subscription calls work on a standalone gateway, why a publish alone is not enough to call the server, CLI login expiry, the Default Plan that breaks OAuth without a subscription. |
| Generating MCP servers from an OpenAPI spec | What the generator produces, and what to check. |
| OAuth2 / JWT security policies | Field rules for the authentication and authorization policies. |
| Per-consumer rate limiting | Values that are schema-valid but crash the pod if wrong; the new inline `RateLimit` shape of 12.1.1.4. |
| LuaScript orchestration | Lua runtime pitfalls. |
| MCP / LLM-proxy security patterns | End-to-end recipes. Pattern 1 re-verified on 12.1.1.4; Pattern 3b is the native `TokenExchange` recipe (verified with Keycloak, with its workarounds and the scope-escalation caveat), superseding the `LuaScript` Pattern 3; Pattern 4 is the 12.1.1.3 LLM proxy shape (the 12.1.1.4 recipe is under LLM provider configuration). |

### Files in `idig-diagnostics`

| File | Covers |
|---|---|
| `references/rollout-health.md` | Confirming the new version is really serving before testing it. |
| `references/idig-architecture.md` | What runs on the cluster: custom resources, scale-from-zero, plans, tool renaming. |
| `references/routing-and-jsonata.md` | Why a request was routed a certain way, and how to see what a JSONata expression returns. |
| `references/analytics-traces.md` | Reading the analytics trace to see which policy rejected a call. |
| `references/smoke-tests.md` | The post-publish test checklists, for MCP servers and for LLM proxies. On MCP, a denial often comes back as HTTP 200. |
| `references/troubleshooting-signatures.md` | Known error messages, with cause and fix. |
| `references/reading-secrets-safely.md` | Using a secret's value without ever printing it. |
| `scripts/mcp_client.py` | A ready-made MCP test client: both authentication models, session handling, cold-start retry. |

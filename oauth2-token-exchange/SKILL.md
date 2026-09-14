---
name: oauth2-token-exchange
description: Add OAuth2 audience/scope-based authorization with RFC 8693 delegated token exchange (Keycloak only) to an existing MCP server project, including per-scope routing (Switch) and guided setup of the required OAuthProvider CR and Keycloak client configuration. Use this skill when the user wants to secure an MCP server with OAuth2 scopes, add per-tool/per-route permission tiers, set up token exchange / delegation between a caller identity and a backend identity, or configure an OAuthProvider for Keycloak. Triggers on phrases like "add OAuth2 to my MCP server", "secure this with Keycloak", "add scopes for read/write", "set up token exchange", "configure OAuthProvider", or "add per-route permissions".
---

# OAuth2 Token Exchange (Keycloak)

Adds OAuth2 bearer-token authentication, audience validation, per-route
scope enforcement, and RFC 8693 delegated token exchange to an existing
MCP server project — the pattern documented as **Pattern 3** in
`asset-manager/references/mcp-security-patterns.md`.

> **Keycloak only.** This skill encodes Keycloak's specific audience
> mechanism (a client scope mapped via `oidc-audience-mapper`) directly
> into the generated `LuaScript`. Other identity providers use different
> mechanisms to grant an audience during token exchange (a `resource`
> parameter, a `.default` scope suffix, a custom authorization server,
> etc.) — none of those are implemented here. If the user's identity
> provider is not Keycloak, say so explicitly and stop before generating
> anything: *"This skill currently only supports Keycloak. Let me know
> if Keycloak is actually what's in use, or if you'd like me to adapt
> the pattern for a different provider by hand."*

---

## Prerequisites

- An MCP server project already exists with the standard 7 files from
  `rest-to-mcp-generator` (`MCPTools`, `MCPServer`, `Invoke`, `Telemetry`,
  `Quota`, `FreeFlowPolicySequence`, spec copy). If not, run that skill
  first.
- See [`../_shared/apic-cli-prerequisite.md`](../_shared/apic-cli-prerequisite.md)
  — verify the `apic` CLI before any operation.
- **`OAuthProvider` is a cluster-side custom resource, not an `apic`
  asset.** It cannot be created, listed, or verified through `apic
  schema`/`apic create` — it only exists as a Kubernetes CR
  (`oauthproviders.nano.datapower.ibm.com`) on the gateway's own
  cluster. This skill never writes to the cluster. If `oc`/`kubectl`
  read access is available, use it only to **read** the CR (via
  `idig-diagnostics`) to confirm what already exists — never to create
  or modify it. All CR creation is the user's own action, guided by a
  manifest this skill generates.

---

## Step 1 — Confirm Keycloak, gather the scope/route map

Ask the user to confirm the identity provider is Keycloak (see the
warning above — stop if it isn't).

Then ask, in one consolidated prompt:

1. **Which routes/tools need elevated access, and what scope guards each
   tier?** Don't assume a fixed read/write split — the user may want
   more than two tiers (e.g. a `tasks:delete` scope separate from
   `tasks:write`), or a split that doesn't map cleanly to HTTP method.
   Offer the OpenAPI-method-derived default as a starting point, not a
   silent decision:
   > "Based on the spec, here's a default read/write split — GET/HEAD
   > operations under `tasks:read`, POST/PUT/DELETE/PATCH under
   > `tasks:write`. Does this match what you want, or do you need
   > different tiers or a different split?"
   Present the concrete tool list per tier (using the tool's
   `operationId`/source name — the gateway-rewritten name isn't known
   until after publish) so the user is confirming something concrete,
   not an abstraction.
2. **What audience does this server's own client identity present?**
   (the client the upstream caller authenticates as, whose token this
   server's `Authenticate` policy validates the audience of).
3. **What audience/scope does the real backend require?** (the identity
   the exchanged token must carry to be accepted by the backend API).
4. **Keycloak realm base URL** (e.g. `https://keycloak.example.com/realms/<realm>`)
   — used to construct the `token`/`introspection`/`authorization`
   endpoint URLs in Step 2.

Do not proceed to generation until all of this is confirmed — a wrong
scope/route mapping here silently under- or over-restricts every tool at
once.

> **Two scopes, two different jobs — do not conflate them.** This
> pattern always involves *two* distinct Keycloak client scopes, and
> mixing them up produces a working-looking exchange call that Keycloak
> rejects with `invalid_scope`:
> - the **broker-audience scope** — requested by the *caller* at their
>   own token request (call ① in the flow diagram below), so the broker
>   client appears in the caller's token `aud`
> - the **backend-audience scope** — requested by *this skill's own
>   `LuaScript`* at the exchange call (call ②), so the *exchanged* token
>   carries the backend's audience
>
> Get both names from the user explicitly and keep them in separate
> variables throughout (e.g. `BROKER_AUDIENCE_SCOPE` and
> `BACKEND_AUDIENCE_SCOPE`) — never assume one config value found in the
> user's environment serves both purposes just because it's the only
> "audience"-shaped scope name available. If only one is given, ask for
> the other by name rather than reusing it. See `references/keycloak-setup.md`
> for the full two-call diagram.

---

## Step 2 — OAuthProvider: read what exists, offer to help create it

Before generating any kind file, the OAuth2 policies need a working
`OAuthProvider` CR to reference by name. Ask:

> "Do you already have an `OAuthProvider` configured for this Keycloak
> realm on the target cluster, or would you like help setting one up?"

> **Two names, not one — do not conflate them.** See
> `asset-manager/references/security-analysis.md`'s "Two names, not one"
> box (under the `Authenticate` section) for the full explanation of the
> technical-CR-name vs. logical-name distinction. In short: the generated
> `Authenticate`/`Authorize` files must reference the **logical name**,
> never the technical CR name found via `oc get oauthprovider` — if the
> user hasn't stated the logical name, **ask them explicitly** rather
> than substituting the technical CR name. If the two differ, proceed
> with the logical name the user gave, but flag that resolution should be
> confirmed live after publish — see the note at the end of Step 4's
> table.

**If the user has one already:** ask for its exact technical CR name
(never guess — same rule as `TlsClientProfile`, the CR name is not
derivable from anything else) so it can be inspected read-only, and
separately ask for (or confirm) the logical name per the box above — these
are two distinct answers, do not assume one from the other. If `oc` read
access is available, offer to confirm the CR exists and inspect its
`spec.remote.scopes` list (via the `idig-diagnostics` skill, read-only)
rather than trusting the name blindly — this surfaces early whether the
scopes from Step 1 are already present on the provider or still need
adding (see Step 2b).

**If the user wants help:** this skill cannot create the CR itself (no
cluster write access). Instead, generate the exact manifest for the user
to apply themselves, and walk them through it. The manifest shape below
is confirmed against a live, working Keycloak `OAuthProvider` — reuse it
as the template, substituting the user's values:

```yaml
apiVersion: nano.datapower.ibm.com/v1alpha1
kind: OAuthProvider
metadata:
  name: <provider-name>          # user's choice for the technical CR name
  namespace: <idig-namespace>    # confirm with the user; do not assume "idig"
spec:
  version: "2.1"
  remote:
    authorization:
      endpoint:
        url: <keycloak-realm-base-url>/protocol/openid-connect/auth
        urlType: plain
    token:
      endpoint:
        url: <keycloak-realm-base-url>/protocol/openid-connect/token
        urlType: plain
    introspection:
      endpoint:
        url: <keycloak-realm-base-url>/protocol/openid-connect/token/introspect
        urlType: plain
      security:
        basicAuth:
          secret: <k8s-secret-name>   # pre-existing secret, Keycloak client credentials for introspection
    scopes:
      - <scope-1>    # every scope used anywhere in Step 1's route map goes here
      - <scope-2>
```

Tell the user plainly what this requires that this skill cannot verify
or provision:
- A Kubernetes secret (referenced by `security.basicAuth.secret`) holding
  the introspection client's credentials (`username`/`password` keys),
  already created on the gateway's cluster/namespace — same contract as
  `SetAuthorization.spec.basic.secret` (see `security-analysis.md`).
- A TLS client profile if the introspection endpoint needs one — omit
  `tlsClientProfile` if the default is acceptable, but flag it as
  unverified the same way `Invoke`'s TLS profile default is flagged.
- Applying the manifest is the user's own action:
  `oc apply -f <file>.yaml` (or via whatever change-management process
  their cluster requires) — this skill only writes the file locally.

After the user confirms the CR is applied, ask them to share the exact
technical `name`/`namespace` used so it can be inspected read-only via
`oc` — don't assume the manifest was applied unchanged. Separately,
confirm what logical name the generated `Authenticate`/`Authorize` files
should reference (per the box above) — it is not safe to assume this
equals the technical CR name just because the user chose both.

### Step 2b — Scopes must be declared on the `OAuthProvider` itself

`spec.remote.scopes` is a flat list on the provider CR, separate from
which `Authorize` policy checks which scope. **Every scope used in Step
1's route map must appear in this list**, or the introspection response
Keycloak returns for it may not be trusted by the provider at all — this
is easy to miss because it's configured on the provider, not on any
`Authorize` kind file.

If the user already has a provider (first branch above), compare
`spec.remote.scopes` (read-only, via `idig-diagnostics`) against Step
1's scope list and flag any missing ones explicitly:

> "Your OAuthProvider currently lists scopes: `[...]`. Your route map
> needs `tasks:delete`, which isn't there yet. This needs to be added to
> the provider CR before publishing — I can't apply this change myself,
> but here's the exact patch to apply: ..."

Give a minimal `oc patch` or full corrected manifest, not just a
description of the gap.

---

## Step 3 — Keycloak client configuration checklist

Generate a checklist specific to the user's values from Step 1 —
adapted from the confirmed-working configuration pattern (see
`references/keycloak-setup.md` for the full worked example and the two
most common failure points). At minimum, the user needs, on the
Keycloak side (entirely outside IDIG — this skill cannot configure
Keycloak):

1. **The caller's own client** (service account enabled, token exchange
   enabled) — the identity the upstream caller authenticates as.
2. **A separate "exchange broker" client** (service account enabled,
   token exchange enabled) — the identity IDIG's `LuaScript` uses to
   perform the exchange. Never reuse the caller's own client for this.
3. **A client scope that adds the broker to the caller's token
   audience** (`oidc-audience-mapper` → broker client) — **optional on
   the caller's client, but must be explicitly requested** at the
   caller's own token request. Omitting it makes Keycloak refuse the
   exchange outright, with no indication that this specific scope was
   the cause.
4. **A client scope that grants the backend's audience** on the broker
   client (`oidc-audience-mapper` → backend audience value from Step
   1.3) — default-on for the broker is fine, but confirm it's actually
   assigned.
5. **The scopes from Step 1's route map, added to the broker client as
   optional scopes** — they do not survive the exchange automatically
   and must be re-requested explicitly at the exchange step (the
   generated `LuaScript` in Step 5 does this correctly, but the scopes
   must exist as assignable options on the broker client first, or the
   re-request silently returns a token with no usable scope).

Present this as a literal checklist the user can hand to whoever
administers Keycloak — most of these steps are not something this
skill's user necessarily has permission to do themselves.

---

## Step 4 — Generate the OAuth2 + Switch policies

Fetch every live schema first (`apic schema get <Kind> --gateway lwgw`)
— do not assume shapes from this document.

| File | Kind | Key fields |
|---|---|---|
| `extract-identity-<id>.yaml` | `ExtractIdentity` | `spec.credentialType.oauth2.httpHeader.name: Authorization` |
| `authenticate-<id>.yaml` | `Authenticate` | `spec.operation.oauth2.providers: [<provider LOGICAL name from Step 2>]`, `spec.operation.oauth2.audClaim: [<this server's own client id, from Step 1.2>]` |
| `switch-<id>.yaml` | `Switch` | Routes on `$telemetry('mcp_tool_name')` — **not** `$body('request')`, which only holds the tool's arguments at this point in the assembly, never the tool name. One `condition`/`execute` case per non-default tier from Step 1, `otherwise` for the default tier. |
| `authorize-<tier>-<id>.yaml` | `Authorize` (one per tier) | `spec.operation.oauth2.issClaim: <issuer-url>`, `spec.operation.oauth2.requiredScopes: [{provider: <provider LOGICAL name from Step 2>, scopes: [<tier's scope>]}]` |

> **Use the logical name here, never the technical CR name**, per the box
> in Step 2 — even in files generated well after Step 2, when it's
> tempting to reach for whatever name was last confirmed via `oc`. After
> publishing (Step 6), this is directly checkable: read the compiled
> `MCPTool` CR's assembly (`idig-diagnostics`, read-only) and confirm its
> `provider:` field is non-empty and the `Authorize` policy actually
> enforces a scope check — an unresolved provider name has been observed
> to still let publish/build succeed, so don't treat a clean
> lint/build/publish as proof the logical name resolved correctly.

> **`$telemetry('mcp_tool_name')` returns the gateway-rewritten tool
> name, never the source `operationId`.** The gateway renames every tool
> at publish time (lowercased, hyphenated, hash-suffixed — e.g. a tool
> whose source `operationId` is `createTask` becomes something like
> `createtask-<hash>` once published), and this is the value
> `$telemetry('mcp_tool_name')` reads — the exact suffix hash is not
> known until after publish. A `Switch` condition written as an exact
> match against the source names, e.g. `$telemetry('mcp_tool_name') in
> ['createTask', 'updateTask', 'deleteTask']`, will **never match
> anything** — it silently falls through to `otherwise` for every call,
> and this produces no error at lint, build, or publish time. The only
> symptom is a security failure discovered later: every tool in that
> case ends up gated by whichever `Authorize` policy sits in
> `otherwise`, regardless of tier.
>
> Match on a case-insensitive substring of the source name instead —
> this survives the gateway's rewriting without needing the hash suffix:
> ```jsonata
> $contains($lowercase($telemetry('mcp_tool_name')), '<source-tool-name-lowercased>')
> ```
> joined with `or` for every tool in a non-default tier. Build this
> condition from the *actual* per-tier tool list gathered in Step 1 —
> never hardcode tool names into this skill's own logic; they come from
> the project being secured, and differ on every run.
>
> After publishing, confirm the condition actually routes correctly with
> a live test per tier (Step 6) — don't treat a clean lint/build as proof
> the routing works.

**Non-obvious facts, confirmed working:**
- `Authorize.requiredScopes` is AND-only. If a tier legitimately needs
  "scope A or scope B," don't list both in one `Authorize` — generate
  one single-scope `Authorize` per acceptable scope and combine with an
  `Or` policy (see `security-analysis.md`).
- `metadata.version` must be a quoted string on every generated file
  (`version: "1.0"`, not `1.0`) — this has been observed to fail lint
  otherwise.
- Confirm `labels` placement against the live schema per kind — for at
  least one policy kind in this security family (`SetAuthorization`),
  `labels` must be nested under `metadata.labels` rather than as a
  top-level sibling of `metadata`/`spec`, even where the schema and
  other kinds in the same family are more permissive about it. If a
  `oneOf`-style lint error appears on a field that otherwise looks
  correct against its own schema, check `labels` placement first before
  assuming the field itself is wrong.

---

## Step 5 — Generate the token exchange `LuaScript`

Two thin built-in-policy files, plus the orchestration script — the
reusable shape is documented in full in
`asset-manager/references/policy-catalog.md`'s "LuaScript Orchestration"
section; this step fills in the Keycloak-specific values only.

| File | Kind | Key fields |
|---|---|---|
| `set-authorization-tokenexchange-<id>.yaml` | `SetAuthorization` | `spec.basic.secret: <broker-client-creds-secret>` (pre-existing, ask the user for the name — same contract as any other `SetAuthorization` secret), `spec.message: exchange_request` |
| `invoke-tokenexchange-<id>.yaml` | `Invoke` | `spec.input: exchange_request`, `spec.output: exchange_response`, `spec.endpoint.http.verb: POST` (see warning below), target URL = the Keycloak token endpoint from Step 2 |
| `luascript-tokenexchange-<id>.yaml` | `LuaScript` | `spec.actions` declares exactly the two files above as thin `{action-name: {$ref: ...}}` entries. `spec.source` is the RFC 8693 exchange script — see below. |

> **Set `spec.endpoint.http.verb: POST` explicitly on
> `invoke-tokenexchange-<id>.yaml`.** `Invoke` does not default to
> `POST` — leaving `verb` unset sends `GET` to Keycloak's token
> endpoint, which only accepts `POST`. This fails with `HTTP 405`,
> lints and builds cleanly, and only surfaces once a live call actually
> triggers the exchange.

The `source` script's request-body `scope` parameter must combine **the
backend-audience scope + every scope from Step 1's route map** (this is
the "re-request scopes explicitly, they don't survive the exchange"
requirement from Step 3.5):

```
scope=<backend-audience-scope> <scope-1> <scope-2> ...
```

> **This is the *backend*-audience scope from Step 1.3, not the
> *broker*-audience scope from Step 3.3.** The broker-audience scope
> belongs only in the *caller's own* token request (call ① — entirely
> outside IDIG, not something this `LuaScript` sends). Putting the
> broker-audience scope here instead of the backend-audience scope
> produces `HTTP 400 invalid_scope` from Keycloak — a response that
> looks like a Keycloak-side configuration gap (matching the "exchange
> refused outright" symptom in the failure-points table below) but is
> actually this script requesting the wrong scope. Before concluding a
> Keycloak config change is needed, double check which of the two scope
> values is actually in this line.

Base the script on `policy-catalog.md`'s LuaScript Orchestration
template, adapted for this exchange specifically:
1. Read `Authorization: Bearer <token>` from the real inbound `request`;
   `error(...)` loudly if missing or not a Bearer token.
2. Build the form-urlencoded RFC 8693 body: `grant_type=urn:ietf:params:oauth:grant-type:token-exchange`,
   `subject_token=<extracted token>`,
   `subject_token_type=urn:ietf:params:oauth:token-type:access_token`,
   `scope=<combined scopes above>`.
3. Write it to a **synthetic** message (`exchange_request` — never reuse
   `request` for the intermediate call).
4. `context:run_action(...)` the `SetAuthorization` action, then the
   `Invoke` action, in that order.
5. Read `exchange_response`; `error(...)` loudly on non-200 status or a
   missing `access_token` in the parsed body.
6. Overwrite the real `request`'s `Authorization` header with the
   exchanged token.

**Lua runtime gotchas** (all three confirmed, see `policy-catalog.md`
for the full detail — do not skip re-reading it before writing the
script):
- `context:create_message(name).headers:set(...)` throws on a freshly
  created message — assign `headers` as a full table instead.
  `:set()` is fine on the real, pre-existing `request`.
- `Message.body:read()` on an HTTP response is typically a `Buffer`, not
  a string — use the `Buffer`'s own `:tostring()` method before
  `json.decode(...)`, never the global `tostring()` function (produces
  a pointer-shaped string, breaks JSON parsing).
- The Runtime's default log level is `error`-only — `console.info(...)`
  is silently dropped. Use `console.error(...)` for temporary tracing
  during development, remove it once done.

---

## Step 6 — Wire the sequence, lint, offer to publish

Update `FreeFlowPolicySequence.spec.main` to:

```
ExtractIdentity → Authenticate → Switch → RateLimit (if present) → LuaScript (token exchange) → Invoke
```

`RateLimit`, if the project already has one, stays between the
scope-routing step and the token exchange — same placement rule as any
other project (`RateLimit` after the auth chain, before the backend
call).

**If the project needs a new `RateLimit` generated as part of this
work** (e.g. a per-subscriber limit was requested alongside the OAuth2
setup), do not construct it from the general schema alone — MCP Server
mode has two load-bearing, non-obvious field requirements that are
schema-valid to get wrong and only surface as a pod crash-loop after
publish. Use `asset-manager/references/policy-catalog.md`'s "Per-Consumer
Rate Limiting (MCP Server mode, DataPower Nano Gateway)" section as the
literal template — copy its `target: all` (lowercase), `plan-limit`
literal alias name, and `operation: consume` values verbatim, not just
its structure. If a working `RateLimit`/`RateLimitDef` pair already
exists elsewhere in the workspace (a prior project, an existing file),
prefer copying its exact field values over reconstructing from the
schema or this reference — either source is authoritative for the parts
the schema itself doesn't pin down.

Run `apic lint`, fix any errors before proceeding — do not treat a
clean lint as proof of correct runtime behavior (JSONata/Lua compilation
errors only surface at Runtime pod startup, not at lint time; see
`idig-diagnostics/references/routing-and-jsonata.md`'s section on
verifying JSONata/script changes before publishing).

Then follow the standard `publish-project` flow. **Before treating this
as done**, confirm rollout health (`idig-diagnostics/references/rollout-health.md`)
and run a full live test pass per tier:

- A token scoped only for the read tier: read-tier tools succeed,
  write-tier tools are denied. Use the *actual* denial, not just a
  passing call, as proof the `Switch` routed correctly — see the
  gateway-rewritten-tool-name warning in Step 4. A read-scope token that
  is unexpectedly **allowed** to call a write-tier tool means the
  `Switch` condition isn't matching, not that the deployment is more
  permissive than intended.
- A token scoped only for the write tier: the reverse.
- A token whose audience doesn't include this server's own client id:
  rejected with `401` before any other policy runs. Obtaining a
  genuinely wrong-audience token needs a *different* client than the one
  used for every other test — a token from the same client the server
  expects will carry the right audience by default, which proves
  nothing about the audience check. If the user only has one client's
  credentials available, say so explicitly and offer to create a second,
  disposable client for this one test (see Step 3) rather than silently
  skipping the check or accepting a same-client token as sufficient
  coverage.
- The full exchange flow, for at least one tool per tier: confirm the
  backend actually receives a valid, correctly-scoped token — not just
  that the MCP call returns `200`. See `idig-diagnostics/references/smoke-tests.md`
  for the general checklist this extends.
- **Decode the exchanged token itself and check its `aud`/`scope`
  claims directly** — don't rely solely on "the backend call
  succeeded" as proof the exchange produced the right audience. A
  backend that only checks the token's *signature* and not its audience
  would still accept a wrongly-audienced token, silently masking an
  exchange misconfiguration. The `LuaScript` from Step 5 only validates
  that *an* `access_token` is present in the exchange response — it does
  not itself assert the audience, so this check has to happen from the
  test side. A one-off diagnostic (temporarily `error()`-ing the decoded
  payload from the `LuaScript`, then reverting once confirmed) is a fast
  way to see this directly without adding permanent decode logic to the
  assembly.

When a test in this pass fails, don't default to assuming a Keycloak-side
configuration gap — the two lines above (`invoke-tokenexchange` missing
`verb: POST`, and the exchange scope mixing up broker-audience with
backend-audience) are both **assembly-side** mistakes that produce
error text indistinguishable, at first glance, from a genuine Keycloak
misconfiguration (`HTTP 405`, `HTTP 400 invalid_scope`). Check this
skill's own generated files against Step 4 and Step 5's warnings above
*before* asking the user to change anything in Keycloak. Only once
those are confirmed correct do the "common failure points" table in
Step 3 and `references/keycloak-setup.md` become the more likely
explanation.

---

## Reference Files

- [`references/keycloak-setup.md`](references/keycloak-setup.md) — full
  worked Keycloak configuration example (client-by-client), the two-call
  exchange flow diagram, and the exact failure signatures for each
  common misconfiguration.

## Related Skills

- **rest-to-mcp-generator**: generates the base MCP project this skill
  extends — run first if no project exists yet.
- **asset-manager**: owns `SetAuthorization`/`Invoke`/general policy
  schemas and the broader security-pattern catalog (Patterns 1-2 are
  simpler alternatives to this skill's Pattern 3 — subscription-only or
  OAuth2-without-exchange, for when delegation isn't actually needed).
- **idig-diagnostics**: read-only cluster access to confirm an
  `OAuthProvider` CR's current state, verify rollout health after
  publish, and diagnose a live failure against the signatures catalogued
  in `troubleshooting-signatures.md`.
- **publish-project**: standard build/publish/subscribe flow, used
  unchanged once the policies here are generated.

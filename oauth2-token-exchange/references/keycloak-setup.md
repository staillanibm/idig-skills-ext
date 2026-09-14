# Keycloak Configuration Reference

A worked example of the Keycloak-side configuration this skill's
generated assembly depends on. This entire page is configuration that
lives outside IDIG — nothing here is created or verified by this skill;
it's provided so the user (or whoever administers their Keycloak
instance) has a concrete reference rather than an abstract description.

The example below uses illustrative names
(`task-management-mcp-proxy`, `token-exchange-broker`,
`task-management-api`, `tasks:read`/`tasks:write`) — substitute the
project's actual values throughout.

---

## Objects required

| Object | Type | Configuration |
|---|---|---|
| `<caller-client>` | Keycloak client | Service account enabled · `standard.token.exchange.enabled=true` · the identity the upstream caller (e.g. an agentic layer) authenticates as |
| `<broker-client>` | Keycloak client | Service account enabled · `standard.token.exchange.enabled=true` · the identity IDIG's `LuaScript` authenticates as when performing the exchange — **never reuse `<caller-client>` for this** |
| `<backend-audience>` | Not a client — just an audience value | Produced by a client scope mapper; the backend reads it from its own audience-validation config, however that backend implements it |
| Scope `<broker-audience-scope>` | Client scope | `oidc-audience-mapper` → `<broker-client>`. **Optional** on `<caller-client>`. Must be explicitly requested at the caller's own token request — omitting it makes the exchange fail outright at step ②, with no error pointing at this specific cause. |
| Scope `<backend-audience-scope>` | Client scope | `oidc-audience-mapper` → `<backend-audience>`. Typically **default** on `<broker-client>` — confirm it's actually assigned, not just available. |
| Every scope from the route map (e.g. `tasks:read`, `tasks:write`) | Client scope(s) | **Optional** on `<broker-client>`. Do not survive an exchange automatically — must be re-requested explicitly in the exchange request's `scope` parameter (the generated `LuaScript` does this). |

---

## The two-call flow

```
① Caller → Keycloak        (client_credentials, as <caller-client>)
   scope: <route-map-scopes> <broker-audience-scope>
   → token, aud includes <caller-client>

② IDIG → Keycloak          (token-exchange, as <broker-client>)
   subject_token: <token from ①>
   scope: <backend-audience-scope> <route-map-scopes>
   → token, aud = [<backend-audience>, account], scope = <route-map-scopes>
   → used directly as Authorization: Bearer against the backend
```

Call ① happens entirely upstream of IDIG (the caller obtains its own
token before ever reaching the MCP server) — this skill has no
visibility into or control over it, only a dependency on its result
being correctly audienced and scoped. Call ② is what the generated
`LuaScript` performs.

---

## Common failure points

| Symptom | Cause | Where it shows up |
|---|---|---|
| Token exchange refused outright at call ② | `<broker-audience-scope>` not requested at call ① | The `LuaScript`'s `error("Token exchange failed: HTTP ...")` — Keycloak returns a non-200 to the exchange request itself |
| Exchange refused with `HTTP 400 invalid_scope` at call ② | **Assembly-side, not Keycloak:** the `LuaScript`'s exchange request sent `<broker-audience-scope>` instead of `<backend-audience-scope>` in its `scope` parameter — the two are easy to conflate since both are named "...-audience" | Same `error("Token exchange failed: HTTP 400 ...")` as the row above — the status code alone doesn't distinguish this from a genuine Keycloak-side gap; check which scope value the `LuaScript` actually sent before assuming Keycloak configuration is at fault |
| Exchange fails with `HTTP 405` at call ② | **Assembly-side, not Keycloak:** `invoke-tokenexchange-<id>.yaml` has no explicit `spec.endpoint.http.verb: POST`, so the call defaults to `GET` against the token endpoint | Same `error("Token exchange failed: HTTP 405 ...")` — lints and builds cleanly, only surfaces on a live exchange call |
| Exchange succeeds, but the resulting token has no usable scope against the backend | Route-map scopes (`tasks:read`/`tasks:write`/etc.) not re-requested in the exchange's `scope` parameter, or not available as optional scopes on `<broker-client>` at all | Downstream: the backend itself rejects the call with an authorization error, even though the MCP-level policies all passed — easy to misdiagnose as an IDIG-side problem when the actual gap is upstream at Keycloak |
| `Authenticate` rejects every call with a bare `401`, even for a token that looks otherwise valid | `audClaim` on the `Authenticate` policy doesn't match `<caller-client>`'s id, or `<caller-client>`'s token genuinely doesn't carry that audience (missing client scope, or scope not requested at call ①) | Happens before any other policy runs — no distinguishing error text, confirm by decoding the token's `aud` claim independently of IDIG |

The two "Assembly-side, not Keycloak" rows above produce error text
indistinguishable from a genuine Keycloak-side gap at first glance —
check the actual `verb` and `scope` values in the generated kind files
before asking anyone to change Keycloak configuration. Once those are
confirmed correct, the remaining rows in this table are the more likely
explanation — check the specific Keycloak-side item next rather than
re-debugging the `LuaScript` further.

---
name: idig-field-notes
description: Personal field notes that complement IBM's official API Connect / API Connect Flow Pilot / IDIG skills (asset-manager, build-project, lint-project, llm-provider-generator, project-manager, publish-project, rest-to-mcp-generator, setup-agent-kit, setup-mcp-asset, test-generator, operation-selector) — undocumented field behavior, lint false-positives, naming mismatches, and ready-made MCP/OAuth2 security recipes discovered in practice, none of which is in IBM's own skill text. Use this skill whenever any of those official IBM API Connect skills is active or about to be used, or when working with apic CLI projects, MCP servers, LLM providers, or IDIG/DataPower Interact Gateway publishing — read the referenced NOTES.md for the section relevant to the current task before proceeding.
---

# API Connect / IDIG Field Notes

This skill exists only to make [`NOTES.md`](NOTES.md) discoverable.
It carries no procedure of its own — it's a pointer.

`NOTES.md` is a single running log of things learned in practice that
aren't documented in IBM's official Flow Pilot skills: undocumented field
behavior, a lint false-positive, a naming mismatch between a schema/doc
and the real runtime, and four confirmed-working end-to-end security
recipes for MCP servers and LLM proxies.

## When to read it

Whenever any of these official IBM skills is in play, check `NOTES.md`
for a relevant section before proceeding:

| If working with... | Read this section of NOTES.md |
|---|---|
| Any `apic` CLI invocation | "`apic` CLI" |
| `asset-manager` — TLS Client Profile field | "TLS Client Profile" |
| `llm-provider-generator` | "LLM provider configuration" |
| `publish-project` (IDIG standalone) | "Publishing and subscribing to IDIG standalone" |
| `rest-to-mcp-generator` | "Generating MCP servers from an OpenAPI spec" |
| `asset-manager` — OAuth2/JWT policies | "OAuth2 / JWT security policies" |
| `asset-manager` — rate limiting on an MCP server | "Per-consumer rate limiting" |
| `asset-manager` — LuaScript / no native policy exists yet | "LuaScript orchestration" |
| Securing a generated MCP server or LLM proxy end-to-end | "MCP / LLM-proxy security patterns" |

The table of contents in `NOTES.md` itself is authoritative — this list
is just a way in. Read the whole relevant section, not just the heading.

## Related skills

- [`idig-diagnostics`](../idig-diagnostics/SKILL.md) — post-publish
  rollout health, crash-looping pods, live routing, analytics traces.
- [`oauth2-token-exchange`](../oauth2-token-exchange/SKILL.md) — guided
  setup for RFC 8693 delegated token exchange with Keycloak.

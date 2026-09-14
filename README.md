# IBM Data Power Interact Gateway : Flow Pilot Extension

Personal extension to IBM's "Flow Pilot: AI Skills" package
(`IBM_API_Connect_Flow_Pilot-*/skills`). This repository never modifies
the IBM skills, it always extends them.  

## Contents

### New skills

| Skill | Purpose |
|---|---|
| [idig-diagnostics](idig-diagnostics/SKILL.md) | Diagnose IBM DataPower Interact Gateway deployments after publish — rollout health, crash-looping pods, routing, analytics traces. Requires direct, read-only `oc`/`kubectl` cluster access. |
| [oauth2-token-exchange](oauth2-token-exchange/SKILL.md) | Add OAuth2 audience/scope-based authorization with RFC 8693 delegated token exchange (Keycloak) to an existing MCP server project. |
| [idig-field-notes](idig-field-notes/SKILL.md) | Pointer skill — makes [`idig-field-notes/NOTES.md`](idig-field-notes/NOTES.md) discoverable to an agent whenever an official IBM skill is in play. Carries no procedure of its own. |

## Installing (global, using symlinks)

### IBM Bob

```bash
# run from the root of this repository
repo_dir="$(pwd)"
for skill in idig-diagnostics oauth2-token-exchange idig-field-notes; do
  ln -s "$repo_dir/$skill" ~/.bob/skills/$skill
done
```

### Claude Code

```bash
# run from the root of this repository
repo_dir="$(pwd)"
for skill in idig-diagnostics oauth2-token-exchange idig-field-notes; do
  ln -s "$repo_dir/$skill" ~/.claude/skills/$skill
done
```

# Rollout Health — Never Test a Deployment That Isn't Actually Live

## Why this exists

A `PublishProject`/republish success response only confirms the API call
itself succeeded. It says nothing about whether the resulting pod(s) ever
became healthy. Testing immediately afterward can produce a **false
negative that looks exactly like success**: if a republish creates a new
ReplicaSet whose pod crash-loops, the *old* ReplicaSet's pod frequently
stays `Running` and keeps serving 100% of traffic throughout — a test run
at that point returns clean `200`s for every call, with nothing in the
output hinting it's hitting stale code. This has produced real, time-
costly false conclusions in practice (a rate limit that appeared broken
was actually just being tested against an old, unpatched pod).

## The rule

**After any publish or republish, before trusting any test result against
the resulting endpoint:**

1. Identify the `Runtime` CR for the asset:
   ```bash
   oc get rt -n <namespace>
   ```
   Match by name (from the publish response, usually a short hash) or by
   label (`apic.ibm.com/mcp-server-name`, `apic.ibm.com/api-name`).

2. Check `status.deployment`:
   ```bash
   oc get rt <runtime-name> -n <namespace> -o jsonpath='{.status.deployment}'
   ```
   Look for:
   - `readyReplicas == replicas`
   - `unavailableReplicas` absent or `0`

3. Cross-check with the pods directly:
   ```bash
   oc get pods -n <namespace> | grep <runtime-name>
   ```
   - **Converged / healthy:** exactly one pod, `1/1 Running`.
   - **Still rolling out:** two pods present — an old one still
     `Running` and a new one `0/1 Running` / `ContainerCreating`. Do
     **not** test yet.
   - **Stuck:** a new pod in `CrashLoopBackOff` while the old one
     persists. Go straight to reading its logs (see
     `troubleshooting-signatures.md`) — don't keep re-testing against
     the old pod expecting it to update.

4. Only once fully converged (single pod, `1/1 Running`, matching the
   generation you expect) should test results be treated as evidence
   about the change just published.

## Transient `Runtime` condition right after a fresh publish

In the first ~15 seconds after publishing a brand-new MCP server, `oc get
rt <name> -n <namespace> -o jsonpath='{.status.conditions}'` can show an
`Error`-type condition like `MCPTool <tool> not deployable: status not
reconciled`. This looks like a real failure but is normal initial-publish
ordering (the `Runtime` starts reconciling before its child `MCPTool` CRs
finish theirs) — see the full entry in `troubleshooting-signatures.md`
for how to confirm it's benign (check each `MCPTool` CR's own
`status.conditions` rather than re-polling the `Runtime` and hoping) and
distinguish it from a genuine block.

## Scale-from-zero — a related but distinct case

Each published MCP server / API gets its own `Runtime`, and IDIG's
gateway scales it from **0 replicas** via an owned `AutoScaleConfig`. On a
genuinely fresh publish (not a republish of something already running),
`oc get rt <name> -n <namespace>` will show `REPLICAS 0` and no pods at
all until the first request arrives.

- The **first** inbound request triggers the scale-up. A new pod appears
  within roughly 15 seconds.
- That first request itself frequently gets **reset at the TLS layer**,
  not with a clean HTTP error — the client-side symptom is
  `SSL_ERROR_SYSCALL` / "socket disconnected before secure TLS connection
  was established" (curl), or `"Client network socket disconnected before
  secure TLS connection was established"` (via MCP tooling). This reads
  exactly like a broken route, bad TLS profile, or genuine outage — it
  isn't. A retry ~15–20 seconds later succeeds cleanly.

> **`REPLICAS 0` alone is not a diagnosis — it's ambiguous between "hasn't
> been triggered yet" (benign) and "triggered, pod crash-looped" (a real
> failure). Do not classify a `REPLICAS 0` Runtime as cold-start and move
> on without looking closer — that conclusion has been reached wrongly in
> practice, reporting a genuine crash-loop as expected scale-from-zero
> behavior.** The two states are only distinguishable by actually
> triggering the scale-up and watching what happens next, not by reading
> the `Runtime`'s replica count once.
>
> **Do this immediately after every publish, before writing or running
> any test call** — the warm-up request below is a deliberate health
> check, not the first attempt of the actual test pass:
> 1. Send one lightweight request to trigger the scale-up (any request is
>    fine, even one expected to fail auth).
> 2. Within the next ~20 seconds, check `oc get pods -n <namespace> | grep
>    <runtime-name>` directly — not just the `Runtime`'s replica count,
>    which can look ambiguous or momentarily stale during exactly this
>    window; the pod list is the ground truth.
>    - Pod reaches `1/1 Running` and stays there → converged, proceed.
>    - Pod appears, restarts, and settles into `CrashLoopBackOff` → a
>      **real failure**, not cold-start. Go straight to `oc logs <pod> -n
>      <namespace>` (and `--previous` once it has restarted) — see
>      `troubleshooting-signatures.md`.
>    - No pod appears at all after the warm-up request → the scale-up
>      itself didn't trigger; check `AutoScaleConfig`/events on the
>      `Deployment` before assuming this is still "just cold start."
> 3. Only after confirming `1/1 Running` at the pod level should the
>    endpoint be treated as ready for the actual test pass.

## Quick poll snippet

This checks the `Runtime`'s own replica counts, which is useful for a
**republish** where a pod is already running. For a **fresh** publish
(scale-from-zero, `replicas` starts at 0 with no pod at all), this
snippet alone will report "converged" immediately with `TOTAL=0`,
`READY=0` — which is indistinguishable from a crash-loop that never got
triggered. Always pair it with the pod-level check from the
scale-from-zero section above; do not rely on this snippet in isolation
for a fresh publish.

```bash
for i in $(seq 1 20); do
  READY=$(oc get rt <runtime-name> -n <namespace> -o jsonpath='{.status.deployment.readyReplicas}')
  TOTAL=$(oc get rt <runtime-name> -n <namespace> -o jsonpath='{.status.deployment.replicas}')
  UNAVAIL=$(oc get rt <runtime-name> -n <namespace> -o jsonpath='{.status.deployment.unavailableReplicas}')
  PODS=$(oc get pods -n <namespace> --no-headers 2>/dev/null | grep <runtime-name> | grep -c "1/1.*Running")
  if [ "$READY" = "$TOTAL" ] && [ -z "$UNAVAIL" ] && [ "$TOTAL" != "0" ] && [ "$PODS" -ge 1 ]; then
    echo "converged"
    break
  fi
  sleep 5
done
```

Keep individual polling waits short (a handful of seconds) rather than one
long sleep — if the rollout is stuck, you want to notice quickly and move
to reading logs, not wait out a long fixed timeout.

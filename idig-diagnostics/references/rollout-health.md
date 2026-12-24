# Rollout Health — Never Test a Deployment That Isn't Actually Live

> **Revalidated** on IDIG 12.1.1.4 (console) / NanoGatewayCluster 12.1.1.5,
> OpenShift, 2026-12-24. Published MCP servers now run on an **`IdigRuntime`**
> (`irt`, group `idig.datapower.ibm.com`), not on a `Runtime` (`rt`).
> `oc get rt` returns nothing for an MCP server on this version.

## Why this exists

A `PublishProject` success response only confirms the API call itself
succeeded. It says nothing about whether the resulting pod(s) ever became
healthy — or whether traffic can even reach them. Testing immediately
afterward can produce a **false negative that looks exactly like success**:
if a republish creates a new ReplicaSet whose pod crash-loops, the *old*
pod frequently stays `Running` and keeps serving traffic — a test run at
that point returns clean `200`s against stale code.

## Step 0 — Check the entry layer once per cluster

Every MCP server is reached through a wildcard route
(`idig-nanogw-nanogw`, `*.<gateway-domain>`, TLS passthrough) that targets
the service `idig-nanogw-nanogw-svc`. That service only exists once the
Gateway API `Gateway` `idig-nanogw` has been programmed by the controller
running in `idig-gw-operator`. The `Gateway` is created by the first
publish on a fresh install.

```bash
oc get gateways.gateway.networking.k8s.io -n <namespace>   # PROGRAMMED must be True
oc get svc idig-nanogw-nanogw-svc -n <namespace>            # must exist
oc get rt -n <namespace>                                    # gw-idig-nanogw: the shared entry runtime, 1/1
```

If the `Gateway` stays `Programmed=Unknown — Waiting for controller`, every
call is cut at the TLS layer and no MCP server can ever scale up. See the
"Gateway never programmed" entry in `troubleshooting-signatures.md`
(fix: restart `idig-gw-operator`).

## The rule

**After any publish or republish, before trusting any test result:**

1. Identify the `IdigRuntime` for the asset:
   ```bash
   oc get irt -n <namespace> -l apic.ibm.com/mcp-server-name=<mcp-server-name>
   ```
   Labels available: `apic.ibm.com/mcp-server-name`,
   `apic.ibm.com/mcp-server-version`, `apic.ibm.com/catalog-name`.
   The CR name is a truncated name plus a hash (e.g.
   `task-manageme-43a1a4370beded06`). The Deployment and Service carry the same name.

2. Check the `IdigRuntime` status:
   ```bash
   oc get irt <name> -n <namespace> -o jsonpath='{.status.replicas}{" "}{range .status.conditions[*]}{.type}={.status} {.reason}{"\n"}{end}'
   ```
   - `Ready=True Reconciled` → the operator has resolved every child CR.
   - `Ready=False DependencyNotReady` → see the transient case below.
   - `status.replicas` (top level) is the current replica count;
     `status.deployment` only carries the Deployment conditions
     (`Available`, `Progressing`), not the replica counts.

3. Cross-check with the pods directly — this is the ground truth:
   ```bash
   oc get pods -n <namespace> | grep <irt-name>
   ```
   - **Converged / healthy:** one pod, `1/1 Running`.
   - **Still rolling out:** an old pod `Running` and a new one `0/1`. Do **not** test yet.
   - **Stuck:** a new pod in `CrashLoopBackOff`. Go straight to
     `oc logs <pod> -n <namespace> --previous` — see
     `troubleshooting-signatures.md`.

4. Also check that the Deployment really picked up the new configuration:
   ```bash
   oc get irt <name> -n <namespace> -o jsonpath='{.status.hash}{"\n"}'
   oc get deploy <name> -n <namespace> -o jsonpath='{.spec.template.metadata.annotations.idig\.datapower\.ibm\.com/config-hash}{"\n"}'
   ```
   The two hashes must match. Right after a republish they can differ for up
   to ~60 s (the operator requeues every 60 s): a pod started in that window
   still runs the previous configuration.

## Transient `DependencyNotReady` right after a fresh publish

For about **60 seconds** after publishing a brand-new MCP server, the
`IdigRuntime` shows:
```
Ready=False DependencyNotReady: child CRD not ready: ... MCPTool <tool> not deployable: status not reconciled
```
and the `idig-gw-operator` logs repeat it as a `WARN` every 10 s. During
that window the `MCPTool` CRs have **no `status` at all**. This is normal
ordering, not a fault. Confirm it resolved by reading the `MCPTool` CRs:
```bash
oc get mcptools -n <namespace> -o jsonpath='{range .items[*]}{.metadata.name} {.status.conditions}{"\n"}{end}'
```
`[]` on every tool (plus a populated `status.dependencies`) means they
resolved. If a tool shows a real condition, or nothing has changed after
~2 minutes, treat it as a genuine block.

## A new host can 404 for ~30 s

✅ Observed on 12.1.1.4: right after the **first** publish of an asset
(new host), the entry runtime `gw-idig-nanogw` answers a bare
`404 Not Found` until it has rolled its pods to load the new `HTTPRoute`
(~30 s). The `IdigRuntime` stays at 0 replicas meanwhile — the request
never reaches it. Wait for fresh `dpn-rt-gw-idig-nanogw` pods and for the
Gateway listener's `attachedRoutes` to count the route before testing.

## Scale-from-zero

Each `IdigRuntime` is governed by the `AutoScaleConfig`
`nanogw-idigruntime-default-asc` (`fromZero.replicas: 1`, HPA 1–3,
`toZero` after **60 s** without requests). A freshly published, or idle,
MCP server therefore shows `REPLICAS 0` and no pod.

IBM documents a per-asset override (12.1.1.4): `spec.autoScaling` in the
`MCPServer` or `LLMProxy` Kind file (`enabled`, `toZero.strategy.sinceLastRequest.seconds`
≥ 60, `fromZero.replicas` ≥ 1, `hpa.{enabled,minReplicas,maxReplicas,targetUtilization.cpu|memory}`),
or `replicas: 1` + `autoScaling.enabled: false` for a fixed replica. The
Kind file is the source of truth; the HPA is created and removed on
publish. IBM's cold-start figures: median ≈ 5 s, p95 ≈ 7 s, and the
OpenShift route may answer `HTTP 503` while the runtime starts — retry.
Lowering `readinessProbe.periodSeconds` on the `IdigRuntime` (default 5)
shortens it. *(Doc only — the override was not tested.)*

- The first request triggers the scale-up; the pod is `1/1` within a few seconds.
- On 12.1.1.4 the first request was served normally once the entry layer
  was healthy. On earlier versions it was frequently **reset at the TLS
  layer** (`SSL_ERROR_SYSCALL` / `UNEXPECTED_EOF_WHILE_READING`) and a retry
  15–20 s later succeeded. A single TLS reset right after publish can still
  be cold start; **repeated** TLS resets with `REPLICAS 0` mean the request
  never reaches the gateway — check Step 0 first.

> **`REPLICAS 0` alone is not a diagnosis.** It is ambiguous between
> "not triggered yet" (benign), "triggered, pod crash-looped" and "traffic
> never reaches the gateway". Do this immediately after every publish,
> before the actual test pass:
> 1. Send one lightweight request (any request, even one expected to fail auth).
> 2. Within ~20 s, check `oc get pods -n <namespace> | grep <irt-name>`:
>    - pod reaches `1/1 Running` → converged, proceed;
>    - pod restarts into `CrashLoopBackOff` → real failure, read
>      `oc logs --previous`;
>    - no pod at all → the scale-up did not trigger: check the entry layer
>      (Step 0) before assuming cold start.

## Quick poll snippet

```bash
NS=<namespace>; IRT=<irt-name>
for i in $(seq 1 24); do
  READY=$(oc get irt $IRT -n $NS -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}')
  H1=$(oc get irt $IRT -n $NS -o jsonpath='{.status.hash}')
  H2=$(oc get deploy $IRT -n $NS -o jsonpath='{.spec.template.metadata.annotations.idig\.datapower\.ibm\.com/config-hash}')
  PODS=$(oc get pods -n $NS --no-headers 2>/dev/null | grep $IRT)
  echo "$i ready=$READY hash_match=$([ "$H1" = "$H2" ] && echo y || echo n) | $PODS"
  if [ "$READY" = "True" ] && [ "$H1" = "$H2" ] && echo "$PODS" | grep -q "1/1 *Running" && ! echo "$PODS" | grep -qE "0/1|CrashLoop"; then
    echo converged; break
  fi
  sleep 5
done
```

For a fresh publish (`REPLICAS 0`), send the warm-up request first, or the
loop will never see a pod. Keep individual waits short: if the rollout is
stuck you want to notice quickly and move to reading logs.

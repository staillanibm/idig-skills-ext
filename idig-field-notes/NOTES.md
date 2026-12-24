# Notes — API Connect / IDIG field observations

Personal notes learned in practice while using IBM's official Flow Pilot
AI Skills. This is a single running log, not a mirror of IBM's skill
structure — read whatever section is relevant to the task at hand.

None of this reproduces IBM's own skill text; it only records what isn't
in it.

> **Revalidation status — 2026-12-24.** Environment: IDIG 12.1.1.4 (console),
> NanoGatewayCluster 12.1.1.5, `apic` (`@apistudio/apim-cli`) 12.1.23,
> Interact Gateway MCP server 0.0.1, Flow Pilot package for 12.1.1.4.
> Tested end to end: Pattern 1 (subscription-secured MCP server with backend
> Basic auth); LLM proxies on OpenRouter (`custom`) and native Anthropic, with
> `ResponseCache`, `PIIRedaction` and the plan `TokenLimit`; partners with
> Keycloak JWT; native `TokenExchange` on an MCP server (Pattern 3b). Markers used below:
> - ✅ **re-verified** on that environment;
> - ⚠️ **changed** — the note was true on an earlier version, the current
>   behavior is described next to it;
> - ❔ **not re-verified** — kept as is, test before relying on it.
>
> The Flow Pilot package for 12.1.1.4 no longer ships `publish-project`,
> `rest-to-mcp-generator`, `llm-provider-generator` or `test-generator`.
> Generation, publishing and subscription go through the Interact Gateway
> MCP server tools (`RestToMCPGenerator`, `PublishProject`,
> `CreateSubscriptionForPublishedAsset`, `LLMProviderGenerator`,
> `LLMProxyGenerator`, …) and `interact-gateway-cli`.

---

## `apic` CLI

⚠️ **`apic` 12.1.23 cannot lint or build 12.1.1.4 LLM proxy projects** — see
"LLM provider configuration"; publish those with `interact-gateway-cli`.

✅ **Multiple `apic` binaries can shadow each other on PATH.** A machine can
have more than one `apic` binary installed — e.g. a legacy "APIConnect
toolkit client" alongside the current `apim-cli`, resolved by PATH order.
When that happens, running the official remediation install
(`npm i -g @apistudio/apim-cli@latest`) can succeed while `apic schema
list` keeps failing with the *old* binary's error, because PATH still
resolves `apic` to the old one — this looks exactly like the install
failed, when it didn't.

If `apic schema list` still fails immediately after a successful
remediation install, check this before re-suggesting the same install
again:
```bash
which -a apic
npm root -g
```
- If `which -a apic` shows more than one result: the new binary is
  installed correctly, but an older one earlier in PATH is shadowing it.
  Tell the user explicitly which path is being shadowed and that
  reordering PATH (or removing the older binary) is required — don't just
  repeat the same `npm install` suggestion, it won't change which binary
  PATH resolves to.
- If `npm root -g` confirms `apim-cli` is present but `which apic` still
  points somewhere else, that confirms the shadowing diagnosis.

⚠️ **`metadata.domain: mcp` no longer triggers a lint error on `apic`
12.1.23** — `mcp` is in the schema enum and a project using it lints
cleanly. On earlier `apic` versions: `apic lint`
enforced `metadata.domain` as one of `api`/`ai-platform` and
reports `domain: mcp` as an **Error**, even though `mcp` is a valid,
gateway-accepted value in practice for MCP-related kind files (confirmed:
a project using `domain: mcp` on several assets built and published
successfully, and the resulting deployment ran correctly). If a project's
**only** lint errors are this specific `metadata.domain` complaint, don't
hard-stop on lint alone — run `apic build` and let its own validation be
authoritative. If `build` also rejects the project, treat that as the
real signal and stop as usual. Any other lint error still hard-stops
before build, unchanged.

---

## TLS Client Profile

⚠️ **On 12.1.1.4 the failure moves from publish time to runtime.** The
sample profile `sample-tls-client-profile:1.0.0` published fine but its
`TlsClientProfile` CR had no CA (`secret` / `serverAuth.caSourceRefs`)
and `insecureSkipVerify: false`: every MCP server referencing it
crash-looped at startup (`no CA bundle at '.../ca.crt'`). There is no
implicit fallback to system CAs, and removing `tlsClientProfile` is not a
workaround — the call then fails with `HTTPS request without TLS
configuration`. Before the first publish on an environment, check that the
profile you reference has a CA (`oc get tlscp <cr-name> -o
jsonpath='{.spec}'`) and flag it as unverified otherwise. Fix and
caveats: `idig-diagnostics/references/troubleshooting-signatures.md`.

On earlier versions:

A TLS Client Profile reference (`tlsClientProfile`) is safe to default
silently, the same way `timeout`/`version`/`urlType` are — but unlike
those, it's a **reference to a resource that must already exist on the
target gateway's cluster**. It has no universally safe value and can fail
at publish time with an `INFRA_ERROR` if the default profile isn't
configured on that specific environment.

Keep defaulting it silently (don't add a prompt), but **flag it as
unverified in any confirmation summary** — distinct from the genuinely
safe defaults it's listed alongside (e.g. "TLS client profile: `<name>`
[default, unverified — will fail at publish time if not configured on
the target gateway]").

If publish fails with an error mentioning "requires tls client profile
... but it is not configured":
- Don't just surface the raw error.
- Ask the user for the name of an existing profile on that environment,
  or inspect `TlsClientProfile` resources on the cluster directly (`oc`
  access required).
- The CR's cluster name (e.g. `sample-tls-cl-<hash>`) is **not** reliably
  derivable from the published-asset name needed in the kind file — don't
  guess one from the other.

Once a working profile name is confirmed for a given environment, reuse
it for later sessions on that same environment rather than rediscovering
it each time.

---

## LLM provider configuration

⚠️ **The LLM model changed substantially on 12.1.1.4.** ✅ **Re-verified
end to end on 2026-12-24** with an OpenRouter (`custom`) provider and a
subscription-secured proxy for one model (no credentials → 401, wrong
secret → 401, subscription → 200, unconfigured model → 400). Points not
marked ✅ below come from IBM's 12.1.1.4 docs. The notes further down
describe 12.1.1.3.

**Working recipe (12.1.1.4):**
1. LLM secret: a Kubernetes secret in the IDIG namespace with data key
   `openAiApiKey` (for `custom`/OpenAI-compatible) and labels
   `apic.ibm.com/secret-type: llm`, `apic.ibm.com/provider-type: custom`.
   ✅ `ListLLMSecrets` sees it at once — a way to create it without the UI
   or the interactive CLI prompt, and without the key ever being printed
   (`oc create secret generic <name> --from-file=openAiApiKey=<file>`).
2. Provider: ⚠️ **use `interact-gateway-cli`, not the MCP tools, for a
   `custom` provider** (see below):
   `interact-gateway-cli settings llm-providers add <name> -t custom -s <secret> -n <project> -m <model-id> -d <deployment> -u <url>`.
   `interact-gateway-cli login -s <url> -u <user> < password-file` works
   non-interactively.
3. Project: `apic create <project>`, then `LLMProxyGenerator`
   (`providerName`, `deployments[{deploymentName, selectedModels}]`,
   `basePath`, `directory`). ✅ It generates `Authorize` (subscription)
   too, so the proxy is subscription-secured out of the box.
4. ⚠️ **Skip `apic lint`/`apic build`** (see below) and publish the folder:
   `interact-gateway-cli manage-projects publish <project-dir>`.
5. ✅ `CreateSubscriptionForPublishedAsset` with `llm_provider_name: <LLMProxy
   metadata.name>` and `plan_name: <Plan asset name>`; the receipt holds
   `client_id`/`client_secret`. Callers send `X-IBM-Client-Id` /
   `X-IBM-Client-Secret` and `model: <model-group name>` (by default the
   provider model ID).
6. Wait for the entry layer before testing: a new host answers a bare
   `404 Not Found` until `gw-idig-nanogw` has rolled its pods (~30 s) —
   see `idig-diagnostics/references/rollout-health.md`.

⚠️ **MCP server 0.0.1 bug — `ListLLMProviderTypeModels` and
`LLMProviderGenerator` always fail for `platform: custom`** ("No models
were found…" / "There was an error generating the LLM Provider
documents"). The tools send the URL as `providerUrl`, the 12.1.1.4 broker
wants `baseUrl` and answers `400 baseUrl is required for custom provider
configs` — visible only in `oc logs deploy/idig-idig-broker`. Fixed-URL
platforms (`openai`, `mistral`, …) are probably not affected (not
tested). `interact-gateway-cli settings llm-providers types|add` sends
the right field.

⚠️ **`apic` 12.1.23 (latest on npm) predates the 12.1.1.4 LLM kinds:** lint
rejects `LLMRouter` and `LLMProviderDeployments` (`Kind must be one of…`)
and wants `LLMProxy.spec.providers`; `apic build` loops (`Infinite loop
detected after 1000 iterations … LLMRouter`). The project is fine —
publish it with `interact-gateway-cli`.

✅ **Prices, timeouts and descriptions are declarative** in the project's
`LLMProviderDeployments` (`deployments[].models[]`: `pricing.inputPerMillion`
/ `outputPerMillion` in USD, `timeoutMs`, `description`, `capabilities`),
even though the provider is a gateway setting. The CLI can only set the
model list. Prices compile to `pricing.inputPer1k/outputPer1k` in the
`API` assembly. `description` is not sent to the gateway. Every model must
first be registered on the provider deployment
(`llm-providers update <p> -d <dep> -s <secret> [-u <url>] -m "<id1>,<id2>"`):
the `-m` list replaces the previous one.
⚠️ `LLMProxyGenerator` writes `timeoutMs: 30000` for every model, too short
for large reasoning models: raise it by hand (120–180 s for the strongest models).

✅ **LLM secret without a prompt:** `interact-gateway-cli settings llm-secrets
add <name> -p <type>` reads the key from stdin, so
`printf '%s\n' "$KEY" | interact-gateway-cli settings llm-secrets add …` works
non-interactively, and the key is never on the command line. The secret is
labelled with the right provider type and stores the key under `openAiApiKey`.

### Native Anthropic provider (`platform: anthropic`)

✅ Verified 2026-12-24 (runtime 12.1.1.4.90).
- **The MCP tools work for it**, unlike `custom`. `ListLLMProviderTypeModels`
  returns the live Anthropic catalogue, prices included. `LLMProviderGenerator`
  registers the provider, and `LLMProxyGenerator` generates the proxy.
- **Exposed API: native Anthropic only.** `POST /v1/messages`, `GET /models`
  and `/models/{model}` under `/<version>/<basePath>`. There is no
  `/chat/completions`. The gateway adds `anthropic-version` and `x-api-key` itself.
- ⚠️ **The runtime only accepts models from its own built-in registry.** Any
  other model gets `400 API error for anthropic (status 400): Unsupported model:
  <id>` before Anthropic is ever called. The catalogue (discovery, UI, MCP) is
  live, but the registry is frozen at build time. On 12.1.1.4.90 it stops at
  `claude-fable-5-1`, `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-mythos-5-1` and
  `claude-haiku-4-5`. `claude-fable-5-2`, `claude-opus-5-6`, `claude-sonnet-5-6` and
  `claude-haiku-5-5` are offered by the catalogue but refused. **Always make one
  real call per model before handing a proxy over.** There is no setting to
  extend the registry. Untested workaround: a `custom` provider on Anthropic's
  OpenAI-compatible endpoint `https://api.anthropic.com/v1`, which answers the
  current models directly.
- ⚠️ **Streaming is silently downgraded.** Even with `streaming: true` on the
  router, a `"stream": true` request gets one complete JSON message, with no
  `Content-Type` header and no SSE events. SDK clients that expect events will break.
- ❔ The compiled router has no `pricing` for these models unless you add it in
  `LLMProviderDeployments`, so cost tracking may see zero.

### Reference (IBM 12.1.1.4 docs)

**Chain of objects on 12.1.1.4:**
1. **LLM secret** — a labelled Kubernetes secret holding the API key.
   Created in the UI (Settings › LLM secrets), with
   `interact-gateway-cli settings llm-secrets add <name> --provider <type>`
   (always prompts for the key with hidden input; never takes it as an
   option), or synchronised by External Secrets Operator. List them with the
   `ListLLMSecrets` MCP tool.
2. **LLM provider connection** — a gateway *setting*, not a Kind file.
   `LLMProviderGenerator` registers it directly in the gateway
   (`ListLLMProviderTypes`, `ListLLMProviderTypeModels`, `ListLLMProviders`
   to explore). A provider now has **one or more deployments**, each with
   its own secret/region/account and its own registered models. Only models
   assigned to a deployment can be used by a proxy. Pricing comes from the
   Model catalog (overridable by an admin) and feeds `CostLimit`.
3. **LLM proxy project** — `LLMProxyGenerator` generates `LLMProxy`,
   `LLMProviderDeployments` (provider, deployments, models, pricing,
   capabilities), `LLMRouter`, plus `ExtractIdentity`, `Authenticate`,
   `Authorize`, `Telemetry`, `Quota`, `Plan` and the
   `FreeFlowPolicySequence`. `domain: ai-platform`. Name the deployments
   and models in the prompt, otherwise every deployment with all its models
   is included.

**What disappeared:** the provider action policies (`Watsonx`, `OpenAI`,
`OpenAIAzure`, `Gemini` and the `InvokeOpenai*` family) are removed from
policy sequences, and `LLMProxy` no longer has `providers`/`providerType`/
`selectedModels`: it lists `providerDeployments` (`$ref`) and
`operations` (e.g. `createChatCompletion`, `createEmbedding`,
`listModels`). The `LLMRouter` invokes them internally. Anthropic is now
a native provider (`anthropicCreateMessage`, exact cache only); about
ten others (Bedrock, Mistral, DeepSeek, Grok, Groq, Cohere, Kimi, Meta,
Cerebras, Model Studio, custom) remain OpenAI-compatible.

**`LLMRouter` points worth knowing before writing one by hand:**
- `targets[].target` is `provider.deployment.providerModel`; provider and
  deployment names may only contain lowercase letters, digits and hyphens.
- A model group's `name` is what the caller sends as `model`. Without
  `models`, each model is reachable under its own name.
- `rules` and `adaptive` are mutually exclusive; with `rules`, the last
  rule must be `default: true`. Conditions only know `prompt_tokens` and
  `tool_count`.
- `streaming` defaults to **`false`**, and ✅ `LLMProxyGenerator` writes
  `streaming: false` explicitly: a client sending `stream: true` gets no
  streamed response unless you set it to `true`. ✅ With `true`, the proxy
  returns `text/event-stream` with incremental chunks and `[DONE]`;
  non-streaming calls keep working.
- `strategy` (load balancing) applies to chat and response requests only.

**Upgrading a 12.1.1.3 project:** providers get a `dep-1` deployment
automatically (if one is missing, `rollout restart deploy/idig-idig-standalone`),
but **LLM proxy projects are not migrated**: run
`interact-gateway-cli manage-projects migrate <dir> --backup <empty-dir>`,
then `--preview`, then the migration itself, and republish. The command
asks for a `y/n` confirmation and fails (`No confirmation was given`)
when it can't read one, so an agent without a TTY can't run that last step:
hand it to the user. The migration renames the quota to
`llm-router-token-weighted` and removes `OperationSwitch`, `If`, `Set`,
`Throw` and per-operation policy files.

**TLS:** `LLMProxy.spec.tlsClientProfile` is required, and the 12.1.1.4
TLS enforcement documented in "TLS Client Profile" above applies:
IBM documents the same crash for LLM proxies (`HTTP 503 Connection
error`, runtime `CrashLoopBackOff`, `no CA bundle`).

**Failure behavior:** most LLM proxy policies **fail open** (an erroring
policy is skipped and the request continues — so a broken PII redaction
lets data through). `RateLimit`, `TokenLimit` and `CostLimit` fail
closed. PII detection is configurable.

❔ **`AddSemanticCache` (MCP server 0.0.1)** still says it applies to a
"LLM Proxy action policy KIND document (Watsonx, OpenAI, OpenAIAzure or
Gemini)", i.e. the 12.1.1.3 policies. Check what it does on a 12.1.1.4
project before using it.

### Notes from 12.1.1.3 (`InvokeOpenai*` policies)

⚠️ **12.1.1.3 only: `providerUrl` must not include the version path segment.**
✅ On 12.1.1.4 the opposite holds: `https://openrouter.ai/api/v1` works at
runtime (the gateway does not append another `/v1`). Model discovery
accepted both `…/api` and `…/api/v1`, so it does not catch a wrong URL —
only a real call does. Set it to
the OpenAI-compatible endpoint **without** the version path segment the
policy appends automatically (`/v1/{endpoint}`). E.g. for a provider whose
real API lives at `https://api.example.com/api/v1/chat/completions`, set
`providerUrl: https://api.example.com/api` — not `.../api/v1`.

Getting this wrong produces a duplicated path segment
(`.../api/v1/v1/chat/completions`) that most providers 404 on as a plain
HTML page rather than a JSON error, so the gateway fails one step further
downstream trying to parse it as JSON — the resulting pod log error
(`Response is not JSON: expected value at line 1 column 1`) gives no
indication the URL itself is the problem. Show the resulting concatenated
URL back to the user as a sanity check before writing the file.

✅ (doc) **The API key secret's required key is `openAiApiKey`, not
`azureOpenAiApiKey`** — now confirmed by IBM's 12.1.1.4 ESO page, which
lists the data key per `apic.ibm.com/provider-type`: `watsonx` →
`iamapikey`, `openai` and every OpenAI-compatible type (including
`anthropic`) → `openAiApiKey`, `azure`/`azure-openai` →
`azureOpenAiApiKey`, `gemini` → `geminiApiKey`. A hand-made or ESO secret
also needs the labels `apic.ibm.com/secret-type: llm` and
`apic.ibm.com/provider-type: <type>` to appear as an LLM secret. Secrets
created through the UI or CLI get the right key automatically. Historical
detail: `apiKeySecretName`/`apiKeySecret` references a
pre-existing Kubernetes secret. The required key inside that secret is
**`openAiApiKey`** for every OpenAI-compatible provider (custom included)
— despite IBM's own CLI schema/doc pages for the OpenAI-family policies
(`InvokeOpenaiModels`, `InvokeOpenaiChatCompletions`, etc.) stating the
required key is `azureOpenAiApiKey`. This was confirmed directly from a
live `API` CR's `status.conditions` error (`"Secret X is invalid: missing
required data keys: [\"openAiApiKey\"]"`) after a real publish attempt
with a secret that only had `azureOpenAiApiKey` — trust the runtime error
over the doc on this specific point.

---

## LLM proxy policies (12.1.1.4)

✅ Verified end to end on 2026-12-24 on an OpenRouter proxy. Sequence used:
`ExtractIdentity → Authenticate → Authorize → PIIRedaction → ResponseCache →
LLMRouter`, with `Telemetry` in `monitoring`.

### `ResponseCache`

- Works (exact + semantic, with the built-in embedding service). It compiles
  to an `agwCache` step. Place it after `Authorize` and after the request-side
  PII policy, so that only redacted text is cached.
- ⚠️ **The cache key ignores the requested `model`.** The same prompt sent to
  three different models got the first model's cached answer, with HTTP 200 and
  no indication. On a proxy exposing several tiers, a caller asking for the
  strongest model can get a cheaper model's answer. Use one proxy per tier, or
  restrict caching with `lookupCondition`/`storeCondition` (untested), or
  disable the cache on multi-model proxies.
- A response carries no cache header: a hit only shows as the same `id` and a
  much lower latency. The cache is shared by every subscriber of the proxy.
- Semantic threshold: at `0.95` (default), 0 of 4 paraphrases hit. At `0.90`,
  5 of 5 hit, plus one **false positive**: "three drawbacks of X" got the
  cached answer to "three benefits of X". Test any threshold with
  near-opposite prompts.

### `PIIRedaction`

- ⚠️ The IBM doc and the schema bundled in the MCP server 0.0.1 differ:
  `phase` `both`, `scope`, `streaming`, `rejectMessage`,
  `customRules[].excludePatterns`, and the shape of `llmDetection`. The
  doc variant (`phase: request`, `action: redact`, `builtinRules`,
  `customRules`) was accepted and compiles to a `pii` step.
- ✅ `email` and custom regexes (e.g. LLM API keys: `sk-…`, `sk-ant-…`,
  `sk-or-v1-…`, `AIza…`) are redacted to `[REDACTED:<rule>]`.
- ⚠️ **The built-in `phone` rule is US-centric.** It misses French numbers in
  international format (`+33 6 12 34 56 78`) and flags any run of 10 digits
  (order references, Unix timestamps). For European traffic, replace it with
  country-specific custom regexes. Overlapping rules stack markers.
- To check what the model really received, ask it to echo the prompt verbatim.
  Use a non-reasoning model for this: a reasoning model can spend all of
  `max_tokens` on thinking and return no `content`.
- **LLM-based detection (`llmDetection`) is a weak control.** It only accepts a
  chat model, not a NER classifier. The text being scanned can prompt-inject the
  detector. Results are not deterministic. Proxy policies fail open. And every
  request pays for an extra model call. Use deterministic rules as the
  protection, with LLM detection in `detectOnly` at most.

### `TokenLimit` from the plan quota

- The generated `Quota` `llm-router-token-weighted` (`weightExpr:
  $variable('aiGeneratedTokenCount')`) compiles to a `TokenLimit` named
  `plan-quota-token-limit`.
- It counts **total tokens** (input + output), despite the variable name.
- It uses **fixed windows aligned on the clock** (e.g. the minute), checked
  before the call and counted after it. A window can overshoot by one response
  per concurrent call.
- ⚠️ **The counter is global to the plan, not per subscriber**: one heavy
  application gets every other subscriber 429s.
- The 429 is plain text (`Token limit exceeded (plan-quota-token-limit): …`)
  with `retry-after`. It is not an OpenAI-style JSON error, and there are no
  `X-RateLimit-*` headers on successful responses.
- ❌ **A per-consumer `TokenLimit` could not be made to work.** Every
  `dynamicValue` tried returned **HTTP 500** on every call:
  `$header('request','X-IBM-Client-Id')`, the same in lowercase, and
  `$variable('agw_subscribed_escaped')`. The runtime log says `JSONata expression
  (dynamicValue …) resulted in no match`. The expression is evaluated when tokens
  are recorded, *after* the upstream call: the caller is billed and gets no
  answer, and the whole proxy is blocked (fail closed). Don't publish a
  `dynamicValue` on an LLM proxy without a canary call.

---

## Partners (agent gateway)

✅ Tested on 2026-12-24 with `PartnerGenerator`: one partner, two agents,
an OpenAI-compatible provider, and Keycloak JWT.
- A partner fits an organisation, team or business domain. Agents are its
  consumers. The endpoint path **includes `/v1`**
  (`…/agent-gateway/<partner>/v1/chat/completions`), unlike an LLM proxy.
  Without it the runtime returns a bare 404.
- `partnerId`: the `PartnerGenerator` schema allows 1–16 lowercase letters or
  digits, with no hyphen. The doc says up to 32 characters.
- The generator only offers BYOK. A stored key needs a hand edit:
  `credential.secret.secretName` / `secretKey`.
- **Header identity mode (default) is a declaration, not authentication.**
  A wrong partner ID gets 403. But any caller can claim any agent of the
  partner (`Agentic-Caller-ID`), along with that agent's quotas. An unknown
  agent falls back to the default agent.
- ✅ **Per-agent quotas work.** ❌ **There is no partner-wide quota**: the broker
  appends `-<agentId>` to every `RateLimit`/`TokenLimit`/`CostLimit` name
  (`_qualifyLimitNames`), so all counters are per agent, contrary to the doc.
- ❌ **`identityMode: token` can't be set from kind files.** The broker compiles
  the partner to a single `agentDispatcher` step. Lab-only workaround: patch the
  `API` CR by hand with `extractIdentity` (jwt, `Agentic-Token`) and
  `authenticate` (jwt, a `JWTProvider` CR) steps, then `identityMode: token` plus
  the undocumented `identityNamespace` on the dispatcher. Without that field
  every call gets `401 a verified Agentic-Token is required`. Each republish
  overwrites the patch. The agent ID comes from `azp` (else `sub`), so with
  Keycloak client credentials, `agentId` must equal the `clientId`.
- ❌ `interact-gateway-cli manage-projects delete` reports success on a partner
  project and deletes nothing. Use the broker route instead:
  `POST <serverUrl>/idig-broker/partner-delete` with the CLI bearer token and
  `{"partner": {"$ref": "<ns>:<name>:<version>"}}`.

---

## Publishing and subscribing to IDIG standalone

✅ **The publish tool is `PublishProject`** (`zipFilePath`, `directory`,
`publishToPortal`, `projectName`, `overwrite`) on the Interact Gateway MCP
server 0.0.1. Historical note: **possible tool-name drift: `PublishProjectToInteractGateway` vs
`PublishProject`.** The official skill text calls a tool named
`PublishProjectToInteractGateway` on `interact-gateway-onprem-mcp-server`.
In practice, the tool actually exposed by that MCP server has been
observed under the name `PublishProject` (same parameters otherwise, plus
`directory` — see below). If `PublishProjectToInteractGateway` isn't
found on the connected MCP server, try `PublishProject` before falling
back to curl — this is very likely the same operation under an updated
name, not a missing capability. Confirm against a live `tools/list` call
on the connected server rather than assuming either name is current.

**`directory` must be the workspace root, not the project source
folder.** Whichever tool name is live, pass `directory` as the **absolute
path to the workspace root** — not the project source folder. Passing the
project folder here causes the resulting
`subscriptions/<product>-creds.json` to land inside the project source,
which `apic lint` then flags as an unrecognized asset type on the next
lint run.

**Decide `publishToPortal` before the first publish call.** Ask the user
upfront whether they want `publishToPortal: true`. Republishing purely to
flip this flag overwrites the credentials file from any existing
subscription (see below), forcing a redundant re-subscribe.

**A successful publish response is not proof the deployment is live.** It
only confirms the API call succeeded, not that the resulting pod(s)
became healthy. If cluster access (`oc`/`kubectl`) is available, confirm
rollout health before testing or handing the endpoint to the user — watch
for the scale-from-zero cold-start behavior that can make the very first
request fail even on a fully healthy rollout.

⚠️ **Subscribing on IDIG standalone — skip the multi-catalog tools.** (The
Interact Gateway MCP server 0.0.1 no longer exposes `CreateConsumerApp`,
`ListCatalogs` or `ListConsumerOrgs` at all.) Do not
call `CreateConsumerApp`, `ListCatalogs`, or `ListConsumerOrgs` on this
path. These tools implement the multi-catalog IBM API Connect
consumer-org model and do not work against an IDIG standalone instance —
confirmed: `ListCatalogs` returns "No catalogs found", `ListConsumerOrgs`
returns empty, and `CreateConsumerApp` returns a bare `403` regardless of
which catalog name is passed (`sandbox`, `production`, or any other).
`CreateSubscriptionForPublishedAsset` alone is sufficient — it
auto-creates the consumer app (named `<asset-name>-app`) as part of the
subscription call.

✅ **The publish-time creds file is a receipt, not credentials.** The file
written by the publish call (`subscriptions/<product>-creds.json`) holds
endpoint URLs only at that point — it does not contain usable credentials
despite the filename. A published MCP server or API is not callable until
a subscription exists. Immediately after a successful publish, ask the
user whether they want to create a subscription now.

**Subscription parameters worth double-checking:**

| Parameter | Notes |
|---|---|
| `mcpserver_version` | **Always pass explicitly**, read from the just-published asset's own `metadata.version` — never rely on the tool's default. If the version at subscribe time silently diverges from what was actually published (e.g. tool defaults to `1.0.0` but the project was `1.0`), the resulting credentials look completely valid — well-formed, no error at subscribe time — but every call fails later with a bare `HTTP 401` and an **empty** response body, giving no indication a version mismatch is the cause. |
| `plan_name` | If omitted, the tool constructs a *guessed* plan name and reports success even if that guess doesn't match what the gateway actually enforces — observed to fail at *call* time with `"Security failure: No matching plans."`, not at subscribe time. After subscribing, if cluster access is available, confirm the real plan name directly off the live `Runtime` CR (`spec.mode.mcpServer.plans[].name`) rather than trusting the tool's success message. Re-subscribe with the confirmed name if it doesn't match. |

✅ Once subscribed, the same creds file is overwritten with the real
`client_id`/`client_secret` added. Republishing after this point (e.g. to
flip `publishToPortal`) overwrites the file back to a receipt-only shape,
requiring a fresh subscription. Workaround when republishing a fix: pass
another `directory` to `PublishProject` (e.g. `<workspace>/builds`) so the
receipt lands elsewhere and the subscription credentials survive — the
subscription itself stays valid across republishes.

✅ Passing `mcpserver_version` and `plan_name` explicitly to
`CreateSubscriptionForPublishedAsset` worked first time. On 12.1.1.4 the
plan name is the name of the generated `Plan` asset (e.g.
`tasks-mcp-plan-k0riz`), visible on the `IdigRuntime`
(`spec.mode.mcpServer.plans[].name`).

Before handing credentials to the user as done, do a lightweight
verification call using them (a bare `initialize` or equivalent minimal
authenticated call) rather than treating "subscription request submitted"
as proof the credentials work. If verification fails with "No matching
plans" or an unexplained empty-body `401`, work through the version/
plan-name checks above before reporting success.

✅ **`interact-gateway-cli` login expires after a few hours.** `manage-projects
publish` then prints `Error: Not logged in.` and publishes nothing. Check the
publish output (`status: published`) before testing, otherwise you are testing
the previous version.

✅ **MCP server without a `Plan`: the auto-added "Default Plan" needs a subscription.**
It adds a quota keyed on `$groupId()`. On an OAuth-secured server with no
subscription, every tool call returns the tool error `JSONata expression
(dynamicValue for limit quota-rate-limit) resulted in no match`. Add an explicit
`Plan` with `qos.withQuota.unlimited: {}` (or a real quota).

---

## Generating MCP servers from an OpenAPI spec

⚠️ **Tool names are no longer rewritten on 12.1.1.4.** `tools/list` returns
the source names (`listTasks`) and `tools/call` takes them. The paragraph
below describes earlier versions. Historical note: **gateway-published tool names differ from the `operationId` in the
YAML.** The gateway rewrites every MCP tool name at publish time —
lowercased, truncated, with an appended hash suffix derived from the
tool's origin (e.g. `findPetsByStatus` → `findpetsbysta-df10a3d5730282b2`).
Mention this explicitly when generating the file, so the user doesn't
expect to call a tool by the `operationId` written here. After
publishing, always confirm the real callable names via a live
`tools/list` call and present the mapping:
```
operationId (YAML)      →  gateway tool name (callable)
findPetsByStatus         →  findpetsbysta-df10a3d5730282b2
getPetById                →  getpetbyid-e6f8efaf37638389
```
Calling a tool by its `operationId` after publish fails with
`{"code":-32002,"message":"Primitive '<name>' cannot be found."}` — an
error that gives no hint about the rename.

✅ **`Invoke` field nesting on DataPower Nano Gateway.** (The generator
produces the nested shape.) Confirm with the
live schema, don't assume flat `spec` fields: `apic schema get Invoke
--gateway lwgw` shows `url`/`urlType`/`tlsClientProfile`/`timeout`/
`persistentConnections`/`decompressResponse`/`followRedirects`/
`chunkedUpload` all nested under `spec.endpoint.http.target.*`, not
directly under `spec.*` — a flat `spec.url` etc. fails `apic build` with
`spec-required-properties: endpoint`.

✅ **What `RestToMCPGenerator` produces on 12.1.1.4:** `MCPTools`,
`MCPServer`, `Invoke`, `Telemetry`, `FreeFlowPolicySequence`, `Quota`, a
**`Plan`** (new), a copy of the spec as `<title>-spec.yml`, and — only with
`generateEIAndAU: true` — `ExtractIdentity` + `Authenticate`
(subscription). It does **not** generate `Authorize`: add it by hand for
Pattern 1. Other points:
- Pass `selectedOperations` as a JSON string (`{"/tasks":["get","post"]}`);
  without it the tool waits for an interactive widget the agent's user may
  not see.
- The `Invoke` target is built from the spec's `servers[0].url`. If the spec
  has no `servers`, add one before generating.
- Don't leave your own copy of the source spec in the project folder next
  to the generated `<title>-spec.yml`: `apic build` packages both.
- The `Invoke` defaults to `tlsClientProfile: sample-tls-client-profile:1.0.0`
  — see "TLS Client Profile" below.

✅ **Don't let a generated MCP server ship with no security by default.**
The core generated files (MCPTools, MCPServer, Telemetry,
FreeFlowPolicySequence) give the generated MCP server **no authentication
or authorization by default** — `FreeFlowPolicySequence.spec.main` will
contain only `[Invoke]`. Never let that happen silently. Before moving to
publish, run a security prompt:
```
The required assets are ready. Before we finish, would you like to add security?

Recommended for DataPower Nano Gateway based on your API:
  ExtractIdentity → Authenticate → Authorize (subscription-based, or
  OAuth2/JWT if the source spec's securitySchemes indicate it)

Your options:
  1. Add the recommended security policy
  2. Add a custom security flow (describe what you need)
  3. Skip security for now
```
If the user chooses option 3, state plainly in the final summary that the
server is publicly callable without credentials once published — don't
let "no security" be an implicit, undiscussed outcome of skipping this
step. See "MCP/LLM-proxy security patterns" below for ready-made recipes.

---

## OAuth2 / JWT security policies

❔ **Not re-verified on 12.1.1.4**, except the `SetAuthorization` notes
(✅ `spec.basic.secret`, bare secret name, `username`/`password` keys,
`spec.message: request`, labels under `metadata`). On `apic` 12.1.23,
`spec.basic.static.password` must be a `$(VARIABLE)` reference — a literal
password no longer passes the schema. OAuth providers used by the native
`TokenExchange` policy are `IdigOAuthProvider` CRs
(`idig.datapower.ibm.com`), not `OAuthProvider`.

**`audClaim` is required for MCP-facing OAuth2/JWT `Authenticate`.** It's
the audience-validation control the MCP Authorization spec requires ("MCP
servers MUST only accept tokens specifically intended for themselves").
Always set it explicitly — a token that's otherwise valid (correctly
signed, right issuer) but minted for a different client should be
rejected before reaching any other policy. Confirm live once deployed:
get a token from a *different* client in the same realm/issuer and
confirm it's rejected with a `401` — a same-client token will usually
carry the right audience by default, so it doesn't actually exercise this
check.

**`OAuthProvider` has two names — don't conflate them.** `providers` (on
both `Authenticate` and `Authorize`) references a pre-existing
`OAuthProvider` custom resource on the gateway's cluster — never created
by this tooling, never discoverable via `apic schema list`. It has:
- a **technical CR name** — `metadata.name` on the actual Kubernetes
  resource (what `oc get oauthprovider` shows). On IDIG-managed clusters
  this is frequently auto-generated (a hash suffix, e.g.
  `sttlab-keyclo-8686144be54acd46`).
- a **logical name** — the string that actually belongs in
  `Authenticate.spec.operation.oauth2.providers[]` /
  `Authorize.spec.operation.oauth2.requiredScopes[].provider` (or the
  `jwt` equivalents). Confirmed, from a live publish, to be able to
  differ from the technical CR name and still resolve correctly at
  compile time — verified by inspecting the compiled `MCPTool` CR's
  assembly after publish, which showed the real technical CR name in its
  `provider:` field even though the source kind files referenced a
  different, shorter logical name. **How IDIG performs this resolution is
  not understood or documented** — treat it as an observed, reproducible
  fact, not a mechanism to explain to the user.

Always put the logical name in the generated YAML — never the technical
CR name found via `oc get oauthprovider`, even when both are known. If
the user hasn't stated the logical name, **ask them explicitly** — don't
silently substitute the technical CR name. After publishing, confirm
resolution actually worked by reading the compiled `MCPTool`/`API` CR's
assembly rather than treating a clean lint/build/publish as proof — an
unresolved provider name has been observed to still let those succeed.

**`Authorize.requiredScopes` is AND-only — use `Or` for "scope A or B".**
Every scope listed (across all entries and within each entry's `scopes`
array) must be present on the token. There is no field-level way to
express "any one of these scopes is enough." To require scope A **or**
scope B, create one single-scope `Authorize` policy per acceptable scope
and combine them with an `Or` policy:
```yaml
kind: Or
apiVersion: api.ibm.com/v1
metadata:
  name: authorize-read-or-write
  namespace: security
  version: 1.0
spec:
  options:
    - $ref: security:authorize-read-scope:1.0
    - $ref: security:authorize-write-scope:1.0
```
Symptom if this is missed: a schema-valid multi-scope `Authorize`
publishes and runs without error, but rejects a token that should be
accepted, with an unexplained `HTTP 401` and an **empty response body** —
nothing in the error text points at AND/OR semantics.

**Per-tool scope enforcement on an MCP server.** `Authorize` checks one
fixed set of scopes and cannot itself branch on which MCP tool is being
called. To require different scopes for different tools (e.g.
`resource:read` by default, `resource:write` only for mutating tools),
put a `Switch` policy before `Authorize`, with one `Authorize` per scope
tier:
```yaml
kind: Switch
apiVersion: api.ibm.com/v1
spec:
  cases:
    - condition: >-
        $contains($telemetry('mcp_tool_name'), 'create') or
        $contains($telemetry('mcp_tool_name'), 'update') or
        $contains($telemetry('mcp_tool_name'), 'delete')
      execute:
        - $ref: security:authorize-write-scope:1.0
  otherwise:
    - $ref: security:authorize-read-scope:1.0
```
Use `$telemetry('mcp_tool_name')` to identify the tool being called,
never `$body('request')` — at this point in an MCP Server assembly,
`$body('request')` resolves to only the tool's `arguments`, not the
JSON-RPC envelope, so any condition built on it silently falls through to
`otherwise` every time. `$telemetry('mcp_tool_name')` reads the
gateway-assigned tool name directly from the current span's OpenTelemetry
attributes and is populated at this point in the assembly.

**`SetAuthorization` — backend credential injection.** Injects an
`Authorization` header (Basic, OAuth2, or JWT) toward the **backend**, as
opposed to `Authenticate`/`Authorize`, which validate the **caller's**
credentials. For `spec.basic`, the schema exposes three mutually
exclusive forms:
```
spec.basic.static.{username,password}   # plaintext, inline in the YAML
spec.basic.secret: <secret-name>        # reference to a pre-existing Kubernetes secret
spec.basic.useIncoming: {}              # pass through the caller's own credentials
```
**Hard rule: default to `spec.basic.secret: <name>`. Never write
`spec.basic.static` with a real credential value.** A real password, API
key, or client secret written as a literal string into a generated kind
file is a credential-leak pattern — that file gets built into a zip,
published, and potentially committed to version control, with no warning
at generation time. If the user supplies a credential inline in chat, ask
whether a Kubernetes secret already exists for it by name rather than
writing the value into YAML.

The `secret:` field's contract (not stated by the schema itself):
- A **reference by name** to a Kubernetes secret that must **already
  exist** on the target gateway's cluster — nothing creates it
  automatically. If the user needs one provisioned, say so plainly.
- Takes a **bare secret name**, not a namespaced path or `name:version`
  pair.
- Resolved against a secret on the **gateway's own cluster/namespace**,
  independent of the MCP/API project's own `namespace:` field.
- Expected keys follow the standard `kubernetes.io/basic-auth` secret
  shape: `username` (required), `password` (optional).

Two `metadata` details easy to miss:
- `version` must be a quoted string (`version: "1.0"`), not a bare
  number. ⚠️ The generator now emits `version: 1.0.0`, which YAML reads as
  a string anyway; lint passes.
- When a `labels` field is needed (e.g. `gatewayTypes`), nest it under
  `metadata.labels` for `SetAuthorization` specifically. A top-level
  `labels` reliably produces a lint error on `spec.basic` instead —
  pointing at the `basic` block even though `labels` placement is the
  actual cause. If a `spec.basic`/`spec` `oneOf`-match error shows up on
  an otherwise-correct `SetAuthorization` file, check `labels` placement
  first.

Example — referencing an existing secret (preferred):
```yaml
kind: SetAuthorization
apiVersion: api.ibm.com/v1
metadata:
  name: set-authorization-backend
  namespace: security
  version: "1.0"
  labels:
    gatewayTypes:
      - nano
spec:
  basic:
    secret: my-api-creds   # pre-existing Kubernetes secret, not created here
  message: request
```

---

## Per-consumer rate limiting (MCP Server mode, DataPower Nano Gateway)

❔ **Not re-verified on 12.1.1.4.** Note that the generated `Quota` is now
attached to a generated `Plan` and compiles into each `MCPTool`'s assembly
as a `rateLimit` named `quota-rate-limit`.

⚠️ **12.1.1.4 documents a new `RateLimit` shape** (MCP servers, LLM
proxies, partners): the limits are inline in `spec.limits[]` (`name`,
`max`, `intervalLen`, `intervalUnit`, `dynamicValue` JSONata for
per-client/agent counters, `exceedAction` `return429`|`return500`|`continue`),
several windows per policy, no `RateLimitDef`. Names must match
`^[a-z0-9-]+$` and must not start with `tokenLimit_` or `costLimit_`.
`metadata.domain` is `mcp` for an MCP server, `ai-platform` for an LLM
proxy. IBM confirms that for MCP servers a rejection is `HTTP 200` with
`isError: true`. The `RateLimitDef` recipe below is the 12.1.1.3 shape;
check `apic schema get RateLimit` before using either.

`Quota` (`MCPServer.spec.quota`) is a single global limit shared by every
caller — it can't express "50 calls/minute per subscriber." For
per-consumer rate limiting, use `RateLimitDef` + `RateLimit` with this
confirmed-working shape:

```yaml
kind: RateLimitDef
apiVersion: api.ibm.com/v1
metadata:
  name: <name>
  namespace: <namespace>
  version: <version>
  tags: []
spec:
  consumerSpecific: true       # per-subscriber, not global
  max: <N>
  intervalLen: 1
  intervalUnit: minute
  extensions:
    dp-nano-gateway:
      apiVersion: api.ibm.com/v1
      spec:
        exceedAction: return429

---
kind: RateLimit
apiVersion: api.ibm.com/v1
metadata:
  name: <name>
  namespace: <namespace>
  version: <version>
  tags: []
  labels:
    gatewayTypes: [nano]
spec:
  target: all
  limits:
    - limitDef:
        name: plan-limit             # <-- must be this literal string on MCP Server mode
        definition:
          $ref: <namespace>:<RateLimitDef-name>:<version>
        operation: consume           # <-- required for the limit to actually reject calls
  extensions:
    dp-nano-gateway:
      apiVersion: lw_1.0.0
      spec:
        limits:
          - aliasLimit:               # <-- not globalLimit, on MCP Server mode
              name: plan-limit         # <-- must match the literal string above
              operation: consume
```

Two field choices are load-bearing and easy to get wrong even though the
policy is schema-valid either way:
- **`aliasLimit` named literally `plan-limit`, not `globalLimit` with any
  name.** On MCP Server mode there is no path to register a rate-limit
  definition at the Runtime level the way `Product`/`Plan` does in
  apiRouter mode — `globalLimit` (any name) and `aliasLimit` (any other
  name) both crash-loop the pod at startup with `Rate limit definition
  '<name>' is not found in Runtime configuration`.
- **`operation: consume`, not `update`.** `consume` reduces the remaining
  count unless the limit is exceeded, in which case it rejects the call —
  what "rate limit" normally means. `update` unconditionally updates the
  count and *never* rejects — a passive counter, not an enforced limit.
  Both are schema-valid and neither crashes the pod, so using `update`
  for a rate limit produces something that looks like a working,
  correctly-configured policy right up until you test whether it actually
  blocks anything.

For LLM proxies, token quotas and the failed per-consumer `TokenLimit`, see
"LLM proxy policies (12.1.1.4)".

Placement: after `Authorize`, before the backend `Invoke`. Testing note:
a rejected call from either `Quota` or `RateLimit` comes back as `HTTP
200` with `result.isError: true` in the JSON-RPC body — not as a
transport-level `429`. Check the response body, not the HTTP status code.

---

## LuaScript orchestration (DataPower Nano Gateway)

⚠️ **OAuth2 token exchange (RFC 8693) is now native**: the `TokenExchange`
policy (`apic` ≥ 12.1.23; `provider`, `audience`, `scope`, optional
`cache`) backed by an `IdigOAuthProvider` with a `tokenExchange` section.
Don't build it in Lua anymore. The orchestration shape below remains
valid for other gaps (❔ not re-verified on 12.1.1.4).

Reach for `LuaScript` when a capability has no native DataPower Nano
Gateway policy yet and needs to
call an external HTTP endpoint, process the response, and fold the result
back into the assembly. The reusable shape: one `LuaScript` policy, with
the built-in policies needed declared as thin `actions`, and all real
logic in `source`:

```yaml
kind: LuaScript
apiVersion: api.ibm.com/v1
metadata:
  name: <name>
  namespace: <namespace>
  version: <version>
  tags: []
  labels:
    gatewayTypes:
      - nano
spec:
  actions:
    <auth-action-name>:
      $ref: <namespace>:<SetAuthorization-kind-file-name>:<version>
    <invoke-action-name>:
      $ref: <namespace>:<Invoke-kind-file-name>:<version>
  source: |
    -- 1. Read whatever's needed from the real `request` message
    local req = context:get_message("request")
    -- ... extract/validate inputs here, `error("...")` to abort loudly

    -- 2. Build a synthetic request message — never reuse `request`/`response`
    --    for an intermediate call; always name it distinctly
    local sub_request = context:create_message("<distinct_message_name>")
    sub_request.headers = { ["Content-Type"] = "..." }   -- table assign, not :set() on a new message
    sub_request.body:write(body_string)

    -- 3. Auth + call, via the two pre-declared actions
    context:run_action("<auth-action-name>")
    context:run_action("<invoke-action-name>")

    -- 4. Read the synthetic response — mind Buffer vs string
    local sub_response = context:get_message("<distinct_response_message_name>")
    if sub_response.status ~= 200 then
      error("<name> failed: HTTP " .. tostring(sub_response.status))
    end
    local raw = sub_response.body:read()
    local raw_str = (type(raw) == "string") and raw or raw:tostring()
    local parsed = json.decode(raw_str)

    -- 5. Apply the result back onto the real `request` (or wherever it belongs)
    req.headers:set("Authorization", "Bearer " .. parsed.access_token)
```

Companion `SetAuthorization`/`Invoke` kind files:
- `SetAuthorization.spec.message` and `Invoke.spec.input`/`spec.output`
  must all point at the **same synthetic message name** used in the Lua
  `source` — this keeps the intermediate call isolated from the
  transaction's real `request`/`response`.
- Prefer `SetAuthorization.spec.basic.secret: <name>` — never
  `spec.basic.static` with a literal credential value.

Runtime API notes specific to `LuaScript`:
- `context:create_message(name).headers:set(key, value)` throws on a
  freshly created message (`error converting Lua userdata to string`).
  Assign a full table instead: `msg.headers = {["Content-Type"] = "..."}`.
  `:set()` works fine on an *existing* message (like the real `request`).
- `Message.body:read()` on an HTTP response typically returns a `Buffer`
  object, not a Lua string. Use the `Buffer`'s own `:tostring()` method
  before passing it to `json.decode()` — the global `tostring()` function
  produces a pointer-shaped string that breaks JSON parsing with
  `deserialize error: expected value at line 1 column 1`.
- The Runtime's default log level is `error`-only, so `console.info(...)`
  tracing is silently dropped. Use `console.error(...)` for temporary
  diagnostic tracing, and remove it once done. ⚠️ MCP servers now run on
  an `IdigRuntime` whose default is `logLevel.all: info`; check
  `spec.logLevel` on the live CR.

---

## MCP / LLM-proxy security patterns — end-to-end recipes

Five confirmed-working patterns (1, 2, 3, 3b, 4) for securing an MCP server or LLM/API
proxy published to IDIG standalone: the exact ordered list of kind files,
wired in the order the assembly actually executes them, plus the one or
two facts about that pattern that aren't discoverable from a schema
alone.

Always fetch the live schema for every kind file before generating it
(`apic schema get <Kind> --gateway lwgw`) — the shapes shown here are
illustrative starting points, not a substitute for the CLI schema. After
generating and publishing any of these patterns, run a smoke-test pass
before considering the work done — a clean publish confirms the YAML is
well-formed, not that the security behavior is correct.

### Pattern 1 — Subscription-secured MCP server

✅ **Re-verified end to end on 12.1.1.4** (no credentials → 401, wrong
secret → 401, subscription → 200; backend reached with Basic auth from a
`kubernetes.io/basic-auth` secret). Generate with
`RestToMCPGenerator(generateEIAndAU: true)`, then add `Authorize`
(subscription) and `SetAuthorization` by hand, and wire them into the
`FreeFlowPolicySequence` before `Invoke`. The generated `ExtractIdentity`,
`Authenticate` and your `Authorize` carry `spec.namespace: client`.

The simplest pattern: caller identity is a subscription `client_id`/
`client_secret` pair, issued by IDIG itself when a consumer subscribes to
the published plan. No external identity provider involved.

Assembly, in execution order:
```
1. ExtractIdentity (credentialType.apiKey)   — pulls client_id/client_secret from headers
2. Authenticate (operation.subscription)     — validates against the subscription
3. Authorize (operation.subscription)        — confirms the subscription's plan permits the call
4. SetAuthorization (basic, secret: <name>)  — injects backend Basic Auth (if the backend needs it)
5. Invoke                                    — calls the real backend
```

Kind files, one per assembly step above:

| File | Kind | Key fields |
|---|---|---|
| `extract-identity-<id>.yaml` | `ExtractIdentity` | `spec.credentialType.apiKey.clientId.httpHeader.name: X-IBM-Client-Id`, same shape for `clientSecret` → `X-IBM-Client-Secret` |
| `authenticate-<id>.yaml` | `Authenticate` | `spec.operation.subscription: {}` — no further fields |
| `authorize-<id>.yaml` | `Authorize` | `spec.operation.subscription: {}` — no further fields |
| `set-authorization-<id>.yaml` | `SetAuthorization` | `spec.basic.secret: <existing-k8s-secret-name>` — never `spec.basic.static` (see "OAuth2 / JWT security policies" above) |
| `invoke-<id>.yaml` | `Invoke` | Standard backend call |

Plus the standard `MCPTools`, `MCPServer`, `Quota`, `Telemetry`,
`FreeFlowPolicySequence` files.

Non-obvious facts:
- ⚠️ On 12.1.1.4 the plan is the generated `Plan` asset and its name is
  that asset's name (e.g. `tasks-mcp-plan-k0riz`). On earlier versions it
  was auto-generated at publish time as `<server-name>-default-plan`, which
  `CreateSubscriptionForPublishedAsset` did not guess correctly when
  `plan_name` was omitted. Either way, pass `plan_name` explicitly.
- The credentials returned at publish time are a receipt (endpoint URLs
  only) — real `client_id`/`client_secret` only exist after subscribing.

### Pattern 2 — OAuth2-secured MCP server, audience + per-tool scopes

❔ **Not re-verified on 12.1.1.4.** Tools are no longer renamed, and what
`$telemetry('mcp_tool_name')` returns has not been re-checked: confirm it
with a diagnostic `Throw` before writing the `Switch` condition.

Caller identity is an OAuth2 bearer token, validated via remote
introspection against an identity provider. Adds audience validation and
per-tool scope enforcement on top of Pattern 1's shape.

Assembly, in execution order:
```
1. ExtractIdentity (credentialType.oauth2)          — pulls the Bearer token
2. Authenticate (operation.oauth2, audClaim)         — remote introspection + audience check
3. Switch                                            — routes on which tool was called
     3a. Authorize (write-scope) — for mutating tools
     3b. Authorize (read-scope)  — default, everything else
4. SetAuthorization (basic, secret: <name>)          — backend auth, if needed
5. Invoke                                            — calls the real backend
```

Kind files:

| File | Kind | Key fields |
|---|---|---|
| `extract-identity-<id>.yaml` | `ExtractIdentity` | `spec.credentialType.oauth2.httpHeader.name: Authorization` |
| `authenticate-<id>.yaml` | `Authenticate` | `spec.operation.oauth2.providers: [<provider-name>]`, `spec.operation.oauth2.audClaim: [<this-server's-own-client-id>]` |
| `switch-<id>.yaml` | `Switch` | See the `$telemetry('mcp_tool_name')` pattern above |
| `authorize-write-<id>.yaml` | `Authorize` | `spec.operation.oauth2.issClaim: <issuer-url>`, `spec.operation.oauth2.requiredScopes: [{provider: <provider-name>, scopes: [<write-scope>]}]` |
| `authorize-read-<id>.yaml` | `Authorize` | Same shape, `<read-scope>` |
| `set-authorization-<id>.yaml` | `SetAuthorization` | Same as Pattern 1 |
| `invoke-<id>.yaml` | `Invoke` | Same as Pattern 1 |

Non-obvious facts: see "OAuth2 / JWT security policies" above for
`audClaim`, the `OAuthProvider` two-names issue, and the AND-only
`requiredScopes` behavior — all directly relevant here.

### Pattern 3 — OAuth2-secured MCP server with RFC 8693 delegated token exchange

⚠️ **Superseded on 12.1.1.4 / `apic` 12.1.23** by the native `TokenExchange`
policy + `IdigOAuthProvider` (`spec.tokenExchange.tokenEndpoint`,
`spec.tokenExchange.actorCredential`): see Pattern 3b. The `LuaScript` recipe below is kept
for older gateways; the `oauth2-token-exchange` skill has not been
rewritten yet.

Builds on Pattern 2. The caller authenticates as *itself* (e.g. an
upstream agentic layer's own service identity) and gets a token scoped
and audienced for that identity — not directly usable against the
backend. A `LuaScript` package performs an RFC 8693 token exchange against
the identity provider, swapping the inbound token for one the backend
actually accepts, before the real call.

Assembly, in execution order:
```
1. ExtractIdentity (oauth2)
2. Authenticate (oauth2, audClaim)
3. Switch → Authorize (write) / Authorize (read)     — same as Pattern 2
4. LuaScript (token exchange)                         — replaces steps 4-5 of Pattern 2
5. Invoke
```

Kind files: everything from Pattern 2, minus the standalone
`SetAuthorization`, plus:

| File | Kind | Key fields |
|---|---|---|
| `set-authorization-tokenexchange-<id>.yaml` | `SetAuthorization` | `spec.basic.secret: <exchange-client-creds-secret>`, `spec.message: exchange_request` — targets a synthetic message, not the real inbound request |
| `invoke-tokenexchange-<id>.yaml` | `Invoke` | `spec.input: exchange_request`, `spec.output: exchange_response`, POST to the identity provider's token endpoint |
| `luascript-tokenexchange-<id>.yaml` | `LuaScript` | `spec.actions` declares exactly the two above as thin `{action-name: {$ref: ...}}` entries; all orchestration logic lives in `spec.source` — see "LuaScript orchestration" above for the full template |

Non-obvious facts:
- This pattern requires out-of-band identity-provider configuration
  beyond what any kind file can express: a separate "exchange broker"
  client whose credentials the `LuaScript` uses, an audience-scope on the
  caller's own client that adds the broker to its token's audience (a
  strict, categorical requirement — the exchange is refused outright
  without it), and scopes re-requested explicitly at the exchange step
  (they don't survive the exchange automatically). Document this
  configuration for whoever administers the identity provider — it lives
  entirely outside IDIG's control.
- See "LuaScript orchestration" above for the three Lua runtime gotchas
  (message header assignment, `Buffer:tostring()`, log level) that are
  easy to hit building the `source` script.
- This pattern currently fills a gap where no native DataPower Nano
  Gateway policy exists yet for OAuth2 token exchange.

### Pattern 3b — OAuth2-secured MCP server with native `TokenExchange` (12.1.1.4)

✅ Verified end to end on 2026-12-24 with Keycloak (standard token exchange v2).
The backend is an OAuth resource server that expects `aud=<backend-client>`.

Assembly, in execution order:
```
1. ExtractIdentity (oauth2, header Authorization)
2. Authenticate (oauth2, providers: [<logical provider name>], audClaim: [<caller audience>])
3. TokenExchange (provider, audience: <backend-client>, scope: [...], cache: true)
4. Set Authorization = $header('request', 'Authorization')   — required, see below
5. Invoke (tlsClientProfile)
```
Plus an explicit `Plan` (`qos.withQuota.unlimited: {}` or a real quota), because
the auto-added Default Plan fails without a subscription (see "Publishing").

Non-obvious facts:
- **No CLI or MCP tool creates the `IdigOAuthProvider`.** Use the broker route
  `POST <serverUrl>/idig-broker/oauth-provider-create` with the CLI bearer token
  (`{"oauth_provider": {name, provider_type: "third_party", gateway_version: "12000",
  third_party_config: {…, introspection_endpoint, basic_auth,
  token_exchange_endpoint{…, basic_auth}, third_party_config_12000{…}}}}`).
  ⚠️ The response echoes the client secrets in clear text, so don't print it.
  The kind files reference the logical name, which publish resolves to the CR
  name (`<name-prefix>-<hash>`).
- ⚠️ **Check the TLS profile name on the created CR.** `sample-tls-client-profile:1.0.0`
  was translated to a non-existent `sample-tls-cl-<hash>`. The provider says
  `Ready`, but the MCP runtime stays `DependencyNotReady` (`TlsClientProfile not
  found`) and every call gets a bare 500. Patch both `tlsClientProfile` fields of
  the `IdigOAuthProvider` to the real CR name (`oc get tlscp -n <ns>`).
- **Keycloak introspection returns `active=false` when the introspecting client
  is not in the token's audience.** Use a client that is in the audience (here
  the caller client) for the provider's introspection credentials. After changing
  that secret, restart the runtime: running pods keep the old secret.
- ⚠️ **The exchanged token is not forwarded by the MCP `Invoke`**, contrary to the
  doc: the backend gets "Missing bearer token". The workaround is a `Set` right
  after `TokenExchange` that rewrites the header with its own current value:
  ```yaml
  spec:
    messageHeader: {action: set, headerName: Authorization, messageName: request,
                    value: "$header('request', 'Authorization')"}
    valueType: jsonata
  ```
- Keycloak v2 requires the STS client to be in the subject token's audience. The
  caller must request an audience scope for the broker, otherwise it gets a tool
  error "token exchange rejected by STS" (Keycloak 403). That refusal comes back
  inside HTTP 200, not as the documented 403.
- `audience` must be the Keycloak client ID. A non-https audience is accepted,
  although the doc says it is rejected. An https audience gets
  `invalid_client: Audience not found`.
- ⚠️ **Scope escalation by design.** The policy always requests its configured
  `scope` list and never narrows it to the subject token's scopes. A caller with
  `tasks:read` gets an exchanged token with `tasks:read tasks:write` (verified).
  RFC 8693 leaves this decision to the STS, and Keycloak's default allows it. That
  is a permissive default rather than a non-conformity: Keycloak can restrict
  it with a client scope bound to a role (Scope tab) or with client policies.
  On the gateway side, use one `TokenExchange` per scope tier behind a `Switch`
  on the tool name, each preceded by an `Authorize` that checks the incoming scope.
- Sound: standard RFC 8693 grant, STS client authenticated with Basic, subject
  validated first, fail closed (the original token is never forwarded on a
  refusal), cache keyed on token + audience + scopes and bounded by `exp`.
  Gaps: no `resource` parameter, only access tokens as subject, no
  `requested_token_type`.

### Pattern 4 — LLM/API provider proxy (OpenAI-compatible)

⚠️ **Obsolete on 12.1.1.4.** ✅ `LLMProxyGenerator` now produces
`ExtractIdentity` → `Authenticate` → `Authorize` → `LLMRouter`, already
subscription-secured (re-verified end to end with OpenRouter); there is
no `OperationSwitch` and no `InvokeOpenai*` policy anymore. Follow the
working recipe in "LLM provider configuration". The recipe below is the 12.1.1.3 shape;
12.1.1.3 projects must be migrated before being republished.

Not an MCP server — an `apiRouter`-mode API proxying calls to an
OpenAI-compatible LLM backend (OpenAI itself, or a compatible third-party
provider). Different mode, different routing mechanism, from the three
MCP patterns above.

Assembly, in execution order:
```
1. ExtractIdentity (apiKey)                — same shape as Pattern 1
2. Authenticate (subscription)
3. Authorize (subscription)
4. OperationSwitch                         — routes on path + HTTP verb (NOT $telemetry — this is apiRouter mode)
     4a. InvokeOpenaiChatCompletions  — POST /chat/completions
     4b. InvokeOpenaiEmbeddings       — POST /embeddings
     4c. InvokeOpenaiModels           — GET /models
     4d. InvokeOpenaiModelsId         — GET /models/{model_id}
```

Non-obvious facts:
- `OperationSwitch` is valid **only** in apiRouter mode — using it in an
  MCP Server mode assembly crash-loops the pod at startup. This is the
  inverse of Pattern 2/3's `Switch`, which is required in MCP Server
  mode. Don't mix these up between an MCP pattern and this one.
- `apiKeySecret` on every `InvokeOpenai*` policy must reference a secret
  containing key **`openAiApiKey`** — see "LLM provider configuration"
  above.
- `providerUrl` must **not** include the version segment the policy
  appends automatically — see "LLM provider configuration" above.

---

## Diagnostics and new capabilities not covered by the official skills

Two things this repo adds that have no official-skill counterpart at
all — see their own `SKILL.md` for full detail:

- **`idig-diagnostics`** — confirming rollout health after a publish,
  diagnosing a crash-looping pod or unexpectedly-routed call, and reading
  IDIG's own analytics traces. Requires direct `oc`/`kubectl` cluster
  access.
- **`oauth2-token-exchange`** — guided setup for adding OAuth2 audience/
  scope-based authorization with RFC 8693 delegated token exchange
  (Keycloak) to an existing MCP server project.

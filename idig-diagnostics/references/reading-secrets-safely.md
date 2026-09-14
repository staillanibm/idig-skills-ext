# Reading Kubernetes Secrets Safely

Diagnosing auth issues (a `SetAuthorization`/`LuaScript` step, a backend
credential, an OAuth2 broker client) sometimes requires reading a
Kubernetes secret's *value* — not just confirming it exists (see
`idig-architecture.md` for checking a secret's required *keys* via
`status.dependencies`, which never needs the value itself).

**Never print a secret's decoded value directly to the terminal.** A
value that lands in shell output ends up in scrollback, in any logging
the surrounding tooling does, and in the conversation transcript. Even
when the immediate goal is legitimate (e.g. using the credential in a
follow-up test call), the value itself should never appear as visible
text.

## Check keys first, without ever touching values

If the goal is just confirming a secret has the right shape (e.g. before
referencing it from a `SetAuthorization` kind file), this alone is
usually sufficient and never touches a value:

```bash
oc get secret <name> -n <namespace> -o json | python3 -c "
import json,sys
d = json.load(sys.stdin)
print('type:', d.get('type'))
print('keys:', list(d.get('data',{}).keys()))
"
```

## If a value is genuinely needed for a test call

Only do this with explicit authorization for that specific secret — it's
a live credential, treat the request the same way as being asked to read
any other sensitive file. Extract each field directly to a local file
(never as a command-line argument, which would put it in shell history)
and consume it from there:

```bash
oc get secret <name> -n <namespace> -o jsonpath='{.data.username}' | base64 -d > /path/to/scratch/username.txt
oc get secret <name> -n <namespace> -o jsonpath='{.data.password}' | base64 -d > /path/to/scratch/password.txt
```

Then read the file's contents programmatically (e.g. in a Python script
that uses the value to make a request) rather than displaying it. Once
the test is complete, delete the scratch files — they shouldn't outlive
the task that needed them:

```bash
rm -f /path/to/scratch/username.txt /path/to/scratch/password.txt
```

## Common use case: getting a token from a different client to test negative auth

Testing audience validation (see `smoke-tests.md`, checklist item 5)
requires a token minted for a genuinely different OAuth2 client than the
one the MCP server expects — same pattern applies: extract that other
client's secret to a scratch file, use it to fetch a token via the
identity provider's token endpoint, use the resulting *token* (not the
client secret) for the actual test call, and confirm the token's `aud`
claim doesn't include the expected audience before using it as a negative
test case (a same-realm client can still end up with the right audience
by default — verify, don't assume).

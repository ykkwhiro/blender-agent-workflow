# Direct provider host adapter

This optional transport connects a **trusted** durable producer to the publicly
documented Codex app-server via stdio JSON-RPC. It is independent of Blender
assets and does not introduce another LLM intermediary. A successful local
fixture is not a verified connection to a model service.

## Deployment boundary

A host must be able to start an official Codex executable, initialized with
its own supported ChatGPT sign-in. The operator must independently validate
the account and ordinary subscription entitlement. API keys, alternate
providers, paid-credit fallback, custom gateways and automatic approvals are
not supported. The driver checks the account and quota before creating a
thread and again before issuing the turn, including receipt of quota updates
while awaiting the response and queued notifications before the send barrier.
If the response contains both a matching quota map entry and an aggregated
root snapshot for that same explicitly named limit, both must independently
pass and agree on authorization-relevant data. A map cannot hide an exhausted,
paid, or unknown matching root. Only an explicitly named different root limit
may be ignored.
An identified selected-bucket notification is checked with the same quota
gate; it cannot establish ordinary usage entitlement on its own. Unknown
or contradictory evidence blocks new turns. Account change notifications
also block because mode/plan alone do not prove identity. No client can
guarantee that the service will not change quota after the last received
notification or during an already admitted turn. Missing or unknown entitlement,
account/plan mismatch, nonzero or unverified credits, rate-limit threshold,
unexpected sandbox policy, or unsupported protocol stops the launch.
It does not predict billing from a model name or from a percentage alone.

The host must have writable official app-server runtime directories and a
private filesystem/process boundary: worker workspaces must not expose
producer credentials, producer state, trusted input files, or provider spool
files to worker tools. The host isolation receipt is an externally tested
deployment assertion, not an OS sandbox implemented by this module. Do not
create this receipt merely to bypass preflight. Restrict file access at the
host/container level; the worker's declared sandbox is an additional check.
Use a dedicated authenticated environment and an independently verified
official executable; never copy credentials from another managed service.

Official protocol references:
- https://developers.openai.com/codex/app-server
- https://developers.openai.com/codex/auth
- https://developers.openai.com/codex/noninteractive
- https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan

## Setup (private files; not committed)

The host supplies a private config object with `version: 1`,
`mode: "app_server"`, `project`, `actor`, `endpoint`, `role`, `model`,
absolute `binary` and `binary_sha256`, absolute separate `worker_root` and
`spool_root`, `expected_account_email_sha256` (SHA-256 of normalized approved
account email), optional `expected_account_id_sha256`,
`expected_plan_types`, `bucket`, `max_used_percent`,
`rpc_timeout_s`, `turn_timeout_s`, `launch_fresh_s`, and
`host_isolation: {verified: true, receipt_path, evidence_sha256}`.
Use owned private directories and files; avoid symlinks/hardlinks.
The private isolation receipt contains version 1, source
`trusted_host_deployment`, verified true, mode, binary digest and exact
worker/spool paths. The receipt attests these independently tested conditions:
producer_credentials_inaccessible, producer_state_inaccessible,
worker_spool_inaccessible, private_worker_workspace_only,
official_builtin_provider_no_gateway. All must be true.
Proof bytes are pinned, not generated from worker output.

```
python -m launcher.codex_provider capabilities
python -m launcher.codex_provider preflight --config PRIVATE_CONFIG
python -m launcher.codex_provider run --config PRIVATE_CONFIG \
    --request VERIFIED_REQUEST --prompt PRIVATE_PROMPT --enable-live-provider \
    --producer-config PRIVATE_PRODUCER_CONFIG
```

The live one-job CLI requires a live producer configuration and uses the same
current-intent validation and completion chain, with dispatch disabled.
Fixture CLI never attaches to that producer.

Preflight uses account metadata and rate limits only, without an inference turn.
No identity values are emitted. The configured bucket must have an explicit
ordinaryUsageAllowed response and no paid credits. Re-run preflight after
changes to host, accounts, provider executable or runtime permissions.

The request is materialized by a trusted host, not by a worker. It contains
version 1, the exact verified producer `verified_start`, a recent UTC
`authorized_at`, absolute attempt `workspace`, `manifest_sha256`, and
`prompt_sha256`. The workspace is `worker_root/<attempt>`; its
`input-manifest.json` contains version 1, exact durable binding, and an
exhaustive list of files with path/sha256. Store the request and prompt outside
worker-root. Editing requires an actual grant and allow_edit true. The
read-only roles receive a read-only sandbox. No unverified start is accepted.
The source input materialization and final artifact collection are
project-specific trusted host responsibilities.

## Direct continuation

Import `launcher.codex_provider_chain.run_chain(session, first_launch,
prepare, dispatch, max_jobs=...)`. Here session is the live ProducerSession,
and prepare is the host's deterministic input materializer returning
(config, request, prompt bytes) for the exact verified launch.
Before launch and again immediately before the single send, fresh authoritative
durable-status must show the exact bound intent, role, job, attempt, endpoint
and start receipt, with no observation or callback and no pending/unverified
history. On live sessions the same authenticated snapshot must also contain
the exact current running start-row receipt/sequence, unchanged source,
current worker edit grant and, when present, a still-valid cached screen proof.
The supplied job descriptor must byte-canonically match the exact
authoritative job projection (including problem/source, plan, scope, basis,
comparison fields and role-specific settings). A stale descriptor, even if
the durable binding is otherwise genuine, is reconciled before any send.
The inspection start envelope is accepted only under its legitimate
role-specific schema and matching authoritative inspection record.
A stale or already-consumed intent cannot be sent. The host must
serialize the trusted producer and maintain a canonical, permanent spool per
attempt across restarts. The adapter issues a single ephemeral thread/turn, records delivered and
active observations. Each observation must return an explicit successful
producer host attestation with sequence strictly greater than the previous
observed producer readback, and a fresh authoritative
durable-status readback matching its complete binding, receipt and evidence
with no pending/unverified history. Unknown or mismatched responses halt the
chain without completing or resending the provider job. The driver verifies
provider terminal evidence and exact raw
final callback. The worker final answer must be one finite, canonicalizable
JSON object (NaN, Infinity, overflowing numeric exponents and invalid
serialization are rejected), with only
operation (finish or fail) and payload; job/turn and edit authority cannot be
overridden. The adapter sends the exact durable observation and callback to
the existing complete-and-dispatch producer action. It consumes the next
verified durable launch only when the producer positively confirms the prior
job's terminal completion receipt and sequence, top-level run/launch and
provider_invoked flags match the nested one-shot exactly, and the next
job/attempt and sequence are fresh. A no-send quota/auth/host preflight
failure records only a fail for the current job, with dispatch budget zero;
it does not cycle through further attempts.
It does not admit a replacement or treat a native claim as a provider turn.
The call itself is sequential; higher parallelism requires separately
synchronized producer sessions/host executors. Active planning-only worker
grants are deliberately unsupported in this terminal-only driver; use a
separate verified edit turn after admission, or a separately validated
bidirectional host contract. Turn steering does not change sandbox authority.

Attempt creation is durable and exclusive. The before-send barrier makes
uncertain sends non-retriable; a verified pre-send failure may be recorded
as not_delivered. Matching genuine terminal errors may be failed; missing
or ambiguous final callbacks require reconciliation. No automated approval,
reservation release, provider reset, or speculative success occurs.
Keep immutable evidence/spool under host custody; do not expose it to workers.
An invalid final message leaves the genuine terminal observation, raw
message evidence, and result with a null callback; it never claims that a
known turn was not invoked. If result storage itself is unavailable, a
structured uncertainty response retains known send/terminal facts and the
attempt barrier still prohibits retry. A bounded chain returns any unconsumed verified launch explicitly; reconcile
it rather than requesting a fresh replacement.

## Verification

The implementation has synthetic stdio fixture tests for provider events,
account/quota gates, duplicate/uncertain sends, terminal callback provenance,
worker sandbox, and the completion-to-next-launch contract. Run:
```
python -B tests/codex_provider_test.py
python -B tests/codex_provider_actual_intent_test.py
```
Fixture mode cannot feed a live ProducerSession. A supported official host,
actual ordinary account and quota, provider turn, real project materializer,
and trusted queue callback must still pass deployment integration tests.
In the development environment, the installed official app-server could
generate its public protocol schema and the CLI reported ChatGPT login
method, but app-server initialization failed on managed read-only runtime
storage. Account/quota identity was not confirmed and no inference was
launched. No access workaround or credential transfer was attempted.

## Selected quota validation

The selected limit must have an explicit ID, the exact account plan and
a known zero credit balance encoded as a decimal string such as `"0.00"`.
Missing, numeric, Boolean, list, exponent and nonzero balances fail the gate.
Every quota-map key must agree with its snapshot ID. If the response root
also selects this bucket, both snapshots must independently pass and agree.
The same checks cover selected-bucket notifications and quota maps received
before sending a turn. A changed account or plan between the two reads
stops the attempt. Test with `python3 tests/quota_schema_test.py`.

Every accepted limit observation binds to the same explicit account ID
and account plan. A notification may inherit the authenticated envelope
when the protocol omits it. Any provided account or plan assertion must
agree even on a single-bucket update. A contradictory or null assertion,
unknown account event or misplaced snapshot fields stop admission.

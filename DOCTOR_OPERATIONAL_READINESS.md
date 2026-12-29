# Installation vs operational readiness

The doctor is read-only. It never launches a provider, authorizes spending,
writes GitHub state, or verifies a human's presence by itself. Local preflight
checks actual local immutable model/hash, Blender, required role definitions,
and configured renderer/references. Typed projects require the explicit
`--preflight` run. Operational readiness additionally requires authenticated
private project state, real role evidence, quality receipts, and current actual
actor observations. The old top-level `ready` is the operational readiness
alias. Inspect `local_preflight` and `operational_readiness` separately.

## Trusted inputs (private, operator-controlled)

Use a private configuration and genuine observations collected directly from
an authorized execution host, trusted external actor inventory, and private
viewer. Do not use self-declared worker output as a runtime observation. A
trusted observation in JSON is not a signature or proof of provider
credentials; the doctor verifies its durable binding and internal consistency,
not the truth of a dishonest observer. Operator authorization of actual
observations is explicit via `--trust-observations`. No evidence source or
command is accepted from Issue bodies.

```sh
python -m studio.doctor --config PROJECT.json --roles ROLES.json --preflight \
  --github-read --runtime CURRENT-RUNTIME.json --role-evidence ROLE-EVIDENCE.json \
  --monitoring MONITOR.json --viewer VIEWER-OPEN.json --trust-observations
```

Put all input files in a private directory. For an existing whole-model
project, typed preflight is not required. Both monitoring and viewer are
required by default; `--no-require-monitor` or `--no-require-viewer` explicitly
makes that integration optional for the particular deployment. Complete current
actual actor inventory is still required. Operational role proofs expire after
3600 seconds by default; `--max-evidence-age` accepts 60–86400 seconds. Current
runtime/monitor observations must satisfy their much shorter freshness limits.
Paused, unavailable or inconsistent runtime is not operational-ready.

## Role definitions

Existing role command lists are supported unchanged:

```json
{"worker":["python","/private-path/worker.py"]}
```

For execution outside the local process host, the equivalent role-specific
private binding can be supplied:

```json
{"worker":{"kind":"external_actor","adapter_id":"example-actor-adapter","source":"dot-runtime"}}
```

Supply every configured role. Command entries correspond to `trusted-host`;
external actor bindings use trusted-host or dot-runtime. This manifest is only
a definition: execution remains unverified without actual role receipts.
The manifest fingerprint is `studio.api.sha(studio.api.data(roles))`.

## Role evidence envelope

Example (ellipses denote required concrete private values; not a runnable
fixture):

```json
{
  "version": 1,
  "project": "<Project.identity>",
  "repository": "owner/private-project",
  "roles_sha256": "<sha(data(ROLES.json))>",
  "receipts": [
    {
      "role": "worker",
      "job": "<durable job id>",
      "actor": "<actual actor id equal to durable thread>",
      "basis": {"commit":"<40 hex>","branch":"<branch>","model_sha256":"<64 hex>"},
      "source": "dot-runtime",
      "receipt_ref": "<authenticated state commit containing confirmed start>",
      "receipt_sha256": "<sha(data(canonical running row))>",
      "observed_at": "2027-01-01T00:01:00Z",
      "runtime": {
        "project":"<Project.identity>",
        "observed_at":"2027-01-01T00:01:00Z",
        "coverage":"partial",
        "mode":"normal",
        "actors":[{"job":"<same job>","thread":"<same actor>","role":"worker","state":"succeeded"}]
      },
      "finish_ref":"<authenticated state commit containing confirmed finish>",
      "finish_sha256":"<sha(data(canonical finish row))>"
    }
  ]
}
```

Capture exactly one proof per required role. Record the actual state ref at
confirmed start and finish, then archive the actual authorized runtime
observation captured between them. Never manufacture timestamps or actor
status. For GitHub issue roles, the canonical row is the decoded record linked
by the board head at that specific ref; inspection uses the event row stored
in `inspection_events`. The doctor independently GETs the state history,
checks ancestor relationships, authenticates the exact board head and
owner-posted receipt, verifies row hashes and matching job/actor/role/basis
and timing, and rechecks the state ref at the end. Missing or unposted receipts
are unverified. For completed roles, a successful finish record is necessary;
the observation may be running or succeeded. For a still-running role omit
both finish fields: the doctor requires the same job to remain running in the
current durable queue and actual fresh runtime inventory.

Only the current basis or immediately promoted comparison basis, proven by
the canonical reviewed row, is accepted. This allows the just-completed
roles immediately after a basis advancement without admitting arbitrary old
history. Expired, inconsistent, ambiguous, duplicate or unrelated evidence
never makes a role verified.

## Monitor and private viewer evidence

The monitor report must match the exact current authenticated state ref,
sequence, project, basis, freshness, and actual complete runtime inventory,
without structural error findings. Capture it using the private monitor
service, not a manually constructed summary.

The viewer evidence envelope is generated by an authorized private
viewer-access observer only after actual opening of the current report:

```json
{
  "project":"<Project.identity>",
  "repository":"owner/private-project",
  "basis":{"commit":"<40 hex>","branch":"<branch>","model_sha256":"<64 hex>"},
  "queue_seq":1,
  "state_ref":"<current durable state ref>",
  "generated_at":"2027-01-01T00:00:00Z",
  "opened_at":"2027-01-01T00:01:00Z",
  "source":"trusted-private-viewer-open",
  "access":"private",
  "read_only":true,
  "report_path":"/private-path/project/report.html",
  "html_sha256":"<64 hex>"
}
```

The doctor verifies the report is an actual private regular HTML file beneath
the project's model root (owner-only permissions), matching content hash and
current visible basis/sequence. It cannot independently attest a person's
presence; the explicit trusted source confirms actual private access. Merely
generating the report, a public page, a worker's assertion, or outdated
snapshot is not a valid open observation. Do not set this source unless actual
access was observed.

The quality runtime proof is read from the authenticated current review row
and verifies the candidate-bound quality receipt and actual model, reference,
render and execution files. A caller-provided queue JSON by itself is not a
canonical proof. Artistic quality and human approval remain separate.

## Tests

```sh
python tests/doctor_readiness_test.py
python tests/doctor_viewer_test.py
```

The new tests use a simulated private GitHub history and simulated runtime
observations to exercise the evidence contract, and generated local test
HTML/PNG files. They never establish real provider authentication, real
artistic evaluation, or actual human access.

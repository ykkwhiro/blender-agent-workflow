# Dispatcher contract

Each project uses a trusted configuration, separate private repository/Issue
queue and local immutable model store. The code release may be public;
production project repositories, models, assets, patches and observation
records remain private. Never copy private configuration into source control.

See [GENERIC_INSTALL.md](GENERIC_INSTALL.md) for installation, adapters and
roles. The system has three production roles: read-only research, reserved
editing, independent integration review. An inspection adapter creates issue
records; there is no separate formal-ticketing role. Monitoring is separate
and read-only.

## Operator commands

```sh
python -m studio.dispatch capabilities --config PROJECT.json
python -m studio.delta_cli preflight --config PROJECT.json < basis.json
python -m studio.dispatch queue --config PROJECT.json
python -m studio.dispatch tick --live --config PROJECT.json
```

Live operations require authorization on the project's private repository.
The dispatcher produces a durable claim before work is launched; actor
identity and start receipt must match. Each action takes one JSON object
over stdin. Workers need the current grant for check/extend/finish. Research
returns comparison/verdict/reason/reference/method/scope and operation_types,
or a validated dynamic vertex request. Worker finish takes its exact basis,
typed patch, grant, result and evidence. Whole-model exclusive scope requires
separate explicit whole_blend plan, candidate pointer and changed scope.

A component merge is reconstructed from private patches on the latest
verified basis; independent reviewer passes that exact candidate pointer.
CAS protects each state change; on uncertain write or interrupted receipt,
stop and reread the queue. Use existing repair/resume/retry/release commands
only against verified state and authorized jobs, not automatic force-release.
No source-code main merge, automatic purchase, or real provider invocation is
implicit in these operations.

`studio.control` is the offline, metadata-only planner for an authenticated
host-supplied full snapshot and authorization envelope. It returns proposed
mutations; the host verifies and publishes them with CAS. It cannot authorize
editing, native payload integration or dynamic reservation without the
trusted local model. Use `launcher/connector_control.js` for a generic injected
connector. All actual AI commands and credentials are operator-provided.

`launcher.component_host` is the local process coordinator. Role commands
read the actual confirmed job, thread, grant and config over stdin and return
one callback payload. Uncertain callbacks stop the host. Optional
runtime inventory feeds the read-only monitoring service. See [MONITOR.md](MONITOR.md).

### Temporary read-only admission with editing paused

Pass repeated `--allow-role ROLE` flags to `queue` and `tick` to select the
first normally eligible work item among **inspection**, **screen**, and
**research**. The argument order does not change priority or FIFO order.

```sh
python -m studio.dispatch queue --config PROJECT.json --allow-role inspection --allow-role screen --allow-role research
python -m studio.dispatch tick --live --config PROJECT.json --allow-role inspection --allow-role screen --allow-role research
```

Filtered status reports `allowed_roles` and `normal_next`. No eligible
allowed role means no new worker/review claim. The ordinary publication,
recovery, supersession, role/total capacity and comparison rules still apply.
An outbox publication may occur instead of a launch. This does not stop an
already assigned/running job, change ticket content/hold labels to pause editing, alter existing
reservations, or create a durable pause. Normal claim/publication records
are still written. Without the flags, the normal unfiltered order resumes.
Unknown, duplicate, empty and edit-capable role values are rejected.

### Direct worker planning (optional)

See [DIRECT_WORKER.md](DIRECT_WORKER.md) for the grantless worker planning, native host continuation, dynamic reservation and optional specialist research flow.

### Additional inspections on a confirmed basis

Use `register-inspection` from the trusted host when an existing workflow
has a new reference, motion or test condition. Read `basis` from `queue` on
an initialized v3 or v4 state ref. Select one configured perspective. Keep
the input files under `model.root/inspection-inputs-v1/` in the private
model store, with immutable names. Use relative paths and the SHA-256 of
each regular file. Symlinks and paths outside this directory are rejected.
The following template uses placeholders for the current basis and file hash.

```json
{
  "basis": {
    "branch": "<current branch>",
    "commit": "<current commit>",
    "model_sha256": "<current model SHA-256>"
  },
  "perspective": "overall",
  "inputs": {
    "version": "v1",
    "assets": [
      {"kind": "motion", "path": "clips/landing-v1.fbx", "sha256": "<file SHA-256>"}
    ],
    "conditions": "Inspect the contact interval, frames 31 to 42."
  }
}
```

```sh
python -m studio.dispatch register-inspection --live --config PROJECT.json < inspection.json
```

The live producer session accepts the same object as the payload of
`register-inspection`. Registration checks the current model, verifies
each file and appends a single waiting event. It does not launch a worker,
change the model, reopen completed inspections or create findings.
The response includes `event`, `inputs_sha256`, `state` and `replayed`.
On a competing writer or uncertain result, read the queue and compare the
confirmed basis and event before submitting the same request again.

Use an explicit version string of 1–64 letters, digits, dots, underscores
or hyphens. Assets accept `reference`, `motion` and `condition` (up to 64).
For conditions alone supply an empty assets list and nonempty text.
Conditions are at most 4096 characters and may be empty when files are supplied.
A new version, changed content digest, asset kind or changed conditions
defines a different inspection. Changing only file order or names reuses
the original event and its original paths. Replaying the same request never
reopens a held or completed event. Preserve the original files until completion.

Normal dispatch and capacity rules apply. The read-only inspection job carries
the exact input manifest and digest. Make those files available in the
inspector's isolated read-only workspace. Registration neither downloads
assets nor sends them to a provider. Missing or changed bytes prevent use.
Restore the pinned files before retrying a held event through the normal
inspection retry command. A changed input set needs a new registration.
A later model promotion still creates the normal inspection cohort. Extra
input sets are scheduled only on explicit request for that basis.

Report each observed finding immediately with `report-finding`. Preserve
the clip or reference identifier and relevant conditions in the finding's
reference text. If there are no findings, finish with an empty list.
A different input event may reveal the same problem. The usual screen
can link that new finding to its existing canonical ticket without
screening that ticket again.

### Incremental findings

While an inspection is running, its trusted host can send
`{"action":"report-finding","payload":{"job":"…","thread":"…","finding":{"title":"Surface","problem":"Visible seam VIEW_A","reference":"front","priority":"高"}}}`
over the existing producer session. For a durable inspection wrap just
`{"finding":{…}}` in a fresh active turn's `durable-callback` using operation
`report-finding`. Only the trusted host posts. Inspection has no edit grant.
The normal final findings array may repeat already submitted items. Identity
uses event, title including priority, problem and reference. A failure after
the posting intent never causes another automatic POST. Read
`queue.stream_pending` and run `reconcile-finding` with its event, id and
current board seq. A single exact owner Issue is registered. Only if the
sender is stopped and no Issue was created may the operator supply both
`sender_stopped:true` and `confirmed_no_issue_created:true` to clear a missing
intent. An unresolved intent blocks that inspection's terminal transition.
Existing final-only inspection adapters remain compatible. To exploit live
streaming, the provider adapter must forward intermediate findings.

See [the opt-in v4 owner ledger](LEDGER_V4.md) for migration and asynchronous human-readable comments.

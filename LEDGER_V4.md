# Owner-hosted ledger, version 4

Opt-in for a single trusted Linux producer with the immutable private model
store and a private owner-controlled repository. Keep the prior CLI and JSONL
entry points. No model adoption, source merge, credential migration, provider
calls or permission changes are part of this migration.

## Cutover

1. Finish any project/config migrations first. Their v3 planners reject v4.
   Back up the private model and state stores. Stop the old writer and drain
   active jobs, unconfirmed callbacks, publication, captures and pending
   review reservations. Verify the configured basis and the private host.
2. Run `python -m studio.dispatch migrate-ledger --config PROJECT.json` with
   stdin `{}`. Inspect the returned revision, ticket count and plan hash.
   The plan includes a writer-stopped attestation for the operator to make.
3. Only after stopping the writer, submit the exact returned **plan object**
   via stdin to the same command with `--live`. The JSONL producer accepts
   the same action and payload. The migration adds one fast-forward commit,
   keeps all prior history and heads, and changes no Issue or model.
4. Verify `queue.board_version == 4`, ticket statuses, `durable-status` and
   the working basis. Start only the upgraded producer. A cold start replays
   provider proof and verifies the migration edge. If an ACK or readback is
   uncertain, stop and reconcile against that exact revision and local
   witnesses. Never retry an uncertain write, reset the ref or delete receipts.
   There is no automatic downgrade.

The host must preserve the private `ledger-witness-v4` and
`ledger-display-v4` directories under the model root across restarts. Keep
them inaccessible to workers. Back them up alongside model and patch bytes.
Witnesses bind the authorized host's exact commit and board hash before
non-force ref publication. A pre-CAS orphan does not prove publication.
This assumes the same trusted private host and protected state ref as the
existing producer. Remote-only metadata writers must not be used. A missing
witness stops the writer. Display-worker availability is independent.

## Authority and interfaces

* `ledger.events` is an append-only map keyed by the canonical legacy-format
  receipt digest. `heads` selects the current event. Ticket status is one
  of open, blocked, resolved, duplicate. A failed attempt leaves the ticket
  open. Each event separates job inputs, attempt, reservation, duplicate
  decision and artifact. `board.active` owns live grants, `durable_runtime_v1`
  owns provider observations, and `board.basis` owns the working model.
  Inspection events stay outside tickets. The persisted v4 event is the
  original. The codec reconstructs rows for existing adapters and receipt
  checks. The compatibility `records` view is for execution tooling. Read
  `tickets` for ticket state. Decision and artifact history heads expose
  past evidence only. The dispatcher must still verify source freshness.
* Legacy receipt authority stays on authenticated original comments. V4
  callbacks use the exact host-witnessed event, including the original
  attempt/thread identity, plus existing provider terminal and chain proof.
  The post-write gate rechecks subject inputs, presented duplicates, frozen
  comparison cohort and declared research dependencies. A later unrelated
  Issue edit does not invalidate a worker. Never infer independence from an
  unknown dependency. Existing screen and research guards still apply.
* Run `python -m studio.display_worker --config PROJECT.json` for an audit.
  As a separate process on the same host, use `--live --limit 10` for a
  bounded drain. It never writes the state ref. Each display is derived
  from an immutable event, never contains grants, and is non-authoritative.
  The producer does not wait for this process. Local exclusive posting
  intents prevent automatic reposting after timeouts. A fresh exact owner
  display resolves the intent. Missing/duplicate displays appear in
  `uncertain` and require reconciliation. An unsent uncertain display can be
  left unpublished. It never blocks other entries or scheduling.
* Capacity, carrier selection and worker planning live in the existing
  scheduler and role adapters. Integrate retry via the Queue transition
  before saving. New planning fields default to job payload. If adding
  reservation or decision fields, register them in `ledger.FIELDS` before
  cutover. Never change a deployed codec without a versioned migration.
  Keep new provider/stream operations bound to the matching active turn.
  No second completion loop or provider launcher is introduced.

The board currently retains all post-migration event bodies. Large-board
storage and cold history traversal grow with activity. Test representative
volumes before rollout. Local tests use generated scenes and a fake remote:
`python tests/ledger_cli_test.py`, `python tests/ledger_display_test.py`,
`python tests/ledger_scope_test.py`.

## Narrow early release

Only v4 `typed_blender_v1` static, exclusively mesh-vertex scopes without
dynamic or geometry policies can return their reservation at worker finish.
The host stores and reloads the immutable patch, verifies both bases, then
executes a Blender dry run against the current model. Its proof binds the
ticket source, worker job, patch digest, worker basis and scope. Rebase
conflicts keep the existing reservation path. All other families, including
whole-model, dynamic and hybrid work, retain the normal locks. At review
claim the ordinary integration path repeats validation against the *then*
current basis. Even if a second worker edited the same data there is no
write to the working basis until exact independent candidate acceptance.
Review rechecks the stored patch hash. A conflicting integration is held.
Test with `python tests/review_release_test.py`.

### Integration and rollback checks

Keep v4 dispatch and Completion V1's verified claim and JSONL signatures
when layering earlier branches. In `verified_handle`, preserve the union
of `retry`, `prepare-worker`, `migrate-ledger`, the explicit retry claim
predicate, post-CAS screen proof and the independent prepare grant check.
In `durable.guard`, always include both report-finding and prepare-worker.
The direct planning bridge checks linked dependencies, strict fallback and
the full planning snapshot at grant/start. It requires the direct worker
adapter when a planning dependency record exists. Do not drop unknown
proof fields. For canonical-retry V2 apply the separate ledger receipt
bridge after installing that module. The v3 owner-note checks must remain
for older records. Run combined adapter QA before migrating real projects.

After an acknowledged v4 ref advance the producer also pins that tip in the
private witness directory. Cold starts reject missing refs, earlier sequences
and same-sequence sibling tips. Back up the whole directory. A failure between
remote CAS and local acknowledgment requires reconciliation. A local witness
alone cannot authorize delivery. See `tests/ledger_boundary_test.py`.

## Combined producer rehearsal

Use `python3 tests/integrated_v4_test.py` with the repository root on
`PYTHONPATH` and Blender available. The test creates an isolated scene, an
offline GitHub REST fixture and a private temporary state store. The producer
accepts a live inspection finding, posts human displays separately, reuses a
verified canonical decision after a hold, and hands off to a native worker.
The first worker turn has no grant. A scoped color reservation, extension
and immutable patch precede independent render review and candidate replay.
The test restarts the producer across intent, retry and review boundaries.
It fabricates provider observations and tests the current-intent gate. It
does not authenticate to a provider or exercise a live worker workspace.

Enable direct planning only with a native continuation host. Durable
inspection, screening and review can coexist with that configuration.
An enabled one-shot durable worker remains incompatible, because planning
cannot change its sandbox permissions. The host must supply authenticated
active-turn findings for immediate publication. An adapter that returns
only a final results array keeps the end-of-turn publication behavior.
Dynamic edits retain their reservation through review. Only the static
mesh cases described above release early. Existing v3 configuration and
resource migrations must finish before ledger migration.

## Confirmation and recovery

The state ref, host-only witness directory and model files form one trust
boundary. Use a single authorized writer per ref. A remote board alone cannot
authorize a launch. Back up the entire witness directory, including promotion
decisions. Never reconstruct these decisions from an Issue, a callback, a
display, or the remote commit alone.

A v4 passing review records a promotion intent in the witnessed state commit
before the ref update. A successful ref ACK alone is insufficient. The writer
checks the exact new commit and parent, historical receipts, candidate,
source files, typed patch where applicable, quality evidence and linked
planning inputs before publishing a durable local decision. The successful
path uses the existing finish or complete-and-dispatch command.

An interrupted or uncertain promotion leaves the affected state ref fenced.
Queue and durable status remain readable. The effective basis stays at the
previous pointer and queue returns `needs_repair`, `pending_promotion` and
no next job. The monitor reports PROMOTION_RECONCILE_REQUIRED. That ref's
admission, provider authorization and completion chain cannot use the
unconfirmed candidate. Other projects and refs keep their own decisions.
A stale ticket without an uncertain promotion affects only its own work and
conflicting reservations.

1. Stop the affected writer. Read a fresh queue and inspect the parent,
   revision, receipt and candidate. If the entry is absent, reconcile the
   original write and check the actual state. Never replay the vote or infer
   delivery from a transport error.
2. To discard an unconfirmed promotion, send exactly the returned
   `pending_promotion` object to `reconcile-promotion` via the trusted live
   producer or stdin to `python -m studio.dispatch reconcile-promotion --live
   --config PROJECT.json`. The owner must verify the original basis. There
   is no force-confirm operation. A concurrent verified decision, altered
   payload, stale revision or wrong basis rejects the operation.
3. The compensating commit preserves the original review and callback,
   restores the previous basis and inspection set, and places the ticket
   on hold. Re-read queue before an explicit retry. An interrupted recovery
   also requires fresh reconciliation. Never delete a decision or reset a ref.

A changed source or dependency while a worker submission is waiting for
review blocks its review handoff. With no active job, submit the ordinary
`retry` payload with the Issue, current row seq and a reason. The dispatcher
checks the head, worker identity and immutable artifact, preserves a pointer
to the retired event, and releases its reservation. Only a matching canonical
decision permits reuse. If the original finding changed, a new screen is
required. After a grant or during active review, stale work cannot pass check,
extend, submit or approve. Stop the actor and use the existing authenticated
failure or release path before retrying.

Before v4 migration, every historical legacy head must match exactly one
owner receipt on the first-parent history, including source-ref ancestry.
A workflow ready row also needs its authentic screen sequence. Missing
evidence stops cutover. Restore and verify the exact original evidence
through authorized recovery, then regenerate the plan. A replacement
display or an unverified pending body cannot fill a missing receipt.

Offline regression entry points include `tests/basis_confirmation_test.py`
and `tests/quota_schema_test.py`.

### Execution inputs and publication

Research claims capture source and semantic hashes plus graph edges. Submit
references and consulted IDs are checked against that observation, including
links removed during research. The prepared job carries a compact proof
through grant, edit, independent review and promotion. An ambiguous or
oversized graph requires a full digest. Missing older proofs cause new
planning or research. A valid screen can still be reused.

The GitHub-backed CLI and producer session also fence v3 review publication
before cutover. If an owner comment was interrupted, confirm that the sender
stopped, use the existing exact-sequence repair command, re-read queue and
reconcile the returned promotion plan. Repair alone never publishes the
candidate. Preserve the host's ledger-witness-v4 directory across restarts.
The monitor reads this local evidence for v4 snapshots. Current achievements
require current input proof, a matching approved receipt and a confirmed
basis. A later dependency change suppresses a new achievement without
reverting a previously verified model.

Run PYTHONPATH=.:tests python3 tests/plan_inputs_test.py in an isolated checkout
with the Blender test dependencies. It uses fixture Issues and no real provider.

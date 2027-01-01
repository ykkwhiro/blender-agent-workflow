# Serial Issue workflow

Run `python3 -m launcher.same_work --live --config /private/project.json` from a trusted single writer.
Use `--once` for a single step. The WorkCycle CLI points to the same entry.
Without the registered host the command stops with `host_unavailable`. This branch is for isolated review.

## Current data

Each Issue has one workflow label, one priority label (high, medium or low), its
own body and its own comments. Provision workflow labels for inspection, research,
plan, edit and review with -ready and -running suffixes, plus held and completed.
Keep historical duplicate and deferred labels if present. No separate ticket list,
deduplication, job table, resource reservations or launch timeout is required.

Only one writer may update the private project. Retire the previous writer first.
Prepare the current pointer from the offline migration preview in
`<model.root>/project_current.json` (project identity, basis, optional current
geometry guard). Preview copies historical receipts and sources into same-ticket
comments. Migration is explicit, never part of a step. Preserve the originals.
A project with this file cannot start the old GitHub snapshot cycle.

While a role is running no new ticket starts. Review-ready blocks another edit.
High-priority inspections, including the one created after a basis change,
run before further editing. The generated overall inspection must match the
actual model SHA256 or it is held without dispatch.
Otherwise choose the highest priority and then the oldest issue number among
the first matching open Issues for configured roles. Each filter requests one
row. Only the selected Issue's comments are read. Ticket links use private
project-local files or authorized URL snapshots. An unresolved cross-ticket
reference requires an explicit artifact. No other Issue is opened to resolve it.

## Host boundary

A single installed native entry point in group `blender_workflow.host` must
bind the trusted project identity, declare `issue_serial_v1` and `serial_writer`,
and map authorized identities to one fixed role each in `worker_roles`.
The host enforces that one writer across machines. The directory flock is local.

1. `selected()` returns the outstanding host handle or None. `select(offer)`
   confirms an available authenticated actor for the role, retains the selected
   offer plus actor before returning that actor, or returns None. Resume that
   handle on restart. Do not choose again after an uncertain claim. The operation
   contains the Issue number, so no history scan is needed.
2. `exchange(actor, operation, packet)` delivers the assigned ticket and named
   artifacts only. Return None while waiting. For the same operation and input
   return the same authenticated answer, never launch twice. Bind actor,
   operation, input_sha256, answer and result_sha256 using canonical studio.api.data
   bytes. Ordinary edits have no model constraint. A new edit after a recorded
   hold, revision request, owner decline or migrated retry requires gpt-6.3-astra
   and a verified actual_model. No worker-supplied model assertion or approval
   is accepted. Nothing here authorizes reopening a held ticket.
   Before edit exchange the selected Issue receives an input fingerprint.
   If that input changes before a terminal answer, keep the assignment until
   the trusted host confirms the original edit stopped. Only an affirmative
   confirmed_stop(actor, operation, input_sha256) for those exact inputs
   releases the stale edit to hold. An absent method, timeout or a missing
   answer never counts as a stop. No replacement packet is sent.
3. Independent review compares freshly verified images. A passing review waits
   for `approved(binding, digest)` from the separate trusted human decision channel.
   None means pending, False holds the ticket. True advances the private current
   pointer after revalidation and registers overall inspection. No merge to main.
4. `ack(operation)` clears the handle only after the stage update is confirmed.

GitHub Issue writes are separate requests. A lost claim PATCH can be resumed
before or after application. An uncertain new Issue POST stops for explicit
reconciliation. No blind retries. The current pointer uses an atomic replacement
under the writer lock. The pointer, comments, label and creation of the next
inspection do not form one remote transaction. A partial candidate write or
unknown Issue creation requires operator reconciliation. For component staging
the Issue records the input and the candidate pointer before ref creation.
An interrupted publication can reuse that same verified branch, parent, file
and hash. A missing pointer or unconfirmed ref stops before restaging. No live plugin, model
proof, human approval, private project migration or live GitHub writes are
demonstrated by these tests.

## Local reproduction

Use Python 3.12, Blender 4.3 and the project dependencies.

```sh
PYTHONPATH=tests:. SERIAL_TEST_TRACE=/tmp/serial.trace python3 -B -m unittest -v issue_serial_test issue_authority_test issue_migration_test
```

The fixture injects a local native port and simulated private GitHub CLI.
Blender saves and rereads actual files and renders the image pair. The review,
owner decision, delivery and model identity in the fixture are simulations.
The serial entry supports the typed Blender adapter. Work requiring an additional
dependency migration stays held pending explicit review.

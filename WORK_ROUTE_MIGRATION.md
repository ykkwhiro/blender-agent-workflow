# Work route rollout inventory (read-only)

Use this checklist before changing the launcher or its private configuration.
It makes no registrations, sends no jobs and changes no queue records. Consult
[the exact route schema](WORK_ROUTES.md) separately. Retain the original
configuration, roster, spool, job receipts and board history privately.

## Gather evidence per project

1. Use matching, authorized read-only exports of the private configuration,
   current queue, original claim responses and runtime observations. Record the
   project identity, state ref, basis and sequence. Include the durable record
   summary, outstanding receipts, running command identities and pending
   quality captures. For a local-only rehearsal use a disposable board with
   the repository's fake issue store. The regular queue CLI can read GitHub.
   Do not point a rehearsal at a real project.
2. Compare only snapshots of the same project, sequence and basis. If the board
   changes during inventory, refresh the snapshots. Mark missing, stale or
   conflicting evidence **unknown**. With a candidate read-only queue export,
   compare the regular view and the `--local-host` view. Inspect all
   `active_jobs` and `waiting_for_work_route` rows even if `status` is
   `available`. A missing waiting list on an old export gives no coverage
   information. Resolve repair or ledger migration states separately.
3. Make a private checklist with one row per confirmed destination and one
   per job or waiting item. Record role, owning host, mode, evidence source,
   exact registered actor and thread if known, verified input/output formats,
   availability evidence and decision. Leave unknown entries blank. Never
   use queue length, capacity, worker IDs, process names, old generated
   `host-*` names, a command file, or a historical active row as a roster.
   Keep unknown roles waiting. Do not publish the checklist.
4. For each proposed entry require the owner's explicit assignment to this
   project, matching role and exact formats. Check for duplicate threads and
   conflicting ownership across hosts. Native keys equal their thread. Local
   commands additionally require an exact role match in `local_host_actors_v1`.
   A local roster alone is insufficient. A durable destination requires its
   own enabled endpoint with matching actor, project, role and nonempty thread.
   Preserve existing endpoint evidence. Never convert durable names to native
   slots or infer provider availability from configuration.
5. With the candidate version, compare the old and proposed project identity
   offline. Only the two operational route tables should differ for this
   rollout. A change of project, role policy, model, reference or board is a
   separate migration. Independently confirm the exact assignments and host
   contracts before any future installation.

## Decisions for the inventory

| Evidence | Decision for subsequent deployment |
| --- | --- |
| Already running | Preserve the original job, sender, thread, grant and callback. Accept its ordinary completion once. Do not start a second process. |
| Assigned before this feature, or original binding unavailable | Hold. A blank thread or a claim receipt cannot identify the intended actor. Reconcile or drain under the original procedure. Never backfill a binding from a new registration. |
| Assigned with confirmed binding | Preserve it. After a separately approved recovery, use only the same verified route and host filter. Resume rotates the job ID. The returned assignment must match the original. Retire the old ID. |
| Binding changed, actor busy, interrupted start, pending spool, unknown delivery or capture | Hold and reconcile the original evidence first. Never resume as a diagnostic, assume non-delivery, or substitute another actor. |
| Waiting, no matching destination | Keep the same event or issue on the same board. Do not manufacture a job, re-register an inspection, release, retry or requeue. After a verified registration, normal scheduling can reconsider it. |
| Completed, held or unassigned outside current eligibility | Preserve the record and its reason. Registration confers no approval or retry. |

**Stop the rollout** for any unresolved assignment, uncertain delivery,
inconsistent snapshot or identity mismatch. Separately list role gaps and
their effect on capacity. The safe outcome for missing registrations is
waiting. A slot count is not a measurement of live parallelism.

After a separate deployment decision, coordinate a single scheduler owner
and preserve original completion paths. Check the two read-only views again
before resuming new work. If cutover is uncertain, pause new claims and
retain the records and spool for reconciliation. Avoid overlapping old and
new schedulers or reverting a live board. Neither a registration, an
assignment, an intent nor a successful local rehearsal proves delivery.

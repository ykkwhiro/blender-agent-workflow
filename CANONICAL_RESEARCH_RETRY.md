# Retry a previously screened canonical ticket without running duplicate screening again

The independent duplicate screen answers whether a finding is a new
canonical issue, a recurrence, or a duplicate. A research HOLD, failed
research/edit/review, ready-plan replacement or retry of an existing canonical
ticket is not a new finding. Repeating the same duplicate-screen actor is
unnecessary when its original disposition is still provably applicable.

Use the existing retry CLI on the current Issue sequence:

    python -m studio.dispatch retry --config PROJECT.json --live
    {"issue":"17","seq":123,"reason":"Reinvestigate the same symptom with a different method"}

The controller authenticates the newest historical screen finish, its running
screen start and preceding assigned record against owner-authored canonical
Issue receipts and exact first-parent state history. Missing, modified,
ambiguous or noncanonical receipts do not authorize reuse. The screen result
must be new (no related target), or a recurrence whose related canonical is
still resolved. A duplicate child is not revived into independent work;
its existing canonical link and evidence remain intact.

A reusable retry row enters screened, not ready: a fresh research role
claim gets the current model basis, current complete input source, comparison
cohort/hash and research guard. Previous plan/reason are only research inputs,
not validation or authority to edit. The retry reason is exposed in job input
and its explicit Issue references join the existing research dependency
guard. New research must finish under the same current basis/comparison,
attestation, scope, reservations, independent review and CAS rules as before.
screen_reused: true is reported only on a proved retry. Fresh findings and
unresolved/uncertain screens use the existing independent-screen path.

New screen receipts also preserve an exact screening-subject hash. A change
only to the final explicit 方針/解決方針 section can retain the previous
screen, while obtaining fresh research input for that plan. Title, symptom,
reference, body outside that final plan section, and owner non-record notes
must be unchanged. Ambiguous section structure is not guessed. Older
receipts without the subject hash require the complete original source hash
to match. This is not an unconditional reuse of old research or old model
work. Each historical project identity change requires the same-ref
configuration proof below. An unproved older boundary cannot authorize reuse. Repeating the AI screen is not
needed merely because a model basis changed: the historical screen basis is
checked against the historical board and the new research uses the latest
current basis.

The full history proof is read-only and runs on explicit retry, not each
queue poll. V2 caches the exact three owner receipt hashes for SCREEN finish,
start and assigned. Every later queue / claim / native or durable execution
checks those three exact owner notes in its already authenticated Issue
snapshot, including their content, actor, source, basis and historical
lifecycle. A missing, edited, duplicated or malformed receipt blocks the
ticket with screen_retry_proof_invalid and prevents an existing active job
from starting or completing. There is no additional remote history walk on
normal polls. Explicit release/fail of a stale job remains possible; the
operator may then retry and either prove a valid canonical screen or use
normal fresh screening.

The retry and any proof-bearing claim are post-CAS readback verified. If a
historical owner receipt changes inside commit, no confirmed reuse, launch,
run or grant is returned: POST_CAS_UNCERTAIN requires reconciliation.
An already-committed invalid retry/claim is blocked by the next snapshot.
Old V1 cached proof without all three hashes is not a launch authorization;
explicit retry may reconstruct a V2 proof from actual history. Retry itself makes no configuration changes or direct model edits. For an older deployment
that already wrote a bare discovered retry record, the same retry action
on its current sequence may restore the provable prior screen. Do not
manually fabricate screen fields or bypass a failed proof.

## Reuse after a same-ref configuration change

The drained v3 additive, capacity, block, dynamic, geometry and hair upgrade
commands bind a workflow transition to the repository, ref, parent revision,
source and target config hashes, identities, board and owner receipts. The
trusted writer checks the registered config rule, pinned plan, publication
acknowledgement, exact readback and first parent before saving a local
confirmation. No receipt or authorization field is accepted from a worker.
Ordinary commits must preserve the marker. Each crossed change needs its own
confirmation. Older unmarked changes are outside this authorization, even if
their transition string matches. A whole-model approval that also changes
configuration ends the previous chain for screening purposes.

Keep the trusted host's private `model.root/same-ref-screen-v1` directory
with its other local witnesses. It must be owner-only and support hard links.
The host account and its files are trusted, as for ledger publication.
A missing, ambiguous or altered confirmation cannot authorize a crossing.
If publication is uncertain, stop and reconcile the pinned ref and evidence
before resuming. Never manufacture evidence from the current ref or replay
a write on timeout. An intact v4 cutover retains v3 screen receipts.
Existing subject, recurrence, duplicate and assignment checks still apply.

Verification:

    PYTHONPATH=.:tests python -B tests/same_ref_history_test.py
    PYTHONPATH=.:tests python -B tests/same_ref_screen_test.py

    python -B tests/screen_retry_rehearsal_test.py
    python -B tests/screen_retry_cli_test.py
    python -B tests/research_guard_rehearsal_test.py
    python -B tests/workflow_test.py

All use neutral isolated local Queue or actual CLI/fake private REST fixtures,
not live repositories.

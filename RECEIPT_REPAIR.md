# Legacy completed inspection receipt repair

Only for a drained private project with producers stopped. Normal completed
findings with durable heads (including later held/reviewed/duplicate rows)
are unaffected. A completed finding without a head blocks normal tick and
is hidden from comparison/claim until repaired.

1. Stop the launcher and all previous senders; confirm no active jobs,
   reservations, uncertain publication POSTs or pending quality/comment work.
   A stopped publishing event may retain canonical waiting findings with
   no remote marker and created receipts with exact unique owner markers,
   durable heads and unique owner discovery-intake receipts matching the original finding; these events are verified and preserved.
2. Pin the current state ref and sequence using the authenticated store.
3. For one affected Issue, run a read-only plan:
   `python -m studio.dispatch repair-created --config PRIVATE.json` with JSON
   `{"issue":"1","expected_ref":"<state commit>","seq":123,"sender_stopped":true,"apply":false}`.
4. If verified, use the same input with `apply:true` and `--live`. The command
   re-verifies all parent history and the current exact Issue snapshot;
   records the ordinary intake head using CAS and posts its exact comment.
   No Issue creation, model mutation, history rewriting, or edits to the
   compact receipt are performed.
5. If the comment failed after the CAS, inspect the queue; use ordinary
   `repair` only if its pending comment is missing and the earlier sender
   is stopped. If the comment arrived despite the error, do not repost.
   A known-complete immediate replay at the new ref is a no-op. Old-ref
   replays fail. A progressed head is never replaced.
6. Re-pin the ref/sequence for each subsequent Issue. Resume only when
   `completed_unregistered` is zero and ordinary queue/receipt checks pass.

The complete historical chain must be readable, with contiguous sequences and the canonical initialization root (seq 0; truncated or seq1-root ledgers are not accepted); a verified historical
waiting → posting → created → complete sequence for the same inspection
actor/job and exact content ID is mandatory, each terminal event must have valid compact created receipts, each paused publishing event must have only canonical waiting/created findings (no posting, no waiting marker, and every created receipt already has a verified head/owner comment and exact original-content/intake linkage), any other pending record must match an owner comment and current head, no review-wait may remain, and the target Issue must have
never had a head or pending record. No caller-provided history is trusted.
The command may be slow on long chains; it intentionally fails closed if
history cannot be fetched. A private owner directly editing Issues during
repair is outside the controller CAS; the launcher must remain stopped
and the operator must avoid concurrent manual edits. This same-ref repair intentionally does not change project identity: a stale CAS is fenced, but an old writer that re-reads the new ref is not. Pin and deploy the repaired controller only after confirming the old launcher and senders are actually stopped; do not resume the old controller. Global snapshot and
target Issue are rechecked immediately before CAS.

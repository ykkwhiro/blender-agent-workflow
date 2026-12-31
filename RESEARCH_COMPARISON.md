# Post-screen research comparison isolation

The dispatcher has distinct roles. A screen decides symptom duplication; its
entire fixed comparison snapshot still must match at start and finish.
Research after an independent screen does not re-decide duplication and
receives the subject, explicit linked issues, the ranked six candidate
titles, prior plan and the canonical/duplicate evidence. Previously even an
unrelated candidate becoming duplicate changed the full comparison hash,
invalidating parallel research.

The new research-only guard is a bounded immutable claim receipt containing
the original comparison hash, fixed cohort, ranked/explicit presented IDs,
dependency closure, full source SHA for every fixed ticket and dependency,
and hashes of meaningful dependency records (not transient job IDs).
Related links, explicit Issue references (full title/body, authenticated owner
non-record notes, prior plans and other structured research record inputs),
and canonical/duplicate connections are closed transitively in both
directions. The shared reference parser recognizes bare #number, the
configured formal ticket ID, same-repository GitHub Issue URL (including
comment anchors), and owner/repository#number; it traverses structured JSON
strings and explicit singular/plural Issue-number/related-ticket fields.
All must resolve to a visible Issue in this exact project. Foreign,
unknown, malformed, encoded or ambiguous Issue-like references disable
scoped relaxation. Unknown ticket-like prefixes and external tracker,
ticket, work-item, or issue-like URLs are ambiguous; ordinary non-Issue
research/publication URLs and asset paths are not treated as Issue links.
The same parser checks returned reference/method/reason fields, including
structured JSON, so recognized aliases and unsupported reference-like
syntax do not silently disappear. This is conservative syntax checking,
not complete semantic inference about arbitrary language.

A different exact comparison hash is accepted only if all of the following
are true:
- The project uses the separate workflow screen/inspection roles and this
  research has a valid independent prior screen receipt; the model basis
  and subject source are still the same.
- Fixed candidate source hashes, presence, blocked status, presented order,
  relevant graph closure and semantic fingerprints of all dependencies
  match. A new direct duplicate or related reference invalidates the plan
  even if it arrived after the frozen cohort.
- The only changed candidate states are source-identical, independently
  screened open/nonduplicate tickets becoming duplicate of an existing
  verified screened canonical outside the dependency closure. Changed
  candidate content, missing records, ambiguous relationships, or any other
  state delta cause stale_comparison and revalidation.
- The actual research actor must explicitly declare every Issue input
  consulted, including independent lookups outside the supplied job.
  For relaxed finish only, return the V3 structured attestation:
  ```json
  {"research_dependency_attestation":{"sha256":"<contract.sha256>",
    "consulted_issues":["<subject number>","<presented/consulted number>"],
    "complete":true}}
  ```
  IDs are unique, positive numeric strings, include the subject and all
  presented Issue inputs, and are a subset of the full dependency set.
  All Issue references in returned reference/method/reason must be included
  in the declaration. If the actor consults **any other Issue** (even through
  an independent tool), or an unknown, foreign or ambiguous ticket input,
  it must omit the attestation: exact full comparison is then required.
  The old SHA-only field does not authorize relaxation. External non-Issue
  research references are permitted. This is an explicit actor assertion
  verified against the contract and known syntax, not proof of all arbitrary
  external reads or a semantic guarantee about free-form text.
- The controller re-reads the complete authenticated snapshot before
  accepting the relaxed result, then uses the unchanged normal state CAS.
  Existing remote Issue edits cannot be made atomic with ref CAS; the
  refreshed snapshot narrows the observation gap, without weakening
  existing subject input/source and branch checks.

The research input always returns its original `comparison`. The explicit
contract includes presented IDs and dependency IDs. It does not authorize
model edits or replace the independent review. For a relaxed accepted finish,
the record includes original/current comparison SHA, dependency SHA, the
declared consulted Issue IDs and exact unrelated duplicate IDs. The larger guard is kept only in historical
claim/start receipt; it is removed at terminal research transitions. Above
192 entries or 32 KB, or absent/unverifiable dependency receipt, use strict
full comparison. Existing assigned/running jobs from before deployment have no guard
and retain their original exact comparison contract. V1/V2 guard receipts are also treated strictly: neither can be used
for relaxation. V3 pins the actual presented Issue IDs and requires the
complete explicit attestation above. Screen,
legacy combined research/screen, model basis staleness, grants, reservations,
role caps, approval and integration rules are unchanged.

## Verification

```sh
python -B tests/research_guard_references_test.py
python -B tests/research_guard_rehearsal_test.py
python -B tests/research_guard_test.py
python -B tests/workflow_test.py
```

The fast rehearsal exercises actual Queue transitions and canonical durable
receipts in an isolated local store; the second test goes through the real
dispatcher CLI, local fake REST/CAS and neutral Blender fixture. Neither
contacts a live repository. A real adapter must be updated to return the V3 attestation only after
confirming its complete actual consulted Issue set. An old adapter or one
unable to establish that set keeps strict full comparison. This
feature does not increase configured worker/research caps; it prevents one
specific cause of avoidable research restart while independent screens run.

## Ticket-driven workers (research_intake_v1)

The producer keeps the existing evidence graph, digests and declared input
closure as host-only validation data. A ticket-driven worker receives one
subject: its assigned ticket, the current model, and registered, explicitly
linked artifacts staged for that ticket. It receives no other ticket's title,
problem, reference text, comments or comparison list. A worker's declaration
is about its own ticket: consulted_issues contains only its subject,
cited_issues is a subset of that subject, and title_only_issues is empty.
The producer separately checks the actual dependency and artifact proof; it
never manufactures a worker declaration of having read other tickets.

Existing ledger receipts and files are preserved. Drain old running assignments
under their original contract before switching the code: the new result
contract intentionally no longer accepts a ticket-driven worker's declarations
about other tickets. An explicitly linked artifact can accompany the current
ticket without sending its original ticket text.

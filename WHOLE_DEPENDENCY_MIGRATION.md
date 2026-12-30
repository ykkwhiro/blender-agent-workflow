# Whole-review additive material dependency migration

This restricted operator transaction is not a general config migration or
topology rewrite. It is available for hybrid typed/exclusive projects with
workflow and quality policy, without a geometry_v1 or dynamic_v1 policy.
Other projects are rejected (the old exclusive guard cannot verify changed
selectors safely). Existing review admission, claimant, worker grant and
independent reviewer rules are unchanged.

1. Prepare a normal exclusive whole worker candidate and submit it through
   the existing grant/worker finish. Keep both immutable .blend files locally
   and preserve candidate branch provenance. Start the actual independent
   review using the existing quality receipt workflow. Do not use ordinary
   review pass to install new dependencies; ordinary promotion validates the
   declared material selectors against the candidate.
2. Stop competing dispatch launchers. Drain all roles except the exact running
   whole reviewer, and resolve missing receipts or publishing outbox state.
   Preserve historical waits; their exact sources must remain available.
3. Prepare complete trusted SOURCE and TARGET configs. Only strict additions
   to existing material selector dependencies and UV lock groups may differ;
   all other policy, IDs, users, scopes, existing dependencies and locks
   remain. Both model/branch/hash and selector preflights must pass.
4. Run a read-only plan:

       python -m studio.whole_dependency_migration --source SOURCE.json --target TARGET.json --review-job JOB --approval-reference APPROVAL_REF

   Examine the plan, changed material guards/semantic dependencies, each new
   attribute's content hash and type/domain/count, exact candidate SHA,
   source and target config hashes, quality evidence, reviewer and worker
   history. Existing UVs, attributes, vertices, topology, shape keys and
   evaluated surface stay fixed. New packed image and shader group IDs must
   be actual declared dependencies reachable from an active shader output.
   Newly created physical UV layers must be explicitly used by a reachable
   shader or be the actual default render UV used by a reachable image.
   Non-GEOMETRY Attribute nodes and instancer-only UV sources never prove
   consumption of newly added mesh attributes or UVs.
   Conservative UV lock groups on existing mesh data remain enforced. Existing dependency contents cannot be
   replaced. New shader attributes must be reachable from a changed
   material's active output through the node group graph; unsupported,
   unreferenced, nonfinite, external or foreign data reject the plan.
5. After independent reviewer pass and explicit user approval of the pinned
   plan, the trusted operator invokes the following with the *actual review
   finish callback* on stdin (job/thread/base/candidate/verdict=pass/result/
   quality_receipt_sha256):

       python -m studio.whole_dependency_migration --source SOURCE.json --target TARGET.json --review-job JOB --approval-reference APPROVAL_REF --apply --old-launcher-stopped --user-approved --expected-plan PLAN_SHA256

   These flags record operator authorization; they do not infer it from an
   Issue or from agent prose. The command rederives the entire plan and uses
   the existing review finish checks. One non-forced ref CAS releases review
   reservation and installs the new basis and new config identity together,
   preserving old heads/history/events except the ordinary review finish and
   the newly appended inspection cohort. The review record contains plan,
   approval, provenance and new dependency/attribute fingerprints. Old
   config is fenced immediately. The common host promotion check compares
   the source and linked plan inputs, exact receipts, candidate, QA and
   first parent again before confirming the new working basis. The target
   config must use the same trusted host and private witness directory.
   An uncertain response exits with status 2. Never replay the apply call
   on an ambiguous commit or comment acknowledgement.
6. Verify the target queue/readback before restarting the launcher. This
   advances the working basis only; it does not merge or formally adopt
   unrelated files. Existing ready research authored on the old basis
   is revalidated by normal scheduling. Old inspections remain unchanged.
   Historical supersession proof may conservatively decline histories
   crossing this new combined transaction; it must not skip old work without
   proof.

## Recovery on the same trusted host

Keep both pinned configurations. Read the state ref before resuming work.
If the CAS did not land, check the original review under SOURCE. If the
target identity was committed, use TARGET for queue and recovery commands.
A pending promotion shows the previous basis and blocks dispatch. If the
exact v3 comment is missing, stop its sender and run the standard repair
with the current sequence. Fetch queue again after repair. Pass only the
current pending_promotion object on stdin to the authorized dispatch
reconcile-promotion command. It quarantines the reviewed candidate, checks
the old selector configuration against both config hashes and the original
basis, and restores the source project identity and inspection set in one
compensating CAS. Check the returned project and the source queue before
restarting the original configuration. Do not continue using the expanded
selectors on an old model. The review history is retained. A successful
confirmation cannot be rolled back with this command.

Test recovery with `PYTHONPATH=.:tests python3 tests/combined_approval_test.py`.


Neutral verification: `python tests/whole_dependency_test.py` and
`python tests/whole_dependency_negative.py` and
`python tests/whole_dependency_reachability.py` alongside workflow, whole exclusive,
additive migration and quality regression. Public code must contain no
project configs, references or model files.

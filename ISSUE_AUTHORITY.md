# Issue-only ticket storage (experiment)

## Intended workflow

- GitHub Issue is the source of truth. Its workflow label is the current stage, its priority label the priority, its body the problem, and its comments the work history. No separate ticket ledger is read by the new adapter.
- Current project baseline and project settings remain separate from the Issue. Migration preview emits only current baseline and identity; previous Git history is preserved for rollback, never required by the new adapter.
- Existing v4 event records are copied losslessly as comments, including research sources and related inspection evidence. Existing Issue body and comments are not overwritten. A deliberately deferred ticket can be marked deferred in the migration preview.
- An Issue comment is written before the label transition. There is no cross-request transaction in GitHub Issues: a serial authorized writer must reconcile the exact same operation after interruption before claiming anything else. This adapter does not support simultaneous independent writers.
- No production migration or label creation has been performed. Existing dispatch, model promotion, worker launch and review controls have not been switched to this experimental adapter. Do not run this new adapter and old dispatcher as writers at the same time. Independent review, full task lifecycle integration, and a private dry run are prerequisites to rollout.

Run the isolated storage and migration fixtures with `PYTHONPATH=tests:. python3 -B -m unittest issue_authority_test -q`.

## Filtered assignment branch

The sole purpose of this child branch is to stop normal full-ticket fetching. Query open Issues for active labels only to ensure a serial worker is free. Then query the requested ready label plus high, medium, low priority, stopping at the first match. Each request asks for one Issue, oldest first. No repository-wide Issue or comment list, no closed tickets, and no unrelated Issue comments. The worker receives only its selected Issue. The offline fixture compares 0 and 500 closed Issues and verifies identical request count. Production runner integration remains pending.

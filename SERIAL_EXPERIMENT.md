# Serial execution experiment (not for production yet)

This branch deliberately removes granular resource competition from the
ticket dispatcher while keeping Git's conditional state update and the
identity of the current edit grant. It tests a one-active-assignment-per-project
workflow, regardless of configured parallel capacity.

- An assigned or running ticket excludes all other claims, including research.
- A candidate awaiting independent review is processed before another ticket
  can be claimed. It cannot be silently adopted, discarded or overwritten.
- The host still holds the authoritative model pointer and checks the declared
  edit footprint, model revision, candidate/QA, ownership and result. These are
  model-protection and result-integrity checks, not parallel resource locks.
- No overlap, same-point, halo, group, or multiple-scope reservation competition
  is performed in the dispatcher. The compatibility `reserved` view consists
  only of a derived serial ticket marker (not a stored lock catalog). The
  existing historical record format remains unchanged in the experiment.
- Old active assignments/candidates must drain before switching. A snapshot
  with more than one active job is rejected rather than changing their state.
- Existing compatibility, ledger and standalone old controller modules are not
  removed in this branch. This is an isolated serial experiment, not the
  separate migration to per-ticket storage or a claim of production readiness.

The intentional limits change previously parallel examples. Run the serial
and ordinary pipeline tests; old parallel-specific tests are not serial
acceptance tests.

```sh
PYTHONPATH=tests:. python3 -B -m unittest serial_experiment_test ticket_pipeline_test ticket_scope_test five_worker_cycle_test
```

## Ready tickets after a model update

The current model version is not a reason to demote a prepared ticket. The
ordinary worker claim and explicit ready selection keep the plan and bind
the editing job to the latest model. A direct plan's original basis remains
history, not a requirement that the entire model is unchanged. Existing checks
of the actual ticket inputs and active edit/candidate integrity are retained.
For a vertex-index-specific plan, a different version alone is allowed when
the existing actual geometry fingerprint is unchanged; changed geometry still
fails the existing footprint check, not an automatic return to research.
The offline serial fixture simulates a previously approved model pointer
change between planning and claim; it does not simulate a passed Blender
candidate or replace real independent review.

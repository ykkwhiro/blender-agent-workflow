# Work assignment preflight

Before enabling the candidate, drain or reconcile pre-existing assignments
using their original procedures. No old job receives a destination by inference.
A job that is already running can still report its result. This feature does
not repair an earlier start, redeliver a message or manufacture activity.

Register only the actual existing Work destinations in the trusted private
project configuration. Adding or removing a registration does not change
the project identity. For example, the shape below illustrates one native
inspection registration. The identifiers are examples, not usable endpoints.

```json
{
  "work_routes_v1": {
    "example-inspector": {
      "mode": "native", "role": "inspection", "thread": "example-inspector",
      "project": "<existing project identity>", "enabled": true,
      "input": "inspection.job.v1", "output": "inspection.finish.v1"
    }
  }
}
```

- A native entry key is the exact registered thread. A durable entry key
  is an existing durable actor. Its thread, role and project must match a
  connected and enabled entry in durable_endpoints_v1. An enabled, idle
  endpoint still needs a compatible Work registration. Do not copy credentials
  into either table. Use distinct destinations and the actual project roles.
- The format IDs are the role followed by .job.v1 and .finish.v1. They
  identify this dispatcher's existing job JSON and role-specific callback
  payload contract, including any job-specific optional data. They do not
  establish that a remote service is reachable or implements the contract.
  Host setup must independently confirm the destination and actual formats.
- Missing, malformed, unavailable or incompatible registration leaves the
  item in the queue. Query queue and inspect waiting_for_work_route. After
  registration, use a normal tick on the same board. Do not register a new
  inspection or retry a prior job to compensate for a missing route.
- The host receives work_assignment with a new claim. Use the matching
  start protocol and pinned actor. Resuming an assigned job replaces its
  job ID and returns the original verified work_assignment. Use the new
  job ID for start. The thread stays empty until start is confirmed.
  A changed or missing registration blocks resume before the ID changes.
  Completion policy still limits allowed choices. A native claim needs
  explicit start. Only the existing validated
  durable-start response can produce a one-shot intent. A claim or intent
  does not prove a send or an active Work.
- A registration change between claim and start blocks the stale start.
  Do not substitute another Work or create an automatic retry. An in-flight
  issue must be reconciled by the ordinary procedures.

This candidate requires registrations for all new dispatcher claims.
Configurations and test fixtures without them will wait.

## Local component host

Keep the trusted role command file unchanged. For each existing local
actor, register its exact name as a native route above and also put the
name and role in the same project's private local roster. Use a separate
name for each actual slot. This example selects the inspection route
shown above.

```json
{
  "local_host_actors_v1": {
    "example-inspector": "inspection"
  }
}
```

The roster is operational and does not change the project identity. It
does not register a destination by itself. Use distinct actors for local
and other hosts. The ordinary dispatcher can see all registrations.
Do not assign the same actor to a second host.

The component host applies --local-host at claim and start, including
quality processing. Inspect that view with
`python3 -m studio.dispatch queue --config PROJECT.json --local-host`.
It uses only the intersection of the roster and valid free native routes
of the same role. Missing, disabled, mismatched, busy or durable entries
cannot supply a local assignment. An eligible item without a destination
stays waiting. Register it and use the usual tick on the same board.
For an assigned job, use the same filter when explicitly resuming it.
A roster change does not reroute an existing job. Reconcile interrupted
starts and any pending spool before restarting. Running callbacks and
continuations retain their original identity.

Run PYTHONPATH=.:tests python3 -B tests/work_routes_test.py in the source
root. Run PYTHONPATH=.:tests python3 -B tests/local_assignment_test.py
for assigned-job recovery and the local command host. Both suites use
temporary local fixtures and never invoke an AI provider.

## Five workers for ticket intake

The preset in `config/five-workers.json` names five logical actors. Each actor
can hold one assignment. The existing project capacity, backlog and resource
locks continue to limit concurrency. Research and planning share the research
capacity. Set that capacity to at least two if both should run on different
tickets at the same time, subject to the project limits.

| Assignment | Default actor | Registered role | Output |
| --- | --- | --- | --- |
| Issue | issue-1 | inspection | Findings for an inspection with registered inputs |
| Research | research-1 | research | Sources and findings, or hold |
| Plan | plan-1 | research | Method, scope, operations and acceptance criteria, or hold |
| Edit | edit-1 | worker | Candidate and verification evidence |
| Independent review | review-1 | review | Verdict, with separate approval required for a pass |

For new ticket intake, the queue reports `ticket_progress` with separate
stage and status fields. Registration limits on the two research actors use
`"stages": ["research"]` and `"stages": ["plan"]`. A registration without
that field can cover both stages, but the researcher cannot decide the plan
for the same ticket. Invalid stage registrations stay unavailable.

Use the real native actor names in a private copy of the preset. Build a new
configuration from an existing component project with workflow and quality
policies. The command writes a new private file and leaves the input intact.
The generated roster replaces the route table in that copy. Reconcile old
assignments before switching configurations. The command provisions no accounts,
sessions, schedules, or external workers.

```sh
python3 -m launcher.five_workers --config PROJECT.json --actors ACTORS.json --output FIVE.json
python3 -m launcher.work_cycle --live --config FIVE.json --journal PRIVATE.sqlite
```

The second command needs a trusted `blender_workflow.host` entry point named
`native` with the existing Work port methods. Use one writer per project and
keep its private journal across restarts. The process polls until its host
requests a stop. With `--once` it performs one pass. A supervisor may restart
a stopped writer. The writer itself handles completion and refill.

- The adapter implements `open_fresh_context(project, actor, job)` and returns
  a mapping containing the same job, `fresh=True` and a unique `context_id`.
  It must create an empty conversation without history, shared memory or access
  to previous workspaces. The stable actor identifies a route. Each assignment
  gets its own conversation and staged directory. Only the staged folder is
  exposed to the role. The host passes `context_id` as a keyword argument to
  `dispatch_once` and requires the receipt to echo it alongside contract and turn.
  A missing method prevents new reservations. An unconfirmed or reused context
  blocks delivery. The journal retains a fingerprint to detect reuse across jobs.
  The trusted adapter must not expose its Git credentials, the repository checkout,
  the ticket board, other assignments, or the host journal to a role. A role
  receives only its current staged inputs and returns that assignment's output.
  A staged folder and a fresh-context receipt alone do not establish filesystem
  or account isolation. In particular, same-Work operation with a shared
  authenticated checkout is not proof of this permission boundary; verify the
  actual transport before production rollout.
- An optional adapter map `ticket_stages` can further restrict actors. The producer
  selects the first eligible ticket in scheduler order and rechecks it before
  reserving it. No worker or adapter receives the queue or chooses from issue IDs.
  `pick_ticket` is no longer called by the normal Work cycle.
- The runtime checks fresh inventory before starting more work. A missing or
  uncertain start blocks additional starts in that role. It cannot trigger
  redelivery. A verified terminal releases the worker for another assignment.
  A review pass still requires approval for the exact submitted result.

Run the offline checks from the repository root. They use temporary stores,
a simulated provider and simulated Blender results. No live adapter is needed.

```sh
PYTHONPATH=tests:. python3 -B -m unittest five_workers_test five_worker_cycle_test ticket_cycle_test ticket_pipeline_test ticket_resolution_test ticket_scope_test tickets_test work_cycle_queue_test work_runtime_test host_reliability_test
```

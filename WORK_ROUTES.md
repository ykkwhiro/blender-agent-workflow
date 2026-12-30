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

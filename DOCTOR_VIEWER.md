# Read-only installation doctor and review viewer

This read-only diagnostic is part of the generic controller. No project
state changes, ticket writes, provider start or public hosting are implied. Keep all input files and report output in a private directory.

## Verify installation

```sh
python -m studio.doctor --config PROJECT.json --roles ROLES.json --basis BASIS.json
python -m studio.doctor --config PROJECT.json --roles ROLES.json --github-read --preflight
python tests/doctor_viewer_test.py
```

The first command validates schema, local immutable file, executable access,
and command definitions; it does not assert that real actors are connected.
The second explicitly permits read-only authenticated GitHub GET and local
Blender typed preflight. No paid API is called. Supply trusted optional
`--runtime RUNTIME.json` and `--monitoring MONITOR.json` observations to verify
one fresh observation or monitor cycle. Missing or stale runtime is unknown.
Provider launches, billing, real inspection and rendering/judgment are never
inferred from command existence; independently verify with the project's
authorized neutral rehearsal adapter and actual actor observation. No
credentials, provider command arguments or local paths are printed.

The doctor separates local preflight from operational readiness. A capability
declaration is not proof of deployment. Operational readiness requires
authenticated durable role receipts, trusted actual actor observations, exact
quality receipts and the configured monitoring/private viewer checks. See
[Operational readiness evidence](DOCTOR_OPERATIONAL_READINESS.md) for the
full contract, trust boundary, required evidence, and test commands.

## Generate private human review snapshot

```sh
python -m studio.dispatch queue --config PROJECT.json > QUEUE.json
python -m launcher.review_viewer --config PROJECT.json --queue QUEUE.json \
  --monitor MONITOR.json --runtime RUNTIME.json --evidence EVIDENCE.json \
  --image-root PRIVATE_IMAGES --output PRIVATE_REPORT.html
```

QUEUE is the real command output; MONITOR is the complete single-cycle
monitor output, RUNTIME the actual host runtime JSON. Different project,
sequence, stale report, or unknown observations are not counted as active
execution. EVIDENCE is an optional trusted private JSON file:

```json
{
  "basis_updated_at": "2027-01-01T00:00:00Z",
  "comparisons": [{
    "view": "VIEW_A",
    "candidate": "candidate label",
    "reference": {"file":"reference.png","sha256":"<64 hex>"},
    "latest": {"file":"latest.png","sha256":"<64 hex>"},
    "previous": {"file":"previous.png","sha256":"<64 hex>"},
    "updated_at": "2027-01-01T00:00:00Z",
    "result": "Recorded review evidence"
  }]
}
```

The report displays reference/latest/previous side by side, with local PNG
content hash checks, size bounds and root containment. Input text is escaped,
external resources/scripts disabled, and existing output cannot be overwritten.
No public hosting or comment submission is implemented; opening the private
HTML is the operator's action. The report is a snapshot, not proof of live
human access. Refresh by generating another unique snapshot when state
updates. Private images and runtime data are embedded; do not publish them.

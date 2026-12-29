# Blender Agent Workflow

A project-neutral Blender collaboration controller: inspect and investigate
issues, assign independent edit jobs, reserve conflicting resources, reconstruct
verified patches on the latest model, and perform independent acceptance review.
Durable inspection events, separate lower-cost duplicate routing, trusted render
receipts (built-in named scenes or a trusted project shooting adapter), and a private review viewer are integrated in the complete workflow
configuration. An optional read-only watchdog reports workflow stalls and inconsistent
execution observations without running an LLM continuously.

## Quick start

Requirements: Python 3.12, Blender 4.3.x (tested with 4.3.2), GitHub CLI for
live private-project operations, and Node.js for the optional connector tests.

```sh
python -m pip install -r requirements.txt
python -m studio.dispatch capabilities
python -m studio.monitor --capabilities
python -m studio.dispatch capabilities --config templates/dispatch-workflow.json
python tests/dispatch_test.py
python tests/monitor_test.py
```

The example configurations and test fixtures are fictional; offline tests
generate their own assets. To use a real project, prepare the private
configuration and verified model described in [GENERIC_INSTALL.md](GENERIC_INSTALL.md).

## What is supported

- Dynamic fixed-topology vertex and existing relative shape-key reservations.
- Existing POINT/CORNER float-color attributes, with protected coordinate data.
- Native material, packed image, supported Curves and independent object
  exchange; shared dependency and UV exclusion.
- Independent object transforms and legacy typed data adapters.
- Explicit exclusive whole-model fallback for unsupported/ambiguous changes.
- Priority scheduling, bounded parallel workers, receipt-verified claims,
  safe extension/rebase, independent review and CAS-protected state.
- Read-only workflow monitoring with actual runtime inventory when connected,
  notification deduplication, and anomaly diagnosis evidence.

**Public source ≠ public project data.** Use a separate private repository,
private model directory and private observations/patches for every artwork.
No artwork, production configuration, provider account, credentials,
reference media or model weights are distributed here. No default LLM provider,
billing or real worker launch is implied by installing the code.

## Documentation

- [Installation and role contracts](GENERIC_INSTALL.md)
- [Dispatcher and operator entry points](DISPATCH.md)
- [Dynamic vertex/key/color reservations](DYNAMIC_VERTICES.md)
- [Native data-block exchange](DATABLOCKS.md)
- [Geometry guard and pose capture support](GEOMETRY.md)
- [Monitoring service and observation contract](MONITOR.md)
- [Installation doctor and private review viewer](DOCTOR_VIEWER.md)
- [Operational readiness evidence](DOCTOR_OPERATIONAL_READINESS.md)

Project-specific model quality criteria, real provider commands, inspection
and reviewer provider integrations, and private viewer access remain explicit
deployment responsibilities. The generic controller and viewer are supplied. Unsupported data are not silently accepted.

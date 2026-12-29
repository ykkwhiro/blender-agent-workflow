# Dispatcher contract

Each project uses a trusted configuration, separate private repository/Issue
queue and local immutable model store. The code release may be public;
production project repositories, models, assets, patches and observation
records remain private. Never copy private configuration into source control.

See [GENERIC_INSTALL.md](GENERIC_INSTALL.md) for installation, adapters and
roles. The system has three production roles: read-only research, reserved
editing, independent integration review. An inspection adapter creates issue
records; there is no separate formal-ticketing role. Monitoring is separate
and read-only.

## Operator commands

```sh
python -m studio.dispatch capabilities --config PROJECT.json
python -m studio.delta_cli preflight --config PROJECT.json < basis.json
python -m studio.dispatch queue --config PROJECT.json
python -m studio.dispatch tick --live --config PROJECT.json
```

Live operations require authorization on the project's private repository.
The dispatcher produces a durable claim before work is launched; actor
identity and start receipt must match. Each action takes one JSON object
over stdin. Workers need the current grant for check/extend/finish. Research
returns comparison/verdict/reason/reference/method/scope and operation_types,
or a validated dynamic vertex request. Worker finish takes its exact basis,
typed patch, grant, result and evidence. Whole-model exclusive scope requires
separate explicit whole_blend plan, candidate pointer and changed scope.

A component merge is reconstructed from private patches on the latest
verified basis; independent reviewer passes that exact candidate pointer.
CAS protects each state change; on uncertain write or interrupted receipt,
stop and reread the queue. Use existing repair/resume/retry/release commands
only against verified state and authorized jobs, not automatic force-release.
No source-code main merge, automatic purchase, or real provider invocation is
implicit in these operations.

`studio.control` is the offline, metadata-only planner for an authenticated
host-supplied full snapshot and authorization envelope. It returns proposed
mutations; the host verifies and publishes them with CAS. It cannot authorize
editing, native payload integration or dynamic reservation without the
trusted local model. Use `launcher/connector_control.js` for a generic injected
connector. All actual AI commands and credentials are operator-provided.

`launcher.component_host` is the local process coordinator. Role commands
read the actual confirmed job, thread, grant and config over stdin and return
one callback payload. Uncertain callbacks stop the host. Optional
runtime inventory feeds the read-only monitoring service. See [MONITOR.md](MONITOR.md).

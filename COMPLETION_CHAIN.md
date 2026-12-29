# Trusted completion chain

Use the same sole, long-lived writer `python -m studio.producer_session --live --config PRIVATE.json`. Send **one JSONL command per actual finished provider turn**. It performs the ordinary authenticated observation, terminal callback, release/retention of the existing reservation, scheduler tick, and at most one verified durable start. A successful candidate is still only a *working-basis* change after existing independent review. This command does not adopt a final model, merge Git, send a provider message, render asynchronously, or poll providers. The private host owns provider evidence, delivery and worker-result parsing. No new board keys or migration required.

## Input

```json
{"action":"complete-and-dispatch","payload":{"kind":"durable","observation":{},"callback":{},"dispatch":{"durable_actors":[],"native_roles":[],"max_steps":8,"allow_review_pass":false}}}
```

Fill `observation` and `callback` with the exact existing `durable-observe` and `durable-callback` payloads (see DURABLE_ENDPOINTS.md); keys, project/actor/job/attempt/endpoint/start receipt, provider turn and terminal receipt must match. `terminal` completed/failed/cancelled, or proven `not_delivered`, only. `callback.operation` is `finish` or `fail`; supply the role-specific structured result unchanged, including grant, comparison, complete consulted-issue guard attestation when applicable, patch/candidate and evidence, QA receipt and verdict. `fail` for a terminal business HOLD is a deliberate host selection, not an automatic inference from a missing result. Research/review HOLD uses the existing finish verdict. No arbitrary worker-supplied actions are executed. The host must independently obtain actual terminal evidence and the worker's result; the SHA binding alone does not authenticate a provider or approve QA.

`dispatch` is trusted operator policy, never a worker-provided result. List only currently permitted connected durable actor names (from private config), and any roles for which the host can explicitly start a native worker. The normal scheduler rank and outbox FIFO remain authoritative; if its next role has no authorized endpoint/role, stop without claiming it. With `max_steps=0`, complete only. `max_steps` 0–8 bounds tick/maintenance steps, not verification steps. `allow_review_pass=true` is explicit operator authorization for the normal independent review's working-basis advance, not permission for final adoption/merge; otherwise a review pass returns no-run before mutation. HOLD/revise remain allowed.

### Native terminal evidence

Native starts have no durable one-shot provider attempt. Get the current running job binding using:

```json
{"action":"native-completion-contract","payload":{"project":"PROJECT_IDENTITY","job":"EXACT_JOB"}}
```

It returns `native_contract` with project/job/thread/role/current row sequence and exact receipt. Host obtains actual provider turn and terminal status and uses:

```json
{"action":"complete-and-dispatch","payload":{"kind":"native","terminal":{},"dispatch":{"durable_actors":[],"native_roles":["research"],"max_steps":8,"allow_review_pass":false}}}
```

`terminal` contains exactly the returned six contract fields plus `turn`, `outcome` (`completed`/`failed`/`cancelled`), `provider_evidence` (SHA256 of the actual immutable host observation), `observed_at` (fresh timezone-aware timestamp at or after the bound row), `operation` (`finish`/`fail`), `payload` (ordinary callback fields except job/thread), and `provider_receipt` computed by `studio.completion.native_receipt(terminal)`. For a native job, the operator must independently establish the provider-to-thread/job mapping; unlike durable attempts, a native terminal observation is not separately persisted as a provider receipt/turn ledger. The existing immutable job/row/thread, source, grant, comparison, review and terminal state prevent re-applying the same completed job. The host must not reuse provider evidence across different native jobs. For stronger provider receipt/turn reuse protection, use durable endpoints.

## Output and recovery

- `completion_confirmed=true` means the normal callback receipt was read back successfully. `completion.released` is the ordinary answer: typed worker `review_wait` may intentionally **retain** its resource reservation until independent review. Never free it early.
- Only the top-level `run=true, launch=true, phase=ready_for_host_delivery` and `next_launch.durable_launch.one_shot=true` authorizes a **new one-time** host delivery. It has `provider_invoked=false`. Never act on `steps` or `claim` as a launch. If response or host delivery is lost/unknown, inspect durable state and reconcile; never redeliver this attempt by replaying the completion.
- A native next role gets a verified exact `claim`, `native_claim=true`, `run=false`, `launch=false`. Native starts lack durable delivery reconciliation: the host must start exactly that assigned job using its existing trusted native admission/launch mechanism. Do not miscount it as active. `quality_capture_required` is an exact assigned review claim waiting for `quality-render` / `quality-ready` first, not a launch.
- Each CAS is independently verified; a chain is **not** a multi-operation atomic transaction. The response lists confirmed steps, and on error returns `run=false, launch=false, reconcile=true` and the phase. A terminal observation may remain committed if callback validation fails; correct the original callback only after checking the exact current attempt. If callback succeeded but next claim/start failed, do not repeat the completion to launch another job. Reconcile the existing assigned/intent/receipt/outbox state using the normal commands. Unknown provider receipt, issue POST, CAS or acknowledgement is never retried automatically. Replaying a completed or replaced attempt is rejected, including after producer restart.
- All phases pin exact project configuration, state ref/tip/seq/board hash, and scheduler Issue snapshot across new claim admission. Existing V8 history proof and readback remain mandatory. External GitHub state can still change after the final confirmed read; no cross-service atomicity is claimed.
- Separate simultaneous terminal events are sent sequentially to the same JSONL writer. Do not create one producer per callback. The existing connector research-only `studio.control` continues to support its original single-transition contract and rejects the new multi-step command. To perform a completion chain use the authenticated local session, not the pure connector planner. Neither supplies provider connectivity.

## Validation

`python tests/completion_session_test.py` runs the actual producer entry point, actual Blender fixture and authenticated fake REST transport, with no production changes. The existing connector, workflow and research guard tests remain applicable. Timings are fixture measurements excluding real dispatch/provider/network latency. The main improvement is eliminating host round trips between verified transitions, not skipping verification or making external CAS atomic.

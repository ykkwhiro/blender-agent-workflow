# Project installation

## 1. Prepare one isolated project

The reusable code can be public; the actual work repository, queue, model
files, references, patches and runtime metadata must remain private. Create
a separate private project repository and a private model directory. Do not
copy the real project config into this source tree.

Use `templates/dispatch-workflow.json` for the complete automatic workflow.
The older `templates/dispatch-component.json` and `config/example-whole.json` are
legacy adapter-only configurations, not complete workflow installations.
Use the selected **fictional template**, replace all sample identities/paths/hashes, and
set the project's exact immutable basis pointer. Use `typed_exclusive_v1`
if some operations need the exclusive whole-model route. Choose role limits,
quality references, and independent acceptance criteria. Existing objects
and topology must be discovered from the actual verified model; never infer
configuration from an Issue body.

```sh
python -m studio.dispatch capabilities --config /private-path/project.json
python -m studio.delta_cli preflight --config /private-path/project.json < basis.json
```

## 2. Enable supported adapters on the current verified basis

Each preparer is a local Blender script that writes a **new** trusted config
from old config, basis pointer, selector/policy input and new output path.

| Adapter | Preparers and constraints |
|---|---|
| Dynamic positions, existing relative keys and POINT/CORNER FLOAT_COLOR | `adapters/dynamic_prepare.py`; dynamic IDs + bounded adjacency halo, fixed topology, old-value checks. Color requires explicit opt-in; alpha/coordinate attrs protected. |
| Material, packed single image, native Curves, independent EMPTY/simple MESH object | `adapters/block_prepare.py`; actual local users, existing immutable dependency closure, shared UV/mesh/group exclusion. |
| Independent quaternion object transform | `adapters/object_transform_prepare.py`; verified uncomplicated object/data dependencies. |
| Upgrade point-only hair to native unit | `adapters/hair_upgrade_prepare.py`; trim incompatible old scopes before adding native scopes. |
| Legacy fixed region | `adapters/geometry_guard.py`; retained for explicit configured resources. |
| Unsupported or ambiguous change | Explicit whole_blend scope and exclusive review path. |

For example, input `templates/adapter-selectors.example.json` illustrates
neutral selectors. Pass the corresponding map/policy (not its outer example
container) to the preparer:

```sh
blender -b --disable-autoexec CURRENT.blend --python-exit-code 1 \
  -P adapters/block_prepare.py -- OLD.json BASIS.json SELECTORS.json NEW.json
python -m studio.delta_cli preflight --config NEW.json < BASIS.json
```

Use the matching drained migration CLI (`studio.block_migration`,
`studio.dynamic_migration`, `studio.hair_upgrade_migration`,
`studio.geometry_migration`, `studio.capacity_migration`). Plan-only first;
stop old launcher and drain jobs/held review reservations, verify current
basis, inspect plan, and only then use the documented explicit publish gate.
Never copy a fixture basis or old project state ref. A config identity
mismatch stops dispatch.

## 3. Connect real role commands

A project supplies five trusted role commands: inspection (reference comparison),
screen (lower-cost duplicate classification), research (method), worker, and independent review. Each receives the confirmed job/actor/grant/config as JSON on stdin,
returns one JSON callback on stdout, and never independently writes queue
state. The host owns dispatch receipts and model acceptance.

```json
{
  "inspection": ["python", "/private-path/inspection_adapter.py"],
  "screen": ["python", "/private-path/screen_adapter.py"],
  "research": ["python", "/private-path/research_adapter.py"],
  "worker": ["python", "/private-path/worker_adapter.py"],
  "review": ["python", "/private-path/review_adapter.py"]
}
```

```sh
python -m launcher.component_host --config PROJECT.json --roles ROLES.json --validate-only
python -m launcher.component_host --config PROJECT.json --roles ROLES.json \
  --runtime-out /private-path/runtime.json
```

The controller records an inspection event for each configured perspective
and immutable basis, including the seed and every independently reviewed
update. Claim/start is durable before the actual provider process runs. The
inspection adapter returns bounded findings:
```json
{"findings":[{"title":"Visible defect","problem":"Describe actual symptom and view","reference":"Reference condition","priority":"高"}]}
```
The controller creates issues via a durable publication outbox; repeated
findings in a single response are collapsed. A deterministic private marker
reconciles uncertain Issue POST results; a missing receipt stops dispatch
rather than blindly repeating the POST. Only an operator who confirmed the
previous sender stopped and no Issue exists can explicitly retry that event.

Screen receives the actual comparison candidates and snapshot, returns
`{comparison,verdict:"same"|"different"|"uncertain",target,reason}`.
Same unresolved symptom links to the canonical Issue; its research payload
includes duplicate evidence.

### Streaming the inspection outbox

An owner-authenticated finding Issue is registered as a durable discovery
head in the same CAS transition that marks the finding created. It can be
screened, investigated and assigned independently of the rest of that
inspection batch. After a verified registration, the dispatcher admits
one available downstream role (review/worker, then research, then screening)
before advancing the next publication step. Priority ranking within each
role and all reservation/capacity constraints remain unchanged. If no
role is eligible, publication continues. A pending uncertain Issue POST
always takes precedence over claims; absent or conflicting marker evidence
requires explicit reconciliation and is never blindly reposted. The same
canonical pending-comment recovery protects formal discovery heads.

New screen/research claims freeze the currently confirmed comparison
cohort. Later findings compare against already registered tickets, but
their addition alone does not invalidate an in-flight comparison. Changes
to the existing cohort, an existing target's duplicate/resolved state,
or a new working basis still require revalidation. Existing active claims
without a frozen cohort retain their prior validation behavior.

Older publishing events may already contain created receipts without
formal heads. The dispatcher safely backfills these one at a time from
the exact finding marker and owner; existing heads are never overwritten.
Previously completed historical events retain their existing issue/claim
behavior. No state reset or configuration identity change is required,
but stop/drain the old writer before switching code versions. Do not
manually edit queue state.

Verify with `python tests/streaming_intake_test.py` and the workflow
regression. Fixtures use only a fake GitHub remote and generated local
Blender scenes.
 Same reviewed/closed symptom is recurrence and
receives new investigation on the latest basis. Different is new; uncertain
is held. Research only writes reference/method/operation_types/scope (and
vertex_request when required); it must not repeat the duplicate decision.
Research uses verdict different for a proposed plan or hold for unsupported
work. The dispatcher reserves and assigns the prepared item. Scope extension
passes vertex_request or scope names; receive a fresh confirmed grant.

`quality_v1.conditions` configures the actual named scene, camera, lighting
condition, reference image path/hash, resolution and samples. Trusted controller
renders previous and candidate on review claim, captures real camera/light/world
guards, and stores exact image SHA-256 and basis/candidate receipt. Reviewer
must return the matching `quality_receipt_sha256`, exact base/candidate and a
visual verdict; missing or changed evidence cannot advance the basis. This
gate proves valid comparable captures, not artistic similarity by itself.

For an existing project-specific shooting kit, configure a controller-owned
trusted render adapter instead of named scenes. No command may come from an
Issue, worker callback or worker-controlled checkout. The configured command
receives one JSON request on stdin and returns exactly one JSON receipt on
stdout. For example, add to the quality policy:
```json
{"adapter":{"argv":["python","/private-path/render_adapter.py"],"timeout_s":600}}
```
Optionally pin the private adapter/kit files with
`"files":[{"path":"/private-path/render_adapter.py","sha256":"<actual SHA256>"}]`.
The adapter runs only in the trusted controller environment and must verify the
immutable input, apply the requested trusted condition, actually render a PNG
at the exact requested output path and return the measured capture guards. Each
condition can have an additional bounded, trusted `adapter_input` object
for project-specific pose/view parameters. The request contains contract_version,
job, label, basis, candidate, model, model_file, condition, condition_sha256,
reference_sha256, output. Return exactly:
```json
{"contract_version":1,"ok":true,"model":"<exact model pointer object>","condition_sha256":"<actual>","reference_sha256":"<actual>","output":"<requested path>","image_sha256":"<actual>","capture":{"camera_guard":"<actual hash>","light_guard":"<actual hash>","render_guard":"<actual hash>"}}
```
The model value is the full JSON pointer object, not text. The capture object
must describe actual camera/light/render settings consistently across base and
candidate, not merely copy requested values. The common gate verifies exit
success, exact pointer/condition/reference/path/hash, actual PNG bytes, all
capture guards, pinned files and reconstructed request/receipt hashes.
A configured adapter is not evidence of a working connection: doctor reports
unknown until an exact successful receipt is available. A trusted adapter is
responsible for honest actual capture; arbitrary external software is not
implicitly trusted or auto-installed.

`--validate-only` checks schema and executable presence, not provider launch.
Use `studio.doctor` for local model/preflight/queue/evidence/runtime and UI
readiness. Connect the actual authorized model/provider role commands; source
fixtures use no real LLM or additional paid API. Legacy live projects must
drain jobs/reviews and use `studio.workflow_migration --source OLD.json
--target NEW.json` with the verified plan and stopped old launcher. New config
identity is checked; no silent migration.

Host retains private callback input/stdout/stderr spool until durable callback
confirmation. If a callback or start outcome is uncertain, reconcile exact
queue/receipt and actual actor state before archiving the private spool; do
not restart or launch duplicate work. Idle polling defaults to 30s; active
polling remains bounded. The optional pose bridge is available to compatible
project render adapters.

## 4. Monitor without continuously running a model

```sh
python -m launcher.monitor_service --config PROJECT.json \
  --state /private-path/monitor-state.json \
  --runtime /private-path/runtime.json --expect-runtime --interval 30
```

The default local inventory coverage is partial. Only set
`component_host --runtime-coverage complete` after proving there are no other
execution hosts. External runtime adapters must supply actual observations;
if absent/stale/partial, complete instance count is unknown, not inferred
from the durable queue. The service atomically persists previous observation
state; reports `notifications` and `diagnose` only by transition/reminder.
Forward nonempty diagnosis findings to an authorized diagnosis adapter. The
read-only `launcher.review_viewer` can display actual actor observation, queue,
monitor and latest verified comparison images; see [DOCTOR_VIEWER.md](DOCTOR_VIEWER.md). No automatic release, callback
retry, project update, LLM spawn or purchase is performed by monitoring.

Use [MONITOR.md](MONITOR.md) for connector envelopes, anomaly types,
notification suppression and the read-only API.

## 5. Known boundaries

- Unknown hair attachment/root motion, external/linked blocks, new IDs,
  unsupported shaders, complex objects, retopology, weights/rig, UV writes,
  and mixed unsupported data changes use explicit exclusive fallback.
- Native Curves can add/remove strands with verified existing anchors;
  relationships not safely established are held, not guessed. Independent
  object exchange supports only safe simple EMPTY/MESH data closure.
- Actual production deployment, provider credentials, private viewer access and
  inspection quality references are real project integrations. They require
  operator configuration and verification; source tests alone do not prove
  they are connected.
- Keep per-project references, actual model hashes, runtime/monitor state,
  callback logs, patches, assets and credentials out of this public source
  repository.

# Dynamic existing-vertex and relative shape-key reservation

This is a common dispatcher adapter, independent of the character or fixed
region names. The only project configuration is the existing mesh selector,
fixed topology/user fingerprint and resource budgets. No vertex allow-list
is stored in the project configuration.

## Contract
Research proposes a new ticket plan:
```json
{
  "scope": ["dynamic_vertices"],
  "operation_types": ["mesh_vertex"],
  "vertex_request": {"mesh":"Existing mesh","indices":[123,124],"rings":1,"type":"mesh_vertex"}
}
```
For an existing relative shape key, use operation_types ["shape_key"] and
vertex_request type "shape_key" plus "key": "Existing key". Basis selection
and topology are trusted system inputs, not asserted by a worker. The
controller on research finish computes the finite one-ring halo, validates
mesh identity, local IDs, topology, users, relative key chain and spatial
hair separation. It stores the canonical plan in the ticket receipt. Worker
claim revalidates the plan and acquires the point-address locks for edited
IDs plus halo. This is shared across vertex and key operations, including
legacy static point locks. The halo is protected; edits outside the edit IDs
are refused. Overlapping halos are conservatively exclusive even if actual
write sets do not touch. Explicit larger finite ring count is supported up to
configured max; no graph flooding to the entire mesh.

The worker receives dynamic_plan in the actual dispatcher job:
```sh
python -m studio.delta_cli proposal --config PROJECT.json < request.json
```
Request: {basis, dynamic_plan, desired:[{index,value:[x,y,z]}]}. Exact target
XYZ and old-value closure are calculated in Blender with the previous typed
writer. Output version-2 patch is submitted through unchanged worker finish
{job,thread,grant,base,patch,result,evidence}. No whole blend submitted.
Preview accepts {basis,latest,dynamic_plan,patch,output} and forms exactly
the same reconstructed candidate. Existing independent reviewer/receipt/CAS
promotes the latest integrated candidate, not worker-provided files.

Extend uses the existing worker grant with vertex_request containing
additional IDs and/or ring count. The system unions edit IDs, recomputes the
bounded halo against original basis and current model, checks reservations,
and rotates the grant. It cannot silently change mesh, key or operation type,
or bypass whole-model exclusion. Stale/invalid plans are not runnable.

## Rebase and shape-key preservation
Local dependency hash pins all halo mesh and relative key coordinates,
point/edge/face/corner attributes and UV values, weights, key metadata,
mesh user transforms and topology. A rebase verifies this exact guard on
the latest model, not just old edited values. IDs outside scope, repeated
IDs, excessive rings/halo/distance and unknown data are rejected. Relative
key chains use the existing writer: vertex position edits propagate the
same delta to Basis and all relative keys, while an existing relative key
edit propagates through its descendants. Predicted exact float32 coordinate
arrays are compared for *every* vertex/key before save and after reload.
All supported non-coordinate data are independently audited and must be
identical. Changed triangle flip/area checks are inherited. Dynamic scope
is not retopology, key creation, animation or rig editing.

When geometry_v1 is already used, its default protected fingerprint masks
the opt-in dynamic mesh's coordinate and relative-key value domain (not
topology/UV/attrs/keys metadata or other resources). Immutable model hash
and exact transaction-specific audits replace the old fixed-region value
whitelist. Each legacy typed edit still audits the exact write set.
No arbitrary candidate is accepted by this opt-in.

## Hair dependency safety
No nearest-root association is inferred or automatically accepted. Before
reservation the controller bounds every local halo point using cumulative
existing relative-key slider envelopes in world space and raw/evaluated
CURVES segment bounding boxes (legacy splines conservatively use all
control points and Bezier handles). If a segment intersects the minimum
clearance envelope, explicit surface attachment exists, or an unsupported
hair modifier/node graph prevents exclusion, the request is held with
DYNAMIC_HAIR_DEPENDENCY; require a jointly proven selector/attachment scope, or a separately authorized exclusive whole-model operation if genuinely necessary. Do not manufacture a green plan. Recompute at rebase and after writing.
This is a conservative local geometric separation certificate, not proof
that every animation or hair attachment is correct. Unknown hair relations
remain held. No automatic hair root movement is performed in this stage.

## Install, not deploy
Create local policy input (all names project-specific):
```json
{"meshes":["Existing mesh"],"max_edit":128,"max_halo":2048,
 "max_rings":3,"max_change":0.00025,"hair_clearance":0.005}
```
```sh
blender -b --disable-autoexec CURRENT_IMMUTABLE.blend --python-exit-code 1 \
 -P adapters/dynamic_prepare.py -- OLD_CONFIG.json BASIS.json POLICY.json NEW_CONFIG.json
python -m studio.delta_cli preflight --config NEW_CONFIG.json < BASIS.json
python -m studio.dispatch capabilities --config NEW_CONFIG.json
python -m studio.dynamic_migration --source OLD_CONFIG.json --target NEW_CONFIG.json
```
Dynamic-only configurations are supported; existing static scopes need not
be removed during additive migration. Stop old launcher and drain the board
before migration; preserve old records; only explicitly approved publisher
uses --publish --old-launcher-stopped --expected-plan HASH. Current live
basis must be re-read before preparing; demo config and fixture hashes must
not be installed on a changed model. Live migration not executed here.
Existing component/whole-block/material/image routes remain unchanged for
projects without this opt-in.

## Local vertex-color reservation (opt-in)

Use the same `dynamic-prepare` / dynamic worker request / proposal / extend / review path. Set `allow_color:true, local_color_locks:true` on a trusted captured mesh policy; optionally set `max_color_edit` (<=2048 and <=max_halo) for local color only. The previous position/shape-key limits are unchanged. Existing color policies keep their original whole-attribute lock until explicitly migrated. See [RESERVATION_SCOPE.md](RESERVATION_SCOPE.md).

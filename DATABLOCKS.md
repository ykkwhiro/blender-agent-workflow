# Native material and image exchange
 
## What this implements
The common Dispatcher uses the existing reservation / patch / latest-base rebase /
independent reviewer / CAS contract. This part of the native adapter supports **existing local
Material IDs** and **existing single packed FILE Image IDs**. Changes are units
of Blender native data, not a list of shader-specific property patches.

The worker edits its own immutable-basis copy. It must not submit a whole `.blend`.
The trusted extractor opens that copy read-only, verifies the supplied byte hash,
checks the declared scope and complete supported immutable audit, and writes an
actual native Blender library containing just the requested ID and its closure.
The existing JSON operation format carries the compressed library bytes (base64,
SHA256, max 32 MiB per block) plus semantic fingerprint, old value, and dependency
guard. Payload is stored privately via the existing patch store, not Git.

The merger appends solely the selected local ID from this bounded library into
the latest immutable model. Existing dependency IDs are validated, re-bound to
the canonical latest IDs, and temporary dependency copies deleted. The appended
ID's disposable weak library origin is stripped via native ID.copy. Existing all
users are remapped, and the original name restored. The merger rejects extra
imports, repeated/ambiguous dependencies, missing/shared user changes, changes
outside declared resources, and invalid hashes. It saves to a new temporary
file, reloads, checks the intended state plus immutable audit, and only then
exposes the candidate. The reviewer must judge that exact latest candidate.
No signature approval process or arbitrary worker blend promotion was added.

## Lock granularity and dependencies
- A material reserves its existing ID and all recursively referenced packed
  images / existing shader node groups (immutable dependencies). Shared images
  or shader groups conflict even across distinct resource selectors.
- An image reserves its ID and the owning mesh UV groups reached through its
  users (including via nested node groups). A material with image dependencies
  reserves those same UV groups. All UV maps of a mesh are conservatively one
  unit: image edits sharing the mesh cannot run together. This is deliberate,
  not a claim all textures use the same physical UV map. Mesh topology and UV
  values are included in dependency guards; other attributes are preserved by
  the immutable model audit, and by the existing geometry policy if configured.
- Users and dependency closure are captured by Blender's ID user graph,
  not Issue text. No new dependencies or user changes. Shader group edits
  themselves, including changes to its links or values, are unsupported in
  this adapter. The whole-blend exclusive path remains available for those.
- A batch cannot combine an overlapping material and its image. Block and
  point operations are separate patches. Existing typed geometry scopes retain
  their lock behavior. A project can use material/image scopes without a
  geometry_v1 vertex adapter, as tested by the synthetic dispatcher trial.

## Prepare a config (not a live migration)
Controlled code and local Blender 4.3.2. Input selectors are explicit existing
names and a human-readable dependency group; users and UV groups are derived:

```json
{
  "material_hair": {"type":"material","data":"Existing Hair Material","groups":["hair_material"]},
  "texture_surface": {"type":"image","data":"Existing Packed Texture","groups":["surface_texture"]}
}
```

```sh
blender -b --disable-autoexec CURRENT_IMMUTABLE.blend --python-exit-code 1 \
  -P adapters/block_prepare.py -- OLD_CONFIG.json CURRENT_BASIS.json SELECTORS.json NEW_CONFIG.json
python -m studio.delta_cli preflight --config NEW_CONFIG.json < CURRENT_BASIS.json
python -m studio.dispatch capabilities --config NEW_CONFIG.json < /dev/null
```

New resources are named `scope:block`. For an existing guarded geometry
project the protected fingerprint is recalculated, masking only new declared
native blocks while preserving geometry and UV policies. A new configuration
has a new identity. Drain all worker/reviewer/research jobs, stop old launcher,
and obtain the plan from `python -m studio.block_migration --source OLD_CONFIG
--target NEW_CONFIG`; only separately approved publisher uses --publish
--old-launcher-stopped --expected-plan HASH after verifying same live basis.
The migration implementation is supplied but live publication is **not** tested
in public fixtures; derive configuration from the actual current immutable basis after every production update.

## Worker and reviewer entry points
For reserved scope, extract an existing worker copy with the exact basis
pointer, scope array, absolute worker_file path and verified worker_sha256:

```sh
python -m studio.delta_cli extract --config PROJECT.json < EXTRACT_REQUEST.json
python -m studio.delta_cli preview --config PROJECT.json < PREVIEW_REQUEST.json
```

The extractor returns `patch`; use that field in preview/worker finish. Preview
request is {basis, latest, scope, patch, output} with new absolute output path.
Review of the latest integrated candidate uses existing dispatch `worker finish`
and `review claim/start/finish` contract. Research declares operation_types
[material] or [image] and the configured scope. Direct `proposal` is forbidden
for native blocks (actual authored native content is required). Existing
`studio.delta_cli render` can verify and render an integrated candidate; a
project-specific reference shooting kit must update its packed-image
fingerprints for the approved typed image change, without changing camera or
lighting. Do not use test edits for artwork quality approval.

## Audit coverage and limits
- Verified on Blender 4.3.2; only existing local supported IDs. No linked/
  overridden data, external/unpacked image assets, tiled/sequence/video/
  generated images, animated shaders, script nodes, unsupported dependency
  classes, new material/image IDs, new users, topology change, UV writes,
  automatic texture/UV remap, rig/weight changes, modifier changes, or mixed
  block/point edits. Model signature recognizes an explicit set of local ID
  classes and fails closed for unknown classes. Unsupported projects should
  use whole_blend. Existing geometry-node groups are audited but not editable.
- Audit uses native ID user graph, generic RNA node/material properties,
  socket values/links, packed image bytes and settings, all mesh geometry,
  custom attributes, relative keys, hair buffers, legacy curves, object
  references/transforms/modifiers, cameras/lights/world and core scene settings.
  It is not a universal complete semantic serializer for arbitrary Blender
  data, add-ons, UI layout or every possible scene setting. Unsupported raw
  data are never imported, even if a source change escapes the diagnostic
  audit; only selected verified native IDs are exchanged.
- Nested shader dependency groups are supported only where their immutable
  imported fingerprints match; ambiguous names or unsupported dependencies
  stop safely. No arbitrary group or node creation outside the material's
  embedded tree. Shader nodes can be added within a material if they do not
  introduce new undeclared dependencies or unsupported nodes.
- The private JSON includes native payload; keep it in local private storage
  or approved private library only. No model or texture bytes in Git code
  branch. Size cap remains 32 MiB compressed native payload per block; larger
  changes use exclusive whole-blend.
- Future adapters should define the same resource selector, user/closure
  guard, atomic payload, typed extraction, controlled replace, immutable
  audit, lock conflict and post-save proof. No requirement to represent hair,
  modifiers, rig, or UV as vertices.

## Existing legacy Curve point transactions

The `legacy_curve_point` type may be added with the drained same-ref
additive migration. It is not the native hair Curves (`hair_curves`) adapter.
A selector describes an existing, unique local legacy Curve and its single
independent Object; flat indices are ordered by spline then control point.

```json
{
  "type": "legacy_curve_point",
  "data": "Fiber A",
  "users": ["Fiber A Object"],
  "groups": ["fiber-a"],
  "indices": [1, 2, 3],
  "max_change": 0.001,
  "max_radius_change": 0.15
}
```

A typed value is `[x, y, z, radius]` in Blender data coordinates;
`max_change` bounds Euclidean position change and `max_radius_change`
bounds the independent radius multiplier change. Reserve the entire Curve
data and its Object transform; different Curve data may work in parallel
with distinct groups, even when their fixed materials are shared. Shared
material content and transitive dependencies are read guards: a curve patch
rebased over changed material content is refused and must be refreshed.
Actual material edits must use the native material transaction instead.

This initial adapter deliberately supports only non-cyclic 3D POLY/NURBS
with independent object/data ownership, no modifiers/rig/shape keys,
bevel/taper objects, or material overrides. First control points and splines
with ambiguous duplicate first-point coordinates are protected; other
spline points may be selected. Topology, order, weight, tilt, material
assignment, transforms and other settings are immutable. Automatic texture
space bounds are derived from geometry; manual texture space stays protected.
Use whole-model exclusive editing for unsupported configurations or root
changes. Only existing coordinates/radii are reconstructed from a worker
file, and the saved/reopened candidate is audited. A stale curve patch over
changed mesh coordinates, transforms, modifiers/drivers, or evaluated mesh
surface is conservatively refused. Actual Blender-stored float values are
checked against displacement/radius limits both immediately after write and
after reload; rounded no-ops are refused. Legacy transactions additionally
audit all existing Object RNA (including display color, ID properties and
transform channels) outside the writable Curve values. Geometry,
appearance and collision acceptance still require the normal model quality
review. Mixed legacy/nonlegacy patches in a single transaction are not
supported; keep independent edits separate or use whole-model editing.

Run `python tests/legacy_curve_points_test.py` with Blender 4.3.2.

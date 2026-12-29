# Limited typed edits on existing rigged models (Blender 4.3)
 
This is a protected, read-only rig adapter, not an animation editor. Only
finite-halo dynamic mesh_vertex and native material edits are supported.
Action, Armature, pose/constraints, skinning, weights, animation, rig-modifier,
shape-key-specific edits, arbitrary object/hair/image edits and unknown rig
features must use the existing whole-model reservation/review path. A whole
edit is not a typed-patch substitute; it requires a new reviewed basis and new
plans. The adapter rejects Blender versions other than 4.3, including layered
Actions, complex NLA, constraints/IK, unsupported driver expressions or target
kinds, unsupported modifiers, and geometry node types outside the narrow tested
list. Files remain loaded with auto-execution disabled.
 
The canonical immutable audit includes bones/rest matrices and parenting,
deformation and collection metadata, pose channels and object transforms,
parent metadata (object/bone only; vertex parenting and instancing refused),
whole-model vertex-group assignments/weights and shape-key structure/metadata, exact Action FCurves, individual keys/handles,
group settings, NLA strips and action bindings, local arithmetic driver
expressions/targets/variables and supported generator modifiers, mesh modifiers,
existing geometry node trees and scene frame. Each typed transaction compares
the immutable audit after save/reload; dynamic coordinates are compared to the
exact predicted arrays (including relative keys), not just a hash of a render.
 
Dynamic plans and native material guards also incorporate the protected rig
signature, so an existing plan cannot silently rebase over a changed rig.
Re-prepare existing uncommitted plans when enabling this adapter. Do not carry
a stale grant or prior opaque patch across this deployment.
 
The only external-path exception is Blender's local weak append provenance,
on an Armature or GeometryNodeTree, with no linked library and an exact
multiset match between Blender's external-path enumeration and those weak
references. Their identity/path is protected; additional external paths,
unsupported weak-reference ID kinds and linked libraries remain rejected.
Unrigged files retain the previous stricter behavior. Provenance is not an
asset fetch: no append source is opened or downloaded.
 
The adapter's immutability guarantee is limited to this explicit subset.
Additional rig classes, arbitrary scripting, simulations, complex constraints,
new Blender versions, full animation coverage and visual defect/noninterference
under all possible poses are not certified. Independent pose/render review
remains required before promotion. A successful edit does not certify costume
collision, anatomical quality, or exact real-world motion. No worker file is
imported wholesale for typed edits.
 
Neutral regression:
 
    blender -b -t 2 --disable-autoexec --python-exit-code 2 -P tests/rig_protection_fixture.py
 
This constructs a synthetic legacy skinned mesh with actions, NLA and a
deterministic driver. It exercises protected-change detection, unknown driver
refusal, and order-independent actual Blender save/reload of disjoint dynamic
vertex edits. Both the dynamic apply and native material extract entrypoints
reject instance creation, vertex parenting, altered parent vertex indices and
a skin weight change outside the edited halo. Run existing native and dynamic regressions as well.

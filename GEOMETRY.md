# Geometry guards

The shared typed adapter supports existing fixed-topology positions and
relative shape key closures. A project's fixed-region configuration and
new per-ticket dynamic reservation have separate opt-in policies.

- Fixed selectors require verified mesh/attribute/curve identity and explicit
  dependencies. A region's directly adjacent vertex halo must not conflict
  with another independent region. Local protected channels, relative offsets,
  topology, UV, attributes and user references are audited. The exact intended
  geometry is compared again after saving and reopening.
- Dynamic requests do not require pre-listed vertex IDs: see
  [DYNAMIC_VERTICES.md](DYNAMIC_VERTICES.md). A finite adjacency halo locks all
  key closures; dependent coordinates/attributes/weights are rechecked on
  latest basis. Uncertain hair contact or unsafe attachment stays held or
  uses explicit exclusive whole-model scope. Dynamic color distinguishes
  POINT and CORNER identity and protects alpha and coordinate attributes.
- The offline mesh-text adapter is not the actual worker submission format.
  It supports explicit fixed-topology position-delta education/diagnostics.
  Production uses the dispatcher typed patch contract.

Configure fixed regions via `adapters/geometry_guard.py` against a verified
immutable model (old config, origin pointer, explicit resource selectors,
new config). Verify preflight. Any migration requires draining old jobs and
a trusted local model. No retopology, new shape keys, weights, rig edits,
joint deformation or arbitrary modifier change is approved by these guards.

For additive XYZ + packed-image changes on the supported pose-kit contract,
`adapters/pose_bridge.py` accepts exact combined candidate, verified original,
and authorized same-origin patch files. It updates pose and image guards while
preserving ordered shape keys, camera and lighting; it rejects unintended
changes. Pure additive pose offsets are an approximation. Independent key
changes require fresh evaluated pose captures. A project still needs its
own renderer and comparison criteria. See [GENERIC_INSTALL.md](GENERIC_INSTALL.md).

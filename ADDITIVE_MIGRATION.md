# Additive same-ref migration

Use this path to add validated native/material/color/object selectors, a new
dynamic mesh policy (or additional unchanged-topology mesh selectors), and
larger worker/role capacity to an existing version-3 board without flushing
safe waiting work. Existing old migration CLIs are unchanged.

A whole-blend installation can move to the same-ref typed_exclusive_v1
strategy: supply the validated material selectors and/or dynamic policy, keep
the same repository, state ref, seed pointer, storage paths, quality policy,
record identity and ticket prefix. Original whole-model logical scopes are
replaced by typed selectors; historical records remain untouched. Old untyped
ready work is routed through discovery/research again, not silently promoted
to an editable typed job. Whole-model fallback remains available.

For an existing component installation, preserve all existing resources,
selectors, dependency declarations, scopes and safety limits exactly. Add
new scopes containing only new resources. The initial added static types are
native library types, object_transform and FLOAT_COLOR. New static vertex
regions, unsupported object/mesh types and full rig edits use the existing
dedicated adapter/whole-model procedures. Existing geometry guard origin,
regions and topology are preserved; if the protected fingerprint changes,
recompute it against the unchanged basis using the existing trusted preparation
tools. Blender verifies both old and new snapshots before publication.
Dynamic/rig capability must match the actual installed adapter: on a protected
legacy rig only native materials and dynamic mesh_vertex are supported;
unknown rig data, static color and dynamic color on rigs fail preflight.

Capacity may increase in the same operation; keep all old worker IDs in the
same prefix order. A genuine identity change is required to fence the old
launcher (pure changes to capacity fields omitted by identity are refused).
Review capacity remains exactly one. Do not rename/reassign an existing scope
or weaken a limit.

## Plan then publish

    python -m studio.additive_migration --source old.json --target new.json

Stop old launchers and ensure all active assignments, worker grants, review
and quality work have drained. Reconcile Issue POST and comment receipts before
publishing. The plan includes the exact old ref, config hashes, basis, complete source board and Issue snapshot hashes, receipt
and inspection hashes, added selectors, real Blender preflight, and a pinned
plan hash. Only then publish the exact plan:

    python -m studio.additive_migration --source old.json --target new.json \
      --publish --old-launcher-stopped --expected-plan PLAN_SHA

No new branch, state reset, Issue POST or comment POST is used; one non-force
CAS changes the board's config identity, sequence and transition (and, where
needed, the verified geometry guard). Readback checks the full board,
unchanged Issue snapshots, all heads and inspection identities. An uncertain
ref publication must be inspected before retry, never blindly republished.

## Safe waiting outbox

Waiting inspections can remain waiting with identical event key, basis and
perspective. An inspection publishing several findings may be retained only
when no finding has a persisted posting state, every created finding has its
exact owner marker and confirmed registered head/comment, and every waiting
marker is absent from the current repository. A posting state is always
reconciled by the normal intake path first even if an Issue appears to exist.
All event states are validated: waiting/held must have an empty findings list,
completed findings must be compact created receipts with verified marker/head,
and a posting intent anywhere blocks migration. Every current record with a
quality_pending field blocks migration, even a held or terminal record (no
durable capture-stop proof is inferred). No missing discovery receipt, duplicate ID/marker, lost comment, active
inspection, active worker/review, unknown board field or quality work can be
migrated. No queue reset or artificial completion occurs. The next dispatcher
continues the same outbox; it does not recreate already registered Issues.

This migration is intentionally conservative with future state schemas:
unknown fields or new pending roles/quality states are rejected until a
specific compatible drain check is implemented. A successful plan validates
the declared adapter/IDs, not visual quality or the feasibility of every
possible local dynamic edit. Normal protection checks and independent review
remain required.

For workflow boards, publication also preserves prior canonical screening
through [same-ref confirmation](CANONICAL_RESEARCH_RETRY.md#reuse-after-a-same-ref-configuration-change).
The authorized writer checks local storage before CAS. Keep the owner-only
evidence directory on the trusted dispatcher host. A plan or a ref update
alone cannot authorize reusing historical screening across identities.

Regression:

    python tests/additive_migration_test.py

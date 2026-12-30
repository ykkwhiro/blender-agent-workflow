"""Release v4 static vertex reservations after a verified, immutable dry run."""
from pathlib import Path
from tempfile import TemporaryDirectory

from .api import data, need, sha, digest


def supported(q, row):
    p = q.project
    return (q.board["version"] == 4 and p.model["strategy"] == "typed_blender_v1"
            and not row.get("dynamic") and not p.model.get("dynamic_v1")
            and not p.model.get("geometry_v1") and bool(row.get("scope"))
            and all(p.model["resources"][k]["type"] == "mesh_vertex"
                    for s in p.scopes_list(row["scope"]) for k in p.scopes[s]))


def binding(q, r):
    return dict(project=q.project.identity, worker_job=r["worker_job"], scope=r["scope"],
                worker_basis=r["worker_basis"], patch_sha256=r["patch_sha256"],
                issue=r["issue"], source=r["source"])


def prove(q, r):
    if not supported(q, r):
        return False
    patch = q.store.load_patch(r["patch_sha256"])
    q.model.verify_source(q.store.api, r["worker_basis"])
    q.model.verify_source(q.store.api, q.basis)
    with TemporaryDirectory(dir=q.model.root) as folder:
        out = Path(folder) / "probe.blend"
        try:
            proof = q.store.delta().apply(r["worker_basis"], q.basis, r["scope"], patch, out)
        except ValueError as exc:
            if not str(exc).startswith("REBASE_CONFLICT"):
                raise
            # Keep the reservation. The existing integration conflict handler
            # will decide how to hold this immutable work.
            return False
        need(proof["sha256"] == digest(out) and proof["changed"], "REPLAY_PROBE")
    r["release_proof"] = dict(binding=binding(q, r), verified_basis=q.basis,
                              receipt_sha256=sha(data(proof)))
    return True


def released(q, row):
    if "release_proof" not in row:
        return False
    proof = row["release_proof"]
    need(supported(q, row) and row["released"] is True and row["resources"] == []
         and (row["state"] == "review_wait" or row["role"] == "review")
         and proof["binding"] == binding(q, row)
         and len(proof["receipt_sha256"]) == 64, "INVALID_RELEASE_PROOF")
    q.model.validate(proof["verified_basis"])
    return True

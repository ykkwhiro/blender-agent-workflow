"""Trusted controller-only: derive an exact guard-compatible private pose kit.
No source .blend or old kit writes. Candidate has already passed dispatcher
reservation/scope/CAS staging; this is a capture validity check, not adoption.
"""

import sys
import json
import shutil
from pathlib import Path
import bpy
import numpy as np

A = Path(__file__).resolve().parent
sys.path.insert(0, str(A.parents[1]))
from studio.api import data, digest, need, sha, jsonfile
from adapters import blender_blocks as blocks
from adapters.mesh_text_runner import array
from adapters import blender_delta_runner as typed


def h(v):
    return sha(v.tobytes())


def read(file, pointer, profile):
    need(digest(file) == pointer["model_sha256"], "KIT_MODEL_HASH")
    bpy.ops.wm.open_mainfile(filepath=str(file), load_ui=False, use_scripts=False)
    m = bpy.data.meshes[profile["mesh"]]
    arr = {
        "vertices": array(m.vertices),
        **{k.name: array(k.data) for k in typed.shape_chain(m)},
    }
    tri = np.array([p.vertices[:] for p in m.polygons], "i")
    images = {i.name: sha(i.packed_file.data) for i in bpy.data.images if i.packed_file}
    # Existing kit rebuilds this material and the named attachment modifiers.
    # A change in those channels would be hidden by the shooting algorithm.
    wet = bpy.data.materials.get(profile["margin"])
    masked = {"wet": blocks.semantic(wet) if wet else None, "modifiers": {}}
    for on, mn in profile["attachments"]:
        ob = bpy.data.objects.get(on)
        need(ob and mn in ob.modifiers, "KIT_MASKED_MODIFIER_REQUIRED")
        mod = ob.modifiers[mn]
        masked["modifiers"][on] = blocks.rna(mod)
    need(digest(file) == pointer["model_sha256"], "KIT_MODEL_CHANGED")
    return arr, tri, images, masked


def main(x):
    base, candidate = x["basis"], x["candidate"]
    old = Path(x["basis_kit"])
    dest = Path(x["output"])
    need(not dest.exists() and jsonfile(old / "basis.json") == base, "KIT_BASIS")
    rig = jsonfile(old / "rig.json")
    profile = jsonfile(old / "profile.json")
    a, ta, ia, ma = read(x["basis_file"], base, profile)
    b, tb, ib, mb = read(x["candidate_file"], candidate, profile)
    need(ma == mb, "KIT_MASKED_CHANGE_REQUIRES_NEW_CAPTURE_METHOD")
    need(
        a.keys() == b.keys()
        and np.array_equal(ta, tb)
        and h(ta) == rig["guards"]["triangles"],
        "KIT_RETOPOLOGY_OR_KEYS",
    )
    need(ia == rig["guards"]["keys"] and ia.keys() == ib.keys(), "KIT_PACKED_IMAGES")
    delta = b["vertices"].astype("d") - a["vertices"].astype("d")
    for name, old_array in a.items():
        check = rig["guards"] if name == "vertices" else rig["shape_keys"]
        need(h(old_array) == check[name], "KIT_OLD_COORDS")
        need(
            np.array_equal((old_array.astype("d") + delta).astype("f"), b[name]),
            "KIT_INDEPENDENT_SHAPE_KEY_REQUIRES_FRESH_EVALUATED_POSES",
        )
        check[name] = h(b[name])
    rig["guards"]["keys"] = ib
    dest.mkdir(mode=0o700)
    for name in ("profile.json", "groups.npz"):
        shutil.copyfile(old / name, dest / name)
    for view in x["views"]:
        ref = "ref-" + view + ".png"
        shutil.copyfile(old / ref, dest / ref)
        pts = np.load(old / (view + "-posed.npy"), allow_pickle=False)
        moved = (pts.astype("d") + delta).astype("f")
        for lamp in ("posed", "rake"):
            need(rig[view][lamp]["xyz"] == h(pts), "KIT_OLD_POSE")
            rig[view][lamp]["xyz"] = h(moved)
        np.save(dest / (view + "-posed.npy"), moved, allow_pickle=False)
    (dest / "rig.json").write_text(json.dumps(rig, ensure_ascii=False))
    (dest / "basis.json").write_bytes(data(candidate))
    (dest / "derive-receipt.json").write_bytes(
        data(
            {
                "base": base,
                "candidate": candidate,
                "nonzero_vertices": int(np.count_nonzero(np.any(delta != 0, axis=1))),
                "changed_images": sorted(k for k in ia if ia[k] != ib[k]),
                "topology": h(ta),
                "rig_sha256": digest(dest / "rig.json"),
                "masked_checks": sha(data(ma)),
                "notes": "Exact shared additive XYZ transfer; independent shape keys or masked edits need new capture definition.",
            }
        )
    )
    print("KIT_DERIVED", candidate["commit"], flush=True)


main(jsonfile(sys.argv[sys.argv.index("--") + 1]))

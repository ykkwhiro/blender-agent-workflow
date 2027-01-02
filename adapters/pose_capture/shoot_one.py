"""Actual one-condition existing kit render for the generic quality contract."""

import sys
from pathlib import Path
import bpy

A = Path(__file__).resolve().parent
sys.path.insert(0, str(A.parents[1]))
from studio.api import data, sha, digest, need, jsonfile
from adapters.render_conditions import capture_guard
from adapters.blender_blocks import rna, tree, graph, closure, semantic, ident

x = jsonfile(sys.argv[sys.argv.index("--") + 1])
kit = Path(x["kit"])
from adapters.pose_capture.scene import setup

src = Path(x["request"]["model_file"])
p = x["request"]["model"]
c = x["request"]["condition"]
view = c["adapter_input"]["view"]
lamp = c["adapter_input"]["lamp"]
need(
    digest(src) == p["model_sha256"] and jsonfile(kit / "basis.json") == p,
    "KIT_POINTER",
)
need(lamp in ("posed", "rake"), "KIT_VIEW")
need(digest(kit / ("ref-" + view + ".png")) == c["reference_sha256"], "KIT_REFERENCE")
s, h, rig, res, post = setup(src, view, lamp, kit)
s.cycles.samples = c["samples"]
s.render.resolution_percentage = c["percentage"]
s.render.filepath = x["request"]["output"]
s.render.image_settings.file_format = "PNG"
s.render.use_file_extension = True
# Capture actual comparison environment, not expected/claimed values.
guard = capture_guard(s)
cam = s.camera
_, deps = graph()


def dep(o):
    return sorted([ident(i), semantic(i)] for i in closure(o, deps))


camera = sha(
    data([cam.name, [list(r) for r in cam.matrix_world], rna(cam.data, skip=("name",))])
)
lights = sha(
    data(
        [
            [
                o.name,
                [list(r) for r in o.matrix_world],
                rna(o.data, skip=("name",)),
                o.hide_render,
                dep(o.data),
            ]
            for o in sorted(s.objects, key=lambda a: a.name)
            if o.type == "LIGHT"
        ]
    )
)
world = (
    sha(
        data(
            [
                rna(s.world, skip=("name", "node_tree")),
                tree(s.world.node_tree) if s.world.use_nodes else None,
                dep(s.world),
            ]
        )
    )
    if s.world
    else None
)
bpy.ops.render.render(write_still=True, scene=s.name)
need(
    capture_guard(s) == guard
    and digest(src) == p["model_sha256"]
    and Path(s.render.filepath).is_file(),
    "KIT_RENDER_CHANGED",
)
meta = {
    "camera_guard": camera,
    "light_guard": lights,
    "render_guard": guard,
    "world_guard": world,
    "view": view,
    "lamp": lamp,
    "resolution": [
        s.render.resolution_x,
        s.render.resolution_y,
        s.render.resolution_percentage,
    ],
    "samples": s.cycles.samples,
}
Path(x["capture"]).write_bytes(data(meta))

"""Resolve the exposed ocular surface against the skin, in local millimetres."""

import numpy as np
from mathutils.bvhtree import BVHTree


def trees(v, b, profile):
    t = b["triangles"]
    vv = (v * 1000).tolist()
    return [
        BVHTree.FromPolygons(
            vv, t[b["groups"][i][t].mean(1) > 0.5].tolist(), all_triangles=True
        )
        for i in profile["groups"]
    ]


def edge(trees, origin, ray, ys):
    skin, outer, _inner = trees

    def cast(mesh, y):
        return mesh.ray_cast(origin(y), ray(y))

    def hit(y):

        globe = cast(outer, y)
        if globe[0] is None:
            return False
        lid = cast(skin, y)
        return lid[0] is None or globe[3] < lid[3]

    visible = [y for y in ys if hit(y)]
    if len(visible) < 2:
        return []
    step = ys[1] - ys[0]
    pair = []
    for y, inc in [(visible[0], -step), (visible[-1], step)]:
        lo = y
        hi = y + inc
        for _ in range(9):
            mid = (lo + hi) / 2
            if hit(mid):
                lo = mid
            else:
                hi = mid
        a = cast(outer, lo)
        b = cast(skin, hi)
        if b[0] is None:
            return []
        pair.append((lo, a[0], b[0], skin.find_nearest(a[0])[3], a[2]))
    return pair


def trace(v, b, profile):
    t = trees(v, b, profile)
    for side in [1, -1]:
        lines = [[], []]
        for x in np.arange(*profile["trace_x"]) * side:
            data = edge(
                t,
                lambda y, x=x: (x, y, profile["trace_z"]),
                lambda y: (0, 0, -1),
                np.arange(*profile["trace_y"]),
            )
            for j, item in enumerate(data):
                lines[j].append(item)
        yield lines


def film(scene, v, b, profile):
    """Removable cosmetic curves seated just forward of the inner margin."""
    import bpy

    mat = bpy.data.materials.get(profile["margin"]) or bpy.data.materials.new(
        profile["margin"]
    )
    mat.use_nodes = True
    bs = mat.node_tree.nodes["Principled BSDF"]
    bs.inputs["Roughness"].default_value = 0.19
    bs.inputs["IOR"].default_value = 1.336
    bs.inputs["Base Color"].default_value = (0.42, 0.202, 0.18, 1)
    bs.inputs["Coat Weight"].default_value = 0.35
    bs.inputs["Coat Roughness"].default_value = 0.09
    for ob in list(scene.objects):
        if ob.name.startswith(profile["margin"]):
            bpy.data.objects.remove(ob, do_unlink=True)
    curve = bpy.data.curves.new(profile["margin"], "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = 0.00014
    curve.bevel_resolution = 3
    curve.materials.append(mat)
    ob = bpy.data.objects.new(curve.name, curve)
    scene.collection.objects.link(ob)
    for lines in trace(v, b, profile):
        for j, line in enumerate(lines):
            spline = curve.splines.new("POLY")
            spline.points.add(len(line) - 1)
            xyz = np.array([list(r[2]) for r in line])
            xyz[:, 2] += 0.082
            xyz[:, 1] += -0.038 if j else 0.07
            for _ in range(3):
                xyz[1:-1] = 0.25 * xyz[:-2] + 0.5 * xyz[1:-1] + 0.25 * xyz[2:]
            for i, q in enumerate(spline.points):
                q.co = (*(0.001 * xyz[i]), 1)
                q.radius = (0.25 if j else 0.74 + 0.25 * np.sin(i * 0.11)) * (
                    0.22 + 0.78 * max(0.0, np.sin(np.pi * i / (len(line) - 1))) ** 0.45
                )
    return ob

"""Read the verified working basis or a verified typed preview. No .blend writes."""

import json
import hashlib
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.geometry import barycentric_transform
from mathutils.bvhtree import BVHTree
from .margin import film
from studio.api import need


def lighting(s, cfg):
    key, fill = (s.objects[cfg["key"]], s.objects[cfg["fill"]])
    key.location = cfg["key_xyz"]
    key.rotation_euler = (
        (Vector(cfg["target"]) - key.location).to_track_quat("-Z", "Y").to_euler()
    )
    key.data.size = cfg["size"]
    key.data.energy = cfg["energy"]
    fill.location = cfg["fill_xyz"]
    fill.rotation_euler = (
        (Vector(cfg["target"]) - fill.location).to_track_quat("-Z", "Y").to_euler()
    )
    fill.data.energy = cfg["fill_energy"]


def digest(a):
    return hashlib.sha256(a.tobytes()).hexdigest()


def resource_hashes(mesh, profile):
    result = {}
    for c in bpy.data.hair_curves:
        if c.name in profile["curves"] or c.name.startswith(tuple(profile["prefixes"])):
            pts = np.empty((len(c.points), 3), "f")
            c.attributes["position"].data.foreach_get("vector", pts.ravel())
            result[c.name] = digest(pts)
    tint = np.empty((len(mesh.vertices), 4), "f")
    mesh.attributes[profile["tint"]].data.foreach_get("color", tint.ravel())
    result[profile["tint"]] = digest(tint)
    need(
        len(result) == profile["resource_count"],
        "KIT_RESOURCE_COUNT",
    )
    return result


def setup(source, tag, state, K):
    profile = json.loads((K / "profile.json").read_text())
    config = json.loads((K / "rig.json").read_text())
    guard = config["guards"]
    d = config[tag]["camera"]
    bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    s = bpy.context.scene
    h = next(
        (o for o in s.objects if o.type == "MESH" and o.data.name == profile["mesh"])
    )
    m = h.data
    v = np.array([p.co[:] for p in m.vertices], "f")
    tri = np.array([p.vertices[:] for p in m.polygons], "i")
    need(
        digest(v) == guard["vertices"] and digest(tri) == guard["triangles"],
        "KIT_SOURCE_GEOMETRY",
    )
    need(
        {
            i.name: hashlib.sha256(i.packed_file.data).hexdigest()
            for i in bpy.data.images
            if i.packed_file
        }
        == guard["keys"],
        "KIT_PACKED_IMAGES",
    )
    res = resource_hashes(m, profile)
    if m.shape_keys:
        need(
            [k.name for k in m.shape_keys.key_blocks] == list(config["shape_keys"]),
            "KIT_SHAPE_ORDER",
        )
        for k in m.shape_keys.key_blocks:
            q = np.empty_like(v)
            k.data.foreach_get("co", q.ravel())
            need(
                digest(q) == config["shape_keys"][k.name],
                "KIT_SHAPE_COORDINATES",
            )
        h.shape_key_clear()
        for label, mod in profile["attachments"]:
            ob = s.objects[label]
            ob.modifiers.remove(ob.modifiers[mod])
    else:
        raise ValueError("Expected a source with shape keys")
    need(
        res == resource_hashes(m, profile),
        "KIT_RESOURCE_CHANGED",
    )
    with np.load(K / "groups.npz", allow_pickle=False) as g:
        b = {"triangles": tri, "groups": {i: g[str(i)] for i in profile["groups"]}}
    faces = tri[b["groups"][profile["groups"][0]][tri].mean(1) > 0.5]
    tree = BVHTree.FromPolygons(v.tolist(), faces.tolist(), all_triangles=True)
    pts = np.load(K / f"{tag}-posed.npy", allow_pickle=False)
    h.data.vertices.foreach_set("co", pts.ravel())
    h.data.update()
    for ob in s.objects:
        if ob.type != "CURVES" or not ob.name.startswith(tuple(profile["follow"])):
            continue
        cr = ob.data
        p = np.empty((len(cr.points), 3), "f")
        cr.attributes["position"].data.foreach_get("vector", p.ravel())
        offsets = np.empty(len(cr.curves) + 1, "i")
        cr.curve_offset_data.foreach_get("value", offsets)
        for k in range(len(offsets) - 1):
            start, end = offsets[k : k + 2]
            root = p[start]
            hit, no, ind, dist = tree.find_nearest(root)
            poly = faces[ind]
            delta = (
                barycentric_transform(
                    hit, *map(Vector, v[poly]), *map(Vector, pts[poly])
                )
                - hit
            )
            p[start:end] += np.asarray(delta)
        cr.attributes["position"].data.foreach_set("vector", p.ravel())
        cr.update_tag()
    cam = s.camera
    cam.matrix_world = Matrix(d["M"])
    cam.data.lens = 36 * d["f"] / d["wh"][0]
    cam.data.type = "PERSP"
    cam.data.sensor_fit = "HORIZONTAL"
    cam.data.sensor_width = 36
    if state == "rake":
        lighting(s, profile["side_light"])
    # Reproduce the calibrated rig before shoot_one applies the requested samples.
    s.cycles.samples = 16
    s.render.resolution_percentage = 100
    s.render.resolution_x = profile["width"]
    s.render.resolution_y = round(profile["width"] * d["wh"][1] / d["wh"][0])
    s.render.use_border = s.render.use_crop_to_border = False
    film(s, pts, b, profile)
    bpy.context.view_layer.update()

    rig = {
        "xyz": hashlib.sha256(
            np.array([p.co[:] for p in h.data.vertices], "f").tobytes()
        ).hexdigest(),
        "camera": [list(a) for a in cam.matrix_world],
        "lens": cam.data.lens,
        "exposure": s.view_settings.exposure,
        "view": s.view_settings.look,
        "lights": {
            o.name: [
                list(o.location),
                list(o.rotation_euler),
                o.data.energy,
                o.data.size,
                list(o.data.color),
            ]
            for o in s.objects
            if o.type == "LIGHT"
        },
        "bg": list(s.world.node_tree.nodes["Background"].inputs[0].default_value),
        "size": [s.render.resolution_x, s.render.resolution_y],
        "samples": s.cycles.samples,
    }
    need(
        rig["xyz"] == digest(pts),
        "KIT_POSE_ARRAY",
    )
    ev = h.evaluated_get(bpy.context.evaluated_depsgraph_get())
    actual = np.empty_like(pts)
    ev.data.vertices.foreach_get("co", actual.ravel())
    need(np.array_equal(actual, pts), "KIT_EVALUATED_VERTICES")
    need(rig == config[tag][state], "KIT_CAMERA_OR_LIGHTING")
    post = resource_hashes(m, profile)
    need(
        all((post[k] == res[k] for k in res if k not in profile["moving"])),
        "KIT_UNEXPECTED_CURVE_CHANGE",
    )
    return (s, h, rig, res, post)

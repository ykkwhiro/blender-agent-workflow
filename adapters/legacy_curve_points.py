"""Geometry-only edits to existing, uniquely owned legacy POLY/NURBS curves.

The reservation is the Curve data ID, never its shared materials. Material
IDs/content are pinned read dependencies. A native ID, topology, root, weight,
spline settings, slots, transforms, or unsupported construction is not editable.
"""
import math
from .delta_ranges import indices
from . import blender_blocks as blocks
from studio.api import need

TYPE = "legacy_curve_point"


def validate_spec(s):
    need(type(s["max_radius_change"]) in (int, float) and
         math.isfinite(s["max_radius_change"]) and 0 < s["max_radius_change"] <= 10,
         "LEGACY_CURVE_RADIUS_LIMIT")
    need(type(s["users"]) is list and len(s["users"]) == 1, "LEGACY_CURVE_UNIQUE_USER")
    need(s.get("anchor_mode","first_point") in ("first_point","first_two"),"LEGACY_ANCHOR_MODE")
    if "read_resources" in s:
        v=s["read_resources"]
        need(type(v) is list and v==sorted(set(v)) and len(v)<=256 and all(type(x) is str and x.startswith(("block:material:","block:image:","block:node_group:","data:object_transform:")) for x in v),"LEGACY_READ_RESOURCES")
    if "read_meshes" in s:
        v=s["read_meshes"]
        need("read_resources" in s and type(v) is list and v==sorted(set(v)) and len(v)<=256 and all(type(x) is str and x for x in v),"LEGACY_READ_MESHES")


def validate_value(spec, old, new):
    need(len(old) == 4 and len(new) == 4, "LEGACY_CURVE_DIMENSION")
    need(math.dist(old[:3], new[:3]) <= spec["max_change"], "LEGACY_CURVE_POSITION_LIMIT")
    need(0 <= new[3] <= 100 and abs(new[3]-old[3]) <= spec["max_radius_change"],
         "LEGACY_CURVE_RADIUS_LIMIT")


def get_curve(spec):
    import bpy
    name = spec["data"]
    c = bpy.data.curves.get(name)
    need(c is not None and c.bl_rna.identifier == "Curve" and
         c.library is None and not c.override_library and not c.animation_data and
         not c.shape_keys and c.dimensions == "3D" and c.bevel_mode == "ROUND" and
         c.bevel_object is None and c.taper_object is None,
         "LEGACY_CURVE_UNSUPPORTED")
    users = [o for o in bpy.data.objects if o.data == c]
    need(len(users) == 1 and [o.name for o in users] == spec["users"] and
         c.users == 1 and not c.use_fake_user, "LEGACY_CURVE_SHARED_DATA")
    o = users[0]
    need(o.type == "CURVE" and o.library is None and not o.override_library and
         not o.parent and not o.children and not o.constraints and not o.modifiers and
         not o.animation_data and o.instance_type == "NONE", "LEGACY_CURVE_OBJECT_UNSUPPORTED")
    need(all(slot.link == "DATA" for slot in o.material_slots), "LEGACY_CURVE_OBJECT_MATERIAL_OVERRIDE")
    um, _ = blocks.graph()
    need(set(um.get(c, ())) == {o} and
         all(x.bl_rna.identifier in ("Collection", "Scene") for x in um.get(o, ())),
         "LEGACY_CURVE_EXTERNAL_USER")
    rows = []
    roots = []
    anchor_count=2 if spec.get("anchor_mode")=="first_two" else 1
    for j, spline in enumerate(c.splines):
        need(spline.type in ("POLY", "NURBS") and not spline.use_cyclic_u and
             not spline.use_bezier_u and not len(spline.bezier_points) and
             len(spline.points) >= 2 and
             (spline.type != "NURBS" or 2 <= spline.order_u <= len(spline.points)),
             "LEGACY_CURVE_SPLINE_UNSUPPORTED")
        root = tuple(tuple(p.co[:3]) for p in spline.points[:anchor_count])
        roots.append(root)
        for i, point in enumerate(spline.points):
            need(all(math.isfinite(x) for x in point.co) and point.co[3] > 0 and
                 math.isfinite(point.radius) and 0 <= point.radius <= 100,
                 "LEGACY_CURVE_INVALID_POINT")
            rows.append((j, i))
    need(rows, "LEGACY_CURVE_EMPTY")
    editable = indices(spec["indices"], len(rows))
    selected = {rows[i][0] for i in editable}
    need(all(rows[i][1] >= anchor_count for i in editable), "LEGACY_CURVE_ROOT_PROTECTED")
    # Uniquely identify every editable spline by its immutable first control
    # point. Duplicate roots in *unselected* splines are harmless.
    from collections import Counter
    counts = Counter(roots)
    need(all(counts[roots[j]] == 1 for j in selected), "LEGACY_CURVE_AMBIGUOUS_ANCHOR")
    return c, o, rows, editable


def mask_spline_rows(record, rows, ids):
    for i in ids:
        j, k = rows[i]
        p = record["splines"][j]["points"][k]
        # xyz and radius only. Homogeneous NURBS weight, tilt, settings stay.
        p["co"][:3] = [0.0, 0.0, 0.0]
        p["radius"] = 0.0
    # With auto texture space enabled these two values are Blender-computed
    # bounds, not independently editable settings. Manual texture space stays exact.
    if ids and record["settings"].get("use_auto_texspace") is True:
        for key in ("texspace_size", "texspace_location"):
            if key in record["settings"]: record["settings"][key] = "derived-from-curve"
    return record


def curve_record(c):
    return {"settings": blocks.rna(c, skip=("splines", "materials", "shape_keys")),
            "splines": [blocks.rna(x) for x in c.splines],
            "keys": None if not c.shape_keys else [[k.name,k.relative_key.name,[blocks.rna(v) for v in k.data]] for k in c.shape_keys.key_blocks],
            "slots": [x.name if x else None for x in c.materials]}


def validate_selector_set(specs):
    """Separate subscopes on the *same Curve ID* still serialize as a
    whole Curve reservation. No scope can write another selected anchor.
    Inspect actual rows, not guessed spline lengths or owner labels.
    """
    groups={}
    for k,s in specs.items():
        if s["type"]==TYPE:groups.setdefault(s["data"],[]).append((k,s))
    for entries in groups.values():
        if len(entries)<2:continue
        seen=set();anchors=set()
        for _,s in entries:
            _,_,rows,editable=get_curve(s)
            need(seen.isdisjoint(editable),"LEGACY_CURVE_SELECTOR_OVERLAP");seen.update(editable)
            selected={rows[i][0] for i in editable};n=2 if s.get("anchor_mode")=="first_two" else 1
            anchors.update(i for i,(j,k) in enumerate(rows) if j in selected and k<n)
        need(seen.isdisjoint(anchors),"LEGACY_CURVE_SELECTOR_ANCHOR_OVERLAP")

def material_dependencies(spec):
    c, _, _, _ = get_curve(spec)
    _, deps = blocks.graph()
    return {blocks.ident(x) for m in c.materials if m for x in {m} | blocks.closure(m, deps)}


def object_signatures():
    """Protect all Object RNA, including custom ID props and transform channels.
    Derived dimensions/UI selection are excluded by the shared RNA serializer.
    """
    import bpy
    return {o.name: blocks.rna(o) for o in bpy.data.objects}


def mesh_dependency_state():
    """Conservative mesh-surface proof for legacy Curve rebase only."""
    import bpy
    from adapters.mesh_text_runner import array, fingerprint
    ids=bpy.data.user_map()
    animations={}
    for owner in ids:
        a=getattr(owner,"animation_data",None)
        if a is not None:
            need(a.action is None and not a.nla_tracks,"LEGACY_CURVE_ANIMATED_MESH_UNSUPPORTED")
            animations[blocks.ident(owner)]=blocks.rna(a)
    node_groups={n.name:blocks.semantic(n) for n in bpy.data.node_groups if n.bl_idname=="GeometryNodeTree"}
    bpy.context.view_layer.update()
    graph=bpy.context.evaluated_depsgraph_get()
    surfaces={}
    for o in bpy.data.objects:
        if o.type!="MESH":continue
        ev=o.evaluated_get(graph)
        m=ev.to_mesh()
        need(m is not None,"LEGACY_CURVE_EVALUATED_MESH_UNAVAILABLE")
        try:
            surfaces[o.name]=[blocks.rna(o),[list(r) for r in ev.matrix_world],
                              fingerprint(array(m.vertices)),fingerprint(array(m.edges,"vertices",2,"i")),
                              fingerprint([list(p.vertices) for p in m.polygons]),
                              None if o.data.shape_keys is None else
                              [(k.name,k.value,k.mute,k.vertex_group) for k in o.data.shape_keys.key_blocks]]
        finally:ev.to_mesh_clear()
    return {"surface":surfaces,"animations":animations,"geometry_nodes":node_groups}


def material_reads(curve):
    _,deps=blocks.graph();ids=set()
    for mat in curve.materials:
        if mat is not None:ids.add(mat);ids.update(blocks.closure(mat,deps))
    out=sorted("block:"+blocks.ident(x) for x in ids)
    need(len(out)<=256,"LEGACY_READ_RESOURCE_LIMIT")
    return out

def geometry_reads():
    import bpy
    objects=[o for o in bpy.data.objects if o.type=="MESH"]
    return sorted({o.data.name for o in objects}),sorted("data:object_transform:"+o.name for o in objects)

def with_reads(spec):
    c,_,_,_=get_curve(spec)
    meshes,transforms=geometry_reads()
    result=dict(spec,read_resources=sorted(set(material_reads(c))|set(transforms)),read_meshes=meshes)
    validate_spec(result);item(result)
    return result

def prepare_spec(req):
    """Operator-select existing Curve points; never infer/edit roots/topology."""
    import bpy
    from collections import Counter
    required={"type","data","groups","indices","max_change","max_radius_change"}
    need(type(req) is dict and set(req) in (required,required|{"anchor_mode"}) and req["type"]==TYPE,"LEGACY_PREPARE_FIELDS")
    c=bpy.data.curves.get(req["data"]);need(c is not None,"LEGACY_CURVE_UNSUPPORTED")
    users=sorted(o.name for o in bpy.data.objects if o.data==c)
    spec=dict(req,users=users)
    if req["indices"]=="all_unambiguous_nonroots":
        roots=[];lengths=[];anchor_count=2 if spec.get("anchor_mode")=="first_two" else 1
        for spline in c.splines:
            need(spline.type in ("POLY","NURBS") and len(spline.points)>=2,"LEGACY_CURVE_SPLINE_UNSUPPORTED")
            roots.append(tuple(tuple(p.co[:3]) for p in spline.points[:anchor_count]));lengths.append(len(spline.points))
        counts=Counter(roots);ids=[];offset=0
        if lengths and len(set(lengths))==1 and lengths[0]>anchor_count and all(v==1 for v in counts.values()):
            spec["indices"]={"start":0,"stop":sum(lengths),"stride":lengths[0],"exclude":list(range(anchor_count))}
        else:
            for root,n in zip(roots,lengths):
                if counts[root]==1:ids.extend(range(offset+anchor_count,offset+n))
                offset+=n
            need(ids and len(ids)<=100000,"LEGACY_EXPLICIT_SAFE_POINTS_REQUIRED")
            spec["indices"]=ids
    need(type(spec["indices"]) in (list,dict),"LEGACY_EXPLICIT_SAFE_POINTS_REQUIRED")
    validate_spec(spec)
    return with_reads(spec)

def item(spec):
    c, o, rows, editable = get_curve(spec)
    if "read_resources" in spec:
        expected=material_reads(c)
        if "read_meshes" in spec:
            meshes,transforms=geometry_reads();need(spec["read_meshes"]==meshes,"LEGACY_READ_MESH_DEPENDENCY_CHANGED")
            expected=sorted(set(expected)|set(transforms))
        need(spec["read_resources"]==expected,"LEGACY_READ_DEPENDENCY_CHANGED")
    um, deps = blocks.graph()
    guard = {"curve": mask_spline_rows(curve_record(c), rows, editable),
             "object": [blocks.rna(o), o.name, [list(r) for r in o.matrix_basis], [list(r) for r in o.matrix_world],
                        sorted(s.name for s in o.users_collection),
                        [(s.link, s.material.name if s.material else None) for s in o.material_slots]],
             # Material values and IDs are read guards, not write reservations.
             "materials": [(m.name, blocks.semantic(m), [(blocks.ident(d), blocks.semantic(d)) for d in sorted(blocks.closure(m,deps),key=blocks.ident)]) if m else None for m in c.materials]}
    def point(i):
        j, k = rows[i]
        return c.splines[j].points[k]
    def get(i):
        p = point(i)
        return list(p.co[:3]) + [p.radius]
    def setv(i, v):
        p = point(i)
        p.co = (*v[:3], p.co[3])
        p.radius = v[3]
    return guard, len(rows), get, setv, 4


def masked_signature(specs, ids_by_resource):
    """Full-model protected signature, with only actual authorized co/radius masked."""
    result = blocks.model_signature()
    result["legacy_object_rna"] = object_signatures()
    for k, ids in ids_by_resource.items():
        spec = specs[k]
        need(spec["type"] == TYPE, "LEGACY_CURVE_SCOPE")
        c, _, rows, allowed = get_curve(spec)
        need(set(ids).issubset(allowed), "LEGACY_CURVE_INDEX")
        mask_spline_rows(result["curves"][c.name], rows, ids)
    return result


def curve_signatures(specs, ids_by_resource):
    """Legacy curve portion of an old guarded-geometry project signature."""
    import bpy
    result = {c.name: curve_record(c) for c in bpy.data.curves}
    for k, ids in ids_by_resource.items():
        spec = specs[k]
        c, _, rows, allowed = get_curve(spec)
        need(set(ids).issubset(allowed), "LEGACY_CURVE_INDEX")
        mask_spline_rows(result[c.name], rows, ids)
    return result

"""Read-only fingerprint for exclusive material-dependency evolution."""
import sys
from pathlib import Path
import bpy
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_blocks as blocks, blender_delta_runner as typed
from adapters.mesh_text_runner import array,attrs,fingerprint
from studio.api import data,need,jsonfile
req=jsonfile(sys.argv[sys.argv.index("--")+1])
if req.get("selectors_only"):
    # Ordinary whole promotion needs only the configured material selectors.
    # Do not impose this migration's extra geometry/dynamic policy restrictions
    # on unrelated existing whole operations.
    um,deps=blocks.graph()
    result={}
    for key, spec in req["resources"].items():
        if spec["type"] != "material":
            continue
        try:
            result[key]=blocks.state(spec,um,deps)
        except ValueError as exc:
            if not req.get("pre_review"):
                raise
            # Keep the existing paired dependency migration available. It
            # still requires a separate approved migration after review.
            code=str(exc).split(" ",1)[0]
            if code=="BLOCK_DEPENDENCY_CHANGED" and req.get("allow_additions"):
                obj=blocks.lookup(spec)
                ids=sorted(blocks.ident(d) for d in blocks.closure(obj,deps))
                uv=sorted(blocks.uv_dependencies(obj,um,deps))
                if set(spec["dependencies"]) < set(ids) and set(spec["uv_groups"]) <= set(uv):
                    result[key]=blocks.state(dict(spec,dependencies=ids,uv_groups=uv),um,deps)
                    result[key]["migration_required"]=True
                    continue
            result={"incompatible":code if code.isidentifier() else "SELECTOR_INVALID"}
            break
    Path(req["receipt"]).write_bytes(data(result))
    sys.exit(0)
need(not bpy.data.libraries and not bpy.utils.blend_paths(absolute=False,packed=False,local=False),"DEPENDENCY_EXTERNAL_REFERENCE")
um,deps=blocks.graph()
need(all(not x.library and not x.override_library and not x.library_weak_reference for x in um),"DEPENDENCY_EXTERNAL_ID")
sig=blocks.model_signature()
# Model signature includes hashed mesh attrs (including UV). Separate the
# individual buffers so existing attributes remain byte-identical, while a
# new UV layer can be explicitly accounted for.
meshes={}
for m in bpy.data.meshes:
    row=sig["meshes"][m.name]
    topo=dict(row["topology"]);topo.pop("attrs")
    uv={a.name:fingerprint(array(a.data,"uv",2)) for a in m.uv_layers}
    for a in m.uv_layers:need(np.isfinite(array(a.data,"uv",2)).all(),"DEPENDENCY_UV_NONFINITE")
    attr=attrs(m,["position"])
    for a in m.attributes:
        if a.data_type in ("FLOAT","FLOAT2","FLOAT_VECTOR","FLOAT_COLOR"):
            field,width={"FLOAT":("value",1),"FLOAT2":("vector",2),"FLOAT_VECTOR":("vector",3),"FLOAT_COLOR":("color",4)}[a.data_type]
            need(np.isfinite(array(a.data,field,width)).all(),"DEPENDENCY_ATTRIBUTE_NONFINITE")
    audit=dict(row["audit"]);audit.pop("attrs");audit.pop("corner_uv");counts=dict(audit.pop("counts"));counts.pop("attributes");counts.pop("materials")
    meshes[m.name]=dict(topo=topo,xyz=row["xyz"],keys=row["keys"],face_slots=row["face_slots"],slots=row["slots"],attrs=attr,uv=uv,uv_active=m.uv_layers.active.name if m.uv_layers.active else None,uv_render=sorted(a.name for a in m.uv_layers if a.active_render),audit=audit,counts=counts)
sig.pop("meshes");graph=dict(sig.pop("graph"));native=sig.pop("blocks")
# Include Object-level custom data and channels, beyond model_signature.
sig["object_rna"]={o.name:blocks.rna(o) for o in bpy.data.objects}
sig["text"]=blocks.text_signature()
# Capture every material dependency selector, not just those being changed.
states={}
def reachable_shader_inputs(material):
    # Walk upstream from active material outputs. For groups, map socket
    # identifiers across the particular instance, including Group Input.
    names=set();deps_used=set();seen=set();implicit_uv=False
    def input_socket(sock,context):
        for l in sock.links:
            if not l.is_muted and l.is_valid:
                output_socket(l.from_node,l.from_socket,context)
    def output_socket(n,sock,context):
        nonlocal implicit_uv
        key=(n.as_pointer(),sock.as_pointer(),tuple(g.as_pointer() for g in context))
        if key in seen:return
        seen.add(key)
        if n.mute:return
        if n.type=="ATTRIBUTE" and getattr(n,"attribute_type",None)=="GEOMETRY" and n.attribute_name:
            names.add(n.attribute_name)
        if n.type=="UVMAP" and not getattr(n,"from_instancer",False):
            if n.uv_map:names.add(n.uv_map)
            else:implicit_uv=True
        if n.type=="TEX_COORD" and sock.identifier=="UV" and not getattr(n,"from_instancer",False):
            implicit_uv=True
        im=getattr(n,"image",None)
        if isinstance(im,bpy.types.Image):
            deps_used.add(blocks.ident(im))
            if n.type=="TEX_IMAGE" and not any(l.is_valid and not l.is_muted for l in n.inputs["Vector"].links):
                implicit_uv=True
        if n.type=="VERTEX_COLOR" and n.layer_name:names.add(n.layer_name)
        if n.type=="GROUP" and n.node_tree:
            matched=False
            for out in n.node_tree.nodes:
                if out.type=="GROUP_OUTPUT" and out.is_active_output:
                    for i in out.inputs:
                        if i.identifier==sock.identifier:
                            matched=True
                            input_socket(i,context+(n,))
            if matched:deps_used.add(blocks.ident(n.node_tree))
            return
        if n.type=="GROUP_INPUT" and context:
            for i in context[-1].inputs:
                if i.identifier==sock.identifier:input_socket(i,context[:-1])
            return
        for i in n.inputs:input_socket(i,context)
    if material.use_nodes:
        for out in material.node_tree.nodes:
            if out.type=="OUTPUT_MATERIAL" and out.is_active_output:
                for i in out.inputs:input_socket(i,())
    return dict(named_attributes=sorted(names),reachable_dependencies=sorted(deps_used),implicit_uv=implicit_uv)

# Ensure new shader attributes do not accidentally alter evaluated geometry.
evaluated={}
for scene in bpy.data.scenes:
    bpy.context.window.scene=scene
    scene.frame_set(scene.frame_current)
    bpy.context.view_layer.update()
    dep=bpy.context.evaluated_depsgraph_get()
    rows={}
    for o in scene.objects:
        if o.type!="MESH":continue
        ev=o.evaluated_get(dep);m=ev.to_mesh()
        need(m is not None,"DEPENDENCY_EVALUATED_MESH")
        try:rows[o.name]=[fingerprint(array(m.vertices)),fingerprint(array(m.edges,"vertices",2,"i")),
            fingerprint([list(p.vertices) for p in m.polygons]),fingerprint(array(m.vertices,"normal")),[[float(x) for x in r] for r in ev.matrix_world]]
        finally:ev.to_mesh_clear()
    evaluated[scene.name]=rows
sig["evaluated_geometry"]=evaluated
for k,s in req["resources"].items():
    if s["type"]=="material":
        obj=blocks.lookup(s)
        states[k]=dict(state=blocks.state(s,um,deps),dependencies={blocks.ident(d):blocks.semantic(d) for d in blocks.closure(obj,deps)},
                       uv=blocks.uv_fingerprint(obj,um,deps),**reachable_shader_inputs(obj),
                       meshes=sorted(x.name for x in um.get(obj,()) if isinstance(x,bpy.types.Mesh)))
Path(req["receipt"]).write_bytes(data(dict(immutable=sig,meshes=meshes,graph=graph,native=native,materials=states)))

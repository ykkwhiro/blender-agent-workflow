"""Blender-side trusted finite halo/shape-key closure/writer and immutable audit."""
import sys,json,hashlib,math,os,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import bpy,numpy as np
from adapters import blender_delta_runner as typed,blender_blocks as blocks,dynamic_vertices as dynamic
from adapters.mesh_text_runner import array,fingerprint
from studio.api import data,sha,need,digest,jsonfile

def request():
    return jsonfile(sys.argv[sys.argv.index("--")+1])

def world(p,o):
    M=np.array(o.matrix_world,dtype=float)
    return p@M[:3,:3].T+M[:3,3]

def hair_clearance(mesh,halo,policy):
    # Conservative AABB swept-space exclusion rather than infer an attachment
    # by nearest vertex. Every raw AND evaluated curve segment AABB is checked.
    # Unknown explicit surface links/modifiers that refer to mesh directly are
    # held. This is a local rest/observed-key envelope, not animation approval.
    users=[o for o in bpy.data.objects if o.data==mesh]
    need(users,"DYNAMIC_USERS")
    dg=bpy.context.evaluated_depsgraph_get()
    boxes=[]
    keys=typed.shape_chain(mesh)
    for o in users:
        base=array(mesh.vertices)[halo].astype("d")
        low=base.copy();high=base.copy()
        for k in keys:
            if k==mesh.shape_keys.reference_key:continue
            delta=array(k.data)[halo].astype("d")-array(k.relative_key.data)[halo].astype("d")
            d1=delta*min(0,k.slider_min);d2=delta*max(0,k.slider_max)
            low+=np.minimum(d1,d2);high+=np.maximum(d1,d2)
        lo=low.min(0);hi=high.max(0)
        from itertools import product
        corner=np.array(list(product(*zip(lo,hi))))
        q=world(corner,o);boxes.append((q.min(0),q.max(0)))
    scale=max(float(np.linalg.norm(np.array(o.matrix_world)[:3,:3],ord=2)) for o in users)
    limit=policy["hair_clearance"]+policy["max_change"]*scale
    nearest=1.0
    for ob in bpy.data.objects:
        if ob.type not in ("CURVES","CURVE"):continue
        if ob.type=="CURVES":
            d=ob.data
            if d.surface and d.surface.data==mesh:raise ValueError("DYNAMIC_HAIR_DEPENDENCY EXPLICIT_SURFACE")
        # Reject unsupported modifier relationships to edited mesh. The current
        # supported baked named-attribute offset nodes do not read another object.
        for mod in ob.modifiers:
            if mod.type!="NODES" or not mod.node_group:raise ValueError("DYNAMIC_HAIR_DEPENDENCY MODIFIER")
            for n in mod.node_group.nodes:
                need(n.bl_idname in ("NodeGroupInput","NodeGroupOutput","GeometryNodeSetPosition","GeometryNodeInputNamedAttribute","ShaderNodeVectorMath"),"DYNAMIC_HAIR_DEPENDENCY NODE_GRAPH")
        for o in (ob,ob.evaluated_get(dg)):
            curves=[]
            if o.type=="CURVES":
                d=o.data;p=array(d.attributes["position"].data,"vector");off=array(d.curve_offset_data,"value",1,"i").ravel()
                if len(p):
                    a=p[:-1];b=p[1:];mask=np.ones(len(a),bool);mask[off[1:-1]-1]=False
                    A=world(a[mask],o);B=world(b[mask],o)
                    # Include roots/single points as degenerate segments.
                    A=np.concatenate([A,world(p[off[:-1]],o)]);B=np.concatenate([B,world(p[off[:-1]],o)])
                    curves.append((A,B))
            else:
                # Legacy splines: use conservative all-control-point bounds.
                for s in o.data.splines:
                    p=np.array([x.co[:3] for x in (s.bezier_points if s.type=="BEZIER" else s.points)],float)
                    if len(p):
                        if s.type=="BEZIER":
                            p=np.concatenate([p,np.array([x.handle_left[:] for x in s.bezier_points]),np.array([x.handle_right[:] for x in s.bezier_points])])
                        p=world(p,o);curves.append((p.min(0)[None,:],p.max(0)[None,:]))
            for A,B in curves:
                mn=np.minimum(A,B);mx=np.maximum(A,B)
                for lo,hi in boxes:
                    delta=np.maximum(np.maximum(lo-mx,mn-hi),0)
                    d=np.linalg.norm(delta,axis=1)
                    if len(d):nearest=min(nearest,float(d.min()))
                    if len(d) and float(d.min())<=limit:raise ValueError("DYNAMIC_HAIR_DEPENDENCY "+ob.name)
    return round(1000*nearest,6)
def geometry(m):
    return [array(m.vertices)]+[array(k.data) for k in typed.shape_chain(m)]
def plan(req,policy,basis):
    name=req["mesh"];m=bpy.data.meshes.get(name);s=policy["meshes"][name]
    need(m and m.library is None and not m.override_library and typed.users(m)==s["users"],"DYNAMIC_MESH_USERS")
    topology=typed.hashval(typed.mesh_guard(m));need(topology==s["topology"],"DYNAMIC_TOPOLOGY")
    edits=set(req["indices"])
    if req["type"]=="color":
        protected=blocks.coordinate_attributes(m)
        need(req["attribute"] not in protected,"DYNAMIC_COLOR_COORDINATE_PROTECTED")
        a=m.color_attributes.get(req["attribute"])
        need(a and a.data_type=="FLOAT_COLOR" and a.domain==req["domain"] and max(edits)<len(a.data),"DYNAMIC_COLOR_ATTRIBUTE_OR_INDEX")
        if a.domain=="CORNER":edits={m.loops[i].vertex_index for i in edits}
    need(max(edits)<len(m.vertices),"DYNAMIC_INDEX_RANGE")
    edges=array(m.edges,"vertices",2,"i")
    halo=set(edits);front=set(edits)
    for _ in range(req["rings"]):
        nxt=set(edges[np.isin(edges,list(front)).any(1)].ravel().tolist())-halo
        halo.update(nxt);front=nxt
        need(len(halo)<=policy["max_halo"],"DYNAMIC_HALO_LIMIT")
    halo=sorted(halo)
    clearance=None if req["type"]=="color" else hair_clearance(m,halo,policy)
    spec=dict(type=req["type"],data=name,indices=req["indices"],users=s["users"],max_change=policy["max_change"],groups=[])
    if req["type"]=="shape_key":spec["key"]=req["key"]
    if req["type"]=="color":spec.update(attribute=req["attribute"],max_change=policy.get("max_color_change",.025))
    guard,size,get,setter,dim=typed.item(spec)
    xyz=geometry(m)
    # Vertex and ALL relative shape-key old values at halo, not just changed
    # indices. Also preserve local attribute/UV topology metadata via guard.
    # Local adjacent channel values. UV/color/weight changes in the protected
    # halo are relevant dependencies, even when not direct vertex operations.
    face=[p.index for p in m.polygons if any(int(i) in halo for i in p.vertices)]
    corners=[i for j in face for i in m.polygons[j].loop_indices]
    local={"POINT":halo,"EDGE":np.where(np.isin(edges,halo).any(1))[0].tolist(),"FACE":face,"CORNER":corners}
    kinds={"INT":("value",1,"i"),"BOOLEAN":("value",1,"?"),"FLOAT":("value",1,"f"),
           "FLOAT_COLOR":("color",4,"f"),"FLOAT_VECTOR":("vector",3,"f"),"FLOAT2":("vector",2,"f"),
           "INT32_2D":("value",2,"i"),"BYTE_COLOR":("color_srgb",4,"f")}
    attrs={}
    for a in m.attributes:
        if a.name=="position":continue
        need(a.data_type in kinds and a.domain in local,"DYNAMIC_UNSUPPORTED_ATTRIBUTE")
        attrs[a.name]=fingerprint(array(a.data,*kinds[a.data_type])[local[a.domain]])
    weights=[[(g.group,g.weight) for g in m.vertices[i].groups] for i in halo]
    transforms=[[o.name,[list(r) for r in o.matrix_world]] for o in bpy.data.objects if o.data==m]
    key_meta=[(k.name,k.relative_key.name,k.value,k.slider_min,k.slider_max,k.mute,k.vertex_group) for k in typed.shape_chain(m)]
    payload=[topology,[fingerprint(x[halo]) for x in xyz],attrs,weights,transforms,key_meta]
    # CORNER channel dependencies extend through every face incident to the
    # geometric halo. A polygon can contain non-edge-neighbour vertices;
    # reserve those actual vertex IDs too, without recursively flooding the mesh.
    extra={}
    if dynamic.local_color(policy,req):
        lock_halo=sorted(set(halo)|{m.loops[i].vertex_index for i in corners}|set(edges[np.isin(edges,halo).any(1)].ravel().tolist()))
        need(len(lock_halo)<=policy["max_halo"],"DYNAMIC_LOCK_HALO_LIMIT")
        um,depgraph=blocks.graph();ids=set()
        actual_materials,actual_bindings=blocks.mesh_material_state(m,bindings=True)
        for mat in actual_materials:
            ids.add(mat);ids.update(blocks.closure(mat,depgraph))
        dependencies=sorted((blocks.ident(x),blocks.semantic(x)) for x in ids)
        # The set of materials alone is insufficient: an OBJECT override can
        # switch between IDs already used by another user/slot. Preserve actual
        # user/slot binding plus the incident face's assignment.
        bindings=[*actual_bindings,[(i,m.polygons[i].material_index) for i in face]]
        read_resources=sorted({"block:"+name for name,_ in dependencies}|{"dependency:uv:"+m.name}|
                              {"data:object_transform:"+name for name in s["users"]})
        need(len(read_resources)<=256,"DYNAMIC_READ_RESOURCE_LIMIT")
        payload += [lock_halo,dependencies,bindings,read_resources]
        extra=dict(lock_halo=lock_halo,read_resources=read_resources)
    if bpy.data.armatures or bpy.data.actions:
        from adapters import rig_protection
        need(req["type"]=="mesh_vertex","RIG_TYPED_VERTEX_ONLY")
        payload += [rig_protection.signature(blocks.graph()[0]),blocks.external_guard()]
    if bpy.data.texts:payload.append(blocks.text_signature())
    dep=sha(data(payload))
    return dict(version=2 if extra else 1,basis=basis,request=req,topology=topology,halo=halo,dependency=dep,clearance_mm=clearance,**extra),spec,get,m
def operations(p,desired,spec,get,policy):
    need(type(desired) is list and desired and len(desired)<=len(p["request"]["indices"]),"DYNAMIC_OPERATIONS")
    seen=set();out=[]
    for x in desired:
        need(type(x) is dict and set(x)=={"index","value"},"DYNAMIC_EDIT_SCHEMA")
        i=x["index"];need(type(i) is int and i in spec["indices"] and i not in seen,"DYNAMIC_OUTSIDE_SCOPE");seen.add(i)
        old=get(i);v=x["value"]
        color=spec["type"]=="color"
        need(type(v) is list and len(v)==(4 if color else 3) and all(type(y) in (int,float) and math.isfinite(y) for y in v),"DYNAMIC_VALUE")
        v=np.array(v,dtype="f").tolist()
        if color:
            need(v[3]==old[3] and all(0<=z<=1 for z in v) and 0<max(abs(a-b) for a,b in zip(old,v))<=spec["max_change"],"DYNAMIC_COLOR_LIMIT")
        else:need(0<math.dist(old[0],v)<=policy["max_change"],"DYNAMIC_DISTANCE")
        out.append(dict(index=i,old=old,value=v,guard=p["topology"],resource="dynamic",
                        vertex_id=sha(data([p["basis"],p["topology"],p["request"]["type"],p["request"].get("attribute"),p["request"].get("domain"),i,p["dependency"]])) if color else sha(data([p["basis"],p["topology"],i,p["dependency"]]))))
    return sorted(out,key=lambda x:x["index"])
def immutable(m):
    a=blocks.model_signature()
    # Exact geometry values are separately compared to predicted arrays.
    a["meshes"][m.name].pop("xyz");a["meshes"][m.name].pop("keys")
    return sha(data(a))
def apply_color(m,p,spec,ops,output):
    a=m.color_attributes[spec["attribute"]];values=a.data
    before=array(values,"color",4);expected=before.copy()
    ids=[x["index"] for x in ops]
    for op in ops:expected[op["index"]]=op["value"]
    def masked(mesh):
        v=mesh.color_attributes[spec["attribute"]].data
        saved=array(v,"color",4);tmp=saved.copy();tmp[ids,:3]=0
        try:
            v.foreach_set("color",tmp.ravel());return sha(data(blocks.model_signature()))
        finally:mesh.color_attributes[spec["attribute"]].data.foreach_set("color",saved.ravel())
    protected=masked(m)
    typed.apply({"dynamic":spec},[{k:v for k,v in x.items() if k!="vertex_id"} for x in ops])
    need(np.array_equal(expected,array(m.color_attributes[spec["attribute"]].data,"color",4)),"DYNAMIC_COLOR_OUTSIDE")
    dest=Path(output);bpy.context.preferences.filepaths.save_version=0;name=m.name
    with tempfile.TemporaryDirectory(dir=dest.parent) as t:
        f=Path(t)/"checked.blend";bpy.ops.wm.save_as_mainfile(filepath=str(f),compress=True,relative_remap=False)
        bpy.ops.wm.open_mainfile(filepath=str(f),load_ui=False,use_scripts=False)
        m=bpy.data.meshes[name];v=m.color_attributes[spec["attribute"]].data
        need(masked(m)==protected and np.array_equal(expected,array(m.color_attributes[spec["attribute"]].data,"color",4)),"DYNAMIC_COLOR_SAVE_AUDIT")
        os.link(f,dest)
    return dict(sha256=digest(dest),changed=["dynamic_vertices"],protected=protected,clearance_mm=None,state_sha256=sha(data([protected,fingerprint(expected)])))

def apply_exact(m,p,spec,ops,output,policy):
    if spec["type"]=="color":return apply_color(m,p,spec,ops,output)
    before=geometry(m);expected=[x.copy() for x in before]
    keys=typed.shape_chain(m)
    if spec["type"]=="mesh_vertex":affected=list(range(len(before)))
    else:
        key=m.shape_keys.key_blocks[spec["key"]]
        affected=[]
        for j,k in enumerate(keys,1):
            q=k
            while q!=m.shape_keys.reference_key:
                if q==key:affected.append(j);break
                q=q.relative_key
    for op in ops:
        i=op["index"];delta=np.asarray(op["value"],dtype="d")-np.asarray(op["old"][0],dtype="d")
        for j in affected:expected[j][i]=before[j][i].astype("d")+delta
    protected=immutable(m)
    typed.apply({"dynamic":spec},[{k:v for k,v in x.items() if k!="vertex_id"} for x in ops])
    need(all(np.array_equal(a,b) for a,b in zip(expected,geometry(m))),"DYNAMIC_WRITE_OUTSIDE")
    # Recalculate swept-space exclusion *after* deformation.
    clearance=hair_clearance(m,p["halo"],policy)
    bpy.context.preferences.filepaths.save_version=0
    dest=Path(output)
    with tempfile.TemporaryDirectory(dir=dest.parent) as t:
        f=Path(t)/"checked.blend";name=m.name
        bpy.ops.wm.save_as_mainfile(filepath=str(f),compress=True,relative_remap=False)
        bpy.ops.wm.open_mainfile(filepath=str(f),load_ui=False,use_scripts=False)
        m=bpy.data.meshes[name]
        need(immutable(m)==protected,"DYNAMIC_SAVED_OUTSIDE_SCOPE")
        need(all(np.array_equal(a,b) for a,b in zip(expected,geometry(m))),"DYNAMIC_SAVED_COORDINATES")
        os.link(f,dest)
    return dict(sha256=digest(dest),changed=["dynamic_vertices"],protected=protected,clearance_mm=clearance,
                state_sha256=sha(data([protected,[fingerprint(x) for x in expected]])))
def main(x):
    req=x["request"] if x["action"]=="prepare" else x["plan"]["request"]
    current,spec,get,m=plan(req,x["policy"],x["basis"])
    if x["action"]=="prepare":result=current
    else:
        p=x["plan"]
        need(all(current.get(k)==p.get(k) for k in ("version","topology","halo","dependency","lock_halo","read_resources")),"DYNAMIC_REBASE_CONFLICT")
        if x["action"]=="proposal":result=dict(version=2,base=p["basis"],plan=p,operations=operations(p,x["desired"],spec,get,x["policy"]))
        else:
            patch=x["patch"];ops=patch["operations"]
            need(operations(p,[{"index":a["index"],"value":a["value"]} for a in ops],spec,get,x["policy"])==ops,"DYNAMIC_PATCH_CHANGED")
            result={"valid":True} if x["action"]=="validate" else apply_exact(m,p,spec,ops,x["output"],x["policy"])
    Path(x["receipt"]).write_bytes(data(result))
if __name__=="__main__":main(request())

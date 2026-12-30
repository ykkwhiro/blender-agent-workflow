"""Trusted isolated Blender runner. Never import data blocks from worker files.
All addresses select existing data and require stable topological guards.
"""
import bpy, math, json, sys, hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from delta_ranges import indices
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_blocks as blocks, legacy_curve_points as legacy

def need(x, message):
    if not x:
        raise ValueError(message)

def data(x):
    return json.dumps(x, sort_keys=True, separators=(",",":"), allow_nan=False).encode()

def hashval(x):
    return hashlib.sha256(data(x)).hexdigest()

def vec(x):
    return list(x)

def users(d):
    return sorted(o.name for o in bpy.data.objects if o.data == d)

def mesh_guard(m):
    k=m.shape_keys
    return {"users":users(m),"edges":[vec(e.vertices) for e in m.edges],
            "polygons":[vec(p.vertices) for p in m.polygons],
            "size":len(m.vertices),"attrs":[(a.name,a.domain,a.data_type,len(a.data)) for a in m.attributes],
            "keys":None if not k else [k.use_relative,[(x.name,x.relative_key.name,len(x.data),x.vertex_group) for x in k.key_blocks]]}

def shape_chain(m):
    k=m.shape_keys
    if not k: return []
    need(k.use_relative,"ABSOLUTE_SHAPE_KEYS_UNSUPPORTED")
    ref=k.reference_key
    need(ref.relative_key==ref,"SHAPE_ROOT")
    blocks=list(k.key_blocks)
    for key in blocks:
        seen=set()
        cur=key
        while cur!=ref:
            need(cur.name not in seen and cur.relative_key in blocks,"SHAPE_CYCLE")
            seen.add(cur.name)
            cur=cur.relative_key
    return blocks

def curve_guard(d,mode):
    lengths=[len(c.points) for c in d.curves]
    guard={"users":users(d),"curves":lengths,
           "attrs":[(a.name,a.domain,a.data_type,len(a.data)) for a in d.attributes],
           "surface":d.surface.name if d.surface else None,"surface_uv_map":d.surface_uv_map}
    if mode=="explicit_id":
        a=d.attributes.get("collab_point_id")
        need(a is not None and a.domain=="POINT" and a.data_type=="INT","CURVE_POINT_IDS_REQUIRED")
        ids=[p.value for p in a.data]
        need(len(ids)==len(d.points) and len(set(ids))==len(ids),"CURVE_IDENTITY")
        guard["point_ids"]=ids
    else:
        # Existing production curves need not have an added ID attribute. The
        # first two points are unique persistent anchors; never editable in this mode.
        need(mode=="anchored_index" and all(n>=3 for n in lengths),"CURVE_IDENTITY")
        pos=d.attributes["position"].data
        anchors=[]; protected=[]; offset=0
        for n in lengths:
            anchors.append((tuple(pos[offset].vector),tuple(pos[offset+1].vector)))
            protected.extend((offset,offset+1));offset+=n
        need(len(set(anchors))==len(anchors),"NONUNIQUE_CURVE_ANCHORS")
        guard["anchors"]=anchors;guard["protected"]=protected
    return guard

def item(spec):
    typ=spec["type"]; name=spec["data"]
    # get/set callables per index; structural guard is intentionally separate from values.
    if typ in ("mesh_vertex","shape_key","color"):
        d=bpy.data.meshes.get(name)
        need(d is not None and d.library is None,"MESH_REQUIRED")
        guard=mesh_guard(d)
        need(users(d)==sorted(spec["users"]),"SHARED_DATA_USERS")
        if typ=="color":
            a=d.color_attributes.get(spec["attribute"])
            need(a is not None and a.data_type=="FLOAT_COLOR","FLOAT_COLOR_REQUIRED")
            # Blender may invalidate RNA property collection wrappers after
            # traversal of another attribute/domain. Reacquire by stable name.
            n=len(a.data)
            return guard,n,lambda i:vec(d.color_attributes[spec["attribute"]].data[i].color),lambda i,v:setattr(d.color_attributes[spec["attribute"]].data[i],"color",v),4
        keys=shape_chain(d)
        if typ=="mesh_vertex":
            # Absolute mesh and every key vector are changed together, preserving
            # all relative deformation deltas. The old-value closure is checked.
            def get(i): return [vec(d.vertices[i].co)]+[vec(k.data[i].co) for k in keys]
            def setv(i,new):
                d.vertices[i].co=new[0]
                for k,v in zip(keys,new[1:],strict=True): k.data[i].co=v
            return guard,len(d.vertices),get,setv,3
        need(keys and spec["key"] in d.shape_keys.key_blocks,"SHAPE_KEY_REQUIRED")
        key=d.shape_keys.key_blocks[spec["key"]]
        need(key!=d.shape_keys.reference_key,"USE_MESH_VERTEX_FOR_BASIS")
        def desc(k):
            out=[]
            while k!=d.shape_keys.reference_key:
                out.append(k)
                k=k.relative_key
            return out
        affected=[k for k in keys if key in desc(k)]
        affected.sort(key=lambda k:(k!=key,k.name))
        def get(i): return [vec(k.data[i].co) for k in affected]
        def setv(i,new):
            for k,v in zip(affected,new,strict=True): k.data[i].co=v
        return guard,len(d.vertices),get,setv,3
    if typ==legacy.TYPE:
        return legacy.item(spec)
    if typ=="hair_point":
        d=bpy.data.hair_curves.get(name)
        need(d is not None and d.library is None,"HAIR_CURVES_REQUIRED")
        guard=curve_guard(d,spec.get("identity","explicit_id"))
        need(not set(indices(spec["indices"],len(d.points))).intersection(guard.get("protected",[])),"CURVE_ANCHOR_PROTECTED")
        need(users(d)==sorted(spec["users"]),"SHARED_DATA_USERS")
        a=d.attributes["position"]
        return guard,len(d.points),lambda i:vec(a.data[i].vector),lambda i,v:setattr(a.data[i],"vector",v),3
    if typ in ("object_location","object_transform"):
        o=bpy.data.objects.get(name)
        need(o is not None and o.library is None and not o.parent and not o.constraints and not o.animation_data,
             "INDEPENDENT_OBJECT_REQUIRED")
        need(not o.children and not o.modifiers and o.type not in ("CAMERA","LIGHT","ARMATURE") and o.instance_type=="NONE","OBJECT_DEPENDENCY_UNSUPPORTED")
        guard={"type":o.type,"data":o.data.name if o.data else None,
               "collections":sorted(c.name for c in o.users_collection)}
        if typ=="object_location":
            guard.update(rotation=vec(o.rotation_euler),scale=vec(o.scale))
            return guard,1,lambda i:vec(o.location),lambda i,v:setattr(o,"location",v),3
        need(o.rotation_mode=="QUATERNION" and o.type in ("EMPTY","MESH"),"OBJECT_QUATERNION_INDEPENDENT_REQUIRED")
        um,dep=blocks.graph();ds=blocks.closure(o,dep)
        names=sorted(blocks.ident(x) for x in ds)
        need(names==spec.get("dependencies",[]),"OBJECT_TRANSFORM_DEPENDENCY_CHANGED")
        guard["dependencies"]=[(blocks.ident(x),blocks.semantic(x)) for x in sorted(ds,key=blocks.ident)]
        def get(i):return vec(o.location)+vec(o.rotation_quaternion)+vec(o.scale)
        def setv(i,v):
            need(abs(math.sqrt(sum(x*x for x in v[3:7]))-1)<1e-5 and all(.0001<=x<=1000 for x in v[7:]),"OBJECT_TRANSFORM_BOUNDS")
            o.location=v[:3];o.rotation_quaternion=v[3:7];o.scale=v[7:]
        return guard,1,get,setv,10
    raise ValueError("UNSUPPORTED_OPERATION")

def indexset(spec, size):
    return indices(spec["indices"],size)

def inspect(specs):
    legacy.validate_selector_set(specs)
    result={}
    for key,spec in specs.items():
        if spec["type"] in blocks.TYPES:
            result[key]=blocks.state(spec)
            continue
        guard,size,get,_,_=item(spec)
        result[key]={"guard":hashval(guard),"values":{str(i):get(i) for i in indexset(spec,size)}}
    return result

def apply(specs, delta):
    import numpy as np
    touched={specs[o["resource"]]["data"] for o in delta if specs[o["resource"]]["type"] in ("mesh_vertex","shape_key")}
    def coords(seq):
        a=np.empty(len(seq)*3,dtype=np.float32);seq.foreach_get("co",a);return a.reshape((-1,3))
    def geometry(m):
        return [coords(m.vertices)]+[coords(k.data) for k in m.shape_keys.key_blocks] if m.shape_keys else [coords(m.vertices)]
    def triangles(m):
        m.calc_loop_triangles();a=np.empty(len(m.loop_triangles)*3,dtype=np.int32);m.loop_triangles.foreach_get("vertices",a);return a.reshape((-1,3))
    pre={name:(geometry(bpy.data.meshes[name]),triangles(bpy.data.meshes[name])) for name in touched}
    cache={}
    for op in delta:
        k=op["resource"];spec=specs[k]
        if spec["type"] in blocks.TYPES:
            actual=blocks.state(spec)
            need(op["index"]==0 and actual["guard"]==op["guard"] and actual["values"]["0"]==op["old"],"BLOCK_OLD_OR_DEPENDENCY_CHANGED")
            blocks.replace(spec,op["value"])
            continue
        if k not in cache:
            guard,size,get,setv,dim=item(spec)
            cache[k]=(hashval(guard),set(indexset(spec,size)),get,setv,dim)
        guard_hash,allowed,get,setv,dim=cache[k]
        i=op["index"]
        need(i in allowed and guard_hash==op["guard"],"DEPENDENCY_CHANGED")
        old=get(i)
        need(old==op["old"],"OLD_VALUE_CHANGED")
        desired=op["value"]
        need(type(desired)==list and len(desired)==dim and all(type(v) in (int,float) and math.isfinite(v) for v in desired),"NONFINITE_OR_DIMENSION")
        if spec["type"] in ("mesh_vertex","shape_key"):
            # desired denotes the primary point. Move the entire relative-key closure uniformly.
            diff=[desired[j]-old[0][j] for j in range(dim)]
            need(max(map(abs,diff))<=spec["max_change"],"CHANGE_LIMIT")
            v=[[p[j]+diff[j] for j in range(dim)] for p in old]
        else:
            if spec["type"]==legacy.TYPE:legacy.validate_value(spec,old,desired)
            else:need(max(abs(a-b) for a,b in zip(old,desired))<=spec["max_change"],"CHANGE_LIMIT")
            if spec["type"]=="color":
                need(all(0<=x<=1 for x in desired),"COLOR_BOUNDS")
            v=desired
        setv(i,v)
        actual=get(i)
        if spec["type"]==legacy.TYPE:
            # RNA stores float32. An in-bound requested double can round
            # outside the allowed displacement/radius or round to a no-op.
            legacy.validate_value(spec,old,actual)
            need(actual!=old,"LEGACY_CURVE_ROUNDED_NO_CHANGE")
        target=v
        def close(a,b):
            if isinstance(a,list): return len(a)==len(b) and all(close(x,y) for x,y in zip(a,b))
            return math.isclose(a,b,rel_tol=1e-6,abs_tol=1e-6)
        need(close(actual,target),"WRITE_VERIFICATION")
    for m in bpy.data.meshes: m.update()
    for name,(before,tri) in pre.items():
        after=geometry(bpy.data.meshes[name])
        for a,b in zip(before,after,strict=True):
            t=tri[np.any(np.any(a!=b,axis=1)[tri],axis=1)]
            if not len(t): continue
            x,y,z=a[t].transpose(1,0,2); n=np.cross(y-x,z-x)
            x,y,z=b[t].transpose(1,0,2); q=np.cross(y-x,z-x)
            l=np.linalg.norm(n,axis=1); w=np.linalg.norm(q,axis=1)
            need(bool(np.all((l<1e-12)|((np.sum(n*q,axis=1)>0)&(w>.1*l)&(w<10*l)))),"FACE_FLIP_OR_AREA")

def hair_rebase_vertices(comparison, include_object_transforms=False):
    """Check only actual coordinate deltas between old/latest mesh snapshots.
    A later native hair edit must not silently approach geometry changed while
    the worker was on the old basis. No attachment inference.
    """
    import numpy as np
    from adapters.mesh_text_runner import array
    def capture():
        return {m.name:(hashval(mesh_guard(m)),[array(m.vertices)]+[array(k.data) for k in shape_chain(m)],
                        sorted((o.name,[list(x) for x in o.matrix_basis],[list(x) for x in o.matrix_world]) for o in bpy.data.objects if o.data==m) if include_object_transforms else None) for m in bpy.data.meshes}
    latest=bpy.data.filepath;after=capture()
    after_surface=legacy.mesh_dependency_state() if include_object_transforms else None
    need(hashlib.sha256(Path(comparison["file"]).read_bytes()).hexdigest()==comparison["sha256"],"COMPARISON_BASE_HASH")
    bpy.ops.wm.open_mainfile(filepath=comparison["file"],load_ui=False,use_scripts=False)
    before=capture()
    before_surface=legacy.mesh_dependency_state() if include_object_transforms else None
    bpy.ops.wm.open_mainfile(filepath=latest,load_ui=False,use_scripts=False)
    need(before.keys()==after.keys() and before_surface==after_surface,"HAIR_GEOMETRY_REBASE_CONFLICT")
    changed={}
    for name,(topo,xyz,transforms) in after.items():
        prior,coords,old_transforms=before[name];need(prior==topo and len(coords)==len(xyz) and old_transforms==transforms,"HAIR_GEOMETRY_REBASE_CONFLICT")
        ids=np.flatnonzero(np.any(np.stack([a!=b for a,b in zip(coords,xyz)]),axis=(0,2)))
        if len(ids):
            edges=array(bpy.data.meshes[name].edges,"vertices",2,"i")
            changed[name]=sorted(set(ids.tolist())|set(edges[np.isin(edges,ids).any(1)].ravel().tolist()))
    return changed

def main():
    # Relative external files cannot be relocated safely. Packed data is excluded
    # by this Blender API; absolute paths continue to address the same asset.
    need(not any(p.startswith("//") or not Path(p).is_absolute() for p in
                 bpy.utils.blend_paths(absolute=False,packed=False,local=False)),
         "RELATIVE_EXTERNAL_ASSET_UNSUPPORTED")
    args=json.loads(Path(sys.argv[sys.argv.index("--")+1]).read_text())
    if args["action"]=="text_guard":
        Path(args["receipt"]).write_bytes(data({"state":hashval(blocks.text_signature())}))
        return
    # Rigged files use the dynamic mesh writer or native material-only
    # transaction. Other typed writers do not have a complete rig audit.
    if bpy.data.armatures or bpy.data.actions:
        targets=([args["resources"][op["resource"]]["type"] for op in args.get("operations",[])]
                 if args["action"]=="apply" else
                 [args["resources"][k]["type"] for k in args.get("allowed",[])])
        if args["action"] in {"apply","block_extract","legacy_extract"}:
            need(targets and set(targets)=={"material"},"RIG_TYPED_MATERIAL_ONLY")
    policy = args.get("geometry_v1")
    if policy:
        import geometry_guard as guard
        if args["action"] == "exclusive_guard":
            # Capture only the immutable model under review. Keep topology/halo checks.
            policy["protected"] = guard.fingerprint(guard.signature(args["resources"],dynamic=args.get("dynamic_v1")))
        guard.verify(args["resources"], policy,args.get("dynamic_v1"))
    if args["action"]=="inspect" and bpy.data.texts:blocks.text_signature()
    if args["action"]=="inspect" and any(s["type"] in blocks.TYPES|{legacy.TYPE} for s in args["resources"].values()):blocks.model_signature()
    result=inspect(args["resources"])
    if args["action"]=="legacy_extract":
        need(args["allowed"] and all(args["resources"][k]["type"]==legacy.TYPE for k in args["allowed"]),"LEGACY_CURVE_SCOPE")
        masks={k:indices(args["resources"][k]["indices"]) for k in args["allowed"]}
        edited_data=[args["resources"][k]["data"] for k in masks]
        need(len(edited_data)==len(set(edited_data)),"LEGACY_CURVE_SINGLE_SCOPE_PER_PATCH")
        protected=legacy.masked_signature(args["resources"],masks)
        worker=args["worker"]
        need(hashlib.sha256(Path(worker).read_bytes()).hexdigest()==args["worker_sha256"],"WORKER_HASH")
        bpy.ops.wm.open_mainfile(filepath=worker,load_ui=False,use_scripts=False)
        need(not bpy.data.armatures and not bpy.data.actions and not bpy.data.libraries and not bpy.utils.blend_paths(absolute=False,packed=False,local=False),"LEGACY_CURVE_WORKER_DEPENDENCY")
        need(legacy.masked_signature(args["resources"],masks)==protected,"LEGACY_CURVE_OUTSIDE_SCOPE_CHANGE")
        edited=inspect(args["resources"])
        patch=[]
        for k,old in result.items():
            now=edited[k]
            if k not in masks:
                # Another disjoint selector on the same Curve has a changed
                # guard because it protects the edited points. Its own values
                # remain exact, and the full masked signature above is strict.
                spec=args["resources"][k]
                need((now["values"]==old["values"] if spec["type"]==legacy.TYPE and spec["data"] in edited_data else now==old),"LEGACY_CURVE_OUTSIDE_SCOPE_CHANGE");continue
            need(now["guard"]==old["guard"],"LEGACY_CURVE_DEPENDENCY_CHANGED")
            for i,v in old["values"].items():
                q=now["values"][i]
                if q!=v:patch.append({"resource":k,"index":int(i),"guard":old["guard"],"old":v,"value":q})
        need(patch,"NO_LEGACY_CURVE_CHANGE")
        Path(args["receipt"]).write_bytes(data({"state":patch}))
        return
    if args["action"]=="block_extract":
        need(args["allowed"] and all(args["resources"][k]["type"] in blocks.TYPES for k in args["allowed"]),"BLOCK_SCOPE")
        ops=[{"resource":k,"index":0} for k in args["allowed"]]
        excluded=[blocks.token(args["resources"][k]["type"],args["resources"][k]["data"]) for k in args["allowed"]]
        protected=blocks.model_signature(excluded)
        old_anchors={k:blocks.hair_anchors(blocks.lookup(args["resources"][k])) for k in args["allowed"] if args["resources"][k]["type"]=="hair_curves"}
        import os
        original=bpy.data.filepath
        worker=args["worker"]
        need(hashlib.sha256(Path(worker).read_bytes()).hexdigest()==args["worker_sha256"],"WORKER_HASH")
        bpy.ops.wm.open_mainfile(filepath=worker,load_ui=False,use_scripts=False)
        if bpy.data.armatures or bpy.data.actions:blocks.external_guard()
        else:need(not bpy.data.libraries and not bpy.utils.blend_paths(absolute=False,packed=False,local=False),"BLOCK_EXTERNAL_REFERENCE")
        need(blocks.model_signature(excluded)==protected,"BLOCK_OUTSIDE_SCOPE_CHANGE")
        edited=inspect(args["resources"])
        for k in result:
            if k in args["allowed"]:continue
            spec=args["resources"][k]
            a,b=result[k],edited[k]
            # An image changes the guard of every declared material depending
            # on it, without modifying that material's actual native data.
            if ((spec["type"] in blocks.TYPES and set(spec["dependencies"]).intersection(excluded)) or
                (spec["type"]==legacy.TYPE and legacy.material_dependencies(spec).intersection(excluded))):
                need(a["values"]==b["values"],"BLOCK_OUTSIDE_SCOPE_CHANGE")
            else:need(a==b,"BLOCK_OUTSIDE_SCOPE_CHANGE")
        patch=[]
        for k in args["allowed"]:
            a,b=result[k],edited[k]
            need(a["guard"]==b["guard"],"BLOCK_DEPENDENCY_CHANGED")
            if a["values"]==b["values"]:continue
            if k in old_anchors:need(blocks.hair_anchors(blocks.lookup(args["resources"][k]))<=old_anchors[k],"HAIR_NEW_UNVERIFIED_ROOT")
            patch.append({"resource":k,"index":0,"guard":a["guard"],"old":a["values"]["0"],"value":blocks.export(args["resources"][k])})
        need(patch,"NO_BLOCK_CHANGE")
        Path(args["receipt"]).write_bytes(data({"state":patch}))
        return
    if args["action"]=="exclusive_guard":
        Path(args["receipt"]).write_bytes(data({"protected":policy["protected"]}))
        return
    if args["action"]=="apply":
        has_blocks=any(args["resources"][op["resource"]]["type"] in blocks.TYPES for op in args["operations"])
        curve_masks={}
        for op in args["operations"]:
            k=op["resource"]
            if args["resources"][k]["type"]==legacy.TYPE:curve_masks.setdefault(k,[]).append(op["index"])
        if curve_masks:
            need(all(args["resources"][op["resource"]]["type"]==legacy.TYPE for op in args["operations"]),"MIXED_LEGACY_CURVE_PATCH_UNSUPPORTED")
            curve_immutable=legacy.masked_signature(args["resources"],curve_masks)
        hair_changed={}
        if args.get("comparison_base"):
            hair_changed=hair_rebase_vertices(args["comparison_base"], include_object_transforms=bool(curve_masks))
            if curve_masks:need(not hair_changed,"HAIR_GEOMETRY_REBASE_CONFLICT legacy Curve near-mesh proof unavailable")
        if has_blocks:
            excluded=[blocks.token(args["resources"][op["resource"]]["type"],args["resources"][op["resource"]]["data"]) for op in args["operations"]]
            atomic_immutable=blocks.model_signature(excluded)
        if policy:
            immutable = guard.signature(args["resources"], args["operations"])
        apply(args["resources"],args["operations"])
        if hair_changed:
            from adapters.dynamic_vertex_runner import hair_clearance
            for name,ids in hair_changed.items():
                try:
                    p=args.get("dynamic_v1")
                    need(p is not None and name in p["meshes"],"HAIR_GEOMETRY_REBASE_CONFLICT")
                    hair_clearance(bpy.data.meshes[name],ids,p)
                except ValueError as e:raise ValueError("HAIR_GEOMETRY_REBASE_CONFLICT") from e
        result=inspect(args["resources"])
        bpy.context.preferences.filepaths.save_version=0
        if policy or has_blocks or curve_masks:
            import tempfile, os
            dest = Path(args["output"]).resolve()
            with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
                tmp = str(Path(temp)/"checked.blend")
                bpy.ops.wm.save_as_mainfile(filepath=tmp, compress=True, relative_remap=False)
                bpy.ops.wm.open_mainfile(filepath=tmp, load_ui=False, use_scripts=False)
                if policy:
                    need(immutable == guard.signature(args["resources"], args["operations"]),
                         "UNEXPECTED_SAVED_CHANGE")
                if has_blocks:
                    need(atomic_immutable==blocks.model_signature(excluded),"BLOCK_SAVED_OUTSIDE_SCOPE_CHANGE")
                if curve_masks:
                    need(curve_immutable==legacy.masked_signature(args["resources"],curve_masks),"LEGACY_CURVE_SAVED_OUTSIDE_SCOPE_CHANGE")
                saved=inspect(args["resources"])
                need(saved == result, "SAVED_VALUES_CHANGED")
                if curve_masks:
                    for op in args["operations"]:
                        k,i=op["resource"],str(op["index"])
                        actual=saved[k]["values"][i]
                        legacy.validate_value(args["resources"][k],op["old"],actual)
                        need(actual!=op["old"],"LEGACY_CURVE_ROUNDED_NO_CHANGE")
                os.link(tmp, dest)
        else:
            bpy.ops.wm.save_as_mainfile(filepath=args["output"],compress=False,relative_remap=False)
    Path(args["receipt"]).write_bytes(data({"state":result}))
if __name__=="__main__":
    main()

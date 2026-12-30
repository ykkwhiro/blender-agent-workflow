"""Native Blender library exchange for existing local material/packed image IDs.
No arbitrary object or scene import; dependency closure is immutable and pinned.
"""
import base64, hashlib, json, re, tempfile
from pathlib import Path
from studio.api import data, need, sha

TYPES={"material","image","hair_curves","object"}
MAX_PAYLOAD=32*1024*1024
def token(typ,name): return typ+":"+name
def block_schema(spec):
    need(set(spec)=={"type","data","users","groups","dependencies","uv_groups"},"BLOCK_SELECTOR")
    need(type(spec["data"]) is str and spec["data"],"BLOCK_NAME")
    for field in ("users","dependencies","uv_groups"):
        q=spec[field];need(type(q) is list and q==sorted(set(q)) and all(type(x) is str and ":" in x for x in q),"BLOCK_"+field.upper())
    need(spec["users"],"BLOCK_USERS_REQUIRED")
    need(all(x.startswith("uv:") for x in spec["uv_groups"]),"BLOCK_UV_GROUP")
    need(all(x.startswith(("image:","node_group:","material:","Mesh:")) if spec["type"]=="object" else (x.startswith(("image:","node_group:","material:")) if spec["type"]=="hair_curves" else x.startswith(("image:","node_group:"))) for x in spec["dependencies"]),"BLOCK_DEPENDENCY_KIND")
    need(spec["type"]!="image" or not spec["dependencies"],"LEAF_BLOCK_DEPENDENCIES")

def payload(value):
    need(type(value) is dict and set(value)=={"format","blob","sha256","semantic"} and value["format"]=="blender-id-v1","BLOCK_PAYLOAD")
    need(all(type(value[k]) is str and re.fullmatch(r"[a-f0-9]{64}",value[k]) for k in ("sha256","semantic")),"BLOCK_HASH")
    need(type(value["blob"]) is str and len(value["blob"])<=4*((MAX_PAYLOAD+2)//3),"BLOCK_TOO_LARGE")
    raw=base64.b64decode(value["blob"],validate=True)
    need(len(raw)<=MAX_PAYLOAD and len(raw)>12 and raw.startswith((b"BLENDER",b"\x28\xb5\x2f\xfd",b"\x1f\x8b")) and sha(raw)==value["sha256"],"BLOCK_PAYLOAD_HASH")
    return raw

# Blender-only below.
def bpy_module():
    import bpy
    return bpy
def kind(id):
    bpy=bpy_module()
    if isinstance(id,bpy.types.Material):return "material"
    if isinstance(id,bpy.types.Image):return "image"
    if isinstance(id,bpy.types.Curves):return "hair_curves"
    if isinstance(id,bpy.types.Object):return "object"
    if isinstance(id,bpy.types.Mesh):return "mesh_data"
    if isinstance(id,bpy.types.NodeTree) and not id.is_embedded_data:return "node_group"
    return id.bl_rna.identifier
def ident(id):return token({"hair_curves":"Curves","object":"Object","mesh_data":"Mesh"}.get(kind(id),kind(id)),id.name)
def lookup(spec):
    b=bpy_module().data
    obj=getattr(b,{"material":"materials","image":"images","node_group":"node_groups","hair_curves":"hair_curves","object":"objects"}[spec["type"]]).get(spec["data"])
    need(obj is not None and obj.library is None and not obj.override_library,"BLOCK_LOCAL_ID_REQUIRED")
    return obj
def graph():
    b=bpy_module().data
    um=b.user_map(); deps={}
    for d,users in um.items():
        for u in users: deps.setdefault(u,set()).add(d)
    return um,deps
def closure(obj,deps):
    seen=set();todo=list(deps.get(obj,()))
    while todo:
        d=todo.pop()
        if d in seen:continue
        need((kind(d)=="image" or (kind(d)=="node_group" and d.bl_idname=="ShaderNodeTree") or (kind(obj) in ("hair_curves","object","mesh_data") and kind(d)=="material") or (kind(obj)=="object" and kind(d)=="mesh_data")) and d.library is None and not d.override_library,"BLOCK_EXTERNAL_OR_UNSUPPORTED_DEPENDENCY "+ident(d))
        seen.add(d);todo.extend(deps.get(d,()))
    return seen

# Serialize RNA values generically; preserve actual native data by library swap,
# not by reconstructing individual node types. The semantic signature is strict
# for editable node configuration, sockets, ramps, mapping, links and group interface.
_SKIP={"rna_type","id_data","original","users","library","library_weak_reference","override_library","preview","asset_data","is_embedded_data","is_evaluated","is_runtime_data","is_missing","session_uid","name_full","dimensions","select","show_options","show_preview","show_texture","location_absolute","is_registered_node_type","is_valid","is_linked","is_unavailable","is_multi_input","is_output","is_inactive","is_muted","is_readonly","internal_links","parent","node","links","nodes","inputs","outputs","interface","animation_data"}
def primitive(x):
    if x is None or isinstance(x,(str,int,float,bool)):return x
    if isinstance(x,set):return sorted(x)
    if hasattr(x,"__iter__") or hasattr(x,"__len__"):return [primitive(a) for a in x]
    raise ValueError("UNSUPPORTED_RNA_VALUE "+type(x).__name__)
def rna(obj,depth=0,skip=()):
    bpy=bpy_module()
    if obj is None:return None
    need(depth<10,"RNA_RECURSION")
    result={}
    for p in obj.bl_rna.properties:
        k=p.identifier
        if k in _SKIP or k in skip or k.startswith("bl_") or k.startswith("is_"):continue
        # Dynamic UI/computed readonly fields are excluded; nested configuration
        # pointers and sequences are collected even if the pointer is readonly.
        if p.is_readonly and p.type not in ("POINTER","COLLECTION"):continue
        val=getattr(obj,k)
        if p.type=="POINTER":
            if isinstance(val,bpy.types.ID):result[k]=ident(val)
            elif val is not None:result[k]=rna(val,depth+1)
            else:result[k]=None
        elif p.type=="COLLECTION":
            result[k]=[rna(x,depth+1) if hasattr(x,"bl_rna") else primitive(x) for x in val]
        else:result[k]=primitive(val)
    # custom node/ID properties may affect shaders
    if hasattr(obj,"keys"):
        try:
            def custom(x):
                if hasattr(x,"to_dict"):return {k:custom(v) for k,v in x.to_dict().items()}
                if hasattr(x,"to_list"):return [custom(v) for v in x.to_list()]
                if isinstance(x,bpy.types.ID):return ident(x)
                return primitive(x)
            result["custom"]={k:custom(obj[k]) for k in obj.keys()}
        except TypeError:pass # RNA without ID properties
    return result
def tree(t):
    need(t is not None and (t.animation_data is None or t.bl_idname=="GeometryNodeTree"),"ANIMATED_SHADER_UNSUPPORTED")
    need(t.bl_idname in ("ShaderNodeTree","GeometryNodeTree"),"NOT_SUPPORTED_TREE")
    nodes=[]
    for n in t.nodes:
        need(n.bl_idname!="ShaderNodeScript","SCRIPT_SHADER_UNSUPPORTED")
        nodes.append([n.name,n.bl_idname,n.parent.name if n.parent else None,rna(n),
                      [[s.identifier,s.bl_idname,rna(s)] for s in n.inputs],
                      [[s.identifier,s.bl_idname,rna(s)] for s in n.outputs]])
    links=sorted([l.from_node.name,l.from_socket.identifier,l.to_node.name,l.to_socket.identifier,int(getattr(l,"multi_input_sort_id",0)),bool(l.is_muted)] for l in t.links)
    a=t.animation_data
    anim=None
    if a:
        need(a.action is None and not a.nla_tracks,"ANIMATED_GROUP_ACTION_UNSUPPORTED")
        anim=[[f.data_path,f.array_index,f.driver.type,f.driver.expression,
               [[v.name,v.type,[[ident(x.id) if x.id else None,x.data_path,x.bone_target] for x in v.targets]] for v in f.driver.variables]]
              for f in a.drivers]
    return [sorted(nodes,key=lambda n:n[0]),links,[rna(x) for x in t.interface.items_tree],anim]
def semantic(obj):
    k=kind(obj)
    need(obj.library is None and not obj.override_library and (getattr(obj,"animation_data",None) is None or (k=="node_group" and obj.bl_idname=="GeometryNodeTree")),"BLOCK_LINKED_ANIMATED")
    if k=="image":
        need(obj.source=="FILE" and obj.packed_file and len(obj.packed_files)==1 and not obj.is_dirty and obj.type=="IMAGE","PACKED_SINGLE_IMAGE_REQUIRED")
        return sha(data([sha(obj.packed_file.data),list(obj.size),obj.alpha_mode,obj.colorspace_settings.name,obj.use_fake_user,obj.is_float,obj.file_format]))
    if k=="mesh_data":
        from adapters.mesh_text_runner import array,attrs,fingerprint,typed
        need(obj.shape_keys is None and not obj.animation_data,"OBJECT_MESH_SHAPE_DEPENDENCY_UNSUPPORTED")
        return sha(data([typed.mesh_guard(obj)|{"users":[]},fingerprint(array(obj.vertices)),attrs(obj,["position"]),
                         [(p.material_index,p.use_smooth) for p in obj.polygons],
                         [m.name if m else None for m in obj.materials]]))
    if k=="object":
        need(obj.type in ("EMPTY","MESH") and not obj.parent and not obj.children and not obj.constraints and not obj.modifiers and obj.instance_type=="NONE","OBJECT_NATIVE_INDEPENDENT_ONLY")
        need(obj.type!="MESH" or (obj.data and obj.data.shape_keys is None and not obj.data.animation_data),"OBJECT_MESH_DEPENDENCY_UNSUPPORTED")
        need(not obj.field or obj.field.type=="NONE","OBJECT_FORCE_FIELD_UNSUPPORTED")
        return sha(data([[obj.type,obj.data.name if obj.data else None,[(s.link,s.material.name if s.material else None) for s in obj.material_slots]],[list(obj.location),obj.rotation_mode,list(obj.rotation_euler),list(obj.rotation_quaternion),list(obj.rotation_axis_angle),list(obj.scale),list(obj.delta_location),list(obj.delta_rotation_euler),list(obj.delta_rotation_quaternion),list(obj.delta_scale),obj.empty_display_type,obj.empty_display_size,obj.hide_render,obj.hide_viewport,obj.hide_select,obj.show_name,obj.show_axis,obj.show_in_front,list(obj.color),list(obj.lock_location),list(obj.lock_rotation),list(obj.lock_scale),{k:primitive(obj[k]) for k in obj.keys()}], [list(r) for r in obj.matrix_world]]))
    if k=="hair_curves":
        from adapters.mesh_text_runner import array,attrs,fingerprint,typed
        import numpy as np
        need(obj.surface is None and not obj.surface_uv_map,"HAIR_SURFACE_ATTACHMENT_UNSUPPORTED")
        need(all(not o.modifiers and not o.constraints and not o.animation_data for o in bpy_module().data.objects if o.data==obj),"HAIR_USER_DEPENDENCY_UNSUPPORTED")
        off=array(obj.curve_offset_data,"value",1,"i").ravel()
        p=array(obj.attributes["position"].data,"vector")
        need(len(off)==len(obj.curves)+1 and len(off)>1 and off[0]==0 and off[-1]==len(p) and np.all(np.diff(off)>=2) and np.all(np.isfinite(p)),"HAIR_INVALID_GEOMETRY")
        if "radius" in obj.attributes:
            r=array(obj.attributes["radius"].data,"value",1)
            need(np.isfinite(r).all() and (r>=0).all(),"HAIR_RADIUS_INVALID")
        return sha(data([obj.use_fake_user,len(obj.points),len(obj.curves),fingerprint(off),attrs(obj),
                         [x.name if x else None for x in obj.materials]]))
    if k=="material":
        return sha(data([rna(obj,skip=("node_tree","name")),tree(obj.node_tree) if obj.use_nodes else None]))
    if k=="node_group":
        return sha(data([rna(obj,skip=("name",)),tree(obj)]))
    raise ValueError("UNSUPPORTED_BLOCK")
def uv_dependencies(obj,um,deps):
    """Conservatively lock every UV layer on the mesh using this image.
    An image shared through nested shader groups is traced to all its users.
    """
    bpy=bpy_module()
    images=({obj} if kind(obj)=="image" else {d for d in closure(obj,deps) if kind(d)=="image"})
    result={}
    for image in images:
        seen=set();todo=list(um.get(image,()))
        while todo:
            u=todo.pop()
            if u in seen:continue
            seen.add(u)
            if isinstance(u,bpy.types.Mesh):
                result["uv:"+u.name]=u
            elif isinstance(u,bpy.types.Curves) and u.surface and isinstance(u.surface.data,bpy.types.Mesh):
                result["uv:"+u.surface.data.name]=u.surface.data
            elif isinstance(u,bpy.types.Object) and isinstance(u.data,bpy.types.Mesh):
                result["uv:"+u.data.name]=u.data
            else:todo.extend(um.get(u,()))
    return result

def mesh_material_state(mesh,*,bindings=False):
    """Actual source and evaluated material dependencies of all Mesh users.
    Object overrides and modifier-produced face materials are both required.
    Retain default slots conservatively. The evaluated snapshot is not a
    production edit; every temporary Mesh is cleared even on failure.
    """
    bpy=bpy_module();materials=set();rows=[]
    def add(mat):
        if mat is None:return None
        original=mat.original if mat.is_evaluated else mat
        need(original is not None and isinstance(original,bpy.types.Material)
             and bpy.data.materials.get(original.name)==original,"EVALUATED_MATERIAL_ID_UNVERIFIED")
        materials.add(original);return original.name
    default=[add(m) for m in mesh.materials]
    dg=None
    for o in sorted((o for o in bpy.data.objects if o.data==mesh),key=lambda o:o.name):
        slots=[(slot.link,add(slot.material)) for slot in o.material_slots]
        row=[o.name,slots]
        if o.modifiers:
            if dg is None:
                bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get()
            ev=o.evaluated_get(dg)
            try:
                temp=ev.to_mesh();need(temp is not None,"EVALUATED_MATERIAL_MESH_UNAVAILABLE")
                evaluated=[add(m) for m in temp.materials]
                effective=[(slot.link,add(slot.material)) for slot in ev.material_slots]
                # A named Set Material input may be conditional and not appear
                # in the current evaluated face set. Include explicit Material
                # IDs in actual modifier node trees (including nested groups).
                # Unresolved external assignment is not supplied as an editable ID.
                group_sets={}
                for mod in o.modifiers:
                    if mod.type!="NODES" or not mod.node_group:continue
                    seen=set();todo=[mod.node_group]
                    while todo:
                        group=todo.pop()
                        if group in seen:continue
                        seen.add(group)
                        for n in group.nodes:
                            if n.type=="GROUP" and n.node_tree:todo.append(n.node_tree)
                            for socket in n.inputs:
                                val=getattr(socket,"default_value",None)
                                if isinstance(val,bpy.types.Material):add(val)
                    for key in mod.keys():
                        val=mod[key]
                        if isinstance(val,bpy.types.Material):add(val)
                    group_sets[mod.name]=seen
                if bindings:
                    # Modifier identity/actual face assignment are part of
                    # the rebase dependency. GN group semantics is pinned,
                    # not merely its name. Unsupported RNA fails closed.
                    mods=[]
                    for mod in o.modifiers:
                        groups=group_sets.get(mod.name,set())
                        mods.append([mod.name,mod.type,rna(mod),[(ident(g),semantic(g)) for g in sorted(groups,key=ident)]])
                    row += [mods,evaluated,effective,[p.material_index for p in temp.polygons]]
            finally:ev.to_mesh_clear()
        if bindings:rows.append(row)
    return sorted(materials,key=ident),[default,rows] if bindings else None

def mesh_materials(mesh):
    return mesh_material_state(mesh)[0]

def coordinate_attributes(mesh):
    """Actual image-vector ancestry, not every Attribute shader node.
    Unknown group ancestry conservatively protects all FLOAT_COLOR attributes.
    """
    names=set();unknown=False
    materials=[m for m in mesh_materials(mesh) if m.use_nodes]
    # Follow each actual shader tree and nested ShaderNodeTree independently.
    # Cross-group sockets are deliberately conservative when an image's
    # Vector ancestry depends on them; a group used only for ordinary color
    # does not by itself protect the entire mesh's color attributes.
    trees=[m.node_tree for m in materials];seen_trees=set()
    while trees:
        tree=trees.pop()
        if tree is None or tree in seen_trees:continue
        seen_trees.add(tree)
        for node in tree.nodes:
            if node.type=="GROUP" and node.node_tree and node.node_tree.bl_idname=="ShaderNodeTree":trees.append(node.node_tree)
            if node.type!="TEX_IMAGE" or not node.image:continue
            todo=[l.from_node for l in node.inputs["Vector"].links];seen=set()
            while todo:
                n=todo.pop()
                if n in seen:continue
                seen.add(n)
                if n.type in ("ATTRIBUTE","VERTEX_COLOR"):
                    name=n.attribute_name if n.type=="ATTRIBUTE" else n.layer_name
                    if name:names.add(name)
                    else:unknown=True # active/unspecified color attribute
                if n.type in ("GROUP","GROUP_INPUT"):unknown=True
                todo.extend(l.from_node for s in n.inputs for l in s.links)
    bpy=bpy_module()
    for g in bpy.data.node_groups:
        if g.bl_idname!="GeometryNodeTree":continue
        for n in g.nodes:
            if n.bl_idname=="GeometryNodeInputNamedAttribute":
                s=n.inputs.get("Name")
                if s and not s.is_linked:names.add(s.default_value)
                else:unknown=True
    if unknown:names.update(a.name for a in mesh.color_attributes if a.data_type=="FLOAT_COLOR")
    return names

def uv_fingerprint(obj,um,deps):
    from adapters.mesh_text_runner import array,fingerprint,typed
    meshes=uv_dependencies(obj,um,deps)
    return {k:[typed.hashval(typed.mesh_guard(m)),{a.name:fingerprint(array(a.data,"uv",2)) for a in m.uv_layers}]
            for k,m in sorted(meshes.items())}

def state(spec,um=None,deps=None):
    if um is None:um,deps=graph()
    obj=lookup(spec); users=sorted(ident(x) for x in um.get(obj,()))
    ds=closure(obj,deps); ids=sorted(ident(x) for x in ds)
    need(users==spec["users"],"BLOCK_USER_CHANGED "+ident(obj))
    need(ids==spec["dependencies"],"BLOCK_DEPENDENCY_CHANGED "+ident(obj))
    uv=uv_fingerprint(obj,um,deps)
    need(sorted(uv)==spec["uv_groups"],"BLOCK_UV_GROUP_CHANGED "+ident(obj))
    guard=[users,[(ident(d),semantic(d)) for d in sorted(ds,key=ident)],uv]
    if bpy_module().data.armatures or bpy_module().data.actions:
        from adapters import rig_protection
        need(spec["type"]=="material","RIG_TYPED_MATERIAL_ONLY")
        guard += [rig_protection.signature(um),external_guard()]
    if bpy_module().data.texts:guard.append(text_signature())
    return {"guard":sha(data(guard)),"values":{"0":semantic(obj)}}
def audit_blocks(exclude=()):
    b=bpy_module().data;um,deps=graph();excluded=set(exclude)
    out={}
    for obj in [*b.materials,*b.images,*b.node_groups]:
        key=ident(obj)
        if key in excluded: continue
        out[key]=[semantic(obj),sorted(ident(x) for x in um.get(obj,())),sorted(ident(x) for x in deps.get(obj,()))]
    return out
def hair_anchors(obj):
    """No new attachment is guessed. Exact existing first-two-point anchors
    may be reused or deleted; unknown new/moved roots require whole review."""
    from adapters.mesh_text_runner import array
    import numpy as np
    off=array(obj.curve_offset_data,"value",1,"i").ravel()
    p=array(obj.attributes["position"].data,"vector")
    need(len(off)>1 and np.all(np.diff(off)>=2),"HAIR_ANCHORS")
    return {p[i:i+2].tobytes() for i in off[:-1]}

def export(spec):
    bpy=bpy_module();obj=lookup(spec); s=state(spec)
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)/"block.blend"
        bpy.data.libraries.write(str(p),{obj},path_remap="NONE",fake_user=False,compress=True)
        raw=p.read_bytes()
    value={"format":"blender-id-v1","blob":base64.b64encode(raw).decode(),"sha256":sha(raw),"semantic":s["values"]["0"]}
    payload(value)
    return value
def replace(spec,value):
    bpy=bpy_module();b=bpy.data;old=lookup(spec); before=state(spec); um,ds=graph()
    anchors=hair_anchors(old) if spec["type"]=="hair_curves" else None
    originals={ident(x):x for x in closure(old,ds)}
    goal_deps=set(originals)
    old_ids=set(um)|set(ds)
    # capture all IDs (user_map includes orphan IDs in Blender 4.3)
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)/"block.blend";p.write_bytes(payload(value))
        collection={"material":"materials","image":"images","hair_curves":"hair_curves","object":"objects"}[spec["type"]]
        with b.libraries.load(str(p),link=False,relative=False) as (src,dst):
            need(spec["data"] in getattr(src,collection),"BLOCK_MISSING")
            setattr(dst,collection,[spec["data"]])
        new=getattr(dst,collection)[0]
        need(new is not None and new!=old and new.library is None,"BLOCK_APPEND_FAILED")
        um2,ds2=graph()
        added=(set(um2)|set(ds2))-old_ids
        need(new in added,"BLOCK_NO_NEW_ID")
        added.remove(new)
        libraries={d for d in added if kind(d)=="Library"}
        need(all(not um2.get(d) for d in libraries),"LINKED_LIBRARY_USERS")
        added-=libraries
        imported=closure(new,ds2)
        need(added.issubset(imported),"EXTRANEOUS_IMPORTED_ID "+str([ident(x) for x in added-imported]))
        # Native append can suffix names; match only exact pre-existing logical
        # dependencies declared in configuration, then remap them to latest IDs.
        aliases={}
        for d in imported:
            exact=ident(d)
            matches=[k for k in goal_deps if exact==k or
                     re.fullmatch(re.escape(k)+r"\.\d{3,}",exact)]
            need(len(matches)==1,"UNDECLARED_OR_AMBIGUOUS_IMPORT "+exact)
            aliases[d]=matches[0]
        need(set(aliases.values())==goal_deps and len(aliases)==len(goal_deps),"DEPENDENCY_CLOSURE_CHANGED")
        # Native references to already-existing IDs are safe, but dependencies
        # cloned by append must have identical content. Normalize names of clones
        # by temporarily remapping links to canonical originals, leaf first.
        for d,k in sorted(aliases.items(),key=lambda item:len(closure(item[0],ds2))):
            target=originals[k]
            if d==target:continue
            need(semantic(d)==semantic(target),"DEPENDENCY_CONTENT_CHANGED "+k)
            d.user_remap(target)
        if added or libraries:b.batch_remove(ids=added|libraries)
        um3,ds3=graph()
        need(sorted(ident(x) for x in closure(new,ds3))==spec["dependencies"],"IMPORTED_DEPENDENCY_WRONG")
        # Copy the native appended ID once locally to discard Blender's weak
        # append-origin metadata (the disposable library path must not remain).
        if new.library_weak_reference:
            local=new.copy()
            need(not local.library_weak_reference,"BLOCK_WEAK_LIBRARY_REFERENCE")
            b.batch_remove(ids=[new]);new=local
        if anchors is not None:need(hair_anchors(new)<=anchors,"HAIR_NEW_UNVERIFIED_ROOT: whole_blend required")
        # Material slots/images shared by existing users are remapped globally;
        # no new users or assignment changes are accepted.
        old.user_remap(new)
        b.batch_remove(ids=[old])
        new.name=spec["data"]
        bpy.context.view_layer.update()
        need(state(spec)["values"]["0"]==value["semantic"],"BLOCK_SEMANTIC_MISMATCH")
    return new

def external_guard():
    """Weak local append provenance is metadata, not a linked dependency.
    Blender 4.3 enumerates one path per weak reference. Require an exact
    multiset match -- any additional genuine reference is rejected.
    Preserve identity and the original path in the immutable signature.
    """
    from collections import Counter
    bpy=bpy_module();b=bpy.data
    need(not b.libraries,"BLOCK_EXTERNAL_REFERENCE")
    paths=bpy.utils.blend_paths(absolute=False,packed=False,local=False)
    um,_=graph()
    weak=[]
    for x in um:
        w=x.library_weak_reference
        if w:
            need(x.library is None and not x.override_library and x.bl_rna.identifier in {"Armature","GeometryNodeTree"},"BLOCK_WEAK_REFERENCE_KIND")
            weak.append([ident(x),w.filepath,w.id_name])
    need(Counter(paths)==Counter(v[1] for v in weak),"BLOCK_EXTERNAL_REFERENCE")
    return sorted(weak)

def text_signature():
    """Only embedded local Text. Never import, execute, reload or resolve paths.

    Hash the ordered RNA lines without trimming or Unicode normalization.
    A final newline is an extra empty line. Editor cursor/selection, dirty
    state and session identifiers are not persistent content.
    """
    out={}
    for t in bpy_module().data.texts:
        need(t.library is None and not t.override_library and not t.library_weak_reference
             and not t.is_missing and not t.is_runtime_data and not t.asset_data
             and t.is_in_memory and not t.filepath and not t.keys(),
             "BLOCK_UNSUPPORTED_TEXT")
        need(t.name not in out,"BLOCK_DUPLICATE_TEXT")
        out[t.name]=sha(data([[line.body for line in t.lines], t.use_module,
                              t.use_fake_user, t.use_extra_user, t.indentation,
                              t.is_in_memory, t.filepath]))
    return out

def model_signature(exclude=()):
    """Immutable data audit independent of a project's vertex adapter.
    Exhaustive native ID graph plus supported geometry/attributes and RNA
    properties. Unknown ID classes fail closed instead of claiming coverage.
    """
    import numpy as np
    from adapters.mesh_text_runner import audit, fingerprint, array, attrs, typed
    b=bpy_module().data
    um,dep=graph()
    allowed={"Text","Object","Material","Curves","WorkSpace","Screen","Image","GeometryNodeTree","ShaderNodeTree","Key","WindowManager","Scene","World","Curve","Mesh","Camera","AreaLight","PointLight","SunLight","SpotLight","Collection"}
    rigged=any(x.bl_rna.identifier in {"Action","Armature"} for x in um)
    if rigged:allowed.update(("Action","Armature"))
    need(all(x.bl_rna.identifier in allowed for x in um),"BLOCK_UNSUPPORTED_MODEL_ID "+str(sorted({x.bl_rna.identifier for x in um}-allowed)))
    weak=external_guard() if rigged else []
    if not rigged:need(not b.libraries and not bpy_module().utils.blend_paths(absolute=False,packed=False,local=False),"BLOCK_EXTERNAL_REFERENCE")
    excluded_hairs={x.split(":",1)[1] for x in exclude if x.startswith("hair_curves:")}
    excluded_objects={x.split(":",1)[1] for x in exclude if x.startswith("object:")}
    meshes={}
    for m in b.meshes:
        keys=typed.shape_chain(m)
        a=audit(m,keys,exclude_hairs=excluded_hairs,exclude_objects=excluded_objects);a.pop("materials");a.pop("images")
        meshes[m.name]={"audit":a,"topology":typed.mesh_guard(m),"xyz":fingerprint(array(m.vertices)),
                        "keys":{k.name:fingerprint(array(k.data)) for k in keys},
                        "face_slots":[(p.material_index,p.use_smooth) for p in m.polygons],
                        "slots":[x.name if x else None for x in m.materials]}
    legacy_curves={}
    for c in b.curves:
        legacy_curves[c.name]={"settings":rna(c,skip=("splines","materials","shape_keys")),
                              "splines":[rna(x) for x in c.splines],
                              "keys":None if not c.shape_keys else [[k.name,k.relative_key.name,[rna(v) for v in k.data]] for k in c.shape_keys.key_blocks],
                              "slots":[x.name if x else None for x in c.materials]}
    # Curves with hair geometry and other dedicated data use explicit buffers.
    hairs={c.name:[typed.users(c),fingerprint(array(c.curve_offset_data,"value",1,"i")),attrs(c),
                   [x.name if x else None for x in c.materials],c.surface.name if c.surface else None,c.surface_uv_map]
           for c in b.hair_curves if c.name not in excluded_hairs}
    objects={o.name:[o.type,o.data.name if o.data else None,o.parent.name if o.parent else None,
                     [list(r) for r in o.matrix_world],o.hide_render,o.hide_viewport,
                     [(s.link,s.material.name if s.material else None) for s in o.material_slots],
                     sorted(c.name for c in o.users_collection),
                     [[m.name,m.type,rna(m)] for m in o.modifiers],
                     [[c.name,c.type,rna(c)] for c in o.constraints]]
             for o in b.objects if o.name not in excluded_objects}
    # Scene/camera/light metadata retained; UI workspaces/screens are graph-only.
    from adapters import rig_protection
    rig = rig_protection.signature(um) if rigged else None
    return {"texts":text_signature(),**({"rig":rig,"weak":weak} if rigged else {}),"blocks":audit_blocks(exclude),
            "graph":sorted([ident(o),sorted(ident(x) for x in users)] for o,users in um.items()),
            "meshes":meshes,"curves":legacy_curves,"hairs":hairs,"objects":objects,
            "lights":{x.name:rna(x,skip=("name",)) for x in b.lights},
            "cameras":{x.name:rna(x,skip=("name",)) for x in b.cameras},
            "worlds":{x.name:[rna(x,skip=("name","node_tree")),tree(x.node_tree) if x.use_nodes else None] for x in b.worlds},
            "scenes":{x.name:[x.camera.name if x.camera else None,x.world.name if x.world else None,
                             x.frame_current,x.frame_start,x.frame_end,x.render.engine,
                             x.render.resolution_x,x.render.resolution_y,x.render.resolution_percentage,
                             x.render.fps,x.render.film_transparent,x.render.pixel_aspect_x,x.render.pixel_aspect_y,
                             x.view_settings.view_transform,x.view_settings.look,x.view_settings.exposure,x.view_settings.gamma]
                       for x in b.scenes}}

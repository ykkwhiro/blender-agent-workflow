"""Read-only semantic protection of Blender 4.3 legacy armatures/animation.

This adapter is deliberately limited: rig/animation modifications are never
typed operations. Unrecognized animation/constraint/driver forms fail closed.
"""
import ast
from studio.api import need, sha, data
from adapters import blender_blocks as blocks

def fields(obj, omit=(), extra=()):
    """RNA scalar settings plus explicit readonly fields, never follow cycles."""
    import bpy
    out={}
    for p in obj.bl_rna.properties:
        k=p.identifier
        if k in omit or k in {"rna_type","id_data","original","users","library","library_weak_reference","override_library","preview","asset_data","session_uid","name_full","tag","is_runtime_data"}:continue
        if p.is_readonly and k not in extra:continue
        v=getattr(obj,k)
        if p.type=="POINTER":
            if isinstance(v,bpy.types.ID):out[k]=blocks.ident(v)
            elif v is None:out[k]=None
            else:raise ValueError("RIG_UNKNOWN_POINTER "+obj.bl_rna.identifier+"."+k)
        elif p.type=="COLLECTION":
            raise ValueError("RIG_UNKNOWN_COLLECTION "+obj.bl_rna.identifier+"."+k)
        else:out[k]=blocks.primitive(v)
    return out

def custom(obj):
    import bpy
    def val(x):
        if isinstance(x,bpy.types.ID):return blocks.ident(x)
        if hasattr(x,"to_dict"):return {k:val(v) for k,v in x.to_dict().items()}
        if hasattr(x,"to_list"):return [val(v) for v in x.to_list()]
        return blocks.primitive(x)
    return {k:val(obj[k]) for k in obj.keys()} if hasattr(obj,"keys") else {}

def expression(d):
    need(d.type in {"AVERAGE","SUM","MIN","MAX","SCRIPTED"} and not d.use_self,"RIG_DRIVER_TYPE")
    if d.type!="SCRIPTED":return
    # Pure arithmetic subset: no attributes, subscripts, Python namespace,
    # context, external calls, self, evaluation of arbitrary code or strings.
    functions={"abs","min","max","pow","sqrt","sin","cos","tan"}
    variables={v.name for v in d.variables}
    need(variables.isdisjoint(functions),"RIG_DRIVER_NAME")
    try:e=ast.parse(d.expression,mode="eval")
    except SyntaxError as err:raise ValueError("RIG_DRIVER_SYNTAX") from err
    need(len(list(ast.walk(e)))<=256,"RIG_DRIVER_COMPLEXITY")
    for n in ast.walk(e):
        if isinstance(n,ast.Call):
            need(isinstance(n.func,ast.Name) and n.func.id in functions and not n.keywords,"RIG_DRIVER_CALL")
        elif isinstance(n,ast.Name):need(n.id in variables|functions,"RIG_DRIVER_NAME")
        elif isinstance(n,ast.Constant):need(type(n.value) in (int,float),"RIG_DRIVER_CONSTANT")
        else:need(isinstance(n,(ast.Expression,ast.Load,ast.BinOp,ast.UnaryOp,ast.Add,ast.Sub,ast.Mult,ast.Div,ast.Pow,ast.UAdd,ast.USub,ast.Mod)),"RIG_DRIVER_AST")

def driver(d):
    expression(d)
    out=[]
    for v in d.variables:
        need(v.type in {"TRANSFORMS","SINGLE_PROP"} and len(v.targets)==1,"RIG_DRIVER_VARIABLE")
        t=v.targets[0]
        need(t.id is not None and t.id.library is None and t.id_type=="OBJECT","RIG_DRIVER_TARGET")
        if v.type=="TRANSFORMS":
            need(t.id.type=="ARMATURE" and t.bone_target in t.id.pose.bones,"RIG_DRIVER_BONE")
        else:
            # Only local pose channels/custom scalar properties, never an
            # arbitrary context or a mutable mesh/material channel.
            import re
            need(re.fullmatch(r'pose\.bones\["[^"]+"\]\.(?:rotation_quaternion|rotation_euler|location|scale)(?:\[\d\])?|\["[^"]+"\]',t.data_path),"RIG_DRIVER_PATH")
            try:t.id.path_resolve(t.data_path)
            except Exception as e:raise ValueError("RIG_DRIVER_PATH_UNRESOLVED") from e
        out.append([v.name,v.type,fields(t)])
    return [fields(d,("variables","is_valid")),out]

def curve(f, driven=False):
    mods=[]
    for m in f.modifiers:
        need(m.type=="GENERATOR","RIG_FCURVE_MODIFIER")
        mods.append(fields(m,extra=("type",)))
    need(not f.sampled_points,"RIG_SAMPLED_FCURVE")
    need(bool(f.driver)==driven,"RIG_FCURVE_KIND")
    return [fields(f,("driver","group","sampled_points","keyframe_points","modifiers","is_valid")),
            f.group.name if f.group else None,
            [fields(k) for k in f.keyframe_points],mods,driver(f.driver) if driven else None]

def action(a):
    need(not hasattr(a,"layers") and not hasattr(a,"slots"),"RIG_LAYERED_ACTION")
    need(not a.asset_data,"RIG_ACTION_ASSET")
    return [fields(a,("pose_markers","fcurves","groups")),custom(a),
            [curve(f) for f in a.fcurves],
            [[fields(g,("channels","colors")),blocks.rna(g.colors)] for g in a.groups],
            [fields(p) for p in a.pose_markers]]

def anim(a):
    need(not a.use_tweak_mode and a.action_tweak_storage is None,"RIG_NLA_TWEAK")
    tracks=[]
    for t in a.nla_tracks:
        strips=[]
        for s in t.strips:
            need(s.type=="CLIP" and s.action and not s.strips and not s.modifiers and not s.fcurves and not s.use_animated_time and not s.use_animated_influence,"RIG_NLA_STRIP")
            strips.append(fields(s,("strips","modifiers","fcurves"),("type",)))
        tracks.append([fields(t,("strips",)),strips])
    return [fields(a,("nla_tracks","drivers")),tracks,[curve(f,True) for f in a.drivers]]

def bone(b):
    omit=("parent","children","collections","color","bbone_custom_handle_start","bbone_custom_handle_end")
    return [fields(b,omit,("use_connect","matrix_local","head_local","tail_local","length")),
            b.parent.name if b.parent else None,sorted(c.name for c in b.collections),
            b.bbone_custom_handle_start.name if b.bbone_custom_handle_start else None,
            b.bbone_custom_handle_end.name if b.bbone_custom_handle_end else None,
            blocks.rna(b.color),custom(b)]

def armature(a):
    need(not a.is_editmode and not a.asset_data,"RIG_EDIT_MODE_OR_ASSET")
    return [fields(a,("animation_data","bones","edit_bones","collections","collections_all")),
            custom(a),[bone(b) for b in a.bones],
            [[fields(c,("bones","children","parent"),("index","is_visible","is_solo")),
              c.parent.name if c.parent else None,sorted(b.name for b in c.bones),custom(c)] for c in a.collections_all]]

def pose(o):
    p=o.pose
    need(p.ik_solver=="LEGACY","RIG_IK_SOLVER")
    rows=[]
    for b in p.bones:
        need(not b.constraints and not b.motion_path and not b.custom_shape and not b.custom_shape_transform,"RIG_POSE_CONSTRAINT_OR_PATH")
        rows.append([fields(b,("constraints","motion_path","bone","parent","child","bbone_custom_handle_start","bbone_custom_handle_end","custom_shape_transform","color","matrix","matrix_basis")),
                     b.bone.name,b.parent.name if b.parent else None,b.custom_shape_transform.name if b.custom_shape_transform else None,
                     blocks.rna(b.color),custom(b)])
    return [fields(p,("bones","ik_param","animation_visualization")),rows]

def signature(um):
    import bpy
    need(bpy.app.version[:2]==(4,3),"RIG_UNVERIFIED_BLENDER_VERSION")
    b=bpy.data
    ids=set(um)
    # Embedded IDs may not appear in user_map.
    ids.update(m.node_tree for m in list(b.materials)+list(b.worlds) if m.node_tree)
    ids.update(s.node_tree for s in b.scenes if s.node_tree)
    animation={}
    for x in ids:
        a=getattr(x,"animation_data",None)
        if a:
            need(x.bl_rna.identifier in {"Object","Key","Armature","GeometryNodeTree"},"RIG_ANIMATED_ID_UNSUPPORTED")
            animation[blocks.ident(x)]=anim(a)
    # No simulations, cached geometry, arbitrary node groups or unreviewed
    # evaluation domains in the initial rigged adapter.
    known_nodes={"FunctionNodeBooleanMath","FunctionNodeCompare","GeometryNodeInputIndex",
                 "GeometryNodeInputNamedAttribute","GeometryNodeRemoveAttribute",
                 "GeometryNodeSetPosition","GeometryNodeSetShadeSmooth",
                 "NodeGroupInput","NodeGroupOutput","ShaderNodeVectorMath"}
    for g in b.node_groups:
        if g.bl_idname=="GeometryNodeTree":
            need(all(n.bl_idname in known_nodes for n in g.nodes),"RIG_GEOMETRY_NODE_UNSUPPORTED")
    # Entire skin/shape metadata is protected, not merely the current edit's
    # local halo. A whole-model change to a remote weight or shape-key
    # structure must invalidate all old typed plans before any write.
    from adapters import blender_delta_runner as typed
    mesh_skin={}
    for m in b.meshes:
        shape=typed.shape_chain(m)
        mesh_skin[m.name]=[
            typed.hashval(typed.mesh_guard(m)),
            sha(data([[(g.group,g.weight) for g in v.groups] for v in m.vertices])),
            None if not m.shape_keys else [
                m.shape_keys.use_relative,m.shape_keys.eval_time,custom(m.shape_keys),
                [[k.name,k.relative_key.name,k.vertex_group,k.value,k.mute,
                  k.slider_min,k.slider_max,k.interpolation,k.frame] for k in shape]
            ]]
    objects={}
    for o in b.objects:
        need(o.instance_type=="NONE" and o.instance_collection is None,"RIG_OBJECT_INSTANCE_UNSUPPORTED")
        need(o.parent_type in {"OBJECT","BONE"},"RIG_PARENT_TYPE_UNSUPPORTED")
        if o.parent_type=="BONE":
            need(o.parent and o.parent.type=="ARMATURE" and o.parent_bone in o.parent.data.bones,"RIG_PARENT_BONE_UNSUPPORTED")
        need(not o.constraints and not o.rigid_body and not o.rigid_body_constraint and not o.particle_systems,"RIG_OBJECT_DEPENDENCY")
        need(all(m.type in {"ARMATURE","NODES","SMOOTH","DISPLACE","SOLIDIFY"} for m in o.modifiers),"RIG_MODIFIER_UNSUPPORTED")
        for m in o.modifiers:
            if m.type=="ARMATURE":
                need(m.object and m.object.type=="ARMATURE" and m.object.library is None,"RIG_ARMATURE_MODIFIER_TARGET")
            elif m.type=="NODES":
                need(m.node_group and m.node_group.bl_idname=="GeometryNodeTree","RIG_NODE_GROUP_REQUIRED")
        if o.type=="ARMATURE":
            need(not o.modifiers,"RIG_ARMATURE_MODIFIER")
        slots=[(s.link,s.material.name if s.material else None) for s in o.material_slots]
        objects[o.name]=[
            o.type,o.parent_type,o.parent_bone,list(o.parent_vertices),o.instance_type,
            o.instance_collection.name if o.instance_collection else None,
            o.show_instancer_for_render,o.show_instancer_for_viewport,
            o.data.name if o.data else None,
            o.parent.name if o.parent else None,
            [list(r) for r in o.matrix_parent_inverse],
            list(o.location),o.rotation_mode,list(o.rotation_euler),list(o.rotation_quaternion),
            list(o.rotation_axis_angle),list(o.scale),list(o.delta_location),list(o.delta_rotation_euler),
            list(o.delta_rotation_quaternion),list(o.delta_scale),custom(o),
            [(g.name,g.index,g.lock_weight) for g in o.vertex_groups],slots,
            [blocks.rna(m) for m in o.modifiers],pose(o) if o.pose else None]
    return sha(data({"actions":{x.name:action(x) for x in b.actions},
                     "armatures":{x.name:armature(x) for x in b.armatures},
                     "animation":animation,"objects":objects,"mesh_skin":mesh_skin,
                     "scene_frames":{s.name:[s.frame_current,s.frame_subframe] for s in b.scenes}}))

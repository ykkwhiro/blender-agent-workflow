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

# Blender 4.3 field subset. Identifiers are RNA keys, not translated labels.
_FIELD_SOCKETS = {
    "GeometryNodeInputPosition": ((), (("Position", "Vector"),)),
    "GeometryNodeSampleIndex": ((("Geometry", "Geometry"), ("Value", "Vector"), ("Index", "Int")),
                                (("Value", "Vector"),)),
    "ShaderNodeMix": (
        (("Factor_Float", "FloatFactor"), ("Factor_Vector", "Vector"),
         ("A_Float", "Float"), ("B_Float", "Float"), ("A_Vector", "Vector"), ("B_Vector", "Vector"),
         ("A_Color", "Color"), ("B_Color", "Color"), ("A_Rotation", "Rotation"), ("B_Rotation", "Rotation")),
        (("Result_Float", "Float"), ("Result_Vector", "Vector"),
         ("Result_Color", "Color"), ("Result_Rotation", "Rotation"))),
    "ShaderNodeMath": ((("Value", "Float"), ("Value_001", "Float"), ("Value_002", "Float")),
                       (("Value", "Float"),)),
}


def position_mix(group, mix, bindings, interface, output):
    """One uniform vector interpolation on the modifier's own point domain."""
    import numpy as np
    from adapters.mesh_text_runner import array, fingerprint

    need(mix.data_type == "VECTOR" and mix.factor_mode == "UNIFORM" and mix.blend_type == "MIX"
         and mix.clamp_factor and not mix.clamp_result, "RIG_MIX_SETTINGS")
    need(len(group.nodes) == 7 and len(group.links) == 7
         and all(not n.mute and not n.keys() for n in group.nodes), "RIG_MIX_GRAPH")

    def source(socket, kind, key):
        need(len(socket.links) == 1, "RIG_MIX_LINK")
        link = socket.links[0]
        need(link.from_node.bl_idname == kind and link.from_socket.identifier == key,
             "RIG_MIX_SOURCE")
        return link.from_node

    need(list(interface.values()) == ["NodeSocketGeometry", "NodeSocketBool"]
         and output.inputs[0].type == "GEOMETRY", "RIG_MIX_INTERFACE")
    mesh, switch = interface
    move = source(output.inputs[0], "GeometryNodeSetPosition", "Geometry")
    entry = source(move.inputs["Geometry"], "NodeGroupInput", mesh)
    need(entry.outputs[0].identifier == mesh
         and source(move.inputs["Selection"], "NodeGroupInput", switch) == entry
         and source(move.inputs["Position"], "ShaderNodeMix", "Result_Vector") == mix
         and not move.inputs["Offset"].is_linked and not any(move.inputs["Offset"].default_value),
         "RIG_MIX_POSITION")
    source(mix.inputs[4], "GeometryNodeInputPosition", "Position")
    attrs = []
    for socket, kind in ((mix.inputs[0], "FLOAT"), (mix.inputs[5], "FLOAT_VECTOR")):
        node = source(socket, "GeometryNodeInputNamedAttribute", "Attribute")
        name = node.inputs["Name"]
        need(node.data_type == kind and not name.is_linked and name.default_value, "RIG_MIX_ATTRIBUTE")
        attrs.append((name.default_value, kind))

    # Material-only probes otherwise see the attribute schema but not its contents.
    values = {}
    for obj, modifier in bindings:
        need(type(modifier.get(switch)) is bool and not modifier.get(switch + "_use_attribute"),
             "RIG_MIX_SELECTION")
        for prior in obj.modifiers:
            if prior == modifier:
                break
            need(prior.type != "SOLIDIFY" and not (prior.type == "NODES" and
                 (not prior.node_group or any(n.bl_idname == "GeometryNodeRemoveAttribute"
                                              for n in prior.node_group.nodes))), "RIG_MIX_DOMAIN")
        hashes = []
        for name, kind in attrs:
            attr = obj.data.attributes.get(name)
            need(attr and attr.domain == "POINT" and attr.data_type == kind
                 and not attr.is_internal and not attr.is_required and name not in obj.vertex_groups
                 and len(attr.data) == len(obj.data.vertices), "RIG_MIX_ATTRIBUTE")
            field, width = ("value", 1) if kind == "FLOAT" else ("vector", 3)
            buf = array(attr.data, field, width)
            need(np.isfinite(buf).all(), "RIG_MIX_NONFINITE")
            hashes.append(fingerprint(buf))
        values[obj.data.name] = hashes
    return values


def field_guard(group, users):
    """Protect point sampling, scalar multiplication and position interpolation."""
    import bpy
    need(not group.animation_data and not group.library and not group.override_library,
         "RIG_FIELD_GROUP")
    bindings = [(o, m) for o in users if isinstance(o, bpy.types.Object)
                for m in o.modifiers if m.type == "NODES" and m.node_group == group]
    need(bindings and {o for o, m in bindings} == set(users)
         and all(o.type == "MESH" and not o.library and not o.data.library
                 and not o.override_library and not o.data.override_library for o, m in bindings),
         "RIG_FIELD_USERS")
    interface = {s.identifier: s.socket_type for s in group.interface.items_tree
                 if s.item_type == "SOCKET" and s.in_out == "INPUT"}
    outputs = [n for n in group.nodes if n.bl_idname == "NodeGroupOutput" and n.is_active_output]
    need(len(outputs) == 1, "RIG_FIELD_OUTPUT")
    for link in group.links:
        a, b = link.from_socket, link.to_socket
        need(link.is_valid and not link.is_muted and a.enabled and b.enabled
             and not a.is_unavailable and not b.is_unavailable and a.type == b.type,
             "RIG_FIELD_LINK")
        if link.from_node.bl_idname == "NodeGroupInput":
            need(interface.get(a.identifier) == a.bl_idname, "RIG_FIELD_INTERFACE")
    mix_values = None
    for n in group.nodes:
        kind = n.bl_idname
        if kind not in _FIELD_SOCKETS:
            continue
        need(not n.mute and not n.keys(), "RIG_FIELD_NODE")
        for sockets, schema in zip((n.inputs, n.outputs), _FIELD_SOCKETS[kind]):
            need(len(sockets) == len(schema), "RIG_FIELD_LAYOUT")
            for s, (key, typ) in zip(sockets, schema):
                active = (key in {"Factor_Float", "A_Vector", "B_Vector", "Result_Vector"}
                          if kind == "ShaderNodeMix" else key != "Value_002")
                need(s.identifier == key and s.bl_idname == "NodeSocket" + typ
                     and s.enabled == active and s.is_unavailable != active
                     and (active or not s.is_linked), "RIG_FIELD_SOCKET")
        if kind == "GeometryNodeSampleIndex":
            geometry, value, index = n.inputs
            need(n.data_type == "FLOAT_VECTOR" and n.domain == "POINT" and not n.clamp,
                 "RIG_SAMPLE_SETTINGS")
            need(len(geometry.links) == 1 and geometry.links[0].from_node.bl_idname == "NodeGroupInput"
                 and len(value.links) == 1 and value.links[0].from_node.bl_idname == "GeometryNodeInputPosition"
                 and not index.is_linked, "RIG_SAMPLE_SOURCE")
            # A modifier passes its mesh to the first group input only.
            # Additional geometry sockets can be valid links carrying no mesh.
            source = geometry.links[0]
            first = next(iter(interface), None)
            need(interface.get(first) == "NodeSocketGeometry"
                 and source.from_socket.identifier == first
                 and source.from_socket == source.from_node.outputs[0],
                 "RIG_SAMPLE_MESH_INPUT")
            for o, modifier in bindings:
                need(0 <= index.default_value < len(o.data.vertices), "RIG_SAMPLE_INDEX")
                # A solidify modifier can change the point domain before sampling.
                for prior in o.modifiers:
                    if prior == modifier:
                        break
                    need(prior.type != "SOLIDIFY", "RIG_SAMPLE_TOPOLOGY")
        elif kind == "ShaderNodeMix":
            mix_values = position_mix(group, n, bindings, interface, outputs[0])
        elif kind == "ShaderNodeMath":
            need(n.operation == "MULTIPLY" and not n.use_clamp, "RIG_MATH_SETTINGS")
            for s in list(n.inputs)[:2]:
                if not s.is_linked:
                    continue
                source = s.links[0].from_node
                if source.bl_idname == "GeometryNodeInputNamedAttribute":
                    name = source.inputs["Name"]
                    need(not name.is_linked and source.data_type == "FLOAT", "RIG_FIELD_ATTRIBUTE")
                    for o, _ in bindings:
                        attr = o.data.attributes.get(name.default_value)
                        need(attr and attr.domain == "POINT" and attr.data_type == "FLOAT",
                             "RIG_FIELD_ATTRIBUTE")
                elif source.bl_idname == "NodeGroupInput":
                    key = s.links[0].from_socket.identifier
                    need(all(key in m and not m.get(key + "_use_attribute") for _, m in bindings),
                         "RIG_FIELD_PARAMETER")
                else:
                    raise ValueError("RIG_MATH_SOURCE")
    # Include link endpoints, defaults, interface and the active output even
    # on the material-only selector path where no full model audit is made.
    result = [blocks.semantic(group), outputs[0].name]
    if mix_values is not None:
        result.append(mix_values)
    return result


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
    guarded_fields = {}
    for g in b.node_groups:
        if g.bl_idname=="GeometryNodeTree":
            need(all(n.bl_idname in known_nodes or n.bl_idname in _FIELD_SOCKETS for n in g.nodes),
                 "RIG_GEOMETRY_NODE_UNSUPPORTED")
            if any(n.bl_idname in _FIELD_SOCKETS for n in g.nodes):
                guarded_fields[g.name] = field_guard(g, um.get(g, ()))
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
    return sha(data({**({"geometry_fields": guarded_fields} if guarded_fields else {}),
                     "actions":{x.name:action(x) for x in b.actions},
                     "armatures":{x.name:armature(x) for x in b.armatures},
                     "animation":animation,"objects":objects,"mesh_skin":mesh_skin,
                     "scene_frames":{s.name:[s.frame_current,s.frame_subframe] for s in b.scenes}}))

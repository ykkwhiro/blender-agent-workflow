"""Neutral large-enough mesh, point/corner color, separate hair and materials."""
import bpy,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_delta_runner as typed,blender_blocks as blocks,legacy_curve_points as legacy
from studio.api import data
r=Path(sys.argv[sys.argv.index("--")+1]);bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.preferences.filepaths.save_version=0
bpy.ops.mesh.primitive_grid_add(x_subdivisions=9,y_subdivisions=9,size=1)
o=bpy.context.object;o.name="Head";o.data.name="Head";m=o.data
# Legacy Curve audit deliberately rejects unsupported cyclic RNA on some
# active shape-key objects; this neutral combined fixture follows a no-key
# existing-data work. Existing dynamic_dispatch.py separately covers keys.
for name,domain in (("Tint","POINT"),("Tint corner","CORNER")):
 a=m.color_attributes.new(name=name,type="FLOAT_COLOR",domain=domain)
 for p in a.data:p.color=(.25,.35,.45,1.)
head=bpy.data.materials.new("Head shader");head.use_nodes=True;m.materials.append(head)
override=bpy.data.materials.new("Override shader");override.use_nodes=True;o.material_slots[0].link="OBJECT";o.material_slots[0].material=override
# Two shader IDs do not share dependencies. Hair geometry has its own material.
bpy.ops.mesh.primitive_cube_add(size=.2,location=(3,0,0));other=bpy.context.object;other.name="Other";other.data.name="Other"
mat=bpy.data.materials.new("Independent shader");mat.use_nodes=True;other.data.materials.append(mat)
hair_mat=bpy.data.materials.new("Hair shader");hair_mat.use_nodes=True
c=bpy.data.curves.new("Independent hair","CURVE");c.dimensions="3D";c.bevel_depth=.01;s=c.splines.new("POLY");s.points.add(3)
for i,p in enumerate(s.points):p.co=(2.,i*.1,1.,1.);p.radius=1.
h=bpy.data.objects.new("Hair",c);bpy.context.collection.objects.link(h);c.materials.append(hair_mat)
um,dep=blocks.graph()
resources={}
for k,material in (("headmat",head),("overridemat",override),("othermat",mat),("hairmat",hair_mat)):
 resources[k]=dict(type="material",data=material.name,groups=[k],users=sorted(blocks.ident(x) for x in um.get(material,())),dependencies=sorted(blocks.ident(x) for x in blocks.closure(material,dep)),uv_groups=sorted(blocks.uv_dependencies(material,um,dep)))
resources["whole_color"]=dict(type="color",data=m.name,users=[o.name],attribute="Tint",indices=list(range(len(m.vertices))),groups=["color-global"],max_change=.1)
resources["hair"]=legacy.with_reads(dict(type="legacy_curve_point",data=c.name,users=[h.name],indices=[1,2,3],groups=["hair"],max_change=.05,max_radius_change=.2))
meta=dict(users=typed.users(m),topology=typed.hashval(typed.mesh_guard(m)),coords=[list(v.co) for v in m.vertices],resources=resources,
          loops=[p.vertex_index for p in m.loops],edges=[list(e.vertices) for e in m.edges])
(r/"mesh.json").write_bytes(data(meta));bpy.ops.wm.save_as_mainfile(filepath=str(r/"seed.blend"))
mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value=.31
bpy.ops.wm.save_as_mainfile(filepath=str(r/"worker-material.blend"))

bpy.ops.wm.open_mainfile(filepath=str(r/"seed.blend"),load_ui=False,use_scripts=False)
bpy.data.materials["Override shader"].node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value=.29
bpy.ops.wm.save_as_mainfile(filepath=str(r/"worker-override.blend"))

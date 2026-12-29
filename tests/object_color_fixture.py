import bpy,sys
from pathlib import Path
r=Path(sys.argv[sys.argv.index("--")+1]);bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=4,y_subdivisions=4,size=1)
m=bpy.context.object.data;m.name="Generic mesh"
for name,domain in [("Tint Point","POINT"),("Tint Corner","CORNER")]:
 a=m.color_attributes.new(name=name,type="FLOAT_COLOR",domain=domain)
 for v in a.data:v.color=(.2,.3,.4,1)
for name in ["Transform","Native"]:
 o=bpy.data.objects.new(name,None);bpy.context.collection.objects.link(o);o.rotation_mode="QUATERNION"
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(r/"base.blend"))
o=bpy.data.objects["Native"];o.empty_display_type="CUBE";o.empty_display_size=.2;o.location.x=.1
bpy.context.view_layer.update();bpy.ops.wm.save_as_mainfile(filepath=str(r/"object-worker.blend"))

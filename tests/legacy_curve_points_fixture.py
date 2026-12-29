"""Generated legacy POLY/NURBS fixture; no project assets."""
import bpy,sys
from pathlib import Path
root=Path(sys.argv[sys.argv.index("--")+1])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.preferences.filepaths.save_version=0
bpy.ops.mesh.primitive_grid_add(x_subdivisions=3,y_subdivisions=3,size=1)
mesh=bpy.context.object.data
mesh_obj=bpy.context.object
mod=mesh_obj.modifiers.new("Surface Thickness","SOLIDIFY");mod.thickness=.02
disp=mesh_obj.modifiers.new("Surface Driver","DISPLACE")
disp.driver_add("strength").driver.expression="0.0"
m=bpy.data.materials.new("Shared Material");m.use_nodes=True
for name,mode,x in [("Fiber A","NURBS",0.),("Fiber B","POLY",2.)]:
 c=bpy.data.curves.new(name,"CURVE");c.dimensions="3D";c.bevel_depth=.01
 s=c.splines.new(mode);s.points.add(3)
 for i,p in enumerate(s.points):p.co=(x,i*.2,1.,1.);p.radius=.9
 if mode=="NURBS":s.order_u=3;s.use_endpoint_u=True
 o=bpy.data.objects.new(name+" Object",c);bpy.context.collection.objects.link(o);c.materials.append(m)
def save(n):bpy.ops.wm.save_as_mainfile(filepath=str(root/(n+".blend")))
save("seed")
for name,mutate in [
 ("worker-a","a.co.x+=.025;a.radius+=.1"),
 ("worker-b","b.co.z+=.025;b.radius-=.1"),
 ("outside","a.co.x+=.025;b.co.x+=.025"),
 ("outside-mesh","a.co.x+=.025;mesh.vertices[0].co.x+=.02"),
 ("weight","a.co.x+=.025;a.co.w+=.1"),
 ("tilt","a.co.x+=.025;a.tilt+=.1"),
 ("root","a.co.x+=.025;ca.splines[0].points[0].co.x+=.01"),
 ("settings","a.co.x+=.025;ca.bevel_depth+=.001"),
 ("material","a.co.x+=.025;m.node_tree.nodes['Principled BSDF'].inputs['Roughness'].default_value=.1"),
 ("obj-color-a","a.co.x+=.025;bpy.data.objects['Fiber A Object'].color=(.1,.2,.3,1)"),
 ("obj-custom-a","a.co.x+=.025;bpy.data.objects['Fiber A Object']['Fixture Flag']=1"),
 ("obj-rotation-a","a.co.x+=.025;bpy.data.objects['Fiber A Object'].rotation_mode='QUATERNION'"),
 ("obj-color-b","a.co.x+=.025;bpy.data.objects['Fiber B Object'].color=(.1,.2,.3,1)"),
 ("obj-custom-b","a.co.x+=.025;bpy.data.objects['Fiber B Object']['Fixture Flag']=1"),
 ("obj-rotation-b","a.co.x+=.025;bpy.data.objects['Fiber B Object'].rotation_mode='QUATERNION'"),
 ("mesh-only","mesh.vertices[0].co.x+=.02"),
 ("mesh-transform-only","next(o for o in bpy.data.objects if o.data==mesh).location.x+=.1"),
 ("mesh-modifier-only","next(o for o in bpy.data.objects if o.data==mesh).modifiers['Surface Thickness'].thickness=.05"),
 ("mesh-driver-only","next(o for o in bpy.data.objects if o.data==mesh).animation_data.drivers[0].driver.expression='0.1'"),
 ("material-only","m.node_tree.nodes['Principled BSDF'].inputs['Roughness'].default_value=.1"),
 ("shared","o=bpy.data.objects.new('Second User',ca);bpy.context.collection.objects.link(o)"),
 ("cyclic","ca.splines[0].use_cyclic_u=True"),
 ("transform","a.co.x+=.025;bpy.data.objects['Fiber A Object'].location.x+=.1"),
 ("topology","a.co.x+=.025;ca.splines[0].points.add(1)"),
 ("bezier","s=ca.splines.new('BEZIER');s.bezier_points.add(1)"),
 ("duplicate-root","s=ca.splines.new('POLY');s.points.add(1);s.points[0].co=ca.splines[0].points[0].co;s.points[1].co=(0,1,1,1)"),
]:
 bpy.ops.wm.open_mainfile(filepath=str(root/"seed.blend"),load_ui=False,use_scripts=False)
 ca=bpy.data.curves["Fiber A"];cb=bpy.data.curves["Fiber B"];a=ca.splines[0].points[1];b=cb.splines[0].points[1];m=bpy.data.materials["Shared Material"];mesh=bpy.data.meshes[0]
 exec(mutate);save(name)

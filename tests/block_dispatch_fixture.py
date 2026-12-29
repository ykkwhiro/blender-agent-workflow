import bpy,sys
from pathlib import Path
root=Path(sys.argv[sys.argv.index("--")+1])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add();a=bpy.context.object;a.name="A";a.data.name="MeshA"
bpy.ops.mesh.primitive_cube_add(location=(2,0,0));b=bpy.context.object;b.name="B";b.data.name="MeshB"
def mat(name,mesh):
 m=bpy.data.materials.new(name);m.use_nodes=True;mesh.materials.append(m);return m
ma=mat("MaterialA",a.data);mb=mat("MaterialB",b.data)
im=bpy.data.images.new("tmp",width=4,height=4);im.generated_color=(.1,.2,.3,1);im.filepath_raw=str(root/"texture.png");im.file_format="PNG";im.save();bpy.data.images.remove(im)
im=bpy.data.images.load(str(root/"texture.png"));im.name="Texture";im.pack()
n=mb.node_tree.nodes.new("ShaderNodeTexImage");n.image=im;mb.node_tree.links.new(n.outputs["Color"],mb.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
from mathutils import Vector
bpy.ops.object.camera_add(location=(4,-6,4));camera=bpy.context.object;camera.name="Fixture Camera"
camera.rotation_euler=(Vector((1,0,0))-camera.location).to_track_quat("-Z","Y").to_euler()
bpy.context.scene.camera=camera
bpy.ops.object.light_add(type="AREA",location=(0,-3,5));light=bpy.context.object;light.name="Fixture Light";light.data.energy=500
bpy.context.scene.render.engine="CYCLES";bpy.context.scene.cycles.samples=1; bpy.context.scene.cycles.use_denoising=False
bpy.context.scene.render.resolution_x=64;bpy.context.scene.render.resolution_y=64;bpy.context.scene.render.resolution_percentage=100
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(root/"seed.blend"))
ma.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value=.25
bpy.ops.wm.save_as_mainfile(filepath=str(root/"mat-worker.blend"))
bpy.ops.wm.open_mainfile(filepath=str(root/"seed.blend"),load_ui=False,use_scripts=False)
im=bpy.data.images["Texture"];im.pixels[0]=.8;im.update();im.pack()
bpy.ops.wm.save_as_mainfile(filepath=str(root/"img-worker.blend"))

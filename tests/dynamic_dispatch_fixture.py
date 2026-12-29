import bpy,sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters.blender_delta_runner import hashval,mesh_guard,users
from studio.api import data
r=Path(sys.argv[sys.argv.index("--")+1])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=7,y_subdivisions=7,size=1)
o=bpy.context.object;o.name="Head";o.data.name="Head"
o.shape_key_add(name="Basis");o.shape_key_add(name="Smile")
m=bpy.data.materials.new("Material");m.use_nodes=True;o.data.materials.append(m)
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(r/"seed.blend"))
(r/"mesh.json").write_bytes(data({"users":users(o.data),"topology":hashval(mesh_guard(o.data)),"coords":[list(v.co) for v in o.data.vertices],"edges":[list(e.vertices) for e in o.data.edges]}))

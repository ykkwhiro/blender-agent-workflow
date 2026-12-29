import bpy,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters.blender_delta_runner import hashval,mesh_guard,users
from studio.api import data
r=Path(sys.argv[sys.argv.index("--")+1]);bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=4,y_subdivisions=4,size=1);o=bpy.context.object;m=o.data;m.name="Nonzero Mesh"
b=o.shape_key_add(name="Basis");k=o.shape_key_add(name="Smile");k.data[0].co.z=.002
g=o.shape_key_add(name="Detail");g.relative_key=k;g.data[0].co.z=.003
bpy.context.preferences.filepaths.save_version=0;bpy.ops.wm.save_as_mainfile(filepath=str(r/"base.blend"))
(r/"metadata.json").write_bytes(data(dict(users=users(m),topology=hashval(mesh_guard(m)),old=[list(x.data[0].co) for x in m.shape_keys.key_blocks])))

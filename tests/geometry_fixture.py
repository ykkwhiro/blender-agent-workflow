"""Neutral fixed-topology test mesh, relative key, UV, weight and fiber data."""
import bpy,sys
from pathlib import Path
r=Path(sys.argv[sys.argv.index("--")+1])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=5,y_subdivisions=5,size=2)
o=bpy.context.object;o.name="Fixture Object";m=o.data;m.name="Fixture Mesh"
o.shape_key_add(name="Basis");k=o.shape_key_add(name="Flex");k.data[0].co.z=2**-5
a=m.color_attributes.new(name="Tint",type="FLOAT_COLOR",domain="POINT")
for x in a.data:x.color=(.2,.3,.4,1)
g=o.vertex_groups.new(name="Fixture Weight");g.add([0,1,2],.5,"REPLACE")
d=bpy.data.hair_curves.new("Fixture Fibers");d.add_curves([3,3])
hair=bpy.data.objects.new("Fiber Object",d);bpy.context.collection.objects.link(hair)
for i,p in enumerate(d.attributes["position"].data):p.vector=(i*.25,3.,1.)
id_attr=d.attributes.new("collab_point_id","INT","POINT")
for i,v in enumerate(id_attr.data):v.value=i+10
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(r))

import bpy,sys
bpy.ops.wm.read_factory_settings(use_empty=True)
m=bpy.data.meshes.new("Head")
m.from_pydata([(0,0,0),(1,0,0),(1,1,0),(0,1,0)],[],[(0,1,2,3)])
a=bpy.data.objects.new("HeadA",m); bpy.context.collection.objects.link(a)
b=bpy.data.objects.new("HeadB",m); bpy.context.collection.objects.link(b)
a.shape_key_add(name="Basis")
k=a.shape_key_add(name="Smile")
k.data[0].co.z=.2
l=a.shape_key_add(name="Child"); l.relative_key=k
l.data[0].co.z=.3
c=m.color_attributes.new(name="Tint",type="FLOAT_COLOR",domain="POINT")
for v in c.data: v.color=(.2,.3,.4,1)
o=bpy.data.objects.new("Accessory",None);bpy.context.collection.objects.link(o)
d=bpy.data.hair_curves.new("Hair")
d.add_curves([3,3])
o=bpy.data.objects.new("HairObject",d);bpy.context.collection.objects.link(o)
for i,p in enumerate(d.attributes["position"].data): p.vector=(i,0,0)
ids=d.attributes.new("collab_point_id","INT","POINT")
for i,v in enumerate(ids.data): v.value=100+i
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[sys.argv.index("--")+1])

"""Actual native Curves add/remove/tint and root guard on generated fixture."""
import bpy,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_blocks as b
from studio.api import data,sha
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=3,y_subdivisions=3,size=1)
for n,pos in [("Fiber A",0.),("Fiber B",4.)]:
 d=bpy.data.hair_curves.new(n);d.add_curves([3,3])
 o=bpy.data.objects.new(n+" Object",d);bpy.context.collection.objects.link(o)
 for i,p in enumerate(d.attributes["position"].data):p.vector=(pos+i*.25,2.,1.)
 a=d.attributes.new("radius","FLOAT","POINT")
 for v in a.data:v.value=.001
 m=bpy.data.materials.new(n+" Material");m.use_nodes=True;d.materials.append(m)
um,dep=b.graph()
def spec(name):
 a=bpy.data.hair_curves[name]
 return dict(type="hair_curves",data=name,groups=[name],users=sorted(b.ident(x) for x in um[a]),dependencies=sorted(b.ident(x) for x in b.closure(a,dep)),uv_groups=[])
A,B=spec("Fiber A"),spec("Fiber B")
with tempfile.TemporaryDirectory() as t:
 p=Path(t)/"base.blend";bpy.ops.wm.save_as_mainfile(filepath=str(p))
 prot=b.model_signature(["hair_curves:Fiber A","hair_curves:Fiber B"])
 a=bpy.data.hair_curves["Fiber A"];coords=[a.attributes["position"].data[i].vector[:] for i in range(3)];a.add_curves([3])
 for j,v in enumerate(coords):a.attributes["position"].data[6+j].vector=v;a.attributes["radius"].data[6+j].value=.0009
 tint=a.attributes.new("Fixture Tint","FLOAT_COLOR","POINT");tint.data[7].color=(.3,.4,.5,1.)
 pa=b.export(A)
 bpy.ops.wm.open_mainfile(filepath=str(p),load_ui=False,use_scripts=False)
 bobj=bpy.data.hair_curves["Fiber B"];bobj.remove_curves(indices=[1]);pb=b.export(B)
 for order in (((A,pa),(B,pb)),((B,pb),(A,pa))):
  bpy.ops.wm.open_mainfile(filepath=str(p),load_ui=False,use_scripts=False)
  for s,v in order:b.replace(s,v)
  assert b.model_signature(["hair_curves:Fiber A","hair_curves:Fiber B"])==prot
  assert len(bpy.data.hair_curves["Fiber A"].curves)==3 and len(bpy.data.hair_curves["Fiber B"].curves)==1
  full=sha(data(b.model_signature()))
  if "prev" in globals():assert prev==full
  prev=full
 bpy.ops.wm.open_mainfile(filepath=str(p),load_ui=False,use_scripts=False)
 bpy.data.hair_curves["Fiber A"].attributes["position"].data[0].vector.x+=.1
 bad=b.export(A)
 bpy.ops.wm.open_mainfile(filepath=str(p),load_ui=False,use_scripts=False)
 try:b.replace(A,bad)
 except ValueError as e:assert "HAIR_NEW_UNVERIFIED_ROOT" in str(e)
 else:raise AssertionError("unsafe new root")
 print("PASS generated native Curves both orders, count/radius/color attrs, unverified root refusal",flush=True)

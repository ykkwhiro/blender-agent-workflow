"""Actual dispatcher/Blender: local attribute edits, separate ID blocks and stale fences."""
import json,subprocess,sys,tempfile,unittest,os,struct
from pathlib import Path
from dispatch_delta import DeltaTest,ROOT,fixture,Project,ModelBasis,Delta,data,digest
from durable_session_test import SessionIO
from adapters.dynamic_vertices import Dynamic,locks,conflicts
from adapters.blender_delta import locks as static_locks
from studio.api import jsonfile

class LocalColor(DeltaTest):
 @classmethod
 def setUpClass(cls):pass
 @classmethod
 def tearDownClass(cls):pass
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  subprocess.run(["blender","-b","--disable-autoexec","-t","1","--python-exit-code","1","-P",str(ROOT/"tests/local_color_fixture.py"),"--",str(self.root)],check=True,capture_output=True)
  self.meta=jsonfile(self.root/"mesh.json");cfg=jsonfile(ROOT/"templates/dispatch-component.json");cfg["model"]["root"]=str(self.root)
  self.base=cfg["model"]["seed"]={"commit":"a"*40,"branch":"candidate/initial","model_sha256":digest(self.root/"seed.blend")}
  cfg["model"]["strategy"]="typed_exclusive_v1";cfg["model"]["resources"]=self.meta["resources"]
  cfg["scopes"]={k:[k] for k in self.meta["resources"]};cfg["capacity"]["worker"]=4;cfg["worker_ids"]=[f"worker{i}" for i in range(4)];cfg["total_limit"]=7;cfg["ready_backlog"]=8
  cfg["model"]["dynamic_v1"]={"meshes":{"Head":{"users":self.meta["users"],"topology":self.meta["topology"]}},"max_edit":16,"max_halo":128,"max_rings":2,"max_change":.00025,"hair_clearance":.005,"allow_color":True,"max_color_change":.05,"local_color_locks":True,"max_color_edit":24}
  self.config=self.root/"config.json";self.config.write_bytes(data(cfg));self.project=Project(cfg);self.model=ModelBasis(self.project);self.delta=Delta(self.project,self.model)
  fake=self.root/"gh";fake.write_text("#!"+sys.executable+"\n"+(ROOT/"tests/dispatch_delta_gh.py").read_text());fake.chmod(0o700);self.env=dict(os.environ,PATH=str(self.root)+":"+os.environ["PATH"],PYTHONDONTWRITEBYTECODE="1")
  issues={str(n):fixture(n) for n in range(1,9)}
  for i in issues.values():i["user"]["login"]=cfg["owner"]
  (self.root/"db").write_bytes(data({"refs":{"refs/heads/"+self.base["branch"]:self.base["commit"]},"commits":{self.base["commit"]:{"tree":"b"*40,"parents":[]}},"trees":{"b"*40:{}},"issues":issues}))
 def cmd(self,action,x=None,fail=None,tool="studio.dispatch"):
  if tool!="studio.dispatch":return super().cmd(action,x,fail,tool)
  if getattr(self,"session",None) and self.session.config!=str(self.config):self.session.close();self.session=None
  if not getattr(self,"session",None):self.session=SessionIO(self);self.addCleanup(self.session.close)
  out=self.session.cmd(action,x)
  if fail:self.assertIn(fail,out["error"])
  else:self.assertNotIn("error",out,out)
  return out
 def req(self,i,attr="Tint",domain="POINT"):
  return dict(mesh="Head",indices=[i],rings=1,type="color",attribute=attr,domain=domain)
 def prep(self,r):return self.cmd("dynamic-prepare",dict(basis=self.base,request=r),tool="studio.delta_cli")
 def research_plan(self,request=None,scope=None):
  c=self.cmd("tick",{"allowed_roles":["research"]});who=dict(job=c["job_id"],thread="research-"+c["job_id"][:8]);self.cmd("start",who)
  x=dict(**who,comparison=c["job"]["comparison"],verdict="different",reason="fixture",reference="fixture",method="local",scope=["dynamic_vertices"] if request else [scope],operation_types=[request["type"] if request else self.project.model["resources"][scope]["type"]])
  if request:x["vertex_request"]=request
  out=self.cmd("finish",x);self.assertEqual(out["state"],"ready",out);return c["job"]["issue"]
 def test_four_parallel_integration(self):
  n=len(self.meta["coords"])-1;a=self.req(0);b=self.req(n)
  aa=self.research_plan(a);bb=self.research_plan(b);same=self.research_plan(a);whole=self.research_plan(scope="whole_color");shared=self.research_plan(scope="headmat");hair=self.research_plan(scope="hair");mat=self.research_plan(scope="othermat");hairmat=self.research_plan(scope="hairmat")
  claimed={}
  for i in range(4):
   r=self.cmd("tick");w=self.start_worker(r,str(i));claimed[r["job"]["issue"]]=(r,w)
  self.assertEqual(set(claimed),{aa,bb,hair,mat});q=self.cmd("queue")
  print("4 reservations acquired; conflict/reapply verification follows",flush=True)
  self.assertEqual(len(q["active_jobs"]),4)
  for x in (same,whole,shared,hairmat):self.assertEqual(q["blocked"][x],"reservation_conflict",q)
  ca,wa=claimed[aa];cb,wb=claimed[bb];p1=ca["job"]["dynamic_plan"];p2=cb["job"]["dynamic_plan"]
  self.assertEqual(p1["version"],2);self.assertTrue(set(p1["lock_halo"]).isdisjoint(p2["lock_halo"]))
  self.assertTrue(set(p1["read_resources"])&set(p2["read_resources"]))
  # Same actual point or neighbouring face waits; extension to opposite active
  # region is rejected. A valid local extension reissues the existing ticket grant.
  self.cmd("extend",wa|{"vertex_request":self.req(n)},fail="RESERVATION_CONFLICT")
  adjacent=next(i for i in p1["halo"] if i!=0)
  ext=self.cmd("extend",wa|{"vertex_request":self.req(adjacent)});self.assertNotEqual(ext["grant"],wa["grant"]);wa["grant"]=ext["grant"];ca["job"]=ext["job"]
  def patch(job,i,val):return self.cmd("proposal",dict(basis=self.base,dynamic_plan=job["dynamic_plan"],desired=[dict(index=i,value=val)]),tool="studio.delta_cli")
  self.cmd("proposal",dict(basis=self.base,dynamic_plan=ca["job"]["dynamic_plan"],desired=[dict(index=n,value=[.26,.35,.45,1.])]),tool="studio.delta_cli",fail="DYNAMIC_OUTSIDE_SCOPE")
  pa=patch(ca["job"],0,[.27,.35,.45,1.]);pb=patch(cb["job"],n,[.25,.37,.45,1.])
  h,wh=claimed[hair];ph=self.cmd("proposal",dict(basis=self.base,scope=["hair"],desired=[dict(resource="hair",index=1,value=[2.01,.1,1.,1.])]),tool="studio.delta_cli")
  m,wm=claimed[mat];f=self.root/"worker-material.blend";pm=self.cmd("extract",dict(basis=self.base,scope=["othermat"],worker_file=str(f),worker_sha256=digest(f)),tool="studio.delta_cli")["patch"]
  latest=self.base
  for (c,w,p) in ((ca,wa,pa),(cb,wb,pb),(h,wh,ph),(m,wm,pm)):
   self.cmd("finish",w|dict(base=self.base["commit"],patch=p,result="fixture edit",evidence="fixture audit"))
   latest=self.review(old_candidate=latest if latest!=self.base else None)
   print("integrated",c["job"]["scope"],flush=True)
  state=self.delta.run(latest);self.assertEqual(state["whole_color"]["values"]["0"],pa["operations"][0]["value"]);self.assertEqual(state["whole_color"]["values"][str(n)],pb["operations"][0]["value"])
  before=self.delta.run(self.base)
  self.assertEqual({k:v for k,v in state["whole_color"]["values"].items() if k not in ("0",str(n))},{k:v for k,v in before["whole_color"]["values"].items() if k not in ("0",str(n))})
  # Proposal coordinates are JSON doubles; Blender stores Curve point
  # coordinates/radii as float32. Check exact expected stored floats, not an
  # impossible bit-identical double comparison after a valid real write.
  expected=[struct.unpack("f",struct.pack("f",x))[0] for x in ph["operations"][0]["value"]]
  self.assertEqual(state["hair"]["values"]["1"],expected);self.assertEqual(state["othermat"]["values"]["0"],pm["operations"][0]["value"]["semantic"])
  self.assertEqual({k:v for k,v in state["hair"]["values"].items() if k!="1"},{k:v for k,v in before["hair"]["values"].items() if k!="1"})
  self.assertEqual(state["headmat"],before["headmat"]);self.assertEqual(state["overridemat"],before["overridemat"]);self.assertEqual(state["hairmat"],before["hairmat"])
  self.assertEqual(digest(self.root/"seed.blend"),self.base["model_sha256"])
  print("Four concurrent exact reservations; two distant same-attribute color deltas plus separate legacy hair/material applied in order, non-target color/material preserved",flush=True)
 def test_actual_corner_and_stale(self):
  n=len(self.meta["coords"])-1;first=self.prep(self.req(0));last=self.prep(self.req(n));corner=self.prep(self.req(self.meta["loops"].index(0),"Tint corner","CORNER"))
  self.assertTrue(set(locks(self.project,first)).isdisjoint(locks(self.project,last)))
  self.assertTrue(set(locks(self.project,first))&set(locks(self.project,corner)))
  for k in ("whole_color","headmat"):self.assertTrue(conflicts(self.project,set(locks(self.project,first)),set(static_locks(self.project,[k]))))
  for k in ("othermat","hair"):self.assertFalse(conflicts(self.project,set(locks(self.project,first)),set(static_locks(self.project,[k]))))
  geo=self.prep(dict(mesh="Head",indices=[0],rings=1,type="mesh_vertex"))
  self.assertTrue(conflicts(self.project,set(locks(self.project,geo)),set(static_locks(self.project,["hair"]))))
  self.cmd("dynamic-prepare",dict(basis=self.base,request=self.req(0,"unknown")),tool="studio.delta_cli",fail="DYNAMIC_COLOR_ATTRIBUTE_OR_INDEX")
  self.cmd("dynamic-prepare",dict(basis=self.base,request=self.req(0)|{"type":"modifier"}),tool="studio.delta_cli",fail="DYNAMIC_MESH_TYPE")
  pa=self.cmd("proposal",dict(basis=self.base,dynamic_plan=first,desired=[dict(index=0,value=[.27,.35,.45,1.])]),tool="studio.delta_cli")
  out=self.root/"one.blend";d=Dynamic(self.project,self.model);d.apply(self.base,self.base,first,pa,out)
  p={"commit":"c"*40,"branch":"work/component-"+"c"*32,"model_sha256":digest(out)};self.model.path(p).parent.mkdir();self.model.path(p).write_bytes(out.read_bytes())
  with self.assertRaisesRegex(ValueError,"REBASE_CONFLICT DYNAMIC_HALO"):d.apply(self.base,p,first,pa,self.root/"stale.blend")
  self.assertFalse((self.root/"stale.blend").exists())
  # Tampered read/lock halo is not a valid preparation even with the old digest.
  bad=first|{"lock_halo":first["halo"]}
  with self.assertRaisesRegex(ValueError,"DYNAMIC_PLAN_MISMATCH"):d.validate_plan(bad,self.base)

 def test_local_color_reapply_two(self):
  n=len(self.meta["coords"])-1;first=self.prep(self.req(0));last=self.prep(self.req(n))
  self.assertTrue(set(locks(self.project,first)).isdisjoint(locks(self.project,last)))
  self.assertFalse(conflicts(self.project,set(locks(self.project,first)),set(locks(self.project,last))))
  def patch(plan,i,v):return self.cmd("proposal",dict(basis=self.base,dynamic_plan=plan,desired=[dict(index=i,value=v)]),tool="studio.delta_cli")
  pa=patch(first,0,[.27,.35,.45,1.]);pb=patch(last,n,[.25,.37,.45,1.]);d=Dynamic(self.project,self.model)
  before=self.delta.run(self.base);results=[]
  self.model.path({'commit':'c'*40,'branch':'work/component-'+'c'*32,'model_sha256':self.base['model_sha256']}).parent.mkdir(exist_ok=True)
  for j,(p1,a,p2,b) in enumerate(((first,pa,last,pb),(last,pb,first,pa))):
   out=self.root/f'first-{j}.blend';r1=self.cmd('preview',dict(basis=self.base,latest=self.base,dynamic_plan=p1,patch=a,output=str(out)),tool='studio.delta_cli')
   ident=str(j+1);pt={'commit':ident*40,'branch':'work/component-'+ident*32,'model_sha256':r1['sha256']};self.model.path(pt).write_bytes(out.read_bytes())
   out2=self.root/f'final-{j}.blend';r2=self.cmd('preview',dict(basis=self.base,latest=pt,dynamic_plan=p2,patch=b,output=str(out2)),tool='studio.delta_cli')
   ident=str(j+3);pt2={'commit':ident*40,'branch':'work/component-'+ident*32,'model_sha256':r2['sha256']};self.model.path(pt2).write_bytes(out2.read_bytes())
   now=self.delta.run(pt2);self.assertEqual(now['whole_color']['values']['0'],pa['operations'][0]['value']);self.assertEqual(now['whole_color']['values'][str(n)],pb['operations'][0]['value'])
   self.assertEqual({k:v for k,v in now['whole_color']['values'].items() if k not in ('0',str(n))},{k:v for k,v in before['whole_color']['values'].items() if k not in ('0',str(n))})
   self.assertEqual({k:v for k,v in now.items() if k!='whole_color'},{k:v for k,v in before.items() if k!='whole_color'});results.append(now)
   self.cmd('preview',dict(basis=self.base,latest=pt,dynamic_plan=p1,patch=a,output=str(self.root/f'reject-{j}.blend')),tool='studio.delta_cli',fail='REBASE_CONFLICT DYNAMIC_HALO')
  self.assertEqual(*results);print('Two distant edits to one actual FLOAT_COLOR attribute reapply in BOTH orders, exact unaffected values/material/hair preserved, same footprint stale rejects',flush=True)
 def test_object_material_override_dependency(self):
  plan=self.prep(self.req(0));self.assertIn("block:material:Head shader",plan["read_resources"]);self.assertIn("block:material:Override shader",plan["read_resources"])
  self.assertTrue(conflicts(self.project,set(locks(self.project,plan)),set(static_locks(self.project,["overridemat"]))))
  self.assertFalse(conflicts(self.project,set(locks(self.project,plan)),set(static_locks(self.project,["othermat"]))))
  color=self.cmd("proposal",dict(basis=self.base,dynamic_plan=plan,desired=[dict(index=0,value=[.27,.35,.45,1.])]),tool="studio.delta_cli")
  f=self.root/"worker-override.blend";mat=self.cmd("extract",dict(basis=self.base,scope=["overridemat"],worker_file=str(f),worker_sha256=digest(f)),tool="studio.delta_cli")["patch"]
  out=self.root/"mat-latest.blend";r=self.cmd("preview",dict(basis=self.base,latest=self.base,scope=["overridemat"],patch=mat,output=str(out)),tool="studio.delta_cli")
  pt=dict(commit="e"*40,branch="work/component-"+"e"*32,model_sha256=r["sha256"]);self.model.path(pt).parent.mkdir(exist_ok=True);self.model.path(pt).write_bytes(out.read_bytes())
  self.cmd("preview",dict(basis=self.base,latest=pt,dynamic_plan=plan,patch=color,output=str(self.root/"reject-override.blend")),tool="studio.delta_cli",fail="REBASE_CONFLICT DYNAMIC_HALO")
  self.assertFalse((self.root/"reject-override.blend").exists())
  # Reverse order: reservation still serializes. The existing native
  # material rebase verifies its actual unchanged write/dependencies, and
  # preserves the accepted color bytes if a later material operation is allowed.
  colorout=self.root/"color-first.blend";r=self.cmd("preview",dict(basis=self.base,latest=self.base,dynamic_plan=plan,patch=color,output=str(colorout)),tool="studio.delta_cli")
  cp=dict(commit="f"*40,branch="work/component-"+"f"*32,model_sha256=r["sha256"]);self.model.path(cp).write_bytes(colorout.read_bytes())
  final=self.root/"color-then-material.blend";r=self.cmd("preview",dict(basis=self.base,latest=cp,scope=["overridemat"],patch=mat,output=str(final)),tool="studio.delta_cli")
  fp=dict(commit="b"*40,branch="work/component-"+"b"*32,model_sha256=r["sha256"]);self.model.path(fp).write_bytes(final.read_bytes())
  current=self.delta.run(fp);self.assertEqual(current["whole_color"]["values"]["0"],color["operations"][0]["value"]);self.assertEqual(current["overridemat"]["values"]["0"],mat["operations"][0]["value"]["semantic"])
  # Actual OBJECT-linked node vector provenance is coordinate-protected.
  script=self.root/"override-coordinate.py";script.write_text("""import bpy,sys
sys.path.insert(0,sys.argv[-1])
from adapters.blender_blocks import coordinate_attributes
m=bpy.data.meshes['Head'];t=bpy.data.materials['Override shader'].node_tree
a=t.nodes.new('ShaderNodeAttribute');a.attribute_name='Tint';im=t.nodes.new('ShaderNodeTexImage');im.image=bpy.data.images.new('Fixture',2,2);t.links.new(a.outputs['Color'],im.inputs['Vector'])
assert 'Tint' in coordinate_attributes(m)
""")
  r=subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(self.root/"seed.blend"),"--python-exit-code","2","-P",str(script),"--",str(ROOT)],capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stderr)
  print("Actual OBJECT-linked override material included in read closure, conflict with writer, material-first stale reapply rejected, override-linked coordinate attribute protected",flush=True)
if __name__=="__main__":unittest.main(defaultTest=["LocalColor.test_four_parallel_integration","LocalColor.test_actual_corner_and_stale","LocalColor.test_local_color_reapply_two","LocalColor.test_object_material_override_dependency"],verbosity=2)

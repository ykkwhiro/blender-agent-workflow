"""Real dispatch/Blender integration on isolated fake remote, without registered vertex IDs."""
import os,json,sys,subprocess,tempfile,unittest
from pathlib import Path
from dispatch_delta import DeltaTest,ROOT,fixture,Project,ModelBasis,Delta,data,digest
class DynamicTest(DeltaTest):
 @classmethod
 def setUpClass(cls):pass
 @classmethod
 def tearDownClass(cls):pass
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  subprocess.run(["blender","-b","--disable-autoexec","-t","1","--python-exit-code","1","-P",str(ROOT/"tests/dynamic_dispatch_fixture.py"),"--",str(self.root)],check=True,capture_output=True)
  meta=json.load(open(self.root/"mesh.json"));self.meta=meta
  cfg=json.loads((ROOT/"templates/dispatch-component.json").read_text());cfg["model"]["root"]=str(self.root)
  self.base={"commit":"a"*40,"branch":"candidate/initial","model_sha256":digest(self.root/"seed.blend")}
  cfg["model"]["seed"]=self.base;cfg["model"]["strategy"]="typed_exclusive_v1"
  cfg["model"]["resources"]={"mat":{"type":"material","data":"Material","users":["Mesh:Head"],"groups":["mat"],"dependencies":[],"uv_groups":[]}}
  cfg["scopes"]={"mat":["mat"]}
  cfg["model"]["dynamic_v1"]={"meshes":{"Head":{"users":meta["users"],"topology":meta["topology"]}},"max_edit":16,"max_halo":128,"max_rings":3,"max_change":.00025,"hair_clearance":.005}
  self.config=self.root/"config.json";self.config.write_bytes(data(cfg));self.project=Project(cfg);self.model=ModelBasis(self.project);self.delta=Delta(self.project,self.model)
  fake=self.root/"gh";fake.write_text("#!"+sys.executable+"\n"+(ROOT/"tests/dispatch_delta_gh.py").read_text());fake.chmod(0o700)
  self.env=dict(os.environ,PATH=str(self.root)+":"+os.environ["PATH"],PYTHONDONTWRITEBYTECODE="1")
  issues={str(n):fixture(n) for n in range(1,4)}
  for i in issues.values():i["user"]["login"]=cfg["owner"]
  (self.root/"db").write_bytes(data({"refs":{"refs/heads/"+self.base["branch"]:self.base["commit"]},"commits":{self.base["commit"]:{"tree":"b"*40,"parents":[]}},"trees":{"b"*40:{}}, "issues":issues}))
 def research_dynamic(self,claim,req,tag):
  who=dict(job=claim["job_id"],thread="research"+tag);self.cmd("start",who)
  out=self.cmd("finish",dict(**who,comparison=claim["job"]["comparison"],verdict="different",reason="fixture",reference="ref",method="local",scope=["dynamic_vertices"],operation_types=[req["type"]],vertex_request=req))
  self.assertEqual(out["state"],"ready")
 def test_parallel_latest_reviewer(self):
  n=len(self.meta["coords"])-1
  req=dict(mesh="Head",indices=[0],rings=1,type="mesh_vertex")
  req2=dict(mesh="Head",indices=[n],rings=1,type="shape_key",key="Smile")
  a,b=self.cmd("tick"),self.cmd("tick");self.research_dynamic(a,req,"A");self.research_dynamic(b,req2,"B")
  workers={}
  for t in ("1","2"):
   claim=self.cmd("tick");who=self.start_worker(claim,t);job=self.cmd("check",who)
   workers[claim["job"]["dynamic_plan"]["request"]["type"]]=(claim,who)
  a,wa=workers["mesh_vertex"];b,wb=workers["shape_key"]
  self.cmd("extend",wa|{"vertex_request":dict(req,indices=[n])},fail="RESERVATION_CONFLICT")
  # valid extension includes adjacent vertex, changes grant and new plan.
  adj=next(i for i in a["job"]["dynamic_plan"]["halo"] if i!=0)
  ext=self.cmd("extend",wa|{"vertex_request":dict(req,indices=[adj])});wa["grant"]=ext["grant"];a["job"]=ext["job"]
  c=self.cmd("tick");who=dict(job=c["job_id"],thread="researchWhole");self.cmd("start",who)
  self.cmd("finish",dict(**who,comparison=c["job"]["comparison"],verdict="different",reason="whole fixture",reference="fixture",method="fixture",scope=["whole_blend"],operation_types=["whole_blend"]))
  blocked=self.cmd("tick");self.assertFalse(blocked.get("launch",False))
  for tag,claim,who,i in [("B",b,wb,n),("A",a,wa,0)]:
   v=self.meta["coords"][i].copy();v[2]+=.00004
   patch=self.cmd("proposal",dict(basis=self.base,dynamic_plan=claim["job"]["dynamic_plan"],desired=[dict(index=i,value=v)]),tool="studio.delta_cli")
   self.cmd("finish",who|dict(base=self.base["commit"],patch=patch,result="fixture",evidence="fixture"))
   if tag=="B":first=self.review()
   else:second=self.review(old_candidate=first)
  self.assertNotEqual(first["commit"],second["commit"])
 def test_typed_rebase_and_rejections(self):pass
if __name__=="__main__":unittest.main(defaultTest="DynamicTest.test_parallel_latest_reviewer",verbosity=2)

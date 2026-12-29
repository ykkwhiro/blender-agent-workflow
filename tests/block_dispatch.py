"""Real local dispatch + Blender, fake remote. No vertex policy required."""
import unittest,tempfile,os,sys,subprocess,json
from pathlib import Path
from dispatch_delta import DeltaTest,ROOT,fixture,Delta,ModelBasis,Project,data,digest
class BlockTest(DeltaTest):
 @classmethod
 def setUpClass(cls): pass
 @classmethod
 def tearDownClass(cls): pass
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  subprocess.run(["blender","-b","-t","1","--disable-autoexec","--python-exit-code","2","-P",str(ROOT/"tests/block_dispatch_fixture.py"),"--",str(self.root)],check=True,capture_output=True,timeout=60)
  cfg=json.loads((ROOT/"templates/dispatch-component.json").read_text());cfg["model"]["root"]=str(self.root)
  self.base={"commit":"a"*40,"branch":"candidate/initial","model_sha256":digest(self.root/"seed.blend")}
  cfg["model"]["seed"]=self.base
  cfg["model"]["resources"]={
    "mat":{"type":"material","data":"MaterialA","users":["Mesh:MeshA"],"groups":["mat"],"dependencies":[],"uv_groups":[]},
    "img":{"type":"image","data":"Texture","users":["material:MaterialB"],"groups":["img"],"dependencies":[],"uv_groups":["uv:MeshB"]},
    "dependent":{"type":"material","data":"MaterialB","users":["Mesh:MeshB"],"groups":["dependent"],"dependencies":["image:Texture"],"uv_groups":["uv:MeshB"]}}
  cfg["scopes"]={k:[k] for k in cfg["model"]["resources"]}
  self.config=self.root/"config.json";self.config.write_bytes(data(cfg));self.project=Project(cfg)
  self.model=ModelBasis(self.project);self.delta=Delta(self.project,self.model)
  fake=self.root/"gh";fake.write_text("#!"+sys.executable+"\n"+(ROOT/"tests/dispatch_delta_gh.py").read_text());fake.chmod(0o700)
  self.env=dict(os.environ,PATH=str(self.root)+":"+os.environ["PATH"],PYTHONDONTWRITEBYTECODE="1")
  issues={str(n):fixture(n) for n in range(1,3)}
  for i in issues.values():i["user"]["login"]=cfg["owner"]
  db={"refs":{"refs/heads/"+self.base["branch"]:self.base["commit"]},"commits":{self.base["commit"]:{"tree":"b"*40,"parents":[]}},"trees":{"b"*40:{}},"issues":issues}
  (self.root/"db").write_bytes(data(db))
 def test_parallel_latest_reviewer(self):
  self.cmd("preflight",self.base,tool="studio.delta_cli")
  a,b=self.cmd("tick"),self.cmd("tick")
  self.research(a,"mat","mat");self.research(b,"img","img")
  workers={}
  for tag in ("1","2"):
   claim=self.cmd("tick");workers[claim["job"]["scope"][0]]=(claim,self.start_worker(claim,tag))
  m,wm=workers["mat"];im,wi=workers["img"]
  assert m["job"]["base"]==im["job"]["base"]
  self.cmd("extend",wm|{"scope":["dependent"]},fail="RESERVATION_CONFLICT")
  expected={}
  for scope,job,who in [("img",im,wi),("mat",m,wm)]:
   worker=self.root/(scope+"-worker.blend")
   patch=self.cmd("extract",{"basis":self.base,"scope":[scope],"worker_file":str(worker),"worker_sha256":digest(worker)},tool="studio.delta_cli")["patch"]
   expected[scope]=patch["operations"][0]["value"]["semantic"]
   self.cmd("finish",who|{"base":self.base["commit"],"patch":patch,"result":"fixture","evidence":"fixture"})
   if scope=="img":first=self.review();self.assertTrue(self.cmd("check",wm)["valid"])
   else:second=self.review(old_candidate=first)
  state=self.delta.run(second)
  self.assertEqual(state["img"]["values"]["0"],expected["img"])
  self.assertEqual(state["mat"]["values"]["0"],expected["mat"])
 def test_typed_rebase_and_rejections(self): pass
if __name__=="__main__":unittest.main(defaultTest="BlockTest.test_parallel_latest_reviewer",verbosity=2)

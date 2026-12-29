"""Independent generic model: actual scheduler from dynamic XYZ+image ticket
to old-base worker patches, exact latest combined independent reviewer."""
import sys,subprocess,json,unittest
from pathlib import Path
from block_dispatch import BlockTest,ROOT,Project,ModelBasis,Delta,data,digest
from studio.api import jsonfile
class CrossTest(BlockTest):
 def setUp(self):
  super().setUp()
  expr='import sys,bpy;sys.path.insert(0,'+repr(str(ROOT))+');from adapters.blender_delta_runner import hashval,mesh_guard,users;from studio.api import data;from pathlib import Path;m=bpy.data.meshes["MeshA"];Path('+repr(str(self.root/"mesh-meta.json"))+').write_bytes(data(dict(users=users(m),topology=hashval(mesh_guard(m)),coord=list(m.vertices[0].co))))'
  subprocess.run(["blender","-b","--disable-autoexec","-t","1",str(self.root/"seed.blend"),"--python-exit-code","1","--python-expr",expr],check=True,capture_output=True)
  meta=jsonfile(self.root/"mesh-meta.json");self.coord=meta.pop("coord")
  cfg=jsonfile(self.config);cfg["model"]["dynamic_v1"]=dict(meshes={"MeshA":meta},max_edit=16,max_halo=64,max_rings=2,max_change=.00025,hair_clearance=.005)
  self.config.write_bytes(data(cfg));self.project=Project(cfg);self.model=ModelBasis(self.project);self.delta=Delta(self.project,self.model)
 def test_parallel_latest_reviewer(self):
  a,b=self.cmd("tick"),self.cmd("tick")
  who=dict(job=a["job_id"],thread="researchXYZ");self.cmd("start",who)
  q=dict(mesh="MeshA",indices=[0],rings=1,type="mesh_vertex")
  self.cmd("finish",who|dict(comparison=a["job"]["comparison"],verdict="different",reason="fixture XYZ",reference="fixture",method="local",scope=["dynamic_vertices"],operation_types=["mesh_vertex"],vertex_request=q))
  self.research(b,"img","image")
  workers={}
  for t in ["1","2"]:
   c=self.cmd("tick");workers[c["job"]["scope"][0]]=(c,self.start_worker(c,t))
  a,wa=workers["dynamic_vertices"];b,wb=workers["img"];assert a["job"]["base"]==b["job"]["base"]
  f=self.root/"img-worker.blend";ip=self.cmd("extract",dict(basis=self.base,scope=["img"],worker_file=str(f),worker_sha256=digest(f)),tool="studio.delta_cli")["patch"]
  v=self.coord.copy();v[2]+=.00004;xp=self.cmd("proposal",dict(basis=self.base,dynamic_plan=a["job"]["dynamic_plan"],desired=[dict(index=0,value=v)]),tool="studio.delta_cli")
  self.cmd("finish",wb|dict(base=self.base["commit"],patch=ip,result="image",evidence="fixture"));first=self.review()
  self.cmd("finish",wa|dict(base=self.base["commit"],patch=xp,result="XYZ",evidence="fixture"));second=self.review(old_candidate=first)
  self.assertEqual(self.delta.run(second)["img"]["values"]["0"],ip["operations"][0]["value"]["semantic"])
  from adapters.dynamic_vertices import Dynamic
  now=Dynamic(self.project,self.model).prepare(second,q)
  self.assertNotEqual(now["dependency"],xp["plan"]["dependency"])
  print("PASS latest combined independent review and stale candidate rejection",flush=True)
if __name__=="__main__":unittest.main(defaultTest="CrossTest.test_parallel_latest_reviewer",verbosity=2)

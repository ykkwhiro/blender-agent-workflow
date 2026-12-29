"""Real locked REST/Blender lifecycle for atomic whole dependency evolution."""
import json,subprocess,sys,unittest,shutil
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from receipt_repair_test import Repair
from dispatch_drill import fixture
from dispatch_delta import ROOT,data,digest
from studio.project import Project
from studio.basis import ModelBasis
from studio.whole_dependency_migration import validate_pair
class Dependency(Repair):
 def setUp(self):
    super().setUp()
    cfg=self.project.cfg;cfg["model"]["strategy"]="typed_exclusive_v1"
    self.config.write_bytes(data(cfg));self.project=Project(cfg);self.model=ModelBasis(self.project)
    new=deepcopy(cfg);s=new["model"]["resources"]["mat"];s["dependencies"]=["image:NewPacked","node_group:NewShader"];s["uv_groups"]=["uv:MeshA"]
    self.new=Project(new);self.target=self.root/"target.json";self.target.write_bytes(data(new))
 def cli(self,job,*,apply=False,expected=None,callback=None,fail=None,extra=()):
    args=[sys.executable,"-m","studio.whole_dependency_migration","--source",str(self.config),"--target",str(self.target),
          "--review-job",job,"--approval-reference","Fixture explicit approval"]
    if apply:args+=["--apply","--old-launcher-stopped","--user-approved","--expected-plan",expected]
    p=subprocess.run(args+list(extra),input=data(callback or {}),capture_output=True,env=self.env,cwd=ROOT,timeout=240)
    out=json.loads(p.stdout)
    if fail:self.assertEqual(p.returncode,2,out);self.assertIn(fail,out["error"])
    else:self.assertEqual(p.returncode,0,(out,p.stderr.decode()))
    return out
 def test_config(self):
    self.assertEqual(validate_pair(self.project,self.new)["mat"]["dependencies"],["image:NewPacked","node_group:NewShader"])
    for mut in ("scope","group","user","removed","root","resource","uv_only","quality"):
      x=deepcopy(self.new.cfg)
      if mut=="scope":x["scopes"]["mat"]=["img"]
      if mut=="group":x["model"]["resources"]["mat"]["groups"]=["other"]
      if mut=="user":x["model"]["resources"]["mat"]["users"]=["Mesh:MeshB"]
      if mut=="removed":x["model"]["resources"]["dependent"]["dependencies"]=[]
      if mut=="root":x["model"]["root"]="/tmp/elsewhere"
      if mut=="resource":x["model"]["resources"]["mat"]["data"]="MaterialB"
      if mut=="uv_only":x["model"]["resources"]["mat"]["dependencies"]=[]
      if mut=="quality":x["quality_v1"]["conditions"][0]["samples"]=2
      with self.assertRaises(ValueError,msg=mut):validate_pair(self.project,Project(x))
 def prepare_review(self,dependency=True):
    a=self.claim_role("inspection");self.cmd("finish",self.start_job(a,"inspect")|{"findings":[]})
    db=self.db();i=fixture(1);i["user"]["login"]=self.project.owner;db["issues"]["1"]=i;(self.root/"db").write_bytes(data(db))
    s=self.claim_role("screen");who=self.start_job(s,"triage")
    self.cmd("finish",who|dict(comparison=s["job"]["comparison"],verdict="different",target=None,reason="new"))
    r=self.claim_role("research");who=self.start_job(r,"research")
    self.cmd("finish",who|dict(comparison=r["job"]["comparison"],verdict="different",reason="dependency shift",
      reference="fixture",method="whole approved candidate",scope=["whole_blend"],operation_types=["whole_blend"]))
    w=self.claim_role("worker");who=self.start_worker(w,"appearance")
    if dependency:subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(self.root/"seed.blend"),"--python-exit-code","2","-P",str(ROOT/"tests/whole_dependency_fixture.py"),"--",str(self.root)],check=True,capture_output=True,timeout=60)
    file=self.root/("dependency-candidate.blend" if dependency else "mat-worker.blend");cand=dict(commit="c"*40,branch=w["job"]["branch"],model_sha256=digest(file))
    dest=self.model.path(cand);dest.parent.mkdir(exist_ok=True);shutil.copyfile(file,dest)
    db=self.db();db["refs"]["refs/heads/"+cand["branch"]]=cand["commit"];db["commits"][cand["commit"]]=dict(tree="b"*40,parents=[self.base["commit"]]);(self.root/"db").write_bytes(data(db))
    self.cmd("finish",who|dict(base=self.base["commit"],candidate=cand,changed=["whole_blend"],result="appearance",evidence="validated"))
    review=self.claim_role("review");self.cmd("start",dict(job=review["job_id"],thread=who["thread"]),fail="INDEPENDENT_THREAD_REQUIRED")
    who=self.start_job(review,"independent-reviewer")
    return review,who|dict(base=self.base["commit"],candidate=cand,verdict="pass",result="quality accepted",
                              quality_receipt_sha256=review["job"]["quality_receipt_sha256"])
 def test_ordinary_compatible_whole(self):
    review,callback=self.prepare_review(dependency=False)
    ref,before=self.tip();result=self.cmd("finish",callback)
    self.assertTrue(result["advanced"]);_,after=self.tip()
    self.assertEqual(after["project"],self.project.identity)
    self.assertEqual(after["basis"],callback["candidate"])
    self.assertEqual(after["seq"],before["seq"]+1)
    self.assertNotIn("dependency_transition",self.cmd("queue")["records"]["1"])
    print("PASS ordinary compatible whole promotion keeps old config",flush=True)
 def test_atomic(self):
    review,callback=self.prepare_review();job=review["job_id"];ref,before=self.tip()
    self.cmd("finish",callback,fail="DEPENDENCY_PROBE_FAILED")
    self.assertEqual(self.tip(),(ref,before))
    plan=self.cli(job);self.assertEqual(self.tip(),(ref,before))
    self.assertEqual(plan["proof"]["added_ids"],["image:NewPacked","node_group:NewShader"])
    h=plan["plan_sha256"]
    # Directly falsify the local historical predecessor while preserving the
    # current running receipt. The new path must not infer a real start.
    db=self.db()
    for key in ("review_assigned_snapshot","worker_assigned_snapshot"):
        snap=deepcopy(db);rev=plan["history"][key];tree=snap["commits"][rev]["tree"]
        stored=snap["trees"][tree]["tree"][0];board=json.loads(stored["content"])
        board["active"]={}
        stored["content"]=data(board).decode();(self.root/"db").write_bytes(data(snap))
        self.cli(job,fail="DEPENDENCY_")
        (self.root/"db").write_bytes(data(db))
        self.assertEqual(self.tip(),(ref,before))
    self.cli(job,callback=callback,extra=("--apply","--expected-plan",h),fail="DEPENDENCY_APPROVAL_REQUIRED")
    self.cli(job,apply=True,expected="0"*64,callback=callback,fail="DEPENDENCY_PLAN_STALE")
    self.cli(job,apply=True,expected=h,callback=callback|{"thread":"wrong"},fail="DEPENDENCY_REVIEW_CALLBACK")
    self.cli(job,apply=True,expected=h,callback=callback|{"verdict":"revise"},fail="DEPENDENCY_REVIEW_CALLBACK")
    self.cli(job,apply=True,expected=h,callback=callback|{"quality_receipt_sha256":"0"*64},fail="DEPENDENCY_REVIEW_CALLBACK")
    self.assertEqual(self.tip(),(ref,before))
    # Two independently prepared apply callers cannot both advance the ref.
    def apply_once(_):
        args=[sys.executable,"-m","studio.whole_dependency_migration","--source",str(self.config),"--target",str(self.target),
              "--review-job",job,"--approval-reference","Fixture explicit approval","--apply","--old-launcher-stopped",
              "--user-approved","--expected-plan",h]
        return subprocess.run(args,input=data(callback),capture_output=True,env=self.env,cwd=ROOT,timeout=240)
    with ThreadPoolExecutor(max_workers=2) as pool: attempts=list(pool.map(apply_once,range(2)))
    self.assertEqual(sorted(p.returncode for p in attempts),[0,2],[(p.stdout,p.stderr) for p in attempts])
    out=json.loads(next(p.stdout for p in attempts if p.returncode==0))
    self.assertTrue(out["advanced"] and out["receipt_verified"])
    error=json.loads(next(p.stdout for p in attempts if p.returncode==2))["error"]
    self.assertTrue(any(k in error for k in ("CONFIG_MISMATCH","DEPENDENCY_SOURCE_CHANGED","WRITE_CONFLICT_OR_UNKNOWN","SNAPSHOT_CHANGED","DEPENDENCY_PLAN_STALE")),error)
    print("PASS exactly one atomic commit against competing reviewed apply",flush=True)
    _,after=self.tip();self.assertEqual(after["seq"],before["seq"]+1);self.assertEqual(after["basis"],callback["candidate"])
    self.assertEqual(after["project"],self.new.identity);self.assertEqual(after["active"],{})
    for k,v in before["inspection_events"].items():self.assertEqual(after["inspection_events"][k],v)
    self.cmd("queue",fail="CONFIG_MISMATCH")
    self.config.write_bytes(data(self.new.cfg));q=self.cmd("queue")
    self.assertEqual(q["project"],self.new.identity);self.assertEqual(q["basis"],callback["candidate"])
    self.assertEqual(q["records"]["1"]["state"],"reviewed")
    self.assertEqual(q["next"]["role"],"inspection")
    print("PASS atomic basis + identity promotion, worker grant/review independence, false callbacks and old config fence",flush=True)
if __name__=="__main__":unittest.main(defaultTest=["Dependency.test_config","Dependency.test_atomic","Dependency.test_ordinary_compatible_whole"],verbosity=2)

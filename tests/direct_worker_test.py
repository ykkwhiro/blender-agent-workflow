"""Real CLI + Blender isolated fake GitHub: direct worker, conflict, fallback, dynamic reservation."""
import json,unittest,sys,subprocess
from concurrent.futures import ThreadPoolExecutor
from workflow_test import Workflow
from dynamic_dispatch import DynamicTest
from studio.api import data,digest,jsonfile
from studio.project import Project
from studio.basis import ModelBasis
from adapters.blender_delta import Delta
from dispatch_drill import fixture

class Mixin:
 def enable(self,*,dynamic=False):
  cfg=jsonfile(self.config);old=Project(cfg)
  if dynamic:
   cfg["workflow_v1"]={"perspectives":["overall"],"max_findings":4}
   ref=self.root/"reference.txt";ref.write_text("neutral fixture reference")
   cfg["quality_v1"]={"conditions":[dict(name="front",scene="Scene",camera="Camera",lighting="fixed",reference=str(ref),reference_sha256=digest(ref),percentage=100,samples=1)]}
   cfg["capacity"].update(inspection=1,screen=1);cfg["total_limit"]=6
  cfg["direct_worker_v1"]=True
  self.config.write_bytes(data(cfg));self.project=Project(cfg);self.model=ModelBasis(self.project);self.delta=Delta(self.project,self.model)
  if not dynamic:self.assertEqual(old.identity,self.project.identity)
  self.assertTrue(self.cmd("capabilities")["capabilities"]["direct_worker_planning"]["enabled"])
 def claim_role(self,role):
  a=self.cmd("tick")
  for _ in range(60):
   if a.get("launch"):break
   self.assertTrue(a.get("poll"),a);a=self.cmd("tick")
  self.assertEqual(a["job"]["role"],role,a)
  return a
 def simple_issues(self,nums):
  db=jsonfile(self.root/"db");db["issues"]={str(n):fixture(n) for n in nums}
  for i in db["issues"].values():
   i["user"]["login"]=self.project.owner;i["body"]=i["body"].replace("isolate factors #202 #101","isolate local factors")
  (self.root/"db").write_bytes(data(db))
  ins=self.claim_role("inspection");who={"job":ins["job_id"],"thread":"inspector"}
  self.cmd("start",who);self.cmd("finish",who|{"findings":[]})
 def screen(self,tag,verdict="different",target=None):
  s=self.claim_role("screen");who={"job":s["job_id"],"thread":"screen-"+tag}
  self.cmd("start",who)
  self.cmd("finish",who|dict(comparison=s["job"]["comparison"],verdict=verdict,target=target,reason="fixture screen"))
  return s["job"]["issue"]
 def planning(self,tag):
  claim=self.claim_role("worker");self.assertTrue(claim["job"]["planning"]);self.assertFalse(claim["job"]["allow_edit"])
  who={"job":claim["job_id"],"thread":"planner-"+tag}
  start=self.cmd("start",who);j=start["job"]
  self.assertTrue(start["run"]);self.assertIsNone(start["grant"]);self.assertFalse(j["allow_edit"]);self.assertIsNone(j["branch"])
  self.assertFalse(self.cmd("check",who)["allow_edit"])
  pinned={k:j[k] for k in ("expected_seq","basis","comparison")}
  return who,pinned
 def plan(self,who,pinned,scope,typ,extra=None):
  return who|pinned|dict(reference="fixture reference",method="local verified edit",scope=[scope],operation_types=[typ])|(extra or {})

class TestDirect(Mixin,Workflow):
 def setUp(self):
  super().setUp();self.enable()
 def test_direct_full(self):
  a=self.claim_role("inspection");n=self.findings(a,"inspector-real")
  self.assertEqual(self.screen("1"),n)
  who,pin=self.planning("1");plan=self.plan(who,pin,"mat","material")
  self.cmd("finish",who|{"grant":"forged","base":self.base["commit"],"patch":{},"result":"bad","evidence":"bad"},fail="PLANNING_HAS_NO_GRANT")
  self.cmd("extend",who|{"scope":["mat"]},fail="PLANNING_READ_ONLY")
  self.cmd("prepare-worker",plan|{"thread":"wrong"},fail="WRONG_THREAD")
  self.cmd("prepare-worker",plan|{"expected_seq":0},fail="STALE_PLANNING_SEQ")
  self.cmd("prepare-worker",plan|{"comparison":"x"*64},fail="STALE_PLANNING_INPUT")
  self.cmd("prepare-worker",plan|{"basis":self.base|{"commit":"b"*40}},fail="STALE_PLANNING_INPUT")
  self.cmd("prepare-worker",plan|{"operation_types":["invalid"]},fail="PLANNING_UNSUPPORTED_OPERATION")
  self.cmd("prepare-worker",plan|{"scope":["not_registered"]},fail="SCOPE")
  self.cmd("prepare-worker",plan|{"scope":["img"]},fail="PLANNING_OPERATION_NOT_SUPPORTED_IN_SCOPE")
  def race(_):
   try:return self.cmd("prepare-worker",plan)
   except AssertionError as e:
    self.assertTrue(any(x in str(e) for x in ("STALE_GRANT","WRITE_CONFLICT_OR_UNKNOWN","PENDING_COMMENT","SNAPSHOT_CHANGED","POST_CAS_UNCERTAIN")),str(e));return None
  with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(race,range(2)))
  wins=[r for r in results if r and r.get("edit_ready")];self.assertEqual(len(wins),1,results)
  grant=wins[0];self.assertEqual(grant["job_id"],who["job"]);self.assertTrue(grant["job"]["allow_edit"])
  ww=who|{"grant":grant["grant"]}
  self.cmd("prepare-worker",plan,fail="STALE_GRANT")
  self.cmd("check",ww|{"grant":"bogus"},fail="STALE_GRANT")
  self.assertTrue(self.cmd("check",ww)["allow_edit"])
  file=self.root/"mat-worker.blend";patch=self.cmd("extract",dict(basis=self.base,scope=["mat"],worker_file=str(file),worker_sha256=digest(file)),tool="studio.delta_cli")["patch"]
  self.cmd("finish",ww|dict(base=self.base["commit"],patch=patch,result="fixture edit",evidence="fixture"))
  review=self.claim_role("review");job=review["job"]
  self.cmd("start",{"job":review["job_id"],"thread":who["thread"]},fail="INDEPENDENT_THREAD_REQUIRED")
  rw=self.start_job(review,"reviewer")
  result=dict(base=job["base"],candidate=job["candidate"],verdict="pass",result="compare")
  self.cmd("finish",rw|result,fail="QUALITY_RECEIPT_REQUIRED")
  self.cmd("finish",rw|result|{"candidate":self.base,"quality_receipt_sha256":job["quality_receipt_sha256"]},fail="NO_MATCHING_CANDIDATE")
  actual=self.cmd("finish",rw|result|{"quality_receipt_sha256":job["quality_receipt_sha256"]})
  self.assertTrue(actual["advanced"]);self.assertNotEqual(actual["basis"],self.base)
  print("PASS real inspection -> screen -> read-only worker -> same-job/actor CAS grant (one concurrent winner) -> Blender material edit -> independent quality review")
 def test_conflict_research_and_duplicate(self):
  self.simple_issues([1,2,3,4]);first=self.screen("first");w1,p1=self.planning("1")
  g=self.cmd("prepare-worker",self.plan(w1,p1,"img","image"));self.assertTrue(g["edit_ready"])
  second=self.screen("second");w2,p2=self.planning("2")
  waiting=self.cmd("prepare-worker",self.plan(w2,p2,"dependent","material"))
  self.assertEqual(waiting["state"],"ready");self.assertNotIn("grant",waiting);self.assertFalse(waiting["run"])
  stat=self.cmd("queue");self.assertEqual(stat["blocked"][second],"reservation_conflict")
  self.assertEqual(len(stat["active_jobs"]),1)
  self.cmd("check",w1|{"grant":g["grant"]})
  third=self.screen("third");w3,p3=self.planning("3")
  fallback=self.cmd("finish",w3|p3|{"verdict":"research","reason":"specialist analysis required"})
  self.assertEqual(fallback["state"],"research_wait");self.assertNotIn("grant",fallback)
  fourth=self.screen("fourth","same",first);stat=self.cmd("queue")
  research=self.claim_role("research");self.assertEqual(research["job"]["issue"],third)
  self.cmd("start",{"job":research["job_id"],"thread":w3["thread"]},fail="INDEPENDENT_THREAD_REQUIRED")
  self.start_job(research,"specialist");stat=self.cmd("queue")
  self.assertEqual(stat["records"][fourth]["state"],"duplicate")
  self.assertNotIn(fourth,[o["issue"] for o in stat["queue"]])
  active=next(r for r in stat["active_jobs"] if r["job"]==w1["job"])
  self.cmd("release",{"job":w1["job"],"seq":stat["records"][first]["seq"],"reason":"fixture release"})
  reassigned=self.claim_role("worker");self.assertEqual(reassigned["job"]["issue"],second);self.assertFalse(reassigned["job"].get("planning",False))
  self.assertNotEqual(reassigned["job_id"],w2["job"])
  print("PASS UV/image dependency conflict releases grantless planner, same ticket safely reassigns; explicit specialty research, duplicate never enters worker")

 def test_unrelated_and_related_change(self):
  self.simple_issues([1,2,3]);first=self.screen("first");w1,p1=self.planning("1")
  second=self.screen("second");w2,p2=self.planning("2")
  third=self.screen("third","same",second)
  # A verified duplicate changes the comparison corpus, but only the linked
  # second worker's actual inputs. The first must keep its current plan.
  g=self.cmd("prepare-worker",self.plan(w1,p1,"mat","material"))
  self.assertTrue(g["edit_ready"])
  stale=self.cmd("prepare-worker",self.plan(w2,p2,"img","image"))
  self.assertEqual(stale["event"],"stale_planning");self.assertEqual(stale["state"],"screened")
  self.assertNotIn("grant",stale)
  next_=self.claim_role("worker");self.assertEqual(next_["job"]["issue"],second);self.assertTrue(next_["job"]["planning"])
  self.assertEqual(self.cmd("queue")["records"][third]["state"],"duplicate")
  print("PASS unrelated duplicate does not stop authorized planning; actual linked dependency change requires fresh plan, not redundant screen")

 def test_waiting_link_change(self):
  self.simple_issues([1,2,3]);first=self.screen("first");w1,p1=self.planning("1")
  g=self.cmd("prepare-worker",self.plan(w1,p1,"img","image"));self.assertTrue(g["edit_ready"])
  second=self.screen("second");w2,p2=self.planning("2")
  self.assertEqual(self.cmd("prepare-worker",self.plan(w2,p2,"dependent","material"))["state"],"ready")
  third=self.screen("third","same",second)
  stat=self.cmd("queue")
  self.cmd("release",{"job":w1["job"],"seq":stat["records"][first]["seq"],"reason":"fixture release"})
  next_=self.claim_role("worker");self.assertEqual(next_["job"]["issue"],second)
  self.assertTrue(next_["job"]["planning"]);self.assertFalse(next_["job"]["allow_edit"])
  self.assertEqual(next_["job"]["scope"],[])
  self.assertEqual(self.cmd("queue")["records"][third]["state"],"duplicate")
  print("PASS real waiting direct plan with new linked duplicate re-enters planning, never receives stale edit grant")

class TestDynamic(Mixin,DynamicTest):
 def setUp(self):super().setUp();self.enable(dynamic=True)
 def test_dynamic(self):
  self.simple_issues([1]);self.screen("dynamic");who,pin=self.planning("dynamic")
  # No static scope/resource on this mesh's vertices; use runtime indices.
  req=dict(mesh="Head",indices=[0],rings=1,type="mesh_vertex")
  self.cmd("prepare-worker",self.plan(who,pin,"whole_blend","whole_blend"),fail="PLANNING_WHOLE_REQUIRES_SEPARATE_APPROVAL")
  self.cmd("prepare-worker",self.plan(who,pin,"dynamic_vertices","mesh_vertex",{"vertex_request":dict(req,mesh="unknown")}),fail="DYNAMIC")
  g=self.cmd("prepare-worker",self.plan(who,pin,"dynamic_vertices","mesh_vertex",{"vertex_request":req}))
  self.assertTrue(g["edit_ready"]);job=g["job"]
  self.assertEqual(job["strategy"],"dynamic_vertices_v1")
  adj=next(i for i in job["dynamic_plan"]["halo"] if i!=0)
  ww=who|{"grant":g["grant"]};ext=self.cmd("extend",ww|{"vertex_request":dict(req,indices=[adj])})
  self.assertNotEqual(ext["grant"],g["grant"]);self.cmd("check",ww,fail="STALE_GRANT")
  ww["grant"]=ext["grant"];v=self.meta["coords"][0].copy();v[2]+=.00004
  patch=self.cmd("proposal",dict(basis=self.base,dynamic_plan=ext["job"]["dynamic_plan"],desired=[dict(index=0,value=v)]),tool="studio.delta_cli")
  self.cmd("finish",ww|dict(base=self.base["commit"],patch=patch,result="fixture",evidence="fixture"))
  self.assertEqual(self.cmd("queue")["records"]["1"]["state"],"review_wait")
  print("PASS real unregistered vertex dynamic plan / halo reserve / same-ticket extension / old grant rejection / typed submission")

if __name__=="__main__":unittest.main(defaultTest=["TestDirect.test_direct_full","TestDirect.test_conflict_research_and_duplicate","TestDirect.test_unrelated_and_related_change","TestDirect.test_waiting_link_change","TestDynamic.test_dynamic"],verbosity=2)

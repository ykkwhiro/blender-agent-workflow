"""Full actual CLI: inspection → Issue → screen → research → native patch → exact render review → next event."""
import unittest,json,sys,subprocess
from datetime import UTC,datetime
from pathlib import Path
from block_dispatch import BlockTest,data,digest,Project,ModelBasis,Delta
from studio.api import jsonfile
class Workflow(BlockTest):
 def setUp(self):
  super().setUp();cfg=jsonfile(self.config)
  cfg["workflow_v1"]={"perspectives":["overall"],"max_findings":4}
  cfg["quality_v1"]={"conditions":[dict(name="front",scene="Scene",camera="Fixture Camera",lighting="fixed",reference=str(self.root/"texture.png"),reference_sha256=digest(self.root/"texture.png"),percentage=100,samples=1)]}
  cfg["capacity"].update(inspection=1,screen=1);cfg["total_limit"]=6
  self.config.write_bytes(data(cfg));self.project=Project(cfg);self.model=ModelBasis(self.project);self.delta=Delta(self.project,self.model)
  db=jsonfile(self.root/"db");db["issues"]={};(self.root/"db").write_bytes(data(db))
 def claim_role(self,role):
  a=self.cmd("tick")
  for _ in range(60):
   if a.get("launch"):break
   self.assertTrue(a.get("poll"),a);a=self.cmd("tick")
  self.assertEqual(a["job"]["role"],role,a)
  return a
 def start_job(self,a,thread):
  who={"job":a["job_id"],"thread":thread};self.assertTrue(self.cmd("start",who)["run"]);return who
 def findings(self,a,thread,title="Surface too rough"):
  who=self.start_job(a,thread)
  rt=dict(project=self.project.identity,observed_at=datetime.now(UTC).isoformat(),coverage="complete",mode="normal",actors=[dict(job=a["job_id"],thread=thread,role="inspection",state="running")])
  proc=subprocess.run([sys.executable,"-m","studio.monitor","--config",str(self.config),"--github-read"],input=data({"runtime":rt}),env=self.env,capture_output=True,cwd=Path(__file__).resolve().parents[1],check=True)
  monitor=json.loads(proc.stdout);self.assertEqual(monitor["metrics"]["snapshot_status"],"verified")
  self.assertEqual(monitor["metrics"]["actual_running"]["inspection"],1)
  f=dict(title=title,problem="Fixture surface finish too rough in VIEW_A.",reference="Reference image",priority="高")
  self.cmd("finish",who|{"findings":[f,f]})
  self.cmd("tick");created=self.cmd("tick");self.assertTrue(created["created_issue"])
  return created["created_issue"]
 def test_connected_pipeline(self):
  self.assertIsNone(self.cmd("queue")["basis_updated_at"])
  a=self.claim_role("inspection");self.assertEqual(a["job"]["basis"],self.base)
  n=self.findings(a,"inspect-a")
  self.assertEqual(len(jsonfile(self.root/"db")["issues"]),1)
  s=self.claim_role("screen");self.assertEqual(s["job"]["issue"],n)
  who=self.start_job(s,"screen-a")
  self.cmd("finish",who|dict(comparison=s["job"]["comparison"],verdict="different",target=None,reason="new"))
  r=self.claim_role("research");self.assertEqual(r["job"]["screen_match"],"new")
  self.research(r,"mat","a")
  w=self.claim_role("worker");ww=self.start_worker(w,"a")
  file=self.root/"mat-worker.blend";patch=self.cmd("extract",dict(basis=self.base,scope=["mat"],worker_file=str(file),worker_sha256=digest(file)),tool="studio.delta_cli")["patch"]
  self.cmd("finish",ww|dict(base=self.base["commit"],patch=patch,result="fixture edit",evidence="fixture"))
  review=self.claim_role("review");rw=self.start_job(review,"review-a");job=review["job"]
  result=dict(base=job["base"],candidate=job["candidate"],verdict="pass",result="fixture compare")
  self.cmd("finish",rw|result,fail="QUALITY_RECEIPT_REQUIRED")
  image=job["quality_receipt"]["conditions"][0]["images"]["candidate"];p=Path(image["file"]);self.assertEqual(digest(p),image["sha256"])
  raw=p.read_bytes();p.write_bytes(raw+b"tamper")
  self.cmd("finish",rw|result|{"quality_receipt_sha256":job["quality_receipt_sha256"]},fail="QUALITY_IMAGE_CHANGED")
  p.write_bytes(raw)
  queue=self.cmd("queue")
  from studio.doctor import inspect
  from launcher.review_viewer import render
  doctor=inspect(self.config,roles={k:[sys.executable] for k in self.project.roles},queue=queue)
  self.assertEqual(doctor["checks"]["quality_gate"]["status"],"verified")
  self.assertIn("data:image/png;base64,",render(queue,project=self.project,image_root=self.root))
  # Actual monitor CLI with exact remote fixture and new-role observations.
  rt=dict(project=self.project.identity,observed_at=datetime.now(UTC).isoformat(),coverage="complete",mode="normal",actors=[dict(job=review["job_id"],thread="review-a",role="review",state="running")])
  proc=subprocess.run([sys.executable,"-m","studio.monitor","--config",str(self.config),"--github-read"],input=data({"runtime":rt}),env=self.env,capture_output=True,cwd=Path(__file__).resolve().parents[1],check=True)
  mon=json.loads(proc.stdout);self.assertEqual(mon["metrics"]["snapshot_status"],"verified")
  self.assertEqual(mon["metrics"]["actual_running"],dict(worker=0,research=0,review=1,screen=0,inspection=0))
  self.assertEqual(mon["metrics"]["seq"],queue["seq"])
  advanced=self.cmd("finish",rw|result|{"quality_receipt_sha256":job["quality_receipt_sha256"]})
  self.assertTrue(advanced["advanced"])
  self.assertIsNotNone(self.cmd("queue")["basis_updated_at"])
  next_=self.claim_role("inspection");self.assertEqual(next_["job"]["basis"],advanced["basis"])
  n2=self.findings(next_,"inspect-b");self.assertNotEqual(n,n2)
  screen=self.claim_role("screen");sw=self.start_job(screen,"screen-b")
  self.cmd("finish",sw|dict(comparison=screen["job"]["comparison"],verdict="same",target=n,reason="recurrence at new baseline"))
  research=self.claim_role("research");self.assertEqual(research["job"]["screen_match"],"recurrence")
  print("PASS actual inspection/outbox/dedup/research/native edit/render review/next-basis recurrence")
 def test_migration(self):
  from studio.workflow_migration import prepare
  from studio.issue_store import initial
  c=jsonfile(self.config);old=dict(c)
  old.pop("workflow_v1");old.pop("quality_v1");old["capacity"]={k:c["capacity"][k] for k in ("worker","research","review")};old["total_limit"]=sum(old["capacity"].values())
  source=Project(old);board=initial(source)
  a,plan=prepare(source,self.project,"a"*40,board,{})
  same,again=prepare(source,self.project,"a"*40,board,{})
  self.assertEqual(a,same);self.assertEqual(plan,again);self.assertEqual(len(a["inspection_events"]),1)
  self.assertEqual(a["basis"],board["basis"])
 def test_duplicate_lost_ack(self):
  a=self.claim_role("inspection");who=self.start_job(a,"inspect-dup")
  f=dict(title="Fixture texture defect",problem="Visible color difference VIEW_A",reference="Ref A",priority="高")
  self.cmd("finish",who|{"findings":[f,f|{"title":"Same texture defect","reference":"Ref B"}]})
  (self.root/"lose-issue-ack").touch();self.cmd("tick",fail="WRITE_CONFLICT_OR_UNKNOWN")
  self.assertEqual(len(jsonfile(self.root/"db")["issues"]),1)
  first=self.cmd("tick")["created_issue"]
  screen=self.claim_role("screen");self.assertEqual(screen["job"]["issue"],first);sw=self.start_job(screen,"screen-first")
  self.cmd("tick");second=self.cmd("tick")["created_issue"]
  self.assertNotEqual(first,second);self.assertEqual(len(jsonfile(self.root/"db")["issues"]),2)
  self.assertEqual(self.cmd("finish",sw|dict(comparison=screen["job"]["comparison"],verdict="different",target=None,reason="first registered canonical"))["state"],"screened")
  research=self.claim_role("research");self.assertEqual(research["job"]["issue"],first)
  duplicate=self.claim_role("screen");self.assertEqual(duplicate["job"]["issue"],second);dw=self.start_job(duplicate,"screen-second")
  self.cmd("finish",dw|dict(comparison=duplicate["job"]["comparison"],verdict="same",target=first,reason="same open symptom"))
  # The duplicate state of a known comparison target did change. Recheck
  # rather than using stale research input, with evidence linked to canonical.
  start=self.cmd("start",dict(job=research["job_id"],thread="research-old"));self.assertEqual(start["event"],"stale_comparison")
  r=self.claim_role("research")
  self.assertEqual(len(r["job"]["input_data"]["duplicate_findings"]),1)
  self.assertEqual(r["job"]["issue"],first)
  print("PASS lost Issue POST receipt recovered without repeat, open duplicate linked to canonical research")
if __name__=="__main__":unittest.main(defaultTest=["Workflow.test_connected_pipeline","Workflow.test_duplicate_lost_ack","Workflow.test_migration"],verbosity=2)

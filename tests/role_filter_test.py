"""Real CLI/Blender, local locked REST only: temporary read-only admission."""
import json, subprocess, sys, unittest
from dispatch_delta import ROOT, data
from dispatch_drill import fixture
from receipt_repair_test import Repair
from streaming_intake_test import Streaming
from studio.api import jsonfile

class CLI:
    def filtered(self, action, roles, fail=None, x=None, extra=()):
        args=[sys.executable,"-m","studio.dispatch",action,"--config",str(self.config)]
        if action not in ("queue","check","capabilities"): args+=["--live"]
        for role in roles: args+=["--allow-role",role]
        result=subprocess.run(args+list(extra),input=data(x or {}),capture_output=True,
                              cwd=ROOT,env=self.env,timeout=180)
        out=json.loads(result.stdout)
        if fail:
            self.assertEqual(result.returncode,2,out);self.assertIn(fail,out["error"])
        else:self.assertEqual(result.returncode,0,(out,result.stderr.decode()))
        return out
    def add_issues(self,*nums):
        db=jsonfile(self.root/"db")
        for n in nums:
            issue=fixture(n);issue["user"]["login"]=self.project.owner
            db["issues"][str(n)]=issue
        (self.root/"db").write_bytes(data(db))
    def screen(self,n):
        a=self.filtered("tick",["screen"])
        self.assertEqual((a["job"]["role"],a["job"]["issue"]),("screen",str(n)))
        who=self.start_job(a,"screen-"+str(n))
        self.cmd("finish",who|dict(comparison=a["job"]["comparison"],verdict="different",
                                  target=None,reason="distinct observation"))
        return a

class Admission(CLI,Repair):
    def test_preserve_ready_and_active_research(self):
        # Complete the initial inspection; build a ready issue, then a frozen
        # active research comparison cohort with two pending screens.
        a=self.claim_role("inspection")
        self.cmd("finish",self.start_job(a,"initial-reader")|{"findings":[]})
        self.add_issues(1)
        self.screen(1)
        self.research(self.claim_role("research"),"mat","first")
        self.add_issues(2,3,4)
        self.assertEqual(self.cmd("queue")["next"]["role"],"worker")
        self.screen(2)
        r=self.filtered("tick",["research"])
        # Existing ordering within allowed roles, not the argument order.
        self.assertEqual((r["job"]["role"],r["job"]["issue"]),("research","2"))
        who=self.start_job(r,"research-active")
        ref,before=self.tip();db=self.db()
        q=self.filtered("queue",["inspection","screen","research"])
        self.assertEqual(q["normal_next"]["role"],"worker")
        self.assertEqual((q["next"]["role"],q["next"]["issue"]),("screen","3"))
        self.assertEqual(q["allowed_roles"],["inspection","research","screen"])
        self.assertEqual(self.tip(),(ref,before))
        self.assertEqual(self.filtered("queue",["research","screen"])["next"],q["next"])
        script = """
import sys
from studio.dispatch import Queue
from studio.project import load
from studio.issue_store import GitHub
q=Queue(GitHub(True,load(sys.argv[1])))
print(q.rev,flush=True)
input()
try:
    q.handle("tick",{"allowed_roles":["screen"]})
except ValueError as exc:
    assert any(code in str(exc) for code in ("WRITE_CONFLICT_OR_UNKNOWN","SNAPSHOT_CHANGED")),exc
else:
    raise AssertionError("filtered stale writer advanced state")
"""
        with subprocess.Popen([sys.executable,"-c",script,str(self.config)],cwd=ROOT,
                              env=self.env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as proc:
            try:
                self.assertEqual(proc.stdout.readline().strip(),ref)
                s=self.filtered("tick",["inspection","screen","research"])
            finally:
                proc.communicate("\n",timeout=60)
            self.assertEqual(proc.returncode,0)
        self.assertEqual((s["job"]["role"],s["job"]["issue"]),("screen","3"))
        self.assertFalse(s["job"]["allow_edit"]);self.assertFalse(s["run"])
        _,after=self.tip()
        self.assertEqual(after["seq"],before["seq"]+1)
        self.assertEqual(after["basis"],before["basis"])
        self.assertEqual(after["heads"]["1"],before["heads"]["1"])
        self.assertEqual(after["heads"]["2"],before["heads"]["2"])
        self.assertEqual(after["active"][who["job"]],before["active"][who["job"]])
        self.assertEqual(self.db()["issues"]["1"],db["issues"]["1"])
        self.assertEqual(self.db()["issues"]["2"],db["issues"]["2"])
        self.assertEqual(self.cmd("queue")["records"]["1"]["state"],"ready")
        # Screen cap remains authoritative; no bypass to a second screen.
        frozen=self.tip()
        q=self.filtered("tick",["screen"])
        self.assertFalse(q["launch"]);self.assertIsNone(q["next"])
        self.assertEqual(q["normal_next"]["role"],"worker")
        self.assertEqual(self.tip(),frozen)
        self.cmd("start",dict(job=s["job_id"],thread=who["thread"]),fail="THREAD_BUSY")
        self.start_job(s,"screen-third")
        finished=self.cmd("finish",who|dict(comparison=r["job"]["comparison"],verdict="different",target=None,
                    reason="valid frozen cohort",reference="fixture",method="typed",scope=["mat"],operation_types=["material"]))
        self.assertEqual(finished["state"],"ready")
        self.assertEqual(self.cmd("queue")["next"]["role"],"worker")
        w=self.cmd("tick");self.assertEqual(w["job"]["role"],"worker")
        self.assertNotIn("allowed_roles",w)
        print("PASS read-only screening beside ready worker and running research; frozen cohort finish remains valid",flush=True)

    def test_invalid_commands_and_pending(self):
        a=self.claim_role("inspection");self.cmd("finish",self.start_job(a,"reader")|{"findings":[]})
        self.add_issues(1);frozen=self.tip()
        for roles in ([""],["worker"],["review"],["merge"],["screen","worker"],["screen","screen"]):
            self.filtered("tick",roles,fail="ROLE_FILTER")
        self.filtered("claim-ready",["research"],fail="ROLE_FILTER_ACTION")
        self.filtered("quality-ready",["research"],fail="ROLE_FILTER_ACTION")
        self.filtered("capabilities",["screen"],fail="ROLE_FILTER_ACTION")
        self.filtered("tick",["screen"],extra=("--research-only",),fail="WORKFLOW_REQUIRES_TRUSTED_LOCAL_CONTROLLER")
        self.assertEqual(self.tip(),frozen)
        # Missing comment is still a hard stop before role selection.
        (self.root/"fail-before-comment").touch()
        self.filtered("tick",["screen"],fail="WRITE_CONFLICT_OR_UNKNOWN")
        pending=self.tip()
        self.assertEqual(self.filtered("queue",["screen","research"])["status"],"needs_repair")
        self.filtered("tick",["screen","research"],fail="PENDING_COMMENT")
        self.assertEqual(self.tip(),pending)
        print("PASS invalid/unsafe roles and incomplete comment rejected",flush=True)

class Publication(CLI,Streaming):
    def test_uncertain_post(self):
        self.initial_findings(2)
        self.publish_one()
        s=self.claim_role("screen");self.start_job(s,"triage")
        (self.root/"fail-before-issue").touch()
        self.filtered("tick",["screen","research"],fail="WRITE_CONFLICT_OR_UNKNOWN")
        before=(self.root/"db").read_bytes()
        q=self.filtered("queue",["screen","research"])
        self.assertEqual(q["status"],"needs_repair");self.assertIsNone(q["next"])
        p=self.filtered("tick",["screen","research"])
        self.assertFalse(p["launch"]);self.assertEqual(p["status"],"needs_repair")
        self.assertEqual((self.root/"db").read_bytes(),before)
        print("PASS filter cannot bypass uncertain external POST",flush=True)

if __name__=="__main__":
    unittest.main(defaultTest=["Admission.test_preserve_ready_and_active_research",
       "Admission.test_invalid_commands_and_pending","Publication.test_uncertain_post"],verbosity=2)

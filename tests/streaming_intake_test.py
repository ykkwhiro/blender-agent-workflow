"""Actual dispatch CLI / fake authenticated remote / real neutral Blender model."""
import copy
import unittest
from workflow_test import Workflow,data,jsonfile
from studio.api import sha

class Streaming(Workflow):
    def initial_findings(self,n=5):
        # Fixture permits five findings for streaming.
        cfg=jsonfile(self.config);cfg["workflow_v1"]["max_findings"]=max(n,4)
        from studio.project import Project
        self.config.write_bytes(data(cfg));self.project=Project(cfg)
        a=self.claim_role("inspection");who=self.start_job(a,"inspection-stream")
        findings=[dict(title=f"Fixture defect {i}",problem=f"Distinct symptom {i} VIEW_A",reference="Fixture reference",priority="高") for i in range(n)]
        self.cmd("finish",who|{"findings":findings})
        return a
    def publish_one(self):
        self.assertFalse(self.cmd("tick")["launch"])
        receipt=self.cmd("tick")
        self.assertTrue(receipt["created_issue"])
        self.assertEqual(receipt["created_issue"],receipt["registered_issue"])
        return receipt["created_issue"]
    def test_stream_to_worker_before_outbox_complete(self):
        self.initial_findings()
        first=self.publish_one()
        q=self.cmd("queue");self.assertEqual(q["records"][first]["state"],"discovered")
        self.assertEqual(q["outbox"]["waiting"],4)
        s=self.claim_role("screen");self.assertEqual(s["job"]["issue"],first);sw=self.start_job(s,"stream-screen")
        second=self.publish_one()
        self.assertNotEqual(first,second)
        # Later finding is intentionally not in the earlier screen cohort.
        ss=self.cmd("finish",sw|dict(comparison=s["job"]["comparison"],verdict="different",target=None,reason="new"))
        self.assertEqual(ss["state"],"screened")
        r=self.claim_role("research");self.assertEqual(r["job"]["issue"],first)
        rw=self.start_job(r,"stream-research")
        third=self.publish_one();self.assertNotEqual(first,third)
        rr=self.cmd("finish",rw|dict(comparison=r["job"]["comparison"],verdict="different",reason="fixture",reference="Fixture reference",method="Local material",scope=["mat"],operation_types=["material"]))
        self.assertEqual(rr["state"],"ready")
        w=self.claim_role("worker");self.assertEqual(w["job"]["issue"],first)
        start=self.start_worker(w,"stream-worker");self.assertTrue(start["grant"])
        q=self.cmd("queue");self.assertEqual(q["outbox"]["waiting"],2)
        self.assertEqual(len(q["records"]),3);self.assertEqual(len(jsonfile(self.root/"db")["issues"]),3)
        self.assertEqual(q["records"][first]["state"],"running")
        print("PASS first finding admitted through active worker while two other findings remain unposted")
    def test_uncertain_post_stops_claims_then_explicit_retry(self):
        a=self.initial_findings(2)
        first=self.publish_one()
        s=self.claim_role("screen");self.start_job(s,"screen-live")
        (self.root/"fail-before-issue").touch()
        self.cmd("tick",fail="WRITE_CONFLICT_OR_UNKNOWN")
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]),1)
        q=self.cmd("queue");self.assertEqual(q["status"],"needs_repair");self.assertIsNone(q["next"])
        self.assertTrue(q["outbox"]["hard_block"])
        stop=self.cmd("tick");self.assertEqual(stop["status"],"needs_repair")
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]),1)
        ev=next(e for e in q["inspection_events"] if e["event"]==a["job"]["event"])
        self.cmd("retry",dict(event=ev["event"],seq=ev["seq"],sender_stopped=True,confirmed_no_issue_created=True))
        second=self.publish_one();self.assertNotEqual(first,second)
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]),2)
        print("PASS unresolved POST conservatively stopped claims; explicit retry did not duplicate")
    def test_concurrent_exact_registration(self):
        import json,subprocess,sys
        from pathlib import Path
        from concurrent.futures import ThreadPoolExecutor
        from studio.issue_store import decode
        self.initial_findings(2)
        self.cmd("tick") # exact owner Issue exists but no durable head yet
        q=self.cmd("queue")
        self.assertNotIn("1",q["records"])
        self.assertIn("1",q["blocked"])
        def tick():
            return subprocess.run([sys.executable,"-m","studio.dispatch","tick","--config",str(self.config),"--live"],
                input=b"{}",capture_output=True,cwd=Path(__file__).resolve().parents[1],env=self.env,timeout=60)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:tick(),range(2)))
        for res in results:
            self.assertIn(res.returncode,(0,2),res.stderr)
            if res.returncode==2:
                error=json.loads(res.stdout)["error"]
                self.assertTrue(any(x in error for x in ("WRITE_CONFLICT_OR_UNKNOWN","PENDING_COMMENT","SNAPSHOT_CHANGED","RECORD_MISSING")),error)
        db=jsonfile(self.root/"db")
        self.assertEqual(len(db["issues"]),1)
        rows=[decode(c["body"],self.project) for c in db["issues"]["1"]["notes"]]
        self.assertEqual(sum(row["event"]=="intake" for row in rows),1)
        q=self.cmd("queue");self.assertIn("1",q["records"])
        print("PASS two concurrent ticks preserve exactly one formal discovery receipt and one Issue")
    def test_missing_discovery_comment_repair(self):
        self.initial_findings(2)
        self.cmd("tick") # Issue POST succeeds, receipt still posting
        (self.root/"fail-before-comment").touch()
        self.cmd("tick",fail="WRITE_CONFLICT_OR_UNKNOWN")
        q=self.cmd("queue")
        self.assertEqual(q["status"],"needs_repair")
        self.assertEqual(q["records"]["1"]["state"],"discovered")
        self.assertIsNone(q["next"])
        self.cmd("tick",fail="PENDING_COMMENT")
        self.cmd("repair",dict(seq=q["seq"],sender_stopped=True))
        q=self.cmd("queue");self.assertEqual(q["outbox"]["created"],1);self.assertEqual(q["outbox"]["unregistered"],0)
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]),1)
        self.assertEqual(jsonfile(self.root/"db")["issues"]["1"]["comments"],1)
        self.assertEqual(self.claim_role("screen")["job"]["issue"],"1")
        print("PASS same-CAS head survives missing comment; exact repair does not duplicate Issue or head")
    def test_old_created_head_backfill(self):
        self.initial_findings(2)
        first=self.publish_one()
        # Emulate prior version: durable created Issue receipt exists but no
        # formal head/comment. No production state is touched.
        db=jsonfile(self.root/"db");ref="refs/"+self.project.state_ref
        commit=db["refs"][ref];tree=db["commits"][commit]["tree"]
        # fake repository stores tree contents in a mapping.
        stored=db["trees"][tree]
        board=__import__("json").loads(stored["tree"][0]["content"])
        board["heads"].pop(first);board["pending"]=None;board.pop("outbox_prefer_claim",None)
        stored["tree"][0]["content"]=data(board).decode()
        db["issues"][first]["notes"]=[];db["issues"][first]["comments"]=0
        (self.root/"db").write_bytes(data(db))
        row=self.cmd("tick");self.assertEqual(row["registered_issue"],first)
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]),1)
        q=self.cmd("queue");self.assertEqual(q["records"][first]["state"],"discovered")
        self.assertEqual(q["outbox"]["unregistered"],0)
        print("PASS old created receipt backfilled without creating another Issue")
if __name__=="__main__":unittest.main(defaultTest=["Streaming.test_stream_to_worker_before_outbox_complete","Streaming.test_uncertain_post_stops_claims_then_explicit_retry","Streaming.test_old_created_head_backfill","Streaming.test_missing_discovery_comment_repair","Streaming.test_concurrent_exact_registration"],verbosity=2)

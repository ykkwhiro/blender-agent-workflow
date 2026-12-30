"""V4 admission, human recovery and crash boundaries with a real local Blender fixture."""
import os
import json
import subprocess
import sys
from dispatch_delta import ROOT
import unittest
from unittest.mock import patch
from integrated_v4_race_test import Races
from ledger_cli_test import Ledger
from direct_worker_test import Mixin
from studio.api import data, jsonfile, digest
from studio.producer_session import ProducerSession
from studio.issue_store import decode


class Recovery(Races):
    def prepare(self, pair=False):
        self.simple_issues([1,2] if pair else [1])
        self.path = self.root/"db"
        db = jsonfile(self.path)
        for n, issue in db["issues"].items():
            note = "See #"+str(3-int(n)) if pair else "Surface issue"
            issue["notes"].append(dict(id=int(n)+20,user=issue["user"],body=note,issue_url="issues/"+n))
            issue["comments"] += 1
        self.path.write_bytes(data(db))
        self.n = self.screen("A")
        self.other = str(3-int(self.n))
        who, pinned = self.planning("A")
        grant = self.cmd("prepare-worker", self.plan(who,pinned,"mat","material",
                         {"consulted_issues":[self.other]} if pair else {}))
        self.actor = who | dict(grant=grant["grant"])
        src = self.root/"mat-worker.blend"
        proposal = self.cmd("extract", dict(basis=self.base,scope=["mat"],worker_file=str(src),
                            worker_sha256=digest(src)),tool="studio.delta_cli")
        self.payload = self.actor | dict(result="fixture", evidence="fixture",
                                        base=self.base["commit"],patch=proposal["patch"])

    def restart(self):
        self.session.close()
        self.session = None
        return self.cmd("queue")

    def test_native_reconcile(self):
        self.prepare()
        self.cmd("finish",self.payload)
        a = self.claim_role("review")
        j = a["job"]
        self.start_job(a,"vote")
        vote = dict(base=j["base"],candidate=j["candidate"],verdict="pass",result="compared",
                    quality_receipt_sha256=j["quality_receipt_sha256"])
        req = self.native(a["job_id"],"turn",vote,self.policy(native=["inspection"],review=True))
        (self.root/"edit-owner-during-commit").write_bytes(data(dict(issue=self.n,id=int(self.n)+20)))
        failed = self.cmd("complete-and-dispatch",req,fail="POST_CAS_UNCERTAIN")
        self.assertTrue(failed["unknown"] and failed["reconcile"] and not failed["launch"])
        q = self.restart()
        self.assertEqual(q["basis"],self.base)
        self.assertFalse(q["next"] or any(r["basis"]==j["candidate"] for r in q["inspection_events"]))
        self.assertEqual(q["tickets"][self.n]["status"],"blocked")
        plan = q["pending_promotion"]
        self.cmd("tick",fail="PROMOTION_RECONCILE_REQUIRED")
        st = self.cmd("durable-status")
        self.assertTrue(st["reconcile"])
        self.assertFalse(any(r["available"] for r in st["endpoints"]))
        proc = subprocess.run([sys.executable,"-m","studio.monitor","--config",str(self.config),
                               "--github-read"],input=b"{}",env=self.env,cwd=ROOT,
                              capture_output=True,check=True)
        metrics = json.loads(proc.stdout)["metrics"]
        self.assertEqual(metrics["basis"],self.base)
        self.assertEqual(metrics["flow"]["events"]["promotions"],0)
        self.cmd("complete-and-dispatch",req,fail="PROMOTION_RECONCILE_REQUIRED")
        with patch.dict(os.environ,self.env,clear=True), self.assertRaisesRegex(ValueError,"PROMOTION_RECONCILE_REQUIRED"):
            ProducerSession(str(self.config),True).snapshot()
        self.cmd("reconcile-promotion",plan | {"seq":0},fail="STALE_PROMOTION_PLAN")
        r = self.cmd("reconcile-promotion",plan)
        self.assertTrue(r["reconciled"] and not r["advanced"])
        q = self.restart()
        self.assertEqual(q["basis"],self.base)
        self.assertNotIn("pending_promotion",q)
        self.assertEqual(q["records"][self.n]["state"],"held")
        self.cmd("reconcile-promotion",plan,fail="STALE_PROMOTION_PLAN")
        self.assertFalse(self.cmd("retry",dict(issue=self.n,seq=r["seq"],reason="changed"))["screen_reused"])
        self.assertEqual(self.claim_role("screen")["job"]["issue"], self.n)

    def test_promotion_ack_loss(self):
        self.prepare()
        self.cmd("finish", self.payload)
        a = self.claim_role("review")
        j = a["job"]
        rw = self.start_job(a, "reviewer")
        self.cmd("retry",dict(issue=self.n,seq=a["seq"],reason="active"),fail="NOT_RETRYABLE")
        gh = self.root/"gh"
        marker = 'db["refs"][n]=p;reply'
        script = gh.read_text()
        self.assertIn(marker, script)
        gh.write_text(script.replace(marker, """db["refs"][n]=p
        if method=="PATCH" and (root/"lose-promotion-ack").exists():
            (root/"lose-promotion-ack").unlink();(root/"db").write_text(json.dumps(db));sys.exit(1)
        reply"""))
        (self.root/"lose-promotion-ack").touch()
        vote = dict(base=j["base"],candidate=j["candidate"],verdict="pass",result="compared",
                    quality_receipt_sha256=j["quality_receipt_sha256"])
        self.cmd("finish",rw | vote,fail="PROMOTION_CAS_UNCERTAIN")
        q = self.restart()
        self.assertEqual(q["basis"],self.base)
        self.assertIsNone(q["next"])
        self.cmd("tick",fail="PROMOTION_RECONCILE_REQUIRED")
        self.cmd("reconcile-promotion",q["pending_promotion"])
        result = self.restart()
        self.assertEqual(result["basis"],self.base)
        self.assertNotIn("pending_promotion",result)
        self.assertTrue(self.cmd("retry",dict(issue=self.n,seq=result["seq"],reason="again"))["screen_reused"])

    def test_reverse_link(self):
        self.prepare()
        from dispatch_drill import fixture
        db = jsonfile(self.path)
        issue = fixture(73)
        issue["user"]["login"] = self.project.owner
        issue["notes"] = [dict(id=405,user=issue["user"],issue_url="issues/73",body="Consult #"+self.n)]
        issue["comments"] = 1
        db["issues"]["73"] = issue
        self.path.write_bytes(data(db))
        self.cmd("check",self.actor,fail="STALE_DIRECT_WORKER_PLAN")
        self.cmd("finish",self.payload,fail="STALE_DIRECT_WORKER_PLAN")

    def test_link_quarantine(self):
        self.prepare(True)
        held = self.cmd("finish",self.payload)
        db = jsonfile(self.path)
        db["issues"][self.other]["notes"][0]["body"] += " amendment"
        self.path.write_bytes(data(db))
        q = self.restart()
        self.assertEqual(q["blocked"][self.n],"changed_after_edit")
        request = dict(issue=self.n,seq=held["seq"],reason="linked change")
        self.cmd("retry",request | {"seq":held["seq"]-1},fail="NOT_RETRYABLE")
        result = self.cmd("retry", request)
        self.assertTrue(result["quarantined"] and result["released"] and result["screen_reused"])
        self.cmd("retry",request,fail="NOT_RETRYABLE")
        self.cmd("check",self.actor,fail="STALE_JOB")
        with patch.dict(os.environ,self.env,clear=True):
            q,_ = ProducerSession(str(self.config),True).snapshot()
            row = q.rows[self.n]
            self.assertFalse(q.reserved)
            old = row["quarantine"]
            self.assertIn(old["receipt"],q.board["ledger"]["events"])
            self.assertTrue(q.store.load_patch(old["patch_sha256"]))
            self.assertTrue(any(o.get("planning") and o["issue"]==self.n for o in q.options))

    def test_post_grant(self):
        self.prepare(True)
        db = jsonfile(self.path)
        db["issues"][self.other]["notes"][0]["body"] += " amendment"
        self.path.write_bytes(data(db))
        for action, args in (("check",self.actor),("extend",self.actor | {"scope":["img"]}),
                             ("finish",self.payload)):
            self.cmd(action,args,fail="STALE_DIRECT_WORKER_PLAN")
        self.cmd("fail",self.actor | dict(reason="inputs changed"))


class Legacy(Mixin,Ledger):
    def test_receipts(self):
        self.simple_issues([1])
        self.screen("old")
        self.research(self.claim_role("research"),"mat","specialist")
        path = self.root/"db"
        original = path.read_bytes()
        for role,event in (("screen","finish"),("screen","start"),("screen","claim"),("research","start")):
            db = jsonfile(path)
            i = db["issues"]["1"]
            note = next(c for c in i["notes"] if decode(c["body"],self.project).get("role")==role
                        and decode(c["body"],self.project).get("event")==event)
            i["notes"].remove(note)
            i["comments"] -= 1
            path.write_bytes(data(db))
            self.cmd("migrate-ledger",fail="LEDGER_LEGACY_RECEIPT")
            path.write_bytes(original)
        plan = self.cmd("migrate-ledger")["plan"]
        self.cmd("migrate-ledger",plan)
        self.session.close()
        self.session = None
        worker = self.claim_role("worker")
        self.assertTrue(self.cmd("start",dict(job=worker["job_id"],thread="worker"))["grant"])


if __name__ == "__main__":
    unittest.main(defaultTest=["Recovery.test_native_reconcile","Recovery.test_link_quarantine",
                               "Recovery.test_post_grant","Recovery.test_promotion_ack_loss",
                               "Recovery.test_reverse_link","Legacy.test_receipts"],verbosity=2)

"""Execution inputs from legacy research and the specialist route, incl. native callbacks."""
from datetime import datetime, UTC
from unittest.mock import patch
import os
import unittest
from dispatch_test import DispatchTests
from basis_confirmation_test import Recovery
from studio.api import data, jsonfile, digest, sha
from studio.dispatch import Queue
from studio.issue_store import GitHub
from studio.human_notify import evaluate
from studio.display_worker import run as display


class Legacy(DispatchTests):
    def test_worker_links(self):
        vote=self.submit()
        row=next(iter(Queue(self.store).active_rows.values()))
        other=next(i for i in self.issues if i!=row["issue"])
        self.issues[other]["body"]+=" See #"+row["issue"]
        with self.assertRaisesRegex(ValueError,"STALE_DIRECT_WORKER_PLAN"):
            self.call("finish",**vote)

    def test_disclosed_input(self):
        who=self.start()
        n=next(iter(Queue(self.store).rows))
        other,unrelated=[i for i in self.issues if i!=n]
        self.call("finish",**who,verdict="different",method="local",scope=["panel_right"],
                  reference="test",consulted_issues=[other])
        self.issues[unrelated]["body"]+=" independent"
        worker=self.call("tick")
        self.assertEqual(worker["job"]["role"],"worker")
        self.issues[other]["body"]+=" revised"
        with self.assertRaisesRegex(ValueError,"STALE_WORKER_INPUTS"):
            self.call("start",job=worker["job_id"],thread="edit")

    def test_late_citation(self):
        who=self.start()
        n=next(iter(Queue(self.store).rows))
        other=next(i for i in self.issues if i!=n)
        self.issues[other]["body"]+=" revised"
        out=self.call("finish",**who,verdict="different",method="local",scope=["panel_right"],
                      reference="consult #"+other)
        self.assertEqual(out["event"],"stale_comparison")


class Specialist(Recovery):
    def edit(self):
        self.simple_issues([1,2])
        self.path=self.root/"db"
        db=jsonfile(self.path)
        for n,i in db["issues"].items():
            i["notes"].append(dict(id=50+int(n),user=i["user"],issue_url="issues/"+n,
                                   body="Constraint on #"+str(3-int(n))))
            i["comments"]+=1
        self.path.write_bytes(data(db))
        self.n=self.screen("A")
        self.other=str(3-int(self.n))
        who,pin=self.planning("A")
        self.cmd("finish",who|pin|dict(verdict="research",reason="check material"))
        a=self.cmd("tick",dict(allowed_roles=["research"]))
        job=a["job"]
        c=job["research_dependency_contract"]
        self.assertIn(self.other,c["dependencies"])
        actor=self.start_job(a,"technical")
        out=self.cmd("finish",actor|dict(comparison=job["comparison"],verdict="different",
                reason="check",reference="fixture",method="local",scope=["mat"],operation_types=["material"],
                research_dependency_attestation=dict(sha256=c["sha256"],complete=True,
                                                    consulted_issues=[self.n,self.other])))
        self.assertEqual(out["state"],"ready")
        self.actor=self.start_worker(self.claim_role("worker"),"implementation")
        src=self.root/"mat-worker.blend"
        intent=self.cmd("extract",dict(basis=self.base,scope=["mat"],worker_file=str(src),
                        worker_sha256=digest(src)),tool="studio.delta_cli")["patch"]
        self.payload=self.actor|dict(result="local",evidence="clean",base=self.base["commit"],patch=intent)

    def amend(self):
        db=jsonfile(self.path)
        db["issues"][self.other]["notes"][0]["body"]+=" revised"
        self.path.write_bytes(data(db))

    def milestone(self,vote,expected):
        with patch.dict(os.environ,self.env,clear=True):
            store=GitHub(False,self.project)
            rev,b,issues=store.snapshot()
            self.assertEqual(display(store)["pending"],len(b["display_outbox"])-int(not expected))
        now=datetime.now(UTC)
        snap=dict(captured_at=now.isoformat(),ref=rev,board=b,issues=issues)
        sig=dict(kind="milestone",subject=self.n,event=vote["candidate"]["commit"],status="active",
                 significant=True,verified=True,source="fixture",reason="review passed",human_action="inspect",
                 basis=vote["candidate"],evidence=dict(receipt_sha256=sha(data(vote)),
                 quality_receipt_sha256=vote["quality_receipt_sha256"]))
        signals=dict(project=self.project.identity,observed_at=snap["captured_at"],state_ref=rev,
                     seq=b["seq"],records=[sig])
        result=evaluate(self.project,dict(monitor_input=dict(snapshot=snap)),trusted_signals=signals,now=now)
        self.assertFalse(result["sends_messages"])
        self.assertEqual(sum(p["notification"]["code"]=="milestone" for p in result["proposals"]),int(expected))
        return result["metrics"]

    def approve(self,mid=False):
        self.edit()
        self.cmd("finish",self.payload)
        claim=self.claim_role("review")
        self.start_job(claim,"judge")
        job=claim["job"]
        vote=dict(base=job["base"],candidate=job["candidate"],quality_receipt_sha256=job["quality_receipt_sha256"],
                  verdict="pass",result="verified")
        if mid:
            (self.root/"edit-owner-during-commit").write_bytes(data(dict(issue=self.other,id=50+int(self.other))))
        req=self.native(claim["job_id"],"vote",vote,self.policy(native=["inspection"],review=True))
        result=self.cmd("complete-and-dispatch",req,fail="POST_CAS_UNCERTAIN" if mid else None)
        return result,vote

    def test_confirmed(self):
        result,vote=self.approve()
        self.assertTrue(result["completion_confirmed"] and result["native_claim"])
        self.assertFalse(result.get("launch") or result.get("run"))
        self.assertEqual(self.restart()["basis"],vote["candidate"])
        self.assertEqual(self.milestone(vote,True)["basis"],vote["candidate"])
        self.amend()
        self.assertEqual(self.milestone(vote,False)["basis"],vote["candidate"])

    def test_fenced(self):
        result,vote=self.approve(True)
        self.assertTrue(result["unknown"] and not result["launch"])
        q=self.restart()
        self.assertNotIn("quality_evidence",q)
        self.assertEqual(self.milestone(vote,False)["basis"],self.base)
        self.cmd("reconcile-promotion",q["pending_promotion"])
        self.assertEqual(self.milestone(vote,False)["basis"],self.base)

    def test_submit(self):
        self.edit()
        original=self.path.read_bytes()
        self.amend()
        self.cmd("finish",self.payload,fail="STALE_DIRECT_WORKER_PLAN")
        self.path.write_bytes(original)
        done=self.cmd("finish",self.payload)
        self.amend()
        self.assertEqual(self.restart()["blocked"][self.n],"changed_after_edit")
        out=self.cmd("retry",dict(issue=self.n,seq=done["seq"],reason="amended"))
        self.assertTrue(out["screen_reused"] and out["quarantined"] and out["released"])


class PreCutover(Specialist):
    def migrate(self):
        pass

    def test_repair(self):
        self.edit()
        self.cmd("finish",self.payload)
        claim=self.claim_role("review")
        actor=self.start_job(claim,"judge")
        j=claim["job"]
        (self.root/"fail-before-comment").touch()
        self.cmd("finish",actor|dict(verdict="pass",candidate=j["candidate"],base=j["base"],
                 quality_receipt_sha256=j["quality_receipt_sha256"],result="ok"),fail="PROMOTION_CAS_UNCERTAIN")
        q=self.restart()
        self.assertEqual(q["basis"],self.base)
        self.cmd("repair",dict(seq=q["seq"],sender_stopped=True))
        q=self.restart()
        self.assertEqual(q["basis"],self.base)
        self.cmd("tick",fail="PROMOTION_RECONCILE_REQUIRED")
        self.cmd("reconcile-promotion",q["pending_promotion"])
        self.assertEqual(self.restart()["basis"],self.base)

    def test_legacy_cas(self):
        result,vote=self.approve(True)
        q=self.restart()
        self.assertEqual(q["basis"],self.base)
        self.cmd("reconcile-promotion",q["pending_promotion"])
        self.assertEqual(self.restart()["basis"],self.base)


if __name__=="__main__":
    unittest.main(defaultTest=["Legacy.test_worker_links","Legacy.test_disclosed_input","Legacy.test_late_citation",
                               "Specialist.test_confirmed","Specialist.test_fenced","Specialist.test_submit",
                               "PreCutover.test_legacy_cas","PreCutover.test_repair"],verbosity=2)

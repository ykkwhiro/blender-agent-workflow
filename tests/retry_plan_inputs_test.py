"""Only the retry instruction discloses the related ticket."""
import unittest
from basis_confirmation_test import Recovery
from studio.api import data, jsonfile, digest


class RetryInputs(Recovery):
    def retry_plan(self,unknown=False):
        self.simple_issues([1,2,3])
        self.path=self.root/"db"
        db=jsonfile(self.path)
        for n,i in db["issues"].items():
            i["notes"].append(dict(id=201+int(n),user=i["user"],issue_url="issues/"+n,body="Constraint"))
            i["comments"]+=1
        self.path.write_bytes(data(db))
        self.n=self.screen("first")
        self.other,self.unrelated=sorted(set(db["issues"])-{self.n})
        who,pin=self.planning("first")
        held=self.cmd("finish",who|pin|dict(verdict="hold",reason="needs input"))
        reason="Color constrained by #"+("999" if unknown else self.other)
        result=self.cmd("retry",dict(issue=self.n,seq=held["seq"],reason=reason))
        self.assertTrue(result["screen_reused"])
        claim=self.claim_role("worker")
        self.who=dict(job=claim["job_id"],thread="newplanner")
        j=self.cmd("start",self.who)["job"]
        self.assertEqual(j["retry_reason"],reason)
        if not unknown:self.assertEqual(set(j["planning_dependencies"]),{self.n,self.other})
        pin={k:j[k] for k in ("expected_seq","basis","comparison")}
        self.plan_args=self.plan(self.who,pin,"mat","material")

    def amend(self,n):
        db=jsonfile(self.path)
        db["issues"][n]["notes"][0]["body"]+=" amendment"
        self.path.write_bytes(data(db))

    def test_retry(self):
        self.retry_plan()
        self.amend(self.other)
        stale=self.cmd("prepare-worker",self.plan_args)
        self.assertEqual(stale["event"],"stale_planning")
        self.assertFalse(stale.get("grant") or stale.get("edit_ready"))
        self.assertTrue(self.claim_role("worker")["job"]["planning"])

    def test_unknown(self):
        self.retry_plan(True)
        self.amend(self.unrelated)
        self.assertEqual(self.cmd("prepare-worker",self.plan_args)["event"],"stale_planning")

    def test_lifecycle(self):
        self.retry_plan()
        self.amend(self.unrelated)
        grant=self.cmd("prepare-worker",self.plan_args)
        actor=self.who|dict(grant=grant["grant"])
        src=self.root/"mat-worker.blend"
        patch=self.cmd("extract",dict(basis=self.base,scope=["mat"],worker_file=str(src),
                           worker_sha256=digest(src)),tool="studio.delta_cli")["patch"]
        submit=actor|dict(base=self.base["commit"],patch=patch,result="fixture",evidence="fixture")
        saved=self.path.read_bytes()
        self.amend(self.other)
        self.restart()
        self.cmd("check",actor,fail="STALE_DIRECT_WORKER_PLAN")
        self.cmd("finish",submit,fail="STALE_DIRECT_WORKER_PLAN")
        self.path.write_bytes(saved)
        self.cmd("finish",submit)
        a=self.claim_role("review")
        j=a["job"]
        rw=self.start_job(a,"judge")
        vote=rw|dict(base=j["base"],candidate=j["candidate"],verdict="pass",result="verified",
                     quality_receipt_sha256=j["quality_receipt_sha256"])
        saved=self.path.read_bytes()
        self.amend(self.other)
        self.cmd("finish",vote,fail="STALE_DIRECT_WORKER_PLAN")
        self.path.write_bytes(saved)
        (self.root/"edit-owner-during-commit").write_bytes(data(dict(issue=self.other,id=201+int(self.other))))
        result=self.cmd("finish",vote,fail="POST_CAS_UNCERTAIN")
        self.assertTrue(result["unknown"])
        q=self.restart()
        self.assertEqual(q["basis"],self.base)
        self.assertFalse(q["next"])
        self.cmd("reconcile-promotion",q["pending_promotion"])
        self.assertEqual(self.restart()["basis"],self.base)


if __name__=="__main__":
    unittest.main(defaultTest=["RetryInputs.test_retry","RetryInputs.test_unknown","RetryInputs.test_lifecycle"],verbosity=2)

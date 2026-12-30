"""Actual whole/config publication and cold recovery with synthetic Blender files."""
import json
import subprocess
import sys
import unittest
from copy import deepcopy
from unittest.mock import patch

from whole_dependency_test import Dependency, fixture, data, ROOT
from studio import same_ref
from studio.project import Project


class Combined(Dependency):
    def configure(self):
        # Start with a completed pure config change. Its screen marker must
        # be restored with the original materials in the compensating CAS.
        code=("import sys;from studio.issue_store import GitHub,initial;"
              "from studio.project import load;p=load(sys.argv[1]);"
              "g=GitHub(True,p);g.authorize();g.commit(None,initial(p))")
        def invoke(*args):
            return subprocess.check_output([sys.executable,*args],env=self.env,cwd=ROOT,timeout=180)
        invoke("-c",code,str(self.config))
        def larger(p):
            cfg=deepcopy(p.cfg)
            cfg["capacity"]["worker"]+=1
            cfg["total_limit"]+=1
            cfg["worker_ids"].append("extra")
            return Project(cfg)
        self.project=larger(self.project)
        self.new=larger(self.new)
        self.target.write_bytes(data(self.new.cfg))
        more=self.root/"expanded.json"
        more.write_bytes(data(self.project.cfg))
        args=["-m","studio.capacity_migration","--source",str(self.config),"--target",str(more)]
        plan=json.loads(invoke(*args))
        self.assertTrue(json.loads(invoke(*args,"--publish","--old-launcher-stopped",
                    "--expected-plan",plan["plan_sha256"]))["receipt_verified"])
        self.config=more

    def exercise(self,missing=False):
        def with_note(n):
            i=fixture(n)
            i["user"]["login"]=self.project.owner
            i["notes"].append(dict(id=604,user=i["user"],issue_url="issues/1",body="Owner constraint"))
            i["comments"]+=1
            return i
        with patch("whole_dependency_test.fixture",with_note):
            review,vote=self.prepare_review()
        job=review["job_id"]
        plan=self.cli(job)
        _,before=self.tip()
        if missing:
            (self.root/"fail-before-comment").touch()
        else:
            (self.root/"edit-owner-during-commit").write_bytes(data(dict(issue="1",id=604)))
        result=self.cli(job,apply=True,expected=plan["plan_sha256"],callback=vote,
                        fail="PROMOTION_CAS_UNCERTAIN" if missing else "POST_CAS_UNCERTAIN")
        self.assertTrue(result["unknown"] and result["reconcile"])
        self.assertFalse(result["advanced"] or result["receipt_verified"] or result["launch"] or result["run"])
        if not missing:
            note=next(c for c in self.db()["issues"]["1"]["notes"] if c["id"]==604)
            self.assertIn("edited during CAS",note["body"])
        source=self.config
        self.cmd("queue",fail="CONFIG_MISMATCH")
        self.config=self.target
        q=self.cmd("queue")
        self.assertEqual(q["basis"],self.base)
        self.assertFalse(q["next"] or q.get("quality_evidence"))
        self.assertEqual(q["pending_promotion"]["candidate"],vote["candidate"])
        self.cmd("tick",fail="PROMOTION_RECONCILE_REQUIRED")
        if missing:
            self.cmd("repair",dict(seq=q["seq"],sender_stopped=True))
            q=self.cmd("queue")
        self.cmd("reconcile-promotion",q["pending_promotion"]|dict(revision="a"*40),fail="STALE_PROMOTION_PLAN")
        out=self.cmd("reconcile-promotion",q["pending_promotion"])
        self.assertEqual(out["project"],self.project.identity)
        self.assertTrue(out["reconciled"] and not out["advanced"])
        self.cmd("queue",fail="CONFIG_MISMATCH")
        self.config=source
        after=self.cmd("queue")
        self.assertEqual(after["basis"],self.base)
        self.assertFalse(after.get("pending_promotion"))
        self.assertEqual(after["records"]["1"]["state"],"held")
        self.assertEqual(self.tip()[1].get(same_ref.FIELD),before.get(same_ref.FIELD))
        self.assertEqual(self.tip()[1]["inspection_events"],before["inspection_events"])
        self.assertTrue(self.cmd("migrate-ledger")["plan"])

    def test_owner_drift(self):
        self.exercise()

    def test_missing_receipt_after_config(self):
        self.configure()
        self.exercise(missing=True)


if __name__=="__main__":
    unittest.main(defaultTest=["Combined.test_owner_drift","Combined.test_missing_receipt_after_config"],verbosity=2)

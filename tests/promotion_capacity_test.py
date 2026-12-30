"""The v3 capacity CLI must read publication evidence from the real model root."""
import json
import subprocess
import sys
import unittest
from basis_confirmation_test import Recovery
from studio.api import data, jsonfile
from studio.project import Project, prepared_migration_config


class Capacity(Recovery):
    def migrate(self):
        pass

    def transition(self,uncertain):
        self.prepare()
        self.cmd("finish",self.payload)
        a=self.claim_role("review")
        j=a["job"]
        rw=self.start_job(a,"capacity-review")
        vote=rw|dict(base=j["base"],candidate=j["candidate"],verdict="pass",result="verified",
                     quality_receipt_sha256=j["quality_receipt_sha256"])
        cfg=jsonfile(self.config)
        cfg["capacity"]["worker"]+=1
        cfg["total_limit"]+=1
        cfg["worker_ids"].append("extra")
        cfg=prepared_migration_config(self.project,cfg)
        target=self.root/"larger.json"
        target.write_bytes(data(cfg))
        args=["studio.capacity_migration","--source",str(self.config),"--target",str(target)]
        def cli(*cmd,code=0):
            p=subprocess.run([sys.executable,"-m",*cmd],env=self.env,capture_output=True,timeout=240)
            self.assertEqual(p.returncode,code,(p.stdout,p.stderr))
            return json.loads(p.stdout)
        if uncertain:
            (self.root/"edit-owner-during-commit").write_bytes(data(dict(issue=self.n,id=int(self.n)+20)))
        self.cmd("finish",vote,fail="POST_CAS_UNCERTAIN" if uncertain else None)
        q=self.restart()
        if uncertain:
            before=self.path.read_bytes()
            self.assertEqual(cli(*args,code=2)["error"],"PROMOTION_RECONCILE_REQUIRED")
            self.assertEqual(self.path.read_bytes(),before)
            self.cmd("reconcile-promotion",q["pending_promotion"])
        expected=self.base if uncertain else j["candidate"]
        self.assertEqual(self.restart()["basis"],expected)
        self.session.close()
        self.session=None
        plan=cli(*args)
        self.assertFalse(plan["published"])
        result=cli(*args,"--publish","--old-launcher-stopped","--expected-plan",plan["plan_sha256"])
        self.assertTrue(result["receipt_verified"])
        status=cli("studio.dispatch","queue","--config",str(target))
        self.assertEqual(status["basis"],expected)
        self.assertEqual(status["project"],Project(cfg).identity)
        self.assertNotIn("pending_promotion",status)
        self.assertIn("CONFIG_MISMATCH",cli("studio.dispatch","queue","--config",str(self.config),code=2)["error"])

    def test_verified(self):
        self.transition(False)

    def test_reconciled(self):
        self.transition(True)


if __name__=="__main__":
    unittest.main(defaultTest=["Capacity.test_verified","Capacity.test_reconciled"],verbosity=2)

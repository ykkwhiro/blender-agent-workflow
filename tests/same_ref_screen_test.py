"""Offline additive migration through the real CLI, with a neutral Blender fixture."""
import unittest
from additive_migration_test import Additive
from direct_worker_test import Mixin


class Cutover(Additive):
    def cutover(self,ready=False):
        self.initial_findings(1)
        n=self.publish_one()
        a=self.claim_role("screen")
        self.cmd("finish",self.start_job(a,"screen-one")|dict(
            comparison=a["job"]["comparison"],verdict="different",target=None,reason="new"))
        r=self.claim_role("research")
        x=dict(comparison=r["job"]["comparison"],verdict="hold",reason="pause")
        if ready:x.update(verdict="different",reference="fixture",method="local",scope=["mat"],operation_types=["material"])
        done=self.cmd("finish",self.start_job(r,"research-one")|x)
        target,_=self.target(self.project)
        self.switch(self.config,target)
        return dict(issue=n,seq=done["seq"],reason="fresh planning")

    def test_retry(self):
        req=self.cutover()
        out=self.cmd("retry",req)
        self.assertTrue(out["screen_reused"],out)
        self.assertEqual(self.claim_role("research")["job"]["issue"],req["issue"])

    def test_direct_planning(self):
        req=self.cutover()
        Mixin.enable(self)
        before=(self.root/"db").read_bytes()
        stamp,=list((self.root/"same-ref-screen-v1").iterdir())
        hold=stamp.with_name("unconfirmed")
        stamp.rename(hold)
        self.cmd("retry",req,fail="SAME_REF_SEAL_REQUIRED")
        self.assertEqual((self.root/"db").read_bytes(),before)
        hold.rename(stamp)
        plan=self.cmd("migrate-ledger")["plan"]
        self.assertTrue(self.cmd("migrate-ledger",plan)["migrated"])
        self.assertTrue(self.cmd("retry",req)["screen_reused"])
        who,pin=Mixin.planning(self,"fresh")
        out=self.cmd("prepare-worker",Mixin.plan(self,who,pin,"mat","material"))
        self.assertTrue(out["grant"])

    def test_ready_ledger(self):
        req=self.cutover(True)
        plan=self.cmd("migrate-ledger")["plan"]
        self.assertTrue(self.cmd("migrate-ledger",plan)["migrated"])
        self.assertTrue(self.cmd("retry",req)["screen_reused"])
        self.assertEqual(self.claim_role("research")["job"]["issue"],req["issue"])


if __name__=="__main__":
    unittest.main(defaultTest=["Cutover.test_retry","Cutover.test_ready_ledger","Cutover.test_direct_planning"],verbosity=2)

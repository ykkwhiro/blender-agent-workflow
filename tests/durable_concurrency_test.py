"""Two durable actors overlap in an actual CLI fixture, not a provider test."""
import unittest
from durable_cli_test import DurableCLI
from dispatch_drill import fixture
from studio.api import data,jsonfile

class Concurrent(DurableCLI):
    def test_overlapping_endpoints(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        first=self.obs(i,"active","inspect-active");self.cmd("durable-observe",first)
        db=jsonfile(self.root/"db");issue=fixture(1);issue["user"]["login"]=self.project.owner
        db["issues"]["1"]=issue;(self.root/"db").write_bytes(data(db))
        a=self.claim_role("screen");s,_=self.launch(a,"durable-screen")
        self.cmd("durable-observe",self.obs(s,"active","screen-active",provider_evidence=first["provider_evidence"]),
                 fail="DURABLE_PROVIDER_RECEIPT_REUSE")
        self.cmd("durable-observe",self.obs(s,"active","screen-active"))
        st=self.cmd("durable-status")
        self.assertEqual(st["actual_running_lower_bound"],2)
        self.assertEqual(st["durable_observed_active"]["inspection"],1)
        self.assertEqual(st["durable_observed_active"]["screen"],1)
        self.assertEqual({row["thread"] for row in st["monitor_runtime"]["actors"]},{"durable-inspection","durable-screen"})
        self.complete(s,"screen-active",{"comparison":a["job"]["comparison"],"verdict":"different","target":None,"reason":"new"})
        self.assertEqual(self.cmd("durable-status")["actual_running_lower_bound"],1)
        self.complete(i,"inspect-active",{"findings":[]})
        self.assertEqual(self.cmd("durable-status")["actual_running_total"],0)

if __name__=="__main__":
    unittest.main(defaultTest=["Concurrent.test_overlapping_endpoints"],verbosity=2)

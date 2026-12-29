"""Actual direct native/durable branch drift and private worker file drift."""
import unittest
from dispatch_delta import DeltaTest
from durable_cli_test import DurableCLI
from studio.api import data,jsonfile

def arm_move(test):
    path=test.root/"db";db=jsonfile(path);other="b"*40
    db["commits"][other]={"tree":db["commits"][test.base["commit"]]["tree"],
                          "parents":[test.base["commit"]]}
    path.write_bytes(data(db))
    (test.root/"move-basis-during-commit").write_bytes(data({"branch":test.base["branch"],"commit":other}))
    return other

class NativeBasisRace(DeltaTest):
    def test_native_branch_race(self):
        a=self.cmd("tick");who={"job":a["job_id"],"thread":"native-research"}
        other=arm_move(self)
        out=self.cmd("start",who,fail="POST_CAS_UNCERTAIN: BRANCH_CHANGED")
        self.assertTrue(out["unknown"] and out["reconcile"] and not out["run"] and not out["launch"])
        self.assertEqual(jsonfile(self.root/"db")["refs"]["refs/heads/"+self.base["branch"]],other)
        self.cmd("start",who,fail="ALREADY_STARTED")
        self.assertEqual(self.cmd("fail",who|{"reason":"host verified no launch"})["state"],"failed")

    def test_worker_file_race(self):
        a=self.cmd("tick");self.research(a,"left","fixture")
        w=self.cmd("tick");self.assertEqual(w["job"]["role"],"worker")
        who={"job":w["job_id"],"thread":"worker-fixture"}
        original=(self.root/"seed.blend").read_bytes()
        try:
            (self.root/"mutate-model-during-commit").touch()
            out=self.cmd("start",who,fail="POST_CAS_UNCERTAIN: MODEL_HASH")
            self.assertTrue(out["unknown"] and out["reconcile"] and not out["run"] and not out["launch"])
            db=jsonfile(self.root/"db");rev=db["refs"]["refs/"+self.project.state_ref]
            import json
            board=json.loads(db["trees"][db["commits"][rev]["tree"]]["tree"][0]["content"])
            grant=board["active"][who["job"]]["grant"]
            self.assertEqual(self.cmd("fail",who|{"grant":grant,"reason":"host verified no launch"})["state"],"failed")
        finally:(self.root/"seed.blend").write_bytes(original)

class DurableBasisRace(DurableCLI):
    def test_durable_branch_race(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.complete(i,"seed-inspection",{"findings":[dict(title="Surface issue",problem="Surface needs revision",reference="Fixture reference",priority="高")]})
        a=self.claim_role("screen");i,_=self.launch(a,"durable-screen")
        self.complete(i,"screen-turn",{"comparison":a["job"]["comparison"],"verdict":"different","target":None,"reason":"new"})
        a=self.claim_role("research");req=self.admission(a,"durable-research")
        other=arm_move(self)
        out=self.cmd("durable-start",req,fail="POST_CAS_UNCERTAIN: BRANCH_CHANGED")
        self.assertTrue(out["unknown"] and out["reconcile"] and not out["run"] and not out["launch"])
        self.assertEqual(jsonfile(self.root/"db")["refs"]["refs/heads/"+self.base["branch"]],other)
        status=self.cmd("durable-status");r=next(v for v in status["endpoints"] if v["actor"]=="durable-research")
        self.assertEqual(r["state"],"intent")
        self.cmd("durable-start",req,fail="DURABLE_JOB_NOT_ASSIGNABLE")
        i={k:r[k] for k in ("actor","endpoint","job","attempt","start_receipt")}|{"project":self.project.identity}
        ob=self.obs(i,"not_delivered");self.cmd("durable-observe",ob)
        self.assertEqual(self.cmd("durable-callback",self.cb(i,ob,{"reason":"host verified never sent"},"fail"))["state"],"failed")

if __name__=="__main__":unittest.main(defaultTest=["NativeBasisRace.test_native_branch_race","NativeBasisRace.test_worker_file_race","DurableBasisRace.test_durable_branch_race"],verbosity=2)

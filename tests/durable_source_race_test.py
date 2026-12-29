"""Actual direct CLI rejects source constraint changes in the post-CAS window."""
import unittest,json
from dispatch_delta import DeltaTest
from durable_cli_test import DurableCLI
from studio.api import data,jsonfile

class NativeSourceRace(DeltaTest):
    def test_native_owner_constraint_race(self):
        path=self.root/"db";db=jsonfile(path)
        for issue in db["issues"].values():
            issue["notes"]=[{"id":issue["number"]*1000000+900,"user":{"login":self.project.owner},
                            "body":"Owner constraint: preserve source geometry","issue_url":"/issues/"+str(issue["number"])}]
            issue["comments"]=1
        path.write_bytes(data(db))
        a=self.cmd("tick");issue=a["job"]["issue"];who={"job":a["job_id"],"thread":"native-research"}
        orig=jsonfile(path);note=orig["issues"][issue]["notes"][0]
        (self.root/"edit-owner-during-commit").write_bytes(data({"issue":issue,"id":note["id"]}))
        out=self.cmd("start",who,fail="POST_CAS_OLD_NOTE_CHANGED")
        self.assertTrue(out["unknown"] and out["reconcile"] and not out["run"] and not out["launch"])
        now=jsonfile(path);self.assertNotEqual(now["refs"],orig["refs"])
        self.assertIn("edited during CAS",now["issues"][issue]["notes"][0]["body"])
        # The actor never launched. No duplicate start can authorize it.
        self.cmd("start",who,fail="INPUT_CHANGED_OR_HELD")
        stopped=self.cmd("fail",who|{"reason":"host verified not launched"})
        self.assertEqual(stopped["state"],"failed")

class DurableSourceRace(DurableCLI):
    def test_durable_owner_constraint_race(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.complete(i,"seed-inspection",{"findings":[dict(title="Surface issue",problem="Surface needs revision",reference="Fixture reference",priority="高")]})
        self.cmd("tick");created=self.cmd("tick");issue=created["created_issue"]
        path=self.root/"db";db=jsonfile(path);note={"id":99887766,"user":{"login":self.project.owner},
            "body":"Owner constraint: preserve source geometry","issue_url":"/issues/"+str(issue)}
        db["issues"][str(issue)]["notes"].append(note);db["issues"][str(issue)]["comments"]+=1;path.write_bytes(data(db))
        a=self.claim_role("screen");i,_=self.launch(a,"durable-screen")
        self.complete(i,"screen-turn",{"comparison":a["job"]["comparison"],"verdict":"different","target":None,"reason":"new"})
        a=self.claim_role("research");req=self.admission(a,"durable-research")
        (self.root/"edit-owner-during-commit").write_bytes(data({"issue":str(issue),"id":note["id"]}))
        out=self.cmd("durable-start",req,fail="POST_CAS_OLD_NOTE_CHANGED")
        self.assertTrue(out["unknown"] and out["reconcile"] and not out["run"] and not out["launch"])
        status=self.cmd("durable-status");r=next(v for v in status["endpoints"] if v["actor"]=="durable-research")
        self.assertEqual(r["state"],"intent")
        self.cmd("durable-start",req,fail="DURABLE_JOB_NOT_ASSIGNABLE")
        i={k:r[k] for k in ("actor","endpoint","job","attempt","start_receipt")}|{"project":self.project.identity}
        ob=self.obs(i,"not_delivered");self.cmd("durable-observe",ob)
        out=self.cmd("durable-callback",self.cb(i,ob,{"reason":"host verified no send"},"fail"))
        self.assertEqual(out["state"],"failed")

if __name__=="__main__":unittest.main(defaultTest=["NativeSourceRace.test_native_owner_constraint_race","DurableSourceRace.test_durable_owner_constraint_race"],verbosity=2)

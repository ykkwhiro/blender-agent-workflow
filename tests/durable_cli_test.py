"""Actual dispatch CLI + private fake remote. No provider invocation."""
import json,unittest,subprocess,sys,secrets
from datetime import datetime,UTC,timedelta
from pathlib import Path
from workflow_test import Workflow
from inspection_supersede_test import Supersede
from dispatch_drill import fixture
from dispatch_delta import ROOT
from studio.api import data,sha,jsonfile
from studio.project import Project
from studio.durable import provider_receipt

class DurableCLI(Workflow):
    def setUp(self):
        super().setUp()
        cfg=jsonfile(self.config);identity=self.project.identity
        cfg["durable_endpoints_v1"]={
          "durable-inspection":{"role":"inspection","thread":"fixture-chat-inspection","enabled":True,"project":identity},
          "durable-screen":{"role":"screen","thread":"fixture-chat-screen","enabled":True,"project":identity},
          "durable-research":{"role":"research","thread":"fixture-chat-research","enabled":True,"project":identity},
          "durable-edit":{"role":"worker","thread":"fixture-chat-edit","enabled":True,"project":identity},
          "durable-review":{"role":"review","thread":"fixture-chat-review","enabled":True,"project":identity},
          "durable-offline":{"role":"research","thread":None,"enabled":False,"project":identity},
        }
        self.config.write_bytes(data(cfg));self.project=Project(cfg);self.assertEqual(self.project.identity,identity)
        self.ts=datetime.now(UTC)-timedelta(seconds=60)

    def ticktime(self):
        return datetime.now(UTC).isoformat()

    def admission(self,claim,actor):
        n=next(a for a in self.cmd("queue")["active_jobs"] if a["job"]==claim["job_id"])
        return {"project":self.project.identity,"job":n["job"],"actor":actor,
                "claim_seq":n["claim_seq"],"claim_receipt":n["claim_receipt"]}

    def launch(self,claim,actor):
        req=self.admission(claim,actor)
        r=self.cmd("durable-start",req);self.assertTrue(r["run"])
        intent=r["durable_launch"]
        self.assertTrue(intent["one_shot"]);self.assertFalse(intent["provider_invoked"])
        return {k:intent[k] for k in ("project","actor","job","attempt","endpoint","start_receipt")},r.get("grant")

    def obs(self,i,state,turn=None,outcome=None,**updates):
        evidence=updates.pop("provider_evidence",sha(data([i["attempt"],state,turn,outcome])))
        return i|{"state":state,"turn":turn,"outcome":outcome,"provider_evidence":evidence,
                  "provider_receipt":provider_receipt(i,state,turn,outcome,evidence),
                  "observed_at":self.ticktime()}|updates

    def cb(self,i,obs,payload,op="finish"):
        return i|{"turn":obs["turn"],"provider_receipt":obs["provider_receipt"],
                  "operation":op,"payload":payload}

    def complete(self,i,turn,payload,op="finish"):
        ob=self.obs(i,"terminal",turn,"completed" if op=="finish" else "failed")
        self.cmd("durable-observe",ob)
        return self.cmd("durable-callback",self.cb(i,ob,payload,op))

    def test_durable_pipeline(self):
        st=self.cmd("durable-status")
        self.assertEqual(st["endpoint_states"],{"idle":5,"unconnected":1})
        self.assertEqual(st["producer_authority"],1)
        a=self.claim_role("inspection")
        req=self.admission(a,"durable-inspection")
        self.cmd("start",{"job":a["job_id"],"thread":"durable-inspection"},fail="DURABLE_ENVELOPE_REQUIRED")
        self.cmd("start",{"job":a["job_id"],"thread":"fixture-chat-inspection"},fail="DURABLE_ENVELOPE_REQUIRED")
        self.cmd("durable-start",req|{"actor":"durable-research"},fail="DURABLE_JOB_NOT_ASSIGNABLE")
        self.cmd("durable-start",req|{"actor":"durable-offline"},fail="DURABLE_ENDPOINT_UNCONNECTED")
        self.cmd("durable-start",req|{"claim_receipt":"f"*64},fail="DURABLE_STALE_CLAIM")
        self.cmd("durable-start",req|{"project":"f"*64},fail="DURABLE_PROJECT")
        i,g=self.launch(a,"durable-inspection");self.assertIsNone(g)
        self.cmd("durable-start",req,fail="DURABLE_JOB_NOT_ASSIGNABLE")
        st=self.cmd("durable-status");self.assertEqual(st["actual_running_lower_bound"],0)
        self.assertIsNone(st["actual_running_total"])
        # Ambiguous send: no replay, unbound turn, no release.
        unknown=self.obs(i,"unknown");self.cmd("durable-observe",unknown)
        self.assertTrue(self.cmd("durable-observe",unknown)["replayed"])
        seq=self.cmd("durable-status")["seq"]
        self.assertTrue(self.cmd("durable-observe",unknown|{"observed_at":self.ticktime()})["replayed"])
        self.assertEqual(self.cmd("durable-status")["seq"],seq)
        self.cmd("durable-observe",unknown|{"state":"not_delivered","observed_at":self.ticktime()},fail="DURABLE_PROVIDER_RECEIPT_BINDING")
        self.cmd("durable-observe",self.obs(i,"not_delivered",provider_evidence=unknown["provider_evidence"]),fail="DURABLE_PROVIDER_RECEIPT_REUSE")
        self.cmd("durable-callback",self.cb(i,unknown,{"reason":"not proven"},"fail"),fail="DURABLE_TERMINAL_REQUIRED")
        self.cmd("release",{"job":i["job"],"seq":req["claim_seq"],"reason":"guess"},fail="DURABLE_ENVELOPE_REQUIRED")
        self.cmd("durable-start",req,fail="DURABLE_JOB_NOT_ASSIGNABLE")
        active=self.obs(i,"active","turn-inspect-1")
        self.cmd("durable-observe",active|{"observed_at":(datetime.now(UTC)+timedelta(seconds=20)).isoformat()},
                 fail="DURABLE_OBSERVATION_STALE")
        self.assertEqual(self.cmd("durable-status")["actual_running_lower_bound"],0)
        self.cmd("durable-observe",active|{"attempt":"bad"},fail="DURABLE_STALE_ATTEMPT")
        self.cmd("durable-observe",active|{"endpoint":"other"},fail="DURABLE_STALE_ATTEMPT")
        self.cmd("durable-observe",active)
        self.cmd("durable-observe",active|{"state":"terminal","outcome":"completed","observed_at":self.ticktime()},fail="DURABLE_PROVIDER_RECEIPT_BINDING")
        self.cmd("durable-observe",self.obs(i,"terminal","turn-inspect-1","completed",provider_evidence=active["provider_evidence"]),fail="DURABLE_PROVIDER_RECEIPT_REUSE")
        st=self.cmd("durable-status")
        self.assertEqual(st["durable_observed_active"]["inspection"],1)
        self.assertEqual(st["monitor_runtime"]["coverage"],"partial")
        self.assertEqual(st["monitor_runtime"]["actors"][0]["state"],"running")
        self.cmd("durable-callback",self.cb(i,active,{"findings":[]}),fail="DURABLE_TERMINAL_REQUIRED")
        self.cmd("finish",{"job":i["job"],"thread":i["actor"],"findings":[]},fail="DURABLE_ENVELOPE_REQUIRED")
        self.cmd("durable-observe",self.obs(i,"active","wrong-turn"),fail="DURABLE_WRONG_TURN")
        finding={"title":"Surface issue","problem":"Fixture surface needs revision VIEW_A","reference":"Fixture reference","priority":"高"}
        self.complete(i,"turn-inspect-1",{"findings":[finding]})
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["callback_verified"],1)
        self.cmd("durable-observe",active,fail="DURABLE_STALE_ATTEMPT")
        # Continue the actual queue pipeline through native patch + exact review.
        a=self.claim_role("screen");i,_=self.launch(a,"durable-screen")
        self.complete(i,"turn-screen-1",{"comparison":a["job"]["comparison"],"verdict":"different","target":None,"reason":"new"})
        a=self.claim_role("research");i,_=self.launch(a,"durable-research")
        self.complete(i,"turn-research-1",{"comparison":a["job"]["comparison"],"verdict":"different","reason":"fixture","reference":"fixture","method":"fixture","scope":["mat"],"operation_types":["material"]})
        a=self.claim_role("worker");i,g=self.launch(a,"durable-edit")
        active=self.obs(i,"active","turn-edit-1");self.cmd("durable-observe",active)
        self.assertEqual(self.cmd("durable-status")["durable_actual_running_workers"],1)
        self.cmd("durable-callback",self.cb(i,active,{"grant":"wrong"},"check"),fail="STALE_GRANT")
        self.assertTrue(self.cmd("durable-callback",self.cb(i,active,{"grant":g},"check"))["valid"])
        from studio.api import digest
        file=self.root/"mat-worker.blend"
        patch=self.cmd("extract",{"basis":self.base,"scope":["mat"],"worker_file":str(file),"worker_sha256":digest(file)},tool="studio.delta_cli")["patch"]
        self.complete(i,"turn-edit-1",{"grant":g,"base":self.base["commit"],"patch":patch,"result":"fixture edit","evidence":"fixture"})
        a=self.claim_role("review")
        self.cmd("durable-start",self.admission(a,"durable-edit"),fail="DURABLE_JOB_NOT_ASSIGNABLE")
        i,_=self.launch(a,"durable-review");job=a["job"]
        result={"base":job["base"],"candidate":job["candidate"],"verdict":"pass","result":"fixture"}
        ob=self.obs(i,"terminal","turn-review-1","completed");self.cmd("durable-observe",ob)
        self.cmd("durable-callback",self.cb(i,ob,result),fail="QUALITY_RECEIPT_REQUIRED")
        done=self.cmd("durable-callback",self.cb(i,ob,result|{"quality_receipt_sha256":job["quality_receipt_sha256"]}))
        self.assertTrue(done["advanced"])
        self.assertEqual(self.cmd("durable-status")["actual_running_total"],0)
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["callback_verified"],5)
        # New basis creates new inspection. Reusing the actor must not reuse its old turn.
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.cmd("durable-observe",self.obs(i,"unknown",provider_evidence=unknown["provider_evidence"]),fail="DURABLE_PROVIDER_RECEIPT_REUSE")
        self.cmd("durable-observe",self.obs(i,"active","turn-inspect-1"),fail="DURABLE_REPLAYED_TURN")
        self.complete(i,"turn-inspect-new-basis",{"findings":[]})
        self.assertEqual(self.cmd("durable-status")["actual_running_total"],0)

    def test_deleted_runtime_cannot_start(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.complete(i,"original-turn",{"findings":[]})
        path=self.root/"db";db=jsonfile(path);issue=fixture(1)
        issue["user"]["login"]=self.project.owner;db["issues"]["1"]=issue;path.write_bytes(data(db))
        a=self.claim_role("screen");req=self.admission(a,"durable-screen")
        original=path.read_bytes();db=json.loads(original);rev=db["refs"]["refs/"+self.project.state_ref]
        tree=db["commits"][rev]["tree"];b=json.loads(db["trees"][tree]["tree"][0]["content"])
        code="import json,sys;from studio.issue_store import GitHub;from studio.project import load;g=GitHub(True,load(sys.argv[1]));g.authorize();g.commit(sys.argv[2],json.load(sys.stdin))"
        for empty in (False,True):
            from copy import deepcopy
            corrupt=deepcopy(b)
            if empty:corrupt["durable_runtime_v1"]={}
            else:del corrupt["durable_runtime_v1"]
            corrupt.update(seq=b["seq"]+1,transition=secrets.token_hex(16))
            try:
                subprocess.run([sys.executable,"-c",code,str(self.config),rev],input=data(corrupt),capture_output=True,env=self.env,cwd=ROOT,check=True)
                self.cmd("durable-start",req,fail="DURABLE_HISTORY_DELETED")
                # Removing the actor registration does not remove its history.
                cfg=jsonfile(self.config);ep=cfg["durable_endpoints_v1"].pop("durable-inspection")
                self.config.write_bytes(data(cfg))
                try:
                    for actor in ("durable-inspection",ep["thread"]):
                        self.cmd("start",{"job":a["job_id"],"thread":actor},fail="DURABLE_HISTORY_DELETED")
                    self.cmd("rollback",{"seq":b["seq"]+1},fail="DURABLE_HISTORY_DELETED")
                finally:
                    cfg["durable_endpoints_v1"]["durable-inspection"]=ep
                    self.config.write_bytes(data(cfg))
            finally:path.write_bytes(original)
        i,_=self.launch(a,"durable-screen")
        original=path.read_bytes();db=json.loads(original);rev=db["refs"]["refs/"+self.project.state_ref]
        tree=db["commits"][rev]["tree"];b=json.loads(db["trees"][tree]["tree"][0]["content"])
        b["durable_runtime_v1"]={};b.update(seq=b["seq"]+1,transition=secrets.token_hex(16))
        try:
            subprocess.run([sys.executable,"-c",code,str(self.config),rev],input=data(b),capture_output=True,env=self.env,cwd=ROOT,check=True)
            self.cmd("finish",{"job":i["job"],"thread":i["actor"],"comparison":a["job"]["comparison"],
                     "verdict":"different","target":None,"reason":"unbound"},fail="DURABLE_HISTORY_DELETED")
        finally:path.write_bytes(original)

    def test_deleted_evidence_cannot_finish(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        unknown=self.obs(i,"unknown");self.cmd("durable-observe",unknown)
        active=self.obs(i,"active","current-turn");self.cmd("durable-observe",active)
        path=self.root/"db";original=path.read_bytes();db=json.loads(original);rev=db["refs"]["refs/"+self.project.state_ref]
        tree=db["commits"][rev]["tree"];b=json.loads(db["trees"][tree]["tree"][0]["content"])
        b["durable_runtime_v1"]["durable-inspection"]["provider_receipts"].pop(unknown["provider_receipt"])
        b.update(seq=b["seq"]+1,transition=secrets.token_hex(16))
        code="import json,sys;from studio.issue_store import GitHub;from studio.project import load;g=GitHub(True,load(sys.argv[1]));g.authorize();g.commit(sys.argv[2],json.load(sys.stdin))"
        try:
            subprocess.run([sys.executable,"-c",code,str(self.config),rev],input=data(b),capture_output=True,env=self.env,cwd=ROOT,check=True)
            corrupt=path.read_bytes()
            terminal=self.obs(i,"terminal","current-turn","completed",provider_evidence=unknown["provider_evidence"])
            self.cmd("durable-observe",terminal,fail="DURABLE_HISTORY")
            self.cmd("durable-callback",self.cb(i,terminal,{"findings":[]}),fail="DURABLE_HISTORY")
            self.cmd("finish",{"job":i["job"],"thread":i["actor"],"findings":[]},fail="DURABLE_HISTORY")
            self.assertEqual(path.read_bytes(),corrupt)
        finally:path.write_bytes(original)
        self.complete(i,"current-turn",{"findings":[]})

    def test_pre_intent_observation(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        ob=self.obs(i,"terminal","ancient-turn","completed")
        ancient=(datetime.now(UTC)-timedelta(seconds=120)).isoformat()
        self.cmd("durable-observe",ob|{"observed_at":ancient},fail="DURABLE_OBSERVATION_BEFORE_INTENT")
        self.cmd("durable-callback",self.cb(i,ob,{"findings":[]}),fail="DURABLE_WRONG_TURN")
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["intent"],1)
        self.cmd("durable-observe",ob)
        seq=self.cmd("durable-status")["seq"]
        self.assertTrue(self.cmd("durable-observe",ob|{"observed_at":ancient})["replayed"])
        self.assertEqual(self.cmd("durable-status")["seq"],seq)
        self.cmd("durable-callback",self.cb(i,ob,{"findings":[]}))

    def test_future_observation(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        ob=self.obs(i,"active","future-turn")
        self.cmd("durable-observe",ob|{"observed_at":(datetime.now(UTC)+timedelta(seconds=20)).isoformat()},
                 fail="DURABLE_OBSERVATION_STALE")
        st=self.cmd("durable-status")
        self.assertEqual(st["actual_running_lower_bound"],0)
        self.assertFalse(st["monitor_runtime"]["actors"])
        self.cmd("durable-observe",ob)
        st=self.cmd("durable-status");self.assertEqual(st["actual_running_lower_bound"],1)
        from studio.monitor import runtime_view,DEFAULT_THRESHOLDS
        view=runtime_view(self.project,st["monitor_runtime"],datetime.now(UTC),DEFAULT_THRESHOLDS)
        self.assertEqual(view["observed_running"]["inspection"],1)

    def test_native_endpoint_busy(self):
        cfg=jsonfile(self.config);registered=cfg.pop("durable_endpoints_v1")
        self.config.write_bytes(data(cfg))
        a=self.claim_role("inspection")
        self.start_job(a,"fixture-chat-inspection")
        cfg["durable_endpoints_v1"]=registered;self.config.write_bytes(data(cfg))
        st=self.cmd("durable-status")
        actor=next(e for e in st["endpoints"] if e["actor"]=="durable-inspection")
        self.assertEqual(actor["state"],"native_busy")
        self.assertFalse(actor["available"])
        self.assertIsNone(st["actual_running_total"])

    def test_lost_start_receipt_is_not_launch(self):
        # Inspection starts have a board receipt; screen uses Issue comment.
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.complete(i,"turn-inspect-2",{"findings":[{"title":"Second issue","problem":"Fixture problem VIEW_B","reference":"Reference","priority":"高"}]})
        a=self.claim_role("screen");req=self.admission(a,"durable-screen")
        (self.root/"fail-before-comment").touch()
        e=self.cmd("durable-start",req,fail="WRITE_CONFLICT_OR_UNKNOWN")
        self.assertFalse(e["run"]);self.assertNotIn("durable_launch",e)
        status=self.cmd("durable-status");self.assertTrue(status["pending_receipt"])
        self.assertEqual(status["actual_running_lower_bound"],0)
        self.cmd("durable-start",req,fail="PENDING_COMMENT")
        self.cmd("repair",{"seq":status["seq"],"sender_stopped":True})
        self.cmd("durable-start",req,fail="DURABLE_JOB_NOT_ASSIGNABLE")
        st=self.cmd("durable-status");r=next(a for a in st["endpoints"] if a["actor"]=="durable-screen")
        i={k:r[k] for k in ("actor","endpoint","job","attempt","start_receipt")}|{"project":self.project.identity}
        self.assertEqual(r["state"],"intent")
        self.cmd("durable-observe",self.obs(i,"unknown"))
        # Only explicit host proof of no delivery can abandon; no guessed "retry".
        ob=self.obs(i,"not_delivered");self.cmd("durable-observe",ob)
        self.cmd("durable-callback",self.cb(i,ob,{"reason":"host attested no delivery"},"fail"))
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["callback_verified"],2)

class DurableSupersede(Supersede):
    def setUp(self):
        super().setUp()
        cfg=jsonfile(self.config);identity=self.project.identity
        cfg["durable_endpoints_v1"]={"durable-inspection":{"role":"inspection","thread":"fixture-chat-inspection","enabled":True,"project":identity}}
        self.config.write_bytes(data(cfg));self.project=Project(cfg)
        self.ts=datetime.now(UTC)-timedelta(seconds=60)
        self.bound=None
    admission=DurableCLI.admission
    launch=DurableCLI.launch
    obs=DurableCLI.obs
    cb=DurableCLI.cb
    ticktime=DurableCLI.ticktime
    def start_job(self,a,thread):
        if thread!="current-reader":return super().start_job(a,thread)
        self.bound,_=self.launch(a,"durable-inspection")
        return {"job":self.bound["job"],"thread":"durable-inspection"}
    def cmd(self,op,x=None,**kw):
        if op=="finish" and self.bound and x and x.get("job")==self.bound["job"]:
            ob=self.obs(self.bound,"terminal","supersession-current","completed")
            super().cmd("durable-observe",ob)
            return super().cmd("durable-callback",self.cb(self.bound,ob,{k:v for k,v in x.items() if k not in ("job","thread")}),**kw)
        return super().cmd(op,x,**kw)
    def test_durable_supersede(self):
        self.pipeline(replay=False)

if __name__=="__main__":
    unittest.main(defaultTest=["DurableCLI.test_durable_pipeline","DurableCLI.test_lost_start_receipt_is_not_launch","DurableCLI.test_native_endpoint_busy","DurableCLI.test_future_observation","DurableCLI.test_pre_intent_observation","DurableCLI.test_deleted_runtime_cannot_start","DurableCLI.test_deleted_evidence_cannot_finish","DurableSupersede.test_durable_supersede"],verbosity=2)

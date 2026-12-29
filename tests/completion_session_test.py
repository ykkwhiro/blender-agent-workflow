"""Actual JSONL producer completion/claim/start, neutral GitHub/Blender fixture."""
import json,unittest,time
from datetime import datetime,UTC,timedelta
from durable_session_test import SessionRegression
from studio.api import data,sha,digest,jsonfile
from studio.completion import native_receipt

class Completion(SessionRegression):
    def policy(self,actors=(),native=(),steps=8,review=False):
        return dict(durable_actors=list(actors),native_roles=list(native),max_steps=steps,allow_review_pass=review)
    def request(self,i,turn,payload,p=None,op="finish",outcome=None):
        obs=self.obs(i,"terminal",turn,outcome or ("completed" if op=="finish" else "failed"))
        return dict(kind="durable",observation=obs,callback=self.cb(i,obs,payload,op),dispatch=p or self.policy(steps=0))
    def native(self,job,turn,payload,p=None,op="finish",outcome=None):
        c=self.cmd("native-completion-contract",dict(project=self.project.identity,job=job))["native_contract"]
        t=c|dict(turn=turn,payload=payload,operation=op,outcome=outcome or ("completed" if op=="finish" else "failed"),
                 provider_evidence=sha(data([job,turn,payload])),observed_at=datetime.now(UTC).isoformat())
        t["provider_receipt"]=native_receipt(t)
        return dict(kind="native",terminal=t,dispatch=p or self.policy(steps=0))
    def intent(self,r,role):
        self.assertTrue(r["completion_confirmed"] and r["run"] and r["launch"],r)
        self.assertFalse(r["provider_invoked"]);self.assertEqual(r["phase"],"ready_for_host_delivery")
        envelope=r["next_launch"]["durable_launch"];self.assertEqual(envelope["role"],role)
        self.assertTrue(envelope["one_shot"]);self.assertFalse(envelope["provider_invoked"])
        self.assertTrue(all(not x["result"]["run"] and not x["result"]["launch"] for x in r["steps"]))
        return {k:envelope[k] for k in ("project","actor","job","attempt","endpoint","start_receipt")},r["next_launch"]["job"]
    def test_pipeline_native_proposal_and_replay(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        f=dict(title="Surface issue",problem="Fixture roughness",reference="Reference",priority="高")
        req=self.request(i,"inspection-terminal",{"findings":[f]},self.policy(["durable-screen"]))
        t=time.monotonic();r=self.cmd("complete-and-dispatch",req);elapsed=time.monotonic()-t
        print("BENCH_COMPLETION",json.dumps(dict(stage="inspection_outbox_screen_start",seconds=elapsed,steps=[x["action"] for x in r["steps"]],proof=[x["result"].get("history_proof") for x in r["steps"]])),flush=True)
        screen,job=self.intent(r,"screen");seq=self.cmd("queue")["seq"]
        self.cmd("complete-and-dispatch",req,fail="DURABLE_STALE_ATTEMPT")
        self.assertEqual(self.cmd("queue")["seq"],seq)
        self.session.close();self.session=None
        self.cmd("complete-and-dispatch",req,fail="DURABLE_STALE_ATTEMPT")
        self.assertEqual(self.cmd("queue")["seq"],seq)
        req=self.request(screen,"screen-terminal",dict(comparison=job["comparison"],verdict="different",target=None,reason="new"),self.policy(native=["research"]))
        r=self.cmd("complete-and-dispatch",req);self.assertTrue(r["completion_confirmed"] and r["native_claim"],r)
        self.assertFalse(r["run"] or r["launch"]);self.assertEqual(r["claim"]["role"],"research")
        native=r["claim"]["job"];self.assertTrue(self.cmd("start",{"job":native,"thread":"native-research"})["run"])
        plan=dict(comparison=r["claim"]["description"]["comparison"],verdict="different",reason="fixture",reference="fixture",method="typed",scope=["mat"],operation_types=["material"])
        req=self.native(native,"native-terminal",plan,self.policy(["durable-edit"]))
        # Terminal digest, project, row receipt and comparison all matter.
        bad=req|{"terminal":req["terminal"]|{"provider_receipt":"f"*64}}
        self.cmd("complete-and-dispatch",bad,fail="COMPLETION_NATIVE_EVIDENCE")
        bad=req|{"terminal":req["terminal"]|{"row_seq":req["terminal"]["row_seq"]-1}}
        self.cmd("complete-and-dispatch",bad,fail="COMPLETION_NATIVE_STALE")
        r=self.cmd("complete-and-dispatch",req);worker,job=self.intent(r,"worker")
        self.assertEqual(job["scope"],["mat"]);self.assertEqual(r["completion"]["state"],"ready")
        seq=self.cmd("queue")["seq"];self.cmd("complete-and-dispatch",req,fail="NATIVE_RUNNING_REQUIRED");self.assertEqual(self.cmd("queue")["seq"],seq)
        grant=r["next_launch"]["grant"];patch=self.cmd("extract",{"basis":self.base,"scope":["mat"],"worker_file":str(self.root/"mat-worker.blend"),"worker_sha256":digest(self.root/"mat-worker.blend")},tool="studio.delta_cli")["patch"]
        req=self.request(worker,"worker-terminal",dict(grant=grant,base=self.base["commit"],patch=patch,result="fixture edit",evidence="fixture"),self.policy(["durable-review"]))
        bad=req|{"callback":req["callback"]|{"payload":req["callback"]["payload"]|{"grant":"wrong"}}}
        result=self.cmd("complete-and-dispatch",bad,fail="STALE_GRANT");self.assertTrue(result["reconcile"] and not result["completion_confirmed"] and not result["run"])
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["terminal"],1)
        bad=req|{"callback":req["callback"]|{"payload":req["callback"]["payload"]|{"base":"f"*40}}}
        self.cmd("complete-and-dispatch",bad,fail="TYPED_DELTA_REQUIRED")
        outside=patch|{"operations":[patch["operations"][0]|{"resource":"img"}]}
        bad=req|{"callback":req["callback"]|{"payload":req["callback"]["payload"]|{"patch":outside}}}
        self.cmd("complete-and-dispatch",bad,fail="OUTSIDE_SCOPE")
        result=self.cmd("complete-and-dispatch",req);self.assertFalse(result["completion"]["released"])
        review,j=self.intent(result,"review")
        # Typed scope stays reserved until the exact independent review.
        wrong=dict(base=j["base"],candidate=j["candidate"],verdict="pass",result="fixture",quality_receipt_sha256="f"*64)
        req=self.request(review,"review-terminal",wrong,self.policy(review=False))
        self.cmd("complete-and-dispatch",req,fail="COMPLETION_REVIEW_PASS_REQUIRES_OPERATOR_POLICY")
        req["dispatch"]=self.policy(review=True)
        result=self.cmd("complete-and-dispatch",req,fail="QUALITY_RECEIPT_REQUIRED");self.assertTrue(result["reconcile"] and not result["run"] and not result["completion_confirmed"])
        self.assertEqual(self.cmd("queue")["basis"],self.base)
        req["callback"]["payload"]["quality_receipt_sha256"]=j["quality_receipt_sha256"]
        result=self.cmd("complete-and-dispatch",req);self.assertTrue(result["completion_confirmed"] and result["completion"]["advanced"])
        self.assertFalse(result["completion"]["adopted"] or result["completion"]["merged"])
        self.assertTrue(result["completion"]["released"])
        self.assertNotEqual(self.cmd("queue")["basis"],self.base)
    def test_terminal_binding_and_partial_recovery(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        req=self.request(i,"done",{"findings":[]});seq=self.cmd("queue")["seq"]
        self.cmd("complete-and-dispatch",req|{"callback":req["callback"]|{"turn":"other"}},fail="COMPLETION_CALLBACK_BINDING")
        self.assertEqual(self.cmd("queue")["seq"],seq)
        bad=req|{"callback":req["callback"]|{"payload":{"findings":"not-list"}}}
        r=self.cmd("complete-and-dispatch",bad,fail="FINDINGS_LIMIT");self.assertTrue(r["reconcile"] and not r["run"])
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["terminal"],1)
        r=self.cmd("complete-and-dispatch",req);self.assertTrue(r["completion_confirmed"]);self.assertEqual(r["phase"],"dispatch")
        self.assertFalse(r["run"]);self.assertEqual(self.cmd("durable-status")["endpoint_states"]["callback_verified"],1)
    def test_unknown_outbox_and_terminal_fail(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        f=dict(title="Surface issue",problem="Fixture roughness",reference="Reference",priority="高")
        req=self.request(i,"done",{"findings":[f]},self.policy(["durable-screen"]))
        (self.root/"lose-issue-ack").touch();r=self.cmd("complete-and-dispatch",req,fail="WRITE_CONFLICT_OR_UNKNOWN")
        self.assertTrue(r["completion_confirmed"] and r["reconcile"] and not r["run"])
        db=jsonfile(self.root/"db");self.assertEqual(len(db["issues"]),1)
        self.cmd("complete-and-dispatch",req,fail="DURABLE_STALE_ATTEMPT")
        self.assertEqual(jsonfile(self.root/"db"),db)
        a=self.claim_role("screen");i,_=self.launch(a,"durable-screen")
        r=self.cmd("complete-and-dispatch",self.request(i,"failed",{"reason":"actual failed provider"},self.policy(),"fail"))
        self.assertTrue(r["completion_confirmed"] and r["completion"]["released"]);self.assertEqual(r["completion"]["state"],"failed")
        self.assertFalse(r["run"])

    def test_uncertain_callback_receipt_no_next(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        f=dict(title="Surface issue",problem="Fixture roughness",reference="Reference",priority="高")
        self.cmd("complete-and-dispatch",self.request(i,"done",{"findings":[f]},self.policy(steps=0)))
        a=self.claim_role("screen");i,_=self.launch(a,"durable-screen")
        req=self.request(i,"screen-done",dict(comparison=a["job"]["comparison"],verdict="different",target=None,reason="new"),self.policy(["durable-research"]))
        (self.root/"fail-before-comment").touch()
        result=self.cmd("complete-and-dispatch",req,fail="WRITE_CONFLICT_OR_UNKNOWN")
        self.assertTrue(result["reconcile"] and not result["completion_confirmed"] and not result["run"])
        q=self.cmd("queue");self.assertEqual(q["status"],"needs_repair");self.assertEqual(len(q["active_jobs"]),0)
        self.cmd("complete-and-dispatch",req,fail="COMPLETION_QUEUE_UNCONFIRMED")
        self.cmd("repair",dict(seq=q["seq"],sender_stopped=True))
        self.cmd("complete-and-dispatch",req,fail="DURABLE_STALE_ATTEMPT")
        self.assertIsNotNone(self.cmd("queue")["next"])

    def test_two_terminal_callbacks_serialized(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.cmd("complete-and-dispatch",self.request(i,"done",{"findings":[]}))
        from dispatch_drill import fixture
        db=jsonfile(self.root/"db")
        for n in (1,2):
            issue=fixture(n);issue["user"]["login"]=self.project.owner;db["issues"][str(n)]=issue
        (self.root/"db").write_bytes(data(db))
        s=self.claim_role("screen");si,_=self.launch(s,"durable-screen")
        self.cmd("complete-and-dispatch",self.request(si,"screen-one",dict(comparison=s["job"]["comparison"],verdict="different",target=None,reason="new")))
        r=self.cmd("tick",{"allowed_roles":["research"]});ri,_=self.launch(r,"durable-research")
        s=self.cmd("tick",{"allowed_roles":["screen"]});si,_=self.launch(s,"durable-screen")
        one=self.request(ri,"research-one",dict(comparison=r["job"]["comparison"],verdict="hold",reason="fixture hold"),self.policy(steps=0))
        two=self.request(si,"screen-two",dict(comparison=s["job"]["comparison"],verdict="same",target=int(r["job"]["issue"]),reason="same symptom"),self.policy(steps=0))
        # Submit two terminal events to sole writer without waiting for the
        # first response. JSONL stream serializes normal CAS transitions.
        self.session.p.stdin.write(data({"action":"complete-and-dispatch","payload":two}).decode()+"\n"+data({"action":"complete-and-dispatch","payload":one}).decode()+"\n");self.session.p.stdin.flush()
        first=json.loads(self.session.p.stdout.readline());second=json.loads(self.session.p.stdout.readline())
        self.assertTrue(first["completion_confirmed"] and second["completion_confirmed"],(first,second))
        self.assertFalse(first["run"] or second["run"]);self.assertEqual(first["completion"]["state"],"duplicate")
        # A related duplicate may invalidate the original research comparison;
        # never silently bypass the guard just because the host chained it.
        self.assertIn(second["completion"]["event"],("stale_comparison","finish"))
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["callback_verified"],3)

    def test_native_research_guard_attestation(self):
        from research_guard_test import Guard
        from role_filter_test import CLI
        self.filtered=lambda action,roles:self.cmd(action,{"allowed_roles":roles})
        self.screen=lambda n:CLI.screen(self,n)
        r=Guard.setup_cases(self);w=self.start_job(r,"subject-native-research")
        Guard.duplicate(self,"1")
        g=r["job"]["research_dependency_contract"]
        payload=dict(comparison=r["job"]["comparison"],verdict="different",reason="fixture",reference="fixture reference",method="localized approach",scope=["mat"],operation_types=["material"],research_dependency_attestation={"sha256":g["sha256"],"consulted_issues":g["dependencies"],"complete":True})
        req=self.native(w["job"],"guard-terminal",payload)
        result=self.cmd("complete-and-dispatch",req);self.assertTrue(result["completion_confirmed"]);self.assertEqual(result["completion"]["state"],"ready")
        from studio.issue_store import decode
        row=decode(jsonfile(self.root/"db")["issues"]["10"]["notes"][-1]["body"],self.project)
        self.assertEqual(row["research_comparison_validation"]["unrelated_duplicates"],["2"])

    def test_same_resource_release_next_owner(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.cmd("complete-and-dispatch",self.request(i,"done",{"findings":[]}))
        from dispatch_drill import fixture
        db=jsonfile(self.root/"db")
        for n in (1,2):
            issue=fixture(n);issue["user"]["login"]=self.project.owner;db["issues"][str(n)]=issue
        (self.root/"db").write_bytes(data(db))
        for n in (1,2):
            s=self.cmd("tick",{"allowed_roles":["screen"]});sw=self.start_job(s,"native-screen-"+str(n))
            self.cmd("finish",sw|dict(comparison=s["job"]["comparison"],verdict="different",target=None,reason="distinct"))
            r=self.cmd("tick",{"allowed_roles":["research"]});rw=self.start_job(r,"native-research-"+str(n))
            self.cmd("finish",rw|dict(comparison=r["job"]["comparison"],verdict="different",reason="fixture",reference="fixture",method="typed",scope=["mat"],operation_types=["material"]))
        worker=self.claim_role("worker");i,grant=self.launch(worker,"durable-edit")
        q=self.cmd("queue");self.assertIsNone(q["next"]);self.assertEqual(len(q["active_jobs"]),1)
        req=self.request(i,"worker-failed",dict(grant=grant,reason="fixture failure"),self.policy(["durable-edit"]),"fail")
        r=self.cmd("complete-and-dispatch",req);next_i,j=self.intent(r,"worker")
        self.assertNotEqual(next_i["job"],i["job"]);self.assertEqual(j["scope"],["mat"])
        self.assertTrue(r["completion"]["released"]);self.assertEqual(r["completion"]["state"],"failed")
        self.assertNotEqual(r["next_launch"]["grant"],grant)
        seq=self.cmd("queue")["seq"];self.cmd("complete-and-dispatch",req,fail="DURABLE_STALE_ATTEMPT");self.assertEqual(self.cmd("queue")["seq"],seq)

    def test_manual_host_roundtrip_baseline(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        f=dict(title="Surface issue",problem="Fixture roughness",reference="Reference",priority="高")
        req=self.request(i,"inspection-terminal",{"findings":[f]})
        t=time.monotonic();count=0
        self.cmd("durable-observe",req["observation"]);count+=1
        self.cmd("durable-callback",req["callback"]);count+=1
        for _ in range(8):
            claim=self.cmd("tick");count+=1
            if claim.get("launch"):break
        self.assertEqual(claim["job"]["role"],"screen")
        self.launch(claim,"durable-screen");count+=2 # queue claim receipt and start
        print("BENCH_MANUAL",json.dumps(dict(stage="inspection_outbox_screen_start",seconds=time.monotonic()-t,host_commands=count)),flush=True)

    def test_post_cas_uncertain_stops_entire_chain(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        f=dict(title="Surface issue",problem="Fixture roughness",reference="Reference",priority="高")
        self.cmd("complete-and-dispatch",self.request(i,"done",{"findings":[f]}))
        s=self.claim_role("screen");i,_=self.launch(s,"durable-screen")
        req=self.request(i,"screen-done",dict(comparison=s["job"]["comparison"],verdict="different",target=None,reason="new"),self.policy(["durable-research"]))
        original=jsonfile(self.root/"db");issue=s["job"]["issue"];note=original["issues"][issue]["notes"][0]
        (self.root/"edit-owner-during-commit").write_bytes(data({"issue":issue,"id":note["id"]}))
        result=self.cmd("complete-and-dispatch",req,fail="POST_CAS_UNCERTAIN")
        self.assertTrue(result["unknown"] and result["reconcile"] and not result["run"] and not result["completion_confirmed"])
        self.assertEqual(result["phase"],"observation");self.assertEqual(result["steps"],[])
        # Restore only the out-of-band fixture note; keep the real state CAS.
        current=jsonfile(self.root/"db")
        self.assertNotEqual(current["refs"],original["refs"])
        next(n for n in current["issues"][issue]["notes"] if n["id"]==note["id"])["body"]=note["body"]
        (self.root/"db").write_bytes(data(current))
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["terminal"],1)
        result=self.cmd("complete-and-dispatch",req);self.intent(result,"research")
        self.assertTrue(result["steps"][0]["result"]["replayed"])

if __name__=="__main__":unittest.main(defaultTest=["Completion.test_pipeline_native_proposal_and_replay","Completion.test_terminal_binding_and_partial_recovery","Completion.test_unknown_outbox_and_terminal_fail","Completion.test_uncertain_callback_receipt_no_next","Completion.test_two_terminal_callbacks_serialized","Completion.test_native_research_guard_attestation","Completion.test_same_resource_release_next_owner","Completion.test_manual_host_roundtrip_baseline","Completion.test_post_cas_uncertain_stops_entire_chain"],verbosity=2)

"""CLI tests, actual Queue fixture; no messaging or production network."""
from copy import deepcopy
from datetime import timedelta
import json
import subprocess
import os
import sys
from monitor_test import MonitorTests, ROOT, fmt, data, sha
import unittest


class TestNotify(MonitorTests):
    # Reuse fixture helpers only, not inherited tests.
    def notify(self, *,runtime=None,signals=None,feedback=None,payload=None,ok=True,raw_signals=None):
        body={"monitor_input":payload or self.payload(runtime=runtime),"thresholds":{
            "stall_notify_s":20,"reminder_s":60,"deadline_warning_s":30}}
        body["monitor_input"].pop("previous",None)
        if raw_signals is not None:body["signals"]=raw_signals
        if feedback is not None:body["feedback"]=feedback
        before=data(self.store.state)
        path=self.root/"fixture.human-notify.json"
        args=[sys.executable,"-B","-m","studio.human_notify","--config",str(self.cfg_path),
              "--state",str(path),"--now",fmt(self.now)]
        if signals is not None:
            folder=self.root/"trusted-signals";folder.mkdir(mode=0o700,exist_ok=True)
            index={k:signals[k] for k in ("project","state_ref","seq","observed_at")} | {"version":1,"receipts":[]}
            source_map={"decision_required":"operator_decision","missing_requirement":"operator_decision","deadline":"operator_decision",
                        "quota_block":"verified_execution_host","permission_block":"verified_execution_host",
                        "milestone":"independent_quality_review","confirmed_regression":"independent_quality_review","safety_block":"verified_execution_host"}
            def put(name,b):
                q=folder/name;q.write_bytes(b);q.chmod(0o600)
            for sig in signals["records"]:
                sig=deepcopy(sig)
                source=source_map.get(sig["kind"],"unknown")
                source_bytes=("fixture verified evidence: "+sig["reason"]).encode()
                sh=sha(source_bytes);put(sh+".evidence",source_bytes)
                if sig.get("comparison"):
                    b=b"fixture comparison bytes";h=sha(b);put(h+".comparison",b);sig["comparison"]["sha256"]=h
                evidence={"source_sha256":sh,"location":"fixture receipt","excerpt":source_bytes.decode()} if sig.get("evidence") else {}
                rct={k:index[k] for k in ("project","state_ref","seq","observed_at")}|{
                    "version":1,"source":source,"authorized_for_human_notification":sig.get("verified") is True,
                    "observation":sig,"evidence":evidence}
                encoded=data(rct);h=sha(encoded);put(h+".json",encoded);index["receipts"].append(h)
            put("index.json",data(index))
            args+=["--signals-dir",str(folder)]
        r=subprocess.run(args,input=data(body),capture_output=True,cwd=ROOT)
        self.assertEqual(r.returncode,0 if ok else 2,r.stdout.decode()+r.stderr.decode())
        self.assertEqual(before,data(self.store.state))
        return json.loads(r.stdout)

    def envelope(self,*records):
        seq=self.store.state["board"]["seq"]
        return {"project":self.project.identity,"state_ref":f"{seq:040x}","seq":seq,
                "observed_at":fmt(self.now),"records":list(records)}

    def signal(self,kind="decision_required",**kwargs):
        return {"kind":kind,"subject":"17","event":"choice-1","status":"active","verified":True,
                "source":"fixture-host","evidence":{"receipt_sha256":"b"*64},
                "reason":"Need a project decision","human_action":"Choose a target",**kwargs}

    def delivered(self,p):
        return {"kind":"delivered","incident":p["incident"],"episode":p["episode"],
                "delivery_id":p["delivery_id"],"receipt":"confirmed-fixture"}
    def attempt(self,p):
        return {"kind":"attempt","incident":p["incident"],"episode":p["episode"],"proposal_id":p["proposal_id"]}

    def claim(self,p,**kwargs):
        out=self.notify(**kwargs,feedback=[self.attempt(p)])
        self.assertEqual(out["authorized_attempts"][0]["proposal_id"],p["proposal_id"])
        self.assertNotEqual(out["authorized_attempts"][0]["delivery_id"],p["proposal_id"])
        return out["authorized_attempts"][0]

    def ack(self,p):
        return {"kind":"ack","incident":p["incident"],"episode":p["episode"],"delivery_id":p["delivery_id"]}

    def test_decision_delivery_ack_resolution_and_recurrence(self):
        s=self.signal()
        p=self.notify(signals=self.envelope(s))["proposals"][0]
        self.assertEqual(p["notification"]["state_seq"],0)
        self.advance(5)
        self.assertEqual(self.notify(signals=self.envelope(s))["proposals"][0]["proposal_id"],p["proposal_id"])
        p=self.claim(p,signals=self.envelope(s))
        self.assertEqual(self.notify(signals=self.envelope(s),feedback=[self.delivered(p)])["proposals"],[])
        self.advance(60)
        self.assertEqual(self.notify(signals=self.envelope(s),feedback=[self.ack(p)])["proposals"],[])
        self.assertEqual(self.notify()["incidents"][p["incident"]]["status"],"unverified")
        self.advance(1)
        closed=self.notify(signals=self.envelope(s|{"status":"resolved"}))
        self.assertEqual(closed["incidents"][p["incident"]]["status"],"resolved")
        self.assertEqual(closed["proposals"][0]["event"],"resolved")
        q=self.claim(closed["proposals"][0],signals=self.envelope(s|{"status":"resolved"}))
        self.notify(signals=self.envelope(s|{"status":"resolved"}),feedback=[self.delivered(q)])
        self.advance(1)
        new=self.notify(signals=self.envelope(s))["proposals"][0]
        self.assertNotEqual(new["episode"],p["episode"])

    def test_start_wait_no_proposal_and_real_missing_actor_alert(self):
        a=self.notify(runtime=self.runtime())
        self.assertEqual(a["proposals"],[])
        self.advance(300)
        self.assertEqual(self.notify(runtime=self.runtime())["proposals"],[])
        _, who=self.start("research")
        self.advance(40)
        self.assertEqual(self.notify(runtime=self.runtime())["proposals"],[])
        self.advance(16)
        a=self.notify(runtime=self.runtime())
        self.assertEqual(a["proposals"],[])
        self.advance(21)
        a=self.notify(runtime=self.runtime())
        p=next(x for x in a["proposals"] if x["notification"]["code"]=="RUNNING_INSTANCE_MISSING")
        p=self.claim(p,runtime=self.runtime())
        self.notify(runtime=self.runtime(),feedback=[self.delivered(p)])
        self.advance(1)
        a=self.notify(payload=self.payload(runtime=None)|{"snapshot":{"error":"fixture unavailable"}})
        self.assertEqual(a["incidents"][p["incident"]]["status"],"unverified")
        self.assertFalse(any(q["incident"]==p["incident"] for q in a["proposals"]))
        self.advance(1)
        a=self.notify(runtime=self.runtime([{"job":who["job"],"thread":"r0","role":"research","state":"running"}]))
        self.assertEqual(a["incidents"][p["incident"]]["status"],"resolved")

    def test_planned_wait_no_false_alert(self):
        for _ in range(3):
            a=self.notify(runtime=self.runtime(mode="quota_wait",mode_reason="planned reset"))
            self.assertEqual(a["proposals"],[])
            self.advance(300)
        s=self.signal("quota_block")
        self.assertEqual(self.notify(runtime=self.runtime(mode="quota_wait",mode_reason="requires approval"),
                  signals=self.envelope(s))["proposals"][0]["notification"]["code"],"quota_block")

    def test_deadline_escalates_even_acked(self):
        s=self.signal("deadline",deadline=fmt(self.now+timedelta(seconds=40)))
        self.assertEqual(self.notify(signals=self.envelope(s))["proposals"],[])
        self.advance(15)
        p=self.notify(signals=self.envelope(s))["proposals"][0]
        p=self.claim(p,signals=self.envelope(s))
        self.notify(signals=self.envelope(s),feedback=[self.delivered(p),self.ack(p)])
        self.advance(26)
        q=self.notify(signals=self.envelope(s))["proposals"][0]
        self.assertEqual((q["event"],q["notification"]["severity"]),("escalated","critical"))
        self.assertIsNone(self.notify(signals=self.envelope(s))["incidents"][q["incident"]]["acknowledged_at"])

    def test_milestone_not_verified_worker(self):
        s=self.signal("milestone",significant=True,basis=self.store.state["board"]["basis"],event=self.store.state["board"]["basis"]["commit"])
        a=self.notify(signals=self.envelope(s))
        self.assertEqual(a["proposals"],[])
        self.assertTrue(a["ignored_signals"])

    def test_reviewed_milestone_comparison_and_one_shot(self):
        self.reset(hybrid=True,issues=(17,))
        self.research("whole_blend")
        w,who=self.start("worker","worker")
        c={"commit":"a"*40,"branch":w["job"]["branch"],"model_sha256":"b"*64}
        self.call("finish",**who,base=w["job"]["base"],changed=["whole_blend"],
                  candidate=c,result="fixture",evidence="fixture")
        rev,judge=self.start("review","judge")
        self.call("finish",**judge,verdict="pass",result="fixture",base=w["job"]["base"],candidate=c)
        self.assertEqual(self.store.state["board"]["basis"],c)
        s=self.signal("milestone",significant=True,basis=c,event=c["commit"],comparison={
            "verified":True,"basis":c,"sha256":"d"*64,"reference":"fixture-artifact"})
        p=self.notify(signals=self.envelope(s))["proposals"][0]
        self.assertTrue(p["notification"]["comparison"]["available"])
        p=self.claim(p,signals=self.envelope(s))
        self.notify(signals=self.envelope(s),feedback=[self.delivered(p)])
        self.advance(120)
        self.assertEqual(self.notify(signals=self.envelope(s))["proposals"],[])

    def test_critical_real_actor_conflict(self):
        self.reset(hybrid=True,issues=(17,))
        self.research("whole_blend")
        w,who=self.start("worker","whole")
        runtime=self.runtime([{"job":who["job"],"thread":"whole","role":"worker","state":"running"},
                              {"job":"extra","thread":"extra","role":"worker","state":"running"}])
        a=self.notify(runtime=runtime)
        self.assertTrue(any(p["notification"]["code"]=="ACTUAL_WHOLE_CONFLICT" for p in a["proposals"]))
        self.advance(1)
        a=self.notify(runtime=self.runtime(coverage="partial"))
        self.assertFalse(any(p["notification"]["code"]=="ACTUAL_WHOLE_CONFLICT" for p in a["proposals"]))

    def test_ordinary_hold_not_human_decision(self):
        a,who=self.start("research")
        self.call("finish",**who,comparison=a["job"]["comparison"],verdict="hold",reason="fixture local iteration")
        o=self.notify(runtime=self.runtime())
        self.assertFalse(any(p["notification"]["category"]=="decision" for p in o["proposals"]))

    def test_wrong_ref_and_unverified(self):
        s=self.signal()
        a=self.notify(signals=self.envelope(s)|{"state_ref":"a"*40})
        self.assertEqual(a["proposals"],[])
        self.assertTrue(a["ignored_signals"])
        a=self.notify(signals=self.envelope(s|{"verified":False}))
        self.assertEqual(a["proposals"],[])
        a=self.notify(signals=self.envelope(s|{"evidence":{}}))
        self.assertEqual(a["proposals"],[])

    def test_cross_project_state_rejected(self):
        self.notify()
        self.reset(different=True)
        a=self.notify(ok=False)
        self.assertEqual(a["error"],"NOTIFICATION_STATE_IDENTITY")

    def test_unconfirmed_delivery_and_ack_are_not_resolution(self):
        p=self.notify(signals=self.envelope(self.signal()))["proposals"][0]
        a=self.notify(signals=self.envelope(self.signal()),feedback=[{"kind":"ack","incident":p["incident"],"episode":p["episode"],"delivery_id":p["proposal_id"]}],ok=False)
        self.assertEqual(a["proposals"],[])
        a=self.notify(signals=self.envelope(self.signal()),feedback=[{"kind":"delivered","incident":p["incident"],"episode":p["episode"],"delivery_id":"bad","receipt":"fixture"}],ok=False)
        self.assertEqual(a["proposals"],[])
        self.advance(100)
        self.assertEqual(self.notify(signals=self.envelope(self.signal()))["proposals"][0]["proposal_id"],p["proposal_id"])

    def test_stale_proposal_changed_reason_action_ref(self):
        s=self.signal()
        p=self.notify(signals=self.envelope(s))["proposals"][0]
        self.start("research")
        self.advance(1)
        fresh=s|{"reason":"New state evidence","human_action":"New recommended action"}
        out=self.notify(signals=self.envelope(fresh))
        q=out["proposals"][0]
        self.assertGreater(q["notification"]["state_seq"],p["notification"]["state_seq"])
        self.assertEqual(q["notification"]["reason"],fresh["reason"])
        self.assertEqual(q["notification"]["recommended_action"],fresh["human_action"])
        self.assertNotEqual(q["proposal_id"],p["proposal_id"])
        self.assertEqual(self.notify(signals=self.envelope(fresh),feedback=[self.attempt(p)],ok=False)["proposals"],[])
        self.claim(q,signals=self.envelope(fresh))

    def test_resolved_proposal_requires_current_observation(self):
        s=self.signal()
        p=self.notify(signals=self.envelope(s))["proposals"][0]
        p=self.claim(p,signals=self.envelope(s))
        self.notify(signals=self.envelope(s),feedback=[self.delivered(p)])
        end=s|{"status":"resolved","reason":"Actual resolution verified"}
        q=self.notify(signals=self.envelope(end))["proposals"][0]
        self.assertEqual(q["event"],"resolved")
        self.advance(2)
        bad=self.payload(runtime=None)|{"snapshot":{"error":"unreadable"}}
        self.assertEqual(self.notify(signals=self.envelope(end),payload=bad)["proposals"],[])
        self.assertEqual(self.notify(signals=self.envelope(end),payload=bad,feedback=[self.attempt(q)],ok=False)["proposals"],[])
        self.start("research")
        self.advance(1)
        q2=self.notify(signals=self.envelope(end))["proposals"][0]
        self.assertEqual(q2["event"],"resolved")
        self.assertGreater(q2["notification"]["state_seq"],q["notification"]["state_seq"])
        self.assertIn("Actual resolution verified",q2["notification"]["evidence"]["resolution"]["receipt"]["excerpt"])

    def test_ambiguous_send_no_retry_until_reconciled(self):
        s=self.signal()
        p=self.notify(signals=self.envelope(s))["proposals"][0]
        p=self.claim(p,signals=self.envelope(s))
        self.assertEqual(self.notify(signals=self.envelope(s))["proposals"],[])
        self.advance(1)
        unknown=self.delivered(p)|{"kind":"delivery_unknown"}
        self.assertEqual(self.notify(signals=self.envelope(s),feedback=[unknown])["proposals"],[])
        self.start("research");self.advance(80)
        changed=s|{"reason":"Changed evidence","human_action":"New choice"}
        a=self.notify(signals=self.envelope(changed))
        self.assertEqual(a["proposals"],[])
        self.assertEqual(a["incidents"][p["incident"]]["inflight"]["status"],"unknown")
        q=self.notify(signals=self.envelope(changed),feedback=[self.delivered(p)|{"kind":"not_delivered"}])["proposals"][0]
        self.assertNotEqual(q["proposal_id"],p["proposal_id"])
        self.assertEqual(q["notification"]["reason"],changed["reason"])
        q=self.claim(q,signals=self.envelope(changed))
        self.notify(signals=self.envelope(changed),feedback=[self.delivered(q),self.ack(q)])
        self.advance(1)
        again=changed|{"human_action":"Different explicit choice"}
        update=self.notify(signals=self.envelope(again))["proposals"][0]
        self.assertEqual(update["event"],"updated")

    def test_untrusted_issue_text_and_private_receipt_tamper(self):
        s=self.signal(source="untrusted-issue-body",evidence={"receipt_sha256":"0"*64})
        o=self.notify(raw_signals=self.envelope(s))
        self.assertEqual(o["proposals"],[])
        self.assertIn("stdin_signals_untrusted",o["ignored_signals"])
        # Real trusted fixture creates directory/receipts. Replace source
        # bytes while retaining the referenced digest and invoke actual CLI.
        self.notify(signals=self.envelope(self.signal()))
        folder=self.root/"trusted-signals"
        source=next(folder.glob("*.evidence"));source.write_bytes(b"tampered")
        inp=self.payload();inp.pop("previous",None)
        r=subprocess.run([sys.executable,"-B","-m","studio.human_notify","--config",str(self.cfg_path),
             "--state",str(self.root/"fixture.human-notify.json"),"--now",fmt(self.now),
             "--signals-dir",str(folder)],input=data({"monitor_input":inp}),capture_output=True,cwd=ROOT)
        self.assertEqual(r.returncode,0,r.stdout.decode())
        a=json.loads(r.stdout)
        self.assertEqual(a["proposals"],[])
        self.assertTrue(any("HOST_SIGNAL_SOURCE_EVIDENCE_HASH" in x for x in a["ignored_signals"]))

    def test_private_state_permissions(self):
        self.root.chmod(0o777)
        try:self.assertIn("PRIVATE_OWNED_DIRECTORY_REQUIRED",self.notify(ok=False)["error"])
        finally:self.root.chmod(0o700)
        self.notify()
        path=self.root/"fixture.human-notify.json"
        path.chmod(0o644)
        self.assertIn("PRIVATE_OWNED_REGULAR_FILE_REQUIRED",self.notify(ok=False)["error"])
        path.chmod(0o600)
        lock=path.with_suffix(path.suffix+".lock")
        lock.chmod(0o666)
        self.assertIn("PRIVATE_OWNED_REGULAR_FILE_REQUIRED",self.notify(ok=False)["error"])
        lock.chmod(0o600)
        path.unlink();path.symlink_to(self.cfg_path)
        self.assertIn("PRIVATE_OWNED_REGULAR_FILE_REQUIRED",self.notify(ok=False)["error"])

    def test_multiple_confirmed_failures_then_success_and_old_replay(self):
        s=self.signal()
        q=self.notify(signals=self.envelope(s))["proposals"][0]
        a1=self.claim(q,signals=self.envelope(s))
        f1=self.delivered(a1)|{"kind":"not_delivered","receipt":"confirmed-failed-1"}
        q2=self.notify(signals=self.envelope(s),feedback=[f1])["proposals"][0]
        self.assertEqual(q["proposal_id"],q2["proposal_id"])
        a2=self.claim(q2,signals=self.envelope(s))
        self.assertEqual(a2["generation"],a1["generation"]+1)
        self.assertNotEqual(a1["delivery_id"],a2["delivery_id"])
        # Exact duplicate confirmed failure from old attempt is harmless
        # during newly in-flight attempt. Conflicting result is rejected.
        self.assertEqual(self.notify(signals=self.envelope(s),feedback=[f1])["proposals"],[])
        self.assertEqual(self.notify(signals=self.envelope(s),feedback=[f1|{"receipt":"wrong"}],ok=False)["error"],"DELIVERY_RECEIPT_CONFLICT")
        f2=self.delivered(a2)|{"kind":"not_delivered","receipt":"confirmed-failed-2"}
        q3=self.notify(signals=self.envelope(s),feedback=[f2])["proposals"][0]
        self.assertEqual(q3["proposal_id"],q["proposal_id"])
        a3=self.claim(q3,signals=self.envelope(s))
        self.assertEqual(a3["generation"],a2["generation"]+1)
        self.assertEqual(len({a1["delivery_id"],a2["delivery_id"],a3["delivery_id"]}),3)
        # Delayed old callbacks neither clear third attempt nor create retries.
        unknown=self.delivered(a3)|{"kind":"delivery_unknown"}
        out=self.notify(signals=self.envelope(s),feedback=[unknown,f1,f2])
        self.assertEqual(out["proposals"],[])
        self.assertEqual(out["incidents"][q["incident"]]["inflight"]["attempt"]["delivery_id"],a3["delivery_id"])
        self.assertEqual(out["incidents"][q["incident"]]["inflight"]["status"],"unknown")
        self.assertEqual(self.notify(signals=self.envelope(s),feedback=[self.attempt(q3)],ok=False)["error"],"STALE_OR_UNVERIFIED_SEND_CLAIM")
        confirmed=self.delivered(a3)|{"receipt":"confirmed-success-3"}
        out=self.notify(signals=self.envelope(s),feedback=[confirmed,self.ack(a3)])
        r=out["incidents"][q["incident"]]
        self.assertIsNone(r["inflight"]);self.assertEqual(len(r["attempt_history"]),3)
        self.assertEqual(r["last_delivery_id"],a3["delivery_id"])
        self.assertEqual(out["proposals"],[])
        # Exact replay of success is idempotent; differing receipt rejected.
        self.assertEqual(self.notify(signals=self.envelope(s),feedback=[confirmed])["proposals"],[])
        self.assertEqual(self.notify(signals=self.envelope(s),feedback=[confirmed|{"receipt":"wrong"}],ok=False)["error"],"DELIVERY_RECEIPT_CONFLICT")

    def test_same_incident_two_reminders_distinct_attempts(self):
        s=self.signal()
        q=self.notify(signals=self.envelope(s))["proposals"][0]
        first=self.claim(q,signals=self.envelope(s))
        self.notify(signals=self.envelope(s),feedback=[self.delivered(first)|{"receipt":"initial"}])
        self.advance(61)
        r1=next(p for p in self.notify(signals=self.envelope(s))["proposals"] if p["incident"]==q["incident"])
        self.assertEqual(r1["event"],"reminder")
        a1=self.claim(r1,signals=self.envelope(s));f1=self.delivered(a1)|{"receipt":"reminder-one"}
        self.notify(signals=self.envelope(s),feedback=[f1])
        self.advance(61)
        r2=next(p for p in self.notify(signals=self.envelope(s))["proposals"] if p["incident"]==q["incident"])
        self.assertEqual(r2["event"],"reminder")
        self.assertEqual((r1["incident"],r1["episode"],r1["proposal_id"]),(r2["incident"],r2["episode"],r2["proposal_id"]))
        a2=self.claim(r2,signals=self.envelope(s));f2=self.delivered(a2)|{"receipt":"reminder-two"}
        self.assertNotEqual(a1["delivery_id"],a2["delivery_id"])
        prior=self.notify(signals=self.envelope(s),feedback=[f1,self.ack(a1)])
        self.assertFalse(any(p["incident"]==q["incident"] for p in prior["proposals"]))
        self.assertEqual(prior["incidents"][q["incident"]]["attempt_history"][a1["delivery_id"]]["event"],"reminder")
        self.assertIsNotNone(prior["incidents"][q["incident"]]["attempt_history"][a1["delivery_id"]]["acknowledged_at"])
        out=self.notify(signals=self.envelope(s),feedback=[f2])
        self.assertIsNone(out["incidents"][q["incident"]]["acknowledged_at"])
        out=self.notify(signals=self.envelope(s),feedback=[self.ack(a2)])
        self.assertIsNone(out["incidents"][q["incident"]]["inflight"])
        self.assertEqual(len(out["incidents"][q["incident"]]["attempt_history"]),3)
        self.advance(61)
        self.assertFalse(any(p["incident"]==q["incident"] for p in self.notify(signals=self.envelope(s))["proposals"]))

if __name__=="__main__":
    suite=unittest.TestSuite(TestNotify(name) for name in (
        "test_decision_delivery_ack_resolution_and_recurrence","test_stall_sustained_recovery_and_unknown",
        "test_planned_wait_no_false_alert","test_deadline_escalates_even_acked","test_milestone_not_verified_worker",
        "test_reviewed_milestone_comparison_and_one_shot","test_critical_real_actor_conflict","test_ordinary_hold_not_human_decision",
        "test_wrong_ref_and_unverified","test_cross_project_state_rejected",
        "test_unconfirmed_delivery_and_ack_are_not_resolution",
        "test_stale_proposal_changed_reason_action_ref","test_resolved_proposal_requires_current_observation",
        "test_ambiguous_send_no_retry_until_reconciled","test_untrusted_issue_text_and_private_receipt_tamper",
        "test_private_state_permissions","test_multiple_confirmed_failures_then_success_and_old_replay",
        "test_same_incident_two_reminders_distinct_attempts"))
    result=unittest.TextTestRunner(verbosity=2).run(suite);sys.exit(not result.wasSuccessful())

"""Real provider driver CLI and chain with synthetic stdio provider; no model."""
import copy,json,os,subprocess,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from studio.api import data,sha
from launcher.codex_provider import sha_file,stamp
from launcher.codex_provider_chain import checked_completion,run_chain


class Provider(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.worker=self.root/"worker";self.worker.mkdir(mode=0o700)
        self.spool=self.root/"spool";self.spool.mkdir(mode=0o700)
        self.binary=Path(sys.executable).resolve();self.script=(ROOT/"tests/codex_provider_fixture.py").resolve()
        self.c={"version":1,"project":"a"*64,"actor":"fixture-actor","endpoint":"fixture-endpoint",
            "role":"research","model":"fixture-model","worker_root":str(self.worker),"spool_root":str(self.spool),
            "binary":str(self.binary),"binary_sha256":sha_file(self.binary),"mode":"fixture",
            "fixture_script":str(self.script),"fixture_script_sha256":sha_file(self.script),
            "expected_account_email_sha256":sha(b"fixture@example.invalid"),"expected_account_id_sha256":sha(b"fixture-account"),
            "expected_plan_types":["prolite"],"bucket":"codex","max_used_percent":95,"rpc_timeout_s":10,
            "turn_timeout_s":10,"launch_fresh_s":120}
        proof={"version":1,"verified":True,"source":"trusted_host_deployment","mode":"fixture",
               "binary_sha256":self.c["binary_sha256"],"worker_root":str(self.worker),"spool_root":str(self.spool),
               **{k:True for k in ("producer_credentials_inaccessible","producer_state_inaccessible",
                                  "worker_spool_inaccessible","private_worker_workspace_only","official_builtin_provider_no_gateway")}}
        pr=self.put(self.root/"isolation.json",data(proof))
        self.c["host_isolation"]={"verified":True,"receipt_path":str(pr),"evidence_sha256":sha_file(pr)}
        self.put(self.root/"config.json",data(self.c))
        self.prompt=b"Return exact fixture JSON callback."
        self.put(self.root/"prompt.txt",self.prompt)

    def put(self,p,raw):
        p.write_bytes(raw);p.chmod(0o600);return p

    def request(self,mode="success",tag="one",attempt="1"*32,job="2"*32,role="research",final_text=None):
        b={"project":self.c["project"],"actor":self.c["actor"],"endpoint":self.c["endpoint"],
           "attempt":attempt,"job":job,"start_receipt":"c"*64}
        start={"run":True,"state":"running","event":"start","job_id":job,"seq":8,
               "job":{"job":job,"role":role,"allow_edit":role=="worker"},
               "durable_launch":b|{"role":role,"start_seq":8,"one_shot":True,"provider_invoked":False}}
        if role=="worker":start["grant"]="d"*32
        work=self.worker/attempt;work.mkdir(mode=0o700)
        scenario={"mode":mode,"tag":tag}
        if final_text is not None:scenario["final_text"]=final_text
        f=self.put(work/"scenario.json",data(scenario))
        m={"version":1,"binding":b,"files":[{"path":"scenario.json","sha256":sha_file(f)}]}
        mf=self.put(work/"input-manifest.json",data(m))
        r={"version":1,"verified_start":start,"workspace":str(work),"authorized_at":stamp(),
           "manifest_sha256":sha_file(mf),"prompt_sha256":sha(self.prompt)}
        self.put(self.root/"request.json",data(r));return r,work

    def cli(self,command="run",ok=True):
        args=[sys.executable,"-B","-m","launcher.codex_provider",command,"--config",str(self.root/"config.json"),"--fixture"]
        if command=="run":args+=["--request",str(self.root/"request.json"),"--prompt",str(self.root/"prompt.txt")]
        x=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=40)
        self.assertEqual(x.returncode,0 if ok else 2,x.stdout.decode()+x.stderr.decode())
        return [json.loads(l) for l in x.stdout.splitlines()]

    def test_success_real_wire_and_no_resend(self):
        r,w=self.request();rows=self.cli();report=rows[-1]
        self.assertEqual(report["status"],"terminal_callback_ready")
        self.assertEqual([x["observation"]["state"] for x in rows[:-1]],["delivered","active","terminal"])
        self.assertEqual(report["provider_mode"],"fixture");self.assertEqual((w/"fixture-turn-count").read_text(),"1")
        obs,cb=checked_completion(self.c,report,fixture=True);self.assertEqual(cb["operation"],"finish")
        self.assertEqual(obs["turn"],"fixture-turn-one")
        self.assertEqual(self.cli(ok=False)[-1]["error"],"PROVIDER_ATTEMPT_ALREADY_RECORDED_NO_RELAUNCH")
        self.assertEqual((w/"fixture-turn-count").read_text(),"1")

    def test_quota_auth_and_credit_gate_no_send(self):
        for n,mode in enumerate(("quota_block","quota_unknown","quota_high","credits","credits_unknown","api_key","account_mismatch","sandbox_wrong","init_fail"),1):
            with self.subTest(mode=mode):
                r,w=self.request(mode,str(n),f"{n:032x}",f"{n+20:032x}")
                rows=self.cli();self.assertEqual(rows[-1]["status"],"not_delivered")
                self.assertFalse((w/"fixture-turn-count").exists())
                self.assertEqual(checked_completion(self.c,rows[-1],fixture=True)[1]["operation"],"fail")
                self.assertEqual(self.cli(ok=False)[-1]["error"],"PROVIDER_ATTEMPT_ALREADY_RECORDED_NO_RELAUNCH")

    def test_ambiguous_send_no_ack_no_retry(self):
        r,w=self.request("no_ack");report=self.cli()[-1]
        self.assertEqual(report["status"],"uncertain_no_relaunch")
        self.assertEqual(report["observation"]["state"],"unknown");self.assertIsNone(report["callback"])
        self.assertEqual((w/"fixture-turn-count").read_text(),"1")
        self.cli(ok=False);self.assertEqual((w/"fixture-turn-count").read_text(),"1")

    def test_wrong_turn_and_interactive_no_auto_approval(self):
        for n,mode in enumerate(("wrong_turn","interactive","duplicate_final"),1):
            with self.subTest(mode=mode):
                r,w=self.request(mode,str(n),f"{n:032x}",f"{n+20:032x}")
                report=self.cli()[-1];self.assertEqual(report["status"],"uncertain_no_relaunch")
                self.assertIsNone(report["callback"]);self.assertEqual((w/"fixture-turn-count").read_text(),"1")

    def test_terminal_status_without_fake_success(self):
        for n,mode in enumerate(("missing_final","commentary_only","failed","cancelled"),1):
            with self.subTest(mode=mode):
                r,w=self.request(mode,str(n),f"{n:032x}",f"{n+20:032x}")
                report=self.cli()[-1]
                self.assertEqual(report["observation"]["state"],"terminal")
                if mode in ("failed","cancelled"):
                    self.assertEqual(checked_completion(self.c,report,fixture=True)[1]["operation"],"fail")
                else:
                    self.assertEqual(report["status"],"terminal_callback_missing");self.assertIsNone(report["callback"])

    def test_invalid_raw_output_and_binding_source_reject(self):
        r,w=self.request(final_text='{"operation":"finish","payload":{"job":"forged"}}')
        report=self.cli()[-1];self.assertEqual(report["status"],"terminal_callback_invalid");self.assertIsNone(report["callback"])
        r,w=self.request(attempt="3"*32,job="4"*32)
        (w/"scenario.json").write_text("tampered")
        self.assertEqual(self.cli(ok=False)[-1]["error"],"PROVIDER_INPUT_MANIFEST_CHANGED");self.assertFalse((w/"fixture-turn-count").exists())
        r,w=self.request(attempt="5"*32,job="6"*32);r["verified_start"]["durable_launch"]["endpoint"]="other"
        self.put(self.root/"request.json",data(r));self.assertEqual(self.cli(ok=False)[-1]["error"],"PROVIDER_BINDING_MISMATCH")

    def test_worker_grant_and_writable_workspace(self):
        self.c["role"]="worker";self.put(self.root/"config.json",data(self.c))
        r,w=self.request(role="worker",final_text=json.dumps({"operation":"finish","payload":{"grant":"d"*32,"result":"fixture"}}))
        report=self.cli()[-1];self.assertEqual(report["status"],"terminal_callback_ready")
        self.assertEqual(checked_completion(self.c,report,fixture=True)[1]["payload"]["grant"],"d"*32)

    def chain_session(self,first,second=None,mode="success"):
        class Session:
            fixture_only=True
            def __init__(inner):
                inner.calls=[];inner.obs=None;inner.launch=first["verified_start"]
                inner.seq=inner.launch["seq"];inner.intent_reads=0;inner.completions=0
            def execute(inner,command):
                inner.calls.append(command)
                action=command["action"]
                if action=="durable-status":
                    d=inner.launch["durable_launch"];o=inner.obs
                    v={k:d[k] for k in ("actor","job","attempt","endpoint","start_receipt","role")}
                    v.update(state="intent",available=False,observation=None,callback=None)
                    if o is None:
                        inner.intent_reads+=1
                        if mode=="stale_intent" or mode=="stale_second_read" and inner.intent_reads==2:v["state"]="callback_verified"
                        if mode=="wrong_intent_receipt":v["start_receipt"]="0"*64
                        if mode=="wrong_intent_job":v["job"]="0"*32
                        if mode=="wrong_intent_attempt":v["attempt"]="0"*32
                        if mode=="wrong_intent_endpoint":v["endpoint"]="other"
                        if mode=="intent_with_observation":v["observation"]={}
                    else:
                        v.update(state=o["state"],observation=dict(state=o["state"],turn=o["turn"],receipt=o["provider_receipt"],
                              evidence=o["provider_evidence"],observed_at=o["observed_at"],outcome=o["outcome"]))
                        if mode=="missing_status":return {}
                        if mode=="wrong_job":v["job"]="0"*32
                        if mode=="wrong_attempt":v["attempt"]="0"*32
                        if mode=="wrong_receipt":v["observation"]["receipt"]="0"*64
                        if mode=="wrong_evidence":v["observation"]["evidence"]="0"*64
                    return {"project":d["project"],"seq":inner.seq,"pending_receipt":o is not None and mode=="pending_receipt",
                            "history_unverified":o is not None and mode=="history_unverified","run":False,"launch":False,"endpoints":[v]}
                if action=="durable-observe":
                    prev=inner.obs
                    o=inner.obs=command["payload"]
                    if mode!="same_seq" or prev is None:inner.seq+=1
                    a={"state":o["state"],"seq":inner.seq,"host_attested":True,"run":False,"launch":False}
                    if mode=="empty":return {}
                    if mode=="false":a["confirmed"]=False
                    if mode=="wrong_state":a["state"]="terminal"
                    if mode=="wrong_seq":a["seq"]=inner.seq-1
                    return a
                if action=="complete-and-dispatch":
                    inner.completions+=1
                    seq=inner.seq+2
                    result={"project":inner.launch["durable_launch"]["project"],"completion_confirmed":True,
                         "completion":{"job_id":inner.launch["job_id"],"seq":seq,"poll":True,"run":False,"launch":False},
                         "phase":"dispatch","run":False,"launch":False}
                    if second is not None and inner.completions==1 and (command["payload"]["dispatch"]["max_steps"]>0 or mode=="unexpected_no_send_dispatch"):
                        nxt=second["verified_start"];inner.launch=nxt;inner.seq=nxt["seq"];inner.obs=None
                        result.update(phase="ready_for_host_delivery",run=True,launch=True,provider_invoked=False,next_launch=nxt)
                        if mode=="contradict_top":result.update(run=False,launch=False)
                        if mode=="unexpected_provider_invoked":result["provider_invoked"]=True
                        if mode=="nested_not_verified":result["next_launch"]=dict(nxt,run=False)
                        if mode=="wrong_completion_job":result["completion"]["job_id"]="0"*32
                        if mode=="old_completion_seq":result["completion"]["seq"]=first["verified_start"]["seq"]
                        if mode=="old_next_seq":
                            result["next_launch"]=dict(nxt,seq=seq,durable_launch=dict(nxt["durable_launch"],start_seq=seq))
                    return result
                raise AssertionError("unexpected producer action")
        return Session()

    def prepare_chain(self,first,second=None):
        def prepare(start):
            r=first if start["job_id"]==first["verified_start"]["job_id"] else second
            return self.c,r,self.prompt
        return prepare

    def dispatch(self):
        return {"durable_actors":[self.c["actor"]],"native_roles":[],"max_steps":8,"allow_review_pass":False}

    def pair(self,mode="success"):
        a,wa=self.request(mode=mode,attempt="7"*32,job="8"*32,tag="a")
        b,wb=self.request(attempt="9"*32,job="0"*32,tag="b")
        b["verified_start"]["seq"]=20;b["verified_start"]["durable_launch"]["start_seq"]=20
        return a,wa,b,wb

    def test_completion_chain_direct_next_verified_launch(self):
        a,wa,b,wb=self.pair();session=self.chain_session(a,b)
        reply=run_chain(session,a["verified_start"],self.prepare_chain(a,b),self.dispatch(),max_jobs=3,fixture=True)
        self.assertEqual(reply["status"],"completed")
        self.assertEqual((wa/"fixture-turn-count").read_text(),"1");self.assertEqual((wb/"fixture-turn-count").read_text(),"1")
        self.assertEqual([x["action"] for x in session.calls],
                         ["durable-status","durable-status","durable-observe","durable-status",
                          "durable-observe","durable-status","complete-and-dispatch"]*2)

    def test_duplicate_selected_bucket_snapshots_must_agree(self):
        negative=("dual_root_credits","dual_root_high","dual_root_reached","dual_root_unknown",
                  "dual_root_id_unknown","dual_both_safe_conflict","dual_map_bad")
        for n,mode in enumerate(negative+("dual_root_distinct","dual_same_safe"),1):
            with self.subTest(mode=mode):
                r,w=self.request(mode,str(n),f"{n:032x}",f"{n+40:032x}")
                result=self.cli()[-1]
                if mode in negative:
                    self.assertEqual(result["status"],"not_delivered")
                    self.assertIs(result["provider_invoked"],False)
                    self.assertFalse((w/"fixture-turn-count").exists())
                    self.assertEqual(checked_completion(self.c,result,fixture=True)[1]["operation"],"fail")
                else:
                    self.assertEqual(result["status"],"terminal_callback_ready")
                    self.assertEqual((w/"fixture-turn-count").read_text(),"1")

    def test_quota_notifications_before_turn(self):
        for n,mode in enumerate(("notify_credits","notify_quota","notify_reached","notify_spend",
                         "notify_unknown","notify_unknown_bucket","notify_missing","notify_revoked","notify_safe"),1):
            with self.subTest(mode=mode):
                r,w=self.request(mode,str(n),f"{n:032x}",f"{n+40:032x}")
                rows=self.cli();report=rows[-1]
                if mode=="notify_safe":
                    self.assertEqual(report["status"],"terminal_callback_ready")
                    self.assertEqual((w/"fixture-turn-count").read_text(),"1")
                else:
                    self.assertEqual(report["status"],"not_delivered")
                    self.assertFalse((w/"fixture-turn-count").exists())
                    self.assertEqual(checked_completion(self.c,report,fixture=True)[1]["operation"],"fail")

    def test_chain_unconfirmed_or_mismatched_observation_never_completes(self):
        for n,mode in enumerate(("empty","false","wrong_state","wrong_seq","missing_status","wrong_job",
                     "wrong_attempt","wrong_receipt","wrong_evidence","history_unverified","pending_receipt","same_seq"),1):
            with self.subTest(mode=mode):
                r,w=self.request(attempt=f"{n:032x}",job=f"{n+40:032x}")
                session=self.chain_session(r,mode=mode)
                report=run_chain(session,r["verified_start"],self.prepare_chain(r),self.dispatch(),fixture=True)
                self.assertEqual(report["status"],"reconcile")
                self.assertNotIn("complete-and-dispatch",[x["action"] for x in session.calls])
                self.assertEqual((w/"fixture-turn-count").read_text(),"1")
                self.cli(ok=False)

    def test_chain_stale_or_changed_current_intent_no_send(self):
        for n,mode in enumerate(("stale_intent","stale_second_read","wrong_intent_receipt","wrong_intent_job",
                    "wrong_intent_attempt","wrong_intent_endpoint","intent_with_observation"),1):
            with self.subTest(mode=mode):
                r,w=self.request(attempt=f"{n:032x}",job=f"{n+40:032x}")
                session=self.chain_session(r,mode=mode)
                report=run_chain(session,r["verified_start"],self.prepare_chain(r),self.dispatch(),fixture=True)
                self.assertEqual(report["status"],"reconcile")
                self.assertFalse((w/"fixture-turn-count").exists())
                self.assertEqual(set(x["action"] for x in session.calls),{"durable-status"})

    def test_chain_completion_conflict_no_second_send(self):
        for mode in ("contradict_top","unexpected_provider_invoked","nested_not_verified","wrong_completion_job","old_completion_seq","old_next_seq"):
            with self.subTest(mode=mode):
                self.setUp();a,wa,b,wb=self.pair();session=self.chain_session(a,b,mode)
                result=run_chain(session,a["verified_start"],self.prepare_chain(a,b),self.dispatch(),max_jobs=3,fixture=True)
                self.assertEqual(result["status"],"reconcile")
                self.assertEqual((wa/"fixture-turn-count").read_text(),"1")
                self.assertFalse((wb/"fixture-turn-count").exists())

    def test_chain_no_send_blocks_dispatch_and_second_turn(self):
        for mode in ("success","unexpected_no_send_dispatch"):
            with self.subTest(mode=mode):
                self.setUp();a,wa,b,wb=self.pair(mode="quota_block");session=self.chain_session(a,b,mode)
                result=run_chain(session,a["verified_start"],self.prepare_chain(a,b),self.dispatch(),max_jobs=3,fixture=True)
                self.assertEqual(result["status"],"provider_blocked" if mode=="success" else "reconcile")
                self.assertFalse((wa/"fixture-turn-count").exists());self.assertFalse((wb/"fixture-turn-count").exists())
                complete=[x for x in session.calls if x["action"]=="complete-and-dispatch"]
                self.assertEqual(len(complete),1)
                self.assertEqual(complete[0]["payload"]["dispatch"]["max_steps"],0)
                self.assertEqual(complete[0]["payload"]["callback"]["operation"],"fail")

    def test_live_snapshot_start_receipt_source_gate_no_provider(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from studio.producer_session import ProducerSession
        from launcher.codex_provider_chain import current_intent
        from launcher.codex_provider import run
        r,w=self.request()
        start=r["verified_start"];d=start["durable_launch"]
        status={"project":d["project"],"seq":8,"pending_receipt":False,"history_unverified":False,
                "run":False,"launch":False,"endpoints":[{k:d[k] for k in ("actor","job","attempt","endpoint","start_receipt","role")}
                  |{"state":"intent","available":False,"observation":None,"callback":None}]}
        row=dict(state="running",thread=d["actor"],role=d["role"],seq=8,issue="1",source="fixture-source")
        rowdesc=copy.deepcopy(start["job"])
        q=SimpleNamespace(active_rows={d["job"]:row},active={},info={"1":{"source":"fixture-source","blocked":None}},
                          job=lambda _:copy.deepcopy(rowdesc))
        session=ProducerSession("unused-fixture-config.json",live=True)
        with patch.object(session,"snapshot",return_value=(q,("fixture-tip",))),patch("studio.durable.status",return_value=status):
            with patch("studio.durable.receipt",return_value=d["start_receipt"]):
                self.assertEqual(current_intent(session,self.c,start),8)
                altered=copy.deepcopy(start);altered["job"]["input_data"]={"problem":"forged","source":"0"*64}
                with self.assertRaisesRegex(ValueError,"PROVIDER_CURRENT_JOB_DESCRIPTION_CHANGED"):current_intent(session,self.c,altered)
                q.info["1"]["source"]="changed"
                with self.assertRaisesRegex(ValueError,"PROVIDER_CURRENT_INPUT_CHANGED"):current_intent(session,self.c,start)
                q.info["1"]["source"]=row["source"]
                row["seq"]=9
                with self.assertRaisesRegex(ValueError,"PROVIDER_CURRENT_START_RECEIPT"):current_intent(session,self.c,start)
                row["seq"]=8
            with patch("studio.durable.receipt",return_value="0"*64):
                with self.assertRaisesRegex(ValueError,"PROVIDER_CURRENT_START_RECEIPT"):current_intent(session,self.c,start)
        with self.assertRaisesRegex(ValueError,"PROVIDER_LIVE_PRODUCER_REQUIRED"):
            run(dict(self.c,mode="app_server"),r,self.prompt,lambda _:None)
        self.assertFalse((w/"fixture-turn-count").exists())

    def test_nonfinite_final_invalid_preserves_terminal(self):
        # Include nested values and overflow syntax, not only parse_constant.
        for n,val in enumerate(("NaN","Infinity","-Infinity","1e309","-1e309"),1):
            with self.subTest(val=val):
                r,w=self.request(attempt=f"{n:032x}",job=f"{n+40:032x}",
                    final_text='{"operation":"finish","payload":{"metric":['+val+']}}')
                rows=self.cli();report=rows[-1]
                self.assertEqual(report["status"],"terminal_callback_invalid")
                self.assertIsNone(report["callback"]);self.assertIs(report["provider_invoked"],True)
                self.assertIs(report["turn_start_sent_or_possible"],True);self.assertIs(report["terminal_observed"],True)
                self.assertEqual(report["observation"]["state"],"terminal")
                folder=Path(report["spool"])
                self.assertEqual(json.loads((folder/"result.json").read_text()),report)
                self.assertEqual((folder/"final-message.raw").read_text(),json.loads((w/"scenario.json").read_text())["final_text"])
                self.assertEqual((w/"fixture-turn-count").read_text(),"1")
                self.assertEqual(self.cli(ok=False)[-1]["error"],"PROVIDER_ATTEMPT_ALREADY_RECORDED_NO_RELAUNCH")

    def test_general_postsend_exception_preserves_truth(self):
        from unittest.mock import patch
        from launcher.codex_provider import run,ProviderRunFailure,atomic
        r,w=self.request()
        def emit(ev):
            if ev.get("kind")=="observation" and ev["observation"]["state"]=="terminal":
                raise RuntimeError("synthetic emitter failure after terminal")
        report=run(self.c,r,self.prompt,emit)
        self.assertEqual(report["status"],"terminal_callback_invalid")
        self.assertIs(report["provider_invoked"],True);self.assertIsNone(report["callback"])
        self.assertEqual(json.loads((Path(report["spool"])/"result.json").read_text()),report)
        self.assertEqual((w/"fixture-turn-count").read_text(),"1")
        r,w=self.request(attempt="3"*32,job="4"*32)
        def fail_result(path,v):
            if Path(path).name=="result.json":raise OSError("synthetic storage failure")
            return atomic(path,v)
        with patch("launcher.codex_provider.atomic",side_effect=fail_result),self.assertRaises(ProviderRunFailure) as e:
            run(self.c,r,self.prompt,lambda _:None)
        self.assertIs(e.exception.evidence["provider_invoked"],True)
        self.assertIs(e.exception.evidence["turn_start_sent_or_possible"],True)
        self.assertIs(e.exception.evidence["terminal_observed"],True)
        self.assertFalse(e.exception.evidence["relaunch"])
        self.assertEqual((w/"fixture-turn-count").read_text(),"1")
        self.cli(ok=False)

    def test_inspection_start_reply_without_ticket_event(self):
        self.c["role"]="inspection";self.put(self.root/"config.json",data(self.c))
        r,w=self.request(role="inspection",final_text='{"operation":"finish","payload":{"findings":[]}}')
        del r["verified_start"]["event"];self.put(self.root/"request.json",data(r))
        report=self.cli()[-1]
        self.assertEqual(report["status"],"terminal_callback_ready");self.assertEqual((w/"fixture-turn-count").read_text(),"1")
        self.assertEqual(checked_completion(self.c,report,fixture=True)[1]["payload"],{"findings":[]})

    def test_chain_postsend_prepare_error_keeps_prior_invocation(self):
        a,wa,b,wb=self.pair();session=self.chain_session(a,b)
        def prepare(start):
            if start["job_id"]==b["verified_start"]["job_id"]:raise RuntimeError("synthetic preparation failure")
            return self.c,a,self.prompt
        report=run_chain(session,a["verified_start"],prepare,self.dispatch(),max_jobs=3,fixture=True)
        self.assertEqual(report["status"],"reconcile");self.assertIs(report["provider_invoked"],True)
        self.assertEqual((wa/"fixture-turn-count").read_text(),"1");self.assertFalse((wb/"fixture-turn-count").exists())

    def test_completion_rejects_false_invocation_even_if_report_matches_spool(self):
        r,w=self.request();report=self.cli()[-1];self.assertIs(report["provider_invoked"],True)
        report["provider_invoked"]=False
        (Path(report["spool"])/"result.json").write_bytes(data(report))
        with self.assertRaisesRegex(ValueError,"PROVIDER_COMPLETION_INVOCATION_CONFLICT"):
            checked_completion(self.c,report,fixture=True)

    def test_tampered_raw_callback_rejected(self):
        r,w=self.request();report=self.cli()[-1]
        f=Path(report["spool"])/"final-message.raw";f.write_text("changed")
        with self.assertRaises(ValueError):checked_completion(self.c,report,fixture=True)

    def test_concurrent_same_attempt_one_send(self):
        from concurrent.futures import ThreadPoolExecutor
        r,w=self.request()
        def call():
            args=[sys.executable,"-B","-m","launcher.codex_provider","run","--config",str(self.root/"config.json"),"--fixture",
                  "--request",str(self.root/"request.json"),"--prompt",str(self.root/"prompt.txt")]
            return subprocess.run(args,cwd=ROOT,capture_output=True,timeout=40)
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:call(),range(2)))
        self.assertEqual(sorted(x.returncode for x in results),[0,2])
        self.assertEqual((w/"fixture-turn-count").read_text(),"1")

    def test_stale_authorization_and_isolation_proof_rejected(self):
        r,w=self.request();r["authorized_at"]="2000-01-01T00:00:00+00:00"
        self.put(self.root/"request.json",data(r))
        self.assertEqual(self.cli(ok=False)[-1]["error"],"PROVIDER_LAUNCH_STALE")
        self.assertFalse((w/"fixture-turn-count").exists())
        (self.root/"isolation.json").write_text("tampered")
        self.assertEqual(self.cli(ok=False)[-1]["error"],"PROVIDER_HOST_ISOLATION_RECEIPT_HASH")

    def test_fixture_cannot_enter_live_producer(self):
        from studio.producer_session import ProducerSession
        r,w=self.request()
        live=ProducerSession("unused-fixture-config.json",live=True)
        with self.assertRaises(ValueError):
            run_chain(live,r["verified_start"],lambda _: (self.c,r,self.prompt),{},fixture=True)
        with self.assertRaises(ValueError):
            run_chain(live,r["verified_start"],lambda _: (self.c,r,self.prompt),{},fixture=False)
        self.assertFalse((w/"fixture-turn-count").exists())

    def test_preflight_no_inference_and_redacted_metadata(self):
        a=self.cli("preflight")[-1]
        self.assertTrue(a["verified"]);self.assertFalse(a["inference_started"])
        self.assertEqual(a["provider_mode"],"fixture")
        self.assertNotIn("fixture@example.invalid",json.dumps(a))

if __name__=="__main__":unittest.main(verbosity=2)

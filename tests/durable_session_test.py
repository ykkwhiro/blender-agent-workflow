"""Real JSONL CLI, neutral Blender/fake GitHub, plus 500-state read benchmark."""
import json,unittest,subprocess,sys,time,hashlib,secrets,os
from dataclasses import replace
from unittest.mock import patch
from pathlib import Path
from durable_cli_test import DurableCLI,DurableSupersede
from durable_concurrency_test import Concurrent
from durable_migration_test import DurableMigration
from studio.producer_session import ProducerSession
from studio.history_cache import Anchor
from studio.project import Project
from studio.api import data,jsonfile
from studio.issue_store import initial
from dispatch_delta import ROOT

class SessionIO:
    def __init__(self,test):
        self.config=str(test.config)
        self.p=subprocess.Popen([sys.executable,"-m","studio.producer_session","--live","--config",str(test.config)],
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=test.env,cwd=ROOT)
    def cmd(self,action,payload=None):
        self.p.stdin.write(data({"action":action,"payload":payload or {}}).decode()+"\n");self.p.stdin.flush()
        line=self.p.stdout.readline()
        if not line:raise RuntimeError(self.p.stderr.read())
        return json.loads(line)
    def close(self):
        if self.p.poll() is None:
            self.p.stdin.close()
            try:self.p.wait(timeout=10)
            except subprocess.TimeoutExpired:self.p.kill();self.p.wait()
        for stream in (self.p.stdout,self.p.stderr):
            if stream and not stream.closed:stream.close()

class SessionRegression(DurableCLI):
    def cmd(self,action,x=None,fail=None,tool="studio.dispatch"):
        if tool!="studio.dispatch":
            from dispatch_delta import DeltaTest
            return DeltaTest.cmd(self,action,x,fail,tool)
        if getattr(self,"session",None) and self.session.config!=str(self.config):
            self.session.close();self.session=None
        if not getattr(self,"session",None):
            self.session=SessionIO(self);self.addCleanup(self.session.close)
        out=self.session.cmd(action,x)
        if fail:self.assertIn(fail,out["error"])
        else:self.assertNotIn("error",out,out)
        return out

    def test_cached_owner_receipt_edit_delete_duplicate(self):
        # A subsequent native Issue owner comment is mutable even though the
        # pinned Git commit/blob is unchanged. Both cold and warm proofs must
        # retain the historical receipt requirement.
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.complete(i,"seed-inspect",{"findings":[dict(title="Surface issue",problem="Surface needs revision",reference="Fixture reference",priority="高")]})
        a=self.claim_role("screen");i,_=self.launch(a,"durable-screen")
        self.complete(i,"seed-screen",{"comparison":a["job"]["comparison"],"verdict":"different","target":None,"reason":"new"})
        a=self.claim_role("research");req=self.admission(a,"durable-research")
        path=self.root/"db";original=path.read_bytes();orig=json.loads(original)
        from studio.issue_store import decode
        issue=next(n for n,r in orig["issues"].items() if any(
            c["body"].startswith(self.project.record_marker) and
            decode(c["body"],self.project).get("role")=="screen" and
            decode(c["body"],self.project).get("event")=="start" for c in r["notes"]))
        note_id=next(c["id"] for c in orig["issues"][issue]["notes"] if
            c["body"].startswith(self.project.record_marker) and
            decode(c["body"],self.project).get("role")=="screen" and
            decode(c["body"],self.project).get("event")=="start")
        for change in ("edit","delete","duplicate","version"):
            db=json.loads(original);row=db["issues"][issue];note=next(c for c in row["notes"] if c["id"]==note_id)
            if change=="edit":note["body"]+=" historical edit"
            elif change=="delete":row["notes"].remove(note);row["comments"]-=1
            elif change=="duplicate":row["notes"].append(dict(note,id=note_id+100000099));row["comments"]+=1
            else:note["updated_at"]="2026-02-01T00:00:00Z"
            try:
                path.write_bytes(data(db));mutated=path.read_bytes()
                self.assertEqual(db["refs"],orig["refs"]);self.assertEqual(db["trees"],orig["trees"])
                if change=="version":
                    self.assertEqual(self.cmd("durable-status")["history_proof"]["mode"],"full")
                else:
                    self.cmd("durable-start",req,fail="DURABLE_HISTORY_RECEIPT")
                    from dispatch_delta import DeltaTest
                    DeltaTest.cmd(self,"durable-start",req,fail="DURABLE_HISTORY_RECEIPT")
                self.assertEqual(path.read_bytes(),mutated)
            finally:path.write_bytes(original)
        self.launch(a,"durable-research")

    def test_post_cas_owner_edit_no_run(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.complete(i,"seed-inspect",{"findings":[dict(title="Surface issue",problem="Surface needs revision",reference="Fixture reference",priority="高")]})
        a=self.claim_role("screen");i,_=self.launch(a,"durable-screen")
        self.complete(i,"seed-screen",{"comparison":a["job"]["comparison"],"verdict":"different","target":None,"reason":"new"})
        a=self.claim_role("research");req=self.admission(a,"durable-research")
        path=self.root/"db";orig=jsonfile(path)
        from studio.issue_store import decode
        issue=next(n for n,r in orig["issues"].items() if any(
            c["body"].startswith(self.project.record_marker) and decode(c["body"],self.project).get("role")=="screen" and
            decode(c["body"],self.project).get("event")=="start" for c in r["notes"]))
        note=next(c for c in orig["issues"][issue]["notes"] if c["body"].startswith(self.project.record_marker) and
            decode(c["body"],self.project).get("role")=="screen" and decode(c["body"],self.project).get("event")=="start")
        (self.root/"edit-owner-during-commit").write_bytes(data({"issue":issue,"id":note["id"]}))
        out=self.cmd("durable-start",req,fail="POST_CAS_UNCERTAIN")
        self.assertTrue(out["unknown"] and out["reconcile"] and not out["run"] and not out["launch"])
        # Actual CAS remains, but no worker is admitted. Restore only the
        # mutable old owner receipt and reconcile the intent; no duplicate start.
        db=jsonfile(path);rev=db["refs"]["refs/"+self.project.state_ref]
        self.assertNotEqual(rev,orig["refs"]["refs/"+self.project.state_ref])
        current=next(c for c in db["issues"][issue]["notes"] if c["id"]==note["id"])
        current["body"]=note["body"];path.write_bytes(data(db))
        s=self.cmd("durable-status");r=next(x for x in s["endpoints"] if x["actor"]=="durable-research")
        self.assertEqual(r["state"],"intent")
        self.cmd("durable-start",req,fail="DURABLE_JOB_NOT_ASSIGNABLE")
        i={k:r[k] for k in ("actor","endpoint","job","attempt","start_receipt")}|{"project":self.project.identity}
        ob=self.obs(i,"not_delivered");self.cmd("durable-observe",ob)
        self.cmd("durable-callback",self.cb(i,ob,{"reason":"host verified never sent"},"fail"))

    def test_known_ref_missing(self):
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.cmd("durable-observe",self.obs(i,"active","known-turn"))
        path=self.root/"db";original=path.read_bytes();db=json.loads(original)
        del db["refs"]["refs/"+self.project.state_ref]
        try:
            path.write_bytes(data(db));corrupt=path.read_bytes()
            for action in ("queue","durable-status","tick"):
                self.cmd(action,fail="DURABLE_HISTORY_ANCHOR_REF_MISSING")
                self.assertEqual(path.read_bytes(),corrupt)
        finally:path.write_bytes(original)

    def test_readonly_seen_tip_rollback_and_fork(self):
        a=self.claim_role("inspection");self.launch(a,"durable-inspection")
        self.session.close();self.session=None
        self.cmd("durable-status")  # no new CAS/anchor ever promoted
        path=self.root/"db";original=path.read_bytes();db=json.loads(original)
        state_ref="refs/"+self.project.state_ref;tip=db["refs"][state_ref]
        root=tip
        while db["commits"][root]["parents"]:root=db["commits"][root]["parents"][0]
        try:
            db["refs"][state_ref]=root;path.write_bytes(data(db));mutated=path.read_bytes()
            for action in ("queue","durable-status","tick"):
                self.cmd(action,fail="DURABLE_SEEN_TIP_ROLLBACK");self.assertEqual(path.read_bytes(),mutated)
        finally:path.write_bytes(original)
        # A new branch at greater seq is not a descendant. All old objects
        # remain; only the external ref points to the deliberately forged fork.
        db=json.loads(original);root_board=json.loads(db["trees"][db["commits"][root]["tree"]]["tree"][0]["content"])
        tip_board=json.loads(db["trees"][db["commits"][tip]["tree"]]["tree"][0]["content"])
        parent=root
        for n in range(root_board["seq"]+1,tip_board["seq"]+2):
            b=dict(root_board,seq=n,transition=secrets.token_hex(16));raw=data(b).decode()
            tree=hashlib.sha1(("fork-tree"+raw).encode()).hexdigest();rev=hashlib.sha1(("fork-commit"+tree+parent).encode()).hexdigest()
            db["trees"][tree]={"tree":[{"content":raw}]};db["commits"][rev]={"tree":tree,"parents":[parent]};parent=rev
        try:
            db["refs"][state_ref]=parent;path.write_bytes(data(db));mutated=path.read_bytes()
            self.cmd("queue",fail="DURABLE_SEEN_TIP_FORK");self.assertEqual(path.read_bytes(),mutated)
        finally:path.write_bytes(original)
        # A legitimate same-ref descendant remains acceptable.
        code="import json,sys;from studio.issue_store import GitHub;from studio.project import load;g=GitHub(True,load(sys.argv[1]));g.authorize();g.commit(sys.argv[2],json.load(sys.stdin))"
        b=dict(tip_board,seq=tip_board["seq"]+1,transition=secrets.token_hex(16))
        subprocess.run([sys.executable,"-c",code,str(self.config),tip],input=data(b),capture_output=True,env=self.env,cwd=ROOT,check=True)
        self.assertEqual(self.cmd("queue")["seq"],b["seq"])

    def test_readonly_seen_ref_missing(self):
        a=self.claim_role("inspection");self.launch(a,"durable-inspection")
        self.session.close();self.session=None
        self.cmd("durable-status")  # full verified read, no CAS promotion
        path=self.root/"db";original=path.read_bytes();db=json.loads(original);del db["refs"]["refs/"+self.project.state_ref]
        try:
            path.write_bytes(data(db));corrupt=path.read_bytes()
            for action in ("queue","durable-status","tick"):
                self.cmd(action,fail="DURABLE_HISTORY_ANCHOR_REF_MISSING")
                self.assertEqual(path.read_bytes(),corrupt)
        finally:path.write_bytes(original)

    def test_cache_integrity_and_ref_change(self):
        with patch.dict(os.environ,self.env):
            session=ProducerSession(str(self.config),True)
            run=lambda action,payload=None:session.execute({"action":action,"payload":payload or {}})
            a=run("tick");n=next(r for r in run("queue")["active_jobs"] if r["job"]==a["job_id"])
            req={"project":self.project.identity,"actor":"durable-inspection","job":n["job"],
                 "claim_seq":n["claim_seq"],"claim_receipt":n["claim_receipt"]}
            st=run("durable-start",req);i={k:st["durable_launch"][k] for k in ("project","actor","job","attempt","endpoint","start_receipt")}
            self.assertEqual(st["history_proof"]["mode"],"full")
            session._cache.anchor=replace(session._cache.anchor,board_sha="b"*64)
            ob=self.obs(i,"unknown");out=run("durable-observe",ob)
            self.assertEqual(out["history_proof"]["mode"],"full")
            v=session._cache.anchor;k=v.key[:3]+("different-proof-adapter",)+v.key[4:]
            session._cache.anchor=Anchor.make(k,v.revision,v.sequence,v.board_sha,v.runtime_sha,v.root,v.chain_sha)
            out=run("durable-observe",self.obs(i,"active","new-turn"))
            self.assertEqual(out["history_proof"]["mode"],"full")
            anchor=session._cache.anchor;path=self.root/"db";original=path.read_bytes();db=json.loads(original)
            tree=db["commits"][anchor.revision]["tree"];body=db["trees"][tree]["tree"][0]
            b=json.loads(body["content"]);b["outbox_prefer_claim"]=not bool(b.get("outbox_prefer_claim"));body["content"]=data(b).decode()
            try:
                path.write_bytes(data(db))
                with self.assertRaisesRegex(ValueError,"DURABLE_SEEN_TIP_CONTENT|DURABLE_HISTORY_ANCHOR_CONTENT"):
                    run("durable-status")
            finally:path.write_bytes(original)
            # Different state ref/project identity can never reuse the old
            # anchor, even inside the same process.
            cfg=jsonfile(self.config);ep=cfg.pop("durable_endpoints_v1");cfg["state_ref"]="heads/state/fixture-new"
            new=Project(cfg);cfg["durable_endpoints_v1"]={a:dict(e,project=new.identity) for a,e in ep.items()}
            self.config.write_bytes(data(cfg))
            a=run("tick");n=next(r for r in run("queue")["active_jobs"] if r["job"]==a["job_id"])
            st=run("durable-start",{"project":new.identity,"actor":"durable-inspection","job":n["job"],
                   "claim_seq":n["claim_seq"],"claim_receipt":n["claim_receipt"]})
            self.assertEqual(st["history_proof"]["mode"],"full")

    test_two_active=Concurrent.test_overlapping_endpoints

    def test_500_history_benchmark(self):
        # Synthetic native history of immutable first-parent objects in the
        # offline remote, not 500 fabricated production jobs. Actual CLI
        # performs all 2 GETs per history board through the existing API.
        path=self.root/"db";db=jsonfile(path);board=initial(self.project);parent=None
        for n in range(501):
            b=dict(board,seq=n)
            if n:b["transition"]=format(n,"032x")
            raw=data(b).decode();tree=hashlib.sha1(("tree"+str(n)+raw).encode()).hexdigest()
            rev=hashlib.sha1(("commit"+str(n)+str(parent)+tree).encode()).hexdigest()
            db["trees"][tree]={"tree":[{"content":raw}]}
            db["commits"][rev]={"tree":tree,"parents":[parent] if parent else []}
            parent=rev
        db["refs"]["refs/"+self.project.state_ref]=parent;path.write_bytes(data(db))
        a=self.claim_role("inspection");req=self.admission(a,"durable-inspection")
        before=time.monotonic();out=self.cmd("durable-start",req);full=time.monotonic()-before
        stats=out["history_proof"];self.assertEqual(stats["mode"],"full");self.assertGreaterEqual(stats["visited"],501)
        intent=out["durable_launch"];i={k:intent[k] for k in ("project","actor","job","attempt","endpoint","start_receipt")}
        before=time.monotonic();o=self.cmd("durable-observe",self.obs(i,"active","bench-turn"));fast=time.monotonic()-before
        cached=o["history_proof"];self.assertEqual(cached["mode"],"anchored");self.assertLessEqual(cached["visited"],3)
        before=time.monotonic();o=self.cmd("durable-observe",self.obs(i,"terminal","bench-turn","completed"));terminal=time.monotonic()-before
        self.assertEqual(o["history_proof"]["mode"],"anchored");self.assertLessEqual(o["history_proof"]["visited"],3)
        print("BENCH",json.dumps(dict(seq=501,full_seconds=full,full_history_reads=stats["history_reads"],full_total_history_reads=stats.get("total_history_reads"),
             anchored_seconds=fast,anchored_history_reads=cached["history_reads"],anchored_total_history_reads=cached.get("total_history_reads"),terminal_seconds=terminal,
             terminal_history_reads=o["history_proof"]["history_reads"],terminal_total_history_reads=o["history_proof"].get("total_history_reads"))),flush=True)

    def test_restart_and_fork(self):
        a=self.claim_role("inspection");req=self.admission(a,"durable-inspection")
        start=self.cmd("durable-start",req);self.assertEqual(start["history_proof"]["mode"],"full")
        i={k:start["durable_launch"][k] for k in ("project","actor","job","attempt","endpoint","start_receipt")}
        self.cmd("durable-observe",self.obs(i,"active","turn-current"))
        # No anchor survives process termination.
        self.session.close();self.session=None
        o=self.cmd("durable-observe",self.obs(i,"terminal","turn-current","completed"))
        self.assertEqual(o["history_proof"]["mode"],"full")
        o=self.cmd("durable-callback",self.cb(i,self.obs(i,"terminal","turn-current","completed"),{"findings":[]}))
        self.assertEqual(o["history_proof"]["mode"],"anchored")
        path=self.root/"db";original=path.read_bytes();db=json.loads(original)
        rev=db["refs"]["refs/"+self.project.state_ref]
        root=rev
        while db["commits"][root]["parents"]:root=db["commits"][root]["parents"][0]
        db["refs"]["refs/"+self.project.state_ref]=root
        try:
            path.write_bytes(data(db));self.cmd("durable-status",fail="DURABLE_SEEN_TIP_ROLLBACK")
        finally:path.write_bytes(original)
        self.assertEqual(self.cmd("durable-status")["history_proof"]["mode"],"anchored")

class SessionMigration(DurableMigration):
    cmd=SessionRegression.cmd

class SessionSupersede(DurableSupersede):
    def cmd(self,op,x=None,**kw):
        if op=="finish" and self.bound and x and x.get("job")==self.bound["job"]:
            ob=self.obs(self.bound,"terminal","supersession-current","completed")
            SessionRegression.cmd(self,"durable-observe",ob)
            return SessionRegression.cmd(self,"durable-callback",self.cb(self.bound,ob,{k:v for k,v in x.items() if k not in ("job","thread")}),**kw)
        return SessionRegression.cmd(self,op,x,**kw)

if __name__=="__main__":
    unittest.main(defaultTest=["SessionRegression.test_restart_and_fork","SessionRegression.test_deleted_evidence_cannot_finish",
        "SessionRegression.test_deleted_runtime_cannot_start","SessionRegression.test_durable_pipeline",
        "SessionRegression.test_lost_start_receipt_is_not_launch","SessionRegression.test_cache_integrity_and_ref_change","SessionRegression.test_cached_owner_receipt_edit_delete_duplicate","SessionRegression.test_known_ref_missing","SessionRegression.test_readonly_seen_ref_missing","SessionRegression.test_readonly_seen_tip_rollback_and_fork","SessionRegression.test_post_cas_owner_edit_no_run","SessionRegression.test_two_active","SessionSupersede.test_durable_supersede"],verbosity=2)

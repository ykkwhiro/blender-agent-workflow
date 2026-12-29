"""End-to-end neutral legacy history fixture. Never touches real GitHub."""
import json, subprocess, sys, unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from copy import deepcopy
from workflow_test import Workflow, data, jsonfile

class Repair(Workflow):
    def db(self):return jsonfile(self.root/"db")
    def tip(self):
        d=self.db();ref=d["refs"]["refs/"+self.project.state_ref]
        b=json.loads(d["trees"][d["commits"][ref]["tree"]]["tree"][0]["content"])
        return ref,b
    def old_commit(self,b):
        # Model the old producer as append-only fixture commits using real
        # commit CAS, rather than deleting a modern intake from history.
        ref,_=self.tip()
        code="import json,sys;from studio.issue_store import GitHub;from studio.project import load;g=GitHub(True,load(sys.argv[1]));g.authorize();g.commit(sys.argv[2],json.load(sys.stdin))"
        p=subprocess.run([sys.executable,"-c",code,str(self.config),ref],input=data(b),capture_output=True,env=self.env,cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(p.returncode,0,p.stderr)
    def legacy(self,*,historical_head=False,wrong_actor=False,skip_posting=False):
        # Preserve the real canonical seq0 initialization in the chain.
        code="import sys;from studio.issue_store import GitHub,initial;from studio.project import load;p=load(sys.argv[1]);g=GitHub(True,p);g.authorize();g.commit(None,initial(p))"
        p=subprocess.run([sys.executable,"-c",code,str(self.config)],capture_output=True,env=self.env,cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(p.returncode,0,p.stderr)
        a=self.claim_role("inspection"); who=self.start_job(a,"legacy-inspector")
        self.cmd("finish",who|dict(findings=[dict(title="Fixture legacy defect",problem="Fixture VIEW_A",reference="Reference",priority="高")]))
        if skip_posting:
            _,b=self.tip();f=b["inspection_events"][a["job"]["event"]]["findings"][0]
            code="import json,sys;from studio.issue_store import GitHub;from studio.project import load;g=GitHub(True,load(sys.argv[1]));g.authorize();f=json.load(sys.stdin);g.create_issue(f['title'],f['body'])"
            proc=subprocess.run([sys.executable,"-c",code,str(self.config)],input=data(f),capture_output=True,env=self.env,cwd=Path(__file__).resolve().parents[1])
            self.assertEqual(proc.returncode,0,proc.stderr)
        else:self.cmd("tick")  # posting intent and Issue
        _,b=self.tip();e=b["inspection_events"][a["job"]["event"]]
        f=e["findings"][0];self.assertEqual(f["state"],"waiting" if skip_posting else "posting")
        f.update(state="created",issue="1")
        if wrong_actor:e["thread"]="wrong-actor"
        if historical_head:b["heads"]["1"]="1"*64
        b["seq"]+=1;e["seq"]=b["seq"];self.old_commit(b)
        e["state"]="complete";e["findings"]=[{k:f[k] for k in ("id","issue","state")}]
        if wrong_actor:e["thread"]="legacy-inspector"
        b["heads"].pop("1",None);b["seq"]+=1;e["seq"]=b["seq"];self.old_commit(b)
        return a
    def request(self,apply=True):
        ref,b=self.tip()
        return dict(issue="1",expected_ref=ref,seq=b["seq"],sender_stopped=True,apply=apply)
    def test_repair_and_idempotent(self):
        self.legacy();ref,b=self.tip();x=self.request(False)
        q=self.cmd("queue");self.assertEqual(q["outbox"]["completed_unregistered"],1);self.assertEqual(q["status"],"needs_repair");self.assertIsNone(q["next"]);self.assertEqual(self.cmd("tick")["status"],"needs_repair");self.assertEqual(self.tip(),(ref,b))
        p=self.cmd("repair-created",x);self.assertTrue(p["verified"]);self.assertEqual(self.tip(),(ref,b))
        self.assertEqual(self.db()["issues"]["1"]["comments"],0)
        s=self.cmd("repair-created",x|{"apply":True});self.assertEqual(s["registered_issue"],"1")
        ref2,after=self.tip();self.assertEqual(after["inspection_events"],b["inspection_events"])
        self.assertEqual(after["basis"],b["basis"]);self.assertEqual(after["seq"],b["seq"]+1)
        self.assertEqual(len(self.db()["issues"]),1);self.assertEqual(self.db()["issues"]["1"]["comments"],1)
        self.cmd("repair-created",x|{"apply":True},fail="REPAIR_STALE")
        self.assertEqual(self.cmd("repair-created",self.request())["already_registered"],"1")
        self.assertEqual(self.tip(),(ref2,after))
        q=self.cmd("queue");self.assertEqual(q["records"]["1"]["state"],"discovered");self.assertEqual(q["outbox"]["completed_unregistered"],0);self.assertNotEqual(q["status"],"needs_repair")
        a=self.claim_role("screen");self.cmd("release",dict(job=a["job_id"],seq=a["seq"],reason="fixture hold"));q=self.cmd("queue");self.assertEqual(q["records"]["1"]["state"],"held");self.assertEqual(q["outbox"]["completed_unregistered"],0);self.assertNotEqual(q["status"],"needs_repair")
    def test_terminal_heads_not_blocked(self):
        from studio.inspection_flow import publication_state
        from types import SimpleNamespace
        for state in ("held","reviewed","duplicate"):
            q=SimpleNamespace(inspections={"e":{"state":"complete","findings":[{"id":"f","issue":"1","state":"created"}]}},
                              board={"heads":{"1":"head"}},rows={"1":{"state":state}})
            hidden,out=publication_state(q)
            self.assertEqual(hidden,set());self.assertEqual(out["completed_unregistered"],0);self.assertFalse(out["hard_block"])
    def test_pending_comment(self):
        self.legacy();(self.root/"fail-before-comment").touch()
        self.cmd("repair-created",self.request(),fail="WRITE_CONFLICT_OR_UNKNOWN")
        q=self.cmd("queue");self.assertEqual(q["status"],"needs_repair")
        self.cmd("repair",dict(seq=q["seq"],sender_stopped=True))
        self.assertEqual(self.cmd("repair-created",self.request())["already_registered"],"1")
        self.assertEqual(len(self.db()["issues"]),1);self.assertEqual(self.db()["issues"]["1"]["comments"],1)
    def test_concurrent(self):
        self.legacy();x=self.request()
        def run(_):
            return subprocess.run([sys.executable,"-m","studio.dispatch","repair-created","--config",str(self.config),"--live"],
                                  input=data(x),capture_output=True,env=self.env,cwd=Path(__file__).resolve().parents[1])
        with ThreadPoolExecutor(max_workers=2) as ex:a,b=list(ex.map(run,range(2)))
        self.assertEqual(sorted([a.returncode,b.returncode]),[0,2],(a.stdout,b.stdout))
        self.assertEqual(len(self.db()["issues"]),1);self.assertEqual(self.db()["issues"]["1"]["comments"],1)
    def test_reject_malformed_history(self):
        self.legacy();original=self.db();ref,b=self.tip();prev=original["commits"][ref]["parents"][0]
        key=original["commits"][prev]["tree"]
        cases=[("REPAIR_HISTORY_SCHEMA",lambda z:z.update(heads=[])),
               ("REPAIR_HISTORY_SCHEMA",lambda z:z.update(inspection_events=[])),
               ("REPAIR_HISTORY_PENDING",lambda z:z.update(pending={"issue":"99","body":"unknown"})),
               ("REPAIR_HISTORY_ACTIVE",lambda z:z.update(active={"orphan-job":{"issue":"1","job":"orphan-job"}}))]
        for error,mutate in cases:
            d=deepcopy(original);z=json.loads(d["trees"][key]["tree"][0]["content"]);mutate(z)
            d["trees"][key]["tree"][0]["content"]=data(z).decode();(self.root/"db").write_bytes(data(d))
            self.cmd("repair-created",self.request(),fail=error)
        (self.root/"db").write_bytes(data(original))
    def test_reject_gap_and_truncated_root(self):
        self.legacy(); original=self.db(); ref,b=self.tip()
        b["seq"]+=2; self.old_commit(b)
        self.cmd("repair-created",self.request(),fail="REPAIR_HISTORY_CHAIN")
        (self.root/"db").write_bytes(data(original))
        d=deepcopy(original); chain=[]; cur=ref
        while cur:
            chain.append(cur); parents=d["commits"][cur]["parents"];cur=parents[0] if parents else None
        d["commits"][chain[-2]]["parents"]=[] # truncated at seq1, not legitimate
        (self.root/"db").write_bytes(data(d));self.cmd("repair-created",self.request(),fail="REPAIR_HISTORY_ROOT")
        d=deepcopy(original);d["commits"][chain[-2]]["parents"]=[None]
        (self.root/"db").write_bytes(data(d));self.cmd("repair-created",self.request(),fail="REPAIR_HISTORY_PARENT")
        (self.root/"db").write_bytes(data(original))
    def test_reject_hidden_post_and_pending_mismatch(self):
        from studio.project import Project
        c=jsonfile(self.config);c["workflow_v1"]["perspectives"].append("other")
        self.config.write_bytes(data(c));self.project=Project(c)
        self.legacy();original=self.db();_,b=self.tip()
        e=next(e for e in b["inspection_events"].values() if e["state"]=="waiting")
        e["state"]="held";e["findings"]=[{"id":"f"*64,"issue":"2","state":"posting"}]
        b["seq"]+=1;self.old_commit(b)
        self.cmd("repair-created",self.request(),fail="REPAIR_DRAIN_FINDINGS")
        (self.root/"db").write_bytes(data(original))
        _,b=self.tip();b["pending"]={"issue":"2","body":"unmatched record"};b["seq"]+=1;self.old_commit(b)
        self.cmd("repair-created",self.request(),fail="REPAIR_PENDING_MISMATCH")
        (self.root/"db").write_bytes(data(original))
    def test_reject_whole_review_wait(self):
        from studio.project import Project
        from studio.dispatch import discovery
        from studio.issue_store import encode
        from studio.api import sha
        c=jsonfile(self.config);c["model"].pop("resources");c["model"]["strategy"]="whole_blend";c["capacity"]["worker"]=1;c["total_limit"]=sum(c["capacity"].values());c["worker_ids"]=["worker1"];c["scopes"]={"whole":["whole"]};c["v2_compatible"]=False
        self.config.write_bytes(data(c));self.project=Project(c)
        self.legacy();db=self.db();_,b=self.tip()
        i=deepcopy(db["issues"]["1"]);i["number"]=2;i["title"]="[高] Independent fixture";i["body"]="状態：問題発見\n## 問題点\nAnother symptom\n## リファレンス\nReference\n## 方針\n"
        d=discovery(i,self.project);b["seq"]+=1
        row=dict(issue="2",job="old-worker",role="worker",state="review_wait",thread="old-worker",priority=d["priority"],source=d["source"],basis=b["basis"],base=b["basis"]["commit"],event="finish",seq=b["seq"],at="2026-01-01T00:00:00+00:00",released=True)
        body=encode(row,self.project);i["notes"]=[dict(id=2000001,user={"login":self.project.owner},issue_url="issues/2",body=body)];i["comments"]=1;db["issues"]["2"]=i
        (self.root/"db").write_bytes(data(db));b["heads"]["2"]=sha(body.encode());b["pending"]=dict(issue="2",body=body);self.old_commit(b)
        self.cmd("repair-created",self.request(),fail="REPAIR_DRAIN_REQUIRED")
    def test_long_chain(self):
        import hashlib
        self.legacy();d=self.db();ref,b=self.tip();state_ref="refs/"+self.project.state_ref
        # Append (not rewrite) the fake remote's neutral historical objects
        # with continuous sequence numbers, exactly as a serialized writer.
        while b["seq"]<189:
            b["seq"]+=1
            tree=hashlib.sha1(data(["tree",b["seq"]])).hexdigest()
            commit=hashlib.sha1(data(["commit",b["seq"],ref])).hexdigest()
            d["trees"][tree]={"tree":[{"path":"queue.json","content":data(b).decode()}]}
            d["commits"][commit]={"tree":tree,"parents":[ref]}
            ref=commit
        d["refs"][state_ref]=ref;(self.root/"db").write_bytes(data(d))
        before=self.tip()
        r=self.cmd("repair-created",self.request(False));self.assertEqual(r["history_count"],190);self.assertEqual(self.tip(),before)
        r=self.cmd("repair-created",self.request());self.assertEqual(r["seq"],190);self.assertEqual(len(self.db()["issues"]),1);self.assertEqual(self.db()["issues"]["1"]["comments"],1)
    def test_reject_history_head(self):
        self.legacy(historical_head=True);self.cmd("repair-created",self.request(),fail="REPAIR_HISTORICAL_HEAD")
    def test_reject_missing_posting(self):
        self.legacy(skip_posting=True);self.cmd("repair-created",self.request(),fail="REPAIR_HISTORY_PRODUCER")
    def test_reject_actor(self):
        self.legacy(wrong_actor=True);self.cmd("repair-created",self.request(),fail="REPAIR_HISTORY_ACTOR")
    def test_reject_content_marker_owner_comment(self):
        self.legacy();original=self.db()
        cases=[("REPAIR_FINDING_CONTENT",lambda i:i.update(title="Edited title")),
               ("REPAIR_ISSUE_OWNER",lambda i:i.update(user={"login":"foreign"})),
               ("REPAIR_RECORD_EXISTS",lambda i:i.update(comments=1,notes=[dict(id=111,user={"login":self.project.owner},body="Human note",issue_url="issues/1")]))]
        for error,mutate in cases:
            d=deepcopy(original);mutate(d["issues"]["1"]);(self.root/"db").write_bytes(data(d))
            self.cmd("repair-created",self.request(),fail=error)
        d=deepcopy(original);d["issues"]["2"]=deepcopy(d["issues"]["1"]);d["issues"]["2"]["number"]=2
        (self.root/"db").write_bytes(data(d));self.cmd("repair-created",self.request(),fail="REPAIR_MARKER_UNIQUE")
        (self.root/"db").write_bytes(data(original));self.assertEqual(len(self.db()["issues"]),1)
if __name__=="__main__":
    unittest.main(defaultTest=["Repair.test_repair_and_idempotent","Repair.test_terminal_heads_not_blocked","Repair.test_pending_comment","Repair.test_concurrent","Repair.test_reject_malformed_history","Repair.test_reject_gap_and_truncated_root","Repair.test_reject_hidden_post_and_pending_mismatch","Repair.test_long_chain","Repair.test_reject_whole_review_wait","Repair.test_reject_history_head","Repair.test_reject_missing_posting","Repair.test_reject_actor","Repair.test_reject_content_marker_owner_comment"],verbosity=2)

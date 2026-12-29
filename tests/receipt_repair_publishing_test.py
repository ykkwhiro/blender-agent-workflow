"""Coexistence of stopped publishing and legacy compact receipt recovery.
Uses authenticated fake remote and genuine old producer transitions, no live I/O.
"""
import json, subprocess, sys, unittest
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from receipt_repair_test import Repair, data, jsonfile

class PublishingRepair(Repair):
    def producer(self, action, event):
        # The legacy launcher lacked the new completed-receipt tick fence.
        # Rehearse its authenticated internal publication CAS in the fake
        # remote only; current production tick is not bypassed by the repair.
        code="""import sys
from studio.issue_store import GitHub
from studio.project import load
from studio.dispatch import Queue
from studio.inspection_flow import claim,publish_next
from studio.api import data
q=Queue(GitHub(True,load(sys.argv[1])))
r=q.inspections[sys.argv[3]]
print(data((claim if sys.argv[2]=='claim' else publish_next)(q,r)).decode())
"""
        p=subprocess.run([sys.executable,"-c",code,str(self.config),action,event],env=self.env,
                         cwd=Path(__file__).resolve().parents[1],capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);return json.loads(p.stdout)
    def coexist(self):
        from studio.project import Project
        c=jsonfile(self.config);c["workflow_v1"]["perspectives"].append("another")
        self.config.write_bytes(data(c));self.project=Project(c)
        self.legacy()
        _,b=self.tip();event=next(k for k,e in b["inspection_events"].items() if e["state"]=="waiting")
        a=self.producer("claim",event);who=self.start_job(a,"stopped-publisher")
        self.cmd("finish",who|dict(findings=[dict(title=f"Other distinct defect {j}",problem=f"Other VIEW_A {j}",reference="Reference",priority="高") for j in range(2)]))
        self.producer("publish",event);r=self.producer("publish",event)
        self.assertEqual(r["registered_issue"],"2")
        _,b=self.tip();e=b["inspection_events"][event]
        self.assertEqual([f["state"] for f in e["findings"]],["created","waiting"])
        self.assertEqual(len(self.db()["issues"]),2)
        q=self.cmd("queue");self.assertEqual(q["status"],"needs_repair")
        self.assertEqual(q["outbox"]["completed_unregistered"],1)
        self.assertEqual(self.cmd("tick")["status"],"needs_repair")
        return event
    def unchanged_failure(self,error):
        before=self.db()
        self.cmd("repair-created",self.request(),fail=error)
        self.assertEqual(self.db(),before,"rejected repair mutated remote")
    def test_mixed_resume(self):
        event=self.coexist();before=self.db();ref,b=self.tip()
        p=self.cmd("repair-created",self.request(False));self.assertTrue(p["verified"])
        self.assertEqual(self.db(),before)
        r=self.cmd("repair-created",self.request());self.assertEqual(r["registered_issue"],"1")
        after=self.db();_,a=self.tip()
        self.assertEqual(a["inspection_events"],b["inspection_events"])
        self.assertEqual(a["basis"],b["basis"]);self.assertEqual(a["seq"],b["seq"]+1)
        self.assertEqual(after["issues"]["2"],before["issues"]["2"])
        self.assertEqual(len(after["issues"]),2);self.assertEqual(after["issues"]["1"]["comments"],1)
        self.assertEqual(self.cmd("repair-created",self.request())["already_registered"],"1")
        q=self.cmd("queue");self.assertEqual(q["outbox"]["completed_unregistered"],0)
        self.assertEqual(q["outbox"]["waiting"],1);self.assertEqual(q["outbox"]["created"],1)
        # Normal launcher progresses only after the last completed missing
        # receipt has been repaired, using ordinary publication protocol.
        for _ in range(5):
            self.cmd("tick")
            if "3" in self.tip()[1]["heads"]:break
        self.assertEqual(len(self.db()["issues"]),3);self.assertIn("3",self.tip()[1]["heads"])
        self.assertEqual(self.db()["issues"]["3"]["comments"],1)
    def test_mixed_refusals(self):
        event=self.coexist();original=self.db();_,b=self.tip();e=b["inspection_events"][event]
        waiting=e["findings"][1]
        other=deepcopy(original["issues"]["2"]);other.update(number=3,title=waiting["title"],body=waiting["body"],comments=0,notes=[])
        d=deepcopy(original);d["issues"]["3"]=other;(self.root/"db").write_bytes(data(d))
        self.unchanged_failure("REPAIR_WAITING_MARKER_EXISTS")
        d=deepcopy(original);d["issues"]["2"]["user"]={"login":"foreign"};(self.root/"db").write_bytes(data(d))
        self.unchanged_failure("REPAIR_DRAIN_RECEIPT")
        d=deepcopy(original);d["issues"]["2"]["title"]="Edited publishing title";(self.root/"db").write_bytes(data(d))
        self.unchanged_failure("REPAIR_FINDING_CONTENT")
        # An otherwise exact owner head with no matching original intake is
        # never silently treated as a confirmed publication.
        from studio.issue_store import decode, encode
        from studio.api import sha
        d=deepcopy(original);_,b=self.tip()
        i=d["issues"]["2"];row=decode(i["notes"][0]["body"],self.project);row["finding_id"]="f"*64
        body=encode(row,self.project);i["notes"][0]["body"]=body
        (self.root/"db").write_bytes(data(d));b["heads"]["2"]=sha(body.encode());b["pending"]=dict(issue="2",body=body);b["seq"]+=1;self.old_commit(b)
        self.unchanged_failure("REPAIR_PUBLISHING_INTAKE")
        (self.root/"db").write_bytes(data(original))
        d=deepcopy(original);other=deepcopy(d["issues"]["2"]);other.update(number=3,comments=0,notes=[]);d["issues"]["3"]=other;(self.root/"db").write_bytes(data(d))
        self.unchanged_failure("REPAIR_DRAIN_RECEIPT")
        d=deepcopy(original);d["issues"]["2"].update(comments=0,notes=[]);(self.root/"db").write_bytes(data(d))
        self.unchanged_failure("REPAIR_DRAIN_REQUIRED")
        # Missing created head, not simply lost comment.
        _,b=self.tip();b["heads"].pop("2");b["pending"]=None;b["seq"]+=1;self.old_commit(b)
        self.unchanged_failure("REPAIR_PUBLISHING_CREATED_HEAD")
        (self.root/"db").write_bytes(data(original))
        _,b=self.tip();b["inspection_events"][event]["findings"].append(deepcopy(b["inspection_events"][event]["findings"][0]));b["seq"]+=1;self.old_commit(b)
        self.unchanged_failure("REPAIR_DRAIN_FINDINGS")
        (self.root/"db").write_bytes(data(original))
        self.producer("publish",event) # posting receipt still unconfirmed
        self.unchanged_failure("REPAIR_DRAIN_REQUIRED")
    def test_mixed_lost_comment_and_cas(self):
        self.coexist();before=self.db();_,board=self.tip()
        (self.root/"fail-before-comment").touch()
        self.cmd("repair-created",self.request(),fail="WRITE_CONFLICT_OR_UNKNOWN")
        self.assertEqual(self.tip()[1]["inspection_events"],board["inspection_events"])
        self.assertEqual(self.db()["issues"]["2"],before["issues"]["2"])
        q=self.cmd("queue");self.assertEqual(q["status"],"needs_repair")
        self.cmd("repair",dict(seq=q["seq"],sender_stopped=True))
        self.assertEqual(self.cmd("repair-created",self.request())["already_registered"],"1")
        self.assertEqual(self.db()["issues"]["1"]["comments"],1)
        # Replay old ref concurrently must not write anything.
        x=self.request()
        def run(_):
            return subprocess.run([sys.executable,"-m","studio.dispatch","repair-created","--config",str(self.config),"--live"],
                                  input=data(x),capture_output=True,env=self.env,cwd=Path(__file__).resolve().parents[1])
        with ThreadPoolExecutor(max_workers=2) as ex: rs=list(ex.map(run,range(2)))
        self.assertTrue(all(z.returncode==0 and json.loads(z.stdout)["already_registered"]=="1" for z in rs))
        self.assertEqual(self.db()["issues"]["1"]["comments"],1)
    def test_mixed_concurrent_cas(self):
        self.coexist();x=self.request();_,b=self.tip()
        def run(_):
            return subprocess.run([sys.executable,"-m","studio.dispatch","repair-created","--config",str(self.config),"--live"],
                                  input=data(x),capture_output=True,env=self.env,cwd=Path(__file__).resolve().parents[1])
        with ThreadPoolExecutor(max_workers=2) as ex: rs=list(ex.map(run,range(2)))
        self.assertEqual(sorted(z.returncode for z in rs),[0,2],[(z.stdout,z.stderr) for z in rs])
        self.assertEqual(len(self.db()["issues"]),2);self.assertEqual(self.db()["issues"]["1"]["comments"],1)
        self.assertEqual(self.tip()[1]["inspection_events"],b["inspection_events"])
if __name__=="__main__":
    unittest.main(defaultTest=["PublishingRepair.test_mixed_resume","PublishingRepair.test_mixed_refusals","PublishingRepair.test_mixed_lost_comment_and_cas","PublishingRepair.test_mixed_concurrent_cas"],verbosity=2)

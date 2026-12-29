"""Actual same-ref additive CLI, durable history proof and tamper fences."""
import unittest,json,subprocess,sys,secrets
from copy import deepcopy
from datetime import datetime,UTC,timedelta
from additive_migration_test import Additive,ROOT
from durable_cli_test import DurableCLI
from studio.api import data,jsonfile
from studio.project import Project
from studio.durable import fingerprint,bound_receipt

class DurableMigration(Additive):
    def setUp(self):
        super().setUp()
        cfg=jsonfile(self.config);identity=self.project.identity
        cfg["durable_endpoints_v1"]={
            "durable-inspection":dict(role="inspection",thread="fixture-inspect",project=identity,enabled=True),
            "durable-screen":dict(role="screen",thread="fixture-screen",project=identity,enabled=True)}
        self.config.write_bytes(data(cfg));self.project=Project(cfg)
        self.ts=datetime.now(UTC)-timedelta(seconds=60)
    admission=DurableCLI.admission
    launch=DurableCLI.launch
    obs=DurableCLI.obs
    cb=DurableCLI.cb
    ticktime=DurableCLI.ticktime
    complete=DurableCLI.complete
    def target(self,source,whole=False):
        clean=deepcopy(source.cfg);ep=clean.pop("durable_endpoints_v1")
        path,p=super().target(Project(clean),whole)
        c=jsonfile(path);c["durable_endpoints_v1"]={a:dict(e,project=p.identity) for a,e in ep.items()}
        path.write_bytes(data(c));return path,Project(c)
    def test_durable_additive(self):
        old=self.config;target,new=self.target(self.project)
        a=self.claim_role("inspection");i,_=self.launch(a,"durable-inspection")
        self.cmd("durable-observe",self.obs(i,"unknown"))
        self.migration(old,target,fail="DURABLE_MIGRATION_NOT_DRAINED")
        self.cmd("durable-observe",self.obs(i,"active","old-inspect"))
        self.migration(old,target,fail="DURABLE_MIGRATION_NOT_DRAINED")
        self.complete(i,"old-inspect",{"findings":[dict(title="Fixture issue",problem="Fixture problem",reference="Fixture reference",priority="高")]})
        self.publish_one()
        a=self.claim_role("screen");i,_=self.launch(a,"durable-screen")
        self.complete(i,"old-screen",{"comparison":a["job"]["comparison"],"verdict":"different","target":None,"reason":"new"})
        before=self.snapshot()[1];history=before["durable_runtime_v1"]
        plan=self.migration(old,target);self.assertFalse(plan["published"])
        self.assertIn("durable_history_sha256",plan)
        path=self.root/"db";original=path.read_bytes()
        for field in ("turn","receipt","start_receipt","callback_receipt","callback_event","all_runtime_deleted","all_runtime_emptied","ancient_observation"):
            db=json.loads(original);rev=db["refs"]["refs/"+self.project.state_ref]
            tree=db["commits"][rev]["tree"];content=db["trees"][tree]["tree"][0]
            board=json.loads(content["content"]);r=board["durable_runtime_v1"]["durable-screen"]
            if field=="start_receipt":r[field]="a"*64
            elif field=="callback_receipt":r["callback"]["receipt"]="b"*64
            elif field=="callback_event":r["callback"]["event"]="forged"
            elif field=="all_runtime_deleted":del board["durable_runtime_v1"]
            elif field=="all_runtime_emptied":board["durable_runtime_v1"]={}
            elif field=="ancient_observation":r["observation"]["observed_at"]=(datetime.now(UTC)-timedelta(seconds=120)).isoformat()
            elif field in ("turn","receipt"):
                obs=r["observation"];r["provider_receipts"].pop(obs["receipt"])
                if field=="turn":obs["turn"]="spoofed-turn"
                else:obs["evidence"]="c"*64
                fp=fingerprint(r,obs);obs["receipt"]=bound_receipt(fp["semantic"],fp["evidence"])
                r["provider_receipts"][obs["receipt"]]=fp
            content["content"]=data(board).decode()
            try:
                path.write_bytes(data(db));self.migration(old,target,fail="DURABLE_")
            finally:path.write_bytes(original)
        # Real fake-remote first-parent CAS deleting all runtime, without
        # mutating any existing object. Pinned history must still reject.
        code="import json,sys;from studio.issue_store import GitHub;from studio.project import load;g=GitHub(True,load(sys.argv[1]));g.authorize();g.commit(sys.argv[2],json.load(sys.stdin))"
        for mutation in ("deleted","empty","event"):
            rev,b,_=self.snapshot()
            if mutation=="deleted":del b["durable_runtime_v1"]
            elif mutation=="empty":b["durable_runtime_v1"]={}
            else:b["durable_runtime_v1"]["durable-screen"]["callback"]["event"]="forged"
            b.update(seq=b["seq"]+1,transition=secrets.token_hex(16))
            try:
                subprocess.run([sys.executable,"-c",code,str(old),rev],input=data(b),capture_output=True,env=self.env,cwd=ROOT,check=True)
                after_corruption=path.read_bytes();old_db=json.loads(original);new_db=json.loads(after_corruption)
                for key in ("commits","trees"):
                    self.assertTrue(all(new_db[key].get(k)==v for k,v in old_db[key].items()))
                if mutation=="event":
                    self.cmd("durable-status",fail="DURABLE_CALLBACK_EVENT")
                error="DURABLE_HISTORY_CALLBACK" if mutation=="event" else "DURABLE_HISTORY_DELETED"
                self.migration(old,target,fail=error)
                self.assertEqual(path.read_bytes(),after_corruption)
                self.migration(old,target,"--publish","--expected-plan",plan["plan_sha256"],"--old-launcher-stopped",fail=error)
                self.assertEqual(path.read_bytes(),after_corruption)
            finally:path.write_bytes(original)
        plan,result=self.switch(old,target)
        after=self.snapshot()[1]
        self.assertEqual(data(history),data(after["durable_runtime_v1"]))
        self.assertEqual(after["project"],new.identity)
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["callback_verified"],2)

if __name__=="__main__":
    unittest.main(defaultTest=["DurableMigration.test_durable_additive"],verbosity=2)

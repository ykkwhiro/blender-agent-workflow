"""Real neutral CLI: authenticated separate-ref migration from a nonzero source."""
import unittest,json,sys,subprocess,copy
from dispatch_delta import DeltaTest,ROOT
from studio.api import data,jsonfile,sha
from studio.project import Project
from studio.component_migration import prepare

class SeparateOrigin(DeltaTest):
    def test_real_high_seq_origin_and_legacy(self):
        target_cfg=jsonfile(self.config);source_cfg=copy.deepcopy(target_cfg)
        source_cfg["state_ref"]="heads/state/source-fixture"
        source_cfg["model"]["strategy"]="whole_blend";source_cfg["model"].pop("resources")
        source_cfg["scopes"]={"left":["left"]};source_cfg["capacity"]["worker"]=1
        source_cfg["worker_ids"]=["whole-worker"];source_cfg["total_limit"]=sum(source_cfg["capacity"].values())
        source=Project(source_cfg);target=Project(target_cfg)
        self.config.write_bytes(data(source_cfg));self.project=source;old_path=self.config
        # Actual native queue claim/start/fail/retry creates drained seq4.
        a=self.cmd("tick");who={"job":a["job_id"],"thread":"whole-research"}
        self.cmd("start",who);failed=self.cmd("fail",who|{"reason":"fixture stopped"})
        self.cmd("retry",{"issue":a["job"]["issue"],"seq":failed["seq"],"reason":"fixture retry"})
        db=jsonfile(self.root/"db");source_rev=db["refs"]["refs/"+source.state_ref]
        tree=db["commits"][source_rev]["tree"];source_board=json.loads(db["trees"][tree]["tree"][0]["content"])
        self.assertEqual(source_board["seq"],4)
        dst=self.root/"target.json";dst.write_bytes(data(target_cfg))
        proc=subprocess.run([sys.executable,"-m","studio.component_migration","--source",str(old_path),"--target",str(dst),
                             "--publish","--old-launcher-stopped"],cwd=ROOT,env=self.env,capture_output=True,text=True,timeout=180)
        self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr);plan=json.loads(proc.stdout)
        self.assertTrue(plan["published"]);self.assertEqual(plan["board"]["seq"],4)
        self.assertEqual(plan["board"]["migration_origin_v1"]["source_revision"],source_rev)
        self.config=dst;self.project=target
        a=self.cmd("tick");self.assertEqual(a["seq"],5)
        who={"job":a["job_id"],"thread":"component-research"}
        self.assertTrue(self.cmd("start",who)["run"])
        # A subsequent same-ref CAS cannot rewrite the embedded origin.
        path=self.root/"db";original=path.read_bytes();d=json.loads(original)
        rev=d["refs"]["refs/"+target.state_ref];tree=d["commits"][rev]["tree"]
        forged=json.loads(d["trees"][tree]["tree"][0]["content"])
        forged["migration_origin_v1"]["source_board_sha"]="f"*64
        forged.update(seq=forged["seq"]+1,transition="a"*32)
        code="import json,sys;from studio.issue_store import GitHub;from studio.project import load;g=GitHub(True,load(sys.argv[1]));g.authorize();g.commit(sys.argv[2],json.load(sys.stdin))"
        try:
            subprocess.run([sys.executable,"-c",code,str(dst),rev],input=data(forged),capture_output=True,env=self.env,cwd=ROOT,check=True)
            self.cmd("check",who,fail="MIGRATION_ORIGIN_CHANGED")
        finally:path.write_bytes(original)
        # Existing old-style root with no origin metadata must not be silently
        # accepted, but an operator-supplied exact provenance mapping works.
        legacy_cfg=copy.deepcopy(target_cfg);legacy_cfg["state_ref"]="heads/state/legacy-fixture"
        legacy=Project(legacy_cfg);legacy_path=self.root/"legacy.json";legacy_path.write_bytes(data(legacy_cfg))
        legacy_board=dict(source_board,project=legacy.identity,active={})
        code="import json,sys;from studio.issue_store import GitHub;from studio.project import load;g=GitHub(True,load(sys.argv[1]));g.authorize();g.commit(None,json.load(sys.stdin))"
        subprocess.run([sys.executable,"-c",code,str(legacy_path)],input=data(legacy_board),capture_output=True,env=self.env,cwd=ROOT,check=True)
        db=jsonfile(self.root/"db");root=db["refs"]["refs/"+legacy.state_ref]
        self.config=legacy_path;self.project=legacy
        a=self.cmd("tick");who={"job":a["job_id"],"thread":"legacy-research"}
        self.cmd("start",who,fail="DURABLE_HISTORY_TRUNCATED")
        origin=dict(kind="component-separate-ref-v1",source_ref=source.state_ref,source_revision=source_rev,
             source_project=source.identity,source_board_sha=sha(data(source_board)),source_seq=source_board["seq"],target_project=legacy.identity)
        original_cfg=copy.deepcopy(legacy_cfg);legacy_cfg["migration_origins_v1"]={root:dict(origin,source_board_sha="f"*64)}
        legacy_path.write_bytes(data(legacy_cfg));self.cmd("start",who,fail="MIGRATION_ORIGIN_SOURCE_BOARD")
        legacy_cfg["migration_origins_v1"]={root:origin};legacy_path.write_bytes(data(legacy_cfg))
        self.assertEqual(Project(legacy_cfg).identity,legacy.identity)
        # Source ref changed in the fake remote => no admission.
        path=self.root/"db";original=path.read_bytes();db=json.loads(original)
        db["refs"]["refs/"+source.state_ref]=db["commits"][source_rev]["parents"][0]
        try:path.write_bytes(data(db));self.cmd("start",who,fail="MIGRATION_ORIGIN_SOURCE_REF")
        finally:path.write_bytes(original)
        self.assertTrue(self.cmd("start",who)["run"])

if __name__=="__main__":unittest.main(defaultTest=["SeparateOrigin.test_real_high_seq_origin_and_legacy"],verbosity=2)

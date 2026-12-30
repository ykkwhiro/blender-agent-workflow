"""Producer session registration and inspection intent checks without a provider."""
import os
import unittest
from copy import deepcopy
from unittest.mock import patch

from inspection_inputs_test import Additional, DurableInput
from launcher.codex_provider_chain import current_intent
from studio.producer_session import ProducerSession


class Origin(Additional):
    def test_origin(self):
        import subprocess,sys
        from studio.api import data,jsonfile
        from studio.project import Project
        from dispatch_delta import ROOT
        dst=self.root/"target.json"
        target=jsonfile(self.config)
        dst.write_bytes(data(target))
        src=deepcopy(target)
        src["state_ref"]="heads/state/source-fixture"
        src["model"]["strategy"]="whole_blend"
        src["model"].pop("resources")
        src["scopes"]={"mat":["mat"]}
        src["capacity"]["worker"]=1
        src["worker_ids"]=["whole-worker"]
        src["total_limit"]=sum(src["capacity"].values())
        self.config.write_bytes(data(src))
        self.project=Project(src)
        self.register_actors()
        self.close_seed()
        event=self.register()["event"]
        proc=subprocess.run([sys.executable,"-m","studio.component_migration","--source",str(self.config),
                             "--target",str(dst),"--publish","--old-launcher-stopped"],
                            cwd=ROOT,env=self.env,capture_output=True,text=True,timeout=90)
        self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
        self.config=dst
        self.project=Project(target)
        self.assertTrue(self.register()["replayed"])
        path=self.root/"db"
        old=path.read_bytes()
        db=jsonfile(path)
        ref="refs/"+src["state_ref"]
        db["refs"][ref]=db["commits"][db["refs"][ref]]["parents"][0]
        try:
            path.write_bytes(data(db))
            self.register(fail="MIGRATION_ORIGIN_SOURCE_REF")
        finally:
            path.write_bytes(old)
        self.assertEqual(self.claim_role("inspection")["job"]["event"],event)


class Host(DurableInput):
    def test_inflight(self):
        self.register_actors("seed-actor")
        initial=self.start_job(self.claim_role("inspection"),"seed-actor")
        req=dict(action="register-inspection",payload=self.request)
        with patch.dict(os.environ,self.env,clear=True):
            with self.assertRaisesRegex(ValueError,"USE_QUEUE_FOR_READ_ONLY"):
                ProducerSession(str(self.config),False).execute(req)
            live=ProducerSession(str(self.config),True)
            add=live.execute(req)
            self.assertTrue(live.execute(req)["replayed"])
            q=live.execute(dict(action="queue",payload={}))
            self.assertEqual(q["active_jobs"][0]["job"],initial["job"])
            self.assertIsNone(q["next"])
        self.cmd("finish",initial|dict(findings=[]))
        self.register_actors("durable-inspection")
        claim=self.claim_role("inspection")
        self.assertEqual(claim["job"]["event"],add["event"])
        start=self.cmd("durable-start",self.admission(claim,"durable-inspection"))
        cfg={k:start["durable_launch"][k] for k in ("project","actor","endpoint","role")}
        with patch.dict(os.environ,self.env,clear=True):
            host=ProducerSession(str(self.config),True)
            self.assertEqual(current_intent(host,cfg,start),start["seq"])
            altered=deepcopy(start)
            altered["job"]["inputs"]["conditions"]="different"
            with self.assertRaisesRegex(ValueError,"PROVIDER_CURRENT_JOB_DESCRIPTION_CHANGED"):
                current_intent(host,cfg,altered)
            self.file.write_bytes(b"changed after start")
            with self.assertRaisesRegex(ValueError,"INSPECTION_INPUT_CHANGED"):
                current_intent(host,cfg,start)

    def test_pending_claim_preference(self):
        initial=self.start_job(self.claim_role("inspection"),"initial")
        self.cmd("finish",initial|dict(findings=[self.finding]))
        self.cmd("tick")
        n=self.cmd("tick")["created_issue"]
        event=self.register()
        self.assertTrue(self.cmd("queue")["outbox"]["prefer_claim"])
        with patch.dict(os.environ,self.env,clear=True):
            live=ProducerSession(str(self.config),True)
            claim=live.execute(dict(action="tick",payload=dict(allowed_roles=["inspection"])))
            self.assertEqual(claim["job"]["event"],event["event"])
        self.assertEqual(self.claim_role("screen")["job"]["issue"],n)

    def test_duplicate(self):
        self.register_actors(screen="first")
        initial=self.start_job(self.claim_role("inspection"),"initial")
        n=self.cmd("report-finding",initial|dict(finding=self.finding))["created_issue"]
        self.cmd("finish",initial|dict(findings=[]))
        claim=self.claim_role("screen")
        self.cmd("finish",self.start_job(claim,"first")|dict(
            comparison=claim["job"]["comparison"],verdict="different",target=None,reason="new"))
        self.register()
        actor=self.start_extra("second")
        duplicate=self.cmd("report-finding",actor|dict(finding=self.finding))["created_issue"]
        self.cmd("finish",actor|dict(findings=[]))
        claim=self.claim_role("screen")
        self.assertEqual(claim["job"]["issue"],duplicate)
        done=self.cmd("finish",self.start_job(claim,"second")|dict(
            comparison=claim["job"]["comparison"],verdict="same",target=n,reason="same symptom"))
        self.assertEqual(done["state"],"duplicate")
        self.assertTrue(self.register()["replayed"])
        self.assertEqual(self.claim_role("research")["job"]["issue"],n)


if __name__=="__main__":
    unittest.main(defaultTest=["Origin.test_origin","Host.test_inflight","Host.test_duplicate","Host.test_pending_claim_preference"],verbosity=2)

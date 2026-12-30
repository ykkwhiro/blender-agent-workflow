"""Real dispatch CLI, isolated Blender seed, local REST double, neutral input bytes."""
import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

from studio.api import data, sha, jsonfile, digest
from durable_cli_test import DurableCLI
from workflow_test import Workflow
from direct_worker_test import Mixin
from work_routes_test import routes
from dispatch_delta import ROOT


class Additional(Workflow):
    def setUp(self):
        super().setUp()
        self.folder=self.root/"inspection-inputs-v1"
        self.folder.mkdir()
        self.file=self.folder/"jump.csv"
        self.file.write_bytes(b"frame,height\n1,0\n2,1\n3,0\n")
        self.request=dict(basis=self.base,perspective="overall",inputs=dict(
            version="v1",conditions="Check landing at frame 3",
            assets=[dict(kind="motion",path=self.file.name,sha256=sha(self.file.read_bytes()))]))
        self.finding=dict(title="Fixture landing",problem="Fixture symptom VIEW_A",
                          reference="Fixture clip, frame 3",priority="高")

        self.register_actors()

    def register_actors(self, inspector="initial", screen="screen1"):
        # Explicit test registrations only. Keep the seed and follow-up actors distinct.
        cfg=jsonfile(self.config)
        inspection=routes(self.project, actor=inspector)
        if inspector=="durable-inspection":
            inspection=routes(self.project, actor=inspector, mode="durable", thread="fixture-chat-inspection")
        cfg["work_routes_v1"]=(inspection | routes(self.project,"screen",screen)
                               | routes(self.project,"research","old-research")
                               | routes(self.project,"worker","planner-check")
                               | routes(self.project,"review","reviewer"))
        self.config.write_bytes(data(cfg))

    def close_seed(self):
        a=self.claim_role("inspection")
        self.cmd("finish",self.start_job(a,"initial")|dict(findings=[]))
        q=self.cmd("queue")
        self.assertIsNone(q["next"])
        self.assertEqual(q["inspection_events"][0]["state"],"complete")
        return q

    def register(self,x=None,fail=None):
        return self.cmd("register-inspection",x or self.request,fail=fail)

    def test_register(self):
        prev=self.close_seed()
        a=self.register()
        self.assertFalse(a["launch"] or a["run"] or a["replayed"])
        after=self.cmd("queue")
        self.assertIn(prev["inspection_events"][0],after["inspection_events"])
        self.assertEqual(len(after["inspection_events"]),2)
        self.assertEqual(after["next"]["event"],a["event"])
        self.assertEqual(after["records"],prev["records"])
        self.assertEqual(after["basis"],prev["basis"])
        self.assertTrue(self.register()["replayed"])
        self.assertEqual(after["seq"],self.cmd("queue")["seq"])


    def start_extra(self, screen="screen1"):
        self.register_actors("supplement", screen)
        claim=self.claim_role("inspection")
        self.assertEqual(claim["job"]["inputs"],self.request["inputs"])
        self.assertFalse(claim["job"]["allow_edit"])
        who=dict(job=claim["job_id"],thread="supplement")
        started=self.cmd("start",who)
        self.assertTrue(started["run"])
        self.assertIsNone(started["grant"])
        self.assertEqual(started["job"]["inputs_sha256"],claim["job"]["inputs_sha256"])
        return who

    def test_immediate_and_existing(self):
        initial=self.start_job(self.claim_role("inspection"),"initial")
        old=self.cmd("report-finding",initial|dict(finding=self.finding))["created_issue"]
        self.cmd("finish",initial|dict(findings=[]))
        first=self.claim_role("screen")
        self.cmd("finish",self.start_job(first,"screen1")|dict(
            comparison=first["job"]["comparison"],verdict="different",target=None,reason="new"))
        prior=self.claim_role("research")
        self.cmd("finish",self.start_job(prior,"old-research")|dict(
            comparison=prior["job"]["comparison"],verdict="hold",reason="deferred"))
        before=self.cmd("queue")
        old_db=jsonfile(self.root/"db")["issues"][old]
        event=self.register()["event"]
        who=self.start_extra("screen2")
        self.assertTrue(self.register()["replayed"])
        f=self.finding|dict(title="Another fixture",problem="Independent symptom VIEW_A")
        receipt=self.cmd("report-finding",who|dict(finding=f))
        self.assertTrue(self.cmd("report-finding",who|dict(finding=f))["replayed"])
        n=receipt["created_issue"]
        self.assertNotEqual(n,old)
        self.assertEqual(len(self.cmd("queue")["active_jobs"]),1)
        claim=self.claim_role("screen")
        self.assertEqual(claim["job"]["issue"],n)
        self.cmd("finish",self.start_job(claim,"screen2")|dict(
            comparison=claim["job"]["comparison"],verdict="different",target=None,reason="new"))
        research=self.claim_role("research")
        self.assertEqual(research["job"]["issue"],n)
        self.cmd("finish",who|dict(findings=[f]))
        replay=self.register()
        self.assertTrue(replay["replayed"])
        self.assertEqual((replay["event"],replay["state"]),(event,"complete"))
        current=self.cmd("queue")
        self.assertIn(before["inspection_events"][0],current["inspection_events"])
        self.assertEqual(before["records"][old],current["records"][old])
        self.assertEqual(old_db,jsonfile(self.root/"db")["issues"][old])
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]),2)

    def test_v4_direct(self):
        self.close_seed()
        Mixin.enable(self)
        self.cmd("migrate-ledger",self.cmd("migrate-ledger")["plan"])
        event=self.register()
        who=self.start_extra()
        self.cmd("finish",who|dict(findings=[self.finding]))
        self.assertFalse(self.cmd("tick")["launch"])
        n=self.cmd("tick")["created_issue"]
        claim=self.claim_role("screen")
        self.assertEqual(claim["job"]["issue"],n)
        self.cmd("finish",self.start_job(claim,"screen1")|dict(
            comparison=claim["job"]["comparison"],verdict="different",target=None,reason="new"))
        actor,pin=Mixin.planning(self,"check")
        grant=self.cmd("prepare-worker",Mixin.plan(self,actor,pin,"mat","material"))["grant"]
        self.assertTrue(grant)
        self.assertEqual(self.register()["event"],event["event"])
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]),1)
        file=self.root/"mat-worker.blend"
        patch=self.cmd("extract",dict(basis=self.base,scope=["mat"],worker_file=str(file),
            worker_sha256=digest(file)),tool="studio.delta_cli")["patch"]
        self.cmd("finish",actor|dict(grant=grant,base=self.base["commit"],patch=patch,result="fixture",evidence="fixture"))
        review=self.claim_role("review")
        job=review["job"]
        rw=self.start_job(review,"reviewer")
        actual=self.cmd("finish",rw|dict(base=job["base"],candidate=job["candidate"],verdict="pass",
            result="fixture",quality_receipt_sha256=job["quality_receipt_sha256"]))
        self.assertTrue(actual["advanced"])
        self.register(fail="INSPECTION_BASIS_CHANGED")
        q=self.cmd("queue")
        self.assertEqual(len(q["inspection_events"]),3)
        self.assertIn(event["event"],{r["event"] for r in q["inspection_events"] if r["state"]=="complete"})
        next_job=self.claim_role("inspection")["job"]
        self.assertEqual(next_job["basis"],actual["basis"])
        self.assertNotIn("inputs",next_job)

    def test_idempotence_and_change(self):
        self.close_seed()
        ref=self.folder/"reference.txt"
        ref.write_bytes(b"fixture")
        original=self.request["inputs"]
        original["assets"].append(dict(kind="reference",path=ref.name,sha256=sha(ref.read_bytes())))
        key=self.register()["event"]
        def submit(**fields):
            return self.register(dict(self.request,inputs=original|fields))
        self.assertTrue(submit(assets=list(reversed(original["assets"])))["replayed"])
        alias=self.folder/"renamed.csv"
        alias.write_bytes(self.file.read_bytes())
        self.assertTrue(submit(assets=[dict(original["assets"][0],path=alias.name),original["assets"][1]])["replayed"])
        self.assertNotEqual(submit(version="v2")["event"],key)
        self.assertNotEqual(submit(conditions="Check frame 2")["event"],key)
        alias.write_bytes(b"changed fixture")
        self.assertNotEqual(submit(assets=[dict(original["assets"][0],path=alias.name,
            sha256=sha(alias.read_bytes())),original["assets"][1]])["event"],key)
        self.assertNotEqual(submit(assets=[],conditions="Check static posture")["event"],key)
        self.assertEqual(len(self.cmd("queue")["inspection_events"]),6)
        self.assertFalse(jsonfile(self.root/"db")["issues"])

    def test_drift(self):
        self.close_seed()
        a=self.register()
        original=self.file.read_bytes()
        self.file.write_bytes(b"changed")
        held=self.cmd("tick")
        self.assertFalse(held["launch"])
        self.assertEqual(held["state"],"held")
        self.file.write_bytes(original)
        self.cmd("retry",dict(event=a["event"],seq=held["seq"],sender_stopped=True,reason="restored"))
        who=self.start_extra()
        self.file.write_bytes(b"changed")
        self.cmd("report-finding",who|dict(finding=self.finding),fail="INSPECTION_INPUT_CHANGED")
        self.cmd("finish",who|dict(findings=[]),fail="INSPECTION_INPUT_CHANGED")
        self.cmd("fail",who|dict(reason="material unavailable"))
        self.assertFalse(jsonfile(self.root/"db")["issues"])

    def test_invalid(self):
        self.close_seed()
        before=(self.root/"db").read_bytes()
        r=self.request
        asset=r["inputs"]["assets"][0]
        def files(*assets):
            return r|dict(inputs=r["inputs"]|dict(assets=list(assets)))
        self.register(r|dict(basis=self.base|dict(commit="1"*40)),fail="INSPECTION_BASIS_CHANGED")
        self.register(r|dict(findings=[self.finding]),fail="INSPECTION_REQUEST")
        self.register(r|dict(perspective="foreign"),fail="INSPECTION_REQUEST")
        self.register(r|dict(inputs=dict(version="v1",assets=[],conditions="")),fail="INSPECTION_INPUT_EMPTY")
        self.register(files(asset,asset),fail="INSPECTION_DUPLICATE_ASSET")
        self.register(files(asset|dict(sha256="1"*64)),fail="INSPECTION_INPUT_CHANGED")
        self.register(files(asset|dict(path="../outside")),fail="INSPECTION_ASSET_PATH")
        self.register(files(asset|dict(path=str(self.file))),fail="INSPECTION_ASSET_PATH")
        (self.folder/"alias").symlink_to(self.file)
        self.register(files(asset|dict(path="alias")),fail="INSPECTION_INPUT_CHANGED")
        self.assertEqual(before,(self.root/"db").read_bytes())

    def test_race(self):
        self.close_seed()
        def run(_):
            p=subprocess.run([sys.executable,"-m","studio.dispatch","register-inspection","--live",
                "--config",str(self.config)],cwd=ROOT,input=data(self.request),capture_output=True,env=self.env)
            return p.returncode,json.loads(p.stdout)
        with ThreadPoolExecutor(2) as pool:results=list(pool.map(run,range(2)))
        self.assertEqual(sum(rc==0 and not out["replayed"] for rc,out in results),1,results)
        self.assertTrue(self.register()["replayed"])
        self.assertEqual(len(self.cmd("queue")["inspection_events"]),2)
        self.assertFalse(jsonfile(self.root/"db")["issues"])

    def test_lost_post(self):
        self.close_seed()
        self.register()
        who=self.start_extra()
        (self.root/"lose-issue-ack").touch()
        self.cmd("report-finding",who|dict(finding=self.finding),fail="WRITE_CONFLICT_OR_UNKNOWN")
        self.assertTrue(self.register()["replayed"])
        q=self.cmd("queue")
        self.cmd("reconcile-finding",q["stream_pending"][0]|dict(seq=q["seq"]))
        self.cmd("finish",who|dict(findings=[self.finding]))
        self.assertTrue(self.register()["replayed"])
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]),1)

    def test_mutated_edge(self):
        from studio.inspection_inputs import edge
        self.close_seed()
        def board():
            d=jsonfile(self.root/"db")
            ref=d["refs"]["refs/"+self.project.state_ref]
            return json.loads(d["trees"][d["commits"][ref]["tree"]]["tree"][0]["content"])
        parent=board()
        event=self.register()["event"]
        child=board()
        self.assertTrue(edge(self.project,parent,child))
        for field,value in (("basis",{}),("heads",{"10":"a"*64}),("active",{"job":{}})):
            with self.assertRaises(ValueError):edge(self.project,parent,child|{field:value})
        mutated=deepcopy(child)
        mutated["inspection_events"][event]["inputs"]["version"]="v2"
        with self.assertRaises(ValueError):edge(self.project,child,mutated)
        with self.assertRaises(ValueError):edge(self.project,child,parent)


class DurableInput(Additional,DurableCLI):
    def test_durable(self):
        self.close_seed()
        self.register()
        self.register_actors("durable-inspection")
        a=self.claim_role("inspection")
        i,grant=self.launch(a,"durable-inspection")
        self.assertIsNone(grant)
        obs=self.obs(i,"active","turn-new-input")
        self.cmd("durable-observe",obs)
        cb=self.cb(i,obs,dict(finding=self.finding),"report-finding")
        first=self.cmd("durable-callback",cb)
        self.assertTrue(self.cmd("durable-callback",cb)["replayed"])
        self.complete(i,"turn-new-input",dict(findings=[self.finding]))
        self.assertTrue(self.register()["replayed"])
        self.assertEqual(self.claim_role("screen")["job"]["issue"],first["created_issue"])
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]),1)


if __name__=="__main__":
    unittest.main(defaultTest=["Additional."+k for k in Additional.__dict__ if k.startswith("test_")]+["DurableInput.test_durable"],verbosity=2)

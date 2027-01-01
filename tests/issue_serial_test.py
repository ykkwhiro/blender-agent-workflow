"""Isolated CLI, real Blender, simulated authenticated host/owner and private REST."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import dynamic_dispatch
import workflow_test
from issue_authority_test import issue, Fake
from launcher import same_work
from studio.api import data, digest, jsonfile, sha
from studio.issue_authority import IssueAuthority, state, decode, encode

ROLES = dict(i="inspection", a="research", b="plan", c="edit", d="review")


class Port:
    serial_writer = issue_serial_v1 = True
    worker_roles = ROLES
    pending = decision = None
    model = None

    def __init__(self, fixture):
        self.fixture = fixture
        self.project = fixture.project.identity
        self.trace = []

    def selected(self):
        return self.pending

    def select(self, offer):
        actor = next(a for a in ROLES if ROLES[a] == offer["role"])
        self.pending = dict(offer, actor=actor)
        return actor

    def approved(self, binding, digest):
        assert binding["review"] == "d" and len(digest) == 64
        return self.decision

    def exchange(self, actor, key, packet):
        t = self.fixture
        role = ROLES[actor]
        self.trace.append([packet["issue"],role])
        if packet["issue"] == 2 and role == "edit":
            assert packet["basis"] == self.candidate
            assert packet["study"]["reference"] == "Original guide"
            assert packet["plan"]["operation_types"] == ["material"]
        assert packet["role"] == role and ("model" not in packet or role == "edit")
        if role == "inspection":
            assert packet["basis"] == self.candidate
            assert packet["body"].splitlines()[-1] == self.candidate["model_sha256"]
            answer = dict(findings=[])
        elif role == "research":
            if packet["issue"] == 2:
                answer = dict(verdict="hold", reason="Need reference angle")
            else:
                assert packet["materials"]["files"]["guide.txt"] == sha(b"cube")
                answer = dict(verdict="studied", reference="Fixture guide", reason="surface response")
        elif role == "plan":
            assert packet["study"]["reference"] == "Fixture guide"
            answer = dict(verdict="ready", method="reduce roughness", acceptance="less diffuse",
                          scope=["mat"], operation_types=["material"])
        elif role == "edit" and packet["issue"] == 2:
            answer = dict(verdict="hold", editing_stopped=True, reason="Need reference angle")
        elif role == "edit":
            assert "model" not in packet
            file = t.root/"mat-worker.blend"
            doc = t.cmd("extract",dict(basis=packet["basis"],scope=["mat"],worker_file=str(file),
                                    worker_sha256=digest(file)),tool="studio.delta_cli")
            self.expected = doc["patch"]["operations"][0]["value"]["semantic"]
            answer = dict(result="changed", evidence="cube", patch=doc["patch"])
        else:
            artifact = packet["artifact"]
            pair = artifact["quality"]["conditions"][0]["images"]
            for image in pair.values():
                assert digest(image["file"]) == image["sha256"]
            assert pair["basis"]["sha256"] != pair["candidate"]["sha256"]
            self.image = Path(pair["candidate"]["file"])
            self.candidate = artifact["candidate"]
            answer = dict(verdict="pass", result="Simulated visual comparison")
        return dict(actor=actor, operation=key, input_sha256=sha(data(packet)), answer=answer,
                    result_sha256=sha(data(answer)), actual_model=self.model if role=="edit" else None)

    def ack(self, key):
        assert self.pending["operation"] == key
        self.pending = None


class CLI(unittest.TestCase):
    def prepare(self, fixture, archived=0):
        t = fixture()
        t.setUp()
        self.addCleanup(t.doCleanups)
        self.t = t
        self.port = Port(t)
        (t.root/"trace").touch()
        self.current = t.root/"project_current.json"
        self.current.write_bytes(data(dict(project=t.project.identity,basis=t.base)))
        (t.root/"inspection-inputs-v1").mkdir()
        (t.root/"inspection-inputs-v1/guide.txt").write_bytes(b"cube")
        db = jsonfile(t.root/"db")
        db["issues"] = {str(i):issue(i)|dict(notes=[],body="Surface\n参照: guide.txt",
                        state="closed" if i > 2 else "open") for i in range(1,3+archived)}
        db["issues"]["1"]["labels"][1]["name"]="priority:high"
        (t.root/"db").write_bytes(data(db))
        self.db = lambda: jsonfile(t.root/"db")["issues"]

    def step(self):
        with patch.dict(os.environ, PATH=self.t.env["PATH"]), patch.object(same_work, "entry_points") as ep:
            plugin = unittest.mock.Mock()
            plugin.load.return_value.return_value = self.port
            ep.return_value = [plugin]
            self.assertEqual(same_work.main(["--live","--config",str(self.t.config),"--once"]),0)

    def test_cli(self):
        self.prepare(workflow_test.Workflow, 500)
        db = jsonfile(self.t.root/"db")
        b = db["issues"]["2"]
        b["labels"][0]["name"] = "workflow:edit-ready"
        b["labels"][1]["name"] = "priority:high"
        event = dict(job=dict(study=dict(reference="Original guide"),
                     plan=dict(acceptance="smooth",method="adjust"),requested_types=["material"],
                     basis=self.t.base),reservation=dict(scope=["mat"]))
        original = encode(dict(kind="legacy",issue="2",event=event))
        b.update(comments=1,notes=[dict(user=dict(login=self.t.project.owner),body=original)])
        (self.t.root/"db").write_bytes(data(db))
        before = self.db()["1"]["body"]
        for _ in range(4):
            self.step()
        self.assertEqual(state(self.db()["1"])[0], "review-running")
        self.assertEqual(jsonfile(self.current)["basis"], self.t.base)
        self.assertEqual([x["body"] for x in self.db()["2"]["notes"]],[original])
        self.port.decision = True
        raw = self.port.image.read_bytes()
        self.port.image.write_bytes(raw+b"changed")
        with self.assertRaisesRegex(ValueError,"QUALITY_IMAGE_CHANGED"):
            self.step()
        self.assertEqual(jsonfile(self.current)["basis"], self.t.base)
        self.port.image.write_bytes(raw)
        self.step()
        trace = (self.t.root/"trace").read_text()
        self.assertFalse(any("issues/" in line and "issues/1" not in line for line in trace.splitlines()))
        self.assertEqual(jsonfile(self.current)["basis"], self.port.candidate)
        self.t.model.verify_file(self.port.candidate)
        self.assertEqual(self.t.delta.run(self.port.candidate)["mat"]["values"]["0"],
                         self.port.expected)
        self.assertEqual(self.db()["1"]["state"], "closed")
        self.assertEqual(self.db()["1"]["body"], before)
        self.assertEqual(state(self.db()["503"])[0],"inspection-ready")
        self.assertIn(self.port.candidate["model_sha256"], self.db()["503"]["body"])
        self.step()
        self.step()
        self.assertEqual(self.port.trace, [[1,r] for r in ("research","plan","edit","review")]+
                         [[503,"inspection"],[2,"edit"]])
        self.assertEqual(state(self.db()["2"])[0], "held")
        self.assertIn("Need reference angle",self.db()["2"]["notes"][-1]["body"])
        self.assertEqual(self.db()["2"]["notes"][0]["body"],original)
        trace = (self.t.root/"trace").read_text()
        for forbidden in ("queue.json","issues?state=all","issues/comments","matching-refs"):
            self.assertNotIn(forbidden,trace)
        print("requests", len(trace.splitlines()), "roles",self.port.trace)
        if os.environ.get("SERIAL_TEST_TRACE"):
            Path(os.environ["SERIAL_TEST_TRACE"]).write_text(trace)

    def test_geometry(self):
        self.prepare(dynamic_dispatch.DynamicTest)
        from studio.project import Project
        cfg = jsonfile(self.t.config)
        cfg["quality_v1"] = dict(conditions=[dict(name="front",scene="Scene",camera="Fixture",
            lighting="fixed",reference=str(self.t.root/"mesh.json"),reference_sha256=digest(self.t.root/"mesh.json"),
            percentage=100,samples=1)])
        cfg["workflow_v1"] = dict(perspectives=["overall"],max_findings=4)
        cfg["capacity"].update(inspection=1,screen=1)
        self.t.config.write_bytes(data(cfg))
        self.port.project = Project(cfg).identity
        self.current.write_bytes(data(dict(project=self.port.project,basis=self.t.base)))
        db = jsonfile(self.t.root/"db")
        a = db["issues"]["1"]
        a["labels"][0]["name"]="workflow:edit-ready"
        req = dict(mesh="Head",indices=[99999],rings=1,type="mesh_vertex")
        plan = dict(method="shift point",acceptance="aligned",scope=["dynamic_vertices"],
                    operation_types=["mesh_vertex"],vertex_request=req)
        for role, answer in [("research",dict(reason="fixture")),("plan", plan)]:
            a["notes"].append(dict(user=dict(login=self.t.project.owner),body=encode(dict(kind="work",
                  issue="1",operation=role,result=dict(role=role,result=answer)))))
        a["comments"] = 2
        (self.t.root/"db").write_bytes(data(db))
        self.step()
        self.assertIn("DYNAMIC_INDEX_RANGE",self.db()["1"]["notes"][-1]["body"])
        self.assertEqual(state(self.db()["1"])[0],"held")
        self.step()
        self.assertEqual(self.port.trace, [[2,"research"]])


class Boundaries(unittest.TestCase):
    def auth(self, f):
        return IssueAuthority(f, "tester", serial_writer=True, worker_roles=ROLES)

    def test_restart_both_sides_of_claim_patch(self):
        for applied in (False, True):
            f = Fake([issue(1), issue(2)])
            a = self.auth(f)
            op = a.offer()["operation"]
            api = f.api
            def interrupted(path, method="GET", payload=None):
                if method == "PATCH":
                    if applied:
                        api(path, method, payload)
                    raise OSError("lost")
                return api(path,method,payload)
            with patch.object(f,"api",interrupted), self.assertRaises(OSError):
                a.claim("a",op)
            f.rows["2"]["labels"][1]["name"]="priority:high"
            packet = self.auth(f).claim("a",op)
            self.assertEqual(packet["issue"]["number"],1)
            self.assertEqual(len(f.notes["1"]),1)
            self.assertFalse(f.notes["2"])

    def test_barrier_and_real_verdict(self):
        for verdict in ("hold","revise"):
            f = Fake([issue(1,"review-ready","low"),issue(2,"edit-ready","high")])
            a = self.auth(f)
            self.assertIsNone(a.choose("c"))
            with self.assertRaisesRegex(ValueError,"BUSY"):
                a.claim("c","2:premature")
            op = a.offer()["operation"]
            a.claim("d",op)
            with self.assertRaisesRegex(ValueError,"APPROVAL_REQUIRED"):
                a.finish("d",1,op+"/result",dict(verdict="pass"))
            a.finish("d",1,op+"/result",dict(verdict=verdict,result="Visible seam"))
            self.assertEqual(state(f.rows["1"])[0],"held")
            self.assertEqual(f.rows["1"]["state"],"open")
            self.assertIn("Visible seam", f.notes["1"][-1]["body"])
            self.assertEqual(a.choose("c")["number"],2)

    def test_order_and_changed_ticket(self):
        f = Fake([issue(1,"research-ready","low"),issue(3,"plan-ready","high"),
                  issue(4,"research-ready","high")])
        a = self.auth(f)
        self.assertIsNone(a.choose("a"))
        self.assertEqual(a.choose("b")["number"],3)
        f.rows["3"]["state"]="closed"
        op = a.offer()["operation"]
        a.claim("a", op)
        f.rows["4"]["body"]="Corrected"
        a.finish("a",4,op+"/result",dict(verdict="studied",reason="old answer"))
        self.assertEqual(state(f.rows["4"])[0],"held")
        self.assertIn("ISSUE_CONTENT_CHANGED",f.notes["4"][-1]["body"])
        self.assertIsNone(a.choose("b"))
        self.assertEqual(a.choose("a")["number"],1)

    def test_verified_model_required_for_retry_edit_only(self):
        from types import SimpleNamespace
        def exchange(actor, key, packet):
            answer=dict(verdict="hold",reason="Cannot finish",editing_stopped=True)
            return dict(actor=actor,operation=key,input_sha256=sha(data(packet)),answer=answer,
                        result_sha256=sha(data(answer)),actual_model=None)
        port = SimpleNamespace(exchange=exchange,worker_roles=ROLES)
        client = SimpleNamespace(project=SimpleNamespace(owner="tester"),model=SimpleNamespace(root=Path(".")))
        s = same_work.Serial(client,port)
        packet = dict(role="edit",basis={},materials={"files":{}})
        with patch.object(s,"current",return_value={"basis":{}}):
            self.assertEqual(s.perform("c",packet,"1:edit")["verdict"], "hold")
            packet["model"] = same_work.MODEL
            with self.assertRaisesRegex(ValueError,"ASTRA_MODEL_UNVERIFIED"):
                s.perform("c",packet,"1:edit")
            self.assertEqual(s.perform("a",dict(packet,role="research"),"1:r")["verdict"],"hold")

    def test_no_approval_does_not_advance(self):
        f = Fake([issue(1, "review-ready")])
        a = self.auth(f)
        op = a.offer()["operation"]
        a.claim("d",op)
        a.publish = lambda *args: None
        result = dict(verdict="pass",result="Looks good")
        a.finish("d", 1, op+"/result", result)
        self.assertEqual(state(f.rows["1"])[0],"review-running")
        a.publish = lambda *args: False
        a.finish("d", 1, op+"/result", result)
        self.assertEqual(state(f.rows["1"])[0],"held")
        self.assertEqual(len(f.notes["1"]),2)

    def test_incomplete_staging_does_not_run_blender_again(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        f = Fake([issue(1,"edit-running")])
        f.model = SimpleNamespace(root=Path("."))
        f.project = SimpleNamespace(owner="tester")
        f.stage_component = Mock(side_effect=OSError("interrupted"))
        s = same_work.Serial(f, SimpleNamespace(worker_roles=ROLES))
        args = ("1:x","answer",{},dict(patch_sha256="patch"),"x")
        with self.assertRaises(OSError):
            s.integrate(*args)
        with self.assertRaisesRegex(ValueError,"CANDIDATE_UNCONFIRMED"):
            s.integrate(*args)
        with self.assertRaisesRegex(ValueError,"CANDIDATE_INPUT_CHANGED"):
            s.integrate("1:x","other",*args[2:])
        self.assertEqual(f.stage_component.call_count,1)

    def test_old_overall_basis_does_not_reach_inspector(self):
        from types import SimpleNamespace
        row = issue(9,"inspection-ready","high",title="Overall inspection")
        row["body"] = same_work.OVERALL + "\n" + "a"*64
        f = Fake([issue(2,"edit-ready","high"),row])
        f.model = SimpleNamespace(root=Path("."))
        f.project = SimpleNamespace(owner="tester")
        s = same_work.Serial(f, SimpleNamespace(worker_roles=ROLES))
        key = s.auth.offer()["operation"]
        self.assertTrue(key.startswith("9:"))
        selected = s.auth.claim("i", key)
        with self.assertRaisesRegex(ValueError,"INSPECTION_BASIS_CHANGED"):
            s.packet(selected, selected["records"][-1], dict(model_sha256="b"*64))

    def test_retry_rule_uses_authoritative_history(self):
        ordinary = dict(kind="legacy",event=dict(job={},attempt=dict(state="ready")))
        self.assertFalse(same_work.retry_edit([ordinary]))
        self.assertTrue(same_work.retry_edit([dict(kind="legacy",event=dict(job={"astra_retry_v1":{}}))]))
        self.assertTrue(same_work.retry_edit([dict(kind="work",result=dict(result=dict(verdict="hold")))]))

    def test_fresh_import_has_no_queue_or_history(self):
        import subprocess, sys
        subprocess.run([sys.executable, "-B", "-c", """
import sys, launcher.same_work
assert not {'studio.issue_store','studio.ledger','studio.dispatch','studio.history_cache',
            'studio.producer_session','studio.issue_migration'} & sys.modules.keys()
"""],check=True)

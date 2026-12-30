"""v4 producer, one-shot descriptors and native planner, real Blender, local REST fixture."""
import os
import subprocess
import unittest
from unittest.mock import patch

from local_color_dispatch_test import LocalColor
from ledger_display_test import Display
from direct_worker_test import Mixin
from dispatch_delta import Project, ModelBasis, Delta
from studio.api import data, digest, jsonfile
from studio.producer_session import ProducerSession
from launcher.codex_provider_chain import current_intent


class Integrated(LocalColor, Display):
    def setUp(self):
        super().setUp()
        seed = self.root / "seed.blend"
        subprocess.run(["blender", "-b", "--disable-autoexec", "-t", "1", str(seed),
                        "--python-exit-code", "1", "--python-expr", """
import bpy
bpy.ops.object.camera_add(location=(0,0,3))
s=bpy.context.scene
s.camera=bpy.context.object
s.render.engine='CYCLES'
s.cycles.use_denoising=False
s.render.resolution_x=s.render.resolution_y=64
bpy.ops.object.light_add(type='SUN', location=(0,1,2))
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath)
"""], capture_output=True, check=True)
        cfg = jsonfile(self.config)
        self.base["model_sha256"] = digest(seed)
        cfg["model"]["seed"] = self.base
        ref = self.root / "fixture.txt"
        ref.write_text("Neutral reference for receipt binding")
        cfg["workflow_v1"] = dict(perspectives=["overall"], max_findings=4)
        cfg["quality_v1"] = dict(conditions=[dict(name="front", scene="Scene", camera="Camera",
            lighting="fixed", reference=str(ref), reference_sha256=digest(ref), percentage=100, samples=1)])
        cfg["capacity"].update(inspection=1, screen=1)
        cfg["direct_worker_v1"] = True
        ident = Project(cfg).identity
        cfg["durable_endpoints_v1"] = {
            "durable-"+r: dict(role=r, thread="fixture-"+r, enabled=True, project=ident)
            for r in ("inspection", "screen", "review")}
        self.config.write_bytes(data(cfg))
        self.project = Project(cfg)
        self.model = ModelBasis(self.project)
        self.delta = Delta(self.project, self.model)
        db = jsonfile(self.root/"db")
        db["issues"] = {}
        (self.root/"db").write_bytes(data(db))

    def restart(self):
        self.session.close()
        self.session = None

    def test_integrated(self):
        self.migrate()
        first = self.claim_role("inspection")
        admission = self.admission(first, "durable-inspection")
        st = self.cmd("durable-start", admission)
        env = st["durable_launch"]
        i = {k:env[k] for k in ("project","actor","job","attempt","endpoint","start_receipt")}
        self.assertTrue(st["run"] and env["one_shot"] and not env["provider_invoked"])
        self.restart()
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["intent"], 1)
        self.cmd("durable-start", admission, fail="DURABLE_JOB_NOT_ASSIGNABLE")
        with patch.dict(os.environ, self.env, clear=True):
            probe = ProducerSession(str(self.config), True)
            args = {k:env[k] for k in ("project","actor","endpoint","role")}
            self.assertGreaterEqual(current_intent(probe, args, st), st["seq"])
        ob = self.obs(i, "active", "turn-stream")
        self.cmd("durable-observe", ob)
        with patch.dict(os.environ, self.env, clear=True), self.assertRaises(ValueError):
            current_intent(probe, args, st)
        f = dict(title="Tint issue", problem="Surface tint VIEW_A", reference="Ref", priority="高")
        cb = self.cb(i, ob, {"finding":f}, "report-finding")
        n = self.cmd("durable-callback", cb)["created_issue"]
        self.assertTrue(self.cmd("durable-callback", cb)["replayed"])
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]), 1)
        print("PASS migration, restart, one-shot intent, active stream, idempotent issue")
        req = self.request(i, "turn-stream", {"findings":[f]}, self.policy(["durable-screen"]))
        screen, job = self.intent(self.cmd("complete-and-dispatch", req), "screen")
        self.assertEqual(job["issue"], n)
        written = []
        for _ in range(8):
            batch = self.flush()["written"]
            if not batch:
                break
            written.extend(batch)
        self.assertGreater(len(written), 0)
        self.assertEqual(len(set(written)), len(written))
        self.assertFalse(self.flush()["written"])
        req = self.request(screen, "turn-screen", dict(comparison=job["comparison"],
            verdict="different", target=None, reason="new"), self.policy(native=["worker"]))
        r = self.cmd("complete-and-dispatch", req)
        self.assertTrue(r["completion_confirmed"] and r["native_claim"])
        self.assertEqual(r["claim"]["role"], "worker")
        who = dict(job=r["claim"]["job"], thread="planner-first")
        st = self.cmd("start", who)
        self.assertTrue(st["job"]["planning"] and not st["job"]["allow_edit"])
        self.assertIsNone(st["grant"])
        pin = {k:st["job"][k] for k in ("expected_seq", "basis", "comparison")}
        held = self.cmd("finish", who | pin | dict(verdict="hold", reason="fixture hold"))
        self.assertEqual(held["state"], "held")
        self.assertTrue(self.cmd("retry", dict(issue=n, seq=held["seq"], reason="resume"))["screen_reused"])
        self.restart()
        who, pin = Mixin.planning(self, "second")
        print("PASS display, screen, direct claim, HOLD, screen proof reuse after restart")
        plan = Mixin.plan(self, who, pin, "dynamic_vertices", "color", dict(vertex_request=self.req(0)))
        self.cmd("extend", who | {"scope":["headmat"]}, fail="PLANNING_READ_ONLY")
        self.cmd("prepare-worker", plan | {"thread":"other"}, fail="WRONG_THREAD")
        self.cmd("prepare-worker", plan | {"expected_seq":0}, fail="STALE_PLANNING_SEQ")
        result = self.cmd("prepare-worker", plan)
        self.assertTrue(result["edit_ready"] and result["job"]["allow_edit"])
        ww = who | {"grant":result["grant"]}
        dynamic = result["job"]["dynamic_plan"]
        self.assertEqual(dynamic["version"], 2)
        adjacent = next(i for i in dynamic["halo"] if i != 0)
        ext = self.cmd("extend", ww | {"vertex_request":self.req(adjacent)})
        self.assertNotEqual(ww["grant"], ext["grant"])
        self.cmd("check", ww, fail="STALE_GRANT")
        delta = self.cmd("proposal", dict(basis=self.base, dynamic_plan=ext["job"]["dynamic_plan"],
                         desired=[dict(index=0, value=[.27,.35,.45,1.])]), tool="studio.delta_cli")
        req = self.native(who["job"], "worker-turn", dict(grant=ext["grant"], base=self.base["commit"],
                          patch=delta, result="fixture", evidence="fixture"), self.policy(["durable-review"]))
        bad = req | {"terminal":req["terminal"] | {"provider_receipt":"f"*64}}
        self.cmd("complete-and-dispatch", bad, fail="COMPLETION_NATIVE_EVIDENCE")
        result = self.cmd("complete-and-dispatch", req)
        self.assertFalse(result["completion"]["released"])
        review, j = self.intent(result, "review")
        self.assertNotEqual(review["actor"], who["thread"])
        print("PASS actual color reservation, extend, stale grant, immutable delta, independent review intent")
        self.restart()
        self.cmd("complete-and-dispatch", req, fail="NATIVE_RUNNING_REQUIRED")
        vote = dict(base=j["base"], candidate=j["candidate"], verdict="pass", result="fixture",
                    quality_receipt_sha256="f"*64)
        req = self.request(review, "review-turn", vote, self.policy())
        self.cmd("complete-and-dispatch", req, fail="COMPLETION_REVIEW_PASS_REQUIRES_OPERATOR_POLICY")
        req["dispatch"] = self.policy(review=True)
        self.cmd("complete-and-dispatch", req, fail="QUALITY_RECEIPT_REQUIRED")
        self.assertEqual(self.cmd("queue")["basis"], self.base)
        req["callback"]["payload"]["quality_receipt_sha256"] = j["quality_receipt_sha256"]
        done = self.cmd("complete-and-dispatch", req)
        self.assertTrue(done["completion_confirmed"] and done["completion"]["advanced"])
        self.assertFalse(done["completion"]["adopted"] or done["completion"]["merged"])
        self.restart()
        q = self.cmd("queue")
        self.assertEqual(q["tickets"][n]["status"], "resolved")
        self.assertEqual(self.delta.run(q["basis"])["whole_color"]["values"]["0"], delta["operations"][0]["value"])
        self.assertEqual(digest(self.root/"seed.blend"), self.base["model_sha256"])
        print("PASS independent quality receipt, candidate replay, advanced working basis only")


if __name__ == "__main__":
    unittest.main(defaultTest=["Integrated.test_integrated"], verbosity=2)

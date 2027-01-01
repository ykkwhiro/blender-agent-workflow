"""Generic monitor tests through the normal CLI and real Queue transitions.

No production repository, real model, provider credentials or network.
"""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.api import data, sha
from studio.dispatch import Queue
from studio.project import Project, load
from studio.issue_store import initial, read_records, encode
from studio.monitor import assess, fmt
from studio.work_routes import formats
from launcher.monitor_adapter import local_host_inventory
from dispatch_drill import fixture
from rehearsal_store import Rehearsal

CAPS = {"research": 1, "worker": 1, "review": 1}
LIMITS = {
    "dispatch_stall_s": 30, "assigned_s": 30, "actor_missing_s": 15,
    "callback_s": 15, "heartbeat_s": 30, "review_wait_s": 30,
    "reservation_s": 90, "worker_s": 120, "review_s": 120, "research_s": 120,
    "pending_receipt_s": 30, "reminder_s": 60,
}


class MonitorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "state.json"
        self.cfg_path = self.root / "project.json"
        self.reset()

    def reset(self, hybrid=False, different=False, issues=(17, 8)):
        if hybrid:
            cfg = json.loads((ROOT / "templates/dispatch-component.json").read_text())
            cfg["model"]["strategy"] = "typed_exclusive_v1"
        else:
            cfg = load().cfg
        cfg.update(project="fixture-b" if different else "fixture-a",
                   owner="tester", repository="tester/fixture-b" if different else "tester/fixture-a",
                   capacity={"research": 1, "worker": 2 if hybrid else 1, "review": 1},
                   total_limit=4 if hybrid else 3, ready_backlog=2,
                   worker_ids=["w0", "w1"] if hybrid else ["w0"])
        cfg["model"]["root"] = str(self.root)
        self.project = Project(cfg)
        self.register_routes()
        records = {str(n): fixture(n) for n in issues}
        for i in records.values():
            i["user"]["login"] = cfg["owner"]
        self.path.write_bytes(data({"board": initial(self.project), "issues": records}))
        self.store = Rehearsal(self.path, self.project)
        self.store.delta = Mock(return_value=Mock())
        self.store.verify_candidate = Mock()
        self.now = datetime.now(UTC) + timedelta(seconds=5)

    def register_routes(self, role=None, actor=None):
        cfg = self.project.cfg
        previous = cfg.get("work_routes_v1", {})
        if role is None:
            previous = {}
            for a, r in (("r0", "research"), ("w0", "worker"), ("judge", "review")):
                previous[a] = dict(mode="native", thread=a, role=r, enabled=True,
                                   project=self.project.identity, **formats(r))
        else:
            previous = {a: e for a, e in previous.items() if e["role"] != role}
            previous[actor] = dict(mode="native", thread=actor, role=role, enabled=True,
                                   project=self.project.identity, **formats(role))
        cfg["work_routes_v1"] = previous
        self.cfg_path.write_bytes(data(cfg))

    def advance(self, sec):
        self.now += timedelta(seconds=sec)

    def call(self, action, **x):
        return Queue(self.store).handle(action, x)

    def runtime(self, actors=(), mode="normal", coverage="complete", **extra):
        return {"project": self.project.identity, "observed_at": fmt(self.now),
                "mode": mode, "coverage": coverage, "actors": list(actors), **extra}

    def payload(self, previous=None, runtime=None):
        board = deepcopy(self.store.state["board"])
        issue = deepcopy(self.store.state["issues"])
        return {"snapshot": {"ref": f'{board["seq"]:040x}', "captured_at": fmt(self.now),
                             "board": board, "issues": issue},
                "runtime": runtime, "previous": previous, "thresholds": LIMITS}

    def report(self, previous=None, runtime=None, payload=None):
        frozen = data(self.store.state)
        p = payload or self.payload(previous, runtime)
        r = subprocess.run([sys.executable, "-B", "-m", "studio.monitor", "--config",
                            str(self.cfg_path), "--now", fmt(self.now)],
                           input=data(p), capture_output=True, cwd=ROOT, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout.decode() + r.stderr.decode())
        out = json.loads(r.stdout)
        self.assertEqual(frozen, data(self.store.state))
        self.assertTrue(out["read_only"])
        return out

    @staticmethod
    def codes(out, anomalies=False):
        return {f["code"] for f in out["findings"] if not anomalies or f["investigate"]}

    def start(self, role, thread="r0"):
        self.register_routes(role, thread)
        claim = self.call("tick")
        self.assertEqual(claim["job"]["role"], role)
        who = {"job": claim["job_id"], "thread": thread}
        started = self.call("start", **who)
        if started.get("grant"):
            who["grant"] = started["grant"]
        return claim, who

    def research(self, scope=None):
        a, who = self.start("research")
        extra = {}
        if self.project.component:
            scope = scope or "left"
            extra["operation_types"] = ["whole_blend" if scope == "whole_blend" else "mesh_vertex"]
        else:
            scope = scope or "panel_right"
        result = self.call("finish", **who, comparison=a["job"]["comparison"],
                           verdict="different", reason="fixture", reference="fixture",
                           method="fixture", scope=[scope], **extra)
        self.assertEqual(result["state"], "ready")
        return a

    def test_dynamic_reservation_snapshot_and_actual_actor(self):
        self.reset(hybrid=True,issues=(1,))
        cfg=self.project.cfg
        cfg["model"]["dynamic_v1"]={"meshes":{"Fixture Mesh":{"users":["Fixture Object"],"topology":"a"*64}},
                                  "max_edit":8,"max_halo":32,"max_rings":2,"max_change":.00025,"hair_clearance":.005}
        self.project=Project(cfg);self.register_routes()
        records={"1":fixture(1)};records["1"]["user"]["login"]=cfg["owner"]
        self.path.write_bytes(data({"board":initial(self.project),"issues":records}))
        self.store=Rehearsal(self.path,self.project);self.store.delta=Mock(return_value=Mock())
        req={"mesh":"Fixture Mesh","indices":[4],"rings":1,"type":"mesh_vertex"}
        plan={"version":1,"basis":self.project.model["seed"],"request":req,"topology":"a"*64,
              "halo":[3,4,5],"dependency":"b"*64,"clearance_mm":20.0}
        self.store.dynamic=Mock(return_value=Mock(prepare=Mock(return_value=plan)))
        a,who=self.start("research","research-fixture")
        self.call("finish",**who,comparison=a["job"]["comparison"],verdict="different",reason="fixture",reference="fixture",
                  method="fixture",scope=["dynamic_vertices"],operation_types=["mesh_vertex"],vertex_request=req)
        job,worker=self.start("worker","worker-fixture")
        out=self.report(runtime=self.runtime([{"job":job["job_id"],"thread":worker["thread"],"role":"worker","state":"running"}]))
        self.assertEqual(out["metrics"]["actual_running"],{"research":0,"worker":1,"review":0})
        self.assertGreaterEqual(out["metrics"]["reserved_resource_count"],3)
        self.assertNotIn("RESERVATION_CORRUPT",self.codes(out))
 
    def test_idle_empty_unknown_not_zero(self):
        self.reset(issues=())
        out = self.report()
        self.assertEqual(out["metrics"]["queue_status"], "idle")
        self.assertIsNone(out["metrics"]["actual_running"])
        self.assertEqual(out["notifications"], [])
        self.advance(80)
        again = self.report(out["state"], self.runtime())
        self.assertEqual(again["metrics"]["actual_running"], CAPS | {"research": 0, "worker": 0, "review": 0})
        self.assertEqual(again["notifications"], [])

    def test_ready_wait_without_alert(self):
        self.reset(issues=(17,))
        self.research()
        first = self.report(runtime=self.runtime())
        self.assertEqual(first["metrics"]["eligible"]["worker"], 1)
        self.advance(300)
        stalled = self.report(first["state"], self.runtime())
        self.assertNotIn("ELIGIBLE_NOT_DISPATCHED", self.codes(stalled))
        self.assertEqual(stalled["notifications"], [])
        _, who = self.start("worker", "w0")
        normal = self.report(stalled["state"], self.runtime([{"job": who["job"], "thread": "w0",
                                                            "role": "worker", "state": "running"}]))
        self.assertEqual(normal["metrics"]["actual_running"]["worker"], 1)

    def test_quota_and_migration_wait(self):
        self.reset(issues=(17,))
        self.research()
        first = self.report(runtime=self.runtime(mode="quota_wait", mode_reason="operator limit"))
        self.advance(300)
        blocked = self.report(first["state"], self.runtime(mode="quota_wait", mode_reason="operator limit"))
        self.assertIn("CONTROLLER_WAIT", self.codes(blocked))
        self.assertNotIn("ELIGIBLE_NOT_DISPATCHED", self.codes(blocked))
        self.reset(issues=(17,))
        self.store.state["board"]["version"] = 2
        self.store.state["board"].pop("project")
        self.store.state["board"]["active"] = None
        migrating = self.report(runtime=self.runtime(mode="migration", mode_reason="planned config migration"))
        self.assertIn("MIGRATION_REQUIRED", self.codes(migrating))
        self.assertEqual(migrating["metrics"]["eligible"]["research"], 0)
        self.assertEqual(migrating["notifications"], [])

    def test_assignment_and_starting_wait_without_alert(self):
        a = self.call("tick")
        self.advance(50)
        out = self.report()
        self.assertNotIn("ASSIGNMENT_NOT_STARTED", self.codes(out))
        self.assertIsNone(out["metrics"]["actual_running"])
        self.assertEqual(out["metrics"]["durable_assigned"]["research"], 1)
        self.call("start", job=a["job_id"], thread="r0")
        self.advance(300)
        starting = self.report(out["state"], self.runtime([{"job":a["job_id"],"role":"research","thread":"r0","state":"starting"}]))
        self.assertNotIn("INSTANCE_START_STALLED", self.codes(starting))
        self.assertNotIn("RUNNING_STAGE_LONG", self.codes(starting))
        self.assertEqual(starting["metrics"]["actual_running"]["research"], 0)
        self.assertEqual(starting["metrics"]["jobs"][0]["observed_actor_state"], "starting")

    def test_missing_actor_complete_only_and_unverified_not_cleared(self):
        a, who = self.start("research")
        self.advance(40)
        first = self.report(runtime=self.runtime())
        self.advance(16)
        missing = self.report(first["state"], self.runtime())
        self.assertIn("RUNNING_INSTANCE_MISSING", self.codes(missing, True))
        self.assertEqual(missing["metrics"]["actual_running"]["research"], 0)
        self.advance(10)
        partial = self.report(missing["state"], self.runtime(coverage="partial"))
        self.assertIsNone(partial["metrics"]["actual_running"])
        self.assertNotIn("RUNNING_INSTANCE_MISSING", self.codes(partial))
        self.assertTrue(any("RUNNING_INSTANCE_MISSING" in k for k in partial["unverified_alert_ids"]))
        self.assertFalse(any(n["event"] == "cleared" and n["code"] == "RUNNING_INSTANCE_MISSING"
                             for n in partial["notifications"]))
        self.advance(10)
        found = self.report(partial["state"], self.runtime([{"job":who["job"], "role":"research",
                                      "thread":"r0","state":"running"}]))
        self.assertTrue(any(n["event"] == "cleared" and n["code"] == "RUNNING_INSTANCE_MISSING"
                            for n in found["notifications"]))

    def test_terminal_callback_heartbeat_and_runtime_mismatch(self):
        a, who = self.start("research")
        self.advance(50)
        actor = {"job": who["job"], "role":"research", "thread":"r0", "state":"succeeded",
                 "ended_at": fmt(self.now - timedelta(seconds=20))}
        out = self.report(runtime=self.runtime([actor]))
        self.assertIn("TERMINAL_CALLBACK_MISSING", self.codes(out, True))
        wrong = self.report(runtime=self.runtime([actor | {"thread":"wrong","state":"running"}]))
        self.assertIn("INSTANCE_IDENTITY_MISMATCH", self.codes(wrong, True))
        heartbeat = self.report(runtime=self.runtime([actor | {"state":"running",
                                          "heartbeat_at":fmt(self.now-timedelta(seconds=35))}]))
        self.assertIn("ACTOR_HEARTBEAT_STALE", self.codes(heartbeat, True))
        stale_runtime = self.runtime([actor], observed_at=fmt(self.now-timedelta(seconds=400)))
        stale = self.report(runtime=stale_runtime)
        self.assertIsNone(stale["metrics"]["actual_running"])

    def test_orphan_and_actual_capacity(self):
        _, who = self.start("research")
        actors = [{"job":who["job"],"thread":"r0","role":"research","state":"running"},
                  {"job":"other","thread":"r0","role":"research","state":"running",
                   "started_at":fmt(self.now-timedelta(seconds=21))}]
        out = self.report(runtime=self.runtime(actors))
        self.assertIn("ORPHAN_INSTANCE", self.codes(out, True))
        self.assertIn("ACTUAL_CAPACITY_EXCEEDED", self.codes(out, True))
        self.assertIn("DUPLICATE_RUNNING_ACTOR", self.codes(out, True))

    def test_pending_receipt_unposted_vs_normal_retained_pending(self):
        original = self.store.post
        self.store.post = Mock(side_effect=OSError("lost"))
        with self.assertRaises(OSError):
            self.call("tick")
        self.store.post = original
        self.advance(50)
        broken = self.report(runtime=self.runtime())
        self.assertIn("PENDING_RECEIPT", self.codes(broken, True))
        self.assertEqual(broken["metrics"]["eligible"]["research"], 0)
        self.call("repair", seq=self.store.state["board"]["seq"], sender_stopped=True)
        repaired = self.report(broken["state"], self.runtime())
        self.assertNotIn("PENDING_RECEIPT", self.codes(repaired))
        self.assertTrue(any(n["event"] == "cleared" and n["code"] == "PENDING_RECEIPT"
                            for n in repaired["notifications"]))

    def test_hybrid_reservation_normal_block_then_review_wait(self):
        self.reset(hybrid=True)
        a = self.research("whole_blend")
        w, who = self.start("worker", "whole")
        b = self.research("left")
        active = self.runtime([{"job":who["job"],"thread":"whole","role":"worker","state":"running"}])
        start = self.report(runtime=active)
        self.assertEqual(start["metrics"]["whole_exclusive"], [w["issue"]])
        self.assertIn("reservation_conflict", start["metrics"]["blocked_counts"])
        self.assertEqual(start["metrics"]["eligible"]["worker"], 0)
        self.advance(40)
        blocked = self.report(start["state"], self.runtime(active["actors"]))
        self.assertNotIn("ELIGIBLE_NOT_DISPATCHED", self.codes(blocked, True))
        self.assertNotIn("WHOLE_EXCLUSIVITY_CONFLICT", self.codes(blocked, True))
        candidate={"commit":"a"*40,"branch":w["job"]["branch"],"model_sha256":"b"*64}
        self.call("finish", **who, base=w["job"]["base"], changed=["whole_blend"],
                  candidate=candidate, result="fixture", evidence="fixture")
        self.advance(50)
        waiting = self.report(runtime=self.runtime())
        self.assertIn("REVIEW_WAIT_LONG", self.codes(waiting, True))
        self.assertIn("RESERVATION_LONG", self.codes(waiting, True))
        self.assertEqual(waiting["metrics"]["eligible"]["review"], 1)
        self.assertEqual(waiting["metrics"]["eligible"]["worker"], 0)
        self.assertEqual(waiting["metrics"]["whole_exclusive"], [w["issue"]])
        rev, judge = self.start("review", "judge")
        self.call("finish", **judge, verdict="revise", result="fixture")
        clear = self.report(runtime=self.runtime())
        self.assertEqual(clear["metrics"]["eligible"]["worker"], 1)
        self.assertEqual(clear["metrics"]["whole_exclusive"], [])

    def test_hybrid_detect_corrupt_and_actual_whole_conflict(self):
        self.reset(hybrid=True, issues=(17,))
        self.research("whole_blend")
        w, who = self.start("worker","whole")
        obs = self.runtime([{"job":who["job"],"thread":"whole","role":"worker","state":"running"},
                            {"job":"extra","thread":"extra","role":"review","state":"running"}])
        actual = self.report(runtime=obs)
        self.assertIn("ACTUAL_WHOLE_CONFLICT", self.codes(actual, True))
        p = self.payload(runtime=obs)
        i = p["snapshot"]["issues"][w["issue"]]
        r = read_records(p["snapshot"]["board"], p["snapshot"]["issues"], self.project)[0][w["issue"]]
        r["resources"] = []
        body = encode(r, self.project)
        i["notes"][-1]["body"] = body
        p["snapshot"]["board"]["heads"][w["issue"]] = sha(body.encode())
        bad = self.report(payload=p)
        self.assertIn("RESERVATION_CORRUPT", self.codes(bad, True))
        self.assertIsNone(bad["metrics"]["durable_running"])

    def test_repeated_hold_and_isolated_project(self):
        self.reset(issues=(17,))
        for n in range(3):
            a, who = self.start("research")
            ack = self.call("finish", **who, comparison=a["job"]["comparison"], verdict="hold", reason="repeat")
            if n != 2:
                self.call("retry", issue=ack["issue"], seq=ack["seq"], reason="verified new evidence")
        out = self.report(runtime=self.runtime())
        self.assertIn("REPEATED_HOLD_REVISE", self.codes(out, True))
        old_state = out["state"]
        self.reset(different=True, issues=())
        new = self.report(previous=old_state, runtime=self.runtime())
        self.assertEqual(new["notifications"], [])
        self.assertEqual(new["metrics"]["repository"], "tester/fixture-b")

    def test_partial_snapshot_no_false_clear(self):
        a, who = self.start("research")
        self.advance(40)
        first = self.report(runtime=self.runtime())
        self.advance(16)
        raised = self.report(first["state"], self.runtime())
        self.assertIn("RUNNING_INSTANCE_MISSING", self.codes(raised, True))
        p = self.payload(raised["state"])
        p["snapshot"]["issues"][a["issue"]]["comments"] += 1
        bad = self.report(payload=p)
        self.assertIn("SNAPSHOT_INVALID", self.codes(bad, True))
        self.assertTrue(any("RUNNING_INSTANCE_MISSING" in k for k in bad["unverified_alert_ids"]))

    def test_expected_runtime_unavailable_is_actionable(self):
        self.reset(issues=())
        payload = self.payload()
        payload["expect_runtime"] = True
        out = self.report(payload=payload)
        self.assertIn("ACTUAL_INSTANCE_UNKNOWN", self.codes(out, True))
        self.assertEqual(out["notifications"][0]["event"],"raised")
        self.assertIsNone(out["metrics"]["actual_running_total"])

    def test_single_model_lane_actual_conflict(self):
        self.reset(issues=())
        actors = [{"job":"one","thread":"w","role":"worker","state":"running"},
                  {"job":"two","thread":"r","role":"review","state":"running"}]
        out = self.report(runtime=self.runtime(actors))
        self.assertIn("ACTUAL_WHOLE_CONFLICT",self.codes(out, True))

    def test_host_adapter_partial_default(self):
        record = Mock()
        record.poll.return_value = None
        host = Mock(jobs={"abc":{"thread":"actor","job":{"role":"worker"},"process":record}})
        obs = local_host_inventory(host, self.project)
        self.assertEqual(obs["coverage"], "partial")
        self.assertEqual(obs["actors"][0]["state"],"running")
        self.assertNotIn("heartbeat_at",obs["actors"][0])


if __name__ == "__main__":
    unittest.main(verbosity=2)

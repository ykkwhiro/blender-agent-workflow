"""Offline parallel role tests. No production repo, model, or credentials."""
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dispatch_drill import fixture
from rehearsal_store import Rehearsal
from studio.api import data
from studio.basis import ModelBasis
from studio.control import plan
from studio.dispatch import Queue
from studio.issue_store import initial, read_records
from studio.project import Project, load


class ParallelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "snapshot.json"
        self.project = load()
        self.reset(self.project)

    def reset(self, project, alternate=False):
        self.project = project
        issues = {str(n): fixture(n) for n in (17, 8, 4, 3, 2, 1)}
        for i in issues.values():
            i["user"]["login"] = project.owner
        self.path.write_bytes(data({"board": initial(project), "issues": issues}))
        self.store = Rehearsal(self.path, project)
        self.store.verify_candidate = Mock()

    def call(self, action, **x):
        return Queue(self.store).handle(action, x)

    def claim(self, issue, role):
        a = self.call("tick")
        self.assertTrue(a["launch"], a)
        self.assertEqual((a["issue"], a["job"]["role"]), (str(issue), role), a)
        return a

    def begin(self, issue, role, thread):
        a = self.claim(issue, role)
        who = {"job": a["job_id"], "thread": thread}
        started = self.call("start", **who)
        self.assertTrue(started["run"])
        return a, who | ({"grant": started["grant"]} if role == "worker" else {})

    def research_finish(self, a, who, scope="panel_right"):
        return self.call("finish", **who, comparison=a["job"]["comparison"],
                         reason="verified", reference="evidence", method="isolate",
                         verdict="different", scope=[scope])

    def submit(self, claim, who, letter, scope="panel_right"):
        candidate = {"commit": letter * 40, "model_sha256": letter * 64,
                     "branch": claim["job"]["branch"]}
        self.call("finish", **who, base=claim["job"]["base"], candidate=candidate,
                  changed=[scope], result="candidate", evidence="fixture")
        return candidate

    def vote(self, issue, verdict, candidate):
        a, who = self.begin(issue, "review", "review-" + str(issue))
        reply = self.call("finish", **who, result="review", verdict=verdict,
                          candidate=candidate, base=a["job"]["base"])
        return a, who, reply

    def test_live_style_pipeline(self):
        a17, r17 = self.begin(17, "research", "r1")
        a8, r8 = self.begin(8, "research", "r2")
        q = self.call("queue")
        self.assertEqual(len(q["active_jobs"]), 2)
        self.assertEqual(q["configured_max"], 4)
        self.assertEqual(q["effective_max"], 3)
        self.assertEqual(self.call("tick")["status"], "busy")
        self.assertEqual(self.research_finish(a17, r17)["state"], "ready")
        w17, p17 = self.begin(17, "worker", "w")
        a4, r4 = self.begin(4, "research", "r1")
        self.assertEqual(len(self.call("queue")["active_jobs"]), 3)
        self.assertFalse(self.call("tick")["launch"])
        self.assertEqual(self.research_finish(a8, r8)["state"], "ready")
        c17 = self.submit(w17, p17, "a")
        v17, j17 = self.begin(17, "review", "review")
        # Ready #8 can't start while current candidate awaits verdict.
        self.assertFalse(self.call("tick")["launch"])
        self.call("finish", **j17, result="new problem", verdict="revise")
        self.assertEqual(self.call("queue")["basis"], self.project.model["seed"])
        w8, p8 = self.begin(8, "worker", "w")
        self.research_finish(a4, r4)
        a3, r3 = self.begin(3, "research", "r2")
        c8 = self.submit(w8, p8, "b")
        self.vote(8, "revise", c8)
        w4, p4 = self.begin(4, "worker", "w")
        c4 = self.submit(w4, p4, "c")
        a, who, accepted = self.vote(4, "pass", c4)
        self.assertTrue(accepted["advanced"])
        self.assertEqual(self.call("queue")["basis"], c4)
        self.assertTrue(next(j for j in self.call("queue")["active_jobs"] if j["issue"] == "3")["base_stale"])
        self.assertEqual(self.research_finish(a3, r3)["state"], "discovered")
        refresh, r3b = self.begin(3, "research", "r2")
        self.assertEqual(refresh["job"]["base"], c4["commit"])
        self.assertEqual(refresh["job"]["prior_plan"]["method"], "isolate")
        self.assertEqual(self.research_finish(refresh, r3b)["state"], "ready")
        w3, p3 = self.begin(3, "worker", "w")
        self.assertEqual(w3["job"]["base"], c4["commit"])
        self.assertTrue(self.call("check", **p3)["valid"])
        with self.assertRaisesRegex(ValueError, "STALE_JOB"):
            self.call("finish", **who, result="duplicate", verdict="pass", candidate=c4,
                      base=a["job"]["base"])

    def test_ready_plan_stale_after_pass(self):
        a, who = self.begin(17, "research", "r1")
        self.research_finish(a, who)
        worker, editor = self.begin(17, "worker", "w")
        a8, who8 = self.begin(8, "research", "r2")
        self.research_finish(a8, who8)
        c = self.submit(worker, editor, "a")
        self.vote(17, "pass", c)
        q = self.call("queue")
        self.assertEqual(q["next"]["role"], "research")
        self.assertEqual(q["next"]["issue"], "8")
        self.assertEqual(q["preview"]["prior_plan"]["method"], "isolate")
        self.assertEqual(q["preview"]["base"], c["commit"])

    def test_role_identity_and_cas(self):
        a = self.claim(17, "research")
        b = self.claim(8, "research")
        first = {"job": a["job_id"], "thread": "same"}
        self.call("start", **first)
        with self.assertRaisesRegex(ValueError, "THREAD_BUSY"):
            self.call("start", job=b["job_id"], thread="same")
        other = {"job": b["job_id"], "thread": "different"}
        sibling = Queue(self.store)
        self.call("start", **other)
        with self.assertRaisesRegex(ValueError, "STALE|SNAPSHOT_CHANGED"):
            sibling.handle("start", other)
        with self.assertRaisesRegex(ValueError, "ALREADY_STARTED"):
            self.call("start", **other)
        with self.assertRaisesRegex(ValueError, "WRONG_THREAD"):
            self.call("finish", job=a["job_id"], thread="different", verdict="hold")
        self.assertEqual(self.call("queue")["status"], "busy")

    def test_pending_repair_and_replay(self):
        good = self.store.post
        self.store.post = Mock(side_effect=OSError("lost"))
        with self.assertRaises(OSError):
            self.call("tick")
        self.store.post = good
        pending = self.call("queue")
        self.assertEqual(pending["status"], "needs_repair")
        with self.assertRaisesRegex(ValueError, "CONFIRM"):
            self.call("repair", seq=pending["seq"])
        old = Queue(self.store)
        self.call("repair", seq=pending["seq"], sender_stopped=True)
        with self.assertRaisesRegex(ValueError, "STALE"):
            old.handle("repair", {"seq": pending["seq"], "sender_stopped": True})
        issue = self.store.state["issues"][pending["active_jobs"][0]["issue"]]
        self.assertEqual(issue["comments"], 1)
        active = self.call("queue")["active_jobs"][0]
        self.assertEqual(active["state"], "assigned")

    def test_migration_rollback_preserves_records(self):
        old = self.store.state["board"]
        old["version"], old["active"] = 2, None
        old.pop("project")
        self.assertEqual(self.call("queue")["status"], "migration_required")
        with self.assertRaisesRegex(ValueError, "MIGRATION_REQUIRED"):
            self.call("tick")
        before = deepcopy(old)
        self.call("migrate", seq=0)
        self.assertEqual(self.call("queue")["board_version"], 3)
        for key in ("basis", "heads", "pending"):
            self.assertEqual(self.store.state["board"][key], before[key])
        a, who = self.begin(17, "research", "r")
        with self.assertRaisesRegex(ValueError, "DRAINED"):
            self.call("rollback", seq=self.call("queue")["seq"])
        self.research_finish(a, who)
        before = deepcopy(self.store.state["board"])
        self.call("rollback", seq=before["seq"])
        self.assertEqual(self.call("queue")["board_version"], 2)
        self.assertEqual(self.call("queue")["status"], "migration_required")
        for key in ("basis", "heads", "pending"):
            self.assertEqual(self.store.state["board"][key], before[key])
        self.call("migrate", seq=self.call("queue")["seq"])
        self.assertEqual(self.call("queue")["next"]["role"], "worker")

    def test_alternate_project(self):
        cfg = deepcopy(self.project.cfg)
        cfg.update(project="pedestal", owner="other-owner", repository="other-owner/pedestal",
                   state_ref="heads/state/pedestal", record_marker="<!-- pedestal:v1 -->",
                   record_label="Pedestal", ticket_prefix="PED-", work_prefix="work/pedestal-",
                   scopes={"shape": ["geometry"]}, condition_pattern="VIEW_[A-Z0-9]+",
                   worker_ids=["ped-1"], v2_compatible=False)
        self.reset(Project(cfg))
        a, r = self.begin(17, "research", "r")
        self.assertIn("other-owner/pedestal", a["job"]["url"])
        self.assertEqual(a["job"]["allowed_scopes"], ["shape"])
        self.research_finish(a, r, "shape")
        w, editor = self.begin(17, "worker", "w")
        self.assertTrue(w["job"]["branch"].startswith("work/pedestal-"))
        self.assertEqual(w["job"]["resources"], ["group:geometry", "param:shape"])
        c = self.submit(w, editor, "d", "shape")
        _, _, res = self.vote(17, "pass", c)
        self.assertTrue(res["advanced"])
        self.assertEqual(self.call("queue")["basis"], c)

    def test_control_start_requires_trusted_history(self):
        a=self.claim(17,"research");q=self.store.state
        seed=q["board"]["basis"];seq=q["board"]["seq"]
        payload={"expected_sha":"f"*40,"board":q["board"],"issues":q["issues"],
                 "authorization":{"repository":self.project.repository,"owner":self.project.owner,"private":True,"push":True},
                 "basis_branch":{"name":seed["branch"],"commit":{"sha":seed["commit"]}},
                 "action":"start","input":{"job":a["job_id"],"thread":"research"}}
        original=self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,"TRUSTED_CONNECTOR_HISTORY_REQUIRED"):
            plan(self.project,payload)
        chain=[{"revision":"f"*40 if n==seq else format(n+1,"040x"),
                "parent":format(n,"040x") if n else None,"board":q["history"][str(n)]}
               for n in range(seq,-1,-1)]
        result=plan(self.project,payload|{"history":chain})
        self.assertTrue(result["provisional"]);self.assertTrue(result["result"]["run"])
        self.assertTrue(result["mutation"]["required_history"]["requires_authenticated_connector_readback"])
        self.assertEqual(self.path.read_bytes(),original)

    def test_control_planner_metadata_only_and_no_writes(self):
        q = self.store.state
        seed = q["board"]["basis"]
        auth = {"repository": self.project.repository, "owner": self.project.owner,
                "private": True, "push": True}
        payload = {"expected_sha": "f" * 40, "board": q["board"], "issues": q["issues"],
                   "authorization": auth,
                   "basis_branch": {"name": seed["branch"], "commit": {"sha": seed["commit"]}},
                   "action": "tick"}
        before = self.path.read_bytes()
        res = plan(self.project, payload)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(res["provisional"])
        self.assertEqual(res["result"]["job"]["role"], "research")
        m = res["mutation"]
        self.assertFalse(m["force"])
        self.assertEqual(m["expected_sha"], "f" * 40)
        self.assertEqual(m["required_check"]["basis"], seed)
        self.assertEqual(m["comment"]["expected_owner"], self.project.owner)
        with self.assertRaisesRegex(ValueError, "PRIVATE_OWNER"):
            plan(self.project, payload | {"authorization": auth | {"private": False}})
        with self.assertRaisesRegex(ValueError, "BRANCH_CHANGED"):
            plan(self.project, payload | {"basis_branch": {"name": "bad", "commit": {"sha": "x"}}})
        # Apply in local fixture, then ensure a research control runner cannot start a model job.
        a, r = self.begin(17, "research", "research")
        self.research_finish(a, r)
        w = self.claim(17, "worker")
        payload.update(board=self.store.state["board"], issues=self.store.state["issues"],
                       action="start", input={"job": w["job_id"], "thread": "fake-worker"})
        with self.assertRaisesRegex(ValueError, "RESEARCH_ONLY"):
            plan(self.project, payload)


if __name__ == "__main__":
    unittest.main()

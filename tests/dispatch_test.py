"""Offline policy, source revision, duplicate and missing-receipt tests."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from dispatch_drill import fixture
from rehearsal_store import Rehearsal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import basis
from studio.api import data
from studio.dispatch import Queue
from studio.issue_store import GitHub, initial


class DispatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name) / "state.json"
        p.write_bytes(
            data(
                {"board": initial(), "issues": {str(n): fixture(n) for n in [1, 2, 3]}}
            )
        )
        self.store = Rehearsal(p)
        self.issues = self.store.state["issues"]

    def call(self, cmd, **kw):
        return Queue(self.store).handle(cmd, kw)

    def start(self):
        a = self.call("tick")
        who = {"job": a["job_id"], "thread": "research"}
        self.call("start", **who)
        return who | {"comparison": a["job"]["comparison"], "reason": "test"}

    def submit(self, letter="a", present=True):
        base = self.call("queue")["basis"]
        self.call(
            "finish",
            **self.start(),
            verdict="different",
            method="dry",
            scope=["panel_right"],
            reference="test",
        )
        a = self.call("tick")
        job = a["job"]
        self.assertEqual(
            (job["base"], job["base_branch"], job["model_sha256"]),
            (base["commit"], base["branch"], base["model_sha256"]),
        )
        who = {"job": a["job_id"], "thread": "artist"}
        grant = self.call("start", **who)["grant"]
        candidate = (
            {
                "commit": letter * 40,
                "branch": job["branch"],
                "model_sha256": letter * 64,
            }
            if present
            else None
        )
        self.store.verify_candidate = Mock()
        self.call(
            "finish",
            **who,
            grant=grant,
            changed=["panel_right"],
            base=job["base"],
            candidate=candidate,
            result="dry",
            evidence="test",
        )
        r = self.call("tick")
        reviewer = {"job": r["job_id"], "thread": "judge"}
        self.call("start", **reviewer)
        return reviewer | {
            "base": job["base"],
            "candidate": candidate,
            "result": "checked",
            "verdict": "pass",
        }

    def test_two_handoffs_and_sibling_finish(self):
        for letter in ("a", "b"):
            vote = self.submit(letter)
            sibling = Queue(self.store)
            ack = self.call("finish", **vote)
            self.assertTrue(
                ack["advanced"] and not ack["adopted"] and not ack["merged"]
            )
            self.assertEqual(self.store.verify_candidate.call_count, 4)
            with self.assertRaisesRegex(ValueError, "SNAPSHOT_CHANGED|STALE"):
                sibling.handle("finish", vote)
            self.assertEqual(self.call("queue")["basis"], vote["candidate"])
        self.assertEqual(self.call("tick")["job"]["base"], "b" * 40)

    def test_no_proposal(self):
        vote = self.submit(present=False)
        with self.assertRaisesRegex(ValueError, "NO_MATCHING_CANDIDATE"):
            self.call("finish", **vote)
        self.assertEqual(self.call("tick")["status"], "busy")
        self.assertEqual(self.call("queue")["basis"], basis.SEED)

    def test_failed_pass_keeps_lock_and_seed(self):
        vote = self.submit()
        for diff in [
            {"base": "f" * 40},
            {"candidate": None},
            {"candidate": vote["candidate"] | {"model_sha256": "e" * 64}},
        ]:
            with self.assertRaises(ValueError):
                self.call("finish", **(vote | diff))
        self.store.verify_candidate.side_effect = ValueError("MODEL_UNAVAILABLE")
        with self.assertRaisesRegex(ValueError, "MODEL_UNAVAILABLE"):
            self.call("finish", **vote)
        self.assertEqual(self.call("queue")["basis"], basis.SEED)
        self.assertEqual(self.call("tick")["status"], "busy")

    def test_hold_revise_preserve_basis(self):
        for verdict in ("hold", "revise"):
            vote = self.submit()
            self.assertEqual(
                self.call("finish", **(vote | {"verdict": verdict}))["state"], "held"
            )
            self.assertEqual(self.call("queue")["basis"], basis.SEED)

    def test_branch_and_ancestry(self):
        job = "f" * 32
        p = {"commit": "a" * 40, "model_sha256": "b" * 64, "branch": "work/sample-" + job}
        for diff in [
            {"branch": "main"},
            {"branch": "work/sample-" + "c" * 32},
            {"commit": basis.SEED["commit"]},
            {"model_sha256": basis.SEED["model_sha256"]},
            {"path": "/tmp/wrong"},
        ]:
            with self.assertRaises(ValueError):
                basis.proposed(p | diff, basis.SEED, job)
        cmp = {"status": "ahead", "merge_base_commit": {"sha": basis.SEED["commit"]}}
        with self.assertRaisesRegex(ValueError, "NOT_DESCENDANT"):
            basis.verify_source(
                Mock(return_value=cmp | {"status": "diverged"}), p, basis.SEED
            )
        with self.assertRaisesRegex(ValueError, "BRANCH_CHANGED"):
            basis.verify_source(
                Mock(
                    side_effect=[
                        cmp,
                        {"name": p["branch"], "commit": {"sha": "f" * 40}},
                    ]
                ),
                p,
                basis.SEED,
            )

    def test_atomic_repair_after_pass(self):
        vote = self.submit()
        send = self.store.post
        self.store.post = Mock(side_effect=OSError("lost"))
        with self.assertRaises(OSError):
            self.call("finish", **vote)
        self.store.post = send
        q = self.call("queue")
        self.assertEqual(q["status"], "needs_repair")
        self.assertEqual(q["basis"], vote["candidate"])
        self.assertIsNone(q["active"])
        with self.assertRaisesRegex(ValueError, "PENDING_COMMENT"):
            self.call("tick")
        self.call("repair", seq=q["seq"], sender_stopped=True)
        self.assertEqual(self.call("tick")["job"]["base"], vote["candidate"]["commit"])

    def test_skip(self):
        self.issues["1"]["state"] = "closed"
        self.issues["2"]["labels"] = [{"name": "hold"}]
        self.issues["3"]["assignees"] = [{"login": "existing"}]
        self.assertEqual(self.call("tick")["status"], "idle")
        self.assertEqual(self.store.state["board"]["seq"], 0)

    def test_priority(self):
        self.issues["3"]["title"] = "[中] newer"
        self.assertEqual(self.call("tick")["issue"], "2")

    def test_exact(self):
        self.issues["3"]["body"] = self.issues["1"]["body"]
        self.assertEqual(self.call("queue")["blocked"]["3"], "duplicate_of:1")

    def test_similar(self):
        self.assertEqual(
            self.call("finish", **self.start(), verdict="same", target=2)["state"],
            "duplicate",
        )
        self.assertEqual(
            self.call("finish", **self.start(), verdict="uncertain", target=1)["state"],
            "held",
        )
        self.assertEqual(self.call("tick")["issue"], "1")

    def test_recurrence(self):
        self.issues["1"]["state"] = "closed"
        r = self.call(
            "finish",
            **self.start(),
            verdict="same",
            target=1,
            scope=["panel_right"],
            reference="VIEW_A",
            method="test",
        )
        self.assertEqual(r["state"], "ready")
        self.assertEqual(Queue(self.store).rows["3"]["match"], "recurrence")

    def test_discovery_change(self):
        who = self.start()
        self.issues["3"]["state"] = "closed"
        with self.assertRaisesRegex(ValueError, "INPUT_CHANGED"):
            self.call("finish", **who, verdict="hold")
        self.assertTrue(self.call("fail", **who)["released"])

    def test_ready_invalidated(self):
        self.call(
            "finish",
            **self.start(),
            verdict="different",
            scope=["panel_right"],
            reference="VIEW_A",
            method="test",
        )
        self.issues["3"]["body"] += "new content"
        self.assertEqual(self.call("queue")["blocked"]["3"], "changed_after_research")

    def test_scope(self):
        with self.assertRaisesRegex(ValueError, "SCOPE"):
            self.call(
                "finish",
                **self.start(),
                verdict="different",
                scope=["all"],
                reference="VIEW_A",
                method="test",
            )
        self.assertEqual(self.call("tick")["status"], "busy")

    def test_lost_record(self):
        self.call("finish", **self.start(), verdict="hold")
        self.call("tick")
        self.issues["3"]["notes"][-1]["body"] += "tamper"
        with self.assertRaisesRegex(ValueError, "RECORD_MISSING"):
            self.call("queue")

    def test_untrusted(self):
        self.issues["3"]["user"]["login"] = "external"
        self.assertEqual(self.call("tick")["issue"], "2")

    def test_readonly(self):
        with self.assertRaisesRegex(ValueError, "READ_ONLY"):
            GitHub().post("34", "test")

    def test_pages(self):
        g = GitHub()
        g.api = Mock(side_effect=[list(range(100)), [100]])
        self.assertEqual(list(g.pages("issues/comments")), list(range(101)))
        self.assertEqual(g.api.call_args.args[0], "issues/comments?per_page=100&page=2")


if __name__ == "__main__":
    unittest.main()


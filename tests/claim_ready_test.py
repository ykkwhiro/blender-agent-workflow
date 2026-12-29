"""Exercise the real CLI against local Blender and the POSIX-locked REST fixture."""
import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

from dispatch_delta import ROOT, data
from dispatch_exclusive import Hybrid
from quality_async_test import QualityAsync
from streaming_intake_test import Streaming
from receipt_repair_test import Repair
from studio.api import jsonfile, sha
from studio.issue_store import decode


def board(test):
    db = jsonfile(test.root / "db")
    commit = db["refs"]["refs/" + test.project.state_ref]
    tree = db["commits"][commit]["tree"]
    return json.loads(db["trees"][tree]["tree"][0]["content"])


def request(test, n):
    q = test.cmd("queue")
    return dict(issue=n, expected_seq=q["seq"], expected_head=q["ready_heads"][n],
                reason="Validate the local material before the dependent full model.")


class Selection(Hybrid):
    def ready_pair(self):
        first, second = self.cmd("tick"), self.cmd("tick")
        self.whole(first)
        self.research(second, "left", "local")
        self.assertEqual(self.cmd("queue")["next"]["issue"], first["issue"])
        return first["issue"], second["issue"]

    def test_selection(self):
        first, second = self.ready_pair()
        payload = request(self, second)
        before = board(self)
        self.assertEqual(payload["expected_head"], before["heads"][second])
        result = self.cmd("claim-ready", payload)
        self.assertTrue(result["launch"])
        self.assertFalse(result["run"] or result["job"]["allow_edit"])
        self.assertEqual(result["issue"], second)
        self.assertEqual(result["event"], "claim")
        after = board(self)
        self.assertEqual(after["seq"], before["seq"] + 1)
        self.assertEqual(after["basis"], before["basis"])
        self.assertEqual(after["heads"], before["heads"] | {second: after["heads"][second]})
        self.assertEqual(result["selection"], payload | dict(
            action="claim-ready", priority=1, normal_rank=2, normal_first=first, normal_priority=1))
        body = jsonfile(self.root / "db")["issues"][second]["notes"][-1]["body"]
        self.assertEqual(sha(body.encode()), after["heads"][second])
        self.assertEqual(decode(body, self.project)["selection"], result["selection"])
        self.cmd("claim-ready", payload, fail="STALE_SELECTION_SEQ")
        blocked = payload | dict(issue=first, expected_head=before["heads"][first],
                                 expected_seq=after["seq"])
        self.cmd("claim-ready", blocked, fail="INELIGIBLE_WORKER")
        self.assertEqual(after, board(self))
        who = dict(job=result["job_id"], thread="researchlocal")
        self.cmd("start", who, fail="INDEPENDENT_THREAD_REQUIRED")
        who["thread"] = "local-worker"
        start = self.cmd("start", who)
        self.assertTrue(start["run"] and start["job"]["allow_edit"])
        self.assertEqual(start["grant"], after["active"][who["job"]]["grant"])
        self.assertTrue(self.cmd("check", who | dict(grant=start["grant"]))["valid"])
        self.cmd("start", who, fail="ALREADY_STARTED")
        self.cmd("release", dict(job=who["job"], seq=start["seq"], reason="Fixture done"))
        default = self.cmd("tick")
        self.assertEqual(default["issue"], first)
        self.assertTrue(default["job"]["exclusive"])
        self.assertNotIn("selection", default)

    def test_rejections(self):
        first, second = self.ready_pair()
        x = request(self, second)
        db = self.root / "db"
        before = db.read_bytes()
        for key in x:
            self.cmd("claim-ready", {k: v for k, v in x.items() if k != key}, fail="CLAIM_READY_FIELDS")
        for change, error in [
            (dict(scope=["right"]), "CLAIM_READY_FIELDS"),
            (dict(reason=" "), "TEXT_REQUIRED"),
            (dict(issue=True), "CLAIM_READY_ISSUE"),
            (dict(expected_seq=x["expected_seq"] - 1), "STALE_SELECTION_SEQ"),
            (dict(expected_head=x["expected_head"].upper()), "STALE_SELECTION_HEAD"),
            (dict(issue=first), "STALE_SELECTION_HEAD")]:
            self.cmd("claim-ready", x | change, fail=error)
        self.assertEqual(db.read_bytes(), before)
        mutated = jsonfile(db)
        mutated["issues"][second]["body"] += " amended"
        db.write_bytes(data(mutated))
        self.cmd("claim-ready", x, fail="INELIGIBLE_WORKER")
        self.assertEqual(jsonfile(db), mutated)

    def test_lost_comment_no_replay(self):
        first, second = self.ready_pair()
        payload = request(self, second)
        before = board(self)
        (self.root / "fail-before-comment").touch()
        self.cmd("claim-ready", payload, fail="WRITE_CONFLICT_OR_UNKNOWN")
        pending = board(self)
        self.assertEqual(pending["seq"], before["seq"] + 1)
        self.assertEqual(len(pending["active"]), 1)
        self.assertEqual(pending["pending"]["issue"], second)
        self.assertEqual(self.cmd("queue")["status"], "needs_repair")
        self.assertNotIn("ready_heads", self.cmd("queue"))
        frozen = (self.root / "db").read_bytes()
        self.cmd("claim-ready", payload, fail="PENDING_COMMENT")
        self.assertEqual((self.root / "db").read_bytes(), frozen)
        # Exact old claim recovered only by the existing repair command.
        self.cmd("repair", dict(seq=pending["seq"], sender_stopped=True))
        ready = self.cmd("queue")
        self.assertEqual(len(ready["active_jobs"]), 1)
        self.assertEqual(ready["active_jobs"][0]["state"], "assigned")
        self.assertEqual(ready["active_jobs"][0]["issue"], second)
        self.assertEqual(board(self)["heads"], pending["heads"])

    def test_race(self):
        first, second = self.ready_pair()
        before = board(self)
        requests = [request(self, n) for n in (first, second)]
        def claim(x):
            return subprocess.run([sys.executable, "-m", "studio.dispatch", "claim-ready",
                                   "--live", "--config", str(self.config)],
                                  cwd=ROOT, env=self.env, input=data(x), capture_output=True, timeout=90)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, requests))
        self.assertEqual(sorted(p.returncode for p in results), [0, 2], results)
        error = next(json.loads(p.stdout)["error"] for p in results if p.returncode)
        self.assertTrue(any(code in error for code in ("WRITE_CONFLICT_OR_UNKNOWN", "STALE_SELECTION_SEQ",
                        "PENDING_COMMENT", "SNAPSHOT_CHANGED", "RECORD_MISSING")), error)
        after = board(self)
        self.assertEqual(after["seq"], before["seq"] + 1)
        self.assertEqual(len(after["active"]), 1)
        self.assertEqual(sum(h != before["heads"][n] for n, h in after["heads"].items()), 1)
        self.assertEqual(len(self.cmd("queue")["active_jobs"]), 1)


class Pending(QualityAsync):
    def test_pending_review(self):
        review = self.prepare_review()
        n = review["issue"]
        before = board(self)
        self.cmd("claim-ready", dict(issue=n, expected_seq=before["seq"],
                 expected_head=before["heads"][n], reason="pending"), fail="NOT_READY_WORKER")
        self.cmd("start", dict(job=review["job_id"], thread="review"), fail="QUALITY_CAPTURE_PENDING")
        other = self.cmd("tick")
        self.research(other, "img", "other")
        x = request(self, other["issue"])
        claim = self.cmd("claim-ready", x)
        self.assertEqual(claim["issue"], other["issue"])
        after = board(self)
        self.assertEqual(after["heads"][n], before["heads"][n])
        self.assertEqual(after["active"][review["job_id"]], before["active"][review["job_id"]])
        self.cmd("start", dict(job=review["job_id"], thread="review"), fail="QUALITY_CAPTURE_PENDING")


class Publication(Streaming):
    def test_pending_post(self):
        self.initial_findings(2)
        n = self.publish_one()
        s = self.claim_role("screen")
        self.start_job(s, "triage")
        (self.root / "fail-before-issue").touch()
        self.cmd("tick", fail="WRITE_CONFLICT_OR_UNKNOWN")
        before = board(self)
        self.cmd("claim-ready", dict(issue=n, expected_seq=before["seq"],
                 expected_head=before["heads"][n], reason="blocked"), fail="OUTBOX_PENDING")
        self.assertEqual(board(self), before)
        self.assertEqual(len(jsonfile(self.root / "db")["issues"]), 1)


class CompletedReceipt(Repair):
    def test_completed_unregistered_blocks_selection(self):
        self.legacy()
        ref, before = self.tip()
        q = self.cmd("queue")
        self.assertEqual(q["outbox"]["completed_unregistered"], 1)
        self.assertEqual(q["status"], "needs_repair")
        self.assertNotIn("ready_heads", q)
        frozen = (self.root / "db").read_bytes()
        self.cmd("claim-ready", dict(issue="1", expected_seq=before["seq"],
                 expected_head="1"*64, reason="blocked"), fail="OUTBOX_PENDING")
        self.assertEqual((self.root / "db").read_bytes(), frozen)
        self.assertEqual(self.cmd("tick")["status"], "needs_repair")
        self.assertEqual(self.tip(), (ref, before))
        # V5 recovery remains a separate operator action.
        self.assertTrue(self.cmd("repair-created", self.request(False))["verified"])

    def test_hidden_posting_blocks_selection(self):
        self.legacy()
        self.cmd("repair-created", self.request())
        # Corrupt legacy terminal history must never permit the new explicit
        # selection action to launch a role while a POST is unresolved.
        ref, b = self.tip()
        e = next(e for e in b["inspection_events"].values() if e["state"] == "complete")
        e["findings"][0]["state"] = "posting"
        b["seq"] += 1
        self.old_commit(b)
        frozen = (self.root / "db").read_bytes()
        current = board(self)
        self.cmd("claim-ready", dict(issue="1", expected_seq=current["seq"],
                 expected_head=current["heads"]["1"], reason="blocked"), fail="OUTBOX_PENDING")
        self.assertEqual((self.root / "db").read_bytes(), frozen)

class Concurrent(Hybrid):
    def test_active_and_capacity(self):
        cfg = jsonfile(self.config)
        cfg["capacity"].update(research=3, worker=1)
        cfg["worker_ids"] = ["worker1"]
        cfg["ready_backlog"] = 3
        self.config.write_bytes(data(cfg))
        a, b, c = [self.cmd("tick") for _ in range(3)]
        self.cmd("start", dict(job=c["job_id"], thread="observer"))
        self.research(a, "left", "one")
        self.research(b, "right", "two")
        before = board(self)
        choice = self.cmd("claim-ready", request(self, b["issue"]))
        self.cmd("start", dict(job=choice["job_id"], thread="observer"), fail="THREAD_BUSY")
        self.start_worker(choice, "free")
        after = board(self)
        self.assertEqual(before["active"][c["job_id"]], after["active"][c["job_id"]])
        self.assertEqual(before["heads"][c["issue"]], after["heads"][c["issue"]])
        self.cmd("claim-ready", dict(issue=a["issue"], expected_seq=after["seq"],
                 expected_head=after["heads"][a["issue"]], reason="full"), fail="INELIGIBLE_WORKER")
        self.assertEqual(board(self), after)


if __name__ == "__main__":
    unittest.main(defaultTest=["Selection.test_selection", "Selection.test_rejections",
                               "Selection.test_race", "Pending.test_pending_review",
                               "Publication.test_pending_post", "Concurrent.test_active_and_capacity",
                               "Selection.test_lost_comment_no_replay", "CompletedReceipt.test_completed_unregistered_blocks_selection",
                               "CompletedReceipt.test_hidden_posting_blocks_selection"],
                  verbosity=2)

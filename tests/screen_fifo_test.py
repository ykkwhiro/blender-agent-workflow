"""Real dispatcher CLI, isolated REST fixture, neutral Blender model."""
import unittest

from workflow_test import Workflow, data, jsonfile
from dispatch_drill import fixture


class ScreenFIFO(Workflow):
    def add_issue(self, number, priority="高"):
        db = jsonfile(self.root / "db")
        issue = fixture(number)
        issue["user"]["login"] = self.project.owner
        issue["title"] = f"[{priority}] VIEW_A sample {number}"
        db["issues"][str(number)] = issue
        (self.root / "db").write_bytes(data(db))

    def setUp(self):
        super().setUp()
        job = self.start_job(self.claim_role("inspection"), "fixture-inspector")
        self.cmd("finish", job | {"findings": []})

    def test_numeric_priority_and_arrivals(self):
        self.add_issue(1, "中")
        self.add_issue(2)
        self.add_issue(10)
        self.add_issue(11, "中")
        q = self.cmd("queue")
        self.assertEqual([o["issue"] for o in q["queue"]], ["2", "10", "1", "11"])
        first = self.claim_role("screen")
        self.assertEqual(first["job"]["issue"], "2")
        actor = self.start_job(first, "first-screen")
        self.add_issue(12)
        busy = self.cmd("tick")
        self.assertFalse(busy["launch"])
        self.assertEqual(busy["status"], "busy")
        self.assertEqual(busy["active"]["job"], first["job_id"])
        # The arrival cannot invalidate the fixed cohort or jump ahead of 10.
        done = self.cmd("finish", actor | dict(comparison=first["job"]["comparison"],
                        verdict="uncertain", target=None, reason="Needs another angle"))
        self.assertEqual(done["state"], "held")
        self.assertEqual(self.claim_role("screen")["job"]["issue"], "10")

    def test_interleaved_research_slots(self):
        self.add_issue(5)
        first = self.claim_role("screen")
        actor = self.start_job(first, "screen")
        self.cmd("finish", actor | dict(comparison=first["job"]["comparison"],
                 verdict="different", target=None, reason="Distinct symptom"))
        self.add_issue(3)
        self.add_issue(9)
        q = self.cmd("queue")
        self.assertEqual([(o["role"], o["issue"]) for o in q["queue"]],
                         [("screen", "3"), ("research", "5"), ("screen", "9")])
        self.assertEqual(self.claim_role("screen")["job"]["issue"], "3")
        self.assertEqual(self.claim_role("research")["job"]["issue"], "5")


if __name__ == "__main__":
    unittest.main(defaultTest=["ScreenFIFO.test_numeric_priority_and_arrivals",
                               "ScreenFIFO.test_interleaved_research_slots"], verbosity=2)

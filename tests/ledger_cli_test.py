import unittest
from completion_session_test import Completion
from studio.api import data, jsonfile


class Ledger(Completion):
    def migrate(self):
        a = self.claim_role("inspection")
        self.cmd("migrate-ledger", fail="LEDGER_DRAIN")
        held = self.cmd("release", dict(job=a["job_id"], seq=a["seq"], reason="test drain"))
        p = self.cmd("migrate-ledger")["plan"]
        self.cmd("migrate-ledger", p | {"plan_sha256":"0"*64}, fail="LEDGER_STALE_PLAN")
        self.assertTrue(self.cmd("migrate-ledger", p)["migrated"])
        event = self.cmd("queue")["inspection_events"][0]
        self.cmd("retry", dict(event=event["event"], seq=event["seq"], reason="resume", sender_stopped=True))

    def test_full(self):
        self.migrate()
        (self.root/"fail-before-comment").touch()
        self.test_pipeline_native_proposal_and_replay()
        q = self.cmd("queue")
        self.assertEqual(q["board_version"], 4)
        self.assertEqual(list(t["status"] for t in q["tickets"].values()), ["resolved"])
        self.assertTrue((self.root/"fail-before-comment").exists())
        self.assertTrue(all(not i["notes"] for i in jsonfile(self.root/"db")["issues"].values()))

    def test_immutable(self):
        self.migrate()
        p = self.root/"db"
        db = jsonfile(p)
        rev = db["refs"]["refs/"+self.project.state_ref]
        blob = db["trees"][db["commits"][rev]["tree"]]["tree"][0]
        blob["content"] = blob["content"].replace('"pending":null', '"pending":{}')
        p.write_bytes(data(db))
        self.cmd("queue", fail="LEDGER_WITNESS")


if __name__ == "__main__":
    unittest.main(defaultTest=["Ledger.test_immutable", "Ledger.test_full"], verbosity=2)

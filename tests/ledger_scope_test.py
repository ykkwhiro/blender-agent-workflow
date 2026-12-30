"""Real CLI with a separate owner-note edit during an authorized CAS."""
import unittest
from ledger_cli_test import Ledger
from dispatch_drill import fixture
from studio.api import data, jsonfile


class Scope(Ledger):
    def test_subject(self):
        self.migrate()
        n = self.findings(self.claim_role("inspection"), "observer")
        path = self.root/"db"
        db = jsonfile(path)
        for key in ("39", n):
            issue = db["issues"].setdefault(key, fixture(int(key)))
            issue["user"] = {"login":self.project.owner}
            issue["notes"].append(dict(id=111+int(key), user=issue["user"], body="owner constraint", issue_url="issues/"+key))
            issue["comments"] += 1
        db["issues"]["39"]["state"] = "closed"
        path.write_bytes(data(db))
        a = self.claim_role("screen")
        # Both are pinned comparison inputs at screening.
        (self.root/"edit-owner-during-commit").write_bytes(data({"issue":n,"id":111+int(n)}))
        out = self.cmd("start",dict(job=a["job_id"],thread="s"),fail="LEDGER_INPUT_CHANGED")
        self.assertFalse(out["run"])
        self.assertTrue(out["unknown"])


if __name__ == "__main__":
    unittest.main(defaultTest=["Scope.test_subject"], verbosity=2)

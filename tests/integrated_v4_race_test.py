"""Role and input fences across direct planning and v4 ledger commits."""
import unittest

from direct_worker_test import Mixin, TestDirect
from ledger_cli_test import Ledger
from studio.api import data, jsonfile
from studio.project import Project


class Races(Mixin, Ledger):
    def setUp(self):
        super().setUp()
        cfg = jsonfile(self.config)
        cfg["direct_worker_v1"] = True
        with self.assertRaisesRegex(ValueError, "DIRECT_WORKER_DURABLE_CONTINUATION_NOT_CONNECTED"):
            Project(cfg)
        del cfg["durable_endpoints_v1"]["durable-edit"]
        self.config.write_bytes(data(cfg))
        self.project = Project(cfg)
        self.assertEqual(self.model.project.identity, self.project.identity)
        self.migrate()

    def test_linked(self):
        TestDirect.test_unrelated_and_related_change(self)

    def test_optional_research(self):
        TestDirect.test_conflict_research_and_duplicate(self)

    def test_race(self):
        self.simple_issues([1, 2])
        path = self.root / "db"
        db = jsonfile(path)
        for n, other in (("1", "2"), ("2", "1")):
            issue = db["issues"][n]
            issue["notes"].append(dict(id=int(n)+111, user=issue["user"], issue_url="issues/"+n,
                                       body="Consult #"+other))
            issue["comments"] += 1
        path.write_bytes(data(db))
        n = self.screen("first")
        who, pin = self.planning("first")
        other = "1" if n == "2" else "2"
        (self.root/"edit-owner-during-commit").write_bytes(data(dict(issue=other, id=int(other)+111)))
        result = self.cmd("prepare-worker", self.plan(who, pin, "mat", "material"),
                          fail="LEDGER_PLAN_DRIFT")
        self.assertTrue(result["unknown"] and result["reconcile"])
        self.assertFalse(result["run"] or result["launch"] or result.get("edit_ready"))
        self.assertNotIn("grant", result)


if __name__ == "__main__":
    unittest.main(defaultTest=["Races.test_race", "Races.test_linked", "Races.test_optional_research"], verbosity=2)

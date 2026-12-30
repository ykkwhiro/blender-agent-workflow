"""Requires canonical retry V2 and ledger v4 together."""
import unittest
from ledger_cli_test import Ledger
from studio.api import jsonfile


class RetryBridge(Ledger):
    def test_retry(self):
        self.migrate()
        inspector = self.start_job(self.claim_role("inspection"), "inspect")
        finding = dict(title="Surface", problem="Uneven VIEW_A", reference="Ref", priority="高")
        n = self.cmd("report-finding", inspector | {"finding":finding})["created_issue"]
        self.cmd("finish", inspector | {"findings":[]})
        a = self.claim_role("screen")
        self.cmd("finish", self.start_job(a, "screen-1") | dict(
            comparison=a["job"]["comparison"], verdict="different", target=None, reason="new"))
        research = self.claim_role("research")
        held = self.cmd("finish", self.start_job(research, "research-1") | dict(
            comparison=research["job"]["comparison"], verdict="hold", reason="test"))
        result = self.cmd("retry", dict(issue=n,seq=held["seq"],reason="recheck method"))
        self.assertTrue(result["screen_reused"])
        self.assertEqual(self.claim_role("research")["job"]["issue"], n)
        self.assertFalse(jsonfile(self.root/"db")["issues"][n]["notes"])


if __name__ == "__main__":
    unittest.main(defaultTest="RetryBridge.test_retry", verbosity=2)

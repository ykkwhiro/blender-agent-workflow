"""A direct v3 worker awaiting review can drain before ledger cutover."""
import unittest
from basis_confirmation_test import Recovery
from studio.api import jsonfile, data


class PreCutover(Recovery):
    def migrate(self):
        pass

    def test_changed_link(self):
        self.prepare(True)
        held = self.cmd("finish", self.payload)
        db = jsonfile(self.path)
        db["issues"][self.other]["notes"][0]["body"] += " amendment"
        self.path.write_bytes(data(db))
        self.assertEqual(self.restart()["blocked"][self.n],"changed_after_edit")
        result = self.cmd("retry",dict(issue=self.n,seq=held["seq"],reason="changed"))
        self.assertTrue(result["screen_reused"] and result["released"] and result["quarantined"])
        self.cmd("migrate-ledger", self.cmd("migrate-ledger")["plan"])
        self.assertEqual(self.restart()["board_version"],4)


if __name__=="__main__":
    unittest.main(defaultTest=["PreCutover.test_changed_link"],verbosity=2)

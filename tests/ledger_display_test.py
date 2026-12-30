import json
import subprocess
import sys
import unittest

from ledger_cli_test import Ledger
from dispatch_delta import ROOT
from studio.api import data, jsonfile
from studio.ledger import inputs


class Display(Ledger):
    def flush(self):
        proc = subprocess.run([sys.executable, "-m", "studio.display_worker", "--config",
                               str(self.config), "--live"], cwd=ROOT, capture_output=True, env=self.env)
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        return json.loads(proc.stdout)

    def test_display(self):
        self.migrate()
        n = self.findings(self.claim_role("inspection"), "observer")
        (self.root/"fail-before-comment").touch()
        first = self.flush()
        self.assertEqual(len(first["uncertain"]), 1)
        seq = self.cmd("queue")["seq"]
        self.assertEqual(self.flush()["uncertain"], first["uncertain"])
        self.assertEqual(self.cmd("queue")["seq"], seq)
        a = self.claim_role("screen")
        before = jsonfile(self.root/"db")["issues"]
        second = self.flush()
        self.assertEqual(len(second["written"]), 1)
        result = self.flush()
        self.assertEqual(result["delivered"], 1)
        self.assertEqual(result["uncertain"], first["uncertain"])
        who = self.start_job(a, "s")
        self.cmd("finish", who | dict(comparison=a["job"]["comparison"], verdict="different",
                                       target=None, reason="new"))
        self.assertEqual(self.cmd("queue")["tickets"][n]["status"], "open")
        self.assertFalse(before[n]["notes"])

    def test_source_and_legacy(self):
        n = self.findings(self.claim_role("inspection"), "observer")
        a = self.claim_role("screen")
        held = self.cmd("release", dict(job=a["job_id"],seq=a["seq"],reason="drain"))
        self.assertTrue(self.cmd("tick")["poll"])
        self.cmd("retry",dict(issue=n,seq=held["seq"],reason="resume"))
        p = self.cmd("migrate-ledger")["plan"]
        self.cmd("migrate-ledger", p)
        a = self.claim_role("screen")
        path = self.root/"db"
        db = jsonfile(path)
        db["issues"][n]["body"] += " changed"
        path.write_bytes(data(db))
        self.cmd("start", dict(job=a["job_id"], thread="s"), fail="INPUT_CHANGED_OR_HELD")
        db["issues"][n]["notes"][0]["body"] += " changed"
        path.write_bytes(data(db))
        self.cmd("queue", fail="LEDGER_LEGACY_RECEIPT")


if __name__ == "__main__":
    unittest.main(defaultTest=["Display.test_display","Display.test_source_and_legacy"], verbosity=2)

import unittest
from durable_cli_test import DurableCLI
from studio.api import jsonfile


class Stream(DurableCLI):
    def test_during_inspection(self):
        a = self.claim_role("inspection")
        i, grant = self.launch(a, "durable-inspection")
        self.assertIsNone(grant)
        obs = self.obs(i, "active", "turn-stream")
        self.cmd("durable-observe", obs)
        f = dict(title="Surface", problem="Surface VIEW_A", reference="Ref", priority="高")
        cb = self.cb(i, obs, {"finding": f}, "report-finding")
        self.cmd("report-finding", dict(job=i["job"], thread=i["actor"], finding=f),
                 fail="DURABLE_ENVELOPE_REQUIRED")
        n = self.cmd("durable-callback", cb)["created_issue"]
        self.assertTrue(self.cmd("durable-callback", cb)["replayed"])
        self.assertEqual(self.claim_role("screen")["job"]["issue"], n)
        self.assertEqual(len(self.cmd("queue")["active_jobs"]), 2)
        self.complete(i, "turn-stream", {"findings":[f]})
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]), 1)
        self.assertEqual(self.cmd("durable-status")["endpoint_states"]["callback_verified"], 1)

    def test_uncertain(self):
        who = self.start_job(self.claim_role("inspection"), "observer")
        f = dict(title="Surface", problem="Visible VIEW_A", reference="Ref", priority="中")
        self.cmd("report-finding", who | {"finding": f | {"title": "x\n## 方針"}}, fail="ISSUE_TITLE")
        (self.root/"lose-issue-ack").touch()
        self.cmd("report-finding", who | {"finding": f}, fail="WRITE_CONFLICT_OR_UNKNOWN")
        q = self.cmd("queue")
        self.assertIsNone(q["next"])
        self.cmd("finish", who | {"findings":[]}, fail="STREAM_RECONCILE")
        self.cmd("reconcile-finding", q["stream_pending"][0] | {"seq": q["seq"]})
        self.cmd("finish", who | {"findings":[f]})
        self.assertEqual(len(jsonfile(self.root/"db")["issues"]), 1)


if __name__ == "__main__":
    unittest.main(defaultTest=["Stream.test_during_inspection","Stream.test_uncertain"])

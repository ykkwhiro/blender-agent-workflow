"""Static mesh fixture, trusted JSONL producer, Blender and fake GitHub."""
import unittest
from dispatch_delta import DeltaTest
from durable_session_test import SessionIO
from studio.api import data, jsonfile


class Release(DeltaTest):
    def cmd(self, action, x=None, fail=None, tool="studio.dispatch"):
        if tool != "studio.dispatch":
            return super().cmd(action, x, fail, tool)
        if not hasattr(self, "io"):
            self.io = SessionIO(self)
            self.addCleanup(self.io.close)
        result = self.io.cmd(action, x)
        if fail:
            self.assertIn(fail, result["error"])
        else:
            self.assertNotIn("error", result)
        return result

    def test_mesh(self):
        a = self.cmd("tick")
        self.research(a, "left", "a")
        plan = self.cmd("migrate-ledger")["plan"]
        self.cmd("migrate-ledger", plan)
        worker = self.cmd("tick")
        # A comment on an unrelated ticket may change mid-CAS, without
        # invalidating the worker's own verified source and grant.
        db = jsonfile(self.root/"db")
        n = next(k for k in db["issues"] if k != worker["job"]["issue"])
        i = db["issues"][n]
        i["notes"].append(dict(id=81, user=i["user"], issue_url="issues/"+n, body="other"))
        i["comments"] += 1
        (self.root/"db").write_bytes(data(db))
        (self.root/"edit-owner-during-commit").write_bytes(data({"issue":n, "id":81}))
        who = self.start_worker(worker, "a")
        patch = self.cmd("proposal", dict(basis=self.base,scope=["left"],
                         desired=[dict(resource="left",index=0,value=[0,0,.1])]),tool="studio.delta_cli")
        result = self.cmd("finish",who | dict(base=self.base["commit"],patch=patch,result="edit",evidence="ok"))
        self.assertTrue(result["released"])
        q = self.cmd("queue")
        self.assertEqual(q["basis"], self.base)
        self.assertEqual(q["tickets"][worker["job"]["issue"]]["status"], "open")
        self.cmd("check", who, fail="STALE_JOB")
        r = self.cmd("tick")
        self.assertEqual(r["job"]["role"], "review")
        self.assertEqual(r["job"]["resources"], [])
        review = {"job":r["job_id"],"thread":"independent"}
        self.cmd("start", dict(review,thread=who["thread"]), fail="INDEPENDENT_THREAD_REQUIRED")
        self.cmd("start", review)
        vote = review | dict(base=self.base["commit"],candidate=r["job"]["candidate"],verdict="pass",result="ok")
        self.cmd("finish", vote | {"candidate":self.base}, fail="NO_MATCHING_CANDIDATE")
        stored = self.root/"delta-patches"/(r["job"]["patch_sha256"]+".json")
        original = stored.read_bytes()
        stored.write_bytes(original+b" ")
        self.cmd("finish", vote, fail="PATCH_HASH")
        self.assertEqual(self.cmd("queue")["basis"], self.base)
        stored.write_bytes(original)
        done = self.cmd("finish", vote)
        self.assertTrue(done["advanced"])
        self.assertFalse(done["adopted"] or done["merged"])


if __name__ == "__main__":
    unittest.main(defaultTest=["Release.test_mesh"], verbosity=2)

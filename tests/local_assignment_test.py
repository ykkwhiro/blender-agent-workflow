"""Normal local CLI and synthetic process checks. No external Work service."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from completion_session_test import Completion
from work_routes_test import routes
from studio.api import data, jsonfile
from studio.project import Project
from launcher.component_host import Host, ROOT


class LocalAssignment(Completion):
    actor = "host-local-inspector"

    def configure(self, roster, table=None):
        cfg = jsonfile(self.config)
        cfg["work_routes_v1"] = routes(self.project, actor=self.actor) if table is None else table
        cfg["local_host_actors_v1"] = roster
        self.assertEqual(self.project.identity, Project(cfg).identity)
        self.config.write_bytes(data(cfg))

    def host(self):
        command = [sys.executable, "-B", str(Path(__file__).resolve()), "--fixture"]
        return Host(self.config, {role: command for role in self.project.roles})

    def test_run_once(self):
        table = (routes(self.project, actor="a-other-native") | routes(self.project, actor=self.actor)
                 | routes(self.project, actor="durable-inspection", mode="durable",
                          thread="fixture-chat-inspection"))
        host = self.host()
        roles = self.root/"roles.json"
        roles.write_bytes(data(host.commands))
        def run():
            r = subprocess.run([sys.executable, "-B", "-m", "launcher.component_host", "--once",
                                "--config", str(self.config), "--roles", str(roles)],
                               cwd=ROOT, env=self.env, capture_output=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
        before = (self.root/"db").read_bytes()
        self.configure({}, table)
        run()
        self.assertEqual(before, (self.root/"db").read_bytes())
        self.assertFalse((self.root/"started").exists())
        self.configure({self.actor:"inspection"}, table)
        run()
        self.assertEqual((self.root/"started").read_text(), self.actor)
        q = self.cmd("queue")
        self.assertFalse(q["active_jobs"])
        self.assertEqual(q["inspection_events"][0]["state"], "complete")
        self.assertEqual(q["seq"], 3)

    def test_resume_uses_original_actor(self):
        roster = {self.actor:"inspection"}
        self.configure(roster)
        host = self.host()
        with patch.dict(os.environ, self.env, clear=True):
            first = host.dispatch("tick")
            self.assertEqual(first["work_assignment"]["actor"], self.actor)
            self.configure({}, routes(self.project, actor=self.actor))
            before = (self.root/"db").read_bytes()
            with self.assertRaisesRegex(ValueError, "LOCAL_ASSIGNMENT_MISMATCH"):
                host.launch(first)
            req = dict(job=first["job_id"], seq=first["seq"])
            with self.assertRaisesRegex(ValueError, "WORK_ROUTE_CHANGED_OR_MISSING"):
                host.dispatch("resume", req)
            self.assertEqual(before, (self.root/"db").read_bytes())
            self.configure(roster | {"a-local":"inspection"},
                           routes(self.project, actor=self.actor) | routes(self.project, actor="a-local"))
            current = host.dispatch("resume", req)
            self.assertNotEqual(current["job_id"], req["job"])
            self.assertEqual(current["work_assignment"], first["work_assignment"])
            self.assertEqual(current["job"]["event"], first["job"]["event"])
            self.assertFalse(current["run"])
            self.assertIsNone(host.dispatch("queue")["active"]["thread"])
            host.launch(current)
            job = host.jobs[current["job_id"]]
            self.assertEqual(job["thread"], self.actor)
            job["process"].wait(timeout=20)
            self.configure({})
            host.reap()
            self.assertFalse(host.jobs)
            self.assertEqual((self.root/"started").read_text(), self.actor)
            self.assertEqual(host.dispatch("queue")["inspection_events"][0]["state"], "complete")

    def test_wait_without_matching_local_slot(self):
        host = self.host()
        before = (self.root/"db").read_bytes()
        with patch.dict(os.environ, self.env, clear=True):
            for roster, table in [
                (None, None), ([], None), ({self.actor:"screen"}, None),
                ({self.actor:"inspection"}, {}),
                ({"durable-inspection":"inspection"},
                 routes(self.project, actor="durable-inspection", mode="durable",
                        thread="fixture-chat-inspection"))]:
                self.configure(roster, table)
                result = host.dispatch("tick")
                self.assertEqual(result["status"], "waiting_for_work_route")
                self.assertFalse(result["launch"] or result["run"] or result["active_jobs"])
                self.assertEqual(before, (self.root/"db").read_bytes())

    def test_resume_screen_again_after_restart(self):
        screen = "host-screen-z"
        table = routes(self.project, actor=self.actor) | routes(self.project, "screen", screen)
        roster = {self.actor:"inspection", screen:"screen"}
        self.configure(roster, table)
        start = self.start_job(self.claim_role("inspection"), self.actor)
        item = dict(title="Fixture", problem="Fixture VIEW_A", reference="Frame one", priority="高")
        self.cmd("finish", start | dict(findings=[item]))
        original = current = self.claim_role("screen")
        self.configure(roster | {"host-screen-a":"screen"},
                       table | routes(self.project, "screen", "host-screen-a"))
        for _ in range(2):
            self.session.close()
            self.session = None
            before = (self.root/"db").read_bytes()
            self.cmd("resume", dict(job=current["job_id"], seq=current["seq"]-1), fail="STALE_RESUME")
            self.assertEqual(before, (self.root/"db").read_bytes())
            replacement = self.cmd("resume", dict(job=current["job_id"], seq=current["seq"]))
            self.assertTrue(replacement["launch"])
            self.assertFalse(replacement["run"] or replacement.get("grant"))
            self.assertNotEqual(current["job_id"], replacement["job_id"])
            self.assertEqual(replacement["work_assignment"], original["work_assignment"])
            self.assertEqual(replacement["job"]["issue"], original["job"]["issue"])
            self.assertEqual(len(self.cmd("queue")["active_jobs"]), 1)
            current = replacement
        who = self.start_job(current, current["work_assignment"]["actor"])
        self.cmd("finish", who | dict(comparison=current["job"]["comparison"],
                                      verdict="different", target=None, reason="fixture"))
        self.assertFalse(self.cmd("queue")["active_jobs"])

    def test_resume_durable_stays_assigned(self):
        actor = "durable-inspection"
        table = routes(self.project, actor=actor, mode="durable", thread="fixture-chat-inspection")
        self.configure({}, table)
        first = self.claim_role("inspection")
        self.session.close()
        self.session = None
        out = self.cmd("resume", dict(job=first["job_id"], seq=first["seq"]))
        self.assertEqual(first["work_assignment"], out["work_assignment"])
        self.assertNotEqual(first["job_id"], out["job_id"])
        self.assertFalse(out["run"] or out.get("durable_launch") or out.get("grant"))
        self.assertEqual(self.cmd("durable-status")["actual_running_total"], 0)


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixture"]:
        payload = json.load(sys.stdin)
        assert payload["job"]["role"] == "inspection" and payload["grant"] is None
        with Path(payload["config"]).with_name("started").open("x") as marker:
            marker.write(payload["thread"])
        print(json.dumps({"findings":[]}))
    else:
        unittest.main(defaultTest=["LocalAssignment."+k for k in vars(LocalAssignment)
                                    if k.startswith("test_")], verbosity=2)

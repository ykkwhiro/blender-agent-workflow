"""Validate the five native registrations offline, including the CLI."""
import subprocess
import sys
import unittest
from pathlib import Path

import research_guard_rehearsal_test as rehearsal
from launcher.five_workers import configure, roster
from studio.api import data, jsonfile
from studio.dispatch import Queue
from studio.project import Project
from studio import work_routes

ROOT = Path(__file__).resolve().parents[1]
ACTORS = ROOT / "config/five-workers.json"


class FiveWorkers(unittest.TestCase):
    def setUp(self):
        self.case = fixture = rehearsal.ResearchGuard()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.project = fixture.project
        self.actors = jsonfile(ACTORS)

    def test_private_config_and_exact_stages(self):
        before = data(self.project.cfg)
        identity = self.project.identity
        cfg = configure(self.project.cfg, self.actors)
        self.assertEqual(data(self.project.cfg), before)
        self.assertEqual(Project(cfg).identity, identity)
        self.project.cfg.update(cfg)
        self.case.issue(1, "[高] Fixture", "Alignment")
        q = Queue(self.case.store)
        self.assertEqual(len(q.work_routes), 5)
        self.assertEqual(q.status()["ticket_progress"]["1"], dict(stage="research", status="waiting"))
        for key, role in (("issue", "inspection"), ("research", "research"), ("plan", "research"),
                          ("edit", "worker"), ("review", "review")):
            choice = dict(issue="1", role=role, task=key)
            actor = work_routes.choose(q, choice)["actor"]
            self.assertEqual(actor, self.actors[key])
        cfg["work_routes_v1"][self.actors["plan"]]["stages"] = ["edit"]
        self.assertIsNone(work_routes.choose(Queue(self.case.store), dict(issue="1",role="research",task="plan")))

    def test_same_actor_twice_rejected(self):
        with self.assertRaisesRegex(ValueError, "FIVE_DISTINCT_NATIVE_ACTORS"):
            roster(self.project.identity, self.actors | dict(plan=self.actors["research"]))

    def test_cli_leaves_input_and_existing_output_untouched(self):
        folder = self.case.path.parent
        source, out = folder / "source.json", folder / "prepared.json"
        before = data(self.project.cfg)
        source.write_bytes(before)
        cmd = [sys.executable, "-B", "-m", "launcher.five_workers", "--config", str(source),
               "--actors", str(ACTORS), "--output", str(out)]
        subprocess.run(cmd, cwd=ROOT, capture_output=True, check=True)
        expected = configure(self.project.cfg, self.actors)
        self.assertEqual(jsonfile(out), expected)
        self.assertEqual(out.stat().st_mode & 0o077, 0)
        self.assertNotEqual(subprocess.run(cmd, cwd=ROOT, capture_output=True).returncode, 0)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(jsonfile(out), expected)


if __name__ == "__main__":
    unittest.main()

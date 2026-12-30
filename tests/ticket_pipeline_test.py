"""Exercise ordinary native ticks against a temporary component ticket store."""
import unittest
from unittest.mock import Mock

import research_guard_rehearsal_test as rehearsal
from studio.dispatch import Queue
from studio.work_routes import formats


class TicketPipeline(unittest.TestCase):
    def setUp(self):
        fixture = rehearsal.ResearchGuard()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.call, self.store = fixture.call, fixture.store
        self.routes = {
            actor: dict(mode="native", thread=actor, role=role, enabled=True,
                        project=fixture.project.identity, **formats(role))
            for actor, role in (("a", "research"), ("b", "research"), ("c", "worker"))
        }
        fixture.project.cfg.update(research_intake_v1=True, work_routes_v1=self.routes)
        fixture.issue(1, "[高] Alignment", "Left edge offset")

    def start(self, actor):
        claim = self.call("tick")
        self.assertEqual(claim["work_assignment"]["actor"], actor)
        who = dict(job=claim["job_id"], thread=actor)
        return who, self.call("start", **who)

    def research(self, actor, verdict):
        who, started = self.start(actor)
        self.assertIsNone(started["grant"])
        job = started["job"]
        self.assertFalse(job["allow_edit"])
        self.assertCountEqual(job["finish_schema"]["properties"]["verdict"]["enum"], [verdict, "hold"])
        c = job["research_contract"]
        evidence = dict(sha256=c["sha256"], complete=True, consulted_issues=c["required"],
                        cited_issues=[], title_only_issues=[], asset_sha256=[],
                        prior_plan_sha256=c["prior_plan_sha256"])
        return job, who | dict(reference="Front view", reason="Offset confirmed", research_evidence=evidence)

    def test_tick_requires_study_then_independent_plan_before_editing(self):
        plan = dict(verdict="ready", method="Move left edge", acceptance="Edges aligned",
                    scope=["left"], operation_types=["mesh_vertex"])
        _, study = self.research("a", "studied")
        self.assertTrue(Queue(self.store).rows["1"]["study_only"])
        with self.assertRaisesRegex(ValueError, "STUDY_ONLY"):
            self.call("finish", **study, **plan)
        with self.assertRaisesRegex(ValueError, "RESEARCH_DECLARATION_REQUIRED"):
            self.call("finish", **(study | dict(research_evidence={})), verdict="studied")
        self.assertEqual(self.call("finish", **study, verdict="studied")["state"], "discovered")

        self.routes["b"]["enabled"] = False
        waiting = self.call("tick")
        self.assertFalse(waiting["launch"])
        self.assertEqual(waiting["queue"][0]["task"], "plan")
        self.routes["b"]["enabled"] = True
        job, decision = self.research("b", "ready")
        self.assertEqual(job["study"], dict(reference=study["reference"], findings=study["reason"]))
        self.assertEqual(self.call("finish", **decision, **plan)["state"], "ready")

        self.store.delta = Mock()  # Only the Blender preflight is external to the rehearsal.
        _, implementation = self.start("c")
        self.assertTrue(implementation["grant"])
        self.assertTrue(implementation["job"]["allow_edit"])
        self.assertEqual(implementation["job"]["plan"]["method"], plan["method"])

    def test_ticket_change_requires_new_study(self):
        _, study = self.research("a", "studied")
        self.call("finish", **study, verdict="studied")
        issue = self.store.state["issues"]["1"]
        issue["body"] = issue["body"].replace("Left edge", "Right edge")
        self.store.save()
        job, revised = self.research("a", "studied")
        self.assertNotIn("study", job)
        self.assertEqual(job["input_data"]["problem"], "Right edge offset")
        self.assertNotEqual(study["research_evidence"]["sha256"], revised["research_evidence"]["sha256"])


if __name__ == "__main__":
    unittest.main()

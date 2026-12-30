"""Offline checks for the public ticket view and stage selection."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

import research_guard_rehearsal_test as rehearsal
from studio import tickets
from studio.dispatch import Queue


class Tickets(unittest.TestCase):
    def test_four_stages_and_internal_work(self):
        self.assertEqual(tickets.WORK_STAGES, ("issue", "research", "plan", "edit"))
        options = [dict(role="inspection"), dict(role="research"),
                   dict(role="research", task="plan"), dict(role="worker")]
        self.assertEqual(tuple(map(tickets.stage, options)), tickets.WORK_STAGES)
        for row in (dict(role="screen"), dict(role="review"), dict(role="worker", planning=True)):
            self.assertIsNone(tickets.stage(row))
            self.assertIsNone(tickets.assigned_stage(row))

    def test_real_queue_without_inspection_inputs(self):
        fixture = rehearsal.ResearchGuard()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.issue(1, "[高] Fixture", "private problem")
        fixture.project.cfg["research_intake_v1"] = True
        q = Queue(fixture.store)
        inspection, = q.inspections.values()
        self.assertEqual(tickets.describe(q), {
            "1": {"stage": "research", "status": "waiting"},
            inspection["issue"]: {"stage": "issue", "status": "blocked"},
        })

    def test_revalidated_options_take_precedence_over_old_studies_and_plans(self):
        row = dict(state="discovered", role="research", study={"reference": "private"})
        q = SimpleNamespace(
            issues={n: dict(state="open") for n in "12345"},
            rows={"1": row, "2": row, "3": dict(state="ready"),
                  "4": dict(row, state="running", thread="private"),
                  "5": dict(role="research", state="assigned", study_only=True)},
            options=[dict(issue="1", role="research", task="plan"),
                     dict(issue="2", role="research"), dict(issue="3", role="research")],
            blocked={}, inspections={}, pending_promotion=None, outbox_hidden=set())
        before = deepcopy(q)
        self.assertEqual(tickets.describe(q), {
            "1": dict(stage="plan", status="waiting"),
            "2": dict(stage="research", status="waiting"),
            "3": dict(stage="research", status="waiting"),
            "4": dict(stage="plan", status="running"),
            "5": dict(stage="research", status="assigned"),
        })
        self.assertEqual(q, before)

    def test_status_is_separate_and_unpublished_work_is_hidden(self):
        q = SimpleNamespace(
            issues={n: dict(state="open") for n in "1234567"},
            rows={"1": dict(state="held", role="worker"), "2": dict(state="reviewed"),
                  "3": dict(state="ready"), "4": dict(state="review_wait"),
                  "5": dict(state="reviewed"), "6": dict(state="ready")},
            options=[dict(issue="4", role="review"), dict(issue="6", role="worker")],
            blocked={"3": "reservation_conflict"}, outbox_hidden={"7"},
            pending_promotion=dict(issue="5", candidate="new"),
            inspections={"x": dict(issue="inspection:x", state="complete", basis="old"),
                         "y": dict(issue="inspection:y", state="waiting", basis="new")})
        self.assertEqual(tickets.describe(q), {
            "1": dict(stage="edit", status="held"),
            "2": dict(stage=None, status="completed"),
            "3": dict(stage="edit", status="blocked"),
            "4": dict(stage=None, status="review"),
            "5": dict(stage=None, status="blocked"),
            "6": dict(stage="edit", status="waiting"),
            "inspection:x": dict(stage="issue", status="completed"),
        })


if __name__ == "__main__":
    unittest.main()

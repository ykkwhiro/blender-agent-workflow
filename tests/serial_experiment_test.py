"""A ticket-driven experiment: no granular reservation competition."""
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

import ticket_pipeline_test as pipeline
from studio.dispatch import Queue
from studio.scheduler import admit, max_effective


class SerialExperiment(unittest.TestCase):
    def setUp(self):
        pipeline.TicketPipeline.setUp(self)

    def add_second(self):
        row = deepcopy(self.store.state["issues"]["1"])
        row.update(number=2, title="[中] Other task", notes=[], comments=0,
                   body=row["body"].replace("Left edge offset", "Right edge offset"))
        self.store.state["issues"]["2"] = row
        self.store.save()

    def assert_busy(self, job):
        q = Queue(self.store)
        self.assertEqual(set(q.active_rows), {job})
        self.assertEqual(q.eligible, [])
        seq = q.board["seq"]
        self.assertFalse(self.call("tick")["launch"])
        self.assertEqual(Queue(self.store).board["seq"], seq)

    def test_assigned_and_running_are_serial_even_with_capacity_for_more(self):
        self.add_second()
        claimed = self.call("tick")
        job = claimed["job_id"]
        self.assertEqual(max_effective(self.store.project), 1)
        self.assert_busy(job)
        actor = claimed["work_assignment"]["actor"]
        self.call("start", job=job, thread=actor)
        self.assert_busy(job)
        self.call("finish", job=job, thread=actor, verdict="hold",
                  reason="Fixture evidence insufficient")
        next_claim = self.call("tick")
        self.assertEqual(next_claim["issue"], "2")
        self.assert_busy(next_claim["job_id"])

    def test_edit_grant_is_identity_not_a_resource_lock(self):
        _, study = pipeline.TicketPipeline.research(self, "a", "studied")
        self.call("finish", **study, verdict="studied")
        _, decision = pipeline.TicketPipeline.research(self, "b", "ready")
        self.call("finish", **decision, verdict="ready", method="Move left",
                  acceptance="Edges aligned", scope=["left"], operation_types=["mesh_vertex"])
        self.store.delta = Mock()
        who, start = pipeline.TicketPipeline.start(self, "c")
        job = who["job"]
        self.add_second()
        q = Queue(self.store)
        self.assertEqual(q.reserved, {"serial:ticket": "1"})
        self.assertNotIn("point:", str(q.reserved))
        self.assert_busy(job)
        with self.assertRaisesRegex(ValueError, "STALE_GRANT"):
            self.call("fail", **who, grant="bad", reason="not owner")
        self.assert_busy(job)
        self.call("fail", **who, grant=start["grant"], reason="fixture failure")
        self.assertEqual(Queue(self.store).reserved, {})
        self.assertEqual(self.call("tick")["issue"], "2")
        self.assertEqual(Queue(self.store).basis, q.basis)

    def start(self, actor):
        return pipeline.TicketPipeline.start(self, actor)

    def ready_on_new_model(self):
        _, study = pipeline.TicketPipeline.research(self, "a", "studied")
        self.call("finish", **study, verdict="studied")
        _, decision = pipeline.TicketPipeline.research(self, "b", "ready")
        self.call("finish", **decision, verdict="ready", method="Move left",
                  acceptance="Edges aligned", scope=["left"], operation_types=["mesh_vertex"])
        before = Queue(self.store)
        old = deepcopy(before.rows["1"])
        # Simulate an intervening approved model update, not a Blender
        # edit/quality approval in this neutral dispatcher fixture.
        new = dict(commit="b"*40, branch=self.store.project.branch("c"*32),
                   model_sha256="d"*64)
        self.store.state["board"]["basis"] = new
        self.store.save()
        self.store.delta = Mock()
        self.assertEqual(Queue(self.store).rows["1"]["state"], "ready")
        self.assertEqual(Queue(self.store).eligible[0]["role"], "worker")
        return old, new

    def test_model_update_keeps_ready_and_starts_on_current_basis(self):
        old, new = self.ready_on_new_model()
        who, start = pipeline.TicketPipeline.start(self, "c")
        self.assertTrue(start["grant"])
        self.assertEqual(start["job"]["base"], new["commit"])
        self.assertEqual(start["job"]["model_sha256"], new["model_sha256"])
        self.assertEqual(start["job"]["plan"], old["plan"])
        self.assertEqual(Queue(self.store).rows["1"]["basis"], new)

    def test_explicit_ready_selection_after_model_update(self):
        old, new = self.ready_on_new_model()
        q = Queue(self.store)
        claimed = self.call("claim-ready",issue="1",expected_seq=q.board["seq"],
                            expected_head=q.board["heads"]["1"],reason="fixture")
        self.assertEqual(claimed["job"]["base"],new["commit"])
        self.assertEqual(claimed["job"]["plan"],old["plan"])
        start = self.call("start",job=claimed["job_id"],thread="c")
        self.assertTrue(start["grant"])

    def test_direct_plan_basis_is_only_provenance(self):
        from studio.direct_worker import ready_valid
        with patch("studio.direct_worker.start_valid",return_value=True):
            self.assertTrue(ready_valid(object(),{"planning_basis":"old","basis":"new"}))
        with patch("studio.direct_worker.start_valid",return_value=False):
            self.assertFalse(ready_valid(object(),{"planning_basis":"old","basis":"new"}))

    def test_old_parallel_state_cannot_be_silently_admitted(self):
        active = [{"role": "research"}, {"role": "worker"}]
        with self.assertRaisesRegex(ValueError, "SERIAL_DRAIN_REQUIRED"):
            admit(self.store.project, [], active, 0)


if __name__ == "__main__":
    unittest.main()

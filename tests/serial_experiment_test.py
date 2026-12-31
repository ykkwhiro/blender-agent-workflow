"""A ticket-driven experiment: no granular reservation competition."""
from copy import deepcopy
import unittest
from unittest.mock import Mock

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

    def test_old_parallel_state_cannot_be_silently_admitted(self):
        active = [{"role": "research"}, {"role": "worker"}]
        with self.assertRaisesRegex(ValueError, "SERIAL_DRAIN_REQUIRED"):
            admit(self.store.project, [], active, 0)


if __name__ == "__main__":
    unittest.main()

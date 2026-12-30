"""Two offline ticket resolutions, each requiring a separate review approval."""
import unittest
from copy import deepcopy
from datetime import UTC, datetime
from unittest.mock import Mock, patch

import ticket_pipeline_test as pipeline
from work_cycle_queue_test import Session
from launcher.event_host import EventHost
from studio import completion, work_routes
from studio.api import data, sha
from studio.dispatch import Queue


class TicketResolution(unittest.TestCase):
    def setUp(self):
        self.flow = flow = pipeline.TicketPipeline()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        self.store = store = flow.store
        project = store.project
        flow.routes["d"] = dict(mode="native", thread="d", role="review", enabled=True,
                                project=project.identity, **work_routes.formats("review"))
        # Simulate Blender storage and rendering, leaving the queue, grants and receipts real.
        store.delta = Mock()
        store.store_patch = lambda base, scope, change: sha(data(change))
        store.stage_component = lambda base, row, job: dict(commit=sha(job.encode())[:40],
            model_sha256=sha(job.encode()), branch=project.branch(job))
        store.verify_candidate = lambda c, b: store.model.proposed(c, b, c["branch"][-32:])
        store.quality_capture = lambda job, b, c: dict(job=job, basis=b, candidate=c)
        policy = dict(native_roles=["research","worker","review"], durable_actors=[],
                      max_steps=8, allow_review_pass=False)
        self.host = EventHost(Session(store), project.identity, policy, store.path.parent/"journal",
                              defer_refill=True)
        self.addCleanup(self.host.close)
        self.approved = set()

    def finish(self, job, thread, **payload):
        snapshot = Queue(self.store)
        issue = snapshot.active_rows[job]["issue"]
        terminal = completion.native_contract(snapshot, job)
        self.assertEqual(terminal["thread"], thread)
        terminal.update(turn="turn-"+job, operation="finish", outcome="completed", payload=payload,
                        provider_evidence=sha(data(payload)), observed_at=datetime.now(UTC).isoformat())
        terminal["provider_receipt"] = completion.native_receipt(terminal)
        body = dict(kind="native", terminal=terminal)

        def poll():
            return self.host.poll_once(lambda _: body, approve_review=lambda key, digest:
                                       (key["job"], digest) in self.approved)["completed"]

        if terminal["role"]=="review":
            self.assertFalse(poll())
            q = Queue(self.store)
            self.assertEqual(q.active_rows[job]["state"], "running")
            self.assertEqual(q.basis["commit"], payload["base"])
            self.approved.add((job, sha(data(body))))
        done, = poll()
        self.assertTrue(done["completion_confirmed"])
        return Queue(self.store).rows[issue]["state"]

    @patch("studio.quality.check", new=lambda project, receipt, *args: sha(data(receipt)))
    def test_each_edit_waits_for_its_own_independent_review(self):
        store, flow = self.store, self.flow
        second = deepcopy(store.state["issues"]["1"])
        second.update(number=2, title="[高] Second alignment")
        for n in ("1", "2"):
            if n=="2":
                store.state["issues"][n] = second
                store.save()
            base = Queue(store).basis
            job, study = flow.research("a", "studied")
            self.assertEqual((job["issue"], job["base"]), (n, base["commit"]))
            self.assertEqual(self.finish(**study, verdict="studied"), "discovered")
            _, plan = flow.research("b", "ready")
            self.assertEqual(self.finish(**plan, verdict="ready", method="Shift", acceptance="Aligned",
                                         scope=["left"], operation_types=["mesh_vertex"]), "ready")
            who, edit = flow.start("c")
            self.assertEqual(self.finish(**who, grant=edit["grant"], base=base["commit"],
                                         patch=dict(issue=n), result="Shifted", evidence="Measured"),
                             "review_wait")
            self.assertEqual(Queue(store).basis, base)
            reviewer, start = flow.start("d")
            job = start["job"]
            self.assertEqual(self.finish(**reviewer, verdict="pass", result="Verified",
                base=job["base"], candidate=job["candidate"], quality_receipt_sha256=job["quality_receipt_sha256"]),
                "reviewed")
            self.assertEqual(Queue(store).basis, job["candidate"])
        self.assertEqual(Queue(store).archived, {"1","2"})
        self.assertEqual(len(self.approved), 2)


if __name__=="__main__":
    unittest.main()

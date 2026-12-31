"""Offline native WorkCycle with the real ticket, journal and staged input files."""
import json
import unittest
from datetime import UTC, datetime
from unittest.mock import Mock, patch

import ticket_pipeline_test as pipeline
from work_cycle_queue_test import Session
from launcher.event_host import EventHost
from launcher.work_cycle import WorkCycle
from launcher.ticket_context import result, ticket_context
from studio.api import data, sha
from studio.basis import ModelBasis
from studio.completion import native_receipt
from studio.dispatch import Queue
from studio.issue_store import initial


class TicketCycle(unittest.TestCase):
    def setUp(self):
        pipeline.TicketPipeline.setUp(self)
        root = self.store.path.parent
        project = self.store.project
        # Bind a local seed so cold_handoff can verify and stage the real bytes.
        model = b"BLENDER fixture"
        (root / project.model["seed_file"]).write_bytes(model)
        project.model["seed"]["model_sha256"] = sha(model)
        self.store.model = ModelBasis(project)
        self.store.state["board"] = initial(project)
        self.store.save()
        for route in self.routes.values():
            route["project"] = project.identity

        self.port = Mock(spec=["authorize", "never_dispatched", "inventory",
                                        "workspace", "dispatch_once", "ticket_stages"])
        self.port.ticket_stages = {"a": ["research"], "b": ["plan"], "c": ["edit"]}
        self.port.open_fresh_context = lambda project, actor, job: dict(job=job, fresh=True, context_id="ctx-" + job)
        self.port.authorize.return_value = True
        self.port.never_dispatched.return_value = True
        self.port.workspace.return_value = root, 0
        self.actors = []
        self.port.inventory.side_effect = lambda: dict(project=project.identity, coverage="complete",
                observed_at=datetime.now(UTC).isoformat(), actors=self.actors)
        self.port.dispatch_once.side_effect = self.send
        policy = dict(native_roles=["research", "worker"], durable_actors=[], max_steps=8, allow_review_pass=False)
        self.host = EventHost(Session(self.store), project.identity, policy, root / "journal", defer_refill=True)
        self.addCleanup(self.host.close)
        self.cycle = c = WorkCycle(port=self.port, host=self.host)

    def send(self, contract, route, folder, start, packet, *, context_id=None):
        self.assertEqual(context_id, "ctx-" + contract["job"])
        self.assertEqual(ticket_context(start["job"]), packet)
        self.assertEqual(json.loads((folder / "context.json").read_text()), packet["context"])
        self.actors.append(dict(job=contract["job"], thread=contract["thread"],
                                role=contract["role"], state="running"))
        return dict(contract=contract, turn="turn-" + contract["job"], context_id=context_id)

    def drain(self, actor, task):
        batch = self.cycle.drain()
        self.assertFalse(batch["waiting"])
        self.assertEqual(list(batch["dispatch"].values()), ["dispatch_acknowledged"])
        contract, route, _, start, packet = self.port.dispatch_once.call_args.args
        self.assertEqual(route["actor"], actor)
        self.assertEqual(packet["context"]["task"], task)
        self.assertEqual(packet["context"]["allow_edit"], task == "edit")
        return contract, start, packet

    def finish(self, contract, start, packet, **answer):
        action, body = result(start, packet, dict(reference="Front view", reason="Offset confirmed",
            research_evidence=dict(complete=True, consulted_issues=["1"], cited_issues=[], title_only_issues=[]),
            **answer))
        self.actors.clear()
        return self.call(action, job=contract["job"], thread=contract["thread"], **body)

    def test_ticket_only_handoff_from_research_to_plan_to_edit(self):
        study = self.drain("a", "research")
        self.assertFalse(study[2]["context"]["scope"])
        self.assertNotIn("method", study[2]["context"])
        self.finish(*study, verdict="studied")
        plan = self.drain("b", "plan")
        self.assertEqual(plan[2]["context"]["study"], dict(reference="Front view", findings="Offset confirmed"))
        self.finish(*plan, verdict="ready", method="Move left edge", acceptance="Edges aligned",
                    scope=["left"], operation_types=["mesh_vertex"])
        self.store.delta = Mock()  # Blender preflight.
        _, _, packet = self.drain("c", "edit")
        self.assertEqual(packet["context"]["method"], "Move left edge")
        self.assertEqual(packet["context"]["scope"], ["left"])

    def test_same_researcher_pulls_again_only_after_confirmed_completion(self):
        issues = self.store.state["issues"]
        issues["2"] = dict(issues["1"], number=2, title="[中] Fit", notes=[],
                           body=issues["1"]["body"].replace("Left edge", "Right edge"))
        self.store.save()
        self.port.ticket_stages = {"a": ["research"]}
        self.port.source = "replay"
        self.port.signals = Mock(return_value=None)
        self.port.allow_notice = Mock(return_value=False)
        self.port.changes = Mock(side_effect=[(str(i), 0) for i in range(5)])
        host = self.cycle.host
        host.db.execute("CREATE TABLE IF NOT EXISTS reports(project TEXT PRIMARY KEY, state TEXT)")

        def completed(key):
            contract, route, _, start, packet = self.port.dispatch_once.call_args.args
            self.assertEqual(key["job"], contract["job"])
            self.assertEqual(route["actor"], "a")
            self.assertEqual(packet["context"]["task"], "research")
            action, body = result(start, packet, dict(verdict="studied", reference="Front view",
                reason="Measured " + key["issue"], research_evidence=dict(complete=True,
                    consulted_issues=[key["issue"]], cited_issues=[], title_only_issues=[])))
            terminal = contract | dict(turn="turn-" + key["job"], outcome="completed",
                    operation=action, payload=body, observed_at=datetime.now(UTC).isoformat(),
                    provider_evidence=sha(data([key, body])))
            terminal["provider_receipt"] = native_receipt(terminal)
            self.actors.clear()
            return dict(kind="native", terminal=terminal)

        self.port.read_result = Mock(return_value=None)
        loop = self.cycle.run(lambda seconds: False)
        first = next(loop)
        first_job, = first["dispatch"]
        self.assertFalse(next(loop)["dispatch"])
        self.assertEqual(host.session.actions, ["tick", "start"])

        self.port.read_result.side_effect = completed
        second = next(loop)
        second_job, = second["dispatch"]
        self.assertNotEqual(first_job, second_job)
        self.assertEqual(host.session.actions, ["tick", "start", "finish", "tick", "start"])
        done = next(loop)
        for batch in (second, done):
            receipt, = batch["completed"]
            self.assertTrue(receipt["completion_confirmed"] and receipt["released"])
        self.assertFalse(done["dispatch"])
        idle = next(loop)
        self.assertFalse(idle["dispatch"] or idle["completed"])
        self.assertEqual(idle["waiting"], {"stage:plan": "waiting_for_stage_worker"})
        self.assertEqual(host.session.actions, ["tick", "start", "finish"] * 2)

        q, _ = host.snapshot()
        self.assertFalse(q.active_rows)
        self.assertEqual([q.rows[n]["job"] for n in ("1", "2")], [first_job, second_job])
        self.assertEqual([q.rows[n]["study"]["findings"] for n in ("1", "2")], ["Measured 1", "Measured 2"])
        self.assertEqual({o["issue"]: o["task"] for o in q.options}, {"1": "plan", "2": "plan"})
        one, two = self.port.dispatch_once.call_args_list
        self.assertNotEqual(one.kwargs["context_id"], two.kwargs["context_id"])
        self.assertNotEqual(one.args[2], two.args[2])
        second_context = (two.args[2] / "context.json").read_text()
        self.assertIn("Right edge offset", second_context)
        self.assertNotIn("Left edge offset", second_context)
        self.assertNotIn("Measured 1", second_context)

    def test_reused_session_cannot_receive_the_next_ticket(self):
        study = self.drain("a", "research")
        first_id = self.port.dispatch_once.call_args.kwargs["context_id"]
        self.finish(*study, verdict="studied")
        self.port.open_fresh_context = lambda project, actor, job: dict(
            job=job, fresh=True, context_id=first_id)
        # Rebuilding the coordinator must not lose the persisted context binding.
        fresh = WorkCycle(port=self.port, host=self.cycle.host)
        batch = fresh.drain()
        self.assertEqual(list(batch["dispatch"].values()), ["fresh_context_unavailable"])
        self.assertEqual(self.port.dispatch_once.call_count, 1)
        self.assertEqual(self.cycle.host.session.actions, ["tick", "start", "tick"])

    def test_ticket_edit_during_selection_uses_current_contents(self):
        def edit_first(actor, refs):
            issue = self.store.state["issues"]["1"]
            issue["body"] = issue["body"].replace("Left edge", "Right edge")
            self.store.save()
            return "1"
        self.port.pick_ticket = edit_first
        batch = self.cycle.drain()
        self.assertEqual(len(batch["dispatch"]), 1)
        self.port.dispatch_once.assert_called_once()
        folder = self.port.dispatch_once.call_args.args[2]
        self.assertIn("Right edge offset", (folder/"context.json").read_text())

    def test_declined_ticket_does_not_create_a_reservation(self):
        self.port.pick_ticket = Mock(return_value=None)
        batch = self.cycle.drain()
        self.port.pick_ticket.assert_called_once_with("a", (dict(issue="1", stage="research"),))
        self.assertEqual(batch["waiting"], {"a": "worker_declined"})
        self.assertFalse(self.cycle.host.session.actions)

    def test_plan_scope_checked_at_admission_and_staging(self):
        self.finish(*self.drain("a", "research"), verdict="studied")
        host = self.cycle.host
        original = Queue.job
        def no_scope(q, row):
            return original(q, row) | {"allowed_scopes": []}

        self.port.never_dispatched.return_value = False
        with patch.object(Queue, "job", no_scope):
            batch = self.cycle.drain()
        offer, = host.pending()
        self.assertEqual(batch["dispatch"], {offer["job"]: "needs_input"})
        self.assertEqual(host.questions()[offer["job"]], ["scope"])

        self.assertEqual(host.admit(offer, never_dispatched=True)["status"], "ready")
        _, tip = host.snapshot()
        start = host.start_offer(offer, tip, lambda q: None)
        with patch.object(Queue, "job", no_scope):
            staged = host.stage_ticket(start, self.store.path.parent, reserve_bytes=0)
        self.assertEqual(staged["fields"], ["scope"])
        self.assertTrue(staged["awaiting_terminal"])
        self.assertEqual(self.port.dispatch_once.call_count, 1)


if __name__ == "__main__":
    unittest.main()

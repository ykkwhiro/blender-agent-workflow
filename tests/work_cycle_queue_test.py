"""Offline queue and journal, simulated Work transport, no project data."""
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from dispatch_drill import fixture
from rehearsal_store import Rehearsal
from launcher.event_host import EventHost
from launcher.work_cycle import WorkCycle
from studio import tickets, work_routes
from studio.api import data, need, sha
from studio.dispatch import Queue
from studio.issue_store import initial
from studio.project import Project, load


class Session:
    live = True
    research_only = False

    def __init__(self, store):
        self.store = store
        self.actions = []

    def snapshot(self, expected=None):
        q = Queue(self.store)
        tip = (q.project.identity, q.rev, q.board["seq"], sha(data(q.board)), sha(data(q.project.cfg)))
        need(expected is None or tip == expected, "STALE")
        return q, tip

    def last_tip(self, project):
        return self.snapshot()[1]

    def _one(self, action, body, *, expected, precheck, **kwargs):
        q, _ = self.snapshot(expected)
        precheck(q)
        self.actions.append(action)
        return q.handle(action, body)


class WorkQueue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        cfg = load().cfg
        cfg["model"]["root"] = str(root)
        cfg["work_routes_v1"] = {
            name: dict(mode="native", thread=name, project=Project(cfg).identity,
                       enabled=True, role="research", **work_routes.formats("research"))
            for name in ("r1", "r2")}
        self.project = Project(cfg)
        path = root / "state.json"
        path.write_bytes(data(dict(board=initial(self.project),
                                   issues={str(i): fixture(i) for i in range(1, 5)})))
        self.session = Session(Rehearsal(path, self.project))
        self.port = Mock(spec=["authorize","never_dispatched","inventory","dispatch_once",
                                        "workspace","read_result","changes"])
        self.port.open_fresh_context = lambda project, actor, job: dict(job=job, fresh=True, context_id="ctx-" + job)
        self.port.authorize.return_value = True
        self.port.never_dispatched.return_value = True
        self.port.workspace.return_value = root, 0
        self.port.read_result.return_value = None
        self.port.changes.return_value = ("same", 0)
        self.actors = []
        self.port.inventory.side_effect = self.inventory
        self.port.dispatch_once.side_effect = self.dispatch
        policy = dict(native_roles=["research","worker"],durable_actors=[],max_steps=8,allow_review_pass=False)
        self.host = EventHost(self.session, self.project.identity, policy, root/"journal",
                                       defer_refill=True)
        self.addCleanup(self.host.close)
        self.cycle = c = WorkCycle(port=self.port, host=self.host)
        self.host.admit = Mock(return_value={"status":"ready"})
        self.host.stage_ticket = Mock(return_value={"status":"ready","folder":root})
        c.report = Mock(return_value={})
        c.retry = Mock(return_value=None)

    def inventory(self, **overrides):
        return dict(project=self.project.identity, coverage="complete",
                    observed_at=datetime.now(UTC).isoformat(), actors=self.actors) | overrides

    def dispatch(self, contract, route, folder, start, packet, *, context_id):
        self.session.actions.append("send")
        self.actors.append(dict(job=contract["job"],thread=contract["thread"],
                                role=contract["role"],state="running"))
        return dict(contract=contract,turn="turn-"+contract["job"],context_id=context_id)

    def once(self):
        return next(self.cycle.run(lambda seconds: True))

    def claim(self):
        q,tip = self.host.snapshot()
        return self.host.refill_once(q,tip)["assigned_job"]

    def test_drain_before_refill_and_fill_both_slots(self):
        first = self.claim()
        self.session.actions.clear()
        result = self.once()
        self.assertEqual(list(result["dispatch"])[0],first)
        self.assertEqual(self.session.actions,["start","send","tick","start","send"])
        self.assertFalse(result["waiting"])
        self.once()
        self.assertEqual(self.port.dispatch_once.call_count,2)

    def test_blocked_offer_does_not_collect_reservations(self):
        self.port.authorize.return_value = False
        for _ in range(3):
            result = self.once()
            self.assertEqual(list(result["waiting"].values()),["not_authorized"])
        self.assertEqual(self.session.actions,["tick"])
        self.cycle.retry.assert_not_called()
        self.port.authorize.return_value = True
        self.once()
        self.assertEqual(len(self.actors),2)

    def test_ambiguous_delivery_stays_reserved_across_polls(self):
        self.port.dispatch_once.side_effect = TimeoutError
        first = self.once()
        job, = first["dispatch"]
        self.assertEqual(first["dispatch"][job],"delivery_unknown")
        for _ in range(3):
            self.assertIn(job,self.once()["waiting"])
        self.assertEqual(self.session.actions,["tick","start"])
        self.port.dispatch_once.assert_called_once()
        self.assertEqual(self.host.snapshot()[0].active_rows[job]["state"],"running")

    def test_starting_then_confirmed(self):
        def slow(*args, **kw):
            receipt = self.dispatch(*args, **kw)
            self.actors[-1]["state"] = "starting"
            return receipt
        self.port.dispatch_once.side_effect = slow
        self.once()
        self.once()
        self.assertEqual(len(self.actors),1)
        self.assertEqual(self.cycle.launch_window(self.host.snapshot()[0]),({"worker"},None))
        self.actors[0]["state"] = "running"
        self.once()
        self.assertEqual(len(self.actors),2)

    def test_incomplete_or_paused_inventory_never_creates_work(self):
        old = (datetime.now(UTC)-timedelta(hours=1)).isoformat()
        for item in (None, self.inventory(coverage="partial"), self.inventory(observed_at=old),
                     self.inventory(mode="quota_wait",mode_reason="limit"), self.inventory(project="other"),
                     self.inventory(actors=[dict(job="orphan",state="starting",role="research")])):
            self.port.inventory.side_effect = lambda: item
            self.assertIn("inventory",self.once()["waiting"])
        self.port.inventory.side_effect = ConnectionError
        self.assertIn("inventory",self.once()["waiting"])
        self.assertFalse(self.session.actions)

    def test_unchanged_rechecks_and_obeys_backoff(self):
        self.port.authorize.return_value = False
        self.port.changes.side_effect = [("same",0),("same",0),("same",60),("same",0),("same",0)]
        loop = self.cycle.run(lambda seconds: False)
        with patch("launcher.work_cycle.monotonic") as clock:
            clock.return_value = 0
            self.assertTrue(next(loop)["waiting"])
            clock.return_value = 29
            self.assertEqual(next(loop)["skipped"],"unchanged")
            clock.return_value = 31
            self.assertEqual(next(loop)["skipped"],"backoff")
            self.port.authorize.return_value = True
            clock.return_value = 91
            self.assertEqual(len(next(loop)["dispatch"]),2)
            self.assertEqual(next(loop)["skipped"],"unchanged")

    def test_fenced_failure_stops_before_send(self):
        with patch("studio.completion.reserve_next", return_value=dict(reconcile=True,reason="uncertain")):
            self.assertTrue(self.once()["reconcile"])
        with self.assertRaisesRegex(ValueError,"HOST_RECONCILE_REQUIRED"):
            self.once()
        self.port.dispatch_once.assert_not_called()

    def test_terminal_without_callback_stays_visible(self):
        self.once()
        self.actors[0]["state"] = "succeeded"
        result = self.once()
        self.assertEqual(result["waiting"][self.actors[0]["job"]],"callback_wait")
        self.assertFalse(result["dispatch"])

    def test_only_selected_worker_and_ticket_can_start(self):
        self.port.ticket_stages = {"r1": ["plan"], "r2": ["research"]}
        q, _ = self.host.snapshot()
        selected = q.eligible[1]["issue"]
        self.port.pick_ticket = Mock(return_value=selected)
        self.once()
        actor, refs = self.port.pick_ticket.call_args.args
        self.assertEqual(actor, "r2")
        self.assertTrue(all(set(r) == {"issue", "stage"} and r["stage"] == "research" for r in refs))
        job, = self.host.snapshot()[0].active_rows.values()
        self.assertEqual((job["issue"], job["thread"]), (selected, "r2"))

    def test_missed_race_does_not_take_a_different_ticket(self):
        q, tip = self.host.snapshot()
        selection = tickets.Selection(q, q.eligible[0], q.work_routes[1])
        winner = self.claim()
        result = self.host.refill_once(q, tip, roles=["research"], selection=selection)
        self.assertEqual(result["reason"], "ticket_changed")
        self.host._clear()
        self.assertEqual(list(self.host.snapshot()[0].active_rows), [winner])

    def test_unrelated_update_and_priority_change_do_not_cancel_selection(self):
        q, tip = self.host.snapshot()
        selected = q.eligible[1]["issue"]
        selection = tickets.Selection(q, q.eligible[1], q.work_routes[1])
        other = q.eligible[0]["issue"]
        self.session.store.state["issues"][other]["body"] += "\nUnrelated update"
        self.session.store.state["issues"][selected]["title"] = "[低] VIEW_A updated selected"
        self.session.store.save()
        result = self.host.refill_once(q, tip, roles=["research"], selection=selection)
        self.assertTrue(result.get("assigned_job"), result)
        job, = self.host.snapshot()[0].active_rows.values()
        self.assertEqual(job["issue"], selected)
        self.assertEqual(job["work_route"], work_routes.binding(q.work_routes[1]))

    def test_priority_change_just_before_write_does_not_replace_ticket(self):
        q, tip = self.host.snapshot()
        selected = q.eligible[0]["issue"]
        other = q.eligible[1]["issue"]
        one = self.session._one
        def change_then_write(action, body, **kw):
            if action == "tick":
                self.session.store.state["issues"][selected]["title"] = "[低] VIEW_A selected"
                self.session.store.state["issues"][other]["title"] = "[高] VIEW_A other"
                self.session.store.save()
            return one(action, body, **kw)
        self.session._one = change_then_write
        result = self.host.refill_once(q, tip)
        self.assertTrue(result.get("assigned_job"), result)
        job, = self.host.snapshot()[0].active_rows.values()
        self.assertEqual(job["issue"], selected)

    def test_decline_timeout_or_bad_choice_never_falls_back(self):
        self.port.ticket_stages = {"r1": ["research"]}
        self.port.pick_ticket = Mock(side_effect=[TimeoutError, "not-listed", None])
        for _ in range(3):
            self.assertFalse(self.once()["dispatch"])
        self.assertFalse(self.session.actions)

    def test_stage_change_and_missing_context_prevent_start(self):
        self.port.open_fresh_context = None
        self.assertEqual(self.once()["waiting"]["inventory"], "fresh_context_unavailable")
        self.assertFalse(self.session.actions)
        self.port.open_fresh_context = Mock()
        job = self.claim()
        self.port.ticket_stages = {"r1": ["plan"], "r2": ["plan"]}
        self.assertEqual(self.once()["waiting"][job], "stage_changed")
        self.port.open_fresh_context.assert_not_called()
        self.assertEqual(self.session.actions, ["tick"])

    def test_runtime_and_ticket_queue_are_replaceable(self):
        runtime, queue = Mock(), Mock(return_value=None)
        runtime.launch_window.return_value = ({"worker"}, None)
        cycle = WorkCycle(host=self.host, port=self.port, runtime=runtime, queue_pull=queue)
        self.assertFalse(cycle.drain()["dispatch"])
        queue.assert_called_once()
        runtime.launch_window.assert_called_once()
        self.assertFalse(self.session.actions)

    def test_ordinary_event_host_preserves_automatic_poll(self):
        self.host.defer_refill = False
        self.assertEqual(len(self.host.poll_once(lambda key:None)["pending"]),1)

    def test_role_filter_cannot_expand_policy(self):
        q,tip = self.host.snapshot()
        self.assertIsNone(self.host.refill_once(q,tip,roles={"review","worker"}))
        self.assertFalse(self.session.actions)


if __name__ == "__main__":
    unittest.main()

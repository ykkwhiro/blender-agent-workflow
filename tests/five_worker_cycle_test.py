"""Native five-worker loop with offline transport, issue tracker and Blender."""
import json
import unittest
from copy import deepcopy
from dispatch_drill import ROOT
from datetime import UTC, datetime
from unittest.mock import Mock, patch

import ticket_cycle_test as cycle
from launcher.five_workers import roster
from launcher.ticket_context import result
from studio import completion
from studio.api import data, sha
from studio.dispatch import Queue


class FiveWorkerCycle(unittest.TestCase):
    def setUp(self):
        cycle.TicketCycle.setUp(self)
        store, project = self.store, self.store.project
        self.template = store.state["issues"].pop("1")
        self.seed = deepcopy(store.state["board"]["basis"])
        self.names = json.loads((ROOT / "config/five-workers.json").read_text())
        project.cfg["work_routes_v1"] = roster(project.identity, self.names)
        store.api = lambda path: dict(name=self.seed["branch"], commit={"sha": self.seed["commit"]})
        store.create_issue = self.create_issue
        store.state["history"] = {"0": deepcopy(store.state["board"])}
        store.save()
        Queue(store).handle("register-inspection", dict(basis=self.seed, perspective="overall",
            inputs=dict(version="fixture", assets=[], conditions="Front view")))
        store.delta = Mock()
        store.store_patch = lambda base, scope, change: sha(data(change))
        store.stage_component = self.candidate
        store.verify_candidate = lambda c, b: store.model.proposed(c, b, c["branch"][-32:])
        store.quality_capture = self.capture

        self.host.dispatch["native_roles"] = ["inspection", "research", "worker", "review"]
        self.host.db.execute("CREATE TABLE IF NOT EXISTS reports(project TEXT PRIMARY KEY, state TEXT)")
        self.port.ticket_stages = None  # The project roster owns stage assignments.
        self.port.source = "replay"
        self.port.signals = Mock(return_value=None)
        self.port.allow_notice = Mock(return_value=False)
        self.port.calibration = Mock(return_value=("a"*64, "Edges aligned"))
        self.port.read_result = self.read_result
        self.port.approved = Mock(return_value=False)
        self.results = {}
        self.order = []

    def create_issue(self, title, body):
        self.assertFalse(self.store.state["issues"])
        self.store.state["issues"]["1"] = dict(self.template, title=title, body=body)
        self.store.save()

    def candidate(self, base, row, job):
        raw = b"BLENDER edited " + job.encode()
        c = dict(commit=sha(job.encode())[:40], model_sha256=sha(raw), branch=self.store.project.branch(job))
        path = self.store.model.path(c)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(raw)
        return c

    def capture(self, job, base, candidate):
        path = self.store.path.parent / "review-evidence" / job / "preview"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"preview")
        image = dict(file=str(path), sha256=sha(path.read_bytes()))
        return dict(job=job, basis=base, candidate=candidate,
                    conditions=[dict(condition={"name": "front"}, images={"candidate": image})])

    def send(self, contract, route, folder, start, packet, *, context_id):
        self.assertEqual(context_id, "ctx-" + contract["job"])
        ctx = json.loads((folder / "context.json").read_text())
        self.assertEqual(packet["context"], ctx)
        self.assertEqual(ctx["allow_edit"], route["actor"] == self.names["edit"])
        self.order.append(route["actor"])
        self.actors.append(dict(job=contract["job"], thread=contract["thread"],
                                role=contract["role"], state="running"))
        operation, payload = result(start, packet, self.answer(ctx))
        turn = "turn-" + contract["job"]
        terminal = contract | dict(turn=turn, operation=operation, payload=payload,
                observed_at=datetime.now(UTC).isoformat(), outcome="completed",
                provider_evidence=sha(data([contract, payload])))
        terminal["provider_receipt"] = completion.native_receipt(terminal)
        self.results[contract["job"]] = dict(kind="native", terminal=terminal)
        return dict(contract=contract, turn=turn, context_id=context_id)

    def answer(self, ctx):
        if ctx.get("independent_review"):
            return dict(verdict="pass", result="Verified")
        if ctx["task"] == "inspection":
            return dict(findings=[dict(title="Alignment", priority="高",
                        problem="Left edge offset", reference="Front view")])
        self.assertEqual(ctx["problem"], "Left edge offset")
        if ctx["task"] == "edit":
            self.assertEqual(ctx["method"], "Shift left")
            return dict(result="Shifted", evidence="Measured", patch={"issue": "1"})
        evidence = dict(complete=True, consulted_issues=["1"], cited_issues=[], title_only_issues=[])
        study = dict(reference="Front view", reason="Measured offset", research_evidence=evidence)
        if ctx["task"] == "research":
            return dict(study, verdict="studied")
        self.assertEqual(ctx["study"]["findings"], "Measured offset")
        return dict(study, verdict="ready", acceptance="Edges aligned", method="Shift left",
                    scope=["left"], operation_types=["mesh_vertex"])

    def read_result(self, key):
        self.actors[:] = [row for row in self.actors if row["job"] != key["job"]]
        return self.results[key["job"]]

    @patch("studio.quality.check", new=lambda project, receipt, *args: sha(data(receipt)))
    @patch("studio.quality_report.compare", new=lambda row: {})
    @patch("studio.quality_report.calibrated", new=lambda *args: {"exceeded": []})
    def test_all_five_workers(self):
        loop = self.cycle.run(lambda _: False)
        states = []
        for _ in range(10):
            batch = next(loop)
            self.assertFalse(batch.get("reconcile"))
            states.extend(r["state"] for r in batch["completed"] if r["completion_confirmed"])
            if "operator_approval_required" in batch["waiting"].values():
                break
        self.assertEqual(self.order, [self.names[k] for k in ("issue", "research", "plan", "edit", "review")])
        self.assertEqual(states, ["publishing", "discovered", "ready", "review_wait"])
        self.assertEqual(len(self.results), 5)
        key, digest = self.port.approved.call_args.args
        review = self.results[key["job"]]
        self.assertEqual(batch["waiting"], {key["job"]: "operator_approval_required"})
        self.assertEqual(digest, sha(data(review)))
        q, _ = self.host.snapshot()
        self.assertEqual(q.basis, self.seed)
        self.assertEqual(q.active_rows[key["job"]]["state"], "running")
        self.assertEqual(set(q.issues), {"1"})

        self.port.approved.side_effect = lambda k, d: (k, d) == (key, digest)
        done, = next(loop)["completed"]
        self.assertTrue(done["completion_confirmed"] and done["released"])
        self.assertEqual(done["state"], "reviewed")
        q, _ = self.host.snapshot()
        self.assertEqual(q.basis, review["terminal"]["payload"]["candidate"])
        self.assertEqual(q.archived, {"1"})
        self.assertFalse(q.active_rows)
        self.assertFalse(next(loop)["dispatch"])


if __name__ == "__main__":
    unittest.main()

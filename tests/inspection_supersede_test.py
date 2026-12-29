"""Neutral Blender, real CLI, locked local REST double only."""
from copy import deepcopy
import json, secrets, shutil
import subprocess
import sys
import unittest
from types import SimpleNamespace

from receipt_repair_test import Repair
from dispatch_drill import fixture
from dispatch_delta import ROOT
from studio.api import data
from studio.inspection_flow import append_events, event_key, replacements, validate
from studio.issue_store import initial


class Supersede(Repair):
    def test_replayed_wait(self):
        self.pipeline(replay=True)

    def test_tick(self):
        self.pipeline(replay=False)

    def pipeline(self, replay):
        from datetime import datetime, UTC
        from studio.api import digest, sha
        from studio.issue_store import encode
        past = self.base
        old = new = event_key(past, "overall")
        while old <= new:
            self.base = dict(commit=secrets.token_hex(20),
                             branch=self.project.branch(secrets.token_hex(16)),
                             model_sha256=digest(self.root/"mat-worker.blend"))
            new = event_key(self.base, "overall")
        file = self.model.path(self.base)
        file.parent.mkdir(exist_ok=True)
        shutil.copyfile(self.root/"mat-worker.blend", file)
        db = self.db()
        db["refs"]["refs/heads/"+self.base["branch"]] = self.base["commit"]
        db["commits"][self.base["commit"]] = dict(tree="b"*40, parents=[past["commit"]])
        (self.root/"db").write_bytes(data(db))
        board = initial(self.project)
        code = ("import sys,json;from studio.issue_store import GitHub;from studio.project import load;"
                "g=GitHub(True,load(sys.argv[1]));g.authorize();g.commit(None,json.load(sys.stdin))")
        subprocess.run([sys.executable,"-c",code,str(self.config)],input=data(board),
                       env=self.env,cwd=ROOT,check=True)
        origin = self.tip()[0]
        if replay:
            pristine = deepcopy(board["inspection_events"][old])
            inspection = self.claim_role("inspection")
            old_actor = self.start_job(inspection, "prior-reader")
            failed = self.cmd("fail", old_actor | {"reason":"stopped"})
            self.assertEqual(failed["state"], "held")
            _, board = self.tip()
            board["inspection_events"][old] = pristine
            board.update(seq=board["seq"]+1, transition=secrets.token_hex(16))
            self.old_commit(board)

        # Install a neutral reviewed snapshot with linked owner transcripts.
        review = fixture(2)
        review["user"]["login"] = self.project.owner
        job = secrets.token_hex(16)
        receipt = dict(job=job,basis=past,candidate=self.base)
        record = dict(role="review", state="running", event="start", issue="2",
                      job=job, thread="reviewer", worker="artist", source="fixture",
                      basis=past, candidate=self.base, quality_receipt=receipt)
        for finish in (False, True):
            now = datetime.now(UTC).isoformat()
            board.update(seq=board["seq"]+1,transition=secrets.token_hex(16))
            record.update(at=now, seq=board["seq"])
            if not finish:
                board["active"][job] = dict(job=job,issue="2")
            else:
                board["active"].pop(job)
                record.update(state="reviewed", verdict="pass", event="finish",
                              reviewer="reviewer", released=True)
                board.update(basis=self.base,basis_updated_at=now)
                append_events(board,self.project,self.base)
            body = encode(record,self.project)
            review["comments"] += 1
            review["notes"].append(dict(id=2000000+review["comments"],issue_url="issues/2",
                                        user=review["user"],body=body))
            board["heads"]["2"] = sha(body.encode())
            board["pending"] = dict(issue="2",body=body)
            db = self.db()
            db["issues"]["2"] = review
            (self.root/"db").write_bytes(data(db))
            self.old_commit(board)
        current = self.claim_role("inspection")
        self.assertEqual(current["job"]["event"], new)
        actor = self.start_job(current, "current-reader")
        db = self.db()
        issue = fixture(1)
        issue["user"]["login"] = self.project.owner
        db["issues"]["1"] = issue
        (self.root / "db").write_bytes(data(db))
        screen = self.claim_role("screen")
        who = self.start_job(screen, "screen-case")
        self.cmd("finish", who | dict(comparison=screen["job"]["comparison"],
                                     verdict="different", target=None, reason="distinct"))
        self.research(self.claim_role("research"), "mat", "case")
        self.cmd("finish", actor | {"findings": []})
        ref, before = self.tip()
        events = before["inspection_events"]
        if replay:
            self.assertNotIn("supersede_on_tick", self.cmd("queue"))
            self.assertEqual(self.cmd("tick")["job"]["event"], old)
            return
        expected = {old: new}
        self.assertEqual(self.cmd("queue")["supersede_on_tick"], expected)
        self.assertEqual(self.tip(), (ref, before))
        self.cmd("claim-ready", dict(issue="1", expected_seq=before["seq"],
                 expected_head=before["heads"]["1"], reason="ready"), fail="NOT_WORKER_TURN")

        db = self.db()
        history = []
        tip = ref
        while tip:
            c = db["commits"][tip]
            row = json.loads(db["trees"][c["tree"]]["tree"][0]["content"])
            parent = next(iter(c["parents"]), None)
            history.append((tip, row, parent))
            tip = parent

        def plan(**kw):
            chain = kw.pop("chain",history)
            rows = deepcopy(events)
            rows[old].update(kw.pop("old", {}))
            rows[new].update(kw.pop("new", {}))
            q = SimpleNamespace(inspections=rows, board=before, basis=self.base,
                                project=self.project, active_rows={}, outbox_status={}, missing=None,
                                model=self.model, rev=ref, rows={}, reserved={}, issues=db["issues"],
                                store=SimpleNamespace(state_history=lambda _: iter(chain)))
            vars(q).update(kw)
            return replacements(q)[0]

        self.assertEqual(plan(), expected)
        for state in ("running", "publishing", "held", "complete", "assigned"):
            self.assertFalse(plan(old=dict(state=state)))
        for change in (dict(job=None), dict(seq=2), dict(reason="retry"), dict(thread=None),
                       dict(findings=[{"state":"posting"}]), dict(findings=[{"state":"created"}]),
                       dict(spec="changed"), dict(at=board["basis_updated_at"])):
            self.assertFalse(plan(old=change))
        for change in (dict(state="running"), dict(state="waiting"), dict(perspective="other"),
                       dict(spec="changed"), dict(job=""), dict(seq=0), dict(thread=None),
                       dict(basis=past), dict(findings=[{"state":"posting"}])):
            self.assertFalse(plan(new=change))
        self.assertFalse(plan(missing={"issue":"1"}))
        self.assertFalse(plan(outbox_status={"publishing":1}))

        self.assertFalse(plan(outbox_status={"posting":1}))
        self.assertFalse(plan(rows={"1":{"quality_pending":True}}))
        self.assertFalse(plan(chain=history[:-1]))
        # A syntactically valid empty finish with no claim/start is not evidence.
        sample = deepcopy(history)
        for _, snap, _ in sample[1:-3]:
            snap["inspection_events"][new] = deepcopy(history[-3][1]["inspection_events"][new])
        self.assertFalse(plan(chain=sample))
        for state in ("assigned", "running"):
            sample = deepcopy(history)
            for _, snap, _ in sample[1:-3]:
                if snap["inspection_events"][new]["state"] == state:
                    snap["inspection_events"][new] = deepcopy(history[-3][1]["inspection_events"][new])
            self.assertFalse(plan(chain=sample))
        self.assertFalse(plan(chain=history[:1]+history[2:]))
        for mutation in ("lost-origin", "gap", "prior-job", "prior-post", "review-missing",
                         "review-forged", "truncated", "active"):
            sample = deepcopy(history)
            parent = sample[-2][1]
            start = sample[-3][1]
            if mutation == "lost-origin": del sample[-1][1]["inspection_events"][old]
            if mutation == "gap": del parent["inspection_events"][old]
            if mutation == "prior-job": parent["inspection_events"][old].update(job="f"*32)
            if mutation == "prior-post": parent["inspection_events"][old]["findings"]=[dict(state="posting")]
            if mutation == "review-missing": start["pending"] = None
            if mutation == "review-forged": start["basis_updated_at"] = parent.get("basis_updated_at")
            if mutation == "active": parent["active"] = {}
            if mutation == "truncated":
                sample[-2] = (sample[-2][0],parent,None)
                sample.pop()
            self.assertFalse(plan(chain=sample),mutation)
        self.assertFalse(plan(active_rows={"busy": {}}))
        self.assertFalse(plan(reserved={"exclusive": "1"}))
        for mutation in ("actor", "job", "missing", "seq", "transition", "mixed", "basis", "posted"):
            sample = deepcopy(history)
            running = sample[1][1]
            row = running["inspection_events"][new]
            self.assertEqual(row["state"], "running")
            if mutation == "job": row["job"] = "f"*32
            if mutation == "actor": row["thread"] = "different-reader"
            if mutation == "seq": row["seq"] -= 1
            if mutation == "missing": del running["inspection_events"][new]
            if mutation == "transition": running["transition"] = before["transition"]
            if mutation == "mixed": running["outbox_prefer_claim"] = True
            if mutation == "basis": running["basis"] = past
            if mutation == "posted": row["findings"] = [dict(state="posting")]
            self.assertFalse(plan(chain=sample),mutation)

        # Each mutation uses its own copy of the local remote. A forged
        # completion must leave the old event claimable through the real CLI.
        for mutation in ("unrelated-head", "empty-forgery", "edit-after-finish"):
            fake = deepcopy(before)
            fake.update(seq=fake["seq"]+1, transition=secrets.token_hex(16))
            row = fake["inspection_events"][new]
            if mutation == "unrelated-head":
                row["findings"] = [dict(id="f"*64, state="created", issue="1")]
            if mutation == "empty-forgery":
                row.update(job="f"*32, thread="fiction", seq=fake["seq"])
            if mutation == "edit-after-finish":
                row["at"] = "2040-01-01T00:00:00+00:00"
            self.old_commit(fake)
            if fake.get("durable_runtime_v1") and mutation in ("unrelated-head","edit-after-finish"):
                # Durable owner/inspection receipt fences reject these
                # changed same-seq completion bytes before exposing queue.
                self.cmd("queue",fail="DURABLE_CALLBACK_RECEIPT")
                self.cmd("tick",fail="DURABLE_CALLBACK_RECEIPT")
            else:
                self.assertNotIn("supersede_on_tick", self.cmd("queue"))
                self.assertEqual(self.cmd("tick")["job"]["event"],old)
            (self.root/"db").write_bytes(data(db))
            # These are deliberately separate fixture branches. A real
            # long-lived producer correctly refuses their artificial rollback;
            # start a fresh simulation session for the next independent case.
            if getattr(self,"session",None):
                self.session.close();self.session=None

        # Hold a second writer at the same revision, then race its stale CAS.
        script = """
import sys
from studio.dispatch import Queue
from studio.project import load
from studio.issue_store import GitHub
q = Queue(GitHub(True, load(sys.argv[1])))
print(q.rev, flush=True)
input()
try:
    q.handle("tick", {})
except ValueError as exc:
    assert "WRITE_CONFLICT_OR_UNKNOWN" in str(exc), exc
else:
    raise AssertionError("stale writer advanced the ref")
"""
        with subprocess.Popen([sys.executable, "-c", script, str(self.config)], cwd=ROOT,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              env=self.env) as proc:
            try:
                self.assertEqual(proc.stdout.readline().strip(), ref)
                result = self.cmd("tick")
            finally:
                proc.communicate("\n", timeout=60)
            self.assertEqual(proc.returncode, 0)
        self.assertTrue(result["poll"] and not result["launch"] and not result["run"])
        self.assertEqual(result["superseded"], expected)
        _, after = self.tip()
        self.assertEqual(after["seq"], before["seq"] + 1)
        archived = after["inspection_events"][old]
        self.assertEqual(archived["superseded_by"], new)
        self.assertEqual(archived["state"], "held")
        self.assertEqual(archived["inception_commit"], origin)
        self.assertEqual(archived["inspection_commits"]["complete"],ref)
        for k in events[old].keys() - {"state"}:
            self.assertEqual(archived[k], events[old][k])
        for k in before.keys() - {"transition", "seq", "inspection_events"}:
            self.assertEqual(before[k], after[k])
        self.assertEqual(after["inspection_events"][new], events[new])
        for corrupt in ("receipt", "spec", "retry", "revision"):
            altered = deepcopy(after)
            if corrupt == "receipt":
                altered["inspection_events"][new]["thread"] = "someone-else"
            elif corrupt == "revision":
                altered["inspection_events"][old]["inspection_commits"]["assigned"] = ref
            elif corrupt == "spec":
                altered["inspection_events"][old]["inspection_spec"] = "0"*64
            else:
                altered["inspection_events"][old]["state"] = "waiting"
            with self.assertRaisesRegex(ValueError, "INSPECTION_SUPERSESSION"):
                validate(SimpleNamespace(board=altered, project=self.project, model=self.model))
        self.cmd("retry", dict(event=old, seq=after["seq"], sender_stopped=True,
                               reason="retry"), fail="INSPECTION_SUPERSEDED")
        self.assertEqual(self.cmd("queue")["next"]["role"], "worker")
        job = self.claim_role("worker")
        self.assertTrue(self.cmd("check", self.start_worker(job, "case"))["valid"])


if __name__ == "__main__":
    unittest.main(defaultTest=["Supersede.test_tick","Supersede.test_replayed_wait"], verbosity=2)

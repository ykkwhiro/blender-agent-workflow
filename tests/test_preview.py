import unittest
from types import SimpleNamespace
from studio.api import data, sha
from workflow.preview import preview, split
from workflow.transition import decode
from workflow.main import verify_pass
from test_serial import issue, PASS

P = SimpleNamespace(identity="id", owner="owner", cfg=dict(record_marker="<!-- old -->",record_label="Test"))
CURRENT = dict(project="id", basis=dict(commit="new"))


class Preview(unittest.TestCase):
    def test_existing(self):
        rows = {str(i):issue(i,"held") | dict(notes=[]) for i in range(1,69)}
        self.assertEqual(preview(P,rows,CURRENT,{"basis":"obsolete"})["changes"],{})
        rows["1"]["labels"] = []
        with self.assertRaisesRegex(ValueError,"PARTIAL"):
            preview(P,rows,CURRENT)

    def test_legacy(self):
        row = dict(issue="1", seq=1, event="finish", state="discovered", priority=1, study={"text":"原文"})
        h = sha(b"<!-- old -->\nTest " + "• finish / discovered\n\n```json\n".encode()+data(row)+b"\n```")
        board = dict(version=4, project="id", basis={"commit":"old"}, active={}, pending=None,
                     heads={"1":h}, ledger=dict(events={h:split(row)}))
        rows = {"1":issue(1)|dict(labels=["extra"],notes=[]),"2":issue(2)|dict(labels=[],notes=[])}
        before = data([board,rows])
        plan = preview(P,rows,board=board,deferred=["2"])
        self.assertEqual(before,data([board,rows]))
        change = plan["changes"]["1"]
        self.assertEqual(change["labels"],["extra","workflow:plan-ready","priority:high"])
        self.assertIn("workflow:deferred",plan["changes"]["2"]["labels"])
        self.assertEqual(decode(change["comments_to_append"][0])["event"],split(row))
        with self.assertRaisesRegex(ValueError,"DRAIN"):
            preview(P,rows,board=board|dict(active={"job":"1"}))

    def test_review(self):
        for k in ("local","surroundings","overall","instructions","within_scope"):
            with self.assertRaisesRegex(ValueError,"REVIEW_RESULT"):
                verify_pass(PASS|{k:False})

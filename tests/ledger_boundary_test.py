from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from dispatch_delta import ROOT
from studio.ledger import acknowledged, witness, verify_inputs, join, split
from studio.project import load


class Boundary(unittest.TestCase):
    def test_pin(self):
        with TemporaryDirectory() as d:
            project = load()
            store = SimpleNamespace(model=SimpleNamespace(root=Path(d)), project=project)
            board = {"seq": 5, "project":project.identity, "version":4}
            rev = "c"*40
            witness(store, rev, board, write=True)
            acknowledged(store)
            acknowledged(store, rev, board, publish=True)
            acknowledged(store, rev, board)
            with self.assertRaisesRegex(ValueError, "ROLLBACK"):
                acknowledged(store)
            with self.assertRaisesRegex(ValueError, "ROLLBACK"):
                acknowledged(store, "b"*40, dict(board, version=3))
            witness(store, "f"*40, board, write=True)
            with self.assertRaisesRegex(ValueError, "FORK"):
                acknowledged(store, "f"*40, board)

    def test_concurrent_display(self):
        from studio.ledger import same_with_display, display
        project = load()
        event = split(dict(issue="1", state="running", event="start", seq=8))
        h = "a"*64
        board = dict(version=4, ledger=dict(events={h:event}))
        note = dict(id=2, user=dict(login=project.owner), body=display(project, h, event))
        old = {"1":dict(title="same", comments=0, notes=[], updated_at="t1")}
        new = {"1":dict(old["1"], comments=1, notes=[note], updated_at="t2")}
        self.assertTrue(same_with_display(old, new, board, project))
        self.assertFalse(same_with_display(old, new, dict(version=3), project))
        self.assertFalse(same_with_display(new, old, board, project))
        for change in (dict(title="new"), dict(locked=True),
                       dict(notes=[dict(note, body=note["body"] + " modified")]),
                       dict(notes=[dict(note, user=dict(login="other"))])):
            self.assertFalse(same_with_display(old, {"1":new["1"] | change}, board, project))

    def test_dependencies(self):
        project = load()
        before = {str(n):dict(title="fixture",notes=[]) for n in range(1,4)}
        after = dict(before)
        q = SimpleNamespace(project=project, issues=after, rows={}, board={})
        row = dict(issue="1", role="worker", state="running", planning=True,
                   planning_dependencies=dict(ids=["1","2"], mode="linked"))
        self.assertEqual(join(split(row)), row)
        self.assertEqual(split(row)["ticket"], dict(issue="1", status="open"))
        after["3"] = dict(after["3"], title="unrelated")
        verify_inputs(q, q, row, {}, before)
        after["2"] = dict(after["2"], title="changed")
        with self.assertRaisesRegex(ValueError, "LEDGER_INPUT_CHANGED"):
            verify_inputs(q, q, row, {}, before)


if __name__ == "__main__":
    unittest.main()

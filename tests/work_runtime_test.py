"""Native receipt handling without scheduling or ticket access."""
import sqlite3
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launcher.work_runtime import WorkRuntime
from studio.hold_retry import MODEL


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE events(project TEXT, id TEXT, digest TEXT, result TEXT)")
        host = SimpleNamespace(db=db, project="p", dispatch={"native_roles":["research"]})
        self.port = Mock(spec=["dispatch_once","read_result","inventory","approved"])
        self.waiting = {}
        self.runtime = WorkRuntime(host,self.port,self.waiting)
        self.contract = dict(job="j",role="research",model=MODEL)

    def test_read_requires_the_confirmed_model_and_turn(self):
        self.port.dispatch_once.return_value = dict(contract=self.contract, turn="t",context_id="ctx",
                                                   actual_model=MODEL, started=True)
        status = self.runtime.dispatch(self.contract,{},dict(folder="work"),{},{},MODEL,context_id="ctx")
        self.assertEqual(status,"start_confirmed")
        self.assertEqual(self.runtime.launch_record("j")["turn"],"t")
        body = dict(kind="native", terminal=dict(actual_model=MODEL,turn="t"))
        self.port.read_result.return_value = body
        self.assertEqual(self.runtime.read(self.contract),body)
        body["terminal"]["turn"] = "different"
        self.assertIsNone(self.runtime.read(self.contract))
        self.assertEqual(self.waiting["j"],"model_or_turn_mismatch")

    def test_unknown_delivery_and_missing_inventory_do_not_grant_capacity(self):
        self.port.dispatch_once.side_effect = TimeoutError
        status = self.runtime.dispatch(self.contract,{},dict(folder="work"),{},{},MODEL,context_id="ctx")
        self.assertEqual(status,"delivery_unknown")
        self.assertFalse(self.runtime.launch_record("j"))
        self.port.read_result.return_value = None
        self.assertIsNone(self.runtime.read(self.contract))
        self.assertEqual(self.waiting["j"],"delivery_unknown")
        self.port.inventory.side_effect = ConnectionError
        self.assertEqual(self.runtime.launch_window(None),(set(),"inventory_unavailable"))
        self.port.dispatch_once.assert_called_once()


if __name__=="__main__":
    unittest.main()

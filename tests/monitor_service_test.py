"""Read-only monitor polling state persistence and actual host callback wiring."""
import json,sys,tempfile,unittest,io
from pathlib import Path
from unittest.mock import Mock
from datetime import UTC,datetime
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from launcher.monitor_service import cycle
from launcher.component_host import Host
from studio.project import load
from studio.issue_store import initial
from studio.api import data

class Service(unittest.TestCase):
 def test_cycle_persists_and_suppresses(self):
  with tempfile.TemporaryDirectory() as t:
   root=Path(t);cfg=load().cfg;cfg["model"]["root"]=str(root);p=root/"project.json";p.write_bytes(data(cfg));project=load(p)
   s=root/"monitor-state.json"
   snap={"ref":None,"captured_at":datetime.now(UTC).isoformat(),"board":initial(project),"issues":{}}
   a=cycle(p,s,expect_runtime=True,snapshot=snap)
   self.assertTrue(a["read_only"]);self.assertEqual(json.loads(s.read_text()),a["state"])
   b=cycle(p,s,expect_runtime=True,snapshot=snap)
   self.assertEqual(b["notifications"],[]);self.assertEqual(b["diagnose"],[])
   self.assertEqual(json.loads(s.read_text()),b["state"])
   self.assertEqual(p.read_bytes(),data(cfg))
 def test_dynamic_extend_and_runtime(self):
  with tempfile.TemporaryDirectory() as t:
   root=Path(t);cfg=load().cfg;cfg["model"]["root"]=str(root)
   p=root/"project.json";p.write_bytes(data(cfg));obs=root/"runtime.json"
   h=Host(p,{},str(obs),"complete")
   req={"mesh":"Fixture","indices":[2],"rings":1,"type":"mesh_vertex"}
   proc=Mock();proc.poll.return_value=0;proc.returncode=0
   row=dict(process=proc,thread="actor",grant="old-grant",job={"role":"worker","dynamic_plan":{"request":req}},
            log=io.StringIO(json.dumps({"extend":req})),err=io.StringIO(),folder=Mock())
   h.jobs["job"]=row
   h.dispatch=Mock(return_value={"job":{"role":"worker","dynamic_plan":{"request":req}},"grant":"new-grant","scope":["dynamic_vertices"]})
   h.launch=Mock()
   h.observe()
   before=json.loads(obs.read_text());self.assertEqual(before["actors"][0]["state"],"succeeded")
   h.reap()
   h.dispatch.assert_called_once_with("extend",{"job":"job","thread":"actor","grant":"old-grant","vertex_request":req})
   self.assertEqual(h.launch.call_args.args[1]["grant"],"new-grant")
   self.assertEqual(json.loads(obs.read_text())["actors"],[])
if __name__=="__main__":unittest.main(verbosity=2)

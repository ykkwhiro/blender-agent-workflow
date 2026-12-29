import tempfile,sys,json,unittest,time
from pathlib import Path
from unittest.mock import Mock
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from launcher.component_host import Host
from studio.project import load
from studio.api import data
class HostTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  cfg=load().cfg;cfg["model"]["root"]=str(self.root)
  self.config=self.root/"config.json";self.config.write_bytes(data(cfg))
  self.script=self.root/"actor.py";self.marker=self.root/"ran"
  self.script.write_text('import json,sys;from pathlib import Path;p=json.load(sys.stdin);Path(sys.argv[1]).write_text(p["thread"]);print(json.dumps({"result":"fixture"}))')
  self.job={"job":"fixture-job","role":"worker","scope":["panel_left"]}
  self.host=Host(self.config,{"worker":[sys.executable,str(self.script),str(self.marker)]},str(self.root/"runtime.json"))
  self.claim={"job":self.job,"seq":1}
 def test_start_before_actual_launch(self):
  self.host.dispatch=Mock(return_value={"run":False})
  with self.assertRaisesRegex(ValueError,"START_NOT_CONFIRMED"):self.host.launch(self.claim)
  self.assertFalse(self.marker.exists())
  self.host.dispatch=Mock(side_effect=[{"run":True,"job":self.job,"grant":"grant"},{"poll":True}])
  self.host.launch(self.claim);self.host.jobs["fixture-job"]["process"].wait(timeout=5)
  self.assertTrue(self.marker.is_file());self.host.reap()
  self.assertFalse(self.host.jobs);self.assertFalse(list(self.host.spool.iterdir()))
 def test_spool_failure_after_confirmed_start(self):
  # A file at the spool directory path injects pre-Popen mkdir failure.
  self.host.spool.write_text("unavailable")
  self.host.dispatch=Mock(side_effect=[{"run":True,"job":self.job,"grant":"grant"},{"released":True}])
  with self.assertRaises(FileExistsError):self.host.launch(self.claim)
  self.assertFalse(self.marker.exists())
  self.assertEqual(self.host.dispatch.call_args.args[0],"fail")
  payload=self.host.dispatch.call_args.args[1];self.assertEqual(payload["job"],self.job["job"]);self.assertEqual(payload["grant"],"grant")
 def test_ambiguous_callback_spool(self):
  self.host.dispatch=Mock(side_effect=[{"run":True,"job":self.job,"grant":"grant"},ValueError("uncertain")])
  self.host.launch(self.claim);self.host.jobs["fixture-job"]["process"].wait(timeout=5)
  with self.assertRaisesRegex(ValueError,"uncertain"):self.host.reap()
  folder=next(self.host.spool.iterdir())
  self.assertEqual(json.loads((folder/"result.json").read_text()),{"result":"fixture"})
  self.assertTrue((folder/"input.json").is_file())
  other=Host(self.config,{})
  with self.assertRaisesRegex(ValueError,"UNRECONCILED_PRIVATE_SPOOL"):other.run(once=True)
 def test_once_fails_on_repair(self):
  self.host.dispatch=Mock(return_value={"status":"needs_repair"})
  with self.assertRaisesRegex(ValueError,"DISPATCH_NOT_READY"):self.host.run(once=True)
 def test_old_whole_extend(self):
  self.script.write_text('import json,sys;p=json.load(sys.stdin);print(json.dumps({"extend":["panel_left"]}))')
  self.host.dispatch=Mock(side_effect=[{"run":True,"job":self.job,"grant":"grant"},{"grant":"new","scope":["panel_left"]}])
  self.host.launch(self.claim);self.host.jobs["fixture-job"]["process"].wait(timeout=5)
  # Observe continuation dispatch, not execute the same endless fixture.
  self.host.launch=Mock();self.host.reap()
  self.assertEqual(self.host.launch.call_args.args[0]["job"]["scope"],["panel_left"])
  self.assertEqual(self.host.launch.call_args.args[1]["grant"],"new")
 def test_quality_process_is_not_reviewer_until_ready(self):
  import io
  from unittest.mock import patch
  self.job={"job":"a"*32,"role":"review","quality_pending":True}
  capture=Mock();capture.stdin=io.StringIO();capture.poll.return_value=None
  self.host.launch=Mock()
  self.host.dispatch=Mock(return_value={"launch":True,"job_id":self.job["job"],"job":{"job":self.job["job"],"role":"review"}})
  with patch("launcher.component_host.subprocess.Popen",return_value=capture) as pop:
   self.host.launch_quality({"job":self.job,"quality_render":True,"launch":False})
   self.assertIn("quality-render",pop.call_args.args[0])
  self.assertFalse(self.host.jobs)
  self.host.reap_quality();self.host.dispatch.assert_not_called();self.host.launch.assert_not_called()
  row=self.host.capture_jobs[self.job["job"]]
  row["log"].write(json.dumps({"job_id":self.job["job"],"captured":True,"launch":False}));row["log"].flush()
  capture.poll.return_value=0;capture.returncode=0
  self.host.reap_quality()
  self.host.dispatch.assert_called_once_with("quality-ready",{"job":self.job["job"]})
  self.host.launch.assert_called_once()
  self.assertFalse(self.host.capture_jobs)
if __name__=="__main__":unittest.main(verbosity=2)

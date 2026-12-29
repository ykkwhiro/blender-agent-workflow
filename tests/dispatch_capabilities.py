"""Capabilities discovery works without contacting a repository or opening model data."""
import sys, json, subprocess, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio.project import load, Project
from studio.capabilities import describe

class CapabilityTest(unittest.TestCase):
    def test_cli(self):
        result=subprocess.run([sys.executable,'-m','studio.dispatch','capabilities'],capture_output=True,check=True,text=True)
        out=json.loads(result.stdout)
        self.assertEqual(out['configuration']['configured_max'],4)
        self.assertEqual(out['configuration']['effective_max'],3)
        self.assertEqual(out['capabilities']['component_delta_merge']['status'],'requires_adapter')
        self.assertEqual(out['capabilities']['parallel_model_edit']['status'],'unsupported')
    def test_alternate_configuration(self):
        cfg=load().cfg
        cfg['project']='sample-project';cfg['scopes']={'mesh':['geometry']};cfg['capacity']['research']=1;cfg['total_limit']=3;cfg['ready_backlog']=1
        out=describe(Project(cfg));self.assertEqual(out['project'],'sample-project')
        self.assertEqual(out['configuration']['effective_max'],2)
        self.assertEqual(out['configuration']['scopes'],{'mesh':['geometry']})
    def test_unsupported_worker_capacity(self):
        cfg=load().cfg;cfg['capacity']['worker']=3
        with self.assertRaisesRegex(ValueError,'WHOLE_MODEL_REQUIRES_SINGLE_WORKER_AND_REVIEWER'):
            Project(cfg)

if __name__=='__main__': unittest.main()

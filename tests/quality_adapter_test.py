"""Real separate trusted render argv uses the same candidate-bound quality gate."""
import sys,unittest
from pathlib import Path
from workflow_test import Workflow,Project,ModelBasis,Delta,data,jsonfile,digest
class AdapterWorkflow(Workflow):
 def setUp(self):
    super().setUp();cfg=jsonfile(self.config)
    script=Path(__file__).resolve().parent/"quality_render_adapter_fixture.py"
    cfg["quality_v1"]["adapter"]={"argv":[sys.executable,str(script)],"timeout_s":180,"files":[{"path":str(script),"sha256":digest(script)}]}
    cfg["quality_v1"]["conditions"][0]["adapter_input"]={"pose":"fixture fixed"}
    self.config.write_bytes(data(cfg));self.project=Project(cfg);self.model=ModelBasis(self.project);self.delta=Delta(self.project,self.model)
 def claim_role(self,role):
    a=super().claim_role(role)
    if role=="review":
       for c in a["job"]["quality_receipt"]["conditions"]:
         for img in c["images"].values():
           self.assertEqual(img["execution"]["adapter"],"trusted-argv-v1")
           self.assertEqual(img["execution"]["returncode"],0)
           self.assertEqual(len(img["execution"]["receipt_sha256"]),64)
    return a
if __name__=="__main__":unittest.main(defaultTest="AdapterWorkflow.test_connected_pipeline",verbosity=2)

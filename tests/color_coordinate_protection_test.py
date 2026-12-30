"""Actual CLI rejects protected FLOAT_COLOR even via override/nested image Vector."""
import subprocess,unittest,json,sys
from local_color_dispatch_test import LocalColor
from dispatch_delta import ROOT
from studio.api import data,digest,jsonfile
from studio.project import Project
class Coordinate(LocalColor):
 def test_protected_ancestry(self):
  r=subprocess.run(['blender','-b','-t','1','--disable-autoexec','--python-exit-code','2','-P',str(ROOT/'tests/color_coordinate_fixture.py'),'--',str(self.root)],capture_output=True,text=True,timeout=90);self.assertEqual(r.returncode,0,r.stderr)
  cfg=jsonfile(self.config);original=self.base
  # The private fixture file points to its exact candidate. These identifiers
  # are neutral synthetic pointers; no Git state or deployed model writes.
  for j,mode in enumerate(('vertex_color','nested','group_input','empty_layer','ordinary_group')):
   file=self.root/(mode+'.blend');cfg['model']['seed_file']=file.name;cfg['model']['seed']=dict(commit=str(j+1)*40,branch='candidate/initial',model_sha256=digest(file));self.config.write_bytes(data(cfg));self.project=Project(cfg);self.base=cfg['model']['seed']
   if mode!='ordinary_group':
    self.cmd('dynamic-prepare',dict(basis=self.base,request=self.req(0)),tool='studio.delta_cli',fail='DYNAMIC_COLOR_COORDINATE_PROTECTED')
   else:
    p=self.prep(self.req(0));self.assertEqual(p['version'],2);self.assertIn('block:image:Packed coordinate texture',p['read_resources'])
   print(mode,'PASS',flush=True)
  self.base=original
if __name__=='__main__':unittest.main(defaultTest=['Coordinate.test_protected_ancestry'],verbosity=2)

"""Actual Blender proof of mismatched comparison conditions and trusted adapter validation."""
import sys,tempfile,subprocess,unittest,json,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from studio.api import data,digest
from studio.project import load,Project
from studio.quality import capture
class Guard(unittest.TestCase):
 def test_render_conditions(self):
  with tempfile.TemporaryDirectory() as tmp:
   r=Path(tmp)
   subprocess.run(["blender","-b","-t","1","--disable-autoexec","--python-exit-code","1","-P",str(ROOT/"tests/block_dispatch_fixture.py"),"--",str(r)],check=True,capture_output=True)
   cfg=load().cfg;cfg["model"]["root"]=str(r);cfg["model"]["seed_file"]="seed.blend";cfg["v2_compatible"]=False
   base=dict(commit="a"*40,branch="candidate/initial",model_sha256=digest(r/"seed.blend"));cfg["model"]["seed"]=base
   folder=r/cfg["model"]["candidate_directory"];folder.mkdir()
   candidate_path=folder/("b"*40+".blend")
   expr='import bpy,sys;sys.path.insert(0,'+repr(str(ROOT))+');from adapters.render_conditions import capture_guard;s=bpy.context.scene;before=capture_guard(s);'
   expr+='s.render.film_transparent=True;assert capture_guard(s)!=before;s.render.film_transparent=False;assert capture_guard(s)==before;'
   expr+='s.view_settings.exposure+=1;assert capture_guard(s)!=before;s.view_settings.exposure-=1;'
   expr+='s.render.use_border=True;assert capture_guard(s)!=before;s.render.use_border=False;'
   expr+='s.render.film_transparent=True;bpy.ops.wm.save_as_mainfile(filepath='+repr(str(candidate_path))+')'
   subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(r/"seed.blend"),"--python-exit-code","1","--python-expr",expr],check=True,capture_output=True)
   candidate=dict(commit="b"*40,branch=cfg["work_prefix"]+"a"*32,model_sha256=digest(candidate_path))
   cfg["quality_v1"]={"conditions":[dict(name="front",scene="Scene",camera="Fixture Camera",lighting="fixed",reference=str(r/"texture.png"),reference_sha256=digest(r/"texture.png"),percentage=100,samples=1)]}
   with self.assertRaisesRegex(ValueError,"QUALITY_CAMERA_LIGHT_MISMATCH"):
    capture(Project(cfg),"fixture-native",base,candidate)
   script=ROOT/"tests/quality_render_adapter_fixture.py"
   cfg["quality_v1"]["adapter"]={"argv":[sys.executable,str(script)],"timeout_s":180,"files":[{"path":str(script),"sha256":digest(script)}]}
   with self.assertRaisesRegex(ValueError,"QUALITY_CAMERA_LIGHT_MISMATCH"):
    capture(Project(cfg),"fixture-adapter",base,candidate)
   print("PASS actual Blender film transparency mismatch rejected by native and trusted render adapter; exposure and border fingerprints differ")
if __name__=="__main__":unittest.main(verbosity=2)

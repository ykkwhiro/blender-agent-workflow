"""Actual CLI on GN evaluated-material dependencies, not source-only slots."""
import subprocess,unittest,json
from local_color_dispatch_test import LocalColor
from dispatch_delta import ROOT
from studio.api import data,digest,jsonfile
from studio.project import Project
class Evaluated(LocalColor):
 def test_gn_evaluated_material(self):
  r=subprocess.run(['blender','-b','-t','1','--disable-autoexec','--python-exit-code','2','-P',str(ROOT/'tests/evaluated_material_fixture.py'),'--',str(self.root)],capture_output=True,text=True,timeout=90);self.assertEqual(r.returncode,0,r.stderr)
  cfg=jsonfile(self.config)
  for j,mode in enumerate(('evaluated_plain','evaluated_protected')):
   f=self.root/(mode+'.blend');cfg['model']['seed_file']=f.name;cfg['model']['seed']=dict(commit=str(j+5)*40,branch='candidate/initial',model_sha256=digest(f));self.config.write_bytes(data(cfg));self.project=Project(cfg);self.base=cfg['model']['seed']
   if mode=='evaluated_protected':
    self.cmd('dynamic-prepare',dict(basis=self.base,request=self.req(0)),tool='studio.delta_cli',fail='DYNAMIC_COLOR_COORDINATE_PROTECTED')
   else:
    p=self.prep(self.req(0));self.assertIn('block:material:Independent shader',p['read_resources'])
    from adapters.dynamic_vertices import locks,conflicts
    self.assertTrue(conflicts(self.project,set(locks(self.project,p)),{'block:material:Independent shader'}))
    color=self.cmd('proposal',dict(basis=self.base,dynamic_plan=p,desired=[dict(index=0,value=[.27,.35,.45,1.])]),tool='studio.delta_cli')
    change=self.root/'change-assignment.py';change.write_text("""import bpy,sys
mod=bpy.data.objects['Head'].modifiers['Actual assignment'];node=next(n for n in mod.node_group.nodes if n.bl_idname=='GeometryNodeSetMaterial');node.inputs['Material'].default_value=bpy.data.materials['Head shader']
bpy.context.preferences.filepaths.save_version=0;bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])
""")
    changed=self.root/'assignment-changed.blend';rr=subprocess.run(['blender','-b','-t','1','--disable-autoexec',str(f),'--python-exit-code','2','-P',str(change),'--',str(changed)],capture_output=True,text=True,timeout=90);self.assertEqual(rr.returncode,0,rr.stderr)
    from studio.basis import ModelBasis
    m=ModelBasis(self.project);latest=dict(commit='f'*40,branch='work/component-'+'f'*32,model_sha256=digest(changed));m.path(latest).parent.mkdir(exist_ok=True);m.path(latest).write_bytes(changed.read_bytes())
    self.cmd('preview',dict(basis=self.base,latest=latest,dynamic_plan=p,patch=color,output=str(self.root/'rejected-evaluated.blend')),tool='studio.delta_cli',fail='REBASE_CONFLICT DYNAMIC_HALO')
   print(mode,'PASS',flush=True)
if __name__=='__main__':unittest.main(defaultTest=['Evaluated.test_gn_evaluated_material'],verbosity=2)

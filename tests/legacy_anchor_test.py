"""Real Blender legacy two-anchor and same Curve serial-subscope audit."""
import unittest,subprocess,tempfile,sys,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from studio.api import digest,jsonfile
from studio.project import Project
from studio.basis import ModelBasis
from adapters.blender_delta import Delta,locks
from adapters.dynamic_vertices import conflicts
from studio.additive_migration import validate_pair,target_probe
class Anchor(unittest.TestCase):
 def test_two_anchor(self):
  with tempfile.TemporaryDirectory() as t:
   root=Path(t);r=subprocess.run(['blender','-b','-t','1','--disable-autoexec','--python-exit-code','2','-P',str(ROOT/'tests/legacy_anchor_fixture.py'),'--',str(root)],capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stderr)
   cfg=jsonfile(ROOT/'templates/dispatch-component.json');cfg['model']['root']=str(root);base=cfg['model']['seed']={'commit':'a'*40,'branch':'candidate/initial','model_sha256':digest(root/'seed.blend')}
   cfg['model']['resources']=jsonfile(root/'specs.json');cfg['scopes']={k:[k] for k in cfg['model']['resources']}
   p=Project(cfg);m=ModelBasis(p);d=Delta(p,m);state=d.run(base)
   self.assertTrue(set(locks(p,['main']))&set(locks(p,['side'])))
   self.assertTrue(conflicts(p,set(locks(p,['side'])),set(locks(p,['mat']))))
   wrong=json.loads(json.dumps(cfg));del wrong['model']['resources']['side']['anchor_mode']
   with self.assertRaisesRegex(ValueError,'LEGACY_CURVE_AMBIGUOUS_ANCHOR'):Delta(Project(wrong),ModelBasis(Project(wrong))).run(base)
   wrong=json.loads(json.dumps(cfg));wrong['model']['resources']['side']['indices']=[5,6]
   with self.assertRaisesRegex(ValueError,'LEGACY_CURVE_ROOT_PROTECTED'):Delta(Project(wrong),ModelBasis(Project(wrong))).run(base)
   wrong=json.loads(json.dumps(cfg));wrong['model']['resources']['side']['indices']=[1,6]
   with self.assertRaisesRegex(ValueError,'LEGACY_CURVE_SELECTOR_OVERLAP'):Project(wrong)
   f=root/'side-worker.blend';patch=d.extract(base,['side'],str(f),digest(f))['patch'];self.assertEqual(len(patch['operations']),1)
   out=root/'side.blend';d.apply(base,base,['side'],patch,out)
   pointer={'commit':'c'*40,'branch':'work/component-'+'c'*32,'model_sha256':digest(out)};m.path(pointer).parent.mkdir();m.path(pointer).write_bytes(out.read_bytes())
   actual=d.run(pointer);self.assertNotEqual(actual['side']['values'],state['side']['values']);self.assertEqual(actual['main']['values'],state['main']['values'])
   self.assertNotEqual(actual['main']['guard'],state['main']['guard']) # expected dependency of same Curve
   main=d.proposal(pointer,['main'],[dict(resource='main',index=1,value=[.01,.1,0.,1.])]);dest=root/'main.blend';d.apply(pointer,pointer,['main'],main,dest)
   pp={'commit':'d'*40,'branch':'work/component-'+'d'*32,'model_sha256':digest(dest)};m.path(pp).write_bytes(dest.read_bytes());last=d.run(pp)
   self.assertEqual(last['side']['values'],actual['side']['values']);self.assertNotEqual(last['main']['values'],state['main']['values'])
   # Exact migration adds a disjoint selector + an actual shared read guard.
   old=json.loads(json.dumps(cfg));del old['model']['resources']['side'];del old['scopes']['side'];del old['model']['resources']['main']['read_resources'];del old['model']['resources']['main']['read_meshes']
   self.assertEqual(validate_pair(Project(old),p),['side']);self.assertIn('side',target_probe(p,m,base,['main','side'])['added_guards'])
   print('Two-point unique anchors, root/second point protection, same-data lock and sequential extraction/apply, shared material block and additive probe PASS',flush=True)
if __name__=='__main__':unittest.main(verbosity=2)

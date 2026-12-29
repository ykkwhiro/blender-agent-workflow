"""Real Blender typed extraction, simultaneous independent data, guarded rebase."""
import json,subprocess,sys,tempfile,unittest
from pathlib import Path
from copy import deepcopy
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from adapters.blender_delta import Delta,locks
from studio.api import digest
from studio.project import Project
from studio.basis import ModelBasis
from studio.capabilities import describe
from studio.additive_migration import validate_pair,target_probe

def run(*args):
 p=subprocess.run(["blender","-b","-t","1","--disable-autoexec","--python-exit-code","2",*map(str,args)],capture_output=True,text=True,timeout=180)
 assert p.returncode==0,(p.stdout,p.stderr)

class LegacyCurve(unittest.TestCase):
 def test_fixture(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)
   run("-P",ROOT/"tests/legacy_curve_points_fixture.py","--",root)
   cfg=json.loads((ROOT/"templates/dispatch-component.json").read_text());cfg["model"]["root"]=str(root)
   base=cfg["model"]["seed"]={"commit":"a"*40,"branch":"candidate/initial","model_sha256":digest(root/"seed.blend")}
   cfg["model"]["resources"]={k:dict(type="legacy_curve_point",data=n,users=[n+" Object"],indices=[1,2,3],groups=[k],max_change=.1,max_radius_change=.2) for k,n in [("a","Fiber A"),("b","Fiber B")]}
   cfg["scopes"]={k:[k] for k in ("a","b")}
   project=Project(cfg);basis=ModelBasis(project);d=Delta(project,basis)
   before=d.run(base);assert set(locks(project,["a"])).isdisjoint(locks(project,["b"]))
   cap=describe(project)["capabilities"]["legacy_curve_point"]
   assert cap["scopes"]==["a","b"] and cap["resources"]["b"]["indices"]==[1,2,3] and cap["post_save_audit"]
   old=deepcopy(cfg);del old["model"]["resources"]["b"];del old["scopes"]["b"]
   assert validate_pair(Project(old),project)==["b"]
   assert "b" in target_probe(project,basis,base,["b"])["added_guards"]
   print("Preflight resources and additive config verified",flush=True)
   patches={}
   for k in ("a","b"):
    f=root/("worker-"+k+".blend")
    patches[k]=d.extract(base,[k],str(f),digest(f))["patch"]
    assert len(patches[k]["operations"])==1
   out=root/"integration-models";out.mkdir()
   def pointer(path,i):
    p={"commit":str(i)*40,"branch":"work/component-"+str(i)*32,"model_sha256":digest(path)}
    target=basis.path(p)
    if path!=target:target.write_bytes(path.read_bytes())
    return p
   results=[]
   for i,(a,b) in enumerate((("a","b"),("b","a")),1):
    first=out/(str(i)+"first.blend");d.apply(base,base,[a],patches[a],str(first));latest=pointer(first,i)
    second=out/(str(i)+"second.blend");d.apply(base,latest,[b],patches[b],str(second));last=pointer(second,i+2)
    state=d.run(last);assert state[a]["values"]["1"]==patches[a]["operations"][0]["value"]
    assert state[b]["values"]["1"]==patches[b]["operations"][0]["value"]
    script=root/"signature.py"
    # Compare the entire audited model, not only its two typed resources.
    script.write_text("import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path.cwd()))\nfrom adapters.blender_blocks import model_signature\nfrom studio.api import sha,data\nPath(sys.argv[-1]).write_text(sha(data(model_signature())))\n")
    sig=root/("signature-"+str(i))
    run(str(second),"-P",script,"--",sig)
    results.append((state,sig.read_text()))
    with self.assertRaisesRegex(ValueError,"REBASE_CONFLICT"):d.apply(base,latest,[a],patches[a],str(out/"reject.blend"))
   assert results[0]==results[1]
   print("Both actual patch orders preserve same typed state; same resource stale conflict",flush=True)
   for name in ("outside","outside-mesh","weight","tilt","root","settings","material","shared","cyclic","transform","topology","bezier","duplicate-root","obj-color-a","obj-custom-a","obj-rotation-a","obj-color-b","obj-custom-b","obj-rotation-b"):
    f=root/(name+".blend")
    with self.assertRaises(ValueError,msg=name):d.extract(base,["a"],str(f),digest(f))
   latest=pointer(root/"material-only.blend",5)
   with self.assertRaisesRegex(ValueError,"REBASE_CONFLICT"):d.apply(base,latest,["a"],patches["a"],str(out/"reject.blend"))
   for val in ((0.,.2,1.,-1.),(0.,.2,1.,10.),(99.,.2,1.,.9)):
    with self.assertRaises(ValueError):d.proposal(base,["a"],[dict(resource="a",index=1,value=list(val))])
   with self.assertRaises(ValueError):d.proposal(base,["a"],[dict(resource="a",index=0,value=[.01,0.,1.,.9])])
   for j,label in enumerate(("mesh-only","mesh-transform-only","mesh-modifier-only","mesh-driver-only"),10):
    f=root/(label+".blend")
    p={"commit":format(j,"x")*40,"branch":"work/component-"+format(j,"x")*32,"model_sha256":digest(f)}
    basis.path(p).write_bytes(f.read_bytes())
    dest=out/(label+"-reject.blend")
    with self.assertRaisesRegex(ValueError,"REBASE_CONFLICT",msg=label):d.apply(base,p,["a"],patches["a"],str(dest))
    assert not dest.exists(),label
   print("Outside scope, selected/unselected Object RNA, shared dependency, mesh/transform/modifier/driver stale rebase, invalid values and unsupported structures rejected",flush=True)
   # A real shared material native patch may follow an independent geometry patch.
   # When applied first, any previously prepared Curve patch must fail rebase.
   both=deepcopy(cfg)
   both["model"]["resources"]["mat"]=dict(type="material",data="Shared Material",users=["Curve:Fiber A","Curve:Fiber B"],groups=["mat"],dependencies=[],uv_groups=[])
   both["scopes"]["mat"]=["mat"]
   native=Delta(Project(both),ModelBasis(Project(both)))
   f=root/"material-only.blend";mp=native.extract(base,["mat"],str(f),digest(f))["patch"]
   f=root/"worker-a.blend";ap=native.extract(base,["a"],str(f),digest(f))["patch"]
   matout=out/"matfirst.blend";native.apply(base,base,["mat"],mp,str(matout));matlatest=pointer(matout,6)
   with self.assertRaisesRegex(ValueError,"REBASE_CONFLICT"):native.apply(base,matlatest,["a"],ap,str(out/"reject.blend"))
   aout=out/"curvefirst.blend";native.apply(base,base,["a"],ap,str(aout));alatest=pointer(aout,7)
   fin=out/"curve-then-mat.blend";native.apply(base,alatest,["mat"],mp,str(fin));final=pointer(fin,8)
   assert native.run(final)["a"]["values"]["1"]==ap["operations"][0]["value"]
   assert native.run(final)["mat"]["values"]["0"]==mp["operations"][0]["value"]["semantic"]
   print("Native shared material edit and stale Curve guard verified",flush=True)
   # Actual float32 values must remain within limits even when the requested
   # double is mathematically just inside the configured boundary.
   bounds=deepcopy(cfg)
   bounds["model"]["resources"]["b"].update(max_change=.025,max_radius_change=.023)
   bp=Project(bounds);bd=Delta(bp,ModelBasis(bp));old=bd.run(base)["b"]["values"]["1"]
   assert old[0]==2.
   tests=[("position-bound",0,old[0]+.024999999999,"LEGACY_CURVE_POSITION_LIMIT"),
          ("radius-bound",3,old[3]+.022999999999,"LEGACY_CURVE_RADIUS_LIMIT"),
          ("rounded-noop",0,old[0]+1e-12,"LEGACY_CURVE_ROUNDED_NO_CHANGE")]
   for label,i,v,error in tests:
    desired=list(old);desired[i]=v
    patch=bd.proposal(base,["b"],[dict(resource="b",index=1,value=desired)])
    dest=out/(label+".blend")
    with self.assertRaisesRegex(ValueError,error):bd.apply(base,base,["b"],patch,str(dest))
    assert not dest.exists(),label
   desired=list(old);desired[0]+=.024;desired[3]+=.022
   ok=bd.proposal(base,["b"],[dict(resource="b",index=1,value=desired)])
   dest=out/"within-bound.blend";bd.apply(base,base,["b"],ok,str(dest));actual=bd.run(pointer(dest,9))["b"]["values"]["1"]
   assert 0 < abs(actual[0]-old[0]) <= .025 and 0 < abs(actual[3]-old[3]) <= .023
   print("Actual float32 boundary overruns and rounded no-op rejected; valid interior edit persisted",flush=True)
if __name__=="__main__":unittest.main(verbosity=2)

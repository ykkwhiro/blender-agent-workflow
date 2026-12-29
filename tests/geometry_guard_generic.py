"""Actual fixed-region guard test on generated neutral Blender fixture."""
import sys,json,hashlib,subprocess,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio.api import data,digest
from studio.project import load
from studio.basis import ModelBasis
from adapters.blender_delta import Delta
ROOT=Path(__file__).resolve().parents[1]
def run(r):
 r.mkdir(exist_ok=False);(r/"candidates").mkdir()
 basefile=r/"base.blend"
 subprocess.run(["blender","-b","--disable-autoexec","-t","1","--python-exit-code","1","-P",str(ROOT/"tests/geometry_fixture.py"),"--",str(basefile)],check=True,capture_output=True)
 ptr={"commit":"a"*40,"branch":"candidate/initial","model_sha256":digest(basefile)}
 cfg=json.load(open(ROOT/"templates/dispatch-component.json"));cfg["model"].update(root=str(r),seed=ptr,seed_file="base.blend",candidate_directory="candidates")
 cfg["model"]["resources"]={"tint":{"type":"color","data":"Fixture Mesh","users":["Fixture Object"],"attribute":"Tint","indices":[12],"max_change":.02,"groups":["tint"]}}
 cfg["scopes"]={"tint":["tint"]}
 (r/"old.json").write_bytes(data(cfg));(r/"basis.json").write_bytes(data(ptr))
 regions={k:dict(type="mesh_vertex",data="Fixture Mesh",users=["Fixture Object"],indices=[i],max_change=.00025,groups=[k]) for k,i in [("zone1",0),("zone2",24)]}
 (r/"regions.json").write_bytes(data(regions))
 subprocess.run(["blender","-b","--disable-autoexec","-t","1",str(basefile),"--python-exit-code","1","-P",str(ROOT/"adapters/geometry_guard.py"),"--",str(r/"old.json"),str(r/"basis.json"),str(r/"regions.json"),str(r/"config.json")],check=True,capture_output=True)
 p=load(r/"config.json");m=ModelBasis(p);d=Delta(p,m);state=d.run(ptr)
 patches={}
 for q,i in [("zone1",0),("zone2",24)]:
  k=q+":xyz";x=state[k]["values"][str(i)][0].copy();x[2]+=2**-14;patches[q]=d.proposal(ptr,[q],[dict(resource=k,index=i,value=x)])
 def apply(tag,latest,q):
  h=hashlib.sha1(tag.encode()).hexdigest();o=r/"candidates"/(h+".blend");rep=d.apply(ptr,latest,[q],patches[q],o)
  return dict(commit=h,branch="work/component-"+hashlib.md5(tag.encode()).hexdigest(),model_sha256=rep["sha256"])
 a=apply("A",ptr,"zone1");b=apply("B",ptr,"zone2");ab=apply("AB",a,"zone2");ba=apply("BA",b,"zone1")
 assert d.run(ab)==d.run(ba)
 try:apply("bad",a,"zone1")
 except ValueError:pass
 else:raise AssertionError("stale patch")
 worker=r/"uv-worker.blend";subprocess.run(["blender","-b","--disable-autoexec","-t","1",str(basefile),"--python-exit-code","1","-P",str(ROOT/"tests/mesh_text_fixture.py"),"--",str(basefile),str(worker),"uv"],check=True,capture_output=True)
 try:d.extract(ptr,["zone1"],worker,digest(worker))
 except ValueError:pass
 else:raise AssertionError("UV change escaped")
 assert digest(basefile)==ptr["model_sha256"]
 print("PASS generated fixed topology guard, non-overlap/reverse order, stale and UV rejection",flush=True)
if __name__=="__main__":run(Path(sys.argv[1]).resolve())

"""Generic fixture: native object, transform, POINT vs CORNER dynamic identity."""
import sys,subprocess,tempfile,json,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio.project import load,Project
from studio.basis import ModelBasis
from studio.api import data,digest
from adapters.blender_delta import Delta
from adapters.dynamic_vertices import Dynamic,locks
ROOT=Path(__file__).resolve().parents[1];r=Path(sys.argv[1]).resolve();r.mkdir(exist_ok=False);(r/"candidates").mkdir()
subprocess.run(["blender","-b","--disable-autoexec","-t","1","--python-exit-code","1","-P",str(ROOT/"tests/object_color_fixture.py"),"--",str(r)],check=True,capture_output=True)
base=dict(commit="a"*40,branch="candidate/initial",model_sha256=digest(r/"base.blend"))
c=json.load(open(ROOT/"templates/dispatch-component.json"));c["model"].update(root=str(r),seed=base,seed_file="base.blend",candidate_directory="candidates")
c["model"]["resources"]={"transform":{"type":"object_transform","data":"Transform","indices":[0],"max_change":.5,"groups":["transform"]}}
c["scopes"]={"transform":["transform"]};(r/"old.json").write_bytes(data(c));(r/"basis.json").write_bytes(data(base))
(r/"selectors.json").write_bytes(data({"native":{"type":"object","data":"Native","groups":["native"]}}))
subprocess.run(["blender","-b","--disable-autoexec","-t","1",str(r/"base.blend"),"--python-exit-code","1","-P",str(ROOT/"adapters/block_prepare.py"),"--",str(r/"old.json"),str(r/"basis.json"),str(r/"selectors.json"),str(r/"blocks.json")],check=True,capture_output=True)
(r/"policy.json").write_bytes(data(dict(meshes=["Generic mesh"],max_edit=16,max_halo=128,max_rings=2,max_change=.00025,hair_clearance=.005,allow_color=True,max_color_change=.025)))
subprocess.run(["blender","-b","--disable-autoexec","-t","1",str(r/"base.blend"),"--python-exit-code","1","-P",str(ROOT/"adapters/dynamic_prepare.py"),"--",str(r/"blocks.json"),str(r/"basis.json"),str(r/"policy.json"),str(r/"config.json")],check=True,capture_output=True)
p=load(r/"config.json");m=ModelBasis(p);d=Delta(p,m);dy=Dynamic(p,m)
q=d.proposal(base,["transform"],[dict(resource="transform",index=0,value=[.02,0,0,1,0,0,0,1.1,1,1])])
f=r/"object-worker.blend";op=d.extract(base,["native"],f,digest(f))["patch"]
def apply(name,latest,scope,patch):
 h=hashlib.sha1(name.encode()).hexdigest();out=r/"candidates"/(h+".blend");a=d.apply(base,latest,scope,patch,out);return dict(commit=h,branch="work/component-"+hashlib.md5(name.encode()).hexdigest(),model_sha256=a["sha256"])
first=apply("transform",base,["transform"],q);second=apply("native",first,["native"],op)
assert d.run(second)["transform"]["values"]["0"][0]>.019
print("PASS object transform then native object independent merge",flush=True)
A=dy.prepare(base,dict(mesh="Generic mesh",indices=[0],rings=1,type="color",attribute="Tint Point",domain="POINT"))
B=dy.prepare(base,dict(mesh="Generic mesh",indices=[10],rings=1,type="color",attribute="Tint Corner",domain="CORNER"))
assert A["request"]["domain"]!=B["request"]["domain"] and A["halo"]!=B["halo"]
pa=dy.proposal(base,A,[dict(index=0,value=[.21,.3,.4,1])]);pb=dy.proposal(base,B,[dict(index=10,value=[.2,.31,.4,1])])
assert pa["operations"][0]["vertex_id"]!=pb["operations"][0]["vertex_id"]
for tag,plan,patch in [("point",A,pa),("corner",B,pb)]:
 dest=r/(tag+".blend");dy.apply(base,base,plan,patch,dest);print("PASS",tag,plan["halo"],flush=True)
print("PASS generic POINT/CORNER exact identity and independent object entry points",flush=True)

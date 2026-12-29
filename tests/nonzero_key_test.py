import json,sys,subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio.project import Project
from studio.basis import ModelBasis
from adapters.dynamic_vertices import Dynamic
from studio.api import data,digest
r=Path(sys.argv[1]).resolve();r.mkdir(exist_ok=False);(r/"candidates").mkdir()
ROOT=Path(__file__).resolve().parents[1]
subprocess.run(["blender","-b","--disable-autoexec","-t","1","--python-exit-code","1","-P",str(ROOT/"tests/nonzero_key_fixture.py"),"--",str(r)],check=True,capture_output=True)
meta=json.load(open(r/"metadata.json"));old=meta.pop("old")
c=json.load(open(ROOT/"templates/dispatch-component.json"));base=dict(commit="a"*40,branch="candidate/initial",model_sha256=digest(r/"base.blend"));c["model"].update(root=str(r),seed=base,seed_file="base.blend",candidate_directory="candidates",resources={},dynamic_v1=dict(meshes={"Nonzero Mesh":meta},max_edit=16,max_halo=64,max_rings=2,max_change=.00025,hair_clearance=.005));c["scopes"]={}
p=Project(c);m=ModelBasis(p);d=Dynamic(p,m)
q=dict(mesh="Nonzero Mesh",indices=[0],rings=1,type="shape_key",key="Smile")
plan=d.prepare(base,q);v=old[1].copy();v[2]+=.00004
patch=d.proposal(base,plan,[dict(index=0,value=v)]);out=r/"checked.blend";d.apply(base,base,plan,patch,out)
expr='import bpy,json; print("KEY_DATA",json.dumps([list(x.data[0].co) for x in bpy.data.meshes[0].shape_keys.key_blocks]))'
res=subprocess.run(["blender","-b","--disable-autoexec","-t","1",str(out),"--python-expr",expr],check=True,capture_output=True,text=True)
actual=json.loads(next(x.split("KEY_DATA ",1)[1] for x in res.stdout.splitlines() if x.startswith("KEY_DATA ")))
assert actual[0]==old[0]
assert abs((actual[2][2]-actual[1][2])-(old[2][2]-old[1][2]))<1e-9
assert actual[1][2]!=old[1][2]
print("PASS dynamic-only project existing nonzero relative key descendant closure",old,actual,flush=True)

"""Per-ticket dynamically guarded existing mesh vertices. No pre-listed vertex IDs."""
import math,re,subprocess,tempfile
from pathlib import Path
from studio.api import data,digest,jsonfile,need,sha

SCOPE="dynamic_vertices"
def validate_policy(project):
    p=project.model.get("dynamic_v1")
    if p is None:return
    need(type(p) is dict and {"meshes","max_edit","max_halo","max_rings","max_change","hair_clearance"}<=set(p)<={"meshes","max_edit","max_halo","max_rings","max_change","hair_clearance","allow_color","max_color_change"},"DYNAMIC_POLICY")
    need(type(p["meshes"]) is dict and p["meshes"],"DYNAMIC_MESHES")
    for name,s in p["meshes"].items():
        need(type(name) is str and name and set(s)=={"users","topology"} and s["users"]==sorted(set(s["users"])) and s["users"],"DYNAMIC_MESH_SELECTOR")
        need(re.fullmatch("[a-f0-9]{64}",s["topology"]),"DYNAMIC_TOPOLOGY")
    need(type(p["max_edit"]) is int and 1<=p["max_edit"]<=256 and type(p["max_halo"]) is int and p["max_edit"]<=p["max_halo"]<=4096,"DYNAMIC_SIZE")
    need(type(p["max_rings"]) is int and 1<=p["max_rings"]<=4,"DYNAMIC_RINGS")
    need(type(p["max_change"]) in (int,float) and 0<p["max_change"]<=.001,"DYNAMIC_DISTANCE")
    need(type(p["hair_clearance"]) in (int,float) and .005<=p["hair_clearance"]<=.1,"DYNAMIC_CLEARANCE")
    need(type(p.get("allow_color",False)) is bool,"DYNAMIC_COLOR_POLICY")
    need(type(p.get("max_color_change",.025)) in (int,float) and 0<p.get("max_color_change",.025)<=.1,"DYNAMIC_COLOR_LIMIT")
    need(SCOPE not in project.scopes,"DYNAMIC_SCOPE_RESERVED")

def request(project,x):
    p=project.model.get("dynamic_v1")
    need(p is not None,"DYNAMIC_NOT_CONFIGURED")
    need(type(x) is dict and set(x) in ({"mesh","indices","rings","type"},{"mesh","indices","rings","type","key"},{"mesh","indices","rings","type","attribute","domain"}),"DYNAMIC_REQUEST")
    need(x["mesh"] in p["meshes"] and x["type"] in (("mesh_vertex","shape_key","color") if p.get("allow_color") else ("mesh_vertex","shape_key")),"DYNAMIC_MESH_TYPE")
    need((x["type"]=="shape_key")==("key" in x) and ("key" not in x or type(x["key"]) is str),"DYNAMIC_KEY")
    need((x["type"]=="color")==("attribute" in x) and ("attribute" not in x or (type(x["attribute"]) is str and x["attribute"] and x["domain"] in ("POINT","CORNER"))),"DYNAMIC_COLOR_SELECTOR")
    ids=x["indices"]
    need(type(ids) is list and 1<=len(ids)<=p["max_edit"] and all(type(i) is int and i>=0 for i in ids) and len(set(ids))==len(ids),"DYNAMIC_INDICES")
    need(type(x["rings"]) is int and 1<=x["rings"]<=p["max_rings"],"DYNAMIC_RING_LIMIT")
    return dict(x,indices=sorted(ids))

def locks(project,plan):
    p=project.model["dynamic_v1"];q=request(project,plan["request"])
    need(plan["version"]==1 and plan["topology"]==p["meshes"][q["mesh"]]["topology"],"DYNAMIC_PLAN")
    h=plan["halo"]
    need(type(h) is list and h==sorted(set(h)) and (q.get("domain")=="CORNER" or set(q["indices"])<=set(h)) and len(h)<=p["max_halo"],"DYNAMIC_HALO")
    result={"point:mesh-point:"+q["mesh"]+":"+str(i) for i in h}|{"dynamic:"+sha(data(q))}
    if q["type"]=="color":result.add("data:color:"+q["mesh"]+":"+q["attribute"])
    return result

def recorded(project,plan):
    return sorted(x for x in locks(project,plan) if not x.startswith("point:"))

class Dynamic:
    def __init__(self,project,model):
        self.project=project;self.model=model;validate_policy(project)
    def run(self,pointer,action,**kwargs):
        self.model.verify_file(pointer)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);r=root/"request.json";out=root/"receipt.json"
            args={"action":action,"receipt":str(out),"policy":self.project.model["dynamic_v1"],"basis":pointer,**kwargs}
            r.write_bytes(data(args))
            runner=Path(__file__).with_name("dynamic_vertex_runner.py")
            p=subprocess.run(["blender","-b","--disable-autoexec","-t","2",str(self.model.path(pointer)),"--python-exit-code","2","-P",str(runner),"--",str(r)],capture_output=True,text=True,timeout=240)
            if p.returncode or not out.is_file():
                msg=(p.stderr or p.stdout)[-1800:]
                if "DYNAMIC_HAIR_DEPENDENCY" in msg:raise ValueError("DYNAMIC_HAIR_DEPENDENCY: nearby hair or unsupported attachment; whole_blend required")
                if "DYNAMIC_REBASE_CONFLICT" in msg:raise ValueError("REBASE_CONFLICT DYNAMIC_HALO")
                raise ValueError("DYNAMIC_FAILED "+msg)
            self.model.verify_file(pointer)
            return jsonfile(out)
    def prepare(self,pointer,req):
        req=request(self.project,req)
        plan=self.run(pointer,"prepare",request=req)
        locks(self.project,plan)
        return plan
    def validate_plan(self,plan,pointer=None):
        need(type(plan) is dict and set(plan)=={"version","basis","request","topology","halo","dependency","clearance_mm"},"DYNAMIC_PLAN_SCHEMA")
        need(pointer is None or plan["basis"]==pointer,"DYNAMIC_PLAN_BASIS")
        self.model.validate(plan["basis"])
        locks(self.project,plan)
        need(self.prepare(plan["basis"],plan["request"])==plan,"DYNAMIC_PLAN_MISMATCH")
    def proposal(self,base,plan,desired):
        self.validate_plan(plan,base)
        return self.run(base,"proposal",plan=plan,desired=desired)
    def validate(self,base,plan,patch):
        self.validate_plan(plan,base)
        need(type(patch) is dict and set(patch)=={"version","base","plan","operations"} and patch["version"]==2 and patch["base"]==base and patch["plan"]==plan,"DYNAMIC_PATCH_BASIS")
        self.run(base,"validate",plan=plan,patch=patch)
        return {"dynamic_vertices"}
    def apply(self,base,latest,plan,patch,output):
        self.validate(base,plan,patch)
        need(not Path(output).exists(),"OUTPUT_EXISTS")
        try:current=self.prepare(latest,plan["request"])
        except ValueError as e:raise ValueError("REBASE_CONFLICT DYNAMIC_DEPENDENCY "+str(e)) from e
        need(current["topology"]==plan["topology"] and current["halo"]==plan["halo"] and current["dependency"]==plan["dependency"],"REBASE_CONFLICT DYNAMIC_HALO")
        return self.run(latest,"apply",plan=plan,patch=patch,output=str(output))

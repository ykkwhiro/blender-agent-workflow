"""Per-ticket dynamically guarded existing mesh vertices. No pre-listed vertex IDs."""
import math,re,subprocess,tempfile
from pathlib import Path
from studio.api import data,digest,jsonfile,need,sha

SCOPE="dynamic_vertices"
def validate_policy(project):
    p=project.model.get("dynamic_v1")
    if p is None:return
    need(type(p) is dict and {"meshes","max_edit","max_halo","max_rings","max_change","hair_clearance"}<=set(p)<={"meshes","max_edit","max_halo","max_rings","max_change","hair_clearance","allow_color","max_color_change","local_color_locks","max_color_edit"},"DYNAMIC_POLICY")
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
    need(type(p.get("local_color_locks",False)) is bool and (not p.get("local_color_locks") or p.get("allow_color")),"DYNAMIC_LOCAL_COLOR_POLICY")
    need(type(p.get("max_color_edit",p["max_edit"])) is int and 1<=p.get("max_color_edit",p["max_edit"])<=min(2048,p["max_halo"])
         and ("max_color_edit" not in p or p.get("local_color_locks")),"DYNAMIC_LOCAL_COLOR_SIZE")
    need(SCOPE not in project.scopes,"DYNAMIC_SCOPE_RESERVED")

def request(project,x):
    p=project.model.get("dynamic_v1")
    need(p is not None,"DYNAMIC_NOT_CONFIGURED")
    need(type(x) is dict and set(x) in ({"mesh","indices","rings","type"},{"mesh","indices","rings","type","key"},{"mesh","indices","rings","type","attribute","domain"}),"DYNAMIC_REQUEST")
    need(x["mesh"] in p["meshes"] and x["type"] in (("mesh_vertex","shape_key","color") if p.get("allow_color") else ("mesh_vertex","shape_key")),"DYNAMIC_MESH_TYPE")
    need((x["type"]=="shape_key")==("key" in x) and ("key" not in x or type(x["key"]) is str),"DYNAMIC_KEY")
    need((x["type"]=="color")==("attribute" in x) and ("attribute" not in x or (type(x["attribute"]) is str and x["attribute"] and x["domain"] in ("POINT","CORNER"))),"DYNAMIC_COLOR_SELECTOR")
    ids=x["indices"]
    limit=p.get("max_color_edit",p["max_edit"]) if x["type"]=="color" and p.get("local_color_locks") else p["max_edit"]
    need(type(ids) is list and 1<=len(ids)<=limit and all(type(i) is int and i>=0 for i in ids) and len(set(ids))==len(ids),"DYNAMIC_INDICES")
    need(type(x["rings"]) is int and 1<=x["rings"]<=p["max_rings"],"DYNAMIC_RING_LIMIT")
    return dict(x,indices=sorted(ids))

def contract(project):
    p=project.model["dynamic_v1"]
    out={"mesh":sorted(p["meshes"]),"indices":"ordered existing vertex IDs; CORNER uses actual loop IDs", "rings":"1..max_rings",
         "type":"mesh_vertex or shape_key"+(" or color" if p.get("allow_color") else ""),
         "key":"existing relative shape key if shape_key","max_edit":p["max_edit"],"max_halo":p["max_halo"]}
    if p.get("allow_color"):
        out.update(attribute="existing FLOAT_COLOR attribute",domain=["POINT","CORNER"],max_color_edit=p.get("max_color_edit",p["max_edit"]),
                   local_color_locks=bool(p.get("local_color_locks")))
        if p.get("local_color_locks"):out["preferred_color_scope"]="Use dynamic_vertices with exact actual IDs for localized edits; reserve a whole static color scope only for an intentional full-attribute operation. Unknown selectors or dependencies require registration/research, not whole_blend fallback."
    return out

def local_color(p,q):
    return bool(p.get("local_color_locks") and q["type"]=="color")

def local_prefix(mesh):return "local-color:"+sha(data(mesh))+":"
def read_prefix(key):return "read-resource:"+sha(data(key))+":"
def mesh_read_prefix(mesh):return "read-mesh-geometry:"+sha(data(mesh))+":"
def mesh_write_prefix(mesh):return "point:mesh-geometry:"+sha(data(mesh))+":"

def validate_footprint(project,plan):
    p=project.model["dynamic_v1"];q=request(project,plan["request"])
    local=local_color(p,q) and plan["version"]==2
    need(plan["version"] in (1,2) and (plan["version"]!=2 or local) and plan["topology"]==p["meshes"][q["mesh"]]["topology"],"DYNAMIC_PLAN")
    h=plan["halo"]
    need(type(h) is list and h==sorted(set(h)) and all(type(i) is int and i>=0 for i in h)
         and (q.get("domain")=="CORNER" or set(q["indices"])<=set(h)) and len(h)<=p["max_halo"],"DYNAMIC_HALO")
    if local:
        lock_halo=plan["lock_halo"];read=plan["read_resources"]
        need(type(lock_halo) is list and lock_halo==sorted(set(lock_halo)) and all(type(i) is int and i>=0 for i in lock_halo)
             and set(h)<=set(lock_halo) and len(lock_halo)<=p["max_halo"],"DYNAMIC_LOCK_HALO")
        need(type(read) is list and read==sorted(set(read)) and len(read)<=256 and all(type(k) is str and k.startswith(("block:","dependency:uv:","data:object_transform:")) for k in read),"DYNAMIC_READ_RESOURCES")
    return q,local

def locks(project,plan):
    q,local=validate_footprint(project,plan)
    lock_halo=plan["lock_halo"] if local else plan["halo"]
    read=plan.get("read_resources")
    tag=sha(data(q))
    result={"point:mesh-point:"+q["mesh"]+":"+str(i) for i in lock_halo}|{"dynamic:"+tag}
    if q["type"]!="color":result.update(mesh_write_prefix(q["mesh"])+str(i) for i in lock_halo)
    if q["type"]=="color":
        if local:
            result.add(local_prefix(q["mesh"])+tag)
            result.update(read_prefix(k)+tag for k in read)
        else:result.add("data:color:"+q["mesh"]+":"+q["attribute"])
    return result

def conflicts(project,one,other):
    """Shared read markers are unique per footprint; conflict only with the
    exact corresponding writer. Keep all old whole static color selectors
    exclusive against any local color on the same mesh (domain unknown).
    """
    for writers,readers in ((one,other),(other,one)):
        read_hashes={x.split(":",2)[1] for x in readers if x.startswith("read-resource:")}
        local_meshes={x.split(":",2)[1] for x in readers if x.startswith("local-color:")}
        mesh_reads={x.split(":",2)[1] for x in readers if x.startswith("read-mesh-geometry:")}
        if mesh_reads and any((k.startswith("point:mesh-geometry:") and k.split(":",3)[2] in mesh_reads)
                              or (k.startswith("block:Mesh:") and sha(data(k[len("block:Mesh:"):])) in mesh_reads) for k in writers):return True
        if read_hashes and any(sha(data(k)) in read_hashes for k in writers if k.startswith(("block:","dependency:uv:","data:object_transform:"))):return True
        if not local_meshes:continue
        for spec in project.model.get("resources",{}).values():
            if spec["type"]=="color" and "data:color:"+spec["data"]+":"+spec["attribute"] in writers and sha(data(spec["data"])) in local_meshes:return True
        # Older whole dynamic color plans may lack a static selector. Resolve
        # exact mesh name from trusted dynamic policy, not split mesh/attr on ':' .
        for mesh in project.model.get("dynamic_v1",{}).get("meshes",{}):
            if sha(data(mesh)) in local_meshes and any(k.startswith("data:color:"+mesh+":") for k in writers):return True
    return False

def recorded(project,plan):
    return sorted(x for x in locks(project,plan) if not x.startswith("point:"))

def upgraded_policy(old,new):
    """Only additive local-color enablement; no old mesh/limit rewrite."""
    a=dict(old)
    if not a.get("allow_color") and new.get("allow_color"):
        a["allow_color"]=True
        if "max_color_change" in new:a["max_color_change"]=new["max_color_change"]
    if not a.get("local_color_locks") and new.get("local_color_locks"):
        a["local_color_locks"]=True
        if "max_color_edit" in new:a["max_color_edit"]=new["max_color_edit"]
    return a==new and a!=old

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
                if "DYNAMIC_HAIR_DEPENDENCY" in msg:raise ValueError("DYNAMIC_HAIR_DEPENDENCY: nearby hair or unsupported attachment; jointly proven scope required, explicit whole fallback only when genuinely necessary")
                if "DYNAMIC_REBASE_CONFLICT" in msg:raise ValueError("REBASE_CONFLICT DYNAMIC_HALO")
                raise ValueError("DYNAMIC_FAILED "+msg)
            self.model.verify_file(pointer)
            return jsonfile(out)
    def prepare(self,pointer,req):
        req=request(self.project,req)
        plan=self.run(pointer,"prepare",request=req)
        validate_footprint(self.project,plan)
        return plan
    def validate_plan(self,plan,pointer=None):
        need(type(plan) is dict and set(plan)==({"version","basis","request","topology","halo","dependency","clearance_mm"}|
            ({"lock_halo","read_resources"} if plan.get("version")==2 else set())),"DYNAMIC_PLAN_SCHEMA")
        need(pointer is None or plan["basis"]==pointer,"DYNAMIC_PLAN_BASIS")
        self.model.validate(plan["basis"])
        validate_footprint(self.project,plan)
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
        if latest==base:
            return self.run(base,"apply",plan=plan,patch=patch,output=str(output))
        try:current=self.prepare(latest,plan["request"])
        except ValueError as e:raise ValueError("REBASE_CONFLICT DYNAMIC_DEPENDENCY "+str(e)) from e
        need(all(current.get(k)==plan.get(k) for k in ("version","topology","halo","dependency","lock_halo","read_resources")),"REBASE_CONFLICT DYNAMIC_HALO")
        return self.run(latest,"apply",plan=plan,patch=patch,output=str(output))

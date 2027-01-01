"""Typed Blender delta adapter. The only accepted worker output is a JSON edit log.

No worker .blend is ever imported. Unsupported types fail closed; prepare a new
explicit adapter for topology, materials, animation or arbitrary data blocks.
"""
import re, subprocess, tempfile, os, math
from pathlib import Path
from copy import deepcopy
from studio.api import data, sha, digest, jsonfile, need
from .delta_ranges import indices

from . import blender_blocks as blocks, legacy_curve_points as legacy
TYPES={"mesh_vertex","shape_key","color","hair_point","object_location","object_transform",legacy.TYPE}|blocks.TYPES

def validate_config(project):
    m=project.model
    resources=m.get("resources")
    need(type(resources)==dict and (resources or m.get("dynamic_v1")),"DELTA_RESOURCES")
    policy=m.get("geometry_v1")
    if "geometry_v1" in m:
        need(type(policy)==dict and set(policy)=={"regions","origin","topology","protected"}
             and all(re.fullmatch("[a-f0-9]{64}",policy[k]) for k in ("topology","protected"))
             and policy["regions"]==sorted(set(policy["regions"])) and policy["regions"],
             "GEOMETRY_POLICY")
        mesh={k for k,s in resources.items() if s["type"]=="mesh_vertex"}
        need(mesh=={r+":xyz" for r in policy["regions"]} and
             all(project.scopes[r]==[r+":xyz"] for r in policy["regions"]) and
             all(s["type"] in ("mesh_vertex","color","hair_point","material","image","hair_curves","object","object_location","object_transform",legacy.TYPE) for s in resources.values()),
             "GEOMETRY_RESOURCES")
        for k in mesh:
            s=resources[k]
            need(0<s["max_change"]<=0.00025 and len(indices(s["indices"]))<=128
                 and k[:-4] in s["groups"], "GEOMETRY_LIMIT")
    for key,s in resources.items():
        need(re.fullmatch(r"[A-Za-z0-9_.:-]+",key) and type(s)==dict and s.get("type") in TYPES,"DELTA_TYPE")
        typ=s["type"]
        if typ in blocks.TYPES:
            blocks.block_schema(s)
            if typ=="object":need(not any(t["type"] in ("object_location","object_transform") and t["data"]==s["data"] for t in resources.values()),"OBJECT_NATIVE_TRANSFORM_SCOPE_OVERLAP")
            if typ=="hair_curves":
                need(not any(t["type"]=="hair_point" and t["data"]==s["data"] for t in resources.values()),"HAIR_NATIVE_POINT_SCOPE_OVERLAP")
            need(type(s["groups"]) is list and s["groups"] and all(type(g) is str and g for g in s["groups"]),"DELTA_DEPENDENCIES")
            continue
        required={"type","data","indices","max_change","groups"}
        if typ not in ("object_location","object_transform"): required.add("users")
        if typ=="object_transform" and "dependencies" in s:
            required.add("dependencies")
            need(type(s["dependencies"]) is list and s["dependencies"]==sorted(set(s["dependencies"])),"OBJECT_DEPENDENCIES")
        if typ=="shape_key": required.add("key")
        if typ==legacy.TYPE:
            required.add("max_radius_change")
            if "read_resources" in s:required.add("read_resources")
            if "read_meshes" in s:required.add("read_meshes")
            if "anchor_mode" in s:required.add("anchor_mode")
            legacy.validate_spec(s)
            for k,t in resources.items():
                if k==key or t["type"]!=legacy.TYPE or t["data"]!=s["data"]:continue
                need(t["users"]==s["users"] and set(indices(s["indices"])).isdisjoint(indices(t["indices"])),"LEGACY_CURVE_SELECTOR_OVERLAP")
        if typ=="color": required.add("attribute")
        if typ=="hair_point" and "identity" in s:
            required.add("identity")
            need(s["identity"] in ("explicit_id","anchored_index"),"CURVE_IDENTITY")
        need(set(s)==required and isinstance(s["data"],str) and s["data"],"DELTA_SELECTOR")
        indices(s["indices"])
        need(type(s["max_change"]) in (int,float) and 0<s["max_change"]<100,"DELTA_LIMIT")
        need(type(s["groups"])==list and s["groups"] and all(isinstance(g,str) and g for g in s["groups"]),"DELTA_DEPENDENCIES")
        if typ not in ("object_location","object_transform"):
            need(type(s["users"])==list and s["users"] and all(isinstance(n,str) and n for n in s["users"]) and len(set(s["users"]))==len(s["users"]),"DELTA_USERS")
        # Vertex/key closures overlap at same vertex; lock by mesh+vertex in all such cases.
        if typ in ("object_location","object_transform"): need(s["indices"]==[0],"DELTA_OBJECT_INDEX")
    need(set().union(*(set(v) for v in project.scopes.values()))==set(resources),"DELTA_SCOPE_RESOURCES")

def resource_locks(s):
    typ=s["type"]
    # Hair curves and color attributes are reserved as whole existing data
    # blocks (safe conservative granularity). Mesh points share key closures.
    if typ in ("object_location","object_transform"):
        out={"data:object_transform:"+s["data"]}|{"block:"+x for x in s.get("dependencies",[])}
    elif typ==legacy.TYPE:
        # One exclusive Curve data lock; shared materials are immutable read
        # guards checked at rebase, not falsely shared write locks.
        out={"data:legacy_curve_point:"+s["data"]}|{"data:object_transform:"+n for n in s["users"]}
        if "read_resources" in s:
            from .dynamic_vertices import read_prefix,mesh_read_prefix
            out.update(read_prefix(k)+sha(data([typ,s["data"]])) for k in s["read_resources"])
            out.update(mesh_read_prefix(k)+sha(data([typ,s["data"]])) for k in s.get("read_meshes",[]))
    elif typ in blocks.TYPES:
        out={"block:"+blocks.token(typ,s["data"])}|{"block:"+x for x in s["dependencies"]}|{"dependency:"+x for x in s["uv_groups"]}
        if typ=="hair_curves":out.add("data:hair_point:"+s["data"])
        if typ=="object":out.add("data:object_transform:"+s["data"])
    elif typ in ("mesh_vertex","shape_key"):
        from .dynamic_vertices import mesh_write_prefix
        out={"point:mesh-point:"+s["data"]+":"+str(i) for i in indices(s["indices"])}|{mesh_write_prefix(s["data"])+str(i) for i in indices(s["indices"])}
    elif typ=="color":
        out={"data:color:"+s["data"]+":"+s["attribute"]}
    else:
        out={"data:"+typ+":"+s["data"]}
    return out|{"dependency:"+g for g in s["groups"]}

def locks(project, scope):
    resources=project.model["resources"]
    keys={k for s in scope for k in project.scopes[s]}
    out={"res:"+k for k in keys}
    for k in keys:
        s=resources[k];out.update(resource_locks(s))
        # Existing geometry-v1 requires POINT color attributes. Share their
        # exact mesh IDs with dynamic halo locks rather than relying only on
        # post-hoc conflict detection.
        if project.model.get("dynamic_v1") and project.model.get("geometry_v1") and s["type"]=="color":
            out.update("point:mesh-point:"+s["data"]+":"+str(i) for i in indices(s["indices"]))
    return sorted(out)

class Delta:
    def __init__(self, project, model):
        self.project=project; self.model=model
        validate_config(project)
        self.resources=project.model["resources"]
        self._state_cache={}
    def run(self, pointer, operations=None, output=None, *, comparison_base=None):
        self.model.verify_file(pointer)
        path=self.model.path(pointer)
        key=pointer["model_sha256"]
        if operations is None and key in self._state_cache: return deepcopy(self._state_cache[key])
        out=self._invoke(path,operations,output,comparison_base=comparison_base)
        self.model.verify_file(pointer)
        if operations is None: self._state_cache[key]=deepcopy(out)
        return out
    def verify_whole_texts(self, basis, candidate):
        """Bind hybrid whole-file edits to the immutable input, even without geometry_v1."""
        def fingerprint(pointer):
            self.model.verify_file(pointer)
            value=self._invoke(self.model.path(pointer),texts=True)
            self.model.verify_file(pointer)
            return value
        need(fingerprint(basis)==fingerprint(candidate),"BLOCK_TEXT_CHANGED")

    def whole_guard(self, pointer):
        need(self.project.hybrid and "geometry_v1" in self.project.model,"NO_GUARD")
        self.model.verify_file(pointer)
        guard = self._invoke(self.model.path(pointer),capture=True)
        self.model.verify_file(pointer)
        return guard

    def _invoke(self,path,operations=None,output=None,*,capture=False,texts=False,block_extract=None,legacy_extract=None,comparison_base=None):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            args={"action":"inspect" if operations is None else "apply","resources":self.resources,
                  "operations":operations,"receipt":str(root/"receipt.json"),"output":str(output)}
            if comparison_base is not None:args["comparison_base"]=comparison_base
            if block_extract is not None:
                args["action"]="block_extract"
                args.update(block_extract)
            if legacy_extract is not None:
                args["action"]="legacy_extract"
                args.update(legacy_extract)
            policy=self.project.model.get("geometry_v1")
            if self.project.model.get("dynamic_v1"):args["dynamic_v1"]=self.project.model["dynamic_v1"]
            if policy:
                args["geometry_v1"]=dict(policy,protected=getattr(self.model,"protected",policy["protected"]))
                if capture:
                    args["action"]="exclusive_guard"
            if texts:args["action"]="text_guard"
            request=root/"request.json"; request.write_bytes(data(args))
            runner=Path(__file__).with_name("blender_delta_runner.py")
            result=subprocess.run(["blender","-b","--disable-autoexec","-t","1",str(path),"--python-exit-code","2","--python",str(runner),"--",str(request)],capture_output=True,text=True,timeout=180)
            if result.returncode and "HAIR_GEOMETRY_REBASE_CONFLICT" in result.stdout+result.stderr:raise ValueError("REBASE_CONFLICT HAIR_GEOMETRY_DEPENDENCY")
            if policy and result.returncode and "DIRTY_GEOMETRY_DEPENDENCY" in result.stdout+result.stderr:
                raise ValueError("REBASE_CONFLICT DIRTY_GEOMETRY_DEPENDENCY")
            need(result.returncode==0 and (root/"receipt.json").is_file(),"BLENDER_DELTA_FAILED "+(result.stderr or result.stdout)[-1500:])
            return jsonfile(root/"receipt.json")["protected" if capture else "state"]
    def preflight(self, basis):
        state=self.run(basis)
        return {"adapter":"typed_blender_v1","basis":basis,"resource_count":len(state),
                "types":sorted({s["type"] for s in self.resources.values()}),"state_sha256":sha(data(state))}
    def address(self,base,k,i):
        policy=self.project.model.get("geometry_v1")
        if policy and self.resources[k]["type"]=="mesh_vertex":
            return {"vertex_id":sha(data([policy,base,k,i]))}
        return {}

    def proposal(self, base, scope, desired):
        """Trusted extraction of old values for a typed worker intent log."""
        state=self.run(base)
        need(type(desired)==list and desired,"EMPTY_DELTA")
        ops=[]
        for change in desired:
            need(type(change)==dict and set(change)=={"resource","index","value"},"UNKNOWN_EDIT")
            k=change["resource"]; i=change["index"]
            need(k in self.resources and self.resources[k]["type"] not in blocks.TYPES,"BLOCK_EXTRACT_REQUIRED")
            need(k in state and type(i)==int and str(i) in state[k]["values"],"OUTSIDE_SCOPE")
            ops.append(change|self.address(base,k,i)|{"guard":state[k]["guard"],"old":state[k]["values"][str(i)]})
        patch={"version":1,"base":base,"operations":ops}
        self.validate(base,scope,patch,state=state)
        return patch
    def extract(self,base,scope,worker_file,worker_sha):
        """Read untrusted worker file as a proposal, not as an import candidate.
        Reconstruct all supported declared edits; abort on known outside or
        inconsistent changes. Unmodeled data are never carried into integration.
        """
        worker_file=Path(worker_file)
        need(worker_file.is_absolute() and worker_file.resolve(strict=True)==worker_file and worker_file.is_file()
             and digest(worker_file)==worker_sha,"WORKER_FILE_HASH")
        scopes=self.project.scopes_list(scope)
        allowed={k for sc in scopes for k in self.project.scopes[sc]}
        curve={k for k in allowed if self.resources[k]["type"]==legacy.TYPE}
        if curve:
            need(curve==allowed,"MIXED_LEGACY_CURVE_EXTRACTION_UNSUPPORTED")
            self.model.verify_file(base)
            ops=self._invoke(self.model.path(base),legacy_extract={"worker":str(worker_file),"worker_sha256":worker_sha,"allowed":sorted(allowed)})
            need(digest(worker_file)==worker_sha,"WORKER_FILE_CHANGED")
            self.model.verify_file(base)
            patch={"version":1,"base":base,"operations":ops}
            self.validate(base,scope,patch)
            return {"patch":patch,"known_projection_verified":True,"raw_blend_accepted":False,
                    "warning":"Only existing Curve point positions and radii are reconstructed; exact outside-scope audit required."}
        atomic={k for k in allowed if self.resources[k]["type"] in blocks.TYPES}
        if atomic:
            need(atomic==allowed,"MIXED_BLOCK_TYPED_EXTRACTION_UNSUPPORTED")
            self.model.verify_file(base)
            ops=self._invoke(self.model.path(base),block_extract={"worker":str(worker_file),"worker_sha256":worker_sha,"allowed":sorted(allowed)})
            need(digest(worker_file)==worker_sha,"WORKER_FILE_CHANGED")
            self.model.verify_file(base)
            patch={"version":1,"base":base,"operations":ops}
            self.validate(base,scope,patch)
            return {"patch":patch,"known_projection_verified":True,"raw_blend_accepted":False,
                    "warning":"Only declared native material/image blocks are reconstructed; unsupported changes cannot be carried into integration."}
        before=self.run(base); edited=self._invoke(worker_file)
        need(digest(worker_file)==worker_sha,"WORKER_FILE_CHANGED")
        need(all(edited[k]["guard"]==before[k]["guard"] for k in before),"WORKER_TOPOLOGY_OR_DEPENDENCY_CHANGED")
        desired=[];seen=set()
        allowed={k for s in self.project.scopes_list(scope) for k in self.project.scopes[s]}
        # Existing mesh primary coordinates take precedence over shape hierarchy
        # projections of the same address. Verification below checks all projections.
        for k in sorted(allowed,key=lambda k:self.resources[k]["type"]!="mesh_vertex"):
            spec=self.resources[k]; typ=spec["type"]
            for i,original in before[k]["values"].items():
                current=edited[k]["values"][i]
                a,b=(original[0],current[0]) if typ in ("mesh_vertex","shape_key") else (original,current)
                if a==b: continue
                fam="mesh-point" if typ in ("mesh_vertex","shape_key") else ("object_transform" if typ in ("object_location","object_transform") else typ)
                addr=(fam,spec["data"],spec.get("attribute"),int(i))
                if addr in seen: continue
                seen.add(addr);desired.append({"resource":k,"index":int(i),"value":b})
        need(desired,"NO_SUPPORTED_CHANGE")
        patch=self.proposal(base,scope,desired)
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/"reconstructed.blend"
            replay=self.run(base,patch["operations"],dest)
            def close(a,b):
                if isinstance(a,dict):return a.keys()==b.keys() and all(close(a[k],b[k]) for k in a)
                if isinstance(a,list):return len(a)==len(b) and all(close(x,y) for x,y in zip(a,b))
                if type(a)==float:return isinstance(b,(int,float)) and math.isclose(a,b,abs_tol=1e-6,rel_tol=1e-6)
                return a==b
            need(close(replay,edited),"KNOWN_OUTSIDE_SCOPE_OR_INCONSISTENT_EDIT")
        return {"patch":patch,"known_projection_verified":True,"raw_blend_accepted":False,
                "warning":"Only declared typed values were reconstructed. Unmodeled raw changes are NOT verified or carried; review the reconstructed artifact."}
    def validate(self, base, scope, patch, state=None):
        need(type(patch)==dict and set(patch)=={"version","base","operations"} and patch["version"]==1 and patch["base"]==base,"PATCH_BASIS")
        allowed={k for s in self.project.scopes_list(scope) for k in self.project.scopes[s]}
        state=self.run(base) if state is None else state
        ops=patch["operations"]
        need(type(ops)==list and ops and len(ops)<=100000,"EMPTY_OR_OVERSIZE_DELTA")
        seen=set()
        changed=set()
        for op in ops:
            need(type(op)==dict,"UNKNOWN_EDIT")
            k=op["resource"]; i=op["index"]
            need(k in allowed and type(i)==int and str(i) in state[k]["values"],"OUTSIDE_SCOPE")
            binding=self.address(base,k,i)
            need(all(op.get(key)==val for key,val in binding.items()),"REBASE_CONFLICT VERTEX_ID")
            need(set(op)=={"resource","index","guard","old","value"}|set(binding),"UNKNOWN_EDIT")
            s=self.resources[k]
            family="mesh-point" if s["type"] in ("mesh_vertex","shape_key") else ("object_transform" if s["type"] in ("object_location","object_transform") else s["type"])
            addr=(family,s["data"],s.get("attribute"),i)
            need(addr not in seen,"OVERLAPPING_DELTA"); seen.add(addr)
            need(op["guard"]==state[k]["guard"] and op["old"]==state[k]["values"][str(i)],"OLD_VALUE_OR_DEPENDENCY_CHANGED")
            if s["type"] in blocks.TYPES:
                need(i==0,"BLOCK_INDEX")
                blocks.payload(op["value"])
                need(op["value"]["semantic"]!=op["old"],"NO_CHANGE")
                changed.add(k);continue
            old=op["old"][0] if s["type"] in ("mesh_vertex","shape_key") else op["old"]
            value=op["value"]
            need(type(value)==list and len(value)==len(old) and all(type(v) in (int,float) and math.isfinite(v) for v in value),"TYPE")
            need(value!=old,"NO_CHANGE")
            if s["type"]==legacy.TYPE:legacy.validate_value(s,old,value)
            else:need(max(abs(a-b) for a,b in zip(old,value))<=s["max_change"],"CHANGE_LIMIT")
            if s["type"]=="color": need(all(0<=x<=1 for x in value),"COLOR_BOUNDS")
            if s["type"]=="object_transform":
                need(len(value)==10 and abs(math.sqrt(sum(x*x for x in value[3:7]))-1)<1e-5 and all(.0001<=x<=1000 for x in value[7:]),"OBJECT_TRANSFORM_BOUNDS")
            if self.project.model.get("geometry_v1"):
                if s["type"]=="color": need(value[3]==old[3],"ALPHA_PROTECTED")
                if binding:
                    import struct
                    rounded=struct.unpack("3f",struct.pack("3f",*value))
                    need(0 < math.dist(old,rounded)<=s["max_change"],"GEOMETRY_DISTANCE")
            changed.add(k)
        curve=[k for k in changed if self.resources[k]["type"]==legacy.TYPE]
        need(not curve or len(curve)==len(changed),"MIXED_LEGACY_CURVE_PATCH_UNSUPPORTED")
        atomic=[k for k in changed if self.resources[k]["type"] in blocks.TYPES]
        for i,k in enumerate(atomic):
            for other in atomic[:i]:
                need(not resource_locks(self.resources[k]).intersection(resource_locks(self.resources[other])),"OVERLAPPING_BLOCK_DEPENDENCY")
        need(not atomic or len(atomic)==len(changed),"MIXED_BLOCK_TYPED_PATCH_UNSUPPORTED")
        curves=[self.resources[k]["data"] for k in changed if self.resources[k]["type"]==legacy.TYPE]
        need(len(curves)==len(set(curves)),"LEGACY_CURVE_SINGLE_SCOPE_PER_PATCH")
        return changed
    def apply(self, base, latest, scope, patch, output):
        old=self.run(base); changed=self.validate(base,scope,patch,state=old)
        if latest!=base:
            now=self.run(latest)
            # Every entire reserved resource and dependency group must be unchanged.
            lockset=set(locks(self.project,scope))
            for k,s in self.resources.items():
                affected="res:"+k in lockset or bool(resource_locks(s).intersection(lockset))
                if affected: need(old[k]==now[k],"REBASE_CONFLICT "+k)
        need(not Path(output).exists(),"OUTPUT_EXISTS")
        comparison=None
        if any(self.resources[k]["type"] in ("hair_curves",legacy.TYPE) for k in changed) and latest!=base:
            self.model.verify_file(base);comparison={"file":str(self.model.path(base)),"sha256":base["model_sha256"]}
        out=self.run(latest,patch["operations"],output,comparison_base=comparison)
        if comparison:self.model.verify_file(base)
        need(Path(output).is_file(),"OUTPUT_MISSING")
        return {"sha256":digest(output),"changed":sorted(changed),"state_sha256":sha(data(out))}

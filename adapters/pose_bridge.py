"""Private verified additive-XYZ + native packed-image pose-kit bridge.
Existing pose kit contract: rig.json, <view>-posed.npy, shoot.py. No project names.
Independent shape-key changes are rejected here; they require fresh evaluated poses.
"""
import sys,json,hashlib,shutil,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import bpy,numpy as np
from adapters import blender_blocks as blocks
from adapters.mesh_text_runner import array
from adapters import blender_delta_runner as typed
from studio.api import data,sha,digest,need,jsonfile
def h(a):return sha(a.tobytes())
def read(p,mesh,ptr,exclude):
    need(digest(p)==ptr["model_sha256"],"BRIDGE_POINTER_HASH")
    bpy.ops.wm.open_mainfile(filepath=str(p),load_ui=False,use_scripts=False)
    m=bpy.data.meshes[mesh];keys=typed.shape_chain(m)
    arrays={"vertices":array(m.vertices),**{k.name:array(k.data) for k in keys}}
    audit=blocks.model_signature(exclude);audit["meshes"][mesh].pop("xyz");audit["meshes"][mesh].pop("keys")
    image_hash={x.name:sha(x.packed_file.data) for x in bpy.data.images if x.packed_file}
    image_sem={x.name:blocks.semantic(x) for x in bpy.data.images if x.packed_file}
    return arrays,sha(data(audit)),image_hash,image_sem

def main(req):
    kit,base,cand,dest=map(Path,(req["kit"],req["base_file"],req["candidate_file"],req["output"]))
    need(not dest.exists(),"BRIDGE_OUTPUT_EXISTS")
    rig=jsonfile(kit/"rig.json");mesh=req["mesh"];oldptr=req["base"];newptr=req["candidate"]
    patches=[jsonfile(p) for p in req["patch_files"]]
    config=jsonfile(req["config"]);img_ops={};xyz=[]
    for p in patches:
        need(p["base"]==oldptr,"BRIDGE_PATCH_BASE")
        if p["version"]==2:
            need(p["plan"]["request"]["type"]=="mesh_vertex" and p["plan"]["request"]["mesh"]==mesh,"BRIDGE_SHAPE_KEY_REQUIRES_REEVALUATION")
            xyz+=p["operations"]
        else:
            for op in p["operations"]:
                s=config["model"]["resources"][op["resource"]]
                need(s["type"]=="image" and s["data"] not in img_ops,"BRIDGE_UNSUPPORTED_PATCH")
                img_ops[s["data"]]=op["value"]["semantic"]
    excluded=["image:"+x for x in img_ops]
    a,pa,ih0,is0=read(base,mesh,oldptr,excluded)
    b,pb,ih1,is1=read(cand,mesh,newptr,excluded)
    need(pa==pb,"BRIDGE_OUTSIDE_SCOPE_OR_CAMERA_CHANGED")
    need(a.keys()==b.keys() and ih0.keys()==ih1.keys(),"BRIDGE_TOPOLOGY_OR_IMAGE_NAMES")
    need(set(ih0)==set(rig["guards"]["keys"]),"BRIDGE_ORIGINAL_IMAGE_GUARD")
    need(ih0==rig["guards"]["keys"],"BRIDGE_ORIGINAL_IMAGE_SHA")
    need({n for n in ih0 if ih0[n]!=ih1[n]}.issubset(img_ops),"BRIDGE_UNAUTHORIZED_IMAGE")
    for n,s in img_ops.items():need(is1[n]==s and is0[n]!=s,"BRIDGE_IMAGE_SEMANTIC")
    delta=np.zeros_like(a["vertices"],dtype="d")
    seen=set()
    for op in xyz:
        i=op["index"]
        need(i not in seen and a["vertices"][i].tolist()==op["old"][0],"BRIDGE_DUPLICATE_OR_OLD_COORD");seen.add(i)
        delta[i]=np.array(op["value"],dtype="d")-np.array(op["old"][0],dtype="d")
    for name,x in a.items():
        g=rig["guards"] if name=="vertices" else rig["shape_keys"]
        need(h(x)==g[name],"BRIDGE_ORIGINAL_COORDINATE_GUARD")
        need(np.array_equal((x.astype("d")+delta).astype("f"),b[name]),"BRIDGE_UNAUTHORIZED_COORDINATE_OR_KEY")
        g[name]=h(b[name])
    rig["guards"]["keys"]=ih1
    dest.mkdir()
    for p in kit.iterdir():
        if p.is_file() and p.name not in ("rig.json","SHA256SUMS") and not p.name.endswith("-posed.npy"):
            shutil.copyfile(p,dest/p.name)
    for view,c in rig.items():
        if type(c) is not dict or "camera" not in c:continue
        file=view+"-posed.npy";old=np.load(kit/file,allow_pickle=False)
        moved=(old.astype("d")+delta).astype("f")
        for state,meta in c.items():
            if state=="camera":continue
            need(meta["xyz"]==h(old),"BRIDGE_POSE_SOURCE")
            meta["xyz"]=h(moved)
        np.save(dest/file,moved,allow_pickle=False)
    (dest/"rig.json").write_text(json.dumps(rig,ensure_ascii=False))
    result=dict(base=oldptr,candidate=newptr,coordinates=len(seen),image_names=sorted(img_ops),immutable=pa,
                rig_sha256=digest(dest/"rig.json"),note="additive XYZ pose approximation; camera/light unchanged, exact image hash")
    (dest/"bridge-receipt.json").write_bytes(data(result));print(result)
if __name__=="__main__":main(jsonfile(sys.argv[sys.argv.index("--")+1]))

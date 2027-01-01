"""Trusted candidate-bound render evidence; no visual verdict inference."""
import subprocess,tempfile,os,json,shutil
from pathlib import Path
from studio.api import data,digest,sha,need

def text(v):
    need(type(v) == str and 0 < len(v.strip()) <= 4096, "TEXT_REQUIRED")
    return v.strip()

def policy(project):
    cfg=project.cfg.get("quality_v1")
    if not cfg:return None
    need(set(cfg) in ({"conditions"},{"conditions","adapter"}) and type(cfg["conditions"]) is list and 1<=len(cfg["conditions"])<=12,"QUALITY_CONFIG")
    adapter=cfg.get("adapter")
    if "adapter" in cfg:
        need(type(adapter) is dict and set(adapter) in ({"argv","timeout_s"},{"argv","timeout_s","files"}) and type(adapter["argv"]) is list and adapter["argv"]
             and all(type(v) is str and v and "\x00" not in v for v in adapter["argv"])
             and type(adapter["timeout_s"]) is int and 1<=adapter["timeout_s"]<=3600,"QUALITY_ADAPTER_CONFIG")
        if "files" in adapter:
            need(type(adapter["files"]) is list and adapter["files"] and all(type(f) is dict and set(f)=={"path","sha256"} and Path(f["path"]).is_absolute() and len(f["sha256"])==64 for f in adapter["files"]),"QUALITY_ADAPTER_FILES")
    names=set()
    for c in cfg["conditions"]:
        keys={"name","scene","camera","lighting","reference","reference_sha256","percentage","samples"}
        need(set(c)==keys or adapter and set(c)==keys|{"adapter_input"} and type(c["adapter_input"]) is dict and len(data(c["adapter_input"]))<=16384,"QUALITY_CONDITION")
        name=text(c["name"]);need(name not in names and name.isalnum(),"QUALITY_NAME");names.add(name)
        for k in ("scene","camera","lighting"):text(c[k])
        need(Path(c["reference"]).is_absolute() and len(c["reference_sha256"])==64,"QUALITY_REFERENCE")
        need(type(c["percentage"]) is int and 1<=c["percentage"]<=100 and type(c["samples"]) is int and 1<=c["samples"]<=4096,"QUALITY_RENDER_SETTINGS")
    return cfg

def check_reference(c):
    p=Path(c["reference"]);need(p.is_file() and digest(p)==c["reference_sha256"],"QUALITY_REFERENCE_CHANGED")
    return p

def adapter_files(cfg):
    adapter=cfg.get("adapter")
    if adapter:
        need(shutil.which(adapter["argv"][0]),"QUALITY_ADAPTER_NOT_CONNECTED")
        for f in adapter.get("files",[]):
            p=Path(f["path"]);need(p.is_file() and digest(p)==f["sha256"],"QUALITY_ADAPTER_FILE_CHANGED")

def adapter_request(model,condition,pointer,base,candidate,job,label,path):
    return dict(contract_version=1,job=job,label=label,basis=base,candidate=candidate,
                model=pointer,model_file=str(model.path(pointer)),condition=condition,
                condition_sha256=sha(data(condition)),reference_sha256=condition["reference_sha256"],output=str(path))

def trusted_render(project,cfg,condition,pointer,base,candidate,job,label,path,script):
    """Only trusted project configuration can supply argv, never issue/worker data."""
    from .basis import ModelBasis
    model=ModelBasis(project);model.verify_file(pointer)
    adapter=cfg.get("adapter")
    condition_sha=sha(data(condition))
    if adapter:
        adapter_files(cfg)
        request=adapter_request(model,condition,pointer,base,candidate,job,label,path)
        res=subprocess.run(adapter["argv"],input=data(request),capture_output=True,timeout=adapter["timeout_s"],cwd=model.root)
        need(res.returncode==0 and len(res.stdout)<=524288,"QUALITY_ADAPTER_EXECUTION_FAILED "+res.stderr.decode(errors="replace")[-1200:])
        from studio.api import unique
        ack=json.loads(res.stdout,object_pairs_hook=unique)
        need(type(ack) is dict and set(ack)=={"contract_version","ok","model","condition_sha256","reference_sha256","output","image_sha256","capture"}
             and ack["contract_version"]==1 and ack["ok"] is True and ack["model"]==pointer
             and ack["condition_sha256"]==condition_sha and ack["reference_sha256"]==condition["reference_sha256"]
             and ack["output"]==str(path),"QUALITY_ADAPTER_RECEIPT_MISMATCH")
        adapter_files(cfg)
        capture=ack["capture"]
        need(type(capture) is dict and 0<len(data(capture))<=8192
             and all(type(capture.get(k)) is str and len(capture[k])==64 for k in ("camera_guard","light_guard","render_guard"))
             and path.is_file() and path.resolve()==path and digest(path)==ack["image_sha256"],"QUALITY_ADAPTER_IMAGES")
        execution={"adapter":"trusted-argv-v1","request_sha256":sha(data(request)),"receipt_sha256":sha(data(ack)),"returncode":res.returncode,
                   "condition_sha256":condition_sha,"model":pointer}
    else:
        with tempfile.TemporaryDirectory() as t:
            request=Path(t)/"request.json";meta=Path(t)/"capture.json"
            request.write_bytes(data(dict(output=str(path),scene=condition["scene"],camera=condition["camera"],percentage=condition["percentage"],samples=condition["samples"],metadata=str(meta))))
            res=subprocess.run(["blender","-b","-t","2","--disable-autoexec",str(model.path(pointer)),
                                "--python-exit-code","2","-P",str(script),"--",str(request)],capture_output=True,timeout=600)
            need(res.returncode==0 and meta.is_file(),"QUALITY_RENDER_FAILED "+res.stdout.decode(errors="replace")[-1200:]+res.stderr.decode(errors="replace")[-800:])
            capture=json.loads(meta.read_text())
        execution={"adapter":"named-scene-v1","returncode":res.returncode,"condition_sha256":condition_sha,"model":pointer}
    need(path.is_file() and path.resolve()==path and path.read_bytes()[:8]==b"\x89PNG\r\n\x1a\n","QUALITY_RENDER_FAILED")
    model.verify_file(pointer);check_reference(condition)
    return {"file":str(path),"sha256":digest(path),"capture":capture,"execution":execution}

def capture(project,job,base,candidate):
    from .basis import ModelBasis
    cfg=policy(project);need(cfg,"QUALITY_CONFIG_REQUIRED")
    model=ModelBasis(project);folder=model.root/"review-evidence"/job
    folder.mkdir(parents=True,mode=0o700,exist_ok=False)
    need(folder.resolve()==folder,"QUALITY_PATH")
    rows=[];script=Path(__file__).resolve().parents[1]/"adapters/blender_render_runner.py"
    for c in cfg["conditions"]:
        check_reference(c)
        row={"condition":c.copy(),"images":{}}
        for label,pointer in (("basis",base),("candidate",candidate)):
            p=folder/(c["name"]+"-"+label+".png")
            row["images"][label]=trusted_render(project,cfg,c,pointer,base,candidate,job,label,p,script)
        need(row["images"]["basis"]["capture"]==row["images"]["candidate"]["capture"],"QUALITY_CAMERA_LIGHT_MISMATCH")
        rows.append(row)
    receipt=dict(basis=base,candidate=candidate,policy=sha(data(cfg)),conditions=rows,job=job)
    check(project,receipt,base,candidate,job)
    return receipt

def check(project,receipt,base,candidate,job):
    from .basis import ModelBasis
    cfg=policy(project);need(cfg and receipt and receipt["basis"]==base and receipt["candidate"]==candidate
                             and receipt["job"]==job and receipt["policy"]==sha(data(cfg)),"QUALITY_RECEIPT_REQUIRED")
    adapter_files(cfg)
    model=ModelBasis(project);model.verify_file(base);model.verify_file(candidate)
    need([r["condition"] for r in receipt["conditions"]]==cfg["conditions"],"QUALITY_CONDITIONS_CHANGED")
    folder=model.root/"review-evidence"/job
    for r in receipt["conditions"]:
        check_reference(r["condition"])
        need(set(r["images"])=={"basis","candidate"} and r["images"]["basis"]["capture"]==r["images"]["candidate"]["capture"],"QUALITY_IMAGES")
        for label,img in r["images"].items():
            e=img["execution"]
            need(e["model"]==(base if label=="basis" else candidate) and e["returncode"]==0
                 and e["condition_sha256"]==sha(data(r["condition"]))
                 and e["adapter"]==("trusted-argv-v1" if cfg.get("adapter") else "named-scene-v1"),"QUALITY_EXECUTION_RECEIPT")
            p=Path(img["file"])
            if cfg.get("adapter"):
                condition=r["condition"];pointer=base if label=="basis" else candidate
                request=adapter_request(model,condition,pointer,base,candidate,job,label,p)
                ack=dict(contract_version=1,ok=True,model=pointer,condition_sha256=sha(data(condition)),
                         reference_sha256=condition["reference_sha256"],output=str(p),image_sha256=img["sha256"],capture=img["capture"])
                need(e["request_sha256"]==sha(data(request)) and e["receipt_sha256"]==sha(data(ack)),"QUALITY_ADAPTER_RECEIPT")
            need(p==folder/(r["condition"]["name"]+"-"+label+".png") and p.resolve()==p and p.is_file()
                 and digest(p)==img["sha256"],"QUALITY_IMAGE_CHANGED")
    return sha(data(receipt))

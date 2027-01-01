"""Private local Blender typed intent workflow. Reads JSON stdin, no GitHub writes."""
import argparse,json,sys,subprocess,tempfile
from pathlib import Path
from .project import load
from .basis import ModelBasis
from studio.api import data,unique,need,digest
from adapters.blender_delta import Delta

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["preflight","proposal","extract","preview","render","dynamic-prepare"])
    p.add_argument("--config",required=True)
    p.add_argument("--protected",help="approved guard from the hybrid worker job (local preview only)")
    a=p.parse_args()
    project=load(a.config)
    need(project.component,"COMPONENT_ADAPTER_REQUIRED")
    x=json.load(sys.stdin,object_pairs_hook=unique)
    if a.action == "preview": need(x["latest"] == x["basis"], "STALE_BASE")
    d=Delta(project,ModelBasis(project))
    if a.protected:
        need(project.hybrid and "geometry_v1" in project.model,"UNEXPECTED_GUARD")
        d.model.protected=a.protected
    if a.action=="dynamic-prepare":
        from adapters.dynamic_vertices import Dynamic
        return Dynamic(project,ModelBasis(project)).prepare(x["basis"],x["request"])
    if a.action=="proposal" and "dynamic_plan" in x:
        from adapters.dynamic_vertices import Dynamic
        return Dynamic(project,ModelBasis(project)).proposal(x["basis"],x["dynamic_plan"],x["desired"])
    if a.action=="preview" and x.get("patch",{}).get("version")==2:
        from adapters.dynamic_vertices import Dynamic
        return Dynamic(project,ModelBasis(project)).apply(x["basis"],x["latest"],x["dynamic_plan"],x["patch"],x["output"])
    if a.action=="preflight": return d.preflight(x)
    if a.action=="proposal": return d.proposal(x["basis"],x["scope"],x["desired"])
    if a.action=="extract": return d.extract(x["basis"],x["scope"],x["worker_file"],x["worker_sha256"])
    if a.action=="render":
        pointer=x["candidate"]
        model=ModelBasis(project);model.verify_file(pointer)
        output=Path(x["output"]); need(output.is_absolute() and output.suffix.lower()==".png" and not output.exists(),"NEW_RENDER_PATH")
        with tempfile.TemporaryDirectory() as tmp:
            req=Path(tmp)/"render.json"
            req.write_bytes(data({k:x[k] for k in ("output","scene","camera","percentage","samples") if k in x}))
            script=Path(__file__).resolve().parents[1]/"adapters/blender_render_runner.py"
            result=subprocess.run(["blender","-b","-t","4","--disable-autoexec",str(model.path(pointer)),"--python-exit-code","2","--python",str(script),"--",str(req)],capture_output=True,timeout=600)
            need(result.returncode==0 and output.is_file(),"RENDER_FAILED "+result.stdout.decode(errors="replace")[-500:])
        model.verify_file(pointer)
        return {"candidate":pointer,"image_sha256":digest(output),"output":str(output),
                "settings_override":{k:x[k] for k in ("percentage","samples","scene","camera") if k in x}}

    return d.apply(x["basis"],x["latest"],x["scope"],x["patch"],x["output"])
if __name__=="__main__":
    try: print(data(main()).decode())
    except (ValueError,OSError,KeyError,TypeError) as e:
        print(data({"error":str(e)}).decode())
        sys.exit(2)

"""Read-only check shared by serial and offline migration paths."""
import subprocess, tempfile
from pathlib import Path
from studio.api import data,need,sha,jsonfile

def pre_review(project, model, pointer):
    """Fresh read-only check. Never substitute it for the final promotion gate."""
    root=Path(__file__).resolve().parents[1]
    def version():
        return sha(data({str(p.relative_to(root)):sha(p.read_bytes()) for folder in ("adapters","workflow","studio")
                         for p in (root/folder).glob("*.py")}))
    code=version()
    result=probe(project,model,pointer,selectors_only=True,pre_review=True)
    need(code==version(),"PREFLIGHT_CODE_CHANGED")
    error=result.get("incompatible")
    if not isinstance(error,str):
        error=None
    return dict(candidate_sha256=pointer["model_sha256"],code_sha256=code,
                state_sha256=sha(data(result)),error=error,
                migration_required=error is None and any(v.get("migration_required") for v in result.values()))


def probe(project,model,pointer,*,selectors_only=False,pre_review=False):
    model.verify_file(pointer)
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp);req=p/"request.json";out=p/"receipt.json"
        req.write_bytes(data(dict(resources=project.model["resources"],receipt=str(out),selectors_only=selectors_only,
            pre_review=pre_review,allow_additions=bool(pre_review and project.hybrid and project.workflow
            and project.cfg.get("quality_v1") and "geometry_v1" not in project.model and "dynamic_v1" not in project.model))))
        script=Path(__file__).resolve().parents[1]/"adapters"/"whole_dependency_runner.py"
        res=subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(model.path(pointer)),
                            "--python-exit-code","2","-P",str(script),"--",str(req)],
                            capture_output=True,text=True,timeout=240)
        need(res.returncode==0 and out.is_file(),"DEPENDENCY_PROBE_FAILED "+(res.stderr or res.stdout)[-1800:])
        model.verify_file(pointer)
        return jsonfile(out)

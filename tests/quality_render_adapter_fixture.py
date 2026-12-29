"""Neutral independent trusted argv fixture: real Blender renders and exact receipt."""
import sys,json,subprocess,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio.api import data,digest,sha,need
x=json.load(sys.stdin);m=Path(x["model_file"]);out=Path(x["output"]);c=x["condition"]
need(digest(m)==x["model"]["model_sha256"] and sha(data(c))==x["condition_sha256"],"fixture model/condition")
need(digest(Path(c["reference"]))==x["reference_sha256"],"fixture reference")
with tempfile.TemporaryDirectory() as d:
    q=Path(d)/"request.json";meta=Path(d)/"metadata.json"
    q.write_bytes(data(dict(output=str(out),scene=c["scene"],camera=c["camera"],percentage=c["percentage"],samples=c["samples"],metadata=str(meta))))
    run=subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(m),"--python-exit-code","1","-P",str(Path(__file__).resolve().parents[1]/"adapters/blender_render_runner.py"),"--",str(q)],capture_output=True)
    need(run.returncode==0 and meta.is_file() and out.is_file(),"fixture render failed "+run.stderr.decode(errors="replace")[-1000:])
    capture=json.loads(meta.read_text())
need(digest(m)==x["model"]["model_sha256"],"fixture model changed")
print(data(dict(contract_version=1,ok=True,model=x["model"],condition_sha256=x["condition_sha256"],reference_sha256=x["reference_sha256"],output=str(out),image_sha256=digest(out),capture=capture)).decode())

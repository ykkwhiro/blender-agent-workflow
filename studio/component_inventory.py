"""Verify a private baseline hash and inventory existing editable Blender resources."""
import argparse,json,sys,tempfile,subprocess
from pathlib import Path
from .api import data,digest,jsonfile,need
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",required=True);p.add_argument("--basis",required=True);p.add_argument("--output",required=True)
    p.add_argument("--mask-mesh");p.add_argument("--mask-attribute");p.add_argument("--threshold",type=float)
    a=p.parse_args()
    path=Path(a.model).resolve(strict=True);pointer=jsonfile(a.basis)
    need(digest(path)==pointer["model_sha256"],"MODEL_HASH")
    out=Path(a.output);need(not out.exists(),"OUTPUT_EXISTS")
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp);args={"output":str(tmp/"inventory.json")}
        if a.mask_mesh or a.mask_attribute or a.threshold is not None:
            need(a.mask_mesh and a.mask_attribute and a.threshold is not None,"MASK_PARAMETERS")
            args["mask"]={"mesh":a.mask_mesh,"attribute":a.mask_attribute,"threshold":a.threshold}
        req=tmp/"request.json";req.write_bytes(data(args))
        script=Path(__file__).resolve().parents[1]/"adapters/blender_component_inventory.py"
        r=subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(path),"--python-exit-code","2","--python",str(script),"--",str(req)],capture_output=True,text=True,timeout=120)
        need(r.returncode==0,"INVENTORY_FAILED "+r.stdout[-2000:])
        result=jsonfile(tmp/"inventory.json")
    need(digest(path)==pointer["model_sha256"],"MODEL_CHANGED")
    result.update(commit=pointer["commit"],sha256=pointer["model_sha256"])
    out.write_bytes(data(result))
    return {"file":str(out),"sha256":digest(out),"mesh_count":len(result["meshes"]),"hair_data_count":len(result["hair_curves"])}
if __name__=="__main__":
    try:print(data(main()).decode())
    except (ValueError,OSError,KeyError) as e:print(data({"error":str(e)}).decode());sys.exit(2)

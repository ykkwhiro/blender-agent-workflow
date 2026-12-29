"""Read-only inventory for composing explicit component resource configuration."""
import bpy,json,sys
from collections import Counter
from pathlib import Path
def attr(x):return {"name":x.name,"domain":x.domain,"data_type":x.data_type,"count":len(x.data)}
def item(m):
    k=m.shape_keys
    return {"name":m.name,"vertices":len(m.vertices),"users":m.users,"color_attributes":[attr(x) for x in m.color_attributes],
      "attributes":[attr(x) for x in m.attributes],"shape_keys":None if not k else
      {"use_relative":k.use_relative,"blocks":[{"name":x.name,"relative":x.relative_key.name,"count":len(x.data)} for x in k.key_blocks]}}
result={
    "objects":[{"name":o.name,"data":o.data.name if o.data else None,"type":o.type} for o in bpy.data.objects],
    "meshes":[item(m) for m in bpy.data.meshes],
    "hair_curves":[{"name":c.name,"points":len(c.points),"curves":len(c.curves),
       "points_per_curve":dict(Counter(str(len(x.points)) for x in c.curves)),
       "surface":c.surface.name if c.surface else None,"attributes":[attr(x) for x in c.attributes]} for c in bpy.data.hair_curves]
}
# Optional named FLOAT POINT attribute mask, not a hardcoded project policy.
args=json.loads(Path(sys.argv[sys.argv.index("--")+1]).read_text())
if args.get("mask"):
    s=args["mask"];m=bpy.data.meshes[s["mesh"]];mask=m.attributes[s["attribute"]]
    if mask.domain!="POINT" or mask.data_type!="FLOAT":raise ValueError("MASK_TYPE")
    result["selected_indices"]=[i for i,v in enumerate(mask.data) if v.value>s["threshold"]]
Path(args["output"]).write_text(json.dumps(result,ensure_ascii=False))

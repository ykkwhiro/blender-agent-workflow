import bpy,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio.api import data
from adapters import legacy_curve_points as legacy,blender_blocks as blocks
root=Path(sys.argv[-1]);bpy.ops.wm.read_factory_settings(use_empty=True);bpy.context.preferences.filepaths.save_version=0
mat=bpy.data.materials.new('Shared shader');mat.use_nodes=True
c=bpy.data.curves.new('Combined','CURVE');c.dimensions='3D'
for i in range(3):
 s=c.splines.new('POLY');s.points.add(3)
 for j,p in enumerate(s.points):p.co=((0 if i==0 else 1),0 if j==0 else (i+1)*j*.1,0.,1.);p.radius=1.
o=bpy.data.objects.new('Combined object',c);bpy.context.collection.objects.link(o);c.materials.append(mat)
main=dict(type=legacy.TYPE,data=c.name,users=[o.name],indices=[1,2,3],groups=['main'],max_change=.05,max_radius_change=.1)
side=legacy.prepare_spec(dict(type=legacy.TYPE,data=c.name,indices=[6,7,10,11],groups=['side'],max_change=.05,max_radius_change=.1,anchor_mode='first_two'))
main=legacy.with_reads(main);um,dep=blocks.graph()
ms=dict(type='material',data=mat.name,users=sorted(blocks.ident(x) for x in um.get(mat,())),dependencies=[],uv_groups=[],groups=['mat'])
(root/'specs.json').write_bytes(data(dict(main=main,side=side,mat=ms)))
bpy.ops.wm.save_as_mainfile(filepath=str(root/'seed.blend'))
c.splines[1].points[2].co.z=.01;bpy.ops.wm.save_as_mainfile(filepath=str(root/'side-worker.blend'))

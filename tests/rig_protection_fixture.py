"""Neutral Blender 4.3 fixture: protected native legacy rig, no project data.
Run: blender -b -t 2 --disable-autoexec --python-exit-code 2 -P tests/rig_protection_fixture.py
"""
import bpy, sys, tempfile, pathlib
import numpy as np
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from adapters import blender_blocks as blocks, rig_protection as guard
from adapters.mesh_text_runner import array
from adapters.dynamic_vertex_runner import plan,operations,apply_exact
from studio.api import digest
bpy.ops.wm.read_factory_settings(use_empty=True)
arm=bpy.data.armatures.new("Skeleton")
rig=bpy.data.objects.new("Rig",arm);bpy.context.collection.objects.link(rig)
bpy.context.view_layer.objects.active=rig;rig.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
bone=arm.edit_bones.new("Joint");bone.head=(0,0,0);bone.tail=(0,0,1)
bpy.ops.object.mode_set(mode='OBJECT')
# Two disjoint triangles, same mesh. Armature skin affects both.
mesh=bpy.data.meshes.new("Mesh");mesh.from_pydata([(0,0,0),(.1,0,0),(0,0,.1),(1,0,0),(1.1,0,0),(1,0,.1)],[],[(0,1,2),(3,4,5)]);mesh.update()
obj=bpy.data.objects.new("Surface",mesh);bpy.context.collection.objects.link(obj)
vg=obj.vertex_groups.new(name="Joint");vg.add(list(range(6)),1.0,'REPLACE')
mod=obj.modifiers.new("Skin",'ARMATURE');mod.object=rig
mat=bpy.data.materials.new("Paint");mat.use_nodes=True;mesh.materials.append(mat)
pb=rig.pose.bones["Joint"];pb.rotation_mode='XYZ'
pb.rotation_euler=(0,0,0);pb.keyframe_insert(data_path="rotation_euler",frame=1)
pb.rotation_euler=(0,.2,0);pb.keyframe_insert(data_path="rotation_euler",frame=5)
a=rig.animation_data.action;a.use_fake_user=True;rig.animation_data.action=None
track=rig.animation_data.nla_tracks.new();strip=track.strips.new("Motion",1,a)
rig["signal"]=0.
f=rig.driver_add('["signal"]');d=f.driver;d.type="SCRIPTED";d.expression="abs(v)"
v=d.variables.new();v.name="v";v.type="TRANSFORMS";v.targets[0].id=rig;v.targets[0].bone_target="Joint";v.targets[0].transform_type="ROT_Y";v.targets[0].transform_space="LOCAL_SPACE"
bpy.context.scene.frame_set(1)
root=pathlib.Path(tempfile.mkdtemp());bpy.context.preferences.filepaths.save_version=0
base=root/'base.blend';bpy.ops.wm.save_as_mainfile(filepath=str(base))
def sig():return blocks.model_signature()
def restore():bpy.ops.wm.open_mainfile(filepath=str(base),load_ui=False,use_scripts=False)
s=sig()
def change(label,mut):
    restore()
    mut()
    assert sig()!=s,label
    print("PROTECTED_CHANGE",label)
change("action key",lambda:setattr(bpy.data.actions[0].fcurves[0].keyframe_points[0],"co",(1,.03)))
change("bone deform",lambda:setattr(bpy.data.armatures[0].bones[0],"use_deform",False))
change("nla scale",lambda:setattr(bpy.data.objects["Rig"].animation_data.nla_tracks[0].strips[0],"scale",1.2))
change("driver space",lambda:setattr(bpy.data.objects["Rig"].animation_data.drivers[0].driver.variables[0].targets[0],"transform_space","WORLD_SPACE"))
change("skin weight",lambda:bpy.data.objects["Surface"].vertex_groups[0].add([0],.5,'REPLACE'))
change("skin modifier",lambda:setattr(bpy.data.objects["Surface"].modifiers[0],"use_deform_preserve_volume",True))
restore()
d=bpy.data.objects["Rig"].animation_data.drivers[0].driver;d.expression="unknown_function(v)"
try:sig()
except ValueError as e:assert "RIG_DRIVER_" in str(e)
else:raise AssertionError("arbitrary expression accepted")
print("UNKNOWN_DRIVER_REJECTED")
restore()
from adapters import blender_delta_runner as typed
mesh=bpy.data.meshes["Mesh"]
policy=dict(meshes={"Mesh":{"users":["Surface"],"topology":typed.hashval(typed.mesh_guard(mesh))}},max_change=.00025,max_halo=32,hair_clearance=.005,max_edit=4,max_rings=1)
basis={"commit":"0"*40,"branch":"basis/test","model_sha256":digest(base)}
jobs=[]
for i in [0,3]:
    req=dict(mesh="Mesh",type="mesh_vertex",indices=[i],rings=1)
    p,sp,get,m=plan(req,policy,basis)
    old=get(i)[0];desired=[dict(index=i,value=[old[0],old[1]+.0001,old[2]])]
    jobs.append((p,operations(p,desired,sp,get,policy)))
assert set(jobs[0][0]["halo"]).isdisjoint(jobs[1][0]["halo"])
def apply_job(job,out):
    p,ops=job
    q,sp,get,m=plan(p["request"],policy,basis)
    assert q["dependency"]==p["dependency"]
    apply_exact(m,p,sp,ops,str(out),policy)
    bpy.ops.wm.open_mainfile(filepath=str(out),load_ui=False,use_scripts=False)
restore()
apply_job(jobs[0],root/'a.blend');apply_job(jobs[1],root/'ab.blend');ab=sig()
restore()
apply_job(jobs[1],root/'b.blend');apply_job(jobs[0],root/'ba.blend');ba=sig()
assert ab==ba and ab["rig"]==s["rig"]
print("DISJOINT_ORDER_EQUAL")

# Try actual public runner entrypoints with stale plans and material extraction
# from tampered worker files. The remote weight is outside the planned halo.
import subprocess, json, os
code=pathlib.Path(__file__).resolve().parents[1]
def invoke(tag,runner,model,request,expect):
    req=root/(tag+'.request.json');receipt=root/(tag+'.receipt.json')
    req.write_text(json.dumps(dict(request,receipt=str(receipt))))
    cmd=["blender","-b",str(model),"-t","1","--disable-autoexec","--python-exit-code","2","-P",str(code/"adapters"/runner), "--",str(req)]
    r=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=90)
    assert r.returncode!=0 and expect in r.stdout and not receipt.exists(), (tag,r.returncode,r.stdout[-2000:])
    print("ENTRYPOINT_REJECTED",tag,expect,flush=True)
restore()
mat=bpy.data.materials["Paint"];um,dep=blocks.graph()
spec=dict(type="material",data="Paint",groups=["paint"],users=sorted(blocks.ident(x) for x in um[mat]),dependencies=sorted(blocks.ident(x) for x in blocks.closure(mat,dep)),uv_groups=sorted(blocks.uv_dependencies(mat,um,dep)))
p,ops=jobs[0];patch=dict(version=2,base=p["basis"],plan=p,operations=ops)
assert 3 not in p["halo"]
def vertex_parent(o):
    m=bpy.data.meshes.new("Parent geometry");m.from_pydata([(0,0,0),(1,0,0),(0,1,0)],[],[(0,1,2)])
    par=bpy.data.objects.new("Parent",m);bpy.context.collection.objects.link(par)
    o.parent=par;o.parent_type="VERTEX_3"
for tag,mutation,why in [
    ("instance",lambda o:setattr(o,"instance_type","VERTS"),"RIG_OBJECT_INSTANCE_UNSUPPORTED"),
    ("parent_type",vertex_parent,"RIG_PARENT_TYPE_UNSUPPORTED"),
    ("parent_vertices",lambda o:setattr(o,"parent_vertices",(1,2,3)),"DYNAMIC_REBASE_CONFLICT"),
    ("remote_weight",lambda o:o.vertex_groups[0].add([3],.5,'REPLACE'),"DYNAMIC_REBASE_CONFLICT"),
]:
    restore();o=bpy.data.objects["Surface"];mutation(o)
    tampered=root/(tag+'.blend');bpy.ops.wm.save_as_mainfile(filepath=str(tampered))
    invoke(tag+"-apply","dynamic_vertex_runner.py",tampered,
           dict(action="apply",basis=basis,plan=p,patch=patch,policy=policy,output=str(root/(tag+"-unexpected.blend"))),why)
    assert not (root/(tag+"-unexpected.blend")).exists()
    mat=bpy.data.materials["Paint"];mat.node_tree.nodes.get("Principled BSDF").inputs["Roughness"].default_value=.37
    worker=root/(tag+'-worker.blend');bpy.ops.wm.save_as_mainfile(filepath=str(worker))
    why_extract=why if why.startswith("RIG_") else "BLOCK_OUTSIDE_SCOPE_CHANGE"
    invoke(tag+"-extract","blender_delta_runner.py",base,
           dict(action="block_extract",resources={"paint":spec},allowed=["paint"],worker=str(worker),worker_sha256=digest(worker)),why_extract)
print("ALL_RIG_SCOPE_REJECTIONS_PASS")

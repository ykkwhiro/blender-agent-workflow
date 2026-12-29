"""Real Blender: additional declared, unused native IDs/UV must still reject."""
import sys,subprocess,unittest,shutil
from copy import deepcopy
from pathlib import Path
from dispatch_delta import ROOT,digest
from whole_dependency_test import Dependency
from studio.project import Project
from studio.whole_dependency_migration import validate_pair,probe,compare_models
class Reachability(Dependency):
 def test_reachable_only(self):
    def blender(file,script,*args):
        subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(file),"--python-exit-code","2","-P",str(script),"--",*map(str,args)],check=True,capture_output=True,timeout=60)
    blender(self.root/"seed.blend",ROOT/"tests/whole_dependency_fixture.py",self.root)
    good=self.root/"dependency-candidate.blend"
    def pointer(file,idx):
        p=dict(commit=format(idx,"x")*40,branch=self.project.branch(format(idx,"x")*32),model_sha256=digest(file))
        target=self.model.path(p);target.parent.mkdir(exist_ok=True);shutil.copyfile(file,target);return p
    a=probe(self.project,self.model,self.base)
    for idx,(name,mutation,dep,error) in enumerate([
      ("unused_image","im=bpy.data.images['NewPacked'].copy();im.name='UnusedImage';n=bpy.data.materials['MaterialA'].node_tree.nodes.new('ShaderNodeTexImage');n.image=im","image:UnusedImage","DEPENDENCY_UNREACHABLE_ADDITION"),
      ("unused_group","ng=bpy.data.node_groups.new('UnusedGroup','ShaderNodeTree');n=bpy.data.materials['MaterialA'].node_tree.nodes.new('ShaderNodeGroup');n.node_tree=ng","node_group:UnusedGroup","DEPENDENCY_UNREACHABLE_ADDITION"),
      ("unused_uv","m=bpy.data.meshes['MeshA'];old=m.uv_layers.active.name;new=m.uv_layers.new(name='UnusedUV');m.uv_layers.active=m.uv_layers[old]",None,"DEPENDENCY_UNREACHABLE_UV"),
      ("object_attr","next(n for n in bpy.data.node_groups['NewShader'].nodes if n.type=='ATTRIBUTE').attribute_type='OBJECT'",None,"DEPENDENCY_UNDECLARED_ATTRIBUTE"),
      ("instancer_attr","next(n for n in bpy.data.node_groups['NewShader'].nodes if n.type=='ATTRIBUTE').attribute_type='INSTANCER'",None,"DEPENDENCY_UNDECLARED_ATTRIBUTE"),
      ("view_layer_attr","next(n for n in bpy.data.node_groups['NewShader'].nodes if n.type=='ATTRIBUTE').attribute_type='VIEW_LAYER'",None,"DEPENDENCY_UNDECLARED_ATTRIBUTE"),
      ("instancer_uv","m=bpy.data.meshes['MeshA'];old=m.uv_layers.active.name;new=m.uv_layers.new(name='InstancerUV');m.uv_layers.active=m.uv_layers[old];t=bpy.data.node_groups['NewShader'];n=t.nodes.new('ShaderNodeUVMap');n.uv_map='InstancerUV';n.from_instancer=True;t.links.new(n.outputs['UV'],next(n for n in t.nodes if n.type=='TEX_IMAGE').inputs['Vector'])",None,"DEPENDENCY_UNREACHABLE_UV"),
      ("explicit_uv","m=bpy.data.meshes['MeshA'];old=m.uv_layers.active.name;new=m.uv_layers.new(name='UsedUV');m.uv_layers.active=m.uv_layers[old];t=bpy.data.node_groups['NewShader'];n=t.nodes.new('ShaderNodeUVMap');n.uv_map='UsedUV';t.links.new(n.outputs['UV'],next(n for n in t.nodes if n.type=='TEX_IMAGE').inputs['Vector'])",None,None),
    ],2):
        script=self.root/"variant.py";file=self.root/(name+".blend")
        script.write_text("import bpy,sys\n"+mutation+"\nbpy.context.preferences.filepaths.save_version=0\nbpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])\n")
        blender(good,script,file)
        cfg=deepcopy(self.new.cfg)
        if dep:cfg["model"]["resources"]["mat"]["dependencies"]=sorted(cfg["model"]["resources"]["mat"]["dependencies"]+[dep])
        new=Project(cfg);changes=validate_pair(self.project,new)
        b=probe(new,self.model,pointer(file,idx))
        if error:
            with self.assertRaisesRegex(ValueError,error,msg=name):compare_models(self.project,new,changes,a,b)
            print("PASS declared but unreachable rejected",name,flush=True)
        else:
            result=compare_models(self.project,new,changes,a,b);self.assertIn("UsedUV",result["new_attributes"]["MeshA"])
            print("PASS reachable explicit UV",name,flush=True)
 def test_default_first_uv(self):
    def edit(src,code,dst):
        script=self.root/"uv-edit.py"
        script.write_text("import bpy,sys\n"+code+"\nbpy.context.preferences.filepaths.save_version=0\nbpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])\n")
        subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(src),"--python-exit-code","2","-P",str(script),"--",str(dst)],check=True,capture_output=True,timeout=60)
    before=self.root/"no-uv.blend"
    edit(self.root/"seed.blend","m=bpy.data.meshes['MeshA'];[m.uv_layers.remove(u) for u in list(m.uv_layers)]",before)
    subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(before),"--python-exit-code","2","-P",str(ROOT/"tests/whole_dependency_fixture.py"),"--",str(self.root)],check=True,capture_output=True,timeout=60)
    after=self.root/"first-uv.blend";edit(self.root/"dependency-candidate.blend","bpy.data.meshes['MeshA'].uv_layers.new(name='FirstUV')",after)
    def pointer(file,idx):
        p=dict(commit=format(idx,"x")*40,branch=self.project.branch(format(idx,"x")*32),model_sha256=digest(file))
        target=self.model.path(p);target.parent.mkdir(exist_ok=True);shutil.copyfile(file,target);return p
    a=probe(self.project,self.model,pointer(before,6));b=probe(self.new,self.model,pointer(after,7))
    proof=compare_models(self.project,self.new,validate_pair(self.project,self.new),a,b)
    self.assertTrue(b["materials"]["mat"]["implicit_uv"])
    self.assertIn("FirstUV",proof["new_attributes"]["MeshA"])
    print("PASS first active render UV through reachable default image vector",flush=True)
    for from_instancer,idx in [(False,8),(True,9)]:
        out=self.root/("coord-uv-"+str(idx)+".blend")
        code="t=bpy.data.node_groups['NewShader'];n=t.nodes.new('ShaderNodeTexCoord');n.from_instancer="+str(from_instancer)+";t.links.new(n.outputs['UV'],next(n for n in t.nodes if n.type=='TEX_IMAGE').inputs['Vector'])"
        edit(after,code,out);c=probe(self.new,self.model,pointer(out,idx))
        if from_instancer:
            with self.assertRaisesRegex(ValueError,"DEPENDENCY_UNREACHABLE_UV"):compare_models(self.project,self.new,validate_pair(self.project,self.new),a,c)
            print("PASS instancer-only TexCoord UV cannot authorize mesh UV",flush=True)
        else:
            self.assertTrue(c["materials"]["mat"]["implicit_uv"])
            compare_models(self.project,self.new,validate_pair(self.project,self.new),a,c)
            print("PASS ordinary TexCoord UV can authorize active mesh UV",flush=True)
if __name__=="__main__":unittest.main(defaultTest=["Reachability.test_reachable_only","Reachability.test_default_first_uv"],verbosity=2)

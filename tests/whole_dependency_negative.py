"""Read-only semantic audit negatives using isolated real Blender variants."""
import sys,subprocess,unittest,shutil
from pathlib import Path
from dispatch_delta import ROOT,digest
from whole_dependency_test import Dependency
from studio.whole_dependency_migration import validate_pair,probe,compare_models
class Negative(Dependency):
 def test_models(self):
    def blender(file,script,*args):
        subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(file),"--python-exit-code","2","-P",str(script),"--",*map(str,args)],check=True,capture_output=True,timeout=60)
    blender(self.root/"seed.blend",ROOT/"tests/whole_dependency_fixture.py",self.root)
    good=self.root/"dependency-candidate.blend"
    def pointer(file,idx):
        p=dict(commit=format(idx,"x")*40,branch=self.project.branch(format(idx,"x")*32),model_sha256=digest(file))
        target=self.model.path(p);target.parent.mkdir(exist_ok=True);shutil.copyfile(file,target);return p
    changes=validate_pair(self.project,self.new)
    a=probe(self.project,self.model,self.base);b=probe(self.new,self.model,pointer(good,1))
    proof=compare_models(self.project,self.new,changes,a,b)
    self.assertIn("AddedTint",proof["new_attributes"]["MeshA"])
    for idx,(name,mutation,error) in enumerate([
      ("coordinate","bpy.data.meshes['MeshA'].vertices[0].co.x+=.01","DEPENDENCY_NON_APPEARANCE_CHANGED"),
      ("foreign","im=bpy.data.images['NewPacked'].copy();im.name='Foreign';im.use_fake_user=True","DEPENDENCY_NATIVE_IDS"),
      ("old_uv","bpy.data.meshes['MeshA'].uv_layers[0].data[0].uv.x+=.01","DEPENDENCY_EXISTING_UV_CHANGED"),
      ("unused_attr","bpy.data.meshes['MeshA'].attributes.new('Unused','FLOAT','POINT')","DEPENDENCY_UNDECLARED_ATTRIBUTE"),
      ("unreachable_attr","n=bpy.data.node_groups['NewShader'].nodes.new('ShaderNodeAttribute');n.attribute_name='Unused';bpy.data.meshes['MeshA'].attributes.new('Unused','FLOAT','POINT')","DEPENDENCY_UNDECLARED_ATTRIBUTE"),
      ("existing_material","bpy.data.materials['MaterialB'].node_tree.nodes['Principled BSDF'].inputs['Roughness'].default_value=.1","DEPENDENCY_MATERIAL_USERS_OR_UNDECLARED_EDIT"),
      ("guard","bpy.data.materials['MaterialA'].node_tree.nodes.remove(next(n for n in bpy.data.materials['MaterialA'].node_tree.nodes if n.type=='GROUP'))","DEPENDENCY_PROBE_FAILED"),
    ],2):
        script=self.root/"variant.py";file=self.root/(name+".blend")
        script.write_text("import bpy,sys\n"+mutation+"\nbpy.context.preferences.filepaths.save_version=0\nbpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])\n")
        blender(good,script,file)
        with self.assertRaisesRegex(ValueError,error,msg=name):
            bad=probe(self.new,self.model,pointer(file,idx));compare_models(self.project,self.new,changes,a,bad)
        print("PASS rejected",name,flush=True)
if __name__=="__main__":unittest.main(defaultTest="Negative.test_models",verbosity=2)

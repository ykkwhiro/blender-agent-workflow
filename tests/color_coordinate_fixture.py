"""Real override material texture coordinates through shader nodes/groups."""
import bpy,sys
from pathlib import Path
root=Path(sys.argv[-1]);seed=root/'seed.blend';bpy.context.preferences.filepaths.save_version=0
for mode in ('vertex_color','nested','group_input','empty_layer','ordinary_group'):
 bpy.ops.wm.open_mainfile(filepath=str(seed),load_ui=False,use_scripts=False)
 t=bpy.data.materials['Override shader'].node_tree
 im=bpy.data.images.new('Temporary',width=2,height=2);im.filepath_raw=str(root/'coordinate.png');im.file_format='PNG';im.save();bpy.data.images.remove(im)
 im=bpy.data.images.load(str(root/'coordinate.png'));im.name='Packed coordinate texture';im.pack()
 if mode in ('vertex_color','empty_layer'):
  node=t.nodes.new('ShaderNodeVertexColor');node.layer_name='Tint' if mode=='vertex_color' else ''
  tex=t.nodes.new('ShaderNodeTexImage');tex.image=im;t.links.new(node.outputs['Color'],tex.inputs['Vector']);t.links.new(tex.outputs['Color'],t.nodes['Principled BSDF'].inputs['Base Color'])
 else:
  g=bpy.data.node_groups.new('Nested shade','ShaderNodeTree');g.interface.new_socket(name='Color',in_out='OUTPUT',socket_type='NodeSocketColor')
  if mode=='group_input':g.interface.new_socket(name='Vector',in_out='INPUT',socket_type='NodeSocketVector')
  output=g.nodes.new('NodeGroupOutput');tex=g.nodes.new('ShaderNodeTexImage');tex.image=im
  if mode=='nested':
   v=g.nodes.new('ShaderNodeAttribute');v.attribute_name='Tint';g.links.new(v.outputs['Color'],tex.inputs['Vector'])
  elif mode=='group_input':
   inp=g.nodes.new('NodeGroupInput');g.links.new(inp.outputs['Vector'],tex.inputs['Vector'])
  # ordinary_group image has default UV and color attr only feeds Base Color
  g.links.new(tex.outputs['Color'],output.inputs['Color']);ng=t.nodes.new('ShaderNodeGroup');ng.node_tree=g
  if mode=='group_input':
   node=t.nodes.new('ShaderNodeVertexColor');node.layer_name='Tint';t.links.new(node.outputs['Color'],ng.inputs['Vector'])
  if mode=='ordinary_group':
   node=t.nodes.new('ShaderNodeVertexColor');node.layer_name='Tint';t.links.new(node.outputs['Color'],t.nodes['Principled BSDF'].inputs['Base Color'])
  else:t.links.new(ng.outputs['Color'],t.nodes['Principled BSDF'].inputs['Base Color'])
 bpy.ops.wm.save_as_mainfile(filepath=str(root/(mode+'.blend')))

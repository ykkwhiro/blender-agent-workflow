"""Comparison-affecting render settings guard shared with trusted kit adapters."""
from studio.api import data,sha,need
from adapters.blender_blocks import rna,semantic

def select(obj,fields):
    if obj is None:return None
    return {k:getattr(obj,k) for k in fields if hasattr(obj,k)}

def compositor(tree,seen=None):
    if tree is None:return None
    seen=set() if seen is None else seen
    need(tree.name not in seen and not tree.animation_data,"QUALITY_COMPOSITOR_ANIMATION_OR_CYCLE")
    seen=seen|{tree.name}
    rows=[]
    for n in sorted(tree.nodes,key=lambda x:x.name):
        # Render must never emit unreserved files via compositor side effects.
        need(n.bl_idname!="CompositorNodeOutputFile","QUALITY_COMPOSITOR_FILE_OUTPUT_UNSUPPORTED")
        group=getattr(n,"node_tree",None)
        image=getattr(n,"image",None)
        rows.append([n.name,n.bl_idname,rna(n),[[s.identifier,rna(s)] for s in n.inputs],
                     [[s.identifier,rna(s)] for s in n.outputs],
                     compositor(group,seen) if group else None,semantic(image) if image else None])
    links=sorted([l.from_node.name,l.from_socket.identifier,l.to_node.name,l.to_socket.identifier,bool(l.is_muted)] for l in tree.links)
    return [rows,links]

def layer_collection(c):
    return [c.name,select(c,("exclude","holdout","indirect_only","hide_viewport")),sorted([layer_collection(x) for x in c.children],key=lambda x:x[0])]

def capture_guard(scene):
    r=scene.render
    need(not (r.use_sequencer and scene.sequence_editor and len(getattr(scene.sequence_editor,"strips",getattr(scene.sequence_editor,"sequences",())))),"QUALITY_SEQUENCER_UNSUPPORTED")
    settings=select(r,("engine","film_transparent","resolution_x","resolution_y","resolution_percentage","pixel_aspect_x","pixel_aspect_y",
                       "use_border","use_crop_to_border","border_min_x","border_max_x","border_min_y","border_max_y",
                       "use_motion_blur","motion_blur_shutter","use_compositing","use_sequencer","filter_size","dither_intensity",
                       "use_freestyle","use_stamp","stamp_note_text"))
    # Timestamp or frame overlays can make otherwise identical captures differ.
    need(not settings.get("use_stamp"),"QUALITY_RENDER_STAMP_UNSUPPORTED")
    cycle=select(getattr(scene,"cycles",None),("samples","use_adaptive_sampling","adaptive_threshold","adaptive_min_samples",
                 "use_denoising","denoiser","denoising_input_passes","denoising_prefilter","device","seed","use_animated_seed",
                 "max_bounces","diffuse_bounces","glossy_bounces","transmission_bounces","transparent_max_bounces",
                 "volume_bounces","film_transparent_glass","film_transparent_roughness","pixel_filter_type","filter_width",
                 "sample_clamp_direct","sample_clamp_indirect"))
    eevee=select(getattr(scene,"eevee",None),("taa_render_samples","use_gtao","use_raytracing","use_shadow_jitter","shadow_ray_count","shadow_step_count","use_bloom"))
    color=[rna(scene.view_settings),rna(scene.display_settings),rna(scene.sequencer_colorspace_settings)]
    layers=[]
    for layer in sorted(scene.view_layers,key=lambda x:x.name):
        fields=["use","samples"]+[p.identifier for p in layer.bl_rna.properties if p.identifier.startswith("use_pass_")]
        override=layer.material_override
        layers.append([layer.name,select(layer,fields),layer_collection(layer.layer_collection),semantic(override) if override else None])
    comp=compositor(scene.node_tree) if scene.use_nodes and r.use_compositing else None
    return sha(data([settings,cycle,eevee,rna(r.image_settings),color,layers,scene.use_nodes,comp]))

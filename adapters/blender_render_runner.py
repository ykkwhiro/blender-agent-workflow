"""Render an already-verified candidate without saving modified scene state."""
import bpy,sys,json
from pathlib import Path
args=json.loads(Path(sys.argv[sys.argv.index("--")+1]).read_text())
scene=bpy.data.scenes[args["scene"]] if args.get("scene") else bpy.context.scene
if args.get("camera"):scene.camera=bpy.data.objects[args["camera"]]
if not scene.camera or scene.camera.type!="CAMERA":raise ValueError("CAMERA_REQUIRED")
scene.render.filepath=args["output"]
scene.render.image_settings.file_format="PNG"
scene.render.use_file_extension=True
if args.get("percentage") is not None:
    n=args["percentage"]
    if type(n)!=int or not 1<=n<=100:raise ValueError("RENDER_PERCENTAGE")
    scene.render.resolution_percentage=n
if args.get("samples") is not None:
    n=args["samples"]
    if type(n)!=int or not 1<=n<=4096:raise ValueError("RENDER_SAMPLES")
    scene.cycles.samples=n
if args.get("metadata"):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from adapters.render_conditions import capture_guard
    render_guard=capture_guard(scene)
# File output nodes are refused for guarded renders before Blender can write.
bpy.ops.render.render(write_still=True,scene=scene.name)
if args.get("metadata") and capture_guard(scene)!=render_guard:raise ValueError("QUALITY_RENDER_SETTINGS_CHANGED")

if args.get("metadata"):
    # Review captures must share actual scene/camera/light geometry and settings.
    def matrix(o):return [list(r) for r in o.matrix_world]
    c=scene.camera
    lights=[dict(name=o.name,matrix=matrix(o),type=o.data.type,energy=o.data.energy,color=list(o.data.color),
                 size=getattr(o.data,"size",None),shadow_soft_size=getattr(o.data,"shadow_soft_size",None))
            for o in sorted(scene.objects,key=lambda x:x.name) if o.type=="LIGHT"]
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from adapters.blender_blocks import rna,tree,graph,closure,semantic,ident
    from studio.api import data,sha
    _,deps=graph()
    def dependency_guard(obj):return sorted([ident(x),semantic(x)] for x in closure(obj,deps))
    light_guard=sha(data([[o.name,rna(o.data,skip=("name",)),o.hide_render,dependency_guard(o.data)] for o in sorted(scene.objects,key=lambda x:x.name) if o.type=="LIGHT"]))
    world_guard=sha(data([rna(scene.world,skip=("name","node_tree")),tree(scene.world.node_tree) if scene.world.use_nodes else None,dependency_guard(scene.world)])) if scene.world else None
    meta=dict(render_guard=render_guard,light_guard=light_guard,world_guard=world_guard,camera_guard=sha(data(rna(c.data,skip=("name",)))),frame=scene.frame_current,view=[scene.view_settings.view_transform,scene.view_settings.look,scene.view_settings.exposure,scene.view_settings.gamma],scene=scene.name,camera=c.name,camera_matrix=matrix(c),
              camera_type=c.data.type,lens=c.data.lens,ortho_scale=c.data.ortho_scale,
              shift=[c.data.shift_x,c.data.shift_y],lights=lights,resolution=[scene.render.resolution_x,scene.render.resolution_y,scene.render.resolution_percentage],
              engine=scene.render.engine,world=scene.world.name if scene.world else None)
    Path(args["metadata"]).write_text(json.dumps(meta,sort_keys=True))

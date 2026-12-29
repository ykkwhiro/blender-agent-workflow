"""Blender test fixture generator. Writes only the specified new file."""
import sys
from pathlib import Path
import bpy
import numpy as np
import time

base, dest, case = sys.argv[sys.argv.index('--') + 1:]
if Path(dest).exists() or Path(dest).is_symlink():
    raise FileExistsError(dest)
start = time.perf_counter()
bpy.ops.wm.open_mainfile(filepath=base, load_ui=False, use_scripts=False)
m = next(iter(bpy.data.meshes))
if case in ('A', 'B'):
    # Opposite edges of an artificial grid; no real model coordinates.
    v=np.array([x.co[:] for x in m.vertices])
    edge=v[:,0].min() if case=="A" else v[:,0].max()
    ids=np.where(np.isclose(v[:,0],edge))[0]
    if not len(ids):raise ValueError("Wrong fixture")
    dz=2**-13
    for i in ids:
        m.vertices[i].co.z+=dz
        for k in m.shape_keys.key_blocks:k.data[i].co.z+=dz
    m.update()
elif case == 'topology':
    m.polygons[0].flip()
elif case == 'uv':
    m.uv_layers[0].data[2].uv.x += .1
elif case == 'weight':
    next(o for o in bpy.data.objects if o.data == m).vertex_groups[0].add([2], .318, 'REPLACE')
elif case == 'key':
    m.shape_keys.key_blocks[1].data[12].co.z += .00001
elif case == 'curve':
    bpy.data.hair_curves[0].attributes['position'].data[3].vector.y += .00001
elif case != 'ordinary':
    raise ValueError(case)
bpy.context.preferences.filepaths.save_version = 0
t = time.perf_counter()
bpy.ops.wm.save_as_mainfile(filepath=dest, compress=False, relative_remap=False)
print('ORDINARY', t-start, time.perf_counter()-t)

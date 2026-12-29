"""Local trusted .blend inputs only. Reuse the existing mesh_vertex closure."""
import sys
from pathlib import Path
from time import perf_counter

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio.api import data, digest, jsonfile, need, save, sha
from studio.mesh_text import FORMAT, HEADER, MAX_DISTANCE, check_patch, vertex_id
from adapters import blender_delta_runner as typed


def array(seq, field='co', width=3, dtype='f'):
    a = np.empty((len(seq), width), dtype=dtype)
    if len(seq):
        seq.foreach_get(field, a.ravel())
    return a


def fingerprint(x):
    return sha(x.tobytes()) if isinstance(x, np.ndarray) else sha(data(x))


def attrs(d, skip=(), masks=None):
    kinds = {'INT': ('value', 1, 'i'), 'BOOLEAN': ('value', 1, '?'),
             'FLOAT': ('value', 1, 'f'), 'FLOAT_COLOR': ('color', 4, 'f'),
             'FLOAT_VECTOR': ('vector', 3, 'f'), 'FLOAT2': ('vector', 2, 'f'),
             'INT32_2D': ('value', 2, 'i'), 'BYTE_COLOR': ('color_srgb', 4, 'f')}
    result = {}
    for a in d.attributes:
        if a.name in skip:
            continue
        need(a.data_type in kinds, 'UNSUPPORTED_ATTRIBUTE ' + a.name)
        values = array(a.data, *kinds[a.data_type])
        if masks:
            rows = masks.get((d.name, a.name), [])
            values[rows, :3] = 0  # never mask color alpha
        result[a.name] = [a.domain, a.data_type, len(a.data), fingerprint(values)]
    return result


def socket_value(sock):
    v = getattr(sock, 'default_value', None)
    if isinstance(v, bpy.types.ID):
        return v.name
    return list(v) if hasattr(v, '__len__') and not isinstance(v, str) else v


def node_digest(d):
    t = d.node_tree
    if not t:
        return fingerprint(list(d.diffuse_color))
    return fingerprint([sorted((n.name, n.type, [socket_value(s) for s in n.inputs],
                                getattr(n, 'attribute_name', None),
                                getattr(getattr(n, 'image', None), 'name', None))
                               for n in t.nodes),
                        sorted((l.from_node.name, l.from_socket.identifier,
                                l.to_node.name, l.to_socket.identifier) for l in t.links)])


def audit(m, keys, masks=None, exclude_hairs=(), exclude_objects=()):
    b = bpy.data
    obj = [o for o in b.objects if o.data == m]
    weights = [[(g.group, g.weight) for g in v.groups] for v in m.vertices]
    uv = {l.name: fingerprint(array(l.data, 'uv', 2)) for l in m.uv_layers}
    curves = {d.name: [typed.users(d), fingerprint(array(d.curve_offset_data, 'value', 1, 'i')),
                       attrs(d, masks=masks)] for d in b.hair_curves if d.name not in exclude_hairs}
    drivers = []
    for objdata in [*b.objects, *b.meshes, *b.shape_keys, *b.materials, *b.hair_curves]:
        if objdata.animation_data:
            for f in objdata.animation_data.drivers:
                drivers.append([objdata.name, f.data_path, f.array_index, f.driver.expression,
                                [[v.name, v.type, [[t.id.name if t.id else None, t.data_path]
                                  for t in v.targets]] for v in f.driver.variables]])
    return dict(
        attrs=fingerprint(attrs(m, ['position'], masks)), corner_uv=uv,
        weights=fingerprint([[[o.name, [g.name for g in o.vertex_groups]] for o in obj], weights]),
        keys=fingerprint([(k.name, k.relative_key.name, k.vertex_group, k.value, k.mute,
                           k.slider_min, k.slider_max, k.interpolation) for k in keys]),
        curves=fingerprint(curves), drivers=fingerprint(drivers),
        objects=fingerprint({o.name: [o.type, getattr(o.data, 'name', None), o.hide_render,
                             [list(r) for r in o.matrix_world], [(t.name, t.type) for t in o.modifiers],
                             [s.name for s in o.material_slots]] for o in b.objects if o.name not in exclude_objects}),
        materials=fingerprint({d.name: node_digest(d) for d in b.materials}),
        images=fingerprint({i.name: sha(i.packed_file.data) for i in b.images if i.packed_file}),
        lights=fingerprint({d.name: [d.type, d.energy, list(d.color), getattr(d, 'size', None)]
                            for d in b.lights}),
        cameras=fingerprint({d.name: [d.type, d.lens, d.sensor_width, d.shift_x, d.shift_y]
                             for d in b.cameras}),
        counts=dict(weights=sum(map(len, weights)), uv_corners=len(m.loops),
                    vertex_groups=sum(len(o.vertex_groups) for o in obj), keys=len(keys),
                    attributes=len(m.attributes), curves_data=len(curves),
                    hair_points=sum(len(d.points) for d in b.hair_curves if d.name not in exclude_hairs),
                    hair_strands=sum(len(d.curves) for d in b.hair_curves if d.name not in exclude_hairs),
                    materials=len(b.materials), drivers=len(drivers)))


def read(path, name):
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False)
    need(not bpy.data.libraries and not any(not Path(p).is_absolute() for p in
         bpy.utils.blend_paths(absolute=False, packed=False, local=False)), 'EXTERNAL_DEPENDENCY')
    need(not bpy.data.armatures and not bpy.data.actions, 'RIG_LEGACY_MESH_TEXT_UNSUPPORTED')
    m = bpy.data.meshes.get(name)
    need(m is not None and len(bpy.data.meshes) == 1 and len(typed.users(m)) == 1,
         'SINGLE_MESH_REQUIRED')
    keys = typed.shape_chain(m)
    xyz = np.stack([array(m.vertices)] + [array(k.data) for k in keys])
    need(np.isfinite(xyz).all(), 'NONFINITE_MODEL')
    need(not keys or np.array_equal(xyz[0], xyz[1]), 'BASIS_MISMATCH')
    return dict(topology=typed.hashval(typed.mesh_guard(m)), protected=audit(m, keys),
                xyz=xyz, users=typed.users(m))


def validate(before, after, expected):
    need(before['topology'] == after['topology'], 'TOPOLOGY_MISMATCH')
    for k, v in before['protected'].items():
        need(after['protected'][k] == v, 'PROTECTED_CHANGE ' + k)
    need(expected.tobytes() == after['xyz'].tobytes(), 'SHAPE_CLOSURE_MISMATCH')


def main(req):
    t = perf_counter()
    name = req['mesh']
    base = read(req['base'], name)
    xyz = base['xyz']
    header = dict(format=FORMAT, mesh=name, topology=base['topology'],
                  count=xyz.shape[1], base_sha256=req['base_sha256'])
    now = perf_counter()
    perf = dict(load_audit=now-t)
    target = req['target']
    if req['action'] == 'diff':
        edited = read(req['edited'], name)
        need(base['topology'] == edited['topology'], 'TOPOLOGY_MISMATCH')
        diff = edited['xyz'][0].astype('d') - xyz[0]
        ops = []
        for i in np.flatnonzero(np.any(diff != 0, axis=1)).tolist():
            old = xyz[0, i].tolist()
            ops.append(dict(index=i, id=vertex_id(header, i, old), old=old, delta=diff[i].tolist()))
        doc = check_patch(dict(header, ops=ops))
        after = edited
    else:
        doc = req['patch'] if req['patch'] is not None else dict(header, ops=[])
        check_patch(doc)
        for k in HEADER:
            need(doc[k] == header[k], 'MISMATCH ' + k)
    intended = xyz.copy()
    typed_ops = []
    for op in doc['ops']:
        i = op['index']
        old = xyz[:, i].tolist()
        need(old[0] == op['old'], 'OLD_VALUE_CHANGED')
        intended[:, i] = xyz[:, i].astype('d') + op['delta']
        need(not np.array_equal(intended[0, i], xyz[0, i]), 'ROUNDED_TO_ZERO')
        typed_ops.append(dict(index=i, old=old, resource='xyz', value=intended[0, i].tolist(),
                              guard=base['topology']))
    if req['action'] == 'diff':
        validate(base, after, intended)
        save(target, doc)
    else:
        if typed_ops:
            spec = dict(type='mesh_vertex', data=name, users=base['users'],
                        indices=[o['index'] for o in typed_ops], max_change=MAX_DISTANCE)
            typed.apply({'xyz': spec}, typed_ops)
        perf['apply'] = perf_counter()-now
        now = perf_counter()
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=target, compress=False, relative_remap=False)
        perf['save'] = perf_counter()-now
        now = perf_counter()
        after = read(target, name)
        validate(base, after, intended)
        perf['reload_audit'] = perf_counter()-now
    m = bpy.data.meshes[name]
    errors = {}
    for i, k in enumerate(typed.shape_chain(m), 1):
        p = 1 + m.shape_keys.key_blocks.find(k.relative_key.name)
        def relative(x):
            return x[i].astype('d') - x[p]
        errors[k.name] = float(np.max(abs(relative(intended)-relative(xyz))))
    need(max(errors.values(), default=0) <= 1e-7, 'RELATIVE_KEY_DRIFT')
    changes = np.linalg.norm(intended[0].astype('d') - xyz[0], axis=1)
    need(changes.max() <= MAX_DISTANCE, 'REALIZED_DISTANCE_LIMIT')
    report = dict(header=header, operations=len(typed_ops), max_distance=float(changes.max()),
                  relative_key_errors=errors, protected=base['protected'], timing=perf,
                  base_xyz=fingerprint(xyz), xyz=fingerprint(intended),
                  semantic=fingerprint([header, base['protected'], fingerprint(intended)]))
    save(req['report'], report)


if __name__ == '__main__':
    main(jsonfile(sys.argv[sys.argv.index('--')+1]))

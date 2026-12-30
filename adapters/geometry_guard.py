"""Blender-only. Pin all protected channels and recheck the exact write set on disk."""
import sys
from pathlib import Path
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adapters.mesh_text_runner import audit, fingerprint, array, typed
from adapters.delta_ranges import indices
from studio.api import need, jsonfile, data, digest


def signature(specs, operations=None, dynamic=None):
    meshes = {s['data'] for s in specs.values() if s['type'] == 'mesh_vertex'}
    need(len(meshes) == 1, 'ONE_GUARDED_MESH')
    m = bpy.data.meshes[meshes.pop()]
    keys = typed.shape_chain(m)
    masks, vertices = {}, []
    from adapters import blender_blocks as blocks, legacy_curve_points as legacy
    block_masks=[]
    legacy_masks={}
    edits = {}
    if operations is not None:
        for op in operations:
            edits.setdefault(op['resource'], []).append(op['index'])
    for k, s in specs.items():
        if s['type'] in blocks.TYPES or s['type'] in ("object_location","object_transform"):
            if operations is None or k in edits:block_masks.append(blocks.token("object" if s["type"] in ("object_location","object_transform") else s["type"],s['data']))
            continue
        ids = indices(s['indices']) if operations is None else edits.get(k, [])
        if s['type'] == 'mesh_vertex':
            vertices.extend(ids)
        elif s['type'] == 'hair_point':
            masks.setdefault((s['data'], 'position'), []).extend(ids)
        elif s['type'] == legacy.TYPE:
            legacy_masks[k]=ids
        else:
            need(s['type'] == 'color' and s['data'] == m.name, 'UNGUARDED_DOMAIN')
            masks.setdefault((s['data'], s['attribute']), []).extend(ids)
    xyz = array(m.vertices)
    # Exact: no rounding drift is permitted in any relative key.
    dynamic_default = operations is None and dynamic and m.name in dynamic["meshes"]
    # The dynamic domain is not a static list of editable points. Immutable
    # basis hashes and exact per-job write audits enforce every actual change.
    # Static legacy patches still check all relative coordinates exactly.
    relative = ({k.name:"dynamic-verified-by-transaction" for k in keys} if dynamic_default else
                {k.name: fingerprint(array(k.data).astype('d') - xyz) for k in keys})
    if dynamic_default and dynamic.get("allow_color"):
        protected=blocks.coordinate_attributes(m)
        for a in m.color_attributes:
            if a.data_type=="FLOAT_COLOR" and a.name not in protected:masks[(m.name,a.name)]=list(range(len(a.data)))
    if dynamic_default:xyz[:]=0
    else:xyz[vertices] = 0
    result=dict(audit(m, keys, masks, exclude_hairs={x.split(":",1)[1] for x in block_masks if x.startswith("hair_curves:")},exclude_objects={x.split(":",1)[1] for x in block_masks if x.startswith("object:")}), topo=typed.hashval(typed.mesh_guard(m)),
                coordinates=fingerprint(xyz), relative=relative)
    if any(s["type"] in blocks.TYPES for s in specs.values()):
        result.pop("materials");result.pop("images")
        result["datablocks"]=blocks.audit_blocks(block_masks)
    if legacy_masks:result["legacy_curves"]=legacy.curve_signatures(specs,legacy_masks)
    return result


def verify(specs, policy, dynamic=None):
    try:
        sig = signature(specs,dynamic=dynamic)
    except (ValueError, IndexError, KeyError, AttributeError) as exc:
        raise ValueError('DIRTY_GEOMETRY_DEPENDENCY') from exc
    need(sig['topo'] == policy['topology'] and fingerprint(sig) == policy['protected'],
         'DIRTY_GEOMETRY_DEPENDENCY')
    # Independent geometry regions must not share even a one-ring neighbour.
    mesh = [s for s in specs.values() if s['type'] == 'mesh_vertex']
    m = bpy.data.meshes[mesh[0]['data']]
    edges = array(m.edges, 'vertices', 2, 'i')
    halos = []
    for s in mesh:
        rows = indices(s['indices'], len(m.vertices))
        halo = set(rows) | set(edges[np.isin(edges, rows).any(axis=1)].ravel())
        for prior, groups in halos:
            need(halo.isdisjoint(prior) or not groups.isdisjoint(s['groups']), 'UNLOCKED_NEIGHBOUR')
        halos.append((halo, set(s['groups'])))
        for other in specs.values():
            if other['type'] == 'color':
                attr = m.attributes[other['attribute']]
                need(attr.domain == 'POINT' and (halo.isdisjoint(indices(other['indices']))
                     or set(s['groups']).intersection(other['groups'])), 'UNLOCKED_COLOR')


def configure():
    old, basis, regions, output = map(Path, sys.argv[sys.argv.index('--')+1:])
    cfg, origin, masks = map(jsonfile, [old, basis, regions])
    need(digest(bpy.data.filepath) == origin['model_sha256'], 'ORIGIN_SHA')
    from studio.project import Project,prepared_migration_config
    source=Project(cfg) if 'durable_endpoints_v1' in cfg else None
    specs = cfg['model']['resources']
    for scope, spec in masks.items():
        key = scope + ':xyz'
        need(scope not in cfg['scopes'] and key not in specs, 'OVERWRITE')
        cfg['scopes'][scope] = [key]
        specs[key] = spec
    sig = signature(specs)
    cfg['model']['geometry_v1'] = dict(origin=origin, protected=fingerprint(sig),
                                       topology=sig['topo'], regions=sorted(masks))
    cfg=prepared_migration_config(source,cfg) if source is not None else Project(cfg).cfg
    need(not output.exists(), 'OUTPUT_EXISTS')
    verify(specs, cfg['model']['geometry_v1'])
    with output.open('xb') as f:
        f.write(data(cfg))
    print(sig['counts'], cfg['model']['geometry_v1'])


if __name__ == '__main__':
    configure()

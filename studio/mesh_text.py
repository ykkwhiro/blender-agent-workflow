"""Offline fixed-topology XYZ patches. No dispatch, credentials or remote writes."""
import argparse
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter

from .api import data, digest, jsonfile, need, sha

FORMAT = 'mesh-xyz-1'
HEADER = {'format', 'base_sha256', 'mesh', 'topology', 'count'}
MAX_DISTANCE = 0.001  # local Blender units, Euclidean


def check_patch(doc):
    need(type(doc) is dict and set(doc) == HEADER | {'ops'}, 'PATCH_SCHEMA')
    need(doc['format'] == FORMAT and type(doc['mesh']) is str and doc['mesh'], 'FORMAT')
    for key in ('topology', 'base_sha256'):
        s = doc[key]
        need(type(s) is str and len(s) == 64 and bytes.fromhex(s).hex() == s, 'HASH')
    n = doc['count']
    need(type(n) is int and n > 0 and type(doc['ops']) is list, 'COUNT')
    ids = set()
    for op in doc['ops']:
        need(type(op) is dict and set(op) == {'index', 'id', 'old', 'delta'}, 'OP_SCHEMA')
        i = op['index']
        need(type(i) is int and 0 <= i < n and i not in ids, 'DUPLICATE_OR_INVALID_INDEX')
        ids.add(i)
        for key in ('old', 'delta'):
            v = op[key]
            need(type(v) is list and len(v) == 3 and
                 all(type(x) in (int, float) and math.isfinite(x) for x in v), 'VECTOR')
        need(0 < math.hypot(*op['delta']) <= MAX_DISTANCE, 'DISTANCE_LIMIT')
        need(op['id'] == vertex_id(doc, i, op['old']), 'ID_MISMATCH')
    return doc


def vertex_id(header, i, old):
    # Virtual, basis-local address. Never survives reindexing or a changed basis.
    return sha(data([header['base_sha256'], header['mesh'], header['topology'], i, old]))


def merge(paths, resolutions=None):
    """A resolution maps each contested vertex ID to a source file SHA256."""
    rows = {}
    common = None
    for path in paths:
        doc = check_patch(jsonfile(path))
        header = {k: doc[k] for k in HEADER}
        if common is None:
            common = header
        need(common == header, 'INCOMPATIBLE_BASIS')
        source = digest(path)
        for op in doc['ops']:
            rows.setdefault(op['index'], {})[source] = op
    need(common is not None, 'PATCH_REQUIRED')
    choices = {} if resolutions is None else jsonfile(resolutions)
    need(type(choices) is dict, 'INVALID_RESOLUTION')
    result, conflicts = [], {}
    for i, versions in sorted(rows.items()):
        op = versions[min(versions)]
        uid = op['id']
        need(all(v['id'] == uid for v in versions.values()), 'ID_MISMATCH')
        if len({data(v) for v in versions.values()}) > 1:
            if uid not in choices:
                conflicts[uid] = {'index': i, 'sources': sorted(versions)}
                continue
            key = choices.pop(uid)
            need(type(key) is str and key in versions, 'UNKNOWN_WINNER')
            op = versions[key]
        result.append(op)
    need(not conflicts, 'CONFLICT ' + data(conflicts).decode())
    need(not choices, 'UNUSED_RESOLUTION')
    return dict(common, ops=result)


def main():
    start = perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    for cmd in ('diff', 'build', 'merge'):
        p = sub.add_parser(cmd)
        p.add_argument('-o', '--output', type=Path, required=True)
        if cmd != 'merge':
            p.add_argument('--base', required=True, type=Path)
            p.add_argument('--mesh', required=True)
        if cmd == 'diff':
            p.add_argument('--edited', required=True, type=Path)
        else:
            p.add_argument('patches', nargs='+' if cmd == 'merge' else '*', type=Path)
            p.add_argument('--resolve', type=Path)
    a = parser.parse_args()
    out = a.output.absolute()
    need(not out.exists() and not out.is_symlink(), 'OUTPUT_EXISTS')
    need(out.suffix == ('.blend' if a.action == 'build' else '.json'), 'OUTPUT_SUFFIX')
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        tmp = Path(tmp)
        target = tmp / ('result' + out.suffix)
        doc = None
        if a.action != 'diff':
            if a.patches:
                doc = merge(a.patches, a.resolve)
            else:
                need(not a.resolve, 'UNUSED_RESOLUTION')
        if a.action == 'merge':
            target.write_bytes(data(doc) + b'\n')
            report = {'operations': len(doc['ops'])}
        else:
            base = a.base.resolve(strict=True)
            base_hash = digest(base)
            args = dict(action=a.action, base=str(base), base_sha256=base_hash, mesh=a.mesh,
                        target=str(target), patch=doc, report=str(tmp / 'report.json'))
            if a.action == 'diff':
                args.update(edited=str(a.edited.resolve(strict=True)), edited_sha256=digest(a.edited))
            req = tmp / 'args.json'
            req.write_bytes(data(args))
            script = Path(__file__).resolve().parents[1] / 'adapters' / 'mesh_text_runner.py'
            res = subprocess.run(['blender', '-b', '--factory-startup', '--disable-autoexec',
                                  '-t', '4', '--python-exit-code', '2', '-P', str(script),
                                  '--', str(req)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if res.returncode:
                raise ValueError(res.stdout.decode(errors='replace')[-1200:])
            report = jsonfile(args['report'])
            need(digest(base) == base_hash, 'SOURCE_CHANGED')
            if a.action == 'diff':
                check_patch(jsonfile(target))
                need(digest(a.edited) == args['edited_sha256'], 'EDIT_CHANGED')
        report.update(action=a.action, sha256=digest(target), bytes=target.stat().st_size)
        os.link(target, out)  # atomic, never clobber a model, patch, or other file
    report['seconds'] = perf_counter() - start
    print(data(report).decode())


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, TypeError, KeyError, OverflowError) as exc:
        print(data({'error': str(exc)}).decode(), file=sys.stderr)
        sys.exit(2)

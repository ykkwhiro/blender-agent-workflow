"""Exercise the offline CLI against a trusted local Blender fixture."""
import argparse
import json
import shutil
import subprocess as sp
import sys
from pathlib import Path
from time import perf_counter
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.api import digest, jsonfile, save, need
from studio.mesh_text import vertex_id


def trial(root, base, mesh, repeat):
    timings, audit, rejected = {}, {}, {}
    cli = [sys.executable, '-m', 'studio.mesh_text']
    args = ['--base', base, '--mesh', mesh]
    target = root/'scratch.blend'

    def timed(key, cmd, expected=None):
        t = perf_counter()
        res = sp.run(cmd, stdout=sp.PIPE, stderr=sp.STDOUT, cwd=ROOT, text=True)
        timings.setdefault(key, []).append(perf_counter()-t)
        if expected:
            need(res.returncode == 2 and expected in res.stdout, res.stdout[-1200:])
            need(not Path(cmd[-1]).exists(), 'FAILED_WRITE')
            rejected[key] = expected
        else:
            need(res.returncode == 0, res.stdout[-1200:])
            print(key, timings[key][-1], flush=True)
        return res.stdout

    def fixture(case, path):
        return timed('fixture_'+case, ['blender', '-b', '--factory-startup', '--disable-autoexec',
                      '-t', '4', '--python-exit-code', '1', '-P', ROOT/'tests/mesh_text_fixture.py',
                      '--', base, path, case])

    def build(key, *patches):
        q = json.loads(timed(key, cli+['build', *args, *patches, '-o', target]))
        need(digest(target) == q['sha256'], 'UNVERIFIED_SAVE')
        target.unlink()
        if key in audit:
            need(audit[key]['semantic'] == q['semantic'], 'NONDETERMINISM')
        audit[key] = q
        return q

    def patch(label):
        return root/(label+'.json')

    def merge(label, *inputs):
        q = json.loads(timed('merge', cli+['merge', *inputs, '-o', patch(label)]))
        need(digest(patch(label)) == q['sha256'], 'MERGE_HASH')
        return q

    original = digest(base)
    for part in ('A', 'B'):
        fixture(part, target)
        q = json.loads(timed('diff', cli+['diff', *args, '--edited', target, '-o', patch(part)]))
        target.unlink()
        audit[part+'_input'] = q
        need(q['operations'] > 0 and build(part, patch(part))['semantic'] == q['semantic'],
             'SINGLE_MISMATCH')
    a, b = patch('A'), patch('B')
    ab = merge('AB', a, b)
    ba = merge('BA', b, a)
    need(ab['sha256'] == ba['sha256'], 'ORDER_MISMATCH')
    need(ab['operations'] == sum(audit[p]['operations'] for p in ('A', 'B')), 'NOT_DISJOINT')
    need(merge('idempotent', a, a)['sha256'] == digest(a), 'NON_IDEMPOTENT')
    empty = build('empty')
    need(empty['xyz'] == empty['base_xyz'], 'NONEMPTY_REBUILD')
    reverse = build('reverse', b, a)
    for i in range(repeat):
        t = perf_counter()
        shutil.copyfile(base, target)
        timings.setdefault('copy', []).append(perf_counter()-t)
        need(digest(target) == original, 'COPY')
        target.unlink()
        log = fixture('ordinary', target)
        values = next(s for s in log.splitlines() if s.startswith('ORDINARY ')).split()
        timings.setdefault('save_only', []).append(float(values[2]))
        timings.setdefault('open_and_save', []).append(float(values[1])+float(values[2]))
        target.unlink()
        fixture('A', target)
        path = patch('repeat'+str(i))
        timed('diff_A', cli+['diff', *args, '--edited', target, '-o', path])
        need(digest(path) == digest(a), 'EXTRACT_MISMATCH')
        target.unlink()
        need(merge('repeat-merge'+str(i), a, b)['sha256'] == ab['sha256'], 'MERGE_MISMATCH')
        need(build('merged', patch('AB'))['semantic'] == reverse['semantic'], 'BUILD_ORDER')
    alt = jsonfile(a)
    op = alt['ops'][0]
    op['delta'][2] *= -1
    bad = patch('alt')
    save(bad, alt)
    timed('conflict', cli+['build', *args, a, bad, '-o', target], 'CONFLICT')
    choice = patch('resolution')
    save(choice, {op['id']: digest(a)})
    need(merge('resolved', a, bad, '--resolve', choice)['sha256'] == digest(a), 'CHOSEN_PATCH')
    need(build('resolved', patch('resolved'))['semantic'] == audit['A']['semantic'], 'RESOLUTION')
    save(patch('wrong'), {op['id']: digest(b)})
    timed('bad_resolution', cli+['merge', a, bad, '--resolve', patch('wrong'), '-o',
                                 patch('reject')], 'UNKNOWN_WINNER')
    for name, msg in [('id', 'ID_MISMATCH'), ('stale', 'OLD_VALUE_CHANGED'),
                      ('origin', 'MISMATCH base_sha256'), ('limit', 'DISTANCE_LIMIT')]:
        wrong = jsonfile(a)
        op = wrong['ops'][0]
        if name == 'id':
            op['id'] = '0'*64
        elif name == 'stale':
            op['old'][1] += .001
            op['id'] = vertex_id(wrong, op['index'], op['old'])
        elif name == 'origin':
            wrong['ops'] = []
            wrong['base_sha256'] = '0'*64
        else:
            op['delta'][1] = .002
        save(patch(name), wrong)
        timed(name, cli+['build', *args, patch(name), '-o', target], msg)
    for name, msg in [('topology', 'TOPOLOGY_MISMATCH'), ('uv', 'PROTECTED_CHANGE'),
                      ('weight', 'PROTECTED_CHANGE weights'), ('curve', 'PROTECTED_CHANGE curves'),
                      ('key', 'SHAPE_CLOSURE_MISMATCH')]:
        fixture(name, target)
        timed(name, cli+['diff', *args, '--edited', target, '-o', patch('reject')], msg)
        target.unlink()
    need(original == digest(base), 'MUTATED_BASE')
    return dict(original=original, bytes=base.stat().st_size, seconds=timings,
                medians={k: median(v) for k, v in timings.items()}, audit=audit,
                rejections=rejected, merged=ab)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--mesh', required=True)
    parser.add_argument('--repeat', type=int, default=3)
    a = parser.parse_args()
    need(a.repeat > 0, 'REPEATS')
    a.output.mkdir()
    result = trial(a.output.resolve(), a.base.resolve(), a.mesh, a.repeat)
    save(a.output/'trial.json', result)
    print(result['medians'])

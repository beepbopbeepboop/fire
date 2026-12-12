#!/usr/bin/env python3
"""The SECOND bootstrap: per-module dylibs, built once, used to build the next stage.

The first bootstrap (`make bootstrap`, `tools/suite.py bootstrap`) dumps the
whole closure of `fire.py` as ONE translation unit per stage (`--dump-full`),
which costs 12-30 GB and ~7 minutes per stage because nothing is reusable. This
one never compiles the closure whole. Every module of the closure is compiled
on its own into its own dylib by the existing per-module machinery
(`imports.Resolver._dylib` -> `build_stdlib_dylib.build([module], dylib)`; the
objects and the link are content-addressed in ~/.gmojo/cas), and the entry
module is then compiled in link mode (`driver.compile_program`, what
`fire.py build` does) against those dylibs. A module whose text did not change
is a CAS hit, so a rebuild after a one-file edit recompiles one module.

    python3 tools/bootstrap_dylib.py build   # closure -> N dylibs -> stage-A `mojo`
    python3 tools/bootstrap_dylib.py use     # stage-A builds stage-B; compare
    python3 tools/bootstrap_dylib.py closure # just list the modules

`build` (dylib BUILDING)
    1. the closure: a syntactic walk of `import X` / `from X import` from the
       entry, restricted to modules under --root (the same over-approximating
       walk `cas.selfhost_closure_is_complete` uses), minus --exclude packages
       (default `formal`, `jit`: lazily-imported tools that are not the
       compiler path).
    2. each module compiled to its own dylib, --jobs at a time, each in its own
       process, through the SAME cache `fire.py build` consults, so step 3
       finds every one of them already built.
    3. the entry compiled and linked against them: `<work>/stageA/mojo`.

`use` (dylib USING)
    4. REFERENCE: the python-driven compiler dumps every closure module
       (`python3 fire.py --dump <module>`, cwd = a private directory per
       module, because the dump's file names are only the module's basename).
    5. STAGE A: stage-A dumps the same modules the same way.
    6. STAGE B: stage-A builds the entry itself (`stageA/mojo build entry`,
       i.e. stage-A compiles each module to a dylib and links them) giving
       `stageB/mojo`, which dumps the same modules again.
    7. VERDICT per module: reference == stage-A == stage-B byte for byte, over
       every file the dump produced. A module that differs, errors or is
       missing is reported with the first differing file and line, sizes, exit
       code and the tail of stderr — never an opaque failure. The exit status
       is 0 only when every module agrees in all three.

The script writes `<work>/report.json` (every per-module verdict and time) and
prints a one-line-per-divergence summary. `--ref-cmd` / `--stage-cmd` are
argv templates (`{bin}`, `{file}`) so a test can drive a toy closure.
"""
import argparse
import concurrent.futures as cf
import filecmp
import json
import os
import re
import shlex
import subprocess
import sys
import time
import functools

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

print = functools.partial(print, flush=True)  # progress must survive a pipe/memcap

DEFAULT_EXCLUDE = ('formal', 'jit')
_IMPORT = re.compile(r'^\s*(?:from\s+([A-Za-z_][\w.]*)\s+import|'
                     r'import\s+([A-Za-z_][\w.]*))', re.M)


# ── the closure ─────────────────────────────────────────────────────────────

def closure(entry, root, exclude=DEFAULT_EXCLUDE):
    """Modules (root-relative paths, entry first) reachable from `entry`."""
    entry = os.path.relpath(os.path.abspath(os.path.join(root, entry)), root)
    seen, order, queue = set(), [], [entry]
    while queue:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        order.append(path)
        try:
            with open(os.path.join(root, path), errors='replace') as f:
                src = f.read()
        except OSError:
            continue
        for m in _IMPORT.finditer(src):
            for grp in (m.group(1), m.group(2)):
                if not grp or grp.split('.')[0] in exclude:
                    continue
                rel = grp.replace('.', os.sep)
                for cand in (rel + '.py', os.path.join(rel, '__init__.py')):
                    if os.path.isfile(os.path.join(root, cand)):
                        queue.append(cand)
                        break
    return order


def module_name(path):
    n = path[:-3] if path.endswith('.py') else path
    if n.endswith(os.sep + '__init__'):
        n = n[:-len(os.sep + '__init__')]
    return n.replace(os.sep, '.')


# ── phase 1: one dylib per module ───────────────────────────────────────────

def _env(root):
    env = dict(os.environ)
    env['MOJO_PATH'] = os.pathsep.join(
        [root] + [p for p in env.get('MOJO_PATH', '').split(os.pathsep) if p])
    return env


def _build_one(root, path):
    """Worker: compile `path` to its own dylib through the resolver's cache."""
    os.environ.update(_env(root))
    sys.path.insert(0, HERE)
    t0 = time.time()
    try:
        import imports
        imports.reset_resolver()
        res = imports.get_resolver()
        dylib = res._dylib(os.path.join(root, path))
        if dylib:
            return dict(path=path, ok=True, dylib=dylib, secs=time.time() - t0,
                        bytes=os.path.getsize(dylib))
        # _dylib swallows the exception; rebuild once to name it.
        import tempfile
        import build_stdlib_dylib as bsd
        with tempfile.TemporaryDirectory() as d:
            try:
                bsd.build([os.path.join(root, path)], os.path.join(d, 'm.dylib'))
                err = 'resolver returned no dylib but a direct build succeeded'
            except BaseException as e:
                err = f'{type(e).__name__}: {e}'
        return dict(path=path, ok=False, error=err[-1500:], secs=time.time() - t0)
    except BaseException as e:
        return dict(path=path, ok=False, error=f'{type(e).__name__}: {e}'[-1500:],
                    secs=time.time() - t0)


def phase_build(a):
    work = os.path.abspath(a.work)
    os.makedirs(work, exist_ok=True)
    mods = closure(a.entry, a.root, a.exclude)
    print(f'closure: {len(mods)} modules from {a.entry}')
    t0 = time.time()
    rows = []
    with cf.ProcessPoolExecutor(max_workers=a.jobs) as ex:
        for r in ex.map(_build_one, [a.root] * len(mods), mods):
            rows.append(r)
            print(f"  {'ok  ' if r['ok'] else 'FAIL'} {r['path']:<50} {r['secs']:6.1f}s"
                  + ('' if r['ok'] else '  ' + r['error'].splitlines()[-1][:100]))
    t_mods = time.time() - t0
    failed = [r for r in rows if not r['ok']]
    t1 = time.time()
    stage_a = os.path.join(work, 'stageA', 'mojo')
    os.makedirs(os.path.dirname(stage_a), exist_ok=True)
    p = subprocess.run([sys.executable, os.path.join(HERE, 'fire.py'), 'build',
                        os.path.join(a.root, a.entry), '-o', stage_a],
                       cwd=a.root, env=_env(a.root), capture_output=True, text=True)
    t_link = time.time() - t1
    info = dict(entry=a.entry, modules=rows, module_secs=t_mods, link_secs=t_link,
                link_rc=p.returncode, link_err=p.stderr[-3000:],
                stage_a=stage_a if p.returncode == 0 else None)
    with open(os.path.join(work, 'build.json'), 'w') as f:
        json.dump(info, f, indent=1)
    print(f'dylibs: {len(rows) - len(failed)}/{len(rows)} built in {t_mods:.1f}s; '
          f'stage-A link {t_link:.1f}s rc={p.returncode}')
    if p.returncode != 0:
        print('stage-A link failed:\n' + p.stderr[-1500:], file=sys.stderr)
    if failed:
        print(f'{len(failed)} module(s) did not build as a dylib:', file=sys.stderr)
        for r in failed:
            print(f"  {r['path']}: {r['error'].splitlines()[-1][:200]}", file=sys.stderr)
    return 0 if (p.returncode == 0 and not failed) else 1


# ── phase 2: use the dylibs to build the next stage ─────────────────────────

def _dump_one(argv_template, binary, root, path, outdir, timeout):
    """Run the dump command for one module in a private cwd; return its files."""
    os.makedirs(outdir, exist_ok=True)
    for f in os.listdir(outdir):
        os.unlink(os.path.join(outdir, f))
    argv = [x.format(bin=binary, file=os.path.join(root, path), repo=HERE)
            for x in argv_template]
    t0 = time.time()
    try:
        p = subprocess.run(argv, cwd=outdir, env=_env(root), capture_output=True,
                           text=True, timeout=timeout)
        rc, err = p.returncode, p.stderr
    except subprocess.TimeoutExpired:
        rc, err = 124, f'timed out after {timeout}s'
    return dict(path=path, rc=rc, err=err[-1200:], secs=time.time() - t0,
                files=sorted(os.listdir(outdir)))


def _dump_job(args):
    return _dump_one(*args)


def _dump_all(label, tmpl, binary, root, mods, base, jobs, timeout):
    t0 = time.time()
    jobsl = [(tmpl, binary, root, p, os.path.join(base, label, p.replace(os.sep, '__')),
              timeout) for p in mods]
    with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
        res = list(ex.map(_dump_job, jobsl))
    for r, j in zip(res, jobsl):
        r['dir'] = j[4]
    print(f'{label}: dumped {len(mods)} modules in {time.time() - t0:.1f}s')
    return {r['path']: r for r in res}


def _first_diff(da, db, files):
    for fn in files:
        pa, pb = os.path.join(da, fn), os.path.join(db, fn)
        if not (os.path.exists(pa) and os.path.exists(pb)):
            return f'{fn}: present in only one'
        if filecmp.cmp(pa, pb, shallow=False):
            continue
        with open(pa, 'rb') as x, open(pb, 'rb') as y:
            la, lb = x.read().splitlines(), y.read().splitlines()
        for i in range(max(len(la), len(lb))):
            xa = la[i] if i < len(la) else b'<eof>'
            xb = lb[i] if i < len(lb) else b'<eof>'
            if xa != xb:
                return (f'{fn}: line {i + 1} ({len(la)} vs {len(lb)} lines): '
                        f'{xa[:80]!r} != {xb[:80]!r}')
        return f'{fn}: differs'
    return None


def _cause(err):
    """The first informative stderr line: not a backtrace frame, not blank."""
    for ln in err.splitlines():
        t = ln.strip()
        if t and not re.match(r'^\d+\s+\S+\s+0x[0-9a-f]+', t):
            return t[:140]
    return (err.strip().splitlines() or [''])[-1][:140]


def _common(x, y):
    """(same, total) over the files both dumps produced."""
    both = sorted(set(x['files']) & set(y['files']))
    same = sum(filecmp.cmp(os.path.join(x['dir'], f), os.path.join(y['dir'], f),
                           shallow=False) for f in both)
    return same, len(both)


def compare(label_a, ra, label_b, rb):
    """Per-module verdict between two dump results. A side that exited non-zero
    is an ERROR naming its exit code and first real stderr line, plus how many
    of the files both sides DID write still agree (a crash after the .tok/.ast
    dumps is a different thing from a crash before them)."""
    out = {}
    for path, x in ra.items():
        y = rb.get(path)
        if x['rc'] != 0 or y is None or y['rc'] != 0:
            bad = [(l, r) for l, r in ((label_a, x), (label_b, y)) if r is None or r['rc'] != 0]
            msg = '; '.join(f"{l} exit {r['rc'] if r else '?'}: {_cause(r['err']) if r else ''}"
                            for l, r in bad)
            if x is not None and y is not None:
                same, tot = _common(x, y)
                msg += f' [partial: {same}/{tot} common files identical]'
            out[path] = ('ERROR', msg)
            continue
        files = sorted(set(x['files']) | set(y['files']))
        d = _first_diff(x['dir'], y['dir'], files)
        out[path] = ('DIFF', f'{label_a} vs {label_b}: {d}') if d else ('SAME', '')
    return out


def phase_use(a):
    work = os.path.abspath(a.work)
    stage_a = os.path.join(work, 'stageA', 'mojo')
    if not os.path.exists(stage_a):
        print(f'no stage-A binary at {stage_a}: run `build` first', file=sys.stderr)
        return 2
    mods = closure(a.entry, a.root, a.exclude)
    dumps = os.path.join(work, 'dumps')
    t_all = time.time()
    ref_t = shlex.split(a.ref_cmd)
    stg_t = shlex.split(a.stage_cmd)
    ref = _dump_all('ref', ref_t, sys.executable, a.root, mods, dumps, a.jobs, a.timeout)
    sa = _dump_all('stageA', stg_t, stage_a, a.root, mods, dumps, a.jobs, a.timeout)

    t1 = time.time()
    stage_b = os.path.join(work, 'stageB', 'mojo')
    os.makedirs(os.path.dirname(stage_b), exist_ok=True)
    p = subprocess.run([stage_a, 'build', os.path.join(a.root, a.entry), '-o', stage_b],
                       cwd=a.root, env=_env(a.root), capture_output=True, text=True,
                       timeout=a.timeout * 4)
    t_b = time.time() - t1
    print(f'stage-A built stage-B in {t_b:.1f}s rc={p.returncode}')
    sb = None
    if p.returncode == 0:
        sb = _dump_all('stageB', stg_t, stage_b, a.root, mods, dumps, a.jobs, a.timeout)
    else:
        print('stage-A could not build stage-B:\n' + p.stderr[-1500:], file=sys.stderr)

    v_ra = compare('ref', ref, 'stageA', sa)
    v_ab = compare('stageA', sa, 'stageB', sb) if sb else {}
    rows, bad = [], 0
    for path in mods:
        s1 = v_ra[path]
        s2 = v_ab.get(path, ('NOBUILD', 'stage-B binary was not built'))
        ok = s1[0] == 'SAME' and s2[0] == 'SAME'
        bad += not ok
        rows.append(dict(path=path, ref_vs_A=s1, A_vs_B=s2, ok=ok))
        if not ok:
            print(f'  DIVERGES {path}\n      ref/A : {s1[0]} {s1[1]}\n      A/B   : {s2[0]} {s2[1]}')
    from collections import Counter
    causes = Counter((r['ref_vs_A'][0], re.sub(r'\s*\[partial.*', '', r['ref_vs_A'][1])[:100])
                     for r in rows if not r['ok'])
    if causes:
        print('divergence by cause (ref vs stage-A):')
        for (k, why), n in causes.most_common(8):
            print(f'  {n:4d}  {k} {why}')
    with open(os.path.join(work, 'report.json'), 'w') as f:
        json.dump(dict(modules=rows, stageB_secs=t_b, stageB_rc=p.returncode,
                       total_secs=time.time() - t_all), f, indent=1)
    print(f'{len(mods) - bad}/{len(mods)} checks passed: modules identical across '
          f'reference, stage-A and stage-B ({time.time() - t_all:.1f}s)')
    return 0 if bad == 0 and p.returncode == 0 else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('phase', choices=['build', 'use', 'all', 'closure'])
    ap.add_argument('--root', default=HERE, help='tree holding the closure (default: this repo)')
    ap.add_argument('--entry', default='fire.py')
    ap.add_argument('--work', default=None, help='default: <root>/build/bootstrap_dylib')
    ap.add_argument('-j', '--jobs', type=int, default=max(1, (os.cpu_count() or 4) // 2))
    ap.add_argument('--exclude', default=','.join(DEFAULT_EXCLUDE),
                    help='comma-separated top-level packages left out of the closure')
    ap.add_argument('--ref-cmd', default='{bin} {repo}/fire.py --dump {file}')
    ap.add_argument('--stage-cmd', default='{bin} --dump {file}')
    ap.add_argument('--timeout', type=int, default=900, help='seconds per dump')
    a = ap.parse_args(argv)
    a.root = os.path.abspath(a.root)
    a.exclude = tuple(x for x in a.exclude.split(',') if x)
    a.work = a.work or os.path.join(a.root, 'build', 'bootstrap_dylib')
    if a.phase == 'closure':
        for m in closure(a.entry, a.root, a.exclude):
            print(m)
        return 0
    rc = 0
    if a.phase in ('build', 'all'):
        rc = phase_build(a)
    if a.phase in ('use', 'all') and rc == 0:
        rc = phase_use(a)
    return rc


if __name__ == '__main__':
    sys.exit(main())

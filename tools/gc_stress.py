#!/usr/bin/env python3
"""Stress the conservative collector (runtime/fire_gc.inc) on small compiled programs.

Why small programs: a block the collector frees while the program still uses it shows up in a program of
a few dozen lines run with a collection every Nth allocation, in seconds and a few MB, the same as it
does inside the self-hosted compiler after an hour. Developing against the compiler's own compile is the
slow way to find the same bug.

For every .py under the given directories (default tools/pydiff_corpus): build it once with fire.py,
run it with the collector off (the baseline: MOJO_GC=0) and with MOJO_GC_STRESS=N, and require identical
stdout and exit code. A program whose baseline does not build or does not exit cleanly is skipped (it
says nothing about the collector).

    python3 tools/gc_stress.py [-N 17] [-j 8] [--limit K] [--only SUBSTR] [DIR_OR_FILE ...]

Exit 0 only when no program diverged. Divergences are listed with the first differing line, and
`--keep` leaves the executables under build/gc_stress/ so a failure can be run under lldb:
    MOJO_GC_STRESS=17 lldb -b -o run -o 'bt 12' build/gc_stress/<name>
"""
import argparse
import concurrent.futures
import hashlib
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def programs(roots, only):
    out = []
    for r in roots:
        if os.path.isfile(r):
            out.append(r)
            continue
        for dirpath, dirnames, filenames in os.walk(r):
            dirnames.sort()
            for f in sorted(filenames):
                if f.endswith('.py'):
                    out.append(os.path.join(dirpath, f))
    if only:
        out = [p for p in out if only in p]
    return out


def run(exe, env_extra, timeout):
    env = dict(os.environ)
    for k in ('MOJO_GC', 'MOJO_GC_STRESS', 'MOJO_GC_MB', 'MOJO_GC_STATS', 'MOJO_GC_DEBUG'):
        env.pop(k, None)
    env.update(env_extra)
    try:
        r = subprocess.run([exe], capture_output=True, env=env, timeout=timeout)
        return r.returncode, r.stdout
    except subprocess.TimeoutExpired:
        return 'timeout', b''


def one(path, n, outdir, timeout):
    tag = hashlib.sha1(path.encode()).hexdigest()[:10]
    exe = os.path.join(outdir, os.path.basename(path)[:-3] + '_' + tag)
    b = subprocess.run([sys.executable, os.path.join(HERE, 'fire.py'), 'build', path, '-o', exe],
                       capture_output=True, text=True, cwd=HERE)
    if b.returncode != 0 or not os.path.exists(exe):
        return path, 'skip', 'does not build'
    base = run(exe, {'MOJO_GC': '0'}, timeout)
    if base[0] != 0:
        return path, 'skip', 'baseline exit %s' % (base[0],)
    got = run(exe, {'MOJO_GC_STRESS': str(n)}, timeout * 4)
    if got == base:
        return path, 'ok', ''
    if got[0] != base[0]:
        return path, 'FAIL', 'exit %s (baseline 0)' % (got[0],)
    a, c = base[1].splitlines(), got[1].splitlines()
    for i in range(max(len(a), len(c))):
        x = a[i] if i < len(a) else b'<eof>'
        y = c[i] if i < len(c) else b'<eof>'
        if x != y:
            return path, 'FAIL', 'line %d: want %r got %r' % (i + 1, x[:80], y[:80])
    return path, 'FAIL', 'output differs'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('roots', nargs='*', default=[os.path.join(HERE, 'tools', 'pydiff_corpus')])
    ap.add_argument('-N', type=int, default=17, help='collect on every Nth allocation')
    ap.add_argument('-j', type=int, default=8)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--only', default='')
    ap.add_argument('--timeout', type=int, default=60)
    ap.add_argument('--keep', action='store_true')
    a = ap.parse_args()
    progs = programs(a.roots, a.only)
    if a.limit:
        progs = progs[:a.limit]
    outdir = os.path.join(HERE, 'build', 'gc_stress') if a.keep else tempfile.mkdtemp(prefix='gc_stress_')
    os.makedirs(outdir, exist_ok=True)
    counts = {'ok': 0, 'skip': 0, 'FAIL': 0}
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.j) as ex:
        for path, status, why in ex.map(lambda p: one(p, a.N, outdir, a.timeout), progs):
            counts[status] += 1
            if status != 'ok':
                print('%-5s %s  %s' % (status, os.path.relpath(path, HERE), why), flush=True)
    print('gc_stress N=%d: %d ok, %d diverged, %d skipped of %d' %
          (a.N, counts['ok'], counts['FAIL'], counts['skip'], len(progs)))
    return 1 if counts['FAIL'] else 0


if __name__ == '__main__':
    sys.exit(main())

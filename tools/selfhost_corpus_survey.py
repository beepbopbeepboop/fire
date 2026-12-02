#!/usr/bin/env python3
"""Survey many small source files: stage2 (`mojo --dump`) against the Python reference
(`fire.py --dump`), and rank the files that differ by how small the difference is.

The bootstrap's own 48 inputs are few and the interesting ones are huge. A corpus of
hundreds of SMALL `.py` / `.mojo` files (the repo's tests, the stdlib) finds a
self-hosting defect on a file a human can read: the smaller the input and the earlier
the first difference, the cheaper the bisection. See tools/SELFHOST_TRACE_DIFF.md for
what to do with a file once it is picked.

    python3 tools/selfhost_corpus_survey.py --stage2 build/stage2/mojo \\
        --ref-root . --max-bytes 1500 --jobs 6 --out build/corpus_survey

Inputs: `--list FILE` (one path per line) or, by default, every tracked `*.py` /
`*.mojo` at most `--max-bytes` bytes (plus `--extra-dir` trees, e.g. a stdlib checkout).
Each input is dumped by BOTH tools from the same absolute path (so `#line` text agrees),
into `<out>/<n>/s2` and `<out>/<n>/ref`, and the four outputs are compared byte for
byte. `<out>/report.txt` lists, smallest input first, every file that differs and the
first differing position of each format; `<out>/summary.txt` has the tally.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import os
import subprocess
import sys

EXTS = ('tok', 'ast', 'ci', 'pyi')


def _tracked(root: str, max_bytes: int) -> list:
    out = subprocess.run(['git', 'ls-files', '*.py', '*.mojo'], cwd=root,
                         capture_output=True, text=True, check=True).stdout.split('\n')
    files = []
    for rel in out:
        if not rel or rel.startswith(('.claude/', '.tmp/', 'build/', 'artifacts/')):
            continue
        p = os.path.join(root, rel)
        try:
            if 0 < os.path.getsize(p) <= max_bytes:
                files.append(os.path.abspath(p))
        except OSError:
            pass
    return files


def _extra(dirs: list, max_bytes: int) -> list:
    files = []
    for d in dirs:
        for dp, _dn, fns in os.walk(d):
            for fn in fns:
                if fn.endswith(('.py', '.mojo')):
                    p = os.path.join(dp, fn)
                    try:
                        if 0 < os.path.getsize(p) <= max_bytes:
                            files.append(os.path.abspath(p))
                    except OSError:
                        pass
    return files


def _first_diff(a: str, b: str):
    try:
        x = open(a, 'rb').read()
    except OSError:
        return -2     # stage2 wrote nothing
    try:
        y = open(b, 'rb').read()
    except OSError:
        return -3     # the reference wrote nothing
    if x == y:
        return -1
    n = min(len(x), len(y))
    for i in range(n):
        if x[i] != y[i]:
            return i
    return n


def _run_one(args):
    idx, path, a = args
    base = os.path.join(a.out, str(idx))
    s2, ref = os.path.join(base, 's2'), os.path.join(base, 'ref')
    os.makedirs(s2, exist_ok=True)
    os.makedirs(ref, exist_ok=True)
    env2 = dict(os.environ, MOJO_HOME=a.ref_root, PYTHONPATH=a.ref_root)
    envr = dict(os.environ, PYTHONPATH=a.ref_root)
    rc2 = rcr = None
    try:
        rc2 = subprocess.run([a.stage2, '--dump', path], cwd=s2, env=env2, timeout=a.timeout,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    except subprocess.TimeoutExpired:
        rc2 = 'timeout'
    try:
        rcr = subprocess.run([sys.executable, os.path.join(a.ref_root, 'fire.py'), '--dump', path],
                             cwd=ref, env=envr, timeout=a.timeout * 3,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    except subprocess.TimeoutExpired:
        rcr = 'timeout'
    stem = os.path.splitext(os.path.basename(path))[0]
    diffs = {e: _first_diff(os.path.join(s2, f'{stem}.{e}'), os.path.join(ref, f'{stem}.{e}'))
             for e in EXTS}
    return idx, path, os.path.getsize(path), rc2, rcr, diffs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--stage2', required=True, help='the self-hosted `mojo` binary')
    ap.add_argument('--ref-root', default='.', help='tree whose fire.py is the reference '
                    '(use the tree the stage2 binary was built from)')
    ap.add_argument('--list', help='file with one input path per line')
    ap.add_argument('--max-bytes', type=int, default=1500)
    ap.add_argument('--extra-dir', action='append', default=[])
    ap.add_argument('--jobs', type=int, default=6)
    ap.add_argument('--timeout', type=int, default=60, help='per stage2 run, seconds')
    ap.add_argument('--out', default='build/corpus_survey')
    ap.add_argument('--limit', type=int, default=0)
    a = ap.parse_args()
    a.ref_root = os.path.abspath(a.ref_root)
    a.stage2 = os.path.abspath(a.stage2)
    a.out = os.path.abspath(a.out)
    os.makedirs(a.out, exist_ok=True)
    if a.list:
        files = [l.strip() for l in open(a.list) if l.strip()]
    else:
        files = _tracked(a.ref_root, a.max_bytes) + _extra(a.extra_dir, a.max_bytes)
    files = sorted(set(files), key=lambda p: (os.path.getsize(p), p))
    if a.limit:
        files = files[:a.limit]
    print(f'{len(files)} inputs', flush=True)
    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as ex:
        for r in ex.map(_run_one, [(i, p, a) for i, p in enumerate(files)]):
            rows.append(r)
    same = sum(1 for r in rows if all(v == -1 for v in r[5].values()))
    bad = [r for r in rows if not all(v == -1 for v in r[5].values())]
    bad.sort(key=lambda r: (r[2], r[1]))
    with open(os.path.join(a.out, 'report.txt'), 'w') as f:
        for idx, path, size, rc2, rcr, d in bad:
            cols = ' '.join(f'{e}={"=" if v == -1 else ("s2-none" if v == -2 else ("ref-none" if v == -3 else v))}'
                            for e, v in d.items())
            f.write(f'{size:6d}  #{idx:<4d} s2rc={rc2} refrc={rcr}  {cols}  {path}\n')
    tally = {e: sum(1 for r in rows if r[5][e] == -1) for e in EXTS}
    with open(os.path.join(a.out, 'summary.txt'), 'w') as f:
        f.write(f'inputs {len(rows)}  fully identical {same}  differing {len(bad)}\n')
        f.write('identical per format: ' + '  '.join(f'{e} {tally[e]}' for e in EXTS) + '\n')
        crashes = sum(1 for r in rows if r[3] not in (0,))
        f.write(f'stage2 non-zero/timeout exits: {crashes}\n')
    print(open(os.path.join(a.out, 'summary.txt')).read())
    print(f'report: {os.path.join(a.out, "report.txt")}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Ratchet self-host defects without rebuilding the self-hosted compiler each time.

Three checks, cheapest first. Each keeps a list of what is known to fail, and
fails when something NOT on the list breaks, or something on it starts passing
(run with --update to record the progress). The lists only shrink.

    python3 tools/ratchet.py cases [NAME...]        # make ratchet
        Each tools/ratchet_cases/*.py is built with `fire.py build`, run, and
        compared with CPython (stdout and exit code). About a minute per case.

    python3 tools/ratchet.py markers FIRE_CI        # make ratchet-markers FIRE_CI=...
        Lists every (function, name) where the generated C of the compiler reads
        `name` as a constant 0. No build and no run: it reads a fire.ci that an
        earlier self-build left in <dir>/work/.fire.build/.

    python3 tools/ratchet.py files SHDIR [FILE...]  # make ratchet-files SH=...
        Runs an ALREADY BUILT <SHDIR>/mojo_selfhost over single .py files (default:
        every small program under tools/) and compares each `.ci` with the reference's.
        Collects every failure in one pass; no rebuild.

The working loop: collect failures with `files` and `markers`, reduce each to a
small program in ratchet_cases/, fix until `ratchet` is green, and only then
self-build again (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).
"""
import argparse
import concurrent.futures
import difflib
import glob
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import selfhost_probe  # noqa: E402

CASES = os.path.join(HERE, 'ratchet_cases')
KNOWN_CASES = os.path.join(CASES, 'KNOWN_FAILING')
KNOWN_MARKERS = os.path.join(HERE, 'ratchet_markers.txt')
KNOWN_FILES = os.path.join(HERE, 'ratchet_files.txt')


def read_list(path):
    if not os.path.exists(path):
        return set()
    with open(path) as f:
        return {ln.strip() for ln in f if ln.strip() and not ln.startswith('#')}


def verdict(failing, ran, path, update):
    """Compare this run's failures with the recorded list. `ran` limits the
    comparison, so a run over a few names never drops the others."""
    known = read_list(path)
    new = sorted(failing - known)
    fixed = sorted((known & ran) - failing)
    for n in new:
        print('NEW FAILURE ' + n)
    for n in fixed:
        print('NOW PASSING ' + n)
    print('ratchet: %d checked, %d failing (%d known, %d new), %d newly passing'
          % (len(ran), len(failing), len(failing & known), len(new), len(fixed)))
    if update:
        with open(path, 'w') as f:
            f.write(''.join(n + '\n' for n in sorted((known - ran) | failing)))
        print('wrote ' + os.path.relpath(path, ROOT))
        return 0
    return 1 if new or fixed else 0


def run_case(src):
    name = os.path.splitext(os.path.basename(src))[0]
    with tempfile.TemporaryDirectory() as d:
        want = subprocess.run([sys.executable, src], cwd=d, capture_output=True,
                              text=True, timeout=60)
        exe = os.path.join(d, name)
        try:
            built = subprocess.run([sys.executable, os.path.join(ROOT, 'fire.py'),
                                    'build', src, '-o', exe],
                                   cwd=d, capture_output=True, text=True, timeout=900)
            if built.returncode != 0:
                return name, 'build failed: ' + built.stderr.strip()[-300:]
            got = subprocess.run([exe], cwd=d, capture_output=True, text=True,
                                 errors='replace', timeout=60)
        except subprocess.TimeoutExpired:
            return name, 'timed out'
        if (got.returncode, got.stdout) != (want.returncode, want.stdout):
            diff = difflib.unified_diff(want.stdout.split('\n'), got.stdout.split('\n'),
                                        'cpython', 'compiled', lineterm='', n=0)
            return name, 'rc=%d\n%s' % (got.returncode, '\n'.join(list(diff)[:12]))
        return name, ''


def cases(args):
    # A leading underscore marks a helper module that a case imports.
    srcs = sorted(s for s in glob.glob(os.path.join(CASES, '*.py'))
                  if not os.path.basename(s).startswith('_'))
    if args.names:
        srcs = [s for s in srcs if any(n in os.path.basename(s) for n in args.names)]
    if not srcs:
        print('no cases match')
        return 2
    failing, ran = set(), set()
    known = read_list(KNOWN_CASES)
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for name, why in pool.map(run_case, srcs):
            ran.add(name)
            if why:
                failing.add(name)
                if name not in known or args.names:
                    print('--- %s: %s' % (name, why))
    return verdict(failing, ran, KNOWN_CASES, args.update)


# A function definition line in the generated C, and the marker for a name the
# code generator could not resolve (it emits a constant 0 in its place).
_DEF = re.compile(r'^(?:__GIMPLE\s+)?[A-Za-z_][\w \*]*?\b(\w+) \([^;]*\)\s*$')
_UNDECLARED = re.compile(r'ct param or undeclared: (\w+)')


def marker_census(lines):
    found, fn = set(), '<toplevel>'
    for line in lines:
        m = _DEF.match(line)
        if m:
            # The 6-hex-digit suffix is a signature hash that moves with edits.
            fn = re.sub(r'_[0-9a-f]{6}$', '', m.group(1))
            continue
        for name in _UNDECLARED.findall(line):
            found.add('%s %s' % (fn, name))
    return found


def markers(args):
    with open(args.fire_ci, errors='replace') as f:
        found = marker_census(f)
    known = read_list(KNOWN_MARKERS)
    return verdict(found, found | known, KNOWN_MARKERS, args.update)


def default_files():
    """Every small program in the tree. NOT the compiler's own modules: each one
    imports most of the compiler, so a single reference dump of
    mojo/middle/calls_shared.py was still running after 9 CPU minutes."""
    out = []
    for pat in ('tools/selfhost_programs/*.mojo', 'tools/pydiff_corpus/**/*.py',
                'tools/ratchet_cases/*.py'):
        out += sorted(glob.glob(os.path.join(ROOT, pat), recursive=True))
    return out


def run_file(exe, src, out_dir, keep):
    rel = os.path.relpath(os.path.abspath(src), ROOT)
    work = os.path.join(out_dir, rel.replace(os.sep, '__'))
    os.makedirs(work, exist_ok=True)
    ci = os.path.join(work, os.path.splitext(os.path.basename(src))[0] + '.ci')

    def take():
        if not os.path.exists(ci):
            return False, ''
        with open(ci, encoding='utf8', errors='replace') as f:
            text = f.read()
        os.unlink(ci)
        return True, text

    take()
    try:
        ref_run = selfhost_probe.run_reference(os.path.abspath(src), work)
    except subprocess.TimeoutExpired:
        return rel, 'SKIP'
    ref_has, ref = take()
    rc, stderr, _ = selfhost_probe.run_bounded([exe, '--dump-full', os.path.abspath(src)], work)
    got_has, got = take()
    diff = list(difflib.unified_diff(ref.split('\n'), got.split('\n'), 'ref', 'self',
                                     lineterm='', n=0))
    res = selfhost_probe.classify(ref_run.returncode, (ref_run.stdout or '') + (ref_run.stderr or ''),
                                  ref_has, rc, stderr, got_has, diff)
    if res == 'DIFFERENT' and keep:
        with open(os.path.join(work, 'diff.txt'), 'w') as f:
            f.write('\n'.join(diff) + '\n' + stderr[-2000:])
    return rel, res


def files(args):
    shdir = os.path.abspath(args.shdir)
    exe = os.path.join(shdir, 'mojo_selfhost')
    if not os.path.exists(exe):
        print('no binary at %s (tools/selfhost_probe.py build <dir>)' % exe)
        return 2
    out_dir = os.path.join(shdir, 'ratchet')
    selfhost_probe.MAX_SECONDS = args.timeout
    srcs = args.files or default_files()
    failing, ran = set(), set()
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for rel, res in pool.map(lambda s: run_file(exe, s, out_dir, True), srcs):
            print('%-60s %s' % (rel, res), flush=True)
            if res == 'SKIP':
                continue
            ran.add(rel)
            if res == 'DIFFERENT':
                failing.add(rel)
    print('diffs under ' + out_dir)
    return verdict(failing, ran, KNOWN_FILES, args.update)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('cases')
    p.add_argument('names', nargs='*')
    p.add_argument('-j', '--jobs', type=int, default=4)
    p.set_defaults(fn=cases)
    p = sub.add_parser('markers')
    p.add_argument('fire_ci')
    p.set_defaults(fn=markers)
    p = sub.add_parser('files')
    p.add_argument('shdir')
    p.add_argument('files', nargs='*')
    p.add_argument('-j', '--jobs', type=int, default=4)
    p.add_argument('--timeout', type=int, default=600)
    p.set_defaults(fn=files)
    for p in sub.choices.values():
        p.add_argument('--update', action='store_true', help='record this run as the known list')
    args = ap.parse_args()
    return args.fn(args)


if __name__ == '__main__':
    sys.exit(main())

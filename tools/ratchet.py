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

    python3 tools/ratchet.py files BINARY [FILE...]  # make ratchet-files
        Runs an ALREADY BUILT self-hosted compiler (BINARY, or a directory
        holding `mojo` or `mojo_selfhost`) with `--dump` over one file at a
        time and compares each `.ci` with the Python compiler's: the same
        identity `bootstrap-verify` checks, without building anything. With no
        FILE: every module `fire.py` imports, every root source, and the small
        programs under tools/. Collects every failure in one pass.

    python3 tools/ratchet.py diffs                   # make ratchet-diffs
        Groups what the last `files` run left in build/ratchet_files into
        distinct differences (by function and declaration), most widespread
        first, each with the smallest file that shows it. No build, no run.

The working loop: collect failures with `files` and `markers`, reduce each to a
small program in ratchet_cases/, fix until `ratchet` is green, and only then
self-build again (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).
"""
import argparse
import ast
import collections
import concurrent.futures
import difflib
import filecmp
import glob
import os
import re
import shutil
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


def import_closure(start):
    """The repo's own modules reachable from `start` by import statements."""
    seen, todo = set(), [start]
    while todo:
        rel = todo.pop()
        if rel in seen:
            continue
        seen.add(rel)
        with open(os.path.join(ROOT, rel), errors='replace') as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [node.module] + [node.module + '.' + a.name for a in node.names]
            else:
                continue
            for mod in mods:
                base = mod.replace('.', '/')
                for cand in (base + '.py', base + '/__init__.py'):
                    if os.path.exists(os.path.join(ROOT, cand)):
                        todo.append(cand)
    return seen


DUMP_LIMIT_GB = 20  # mojo/middle/comptime.py peaks at 13.5 GiB self-built


def default_files():
    """The compiler's own modules, the root sources and the small programs."""
    out = {os.path.join(ROOT, rel) for rel in import_closure('fire.py')}
    for pat in ('*.mojo', 'tools/selfhost_programs/*.mojo', 'tools/pydiff_corpus/**/*.py',
                'tools/ratchet_cases/*.py'):
        out.update(glob.glob(os.path.join(ROOT, pat), recursive=True))
    # Smallest first: most results arrive early, the large modules last.
    return sorted(out, key=lambda p: (os.path.getsize(p), p))


# The line both compilers print when they refuse a program.
_REFUSAL = re.compile(r'compile_to_gimple failed: (.+)')


# Everything `--dump` writes beside the `.ci`: bootstrap compares these too.
_SIDE_OUTPUTS = ('.tok', '.ast', '.pyi')


def side_differences(src, ref_dir, got_dir) -> list:
    """The `_SIDE_OUTPUTS` suffixes whose two files differ (or exist on one side)."""
    stem = os.path.splitext(os.path.basename(src))[0]
    out = []
    for suffix in _SIDE_OUTPUTS:
        a, b = os.path.join(ref_dir, stem + suffix), os.path.join(got_dir, stem + suffix)
        here, there = os.path.exists(a), os.path.exists(b)
        if here != there or (here and not filecmp.cmp(a, b, False)):
            out.append(suffix)
    return out


def dump(argv, src, work):
    """One `--dump` in `work`; (return code, the `.ci` text or None, the error)."""
    ci = os.path.join(work, os.path.splitext(os.path.basename(src))[0] + '.ci')
    for stale in [ci] + [os.path.splitext(ci)[0] + suffix for suffix in _SIDE_OUTPUTS]:
        if os.path.exists(stale):
            os.unlink(stale)
    env = dict(os.environ, MOJO_HOME=ROOT, PYTHONPATH=ROOT)
    # memcap does the timing: it kills the whole tree, while a timeout here would
    # kill only memcap and leave the compiler running.
    minutes = selfhost_probe.MAX_SECONDS / 60
    try:
        # Each compile has its own ceiling: one oversized module is one FAILED
        # line, not the end of the run.
        rc = subprocess.run([sys.executable, os.path.join(HERE, 'memcap.py'), '--limit-gb',
                             str(DUMP_LIMIT_GB), '--time-limit-min', str(minutes),
                             '--', *argv, '--dump', src],
                            cwd=work, env=env, capture_output=True,
                            timeout=selfhost_probe.MAX_SECONDS + 300)
    except subprocess.TimeoutExpired:
        return 'timeout', None, ''
    if rc.returncode != 0:
        # Kept: a failure that does not reproduce leaves nothing else to read.
        with open(os.path.join(work, 'dump.log'), 'wb') as f:
            f.write(rc.stdout + rc.stderr)
        # A compiler may leave a partial `.ci` behind when it refuses.
        said = _REFUSAL.findall((rc.stdout + rc.stderr).decode('utf8', 'replace'))
        return rc.returncode, None, said[-1] if said else ''
    if not os.path.exists(ci):
        return rc.returncode, None, ''
    with open(ci, encoding='utf8', errors='replace') as f:
        return rc.returncode, f.read(), ''


def run_file(exe, src, out_dir):
    src = os.path.abspath(src)
    rel = os.path.relpath(src, ROOT)
    # One level per side below `out_dir`, so both see the same relative paths
    # and the `#line` directives agree.
    name = rel.replace(os.sep, '__')
    ref_dir, got_dir = os.path.join(out_dir, 'ref', name), os.path.join(out_dir, 'self', name)
    os.makedirs(ref_dir, exist_ok=True)
    os.makedirs(got_dir, exist_ok=True)
    _, ref, refused = dump([sys.executable, os.path.join(ROOT, 'fire.py')], src, ref_dir)
    rc, got, said = dump([exe], src, got_dir)
    if ref is None:
        # A program one `.ci` cannot hold: identity is the same refusal.
        if not refused:
            return rel, 'SKIP', 'the Python compiler wrote no .ci'
        if got is None and said == refused:
            return rel, 'identical', 'both refuse'
        return rel, 'DIFFERENT', 'only the Python compiler refuses like this'
    if got is None:
        return rel, 'FAILED', 'rc=%s' % rc
    if got != ref:
        return rel, 'DIFFERENT', '%d vs %d bytes' % (len(ref), len(got))
    sides = side_differences(src, ref_dir, got_dir)
    if sides:
        return rel, 'DIFFERENT', 'same .ci, %s differ' % ' '.join(sides)
    return rel, 'identical', ''


def files(args):
    exe = os.path.abspath(args.binary)
    if os.path.isdir(exe):
        found = [p for p in (os.path.join(exe, n) for n in ('mojo_selfhost', 'mojo'))
                 if os.path.isfile(p)]
        exe = found[0] if found else os.path.join(exe, 'mojo')
    if not os.path.isfile(exe):
        print('no binary at %s' % exe)
        return 2
    out_dir = os.path.join(ROOT, 'build', 'ratchet_files')
    selfhost_probe.MAX_SECONDS = args.timeout
    srcs = args.files or default_files()
    if not args.files:
        # A full run starts empty: `diffs` reads every pair it finds, and a
        # file not yet reached would still show the previous binary's output.
        shutil.rmtree(out_dir, ignore_errors=True)
    failing, ran = set(), set()
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        jobs = [pool.submit(run_file, exe, s, out_dir) for s in srcs]
        for job in concurrent.futures.as_completed(jobs):
            rel, res, why = job.result()
            print('%-60s %s %s' % (rel, res, why), flush=True)
            if res == 'SKIP':
                continue
            ran.add(rel)
            if res != 'identical':
                failing.add(rel)
    print('outputs under ' + out_dir)
    return verdict(failing, ran, KNOWN_FILES, args.update)


# Temporaries, string-literal slots and block labels number sequentially, so one
# extra one renames everything after it.
_NUMBERED = re.compile(r'\b_t\d+\b|\b_slit_\d+\b|\bbb_\d+\b')
_LOCAL_DECL = re.compile(r'^\s+[\w ]+[ *]+_t\d+;$')
_HEAD = re.compile(r'\b(\w+) ?\(')


def split_ci(path):
    """(top-level lines, {function name: [body lines]}) of one generated file,
    with `#line` directives, temporary declarations and numbering removed."""
    tops, funcs, body, prev = [], {}, None, ''
    with open(path, encoding='utf8', errors='replace') as f:
        for raw in f:
            line = raw.rstrip('\n')
            if line.startswith('#line') or _LOCAL_DECL.match(line) or not line.strip():
                continue
            line = _NUMBERED.sub('N', line)
            if body is None:
                if line.endswith('{') and line != '{' and '(' in line and not line[0].isspace() \
                        and line.startswith(('static ', 'int', 'char', 'void', '__GIMPLE', 'Mojo')):
                    head = _HEAD.search(line)
                    body = funcs.setdefault(head.group(1) if head else line, [line])
                elif line == '{':
                    head = _HEAD.search(prev)
                    name = head.group(1) if head else prev
                    if tops and tops[-1] == prev:
                        tops.pop()
                    body = funcs.setdefault(name, [prev])
                else:
                    tops.append(line)
                    prev = line
            elif line == '}':
                body = None
            else:
                body.append(line)
    return tops, funcs


def first_hunk(a, b):
    """The first lines at which two function bodies disagree."""
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return tuple(x.strip() for x in a[i:i + 3]), tuple(x.strip() for x in b[i:i + 3])


# One key for a whole family of per-name declarations.
_FUNCPTR = re.compile(r'_funcptr_\w+ = \(void \*\)\w+')


def file_faults(ref, got):
    """The distinct ways two generated files differ, as hashable keys."""
    (at, af), (bt, bf) = split_ci(ref), split_ci(got)
    out = []
    ac, bc = collections.Counter(at), collections.Counter(bt)
    for side, extra in (('only python', ac - bc), ('only self', bc - ac)):
        out.extend({(side + ' declaration', _FUNCPTR.sub('_funcptr_X = X', line)) for line in extra})
    for side, names in (('only python', af.keys() - bf.keys()), ('only self', bf.keys() - af.keys())):
        out.extend((side + ' function', n) for n in names)
    for n in af.keys() & bf.keys():
        if af[n] != bf[n]:
            out.append(('body', n, first_hunk(af[n], bf[n])))
    if not out and (at != bt or list(af) != list(bf)):
        out.append(('order only', 'top-level' if at != bt else 'functions'))
    if not out:
        out.append(('numbering only', ''))
    return out


def diffs(args):
    """Group the differences the last `files` run left under build/ratchet_files."""
    base = os.path.join(ROOT, 'build', 'ratchet_files')
    where = collections.defaultdict(list)
    for name in sorted(os.listdir(os.path.join(base, 'ref'))):
        ci = os.path.splitext(name.split('__')[-1])[0] + '.ci'
        ref, got = os.path.join(base, 'ref', name, ci), os.path.join(base, 'self', name, ci)
        if not (os.path.exists(ref) and os.path.exists(got)) or filecmp.cmp(ref, got, False):
            continue
        for key in file_faults(ref, got):
            where[key].append((os.path.getsize(ref), name.replace('__', '/')))
    ranked = sorted(where.items(), key=lambda kv: (-len(kv[1]), min(kv[1])))
    print('%d distinct differences' % len(ranked))
    sides = collections.defaultdict(list)
    for name in sorted(os.listdir(os.path.join(base, 'ref'))):
        src = name.split('__')[-1]
        for suffix in side_differences(src, os.path.join(base, 'ref', name),
                                       os.path.join(base, 'self', name)):
            sides[suffix].append(name.replace('__', '/'))
    for suffix, names in sorted(sides.items()):
        print('%4d files differ in %s  [first: %s]' % (len(names), suffix, names[0]))
    for key, hits in ranked[:args.top]:
        print('%4d files  %s  [smallest: %s]' % (len(hits), key[0], min(hits)[1]))
        if key[0] == 'body':
            print('      in ' + key[1])
            for tag, lines in zip(('py  ', 'self'), key[2]):
                for line in lines:
                    print('      %s %s' % (tag, line[:150]))
        elif key[1]:
            print('      ' + key[1][:150])
    return 0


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
    p.add_argument('binary')
    p.add_argument('files', nargs='*')
    p.add_argument('-j', '--jobs', type=int, default=4)
    p.add_argument('--timeout', type=int, default=600)
    p.set_defaults(fn=files)
    p = sub.add_parser('diffs')
    p.add_argument('--top', type=int, default=40)
    p.set_defaults(fn=diffs)
    for p in sub.choices.values():
        p.add_argument('--update', action='store_true', help='record this run as the known list')
    args = ap.parse_args()
    return args.fn(args)


if __name__ == '__main__':
    sys.exit(main())

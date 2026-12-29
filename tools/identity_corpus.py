#!/usr/bin/env python3
"""Compare the Python compiler and a self-built one over whole source trees.

    identity_corpus.py run BINARY OUT ROOT...   compare every .py under each ROOT
    identity_corpus.py report OUT               count results and group them

`run --failing-in PREV` takes, instead of ROOTs, the files that an earlier run
into PREV did not record as identical or both-refuse: the retest after a fix.

`run` appends one line per file to OUT/results.tsv: result, lines, sha1, path,
detail.  Running it again with the same OUT skips every file already recorded
with the same sha1, so it can be stopped and resumed.  Outputs are kept (under
OUT/work) only for files that are not identical.

Results:
  identical     every `--dump` output matches
  both-refuse   both compilers reject the file with the same message
  DIFFERENT     both wrote output and it differs, or their refusals differ
  SELF-FAILED   only the self-built compiler failed
  PY-FAILED     the Python compiler failed without a diagnostic (the self-built
                one's exit is in the detail)

`--tree` names the source tree the binary was built from: its fire.py is the
reference compiler.  It defaults to the tree holding this script.
"""

import argparse
import collections
import concurrent.futures
import hashlib
import os
import shutil
import sys
import time

# Build output, VCS data and other agents' copies of the tree.
_SKIP_DIRS = {'.git', '.claude', '.tmp', '__pycache__', 'node_modules'}
# Skipped only at the top of a root: CPython's Tools/build/ is source.
_SKIP_AT_TOP = {'build'}


def failing(prev):
    """The files an earlier run recorded as not matching."""
    return sorted(path for path, row in read_results(prev).items()
                  if row[0] not in ('identical', 'both-refuse') and os.path.isfile(path))


def sources(roots):
    for root in roots:
        top = os.path.abspath(root)
        for directory, subdirs, names in os.walk(top):
            skip = _SKIP_DIRS | (_SKIP_AT_TOP if directory == top else set())
            subdirs[:] = sorted(d for d in subdirs if d not in skip)
            for name in sorted(names):
                path = os.path.join(directory, name)
                if name.endswith('.py') and os.path.isfile(path):
                    yield path


def describe(path):
    """(size, line count, sha1) of one source file."""
    with open(path, 'rb') as f:
        data = f.read()
    lines = data.count(b'\n') + (1 if data and not data.endswith(b'\n') else 0)
    return len(data), lines, hashlib.sha1(data).hexdigest()


def compare(ratchet, tree, exe, path, work):
    """(result, detail) of one file."""
    key = hashlib.sha1(path.encode()).hexdigest()[:16]
    ref_dir, got_dir = os.path.join(work, 'ref', key), os.path.join(work, 'self', key)
    os.makedirs(ref_dir, exist_ok=True)
    os.makedirs(got_dir, exist_ok=True)
    py = [sys.executable, os.path.join(tree, 'fire.py')]
    ref_rc, ref, refused = ratchet.dump(py, path, ref_dir)
    rc, got, said = ratchet.dump([exe], path, got_dir)
    if ref is None and not refused:
        result, detail = 'PY-FAILED', 'python rc=%s, self rc=%s' % (ref_rc, rc)
    elif ref is None:
        if got is None and said == refused:
            result, detail = 'both-refuse', refused
        else:
            result, detail = 'DIFFERENT', 'python refuses: %s / self rc=%s: %s' % (refused, rc, said)
    elif got is None:
        result, detail = 'SELF-FAILED', 'rc=%s %s' % (rc, said)
    else:
        differ = (['.ci'] if got != ref else []) + ratchet.side_differences(path, ref_dir, got_dir)
        result, detail = ('DIFFERENT', ' '.join(differ)) if differ else ('identical', '')
    if result in ('identical', 'both-refuse'):
        shutil.rmtree(ref_dir, ignore_errors=True)
        shutil.rmtree(got_dir, ignore_errors=True)
    return result, ' '.join(detail.split())[:300]


def read_results(out):
    """{path: (result, lines, sha1, detail)}, the latest row for each path."""
    rows = {}
    table = os.path.join(out, 'results.tsv')
    if os.path.exists(table):
        with open(table, encoding='utf8', errors='surrogateescape') as f:
            for line in f:
                part = line.rstrip('\n').split('\t')
                if len(part) == 5:
                    result, lines, sha1, path, detail = part
                    rows[path] = (result, int(lines), sha1, detail)
    return rows


def run(ratchet, args):
    tree, out = os.path.abspath(args.tree), os.path.abspath(args.out)
    exe = os.path.abspath(args.binary)
    ratchet.DUMP_LIMIT_GB = args.limit_gb
    ratchet.selfhost_probe.MAX_SECONDS = args.timeout
    os.makedirs(out, exist_ok=True)
    done = read_results(out)
    todo = []
    if bool(args.roots) == bool(args.failing_in):
        print('give ROOTs or --failing-in, not both')
        return 2
    for path in failing(args.failing_in) if args.failing_in else sources(args.roots):
        size, lines, sha1 = describe(path)
        if path not in done or done[path][2] != sha1:
            todo.append((size, path, lines, sha1))
    todo.sort()  # smallest first: most results, and most distinct causes, early
    print('%d to compare, %d already recorded' % (len(todo), len(done)), flush=True)
    work = os.path.join(out, 'work')
    start = time.time()
    with open(os.path.join(out, 'results.tsv'), 'a', encoding='utf8',
              errors='surrogateescape') as table, \
            concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        jobs = {pool.submit(compare, ratchet, tree, exe, path, work): (path, lines, sha1)
                for _, path, lines, sha1 in todo}
        for n, job in enumerate(concurrent.futures.as_completed(jobs), 1):
            path, lines, sha1 = jobs[job]
            result, detail = job.result()
            table.write('%s\t%d\t%s\t%s\t%s\n' % (result, lines, sha1, path, detail))
            table.flush()
            if n % 100 == 0 or n == len(todo):
                print('%d/%d after %d min' % (n, len(todo), (time.time() - start) / 60), flush=True)
    return 0


def report(ratchet, args):
    out = os.path.abspath(args.out)
    rows = read_results(out)
    total = collections.Counter(r[0] for r in rows.values())
    print('%d files: %s' % (len(rows), ', '.join('%d %s' % (n, k) for k, n in total.most_common())))
    groups = collections.defaultdict(list)
    for path, (result, lines, _, detail) in rows.items():
        if result in ('identical', 'both-refuse'):
            continue
        keys = [(result, detail)]
        if result == 'DIFFERENT' and detail.startswith('.'):
            key = hashlib.sha1(path.encode()).hexdigest()[:16]
            ci = os.path.splitext(os.path.basename(path))[0] + '.ci'
            ref, got = (os.path.join(out, 'work', side, key, ci) for side in ('ref', 'self'))
            if detail.split()[0] == '.ci' and os.path.exists(ref) and os.path.exists(got):
                keys = [(result, repr(k)[:200]) for k in ratchet.file_faults(ref, got)]
        for k in keys:
            groups[k].append((lines, path))
    for (result, detail), hits in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:args.top]:
        print('%5d %-11s %s\n      smallest: %s (%d lines)'
              % (len(hits), result, detail, min(hits)[1], min(hits)[0]))
    return 0


def main():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tree', default=here)
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('run')
    r.add_argument('binary')
    r.add_argument('out')
    r.add_argument('roots', nargs='*')
    r.add_argument('--failing-in', metavar='PREV', help='retest the failures of an earlier run')
    r.add_argument('-j', '--jobs', type=int, default=6)
    r.add_argument('--limit-gb', type=int, default=6, help='memory ceiling per compile')
    r.add_argument('--timeout', type=int, default=600, help='seconds per compile')
    p = sub.add_parser('report')
    p.add_argument('out')
    p.add_argument('--top', type=int, default=60)
    args = ap.parse_args()
    sys.path.insert(0, os.path.join(os.path.abspath(args.tree), 'tools'))
    import ratchet
    return (run if args.cmd == 'run' else report)(ratchet, args)


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Noise-filtered diff of the C a self-hosted binary emitted vs the Python reference.

`tools/selfhost_probe.py probe <dir> corpus pydiff:N` leaves, per program,
`<dir>/probe/<prog>.ref` (Python reference C) and `<prog>.ci` (self-hosted C). A raw
`diff` of the two opens with hundreds of lines of temp-declaration churn
(`int64_t _t12;` vs `char * _t12;`) that hide the first REAL hunk. This strips `#line`
markers and bare `_tN` declarations from both sides, then diffs.

    tools/selfhost_cdiff.py <probe-dir> <program-prefix> [--lines 40] [--decls]
    tools/selfhost_cdiff.py gir-artifacts/sh39 params_20 --lines 60

`--decls` keeps the temp declarations (when the divergence IS a declared type).
Exit: 0 identical after filtering, 1 differences (printed), 2 no unique program match.
See doc/SELFHOST_DIVERGENCE_WORKFLOW.md.
"""
import argparse
import difflib
import glob
import os
import re
import sys

DECL = re.compile(
    r'^\s+(int64_t|_Bool|int|char \*|double|void \*|MojoList \*|MojoDict \*) _t\d+;\s*$')


def load(path, keep_decls):
    out = []
    with open(path, errors='replace') as f:
        for line in f:
            if line.startswith('#line'):
                continue
            if not keep_decls and DECL.match(line):
                continue
            out.append(line.rstrip('\n'))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('probe_dir')
    ap.add_argument('program', help='program name or unique prefix, e.g. params_20')
    ap.add_argument('--lines', type=int, default=40, help='max diff lines to print')
    ap.add_argument('--decls', action='store_true', help='keep _tN declarations')
    a = ap.parse_args()
    sub = os.path.join(a.probe_dir, 'probe')
    pdir = sub if os.path.isdir(sub) else a.probe_dir
    hits = sorted(glob.glob(os.path.join(pdir, a.program + '*.ref')))
    if len(hits) != 1:
        print('selfhost_cdiff: %d programs match %r in %s' % (len(hits), a.program, pdir),
              file=sys.stderr)
        for h in hits[:10]:
            print('  ' + os.path.basename(h), file=sys.stderr)
        return 2
    base = hits[0][:-len('.ref')]
    ref = load(base + '.ref', a.decls)
    ci = load(base + '.ci', a.decls)
    diff = list(difflib.unified_diff(ref, ci, 'reference', 'self-hosted', n=3, lineterm=''))
    if not diff:
        print('identical after filtering: ' + os.path.basename(base))
        return 0
    for line in diff[:a.lines]:
        print(line[:160])
    if len(diff) > a.lines:
        print('... %d more diff lines' % (len(diff) - a.lines))
    return 1


if __name__ == '__main__':
    sys.exit(main())

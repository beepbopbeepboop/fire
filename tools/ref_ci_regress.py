#!/usr/bin/env python3
"""Reference-output regression: re-dump every probe program with `fire.py --dump-full` and
compare against the stored reference `.ref` a `selfhost_probe.py probe` run left in
`<probe_dir>/probe/` (line directives dropped). Exit 0 only when every program is byte-identical.

    python3 tools/ref_ci_regress.py <probe_dir> [-j N]

Use it after a change that must be behaviour-preserving for the REFERENCE compiler (a flag-gated
or defensive change), where the self-host probe itself would take a 30-minute build to answer."""
import concurrent.futures as cf
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def one(args):
    src, ref = args
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'fire.py'), '--dump-full', src],
                           cwd=td, capture_output=True, text=True)
        ci = os.path.join(td, os.path.basename(src)[:-5] + '.ci')
        want = open(ref).read() if os.path.exists(ref) else None
        if not os.path.exists(ci):
            return os.path.basename(src), 'refused' if want is None or 'RuntimeError' in want else 'MISSING'
        got = open(ci).read()
    if want is None:
        return os.path.basename(src), 'NOREF'
    strip = lambda t: [ln for ln in t.splitlines() if not ln.startswith('#line')]
    return os.path.basename(src), 'ok' if strip(got) == strip(want) else 'DIFF'


def main(argv):
    pd = os.path.join(os.path.abspath(argv[1]), 'probe')
    jobs = int(argv[argv.index('-j') + 1]) if '-j' in argv else 4
    items = []
    for n in sorted(os.listdir(pd)):
        if n.endswith('.mojo'):
            items.append((os.path.join(pd, n), os.path.join(pd, n[:-5] + '.ref')))
    bad = 0
    with cf.ThreadPoolExecutor(jobs) as ex:
        for name, verdict in ex.map(one, items):
            if verdict not in ('ok', 'refused'):
                print(name, verdict)
                bad += 1
    print(f'{len(items)} programs, {bad} not identical')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))

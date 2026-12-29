#!/usr/bin/env python3
"""Look for randomness in a self-built compiler: dump one program many times.

    dump_repeat.py BINARY [--runs 300] [--source 'print(next(iter([3])), {n})']

Each run uses a different number for `{n}` (new content, so no cached result is
served), which is masked out of the generated C before the outputs are compared.
Exit status 0 means every run succeeded and produced the same C.
"""

import argparse
import collections
import hashlib
import os
import re
import subprocess
import sys
import tempfile

_FIRST = 100000  # six digits: a number that occurs nowhere else in the C


def main():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('binary')
    ap.add_argument('--tree', default=here, help='source tree the binary was built from')
    ap.add_argument('--runs', type=int, default=300)
    ap.add_argument('--source', default='print(next(iter([3])), {n})')
    args = ap.parse_args()
    tree, exe = os.path.abspath(args.tree), os.path.abspath(args.binary)
    env = dict(os.environ, MOJO_HOME=tree, PYTHONPATH=tree)
    seen, failed = collections.Counter(), 0
    with tempfile.TemporaryDirectory() as work:
        for n in range(_FIRST, _FIRST + args.runs):
            with open(os.path.join(work, 'p.py'), 'w') as f:
                f.write(args.source.replace('{n}', str(n)) + '\n')
            r = subprocess.run([sys.executable, os.path.join(tree, 'tools', 'memcap.py'),
                                '--limit-gb', '8', '--', exe, '--dump', 'p.py'],
                               cwd=work, env=env, capture_output=True)
            if r.returncode:
                failed += 1
                continue
            with open(os.path.join(work, 'p.ci'), encoding='utf8', errors='replace') as f:
                c = re.sub(r'(?<!\d)%d(?!\d)' % n, 'NNN', f.read())
            seen[hashlib.sha1(c.encode()).hexdigest()] += 1
    print('runs=%d distinct=%d counts=%s failed=%d'
          % (args.runs, len(seen), sorted(seen.values(), reverse=True)[:5], failed))
    return 0 if len(seen) == 1 and not failed else 1


if __name__ == '__main__':
    sys.exit(main())

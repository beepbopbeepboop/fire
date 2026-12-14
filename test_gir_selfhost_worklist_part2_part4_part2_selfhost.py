"""GIR self-host worklist part 2 part 4 part 2 part 2: the self-hosted
verdict for the three literal-`*` shapes (plus the tuple-literal sibling).

The three list-literal shapes are imported from
`test_gir_selfhost_worklist_part2_part4_part2.py` (`PROGRAMS`, one source of
truth for the three program texts); this file adds the tuple-literal sibling
`label(*("a", "-"), **{"tail": ""})`, the same success arm's other node kind
(`TupleExpr`):

    add3(*[], **kwargs)                  empty list literal `*` + dict variable
    label(*["a", "-"], **{"tail": ""})   list literal `*` + dict literal
    add3(0, *[0], **{"c": 0})            positional + list literal `*` + dict literal
    label(*("a", "-"), **{"tail": ""})   tuple literal `*` + dict literal

Each program is copied into a scratch directory and probed with
`tools/selfhost_probe.py probe` (which compares the binary's `--dump-full`
`.ci` against the reference's); every line must report rc=0 and verdict
`identical`, and the probe itself must exit 0. The binary is the one built
into `SELFHOST_OUT` by `python3 tools/selfhost_probe.py build <abs-out-dir>`
under `tools/memslot.py`.

This test FAILS, and does not skip, when `SELFHOST_OUT` is unset or
`<SELFHOST_OUT>/mojo_selfhost` is missing.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part2_selfhost.py
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
PY = sys.executable

from test_gir_selfhost_worklist_part2_part4_part2 import PROGRAMS

ALL_PROGRAMS = dict(PROGRAMS)
# `label(*("a", "-"), **{"tail": ""})`: tuple literal `*` plus a dict literal.
ALL_PROGRAMS['tuple_literal_star_plus_dict_literal'] = (
    'def label(name, sep="", tail=""):\n'
    '    return name + sep + tail\n'
    '\n'
    'print(label(*("a", "-"), **{"tail": ""}))\n'
)


def selfhost_half(out_dir: str, scratch: str) -> list:
    """Failure messages; empty when every shape probes `identical` with rc=0."""
    exe = os.path.join(out_dir, 'mojo_selfhost')
    if not os.path.isfile(exe):
        return ['no self-hosted binary at %s' % exe]
    paths = []
    for name, src in ALL_PROGRAMS.items():
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        paths.append(path)
    probe = subprocess.run(
        [PY, os.path.join(HERE, 'tools', 'selfhost_probe.py'),
         'probe', out_dir] + paths,
        cwd=HERE, capture_output=True, text=True, timeout=900)
    fails = []
    if probe.returncode != 0:
        fails.append('probe rc=%d' % probe.returncode)
    seen = 0
    for line in probe.stdout.splitlines():
        m = re.match(r'^(\S+)\s+rc=(-?\d+)\s+\S+\s+(identical|DIFFERENT|refused)', line)
        if not m:
            continue
        seen += 1
        name, rc, verdict = m.group(1), int(m.group(2)), m.group(3)
        if rc != 0 or verdict != 'identical':
            fails.append('%s: rc=%d verdict=%s' % (name, rc, verdict))
    if seen != len(ALL_PROGRAMS):
        fails.append('probe reported %d of %d programs:\n%s'
                     % (seen, len(ALL_PROGRAMS), probe.stdout + probe.stderr))
    return fails


def main() -> int:
    out_dir = os.environ.get('SELFHOST_OUT', '')
    if not out_dir:
        print('FAIL: SELFHOST_OUT is unset; point it at a directory holding a '
              'mojo_selfhost built by tools/selfhost_probe.py build')
        return 1
    out_dir = os.path.abspath(out_dir)
    exe = os.path.join(out_dir, 'mojo_selfhost')
    if not os.path.isfile(exe):
        print('FAIL: no self-hosted binary at %s' % exe)
        return 1
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as d:
        fails = selfhost_half(out_dir, d)
        if fails:
            print('FAIL (self-hosted):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: self-hosted, %d shapes identical, rc=0' % len(ALL_PROGRAMS))
    return 0


if __name__ == '__main__':
    sys.exit(main())

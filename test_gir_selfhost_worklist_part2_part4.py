"""GIR self-host worklist part 2 part 4: the `**dict` spread family.

Six call shapes that pass a `**` spread are bound by parameter NAME in
`_try_lower_call_with_dict_spreads` (mojo/backend_gimple/emit_calls.py), or fall
to `lower_call_args` and its `_kwp` read when that binder declines. Each program
below must print what CPython prints.

Two halves:

1. Reference (runs here, no binary needed): `python3 fire.py run` on each program
   must equal `python3` on the same file, stdout and exit code.
2. Self-hosted (needs the binary): `SELFHOST_OUT=<dir>` must hold `mojo_selfhost`,
   built by `python3 tools/selfhost_probe.py build <dir>`. Every program is probed
   with `tools/selfhost_probe.py probe`, and each must report rc=0 and `identical`
   against the reference's `--dump-full` output. The probe has no `OK` verdict; that
   is the word it prints for a clean program.

The self-hosted half FAILS when SELFHOST_OUT is unset or the binary is missing;
it does not skip.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4.py
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

PROGRAMS = {
    # `add3(**kwargs)`: a dict variable.
    'spread_dict_var': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        '\n'
        'kwargs = {"a": 1, "b": 2, "c": 3}\n'
        'print(add3(**kwargs))\n'
    ),
    # `add3(*[], **kwargs)`: empty literal `*` plus a dict variable.
    'empty_star_literal_plus_dict_var': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        '\n'
        'kwargs = {"a": 1, "b": 2, "c": 3}\n'
        'print(add3(*[], **kwargs))\n'
    ),
    # `label(**{"name": "x"})`: dict literal only.
    'dict_literal_only': (
        'def label(name, sep="", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label(**{"name": "x"}))\n'
    ),
    # `label("n", **{"tail": "t"})`: positional plus a dict literal.
    'positional_plus_dict_literal': (
        'def label(name, sep="", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label("n", **{"tail": "t"}))\n'
    ),
    # `label(*["a", "-"], **{"tail": ""})`: literal `*` plus a dict literal.
    'literal_star_plus_dict_literal': (
        'def label(name, sep="", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label(*["a", "-"], **{"tail": ""}))\n'
    ),
    # `add3(0, *[0], **{"c": 0})`: positional plus literal `*` plus a dict literal.
    'positional_literal_star_dict_literal': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        '\n'
        'print(add3(0, *[0], **{"c": 0}))\n'
    ),
}


def reference_half(scratch: str) -> list:
    """Return a list of failure messages; empty when every shape matches CPython."""
    fails = []
    fire = os.path.join(HERE, 'fire.py')
    for name, src in PROGRAMS.items():
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        ref = subprocess.run([sys.executable, fire, 'run', path],
                             cwd=scratch, capture_output=True, text=True)
        py = subprocess.run([sys.executable, path],
                            cwd=scratch, capture_output=True, text=True)
        if (ref.stdout, ref.returncode) != (py.stdout, py.returncode):
            fails.append('%s: fire.py run gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                         % (name, ref.stdout, ref.returncode, py.stdout, py.returncode))
    return fails


def selfhost_half(out_dir: str, scratch: str) -> list:
    """Return a list of failure messages; empty when every shape probes clean."""
    exe = os.path.join(out_dir, 'mojo_selfhost')
    if not os.path.isfile(exe):
        return ['no self-hosted binary at %s' % exe]
    paths = []
    for name, src in PROGRAMS.items():
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        paths.append(path)
    probe = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'selfhost_probe.py'),
         'probe', out_dir] + paths,
        capture_output=True, text=True)
    fails = []
    seen = 0
    for line in probe.stdout.splitlines():
        m = re.match(r'^(\S+)\s+rc=(-?\d+)\s+\S+\s+(identical|DIFFERENT)', line)
        if not m:
            continue
        seen += 1
        name, rc, verdict = m.group(1), int(m.group(2)), m.group(3)
        if rc != 0 or verdict != 'identical':
            fails.append('%s: rc=%d verdict=%s' % (name, rc, verdict))
    if seen != len(PROGRAMS):
        fails.append('probe reported %d of %d programs:\n%s'
                     % (seen, len(PROGRAMS), probe.stdout + probe.stderr))
    return fails


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as d:
        fails = reference_half(d)
        if fails:
            print('FAIL (reference, fire.py run vs CPython):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: reference, %d shapes match CPython' % len(PROGRAMS))

        out_dir = os.environ.get('SELFHOST_OUT', '')
        if not out_dir:
            print('FAIL: SELFHOST_OUT is unset; point it at a directory holding a '
                  'mojo_selfhost built by tools/selfhost_probe.py build')
            return 1
        fails = selfhost_half(os.path.abspath(out_dir), d)
        if fails:
            print('FAIL (self-hosted):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: self-hosted, %d shapes identical, rc=0' % len(PROGRAMS))
    return 0


if __name__ == '__main__':
    sys.exit(main())

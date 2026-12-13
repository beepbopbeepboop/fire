#!/usr/bin/env python3
"""GIR self-host worklist part 2 part 4 part 1: binder core by-name binding
for `**dict` spreads -- the four `funcs/28` shapes without a `*` spread (or
with the `*` already expanded by part 2's literal-`*` expansion).

`_try_lower_call_with_dict_spreads` (mojo/backend_gimple/emit_calls.py) binds
a call with a `**` spread by parameter NAME: positional args and explicit
kwargs first, then each unbound fixed parameter popped from a COPY of the
spread dict by name (`mojo_dict_contains` + `mojo_dict_pop_int` /
`mojo_dict_pop_str`, the default as fallback, CPython's binding TypeError for
a required parameter the dict does not carry). The four programs below are
the bug doc's Goal shapes, with `funcs/28`'s exact callee definitions:

1. `add3(**kwargs)` -- a dict variable, no `*`.
2. `label(**{"name": "x"})` -- a dict literal only.
3. `label("n", **{"tail": "t"})` -- positional plus a dict literal.
4. `add3(0, *[0], **{"c": 0})` -- positional plus a literal `*` plus a dict
   literal (the `*` expands at compile time; the expanded elements bind as
   positionals before the by-name fill).

Three halves:

1. Reference (runs here, no binary needed): `python3 fire.py run` on each
   program must equal `python3` on the same file, stdout and exit code.
2. Compiler (runs here, no binary needed): `python3 fire.py build` + running
   the executable must equal `python3` on the same file, stdout and exit
   code. The reference compiler's GIMPLE backend is the same binder the
   self-hosted binary is built from, so this half pins the compiled path
   without the ~15-minute self-host build. A shape reaching this half with
   the dict passed as a positional (the binder declining) prints a heap
   word or refuses to build, so a pass here also records, for the reference
   compiler, that each shape was bound by name.
3. Self-hosted (needs the binary): `SELFHOST_OUT=<dir>` must hold
   `mojo_selfhost`, built by `python3 tools/selfhost_probe.py build <dir>`.
   Every program is probed with `tools/selfhost_probe.py probe`, and each
   must report rc=0 and `identical` against the reference's `--dump-full`
   output. The probe compares `.ci` dumps, so CPython stdout is covered by
   the other two halves.

The self-hosted half FAILS when SELFHOST_OUT is unset or the binary is
missing; it does not skip (the bug doc's Done-when requires it).

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part1.py
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

PROGRAMS = {
    # Shape 1: `add3(**kwargs)` -- a dict variable, no `*`.
    'dict_var': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'kwargs = {"a": 1, "b": 2, "c": 3}\n'
        'print(add3(**kwargs))\n'
    ),
    # Shape 3: `label(**{"name": "x"})` -- a dict literal only.
    'dict_literal_only': (
        'def label(name, sep=":", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label(**{"name": "x"}))\n'
    ),
    # Shape 4: `label("n", **{"tail": "t"})` -- positional plus a dict literal.
    'positional_plus_dict_literal': (
        'def label(name, sep=":", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label("n", **{"tail": "t"}))\n'
    ),
    # Shape 6: `add3(0, *[0], **{"c": 0})` -- positional plus a literal `*`
    # plus a dict literal (the `*` is part 2's expansion; this part binds the
    # expanded positionals and the dict by name).
    'positional_literal_star_dict_literal': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'print(add3(0, *[0], **{"c": 0}))\n'
    ),
}


def _write_programs(scratch: str) -> list:
    paths = []
    for name, src in PROGRAMS.items():
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        paths.append(path)
    return paths


def reference_half(scratch: str) -> list:
    """Return a list of failure messages; empty when every shape matches
    CPython under `fire.py run`."""
    fails = []
    fire = os.path.join(HERE, 'fire.py')
    for path in _write_programs(scratch):
        name = os.path.splitext(os.path.basename(path))[0]
        ref = subprocess.run([sys.executable, fire, 'run', path],
                             cwd=scratch, capture_output=True, text=True,
                             timeout=600)
        py = subprocess.run([sys.executable, path],
                            cwd=scratch, capture_output=True, text=True,
                            timeout=120)
        if (ref.stdout, ref.returncode) != (py.stdout, py.returncode):
            fails.append('%s: fire.py run gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                         % (name, ref.stdout, ref.returncode,
                            py.stdout, py.returncode))
    return fails


def compiler_half(scratch: str) -> list:
    """Return a list of failure messages; empty when the REFERENCE COMPILER's
    executable matches CPython on every shape. The reference compiler runs the
    same `_try_lower_call_with_dict_spreads` the self-hosted binary is built
    from, so this half pins the binder's compiled path without the binary."""
    fails = []
    fire = os.path.join(HERE, 'fire.py')
    for path in _write_programs(scratch):
        name = os.path.splitext(os.path.basename(path))[0]
        py = subprocess.run([sys.executable, path],
                            cwd=scratch, capture_output=True, text=True,
                            timeout=120)
        exe = os.path.join(scratch, name + '.exe')
        bld = subprocess.run([sys.executable, fire, 'build', '-o', exe, path],
                             cwd=scratch, capture_output=True, text=True,
                             timeout=1200)
        if bld.returncode != 0:
            tail = (bld.stderr or bld.stdout).strip().splitlines()
            fails.append('%s: fire.py build failed rc=%d: %s'
                         % (name, bld.returncode, tail[-1] if tail else ''))
            continue
        run = subprocess.run([exe], cwd=scratch, capture_output=True,
                             text=True, timeout=120)
        if (run.stdout, run.returncode) != (py.stdout, py.returncode):
            fails.append('%s: compiled gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                         % (name, run.stdout, run.returncode,
                            py.stdout, py.returncode))
    return fails


def selfhost_half(out_dir: str, scratch: str) -> list:
    """Return a list of failure messages; empty when every shape probes clean
    under the self-hosted binary."""
    exe = os.path.join(out_dir, 'mojo_selfhost')
    if not os.path.isfile(exe):
        return ['no self-hosted binary at %s' % exe]
    paths = _write_programs(scratch)
    probe = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'selfhost_probe.py'),
         'probe', out_dir] + paths,
        capture_output=True, text=True, timeout=1200)
    fails = []
    seen = 0
    for line in probe.stdout.splitlines():
        m = re.match(r'^(\S+)\s+rc=(-?\d+)\s+\S+\s+(identical|DIFFERENT|refused)',
                     line)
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

        fails = compiler_half(d)
        if fails:
            print('FAIL (compiler, fire.py build + run vs CPython):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: compiler, %d shapes match CPython' % len(PROGRAMS))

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

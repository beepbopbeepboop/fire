"""GIR self-host worklist part 2 part 4 part 2: binder literal-`*` expansion
for `**dict` spreads.

Three call shapes with a literal `*` spread beside a `**` spread, bound by
`_try_lower_call_with_dict_spreads` (mojo/backend_gimple/emit_calls.py):

    add3(*[], **kwargs)                  empty list literal `*` + dict variable
    label(*["a", "-"], **{"tail": ""})   list literal `*` + dict literal
    add3(0, *[0], **{"c": 0})            positional + list literal `*` + dict literal

The binder expands the literal `*` spread into positional argument NODES at
compile time, then binds by name. This part owns that expansion only: a
non-literal `*` spread still declines to the fallback (part 2 part 1/part 3).

Three halves:

1. Reference (no binary needed): `python3 fire.py run <prog>` must equal
   `python3 <prog>` on the same file, stdout and exit code.
2. Compiler (no binary needed): `python3 fire.py build` + running the
   executable must equal `python3 <prog>`. This is the user-visible behaviour
   of the expansion on the reference compiler; the parent test
   (test_gir_selfhost_worklist_part2_part4.py) pins the wider `**` family.
3. Self-hosted (needs the binary): `SELFHOST_OUT=<dir>` must hold
   `mojo_selfhost`, built by `python3 tools/selfhost_probe.py build <dir>`.
   Each program is probed with `tools/selfhost_probe.py probe` (which compares
   the binary's `--dump-full` `.ci` against the reference's) and must report
   rc=0 and verdict `identical`.

The self-hosted half FAILS, and does not skip, when SELFHOST_OUT is unset or
the binary is missing.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part2.py

Run under `python3 tools/memslot.py --gb 8 --label a20ar-gir-selfhost-worklist- --`.
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

PROGRAMS = {
    # `add3(*[], **kwargs)`: empty list literal `*` plus a dict variable.
    'empty_star_literal_plus_dict_var': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        '\n'
        'kwargs = {"a": 1, "b": 2, "c": 3}\n'
        'print(add3(*[], **kwargs))\n'
    ),
    # `label(*["a", "-"], **{"tail": ""})`: list literal `*` plus a dict literal.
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
    """Failure messages; empty when `fire.py run` matches CPython on every shape."""
    fails = []
    fire = os.path.join(HERE, 'fire.py')
    for name, src in PROGRAMS.items():
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        ref = subprocess.run([PY, fire, 'run', path],
                             cwd=scratch, capture_output=True, text=True)
        py = subprocess.run([PY, path],
                            cwd=scratch, capture_output=True, text=True)
        if (ref.stdout, ref.returncode) != (py.stdout, py.returncode):
            fails.append('%s: fire.py run gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                         % (name, ref.stdout, ref.returncode, py.stdout, py.returncode))
    return fails


def compiler_half(scratch: str) -> list:
    """Failure messages; empty when the built executable matches CPython."""
    fails = []
    fire = os.path.join(HERE, 'fire.py')
    for name, src in PROGRAMS.items():
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        py = subprocess.run([PY, path],
                            cwd=scratch, capture_output=True, text=True)
        exe = os.path.join(scratch, name + '.exe')
        bld = subprocess.run([PY, fire, 'build', '-o', exe, path],
                             cwd=scratch, capture_output=True, text=True)
        if bld.returncode != 0:
            tail = (bld.stderr or bld.stdout).strip().splitlines()
            fails.append('%s: fire.py build failed rc=%d: %s'
                         % (name, bld.returncode, tail[-1] if tail else ''))
            continue
        run = subprocess.run([exe], cwd=scratch, capture_output=True, text=True)
        if (run.stdout, run.returncode) != (py.stdout, py.returncode):
            fails.append('%s: compiled gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                         % (name, run.stdout, run.returncode, py.stdout, py.returncode))
    return fails


def selfhost_half(out_dir: str, scratch: str) -> list:
    """Failure messages; empty when every shape probes `identical` with rc=0."""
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
        [PY, os.path.join(HERE, 'tools', 'selfhost_probe.py'),
         'probe', out_dir] + paths,
        cwd=HERE, capture_output=True, text=True, timeout=900)
    fails = []
    seen = 0
    for line in probe.stdout.splitlines():
        m = re.match(r'^(\S+)\s+rc=(-?\d+)\s+\S+\s+(identical|DIFFERENT|refused)', line)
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

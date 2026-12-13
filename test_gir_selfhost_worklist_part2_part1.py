"""GIR self-host worklist part 2 part 1: the unknown-arity `*args` pair.

`add3(*args)` with `args` a list VARIABLE of unknown arity: `lower_call_arg_pairs`
(`mojo/backend_gimple/emit_calls.py`) keeps the operand as one pass-through
`'star'` pair, and `_expand_sole_spread_into_fixed_slots` packs every argument
into one list (`mojo_args_extend_word`) and expands it across the callee's
fixed slots. Each program below must print what CPython prints.

Three halves:

1. Reference (runs here, no binary needed): `python3 fire.py run` on each
   program must equal `python3` on the same file, stdout and exit code.
2. Compiler (runs here, no binary needed): `python3 fire.py build` + running
   the executable must equal `python3`. The doc's shapes are pinned here,
   plus the wider family the 2026-12-13 fix repaired in the consumer:
   tagged-word (None/bool) elements of a spread arriving at a tagged-word
   parameter as their box instead of the bare int word, elements supplied
   by a `**` dict to a tagged parameter, and the runtime arity judgments
   CPython makes for a spread whose length is only known when it runs
   (too few / too many positional arguments raise `TypeError` instead of
   binding a typed zero or dropping the surplus).
3. Self-hosted (needs the binary): `SELFHOST_OUT=<dir>` must hold
   `mojo_selfhost`, built by `python3 tools/selfhost_probe.py build <dir>`.
   Every program in PROGRAMS is probed with
   `tools/selfhost_probe.py probe`, and each must report rc=0 and
   `identical` against the reference's `--dump-full` output.

The self-hosted half FAILS when SELFHOST_OUT is unset or the binary is
missing; it does not skip.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part1.py
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

ADD3 = 'def add3(a, b, c):\n    return a + 10 * b + 100 * c\n\n'
SHOW3 = ('def show3(a, b, c):\n'
         '    return str(a) + "|" + str(b) + "|" + str(c)\n\n')

PROGRAMS = {
    # The doc's arm program, in `main()`: `args` a list variable.
    'list_var_in_main': (
        ADD3
        + 'def main():\n'
        + '    args = [1, 2, 3]\n'
        + '    print(add3(*args))\n'
        + '\nmain()\n'
    ),
    # The same program at module scope.
    'list_var_module_scope': (
        ADD3
        + 'args = [1, 2, 3]\n'
        + 'print(add3(*args))\n'
    ),
    # Elements taken from variables.
    'list_var_from_variables': (
        ADD3
        + 'def main():\n'
        + '    n = 4\n'
        + '    args = [n, n + 1, n + 2]\n'
        + '    print(add3(*args))\n'
        + '\nmain()\n'
    ),
}

# The wider family of the unknown-arity consumer (`_expand_sole_spread_into_
# fixed_slots` and the `*args`-callee binder it delegates to), each shape one
# defect class fixed 2026-12-13 (measured BEFORE the fix on the reference
# compiler: a None/bool spread element arrived at a tagged parameter as the
# bare word 0/1, and a short or long spread bound a typed zero / dropped the
# surplus where CPython raises TypeError).
FAMILY_PROGRAMS = {
    # A tagged-word parameter (tagged by the direct literal call in the
    # same program — the compiler's whole-module tagged evidence) receives
    # a spread's None/bool elements as their boxes, exactly as the
    # written-out call hands them over.
    'tagged_spread_none_bool': (
        SHOW3
        + 'def main():\n'
        + '    print(show3(None, False, True))\n'
        + '    args = [None, False, True]\n'
        + '    print(show3(*args))\n'
        + '\nmain()\n'
    ),
    # The same tagged parameter fed by the `**` dict beside a spread.
    'tagged_spread_plus_dict': (
        SHOW3
        + 'def main():\n'
        + '    print(show3(None, False, True))\n'
        + '    args = [1]\n'
        + '    print(show3(*args, **{"b": None, "c": False}))\n'
        + '\nmain()\n'
    ),
    # Too few elements for required parameters: CPython's TypeError.
    'too_few_raises': (
        ADD3
        + 'def main():\n'
        + '    args = [1, 2]\n'
        + '    try:\n'
        + '        print(add3(*args))\n'
        + '    except TypeError:\n'
        + '        print("TypeError")\n'
        + '\nmain()\n'
    ),
    # Too many elements for a fixed callee: CPython's TypeError.
    'too_many_raises': (
        ADD3
        + 'def main():\n'
        + '    args = [1, 2, 3, 4]\n'
        + '    try:\n'
        + '        print(add3(*args))\n'
        + '    except TypeError:\n'
        + '        print("TypeError")\n'
        + '\nmain()\n'
    ),
    # The first parameter required, the rest defaulted, nothing supplied.
    'too_few_first_required_raises': (
        'def f(a, b=2, c=3):\n'
        '    return a + 10 * b + 100 * c\n\n'
        + 'def main():\n'
        + '    args = []\n'
        + '    try:\n'
        + '        print(f(*args))\n'
        + '    except TypeError:\n'
        + '        print("TypeError")\n'
        + '\nmain()\n'
    ),
    # Surplus elements against a callee whose parameters all default.
    'surplus_with_defaults_raises': (
        'def f(a=1, b=2):\n'
        '    return a + b\n\n'
        + 'def main():\n'
        + '    args = [1, 2, 3]\n'
        + '    try:\n'
        + '        print(f(*args))\n'
        + '    except TypeError:\n'
        + '        print("TypeError")\n'
        + '\nmain()\n'
    ),
    # A bool-default parameter the spread does not reach takes its boxed
    # default; reached with False it takes the element.
    'bool_default_missing_and_element': (
        'def f(a, flag=True):\n'
        '    return str(a) + "|" + str(flag)\n\n'
        + 'def main():\n'
        + '    args = [1]\n'
        + '    print(f(*args))\n'
        + '    args2 = [1, False]\n'
        + '    print(f(*args2))\n'
        + '\nmain()\n'
    ),
    # A None-default parameter likewise.
    'none_default_missing_and_element': (
        'def f(a, x=None):\n'
        '    return str(a) + "|" + str(x)\n\n'
        + 'def main():\n'
        + '    args = [1]\n'
        + '    print(f(*args))\n'
        + '    args2 = [1, None]\n'
        + '    print(f(*args2))\n'
        + '\nmain()\n'
    ),
    # A `*args` callee whose first parameter is tagged (by the direct
    # `g(None)` call): the spread's False element arrives tagged.
    'vararg_callee_tagged_first': (
        'def g(a, *xs):\n'
        '    return str(a) + "|" + str(len(xs))\n\n'
        + 'def main():\n'
        + '    print(g(None))\n'
        + '    args = [False, 1, 2]\n'
        + '    print(g(*args))\n'
        + '\nmain()\n'
    ),
    # A `*args` callee whose required first parameter the spread misses.
    'vararg_callee_missing_raises': (
        'def g(a, *xs):\n'
        '    return str(a) + "|" + str(len(xs))\n\n'
        + 'def main():\n'
        + '    args = []\n'
        + '    try:\n'
        + '        print(g(*args))\n'
        + '    except TypeError:\n'
        + '        print("TypeError")\n'
        + '\nmain()\n'
    ),
    # A `**` dict beside the spread that still leaves a required
    # parameter unsupplied.
    'spread_plus_dict_missing_raises': (
        SHOW3
        + 'def main():\n'
        + '    args = [1]\n'
        + '    try:\n'
        + '        print(show3(*args, **{"b": 2}))\n'
        + '    except TypeError:\n'
        + '        print("TypeError")\n'
        + '\nmain()\n'
    ),
    # Controls that already worked and must not regress: an arithmetic
    # callee over a 0 element (a tagged read must not hand it a box
    # pointer to add), and over a bool element.
    'arith_zero_element': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n\n'
        + 'def main():\n'
        + '    args = [0, 2, 3]\n'
        + '    print(add3(*args))\n'
        + '\nmain()\n'
    ),
    'arith_bool_element': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n\n'
        + 'def main():\n'
        + '    args = [True, 2, 3]\n'
        + '    print(add3(*args))\n'
        + '\nmain()\n'
    ),
    # Positionals around a spread, two spreads, a spread of a parameter
    # and of a call's result — the packing order shapes.
    'positional_before_and_after': (
        ADD3
        + 'def main():\n'
        + '    args = [2]\n'
        + '    print(add3(1, *args, 3))\n'
        + '    a = [1]\n'
        + '    b = [2, 3]\n'
        + '    print(add3(*a, *b))\n'
        + '\nmain()\n'
    ),
    'param_and_return_spreads': (
        ADD3
        + 'def apply(xs):\n'
        + '    return add3(*xs)\n\n'
        + 'def getargs():\n'
        + '    return [1, 2, 3]\n\n'
        + 'def main():\n'
        + '    print(apply([1, 2, 3]))\n'
        + '    print(add3(*getargs()))\n'
        + '\nmain()\n'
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


def compiler_half(scratch: str) -> list:
    """Return a list of failure messages; empty when the REFERENCE COMPILER's
    executable matches CPython on every pinned shape (the doc's program plus
    the family the 2026-12-13 consumer fix repaired)."""
    fails = []
    fire = os.path.join(HERE, 'fire.py')
    for name, src in list(PROGRAMS.items()) + list(FAMILY_PROGRAMS.items()):
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        py = subprocess.run([sys.executable, path],
                            cwd=scratch, capture_output=True, text=True)
        exe = os.path.join(scratch, name + '.exe')
        bld = subprocess.run([sys.executable, fire, 'build', '-o', exe, path],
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

        fails = compiler_half(d)
        if fails:
            print('FAIL (compiler, fire.py build + run vs CPython):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: compiler, %d shapes match CPython'
              % (len(PROGRAMS) + len(FAMILY_PROGRAMS)))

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

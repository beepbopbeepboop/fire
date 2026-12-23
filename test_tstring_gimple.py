#!/usr/bin/env python3
"""Regression test: PEP 750 t-strings on the compiled (gimple) path.

The bug this pins (its doc was retired with the fix): `fire.py build` lowered
a `t"..."` literal to a plain `char *`/placeholder text, so `print(t)` printed
a pointer as text, `.strings` / `.interpolations` / `.values` had no lowering
at all, and an interpolation whose expression the constant table happened to
know was folded to its value AT COMPILE TIME (`x = 0; while x < 3: x += 1;
t"{x}"` compiled to "0", and `{x!r}` / `{x:>3}` folded without applying the
conversion/spec).

This test compiles ONE program that exercises the whole surface — member
access, conversions, format specs, self-documenting interpolations, leading
and trailing interpolations, a plain no-interpolation template, and a value
that only exists at runtime — and compares the compiled binary's stdout:

  * byte-for-byte with `fire.py run` on the SAME source (the interpreter is
    this project's other engine), and
  * byte-for-byte with the hardcoded text below, which is what CPython prints:
    it is compared with the host's own answer when that has t-strings.

Run under the memory slot like every other quick test:

    python3 tools/memslot.py --gb 8 --label tstring-gimple -- \\
        python3 test_tstring_gimple.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402
RUN_INTERP_CPU_S = 20  # `fire.py run` interpreter child: ~100x its measured ~0.2 s CPU (exec_budget precedent)
FIRE_PY = os.path.join(HERE, 'fire.py')

SOURCE = '''\
def main():
    x = 42
    t = t"hello {x} world"
    print(t.strings)
    print(t.values)
    print(t.interpolations)
    print(t)
    i0 = t.interpolations[0]
    print(i0.value)
    print(i0.expression)
    print(i0.conversion)
    print(i0.format_spec)
    y = 1.5
    s = "hi"
    u = t"{y!r} {s} {s!r} {x:>5} {x=}"
    print(u.strings)
    print(u.values)
    print(u)
    v = t"plain"
    print(v.strings)
    print(v.values)
    print(v)
    w = t"{x}"
    print(w.strings)
    print(w)
    z = 0
    while z < 3:
        z += 1
    runtime = t"loop {z} {z!r} {z:>4}"
    print(runtime.values)
    print(runtime)
    # An f-string field of a Template is the Template's repr (CPython's
    # Template defines no __str__ beyond __repr__), exactly like str(t);
    # !r is repr() of the Template, not of its rendered text.
    print(f"{t}")
    print(f"{t!r}")
    print(str(t))
    # Two of them are equal only when they are one object, as in CPython.
    same = t"hello {x} world"
    print(t == t, t == same, t != same, i0 == i0, i0 == same.interpolations[0])
    # The text of a field keeps its spaces, a spec's own fields are filled in,
    # and escapes are read in the text but not in a raw literal's.
    print(t"{ x }{x = }{x + 1!s}")
    width = 5
    print(t"{x:>{width}}")
    print(t"a\\n{x}{{}}", rt"a\\n{x}")
    print(t"a" + t"b{x}c" + t"d")
    print(list(t))
    for part in t"{x}, {s}.":
        print(part)

main()
'''

# CPython's `Template(...)`. The two lines of `runtime` are the COMPILE-TIME-FOLD regression: `z`
# is 3 when the t-string executes, and a folded interpolation used to embed
# its value at the point the compiler saw it (0, and with `!r`/`:>4` ignored).
EXPECTED = "\n".join([
    "('hello ', ' world')",
    "(42,)",
    "(Interpolation(42, 'x', None, ''),)",
    "Template(strings=('hello ', ' world'), interpolations=(Interpolation(42, 'x', None, ''),))",
    "42",
    "x",
    "None",
    "",
    "('', ' ', ' ', ' ', ' x=', '')",
    "(1.5, 'hi', 'hi', 42, 42)",
    "Template(strings=('', ' ', ' ', ' ', ' x=', ''), interpolations=(Interpolation(1.5, 'y', 'r', ''), Interpolation('hi', 's', None, ''), Interpolation('hi', 's', 'r', ''), Interpolation(42, 'x', None, '>5'), Interpolation(42, 'x', 'r', '')))",
    "('plain',)",
    "()",
    "Template(strings=('plain',), interpolations=())",
    "('', '')",
    "Template(strings=('', ''), interpolations=(Interpolation(42, 'x', None, ''),))",
    "(3, 3, 3)",
    "Template(strings=('loop ', ' ', ' ', ''), interpolations=(Interpolation(3, 'z', None, ''), Interpolation(3, 'z', 'r', ''), Interpolation(3, 'z', None, '>4')))",
    "Template(strings=('hello ', ' world'), interpolations=(Interpolation(42, 'x', None, ''),))",
    "Template(strings=('hello ', ' world'), interpolations=(Interpolation(42, 'x', None, ''),))",
    "Template(strings=('hello ', ' world'), interpolations=(Interpolation(42, 'x', None, ''),))",
    "True False True True False",
    "Template(strings=('', 'x = ', '', ''), interpolations=(Interpolation(42, ' x ', None, ''), Interpolation(42, 'x ', 'r', ''), Interpolation(43, 'x + 1', 's', '')))",
    "Template(strings=('', ''), interpolations=(Interpolation(42, 'x', None, '>5'),))",
    "Template(strings=('a\\n', '{}'), interpolations=(Interpolation(42, 'x', None, ''),)) Template(strings=('a\\\\n', ''), interpolations=(Interpolation(42, 'x', None, ''),))",
    "Template(strings=('ab', 'cd'), interpolations=(Interpolation(42, 'x', None, ''),))",
    "['hello ', Interpolation(42, 'x', None, ''), ' world']",
    "Interpolation(42, 'x', None, '')",
    ", ",
    "Interpolation('hi', 's', None, '')",
    ".",
]) + "\n"


def _run(argv, **kw):
    return subprocess.run(argv, capture_output=True, text=True, cwd=HERE,
                          timeout=COMPILE_TIMEOUT_S, **kw)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix='tstring_gimple_') as td:
        src = os.path.join(td, 'prog.py')
        exe = os.path.join(td, 'prog')
        with open(src, 'w') as f:
            f.write(SOURCE)

        build = _run([sys.executable, FIRE_PY, 'build', '-o', exe, src])
        if build.returncode != 0:
            print("FAIL: fire.py build failed")
            print(build.stdout[-3000:])
            print(build.stderr[-3000:])
            return 1

        if sys.version_info >= (3, 14):
            host = run_captured([sys.executable, src], text=True)
            if host.stdout != EXPECTED:
                print("FAIL: CPython prints something else than the expected "
                      "text")
                print(host.stdout, host.stderr[-3000:])
                return 1

        run = run_captured([exe],  text=True)
        if run.returncode != 0:
            print(f"FAIL: compiled program exited {run.returncode}")
            print(run.stdout[-3000:])
            print(run.stderr[-3000:])
            return 1
        got = run.stdout

        # The interpreter is the other engine, on the same text. A run, so
        # CPU-bounded rather than through the build helper's compile wall.
        interp = run_captured([sys.executable, FIRE_PY, 'run', src],
                              cwd=HERE, text=True, cpu_s=RUN_INTERP_CPU_S)
        if interp.returncode != 0:
            print(f"FAIL: fire.py run exited {interp.returncode}")
            print(interp.stdout[-3000:])
            print(interp.stderr[-3000:])
            return 1

        want = EXPECTED
        if interp.stdout != want:
            print("FAIL: the INTERPRETER's t-string output differs from the "
                  "expected Template text (both engines wrong in the same "
                  "way, or the interpreter regressed)")
            print("--- expected ---")
            print(want, end='')
            print("--- interpreter ---")
            print(interp.stdout, end='')
            return 1

        if got != want:
            print("FAIL: compiled t-string output differs from the expected "
                  "Template text")
            print("--- expected ---")
            print(want, end='')
            print("--- got ---")
            print(got, end='')
            print("--- expected (repr) ---")
            print(repr(want))
            print("--- got (repr) ---")
            print(repr(got))
            return 1

    print("PASS: compiled t-string program output matches the interpreter and "
          "the expected Template text")
    return 0


if __name__ == '__main__':
    sys.exit(main())

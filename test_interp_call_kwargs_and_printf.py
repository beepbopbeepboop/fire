#!/usr/bin/env python3
"""Regression test: two interpreter faults found by running modular's own integration tests.

1. `f(named=6, **rest)`: the call's explicit keywords REPLACED what the `**rest` spread
   had collected instead of joining it, so the callee lost every key of `rest`
   (modular `variadic_kwargs.mojo`: `kitchen_sink(1, 2, 3, *args, named=6, **kwargs^)`
   raised `KeyError: 'k'`). Pinned against CPython on the same text.

2. `std.io.io._printf[fmt](*args)` is a C `printf` with a comptime format and no newline
   (modular `error_handling.mojo`: `_printf["third: "]()` then `print(0)` is `third: 0`).
   It was an auto-stubbed no-op, so the text vanished. The compiled path lowers the
   same subset (`%%`, `%d`, `%i`, `%u`, `%s`, `%c` with flags/width) directly to
   libc `printf`; every other shape declines to the previous indirect-call stub
   (`emit_calls._lower_printf_call`, pinned below for an unsupported conversion).

The interpreter cases run through `fire.py run`; the compiled cases build with
`fire.py build` and run the binary.

Run budgets: `fire.py run` (the interpreter) is CPU-bounded by
`RUN_INTERP_CPU_S`, measured at HEAD on 2026-12-11 at 0.16 s of CPU warm
(1.1 s on a cold .pyc), so 20 s is about 100x that. Compiled binaries and
CPython runs keep the default `RUN_CPU_BUDGET_S` (measured 0.004-0.02 s).
Compile budgets stay wall-clock.
"""

import os
import subprocess
import sys
import tempfile
import unittest

from exec_budget import run_captured

RUN_INTERP_CPU_S = 20

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')


def _run(src, suffix):
    d = tempfile.mkdtemp(prefix='interp_kw_')
    p = os.path.join(d, 't' + suffix)
    with open(p, 'w') as f:
        f.write(src)
    r = run_captured([sys.executable, FIRE, 'run', p], cwd=d, cpu_s=RUN_INTERP_CPU_S)
    return r.returncode, r.stdout


def _cpython(src):
    d = tempfile.mkdtemp(prefix='interp_kw_ref_')
    p = os.path.join(d, 'ref.py')
    with open(p, 'w') as f:
        f.write(src)
    r = run_captured([sys.executable, '-I', p])
    return r.returncode, r.stdout


_KWARGS_PY = '''
def callee(a, *args, named, **kwargs):
    print("callee", a, args[0], named, kwargs["k"], kwargs["z"])

def forward(*args, **kwargs):
    callee(1, *args, named=6, **kwargs)

def forward_only_spread(*args, **kwargs):
    callee(1, *args, **kwargs, named=6)

def explicit_wins_order(**kwargs):
    print(sorted(dict(kwargs, extra=1).items()))

forward(40, k=70, z=80)
forward_only_spread(41, k=71, z=81)
explicit_wins_order(a=1)
'''


class InterpreterCallAndPrintf(unittest.TestCase):

    def test_explicit_keywords_join_a_kwargs_spread(self):
        want_rc, want = _cpython(_KWARGS_PY)
        self.assertEqual(want_rc, 0)
        rc, out = _run(_KWARGS_PY, '.py')
        self.assertEqual(rc, 0, out)
        self.assertEqual(out, want)

    def test_explicit_keywords_join_a_kwargs_spread_in_mojo(self):
        src = (
            'def callee(a: Int, *args: Int, named: Int, var **kwargs: Int) raises:\n'
            '    print("callee", a, args[0], named, kwargs["k"])\n'
            '\n'
            'def forward(*args: Int, var **kwargs: Int) raises:\n'
            '    callee(1, *args, named=6, **kwargs^)\n'
            '\n'
            'def main() raises:\n'
            '    forward(40, k=70)\n')
        rc, out = _run(src, '.mojo')
        self.assertEqual(rc, 0, out)
        self.assertEqual(out, 'callee 1 40 6 70\n')

    def test_printf_writes_its_format_with_no_newline(self):
        src = (
            'from std.io.io import _printf\n'
            '\n'
            'def main():\n'
            '    _printf["third: "]()\n'
            '    print(0)\n'
            '    _printf["n=%d s=%s\\n"](7, "ok")\n'
            '    print("done")\n')
        rc, out = _run(src, '.mojo')
        self.assertEqual(rc, 0, out)
        self.assertEqual(out, 'third: 0\nn=7 s=ok\ndone\n')

    def _build_and_run(self, src):
        d = tempfile.mkdtemp(prefix='printf_compiled_')
        p = os.path.join(d, 't.mojo')
        with open(p, 'w') as f:
            f.write(src)
        out = os.path.join(d, 'out')
        b = subprocess.run([sys.executable, FIRE, 'build', '-o', out, p],
                           capture_output=True, text=True, timeout=1800)
        self.assertEqual(b.returncode, 0, b.stdout + b.stderr)
        r = subprocess.run([out], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_printf_compiled_writes_its_format_with_no_newline(self):
        # The compiled twin of the interpreter case above: `_printf[...]`
        # used to lower to `(int64_t)0 /* indirect call via SubscriptExpr */`
        # -- the call and its arguments vanished. Measured 2026-12-12.
        src = (
            'from std.io.io import _printf\n'
            '\n'
            'def main():\n'
            '    _printf["third: "]()\n'
            '    print(0)\n'
            '    _printf["n=%d s=%s\\n"](7, "ok")\n'
            '    _printf["pct=%% w=%05d c=%c u=%u\\n"](42, 65, 3)\n'
            '    print("done")\n')
        self.assertEqual(self._build_and_run(src),
                         'third: 0\nn=7 s=ok\npct=% w=00042 c=A u=3\ndone\n')

    def test_printf_compiled_unsupported_conversion_declines(self):
        # `%f` is outside the supported subset: the call declines to the
        # previous stub disposition (build still succeeds, nothing is
        # misprinted) rather than emitting a wrong conversion.
        src = (
            'from std.io.io import _printf\n'
            '\n'
            'def main():\n'
            '    _printf["x=%f\\n"](1.5)\n'
            '    print("done")\n')
        self.assertEqual(self._build_and_run(src), 'done\n')

    def test_other_names_in_std_io_io_still_resolve(self):
        # The shim is an auto-stub with ONE real name; importing anything else from the
        # module must still bind (to the stub) rather than raise.
        src = (
            'from std.io.io import _printf, FileDescriptor\n'
            '\n'
            'def main():\n'
            '    print("ok")\n')
        rc, out = _run(src, '.mojo')
        self.assertEqual(rc, 0, out)
        self.assertEqual(out, 'ok\n')


if __name__ == '__main__':
    unittest.main()

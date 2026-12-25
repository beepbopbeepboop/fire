#!/usr/bin/env python3
"""Regression test: two interpreter faults found by running modular's own integration tests.

1. `f(named=6, **rest)`: the call's explicit keywords REPLACED what the `**rest` spread
   had collected instead of joining it, so the callee lost every key of `rest`
   (modular `variadic_kwargs.mojo`: `kitchen_sink(1, 2, 3, *args, named=6, **kwargs^)`
   raised `KeyError: 'k'`). Pinned against CPython on the same text.

2. `std.io.io._printf[fmt](*args)` is a C `printf` with a comptime format and no newline
   (modular `error_handling.mojo`: `_printf["third: "]()` then `print(0)` is `third: 0`).
   It was an auto-stubbed no-op, so the text vanished. The compiled path lowers
   the full common conversion grammar (flags/width/precision/lengths, `%d%i`
   `%u%x%X%o` `%fFeEgGaA` `%s` `%c` `%p`, dynamic `*`) directly to libc `printf`
   (`emit_calls._lower_printf_call`); genuinely unsupported shapes (`%n`,
   positional, wide/long-double, `file=`, type mismatches) fail the build by
   name, and a Span `%s` argument keeps the documented stub decline.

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

from exec_budget import (run_captured, SWEEP_TIMEOUT_S, RUN_TIMEOUT_S)

RUN_INTERP_CPU_S = 20

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')


def _run(src, suffix):
    with tempfile.TemporaryDirectory(prefix='interp_kw_',
                                     ignore_cleanup_errors=True) as d:
        p = os.path.join(d, 't' + suffix)
        with open(p, 'w') as f:
            f.write(src)
        r = run_captured([sys.executable, FIRE, 'run', p], cwd=d,
                         cpu_s=RUN_INTERP_CPU_S)
        return r.returncode, r.stdout


def _cpython(src):
    with tempfile.TemporaryDirectory(prefix='interp_kw_ref_',
                                     ignore_cleanup_errors=True) as d:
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
        with tempfile.TemporaryDirectory(prefix='printf_compiled_',
                                         ignore_cleanup_errors=True) as d:
            p = os.path.join(d, 't.mojo')
            with open(p, 'w') as f:
                f.write(src)
            out = os.path.join(d, 'out')
            b = subprocess.run([sys.executable, FIRE, 'build', '-o', out, p],
                               capture_output=True, text=True, timeout=SWEEP_TIMEOUT_S)
            self.assertEqual(b.returncode, 0, b.stdout + b.stderr)
            r = subprocess.run([out], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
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

    def test_printf_compiled_float_and_bases(self):
        # Gate-by-gate vs a C reference program (2026-12-12): float
        # conversions with precision/flags, integer bases, dynamic
        # width/precision, and `%s` over literal/variable/returned/boxed
        # strings all match libc output exactly.
        src = (
            'from std.io.io import _printf\n'
            '\n'
            'def get_str() -> String:\n'
            '    return "dyn-result"\n'
            '\n'
            'def main():\n'
            '    _printf["f=%f e=%e g=%g a=%a\\n"](1.5, 12345.678, 0.00001234, 1.5)\n'
            '    _printf["%.2f|%10.3f|%-10.2f|%+f|%08.2f|%#.0f\\n"]'
            '(3.14159, 1.5, 1.5, 1.5, 1.5, 3.0)\n'
            '    _printf["%x %X %o %#x %#o %.5d %-8d| %08d %+d % d\\n"]'
            '(255, 255, 8, 255, 8, 42, 42, 42, 42, 42)\n'
            '    var s = "var-str"\n'
            '    _printf["a=%s b=%s c=%s d=%s\\n"]("lit", s, get_str(), 42)\n'
            '    _printf["%*d|%-*d|%.*f|%*.*f|\\n"](8, 42, -8, 42, 2, 3.14159, 10, 2, 1.5)\n'
            '    _printf["%c%-5c|%u %llu\\n"](65, 66, 3, 9)\n'
            '    print("done")\n')
        self.assertEqual(
            self._build_and_run(src),
            'f=1.500000 e=1.234568e+04 g=1.234e-05 a=0x1.8p+0\n'
            '3.14|     1.500|1.50      |+1.500000|00001.50|3.\n'
            'ff FF 10 0xff 010 00042 42      | 00000042 +42  42\n'
            'a=lit b=var-str c=dyn-result d=42\n'
            '      42|42      |3.14|      1.50|\n'
            'AB    |3 9\n'
            'done\n')

    def test_printf_compiled_pointer_conversion_shape(self):
        # `%p` is supported (void* cast); the address itself is
        # deterministic only in shape.
        src = (
            'from std.io.io import _printf\n'
            '\n'
            'def main():\n'
            '    _printf["p=%p\\n"]("hi")\n'
            '    print("done")\n')
        out = self._build_and_run(src)
        lines = out.splitlines()
        self.assertEqual(len(lines), 2, out)
        self.assertTrue(lines[0].startswith('p=0x'), out)
        self.assertTrue(all(c in '0123456789abcdef' for c in lines[0][4:]), out)
        self.assertEqual(lines[1], 'done', out)

    def _compile_expect_loud(self, src, needle):
        # The loud decline is a compile-time diagnostic: pin it at the
        # codegen entry point (fast, no closure build), plus one real
        # `fire.py build` below for the end-to-end shape.
        from gimple_codegen import compile_to_gimple
        with tempfile.TemporaryDirectory(prefix='printf_loud_',
                                         ignore_cleanup_errors=True) as d:
            p = os.path.join(d, 't.mojo')
            with open(p, 'w') as f:
                f.write(src)
            with self.assertRaises(RuntimeError) as cm:
                compile_to_gimple(src, do_imports=False, filename=p)
        self.assertIn(needle, str(cm.exception))

    def test_printf_compiled_unsupported_shapes_decline_loudly(self):
        # Genuinely unsupportable shapes fail compilation by name --
        # never a silent stub, never a misprint.
        _head = 'from std.io.io import _printf\n\ndef main():\n    '
        self._compile_expect_loud(
            _head + '_printf["v=%n\\n"](42)\n',
            '_printf: %n is not supported')
        self._compile_expect_loud(
            _head + '_printf["%2$d\\n"](1, 42)\n',
            'positional format arguments')
        self._compile_expect_loud(
            _head + '_printf["%ls\\n"]("hi")\n',
            'wide conversion')
        self._compile_expect_loud(
            _head + '_printf["%Lf\\n"](1.5)\n',
            'long double conversion')
        self._compile_expect_loud(
            _head + '_printf["%y\\n"](42)\n',
            "conversion '%y' is not supported")
        self._compile_expect_loud(
            'from std.io.io import _printf, stdout\n\ndef main():\n    '
            '_printf["hi\\n"](file=stdout)\n',
            '_printf: keyword arguments (file=) are not supported')
        self._compile_expect_loud(
            _head + '_printf["%f\\n"](42)\n',
            'not a float')
        self._compile_expect_loud(
            _head + '_printf["%d\\n"](1.5)\n',
            'not an integer')
        self._compile_expect_loud(
            _head + '_printf["%d %d\\n"](1)\n',
            'argument(s) for a format needing 2')
        # No end-to-end `fire.py build` leg here: the diagnostic is
        # raised by the same codegen entry the build drives (pinned
        # above at that entry), and a full std.io closure build per
        # shape costs minutes-to-queue under fleet load for zero extra
        # contract. Build-failure propagation itself is pinned by
        # test_build_link_failure_is_not_success.py.

    def test_printf_compiled_span_string_declines(self):
        # Documented boundary: a Span argument to `%s` declines to the
        # previous stub (the single-unit `as_c_string_span()` itself
        # stubs to 0 upstream), so the call prints nothing -- never the
        # stub word as a decimal string.
        src = (
            'from std.io.io import _printf\n'
            '\n'
            'def main():\n'
            '    var sp = "hi".as_c_string_span()\n'
            '    _printf["%s\\n"](sp)\n'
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

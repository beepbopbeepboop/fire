#!/usr/bin/env python3
"""A nested def's call-site grounding must believe the CONTRADICTING calls.

`module_gen._gmi_closure_call_site_param_evidence` grounds an unannotated
nested-def parameter from the unambiguous literal ctypes its calls pass —
and before this fix a call that passed an int, a bool or None contributed
NOTHING, including as evidence AGAINST the grounded type. `discover_closures`
then applied the "unanimous" answer to the declaration
(`ClosureInfo.call_site_param_types` -> the lifted signature), so one str
literal grounded `char *` while an int/bool call still passed raw words into
that pointer slot (`CODEGEN_closure_grounding_subset`, the doc deleted with
this test):

    def main():
        def g(a):
            print(a)
        g("s")
        g(True)
    main()

printed `s` / `1` where CPython prints `s` / `True`: the bool's word 1 went
into the `char *` slot and `mojo_cstr_or_int_str` rendered it `1`. The three
measured shapes (str+bool print, float+int print, int+str isinstance) plus
the two pure-float programs that must STAY grounded (`nested_float_arg` /
`nested_float_spread`, the float half of the deleted
`CODEGEN_closure_float_param_evidence`) are that doc's Done-when set.

The fix: an int/bool/None LITERAL call disqualifies the grounding, so the
slot stays the plain `int64_t` word, and the mechanism that owns a mixed-kind
slot takes it from there — the TAGGED pass (`_gmi_closure_callsite_tagged_
params`) boxes a bool/None call's argument (and a double beside it, by kind
through `box_word_value`), `param_kind_test_names` boxes an isinstance-tested
slot's arguments, and a pure float+int conflict registers the lifted name's
`_int64_may_hold_float` row where the grounding pass finds it
(`_box_float_call_args` boxes the double at the call — wired into
`_box_lifted_closure_call_args`, the one entry point that never reached it).
The may-hold-float row deliberately YIELDS to the tagged evidence: a bool/
None literal beside the float conflict is owned by the tagged mechanism, and
a may-hold-float row there would make `_box_float_call_args` box the double
first and `_box_param_call_args` de-box it again (`mojo_box_int` of a 'd'
box answers the truncated integer — the top-level float+bool gap).

Each program is compiled with the reference GIMPLE backend and run; stdout
and exit code must equal CPython's on the same text. The contradiction shapes
failed before the fix and pass after it; the two float programs, the
identifier-boundary pin and the escaped-closure shape passed before and must
stay passing (a PURE-float call still grounds `double`; an identifier is not
a contradiction; the escaped spelling reaches the function-pointer path).

Run under `python3 tools/memslot.py --gb 8 --label x --`.
"""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from test_gimple_runner import compile_mojo_to_gimple_exe  # noqa: E402

PROGRAMS = {
    # The three shapes the doc measures — all DIFF before the fix.
    # str+bool: the bool's raw word 1 went into the grounded `char *` slot.
    'nested_str_bool': 'def main():\n    def g(a):\n        print(a)\n'
                       '    g("s")\n    g(True)\nmain()\n',
    # float+int: the `double` grounded from `1.5` alone printed the int call
    # as `2.0`. (CPython's own answer needs a tagged/word slot: neither
    # `double` nor `int64_t` prints both kinds — the slot is the word and the
    # float argument arrives boxed.)
    'nested_float_int': 'def main():\n    def g(a):\n        print(a)\n'
                        '    g(1.5)\n    g(2)\nmain()\n',
    # int+str with an isinstance body: the grounded `char *` slot answered
    # "int" for EVERY word, so both calls printed `int`.
    'nested_isinstance_int_str': 'def main():\n    def g(a):\n'
                                 '        if isinstance(a, int):\n'
                                 '            print("int")\n'
                                 '        else:\n'
                                 '            print("other")\n'
                                 '    g(5)\n    g("s")\nmain()\n',
    # The escaped spelling (a closure returned from a factory, called through
    # a bound name): already correct before the fix — that call reaches the
    # function-pointer path, not the grounded lifted signature — pinned so
    # the contradiction rule and the new float wiring keep it correct.
    'nested_escaped_str_bool': 'def main():\n    def outer():\n'
                               '        def g(a):\n            print(a)\n'
                               '        return g\n'
                               '    h = outer()\n    h("s")\n    h(True)\nmain()\n',
    # Three calls, float+int+bool: the may-hold-float registration yields to
    # the tagged evidence (a bool literal is present), and the tagged word
    # boxes all three kinds by kind. DIFF before the fix (`2.0` / `1`).
    'nested_float_int_bool': 'def main():\n    def g(a):\n        print(a)\n'
                             '    g(1.5)\n    g(2)\n    g(True)\nmain()\n',
    # The two float programs that must STAY green: a PURE-float call still
    # grounds `double` — the contradiction rule fires only when a non-float
    # scalar call exists.
    'nested_float_arg': 'def main():\n    def g(a, b):\n        return a + b\n'
                        '    print(g(1.5, 2.5))\nmain()\n',
    'nested_float_spread': 'def main():\n    def g(a, b):\n        return a + b\n'
                           '    print(g(*[1.5, 2.5]))\nmain()\n',
    # The rule's boundary: an IDENTIFIER is not a contradiction (its kind is
    # unknown, so it is not evidence AGAINST the grounding either) — a str
    # grounding survives an identifier argument beside the str literal.
    'nested_str_grounds_with_identifier': 'def main():\n    def g(a):\n'
                                          '        print(a)\n'
                                          '    s = "q"\n    g("s")\n    g(s)\nmain()\n',
}


def cpython_stdout(src: str) -> tuple:
    py = subprocess.run([sys.executable, '-c', src], capture_output=True, text=True, timeout=60)
    return py.returncode, py.stdout


class ClosureCallSiteGroundingContradiction(unittest.TestCase):
    def test_each_program_matches_cpython(self):
        for name, src in PROGRAMS.items():
            with self.subTest(name=name):
                ref_rc, ref_out = cpython_stdout(src)
                exe = compile_mojo_to_gimple_exe(src)
                r = subprocess.run([exe], capture_output=True, text=True, timeout=30)
                # A mis-bound slot can print raw bytes; decode leniently so
                # that fails as a mismatch, not as a decode error.
                self.assertEqual(r.returncode, ref_rc,
                                 '%s: exit %d, stderr=%r' % (name, r.returncode, r.stderr[-800:]))
                self.assertEqual(r.stdout, ref_out, '%s: stdout' % name)


if __name__ == '__main__':
    unittest.main(verbosity=2)
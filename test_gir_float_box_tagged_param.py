#!/usr/bin/env python3
"""A float-possible slot that a bool/None literal ALSO tagged keeps its box.

`_box_float_call_args` boxes a `double` argument for a may-hold-float slot
(`gen._int64_may_hold_float`, Pass 1.3d), and `_box_param_call_args` boxes a
tagged parameter's arguments by kind. Every entry point pairs the two boxers
FLOAT FIRST (`_lower_named_call`, the statement-level call path,
`_box_generator_start_args`), and before this fix the free-function path
paired them unconditionally on the same slot: the float boxer's temp
(`_t1 = mojo_box_from_double (1.5)`) carries no word fact, so the param
boxer's `box_word_value` never-re-box guard (`may_be_box or is_tagged`)
missed it and its int-word arm emitted `_t2 = mojo_box_int (_t1)` — and the
runtime's `mojo_box_int` on a 'd' box answers the TRUNCATED integer. The
body was correct (`mojo_repr_boxed` answers both kinds); the call site had
destroyed the box (`CODEGEN_float_box_deboxed_by_tagged_param`, the doc
deleted with this test):

    def g(a):
        print(a)
    g(1.5)
    g(True)

printed `1` / `True` where CPython prints `1.5` / `True`. (The closure path
dodged it by yielding the may-hold-float row to the tagged evidence —
`module_gen._gmi_closure_call_site_param_evidence` — pinned by
`test_gir_closure_grounding_contradiction.py`; the free-function path has no
such yield, and the doc's fix is the SHARED pair, not a third yield.)

The fix: `_box_float_call_args` records every temp it builds in
`gen._float_boxed_call_vals` (per-pairing, cleared at its head; per-function,
reset with `temp_counter`), and `_box_param_call_args` consumes the record at
its head and never re-boxes a recorded pair — it keeps the box and records it
beside the tagged words, so `_emit_call` keeps the box and binds it for the
`int64_t` slot.

Each program is compiled with the reference GIMPLE backend and run; stdout
and exit code must equal CPython's on the same text. The two float+bool
programs failed before the fix and pass after it; the plain may-hold-float
program (no bool/None call — the shape that worked before and must keep
working) and the two-slot program (a float-possible slot beside a DIFFERENT
slot's tagged parameter, where the skip must not fire) passed before and pin
the fix does not over-reach.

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
    # The doc's first measured program — DIFF before the fix (`1` / `True`):
    # the float call's box was de-boxed to the truncated integer.
    'float_bool': 'def g(a):\n    print(a)\ng(1.5)\ng(True)\n',
    # The doc's second measured program — DIFF before the fix (`1` / `2` /
    # `True`): same de-box, the int and the bool calls fine.
    'float_int_bool': 'def g(a):\n    print(a)\ng(1.5)\ng(2)\ng(True)\n',
    # The plain may-hold-float shape (no bool/None call): the param boxer
    # never reaches its explicit arm, so the float box passed through
    # unmarked — MATCH before the fix and a pin that the record/skip does
    # not change it.
    'float_int_plain': 'def g(a):\n    print(a)\ng(1.5)\ng(2)\n',
    # A float-possible slot beside a DIFFERENT slot's tagged parameter: the
    # float argument grounds `double` (unanimous), the bool tags slot `b`,
    # and the two boxers never pair on one slot — MATCH before the fix and
    # a pin that the skip is per-VALUE (the record holds only the float
    # boxer's own temps), not per-slot or per-call.
    'float_slot_tagged_other_slot': 'def g(a, b):\n    print(a)\n    print(b)\n'
                                    'g(1.5, 2)\ng(3.5, True)\n',
}


def cpython_stdout(src: str) -> tuple:
    py = subprocess.run([sys.executable, '-c', src], capture_output=True, text=True, timeout=60)
    return py.returncode, py.stdout


class FloatBoxTaggedParam(unittest.TestCase):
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
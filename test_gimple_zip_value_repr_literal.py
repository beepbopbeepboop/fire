#!/usr/bin/env python3
"""Value-form `list(zip(...))` over literal lists must repr by each input.

The literal form lowers through the elab struct-iterator materialization
(`_materialize_in_tu_wrapper`'s by-value-tuple arm), not through
`_lower_builtin_zip_n`/`mojo_zip1_kinds`. That arm recorded the result's
pair spec as a 2-slot default for any arity other than 2, so a 1-input zip
printed through the pair repr (which reads slots 0 and 1 unconditionally)
as `[(0, 0), (7, 0)]`, a 3-input zip truncated its print, and every field
was appended as a raw `(int64_t)` word -- truncating a double field to its
integer part. Separately, the assigned form crashed codegen: the pair-spec
LIST copied into `_elem_types[z]` reached `_ptr_slot_in_range` through
`_elem_stored` and was compared with ints.

Run:  python3 test_gimple_zip_value_repr_literal.py
"""
import os
import subprocess
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_gimple_runner import compile_mojo_to_gimple_exe


def _run(src):
    exe = compile_mojo_to_gimple_exe(src)
    out = subprocess.run([exe], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, f"{src!r}: rc={out.returncode} err={out.stderr!r}"
    return out.stdout


def test_elem_stored_answers_none_for_pair_spec():
    """`_elem_stored` answers None for a pair-spec list, mirroring
    `_nested_elem_text` -- the direct pin for the codegen crash."""
    from mojo.middle.types import _elem_stored
    gen = types.SimpleNamespace(_elem_types={'z': ['int64_t']})
    assert _elem_stored(gen, 'z') is None


# (label, source, exact stdout) -- the bug doc's five repros first, then the
# crash shapes through the assigned result and guards that must not move.
CASES = [
    ("1-input int", "print(list(zip([0, 7])))", "[(0,), (7,)]\n"),
    ("1-input str", "print(list(zip(['a', 'b'])))", "[('a',), ('b',)]\n"),
    ("1-input float", "print(list(zip([0.5, 1.5])))", "[(0.5,), (1.5,)]\n"),
    ("3-input int",
     "print(list(zip([0, 7], [10, 20], [100, 200])))",
     "[(0, 10, 100), (7, 20, 200)]\n"),
    ("assigned then printed",
     "z = list(zip([0, 7])); print(z)", "[(0,), (7,)]\n"),
    ("assigned then indexed",
     "z = list(zip([0, 7])); print(z[0])", "(0,)\n"),
    ("assigned then iterated",
     "z = list(zip([0, 7]))\nfor p in z:\n    print(p)", "(0,)\n(7,)\n"),
    ("variable-form guard",
     "xs = [0, 7]; print(list(zip(xs)))", "[(0,), (7,)]\n"),
    ("2-input str/int guard",
     "print(list(zip(['a', 'b'], [1, 2])))", "[('a', 1), ('b', 2)]\n"),
    ("2-input float guard",
     "print(list(zip([0.5, 1.5], [1, 2])))", "[(0.5, 1), (1.5, 2)]\n"),
]


def test_zip_value_repr_literal_cases():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_elem_stored_answers_none_for_pair_spec()
    test_zip_value_repr_literal_cases()
    print("PASS: zip value repr literal")

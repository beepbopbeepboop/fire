#!/usr/bin/env python3
"""A blank method-qualified inferred-param entry is absent, never a C type.

`gen._inferred_param_types[<Struct>_<method>][<param>]` can hold the EMPTY
string (or whitespace) for a parameter whose usage inference wrote nothing
useful. The reference path treats that exactly like a missing entry: it falls
through to the parameter's default evidence. The signature reader must do the
same, or `_signature_ctypes` answers `['']` and that blank type reaches the
definition, every prototype, and the mangled-signature hash (the measured
`int64_t g_000000 ( a)` symptom of the ab-native blank-evidence bug, fixed
by 4601c82f5, which deleted that bug's doc).

Three answers for the same unannotated parameter, all through the qualified
table: entry absent, entry `''`, entry `'char *'`. The first two must be the
default `['int64_t']` (the DummyGen's `_param_ctype` default), the third the
real entry. Whitespace-only is blank too. RED before the fix (`''` answers
`['']`), GREEN after. Pure Python, no build.

Run:  python3 test_signature_ctypes_blank_evidence.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fire_compiler import FunctionDef
from mojo.middle import funcs_shared
from test_erased_param_annotation_gates import DummyGen


class SigGen(DummyGen):
    def _param_ctype(self, pn, pt, node):
        # The default a parameter with no evidence answers.
        return 'int64_t'


def _sig(entry):
    """`_signature_ctypes` for an unannotated `x` of `S.m`; `entry` is the
    qualified-table value, or the sentinel 'ABSENT' for no entry at all."""
    gen = SigGen()
    if entry != 'ABSENT':
        gen._inferred_param_types = {'S_m': {'x': entry}}
    else:
        gen._inferred_param_types = {'S_m': {}}
    node = FunctionDef(name='m', params=[('x', None)], return_type=None, body=[])
    return funcs_shared._signature_ctypes(gen, [('x', None)], node, self_struct='S')


def test_blank_entry_is_absent():
    absent = _sig('ABSENT')
    empty = _sig('')
    spaces = _sig('   ')
    assert absent == ['int64_t'], f"missing entry drifted: {absent!r}"
    assert empty == absent, (
        f"empty qualified entry answered {empty!r}, the missing entry answers {absent!r}")
    assert spaces == absent, (
        f"whitespace-only qualified entry answered {spaces!r}, the missing entry answers {absent!r}")


def test_real_entry_still_wins():
    assert _sig('char *') == ['char *'], "a real qualified entry must be used unchanged"


def test_no_blank_ctype_is_ever_returned():
    for entry in ('', ' ', '\t'):
        for ct in _sig(entry):
            assert ct.strip(), f"blank C type {ct!r} for entry {entry!r}"


if __name__ == '__main__':
    test_blank_entry_is_absent()
    test_real_entry_still_wins()
    test_no_blank_ctype_is_ever_returned()
    print("test_signature_ctypes_blank_evidence: OK")

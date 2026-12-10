#!/usr/bin/env python3
"""Struct-field annotation gates must treat an erased absent annotation as absent.

`fire_compiler._ann_absent` is the shared contract: on the self-hosted compiled
path an absent annotation reaches a reader as the word 0, not Python's None
("None and 0 share bits", GIR stage 5c). `reflect._struct_layout_sig` builds the
reflected struct layout that importers parse back into a typedef. It gated on
`ann is None` alone, so an unannotated field read as ANNOTATED under the erased
spelling and was advertised with the generic `int64_t` C type — a field
declaration the defining module does not have.

Both spellings must give the same answer: the field is left out. A real
annotation must still be emitted.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fire_compiler import VarDecl
import reflect

# What an absent annotation is in the compiled compiler: the word 0.
ERASED_ABSENT = 0


class _Struct:
    def __init__(self, name, fields):
        self.name = name
        self.fields = fields


def _sig(type_ann):
    s = _Struct('S', [VarDecl(name='x', type_ann=type_ann, value=None)])
    return reflect._struct_layout_sig(s, set())


def test_absent_annotation_reference_and_erased_agree():
    """`None` (reference) and `0` (erased) are both 'no annotation': the field
    is omitted, and the two spellings answer identically."""
    ref = _sig(None)
    erased = _sig(ERASED_ABSENT)
    assert ref == 'struct S {  }', f"reference spelling drifted: {ref!r}"
    assert erased == ref, (
        f"erased absent annotation emitted {erased!r}; "
        f"the reference omits the field: {ref!r}")


def test_real_annotation_is_still_emitted():
    """A real annotation keeps today's answer."""
    assert _sig('Int') == 'struct S { int64_t x; }', _sig('Int')


if __name__ == '__main__':
    test_absent_annotation_reference_and_erased_agree()
    test_real_annotation_is_still_emitted()
    print('ok')

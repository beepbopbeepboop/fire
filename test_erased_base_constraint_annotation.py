#!/usr/bin/env python3
"""An erased absent base-constraint annotation must not become the text `0`.

`elaborate._base_type_name` turns an annotation into the bare supertype name
used by the conformance and base-constraint checks. The compiled path erases an
absent annotation to the word 0 (None and 0 share bits, GIR stage 5c; see
`fire_compiler._ann_absent`). `_base_type_name` used `ann is None`, so the
erased word read as the type NAME '0' and every base-constraint scan took its
"named type" arm instead of its "no annotation" arm.

Pure Python, no build: runs under the reference interpreter. Both absent
spellings must answer identically, and a real annotation must keep its answer.
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import elaborate  # noqa: E402


def test_base_type_name_absent_spellings_agree():
    assert elaborate._base_type_name(None) == ''
    assert elaborate._base_type_name(0) == ''
    assert elaborate._base_type_name('') == ''


def test_base_type_name_real_annotations_unchanged():
    assert elaborate._base_type_name('RegisterPassable') == 'RegisterPassable'
    assert elaborate._base_type_name('RegisterPassable[SomeOrigin]') == 'RegisterPassable'


def test_register_passable_detection_real_constraint():
    sd = SimpleNamespace(base_constraints=[('RegisterPassable', 'conforms_to(T, Copyable)')])
    assert elaborate._struct_is_conditionally_register_passable(sd) is True


def test_register_passable_detection_erased_where_text_is_absent():
    # An absent where-clause erased to the word 0 is "no constraint", the same
    # answer as None; it must not be read as the constraint text '0'.
    sd_none = SimpleNamespace(base_constraints=[('RegisterPassable', None)])
    sd_erased = SimpleNamespace(base_constraints=[('RegisterPassable', 0)])
    assert elaborate._struct_is_conditionally_register_passable(sd_none) is False
    assert elaborate._struct_is_conditionally_register_passable(sd_erased) is False


if __name__ == '__main__':
    test_base_type_name_absent_spellings_agree()
    test_base_type_name_real_annotations_unchanged()
    test_register_passable_detection_real_constraint()
    test_register_passable_detection_erased_where_text_is_absent()
    print('test_erased_base_constraint_annotation: all passed')

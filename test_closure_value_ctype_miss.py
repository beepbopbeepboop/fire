"""Regression test: a plain identifier's `_quick_type` must not dispatch
`value_ctype()` on the miss word of `_closure_info_for_ident`.

Measured on the self-hosted binary (a20n493 locus 4): programs with a
while loop or an unannotated-parameter arithmetic return died with
`AttributeError: value_ctype` at `_quick_type_raw` ->
`mojo_obj_getattr`. The site tested the erased ClosureInfo word with
`is not None`: the delegate return is pointer-typed, its miss is the
NULL return, and the box-kind None test reads NULL as present, so
`_ci.value_ctype()` dispatched on 0. The fix answers through the
str-returning `_closure_value_ctype_for_ident` (`''` on miss, tested
by truthiness) at both call sites in resolve_shared.

The runtime shapes below compile+link+run the two paths the sites
serve: a closure referenced as a VALUE (hit: `return add`) and plain
ident reads that miss the closure tables entirely (global and
parameter reads through `_quick_type`).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_gimple import program_stdout_linked  # noqa: E402

CLOSURE_VALUE_SRC = (
    'def make():\n'
    '    def add(x):\n'
    '        return x + 1\n'
    '    return add\n'
    '\n'
    'f = make()\n'
    'print(f(41))\n'
)

PLAIN_IDENT_SRC = (
    'g = 7\n'
    '\n'
    'def h(a):\n'
    '    return a + g\n'
    '\n'
    'print(h(1))\n'
    'i = 0\n'
    'while i < 3:\n'
    '    i = i + 1\n'
    'print(i)\n'
)


def test_resolve_shared_uses_str_helper_not_ci_word():
    root = os.path.dirname(os.path.abspath(__file__))
    src = open(os.path.join(root, 'mojo/middle/resolve_shared.py')).read()
    assert '_ci.value_ctype()' not in src, (
        'resolve_shared tests/dispatches the erased ClosureInfo word again')
    assert src.count('gen._closure_value_ctype_for_ident(') == 2, (
        'both _quick_type_raw and _record_closure_alias must use the '
        'str helper')
    helper = open(os.path.join(root, 'mojo/middle/infra_infer.py')).read()
    assert 'def _closure_value_ctype_for_ident(gen, name: str) -> str:' in helper


def test_closure_value_shape_runs_compiled():
    got, _c_src, err = program_stdout_linked(CLOSURE_VALUE_SRC)
    assert not err, err
    assert got == '42\n', repr(got)


def test_plain_ident_shapes_run_compiled():
    got, _c_src, err = program_stdout_linked(PLAIN_IDENT_SRC)
    assert not err, err
    assert got == '8\n3\n', repr(got)


if __name__ == '__main__':
    test_resolve_shared_uses_str_helper_not_ci_word()
    test_closure_value_shape_runs_compiled()
    test_plain_ident_shapes_run_compiled()
    print('PASS: closure value_ctype answers via the str helper; '
          'plain ident reads miss cleanly compiled')

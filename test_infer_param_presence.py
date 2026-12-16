"""Regression test: `_infer_param_types` reads its lookup tables by
PRESENCE, never by `.get()` truthiness / `is not None`.

Measured on the self-hosted binary (a20n493 locus 5): 41 corpus
programs (the classes_* cluster first) died with
`TypeError: object is not subscriptable` inside
`_infer_param_types` at the `_KNOWN_SIGS` arm:
`sig = gen._KNOWN_SIGS.get(func_name)` answers the boxed-get miss
word (`mojo_box_word` of the None box is 0), the box-kind None test
reads 0 as a present sig, and `sig[1]` subscripts the miss word
(lldb: `mojo_dict_get_boxed -> mojo_box_word -> mojo_word_is_none ->
mojo_word_subscript` in `_infer_param_types`). The two
`_func_param_names.get(...)` arms above it have the identical shape
(a truthy miss box misread as a name list). All three now use
membership-then-indexing, the pattern `_mk_round` and the
`_pu_entry` arm of this same function already use.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_gimple import program_stdout_linked  # noqa: E402

CLASS_SRC = (
    'class Node:\n'
    '    def __init__(self, v):\n'
    '        self.v = v\n'
    '        self.next = None\n'
    '\n'
    'def total(node):\n'
    '    s = 0\n'
    '    while node is not None:\n'
    '        s = s + node.v\n'
    '        node = node.next\n'
    '    return s\n'
    '\n'
    'a = Node(1)\n'
    'b = Node(2)\n'
    'a.next = b\n'
    'print(total(a))\n'
)


def test_infer_param_lookups_are_presence():
    src = open(os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        'mojo/middle/infra_infer.py')).read()
    func = src[src.index('def _infer_param_types'):]
    func = func[:func.index('\ndef _collect_return_types')] \
        if '\ndef _collect_return_types' in func else func
    assert "getattr(gen, '_func_param_names', {}).get(_fcp2[0])" not in func, (
        '_func_param_names .get() arm is back (boxed miss is truthy)')
    assert "getattr(gen, '_func_param_names', {}).get(_fcxp[0])" not in func, (
        '_func_param_names .get() arm is back (boxed miss is truthy)')
    assert 'sig = gen._KNOWN_SIGS.get(func_name)' not in func, (
        '_KNOWN_SIGS .get() + is-not-None arm is back')
    assert 'if func_name in gen._KNOWN_SIGS:' in func
    assert 'if _fcp2[0] not in _fpn_tbl:' in func


def test_class_program_runs_compiled():
    got, _c_src, err = program_stdout_linked(CLASS_SRC)
    assert not err, err
    assert got == '3\n', repr(got)


if __name__ == '__main__':
    test_infer_param_lookups_are_presence()
    test_class_program_runs_compiled()
    print('PASS: _infer_param_types lookups are presence tests; '
          'class program runs compiled')

#!/usr/bin/env python3
"""A list literal's runtime-kinded tag survives into the self-hosted compiler.

`mojo/backend_gimple/emit_infra.py::_list_repr_fn` routes a container to
`mojo_repr_list_kinds` when `gen._word_is_runtime_kinded(rav)` or when
`_struct_slot_kinds[rav]` is a `_RuntimeKinded`. The compiled compiler lowers
`_RuntimeKinded([...])` to a sentinel 0, so only the WordFacts flag
(`FLAG_RUNTIME_KINDED`) survives self-hosting. The list-literal writers used to
set the row without the flag, so `print(str([True, None, False]))` fell through
to the generic `_mojo_repr_list` in the self-hosted build.

Every writer of the tag on the list side now goes through
`emit_infra.mark_runtime_kinded_container`, which sets the row AND both
WordFacts marks on the same value.

Tests:
  * the no-build pins (run by default): the helper sets the row and both marks
    on a real WordFacts, and `_lower_list_literal` / `_append_container_word_element`
    write the tag only through the helper. These fail on the unfixed tree.
  * `test_selfhost_probe_identical` (the bug doc's Done-when test): needs a built
    self-host directory and FAILS, not skips, when `SELFHOST_OUT` is unset.

Run the pins:            python3 test_gir_selfhost_worklist_part4_part1.py --pins
Run the Done-when probe: SELFHOST_OUT=<built self-host dir> python3 test_gir_selfhost_worklist_part4_part1.py
"""
import ast
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from mojo.middle.valueinfo import WordFacts          # noqa: E402
from mojo.backend_gimple import emit_infra           # noqa: E402

EMIT_EXPRS = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_exprs.py')
CORPUS_PROG = os.path.join(HERE, 'tools', 'pydiff_corpus', 'strings',
                           '17_str_repr_bool_none.py')


class _Gen:
    """The three WordFacts calls the helper makes, over a real WordFacts."""

    def __init__(self):
        self._struct_slot_kinds = {}
        self._words = WordFacts()

    def _word_mark_slot_kinds(self, name):
        self._words.mark_slot_kinds(name)

    def _word_mark_runtime_kinded(self, name):
        self._words.mark_runtime_kinded(name)

    def _word_is_runtime_kinded(self, name):
        return self._words.is_runtime_kinded(name)

    def _word_has_slot_kinds(self, name):
        return self._words.has_slot_kinds(name)


def test_helper_sets_row_and_both_word_marks():
    gen = _Gen()
    emit_infra.mark_runtime_kinded_container(gen, 'lst')
    assert isinstance(gen._struct_slot_kinds.get('lst'), emit_infra._RuntimeKinded), \
        'the _struct_slot_kinds row is not a _RuntimeKinded'
    assert gen._word_has_slot_kinds('lst'), 'FLAG_SLOT_KINDS not set'
    assert gen._word_is_runtime_kinded('lst'), \
        'FLAG_RUNTIME_KINDED not set: the flag is the tag that survives self-hosting'
    assert not gen._word_is_runtime_kinded('other'), 'the mark leaked to another name'


def _function_nodes(path):
    with open(path, encoding='utf8') as fh:
        tree = ast.parse(fh.read(), filename=path)
    return {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}


def _runtime_kinded_writes(fn):
    """Each `<...>._struct_slot_kinds[...] = ..._RuntimeKinded(...)` in `fn`."""
    hits = []
    for node in ast.walk(fn):
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        callee = node.value.func
        if not (isinstance(callee, ast.Attribute) and callee.attr == '_RuntimeKinded'):
            continue
        for tgt in node.targets:
            if isinstance(tgt, ast.Subscript) and isinstance(tgt.value, ast.Attribute) \
                    and tgt.value.attr == '_struct_slot_kinds':
                hits.append(node.lineno)
    return hits


def _calls_helper(fn):
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == 'mark_runtime_kinded_container'
               for n in ast.walk(fn))


def test_list_side_writers_use_the_helper():
    fns = _function_nodes(EMIT_EXPRS)
    for name in ('_lower_list_literal', '_append_container_word_element'):
        assert name in fns, f'{name} not found in emit_exprs.py'
        fn = fns[name]
        assert _runtime_kinded_writes(fn) == [], \
            f'{name} still writes the _RuntimeKinded row open-coded (lines {_runtime_kinded_writes(fn)})'
        assert _calls_helper(fn), f'{name} never calls mark_runtime_kinded_container'


def test_comprehension_append_uses_the_helper():
    """A list comprehension appending a tagged word is a list producer too: its
    runtime-kinded tag must go through the same helper, not an open-coded pair."""
    path = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_resolve.py')
    fn = _function_nodes(path).get('_gen_compr_append')
    assert fn is not None, '_gen_compr_append not found in emit_resolve.py'
    assert _runtime_kinded_writes(fn) == [], \
        f'_gen_compr_append still writes the _RuntimeKinded row open-coded (lines {_runtime_kinded_writes(fn)})'
    assert _calls_helper(fn), '_gen_compr_append never calls mark_runtime_kinded_container'


def test_selfhost_probe_identical():
    """The bug doc's Done-when test. FAILS when SELFHOST_OUT is unset."""
    out = os.environ.get('SELFHOST_OUT')
    if not out:
        raise AssertionError('SELFHOST_OUT is unset: point it at a built self-host directory')
    probe = os.path.join(HERE, 'tools', 'selfhost_probe.py')
    res = subprocess.run([sys.executable, probe, 'probe', out, CORPUS_PROG],
                         capture_output=True, text=True)
    line = next((ln for ln in res.stdout.splitlines() if '17_str_repr_bool_none' in ln), '')
    assert res.returncode == 0 and ' identical ' in line, \
        f'probe verdict not identical (exit {res.returncode}): {line or res.stdout[-400:]}'
    ci_path = os.path.join(out, 'probe', '17_str_repr_bool_none.ci')
    with open(ci_path, encoding='utf8', errors='replace') as fh:
        ci = fh.read()
    assert re.search(r'mojo_repr_list_kinds \(', ci), \
        'self-hosted .ci does not route any container through mojo_repr_list_kinds'


PINS = [test_helper_sets_row_and_both_word_marks, test_list_side_writers_use_the_helper,
        test_comprehension_append_uses_the_helper]


def main() -> int:
    if '--pins' in sys.argv:
        tests = PINS
    else:
        tests = PINS + [test_selfhost_probe_identical]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except Exception as e:  # any error is a failure of that test, not a stop of the run
            failed += 1
            print(f'FAIL {t.__name__}: {type(e).__name__}: {e}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())

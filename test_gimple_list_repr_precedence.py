#!/usr/bin/env python3
"""A list's RECORDED slot kinds beat a static nested-element guess.

`mojo/backend_gimple/emit_infra.py::_list_repr_fn` chooses the runtime helper
that prints a `MojoList *`. Its nested-element branches read
`_elem_types`/`_nested_elem_types` — guesses recorded when a literal was built
— while `_word_has_slot_kinds` says the value carries the per-slot kinds this
compile recorded (`gen._word_mark_slot_kinds`). A mutated list outgrows the
literal's guess:

    nums = [1, 2]
    nums += [3]
    nums.append([])
    print(nums)

leaves `_elem_types['nums'] == 'MojoList *'` and
`_nested_elem_types['nums'] == 'int64_t'` from the literal, so the nested
`mojo_repr_list_intlists` branch used to claim the value and the appended `[]`
printed its address; the reference routes it through `mojo_repr_list_kinds`,
which reads the recorded kinds (falling back to the int accessor for a slot
the kinds string does not cover).

Run:  python3 test_gimple_list_repr_precedence.py
"""
import ast
import os
import re
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gimple_codegen as G
from gimple_codegen import compile_to_gimple
from mojo.backend_gimple import emit_infra

CORPUS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      'tools', 'pydiff_corpus', 'containers',
                      '07_list_append_extend.py')
STRINGS20 = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         'tools', 'pydiff_corpus', 'strings',
                         '20_tuple_repr.py')


def _gen(rav, elem, nested, have_kinds):
    """A gen carrying just the metadata `_list_repr_fn` reads."""
    return types.SimpleNamespace(
        _struct_slot_kinds={},
        _elem_types=({rav: elem} if elem is not None else {}),
        _nested_elem_types=({rav: nested} if nested is not None else {}),
        _tuple_slot_types={},
        _word_has_slot_kinds=lambda name: have_kinds and name == rav,
        _word_is_runtime_kinded=lambda name: False,
    )


def test_recorded_kinds_beat_nested_elem_guess():
    """(a) The recorded kinds win over the literal's `int64_t` nested guess.

    This is the case that is RED on the unfixed tree: with `_elem_types`
    saying the elements are `MojoList *`, the nested-intlists branch answered
    `mojo_repr_list_intlists` before the kinds were consulted.
    """
    for elem in ('MojoList *', 'int64_t'):
        gen = _gen('xs', elem, 'int64_t', have_kinds=True)
        got = emit_infra._list_repr_fn(gen, 'xs')
        assert got == 'mojo_repr_list_kinds', (
            f"(a) elem={elem!r}: recorded slot kinds lost to the nested guess "
            f"({got})")


def test_static_nested_branch_survives_without_kinds():
    """(b) With no recorded kinds the static branch is the only information
    there is, so the nested-intlists answer must still be produced."""
    gen = _gen('xs', 'MojoList *', 'int64_t', have_kinds=False)
    assert emit_infra._list_repr_fn(gen, 'xs') == 'mojo_repr_list_intlists', (
        "(b) the static nested-element branch no longer works without kinds")


class _TruthyMiss(dict):
    """A dict whose `.get()` miss answers a TRUTHY non-`Type` object.

    This is what the compiled compiler's untyped `.get()` does: a miss is the
    shared boxed-None word, not a falsey `None`. A reader that trusts the
    `.get()` result then treats an absent entry as a recorded value.
    """

    MISS = object()

    def get(self, key, default=None):
        if key in self:
            return dict.__getitem__(self, key)
        return _TruthyMiss.MISS


def test_absent_nested_key_is_not_a_value():
    """(c) An absent `_nested_elem_types` key must not select any nested/
    per-slot helper, even when the table's `.get()` answers a truthy miss."""
    gen = types.SimpleNamespace(
        _struct_slot_kinds={},
        _elem_types=_TruthyMiss(),
        _nested_elem_types=_TruthyMiss(),
        _tuple_slot_types={},
        _word_has_slot_kinds=lambda name: False,
        _word_is_runtime_kinded=lambda name: False,
    )
    got = emit_infra._list_repr_fn(gen, 'xs')
    assert got not in ('mojo_repr_list_pairs', 'mojo_repr_list_pairs_d',
                       'mojo_repr_list_pairs_s', 'mojo_repr_list_intlists',
                       'mojo_repr_list_slotkinds'), (
        f"(c) an absent key selected a nested/per-slot helper ({got})")
    assert got == '_mojo_repr_list', f"(c) unexpected fallback {got}"


def test_reference_routes_last_print_through_kinds():
    """(d) The reference still answers `mojo_repr_list_kinds` for the LAST
    `print(nums)` in the measured program (the precedence is pinned on the
    reference path, not only on a hand-built gen)."""
    src = open(CORPUS).read()
    c_src = compile_to_gimple(src, do_imports=False, filename=CORPUS)
    assert re.search(r'mojo_repr_list_kinds \(nums, ', c_src), (
        "(d) the last print(nums) is not routed through mojo_repr_list_kinds")
    # The earlier print is still the uniform int helper: `nums += [3]` keeps
    # the list uniform and does not record kinds on the value.
    assert re.search(r'mojo_repr_list_ints \(nums\)', c_src), (
        "(d) the pre-append print(nums) lost its uniform int helper")



def _tuple_repr_temp(src):
    """Compile `print(repr(<tuple literal>))` and return (c_text, gen, temp):
    `temp` is the MojoList temp the reference's repr call names."""
    c_src, gen = G._run_pipeline(src, do_imports=False, filename='', auto_gpu=False)
    names = re.findall(r'mojo_repr_list_kinds \((\w+), ', c_src)
    assert len(names) == 1, f"expected one mojo_repr_list_kinds call, got {names}"
    return c_src, gen, names[0]


def test_tuple_none_literal_carries_runtime_kinded_mark():
    """(e) A tuple literal spelling out `None` is marked runtime-kinded on the
    reference path, so the self-hosted compiler (whose `_RuntimeKinded`
    isinstance answers False) still reaches the kinds branch through
    `_word_is_runtime_kinded` — the tuple twin of the list fix in
    emit_resolve.py. Before the fix the tuple temp carried only the
    slot-kinds row, so this was False."""
    _c, gen, t = _tuple_repr_temp('print(repr((None,)))\n')
    assert gen._word_is_runtime_kinded(t), (
        f"(e) tuple (None,) temp {t} is not runtime-kinded; the compiled "
        "compiler would fall through to _mojo_repr_list")


def test_tuple_none_literal_routes_to_kinds_helper_without_isinstance():
    """(f) With the `_RuntimeKinded` isinstance answering False (the compiled
    path), `_list_repr_fn` still picks `mojo_repr_list_kinds` for `(None,)`."""
    _c, gen, t = _tuple_repr_temp('print(repr((None,)))\n')
    blind = types.SimpleNamespace(
        _struct_slot_kinds={},
        _elem_types={},
        _nested_elem_types={},
        _tuple_slot_types={},
        _word_has_slot_kinds=gen._word_has_slot_kinds,
        _word_is_runtime_kinded=gen._word_is_runtime_kinded,
    )
    got = emit_infra._list_repr_fn(blind, t)
    assert got == 'mojo_repr_list_kinds', (
        f"(f) (None,) routes to {got} once the isinstance tag is gone")


def test_returned_tuple_none_routes_to_kinds():
    """(g) A tuple RETURNED from a function and printed through `repr()` in
    the caller routes through `mojo_repr_list_kinds`, not `_mojo_repr_list`.

    The callee's `return (None,)` marks the function runtime-kinded
    (`gen._return_runtime_kinded`), and the call site marks its result. Two
    things lost that mark before the fix: a tuple-annotated function returns
    the erased `int64_t` word, so the `is_list(ret_type)` gate on the caller's
    per-slot-kinds reads never fired; and `repr()` lowers the word through a
    `MojoList *` cast temp, which carried none of the marks, so
    `_list_repr_fn` could not see the kinds and fell back to the generic
    walker the self-hosted compiler also takes.
    """
    _c, gen, t = _tuple_repr_temp(
        'def f() -> tuple:\n    return (None,)\nprint(repr(f()))\n')
    blind = types.SimpleNamespace(
        _struct_slot_kinds={},
        _elem_types={},
        _nested_elem_types={},
        _tuple_slot_types={},
        _word_has_slot_kinds=gen._word_has_slot_kinds,
        _word_is_runtime_kinded=gen._word_is_runtime_kinded,
    )
    got = emit_infra._list_repr_fn(blind, t)
    assert got == 'mojo_repr_list_kinds', (
        f"(g) returned (None,) routes to {got}, not mojo_repr_list_kinds")


def _gimple_main_body(c_src):
    """The C the codegen emitted for the module's mojo `main` (renamed
    `_gimple_main`), brace-balanced, or None if there is no main."""
    m = re.search(r'\b_gimple_main\s*\([^)]*\)\s*\{', c_src)
    if not m:
        return None
    depth = 0
    for i in range(m.end() - 1, len(c_src)):
        ch = c_src[i]
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return c_src[m.end() - 1:i + 1]
    return None


def _list_repr_calls_by_source_line(body):
    """Map corpus source line -> the list/tuple-repr helper(s) that line's
    print calls, read off the emitted C. The codegen emits a `#line N`
    directive before every statement, so each repr call site is attributed
    to the source line of the last directive before it. This is the
    print -> call-site mapping the emitted C records (the bug doc's first
    step), read rather than counted; the lines run in print order."""
    marks = [(m.start(), int(m.group(1)))
             for m in re.finditer(r'#line\s+(\d+)', body)]
    by_line = {}
    for cm in re.finditer(r'\b(\w*mojo_repr_list\w*)\s*\(', body):
        ln = None
        for mpos, mln in marks:
            if mpos < cm.start():
                ln = mln
            else:
                break
        if ln is not None:
            by_line.setdefault(ln, []).append(cm.group(1))
    return by_line


def test_strings20_tuple_reprs_route_to_kinds():
    """(h) Corpus-level routing pin on `strings/20_tuple_repr.py`: the three
    `repr`/`str` call sites the tuple-kinded fixes address —
    `repr((None,))`, `str(make_pair(3, "x"))` and `repr((True, 2.5))` —
    route through `mojo_repr_list_kinds` in `main`'s emitted C, not the
    generic `_mojo_repr_list` walker.

    (e)-(g) pin the same routing on synthetic programs; this pins it on the
    corpus file through the real compile. Each call site is found by the
    source line its print emits under (the codegen's per-statement `#line`
    directive) — the print -> call-site mapping read off the emitted C, in
    print order — so the case states which print it is checking. RED if any
    of the three routes through `_mojo_repr_list` (or anything but the
    kinds helper)."""
    src = open(STRINGS20).read()
    c_src, _gen = G._run_pipeline(src, do_imports=False, filename='',
                                  auto_gpu=False)
    body = _gimple_main_body(c_src)
    assert body is not None, "(h) no _gimple_main in the emitted C"
    by_line = _list_repr_calls_by_source_line(body)
    for text in ('print(repr((None,)))',
                 'print(str(make_pair(3, "x")))',
                 'print(repr((True, 2.5)))'):
        lineno = next((n for n, line in enumerate(src.splitlines(), 1)
                       if line.strip() == text), None)
        assert lineno is not None, f"(h) corpus line for {text!r} not found"
        calls = by_line.get(lineno, [])
        assert len(calls) == 1, (
            f"(h) {text} (corpus line {lineno}): expected exactly one "
            f"list-repr call site, got {calls}")
        assert calls[0] == 'mojo_repr_list_kinds', (
            f"(h) {text} (corpus line {lineno}) routes to {calls[0]}, not "
            "mojo_repr_list_kinds")


STRINGS_CORPUS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              'tools', 'pydiff_corpus', 'strings')
NONE_BOOL_CORPUS = ('17_str_repr_bool_none.py', '19_repr_containers.py',
                    '20_tuple_repr.py')


def _holds_none_or_bool(node):
    """True if a list/tuple/dict display holds a `None` or `bool` literal
    anywhere in its (nested) elements."""
    if isinstance(node, ast.Constant):
        return node.value is None or isinstance(node.value, bool)
    if isinstance(node, (ast.List, ast.Tuple)):
        return any(_holds_none_or_bool(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return any(_holds_none_or_bool(e)
                   for e in list(node.keys) + list(node.values) if e is not None)
    return False


def _none_bool_container_prints(src):
    """Source lines of each `print(...)` in `main` whose argument, after
    unwrapping `str(...)`/`repr(...)`, is a LIST or TUPLE display holding
    `None` or `bool`. Dict displays are left out: a dict's repr is the
    per-TU `_mojo_repr_dict` helper, not a list helper, so the
    `mojo_repr_list_kinds` assertion cannot apply to it."""
    lines = []
    for fn in ast.parse(src).body:
        if not (isinstance(fn, ast.FunctionDef) and fn.name == 'main'):
            continue
        for node in ast.walk(fn):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == 'print' and len(node.args) == 1):
                continue
            arg = node.args[0]
            while (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name)
                   and arg.func.id in ('str', 'repr') and len(arg.args) == 1):
                arg = arg.args[0]
            if isinstance(arg, (ast.List, ast.Tuple)) and _holds_none_or_bool(arg):
                lines.append(node.lineno)
    return sorted(lines)


def _main_value_routes(c_src):
    """{source line: helper} for each VALUE printed in `_gimple_main`.

    The codegen tags each statement with a `#line N` marker, so the print's
    source line is the marker in force at its `mojo_print (<value>);`. The
    helper is the call that produced `<value>`. Separator prints (a string
    literal `_slit...`) are skipped. A line with more than one value print
    maps to a list, and the caller treats that as ambiguous."""
    m = re.search(r'^int64_t _gimple_main \(void\)\n\{\n(.*?)^\}',
                  c_src, re.S | re.M)
    assert m, "no _gimple_main in the emitted C"
    producer, routes, cur = {}, {}, None
    for raw in m.group(1).splitlines():
        line = raw.strip()
        mark = re.match(r'#line (\d+)$', line)
        if mark:
            cur = int(mark.group(1))
            continue
        assign = re.match(r'(_t\d+) = (.*);$', line)
        if assign:
            producer[assign.group(1)] = assign.group(2)
        pr = re.match(r'mojo_print \((\w+)\);$', line)
        if pr and not producer.get(pr.group(1), '_slit').startswith('_slit'):
            routes.setdefault(cur, []).append(producer[pr.group(1)])
    return routes


def _wrong_routes(c_src, want_lines):
    """[(line, detail)] for each container print in `want_lines` whose value
    is not produced by `mojo_repr_list_kinds (`."""
    routes = _main_value_routes(c_src)
    bad = []
    for line in want_lines:
        calls = routes.get(line, [])
        if len(calls) != 1:
            bad.append((line, f"{len(calls)} value prints on this line"))
        elif not calls[0].startswith('mojo_repr_list_kinds ('):
            bad.append((line, calls[0]))
    return bad


def test_corpus_none_bool_containers_route_to_kinds():
    """(i) Every list/tuple `print`/`str`/`repr` in `main` of the three
    none/bool corpus programs (strings/17, 19, 20) whose container holds a
    `None` or `bool` routes through `mojo_repr_list_kinds`, not
    `_mojo_repr_list`. The routing is read from the emitted C of the
    reference path. Also a negative control: a planted wrong route is
    reported, so a green run means the check can see a red one."""
    total = 0
    for name in NONE_BOOL_CORPUS:
        path = os.path.join(STRINGS_CORPUS, name)
        src = open(path).read()
        c_src, _gen = G._run_pipeline(src, do_imports=False, filename='',
                                      auto_gpu=False)
        want = _none_bool_container_prints(src)
        assert want, f"(i) {name}: no none/bool container print found in main"
        total += len(want)
        bad = _wrong_routes(c_src, want)
        assert not bad, (
            f"(i) {name}: container print(s) not routed through "
            f"mojo_repr_list_kinds: " + "; ".join(
                f"line {ln} ({d})" for ln, d in bad))
    planted = ('int64_t _gimple_main (void)\n{\n#line 4\n'
               '  _t1 = _mojo_repr_list (_t0);\n  mojo_print (_t1);\n}\n')
    assert _wrong_routes(planted, [4]), (
        "(i) negative control: a planted _mojo_repr_list route was not reported")
    assert total >= 4, f"(i) only {total} container prints scanned"


if __name__ == '__main__':
    test_recorded_kinds_beat_nested_elem_guess()
    test_static_nested_branch_survives_without_kinds()
    test_absent_nested_key_is_not_a_value()
    test_reference_routes_last_print_through_kinds()
    test_tuple_none_literal_carries_runtime_kinded_mark()
    test_tuple_none_literal_routes_to_kinds_helper_without_isinstance()
    test_returned_tuple_none_routes_to_kinds()
    test_strings20_tuple_reprs_route_to_kinds()
    test_corpus_none_bool_containers_route_to_kinds()
    print("PASS: list repr precedence")

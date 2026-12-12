#!/usr/bin/env python3
"""Pin the four C++ `re` container casts fixed for the `no-new-casts` gate.

Commit ed87ab9ba1 added four literal container casts to
`mojo/backend_gimple/cpp_core.py`'s run-time `re` lowering:

  * two `(MojoDict *)0` typed NULLs (the `mojo_re_call` keyword slot), in
    `_cpp_re_dynamic_call_ex` and in `_cpp_re_module_call_ex`'s
    findall/finditer arm;
  * two `(MojoBytes *)(intptr_t)(...)` operand casts (pattern and subject),
    in `_cpp_re_module_call_ex`.

The suite job `no-new-casts` (`test_no_new_container_casts.py`) is a
grow-only GLOBAL text scan: it failed at 26 casts against a baseline of 22
and passes again at 22 after commit 09604f81d routed these sites through
the `emit_resolve` helpers (`gen._container_null` /
`gen._cpp_container_cast_prefix`), reached via the `GimpleGen` delegates.
That scan is the gate, but on its own it cannot see two regressions at
these particular sites:

  * a wrong helper argument -- `container_null('MojoList')`, or
    `cpp_container_cast_prefix('MojoBytes', False)` dropping the
    `(intptr_t)` -- spells no literal at all, so the scan stays green
    while the emitted C++ changes. The bytes pattern/subject arms are
    exactly the ones no `cpp_generator_re_*` case in
    `test_gimple_generator_runner.py` reaches (every such case is `str`);
  * a literal reintroduced here together with a baseline bump (or a cast
    removed elsewhere) leaves the global count unchanged.

So this test pins the four sites directly, through a stub generator whose
delegates ARE the real `emit_resolve` helpers, recording every call:

  * the recorded delegate calls must be exactly
    `[('null', 'MojoDict')]` / `[('prefix', 'MojoBytes', True)]` as the
    case requires -- on the pre-fix code these lists are empty (the
    literals never call a delegate), which is what makes this test fail
    without the fix even though the emitted text is unchanged;
  * the emitted text must be byte-identical to the pre-fix literals, e.g.
    `(MojoBytes *)(intptr_t)(pat)` and `(MojoDict *)0`.

    python3 test_no_new_casts_cpp_re_sites.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fire_compiler as N
from mojo.backend_gimple import cpp_core as C
from mojo.backend_gimple import emit_resolve as R


class _StubGen:
    """Just enough generator for the two `_cpp_re_*_call_ex` functions.

    The container-cast delegates forward to the REAL emit_resolve helpers
    (so the emitted text is the production text, not a stub's invention)
    and record their arguments.
    """

    def __init__(self, declared):
        self._cpp_declared = dict(declared)
        self._cpp_early_global_names = set()
        self.struct_field_types = {}
        self.calls = []

    def _cpp_expr(self, node):
        return node.name if isinstance(node, N.IdentExpr) else repr(node)

    def _container_null(self, kind):
        self.calls.append(('null', kind))
        return R.container_null(kind)

    def _cpp_container_cast_prefix(self, kind, via_intptr):
        self.calls.append(('prefix', kind, via_intptr))
        return R.cpp_container_cast_prefix(kind, via_intptr)


def _member_call(obj_name, member, arg_names):
    return N.CallExpr(
        func=N.MemberExpr(obj=N.IdentExpr(name=obj_name), member=member),
        args=[N.IdentExpr(name=a) for a in arg_names],
        kwargs={})


# (label, lowering function, declared types, call, want text, want calls)
CASES = [
    ('dynamic pat.search(subj): mojo_re_call keyword NULL',
     C._cpp_re_dynamic_call_ex,
     {'pat': 'int64_t', 'subj': 'char *'},
     lambda: _member_call('pat', 'search', ['subj']),
     '[&]() -> int64_t { MojoList *_re_args = mojo_list_new(); '
     'mojo_list_append_int(_re_args, (int64_t)(intptr_t)(subj)); '
     'return mojo_re_call((int64_t)(intptr_t)(pat), "search", _re_args, '
     '(MojoDict *)0); }()',
     [('null', 'MojoDict')]),

    ('module re.compile(bytes pattern)',
     C._cpp_re_module_call_ex,
     {'pat': 'MojoBytes *'},
     lambda: _member_call('re', 'compile', ['pat']),
     'mojo_re_compile_bytes((MojoBytes *)(intptr_t)(pat), 0)',
     [('prefix', 'MojoBytes', True)]),

    ('module re.search(bytes pattern, bytes subject)',
     C._cpp_re_module_call_ex,
     {'pat': 'MojoBytes *', 'subj': 'MojoBytes *'},
     lambda: _member_call('re', 'search', ['pat', 'subj']),
     'mojo_re_exec_bytes(mojo_re_compile_bytes('
     '(MojoBytes *)(intptr_t)(pat), 0), '
     '(MojoBytes *)(intptr_t)(subj), 0, -1, 1)',
     [('prefix', 'MojoBytes', True), ('prefix', 'MojoBytes', True)]),

    ('module re.findall(bytes pattern, bytes subject): keyword NULL',
     C._cpp_re_module_call_ex,
     {'pat': 'MojoBytes *', 'subj': 'MojoBytes *'},
     lambda: _member_call('re', 'findall', ['pat', 'subj']),
     '[&]() -> MojoList * { '
     'int64_t _re_h = mojo_re_compile_bytes((MojoBytes *)(intptr_t)(pat), 0); '
     'MojoList *_re_args = mojo_list_new(); '
     'mojo_list_append_int(_re_args, (int64_t)(intptr_t)(subj)); '
     'return (MojoList *)(intptr_t)(mojo_re_call(_re_h, "findall", '
     '_re_args, (MojoDict *)0)); }()',
     [('prefix', 'MojoBytes', True), ('null', 'MojoDict')]),
]


def main() -> int:
    failures = []
    for label, fn, declared, make_call, want_text, want_calls in CASES:
        gen = _StubGen(declared)
        try:
            got_text = fn(gen, make_call()).show()
        except Exception as exc:  # a crash here is a failure, not a traceback
            failures.append(f'{label}: raised {exc!r}')
            continue
        if got_text != want_text:
            failures.append(f'{label}: emitted text differs\n'
                            f'  got:  {got_text!r}\n'
                            f'  want: {want_text!r}')
        if gen.calls != want_calls:
            failures.append(f'{label}: container-cast delegate calls '
                            f'differ\n  got:  {gen.calls!r}\n'
                            f'  want: {want_calls!r} (empty means the '
                            f'cast is spelled as a literal again)')
    if failures:
        print(f'Results: 0 passed, 1 failed')
        for failure in failures:
            print(f'✗ {failure}')
        return 1
    print(f'Results: 1 passed, 0 failed')
    print(f'✓ {len(CASES)} cpp_core re cast site(s) go through the '
          f'emit_resolve delegates with the pre-fix emitted text')
    return 0


if __name__ == '__main__':
    sys.exit(main())

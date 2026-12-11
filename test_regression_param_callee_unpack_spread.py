"""Pin: a pure `*` / `**` spread through a callable-valued PARAMETER is packed by
`_cpp_dyn_call_expr`, not lowered as a container copy by `_cpp_try_unpack_call`.

Origin: bug-CODEGEN_star_kwargs_call_through_a_polymorphic_parameter_callee
(doc deleted 2026-10-28). This test was originally written against a
parameter-callee branch in `_cpp_try_unpack_call` that commit 307bacb04 removed
on purpose: a call through a callable-valued parameter (a bare word) is owned by
`_cpp_dyn_call_expr`, which packs the spread into the runtime's `*`/`**`
containers and dispatches through `mojo_dyn_call`. The old pin still asserted
the removed branch and sat red and unregistered; it is rewritten here against the
mechanism that actually lowers the shape. `test_await_callable_param.py` runs the
same shape end to end (executable + CPython comparison); this file pins the
lowering decision itself, cheaply, without a C++ build.
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

from mojo.backend_gimple import cpp_core
import mojo.middle.types as gimple_ctypes


class FakeCall:
    pass


class FakeGen:
    # `f` is a word (callable-valued) PARAMETER of the unit: the param axis.
    # The spread sources are declared containers, as the real unit records them.
    _cpp_declared = {'f': 'int64_t', 'nums': 'MojoList *', 'kw': 'MojoDict *'}
    _cpp_param_names = {'f'}
    func_param_types = {'f': gimple_ctypes._CPP_CALLABLE_CTYPE_STAR_KW}
    _cpp_kw_param_renames = {}
    _cpp_early_global_names = frozenset()

    def _cpp_expr(self, node):
        return node.name if hasattr(node, 'name') else str(node)

    def _cpp_word_container_operator(self, kind, _is_const):
        return ''

    def _cpp_note_str_literal(self, *_a):
        pass


def _lowered_text(node, out, seen=None):
    """Every C text fragment of a lowered expression tree, in order."""
    seen = set() if seen is None else seen
    if id(node) in seen:
        return out
    seen.add(id(node))
    if isinstance(node, str):
        out.append(node)
    elif isinstance(node, (list, tuple)):
        for x in node:
            _lowered_text(x, out, seen)
    elif hasattr(node, '__dict__'):
        for v in vars(node).values():
            _lowered_text(v, out, seen)
    return out


def _call(args, kwargs=None):
    e = FakeCall()
    e.func = gimple_ctypes.IdentExpr(name='f')
    e.args = args
    e.kwargs = kwargs or {}
    e.kw = {}
    return e


gen = FakeGen()

# 1. The container-copy lowering refuses a parameter callee: that shape belongs
#    to `_cpp_dyn_call_expr`, and returning None here keeps it single-owner.
star = _call([gimple_ctypes.UnaryOp(op='*', operand=gimple_ctypes.IdentExpr(name='nums'))])
assert cpp_core._cpp_try_unpack_call(gen, star) is None, \
    "_cpp_try_unpack_call lowered a parameter-callee spread; _cpp_dyn_call_expr owns it"

# 2. `f(*nums)` through the parameter packs the positional spread at run time
#    and dispatches through mojo_dyn_call.
dyn = cpp_core._cpp_dyn_call_expr(gen, star)
assert dyn is not None, "_cpp_dyn_call_expr refused a spread through a callable-valued parameter"
text = ' '.join(_lowered_text(dyn, []))
assert 'mojo_args_extend_word(_a, (int64_t)(intptr_t)(nums));' in text, text
assert 'mojo_dyn_call((int64_t)(intptr_t)(f), _a, _k)' in text, text

# 3. `f(**kw)` through the same parameter merges the keyword spread.
kw = _call([gimple_ctypes.UnaryOp(op='**', operand=gimple_ctypes.IdentExpr(name='kw'))])
dyn_kw = cpp_core._cpp_dyn_call_expr(gen, kw)
assert dyn_kw is not None, "_cpp_dyn_call_expr refused a ** spread through a callable-valued parameter"
text_kw = ' '.join(_lowered_text(dyn_kw, []))
assert 'mojo_kwargs_merge_word(_k, (int64_t)(intptr_t)(kw));' in text_kw, text_kw
assert 'mojo_dyn_call((int64_t)(intptr_t)(f), _a, _k)' in text_kw, text_kw

print("PINNING TEST PASS: parameter-callee spreads are packed by _cpp_dyn_call_expr "
      "(* -> mojo_args_extend_word, ** -> mojo_kwargs_merge_word)")

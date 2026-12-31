# Moved from gimple_gen_coro.py — shared middle-end (async/generator
# desugar). register()/emit_c still emit C and touch GimpleGen; they
# remain here because they close over many shared helpers. Future:
# split to mojo/backend_gimple/coro_emit.py once the GimpleGen API
# for registration is isolated.
"""gimple_gen_coro.py -- Layer 1 of the A3 stack-switch coroutine codegen
(doc/COROUTINE.html §5.4).

An AST pre-pass, run in gimple_codegen._run_pipeline right after
ast_rewriter.rewrite. This is the DEFAULT generator/async backend as of
doc/COROUTINE.html §5.5 (the cutover) -- MOJO_CORO=cpp opts back into the
old gimple_cpp_*.py C++20-coroutine emitter for one release as a
differential oracle; MOJO_CORO=stackswitch (or simply unset) selects this
path. For each eligible top-level generator FunctionDef `g` it:

  * replaces `g` in the module statement list with `__mgco_<g>_body`, a
    plain (non-generator) FunctionDef whose body is g's body with only
    these rewrites -- so the ORDINARY broad codegen lowers it, which is
    the whole point:
        yield e            -> __mojo_coro_yield_i(__c, e)      (expr; value = send)
        return e           -> __mojo_gen_set_return(__c, e); return
        return             -> return
        <param p_i>        -> `var p_i = __mojo_gen_arg(__c, i)` prologue
  * records metadata so register() can populate gen._generator_api[g] and
    emit the 4 tiny C trampolines (<base>_start/_resume/_value/_destroy)
    that the ordinary for/next/yield-from consumers already know how to
    call.

Anything not eligible is left untouched and falls through to the existing
gimple_cpp_* C++20-coroutine path -- incremental cutover.
"""
from __future__ import annotations
import dataclasses

import os

import fire_compiler as N
from fire_compiler import _ast_field_names, for_target_names, for_target_is_tuple, method_receiver_kind, _as_set, _as_list, _as_ident_node, _as_member_node


def _cm_as_str(x) -> str:
    """Same-module `str`-view helper (see gimple_gen_calls' `_ggc_as_str`).

    The imported `N._as_str(...)` alias call minted a PER-CALL-SITE hash
    suffix for its argument type (`fire_compiler__as_str_d719e0`) instead of
    resolving to fire_compiler.py's one real `_as_str_9f63a2` definition, so
    the generated C had an implicit declaration and a pointer-from-int
    assignment. A SAME-MODULE `-> str` function resolves."""
    return x
# `_is_asyncio_sleep_call`/`_is_asyncio_sock_recv_call` used to be defined
# a second time here, byte-for-byte the same structural check as gimple_
# exprtypes.py's own (the cpp-path's identical `asyncio.sleep`/`sock_recv`
# call-shape recognizers) -- two top-level functions in two different
# `.py` siblings sharing the exact same bare name collided under a single
# self-hosted whole-program compile (fire.py compiling its own source):
# both got attributed to whichever module's `_compile_imported_module`
# pass reached the shared-by-bare-name `_imported_func_home` entry FIRST,
# so both ended up mangled to the SAME C symbol -- a GCC "redefinition"
# error invisible to every other test (they never inline the whole
# self-hosting closure the way `make check-selfhost`/`make bootstrap` do).
# Reusing gimple_exprtypes.py's copy (its own is slightly stricter --
# rejects a kwarg-form call, which this module's own args[0]-indexing
# `_await_drive_stmts` needs anyway) fixes the collision at the root
# instead of just renaming around it, per this project's own "consolidate
# duplicates" convention.
from mojo.middle.exprtypes import _is_asyncio_sleep_call, _is_asyncio_sock_recv_call, _walk_ast_invalidate, _gmi_nested_struct_defs
import mojo.middle.types as gimple_ctypes
import mojo.middle.exprtypes as gimple_exprtypes
from mojo.middle.loops_shared import _single_loop_target_name
from mojo.middle.exprtypes import module_qualifier
# `module_qualifier` is a module-level name here (the import above binds it), so
# `coro.module_qualifier` already exists as an attribute. It used to be attached
# again through `sys.modules[__name__]`, which the compiled compiler has no
# `modules` attribute for: every compile in the self-hosted binary died with
# `AttributeError: modules` before emitting anything.
from mojo.middle.literal_bindings import binding_index, scope_index, scoped_calls, unique_literal_value
_ENV = 'MOJO_CORO'
_MODE = 'stackswitch'
_OLD_MODE = 'cpp'

ARG_SHIM     = '__mojo_gen_arg'
SETRET_SHIM  = '__mojo_gen_set_return'
# The async result slot's typed channel (see `_async_result_kind`). Every
# async `return` writes through the setter for its unit's kind, and the
# awaiting side reads back through the matching reader. 'i' and 'b' ride the
# plain int64_t box; 'd' and 'p' bit-cast through it, so the awaiter gets the
# value the callee returned rather than its truncated integer.
_ASYNC_SETRET_SHIM = {'i': SETRET_SHIM, 'b': SETRET_SHIM,
                      'd': '__mojo_gen_set_return_d', 'p': '__mojo_gen_set_return_p',
                      'tuple': '__mojo_gen_set_return_p', 'dict': '__mojo_gen_set_return_p',
                      'list': '__mojo_gen_set_return_p'}
_ASYNC_BITS_SHIM = {'b': '__mojo_bits_b', 'd': '__mojo_bits_d', 'p': '__mojo_bits_p',
                    'tuple': '__mojo_bits_p', 'dict': '__mojo_bits_p',
                    'list': '__mojo_bits_p'}
# The value-slot lattice. 'b' is NOT redundant with 'i': the slot's C type IS
# the type the consumer's loop target / tuple slot / `next()` result is
# declared with, and `print` dispatches on it (`emit_infra`'s `_Bool` branch
# calls `mojo_repr_bool`). A `yield True` therefore has to land in a `_Bool`
# slot or Python's `True` is rendered `1` -- with a CORRECT 0/1 in a
# CORRECTLY-typed int64_t, so every consistency check in the pipeline passes
# and only the printed text is wrong. The C++20 escape-hatch path already
# had this (`exprtypes._infer_simple_expr_ctype` returns `_Bool` for a
# `BoolLiteral`, `MOJO_CORO=cpp` prints `True`); this lattice was the
# divergent copy, so 'b' exists to make the two agree rather than because
# the ABI needed a fifth channel -- it does not: see `_yield_shim`, a `_Bool`
# is already a lossless int64_t 0/1 on the wire, exactly like 'i'.
_KIND_CTYPE  = {'w': 'int64_t', 'i': 'int64_t', 'b': '_Bool', 'p': 'char *', 'd': 'double',
                'tuple': 'MojoList *', 'dict': 'MojoDict *', 'list': 'MojoList *'}


def _yield_shim(kind: str) -> str:
    # int/bool/pointer all go through an int64_t-box yield -- _emit_call
    # coerces a char*/pointer arg to int64_t via the registered param types
    # (see `func_param_types` in lower()), and a `_Bool` promotes to its own
    # 0/1 losslessly. A string's box word IS its pointer bits, so the `_p`
    # shim takes the same int64_t as `_i`: a generator's String local is
    # declared int64_t (it is read back from `__mojo_gen_arg`), and a
    # `void *` parameter there is an int->pointer conversion GIMPLE rejects.
    # Only a genuine double needs the bitcast variant.
    if kind == 'd':
        return '__mojo_coro_yield_d'
    if kind == 'p':
        return '__mojo_coro_yield_p'
    return '__mojo_coro_yield_i'


def enabled() -> bool:
    # §5.5 cutover: stack-switch is now the DEFAULT (unset, or explicitly
    # MOJO_CORO=stackswitch) -- MOJO_CORO=cpp is the escape hatch back to
    # the old gimple_cpp_*.py C++20-coroutine emitter, kept live for one
    # release as a differential oracle (doc/COROUTINE.html §5.5/§5.6).
    return os.environ.get(_ENV, _MODE) != _OLD_MODE


class pinned:
    """Select the coroutine backend (`'cpp'` or `'stackswitch'`) for the
    duration of one `with` block, then restore whatever `MOJO_CORO` was before.

    `enabled()` reads the env var at each compile, so a test that needs one
    backend must say so around its own compile calls. A module-level
    `os.environ[...] = ...` is process-wide: whichever test file is imported
    last wins for every other file sharing the process. Scoped, it can't
    leak into anything else.

    A class rather than a `@contextlib.contextmanager` generator: this module
    is compiled by the compiler itself (`test_selfhost.py::coro_module_compiles_to_c`),
    and the compiled path refuses a generator function with no coroutine
    companion. The enter/restore behaviour is identical."""

    def __init__(self, mode: str):
        if mode not in (_OLD_MODE, _MODE):
            raise ValueError(f"unknown coroutine backend {mode!r}")
        self._mode = mode
        self._prev = None

    def __enter__(self):
        self._prev = os.environ.get(_ENV)
        os.environ[_ENV] = self._mode
        return None

    def __exit__(self, exc_type, exc, tb):
        if self._prev is None:
            os.environ.pop(_ENV, None)
        else:
            os.environ[_ENV] = self._prev
        return False


# ── eligibility ─────────────────────────────────────────────────────────

def _walk(node, stop_at_defs=False):
    """Return node and every AST descendant (attributes + list attributes),
    as a list, in the same pre-order sequence a recursive `yield`/`yield
    from` walk would produce.

    `stop_at_defs=True` walks one SCOPE: a nested `FunctionDef` below `node`
    is returned (so a caller can recurse into it as its own scope) but its
    body is not descended into. `node` itself is always descended into.

    Deliberately NOT a generator (it used to be): a `yield`/`yield from`
    function compiles to a REAL stack-switching coroutine in this
    codegen, and this runtime's own docs (runtime/fire_runtime.h) already
    flag that "a coroutine body can't use setjmp/longjmp directly" — a
    `mojo_raise()` firing (from a try/except ELSEWHERE in this compiler's
    own pipeline) while this walk is mid-iteration can longjmp across
    that coroutine's own separate fiber stack — undefined behavior.
    Found and fixed via bugs/CODEGEN_noshim_dumpfull_preexisting_
    divergence.md: this exact function, compiled to `__mgco__walk_body`,
    was caught live in lldb suspended mid-yield at the moment a
    zip()-nested-tuple `ValueError` (meant to be caught locally by
    `_gen_stmt_ForStmt`'s try/except and fall back gracefully) instead
    escaped all the way to the module-level handler — only when this
    compiler self-hosted. See `gimple_gen_stmts._iter_ast`'s identical
    fix (same bug, sibling function) for the fuller writeup.

    None of this function's many call sites need laziness (each one -
    `for`/`sum(1 for ...)`/`any(... for ...)` - fully consumes the
    result), so building a real list up front with an explicit stack
    avoids the coroutine machinery entirely for this internal walk."""
    result = []
    stack = [node]
    while stack:
        cur = stack.pop()
        result.append(cur)
        if stop_at_defs and cur is not node and isinstance(cur, N.FunctionDef):
            continue
        fnames = _ast_field_names(cur)
        if not fnames:
            continue
        # Children go straight onto the stack, last field and last element first, so they still pop
        # (and visit their own full subtrees) in original left-to-right order. A per-node
        # `children` list plus its `reversed(...)` copy was two allocations per visited node, and
        # the self-hosted binary never frees them.
        for _fi in range(len(fnames) - 1, -1, -1):
            v = getattr(cur, fnames[_fi], None)
            if isinstance(v, list):
                for _xi in range(len(v) - 1, -1, -1):
                    x = v[_xi]
                    if hasattr(x, '__dict__'):
                        stack.append(x)
            elif hasattr(v, '__dict__'):
                stack.append(v)
    return result


_SCALARISH = {'Int', 'Int64', 'Int32', 'Bool', 'String', 'StringLiteral', '', None,
             'int', 'bool', 'str', 'float'}


_FLOAT_ANNS  = {'Float64', 'Float32', 'Float16', 'Float', 'float', 'Float64Literal'}
_STRING_ANNS = {'String', 'StringLiteral', 'StringSlice', 'str'}
# The spellings that SAY bool, for the moved-generator capture evidence in
# `_is_bool_capture` alone. This set does not change `_ann_kind`'s policy
# below (`bool` annotations stay kind 'i' there -- see the comment at
# `_INT_ANNS`): it answers a different question, which annotation the moved
# generator's leading capture parameter should carry so the backend's
# `_param_ctype` declares it `_Bool` and `print` renders True/False.
_BOOL_ANNS = {'Bool', 'bool'}
_INT_ANNS    = {'Int', 'Int64', 'Int32', 'Int16', 'Int8', 'UInt', 'UInt64', 'UInt32',
                'Bool', 'int', 'bool'}

# Builtins whose instances are SEQUENCES OF INTEGERS by definition, so a
# `('list', 'i')` env entry for one is a fact about the type rather than an
# inference about a value -- which is why it is safe where an inference would
# not be. Consulted by `_static_env`'s initializer branch, so
# `var b = bytes([10, 20, 30])` types `b` (and therefore a generator
# parameter it is passed to) as an int list. Without it that argument was an
# untypable call-site hole, i.e. a refusal under
# `_scan_callsite_param_kinds`' hole-is-a-conflict rule.
_BYTE_CONTAINERS = {'bytes', 'bytearray', 'memoryview'}

# `Bool`/`bool` annotations deliberately stay in `_INT_ANNS` above (== 'i')
# rather than joining the new 'b' kind, and that is the whole of
# `_ann_kind`'s bool policy — restated here because it is the one place a
# reader will look for it. An ANNOTATION is not proof of a canonical 0/1 at
# the point this module consumes the kind: `_outer_boxable_locals` feeds an
# annotated local's kind into the nested-async capture boxes, whose `i64`
# cell is documented (`_BOX_SHIMS`) as the one home for int-OR-bool, so
# reclassifying bool as 'b' there would silently DROP those captures rather
# than type them. A bool LITERAL is 0/1 by syntax, and that is what earns 'b'
# in `_literal_kind`/`_yield_kind`. Consequence, stated so it is not
# rediscovered as a bug: `def g(x: bool): yield x` still types its value
# slot 'i' and prints 1, exactly as before.

# The comparison operators whose result `_yield_kind` scores as the 'b' kind.
# `gimple_ctypes._CMP_OPS` minus 'and'/'or' -- see `_yield_kind`'s own comment
# for why those two are excluded (they yield an operand, not a bool).
_YIELD_CMP_OPS = gimple_ctypes._CMP_OPS - {'and', 'or'}

# Builtin scalar CONSTRUCTORS -> the kind of value they provably return. One
# table for both callers: `_argkind` (a call-site argument `g(int(x))` /
# `g(Bool(x))`) and `_yield_kind` (a yielded `yield int(x)`). They were two
# answers to the same question and had drifted -- the arg path knew `bool(x)`
# normalises to a 0/1, the yield path did not, so `g(bool(5))` printed `True`
# while `def g(x): yield bool(x)` printed `1`.
#
# DECISION (unannotated call-site params): `Bool(x)`/`bool(x)` score 'b', the
# SAME kind the `True` literal scores. They must agree or a generator called
# both `g(Bool(x))` and `g(True)` would register a spurious call-site CONFLICT
# (`_CALLSITE_PARAM_CONFLICTS`, and refuse), and one called only with
# `g(Bool(x))` would resolve its unannotated param to 'i' and print 1. The
# annotation spelling `x: bool` deliberately does NOT get this -- see
# `_ann_kind`.
_NUMERIC_CTORS = {'Float64': 'd', 'Float32': 'd', 'Float': 'd', 'float': 'd',
                  'Int': 'i', 'Int64': 'i', 'Int32': 'i', 'int': 'i',
                  'Bool': 'b', 'bool': 'b',
                  'String': 'p', 'StringSlice': 'p', 'str': 'p'}


_LIST_RET_KINDS: dict = {}


def _list_return_elem_kind(name: str):
    """Element kind of the list a same-module PLAIN function returns, when every
    `return` of it says so: `list(<tagged generator call>)` (directly, or through
    a handle bound once to the call), `fnmatch.filter(..)` (a list of path
    words), a one-element list display of a typed name; `[]` agrees with
    anything. None when any return is something else. Memoised per module
    (cleared with `_register_generator_defs`)."""
    if name in _LIST_RET_KINDS:
        return _LIST_RET_KINDS[name]
    _LIST_RET_KINDS[name] = None            # recursion guard
    fd = None
    for st in _MODULE_STMTS:
        if isinstance(st, N.FunctionDef) and st.name == name \
                and not getattr(st, 'is_generator', False) \
                and not getattr(st, 'is_async', False):
            fd = st
    if fd is None:
        return None
    handle_calls = {}
    for n in _walk(fd):
        if (isinstance(n, N.AssignStmt) and isinstance(n.target, N.IdentExpr)
                and isinstance(n.value, N.CallExpr) and isinstance(n.value.func, N.IdentExpr)
                and n.value.func.name in _GEN_DEFS):
            handle_calls.setdefault(n.target.name, []).append(n.value.func.name)
    kinds = set()
    for n in _walk(fd):
        if not isinstance(n, N.ReturnStmt) or n.value is None:
            continue
        v = n.value
        k = None
        if isinstance(v, N.ListExpr) and not v.elements:
            continue
        if (isinstance(v, N.CallExpr) and isinstance(v.func, N.IdentExpr)
                and v.func.name == 'list' and len(v.args) == 1):
            a = v.args[0]
            g = None
            if isinstance(a, N.CallExpr) and isinstance(a.func, N.IdentExpr) \
                    and a.func.name in _GEN_DEFS:
                g = a.func.name
            elif isinstance(a, N.IdentExpr) and len(handle_calls.get(a.name, [])) == 1:
                g = handle_calls[a.name][0]
            if g is not None:
                k = _GEN_VALUE_KINDS.get(g, (None, ''))[0]
                if k is None and g in _GEN_DEFS and g not in _GEN_RESOLVING:
                    k = _resolve_gen_kind(g)[0]
        elif (isinstance(v, N.CallExpr) and isinstance(v.func, N.MemberExpr)
                and v.func.member == 'filter' and isinstance(v.func.obj, N.IdentExpr)
                and v.func.obj.name == 'fnmatch'):
            k = 'w'
        elif (isinstance(v, N.CallExpr) and isinstance(v.func, N.IdentExpr)
                and v.func.name == '_glob1'):
            k = 'w'
        elif isinstance(v, N.ListExpr) and len(v.elements) == 1:
            k = _yield_kind(v.elements[0], _static_env(fd))
        if k is None:
            return None
        kinds.add(k)
    r = list(kinds)[0] if len(kinds) == 1 else None
    _LIST_RET_KINDS[name] = r
    return r


_PTR_RET_KINDS: dict = {}


def _pointer_return_kind(name: str):
    """'w' when a same-module plain function returns ONLY path words (every
    `return` is a 'p'/'w' kind: `return dirname or basename`, `return
    os.path.join(..)`), else None. Lib/glob.py's `_join`. Memoised per module."""
    if name in _PTR_RET_KINDS:
        return _PTR_RET_KINDS[name]
    _PTR_RET_KINDS[name] = None
    fd = None
    for st in _MODULE_STMTS:
        if isinstance(st, N.FunctionDef) and st.name == name \
                and not getattr(st, 'is_generator', False) \
                and not getattr(st, 'is_async', False):
            fd = st
    if fd is None:
        return None
    env = _static_env(fd)
    kinds = set()
    for n in _walk(fd):
        if isinstance(n, N.ReturnStmt) and n.value is not None:
            k = _yield_kind(n.value, env)
            if k not in ('p', 'w'):
                return None
            kinds.add(k)
    r = None
    if kinds:
        r = 'w' if 'w' in kinds or len(kinds) > 1 else 'p'
    _PTR_RET_KINDS[name] = r
    return r


_GEN_SLOT_KINDS: dict = {}


def _generator_slot_kinds(name: str):
    """The per-slot kinds of the tuples a same-module generator yields, as a list
    of env kind codes ('i' int, 'd' double, 'p' str, None unknown), or None when
    it yields no tuple or its tuple shapes disagree.

    A `for a, b in gen(...)` loop binds `a` and `b` from these (see the
    tuple-target branch of `_static_env`), so a string slot the loop reads is
    known to be a string when the loop body yields it on. Memoised per module,
    the same way `_pointer_return_kind` is; a recursive generator reads the
    unknown answer it set first, so the recursion stops there.
    """
    if name in _GEN_SLOT_KINDS:
        return _GEN_SLOT_KINDS[name]
    _GEN_SLOT_KINDS[name] = None
    fd = None
    for st in _MODULE_STMTS:
        if isinstance(st, N.FunctionDef) and st.name == name \
                and getattr(st, 'is_generator', False):
            fd = st
    if fd is None:
        return None
    env = _static_env(fd)
    slots = None
    for n in _walk(fd):
        if not (isinstance(n, N.YieldExpr) and isinstance(n.value, N.TupleExpr)):
            continue
        ks = [_yield_kind(e, env) for e in n.value.elements]
        if slots is None:
            slots = ks
        elif len(slots) == len(ks):
            slots = [a if a == b else None for a, b in zip(slots, ks)]
        else:
            slots = None
            break
    _GEN_SLOT_KINDS[name] = slots
    return slots


def _callee_return_kind(expr, env: dict | None = None) -> str | None:
    """Scalar kind of `expr`'s value when `expr` is a call to a BARE name whose
    return type this module knows: a lambda-bound local of the enclosing
    function (`env`'s `('callable', kind)` entry, see `_static_env`), a builtin
    scalar CONSTRUCTOR (`float(x)` -> 'd') or a same-module `def` that states
    one, by annotation (`_FUNC_RET_KIND`, fed by `_scan_func_ret_kinds`).

    One function for the three places that answer this question -- a yielded
    expression (`_yield_kind`), a call-site ARGUMENT (`_argkind`) and a local's
    INITIALIZER (`_static_env`) -- because they were three answers that had
    drifted: the initializer path knew neither, so `var v = compute()` bound
    `v` to no kind at all, and `g(v)` was then an untypable call site, i.e.
    (under `_scan_callsite_param_kinds`' hole rule) a refusal over a program
    whose every kind was in fact knowable. Only a BARE name is matched, so
    `x.float()` and `self.compute()` are deliberately not answered here.

    A local that holds a lambda SHADOWS a same-named builtin or `def`, so the
    env is consulted first, and a lambda whose body kind is unknown answers
    None rather than falling through to the `def` table.
    """
    if not (isinstance(expr, N.CallExpr) and isinstance(expr.func, N.IdentExpr)):
        return None
    if env is not None:
        _cv = env.get(expr.func.name)
        if isinstance(_cv, tuple) and _cv[0] == 'callable':
            return _cv[1]
    _sk = _NUMERIC_CTORS.get(expr.func.name) or _FUNC_RET_KIND.get(expr.func.name)
    if _sk is not None:
        return _sk
    _lk = _list_return_elem_kind(expr.func.name)
    if _lk is not None:
        return ('list', _lk)
    return _pointer_return_kind(expr.func.name)


# Result kind of each `os.path.<fn>` the runtime implements as a function
# VALUE (`_OS_PATH_RUNTIME_CALLABLE_VALUES` in emit_exprs.py), so a local bound
# to one (`join = os.path.join`) types its call results.
_OS_PATH_FN_KINDS = {'join': 'p', 'basename': 'p', 'dirname': 'p',
                     'islink': 'b', 'isdir': 'b', 'isfile': 'b', 'exists': 'b'}


# `os.path.<fn>` runtime functions whose result is a PAIR of strings for a str
# argument (`d, b = os.path.split(p)`). Their unpacked elements are str-kinded.
# For a bytes/word argument the word-kinded runtime (`mojo_os_path_split_w`)
# returns bytes parts; the elements are words then, not char * strings.
_OS_PATH_PAIR_FNS = ('split', 'splitext')


def _os_path_pair_call(v) -> bool:
    """True when `v` is a direct call to one of `_OS_PATH_PAIR_FNS` through
    `os.path` / `posixpath` / `path`, i.e. a 2-tuple-of-str/bytes result."""
    if not isinstance(v, N.CallExpr):
        return False
    fn = v.func
    if not isinstance(fn, N.MemberExpr) or fn.member not in _OS_PATH_PAIR_FNS:
        return False
    o = fn.obj
    if isinstance(o, N.MemberExpr) and o.member == 'path' \
            and isinstance(o.obj, N.IdentExpr) and o.obj.name == 'os':
        return True
    return isinstance(o, N.IdentExpr) and o.name in ('path', 'posixpath')


def _os_path_call_kind(v) -> str | None:
    """The result kind of a DIRECT call `os.path.<fn>(...)` (or `path.<fn>` /
    `posixpath.<fn>`) to a runtime-implemented function, else None."""
    if isinstance(v, N.CallExpr):
        return _os_path_fn_kind(v.func)
    return None


def _os_path_fn_kind(v) -> str | None:
    """The result kind of `v` when it is `os.path.<fn>` / `posixpath.<fn>` /
    `path.<fn>` naming a runtime-implemented function, else None."""
    if not isinstance(v, N.MemberExpr) or v.member not in _OS_PATH_FN_KINDS:
        return None
    o = v.obj
    if isinstance(o, N.MemberExpr) and o.member == 'path' \
            and isinstance(o.obj, N.IdentExpr) and o.obj.name == 'os':
        return _OS_PATH_FN_KINDS[v.member]
    if isinstance(o, N.IdentExpr) and o.name in ('path', 'posixpath'):
        return _OS_PATH_FN_KINDS[v.member]
    return None


def _lambda_ret_kind(lam: N.LambdaExpr, env: dict) -> str | None:
    """Scalar kind of the value `lam` returns, read off its body. The lambda's
    OWN parameters are removed from `env` first: `lambda x: x` must not take
    the enclosing function's kind for a local `x`, since `x` is the parameter
    here. None == can't tell, which is what an untyped body answered before."""
    _params = {_p for _p, _d in lam.params}
    return _yield_kind(lam.body, {k: v for k, v in env.items() if k not in _params})


def _ann_kind(ann) -> str | None:
    """Map a (purely syntactic) parameter / field type annotation to a yield
    C kind ('i'/'p'/'d'), or None when the annotation is missing or not a
    recognised scalar. `ann` is normally the annotation *string* carried in
    FunctionDef.params / VarDecl.type_ann, but tolerate an IdentExpr node.

    Deliberately has no `'b'` arm even though `_yield_kind` does — see
    below."""
    if ann is None:
        return None
    if not isinstance(ann, str):
        ann = getattr(ann, 'name', None)
        if not isinstance(ann, str):
            return None
    if ann in _FLOAT_ANNS:
        return 'd'
    if ann in _STRING_ANNS:
        return 'p'
    if ann in _INT_ANNS:
        return 'i'
    return None


def _kind_pair_tag(v: object) -> str:
    """The tag of a `(tag, inner)` kind pair ('list' / 'tuple'), else ''."""
    if isinstance(v, tuple) and len(v) == 2:
        return _cm_as_str(v[0])
    return ''


def _literal_kind(expr) -> str | tuple | None:
    """Kind of a bare literal expression, or ('list', elem_kind) for a list
    display of homogeneous literal elements. None when not a literal."""
    if isinstance(expr, N.StringLiteral):
        _sl: N.StringLiteral = N._as_strlit_node(expr)
        if _sl.is_bytes:
            return 'w'
        return 'p'
    if isinstance(expr, N.TstringLiteral):
        if getattr(expr, 'is_bytes', False):
            return 'w'
        return 'p'
    if isinstance(expr, N.FloatLiteral):
        return 'd'
    if isinstance(expr, N.BoolLiteral):
        # Must be tested BEFORE IntLiteral and kept as its own kind: a bool
        # is the one scalar whose Python rendering is not its int64_t
        # rendering, so widening it to 'i' here is what loses `True` (see
        # `_KIND_CTYPE`).
        return 'b'
    if isinstance(expr, N.IntLiteral):
        return 'i'
    if isinstance(expr, (N.ListExpr, N.TupleExpr)):
        # A tuple display is the same MojoList* container a list display
        # builds, with the same homogeneous-literal element evidence — the
        # call-site scan typed a tuple-site container parameter `MojoList *`
        # (via `_container_facts_of`) but left its ELEMENT kind a hole, so a
        # coro body's `.index(needle)` on it took the int needle compare
        # and missed every string (measured 2026-12-13). `_yield_kind`
        # answers 'tuple' for a TupleExpr before ever reaching here, so a
        # yielded tuple keeps its tuple shape.
        k = _display_elem_kind(expr)
        if not k:
            return None
        # A list of lists whose inner lists all hold ONE scalar kind
        # (`[[1, 2], [3, 4]]`): ('list', ('list', 'i')). One level only;
        # the backend's `_nested_elem_types` slot carries exactly one.
        if k.startswith('['):
            return ('list', ('list', k[1:]))
        return ('list', k)
    return None


def _display_elem_kind(expr) -> str:
    """The one element kind of a list or tuple display, spelled as a string:
    a scalar kind, `[<kind>` when every typed element is itself a display of
    that scalar kind, or '' when no element is typed, the typed ones disagree,
    or they nest deeper than the one supported level.

    Strings, not the `('list', kind)` pairs: compiled, a set of tuples keeps
    one entry per OBJECT, so two equal inner lists never merged and
    `for x in (['a'], ['b']): yield x` typed `x` differently in the self-built
    compiler; a pair's second slot also cannot be type-tested there."""
    scalars: set = set()
    inners: set = set()
    for e in expr.elements:
        if isinstance(e, (N.ListExpr, N.TupleExpr)):
            ik = _display_elem_kind(e)
            if ik:
                # A list of a list of lists has no kind of its own, but it
                # still disagrees with a flat inner list beside it.
                inners.add('*' if ik.startswith('[') else ik)
        else:
            k = _literal_kind(e)
            if k:
                scalars.add(_cm_as_str(k))
    if len(scalars) == 1 and not inners:
        return _cm_as_str(list(scalars)[0])
    if len(inners) == 1 and not scalars:
        ik = _cm_as_str(list(inners)[0])
        # `*`: too deep to count.
        return '' if ik == '*' else '[' + ik
    return ''


def _dict_literal_kind(expr) -> tuple | None:
    """`('dict', <key kind>, <value kind>)` for a dict LITERAL whose keys —
    and separately whose values — are all literals of ONE scalar kind, else
    None.

    A dict is a container whose ELEMENT (the key a `for` yields or a `sorted`
    sorts) is a string in every dict this codebase's sources build from
    literals, and that is a purely syntactic fact — the same standing as
    `_literal_kind`'s `('list', kind)`. Nothing infers it from VALUES, so it
    cannot be wrong about a type; the only way to get None is a dict whose
    key (or value) spellings disagree (`{1: 'a', 'b': 2}`), which is
    genuinely mixed and is left untyped, exactly as before this existed.

    The one consumer is the coroutine pre-pass's parameter evidence
    (`_mark_coro_param_elem_kinds`), which needs to know a captured dict is a
    `MojoDict *` so a lifted genexp's `texts[p]` is a dict subscript rather
    than a list read of a dict header, and needs the VALUE kind so that read
    uses `mojo_dict_get_str` rather than falling back to a repr. It
    deliberately does NOT reach `_argkind` or `_yield_kind`: a dict has no
    scalar yield kind.
    """
    if not isinstance(expr, N.DictExpr):
        return None
    pairs = getattr(expr, 'pairs', None) or []
    if not pairs:
        return None
    key_kinds = set()
    val_kinds = set()
    for _dk, _dv in pairs:
        lk = _literal_kind(_dk)
        if not isinstance(lk, str):
            return None
        key_kinds.add(lk)
        vk = _literal_kind(_dv)
        if not isinstance(vk, str):
            return None
        val_kinds.add(vk)
    if len(key_kinds) == 1 and len(val_kinds) == 1:
        return ('dict', list(key_kinds)[0], list(val_kinds)[0])
    return None


def _iter_elem_kind(expr, env: dict | None = None) -> str | tuple | None:
    """The element kind of an ITERABLE expression, as `_static_env`'s
    for-target branch needs it: the scalar kind of each element, or a
    `('list', <inner>)` tuple when the elements are themselves lists.

    `_argkind` is the same question asked of a call ARGUMENT, and it already
    answers a homogeneous list literal and a bare name the caller's env types
    as a list; those are exactly the two shapes a `for` iterates here (and
    the two the env-lookup this replaces could see). A plain string is
    answered character-by-character (`'p'`), and a `bytes`-kinded word (`'w'`)
    is deliberately NOT answered: iterating bytes yields its INTEGERS, not its
    words, so inheriting `'w'` would type a byte as a pointer.
    """
    # A STRING LITERAL iterable answers `'p'` directly, before `_argkind`'s
    # `str | tuple | None` union is compared with `== 'p'` below: that union is a
    # boxed word in the compiled compiler, where the `==` is an address compare
    # that never matched, so `"-".join(c for c in "xyz")` typed its yield slot
    # `int64_t` (`__mgco___genexp_0_value` returned int64_t, funcs_24/flow_30).
    if (isinstance(expr, (N.StringLiteral, N.TstringLiteral))
            and not getattr(expr, 'is_bytes', False)):
        return 'p'
    k = _argkind(expr, env)
    if isinstance(k, (tuple, list)) and len(k) == 2 and k[0] == 'list':
        # A `('list', None)` answer (a list narrowed by an `isinstance` guard
        # with no element evidence) is no kind at all.
        # Truthiness, not `isinstance(k[1], (str, tuple))`: a tuple slot read is a
        # boxed word compiled, so the isinstance was false for every real kind and
        # `w.upper() for w in words` lost its element kind (funcs_24). A kind is a
        # non-empty str or a tuple; the hole is None.
        _ek = k[1]
        if _ek:
            return _ek
        return None
    if k == 'p':
        return 'p'
    # A dict: iterating it yields its KEYS, and every dict this runtime has
    # is string-keyed. `_argkind` deliberately has no dict answer (no scalar
    # kind), so read the `('dict', key_kind)` entry here.
    if isinstance(expr, N.IdentExpr) and env is not None:
        v = env.get(expr.name)
        if isinstance(v, tuple) and len(v) >= 2 and v[0] == 'dict':
            return v[1]
    return None


def _static_env(fn: N.FunctionDef, struct_def=None) -> dict:
    """Best-effort, purely-syntactic name -> yield-kind map available to the
    Layer-1 pre-pass (before GimpleGen / struct_field_types exist):

      * `fn`'s own parameter type annotations         -> env['<param>']
      * `fn`'s local `name = <literal>` / `name = [literals]` assignments
                                                      -> env['<local>']
      * for a generator METHOD, the enclosing struct's field types, taken
        from class-body annotations and from `__init__`'s
        `self.<f> = <annotated-param-or-literal>` assignments
                                                      -> env['self.<field>']

    Values are 'i'/'p'/'d', or ('list', elem_kind) for a list-typed local."""
    env: dict = {}
    str_kinds: dict = {}   # local name -> {scalar kinds bound to it, every binding}
    # ONE walk of `fn`, shared by every scan below (it was walked seven times per call, and
    # `_scan_callsite_param_kinds` calls this for every function in the closure on every pass --
    # a quarter of `fire.py --dump-full`). `fn` is not mutated in here.
    _fn_nodes = _walk(fn)
    for pname, pann in getattr(fn, 'params', []):
        k = _ann_kind(pann)
        if k is not None:
            env[pname] = k
            # A parameter is a binding too: `def g(x: int): x = 2.5` rebinds
            # it, and the rebind must be seen by the conflict check below.
            str_kinds.setdefault(pname, set()).add(k)
    # An unannotated parameter the body SLICES (`pathname[:0]`, `s[:2]`) is a
    # sequence -- a str, a bytes, a list: a pointer word, never a number. Only a
    # fallback: the call-site contract below (`setdefault`) and annotations win.
    _pnames = set(pp[0] if isinstance(pp, (tuple, list)) else pp
                  for pp in getattr(fn, 'params', []))
    for _n in _fn_nodes:
        if (isinstance(_n, N.SliceExpr) and isinstance(_n.obj, N.IdentExpr)
                and _n.obj.name in _pnames and _n.obj.name not in env):
            env[_n.obj.name] = 'w'
    # Fill unannotated params from the unanimous cross-call-site kind
    # contract (bugs/hard/CODEGEN_coro_stackswitch_yield_kind_identifier_
    # inference.md repro 1: `def g(x): yield x` called only `g(3.5)`).
    # `_PLAIN_CALLSITE_PARAM_KINDS` is the same contract for an ordinary
    # `def`, consulted for the same reason: a synthesized genexp body is a
    # module-level generator that receives its ENCLOSING function's
    # parameters, so typing them is what types its yield slot.
    _fname: str = _cm_as_str(getattr(fn, 'name', None))
    if _fname in _CALLSITE_PARAM_KINDS:
        for pname, k in _CALLSITE_PARAM_KINDS[_fname].items():
            env.setdefault(pname, k)
    if _fname in _PLAIN_CALLSITE_PARAM_KINDS:
        for pname, k in _PLAIN_CALLSITE_PARAM_KINDS[_fname].items():
            env.setdefault(pname, k)
    # A DICT parameter's key kind, from the container half of the same
    # contract (`_CALLSITE_PARAM_CONTAINERS`). `_argkind` has no dict answer
    # (a dict has no scalar kind), so this is the only route by which a
    # synthesized genexp body learns that its captured `d` is a dict: the
    # iteration/sort of `d` yields its KEYS, which are strings. Without it
    # `for p in sorted(d): yield p` typed `p` int64_t and `list(<genexp>)`
    # printed the keys' pointer words. The parameter stays in
    # `_CALLSITE_PARAM_CONFLICTS` (it is untypable as a VALUE), so a `yield`
    # of the dict itself is still refused by `_ambiguous_yielded_params`.
    # The call-site SCALAR table above may already have bound this name to the
    # bare kind `'dict'` (a dict's pointer word, which `_yield_kind` answers for
    # a dict-typed value). That string carries no key kind, so it must not
    # shadow the container fact: `for p in sorted(d)` then types `p` by the
    # container's key kind. The tuple answers `_yield_kind` the same way
    # (`'dict'`), so the replacement cannot change a yielded dict's slot.
    _pct_env = {}
    if _fname in _CALLSITE_PARAM_CONTAINERS:
        _pct_env = _CALLSITE_PARAM_CONTAINERS[_fname]
    for _cpn in _pct_env:
        _cpp = _pct_env[_cpn]
        if isinstance(_cpp, tuple) and len(_cpp) >= 2 \
                and gimple_ctypes.TypeLattice.is_dict(_cpp[0]):
            if env.get(_cpn, 'dict') == 'dict':
                env[_cpn] = ('dict', 'p')
    # Lambda-bound locals: `f = lambda: <body>` makes `f()` answer the body's
    # kind, so `r = f()` / `yield f()` are typed the way `r = h()` for a named
    # `def h` already is (`_callee_return_kind`). Recorded BEFORE the walk
    # below, because that walk is what reads `f()`. A name is recorded only
    # when EVERY binding of it in this function is a lambda, and they all agree
    # on the kind: a rebind to a non-lambda, or two lambdas that disagree, is
    # left unrecorded, which answers None (as an untyped callee always did)
    # rather than a wrong kind. Parameters are excluded for the same reason:
    # a parameter's binding is not a lambda's.
    _lam_binds: dict = {}
    for n in _fn_nodes:
        if isinstance(n, N.AssignStmt) and isinstance(n.target, N.IdentExpr):
            _lam_binds.setdefault(n.target.name, []).append(n.value)
        elif (isinstance(n, N.AssignStmt) and isinstance(n.target, N.TupleExpr)
                and isinstance(n.value, N.TupleExpr)
                and len(n.target.elements) == len(n.value.elements)):
            # `islink, join = path.islink, path.join` binds each name to ITS
            # element, not to the whole tuple.
            for _t, _v in zip(n.target.elements, n.value.elements):
                if isinstance(_t, N.IdentExpr):
                    _lam_binds.setdefault(_t.name, []).append(_v)
        elif isinstance(n, N.VarDecl):
            _lam_binds.setdefault(n.name, []).append(n.value)
    _param_names = {_pn for _pn, _pa in getattr(fn, 'params', [])}
    for _nm, _vals in _lam_binds.items():
        if _nm in _param_names:
            continue
        if all(_os_path_fn_kind(_v) is not None for _v in _vals):
            # A local bound to a runtime-implemented `os.path.<fn>` value: a
            # call through it answers that function's result kind.
            _pk = {_os_path_fn_kind(_v) for _v in _vals}
            if len(_pk) == 1:
                env[_nm] = ('callable', _pk.pop())
            continue
        if not all(isinstance(_v, N.LambdaExpr) for _v in _vals):
            continue
        _kinds = {_lambda_ret_kind(_v, env) for _v in _vals}
        if len(_kinds) == 1:
            env[_nm] = ('callable', _kinds.pop())
    list_elem: dict = {}   # local name -> {elem kinds seen via `= [...]` / .append(...)}
    for n in _fn_nodes:
        tgt = val = ann = None
        if isinstance(n, N.AssignStmt) and isinstance(n.target, N.IdentExpr):
            tgt, val, ann = n.target.name, n.value, getattr(n, 'type_ann', None)
        elif isinstance(n, N.VarDecl):
            tgt, val, ann = n.name, n.value, n.type_ann
        # `dirname, basename = os.path.split(p)`: each unpacked element is a
        # str. Without this, `basename` is an untypable local, so passing it to
        # a generator is a call-site HOLE and the generator is refused (the
        # `_iglob`/`_glob2` refusal in Lib/glob.py).
        if (isinstance(n, N.AssignStmt) and isinstance(n.target, N.TupleExpr)
                and _os_path_pair_call(n.value)):
            _pair_arg = n.value.args[0] if getattr(n.value, 'args', None) else None
            _pair_arg_k = _yield_kind(_pair_arg, env) if _pair_arg is not None else None
            if _pair_arg_k is None and isinstance(_pair_arg, N.IdentExpr):
                _pair_arg_k = env.get(_pair_arg.name)
            _pair_k = 'w' if _pair_arg_k == 'w' else 'p'
            for _t in n.target.elements:
                if isinstance(_t, N.IdentExpr):
                    str_kinds.setdefault(_t.name, set()).add(_pair_k)
                    env.setdefault(_t.name, _pair_k)
        if tgt is not None:
            k = _ann_kind(ann)
            if k is None:
                k = _literal_kind(val)
            if k is None:
                # A dict LITERAL local is a container with a key kind (see
                # `_dict_literal_kind`); its only consumer is the coroutine
                # pre-pass's parameter-container evidence below.
                k = _dict_literal_kind(val)
            if k is None and val is not None:
                k = _yield_kind(val, env)     # BinaryOp / literal / str-method fallthrough
                # A bare call to a same-module `def` that states its return
                # type (`var v = compute()`), via the shared
                # `_callee_return_kind` -- see that function for why this
                # third answer to the same question is the one that had
                # drifted.
                if k is None:
                    k = _callee_return_kind(val, env)
            # `x = <str>.split(...)` / `.rsplit(...)` / `.splitlines()` binds a
            # LIST OF STRINGS by Python's own typing (`_LIST_RETURNING_METHODS`,
            # the list-returning twin of `_STR_RETURNING_METHODS`). `_yield_kind`
            # has no list answer for a str-method call, so the local stayed
            # untyped and a later `for item in x:` could not type `item` — a
            # tuple yield of it then defaulted its slot to int64_t, a pointer
            # word the consumer cannot use as a string. Recorded here rather
            # than in `_yield_kind` so a direct `yield x.split()` keeps its
            # existing value-kind answer. Real: c_common/strutil.py's
            # `parse_entries` (`subentries = entry.strip().replace(',', ' ').
            # split()`, then `for item in subentries: yield item, None`), whose
            # slots c_common/tables.py's `parse_table` unpacks.
            if (k is None and isinstance(val, N.CallExpr)
                    and isinstance(val.func, N.MemberExpr)
                    and val.func.member in gimple_ctypes._LIST_RETURNING_METHODS):
                _rk = _yield_kind(val.func.obj, env)
                k = ('list', 'w' if _rk == 'w' else 'p')
            # `var b = bytes([...])` / `bytearray(...)` / `memoryview(...)`:
            # a byte container, so its element kind is 'i' BY DEFINITION --
            # not an inference, so it is safe to record even though the
            # argument is an opaque call. Without it, passing such a local
            # to a generator became an untypable call-site HOLE
            # (`_scan_callsite_param_kinds`), i.e. a refusal, over
            # `def g(data): yield memoryview(data)[0]`.
            if (k is None and isinstance(val, N.CallExpr)
                    and isinstance(val.func, N.IdentExpr)
                    and val.func.name in _BYTE_CONTAINERS):
                k = ('list', 'i')
            # `it = iter(<list-local>)` — carry the source list's element
            # kind onto the iterator local, so `yield next(it)` /
            # `for x in it:` in the body resolve their yield-kind (string /
            # float payloads would otherwise silently truncate to int64_t).
            if (k is None and isinstance(val, N.CallExpr)
                    and isinstance(val.func, N.IdentExpr) and val.func.name == 'iter'
                    and len(val.args) == 1 and isinstance(val.args[0], N.IdentExpr)):
                _src = val.args[0].name
                _sv = env.get(_src)
                if isinstance(_sv, tuple) and _sv[0] == 'list':
                    k = _sv
                elif len(list_elem.get(_src, ())) == 1:
                    k = ('list', list(list_elem[_src])[0])
            if isinstance(k, tuple) and k[0] == 'list':
                list_elem.setdefault(tgt, set()).add(k[1])
            elif (k == 'tuple' and isinstance(val, N.IdentExpr)
                    and isinstance(env.get(val.name), tuple) and len(env[val.name]) >= 2
                    and env[val.name][0] == 'tuple'):
                # `y = item` where `item` is a tuple-valued loop variable
                # (see the ('tuple', slots) marker in the for-loop branch
                # below): the copy carries the sibling generator's slot
                # kinds, so a later `yield y` is a tuple yield of that
                # shape, not an untyped hole beside a tuple literal.
                env.setdefault(tgt, env[val.name])
            elif isinstance(k, tuple) and k[0] == 'dict':
                # A dict local: recorded directly (there is no per-slot
                # refinement pass for one). Read only by the coroutine
                # parameter-container evidence; `_yield_kind` answers None for
                # it, as it always did.
                env.setdefault(tgt, k)
            elif isinstance(k, str):
                # Record EVERY kind the name is bound to, not just the first
                # (`env.setdefault` kept the first binding's kind and silently
                # dropped later rebindings -- bugs/CODEGEN_generator_yield_kind_
                # rebound_name_silent_wrong_value.md, Shape 1). The `setdefault`
                # write below still feeds this walk's own reads (an earlier
                # binding of the same name must answer for later expressions in
                # the same pass); `_static_env` resolves conflicting names to
                # NO entry once the walk is done.
                str_kinds.setdefault(tgt, set()).add(k)
                env.setdefault(tgt, k)
        # `<name>.append(<literal>)` refines a list-local's element kind
        if (isinstance(n, N.CallExpr) and isinstance(n.func, N.MemberExpr)
                and n.func.member in ('append', 'insert')
                and isinstance(n.func.obj, N.IdentExpr) and n.args):
            ek = _literal_kind(n.args[-1])
            if ek is None:
                # `names.append(os.path.join(top, d))`: not a literal, but its
                # kind is as certain (a runtime-implemented `os.path` call).
                ek = _os_path_call_kind(n.args[-1])
            if isinstance(ek, str):
                list_elem.setdefault(n.func.obj.name, set()).add(ek)
    for nm, eks in list_elem.items():
        if len(eks) == 1 and nm not in env:
            env[nm] = ('list', list(eks)[0])
    # A local rebound to values of DIFFERENT kinds (bug fix: threading StructDef
    # into _gen_cpp_generator_unit and cpp_value_slot_refusal to handle
    # generator METHOD self.<field> yields.
    # must not answer with the FIRST kind any binding gave: a name bound to
    # `False` and then `2.5` really holds both kinds across its scopes, so
    # keeping the first was a single kind the generator's value slot could
    # not render correctly.
    #
    # Two kinds that share one slot layout are NOT a conflict: `bool` is an
    # `int` (see `_generator_value_kind`'s mixed bool/int DECISION), so a name
    # bound to `True` and `2` answers 'i' as that decision already does.
    # Anything else is recorded as a CONFLICT marker, not dropped. A dropped
    # name reads as a None hole, and a lone hole is read as int64_t everywhere
    # -- which is the silent truncation this fix exists to stop. The marker is
    # a tuple so every consumer that tests `isinstance(v, str)` or `v[0] ==
    # 'list'` treats it as "not a scalar kind", and
    # `_conflicting_names_in` is the one reader that acts on it.
    for nm, eks in str_kinds.items():
        if len(eks) > 1:
            if _as_set(eks) <= {'i', 'b'}:
                env[nm] = 'i'
            else:
                env[nm] = ('conflict', frozenset(eks))
    # `with os.scandir(top) as entries:` ... `for entry in entries:` -- `entry`
    # is a DirEntry (marked as the tuple ('dirent',), which no list/conflict
    # reader mistakes for a scalar kind); `entry.name` / `entry.path` are strings.
    _sd_aliases = set()
    for n in _fn_nodes:
        if isinstance(n, N.WithStmt):
            for _it in n.items:
                _c = _it.expr
                if (isinstance(_c, N.CallExpr) and len(_c.args) == 1
                        and ((isinstance(_c.func, N.IdentExpr) and _c.func.name == 'scandir')
                             or (isinstance(_c.func, N.MemberExpr) and _c.func.member == 'scandir'
                                 and isinstance(_c.func.obj, N.IdentExpr)
                                 and _c.func.obj.name in ('os', 'posix')))):
                    _al = _it.alias.name if isinstance(_it.alias, N.IdentExpr) else _it.alias
                    if isinstance(_al, str):
                        _sd_aliases.add(_al)
    for n in _fn_nodes:
        if (isinstance(n, N.ForStmt) and isinstance(n.iterable, N.IdentExpr)
                and n.iterable.name in _sd_aliases and isinstance(n.target, str)
                and n.target not in env):
            env[n.target] = ('dirent',)
    # `for <v> in <list-local-or-literal | sibling-generator-call>():` binds
    # <v> to the element kind
    for n in _fn_nodes:
        if not isinstance(n, N.ForStmt):
            continue
        # ONE name only, and read through `for_target_names` so a redundant
        # `for (v) in <list>` (`'(v)'`) contributes `v` rather than the string
        # `"(v)"`. A multi-slot target is skipped: this env holds one element
        # kind per name, and a tuple-yielding iterable's slots are not that —
        # the previous code stored the whole target text `'(a, b)'` as the key,
        # which no lookup could ever match, so skipping is the same
        # observable behaviour without the junk entry.
        tnames = for_target_names(n.target)
        if len(tnames) != 1 or tnames[0] in env:
            continue
        tname = tnames[0]
        it = n.iterable
        ek = None
        if isinstance(it, N.IdentExpr):
            v = env.get(it.name)
            # A star-param (`*ws`) is recorded as `*ws` in env, but the loop
            # iterates `ws`; try the prefixed spelling too.
            if v is None:
                v = env.get('*' + it.name)
            if isinstance(v, tuple) and v[0] == 'list':
                ek = v[1]
            elif isinstance(v, tuple) and v[0] == 'dict':
                # Iterating a dict yields its KEYS (Python's own rule), and a
                # dict literal's key kind is the only kind it can have.
                ek = v[1]
            elif v == 'p':
                # Iterating a string yields its 1-character strings, which
                # are string values ('p'). Without this a `for it in s:`
                # over a str parameter left `it` untyped, so `yield it`
                # fell back to the int64_t slot and printed the char*
                # address (test: generator_iterating_a_string_parameter_
                # yields_nothing).
                ek = 'p'
        elif (isinstance(it, N.CallExpr) and isinstance(it.func, N.IdentExpr)
                and it.func.name in ('reversed', 'sorted', 'list', 'tuple')
                and len(it.args) == 1 and not it.kwargs):
            # `reversed(xs)` / `sorted(xs)` / `list(xs)` reorder or copy a
            # sequence and never change its element kind. The operand has
            # always been read through the caller's env, which only knows a
            # BARE NAME, so `for p in sorted(["b", "a"]): yield p` left `p`
            # untyped and the generator's value slot became int64_t — the
            # string was yielded as its pointer bits (`list(g())` printed
            # addresses, and `cat(*(... for p in sorted(texts)))` handed `cat`
            # pointer words as `char *`). `_argkind` answers the same question
            # for a literal and for any expression whose list kind is known,
            # so ask it first and keep the bare-name answer as the fallback.
            ek = _iter_elem_kind(it.args[0], env)
            if ek is None and isinstance(it.args[0], N.IdentExpr) \
                    and isinstance(env.get(it.args[0].name), tuple) \
                    and env[it.args[0].name][0] == 'list':
                ek = env[it.args[0].name][1]
        elif isinstance(it, N.CallExpr):
            # A sibling generator's call — the consuming twin of `yield
            # from`. See `_sibling_gen_kind`, which is where the recursion
            # and the cycle rule live. Split out as its own `elif` (rather
            # than folded into the literal branch below) so the IdentExpr
            # and literal paths keep their exact previous reach: a call can
            # never be a list literal, so the two cannot both apply.
            ek = _sibling_gen_kind(it, fn)
            if ek is None and isinstance(it.func, N.IdentExpr):
                # A single-target loop over a TUPLE-yielding sibling binds
                # the whole tuple, not one slot: `for item in helper():
                # yield item` beside a `yield (a, b)` site is a relay of
                # helper's tuples (Tools/gdb/libpython.py's
                # `PyDictObjectPtr.iteritems` over
                # `items_from_keys_and_values`). `_sibling_gen_kind`
                # deliberately answers None for 'tuple' (its caller wants
                # a scalar slot kind), which left `item` untyped, so the
                # relay read as a mixed tuple/non-tuple yield and the
                # enclosing generator fell off the stack-switch backend
                # onto the C++ companion, which refuses its str-keyed
                # subscripts. Record the sibling's per-slot kinds as a
                # ('tuple', slots) marker instead: `_yield_kind` answers
                # 'tuple' for it and `_generator_tuple_shapes` expands it
                # to the sibling's shape. Direct sibling calls only --
                # the higher-order-parameter form `_sibling_gen_kind`
                # resolves stays scalar-only, as before.
                _tn = _cm_as_str(it.func.name)
                if _tn in _GEN_DEFS and _resolve_gen_kind(_tn)[0] == 'tuple':
                    _slots = _generator_slot_kinds(_tn)
                    if _slots:
                        ek = ('tuple', tuple(_slots))
            if (ek is None and isinstance(it.func, N.IdentExpr)
                    and it.func.name == getattr(fn, 'name', None)
                    and it.func.name in _GEN_REC_ASSUME):
                # a SELF-recursive loop (`for y in _rlistdir(..): yield f(x, y)`):
                # the target has the generator's own kind, which is a fixpoint --
                # assumed here (see `_register_generator_defs`) and verified when
                # the generator's kind is resolved against it.
                ek = _GEN_REC_ASSUME[it.func.name]
        elif (isinstance(it, (N.StringLiteral, N.TstringLiteral))
                and not getattr(it, 'is_bytes', False)):
            # A STRING LITERAL iterable: its characters are strings. Decided on the node
            # class, before `_literal_kind`'s `str | tuple | None` word is compared with
            # `== 'p'` (an address compare compiled; funcs_24/flow_30).
            ek = 'p'
        elif isinstance(it, (N.ListExpr, N.TupleExpr)):
            # Read the element kind as the string `_display_elem_kind` builds,
            # never out of `_literal_kind`'s ('list', kind) pair: compiled, a
            # variable that also holds plain kind strings is `char *`, so a
            # pair's `len`/`[0]` read the bytes of the list header.
            _dk: str = _display_elem_kind(it)
            if _dk.startswith('['):
                # `for row in (['a'], ['b']):` binds `row` to a list.
                env[tname] = ('list', _dk[1:])
                continue
            if _dk:
                ek = _dk
        if isinstance(ek, str):
            env[tname] = ek
        elif (isinstance(ek, tuple) and len(ek) == 2
                and _cm_as_str(ek[0]) == 'list' and isinstance(ek[1], str)):
            # An element of a list of lists IS a list: `for row in rows:`
            # binds `row` to ('list', <inner kind>), so the inner
            # `for cell in row:` (visited after this one) is typed too.
            env[tname] = ek
        elif _kind_pair_tag(ek) == 'tuple':
            # `for item in <tuple-yielding sibling>():` binds the whole
            # tuple: ('tuple', <sibling slot kinds>) -- see the branch
            # that produced it above.
            env[tname] = ek
    # `for i, x in enumerate(<xs>)`: the two-slot target the loop above
    # skips. Slot 0 is the index, an int by construction, and slot 1 is one
    # element of `xs`, so it takes `xs`'s element kind exactly as a single
    # target would. Without this, `yield x` in such a loop had no kind, the
    # value slot defaulted to int64_t, and a float element was yielded as its
    # raw bits (`for i, r in enumerate([1.5, 2.5]): yield r` printed
    # `1` / `2` where CPython prints `1.5` / `2.5`). Both names must be
    # unbound, the same rule the single-name case uses.
    for n in _fn_nodes:
        if not isinstance(n, N.ForStmt):
            continue
        it = n.iterable
        if not (isinstance(it, N.CallExpr) and isinstance(it.func, N.IdentExpr)
                and it.func.name == 'enumerate' and len(it.args) == 1
                and isinstance(it.args[0], N.IdentExpr)):
            continue
        tnames = for_target_names(n.target)
        if len(tnames) != 2 or any(t in env for t in tnames):
            continue
        src = env.get(it.args[0].name)
        if isinstance(src, tuple) and src[0] == 'list':
            elem = src[1]
        elif src == 'p':
            elem = 'p'
        else:
            continue
        env[tnames[0]] = 'i'
        env[tnames[1]] = elem
    # `for a, b in gen(...):` where `gen` is a same-module tuple-yielding
    # generator: each target takes its slot's kind (see _generator_slot_kinds),
    # so a string slot is a 'p' name and a yield that re-yields it boxes it as a
    # string. Unbound names only, the same rule as the enumerate case above.
    for n in _fn_nodes:
        if not isinstance(n, N.ForStmt):
            continue
        it = n.iterable
        if not (isinstance(it, N.CallExpr) and isinstance(it.func, N.IdentExpr)):
            continue
        tnames = for_target_names(n.target)
        if len(tnames) < 2 or any(t in env for t in tnames):
            continue
        slots = _generator_slot_kinds(it.func.name)
        if not slots or len(slots) != len(tnames):
            continue
        for tn, k in zip(tnames, slots):
            if k is not None:
                env[tn] = k
    # `y = item` copies of a tuple-marker loop variable carry the marker:
    # the assignment walk above runs BEFORE the for-loop bindings exist,
    # so its copy case cannot see them. This pass runs after both, over
    # the same nodes, and only adds a name the walk left unbound.
    for n in _fn_nodes:
        if not (isinstance(n, N.AssignStmt)
                and isinstance(n.target, N.IdentExpr)
                and isinstance(n.value, N.IdentExpr)
                and n.target.name not in env):
            continue
        v = env.get(n.value.name)
        if isinstance(v, tuple) and len(v) >= 2 and v[0] == 'tuple':
            env[n.target.name] = v
    if struct_def is not None:
        for f in getattr(struct_def, 'fields', []):
            if isinstance(f, N.VarDecl):
                k = _ann_kind(getattr(f, 'type_ann', None))
                if k is not None:
                    env[f'self.{f.name}'] = k
        # An explicit loop + flag, not `next(<genexp>, None)`: the compiled
        # compiler raised `'init'` while compiling this module (mojoc88), and
        # a word-0 None never satisfies `is not None` anyway.
        init = None
        _have_init: bool = False
        for _m in getattr(struct_def, 'methods', []):
            if isinstance(_m, N.FunctionDef) and _m.name == '__init__':
                init = _m
                _have_init = True
                break
        if _have_init:
            # Plain unpack loop, NOT `{p: a for p, a in init.params}` —
            # same comprehension-target-unpack trap as elsewhere in this
            # file.
            pann_by_name = {}
            for _pn, _pa in init.params:
                pann_by_name[_pn] = _pa
            for n in _walk(init):
                if (isinstance(n, N.AssignStmt)
                        and isinstance(n.target, N.MemberExpr)
                        and isinstance(n.target.obj, N.IdentExpr)
                        and n.target.obj.name == 'self'):
                    fld = f'self.{n.target.member}'
                    k = _ann_kind(getattr(n, 'type_ann', None))
                    if k is None and isinstance(n.value, N.IdentExpr):
                        k = _ann_kind(pann_by_name.get(n.value.name))
                    if k is None:
                        k = _literal_kind(n.value)
                    if k is not None and not isinstance(k, tuple):
                        env.setdefault(fld, k)
    return env


def _yield_kind(expr, env: dict | None = None) -> str | None:
    """Best-effort C kind of a yielded value: 'i' int (the yield call always
    coerces to int64_t, so 'i' vs 'p' only affects the <base>_value RETURN
    type), 'b' a bool literal / bool-typed local ('i' narrowed to `_Bool`, so
    the consumer renders `True` not `1` — see `_KIND_CTYPE`), 'p' string
    pointer, 'd' float, 'tuple' a tuple literal (not handled yet). None ==
    can't tell (treated as 'i').

    `env` (from `_static_env`) resolves a bare identifier / `self.<field>` /
    `<list-local>[idx]` reference to a kind when a syntactic type source is
    in reach -- without it those all fall through to None (== 'i'), which
    silently truncated float/string yields (bugs/hard/CODEGEN_coro_
    stackswitch_yield_kind_identifier_inference.md)."""
    env = env or {}
    if expr is None:
        return 'i'
    if isinstance(expr, N.TupleExpr):
        return 'tuple'
    if isinstance(expr, (N.StringLiteral, N.TstringLiteral)):
        return 'p'
    if isinstance(expr, N.FloatLiteral):
        return 'd'
    if isinstance(expr, N.BoolLiteral):
        return 'b'
    if isinstance(expr, N.IntLiteral):
        return 'i'
    if isinstance(expr, N.IdentExpr):
        # Membership, truthiness, length and the tag compared through `_cm_as_str` -- never
        # `env.get(name)` + `isinstance(v, str)` / `isinstance(v, tuple)`: an env value is a
        # `str | tuple` word, boxed compiled, where those isinstance tests are False and the
        # `.get()` miss is a truthy box, so a `c = p` binding came back as no kind and
        # `"-".join(c for c in s)` typed its yield slot int64_t (T3 `resolve_gen_kind r0=i`
        # with `env={c=p}`, funcs_24/flow_30). A scalar kind is ONE character; every tuple
        # marker is a pair whose first slot is its tag.
        _yk_name = _cm_as_str(expr.name)
        if _yk_name in env:
            v = env[_yk_name]
            # `isinstance(v, tuple)` is reliable compiled (verified in a standalone
            # replica); `isinstance(v, str)` and `len(v)` on this `str | tuple` word are NOT
            # (the str test is False; `len` reads a bare char* as a list and `v[0]` then
            # crashed the binary, sh21/sh22 rc=139). So: tuple test first, any other
            # non-empty value is the scalar kind string.
            if isinstance(v, tuple):
                _yk_tag = _cm_as_str(v[0])
                if _yk_tag == 'tuple':
                    # A loop variable bound from a tuple-yielding sibling
                    # generator (`for item in helper(): yield item`): the value
                    # IS a tuple, of the sibling's shape (see `_static_env`).
                    return 'tuple'
                if _yk_tag == 'list':
                    return v[1]
                # A dict local yields its POINTER word, typed as the dict: the
                # consumer declares `MojoDict *`, so `print(v)` names the dict's own
                # repr instead of spelling the address (bugs/CODEGEN_generator_
                # container_yield_value_prints_address.md, the scalar DICT case).
                if _yk_tag == 'dict':
                    return 'dict'
                return None
            # `if v:` would be a LIST-length test compiled: the `v[0]`/`v[1]`
            # reads above type `v` as `MojoList *`, so a kind string read as
            # empty and the yield lost its kind. Test the string view instead.
            _yk_kind = _cm_as_str(v)
            if _yk_kind:
                return _yk_kind
        return None
    # `entry.name` / `entry.path` after the DirEntry lowering
    # (`cpp_core._cpp_dirent_rewrite`) are these runtime calls. The runtime
    # answers a str for a str scandir and a bytes for a bytes scandir (the
    # path's kind is not known statically: a glob's `dirname` is a parameter),
    # so the value is a pointer word, like `fsencode`'s.
    if (isinstance(expr, N.CallExpr) and isinstance(expr.func, N.IdentExpr)
            and expr.func.name in ('mojo_dirent_name', 'mojo_dirent_path')):
        return 'w'
    if (isinstance(expr, N.CallExpr) and isinstance(expr.func, N.IdentExpr)
            and expr.func.name in ('mojo_bytes_from_cstr', 'mojo_bytes_from_str')):
        return 'w'          # bytes: a pointer word
    # A DIRECT `os.path.<fn>(...)` call to a runtime-implemented function.
    _opk = _os_path_call_kind(expr)
    if _opk is not None:
        return _opk
    # os.path.split/join via word runtime when args are words
    if (isinstance(expr, N.CallExpr) and isinstance(expr.func, N.MemberExpr)
            and expr.func.member == 'split' and isinstance(expr.args, (list, tuple)) and len(expr.args) == 1):
        _pk = _yield_kind(expr.args[0], env)
        if _pk == 'w':
            return ('list', 'w')
        if env and isinstance(expr.args[0], N.IdentExpr) and env.get(expr.args[0].name) == 'w':
            return ('list', 'w')
    if (isinstance(expr, N.CallExpr) and isinstance(expr.func, N.MemberExpr)
            and expr.func.member == 'join'):
        for _ja in getattr(expr, 'args', []) or []:
            _jk = _yield_kind(_ja, env)
            if _jk == 'w':
                return 'w'
        for _ja in getattr(expr, 'args', []) or []:
            if isinstance(_ja, N.IdentExpr) and env and env.get(_ja.name) == 'w':
                return 'w'
    if (isinstance(expr, N.MemberExpr) and isinstance(expr.obj, N.IdentExpr)
            and expr.member in ('name', 'path')
            and env.get(expr.obj.name) == ('dirent',)):
        return 'w'          # a str or a bytes word, as the runtime call is (see above)
    if isinstance(expr, N.MemberExpr) and isinstance(expr.obj, N.IdentExpr) \
            and expr.obj.name == 'self':
        return env.get(f'self.{expr.member}')
    if isinstance(expr, N.SubscriptExpr) and isinstance(expr.obj, N.IdentExpr):
        v = env.get(expr.obj.name)
        if isinstance(v, tuple) and v[0] == 'list':
            return v[1]
        return None
    # `pattern[:0]` on a str-kinded local is a str (Lib/glob.py's `_glob2`
    # yields exactly that). A slice of a list-local is a list, not a scalar,
    # so only the 'p' kind is answered here.
    if isinstance(expr, N.SliceExpr) and isinstance(expr.obj, N.IdentExpr):
        if env.get(expr.obj.name) == 'p':
            return 'p'
        # A slice of a name whose kind is unknown is a sequence the SAME KIND as
        # the name (a str, a bytes, a list): a pointer word, never a float, so it
        # can travel as a tagged word without boxing.
        # Membership first: compiled, a `.get` miss on this str|tuple dict is the
        # int 0, which is not found in `(None, 'w')`.
        _sliced = _cm_as_str(expr.obj.name)
        if _sliced not in env or env[_sliced] in (None, 'w'):
            return 'w'
        return None
    # `os.fspath(x)` / `fsencode(x)`: a str or bytes -- a pointer word.
    if (isinstance(expr, N.CallExpr)
            and ((isinstance(expr.func, N.IdentExpr) and expr.func.name in ('fspath', 'fsencode', 'fsdecode'))
                 or (isinstance(expr.func, N.MemberExpr)
                     and isinstance(expr.func.obj, N.IdentExpr) and expr.func.obj.name == 'os'
                     and expr.func.member in ('fspath', 'fsencode', 'fsdecode')))):
        return 'w'
    # `next(it)` / `next(it, default)` where `it` was bound by
    # `it = iter(<list-local>)` — the element kind carried onto `it` in
    # `_static_env` (as a ('list', kind) entry) is this expression's kind.
    if (isinstance(expr, N.CallExpr) and isinstance(expr.func, N.IdentExpr)
            and expr.func.name == 'next' and expr.args
            and isinstance(expr.args[0], N.IdentExpr)):
        v = env.get(expr.args[0].name)
        if isinstance(v, tuple) and v[0] == 'list':
            return v[1]
        return None
    # A builtin scalar CONSTRUCTOR call yields exactly the kind it returns
    # (`bool(x)` is a 0/1, `float(x)` a double, ...), and a call to a
    # same-module `def` that states its return type does too -- see
    # `_callee_return_kind`, which both this and `_argkind` and
    # `_static_env` now share so the three cannot disagree about the same
    # expression. Only a BARE name is matched, so `x.bool()` / `self.flag()`
    # are not.
    if isinstance(expr, N.CallExpr) and isinstance(expr.func, N.IdentExpr):
        return _callee_return_kind(expr, env)
    # A str METHOD CALL on a string receiver (`'ab'.upper()`, `t.lower()`,
    # `s.replace(a, b).upper()`) is a string. The method set is the shared
    # `_STR_RETURNING_METHODS` (the same table `module_shared` and
    # `module_gen` consult), and the receiver must itself be a string kind,
    # so `x.upper()` on an int or a user struct is not claimed here.
    if (isinstance(expr, N.CallExpr) and isinstance(expr.func, N.MemberExpr)
            and expr.func.member in gimple_ctypes._STR_RETURNING_METHODS
            and _yield_kind(expr.func.obj, env) == 'p'):
        return 'p'
    if isinstance(expr, N.TernaryExpr):
        tk, ek = _yield_kind(expr.then_val, env), _yield_kind(expr.else_val, env)
        if tk == ek:
            return tk
        if 'w' in (tk, ek):
            return 'w'
        if 'p' in (tk, ek):
            return 'p'
        if 'd' in (tk, ek):
            return 'd'
        return None
    if isinstance(expr, N.BinaryOp):
        # A COMPARISON is a bool by Python's own typing, whatever it compares
        # -- checked BEFORE the operand widening below, because
        # `yield a == b` over two strings would otherwise widen to 'p' and
        # hand the consumer a `char *` slot holding 0/1. `_YIELD_CMP_OPS` is
        # `gimple_ctypes._CMP_OPS` minus 'and'/'or': those two are in the
        # set only because the same table also drives statement-condition
        # dispatch, and real Python `and`/`or` return the selected OPERAND,
        # never a bare bool (`resolve_shared._quick_type` makes exactly this
        # exclusion for ordinary variable typing). 'in'/'not in' are the
        # documented `_CMP_OPS` gap there, added back because they are
        # unambiguously bool.
        if expr.op in _YIELD_CMP_OPS or expr.op in ('in', 'not in'):
            return 'b'
        lk, rk = _yield_kind(expr.left, env), _yield_kind(expr.right, env)
        if expr.op in ('or', 'and') and lk in ('p', 'w') and rk in ('p', 'w'):
            # `dirname or basename`: the selected OPERAND, a path word
            return 'w' if 'w' in (lk, rk) else 'p'
        if 'p' in (lk, rk):
            return 'p'
        if 'd' in (lk, rk):
            return 'd'
        # Python's `/` is TRUE division: the emitter lowers it to a DOUBLE
        # division whenever both operands are plain signed C integers
        # (`gimple_ctypes._true_div_cotype`, the one rule the estimator, the
        # augmented-assignment type and the emitter itself share), so the
        # yield slot has to be that same double or the value is truncated on
        # the way out -- `yield (lambda x: x / 2)(5)` slotted 'i' and printed
        # 2 for 2.5 (the lambda true-division yield-kind bug, fixed
        # 2026-12-24; `exprtypes._infer_simple_expr_ctype`'s BinaryOp arm
        # already answers double for the same shape on the cpp path). In this
        # lattice the plain scalar words are 'i'/'b' -- the lattice spelling
        # of the emitter's signed-int set -- and an UNKNOWN operand is an
        # int64_t word too (an unannotated parameter or lambda local lowers
        # to one), so each operand maps to its C type and the mapped pair
        # feeds the SAME gate the emitter reads; the two cannot drift. A
        # 'p'/'w'/container operand is not a number: `/` over it is a
        # TypeError program, and it keeps the 'p' arm above or the 'i'
        # default below, exactly as before.
        if expr.op == '/':
            _lct = 'int64_t' if lk in (None, 'i') else ('_Bool' if lk == 'b' else None)
            _rct = 'int64_t' if rk in (None, 'i') else ('_Bool' if rk == 'b' else None)
            if _lct is not None and _rct is not None \
                    and gimple_ctypes._true_div_cotype('/', _lct, _rct):
                return 'd'
        return 'i'
    # `not <anything>` is a bool, and a chained comparison (`a < b < c`) is
    # one bool however it short-circuits -- the same two shapes
    # `resolve_shared._quick_type` answers `_Bool` for, so this lattice
    # stops disagreeing with ordinary variable typing about the very same
    # expression.
    if isinstance(expr, N.UnaryOp) and expr.op == 'not':
        return 'b'
    if isinstance(expr, N.CompareChain):
        return 'b'
    return None


_KIND_TO_SLOT_CTYPE = {'w': 'int64_t', 'i': 'int64_t', 'b': '_Bool', 'p': 'char *', 'd': 'double',
                       'dict': 'MojoDict *', 'list': 'MojoList *', None: 'int64_t'}


def _tuple_slot_kind(expr, env: dict | None = None) -> str | None:
    """The slot kind of one element of a tuple yield. A bare list-local
    (`yield "root", dirs`) is a 'list:<elem>' slot -- a `MojoList *` boxed by
    pointer bits, whose ELEMENT kind rides along so the consumer can read the
    list's elements. `_yield_kind` answers a bare list name with its ELEMENT
    kind (the `yield xs[i]` case), which typed the slot `char *` and made the
    consumer read the list pointer back with `mojo_list_get_str`."""
    env = env or {}
    if isinstance(expr, N.IdentExpr):
        v = env.get(expr.name)
        if isinstance(v, tuple) and v[0] == 'list':
            return f'list:{v[1] or ""}'
    return _yield_kind(expr, env)


def _generator_tuple_shapes(fn: N.FunctionDef, env: dict | None = None):
    """Per-yield-site slot-KIND tuples, or None for a non-tuple yield."""
    env = env or {}
    shapes = []
    for n in _walk(fn):
        if isinstance(n, N.YieldExpr):
            if isinstance(n.value, N.TupleExpr):
                shapes.append(tuple(_tuple_slot_kind(e, env) for e in n.value.elements))
            elif isinstance(n.value, N.IdentExpr):
                # `yield item` where `item` was bound by a single-target
                # loop over a tuple-yielding sibling: the site's shape is
                # the sibling's slot kinds, carried on the env marker
                # (see `_static_env`). Any other bare name is not provably
                # a tuple, so the yield keeps refusing as a non-tuple.
                v = env.get(n.value.name)
                if isinstance(v, tuple) and len(v) >= 2 and v[0] == 'tuple':
                    shapes.append(tuple(v[1]))
                else:
                    return None
            else:
                return None
    return shapes or None


def _generator_tuple_unify(shapes):
    """Return the max-width compatible slot-KIND list, or None.

    One `str` per slot, '' for a slot whose kind is unknown (every yield site
    gave it None). A list of plain `str`s and typed reads (`x: str = row[i]`)
    on purpose: a slot kind is a `str` or None, a kind-mixed tuple/list hands
    its str slots back as BOXES, and a boxed kind used as a dict key
    (`_KIND_TO_SLOT_CTYPE[<box>]`) was a KeyError('\x01') self-hosted, which
    dropped every module with a generator yielding `('tag', x, None)` tuples
    (fire_compiler's `_mlir_child_scopes`, elaborate.py)."""
    if not shapes:
        return None
    ar = 0
    for s in shapes:
        if len(s) > ar:
            ar = len(s)
    out: list = []
    for i in range(ar):
        _slot: str = ''
        for s in shapes:
            # Typed row and read: an untyped `s[i]` hands the str back as a BOX
            # self-hosted, and collecting boxes in a list to read one back gave
            # a KeyError of a stray byte for `yield nm, x` in a `for nm in` loop.
            row: list[str] = s
            if i < len(row):
                _kk: str = row[i]
                if _kk:
                    if _slot and _slot != _kk:
                        return None
                    _slot = _kk
        out.append(_slot)
    return out


def _generator_tuple_slots(fn: N.FunctionDef, env: dict | None = None):
    """Return compatible max-width tuple slot C types, or None."""
    shapes = _generator_tuple_shapes(fn, env)
    if shapes is None:
        return None
    kinds = _generator_tuple_unify(shapes)
    if kinds is None:
        return None
    slots = []
    for _ki in range(len(kinds)):
        # Typed read of the slot kind (see `_generator_tuple_unify`): '' is the
        # unknown kind. The compares are on a TYPED `str`, since an untyped
        # `k == 'tuple'` compares addresses.
        _ks: str = kinds[_ki]
        if _ks.startswith('list:'):
            # A list-valued element: its MojoList * pointer bits, read back
            # as the list itself (`_emit_generator_tuple_unpack`).
            slots.append('MojoList *')
            continue
        if _ks == 'tuple':
            # A nested tuple literal in a slot (Lib/modulefinder.py's
            # `yield "store", (name,)` / `yield "relative_import", (level,
            # fromlist, name)`): boxed as its own `[tag, word, ...]` pair
            # list, carrying a runtime TYPE TAG per element (see
            # `_tagged_nested_box` / runtime/fire_coro_gen.c's MOJO_TAG_*).
            # `_generator_nested_slots` records which slots are tagged, and
            # `_emit_generator_tuple_unpack` converts the box ONCE into an
            # ordinary tuple value (`mojo_tagged_tuple_unbox`), so every
            # consumer of the slot sees a plain Python tuple. The inner arity
            # MAY differ across sites (`(name,)` vs `(level, fromlist,
            # name)`) -- the tag is what makes that safe.
            slots.append('MojoList *')
            continue
        if len(_ks) == 0:
            slots.append('int64_t')
        else:
            slots.append(_cm_as_str(_KIND_TO_SLOT_CTYPE[_ks]))
    return slots


def _generator_tuple_slot_elems(fn: N.FunctionDef, env: dict | None = None):
    """Per-slot element C type for a list-valued slot (`'list:<elem>'`, see
    `_tuple_slot_kind`), aligned with `_generator_tuple_slots`'s result; None
    for every other slot. None when the tuple shape is inconsistent (same
    refusal conditions as `_generator_tuple_slots`)."""
    shapes = _generator_tuple_shapes(fn, env)
    if shapes is None:
        return None
    kinds = _generator_tuple_unify(shapes)
    if kinds is None:
        return None
    out: list = []
    for _ki in range(len(kinds)):
        _ks: str = kinds[_ki]
        _picked = False
        if _ks.startswith('list:'):
            _inner: str = _ks[len('list:'):]
            _ct: str = 'int64_t'
            if _inner and _inner in _KIND_TO_SLOT_CTYPE:
                _ct = _cm_as_str(_KIND_TO_SLOT_CTYPE[_inner])
            out.append(_ct)
            _picked = True
        if not _picked:
            out.append(None)
    return out


def _generator_nested_slots(fn: N.FunctionDef, env: dict | None = None):
    """Per-slot bool aligned with `_generator_tuple_slots`'s result: True
    where that slot is a nested TUPLE (a tagged nested-tuple box, not an
    ordinary list-valued slot). None when the tuple shape is inconsistent
    (same refusal conditions as `_generator_tuple_slots`)."""
    shapes = _generator_tuple_shapes(fn, env)
    if shapes is None:
        return None
    kinds = _generator_tuple_unify(shapes)
    if kinds is None:
        return None
    out: list = []
    for _ki in range(len(kinds)):
        _ks: str = kinds[_ki]
        out.append(_ks == 'tuple')
    return out


def _yield_nodes_of(fn: N.FunctionDef) -> list:
    """Every `YieldExpr`/`YieldFromExpr` lexically inside `fn`, not inside a
    nested `def`/`lambda`/comprehension — a yield there belongs to a different
    scope, exactly the nesting rule `fire_compiler._scan_yield_bearing` uses for
    `is_generator`. Own stack-based walk (the shared `_walk` cannot express "skip
    this subtree, keep the rest").

    An EAGER list, not a generator: this module is in the self-host closure and
    the compiler's own generators must be ones the A3 pass (this very module)
    claims, and a module that holds one it cannot lower is refused whole
    (`test_selfhost.py::closure_coroutines_are_lowerable`; the same fix as
    `_walk_lists`)."""
    found = []
    stack = list(getattr(fn, 'body', None) or [])
    while stack:
        cur = stack.pop()
        if isinstance(cur, (N.FunctionDef, N.LambdaExpr, N.Comprehension)):
            # A different scope: whatever yields live there do not belong to
            # `fn`. (A comprehension nested in `fn` containing a yield is a
            # SyntaxError in real Python anyway; either way it is not
            # `fn`'s yield.)
            continue
        if isinstance(cur, (N.YieldExpr, N.YieldFromExpr)):
            found.append(cur)
            continue
        d = getattr(cur, '__dict__', None)
        if not d:
            continue
        for v in d.values():
            if isinstance(v, list):
                stack.extend(x for x in v if hasattr(x, '__dict__'))
            elif hasattr(v, '__dict__'):
                stack.append(v)
    return found


def _yields_provably_nontuple(fn: N.FunctionDef, defs_by_name: dict | None = None) -> bool:
    """True iff every `yield` DIRECTLY in `fn` yields a provably NON-tuple
    value and there is no `yield from` at all.

    The one generator fact the pipeline's own multi-slot refusal needs
    before codegen (and therefore `_generator_value_kind` /
    `tuple_slot_ctypes`) exists to answer it. This is deliberately a NARROW
    and conservative predicate, never an approximation of the full
    tuple-shape analysis: anything this does not prove non-tuple — a tuple
    literal anywhere, any `yield from` — returns False and the caller defers
    to codegen's own, better-informed refusal. A `True` here is the exact
    condition under which codegen's `tuple_slot_ctypes` is None for every
    binding of this function (the value slot cannot be tuple-shaped because
    no yield is tuple-shaped), so a caller can refuse on it without ever
    refusing a program codegen would have accepted.

    A `yield` of a name bound by a single-target loop over a sibling
    generator that itself yields a tuple literal is NOT provably
    non-tuple: relaying the loop variable re-yields the sibling's tuples
    (`for item in helper(): yield item`), which codegen types from the
    sibling's shape (see the ('tuple', slots) marker in `_static_env`).
    `defs_by_name` is the module census the caller already built; without
    it the relay shape is not recognised and the predicate keeps its
    previous answer."""
    tuple_bound: set = set()
    if defs_by_name:
        for n in _walk(fn):
            if not (isinstance(n, N.ForStmt)
                    and isinstance(n.iterable, N.CallExpr)
                    and isinstance(n.iterable.func, N.IdentExpr)):
                continue
            tnames = for_target_names(n.target)
            if len(tnames) != 1:
                continue
            for cand in defs_by_name.get(n.iterable.func.name, ()):
                if not (getattr(cand, 'is_generator', False)
                        and not getattr(cand, 'is_async', False)):
                    continue
                if any(isinstance(y, N.YieldExpr)
                       and isinstance(y.value, N.TupleExpr)
                       for y in _yield_nodes_of(cand)):
                    tuple_bound.add(tnames[0])
                    break
        # A plain copy of a tuple-bound name (`y = item`) carries the
        # tuple to the copy; grow to a fixpoint over the body's assigns.
        changed = True
        while changed:
            changed = False
            for n in _walk(fn):
                if (isinstance(n, N.AssignStmt)
                        and isinstance(n.target, N.IdentExpr)
                        and isinstance(n.value, N.IdentExpr)
                        and n.value.name in tuple_bound
                        and n.target.name not in tuple_bound):
                    tuple_bound.add(n.target.name)
                    changed = True
    saw_yield = False
    for n in _yield_nodes_of(fn):
        if isinstance(n, N.YieldFromExpr):
            return False
        saw_yield = True
        if isinstance(n.value, N.TupleExpr):
            return False
        if (isinstance(n.value, N.IdentExpr)
                and n.value.name in tuple_bound):
            return False
    return saw_yield


def multi_slot_comprehension_refusal(target: str, callee: str) -> RuntimeError:
    """The RuntimeError `_compr_generator_loop` raises for a multi-slot
    comprehension target over a generator whose yield arity is not a tuple,
    built in ONE place so the pipeline pre-pass
    (`refuse_multi_slot_target_over_nontuple_generator`) and the codegen
    raise the IDENTICAL diagnostic — which of the two noticed first must not
    change the message a program receives (a stage lowering happening to
    preempt another is not a reason for a user to see two different errors
    for one program)."""
    return RuntimeError(
        "cannot compile a multi-slot comprehension target over a "
        f"generator whose yield arity is not a tuple (`{target} "
        f"for {target} in {callee}(...)`): the generator "
        "yields one value per resume, and unpacking that value needs a "
        "runtime iterator protocol this scalar generator model does "
        "not have")


def multi_slot_for_refusal(target: str, callee: str) -> RuntimeError:
    """The `for`-statement twin of `multi_slot_comprehension_refusal`, and
    built in one place for the same reason: `_gen_for_generator_iter` raises
    it in codegen and the pipeline pre-pass
    (`refuse_multi_slot_target_over_nontuple_generator`) raises it earlier,
    before a body reading an undeclared name can preempt it with
    `unknown_decl_check`'s own, less specific message."""
    return RuntimeError(
        "cannot compile a multi-slot `for` target over a generator "
        f"whose yield arity is not a tuple (`for {target} in "
        f"{callee}(...)`): the generator yields one value per resume, and "
        "unpacking that value needs a runtime iterator protocol this scalar "
        "generator model does not have")


def _nontuple_generator_callee(defs_by_name: dict, target, iterable,
                               shadowed=frozenset()):
    """The bare callee name when `iterable` calls a module-level generator of
    THIS module and `target` is a real multi-slot tuple target over it — the
    shape whose lowering this scalar generator model does not have, and which
    both consumers (`Comprehension` and `ForStmt`) refuse by name. None when
    the shape is not provable, so the caller defers to codegen's own refusal.

    The three provisos are what make a refusal here safe rather than an
    approximation of codegen's `tuple_slot_ctypes`:

      * the callee's name is not `shadowed` — bound by an enclosing FUNCTION
        scope (`_scope_bound_names`), so the call does not necessarily reach
        a module-level def at all (a nested `def`, a parameter, a local). A
        superset set is the safe direction: a name wrongly counted as
        shadowed only loses the refusal and leaves it to codegen;
      * the target is a REAL multi-slot tuple target (the `(a,)` / `a,`
        1-tuple spelling binds ONE name and is not it);
      * every candidate under the callee's name is a generator whose yields
        are all provably non-tuple (`_yields_provably_nontuple`). An imported
        generator, a method, a `yield from` chain, or one tuple-shaped yield
        anywhere defers to codegen — the same behavior as before this pass
        existed."""
    if not isinstance(target, str):
        return None
    stripped = target.strip()
    if not for_target_is_tuple(stripped):
        return None
    if _single_loop_target_name(stripped) is not None:
        # The `(a,)` / `a,` 1-tuple spelling binds ONE name.
        return None
    if not (isinstance(iterable, N.CallExpr)
            and isinstance(iterable.func, N.IdentExpr)):
        return None
    if iterable.func.name in shadowed:
        return None
    candidates = [c for c in defs_by_name.get(iterable.func.name, ())
                  if getattr(c, 'is_generator', False)
                  and not getattr(c, 'is_async', False)]
    if candidates and all(_yields_provably_nontuple(c, defs_by_name) for c in candidates):
        return iterable.func.name
    return None


def _scoped_nodes(node, shadowed: frozenset, out: list) -> list:
    """`(node, shadowed_names)` for `node` and every AST descendant, one SCOPE
    at a time. A `FunctionDef`'s body is walked with the names ITS scope binds
    (`_scope_bound_names`) added to `shadowed`, so a call through a name the
    enclosing function rebinds — a nested `def` of the same name, a parameter,
    a local — is never read as a call of the module-level def of that name.

    An eager list, not a generator, for the self-host reason
    `_yield_nodes_of` records (this module is in the compiler's own closure
    and must be lowerable by its own A3 pass)."""
    own = (frozenset(_scope_bound_names(node))
           if isinstance(node, N.FunctionDef) else frozenset())
    inner = shadowed | own
    for n in _walk(node, stop_at_defs=True):
        if n is not node and isinstance(n, N.FunctionDef):
            _scoped_nodes(n, inner, out)
            continue
        out.append((n, inner))
    return out


def refuse_multi_slot_target_over_nontuple_generator(stmts: list) -> None:
    """Refuse, BEFORE the unknown-declaration pass can report a derived
    symptom, the multi-slot generator shapes codegen refuses by name: a
    comprehension clause target or a `for` statement target that unpacks over
    a generator of THIS module whose every yield is provably one non-tuple
    value per resume.

    `unknown_decl_check.check_module` runs earlier in the pipeline than the
    codegen that owns these refusals, so an expression reading an undeclared
    name — `print([x for a, b in g()])`, or `for a, b in g(): print(x)` —
    used to reach that pass first and die with its own, less specific `use of
    unknown declaration 'x'`, never reaching the arity refusal the shape
    deserves. This pass answers the arity question at the stage where it can
    still answer it, and only for shapes `_nontuple_generator_callee` can
    prove.

    A comprehension raises the shared `multi_slot_comprehension_refusal`, a
    `for` statement the shared `multi_slot_for_refusal`; returns None when
    nothing matches. `async for` is skipped: it is lowered through
    `cpp_async`, not `_gen_for_generator_iter`, so this pass has no proven
    refusal to share with it."""
    defs_by_name: dict = {}
    for st in stmts or []:
        if isinstance(st, N.FunctionDef):
            defs_by_name.setdefault(str(st.name), []).append(st)
    if not defs_by_name:
        return
    nodes: list = []
    root_shadowed: frozenset = frozenset()
    for st in stmts or []:
        _scoped_nodes(st, root_shadowed, nodes)
    for node, shadowed in nodes:
        if isinstance(node, N.Comprehension):
            for clause in getattr(node, 'generators', None) or []:
                target = getattr(clause, 'target', None)
                callee = _nontuple_generator_callee(
                    defs_by_name, target, getattr(clause, 'iterable', None),
                    shadowed)
                # Truthiness, not `is not None`: this helper's declined
                # answer is the bare word 0 in the compiled compiler (its
                # return is `str | None` spelled as one word), which
                # `is not None` reads as PRESENT -- measured: every
                # function-scope `for` in a module with any def raised the
                # refusal here while the reference declined it. A callee
                # name is never empty, so truthiness is the same test in
                # the reference and the right one compiled.
                if callee:
                    raise multi_slot_comprehension_refusal(target, callee)
        elif (isinstance(node, N.ForStmt)
              and not getattr(node, 'is_async', False)):
            target = node.target
            callee = _nontuple_generator_callee(
                defs_by_name, target, getattr(node, 'iterable', None),
                shadowed)
            # Truthiness for the same erased-None reason as the
            # comprehension twin above.
            if callee:
                raise multi_slot_for_refusal(target, callee)


def _conflicting_names_in(expr, env: dict | None) -> list:
    """The names in `expr`'s VALUE position that `_static_env` recorded as
    CONFLICTING (a local rebound to values of incompatible kinds -- see the
    marker there). A name whose value is read through the expression counts;
    one that is only consulted for a result that is a bool regardless of its
    kind does not (`r < 3` is a bool whatever `r` holds), so comparisons are
    not descended into. Returns the names, empty when there are none."""
    env = env or {}
    if expr is None:
        return []
    if isinstance(expr, N.IdentExpr):
        v = env.get(expr.name)
        if isinstance(v, tuple) and v[0] == 'conflict':
            return [expr.name]
        return []
    if isinstance(expr, N.TernaryExpr):
        return (_conflicting_names_in(expr.then_val, env)
                + _conflicting_names_in(expr.else_val, env))
    if isinstance(expr, N.BinaryOp):
        if expr.op in _YIELD_CMP_OPS or expr.op in ('in', 'not in'):
            return []
        return (_conflicting_names_in(expr.left, env)
                + _conflicting_names_in(expr.right, env))
    if isinstance(expr, N.UnaryOp):
        return _conflicting_names_in(expr.operand, env)
    return []


def _scope_defs(module_stmts=None) -> list:
    """Every function body a module-level reference can sit in: the top-level
    `def`s and the methods of top-level structs. `module_stmts` defaults to the
    module being lowered (`_MODULE_STMTS`)."""
    scopes = []
    for st in (_MODULE_STMTS if module_stmts is None else module_stmts):
        if isinstance(st, N.FunctionDef):
            scopes.append(st)
        elif isinstance(st, N.StructDef):
            for m in (getattr(st, 'methods', None) or []):
                scopes.append(m)
    return scopes


def _is_name(x, name: str) -> bool:
    return isinstance(x, N.IdentExpr) and x.name == name


class _ParamFlow:
    """Whole-module index answering one question for the tagged-generator
    decision (`_tagged_consumers_ok`): when the generator `name`'s call is
    passed as a positional argument to a plain module-level `def`, does the
    callee read that PARAMETER only through the boxed consumers (`for`, `list()`,
    a comprehension, `next()`), either directly or by passing it on to another such
    `def`? Built lazily, once per query, because the walk is whole-module.

    The rule is conservative on purpose. The parameter's value must be the
    tagged generator at EVERY call site of the callee (an unrelated value at
    any call site, a `*`-unpack, a keyword, a bare reference to the callee as a
    value, or a nested `def` in the caller all answer False), and every use of
    the parameter in the callee must be one of the accepted consumers
    (`for`, `list()`, a comprehension, `next(it)` / `next(it, default)`, or a
    pass-on). `next()` is accepted because the callee's generator api is seeded
    from the call site, so its result is tagged like the caller's `next()`.
    """

    def __init__(self, name: str, module_stmts=None):
        module_stmts = _MODULE_STMTS if module_stmts is None else module_stmts
        self.name = name
        self.defs: dict = {}
        for st in module_stmts:
            if (isinstance(st, N.FunctionDef)
                    and not getattr(st, 'is_generator', False)
                    and not getattr(st, 'is_async', False)):
                self.defs.setdefault(st.name, []).append(st)
        self.caller: dict = {}      # id(CallExpr) -> enclosing scope def (or None)
        self.sites: dict = {}       # callee name -> [CallExpr with IdentExpr func]
        self.refs: dict = {}        # IdentExpr name -> occurrence count
        self._nested: set = set()   # ids of scope defs that contain a nested def
        for sc in _scope_defs(module_stmts):
            for n in _walk(sc):
                if n is not sc and isinstance(n, N.FunctionDef):
                    self._nested.add(id(sc))
                self._index(sc, n)
        for st in module_stmts:
            if isinstance(st, (N.FunctionDef, N.StructDef)):
                continue
            for n in _walk(st):
                self._index(None, n)

    def _index(self, scope, n):
        if isinstance(n, N.CallExpr):
            self.caller[id(n)] = scope
            if isinstance(n.func, N.IdentExpr):
                self.sites.setdefault(n.func.name, []).append(n)
        elif isinstance(n, N.IdentExpr):
            self.refs[n.name] = self.refs.get(n.name, 0) + 1

    def _has_plain(self, fname: str) -> bool:
        # An explicit flag: `_plain`'s `None` is an erased word self-hosted, so
        # `_plain(..) is None` cannot be trusted there.
        return len(self.defs.get(fname) or []) == 1

    def _plain(self, fname: str):
        """The one plain module-level def named `fname`, or None (absent,
        duplicated, or a generator/async def)."""
        ds = self.defs.get(fname) or []
        return ds[0] if len(ds) == 1 else None

    def _sites_of(self, fname: str) -> list:
        """Every call of `fname`, or [] when `fname` is also referenced
        other than as the func of a call (passed as a value, rebound). Typed
        `list`: an untyped None is an erased word self-hosted, and callers test
        truthiness only."""
        calls: list = self.sites[fname] if fname in self.sites else []
        nrefs: int = self.refs[fname] if fname in self.refs else 0
        if nrefs != len(calls):
            return []
        return calls

    @staticmethod
    def _rebinds(fd, pname: str) -> bool:
        for n in _walk(fd):
            for t in ([getattr(n, 'target', None)] + list(getattr(n, 'targets', None) or [])):
                if t == pname or _is_name(t, pname):
                    return True
        return False

    def source_ok(self, fd: N.FunctionDef, pidx: int, visiting: set) -> bool:
        """True when parameter `pidx` of plain def `fd` is the tagged generator
        at every call site of `fd`, and is consumed boxed inside `fd`."""
        return self.sources_ok(fd, pidx, visiting, consumed=True) == 'fed'

    def boxed_consumer_ok(self, fd: N.FunctionDef, pidx: int, visiting: set) -> bool:
        """True when `fd`'s parameter `pidx` is never fed a non-generator value
        and is consumed boxed. Unlike `source_ok` this does not require a real
        `g(...)` to reach it: inside `use_ok`, a pass-through whose only way
        back is a cycle already on the path (`'cycle'`) is no obstacle, because
        the cycle's own sources are decided at the top of the chain. Requiring
        'fed' here made `inner(it)` inside `use(it)` look unconsumable whenever
        `use` was reached from `inner`'s own check, refusing
        `use(g())` -> `inner(it)` (test_gimple_generator_runner.py)."""
        return self.sources_ok(fd, pidx, visiting, consumed=True) is not False

    def sources_ok(self, fd: N.FunctionDef, pidx: int, visiting: set, consumed: bool):
        """The source half of `source_ok`: the tagged generator at every call
        site of `fd`. With `consumed` it also requires the boxed-consumer check
        in `fd`'s body (`use_ok`). The per-kind split asks the source half alone:
        a callee that is not yet split can fail the consumer check only through
        a call site the split is about to separate.

        Returns False when some call site is not the generator, else one of:
          'fed'    a call site reaches a real `g(...)` through the pass-throughs;
          'cycle'  every site is a pass-through and the only way back is a
                   cycle already on the path, so no site hands in the generator.
        Only 'fed' makes `source_ok` true. `visiting` is the path of
        `(callee, parameter, consumed)` keys being answered right now: a key
        met again on that path is a cycle, and it is popped when its answer is
        returned, so the same callee reached by two sibling paths is answered
        from each path rather than from whichever ran first."""
        key = (fd.name, pidx, consumed)
        if key in visiting:
            return 'cycle'
        visiting.add(key)
        try:
            return self._sources_ok(fd, pidx, visiting, consumed)
        finally:
            visiting.discard(key)

    def _sources_ok(self, fd: N.FunctionDef, pidx: int, visiting: set, consumed: bool):
        if (fd.comptime_params or fd.kwonly or pidx >= len(fd.params)
                or fd.params[pidx][0].startswith('*')):
            return False
        pname = fd.params[pidx][0]
        sites = self._sites_of(fd.name)
        if not sites:
            return False
        fed = False
        for c in sites:
            if any(isinstance(a, N.UnaryOp) and a.op in ('*', '**') for a in c.args) \
                    or c.kwargs or pidx >= len(c.args):
                return False
            a = c.args[pidx]
            if (isinstance(a, N.CallExpr) and isinstance(a.func, N.IdentExpr)
                    and a.func.name == self.name):
                fed = True
                continue
            if isinstance(a, N.IdentExpr):
                r = self.passed_from_source(c, a.name, visiting, consumed)
                if not r:
                    return False
                fed = fed or r == 'fed'
                continue
            return False
        if consumed and not self.use_ok(fd, pname, visiting):
            return False
        return 'fed' if fed else 'cycle'

    def passed_from_source(self, call, aname: str, visiting: set,
                           consumed: bool = True):
        """False when the argument `aname` of `call` is not a pass-through: the
        caller hands on ITS OWN parameter `aname`, and that parameter is itself
        the tagged generator at every call site of the caller. Otherwise the
        `sources_ok` answer for that parameter: 'fed' or 'cycle' (see there)."""
        caller = self.caller.get(id(call))
        if (caller is None or id(caller) in self._nested
                or caller.comptime_params
                or getattr(caller, 'is_generator', False)
                or getattr(caller, 'is_async', False)
                or self._rebinds(caller, aname)):
            return False
        q = [i for i, p in enumerate(caller.params) if p[0] == aname]
        return len(q) == 1 and self.sources_ok(caller, q[0], visiting, consumed)

    def use_ok(self, fd: N.FunctionDef, pname: str, visiting: set) -> bool:
        if self._rebinds(fd, pname):
            return False
        ok_ids = set()
        for n in _walk(fd):
            if isinstance(n, N.ForStmt) and _is_name(n.iterable, pname):
                ok_ids.add(id(n.iterable))
            elif isinstance(n, N.Generator) and _is_name(n.iterable, pname):
                ok_ids.add(id(n.iterable))
            elif (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                    and n.func.name == 'list' and len(n.args) == 1
                    and _is_name(n.args[0], pname)):
                ok_ids.add(id(n.args[0]))
            elif (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                    and n.func.name == 'next' and 1 <= len(n.args) <= 2
                    and _is_name(n.args[0], pname)):
                # `next(it)` / `next(it, default)`: the callee's api is seeded
                # from the call site (emit_funcs `_param_generator_api`), so
                # `_lower_generator_next` tags the word (see docstring above).
                ok_ids.add(id(n.args[0]))
            elif isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr) \
                    and n.func.name != pname:
                # Typed view (not the untyped `_plain` word): `h.params` below
                # went through `_mojo_dispatch_getattr` and raised
                # AttributeError self-hosted (funcs/22_gen_with_args).
                if not self._has_plain(n.func.name):
                    continue
                h: N.FunctionDef = N._as_funcdef_node(self._plain(n.func.name))
                for q, a in enumerate(n.args):
                    if _is_name(a, pname) and q < len(h.params) \
                            and self.boxed_consumer_ok(h, q, visiting):
                        ok_ids.add(id(a))
        for n in _walk(fd):
            if isinstance(n, N.IdentExpr) and n.name == pname and id(n) not in ok_ids:
                return False
        return True

    def passes_generator(self, call) -> list:
        """The argument nodes of `call` that are the tagged generator's call
        AND reach a boxed-consumer parameter of their callee. Empty when none."""
        if not isinstance(call.func, N.IdentExpr):
            return []
        if call.kwargs or not self._has_plain(call.func.name):
            return []
        h: N.FunctionDef = N._as_funcdef_node(self._plain(call.func.name))
        out = []
        for i, a in enumerate(call.args):
            if (isinstance(a, N.CallExpr) and isinstance(a.func, N.IdentExpr)
                    and a.func.name == self.name
                    and i < len(h.params)
                    and self.source_ok(h, i, set())):
                out.append(a)
        return out


def _ca_binding_names(node) -> set:
    return gimple_exprtypes._binding_node_names(node)


def _struct_tagged_consumers_ok(name: str, module_stmts=None) -> bool:
    """True when every reference to the module-level generator `name` is the
    iterable of a `for` loop (`for item in name(...)`), and nothing else.

    The struct-tagged value slot (see cpp_async._cpp_tag_struct_yield_sites) is
    a box a `for` loop binds and a `match` class pattern reads. `list()`,
    `next()`, a comprehension, `yield from` and a bound handle would each read
    the box's address as if it were the value, so a generator reached any other
    way keeps its refusal. Stricter than `_tagged_consumers_ok`, which accepts
    those boxed-word consumers because scalar boxes render themselves.

    A generator that ESCAPED as a value (a MOVED escaping generator's
    `_ESC_MOVED` trampoline `def inner(*__esc_a, **__esc_kw)`, or a nested
    generator that stayed nested because it reads sibling helpers) additionally
    accepts: references to the moved name inside that trampoline
    (plumbing), and bare value references to the generator/trampoline name
    that flow -- constructor argument -> `__init__` parameter ->
    `self.<attr>` -- into an attribute whose every read in the module is
    the callable of a `for` loop's iterable (`for part in
    obj.part_iter(...)`, summarize_stats' shape). Anything else keeps the
    refusal."""
    mod = _MODULE_STMTS if module_stmts is None else module_stmts
    nodes = [n for st in mod for n in _walk(st)]
    ok_refs = set()
    for n in nodes:
        if (isinstance(n, N.ForStmt) and isinstance(n.iterable, N.CallExpr)
                and isinstance(n.iterable.func, N.IdentExpr)
                and n.iterable.func.name == name):
            ok_refs.add(id(n.iterable.func))
    if all(id(n) in ok_refs for n in nodes
           if isinstance(n, N.IdentExpr) and n.name == name):
        return True
    moved = _ESC_MOVED.get(name)
    if moved is not None:
        outer_id, outer_name, inner_name = moved
    else:
        # Not moved (a nested generator the escaping lowering left in place,
        # e.g. one reading sibling helpers as values): its own name is the
        # value consumers store, so the flow check below runs on it with no
        # enclosing-def constraint.
        outer_id, outer_name, inner_name = None, None, name
    # Scoped walk: (node, enclosing FunctionDef tuple).
    scoped: list = []

    def _is_node(v) -> bool:
        # Not `getattr(type(v), '__dataclass_fields__')`: see cpp_core's walks.
        return len(N._ast_field_names(v)) > 0

    def _visit(node, scope):
        if not _is_node(node):
            return
        scoped.append((node, scope))
        if isinstance(node, N.FunctionDef):
            scope = scope + (node,)
        for v in vars(node).values():
            if isinstance(v, list):
                for e in v:
                    if _is_node(e):
                        _visit(e, scope)
            elif _is_node(v):
                _visit(v, scope)

    for st in mod:
        _visit(st, ())

    def _is_trampoline(fn) -> bool:
        return [pn for pn, _ in (fn.params or [])] == ['*__esc_a', '**__esc_kw']

    for_ok_funcs = set()
    for n, _sc in scoped:
        if (isinstance(n, N.ForStmt) and isinstance(n.iterable, N.CallExpr)
                and isinstance(n.iterable.func, (N.IdentExpr, N.MemberExpr))):
            for_ok_funcs.add(id(n.iterable.func))
    # Constructor flow: struct -> {param name: attr} for `self.<attr> = <param>`.
    struct_attr_of_param: dict = {}
    for st in mod:
        if not isinstance(st, N.StructDef):
            continue
        amap: dict = {}
        for m in (st.methods or []):
            if not isinstance(m, N.FunctionDef):
                continue
            pnames = [pn.lstrip('*') for pn, _ in (m.params or [])]
            selfname = pnames[0] if pnames else 'self'
            for n2, _sc2 in scoped:
                if (isinstance(n2, N.AssignStmt)
                        and isinstance(n2.target, N.MemberExpr)
                        and isinstance(n2.target.obj, N.IdentExpr)
                        and n2.target.obj.name == selfname
                        and isinstance(n2.value, N.IdentExpr)
                        and n2.value.name in pnames[1:]):
                    amap.setdefault(n2.value.name, set()).add(n2.target.member)
        if amap:
            struct_attr_of_param[st.name] = amap
    # Enclosing-def identity of the trampoline binding: the `outer` node
    # (None for a non-moved generator, whose name binds at module level).
    def _in_outer(scope) -> bool:
        if outer_id is None:
            return True
        return any(id(d) == outer_id for d in scope)

    def _shadowed(scope) -> bool:
        # A def nested inside `outer` (after it in the scope tuple) that
        # binds the trampoline name as a parameter shadows it; with no
        # recorded outer, any enclosing def binding it as a parameter does.
        seen_outer = outer_id is None
        for d in scope:
            if outer_id is not None and id(d) == outer_id:
                seen_outer = True
                continue
            if seen_outer and inner_name in [pn.lstrip('*') for pn, _ in (d.params or [])]:
                return True
        return False

    flow_refs = set()
    flow_attrs = set()
    for n, sc in scoped:
        if not (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                and n.func.name in struct_attr_of_param):
            continue
        amap = struct_attr_of_param[n.func.name]
        # Method parameters in declaration order (self first for methods).
        _mparams = []
        for _st in mod:
            if isinstance(_st, N.StructDef) and _st.name == n.func.name:
                for _m in (_st.methods or []):
                    if isinstance(_m, N.FunctionDef) and _m.name == '__init__':
                        _mparams = [pn.lstrip('*') for pn, _ in (_m.params or [])]
        for _ai, _arg in enumerate(n.args or []):
            if _ai + 1 >= len(_mparams):
                break
            _pn = _mparams[_ai + 1]
            if (_pn in amap and isinstance(_arg, N.IdentExpr)
                    and _arg.name == inner_name and _in_outer(sc)):
                flow_refs.add(id(_arg))
                flow_attrs |= amap[_pn]
        for _kn, _kv in (getattr(n, 'kwargs', None) or []):
            if (_kn in amap and isinstance(_kv, N.IdentExpr)
                    and _kv.name == inner_name and _in_outer(sc)):
                flow_refs.add(id(_kv))
                flow_attrs |= amap[_kn]
    if not flow_attrs:
        return False
    assign_targets = set()
    for n, _sc in scoped:
        if isinstance(n, N.AssignStmt) and isinstance(n.target, N.MemberExpr):
            assign_targets.add(id(n.target))
    for n, sc in scoped:
        if isinstance(n, N.MemberExpr) and n.member in flow_attrs:
            if id(n) in assign_targets or id(n) in for_ok_funcs:
                continue
            return False
        if isinstance(n, N.IdentExpr) and n.name == name:
            if sc and _is_trampoline(sc[-1]):
                continue
            if id(n) in ok_refs or id(n) in for_ok_funcs:
                continue
            if id(n) in flow_refs and not _shadowed(sc):
                continue
            return False
        if isinstance(n, N.IdentExpr) and n.name == inner_name and _in_outer(sc):
            if _shadowed(sc):
                return False
            if id(n) in for_ok_funcs or id(n) in flow_refs:
                continue
            return False
    return True


def _tagged_consumers_ok(name: str, module_stmts=None) -> bool:
    """True when every reference to the module-level generator `name` in the
    module being lowered is a consumer that reads a tagged-word value slot as a
    BOXED word, rendered by `mojo_repr_boxed`: a `for` loop's iterable, a
    `list()` / comprehension / `yield from` of the call, and `next()` (on the
    call or on a handle bound to it, with or without a default). The `next()`
    result is marked boxed by `_lower_generator_next`. Any other use (`sum`,
    passing `g` around, `send`, ...) would read the word as a plain int64_t,
    which prints a box's ADDRESS: so a generator used that way keeps its
    refusal. `module_stmts` defaults to the module being lowered; the per-kind
    split (`_specialize_mixed_generator_callers`) asks the same question of a
    trial module before it commits to the split."""
    mod = _MODULE_STMTS if module_stmts is None else module_stmts
    for_iters = set()
    refs = []
    def _is_gcall(x):
        return (isinstance(x, N.CallExpr) and isinstance(x.func, N.IdentExpr)
                and x.func.name == name)
    # a handle bound ONCE to the generator call (`it = g(..)`) INSIDE one
    # function, every other use of that name in the same function being
    # `list(it)`, `for x in it`, a comprehension over it, `it.close()`, or
    # `with it` as a @contextlib.contextmanager handle: followed as if it were
    # the call. Scoped per function -- an unrelated `it` in another function
    # must not poison (or be mistaken for) this one.
    for fd in _scope_defs(mod):
        handles = {}
        for n in _walk(fd):
            if (isinstance(n, N.AssignStmt) and isinstance(n.target, N.IdentExpr)
                    and _is_gcall(n.value)):
                handles.setdefault(n.target.name, []).append(id(n.value))
        if not handles:
            continue
        ok_uses = set()
        for n in _walk(fd):
            if isinstance(n, N.ForStmt) and isinstance(n.iterable, N.IdentExpr) \
                    and n.iterable.name in handles:
                ok_uses.add(id(n.iterable))
            elif (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                    and n.func.name == 'list' and len(n.args) == 1
                    and isinstance(n.args[0], N.IdentExpr) and n.args[0].name in handles):
                ok_uses.add(id(n.args[0]))
            elif isinstance(n, N.Generator) and isinstance(n.iterable, N.IdentExpr) \
                    and n.iterable.name in handles:
                ok_uses.add(id(n.iterable))
            elif (isinstance(n, N.CallExpr) and isinstance(n.func, N.MemberExpr)
                    and n.func.member == 'close' and isinstance(n.func.obj, N.IdentExpr)
                    and n.func.obj.name in handles):
                ok_uses.add(id(n.func.obj))
            elif (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                    and n.func.name == 'next' and len(n.args) >= 1
                    and isinstance(n.args[0], N.IdentExpr) and n.args[0].name in handles):
                ok_uses.add(id(n.args[0]))
            elif isinstance(n, N.WithStmt):
                for _wi in n.items:
                    if (isinstance(_wi.expr, N.IdentExpr)
                            and _wi.expr.name in handles):
                        ok_uses.add(id(_wi.expr))
            elif (isinstance(n, N.MemberExpr) and isinstance(n.obj, N.IdentExpr)
                    and n.obj.name in handles
                    and n.member in ('gi_frame', 'gi_running', 'gi_code', 'gi_suspended')):
                # an attribute of the generator OBJECT: never reads the value slot
                ok_uses.add(id(n.obj))
        for hn in handles:
            if len(handles[hn]) != 1:
                continue
            n_targets = sum(1 for n in _walk(fd)
                            if isinstance(n, N.AssignStmt) and isinstance(n.target, N.IdentExpr)
                            and n.target.name == hn)
            n_bad = sum(1 for n in _walk(fd)
                        if isinstance(n, N.IdentExpr) and n.name == hn and id(n) not in ok_uses)
            if n_bad == n_targets:
                for cid in handles[hn]:
                    for_iters.add(cid)
    # A function that binds `name` as an ordinary LOCAL (`g = gen()`, a
    # parameter, a loop target) and does not itself define a nested `def name`
    # is talking about its own variable, not about this generator: its `next(g)`
    # is a read of a different object. The scan is keyed by name, so without
    # this a local of the same name in an unrelated method made every `next(g)`
    # there a "consumer" of the generator and refused a compilable program.
    shadowed = set()
    for fd in _scope_defs(mod):
        if fd.name == name:
            continue
        _defines = False
        _plain_def = False
        for _x in fd.body:
            if isinstance(_x, N.FunctionDef) and _x.name == name:
                if getattr(_x, 'is_generator', False):
                    _defines = True
                else:
                    _plain_def = True    # an ordinary nested `def name`: its calls are not this generator's
        if _defines:
            continue
        if _plain_def:
            for _sn in _walk(fd):
                shadowed.add(id(_sn))
            continue
        _bnd = set()
        for _pn, _pa in fd.params:
            _bnd.add(_pn)
        for _bn in gimple_exprtypes._walk_own_body(fd.body):
            _bnd |= _ca_binding_names(_bn)
        if name in _bnd:
            for _sn in _walk(fd):
                shadowed.add(id(_sn))
    flow = None     # built only when a generator call is passed as an argument
    bare_lines: list = []
    call_lines: dict = {}
    for st in mod:
        for n in _walk(st):
            if id(n) in shadowed:
                continue
            if isinstance(n, N.CallExpr) and any(_is_gcall(a) for a in n.args):
                # `use(g())`: the generator is handed to a plain def, whose
                # parameter must be a boxed consumer at every call site
                # (see `_ParamFlow`). Any other shape is left to the refusal.
                if flow is None:
                    flow = _ParamFlow(name, mod)
                for a in flow.passes_generator(n):
                    for_iters.add(id(a))
            if isinstance(n, N.ForStmt) and _is_gcall(n.iterable):
                for_iters.add(id(n.iterable))
            # `list(g())` / `tuple(g())` and a comprehension clause's iterable:
            # the generator is drained into a list that carries its own kinds
            # (`_generator_to_list`, `_compr_generator_loop`).
            elif (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                    and n.func.name == 'list' and len(n.args) == 1
                    and _is_gcall(n.args[0])):
                for_iters.add(id(n.args[0]))
            elif isinstance(n, N.Generator) and _is_gcall(n.iterable):
                for_iters.add(id(n.iterable))
            elif (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                    and n.func.name == 'next' and 1 <= len(n.args) <= 2
                    and _is_gcall(n.args[0])):
                # `next(g())` / `next(g(), default)`: the one-shot read of the
                # generator's first value; the tagged word is rendered through
                # the `next()` lowering's boxed result (see _lower_generator_next).
                for_iters.add(id(n.args[0]))
            elif isinstance(n, N.YieldFromExpr) and _is_gcall(n.value):
                # `yield from g()` forwards the words; the delegating generator
                # is itself tagged (its delegated kind is 'w')
                for_iters.add(id(n.value))
            elif isinstance(n, N.WithStmt):
                # `with g()` / `with g() as x:` drives a @contextlib.contextmanager
                # generator through the context-manager protocol (enter/yield
                # value/exit), not by iterating yielded values as data.
                for _wi in n.items:
                    if _is_gcall(_wi.expr):
                        for_iters.add(id(_wi.expr))
            if isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr) \
                    and n.func.name == name:
                refs.append(id(n))
                call_lines[id(n)] = getattr(n, 'line', 0)
            elif isinstance(n, N.IdentExpr) and n.name == name:
                refs.append(None)           # a bare reference (not a call)
                bare_lines.append(getattr(n, 'line', 0))
    for r in refs:
        if r is None:
            continue
        if r not in for_iters:
            from mojo.middle.types import _debug_note
            _debug_note('[coro] generator ' + repr(name) + ' has a call at line ' + repr(call_lines.get(r)) + ' that is not a tagged-word consumer')
            return False
    # bare IdentExprs: the func IdentExpr of every call is also an IdentExpr
    bare = 0
    calls = sum(1 for r in refs if r is not None)
    idents = sum(1 for r in refs if r is None)
    if idents != calls:
        from mojo.middle.types import _debug_note
        _debug_note('[coro] generator ' + repr(name) + ' is referenced other than by a consumed call; '
                    'bare references at lines ' + repr(bare_lines[:12]))
    return idents == calls


def _is_gen_call_of(x, gname: str) -> bool:
    return (isinstance(x, N.CallExpr) and isinstance(x.func, N.IdentExpr)
            and x.func.name == gname)


def _mixed_generator_callee(stmts: list, g: str):
    """The first (callee, parameter, sites) where a plain module-level `def`
    receives a generator-derived value at SOME call sites and some other value
    at the rest, and the parameter is consumed boxed in the body. The
    generator-derived sites are the generator's own call `g(...)` and a
    pass-through of a caller parameter that is `g` at every one of its call
    sites (`_ParamFlow.passed_from_source`). Returned as
    `(fd, pidx, gen_sites)`, or None."""
    flow = _ParamFlow(g, stmts)
    for fd in stmts:
        if (not isinstance(fd, N.FunctionDef) or fd.comptime_params or fd.kwonly
                or not flow._has_plain(fd.name)):
            continue
        sites: list = flow._sites_of(fd.name)
        if not sites or any(
                c.kwargs or any(isinstance(a, N.UnaryOp) and a.op in ('*', '**')
                                for a in c.args) for c in sites):
            continue
        params: list = fd.params
        for pidx in range(len(params)):
            pname: str = params[pidx][0]
            if pname.startswith('*') or any(pidx >= len(c.args) for c in sites):
                continue
            gen = [c for c in sites
                   if _is_gen_call_of(c.args[pidx], g)
                   or (isinstance(c.args[pidx], N.IdentExpr)
                       and flow.passed_from_source(c, c.args[pidx].name, set(),
                                                   consumed=False) == 'fed')]
            if not gen or len(gen) == len(sites):
                continue
            return fd, pidx, gen
    return None


def _specialize_mixed_generator_callers(stmts: list) -> list:
    """Per-kind specialization for a parameter that receives a tagged generator
    at some call sites and a different value at the others (the refusal of
    `use(g())` beside `use([1, 2])` for a None or mixed-kind `g`). `module_gen`'s parameter inference types a callee's parameter
    ONE way for every call site, so `use(g())` beside `use([1, 2])` has no
    single type to give `use`. Instead the callee is cloned as
    `<name>__<generator>`, the generator-derived call sites are rewritten to
    call the clone, and the same is done for any callee the clone passes its
    parameter on to (to a fixed point). The clones are kept for a generator only
    when `_tagged_consumers_ok` then accepts that generator on the resulting
    module; otherwise every rewrite made for it is undone and the module is
    left exactly as it was. So a module with no mixed parameter is not touched.

    Returns the module statement list with each clone inserted directly after
    its original `def`. Runs before `_register_generator_defs`, so the clones
    are ordinary single-kind functions to every later pass."""
    import copy as _copy
    gen_names = {s.name for s in stmts
                 if isinstance(s, N.FunctionDef) and getattr(s, 'is_generator', False)}
    passed = set()
    for st in stmts:
        for n in _walk(st):
            if isinstance(n, N.CallExpr):
                for a in n.args:
                    if isinstance(a, N.CallExpr) and isinstance(a.func, N.IdentExpr) \
                            and a.func.name in gen_names:
                        passed.add(a.func.name)
    if not passed:
        return stmts
    used = set()
    for st in stmts:
        for n in _walk(st):
            if isinstance(n, (N.FunctionDef, N.StructDef)):
                used.add(n.name)
            elif isinstance(n, N.IdentExpr):
                used.add(n.name)
    out = list(stmts)
    for g in sorted(passed):
        trial = list(out)
        undo = []           # (CallExpr, its previous func) to restore
        added = []
        budget = 10 * len(stmts) + 100
        while True:
            hit = _mixed_generator_callee(trial, g)
            if hit is None:
                break
            budget -= 1
            if budget < 0:
                raise RuntimeError(f"per-kind specialization of generator {g!r} "
                                   "did not reach a fixed point")
            fd, pidx, gen = hit
            clone_name = f"{fd.name}__{g}"
            while clone_name in used or any(a.name == clone_name for a in added):
                clone_name += '_'
            clone = _deep_copy_stmt(fd)
            clone.name = clone_name
            for c in gen:
                undo.append((c, c.func))
                nf = _copy.copy(c.func)
                nf.name = clone_name
                c.func = nf
                _walk_ast_invalidate(c)
            # An explicit loop, not `next(<genexp>)`: the compiled compiler
            # raised `'pos'` here (the desugared generator's result slot) while
            # compiling mojo.middle.coro itself (mojoc87).
            pos: int = -1
            for _ti in range(len(trial)):
                if trial[_ti] is fd:
                    pos = _ti
                    break
            if pos < 0:
                raise StopIteration
            trial.insert(pos + 1, clone)
            _walk_ast_invalidate(trial)
            added.append(clone)
        if added and _tagged_consumers_ok(g, trial):
            out = trial
            used.update(a.name for a in added)
        else:
            for c, f in reversed(undo):
                c.func = f
                _walk_ast_invalidate(c)
    return out


# The one refusal text for a None yield on the C++ coroutine path. Both the
# emitter's bare-yield arm (cpp_core.py) and the generator-level check
# (cpp_async.py) raise it, so the two cannot drift apart.
NONE_YIELD_CPP_REFUSAL = ("a None yield (bare `yield` / `yield None`) has no value "
                          "slot the C++ coroutine path can carry (it would print 0); refused")


def _is_none_slot(e) -> bool:
    """A tuple element that is the literal None (the parser spells it as an IdentExpr)."""
    return isinstance(e, N.NoneLiteral) or (isinstance(e, N.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(e.name))


def _is_none_yield(y) -> bool:
    """A bare `yield` or an explicit `yield None` -- the yield whose value is
    None. Its slot kind in `kinds` is the int64_t fallback (`'i'`), so it
    never looks like a hole; `has_none` in `_generator_value_kind` is what
    records that it was a None."""
    # The parser spells `None` as an IdentExpr (Python forbids rebinding it),
    # so the NoneLiteral arm is for any producer that builds the literal node.
    return isinstance(y, N.YieldExpr) and (
        y.value is None or isinstance(y.value, N.NoneLiteral)
        or (isinstance(y.value, N.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(y.value.name)))


def _is_list_local(expr, env: dict | None) -> bool:
    """Whether `expr` is a bare name `env` records as a `('list', kind)` local.

    Spelled as `_yield_kind`'s IdentExpr arm is: compiled, an `isinstance(...,
    tuple)` written over `env.get(name)` folded to False and dropped the arm."""
    if not isinstance(expr, N.IdentExpr) or env is None:
        return False
    _nm = _cm_as_str(expr.name)
    if _nm not in env:
        return False
    v = env[_nm]
    if isinstance(v, tuple):
        return _cm_as_str(v[0]) == 'list'
    return False


def _generator_value_kind(fn: N.FunctionDef,
                          env: dict | None = None,
                          delegated=None) -> tuple[str | None, str]:
    kinds = set()
    has_tuple = has_nontuple = False
    has_none = False
    for n in _walk(fn):
        if isinstance(n, N.YieldExpr):
            _conflicts = _conflicting_names_in(n.value, env)
            if _conflicts:
                # The value slot would be read through a kind the name does
                # not have on every path (see `_static_env`'s marker). Refuse
                # rather than type it as int64_t, which is what the None hole
                # below would do for a yield with no other kind beside it.
                return None, (f'a `yield` of {_conflicts[0]!r}, a local rebound '
                              f'to values of different kinds (v0)')
            if _is_none_yield(n):
                has_none = True
                k = 'i'
            elif _is_list_local(n.value, env):
                # A BARE list name yields the list itself, not its element:
                # `_yield_kind`'s IdentExpr arm answers the ELEMENT kind
                # (for `yield xs[i]` shapes), which typed a bare-list slot
                # `char *` and printed the header bytes as text. The dict
                # twin below owns the same shape for dicts.
                k = 'list'
            else:
                k = _yield_kind(n.value, env)
            kinds.add(k)
            if k == 'tuple':
                has_tuple = True
            else:
                has_nontuple = True
        elif isinstance(n, N.YieldFromExpr):
            # A `yield from sub()` re-yields everything `sub` yields, so
            # sub's value kind lands in THIS generator's single value slot
            # exactly as if it had been written out. `delegated` (installed
            # by `_register_generator_value_kinds`) reports that kind when it
            # can be resolved; without it the delegation contributes None,
            # which is what left `yield from <int sub>` + `yield "a"`
            # SEGFAULTING and `yield from <str sub>` + `yield 1` printing a
            # raw address.
            # `fn` is threaded into the hook so a `yield from` through a
            # HIGHER-ORDER PARAMETER (`def iter_files_by_suffix(root,
            # suffixes, relparent=None, *, _iter_files=iter_files)` doing
            # `yield from _iter_files(root, suffix, relparent)`) resolves
            # exactly as a direct sibling delegation does -- fsutil's
            # `iter_files_by_suffix`, see
            # the (since-fixed) c_common/fsutil.py compile failure.
            if _is_self_delegation(n.value, fn):
                # `yield from <fn itself>(...)` re-yields what THIS generator
                # yields; it is not a new source of kind. The fixpoint of a
                # self-cycle is the kind of the direct yields, so the
                # delegation contributes nothing rather than the None hole
                # that `_resolve_gen_kind`'s cycle rule answers (which read
                # a recursive tuple walk as "mixed tuple / non-tuple").
                continue
            dk = delegated(n.value, fn) if delegated is not None else None
            kinds.add(dk)
            if dk == 'tuple':
                has_tuple = True
            else:
                has_nontuple = True
    if has_tuple and has_nontuple:
        return None, 'mixed tuple / non-tuple yields (v0)'
    if has_tuple:
        return ('tuple', '') if _generator_tuple_slots(fn, env) is not None \
            else (None, 'tuple yield with inconsistent shape (v0)')
    # A `None` here is a HOLE, not a kind: `_yield_kind` could not type that
    # one yield expression. Beside a yield that DID get a kind, the question
    # is whether picking that kind MISREADS the hole, and the answer is
    # exactly "is the slot a type the hole would not get anyway".
    #
    # `int64_t` — whether it is the one positive kind or there is no positive
    # kind at all — is a NO-OP here: an unresolvable expression is read as an
    # `int64_t` everywhere else in this codegen (that is what
    # `_KIND_TO_SLOT_CTYPE[None]` and the `return 'i', ''` default below both
    # mean), so the slot a hole sits beside is already the slot the hole gets.
    # Refusing there would disqualify ordinary untyped code: measured, it
    # refused `def g(): yield 1; [x] = [42]; yield x` and
    # `def g(): var ba = bytearray(); ...; yield len(ba)`, both of which are
    # genuinely all-int and both of which compiled and printed right before
    # this check existed. That is the same reasoning the mixed bool/int
    # DECISION below records, for the same reason.
    #
    # `char *` and `double` ARE a refusal, because the hole would be read
    # through a type it never got. Measured, not argued:
    # `for i, x in enumerate(xs): yield i; yield "s"` printed `(null)` then
    # `s` where CPython prints `0` then `s`, and
    # `for k, v in d.items(): yield v; yield "s"` printed nothing at all --
    # both exit 0. Every check below SKIPS `None` explicitly
    # (`kinds - {'d', None}`), so a hole beside a positive kind sailed through
    # all of them and landed on the `int64_t` default, which is the identical
    # silent truncation the call-site half of this slot's contract was fixed
    # for (see `_scan_callsite_param_kinds` and
    # CODEGEN_coro_yield_kind_unresolved_callsite).
    if None in kinds and (kinds - {None, 'i'}):
        return None, ('a `yield` whose value kind could not be resolved, '
                      'beside one that requires a non-int64_t value slot '
                      '(v0)')
    # TAGGED WORD: yields of KNOWN, different scalar kinds (str / int / float /
    # bool) that no single C type holds. The solver cannot keep this tight, so
    # the value slot is the boxed word the runtime already knows how to read
    # (`mojo_repr_boxed`, `_boxed_vals`): a float travels as a `mojo_box_from_double`
    # box, a bool as a `mojo_box_from_bool` box, a string as its pointer, an int
    # as itself -- and the consumer renders each by what it IS. Only when EVERY
    # yield has a known kind (a hole stays a refusal, above) and the kinds are
    # not just the int/bool pair the DECISION below already widens.
    # A None yield is a kind of its own here ('n'): it joins the tagged word as
    # a `mojo_box_none` box, which the for-loop consumer renders as `None`. A
    # generator whose ONLY yields are None is tagged too, so it renders `None`
    # rather than the int 0 its int64_t slot would print. The tag is still only
    # taken when `_tagged_consumers_ok` holds; otherwise the code below sees the
    # unchanged `kinds`, so a None yield keeps the int64_t slot it always had.
    _tag_kinds = kinds - {None}
    if has_none:
        _tag_kinds = _tag_kinds | {'n'}
    if (None not in kinds
            and (_as_set(_tag_kinds) <= {'i', 'p', 'd', 'b', 'w', 'n', 'list'})
            and ('w' in _tag_kinds or (len(_tag_kinds) >= 2 and _tag_kinds != {'i', 'b'}))
            and not any(isinstance(x, N.YieldFromExpr) and delegated is not None
                        and delegated(x.value, fn) in ('d', 'b')
                        for x in _walk(fn))
            and _tagged_consumers_ok(fn.name)):
        return 'w', ''
    # A None yield that did NOT take the tagged word has no slot that can carry
    # it: the fall-through below is the int64_t slot, and that prints the raw 0
    # (measured: `next(it)` on a bare-`yield` generator printed `0` where CPython
    # prints `None`). Refuse rather than compile a silently wrong value, the same
    # way the mixed-kind checks below refuse. A `for` / `list()` / comprehension
    # consumer takes the tag, so only a consumer outside that set lands here.
    if has_none:
        return None, ('a None yield whose consumer is not a for loop / list() / '
                      'comprehension: the int64_t value slot cannot carry None '
                      'and would print 0 (v0)')
    if 'd' in kinds and (kinds - {'d', None}):
        return None, f'mixed float / non-float yields (v0)'
    if 'd' in kinds:
        return 'd', ''
    # A dict yield is its pointer word, typed `MojoDict *` by the consumer.
    # One kind only: a dict beside any other value has no single slot type
    # (the int64_t fall-through would print that dict's address).
    if 'dict' in kinds and (kinds - {'dict'}):
        return None, 'mixed dict / non-dict yields (v0)'
    if 'dict' in kinds:
        return 'dict', ''
    # A bare list yield is its pointer word, typed `MojoList *` by the
    # consumer — the dict twin above. One kind only, for the same reason:
    # beside any other value the int64_t fall-through would print the
    # list's address, and beside a str the elem-kind answer would print
    # its header bytes as text (measured).
    if 'list' in kinds and (kinds - {'list'}):
        return None, 'mixed list / non-list yields (v0)'
    if 'list' in kinds:
        return 'list', ''
    # The int/string sibling of the two checks above. The value slot carries
    # ONE kind and `<base>_value`'s accessor is chosen from it, so a
    # generator that yields an int on one path and a string on another sends
    # one of them through the wrong accessor. Declaring such a generator 'p'
    # (as this fell through to) is not a safe default: measured, it
    # SEGFAULTs — `try: yield 1 except ValueError: yield "caught"`, then
    # `g.throw(ValueError)`, crashed after printing the int.
    if 'i' in kinds and 'p' in kinds:
        return None, 'mixed int / string yields (v0)'
    if 'p' in kinds:
        return 'p', ''
    # DECISION (mixed bool/int): widen to 'i', do NOT refuse. `bool` is a
    # subclass of `int` in Python, so `if c: yield True else: yield 1` is a
    # legal, ordinary generator whose CPython values are `True` then `1` --
    # and one `_Bool` slot cannot render both correctly (the int could be 5,
    # which must not become `True`). Widening to 'i' reproduces CPython's
    # text exactly on the int path and loses `True` only on the bool one.
    # Unlike mixed int/string above this cannot be a crash: both kinds share
    # one value layout, one slot kind and one accessor, so the only possible
    # consequence is the rendered text of the bool yields -- whereas a
    # refusal here would disqualify the whole module from the stackswitch
    # path (falling back to the interpreter) over exactly that text.
    if 'b' in kinds and (kinds - {'b', None}):
        return 'i', ''
    if 'b' in kinds:
        return 'b', ''
    return 'i', ''


def _yield_from_ok(fn: N.FunctionDef) -> bool:
    """True iff every YieldFromExpr in the body sits directly as an
    ExprStmt's value (bare `yield from it`) -- the only shape v0 desugars.
    `x = yield from it` (return-value capture) is not handled yet."""
    total = sum(1 for n in _walk(fn) if isinstance(n, N.YieldFromExpr))
    bare = sum(1 for n in _walk(fn)
               if isinstance(n, N.ExprStmt) and isinstance(n.value, N.YieldFromExpr))
    return total == bare


def _lambda_shape_ok(lam: N.LambdaExpr) -> bool:
    """Is this `lambda`'s parameter shape one the shared call lowering gets
    RIGHT? Every shape measured so far is, so this admits all of them; the
    table below is the EVIDENCE for that, kept here rather than deleted
    because it is the measurement this module's guards are made of.

    Compiled + linked + run against CPython inside a compiled GENERATOR body
    (the A3 stack-switch path, `compile_to_gimple_with_cpp`), on this tree:

    | shape | compiled | CPython |
    |---|---|---|
    | `lambda *a: add(a[0], a[1])`, called `e(4, 5)` | `9` | `9` |
    | `lambda *a: addall(a)`, called `e(1, 2, 3)` | `6` | `6` |
    | `lambda *args, **kwargs: add(n, args[0])`, capturing `n` | `10` | `10` |
    | `lambda *a, k=n: add(a[0], k)`, called `e(4)` | `7` | `7` |
    | `lambda f, *a: add(f, a[0])`, called `e(4, 5)` | `9` | `9` |
    | `lambda **k: add(k["a"], 1)`, called `e(a=6)` | `7` | `7` |
    | `lambda x=n: x + 1` / `lambda x, y=n: x + y` / `lambda x, *, k=n:` | right | right |
    | `lambda *, x=n: x + 1` | right | right |
    | `lambda x=n, *a: x + a[0]`, called `e(0, 5)` | `5` | `5` |
    | `lambda x, y=n, z=10: x + y + z`, called `e(4)` | `17` | `17` |

    The last two rows are what this function used to REFUSE, and they were
    the whole of its refusal logic: a defaulted parameter that a `*`/`**`
    parameter FOLLOWS, and two or more defaulted parameters. Both were silent
    wrong answers — exit 0 with a plausible integer, `8` where CPython says
    `5` and `135` where it says `17` — and both had the same root cause, in
    `_lower_LambdaExpr`'s env construction: a lambda's declared default was
    captured into the lifted function's ENV under the parameter's own name,
    so it and an argument at the call site named the same C slot and the env
    read won. That is fixed at both ends now — a parameter a call site SUPPLIES
    is never captured (`lambdareduce.params_supplied_at_calls`, so the
    `lambda e, self=self:` idiom is untouched), and an argument the call site
    OMITS is padded from the lambda's own declaration
    (`emit_calls._pad_lambda_defaults`). Neither half could be verified here
    alone: the env half is also wrong for a keyword-only parameter, which only
    the ENV can carry, so the two halves had to land together. Their doc was
    the commit whose subject line is "A lambda's declared defaults reach the
    call, and the two refusals are gone"; the measurement table is the one
    above and the reasoning is in the commit message.

    One reading of the parameter list is load-bearing here. The parser DROPS a
    bare `*` (the keyword-only marker), so `lambda *, x=n: ...` reaches this
    function as `('x', <default>)` and is indistinguishable from
    `lambda x=n: ...`.

    Variadic lambdas were refused wholesale until 2026-09-26 and no longer
    are, because they are no longer miscompiled. `MojoVarargFn`
    (`runtime/fire_runtime.h`, "Variadic callables") carries the callee, the
    env, the count of ordinary leading parameters and which of the three
    variadic shapes it has, and `mojo_fnptr_call_N` dispatches on it -- so
    the packing happens in the runtime, at the one place that knows both the
    call's arity and the callee's real parameter list.
    """
    return True


def _lambdas_ok(fn: N.FunctionDef) -> bool:
    """A `lambda` literal in a generator body is fine -- the desugared body is
    ordinary code and the ordinary codegen path lifts it to a top-level C
    function -- and every parameter shape measured is right, so
    `_lambda_shape_ok` above now admits all of them. The walk stays as the
    chokepoint that measurement is attached to: the next shape to be measured
    belongs in that table, and this is where a refusal for it would live.
    (the (since-fixed) compiled-generator lambda-expression bug)"""
    for n in _walk(fn):
        if isinstance(n, N.LambdaExpr):
            if not _lambda_shape_ok(n):
                return False
    return True


def _own_property_names(struct_def) -> set:
    """Names of `@property` getter methods directly on `struct_def`."""
    out = set()
    for m in getattr(struct_def, 'methods', []) or []:
        if isinstance(m, N.FunctionDef) and 'property' in (getattr(m, 'decorators', None) or []):
            out.add(m.name)
    return out


def _seed_prop_names(stmts: list) -> dict:
    """`{struct name: set of @property getter names}`, INCLUDING those
    inherited from base classes defined in the same module. Returned as a
    plain local (threaded through `_eligible`/`_property_call_ok`) rather
    than stashed in a module global — a `NAME = {}` module-level dict has no
    write accessor on the self-hosted compiled path, so `_PROP_NAMES[k] = v`
    there was a NULL-dict store (`mojo_dict_set_int` SIGBUS in
    `_seed_prop_names` under `MOJO_NO_SHIM=1`)."""
    _pn: dict = {}
    defs = {s.name: s for s in stmts if isinstance(s, N.StructDef)}
    for name, sd in defs.items():
        seen = set()
        stack = [name]
        acc = set()
        while stack:
            cur = stack.pop()
            if cur in seen or cur not in defs:
                continue
            seen.add(cur)
            acc |= _own_property_names(defs[cur])
            for b in (getattr(defs[cur], 'bases', None) or []):
                bn = b if isinstance(b, str) else getattr(b, 'name', None)
                if bn:
                    stack.append(bn)
        _pn[name] = acc
    return _pn


def _property_call_ok(fn: N.FunctionDef, struct_name, struct_def,
                      prop_names: dict | None = None) -> bool:
    """Refuse a generator method whose body *calls* the result of a
    `@property` getter -- `self.<prop>(args)` where `<prop>` is a property
    (Lib/ipaddress.py's `self._address_class(x)`: `_address_class` is a
    `@property` returning a class object, then invoked to construct an
    address). The ordinary call-lowering the A3 body shares mis-lowers this
    as a direct method call `Struct__prop(self, args)` (arity 2 vs the
    getter's 1) -- broken C, a real miscompile. No support for a
    property-returned callable value exists; refuse honestly so the module
    falls through to the cpp path's own refusal instead of emitting broken
    code."""
    if struct_def is None:
        return True
    props = ((prop_names.get(struct_name) if prop_names else None)
             or _own_property_names(struct_def))
    if not props:
        return True
    for n in _walk(fn):
        if (isinstance(n, N.CallExpr) and isinstance(n.func, N.MemberExpr)
                and isinstance(n.func.obj, N.IdentExpr)
                and n.func.obj.name in ('self', 'cls')
                and n.func.member in props):
            return False
    return True


_GEN_VALUE_KINDS: dict[str, tuple[str | None, str]] = {}
# This module's top-level generator FunctionDefs, by name. Populated by
# `_register_generator_defs` at the very top of `lower()` — i.e. BEFORE
# `_scan_callsite_param_kinds`, which calls `_static_env` too — so that
# every `_static_env` caller in the pipeline sees the same sibling set.
_GEN_DEFS: dict[str, object] = {}
_PTR_EVIDENCE: dict = {}      # function name -> set of its parameters used as path words
_PTR_FORWARDED: dict = {}     # function name -> parameters handed on to another function's path-word parameter
_GEN_REC_ASSUME: dict = {}   # self-recursive generator -> assumed kind of its recursive loop target
_MODULE_STMTS: list = []     # the module being lowered (for whole-module reference scans)
_MODULE_QUALIFIER: str = ''  # sanitized module qualifier for generator base symbols
# Names whose kind is being computed RIGHT NOW, module-level so that the
# recursion guard covers `_static_env` -> `_sibling_gen_kind` -> resolve ->
# `_static_env` re-entry as well as the direct `resolve` -> `resolve` case.
_GEN_RESOLVING: set = set()


_PATH_FUNCS = ('scandir', 'fspath', 'fsencode', 'fsdecode', 'listdir', 'lstat', 'stat')
_PATH_OS_PATH = ('join', 'split', 'splitext', 'splitdrive', 'basename', 'dirname',
                 'exists', 'lexists', 'isdir', 'isfile', 'islink', 'normpath', 'abspath')
_STR_EVIDENCE_METHODS = ('startswith', 'endswith', 'strip', 'lstrip', 'rstrip', 'lower',
                         'upper', 'split', 'rsplit', 'replace', 'find', 'rfind', 'encode',
                         'decode', 'join')


def _compute_pointer_evidence(stmts: list) -> None:
    """For every same-module function (generator or plain): the unannotated
    parameters its body uses as a PATH / SEQUENCE WORD -- sliced, tested
    `isinstance(p, str|bytes)`, a str-method receiver, passed to `os.scandir` /
    `os.fspath` / `os.path.*`, or passed on to another module function's
    parameter that is itself such a word (a fixpoint). A float cannot be a valid
    argument for any of those uses (CPython raises TypeError), so whatever the
    call sites pass, such a parameter IS a pointer word; the call-site scan uses
    this to stop reading an untypable call site as a possible float."""
    _PTR_EVIDENCE.clear()
    _PTR_FORWARDED.clear()
    fds = {}
    for st in stmts:
        if isinstance(st, N.FunctionDef):
            fds[st.name] = st

    def _params(fd):
        return [pp[0] if isinstance(pp, (tuple, list)) else pp for pp in fd.params]

    for nm, fd in fds.items():
        names = set(_params(fd))
        ev = set()
        for n in _walk(fd):
            if isinstance(n, N.SliceExpr) and isinstance(n.obj, N.IdentExpr) \
                    and n.obj.name in names:
                ev.add(n.obj.name)
            elif isinstance(n, N.CallExpr):
                f = n.func
                if isinstance(f, N.IdentExpr) and f.name == 'isinstance' and len(n.args) == 2 \
                        and isinstance(n.args[0], N.IdentExpr) and n.args[0].name in names \
                        and isinstance(n.args[1], N.IdentExpr) \
                        and n.args[1].name in ('str', 'bytes'):
                    ev.add(n.args[0].name)
                elif isinstance(f, N.MemberExpr) and isinstance(f.obj, N.IdentExpr) \
                        and f.obj.name in names and f.member in _STR_EVIDENCE_METHODS:
                    ev.add(f.obj.name)
                else:
                    pathfn = False
                    if isinstance(f, N.IdentExpr) and f.name in _PATH_FUNCS:
                        pathfn = True
                    elif isinstance(f, N.MemberExpr):
                        o_ = f.obj
                        if isinstance(o_, N.IdentExpr) and o_.name in ('os', 'posix') \
                                and f.member in _PATH_FUNCS:
                            pathfn = True
                        elif (isinstance(o_, N.MemberExpr) and o_.member == 'path'
                                and f.member in _PATH_OS_PATH):
                            pathfn = True
                    if pathfn:
                        for a in n.args:
                            if isinstance(a, N.IdentExpr) and a.name in names:
                                ev.add(a.name)
        _PTR_EVIDENCE[nm] = ev
        _PTR_FORWARDED[nm] = set()
    changed = True
    while changed:
        changed = False
        for nm, fd in fds.items():
            names = set(_params(fd))
            for n in _walk(fd):
                if (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                        and n.func.name in fds and n.func.name != nm):
                    gp = _params(fds[n.func.name])
                    for i, a in enumerate(n.args):
                        if (isinstance(a, N.IdentExpr) and a.name in names
                                and i < len(gp) and gp[i] in _PTR_EVIDENCE[n.func.name]):
                            _PTR_FORWARDED[nm].add(a.name)
                        if (isinstance(a, N.IdentExpr) and a.name in names
                                and i < len(gp) and gp[i] in _PTR_EVIDENCE[n.func.name]
                                and a.name not in _PTR_EVIDENCE[nm]):
                            _PTR_EVIDENCE[nm].add(a.name)
                            _PTR_FORWARDED[nm].add(a.name)
                            changed = True
                    for k, v in (n.kwargs or []):
                        if (isinstance(v, N.IdentExpr) and v.name in names
                                and k in _PTR_EVIDENCE[n.func.name]
                                and v.name not in _PTR_EVIDENCE[nm]):
                            _PTR_EVIDENCE[nm].add(v.name)
                            changed = True
    # Carried on the node as well: the table is per lower() call, and an imported
    # module's functions are inferred after the importing module's lower() has run.
    # `_ptr_evidence` is the DURABLE copy of this pass's own answer: a nested
    # module compile (the importing module's own `_compile_imported_module`
    # recursion) calls `lower()` too, and its `_compute_pointer_evidence`
    # clears/refills these bare-name tables -- so a reader that runs AFTER
    # that recursion (the cpp C++20-coroutine path typing a generator
    # parameter, `cpp_async._gen_cpp_generator_unit`) saw the LAST module's
    # evidence, not this one's. Real: `c_common/tables.py` imported by a
    # consumer, `read_table`'s `infile` was typed `char *` (from string call
    # sites) instead of the word `isinstance(infile, str)` needs, and the
    # imported module's generated .cpp failed to compile (the failure
    # surfaced only as undefined `_mojogen_*` symbols at link).
    for nm, fd in fds.items():
        fd._ptr_forwarded = frozenset(_PTR_FORWARDED.get(nm, ()))
        fd._ptr_evidence = frozenset(_PTR_EVIDENCE.get(nm, ()))


def _index_generator_defs(stmts: list) -> None:
    """Refill `_GEN_DEFS` with this module's top-level generator defs. A pure
    function of `stmts`: it touches no kind memo and no ret-kind table, so it
    is safe on BOTH backends. The cpp escape hatch runs it too (see `lower`),
    because `_static_env`, `_sibling_gen_kind`, `_delegated_yield_kind` and
    `_list_return_elem_kind` all decide "is this name one of my generators?"
    from it, and a stale table answered that for the previous module."""
    _GEN_DEFS.clear()
    for s in stmts:
        if isinstance(s, N.FunctionDef) and getattr(s, 'is_generator', False):
            _GEN_DEFS[s.name] = s


def _populate_gen_rec_assume(stmts: list) -> None:
    _GEN_REC_ASSUME.clear()
    for name, fd in list(_GEN_DEFS.items()):
        targets = set()
        for n in _walk(fd):
            if (isinstance(n, N.ForStmt) and isinstance(n.target, str)
                    and isinstance(n.iterable, N.CallExpr)
                    and isinstance(n.iterable.func, N.IdentExpr)
                    and n.iterable.func.name == name):
                targets.add(n.target)
        if not targets:
            continue
        env0 = _static_env(fd)
        others = []
        for n in _walk(fd):
            if isinstance(n, N.YieldExpr) and n.value is not None:
                refs = set(x.name for x in _walk(n.value) if isinstance(x, N.IdentExpr))
                if not (refs & targets):
                    others.append(_yield_kind(n.value, env0))
        if others and all(k in ('p', 'w') for k in others):
            _GEN_REC_ASSUME[name] = 'w'


def _register_generator_defs(stmts: list) -> None:
    """Register this module's top-level generator defs, and drop the
    previous module's kind answers.

    Per-MODULE, not per-process: the driver compiles many modules in one
    process, and these keys are bare function NAMES. Left populated, a
    module B whose `gen` yields ints would inherit module A's `gen` kind
    (a string one) and refuse a generator that is perfectly consistent.

    Split out of `_register_generator_value_kinds` (which now only drives
    the resolution) so the *set of siblings* is known before ANY kind is
    resolved — the resolution is recursive, and the consumer side of it
    (`_static_env`'s for-loop branch) is reached from passes that run
    before kind registration would otherwise have happened.
    """
    _index_generator_defs(stmts)
    _GEN_VALUE_KINDS.clear()
    _GEN_RESOLVING.clear()
    _GEN_SLOT_KINDS.clear()
    _LIST_RET_KINDS.clear()
    _PTR_RET_KINDS.clear()
    _MODULE_STMTS[:] = list(stmts)
    _compute_pointer_evidence(stmts)
    _populate_gen_rec_assume(stmts)
    _LIST_RET_KINDS.clear()
    _PTR_RET_KINDS.clear()


def _resolve_gen_kind(name):
    """`(kind, why)` for this module's top-level generator `name`, computed
    on demand and memoized in `_GEN_VALUE_KINDS`.

    RECURSIVE on purpose: a generator's kind depends on the kinds of the
    generators it consumes (by `yield from` or by a for-loop), so the
    answers have to be computed as a set rather than one function at a
    time. `_GEN_RESOLVING` breaks a consumption CYCLE (`a` consumes `b`,
    `b` consumes `a`), which has no fixed point: the re-entrant name
    answers None (unknown), so the cycle keeps the pre-existing `int64_t`
    default rather than converging on whatever the last iteration happened
    to say. That is the honest answer for a cycle, not a guess.
    """
    if name in _GEN_VALUE_KINDS:
        return _GEN_VALUE_KINDS[name]
    fn = _GEN_DEFS.get(name)
    if fn is None or name in _GEN_RESOLVING:
        return (None, '')
    _GEN_RESOLVING.add(name)
    try:
        r = _generator_value_kind(fn, _static_env(fn, None), _delegated)
    finally:
        _GEN_RESOLVING.discard(name)
    _GEN_VALUE_KINDS[name] = r
    return r


# The kinds a for-loop target can carry in `_static_env`: the scalar
# yield kinds only. A 'tuple' generator packs its value as a `MojoList *`
# box that the consumer unpacks into SEVERAL targets, so a single loop
# variable's SCALAR kind is not 'tuple' — the tuple-unpacking machinery
# has its own per-slot types (`_generator_tuple_slots`). A single-target
# loop over a tuple sibling is nevertheless bound, separately in
# `_static_env`, as a ('tuple', slots) marker so re-yielding that target
# is a tuple yield of the sibling's shape rather than an untyped hole
# beside a tuple literal. 'b' IS in here: a `for v in <bool-
# yielding sibling>():` target is a `_Bool`, and `_sibling_gen_kind`
# returning 'b' is what lets the re-yielding generator's own value slot
# keep the bool rather than widening to int64_t.
_SCALAR_GEN_KINDS = ('i', 'b', 'p', 'd')


def _sibling_gen_kind(iterable, fn: N.FunctionDef = None):
    """Yield kind of `for <target> in <iterable>():` when `iterable` is a
    call to one of THIS MODULE's top-level generators, else None.

    This is the consuming twin of `yield from <sibling>()`. Without it a
    generator that iterates a sibling and re-yields the loop variable had
    no way to learn what the sibling yields: `_static_env`'s for-loop
    branch only knew list-typed locals and list literals, so the target got
    no entry, `yield <target>` inferred None, and the generator's own
    `value_ctype` fell to the `int64_t` default. The VALUE was always
    correct — only the static type was lost — so the damage showed up in
    every downstream consumer as a pointer's bit pattern printed as a
    decimal integer, with exit 0, and compounded along a consumption chain.
    Regression tests: `generator_consuming_generator_string_kind`,
    `generator_consumption_chain_and_float_kind` and
    `generator_method_consuming_generator_kind` in
    `test_gimple_generator_runner.py` (all three fail without this branch —
    the last one covers a generator METHOD, the second a three-hop chain and
    a `double`-yielding callee, which is the OTHER wrong answer from the
    same root cause, an int64_t slot truncating 2.5 to 2).

    Only the CALL form is recognised. A bare `for v in inner:` names the
    generator FUNCTION, not an instance, so it is not a generator call at
    all and must keep falling through to unknown.

    `fn` (the enclosing generator, which only `_static_env` has) adds one
    more CALL form: a HIGHER-ORDER PARAMETER whose declared default names
    one of this module's generators — `def walk_tree(root, *, walk=
    _walk_tree)` doing `for filename in walk(root):`, the shape
    `the (since-fixed) c_common/fsutil.py compile failure` records as
    fsutil's real blocker. The default is resolved to its generator and the
    kind read from THAT, exactly as for a direct sibling call; a parameter
    whose default is not a module generator (or is not a default at all —
    a caller-supplied callable) stays unknown, which is the honest answer
    and leaves the consumer refusing rather than guessing.
    """
    if not (isinstance(iterable, N.CallExpr)
            and isinstance(iterable.func, N.IdentExpr)):
        return None
    name = _cm_as_str(iterable.func.name)
    if name not in _GEN_DEFS:
        # Resolved through `_callable_param_generator_names` -- the SAME
        # mapping `_delegated` and `_delegated_yield_kind` use -- rather
        # than by re-deriving "is this parameter's default one of my
        # generators?" here. It was a second guess on the same dict with
        # the same predicate, and `_delegated`'s own comment says the
        # mapping exists precisely so the value slot and the drive "agree
        # by construction"; a third copy is how they stop agreeing.
        # `*args`/`**kwargs` are skipped by the mapping, which is
        # equivalent here: a bare identifier can never name one.
        if fn is None:
            return None
        name = (_callable_param_generator_names(fn) or {}).get(name, '')
        if not name:
            return None
    k = _resolve_gen_kind(name)[0]
    return k if k in _SCALAR_GEN_KINDS else None


def _register_generator_value_kinds(stmts: list) -> None:
    """Resolve the value kind of every module-level generator in this
    module through `_GEN_DEFS` (registered by `_register_generator_defs`),
    memoizing into `_GEN_VALUE_KINDS` for `_generator_value_kind` to
    consult. See `_resolve_gen_kind` for the recursion and the cycle rule.
    """
    # Drop any slot-kind memo an earlier pass (the call-site scan, which
    # reaches `_static_env` before its own tables are complete) computed
    # too early: a sibling's slot kinds read from a half-built env are
    # holes where the finished env knows char* slots, and a relayed
    # tuple typed from those holes mismatches the sibling's own slots.
    # The resolution below runs after the scan, so a fresh memo is sound.
    _GEN_SLOT_KINDS.clear()
    for _n in _GEN_DEFS:
        _resolve_gen_kind(_n)


def _is_self_delegation(value, fn: N.FunctionDef | None) -> bool:
    """True for `yield from fn(...)` / `yield from fn` where `fn` is the
    generator whose kind is being computed (a recursive generator's own
    delegation). Matched by name, the same resolution `_delegated` uses.

    The method-recursion spelling counts too: `yield from self._find_body(...)`
    (Lib/email/message.py) re-yields exactly this generator's own yields, so
    it contributes no second kind — but `_delegated` answers None for a
    member call, which read as a non-tuple delegation beside tuple yields
    and refused the whole generator as "mixed tuple / non-tuple". Restricted
    to a `self`/`cls` receiver: a same-named method on another receiver is a
    DIFFERENT generator whose kind must still be contributed."""
    if fn is None:
        return False
    target = value.func if isinstance(value, N.CallExpr) else value
    if isinstance(target, N.IdentExpr):
        return _cm_as_str(target.name) == _cm_as_str(fn.name)
    if isinstance(target, N.MemberExpr):
        return (_cm_as_str(target.member) == _cm_as_str(fn.name)
                and isinstance(target.obj, N.IdentExpr)
                and _cm_as_str(target.obj.name) in ('self', 'cls'))
    return False


def _delegated(value, fn: N.FunctionDef = None):
    # `yield from sub` / `yield from sub(...)` where `sub` is a module-level
    # generator in this module. Anything else (a method call, an attribute, a
    # computed callable) stays unknown, as before. `fn` adds the
    # higher-order-parameter form -- `yield from _iter_files(root, suffix,
    # relparent)` where `_iter_files` is a keyword-only parameter defaulting
    # to this module's `iter_files` -- resolved through the SAME
    # `_callable_param_generator_names` mapping the lowering itself uses, so
    # the value slot and the drive agree by construction rather than by two
    # separate guesses.
    target = value.func if isinstance(value, N.CallExpr) else value
    if not isinstance(target, N.IdentExpr):
        return None
    name = _cm_as_str(target.name)
    if name not in _GEN_DEFS and fn is not None:
        name = (_callable_param_generator_names(fn) or {}).get(name, '')
    if not name or name not in _GEN_DEFS:
        return None
    return _resolve_gen_kind(name)[0]


def _delegated_yield_kind(value, fn: N.FunctionDef = None):
    """`_generator_value_kind`'s `delegated` hook, backed by
    `_GEN_VALUE_KINDS` (see `_register_generator_value_kinds`), with the
    same higher-order-parameter fallback `_delegated` has (the memoized
    table is read here purely so the two hooks cannot disagree about a
    module-level generator's kind)."""
    target = value.func if isinstance(value, N.CallExpr) else value
    if not isinstance(target, N.IdentExpr):
        return None
    name = _cm_as_str(target.name)
    if name not in _GEN_DEFS:
        _lk = _list_return_elem_kind(name)       # `yield from <plain fn returning a list>`
        if _lk is not None:
            return _lk
    if name not in _GEN_DEFS and fn is not None:
        name = (_callable_param_generator_names(fn) or {}).get(name, '')
    if not name:
        return None
    return _GEN_VALUE_KINDS.get(name, (None, ''))[0]


def _default_is_faithful_literal(node) -> bool:
    """True for the default expressions whose C lowering is the VALUE and
    not a placeholder: `None`/`True`/`False`, an int/float/str literal, or a
    reference to one of THIS MODULE's own functions or generators
    (`_default_is_module_func_ref`).

    Deliberately STRICTER than `calls_shared._default_expr_to_pair`, which
    pads anything it cannot represent (a list/tuple/dict/set literal, an
    arbitrary expression) with a typed `0`. That fallback is fine for an
    ordinary function's omitted scalar argument; admitting one HERE would
    trade today's honest whole-MODULE refusal — gen_module escalates a
    single ineligible generator into interpreting the whole module from
    source, which is always correct — for a compiled NULL container
    pointer.

    An IMPORTED module's function (`_walk=os.walk`,
    `_glob=glob.iglob` — two of the four higher-order parameters in
    `Tools/c-analyzer/c_common/fsutil.py`) is NOT accepted, and that is a
    real gap rather than a shortcut: this decision runs in `lower()`, before
    any GimpleGen exists, so nothing here can know whether the imported
    function will be resolved by the time the default is padded (it will
    under `do_imports=True`, and will not under `do_imports=False`, where
    the whole point is that imports are NOT inlined). Guessing "resolved"
    would compile the generator and then pad a NULL function pointer into
    the call — trading a refusal for a crash. The ordinary (non-generator)
    path has no such gate and does resolve those defaults correctly; see
    `the (since-fixed) c_common/fsutil.py compile failure`.
    """
    if node is None:
        return False
    if isinstance(node, (N.IntLiteral, N.FloatLiteral, N.StringLiteral)):
        return True
    if isinstance(node, N.IdentExpr) and _cm_as_str(node.name) in (
            'None', 'True', 'False'):
        return True
    return _default_is_module_func_ref(node)


def _default_is_module_func_ref(node) -> bool:
    """True when `node` is a bare name this module's own top-level
    statements define as a function (a generator counts — `lower()` has
    already registered every module-level generator in `_GEN_DEFS` by the
    time this runs, see `lower`'s own ordering comment).

    Only the bare-name spelling, deliberately: a `module.attr` reference is
    discussed in `_default_is_faithful_literal`'s docstring."""
    if not isinstance(node, N.IdentExpr):
        return False
    return _cm_as_str(node.name) in _MODULE_FUNC_NAMES


def _unrepresentable_kwonly(fn: N.FunctionDef) -> list:
    """The names of `fn`'s keyword-only parameters whose declared default
    cannot be faithfully lowered to a C value at an omitted-argument call
    site — empty when all of them can.

    This REPLACES a blanket `if fn.kwonly: return False, 'kwonly params
    (v0)'`, which refused a generator merely for HAVING keyword-only
    parameters. That refusal is what made
    `Tools/c-analyzer/c_common/fsutil.py` unbuildable: `_walk_tree(root, *,
    _walk=os.walk)`, `walk_tree(root, *, suffix=None, walk=_walk_tree)`,
    `glob_tree(root, *, suffix=None, _glob=glob.iglob)` and
    `iter_files_by_suffix(root, suffixes, relparent=None, *, walk=
    walk_tree, _iter_files=iter_files)` were all rejected before the real
    blocker (CALLING the parameter) was ever reached — see
    `the (since-fixed) c_common/fsutil.py compile failure`.

    The gate that replaces it asks the question that actually matters: can
    each omitted argument be filled with the RIGHT value? A keyword-only
    parameter is just a parameter no call site may fill positionally, and
    the stack-switch lowering already carries every one of them —
    `_lower_one` builds `<base>_start` over `fn.params` (the parser records
    keyword-only names in that same list) and `meta['defaults']` from the
    same `param_defaults` dict the call-site padding reads. So a faithful
    default is all the shape ever needed.
    """
    # Explicit accumulation loop, NOT a `[... for pn in fn.kwonly if
    # ...]` comprehension: this file compiles itself, and the plain
    # `fn.kwonly` + `param_defaults.get` + `_cm_as_str` chain is exactly
    # the shape the plain-unpack guidance here is about (see
    # `lower`'s `_pn_list` loop). The result is also easier to read as a
    # statement about which parameters are bad.
    _dflts = getattr(fn, 'param_defaults', None) or {}
    _bad = []
    for _pn in (getattr(fn, 'kwonly', None) or []):
        _pn = _cm_as_str(_pn)
        # A REQUIRED keyword-only parameter has no default to fill in: every
        # call supplies it by name.
        if _pn not in _dflts:
            continue
        if not _default_is_faithful_literal(_dflts.get(_pn)):
            _bad.append(_pn)
    return _bad


def _nested_class_nonliteral_attr(fn: N.FunctionDef):
    """`(class name, attribute name)` for the first class-level attribute of a
    class DEFINED INSIDE `fn`'s body whose value is not a literal, else None.

    Why this refuses rather than lowers: the nested class is hoisted to module
    scope with the rest of the struct pipeline, and its class-level attributes
    are seeded from module-level `_classattr_` globals at allocation. A value
    that names a local of the generator (`__version__ = version`) is never
    assigned to that global, and the stack-switch body lowers the `class`
    statement itself to a no-op, so the attribute silently reads 0 at exit 0.
    A literal IS assigned (`_classattr_X__a = 7`), which is why only the
    literal shapes are admitted here. Refusing is the honest path: the
    generator falls back, and the module is interpreted from source.
    """
    _found: list = []
    _gmi_nested_struct_defs(fn.body, '', _found, False)
    for _ni in range(len(_found)):
        _sd = _found[_ni][0]
        for _f in (_sd.fields or []):
            if isinstance(_f, N.AssignStmt) and isinstance(_f.target, N.IdentExpr):
                _aname, _v = _f.target.name, _f.value
            elif isinstance(_f, N.VarDecl) and _f.name and _f.value is not None:
                _aname, _v = _f.name, _f.value
            else:
                continue
            if not isinstance(_v, (N.IntLiteral, N.FloatLiteral, N.StringLiteral,
                                   N.BoolLiteral, N.NoneLiteral)):
                return _cm_as_str(_sd.name), _cm_as_str(_aname)
    return None


def _async_return_kinds(fn: N.FunctionDef) -> set:
    """The kind of every value-carrying `return` in `fn`'s own body, as
    `_yield_kind` reads them ('i' 'b' 'p' 'd'). A `return` whose kind cannot be
    established contributes nothing: that is a HOLE, and
    `_generator_value_kind` documents the same convention for one. Nested `def`s
    are skipped, because their `return`s belong to them, not to `fn`."""
    env = _static_env(fn, None)
    kinds: set = set()

    def _visit(node) -> None:
        if isinstance(node, N.ReturnStmt):
            if node.value is not None:
                k = _yield_kind(node.value, env)
                if k is not None:
                    kinds.add(k)
            return
        d = getattr(node, '__dict__', None)
        if not d:
            return
        for _key in _ast_field_names(node):
            v = getattr(node, _key, None)
            if not (isinstance(v, list) and v and _looks_like_stmt_list(v)):
                continue
            for child in v:
                if not isinstance(child, N.FunctionDef):
                    _visit(child)

    for st in getattr(fn, 'body', []) or []:
        if not isinstance(st, N.FunctionDef):
            _visit(st)
    return kinds


def _async_result_kind(fn: N.FunctionDef) -> str:
    """The kind of `fn`'s async result slot (`_KIND_CTYPE` key).

    The slot is typed by the one kind every known `return` shares, so an
    awaited float comes back as a float and a string as a string, instead of
    their truncated / pointer bits read as an integer. 'b' and 'i' are the same
    width on the wire, so a mix of the two is 'i'; a function with no
    value-carrying return, or only holes, is 'i', the historical default. A
    mix that cannot share one slot is refused by `_async_return_refusal` before
    this is consulted.
    """
    kinds = _async_return_kinds(fn)
    if kinds == {'b'}:
        return 'b'
    folded: set = set()
    for k in kinds:
        folded.add('i' if k == 'b' else ('p' if k == 'tuple' else k))
    if len(folded) == 1:
        for k in folded:
            return k
    return 'i'


def _async_return_refusal(fn: N.FunctionDef) -> str | None:
    """Why `fn`'s `return` values cannot share its one async result slot, or
    None.

    `_lower_one_async` types the result slot by `_async_result_kind`, so every
    `return` in a unit has to write the same kind. Two returns of DIFFERENT
    known kinds (`return 1` on one path, `return "s"` on another) cannot: the
    slot has one type, and awaited, the other kind would come back as bits of
    the wrong type (measured before the typed slot: a string printed as its
    pointer, `4367193456`). That is a silent wrong answer, so it is refused
    here, in the one place every async unit passes through, rather than
    compiled. A bool counts as an int, since both fit the integer channel.
    """
    kinds = _async_return_kinds(fn)
    folded: set = set()
    for k in kinds:
        folded.add('i' if k == 'b' else ('p' if k == 'tuple' else k))
    if len(folded) > 1:
        names = sorted(folded)
        return (f'{fn.name}: its `return` values disagree on one kind '
                f'({", ".join(names)}), and the async result slot carries '
                'one kind (v0)')
    return None


def _note_async_kind(table: dict, name: str, kind) -> None:
    """Record `kind` as `name`'s async result kind. A second, DIFFERENT kind
    for the same name makes it ambiguous (None), which the reader refuses."""
    if name in table and table[name] != kind:
        table[name] = None
    else:
        table[name] = kind


def _register_async_result_kinds(stmts: list, closure_stmts: list = ()) -> None:
    """Fill `_ASYNC_RESULT_KIND` and `_ASYNC_HANDLE_KIND` for this module (see
    their comments), and also for any imported modules in the closure so
    awaited handles whose origin is not in this module resolve the right
    kind. Walks the current module plus `closure_stmts`."""
    _ASYNC_RESULT_KIND.clear()
    _ASYNC_HANDLE_KIND.clear()
    _ASYNC_HANDLE_KIND_BY_FUNC.clear()
    all_stmts = list(stmts)
    for sub in closure_stmts:
        if isinstance(sub, (list, tuple)):
            # A module with no async def anywhere records nothing below (see `_cm_facts`).
            if _cm_has_async(sub):
                all_stmts.extend(sub)
        else:
            all_stmts.append(sub)
    # Track nesting to avoid conflating nested async functions with same names
    def _walk_async_funcs(nodes, inside_ordinary_func=False, inside_async_func=False):
        for n in nodes:
            if isinstance(n, N.FunctionDef):
                is_async = getattr(n, 'is_async', False)
                is_gen = getattr(n, 'is_generator', False)
                if is_async and not any(isinstance(x, N.YieldExpr) for x in _walk(n)):
                    # Skip nested async functions inside ordinary (non-async, non-generator) functions
                    # as they will be hoisted and renamed, causing name collisions
                    if inside_ordinary_func and not inside_async_func:
                        continue  # Skip - will be hoisted
                    _note_async_kind(_ASYNC_RESULT_KIND, _cm_as_str(n.name),
                                     _async_result_kind(n))
                    # Continue walking inside this async function
                    _walk_async_funcs(getattr(n, 'body', []) or [], inside_ordinary_func=False, inside_async_func=True)
                    continue
                elif is_gen or is_async:
                    _walk_async_funcs(getattr(n, 'body', []) or [], inside_ordinary_func=False, inside_async_func=is_async)
                    continue
                else:
                    # Ordinary function
                    _walk_async_funcs(getattr(n, 'body', []) or [], inside_ordinary_func=True, inside_async_func=False)
                    continue
            # Recurse into other nodes
            if isinstance(n, N.StructDef):
                for m in getattr(n, 'methods', []) or []:
                    if isinstance(m, N.FunctionDef):
                        is_async = getattr(m, 'is_async', False)
                        is_gen = getattr(m, 'is_generator', False)
                        if is_async and not any(isinstance(x, N.YieldExpr) for x in _walk(m)):
                            # Method async functions are not hoisted the same way
                            _note_async_kind(_ASYNC_RESULT_KIND, _cm_as_str(m.name),
                                             _async_result_kind(m))
                        _walk_async_funcs(getattr(m, 'body', []) or [], inside_ordinary_func=False, inside_async_func=is_async)
                continue
            for k in _ast_field_names(n):
                if k == 'line' or k == 'col':
                    continue
                v = getattr(n, k, None)
                if isinstance(v, list):
                    _walk_async_funcs(v, inside_ordinary_func, inside_async_func)
                elif hasattr(v, '__dict__') and v is not n:
                    _walk_async_funcs([v], inside_ordinary_func, inside_async_func)
    
    try:
        _walk_async_funcs(all_stmts)
    except Exception:
        for s in all_stmts:
            for n in _walk(s):
                if (isinstance(n, N.FunctionDef) and getattr(n, 'is_async', False)
                        and not any(isinstance(x, N.YieldExpr) for x in _walk(n))):
                    # Skip if nested inside ordinary function
                    pass  # For now, just try to be conservative
                # fall through to old behavior for others
    # Track handles per-function to avoid cross-function name collisions
    for s in stmts:
        # Walk with function context
        def _walk_with_func(nodes, func_name=None):
            for n in nodes:
                if isinstance(n, N.FunctionDef):
                    fname = _cm_as_str(getattr(n, 'name', ''))
                    _walk_with_func(getattr(n, 'body', []) or [], fname)
                    # Also check nested functions
                    continue
                if isinstance(n, (N.AssignStmt, N.VarDecl)):
                    call = _unwrap_transfer(getattr(n, 'value', None))
                    if _is_create_task_call(call) and getattr(call, 'args', None):
                        call = call.args[0]
                    tname = _await_target_name(call)
                    if tname is not None and tname in _ASYNC_RESULT_KIND:
                        if isinstance(n, N.VarDecl):
                            var = n.name
                        else:
                            var = n.target.name if isinstance(n.target, N.IdentExpr) else None
                        if var:
                            kind = _ASYNC_RESULT_KIND[tname]
                            # Record both globally (for backward compat) and per-function
                            _note_async_kind(_ASYNC_HANDLE_KIND, _cm_as_str(var), kind)
                            if func_name:
                                _ASYNC_HANDLE_KIND_BY_FUNC.setdefault(func_name, {})
                                _note_async_kind(_ASYNC_HANDLE_KIND_BY_FUNC[func_name], _cm_as_str(var), kind)
                    # recurse into nested structures
                    for k in _ast_field_names(n):
                        v = getattr(n, k, None)
                        if k in ('line', 'col'):
                            continue
                        if isinstance(v, list) and v and _looks_like_stmt_list(v):
                            _walk_with_func(v, func_name)
                        elif hasattr(v, '__dict__') and not isinstance(v, N.FunctionDef):
                            _walk_with_func([v], func_name)
                else:
                    for k in _ast_field_names(n):
                        v = getattr(n, k, None)
                        if k in ('line', 'col'):
                            continue
                        if isinstance(v, list) and v and _looks_like_stmt_list(v):
                            _walk_with_func(v, func_name)
                        elif hasattr(v, '__dict__') and not isinstance(v, N.FunctionDef):
                            _walk_with_func([v], func_name)
        try:
            _walk_with_func([s], None)
        except Exception:
            # Fallback to old behavior
            for n in _walk(s):
                if not isinstance(n, (N.AssignStmt, N.VarDecl)):
                    continue
                call = _unwrap_transfer(n.value)
                if _is_create_task_call(call) and call.args:
                    call = call.args[0]
                tname = _await_target_name(call)
                if tname is None or tname not in _ASYNC_RESULT_KIND:
                    continue
                if isinstance(n, N.VarDecl):
                    var = n.name
                else:
                    var = n.target.name if isinstance(n.target, N.IdentExpr) else None
                if var:
                    _note_async_kind(_ASYNC_HANDLE_KIND, _cm_as_str(var),
                                     _ASYNC_RESULT_KIND[tname])


def _async_result_read(kind: str, raw):
    """`raw` (an int64_t result-slot read) as a value of the unit's `kind`.
    'i' is the slot's own type, so it is returned unchanged."""
    if kind == 'i':
        return raw
    return _call(_ASYNC_BITS_SHIM[kind], [raw])


def _result_kind_of(expr) -> str:
    """The result kind an awaited or driven async expression carries.

    A fresh `f(args)` is answered by `f`'s kind; a handle (`task^`, or a
    variable bound from `f(...)` / `create_task(f(...))`) by the kind of the
    call that bound it. Anything else answers 'i', the int64_t read the slot
    always had: a handle passed in from elsewhere is not traced here.
    """
    u = _unwrap_transfer(expr)
    name = _await_target_name(u)
    if name is not None:
        table, key = _ASYNC_RESULT_KIND, name
        if key not in table:
            return 'i'
        kind = table[key]
        if kind is None:
            raise RuntimeError(
                f'cannot compile module: {key!r} names async functions whose '
                'results have different kinds, so this await cannot tell which '
                'result slot to read (v0)')
        return kind
    elif isinstance(u, N.IdentExpr):
        vkey = _cm_as_str(u.name)
        # Try function-scoped first
        if _ASYNC_CUR_FUNC and _ASYNC_CUR_FUNC in _ASYNC_HANDLE_KIND_BY_FUNC:
            table = _ASYNC_HANDLE_KIND_BY_FUNC[_ASYNC_CUR_FUNC]
            if vkey in table:
                kind = table[vkey]
                if kind is None:
                    raise RuntimeError(
                        f'cannot compile module: {vkey!r} names async functions whose '
                        'results have different kinds, so this await cannot tell which '
                        'result slot to read (v0)')
                return kind
        # Fall back to global
        table, key = _ASYNC_HANDLE_KIND, vkey
        if key not in table:
            return 'i'
        kind = table[key]
        if kind is None:
            raise RuntimeError(
                f'cannot compile module: {key!r} names async functions whose '
                'results have different kinds, so this await cannot tell which '
                'result slot to read (v0)')
        return kind
    else:
        return 'i'


# The C slot type a yield of each kind needs in the COMPILED (cpp) path's
# value slot. `d` is a double; `b` is a `_Bool` so it renders `True`. The cpp
# path types a lambda call as `std::function<int64_t()>`, so a float or bool
# lambda result never reaches a yield as its own kind -- which is exactly why
# this is checked against the yield's kind here rather than trusted.
_CPP_SLOT_FOR_KIND = {'d': 'double', 'b': '_Bool'}


def cpp_value_slot_refusal(fn: N.FunctionDef, slot_ctype: str, struct_def=None) -> str | None:
    """Why the COMPILED (cpp) backend's single value slot of `slot_ctype`
    cannot hold `fn`'s yields faithfully, or None when it can.

    Reached only for a generator the stack-switch path refused, so it is the
    fallback's own check, not a second copy of `_generator_value_kind`'s
    verdict: `_generator_value_kind` answers "is there ONE kind for the
    slot", and `exprtypes._generator_yield_ctype` answers "does the cpp
    typer agree on one C type". The two disagree for a yield the cpp typer
    cannot see the kind of -- a lambda-bound callee or a rebound local --
    which it types int64_t, and int64_t is a silent truncation of a float
    and a silent `1` for a `True`. So a yield whose kind here is `d` or `b`
    must find the matching slot type, and a rebound name is a refusal
    outright (see `_static_env`'s conflict marker).

    Walks the generator's OWN body (`_walk_own_body`), not nested defs, which
    have their own yields and slot."""
    env = _static_env(fn, struct_def)
    for n in gimple_exprtypes._walk_own_body(fn.body):
        if not (isinstance(n, N.YieldExpr) and n.value is not None):
            continue
        _conflicts = _conflicting_names_in(n.value, env)
        if _conflicts:
            return (f'a `yield` of {_conflicts[0]!r}, a local rebound to values '
                    f'of different kinds, cannot be typed for one C value slot')
        k = _yield_kind(n.value, env)
        want = _CPP_SLOT_FOR_KIND.get(k)
        if want is not None and slot_ctype != want:
            return (f'a `yield` of a {"float" if k == "d" else "bool"} value is '
                    f'typed {slot_ctype!r} by the cpp path, which would truncate '
                    f'it (v0)')
    return None


# The most argument slots (a method's receiver included) the runtime's
# `__mojo_gen_new_<n>` constructors cover (runtime/fire_coro_gen.c). A generator
# with more used to lower fine and then reference `__mojo_gen_new_9`, which does
# not exist, at LINK (the compiler's own `_trait_method_requirements`).
MAX_GEN_SLOTS = 12


def _eligible(fn: N.FunctionDef, struct_name: str | None = None,
              struct_def=None, prop_names: dict | None = None) -> tuple[bool, str]:
    if fn.is_async:
        return False, 'async'
    if getattr(fn, 'comptime_params', None):
        return False, 'comptime params'
    if len(getattr(fn, 'params', None) or []) > MAX_GEN_SLOTS:
        return False, f'too many parameters (the runtime constructs at most {MAX_GEN_SLOTS} slots)'
    _decos = getattr(fn, 'decorators', None) or []
    # `@contextlib.contextmanager` (dotted or bare) is the ONE decorator a
    # generator may carry without changing what this backend has to emit, so
    # it does not fall into the `decorated` refusal below. Not a special case
    # invented for one caller: the compiled `with` lowering
    # (emit_stmts' `_gen_stmt_WithStmt`, the `MojoGenerator *` branch) ALREADY
    # implements contextlib.contextmanager, and implements it by driving the
    # generator handle directly — resume to the first yield is `__enter__`,
    # the second resume is `__exit__`, `<base>_value` is what `as` binds — and
    # it does that by asking `_generator_var_api` what the handle IS, never by
    # reading the decorator. So the decorator is a no-op on the emitted code
    # whichever backend produced the handle, which is exactly the property
    # that makes accepting it here sound rather than a widening of what this
    # backend can express.
    #
    # It has to be accepted HERE, on the stack-switch path, and not left to the
    # C++20 companion, because the companion's definitions only exist in the
    # `.cpp` that `compile_to_gimple_with_cpp` returns — and the C-only,
    # single-`.ci` pipelines that the compiler is BUILT by (`--dump-full` for
    # gcc's `fire1`, and bootstrap's stage1 `gcc -O0` compile of fire.ci) call
    # plain `compile_to_gimple`, which has a pinned 1-string return signature
    # and therefore has nowhere to put them. A `@contextmanager` generator in
    # this compiler's own closure was refused here and silently routed to the
    # companion, whose symbols nothing defined: `make fire` failed at LINK with
    # `__mojogen_build_stdlib_dylib__output_lock_{start,resume}` undefined,
    # from build_stdlib_dylib.py's `_output_lock`. Every other decorator still
    # refuses, because those really do change what the function IS (a
    # @property result is not a generator you can drive; @deco wraps it).
    # The ONE decorator's name, compared as a string. `_decos not in
    # (['contextlib.contextmanager'], ['contextmanager'])` asked whether a
    # list is in a tuple of list literals, which the compiled compiler answers
    # by HANDLE: always "not in", so it refused every @contextmanager
    # generator and the stage2 binary could not compile build_stdlib_dylib.py
    # (`_scratch_dir`, `_output_lock`).
    _only_deco = _cm_as_str(_decos[0]) if len(_decos) == 1 else ''
    if _decos and not (_only_deco == 'contextlib.contextmanager'
                       or _only_deco == 'contextmanager'):
        # v0: a @classmethod generator METHOD is accepted (its `cls` receiver
        # is an opaque, never-read int64_t placeholder slot -- the same ABI
        # the cpp path used and the call-site machinery in
        # gimple_gen_methods.py already resolves, both for `Cls.gen(...)` and
        # `cls.gen(...)`). A @staticmethod generator METHOD is accepted for the
        # mirror-image reason: it has NO receiver slot at all, so there is
        # nothing about it this backend cannot already express, and `_lower_one`
        # reads the same `N.method_receiver_kind` verdict to leave the leading
        # parameter alone. Any other decorator, or either of these on a plain
        # (non-method) generator, still falls through.
        if struct_name is not None and (_only_deco == 'classmethod'
                                        or _only_deco == 'staticmethod'):
            if any(isinstance(n, (N.IdentExpr, N.MemberExpr))
                   and getattr(n, 'name', None) == 'cls'
                   for n in _walk(fn)):
                return False, ('classmethod generator body references `cls` (v0)'
                               if _only_deco == 'classmethod' else
                               'a @staticmethod generator has no `cls` to reference')
        else:
            return False, 'decorated'
    if not _yield_from_ok(fn):
        return False, 'yield from with return-value capture (v0)'
    if not _lambdas_ok(fn):
        return False, 'lambda with *args/**kwargs or a default parameter'
    if not _property_call_ok(fn, struct_name, struct_def, prop_names):
        return False, 'calls the result of a @property getter (v0)'
    if struct_name is None and getattr(fn, 'name', None) in _VALUE_USED_FUNCS:
        return False, ('used as a function value (a by-value call binds '
                       'keywords through the runtime signature only the C++ '
                       'unit registers)')
    # A generator that CALLS one of its own parameters consumes a function value
    # whose backend it cannot know; the handle layouts of the two backends
    # differ, so every generator that flows as a value and every generator that
    # consumes one are on the C++ path, which drives the handle dynamically.
    if struct_name is None:
        _pnames = {p[0] for p in fn.params}
        for _n in _walk(fn):
            if isinstance(_n, N.CallExpr) and isinstance(_n.func, N.IdentExpr) and _n.func.name in _pnames:
                try:
                    from mojo.middle.types import _debug_note
                    _debug_note(f'[elig] read_table-like generator {getattr(fn, "name", "?")} calls callable parameter {_n.func.name!r}')
                except Exception:
                    pass
            # Measure read_table-like: for over call through callable parameter
            if isinstance(_n, N.ForStmt) and isinstance(getattr(_n, 'iterable', None), N.CallExpr):
                _it = _n.iterable
                if isinstance(getattr(_it, 'func', None), N.IdentExpr) and _it.func.name in _pnames:
                    try:
                        from mojo.middle.types import _debug_note
                        _debug_note(f'[elig] read_table-like generator {getattr(fn, "name", "?")} iterates over call to callable parameter {_it.func.name!r}')
                    except Exception:
                        pass
        for _n in _walk(fn):
            if (isinstance(_n, N.CallExpr) and isinstance(_n.func, N.IdentExpr)
                    and _n.func.name in _pnames):
                return False, ('calls a parameter (a function value: driven '
                               'dynamically by the C++ path)')
    params = fn.params
    _is_cm = False
    _is_static = False
    if struct_name is not None:
        # `N.method_receiver_kind` is the single rule, shared with the cpp
        # emitter and the api-entry registration: decorator first, first
        # parameter's name second. A @staticmethod has NO receiver, so its
        # first parameter is a real one and must NOT be stripped — the old
        # `params[0][0] != 'self'` test refused every staticmethod generator
        # method outright.
        _rcv = method_receiver_kind(fn)
        _is_cm = (_rcv == 'cls')
        _has_sm = False
        for _d in _decos:
            if _cm_as_str(_d) == 'staticmethod':
                _has_sm = True
        _is_static = (_rcv == '' and bool(_decos) and _has_sm)
        if not _is_static:
            # `_cm_as_str`: the first parameter's name is an erased tuple slot in the compiled compiler,
            # and `slot != 'self'` compares handles, so every generator METHOD was refused here
            # (bootstrap-stage2-dumps:myinterpreter.py, `Template.__iter__`).
            _p0 = params[0] if params else None
            if not params or _cm_as_str(_p0[0]) != ('cls' if _is_cm else 'self'):
                return False, (f'generator method without a plain '
                               f'{"cls" if _is_cm else "self"} first param (v0)')
            params = params[1:]   # self/cls is handled by the codegen
    if _is_cm:
        # The newly-accepted @classmethod path is deliberately narrower
        # than the long-standing `self`/free-function one: a `str`/`String`
        # param is nominally in `_SCALARISH` but actually crosses as a
        # `char *` pointer whose bits `__mojo_gen_arg` hands back as a bare
        # int64_t -- string ops on it (`len`, iteration) then operate on
        # the raw address. Accept only genuinely-numeric or unannotated
        # params here (an unannotated bytes/memoryview source still works:
        # the body's `memoryview(x)` / `bytes(x)` constructor re-casts the
        # pointer bits itself -- zipfile `_Extra.split`).
        for pname, pann in params:
            # `pann` is a word in the compiled compiler (an absent annotation is 0), so
            # it is read through `_cm_as_str` before any test against the str sets.
            _ps = _cm_as_str(pann)
            if _ps and _ps not in _INT_ANNS and _ps not in _FLOAT_ANNS:
                return False, (f'@classmethod generator param {pname!r} type '
                               f'{_ps!r} (v0: numeric or unannotated only)')
    # v0: remaining params must be simple positional scalars (or none)
    for pname, pann in params:
        # `pann is not None` first: `_SCALARISH` lists None, but the compiled
        # compiler reads an absent annotation as the word 0, and a set's None
        # member is now its own slot (distinct from the int 0), so the lookup
        # missed and every unannotated generator parameter was refused.
        # In the compiled compiler `pann` is an int64_t word, so `pann is not None` is
        # constant-true and an ABSENT annotation (word 0) was looked up in
        # `_SCALARISH` as the int 0 and refused ("param 'limit' type 0 (v0
        # scalar-only)"), which sent every unannotated-parameter generator to the C++20
        # companion path (SIGSEGV in `_gen_cpp_generator_unit`, funcs_19/20/22, rc=1 on
        # funcs_21). Read it as a str: absent == NULL/'' == unannotated.
        _ps = _cm_as_str(pann)
        if _ps and _ps not in _SCALARISH:
            return False, f'param {pname!r} type {_ps!r} (v0 scalar-only)'
    if getattr(fn, 'kwonly', None):
        _kwbad = _unrepresentable_kwonly(fn)
        if _kwbad:
            return False, f'kwonly params (v0): {_kwbad}'
    _nc_attr = _nested_class_nonliteral_attr(fn)
    if _nc_attr is not None:
        return False, (f'nested class {_nc_attr[0]!r} has a non-literal class '
                       f'attribute {_nc_attr[1]!r} (v0: only literal class '
                       f'attributes are seeded; a value naming a generator '
                       f'local is never assigned)')
    if _uses_cpp_only_runtime(fn):
        # `os.scandir` & co. are lowered by the C++20-coroutine path
        # (cpp_core's DirEntry / fd-relative posix idiom passes); this path's
        # ordinary codegen would call the uncompiled `os` module at run time.
        return False, ('uses os.scandir / fd-relative posix calls, which only the '
                       'C++20-coroutine path lowers')
    kind, why = _generator_value_kind(fn, _static_env(fn, struct_def),
                                   _delegated_yield_kind)
    if kind is None:
        return False, why
    _amb = _ambiguous_yielded_params(fn, struct_name)
    if _amb:
        return False, _ambiguous_slot_message(_amb, 'stack-switch')
    return True, ''


def _uses_cpp_only_runtime(fn: N.FunctionDef) -> bool:
    """Does `fn`'s body call `scandir` / `os.scandir`, or the fd-relative
    `stat(..)` / `close(..)` / `open(.., dir_fd=)`, which only the C++20
    coroutine emitter knows how to lower?"""
    for n in _walk(fn):
        if not isinstance(n, N.CallExpr):
            continue
        f = n.func
        if isinstance(f, N.IdentExpr) and f.name in ('scandir', 'fsencode'):
            return True
        if (isinstance(f, N.MemberExpr) and isinstance(f.obj, N.IdentExpr)
                and f.obj.name in ('os', 'posix')
                and f.member in ('scandir', 'fsencode', 'stat', 'lstat', 'close', 'open')):
            return True
        if isinstance(f, N.IdentExpr) and f.name == 'open' \
                and any(k == 'dir_fd' for k, _v in (n.kwargs or [])):
            return True
    return False


def _ambiguous_slot_message(names: set, slot_noun: str) -> str:
    """The one user-facing diagnostic for an ambiguous yield slot, shared by
    BOTH backends (`_eligible` here and `cpp_async`'s copy of the same gate)
    so the two cannot drift into naming different causes.

    It has to cover BOTH ways a slot can end up in
    `_CALLSITE_PARAM_CONFLICTS`: two call sites that provably DISAGREE, and a
    call site the static scan could not type AT ALL. A message that said only
    "conflicting types" described the first and misdescribed the second, which
    is the case that used to miscompile silently -- so the wording names both
    rather than leaving the reader to wonder why two apparently-compatible
    call sites were rejected. `slot_noun` is the backend's own name for the
    one-fixed-C-value-slot property ("stack-switch"/"compiled")."""
    return (f'yields {sorted(names)!r}, whose call sites do not all pass the '
            f'same statically-known type (they disagree, or one of them the '
            f'static scan could not type at all) — a {slot_noun} generator '
            f'has ONE fixed C value-slot, so this cannot be represented '
            f'without silently truncating a float to int64_t or printing a '
            f'string as its address')


def _ambiguous_yielded_params(fn: N.FunctionDef,
                              struct_name: str | None = None) -> set:
    """Params of `fn` that are BOTH (a) yielded, directly or through an
    expression the static env cannot type, and (b) recorded in
    `_CALLSITE_PARAM_CONFLICTS` for this generator — i.e. the exact set for
    which the single fixed `_KIND_TO_SLOT_CTYPE` slot has no sound answer.

    Deliberately narrow: a param that is NOT yielded is irrelevant (its value
    never crosses the yield ABI), and a yielded param whose call sites all
    agree on a statically-known kind was already resolved by
    `_scan_callsite_param_kinds` into `_CALLSITE_PARAM_KINDS` and typed
    correctly by `_static_env`. Only the genuinely ambiguous remainder — a
    provable disagreement OR a single untypable call site — is reported.

    Two appearances inside a yield value never set the slot's kind and are
    not reported: an ident that is only the RECEIVER of a member access
    (`preferencelist.index(subtype)` — the call's result kind is the slot's,
    measured on Lib/email/message.py's `_find_body`), and a bare tuple
    ELEMENT whose param is hole-only (`_CALLSITE_PARAM_HOLE_ONLY`: no call
    site proved any kind, so the element crosses in the pointer-bits word
    slot `_generator_tuple_slots` gives an unknown-kind element — the same
    slot a `'list:<elem>'` element crosses in — and there is no proven
    scalar kind for it to misread). A direct yield of the same param, and
    any appearance of a param with a PROVEN disagreement, stay refused."""
    # Membership then index on a str-narrowed name: `.get(getattr(fn, 'name',
    # None))` looked the table up with an erased word key in the compiled
    # compiler, always missed, and so a generator whose call sites DISAGREE
    # (funcs/22 `take_every`) was never refused the stack-switch path.
    _gname: str = _cm_as_str(getattr(fn, 'name', None))
    if _gname not in _CALLSITE_PARAM_CONFLICTS:
        return set()
    bad = _as_set(_CALLSITE_PARAM_CONFLICTS[_gname])
    if not bad:
        return set()
    hole_only = set()
    if _gname in _CALLSITE_PARAM_HOLE_ONLY:
        hole_only = _as_set(_CALLSITE_PARAM_HOLE_ONLY[_gname])
    params = fn.params
    if struct_name is not None and params and _cm_as_str(params[0][0]) in ('self', 'cls'):
        params = params[1:]
    # A plain loop with `_cm_as_str` on each name, not `{p[0] for p in params}`: a
    # tuple slot read inside a comprehension is a boxed word in the compiled
    # compiler, so no `ident.name in names` below ever matched, `out` stayed
    # empty and a generator whose call sites DISAGREE (funcs/22 `take_every`,
    # `g(1)` beside `g("a")`) was never refused the stack-switch path.
    # Unpacked as `(name, annotation)`: the index read `params[_pi][0]` answered an empty
    # string for every parameter compiled, so two parameters collapsed into ONE name
    # (T3 `ambiguous.exit take_every names=1`, reference 2) and the conflicted `items`
    # was never matched against the yield (funcs_22).
    names = set()
    for _pn0, _pa0 in params:
        names.add(_cm_as_str(_pn0))
    # A `for` loop over a conflicted parameter yields that parameter's
    # ELEMENTS: `for x in xs: yield x` reads `xs` through the loop target `x`,
    # so a yield of `x` is a yield of `xs` for this rule. Without this the
    # target was invisible, the conflict on `xs` never reached the yield slot,
    # and `gen(["p"])` beside `gen([1])` printed the str as its address
    # (mixed str/int call sites of one generator). `enumerate(xs)` is the one
    # loop whose target is not all element: its FIRST slot is the index, so
    # only the second slot aliases `xs`.
    via: dict = {}
    for n in _walk(fn):
        if not isinstance(n, N.ForStmt):
            continue
        it = n.iterable
        if (isinstance(it, N.CallExpr) and isinstance(it.func, N.IdentExpr)
                and it.func.name == 'enumerate' and len(it.args) == 1):
            it = it.args[0]
            tnames = for_target_names(n.target)
            if len(tnames) == 2:
                tnames = tnames[1:]
        else:
            tnames = for_target_names(n.target)
        if (isinstance(it, N.IdentExpr) and _cm_as_str(it.name) in bad
                and _cm_as_str(it.name) in names):
            for t in tnames:
                via[_cm_as_str(t)] = _cm_as_str(it.name)
    out = set()
    for n in _walk(fn):
        if not isinstance(n, N.YieldExpr):
            continue
        # A parameter that only reaches the yield as an ARGUMENT of a call whose result
        # kind, not the argument kind, sets the slot does not set the slot's kind. That
        # includes calls to this module's own functions (the callee's return kind) and
        # str methods whose result is always `str` regardless of the argument kinds, such
        # as `sep.join(xs)` and `fmt.format(...)`.
        passed_through = set()
        for c in _walk(n.value):
            if not isinstance(c, N.CallExpr):
                continue
            skip_args = False
            if isinstance(c.func, N.IdentExpr) and c.func.name in _MODULE_FUNC_NAMES:
                skip_args = True
            elif isinstance(c.func, N.MemberExpr) and c.func.member in ('join', 'format'):
                skip_args = True
            if skip_args:
                for a in c.args:
                    for sub in _walk(a):
                        passed_through.add(id(sub))
        # Receivers: the `obj` at the root of a member-access chain inside
        # the yield value (`preferencelist` in `preferencelist.index(x)`).
        # The slot takes the ACCESS's result kind, never the receiver's, so
        # a conflicted receiver param is not an ambiguous slot.
        recv_ids = set()
        for m in _walk(n.value):
            if not isinstance(m, N.MemberExpr):
                continue
            _o = m.obj
            while isinstance(_o, N.MemberExpr):
                _o = _o.obj
            if isinstance(_o, N.IdentExpr):
                recv_ids.add(id(_o))
        # Bare tuple elements: a direct `yield (k, part)` element crosses in
        # its tuple slot, not the scalar value slot. Admitted only for a
        # hole-only param (see the docstring); a proven disagreement there
        # is exactly the misread this gate refuses.
        bare_elem_ids = set()
        if isinstance(n.value, N.TupleExpr):
            for _e in n.value.elements:
                if isinstance(_e, N.IdentExpr):
                    bare_elem_ids.add(id(_e))
        for ident in _walk(n.value):
            if not isinstance(ident, N.IdentExpr):
                continue
            if id(ident) in passed_through or id(ident) in recv_ids:
                continue
            _iname: str = _cm_as_str(ident.name)
            if _iname in bad and _iname in names:
                _resolved = _iname
            elif _iname in via:
                _resolved = _cm_as_str(via[_iname])
            else:
                continue
            if id(ident) in bare_elem_ids and _resolved in hole_only:
                continue
            # `yield name in text`: the slot is a bool whatever the operands
            # are, so a param no call site could type crosses no yield ABI.
            if _resolved in hole_only and _cm_as_str(_yield_kind(n.value)) == 'b':
                continue
            out.add(_cm_as_str(_resolved))
    return out


# ── async def / await ───────────────────────────────────────────────────
# `async def f(): ... await <inner> ...` lowers exactly like a generator
# (same __mgco_<f>_body / _start/_resume/_value/_destroy trampolines, same
# register()), except `await <inner>` desugars to a drive-to-completion
# loop that forwards INNER's wait-descriptor upward via __mojo_coro_yield
# -- structurally identical to a generator's `yield from` for-loop, just
# yielding a wait-descriptor instead of a user value. Only mojo_async_sched.c
# (the outermost driver) ever interprets what gets yielded.

_AW_COUNTER = [0]

# name -> [param names in order], for every top-level async/generator def
# in the module CURRENTLY being lowered -- populated fresh at the start of
# each lower() call (never carries over between modules) so a keyword-
# argument await/create_task target (`await f(should_fail=True)`) can be
# resolved to the right positional slot. Same-module only, matching
# _await_target_name's own "bare top-level name" scope.
_PARAM_NAMES: dict[str, list[str]] = {}
# Same keys -> that function's `param_defaults`, for a keyword call that
# leaves a hole before the last parameter it names.
_PARAM_DEFAULTS: dict = {}

# Generator/async-def name -> {unannotated-param-name: yield-kind ('i'/'p'/'d')}
# inferred from a whole-module scan of that generator's CALL SITES, when
# every call passes a statically-typed argument for that positional slot
# and they all agree (the "unanimous cross-call scalar contract" that
# ordinary functions get from _infer_param_types -- a generator's fixed
# single-C-value-kind ABI has no per-call monomorphization, so this is the
# only way a fully-unannotated param like `def g(x): yield x` called
# `g(3.5)` picks up its type). Disagreeing call sites -> slot left out
# (unresolved, defaults to int64_t). Populated fresh at the top of each
# lower(); keyed by bare name, same single-module/single-threaded lifetime
# rationale as _PARAM_NAMES. bugs/hard/CODEGEN_coro_stackswitch_yield_
# kind_identifier_inference.md repro 1.
_CALLSITE_PARAM_KINDS: dict[str, dict[str, str]] = {}

# The SAME contract for ORDINARY `def`s: name -> {unannotated-param-name:
# yield-kind}, from the same single scan (`_scan_callsite_param_kinds` walks
# both halves in one pass, because the evidence is literally the same
# `_argkind` answer). Recorded so that an ordinary function's own parameters
# can be typed where a module-level GENERATOR is passed one of them -- the
# synthesized generator-expression body is exactly that case, since
# `(x * k for x in xs)` inside `def scaled(k)` becomes a top-level
# `__genexp_0(k)` whose `k` is `scaled`'s unannotated parameter. A conflict is
# NOT recorded here: an ordinary function's parameter types are settled later
# by GimpleGen's own inference, and only the unanimous, hole-free half is
# needed to fill the gap `_static_env` would otherwise leave.
_PLAIN_CALLSITE_PARAM_KINDS: dict[str, dict[str, str]] = {}

# Generator/async-def name -> set of unannotated param names whose call-site
# arguments DISAGREE (or include one the static scan could not type at all),
# so `_CALLSITE_PARAM_KINDS` deliberately left them unresolved. A generator
# that YIELDS such a param has no sound single-C-value-kind slot: the
# stack-switch ABI fixes one C type per generator, so the default would
# silently truncate a float to int64_t or print a `char *` as its address.
# `_eligible` refuses those rather than emitting wrong code — see
# CODEGEN_coro_yield_kind_unresolved_callsite, which recorded
# that the "or include one the static scan could not type at all" half of the
# sentence above was specified here but not implemented: a `None` used to
# EMPTY the kind set, so it was neither resolved nor a conflict and the slot
# took `_KIND_TO_SLOT_CTYPE[None]`. It is implemented now; the doc is kept
# only for its two narrower contributing causes and its stdlib measurements.
_CALLSITE_PARAM_CONFLICTS: dict[str, set] = {}

# Generator name -> set of unannotated param names whose call-site evidence
# is HOLES ONLY: every observing call site contributed `None` (the static
# scan could not type the argument at all) and NO site proved any scalar or
# container kind. The hole-vs-disagreement distinction `_classify` already
# computes when it records a conflict: a param in BOTH registries had no
# proven kind anywhere, while a param only in `_CALLSITE_PARAM_CONFLICTS`
# had at least one site prove a kind the others contradict (or a hole beside
# a proven kind). `_ambiguous_yielded_params` admits exactly one shape for
# the hole-only half — a bare tuple element, whose slot is the pointer-bits
# word slot (`''` -> `int64_t` in `_generator_tuple_slots`, the same slot a
# `'list:<elem>'` element crosses in) — because no proven scalar kind exists
# for the slot to misread; a direct yield or a proven disagreement stays
# refused. Lib/email/message.py's `_find_body(part, preferencelist)` (every
# site passes `self` / a subpart / a candidate the scalar scan cannot type)
# is the measured shape. Populated fresh by `_classify`, like its twin.
_CALLSITE_PARAM_HOLE_ONLY: dict[str, set] = {}

# Generator/async-def name -> {unannotated-param-name: (container C type,
# dict value C type or None)} (`MojoList *` / `MojoDict *`), from the same
# whole-module call-site walk and the same verdict rule as
# `_CALLSITE_PARAM_KINDS`: record the slot only when every observing call
# site agrees. This is the CONTAINER half of the parameter evidence a
# synthesized coroutine body needs; the second slot is a dict's VALUE type,
# which a `d[k]` read needs and the container type alone does not give.
#
# It is deliberately a separate table rather than a third tuple kind in
# `_CALLSITE_PARAM_KINDS`: those kinds are the generator's fixed-VALUE-slot
# contract, and a dict has no scalar yield kind at all. Folding `('dict', k)`
# into that table would resolve a slot that used to be a HOLE (a refusal) and
# let `def g(x): yield x` called with a dict compile into an int64_t slot
# holding a dict pointer — the exact silent miscompile the hole rule refuses.
# A container is a fact about how the parameter is CONSUMED (`for`, `sorted`,
# `d[k]`), not about what it yields, so it gets its own table and its own
# reader: `_mark_coro_param_elem_kinds`.
_CALLSITE_PARAM_CONTAINERS: dict[str, dict[str, str]] = {}

# Local/param names bound from create_task/create_raising_task in the async
# def CURRENTLY being lowered -- set by _lower_one_async(_gen) before it
# calls _rewrite_async_stmts, so _await_drive_stmts can tell an `await
# <coro handle>` (generator-resume drive loop) from an `await <Future
# handle>` (Awaitable-protocol waiter-list park). Same per-lower() lifetime
# and single-threaded rationale as _PARAM_NAMES.
_TASK_VARS: set = set()

# Local/param names bound to a CALLABLE VALUE in the async def currently
# being lowered -- parameters (the shim's `_run_word(w)` shape), locals
# aliased from one (`f = w`), and locals bound from a bare async-def name
# (`w = mul`). Set by _lower_one_async(_gen) beside _TASK_VARS, same
# lifetime and rationale. `_await_drive_stmts`/`_async_for_drive_stmts`
# consult it to tell a fresh `await f(args)` on a DEFINED async def
# (construct via f's own `{base}_start`) from `await w(args)` on a
# callable word, whose only correct construction is the ordinary call
# through the word -- the emitter's fnptr/dyn dispatch
# (`mojo_fnptr_call_N` / `mojo_dyn_call`, the same runtime dispatch
# `_cpp_dyn_call_expr` packs for on the cpp backend). Building
# `{base}_start` for a word manufactured a weak stub
# (`__mgco_<module>_<param>_start: unavailable in compiled mode`) and
# drove a no-op: the one stub left in the stage-1 closure dump
# (`__mgco_contextlib_w_start`). Scope-blind like `_TASK_VARS`: evidence
# is collected over the whole function tree (nested defs included) by
# name, which is the same approximation `_scan_task_vars` already makes.
_CALLABLE_WORD_VARS: set = set()

# Parameter annotations that cannot hold a callable value, so a param
# carrying one is never callable-word evidence. Unannotated params (the
# shim shape, and every probe shape) are evidence; a struct-typed param
# is excluded via `_STRUCT_NAMES` at scan time.
_NONCALLABLE_PARAM_ANNS = frozenset((
    'Int', 'Int8', 'Int16', 'Int32', 'Int64', 'Int128',
    'UInt', 'UInt8', 'UInt16', 'UInt32', 'UInt64', 'UInt128',
    'Bool', 'Float16', 'Float32', 'Float64', 'str', 'String',
))

# The result kind of the async unit `_rewrite_async_stmts` is lowering right
# now (a one-cell box, like `_CVAR`'s single-threaded per-unit state; set by
# `_lower_one_async` before its rewrite). It picks the setter each `return`
# uses (`_ASYNC_SETRET_SHIM`).
_ASYNC_RET_KIND: list = ['i']

# Module-wide answer to "what kind does an awaited/driven async call carry?",
# populated by `_register_async_result_kinds` before any unit is lowered (so a
# callee defined AFTER its awaiter still answers). Name -> kind; a name that
# two defs give different kinds maps to None, which the reader refuses rather
# than guess. `_ASYNC_HANDLE_KIND` is the same for a variable bound from a
# call (or `create_task(call)`) to such a name.
_ASYNC_RESULT_KIND: dict = {}
_ASYNC_HANDLE_KIND: dict = {}
# Per-function handle kinds to avoid cross-function name collisions.
_ASYNC_HANDLE_KIND_BY_FUNC: dict = {}
# Current function being rewritten (for scope-aware lookups).
_ASYNC_CUR_FUNC: str | None = None

# Bare names of struct `async def` METHODS in the module currently being
# lowered that passed async-method eligibility -- populated fresh at the
# top of each lower() call. Lets `await <obj>.<name>(...)` at a call site
# be recognised as an async-method await (constructed via the struct's own
# __mgco_<Struct>_<name>_start, driven by the generic await drive loop).
_ASYNC_METHOD_NAMES: set = set()

# Bare names of top-level `async def` functions in the module currently being
# lowered that PASSED async (or async-generator) eligibility -- populated
# fresh at the top of each lower() call, from the same `_eligible_async*`
# verdicts that decide whether the function is lowered at all. This is the
# static evidence `_scan_handle_vars` uses to know that `var c = f(...)`
# binds a real coroutine handle: only a function this module actually
# compiled has a `__mgco_<name>_start` for the ordinary call path to reach,
# so a name bound from any other call is not a handle. Deliberately
# same-module only -- a cross-module `async def` callee is not visible to
# this pass, so a var bound from one is still refused rather than guessed.
_ASYNC_FN_NAMES: set = set()

# Bare names of EVERY top-level `async def` in the module currently being
# lowered, eligible or not -- populated fresh at the top of each lower()
# call next to _MODULE_FUNC_NAMES. The await-eligibility coherence check
# (`_bare_await_callee_refused`) asks of a bare-name await callee in this
# module: claimed by the stack-switch lowering (_ASYNC_FN_NAMES) or not?
# An unclaimed module callee was refused the stack-switch path and falls
# to the C++ backend, whose `_mojoasync_*_start` the A3 drive loop cannot
# drive -- addressing it as `__mgco_<module>_<name>_start` emits a weak
# stub. Same-module only, exactly like _ASYNC_FN_NAMES: an imported
# callee is not judged here (its defining module's own lower() decided
# its backend when it was compiled).
_MODULE_ASYNC_NAMES: set = set()

# This module's OWN top-level `async def` FunctionsDefs by bare name --
# plain async defs and async GENERATORS in twin tables, filled fresh at
# the top of each lower() call (before the method fixpoint, so eligibility
# can consult them in any source order). The evidence `_await_stmt_ok`'s
# bare-name arm needs: `await f(...)` drives a coroutine constructed by
# calling `__mgco_<f>_start`, which exists ONLY when `f` is one of these
# defs AND that def itself passes `_eligible_async*`. Anything else the
# old rule waved through by spelling alone -- a local bound to a nested
# closure returned from a factory (`inner = Deco()(work); await inner()`),
# an imported async function, `await anext(g)`, a parameter callee --
# emitted a call to a `_start` symbol no backend defines, which the
# ordinary lowering stubbed as "unavailable in compiled mode" returning
# 0 (measured: prints the stub message + 0 where CPython prints 42).
# Refusing those shapes HERE makes the containing function
# stack-switch-INELIGIBLE instead of silently wrong: it falls to the
# C++20 backend, which either lowers it correctly (its param-callee /
# anext arms) or refuses it by name at generation. Deliberately
# same-module only, like `_ASYNC_FN_NAMES`: a cross-module bare-name
# await measured as the same stub (`__mgco_afn_start`), so no working
# shape is lost by refusing it on this backend.
_TOP_ASYNC_FNS: dict = {}
_TOP_ASYNC_GEN_FNS: dict = {}

# Names whose eligibility `_bare_async_callable_ok` is currently
# recomputing, up-stack: async defs that await EACH OTHER (a cycle) are
# judged optimistically at the back-edge -- if either passes every other
# check the main lower loop lowers both and both `_start` symbols exist;
# if one fails another check it is refused there and its caller is
# refused at drive time by the ordinary eligibility re-check in the
# main loop. Cleared at the top of each lower() call.
_ELIG_CHECKING: set = set()

# Names of every StructDef in the module currently being lowered --
# populated fresh at the top of each lower() call. Lets a struct-typed
# PARAM on a top-level (non-method) async def keep its pointer type: it is
# unpacked from its `__mojo_gen_arg` slot with a `(<T> *)` cast (structs
# cross the C boundary as `T *` -- BUG-2026-030) and passed to the body as
# a real typed `<T> *` C param, instead of collapsing to an opaque
# int64_t. See “COMPILE_FAIL: asyncio/queues.py” gap 2.
_STRUCT_NAMES: set = set()

# Names (bare and `__mgco_<outer>_<name>`-qualified) of nested async
# GENERATORS that capture enclosing-function locals in a shape the
# capture-box threading cannot reach -- currently: driven from a
# further-nested `async def` sibling's `async for`/await loop
# (`_called_from_nested_async`). Populated during `_hoist_nested_async` and
# consulted by the C++ generator emitter (`cpp_async._gen_cpp_generator_
# unit`), which has no capture model of its own and would otherwise emit a
# body referencing the captured name where it does not exist. Populated on
# BOTH backends by `_scan_unthreadable_nested_async_gens` (see
# `_nested_async_drive_unthreadable`), and consulted by the C++ GENERATOR
# and async emitters.
_UNTHREADABLE_NESTED_ASYNC_GENS: set = set()


def _is_struct_param(pann) -> bool:
    return isinstance(pann, str) and pann in _STRUCT_NAMES


# ── native Future-class bridge ─────────────────────────────────────────
# A user/stdlib class whose `__await__` (or `__iter__`) is the *standard*
# Awaitable-protocol generator:
#
#     def __await__(self):
#         if not self.done():
#             [<simple self.<attr> = ... assigns>]
#             yield self
#         [if not self.done(): raise RuntimeError(...)]
#         return self.result()
#
# is recognised structurally and mapped ONTO the native A3 `MojoFuture`
# handle model this runtime already provides: an instance of the class IS
# an `int64_t` future handle (`__mojo_future_new()`), its constructor
# lowers exactly like `create_future()`, `.done()/.result()/.set_result()`
# lower to the `__mojo_future_*` shims (via the existing sync + async
# Future-op hooks, which fire once the receiver is a bare int64_t), and
# `await <instance>` parks on the native waiter list via
# `__mojo_async_await_future` -- composing with cross-coroutine wakeup,
# `create_task` concurrency and deque round-tripping already in place.
#
# Conservative: the class is REPLACED by the native handle wholesale (its
# StructDef is dropped, every `: <Cls>` annotation becomes `Int`, every
# `<Cls>(...)` call becomes `create_future()`). A class of this shape that
# ALSO carries other state/methods callable on an instance is out of
# scope for v0 -- but the standard asyncio `Future.__await__` shape this
# targets has exactly `done`/`result`/`set_result` as its awaited surface.
_NATIVE_FUTURE_CLASSES: set = set()


def _is_bare_self_call(node, name: str) -> bool:
    return (isinstance(node, N.CallExpr) and isinstance(node.func, N.MemberExpr)
            and node.func.member == name and not node.args
            and not getattr(node, 'kwargs', None)
            and isinstance(node.func.obj, N.IdentExpr)
            and node.func.obj.name == 'self')


def _is_not_self_done(node) -> bool:
    return (isinstance(node, N.UnaryOp) and node.op == 'not'
            and _is_bare_self_call(node.operand, 'done'))


def _is_standard_await_generator(m) -> bool:
    if not (isinstance(m, N.FunctionDef) and m.name in ('__await__', '__iter__')):
        return False
    if not any(isinstance(n, N.YieldExpr) for n in _walk(m)):
        return False
    body = [s for s in m.body if not isinstance(s, getattr(N, 'PassStmt', ()))]
    if not body:
        return False
    last = body[-1]
    if not (isinstance(last, N.ReturnStmt) and _is_bare_self_call(last.value, 'result')):
        return False
    for s in body[:-1]:
        if isinstance(s, N.IfStmt) and _is_not_self_done(s.condition):
            for inner in s.then_body:
                if (isinstance(inner, N.ExprStmt)
                        and isinstance(inner.value, N.YieldExpr)
                        and isinstance(inner.value.value, N.IdentExpr)
                        and inner.value.value.name == 'self'):
                    return True
    return False


def _detect_native_future_classes(stmts: list) -> None:
    _NATIVE_FUTURE_CLASSES.clear()
    for s in stmts:
        if isinstance(s, N.StructDef) and any(
                _is_standard_await_generator(m) for m in s.methods):
            _NATIVE_FUTURE_CLASSES.add(s.name)


def _rewrite_native_future_refs(stmts: list) -> list:
    """In-place: drop native-future StructDefs, rewrite `: <Cls>`
    annotations to `Int`, rewrite `<Cls>(...)` construction to
    `create_future()`."""
    if not _NATIVE_FUTURE_CLASSES:
        return stmts

    def fix(node):
        if node is None or not hasattr(node, '__dict__'):
            return
        # constructor call -> create_future()
        if (isinstance(node, N.CallExpr) and isinstance(node.func, N.IdentExpr)
                and node.func.name in _NATIVE_FUTURE_CLASSES):
            node.func = N.IdentExpr(name='create_future')
            node.args = []
            if hasattr(node, 'kwargs'):
                node.kwargs = []
        for k in _ast_field_names(node):
            v = getattr(node, k, None)
            if k in ('line', 'col'):
                continue
            if k in ('type_ann', 'return_type') and v in _NATIVE_FUTURE_CLASSES:
                setattr(node, k, 'Int')
            elif k == 'params' and isinstance(v, list):
                node.params = [(pn, 'Int' if pa in _NATIVE_FUTURE_CLASSES else pa)
                               for pn, pa in v]
            elif isinstance(v, list):
                for x in v:
                    fix(x)
            elif hasattr(v, '__dict__'):
                fix(v)

    for s in stmts:
        fix(s)
    return [s for s in stmts
            if not (isinstance(s, N.StructDef) and s.name in _NATIVE_FUTURE_CLASSES)]


def _resolve_call_args(name: str, node: gimple_ctypes.CallExpr, cvar: str) -> list:
    """Positional args, in order, for a call to `name(...)` -- resolving
    any keyword arguments via _PARAM_NAMES when known. Falls back to
    positional-only (kwargs dropped) if `name` wasn't seen -- the emitted
    call then has the wrong arity, caught by the compile/link gate, not a
    silent miscompile (same trust-the-gate posture _await_target_name
    itself documents)."""
    args = list(node.args)
    kwargs = list(getattr(node, 'kwargs', None) or [])
    if not kwargs:
        return [_rewrite_async_expr(a, cvar) for a in args]
    params = _PARAM_NAMES.get(name)
    if not params:
        return [_rewrite_async_expr(a, cvar) for a in args]
    resolved = [None] * len(params)
    for i, a in enumerate(args):
        resolved[i] = a
    for k, v in kwargs:
        if k in params:
            resolved[params.index(k)] = v
    # Omitted TRAILING parameters are left off: the `_start` call pads them
    # from the declared defaults. A hole before a supplied argument has to be
    # filled here; this used to be 0 whatever the default said, so
    # `await f(2, b=5)` against `def f(a, b=0, tag=1)` ran with `tag=0`.
    while resolved and resolved[-1] is None:
        resolved.pop()
    defaults = _PARAM_DEFAULTS.get(name) or {}
    out = []
    for i in range(len(resolved)):
        a = resolved[i]
        if a is None:
            a = defaults.get(params[i])
            if a is None or not _default_is_faithful_literal(a):
                out.append(N.IntLiteral(value=0))
                continue
        out.append(_rewrite_async_expr(a, cvar))
    return out


def _is_asyncio_run_call(node) -> bool:
    return (isinstance(node, N.CallExpr) and isinstance(node.func, N.MemberExpr)
            and node.func.member == 'run' and len(node.args) == 1
            and isinstance(node.func.obj, N.IdentExpr) and node.func.obj.name == 'asyncio')


def _is_asyncio_awaitable_pred_call(node) -> bool:
    """`asyncio.iscoroutine(x)`, one argument.

    Only `iscoroutine`. `isawaitable` is the same question and lowers to the
    same call, but it is NOT a member of `asyncio` in CPython 3.14 (it is
    `inspect.isawaitable`), so a lowering for it here would make the compiled
    path answer where CPython raises `AttributeError` -- a divergence this
    rewrite has no business introducing. Named for what it recognises rather
    than for the predicate's subject. See `_rewrite_asyncio_run`'s arm."""
    return (isinstance(node, N.CallExpr) and isinstance(node.func, N.MemberExpr)
            and node.func.member == 'iscoroutine' and len(node.args) == 1
            and isinstance(node.func.obj, N.IdentExpr)
            and node.func.obj.name == 'asyncio')


def _unwrap_transfer(node):
    """Strip a leading `^` transfer sigil (`task^`)."""
    if isinstance(node, N.UnaryOp) and node.op == '^':
        return node.operand
    return node


def _is_create_task_call(node) -> bool:
    return (isinstance(node, N.CallExpr) and isinstance(node.func, N.IdentExpr)
            and node.func.name in ('create_task', 'create_raising_task'))


def _is_task_wait_call(node, task_vars: set) -> bool:
    if not (isinstance(node, N.CallExpr) and isinstance(node.func, N.MemberExpr)
            and node.func.member == 'wait' and not node.args):
        return False
    obj = _unwrap_transfer(node.func.obj)
    return isinstance(obj, N.IdentExpr) and obj.name in task_vars


def _await_target_name(node) -> str | None:
    """If `node` is a plain call to a bare top-level name (the only fresh
    await target v0 forwards -- trusting the callee is itself eligible; if
    it isn't, the emitted call to a nonexistent __mgco_<name>_start just
    fails to link, caught by the gate, not a silent miscompile)."""
    if isinstance(node, N.CallExpr) and isinstance(node.func, N.IdentExpr):
        return node.func.name
    return None


def _bare_async_callable_ok(name, nested_names, shadow_names) -> bool:
    """True iff a bare-name `await name(...)` in the body being judged
    constructs its coroutine from a `_start` symbol THIS backend will
    actually emit: a nested `async def` of this very body (hoisted and
    qualified by `_drive_callee_base`), or this module's own top-level
    plain `async def` that itself passes `_eligible_async`. A name the
    body binds itself (parameter, local) shadows any top-level def of
    the same spelling -- the drive loop is name-based, so accepting it
    would call the top-level function instead of the bound value.
    Everything else (a returned nested closure, an import, anext, a
    parameter callee, an async GENERATOR) is refused here so the caller
    falls to the C++ backend instead of stubbing -- see
    `_TOP_ASYNC_FNS`'s comment for the measurements."""
    if name in nested_names:
        return True
    if name in shadow_names:
        return False
    fn = _TOP_ASYNC_FNS.get(name)
    if fn is None:
        return False
    if name in _ELIG_CHECKING:
        return True
    _ELIG_CHECKING.add(name)
    try:
        return _eligible_async(fn)[0]
    finally:
        _ELIG_CHECKING.discard(name)


def _bare_async_gen_ok(name, nested_names, shadow_names) -> bool:
    """The `_async_for_drive_stmts` twin of `_bare_async_callable_ok`:
    `async for x in name(...):` only ever drives a compiled async
    GENERATOR, so the whitelist is this body's nested async defs plus
    this module's own top-level async generators that pass
    `_eligible_async_gen`."""
    if name in nested_names:
        return True
    if name in shadow_names:
        return False
    fn = _TOP_ASYNC_GEN_FNS.get(name)
    if fn is None:
        return False
    if name in _ELIG_CHECKING:
        return True
    _ELIG_CHECKING.add(name)
    try:
        return _eligible_async_gen(fn)[0]
    finally:
        _ELIG_CHECKING.discard(name)


def _dyn_arg_ok(a, double_names) -> bool:
    """One argument of an await-through-value call: a literal (packed
    kinded by the drive arm), or a name whose static kind is not double
    (a double name packed as an int word would silently truncate; a
    double LITERAL travels kinded and the runtime refuses it loudly
    for callees that cannot take a float register)."""
    if isinstance(a, (N.StringLiteral, N.TstringLiteral, N.FloatLiteral,
                      N.BoolLiteral, N.IntLiteral)):
        return True
    if isinstance(a, N.IdentExpr):
        return _cm_as_str(a.name) not in double_names
    return False


def _dyn_args_ok(inner, double_names) -> bool:
    """The argument half of `_dyn_value_call_ok`: every positional is a
    literal or a non-double name (no star spreads -- the composition
    arm packs positionally only) and every keyword value likewise."""
    for _a in (getattr(inner, 'args', None) or []):
        if isinstance(_a, N.UnaryOp):
            return False
        if not _dyn_arg_ok(_a, double_names):
            return False
    for _kn, _kv in (getattr(inner, 'kwargs', None) or []):
        if not _dyn_arg_ok(_kv, double_names):
            return False
    return True


def _dyn_value_call_ok(inner, name, shadow_names, call_bound_names,
                       double_names) -> bool:
    """True iff `await name(...)` is the composition shape: `name` is a
    local this body bound FROM A CALL (`f = make()`, `inner =
    Deco()(work)`), so the value it holds at run time is a callable
    word the runtime composition helper (`__mojo_async_run_dyn_value`)
    can call and drive on either backend's registry. A parameter (no
    call binding in this body) or a name bound from a non-call keeps
    the round-2 loud refusal -- its provenance, and therefore whether
    the word is callable at all, is not established here. Star spreads
    keep the refusal too: the composition arm packs positionally only
    (the C++ param-callee arm remains the fallback for those)."""
    if name not in shadow_names or name not in call_bound_names:
        return False
    return _dyn_args_ok(inner, double_names)


def _await_held_handle(node):
    """`await task^` / `await task` -- awaiting an ALREADY-CONSTRUCTED
    coroutine handle (e.g. one held from create_task/create_raising_task),
    as opposed to a fresh `f(args)` call. Returns the handle IdentExpr, or
    None."""
    u = _unwrap_transfer(node)
    return u if isinstance(u, N.IdentExpr) else None


def _is_future_wait_call(node) -> bool:
    """`await <expr>.wait()` -- an Event.wait() bound-method call, no args.
    Lowers onto __mojo_async_await_event_wait (the same Future waiter list).
    `<expr>` must evaluate to an int64_t Event handle."""
    return (isinstance(node, N.CallExpr) and isinstance(node.func, N.MemberExpr)
            and node.func.member == 'wait' and not node.args
            and not getattr(node, 'kwargs', None))


def _is_async_method_call(node) -> bool:
    """`await <obj>.<method>(args)` where `<method>` is a compiled struct
    `async def` method (name in _ASYNC_METHOD_NAMES). The generic await
    drive loop constructs the coroutine by leaving the `<obj>.<method>(...)`
    call in place -- the ordinary type-aware codegen lowers it to
    `__mgco_<Struct>_<method>_start(obj, args...)` via _generator_method_api
    -- then drives it exactly like a top-level `await f(args)`.

    Keyword arguments ride along unchanged: the parser records keyword-only
    parameters in `fn.params` itself, so `<base>_start` carries their slots
    and the ordinary call lowering binds them by name (with defaults from
    `param_defaults`), exactly as for a top-level awaited function. The old
    blanket `not kwargs` refusal pushed `await obj.m(commands=X)` shapes
    (Lib/pdb.py's `set_trace_async`) off the stack-switch path entirely,
    where the ctor call beside them then refused in the cpp emitter."""
    return (isinstance(node, N.CallExpr) and isinstance(node.func, N.MemberExpr)
            and node.func.member in _ASYNC_METHOD_NAMES)


def _await_stmt_ok(s, task_vars: set, nested_names=frozenset(),
                   shadow_names=frozenset(), call_bound_names=frozenset(),
                   double_names=frozenset(), callable_words=frozenset(),
                   capturing_nested=frozenset()) -> bool:
    inner = s.value.value
    if _is_asyncio_sleep_call(inner) or _is_asyncio_sock_recv_call(inner):
        return True
    _tn = _await_target_name(inner)
    if _tn is not None:
        # A DIRECT await of a capturing nested def of this (async)
        # body: the callee materializes as the C++ nested closure
        # (see `_nested_def_captures`), so the SS drive addresses it
        # through the dyn-value helper, not a `__mgco_` `_start` --
        # admitted only under the dyn arm's argument discipline
        # (no spreads, no double names). Capture-free nested defs
        # keep the defined-callee whitelist below (SS-hoisted).
        if _cm_as_str(_tn) in capturing_nested:
            return _dyn_args_ok(inner, double_names)
        if _bare_async_callable_ok(_tn, nested_names, shadow_names):
            return True
        # A callable WORD -- a parameter/alias proven by
        # `_scan_callable_word_vars` to hold a callable value. The
        # stack-switch lowering (`_await_drive_stmts`) leaves this call as
        # an ordinary dyn call through the word, so it is eligible here,
        # exactly as `_bare_await_callee_refused` exempts it. Without this
        # the whitelist refuses `await w()` (a param callee), the C++ twin
        # refuses it too, and the module falls back to source.
        if _cm_as_str(_tn) in callable_words:
            return True
        return _dyn_value_call_ok(inner, _tn, shadow_names,
                                  call_bound_names, double_names)
    if _is_future_wait_call(inner):
        return True
    if _is_async_method_call(inner):
        return True
    if isinstance(_unwrap_transfer(inner), N.MemberExpr):
        # `await <expr>.<field>` -- a Future/Event HANDLE held in a struct
        # field (e.g. queues.py's `await self._finished` shape). Parked on
        # its waiter list via __mojo_async_await_future.
        return True
    h = _await_held_handle(inner)
    if h is None:
        return False
    # `await task^`/`await task` where task came from create_task, OR
    # `await <future handle>` (Awaitable protocol) -- a bare local/param
    # name that isn't a known task var is treated as a Future handle.
    return True


def _scan_task_vars(fn: N.FunctionDef) -> set:
    """Local vars this function's own body binds from `create_task`/
    `create_raising_task` -- the only handles `await <var>^` may target.

    The `isinstance(s.target, ...)` half of the name extraction used to test
    the STATEMENT instead, so a bare `task = create_task(f())` with no `var`
    keyword never registered and `<task>.wait()` was refused for a shape it
    supports. Same one-token class as the identical line in
    `_scan_handle_vars`; both fixed together."""
    tv = set()
    for s in _walk(fn):
        if (isinstance(s, (N.AssignStmt, N.VarDecl))
                and _is_create_task_call(getattr(s, 'value', None))):
            name = s.name if isinstance(s, N.VarDecl) else (
                s.target.name if isinstance(s.target, N.IdentExpr) else None)
            if name:
                tv.add(name)
    return tv


def _nested_def_captures(fn: N.FunctionDef, nested_def) -> bool:
    """True iff the `async def` directly nested in `fn`'s body reads a
    name `fn` binds (parameter or local) without binding it itself --
    a closure capture. This is the split the stack-switch hoist
    itself makes: a capture-free nested def of an async body is
    hoisted to a `__mgco_` unit the SS drive loop can resume, while a
    capturing one is left to the C++ nested-closure pass (measured:
    its word is a cpp `{base}_make_closure` bound method whose
    `_start` returns a `MojoAsync *` the SS resume loop dereferences
    as a `MojoGenerator *` -- rc138 crash, where CPython answers the
    captured sum). Capturing nested defs therefore route through
    the cross-backend dyn-value drive (`__mojo_async_run_dyn_value`)
    at both eligibility (`_async_awaits_ok`) and lowering
    (`_lower_one_async`'s value-name set), never the SS loop."""
    _enc = _await_bound_names(fn)
    _own = _scope_bound_names(nested_def)
    for _n in _walk(nested_def):
        if isinstance(_n, N.IdentExpr):
            _nm = _cm_as_str(_n.name)
            if _nm in _enc and _nm not in _own:
                return True
    return False


def _capturing_nested_names(fn: N.FunctionDef) -> set:
    """Names of the `async def`s directly in `fn`'s body that capture
    `fn`'s names (`_nested_def_captures`)."""
    _out = set()
    for _s in (getattr(fn, 'body', None) or []):
        if (isinstance(_s, N.FunctionDef)
                and getattr(_s, 'is_async', False)
                and _nested_def_captures(fn, _s)):
            _out.add(_cm_as_str(_s.name))
    return _out


def _scan_callable_word_vars(fn: N.FunctionDef) -> set:
    """Names in `fn`'s tree bound to a callable VALUE -- the evidence
    `_await_drive_stmts` needs to leave a fresh `await w(args)` as an
    ordinary call through the word instead of building a nonexistent
    `{base}_start` for it.

    Three provenances, matching the cpp backend's dynamic-word gate
    (`_cpp_callee_is_dynamic_word`'s param/word-local proofs) as far as
    this middle tier can prove them statically:

      * a parameter of `fn` or of any nested def in its tree (the
        `async def _run_word(w)` shim shape -- a word the CALLER filled
        with a compiled async function's `_start` pointer or a closure
        word), excluding `self`/`cls` and params annotated with a
        scalar or struct type, which cannot hold a callable;
      * a local bound from such a name (`f = w`), transitively;
      * a local bound from a bare async-def name (`w = mul`, a nested
        `async def`'s name included -- its value materializes as the
        hoisted unit's `_start` word; a CAPTURING nested def's name
        is excluded here and admitted as dyn-value provenance
        instead, see `_nested_def_captures`).

    A name bound from anything else (a literal, a call result, an
    arithmetic expression) is deliberately NOT evidence: `n = 1;
    await n(2)` then keeps the defined-callee construction (and, on
    the cpp backend, its honest whole-module refusal) instead of a
    dynamic call through an integer. Pinned by
    `test_await_callable_param_gimple.py`."""
    cv = set()
    async_sources = set(_ASYNC_FN_NAMES)
    for node in _walk(fn):
        if not isinstance(node, N.FunctionDef):
            continue
        if getattr(node, 'is_async', False):
            async_sources.add(_cm_as_str(node.name))
        for pn, pa in (getattr(node, 'params', None) or []):
            pname = _cm_as_str(pn).lstrip('*')
            if not pname or pname in ('self', 'cls'):
                continue
            if pa is not None:
                pann = _cm_as_str(pa)
                if pann in _NONCALLABLE_PARAM_ANNS or pann in _STRUCT_NAMES:
                    continue
            cv.add(pname)
    # A local bound from a CAPTURING nested async def of this body
    # (`f = inner` where inner closes over this body's names) is
    # deliberately NOT callable-word evidence: its word materializes
    # as the C++ nested closure's bound method, whose handle the SS
    # resume loop cannot drive (see `_nested_def_captures`). Those
    # locals are admitted instead as dyn-value provenance
    # (`_async_awaits_ok`'s widened call-bound set), which packs the
    # arguments and drives either backend's handle. Capture-free
    # nested defs keep the evidence below (SS-hoisted `_start` word).
    _cap_nested = _capturing_nested_names(fn)
    binds = []
    for s in _walk(fn):
        if not isinstance(s, (N.AssignStmt, N.VarDecl)):
            continue
        val = getattr(s, 'value', None)
        if not isinstance(val, N.IdentExpr):
            continue
        tname = _cm_as_str(s.name) if isinstance(s, N.VarDecl) else (
            _cm_as_str(s.target.name)
            if isinstance(s.target, N.IdentExpr) else None)
        if tname:
            binds.append((tname, _cm_as_str(val.name)))
    changed = True
    while changed:
        changed = False
        for tname, src in binds:
            if tname not in cv and (src in cv or (src in async_sources
                                                  and src not in _cap_nested)):
                cv.add(tname)
                changed = True
    return cv


def _scan_handle_vars(fn: N.FunctionDef, coro_names: set) -> set:
    """Local vars this function's own body binds to a LIVE coroutine handle:
    from `create_task(...)`/`create_raising_task(...)`, or from a bare call to
    a supported compiled `async def` in the SAME module (`var c = work(5)`).

    That second form is what `asyncio.run(c)` needs: the call is already
    lowered to `__mgco_<name>_start(...)` by the ordinary call path (it is
    registered in `_async_api`), so `c` genuinely holds a handle by the time
    the `asyncio.run` statement is reached — the static evidence needed is
    just that this function binds the name from such a call, which is exactly
    what this pre-scan establishes. A name bound from anything else (a
    literal, a parameter, an arbitrary expression, a call to a function that
    is NOT in `coro_names`) is deliberately NOT here: driving a non-handle is
    a reinterpret-cast of an arbitrary int64_t as `MojoGen *`, which is the
    silent miscompile the existing non-call refusal exists to prevent.

    Kept separate from `_scan_task_vars` on purpose: `.wait()` on a var bound
    from `create_task` is the supported shape, and `.wait()` on a plain
    coroutine handle is not a thing in either Python or this codegen, so
    widening that set here would not be an improvement.
    """
    hv = set()
    for s in _walk(fn):
        val = getattr(s, 'value', None)
        if not isinstance(s, (N.AssignStmt, N.VarDecl)) or not isinstance(val, N.CallExpr):
            continue
        if not (_is_create_task_call(val)
                or (isinstance(val.func, N.IdentExpr) and val.func.name in coro_names)):
            continue
        # `isinstance(s.target, ...)` -- testing the STATEMENT was the bug:
        # a bare `c = work(5)` (no `var`) is an AssignStmt, so the check
        # never held and the name was dropped, refusing exactly the shape
        # this function exists to accept.
        name = s.name if isinstance(s, N.VarDecl) else (
            s.target.name if isinstance(s.target, N.IdentExpr) else None)
        if name:
            hv.add(name)
    return hv



# ── `await` nested inside a call's argument list ────────────────────────────
# Shared by BOTH coroutine backends (the A3 stack-switch pass below and the
# C++20-coroutine emitter in mojo/backend_gimple/cpp_async.py, which imports
# these from here). Both are STATEMENT emitters -- neither can suspend from
# the middle of a C expression -- so an `await` in argument position has to
# be hoisted into its own statement before either can lower the function.


def _has_call_outside(node, keep_ids) -> bool:
    """True iff a `CallExpr` appears anywhere under `node` whose id is not
    in `keep_ids`."""
    for n in gimple_exprtypes._walk_ast(node):
        if id(n) in keep_ids:
            continue
        if isinstance(n, gimple_ctypes.CallExpr):
            return True
    return False


def _is_simple_await_target(expr) -> bool:
    """True for the awaited expressions this hoist is willing to move: a
    call, a bare name, or an attribute chain over those. Anything else
    could have an evaluation order of its own inside it."""
    if isinstance(expr, (gimple_ctypes.CallExpr, gimple_ctypes.IdentExpr)):
        return True
    if isinstance(expr, gimple_ctypes.MemberExpr):
        return isinstance(expr.obj, (gimple_ctypes.IdentExpr,
                                     gimple_ctypes.MemberExpr))
    return False


def _sole_await_arg(call):
    """The single `AwaitExpr` among `call`'s argument VALUES when the await
    is the call's SOLE argument (positional or keyword), else None. Two
    arguments where one is an await is deliberately not matched: hoisting
    the second would jump it ahead of the first's evaluation."""
    # Index loops over typed list views, not a comprehension and a `for _kn, kv in
    # kwargs` unpack: on the self-hosted path the pair target is a boxed word and
    # `mojo_list_get_int` read a keyword pair's slot through a non-list (SIGSEGV in
    # stage2's `hoist_awaits_from_call_args` for any call).
    _args = _as_list(call.args)
    _found: list = []
    for _ai in range(len(_args)):
        if isinstance(_args[_ai], gimple_ctypes.AwaitExpr):
            _found.append(_args[_ai])
    if len(_args) > 0 and len(_args) != 1:
        return None
    _kws = _as_list(call.kwargs)
    for _ki in range(len(_kws)):
        _kv = _kws[_ki][1]
        if isinstance(_kv, gimple_ctypes.AwaitExpr):
            _found.append(_kv)
    return _found[0] if len(_found) == 1 else None


def _copy_call_with_replaced_arg(call, aw, tmp):
    """A shallow copy of `call` with the sole `AwaitExpr` argument `aw`
    replaced by `IdentExpr(tmp)`. Copies rather than mutates so anything
    still holding a reference to the original is unaffected; every node
    here is a plain dataclass, so a field-wise copy is exact."""
    import copy
    new = copy.copy(call)
    repl = gimple_ctypes.IdentExpr(name=tmp)
    new.args = [repl if a is aw else a for a in call.args]
    new.kwargs = [(_kn, repl if kv is aw else kv)
                  for _kn, kv in (getattr(call, 'kwargs', None) or [])]
    return new


# Monotonic counter behind the `await_tmp_<n>` temporaries this file's hoist
# introduces (see `_hoist_awaits_from_call_args`'s docstring — including why
# the name must NOT carry a leading underscore). Module level, like this
# module's other compile-time rewrite state (`_AW_COUNTER` / `_CVAR` /
# `_TASK_VARS`), because `_hoist_stmt` — the recursive per-statement worker
# — needs it too; reset at the start of every top-level call, so the names
# are deterministic per function body.
_AWAIT_TMP = [0]


def _hoist_awaits_from_call_args(body: list) -> list:
    """Hoist an `await` out of a CALL'S ARGUMENT LIST into a preceding
    assignment, so the compiled coroutine emitter only ever sees an
    `await` in statement position.

        out.append(await step1(i))      #  ->  await_tmp_1 = await step1(i)
                                       #      out.append(await_tmp_1)

    A narrow, DOCUMENTED source-level simplification in the same family as
    `_inline_single_use_task_composition` (which inlines a single-use
    `create_task(f(...))` into `await f(...)`). Both exist because this
    codegen's coroutine body model is a STATEMENT emitter with no way to
    suspend from the middle of a C++ expression.

    An `await` in argument position was refused outright, at any nesting
    depth, which made a very ordinary async accumulation loop
    uncompilable: `for i in range(3): results.append(await fetch(i))`.
    Splitting the statement by hand (`v = await fetch(i);
    results.append(v)`) compiled fine, so the gap is purely the nesting
    and not the loop, the method call, or the container.

    **Only provably order-preserving cases are rewritten.** Hoisting moves
    the awaited expression to BEFORE the rest of its statement, so it is
    safe exactly when nothing else in that statement has an evaluation
    order the move could disturb. Three conditions encode that:

    1. the `await` is the SOLE argument of its immediate enclosing call
       (`_sole_await_arg`) — no earlier sibling argument to jump ahead of;
    2. **condition 1's enclosing call is the only `CallExpr` anywhere in
       the whole top-level statement** — no later sibling call either.
       Since the awaited sub-expression's own callee is a call, this is
       also what guarantees nothing else inside the statement is a call;
    3. the awaited expression is a call, a bare name, or an attribute
       chain over those (`_is_simple_await_target`) — nothing else inside
       it can have an order of its own.

    A statement matching all three is replaced by the `await` assignment
    followed by the rewritten statement. Anything else is left
    COMPLETELY untouched, and the un-hoisted `await` then fails the
    ordinary eligibility check, so the function falls back to the honest
    whole-module refusal exactly like any other not-yet-supported shape.
    This is never a silent-miscompilation risk: either the
    provably-equivalent shape is detected and hoisted, or nothing changes
    at all.

    Multiple awaits in one statement are hoisted LEFT TO RIGHT into
    `_t0, _t1, ...`, which is their Python evaluation order, and the
    assignments are emitted in that order ahead of the statement.

    Idempotent: after a pass no `AwaitExpr` remains inside any call
    argument, so a second call finds nothing and is a no-op.

    The temporaries are named `await_tmp_<n>` from a per-call counter.

    **Plainly, with no leading underscore, and that is load-bearing.**
    This started out as `__await_tmp_<n>`, matching this module's other
    private-name convention (`_AW_COUNTER`, `_CVAR`, `_TASK_VARS`), and
    the A3 stack-switch backend silently produced
    `/* ct param or undeclared: __await_tmp_1 */` — a constant 0 read
    instead of the awaited value. A name with a leading double underscore
    is not resolvable as a local there; `await_tmp_1` (and every other
    plain-identifier spelling tried) is. The failure was SILENT: the
    program compiled, linked and ran, and printed 0 where the awaited
    value belonged.

    The name is deliberately NOT added to any scope table, because the
    emitter only ever sees the rewritten statement, and the counter makes
    it unique within the function body, so it cannot shadow or collide
    with a user identifier.
    """
    global _AWAIT_TMP
    _AWAIT_TMP = [0]
    result = []
    for st in body:
        result.extend(_hoist_stmt(st))
    return result


def _hoist_stmt(st):
    """Hoist within one top-level statement's own `.value`, then recurse
    into every nested block it owns. Returns a LIST because a hoisted
    `await` becomes statements of its own, which must precede `st`.

    Recursion covers exactly the statement kinds that own a body list --
    `if`/`elif`/`else`, `for`/`while` (+ `else`), `with`, `try`
    (`body`/`handlers`/`else`/`finally`) -- because an `await` nested in a
    call argument can sit at any depth, and `async def` bodies put
    suspension points inside loops constantly
    (`for i in range(n): results.append(await fetch(i))` is the shape this
    exists for). A nested `FunctionDef` is NOT descended into: it is
    lowered by its own pass, which applies this same transform to its own
    body."""
    # Nested blocks this statement owns, as `(owner, attr, index)` triples
    # with `index = -1` for a plain attribute. A descriptor list rather
    # than a list of lambdas or a (getter, setter) table: this function is
    # compiled BY this compiler during self-host, where a nested closure
    # inside a nested closure does not link ("undefined symbol
    # __hoist_stmt__blocks_lambda_N"). The `elifs` arms need an index
    # because `elifs` is a list of `(condition, body)` PAIRS rather than
    # of statement objects.
    def _blocks(node):
        _out = []
        if isinstance(node, gimple_ctypes.IfStmt):
            _out.append((node, 'then_body', -1))
            for _i in range(len(getattr(node, 'elifs', None) or [])):
                _out.append((node, 'elifs', _i))
            if node.else_body:
                _out.append((node, 'else_body', -1))
        elif isinstance(node, (gimple_ctypes.WhileStmt, gimple_ctypes.ForStmt)):
            _out.append((node, 'body', -1))
            if getattr(node, 'else_body', None):
                _out.append((node, 'else_body', -1))
        elif isinstance(node, gimple_ctypes.WithStmt):
            _out.append((node, 'body', -1))
        elif isinstance(node, gimple_ctypes.TryStmt):
            _out.append((node, 'body', -1))
            for _i in range(len(getattr(node, 'handlers', None) or [])):
                _h = (getattr(node, 'handlers', None) or [])[_i]
                # Guard on the shape: `handlers` is normally a list of
                # handler objects, but this module is defensive elsewhere
                # about a differently-shaped element reaching it, and a
                # `setattr` on a tuple would raise deep inside an
                # unrelated file's compile.
                if dataclasses.is_dataclass(_h) and hasattr(_h, 'body'):
                    _out.append((_h, 'body', -1))
            if getattr(node, 'else_body', None):
                _out.append((node, 'else_body', -1))
            if getattr(node, 'finally_body', None):
                _out.append((node, 'finally_body', -1))
        return _out

    def _rewrite_elif(if_stmt, idx, pair):
        if not (isinstance(pair, tuple) and len(pair) == 2):
            return
        _cur = list(getattr(if_stmt, 'elifs', None) or [])
        if idx >= len(_cur):
            return
        _cur[idx] = (pair[0], _hoist_all(pair[1]))
        if_stmt.elifs = _cur

    def _hoist_all(stmts):
        _new = []
        for _el in (stmts or []):
            if dataclasses.is_dataclass(_el):
                _new.extend(_hoist_stmt(_el))
            else:
                _new.append(_el)
        return _new

    pre = []
    root = getattr(st, 'value', None)
    if isinstance(root, gimple_ctypes.CallExpr):
        _awaits = [n for n in gimple_exprtypes._walk_ast(root)
                   if isinstance(n, gimple_ctypes.AwaitExpr)]
        if not _awaits:
            pass
        # Per-await admissibility, decided against the WHOLE statement.
        _plan = []
        for aw in _awaits:
            _parent = None
            for n in gimple_exprtypes._walk_ast(root):
                if not isinstance(n, gimple_ctypes.CallExpr):
                    continue
                if aw in (n.args or []) or any(
                        kv is aw for _kn, kv in (getattr(n, 'kwargs', None) or [])):
                    _parent = n
                    break
            if _parent is None:
                continue
            if _sole_await_arg(_parent) is not aw:
                continue
            if not _is_simple_await_target(aw.value):
                continue
            _inner = {id(x) for x in gimple_exprtypes._walk_ast(aw.value)}
            _inner.add(id(aw))
            if _has_call_outside(root, _inner | {id(_parent)}):
                continue
            _plan.append((aw, _parent))
        if _plan:
            _plan.sort(key=lambda _p: _awaits.index(_p[0]))
            for aw, _parent in _plan:
                _AWAIT_TMP[0] += 1
                _tmp = f"await_tmp_{_AWAIT_TMP[0]}"
                pre.append(gimple_ctypes.VarDecl(
                    name=_tmp, type_ann=None,
                    value=gimple_ctypes.AwaitExpr(value=aw.value)))
                st.value = _copy_call_with_replaced_arg(st.value, aw, _tmp)
    # Recurse into every block this statement owns. Done AFTER the
    # statement's own `.value` so the hoisted temporaries (which are
    # plain VarDecls in the SAME block) are not themselves rescanned.
    for _owner, _attr, _idx in _blocks(st):
        if _attr == 'elifs':
            _cur_arms = list(getattr(_owner, 'elifs', None) or [])
            if _idx < len(_cur_arms):
                _rewrite_elif(_owner, _idx, _cur_arms[_idx])
            continue
        setattr(_owner, _attr, _hoist_all(getattr(_owner, _attr, None)))
    return pre + [st]


def hoist_awaits_from_call_args(fn: N.FunctionDef) -> None:
    """Apply `_hoist_awaits_from_call_args` to `fn`'s own top-level body
    and write the result BACK onto `fn.body`, in place. Called by both
    backends' eligibility decisions before they judge or lower the body
    (see that function's docstring for what it rewrites and why only
    provably order-preserving cases qualify).

    The write-back is load-bearing: a hoisted `await` becomes an EXTRA
    statement, so the transform returns a longer list. Discarding it (an
    earlier version of this function called the transform and dropped the
    return) still rewrote each statement's own `.value` in place, so the
    body ended up reading a temporary that was never declared -- the A3
    backend emitted `/* ct param or undeclared: await_tmp_1 */`, i.e. a
    constant 0, and the SUSPENSION POINT VANISHED with it. The program
    compiled, linked, ran, and printed the wrong answer.

    Also an in-place AST mutation, so it invalidates the shared `_walk_ast`
    memo for `fn`: both backends call this from inside `gen_module`, long
    after earlier passes walked the very node it is about to rewrite."""
    fn.body = _hoist_awaits_from_call_args(fn.body)
    _walk_ast_invalidate(fn)


def _await_bound_names(fn: N.FunctionDef) -> set:
    """Names `fn` binds itself (parameters and locals), minus the nested
    `async def`s lexically in its body: those the hoist lifts and the drive
    loop addresses by qualified base, so their names are callees the
    stack-switch lowering CAN construct. Star prefixes are stripped --
    the parser keeps `*args`' star in the parameter name, but a callee
    is spelled bare."""
    _bound = {_cm_as_str(_b).lstrip('*') for _b in _scope_bound_names(fn)}
    _bound -= _nested_async_names(fn.body)
    return _bound


def _bare_await_callee_refused(fn: N.FunctionDef, name, bound: set, cword=frozenset()) -> bool:
    """Is bare-name await callee `name` one the stack-switch drive loop
    cannot construct a coroutine from? Two shapes, both of which used to
    emit a weak `__mgco_<module>_<name>_start` stub and read the stub's 0
    as the awaited result:

    - `name` is bound by `fn` itself (parameter/local) WITHOUT
      callable-word evidence (`_scan_callable_word_vars`): a callable
      VALUE the drive loop cannot construct. With evidence the drive
      loop dyn-constructs through the word instead (below); without it
      the C++ backend is the honest owner (`_cpp_dyn_call_expr`), so
      refuse stack-switch here.
    - `name` is a top-level `async def` of THIS module that the
      stack-switch eligibility fixpoint did not claim
      (`_MODULE_ASYNC_NAMES` minus `_ASYNC_FN_NAMES`): it fell to the
      C++ backend, whose `_mojoasync_*_start` returns a MojoAsync frame
      the A3 `__mojo_gen_*` drive loop cannot resume. Backend coherence
      is a fixpoint property (a caller is only A3-eligible once every
      module callee it awaits is), which is why lower() claims names
      through the same fixpoint that judges methods. Self-recursion is
      exempt: a function claiming itself is the fixpoint's own fixed
      point, not a missing callee.
    """
    _nm = _cm_as_str(name)
    if _nm in bound and _nm not in cword:
        # Callable-WORD evidence (a parameter/local proven to hold a
        # callable value -- _scan_callable_word_vars) keeps the
        # stack-switch lowering: _await_drive_stmts then constructs the
        # handle through the ordinary dyn call instead of a _start name
        # (the a20bu2 mechanism; without this exemption the refusal
        # routes those shapes to the C++ backend and single-.ci builds
        # link-fail on the companion externs). Evidence-less bound
        # callees keep the refusal.
        return True
    return (_nm in _MODULE_ASYNC_NAMES
            and _nm != _cm_as_str(fn.name)
            and _nm not in _ASYNC_FN_NAMES)


def _async_cm_sibling_eligible(sdef, m: N.FunctionDef) -> bool:
    """Pair coherence for `__aenter__`/`__aexit__`: `async with` drives
    BOTH halves through one backend's registry (`__mgco_*` trampolines
    here, `_async_api` units in the C++ backend), so claiming one half
    stack-switch while the other falls to C++ strands every caller --
    the A3 drive stubs the C++ half's start, and the C++ async-with
    lookup misses the A3-claimed half (which the lowering loop removes
    from the struct's methods). A half is claimable only when its
    sibling is itself eligible right now; the sibling's own claim
    carries the symmetric condition, so the pair lands together or
    goes to C++ together. Non-pair methods are trivially satisfied."""
    _nm = _cm_as_str(m.name)
    if _nm not in ('__aenter__', '__aexit__'):
        return True
    _sib_name = '__aexit__' if _nm == '__aenter__' else '__aenter__'
    for _sm in (getattr(sdef, 'methods', None) or []):
        if (isinstance(_sm, N.FunctionDef)
                and getattr(_sm, 'is_async', False)
                and _cm_as_str(_sm.name) == _sib_name):
            _isg = any(isinstance(n, N.YieldExpr) for n in _walk(_sm))
            return (_eligible_async_gen(_sm, is_method=True)[0] if _isg
                    else _eligible_async(_sm, is_method=True)[0])
    return False


def _async_awaits_ok(fn: N.FunctionDef, nested: bool = False) -> bool:
    """Every AwaitExpr must be a bare ExprStmt's value, or directly an
    Assign/VarDecl's value, with a recognized inner shape -- the only
    forms _rewrite_async_stmts desugars. Anything else (nested inside a
    larger expression, or an unrecognized callee shape) => ineligible.

    A bare-name callee that `fn` itself BINDS (a parameter or a local) is a
    callable VALUE, not a module-level `async def`: `_drive_callee_base`
    would address it as `__mgco_<module>_<name>_start`, a weak
    "unavailable in compiled mode" stub, because the stack-switch drive
    loop has no dyn-dispatch arm. The C++ backend dyn-dispatches exactly
    those callees (`_cpp_dyn_call_expr`; test_await_callable_param), so
    refuse the stack-switch lowering here and let module_gen's C++
    pre-pass claim the function. Nested `async def`s are exempt: the hoist
    lifts them and the drive loop addresses them by qualified base."""
    _bound = _await_bound_names(fn)
    _cword = _scan_callable_word_vars(fn)
    # The bare-name whitelist's two name sets (see
    # `_bare_async_callable_ok`): this body's own nested async defs, and
    # every name the body binds itself (parameters, `var` locals, plain
    # assignments -- walked with nested defs pruned, since a nested
    # def's locals are its own scope, not this body's shadows).
    # Computed here, before the first loop, so that loop can defer a
    # call-bound callee to `_dyn_value_call_ok` (below) instead of
    # refusing it outright.
    nested_names = _nested_async_names(fn.body)
    # Capturing nested defs of this body route through the dyn-value
    # arm (see `_nested_def_captures`): direct awaits of them are
    # admitted under `_dyn_args_ok` only, and locals bound FROM them
    # (`f = inner`) join the dyn-value provenance set below instead
    # of the callable-word evidence. A `nested=True` fn is itself
    # hoisted from a sync body, so ITS nested defs are SS-hoisted in
    # turn and keep the defined-callee arm -- no capturing set.
    capturing_nested = set() if nested else _capturing_nested_names(fn)
    shadow_names = set()
    call_bound_names = set()
    for _pn, _pa in (fn.params or []):
        shadow_names.add(_cm_as_str(_pn).lstrip('*'))
    for _bs in (fn.body or []):
        for _bn in _walk(_bs, True):
            _bv = getattr(_bn, 'value', None)
            # Dyn-value provenance, widened past the plain call-bound
            # shape (`f = make()`): a name bound from an AWAIT of a
            # call (`f = await factory(...)` -- the async-factory
            # twin of the sync call-bound shape, its result word
            # produced by this body's own drive loop) or from a
            # capturing nested def's name (`f = inner`, whose value
            # materializes as that unit's closure word in this body)
            # holds a callable word by the same construction. The
            # dyn-value helper refuses a non-callable word loudly at
            # run time, exactly as for call-bound names.
            _bval = (isinstance(_bv, N.CallExpr)
                     or (isinstance(_bv, N.AwaitExpr)
                         and isinstance(getattr(_bv, 'value', None),
                                        N.CallExpr))
                     or (isinstance(_bv, N.IdentExpr)
                         and _cm_as_str(_bv.name) in capturing_nested))
            if isinstance(_bn, N.VarDecl):
                shadow_names.add(_cm_as_str(_bn.name))
                if _bval:
                    call_bound_names.add(_cm_as_str(_bn.name))
            elif isinstance(_bn, N.AssignStmt) \
                    and isinstance(_bn.target, N.IdentExpr):
                shadow_names.add(_cm_as_str(_bn.target.name))
                if _bval:
                    call_bound_names.add(_cm_as_str(_bn.target.name))
    # Names this body statically knows are doubles (see `_dyn_arg_ok`).
    _env = _static_env(fn)
    double_names = set()
    for _ek, _ev in _env.items():
        if _ev == 'd':
            double_names.add(_cm_as_str(_ek))
    # This body's own statements (nested defs pruned): the deferral
    # below is sound only for an await in THIS scope, where
    # `shadow_names`/`call_bound_names` are the sets the scoped loop
    # re-judges it against. An await inside a nested def that merely
    # spells an outer call-bound name (`f = make()` in `outer`, then
    # `await f(1)` inside a nested async def capturing `f`) would
    # defer on the outer sets, but the nested def's own judgement
    # refuses that await -- and the outer drive loop then constructs
    # the nested def through its unavailable stub (measured: prints
    # the stub text and 0 instead of the CPython answer). Nested
    # awaits therefore keep the refusal below, exactly as before.
    _own_scope = {id(_n) for _n in _walk(fn, True)}
    for s in _walk(fn):
        if isinstance(s, (N.ExprStmt, N.AssignStmt, N.VarDecl, N.ReturnStmt)) \
                and isinstance(getattr(s, 'value', None), N.AwaitExpr):
            _nm = _await_target_name(s.value.value)
            if _nm is not None and _bare_await_callee_refused(fn, _nm, _bound, _cword):
                # A call-bound callee (`f = make(); await f(1, 2, k=3)`)
                # is admitted by the dyn-value arm further below
                # (`_dyn_value_call_ok`, driven by
                # `_await_drive_stmts`'s `__mojo_async_run_dyn_value`
                # arm): defer to that judgement for this call instead
                # of refusing here, which short-circuited the dyn arm
                # for every call-bound shape -- the capture-free
                # variadic nested closure included. Every other
                # refusal stands: a bound callee that arm cannot admit
                # (a parameter or non-call-bound local, a star spread,
                # a double-typed argument) still refuses here.
                if id(s) not in _own_scope or not _dyn_value_call_ok(
                        s.value.value, _nm, shadow_names,
                        call_bound_names, double_names):
                    return False
    # `async with <manager>:` drives the manager's compiled
    # `__aenter__`/`__aexit__` (or an async-generator's handles) through
    # the same `__mgco_*` drive loop, so the manager must be claimed by
    # the same fixpoints -- an unclaimed manager used to surface only
    # later, as _async_with_check_struct_manager's RuntimeError out of
    # the middle of lowering a function already judged eligible. Refuse
    # here instead, so the C++ backend (which drives its own
    # `__aenter__`/`__aexit__` units) claims the function. The struct
    # arm mirrors _async_with_check_struct_manager's name-level test
    # (`__aenter__`/`__aexit__` claimed as methods); its per-struct
    # registry (_ASYNC_CM_STRUCTS) is computed from the same fixpoint
    # and still gates at lowering time.
    #
    # One shape must NOT defer: a constructor call of a struct THIS module
    # defines that carries no async `__aenter__`/`__aexit__` pair at all
    # (`_struct_without_async_cm_pair`). The C++ backend's `_cpw_async_with`
    # lookup needs both units exactly as this backend does, so no backend
    # can claim the function -- deferring only trades the by-name refusal
    # _async_with_check_struct_manager raises at lowering time for the
    # generic module refusal carrying the C++ suffix. Admit it here and
    # let that check refuse it by name. A struct that DOES define the
    # async pair but that this backend's fixpoint left unclaimed (the
    # contextlib shim shapes the arm above exists for) still defers.
    for s in _walk(fn):
        if isinstance(s, N.WithStmt) and getattr(s, 'is_async', False):
            for _item in (s.items or []):
                _expr = getattr(_item, 'expr', None)
                _nm = ''
                if isinstance(_expr, N.CallExpr) and isinstance(_expr.func, N.IdentExpr):
                    _nm = _cm_as_str(_expr.func.name)
                if _nm and _nm in _MODULE_ASYNC_NAMES:
                    if _nm not in _ASYNC_FN_NAMES:
                        return False
                elif ('__aenter__' not in _ASYNC_METHOD_NAMES
                        or '__aexit__' not in _ASYNC_METHOD_NAMES):
                    if not (_nm and _struct_without_async_cm_pair(_nm)):
                        return False
    task_vars = _scan_task_vars(fn)
    # Scoped walk (nested defs pruned): an await inside a nested def is
    # judged by THAT def's own lowering (`_hoist_nested_async` re-runs
    # eligibility on it), not against this body's name sets -- walking
    # into `outer`'s body here refused `main` for outer's `async for`
    # over outer's own nested generator, which outer's judgement passes.
    total = sum(1 for n in _walk(fn, True) if isinstance(n, N.AwaitExpr))
    callable_words = _scan_callable_word_vars(fn)
    ok = 0
    for s in _walk(fn, True):
        if isinstance(s, (N.ExprStmt, N.AssignStmt, N.VarDecl, N.ReturnStmt)) \
                and isinstance(getattr(s, 'value', None), N.AwaitExpr) \
                and _await_stmt_ok(s, task_vars, nested_names, shadow_names,
                                   call_bound_names, double_names,
                                   callable_words, capturing_nested):
            ok += 1
    return ok == total


_LOCK_CTORS = {'BlockingScopedLock', 'BlockingSpinLock'}


def _is_lock_with(node) -> bool:
    """`with BlockingScopedLock(lock):` / `BlockingSpinLock(...)` -- this
    runtime is strictly single-threaded/cooperative (a coroutine only ever
    yields control at an explicit suspension point; nothing interleaves
    between two statements with none in between), so a scoped mutual-
    exclusion guard around a body with NO suspension point inside it is a
    provable no-op and can be elided entirely, mirroring the existing
    cpp-path treatment (test_async_with_lock_guard.py) exactly, including
    its safety rule: refuse (never silently elide) if the body contains a
    real suspension point, where a different coroutine genuinely could
    run during the wait."""
    return (isinstance(node, N.WithStmt) and len(node.items) == 1
            and node.items[0].alias is None
            and isinstance(node.items[0].expr, N.CallExpr)
            and isinstance(node.items[0].expr.func, N.IdentExpr)
            and node.items[0].expr.func.name in _LOCK_CTORS)


def _lock_with_body_suspends(node) -> bool:
    return any(isinstance(x, (N.AwaitExpr, N.YieldExpr, N.YieldFromExpr))
              for s in node.body for x in _walk(s))


def _lock_withs_ok(fn: N.FunctionDef) -> bool:
    for n in _walk(fn):
        if isinstance(n, N.WithStmt) and _is_lock_with(n) and _lock_with_body_suspends(n):
            return False
    return True


# `async with` (see `_async_with_stmts`). Both sets are filled by `lower()`
# on the stack-switch path only, before any coroutine body is rewritten:
#   _ASYNC_GEN_FN_NAMES -- bare names of module-level async generators that
#       passed eligibility (`async with gen() as v` drives one of these).
#   _ASYNC_CM_STRUCTS   -- struct names whose OWN compiled `__aenter__` and
#       `__aexit__` both passed async-method eligibility.
_ASYNC_GEN_FN_NAMES: set = set()
_ASYNC_CM_STRUCTS: set = set()


def _is_async_gen_manager(expr) -> bool:
    """`async with gen(args) as v` where `gen` is a compiled async generator."""
    return (isinstance(expr, N.CallExpr) and isinstance(expr.func, N.IdentExpr)
            and expr.func.name in _ASYNC_GEN_FN_NAMES)


def _struct_without_async_cm_pair(name) -> bool:
    """True iff `name` is a struct DEFINED in the module being lowered
    (`_MODULE_STMTS`) whose own methods carry no async `__aenter__`/
    `__aexit__` pair -- the same own-methods test `_ASYNC_CM_STRUCTS` is
    built from in `lower()`. A struct this module does not define (an
    imported manager) answers False: its protocol units may still be
    registered by the C++ backend's import passes, so an unknown manager
    must not be refused stack-switch on this module's evidence alone."""
    for _s in _MODULE_STMTS:
        if not (isinstance(_s, N.StructDef)
                and _cm_as_str(_s.name) == _cm_as_str(name)):
            continue
        _have = set()
        for _m in (_s.methods or []):
            if (isinstance(_m, N.FunctionDef)
                    and getattr(_m, 'is_async', False)):
                _have.add(_cm_as_str(_m.name))
        return not ('__aenter__' in _have and '__aexit__' in _have)
    return False


def _async_with_check_struct_manager(expr) -> None:
    """Refuse, by name, a struct manager with no compiled `__aenter__`/
    `__aexit__` pair. A constructor manager (`CM(...)`) is judged against
    its own struct; any other expression is judged against the bare-name
    registry (its static type is not known to this pass)."""
    if (isinstance(expr, N.CallExpr) and isinstance(expr.func, N.IdentExpr)
            and expr.func.name in _STRUCT_NAMES):
        ok = expr.func.name in _ASYNC_CM_STRUCTS
        what = f"struct {expr.func.name!r}"
    else:
        ok = '__aenter__' in _ASYNC_METHOD_NAMES and '__aexit__' in _ASYNC_METHOD_NAMES
        what = 'the manager'
    if not ok:
        raise RuntimeError(
            "cannot compile module: async with requires compiled async "
            f"__aenter__ and __aexit__ on {what} (stack-switch lowering) -- "
            "falling back to interpreting this module from source instead")


def _async_with_stmts(items, body, cvar: str, scope, nested, rewrite, forward) -> list:
    """Lower `async with I1 as a, I2 as b: BODY` to the await protocol this
    pass already drives, and return the REWRITTEN statements.

    Each item nests left to right, exactly as the language nests them:

        __acmN = <manager>                    # evaluated once
        a = await __acmN.__aenter__()         # or a bare await when no `as`
        try:
            <rest of the items, then BODY>
        finally:
            await __acmN.__aexit__(0, 0, 0)

    The `try/finally` is what makes `return`, `break`, `continue` and a raised
    exception inside BODY still run `__aexit__`, as Python does. Two things
    are NOT modelled, and are stated rather than silently dropped: the
    `__aexit__` arguments are the 0s the cpp backend passes (not the exception
    triple), and an `__aexit__` that returns True does not suppress an
    exception.

    An async-generator manager (`async with gen() as v`) drives its handle
    directly: resume to the first real value (the enter value), run the body,
    then resume to completion and destroy it. Wait descriptors met on the way
    are forwarded upward, as every other await drive does."""
    if not items:
        return rewrite(list(body), cvar, scope, nested)
    item = items[0]
    alias = item.alias
    alias_name = alias if isinstance(alias, str) else (
        alias.name if isinstance(alias, N.IdentExpr) else None)
    _AW_COUNTER[0] += 1
    if _is_async_gen_manager(item.expr):
        return _async_gen_with_stmts(item, alias_name, items[1:], body, cvar,
                                     scope, nested, rewrite, forward)
    _async_with_check_struct_manager(item.expr)
    m = f'__acm{_AW_COUNTER[0]}'
    out = [N.VarDecl(name=m, type_ann=None, value=item.expr)]
    enter = N.AwaitExpr(value=N.CallExpr(
        func=N.MemberExpr(obj=_c_ident(m), member='__aenter__'), args=[]))
    enter_stmt = (N.VarDecl(name=alias_name, type_ann=None, value=enter)
                  if alias_name is not None else N.ExprStmt(value=enter))
    out.extend(rewrite([enter_stmt], cvar, scope, nested))
    exit_await = N.AwaitExpr(value=N.CallExpr(
        func=N.MemberExpr(obj=_c_ident(m), member='__aexit__'),
        args=[N.IntLiteral(value=0) for _ in range(3)]))
    out.append(N.TryStmt(
        body=_async_with_stmts(items[1:], body, cvar, scope, nested, rewrite, forward),
        handlers=[], else_body=None,
        finally_body=rewrite([N.ExprStmt(value=exit_await)], cvar, scope, nested)))
    return out


def _async_gen_with_stmts(item, alias_name, rest_items, body, cvar: str, scope,
                          nested, rewrite, forward) -> list:
    """`async with gen(args) as v:` over a compiled async generator (see
    `_async_with_stmts`). Its own handle `h` is driven by the same runtime
    primitives `_async_for_drive_stmts` uses."""
    name = item.expr.func.name
    args = _resolve_call_args(name, item.expr, cvar)
    _AW_COUNTER[0] += 1
    h = f'__agh{_AW_COUNTER[0]}'
    out = [N.VarDecl(name=h, type_ann=None,
                     value=_call(f'{_drive_callee_base(name, scope, nested)}_start', args))]
    # Enter: resume until the generator yields a real value (its first yield
    # is the `__aenter__` value). Wait descriptors on the way are forwarded.
    enter_wd = N.IfStmt(
        condition=_call('__mojo_gen_last_yield_was_wd', [_c_ident(h)]),
        then_body=[forward(cvar, _call('__mojo_gen_value', [_c_ident(h)])),
                   N.ContinueStmt()],
        elifs=[], else_body=None)
    out.append(N.WhileStmt(
        condition=_call('__mojo_gen_resume', [_c_ident(h), _call('mojo_box_none', [])]),
        body=[enter_wd, N.BreakStmt()], else_body=None))
    if alias_name is not None:
        out.append(N.VarDecl(name=alias_name, type_ann=None,
                             value=_call('__mojo_gen_value', [_c_ident(h)])))
    # Exit: resume the generator to completion, forwarding wait descriptors,
    # then destroy it -- on the normal path AND on return/break/raise.
    exit_wd = N.IfStmt(
        condition=_call('__mojo_gen_last_yield_was_wd', [_c_ident(h)]),
        then_body=[forward(cvar, _call('__mojo_gen_value', [_c_ident(h)])),
                   N.ContinueStmt()],
        elifs=[], else_body=None)
    exit_loop = N.WhileStmt(
        condition=_call('__mojo_gen_resume', [_c_ident(h), _call('mojo_box_none', [])]),
        body=[exit_wd], else_body=None)
    out.append(N.TryStmt(
        body=_async_with_stmts(rest_items, body, cvar, scope, nested, rewrite, forward),
        handlers=[], else_body=None,
        finally_body=[exit_loop, N.ExprStmt(value=_call('__mojo_gen_destroy', [_c_ident(h)]))]))
    return out


def _async_for_ok(fn: N.FunctionDef) -> bool:
    """Every `async for x in <iter>:` must target a plain single name and
    iterate a plain call to a bare top-level name -- the only shape
    _async_for_drive_stmts desugars. The bare callee goes through the same
    bound-name / backend-coherence refusal as an await's
    (`_bare_await_callee_refused`): the async-for drive loop constructs
    its iterable with the same `_drive_callee_base` name."""
    _bound = _await_bound_names(fn)
    _cword = _scan_callable_word_vars(fn)
    nested_names = _nested_async_names(fn.body)
    shadow_names = set()
    for _pn, _pa in (fn.params or []):
        shadow_names.add(_cm_as_str(_pn).lstrip('*'))
    for _bs in (fn.body or []):
        for _bn in _walk(_bs, True):
            if isinstance(_bn, N.VarDecl):
                shadow_names.add(_cm_as_str(_bn.name))
            elif isinstance(_bn, N.AssignStmt) \
                    and isinstance(_bn.target, N.IdentExpr):
                shadow_names.add(_cm_as_str(_bn.target.name))
    # Scoped walk, as in `_async_awaits_ok`: a nested def's `async for`
    # is judged by that def's own lowering against its own nested names.
    for n in _walk(fn, True):
        if isinstance(n, N.ForStmt) and getattr(n, 'is_async', False):
            # `for_target_is_tuple`, so the 1-tuple `async for (x,) in ...` is
            # refused here for the reason it is un-desugarable (one name, but
            # the item is unpacked) rather than accepted by a comma test that
            # the parser used to make unanswerable.
            if not isinstance(n.target, str) or for_target_is_tuple(n.target):
                return False
            _an = _await_target_name(n.iterable)
            if _an is None:
                return False
            if _bare_await_callee_refused(fn, _an, _bound, _cword):
                return False
            # Same bare-name whitelist as `_await_stmt_ok`, twin table:
            # the drive loop constructs `__mgco_<name>_start`, which only
            # exists for this body's nested async defs and this module's
            # own eligible async generators.
            if not _bare_async_gen_ok(_an, nested_names, shadow_names):
                return False
    return True


def _eligible_async_common(fn: N.FunctionDef, nested: bool = False,
                           is_method: bool = False,
                           allow_asynccontextmanager: bool = False) -> tuple[bool, str]:
    """Checks shared by a plain `async def` and an async GENERATOR.
    `nested=True` (a `@parameter async def` local to an ordinary function,
    e.g. create_task's wrapper idiom) allows the `@parameter` decorator
    specifically -- it's a compile-time-only marker in this codegen, not
    a runtime behavior change -- while a top-level def stays refused for
    ANY decorator.

    `allow_asynccontextmanager=True` (passed only by `_eligible_async_gen`):
    a sole `@contextlib.asynccontextmanager` / `@asynccontextmanager`
    decorator is accepted, mirroring the sync `_eligible` exception for
    `@contextlib.contextmanager`. Sound for the same reason: the decorator
    is a no-op on the emitted async-generator handle once the `async with`
    lowering drives it (first resume = `__aenter__`, second resume =
    `__aexit__`, `<base>_value` is what `as` binds), and that lowering asks
    what the handle IS, never what decorated it. A plain `async def` (no
    yield) never passes this flag, so the decorator -- meaningless without
    a yield -- stays refused there, as does every other decorator shape."""
    if not fn.is_async:
        return False, 'not async'
    if getattr(fn, 'comptime_params', None):
        return False, 'comptime params'
    decorators = getattr(fn, 'decorators', None) or []
    _only_deco = _cm_as_str(decorators[0]) if len(decorators) == 1 else ''
    if nested:
        if any(d != 'parameter' for d in decorators):
            return False, 'decorated (v0 allows only @parameter on a nested async def)'
    elif decorators and not (allow_asynccontextmanager
                             and (_only_deco == 'contextlib.asynccontextmanager'
                                  or _only_deco == 'asynccontextmanager')):
        return False, 'decorated'
    _params = fn.params
    if is_method:
        if not _params or _cm_as_str(_params[0][0]) != 'self':
            return False, 'async method without a plain `self` first param (v0)'
        _params = _params[1:]   # self is typed by the codegen from the struct
    for pname, pann in _params:
        _ps = _cm_as_str(pann)   # a word compiled: see `_eligible`'s scalar-only loop
        if _ps and _ps not in _SCALARISH and not _is_struct_param(_ps):
            return False, f'param {pname!r} type {_ps!r} (v0 scalar / struct only)'
    if getattr(fn, 'kwonly', None):
        _kwbad = _unrepresentable_kwonly(fn)
        if _kwbad:
            return False, f'kwonly params (v0): {_kwbad}'
    # NORMALIZE, then judge. `_async_awaits_ok` below only accepts an
    # `AwaitExpr` in STATEMENT position, so an `await` nested inside a
    # call's argument list would otherwise make the function ineligible
    # even though the hoist can rewrite it into exactly that shape. The
    # transform is idempotent and provably equivalent, so running it from
    # inside this decision function is safe even for the speculative
    # `_eligible_async(...)[0]` filter call sites; and doing it HERE, in
    # the single shared eligibility chokepoint, is what guarantees the
    # C++20-coroutine backend (cpp_async.py, which imports this function)
    # gets the same normalization rather than re-implementing or missing
    # it.
    hoist_awaits_from_call_args(fn)
    if not _async_awaits_ok(fn, nested=nested):
        return False, 'await in an unhandled shape (v0)'
    if not _async_for_ok(fn):
        return False, 'async for in an unhandled shape (v0)'
    if not _lock_withs_ok(fn):
        return False, 'with <lock>: containing a suspension point (unsafe to elide)'
    return True, ''


def _eligible_async(fn: N.FunctionDef, nested: bool = False,
                    is_method: bool = False) -> tuple[bool, str]:
    if any(isinstance(n, (N.YieldExpr, N.YieldFromExpr)) for n in _walk(fn)):
        return False, 'async generator -- use _eligible_async_gen'
    return _eligible_async_common(fn, nested=nested, is_method=is_method)


def _eligible_async_gen(fn: N.FunctionDef, nested: bool = False,
                        is_method: bool = False) -> tuple[bool, str]:
    if not any(isinstance(n, N.YieldExpr) for n in _walk(fn)):
        return False, 'no yield'
    if any(isinstance(n, N.YieldFromExpr) for n in _walk(fn)):
        return False, 'yield from in an async generator (v0)'
    # v0: every yield must be a bare ExprStmt (no `x = yield`, no tuple
    # yields) and a scalar/pointer value (the tagged channel doesn't
    # distinguish value kinds -- v0 always treats a real yield as 'i').
    for n in _walk(fn):
        if isinstance(n, N.YieldExpr):
            if isinstance(n.value, N.TupleExpr):
                return False, 'tuple yield in an async generator (v0)'
    for s in _walk(fn):
        if isinstance(s, N.AssignStmt) and isinstance(s.value, N.YieldExpr):
            return False, '`x = yield ...` in an async generator (v0)'
        if isinstance(s, N.VarDecl) and isinstance(s.value, N.YieldExpr):
            return False, '`var x = yield ...` in an async generator (v0)'
    return _eligible_async_common(fn, nested=nested, is_method=is_method,
                                  allow_asynccontextmanager=True)


def _rewrite_async_expr(node, cvar: str):
    """Like _rewrite_expr, but for an async body -- there is no YieldExpr
    to replace (v0 excludes async generators), just recurse; AwaitExpr is
    handled at statement level by _rewrite_async_stmts before this is ever
    called on one."""
    if node is None or not hasattr(node, '__dict__'):
        return node
    # Awaitable protocol: rewrite Future/Event operations to the A3 runtime
    # shims (runtime/mojo_coro_gen.c). Confined to async-coroutine-body
    # lowering -- the ordinary synchronous compiled path is untouched.
    if isinstance(node, N.CallExpr) and isinstance(node.func, N.MemberExpr) \
            and not getattr(node, 'kwargs', None):
        _m = node.func.member
        _obj = node.func.obj
        if _m == 'set_result' and len(node.args) == 1:
            return _call('__mojo_future_set_result',
                         [_rewrite_async_expr(_obj, cvar),
                          _rewrite_async_expr(node.args[0], cvar)])
        if _m == 'create_future' and not node.args:
            return _call('__mojo_future_new', [])
        if _m == 'set' and not node.args:
            return _call('__mojo_event_set', [_rewrite_async_expr(_obj, cvar)])
        if _m == 'is_set' and not node.args:
            return _call('__mojo_event_is_set', [_rewrite_async_expr(_obj, cvar)])
        if _m == 'done' and not node.args:
            return _call('__mojo_future_done', [_rewrite_async_expr(_obj, cvar)])
        if _m == 'result' and not node.args:
            return _call('__mojo_future_result', [_rewrite_async_expr(_obj, cvar)])
        if _m == 'set_exception' and len(node.args) == 1:
            _tag, _msg = _exc_arg_to_shim_args(node.args[0], cvar)
            return _call('__mojo_future_set_exception',
                         [_rewrite_async_expr(_obj, cvar), _tag, _msg])
        if _m == 'exception' and not node.args:
            return _call('__mojo_future_exception', [_rewrite_async_expr(_obj, cvar)])
        if _m == 'cancel' and not node.args:
            return _call('__mojo_future_cancel', [_rewrite_async_expr(_obj, cvar)])
        if _m == 'cancelled' and not node.args:
            return _call('__mojo_future_cancelled', [_rewrite_async_expr(_obj, cvar)])
        if _m == 'set_running_or_notify_cancel' and not node.args:
            return _call('__mojo_future_set_running_or_notify_cancel',
                         [_rewrite_async_expr(_obj, cvar)])
        if _m == 'add_done_callback' and len(node.args) == 1:
            # The 3rd arg (callable-kind tag) is supplied by
            # gimple_gen_calls._lower_call's dedicated interception, which
            # inspects the lowered C type of the callback value (so a
            # capturing closure / bound method passed by name is tagged
            # correctly, not just a syntactic `self.cb` MemberExpr).
            return _call('__mojo_future_add_done_callback',
                         [_rewrite_async_expr(_obj, cvar),
                          _rewrite_async_expr(node.args[0], cvar)])
        if _m == 'remove_done_callback' and len(node.args) == 1:
            return _call('__mojo_future_remove_done_callback',
                         [_rewrite_async_expr(_obj, cvar),
                          _rewrite_async_expr(node.args[0], cvar)])
        if _m in ('Future',) and not node.args:
            return _call('__mojo_future_new', [])
        if _m in ('Event',) and not node.args:
            return _call('__mojo_event_new', [])
    if isinstance(node, N.CallExpr) and isinstance(node.func, N.IdentExpr) \
            and not node.args and not getattr(node, 'kwargs', None):
        if node.func.name == 'create_future':
            return _call('__mojo_future_new', [])
        if node.func.name == 'Event':
            return _call('__mojo_event_new', [])
    for k in _ast_field_names(node):
        v = getattr(node, k, None)
        if k in ('line', 'col'):
            continue
        if isinstance(v, list):
            setattr(node, k, [_rewrite_async_expr(x, cvar) if hasattr(x, '__dict__') else x
                              for x in v])
        elif hasattr(v, '__dict__'):
            setattr(node, k, _rewrite_async_expr(v, cvar))
    return node


def _forward_plain(cvar: str, val_expr) -> N.ExprStmt:
    """Forward a wait-descriptor upward on an ordinary (non-tagged) yield
    channel -- used inside a plain async function/generator, where every
    yield is unambiguously a wait-descriptor."""
    return N.ExprStmt(value=_call('__mojo_coro_yield_i', [_c_ident(cvar), val_expr]))


def _forward_tagged(cvar: str, val_expr) -> N.ExprStmt:
    """Forward a wait-descriptor upward on the TAGGED channel (is_wd=1) --
    used inside an async GENERATOR body, which also has real `yield`s
    (is_wd=0) sharing the same channel; see mojo_coro.h."""
    return N.ExprStmt(value=_call('__mojo_gen_yield_tagged',
                                  [_c_ident(cvar), val_expr, N.IntLiteral(value=1)]))


# ── "can this coroutine ever hand a wait-descriptor upward?" ────────────
#
# A coroutine's yield channel carries EITHER a real value (is_wd=0) or a
# wait-descriptor for the scheduler (is_wd=1) -- see mojo_coro.h. Every
# parking `await` in a body hands one upward (`_forward_plain` /
# `_forward_tagged`, plus the shims that yield the descriptor themselves,
# e.g. `__mojo_async_await_sleep`). A `yield e` never does.
#
# That distinction is invisible from the consuming side when the consumer
# has no channel of its own to forward into -- an ordinary (never-suspended)
# function driving `async for x in gen():`. It has no `__c` to forward a
# descriptor on, so a descriptor that reached it would be read as the loop
# variable: real, silent, garbage. Measured before this analysis existed --
# `async def gen(): await asyncio.sleep(0); yield 10` consumed that way
# printed a heap ADDRESS instead of `10`, exit 0, no diagnostic.
#
# `_NO_WD_FORWARD` is the set of this module's async functions (keyed exactly
# like every other registry here: bare name top-level, `Struct_method`,
# `outer_inner` nested) PROVEN never to forward one. Populated once per
# `lower()` by `_compute_no_wd_forward` and read by both meta producers
# (`_lower_one_async` / `_lower_one_async_gen`), which is what lets the
# ordinary-function `async for` driver in gimple_gen_loops.py either drive
# the generator for real or refuse it, instead of guessing.
_NO_WD_FORWARD: set = set()


def _await_targets(fn: N.FunctionDef) -> tuple[list, bool]:
    """One pass over `fn`, answering the question the fixed point needs of
    every await in it: the bare names it awaits (`targets`), and whether it
    has any await that parks outright no matter what (`other`).

    Every await that is NOT an inline drive of a never-parking callee counts
    as parking, and that is deliberately the EXACT complement of the ONE
    non-parking branch of `_await_drive_stmts` below (its final
    `name = _await_target_name(inner)` case): every other shape that function
    lowers -- sleep, sock_recv, an Event/Future `.wait()`, a handle held in a
    struct field, a bare Future handle, a create_task handle -- parks. So a
    bare `await f(...)` is only as clean as `f` is, which is what makes the
    whole thing a fixed point rather than a one-pass scan (a clean `f` is
    only known once everything `f` awaits is known).

    Why the targets are collected ONCE, here, instead of re-asked per round:
    see `_compute_no_wd_forward`'s note on `==` between two containers."""
    targets: list = []
    other = False
    for n in _walk(fn):
        if not isinstance(n, N.AwaitExpr):
            continue
        t = _await_target_name(n.value)
        if t is None:
            other = True                  # not a bare `await f(...)` -> parks
        else:
            targets.append(t)
    return targets, other


def _compute_no_wd_forward(stmts: list) -> None:
    """Fill `_NO_WD_FORWARD` for one `lower()` call.

    Greatest fixed point over the module's async functions: which of them can
    NEVER put a wait-descriptor on their own yield channel? Computed as a
    worklist over the await graph rather than by re-deriving the whole answer
    per round, because the self-hosted runtime is where this has to terminate
    -- see the TERMINATION note below the loop.

    Greatest, not least, because mutual recursion is a hole under a least
    fixed point: a cycle of awaits would have each side conclude the other is
    clean. Every unresolvable case (an awaited name that is not an `async def`
    of this module, or one that is also a struct method's name, so its
    `__mgco_*_start` base is ambiguous) resolves to "parks", so a hole here is
    a refusal upstream, never a miscompile."""
    global _NO_WD_FORWARD
    fns: dict = {}
    ambiguous: dict = {}
    for s in stmts:
        if isinstance(s, N.FunctionDef) and getattr(s, 'is_async', False):
            key = _cm_as_str(s.name)
            if key in fns:
                ambiguous[key] = 1        # two top-level async defs, one name
            fns[key] = s
        if isinstance(s, N.StructDef):
            for m in s.methods:
                if isinstance(m, N.FunctionDef) and getattr(m, 'is_async', False):
                    fns[f'{_cm_as_str(s.name)}_{_cm_as_str(m.name)}'] = m
                    ambiguous[_cm_as_str(m.name)] = 1
        # nested `async def` locals -- keyed by their enclosing function, the
        # same `__mgco_<outer>_<inner>` qualification `_hoist_nested_async`
        # gives them, and why two enclosing functions may each define a
        # same-named nested helper.
        if isinstance(s, N.FunctionDef):
            for inner in s.body:
                if isinstance(inner, N.FunctionDef) and getattr(inner, 'is_async', False):
                    fns[f'{_cm_as_str(s.name)}_{_cm_as_str(inner.name)}'] = inner
    # The call graph, built ONCE: `preds[t]` is the list of functions whose
    # body awaits the bare name `t`, and `seeds` the functions that park
    # whatever the answer turns out to be -- an await that is not a bare
    # `await f(...)` at all (`_await_targets`' `other`), or one naming a
    # function that is not in this module, or naming an `ambiguous` bare name
    # (a struct method of the same name, or two top-level async defs with one
    # name), so whose `__mgco_*_start` base cannot be resolved.
    #
    # Dicts, not sets, for every name-keyed table here -- deliberately. A
    # compiled `set` stores int- and str-tagged slots in SEPARATE fields, so
    # an entry added through one view is invisible to the other, while the
    # codegen picks that view per USE SITE: a name read out of a list lowers
    # to `mojo_list_get_int` and a set insert of it to `mojo_set_add_int`,
    # while the same name read out of a dict lowers to `char *` and the
    # insert to `mojo_set_add_str` -- so one set fed from both sources is two
    # disjoint sets wearing one name (runtime/fire_runtime.c says so at
    # `mojo_set_contains_str`: "an `add_int` / `contains_str` mismatch is a
    # codegen element-type inference gap and has to be fixed there"). A dict
    # keeps one value word per entry, so its int and str views agree by
    # construction and every key spelling lands in the one domain. All four
    # tables are LOCAL for a reason of their own: a container handed across a
    # call boundary reaches codegen as a boxed `int64_t` and the membership
    # test then goes through a RUNTIME dispatcher
    # (`mojo_in_dispatch_int` / `mojo_in_dispatch_str`) instead of the typed
    # `mojo_dict_contains`, which costs a registry probe per test and — before
    # the int view grew a dict branch — answered a flat "no". The dispatcher
    # is answerable now (test_container_membership.py), so this is a cost and
    # a clarity choice rather than a correctness requirement; keeping the
    # tables local keeps the answer a compile-time predicate.
    preds: dict = {}
    seeds: list = []
    for name in fns:
        targets, other = _await_targets(fns[name])
        if not other:
            for t in targets:
                if t not in fns or t in ambiguous:
                    other = True
                    break
        if other:
            seeds.append(name)
            continue
        for t in targets:
            if t in preds:
                preds[t].append(name)
            else:
                preds[t] = [name]
    # Greatest fixed point, as a worklist: everything not in `dirty` is clean,
    # and a callee that turns out to park makes every caller that awaits it
    # park, transitively. Starting optimistic is the SOUND direction here --
    # a least fixed point (assuming nothing is clean) would let a cycle of
    # mutually-awaiting functions each conclude the other is clean.
    #
    # TERMINATION (why `while True` was the wrong shape): the worklist holds
    # each name at most once -- the `caller not in dirty` guard is what
    # enforces it -- so `dirty` grows by one per iteration and never exceeds
    # `len(fns)`. That monotone measure (the number of names ever enqueued)
    # is bounded above by the number of async functions in the module, so the
    # loop runs at most that many times, whatever the graph. The previous
    # `while True: ... if nxt == proven: break` had no such bound it could
    # see: it terminated only if `==` between two `MojoSet *` meant set
    # equality, and it does not -- gimple_codegen lowers `==` between two
    # container-typed operands to a POINTER comparison (verified in the
    # generated C: `_t = a == b;` on two `MojoSet *`), which is False for
    # every pair of distinct sets. Self-hosted, that loop therefore never
    # exits, and since the runtime has no garbage collector each round's
    # fresh `resolvable` set and dict-items list are never freed either:
    # measured, a TWO-LINE program drove it past 8 GB of resident memory in
    # under two minutes (see “CODEGEN: `==` / `!=` between two containers is POINTER identity”).
    # So the termination test here is the worklist draining, never a `==`.
    dirty: dict = {}
    queue: list = seeds                # the seeds ARE the initial worklist
    for name in seeds:
        dirty[name] = 1
    while len(queue) > 0:
        name = queue.pop()
        if name in preds:
            for caller in preds[name]:
                if caller not in dirty:
                    dirty[caller] = 1
                    queue.append(caller)
    clean: set = set()
    for name in fns:
        if name not in dirty:
            clean.add(name)                  # add_str only: see the note above
    _NO_WD_FORWARD = clean


def _base_is_channel_free(base: str) -> bool:
    """The same question `_compute_no_wd_forward` answered, asked of one
    already-lowered coroutine by its `__mgco_*` base (whose suffix is the
    registry key: `name`, `Struct_name`, or `outer_name`)."""
    return base[len('__mgco_'):] in _NO_WD_FORWARD


def _drive_callee_base(name: str, scope: str | None, nested) -> str:
    """The symbol stem for the `_start` trampoline a fresh `await f(...)` /
    `async for x in f(...)` lowers to.

    `_hoist_nested_async` lifts an async def lexically nested in the body
    being lowered out to module level under `__mgco_<enclosing>_<name>`,
    where <enclosing> is the LOWERED function's own name (the `_body`
    FunctionDef), not the source name. A drive loop desugared BEFORE that
    hoist runs must therefore address a nested callee by its QUALIFIED
    base: the emitted `__mgco_<name>_start` resolves to nothing (a weak
    "unavailable in compiled mode" stub returning 0), and the await/loop
    then consumes a coroutine that never ran. Names that are not nested in
    this body keep the module-level rule (`generator_base_name`, which
    carries the module qualifier for a sibling module's own async defs)."""
    if scope and name in nested:
        return f'__mgco_{scope}_{name}'
    return generator_base_name(name, _MODULE_QUALIFIER)


def _dyn_value_drive_stmts(cvar: str, inner, name: str):
    """`await name(args)` where `name` is a callable VALUE bound from a
    call in this body (eligibility: `_dyn_value_call_ok`): pack the
    arguments kinded exactly as the C++ param-callee arm packs them
    (string/double literals kinded, everything else word bits), call
    the runtime composition helper with the word, and bind its int64
    result word. The helper drives whichever backend's handle the call
    returns and refuses non-int result kinds loudly -- see
    `__mojo_async_run_dyn_value` in fire_async_runtime.cpp."""
    _AW_COUNTER[0] += 1
    _av = f'__av{_AW_COUNTER[0]}'
    _kw = f'__aw{_AW_COUNTER[0]}'
    _rv = f'__ar{_AW_COUNTER[0]}'
    stmts = [N.VarDecl(name=_av, type_ann=None, value=_call('mojo_list_new', []))]
    for _a in (getattr(inner, 'args', None) or []):
        _ra = _rewrite_async_expr(_a, cvar)
        if isinstance(_a, (N.StringLiteral, N.TstringLiteral)):
            _app = 'mojo_list_append_str'
        elif isinstance(_a, N.FloatLiteral):
            _app = 'mojo_list_append_double'
        else:
            _app = 'mojo_list_append_int'
        stmts.append(N.ExprStmt(value=_call(_app, [_c_ident(_av), _ra])))
    stmts.append(N.VarDecl(name=_kw, type_ann=None, value=_call('mojo_dict_new', [])))
    for _kn, _kv in (getattr(inner, 'kwargs', None) or []):
        _rk = _rewrite_async_expr(_kv, cvar)
        _key = N.StringLiteral(value=_cm_as_str(_kn))
        if isinstance(_kv, (N.StringLiteral, N.TstringLiteral)):
            _setter = 'mojo_dict_set_str'
        elif isinstance(_kv, N.FloatLiteral):
            _setter = 'mojo_dict_set_double'
        else:
            _setter = 'mojo_dict_set_int'
        stmts.append(N.ExprStmt(value=_call(_setter, [_c_ident(_kw), _key, _rk])))
    stmts.append(N.VarDecl(name=_rv, type_ann=None, value=_call(
        '__mojo_async_run_dyn_value',
        [_c_ident(cvar), _rewrite_async_expr(inner.func, cvar),
         _c_ident(_av), _c_ident(_kw)])))
    return stmts, _c_ident(_rv)


def _await_drive_stmts(cvar: str, inner, forward=_forward_plain,
                       scope: str | None = None, nested=(),
                       value_names=frozenset()) -> tuple[list, object]:
    """The statement sequence driving one `await <inner>` to completion.
    Returns (stmts, result_expr). `forward` builds the ExprStmt that
    forwards one wait-descriptor upward (plain or tagged channel)."""
    if _is_asyncio_sleep_call(inner):
        secs = _rewrite_async_expr(inner.args[0], cvar)
        stmts = [N.ExprStmt(value=_call('__mojo_async_await_sleep', [_c_ident(cvar), secs]))]
        return stmts, N.IntLiteral(value=0)
    if _is_asyncio_sock_recv_call(inner):
        fd = _rewrite_async_expr(inner.args[0], cvar)
        _AW_COUNTER[0] += 1
        rv = f'__ar{_AW_COUNTER[0]}'
        stmts = [N.VarDecl(name=rv, type_ann=None,
                           value=_call('__mojo_async_await_sock_recv', [_c_ident(cvar), fd]))]
        return stmts, _c_ident(rv)
    # Awaitable protocol: `await <event>.wait()` -- park on the Event's
    # waiter list (same list as a Future's; runtime/mojo_coro_gen.c).
    if _is_future_wait_call(inner):
        obj = _rewrite_async_expr(inner.func.obj, cvar)
        _AW_COUNTER[0] += 1
        rv = f'__ar{_AW_COUNTER[0]}'
        stmts = [N.VarDecl(name=rv, type_ann=None,
                           value=_call('__mojo_async_await_event_wait', [_c_ident(cvar), obj]))]
        return stmts, _c_ident(rv)
    # Awaitable protocol: `await <expr>.<field>` -- a Future/Event handle
    # held in a struct field; park on its waiter list. Dispatched at
    # run time (`__mojo_async_await_held`): a field can hold a task
    # handle just as well, and the static future/task choice cannot
    # tell (a20n490).
    _mem = _unwrap_transfer(inner)
    if isinstance(_mem, N.MemberExpr):
        obj = _rewrite_async_expr(_mem, cvar)
        _AW_COUNTER[0] += 1
        rv = f'__ar{_AW_COUNTER[0]}'
        stmts = [N.VarDecl(name=rv, type_ann=None,
                           value=_call('__mojo_async_await_held', [_c_ident(cvar), obj]))]
        return stmts, _c_ident(rv)
    # Awaitable protocol: `await <held handle>` -- a bare local/param name
    # that is NOT a create_task handle: a Future, or a task handle bound
    # any other way (returned from a closure factory, rebound). The
    # runtime dispatch decides by positive proof (future magic, then
    # SS handle proof) instead of misreading a task word as a future.
    _hh = _await_held_handle(inner)
    if (_hh is not None and _await_target_name(inner) is None
            and _hh.name not in _TASK_VARS):
        _AW_COUNTER[0] += 1
        rv = f'__ar{_AW_COUNTER[0]}'
        stmts = [N.VarDecl(name=rv, type_ann=None,
                           value=_call('__mojo_async_await_held',
                                       [_c_ident(cvar), _c_ident(_hh.name)]))]
        return stmts, _c_ident(rv)
    # Awaitable protocol: `await <task>` / `await task^` where `task` came
    # from create_task() -- the task coroutine was eagerly scheduled onto
    # the shared ready queue at creation, so this must NOT re-drive it with
    # a private __mojo_gen_resume loop (that would double-resume the same
    # MojoCoro). Park on it via __mojo_async_await_task (MOJO_WD_TASK); the
    # scheduler wakes us when the task runs to completion.
    if (_hh is not None and _await_target_name(inner) is None
            and _hh.name in _TASK_VARS):
        _AW_COUNTER[0] += 1
        rv = f'__ar{_AW_COUNTER[0]}'
        stmts = [N.VarDecl(name=rv, type_ann=None,
                           value=_async_result_read(
                               _result_kind_of(inner),
                               _call('__mojo_async_await_task',
                                     [_c_ident(cvar), _c_ident(_hh.name)])))]
        return stmts, _c_ident(rv)
    # Await-through-value: `await name(args)` where `name` is this
    # body's own value-bound local (eligibility already gated the
    # shape via `_dyn_value_call_ok`), or -- when `_lower_one_async`
    # threaded the capturing nested defs' names into `value_names`
    # -- a direct await of a capturing nested def, whose word this
    # body materializes as the C++ closure (never a `__mgco_`
    # `_start`). Checked before the bare-name arm: value_names
    # membership IS the eligibility/drive agreement (see
    # `_value_bound_names`), so a nested name present here takes
    # this arm and an SS-hoisted nested name (absent) keeps the
    # defined-callee arm below.
    _vn = _await_target_name(inner)
    if _vn is not None and _vn in value_names:
        return _dyn_value_drive_stmts(cvar, inner, _vn)
    name = _await_target_name(inner)
    if name is not None and name in _CALLABLE_WORD_VARS:
        # Fresh `await w(args)` through a callable WORD (parameter or a
        # local bound from one / from a bare async-def name): there is no
        # `{base}_start` for `w` -- `_drive_callee_base` would manufacture
        # `__mgco_<module>_w_start`, a weak stub returning 0. Leave the
        # call itself as the handle construction: the ordinary call path
        # lowers a call through a callable word to the runtime's fnptr /
        # dyn dispatch (`mojo_fnptr_call_N`, and `mojo_dyn_call` packing
        # for spreads/kwargs -- the same dispatch the cpp backend's
        # `_cpp_dyn_call_expr` packs for), which invokes the word's
        # `_start` (a defined async fn's value IS its `_start` pointer)
        # and hands back a `MojoGenerator *` the generic loop below
        # drives unchanged. Evidence is `_CALLABLE_WORD_VARS` (params,
        # their aliases, bare-async-name bindings); a name with no such
        # evidence keeps the defined-callee construction.
        h_expr = _rewrite_async_expr(inner, cvar)
    elif name is not None:
        # fresh `await f(args)` -- construct via f's own _start (the only
        # name-specific step; everything after is generic).
        args = _resolve_call_args(name, inner, cvar)
        h_expr = _call(f'{_drive_callee_base(name, scope, nested)}_start', args)
    else:
        # `await task^` / `await task` -- an already-constructed handle
        # (e.g. held from create_task/create_raising_task); ownership
        # transfers to this drive loop, which destroys it when done.
        h_expr = _rewrite_async_expr(_unwrap_transfer(inner), cvar)
    _AW_COUNTER[0] += 1
    h = f'__ah{_AW_COUNTER[0]}'
    rv = f'__ar{_AW_COUNTER[0]}'
    stmts = [N.VarDecl(name=h, type_ann=None, value=h_expr)]
    loop_body = [forward(cvar, _call('__mojo_gen_value', [_c_ident(h)]))]
    stmts.append(N.WhileStmt(condition=_call('__mojo_gen_resume', [_c_ident(h), _call('mojo_box_none', [])]),
                             body=loop_body, else_body=None))
    stmts.append(N.VarDecl(name=rv, type_ann=None,
                           value=_async_result_read(_result_kind_of(inner),
                                                    _call('__mojo_gen_retval', [_c_ident(h)]))))
    stmts.append(N.ExprStmt(value=_call('__mojo_gen_destroy', [_c_ident(h)])))
    return stmts, _c_ident(rv)


def _async_for_drive_stmts(cvar: str, target: str, iterable, body, forward=_forward_plain,
                           scope: str | None = None, nested=()) -> list:
    """`async for x in f(args): <body>` -- f is a compiled async-generator
    coroutine. Drives it exactly like _await_drive_stmts, except each
    resume may produce EITHER a wait-descriptor (forward upward, loop
    again) or a real yielded value (bind `target`, run the user body --
    which may `break`/`continue` the very same while loop, matching real
    Python `async for` semantics)."""
    name = _await_target_name(iterable)
    _AW_COUNTER[0] += 1
    h = f'__afh{_AW_COUNTER[0]}'
    if name is not None and name in _CALLABLE_WORD_VARS:
        # `async for x in w(args)` through a callable word: same dyn
        # construction as `_await_drive_stmts` -- leave the ordinary
        # call through the word to build the handle.
        h_expr = _rewrite_async_expr(iterable, cvar)
    else:
        args = _resolve_call_args(name, iterable, cvar) if iterable else []
        h_expr = _call(f'{_drive_callee_base(name, scope, nested)}_start', args)
    stmts = [N.VarDecl(name=h, type_ann=None, value=h_expr)]
    inner_body = [
        forward(cvar, _call('__mojo_gen_value', [_c_ident(h)])),
        N.ContinueStmt(),
    ]
    if_wd = N.IfStmt(
        condition=_call('__mojo_gen_last_yield_was_wd', [_c_ident(h)]),
        then_body=inner_body, elifs=[], else_body=None)
    bind = N.AssignStmt(target=N.IdentExpr(name=target),
                        value=_call('__mojo_gen_value', [_c_ident(h)]))
    loop_body = [if_wd, bind] + body
    stmts.append(N.WhileStmt(condition=_call('__mojo_gen_resume', [_c_ident(h), _call('mojo_box_none', [])]),
                             body=loop_body, else_body=None))
    stmts.append(N.ExprStmt(value=_call('__mojo_gen_destroy', [_c_ident(h)])))
    return stmts


def _nested_async_names(stmts: list) -> set:
    """The names of the `async def`s lexically nested directly in `stmts`
    -- exactly the set `_hoist_nested_async` will lift out of the lowered
    body and qualify with that body's own name. Computed once per body
    rewrite (not per recursion level), matching the hoist's direct-
    children scan."""
    out = set()
    for s in stmts:
        if isinstance(s, N.FunctionDef) and getattr(s, 'is_async', False):
            out.add(_cm_as_str(s.name))
    return out


def _value_bound_names(stmts: list, capturing_nested=frozenset()) -> set:
    """Names `stmts` binds to a callable VALUE this body constructed,
    walked one scope deep. The provenance set the await-through-value
    drive arm keys on (see `_dyn_value_call_ok`); eligibility admits
    exactly this set (`_async_awaits_ok`'s widened call-bound set), so
    drive and eligibility cannot drift apart. Three constructions,
    each producing a callable word by construction in this body:

      * a CALL value (`f = make()`, `inner = Deco()(work)`);
      * an AWAIT of a call (`f = await factory(...)` -- the result
        word this body's own drive loop produced);
      * a CAPTURING nested def's name (`f = inner` where `inner`
        closes over this body's names -- the read materializes that
        unit's closure word here; `capturing_nested` is the caller's
        `_capturing_nested_names(fn)` set, empty on paths that do
        not thread it)."""
    out = set()
    for _bs in (stmts or []):
        for _bn in _walk(_bs, True):
            _bv = getattr(_bn, 'value', None)
            if not (isinstance(_bv, N.CallExpr)
                    or (isinstance(_bv, N.AwaitExpr)
                        and isinstance(getattr(_bv, 'value', None),
                                       N.CallExpr))
                    or (isinstance(_bv, N.IdentExpr)
                        and _cm_as_str(_bv.name) in capturing_nested)):
                continue
            if isinstance(_bn, N.VarDecl):
                out.add(_cm_as_str(_bn.name))
            elif isinstance(_bn, N.AssignStmt) \
                    and isinstance(_bn.target, N.IdentExpr):
                out.add(_cm_as_str(_bn.target.name))
    return out


def _async_value_names_for(fn: N.FunctionDef, hoisted_nested: bool) -> set:
    """The dyn-value provenance set for one async body's lowering
    (`_lower_one_async`/`_lower_one_async_gen`): `_value_bound_names`
    over the body, threaded with the body's capturing nested defs.
    A hoisted nested fn (`base` passed in by `_hoist_nested_async`)
    keeps the empty capturing set -- its own nested defs hoist in
    turn. Any other async fn (top-level or method) adds its
    CAPTURING nested defs' own names too, so a direct
    `await inner(...)` takes the dyn-value arm with the closure
    word this body materializes (see `_nested_def_captures`)."""
    _cap = set() if hoisted_nested else _capturing_nested_names(fn)
    _out = _value_bound_names(fn.body, _cap)
    for _nn in _cap:
        _out.add(_nn)
    return _out


def _rewrite_async_stmts(stmts: list, cvar: str,
                         scope: str | None = None, nested: set | None = None,
                         value_names=None) -> list:
    if nested is None:
        nested = _nested_async_names(stmts)
    if value_names is None:
        value_names = _value_bound_names(stmts)
    out = []
    for s in stmts:
        if isinstance(s, N.ReturnStmt) and isinstance(s.value, N.AwaitExpr):
            drive, rv = _await_drive_stmts(cvar, s.value.value, scope=scope, nested=nested, value_names=value_names)
            out.extend(drive)
            out.append(N.ExprStmt(value=_call(_ASYNC_SETRET_SHIM[_ASYNC_RET_KIND[0]], [_c_ident(cvar), rv])))
            out.append(N.ReturnStmt(value=None))
            continue
        if isinstance(s, N.ReturnStmt):
            if s.value is not None:
                out.append(N.ExprStmt(value=_call(_ASYNC_SETRET_SHIM[_ASYNC_RET_KIND[0]],
                                                  [_c_ident(cvar), _rewrite_async_expr(s.value, cvar)])))
            out.append(N.ReturnStmt(value=None))
            continue
        if isinstance(s, N.ExprStmt) and isinstance(s.value, N.AwaitExpr):
            drive, _rv = _await_drive_stmts(cvar, s.value.value, scope=scope, nested=nested, value_names=value_names)
            out.extend(drive)
            continue
        if isinstance(s, N.AssignStmt) and isinstance(s.value, N.AwaitExpr):
            drive, rv = _await_drive_stmts(cvar, s.value.value, scope=scope, nested=nested, value_names=value_names)
            out.extend(drive)
            out.append(N.AssignStmt(target=s.target, value=rv))
            continue
        if isinstance(s, N.VarDecl) and isinstance(s.value, N.AwaitExpr):
            drive, rv = _await_drive_stmts(cvar, s.value.value, scope=scope, nested=nested, value_names=value_names)
            out.extend(drive)
            out.append(N.VarDecl(name=s.name, type_ann=None, value=rv))
            continue
        if (isinstance(s, N.ForStmt) and getattr(s, 'is_async', False)
                and _await_target_name(s.iterable) is not None):
            body = _rewrite_async_stmts([_deep_copy_stmt(b) for b in s.body], cvar, scope, nested, value_names)
            out.extend(_async_for_drive_stmts(cvar, s.target, s.iterable, body, scope=scope, nested=nested))
            continue
        if isinstance(s, N.WithStmt) and getattr(s, 'is_async', False):
            out.extend(_async_with_stmts(s.items, s.body, cvar, scope, nested,
                                         _rewrite_async_stmts, _forward_plain))
            continue
        if _is_lock_with(s):
            # provable no-op in this strictly single-threaded/cooperative
            # runtime (gated by _lock_withs_ok at eligibility) -- elide
            # the guard, keep the body.
            out.extend(_rewrite_async_stmts([_deep_copy_stmt(b) for b in s.body], cvar, scope, nested, value_names))
            continue
        if isinstance(s, N.TryStmt):
            for h in (s.handlers or []):
                h.body = _rewrite_async_stmts(h.body, cvar, scope, nested, value_names)
        if _declares_its_own_scope(s):
            # A nested `def` / `class` is its own function scope: pass it
            # through rather than rewriting its body with THIS coroutine's
            # context variable. See `_declares_its_own_scope`.
            out.append(s)
            continue
        for k in _ast_field_names(s):
            v = getattr(s, k, None)
            if k in ('line', 'col'):
                continue
            if isinstance(v, list) and v and _looks_like_stmt_list(v):
                setattr(s, k, _rewrite_async_stmts(v, cvar, scope, nested, value_names))
            elif isinstance(v, list):
                setattr(s, k, [_rewrite_async_expr(x, cvar) if hasattr(x, '__dict__') else x for x in v])
            elif hasattr(v, '__dict__'):
                setattr(s, k, _rewrite_async_expr(v, cvar))
        out.append(s)
    return out


def _rewrite_async_gen_stmts(stmts: list, cvar: str,
                             scope: str | None = None, nested: set | None = None,
                             value_names=None) -> list:
    if nested is None:
        nested = _nested_async_names(stmts)
    if value_names is None:
        value_names = _value_bound_names(stmts)
    """Like _rewrite_async_stmts, but for an ASYNC GENERATOR body: real
    `yield e` goes out on the TAGGED channel with is_wd=0, and every
    await-forward on the SAME channel with is_wd=1 -- see mojo_coro.h."""
    out = []
    for s in stmts:
        if isinstance(s, N.WithStmt) and getattr(s, 'is_async', False):
            out.extend(_async_with_stmts(s.items, s.body, cvar, scope, nested,
                                         _rewrite_async_gen_stmts, _forward_tagged))
            continue
        if isinstance(s, N.ReturnStmt) and isinstance(s.value, N.AwaitExpr):
            drive, rv = _await_drive_stmts(cvar, s.value.value, forward=_forward_tagged, scope=scope, nested=nested, value_names=value_names)
            out.extend(drive)
            out.append(N.ExprStmt(value=_call(SETRET_SHIM, [_c_ident(cvar), rv])))
            out.append(N.ReturnStmt(value=None))
            continue
        if isinstance(s, N.ReturnStmt):
            if s.value is not None:
                out.append(N.ExprStmt(value=_call(SETRET_SHIM,
                                                  [_c_ident(cvar), _rewrite_async_expr(s.value, cvar)])))
            out.append(N.ReturnStmt(value=None))
            continue
        if isinstance(s, N.ExprStmt) and isinstance(s.value, N.YieldExpr):
            val = (_rewrite_async_expr(s.value.value, cvar) if s.value.value is not None
                   else N.IntLiteral(value=0))
            out.append(N.ExprStmt(value=_call('__mojo_gen_yield_tagged',
                                              [_c_ident(cvar), val, N.IntLiteral(value=0)])))
            continue
        if isinstance(s, N.ExprStmt) and isinstance(s.value, N.AwaitExpr):
            drive, _rv = _await_drive_stmts(cvar, s.value.value, forward=_forward_tagged, scope=scope, nested=nested, value_names=value_names)
            out.extend(drive)
            continue
        if isinstance(s, N.AssignStmt) and isinstance(s.value, N.AwaitExpr):
            drive, rv = _await_drive_stmts(cvar, s.value.value, forward=_forward_tagged, scope=scope, nested=nested, value_names=value_names)
            out.extend(drive)
            out.append(N.AssignStmt(target=s.target, value=rv))
            continue
        if isinstance(s, N.VarDecl) and isinstance(s.value, N.AwaitExpr):
            drive, rv = _await_drive_stmts(cvar, s.value.value, forward=_forward_tagged, scope=scope, nested=nested, value_names=value_names)
            out.extend(drive)
            out.append(N.VarDecl(name=s.name, type_ann=None, value=rv))
            continue
        if (isinstance(s, N.ForStmt) and getattr(s, 'is_async', False)
                and _await_target_name(s.iterable) is not None):
            body = _rewrite_async_gen_stmts([_deep_copy_stmt(b) for b in s.body], cvar, scope, nested, value_names)
            out.extend(_async_for_drive_stmts(cvar, s.target, s.iterable, body, forward=_forward_tagged,
                                    scope=scope, nested=nested))
            continue
        if _is_lock_with(s):
            out.extend(_rewrite_async_gen_stmts([_deep_copy_stmt(b) for b in s.body], cvar, scope, nested, value_names))
            continue
        if isinstance(s, N.TryStmt):
            for h in (s.handlers or []):
                h.body = _rewrite_async_gen_stmts(h.body, cvar, scope, nested, value_names)
        if _declares_its_own_scope(s):
            # A nested `def` / `class` is its own function scope: pass it
            # through rather than rewriting its body with THIS coroutine's
            # context variable. See `_declares_its_own_scope`.
            out.append(s)
            continue
        for k in _ast_field_names(s):
            v = getattr(s, k, None)
            if k in ('line', 'col'):
                continue
            if isinstance(v, list) and v and _looks_like_stmt_list(v):
                setattr(s, k, _rewrite_async_gen_stmts(v, cvar, scope, nested, value_names))
            elif isinstance(v, list):
                setattr(s, k, [_rewrite_async_expr(x, cvar) if hasattr(x, '__dict__') else x for x in v])
            elif hasattr(v, '__dict__'):
                setattr(s, k, _rewrite_async_expr(v, cvar))
        out.append(s)
    return out


def _local_param_name(pname) -> str:
    """The body-local name a coroutine prologue binds a parameter to.

    The parser keeps a `*args` / `**kwargs` parameter's star in its name. Left
    in place, the C emitter reads a leading `*` as a dereference and declares
    `int64_t *xs; *xs = ...`, a write through an uninitialised pointer that
    the body then never reads back (the packed list is lost). The body refers
    to the parameter by its bare name, so the local takes the bare name too."""
    return _cm_as_str(pname).lstrip('*')


def _star_slot(real_params, lead: int) -> int | None:
    """C-signature slot of a coroutine's `*args` parameter, or None.

    `real_params` is the `(name, annotation)` list the `_start` trampoline
    takes after its `lead` receiver slots (`self`/`cls`; 0 for a plain
    function), so the returned index is the one a CALLER's argument list
    must line up with. The `*args` parameter reaches the frame as ONE
    `MojoList *` slot holding every positional argument from there on, so
    the call site packs the trailing positionals into it (see
    `_emit_generator_start_call`) and needs this index to know where that
    packing starts. `**kwargs` is not a star slot: its packing is keyed by
    `_func_kwargs_slot`."""
    for _i, (_pn, _pa) in enumerate(real_params):
        _pn = _cm_as_str(_pn)
        if _pn.startswith('*') and not _pn.startswith('**'):
            return lead + _i
    return None


def _kwargs_slot(real_params, lead: int) -> int | None:
    """C-signature slot of a coroutine's `**kwargs` parameter, or None.

    Same indexing as `_star_slot`: the caller packs its keyword arguments into
    a `MojoDict *` at this slot. A generator is registered under its
    `__mgco_<name>_start` symbol, which the module pre-pass's
    `_func_kwargs_slot` table (keyed by source name) does not cover, so the
    meta carries the slot itself."""
    for _i, (_pn, _pa) in enumerate(real_params):
        if _cm_as_str(_pn).startswith('**'):
            return lead + _i
    return None


def _async_receiver_kind(fn, is_method: bool) -> str:
    """The receiver slot a compiled `async def` METHOD takes -- 'self', 'cls'
    or '' -- by the same single rule the generator meta uses
    (`method_receiver_kind`). Recorded on the meta entry so `register` can
    put it on the `_generator_method_api` entry, where the await/call site
    reads it to decide whether to prepend the receiver. A top-level async
    function has no receiver."""
    return method_receiver_kind(fn) if is_method else ''


def generator_base_name(fn_name, module_qualifier_str: str) -> str:
    """The base symbol of a MODULE-LEVEL generator / async def's lowering:
    its body is `<base>_body`, its start shim `<base>_start`. The one place
    this spelling lives, so a consumer that must address a lowered body by
    its source name (module_gen's cross-module hint merge) cannot drift from
    the name `_async_method_setup` gives it. `module_qualifier_str` is
    `module_qualifier(<module name>)`, empty for the root module."""
    if module_qualifier_str:
        return f'__mgco_{module_qualifier_str}_{_cm_as_str(fn_name)}'
    return f'__mgco_{_cm_as_str(fn_name)}'


def _attribute_to_def(prologue: list, fn) -> list:
    """Attribute a synthesized generator-body prologue to the generator's `def`.

    The `var p = __mojo_gen_arg(__c, i)` statements are built here, so they
    have no source line of their own. gen_stmt stamps every C line it emits
    with its statement's `#line`, and a line-less statement emits none, which
    left the first lines of every `__mgco_<name>_body` numbered from whatever
    directive preceded the function. They take the generator's own line.

    The stamp is an in-place AST write, so each statement's entry is dropped
    from the shared `_walk_ast` memo as it is written — the same contract
    every other write site in this file upholds (test_gimple.py's census
    `every_ast_mutation_site_invalidates_the_walk_memo` polices this site;
    `attribute_to_def_write_invalidates_the_walk_memo` is its behavioural
    pin).
    """
    for stmt in prologue:
        stmt.line = fn.line
        stmt.col = fn.col
        # The walk memo records scalar field values as it descends, so a
        # memoised walk of this statement would still answer with the old
        # line/col. Drop it (and any containing entry) at the write.
        _walk_ast_invalidate(stmt)
    return prologue


def _async_method_setup(fn, base, struct_name):
    """Shared prologue/param plumbing for a plain `async def` and an async
    generator, top-level OR a struct method. For a method: arg 0 is the
    real `self` receiver (passed to the body as a typed 2nd C param, like
    _lower_one's generator-method path), so `__mojo_gen_arg` indices for
    the ordinary params start at 1 and `self` gets no prologue entry."""
    is_method = struct_name is not None
    base = base or (f'__mgco_{_cm_as_str(struct_name)}_{_cm_as_str(fn.name)}' if is_method
                    else generator_base_name(fn.name, _MODULE_QUALIFIER))
    real_params = fn.params[1:] if is_method else fn.params
    arg_base = 1 if is_method else 0
    prologue = []
    for i, (pname, pann) in enumerate(real_params):
        slot = _call(ARG_SHIM, [_c_ident(_CVAR), N.IntLiteral(value=arg_base + i)])
        if _is_struct_param(pann):
            # A struct-typed param crosses as `T *` (BUG-2026-030). The
            # `__mojo_gen_arg` slot holds that pointer bit-pattern as an
            # int64_t; route it back to `T *` through UnsafePointer[T](...)
            # -- the exact int-address -> pointer erasure _lower_pointer_ctor
            # / _resolve_type already implement (void* two-step, GIMPLE
            # rejects a direct int64_t->T* cast).
            val = N.CallExpr(
                func=N.SubscriptExpr(obj=N.IdentExpr(name='UnsafePointer'),
                                     index=N.IdentExpr(name=pann)),
                args=[slot])
            prologue.append(N.VarDecl(name=_local_param_name(pname), type_ann=pann, value=val))
        else:
            prologue.append(N.VarDecl(name=_local_param_name(pname), type_ann=None, value=slot))
    _attribute_to_def(prologue, fn)
    body_params = [(_CVAR, 'Int')]
    if is_method:
        body_params.append(('self', struct_name))
    c_params = ([f'{struct_name} *'] if is_method else []) + \
               [(f'{a} *' if _is_struct_param(a) else _mojo_to_c_type(a))
                for _n, a in real_params]
    return base, is_method, real_params, prologue, body_params, c_params


def _mark_coro_body(body_fd):
    """Tag a synthesized coroutine BODY function, and return it.

    Every coroutine lowering here produces a plain `FunctionDef` that the
    ORDINARY codegen then lowers, so it deliberately sets `is_generator =
    False` and `is_async = False` — the generic backend has no coroutine
    concept of its own and must treat the body as a normal function. The
    cost of that is that those two flags can no longer be used to tell such
    a body apart from any other function, so a consumer that must behave
    differently inside one has no way to ask. This is that way.

    The attribute is checked rather than inferred from the `*_body` name
    suffix, because a user function is free to have that name too.

    Current consumer: gimple_codegen's lambda beta-reduction stays OFF
    inside a coroutine body, because the C++ coroutine body model is
    deliberately SCALAR-ONLY (`_infer_simple_expr_ctype` returns None, and
    the caller then defaults to int64_t). Inlining a capturing lambda's
    body there loses the captured value's real type: `lambda: some_string`
    yielded from a generator came out as the pointer's bit pattern, and
    under -Werror=int-conversion that took the whole self-host build down
    (see the (since-fixed) compiled-generator lambda-expression bug).

    Defined once here and called from all three body-synthesis sites,
    rather than being spelled out at each: the reasoning is long enough
    that three copies would be three things to keep in sync, and the whole
    point of the marker is that it is a single shared contract.
    """
    body_fd._mojo_coro_body = True
    return body_fd


def _mark_coro_callable_param_fns(body_fd, fn):
    """Attach `{param: the function its declared default names}` to a
    synthesized coroutine body, as `body_fd._mojo_coro_callable_param_fns`.

    NAMES, not return types, and that is the whole point of attaching them
    here instead of resolving them: `register` runs as an AST PRE-PASS,
    before `gen_module_impl` has registered any module-level function's
    `func_return_types` entry, so a return type looked up there is not there
    yet. `gen_func` runs during module generation, when it is — so the body
    carries the fact and the codegen resolves it. `_mark_coro_param_elem_kinds`
    is the same idiom (evidence attached to the body because "the generator's
    own FunctionDef is GONE" downstream).

    The consumer is `_lower_fnptr_call_value`: `def apply_to(items, _f=upper)`
    called inside a generator body got the homogenized `int64_t` box back
    from `mojo_fnptr_call_N` for a `char *`, and every consumer of it (`len`, a
    `for` loop, `print`) had nothing to dispatch on — exit 0 and no output.
    That shape is fixed (2026-10-02); this is the generator half of it.
    """
    _fns = _callable_param_function_defaults(fn)
    if _fns:
        body_fd._mojo_coro_callable_param_fns = _fns


def _mark_coro_param_elem_kinds(body_fd, real_params, env, extra_containers=None):
    """Attach the C element ctype of every LIST-typed parameter to a
    synthesized coroutine body, as `body_fd._mojo_coro_param_elem_kinds`
    ({param name: element C type}).

    A generator's parameters cross the stack-switch ABI as untyped
    `int64_t` slots (`__mojo_gen_arg`), so a `for <t> in <param>:` in the
    body reaches the ORDINARY loop lowering as a boxed handle with no
    container type — and with no element type either. The evidence is
    available here and nowhere downstream: `env` (`_static_env`, seeded from
    the unanimous cross-call-site contract) already holds `('list', k)` for
    `rows([1.5, 2.5])`, and by the time the backend sees the body the
    generator's own FunctionDef is GONE — the lowering replaced it with
    `__mgco_<g>_body` — so no whole-module call-site scan downstream can
    recover it. `kinds/ctypes` is `'i'/'b'/'p'/'d'`, mapped through the one
    `_KIND_CTYPE` every other answer in this file goes through.

    Without this, a generator that iterates a list parameter and yields its
    elements declared the loop target `char *` (the dict arm of the runtime
    dict-or-list dispatch wins the shared variable) and the yield slot `double`
    could not be fed from it: a hard `gcc -fgimple` "pointer value used where
    a floating-point was expected", i.e. an honest refusal. With it, the
    element type reaches `_elem_types` through the ordinary cross-call
    element-type contract (`module_gen`'s `_param_elem_types` ->
    `emit_funcs.gen_func`), so the loop takes the list path directly.
    See CODEGEN_coro_yield_kind_unresolved_callsite ("Item 8").

    Only LIST params are recorded. A container-of-container has no single C
    type either (it needs the nested slot the ordinary lowering carries in
    `_nested_elem_types`), so it is not in `kinds`. An `int64_t` element is
    NOT a default here: the backend's loop lowering must be told it is a
    list of ints, because "nothing known" and "known to be ints" take
    different paths through the dict-or-list dispatch. Those go in
    `_mojo_coro_param_int_lists` instead of `kinds` (see the comment on
    `_boxed_list_ptr`), so `_elem_types` keeps its meaning of "not known".

    Part of the same contract as `_mark_coro_body` and marked the same way
    (an attribute, not a name-suffix guess) for the same reason: the backend
    must be able to ask "is this a coroutine body, and what did its params
    look like" without a parallel naming convention to keep in sync.

    The same walk also records the params' CONTAINER KINDS, as
    `body_fd._mojo_coro_param_container_kinds` ({param: `MojoList *` /
    `MojoDict *`}), for the question the element type does not answer: WHICH
    container the box holds. A genexp's captured dict reached its body as an
    untyped word, so `(f"{p}={texts[p]};" for p in sorted(texts))` sorted a
    runtime-probed key list by address and then read `texts[p]` as a
    `mojo_list_get_int` of a MojoDict header — exit -10. The kind is
    syntactic evidence here (`('list', k)` / `('dict', k)` in `env`), and it
    reaches `_actual_types` through `module_gen`'s `_param_container_types`
    fold -> `emit_funcs.gen_func`, the same route the element type takes."""
    kinds: dict = {}
    nested: dict = {}
    containers: dict = {}
    dict_vals: dict = {}
    str_params: list = []
    int_lists: list = []
    for pname, _pann in real_params:
        v = env.get(_cm_as_str(pname))
        _ln = _local_param_name(pname)
        # Keyed by the BODY's local name (`_local_param_name`): a `*args`
        # parameter's raw name carries its star, and the body never does.
        if isinstance(v, tuple) and len(v) == 2 and v[0] == 'list' \
                and isinstance(v[1], str) and v[1] in _KIND_CTYPE:
            containers[_ln] = 'MojoList *'
            ct = _KIND_CTYPE[v[1]]
            if gimple_ctypes.TypeLattice.is_word(ct):
                int_lists.append(_ln)
            else:
                kinds[_ln] = ct
        elif (isinstance(v, tuple) and len(v) == 2 and v[0] == 'list'
                and isinstance(v[1], tuple) and len(v[1]) == 2
                and v[1][0] == 'list' and v[1][1] in _KIND_CTYPE):
            # A list of lists: the outer element is a `MojoList *` and the
            # inner element kind rides in the nested slot (the same
            # (elem, nested) pair `_param_elem_types` carries for an
            # ordinary function's list-of-lists parameter).
            containers[_ln] = 'MojoList *'
            kinds[_ln] = 'MojoList *'
            nested[_ln] = _KIND_CTYPE[v[1][1]]
        elif isinstance(v, tuple) and len(v) >= 2 and v[0] == 'dict':
            # A dict parameter: its iteration yields keys, and its subscripts
            # are dict reads. No ELEMENT slot (a dict is not a list), and the
            # key kind is not needed here; the VALUE kind is, in its own
            # attribute — `_dict_val_types` is the backend table a subscript
            # consults to pick `mojo_dict_get_str` over a repr fallback.
            containers[_ln] = 'MojoDict *'
            if len(v) >= 3 and isinstance(v[2], str) and v[2] in _KIND_CTYPE:
                dict_vals[_ln] = _KIND_CTYPE[v[2]]
        elif v == 'p':
            str_params.append(_ln)
    # ...and the container table the call-site scan resolved (a dict local
    # reaches `env` only through `_dict_literal_kind`, but a dict handed in
    # from a caller's own local may not be in this function's env at all).
    for _ecn in (extra_containers or {}):
        _ecpn = _local_param_name(_cm_as_str(_ecn))
        _epair = extra_containers[_ecn]
        _ect = _cm_as_str(_epair[0])
        if (gimple_ctypes.TypeLattice.is_set(_ect) or gimple_ctypes.TypeLattice.is_dict(_ect) or gimple_ctypes.TypeLattice.is_list(_ect)):
            containers[_ecpn] = _ect
        if _epair[1] is not None:
            dict_vals[_ecpn] = _cm_as_str(_epair[1])
    if nested:
        body_fd._mojo_coro_param_nested_kinds = nested
    if kinds:
        body_fd._mojo_coro_param_elem_kinds = kinds
    if containers:
        body_fd._mojo_coro_param_container_kinds = containers
    if dict_vals:
        body_fd._mojo_coro_param_dict_val_kinds = dict_vals
    if int_lists:
        body_fd._mojo_coro_param_int_lists = int_lists
    if str_params:
        body_fd._mojo_coro_param_str_params = str_params
    return body_fd


def _lower_one_async_gen(fn: N.FunctionDef, meta: list, base: str | None = None,
                         struct_name: str | None = None, struct_def=None) -> N.FunctionDef:
    global _ASYNC_CUR_FUNC
    _hoisted_nested = base is not None
    base, is_method, real_params, prologue, body_params, c_params = \
        _async_method_setup(fn, base, struct_name)
    body_name = f'{base}_body'
    _TASK_VARS.clear()
    _TASK_VARS.update(_scan_task_vars(fn))
    _CALLABLE_WORD_VARS.clear()
    _CALLABLE_WORD_VARS.update(_scan_callable_word_vars(fn))
    _vnames = _async_value_names_for(fn, _hoisted_nested)
    old_cur = _ASYNC_CUR_FUNC
    try:
        _ASYNC_CUR_FUNC = _cm_as_str(fn.name)
        new_body = prologue + _rewrite_async_gen_stmts([_deep_copy_stmt(s) for s in fn.body], _CVAR,
                                             scope=body_name, value_names=_vnames)
    finally:
        _ASYNC_CUR_FUNC = old_cur
    body_fd = N.FunctionDef(name=body_name, params=body_params, return_type=None, body=new_body)
    body_fd.is_generator = False
    body_fd.is_async = False
    body_fd = _mark_coro_body(body_fd)
    meta.append({
        'name': _cm_as_str(fn.name), 'struct': struct_name, 'is_method': is_method, 'is_async': True,
        'is_async_gen': True, 'receiver': _async_receiver_kind(fn, is_method),
        'base': base, 'body_name': body_name,
        'params': c_params,
        'star_slot': _star_slot(real_params, len(c_params) - len(real_params)),
        'kwargs_slot': _kwargs_slot(real_params, len(c_params) - len(real_params)),
        'nargs': len(real_params), 'value_ctype': 'int64_t', 'value_kind': 'i',
        'tuple_slot_ctypes': None,
        'no_wd_forward': _base_is_channel_free(base),
        'defaults': list((getattr(fn, 'param_defaults', None) or {}).items()),
        # SOURCE parameter names in C-slot order -- see `_lower_one`'s
        # identical entry for why the call site's keyword padding needs them.
        'param_names': [_cm_as_str(pn)
                        for pn, _pn_ann in (getattr(fn, 'params', None) or [])],
        # The ORIGINAL `FunctionDef`. The lowered body carries only its
        # `__c` frame handle, so the source parameters' own evidence (a body
        # that tests `x is None`, an annotation its body contradicts) is
        # unreachable from `all_functions` once `lower` has replaced this
        # def. `register` keeps the node on the api so the CALL SITE can
        # compute `infra_infer.param_boxed_names` for it (see
        # `emit_calls._box_generator_start_args`).
        'func_node': fn,
    })
    return body_fd


def _lower_one_async(fn: N.FunctionDef, meta: list, base: str | None = None,
                     struct_name: str | None = None, struct_def=None) -> N.FunctionDef:
    global _ASYNC_CUR_FUNC
    _refusal = _async_return_refusal(fn)
    if _refusal is not None:
        raise RuntimeError(f'cannot compile module: {_refusal}')
    kind = _async_result_kind(fn)
    _hoisted_nested = base is not None
    base, is_method, real_params, prologue, body_params, c_params = \
        _async_method_setup(fn, base, struct_name)
    body_name = f'{base}_body'
    _TASK_VARS.clear()
    _TASK_VARS.update(_scan_task_vars(fn))
    _CALLABLE_WORD_VARS.clear()
    _CALLABLE_WORD_VARS.update(_scan_callable_word_vars(fn))
    _vnames = _async_value_names_for(fn, _hoisted_nested)
    _ASYNC_RET_KIND[0] = kind
    old_cur = _ASYNC_CUR_FUNC
    try:
        _ASYNC_CUR_FUNC = _cm_as_str(fn.name)
        new_body = prologue + _rewrite_async_stmts([_deep_copy_stmt(s) for s in fn.body], _CVAR,
                                            scope=body_name, value_names=_vnames)
    finally:
        _ASYNC_CUR_FUNC = old_cur
    body_fd = N.FunctionDef(name=body_name, params=body_params, return_type=None, body=new_body)
    body_fd.is_generator = False
    body_fd.is_async = False
    body_fd = _mark_coro_body(body_fd)
    # The same cross-call element contract a generator body gets (see
    # `_lower_one`): an `async def` reads its list params through the same
    # untyped int64_t slots, so without it `for x in xs:` over an int list
    # param declared the loop variable through the dict-or-list dispatch.
    body_fd = _mark_coro_param_elem_kinds(
        body_fd, real_params, _static_env(fn, struct_def),
        _CALLSITE_PARAM_CONTAINERS.get(_cm_as_str(fn.name), {}))
    meta.append({
        'name': _cm_as_str(fn.name), 'struct': struct_name, 'is_method': is_method, 'is_async': True,
        'receiver': _async_receiver_kind(fn, is_method),
        'base': base, 'body_name': body_name,
        'params': c_params,
        'star_slot': _star_slot(real_params, len(c_params) - len(real_params)),
        'kwargs_slot': _kwargs_slot(real_params, len(c_params) - len(real_params)),
        'nargs': len(real_params), 'value_ctype': _KIND_CTYPE[kind], 'value_kind': kind,
        'tuple_slot_ctypes': None,
        'no_wd_forward': _base_is_channel_free(base),
        'defaults': list((getattr(fn, 'param_defaults', None) or {}).items()),
        # SOURCE parameter names in C-slot order -- see `_lower_one`'s
        # identical entry for why the call site's keyword padding needs them.
        'param_names': [_cm_as_str(pn)
                        for pn, _pn_ann in (getattr(fn, 'params', None) or [])],
        # The ORIGINAL `FunctionDef`. The lowered body carries only its
        # `__c` frame handle, so the source parameters' own evidence (a body
        # that tests `x is None`, an annotation its body contradicts) is
        # unreachable from `all_functions` once `lower` has replaced this
        # def. `register` keeps the node on the api so the CALL SITE can
        # compute `infra_infer.param_boxed_names` for it (see
        # `emit_calls._box_generator_start_args`).
        'func_node': fn,
    })
    return body_fd


def _rewrite_asyncio_run(node, cvar: str | None, task_vars: set, local_map: dict | None = None,
                         handle_vars=None):
    """Whole-module expression rewrite for the three ways ordinary code
    drives a compiled coroutine to completion and blocks for its result:
      - `asyncio.run(f(...))`
      - `create_task(f(...))` / `create_raising_task(f(...))` -- v0 has no
        real concurrency between separate tasks (each is driven fully to
        completion the moment `.wait()` is called, exactly like
        asyncio.run), so this is a pure passthrough: replaced with `f(...)`
        itself (already routes to __mgco_f_start via _generator_api).
      - `<task>.wait()` / `<task>^.wait()` on a var seen bound from one of
        the above (task_vars) -- drive-to-completion + read the result.
        An uncaught exception in the task re-raises here for free (the
        same __mojo_coro_resume contract every other consumer relies on),
        so RaisingTask vs Task needs no separate representation.
      - a BARE call to a local nested helper (`var coro = wrapper()`,
        with no `create_task`/`asyncio.run` wrapper at all) -- the
        "detached async" idiom (bugs/hard/CODEGEN_coro_detached_async_
        take_handle.md: device_context.mojo's `enqueue_cpu_function`/
        `enqueue_cpu_range`, which construct the coroutine directly and
        drive it via `_take_handle()` + an external C dispatch, never
        `create_task`/`.wait()`). Same qualified-`_start` rewrite as the
        create_task case, just without the create_task wrapper to unwrap
        first.
    `cvar`/task_vars are threaded through only so a nested case (not a v0
    shape -- kept out by eligibility) does not crash."""
    if node is None or not hasattr(node, '__dict__'):
        return node, []
    local_map = local_map or {}
    if _is_create_task_call(node):
        inner = node.args[0]
        if isinstance(inner, N.CallExpr) and isinstance(inner.func, N.IdentExpr) \
                and inner.func.name in local_map:
            # a LOCAL nested `@parameter async def` (create_task's
            # wrapper idiom) -- bypass the generic _generator_api name
            # dispatch entirely (two different enclosing functions may
            # each have their own same-named nested helper) and call its
            # qualified _start directly.
            args = [_rewrite_asyncio_run(a, cvar, task_vars, local_map, handle_vars)[0]
                     for a in inner.args]
            return _call(f'{local_map[inner.func.name]}_start', args), []
        return _rewrite_asyncio_run(inner, cvar, task_vars, local_map, handle_vars)
    if isinstance(node, N.CallExpr) and isinstance(node.func, N.IdentExpr) \
            and node.func.name in local_map:
        args = [_rewrite_asyncio_run(a, cvar, task_vars, local_map, handle_vars)[0]
                 for a in node.args]
        return _call(f'{local_map[node.func.name]}_start', args), []
    pre = []
    for k in _ast_field_names(node):
        v = getattr(node, k, None)
        if k in ('line', 'col'):
            continue
        if isinstance(v, list):
            newv = []
            for x in v:
                if hasattr(x, '__dict__'):
                    nx, npre = _rewrite_asyncio_run(x, cvar, task_vars, local_map, handle_vars)
                    pre.extend(npre)
                    newv.append(nx)
                else:
                    newv.append(x)
            setattr(node, k, newv)
        elif hasattr(v, '__dict__'):
            nv, npre = _rewrite_asyncio_run(v, cvar, task_vars, local_map, handle_vars)
            pre.extend(npre)
            setattr(node, k, nv)
    if _is_asyncio_awaitable_pred_call(node):
        # `asyncio.iscoroutine(x)` -> the SAME live-handle registry check
        # `__mojo_async_run_gen` already performs before it drives anything,
        # exported as a predicate of its own (`__mojo_async_iscoroutine`). No
        # static inference is consulted and none is needed: unlike
        # `asyncio.run`, this call does not DRIVE the value, it only asks
        # about it, so there is no reinterpretation to refuse -- the runtime
        # answers correctly for every shape, including the ones
        # `asyncio.run` still refuses (a value reached through a dynamic
        # callee, a parameter, a subscript).
        #
        # Which is the point: `if asyncio.iscoroutine(result): asyncio.run(result)`
        # is the idiom, and before this the predicate itself answered `False`
        # for a value that really is a coroutine -- the guard the source
        # wrote evaluated backwards, silently, exit 0.
        arg, apre = _rewrite_asyncio_run(node.args[0], cvar, task_vars, local_map,
                                         handle_vars)
        return _call('__mojo_async_iscoroutine', [arg]), list(apre)
    if _is_asyncio_run_call(node) or _is_task_wait_call(node, task_vars):
        _AW_COUNTER[0] += 1
        h = f'__arun{_AW_COUNTER[0]}'
        rv = f'__arunv{_AW_COUNTER[0]}'
        if _is_asyncio_run_call(node):
            # `asyncio.run(...)` has a defined meaning only for something
            # that really is a coroutine handle. Two forms qualify:
            #
            #   * a BARE CALL to a supported compiled async function -- the
            #     call is left in place and its result temp becomes the
            #     handle; and
            #   * a bare NAME this function's own body binds from such a call
            #     (`var c = work(5); asyncio.run(c)`), which is already a
            #     live handle by the time the statement is reached. The
            #     binding is established by `_scan_handle_vars` (create_task
            #     OR a call to a name in `_ASYNC_FN_NAMES`), threaded here as
            #     `handle_vars`; the runtime half of the same contract is
            #     `__mojo_async_run_gen`'s handle check, which raises the
            #     Python-faithful ValueError instead of reinterpreting an
            #     arbitrary int64_t as a `MojoGen *`.
            #
            # Anything else (a literal, a parameter, an arbitrary expression)
            # is still refused, because wrapping it as if it WERE a handle is
            # a genuine silent miscompile -- the raw int/whatever value
            # reinterpreted as a `MojoGenerator *` at runtime, not merely a
            # test-expectation mismatch. That refusal is honest, matching
            # every other unsupported shape in this file's own "cannot
            # compile module" convention.
            _arg = node.args[0]
            if isinstance(_arg, N.CallExpr):
                call_expr, cpre = _rewrite_asyncio_run(_arg, cvar, task_vars, local_map,
                                                       handle_vars)
                pre.extend(cpre)
                # An AssignStmt, not a VarDecl: at module scope the
                # module-global pre-scan records a plain assignment's name
                # as a `_root_globals` field and types it from the value,
                # while a VarDecl is declared as a `_toplevel` local. The
                # store then went to the field and the read to the local,
                # so `asyncio.run(main())` read an uninitialised pointer
                # ("a coroutine was expected"). Inside a function the
                # assignment binds a local exactly as before.
                pre.append(N.AssignStmt(target=_c_ident(h), value=call_expr))
                pre.append(N.ExprStmt(value=_call('__mojo_async_run_gen', [_c_ident(h)])))
            elif isinstance(_arg, N.IdentExpr) and _arg.name in (handle_vars or ()):
                # The name IS the handle: no `_start` call to emit, so
                # introduce the temp the way the `.wait()` branch below does
                # (reuse the already-live var rather than a redundant copy's
                # worth of a second binding).
                pre.append(N.AssignStmt(target=_c_ident(h), value=_c_ident(_arg.name)))
                pre.append(N.ExprStmt(value=_call('__mojo_async_run_gen', [_c_ident(h)])))
            else:
                raise RuntimeError(
                    "cannot compile module: asyncio.run(...) requires either "
                    "a bare call to a supported compiled async function, or a "
                    "name this function binds from such a call, as its "
                    "argument -- got a non-call expression that is not a "
                    "known coroutine handle, and driving it would reinterpret "
                    "an arbitrary value as a coroutine handle")
        else:
            # `<task>.wait()` -- task_expr is already a live handle (the
            # var create_task's passthrough left it bound to); reuse it
            # directly instead of introducing a redundant copy.
            task_expr = _unwrap_transfer(node.func.obj)
            pre.append(N.AssignStmt(target=_c_ident(h), value=task_expr))
            pre.append(N.ExprStmt(value=_call('__mojo_async_run_gen', [_c_ident(h)])))
        _driven = node.args[0] if _is_asyncio_run_call(node) else node.func.obj
        pre.append(N.AssignStmt(target=_c_ident(rv),
                                value=_async_result_read(
                                    _result_kind_of(_driven),
                                    _call('__mojo_gen_retval', [_c_ident(h)]))))
        return _c_ident(rv), pre
    return node, pre


def _rewrite_asyncio_run_stmts(stmts: list, cvar: str | None, task_vars: set | None = None,
                               local_map: dict | None = None, local_maps: dict | None = None,
                               handle_vars: set | None = None) -> list:
    lmaps = local_maps or {}
    lm = local_map or {}
    hv = handle_vars or set()
    out = []
    global _ASYNC_CUR_FUNC
    for s in stmts:
        if isinstance(s, N.FunctionDef):
            fn_ordinary = not getattr(s, 'is_generator', False) and not getattr(s, 'is_async', False)
            fn_task_vars = _scan_task_vars(s) if fn_ordinary else set()
            # The WIDER set `asyncio.run(<var>)` accepts: task vars PLUS vars
            # this body binds from a bare call to a supported compiled async
            # function (`var c = work(5)`). See _scan_handle_vars.
            fn_handle_vars = (frozenset(fn_task_vars) | _scan_handle_vars(s, _ASYNC_FN_NAMES)) \
                if fn_ordinary else frozenset()
            # Merge the ENCLOSING scope's already-active local_map (`lm`)
            # under this function's own entry, rather than discarding it --
            # a hoisted nested async def (`inc`) defined in one function is
            # still in lexical scope inside a FURTHER-nested sibling
            # function (`caller`) of that same enclosing function, so
            # `caller`'s own `tg.create_task(inc())` must see the same
            # qualified-`{base}_start` rename. Matches real Python lexical
            # scoping (an inner def sees every enclosing scope's bindings).
            fn_lm = {**lm, **lmaps.get(s.name, {})} if fn_ordinary else {}
            old_cur = _ASYNC_CUR_FUNC
            try:
                _ASYNC_CUR_FUNC = _cm_as_str(s.name)
                s.body = _rewrite_asyncio_run_stmts(s.body, cvar, fn_task_vars, fn_lm,
                                                      lmaps, fn_handle_vars)
            finally:
                _ASYNC_CUR_FUNC = old_cur
            out.append(s)
            continue
        tv = task_vars or set()
        if (isinstance(s, (N.AssignStmt, N.VarDecl)) and _is_create_task_call(s.value)):
            # passthrough: `var task = create_task(f(...))` -> `var task = f(...)`
            # (pass the FULL create_task(...) node, not the pre-unwrapped
            # inner call -- _rewrite_asyncio_run's own _is_create_task_call
            # branch is what applies `lm`'s qualified-name rewrite for a
            # local nested helper; skipping straight to the inner call
            # bypassed that and let a bare `wrapper()` fall through to the
            # global _generator_api dispatch instead, which collides
            # across scopes for same-named nested helpers.)
            new_val, pre = _rewrite_asyncio_run(s.value, cvar, tv, lm, handle_vars=hv)
            out.extend(pre)
            if isinstance(s, N.VarDecl):
                out.append(N.VarDecl(name=s.name, type_ann=None, value=new_val))
                _tname = s.name
            else:
                out.append(N.AssignStmt(target=s.target, value=new_val))
                _tname = s.target.name if isinstance(s.target, N.IdentExpr) else None
            # Eager task scheduling: enqueue the freshly-constructed
            # coroutine handle onto the shared scheduler ready queue so
            # sibling tasks actually run concurrently and a producer can
            # wake an already-parked consumer (bugs/COMPILE_FAIL_asyncio_
            # queues.md gap 3). A later `await <task>` parks via
            # __mojo_async_await_task instead of privately re-driving it.
            if _tname is not None:
                out.append(N.ExprStmt(value=_call('__mojo_async_task_schedule',
                                                  [_c_ident(_tname)])))
            continue
        if _declares_its_own_scope(s):
            # A nested `def` / `class` is its own function scope: pass it
            # through rather than rewriting its body with THIS coroutine's
            # context variable. See `_declares_its_own_scope`.
            out.append(s)
            continue
        if isinstance(s, N.IfStmt):
            # Guard recognition: `if asyncio.iscoroutine(x): ...` means `x`
            # is a live coroutine handle inside the `then` body (and any
            # `elif` body whose own condition is the same guard). The
            # predicate is real (`__mojo_async_iscoroutine` answers from the
            # registry), so inside the then-branch `asyncio.run(x)` needs no
            # static inference about where `x` came from.
            guard_name = None
            if _is_asyncio_awaitable_pred_call(s.condition):
                arg = s.condition.args[0]
                if isinstance(arg, N.IdentExpr):
                    guard_name = arg.name
            then_hv = (hv | {guard_name}) if guard_name else hv
            # Rewrite condition expression (may contain inner coroutine refs)
            cond_nv, cond_pre = _rewrite_asyncio_run(s.condition, cvar, tv, lm,
                                                     handle_vars=hv)
            out.extend(cond_pre)
            s.condition = cond_nv
            s.then_body = _rewrite_asyncio_run_stmts(s.then_body, cvar, tv, lm,
                                                     lmaps, then_hv)
            # Elifs: treat each as a nested IfStmt; guard from parent does NOT
            # propagate into elif conditions, but if an elif's own condition
            # is the guard, its then-body gets it (handled by recursion).
            new_elifs = []
            for elif_ in (s.elifs or []):
                elif_nv, elif_pre = _rewrite_asyncio_run(elif_, cvar, tv, lm,
                                                        handle_vars=hv)
                out.extend(elif_pre)
                new_elifs.append(elif_nv)
            s.elifs = new_elifs
            if s.else_body is not None:
                s.else_body = _rewrite_asyncio_run_stmts(s.else_body, cvar, tv, lm,
                                                        lmaps, hv)
            out.append(s)
            continue
        for k in _ast_field_names(s):
            v = getattr(s, k, None)
            if k in ('line', 'col'):
                continue
            if isinstance(v, list) and v and _looks_like_stmt_list(v):
                setattr(s, k, _rewrite_asyncio_run_stmts(v, cvar, tv, lm, lmaps, hv))
            elif isinstance(v, list):
                newv = []
                for x in v:
                    if hasattr(x, '__dict__'):
                        nx, pre = _rewrite_asyncio_run(x, cvar, tv, lm, handle_vars=hv)
                        out.extend(pre)
                        newv.append(nx)
                    else:
                        newv.append(x)
                setattr(s, k, newv)
            elif hasattr(v, '__dict__'):
                # Index the pair and keep `v` when the rewrite answers nothing: in the compiled
                # compiler `nv, pre = f(...)` produced the None box for `nv` on a node the rewrite
                # leaves alone, so EVERY module-level `v = 7` lost its value (`TODO: unknown expr
                # NoneType`).
                _rw = _rewrite_asyncio_run(v, cvar, tv, lm, handle_vars=hv)
                nv = _rw[0]
                out.extend(_rw[1])
                if nv:
                    setattr(s, k, nv)
        out.append(s)
    return out


# ── the yield / return rewrite ─────────────────────────────────────────

def _c_ident(name: str) -> N.IdentExpr:
    return N.IdentExpr(name=name)


def _call(fn_name: str, args: list) -> N.CallExpr:
    return N.CallExpr(func=_c_ident(fn_name), args=list(args))


def _exc_type_tag(name: str) -> int:
    # `_crc32_str`, NOT `zlib.crc32` (stubbed self-hosted — see its doc).
    return (gimple_ctypes._crc32_str(name) & 0x7fffffff) or 1


def _looks_like_exc_class(name: str) -> bool:
    return bool(name) and name[:1].isupper() and (
        name.endswith('Error') or name.endswith('Exception')
        or name in ('CancelledError', 'GeneratorExit', 'KeyboardInterrupt'))


def _exc_arg_to_shim_args(arg, cvar: str) -> tuple:
    """Lower a `set_exception(<arg>)` argument to the (type_tag_int,
    message_expr) pair __mojo_future_set_exception takes -- the same
    shapes `raise` lowering (gimple_gen_stmts._gen_stmt_RaiseStmt)
    recognises: `Exc("msg")`, `Exc`, or a bare bound name."""
    name = None
    msg = None
    if (isinstance(arg, N.CallExpr) and isinstance(arg.func, N.IdentExpr)):
        name = arg.func.name
        if len(arg.args) == 1 and isinstance(arg.args[0], N.StringLiteral):
            msg = arg.args[0]
    elif isinstance(arg, N.IdentExpr) and _looks_like_exc_class(arg.name):
        name = arg.name
    tag = _exc_type_tag(name) if name else 0
    if msg is None:
        msg = N.StringLiteral(value="")
    else:
        msg = _rewrite_async_expr(msg, cvar)
    return N.IntLiteral(value=tag), msg


def _box_tag(e, env) -> int:
    """Runtime tag for a nested-tuple element (see the `MOJO_TAG_*` constants
    in runtime/fire_coro_gen.c): STR=1, DOUBLE=2, LIST=3 (any container /
    tuple), NONE=4, INT=0 (default)."""
    if isinstance(e, (N.StringLiteral, N.TstringLiteral)):
        return 1
    if isinstance(e, N.FloatLiteral):
        return 2
    if isinstance(e, N.NoneLiteral):
        return 4
    if isinstance(e, N.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(e.name):
        return 4
    if isinstance(e, (N.TupleExpr, N.ListExpr, N.DictExpr, N.SetExpr)):
        return 3
    if isinstance(e, N.CallExpr):
        # `<list>(...)` / `<dict>(...)` / `<set>(...)` constructors, and an
        # unknown call — treat a known container ctor as LIST, else INT.
        if isinstance(e.func, N.IdentExpr) and e.func.name in (
                'list', 'tuple', 'set', 'frozenset', 'dict', 'List', 'Dict', 'Set'):
            return 3
        return 0
    if isinstance(e, N.MemberExpr) and isinstance(e.obj, N.IdentExpr) \
            and e.obj.name == 'self':
        v = env.get(f'self.{e.member}')
        return {'p': 1, 'd': 2}.get(v, 0)
    if isinstance(e, N.IdentExpr):
        v = env.get(e.name)
        # env values are the _yield_kind single-letter codes ('i' int, 'd'
        # double, 'p' str) — a 'p' element is a str pointer; treat a
        # container-kinded name as LIST.
        if v in ('l', 't'):
            return 3
        return {'p': 1, 'd': 2}.get(v, 0)
    return 0


def _tagged_nested_box(inner, cvar: str, kind: str, env) -> N.CallExpr:
    """Build `__mojo_tuple_box_tag_{K}(tag0, word0, tag1, word1, ...)` for a
    nested-tuple element `inner` (see runtime/fire_coro_gen.c's `MOJO_TAG_*`
    constants and `mojo_tagged_*` readers)."""
    args = []
    for e in inner.elements:
        t = _box_tag(e, env)
        args.append(N.IntLiteral(value=t))
        rev = _rewrite_expr(e, cvar, kind, env)
        if t == 2:
            # a double's raw word must be its IEEE bits, not a value cast
            args.append(_call('mojo_double_bits', [rev]))
        else:
            args.append(rev)
    return _call(f'__mojo_tuple_box_tag_{len(inner.elements)}', args)


def _rewrite_expr(node, cvar: str, kind: str, env: dict = None):
    """Recursively replace YieldExpr with a call to the kind-specific yield
    shim. Returns the (possibly new) node."""
    env = env or {}
    if node is None or not hasattr(node, '__dict__'):
        return node
    if isinstance(node, N.YieldExpr):
        if kind == 'tuple' and isinstance(node.value, N.TupleExpr):
            els = []
            for e in node.value.elements:
                if isinstance(e, N.TupleExpr):
                    els.append(_tagged_nested_box(e, cvar, kind, env))
                elif _is_none_slot(e):
                    # A None slot is boxed, not stored as 0: the tuple's list
                    # records the slot as kind 'n' (mojo_list_append_word), so a
                    # consumer reads None back and `== None` holds.
                    els.append(_call('mojo_box_none', []))
                else:
                    # A string or double slot is boxed by its kind, so the tuple
                    # records it (mojo_list_append_word reads the box's kind). A raw
                    # pointer or raw double bits were recorded as an int, and a
                    # consumer printed a string as its address.
                    _t = _box_tag(e, env)
                    _rev = _rewrite_expr(e, cvar, kind, env)
                    if _t == 1:
                        els.append(_call('mojo_box_from_str', [_rev]))
                    elif _t == 2:
                        els.append(_call('mojo_box_from_double', [_rev]))
                    else:
                        els.append(_rev)
            boxed = _call(f'__mojo_tuple_box_{len(els)}', els)
            return _call('__mojo_coro_yield_i', [_c_ident(cvar), boxed])
        val = (_rewrite_expr(node.value, cvar, kind, env) if node.value is not None
               else N.IntLiteral(value=0))
        if kind == 'w':
            # tagged word: box a float / bool / None by ITS static kind so the
            # consumer can tell it from an int
            if _is_none_yield(node):
                val = _call('mojo_box_none', [])
            else:
                _sk = _yield_kind(node.value, env) if node.value is not None else 'i'
                if _sk == 'd':
                    val = _call('mojo_box_from_double', [val])
                elif _sk == 'b':
                    val = _call('mojo_box_from_bool', [val])
        call = _call(_yield_shim(kind), [_c_ident(cvar), val])
        if kind == 'd':
            # `x = yield <double>`: the shim returns the raw int64_t slot
            # (that IS the channel), so the sent value has to be
            # reinterpreted as the double it was bit-cast into on the way
            # in. Without this the local bound the raw bits — observed as
            # `g.send(3.0)` making the body compute on 9.2e+18.
            return _call('__mojo_gen_send_d', [call])
        return call
    for k in _ast_field_names(node):
        v = getattr(node, k, None)
        if k in ('line', 'col'):
            continue
        if isinstance(v, list):
            setattr(node, k, [_rewrite_expr(x, cvar, kind, env) if hasattr(x, '__dict__') else x
                              for x in v])
        elif hasattr(v, '__dict__'):
            setattr(node, k, _rewrite_expr(v, cvar, kind, env))
    return node


_yf_counter = [0]


def _rewrite_stmts(stmts: list, cvar: str, kind: str, env=None) -> list:
    out = []
    for s in stmts:
        if isinstance(s, N.ReturnStmt):
            if s.value is not None:
                out.append(N.ExprStmt(value=_call(SETRET_SHIM,
                                                  [_c_ident(cvar), _rewrite_expr(s.value, cvar, kind, env)])))
            out.append(N.ReturnStmt(value=None))
            continue
        if isinstance(s, N.ExprStmt) and isinstance(s.value, N.YieldFromExpr):
            # bare `yield from it`  ->  for __yfN in it: __mojo_coro_yield_k(__c, __yfN)
            # the ordinary codegen lowers the for-loop over `it` (another
            # generator, a list, a range, ...); if `it` is itself a
            # stack-switch generator this just nests coroutine calls on
            # separate stacks -- no special handling.
            _yf_counter[0] += 1
            tgt = f'__yf{_yf_counter[0]}'
            it = _rewrite_expr(s.value.value, cvar, kind, env)
            out.append(N.ForStmt(
                target=tgt, iterable=it,
                body=[N.ExprStmt(value=_call(_yield_shim(kind),
                                             [_c_ident(cvar), _c_ident(tgt)]))],
                else_body=None, is_async=False))
            continue
        if isinstance(s, N.TryStmt):
            for h in (s.handlers or []):
                h.body = _rewrite_stmts(h.body, cvar, kind, env)
        # recurse into compound-statement bodies
        if _declares_its_own_scope(s):
            # A nested `def` / `class` is its own function scope: pass it
            # through rather than rewriting its body with THIS coroutine's
            # context variable. See `_declares_its_own_scope`.
            out.append(s)
            continue
        for k in _ast_field_names(s):
            v = getattr(s, k, None)
            if k in ('line', 'col'):
                continue
            if isinstance(v, list) and v and all(hasattr(x, '__dict__') for x in v) \
                    and _looks_like_stmt_list(v):
                setattr(s, k, _rewrite_stmts(v, cvar, kind, env))
            elif isinstance(v, list):
                setattr(s, k, [_rewrite_expr(x, cvar, kind, env) if hasattr(x, '__dict__') else x for x in v])
            elif hasattr(v, '__dict__'):
                setattr(s, k, _rewrite_expr(v, cvar, kind, env))
        out.append(s)
    return out


def _is_stmt_node(x) -> bool:
    """One statement node? A LITERAL tuple of classes, inline: the old
    module-level `_STMT_TYPES = tuple(getattr(N, nm) for nm in ...)` was
    built at import time out of names, which the compiled compiler cannot
    evaluate -- `isinstance(x, _STMT_TYPES)` lowered to
    `mojo_isinstance_p(x, 0)`, False for everything, so no coroutine rewrite
    in the stage2 binary ever recognised a statement list."""
    return isinstance(x, (
        N.AssignStmt, N.AugAssignStmt, N.MultiAssignStmt, N.VarDecl, N.ExprStmt,
        N.ReturnStmt, N.RaiseStmt, N.BreakStmt, N.ContinueStmt, N.PassStmt,
        N.AssertStmt, N.IfStmt, N.WhileStmt, N.ForStmt, N.WithStmt, N.TryStmt,
        N.MatchStmt, N.FunctionDef, N.ImportStmt, N.FromImportStmt,
        N.GlobalStmt, N.NonlocalStmt, N.DelStmt, N.StructDef))


def _looks_like_stmt_list(v: list) -> bool:
    for x in v:
        if not _is_stmt_node(x):
            return False
    return True


def _declares_its_own_scope(s) -> bool:
    """True for a statement that opens a FUNCTION or CLASS SCOPE of its own,
    so a coroutine rewrite must pass it through untouched.

    Every `_rewrite_*_stmts` in this file recurses into a statement's
    attributes looking for nested statement lists, and the test it uses —
    "is this a list of statements?" — is answered by `_looks_like_stmt_list`,
    whose `_is_stmt_node` includes BOTH `FunctionDef` and `StructDef`. So a
    nested `def`'s body and a nested `class`'s `methods` list were rewritten
    with the ENCLOSING coroutine's context variable: their `return e` became
    `__mojo_gen_set_return(__c, e); return`, and their `yield e` /
    `await e` became this coroutine's yield/await. Both are wrong, and both
    are silent — `__c` is not in scope in a nested def, so it read through
    the `ct param or undeclared` fallback as a hard 0:

        def gen(n):
            def helper(x):
                return x * 2
            yield helper(3)

    printed `0` for CPython's `6`.

    The class half only became reachable once a nested `class` had methods to
    rewrite at all — before that, `module_gen._gmi_hoist_nested_structs`
    did not exist and a class declared inside a function had no layout and
    no emitted methods (bugs/CODEGEN_class_defined_inside_a_function_has_no_
    methods.md). So the two bugs shared one cause and this predicate is the
    one place that says so.
    """
    return isinstance(s, (N.FunctionDef, N.StructDef))


# ── lowering ───────────────────────────────────────────────────────────

def _dotted_name(expr) -> str | None:
    """`a.b.c` as the string 'a.b.c' for a plain name or attribute chain, or
    None for anything else (a call, a subscript, ...)."""
    if isinstance(expr, N.IdentExpr):
        return _cm_as_str(expr.name)
    if isinstance(expr, N.MemberExpr):
        _base = _dotted_name(expr.obj)
        if _base is None:
            return None
        return _base + '.' + _cm_as_str(expr.member)
    return None


def _module_literal_env(stmts: list) -> dict:
    """name -> literal kind for every module-level name whose ONE binder in the
    module is a literal, as the caller env of a module-level call.

    The answer is the same single-binder rule `_static_env` applies to a
    function's locals, over the module census (`literal_bindings`): a name
    with a second binder, a parameter, a non-literal binder or a wildcard
    import has no entry, and `_argkind` treats that identifier as the hole it
    was before this env existed."""
    mod_index = binding_index(stmts)
    env: dict = {}
    for name in mod_index:
        if name == '*':
            continue
        k = _literal_kind(unique_literal_value(name, {}, mod_index))
        if k is not None:
            env[name] = k
    return env


def _argkind(expr, caller_env: dict | None = None) -> str | tuple | None:
    """Static yield-C-kind of a call ARGUMENT expression, or None when it
    can't be told purely syntactically. Literals, a unary +/- of a literal,
    a numeric/string constructor call, a call to a same-module function with
    a scalar return annotation, and (via `caller_env`, a _static_env of the
    calling function) a bare identifier / self.<field> reference.

    A `('list', <elem kind>)` answer is load-bearing rather than decorative,
    and it is what closes most of the "call site the static scan could not
    type" holes that `_scan_callsite_param_kinds` now treats as conflicts.
    Two shapes produce it, and both used to record a `None` instead:

      * a homogeneous list LITERAL, `rows([1.5, 2.5])`. The
        `isinstance(k, str)` filter that used to sit above dropped the tuple
        on the floor and fell through to `_yield_kind`, which cannot type a
        whole list either -- so `def rows(data): for r in data: yield r`
        printed the two floats' raw IEEE-754 bit patterns as 19-digit
        integers, because the yield slot took the int64_t default.
      * a bare IDENTIFIER the caller's env already types as a list, `g(xs)`
        where `xs = [1, 2, 3]`. `_yield_kind`'s IdentExpr arm deliberately
        answers None for a container (a whole list has no scalar slot kind),
        which is right for a YIELD and wrong for a PARAMETER: the
        parameter's consumer is `for r in data:` / `d[0]`, and both of those
        read the `('list', k)` entry.

    See CODEGEN_coro_yield_kind_unresolved_callsite."""
    k = _literal_kind(expr)
    # Truthiness (a kind is a non-empty str or tuple; None is the hole), not
    # `isinstance(k, (str, tuple))`: `_literal_kind` answers a `str | tuple | None`
    # word, and an isinstance on that is false for a str compiled -- every literal
    # call-site argument then fell through to a hole.
    if k:
        return k
    if isinstance(expr, N.UnaryOp) and expr.op in ('-', '+'):
        return _argkind(expr.operand, caller_env)
    if isinstance(expr, N.CallExpr) and isinstance(expr.func, N.IdentExpr):
        return _callee_return_kind(expr, caller_env)
    # `is not None`, not truthiness: an EMPTY caller env is still a caller
    # env, and every shape below is answered from the EXPRESSION alone when
    # the env has nothing to add. Gating on truthiness instead made
    # `_argkind(x, {})` disagree with `_argkind(x, {'anything': 'i'})` for
    # the same `x` -- e.g. a `n - step` argument read as 'i' (via
    # `_yield_kind`'s own documented "can't tell, treat as int" convention)
    # in a function that happens to have one typed local, and as a HOLE in
    # one that does not. A hole is now a refusal, so that inconsistency
    # became a difference between compiling and refusing.
    if caller_env is None:
        return None
    v = caller_env.get(expr.name) if isinstance(expr, N.IdentExpr) else None
    if isinstance(v, tuple) and v[0] == 'list':
        return v
    return _yield_kind(expr, caller_env)


def _container_facts_of(expr, env: dict | None = None):
    """`(container C type, dict VALUE C type or None)` an argument expression
    provably holds, or None.

    The CONTAINER half of `_argkind`, for `_CALLSITE_PARAM_CONTAINERS`: a
    `list`/`tuple`/`set`/`dict` display is decidable on its own syntax, and a
    bare name defers to the caller's `_static_env` (which types list and dict
    literals). `_argkind`'s `('list', k)` answer is the last fallback, so this
    cannot be narrower than the element contract it rides beside.

    The second slot is the dict's VALUE ctype (`char *` for the string-keyed
    literal maps this tree builds by hand), which is the separate answer a
    `d[k]` read needs: without it the dict subscript falls back to a boxed /
    repr slot and an f-string prints `'1'` for `1`.
    """
    if isinstance(expr, (N.ListExpr, N.TupleExpr)):
        return ('MojoList *', None)
    if isinstance(expr, N.SetExpr):
        return ('MojoSet *', None)
    if isinstance(expr, N.DictExpr):
        dk = _dict_literal_kind(expr)
        vct = None
        if isinstance(dk, tuple) and len(dk) == 3 and dk[2] in _KIND_CTYPE:
            vct = _KIND_CTYPE[dk[2]]
        return ('MojoDict *', vct)
    if isinstance(expr, N.IdentExpr) and env is not None:
        v = env.get(expr.name)
        if isinstance(v, tuple) and len(v) >= 2:
            if v[0] == 'list':
                return ('MojoList *', None)
            if v[0] == 'dict':
                vct = None
                if len(v) >= 3 and isinstance(v[2], str) and v[2] in _KIND_CTYPE:
                    vct = _KIND_CTYPE[v[2]]
                return ('MojoDict *', vct)
    k = _argkind(expr, env)
    if isinstance(k, (tuple, list)) and len(k) == 2 and k[0] == 'list':
        return ('MojoList *', None)
    return None


def _forwarded_param_arg_ids(fn: N.FunctionDef) -> set:
    """ids of the bare-identifier arguments of `fn`'s OWN recursive calls
    that forward one of `fn`'s own parameters UNCHANGED into the same
    parameter slot (`yield from self._find_body(subpart, preferencelist)`).

    Such an argument's kind IS the parameter's kind — a fixpoint, not
    evidence about it. Recorded as an observation it is a permanent hole:
    the caller's env types the parameter from the very contract being
    computed, so the hole survives every pass and poisons the unanimous
    evidence from the real call sites (`_find_body`'s `preferencelist`
    stayed unresolved though every external site passes a tuple of
    strings). The scan skips these arguments entirely; the parameter's
    kind is decided by the non-recursive sites, exactly as if the
    recursive call were not there."""
    out = set()
    params = getattr(fn, 'params', None) or []
    _drop = 1 if params and _cm_as_str(params[0][0]) in ('self', 'cls') else 0
    callee_params = params[_drop:]
    _fnname = _cm_as_str(getattr(fn, 'name', ''))
    for n in _walk(fn):
        if not isinstance(n, N.CallExpr):
            continue
        f = n.func
        _self_call = (
            (isinstance(f, N.IdentExpr) and _cm_as_str(f.name) == _fnname)
            or (isinstance(f, N.MemberExpr)
                and _cm_as_str(f.member) == _fnname
                and isinstance(f.obj, N.IdentExpr)
                and _cm_as_str(f.obj.name) in ('self', 'cls')))
        if not _self_call:
            continue
        for i, a in enumerate(getattr(n, 'args', []) or []):
            if i >= len(callee_params):
                break
            if isinstance(a, N.IdentExpr) \
                    and _cm_as_str(a.name) == _cm_as_str(callee_params[i][0]):
                out.add(id(a))
        for _kn, _a in (getattr(n, 'kwargs', None) or []):
            if isinstance(_a, N.IdentExpr) and _cm_as_str(_a.name) == _cm_as_str(_kn):
                out.add(id(_a))
    return out


def _list_narrowed_recursive_args(fn: N.FunctionDef) -> set:
    """ids of the bare-identifier arguments of `fn`'s OWN recursive calls that
    a dominating `if isinstance(NAME, list):` proves are lists.

    The recursive call `walk(sub)` inside `if isinstance(sub, list):` is the
    shape that used to refuse: `sub` is bound from `getattr(st, f, None)`, so
    the static scan cannot type it, and the untypable argument recorded a
    hole that made the generator's yielded parameter `xs` ambiguous -- even
    though the guard proves the argument is a list, the same container kind as
    the non-recursive call sites that pass `xs` a list literal. The narrowing
    is only sound when the guarded branch never rebinds NAME, so a branch
    that does (an assignment or a `for` target) proves nothing and is
    skipped. Only the name's own type is established here: the element kind
    stays unknown, which is why the caller records `('list', None)`, not a
    concrete element kind."""
    out = set()
    for n in _walk(fn):
        if not isinstance(n, N.IfStmt):
            continue
        c = n.condition
        if not (isinstance(c, N.CallExpr) and isinstance(c.func, N.IdentExpr)
                and c.func.name == 'isinstance' and len(c.args) == 2
                and isinstance(c.args[0], N.IdentExpr)
                and isinstance(c.args[1], N.IdentExpr)
                and c.args[1].name == 'list'):
            continue
        guarded = c.args[0].name
        body_nodes = []
        for s in n.then_body:
            body_nodes.extend(_walk(s))
        rebound = False
        for m in body_nodes:
            if isinstance(m, N.AssignStmt) and isinstance(m.target, N.IdentExpr) \
                    and m.target.name == guarded:
                rebound = True
            elif isinstance(m, N.ForStmt) and guarded in for_target_names(m.target):
                rebound = True
        if rebound:
            continue
        for m in body_nodes:
            if not (isinstance(m, N.CallExpr) and isinstance(m.func, N.IdentExpr)
                    and m.func.name == fn.name):
                continue
            for a in m.args:
                if isinstance(a, N.IdentExpr) and a.name == guarded:
                    out.add(id(a))
    return out


def _kind_text(v) -> str:
    """A content text for one registry value (a kind str, a `('list', k)` tuple or a name)."""
    if isinstance(v, tuple):
        return 'T' + str(v)
    if not v:
        return '?'
    return _cm_as_str(v)


def _callsite_tables_signature() -> str:
    """A canonical TEXT of the four call-site registries, for the fixpoint test.

    The loop used to compare `{k: dict(v) ...}` structures with `==`. Compiled, that
    compares dicts of sets of TUPLES by address, so it was never equal, the driver always
    hit `_CALLSITE_MAX_PASSES`, and its documented "not trusted" fallback recorded EVERY
    unannotated generator parameter as a conflict (funcs_22: `n_conflict_gens=3` where the
    reference has 1, so no generator was refused). Keys and members are sorted so the text
    does not depend on set order."""
    out: str = ''
    kn: list = sorted(_CALLSITE_PARAM_KINDS)
    for g in kn:
        row: dict = _CALLSITE_PARAM_KINDS[g]
        for p in sorted(row):
            out = out + 'K:' + _cm_as_str(g) + '.' + _cm_as_str(p) + '=' + _kind_text(row[p]) + ';'
    cn: list = sorted(_CALLSITE_PARAM_CONFLICTS)
    for g in cn:
        names: set = _CALLSITE_PARAM_CONFLICTS[g]
        for p in sorted(names):
            out = out + 'C:' + _cm_as_str(g) + '.' + _cm_as_str(p) + ';'
    hn: list = sorted(_CALLSITE_PARAM_HOLE_ONLY)
    for g in hn:
        hnames: set = _CALLSITE_PARAM_HOLE_ONLY[g]
        for p in sorted(hnames):
            out = out + 'H:' + _cm_as_str(g) + '.' + _cm_as_str(p) + ';'
    pn: list = sorted(_PLAIN_CALLSITE_PARAM_KINDS)
    for g in pn:
        prow: dict = _PLAIN_CALLSITE_PARAM_KINDS[g]
        for p in sorted(prow):
            out = out + 'P:' + _cm_as_str(g) + '.' + _cm_as_str(p) + '=' + _kind_text(prow[p]) + ';'
    return out


def _is_list_hole_key(key: str) -> bool:
    """`key` (from `_kind_key`) names the `('list', None)` hole; a compiled None prints as 0."""
    return key == "T('list', None)" or key == "T('list', 0)"


def _kind_key(k) -> str:
    """A content key for one call-site kind, computed where the kind is FRESH (at the
    point it is recorded). Elements read back out of a compiled `set` are boxed words:
    `isinstance(k, tuple)` is False for them and a tuple hashes by address, so two equal
    `('list', 'i')` observations counted twice and a `('list', None)` hole was never
    recognised beside a concrete list kind (funcs_22 `windows.seq`: reference n=2, binary
    n=3, so a unanimous slot looked conflicted and the generator was judged eligible)."""
    if isinstance(k, tuple):
        # The tuple's REPR, not `k[0]`/`k[1]`: compiled, an index read of an untyped tuple
        # answers an empty string, so every tuple kind keyed as ':' and `('list', 'p')`
        # merged into `('list', 'i')` (funcs_22 `take_every.items`, T9 slot_add key=:).
        return 'T' + str(k)
    if not k:
        return '?'
    return _cm_as_str(k)


def _merge_list_holes(kinds: set) -> set:
    """Fold a `('list', None)` observation (a list of unknown element kind,
    from `_list_narrowed_recursive_args`) into a concrete `('list', k)` that
    the same parameter's other call sites pass: both are the same container
    word, and the concrete element kind is the one the parameter's body is
    typed by. With no concrete list observation the `('list', None)` stays
    and the slot is refused as before."""
    # The hole test is truthiness, not `is not None`, and the tag test is a content test
    # (`startswith`), not `==`: compiled, a `None` element is the word 0 and `==` on two
    # runtime strings compares addresses, so the `('list', None)` hole was never recognised,
    # survived beside the concrete `('list', 'i')`, and the slot looked conflicted
    # (funcs_22 `windows.seq`: reference n=2, binary n=3).
    concrete = False
    for k in kinds:
        if isinstance(k, tuple) and _cm_as_str(k[0]).startswith('list') and k[1]:
            concrete = True
    if not concrete:
        return kinds
    out = set()
    for k in kinds:
        if isinstance(k, tuple) and _cm_as_str(k[0]).startswith('list') and not k[1]:
            continue
        out.add(k)
    return out


def _add_target_names(t, names: set) -> None:
    """Collect the names a binding target assigns (`x`, `a, (b, c)`)."""
    if isinstance(t, str):
        names.add(t)
    elif isinstance(t, N.IdentExpr):
        names.add(t.name)
    elif isinstance(t, N.TupleExpr):
        for e in t.elements:
            _add_target_names(e, names)


def _scope_bound_names(fn: N.FunctionDef) -> set:
    """Every name `fn`'s own scope binds: its parameters, and every target of
    an assignment, `for`, `with ... as`, `except ... as`, walrus, comprehension
    or nested `def` in its body. A superset is the safe direction: a name
    wrongly counted as bound loses its outer kind, which is a hole (a refusal),
    never a wrong kind. (Imports inside a nested def are not counted.)"""
    names: set = set()
    for pp in getattr(fn, 'params', []):
        names.add(pp[0] if isinstance(pp, (tuple, list)) else pp)
    for n in _walk(fn):
        if n is fn:
            continue
        if isinstance(n, N.FunctionDef):
            names.add(n.name)
        elif isinstance(n, N.VarDecl):
            names.add(n.name)
        elif isinstance(n, N.WalrusExpr):
            names.add(n.name)
        elif isinstance(n, N.ExceptHandler) and n.name:
            names.add(n.name)
        elif isinstance(n, N.WithItem) and n.alias is not None:
            _add_target_names(n.alias, names)
        elif isinstance(n, N.MultiAssignStmt):
            for t in n.targets:
                _add_target_names(t, names)
        if hasattr(n, 'target') and not isinstance(n, N.FunctionDef):
            _add_target_names(n.target, names)
    return names


def _nested_scope_env(parent_env: dict, fn: N.FunctionDef, sdef=None) -> dict:
    """The env for the body of a nested def `fn`: the enclosing scope's env
    (its captured names keep their kinds), minus every name `fn` rebinds,
    overlaid with `fn`'s own `_static_env` (its params' call-site kinds and
    its own annotated/literal locals). A name `fn` rebinds with no kind of
    its own is therefore absent, not the outer scope's kind."""
    bound = _scope_bound_names(fn)
    env = {k: v for k, v in parent_env.items() if k not in bound}
    env.update(_static_env(fn, sdef))
    return env


def _nested_plain_defs_for_scan(stmts: list) -> list:
    """The nested ORDINARY defs (not generators, not async) whose call sites
    the call-site scan may record, by bare name. A nested def is registered
    only when its name can be told apart by that name alone:

      * it is the ONLY def of that name in the module (the call-site tables
        are keyed by bare name, so two defs sharing one would merge their
        evidence);
      * the name is never used as a VALUE (`return inner`, `g = inner`) and
        never as a member (`obj.inner`), since a call through any other
        spelling is not an observation this scan can see -- a value that
        escapes and is called later would otherwise be ignored and its
        param typed from the direct calls alone.
    """
    all_defs: list = []
    top_ids: set = set()
    call_funcs: set = set()
    for s in stmts:
        if isinstance(s, N.FunctionDef):
            top_ids.add(id(s))
        elif isinstance(s, N.StructDef):
            for m in s.methods:
                if isinstance(m, N.FunctionDef):
                    top_ids.add(id(m))
        for n in _walk(s):
            if isinstance(n, N.FunctionDef):
                all_defs.append(n)
            elif isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr):
                call_funcs.add(id(n.func))
    counts: dict = {}
    for d in all_defs:
        counts[d.name] = counts.get(d.name, 0) + 1
    used_otherwise: set = set()
    for s in stmts:
        for n in _walk(s):
            if isinstance(n, N.IdentExpr):
                if id(n) not in call_funcs:
                    used_otherwise.add(n.name)
            elif isinstance(n, N.MemberExpr):
                used_otherwise.add(n.member)
    out: list = []
    for d in all_defs:
        if id(d) in top_ids or getattr(d, 'is_generator', False) \
                or getattr(d, 'is_async', False):
            continue
        if counts.get(d.name, 0) != 1 or d.name in used_otherwise:
            continue
        out.append(d)
    return out


def _statically_false(cond) -> bool:
    """A condition that is a literal false value, so its branch never runs."""
    if isinstance(cond, N.BoolLiteral):
        return not bool(getattr(cond, 'value', False))
    if isinstance(cond, N.IntLiteral):
        return getattr(cond, 'value', 1) == 0
    if isinstance(cond, N.NoneLiteral):
        return True
    if isinstance(cond, N.StringLiteral):
        return getattr(cond, 'value', 'x') == ''
    return False


def _dead_branch_calls(stmts, out: set) -> None:
    """Call nodes under a statically-false branch, collected by identity.

    A call in `if False:` is never executed, so it is not evidence for the
    generator's fixed C value slot. Counting it turned `two_step(None)` in
    funcs/21's dead branch into an untypable hole and REFUSED the whole
    module, though every live call site passed an int.
    """
    for st in (stmts or []):
        # A dead ternary can sit inside any expression statement, not just a
        # branch: `print(f(...) if False else "x")` is the funcs/21 shape. One walk of each
        # top-level statement's whole subtree finds every such ternary under it, so the recursion in
        # `_dead_branch_walk` does not repeat it per nested statement (that re-walked a statement's
        # subtree once per nesting level, building a full node list each time).
        _dead_ternary_calls(st, out)
    _dead_branch_walk(stmts, out)


def _dead_branch_walk(stmts, out: set) -> None:
    """The branch-structure half of `_dead_branch_calls`: calls under a statically-false `if`/`while`."""
    for st in (stmts or []):
        if isinstance(st, N.IfStmt):
            if _statically_false(st.condition):
                _collect_call_ids(st.then_body, out)
            else:
                _dead_branch_walk(st.then_body, out)
            for _cond, _body in (getattr(st, 'elifs', None) or []):
                if _statically_false(_cond):
                    _collect_call_ids(_body, out)
                else:
                    # An `elif` body is a (cond, body) TUPLE in `elifs`, which `_walk` does not
                    # descend into, so the ternary scan of the enclosing statement never saw it:
                    # take the full entry point, which scans each of its statements.
                    _dead_branch_calls(_body, out)
            _dead_branch_walk(getattr(st, 'else_body', None), out)
        elif isinstance(st, N.WhileStmt):
            if _statically_false(st.condition):
                _collect_call_ids(getattr(st, 'body', None), out)
            else:
                _dead_branch_walk(getattr(st, 'body', None), out)
        elif isinstance(st, N.ForStmt):
            _dead_branch_walk(getattr(st, 'body', None), out)
        elif isinstance(st, N.FunctionDef):
            continue
        else:
            for _attr in ('body', 'then_body', 'else_body', 'finalbody'):
                _sub = getattr(st, _attr, None)
                if isinstance(_sub, list):
                    _dead_branch_walk(_sub, out)


def _dead_ternary_calls(node, out: set) -> None:
    """Calls in the dead arm of `A if False else B` anywhere under `node`."""
    for n in _walk(node):
        if isinstance(n, N.TernaryExpr) and _statically_false(n.condition):
            for _c in _walk(getattr(n, 'then_val', None)):
                if isinstance(_c, N.CallExpr):
                    out.add(id(_c))


def _collect_call_ids(stmts, out: set) -> None:
    """Every CallExpr id in `stmts`, including nested control flow.

    The dead arm of `A if False else B` is collected too: funcs/21 spells
    its untypable call site that way, not as an `if False:` statement.
    """
    for _st in (stmts or []):
        for n in _walk(_st):
            if isinstance(n, N.TernaryExpr) and _statically_false(n.condition):
                for _c in _walk(getattr(n, 'then_val', None)):
                    if isinstance(_c, N.CallExpr):
                        out.add(id(_c))
            elif isinstance(n, N.CallExpr):
                out.add(id(n))


def _kind_is_pointer_word(kind) -> bool:
    """A call-site kind whose VALUE is pointer bits, whatever it points at."""
    if kind in ('p', 'w'):
        return True
    return isinstance(kind, tuple) and kind and kind[0] in (
        'list', 'dict', 'set', 'tuple')


# What a module of the import closure can contribute to ANOTHER module's coroutine scans, taken once per
# module instead of once per module that lowers after it. `lower` is called for every module of a
# whole-program compile with every module compiled before it as `closure_stmts`, and
# `_scan_callsite_param_kinds` / `_register_async_result_kinds` each walked ALL of them: quadratic in the
# closure (a 184-module compile walked ~5M nodes per module late in the order, none of it ever freed).
# The two facts below are everything those walks look for in a module that is not the one being lowered.
# Keyed by the list's identity, which `_CM_HOLD` keeps from being reused; the length guards a list that
# grew since (a lifted def appended in place).
_CM_HOLD: dict = {}
_CM_LEN: dict = {}
_CM_ASYNC: dict = {}
_CM_CALLED: dict = {}


def _cm_facts(sub) -> str:
    key = str(id(sub))
    if key in _CM_HOLD and _CM_LEN.get(key, -1) == len(sub):
        return key
    has_async = 0
    called: set = set()
    for _s in sub:
        for _n in _walk(_s):
            if isinstance(_n, N.FunctionDef):
                if getattr(_n, 'is_async', False):
                    has_async = 1
            elif isinstance(_n, N.CallExpr):
                _f = _n.func
                if isinstance(_f, N.MemberExpr):
                    called.add(_cm_as_str(_f.member))
    _CM_HOLD[key] = sub
    _CM_LEN[key] = len(sub)
    _CM_ASYNC[key] = has_async
    _CM_CALLED[key] = ',' + ','.join(sorted(called)) + ','
    return key


def _cm_has_async(sub) -> bool:
    return _CM_ASYNC[_cm_facts(sub)] == 1


def _cm_calls_member_in(sub, names) -> bool:
    called: str = _cm_as_str(_CM_CALLED[_cm_facts(sub)])
    for _nm in names:
        if (',' + _cm_as_str(_nm) + ',') in called:
            return True
    return False


def _scan_facts(env, key: str) -> dict:
    """The callable-facts dict `env` carries under `key`, or an empty dict.

    `in` + an indexed read, never `env.get(key)`: a `.get()` miss is a truthy
    BOX in the self-hosted compiler, which the callers then took for the facts
    dict and indexed (a SIGSEGV in `_visit_call`'s `dict_slot_boxed`)."""
    facts: dict = {}
    if isinstance(env, dict):
        if key in env:
            facts = env[key]
    return facts


def _scan_fnref(env, key: str, name: str) -> str:
    """The registered callee the facts in `env` resolve the local/parameter
    `name` to, or '' when they resolve it to none."""
    facts = _scan_facts(env, key)
    if 'fnref' in facts:
        refs: dict = facts['fnref']
        if name in refs:
            _hit: str = _cm_as_str(refs[name])
            return _hit
    return ''


def _scan_var_facts(env, key: str) -> dict:
    """The `var` half of `_scan_facts` (`*`/`**` parameter names -> entries)."""
    facts = _scan_facts(env, key)
    out: dict = {}
    if 'var' in facts:
        out = facts['var']
    return out


def _scan_callsite_param_kinds(stmts: list, closure_stmts: list = (),
                               module_name: str | None = None) -> None:
    """Populate `_CALLSITE_PARAM_KINDS` (generators / async defs),
    `_CALLSITE_PARAM_CONFLICTS` (the same, minus the resolvable cases) and
    `_PLAIN_CALLSITE_PARAM_KINDS` (ordinary `def`s) from a whole-module scan
    of every call, mapping each unannotated positional (or keyword) parameter
    to the unanimous static kind of the arguments passed for it across all
    call sites. See each registry's docstring.

    Generators and ordinary functions are collected by the same
    `_record`/`_visit_call` pair and separated only at classification time,
    because the classification differs in exactly one respect: a conflict is
    a REFUSAL for a generator (its value slot has one fixed C type) and
    simply a non-answer for an ordinary function (whose parameter types come
    from GimpleGen's own inference later), so only the generator half records
    one. What the ordinary half buys is the ENCLOSING function's params: a
    synthesized generator-expression body is a module-level generator called
    with its enclosing function's own unannotated parameters
    (`(x * k for x in ...)` in `def scaled(k)` lowers to `__genexp_0(k)`), so
    without it that call is an untypable hole -- and a hole is now a
    refusal."""
    # callee name -> [(pname, pann), ...] (receiver dropped for methods)
    gen_params: dict[str, list] = {}
    # the same, for ordinary defs, and the names in each
    plain_params: dict[str, list] = {}
    gen_names: set = set()
    plain_names: set = set()

    # The FunctionDef itself, next to its param list: `_visit_call` needs the
    # callee's OWN `kwonly` names to know how many of its parameters a
    # positional `*spread` can reach, and the param list alone cannot say
    # (there is no per-parameter position marker on it).
    gen_fdefs: dict = {}
    plain_fdefs: dict = {}

    def _record(fd, drop_self):
        ps = fd.params[1:] if drop_self else fd.params
        gen_params.setdefault(fd.name, list(ps))
        gen_fdefs.setdefault(fd.name, fd)
        gen_names.add(fd.name)

    def _record_plain(fd, drop_self):
        ps = fd.params[1:] if drop_self else fd.params
        plain_params.setdefault(fd.name, list(ps))
        plain_fdefs.setdefault(fd.name, fd)
        plain_names.add(fd.name)

    for s in stmts:
        if isinstance(s, N.FunctionDef):
            if getattr(s, 'is_generator', False) or getattr(s, 'is_async', False):
                _record(s, drop_self=False)
            else:
                _record_plain(s, drop_self=False)
        if isinstance(s, N.StructDef):
            for m in s.methods:
                if not isinstance(m, N.FunctionDef):
                    continue
                _drop = bool(m.params) and _cm_as_str(m.params[0][0]) in ('self', 'cls')
                if getattr(m, 'is_generator', False) or getattr(m, 'is_async', False):
                    _record(m, drop_self=_drop)
                else:
                    _record_plain(m, drop_self=_drop)
    # Nested ordinary defs whose name is unambiguous and only ever called:
    # `def outer(...): def inner(fn): return walk(fn)` needs `inner`'s own
    # call sites recorded, or `fn` -- and so `walk`'s slot -- is a hole.
    for _nd in _nested_plain_defs_for_scan(stmts):
        _record_plain(_nd, drop_self=False)
    # Classes THIS module defines, name -> method names. The closure walk
    # below uses it to recognise a call on an INSTANCE of one of them
    # (`stack.push_async_callback(...)` where `stack` was bound to
    # `AsyncExitStack()` in the importing module): the receiver is a local
    # variable, not the module, so the module-qualified spelling check in
    # `_closure_callee` cannot see it, and without it the evidence that call
    # carries -- a callable value and its literal arguments, forwarded by
    # the method into the callable -- never reaches the callable's own
    # parameters when the defining module is reached through an import.
    _own_class_methods: dict = {}
    for _s in stmts:
        if isinstance(_s, N.StructDef):
            _cm_names: set = set()
            for _m in _s.methods:
                if isinstance(_m, N.FunctionDef):
                    _cm_names.add(_cm_as_str(_m.name))
            _own_class_methods[_cm_as_str(_s.name)] = _cm_names
    # Callees DEFINED in a closure module (an importer), by bare name:
    # top-level defs only, and only names this module does not itself
    # define (its own def wins, as everywhere in this scan). A callable
    # value handed INTO this module (`push_async_callback(on_exit, ...)`)
    # and called back through a parameter (`await callback(*args)`)
    # can then be typed from the closure call site that supplied it,
    # exactly as the same-module `_param_callables` flow types it. Bare
    # names are the registry's existing keying (see `_CALLSITE_PARAM_KINDS`),
    # collisions included; the singleton rule on `_param_callables` is
    # what keeps two different callees for one parameter unresolved.
    # Populated further below, once `_module_aliases` exists; the empty
    # dicts are created here so every reader sees every name.
    _foreign_gen_params: dict = {}
    _foreign_plain_params: dict = {}
    _foreign_fdefs: dict = {}
    # Closure-module local name -> this module's class it is bound to
    # (`stack` above), filled by the same population block. A name bound
    # to two different such classes reads '' here and matches nothing.
    _closure_instances: dict = {}
    if not gen_params and not plain_params:
        return

    def _unannotated(pann) -> bool:
        """True for a parameter this scan has any business typing.

        The test is "has an annotation at all", NOT "has a SCALAR
        annotation" (`_ann_kind(...) is not None`, which is what sat here).
        The distinction matters now that a `None` observation is a conflict
        rather than something to discard: `_ann_kind` returns None both for
        "no annotation" and for "annotated with something that is not a
        recognised scalar", and only the first is a hole. A `tk: Ticker`
        parameter whose value is yielded as a struct POINTER is not
        un-typable -- it is typed, just not with a scalar, and the
        struct-pointer yield machinery (`_field_dict_val_types` and the C++
        companion emitter's own struct inference) is what types its slot.
        Recording a `None` hole for it, and refusing, would have taken
        `def gen(tk: Ticker): yield tk` -- which compiles and prints the
        right answer today -- out of the compiled path for a type we
        actually know. This is also literally the registry's documented
        scope: both `_CALLSITE_PARAM_KINDS` and `_CALLSITE_PARAM_CONFLICTS`
        describe themselves in terms of UNANNOTATED params."""
        _ps = _cm_as_str(pann)   # compiled: an absent annotation is the word 0, not None
        return not _ps

    # Facts about calls THROUGH callable values (`await callback(...)` where
    # `callback` is a parameter, `w(...)` where `w = on_exit`), which the
    # literal-name resolution below cannot see -- so a string passed that way
    # typed the callee's parameter `int64_t` and printed the pointer as a
    # number (`await callback("exited", 7)` -> `4335942120 7`).
    #   * `_param_callables[(gname, pname)]`: callee names observed bound to
    #     that parameter at `gname`'s call sites. Only a SINGLETON is ever
    #     used to resolve an inner call: two different callees observed for
    #     one parameter stay unresolved (a hole, the pre-existing answer).
    #   * `_star_elem_kinds[(gname, '*args')]`: positional index -> kinds
    #     observed for that `*args` element at `gname`'s call sites;
    #     `_kw_elem_kinds` the same by keyword name for a `**kwargs` slot.
    #     "Known" (in *_clean and not in *_spread) means at least one call
    #     site fed the slot only explicit values -- its contents are then
    #     EXACTLY the observed elements (possibly none) -- and no call site
    #     ever spread an opaque iterable/dict into it. A covered spread of
    #     a known slot at an inner call records those per-position kinds
    #     into the resolved callee instead of the generic spread hole.
    # All four are monotonic unions across the fixpoint passes (like the
    # registries pass 2 reads), never reset per pass.
    _FNFACT_KEY = '\x00callable-facts'
    _param_callables: dict = {}
    _star_elem_kinds: dict = {}
    _kw_elem_kinds: dict = {}
    _star_clean: set = set()
    _star_spread: set = set()
    _kw_clean: set = set()
    _kw_spread: set = set()

    def _resolve_callee_expr(a, cenv):
        """The registered callee name an ARGUMENT expression resolves to as
        a callable value: a bare registered function/method name, or a
        local/parameter the caller scope's facts (`_FNFACT_KEY` in its env)
        resolve to one. None when it cannot be told."""
        if isinstance(a, N.IdentExpr):
            _nm = a.name
            if _nm in gen_names or _nm in plain_names:
                return _nm
            if _nm in _foreign_gen_params or _nm in _foreign_plain_params:
                return _nm
            _rn = _scan_fnref(cenv, _FNFACT_KEY, _cm_as_str(_nm))
            if _rn:
                return _rn
            return None
        if isinstance(a, N.MemberExpr):
            if a.member in gen_names or a.member in plain_names:
                return a.member
        return None

    def _visit_call(node, caller_env):
        # Two-argument entry: `visit(c, env)` reaches it through a FUNCTION VALUE, and a
        # compiled call through a function value does not pad a defaulted third
        # parameter, so `callee=None` arrived as leftover register garbage (truthy), the
        # callee name was garbage text, and NO call-site kind was ever recorded (T5
        # `visit_call gname=<non-UTF8>`: funcs_22/27, params_20/30). The empty string is
        # passed explicitly here.
        _visit_call_named(node, caller_env, '')

    def _visit_call_named(node, caller_env, callee: str):
        # `callee` is the name the call resolves to in THIS module, given by a
        # closure caller whose spelling is an alias (`from m import gen as g`
        # calls `g`, which is `gen` here). Absent, the spelling is the name.
        fn = node.func
        # A typed `str` built by statements, not the conditional expression
        # `callee if callee is not None else (fn.name if ... else None)`: that expression
        # mixes a str, a field read and the erased None, so compiled it is a bare WORD
        # (T5 trace `gname=4374765644`, a pointer printed as an integer) and every
        # `gname in gen_names / plain_names / seen` below was an address compare that
        # always missed: NO call-site kind was ever recorded (funcs_22/27, params_20/30).
        # Truthiness for `callee`: `is not None` is unreliable on the erased None.
        gname: str = ''
        if callee:
            gname = _cm_as_str(callee)
        elif isinstance(fn, N.IdentExpr):
            # typed view: `fn` is the untyped `node.func`, so `fn.name` was a dynamic getattr
            # word (a box pointer: T5 `gname=` printed non-UTF8 garbage in sh28)
            _vc_id: N.IdentExpr = _as_ident_node(fn)
            gname = _cm_as_str(_vc_id.name)
        elif isinstance(fn, N.MemberExpr):
            _vc_mem: N.MemberExpr = _as_member_node(fn)
            gname = _cm_as_str(_vc_mem.member)
        # `_have_*` flags, not `x is None` on a local initialised `= None`: an
        # untyped None is the word 0 in the self-hosted compiler, which
        # `is None` (compared against the shared None box) never matches, so
        # the 'callee is not a registered def' early return below was taken
        # never and `_star_slot(0, 0)` iterated the integer 0 (`object is not
        # iterable` while compiling mojo.ir.instr, mojoc87).
        fd = None
        _have_fd: bool = False
        pinfo: list = []
        _have_pinfo: bool = False
        if (not callee) and isinstance(fn, N.IdentExpr):
            # A call through a callable VALUE (`callback(...)`, `w(...)`):
            # resolve through the caller scope's facts, when they name
            # exactly one registered callee for that local/parameter.
            # The fact is consulted BEFORE the spelling lookup below, not
            # only when that lookup misses: a parameter or local shadows a
            # same-spelled module-level def in the language itself, and
            # this module may well DEFINE a `callback` method (the
            # contextlib shim does, twice) while a nested closure calls
            # its captured `callback` PARAMETER. The old order resolved
            # that call to the method's parameter list, the forwarding
            # evidence went to the wrong slot, and the real callee's
            # parameters kept the `int64_t` default -- the string printed
            # as its decimal address.
            _vc_id2: N.IdentExpr = _as_ident_node(fn)
            _r = _scan_fnref(caller_env, _FNFACT_KEY, _cm_as_str(_vc_id2.name))
            if _r:
                gname = _cm_as_str(_r)
        if gname in gen_names:
            pinfo = gen_params[gname]
            _have_pinfo = True
            if gname in gen_fdefs:
                fd = gen_fdefs[gname]
                _have_fd = True
        elif gname in plain_names:
            pinfo = plain_params[gname]
            _have_pinfo = True
            if gname in plain_fdefs:
                fd = plain_fdefs[gname]
                _have_fd = True
        if not _have_pinfo and gname in _foreign_gen_params:
            # The callee was resolved through a callable VALUE to a def in
            # an importing module (`await callback(*args)` where `callback`
            # was handed this module's `on_exit`): its parameters are the
            # foreign ones, and the covered-spread evidence below records
            # into `seen[gname]` under the bare name, where `_classify`
            # publishes it to `_CALLSITE_PARAM_KINDS` for the defining
            # module's own `_param_ctype`.
            pinfo = _foreign_gen_params[gname]
            _have_pinfo = True
            if gname in _foreign_fdefs:
                fd = _foreign_fdefs[gname]
                _have_fd = True
        elif not _have_pinfo and gname in _foreign_plain_params:
            pinfo = _foreign_plain_params[gname]
            _have_pinfo = True
            if gname in _foreign_fdefs:
                fd = _foreign_fdefs[gname]
                _have_fd = True
        if not _have_pinfo:
            return
        cenv = caller_env
        slot = seen[gname]
        cslot = cseen.setdefault(gname, {})
        # A `*expr` / `**expr` call argument is a UnaryOp (fire_compiler.py's
        # UnaryOp(op='*') / op='**') sitting in the SAME `args`/`kwargs` lists
        # as every other argument, so mapping `node.args` onto the callee's
        # parameters BY INDEX records one observation for the unpack and none
        # at all for every parameter the unpack could also have supplied.
        # Measured: `gen(*args)` against `def gen(a, b): yield b` charged the
        # hole to `a` (parameter 0) and left `b` neither resolved nor
        # conflicted, so `_ambiguous_yielded_params` — which reads only
        # `_CALLSITE_PARAM_CONFLICTS` — let the generator through and `b`'s
        # yield slot took the `int64_t` default. The string came out as the
        # integer 0 at exit 0. The refusal was right by accident for the wrong
        # reason, and `b` was invisible to both halves of the rule.
        #
        # The two halves, which are NOT the same shape:
        #   * `*expr` at positional index `i` can supply parameters `i` through
        #     the last POSITIONAL one \u2014 it swallows the rest of the call's
        #     positional arguments \u2014 and cannot supply a keyword-only one.
        #   * `**expr` can supply ANY parameter by name, positional-or-keyword
        #     and keyword-only alike, so every unannotated parameter not
        #     already bound by an explicit keyword at this call site is a hole.
        #     `Tools/c-analyzer/c_common/scriptutil.py`'s
        #     `iter_marks(groups=groups, **mark_kwargs)` is this case, and it
        #     is why the explicit-keyword observations must be KEPT below:
        #     they are real evidence for the parameters they bind.
        _n_positional = len(pinfo)
        if _have_fd:
            _n_positional = len(pinfo) - len(getattr(fd, 'kwonly', []) or [])
        _kw_names = set()
        for _p, _a in getattr(node, 'kwargs', []) or []:
            _kw_names.add(_p)
        _star_i: int = -1
        _has_kwargs_spread = False
        # The `*args` parameter's index, if any. Every positional argument
        # from there on is one ELEMENT of that list, not a parameter of its
        # own, so it constrains the list's element kind. Recorded as
        # ('list', kind) -- the same entry a list literal argument records --
        # so the body's loop target and yield slot are typed from the
        # unanimous element kind. A container element, or one whose kind is
        # not statically known, poisons the slot (a refusal, not a guess).
        # Int sentinels (-1 = none), not `int | None`/`= None` locals compared
        # with `is None`: see the `_have_pinfo` note at the top of this function.
        _star_pi: int = -1
        for _spi in range(len(pinfo)):
            _spn: str = _cm_as_str(pinfo[_spi][0])
            if _spn.startswith('*') and not _spn.startswith('**'):
                _star_pi = _spi
                break
        # Covered spreads: a `*<name>` / `**<name>` argument whose operand is
        # a `*args` / `**kwargs` PARAMETER of the enclosing scope (recorded
        # in the caller env's facts) whose contents this scan knows exactly
        # (see the fact tables above). At most one of each is covered: a
        # second spread's offset in the callee's parameter list is not
        # statically known. An uncovered spread keeps the hole behaviour
        # below, unchanged.
        _star_cov = None   # (arg index, (fnname, star pname)) when covered
        _kw_cov = None     # (fnname, kw pname) when covered
        _have_star_cov: bool = False   # flags: `x is None` on a word-0 None never matches
        _have_kw_cov: bool = False
        _varfacts = _scan_var_facts(caller_env, _FNFACT_KEY)
        for _ci, _ca in enumerate(node.args):
            if not (isinstance(_ca, N.UnaryOp) and _ca.op in ('*', '**')):
                continue
            _cop = getattr(_ca, 'operand', None)
            if not isinstance(_cop, N.IdentExpr):
                continue
            _vname = _cm_as_str(_cop.name)
            if _vname not in _varfacts:
                continue
            _vent = _varfacts[_vname]
            _vkey = (_vent[0], _vent[1])
            if _ca.op == '*' and _vent[2] == 'star' and not _have_star_cov \
                    and _vkey in _star_clean and _vkey not in _star_spread:
                _star_cov = (_ci, _vkey)
                _have_star_cov = True
            elif _ca.op == '**' and _vent[2] == 'kw' and not _have_kw_cov \
                    and _vkey in _kw_clean and _vkey not in _kw_spread:
                _kw_cov = _vkey
                _have_kw_cov = True
        for i, a in enumerate(node.args):
            if _star_pi >= 0 and i >= _star_pi:
                pname, pann = pinfo[_star_pi]
                if not _unannotated(pann):
                    break
                if isinstance(a, N.UnaryOp) and a.op in ('*', '**'):
                    if a.op == '*':
                        _star_i = i
                    else:
                        _has_kwargs_spread = True
                    continue
                _ek = _argkind(a, cenv)
                _slot_add(gname, slot, pname,
                          ('list', _ek) if (_ek and not isinstance(_ek, tuple)) else None)
                # Per-position element kind, for a covered `*that *args`
                # spread at an inner call through a callable value.
                _star_elem_kinds.setdefault((gname, pname), {}).setdefault(
                    i - _star_pi, set()).add(_ek)
                continue
            if i >= len(pinfo):
                break
            pname, pann = pinfo[i]
            if not _unannotated(pann):
                continue
            if isinstance(a, N.UnaryOp) and a.op in ('*', '**'):
                if a.op == '*':
                    _star_i = i
                else:
                    _has_kwargs_spread = True
                continue
            if id(a) not in _forward_args[0]:
                _slot_add(gname, slot, pname, _call_observation(a, cenv))
                _cf = _container_facts_of(a, cenv)
                if _cf is not None:
                    cslot.setdefault(pname, set()).add(_cf)
            _rc = _resolve_callee_expr(a, cenv)
            if _rc is not None:
                _param_callables.setdefault((gname, pname), set()).add(_rc)
        if _have_star_cov:
            # A covered `*args` spread: each positional parameter from the
            # spread's index takes the per-position element kinds observed
            # at the definer's call sites (the headline shape:
            # `make(on_exit, "exited", 7)` feeding `callback(*args)` ->
            # on_exit.tag 'p', on_exit.n 'i'). A position never observed is
            # a hole, exactly as the generic rule below records it.
            _cov_i, _cov_key = _star_cov
            _cov_elems: dict = {}
            if _cov_key in _star_elem_kinds:
                _cov_elems = _star_elem_kinds[_cov_key]
            for _j in range(_cov_i, _n_positional):
                if _j >= len(pinfo):
                    break
                _pn, _pa = pinfo[_j]
                if not _unannotated(_pa):
                    continue
                _jj = _j - _cov_i
                _ek_ok = False
                if _jj in _cov_elems:
                    _ekinds = _cov_elems[_jj]
                    if _ekinds:
                        _ek_ok = True
                        for _k in _ekinds:
                            if _j == _star_pi:
                                # The callee's own `*args` slot: the covered
                                # elements ARE its elements, in list form.
                                _slot_add(gname, slot, _pn,
                                          ('list', _k) if (_k and not isinstance(_k, tuple)) else None)
                            else:
                                _slot_add(gname, slot, _pn, _k)
                if not _ek_ok:
                    slot.setdefault(_pn, set()).add(None)
        elif _star_i >= 0:
            # From the spread's own index to the end of the POSITIONAL
            # parameters, every one is now untypable.
            for _j in range(_star_i, _n_positional):
                if _j >= len(pinfo):
                    break
                _pn, _pa = pinfo[_j]
                if _unannotated(_pa):
                    slot.setdefault(_pn, set()).add(None)
        kw = {p: a for p, a in getattr(node, 'kwargs', []) or []}
        by_name = {p: pa for p, pa in pinfo}
        _kw_pi: int = -1
        for _kpi in range(len(pinfo)):
            if _cm_as_str(pinfo[_kpi][0]).startswith('**'):
                _kw_pi = _kpi
                break
        for pname, a in kw.items():
            if pname in by_name and _unannotated(by_name[pname]):
                if id(a) not in _forward_args[0]:
                    _slot_add(gname, slot, pname, _call_observation(a, cenv))
                    _cf = _container_facts_of(a, cenv)
                    if _cf is not None:
                        cslot.setdefault(pname, set()).add(_cf)
                _rc = _resolve_callee_expr(a, cenv)
                if _rc is not None:
                    _param_callables.setdefault((gname, pname), set()).add(_rc)
            elif pname not in by_name and _kw_pi >= 0 \
                    and pname not in ('**', '*'):
                # An explicit keyword no named parameter binds: one entry
                # of the callee's `**kwargs` dict, by name -- the fact a
                # covered `**that **kwargs` spread at an inner call
                # through a callable value records from.
                _kw_elem_kinds.setdefault(
                    (gname, pinfo[_kw_pi][0]), {}).setdefault(
                        pname, set()).add(_call_observation(a, cenv))
        if _have_kw_cov:
            # A covered `**kwargs` spread: parameters the known dict
            # provably does not carry are NOT holes (the generic rule's
            # whole point is an opaque spread's unknown contents); each
            # observed entry records its kinds by name.
            _kw_cov_elems: dict = {}
            if _kw_cov in _kw_elem_kinds:
                _kw_cov_elems = _kw_elem_kinds[_kw_cov]
            for _kwn, _kinds in _kw_cov_elems.items():
                if _kwn in by_name and _unannotated(by_name[_kwn]):
                    for _k in _kinds:
                        slot.setdefault(_kwn, set()).add(_k)
        elif _has_kwargs_spread:
            for _pn, _pa in pinfo:
                if not _unannotated(_pa) or _pn in _kw_names:
                    continue
                slot.setdefault(_pn, set()).add(None)
        # An OMITTED argument contributes its DEFAULT's evidence. A call
        # that binds fewer parameters than the callee declares (`m.get()`
        # against `def get(self, prefs=('a', 'ax'))`) left the parameter
        # with NO observation at all, so the callee env never learned it is
        # a list of strings and a forwarded `self.find('a', prefs)` recorded
        # a hole for the generator's own parameter (measured on
        # Lib/email/message.py's get_body/_find_body pair). Only a
        # spread-free, uncovered call: a spread could have supplied the
        # parameter, and its hole rules above already recorded that. Only
        # literal-kind evidence (`_argkind` with no caller env): a default
        # is evaluated in the CALLEE's scope, so an identifier default must
        # not resolve through the caller's names. A site that DOES pass the
        # parameter records its own evidence beside this one, so a default
        # contradicted anywhere still classifies as a conflict.
        if _star_i < 0 and not _has_kwargs_spread \
                and not _have_star_cov and not _have_kw_cov and _have_fd:
            _bound = set()
            for _bi in range(min(len(node.args), _n_positional)):
                if _bi < len(pinfo):
                    _bound.add(pinfo[_bi][0])
            for _bk in kw:
                _bound.add(_bk)
            _defs = getattr(fd, 'param_defaults', None) or {}
            for _pn, _pa in pinfo:
                if _pn in _bound or not _unannotated(_pa) or _pn not in _defs:
                    continue
                _dk = _argkind(_defs[_pn], None)
                if _dk is not None:
                    slot.setdefault(_pn, set()).add(_dk)
                _cf = _container_facts_of(_defs[_pn], None)
                if _cf is not None:
                    cslot.setdefault(_pn, set()).add(_cf)
        # Known-slot bookkeeping for THIS call site (see the fact tables
        # above): any `*`/`**` spread anywhere in the call makes the
        # corresponding slot's contents opaque at this site, whatever the
        # explicit arguments recorded; only a spread-free call can prove
        # a slot's contents are exactly its observed elements.
        _any_star = any(isinstance(_a, N.UnaryOp) and _a.op == '*'
                        for _a in node.args)
        _any_kwsp = any(isinstance(_a, N.UnaryOp) and _a.op == '**'
                        for _a in node.args) or any(
            _p in ('**', '*') for _p, _v in (getattr(node, 'kwargs', []) or []))
        if _star_pi >= 0:
            (_star_spread if _any_star else _star_clean).add(
                (gname, pinfo[_star_pi][0]))
        if _kw_pi >= 0:
            (_kw_spread if _any_kwsp else _kw_clean).add(
                (gname, pinfo[_kw_pi][0]))

    # per callee: param name -> set of kinds seen (a None poisons the slot)
    seen: dict = {}
    # callee|param -> {content key -> kind}: the keyed half of `seen` (see `_kind_key`).
    kmaps: dict = {}

    def _slot_add(gname: str, slot: dict, pname, kind) -> None:
        """`slot.setdefault(pname, set()).add(kind)` with content-keyed dedupe, and a
        `('list', None)` hole dropped while a concrete list kind is present."""
        _gp: str = gname + '|' + _cm_as_str(pname)
        if _gp not in kmaps:
            kmaps[_gp] = {}
        km: dict = kmaps[_gp]
        key: str = _kind_key(kind)
        if key in km:
            return
        km[key] = kind
        concrete: bool = False
        for _kk in km:
            if _kk.startswith("T('list', ") and not _is_list_hole_key(_kk):
                concrete = True
        out: set = set()
        for _kk in km:
            if concrete and _is_list_hole_key(_kk):
                continue
            out.add(km[_kk])
        slot[pname] = out
    # callee -> param -> {container C types observed at its call sites}, the
    # container half of `seen` (see `_CALLSITE_PARAM_CONTAINERS`). Filled by
    # the same `_visit_call`, resolved by the same `_classify`.
    cseen: dict = {}
    # ids of the recursive-call arguments that the enclosing `isinstance(_,
    # list)` guard proves are lists, for the generator whose body is being
    # walked (see `_list_narrowed_recursive_args`). A one-element holder
    # because `_collect_from` rebinds it per function, and `_visit_call`
    # reads it through the closure.
    _narrowed_args: list = [set()]
    # ids of identity-forwarded arguments of the function currently being
    # walked (see `_forwarded_param_arg_ids`): skipped as observations, for
    # the same per-function-lifetime reason as `_narrowed_args`.
    _forward_args: list = [set()]

    def _call_observation(a, cenv):
        """The kind one call argument contributes to its parameter's evidence:
        `_argkind`, except that a bare identifier the caller's own
        `isinstance(_, list)` guard narrows to a list at a recursive call is a
        list of unknown element kind, not a hole."""
        k = _argkind(a, cenv)
        if k is None and id(a) in _narrowed_args[0]:
            return ('list', None)
        return k

    def _one_pass():
        """Collect every call's argument kinds. Split out of the driver
        because the driver runs it more than once (below) and the per-pass
        state must not leak between runs. Deliberately does NOT clear the
        registries: pass 2 has to READ what pass 1 classified, which is the
        entire reason it exists."""
        for _n in (list(gen_params.keys()) + list(plain_params.keys())
                   + list(_foreign_gen_params.keys())
                   + list(_foreign_plain_params.keys())):
            seen[_n] = {}
            cseen[_n] = {}
        kmaps.clear()
        _collect()

    # What the closure module currently being walked binds to THIS module's
    # generators, so that a call spelled in that module can be typed here:
    #   * `_bound_here`: local name -> generator name, for
    #     `from <module_name> import g [as local]`. A bare `local(...)` counts
    #     only when the walk's own module made that import, so a same-named
    #     `g` from any other module is never mistaken for it.
    #   * `_alias_here`: local names bound to THIS module by
    #     `import <module_name> as k`, so `k.g(...)` counts.
    _bound_here: dict = {}
    _alias_here: set = set()

    def _closure_callee(node):
        # The name in THIS module a closure module's call resolves to, or None.
        fn = node.func
        _callee = None
        if isinstance(fn, N.MemberExpr):
            _obj = _dotted_name(fn.obj)
            if (fn.member in gen_names and module_name is not None
                    and (_obj == module_name or _obj in _alias_here)):
                _callee = fn.member
            elif isinstance(fn.obj, N.IdentExpr):
                # `stack.push_async_callback(...)`: the receiver is a local
                # bound to an instance of a class THIS module defines (see
                # `_closure_instances`), and the member is a method of that
                # class. Counting the call by member name alone would charge
                # some other object's same-named method to this module; the
                # instance binding is what makes the attribution sound.
                _cls = _closure_instances.get(_cm_as_str(fn.obj.name))
                if (_cls is not None
                        and _cm_as_str(fn.member)
                        in _own_class_methods.get(_cls, ())):
                    _callee = fn.member
        elif isinstance(fn, N.IdentExpr):
            _local = _cm_as_str(fn.name)
            if _local in _bound_here:
                _callee = _bound_here[_local]
        return _callee

    def _visit_closure_call(node, caller_env):
        # A call from ANOTHER module of the import closure, counted in three
        # spellings only: `<this module>.<generator>(...)`, `<alias>.<generator>(...)`
        # for `import <this module> as <alias>`, and a bare `<local>(...)` bound
        # by `from <this module> import <generator> [as <local>]`. Each names
        # this module's generator without any other table, so none can collide
        # with a same-named generator elsewhere. A call through a value is not
        # counted; it stays a hole, as it always was.
        _callee = _closure_callee(node)
        if _callee:
            _visit_call_named(node, caller_env, _cm_as_str(_callee))

    def _wants_call(closure, node, cands=()):
        # Whether the visitor would do anything with `node`: the same two tests the
        # visitors make before they touch the caller's env, so `_collect_from` can
        # skip building that env (see there) without changing what is recorded.
        # `cands` are the scope's callable-value names (its parameters and
        # locally bound names): a call through one is wanted too, because
        # `_visit_call` may resolve it through the scope's callable facts --
        # building the env for such a scope is the price, paid only there.
        if closure:
            return _closure_callee(node) is not None
        fn = node.func
        if isinstance(fn, N.IdentExpr) and fn.name in cands:
            return True
        gname = (fn.name if isinstance(fn, N.IdentExpr) else
                 (fn.member if isinstance(fn, N.MemberExpr) else None))
        return gname in gen_names or gname in plain_names

    def _scan_scope(fn, sdef, parent_env, visit, closure):
        """Visit each call in `fn`'s OWN scope with that scope's env, then
        recurse into each def nested directly in it with the nested def's own
        env (`_nested_scope_env`). `parent_env` is None for a top-level
        function or method, whose env is its own `_static_env`.

        Before this, `_walk(fn)` descended into nested defs too, so a call in
        `inner`'s body was typed with `outer`'s env: `inner`'s own parameter,
        which holds the value, was unknown there, and the call was a hole."""
        calls: list = []
        nested: list = []
        _dead_ids: set = set()
        _dead_branch_calls(getattr(fn, 'body', None), _dead_ids)
        # Callable-value candidates and local bindings of THIS scope,
        # collected in the same one-scope walk: parameters (called through
        # a value) and every name bound here (an alias `w = on_exit` is
        # resolved from its bindings below).
        _cands: set = set()
        _binds: dict = {}
        # Names captured from the enclosing scope arrive through the
        # parent env's facts (`callback`/`args`/`kwds` inside a nested def
        # are neither its parameters nor its locals) -- a call through one
        # is wanted exactly as one through an own parameter is.
        if isinstance(parent_env, dict):
            _pf0 = _scan_facts(parent_env, _FNFACT_KEY)
            if 'fnref' in _pf0:
                _cands.update(_pf0['fnref'])
            if 'var' in _pf0:
                _cands.update(_pf0['var'])
        for _pp in (getattr(fn, 'params', []) or []):
            _pn = _pp[0] if isinstance(_pp, (tuple, list)) else _pp
            _cands.add(_pn)
            _cands.add(_pn.lstrip('*') if isinstance(_pn, str) else _pn)
        _nodes = _walk(fn, True)
        for n in _nodes:
            if n is fn:
                continue
            if isinstance(n, N.FunctionDef):
                nested.append(n)
            elif isinstance(n, N.AssignStmt) and isinstance(n.target, N.IdentExpr):
                _cands.add(n.target.name)
                _binds.setdefault(n.target.name, []).append(n.value)
            elif isinstance(n, N.VarDecl):
                _cands.add(n.name)
                _binds.setdefault(n.name, []).append(n.value)
        for n in _nodes:
            if (isinstance(n, N.CallExpr) and _wants_call(closure, n, _cands)
                    and id(n) not in _dead_ids):
                calls.append(n)
        if not calls and not nested:
            return
        if parent_env is None:
            env = _static_env(fn, sdef)
        else:
            env = _nested_scope_env(parent_env, fn, sdef)
        # This scope's callable facts, carried in its env under a key no
        # identifier can collide with: inherited entries for names this
        # scope does not rebind, overlaid with this function's own --
        # parameter callables observed at its call sites so far (singleton
        # only), unanimous local aliases, and its `*`/`**` parameters by
        # their in-code names. A nested def inherits the enclosing scope's
        # facts for the names it captures (`callback`, `args`, `kwds`).
        _bound = _scope_bound_names(fn)
        _pfacts = _scan_facts(env, _FNFACT_KEY)
        _pfref: dict = {}
        if 'fnref' in _pfacts:
            _pfref = _pfacts['fnref']
        _pfvar: dict = {}
        if 'var' in _pfacts:
            _pfvar = _pfacts['var']
        _fnref = {_k: _v for _k, _v in _pfref.items()
                  if _k not in _bound}
        _varf = {_k: _v for _k, _v in _pfvar.items()
                 if _k not in _bound}
        _own_params: set = set()
        for _pp in (getattr(fn, 'params', []) or []):
            _pn = _pp[0] if isinstance(_pp, (tuple, list)) else _pp
            if not isinstance(_pn, str):
                continue
            _own_params.add(_pn)
            _pck = (fn.name, _pn)
            if _pck in _param_callables:
                _pcs = _param_callables[_pck]
                if len(_pcs) == 1:
                    _fnref[_pn] = list(_pcs)[0]
            if _pn.startswith('**'):
                _varf[_pn[2:]] = (fn.name, _pn, 'kw')
            elif _pn.startswith('*'):
                _varf[_pn[1:]] = (fn.name, _pn, 'star')
        # Unanimous local aliases: every binding of the name resolves to
        # the SAME registered callee (directly, or through a fact already
        # carried: `w = callback` where `callback` is a resolved
        # parameter). A name rebound to anything unresolvable, or to two
        # callees, gets no fact -- the call stays a hole, as before.
        # Two rounds so an alias of an alias defined later in the body
        # still resolves through the earlier round's fact.
        for _round in range(2):
            for _nm, _vals in _binds.items():
                if _nm in _own_params or _nm in _fnref:
                    continue
                _targets: set = set()
                _ok = True
                for _v in _vals:
                    if isinstance(_v, N.IdentExpr) and (
                            _v.name in gen_names or _v.name in plain_names):
                        _targets.add(_v.name)
                    elif isinstance(_v, N.IdentExpr) and _v.name in _fnref:
                        _targets.add(_fnref[_v.name])
                    elif isinstance(_v, N.MemberExpr) and (
                            _v.member in gen_names
                            or _v.member in plain_names):
                        _targets.add(_v.member)
                    else:
                        _ok = False
                        break
                if _ok and len(_targets) == 1:
                    _fnref[_nm] = list(_targets)[0]
        env[_FNFACT_KEY] = {'fnref': _fnref, 'var': _varf}
        for c in calls:
            visit(c, env)
        for d in nested:
            # `_list_narrowed_recursive_args` is per generator, not per nested
            # def: a nested def's calls are narrowed by nothing. The identity
            # forwarding set is the same per-function scope.
            _saved = _narrowed_args[0]
            _saved_f = _forward_args[0]
            _narrowed_args[0] = set()
            _forward_args[0] = set()
            _scan_scope(d, sdef, env, visit, closure)
            _narrowed_args[0] = _saved
            _forward_args[0] = _saved_f

    def _from_bound_names(src):
        names: dict = {}
        if module_name is None:
            return names
        for s in src:
            if not isinstance(s, N.FromImportStmt) or getattr(s, 'wildcard', False):
                continue
            if _cm_as_str(s.module) != module_name:
                continue
            for _fp in (getattr(s, 'name_alias_strs', None) or []):
                _rn = gimple_ctypes._fi_name(_fp)
                _ra = gimple_ctypes._fi_alias(_fp)
                if _rn in gen_names:
                    names[_ra or _rn] = _rn
        return names

    def _module_aliases(src):
        aliases: set = set()
        if module_name is None:
            return aliases
        for s in src:
            if not isinstance(s, N.ImportStmt):
                continue
            _entries = [(s.module, s.alias)] + list(s.extra or [])
            for _mod, _al in _entries:
                if _al and _cm_as_str(_mod) == module_name:
                    aliases.add(_cm_as_str(_al))
        return aliases

    # Populate the foreign-callee and instance tables (declared beside
    # `_record_plain` above) from every closure module. Runs ONCE per scan,
    # before the fixpoint driver: `_visit_call`/`_closure_callee` read the
    # tables through the enclosing scope at call time.
    _known_inst_cache: dict = {}

    def _ctor_class(_call, _aliases):
        # The class a constructor call constructs, when it is one of THIS
        # module's classes spelled bare (`AsyncExitStack()`, bound by a
        # from-import) or module-qualified (`contextlib.AsyncExitStack()`).
        if not isinstance(_call, N.CallExpr):
            return None
        _f = _call.func
        if isinstance(_f, N.IdentExpr) and _cm_as_str(_f.name) in _own_class_methods:
            return _cm_as_str(_f.name)
        if isinstance(_f, N.MemberExpr) and _cm_as_str(_f.member) in _own_class_methods:
            _o = _dotted_name(_f.obj)
            if _o == module_name or _o in _aliases:
                return _cm_as_str(_f.member)
        return None

    def _note_instance(_nm, _cls):
        if _nm is None or _cls is None:
            return
        _prev = _closure_instances.get(_nm)
        if _prev is not None and _prev != _cls:
            # Bound to two different classes of this module somewhere in
            # the closure: no call through it is attributed ('' is in no
            # `_own_class_methods` table, so it simply never matches).
            _closure_instances[_nm] = ''
        else:
            _closure_instances[_nm] = _cls

    if module_name is not None:
        for _csrc in closure_stmts:
            for _s in _csrc:
                if isinstance(_s, N.FunctionDef):
                    _nm = _cm_as_str(_s.name)
                    if _nm in gen_names or _nm in plain_names:
                        continue
                    if getattr(_s, 'is_generator', False) or getattr(_s, 'is_async', False):
                        if _nm not in _foreign_gen_params and _nm not in _foreign_plain_params:
                            _foreign_gen_params[_nm] = list(_s.params or [])
                            _foreign_fdefs[_nm] = _s
                    elif _nm not in _foreign_plain_params and _nm not in _foreign_gen_params:
                        _foreign_plain_params[_nm] = list(_s.params or [])
                        _foreign_fdefs[_nm] = _s
            _aliases = _module_aliases(_csrc)
            for _s in _csrc:
                for _n in _walk(_s):
                    if isinstance(_n, N.AssignStmt) and isinstance(_n.target, N.IdentExpr):
                        _note_instance(_cm_as_str(_n.target.name),
                                       _ctor_class(_n.value, _aliases))
                    elif isinstance(_n, N.VarDecl):
                        _note_instance(_n.name, _ctor_class(_n.value, _aliases))
                    elif isinstance(_n, N.WithStmt):
                        for _item in (_n.items or []):
                            _al = getattr(_item, 'alias', None)
                            _an = None
                            if isinstance(_al, N.IdentExpr):
                                _an = _cm_as_str(_al.name)
                            elif isinstance(_al, str):
                                _an = _al
                            if (isinstance(_an, str) and _an and ',' not in _an
                                    and '.' not in _an and '[' not in _an):
                                _note_instance(_an, _ctor_class(_item.expr, _aliases))
                    elif isinstance(_n, N.FunctionDef):
                        for _pp in (_n.params or []):
                            _pn = _pp[0] if isinstance(_pp, (tuple, list)) else _pp
                            _pa = _pp[1] if isinstance(_pp, (tuple, list)) and len(_pp) > 1 else None
                            if isinstance(_pa, str) and _pa in _own_class_methods and isinstance(_pn, str):
                                _note_instance(_pn.lstrip('*'), _pa)

    def _closure_calls_known_instance(src) -> bool:
        # Whether `src` calls a method on a local bound to an instance of
        # one of this module's classes -- the `_collect` gate's instance
        # twin of `_cm_calls_member_in`. Cached by identity: `_collect`
        # runs once per fixpoint pass and must not re-walk per pass.
        _key = id(src)
        _hit = _known_inst_cache.get(_key)
        if _hit is not None:
            return _hit
        _hit = False
        if _closure_instances:
            for _s in src:
                for _n in _walk(_s):
                    if (isinstance(_n, N.CallExpr)
                            and isinstance(_n.func, N.MemberExpr)
                            and isinstance(_n.func.obj, N.IdentExpr)):
                        _cls = _closure_instances.get(_cm_as_str(_n.func.obj.name))
                        if (_cls is not None
                                and _cm_as_str(_n.func.member)
                                in _own_class_methods.get(_cls, ())):
                            _hit = True
                            break
                if _hit:
                    break
        _known_inst_cache[_key] = _hit
        return _hit

    def _collect_from(src, visit, closure):
        # The module-level caller env, built on the first module-level call
        # (see the module-level branch below).
        mod_env = None
        for s in src:
            fns = []
            if isinstance(s, N.FunctionDef):
                fns.append((s, None))
            elif isinstance(s, N.StructDef):
                for m in s.methods:
                    if isinstance(m, N.FunctionDef):
                        fns.append((m, s))
            for fn, sdef in fns:
                # Only this module's own generators can have a recursive call
                # whose argument the guard narrows (the closure walk's
                # functions belong to other modules, so none is "this" generator).
                if not closure and fn.name in gen_names:
                    _narrowed_args[0] = _list_narrowed_recursive_args(fn)
                    _forward_args[0] = _forwarded_param_arg_ids(fn)
                else:
                    _narrowed_args[0] = set()
                    _forward_args[0] = set()
                # The `struct_def` is load-bearing, not decoration:
                # `_static_env` populates its `self.<field>` keys ONLY when it
                # is handed the enclosing struct (see its `if struct_def is
                # not None` tail), and `_argkind` resolves a `self.<field>`
                # argument exclusively through those keys. Calling it with no
                # struct therefore made `g(self.k)` untypable inside EVERY
                # method even when `k` carries a class-body `Float64`
                # annotation -- i.e. a `None` hole, which used to silently drop
                # the yield slot to int64_t. Passing the same env the YIELD
                # sites of a method already get (`_eligible` ->
                # `_static_env(fn, struct_def)`) is what makes the two agree
                # about `self.k`.
                #
                # LAZY: the env is built on the first call the visitor will
                # actually act on (`_wants_call`), not for every function. In the
                # closure walk almost no function calls one of THIS module's
                # generators, and `_static_env` is the expensive part.
                #
                # Iterates `_walk(fn)` and tests `isinstance` per node, as the
                # original did: a list of pre-filtered CallExpr nodes returned
                # from a helper lost its element type in the self-hosted build
                # (the loop variable became a boxed word and `node.func` read
                # garbage -- every program with a `def` crashed the binary).
                _scan_scope(fn, sdef, None, visit, closure)
            # module-level calls (rare, e.g. a bare generator call in a stmt).
            # Their caller env is the module's own single-literal bindings, so
            # an identifier argument (`walk(s)` with `s = "r"`) is typed the way
            # the same call inside a function is, through `_static_env`.
            if not isinstance(s, (N.FunctionDef, N.StructDef)):
                for n in _walk(s):
                    if isinstance(n, N.CallExpr):
                        if mod_env is None:
                            mod_env = _module_literal_env(src)
                        visit(n, mod_env)

    def _collect():
        _collect_from(stmts, _visit_call, False)
        for _cs in closure_stmts:
            _bound_here.clear()
            _bound_here.update(_from_bound_names(_cs))
            _alias_here.clear()
            _alias_here.update(_module_aliases(_cs))
            # `_closure_callee` accepts a bare call only through `_bound_here` and a member call only when
            # its member is one of this module's generator names: a module with neither cannot add a
            # single observation, and walking it was the quadratic part (see `_cm_facts`).
            if (len(_bound_here) == 0 and not _cm_calls_member_in(_cs, gen_names)
                    and not _closure_calls_known_instance(_cs)):
                continue
            _collect_from(_cs, _visit_closure_call, True)

    def _classify():
        # Replace, not merge: a pass that no longer finds a conflict must
        # CLEAR the previous pass's, or the two accumulate and a param
        # resolved by the later pass stays refused by the earlier one.
        _CALLSITE_PARAM_KINDS.clear()
        _CALLSITE_PARAM_CONFLICTS.clear()
        _CALLSITE_PARAM_HOLE_ONLY.clear()
        _PLAIN_CALLSITE_PARAM_KINDS.clear()
        _CALLSITE_PARAM_CONTAINERS.clear()
        # The generator-kind memo (`_GEN_VALUE_KINDS`) is a function of these
        # tables: a generator's kind reads its unannotated params' call-site
        # kinds through `_static_env`. The scan itself reaches the memo
        # (`_argkind` -> `_yield_kind` -> `_resolve_gen_kind`) BEFORE these
        # tables are filled, so an answer memoized there is stale by the time
        # classification finishes. Measured: `def _g(p): yield p` called only
        # as `_g("abc")` memoized as 'i' and read back through `yield from _g(...)`
        # as an int64_t, printing the string's address at exit 0. Drop it here.
        _GEN_VALUE_KINDS.clear()
        _GEN_RESOLVING.clear()
        # Index walks, not `for k, v in d.items()`: compiled, a tuple-unpack loop target
        # boxes its slots and the inner `.items()` ran ZERO times in the self-hosted
        # binary (T3 trace: `classify.result ... resolved=0` with no `classify` line), so
        # no call-site kind was ever recorded (funcs_22 compiled instead of refusing,
        # funcs_27 / params_33 lost their param evidence). The container half below
        # already walks this way.
        for gname in seen:
            # TYPED locals (`dict` / `set`), not bare `slot = seen[gname]` + `slot[pname]`:
            # `seen` is an untyped dict of dicts, and iterating the untyped `slot` word
            # crashed the binary in `mojo_list_get_int` for every program that has a plain
            # call with an argument (sh21: 11 programs rc=139). Reproduced and fixed in a
            # standalone replica compiled with `fire.py build`.
            slot: dict = seen[gname]
            resolved = {}
            conflicted = set()
            hole_only = set()
            for pname in slot:
                kinds0: set = slot[pname]
                kinds = _merge_list_holes(kinds0)
                # A `None` hole is stored in the set as the erased word 0 (or an empty
                # string), so `None in kinds` / `kinds - {None}` never saw it: a hole was
                # read as a kind and the slot resolved (funcs_27/params_20/30: the
                # reference records `none_in=True`, the binary `False`). Split the set
                # into an explicit flag and a hole-free remainder, once, here.
                has_none: bool = False
                rest: set = set()
                # Tuple kinds (`('list', 'i')`) are deduplicated by CONTENT here: a compiled
                # set hashes a tuple by address, so the same kind recorded from two call sites
                # counted twice and a unanimous slot looked conflicted (funcs_22 `windows.seq`:
                # reference n=2, binary n=3 -> resolved=1 conflicted=1 instead of 2/0).
                _tuple_keys: set = set()
                for _kk in kinds:
                    if not _kk:
                        has_none = True
                    elif isinstance(_kk, tuple):
                        _tk_a: str = _cm_as_str(_kk[0])
                        _tk_b: str = '?'
                        if _kk[1]:
                            if isinstance(_kk[1], tuple):
                                _tk_b = '(tuple)'
                            else:
                                _tk_b = _cm_as_str(_kk[1])
                        _tk: str = _tk_a + ':' + _tk_b
                        if _tk not in _tuple_keys:
                            _tuple_keys.add(_tk)
                            rest.add(_kk)
                    else:
                        _kks: str = _cm_as_str(_kk)
                        if len(_kks) == 0:
                            has_none = True
                        else:
                            rest.add(_kk)
                if not has_none:
                    kinds = rest
                # A `None` in the evidence is a HOLE, not a kind: `_argkind`
                # could not type that one argument syntactically, so the
                # slot's real kind is simply unknown. The stack-switch ABI
                # fixes ONE C type per generator, so there is no sound way to
                # keep going -- not even "the majority kind", because the
                # untypable argument is exactly the one carrying the other
                # type.
                #
                # The old code turned a `None` into an EMPTY set, which was
                # then neither resolved (`len != 1`) nor a conflict (`len <=
                # 1`): the slot fell through both branches to
                # `_KIND_TO_SLOT_CTYPE[None] == 'int64_t'` and the generator
                # miscompiled silently -- a float truncated to an int, a `char
                # *` printed as its address, exit 0. That is the identical
                # failure the refusal below exists to prevent, so a hole is
                # recorded the same way a disagreement is. This is the "or
                # include one the static scan could not type at all" half of
                # `_CALLSITE_PARAM_CONFLICTS`' own docstring, which was
                # specified there and never implemented; see
                # CODEGEN_coro_yield_kind_unresolved_callsite.
                if (pname in _PTR_EVIDENCE.get(gname, ())
                        and (has_none or len(rest) > 1)
                        and _as_set(rest) <= {'p', 'w'}):
                    # used as a path / sequence word: a pointer word, whatever
                    # an untypable call site passes (see _compute_pointer_evidence)
                    resolved[pname] = 'w'
                    continue
                if has_none:
                    conflicted.add(pname)
                    if len(rest) == 0:
                        # Holes only: no observing site proved ANY kind (a
                        # lone `None` after `_merge_list_holes`), so there is
                        # no proven scalar kind for a word slot to misread --
                        # the admission `_ambiguous_yielded_params` grants a
                        # bare tuple element of such a param.
                        hole_only.add(pname)
                    continue
                # avoid `next(iter(...))` -- a known self-host miscompile
                # trigger (see _generator_tuple_slots' identical note /
                # project memory: "next(iter(...)) -> _next
                # undefined-symbol regression")
                if len(kinds) == 1:
                    resolved[pname] = list(kinds)[0]
                elif (kinds == {'p', 'w'}
                      or all(_kind_is_pointer_word(k) for k in kinds)):
                    # A string at one call site and a pointer-shaped value at
                    # another (a pointer word from `os.fspath`, or a container
                    # such as `windows(seq, n)` called with both a list and a
                    # str): every arm is POINTER BITS, so the generator's
                    # single C slot is the pointer word. The runtime registry
                    # still says which representation the yielded value has;
                    # a fixed char*/list slot would silently misread one arm.
                    resolved[pname] = 'w'
                elif len(kinds) > 1:
                    # Genuinely ambiguous: two call sites pass provably
                    # different kinds for the same slot. Record it so
                    # `_eligible` can refuse a generator that YIELDS this
                    # param, rather than defaulting the yield slot to int64_t
                    # and silently truncating a float / printing a pointer as
                    # an address.
                    conflicted.add(pname)
            if gname in plain_names or gname in _foreign_plain_params:
                # An ordinary function's parameter types are decided later, by
                # GimpleGen's own inference -- there is no fixed-slot hazard
                # here, so a conflict is just a non-answer. Record the
                # unanimous, hole-free half and drop the rest;
                # `_static_env` seeds from this with `setdefault`, so it only
                # ever fills a gap an annotation left.
                if resolved:
                    _PLAIN_CALLSITE_PARAM_KINDS[gname] = resolved
                continue
            if resolved:
                _CALLSITE_PARAM_KINDS[gname] = resolved
            if conflicted:
                _CALLSITE_PARAM_CONFLICTS[gname] = conflicted
            if hole_only:
                _CALLSITE_PARAM_HOLE_ONLY[gname] = hole_only
        # The container half: a slot is recorded only when every OBSERVING
        # call site agrees. A site that contributed no container (an
        # untracked local, a result) is silence, not dissent — the same rule
        # `_PLAIN_CALLSITE_PARAM_KINDS` uses, and the reason this cannot make
        # a parameter a dict that some caller passes a list to.
        for _cgname in cseen:
            _cslots = cseen[_cgname]
            _cres = {}
            for _cpn in _cslots:
                _cks = _cslots[_cpn]
                if len(_cks) == 1:
                    _cres[_cpn] = list(_cks)[0]
            if _cres:
                _CALLSITE_PARAM_CONTAINERS[_cgname] = _cres

    # TWO passes, not one, and the reason is the ordinary-function half:
    # typing the call `__genexp_0(k)` inside `def scaled(k)` needs `k`'s kind,
    # which is itself learned from the call `scaled(10)` -- and when `scaled`
    # is defined ABOVE `main` (the ordinary source order) that call has not
    # been seen yet. One pass therefore leaves the synthesized generator's
    # only argument a hole, which under the rule above is a refusal.
    #
    # ITERATED to a fixpoint, not a fixed two: each pass reads the registries
    # the previous classification left, so every link of a call chain adds one
    # pass -- `main -> outer(body) -> inner(fn) -> walk(fn)` needs three, since
    # `outer`'s param is learned from `main`, `inner`'s from `outer`'s, and
    # `walk`'s from `inner`'s. A later pass can also SHRINK a registry entry
    # (new evidence disagreeing with what an earlier pass resolved turns that
    # param into a conflict), so the iteration is not monotone; it therefore
    # stops only when a pass reproduces the previous one exactly, and is capped.
    # Hitting the cap is not trusted: every unannotated generator param is
    # recorded as a conflict instead, so a yielded one is refused, the safe
    # direction. A stable pass is the only answer that is used as is.
    _CALLSITE_MAX_PASSES = 6
    _prev_sig: str = ''
    _converged = False
    for _pass in range(_CALLSITE_MAX_PASSES):
        _one_pass()
        _classify()
        # the return-kind memos were computed against the kinds known BEFORE
        # this classification; recompute them against what it resolved
        _PTR_RET_KINDS.clear()
        _LIST_RET_KINDS.clear()
        _tables_sig: str = _callsite_tables_signature()
        if _pass > 0 and _tables_sig == _prev_sig:
            _converged = True
            break
        _prev_sig = _tables_sig
    if not _converged:
        _CALLSITE_PARAM_KINDS.clear()
        _PLAIN_CALLSITE_PARAM_KINDS.clear()
        _CALLSITE_PARAM_CONFLICTS.clear()
        _CALLSITE_PARAM_HOLE_ONLY.clear()
        for _gname, _params in gen_params.items():
            _unann = {_pn for _pn, _pa in _params if _unannotated(_pa)}
            if _unann:
                _CALLSITE_PARAM_CONFLICTS[_gname] = _unann
        _GEN_VALUE_KINDS.clear()
        _GEN_RESOLVING.clear()
        _PTR_RET_KINDS.clear()
        _LIST_RET_KINDS.clear()


# Names of this module's top-level functions referenced as VALUES (an
# identifier that is not the callee of a call): passed, stored, compared, used
# as a parameter default. A generator among them is dispatched through its
# `<base>_start` address by code that does not know its signature, which the
# C++ unit alone registers with the runtime (`mojo_gen_sig_register`), so the
# stack-switch backend declines it. Per-lower() lifetime, like `_PARAM_NAMES`.
_VALUE_USED_FUNCS: set = set()


def _scan_value_used_functions(stmts: list) -> None:
    _VALUE_USED_FUNCS.clear()
    fn_names = {s.name for s in stmts if isinstance(s, N.FunctionDef)}
    if not fn_names:
        return
    callee_ids = set()
    refs = []
    for n in gimple_exprtypes._walk_ast(stmts):
        if isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr):
            callee_ids.add(id(n.func))
        elif isinstance(n, N.IdentExpr) and n.name in fn_names:
            refs.append(n)
    for n in refs:
        if id(n) not in callee_ids:
            _VALUE_USED_FUNCS.add(n.name)
    # ...and a function named as a parameter DEFAULT (`def f(x, *, walk=leaf)`),
    # which is a value the callee dispatches through without ever naming it.
    for n in gimple_exprtypes._walk_ast(stmts):
        if isinstance(n, N.FunctionDef):
            for dv in (getattr(n, 'param_defaults', None) or {}).values():
                if isinstance(dv, N.IdentExpr) and dv.name in fn_names:
                    _VALUE_USED_FUNCS.add(dv.name)


def _is_closing_item(item) -> bool:
    e = item.expr
    return (isinstance(e, N.CallExpr) and len(e.args) == 1 and not e.kwargs
            and ((isinstance(e.func, N.MemberExpr) and e.func.member == 'closing'
                  and isinstance(e.func.obj, N.IdentExpr) and e.func.obj.name == 'contextlib')
                 or (isinstance(e.func, N.IdentExpr) and e.func.name == 'closing'))
            and isinstance(item.alias, (str, N.IdentExpr)))


def _lower_closing_withs(stmts: list) -> None:
    """`with contextlib.closing(E) as v: BODY` -> `v = E` then `try: BODY
    finally: v.close()` (what the context manager does), in every statement
    list of `stmts`, recursively, IN PLACE. A generator handle read through
    `closing(...)`'s `__enter__` value is otherwise an opaque call result no
    consumer can follow (Lib/glob.py's `_listdir`)."""
    i = 0
    while i < len(stmts):
        st = stmts[i]
        if (isinstance(st, N.WithStmt) and len(st.items) == 1
                and not getattr(st, 'is_async', False) and _is_closing_item(st.items[0])):
            it = st.items[0]
            name = it.alias.name if isinstance(it.alias, N.IdentExpr) else it.alias
            _lower_closing_withs(st.body)
            bind = N.AssignStmt(target=N.IdentExpr(name=name), value=it.expr.args[0],
                                line=st.line, col=st.col)
            fin = [N.ExprStmt(value=N.CallExpr(
                func=N.MemberExpr(obj=N.IdentExpr(name=name), member='close'),
                args=[], line=st.line, col=st.col), line=st.line, col=st.col)]
            stmts[i:i + 1] = [bind, N.TryStmt(body=st.body, handlers=[], else_body=None,
                                              finally_body=fin, line=st.line, col=st.col)]
            i += 2
            continue
        for fld in ('body', 'then_body', 'else_body', 'finally_body'):
            sub = getattr(st, fld, None)
            if isinstance(sub, list):
                _lower_closing_withs(sub)
        for el in (getattr(st, 'elifs', None) or []):
            if isinstance(el, (list, tuple)) and len(el) > 1 and isinstance(el[1], list):
                _lower_closing_withs(el[1])
        for h in (getattr(st, 'handlers', None) or []):
            if isinstance(getattr(h, 'body', None), list):
                _lower_closing_withs(h.body)
        for m in (getattr(st, 'methods', None) or []):
            if isinstance(getattr(m, 'body', None), list):
                _lower_closing_withs(m.body)
        i += 1


def _lower_callable_choices(stmts: list) -> None:
    """A local that is bound to one of several MODULE-LEVEL functions
    (`glob_in_dir = _glob2` / `_glob1` / `_glob0`, Lib/glob.py's `_iglob`) and
    only ever CALLED as the iterable of a `for` loop is a dispatch index:
    `glob_in_dir = <i>` and the loop is copied once per candidate under an
    `if glob_in_dir == <i>:` chain. Every candidate is then a direct call to a
    known function, which the generator machinery can type. Anything else the
    local is used for leaves the function untouched. IN PLACE, per function."""
    import copy as _copy
    fn_names = set(st.name for st in stmts if isinstance(st, N.FunctionDef))

    def _rewrite_fn(fd):
        binds: dict = {}
        for n in _walk(fd):
            if isinstance(n, N.AssignStmt) and isinstance(n.target, N.IdentExpr):
                binds.setdefault(n.target.name, []).append(n)
        params = set(pp[0] if isinstance(pp, (tuple, list)) else pp for pp in fd.params)
        cands = {}
        for nm, assigns in binds.items():
            if nm in params or len(assigns) < 2:
                continue
            fs = []
            ok = True
            for a in assigns:
                if isinstance(a.value, N.IdentExpr) and a.value.name in fn_names:
                    if a.value.name not in fs:
                        fs.append(a.value.name)
                else:
                    ok = False
            if ok and len(fs) >= 2:
                cands[nm] = fs
        if not cands:
            return
        # every other use must be the callee of a `for` iterable
        good = {}
        for nm, fs in cands.items():
            loops = []
            bad = False
            total = sum(1 for n in _walk(fd) if isinstance(n, N.IdentExpr) and n.name == nm)
            n_assign = len(binds[nm])
            n_loop = 0
            for n in _walk(fd):
                if (isinstance(n, N.ForStmt) and isinstance(n.iterable, N.CallExpr)
                        and isinstance(n.iterable.func, N.IdentExpr)
                        and n.iterable.func.name == nm):
                    n_loop += 1
            # identifier occurrences: one per assignment target + one per loop callee
            if total == n_assign + n_loop and n_loop >= 1:
                good[nm] = fs
        if not good:
            return

        def _walk_lists(body):
            # An eager list of `(statement-list, index)` pairs, NOT a
            # recursive generator. The caller materializes the walk with
            # `list(...)` before it mutates anything, so the order and the
            # positions are identical either way; as a plain function its
            # dynamic `getattr` is lowered by the ordinary codegen, while a
            # generator of this shape is refused by the C++ coroutine
            # companion (and `compile_to_gimple`, which builds the
            # self-host binary, cannot link that companion at all).
            out = []
            for i, st in enumerate(list(body)):
                out.append((body, i))
                for fld in ('body', 'then_body', 'else_body', 'finally_body'):
                    sub = getattr(st, fld, None)
                    if isinstance(sub, list):
                        out.extend(_walk_lists(sub))
                for el in (getattr(st, 'elifs', None) or []):
                    if isinstance(el, (list, tuple)) and len(el) > 1 and isinstance(el[1], list):
                        out.extend(_walk_lists(el[1]))
                for h in (getattr(st, 'handlers', None) or []):
                    if isinstance(getattr(h, 'body', None), list):
                        out.extend(_walk_lists(h.body))
            return out

        for body, i in _walk_lists(fd.body):
            st = body[i]
            if (isinstance(st, N.AssignStmt) and isinstance(st.target, N.IdentExpr)
                    and st.target.name in good and isinstance(st.value, N.IdentExpr)):
                fs = good[st.target.name]
                st.value = N.IntLiteral(value=fs.index(st.value.name),
                                        line=st.line, col=st.col)
                _walk_ast_invalidate(st)
        for body, i in list(_walk_lists(fd.body)):
            st = body[i]
            if (isinstance(st, N.ForStmt) and isinstance(st.iterable, N.CallExpr)
                    and isinstance(st.iterable.func, N.IdentExpr)
                    and st.iterable.func.name in good):
                nm = st.iterable.func.name
                fs = good[nm]
                branches = []
                for k, fname in enumerate(fs):
                    loop = _deep_copy_stmt(st)
                    loop.iterable.func = N.IdentExpr(name=fname, line=st.line, col=st.col)
                    branches.append(loop)
                chain = branches[-1:]
                for k in range(len(fs) - 2, -1, -1):
                    chain = [N.IfStmt(
                        condition=N.BinaryOp(op='==', left=N.IdentExpr(name=nm),
                                             right=N.IntLiteral(value=k)),
                        then_body=[branches[k]], elifs=[], else_body=chain,
                        line=st.line, col=st.col)]
                body[i] = chain[0]
                _walk_ast_invalidate(body)

    for st in stmts:
        if isinstance(st, N.FunctionDef):
            _rewrite_fn(st)
        elif isinstance(st, N.StructDef):
            for m in (getattr(st, 'methods', None) or []):
                _rewrite_fn(m)


def _str_param_callsites(outer, sources, names) -> set:
    """The subset of unannotated parameter `names` of `outer` whose EVERY
    visible call in `sources` passes a provably-str literal argument
    (`_argkind(arg, None) == 'p'` or an omitted-to-str-literal default, via
    `_callsite_arg_expr`), with at least one such call. The str twin of
    `_bool_param_callsites`, recomputed here for the same reason (the lift
    runs before the call-site scan). A spread, an unprovable argument, or
    no visible call disqualifies: typing the capture `str` on thinner
    evidence would render a non-string word through the str helpers."""
    positions = {}
    for _i in range(len(outer.params)):
        _pn = outer.params[_i][0]
        if not _pn.startswith('*') and _pn.lstrip('*') in names:
            positions[_pn.lstrip('*')] = _i
    if not positions:
        return set()
    seen = set()
    bad = set()
    for _src in sources:
        if not _src:
            continue
        for _call, _enc in scoped_calls(_src):
            _fn = _call.func
            _matches = (isinstance(_fn, N.IdentExpr) and _fn.name == outer.name) or \
                (isinstance(_fn, N.MemberExpr) and _fn.member == outer.name)
            if not _matches:
                continue
            for _nm, _pi in positions.items():
                _e = _callsite_arg_expr(_call, _nm, _pi, outer)
                if _e is None or _argkind(_e, None) != 'p':
                    bad.add(_nm)
                else:
                    seen.add(_nm)
    return seen - bad


def _container_param_callsites(outer, sources, names) -> dict:
    """{name: 'MojoList *'/'MojoDict *'} for unannotated parameters `names`
    of `outer` whose EVERY visible call in `sources` passes a syntactic
    container literal (or omits to a container-literal default, answered by
    `_callsite_arg_expr`), all agreeing on one container C type, with at
    least one such call. The container twin of `_bool_param_callsites`:
    recomputed here because `_lower_escaping_generators` runs before the
    call-site scan populates `_CALLSITE_PARAM_CONTAINERS`. A spread, an
    unprovable argument, a disagreeing container, or no visible call
    disqualifies the name — an unseen caller could still pass a scalar."""
    positions = {}
    for _i in range(len(outer.params)):
        _pn = outer.params[_i][0]
        if not _pn.startswith('*') and _pn.lstrip('*') in names:
            positions[_pn.lstrip('*')] = _i
    if not positions:
        return {}
    seen = set()
    bad = set()
    agreed: dict = {}
    for _src in sources:
        if not _src:
            continue
        for _call, _enc in scoped_calls(_src):
            _fn = _call.func
            _matches = (isinstance(_fn, N.IdentExpr) and _fn.name == outer.name) or \
                (isinstance(_fn, N.MemberExpr) and _fn.member == outer.name)
            if not _matches:
                continue
            for _nm, _pi in positions.items():
                _e = _callsite_arg_expr(_call, _nm, _pi, outer)
                _cf = _container_facts_of(_e, None) if _e is not None else None
                if _cf is None or not (gimple_ctypes.TypeLattice.is_dict(_cf[0]) or gimple_ctypes.TypeLattice.is_list(_cf[0])):
                    bad.add(_nm)
                else:
                    seen.add(_nm)
                    if _nm in agreed and agreed[_nm] != _cf[0]:
                        bad.add(_nm)
                    agreed[_nm] = _cf[0]
    return {_nm: _ct for _nm, _ct in agreed.items()
            if _nm in seen and _nm not in bad}


def _container_capture_kind(name: str, outer, outer_idx: dict,
                            param_container_ok: dict) -> str | None:
    """'list'/'dict' when the enclosing name `name` provably holds that
    container, so a moved generator must take it as a `list`/`dict`
    parameter instead of the dynamic `object` word (which dispatched
    `.index`/`.count` through the runtime getattr table and missed). The
    container twin of `_is_str_capture`: an annotated container parameter
    of `outer`, call-site-proven container parameter
    (`_container_param_callsites`), or a local whose ONE binder is a
    list/tuple/dict display. Anything else keeps `object`."""
    for _pn, _pa in outer.params:
        if _pn.lstrip('*') == name and isinstance(_pa, str):
            if _pa == 'list' or _pa.startswith('list[') \
                    or _pa == 'List' or _pa.startswith('List['):
                return 'list'
            if _pa == 'dict' or _pa.startswith('dict[') \
                    or _pa == 'Dict' or _pa.startswith('Dict['):
                return 'dict'
            return None
    _ok = (param_container_ok or {}).get(name)
    if gimple_ctypes.TypeLattice.is_list(_ok):
        return 'list'
    if gimple_ctypes.TypeLattice.is_dict(_ok):
        return 'dict'
    _val = unique_literal_value(name, outer_idx, {})
    if isinstance(_val, (N.ListExpr, N.TupleExpr)):
        return 'list'
    if isinstance(_val, N.DictExpr):
        return 'dict'
    return None


def _is_str_capture(name: str, outer, outer_idx: dict) -> bool:
    """Is the enclosing name `name` a str, so that a moved generator must take
    it as a `str` parameter? Either an annotated `str` parameter of `outer`, or
    a local whose ONE binder in `outer`'s scope is a string literal
    (`label = "L"` / `var label = "L"`, the same single-binder rule
    `literal_bindings.unique_literal_value` applies everywhere else). Any
    other capture keeps the `object` parameter it always had: typing a str
    capture as `object` made the caller pass the raw pointer and the moved
    body read it as an integer (a silent garbage print)."""
    for _pn, _pa in outer.params:
        if _pn.lstrip('*') == name:
            return _pa in _STRING_ANNS
    val = unique_literal_value(name, outer_idx, {})
    return isinstance(val, N.StringLiteral) and not val.is_bytes


def _ann_is_bool(ann) -> bool:
    """Does this annotation SPELL bool (`bool` / `Bool`, as a bare string or
    as a type node carrying that name)? The capture-evidence counterpart of
    `_pa in _STRING_ANNS` in `_is_str_capture`, widened for the local-binder
    arm where an annotation may still be a node (see `_ann_kind`)."""
    if isinstance(ann, str):
        return ann in _BOOL_ANNS
    return getattr(ann, 'name', None) in _BOOL_ANNS


def _provably_bool_expr(expr, enc, mod_index, enc_idx_cache) -> bool:
    """Is `expr` syntactically guaranteed to evaluate to a bool (not merely
    to a 0/1 int)? The evidence `_bool_param_callsites` accepts for one
    argument passed to an unannotated parameter:

      * a `True`/`False` literal, a comparison (`a == b`, ...), a `not x` --
        the shapes whose Python result TYPE is bool by syntax, the same
        ones `_literal_kind`/`_yield_kind` score 'b';
      * a `bool(x)` / `Bool(x)` constructor call, which normalises any
        argument to 0/1 (`_NUMERIC_CTORS` scores it 'b' too);
      * a bare name whose ONE binder in its enclosing scope (`enc`, or the
        module when `enc` is None) is a bool literal, or which is `enc`'s
        own `bool`-annotated parameter with no second binder -- the
        single-binder rule of `literal_bindings`, which is also what keeps
        a rebind (`x = 5` after `x: bool`) from counting.

    Anything else (a call result, a parameter of unknown annotation, a
    name with two binders) is not evidence, and the caller keeps the
    `object` capture it had."""
    if isinstance(expr, N.BoolLiteral):
        return True
    if isinstance(expr, N.UnaryOp) and expr.op == 'not':
        return True
    if isinstance(expr, N.BinaryOp) and expr.op in _YIELD_CMP_OPS:
        return True
    if (isinstance(expr, N.CallExpr) and isinstance(expr.func, N.IdentExpr)
            and _NUMERIC_CTORS.get(expr.func.name) == 'b'):
        return True
    if not isinstance(expr, N.IdentExpr):
        return False
    if isinstance(enc, N.FunctionDef):
        _idx = enc_idx_cache.get(id(enc))
        if _idx is None:
            _idx = scope_index(enc)
            enc_idx_cache[id(enc)] = _idx
        if len(_idx.get(expr.name, [])) == 1 and _idx[expr.name][0] is enc:
            for _pn, _pa in enc.params:
                if _pn.lstrip('*') == expr.name:
                    return _ann_is_bool(_pa)
            return False
        _val = unique_literal_value(expr.name, _idx, mod_index)
        return isinstance(_val, N.BoolLiteral)
    _val = unique_literal_value(expr.name, {}, mod_index)
    return isinstance(_val, N.BoolLiteral)


def _callsite_arg_expr(node, pname: str, pi: int, outer):
    """The expression `node` (a call to `outer`) passes for the parameter at
    position `pi` named `pname`, or None when this call site cannot say:
    a `*` spread reaches the position, a `**` spread stands where a keyword
    would, or the argument is omitted and the parameter has no default.
    An omitted argument WITH a default answers the default expression --
    that is the value the callee receives. Mirrors the hole rules
    `_scan_callsite_param_kinds` applies to the same spreads."""
    _kw_expr = None
    _kw_spread = False
    for _kn, _kv in getattr(node, 'kwargs', []) or []:
        if _kn == pname:
            _kw_expr = _kv
        elif _kn in ('*', '**'):
            _kw_spread = True
    _pos = []
    _star_at = None
    for _a in node.args or []:
        if isinstance(_a, N.UnaryOp) and _a.op == '*':
            _star_at = len(_pos)
            break
        if isinstance(_a, N.UnaryOp) and _a.op == '**':
            _kw_spread = True
            continue
        _pos.append(_a)
    if _kw_expr is not None:
        return _kw_expr
    if _kw_spread:
        return None
    if pi < len(_pos):
        return _pos[pi]
    if _star_at is not None:
        return None
    _defaults = getattr(outer, 'param_defaults', None) or {}
    if pname in _defaults:
        return _defaults[pname]
    return None


def _bool_param_callsites(outer, sources, names) -> set:
    """The subset of the unannotated parameter `names` of `outer` for which
    EVERY call to `outer` visible in `sources` (this module's statements
    plus the import-closure statements `lower` was handed) passes a
    provably-bool argument (`_provably_bool_expr`), with at least one such
    call. A call through a spread, a call passing anything unprovable, or
    no visible call at all disqualifies the name: an unseen caller could
    still pass an int, and typing the capture `bool` would then render
    that int as True/False. This is the same whole-module call-site
    evidence `_scan_callsite_param_kinds` records into
    `_PLAIN_CALLSITE_PARAM_KINDS` for ordinary defs -- recomputed here,
    narrowly, because `_lower_escaping_generators` runs BEFORE that scan
    populates the registry (and the registry at this point holds the
    PREVIOUS module's tables, never this one's)."""
    positions = {}
    for _i in range(len(outer.params)):
        _pn = outer.params[_i][0]
        if not _pn.startswith('*') and _pn.lstrip('*') in names:
            positions[_pn.lstrip('*')] = _i
    if not positions:
        return set()
    seen = set()
    bad = set()
    enc_idx_cache = {}
    for _src in sources:
        if not _src:
            continue
        mod_index = binding_index(_src)
        for _call, _enc in scoped_calls(_src):
            _fn = _call.func
            _matches = (isinstance(_fn, N.IdentExpr) and _fn.name == outer.name) or \
                (isinstance(_fn, N.MemberExpr) and _fn.member == outer.name)
            if not _matches:
                continue
            for _nm, _pi in positions.items():
                _e = _callsite_arg_expr(_call, _nm, _pi, outer)
                if _e is None:
                    bad.add(_nm)
                else:
                    seen.add(_nm)
                    if not _provably_bool_expr(_e, _enc, mod_index, enc_idx_cache):
                        bad.add(_nm)
    return seen - bad


def _is_bool_capture(name: str, outer, outer_idx: dict, param_bool_ok: set) -> bool:
    """Is the enclosing name `name` a bool, so that a moved generator must
    take it as a `bool` parameter? The bool twin of `_is_str_capture`:

      * `outer`'s own `bool`-annotated parameter -- but only with its
        parameter binder as the name's ONE binder in `outer` (`_lower_escaping_
        generators` already refuses to move a generator when the name is
        rebound after the `def`; a rebind BEFORE it could store a non-bool,
        so it disqualifies here too);
      * an unannotated parameter every visible call site of `outer` passes
        a provably-bool value for (`param_bool_ok`, from
        `_bool_param_callsites`) -- the `def outer(showtb): ... outer(False)`
        repro, where the binder is the parameter and the bool-ness lives at
        the call sites;
      * a local whose ONE binder in `outer`'s scope is a bool literal
        (`showtb = False`), or carries a `bool` annotation.

    Typing such a capture `object` made the caller hand the moved body a
    plain 0/1 int64 word, and `print` rendered it `0`/`1` -- a silently
    wrong result at exit 0. Any other capture keeps the `object` parameter
    it always had."""
    for _pn, _pa in outer.params:
        if _pn.lstrip('*') == name:
            if len(outer_idx.get(name, [])) != 1:
                return False
            if _ann_is_bool(_pa):
                return True
            return name in param_bool_ok
    val = unique_literal_value(name, outer_idx, {})
    if isinstance(val, N.BoolLiteral):
        return True
    _sites = outer_idx.get(name, [])
    if len(_sites) == 1:
        return _ann_is_bool(getattr(_sites[0], 'type_ann', None))
    return False


def _evidently_int_name(name: str, body: list) -> bool:
    """Does `body` use `name` in a way only an integer supports: a `range(...)`
    argument, an operand of arithmetic / comparison with an integer literal, or
    a subscript index? Such a parameter is left for the ordinary solver (tight
    int64_t); any other parameter of an escaping generator is supplied by
    callers the compiler cannot see and is declared a dynamic word."""
    for n in _walk(body) if not isinstance(body, list) else [x for b in body for x in _walk(b)]:
        if (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr) and n.func.name == 'range'):
            for a in n.args:
                if isinstance(a, N.IdentExpr) and a.name == name:
                    return True
        elif isinstance(n, N.BinaryOp):
            for x, y in ((n.left, n.right), (n.right, n.left)):
                if (isinstance(x, N.IdentExpr) and x.name == name
                        and isinstance(y, N.IntLiteral)):
                    return True
        elif isinstance(n, N.SubscriptExpr):
            if isinstance(n.index, N.IdentExpr) and n.index.name == name:
                return True
    return False


def _desugar_attr_tuple_assign(stmts: list) -> None:
    """`append, extend = buf.append, buf.extend` -> two plain assignments.

    A parallel assignment whose targets are plain names and whose right side is a
    same-length tuple of expressions that mention none of those names is exactly
    its sequential spelling. Done only when an element is an attribute read: that
    is the bound-method-value shape (`fnmatch._join_translated_parts`), which the
    tuple-assignment lowering types as a word and then calls through a data
    address, while a plain `x = obj.method` assignment gets the right carrier."""
    def _names(e):
        out = set()
        for n in _walk(e):
            if isinstance(n, N.IdentExpr):
                out.add(n.name)
        return out

    def _fix(body):
        out = []
        for st in body:
            if (isinstance(st, N.AssignStmt)
                    and isinstance(st.target, N.TupleExpr)
                    and isinstance(st.value, (N.TupleExpr, N.ListExpr))
                    and getattr(st, 'type_ann', None) is None
                    and len(st.target.elements) == len(st.value.elements)
                    and all(isinstance(t, N.IdentExpr) for t in st.target.elements)
                    and len({t.name for t in st.target.elements}) == len(st.target.elements)
                    and any(isinstance(e, N.MemberExpr) for e in st.value.elements)):
                tnames = {t.name for t in st.target.elements}
                if all(not (_names(e) & tnames) for e in st.value.elements):
                    for t, e in zip(st.target.elements, st.value.elements):
                        out.append(N.AssignStmt(target=t, value=e, line=st.line,
                                                col=getattr(st, 'col', 0)))
                    continue
            out.append(st)
        return out

    for root in stmts:
        for n in _walk(root):
            for fld in ('body', 'then_body', 'else_body', 'finally_body'):
                sub = getattr(n, fld, None)
                if isinstance(sub, list) and sub and any(isinstance(x, N.AssignStmt) and isinstance(x.target, N.TupleExpr) for x in sub):
                    new = _fix(sub)
                    if len(new) != len(sub):
                        setattr(n, fld, new)
                        _walk_ast_invalidate(n)


def _order_callees_first(moved: list, start: int) -> None:
    """Reorder `moved[start:]` so a generator follows the ones it calls
    (mock_open's `_readline_side_effect` delegates to the later-defined
    `_iter_side_effect`): a consumed generator must be registered first."""
    pending = moved[start:]
    names = set()
    for fd in pending:
        names.add(fd.name)
    done: list = []
    seen = set()

    def _visit(fd):
        if fd.name in seen:
            return
        seen.add(fd.name)
        for n in _walk(fd):
            if (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                    and n.func.name in names):
                for other in pending:
                    if other.name == n.func.name:
                        _visit(other)
        done.append(fd)

    for fd in pending:
        _visit(fd)
    moved[start:] = done


def _late_binding_stmt(outer: N.FunctionDef, c: dict, name: str,
                       late: list, cand: dict):
    """The statement of `outer.body` after which a moved generator's closure can
    be built when it reads `late`, names bound below its `def` -- or None.

    Each name must be bound exactly once in `outer` (not a parameter, not
    `nonlocal` anywhere), by a top-level assignment, and nothing up to the last
    such statement may mention the generator: then every start and resume sees
    the one value the name ever has."""
    if len(c['path']) != 1:
        return None
    params = set()
    for pn, _pa in outer.params:
        params.add(pn.lstrip('*'))
    for n in _walk(outer):
        if isinstance(n, N.NonlocalStmt):
            for cn in late:
                if cn in n.names:
                    return None
    last = -1
    for cn in late:
        if cn in params:
            return None
        sites = 0
        for n in gimple_exprtypes._walk_own_body(outer.body):
            if cn in gimple_exprtypes._binding_node_names(n):
                sites += 1
        if sites != 1:
            return None
        found = -1
        for i in range(len(outer.body)):
            st = outer.body[i]
            if isinstance(st, (N.AssignStmt, N.VarDecl)) \
                    and cn in gimple_exprtypes._binding_node_names(st):
                found = i
        if found < 0:
            return None
        if found > last:
            last = found
    for i in range(last + 1):
        st = outer.body[i]
        if isinstance(st, N.FunctionDef) and st.name in cand:
            continue
        for n in _walk(st):
            if isinstance(n, N.IdentExpr) and n.name == name:
                return None
    return outer.body[last]


def _collect_scoped_inner_gens(body: list) -> list:
    """Every sync generator `def` in `body`'s OWN scope, at any block depth
    (inside `if`/`for`/`try`/`with`/`match` statement lists, but not inside
    another `def`), as `(container_list, index, node, path)` where `path`
    is the list of `(list, index)` pairs from `body` itself down to the
    containing list -- the "statements after this def" a rebound check
    needs at every level. summarize_stats' `iter_parts` (`def` inside
    `if isinstance(part_iter, list):` in `Section.__init__`) is the shape
    the direct-statements-only scan missed."""
    out: list = []

    def _is_node(v) -> bool:
        # Not `getattr(type(v), '__dataclass_fields__')`: see cpp_core's walks.
        return len(N._ast_field_names(v)) > 0

    def _visit_list(lst, path):
        for ix, e in enumerate(lst):
            if isinstance(e, N.FunctionDef):
                if getattr(e, 'is_generator', False) and not getattr(e, 'is_async', False):
                    out.append((lst, ix, e, path + [(lst, ix)]))
                continue
            if isinstance(e, N.StructDef):
                continue        # a class's methods are not this scope's defs
            if _is_node(e):
                _visit_node(e, path + [(lst, ix)])

    def _visit_node(node, path):
        for v in vars(node).values():
            if isinstance(v, list):
                if v and all(_is_node(e) for e in v):
                    _visit_list(v, path)
            elif _is_node(v):
                _visit_node(v, path)

    _visit_list(body, [])
    return out


def _lower_escaping_generators(stmts: list, closure_stmts: list = ()) -> None:
    """A SYNC generator defined inside a plain function or method that reads the
    enclosing scope and cannot stay nested -- it ESCAPES as a value
    (`def make(k): def gen(n): yield n * k; return gen`), or the stack-switch
    hoist (`_hoist_nested_sync_generator`) does not take it -- moves to module
    level IN PLACE as `<outer>__<inner>__esc`, with the names it reads as LEADING
    parameters (a by-value capture: only taken when nothing rebinds the name after
    the `def`, which is exactly when a snapshot equals Python's
    read-at-each-resume). So it is an ordinary module generator the existing
    backends type and compile.

      * A call to it (from the enclosing function, or from another moved sibling,
        which then captures what the callee does) is a direct call with the
        captured names ahead of the arguments.
      * One that ESCAPES also leaves its `def` behind as a variadic closure
        `def gen(*a, **kw)`, which starts the moved generator with the captured
        values and the caller's arguments (`mojo_gen_call_with`: names and defaults
        bind through the registered signature). The closure is the callable value
        (`return gen`); a `for` over what a call through it returns drains the
        handle (`mojo_iter_word`).

    A capture-free generator that never escapes moves too when the stack-switch
    lowering takes it.

    Left alone: a capturing generator that never escapes and that the stack-switch
    hoist takes (it stays tight, called by name), one with decorators / keyword-only / star
    parameters, one that assigns a `nonlocal`, one that calls an ordinary nested
    helper of the enclosing function, and one reading a name another nested def
    provides."""
    import copy as _copy
    moved = []
    owners = []
    # A subclass inherits a method by SHARING the base's FunctionDef, so the
    # moved generator (bound to one concrete receiver class) would be shared too,
    # and `self.<method>()` inside it would reach the BASE's override. Give every
    # module-local descendant that does not override such a method its own copy
    # first, so each class moves its own generator.
    _structs = {}
    for _st in stmts:
        if isinstance(_st, N.StructDef):
            _structs[_st.name] = _st

    def _has_nested_gen(_fn):
        return bool(_collect_scoped_inner_gens(_fn.body))

    # `str` annotated: compiled, an unannotated name was looked up in `bases` as a WORD, by
    # pointer, so no subclass was ever found and inherited methods got no copy.
    def _descendants(_base_name: str, _above: list):
        out = []
        for _sd in _structs.values():
            # `_above`: two classes of one name can make the by-name base graph
            # cyclic (a local `class It(It)`).
            if (_sd.name not in _above
                    and _base_name in (getattr(_sd, 'bases', None) or [])):
                out.append(_sd)
                out.extend(_descendants(_sd.name, _above + [_sd.name]))
        return out

    for _st in list(_structs.values()):
        for _m in list(_st.methods or []):
            if not (isinstance(_m, N.FunctionDef) and method_receiver_kind(_m) == 'self'
                    and _has_nested_gen(_m)):
                continue
            for _d in _descendants(_st.name, [_st.name]):
                if any(getattr(_dm, 'name', None) == _m.name for _dm in (_d.methods or [])):
                    continue
                _d.methods.append(_deep_copy_stmt(_m))
    for _st in stmts:
        if isinstance(_st, N.FunctionDef):
            owners.append((_st, None))
        elif isinstance(_st, N.StructDef):
            for _m in (_st.methods or []):
                if isinstance(_m, N.FunctionDef) and method_receiver_kind(_m) == 'self':
                    owners.append((_m, _st.name))
    for outer, owner_struct in owners:
        if not (isinstance(outer, N.FunctionDef) and not getattr(outer, 'is_generator', False)
                and not getattr(outer, 'is_async', False)):
            continue
        # Every name `outer` binds in its own scope, not only the top-level ones:
        # `select_next` is assigned under an `if` yet read by the generator
        # whenever that branch ran.
        _bound = set()
        for _pn, _pa in outer.params:
            _bound.add(_pn)
        for _bn in gimple_exprtypes._walk_own_body(outer.body):
            _bound |= gimple_exprtypes._binding_node_names(_bn)
        sibling_defs = {}
        for _d in outer.body:
            if isinstance(_d, N.FunctionDef):
                sibling_defs[_d.name] = _d
        # name -> {'node', 'ix', 'container', 'path', 'escapes', 'caps'}
        # Generators in `outer`'s own scope at any block depth (a `def`
        # inside an `if` in a method, summarize_stats' `iter_parts`), not
        # only direct statements: the trampoline replaces the def in its
        # containing statement list, and the rebound check walks every
        # level of `path`.
        allgens = {}
        for _cont, ix, inner, _path in _collect_scoped_inner_gens(outer.body):
            if inner.decorators or inner.kwonly:
                continue
            if any(isinstance(n, N.NonlocalStmt) for n in _walk(inner)):
                continue
            escapes = not _only_called_in(outer, inner.name)
            _fs = gimple_exprtypes._fstring_field_names(inner.body)
            _own = set()
            for _pn, _pa in inner.params:
                _own.add(_pn)
            _own |= gimple_ctypes._declared_vars_body(inner.body)
            _used = set()
            for _b in _capture_scan_body(inner.body):
                _used |= gimple_ctypes._used_idents_node(_b)
            caps = set(((_used | _fs) - _own) & _bound)
            allgens[inner.name] = {'node': inner, 'ix': ix, 'container': _cont,
                                   'path': _path, 'escapes': escapes,
                                   'caps': caps, 'own': _own}
        # Bool evidence for this owner's captures, computed once (the
        # call-site scan walks the whole module, so only when a capture is
        # an unannotated parameter that could need it). `outer_idx` is
        # computed here rather than at the typing loop below because the
        # move decision itself needs it: a generator capturing a provably
        # bool name must move even when the stack-switch hoist would take
        # it, because the hoist boxes the capture through the i64 cell
        # (`_BOX_SHIMS['i']`, the one home for int-or-bool) and the moved
        # body's read of that cell is a plain int64_t -- `print(flag)`
        # rendered `0`/`1`. The moved form instead hands the generator a
        # `bool` parameter (see the capture typing below).
        outer_idx = scope_index(outer)
        _bool_needed = set()
        for _nm2, _c2 in allgens.items():
            for _cn2 in _c2['caps']:
                for _pn2, _pa2 in outer.params:
                    if (_pn2.lstrip('*') == _cn2 and not _pn2.startswith('*')
                            and not _ann_is_bool(_pa2)
                            and len(outer_idx.get(_cn2, [])) == 1):
                        _bool_needed.add(_cn2)
        _bool_param_ok = _bool_param_callsites(
            outer, [stmts] + list(closure_stmts), _bool_needed) \
            if _bool_needed else set()
        # Container evidence for captures, same recomputation reason: a
        # list/dict capture typed `object` dispatches its methods through
        # the runtime getattr table and misses (AttributeError: index).
        _container_needed = set()
        for _nm2, _c2 in allgens.items():
            for _cn2 in _c2['caps']:
                for _pn2, _pa2 in outer.params:
                    if (_pn2.lstrip('*') == _cn2 and not _pn2.startswith('*')
                            and _pa2 is None):
                        _container_needed.add(_cn2)
        _container_param_ok = _container_param_callsites(
            outer, [stmts] + list(closure_stmts), _container_needed) \
            if _container_needed else {}
        _str_needed = set()
        for _nm2, _c2 in allgens.items():
            for _cn2 in _c2['caps']:
                for _pn2, _pa2 in outer.params:
                    if (_pn2.lstrip('*') == _cn2 and not _pn2.startswith('*')
                            and _pa2 is None):
                        _str_needed.add(_cn2)
        _str_param_ok = _str_param_callsites(
            outer, [stmts] + list(closure_stmts), _str_needed) \
            if _str_needed else set()
        # Which of them move: every escaping one, and a non-escaping one the
        # stack-switch hoist does not take (`_hoist_nested_sync_generator`'s own
        # conditions) or that a moved generator calls.
        cand = {}
        for nm, c in allgens.items():
            inner = c['node']
            if c['escapes']:
                cand[nm] = c
                continue
            plan = _nested_async_capture_plan(inner, outer, self_struct=owner_struct) \
                if _eligible(inner)[0] else None
            uses_self = owner_struct is not None and 'self' in _nested_async_free_vars(inner, outer)
            a3 = (plan is not None and (plan or uses_self)
                  and not (uses_self and (_generator_result_escapes(outer, nm)
                                          or _calls_in_nested_defs(outer, inner))))
            _bool_cap = False
            for _cn3 in c['caps']:
                if _is_bool_capture(_cn3, outer, outer_idx, _bool_param_ok):
                    _bool_cap = True
                    break
            if (_bool_cap or not a3) and not (uses_self and _generator_result_escapes(outer, nm)):
                # (a generator handed OUT of the method while holding `self`
                # would outlive the receiver: that stays refused)
                cand[nm] = c
        changed = True
        while changed:
            changed = False
            for nm in list(cand):
                for n in _walk(cand[nm]['node']):
                    if (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                            and n.func.name in allgens and n.func.name not in cand):
                        cand[n.func.name] = allgens[n.func.name]
                        changed = True
        # A candidate whose body calls (or reads) an ordinary nested helper, or
        # a sibling generator that is not itself a candidate, cannot move: the
        # helper is not visible at module level.
        changed = True
        while changed:
            changed = False
            for nm in list(cand):
                inner = cand[nm]['node']
                bad = False
                for n in _walk(inner):
                    if (isinstance(n, N.IdentExpr) and n.name in sibling_defs
                            and n.name not in cand and n.name not in cand[nm]['own']):
                        bad = True
                    if (isinstance(n, N.IdentExpr) and n.name in cand and n.name == nm):
                        pass
                if bad:
                    del cand[nm]
                    changed = True
        # Transitive captures: calling a sibling means passing what it captures.
        changed = True
        while changed:
            changed = False
            for nm, c in cand.items():
                for n in _walk(c['node']):
                    if (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                            and n.func.name in cand and n.func.name != nm):
                        extra = cand[n.func.name]['caps'] - c['caps']
                        if extra:
                            c['caps'] |= (extra & _bound)
                            changed = True
        for nm in list(cand):
            c = cand[nm]
            caps = sorted(c['caps'])
            # Statements after the def at EVERY level of its containing
            # path (a block-nested def's later siblings, then whatever
            # follows the enclosing blocks in `outer`): a rebinding at any
            # of them would make the trampoline's snapshot stale.
            after = [s for _lst, _ix in c['path'] for s in _lst[_ix + 1:]]
            late: list = []
            for cn in caps:
                if any(cn in gimple_exprtypes._binding_node_names(n) for n in gimple_exprtypes._walk_ast(after)):
                    late.append(cn)
            # A name bound once, further down (mock_open's `handle`), is not a
            # rebinding: nothing may mention the generator before it, so the
            # escaping closure moves down to just after that binding.
            rebound = False
            c['late'] = None
            if late:
                c['late'] = _late_binding_stmt(outer, c, nm, late, cand)
                rebound = c['late'] is None
            # A capture-free generator that ESCAPES as a value still moves:
            # the variadic trampoline left at its def site is the callable
            # value callers dispatch through (`mojo_gen_call_with`), and
            # without the move the nested def was lifted as an ordinary
            # closure whose call returned a handle no consumer could drive
            # (summarize_stats' `iter_optimization_tables`, stored as
            # `Section.part_iter`). A non-escaping capture-free candidate
            # stays with the hoist/nested-claim machinery, as before.
            # ...unless the stack-switch lowering takes it: the only other
            # home of a capture-free one is the C++ companion, which a single
            # `.ci` cannot carry.
            if rebound or (len(caps) == 0 and not c['escapes']
                           and not _eligible(c['node'])[0]):
                del cand[nm]
                continue
            c['caps'] = caps
        # A generator calling a dropped sibling cannot move either.
        changed = True
        while changed:
            changed = False
            for nm in list(cand):
                for n in _walk(cand[nm]['node']):
                    if (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                            and n.func.name in sibling_defs and n.func.name not in cand
                            and n.func.name != nm):
                        del cand[nm]
                        changed = True
                        break
        if not cand:
            continue
        for nm, c in cand.items():
            c['base'] = (f'{owner_struct}__' if owner_struct else '') + f'{outer.name}__{nm}__esc'
            _ESC_MOVED[c['base']] = (id(outer), outer.name, nm)
            # The moved generator's OWN parameters take proven literal
            # kinds from its direct calls in `outer` (computed before the
            # rewrite below prepends captures): unanimous str/container
            # evidence types the parameter instead of the dynamic word,
            # so a needle parameter reaches the typed dispatch arms.
            _pk_seen = {}
            _pk_bad = set()
            for _n in _walk(outer):
                if not (isinstance(_n, N.CallExpr)
                        and isinstance(_n.func, N.IdentExpr)
                        and _n.func.name == nm):
                    continue
                _pairs = []
                for _i2, _a2 in enumerate(getattr(_n, 'args', []) or []):
                    if _i2 < len(c['node'].params):
                        _pairs.append((c['node'].params[_i2][0], _a2))
                for _kn2, _a2 in (getattr(_n, 'kwargs', None) or []):
                    _pairs.append((_kn2, _a2))
                for _pn2, _a2 in _pairs:
                    if _pn2.startswith('*'):
                        continue
                    if isinstance(_a2, N.UnaryOp) and _a2.op in ('*', '**'):
                        _pk_bad.add(_pn2)
                        continue
                    _cf2 = _container_facts_of(_a2, None)
                    _ann2 = None
                    if _cf2 is not None and gimple_ctypes.TypeLattice.is_list(_cf2[0]):
                        _ann2 = 'list'
                    elif _cf2 is not None and gimple_ctypes.TypeLattice.is_dict(_cf2[0]):
                        _ann2 = 'dict'
                    elif _argkind(_a2, None) == 'p':
                        _ann2 = 'str'
                    if _ann2 is None:
                        _pk_bad.add(_pn2)
                    elif _pn2 in _pk_seen and _pk_seen[_pn2] != _ann2:
                        _pk_bad.add(_pn2)
                    else:
                        _pk_seen[_pn2] = _ann2
            c['param_kinds'] = {_p3: _a3 for _p3, _a3 in _pk_seen.items()
                                if _p3 not in _pk_bad}

        def _mk(nm0, ln0, col0):
            return N.IdentExpr(name=nm0, line=ln0, col=col0)

        def _direct_calls(root, in_moved):
            """Rewrite calls to candidates under `root` into direct calls of the
            moved generator with the captured names ahead of the arguments. In the
            enclosing body only called-only candidates (an escaping one keeps its
            closure there)."""
            for n in _walk(root):
                if (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                        and n.func.name in cand
                        and (in_moved or not cand[n.func.name]['escapes'])
                        and not getattr(n, '_esc_done', False)):
                    t = cand[n.func.name]
                    pre = [_mk(cn, n.line, getattr(n, 'col', 0)) for cn in t['caps']]
                    n.func = _mk(t['base'], n.func.line, getattr(n.func, 'col', 0))
                    n.args = pre + list(n.args)
                    n._esc_done = True
                    _walk_ast_invalidate(n)

        for nm, c in cand.items():
            _direct_calls(c['node'], True)
        for st in outer.body:
            if not (isinstance(st, N.FunctionDef) and st.name in cand):
                _direct_calls(st, False)
        _deferred = []
        _first_moved = len(moved)
        for nm, c in cand.items():
            inner = c['node']
            caps = c['caps']
            orig = nm
            base = c['base']
            ln, col = inner.line, getattr(inner, 'col', 0)
            gen_def = inner
            gen_def.name = base
            tramp_params = list(inner.params)
            _dyn = []
            for _pn, _pa in tramp_params:
                # `not _pa`, never `_pa is None`: on an inherited method's
                # deep-copied params tuple an absent annotation does not
                # answer `is None` compiled (test_set.py).
                if not _pa and not _pn.startswith('*') \
                        and _pn in (c.get('param_kinds') or {}):
                    _dyn.append((_pn, c['param_kinds'][_pn]))
                elif not _pa and not _pn.startswith('*') and not _evidently_int_name(_pn, inner.body):
                    _dyn.append((_pn, 'object'))
                else:
                    _dyn.append((_pn, _pa))
            if owner_struct and 'self' in caps:
                # A free generator's parameter named `self` is read as the
                # receiver of a METHOD by the emitters; give it an ordinary name.
                for _sn in _walk(inner):
                    if isinstance(_sn, N.IdentExpr) and _sn.name == 'self':
                        _sn.name = '__esc_self'
                _walk_ast_invalidate(inner)
            gen_def.params = []
            _bool_caps_for_def = set()
            for cn in caps:
                # A method's `self` keeps its struct type: the moved generator
                # reads the object's fields through it.
                if cn == 'self' and owner_struct:
                    gen_def.params.append(('__esc_self', owner_struct))
                elif _is_bool_capture(cn, outer, outer_idx, _bool_param_ok):
                    # Before `_evidently_int_name`: syntactic bool evidence
                    # is proof, where evidently-int is a guess from use --
                    # and a `_Bool` parameter still promotes correctly in
                    # the arithmetic that guess was protecting, exactly as
                    # a Python bool does. The `bool` annotation types the
                    # trampoline (and the C++ companion's parameter); the
                    # evidence set hung on the def below is what tells
                    # `_lower_one` this parameter's body local and yield
                    # kind are 'b' even on the escaping shape, where no
                    # direct call site remains for the call-site scan to
                    # learn the kind from.
                    gen_def.params.append((cn, 'bool'))
                    _bool_caps_for_def.add(cn)
                elif _evidently_int_name(cn, inner.body):
                    gen_def.params.append((cn, None))
                elif _is_str_capture(cn, outer, outer_idx):
                    gen_def.params.append((cn, 'str'))
                elif cn in _str_param_ok:
                    gen_def.params.append((cn, 'str'))
                elif _container_capture_kind(
                        cn, outer, outer_idx, _container_param_ok) is not None:
                    gen_def.params.append(
                        (cn, _container_capture_kind(
                            cn, outer, outer_idx, _container_param_ok)))
                else:
                    gen_def.params.append((cn, 'object'))
            gen_def.params.extend(_dyn)
            if _bool_caps_for_def:
                gen_def._mojo_bool_capture_params = _bool_caps_for_def
            # Every parameter typed `object` here is a DYNAMIC word the caller
            # hands over boxed (an escaping closure's capture, or an unannotated
            # parameter no call-site kind describes). Stamped on the def so the
            # caller keeps the box (`infra_infer.param_boxed_names`) and the C++
            # companion prints it by its tag (`cpp_async`), without widening
            # that to every user-annotated `object` parameter.
            _dyn_word_params = {_pn for _pn, _pa in gen_def.params if _pa == 'object'}
            if _dyn_word_params:
                gen_def._mojo_dynamic_params = _dyn_word_params
            moved.append(gen_def)
            if not c['escapes']:
                c['container'][c['ix']] = N.PassStmt(line=ln, col=col)
                continue

            def _id(nm0):
                return N.IdentExpr(name=nm0, line=ln, col=col)

            def _call(fn, *cargs):
                return N.CallExpr(func=_id(fn), args=list(cargs), line=ln, col=col)

            # `def gen(*a, **kw)`: the caller's positional and keyword
            # arguments are bound by the moved generator's registered signature
            # (names, defaults), with the captured words ahead of them.
            body = [N.AssignStmt(target=_id('__esc_pre'), value=_call('mojo_list_new'),
                                 line=ln, col=col)]
            for cn in caps:
                body.append(N.ExprStmt(value=_call('mojo_list_append_int', _id('__esc_pre'), _id(cn)),
                                       line=ln, col=col))
            body.append(N.AssignStmt(target=_id('__esc_start'), value=_id(base), line=ln, col=col))
            body.append(N.ReturnStmt(value=_call('mojo_gen_call_with', _id('__esc_start'),
                                                 _id('__esc_pre'), _id('__esc_a'), _id('__esc_kw')),
                                     line=ln, col=col))
            _tramp = N.FunctionDef(
                name=orig,
                params=[('*__esc_a', None), ('**__esc_kw', None)],
                return_type=None,
                body=body,
                line=ln, col=col)
            if c['late'] is None:
                c['container'][c['ix']] = _tramp
            else:
                c['container'][c['ix']] = N.PassStmt(line=ln, col=col)
                _deferred.append((c['late'], _tramp))
        _order_callees_first(moved, _first_moved)
        for _after, _tramp in _deferred:
            for _i3 in range(len(outer.body)):
                if outer.body[_i3] is _after:
                    outer.body.insert(_i3 + 1, _tramp)
                    break
        _walk_ast_invalidate(outer)
    stmts.extend(moved)


# True while lowering a module read from a `.py` file (see `_nested_async_free_vars`).
_PY_SRC: list = [False]

# Names of lifted defs that are closure FACTORIES (their body returns a
# nested def by name). The C++ generator emitter reads this at a
# call-of-call site (`f(1)(2)` in a generator body): a lifted factory's
# result is a `MojoBoundMethod *`, not a C++ callable, so the call must
# dispatch through `mojo_fnptr_call_N` rather than `(result)(args)`.
# Cleared per module in `lower()`, beside the other registries there.
_LIFTED_CLOSURE_FACTORIES: set = set()

# Moved escaping generators: moved base name -> (outer def name, inner
# (trampoline) name). `_struct_tagged_consumers_ok` reads it to follow a
# mixed-struct generator that escaped as a VALUE: references to the moved
# name inside its `def inner(*__esc_a, **__esc_kw)` trampoline are plumbing,
# and references to the trampoline name are consumers of the moved
# generator. Cleared per module in `lower()`, beside the registries there.
_ESC_MOVED: dict = {}


def _is_literal_default(node) -> bool:
    """True when a parameter default is a scope-independent literal: a
    number, bool, None or string literal, optionally signed, or the same
    None/True/False spelled as a bare `IdentExpr` (the parser leaves
    `den: str | None = None`'s default in that shape, and the ordinary
    lowerer reads it as the constant). A mutable literal (`[]`, `{}`) is
    evaluated afresh on each enclosing-def execution, and a name reads an
    enclosing local; neither can be reproduced at a lifted call site from
    another scope, so both stay unlifted (the cpp nested-helper path keeps
    its honest refusal for them)."""
    if isinstance(node, N.UnaryOp) and node.op in ('-', '+'):
        node = node.operand
    if isinstance(node, (N.IntLiteral, N.FloatLiteral, N.BoolLiteral,
                         N.NoneLiteral, N.StringLiteral)):
        return True
    return (isinstance(node, N.IdentExpr)
            and node.name in ('None', 'True', 'False'))


def _contains_generator_scope(fn) -> bool:
    """Does `fn` directly define a generator or an `async def`?"""
    for x in fn.body:
        if isinstance(x, N.FunctionDef) and (getattr(x, 'is_generator', False)
                                             or getattr(x, 'is_async', False)):
            return True
    return False


def _lift_capture_free_nested_scopes(stmts: list) -> None:
    """Lift a nested plain `def h` out of its enclosing function `m` to module level
    when it (a) defines a generator / `async def` of its own and (b) captures
    nothing from `m`.

    Why: the nested-generator machinery (`_hoist_nested_async`, the escaping-generator
    mover) only reaches generators defined DIRECTLY in a top-level function or a method.
    A generator one level deeper (test_frame.py's `t0`: a method defines `t0`, `t0`
    defines `nested` and `gen`) fell through to the C++ companion, which cannot call
    `t0`'s other nested helpers. A capture-free `h` IS a plain function (CPython
    gives it no closure cells), so moving it to module scope changes no behaviour and
    makes its nested generators direct children of a top-level function.

    Conservative on purpose: `h` is lifted only when it has no decorators / star
    parameters / non-literal defaults, is only ever CALLED (never passed as a value)
    inside `m`, and every name it reads that `m` binds (parameters, assigned names
    anywhere in `m`, nested def names) is bound inside `h` too. The lifted copy is
    named `__lift_<owner>_<m>_<h>` and keeps `display_name = h` for frame names."""
    changed = True
    rounds = 0
    while changed and rounds < 8:
        changed = False
        rounds += 1
        owners: list = []
        for st in stmts:
            if isinstance(st, N.FunctionDef):
                owners.append((st, ''))
            elif isinstance(st, N.StructDef):
                for mm in (st.methods or []):
                    if isinstance(mm, N.FunctionDef):
                        owners.append((mm, st.name))
        lifted: list = []
        for m, sname in owners:
            if getattr(m, 'is_generator', False) or getattr(m, 'is_async', False):
                continue
            # plain helpers a nested generator / coroutine of `m` calls: the generator
            # moves to module level (`_lower_escaping_generators`) and can then reach
            # them only if they are module-level too.
            _called_by_scopes = set()
            for g in m.body:
                if isinstance(g, N.FunctionDef) and (getattr(g, 'is_generator', False)
                                                     or getattr(g, 'is_async', False)):
                    for bn in _walk(g):
                        if isinstance(bn, N.CallExpr) and isinstance(bn.func, N.IdentExpr):
                            _called_by_scopes.add(bn.func.name)
            for h in list(m.body):
                if not (isinstance(h, N.FunctionDef) and not getattr(h, 'is_generator', False)):
                    continue
                # a nested `async def` of a METHOD is reached by no stack-switch hoist (only the
                # C++ closure path, which refuses a non-scalar result): as a module-level
                # coroutine it is an ordinary one.
                _async_in_method = bool(getattr(h, 'is_async', False)) and sname != ''
                if getattr(h, 'is_async', False) and not _async_in_method:
                    continue
                if not (_async_in_method or _contains_generator_scope(h)
                        or h.name in _called_by_scopes):
                    continue
                if h.decorators or h.kwonly:
                    continue
                if any(pn.startswith('*') for pn, _pa in h.params):
                    continue
                # Literal defaults lift with `h`: a call site that omits the
                # slot pads the same constant from `_func_param_defaults`
                # (summarize_stats.py's `calc_histogram_table(key, den=None)`,
                # whose `str | None` default is the `IdentExpr('None')`
                # spelling `_is_literal_default` accepts; the docstring's
                # "non-literal defaults" was the intent all along, the code
                # excluded every default). Mutable or enclosing-name
                # defaults stay nested.
                if any(not _is_literal_default(_dv)
                       for _dv in (getattr(h, 'param_defaults', None) or {}).values()):
                    continue
                # A closure that does `nonlocal` assignment needs shared cells and
                # is outside the factory model; never lift in that case.
                try:
                    if any(isinstance(n, N.NonlocalStmt) for n in _walk(h)):
                        continue
                except Exception:
                    pass
                # names `m` binds — including its comptime bracket params
                # (`def f[func: def() ...]`): a nested scope that references
                # one of those closes over a value only `m`'s call sites
                # supply, so lifting it to module level would leave the name
                # bound to nothing there (the "unresolved callee 'func(...)'"
                # refusal for __lift_<owner>_<m>_wrapper). It must stay
                # nested, where the nested-async-closure path captures the
                # callable as a declared callable-value local.
                m_bound = set()
                for pn, _pa in m.params:
                    m_bound.add(pn)
                for pn in getattr(m, 'comptime_params', None) or []:
                    m_bound.add(pn)
                for pn in getattr(m, 'variadic_bracket_params', None) or []:
                    m_bound.add(pn)
                for bn in gimple_exprtypes._walk_own_body(m.body):
                    m_bound |= _ca_binding_names(bn)
                    if isinstance(bn, N.FunctionDef):
                        m_bound.add(bn.name)
                # names bound anywhere inside `h` (incl. its nested defs' names)
                h_bound = set()
                for pn, _pa in h.params:
                    h_bound.add(pn)
                for bn in _walk(h):
                    if isinstance(bn, N.FunctionDef):
                        h_bound.add(bn.name)
                        for pn2, _pa2 in bn.params:
                            h_bound.add(pn2)
                    h_bound |= _ca_binding_names(bn)
                h_used = set()
                for bn in _walk(h):
                    if isinstance(bn, N.IdentExpr):
                        h_used.add(bn.name)
                if (h_used - h_bound) & (m_bound - {h.name}):
                    continue
                # only ever called by name inside m (recursion inside h included)
                calls = []
                value_use = False
                call_funcs = set()
                for bn in _walk(m):
                    if isinstance(bn, N.CallExpr) and isinstance(bn.func, N.IdentExpr) \
                            and bn.func.name == h.name:
                        calls.append(bn)
                        call_funcs.add(id(bn.func))
                for bn in _walk(m):
                    if isinstance(bn, N.IdentExpr) and bn.name == h.name \
                            and id(bn) not in call_funcs:
                        # the def statement itself is not an IdentExpr; any other mention is a value use
                        value_use = True
                if value_use:
                    continue
                new_name = '__lift_' + (sname + '_' if sname else '') + m.name + '_' + h.name
                _nested_def_names = {d.name for d in h.body
                                     if isinstance(d, N.FunctionDef)}
                if any(isinstance(r, N.ReturnStmt)
                       and isinstance(r.value, N.IdentExpr)
                       and r.value.name in _nested_def_names
                       for r in gimple_exprtypes._walk_own_body(h.body)):
                    _LIFTED_CLOSURE_FACTORIES.add(new_name)
                for c in calls:
                    c.func.name = new_name
                    _walk_ast_invalidate(c)
                m.body = [x for x in m.body if x is not h]
                h.display_name = h.name
                h.name = new_name
                lifted.append(h)
                _walk_ast_invalidate(m)
                changed = True
        stmts.extend(lifted)


_OPERATOR_GETTERS = ('itemgetter', 'attrgetter', 'methodcaller')
_KEY_ARG_NAME = '_mojo_keyobj'


def _is_key_literal(e) -> bool:
    if isinstance(e, (N.IntLiteral, N.StringLiteral)):
        return True
    return isinstance(e, N.UnaryOp) and e.op == '-' and isinstance(e.operand, N.IntLiteral)


def _key_getter_body(getter: str, args: list):
    """The lambda body that `operator.<getter>(*args)` computes on its one
    argument, or None for a shape left to the ordinary call."""
    if not args:
        return None
    for a in args:
        if not _is_key_literal(a):
            return None
    if getter == 'methodcaller':
        head = args[0]
        if not isinstance(head, N.StringLiteral):
            return None
        rest = []
        for i in range(1, len(args)):
            rest.append(args[i])
        return N.CallExpr(func=N.MemberExpr(obj=_c_ident(_KEY_ARG_NAME),
                                            member=_cm_as_str(head.value)),
                          args=rest)
    reads = []
    for a in args:
        if getter == 'itemgetter':
            reads.append(N.SubscriptExpr(obj=_c_ident(_KEY_ARG_NAME), index=a))
            continue
        if not isinstance(a, N.StringLiteral):
            return None
        read = _c_ident(_KEY_ARG_NAME)
        for part in _cm_as_str(a.value).split('.'):
            read = N.MemberExpr(obj=read, member=part)
        reads.append(read)
    if len(reads) == 1:
        return reads[0]
    return N.TupleExpr(elements=reads)


def _desugar_operator_key_getters(stmts: list) -> None:
    """`key=itemgetter(0)` / `attrgetter('a')` / `methodcaller('m')` as the
    lambda it denotes. `operator` is not compiled into a binary, so the call
    was an unavailable-import stub.

    Only a `key=` argument is rewritten: there the result is consumed by the
    sort or the min/max and never observed. Names are matched only where this
    module imports them from `operator` and does not define them."""
    nodes = []
    for s in stmts:
        nodes.extend(_walk(s))
    imported = {}
    module_aliases = set()
    for n in nodes:
        if isinstance(n, N.FromImportStmt) and _cm_as_str(n.module) == 'operator':
            for i in range(len(n.names)):
                name, alias = n.names[i]
                if _cm_as_str(name) in _OPERATOR_GETTERS:
                    imported[_cm_as_str(alias) or _cm_as_str(name)] = _cm_as_str(name)
        elif isinstance(n, N.ImportStmt) and _cm_as_str(n.module) == 'operator':
            module_aliases.add(_cm_as_str(n.alias) or 'operator')
    if not imported and not module_aliases:
        return
    for n in nodes:
        if isinstance(n, N.FunctionDef) and _cm_as_str(n.name) in imported:
            del imported[_cm_as_str(n.name)]
    for n in nodes:
        if not isinstance(n, N.CallExpr) or not n.kwargs:
            continue
        for i in range(len(n.kwargs)):
            kname, value = n.kwargs[i]
            if _cm_as_str(kname) != 'key' or not isinstance(value, N.CallExpr) or value.kwargs:
                continue
            f = value.func
            getter = ''
            if isinstance(f, N.IdentExpr):
                getter = imported.get(_cm_as_str(f.name), '')
            elif (isinstance(f, N.MemberExpr) and isinstance(f.obj, N.IdentExpr)
                    and _cm_as_str(f.obj.name) in module_aliases
                    and _cm_as_str(f.member) in _OPERATOR_GETTERS):
                getter = _cm_as_str(f.member)
            if not getter:
                continue
            body = _key_getter_body(getter, value.args)
            if body is None:
                continue
            n.kwargs[i] = ('key', N.LambdaExpr(params=[(_KEY_ARG_NAME, None)], body=body,
                                               line=value.line, col=value.col))


_PROP_GEN_PREFIX = '_mojo_propgen_'


def _split_property_generators(stmts: list) -> bool:
    """Rewrite each `@property` generator method this backend can lower into
    an ordinary generator method and a property that returns its handle:

        @property                       def _mojo_propgen_x(self): <body>
        def x(self): <body>             @property
                                        def x(self): return self._mojo_propgen_x()

    A property this backend refuses anyway keeps its decorator (and its path to
    the C++ companion). Returns True when anything was rewritten."""
    changed = False
    for s in stmts:
        if not isinstance(s, N.StructDef):
            continue
        sd: N.StructDef = N._as_structdef_node(s)
        added = []
        for m0 in sd.methods:
            if not isinstance(m0, N.FunctionDef):
                continue
            m: N.FunctionDef = N._as_funcdef_node(m0)
            decos = m.decorators or []
            if not m.is_generator or m.is_async or len(decos) != 1 \
                    or _cm_as_str(decos[0]) != 'property':
                continue
            m.decorators = []
            if not _eligible(m, struct_name=sd.name, struct_def=sd)[0]:
                m.decorators = decos
                continue
            prop_name = _cm_as_str(m.name)
            m.name = _PROP_GEN_PREFIX + prop_name
            call = N.CallExpr(func=N.MemberExpr(obj=_c_ident('self'), member=m.name),
                              args=[])
            added.append(N.FunctionDef(name=prop_name, params=[('self', None)],
                                       return_type=None,
                                       body=[N.ReturnStmt(value=call)],
                                       decorators=decos))
            changed = True
        for f in added:
            sd.methods.append(f)
    return changed


def lower(stmts: list, closure_stmts: list = (),
          module_name: str | None = None) -> tuple[list, list]:
    """Returns (new_stmts, coro_meta). coro_meta entries are dicts:
        {'name', 'base', 'params' (list of C types), 'value_ctype',
         'body_name', 'nargs'}

    `closure_stmts` is the statement list of every OTHER module already in
    the import closure (its importers, in compile order), and `module_name`
    is this module's name as the importers spell it. Together they let a
    `<module_name>.<gen>(args)` call made from there type the generator's
    parameters, and so its yield slot -- see `_scan_callsite_param_kinds`.
    Without them an imported generator only ever sees its own module's calls.
    """
    # Cache the sanitized module qualifier for free-function generator bases so
    # two modules sharing a bare generator name (`def tokenize` common in
    # stdlib) each emit its own distinct `__mgco_<mod>_<name>_*` symbol — the
    # SB-1 analog for A3 generator trampolines. cf. cpp_async.py's matching
    # `_func_qualifier(fn.name)` for `_mojogen_<qualifier>_<name>`;
    # `module_qualifier` strips leading dots per-compile via the gen instance
    # normally, here straight from the literal module_name arg.
    global _MODULE_QUALIFIER
    _MODULE_QUALIFIER = module_qualifier(module_name or '')
    _PARAM_NAMES.clear()
    _PARAM_DEFAULTS.clear()
    _CALLABLE_WORD_VARS.clear()
    _LIFTED_CLOSURE_FACTORIES.clear()
    _ESC_MOVED.clear()
    _ASYNC_METHOD_NAMES.clear()
    _ASYNC_FN_NAMES.clear()
    _MODULE_ASYNC_NAMES.clear()
    _MODULE_ASYNC_NAMES.update(
        _cm_as_str(s.name) for s in stmts
        if isinstance(s, N.FunctionDef) and getattr(s, 'is_async', False))
    _TOP_ASYNC_FNS.clear()
    _TOP_ASYNC_GEN_FNS.clear()
    _ELIG_CHECKING.clear()
    _STRUCT_NAMES.clear()
    _UNTHREADABLE_NESTED_ASYNC_GENS.clear()
    _STRUCT_NAMES.update(s.name for s in stmts if isinstance(s, N.StructDef))
    _lift_capture_free_nested_scopes(stmts)
    # Before anything reads the module's call sites or generator kinds: a
    # parameter that receives a tagged generator beside another value is split
    # into per-kind clones (see `_specialize_mixed_generator_callers`).
    stmts = _specialize_mixed_generator_callers(stmts)
    _desugar_attr_tuple_assign(stmts)
    _desugar_operator_key_getters(stmts)
    _lower_closing_withs(stmts)
    _lower_callable_choices(stmts)
    _lower_escaping_generators(stmts, closure_stmts)
    _scan_value_used_functions(stmts)
    if not enabled():
        # The C++ backend (`MOJO_CORO=cpp`, the escape hatch) lowers nested
        # async defs itself and never asks this module to hoist anything --
        # but it still reads `_UNTHREADABLE_NESTED_ASYNC_GENS` to know which
        # nested async generators it has no capture model for, and that set
        # used to be filled ONLY by `_hoist_nested_async`, which runs only
        # on the stack-switch path. So the guard the set was invented for
        # (see `_nested_async_drive_unthreadable`) never fired here, and the
        # exact shape it exists to refuse produced a generated-C++
        # `'acc' was not declared in this scope` error instead. Populate it
        # on both backends. The scan is read-only apart from that set, so it
        # does not go through the AST-mutating passes further down, and it
        # needs no lowering state beyond `_STRUCT_NAMES` (for
        # `_outer_boxable_locals`' struct-constructor test).
        #
        # The clear() above is on BOTH paths deliberately: the two backends
        # are selected per process by `MOJO_CORO`, but a single test process
        # can compile modules with either (test_gimple.py's `_force_cpp_coro`
        # does exactly that, one module at a time), and a set left populated
        # by the previous stack-switch module would make this module's C++
        # emitter refuse a same-named nested async generator it can handle.
        #
        # `_MODULE_STMTS` is the same kind of state, and the cpp path's own
        # decisions read it (`_generator_value_kind` -> `_tagged_consumers_ok`,
        # reached from cpp_async.py, module_gen.py and coro.py) whenever no
        # module is passed. It is refreshed only by `_register_generator_defs`,
        # which runs on the stack-switch path alone, so without this line a
        # cpp-path module was judged against the PREVIOUS module's statements:
        # a same-named generator with other consumers flipped the answer.
        _MODULE_STMTS[:] = list(stmts)
        # The generator registry is the same kind of state, and it is read on
        # this path too (`_static_env`, `_sibling_gen_kind`,
        # `_delegated_yield_kind`, `_list_return_elem_kind`, all reached from
        # cpp_async.py via `_generator_value_kind`). Before this, a cpp-path
        # module saw the previous stack-switch module's `_GEN_DEFS`: a plain
        # `def h(): return [...]` here, consumed by `for v in h()` in a
        # generator, was treated as the previous module's `h` GENERATOR, and
        # its kind memo (`_GEN_VALUE_KINDS`) was read straight back. Measured:
        # previous module `def h(): yield 2.5`, then this module's plain
        # `h` returning strings -> refused with a 'float' reason. Only the pure
        # index and the memos that are functions of it are refreshed here.
        # `_register_generator_defs` is NOT called: it also fills the
        # kind/ret-kind tables that only the stack-switch path computes.
        _index_generator_defs(stmts)
        _compute_pointer_evidence(stmts)
        _GEN_VALUE_KINDS.clear()
        _GEN_RESOLVING.clear()
        _GEN_SLOT_KINDS.clear()
        _LIST_RET_KINDS.clear()
        _PTR_RET_KINDS.clear()
        _scan_unthreadable_nested_async_gens(stmts)
        # The call-site param tables (`_CALLSITE_PARAM_KINDS`, `_PLAIN_CALLSITE_PARAM_KINDS`)
        # and `_GEN_REC_ASSUME` are only populated by `_scan_callsite_param_kinds`,
        # which the cpp path was missing. Run it here to clear/refill them.
        _scan_callsite_param_kinds(stmts, closure_stmts, module_name)
        # `_GEN_REC_ASSUME` is populated based on self-recursive for-loop patterns.
        # It needs the call-site tables to be current first, so we compute it after
        # `_scan_callsite_param_kinds` runs. Clear it first, then populate.
        _populate_gen_rec_assume(stmts)
        return stmts, []
    _BOX_STRUCT_OF.clear()
    _WIRED_CAPTURES.clear()
    _NO_WD_FORWARD.clear()
    _detect_native_future_classes(stmts)
    stmts = _rewrite_native_future_refs(stmts)
    # Before anything calls `_static_env`: the sibling set a generator's
    # value kind can be derived from has to be known to every one of them,
    # not just to `_register_generator_value_kinds` further down.
    _register_generator_defs(stmts)
    if _split_property_generators(stmts):
        _register_generator_defs(stmts)
    # Same ordering requirement for `_unrepresentable_kwonly`, which runs
    # inside `_eligible` below and answers "does this default name a
    # function of this module?". Registered here, next to the generator
    # registry it overlaps with, so the two can never disagree about what
    # this module defines.
    _MODULE_FUNC_NAMES.clear()
    for _s in stmts:
        if isinstance(_s, N.StructDef):
            for _m in (_s.methods or []):
                _MODULE_FUNC_NAMES.add(_cm_as_str(_m.name))
        elif isinstance(_s, N.FunctionDef):
            _MODULE_FUNC_NAMES.add(_cm_as_str(_s.name))
    # This module's own top-level async defs by bare name, split plain vs
    # generator -- the bare-name await whitelist's evidence (see
    # `_TOP_ASYNC_FNS`). Filled here, before the method fixpoint below
    # judges anything, so a forward reference (`await` of a def later in
    # the file) resolves by name exactly as the main loop's lowering
    # order does not depend on.
    for _s in stmts:
        if isinstance(_s, N.FunctionDef) and getattr(_s, 'is_async', False):
            if any(isinstance(_n, N.YieldExpr) for _n in _walk(_s)):
                _TOP_ASYNC_GEN_FNS[_cm_as_str(_s.name)] = _s
            else:
                _TOP_ASYNC_FNS[_cm_as_str(_s.name)] = _s
    # Before `_scan_callsite_param_kinds`, which reaches the table through
    # `_argkind` to type a call argument that is itself a call.
    _scan_func_ret_kinds(stmts)
    _scan_callsite_param_kinds(stmts, closure_stmts, module_name)
    _STRUCT_NAMES.update(s.name for s in stmts if isinstance(s, N.StructDef))
    _scan_unthreadable_nested_async_gens(stmts)
    _prop_names = _seed_prop_names(stmts)
    for s in stmts:
        if isinstance(s, N.FunctionDef) and (getattr(s, 'is_generator', False)
                                             or getattr(s, 'is_async', False)):
            # Plain unpack loop, NOT `[p for p, _a in s.params]` — same
            # comprehension-target-unpack trap as elsewhere in this file.
            _pn_list = []
            for _pn, _pa in s.params:
                _pn_list.append(_pn)
            _PARAM_NAMES[s.name] = _pn_list
            _PARAM_DEFAULTS[s.name] = getattr(s, 'param_defaults', None) or {}
    # A FIXPOINT, not one pass: whether an async method is eligible depends on
    # `_ASYNC_METHOD_NAMES` itself (`await self.thing.aclose()` is only an
    # accepted shape once `aclose` is known to be a compiled async method), so
    # a single source-order pass judged a method against only the methods
    # DEFINED BEFORE it. Lib/contextlib.py's `AsyncClosing.__aexit__` awaits
    # `.aclose()`, which `AsyncExitStack` defines later in the file: it was
    # refused although the very same shape compiles when the callee comes
    # first. Names only ever get added, so this terminates in at most
    # (number of async methods) rounds.
    #
    # The same fixpoint claims top-level async functions into
    # `_ASYNC_FN_NAMES`: a bare-name await drive constructs
    # `__mgco_<module>_<callee>_start`, which exists only for a claimed
    # (stack-switch-lowered) callee, so a caller is eligible only once
    # every module callee it awaits is claimed
    # (`_bare_await_callee_refused`). Before this pass the claim happened
    # in source order during the lowering loop below, so a caller defined
    # BEFORE its callee was judged against an empty registry and the
    # drive emitted the stub name anyway. Methods and functions share
    # one loop because each can await the other kind.
    _am_changed = True
    while _am_changed:
        _am_changed = False
        for s in stmts:
            if not isinstance(s, N.StructDef):
                continue
            for m in s.methods:
                if not (isinstance(m, N.FunctionDef) and getattr(m, 'is_async', False)):
                    continue
                if _cm_as_str(m.name) in _ASYNC_METHOD_NAMES:
                    continue
                _isg = any(isinstance(n, N.YieldExpr) for n in _walk(m))
                _mok = (_eligible_async_gen(m, is_method=True)[0] if _isg
                        else _eligible_async(m, is_method=True)[0])
                # Pair coherence for __aenter__/__aexit__ halves (see
                # _async_cm_sibling_eligible): claim both or neither.
                if _mok:
                    _mok = _async_cm_sibling_eligible(s, m)
                if _mok:
                    _ASYNC_METHOD_NAMES.add(m.name)
                    _am_changed = True
                    # Plain unpack loop, NOT `[p for p, _a in
                    # m.params[1:]]` — same comprehension-target-unpack
                    # trap as elsewhere in this file.
                    _mpn_list = []
                    for _pn, _pa in m.params[1:]:
                        _mpn_list.append(_pn)
                    _PARAM_NAMES.setdefault(m.name, _mpn_list)
                    _PARAM_DEFAULTS.setdefault(
                        m.name, getattr(m, 'param_defaults', None) or {})
        for s in stmts:
            if not (isinstance(s, N.FunctionDef) and getattr(s, 'is_async', False)):
                continue
            if _cm_as_str(s.name) in _ASYNC_FN_NAMES:
                continue
            _isg = any(isinstance(n, N.YieldExpr) for n in _walk(s))
            _fok = (_eligible_async_gen(s)[0] if _isg
                    else _eligible_async(s)[0])
            if _fok:
                _ASYNC_FN_NAMES.add(_cm_as_str(s.name))
                _am_changed = True
    # The `async with` targets (see `_async_with_stmts`), read once the method
    # fixpoint above has settled: a struct whose own compiled `__aenter__` AND
    # `__aexit__` both passed, and each module-level async generator that is
    # eligible to be driven as an `async with` manager.
    _ASYNC_CM_STRUCTS.clear()
    _ASYNC_GEN_FN_NAMES.clear()
    for s in stmts:
        if isinstance(s, N.StructDef):
            _cm_have = set()
            for m in s.methods:
                if (isinstance(m, N.FunctionDef) and getattr(m, 'is_async', False)
                        and _cm_as_str(m.name) in _ASYNC_METHOD_NAMES):
                    _cm_have.add(_cm_as_str(m.name))
            if '__aenter__' in _cm_have and '__aexit__' in _cm_have:
                _ASYNC_CM_STRUCTS.add(_cm_as_str(s.name))
        elif (isinstance(s, N.FunctionDef) and getattr(s, 'is_async', False)
                and any(isinstance(n, N.YieldExpr) for n in _walk(s))
                and _eligible_async_gen(s)[0]):
            _ASYNC_GEN_FN_NAMES.add(_cm_as_str(s.name))
    out = []
    meta = []
    method_bodies = []
    # Kind answers for `yield from` delegation have to exist before ANY
    # generator is lowered, since a generator's kind depends on the kinds of
    # the generators it yields from.
    _register_generator_value_kinds(stmts)
    # Before ANY coroutine is lowered, so each one's meta entry can answer
    # "can this body ever put a wait-descriptor on its yield channel?" --
    # the question the ordinary-function `async for` driver needs in order
    # to drive it for real rather than bind the descriptor as the loop
    # variable. See `_compute_no_wd_forward`.
    _compute_no_wd_forward(stmts)
    _register_async_result_kinds(stmts, closure_stmts)
    for s in stmts:
        if isinstance(s, N.FunctionDef) and getattr(s, 'is_generator', False):
            ok, _why = _eligible(s, prop_names=_prop_names)
            if ok:
                out.append(_lower_one(s, meta))
                continue
        if isinstance(s, N.FunctionDef) and getattr(s, 'is_async', False) \
                and any(isinstance(n, N.YieldExpr) for n in _walk(s)):
            ok, _why = _eligible_async_gen(s)
            if ok:
                _ASYNC_FN_NAMES.add(_cm_as_str(s.name))
                out.append(_lower_one_async_gen(s, meta))
                continue
        elif isinstance(s, N.FunctionDef) and getattr(s, 'is_async', False):
            ok, _why = _eligible_async(s)
            if ok:
                _ASYNC_FN_NAMES.add(_cm_as_str(s.name))
                out.append(_lower_one_async(s, meta))
                continue
        if isinstance(s, N.StructDef):
            _sdv: N.StructDef = N._as_structdef_node(s)
            _kept = []
            for _m0 in _sdv.methods:
                # Typed view of the list element: `getattr(m, 'is_generator', False)` on the erased element
                # answers the default in the compiled compiler, so no generator METHOD was ever lowered
                # to the stack-switch path and fell to the C++ companion instead
                # (bootstrap-stage2-dumps:myinterpreter.py, `Template.__iter__`).
                if not isinstance(_m0, N.FunctionDef):
                    _kept.append(_m0)
                    continue
                m: N.FunctionDef = N._as_funcdef_node(_m0)
                if (m.is_generator and not m.is_async
                        and _eligible(m, struct_name=_sdv.name, struct_def=_sdv,
                                      prop_names=_prop_names)[0]):
                    method_bodies.append(_lower_one(m, meta, struct_name=_sdv.name,
                                                   struct_def=_sdv))
                    # drop the generator method from the struct: gen_module's
                    # Phase 2a skips _supported_generator_methods anyway, and
                    # the body now lives as a top-level function
                    continue
                if m.is_async:
                    _isg = any(isinstance(n, N.YieldExpr) for n in _walk(m))
                    # The lowering loop re-judges eligibility per method,
                    # so the __aenter__/__aexit__ pair condition must be
                    # re-asked here too: the fixpoint's verdict alone
                    # does not stop this loop claiming a lone half the
                    # fixpoint refused (see _async_cm_sibling_eligible).
                    _pair_ok = _async_cm_sibling_eligible(_sdv, m)
                    if _isg and _pair_ok and _eligible_async_gen(m, is_method=True)[0]:
                        method_bodies.append(_lower_one_async_gen(
                            m, meta, struct_name=_sdv.name, struct_def=_sdv))
                        continue
                    if not _isg and _pair_ok and _eligible_async(m, is_method=True)[0]:
                        method_bodies.append(_lower_one_async(
                            m, meta, struct_name=_sdv.name, struct_def=_sdv))
                        continue
                _kept.append(m)
            _sdv.methods = _kept
            # A method that stays a method may still define a nested sync
            # generator that captures something (its own locals, or `self`);
            # hoist those out to top-level generators, as for a plain def.
            for _k0 in _kept:
                if not isinstance(_k0, N.FunctionDef):
                    continue
                _kf: N.FunctionDef = N._as_funcdef_node(_k0)
                if not _kf.is_generator and not _kf.is_async:
                    method_bodies.extend(_hoist_method_nested_generators(_kf, _sdv.name, meta))
        out.append(s)
    out = out + method_bodies
    out, nested_bodies, local_maps = _hoist_nested_async(out, meta)
    out = out + nested_bodies
    out = _rewrite_asyncio_run_stmts(out, None, local_maps=local_maps)
    return out, meta


# ── nested-async mutable closure capture (bugs/hard/CODEGEN_coro_nested_
# async_closure_capture.md) -- a captured free variable of a nested
# `@parameter async def` may be one of the ENCLOSING ordinary function's
# own top-level `var name = <init>` locals OR one of its PARAMETERS
# (Increment B), of scalar kind int/bool ('i'), float ('d', Increment C)
# or string ('p', Increment C). The initializer no longer has to be a
# bare int literal -- only statically confident in kind (Increment A:
# annotation, `_strict_init_kind`, or a same-module `def -> <scalar>`
# return type). A struct capture, an opaque unannotated-call initializer,
# or a capture reached only through a driven `async for` in a sibling
# async def is left ineligible (`_nested_async_capture_plan` -> None) and
# falls through to the existing gimple_cpp_* C++20-coroutine path
# unchanged, exactly like every other narrow eligibility gate in this
# file. Represented as a heap box -- a plain `int64_t` HANDLE regardless
# of the cell's element type (`_BOX_SHIMS`), never a raw pointer type,
# matching every other cross-boundary handle this file
# already uses -- rather than `&local` -- mirrors the ordinary (non-async)
# compiled path's own `{mut}`-capture convention (see gimple_gen_infra.
# py's `_seed_mut_captured_local_types` docstring for why: `-fgimple`
# rejects a stack local's address being taken anywhere in a function
# that ALSO cast-assigns/returns that same local elsewhere) -- except
# here the box is allocated via a plain runtime call
# (`__mojo_box_new_i64`, runtime/mojo_coro_gen.c) instead of the ordinary
# path's malloc-in-prologue, since this is a pure AST-to-AST rewrite with
# no `gen`/type-inference access yet (this whole module runs BEFORE
# GimpleGen is even constructed -- see the module docstring).
_BOX_NEW = '__mojo_box_new_i64'
_BOX_GET = '__mojo_box_get_i64'
_BOX_SET = '__mojo_box_set_i64'

# Increment A/B/C: typed box shim triples keyed by capture kind. The HANDLE
# is always a plain int64_t (the malloc'd cell address) so the hidden
# trailing-param threading is identical for every kind; only the cell's
# element type (and hence which get/set shim reads it) changes.
#   'i' int64_t / bool   'd' double (Float64/Float32)   'p' char * (String)
_BOX_SHIMS = {
    'i': ('__mojo_box_new_i64', '__mojo_box_get_i64', '__mojo_box_set_i64'),
    'd': ('__mojo_box_new_d',   '__mojo_box_get_d',   '__mojo_box_set_d'),
    'p': ('__mojo_box_new_p',   '__mojo_box_get_p',   '__mojo_box_set_p'),
}


def _boxed_init_kind(value) -> str | None:
    """The box kind of an initializer that is ALREADY a box
    (`var n = __mojo_box_new_i64(<init>)`), else None.

    `_apply_nested_async_capture` rewrites a captured local's declaring
    VarDecl IN PLACE, so a second nested `async def` capturing the SAME
    local sees `var n = __mojo_box_new_i64(1)`, not `var n = 1` -- an
    initializer `_strict_init_kind` cannot type, which is what used to
    make the second capture plan `None` and drop that async to the C++
    backend. There the C++ emitter (which has no capture model at all)
    threaded a capture parameter into `{base}_start` that the `create_task`
    call site never passed, so the program died with a generated-C
    diagnostic:

        prog.mojo:13:10: error: too few arguments to function
        '_mojoasync_run_a2_start'; expected 1, have 0

    -- an error blaming generated code rather than the program, for a
    shape that is a two-line variant of one that already works. Reading
    the box back out is what lets the second (and third, ...) sibling
    share the FIRST one's box, which is the whole point: the captures
    must be the same cell. Inverted direction is safe by construction
    and needs no separate table -- see `_apply_nested_async_capture`,
    which must not re-wrap an initializer this returns a kind for."""
    if not (isinstance(value, N.CallExpr) and isinstance(value.func, N.IdentExpr)):
        return None
    for _k, _shims in _BOX_SHIMS.items():
        if value.func.name == _shims[0]:
            return _k
    return None


# Same-module `def name(...) -> <ann>` -> scalar box kind ('i'/'d'/'p'),
# populated fresh by `_scan_func_ret_kinds` -- called from `lower()` BEFORE
# `_scan_callsite_param_kinds` as well as from `_hoist_nested_async`, because
# there are now two consumers with different lifetimes. Lets `var x =
# compute()` (Increment A) pick up its kind from the callee's return
# annotation, and lets `_argkind` type a call ARGUMENT that is itself a call
# to such a function (`for v in gen(f(x))`) instead of recording a hole --
# which, now that a hole is a refusal, is the difference between compiling
# and refusing an ordinary shape. Same single-module lifetime as
# _PARAM_NAMES.
_FUNC_RET_KIND: dict[str, str] = {}


# Every function name THIS module's own top-level statements define,
# generators included. Registered by `lower()` before any eligibility
# decision runs, and consumed only by `_default_is_module_func_ref` — the
# one question asked here that needs a set of the module's own defs (a
# keyword-only parameter whose default names one of them is representable
# as a callable value at an omitted-argument call site; see that helper's
# docstring, which also says why an IMPORTED module's function is not
# accepted). Plain a `set` of names built with `.add` in a plain loop,
# like every other registry in this file, for this file's own reasons (see
# `_register_generator_value_kinds`'s sibling notes on self-compile).
_MODULE_FUNC_NAMES: set = set()


def _literal_return_kind(fn: N.FunctionDef) -> str | None:
    """The scalar kind of `fn`'s return value, or None when the body does not
    establish one unanimously.

    The unannotated-`return` counterpart of `_ann_kind(fn.return_type)`, for
    the same syntactic-confidence reason and at the same syntactic altitude:
    `def compute(): return 3.5` states its return type as plainly as
    `def compute() -> Float64: return 3.5` does, and this module has always
    accepted the second spelling of that fact. Requiring ALL of

      * at least one `return <expr>` (a bare `return`, or no return at all,
        means "None or unknown", not a scalar),
      * every one of them a bare scalar literal -- so a function that returns
        different things on different paths, or returns a computed value, is
        left alone rather than guessed at, and
      * all of them the SAME kind (int and float are not merged; the
        `_yield_kind` BinaryOp widening does that for arithmetic, not for a
        type contract),

    is what keeps this from being an inference: it reads a repeated literal
    as a declaration, and says nothing when the body does not repeat itself.

    Nested `def`s inside the body are NOT this function's returns, so the
    walk stops at them. Generators and `async def`s are excluded by the
    caller: their `return` sets a stop/result value that never crosses as a
    scalar."""
    # A one-element list rather than a `nonlocal` flag: this file
    # self-compiles, and rebinding a name from a nested function is the one
    # construct here that would be new to it (mutating a container is not --
    # `_scan_callsite_param_kinds` and `_collect` mutate `seen` throughout).
    # `kinds` is likewise only ever added to.
    kinds: set = set()
    found: list = []

    def _visit(node) -> bool:
        """Depth-first over `node` and its statement children, stopping at a
        nested `def`. Uses the `vars()`-and-stmt-list idiom
        `_capture_scan_body` and friends use, for the same reason: a
        `ReturnStmt` can only ever be a member of a statement list in this
        AST, so there is nothing to gain from walking into expression
        subtrees."""
        if isinstance(node, N.ReturnStmt):
            k = _literal_kind(node.value)
            if not isinstance(k, str):
                return False              # a non-literal: no contract
            kinds.add(k)
            found.append(k)
            return True
        d = getattr(node, '__dict__', None)
        if not d:
            return True
        for _key in _ast_field_names(node):
            v = getattr(node, _key, None)
            if not (isinstance(v, list) and v and _looks_like_stmt_list(v)):
                continue
            for child in v:
                if isinstance(child, N.FunctionDef):
                    continue              # a nested def's own returns
                if not _visit(child):
                    return False
        return True

    for st in getattr(fn, 'body', []) or []:
        if isinstance(st, N.FunctionDef):
            continue
        if not _visit(st):
            return None
    if not found or len(kinds) != 1:
        return None
    return list(kinds)[0]


def _scan_func_ret_kinds(stmts: list) -> None:
    """Populate `_FUNC_RET_KIND` for every top-level ordinary `def` in
    `stmts`, from its return annotation when it has one and from
    `_literal_return_kind` otherwise. Its own function, rather than an inline
    loop in `_hoist_nested_async`, because `lower()` must run it earlier than
    that: `_scan_callsite_param_kinds` consults the table through `_argkind`
    and a half-populated table there means untypable call arguments."""
    _FUNC_RET_KIND.clear()
    for s in stmts:
        if not isinstance(s, N.FunctionDef):
            continue
        if getattr(s, 'is_generator', False) or getattr(s, 'is_async', False):
            continue
        _rk = _ann_kind(getattr(s, 'return_type', None))
        if _rk is None:
            _rk = _literal_return_kind(s)
        if _rk:
            _FUNC_RET_KIND[s.name] = _rk


def _capsrc_name(n: str) -> str:
    """The renamed raw-parameter identifier a captured PARAMETER (Increment
    B) keeps its incoming value under, once the bare param name has been
    repurposed to hold that value's box handle in the enclosing body."""
    return '__capsrc_' + n


def _strict_init_kind(value, env: dict) -> str | None:
    """Confident scalar box kind ('i'/'d'/'p') of an initializer expression,
    or None. Stricter than `_yield_kind` (which falls back to 'i' for an
    unknown BinaryOp) -- an unrecognised shape MUST stay None so the
    capture is refused (cpp path), never mis-boxed."""
    if value is None:
        return None
    if isinstance(value, (N.IntLiteral, N.BoolLiteral)):
        return 'i'
    if isinstance(value, N.FloatLiteral):
        return 'd'
    if isinstance(value, (N.StringLiteral, N.TstringLiteral)):
        return 'p'
    if isinstance(value, N.IdentExpr):
        v = env.get(value.name)
        return v if v in ('i', 'd', 'p') else None
    if isinstance(value, N.CallExpr) and isinstance(value.func, N.IdentExpr):
        # A same-module class constructor call: the result is a struct
        # POINTER, which is pointer-sized, so it boxes through the EXISTING
        # `i64` cell unchanged (Increment E). The handle stays an int64_t
        # cell address and the cell holds the struct address, so nothing
        # about the hidden-trailing-param threading changes — only which
        # shim triple (here `_i`) is selected, and the read back is a
        # `(T *)` cast at the use site. An UNANNOTATED call of a name that
        # is not a known struct stays None, so this cannot start boxing
        # arbitrary call results.
        if value.func.name in _STRUCT_NAMES:
            return 'i'
        _b = {'int': 'i', 'len': 'i', 'ord': 'i', 'hash': 'i',
              'float': 'd', 'str': 'p', 'String': 'p', 'repr': 'p'}.get(value.func.name)
        # a call to a same-module `def name(...) -> <scalar>` -- Increment A
        # (`var rawCounter = compute()`): the callee's own return annotation
        # is a confident kind source even without GimpleGen type inference.
        return _b if _b is not None else _FUNC_RET_KIND.get(value.func.name)
    if isinstance(value, N.BinaryOp):
        lk = _strict_init_kind(value.left, env)
        rk = _strict_init_kind(value.right, env)
        if lk is None or rk is None:
            return None
        if lk == rk:
            return lk
        if {lk, rk} == {'i', 'd'}:
            return 'd'
        return None
    return None


class _Capture:
    """One entry of a `_nested_async_capture_plan` result: a name a nested
    `async def` captures from its enclosing function, and how to box it.

    A NAMED shape, not the positional `(decl, kind, struct_name)` tuple this
    used to be, and that is the whole point of it. Three passes in
    `_apply_nested_async_capture` unpacked that tuple blind, so the tuple
    could grow a field in one place without the others noticing: Increment E
    added `struct_name` for struct captures and widened all three consumers,
    while the Increment B producer -- the captured-PARAMETER branch, whose
    `decl` is absent by construction -- kept building the old 2-tuple. Being
    in the same file did not help; nothing type-checks a tuple's arity. The
    cost was not a compile error at the producer but a
    `ValueError: not enough values to unpack (expected 3, got 2)` raised out
    of `module_gen.gen_module_impl` into the user's terminal the first time a
    nested `async def` captured an annotated parameter -- and it survived
    because that branch was, separately, recorded as already-landed. With
    named fields a missing one is a missing attribute at the producer, and
    the two producers below cannot disagree about the shape at all.

      decl        -- the declaring statement: a `VarDecl` to wrap in a box-init
                     IN PLACE; a plain first-binding `AssignStmt`, which
                     `_apply_nested_async_capture` replaces with the equivalent
                     box-init `VarDecl`; or None for a captured PARAMETER, where
                     there is no declaration to mutate, so the raw param is
                     renamed (`_capsrc_name`) and a box-init is prepended.
      kind        -- the box cell's element kind, a `_BOX_SHIMS` key. NOT
                     `_KIND_CTYPE` (which is the slot's C type): this is
                     which `__mojo_box_new_*`/`_get_*`/`_set_*` trio runs.
      struct_name -- when the captured value is a struct POINTER, the struct
                     to round-trip the cell back through at each read/write
                     (`_box_get_call` / `_box_set_args`), else None. Only
                     Increment E's struct captures set it."""

    def __init__(self, decl, kind, struct_name=None):
        self.decl = decl
        self.kind = kind
        self.struct_name = struct_name


def _outer_boxable_locals(outer: N.FunctionDef) -> dict:
    """`{name: _Capture}` for every top-level `var name = <init>`
    directly in `outer`'s own body whose value v0's capture box can
    represent -- kind 'i' (int/bool, Increment 0), 'd' (float) or 'p'
    (string) (Increment C). Increment A: the initializer no longer has to
    be a bare int literal, only statically confident in kind (explicit
    `Int`/`Float64`/`String`-family annotation, or a `_strict_init_kind`
    match).

    A local a SIBLING nested async already boxed counts, at that box's
    own kind (`_boxed_init_kind`) -- two nested `async def`s capturing one
    enclosing local must share one cell, and after the first capture the
    initializer is the box, not the original expression. The struct name
    comes from the same `_BOX_STRUCT_OF` entry the first capture
    registered, so a struct cell round-trips back to its real `T *` here
    too rather than degrading to a raw int64_t cell."""
    env = _static_env(outer)
    out = {}
    # Every name bound so far at the top of `outer`'s body (params first). A
    # plain `name = <init>` is a boxable declaration only when it is the
    # FIRST binding of `name`: a later plain reassignment is an ordinary
    # write to the box `_cap_rewrite_stmts` already routes, and a name that
    # is a parameter is the captured-PARAMETER path's job, not this one.
    bound = {pn for pn, _pa in outer.params}
    for s in outer.body:
        if isinstance(s, N.VarDecl):
            name = s.name
        elif isinstance(s, N.AssignStmt) and isinstance(s.target, N.IdentExpr):
            # A plain assignment is a declaration only as the FIRST binding of
            # its name. A later one is an ordinary write, which
            # `_cap_rewrite_stmts` already routes through the box, and a name
            # that is a parameter belongs to the captured-PARAMETER path.
            if s.target.name in bound:
                continue
            name = s.target.name
        else:
            continue
        bound.add(name)
        boxed = _boxed_init_kind(s.value)
        k = _ann_kind(s.type_ann)
        sname = None
        if boxed is not None:
            k = boxed
            sname = _BOX_STRUCT_OF.get(name)
        else:
            if k is None:
                k = _strict_init_kind(s.value, env)
            # Increment E: a local initialised from a same-module class
            # constructor holds a struct POINTER. It boxes through the
            # existing `i64` cell (a pointer is pointer-sized); record the
            # struct name so `_box_get_call`/`_box_set_args` can round-trip
            # the cell back to a real `T *` at each use.
            if k == 'i' and isinstance(s.value, N.CallExpr) \
                    and isinstance(s.value.func, N.IdentExpr):
                _cs = s.value.func.name
                if _cs in _STRUCT_NAMES:
                    sname = _cs
        if k in ('i', 'd', 'p'):
            out[name] = _Capture(s, k, sname)
    return out


def _called_from_nested_async(outer: N.FunctionDef, name: str) -> bool:
    """True if `name` (a hoisted nested async's bare name) is invoked from
    inside a FURTHER-nested `async def` sibling. The box-handle threading
    only covers `outer`'s own body plus ordinary nested sibling functions
    (`_thread_box_through_siblings`), not a nested async's own driven call
    sites (`async for` / await drive loops), so such a shape is refused to
    the cpp path rather than risk an unthreaded call -- never a
    miscompile."""
    for s in outer.body:
        if isinstance(s, N.FunctionDef) and getattr(s, 'is_async', False):
            hits: list = []
            for st in s.body:
                _find_calls_to(st, name, hits)
            if hits:
                return True
    return False


def _outer_all_locals(outer: N.FunctionDef) -> set:
    """Every name `outer` itself binds (params + any locally-declared/
    assigned name, any type) -- used only to detect whether a nested
    async def captures ANYTHING from its enclosing scope at all, before
    checking whether v0 can actually support that specific capture."""
    _outer_pnames = set()
    for _pn, _pa in outer.params:
        _outer_pnames.add(_pn)
    # `_declared_vars_body` counts only `VarDecl`, so a plain top-level
    # `name = <init>` (the first binding of a local, Python-style) would be
    # invisible here and a nested def reading it would look capture-free.
    # Those names are added explicitly; `_outer_boxable_locals` decides which
    # of them can actually be boxed.
    _plain = {s.target.name for s in outer.body
              if isinstance(s, N.AssignStmt) and isinstance(s.target, N.IdentExpr)}
    return (_outer_pnames
            | gimple_ctypes._declared_vars_body(outer.body)
            | _plain)


def _capture_scan_body(stmts: list) -> list:
    """`stmts`, with every lock-with statement (`with BlockingScopedLock/
    BlockingSpinLock(...):`) replaced by its own body inlined -- used ONLY
    to feed free-variable detection below. `_rewrite_async_stmts` elides a
    lock-with's context-manager expression ENTIRELY (see `_is_lock_with`),
    so e.g. `with BlockingScopedLock(lock): ...` never actually references
    `lock` in the compiled body -- without this, free-variable detection
    would see `lock` as a "used" identifier and refuse the capture as an
    unsupported (v0 int-only) capture even though the real compiled body
    never touches it. Duplicate identifier collection for a node that
    happens to get walked twice (this flattening's own recursion, plus
    `_used_idents_node`'s later full walk of a still-nested construct
    inside a KEPT statement) is harmless -- the caller only cares about
    set membership."""
    out = []
    for s in stmts:
        if _is_lock_with(s):
            out.extend(_capture_scan_body(s.body))
            continue
        out.append(s)
        for k in _ast_field_names(s):
            v = getattr(s, k, None)
            if k in ('line', 'col'):
                continue
            if isinstance(v, list) and v and _looks_like_stmt_list(v):
                out.extend(_capture_scan_body(v))
    return out


def _nested_async_free_vars(inner: N.FunctionDef, outer: N.FunctionDef) -> set:
    """The names `inner` reads that `outer` itself binds -- i.e. what a
    mutable capture would have to cover. Split out of
    `_nested_async_capture_plan` because TWO questions need it and they
    are genuinely different: "can v0 box these?" (the plan) and "does the
    C++ backend's complete lack of a capture model matter here?"
    (`_nested_async_drive_unthreadable`), which must be answerable on the
    C++ backend too, where this module never lowers anything."""
    all_outer = _outer_all_locals(outer)
    used = set()
    for b in _capture_scan_body(inner.body):
        used |= gimple_ctypes._used_idents_node(b)
    # Plain unpack loop, NOT `{p for p, _a in inner.params}` — a
    # comprehension's target unpack over a `list[tuple[str, str]]` boxes
    # both slots to int64_t self-hosted (this codebase's original,
    # longest-documented instance of this trap class). See
    # identifier-field-key identity.
    _inner_pnames = set()
    for _pn, _pa in inner.params:
        _inner_pnames.add(_pn)
    inner_declared = (_inner_pnames
                       | gimple_ctypes._declared_vars_body(inner.body))
    # A plain `f = ...` (also inside an `except`/`with` body) binds a LOCAL of
    # `inner` in Python even when `outer` binds the same name; `_declared_vars_body`
    # only sees `var` declarations. Names `inner` declares `nonlocal`/`global` are
    # the exception: those stay the enclosing function's.
    _own_bound = set()
    for _bn in gimple_exprtypes._walk_own_body(inner.body):
        _own_bound |= _ca_binding_names(_bn)
    _declared_outer = set()
    for _nz in gimple_exprtypes._walk_own_body(inner.body):
        if isinstance(_nz, N.NonlocalStmt) or isinstance(_nz, N.GlobalStmt):
            for _nzn in _nz.names:
                _declared_outer.add(_nzn)
    # In Mojo source a plain `x += 1` / `x = v` in a nested def mutates the CAPTURED
    # variable (by-reference capture, no `nonlocal` keyword); the Python rule (an
    # assignment makes a local) holds only for Python source (`_PY_SRC`, set by the
    # callers of `lower` from the module's file name).
    if _PY_SRC[0]:
        inner_declared = inner_declared | (_own_bound - _declared_outer)
    return (used - inner_declared) & all_outer


def _scan_unthreadable_nested_async_gens(stmts: list) -> None:
    """Populate `_UNTHREADABLE_NESTED_ASYNC_GENS` for a whole module, on
    BOTH backends. Called from `lower()` before it either lowers anything
    (stack-switch) or returns untouched (C++) -- see that function's
    comment for why the C++ path needs it, and
    `_nested_async_drive_unthreadable` for the decision itself, which this
    shares rather than re-deriving. Deliberately read-only apart from that
    set: it does not go through the AST-mutating passes (`_rewrite_native_
    future_refs`, the eligibility probes' await-hoisting) that the
    stack-switch path runs, so a module compiled with `MOJO_CORO=cpp` is
    handed back byte-for-byte the AST it came in with."""
    for s in stmts:
        if not (isinstance(s, N.FunctionDef) and not getattr(s, 'is_generator', False)
                and not getattr(s, 'is_async', False)):
            continue
        for inner in s.body:
            if isinstance(inner, N.FunctionDef) and getattr(inner, 'is_async', False):
                _nested_async_drive_unthreadable(inner, s)


def _nested_async_drive_unthreadable(inner: N.FunctionDef,
                                     outer: N.FunctionDef) -> bool:
    """True iff `inner` is a nested `async def` that must NOT be lowered
    to the stack-switch path, and must be refused by the C++ backend too,
    because a sibling nested `async def`'s `async for`/await drive loop is
    one of its call sites: the capture box cannot be threaded into a driven
    consumer, and the C++ emitter has no capture model at all, so it emits
    a body referencing the captured name where it does not exist -- a hard
    "'acc' was not declared in this scope" from the generated .cpp, which
    blames generated code rather than the program.

    Records the name (bare and `__mgco_<outer>_<name>`-qualified) in
    `_UNTHREADABLE_NESTED_ASYNC_GENS` as a side effect, which is how
    `cpp_async.py` learns about it -- see that set's own docstring. The
    recording used to happen inside `_hoist_nested_async`, which runs ONLY
    when the stack-switch backend is enabled, so on the C++ backend (the
    `MOJO_CORO=cpp` escape hatch) the set was always empty and this guard
    never fired: the exact shape the set was invented for produced a
    generated-C++ error on that backend instead of the honest refusal the
    default backend gave. Hence the call from `lower()` on both paths.

    "Captures something" is required, and is the whole reason this is not
    just `_called_from_nested_async`: a capture-less nested generator
    driven by a sibling is fine on the C++ backend (measured -- it is the
    one shape of this family that runs there and prints the right answer),
    and refusing it would trade a working program for a message."""
    if not _called_from_nested_async(outer, inner.name):
        return False
    if not _nested_async_free_vars(inner, outer):
        return False
    _UNTHREADABLE_NESTED_ASYNC_GENS.add(inner.name)
    _UNTHREADABLE_NESTED_ASYNC_GENS.add(
        f'__mgco_{_cm_as_str(outer.name)}_{_cm_as_str(inner.name)}')
    return True


def _nested_async_capture_plan(inner: N.FunctionDef, outer: N.FunctionDef,
                               self_struct: str | None = None) -> dict | None:
    """`{}` if `inner` captures nothing from `outer` (the common case --
    proceed exactly as before); a non-empty `{name: _Capture}` are the
    captures to box; `None` when `inner` captures something from `outer`
    that v0 cannot support -- distinct from "no captures at all" so the
    caller can refuse (fall through to the cpp path) instead of silently
    compiling a body that references an unresolved bare name.

    `self_struct` is set when `outer` is a method of that struct: its
    `self` is then NOT a box -- `_capture_self_into_generator` hands it over
    as a pointer -- so it is left out of the plan rather than refused."""
    captured_names = _nested_async_free_vars(inner, outer)
    # BEFORE the "captures nothing" early-out below, deliberately. The
    # unthreadable-call-site test is about the CALL SITE, not about what
    # `inner` happens to close over, and running it only for a capturing
    # `inner` left the capture-less case silently miscompiled: a nested
    # async GENERATOR with no captures of its own, driven by `async for`
    # from a sibling nested `async def`, was hoisted, and the call site
    # inside that sibling's hoisted body was left as the BARE `gen_start`
    # -- `_rewrite_asyncio_run_stmts` only qualifies a call that still
    # sits in the enclosing function's own body, and a nested async's
    # body has been hoisted out of it by then. So the program linked
    # against a `__mojo_gen_start` that nothing defines, the call site
    # degraded to the "unavailable in compiled mode" stub returning 0, and
    # the `async for` loop consumed a generator that never ran:
    #
    #     __mgco_gen_start: unavailable in compiled mode0      (CPython: 3)
    #
    # Refusing here routes it through the same honest whole-module
    # refusal a capturing `inner` already got, which is the direction
    # every other unthreadable shape in this file takes.
    if _called_from_nested_async(outer, inner.name):
        return None            # unthreadable call site -- refuse (cpp path)
    if not captured_names:
        return {}
    boxable = _outer_boxable_locals(outer)
    penv = _static_env(outer)          # param annotation kinds + callsite contract
    outer_param_names = set()
    for _pn, _pa in outer.params:
        outer_param_names.add(_pn)
    plan: dict = {}
    for n in captured_names:
        if n == 'self' and self_struct is not None:
            continue                    # handed over as a pointer, not boxed
        if n in boxable:
            plan[n] = boxable[n]
            continue
        if n in outer_param_names:      # Increment B: a captured PARAMETER
            k = penv.get(n)
            if k in ('i', 'd', 'p'):
                # No `decl` -- a parameter has no VarDecl to wrap in place,
                # and no struct to round-trip (`_capsrc_name` + a prepended
                # box-init is all a param capture needs). Both are spelled
                # out here rather than left to a shorter tuple so this
                # branch cannot produce a shape the three passes in
                # `_apply_nested_async_capture` do not expect; that is
                # exactly the arity drift this branch is the subject of,
                # see `_Capture`.
                plan[n] = _Capture(None, k)
                continue
        return None                     # something v0 can't box -- refuse
    return plan


# box handle C identifier -> the struct type it boxes a POINTER to
# (Increment E). Keyed by the handle, not the source name, because the
# handle is unique per scope while the same captured name is re-boxed once
# per enclosing scope that captures it. The CELL is the ordinary `i64` one
# (a pointer is pointer-sized) -- only the read/write BOUNDARY needs an
# explicit round trip, and that round trip reuses machinery this codegen
# already has for exactly this problem (see _apply_async_struct_param_erasure,
# which erases a struct-typed param's pointer bit-pattern through
# __mojo_gen_arg):
#   read   int64_t cell -> `UnsafePointer[T](__mojo_box_get_i64(h))` -> `T *`
#   write  `T *` value  -> `<value>.address`                       -> int64_t
# A GIMPLE int64_t-returning box read used directly as `obj.field`'s
# receiver would be "request for member in something not a structure", and a
# `T *` passed to an int64_t setter is "makes integer from pointer without a
# cast". Both are fixed by these, not by a new cell type.
_BOX_STRUCT_OF: dict = {}

# Enclosing-function name -> the captured local names whose box has ALREADY
# been wired into that function's body by `_apply_nested_async_capture`.
# `_hoist_nested_async` calls that function once per nested `async def`, and
# two nested asyncs capturing the SAME local must share ONE cell, so the
# second call has to know which of its captures are already done. Same
# per-module lifetime as `_BOX_STRUCT_OF`; see
# `_apply_nested_async_capture`'s docstring.
_WIRED_CAPTURES: dict = {}


def _box_get_call(cident: str, kind: str):
    """The expression that READS a boxed value in this scope: the kind's
    getter, round-tripped back to the boxed struct's pointer type when
    there is one."""
    call = _call(_BOX_SHIMS[kind][1], [_c_ident(cident)])
    _sname = _BOX_STRUCT_OF.get(cident)
    if _sname is None:
        return call
    return N.CallExpr(
        func=N.SubscriptExpr(obj=N.IdentExpr(name='UnsafePointer'),
                             index=N.IdentExpr(name=_sname)),
        args=[call])


def _box_set_args(cident: str, kind: str, val):
    """The (handle, value) argument pair for a boxed WRITE, with the value
    narrowed to the cell's element type when the cell holds a struct
    pointer."""
    _sname = _BOX_STRUCT_OF.get(cident)
    if _sname is None:
        return [_c_ident(cident), val]
    return [_c_ident(cident), N.MemberExpr(obj=val, member='address')]


def _cap_rewrite_expr(node, box_names: dict):
    """Replace every read of a captured name with the kind-appropriate box
    getter (`__mojo_box_get_i64/_d/_p`) applied to `<box-handle ident>`.
    `box_names` maps the captured bare name to a `(cident, kind)` pair:
    `cident` is the C identifier holding its box handle IN THIS SCOPE (the
    nested body's own hidden parameter, or the enclosing function's own
    now-boxed local -- same name, new meaning); `kind` is 'i'/'d'/'p'."""
    if node is None or not hasattr(node, '__dict__'):
        return node
    if isinstance(node, N.IdentExpr) and node.name in box_names:
        _ci, _k = box_names[node.name]
        return _box_get_call(_ci, _k)
    for k in _ast_field_names(node):
        v = getattr(node, k, None)
        if k in ('line', 'col'):
            continue
        if isinstance(v, list):
            setattr(node, k, [_cap_rewrite_expr(x, box_names) if hasattr(x, '__dict__') else x
                              for x in v])
        elif hasattr(v, '__dict__'):
            setattr(node, k, _cap_rewrite_expr(v, box_names))
    return node


def _cap_rewrite_stmts(stmts: list, box_names: dict) -> list:
    """Rewrite every read/write of a captured name (see _cap_rewrite_expr)
    throughout `stmts`. Never descends into a nested FunctionDef -- a
    further-nested closure resolves/handles its OWN captures separately
    (and, critically, must not have this scope's box_names mapping
    applied to whatever unrelated bare names it happens to also use)."""
    out = []
    for s in stmts:
        if isinstance(s, N.FunctionDef):
            out.append(s)
            continue
        if (isinstance(s, N.AssignStmt) and isinstance(s.target, N.IdentExpr)
                and s.target.name in box_names):
            bname, bk = box_names[s.target.name]
            val = _cap_rewrite_expr(s.value, box_names)
            out.append(N.ExprStmt(value=_call(_BOX_SHIMS[bk][2],
                                             _box_set_args(bname, bk, val))))
            continue
        if (isinstance(s, N.AugAssignStmt) and isinstance(s.target, N.IdentExpr)
                and s.target.name in box_names):
            bname, bk = box_names[s.target.name]
            cur = _box_get_call(bname, bk)
            rhs = _cap_rewrite_expr(s.value, box_names)
            new_val = N.BinaryOp(op=s.op[:-1], left=cur, right=rhs)
            out.append(N.ExprStmt(value=_call(_BOX_SHIMS[bk][2],
                                             _box_set_args(bname, bk, new_val))))
            continue
        if isinstance(s, N.VarDecl) and s.name in box_names:
            # A captured name re-declared in the SAME scope that captures
            # it can't happen (shadowing would make it a distinct local,
            # not a capture) -- guard rather than silently mis-rewrite.
            out.append(s)
            continue
        if isinstance(s, N.TryStmt):
            for h in (s.handlers or []):
                h.body = _cap_rewrite_stmts(h.body, box_names)
        if _declares_its_own_scope(s):
            # A nested `def` / `class` is its own function scope: pass it
            # through rather than rewriting its body with THIS coroutine's
            # context variable. See `_declares_its_own_scope`.
            out.append(s)
            continue
        for k in _ast_field_names(s):
            v = getattr(s, k, None)
            if k in ('line', 'col'):
                continue
            if isinstance(v, list) and v and _looks_like_stmt_list(v):
                setattr(s, k, _cap_rewrite_stmts(v, box_names))
            elif isinstance(v, list):
                setattr(s, k, [_cap_rewrite_expr(x, box_names) if hasattr(x, '__dict__') else x for x in v])
            elif hasattr(v, '__dict__'):
                setattr(s, k, _cap_rewrite_expr(v, box_names))
        out.append(s)
    return out


def _find_calls_to(node, name: str, out: list):
    """Every CallExpr(func=IdentExpr(name)) in `node`, never descending
    into a nested FunctionDef (mirrors _cap_rewrite_stmts's own pruning
    -- a further-nested closure's own calls are its own business)."""
    if node is None or not hasattr(node, '__dict__'):
        return
    if isinstance(node, N.FunctionDef):
        return
    if isinstance(node, N.CallExpr) and isinstance(node.func, N.IdentExpr) and node.func.name == name:
        out.append(node)
    for _fk in _ast_field_names(node):
        v = getattr(node, _fk, None)
        if isinstance(v, list):
            for x in v:
                if hasattr(x, '__dict__'):
                    _find_calls_to(x, name, out)
        elif hasattr(v, '__dict__'):
            _find_calls_to(v, name, out)


def _collect_nested_ordinary_funcs(stmts: list, out: dict) -> None:
    """`out[name] = FunctionDef` for every ordinary (non-async, non-
    generator) function nested ANYWHERE within `stmts`, descending
    through nested scopes. Any hoisted async def is already gone from
    the tree by the time this runs (`_hoist_nested_async` removed it)."""
    for s in stmts:
        if isinstance(s, N.FunctionDef):
            if not getattr(s, 'is_async', False) and not getattr(s, 'is_generator', False):
                out[s.name] = s
                _collect_nested_ordinary_funcs(s.body, out)
            continue
        for k in _ast_field_names(s):
            v = getattr(s, k, None)
            if k in ('line', 'col'):
                continue
            if isinstance(v, list) and v and _looks_like_stmt_list(v):
                _collect_nested_ordinary_funcs(v, out)


def _fn_refs_captures(fn: N.FunctionDef, cap_names: set) -> bool:
    """True if `fn`'s own body directly reads/writes one of `cap_names`
    (not counting a deeper nested function's references, nor a name `fn`
    itself re-declares/shadows)."""
    used = set()
    for b in _capture_scan_body(fn.body):
        used |= gimple_ctypes._used_idents_node(b)
    _fn_pnames = set()
    for _pn, _pa in fn.params:
        _fn_pnames.add(_pn)
    declared = (_fn_pnames
                | gimple_ctypes._declared_vars_body(fn.body))
    return bool((used - declared) & cap_names)


def _hidden_box_name(n: str) -> str:
    """The C identifier a threaded nested function receives the box
    handle for captured local `n` under (its hidden trailing param)."""
    return f'__cap_{n}'


def _append_box_args(call, cap_map: dict) -> None:
    """Append the box-handle hidden-param identifier as a trailing
    IdentExpr argument to `call`, for each captured name. Builds the
    name by string concatenation (not by subscripting a local dict
    comprehension) so the self-hosted compiler infers it as `char *`."""
    for n in cap_map:
        _append_box_arg(call, _hidden_box_name(n))


def _append_box_arg(call: gimple_ctypes.CallExpr, argname: str) -> None:
    """Append `argname` as a trailing IdentExpr argument, unless the call
    already carries it. Two nested `async def`s capturing the same
    enclosing local both thread the SAME box handle into a shared sibling
    function, so a second pass over one call site would otherwise pass the
    same handle twice and the callee would read the box out of its own
    first argument."""
    for a in call.args:
        if isinstance(a, N.IdentExpr) and a.name == argname:
            return
    call.args.append(_c_ident(argname))


def _append_cap_args(call, cap_map: dict) -> None:
    """Append each captured NAME itself (the enclosing function's own
    now-boxed local) as a trailing IdentExpr argument to `call`."""
    for n in cap_map:
        _append_box_arg(call, n)


def _apply_nested_async_capture(inner: N.FunctionDef, outer: N.FunctionDef, cap_map: dict):
    """Wires a non-empty `_nested_async_capture_plan` result: boxes each
    captured outer local (mutating its declaring VarDecl in place, or --
    for a captured PARAMETER, which has no declaration -- renaming the raw
    param and prepending a box-init that reads it), rewrites the REST of
    `outer`'s own body to read/write the box instead
    of a plain scalar, rewrites `inner`'s body to read/write the SAME box
    through a hidden trailing parameter, and appends that hidden
    parameter (plain `Int`, so `_lower_one_async`'s ordinary
    `__mojo_gen_arg` prologue binds it with zero further changes there)
    to `inner.params`, plus a matching trailing argument at every call to
    `inner.name` inside `outer`'s own body (create_task(wrapper()) and
    the bare `wrapper()` detached-async idiom both already route through
    the ordinary arg list from here on).

    Cross-closure case (the bug doc's item 4): when a FURTHER-nested
    ordinary sibling function (`caller()`, defined alongside `inner`
    inside `outer`) is the one that actually calls `inner` -- or itself
    references a captured local, or calls another such function -- the
    box handle(s) are threaded THROUGH that sibling too: it receives
    each box as its own hidden trailing `Int` parameter, its calls to
    `inner` / other threaded siblings get the matching trailing
    argument, its own direct reads/writes of a captured name are
    rewritten through the box, and the call to it from `outer`'s body
    forwards `outer`'s own box local. This is the same
    transitive-closure-through-an-ordinary-nested-function shape the
    ordinary compiled path's own 2026-07-27 fix solved for plain
    `{mut}` closures, done here as a pure AST rewrite over the plain
    `int64_t` box handle.

    IDEMPOTENT PER CAPTURED LOCAL, which is what makes two nested
    `async def`s sharing one enclosing local work at all. `_hoist_nested_
    async` calls this once per nested async, so the second call sees an
    `outer` whose body has ALREADY been rewritten: the local is a box
    handle and its reads already go through `_BOX_SHIMS`. Re-boxing it
    would allocate a second cell the first nested body never sees (its
    mutation vanishes silently), and re-running the enclosing-body rewrite
    would double-wrap every read (`__mojo_box_get_i64(__mojo_box_get_i64
    (n))` -- reading the box POINTER as if it were its contents, i.e. a
    heap address). `_WIRED_CAPTURES` records which locals of which
    enclosing function are already wired; the enclosing-body half runs for
    the not-yet-wired ones, and the nested-async half (this async's own
    body, params, and call sites) runs for all of them, because each async
    genuinely needs its own handle parameter."""
    box_kind = {n: c.kind for n, c in cap_map.items()}
    hidden = {n: (_hidden_box_name(n), box_kind[n]) for n in cap_map}
    outer_box = {n: (n, box_kind[n]) for n in cap_map}
    wired = _WIRED_CAPTURES.setdefault(_cm_as_str(outer.name), set())
    fresh = {n: c for n, c in cap_map.items() if n not in wired}
    fresh_box = {n: outer_box[n] for n in fresh}
    # Increment E: register which box handle carries a struct POINTER, so
    # each scope's read/write round-trips it through UnsafePointer[T](...)
    # / `.address`. The handle name is scope-local and unique, so both the
    # enclosing scope's box and the nested body's hidden param register
    # under their own key.
    for _n, _c in cap_map.items():
        if _c.struct_name is None:
            continue
        _BOX_STRUCT_OF[_n] = _c.struct_name
        _BOX_STRUCT_OF[_hidden_box_name(_n)] = _c.struct_name

    prepend: list = []
    for name, c in fresh.items():
        newshim = _BOX_SHIMS[c.kind][0]
        if isinstance(c.decl, N.VarDecl):
            c.decl.value = _call(newshim, [c.decl.value])
        elif c.decl is not None:
            # A plain `name = <init>` first binding: the statement becomes the
            # box-init declaration. Swapped by identity, so the object the
            # capture recorded is the one replaced; a later sibling capture
            # then sees a VarDecl with a boxed initializer (`_boxed_init_kind`).
            _decl = N.VarDecl(name=name, type_ann=c.decl.type_ann,
                              value=_call(newshim, [c.decl.value]),
                              line=c.decl.line, col=c.decl.col)
            outer.body = [_decl if st is c.decl else st for st in outer.body]
        else:
            # Increment B: a captured PARAMETER has no declaring VarDecl --
            # rename the raw param and prepend a box-init reading it, so the
            # bare param name now denotes the box handle in `outer`'s body
            # (the same invariant a boxed body-local satisfies in place).
            outer.params = [((_capsrc_name(pn) if pn == name else pn), pa)
                            for pn, pa in outer.params]
            prepend.append(N.VarDecl(
                name=name, type_ann=None,
                value=_call(newshim, [_c_ident(_capsrc_name(name))])))
    if prepend:
        outer.body = prepend + list(outer.body)

    # Only the not-yet-wired locals: a name already rewritten in a previous
    # call for a sibling nested async would be wrapped a second time here
    # (see this function's docstring).
    outer.body = _cap_rewrite_stmts(outer.body, fresh_box)
    inner.body = _cap_rewrite_stmts(inner.body, hidden)
    inner.params = list(inner.params) + [(_hidden_box_name(n), "Int") for n in cap_map]

    # ── transitive threading through ordinary nested sibling functions ──
    _thread_box_through_siblings(inner.name, outer, cap_map, hidden, set(cap_map), wired)
    wired.update(cap_map)
    # `outer.body` (reassigned just above, prepend + rewrites included) is
    # now the live body; `_hoist_nested_async` finishes by filtering the
    # hoisted async defs out of THIS list, so nothing is lost.
    return prepend


def _fn_body_calls(fn: N.FunctionDef, name: str) -> list:
    hits: list = []
    for st in fn.body:
        _find_calls_to(st, name, hits)
    return hits


def _thread_box_through_siblings(inner_name: str, outer: N.FunctionDef,
                                 cap_map: dict, hidden: dict, cap_names: set,
                                 wired: set) -> None:
    """See `_apply_nested_async_capture`'s docstring, cross-closure case.
    `inner_name` is the hoisted nested async's bare name; every ordinary
    function nested in `outer` that (transitively) calls it or references
    a captured local receives the box handle(s) as hidden trailing
    params, with its calls and the call to it from `outer` given the
    matching trailing arguments.

    `wired` (the enclosing function's already-wired capture names) is what
    keeps a SECOND call for a sibling nested async from wiring the same
    sibling twice: a sibling a previous call already gave the box handle
    to has that read/writes already rewritten and that parameter already
    declared, so only the not-yet-wired names are re-done here. The
    trailing ARGUMENTS are still appended for all of `cap_map` -- the
    sibling's call to THIS async genuinely needs all of them -- and
    `_append_box_arg` drops one a call already carries."""
    nested_funcs: dict = {}
    for st in outer.body:
        if (isinstance(st, N.FunctionDef) and not getattr(st, 'is_async', False)
                and not getattr(st, 'is_generator', False)):
            nested_funcs[st.name] = st
            _collect_nested_ordinary_funcs(st.body, nested_funcs)
    all_names: list = list(nested_funcs.keys())
    needy: list = []
    for fname in all_names:
        fn = nested_funcs[fname]
        if len(_fn_body_calls(fn, inner_name)) > 0 or _fn_refs_captures(fn, cap_names):
            needy.append(fname)
    changed = True
    while changed:
        changed = False
        for fname in all_names:
            if fname in needy:
                continue
            fn = nested_funcs[fname]
            hit = False
            for other in needy:
                if len(_fn_body_calls(fn, other)) > 0:
                    hit = True
            if hit:
                needy.append(fname)
                changed = True
    for fname in needy:
        fn = nested_funcs[fname]
        todo = {n: hidden[n] for n in cap_map if n not in wired}
        if todo:
            fn.body = _cap_rewrite_stmts(fn.body, todo)
        new_params: list = list(fn.params)
        have = set()
        for _pn, _pa in new_params:
            have.add(_pn)
        for n in cap_map:
            if _hidden_box_name(n) not in have:
                new_params.append((_hidden_box_name(n), 'Int'))
        fn.params = new_params
        targets: list = [inner_name]
        for other in needy:
            targets.append(other)
        for tgt in targets:
            if tgt == fname:
                continue
            for call in _fn_body_calls(fn, tgt):
                _append_box_args(call, cap_map)
    # calls that live directly in `outer`'s own body (not inside a nested
    # function) read `outer`'s own now-boxed local by name.
    outer_targets: list = [inner_name]
    for other in needy:
        outer_targets.append(other)
    for tgt in outer_targets:
        hits: list = []
        for st in outer.body:
            _find_calls_to(st, tgt, hits)
        for call in hits:
            _append_cap_args(call, cap_map)


def _only_called_in(outer: N.FunctionDef, name: str) -> bool:
    """True when every mention of `name` inside `outer` is the callee of a
    CallExpr -- i.e. the nested def is never passed around as a value."""
    callee_ids = set()
    nodes = _walk(outer)
    for n in nodes:
        if isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr) and n.func.name == name:
            callee_ids.add(id(n.func))
    for n in nodes:
        if isinstance(n, N.IdentExpr) and n.name == name and id(n) not in callee_ids:
            return False
    return True


def _generator_result_escapes(outer: N.FunctionDef, name: str) -> bool:
    """True when a call to the nested generator `name` in `outer` can hand
    its generator object out of `outer`'s frame. Only a generator that
    captures `self` cares: its hidden `self` pointer is `outer`'s own
    receiver, so a generator outliving the method would dereference a
    struct the caller may already have dropped. Consuming positions are
    safe: an iteration source, an expression statement, the argument of
    `next(...)`, and assignment to a plain local -- and a local that holds
    the generator is safe only while every mention of it is one of the
    same consuming positions."""
    def _is_call(n) -> bool:
        return (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                and n.func.name == name)

    def _is_next_of(n):
        return (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                and n.func.name == 'next' and len(n.args) == 1)

    nodes = _walk(outer)
    safe_calls = set()
    local_names = set()
    for n in nodes:
        if isinstance(n, N.ForStmt) and _is_call(n.iterable):
            safe_calls.add(id(n.iterable))
        elif isinstance(n, N.ExprStmt) and _is_call(n.value):
            safe_calls.add(id(n.value))
        elif isinstance(n, N.AssignStmt) and isinstance(n.target, N.IdentExpr) \
                and _is_call(n.value):
            safe_calls.add(id(n.value))
            local_names.add(n.target.name)
        elif _is_next_of(n) and _is_call(n.args[0]):
            safe_calls.add(id(n.args[0]))
    for n in nodes:
        if _is_call(n) and id(n) not in safe_calls:
            return True
    if not local_names:
        return False
    safe_names = set()
    for n in nodes:
        if isinstance(n, N.ForStmt) and isinstance(n.iterable, N.IdentExpr):
            safe_names.add(id(n.iterable))
        elif isinstance(n, N.AssignStmt) and isinstance(n.target, N.IdentExpr):
            safe_names.add(id(n.target))
        elif _is_next_of(n) and isinstance(n.args[0], N.IdentExpr):
            safe_names.add(id(n.args[0]))
        elif (isinstance(n, N.MemberExpr) and isinstance(n.obj, N.IdentExpr)
                and n.member in ('close', 'send', 'throw', 'gi_frame', 'gi_running',
                                 'gi_code', 'gi_suspended')):
            # `gen.close()` / `gen.send(v)` / `gen.throw(e)` drive the
            # generator in place; the object does not leave the frame.
            safe_names.add(id(n.obj))
    for n in nodes:
        if isinstance(n, N.IdentExpr) and n.name in local_names and id(n) not in safe_names:
            return True
    return False


def _capture_self_into_generator(inner: N.FunctionDef, outer: N.FunctionDef,
                                 struct_name: str):
    """Hands the enclosing method's `self` to a hoisted nested generator
    `inner` as a hidden trailing `Int` parameter -- the same pointer-sized
    transport the box handles use, and deliberately not a struct-typed
    parameter: the sync-generator eligibility gate is scalar-only, and a
    struct param would also take the `T *` prologue path nothing sync
    exercises. The body re-types it on entry (`self: T = UnsafePointer[T]
    (__cap_self)`, the same int-to-pointer erasure `_async_method_setup`
    uses for a struct param), so every `self.field` in the body lowers as
    it does in a method. Each direct call site in `outer` passes `self` as
    its address. Nothing in `outer` is rewritten: `self` already names the
    live receiver there."""
    hidden = _hidden_box_name('self')
    inner.params = list(inner.params) + [(hidden, 'Int')]
    _erase = N.CallExpr(
        func=N.SubscriptExpr(obj=N.IdentExpr(name='UnsafePointer'),
                             index=N.IdentExpr(name=struct_name)),
        args=[_c_ident(hidden)])
    inner.body = [N.VarDecl(name='self', type_ann=struct_name, value=_erase)] \
        + list(inner.body)
    # Both writes above are to nodes the walk memo may already hold (the
    # capture planner walked `inner` and `outer` before this ran), so each
    # is invalidated: `inner` for its params and body, each call for the
    # argument it gained. Invalidation runs up the parent edges, which
    # drops the enclosing `outer` and everything between it and the call.
    _walk_ast_invalidate(inner)
    hits: list = []
    for st in outer.body:
        _find_calls_to(st, inner.name, hits)
    for call in hits:
        call.args.append(N.MemberExpr(obj=N.IdentExpr(name='self'), member='address'))
        _walk_ast_invalidate(call)


def _calls_in_nested_defs(outer: N.FunctionDef, inner: N.FunctionDef) -> bool:
    """True if a def nested in `outer` (other than `inner` itself) calls
    `inner`. A sibling def would need the `self` pointer threaded through
    it, which only the box machinery does, so the self capture refuses
    rather than miscompile."""
    for st in outer.body:
        if isinstance(st, N.FunctionDef) and st is not inner:
            for n in _walk(st):
                if (isinstance(n, N.CallExpr) and isinstance(n.func, N.IdentExpr)
                        and n.func.name == inner.name):
                    return True
    return False


def _hoist_note(inner, why: str) -> None:
    """MOJO_DEBUG note naming why a nested generator stayed out of the
    stack-switch hoist (it then falls to the C++ path, which has no capture
    model and refuses the module)."""
    from mojo.middle.types import _debug_note
    _debug_note('[coro] nested generator ' + repr(inner.name) + ' ' + why)


def _hoist_nested_sync_generator(s: N.FunctionDef, inner: N.FunctionDef,
                                 meta: list, base: str, struct_name):
    """Lowers one nested SYNC generator `inner` of enclosing def `s` (a plain
    function, or a struct method when `struct_name` is set) as a hoisted
    top-level generator named `base`. Returns the lowered body, or None when
    it stays in place. The caller renames the call sites and removes `inner`
    (`_finish_sync_hoist`).

    Only the capturing shape is hoisted: a sync generator that captures
    nothing already compiles through the C++ companion
    (`_cpp_compile_nested_sync_helpers`), so moving it would change working
    output for no gain. The capture rides the same box machinery as a
    nested async generator -- the enclosing local becomes a heap box, and
    the generator takes the box handle as a trailing hidden parameter that
    every call site in the enclosing function forwards. A method's `self`
    is the one capture that is not boxed: see `_capture_self_into_generator`."""
    _el = _eligible(inner)
    if not _el[0]:
        _hoist_note(inner, 'is not eligible for the stack-switch lowering: ' + _el[1])
        return None
    # The box handle travels as a hidden argument that only the enclosing
    # function's own CALL sites can supply. A generator that escapes as a
    # value (`return render`) would be called later with no handle, so it
    # stays on the C++ path.
    if not _only_called_in(s, inner.name):
        _hoist_note(inner, 'escapes as a value, so the capture handle cannot be supplied')
        return None
    cap_map = _nested_async_capture_plan(inner, s, self_struct=struct_name)
    if cap_map is None:
        _hoist_note(inner, 'has a capture the box machinery cannot take (no capture plan)')
        return None
    uses_self = struct_name is not None and 'self' in _nested_async_free_vars(inner, s)
    if not cap_map and not uses_self:
        return None
    if uses_self:
        # The `self` pointer is only valid while the method's frame is live:
        # a generator that outlives it, or that a sibling def drives, cannot
        # be given it honestly.
        if _generator_result_escapes(s, inner.name) or _calls_in_nested_defs(s, inner):
            _hoist_note(inner, 'holds `self` but its result escapes the method or a sibling def drives it')
            return None
    if cap_map:
        _apply_nested_async_capture(inner, s, cap_map)
    if uses_self:
        _capture_self_into_generator(inner, s, struct_name)
    body = _lower_one(inner, meta, base=base)
    meta[-1]['nested'] = True
    meta[-1]['captures'] = list(cap_map.keys()) + (['self'] if uses_self else [])
    return body


def _finish_sync_hoist(s: N.FunctionDef, sync_rename: dict) -> None:
    """Removes the hoisted sync generators from `s.body` and renames every
    call to them to its qualified base. Walks the WHOLE remaining body, nested
    sibling defs included: a sibling `def` that drives the generator is a
    call site too, and `_find_calls_to` prunes those."""
    if not sync_rename:
        return
    s.body = [x for x in s.body
              if not (isinstance(x, N.FunctionDef)
                      and getattr(x, 'is_generator', False)
                      and x.name in sync_rename)]
    # `s.body` was replaced and each renamed call is rewritten in place, and
    # the walk memo may hold both (`_hoist_nested_sync_generator` walked
    # them to decide eligibility). Invalidate each written node.
    _walk_ast_invalidate(s)
    for _st in s.body:
        for _n in _walk(_st):
            if (isinstance(_n, N.CallExpr) and isinstance(_n.func, N.IdentExpr)
                    and _n.func.name in sync_rename):
                _n.func.name = sync_rename[_n.func.name]
                _walk_ast_invalidate(_n)


def _hoist_method_nested_generators(m: N.FunctionDef, struct_name: str,
                                    meta: list) -> list:
    """The method analogue of `_hoist_nested_async`'s sync-generator branch:
    a struct method (not itself a generator or async def) that defines a
    capturing nested sync generator, which `_hoist_nested_async` never reached
    because it walks only top-level statements. The base is qualified by the
    struct AND the method name, so two classes' methods can each define a
    nested `g` without colliding. Returns the lowered generator bodies; `m`
    stays in its struct."""
    hoisted = []
    sync_rename = {}
    for inner in list(m.body):
        if not (isinstance(inner, N.FunctionDef) and getattr(inner, 'is_generator', False)
                and not getattr(inner, 'is_async', False)):
            continue
        base = f'__mgco_{struct_name}_{m.name}_{inner.name}'
        body = _hoist_nested_sync_generator(m, inner, meta, base, struct_name)
        if body is not None:
            hoisted.append(body)
            sync_rename[inner.name] = base
    _finish_sync_hoist(m, sync_rename)
    return hoisted


def _hoist_nested_async(stmts: list, meta: list):
    """A `@parameter async def wrapper(): ...` local to an ordinary
    function (the create_task(wrapper()) idiom) is lowered exactly like a
    top-level one, EXCEPT its base is qualified by the enclosing function's
    name (`__mgco_<outer>_<wrapper>`) -- two different enclosing functions
    may each define their own nested helper with the SAME bare name (a
    real shape this project's test suite specifically covers), so a flat
    `_generator_api`-style registration would collide. Returns
    (stmts_with_nested_defs_removed, hoisted_body_defs,
    {enclosing_fn_name: {nested_name: qualified_base}})."""
    hoisted = []
    local_maps: dict[str, dict[str, str]] = {}
    _scan_func_ret_kinds(stmts)
    # Worklist, not a single pass: a hoisted body (an async def that was
    # itself nested in an async def) can carry nested defs of ITS own, and
    # a one-level scan would leave those inline with every desugared drive
    # loop in them pointing at a trampoline nobody emits. Each produced
    # body is appended to `items` and gets the same direct-children scan
    # the module-level functions get; nesting depth is finite, so the loop
    # terminates.
    items = list(stmts)
    _work = 0
    while _work < len(items):
        s = items[_work]
        _work += 1
        if not (isinstance(s, N.FunctionDef) and not getattr(s, 'is_generator', False)
                and not getattr(s, 'is_async', False)):
            continue
        rename = {}
        sync_rename = {}
        # `_apply_nested_async_capture` rewrites (and may reassign) `s.body`
        # in place -- capture reads/writes in the enclosing body, the box
        # init prepend. Iterate a stable snapshot of the ORIGINAL nested
        # defs, then rebuild `s.body` by filtering the (rewritten) current
        # `s.body` -- NOT from a separately-accumulated `kept` list, which
        # would drop those in-body rewrites (an enclosing-scope write of a
        # captured local becomes a new __mojo_box_set_* ExprStmt node).
        original_body = list(s.body)
        for inner in original_body:
            # A nested SYNC generator that reads an enclosing local or
            # parameter. Only the capturing shape is hoisted here: a sync
            # generator that captures nothing already compiles through the
            # C++ companion (`_cpp_compile_nested_sync_helpers`), so moving
            # it would change working output for no gain. The capture rides
            # the same box machinery as a nested async generator -- the
            # enclosing local becomes a heap box, and the generator takes
            # the box handle as a trailing hidden parameter that every call
            # site in the enclosing function forwards. Calls are renamed to
            # the qualified base below, so two enclosing functions can each
            # define a nested `g` without colliding.
            if (isinstance(inner, N.FunctionDef) and getattr(inner, 'is_generator', False)
                    and not getattr(inner, 'is_async', False)):
                base = f'__mgco_{s.name}_{inner.name}'
                body = _hoist_nested_sync_generator(s, inner, meta, base, None)
                if body is not None:
                    hoisted.append(body)
                    items.append(body)
                    sync_rename[inner.name] = base
                continue
            if isinstance(inner, N.FunctionDef) and getattr(inner, 'is_async', False):
                base = f'__mgco_{s.name}_{inner.name}'
                # A capture reached only through a sibling nested async's
                # `async for`/await drive loop cannot have its box handles
                # threaded to where the generator is actually driven from,
                # and the C++ path is NOT a safe fallback for it: that
                # emitter has no capture model at all, so it emits the body
                # referencing the captured name in a scope where it does
                # not exist -- `'acc' was not declared in this scope` from
                # the generated .cpp, a hard compile error pointing at
                # generated code rather than at the program. Skip it here
                # and record the name for the C++ emitter (which consults
                # the set) to refuse too, turning a confusing generated-C
                # error into an honest one naming the construct. Checked
                # BEFORE eligibility, because it is a property of the call
                # site, not of the body.
                if _nested_async_drive_unthreadable(inner, s):
                    continue
                if any(isinstance(n, N.YieldExpr) for n in _walk(inner)):
                    ok, _why = _eligible_async_gen(inner, nested=True)
                    if ok:
                        # Increment D: a mutable outer capture into a nested
                        # async GENERATOR is boxed exactly like the plain
                        # `async def` branch below. A capture v0's box
                        # cannot represent yields `None` here and falls
                        # through to the cpp path unchanged.
                        cap_map = _nested_async_capture_plan(inner, s)
                        if cap_map is None:
                            # Not boxable at all (an opaque initializer, a
                            # container, ...). Nothing to thread, so this
                            # one genuinely is the C++ emitter's problem.
                            _UNTHREADABLE_NESTED_ASYNC_GENS.add(inner.name)
                            _UNTHREADABLE_NESTED_ASYNC_GENS.add(base)
                            continue
                        if cap_map:
                            _apply_nested_async_capture(inner, s, cap_map)
                        body = _lower_one_async_gen(inner, meta, base=base)
                        hoisted.append(body)
                        items.append(body)
                        meta[-1]['nested'] = True
                        meta[-1]['captures'] = list(cap_map.keys())
                        rename[inner.name] = base
                        continue
                else:
                    cap_map = _nested_async_capture_plan(inner, s)
                    if cap_map is not None:
                        ok, _why = _eligible_async(inner, nested=True)
                        if ok:
                            if cap_map:
                                _apply_nested_async_capture(inner, s, cap_map)
                            body = _lower_one_async(inner, meta, base=base)
                            hoisted.append(body)
                            items.append(body)
                            meta[-1]['nested'] = True
                            meta[-1]['captures'] = list(cap_map.keys())
                            rename[inner.name] = base
                            continue
        _finish_sync_hoist(s, sync_rename)
        if rename:
            s.body = [x for x in s.body
                      if not (isinstance(x, N.FunctionDef)
                              and getattr(x, 'is_async', False)
                              and x.name in rename)]
            local_maps[s.name] = rename
    return stmts, hoisted, local_maps


_CVAR = '__c'


def _mojo_to_c_type(ann: str) -> str:
    return {
        'Int': 'int64_t', 'Int64': 'int64_t', 'Int32': 'int64_t', 'int': 'int64_t',
        'Bool': '_Bool', 'bool': '_Bool',
        'String': 'char *', 'StringLiteral': 'char *', 'str': 'char *',
        'float': 'double',
        '': 'int64_t', None: 'int64_t',
    }.get(ann, 'int64_t')


def _lower_one(fn: N.FunctionDef, meta: list,
               struct_name: str | None = None,
               struct_def=None, base: str | None = None) -> N.FunctionDef:
    is_method = struct_name is not None
    # A @classmethod generator method: `cls` is NOT a real typed receiver
    # (verified in _eligible to be unreferenced in the body). Its start
    # signature carries an opaque, never-read int64_t placeholder in slot
    # 0 -- exactly the shape gimple_gen_methods.py's `_generator_method_
    # api` call-site lowering already expects for a classmethod generator
    # -- but the trampoline / body have NO `{Struct} *` param, so for
    # emit_c/body purposes this behaves like a free-function generator
    # with one extra leading (ignored) int64_t arg slot.
    #
    # A @staticmethod generator method is receiver-less on BOTH counts: no
    # placeholder slot and, crucially, NO leading parameter to strip. It used
    # to be classified as an instance method here (only classmethod was
    # special-cased), so `_lower_one` declared a `{Struct} *` self the caller
    # never passed AND dropped the method's first REAL parameter from
    # `real_params` -- every staticmethod generator method was miscompiled.
    # `N.method_receiver_kind` is the one rule (see fire_compiler).
    _rcv_kind = method_receiver_kind(fn) if is_method else ''
    is_classmethod = is_method and _rcv_kind == 'cls'
    has_self = is_method and _rcv_kind == 'self'
    if base is None:
        base = (f'__mgco_{_cm_as_str(struct_name)}_{_cm_as_str(fn.name)}' if is_method
                else f'__mgco_{_MODULE_QUALIFIER}_{_cm_as_str(fn.name)}' if _MODULE_QUALIFIER
                else f'__mgco_{_cm_as_str(fn.name)}')
    body_name = f'{base}_body'
    env = _static_env(fn, struct_def)
    # Captures a moved nested generator took as `bool` parameters
    # (`_lower_escaping_generators`' `_mojo_bool_capture_params`): their
    # bool-ness is syntactic evidence about the CAPTURE, recorded on the
    # def because by the time this lowering runs the originating binder
    # (a bool literal local of the enclosing def, or an unannotated
    # parameter every call site passes a bool to) is nowhere reachable --
    # and on the escaping shape no direct call site remains either. Seed
    # the env with kind 'b' so a yielded capture takes the `_Bool` slot
    # and the prologue below declares the parameter `_Bool`, instead of
    # the `_ann_kind` answer for a `bool` annotation ('i': see the policy
    # comment at `_INT_ANNS`), which renders `print(capture)` as 0/1.
    _bool_caps = getattr(fn, '_mojo_bool_capture_params', None) or ()
    for _bcn in _bool_caps:
        env[_bcn] = 'b'
    kind, _ = _generator_value_kind(fn, env, _delegated_yield_kind)
    kind = kind or 'i'

    # A method with a receiver declares it as arg 0, so ordinary params start
    # at __mojo_gen_arg index 1; a plain function — and a @staticmethod
    # method, which has none — starts at 0.
    real_params = fn.params[1:] if (is_method and _rcv_kind) else fn.params
    arg_base = 1 if (is_method and _rcv_kind) else 0
    # Per-real-param yield C kind: the param's own annotation first, then
    # the unanimous cross-call-site contract (env, populated by
    # _scan_callsite_param_kinds). A 'd' (double) param can't round-trip
    # through the int64_t arg ABI as a plain (int64_t) cast -- it needs a
    # bit-cast at the call site (emit_c's arg_fwd) and the reinterpreting
    # __mojo_gen_arg_d reader here.
    param_kinds = []
    for pname, pann in real_params:
        if _ann_is_bool(pann) or pname in _bool_caps:
            # A `bool` ANNOTATION spells kind 'b' here, overriding
            # `_ann_kind`'s 'i' for the same spelling: that mapping feeds
            # the shared `_static_env` yield kinds and the capture boxes,
            # where 'i' is the load-bearing answer (see `_INT_ANNS`), but
            # the parameter's own BODY local is this function's business
            # alone, and a `_Bool` local is what makes `print(param)`
            # render True/False. The yield slot still reads `env` above,
            # so `def g(x: bool): yield x` keeps its established slot.
            k = 'b'
        else:
            k = _ann_kind(pann)
            if k is None:
                v = env.get(pname)
                k = v if isinstance(v, str) else None
        param_kinds.append(k)
    prologue = []
    for i, (pname, _pann) in enumerate(real_params):
        if param_kinds[i] == 'd':
            prologue.append(N.VarDecl(name=_local_param_name(pname), type_ann='Float64',
                                      value=_call('__mojo_gen_arg_d',
                                                  [_c_ident(_CVAR),
                                                   N.IntLiteral(value=arg_base + i)])))
        elif param_kinds[i] == 'b':
            # The bool twin of the 'd' arm: without it the parameter reads
            # back from `__mojo_gen_arg` as a plain int64_t local (the
            # inferred type of that call), and every use that renders the
            # value -- `print(b)` above all -- prints 0/1 for a bool the
            # call site provably passed. `_Bool` converts the 0/1 word
            # losslessly, and promotes back to int in arithmetic exactly
            # as a Python bool does.
            prologue.append(N.VarDecl(name=_local_param_name(pname), type_ann='Bool',
                                      value=_call(ARG_SHIM,
                                                  [_c_ident(_CVAR),
                                                   N.IntLiteral(value=arg_base + i)])))
        else:
            prologue.append(N.VarDecl(name=_local_param_name(pname), type_ann=None,
                                      value=_call(ARG_SHIM, [_c_ident(_CVAR),
                                                             N.IntLiteral(value=arg_base + i)])))

    _attribute_to_def(prologue, fn)
    new_body = prologue + _rewrite_stmts([_deep_copy_stmt(s) for s in fn.body], _CVAR, kind, env)
    body_params = [(_CVAR, 'Int')]
    if has_self:
        body_params.append(('self', struct_name))
    body_fd = N.FunctionDef(
        name=body_name,
        params=body_params,
        return_type=None,
        body=new_body,
    )
    body_fd.is_generator = False
    body_fd.is_async = False
    body_fd = _mark_coro_body(body_fd)
    _mark_coro_param_elem_kinds(body_fd, real_params, env,
                                _CALLSITE_PARAM_CONTAINERS.get(_cm_as_str(fn.name), {}))
    _mark_coro_callable_param_fns(body_fd, fn)

    _lead = ([f'{struct_name} *'] if has_self else
             ['int64_t'] if is_classmethod else [])
    _real_ct = []
    for (_n, a), pk in zip(real_params, param_kinds):
        ct = _mojo_to_c_type(a)
        if gimple_ctypes.TypeLattice.is_word(ct) and pk == 'd':
            ct = 'double'          # unannotated param, kind from call sites
        if gimple_ctypes.TypeLattice.is_word(ct) and pk == 'b':
            ct = '_Bool'           # the 'b' twin of the arm above
        _real_ct.append(ct)
    c_params = _lead + _real_ct
    # Source parameter names, one per `c_params` slot in the same order (a
    # kind-method receiver placeholder first, then the real parameters). Read
    # by `cpp_core._cpp_generator_call_slot_pairs` to bind a delegated call's
    # keyword arguments to their slots BY NAME — appending them positionally
    # mis-slots `f(n - step, bump=bump, step=step)` as soon as the keywords
    # are not written in declaration order.
    _lead_pnames = []
    if _lead:
        _lead_pnames.append(_cm_as_str(fn.params[0][0]))
    for _pmn, _pma in real_params:
        _lead_pnames.append(_cm_as_str(_pmn))
    meta.append({
        'name': _cm_as_str(fn.name),
        'struct': struct_name,
        'is_method': is_method,
        'has_self': has_self,
        'is_classmethod': is_classmethod,
        'receiver': _rcv_kind,
        'base': base,
        'body_name': body_name,
        'params': c_params,
        'param_names': _lead_pnames,
        'star_slot': _star_slot(real_params, len(_lead)),
        'kwargs_slot': _kwargs_slot(real_params, len(_lead)),
        'nargs': len(real_params),
        # The SOURCE parameter names, in C-slot order (the receiver slot
        # first for a method, `*`/`**` names included). `c_params` above is
        # the same order with the names stripped, and the lowered body
        # (`__mgco_<g>_body`) carries only its `__c` handle, so this is the
        # one record of the names that survives the rewrite. The call site's
        # padding (`_emit_generator_start_call`) needs them to bind a
        # keyword argument to the slot of its own NAME instead of popping it
        # into the next free slot in sequence -- without them,
        # `tokenize(src, filename=filename)` against
        # `def tokenize(src, line=1, filename="")` packed the filename word
        # into the `line` slot and padded `filename` with its `""` default
        # (COMPILE_FAIL_Tools_cases_generator_analyzer-part3-part2, doc deleted with the fix,
        # the "class b" garbage line numbers: `line` WAS the filename
        # pointer, incremented once per newline, reading the bytes of
        # whatever static data sat next to that string).
        'param_names': [_cm_as_str(pn)
                        for pn, _pn_ann in (getattr(fn, 'params', None) or [])],
        # The ORIGINAL `FunctionDef`; see the identical entry in
        # `_lower_one_async_gen` for why the call site needs it.
        'func_node': fn,
        'value_ctype': _KIND_CTYPE[kind],
        'value_kind': kind,
        'tuple_slot_ctypes': _generator_tuple_slots(fn, env) if kind == 'tuple' else None,
        'tuple_slot_nested': _generator_nested_slots(fn, env) if kind == 'tuple' else None,
        'tuple_slot_elems': _generator_tuple_slot_elems(fn, env) if kind == 'tuple' else None,
        'defaults': list((getattr(fn, 'param_defaults', None) or {}).items()),
        # Parameters whose declared DEFAULT names one of this module's own
        # generators (`def walk_tree(root, *, walk=_walk_tree)`), as
        # `{param: generator name}`. Names, not apis: an api (`base` /
        # `value_ctype` / `tuple_slot_ctypes`) only exists once `register`
        # has run, and it is `register`'s own SECOND pass that turns these
        # into `{param: api}` on the body -- see `_lower_one`'s `prologue`
        # for why the info has to travel on the meta at all (the lowered
        # `__mgco_<g>_body` has MOVED every source parameter into a
        # `var p = __mojo_gen_arg(...)` local and so carries none of the
        # source's `param_defaults`).
        'callable_param_generators': _callable_param_generator_names(fn),
    })
    return body_fd


def _callable_param_generator_names(fn: N.FunctionDef) -> dict:
    """`{param: generator name}` for the parameters of `fn` whose declared
    default names one of THIS module's generators (`_GEN_DEFS`).

    A bare-name test only, which is all that is knowable at `lower()` time
    and all the ordinary path then needs: the generator is defined in the
    same module, so it is compiled into the same translation unit under the
    same `_generator_api` key, and the address
    `calls_shared._callable_value_symbol` emits for it is real. An IMPORTED
    module's generator is deliberately out of reach here -- see
    `_default_is_faithful_literal`'s docstring for why, which is the same
    reason a `mod.attr` default is not accepted as a kwonly eligibility
    gate."""
    _dflts = getattr(fn, 'param_defaults', None) or {}
    _out = {}
    for _pn, _pann in (getattr(fn, 'params', None) or []):
        _pn = _cm_as_str(_pn)
        if _pn.startswith('*'):
            continue
        _d = _dflts.get(_pn)
        if isinstance(_d, N.IdentExpr) and _cm_as_str(_d.name) in _GEN_DEFS:
            _out[_pn] = _cm_as_str(_d.name)
    return _out


def _callable_param_function_defaults(fn: N.FunctionDef) -> dict:
    """`{param: the top-level function its declared default names}` for the
    parameters of `fn`, EXCLUDING the ones `_callable_param_generator_names`
    already owns.

    The A3 rewrite moves every source parameter into a `var p =
    __mojo_gen_arg(...)` local, so the body the ordinary codegen emits
    carries no `param_defaults` — which is why the generator half of this
    fact has to be re-derived here and hung on the BODY function for
    `gen_func` to copy out. This is the ordinary-function half, and it needs
    the same treatment for the same reason: `def apply_to(items, _f=upper)`
    called inside a generator body got the homogenized `int64_t` box back
    from `mojo_fnptr_call_N` for a `char *`, and every consumer of it
    (`len`, a `for` loop, `print`) then had nothing to dispatch on — a shape
    fixed 2026-10-02.

    A bare name only, for the reason
    `calls_shared._callable_param_ret_types` gives: the answer is then the
    DEFINING function's own `func_return_types` entry, read in the second
    pass below (after every function in the module is registered), so a
    callee declared LATER than the consumer still resolves.
    """
    _dflts = getattr(fn, 'param_defaults', None) or {}
    _gens = _callable_param_generator_names(fn)
    _out = {}
    for _pn, _pann in (getattr(fn, 'params', None) or []):
        _pn = _cm_as_str(_pn)
        if _pn.startswith('*') or _pn in _gens:
            continue
        _d = _dflts.get(_pn)
        if isinstance(_d, N.IdentExpr):
            _out[_pn] = _cm_as_str(_d.name)
    return _out


def _deep_copy_stmt(node):
    """A structural clone of an AST subtree, so the coroutine rewrites do not
    mutate the original (the same FunctionDef object can be walked again
    elsewhere).

    Every dataclass node is copied (`copy.copy`) and every list reachable
    through its fields is rebuilt with its elements cloned; anything else --
    a string, a number, None -- is
    immutable and shared (a tuple is rebuilt only so the nodes inside an
    `elifs` pair are cloned too). That is what `copy.deepcopy` gave for an AST, and
    it is spelled out rather than delegated because the compiled compiler
    has no generic deep copy: `copy.deepcopy(node)` lowered to the module
    marker, so the stage2 binary built every stack-switch generator body
    out of None statements (`/* TODO: <type> */`) and every genexp it
    compiled came out empty."""
    if isinstance(node, tuple):
        # Tested BEFORE `list`: the compiled value model spells a tuple as a
        # marked list, and an `elifs` / `kwargs` entry has to come back a
        # tuple (with its nodes cloned) for every `isinstance(e, tuple)`
        # reader downstream.
        items: list = []
        for item in node:
            items.append(_deep_copy_stmt(item))
        return tuple(items)
    if isinstance(node, list):
        out: list = []
        for item in node:
            out.append(_deep_copy_stmt(item))
        return out
    if not dataclasses.is_dataclass(node):
        return node
    import copy
    new = copy.copy(node)
    for f in dataclasses.fields(node):
        v = getattr(node, f.name)
        if isinstance(v, (list, tuple)) or dataclasses.is_dataclass(v):
            setattr(new, f.name, _deep_copy_stmt(v))
    return new


# ── registration + C emission ─────────────────────────────────────────

_C_TRAMPOLINE_TMPL = """
/* --- stack-switch coroutine trampolines for generator {name!r} --- */
extern int64_t {new_fn} ({new_params});
extern void    __mojo_gen_set_kind (int64_t, int64_t);
extern void    __mojo_gen_dyn_register (int64_t, int64_t);
extern int64_t __mojo_gen_resume (int64_t, int64_t);
extern int64_t __mojo_gen_value (int64_t);
extern void    __mojo_gen_destroy (int64_t);
extern void    __mojo_gen_resume_once (int64_t);
extern void    {body_name} (int64_t{body_extra});
/* value_kind={value_kind} */

MojoGenerator *{base}_start ({start_params}) {{
  int64_t __g = {new_fn} ((int64_t)(&{body_name}){arg_fwd});
  __mojo_gen_set_kind (__g, '{kind_char}');
  __mojo_gen_dyn_register (__g, '{kind_char}');
  return (MojoGenerator *)__g;
}}
_Bool {base}_resume (MojoGenerator *__g) {{
  return (_Bool)__mojo_gen_resume ((int64_t)__g, {resume_word});
}}
{value_ctype} {base}_value (MojoGenerator *__g) {{
  return {value_unbox};
}}
void {base}_destroy (MojoGenerator *__g) {{
  __mojo_gen_destroy ((int64_t)__g);
}}
{last_yield_fn}
"""

_LAST_YIELD_TMPL = """extern int64_t __mojo_gen_last_yield_was_wd (int64_t);
_Bool {base}_last_yield_was_wd (MojoGenerator *__g) {{
  return (_Bool)__mojo_gen_last_yield_was_wd ((int64_t)__g);
}}
"""


def emit_c(meta_entry: dict) -> str:
    n = meta_entry['nargs']
    params = meta_entry['params']            # includes leading 'Struct *' for a method
    # `has_self` (a real `{Struct} *` receiver) selects the method
    # trampoline shape; a @classmethod generator has NO such receiver
    # (its leading int64_t `cls` slot is just an ordinary ignored arg),
    # so it uses the plain free-function `__mojo_gen_new_{n}` path.
    # Not `get('has_self', get('is_method'))`: self-built, a stored False
    # reads as a missing key and a static method took the method trampoline.
    if 'has_self' in meta_entry:
        is_method = meta_entry['has_self']
    else:
        is_method = meta_entry.get('is_method')
    kind = meta_entry.get('value_kind', 'i')
    vct = _KIND_CTYPE[kind]
    nslots = len(params)                     # start-fn arg count (self + real args)
    start_params = ', '.join(f'{ct} __a{i}' for i, ct in enumerate(params)) or 'void'
    # A `double` arg slot is stashed as its raw 64 bits (reader side is
    # __mojo_gen_arg_d); every other slot is an int64_t / pointer that a
    # plain cast carries losslessly.
    def _fwd(i):
        if gimple_ctypes.TypeLattice.is_double(params[i].strip()):
            return (f', ({{ int64_t __t{i}; double __s{i} = __a{i}; '
                    f'__builtin_memcpy(&__t{i}, &__s{i}, sizeof __t{i}); __t{i}; }})')
        return f', (int64_t)__a{i}'
    # Explicit accumulation loop, NOT `''.join(_fwd(i) for i in
    # range(nslots))` — a list of string pieces joined via a genexpr is
    # the established self-hosted trap.
    arg_fwd = ''
    for _fi in range(nslots):
        arg_fwd += _fwd(_fi)
    new_params = ', '.join(['int64_t'] + ['int64_t'] * nslots)
    new_fn = (f'__mojo_gen_new_m{nslots - 1}' if is_method
              else f'__mojo_gen_new_{nslots}')
    if kind in ('p', 'b'):
        # 'b' re-narrows the int64_t channel to `_Bool`; 'p' re-widens it
        # back to `char *`. Both are plain casts on the SAME int64_t slot --
        # no new runtime shim, and symmetric with `_yield_shim` sending a
        # bool as its own lossless 0/1.
        value_unbox = f'({vct})__mojo_gen_value ((int64_t)__g)'
    elif kind == 'dict':
        # The dict's pointer word, re-typed exactly as `vct` (`MojoDict *`).
        value_unbox = '(MojoDict *)__mojo_gen_value ((int64_t)__g)'
    elif kind == 'list':
        # A bare list yield: the pointer word re-typed `MojoList *`, the
        # dict arm's twin above (and the tuple arm's, below).
        value_unbox = '(MojoList *)__mojo_gen_value ((int64_t)__g)'
    elif kind == 'tuple':
        # DESIGN.html R3 exception, NOT routed through gen._coerce_to_type:
        # this whole function builds a raw C-source TEMPLATE STRING with no
        # `gen` in scope at all (it emits static trampoline C, not
        # per-call-site codegen) - `kind` is the generator's OWN declared
        # yield-value kind (proven statically per-generator, same as the
        # `kind == 'p'` branch just above using `vct` the same way), not a
        # runtime guess, so this cast is safe; it just has no chokepoint to
        # route through structurally.
        value_unbox = '(MojoList *)__mojo_gen_value ((int64_t)__g)'
    elif kind == 'd':
        value_unbox = ('({ double __d; long long __b = __mojo_gen_value ((int64_t)__g); '
                       '__builtin_memcpy(&__d, &__b, sizeof __d); __d; })')
    else:
        value_unbox = '__mojo_gen_value ((int64_t)__g)'
    body_extra = f', {meta_entry["struct"]} *' if is_method else ''
    last_yield_fn = (_LAST_YIELD_TMPL.format(base=meta_entry['base'])
                     if meta_entry.get('is_async_gen') else '')
    # The word a plain resume (`<base>_resume`, which `next(g)` calls) hands
    # the generator as the value of its suspended `x = yield`. Python sends None,
    # so an int-valued generator (kind 'i' or 'w', both int64_t) gets the
    # shared None box, which `x = yield` binds as a tagged word and every
    # consumer renders as None (see emit_infra's tagged_recv_name). The other
    # kinds keep 0: their receive slot is a pointer / double / bool, to which a
    # box word would be a wild value.
    resume_word = 'mojo_box_none ()'
    # The registry kind recorded on every handle this trampoline mints
    # (see __mojo_gen_set_kind in fire_coro_gen.c): the async-generator
    # marker 'g' when this unit is one, else the first char of its
    # statically-known value kind. The await-through-value helper
    # refuses every kind but 'i' loudly, so a multi-char kind ('dict',
    # 'tuple') only needs to differ from 'i' here.
    kind_char = 'g' if meta_entry.get('is_async_gen') else kind[:1]
    _out = _C_TRAMPOLINE_TMPL.format(
        name=meta_entry['name'], base=meta_entry['base'], last_yield_fn=last_yield_fn,
        body_name=meta_entry['body_name'], new_fn=new_fn, value_kind=kind,
        kind_char=kind_char,
        value_ctype=vct, value_unbox=value_unbox, body_extra=body_extra,
        resume_word=resume_word,
        start_params=start_params, arg_fwd=arg_fwd, new_params=new_params,
    )
    # Capturing nested def used AS A VALUE (`return inner`): the bare
    # `<base>_start` takes trailing box handles no call through the
    # value can supply, so emit the closure constructor the value
    # materialization (`calls_shared._callable_value_symbol`) calls:
    # an env struct of int64 box handles + a trampoline with the
    # bound-method shape `(env, own...)` forwarding to `_start`, and
    # `{base}_make_closure(caps...)` building the bound method (or
    # the MojoVarargFn wrap for a variadic own signature, mirroring
    # the C++ backend's make_closure). Capture-free units emit
    # nothing here -- their `_start` address IS the value.
    _caps = meta_entry.get('captures') or []
    if _caps and len(params) >= len(_caps):
        _base = meta_entry['base']
        _own_cts = params[:len(params) - len(_caps)]
        _own_sig = ', '.join([f'{ct} __a{_i}' for _i, ct in enumerate(_own_cts)])
        _tramp_sig = 'void *_env' + (f', {_own_sig}' if _own_sig else '')
        _fwd_parts = [f'__a{_i}' for _i in range(len(_own_cts))]
        for _ci in range(len(_caps)):
            _fwd_parts.append(f'_e->__cf{_ci}')
        _env_fields = '\n'.join(f'    int64_t __cf{_ci};' for _ci in range(len(_caps)))
        _cap_sig = ', '.join(f'int64_t __c{_ci}' for _ci in range(len(_caps)))
        _cap_assign = '\n'.join(
            f'  _e->__cf{_ci} = __c{_ci};' for _ci in range(len(_caps)))
        _own_names = list(meta_entry.get('param_names') or [])[:len(_own_cts)]
        from mojo.middle.calls_shared import _variadic_param_shape
        _nf, _vkind = _variadic_param_shape(_own_names)
        if _vkind >= 0 and _nf <= 4:
            _mk_ret = (f'mojo_vararg_fn_new ((void *){_base}_tramp, '
                       f'(void *)_e, {_nf}, {_vkind}, 1)')
        else:
            _mk_ret = (f'mojo_bound_method_new ((void *){_base}_tramp, '
                       f'(void *)_e)')
        _out += (
            f'\ntypedef struct {_base}_closure_env {{\n{_env_fields}\n}} {_base}_closure_env;\n'
            f'static MojoGenerator *{_base}_tramp ({_tramp_sig}) {{\n'
            f'  {_base}_closure_env *_e = ({_base}_closure_env *)_env;\n'
            f'  return {_base}_start ({", ".join(_fwd_parts)});\n'
            f'}}\n'
            f'void *{_base}_make_closure ({_cap_sig}) {{\n'
            f'  {_base}_closure_env *_e = ({_base}_closure_env *)calloc (1, sizeof ({_base}_closure_env));\n'
            f'{_cap_assign}\n'
            f'  return {_mk_ret};\n'
            f'}}\n'
        )
    return _out


def register_abi_externs(gen) -> None:
    """Register the A3 tuple-box / tagged-reader ABI externs on `gen`.

    Split out of `register` and called UNCONDITIONALLY (see
    gimple_codegen.gimple_gen_coro.register_abi_externs): a call to
    `mojo_tagged_str`/`__mojo_tuple_box_tag_K` can appear in a module that
    defines no generator of its own (e.g. the compiled-consumer path, or a
    plain `.mojo` snippet calling the readers directly), so gating this on
    `_coro_meta` left the name out of `func_return_types` and the extern
    pass emitted a variadic `int64_t mojo_tagged_str (...)` "unavailable in
    compiled mode" STUB — every tagged read then returned 0 at runtime."""
    for _k in range(2, 9):
        gen.func_param_types.setdefault(f'__mojo_tuple_box_{_k}', ['int64_t'] * _k)
        gen.func_return_types.setdefault(f'__mojo_tuple_box_{_k}', 'int64_t')
    for _k in range(1, 9):
        gen.func_param_types.setdefault(f'__mojo_tuple_box_tag_{_k}', ['int64_t'] * (2 * _k))
        gen.func_return_types.setdefault(f'__mojo_tuple_box_tag_{_k}', 'int64_t')
    gen.func_param_types.setdefault('mojo_double_bits', ['double'])
    gen.func_return_types.setdefault('mojo_double_bits', 'int64_t')
    gen.func_param_types.setdefault('mojo_tagged_tuple_unbox', ['int64_t'])
    gen.func_return_types.setdefault('mojo_tagged_tuple_unbox', 'int64_t')
    gen.func_param_types.setdefault('mojo_tagged_int', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('mojo_tagged_int', 'int64_t')
    gen.func_param_types.setdefault('mojo_tagged_word_dyn', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('mojo_tagged_word_dyn', 'int64_t')
    gen.func_param_types.setdefault('mojo_tagged_tag_dyn', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('mojo_tagged_tag_dyn', 'int64_t')
    gen.func_param_types.setdefault('mojo_tagged_str', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('mojo_tagged_str', 'char *')
    gen.func_param_types.setdefault('mojo_tagged_list', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('mojo_tagged_list', 'int64_t')
    gen.func_param_types.setdefault('mojo_tagged_double', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('mojo_tagged_double', 'double')
def register_async_shims(gen) -> None:
    """Register the await/asyncio.run bridge shim names on `gen`,
    unconditionally and before any meta-dependent registration.

    Split out of `register` for the same reason `register_abi_externs`
    was (see its docstring): a call to asyncio.run(<imported async fn>())
    can appear in a module whose own async defs were all lowered by a
    non-meta path (or that has none of its own), so gating these names
    on `meta` containing an is_async entry left them out of
    `gen.func_return_types`, the unknown-name path in emit_stmts.py
    stubbed them with weak "unavailable in compiled mode" definitions,
    and a weak definition wins at static link -- the program printed
    the stub message instead of running the coroutine. `register`
    still calls this (setdefault makes the double registration a
    no-op), because its meta path additionally needs the names before
    the Awaitable-protocol registrations that follow.
    """
    gen._async_run_shims = True
    # await/asyncio.run shims -- registered unconditionally (cheap; a call
    # to asyncio.run(<imported async fn>()) can appear in a module with no
    # async def of its own, so gating this on `meta` containing an
    # is_async entry would miss it).
    gen.func_param_types.setdefault('__mojo_async_await_sleep', ['int64_t', 'double'])
    gen.func_return_types.setdefault('__mojo_async_await_sleep', 'void')
    gen.func_param_types.setdefault('__mojo_async_await_sock_recv', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_async_await_sock_recv', 'int64_t')
    gen.func_param_types.setdefault('__mojo_gen_retval', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_retval', 'int64_t')
    # The typed async result channel (see _ASYNC_SETRET_SHIM / _ASYNC_BITS_SHIM):
    # the setters take the value as its own C type, and the bit-casts hand the
    # raw int64_t slot back as that type, so the awaiting local is typed by it.
    gen.func_param_types.setdefault('__mojo_gen_set_return_d', ['int64_t', 'double'])
    gen.func_return_types.setdefault('__mojo_gen_set_return_d', 'void')
    gen.func_param_types.setdefault('__mojo_gen_set_return_p', ['int64_t', 'char *'])
    gen.func_return_types.setdefault('__mojo_gen_set_return_p', 'void')
    gen.func_param_types.setdefault('__mojo_bits_d', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_bits_d', 'double')
    gen.func_param_types.setdefault('__mojo_bits_b', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_bits_b', '_Bool')
    gen.func_param_types.setdefault('__mojo_bits_p', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_bits_p', 'char *')
    gen.func_param_types.setdefault('__mojo_gen_resume', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_resume', 'int64_t')
    gen.func_param_types.setdefault('__mojo_gen_value', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_value', 'int64_t')
    # The `x = yield <double>` send-value unbox (see _rewrite_expr's kind
    # == 'd' case): one int64_t slot in, a double out — declared so the
    # ordinary body lowering types both the call and the local bound to it
    # as `double` rather than the int64_t default.
    gen.func_param_types.setdefault('__mojo_gen_send_d', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_send_d', 'double')
    gen.func_param_types.setdefault(
        '__mojo_gen_throw', ['int64_t', 'int64_t', 'int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_throw', 'int64_t')
    gen.func_param_types.setdefault('__mojo_gen_close', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_close', 'int64_t')
    gen.func_param_types.setdefault('__mojo_gen_stop_value', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_stop_value', 'void')
    gen.func_param_types.setdefault('__mojo_gen_frame', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_frame', 'int64_t')
    gen.func_param_types.setdefault('__mojo_gen_destroy', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_destroy', 'void')
    # "Detached async" (CODEGEN_coro_detached_async_take_handle)
    # -- the resume_fn half of the `_coro_resume_fn`/`_coro_destroy_fn`
    # pair BUILTIN_VALUE_MAP substitutes this for under MOJO_CORO=
    # stackswitch (gimple_codegen.GimpleGen.__init__); `__mojo_gen_destroy`
    # above already has the exact destroy_fn shape needed as-is.
    gen.func_param_types.setdefault('__mojo_gen_resume_once', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_resume_once', 'void')
    # Nested-async mutable closure capture (bugs/hard/CODEGEN_coro_nested_
    # async_closure_capture.md) -- v0 int-literal-local heap box, see
    # _nested_async_capture_plan's own docstring.
    gen.func_param_types.setdefault('mojo_box_from_double', ['double'])
    gen.func_return_types.setdefault('mojo_box_from_double', 'int64_t')
    gen.func_param_types.setdefault('mojo_box_from_bool', ['int64_t'])
    gen.func_return_types.setdefault('mojo_box_from_bool', 'int64_t')
    gen.func_param_types.setdefault('mojo_box_from_str', ['char *'])
    gen.func_return_types.setdefault('mojo_box_from_str', 'int64_t')
    gen.func_param_types.setdefault('mojo_box_none', [])
    gen.func_return_types.setdefault('mojo_box_none', 'int64_t')
    gen.func_param_types.setdefault(_BOX_NEW, ['int64_t'])
    gen.func_return_types.setdefault(_BOX_NEW, 'int64_t')
    gen.func_param_types.setdefault(_BOX_GET, ['int64_t'])
    gen.func_return_types.setdefault(_BOX_GET, 'int64_t')
    gen.func_param_types.setdefault(_BOX_SET, ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault(_BOX_SET, 'void')
    # Increment C: typed capture-box shims (float / string cell).
    gen.func_param_types.setdefault('__mojo_box_new_d', ['double'])
    gen.func_return_types.setdefault('__mojo_box_new_d', 'int64_t')
    gen.func_param_types.setdefault('__mojo_box_get_d', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_box_get_d', 'double')
    gen.func_param_types.setdefault('__mojo_box_set_d', ['int64_t', 'double'])
    gen.func_return_types.setdefault('__mojo_box_set_d', 'void')
    gen.func_param_types.setdefault('__mojo_box_new_p', ['char *'])
    gen.func_return_types.setdefault('__mojo_box_new_p', 'int64_t')
    gen.func_param_types.setdefault('__mojo_box_get_p', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_box_get_p', 'char *')
    gen.func_param_types.setdefault('__mojo_box_set_p', ['int64_t', 'char *'])
    gen.func_return_types.setdefault('__mojo_box_set_p', 'void')
    gen.func_param_types.setdefault('__mojo_gen_last_yield_was_wd', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_last_yield_was_wd', 'int64_t')
    gen.func_param_types.setdefault('__mojo_gen_yield_tagged', ['int64_t', 'int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_yield_tagged', 'int64_t')
    gen.func_param_types.setdefault('__mojo_async_run_gen', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_async_run_gen', 'void')
    # Await-through-value (fire_async_runtime.cpp): call a callable VALUE
    # through mojo_dyn_call and drive the handle it returns, on the
    # caller's wait-descriptor channel `cvar`. Registered unconditionally
    # like its siblings so a body using it never falls to a stub extern.
    gen.func_param_types.setdefault(
        '__mojo_async_run_dyn_value', ['int64_t', 'int64_t', 'MojoList *', 'MojoDict *'])
    gen.func_return_types.setdefault('__mojo_async_run_dyn_value', 'int64_t')
    # The predicate half of the same registry (`asyncio.iscoroutine` /
    # `isawaitable`). Registering it here is what stops the call lowering from
    # emitting the generic "unavailable in compiled mode" weak stub, whose
    # `(...)` signature then conflicts with the real definition in
    # fire_coro_gen.c — a hard gcc error, not a silent wrong answer.
    gen.func_param_types.setdefault('__mojo_async_iscoroutine', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_async_iscoroutine', '_Bool')
    # Eager task scheduling (“COMPILE_FAIL: asyncio/queues.py” gap 3).
    gen.func_param_types.setdefault('__mojo_async_task_schedule', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_async_task_schedule', 'void')
    gen.func_param_types.setdefault('__mojo_async_await_task', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_async_await_task', 'int64_t')


def register(gen, meta: list) -> None:
    """Populate gen so the ordinary generator-call / for / next consumers
    treat each lowered generator exactly like a cpp-path one."""
    # The native-Future-class bridge (_rewrite_native_future_refs) drops the
    # user's `Future` StructDef wholesale, so a module that ONLY defines
    # such a class produces no coro `meta` -- but its ordinary (sync)
    # module-level functions still call `.cancel()` / `.set_exception()` /
    # `.add_done_callback()` etc. on the bare int64_t handle and need the
    # __mojo_future_* shim externs declared + the sync hooks armed.
    if _NATIVE_FUTURE_CLASSES:
        gen._native_future_bridge = True
    if not meta and not _NATIVE_FUTURE_CLASSES:
        return
    units = getattr(gen, '_stackswitch_coro_c_units', None)
    if units is None:
        units = gen._stackswitch_coro_c_units = []
    # Declared param types for the body-called shims so _emit_call coerces a
    # char*/pointer/double yield value to the int64_t the shim takes,
    # instead of emitting a raw "makes integer from pointer" call.
    gen.func_param_types.setdefault('__mojo_coro_yield_i', ['int64_t', 'int64_t'])
    gen.func_param_types.setdefault('__mojo_coro_yield_p', ['int64_t', 'int64_t'])
    gen.func_param_types.setdefault('__mojo_coro_yield_d', ['int64_t', 'double'])
    gen.func_param_types.setdefault('__mojo_gen_arg', ['int64_t', 'int64_t'])
    gen.func_param_types.setdefault('__mojo_gen_arg_d', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_gen_arg_d', 'double')
    gen.func_param_types.setdefault('__mojo_gen_set_return', ['int64_t', 'int64_t'])
    register_abi_externs(gen)
    register_async_shims(gen)
    # Awaitable protocol: Future/Event handles (runtime/mojo_coro_gen.c).
    gen.func_param_types.setdefault('__mojo_future_new', [])
    gen.func_return_types.setdefault('__mojo_future_new', 'int64_t')
    gen.func_param_types.setdefault('__mojo_future_done', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_future_done', 'int64_t')
    gen.func_param_types.setdefault('__mojo_future_result', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_future_result', 'int64_t')
    gen.func_param_types.setdefault('__mojo_future_set_result', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_future_set_result', 'void')
    gen.func_param_types.setdefault('__mojo_future_set_exception', ['int64_t', 'int64_t', 'char *'])
    gen.func_return_types.setdefault('__mojo_future_set_exception', 'void')
    gen.func_param_types.setdefault('__mojo_future_exception', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_future_exception', 'int64_t')
    gen.func_param_types.setdefault('__mojo_future_cancel', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_future_cancel', 'int64_t')
    gen.func_param_types.setdefault('__mojo_future_cancelled', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_future_cancelled', 'int64_t')
    gen.func_param_types.setdefault('__mojo_future_set_running_or_notify_cancel', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_future_set_running_or_notify_cancel', 'int64_t')
    gen.func_param_types.setdefault('__mojo_future_add_done_callback', ['int64_t', 'int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_future_add_done_callback', 'void')
    gen.func_param_types.setdefault('__mojo_future_remove_done_callback', ['int64_t', 'int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_future_remove_done_callback', 'int64_t')
    gen.func_param_types.setdefault('__mojo_async_await_future', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_async_await_future', 'int64_t')
    gen.func_param_types.setdefault('__mojo_async_await_held', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_async_await_held', 'int64_t')
    gen.func_param_types.setdefault('__mojo_event_new', [])
    gen.func_return_types.setdefault('__mojo_event_new', 'int64_t')
    gen.func_param_types.setdefault('__mojo_event_set', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_event_set', 'void')
    gen.func_param_types.setdefault('__mojo_event_is_set', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_event_is_set', 'int64_t')
    gen.func_param_types.setdefault('__mojo_event_clear', ['int64_t'])
    gen.func_return_types.setdefault('__mojo_event_clear', 'void')
    gen.func_param_types.setdefault('__mojo_async_await_event_wait', ['int64_t', 'int64_t'])
    gen.func_return_types.setdefault('__mojo_async_await_event_wait', 'int64_t')
    for m in meta:
        api = {
            'base': m['base'],
            'value_ctype': m['value_ctype'],
            # Source parameter names, one per `params` slot (see
            # `_lower_one`'s meta key). Consumed by the cpp coroutine body
            # emitter's shared argument-to-slot binder so a delegated call's
            # keywords land in their own slots.
            'param_names': m.get('param_names') or [],
            # a TAGGED-word generator: the consumer binds the value as a boxed
            # word (`gen._boxed_vals`, rendered by `mojo_repr_boxed`)
            'mixed_slots': m.get('value_kind') == 'w',
            'params': m['params'],
            # Which SOURCE parameter, if any, is the receiver slot the
            # caller must fill: 'self' for an instance method, 'cls' for a
            # @classmethod (whose receiver is this codegen's opaque
            # `int64_t` class placeholder, passed positionally and never
            # dereferenced), '' for a @staticmethod, which has none. The
            # registered `params` are bare ctype strings with the names
            # stripped, so a consumer cannot recover this from them --
            # and GimpleGen._cpp_yield_from's `yield from cls.<gen>(...)`
            # branch needs it to get the call arity right.
            'receiver': m['receiver'],
            # C-signature slot of the `*args` parameter (None if none): the
            # call site packs the positional arguments from there on into one
            # MojoList * -- see _star_slot.
            'star_slot': m.get('star_slot'),
            'kwargs_slot': m.get('kwargs_slot'),
            # Enclosing-scope captures threaded as trailing hidden
            # parameters (nested hoists only; recorded at the hoist
            # sites). The value-materialization arm in calls_shared
            # reads it to hand out the bare `_start` address ONLY for
            # capture-free nested defs -- a capturing one's bare
            # `_start` cannot be called through a value, because no
            # trampoline supplies the trailing box handles.
            'captures': m.get('captures') or [],
            'tuple_slot_ctypes': m.get('tuple_slot_ctypes'),
            'tuple_slot_nested': m.get('tuple_slot_nested'),
            'tuple_slot_elems': m.get('tuple_slot_elems'),
            'has_return_value': True,
            'is_async_gen': m.get('is_async_gen', False),
            # Whether this coroutine's body can EVER put a wait-descriptor
            # on its yield channel (see `_compute_no_wd_forward`). An
            # ordinary (never-suspended) function driving `async for x in
            # gen():` has no channel of its own to forward one into, so it
            # may only drive a generator this says is clean; anything else
            # has to be refused rather than binding the descriptor as the
            # loop variable, which is a silent garbage value.
            'no_wd_forward': m.get('no_wd_forward', False),
        }
        # The ORIGINAL `FunctionDef` of this generator (see the meta entries
        # in `_lower_one`): the body was replaced by `__mgco_<g>_body`, so
        # this is the only record of the source parameters' own evidence.
        # Read by `emit_calls._box_generator_start_args`, which boxes the
        # construction's arguments exactly as an ordinary call's are.
        if m.get('func_node') is not None:
            api['func_node'] = m['func_node']
        if m.get('defaults'):
            api['defaults'] = m['defaults']
            # `_emit_generator_start_call` (gimple_gen_calls.py) pads a
            # caller's missing trailing args from `gen._func_param_defaults
            # [f"{base}_start"]`, exactly like the cpp path's own
            # `_register_free_generator` populates for a cpp-lowered
            # generator (gimple_module_gen.py) -- this stackswitch path
            # only ever set `api['defaults']` (consulted nowhere) and
            # never this key, so a generator called with fewer args than
            # declared (`def prod(n, step=10): ...` called as `prod(3)`)
            # padded the missing slot with a typed zero instead of the
            # real default, silently miscompiling every such call.
            gen._func_param_defaults[f"{m['base']}_start"] = m['defaults']
        if m.get('param_names'):
            # The padding's name-based keyword binding (`_emit_generator_
            # start_call`'s `_gen_pnames` fallback) reads THIS off the api,
            # because the module-level `_func_param_names` table is keyed by
            # the function name as it was when the gen_module pass ran --
            # `__mgco_<g>_body` for a lowered generator, whose params are
            # just `__c` -- so the ORIGINAL name is never in that table.
            api['param_names'] = list(m['param_names'])
        if m.get('is_method'):
            gen._generator_method_api[(m['struct'], m['name'])] = api
            gen._supported_generator_methods[(m['struct'], m['name'])] = None
        elif m.get('nested'):
            # A local `@parameter async def` (create_task's wrapper idiom):
            # every reference is rewritten directly to its qualified
            # `{base}_start` name by gimple_gen_coro's own local_map (two
            # different enclosing functions may reuse the same bare name),
            # so this must NOT be keyed by the bare name in the shared
            # _generator_api namespace -- keyed by the qualified base
            # instead, solely so gen_module's extern-decl preamble block
            # (which just iterates _generator_api.values()) still declares
            # these trampolines. There is no top-level def with this bare
            # name to skip emitting, so _supported_generators is untouched.
            gen._generator_api[m['base']] = api
            # A variadic nested def handed out AS A VALUE goes through
            # the MojoVarargFn wrap in _callable_value_symbol, keyed by
            # the `_start` target -- register its shape under that key
            # (own params only: trailing capture handles are not part
            # of the caller's arity). Capture-free variadic only: a
            # capturing variadic's value word comes from
            # `{base}_make_closure` (emit_c), which wraps itself.
            if (m.get('star_slot') is not None
                    or m.get('kwargs_slot') is not None) \
                    and not (m.get('captures') or []):
                from mojo.middle.calls_shared import _variadic_param_shape
                _own_names = list(m.get('param_names') or [])
                _snf, _skind = _variadic_param_shape(_own_names)
                if _skind >= 0 and _snf <= 4:
                    _vs = getattr(gen, '_variadic_func_shape', None)
                    if _vs is None:
                        _vs = gen._variadic_func_shape = {}
                    _vs[f"{m['base']}_start"] = (_snf, _skind)
        else:
            gen._generator_api[m['name']] = api
            # skip ordinary emission for the bare name + emit the extern block
            gen._supported_generators[m['name']] = None
        # the body must keep its exact name (the trampoline calls it) --
        # opt it out of overload-suffix mangling
        gen._extra_no_mangle.add(m['body_name'])
        gen.func_param_types[f"{m['base']}_start"] = m['params']
        gen.func_return_types[f"{m['base']}_start"] = 'MojoGenerator *'
        gen.func_return_types[f"{m['base']}_resume"] = '_Bool'
        gen.func_return_types[f"{m['base']}_value"] = m['value_ctype']
        gen.func_return_types[f"{m['base']}_destroy"] = 'void'
        if m.get('is_async_gen'):
            gen.func_return_types[f"{m['base']}_last_yield_was_wd"] = '_Bool'
            gen.func_param_types[f"{m['base']}_last_yield_was_wd"] = ['MojoGenerator *']
            gen.func_param_types.setdefault('__mojo_gen_yield_tagged', ['int64_t', 'int64_t', 'int64_t'])
            gen.func_return_types.setdefault('__mojo_gen_yield_tagged', 'int64_t')
            gen.func_param_types.setdefault('__mojo_gen_last_yield_was_wd', ['int64_t'])
            gen.func_return_types.setdefault('__mojo_gen_last_yield_was_wd', 'int64_t')
        units.append(emit_c(m))
    # SECOND pass, after EVERY generator above is registered: turn each
    # body's `callable_param_generators` (`{param: generator name}`, see
    # `_callable_param_generator_names`) into `{param: api}` and hang it on
    # the BODY function, which is the FunctionDef the ordinary codegen
    # actually emits. `gen_func` copies it into the per-function
    # `_callable_param_gen_api` map `_lower_fnptr_call_value` reads, so a
    # call through `def walk_tree(root, *, walk=_walk_tree)`'s `walk` is
    # driven as the generator it defaults to instead of falling into the
    # `mojo_unsupported_iter` zero-iteration stub. It has to be a separate
    # pass because `_lower_one` runs in `lower()`, before any api exists,
    # and because the callee may be declared LATER in the module than the
    # consumer.
    for m in meta:
        _cpg = m.get('callable_param_generators') or {}
        _by_param = {}
        for _pn, _gn in _cpg.items():
            _api = gen._generator_api.get(_gn)
            if _api is None:
                _api = (getattr(gen, '_async_gen_api', None) or {}).get(_gn)
            if _api is None:
                _api = (getattr(gen, '_async_api', None) or {}).get(_gn)
            if _api is None:
                for _aname in ('_generator_var_api', '_cpp_generator_var_api'):
                    _api = (getattr(gen, _aname, None) or {}).get(_gn)
                    if _api is not None:
                        break
            if _api is not None:
                _by_param[_pn] = _api
        if _by_param:
            gen._coro_body_callable_param_apis[m['body_name']] = _by_param

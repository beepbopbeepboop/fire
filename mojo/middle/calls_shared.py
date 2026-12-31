"""Shared middle-end extracted from gimple_gen_calls.py.

These helpers perform AST analysis / name+type resolution with no
C/GIMPLE emission. The original module keeps the emission paths and
imports this module for the shared pieces.
"""
from __future__ import annotations

from __future__ import annotations
import os
import re
from fire_compiler import IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral, EllipsisLiteral, NoneLiteral, IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr, SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr, ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension, VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt, ReturnStmt, RaiseStmt, BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt, ImportStmt, FromImportStmt, IfStmt, WhileStmt, ForStmt, FunctionDef, TryStmt, WithStmt, ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt, GlobalStmt, NonlocalStmt, DelStmt, MatchStmt, StructDef, TraitDef, YieldExpr, YieldFromExpr, AwaitExpr, _as_str, _as_dict, _sms_key, conv_is_read_only, _float_c_literal
import regex_compile
import mlir
from mojo.middle.types import *  # noqa: F401,F403
from mojo.middle.exprtypes import *  # noqa: F401,F403
from mojo.middle.solvers import *  # noqa: F401,F403
# NO module-level `import gimple_codegen` here: nothing in this file reads
# anything from it. The edge middle-tier -> `gimple_codegen` (which imports the
# whole `mojo/backend_gimple/*` tier at its own top level, gimple_codegen.py:738)
# -> that tier reading THIS module back at ITS top level is an import CYCLE, and
# only `test_suite.py`'s declared exemption list was hiding it — a process
# entering through a middle module met a half-built module and an ImportError
# about a name in it, a long way from the edge that closed the loop. A middle
# module that does need something from `gimple_codegen` imports it at its USE
# SITE, the shape `mojo/backend_gimple/module_gen.py:6727` already uses for
# `mojo/middle/infra_infer.py`. The rule in full, and why a function-local
# `import X` survives where `from X import NAME` cannot, is in
# `mojo/middle/methods_shared.py`'s header comment.
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _elem_name
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
# The one answer to "`<alias>.<member>` as a function value" (see its
# docstring): keyed by the module-qualified C symbol, never by the bare member
# name, so the VALUE form this file answers cannot be shadowed by an importer's
# same-named class or def.
# Module-attribute import, not `from ... import register_module_member_value`:
# funcs_shared imports cross_module at its top, and cross_module imports THIS
# module at its top, so entering through funcs_shared closes a cycle back to
# here. `import X` binds a half-initialised module object and resolves its
# members at the call site; `from X import NAME` resolves eagerly and fails
# with "cannot import name ... partially initialized module". The same rule as
# `methods_shared.py`'s header (commit 3b186b751 made this a top-level from-import).
import mojo.middle.funcs_shared as _funcs_shared
# The static `*` spread expansion lives in a leaf module (see its header for
# why it cannot live here); re-imported so this module's public name is kept.
from mojo.middle.spread_shared import expand_static_star_call_args  # noqa: F401

def _ident_call_name(gen, func_node) -> str:
    """`func_node.name` for a call whose callee is an IdentExpr, forced to
    `char *` by the return annotation. `CallExpr.func` is polymorphic
    (`object`), so a boxed handle's `.name` read stays typed int64_t and,
    used as a `func_return_types` / `imported_symbols` dict key, misses
    every lookup — the compiled compiler then treats a plain call to a
    local `def` as an unknown name and emits a bogus
    `__attribute__((weak)) "unavailable in compiled mode"` stub for it
    (`bump()`, `inner()`). Callers must have already checked
    `isinstance(func_node, IdentExpr)`."""
    return func_node.name

def ident_receiver_struct(name, caller_struct, local_type, structs):
    """The struct that owns a method call whose receiver is the bare name
    `name` (`recv.m(...)` with `recv` an `IdentExpr`), or None.

    The three parameter-evidence passes (`module_gen._collect_method_scalar_obs`,
    the `_mcall` observer in `gen_module_impl`, and
    `emit_infra._pv_resolve_callee`) must agree on this, so it lives here:

      * `self` is the caller's own struct;
      * a local typed `<Struct> *` is that struct (`local_type` is the
        inference table's answer, or None when the name is not a typed local);
      * a bare struct name (`A.m(...)`, the classmethod / staticmethod spelling
        through the class) names its own struct. This arm is taken ONLY when
        the name has no typed local, so a local that shadows a class keeps
        its own type. The caller then checks that the struct actually defines
        the method, so a non-method name still resolves to nothing.
    """
    n = _as_str(name)
    if n == 'self':
        return caller_struct
    if local_type:
        if isinstance(local_type, str) and gimple_ctypes.TypeLattice.ends_in_star(local_type):
            return local_type[:-2]
        return None
    if n in structs:
        return n
    return None


def _isinstance_type_name(ta):
    """Bare class name for an isinstance() type argument — `IdentExpr` name
    directly, or the trailing attribute of a `module.Class` `MemberExpr`
    (`gimple_ctypes.IdentExpr` → `IdentExpr`); the module qualifier is a
    Python-import artifact with no bearing on the runtime type tag."""
    if isinstance(ta, gimple_ctypes.IdentExpr):
        return ta.name
    if (isinstance(ta, gimple_ctypes.MemberExpr)
            and isinstance(ta.obj, gimple_ctypes.IdentExpr)):
        return ta.member
    return None

def _variadic_param_shape(raw_names) -> tuple[int, int]:
    """`(n_fixed, kind)` for a RAW parameter-name list (stars intact):
    leading non-star parameters before the first `*`/`**`, and the
    `MojoVarargFn` kind spelling (0 = `*args` only, 1 = both,
    2 = `**kwargs` only, -1 = not variadic) — see
    runtime/fire_runtime.h's "Variadic callables" comment and the
    matching computation in `emit_calls.py`'s lifted-lambda lowering.

    The ONE spelling of this computation, shared by the three sites
    that must agree on whether a compiled async closure's value word
    is a `MojoVarargFn` wrap: the word's emission
    (`cpp_async.py`'s `{base}_make_closure`), its reference site
    (`_callable_value_symbol` below), and its C-side extern
    declaration (`module_gen.py`). The input MUST be raw names:
    `param_ctypes`-style lists strip the stars at construction, and a
    guard spelled over those could never fire (contextlib inner
    part8's root cause)."""
    _n_fixed = 0
    _kind = -1
    for _raw in raw_names:
        _n = _as_str(_raw)
        if _n.startswith('**'):
            _kind = 1 if _kind == 0 else 2
        elif _n.startswith('*'):
            if _kind < 0:
                _kind = 0
        elif _kind < 0:
            _n_fixed += 1
    return _n_fixed, _kind


def _callable_value_symbol(gen, node, cxx: bool = False):
    """`(ctype, rvalue)` for `node` used as a CALLABLE VALUE — a reference
    to a function this compile knows the address of — or None when `node`
    is not such a reference.

    This is the one place that decides what "the function `f`" means as a
    bare C value, because two callers need exactly that answer and used to
    each answer `0` instead: `_default_expr_to_pair` (a parameter whose
    default IS a function — `def consume(root, *, walk=leaf)`) and
    `_lower_IdentExpr`'s own "C function name used as a value" arm. Both
    missing answers are the same crash: the padded/loaded value is a NULL
    function pointer that the body then CALLS, so `def apply_it(x, *,
    f=leaf): return f(x)` invoked as `apply_it("q")` compiled, linked,
    and died with SIGSEGV on `mojo_fnptr_call_1(NULL, ...)` — exit 139,
    no diagnostic, and the doc that recorded the *generator* instance of
    this shape (`the (since-fixed) c_common/fsutil.py compile failure`)
    never saw it, because it is reachable from an ordinary `def` too.

    Two spellings, matching the two the corpus actually uses:
      * a bare name — this module's own `def`, or any transitively
        inlined imported module's (`from os import walk` / `import os as
        o; o.walk`). Membership is `func_return_types` (ordinary defs) OR
        `_generator_api` (a generator this compile already lowered to its
        `<base>_start` entry point) OR the async registration maps
        (`_async_api` — top-level async functions, plus nested-in-function
        ones scoped-pushed there while their enclosing body compiles — and
        `_async_closure_api` keyed by `(current_func_name, name)` for async
        closures nested in a struct method / comptime-bracket function:
        a compiled async function's only bodies are its companion
        `_mojoasync_*` units, so its value is that unit's `<base>_start`,
        exactly as for a generator).
      * `module.attr` — the same, for a name reached through an `import
        ... as m` / `from pkg import submod` alias.

    A name shadowed by a local, a module-level global, or a struct/class
    name is NOT a function reference (Python scoping decides that first),
    so those return None and the caller keeps its own behaviour.

    The VARIADIC case is answered here too, and it has to be: a `def f(*a)`
    has a packed C signature (`MojoList *` / `MojoDict *`) that the arity-based
    `mojo_fnptr_call_N` convention cannot express, so a bare `_funcptr_f`
    handed to a dispatcher is called with loose scalars and the callee
    dereferences the integer 1 — a SIGSEGV with no diagnostic. Both spellings
    of "the function f as a value" hit it: `f = f; f(1, 2, 3)` and
    `def apply(x, *, g=f): return g(1, 2, 3)`. `_lower_IdentExpr` grew the
    `MojoVarargFn` materialization for the first one and this function grew
    the `_funcptr_` answer for the second, and nothing kept them agreeing:
    measured on the merge, the first printed 6 and the second exited -11.
    One answer, one place, is what keeps the next spelling of the same
    question from inheriting one arm of a two-armed answer.

    `cxx` selects the textual form only. Under `-fgimple` a bare function
    name is not a legal rvalue, so the value goes through the pre-declared
    `static void * _funcptr_<sym>` this codegen already uses for every
    other "function as a value" site (registered in
    `_funcptr_builtins_needed`; gen_module's own `_funcptr_target`
    redirects a generator's — or a compiled async function's — bare csym
    to `<base>_start` at emission time — see its docstring for why, which
    is the same reason `_funcptr_` is the right vehicle here). In the
    C++20-coroutine body there is no such
    restriction, so the address is spelled directly — against the
    REDIRECTED symbol, because `_funcptr_`'s statics live in the .c
    translation unit and are not visible from the separately-compiled .cpp.
    """
    # A callable the RUNTIME implements (`os.walk`, `glob.glob`, ...) used as a
    # value: its address, through the same `_funcptr_` static every other
    # "function as a value" site uses.
    if (isinstance(node, gimple_ctypes.MemberExpr)
            and isinstance(node.obj, gimple_ctypes.IdentExpr)):
        _rtf = _RUNTIME_CALLABLE_VALUES.get(f'{node.obj.name}.{node.member}')
        if _rtf is not None and node.obj.name not in getattr(gen, 'var_types', ()):
            if cxx:
                return ('void *', f'(void *){_rtf}')
            if _rtf in _RUNTIME_CALLABLE_DATA_SYMBOLS:
                # A runtime callable stored as a GLOBAL DATA WORD, not a C
                # function: `fire_runtime.h` declares
                # `extern void *mojo_csv_reader_w;` and the runtime fills it
                # at init. The word's VALUE is the callable, so this must be
                # a load, not the `_funcptr_` route below — that route emits
                # `static void * _funcptr_mojo_csv_reader_w = (void *)
                # mojo_csv_reader_w;` at file scope, and a global's value is
                # not a constant expression ("initializer element is not
                # constant" for every TU that used csv.reader as a value,
                # e.g. c_parser/datafiles.py through `_tables.read_table`'s
                # `_get_reader=csv.reader` default). The load is also what
                # the C++ companion and `_default_expr_to_pair` already do.
                return ('void *', gen._new_val('void *', _rtf))
            gen._funcptr_builtins_needed.add(_rtf)
            return ('void *', f'_funcptr_{_rtf}')
    _fname = None
    if isinstance(node, gimple_ctypes.IdentExpr):
        _fname = _as_str(node.name)
    elif (isinstance(node, gimple_ctypes.MemberExpr)
            and isinstance(node.obj, gimple_ctypes.IdentExpr)
            and _as_str(node.obj.name) in getattr(gen, 'imported_symbols', ())):
        _fname = _as_str(node.member)
    if not _fname:
        return None
    _gen_api = getattr(gen, '_generator_api', None) or {}
    _async_api = getattr(gen, '_async_api', None) or {}
    _async_closure_api = getattr(gen, '_async_closure_api', None) or {}
    _async_gen_api = getattr(gen, '_async_gen_api', None) or {}
    # `m.f` where `m` really is a MODULE alias (`_module_alias_names`, the set
    # the `import` statements populate and an ordinary `from X import name`
    # binding never does). Its answer is the MODULE's, and that is the only
    # answer taken: a local, a module-level global, or a class of the importer
    # named `f` is a different object and never shadows the attribute. The
    # bare-name tables below (`struct_field_types`, `var_types`,
    # `func_return_types`, `_func_csym`) are TU-wide, so consulting them here
    # is how a same-named class made `h.double_it` read as the class typedef.
    _nested_a3_api = None
    _nested_a3_variadic = False
    _module_member = (
        isinstance(node, gimple_ctypes.MemberExpr)
        and isinstance(node.obj, gimple_ctypes.IdentExpr)
        and _as_str(node.obj.name) in getattr(gen, '_module_alias_names', ()))
    if _module_member:
        _mm = _funcs_shared.register_module_member_value(
            gen, _as_str(node.obj.name), _fname)
        if _mm is None:
            return None
        _c_name, _def_name = _mm
        _is_gen = _def_name in _gen_api
        _is_async = _def_name in _async_api
        _is_closure_async = False
        _is_agen = (_def_name in _async_gen_api
                    and bool(_async_gen_api[_def_name].get('agen_word')))
    else:
        # A local shadows a module-level name, and a global shadows a function of
        # the same name — Python scoping decides both, for the BARE-NAME spelling.
        # A struct/class name is a type, not a callable.
        if _fname in getattr(gen, 'struct_field_types', ()):
            return None
        # The closure-api determination comes FIRST: a nested async def
        # in a struct METHOD is registered in this body's var_types as
        # a local (it was never hoisted out), so the shadow gate below
        # would refuse exactly the reading it exists to answer
        # (`return inner` in AsyncContextDecorator.__call__ materialized
        # as word 0). The `(current_func_name, name)` key is scoped to
        # THIS enclosing body, so a hit means the binding being read
        # is that nested def -- the same answer the direct-call lowering
        # gives. A plain local that merely shares the name in a body
        # with no such nested def still hits the gate unchanged.
        _is_closure_async_pre = (_as_str(getattr(gen, 'current_func_name', '')), _fname) in _async_closure_api
        if not _is_closure_async_pre and (_fname in getattr(gen, 'var_types', ())
                or _fname in getattr(gen, '_global_var_types', ())):
            return None
        _is_gen = _fname in _gen_api
        # A compiled async function used as a value. `_async_api` covers
        # top-level async functions AND the nested-in-function ones
        # gen_module scoped-pushes there (bare name) while the enclosing
        # body compiles; `_async_closure_api` covers the struct-method /
        # comptime-bracket nested ones, keyed by exactly
        # `(gen.current_func_name, name)` — the same key the direct-call
        # lowering in emit_calls consults, so a same-named closure of some
        # OTHER enclosing function is never captured here. Unlike a
        # top-level async function, a nested one is in none of
        # `func_return_types`/`_generator_api`, so without this it fell
        # through to a literal 0 (a NULL function-pointer word) — and a
        # top-level one that DID pass the membership gate emitted a
        # `_funcptr_` static initialised from its bare csym, a symbol
        # defined nowhere (only `_mojoasync_<fn>_start` exists, in the
        # companion .cpp). Both are answered by the `<base>_start`
        # redirect below / in gen_module's `_funcptr_target`.
        #
        # A compiled async GENERATOR is the same shape in
        # `_async_gen_api` (keyed by bare name): without recognising it
        # here its value fell through to a literal 0 — a NULL callable
        # word the consumer then called through — because an agen, like
        # a generator, has no `func_return_types` entry under its own
        # name. Only a word-yielding agen (`agen_word`) HAS a
        # `<base>_start` value constructor to answer; a non-word one
        # has none and keeps the fallthrough, exactly as its direct
        # call-as-value lowering in emit_calls gates it.
        _is_async = _fname in _async_api
        _is_closure_async = (_as_str(getattr(gen, 'current_func_name', '')), _fname) in _async_closure_api
        if _is_closure_async:
            _is_async = True
        _is_agen = (_fname in _async_gen_api
                    and bool(_async_gen_api[_fname].get('agen_word')))
        # A stack-switch-HOISTED nested def (async or async generator)
        # read as a value in its enclosing body (`return inner`): the
        # hoist registers it in `_generator_api` under its qualified
        # base `__mgco_<enclosing>_<name>`, never under the bare name
        # this read spells, so without this lookup the value word was
        # a literal 0 -- a NULL callable the consumer then called
        # through (measured: `def make(): async def inner(x): ...;
        # return inner` materialized `(int64_t)0 /* undeclared: inner
        # */`). Capture-free only: a capturing nested def's `_start`
        # takes trailing box handles no call through the bare address
        # can supply (the make_closure trampoline is a C++-backend
        # shape; the stack-switch backend emits none), so those keep
        # the fallthrough and the caller's loud refusal paths.
        _nested_a3_base = f"__mgco_{_as_str(getattr(gen, 'current_func_name', ''))}_{_fname}"
        _nested_a3_api = _gen_api.get(_nested_a3_base)
        _nested_a3_variadic = False
        if _nested_a3_api is not None:
            for _npn in (_nested_a3_api.get('param_names') or []):
                if _as_str(_npn).startswith('*'):
                    _nested_a3_variadic = True
                    break
        if _nested_a3_api is not None:
            _is_gen = True
            _def_name = _nested_a3_base
        if not _is_gen and not _is_async and not _is_agen and _fname not in getattr(gen, 'func_return_types', ()):
            return None
        _c_name = gen._func_csym(_fname)
        if _fname in gen._c_names:
            _c_name = gen._c_names[_fname]
        _c_name = _as_str(_c_name)
        if _nested_a3_api is None:
            _def_name = _fname
    # gen_module's `_funcptr_target` rule, reused rather than restated: a
    # supported compiled generator has NO ordinary C definition under its
    # bare csym (only `<base>_start/_resume/_value/_destroy`), so the
    # address that means "call this to get the generator object" is
    # `<base>_start`. A compiled async function is the same shape (only
    # `<base>_start/_is_done/_value/_destroy` in the companion .cpp), so
    # its value is likewise `<base>_start` — real Python's "calling an
    # async function constructs the coroutine object without running its
    # body", which is exactly what `_start` does. A word-yielding async
    # generator's value is likewise its `int64_t <base>_start`
    # constructor (calling it mints the MojoAgen handle word).
    _target = _c_name
    if _is_gen:
        _target = f"{_gen_api[_def_name]['base']}_start"
    elif _is_closure_async:
        _target = f"{_async_closure_api[(_as_str(getattr(gen, 'current_func_name', '')), _fname)]['base']}_start"
    elif _is_async:
        _target = f"{_async_api[_def_name]['base']}_start"
    elif _is_agen:
        _target = f"{_async_gen_api[_def_name]['base']}_start"
    # A NESTED compiled async function that captures enclosing values,
    # used as a value (`return _ex`): its bare `<base>_start` takes the
    # captures as trailing arguments no call through the value can
    # supply, so handing out that address silently dropped them (the
    # callee read garbage words -- a segfault, not a refusal). The
    # value is instead the bound-method closure the unit emitted
    # (`{base}_make_closure(captures...)`, see `_gen_cpp_async_unit`):
    # construct it HERE, reading each capture name in the enclosing
    # scope exactly as a direct nested call forwards them
    # (`_lower_async_closure_construct`). Same conditions as the
    # emission: no module-member spelling (the captures belong to the
    # defining module's enclosing scope, not this one's), no mutating
    # capture (threaded by pointer; a by-value env cannot alias the
    # enclosing local). A VARIADIC own signature also takes the
    # make_closure word (contextlib inner part8): the emission wraps
    # it as a `MojoVarargFn`, so generic dispatch packs the tail the
    # way `_start` wants it — bounded to `_mojo_vararg_invoke`'s
    # 4-fixed-parameter cap, past which the bare address below stays.
    # Anything else keeps the bare-address answer below, unchanged.
    # Stack-switch nested def WITH captures (`return inner` where
    # inner closes over enclosing locals): same make_closure word
    # the C++ backend emits, built by emit_c's trampoline block.
    # Every capture is an int64 box handle in the enclosing body
    # (the _apply rewrite repurposed the bare name to hold it), and
    # copying the handle into the env aliases the same cell -- sound
    # for mutating captures too, unlike the C++ pointer-threaded
    # ones below. The C++-TU spelling (`cxx`) keeps the fallthrough:
    # an A3 nested def read inside a coroutine body keeps its loud
    # null-word refusal there.
    if (_nested_a3_api is not None and _nested_a3_api.get('captures')
            and not _module_member and not cxx):
        _cap_pairs = []
        for _cn in _nested_a3_api['captures']:
            _cap_pairs.append(('int64_t', gen.lower_expr(IdentExpr(name=_cn))[1]))
        return ('void *', gen._call_expr(
            'void *', f'{_nested_a3_base}_make_closure', _cap_pairs))
    _cap_api = None
    if _is_closure_async:
        _cap_api = _async_closure_api.get((_as_str(getattr(gen, 'current_func_name', '')), _fname))
    elif _is_async and not _module_member:
        _cap_api = _async_api.get(_def_name)
    if _cap_api is not None:
        _caps = _cap_api.get('captures') or []
        _cap_names_all = _cap_api.get('param_names') or []
        _own_names = _cap_names_all[:len(_cap_names_all) - len(_caps)] if _cap_names_all else []
        _own_n_fixed, _own_kind = _variadic_param_shape(_own_names)
        _own_wrap_ok = _own_kind < 0 or _own_n_fixed <= 4
        if _caps and not _cap_api.get('mut_capture_names') and _own_wrap_ok:
            _cap_base = _cap_api['base']
            if cxx:
                _renames = getattr(gen, '_cpp_kw_param_renames', None) or {}
                _cap_txts = []
                for _cn, _cct in _caps:
                    _cap_txts.append(_renames.get(_as_str(_cn), _as_str(_cn)))
                return ('void *', f"(void *){_cap_base}_make_closure({', '.join(_cap_txts)})")
            _cap_pairs = []
            for _cn, _cct in _caps:
                _cap_pairs.append((_as_str(_cct), gen.lower_expr(IdentExpr(name=_cn))[1]))
            return ('void *', gen._call_expr('void *', f'{_cap_base}_make_closure', _cap_pairs))
    # A VARIADIC callee gets the same `MojoVarargFn` a variadic LAMBDA gets
    # (see `_lower_LambdaExpr` and runtime/fire_runtime.h's "Variadic
    # callables"), so the runtime dispatcher packs the arguments instead of
    # the call site passing them positionally. A direct call by name is
    # untouched; only the value form changes. The shape is looked up under
    # the C symbol, and for a bare name also under the source name, because a
    # mangled `*args` method is registered under the mangled symbol and a plain
    # top-level function under its own name. A module member is looked up by
    # its symbol only: its source name belongs to the importer's namespace.
    # Membership then indexing, never `.get(...)` + `is not None`: a miss is the
    # shared None box, a non-zero word on the self-hosted path, so every
    # callable-by-name looked "variadic" and `_vshape[0]` subscripted the box
    # (TypeError: object is not subscriptable, module_loader.py under stage2).
    _vshapes: dict = _as_dict(getattr(gen, '_variadic_func_shape', None) or {})
    _vkey: str = ''
    if _target in _vshapes and _vshapes[_target]:
        _vkey = _target
    elif _c_name in _vshapes and _vshapes[_c_name]:
        _vkey = _c_name
    elif (not _module_member) and _fname in _vshapes and _vshapes[_fname]:
        _vkey = _fname
    if _vkey != '':
        _vshape = _vshapes[_vkey]
        # The address of a function is not a legal GIMPLE operand either as
        # `&f` (no unary `&` in the grammar) or as `(void *)f` ("invalid
        # operand in unary operation"); read the `static void * _funcptr_`
        # global this codegen emits for every function-as-a-value site (a
        # generator's bare csym is redirected to `<base>_start` by gen_module's
        # `_funcptr_target`, which is exactly the address wanted here).
        gen._funcptr_builtins_needed.add(_target)
        _fnv = gen._new_val('void *', f'_funcptr_{_target}')
        # The three counts go through `_new_val` as real operands, NOT as
        # parenthesized literals: a parenthesized sub-expression is not a
        # legal GIMPLE operand, so `(2)` as a call argument is a hard parse
        # failure ("expected expression before '(' token" / "invalid
        # argument to gimple call") whenever this value is referenced from a
        # `__GIMPLE`-tagged body — which is every compiled free function.
        # Real: c_common/scriptutil.py's `add_progress_cli` binding the
        # variadic generator `track_progress_compact` as a value.
        _nfv = gen._new_val('int64_t', str(_vshape[0]))
        _kdv = gen._new_val('int64_t', str(_vshape[1]))
        _hsv = gen._new_val('int64_t', '0')
        _vf = gen._call_expr('MojoVarargFn *', 'mojo_vararg_fn_new',
                             [('void *', _fnv), ('void *', '0'),
                              ('int64_t', _nfv),
                              ('int64_t', _kdv),
                              ('int64_t', _hsv)])
        return 'void *', gen._cast('void *', _vf)
    if (_nested_a3_api is not None and _is_gen
            and not _nested_a3_variadic
            and not _nested_a3_api.get('captures')):
        # The nested-A3 arm above: hand out the `_funcptr_` static for
        # the QUALIFIED base, not the bare name -- `_funcptr_target`
        # redirects a generator api's csym to its `<base>_start`, and
        # under the bare name (`inner`) no api matches, leaving an
        # undeclared-identifier initializer. Under the base the loop
        # in `_funcptr_target` matches (`_func_csym` is the identity on
        # the mangled base) and the static initializes from `_start`.
        if cxx:
            return ('void *', f'(void *){_target}')
        gen._funcptr_builtins_needed.add(_nested_a3_base)
        return ('void *', f'_funcptr_{_nested_a3_base}')
    if cxx:
        if _is_agen:
            # The direct `(void *)<base>_start` spelling inside a
            # coroutine body needs the agen constructor's extern ahead
            # of the units, or a forward reference names an undeclared
            # symbol — register it in the same `_cpp_agen_start_refs`
            # block a direct agen call-as-value uses (its params are
            # `(name, ctype)` pairs, the shape that block consumes).
            _agen_refs = getattr(gen, '_cpp_agen_start_refs', None)
            if _agen_refs is not None:
                _agen_refs.setdefault(
                    _async_gen_api[_def_name]['base'],
                    list(_async_gen_api[_def_name].get('params') or []))
        return ('void *', f'(void *){_target}')
    gen._funcptr_builtins_needed.add(_c_name)
    return ('void *', f'_funcptr_{_c_name}')


def _callable_default_generator(gen, default_node):
    """The generator's registration api when `default_node` names a
    compiled generator of THIS compile, else None.

    This is what makes a higher-order parameter's RESULT type knowable:
    `def walk_tree(root, *, walk=_walk_tree)` hands the body a callable
    whose only in-source value is a generator this compile already
    turned into a `MojoGenerator *` with a registered api (`base`,
    `value_ctype`, `tuple_slot_ctypes`), so `for f in walk(root)` has a
    real, static answer for how to drive and how to read the loop target
    — exactly the answer `_gen_for_generator_iter` uses for a DIRECT
    generator call. Returns None (and the consumer then keeps refusing /
    zero-iterating, unchanged) for every other default: an ordinary
    function, an unresolvable reference, a lambda, a local.

    The residual this trades away is stated at its one consumer
    (`_lower_fnptr_call`); it is the same residual `fn_returns_generator`
    already carries for a first-class generator value, and it is strictly
    smaller, because a default only names ONE callable while a returned
    value can come from any of several.
    """
    if not isinstance(default_node, gimple_ctypes.IdentExpr):
        return None
    _fname = _as_str(default_node.name)
    _api = (getattr(gen, '_generator_api', None) or {}).get(_fname)
    if _api is not None:
        return _api
    # Also check async generator APIs (and async function APIs)
    for _aname in ('_async_gen_api', '_async_api', '_generator_var_api', '_cpp_generator_var_api'):
        _api = (getattr(gen, _aname, None) or {}).get(_fname)
        if _api is not None:
            return _api
    return None


def _callable_param_ret_types(gen, fn_node) -> dict:
    """`{param name: the return C type of the function that parameter's
    declared DEFAULT names}` — the ordinary-function twin of
    `_callable_param_generator_apis`, for the same reason and with the same
    shape.

    Without it a higher-order parameter's call result is the homogenized
    `int64_t` box `mojo_fnptr_call_N` hands back, which is right for the box
    and wrong for the value inside:

        def upper(s):
            return s.upper()
        def apply_to(items, _f=upper):
            r = _f(items)
            print(r)               # CPython AB; compiled 4337064208
            print(len(r))           # CPython 2;   compiled 0

    `r` is a `char *` and every consumer that needs to know that — `len`, a
    `for` loop, `print` — has nothing to dispatch on, so the program iterates
    nothing and exits 0. That shape is fixed (2026-10-02) by this table; this
    is its reader.

    Deliberately NARROW, and the narrowing is the doc's own: a bare-name
    default only, so the answer is the DEFINING function's own inferred
    `func_return_types` entry and nothing is guessed. A `lambda` default, a
    bound-method default, an imported default and a `None` default are all
    unanswered — `func_return_types` has no entry for a lambda's materialised
    value until one is materialised, and the other three are the padding-site
    question CODEGEN_unresolved_imported_callable_default_null_pointer
    is about. A param absent from the answer is exactly today's behaviour.

    `void` is excluded: `mojo_fnptr_call_N`'s result for a void callee is not
    a value, and recording `'void'` would make the caller cast garbage.
    """
    _out = {}
    _dflts = getattr(fn_node, 'param_defaults', None) or {}
    for _pn, _pann in (getattr(fn_node, 'params', None) or []):
        _pn = _as_str(_pn)
        if _pn.startswith('*'):
            continue
        _d = _dflts.get(_pn)
        if not isinstance(_d, gimple_ctypes.IdentExpr):
            continue
        _rt = gen.func_return_types.get(_as_str(_d.name))
        if _rt and not gimple_ctypes.TypeLattice.is_void(_rt):
            _out[_pn] = _rt
    return _out


def _callable_param_generator_apis(gen, fn_node) -> dict:
    """`{param name: generator api}` for the parameters of `fn_node` whose
    declared default names a compiled generator of this compile. See
    `_callable_default_generator`; the keys are this FUNCTION's parameter
    names, so the result is per-function state and is reset in
    `_reset_func` alongside every other per-function map.
    """
    _out = {}
    _dflts = getattr(fn_node, 'param_defaults', None) or {}
    for _pn, _pann in (getattr(fn_node, 'params', None) or []):
        _pn = _as_str(_pn)
        if _pn.startswith('*'):
            continue
        _api = _callable_default_generator(gen, _dflts.get(_pn))
        if _api is not None:
            _out[_pn] = _api
    return _out


def _is_pointer_ctype(param_ctype) -> bool:
    """Is `param_ctype` a C pointer, i.e. does a null for it have to be a
    null POINTER rather than an integer 0?

    The padding sites use this to type a "no value" default against the
    callee's own declared parameter type — see
    `_default_expr_to_pair`'s `param_ctype` argument for why the difference
    is load-bearing rather than cosmetic."""
    if not param_ctype:
        return False
    _t = param_ctype if isinstance(param_ctype, str) else str(param_ctype)
    return gimple_ctypes.TypeLattice.ends_with_star(_t)


def _null_default_pair(param_ctype, int_ctype: str = 'int') -> tuple:
    """The "no value" pair for a padding site: a typed NULL when the callee's
    declared parameter type is a POINTER, else the integer zero.

    `_default_expr_to_pair`'s `param_ctype` argument, applied at each of the
    places that answer "this default has no value". The distinction is not
    cosmetic: an integer 0 handed to a `char *` parameter is coerced by
    `_emit_call` through `mojo_cstr_or_int_str`, which renders it as the
    string `"0"` — a true, non-null pointer — so a callee testing `if value`
    sees a value where Python passes None. See that function's docstring for
    the self-hosted parser failure it caused."""
    if _is_pointer_ctype(param_ctype):
        return (_as_cstr(param_ctype), '0')
    return (int_ctype, '0')


def _as_cstr(param_ctype):
    """`param_ctype` as text. On the self-hosted path a `(ctype, value)` tuple
    read out of a list re-boxes both slots to int64_t, so a ctype that
    reached here from `chosen['param_ctypes']` can be an integer (the erased
    text) rather than a str; `str()` keeps the comparison in
    `_is_pointer_ctype` meaningful instead of raising."""
    return param_ctype if isinstance(param_ctype, str) else str(param_ctype)


_MODULE_CONST_TABLE: dict = {}


def _module_const_table(stmts) -> dict:
    """The module's foldable top-level constants, built once per statement list.

    `module_shared._gmi_toplevel_host_const_bindings` is the ONE collector for
    `NAME = <foldable>` / `comptime NAME = <value>` at module scope (the import
    closure already folds through it), so a default resolved here cannot
    disagree with the values the rest of the lowering sees. Keyed by the
    statement list's identity, the same memo convention
    `literal_bindings.binding_index` uses: one compile keeps one parsed list
    per module, so a repeated key is the same module, never a stale one."""
    _key = id(stmts)
    _hit = _MODULE_CONST_TABLE.get(_key)
    if _hit is not None:
        return _hit
    from mojo.middle.module_shared import _gmi_toplevel_host_const_bindings
    _vals = _gmi_toplevel_host_const_bindings(stmts)
    _MODULE_CONST_TABLE[_key] = _vals
    return _vals


def _str_default_pair(gen, text: str, cxx: bool) -> tuple:
    """The padded `str` default. C++ takes the quoted literal. C takes a loaded
    string-pool temp: argument coercion reads a quoted rvalue as raw text and
    escapes it again, which turned `(?:a)` into `(\\?:a)`."""
    if cxx:
        return ('char *', f'"{gimple_ctypes._c_escape(text)}"')
    return ('char *', gen._new_val('char *', gen._emit_string_literal(text)))


def _folded_const_default_pair(gen, node, cxx: bool):
    """`(ctype, rvalue)` when a default is a FOLDABLE module-level constant
    (`def scale(x, factor=BASE)`, `hi=BASE * 2`), else None.

    Python evaluates a default ONCE, at `def` time; a module-level constant's
    value at that point is exactly what its top-level assignment folded to
    (the same table the import closure folds with). The fallthrough convention
    — an "unrepresentable default" becomes 0 — was silently wrong here:
    `params/34_default_from_constant` compiled `scale(3)` as `3 * 0 = 0` (CPython
    12) and `clamp(20)` as 0 (CPython 8), with no diagnostic at any stage.

    Only IMMUTABLE values are folded (the collector's own rule). A MUTABLE
    default — `def push(x, bucket=[])` — must NOT be folded to a constant: in
    Python one object is shared by every call, which needs def-time evaluation
    (params/06), not a value this function can spell."""
    if not isinstance(node, (IdentExpr, BinaryOp, UnaryOp)):
        return None
    _stmts = getattr(gen, '_current_module_stmts', None)
    if not _stmts:
        return None
    # A tuple default reads the global: self-built, a folded tuple passed the
    # `int` test below and its repr was emitted as C. Asked of the assigning
    # expression, since the folded word cannot be asked.
    if isinstance(node, IdentExpr):
        for _st in _stmts:
            if (isinstance(_st, gimple_ctypes.AssignStmt)
                    and isinstance(_st.target, IdentExpr)
                    and _as_str(_st.target.name) == _as_str(node.name)
                    and isinstance(_st.value, gimple_ctypes.TupleExpr)):
                return None
    import mojo.middle.comptime as _comptime_eval
    _v = _comptime_eval.eval_const(node, _module_const_table(_stmts))
    # A zero too: self-built, a folded 0 or False reads as None, so neither
    # compiler folds it and the default reads the global (as
    # `_gmp_seed_constant_bindings_from_stmts` does).
    if _v is None or (isinstance(_v, int) and _v == 0):
        return None
    if isinstance(_v, bool):
        return ('_Bool', '1' if _v else '0')
    # `str` and `float` before `int`: compiled, `_v` is a bare word and
    # `isinstance(word, int)` is answered True without asking the run time, so
    # a str constant was spelled into the C as its own text.
    if isinstance(_v, str):
        return _str_default_pair(gen, _v, cxx)
    if isinstance(_v, float):
        # Through `float`: the bare word, passed to the `float` parameter,
        # is converted as an integer (the box's address).
        return ('double', _float_c_literal(float(_v)))
    if isinstance(_v, int):
        return ('int', str(_v))
    return None


#: The builtin types whose name, read as a value, is the runtime's word for the
#: type (`_lower_IdentExpr`).
_BUILTIN_TYPE_WORDS = frozenset((
    'int', 'str', 'float', 'bool', 'list', 'tuple', 'dict', 'set', 'bytes',
    'bytearray', 'frozenset', 'object', 'type'))


def names_type_word(gen, node) -> bool:
    """Whether `node` is the bare name of a class of this compile or of a
    builtin type (`KIND = int`, `def f(x, base=Shape)`), whose value is one
    word at every place it is read from. A name that is bound to something
    else, here or in the module, is not one."""
    if not isinstance(node, gimple_ctypes.IdentExpr):
        return False
    name = _as_str(node.name)
    if name in gen.var_types or name in gen._own_global_var_types:
        return False
    return (name in _BUILTIN_TYPE_WORDS or name in gen._struct_bases
            or name in gen._KNOWN_EXCEPTION_NAMES)


def _all_literals(nodes) -> bool:
    for _n in nodes:
        if not isinstance(_n, (gimple_ctypes.IntLiteral, gimple_ctypes.StringLiteral,
                               gimple_ctypes.FloatLiteral, gimple_ctypes.BoolLiteral)):
            return False
    return True


def _default_expr_to_pair(gen, _dflt, cxx: bool = False,
                          param_ctype=None) -> tuple:
    """Convert a default-arg expression AST node to a (ctype, rvalue) pair,
    for padding a call site that omitted the argument. Mirrors the struct
    ctor default handling in _build_call_args_for_candidate.

    `cxx` = the caller is lowering into the C++20-coroutine body, which
    spells a callable value as a direct address rather than through the
    .c-side `_funcptr_` statics; see `_callable_value_symbol`.

    `param_ctype` = the callee's DECLARED C type for the slot being padded,
    when the padding site knows it. It changes exactly one thing, and that one
    thing was a silent miscompile of the whole self-hosted compiler: a
    `None`/`False`/unrepresentable default is "no value", and passed to a
    POINTER parameter the integer 0 is not a null pointer — it is a
    `char *` parameter, so `_emit_call`'s coercion runs it through
    `mojo_cstr_or_int_str(0)` and hands the callee the one-character string
    `"0"`, which is TRUE. `Parser._expect(self, kind, value: str = None)`
    is the shape: `self._expect("LPAREN")` in the compiled binary delivered
    `value == "0"`, so `if value and t.value != value:` fired on every
    single-argument call and the parser refused every file with
    "Expected '0' got ')'" — a class of failure with no message anyone would
    connect to a defaulted parameter. `_expand_sole_spread_into_fixed_slots`
    already typed its `char *` padding as `(char *)0` for exactly this reason;
    this argument is that fix, applied to every padding site.

    A default that is a FUNCTION (`def walk_tree(root, *, walk=_walk_tree)`,
    `Tools/c-analyzer/c_common/fsutil.py`'s whole higher-order-parameter
    idiom) used to fall off the end of this function and become `('int',
    '0')` — a NULL function pointer that the callee then CALLS, so every
    such call site compiled clean, linked, and took SIGSEGV at run time.
    `_callable_value_symbol` now answers it with the real address. A
    function reference this compile cannot resolve stays `('int', '0')`:
    that is the pre-existing documented convention for an unrepresentable
    default (and `None`/`False` legitimately lower to the same 0), so it
    is deliberately not made louder here — what changed is that every
    RESOLVABLE callable default stopped being indistinguishable from it.
    """
    # A `std::function<...>`-typed slot is only spellable in a C++ unit;
    # in C emission the callable travels as the runtime's boxed word.
    if not cxx and isinstance(param_ctype, str) and param_ctype.startswith('std::function<'):
        param_ctype = 'int64_t'
    if _dflt is None:
        return _null_default_pair(param_ctype)
    _cv = _callable_value_symbol(gen, _dflt, cxx=cxx)
    if _cv is not None:
        return _cv
    if isinstance(_dflt, gimple_ctypes.BoolLiteral):
        return ('_Bool', '1' if _dflt.value else '0')
    if isinstance(_dflt, gimple_ctypes.StringLiteral):
        if getattr(_dflt, 'is_bytes', False):
            # A `b'...'` default padded into an omitted-arg call site must
            # be a real `MojoBytes *`, not a bare `char *` — route through
            # the normal bytes-literal lowering (emits the octal-escaped
            # global loaded to a local + `mojo_bytes_new_lit`).
            return gen.lower_expr(_dflt)
        return _str_default_pair(gen, _dflt.value, cxx)
    if isinstance(_dflt, gimple_ctypes.FloatLiteral):
        # A float default is a `double` value — returning it typed `int`
        # made the call-site coercion emit `(double)(int)0.5`, invalid in a
        # `__GIMPLE` body ("expected expression before '(' token"). The
        # spelling is `_lower_FloatLiteral`'s own (`_float_c_literal`), so a
        # non-finite default cannot be valid in one path and `inf`
        # undeclared C in the other.
        return ('double', _float_c_literal(_dflt.value))
    if isinstance(_dflt, gimple_ctypes.IntLiteral):
        return ('int', str(_dflt.value))
    # A MUTABLE container default (`def push(item, bucket=[])`): the def site
    # lowered it ONCE into a static cell (`_emit_default_cell_inits`), and
    # every call that omits the argument reads that same object. Python shares
    # one default value across calls, so building a fresh literal here (or, as
    # the fallthrough did, passing NULL) is wrong: the NULL crashed the first
    # `bucket.append` (params/06). The lookup is by the DEFAULT NODE's
    # identity, which is the only handle a padding site has.
    _cell = (getattr(gen, '_dflt_cells', None) or {}).get(id(_dflt))
    if _cell is not None:
        if cxx:
            return _cell
        # Read by a statement of its own: a member of the globals' struct is no
        # argument of a GIMPLE call, which every call in a method is.
        _cell_ct: str = _as_str(_cell[0])
        return _cell_ct, gen._new_val(_cell_ct, _as_str(_cell[1]))
    if isinstance(_dflt, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr, gimple_ctypes.SetExpr, gimple_ctypes.DictExpr)):
        # part 4 (measured 2026-10-22, _progress's `_get_terminal_size()`):
        # a tuple-literal default padded into a call whose param is a
        # synthesized by-value `MojoTuple_*` struct must be the REAL tuple,
        # not the historical null/zero pair. That param's coercion is the
        # list->struct materialization in `_sce_simple_emit`, which reads the
        # list's slots — a NULL list (the old `('int64_t', '0')` padded word)
        # would read from address 0 and the `(MojoList *)((int64_t)0)` cast it
        # required was itself invalid GIMPLE. Lower the literal to its runtime
        # list (the identical representation a `return (80, 24)` uses) and let
        # the coercion materialize the struct. Gated on the struct param so the
        # change cannot disturb the other (already-working) padding sites.
        _pc = _as_cstr(param_ctype) if param_ctype is not None else ''
        if _pc.startswith('MojoTuple_'):
            return gen.lower_expr(_dflt)
        # A tuple of literals is immutable, so a fresh one at the call site is
        # the default object: a callee compiled elsewhere has no cell here.
        if not cxx and isinstance(_dflt, gimple_ctypes.TupleExpr) and _all_literals(_dflt.elements):
            return gen.lower_expr(_dflt)
        return _null_default_pair(param_ctype, int_ctype='int64_t')
    if isinstance(_dflt, gimple_ctypes.IdentExpr) and _dflt.name == 'True':
        return ('int', '1')
    if isinstance(_dflt, gimple_ctypes.IdentExpr) and _dflt.name == 'False':
        return _null_default_pair(param_ctype)
    if isinstance(_dflt, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(_dflt.name):
        # A `None` default on a WORD parameter must pad to a boxed None
        # (`mojo_box_none()`), not the integer 0: `mojo_word_is_none(0)` is FALSE,
        # so a callee that tests `if fix is None` (read_table's `_normalize_fix_read`)
        # fell through to the `else: raise NotImplementedError(fix)` arm and raised
        # with an empty message. An EXPLICIT `None` argument already lowers to
        # `mojo_box_none()`; this makes the OMITTED default agree.
        if not _is_pointer_ctype(param_ctype):
            if cxx:
                return (param_ctype, 'mojo_box_none()')
            # GIMPLE call arguments must be names or constants: the call goes into a temp (the way an
            # explicit `None` argument is lowered), else gcc reports "invalid argument to gimple call".
            return (param_ctype, gen._call_expr('int64_t', 'mojo_box_none', []))
        return _null_default_pair(param_ctype)
    # A default that is a FOLDABLE module-level constant (`factor=BASE`,
    # `hi=LIMIT`). Before this the fallthrough below turned it into 0 —
    # params/34 measured `scale(3)` printing 0 for CPython's 12.
    _cp = _folded_const_default_pair(gen, _dflt, cxx)
    if _cp is not None:
        return _cp
    # A `module.attr` default (`def probe(x, *, g=os.walk)`) is a reference to
    # something this compile cannot resolve: whether `os.walk` was translated
    # into this translation unit at all is a property of the whole import
    # closure, not of the expression. The `('int', '0')` fallthrough below
    # therefore delivered address 0, and a callee that CALLS the parameter
    # called through it — `mojo_fnptr_call_1((void *)0, x)` — a SIGSEGV with
    # exit 139 and no output. Padding 0 is the one answer that is always
    # available and always wrong.
    #
    # So: a stub address, armed with the name. Calling it RAISES a catchable
    # NotImplementedError naming the callable, rather than printing a line and
    # returning 0 — a 0 handed back from `g(x)` is indistinguishable from a
    # real 0 the function could have returned, so every number derived from it
    # was wrong with exit 0 (`probe('/r')` printed `0` where CPython prints a
    # generator object). The raise is inside the stub, so a program that never
    # CALLS the parameter is still completely unaffected, and a program that
    # does can catch it and say so. Same decision, and the same reason, as
    # `mojo_module_not_compiled`: a name that resolved to nothing here.
    #
    # Scoped to MemberExpr on purpose. A bare `IdentExpr` default
    # (`g=some_helper`) has its own arm below.
    if (isinstance(_dflt, gimple_ctypes.MemberExpr)
            and isinstance(_dflt.obj, gimple_ctypes.IdentExpr)):
        _nm = f'{_dflt.obj.name}.{_dflt.member}'
        # A callable the RUNTIME implements (`os.walk`, `glob.glob`,
        # `glob.iglob`) is a real function value: its address, in the
        # int64_t-in/int64_t-out ABI `mojo_fnptr_call_N` dispatches through.
        _rt_fn = _RUNTIME_CALLABLE_VALUES.get(_nm)
        if _rt_fn is not None:
            return ('void *', gen._cast('void *', f"{_rt_fn}"))
        _slit = gen._new_val('char *',
                             gen._intern_string(gimple_ctypes._c_escape(_nm)))
        gen._rt_void('mojo_set_unavailable_callable_name', [_slit])
        return ('void *', gen._rt_call('void *', 'mojo_unavailable_callable_ptr', []))
    # A bare `IdentExpr` default that NAMES THIS MODULE'S GLOBAL
    # (`BASE = 4` then `def scale(x, factor=BASE)`) lowers to an ordinary read
    # of that global, which is exactly what the function BODY would emit for
    # the same name. It used to fall through to the "no value" pair below, so
    # every omitted argument arrived as 0: `scale(3)` printed 0 where CPython
    # prints 12, and `clamp(20)` printed 0 instead of `LIMIT`
    # (params/34). The read is emitted here (not folded to a literal) for the
    # same reason every other default is evaluated at its call site: the
    # value may be a str/float/container, and the global's own C type is what
    # the callee's parameter coercion already expects.
    #
    # The gate is `bare_global_read_plan`, the ONE predicate that decides
    # whether a bare name lowers to a module-global field read, so this arm
    # cannot disagree with the body's own reads. A name that is not a global
    # (a closure variable of the defining scope, an unresolvable builtin)
    # keeps the previous null answer rather than being lowered against a name
    # the call site may not be able to see.
    if isinstance(_dflt, gimple_ctypes.IdentExpr):
        from mojo.middle.module_shared import bare_global_read_plan
        try:
            _wins = bare_global_read_plan(gen, _dflt.name)[0]
        except Exception:
            _wins = False
        if _wins:
            return gen.lower_expr(_dflt)
        if not cxx and names_type_word(gen, _dflt):
            return gen.lower_expr(_dflt)
    return _null_default_pair(param_ctype)

# `module.attr` callables the runtime implements, as function VALUES (the
# `_w` wrappers take and return int64_t words). `glob.glob` and `glob.iglob`
# are the same function here: both answer an eager list.
_RUNTIME_CALLABLE_VALUES = {
    'os.walk': 'mojo_os_walk_w',
    'glob.glob': 'mojo_glob_w',
    'glob.iglob': 'mojo_glob_w',
    'csv.reader': 'mojo_csv_reader_w',
}

# The entries above that are declared as GLOBAL DATA (`void *` variables the
# runtime initializes), not C functions. `runtime/fire_runtime.h`:
# `extern void *mojo_csv_reader_w;` — so a use site must LOAD the word, and
# a file-scope `static void * _funcptr_... = (void *)<name>;` initializer is
# not a constant expression. Every other entry names a real function whose
# address is constant. Membership is spelled out rather than inferred: the
# distinction is a property of the runtime's declaration, which a compile
# cannot see.
_RUNTIME_CALLABLE_DATA_SYMBOLS = frozenset(('mojo_csv_reader_w',))

def _resolve_overload(gen, candidates: list, args: list, kwargs: list | None) -> dict | None:
    """Pick the candidate overload matching a call site's argument count/
    types, from a list of signature dicts as built by the Pass 2b-bis
    registration loop (each: overload_id, param_names, param_ctypes,
    min_arity, max_arity).

    Mirrors real Mojo's observed overload resolution closely enough for
    already-valid, already-typechecked source (which is all this compiler
    ever compiles — genuine ambiguity is a hard error in real Mojo, so a
    real call site should never present one): filter by arity range
    (accounting for default parameters), then by keyword-argument names,
    then score remaining candidates by per-position exact C-type match.
    Only ever calls the side-effect-free `_quick_type` here — the actual
    `lower_expr` (which emits code) happens once, after the caller uses
    the chosen candidate to build the real call.
    """
    if not candidates:
        return None
    kwargs = kwargs or []
    call_arity = len(args) + len(kwargs)
    # Explicit accumulation loops, NOT the original one-line comprehensions
    # (`kwarg_names = [kn for kn, _ke in kwargs]` and
    # `survivors = [c for c in candidates if c['min_arity'] <= call_arity
    # <= c['max_arity'] and all(kn in c['param_names'] for kn in
    # kwarg_names)]`). On the self-hosted compiled path those came back as
    # the garbage non-list 1, so `len(survivors)`/`if not survivors`
    # SIGSEGV'd in mojo_list_len(0x1) while compiling
    # std/collections/dict.mojo (a kwargs method call reaching the
    # 2-candidate overload set). Same comprehension trap family as
    # `''.join(<genexpr>)` / fire_compiler.py's `CallExpr.kwargs` build.
    kwarg_names = []
    for _kn0, _ke0 in kwargs:
        kwarg_names.append(_kn0)
    survivors = []
    for _c0 in candidates:
        # A `**kwargs` parameter absorbs arbitrary keyword names: the
        # by-name filter and the arity upper bound must not decline the
        # candidate for them, or the caller falls back to plain positional
        # lowering and the written keywords are dropped outright while the
        # surplus positionals bind raw into the `*args`/`**kwargs` C slots
        # (`self.add_argument('-h', '--help', action='help', ...)` against
        # `def add_argument(self, *args, **kwargs)` emitted the two strings
        # cast to MojoList*/MojoDict* and dropped action/default/help —
        # the factory pin's next locus after the kwargs-slot fix).
        # min_arity is the only remaining judgment for such a candidate.
        _has_dstar = False
        for _pn0 in _c0['param_names']:
            if _as_str(_pn0).startswith('**'):
                _has_dstar = True
                break
        if _has_dstar:
            if _c0['min_arity'] <= call_arity:
                survivors.append(_c0)
            continue
        if not (_c0['min_arity'] <= call_arity and call_arity <= _c0['max_arity']):
            continue
        _allok = True
        for _kn1 in kwarg_names:
            if _kn1 not in _c0['param_names']:
                _allok = False
                break
        if _allok:
            survivors.append(_c0)
    if not survivors:
        return None
    if len(survivors) == 1:
        return survivors[0]

    # Explicit accumulation loop, NOT `[gen._quick_type(a) for a in args]`
    # — see the `survivors` note above: a list comprehension here can erase
    # to the garbage non-list 1 on the self-hosted path.
    arg_types = []
    for _a1 in args:
        arg_types.append(gen._quick_type(_a1))
    # Keyword args bind by name to whichever positional slot that name
    # occupies in a given candidate; scored per-candidate below since
    # candidates can disagree on where a name falls.
    def _score(cand: dict) -> int:
        score = 0
        # For a `*args` pack candidate, every positional arg at or past
        # pre_star_count is consumed by the pack, not by a fixed param —
        # param_ctypes past that point belongs to necessarily-keyword-only
        # params (Mojo syntax forbids positional args after a `*args`), so
        # comparing a pack-bound arg's type against one of those ctypes at
        # the same flat index is a category error, not a real type match
        # (confirmed: it let DeviceGraphBuilder.add_function's *args-pack
        # overload lose a tie to a same-arity sibling by a coincidental
        # int64_t/int64_t collision at a position that meant nothing).
        _cap = cand['pre_star_count'] if cand.get('has_varargs') else len(arg_types)
        for i, at in enumerate(arg_types):
            if i >= _cap:
                break
            if i < len(cand['param_ctypes']) and cand['param_ctypes'][i] == at:
                score += 1
        for kn, ke in kwargs:
            if kn in cand['param_names']:
                idx = cand['param_names'].index(kn)
                if idx < len(cand['param_ctypes']) and cand['param_ctypes'][idx] == gen._quick_type(ke):
                    score += 1
        return score

    # Explicit max-by-score loop, NOT `max(survivors, key=_score)` — the
    # builtin `max(..., key=...)` form is another self-host lowering
    # hazard alongside the comprehensions above.
    _best = None
    _bestv = None
    for _c3 in survivors:
        _c3v = _score(_c3)
        if _bestv is None or _c3v > _bestv:
            _bestv = _c3v
            _best = _c3
    best = _best
    best_score = _score(best)
    # Same arity, but (when best_score == 0) no candidate's declared param
    # type matched any argument's type at all — our type erasure genuinely
    # can't tell these overloads apart (e.g. two structurally-different
    # Mojo generic types, like Tuple[T,T] and Interval[T], both erasing to
    # int64_t in this codegen's type system today). This used to return
    # None here so the caller would fall back to an unsuffixed call
    # against a "catch-all variadic stub" — but survivors has 2+ entries
    # whenever we reach this point (the len(survivors)==1 case returns
    # above), and gimple_codegen always hash-suffixes a method once it has
    # 2+ overloads, so that stub is never actually defined: the fallback
    # call site links (against -undefined dynamic_lookup) but crashes at
    # dyld resolution the moment it's actually invoked (confirmed via
    # AMDBufferResource/String in build/libmojostdlib.dylib — the "use"
    # side's assumption didn't match what the "generate" side emits).
    # Picking a real, defined candidate deterministically — same
    # first-in-declaration-order rule already used for genuine ties below
    # — is strictly safer: a plausible overload beats a guaranteed crash.
    # Explicit accumulation loop, NOT `[c for c in survivors if
    # _score(c) == best_score]` — same self-hosted comprehension-erasure
    # trap as `survivors`/`arg_types` above.
    ties = []
    for _c2 in survivors:
        if _score(_c2) == best_score:
            ties.append(_c2)
    if len(ties) > 1:
        # Type erasure cannot tell `def __iter__(var self)` from `def
        # __iter__(ref self)` (both are `(Struct *)`), but a call on a
        # receiver that is not consumed (`l.__iter__()`, no `^`) can only mean
        # the non-consuming overload: real Mojo prefers it, and picking the
        # owning one typed `LinkedList.__iter__()`'s result as the
        # `IteratorOwnedType` stub. Explicit loop (self-host: no comprehension).
        _kept = []
        for _c4 in ties:
            if not _c4.get('self_owned'):
                _kept.append(_c4)
        if _kept:
            ties = _kept
    if len(ties) > 1:
        gimple_ctypes._debug_note('ambiguous or type-indistinguishable overload, picking first in declaration order',
                    f"candidates={[c['overload_id'] for c in ties]}")
    return ties[0]

def _pack_kwargs_dict(gen, kwarg_pairs, kwarg_exprs=None) -> str:
    """Build a real MojoDict from a call site's LITERAL keyword arguments,
    for a callee whose `**kwargs` parameter is a concrete `MojoDict *`
    (see _func_kwargs_slot / gen_func's param loop).

    `kwarg_pairs` maps each keyword name to its ALREADY-LOWERED
    (ctype, value) pair — re-lowering here would emit the argument
    expression's side effects a second time.

    `kwarg_exprs` maps each name to the ORIGINAL expression node, when the
    caller still has it. That is what lets the store go through the ONE
    shared dict store (`emit_dict_int_value_store`), whose None/bool arms are
    decided from the EXPRESSION: `None` and `False` both lower to the bare
    word 0, and a nested container lowers to a pointer, so the lowered C type
    alone cannot tell `describe(x=None)` (a `None` slot) from
    `describe(x=0)` (an int slot) or `nested={"k": 0}` (a dict slot) from
    `count=-1`. Without the node, every one of those was stored with
    mojo_dict_set_int: `kwargs.items()` then reported `x 0` / `nested
    <address>` where CPython prints `x None` / `nested {'k': 0}`
    (`funcs/26_kwargs_sorted_items`).

    With no node map (a forwarding dict whose caller did not keep the AST)
    the type-only dispatch below is unchanged: string values go through
    mojo_dict_set_str so the dict's own value type is right (mojo_dict_set_int
    would store the char* as an integer and later read it back as one),
    doubles through mojo_dict_set_double, everything else — ints, pointers —
    through mojo_dict_set_int."""
    d = gen._rt_call('MojoDict *', 'mojo_dict_new', [])
    _val_ty = ''
    _kwp = kwarg_pairs if kwarg_pairs else {}
    _kwx = kwarg_exprs if kwarg_exprs else {}
    for kname in _kwp:
        # Index the (ctype, value) pair, NOT `kt, kv = _kwp[kname]`: on the
        # self-hosted path the 2-tuple unpack lowers `_kwp[kname]` through
        # `mojo_list_get_int` on a slot that can be boxed/garbage → SIGBUS
        # (crash-report bt: `mojo_list_get_int` ← `_pack_kwargs_dict` on a
        # shimless `--dump-full` of an imported struct method's
        # `return Struct(x=.., y=..)`).
        _pair = _kwp[kname]
        kt = _as_str(_pair[0])
        kv = _pair[1]
        _val_ty = kt if not _val_ty or _val_ty == kt else 'int64_t'
        if kname in _kwx:
            # The one store: a str, a None, a bool, a double, a struct and a
            # box-holding word each pick their own setter/kind there.
            gen._emit_dict_int_value_store(
                d, 'char *', f'"{gimple_ctypes._c_escape(kname)}"',
                kt, kv, _kwx[kname])
            continue
        if gimple_ctypes.TypeLattice.is_cstr(kt):
            gen._emit_call('void', '', 'mojo_dict_set_str',
                            [('MojoDict *', d), ('char *', f'"{gimple_ctypes._c_escape(kname)}"'),
                             ('char *', kv)])
        elif gimple_ctypes.TypeLattice.is_double(kt):
            # Not `mojo_dict_set_int`: `_emit_call` would coerce the double to
            # an integer and `run(g, scale=2.5)` would arrive as 2. The slot
            # carries the double kind, which `mojo_dyn_call` also reads to
            # route it to a float register (or refuse it for a plain pointer).
            gen._emit_call('void', '', 'mojo_dict_set_double',
                            [('MojoDict *', d), ('char *', f'"{gimple_ctypes._c_escape(kname)}"'),
                             ('double', kv)])
        else:
            gen._emit_call('void', '', 'mojo_dict_set_int',
                            [('MojoDict *', d), ('char *', f'"{gimple_ctypes._c_escape(kname)}"'),
                             (kt, kv)])
    if _val_ty:
        gen._dict_val_types[d] = _val_ty
    return d

def _param_ctype_at(chosen: dict, index: int):
    """`chosen`'s declared C type for parameter `index`, or None when the
    candidate registration does not carry one (a list/tuple element read on
    the self-hosted path, a candidate built without `param_ctypes`).

    The padding sites hand this to `_default_expr_to_pair` so a "no value"
    default for a POINTER parameter becomes a typed NULL instead of the
    integer 0 that `_emit_call` would coerce into the string `"0"`."""
    try:
        _cts = chosen.get('param_ctypes') or []
    except AttributeError:
        return None
    if not isinstance(_cts, (list, tuple)):
        return None
    # `index` counts `param_names`, which omits the `*args` pack; a
    # `param_ctypes` row that keeps the pack's `MojoList *` slot is one longer,
    # so every parameter after the pack sits one place further on. Read
    # unshifted, `def f(self, a, *args, d=None)` typed `d` as the list.
    at = index
    if chosen.get('has_varargs') and len(_cts) == len(chosen.get('param_names') or []) + 1:
        if index >= chosen['pre_star_count']:
            at = index + 1
    if 0 <= at < len(_cts):
        return _cts[at]
    return None


def _slot_param_names(chosen: dict) -> list:
    """The parameter NAME of each C slot of `chosen`, in the slot order the
    emitted signature uses (self excluded), with the `*args` pack slot named
    `'*'`.

    A candidate's `param_names` omits the star parameter (it is recorded as
    `pre_star_count`, the star's index among the non-self parameters), and
    the padding sites index the signature's slots, which include it. This
    is the one place that splices it back in, so every by-name default
    lookup on a method call reads the same alignment. An empty list when
    the candidate is unknown or carries no names."""
    _names = [_as_str(_n) for _n in (chosen.get('param_names') or [])]
    if not chosen.get('has_varargs'):
        return _names
    # Subscripted, with no `is None` test: `has_varargs` implies a recorded
    # index, and the usual index is 0 (`def f(self, *nodes)`), which a
    # compiled `.get(...) is None` cannot tell from a missing one.
    _pre: int = chosen['pre_star_count']
    return _names[:_pre] + ['*'] + _names[_pre:]


_REF_SCALAR_CSET = frozenset({
    'int64_t', 'int', 'long', 'double', 'float', '_Bool',
    'uint8_t', 'uint16_t', 'uint32_t', 'uint64_t'})


def _ref_scalar_param_ctype(chosen: dict, index: int):
    """The `chosen` candidate's parameter `index` C type when it is a
    REF-SCALAR pointer (part 6 family D piece 2, 2026-10-23) — a read-only
    conv (read/ref/imm) whose declared type is a pointer to a concrete
    scalar — else None. The definition side (funcs_shared._param_ctype) and
    this check answer the same question from opposite ends, so the address-
    of below can never fire against a parameter the signature did not
    actually change. Defensive like `_param_ctype_at`: a candidate built
    without `param_ctypes`/`param_convs` (self-hosted boxed reads) just
    gets the old value-passing behavior."""
    try:
        _cts = chosen.get('param_ctypes') or []
        _convs = chosen.get('param_convs') or []
    except AttributeError:
        return None
    if not isinstance(_cts, (list, tuple)):
        return None
    if not (0 <= index < len(_cts)):
        return None
    ct = _cts[index]
    if not (isinstance(ct, str) and gimple_ctypes.TypeLattice.ends_in_star(ct)):
        return None
    if gimple_ctypes._base_ctype(ct) not in _REF_SCALAR_CSET:
        return None
    if not isinstance(_convs, (list, tuple)) or index >= len(_convs):
        return None
    if not conv_is_read_only(_convs[index]):
        return None
    return ct


def _ref_scalar_lvalue_pair(gen, arg_node, ctype) -> tuple:
    """Lower ONE call-site argument for a ref-scalar parameter: the ADDRESS
    of the argument's own storage. An addressable lvalue — an identifier
    declared in the current function (var_types is the whole declared-name
    table, locals and params) — passes `&name`, which is the whole point:
    the callee reads through it to the caller's variable (test_product's
    Observable increment must reach copy_a/copy_b, measured). Any other
    expression is lowered as a value into a fresh local and THAT local's
    address is passed — real Mojo requires an lvalue here, and the stdlib's
    measured call sites all pass locals, so the box is the honest fallback
    (today's value semantics for that argument, no worse than the old
    by-value param) rather than a guess about a temporary's lifetime."""
    ctype = gimple_ctypes._elem_name(ctype)
    if isinstance(arg_node, IdentExpr) and _elem_name(gen.var_types.get(arg_node.name)):
        cname = (getattr(gen, '_c_names', None) or {}).get(arg_node.name, arg_node.name)
        return (ctype, f'&{cname}')
    at, av = gen.lower_expr(arg_node)
    elem = gimple_ctypes._elem_type(_elem_name(ctype))
    tmp = gen._new_val(elem, av)
    return (ctype, f'&{tmp}')


def _build_call_args_for_candidate(gen, chosen: dict, args: list, kwargs: list | None,
                                   defaults: dict | None = None) -> list:
    """Build the C arg-value list (self excluded) for a resolved struct
    constructor/method overload. When the overload has a `*args` pack
    parameter (chosen['has_varargs']), the params before it are lowered
    positionally, the pack itself is boxed via _lower_varargs_pack, and
    every param after it is necessarily keyword-only (Mojo syntax) so is
    bound by name from kwargs, defaulting to 0 when omitted — the old flat
    by-position scheme had no slot for the pack at all. Otherwise,
    unchanged from before: args lowered positionally, kwargs overlaid by
    name, then zero-padded up to max_arity."""
    kw = dict(kwargs or [])
    if chosen.get('has_varargs'):
        pre_n = chosen['pre_star_count']
        param_names = chosen['param_names']
        # Pre-star params bind positionally first (an actual call-site
        # positional arg wins), then by keyword name, then their real
        # default. The old code only ever consulted `args[:pre_n]` —
        # real Python allows a pre-star param to be passed by KEYWORD
        # too (`def __init__(self, x=None, *args, **kwargs)` called as
        # `f(x=1)`), and when it was, this loop produced NO entry for
        # it at all (not even a placeholder), desyncing the whole
        # trailing arg list by one slot and dropping the value outright
        # — e.g. Lib/calendar.py's `_CLIDemoCalendar(highlight_day=today)`
        # against `def __init__(self, highlight_day=None, *args,
        # **kwargs)` silently lost `today` and emitted one argument too
        # few ("too few arguments ... expected 4, have 3").
        for _a in args:
            if isinstance(_a, UnaryOp) and _as_str(_a.op) in ('*', '**'):
                return gen._bind_varargs_method_spread(chosen, args, kw,
                                                       defaults or {})
        out = []
        for _i in range(pre_n):
            if _i < len(args):
                out.append(gen.lower_expr(args[_i]))
                continue
            _pname = param_names[_i] if _i < len(param_names) else None
            if _pname is not None and _pname in kw:
                out.append(gen.lower_expr(kw.pop(_pname)))
                continue
            _dflt = (defaults or {}).get(_pname) if _pname else None
            _pct = _param_ctype_at(chosen, _i)
            out.append(gen._default_expr_to_pair(_dflt, param_ctype=_pct))
        out.append(gen._lower_varargs_pack(args[pre_n:]))
        # Post-star params are necessarily keyword-only (Python/Mojo
        # syntax). A `**kwargs` slot among them is a real MojoDict*
        # param — pack every keyword arg left unconsumed by the
        # pre-star binding above and by other named post-star params
        # into it (mirrors the non-varargs branch below), instead of
        # always leaving it null.
        for _pi, pname in enumerate(param_names[pre_n:]):
            if pname.startswith('**'):
                continue
            if pname in kw:
                out.append(gen.lower_expr(kw.pop(pname)))
            else:
                # A keyword-only parameter left unbound takes its OWN recorded
                # default, by name — `def m(self, *extra, need=222)` called as
                # `m(7)` must pass 222, not a blanket 0 (the same rule the
                # ordinary branch below applies). Padded against its DECLARED
                # type too: see `_default_expr_to_pair`'s `param_ctype`, where
                # an integer 0 for a pointer parameter is the string "0".
                _pct2 = _param_ctype_at(chosen, pre_n + _pi)
                out.append(gen._default_expr_to_pair(
                    (defaults or {}).get(pname), param_ctype=_pct2))
        if any(pn.startswith('**') for pn in param_names[pre_n:]):
            out.append(('MojoDict *', gen._pack_kwargs_dict(
                {_kn: gen.lower_expr(_kv) for _kn, _kv in kw.items()})))
        return out
    # PART 6 (2026-10-23, family D piece 2): a ref-scalar parameter (the
    # caller passes the ADDRESS of its own variable — see
    # _ref_scalar_param_ctype) takes the lvalue box instead of a value.
    # Every other argument goes through the shared `*t`-expanding builder.
    out = []
    for _ai, _an in enumerate(args):
        _rct = _ref_scalar_param_ctype(chosen, _ai)
        if _rct is not None:
            out.append(_ref_scalar_lvalue_pair(gen, _an, _rct))
        else:
            out.extend(gen._lower_call_args([_an]))
    # A `**kwargs` parameter is a concrete `MojoDict *` (see
    # _gen_struct_method's param loop), so literal keyword arguments at
    # the call site must be PACKED into a real dict. Otherwise the
    # zero-padding below filled that slot with `(MojoDict *)0` and every
    # `**kwargs` field read a null dict — the compiled-path half of the
    # `for fname in pat.fields:` failure (A5-BUG.md section 1).
    _kw_idx = -1
    for _i, _pn in enumerate(chosen['param_names']):
        if _pn.startswith('**'):
            _kw_idx = _i
            break
    for idx, pname in enumerate(chosen['param_names']):
        if pname not in kw:
            continue
        # A keyword binding past the last lowered positional arg must fill
        # every SKIPPED intermediate param with ITS OWN declared default,
        # not a blanket 0 — `Derived(b=99)` against `(a=1, b=2, c=3)` was
        # emitting a=0 (see CODEGEN_keyword_only_ctor_call_skips_earlier_
        # default.md). No-default params still fall back to 0 here via
        # _default_expr_to_pair(None).
        while len(out) <= idx:
            _fill = len(out)
            out.append(gen._default_expr_to_pair(
                (defaults or {}).get(chosen['param_names'][_fill]),
                param_ctype=_param_ctype_at(chosen, _fill)))
        _rct = _ref_scalar_param_ctype(chosen, idx)
        out[idx] = (_ref_scalar_lvalue_pair(gen, kw[pname], _rct) if _rct is not None
                    else gen.lower_expr(kw[pname]))
    if _kw_idx >= 0:
        _named = set(chosen['param_names'])
        _rest = {}
        for _kn in kw:
            if _kn not in _named:
                _rest[_kn] = gen.lower_expr(kw[_kn])
        while len(out) <= _kw_idx:
            _fill2 = len(out)
            out.append(gen._default_expr_to_pair(
                (defaults or {}).get(chosen['param_names'][_fill2]),
                param_ctype=_param_ctype_at(chosen, _fill2)))
        out[_kw_idx] = ('MojoDict *', gen._pack_kwargs_dict(_rest))
    # Pad up to max_arity, but never past the real parameter count — for a
    # `*args` overload max_arity is `float('inf')` (which the varargs
    # branch above already `return`ed for, but `chosen['has_varargs']` can
    # read falsy on the self-hosted path so a varargs candidate can still
    # arrive here; an unguarded `while len(out) < inf` then never
    # terminated — a hard hang, e.g. `MOJO_NO_SHIM=1 ./mojoc --dump
    # fire_compiler.py`).
    _pn_count = len(chosen['param_names'])
    _max_ar = chosen['max_arity']
    while len(out) < _pn_count and len(out) < _max_ar:
        _tail = len(out)
        _dflt = (defaults or {}).get(chosen['param_names'][_tail])
        out.append(gen._default_expr_to_pair(
            _dflt, param_ctype=_param_ctype_at(chosen, _tail)))
    return out

def user_dunder_repr_owner(gen, struct_name: str, prefer):
    """The first dunder in `prefer` that `user_dunder_repr_call` calls for
    this struct, or None when it defines none registered as returning
    `char *`. The SAME walk `user_dunder_repr_call` makes, so a caller that
    needs to know WHICH dunder answered (to decide ownership of its result)
    cannot disagree with the call it is describing.
    """
    # Not `... .get(struct_name) or ()`: the two arms are a SET and a tuple,
    # and the compiled compiler typed the local from the join of the two --
    # a list, so `'__repr__' in _have` searched the set as a list and no user
    # `__repr__` was ever called. One container kind, whatever the lookup
    # answered.
    _have = gen._struct_method_names.get(struct_name)
    if not _have:
        _have = set()
    for _dunder in prefer:
        if _dunder not in _have:
            continue
        _csym = gen._struct_method_csym(struct_name, _dunder, '')
        if (not gimple_ctypes.TypeLattice.is_cstr(gen.func_return_types.get(_csym))):
            continue
        return _dunder
    return None


def user_dunder_repr_call(gen, struct_name: str, ctype: str, cval: str, prefer,
                          owned: bool = False):
    """`char *` expression calling a struct RECEIVER'S OWN `__repr__` /
    `__str__`, or None when it defines neither (or the one it defines is not
    registered as returning `char *`).

    THE shared dunder lookup for both spellings that have one, so they
    cannot disagree about which dunder wins: `_repr_value` (`repr(x)`, `%r`)
    passes `('__repr__',)` and `_stringify_value` (`str(x)`, `%s`, and every
    f-string interpolation) passes `('__str__', '__repr__')` — CPython's own
    order for `str`, which prefers `__str__` and falls back to `__repr__`
    before the default object repr.

    `cval` is materialized as a local of `ctype` first, because the emitted
    NULL check needs it twice.

    `owned` says the caller takes ownership of the result (it will free the
    temp it gets back). The dunder's own result is owned only when the
    caller has proven it (`_repr_owned_by_callee`), and then the NULL arm must
    be owned too, so it is a `strdup` of "None" rather than the shared literal.

    Returns None rather than a fallback expression: the caller then keeps its
    OWN pre-existing lowering for the no-dunder case (the generated field
    dump, `mojo_repr_obj`), which is what makes this a strict improvement —
    it can only replace a wrong answer with a right one.

    Deliberately conservative, exactly as `_repr_value`'s own copy of this
    logic was: every condition is one "we know this is right" — a struct
    this compile registered, a method it actually emitted, a return type it
    actually registered as `char *` — and anything unproven falls through.
    """
    _local = gen._ensure_local(ctype, cval)
    _dunder = user_dunder_repr_owner(gen, struct_name, prefer)
    if _dunder is None:
        return None
    _csym = gen._struct_method_csym(struct_name, _dunder, '')
    # Same null semantics the generated field-dump has: a NULL object
    # reprs as "None" rather than crashing. Interned through
    # `_intern_string` because a bare `"None"` literal is not a GIMPLE
    # r-value (see its own docstring).
    _none = gen._intern_string('None')
    if owned:
        # Both arms must hand back memory the caller owns: the literal is
        # static storage, so the NULL arm copies it.
        _else = lambda: gen._call_expr('char *', 'strdup', [('char *', _none)])
    else:
        _else = _none
    # The select is real control flow, not a `(cond ? call : lit)`
    # expression: gcc `-fgimple` rejects the parenthesized conditional
    # and the call-armed ternary alike. The call stays LAZY — `then_val`
    # is a thunk `_select_val` invokes inside the taken block only, so
    # a NULL receiver still reprs as "None" without ever calling the
    # user's dunder. (A value passed here would be emitted eagerly,
    # ahead of the branch, and would run the dunder on NULL.)
    return gen._select_val('char *', ctype, _local,
                           lambda: gen._call_expr('char *', _csym,
                                                  [(ctype, _local)]),
                           _else)


# Frame attributes that are plain stored words on the frame record, and their runtime ids
# (fire_runtime.c mojo_frame_get_attr / mojo_frame_set_attr / mojo_frame_del_attr). One table
# for the read, store and `del` lowerings, so the three cannot disagree about an id.
FRAME_SETTABLE_IDS = {'f_trace': 0, 'f_trace_lines': 1, 'f_trace_opcodes': 2}


def is_sys_audit_call(func_node, sys_bound: bool) -> bool:
    """True when a call's callee is `sys.audit` (the `audit` member of the
    `sys` module object).

    Shared by both lowerings of the call: the ordinary GIMPLE path
    (emit_calls.py) and the generator/coroutine C++ body path (cpp_core.py),
    so the rule for what counts as `sys.audit` lives in one place. The
    module-binding question is the caller's, because the two paths resolve a
    bare name differently (imported-symbol table vs. the body model's
    declared locals), and `sys_bound` carries that answer in.

    The lowering both paths share: this runtime installs no audit hooks, so
    an audit event has no observable effect. The call evaluates its arguments
    for their side effects and yields 0."""
    return (isinstance(func_node, MemberExpr)
            and _as_str(func_node.member) == 'audit'
            and isinstance(func_node.obj, IdentExpr)
            and sys_bound)


def _py_box_expr(gen, node):
    """Does this expression STATICALLY produce a PythonObject box word?

    Returns (is_box, holds_double_bits) for the box-binform dispatch
    (2026-10-21 part 4, further, test_python_object): a binary op is
    routed to the runtime's boxed-word class checks only when at least
    one operand is provably a box, so ordinary int64 arithmetic in every
    other file keeps its exact lowering. The shapes:

    - `PythonObject(...)` — the constructor itself; the DOUBLE-BITS flag
      is set when its argument is a float literal (`PythonObject(0.123)`
      stores the IEEE pattern, not a value).
    - an IdentExpr local recorded in `gen._pybox_vars` — the recording
      sites (emit_stmts) are the `var x = PythonObject(...)` declaration
      and every assignment whose value is itself a box expression, so
      `c = a / b; c / 2` stays tracked (a truediv result is always double
      bits and lands in `gen._pybox_double_vars` too).
    - a BinaryOp/UnaryOp whose operand is a box — box arithmetic and
      unary ops produce boxes (`-a` on a box is a box).
    """
    if node is None:
        return False, False
    tn = type(node).__name__
    if tn == 'CallExpr':
        f = getattr(node, 'func', None)
        args = getattr(node, 'args', None) or ()
        if (type(f).__name__ == 'IdentExpr' and f.name == 'PythonObject'
                and len(args) == 1):
            a = args[0]
            dbl = (type(a).__name__ == 'FloatLiteral'
                   or (type(a).__name__ == 'IntLiteral'
                       and isinstance(getattr(a, 'value', None), float)))
            return True, dbl
    if tn == 'IdentExpr':
        if node.name in getattr(gen, '_pybox_vars', ()):
            return True, node.name in getattr(gen, '_pybox_double_vars', ())
        return False, False
    if tn == 'BinaryOp':
        lb, ld = _py_box_expr(gen, getattr(node, 'left', None))
        rb, rd = _py_box_expr(gen, getattr(node, 'right', None))
        if lb or rb:
            return True, (getattr(node, 'op', None) == '/') or ld or rd
        return False, False
    if tn == 'UnaryOp':
        return _py_box_expr(gen, getattr(node, 'operand', None))
    return False, False


# Binary operator -> the dunder a user struct defines for it.
_STRUCT_OP_DUNDER = {
    '+': '__add__', '-': '__sub__', '*': '__mul__', '/': '__truediv__',
    '//': '__floordiv__', '%': '__mod__', '**': '__pow__', '&': '__and__',
    '|': '__or__', '^': '__xor__', '<<': '__lshift__', '>>': '__rshift__',
}


def _struct_operator_receiver(gen, op: str, left_node, aug: bool) -> str | None:
    """The user struct whose operator method `left_node OP right` calls, or None.

    A struct pointer on the left whose OWN methods include the operator's dunder
    (`__itruediv__` for `/=` when `aug`, else `__truediv__`) is that method call,
    not integer arithmetic on the pointer (`result /= part` in
    std/pathlib/path.mojo was `(int64_t)result / part`, a pointer divided by a
    string). Skipped inside a DUNDER method of the same struct: the stdlib's
    builtin scalar wrappers (`Int`, `Scalar`, ...) implement their dunders with
    raw arithmetic on `self` -- the boxed-scalar convention the cast further down
    serves -- and dispatching there would recurse into the method being defined."""
    dunder = _STRUCT_OP_DUNDER.get(op)
    if dunder is None:
        return None
    if aug:
        dunder = '__i' + dunder[2:]
    qt = _as_str(gen._quick_type(left_node))
    if not gimple_ctypes.TypeLattice.ends_in_star(qt) or (gimple_ctypes.TypeLattice.is_voidp(qt) or gimple_ctypes.TypeLattice.is_list(qt) or gimple_ctypes.TypeLattice.is_cstr(qt) or gimple_ctypes.TypeLattice.is_dict(qt) or gimple_ctypes.TypeLattice.is_str(qt) or gimple_ctypes.TypeLattice.is_set(qt)):
        return None
    sname = gimple_exprtypes._struct_name_of(qt)
    if sname not in gen.struct_field_types:
        return None
    if dunder not in gen._struct_method_names.get(sname, ()):
        return None
    if _as_str(getattr(gen, 'current_func_name', '')).startswith(sname + '___'):
        return None
    return dunder

"""Shared middle-end extracted from gimple_gen_resolve.py.

These helpers perform AST analysis / name+type resolution with no
C/GIMPLE emission. The original module keeps the emission paths and
imports this module for the shared pieces.
"""
from __future__ import annotations

from __future__ import annotations
import os
import re
import determinism_trace as _dtrace
from fire_compiler import IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral, EllipsisLiteral, NoneLiteral, IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr, SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr, ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension, VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt, ReturnStmt, RaiseStmt, BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt, ImportStmt, FromImportStmt, IfStmt, WhileStmt, ForStmt, FunctionDef, TryStmt, WithStmt, ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt, GlobalStmt, NonlocalStmt, DelStmt, MatchStmt, StructDef, TraitDef, YieldExpr, YieldFromExpr, AwaitExpr, _as_str, _as_list, _as_dict, _sms_key, _as_assignstmt_node, _as_vardecl_node, _as_multiassignstmt_node
import regex_compile
from fire_compiler import _pair_key, _as_set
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
from mojo.middle.types import (  # underscore names: `import *` won't carry these
    _struct_value_codes, _struct_slot_kinds, _struct_elem_ctype,
    _SCALAR_FLOAT_TYPES, _LIBM_FN_RETVALS, _BUILTIN_RET_CTYPES,
    _body_builds_struct_tuple, _BUILTIN_SCALAR_RET_CTYPES,
)
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _elem_name, _var_spelling
from mojo.middle.types import _var_put, _var_setdefault
import mojo.middle.comptime as comptime_eval
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
# The one literal-`None` predicate lives in exprtypes; this module's
# `_is_none_literal` name is kept for its importers (emit_methods, emit_resolve).
from mojo.middle.exprtypes import is_none_literal_expr


def _is_none_literal(e) -> bool:
    """The literal-`None` predicate, a real definition rather than the renamed import
    `from ... import is_none_literal_expr as _is_none_literal`: the self-hosted compiler
    does not resolve a RENAMED import, so that name became the weak "unavailable in
    compiled mode" stub returning 0 and every `gen._is_none_literal(...)` answered False
    (`None in xs`, `xs.index(None)`, `d[None]`, ...)."""
    return is_none_literal_expr(e)

# Bound-name walk lives in the light mojo.middle.boundnames module (formal
# imports that directly; this file re-exports so emit_resolve's
# `from mojo.middle.resolve_shared import _lbn_walk` keeps working).
from mojo.middle.boundnames import _lbn_target_names, _lbn_walk

def _closure_value_locals(gen, body: list) -> dict:
    """Map local name → 'MojoBoundMethod *'/'void *' for the locals of a
    function body that are assigned a nested-function (closure) VALUE
    (`var f = inner`, `f = inner`), resolved from the closure's capture
    shape (a capturing closure is a MojoBoundMethod*, a non-capturing
    one a bare function pointer — see _lower_IdentExpr's closure-value
    materialization). Used to seed return-type inference so it can see
    through a local alias (`def make_both(): var f = inner; return f`),
    which `_infer_local_var_types` can't (that pass never scans VarDecl
    and runs before `_all_closures` is populated)."""
    result: dict = {}

    def _walk(stmts: list):
        for st in stmts:
            # NB: keep the target-name / value pair off local vars that get
            # a `None` initializer — the self-hosted backend types those
            # `int`, which truncates the char*/AST-node pointer and makes
            # the `isinstance(val, IdentExpr)` tag read segfault. Route
            # straight through a helper whose params usage-infer to pointers.
            if isinstance(st, gimple_ctypes.AssignStmt) and isinstance(st.target, gimple_ctypes.IdentExpr):
                _record_closure_alias(gen, result, st.target.name, st.value)
            elif (isinstance(st, gimple_ctypes.VarDecl) and isinstance(st.name, str)
                    and ',' not in st.name and st.value is not None):
                _record_closure_alias(gen, result, st.name, st.value)
            if isinstance(st, gimple_ctypes.FunctionDef):
                continue
            for attr in ('then_body', 'else_body', 'body', 'finally_body'):
                sub = getattr(st, attr, None)
                if isinstance(sub, list):
                    _walk(sub)
            for _eb_cond, _eb_body in (getattr(st, 'elifs', None) or []):
                _walk(_eb_body)
            for _h in (getattr(st, 'handlers', None) or []):
                hb = getattr(_h, 'body', None)
                if isinstance(hb, list):
                    _walk(hb)

    _walk(body)
    return result

def _struct_unpack_elem_ctype(gen, call, index):
    """C type of `struct.unpack(fmt, ...)[index]`, or None if `call` is not a
    statically-formattable struct unpack (or the index is not a literal).

    Only the module-level `struct.unpack` / `struct.unpack_from` form is
    answered here: its format is an argument, so it is statically
    available. The bound instance form (`s = struct.Struct(fmt)`; then
    `s.unpack(buf)`) keeps the emitter's `gen._struct_formats` lookup,
    which needs a resolved handle value and is not a pre-pass question —
    so that shape stays on the `int64_t` fallback here and is still typed
    correctly at the emission site that can actually see the handle.
    Per-slot kinds come from `_struct_slot_kinds` when the index is a
    literal, else the uniform `_struct_elem_ctype`.
    """
    if not isinstance(call, gimple_ctypes.CallExpr):
        return None
    fn = call.func
    fmt_node = None
    if (isinstance(fn, gimple_ctypes.MemberExpr)
            and isinstance(fn.obj, gimple_ctypes.IdentExpr) and fn.obj.name == 'struct'
            and fn.member in ('unpack', 'unpack_from')):
        fmt_node = call.args[0] if call.args else None
    if fmt_node is None:
        return None
    codes = _struct_value_codes(gen._try_const_fold_str(fmt_node))
    if not codes:
        return None
    if isinstance(index, gimple_ctypes.IntLiteral):
        try:
            return _struct_slot_kinds(codes)[int(index.value)]
        except (IndexError, ValueError):
            return None
    return _struct_elem_ctype(codes)


def _ospath_part_ctype(gen, call):
    """C type of one part of a statically-known `os.path` split, or None.

    `os.path.splitext` / `split` / `splitdrive` / `splitroot` return a
    tuple/list of string parts — the lowering appends `char *` slots
    (`int64_t_splitext` and friends). So both spellings that read one part
    have ONE statically known element type:

      * a subscript: `os.path.splitext(path)[1]`
      * a tuple unpack: `_, ext = os.path.splitext(path)`

    Answering it here keeps the two consumers from each owning a copy of
    the same fact. Without it, the unpack scan fell to its unknown
    `int64_t` storage default, so `_get_format`'s `ext` was `int64_t` in
    the local table while the body declared it `char *` — and return
    inference (`ext[1:]`) then flipped between `int64_t` and `char *`
    across passes, so the call site could allocate an `int64_t` temp for a
    function the definition emitted as `char *` (gcc: "assignment to
    'int64_t' from 'char *'").

    A BYTES argument yields bytes parts, whose element kind the lowering
    leaves unrecorded — a word of unknown kind, same as the subscript arm
    has always answered.
    """
    if not isinstance(call, gimple_ctypes.CallExpr):
        return None
    fn = call.func
    if not (isinstance(fn, gimple_ctypes.MemberExpr)
            and isinstance(fn.obj, gimple_ctypes.MemberExpr)
            and isinstance(fn.obj.obj, gimple_ctypes.IdentExpr)
            and _as_str(fn.obj.obj.name) == 'os'
            and _as_str(fn.obj.member) == 'path'
            and _as_str(fn.member) in ('splitext', 'split', 'splitdrive',
                                       'splitroot')):
        return None
    if (fn.member in ('split', 'splitext') and call.args
            and gimple_ctypes.TypeLattice.is_bytes(
                gen._quick_type(call.args[0]))):
        return 'int64_t'
    return 'char *'


def _operand_is_dict(gen, node, t: str, v=None) -> bool:
    """Is this operand's value a DICT, on more evidence than its C type?

    The C type answers `int64_t` for a boxed pointer as readily as for an
    integer, so "is it a dict" is a separate question whenever the container
    was stored through the boxing convention — which is the case for every
    module-level global and for every parameter. Each signal below is one this
    codegen populates only for a dict, so any of them is positive evidence and
    none of them is a guess:

      * `t == 'MojoDict *'` — not boxed at all.
      * the node is a `{...}` LITERAL — nothing to be uncertain about, and
        `_quick_type`'s own docstring's reason for not listing `DictExpr`
        generally (guessing wrong launders a container through a scalar slot)
        does not apply to a literal whose type is not a guess.
      * `_actual_types[n] == 'MojoDict *'` — the boxed-pointer tracking has
        already recovered the real pointer type for this name.
      * `n` has a `_dict_val_types` entry — that table is keyed by DICTS, and
        an `int64_t` there means "a dict whose values are integers", not "an
        integer" (see `_lower_dict_literal`). Its whole-program half is
        `_global_dict_val_types`, which Phase 1.7 fills only from a global
        bound to a dict literal / `dict(...)` / a `dict[K, V]` annotation.
      * `node.name` is a PARAMETER of the function being emitted that every
        visible call site handed a dict — `_param_dict_val_obs` is populated
        only from arguments the call-site scan proved were dicts, so an entry
        for this function's own parameter is that proof. Read here, and only
        here, for the container KIND; the table's primary meaning stays the
        dict's VALUE type.

    Two names are consulted when both are available and different: `v`, the
    already-lowered C expression (a module global lowers to a fresh `_tN`
    temp, which is the name `_actual_types` is keyed by), and the source-level
    `node.name` (which is what the whole-program tables are keyed by, and what
    pre-lowering callers like `_quick_type` have).

    Deliberately a predicate about ONE operand. Deciding whether `a | b` is a
    `dict.__or__` needs BOTH answers, and that conjunction is the caller's, so
    this cannot be misread as "this expression is a union"."""
    if gimple_ctypes.TypeLattice.is_dict(t):
        return True
    if isinstance(node, gimple_ctypes.DictExpr):
        return True
    names = []
    if isinstance(v, str):
        names.append(v)
    if isinstance(node, gimple_ctypes.IdentExpr):
        _nm = _as_str(node.name)
        if _nm not in names:
            names.append(_nm)
    for _n in names:
        if gimple_ctypes.TypeLattice.is_dict(
                (getattr(gen, '_actual_types', None) or {}).get(_n)):
            return True
        if _n in (getattr(gen, '_dict_val_types', None) or {}):
            return True
    if isinstance(node, gimple_ctypes.IdentExpr):
        _cf = _as_str(getattr(gen, 'current_func_name', '') or '')
        _obs = getattr(gen, '_param_dict_val_obs', None) or {}
        if _as_str(node.name) in (_obs.get(_cf) or {}):
            return True
    return False


def _module_attr_call_return_type(gen, node):
    """Return ctype of `m.f(...)` where `m` is a bare-import module binding
    (`import m` / `import m as a`), or None when it cannot be said.

    `_quick_type` used to have no answer for this callee shape, so a
    consumer that infers (a module-scope global, or the enclosing function's
    return type) fell to the `int64_t` default and a `str` printed as its
    pointer. The answer is the DEFINING unit's published return type
    (`_home_def_return_type`, keyed by the sibling's module qualifier — the
    same store `_func_csym` mirrors from for the call's own lowering), and
    only for the shapes that are already trusted: a plain scalar default
    must stay the default. Keyed by (module, member) and gated on the
    receiver being a registered module alias, so a method called `which` on
    a struct is never typed by a module function of that name.

    `mod.ClassName(...)` is a CLASS CONSTRUCTOR, not a module function: the
    lowering (`_lower_method_call`'s qualified-constructor arm) builds the
    real struct through `_ctor_cname_via_module`, so the value's C type is
    that struct pointer. Without this row the estimator answered the
    `int64_t` default, and a module global bound to the constructor
    (`q = a.Queue()`) was DECLARED `int64_t`: every later `q.add(...)` read a
    word receiver and the int-word method dispatch coerced it to `MojoSet *`
    by the method NAME, freeing a word that was never a set (exit 134; see
    the S3-methods Status entry in doc/TYPE_SOLVER.md). The class test is
    the same one the lowering's constructor arm uses, so the two agree by
    construction; the C name is the lowering's own spelling, so a class that
    collided with a same-named one in another module still matches.
    """
    f = node.func
    if not isinstance(f.obj, gimple_ctypes.IdentExpr):
        return None
    name = _as_str(f.obj.name)
    if name not in getattr(gen, '_module_alias_names', ()):
        return None
    # Use-site import: `funcs_shared` is the tier that owns class/home
    # resolution, and importing it at this module's top level would be a
    # middle-tier cycle (see this module's header comment).
    from mojo.middle.funcs_shared import (
        _ctor_cname_via_module, module_member_is_struct)
    if module_member_is_struct(gen, name, _as_str(f.member)):
        _cls = _as_str(_ctor_cname_via_module(gen, name, _as_str(f.member)))
        if _cls in (getattr(gen, 'struct_field_types', None) or {}):
            return _cls + ' *'
    info = gen.imported_symbols.get(name)
    ref = info.get('module') if isinstance(info, dict) else None
    try:
        _exps, qual = gen._local_sibling_module_exports(ref or name)
    except Exception:
        return None
    if qual is None:
        return None
    ret = gen._home_def_return_type_of(qual, _as_str(f.member))
    if isinstance(ret, str) and (gimple_ctypes.TypeLattice.is_set(ret) or gimple_ctypes.TypeLattice.is_dict(ret) or gimple_ctypes.TypeLattice.is_cstr(ret) or gimple_ctypes.TypeLattice.is_list(ret)):
        return ret
    return None


# String methods that answer a `bool` whatever their arguments are.
_STR_PREDICATE_METHODS: dict[str, bool] = {
    'startswith': True, 'endswith': True, 'isdigit': True, 'isalpha': True,
    'isalnum': True, 'isspace': True, 'isupper': True, 'islower': True,
    'isidentifier': True, 'isnumeric': True, 'isdecimal': True,
}


def _and_or_operand_type(gen, node) -> str:
    """The C type the RIGHT operand of an `and` / `or` will lower to, asked
    before it is lowered: `_quick_type`, except that the call shapes whose
    result is certainly a `bool` say `_Bool`.

        args and hasattr(args[-1], 'op')
        lines and lines[-1].endswith(':')

    `_quick_type` calls both an unknown word. The `and` / `or` lowering then
    kept the LEFT operand's pointer type for the result and stored the bool
    into it -- `(MojoList *)1` when the test was true, and the next truth
    test ran `mojo_list_len` on that address. With `_Bool` here the lowering
    takes its bool-merge path. Both the lowering (`_lower_BinaryOp`) and
    `_quick_type`'s own `and` / `or` rule ask this, so they agree."""
    qt: str = _as_str(gen._quick_type(node))
    if gimple_ctypes.TypeLattice.is_bool(qt):
        return qt
    if isinstance(node, gimple_ctypes.CallExpr):
        fn = node.func
        if (isinstance(fn, gimple_ctypes.IdentExpr) and _as_str(fn.name) == 'hasattr'
                and not gen._locally_binds_name('hasattr')):
            return '_Bool'
        # `getattr(x, 'flag', False)`: a flag read. Left a word, `xs or
        # getattr(...)` kept the list's type and stored the bool 1 into it, and
        # the truth test ran `mojo_list_len` on address 1.
        if (isinstance(fn, gimple_ctypes.IdentExpr) and _as_str(fn.name) == 'getattr'
                and len(node.args) == 3
                and isinstance(node.args[2], gimple_ctypes.BoolLiteral)
                and not gen._locally_binds_name('getattr')):
            return '_Bool'
        if (isinstance(fn, gimple_ctypes.MemberExpr)
                and _as_str(fn.member) in _STR_PREDICATE_METHODS
                and gimple_ctypes.TypeLattice.is_cstr(_as_str(gen._quick_type(fn.obj)))):
            return '_Bool'
        # `Class.method(...)` / `module.Class.method(...)`: a classmethod or
        # staticmethod whose return the compile has registered as `_Bool`
        # (`TypeLattice.is_dict(t) -> bool`). `_quick_type` answers the unknown
        # word for this callee shape (its struct-method arm wants an INSTANCE
        # receiver), so `xs and TypeLattice.is_dict(t)` kept the LEFT operand's
        # list type and stored the bool into it -- the next truth test ran
        # `mojo_list_len` on `(MojoList *)1`. Resolved exactly as that arm
        # resolves a struct method: the class's registered signatures, then the
        # mangled C symbol's return, then the bare `<Class>_<method>` key. The
        # owner must be a registered struct (a class), so an instance attribute
        # can never match.
        if isinstance(fn, gimple_ctypes.MemberExpr):
            _own = fn.obj
            _cn = ''
            if isinstance(_own, gimple_ctypes.IdentExpr):
                _cn = _as_str(_own.name)
            elif isinstance(_own, gimple_ctypes.MemberExpr):
                _cn = _as_str(_own.member)
            _cm = _as_str(fn.member)
            if _cn and _cn in gen.struct_field_types:
                _crt = ''
                if (_cn + '_' + _cm) in gen.func_return_types:
                    _crt = _as_str(gen.func_return_types[_cn + '_' + _cm])
                _ckey = _sms_key(_cn, _cm)
                if not _crt and _ckey in gen._struct_method_signatures:
                    _cands = gen._struct_method_signatures[_ckey]
                    _oid = ''
                    if len(_cands) == 1:
                        _oid = _as_str(_cands[0].get('overload_id', '') or '')
                    _mang = _as_str(gen._struct_method_csym(_cn, _cm, _oid))
                    if _mang in gen.func_return_types:
                        _crt = _as_str(gen.func_return_types[_mang])
                if _crt and gimple_ctypes.TypeLattice.is_bool(_crt):
                    return '_Bool'
    return qt


def _qt_mixed_container_name(gen, name) -> bool:
    """Is `name` bound to more than one distinct container kind in the
    current function (`t = [buf]; t = b"".join(t)`)? Inline scan over
    this function's bindings: `mixed_container_locals` lives in the
    backend tier this module cannot import, and its cache is not yet
    populated when return-type inference runs. Reentrancy-guarded: the
    scan quick-types binding values, which may slice the same name."""
    _scanning = getattr(gen, '_qt_slice_scan_names', None)
    if _scanning is None:
        _scanning = set()
        gen._qt_slice_scan_names = _scanning
    if name in _scanning:
        return False
    _mkinds = set()
    _scanning.add(name)
    try:
        for _mn in gimple_exprtypes._walk_own_body(getattr(gen, '_cur_func_body', None) or []):
            if (isinstance(_mn, gimple_ctypes.AssignStmt)
                    and isinstance(_mn.target, gimple_ctypes.IdentExpr)
                    and _as_str(_mn.target.name) == name):
                _mqt = gen._quick_type(_mn.value)
                if _mqt in gimple_ctypes._CONTAINER_KIND_TYPES:
                    _mkinds.add(_mqt)
    finally:
        _scanning.discard(name)
    return len(_mkinds) > 1


def _quick_type(gen, node) -> str:
    """Estimate the C type of an expression without emitting code — a SPELLING.

    Chokepoint guard, like `_new_temp`: the estimator's branches can return a
    `Type` (stage 4's `join` answers the left `Type` when both sides are the
    same object, and a table read can hand one back), while every caller
    treats the answer as C-type TEXT (`ctype[:-2]`, `+ ' *'`, dict keys). One
    wrapper keeps the `-> str` contract true instead of patching each caller.
    """
    return gimple_ctypes._elem_name(_quick_type_raw(gen, node))


def _quick_type_raw(gen, node) -> str:
    """Estimate C type of an expression without emitting code."""
    if isinstance(node, gimple_ctypes.IntLiteral):    return 'int64_t'
    if isinstance(node, gimple_ctypes.FloatLiteral):  return 'double'
    if isinstance(node, gimple_ctypes.BoolLiteral):   return '_Bool'
    if isinstance(node, gimple_ctypes.StringLiteral):
        return 'MojoBytes *' if getattr(node, 'is_bytes', False) else 'char *'
    if isinstance(node, gimple_ctypes.TstringLiteral):
        # In Mojo source a t-string lowers to rendered text (char *); only
        # Python source lowers it to a PEP 750 Template object. Without this
        # arm the estimator defaulted an untyped container slot to int64_t, so
        # a `t.strings` read was typed as a word and a container holding one
        # appended the pointer bits as an integer.
        if not gimple_ctypes.is_python_source(gen):
            return 'char *'
        return 'MojoTStrTemplate *'
    if isinstance(node, gimple_ctypes.IdentExpr):
        if node.name in gen.var_types:
            # `var_types` holds the `Type` (stage 4 W2); a string can still be
            # written by a closure scope merge, and every caller of this
            # estimator treats the answer as text, so read the spelling.
            return gimple_ctypes._elem_name(gen.var_types[node.name])
        if node.name == '__file__':
            # Mirrors _lower_IdentExpr's own '__file__' case, which always
            # yields a char* interned literal ("<bootstrap>") — without
            # this, the estimator guessed int64_t and mis-typed consumers
            # that consult it BEFORE lowering (e.g.
            # _lower_opaque_ctor's single-char*-arg identity passthrough).
            return 'char *'
        # A nested-function (closure) name referenced as a VALUE
        # (`return add`, `var f = add`, `foo(add)`) — a capturing
        # closure bundles its env with the lifted function pointer as a
        # `MojoBoundMethod *` (see _lower_IdentExpr's closure-value
        # materialization); a non-capturing one is a bare function
        # pointer. Recognized here so return-type inference
        # (`def make_adder(...): return add`) and call-site var typing
        # (`var add5 = make_adder(5)`) see the real value shape instead
        # of the int64_t default (which made `return add` return NULL).
        _vc = gen._closure_value_ctype_for_ident(node.name)
        if _vc:
            return _vc
        # A MODULE-LEVEL global, read by bare name. `var_types` holds only
        # locals and parameters, so a name that is not one fell to the
        # int64_t default even though the global's own SEMANTIC type is
        # recorded — and a global holding a STRUCT is the one value class
        # that cannot recover: the C field is a boxed `int64_t` holding the
        # pointer, and there is no runtime type tag on a struct-allocated
        # value for the container walkers to dispatch on. Measured:
        #
        #     class P: ... def __repr__(self): return "R<" + self.x + ">"
        #     p = P("a")
        #     print(repr([p]))      # CPython [R<a>] / compiled [4345469360]
        #
        # `repr(p)` alone was already right, which is what makes this a
        # `_quick_type` gap rather than a repr bug: the list literal's
        # element type comes from `_infer_list_elem_type`, which asks
        # `_quick_type` per element.
        #
        # `_own_global_var_types` and NOT the shared `_global_var_types`, and
        # the distinction is measured rather than stylistic. The shared table
        # is a whole-transitive-tree superset (it has to be, for cross-module
        # `mod.attr`), so answering from it makes `_quick_type` describe a
        # SIBLING's global — and two errors appear on the self-host closure
        # that are absent with the own overlay: `assignment to 'char *' from
        # 'int64_t'` in `resolve_shared.py` and `invalid conversion in gimple
        # call` in `gimple_codegen.py`, because the answer is a semantic
        # pointer type while the value on the C level is a boxed `int64_t`.
        # The own overlay is the same "is this bare name MINE" answer
        # `_lower_IdentExpr` asks before it picks a field to load, so the two
        # agree by construction.
        # Typed presence test, as the sibling lookups below: a `getattr(gen, X, {})`
        # default is not a real empty dict on the self-hosted path, so `name in
        # <it>` was true for every name when the table was unset (a module with no
        # globals) and the read below returned NULL -- `_quick_type` of any plain
        # local came back None, `join_all([None])` was None, and the declared type
        # of `sig` was NULL (KeyError: sig on module_loader.py).
        _ogvt: dict = _as_dict(getattr(gen, '_own_global_var_types', None) or {})
        _ogn: str = _as_str(node.name)
        if _ogn in _ogvt:
            return _as_str(_ogvt[_ogn])
        # A bare name this module IMPORTS as a module-scope global (BUG-2026-009)
        # is read through the defining module's accessor, whose declared C
        # return type is the answer `_lower_IdentExpr` itself uses for the read
        # (emit_exprs' imported-global arm). Answering int64_t here typed a
        # `var fl = F` class attribute as a box, so a float global came out as
        # its truncated integer.
        # Presence tests over typed dicts, not `getattr(gen, .., {}).get(name)` + `is not None`: a
        # `.get` miss is the boxed None on the self-hosted path, which is "not None", so every
        # plain name that was no local took `_imp_acc[0]` of garbage as its type (`None` came
        # back as a stray pointer, `0 or "" or None` then merged as `char *` instead of the word).
        _inm: str = _as_str(node.name)
        _iga: dict = _as_dict(getattr(gen, '_imported_global_accessors', None) or {})
        if _inm in _iga:
            return _as_str(_as_list(_iga[_inm])[0])
        _ihm: dict = _as_dict(getattr(gen, '_own_imported_global_home', None) or {})
        _ifd: dict = _as_dict(getattr(gen, '_own_imported_global_field', None) or {})
        if _inm in _ihm and _inm in _ifd:
            _imp_home = _as_str(_ihm[_inm])
            _imp_field = _as_str(_ifd[_inm])
            if _imp_home and _imp_field:
                _imp_fields = gen._module_global_field_type(_imp_home, _imp_field)
                if _imp_fields:
                    return _as_str(_imp_fields[0])
        return 'int64_t'
    if (isinstance(node, gimple_ctypes.SubscriptExpr)
            and (isinstance(node.obj, gimple_ctypes.IdentExpr)
                 or (isinstance(node.obj, gimple_ctypes.SubscriptExpr)
                     and isinstance(node.obj.obj, gimple_ctypes.IdentExpr)))):
        # A dict SUBSCRIPT: `cache[key]` (direct) or `d["k"][i]` (nested).
        # Without this case `_quick_type` fell through to the int64_t box.
        #
        # Direct: `node.obj` is the dict name (`IdentExpr`).
        # Nested: `node.obj` is the inner subscript `d["k"]`; its `.obj`
        # is the dict name. We answer with the value's ELEMENT type, which
        # is recorded in `_dict_val_elem_types` by the paired overlay.
        if isinstance(node.obj, gimple_ctypes.IdentExpr):
            _name = node.obj.name
            _dvt = (getattr(gen, '_dict_val_types', None) or {}).get(_name)
            # A module-level dict whose value type the Phase 1.7 global scan
            # recorded (a dict literal, or an empty dict filled by subscript
            # stores) lives in `_global_dict_val_types`. There is no
            # per-function seeding yet when that scan asks the type of a
            # toplevel `x = d["k"]` RHS, so without this fallback the read
            # fell through to the int64_t word and a double/str-valued global
            # was frozen to `int64_t` (the double's bits truncated on store).
            # Skip the fallback when the name is a live local: a shadowing
            # local dict must not inherit the global's value type.
            if not _dvt and _name not in (getattr(gen, 'var_types', None) or {}):
                _dvt = (getattr(gen, '_global_dict_val_types', None) or {}).get(_name)
            # 'mixed' is the store-side join of a dict whose values disagree:
            # it names no C type, so it answers nothing and falls through to
            # the boxed word (the chokepoint `_dict_val_of` maps it the same way).
            if _dvt and _dvt not in ('mixed', 'mixedbox'):
                return _as_str(_dvt)
        else:
            # Nested: d["k"][i] — `node.obj.obj.name` is the dict name.
            _name = node.obj.obj.name
            _dvt = (getattr(gen, '_dict_val_types', None) or {}).get(_name)
            if not _dvt and _name not in (getattr(gen, 'var_types', None) or {}):
                _dvt = (getattr(gen, '_global_dict_val_types', None) or {}).get(_name)
            if _dvt and _dvt not in ('mixed', 'mixedbox'):
                # If the dict value is a container, answer its element type.
                # For char* (string subscript) the element is char*; for
                # MojoList* it is the list's element type; for scalars
                # (shouldn't be subscripted) fall back to value type.
                _de = (getattr(gen, '_dict_val_elem_types', None) or {}).get(_name)
                if _de:
                    return _as_str(_de)
                # Fallback if element table missing: value type itself.
                return _as_str(_dvt)
    if (isinstance(node, gimple_ctypes.CallExpr)
            and isinstance(node.func, gimple_ctypes.MemberExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and _as_str(node.func.obj.name) == 'sys'
            and _as_str(node.func.member) == 'exception'
            and not node.args and not node.kwargs):
        # `sys.exception()` is the handled-exception WORD (an int64_t; see the
        # coroutine emitter's _cpp_sys_exception_word). Answering it here keeps a
        # local bound to it typed for a nested helper's capture, the same as the
        # coroutine body's own declaration of it.
        return 'int64_t'
    if (isinstance(node, gimple_ctypes.CallExpr)
            and isinstance(node.func, gimple_ctypes.IdentExpr)
            and _as_str(node.func.name) == 'next'
            and not gen._locally_binds_name('next')
            and len(node.args or []) >= 1):
        # `next(<generator>)` / `next(<generator>, default)` yields that
        # generator's own VALUE ctype, which `_lower_generator_next` already
        # knows from the api it drives (`api['value_ctype']`) and returns as
        # the call's type. Without a row here the type of the `next(...)`
        # CALL is asked instead, and the answer is the scalar box `int64_t` --
        # so `def h(): return next(mk())` declared `int64_t h(void)` and a
        # yielded `char *` came back through an `int64_t` return slot as its
        # own address, printed in decimal, exit 0. Every other consumption
        # shape was already correct (`for x in mk():`, `list(mk())`,
        # `r = next(mk())`), which is exactly why this survived: the value is
        # read correctly everywhere and only the enclosing function's SIGNATURE
        # is wrong.
        #
        # The 2-argument form answers the generator's value ctype too, and
        # that is deliberate rather than a shortcut: `_lower_call`'s own
        # 2-arg branch declares its result `gen._new_temp(vct)` and coerces
        # `default` INTO it, so `vct` is what the emitter's expression is
        # actually typed as. Inferring a join with `default`'s type here
        # would make the inference and the emission disagree about the same
        # expression, which is strictly worse than either being wrong alone --
        # and `next(g, default)` where `default` is of another kind is an
        # EMITTER defect (it coerces the default into the value slot), not an
        # inference one. Recorded here rather than filed because the answer is
        # right for every case that compiles.
        #
        # Falls back to the box (today's behaviour) when the argument does not
        # resolve to a registered generator api, so nothing that works today
        # changes -- `next(<user iterator struct>)` is the shape that reaches
        # here unresolved, and it has its own lowering with its own return
        # type.
        _nc = gen._generator_value_ctype_for_next(node.args[0])
        if _nc:
            return _nc
        # The LIST-iterator cursor twin (`it = iter(<list>)`, or the direct
        # `next(iter(<list>))` form): the lowering declares the result
        # `itcursor.slot_ctype` of the list's element type, so without this
        # row `def g(): it = iter([False, True]); return next(it)` inferred
        # `int64_t g(void)` and the `_Bool` element was widened to 0/1
        # through the return slot (the caller printed `0` for `False`).
        # `''` -- a parameter's list, a call result, disagreeing rebindings
        # -- keeps the box answer, same direction as the generator row.
        _lc = gen._list_iter_next_value_ctype(node.args[0])
        if _lc:
            return _lc
    if isinstance(node, gimple_ctypes.BinaryOp):
        # 'in'/'not in' are missing from _CMP_OPS (generated_dispatch.py) —
        # real, pre-existing gap: falling through to
        # TypeLattice.join(type(left), type(right)) for e.g.
        # `dump = '--dump' in sys.argv` joins 'char *' (the string
        # literal) with whatever sys.argv itself quick-types to, giving
        # 'char *' instead of '_Bool'. The variable then gets declared
        # char* while every value stored in it is really a 0/1 _Bool bit
        # pattern; `if dump:`'s char*-truthiness coercion
        # (_ensure_bool_cond -> mojo_truthy_cstr) dereferences that
        # bit pattern as a pointer — a real crash for `dump = True`
        # (address 0x1). Found chasing self-hosted fire.py evaluating
        # its own `dump = '--dump' in sys.argv`.
        # _CMP_OPS (generated_dispatch.py) also contains 'and'/'or' —
        # correct for the STATEMENT-condition dispatch table it's really
        # meant for, wrong here: real Python `and`/`or` return whichever
        # OPERAND was selected (see the _lower_BinaryOp fix), never a bare
        # bool. Treating them as _Bool here mis-typed cas.py's own
        # `GMOJO_HOME = os.environ.get(...) or os.path.expanduser(...)`
        # global as `_Bool`: the real string value computed at runtime then
        # got cast down to a 0/1 bit pattern when stored into that
        # (wrongly-typed) global, and the next read (os.path.join(GMOJO_HOME,
        # 'cas')) dereferenced it as a pointer — a real crash at address 0x1.
        if node.op in ('and', 'or'):
            lt = gen._quick_type(node.left)
            rt = _and_or_operand_type(gen, node.right)
            # A string and a word of unknown kind: the value may be either,
            # so it is the word -- the lowering (`_lower_BinaryOp`'s and/or
            # arm) types the result the same way, and the two must agree.
            if ((gimple_ctypes.TypeLattice.is_cstr(lt) and gimple_ctypes.TypeLattice.is_word(rt))
                    or (gimple_ctypes.TypeLattice.is_word(lt) and gimple_ctypes.TypeLattice.is_cstr(rt))):
                return 'int64_t'
            # A container pointer against a `_Bool`: the lowering turns the
            # whole `and`/`or` into a `_Bool` (`_lower_binary`'s `_bool_merge`),
            # so a CHAIN (`a or b or c`, parsed right-nested) must report
            # `_Bool` for its inner link too, or the outer link sees a pointer
            # type for a value that is the bool 1 and runs `mojo_dict_len` on it.
            if ((gimple_ctypes.TypeLattice.ends_in_star(lt) and gimple_ctypes.TypeLattice.is_bool(rt))
                    or (gimple_ctypes.TypeLattice.is_bool(lt) and gimple_ctypes.TypeLattice.ends_in_star(rt) and node.op == 'or')):
                return '_Bool'
            # `container and <unknown word>`: the right operand may be a bool
            # (an unresolved predicate call), so the result is a word, never
            # the left container's pointer type. Mirrors `_lower_BinaryOp`.
            if (node.op == 'and' and lt in gimple_ctypes._CONTAINER_KIND_TYPES
                    and gimple_ctypes.TypeLattice.is_word(rt)):
                return 'int64_t'
            # TWO DIFFERENT POINTER KINDS, one a container or a str (`s or {}`
            # where `s` is a set): the lowering selects a word of unknown kind,
            # so the local it is bound to must be one. Declared as the join's
            # pointer, a set was read back as a dict.
            if (lt != rt
                    and gimple_ctypes.TypeLattice.ends_in_star(lt)
                    and gimple_ctypes.TypeLattice.ends_in_star(rt)
                    and (lt in gimple_ctypes._CONTAINER_KIND_TYPES
                         or rt in gimple_ctypes._CONTAINER_KIND_TYPES
                         or gimple_ctypes.TypeLattice.is_cstr(lt)
                         or gimple_ctypes.TypeLattice.is_cstr(rt))):
                return 'int64_t'
            # `getattr(x, 'field', None) or {}` where the field is another kind
            # of container. This pass runs before `x` has a type, so `lt` is the
            # unknown word and the join would take the fallback's pointer type;
            # the lowering reads the field's own type and selects a word. A
            # same-named field of an unrelated class only costs a word here.
            if (rt in gimple_ctypes._CONTAINER_KIND_TYPES
                    and isinstance(node.left, gimple_ctypes.CallExpr)
                    and isinstance(node.left.func, gimple_ctypes.IdentExpr)
                    and _as_str(node.left.func.name) == 'getattr'
                    and len(node.left.args) == 3
                    and isinstance(node.left.args[1], gimple_ctypes.StringLiteral)):
                _kf = gen._known_field_type(_as_str(node.left.args[1].value))
                if isinstance(_kf, str) and _kf in gimple_ctypes._CONTAINER_KIND_TYPES and _kf != rt:
                    return 'int64_t'
            return gimple_ctypes._elem_name(
                gimple_ctypes.TypeLattice.join(lt, rt))
        if node.op == '|':
            # `a | b` on two dicts is `dict.__or__`, and it MATERIALISES a
            # new `MojoDict *` — so a function whose whole body is
            # `return a | b` has a pointer return, and typing it `int64_t`
            # (what `join` below returns for two boxed operands) hands the
            # caller an integer: the caller then formats the pointer's own
            # bits with `%s` and prints an address, exit 0, no diagnostic.
            # Both operands must be provably dicts, which is also Python's
            # own rule — `int.__or__` is the only other `|` this codegen
            # implements, and `join` below is still the answer for it.
            if (_operand_is_dict(gen, node.left, gen._quick_type(node.left))
                    and _operand_is_dict(gen, node.right, gen._quick_type(node.right))):
                return 'MojoDict *'
        if node.op in gimple_ctypes._CMP_OPS or node.op in ('in', 'not in'): return '_Bool'
        lt = gen._quick_type(node.left)
        rt = gen._quick_type(node.right)
        # `%` with a str on the left is formatting and answers a str whatever
        # the operand is, and so does any non-number `% <dict>`: the join of
        # the two took the dict, and `text = text % dict(...)` then declared
        # the str parameter `text` a dict.
        if node.op == '%' and (gimple_ctypes.TypeLattice.is_cstr(lt)
                               or (gimple_ctypes.TypeLattice.is_dict(rt)
                                   and gimple_ctypes.TypeLattice.is_word(lt))):
            return 'char *'
        if (node.op == '+' and gimple_ctypes.TypeLattice.is_tstr_template(lt)
                and gimple_ctypes.TypeLattice.is_tstr_template(rt)):
            return 'MojoTStrTemplate *'
        # The emitter's true-division rule, shared with `_aug_assign_value_
        # type` (`_true_div_cotype`): `/` between two signed integers
        # lowers to a DOUBLE division, so the estimate must say `double` —
        # without it, `x = x / 2` joined int64_t/int64_t to int64_t, the
        # local was declared int64_t, and the store cast 4.5 back to 4;
        # `return n / 2` declared an int64_t return slot that did the same.
        #
        # EXCEPT when an operand statically produces a PythonObject box: the
        # emitter routes that pair to the runtime's boxed-word dispatch
        # (`_lower_binary_tail`'s box arm, checked BEFORE the true-division
        # gate) and returns the int64 word — so the join is the answer
        # there, and answering double would declare the local a real double
        # the box word is never stored as. The gate reads the SAME box set
        # the emitter reads (`_py_box_expr` over `gen._pybox_vars`), which
        # the local-type pre-pass and the return scan seed from the body
        # before they run (emit_stmts populates it only during emission,
        # after both).
        _td = gimple_ctypes._true_div_cotype(_as_str(node.op), lt, rt)
        if _td is not None:
            from mojo.middle.calls_shared import _py_box_expr
            _lb, _ = _py_box_expr(gen, node.left)
            _rb, _ = _py_box_expr(gen, node.right)
            if not (_lb or _rb):
                return _td
        _jt = gimple_ctypes._elem_name(gimple_ctypes.TypeLattice.join(lt, rt))
        # Mirror `_lower_binary_tail`'s bool-arithmetic rule: the join of two
        # `_Bool` operands is `_Bool`, but Python's bool is an int SUBCLASS and
        # only `&`/`|`/`^` keep the bool type -- `True + False` is the int 1.
        # Without the same widening here the emitter computes an int64_t and
        # the PRINT/dispatch path still believes it holds a bool, so
        # `print(r1 + r3)` emitted `mojo_repr_bool ((int)_t17)` and said
        # `True` where CPython prints `1` (flow/36 line 17).
        if (gimple_ctypes.TypeLattice.is_bool(_jt)
                and node.op not in ('&', '|', '^')):
            return 'int64_t'
        return _jt
    if isinstance(node, gimple_ctypes.CompareChain):
        # Same as any single comparison above: a chained comparison
        # (`a < b < c`) always yields a bool, regardless of the operand
        # types being compared.
        return '_Bool'
    if isinstance(node, gimple_ctypes.UnaryOp):
        if node.op == 'not': return '_Bool'
        _uot = gen._quick_type(node.operand)
        # `-x` on a bool is an int (`-True` is -1): _lower_UnaryOp's bool arm
        # lowers it to an int, so the estimate must say int too. Answering
        # the operand's bool made `print(-o)` cast the int back to _Bool and
        # print False for `-o` (0 in CPython).
        if node.op == '-' and gimple_ctypes.TypeLattice.is_bool(_uot):
            return 'int'
        return _uot
    if isinstance(node, gimple_ctypes.TernaryExpr):
        return gimple_ctypes._elem_name(
            gimple_ctypes.TypeLattice.join(gen._quick_type(node.then_val),
                                           gen._quick_type(node.else_val)))
    if isinstance(node, gimple_ctypes.CallExpr) and isinstance(node.func, gimple_ctypes.IdentExpr):
        fname: str
        fname = node.func.name
        # `_MojoFloat8Value(spelling, value)` is a float8 box word, not a struct
        # pointer (emit_calls._lower_float8_value_box lowers it so).
        if fname == '_MojoFloat8Value' and not gen._locally_binds_name(fname):
            return 'int64_t'
        # `getattr(x, 'field', default)` on a receiver of a known struct type
        # and a field that struct declares: the field's own C type (a CONTAINER
        # field is a container whatever the default is). Without this the
        # estimate was the unknown word, so `a or getattr(x, 'dict_field', None)`
        # fixed the merged type from `a` alone and then refused the cast when
        # the right operand lowered to a different container kind.
        if (fname == 'getattr' and len(node.args) in (2, 3)
                and isinstance(node.args[0], gimple_ctypes.IdentExpr)
                and isinstance(node.args[1], gimple_ctypes.StringLiteral)
                and not gen._locally_binds_name('getattr')):
            _gt = _elem_name(gen.var_types.get(node.args[0].name))
            # `isinstance(st, FunctionDef)` narrows `st` for the guarded body
            # (a loop variable's own type is the boxed word).
            _nrw = gen._narrowed_exprs.get(f'i:{node.args[0].name}')
            if _nrw is not None:
                _gt = _as_str(_nrw[0])
            if isinstance(_gt, str) and gimple_ctypes.TypeLattice.ends_in_star(_gt):
                _gf = (gen.struct_field_types.get(gimple_ctypes._base_ctype(_gt)) or {}).get(
                    node.args[1].value)
                if isinstance(_gf, str) and _gf in gimple_ctypes._CONTAINER_KIND_TYPES:
                    return _gf
        # Builtins whose VALUE is a real container. Every one of these
        # materialises a MojoList*/MojoSet*/MojoDict* at runtime, which is
        # what makes a module-level `z = sorted(...)` / `enumerate(...)` /
        # `reversed(...)` / `zip(...)` / `range(...)` / `tuple(...)` need the
        # row: the global's C type comes from here, and with no row it
        # defaulted to int64_t and the list printed as its ADDRESS (the value
        # was right, the declaration was not).
        #
        _BUILTIN_CTORS = _BUILTIN_RET_CTYPES
        # Same `_locally_binds_name` gate as `_BUILTIN_SCALAR_RET_CTYPES` just
        # below — `set`/`dict`/`list` are ordinary identifiers a module
        # could shadow with its own top-level def/import.
        if fname in _BUILTIN_CTORS and not gen._locally_binds_name(fname):
            return _BUILTIN_CTORS[fname]
        # Scalar builtins, matching the lowering (float()->double, etc.). Without
        # these, [float(i), ...] infers an int element type and nested float
        # lists silently read/return as int.
        # `abs(x)` returns x's own type, so it cannot sit in that table
        # (which answers without looking at arguments) — it is answered
        # here, where the argument is available. Without it the estimator
        # said int64_t, the PROTOTYPE said int64_t, and the correctly-
        # inlined double body was truncated by a cast on the way out:
        # `def a(x): return abs(x)` called as `a(-3.5)` printed 3.
        # A libm call: `double sqrt(double)` returns double whatever the
        # argument infers as, and the estimator is what writes this
        # function's PROTOTYPE. Without the entry the enclosing function was
        # declared int64_t and the correctly-double body was truncated on
        # return — `def f(x): return sqrt(x) + exp(x) + log(x)` printed 3
        # where CPython prints 3.718281828459045, with every intermediate
        # already a proper double in the emitted C.
        # `pow(int, non-negative-int-literal)` is an INTEGER in Python and in
        # emit_calls' own lowering (mojo_ipow), but `_LIBM_FN_RETVALS` lists
        # libc `pow`'s `double` for the name. A local bound to it
        # (`x = pow(3, 2)`) then declared `double` and printed `9.0 10.0`
        # (test_gimple_runner's gimple_min_double_arg_and_int_pow), so the
        # estimator reads the same two facts the lowering does: an integer
        # base and a non-negative integer-literal exponent.
        if fname == 'pow' and len(node.args or []) == 2:
            _pe = node.args[1]
            if isinstance(_pe, gimple_ctypes.IntLiteral) and _pe.value >= 0:
                _pb = _quick_type(gen, node.args[0])
                if (isinstance(_pb, str)
                        and (gimple_ctypes.TypeLattice.is_int_word(_pb)
                             or gimple_ctypes.TypeLattice.is_int_word(_pb))):
                    return 'int64_t'
        if (fname in _LIBM_FN_RETVALS and not gen._locally_binds_name(fname)):
            return _LIBM_FN_RETVALS[fname]
        if fname in ('abs', 'mojo_abs') and node.args:
            _at = _quick_type(gen, node.args[0])
            return _at if _at in _SCALAR_FLOAT_TYPES else 'int64_t'
        # `all`/`any`/`isinstance` (and in principle any other name in
        # this table) are ordinary identifiers a module can legally
        # shadow with its own top-level def — e.g. tokenize.py's own
        # `def any(*choices): return group(*choices) + '*'`, called as
        # `any(pattern)` inside `Ignore = Whitespace + any(...) +
        # maybe(...)`. Without this gate, a call to the LOCAL `any`
        # quick-typed to `_Bool` (the builtin's return type) instead of
        # the real `char *`, so the surrounding `+` joined 'char *' with
        # '_Bool' and produced a bogus type ("invalid use of void
        # expression" downstream) instead of the correct 'char *'.
        # Mirrors the `open` builtin-shadowing gate at this class's
        # `_lower_builtin_all_any` call site — same `_locally_binds_name`
        # mechanism, see its docstring.
        if fname in _BUILTIN_SCALAR_RET_CTYPES and not gen._locally_binds_name(fname):
            return _BUILTIN_SCALAR_RET_CTYPES[fname]
        # `struct_field_types` is keyed by the struct's own bare name as
        # written in its DEFINING module, so a `from M import Class as
        # Alias` call site misses it and falls through to the int64_t
        # default — which then propagates: `def f(): ...; return Alias("s")`
        # inferred `int64_t`, and the caller read the struct through an
        # integer ("assignment to 'char *' from 'int64_t' ... makes pointer
        # from integer without a cast"). Map the alias back through
        # `_struct_import_aliases` first, exactly as the constructor
        # dispatch in emit_calls.py does, so this estimator and the real
        # lowering cannot disagree about what a call returns.
        _aliases_q = (getattr(gen, '_struct_import_aliases', None) or {})
        _ctor_was_aliased_q = fname in _aliases_q
        _fname_ctor = _aliases_q.get(fname, fname)
        # Cross-module collision, local-first — the SAME remap the
        # constructor dispatch in emit_calls.py applies (`_local_cname_map`),
        # so this estimator and the real lowering cannot disagree about what
        # a call returns: a bare `Family(...)` in a module that LOST a
        # cross-module name collision constructs the module's OWN class (the
        # collision pass renamed it `analyzer_Family`), not the winner that
        # holds the bare name in the shared `struct_field_types`. Measured
        # without this: analyzer.py's `family = Family(...)` local was typed
        # `Family *` (parsing.py's 5-field layout, `name` at +16) while the
        # value was `analyzer_Family *` (4 fields, `name` at +8), so
        # `family->name` read the `size` slot and every
        # `families[family.name] = family` store keyed off the cache argument
        # (the ICB names / 0 / 1) — `BINARY_OP` was absent from the dict, and
        # `families["BINARY_OP"].members` boxed NULL and raised
        # AttributeError at analyzer.py:1174. An aliased spelling
        # (`from parsing import Family as PFamily; PFamily(...)`) explicitly
        # names the imported struct and never remaps, the same gate as the
        # dispatch.
        if not _ctor_was_aliased_q:
            _lcm_q = getattr(gen, '_local_cname_map', None)
            if _lcm_q and _fname_ctor in _lcm_q:
                _fname_ctor = _lcm_q[_fname_ctor]
        if _fname_ctor in gen.struct_field_types:
            if (not gen.struct_field_types[_fname_ctor]
                    and gimple_ctypes._is_user_exception_class(gen, _fname_ctor)):
                return 'char *'
            return f'{_fname_ctor} *'
        # A bare call to a KNOWN COMPILED GENERATOR function (Milestone
        # B/C, self._generator_api) returns an opaque MojoGenerator* —
        # calling the generator function only CONSTRUCTS the coroutine,
        # it doesn't run the body (real Python/Mojo "calling a generator
        # function returns a generator object" semantics), so this must
        # be checked before the generic func_return_types fallback below
        # (a generator function was never given an ordinary return type
        # entry there — see bugs/CODEGEN_compiled_generator_not_first_
        # class_value.md). This dict is only fully populated after
        # gen_module's Pass 1.3d-gen eligibility loop runs (deliberately
        # AFTER Pass 1.3b/1.3d, per that loop's own ordering note) —
        # Pass 1.3b's FIRST call into this method (for a generator call
        # site) still sees it empty and falls through to the int64_t
        # default below, same as any other call to a not-yet-registered
        # callee; Pass 1.3f's unconditional full rerun of local-variable-
        # type inference (after the eligibility loop has populated
        # _generator_api) is what actually corrects `g = counter(3)`'s
        # inferred type, mirroring the exact same "corrective rerun"
        # pattern Pass 1.3e/1.3f already use for a plain unannotated-
        # callee return-type correction.
        if fname in gen._generator_api:
            return 'MojoGenerator *'
        # A bare call to a compiled C++20-coroutine async function
        # constructs its handle the same way (`<base>_start`), typed
        # MojoAsync * here just as MojoGenerator * above. Without this
        # arm a stack-switch-rewritten `asyncio.run(main_async())`
        # temp (`__arun1`) inferred void in mixed-backend compiles --
        # main_async is in `_async_api`, not `_generator_api`, when the
        # C++ pass lowered it -- and the generated C declared the temp
        # void (measured gcc error under `fire.py build`, while the
        # single-TU compile masked it).
        if fname in (getattr(gen, '_async_api', None) or {}):
            return 'MojoAsync *'
        # A nested generator reading enclosing names (keyed by its enclosing
        # def, like the nested async closure -- see _nested_generator_api).
        if (getattr(gen, '_local_inference_func', None), fname) in gen._nested_generator_api:
            return 'MojoGenerator *'
        # Same construction-shape rule for a generator reached through an
        # ALIASED/qualified cross-module import (`from a import walk as
        # walk_a`): the binding table records exactly the names THIS module
        # imported as compiled generators, so `var g = walk_a("x")` quick-
        # types to the same opaque MojoGenerator* a local definition would.
        if fname in getattr(gen, '_imported_generator_bindings', ()):
            return 'MojoGenerator *'
        # Scalar type constructors (Float64(x), Int8(x), etc.) — checked
        # BEFORE the opaque single-char*-arg passthrough just below, which
        # would otherwise wrongly claim a call like `Float64("not a
        # float")` (same shape: one char*-typed arg, uppercase name) as an
        # opaque-class passthrough and infer `char *` instead of the real
        # `double` — mis-declaring the assignment target and producing an
        # invalid `(char *)<double value>` cast downstream. Mirrors
        # gimple_gen_calls.py's `_lower_scalar_ctor` dispatch exactly (same
        # shared table + same not-shadowed gate), since that's what the
        # actual lowering does for this shape.
        if (fname in gimple_ctypes._SCALAR_CTORS and fname not in gen.func_return_types
                and fname not in gen.imported_symbols):
            return gimple_ctypes._SCALAR_CTORS[fname]
        # Single-char*-argument OPAQUE-constructor passthrough (`Path(x)`
        # where `Path` is an imported class this compile never inlined):
        # _lower_opaque_ctor returns its single string argument UNCHANGED
        # for this exact shape (the strings-as-path-values convention `/`
        # on a char* receiver already relies on), so the estimator must
        # mirror that or every consumer of this pre-pass (global/local
        # variable typing, return-type inference) mis-declares the result
        # int64_t against a body that produces a real char*.
        if (fname[:1].isupper() and fname not in gen.func_return_types
                and fname not in gen.imported_symbols
                and not gen._locally_binds_name(fname)
                and len(node.args) == 1 and not getattr(node, 'kwargs', None)
                and gimple_ctypes.TypeLattice.is_cstr(gen._quick_type(node.args[0]))):
            return 'char *'
        # A call through a local bound to a LAMBDA, which is never
        # materialized when it is created and called in the same statement
        # list: the body is inlined and its real (ctype, expr) survives to
        # the use site, so the ESTIMATOR has to say the same thing or the
        # enclosing function's signature truncates it (`def g(): q = 2.5; fn
        # = lambda: q * 2; return fn()` inferred `int64_t` and printed 5
        # where CPython prints 5.0; a `char *` body printed its address).
        # Populated by `infra_infer._lambda_call_ret_locals` for the body
        # under inference — the emission-time `_callable_ret_types` is too
        # late, since the forward declaration has already been written from
        # this answer. See
        # CODEGEN_lambda_call_boundary_loses_the_return_type.
        _lrt = (getattr(gen, '_lambda_call_ret_types', None) or {}).get(fname)
        if _lrt:
            return _as_str(_lrt)
        # `func_return_types[bare]` is one slot for the whole translation
        # unit, so it cannot answer "what does the `_mentions` THIS module
        # calls return" once two modules of one closure define that name
        # (measured: offload.py's `_mentions(...) -> bool` against
        # elab_intu.py's unannotated `_mentions(ann)`; and here it compounds,
        # because this estimator is what infers a FORWARDER's own return type
        # — `def found(...): return _mentions(...)` took the other module's
        # `MojoList *`, so `print(found(...))` emitted
        # `mojo_repr_list_ints((MojoList *)1)` and crashed on the int).
        # `_func_return_type_for_call` reads the DEFINING module's own
        # published answer first and falls back to the bare slot, so every
        # name only one module defines behaves exactly as before — and a
        # lambda call, which publishes no module-level return type at all,
        # is answered by the arm above.
        #
        # A PARAMETER (or other local) of the scanned function shadows a
        # same-named module-level function for a bare call through it, but
        # nothing above asked: `def _pointer_projection_type(gen, value,
        # resolve, seen)` calling its own `resolve` parameter was answered
        # `ModuleEntry *` from imports.resolve's bare slot in a
        # whole-closure compile, and that foreign pointer type won the join
        # for the `str | None` local `ann` in both `_infer_local_var_types`
        # and `_prebound_local_ctypes` — the whole `emit_resolve` module
        # was then refused ("bound to a container ... 'ModuleEntry *' ...
        # also to a tagged generator word"). The emitter lowers a call
        # through a local as an fnptr box (`_lower_fnptr_call`), so the
        # box is the estimator's honest answer for it too.
        #
        # Keyed on `var_types` because every scan seeds it with the
        # scanned function's own parameters — with one deliberate
        # exception: `_infer_return_elem_type` seeds `var_types` FROM
        # `func_return_types` itself, so an entry that merely echoes the
        # bare slot must not suppress the answer it was seeded to give.
        # Comparing against the bare slot (not
        # `_func_return_type_for_call`'s published-home answer) is what
        # keeps that window unchanged.
        if fname in gen.var_types:
            _bare_slot = gimple_ctypes._elem_name(
                gen.func_return_types.get(fname) or '')
            if _bare_slot != gimple_ctypes._elem_name(gen.var_types[fname]):
                return 'int64_t'
        return gen._func_return_type_for_call(fname, 'int64_t')
    if isinstance(node, gimple_ctypes.CallExpr) and isinstance(node.func, gimple_ctypes.MemberExpr):
        # A receiver this codegen KNOWS is a registered user struct resolves
        # through its own mangled method symbol, and it has to be checked
        # BEFORE every name-keyed row below.
        #
        # Those rows are keyed on the method's NAME alone, because at this
        # point the receiver's type is usually still unknown (this pre-pass
        # runs before a function's own local types exist — the blind spot
        # `.read()`'s own comment documents). But a user class is free to
        # define a method called `items`, `keys`, `values`, `split`, `read`
        # or `decode`, and when the receiver IS known, the name is no longer
        # evidence of anything. Leaving the order as it was, `Box.items(...)`
        # quick-typed `MojoList *` and the enclosing `def use(b): return
        # b.items(1)` was DECLARED `MojoList *` while its body dispatched the
        # real `Box_items` returning an int64_t — a wrong prototype against a
        # correct body, which is the same value-identity failure this row
        # exists to prevent, one level below the parameter it fixed.
        #
        # The receiver's type is asked of _quick_type so constructor calls
        # (`C().get()`) and other expressions whose result type is known are
        # answered, not only plain identifiers already in var_types.
        _sot = ''
        if isinstance(node.func.obj, gimple_ctypes.IdentExpr):
            _sot = _var_spelling(gen, node.func.obj.name, '')
        if not (_sot and gimple_ctypes.TypeLattice.ends_in_star(_sot)):
            _sot = gen._quick_type(node.func.obj)
        if (not (isinstance(_sot, str) and gimple_ctypes.TypeLattice.ends_in_star(_sot))
                and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
                and node.func.obj.name in ('self', 'cls')):
            # `cls.<method>(...)` / `self.<method>(...)` in a method body:
            # `cls`/`self` are the erased int64_t receiver in `var_types`,
            # so the generic receiver resolution above cannot see the
            # struct. Resolve against the method's own struct instead —
            # the same mangled-symbol lookup the typed-receiver branch
            # below does. Without this, a method whose only `return` is
            # `return cls._other(...)` inferred int64_t (the fallback),
            # and a call site that treats the result as the container the
            # callee really builds then emitted an uncast int64_t call
            # into a `MojoList *` slot ("invalid conversion in gimple
            # call"). Real: Tools/c-analyzer's `ColumnSpec._normalize`
            # (`return cls._parse(...)`) feeding `*values, _ = ...`.
            _cstruct = getattr(gen, '_current_struct_name', None)
            if _cstruct:
                _crt = gen.func_return_types.get(f"{_cstruct}_{node.func.member}")
                if _crt:
                    return _crt
                # Method not found on current struct: check base classes for
                # inherited methods.
                _bases = gen._struct_bases.get(_cstruct, [])
                for _base in _bases:
                    _base = _as_str(_base)
                    _base_rt = gen.func_return_types.get(f"{_base}_{node.func.member}")
                    if _base_rt:
                        return _base_rt
        if isinstance(_sot, str) and gimple_ctypes.TypeLattice.ends_in_star(_sot):
            _ssn = gimple_exprtypes._struct_name_of(_sot)
            if _ssn in gen.struct_field_types:
                _smeth = node.func.member
                if (_ssn, _smeth) in gen._generator_method_api:
                    return 'MojoGenerator *'
                # Method return type, including overload-id manglings, the
                # same way the auto-invoked @property path resolves below.
                _srt = gen.func_return_types.get(f"{_ssn}_{_smeth}")
                if _srt:
                    return _srt
                candidates = gen._struct_method_signatures.get(_sms_key(_ssn, _smeth))
                if candidates:
                    overload_id = ''
                    if len(candidates) == 1:
                        overload_id = candidates[0].get('overload_id', '') or ''
                    mangled = gen._struct_method_csym(_ssn, _smeth, overload_id)
                    _srt = gen.func_return_types.get(
                        mangled, gen.func_return_types.get(f"{_ssn}_{_smeth}"))
                    if _srt:
                        return _srt
                # @property: a field with the same name but no method symbol
                # is a stored field; otherwise the property getter's return
                # type is the answer (mirrors the auto-invoke resolution
                # further down).
                if _smeth not in gen.struct_field_types.get(_ssn, {}):
                    _srt = gen.func_return_types.get(f"{_ssn}_{_smeth}")
                    if _srt:
                        return _srt
                # Method not found on this struct: check base classes for an
                # inherited method. The inheritance chain is in
                # gen._struct_bases (struct -> list of base structs).
                # Walk the chain and return the first base that has the method.
                _bases = gen._struct_bases.get(_ssn, [])
                for _base in _bases:
                    _base = _as_str(_base)
                    _base_rt = gen.func_return_types.get(f"{_base}_{_smeth}")
                    if _base_rt:
                        return _base_rt
        _mr = _module_attr_call_return_type(gen, node)
        if _mr is not None:
            return _mr
        # .read()/.readline()/.readlines() on ANY receiver shape (not just
        # a plain IdentExpr file handle) — e.g. `sys.stdin.read()` (obj is
        # itself a MemberExpr) or `open(path).read()` (obj is a CallExpr).
        # The IdentExpr-only checks below never match these chained
        # shapes, so this must come first and be receiver-shape-agnostic.
        if node.func.member in ('read', 'readline') and not node.args:
            return 'char *'
        if node.func.member == 'readlines':
            return 'MojoList *'
        # Container-returning METHODS, receiver-shape-agnostic for the same
        # reason as read/readline/readlines above: the receiver may be a
        # MemberExpr (`cfg.keys()`) or a CallExpr (`open(p).read()` /
        # `dict(a=b).items()`), and an IdentExpr-only check misses both.
        # Each of these lowers to a runtime helper that returns a real
        # MojoList*: mojo_dict_keys / mojo_dict_values / mojo_dict_items and
        # mojo_str_split / mojo_str_rsplit / mojo_str_splitlines. Without a
        # row the estimator said int64_t, so a module-level
        # `z = d.keys()` or `z = s.split(",")` declared the global as an
        # integer and printed the list's ADDRESS — the same shape of gap as
        # the builtin rows above, and the value was right either way.
        #
        # `copy` is deliberately absent: its result type depends on the
        # receiver (list.copy -> MojoList, dict.copy -> MojoDict, set.copy ->
        # MojoSet), so a single row would be wrong for two of the three.
        if node.func.member in ('keys', 'values', 'items', 'split', 'rsplit',
                                'splitlines', 'rsplitlines'):
            return 'MojoList *'
        # `Path(x).resolve()` (no-arg) on a path-shaped char* receiver —
        # real char* result (POSIX realpath via int64_t_realpath, see
        # _lower_str_method's 'resolve' case); quick-type mirrors it so
        # chained shapes like `Path(f).resolve().parent` type the whole
        # chain correctly.
        if (node.func.member == 'resolve' and not node.args
                and gimple_ctypes.TypeLattice.is_cstr(gen._quick_type(node.func.obj))):
            return 'char *'
        # Module method calls: re.sub → char *, str.join → char *, etc.
        if isinstance(node.func.obj, gimple_ctypes.IdentExpr):
            mod: str
            mod = node.func.obj.name
            meth: str
            meth = node.func.member
            # file_handle.read()/.readline(): this pre-pass runs before
            # any real var_types are populated (it's the upfront scan
            # that *produces* them), so `ot = self.var_types.get(mod, '')`
            # below is always empty for a `with open(...) as f:` handle
            # at this point — falls through to the int64_t default,
            # regardless of what `mod` actually is. Real bug found via
            # `with open(input_file) as f: src = f.read()` in fire.py's
            # own main(): `src` got declared int64_t while every value
            # written to it was really a char* pointer to the file
            # content, so len(src) and print(src) both read it as a
            # raw integer instead of the string.
            if meth in ('read', 'readline') and not node.args:
                return 'char *'
            if meth == 'readlines':
                return 'MojoList *'
            # Unambiguous string-only methods: in this codebase's Python
            # subset, these are only ever called on real strings — return
            # char* regardless of whether the receiver's own type is known
            # yet (this pre-pass runs before var_types is populated, so
            # `ot` below is empty here for a not-yet-declared local, same
            # blind spot as the .read()/.readline() case above). Missing
            # this made e.g. `expanded = line.expandtabs(N)` infer
            # `expanded` as int64_t; a later `len(expanded)` then treated
            # the real char* as a boxed MojoList* pointer, reading garbage
            # struct fields as the string's "length" — the real source of
            # `_strip_inline_comment`-style tokenizer stack corruption
            # (a huge garbage `indent` value). Found via py_tokenize's own
            # `expanded = line.expandtabs(_INDENT_SIZE)`.
            # `encode` is str-only in Python, and its result is BYTES, not a
            # str: the lowering returns a MojoBytes * (see _lower_str_method's
            # 'encode' case), so the pre-pass must agree with it.
            if meth == 'encode':
                return 'MojoBytes *'
            if meth in ('expandtabs', 'lstrip', 'rstrip', 'strip', 'lower',
                        'upper', 'title', 'capitalize', 'swapcase',
                        'replace', 'format', 'zfill', 'center', 'ljust', 'rjust',
                        'decode', 'join', 'group'):
                return 'char *'
            if mod == 're' and meth == 'sub':    return 'char *'
            # The match object is the runtime's universal int64_t scalar —
            # its 0 is the `None` result, and the emitter's own
            # `int64_t.<m>() stubbed` arm yields an int64_t identity of the
            # receiver — NOT a 32-bit `int`. Declaring the receiving local
            # `int` narrows the store (`_m = (int)_t`), and the stubbed
            # `.group()` result inherits that narrow type: elab_intu's
            # `re.escape(_m.group(1))` then lowered the 32-bit value
            # straight to `char *` — a "cast to pointer from integer of
            # different size" warning under the self-host's gcc, and the
            # same 32-bit truncation a real 64-bit match-object value would
            # hit. `int64_t` joins identically everywhere (signed vs
            # signed, wider wins), so every other consumer of this answer
            # is untouched.
            if mod == 're' and meth == 'match':  return 'int64_t'
            if mod == 're' and meth == 'search': return 'int64_t'
            if mod == 'os' and meth in ('getcwd', 'path'): return 'char *'
            if mod == 'os' and meth == 'listdir': return 'MojoList *'
            if mod == 'sysconfig' and meth == 'get_config_var': return 'char *'
            # `sys.getfilesystemencoding()` / `sys.getdefaultencoding()` /
            # `sys.getfilesystemencodeerrors()` lower to an interned `char *`
            # literal (emit_methods.py's `sys` row, which this must agree
            # with). PEP 686 makes UTF-8 the default encoding. Answering the
            # generic `sys.*` `int` here typed the local `int` for every
            # pre-pass that asks this function -- above all
            # `discover_closures`, whose capture list becomes the env struct:
            # a nested `def` capturing `encoding` got an `int encoding` field
            # and the pointer stored into it was truncated to 32 bits (or,
            # beside a branch that assigns the real `char *`, a hard
            # "assignment to 'int' from 'char *'" gcc error).
            if mod == 'sys' and meth in ('getfilesystemencoding', 'getdefaultencoding',
                                          'getfilesystemencodeerrors'):
                return 'char *'
            if mod == 'sys': return 'int'
            # `struct.Struct(...)` / `struct.pack(...)` / `struct.unpack(...)`:
            # the module-level runtime constructors whose results are NAMED,
            # non-container handle types with their own attribute reads
            # (`MojoStructFmt *`'s `format`/`size` and its five pack/unpack
            # methods), which is what makes the erasure VISIBLE for them —
            # unlike a returned `MojoBytes *`, whose contents still read fine
            # through a wrongly-boxed int64_t on this runtime.
            #
            # This is the table `_lower_struct_module_call` (the authoritative
            # lowering) is itself driven by, read here so the two cannot
            # disagree; the guards mirror that branch's exactly — a known
            # local/param named `struct` is not the module, and a call with
            # keyword arguments is not one it lowers. Without this row a
            # function whose only `return` is `struct.Struct("<HH")` was
            # declared `int64_t`, so its body boxed the real handle through
            # `void *` to satisfy the prototype, and the consumer's `s.size`
            # degraded to `_mojo_dispatch_getattr` on an untyped value —
            # `AttributeError: size` from a program CPython runs cleanly.
            if (mod == 'struct' and meth in gimple_ctypes._STRUCT_MODULE_FN_RETVALS
                    and mod not in gen.var_types
                    and not getattr(node, 'kwargs', None)):
                return gimple_ctypes._STRUCT_MODULE_FN_RETVALS[meth]
            # dict.keys()/.values()/.items(): _lower_dict_method (below)
            # lowers all three to a real `MojoList *` (mojo_dict_keys/
            # _values/_items) — but this pre-pass had no case for them at
            # all. Unlike the string-only methods just above, gating this
            # on `self.var_types.get(mod)` doesn't work: this pre-pass
            # (_collect_return_types/_infer_return_type, Pass 2b) runs
            # BEFORE a function's own LOCAL variable types are known —
            # `modules = {}` earlier in the SAME function body being
            # scanned hasn't been recorded into var_types yet at this
            # point (same blind spot the .read()/.readline() note above
            # already documents for `with open(...) as f:`). Treated the
            # same way as the "Unambiguous string-only methods" block
            # just above instead: `.keys`/`.values`/`.items` are
            # dict-view-only method NAMES in this codebase's supported
            # subset (no other builtin container type has them), so
            # unconditionally returning MojoList* here is safe by the
            # same reasoning that block already uses. Real:
            # Lib/modulefinder.py's `find_all_submodules` has an early
            # bare `return` (None) followed by `return modules.keys()`;
            # the wrong int64_t forward-declaration against a body that
            # actually returns a MojoList* pointer produced GCC's honest
            # `-fgimple` refusal ("invalid conversion in return
            # statement"). See CODEGEN_generator_function_Lib_
            # modulefinder.md.
            if meth in ('keys', 'values', 'items') and not node.args:
                return 'MojoList *'
            # A receiver that IS a registered user struct was already resolved
            # through its mangled method symbol at the TOP of this branch —
            # see that block's comment for why the name-keyed rows above must
            # not be allowed to answer first. Nothing left to do here.
        # os.path.basename(...)/.splitext(...)/etc.: node.func.obj here is
        # itself a MemberExpr (os.path), not a plain IdentExpr, so the
        # `mod == 'os'` branch above never matches this chained shape at
        # all — this pre-pass had no case for it whatsoever. Mirrors the
        # real lowering (the os.path.* block in lower_expr): basename/
        # expanduser return char*, splitext returns a 2-element char*
        # list. Real bug found via
        # `os.path.splitext(os.path.basename(input_file))[0]` in fire.py's
        # build_executable: the parameter fix above still left this local
        # variable declared int64_t (a real char* pointer value shown as
        # a raw address by print()).
        elif (isinstance(node.func.obj, gimple_ctypes.MemberExpr)
                and isinstance(node.func.obj.obj, gimple_ctypes.IdentExpr)
                and node.func.obj.obj.name == 'os' and node.func.obj.member == 'path'):
            if node.func.member in ('join', 'basename', 'expanduser', 'abspath', 'normpath', 'realpath'):
                # (`abspath`/`normpath`/`realpath` lower to a `char *` too -- see
                # their rows in emit_methods -- so a local bound from one is a
                # string, not the int64_t default. `dirname` is deliberately
                # absent: it answers a WORD for a bytes argument.)
                # `join` included (measured flip): without a row here the
                # answer fell to the chained `.join` row below, which fires
                # only while `_quick_type(os.path)` is `char *` — and that
                # receiver's answer is `_known_field_type('path')`, an
                # unambiguous-member search over the registered struct fields
                # that flips to None as more unrelated structs register a
                # `path` field. Measured: `RUNTIME = os.path.join(HERE,
                # 'runtime')` (defined at top level in monomorphize.py,
                # imports.py, build_stdlib_dylib.py, driver.py, comptime.py)
                # inferred `char *` in an early gen_module pass and `int64_t`
                # in a later one, so the registration loop's (name, c_type,
                # g_mtype) dedup appended BOTH triples and the C struct got
                # two `RUNTIME` members ("duplicate member 'RUNTIME'"). The
                # lowering (`int_join` -> char*) and exprtypes' os.path row
                # both answer char* for join; this makes this estimator agree
                # with them unconditionally.
                return 'char *'
            if node.func.member in ('splitext', 'split', 'splitdrive', 'splitroot'):
                # All string-tuple results in this codegen's model —
                # splitext -> [root, ext] (int64_t_splitext + a built list),
                # split -> [head, tail] (int64_t_path_split),
                # splitdrive -> [drive, tail], splitroot -> [drive, root, tail].
                return 'MojoList *'
        # Chained string methods, e.g. `s.replace(a, b).replace(c, d)` —
        # the receiver here is itself a CallExpr (the inner .replace()),
        # not a plain IdentExpr, so the `isinstance(node.func.obj,
        # IdentExpr)` branch above never matches this shape at all. Same
        # class of gap as the os.path.* chained case just above: without
        # this, format_token()'s `tok.value.replace(...).replace(...)`
        # (fire_compiler.py's own tokenizer dump helper) declared its
        # result int64_t, corrupting the pointer on every read.
        if (node.func.member == 'encode'
                and gimple_ctypes.TypeLattice.is_cstr(gen._quick_type(node.func.obj))):
            return 'MojoBytes *'
        if (node.func.member == 'join'
                and gimple_ctypes.TypeLattice.is_bytes(gen._quick_type(node.func.obj))):
            # `b"".join(parts)` answers MojoBytes *, not the word: without
            # this row the estimator fell to int64_t, so a list local
            # rebound from the join never entered mixed_container_locals
            # and the store refused MojoBytes*->MojoList* (tarfile
            # _Stream._read's `t = [...]; t = b"".join(t)` shape).
            return 'MojoBytes *'
        if (node.func.member in ('expandtabs', 'lstrip', 'rstrip', 'strip', 'lower',
                    'upper', 'title', 'capitalize', 'swapcase',
                    'replace', 'format', 'zfill', 'center', 'ljust', 'rjust',
                    'decode', 'join')
                and gimple_ctypes.TypeLattice.is_cstr(gen._quick_type(node.func.obj))):
            return 'char *'
        _mrc = gimple_exprtypes._method_registered_return(gen, node)
        if _mrc and gimple_ctypes.TypeLattice.is_bool(_mrc):
            return '_Bool'
    # Frame/code attributes that are strings (a module using `sys._getframe`; see
    # emit_exprs._lower_MemberExpr): without this a function returning `f.f_code.co_name`
    # was inferred int64_t and the name printed as a pointer.
    if (len(gen._frames_mods) > 0 and isinstance(node, gimple_ctypes.MemberExpr)
            and node.member in ('co_name', 'co_qualname', 'co_filename')):
        return 'char *'
    if isinstance(node, gimple_ctypes.MemberExpr):
        # A modelled module attribute (see _MODULE_ATTR_CTYPES's docstring
        # for why this lookup is shared with the lowering) has a settled
        # ctype. Checked BEFORE the generic struct-field path: the
        # receiver is a module marker, so `sn` is empty, `_fields` is
        # empty, and the fallthrough would report the scalar `int64_t`
        # while the lowering produced a real `MojoDict *` / `MojoList *`.
        _mat = gimple_ctypes._module_attr_ctype(
            gimple_ctypes._as_str(node.obj.name)
            if isinstance(node.obj, gimple_ctypes.IdentExpr) else '',
            _as_str(node.member))
        if _mat:
            return _mat
        ot: str
        ot = gen._quick_type(node.obj)
        if (gimple_ctypes.TypeLattice.is_tstr_template(ot)
                and node.member in ('strings', 'interpolations', 'values', '<parts>')):
            return 'MojoList *'
        sn: str
        sn = gimple_exprtypes._struct_name_of(ot)
        _fields = gen.struct_field_types.get(sn, {})
        if node.member in _fields:
            return _fields[node.member]
        # A CLASS attribute (not an instance field): `_lower_MemberExpr`'s
        # class-attribute branch redirects the read to the
        # `_classattr_<Cls>__<attr>` global and returns that global's
        # SEMANTIC type, which is what `_global_var_types` holds (the POINTEE
        # type for a per-execution cell, `_cattr_instance_read` dereferences
        # the cell). Without this arm the estimator fell to the int64_t
        # default while the lowering produced a real pointer: a method whose
        # SOLE `return` was a captured enclosing name (`return s`, an
        # enclosing `s: str`, which the class-capture pass rewrites to
        # `self._cap_s`) declared `int64_t C_tag (...)` against a body that
        # returned a `char *`, so the string's ADDRESS was printed in decimal
        # at exit 0. Both the bare `return s` and a rebound `s` hit it; the
        # latter was a loud refusal before the capture became by-reference.
        _cattrs = (getattr(gen, '_class_attrs', None) or {}).get(sn)
        if _cattrs and node.member in _cattrs:
            _cgt = (getattr(gen, '_global_var_types', None) or {}).get(
                _cattrs[node.member])
            if _cgt:
                return _as_str(_cgt)
        # `node.member` isn't a real FIELD on this struct — it may be a
        # bound METHOD/`@property` read without call syntax (`self.
        # filename.parent`, `filename` a 0-arg method/property). Real
        # codegen (_lower_MemberExpr's object-lowering path) auto-
        # invokes such a value before doing the outer member lookup —
        # this static type-guessing pre-pass (used by _infer_return_
        # type/_collect_return_types to pick a function's own C return
        # type from its `return` statements) must mirror that or a
        # `return self.prop.attr`-shaped return silently defaulted to
        # int64_t against a body that actually returns a real pointer:
        # the compiled function's OWN declared C return type disagreed
        # with what its body computed (the `.attr` field read itself
        # was already correct — only the enclosing function's
        # signature was wrong). Same struct-method detection
        # `_lower_MemberExpr` itself already uses to recognize "this
        # member is a bound-method value, not a field" (see that
        # method's `_lower_bound_method_value` call site). See bugs/
        # COMPILE_FAIL_zipfile__path___init__.md.
        #
        # When a MemberExpr refers to a method (not a field) and is used
        # as a VALUE (not called), it produces a MojoBoundMethod *.
        # This happens in return statements like `return self.method`,
        # assignments like `x = self.method`, or arguments like `foo(self.method)`.
        # In all these cases, the MemberExpr is not wrapped in a CallExpr.
        if sn and (f"{sn}_{node.member}" in gen.func_return_types
                   or _sms_key(sn, node.member) in gen._struct_method_signatures):
            # A bare MemberExpr for a method is a bound method value.
            return 'MojoBoundMethod *'
        # pathlib.Path attribute reads on a path-shaped char* value —
        # `.name` is basename and `.parent` is dirname, both real char*
        # results (see _lower_MemberExpr's matching char*-receiver case).
        if gimple_ctypes.TypeLattice.is_cstr(ot) and node.member in ('name', 'parent'):
            return 'char *'
        # `.parents` on the same path-shaped receiver is the ancestor
        # LIST (mojo_path_parents), whose elements are char* — the
        # subscript arm below reads that element type for `[i]` reads
        # (a20n467: `Path(__file__).parents[2]` bound a module global
        # as int64_t, so `SOURCE_DIR / name` divided numerically).
        if gimple_ctypes.TypeLattice.is_cstr(ot) and node.member == 'parents':
            return 'MojoList *'
        # Receiver's struct type unresolved (sn not in struct_field_types —
        # e.g. a free function's `self` param typed int64_t, so ot is
        # int64_t and _fields is empty). Fall back to the same
        # unambiguous-member search _lower_MemberExpr uses for opaque
        # receivers (_known_field_type) so this estimator and actual
        # lowering agree on the field's C type. Without this they
        # diverge: _quick_type says int64_t while lower_expr returns the
        # real field type, and any consumer that precomputes a merge type
        # from _quick_type — notably the and/or short-circuit lowering's
        # `_rq = _quick_type(right); res_type = join(ltype, _rq)` — picks
        # the WRONG container kind for the result temp and then fails to
        # coerce the real value into it (concretely: module_gen's
        # `dict or set or set or set` chain, join(Dict*, int64_t)=Dict*
        # vs actual Set*, "cannot coerce MojoSet * to MojoDict *").
        # `cls.attr` / `ClassName.attr` is a CLASS attribute (a word from the run-time class table
        # when the body never declares it), never a field of some unrelated struct that
        # happens to use the same name (`extra`): no field search.
        if (isinstance(node.obj, gimple_ctypes.IdentExpr)
                and (node.obj.name == 'cls' or node.obj.name in gen._struct_bases)):
            return 'int64_t'
        if not _fields:
            _kt = gen._known_field_type(node.member)
            if _kt is not None:
                return _kt
        return 'int64_t'
    if isinstance(node, gimple_ctypes.ListExpr):  return 'MojoList *'
    if isinstance(node, gimple_ctypes.DictExpr):  return 'MojoDict *'
    if isinstance(node, gimple_ctypes.SetExpr):   return 'MojoSet *'
    if isinstance(node, gimple_ctypes.TupleExpr): return 'MojoList *'
    if isinstance(node, gimple_ctypes.Comprehension):
        # `[x for x in y]`/`{k: v for ...}`/`{x for x in y}`/a
        # generator-expression — a distinct AST node from the literal
        # ListExpr/DictExpr/SetExpr cases just above (fire_compiler.py),
        # which this method had NO case for at all: falling through to
        # the int64_t default at the bottom of this method while the
        # REAL emission (_lower_comprehension, below) constructs and
        # returns a real MojoList*/MojoDict*/MojoSet* pointer. For a
        # function whose SOLE `return` is a bare comprehension (real:
        # Lib/calendar.py's Calendar.monthdatescalendar and 5 sibling
        # methods), this method is what populates the function's
        # forward-declared return type (_collect_return_types) — a
        # wrong int64_t declaration there, against a body that actually
        # constructs/returns a pointer, produces GCC's honest
        # `-fgimple` refusal ("non-trivial conversion in
        # 'integer_cst'"/"type mismatch in binary expression"). Mirrors
        # _lower_comprehension's own kind->type mapping exactly (a
        # generator-expression is converted to a MojoList* there too,
        # per that method's own "convert to list for simplicity"
        # comment) rather than inventing a second, possibly-diverging
        # mapping — an unrecognized kind falls to the SAME int64_t
        # default this method already used for every other
        # unmatched/unsupported node shape (matching
        # _lower_comprehension's own TODO-kind fallback, which emits a
        # plain scalar 0, not a pointer). See
        # CODEGEN_comprehension_return_type_defaults_int64.md.
        if node.kind == 'dict':
            return 'MojoDict *'
        if node.kind == 'set':
            return 'MojoSet *'
        if node.kind in ('list', 'generator'):
            return 'MojoList *'
        return 'int64_t'
    # A slice's type is the type of the object being sliced (mirrors _lower_slice:
    # list slice -> list, str slice -> str, plain pointer -> same pointer).
    if isinstance(node, gimple_ctypes.SliceExpr):
        # A box-holding mixed-container local (`t = [buf]; t = b"".join(t)`)
        # slices by its CURRENT runtime kind: the priming container type
        # _quick_type(obj) answers would declare the result the wrong
        # container and refuse the store (tarfile _Stream._read). The
        # slice result is the box word. (Checked inline over this
        # function's bindings: `mixed_container_locals` lives in the
        # backend tier this module cannot import, and its cache is not
        # yet populated when return-type inference runs.)
        if isinstance(node.obj, gimple_ctypes.IdentExpr) \
                and _qt_mixed_container_name(gen, _as_str(node.obj.name)):
            return 'int64_t'
        _st = gen._quick_type(node.obj)
        if gimple_ctypes.TypeLattice.is_word(_st) and isinstance(node.obj, gimple_ctypes.IdentExpr):
            # The object is a MODULE GLOBAL of this compile, whose semantic
            # type this estimator otherwise never consults (`var_types` is
            # per-function and has no entry for it), so `L[1:]` was the box
            # and every consumer of the slice — `_collect_return_types` first
            # of all — typed it as a scalar. That made `def pick(): return
            # L[1:]` infer `int64_t`, and `print(pick())` then formatted the
            # list POINTER as a decimal.
            #
            # Restricted to the box: a name this function types itself is
            # already answered above, and the ownership guard mirrors
            # `_lower_IdentExpr`'s bare-name global read (the table is
            # whole-program-shared and keyed by bare name, so an inlined
            # sibling module's same-named global is not this module's).
            _sn = _as_str(node.obj.name)
            _g2m = getattr(gen, '_global_to_module', {}) or {}
            _own = getattr(gen, 'module_name', '') or 'root'
            if _sn in (getattr(gen, '_global_var_types', None) or {}) and (
                    _g2m.get(_sn) is None or _as_str(_g2m.get(_sn)) == _own):
                _st = gen._global_var_types[_sn]
        return _st
    if isinstance(node, gimple_ctypes.SubscriptExpr):
        # container[idx]: result is the container's element type, read from the
        # same side-tables the subscript lowering uses. Covers nested reads
        # (outer[i][j]) via the container's nested element type.
        obj = node.obj
        # A slice of a box-holding mixed-container local answers the box
        # word (the SliceExpr arm's rule, at the SubscriptExpr spelling
        # return inference actually reaches).
        if (isinstance(node.index, gimple_ctypes.SliceExpr)
                and isinstance(obj, gimple_ctypes.IdentExpr)
                and _qt_mixed_container_name(gen, _as_str(obj.name))):
            return 'int64_t'
        # sys.argv[i]: a real MojoList * of strings (mojo_get_argv(), see
        # the `sys`/`argv` MemberExpr lowering), but `obj` here is a
        # MemberExpr, not a tracked IdentExpr — this pre-pass had no case
        # for it at all, so it fell through to the int64_t default below.
        # Real bug found via `input_file = sys.argv[1]` in fire.py's own
        # build command handling: the variable got declared int64_t while
        # every value stored in it was actually a char* pointer (same
        # bit pattern, so no crash — just wrong for any later use, e.g.
        # print() showing a raw address instead of the string).
        if (isinstance(obj, gimple_ctypes.MemberExpr) and isinstance(obj.obj, gimple_ctypes.IdentExpr)
                and obj.obj.name == 'sys' and obj.member == 'argv'):
            return 'char *'
        # `<path>.parents[i]`: the ancestor list's elements are char*
        # (mojo_path_parents, see the MemberExpr arm's `parents` case
        # above). The receiver check mirrors that arm's char* gate,
        # plus the opaque `Path(...)` constructor spelling whose
        # quick type is the int64_t default even though its lowered
        # type is char* (a20n467: `Path(__file__).parents[2]` bound
        # the module global int64_t, so `SOURCE_DIR / name` divided
        # the pointer bits numerically).
        if (isinstance(obj, gimple_ctypes.MemberExpr) and obj.member == 'parents'
                and (gimple_ctypes.TypeLattice.is_cstr(_quick_type(gen, obj.obj))
                     or (isinstance(obj.obj, gimple_ctypes.CallExpr)
                         and isinstance(obj.obj.func, gimple_ctypes.IdentExpr)
                         and obj.obj.func.name == 'Path'))):
            return 'char *'
        # os.path.splitext(...)[0]: the CallExpr case above returns
        # 'MojoList *' for splitext's own type, but this needs the
        # *element* type for the subscript — always char* (root, ext),
        # for any index. Same os.path.* blind spot as above; the fact
        # lives in `_ospath_part_ctype`, which the tuple-unpack scan also
        # reads so the two spellings cannot disagree.
        _oc = _ospath_part_ctype(gen, obj)
        if _oc is not None:
            return _oc
        # struct.unpack("<f", buf)[0] / struct.unpack_from(fmt, buf, 0)[2]:
        # the callee's own type is 'MojoList *' (the CallExpr case above),
        # but a subscript of it needs the ELEMENT type, and that is a
        # property of the compile-time format string. Same shape as the
        # os.path.splitext case above: a statically answerable subscript of
        # a call the estimator otherwise only knows the container type of.
        #
        # Without it the enclosing function's PROTOTYPE said int64_t, the
        # body then computed the right double and `(int64_t)` truncated it
        # on return: `def h(): return struct.unpack("<f", b)[0]` returned
        # `1` where CPython returns `1.00390625`. Wrong with no error, in
        # the exact code path this LLM's bf16 rounding depends on.
        _st = _struct_unpack_elem_ctype(gen, obj, node.index)
        if _st is not None:
            return _st
        # A subscript of a dict DISPLAY written inline (`{'stdin': '0',
        # ...}[name]`): the value type is the join of the literal's own
        # values, exactly what the lowering's `mojo_dict_get_<suffix>` reads.
        # Without it the estimator answered the int64_t box, so a function
        # returning one was declared `int64_t` and its `char *` came back as
        # a decimal address.
        if (isinstance(obj, gimple_ctypes.DictExpr) and obj.pairs
                and not isinstance(node.index, gimple_ctypes.SliceExpr)):
            # A `**spread` pair (key `UnaryOp('**')`) contributes values the
            # literal does not spell, so it leaves the answer unknown.
            _dv_types = []
            _dv_spread = False
            for _dp in obj.pairs:
                _dk = _dp[0]
                if isinstance(_dk, gimple_ctypes.UnaryOp) and _dk.op == '**':
                    _dv_spread = True
                    break
                _dv_types.append(gen._quick_type(_dp[1]))
            if not _dv_spread:
                return gimple_ctypes.TypeLattice.join_all(_dv_types)
        # A subscript of a tuple literal (`("a", "b")[0]`) or of any other
        # tuple expression whose slot types are statically knowable from the
        # literal: answer the indexed slot's type when the index is a constant
        # integer, else the joined slot type. Without this the estimator fell
        # through to int64_t and a function returning the slot was declared
        # `int64_t` even when the slot holds a `char *`.
        if (isinstance(obj, gimple_ctypes.TupleExpr) and obj.elements
                and not isinstance(node.index, gimple_ctypes.SliceExpr)):
            _idx = node.index
            if isinstance(_idx, gimple_ctypes.IntLiteral):
                try:
                    _i = int(_idx.value)
                except Exception:
                    _i = None
                if _i is not None and -len(obj.elements) <= _i < len(obj.elements):
                    return gen._quick_type(obj.elements[_i])
            return gen._infer_list_elem_type(obj.elements)
        if isinstance(obj, gimple_ctypes.IdentExpr):
            # `s[i]` where s is a plain char* string: the element is a
            # ONE-CHAR STRING, not a scalar. `_elem_types` has no entry for
            # a string (it is not a container in this runtime), so the
            # subscript fell through to the int64_t default and every
            # consumer read a character CODE where a string belonged —
            # `len("z"[0])` boxed the pointer and answered 0, and
            # `"z"[0] == "z"` compared a pointer to a literal. The
            # emission side answers `char *` (see the char-indexing branch
            # in emit_calls.py's subscript lowering); the estimator has to
            # agree or the enclosing function's prototype contradicts its
            # own body.
            if gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._var_of(gen, _as_str(obj.name))):
                return 'char *'
            # A TUPLE's own per-slot record answers the indexed slot's type.
            # The call site that binds a tuple element to a lambda parameter
            # (`sorted(pairs, key=lambda p: p[0])`) installs this record under
            # the parameter name; asking it here is what lets the estimator
            # say `char *` for a string slot, so the key is compared as a
            # string instead of as its address (the lowering already reads
            # through the same table). A later `_elem_types` answer cannot
            # stand in for it: a tuple's element type is `MojoList *`, the
            # tuple itself, while this is the slot's type.
            _ts: list = []
            if _as_str(obj.name) in gen._tuple_slot_types:
                _ts = gen._tuple_slot_types[_as_str(obj.name)]
            _tsn = node.index
            _tsneg = isinstance(_tsn, gimple_ctypes.UnaryOp) and _tsn.op == '-'
            if _tsneg:
                _tsn = _tsn.operand
            if _ts and isinstance(_tsn, gimple_ctypes.IntLiteral):
                try:
                    _tsi = int(_tsn.value)
                except Exception:
                    _tsi = None
                if _tsi is not None and _tsneg:
                    # `p[-1]` reads the last slot: without this the key of
                    # `key=lambda p: p[-1]` was typed int64_t and str keys
                    # were ordered by their address.
                    _tsi = len(_ts) - _tsi
                if _tsi is not None and 0 <= _tsi < len(_ts):
                    return _as_str(_ts[_tsi])
            # Presence test then indexed read, never `.get(...)`: an untyped
            # `.get()` miss in the compiled compiler is the truthy None box,
            # so `if e:` accepted the miss as an element type.
            _e_key: str = _as_str(obj.name)
            if _e_key in gen._elem_types:
                e = gen._elem_types[_e_key]
                if e:
                    return e
        elif isinstance(obj, gimple_ctypes.SubscriptExpr) and isinstance(obj.obj, gimple_ctypes.IdentExpr):
            _ne_key: str = _as_str(obj.obj.name)
            if _ne_key in gen._nested_elem_types:
                ne = gen._nested_elem_types[_ne_key]
                if ne:
                    return ne
    return 'int64_t'

def _infer_list_elem_type(gen, elements: list) -> str:
    """Determine element C type for a list/set/tuple literal."""
    if not elements:
        return 'int64_t'
    # A `*spread` element is EXTENDED into the literal (`mojo_list_extend`),
    # not stored in it, so the operand's own CONTAINER type is not evidence
    # about the slots it contributes: iterating a `list[int]` yields ints and
    # iterating a `list[str]` yields strings, from operands of the same
    # `MojoList *` shape. Letting it in was measurable — `[0, *a, 9]` joined
    # `int` with the operand's `MojoList *`, so the literal looked
    # heterogeneous, `_list_repr_fn` refused a uniform reader, the generic
    # walker ran, and its "a zero slot is a boxed None" heuristic printed
    # `[None, 1, 2, 9]` where CPython prints `[0, 1, 2, 9]`.
    #
    # What the spread DOES contribute is the ELEMENT type of its operand, under
    # the one rule that keeps every branch honest:
    #
    #   * A `char *` operand is provable: iterating a string yields
    #     one-character STRINGS, whatever else the literal holds. So
    #     `[*"ab"]` is a list of strings and `(0, *"ab")` is a tuple whose
    #     first slot is an int — evidence either way.
    #   * A container operand is only evidence when it is the literal's ONLY
    #     evidence, because otherwise the literal is genuinely heterogeneous
    #     (`[0, *a, 9]` over a list of strings is `[0, 'x', 9]`) and no single
    #     container-wide type describes it. `[*a]` is that case: the literal is
    #     nothing but the spread, so the operand's element type is the whole
    #     answer.
    #
    # An unknown operand answers nothing, which leaves the `int64_t` storage
    # default — the same answer an empty literal takes, for the same reason.
    _spread_types = []
    for _e in elements:
        if not gimple_ctypes.is_star_spread(_e):
            continue
        _op = getattr(_e, 'operand', None)
        if not isinstance(_op, gimple_ctypes.IdentExpr):
            continue
        if gimple_ctypes.TypeLattice.is_cstr(gen._quick_type(_op)):
            _spread_types.append('char *')
            continue
        _oe = gimple_ctypes._elem_name(gen._elem_types.get(_as_str(_op.name)))
        if _oe:
            _spread_types.append(_oe)
    # An explicit loop here too, and for the SAME reason as the `types` one
    # below: `elements` is a `list` PARAMETER, so self-hosted it is a runtime
    # `MojoList *`, and a comprehension over one emits a no-op — which would
    # silently make this function believe a spread-bearing literal had no
    # stored slots at all. The two loops are two halves of one question and
    # are written the same way deliberately.
    stored = []
    for _e in elements:
        if not gimple_ctypes.is_star_spread(_e):
            stored.append(_e)
    if not stored:
        return gimple_ctypes.TypeLattice.join_all(_spread_types) if _spread_types else 'int64_t'
    # Explicit loop (NOT a comprehension): the self-hosted compiler has no
    # lowering for `[f(x) for x in lst]` over a runtime MojoList (the
    # comprehension emits a no-op, leaving `types` NULL -> join_all(NULL)
    # segfault). List comprehension lowering only works for a small
    # hardcoded set of shapes.
    types = []
    for _e in stored:
        _qt = gen._quick_type(_e)
        # A FUNCTION NAME is a CODE ADDRESS, not a `void` value. `_quick_type`
        # can answer `void` for one (`var_types`/`func_return_types` carry the
        # A3 body's void return under the generator's own name), and joining
        # two of them made a tuple literal's element type `void` — then
        # `read_all, _ = handlers(...)` declared `void read_all;` ("variable
        # or field ... declared void", the c-analyzer `datafiles.py` chain).
        # The value the emitters actually produce for a function name is
        # `_callable_value_symbol`'s `void *` (`_funcptr_<sym>`), so that is
        # the storage type the literal must carry.
        if gimple_ctypes.TypeLattice.is_void(_as_str(_qt)) and isinstance(_e, gimple_ctypes.IdentExpr):
            _en0 = _as_str(_e.name)
            if (_en0 in _as_dict(getattr(gen, 'func_return_types', None) or {})
                    or _en0 in _as_dict(getattr(gen, '_generator_api', None) or {})):
                _qt = 'void *'
        types.append(_qt)
    if _spread_types and gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes.TypeLattice.join_all(_spread_types)):
        # A string spread beside non-string slots of its own: the join is
        # `char *`, and `_lower_list_literal` answers that by appending EACH
        # element by its own type (`per_element`), so the ints stay ints.
        # `.append`, not `types = types + ['char *']`: the list-concat
        # operator is not one of the shapes this module's own self-host notes
        # vouch for, and appending is the idiom the loops above already use.
        types.append('char *')
    _joined = gimple_ctypes.TypeLattice.join_all(types) if types else 'int64_t'
    # TWO OR MORE DISTINCT STRUCT POINTER TYPES: the list holds instances of
    # different classes, and no single pointer type can name the slots.
    # Answer with the scalar box — the same answer `TypeLattice.join` already
    # gives for a pair of struct pointers (both pointer, neither char/void),
    # which is what makes a loop over a TWO-class list a dynamic word. The
    # third class is where the left-to-right fold regressed: join(A*, B*)
    # answers int64_t, and join(int64_t, C*) returns the pointer side — the
    # LAST class — so the loop variable was statically typed `C *`:
    # `a.speak()` on an `A` slot read `C`'s layout (a presence word that does
    # not exist in `A`'s) and raised, while CPython calls each instance's own
    # method. With an `int64_t` element type `_gen_for_list` marks the loop
    # variable in `_dyn_word_locals`, and the method call on it goes through
    # the per-tag dispatch that already exists for such words
    # (`_mojo_dispatch_getattr` + `mojo_maybe_bound_call_N`) — no new path.
    _sp_count = 0
    _sp_seen = set()
    for _t in types:
        if not _t or not gimple_ctypes.TypeLattice.ends_in_star(_t):
            continue
        if (gimple_ctypes.TypeLattice.is_voidp(_t) or gimple_ctypes.TypeLattice.is_cstr(_t)):
            continue
        if _t in _sp_seen:
            continue
        _sp_seen.add(_t)
        _sp_count += 1
    if _sp_count > 1:
        return 'int64_t'
    # A HETEROGENEOUS literal is not a string list. `TypeLattice.join`
    # short-circuits to `char *` whenever either side is `char *`, which is
    # right for an arithmetic result and wrong for STORAGE: the joined type
    # then selects `mojo_list_append_str` for EVERY element, so a struct
    # pointer is appended as a string.
    #
    # Measured on the self-host closure: `ast_rewriter.py`'s
    # `args=[bindings['key'], value, IntLiteral(value=1)]` has a `char *`
    # first element and two struct pointers, joined to `char *`, and the
    # `ExprStmt *` was passed where `const char *` is declared -- a hard
    # `-Wincompatible-pointer-types` error.
    #
    # The correct storage type is the SCALAR box, not `void *`: a struct
    # element is stored boxed (an int64_t plus a type tag --
    # `struct_boxed_fields`), which is exactly what joining the two struct
    # pointers already yields. So the fix is only to stop `char *` from
    # winning when it is not the common type. `void *` was tried here and is
    # wrong: appending a scalar element to a `void *` slot needs a cast the
    # list builder does not emit, which is its own `-Wint-conversion` error.
    #
    # The same applies when `char *` wins over a non-pointer (double, int,
    # _Bool): `[1.5, 'one', 'two']` joined to `char *` by the pointer-wins
    # rule in join(), which then read the double's bits as a char pointer and
    # segfaulted. Any non-uniform mix means the literal is heterogeneous.
    if gimple_ctypes.TypeLattice.is_cstr(_joined) and any(
            not gimple_ctypes.TypeLattice.is_cstr(_t) for _t in types):
        return 'int64_t'
    # A literal of NOTHING BUT Python bools is a `_Bool` list, which
    # `_list_repr_fn` routes to `mojo_repr_list_bools` (that helper exists for
    # exactly `[True, False]`, whose elements `_quick_type` already types
    # `_Bool`). The estimate has to be made HERE rather than by teaching
    # `_quick_type` that a `bool`-annotated struct field is a `_Bool`: that
    # estimator also writes the enclosing function's PROTOTYPE and every local
    # declaration, so claiming `_Bool` for a field the lowering really loads as
    # an `int` would write a `_Bool x = <int>` store into a `__GIMPLE` body —
    # which gcc rejects outright. The literal's element type is this
    # function's own decision (it already overrides the join for a literal that
    # spells out a `None`, and `_lower_list_literal` checks that again), so the
    # same kind of override is the right shape here. Only the ALL-bool literal
    # answers `_Bool`: a mixed one joins exactly as before, because
    # `TypeLattice.join` widens `_Bool` to `int` and a genuine 0/1 int must
    # keep printing as one.
    for _e in stored:
        if not gimple_exprtypes.is_python_bool_expr(gen, _e):
            return gimple_ctypes.TypeLattice.join_all(types) if types else 'int64_t'
    return '_Bool'

def _prepass_callee_key(gen, node) -> str | None:
    """Symbol key of a CallExpr's callee for the pre-pass's
    _return_elem_types lookup — mirrors the bare {struct}_{method}
    mangling the call sites and _gen_struct_method's current_func_name
    both use ('self' resolves to the struct being pre-passed)."""
    f = node.func
    if isinstance(f, gimple_ctypes.IdentExpr):
        return f.name
    if isinstance(f, gimple_ctypes.MemberExpr) and isinstance(f.obj, gimple_ctypes.IdentExpr) and f.obj.name == 'self':
        if gen._prepass_struct:
            return f"{gen._prepass_struct}_{f.member}"
    return None

def _list_literal_tuple_slots(gen, v):
    """The per-slot C types of a list LITERAL whose elements are all tuple
    literals of one arity, each slot having one type across the elements; None
    otherwise. `[("bob", 3), ("al", 0)]` gives `["char *", "int64_t"]`.

    The list's own element type is only `MojoList *` (a tuple is a list at the C
    level), so without this record a key lambda `lambda p: p[0]` over such a
    list could not tell its string slot from an int one."""
    if not isinstance(v, gimple_ctypes.ListExpr) or not v.elements:
        return None
    # Explicit typed loops, no `any(<generator>)` / `next(iter(<set>))` /
    # list-of-sets: the self-hosted binary evaluates the generator form
    # truthy and answered `next(iter(ts))` with `TypeError: object is not
    # iterable`. The per-slot "one type across the elements" test is a plain
    # compare of every row's slot against the first row's.
    arity: int = -1
    nrows: int = 0
    cells: list[str] = []
    for el in v.elements:
        if not isinstance(el, gimple_ctypes.TupleExpr) or not el.elements:
            return None
        for _sub in el.elements:
            if isinstance(_sub, gimple_ctypes.UnaryOp) and _as_str(_sub.op) == '*':
                return None
        if arity < 0:
            arity = len(el.elements)
        if len(el.elements) != arity:
            return None
        for _sub in el.elements:
            _qt: str = _as_str(gen._quick_type(_sub))
            cells.append(_qt)
        nrows += 1
    out: list[str] = []
    for _i in range(arity):
        _first: str = cells[_i]
        for _r in range(nrows):
            _cur: str = cells[_r * arity + _i]
            if _cur != _first:
                return None
        out.append(_first)
    return out


def _collect_local_container_elems(gen, stmts: list) -> None:
    """Populate self._prepass_local_elems from a function's assignments:
    a named local holding a container literal / container-returning call,
    or both halves of a `xt, xv = <container-returning call>` unpack."""
    for node in stmts:
        if isinstance(node, gimple_ctypes.AssignStmt):
            t, v = node.target, node.value
            if isinstance(t, gimple_ctypes.IdentExpr):
                e = gen._quick_container_elem(v)
                if e is not None:
                    gen._prepass_local_elems[t.name] = e
                _tslots = _list_literal_tuple_slots(gen, v)
                if _tslots is not None:
                    gen._prepass_local_tuple_slots[t.name] = _tslots
            elif isinstance(t, gimple_ctypes.TupleExpr):
                # `xt, xv = <container-returning call>` — a tuple is
                # homogeneous at the C level, so both targets get the
                # container's element type. A literal RHS assigns each
                # element with its own type (skip).
                if not isinstance(v, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr, gimple_ctypes.SetExpr)):
                    e = gen._quick_container_elem(v)
                    if e is not None:
                        for sub in t.elements:
                            if isinstance(sub, gimple_ctypes.IdentExpr):
                                gen._prepass_local_elems[sub.name] = e
        elif isinstance(node, gimple_ctypes.VarDecl):
            if (isinstance(node.name, str) and ',' not in node.name
                    and node.value is not None):
                e = gen._quick_container_elem(node.value)
                if e is not None:
                    gen._prepass_local_elems[node.name] = e
                _tslots = _list_literal_tuple_slots(gen, node.value)
                if _tslots is not None:
                    gen._prepass_local_tuple_slots[node.name] = _tslots
        elif isinstance(node, gimple_ctypes.IfStmt):
            gen._collect_local_container_elems(node.then_body)
            for _, eb in node.elifs:
                gen._collect_local_container_elems(eb)
            if node.else_body:
                gen._collect_local_container_elems(node.else_body)
        elif isinstance(node, (gimple_ctypes.WhileStmt, gimple_ctypes.ForStmt)):
            gen._collect_local_container_elems(node.body)
        elif isinstance(node, gimple_ctypes.TryStmt):
            gen._collect_local_container_elems(node.body)
            for h in node.handlers:
                gen._collect_local_container_elems(h.body)
            if node.else_body:
                gen._collect_local_container_elems(node.else_body)
            if node.finally_body:
                gen._collect_local_container_elems(node.finally_body)
        elif isinstance(node, gimple_ctypes.WithStmt):
            gen._collect_local_container_elems(node.body)

def _body_container_elem_seed(gen, stmts, base) -> dict:
    """`base` (the ambient container-elem table) plus THIS body's own
    `name = <container>` element types.

    The local-type scan (`_infer_local_var_types_core`) types a subscript
    `nodes[0]` from `gen._elem_types`, but `_reset_func` empties that table
    per function, so during the DECLARATION inference a subscript of a
    container-bound local falls to the int64_t unknown fallback. A name bound
    to that subscript AND to a list literal then has no struct/container
    disagreement to see, keeps the list's C type, and stores the node into
    it — and `isinstance(x, Node)` on it answered False through the
    list-subclass arm (item 7 of the self-host gap list, deleted with its
    fixes: `x = nodes[0]` then `x = [9]` declared `x` the `MojoList *` and
    the node's `isinstance` was dead). Seeding the body's own container
    element types makes the subscript resolve to the element, so the
    conflict is seen and the name is boxed like every other multi-kind
    pointer."""
    out: dict = dict(base)
    def _walk(nodes):
        for nd in (nodes or []):
            if (isinstance(nd, gimple_ctypes.AssignStmt)
                    and isinstance(nd.target, gimple_ctypes.IdentExpr)):
                try:
                    e = gen._quick_container_elem(nd.value)
                except Exception:
                    e = None
                if e:
                    out[_as_str(nd.target.name)] = _as_str(e)
            elif isinstance(nd, gimple_ctypes.IfStmt):
                _walk(nd.then_body)
                for _, eb in (getattr(nd, 'elifs', None) or []):
                    _walk(eb)
                _walk(getattr(nd, 'else_body', None))
            elif isinstance(nd, (gimple_ctypes.ForStmt, gimple_ctypes.WhileStmt)):
                _walk(nd.body)
            elif isinstance(nd, gimple_ctypes.TryStmt):
                _walk(nd.body)
                for h in (getattr(nd, 'handlers', None) or []):
                    _walk(getattr(h, 'body', None))
                _walk(getattr(nd, 'else_body', None))
                _walk(getattr(nd, 'finally_body', None))
            elif isinstance(nd, gimple_ctypes.WithStmt):
                _walk(nd.body)
    _walk(stmts)
    return out

def _quick_row_elem(gen, node) -> str | None:
    """The element type of the ROWS a returned list holds, when each row is a
    container display: `[(it, it + "!") for it in items]` and `[(a, b), (c, d)]`
    have rows whose slots are `char *`. The answer is the join of those slots
    (the same `_prepass_list_elem` a row's own elements get), so a caller that
    iterates the list can read each row's slots by their real type. None when the
    returned value does not hold container rows of a known slot type."""
    if isinstance(node, gimple_ctypes.Comprehension):
        if isinstance(node.element, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr)):
            return gen._quick_container_elem(node.element)
        return None
    if isinstance(node, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr)):
        slots = [gen._quick_container_elem(el) for el in node.elements
                 if isinstance(el, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr))]
        slots = [x for x in slots if x is not None]
        return gimple_ctypes.TypeLattice.join_all(slots) if slots else None
    return None


def _collect_return_elems(gen, stmts: list, acc, rows=None) -> None:
    """Collect container element types of return values (structural walk
    mirroring _collect_return_types). With `rows` (a list), also collect the
    row slot type of each returned list of containers (`_quick_row_elem`)."""
    for node in stmts:
        if isinstance(node, gimple_ctypes.ReturnStmt):
            if node.value is not None:
                e = gen._quick_container_elem(node.value)
                if e is not None:
                    acc.append(e)
                if rows is not None:
                    r = _quick_row_elem(gen, node.value)
                    if r is not None:
                        rows.append(r)
        elif isinstance(node, gimple_ctypes.IfStmt):
            gen._collect_return_elems(node.then_body, acc, rows)
            for _, eb in node.elifs:
                gen._collect_return_elems(eb, acc, rows)
            if node.else_body:
                gen._collect_return_elems(node.else_body, acc, rows)
        elif isinstance(node, (gimple_ctypes.WhileStmt, gimple_ctypes.ForStmt)):
            gen._collect_return_elems(node.body, acc, rows)
        elif isinstance(node, gimple_ctypes.TryStmt):
            gen._collect_return_elems(node.body, acc, rows)
            for h in node.handlers:
                gen._collect_return_elems(h.body, acc, rows)
            if node.else_body:
                gen._collect_return_elems(node.else_body, acc, rows)
            if node.finally_body:
                gen._collect_return_elems(node.finally_body, acc, rows)
        elif isinstance(node, gimple_ctypes.WithStmt):
            gen._collect_return_elems(node.body, acc, rows)

def _scan_scratch_dict(gen) -> dict:
    """The next reusable scratch dict of the type-scan pool, emptied.

    The hermetic type scans (`_infer_return_elem_type`, `_infer_local_var_types`)
    each need a private, throwaway copy of the ambient type maps. They used to
    build it with `dict(base)` on every call, and a copy that is dropped is only
    garbage under CPython: the self-hosted binary has no collector, so each call
    leaked a table of ~1,650 entries plus a strdup of every key.
    `_infer_return_elem_type` runs 153,580 times on a `--dump-full fire.py` (Pass
    2c, once per function per fixpoint round per nesting level): 254 million
    entries, ~23 GB, the dominant cost of the whole compile.

    The scans are strictly nested (each releases what it took in a `finally`),
    so a pool indexed by depth serves them: a scratch dict is emptied when it is
    handed out and refilled from the base, and its table is reused by the next
    scan at the same depth instead of being allocated again. Memory is bounded
    by the deepest nesting, not by the number of calls. `gen._scan_scratch_top`
    is the pool's stack pointer; callers restore it to the value they saw on
    entry."""
    _top: int = gen._scan_scratch_top
    if _top >= len(gen._scan_scratch):
        gen._scan_scratch.append({})
    _d: dict = _as_dict(gen._scan_scratch[_top])
    gen._scan_scratch_top = _top + 1
    _d.clear()
    return _d


def _scratch_dict_copy(gen, src) -> dict:
    """A pooled scratch dict holding a copy of `src` (see `_scan_scratch_dict`).
    The caller takes `mark = gen._scan_scratch_top` BEFORE calling and restores
    `gen._scan_scratch_top = mark` where it restores the dict it replaced."""
    _d: dict = _scan_scratch_dict(gen)
    _d.update(_as_dict(src))
    return _d


def _infer_return_elem_type(gen, body, func_def=None,
                            _base_var_types=None, rows_out=None) -> str | None:
    """Infer the container ELEMENT type a function returns, or None when it
    returns no statically-identifiable container. See _quick_container_elem.

    HERMETIC: runs against a snapshot of the shared type-scratch maps
    (var_types/_elem_types/_dict_val_types/_actual_types) so scanning one
    function's body can neither poison nor be poisoned by the scratch left
    behind by the previously-scanned function in Pass 2c's whole-program
    loop. Before this was hermetic, whatever function happened to be
    scanned just before (module processing order varies with the closure
    import graph) leaked its var_types into this scan and mis-typed unrelated
    callees' tuple returns as int64_t (comptime.py's `ret, params =
    _signature(...)` unpacked params as int64_t -> mojo_strlen(int))."""
    # CLEAN-SLATE scan: derive every fact from THIS body alone. Ambient
    # var_types/_elem_types carry other functions' locals (often common
    # names like 'params'/'ret' typed int64_t), which poisoned tuple-return
    # element inference depending on module processing order.
    _saved = (gen.var_types, gen._elem_types, gen._dict_val_types,
              gen._actual_types, getattr(gen, '_prepass_struct', None))
    # Phase 4 (the `_walk_ast` re-scan bug,
    # closed): the per-call seed used to be built by iterating the
    # ENTIRE tree-shared `func_return_types` dict one setdefault at a
    # time — O(|func_return_types|) interpreted work on EVERY call, and
    # Pass 2c calls this once per function per fixpoint iteration per
    # nesting level (275k calls × ~1800 entries ≈ 500M setdefaults for
    # Lib/contextlib.py). `func_return_types` is provably frozen for the
    # duration of one Pass 2c run (its loop touches only bodies via this
    # scan and writes only `self._return_elem_types`; nothing reachable
    # from here registers return types), so the caller may hoist ONE
    # snapshot of it per run and hand it in as `_base_var_types` — each
    # call then copies that snapshot at C speed instead of re-seeding
    # entry-by-entry. Content is identical either way; when no snapshot
    # is supplied the legacy path below still seeds from
    # gen.func_return_types directly.
    # Scratch dicts come from the depth-indexed pool (`_scan_scratch_dict`), not
    # a fresh `dict(...)` per call: see its docstring for the ~23 GB this saves.
    _scratch_mark: int = gen._scan_scratch_top
    _scratch_vt: dict = _scan_scratch_dict(gen)
    if _base_var_types is not None:
        _scratch_vt.update(_as_dict(_base_var_types))
    gen.var_types = _scratch_vt
    # Seed with facts that are TRUE regardless of processing order: this
    # function's own annotated params, every registered cross-function
    # return type (imported externs + Pass-2a inferred), and the fixed
    # return types of leaf helpers exported by gimple_ctypes.
    if func_def is not None:
        for pname, ptype in (func_def.params or []):
            _var_put(gen, pname, gimple_ctypes._mojo_type(ptype)
                                    if ptype else 'int64_t')
    if _base_var_types is None:
        for k, v in gen.func_return_types.items():
            _var_setdefault(gen, k, v)
    for k, v in KNOWN_LEAF_RETS.items():
        _var_setdefault(gen, k, v)
    _scratch_et: dict = _scan_scratch_dict(gen)
    _scratch_et.update(_as_dict(_saved[1]))   # container elem types stay visible
    gen._elem_types = _scratch_et
    gen._dict_val_types = _scan_scratch_dict(gen)
    _scratch_at: dict = _scan_scratch_dict(gen)
    _scratch_at.update(_as_dict(_saved[3]))
    gen._actual_types = _scratch_at
    gen._prepass_local_elems = {}
    gen._prepass_local_tuple_slots = {}
    # Scalar assignment seeding: `ret = _mojo_type(...)` — record the
    # callee's registered return type for simple Ident targets so the
    # ReturnStmt element walk can type non-container locals. Container
    # locals are handled by _collect_local_container_elems above.
    def _seed_scalar_assigns(nodes):
        for nd in nodes:
            if isinstance(nd, gimple_ctypes.AssignStmt) \
                    and isinstance(nd.target, gimple_ctypes.IdentExpr) \
                    and isinstance(nd.value, gimple_ctypes.CallExpr):
                callee = getattr(nd.value.func, 'name', None)
                if callee and nd.target.name not in gen.var_types:
                    rt = gen.func_return_types.get(callee)
                    if rt is None and callee in ('_mojo_type', '_c_escape', '_safe_name'):
                        rt = 'char *'
                    if rt:
                        _var_put(gen, nd.target.name, rt)
            elif isinstance(nd, gimple_ctypes.IfStmt):
                _seed_scalar_assigns(nd.then_body)
                for _, eb in (getattr(nd, 'elifs', None) or []):
                    _seed_scalar_assigns(eb)
                if nd.else_body:
                    _seed_scalar_assigns(nd.else_body)
            elif isinstance(nd, (gimple_ctypes.ForStmt, gimple_ctypes.WhileStmt)):
                _seed_scalar_assigns(nd.body)
            elif isinstance(nd, gimple_ctypes.TryStmt):
                _seed_scalar_assigns(nd.body)
                for h in nd.handlers:
                    _seed_scalar_assigns(h.body)
            elif isinstance(nd, gimple_ctypes.WithStmt):
                _seed_scalar_assigns(nd.body)

    try:
        _seed_scalar_assigns(body)
        gen._collect_local_container_elems(body)
        acc = []
        gen._collect_return_elems(body, acc, rows_out)
        if not acc:
            return None
        # A heterogeneous tuple whose elements mix a float with a pointer
        # has no single element type (TypeLattice.join would pick the
        # pointer, which then mis-types every slot). Refuse to unify such
        # a mix: leave the int64_t default. The doc that recorded this
        # (DELETED). See commit that fixed the self-host tuple float+ptr mix.
        _has_float = any(gimple_ctypes.TypeLattice.is_float(t) for t in acc)
        _has_ptr = any(gimple_ctypes.TypeLattice.is_pointer(t) for t in acc)
        if _has_float and _has_ptr:
            return None
        return gimple_ctypes.TypeLattice.join_all(acc)
    finally:
        gen.var_types, gen._elem_types, gen._dict_val_types, \
            gen._actual_types, _ps = _saved
        gen._prepass_struct = _ps
        gen._scan_scratch_top = _scratch_mark

def _is_scalar_literal_node(value) -> bool:
    """A DIRECT numeric literal (`5`, `2.5`, `-3`) — the value shape whose
    `int64_t`/`double` type is a real scalar rather than this scan's unknown
    fallback. See `_infer_local_var_types`'s `literal_scalars`."""
    if isinstance(value, (gimple_ctypes.IntLiteral, gimple_ctypes.FloatLiteral)):
        return True
    if isinstance(value, gimple_ctypes.UnaryOp) and value.op in ('+', '-'):
        return _is_scalar_literal_node(value.operand)
    return False


def _local_value_type(gen, value) -> str:
    """The C type an unannotated local takes from one assigned VALUE, for the
    local-variable pre-pass.

    An integer LITERAL contributes `int64_t`, not the `int` `_quick_type` reports
    for a small literal. `int` is what a literal's own type is (right for an
    argument or an operand, where it is converted at the use), but as the
    storage type of a LOCAL it is 32 bits: `var a = 0` followed by `a += 2000000000`
    three times printed 1705032704 where Mojo's 64-bit `Int` and CPython both give
    6000000000, while `var b: Int = 0` was correct. The type lattice already
    widens `int` to `int64_t` when any other assignment to the local is 64-bit, so
    only a local whose every assignment is a small literal or 32-bit arithmetic
    stayed `int`; those accumulators are exactly the ones that overflow.
    Bool literals and everything else keep `_quick_type`'s answer."""
    # A field read (`self._payload`, `obj.field`) takes the field's own C
    # type rather than the int64_t unknown fallback, so a local bound from a
    # container field (`payload = self._payload`) is seeded with the field's
    # container kind (MojoBytes * / MojoList * / ...) instead of int64_t.
    # Without this, the module-pass scratch types `payload` int64_t and the
    # declaration stays `int64_t`-joined, which disagrees with the emit-time
    # container kind and refuses the copy store (`cannot coerce MojoList * to
    # MojoBytes *`, Lib/email/message.py get_payload). Only consult the table
    # while a struct scope is active, so a non-struct MemberExpr keeps the
    # existing fallback.
    if isinstance(value, gimple_ctypes.MemberExpr):
        _obj = value.obj
        _sn = getattr(gen, '_current_struct_name', None)
        # `self.field`: look up in the current struct's field table.
        if (isinstance(_obj, gimple_ctypes.IdentExpr)
                and _as_str(_obj.name) == 'self'
                and _sn
                and isinstance(getattr(gen, 'struct_field_types', None), dict)):
            _fields = gen.struct_field_types.get(_sn)
            if isinstance(_fields, dict) and value.member in _fields:
                _ft = _fields[value.member]
                if isinstance(_ft, str) and _ft:
                    return _ft
        # `x.field` for a parameter/local x of a known struct type: look
        # up the field type in that struct's field table (the struct name
        # is the C type without the trailing ` *`).
        if (isinstance(_obj, gimple_ctypes.IdentExpr)
                and isinstance(getattr(gen, 'struct_field_types', None), dict)):
            _name = _as_str(_obj.name)
            _ot = None
            # Local variable.
            try:
                if hasattr(gen, 'var_types') and isinstance(gen.var_types, dict):
                    _ot = gen.var_types.get(_name)
            except Exception:
                _ot = None
            # Parameter: consult _inferred_param_types for the current
            # function.
            if not (isinstance(_ot, str) and _ot):
                try:
                    _fn_key = getattr(gen, '_local_inference_func', None)
                    if _fn_key:
                        _ipt = getattr(gen, '_inferred_param_types', None)
                        if isinstance(_ipt, dict) and _fn_key in _ipt:
                            _tbl = _ipt[_fn_key]
                            if isinstance(_tbl, dict) and _name in _tbl:
                                _ot = _tbl[_name]
                except Exception:
                    _ot = None
            if isinstance(_ot, str) and gimple_ctypes.TypeLattice.ends_in_star(_ot):
                _sn2 = _ot[:-2].strip()
                _fields2 = gen.struct_field_types.get(_sn2)
                if isinstance(_fields2, dict) and value.member in _fields2:
                    _ft2 = _fields2[value.member]
                    if isinstance(_ft2, str) and _ft2:
                        return _ft2
    if isinstance(value, gimple_ctypes.IntLiteral):
        return 'int64_t'
    # `None` is recorded under its own marker rather than as the `int64_t`
    # box it lowers to. `None` is this codegen's NULL (the pointer-compatible
    # sentinel a `MojoList *` slot can hold), so a local whose ONLY
    # non-container assignment is `None` — `slots = None` then
    # `slots = list(...)` — must keep the container type; boxing it there
    # sent `len(slots)` through `mojo_list_len` on an `int64_t`
    # (`_generator_tuple_yield_slot_ctypes` in this compiler's own source,
    # which is how the self-host build caught it). A local that ALSO takes a
    # real scalar (`q = 5`) still has no single C type and is boxed below.
    if _is_none_literal(value):
        return _NONE_TYPE_MARKER
    _qt = gen._quick_type(value)
    # A call to a known VOID callee is Python's `None` too (`n = nothing()`,
    # `x = c.bump()`): the estimator answers the callee's C `void`, and a
    # local declared from that spelling is invalid C (`void n;` -- "variable
    # or field 'n' declared void", measured on `a = nothing(3)`). The value
    # the lowering hands back for such a call is the None word/box, so the
    # binding takes the same marker a literal `None` takes: it does not
    # narrow a pointer slot joined beside it, and a name bound ONLY this way
    # joins to the int64_t box at the declaration.
    if gimple_ctypes.TypeLattice.is_void(_qt):
        return _NONE_TYPE_MARKER
    return _qt


# Marker `_local_value_type` uses for a `None` assignment (see its
# docstring). Deliberately not a real C type: it is filtered out of both the
# type join and the container-vs-scalar conflict test.
_NONE_TYPE_MARKER = 'NoneType'


_SCALAR_CTYPES = frozenset(('int64_t', 'int', 'double', '_Bool'))


def _aug_assign_value_type(gen, node, target_ctype=None) -> str:
    """The C type of the new value an augmented assignment binds.

    `target OP= value` REBINDS the target to the result of `target OP value`,
    exactly as the emitter lowers it (`_gen_stmt_AugAssignStmt`'s fake
    BinaryOp), so that expression's type is what the local-type pre-pass has
    to join. The one rule `_quick_type`'s plain operand join does not model
    is true division: `/` between two signed integers answers `double`
    (`_lower_binary_tail`'s `int_true_div`). Without this, `x = 9; x /= 2`
    joined only `x`'s integer binding, the local was declared int64_t, and
    the double 4.5 was truncated back to 4 at the store.

    `target_ctype` overrides the TARGET's type when the caller already knows
    the slot it writes into and `gen.var_types` does not (or does not yet):
    a parameter's declared C type is resolved by `funcs_shared._param_ctype`
    before the body's `var_types` exists, and a module global's field type is
    the one Phase 1.7 recorded. The answer must be computed from the REAL
    target kind, not `_quick_type`'s int64_t unknown fallback, or `/` would
    report true division on a pointer slot.

    The emitter's struct/`__iOP__`, runtime-object and boxed-PythonObject
    arms are different: they rebind the target to an object whose static type
    is the TARGET's own, which the join of the target's other bindings
    already carries, so the join below is the right answer for those too.
    """
    op = _as_str(node.op)
    base_op = op[:-1]
    lt = gen._quick_type(node.target) if target_ctype is None else _as_str(target_ctype)
    rt = _local_value_type(gen, node.value)
    # The SAME rule the plain-BinaryOp arm of `_quick_type` and the emitter
    # gate on (`_true_div_cotype`), so the augmented-assignment join cannot
    # drift from either. Deliberately NO box gate here, unlike the plain
    # arm: `c /= 2` on a PythonObject local today joins the double, and the
    # body then declares `c` double and stores the box word into it through
    # a value conversion (`a = PythonObject(34); a /= 2` prints 17.0, the
    # CPython answer for 34 / 2) — the plain-assignment arm is the one whose
    # int64 answer the box emitter shape contradicts, and only that one
    # gates on `_py_box_expr`.
    return gimple_ctypes.augmented_result_ctype(base_op, lt, rt)


def _is_confident_scalar(gen, value) -> bool:
    """Whether `value`'s `_quick_type` answer is a REAL scalar rather than
    this scan's `int64_t` unknown fallback. Used by `_infer_local_var_types`
    to decide whether an int-vs-container disagreement is trustworthy enough
    to box the local. A `double`/`_Bool` is always real (they are never the
    fallback); an `int64_t` is real only when it traces to a literal, a
    known scalar variable/parameter, or an arithmetic/comparison built
    entirely from such."""
    if value is None:
        return False
    if isinstance(value, (gimple_ctypes.IntLiteral, gimple_ctypes.FloatLiteral,
                          gimple_ctypes.BoolLiteral)):
        return True
    if isinstance(value, gimple_ctypes.UnaryOp) and value.op in ('+', '-'):
        return _is_confident_scalar(gen, value.operand)
    qt = None
    try:
        qt = gen._quick_type(value)
    except Exception:
        qt = None
    if qt not in _SCALAR_CTYPES:
        return False
    if isinstance(value, gimple_ctypes.IdentExpr):
        name = _as_str(value.name)
        # A known local/parameter (seeded into var_types during the scan)
        # or a module global whose own type is recorded is a real scalar
        # read, not the unknown-name fallback.
        if name in getattr(gen, 'var_types', {}) or {}:
            return True
        if name in getattr(gen, '_own_global_var_types', {}) or {}:
            return True
        return False
    if isinstance(value, gimple_ctypes.BinaryOp):
        # Comparisons always yield a real bool.
        if value.op in gimple_ctypes._CMP_OPS or value.op in ('in', 'not in'):
            return True
        if value.op in ('and', 'or'):
            return (_is_confident_scalar(gen, value.left)
                    and _is_confident_scalar(gen, value.right))
        # Arithmetic: confident only when both sides are confident scalars.
        return (_is_confident_scalar(gen, value.left)
                and _is_confident_scalar(gen, value.right))
    # Conservative for everything else (calls, subscripts, ...): the
    # `_quick_type` answer may be a real container/pointer or the fallback,
    # and we cannot tell without deeper analysis.
    return False


def _body_pybox_locals(gen, body: list):
    """`(names, double_bits)` — the PythonObject box locals `body` binds,
    in statement order, the SAME recording shapes the emission sites use
    (emit_stmts' VarDecl / AssignStmt / AugAssignStmt arms, all of them
    `_py_box_expr` over the value). The true-division rule in `_quick_type`
    must gate on exactly this set — "the pre-pass must see the same box set
    the emitter does" — but emit_stmts populates `gen._pybox_vars` only
    DURING emission, after `_infer_local_var_types` has run, so the
    pre-pass and the return scan each compute it from the body and install
    it around their own walk (a copy, never the live set: emission reads
    the live one and it is restored unchanged).

    The walk runs on a scratch copy of the two gen sets — installed around
    it, so `_py_box_expr`'s IdentExpr arm resolves alias and box-propagation
    chains (`c = a / b` with box `a`) the way emission resolves them — and
    repeats until stable, so an alias bound before its source's box
    registration still resolves. Same bound-and-break idiom as
    `_prebound_local_ctypes`: `note` is idempotent and each round only ever
    adds names, so it terminates; the bound is a backstop."""
    from mojo.middle.calls_shared import _py_box_expr
    from mojo.middle.infra_infer import _each_binding
    names: set = set()
    dbl: set = set()
    stmts = _each_binding(body or [])
    _saved_b = getattr(gen, '_pybox_vars', None)
    _saved_d = getattr(gen, '_pybox_double_vars', None)
    gen._pybox_vars = names
    gen._pybox_double_vars = dbl
    try:
        for _round in range(4):
            _before = (len(names), len(dbl))
            for _s in stmts:
                _n = None
                _v = None
                _kind = None
                if (isinstance(_s, gimple_ctypes.AssignStmt)
                        and isinstance(_s.target, gimple_ctypes.IdentExpr)
                        and _s.value is not None):
                    _n = _as_str(_s.target.name)
                    _v = _s.value
                    _kind = 'assign'
                elif (isinstance(_s, gimple_ctypes.VarDecl)
                        and isinstance(getattr(_s, 'name', None), str)
                        and ',' not in getattr(_s, 'name', '')):
                    _n = _as_str(_s.name)
                    _v = getattr(_s, 'value', None)
                    _kind = 'vardecl'
                elif (isinstance(_s, gimple_ctypes.AugAssignStmt)
                        and isinstance(_s.target, gimple_ctypes.IdentExpr)):
                    _base = _as_str(_s.op)[:-1]
                    if _base in ('+', '-', '*', '/', '%', '**'):
                        # The same fake BinaryOp the emission's AugAssign
                        # arm checks (`c += 100` on a box local stays a box).
                        _n = _as_str(_s.target.name)
                        _v = gimple_ctypes.BinaryOp(op=_base,
                                                    left=_s.target,
                                                    right=_s.value)
                        _kind = 'assign'
                if _n is None or _v is None:
                    continue
                _bx, _bd = _py_box_expr(gen, _v)
                if _bx:
                    names.add(_n)
                    if _bd:
                        dbl.add(_n)
                    else:
                        dbl.discard(_n)
                elif (_kind == 'vardecl'
                        and getattr(_s, 'type_ann', None) == 'PythonObject'):
                    # The ANNOTATED box local the emission's VarDecl arm
                    # records (a container/string/number literal RHS, so
                    # `_py_box_expr` misses it); double-bits never set.
                    names.add(_n)
                    dbl.discard(_n)
                elif (_kind == 'assign' and _n in names
                        and isinstance(_v, gimple_ctypes.IntLiteral)):
                    # A tracked box local rebound to a plain int literal
                    # holds a raw number word, never double bits — the
                    # emission's AssignStmt arm discards the stale flag.
                    dbl.discard(_n)
            if (len(names), len(dbl)) == _before:
                break
    finally:
        gen._pybox_vars = _saved_b
        gen._pybox_double_vars = _saved_d
    return names, dbl


def _infer_local_var_types(gen, func: gimple_ctypes.FunctionDef) -> dict[str, str]:
    # A call through a local lambda is answered from the same table the
    # return-type inference reads (see `_lambda_call_ret_table`): `r = f()`
    # with `f = lambda: False` is `_Bool`, not the `int64_t` an unknown callee
    # defaults to. Scoped to this one body, and the table it replaces is put
    # back when it is done.
    from mojo.middle.infra_infer import _lambda_call_ret_table
    # The body's PythonObject box locals, installed for the duration of the
    # scan so `_quick_type`'s true-division gate (`_py_box_expr`) sees the
    # same box set the emitter will build — `c = a / b` on box locals must
    # keep its int64 word, and this scan declares the local.
    _saved_pb = getattr(gen, '_pybox_vars', None)
    _saved_pd = getattr(gen, '_pybox_double_vars', None)
    _pb_names, _pb_dbl = _body_pybox_locals(gen, func.body or [])
    gen._pybox_vars = (set() if _saved_pb is None else set(_saved_pb)) | _pb_names
    gen._pybox_double_vars = (set() if _saved_pd is None else set(_saved_pd)) | _pb_dbl
    try:
        _scratch_mark: int = gen._scan_scratch_top
        _saved_lr = getattr(gen, '_lambda_call_ret_types', None)
        gen._lambda_call_ret_types = _lambda_call_ret_table(gen, func.body or [])
        # The def whose locals are being typed: a call to one of its nested
        # generators (`it = g(2)`, `_nested_generator_api`) is a generator
        # handle only in that scope. Scoped to this body, like the table
        # above.
        _saved_lif = getattr(gen, '_local_inference_func', None)
        gen._local_inference_func = _as_str(func.name)
        try:
            # S6 (FIRE_TSOLVE_LOCALS=1, default off): a local boxed to `int64_t` takes the solver's pointer type.
            # QUALIFIED local import, reached at the use site: funcs_shared
            # imports this module (`_aug_assign_value_type`, at its own use
            # site), so a module-level edge either way is a cycle; and a
            # function-local `from ... import <gen-helper>` escapes the
            # import preamble's `inline_defined` skip (built from top-level
            # imports only), letting the text scan declare the helper beside
            # its own definition — the shape infra_infer's `_fs` uses for
            # the same edge. See test_gimple's
            # `gen_taking_middle_helper_is_never_reached_by_a_local_import`.
            import mojo.middle.funcs_shared as _funcs_shared
            return _funcs_shared._solver_local_adoption(gen, func, _infer_local_var_types_core(gen, func))
        finally:
            gen._lambda_call_ret_types = _saved_lr
            gen._local_inference_func = _saved_lif
            gen._scan_scratch_top = _scratch_mark
    finally:
        gen._pybox_vars = _saved_pb
        gen._pybox_double_vars = _saved_pd


def _infer_local_var_types_core(gen, func: gimple_ctypes.FunctionDef) -> dict[str, str]:
    """Infer local variable types from all assignments in function body.

    Scans all assignments to determine the variable's actual type needs.
    Returns dict mapping var_name → inferred_ctype.
    """
    # Annotated as a real dict: `inferred` is captured by the nested
    # `collect_assigned_types` closure (passed through its lifted env
    # struct), and an unannotated `{}` left that env field / the closure's
    # writes typed int64_t on the self-hosted path, corrupting the dict so
    # the later `for vname in inferred:` SIGSEGV'd in
    # `mojo_dict_iter_key` (`it->dict->slots[it->order[...]]`) while
    # compiling `./mojoc fire.py --dump-full`.
    inferred: dict[str, list] = {}
    # Augmented-assignment bindings, kept apart until the join below: a name
    # whose ONLY binding is an augmented assignment is a parameter/global
    # (their type comes from elsewhere) and must not acquire a local
    # declaration from the result type computed here.
    aug_inferred: dict[str, list] = {}

    # Names assigned a CONFIDENT scalar (a real int/float/bool value, not
    # this scan's `int64_t` UNKNOWN fallback). An `int64_t` in
    # `inferred[vname]` is ambiguous — it is both a real int and the
    # fallback (`site = site + slots[...]` quick-types `site` as int64_t)
    # — so only a confident scalar makes an int-vs-container disagreement
    # trustworthy enough to box (see the conflict test at the bottom). A
    # float needs no such marker: `double` is never the fallback. Confidence
    # is tracked through `_quick_type`'s shape, not just direct literals, so
    # `q = n + 0` (n a real int parameter) boxes too.
    confident_scalars: set = set()
    # name -> the local names it was last/also bound FROM (a copy, a swap, an
    # unpack element), and the names with at least one binding that is NOT
    # just another name (a literal, or arithmetic over proven scalars).
    # Together these are the confident-scalar filter below: a name copied from
    # another name inherits that name's default, not its proof.
    _alias_src: dict = {}
    _direct_scalar: set = set()
    # Names bound by an UNPACK of a single iterable (whose per-element C type
    # this scan does not know, so each target gets the int64_t storage
    # default below). They are not evidence of a scalar at a call site: the
    # element may be a container (`coro.py`'s `real_params`). Recorded for
    # `module_gen`'s container-vs-scalar refusal.
    unpacked_locals: set = set()

    # The bool-visibility bookkeeping for the AssignStmt arm below: the names
    # seeded as `_Bool` in the scratch `var_types` (so a later expression can
    # read one), and the names that turned out to bind a NON-bool value too
    # (which withdraws the seed for good).
    _seeded_bools: set = set()
    _nonbool_bindings: set = set()

    # This pre-pass runs before self.var_types is populated for this
    # function, so _quick_type(IdentExpr(param_name)) falls through to its
    # int64_t default for every parameter reference — e.g. `prefix, rest =
    # raw[:prefix_len], raw[prefix_len:]` (Parser._strip_string_prefix_and_
    # quotes) inferred `rest` as int64_t instead of `char *` even though
    # `raw: str` is explicitly annotated, because `_quick_type(SliceExpr)`
    # resolves through `_quick_type(node.obj)` = `_quick_type(IdentExpr
    # ('raw'))`, which found no var_types entry. `rest` then got compiled
    # as a plain int64_t, so `rest[1:-1]` fell into _lower_slice's
    # generic "raw pointer, no bounds check" fallback instead of calling
    # mojo_cstr_slice — silently keeping every extra byte past the
    # (ignored) stop bound. Seed the annotated parameter types into
    # var_types just for this scan (saved/restored below) so identifier
    # lookups inside it resolve correctly.
    _saved_var_types = gen.var_types
    _scratch_mark: int = gen._scan_scratch_top
    _scratch_lvt: dict = _scan_scratch_dict(gen)
    _scratch_lvt.update(_as_dict(_saved_var_types))
    gen.var_types = _scratch_lvt
    for pname, ptype in (func.params or []):
        if pname not in gen.var_types:
            if ptype:
                _var_put(gen, pname, gimple_ctypes._mojo_type(ptype))
            else:
                # Unannotated parameters default to the boxed int64_t word,
                # matching the compiler's own param typing. Seeding them here
                # (rather than leaving them to `_quick_type`'s unknown fallback)
                # is what lets a confident-scalar test (`q = n + 0`) tell a
                # real int parameter from an unresolved name.
                _var_put(gen, pname, 'int64_t')
    # For-loop binding tracking (CODEGEN_word_typed_locals_lose_their_kind):
    # a `for a in alts` binds `a` on each iteration, but the scan used to
    # ignore that binding and only see later reassignments (e.g. `a =
    # part.upper()`), so the local was typed as the reassignment alone
    # (char *) and an object element arrived as text. Record the binding
    # with the iterable's element type. When the element type is unknown
    # (bare list, no type param) the element is a word of unknown kind; if
    # the same name is also bound to a string OUTSIDE that for-loop, the
    # two are incompatible (object vs string) and the name must be boxed
    # rather than collapsed to char *.
    _for_unknown_elem_loop: dict = {}  # name -> loop id() whose binding is unknown-elem
    _for_scope_stack: list = []  # current enclosing for-loop id()s
    _for_str_conflict: set = set()  # names that need boxing due to for-unknown+str

    def _for_iter_elem_type(it) -> str:
        """Best-effort element type of a for-loop iterable, or '' if unknown."""
        if (isinstance(it, gimple_ctypes.CallExpr)
                and isinstance(it.func, gimple_ctypes.IdentExpr)
                and _as_str(it.func.name) == 'range'):
            return 'int64_t'
        if (isinstance(it, gimple_ctypes.CallExpr)
                and isinstance(it.func, gimple_ctypes.IdentExpr)
                and _as_str(it.func.name) in ('enumerate', 'zip', 'zip_longest', 'reversed')):
            return ''
        it_t = ''
        try:
            it_t = _as_str(gen._quick_type(it))
        except Exception:
            it_t = ''
        if gimple_ctypes.TypeLattice.is_str(it_t) or gimple_ctypes.TypeLattice.is_cstr(it_t):
            return 'char *'
        if gimple_ctypes.TypeLattice.is_bytes(it_t):
            return 'int64_t'
        if gimple_ctypes.TypeLattice.is_dict(it_t):
            # Dict iteration yields keys, whose type is not tracked here.
            return ''
        if gimple_ctypes.TypeLattice.is_list(it_t) or gimple_ctypes.TypeLattice.is_set(it_t):
            try:
                if isinstance(it, gimple_ctypes.IdentExpr):
                    _en = _as_str(it.name)
                    _et = gen._elem_of(_en)
                    if _et and not gimple_ctypes.TypeLattice.is_word(_as_str(_et)):
                        return _as_str(_et)
                    _et2 = gen._elem_of(gen._cname(_en))
                    if _et2 and not gimple_ctypes.TypeLattice.is_word(_as_str(_et2)):
                        return _as_str(_et2)
            except Exception:
                pass
            return ''  # unknown element
        return ''

    def _note_str_binding_for_name(vname: str):
        # A string binding outside the for-loop that gave this name an
        # unknown-element binding means the name holds an object in that
        # loop and a string elsewhere: conflicting.
        if vname in _for_unknown_elem_loop:
            _bound_loop = _for_unknown_elem_loop[vname]
            if _bound_loop not in _for_scope_stack:
                _for_str_conflict.add(vname)

    def _record_for_binding(node):
        _fid = id(node)
        targets = []
        tgt = getattr(node, 'target', None)
        if isinstance(tgt, gimple_ctypes.IdentExpr):
            targets = [tgt]
        elif isinstance(tgt, gimple_ctypes.TupleExpr):
            targets = list(tgt.elements or [])
        elif isinstance(tgt, str):
            _ts = _as_str(tgt).strip()
            # Parenthesized single name `(a)` is one binding; `(a,)` /
            # `(a, b)` are tuple unpacks. The parser keeps the trailing
            # comma on a 1-tuple, so "no comma inside" means simple name.
            if _ts.startswith('(') and _ts.endswith(')'):
                _inner = _ts[1:-1].strip()
                if ',' in _inner:
                    targets = []  # tuple unpack: skip (complex element typing)
                else:
                    if _inner:
                        targets = [gimple_ctypes.IdentExpr(_inner)]
            elif ',' in _ts:
                targets = []  # tuple unpack
            elif _ts:
                targets = [gimple_ctypes.IdentExpr(_ts)]
        if not targets:
            return
        _elem_t = ''
        try:
            _elem_t = _for_iter_elem_type(node.iterable)
        except Exception:
            _elem_t = ''
        for _t in targets:
            if not isinstance(_t, gimple_ctypes.IdentExpr):
                continue
            vname = _as_str(_t.name)
            if not vname:
                continue
            if _elem_t:
                if vname not in inferred:
                    inferred[vname] = []
                inferred[vname].append(_elem_t)
                # string element is confident as string (not a scalar)
                # numeric element is a confident scalar
                if gimple_ctypes.TypeLattice.is_bool(_elem_t):
                    if (vname not in gen.var_types
                            and vname not in _nonbool_bindings):
                        _var_put(gen, vname, '_Bool')
                        _seeded_bools.add(vname)
                elif (gimple_ctypes.TypeLattice.is_int(_elem_t)
                        or gimple_ctypes.TypeLattice.is_float(_elem_t)):
                    if gimple_ctypes.TypeLattice.is_int(_elem_t):
                        confident_scalars.add(vname)
                    elif gimple_ctypes.TypeLattice.is_float(_elem_t):
                        pass
                if (gimple_ctypes.TypeLattice.is_str(_elem_t)
                        or gimple_ctypes.TypeLattice.is_cstr(_elem_t)):
                    # a known-string element: note as string binding for conflict logic
                    _note_str_binding_for_name(vname)
            else:
                # Unknown element type: record as word (int64_t). This is
                # the safe generic type for an arbitrary object.
                if vname not in inferred:
                    inferred[vname] = []
                inferred[vname].append('int64_t')
                _for_unknown_elem_loop[vname] = _fid
                # A string binding already present (from before this loop)
                # means the name is reused across incompatible kinds.
                for _prev in _as_list(inferred[vname]):
                    _ps = _as_str(_prev)
                    if gimple_ctypes.TypeLattice.is_cstr(_ps) or gimple_ctypes.TypeLattice.is_str(_ps):
                        _for_str_conflict.add(vname)
                        break

    def collect_assigned_types(nodes: list):
        """Recursively scan statements and collect types assigned to variables."""
        for node in nodes:
            if isinstance(node, gimple_ctypes.AssignStmt):
                # A FRESH local (`_as_node`), not a reassignment of `node`
                # itself: `node` is the shared `for node in nodes:` loop
                # variable, whole-function-unified to whatever ambient type
                # its OTHER uses across every branch settle on (opaque
                # int64_t, since `nodes` is a heterogeneous statement list)
                # — rebinding the SAME name here does not give it a fresh,
                # independent static type. A brand-new name bound only to
                # `_as_assignstmt_node(node)`'s annotated return type gets
                # its own real `AssignStmt *` typing.
                _as_node = _as_assignstmt_node(node)
                # Use _quick_type instead of lower_expr to avoid incomplete var_types
                if isinstance(_as_node.target, gimple_ctypes.TupleExpr):
                    targets = _as_node.target.elements
                    # Type each unpack target by its own value, never by the
                    # whole RHS: _quick_type(a_tuple) is 'MojoList *', which would
                    # wrongly poison scalar unpack targets (e.g. start, stop, step
                    # = ivals[0], ivals[1], ivals[2]).
                    if (isinstance(_as_node.value, gimple_ctypes.TupleExpr)
                            and len(_as_node.value.elements) == len(targets)):
                        elem_types = [_local_value_type(gen, e) for e in _as_node.value.elements]
                    else:
                        # Unpacking a single iterable: per-element type is
                        # unknown here; use the int64_t storage default.
                        # EXCEPT `text, is_fstring = ..._decode_str_literal_
                        # text(...)`, which returns `(char*, char*)` — the
                        # `is_fstring` slot is genuinely a "" / "1" STRING
                        # (see that helper's own docstring). Pre-typing it
                        # int64_t here re-boxed the per-slot get_str result
                        # into an int64_t local, so `if not is_fstring:`
                        # tested pointer-non-null and an empty-string ""
                        # pointer (non-null) read as truthy → every plain
                        # literal took the f-string path and lost its text.
                        _cv = _as_node.value
                        _is_decode = (
                            isinstance(_cv, gimple_ctypes.CallExpr)
                            and isinstance(_cv.func, gimple_ctypes.MemberExpr)
                            and _cv.func.member == '_decode_str_literal_text')
                        # `_, ext = os.path.splitext(path)`: the parts are
                        # `char *`, a fact the subscript spelling of the same
                        # call already had (see `_ospath_part_ctype`). The
                        # unknown default here typed `ext` int64_t, the body
                        # then declared it `char *` from the emitted slot, and
                        # return inference over `ext[1:]` alternated between
                        # the two across passes.
                        _oc = _ospath_part_ctype(gen, _cv)
                        if _is_decode:
                            elem_types = ['char *'] * len(targets)
                        elif _oc is not None:
                            elem_types = [_oc] * len(targets)
                        else:
                            elem_types = ['int64_t'] * len(targets)
                            for _tu in targets:
                                if isinstance(_tu, gimple_ctypes.IdentExpr):
                                    unpacked_locals.add(_as_str(_tu.name))
                else:
                    targets = [_as_node.target]
                    elem_types = [_local_value_type(gen, _as_node.value)]
                # Index both lists in parallel — `for target, vtype in
                # zip(targets, elem_types)` unpacks a zip 2-tuple, the
                # established boxing bug.
                for _zi in range(min(len(targets), len(elem_types))):
                    target = targets[_zi]
                    vtype = _as_str(elem_types[_zi])
                    if isinstance(target, gimple_ctypes.IdentExpr):
                        vname = _as_str(target.name)
                        if vname not in inferred:
                            inferred[vname] = []
                        inferred[vname].append(vtype)
                        if (gimple_ctypes.TypeLattice.is_cstr(vtype)
                                or gimple_ctypes.TypeLattice.is_str(vtype)):
                            _note_str_binding_for_name(vname)
                        # A BOOL local is the one scalar this scan must make
                        # visible to the statements AFTER its binding, because
                        # `int64_t` erases it with no recovery path (an int 1
                        # and True are the same word). Without this,
                        # `pos = is_positive(n); both = pos and pos; return
                        # both` typed `both` int64_t -- the join saw only the
                        # `and` result, whose left operand was a name this
                        # scratch table did not hold yet -- so the function
                        # returned int64_t and `print(r1, r2, r3)` said
                        # `1 0 0` where CPython says `True False False`
                        # (flow/36). Seeded only while every binding of the
                        # name so far is bool, so a name rebound to a str/int
                        # keeps the ordinary unknown answer; the final join
                        # over `inferred` is unchanged either way.
                        if gimple_ctypes.TypeLattice.is_bool(vtype):
                            if (vname not in gen.var_types
                                    and vname not in _nonbool_bindings):
                                _var_put(gen, vname, '_Bool')
                                _seeded_bools.add(vname)
                        elif vname in _seeded_bools:
                            _seeded_bools.discard(vname)
                            _nonbool_bindings.add(vname)
                            gen.var_types.pop(vname, None)
                        if _is_confident_scalar(gen, _as_node.value) or (
                                isinstance(_as_node.value, gimple_ctypes.TupleExpr)
                                and _zi < len(_as_node.value.elements)
                                and _is_confident_scalar(gen, _as_node.value.elements[_zi])):
                            confident_scalars.add(vname)
                        # The NAME this binding copies from, when it is a plain
                        # copy or a multi-value unpack element. `_is_confident_
                        # scalar` above judges through `gen.var_types`, whose
                        # entry for that source may still be the scan's
                        # `int64_t` default (the source has not been joined
                        # yet), so the post-join filter below needs the edge to
                        # withdraw the confidence again. Measured on
                        # Lib/typing.py: `base_globals, base_locals = base_locals,
                        # base_globals` marked `base_globals` a proven scalar
                        # from `base_locals`'s pre-join default.
                        _src_node = _as_node.value
                        if (isinstance(_src_node, gimple_ctypes.TupleExpr)
                                and _zi < len(_src_node.elements)):
                            _src_node = _src_node.elements[_zi]
                        if isinstance(_src_node, gimple_ctypes.IdentExpr):
                            _alias_src.setdefault(vname, set()).add(
                                _as_str(_src_node.name))
                        elif _is_confident_scalar(gen, _src_node):
                            _direct_scalar.add(vname)
            elif (isinstance(node, gimple_ctypes.AugAssignStmt)
                    and isinstance(node.target, gimple_ctypes.IdentExpr)):
                # `x += 0.5` / `x /= 2`: the target is REBOUND to the
                # expression's result, so its type belongs in the join. The
                # name already has to be bound somewhere else (a parameter,
                # or an assignment this scan records); see `aug_inferred`.
                _aug_name = _as_str(node.target.name)
                if _aug_name not in aug_inferred:
                    aug_inferred[_aug_name] = []
                aug_inferred[_aug_name].append(_aug_assign_value_type(gen, node))
            elif (isinstance(node, gimple_ctypes.VarDecl) and isinstance(node.name, str)
                    and ',' not in node.name):
                # Fresh local, not a `node` reassignment — see the
                # AssignStmt branch's identical comment above.
                _vd_node = _as_vardecl_node(node)
                # `var out = self._buf[a:]` — a VarDecl, not an AssignStmt.
                # Historically this pass "never scans VarDecl" (see
                # _closure_value_locals' docstring), so a `var`-declared
                # local's type fell to the int64_t default, breaking
                # `return out` return-type inference and the local's own
                # declared C type when the initializer is a pointer value
                # (bytes accumulator, sliced field, ...).
                vname = _as_str(_vd_node.name)
                # Empty-string sentinel, NOT `None`: an explicit `_vt: str |
                # None = None` annotation here was NOT enough — this local
                # lives inside a doubly-nested closure (collect_assigned_
                # types nested inside _infer_local_var_types), and that
                # scope's own C-type inference does not honor a local
                # variable's annotation the way parameter annotations are
                # honored elsewhere in this file; it still settled on plain
                # `int` (from the `= None` assignments), and every real
                # `_mojo_type(...)`/`_quick_type(...)` char* result then got
                # TRUNCATED to 32 bits storing into that narrower slot —
                # corrupting the pointer. The later `_vt == 'int64_t'`
                # string compare then read the truncated address and
                # SIGSEGV'd in strcmp, on virtually any VarDecl with a type
                # annotation (i.e. almost any compiled program). Using ''
                # instead of `None` for "unset" keeps every assignment to
                # `_vt` a genuine `char *` literal/result, so there is no
                # int-vs-pointer ambiguity left for the inferencer to get
                # wrong.
                _vt = ''
                if getattr(_vd_node, 'type_ann', None):
                    try:
                        _vt = gimple_ctypes._mojo_type(_vd_node.type_ann)
                    except Exception:
                        _vt = ''
                if (not _vt or gimple_ctypes.TypeLattice.is_word(_vt)) and _vd_node.value is not None:
                    _vt = _local_value_type(gen, _vd_node.value)
                if _vt:
                    inferred.setdefault(vname, []).append(_vt)
                    if (gimple_ctypes.TypeLattice.is_cstr(_vt)
                            or gimple_ctypes.TypeLattice.is_str(_vt)):
                        _note_str_binding_for_name(vname)
                if _is_confident_scalar(gen, _vd_node.value):
                    confident_scalars.add(vname)
            elif isinstance(node, gimple_ctypes.MultiAssignStmt):
                # Fresh local, not a `node` reassignment — see the
                # AssignStmt branch's identical comment above.
                _ma_node = _as_multiassignstmt_node(node)
                # `a = b = ... = expr` (chained assignment): every target
                # receives the SAME value/type (real Python chained-
                # assignment semantics), unlike AssignStmt's TupleExpr
                # unpack case above. Was entirely unhandled here — every
                # target of a chained assignment fell through to this
                # scan's int64_t default regardless of the RHS's real
                # type. See bugs/hard/CODEGEN_multi_assign_local_var_
                # type_not_inferred.md.
                vtype = _local_value_type(gen, _ma_node.value)
                _ma_conf = _is_confident_scalar(gen, _ma_node.value)
                for target in _ma_node.targets:
                    if isinstance(target, gimple_ctypes.IdentExpr):
                        vname = _as_str(target.name)
                        if vname not in inferred:
                            inferred[vname] = []
                        inferred[vname].append(vtype)
                        if (gimple_ctypes.TypeLattice.is_cstr(vtype)
                                or gimple_ctypes.TypeLattice.is_str(vtype)):
                            _note_str_binding_for_name(vname)
                        if _ma_conf:
                            confident_scalars.add(vname)
            elif isinstance(node, gimple_ctypes.IfStmt):
                collect_assigned_types(node.then_body)
                if node.else_body:
                    collect_assigned_types(node.else_body)
                for _elif in node.elifs:  # index, not unpack — tuple-boxing bug
                    collect_assigned_types(_elif[1])
            elif isinstance(node, gimple_ctypes.ForStmt):
                _record_for_binding(node)
                _for_scope_stack.append(id(node))
                collect_assigned_types(node.body)
                if node.else_body:
                    collect_assigned_types(node.else_body)
                _for_scope_stack.pop()
            elif isinstance(node, gimple_ctypes.WhileStmt):
                collect_assigned_types(node.body)
                if node.else_body:
                    collect_assigned_types(node.else_body)
            elif isinstance(node, gimple_ctypes.TryStmt):
                collect_assigned_types(node.body)
                for h in node.handlers:
                    collect_assigned_types(h.body)
                if node.else_body:
                    collect_assigned_types(node.else_body)
                if node.finally_body:
                    collect_assigned_types(node.finally_body)
            elif isinstance(node, gimple_ctypes.WithStmt):
                collect_assigned_types(node.body)
            elif isinstance(node, gimple_ctypes.MatchStmt):
                # A match CAPTURE binds its name exactly like an assignment
                # of the subject (`case v:` binds `v = subject`), and the
                # case bodies hold ordinary rebinds of that name. Neither
                # was scanned, so a capture was declared at emission with
                # the subject's lowered type alone and a later rebind to a
                # wider/different kind truncated into it
                # (`match 7: case v: v = 3000000000` printed the 32-bit
                # truncation; a bool-local subject declared the capture
                # `_Bool`). Join the capture binding on the same terms as
                # any assignment (bool seeding / confident scalars / alias
                # edges included) and walk the bodies so the rebinds join.
                _bound_names = set()
                for _bk in (getattr(gen, '_global_var_types', None) or {}):
                    _bound_names.add(_as_str(_bk))
                for _bk in (getattr(gen, '_own_global_var_types', None) or {}):
                    _bound_names.add(_as_str(_bk))
                for _bk in ('Int', 'UInt', 'Int8', 'UInt8', 'Int16', 'UInt16',
                            'Int32', 'UInt32', 'Int64', 'UInt64', 'Float16',
                            'Float32', 'Float64', 'Bool', 'String',
                            'NoneType', 'type'):
                    _bound_names.add(_bk)
                _subj_type = _local_value_type(gen, node.subject)
                for _mc in (node.cases or []):
                    _pats: list = []
                    _pstack = list(getattr(_mc, 'patterns', None) or [])
                    while _pstack:
                        _p0 = _pstack.pop(0)
                        if (isinstance(_p0, gimple_ctypes.BinaryOp)
                                and _as_str(getattr(_p0, 'op', '')) == '|'):
                            _pstack.insert(0, _p0.right)
                            _pstack.insert(0, _p0.left)
                        else:
                            _pats.append(_p0)
                    for _pat in _pats:
                        _cap_name = ''
                        _cap_type = ''
                        if isinstance(_pat, gimple_ctypes.IdentExpr):
                            _pn = _as_str(_pat.name)
                            # A bare name already bound (a local/parameter
                            # seeded in the scratch table, a global, an
                            # earlier assignment or capture in this scan, a
                            # builtin type spelling) is a VALUE pattern,
                            # not a capture -- the same classification the
                            # emitter's `_match_bound_names` makes.
                            if (_pn == '_' or _pn in _bound_names
                                    or _pn in inferred
                                    or _pn in gen.var_types):
                                continue
                            _cap_name = _pn
                            _cap_type = _subj_type
                        elif isinstance(_pat, gimple_ctypes.CallExpr):
                            # Class pattern: each positional sub-pattern is
                            # a capture of the matched attribute. The
                            # attribute's type is read from the class's
                            # field table when the capture name IS a field
                            # (the common `case Op(n)` over field `n`);
                            # otherwise only the body's rebinds speak, and
                            # the emission arm's own lowered attribute type
                            # covers the un-rebound case.
                            _cls = ''
                            if isinstance(_pat.func, gimple_ctypes.IdentExpr):
                                _cls = _as_str(_pat.func.name)
                            elif isinstance(_pat.func, gimple_ctypes.MemberExpr):
                                _cls = _as_str(getattr(_pat.func, 'member', '') or '')
                            _fields = {}
                            _sft = getattr(gen, 'struct_field_types', None) or {}
                            if _cls and _cls in _sft:
                                _fields = _sft[_cls] or {}
                            for _sub in (getattr(_pat, 'args', None) or []):
                                _sn = _as_str(getattr(_sub, 'name', '') or '')
                                if not _sn or _sn == '_':
                                    continue
                                if not isinstance(_sub, gimple_ctypes.IdentExpr):
                                    continue
                                _cap_name = _sn
                                _cap_type = _as_str(_fields.get(_sn, '') or '')
                                if _cap_type:
                                    if _cap_name not in inferred:
                                        inferred[_cap_name] = []
                                    inferred[_cap_name].append(_cap_type)
                                    if gimple_ctypes.TypeLattice.is_bool(_cap_type):
                                        if (_cap_name not in gen.var_types
                                                and _cap_name not in _nonbool_bindings):
                                            _var_put(gen, _cap_name, '_Bool')
                                            _seeded_bools.add(_cap_name)
                                    elif _cap_name in _seeded_bools:
                                        _seeded_bools.discard(_cap_name)
                                        _nonbool_bindings.add(_cap_name)
                                        gen.var_types.pop(_cap_name, None)
                                _cap_name = ''
                            continue
                        else:
                            continue
                        if not _cap_name:
                            continue
                        if _cap_name not in inferred:
                            inferred[_cap_name] = []
                        inferred[_cap_name].append(_cap_type)
                        if gimple_ctypes.TypeLattice.is_bool(_cap_type):
                            if (_cap_name not in gen.var_types
                                    and _cap_name not in _nonbool_bindings):
                                _var_put(gen, _cap_name, '_Bool')
                                _seeded_bools.add(_cap_name)
                        elif _cap_name in _seeded_bools:
                            _seeded_bools.discard(_cap_name)
                            _nonbool_bindings.add(_cap_name)
                            gen.var_types.pop(_cap_name, None)
                        if _is_confident_scalar(gen, node.subject):
                            confident_scalars.add(_cap_name)
                        if isinstance(node.subject, gimple_ctypes.IdentExpr):
                            _alias_src.setdefault(_cap_name, set()).add(
                                _as_str(node.subject.name))
                        elif _is_confident_scalar(gen, node.subject):
                            _direct_scalar.add(_cap_name)
                    collect_assigned_types(getattr(_mc, 'body', None) or [])
            elif isinstance(node, gimple_ctypes.ExprStmt):
                if isinstance(node.value, gimple_ctypes.WalrusExpr):
                    # `name := expr` used as a bare statement (e.g. `r :=
                    # ShapedRecipe()`) parses as an ExprStmt wrapping a
                    # WalrusExpr, NOT an AssignStmt -- unlike a walrus used
                    # inside a larger expression, this shape was invisible
                    # to this scan entirely, so a local first bound only via
                    # a statement-level `:=` (never a plain `=`) never got an
                    # inferred type here. See box.3d/game/bugs/DYLIB_struct_
                    # list_index_reads_first_field_only_wrong_craft_results.md.
                    vname = _as_str(node.value.name)
                    if vname not in inferred:
                        inferred[vname] = []
                    inferred[vname].append(gen._quick_type(node.value.value))
                    if _is_confident_scalar(gen, node.value.value):
                        confident_scalars.add(vname)
                elif isinstance(node.value, gimple_ctypes.BinaryOp) and getattr(node.value, 'op', None) == ':=' and isinstance(node.value.left, gimple_ctypes.IdentExpr):
                    vname = _as_str(node.value.left.name)
                    if vname not in inferred:
                        inferred[vname] = []
                    inferred[vname].append(gen._quick_type(node.value.right))
                    if _is_confident_scalar(gen, node.value.right):
                        confident_scalars.add(vname)

    # Seed this body's container element types so a subscript of a
    # container-bound local resolves during the scan (item 7 of the
    # self-host gap list, deleted with its fixes: `x = nodes[0]` beside
    # `x = [..]` saw no struct/container conflict and kept the list's C
    # type). Saved/restored like `var_types` above: the seed is this scan's,
    # never the emission table's.
    _saved_elem_types = gen._elem_types
    gen._elem_types = _body_container_elem_seed(gen, func.body, _saved_elem_types)
    try:
        collect_assigned_types(func.body)
    finally:
        gen.var_types = _saved_var_types
        gen._elem_types = _saved_elem_types
        gen._scan_scratch_top = _scratch_mark

    # Augmented assignments join only names the scan already knows are BOUND
    # here. A name whose only binding is `x += v` is a parameter or a global
    # (both typed outside this table), and giving it a local declaration from
    # the join would shadow that type.
    for _aug_name in aug_inferred:
        if _aug_name in inferred:
            inferred[_aug_name].extend(aug_inferred[_aug_name])

# Join all types for each variable using TypeLattice
    # `gen.struct_field_types` keys are the structs this compile has a layout
    # for; shared by the conflicting-container scan below and the
    # string-vs-known-struct reconciliation (Part 5 Issue 2).
    # The table itself, not `set(gen.struct_field_types)`: the helper only tests membership, and the copy was
    # a set of EVERY struct of the compile built on each call (4M live replay entries in a whole-closure compile).
    _known_structs = gen.struct_field_types
    result: dict[str, str] = {}
    for vname in inferred:
        # Drop the `None` marker before joining (see `_local_value_type`):
        # `None` is the NULL sentinel and must not narrow a pointer slot.
        # A name whose only assignment is `None` is still the int64_t box.
        # Explicit loop over `_as_list(...)`: a comprehension over
        # `inferred[vname]` (a dict VALUE, erased to a word once self-hosted)
        # lowers to "comprehension over int64_t" and yields an EMPTY list, so
        # every local fell back to `int64_t` (`x = True` declared `int64_t`).
        types: list = []
        for _tk in _as_list(inferred[vname]):
            _tks = _as_str(_tk)
            if _tks != _NONE_TYPE_MARKER:
                types.append(_tks)
        if not types:
            types = ['int64_t']
        result[_as_str(vname)] = gimple_ctypes.TypeLattice.join_all(types)

    # A local that holds `None` on one path and a value this pass cannot prove
    # is a POINTER on another is the box-holding word, and its slot is forced
    # to `int64_t` here, at the DECLARATION, not only at the emission that
    # happens to lower the store first. `None` and the integer 0 share the
    # bare word, so a scalar slot (`int64_t`/`int`/`_Bool`/`double`) cannot
    # spell None at all: `n = None; if cond: n = f()` where `f`'s return type
    # is unknown declared `n` from that one binding and the None store became
    # a bare 0, so `n in [1, None]` answered as the INTEGER 0 and missed (the
    # same shape read the 0 key out of `d[n]`). The box is the declaration's
    # answer whenever the joined type is a scalar, and `mixed_value_locals`
    # boxes exactly the names recorded here (`gen._none_box_bodies`), so the
    # slot and the stores cannot disagree.
    #
    # A POINTER-joined name is deliberately NOT forced: None is this
    # codegen's NULL there (see `_local_value_type`), so a container, a string
    # or a known struct pointer keeps its pointer slot and its own consumers.
    # An ANNOTATED local is a deliberate single type, a module-level name is a
    # struct field, and an UNPACK TARGET's `int64_t` is the storage DEFAULT
    # rather than evidence (`unpacked_locals`: "the element may be a
    # container"), so none of the three is a box name here — the same three
    # exclusions the rest of this pass and `mixed_value_locals` already make.
    _none_box: set = set()
    try:
        from mojo.middle.infra_infer import annotated_local_names
        _ann_names: set = annotated_local_names(func.body or [])
    except Exception:
        _ann_names = set()
    _globals_tbl = getattr(gen, '_global_var_types', None) or {}
    for _nb in inferred:
        _nb_name = _as_str(_nb)
        _nb_binds = _as_list(inferred[_nb])
        _nb_has_none = False
        for _nb_t in _nb_binds:
            if _as_str(_nb_t) == _NONE_TYPE_MARKER:
                _nb_has_none = True
                break
        if not _nb_has_none:
            continue
        if (_nb_name in _ann_names or _nb_name in _globals_tbl
                or _nb_name in unpacked_locals):
            continue
        _nb_rt = _as_str(result.get(_nb_name))
        if not (gimple_ctypes.TypeLattice.is_int(_nb_rt)
                or gimple_ctypes.TypeLattice.is_float(_nb_rt)
                or gimple_ctypes.TypeLattice.is_bool(_nb_rt)):
            continue
        result[_nb_name] = 'int64_t'
        _none_box.add(_nb_name)
    if _none_box:
        # Keyed by BODY IDENTITY, not by function name: this pass is handed a
        # bare `FunctionDef` (so a struct method's row is keyed
        # `Struct.method` by its caller) while the emission holds
        # `gen._cur_func_body`, and a lifted closure's row is written at its
        # lift. The body is the one thing both sides have in common, and the
        # AST is alive for the whole compile.
        _nbb = getattr(gen, '_none_box_bodies', None)
        if _nbb is None:
            _nbb = {}
            gen._none_box_bodies = _nbb
        _nbb[gimple_exprtypes._nid(func.body)] = _none_box

    # A name the scan called a confident scalar is only that if NONE of its
    # bindings is a container. `confident_scalars.add` is decided while the
    # scan runs, against `gen.var_types` as it is at that statement -- and for
    # an unannotated parameter, or a local not yet rebound to its real kind,
    # that entry is the `int64_t` STORAGE DEFAULT, not proof of a number. A
    # later binding (or a plain copy/swap of a local that is later a
    # container) then makes the name a dict/list/set while the confidence
    # stays.
    #
    # Measured on Lib/typing.py's `get_type_hints`:
    #     base_globals, base_locals = base_locals, base_globals     # swap
    #     base_globals, base_locals = _add_type_params_to_scope(...)
    # marked `base_globals` confident (its `var_types` entry was `int64_t`
    # from `base_globals = globalns`, and the swap's `base_locals` source had
    # not been joined yet), and the `_eval_type(value, base_globals, ...)`
    # call below then counted as "a NUMBER passed where a container is
    # expected". The mixed-container contract refused `_eval_type`'s
    # `globalns` for that -- a parameter whose real call sites pass a dict (or
    # `None`), never a number.
    #
    # Only the mixed-container contract reads this set (`module_gen`'s
    # `_gmh_is_noncontainer_arg`), so dropping a name here can only take away
    # that contract's NUMBER evidence for it; no declaration changes.
    _container_bound: set = set()
    for _cb_name in inferred:
        for _cb_t in _as_list(inferred[_cb_name]):
            _cb_s = _as_str(_cb_t)
            if (gimple_ctypes.TypeLattice.is_list(_cb_s)
                    or gimple_ctypes.TypeLattice.is_dict(_cb_s)
                    or gimple_ctypes.TypeLattice.is_set(_cb_s)):
                _container_bound.add(_as_str(_cb_name))
                break
    # …and the same through a copy/swap edge, to a fixpoint: a name copied
    # from a container-typed one carries a container, however many copies deep.
    _cb_changed = True
    # Names are compared through `_as_str` on both sides: a key read out of `_alias_src` is an
    # untyped word in the compiled compiler, the set holds `char *`, and a raw `in` test never
    # matched, so `_cb_changed` stayed True and this loop never ended (the self-hosted
    # `--dump-full` spun in `_gen_for_dict` and `_elaborate_generic_call`).
    while _cb_changed:
        _cb_changed = False
        for _cb_name in _alias_src:
            _cb_nm = _as_str(_cb_name)
            if _cb_nm in _container_bound:
                continue
            for _cb_src in _alias_src[_cb_name]:
                if _as_str(_cb_src) in _container_bound:
                    _container_bound.add(_cb_nm)
                    _cb_changed = True
                    break
    # …but keep a container-bound name that is also DIRECTLY proven a scalar
    # (a literal or arithmetic binding): `x = 3` beside `x = [1, 2]` really is
    # a number at one of its call sites, and that is the mixed case the
    # refusal exists for. Only a name whose whole claim rests on another
    # name's default is withdrawn.
    _alias_proven: set = set()
    for _ap_name in _direct_scalar:
        _alias_proven.add(_as_str(_ap_name))
    _ap_changed = True
    while _ap_changed:
        _ap_changed = False
        for _ap_name in _alias_src:
            _ap_nm = _as_str(_ap_name)
            if _ap_nm in _alias_proven:
                continue
            for _ap_src in _alias_src[_ap_name]:
                if _as_str(_ap_src) in _alias_proven:
                    _alias_proven.add(_ap_nm)
                    _ap_changed = True
                    break
    for _cb_name in _container_bound:
        if _cb_name not in _alias_proven:
            confident_scalars.discard(_cb_name)

    # Names bound to containers/structs of MORE THAN ONE kind, recorded in
    # their own table because the join above cannot say WHICH of the two
    # situations produced its `int64_t`: a name whose only evidence is
    # unknown, and a name whose evidence is two different containers
    # (`Tools/build/umarshal.py`'s `r_object`, whose `retval` is a list on
    # the LIST branch, a dict on DICT, a set on SET, a frozenset on FROZENSET
    # and a `Code` on CODE).
    #
    # Only the second must NOT be pinned to whichever kind its first
    # assignment site carries: `_gen_stmt_AssignStmt`'s "trust ground truth"
    # rule reads that `int64_t` as a stale scalar hint and declares the local
    # as that one kind, after which every other branch's store is refused by
    # `_sce_simple_emit`'s container-kind guard. The box is the honest
    # answer here, and this says so explicitly rather than leaving the
    # consumer to guess from an `int64_t` that means two different things.
    #
    # A struct pointer counts as a kind: `Code *` vs `MojoList *` is the same
    # "no single C type" situation and the guard refuses it identically.
    # A `MojoTStrTemplate *` handle is a kind too: a name bound to a t-string
    # and then rebound to a number has no single C type, and the pointer-wins
    # join would declare it `MojoTStrTemplate *`, so printing the number read
    # it through `mojo_template_repr` and crashed.
    #
    # `len(set(...))`, and that is load-bearing: `inferred[vname]` is one entry
    # per ASSIGNMENT SITE, so a local assigned the SAME container kind three
    # times produced three identical entries and this read as a conflict.
    # The `TypeLattice.join_all` two lines above had already answered
    # `['MojoSet *', 'MojoSet *', 'MojoSet *', 'int64_t'] -> MojoSet *` — a
    # single kind — and the two disagreed about the same list.
    #
    # The consequence was silent and one-sided: a false conflict makes
    # `_gen_stmt_AssignStmt`'s `_pin_to_ground_truth` False, which DISABLES
    # the three "trust ground truth" rules for that name, so the local keeps
    # whatever `_infer_param_types` guessed for it and every store is then
    # judged against that guess. Real:
    # `Tools/c-analyzer/c_parser/match.py`'s
    # `match_storage(decl, expected)`, whose four branches all assign a SET
    # (`{default}`, `{expected or default}`, `_info.STORAGE` (a frozenset)
    # and a set comprehension) — the parameter's usage-only guess was
    # `MojoList *`, so the set comprehension's store was refused with
    # `cannot coerce MojoSet * to MojoList *` and the whole module fell out
    # of the compiled path.
    conflicting: set = set()
    for vname in inferred:
        _kinds: set = set()
        for _ik in _as_list(inferred[vname]):
            _iks = _as_str(_ik)
            if ((gimple_ctypes.TypeLattice.is_set(_iks) or gimple_ctypes.TypeLattice.is_dict(_iks) or gimple_ctypes.TypeLattice.is_list(_iks) or gimple_ctypes.TypeLattice.is_bytes(_iks))
                    or gimple_ctypes.TypeLattice.is_tstr_template(_iks)
                    or gimple_exprtypes._is_known_struct_ptr_ctype(_iks, _known_structs)):
                # Bytes is a container kind here: `bpayload` bound to
                # `payload.encode(...)` (MojoBytes *) beside `bpayload =
                # payload` (MojoList * in the subclass compile) joined to
                # MojoBytes * and refused the copy store as an incompatible
                # container coercion (Lib/email/message.py get_payload).
                _kinds.add(_iks)
        # A STRING beside a scalar is the same "no single C type" situation
        # as a container beside a scalar (stage 5c rule 2): the join prefers
        # the pointer (`char *`), so `result = "bad"` then `result = n * 2`
        # declared `char *` and the int 0 store became a NULL pointer —
        # `print(attempt("-0"))` said None where CPython says 0
        # (flow/14_try_else_finally). A str is a non-NULL reference, so the
        # other side is a real word; box it like the container/scalar mix.
        _has_str = False
        for _ik in _as_list(inferred[vname]):
            _iks = _as_str(_ik)
            if (gimple_ctypes.TypeLattice.is_cstr(_iks)
                    or gimple_ctypes.TypeLattice.is_str(_iks)):
                _has_str = True
                break
        if not _kinds and not _has_str:
            continue
        # A container kind and a real SCALAR is the same "no single C type"
        # situation as two container kinds, and leaving it to the
        # pointer-wins lattice join is unsound: `q = 2.5; if q > 1: q =
        # [1, 2]` was declared `MojoList *` and the `2.5` store became
        # `q = (MojoList *)2.5`, which is not valid C ("pointer value used
        # where a floating-point was expected"); `q = 5; if q > 1: ...`
        # built but raised `TypeError` at run time because the compare
        # lowered as list-vs-int. The box is the answer there, exactly as
        # for two container kinds.
        #
        # Widened from `len(_kinds) > 1`, but NOT to "any non-container
        # kind": an `int64_t` in `inferred[vname]` is also this scan's
        # UNKNOWN fallback (`site = site + slots[...]` quick-types `site`
        # as int64_t), and boxing on it declared genuinely-one-container
        # locals `int64_t` — measured, `_generator_tuple_yield_slot_ctypes`'s
        # `site` — and broke the self-host closure. `double` is never the
        # fallback, and an INT is trusted only with a direct numeric-literal
        # assignment (`literal_scalars`).
        #
        # `_non_kind` excludes the `None` marker: `None` is the NULL
        # sentinel, pointer-compatible, and `slots = None` then
        # `slots = list(...)` must keep the container type.
        _non_kind: set = set()
        for _nk in _as_list(inferred[vname]):
            _nks = _as_str(_nk)
            if _nks not in _kinds and _nks != _NONE_TYPE_MARKER:
                _non_kind.add(_nks)
        _float_conflict = any(
            gimple_ctypes.TypeLattice.is_float(t) for t in _non_kind)
        # An INT conflict is trusted only when this name was assigned a
        # DIRECT numeric literal — the one `int64_t` that is provably not
        # this scan's unknown fallback. `q = 5` then `q = [1, 2]` boxes;
        # `site = [comprehension]` then `site = site + slots[...]` (whose
        # int64_t is the fallback for the unresolved `site`) does not.
        _int_conflict = (
            _as_str(vname) in confident_scalars
            and any(gimple_ctypes.TypeLattice.is_int(t) for t in _non_kind))
        # A provable STRING and a provable int/float binding: the box is the
        # only representation that holds both (stage 5c rule 2). The evidence
        # is per BINDING NODE, not the joined ctypes list: `int64_t` there is
        # also the unknown fallback, and `out = out + p` over strings
        # quick-types `int64_t` -- trusting that declared the string
        # accumulator boxed and allocated a box per iteration (the 100k-char
        # concat memory test). `_boxed_local_binding_kinds` is the same
        # per-binding classifier the return-slot rule uses, so the two agree.
        _str_word_conflict = False
        if _has_str:
            try:
                import mojo.middle.infra_infer as _ii
                _bk = _ii._boxed_local_binding_kinds(gen, func.body)
                # The per-name kinds are a SET (`_boxed_local_binding_kinds`
                # builds `out.setdefault(nm, set())`). `_as_list` over it
                # read a MojoSet as a MojoList on the compiled path, so the
                # loop below took its elements from the set's hash table
                # (a bad `char *` into `TypeLattice.is_int`). Walk it as the
                # set it is, typed so the iteration yields strings.
                _ks_raw = _bk.get(_as_str(vname))
                _ks: set = set()
                if _ks_raw:
                    _ks = _as_set(_ks_raw)
                _has_int = False
                _has_flt = False
                for _kk in _ks:
                    _kk = _as_str(_kk)
                    if gimple_ctypes.TypeLattice.is_int(_kk):
                        _has_int = True
                    elif gimple_ctypes.TypeLattice.is_float(_kk):
                        _has_flt = True
                _str_word_conflict = _has_int or _has_flt
            except Exception:
                _str_word_conflict = False
        _for_unknown_str_conflict = _as_str(vname) in _for_str_conflict
        if (len(_kinds) > 1 or _float_conflict or _int_conflict
                or _str_word_conflict or _for_unknown_str_conflict):
            conflicting.add(_as_str(vname))
    gen._multi_kind_locals[_as_str(getattr(func, 'name', ''))] = conflicting
    # The unpack targets, per function, for the container-vs-scalar contract:
    # an `int64_t` target of a multi-value unpack is the storage DEFAULT, not
    # proof of a number (a tuple element may be a list).
    _tul = getattr(gen, '_tuple_unpack_locals', None)
    if _tul is None:
        gen._tuple_unpack_locals = {}
        _tul = gen._tuple_unpack_locals
    _tul[_as_str(getattr(func, 'name', ''))] = unpacked_locals
    # The positive half, for the same contract: a local whose binding the
    # pre-pass PROVED scalar (`v = 3`, `q = n + 0`) is a real number, not the
    # `int64_t` box, so it stays proof of a non-container call site. Anything
    # else that lands on `int64_t` (a call/attribute result the pre-pass
    # cannot resolve, an unpack target, an unannotated parameter) is the box
    # and says nothing about the argument's kind.
    _csl = getattr(gen, '_confident_scalar_locals', None)
    if _csl is None:
        gen._confident_scalar_locals = {}
        _csl = gen._confident_scalar_locals
    _csl[_as_str(getattr(func, 'name', ''))] = confident_scalars
    # A conflicting name has no single C type, so its inferred type is the
    # BOX (`int64_t`), not whatever the pointer-wins lattice join answered.
    # For two container kinds the join already lands on `int64_t`; for a
    # container/struct pointer joined with a SCALAR it lands on the POINTER,
    # which is exactly the unsound slot: the scalar store becomes a pointer
    # cast (`q = (MojoList *)5`) and `q > 1` lowers as list-vs-int, refused
    # at run time. This is the declaration half of `_multi_kind_locals`
    # (whose only other effect is to disable the "trust ground truth" pin at
    # the assignment site).
    for _cv in conflicting:
        result[_cv] = 'int64_t'

    # Part 5 Issue 2 — string-vs-known-struct reconciliation.
    #
    # A local reused across assignments — first bound to a string (`x = ""`),
    # later a KNOWN STRUCT value (`x = S(...)`, `S` in `gen.struct_field_types`)
    # — has no single C type in `TypeLattice.join`, which short-circuits
    # `is_cstr` and pointer-wins and answers `char *`. A `char *` slot then
    # loses the struct layout: member reads `x.kind` / `x.name` cannot resolve
    # (C++ `member reference base type 'char *' is not a structure or union`),
    # and `x.name` in particular silently lowers to `os.path.basename` on a
    # `pathlib.Path`-style `char *` receiver (`int64_t_basename` in
    # emit_exprs), reading a struct pointer as a string. This is NOT the
    # conflicting-container case (`_multi_kind_locals` -> `int64_t` box): a
    # string binding beside a known-struct binding has ONE sound C type.
    #
    # matching `_is_known_struct_ptr_ctype`, prefer the known struct POINTER
    # over `char *`/`MojoStr *` when any binding is a known struct AND the
    # joined answer is a string AND the name is not otherwise conflicting.
    # struct-as-pointer convention: `_sce_simple_emit` casts the string
    # binding into the pointer slot (`x = (S *)""`), and `""`/`None` there is
    # a NULL/empty first binding re-assigned before any struct read. `is_cstr`
    # itself is untouched.
    for _sw_name in inferred:
        _sw_key = _as_str(_sw_name)
        if _sw_key in conflicting:
            continue
        _sw_cur = result.get(_sw_key)
        if _sw_cur is None:
            continue
        if not (gimple_ctypes.TypeLattice.is_cstr(_sw_cur)
                or gimple_ctypes.TypeLattice.is_str(_sw_cur)):
            continue
        _sw_first = ''
        _sw_count = 0
        _sw_seen: set = set()
        for _sw_t in _as_list(inferred[_sw_name]):
            _sw_ts = _as_str(_sw_t)
            if (gimple_exprtypes._is_known_struct_ptr_ctype(_sw_ts, _known_structs)
                    and _sw_ts not in _sw_seen):
                _sw_seen.add(_sw_ts)
                if _sw_count == 0:
                    _sw_first = _sw_ts
                _sw_count += 1
        # Exactly one struct kind. Two different known structs joined with a
        # string is a genuine multi-kind conflict, not a string-vs-struct
        # pair; leave it to the conflicting/box path rather than picking one.
        if _sw_count == 1:
            result[_sw_key] = _sw_first

    return result

def _calls_in_stmts(gen, stmts: list, out):
    """Collect every CallExpr reachable from a statement list.

    Phase 4 (the `_walk_ast` re-scan bug,
    closed): the traversal is a pure function of each top-level
    statement's subtree (`_collect_calls` reads no mutable gen state —
    its only gen call, `_fstring_sub_exprs`, re-parses the literal's own
    text from scratch), and every consumer of the collected list only
    READS the yielded CallExpr nodes (isinstance/`.func.name`/`.args`
    inspection; none mutates them or compares identity). So each top-
    level statement's contribution is memoized by id(stmt) in the
    tree-wide shared `gen._calls_in_stmts_cache`, exactly like Phase 2's
    field-scan caches: a statement already walked by any earlier level /
    fixpoint round contributes its cached calls verbatim instead of
    being re-walked O(levels × rounds) times as `imported_stmts` and the
    Pass 1.3d/2c caller-body lists grow."""
    cache = gen._calls_in_stmts_cache
    for n in stmts:
        cached = cache.get(id(n))
        if cached is None:
            sub = []
            _collect_calls_in_stmt(gen, n, sub)
            cached = tuple(sub)
            cache[id(n)] = cached
        out.extend(cached)

def _parse_fstring_parts(gen, inner: str) -> list[tuple[str, str, str, str]]:
    """Parse f-string body into `(kind, text, spec, conv)` 4-tuples, kind
    being 'lit' or 'expr'.

    The `-> list[tuple[str, str, str, str]]` return annotation is
    load-bearing for the self-hosted compiler: without it every slot but
    the first was typed int64_t, so the consumer (`_lower_StringLiteral`'s
    f-string branch) read each part's TEXT as a boxed pointer, ran
    `_c_escape` on the integer bits, and interned an empty string — every
    compiled-codegen f-string collapsed to `""`."""
    parts: list = []
    i = 0
    buf = []
    while i < len(inner):
        c = inner[i]
        if c == '{':
            if i + 1 < len(inner) and inner[i+1] == '{':
                buf.append('{'); i += 2; continue
            if buf:
                parts.append(('lit', ''.join(buf), '', '')); buf = []
            i += 1
            depth = 1
            expr_chars = []
            # A quoted string inside the field (`{"!= 0" if c else "== 0"}`)
            # is opaque to both scans below: its braces do not nest and its
            # `!` / `:` are not a conversion or a spec. Read as syntax, the
            # `!` of `"!= 0"` split the field into the expression `"` and a
            # conversion, and the literal came out as the text `{"}`.
            _q = ''
            while i < len(inner) and depth > 0:
                ch = inner[i]
                if _q != '':
                    if ch == _q:
                        _q = ''
                elif ch == '"' or ch == "'":
                    _q = ch
                elif ch == '{': depth += 1
                elif ch == '}': depth -= 1
                if depth > 0:
                    expr_chars.append(ch)
                i += 1
            expr_src = ''.join(expr_chars)
            # Split the expression from its optional format spec /
            # conversion (`{x:04d}` -> expr "x", spec "04d").
            _spec = ''
            _conv = ''
            _depth = 0
            _q = ''
            for _k, _ch in enumerate(expr_src):
                if _q != '':
                    if _ch == _q:
                        _q = ''
                elif _ch == '"' or _ch == "'":
                    _q = _ch
                elif _ch in '([{':
                    _depth += 1
                elif _ch in ')]}':
                    _depth -= 1
                elif _ch == ':' and _depth == 0:
                    _spec = expr_src[_k + 1:]
                    expr_src = expr_src[:_k]
                    break
                elif (_ch == '!' and _depth == 0
                      and not expr_src[_k + 1:_k + 2] == '='):
                    # `!=` is the operator, not a `!r` conversion.
                    _conv = expr_src[_k + 1:]
                    expr_src = expr_src[:_k]
                    # `{x!r:>8}`: the spec follows the conversion.
                    _cc = _conv.find(':')
                    if _cc >= 0:
                        _spec = _conv[_cc + 1:]
                        _conv = _conv[:_cc]
                    break
            # `{x=}` is the self-documenting form: the source text of the
            # expression, the `=` and any whitespace around it, then the
            # value's repr (or its formatted value when a spec follows).
            _selfdoc = expr_src.rstrip()
            if (_selfdoc.endswith('=') and _selfdoc[-2:] not in ('==', '!=', '<=', '>=')
                    and len(_selfdoc) > 1):
                parts.append(('lit', expr_src, '', ''))
                expr_src = _selfdoc[:-1]
                if _conv == '' and _spec == '':
                    _conv = 'r'
            parts.append(('expr', expr_src.strip(), _spec, _conv))
        elif c == '}' and i + 1 < len(inner) and inner[i+1] == '}':
            buf.append('}'); i += 2
        else:
            buf.append(c); i += 1
    if buf:
        parts.append(('lit', ''.join(buf), '', ''))
    return parts

def _decode_str_literal_text(gen, val: str, is_interp: str) -> tuple[str, str]:
    """Strip a raw StringLiteral.value's f/r/b/u/t prefix and outer quotes,
    returning (text, is_fstring). Shared by plain-string lowering, f-string
    interpolation, and `%`-style string-formatting (which needs the format
    string's literal text at codegen time, before any quoting/escaping).

    `is_interp` is the AST's OWN `StringLiteral.is_interpolated` answer as
    `'1'`/`''`, and it is the only thing that decides whether an f/t prefix is
    on the front to be taken off. It cannot be recovered from `val`: an
    ordinary literal's value is its BODY, so `s = 'f"n"'` arrives here as the
    three characters `f"n"` and a prefix-sniffing walk read them as an f-string
    token — emitting `n` where the source says `f"n"`, on every one of this
    function's eight call sites at once. The parser answers it from the source
    token (`Parser._raw_string_is_ftstring`) and the node carries it, so it is
    passed in rather than re-derived. A plain `str` argument (`''`) is for a
    value that is not a literal at all — a `builtin_module_constant`, a
    synthesized format — and those are already text."""
    # Detect and strip f/r/b/u/t prefix — only if followed by a quote character
    # Regular strings have their quotes already stripped by the parser; f-strings
    # and t-strings (template strings — same `{expr}` interpolation syntax,
    # treated identically here) keep prefix+quotes.
    is_fstring = False
    prefix = ''
    # Index-based prefix walk (was `while val: ... val = val[1:]`). Once
    # self-hosted, a `while` loop that reslices `val = val[1:]` every
    # iteration to shrink it never terminated for an f/r/b-prefixed string
    # (`f"..."`) — the compiled reslice-in-condition-loop didn't make
    # progress, `val[0]` stayed `'f'`, and `_parse_fstring_parts` then spun
    # on a mangled `inner` allocating forever. A single positive slice at
    # the end has no such issue.
    if is_interp == '1':
        is_fstring = True
        _pfx_end = 0
        while _pfx_end < len(val) and val[_pfx_end] in 'fFrRbBuUtT':
            _pfx_end += 1
        prefix = val[:_pfx_end]
        val = val[_pfx_end:]
    # fire_compiler.py's Parser already strips the outer quotes from a plain
    # (non-f/t-string) StringLiteral's value at tokenize time. So if what's
    # left does NOT start with a quote, it is a plain string whose content is
    # final — return it verbatim, INCLUDING any leading characters that look
    # like a prefix (`f"n"`, `r"x"`, `b'x'` are three- and four-character
    # strings, not tokens). Do NOT re-run the quote strip below: a plain
    # string whose CONTENT happens to start and end with a quote — this file's
    # own `'"'` / `"'"` / `'"""'` / `"'''"` literals, and every user string
    # like `"a "` — would otherwise be mangled ( `'"""'` → `''`, so once
    # self-hosted `"anything".startswith(<that literal>)` matched and every
    # user StringLiteral's text was stripped to "" in the emitted pool ).
    if not val or val[0] not in ('"', "'"):
        return prefix + val, ''
    # A value that is ENTIRELY quote characters (this file's own `'"'` /
    # `"'"` / `'"""'` / `"'''"` literals — content, not delimiters) has no
    # inner text to strip. Return it verbatim. Critical once self-hosted:
    # otherwise `'"""'` -> `'"'` (a single `"`), and since this function's
    # own `val.startswith('"""')` argument then IS just `"`,
    # `"anything".startswith('"')` matched and every user `"..."` /
    # `f"..."` literal got its "triple quotes" stripped
    # (`'"vv={x}"'[3:len-3]` == `'={'`), mangling every f-string body ->
    # `_parse_fstring_parts` spun forever.
    _all_quote = True
    for _c in val:
        if _c != '"' and _c != "'":
            _all_quote = False
            break
    if _all_quote:
        return prefix + val, ('1' if is_fstring else '')
    # A NON-interpolated value reached here already stripped: the parser's
    # `_strip_string_prefix_and_quotes` removes the prefix and the outer quote
    # delimiters from every plain (non-f/t) STRING token, triple-quoted
    # placeholder or not, so `val` is the literal's BODY. The only thing the
    # block below can do to a body is remove CONTENT, and it is exactly what a
    # body that both STARTS and ENDS with a quote character needs kept:
    # `x = "'x'"` has the three-character body `'x'`, and `q = "'''x'''"` the
    # seven-character body `'''x'''`; both satisfied every "still carries
    # delimiters" test below and lost their outer characters, so the compiled
    # path printed `x` where CPython prints `'x'` / `'''x'''` (measured; the
    # interpreter and the formal path were already right). An interpolated
    # (f/t) value is the ONE producer that keeps its prefix and quotes — see
    # `_raw_string_is_ftstring`, which returns the token intact — so only it
    # falls through to the strip.
    if not is_fstring:
        return prefix + val, ''
    # val still carries quotes: an f/t-string (the only remaining producer —
    # a plain value returned just above).
    # `len(val) >= 6` / `>= 2`: a value that IS just quote characters (`"""`,
    # `"`, this file's own such literals) starts and ends with the quote but
    # carries no delimited content — a real `"""x"""` is >= 7 chars (>= 6
    # empty), a real `"x"` is >= 3 (>= 2 empty).
    # `val[1:len(val)-1]` not `val[1:-1]`: a negative slice stop, once
    # self-hosted, resolved wrong on the compiled path (`'"AB={x}"'[1:-1]`
    # came back as a single middle char), which mangled every f-string
    # body.
    _vl = len(val)
    if _vl >= 6 and val.startswith('"""') and val.endswith('"""'):
        val = val[3:_vl - 3]
    elif _vl >= 6 and val.startswith("'''") and val.endswith("'''"):
        val = val[3:_vl - 3]
    elif _vl >= 2 and ((val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'"))):
        val = val[1:_vl - 1]
    # Return the is_fstring flag as an EMPTY/non-empty STRING ("", "1")
    # rather than a bool, so the (text, is_fstring) tuple is homogeneous
    # [char*, char*] — the caller unpacks both slots via get_str (the
    # tuple elem type), and a heterogeneous (str, bool) tuple would make
    # Pass 2c infer elem 'int64_t' (it can't type the local `val` as
    # char* with var_types empty), so the caller read val's pointer as an
    # int and the string pool stored its address. All consumers treat
    # is_fstring as truthiness, which "" vs "1" preserves exactly.
    return val, ('1' if is_fstring else '')

def _str_literal_to_slit(gen, str_literal: str) -> str:
    """Convert a raw C string literal to a _slit_ name from the string pool.
    
    Args:
        str_literal: A raw C string literal like '"hello world"' or "'test'"
        
    Returns:
        The corresponding _slit_ name like '_slit_10000'
    """
    # Strip the outer quotes
    if (str_literal.startswith('"') and str_literal.endswith('"')) or \
       (str_literal.startswith("'") and str_literal.endswith("'")):
        val = str_literal[1:-1]
    else:
        val = str_literal
    
    # Escape the string content
    escaped = gimple_ctypes._c_escape(val)

    return gen._intern_string(escaped)

def _subst_idents(gen, expr, mapping: dict):
    """Return a copy of an AST expression with any IdentExpr whose name is in
    `mapping` replaced by the mapped node. Used to rebind `Self`/struct-name
    to a concrete object expression when expanding a struct comptime alias."""
    if isinstance(expr, gimple_ctypes.IdentExpr) and expr.name in mapping:
        return mapping[expr.name]
    if gimple_ctypes.dataclasses.is_dataclass(expr) and not isinstance(expr, type):
        changes = {}
        for f in gimple_ctypes.dataclasses.fields(expr):
            v = getattr(expr, f.name)
            nv = gen._subst_in_value(v, mapping)
            if nv is not v:
                changes[f.name] = nv
        return gimple_ctypes.dataclasses.replace(expr, **changes) if changes else expr
    return expr

def _comptime_bound_text(gen, name: str):
    """The textual value of a comptime-bound NAME, or None when `name` is not
    bound to a value this renderer can spell.

    A bracket argument can be an ordinary identifier bound by an earlier
    `comptime name = value` (`comptime dtype = DType.float32` then
    `compare[dtype](...)`). `_type_expr_to_ann` used to return the identifier
    itself in that case, so the callee was instantiated with its OWN parameter
    name as the argument: `compare[dtype]` became
    `compare_5_dtype_5_dtype_7_verbose_4_True` for BOTH the Float32 and
    Float64 call sites. The two distinct instantiations then collided on one C
    symbol with two different return types (gcc: "conflicting types"), which
    is the stdlib-syntax red `test/math/test_tanh.mojo` names. The value is
    folded here so it substitutes into the callee text exactly like the
    literal branch does.

    Strings are deliberately NOT folded: a string constant would need quoting
    this renderer does not do, and a string-valued comptime is also recorded
    in `_comptime_str_names` (a type alias stored as text is not distinguished
    from a string value there, so leaving strings alone keeps the pre-existing
    behaviour for both). A DType value is rendered in its canonical
    `DType.<name>` spelling, which every dtype reader in the compiler accepts
    (`comptime._dtype_spelling_name`, `types._dtype_token_ctype`,
    `infra_infer._resolve_type`)."""
    vals = getattr(gen, '_comptime_vals', None)
    if not vals or name not in vals:
        return None
    # A bracket PARAMETER of the enclosing function/struct is not a bound
    # value, even when a same-named comptime constant is also in the table
    # (`comptime N = 4` at module scope, and `def f[N: Int]`): the parameter
    # must stay the parameter so the call is reproduced by the OUTER
    # monomorphization, not specialized to the constant of the moment.
    _fn = getattr(gen, '_current_func_node', None)
    if _fn is not None and name in (getattr(_fn, 'comptime_params', None) or ()):
        return None
    if name in (getattr(gen, '_current_struct_type_params', None) or ()):
        return None
    v = vals.get(name)
    # `('DType', 'float32')`, or the tuple's REPR string, which module-level
    # bindings store. A bare `('.', x)` is NOT folded: comptime.py's
    # `_is_dtype_value` records it as an enum variant in general and a dtype
    # only relative to the other operand, so rendering it as `DType.x` here
    # would be a guess.
    if isinstance(v, tuple) and len(v) == 2 and v[0] in ('DType', 'dtype'):
        return f'DType.{v[1]}'
    if isinstance(v, str):
        m = gimple_ctypes.re.match(
            r"^\(\s*'(?:DType|dtype)'\s*,\s*'([^']*)'\s*\)$", v.strip())
        if m:
            return f'DType.{m.group(1)}'
        return None
    if isinstance(v, bool):
        return 'True' if v else 'False'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return _float_type_arg_text(v) or None
    return None


def _comptime_list_elem_ann(gen, node) -> str:
    """One element of a comptime-list bracket argument rendered as text, or
    '' when it has no concrete spelling. The plain ann renderer first; then
    the const folder (`Scalar[Float64](1.0)` folds through its single
    argument, the shape `_exp_taylor`'s coefficients list leads with)."""
    ann = gen._type_expr_to_ann(node)
    if ann:
        return ann
    try:
        v = gen._eval_const(node)
    except Exception:
        v = None
    if isinstance(v, bool):
        return 'True' if v else 'False'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return _float_type_arg_text(v)
    if (isinstance(node, gimple_ctypes.CallExpr)
            and len(node.args or []) == 1 and not (node.kwargs or [])):
        return _comptime_list_elem_ann(gen, node.args[0])
    return ''


def _comptime_list_ann(gen, elems) -> str:
    """`[e1, e2, ...]` for a comptime list's element nodes, or '' when any
    element has no concrete spelling (the caller keeps declining)."""
    parts = []
    for e in elems:
        a = _comptime_list_elem_ann(gen, e)
        if not a:
            return ''
        parts.append(a)
    return '[' + ', '.join(parts) + ']'


def _type_expr_to_ann(gen, node) -> str:
    """Reconstruct a type-annotation string from a type expression node, so
    parametric types in external_call/MLIR positions resolve via _mojo_type.
    e.g. UnsafePointer[Int8] -> 'UnsafePointer[Int8]', c_ssize_t -> 'c_ssize_t'.

    Also doubles as the textual rendering of a COMPTIME VALUE bracket
    argument (`f[1]`, `f[True]`, `f[-1]`) for a comptime-bracket-
    parametrized call (`f[N: Int](...)`, not a type-parametrized generic)
    — see bugs/CODEGEN_comptime_bracket_parametrized_function_calls_
    silently_wrong.md. monomorphize.py's substitution is purely textual
    (`re.sub(r'\\bTP\\b', str(concrete), src)`), so a literal's Python
    repr substitutes into the callee body exactly like a type name does;
    no separate value-vs-type code path is needed downstream, only this
    node-to-string step, which previously returned '' for every literal
    (IntLiteral/BoolLiteral/negative-int UnaryOp), making
    _is_concrete_type_arg reject it and silently falling back to the
    placeholder-0 codegen instead of ever binding/invoking the callee.

    An identifier bound by `comptime name = value` resolves to that value
    (`_comptime_bound_text`), not to its own name — the same defect one level
    further out, and the reason two dtype specializations of one generic used
    to share one mangled symbol."""
    if isinstance(node, gimple_ctypes.IdentExpr):
        _bound = _comptime_bound_text(gen, node.name)
        return _bound if _bound is not None else node.name
    if isinstance(node, gimple_ctypes.SubscriptExpr):
        base = gen._type_expr_to_ann(node.obj)
        idx = node.index
        parts = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
        inner = ', '.join(gen._type_expr_to_ann(p) for p in parts)
        return f"{base}[{inner}]"
    if isinstance(node, gimple_ctypes.MemberExpr):
        return f"{gen._type_expr_to_ann(node.obj)}.{node.member}"
    if isinstance(node, gimple_ctypes.IntLiteral):
        return str(node.value)
    if isinstance(node, gimple_ctypes.FloatLiteral):
        return _float_type_arg_text(node.value)
    if isinstance(node, gimple_ctypes.BoolLiteral):
        return 'True' if node.value else 'False'
    if isinstance(node, gimple_ctypes.StringLiteral) and not node.is_bytes:
        return repr(node.value)
    if isinstance(node, gimple_ctypes.DottedLiteral):
        return '.' + node.path
    if isinstance(node, gimple_ctypes.UnaryOp) and node.op == '-' and isinstance(node.operand, gimple_ctypes.IntLiteral):
        return str(-node.operand.value)
    # A sign chain over an integer spelling (`-shift` with shift = -8 substituted
    # is `-(-8)`): evaluate it, so the argument is the value it denotes.
    if isinstance(node, gimple_ctypes.UnaryOp) and node.op in ('-', '+'):
        _inner = _as_str(gen._type_expr_to_ann(node.operand))
        if re.fullmatch(r'-?\d+', _inner):
            return str(-int(_inner) if node.op == '-' else int(_inner))
    if isinstance(node, gimple_ctypes.UnaryOp) and node.op == '-' and isinstance(node.operand, gimple_ctypes.FloatLiteral):
        _text = _float_type_arg_text(node.operand.value)
        return '-' + _text if _text else ''
    # A comptime LIST literal as a bracket argument (`polynomial_evaluate[
    # [1.0, 0.5, ...]]`): render the elements, so the argument binds as the
    # concrete list value it is instead of declining to a stub. Each element
    # that cannot spell itself keeps the whole argument unbound ('').
    if isinstance(node, gimple_ctypes.ListExpr):
        return _comptime_list_ann(gen, node.elements or [])
    # A slice of a comptime-bound list (`coefficients[:]`,
    # `coefficients[:8]` in `_exp_taylor`): the bound list's AST is recorded
    # (`_comptime_list_asts`, emit_funcs' ComptimeVarStmt arm), so the slice
    # renders to the concrete sub-list. Steps other than 1 keep declining.
    if isinstance(node, gimple_ctypes.SliceExpr):
        _elems = None
        if isinstance(node.obj, gimple_ctypes.IdentExpr):
            _ast = (getattr(gen, '_comptime_list_asts', None) or {}).get(node.obj.name)
            if _ast is not None:
                _elems = _ast.elements or []
            else:
                _v = (getattr(gen, '_comptime_vals', None) or {}).get(node.obj.name)
                if isinstance(_v, (list, tuple)):
                    def _val_ann(_x):
                        if isinstance(_x, bool):
                            return 'True' if _x else 'False'
                        if isinstance(_x, int):
                            return str(_x)
                        if isinstance(_x, float):
                            return _float_type_arg_text(_x)
                        return ''
                    _rendered = [_val_ann(_x) for _x in _v]
                    if any(not _r for _r in _rendered):
                        return ''
                    _elems = _rendered
        elif isinstance(node.obj, gimple_ctypes.ListExpr):
            _elems = node.obj.elements or []
        if _elems is None:
            return ''
        if _elems and isinstance(_elems[0], str):
            _rendered = list(_elems)
        else:
            _rendered = [_comptime_list_elem_ann(gen, _e) for _e in _elems]
            if any(not _r for _r in _rendered):
                return ''
        def _bound_int(_b):
            if _b is None:
                return None
            _t = gen._type_expr_to_ann(_b)
            try:
                return int(_t)
            except Exception:
                return 'bad'
        _start = _bound_int(node.start)
        _stop = _bound_int(node.stop)
        _step = _bound_int(node.step)
        if _start == 'bad' or _stop == 'bad' or _step == 'bad':
            return ''
        if _step is not None and _step != 1:
            return ''
        return '[' + ', '.join(_rendered[_start:_stop]) + ']'
    # A ternary over a decidable dtype equality (`coefficients[:] if Float64
    # == .float64 else coefficients[:8]`): both spellings canonicalize
    # through the dtype table, so the arm is chosen by value and rendered;
    # any other condition keeps declining ('') exactly as before.
    if isinstance(node, gimple_ctypes.TernaryExpr):
        _cond = node.condition
        if (isinstance(_cond, gimple_ctypes.BinaryOp)
                and _cond.op in ('==', '!=')):
            _la = gen._type_expr_to_ann(_cond.left)
            _ra = gen._type_expr_to_ann(_cond.right)
            if _la and _ra:
                _eq = None
                _lt = gimple_ctypes._dtype_token_ctype(_la)
                _rt = gimple_ctypes._dtype_token_ctype(_ra)
                if _lt and _rt:
                    _eq = (_lt == _rt)
                elif _la == _ra:
                    _eq = True
                if _eq is not None:
                    if _cond.op == '!=':
                        _eq = not _eq
                    return gen._type_expr_to_ann(
                        node.then_val if _eq else node.else_val)
        return ''
    return ''

def _float_type_arg_text(value) -> str:
    """A float literal's rendering as a comptime bracket argument, or '' when
    it has none (a non-finite value such as `1e999`, which is not a literal a
    type argument can spell, so the call stays unbound). Python's repr drops
    the decimal point from an exponent form (`1e+16`), which the elaborator
    would not read back as a float (`where`-bindings match
    `-?\\d+\\.\\d+([eE][-+]?\\d+)?`), so the point is always written: `1.0e+16`."""
    value = float(value)
    if value != value or value in (float('inf'), float('-inf')):
        return ''
    text = repr(value)
    if '.' in text:
        return text
    mantissa, sep, exponent = text.partition('e')
    return f"{mantissa}.0{sep}{exponent}"

def _refine_generic_return_type(gen, info: dict, module_src: str, g: str,
                                 mangled_type_args: list, arg_count: int,
                                 materialize=None) -> None:
    """elaborate.py's _signature() resolves a generic's return type via the
    bare, stateless _mojo_type(), which has no notion of a struct newly
    monomorphized by _ensure_generic_struct just above (e.g. "MoveOnly_Int")
    — it only matches _TYPE_MAP's builtin names, so it silently falls back
    to int64_t/int64_t* whenever a type argument is such a struct. Recompute
    the return type here using this instance's own struct-aware
    _resolve_type (which DOES know about struct_field_types) over the
    template's own return annotation, substituted with the mangled type
    args — and only override info['ret'] when that yields something more
    specific than the generic int64_t default, so ordinary (non-struct)
    generics are unaffected.

    `materialize` is an optional `ann -> ann` hook the CALLER supplies, and it
    exists because the materializer itself lives one layer up
    (`emit_resolve._materialize_generic_struct_mentions`, which is the gimple
    backend's, and this file is the middle tier that backend imports). It is
    given the substituted return annotation and returns it with every generic
    struct instantiation it mentions (`_Empty[Int]` -> `_Empty_Int64`)
    REGISTERED as a side effect, so the `_resolve_type` below sees a name
    this compile knows. Without it `empty[Int]() -> _Empty[T]` erases to
    `int64_t`, `var it = empty[Int]()` types `it` as a boxed integer, and
    `next(it)` has no receiver type to dispatch the iterator protocol
    through — the refusal in `emit_calls.py::_lower_call` (see
    the user-iterator next() bug (doc deleted in db724c4d6)).

    Nothing here INFER anything new: it is the already-shipped materializer
    applied at the one further site that needed it, and an annotation naming
    no elaborable generic struct comes back unchanged, so every other generic
    keeps its existing byte-for-byte result."""
    import elaborate
    tmpl = elaborate.extract_fn_source(module_src, g, arg_count=arg_count)
    if not tmpl:
        return
    params = elaborate.type_param_names(tmpl)
    if not params:
        return
    for s in gimple_ctypes.Parser(gimple_ctypes.py_tokenize(tmpl)).parse_module():
        if isinstance(s, gimple_ctypes.FunctionDef) and s.name == g and s.return_type:
            ret_ann = s.return_type
            for tp, concrete in zip(params, mangled_type_args):
                ret_ann = gimple_ctypes.replace_word(ret_ann, _as_str(tp), _as_str(concrete))
            # `-> type_of(x)` (std.math's `exp`/`expm1`/`floor` family):
            # the annotation names a PARAMETER, not a type, so the
            # substitution above leaves it untouched and `_resolve_type`
            # answers the int64_t default — the caller then declared the
            # instance `extern int64_t expm1_...` and read its `double`
            # result out of the wrong register (`tanh` answered ~1.0 for
            # every input). `type_of(param)` IS the parameter's type:
            # substitute the same type args into that parameter's own
            # annotation and resolve THAT (the definer-side twin is
            # `funcs_shared.annotated_return_ctype`).
            _tm = re.match(r'\s*type_of\(\s*([A-Za-z_]\w*)\s*\)\s*$', ret_ann.strip())
            if _tm:
                for _pn, _pa in getattr(s, 'params', None) or []:
                    if _pn == _tm.group(1) and isinstance(_pa, str) and _pa:
                        _pa_sub = _pa
                        for tp, concrete in zip(params, mangled_type_args):
                            _pa_sub = gimple_ctypes.replace_word(
                                _pa_sub, _as_str(tp), _as_str(concrete))
                        ret_ann = _pa_sub
                        break
            if materialize is not None:
                ret_ann = materialize(ret_ann.strip())
            better_ret = gen._resolve_type(ret_ann)
            if not gimple_ctypes.TypeLattice.is_word(better_ret):
                if (isinstance(better_ret, str)
                        and better_ret.startswith('MojoTuple_')
                        and not _body_builds_struct_tuple(
                                getattr(s, 'body', None))):
                    # The SAME body-sensitive decision every other
                    # `Tuple[...]` return site makes (see
                    # register_imported_symbol / module_gen's
                    # all-functions loop / _elab_signature): a body that
                    # builds the tuple as a RUNTIME (list-backed) tuple
                    # literal returns `MojoList *`. Without this this
                    # refinement overwrites _elab_signature's guarded
                    # `MojoList *` back into the struct (measured 2026-10-21
                    # part 4 integration: test_location's
                    # `get_call_locs_inlined_twice` forwards
                    # `get_call_locs_inlined[depth]()`, its local stayed
                    # `MojoList *`, and the call-site assignment became
                    # `cannot convert to a pointer type`).
                    better_ret = 'MojoList *'
                info['ret'] = better_ret
                if isinstance(better_ret, str) and better_ret.startswith(
                        'MojoTuple_'):
                    # Part 4 (measured 2026-10-21 integration): the
                    # by-value struct for a `Tuple[...]` return must exist in
                    # EVERY translation unit that references it, not only the
                    # instantiating one — the caller's extern and call-site
                    # temps are by-value, so its TU needs the typedef or gcc
                    # rejects the unit with `unknown type name 'MojoTuple_...'`
                    # (test_builtin/test_tuple's `_default_construct[T:
                    # Tuple[Int, String]]` and test_location's
                    # `get_call_locs_inlined_twice` both left their struct
                    # name in the CALLER's TU with no registration).
                    # `_ensure_tuple_struct` is idempotent and `ret_ann` is
                    # the very annotation `better_ret` was resolved from, so
                    # the registered layout and the name agree by
                    # construction; the typedef emission pass (module_gen's
                    # `struct_field_types` loop) runs AFTER the bodies, so a
                    # registration made here is seen by it.
                    gen._ensure_tuple_struct(ret_ann)
            break

def _is_sys_stderr(expr) -> bool:
    """Structural check for `sys.stderr` — deliberately not lowered as a
    runtime value at all (see mojo_print_stderr's doc comment: a bare
    FILE* isn't safely passable through -fgimple's restricted subset)."""
    return (isinstance(expr, gimple_ctypes.MemberExpr) and isinstance(expr.obj, gimple_ctypes.IdentExpr)
            and expr.obj.name == 'sys' and expr.member == 'stderr')

def _module_const_int(gen, name: str, stmts: list, imported_stmts: list | None) -> int | None:
    """Resolve a bare NAME to a compile-time int, by looking for a
    module-level `comptime NAME: T = <expr>` (or plain `NAME = <expr>`)
    binding in `stmts`/`imported_stmts` whose value folds to an int via
    `_eval_const_int`. Used by the fixed-size-array struct-field
    annotation (`[ElemType; N]`) to resolve a named size like box.3d/
    game's `comptime MAX_BLOCKS: Int = 4096`, since that array shape's
    size is very commonly a named constant rather than a bare literal.
    Cached (per-name) since struct field registration can look up the
    same name repeatedly across many fields/structs in one compile."""
    cache = getattr(gen, '_module_int_consts_cache', None)
    if cache is None:
        cache = gen._module_int_consts_cache = {}
    if name in cache:
        return cache[name]
    val = None
    for src in (stmts, imported_stmts or []):
        for st in src:
            if isinstance(st, gimple_ctypes.ComptimeVarStmt) and st.target == name:
                val = gen._eval_const_int(st.value)
            elif isinstance(st, gimple_ctypes.VarDecl) and st.name == name and st.value is not None:
                val = gen._eval_const_int(st.value)
            elif (isinstance(st, gimple_ctypes.AssignStmt) and isinstance(st.target, gimple_ctypes.IdentExpr)
                  and st.target.name == name):
                val = gen._eval_const_int(st.value)
            if val is not None:
                break
        if val is not None:
            break
    cache[name] = val
    return val

def _eval_const(gen, node):
    """Evaluate an expression as any compile-time constant (int, bool,
    str, or a `comptime NAME: T = value` alias previously recorded by
    _gen_stmt_ComptimeVarStmt into self._comptime_vals) — or None if it
    isn't foldable. A superset of _eval_const_int/_eval_const_bool used
    where the comptime value's own type (not just int/bool) matters,
    e.g. a comptime `if` testing a comptime string alias.

    The folding RULES live in mojo/middle/comptime.py, shared with
    the formal arm64 backend so both compiled backends resolve `comptime`
    the same way; this wrapper supplies the gimple path's binding table and
    its `sys.platform`."""
    # `sys.platform` — a genuinely compile-time-constant value for THIS host
    # is folded by comptime_eval.eval_const, which takes the platform as a
    # parameter so this path keeps resolving it exactly as it did before
    # (gimple_ctypes.sys.platform). The reason it matters at all: gen_module's
    # "conditional toplevel def" promotion needs a statically resolvable guard,
    # and without this `_MS_WINDOWS = (sys.platform == 'win32')` folds to None
    # (unresolvable) on every host, so the promotion's "first-branch-wins"
    # fallback silently picks the WINDOWS-only branch's body even when
    # compiling on macOS/Linux — found via Lib/importlib
    # /_bootstrap_external.py's `if _MS_WINDOWS: def _path_join(...): ...
    # else: def _path_join(...): ...`.
    return comptime_eval.eval_const(node, gen._comptime_vals)


# ---------------------------------------------------------------------------
# Dependencies extracted with the shared API (originally gimple_gen_resolve.py)
# ---------------------------------------------------------------------------

# --- dependency _record_closure_alias (from gimple_gen_resolve.py) ---
def _record_closure_alias(gen, result: dict, tgt: str, val):
    """Record `tgt`'s C type when `val` is a bare reference to a nested
    (closure) function. Kept as a top-level helper so `val` usage-infers to
    a pointer instead of the `int` a `None`-initialized local would get."""
    if tgt in result or not isinstance(val, gimple_ctypes.IdentExpr):
        return
    _vc = gen._closure_value_ctype_for_ident(val.name)
    if _vc:
        result[tgt] = _vc

# --- dependency KNOWN_LEAF_RETS (from gimple_gen_resolve.py) ---
KNOWN_LEAF_RETS = {'_mojo_type': 'char *'}

# --- dependency _collect_calls_in_stmt (from gimple_gen_resolve.py) ---
def _collect_calls_in_stmt(gen, n, out):
    """Walk ONE statement, appending every reachable CallExpr to out.

    A FAITHFUL translation of the old `for attr in ('value','condition',
    'iterable'): ... / for attr in ('body','then_body','else_body',
    'finally_body'): if isinstance(sub, list): ...` loop into explicit
    per-node-type branches — same node coverage, same recursion, NOTHING
    added (in particular NOT `WithStmt.items`). The old form used
    `getattr(n, <runtime-attr-name>)` + `isinstance(sub, list)`, and on
    the self-hosted path a dynamic getattr yields int64_t while
    `isinstance(<int64_t>, list)` is the always-false runtime stub — so it
    never recursed into ANY control flow and the cross-call scalar
    contract missed every call site nested inside an `if`/`try`."""
    # ── the `value`/`condition`/`iterable` expression sweep ──
    if isinstance(n, (ExprStmt, ReturnStmt, AssignStmt,
                      AugAssignStmt, MultiAssignStmt, RaiseStmt, AssertStmt,
                      VarDecl, ComptimeVarStmt)):
        _v = getattr(n, 'value', None)
        if _v is not None:
            gen._collect_calls(_v, out)
    if isinstance(n, (IfStmt, WhileStmt)):
        gen._collect_calls(n.condition, out)
    elif isinstance(n, ForStmt):
        gen._collect_calls(n.iterable, out)
    # ── the body-list recursion sweep ──
    if isinstance(n, IfStmt):
        gen._calls_in_stmts(n.then_body, out)
        if isinstance(n.else_body, list):
            gen._calls_in_stmts(n.else_body, out)
        for _cond, _eb in (n.elifs or []):
            gen._calls_in_stmts(_eb, out)
    elif isinstance(n, TryStmt):
        gen._calls_in_stmts(n.body, out)
        for _h in (n.handlers or []):
            _hb = getattr(_h, 'body', None)
            if isinstance(_hb, list):
                gen._calls_in_stmts(_hb, out)
        if isinstance(n.else_body, list):
            gen._calls_in_stmts(n.else_body, out)
        if isinstance(n.finally_body, list):
            gen._calls_in_stmts(n.finally_body, out)
    elif isinstance(n, (WhileStmt, ForStmt, WithStmt, FunctionDef)):
        _b = getattr(n, 'body', None)
        if isinstance(_b, list):
            gen._calls_in_stmts(_b, out)
        _eb2 = getattr(n, 'else_body', None)
        if isinstance(_eb2, list):
            gen._calls_in_stmts(_eb2, out)


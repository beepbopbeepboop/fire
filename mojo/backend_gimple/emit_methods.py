# Moved from gimple_gen_methods.py - gimple C/GIMPLE backend (mojo/backend_gimple).
# Shared analysis lives in mojo/middle/*; this file is emission.
"""Receiver-method dispatch lowering for the GIMPLE backend.

Function-extraction architecture: former GimpleGen methods as module-level
functions taking `gen` first; delegates remain on the class; cross-module
references are qualified (single-emission closure rule).
"""
from __future__ import annotations

import os
import re

from fire_compiler import (
    IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral,
    EllipsisLiteral, NoneLiteral,
    IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr,
    SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr,
    ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension,
    VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt,
    ReturnStmt, RaiseStmt,
    BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt,
    ImportStmt, FromImportStmt,
    IfStmt, WhileStmt, ForStmt,
    FunctionDef, TryStmt, WithStmt,
    ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt,
    GlobalStmt, NonlocalStmt, DelStmt, MatchStmt,
    StructDef, TraitDef,
    YieldExpr, YieldFromExpr, AwaitExpr,
    _sms_key, _pair_key, _as_str, _as_ident_node, _as_structdef_node, _as_funcdef_node,
)
import regex_compile
import mlir
import mojo.backend_gimple.emit_funcs as _ggf
from fire_compiler import _as_set
from fire_compiler import _as_list
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _elem_name, _var_spelling, _struct_import_alias
from mojo.middle.types import _elem_put
from mojo.middle.module_shared import bare_global_read_plan
import mojo.ir.build as build
from mojo.middle.exprtypes import _walk_ast, _walk_ast_invalidate
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
import mojo.middle.itcursor as itc
import mojo.middle.cross_module as _cross_module
import gimple_codegen
import mojo.backend_gimple.emit_methods as gmp
import mojo.backend_gimple.emit_calls as ggc
import mojo.backend_gimple.emit_infra as ginf

# Re-export shared helpers from mojo.middle.methods_shared via explicit imports.
# (Was globals().update(dir(_shared)); self-hosted globals() is a
# weak stub returning NULL — see runtime/fire_runtime.c _globals.)
from mojo.middle.types import (
    # The struct format-string analysis (codes / per-slot kinds / element
    # ctype) is pure and lives in the middle tier beside
    # _STRUCT_MODULE_FN_RETVALS, because the static type estimator in
    # mojo/middle/resolve_shared.py needs the same answer to write a
    # function PROTOTYPE that the lowering here then has to satisfy.
    # Underscore-prefixed, so `import *` would not carry them.
    #
    # IMPORTED, NOT REDEFINED HERE. This used to carry thin delegating shims
    # to `gimple_ctypes._struct_format_codes`, which is a real hazard rather
    # than a matter of taste: the shim's body is a call through the module
    # object, which return-type inference cannot see through, so it emitted
    # `int64_t mojo_backend_gimple_emit_methods__struct_value_codes(char *)`
    # -- a SECOND function with the same name and a DIFFERENT return type
    # from the real one, both mangled to the same `d719e0` suffix because
    # that suffix comes from the bare name. Every name-keyed return-type map
    # then had two entries to choose between, and resolve_shared's
    # `codes = _struct_value_codes(...)` picked the impostor:
    #
    #   resolve_shared.py:98: error: assignment to 'int64_t' from 'MojoList *'
    #   makes integer from pointer without a cast [-Wint-conversion]
    #
    # which failed the whole-closure mojoc/selfhost build. One definition,
    # one name, one return type.
    _struct_value_codes, _struct_slot_kinds, _struct_elem_ctype,
)
from mojo.middle.calls_shared import _is_pointer_ctype, _slot_param_names, expand_static_star_call_args
from mojo.middle.methods_shared import poly_dispatch_plan
from mojo.middle.methods_shared import _hub_member_is_global
from mojo.middle.methods_shared import *  # noqa: F401,F403
from mojo.middle.methods_shared import (
    _SELFHOST_SIBLING_MODULE_PREFIXES, _as_str, _gmm_callexpr_node, _is_selfhost_sibling_alias, _is_selfhost_source_file, _sms_key
)
from mojo.middle.resolve_shared import _is_none_literal

# The value DOMAIN a dict slot's C type lives in, and the runtime helper
# suffix that reads it back. A `MojoDict` stores every value as one raw
# int64_t, so "what C type is this slot" is really "which of three readers
# should read it" — and a dict slot has no room for two answers at once. That
# is what `d.pop(k, default)` needs: the default and the stored value must be
# readable by the SAME reader, so both are normalized to one domain name and
# compared. `_Bool` and every narrower integer spelling share the int domain
# because that is how `mojo_dict_set_int` / `mojo_dict_pop_int` already store
# and read them.
_DICT_VAL_DOMAIN = {'char *': 'char *', 'MojoStr *': 'char *',
                    'MojoBytes *': 'MojoBytes *',
                    'double': 'double', 'float': 'double',
                    'int64_t': 'int64_t', 'int': 'int64_t',
                    '_Bool': 'int64_t', '': 'int64_t'}
_DICT_POP_RT = {'char *': ('str', 'char *'), 'double': ('double', 'double'),
                'int64_t': ('int', 'int64_t')}


def _dict_val_domain(ctype):
    """The `d.pop(k, default)` value DOMAIN of a dict value C type — see
    `_DICT_VAL_DOMAIN`. A container-valued dict answers its own type (and is
    handled by the caller's container branch rather than by any runtime
    reader), and an unrecognised type is its own domain so that a mismatch is
    a refusal rather than a silent match."""
    _t = _as_str(ctype)
    return _DICT_VAL_DOMAIN.get(_t, _t)

# Module-qualified struct identity — the construction-site resolution for the
# same-bare-name collision fix. See the qualified-constructor case in
# `_lower_method_call` below and `_struct_cname_by_id` in
# GimpleGen.__init__.
from mojo.middle.funcs_shared import _ctor_cname_via_module, _resolve_struct_cname, _find_symbol_home_pair
# The module-member registry and the qualified-receiver resolvers. These were
# read without being imported here — a NameError on any path that reached
# them (the `mod.Class` dispatcher, the two-hop module call, the sibling
# registration), invisible until one ran. Named explicitly rather than by a
# star import: underscore-free names WOULD come through `import *`, which is
# exactly why the omission went unnoticed.
from mojo.middle.funcs_shared import (
    _module_member_home, module_member_function_csym,
    module_member_is_struct, register_module_member_function,
    register_module_member_value, resolve_module_attr_ref,
    module_receiver_ref,
)


# Sentinel for "this api entry has no `receiver` key at all", so a
# missing key is distinguishable from a recorded empty string (which is a
# real, meaningful verdict: a @staticmethod generator method has no receiver).
# Imported from cpp_core at the one use site (module scope would cycle: that
# module imports this one). The previous local `object()` here was a DIFFERENT
# sentinel from the one cpp_core records, so the identity test could never
# match.
def _note_module_alias_struct_home(gen, binding: str, member: str) -> None:
    """Pin `_imported_struct_home[member]` to the module a `binding.member`
    reference resolves through.

    A class reached by MODULE ALIAS (`elaborate.Elaborator()`,
    `comptime_eval.ConformancePredicate(...)`) has no `from X import C`
    registration, so `_imported_struct_home` has no entry for it in the
    caller's temp_gen. The DEFINING module still emits the class's methods
    under its home-qualified symbols (`elaborate_Elaborator___init__`) because
    `_local_struct_names` wins there, and the call site then composed the BARE
    `Elaborator___init__` — three implicit-declaration errors in the whole
    closure. The receiver names the home, so record it before the constructor
    or class-method call composes the symbol. `setdefault` keeps a genuine
    `from X import C` registration (and a local class of the same name, which
    `_struct_method_qualifier` checks first anyway) authoritative."""
    _home = getattr(gen, '_imported_struct_home', None)
    if not _home or not binding or not member:
        return
    if member in _home:
        _ensure_module_alias_struct_typedef(gen, _as_str(_home[member]), member)
        return
    try:
        _e = (getattr(gen, 'imported_symbols', None) or {}).get(binding)
    except Exception:
        _e = None
    _m = _e.get('module') if isinstance(_e, dict) else None
    if _m:
        try:
            _home[member] = _as_str(_m)
        except Exception:
            pass
        _ensure_module_alias_struct_typedef(gen, _as_str(_m), member)


def _ensure_module_alias_struct_typedef(gen, module: str, name: str) -> None:
    """Queue the class's StructDef for THIS section's prototype pass.

    One implementation, in emit_funcs (shared with `_struct_method_csym`,
    which is the composer every call site goes through); this wrapper exists
    so `_note_module_alias_struct_home` reads as one decision.
    """
    _ggf._ensure_struct_typedef_for_home(gen, module, name)


# Module aliases bound in this compiler's own backend sources that name a
# sibling *implementation* module whose top-level functions are the former
# GimpleGen methods (see _selfhost_sibling_module_call). Any `import X as Y`
# in a `gimple*.py` file where X starts with one of these is in scope.
#
# `ownership_destruct` added after it was found missing here: without it,
# `gimple_gen_infra.py`'s `ownership_destruct.analyze_function(fn, {}, {})`
# call (a plain module-qualified free-function call) wasn't recognized as
# a self-host sibling call at all, so it fell through to the generic
# "call an unknown method on an unresolved-type receiver" path and got
# silently auto-stubbed (`int64_t.analyze_function() stubbed`) — a real,
# reproducible `make bootstrap` stage1-vs-stage2 divergence for every file
# with a local list/dict/set binding this analysis would otherwise flag as
# a destroy candidate (confirmed on t_list.mojo: stage1 emits `mojo_
# cleanup_push_list`/`mojo_list_free`/`mojo_cleanup_cancel_n`, stage2
# emits nothing, because the stubbed call always returns an empty set).
#
# `fire_compiler` added after the same gap hit `gimple_gen_coro.py`'s
# `import fire_compiler as N; N._as_str(...)` calls: not being a recognized
# sibling, they fell through to the same generic unresolved-receiver stub
# path, which mints a PER-CALL-SITE hash suffix from each call's locally
# inferred argument type instead of resolving to fire_compiler.py's one
# real `_as_str` definition. Two call sites inferring different argument
# types therefore emitted two DIFFERENT undeclared C symbols
# (`fire_compiler__as_str_d719e0` vs `..._9f63a2`, matching neither the
# real definition) — an implicit-int-declaration mismatch, then a
# pointer-from-int assignment, i.e. exactly the fake "overload" scheme
# hashing garbage where a plain sibling free-function call was needed.


def _gmm_as_str(x) -> str:
    """Same-module `str`-view identity helper (see gimple_gen_calls`
    `_ggc_as_str`). A dict comprehension over `node.kwargs`
    (`{k: v for k, v in node_kwargs}`) reads each kwarg NAME from a
    2-tuple via `mojo_list_get_int`, so `k` erases to int64_t and the
    key is stored as the pointer's decimal address unless re-viewed as
    `str` — which made `'do_imports' in kwarg_map` miss and silently
    default `gimple_codegen.compile_to_gimple(src, do_imports=True,
    filename=input_file)` to `(src, 0, "")` on the self-hosted path."""
    return x


def _gmm_sms_key(struct_name: str, method: str) -> str:
    """Same-module `str`-returning wrapper around the imported `_sms_key`
    (the `_gmm_as_str` pattern — see its docstring). A module-level call to
    the IMPORTED `fire_compiler._sms_key` has its `-> str` return type go
    UNRESOLVED, so the codegen types the result int64_t and the following
    `dict.get(...)` key-coercion (`_char_to_cstr`) rewrites it through
    `mojo_str_from_int(<pointer>)` — the key becomes the pointer's DECIMAL
    ADDRESS, never `"Struct_method"`, so `_struct_method_signatures` lookups
    miss and return the miss sentinel. Concretely:
    `_method_candidates = gen._struct_method_signatures.get(_sms_key(...))`
    got back 1, and `len(_method_candidates)` SIGSEGV'd in
    `mojo_list_len(0x1)`. A SAME-MODULE `-> str` function resolves, so the
    caller sees `char *` and passes the real key."""
    return _sms_key(struct_name, method)






def _resolve_class_attr_write_target(gen, target):
    """If `target` (a MemberExpr) is a class-level-attribute WRITE —
    `ClassName.ATTR = ...` / `ClassName.ATTR += ...`, optionally reached
    through one self-host sibling-module qualifier (e.g. `gimple_codegen.
    GimpleGen._cpp_kwfwd_counter`, `import gimple_codegen` then `.GimpleGen.
    _cpp_kwfwd_counter`) — return `(gtype, gname)` for its synthesized
    backing global, else None.

    Mirrors `_lower_MemberExpr`'s READ-side resolution (the sibling-alias
    qualifier strip, then the `_class_attrs` lookup) so a write lands on the
    exact same global a read of the same expression resolves to. Without
    this, `_gen_stmt_AssignStmt`/`_gen_stmt_AugAssignStmt`'s generic
    MemberExpr-write path lowers `target.obj` (here, the bare class
    reference `gimple_codegen.GimpleGen`, itself not a real value) as if it
    were a genuine struct-instance pointer, then writes `<garbage>-
    >_cpp_kwfwd_counter` — no hard GIMPLE rejection (the garbage base
    happens to already be an integer-shaped value), just a real, silent
    pointer<->int size-mismatch warning and a write that never reaches the
    real counter. Real repro: `gimple_cpp_core.py`'s `gimple_codegen.
    GimpleGen._cpp_kwfwd_counter += 1` under self-host compilation.
    """
    obj = target.obj
    if (isinstance(obj, gimple_ctypes.MemberExpr)
            and isinstance(obj.obj, gimple_ctypes.IdentExpr)
            and _is_selfhost_sibling_alias(gen, obj.obj.name)):
        # `_as_str`, not `isinstance(obj.member, str)`: `obj.member` is a
        # boxed AST field read, and the isinstance test is unreliable
        # self-hosted — it evaluated False, so `obj` became None and this
        # function returned None for exactly the case its own docstring
        # cites. The write then fell through to the generic MemberExpr
        # path, lowering the class ref `gimple_codegen.GimpleGen` as a
        # value (0, "class-as-value not modeled") and emitting
        # `_mojo_dispatch_setattr((void *)0, "_cpp_kwfwd_counter", old+1)`
        # — the counter never incremented (uid stayed 0) plus the real
        # "cast to pointer from integer of different size" warning at
        # `gimple_cpp_core.py:422` in a downstream GCC build.
        _cls_member = _as_str(obj.member)
        obj = gimple_ctypes.IdentExpr(name=_cls_member, line=getattr(target, 'line', 0)) \
            if _cls_member else None
    if not isinstance(obj, gimple_ctypes.IdentExpr):
        return None
    class_name = _as_str(obj.name)
    if class_name not in gen.struct_field_types or class_name in gen.var_types:
        return None
    cattrs = gen._class_attrs.get(
        _gmm_as_str(_resolve_fn_scoped_struct_name(gen, class_name)))
    # `_as_str(target.member)` for the KEY: `target.member` is a boxed AST
    # field read, and a boxed pointer used as a dict key misses the
    # `_class_attrs` entry whose key is a real string — so this returned None
    # for a genuine class-attr write and the `+=` fell through to the generic
    # path (`_mojo_dispatch_setattr` on `target.obj`'s value — the counter's
    # int cast to `void *`, the "cast to pointer from integer of different
    # size" warning in a downstream GCC build).
    _member_s = _as_str(target.member)
    if not cattrs or _member_s not in cattrs:
        return None
    gname = cattrs[_member_s]
    gtype = gen._global_var_types.get(_gmm_as_str(gname), 'int64_t')
    if _cattr_cell_type(gen, gname) is not None:
        # A per-execution cell: the store goes to the CURRENT cell, so the
        # lvalue is the dereferenced pointer, not the global itself.
        return gtype, _cattr_cell_lvalue(gen, gname, gtype)
    return gtype, gname


def _cattr_cell_type(gen, gname):
    """The value C type of `gname` when it is a function-scoped class attribute
    kept in a per-execution cell (module_gen registration), else None."""
    _cells = getattr(gen, '_cell_cattr_types', None)
    if not _cells:
        return None
    return _cells.get(_gmm_as_str(gname))


def _resolve_fn_scoped_struct_name(gen, bare_name):
    """The struct a class NAME written in the current function refers to.

    A class declared inside a function body is hoisted to module scope, and a
    hoisted class whose bare name collided is renamed to `<Name>__<enclosing>`
    with the mapping recorded in `_nested_struct_names` (see
    `_gmi_hoist_nested_structs`). Two functions can each declare a `T`, so the
    rename is keyed by the function the name is written in. Every site that
    resolves a class NAME to its struct (constructor call, `ClassName.attr`
    read, `ClassName.attr` write) goes through here, so they agree on which
    class a name means. Without it the class-attribute reads consulted the
    FIRST `T`'s attributes and returned them for the second, silently.

    A name with no recorded rename is returned unchanged.
    """
    _renamed: dict = gen._nested_struct_names
    _key = _pair_key(_as_str(gen.current_func_name), _as_str(bare_name))
    if _key in _renamed:
        return _as_str(_renamed[_key])
    return bare_name


def _cattr_read(gen, gname, gtype):
    """Value of the class attribute `gname` as seen through its class NAME (or a
    `cls.` read): the plain global, or the CURRENT execution's cell. A cell is
    loaded into a temp first, because GIMPLE takes no `*global`."""
    if _cattr_cell_type(gen, gname) is None:
        return gen._new_val(gtype, f'{gname}')
    _p = gen._new_val(f'{gtype} *', f'{gname}')
    return gen._new_val(gtype, f'*{_p}')


def _cattr_cell_lvalue(gen, gname, gtype):
    """C lvalue text for the CURRENT execution's cell of `gname`: `*<temp>`,
    where the temp holds the cell pointer loaded from the global."""
    _p = gen._new_val(f'{gtype} *', f'{gname}')
    return f'*{_p}'


def _cattr_restore_begin(gen, body) -> None:
    """Save, on entry to a function body, the CURRENT cell pointer of every
    per-execution cell that a `class` statement in `body` will repoint, and
    record them on `gen._cattr_restores` for `_cattr_restore_fallthrough` and
    `_cattr_restore_emit` to write back.

    Why: a cell global is shared by every execution of its function, so a
    nested or recursive call that runs the same `class` statement repoints it.
    Without a restore, the caller's class-name reads and instance seeds reach
    the callee's cell: `def f(v, d): class T: __version__ = v; if d > 0:
    f(v + 1, d - 1); print(T.__version__)` printed `6` where CPython prints `5`.
    Writing the saved pointer back on every exit makes the global follow the
    execution that set it.

    A body with no such class records nothing and emits nothing, so its C is
    unchanged.

    An exception that leaves the body without reaching a `return` is covered
    by an unwind record: each saved cell is also pushed on the cleanup stack
    (`mojo_cleanup_push_cattr`), and `mojo_raise`'s unwind writes it back when
    the body is unwound, whichever function catches. `_cattr_leave` pops those
    records on every normal exit. A `try` still restores its OWN function's
    cells from its snapshot (`_cattr_snapshot`), since its handler does not
    leave the function.
    """
    _found: list = []
    gimple_exprtypes._gmi_nested_struct_defs(body, '', _found, False)
    gen._cattr_restores = []
    _seen: set = set()
    for _i in range(len(_found)):
        _sd = _found[_i][0]
        _cattrs = gen._class_attrs.get(_sd.name)
        if not _cattrs:
            continue
        for _f in (_sd.fields or []):
            if isinstance(_f, gimple_ctypes.AssignStmt) \
                    and isinstance(_f.target, gimple_ctypes.IdentExpr):
                _aname = _f.target.name
            elif isinstance(_f, gimple_ctypes.VarDecl) and _f.value is not None:
                _aname = _f.name
            else:
                continue
            if _aname not in _cattrs:
                continue
            _gname = _cattrs[_aname]
            _ctype = _cattr_cell_type(gen, _gname)
            if _ctype is None or _gname in _seen:
                continue
            _seen.add(_gname)
            _saved = gen._new_val(f'{_ctype} *', f'{_gname}')
            gen._cattr_restores.append([_gname, _saved])
            # The unwind record: an exception that leaves this function
            # without reaching a `return` writes `_saved` back during
            # `mojo_raise`'s unwind (see fire_runtime.c's MOJO_CLEANUP_CATTR).
            # Popped by `_cattr_leave` on every normal exit.
            #
            # Through the untagged accessor, NOT `mojo_cleanup_push_cattr
            # ((void **) &{_gname}, ...)`: the slot is the global's ADDRESS,
            # and a struct METHOD's body is `__GIMPLE`-tagged, where
            # `-fgimple` rejects `&<variable>` (a function-scoped class
            # declared in a method failed to compile with "expected expression
            # before '(' token"). module_gen emits the accessor beside the
            # global's declaration, so it exists exactly when the global does.
            gen._rt_void(f"{gimple_ctypes.cattr_unwind_push(_gname)}", [_saved])


def _cattr_snapshot(gen) -> list:
    """`[gname, temp]` pairs holding the CURRENT pointer of every cell global
    this function restores, taken where a `try` region begins. An exception
    handler in that region writes these back: the function's own cell is the
    one its `class` statement set, which is not the entry value (that is the
    CALLER's cell, and is what a `return` restores)."""
    _snap: list = []
    for _i in range(len(gen._cattr_restores)):
        _gname = gen._cattr_restores[_i][0]
        _snap.append([_gname, gen._new_val(f'{_cattr_cell_type(gen, _gname)} *', _gname)])
    return _snap


def _cattr_restore_emit(gen, pairs=None) -> None:
    """Write cell pointers back to their globals. `pairs` is a `_cattr_snapshot`
    (an exception handler's region) or, by default, the entry values a `return`
    restores. Called immediately before each `return`, after the returned value
    is computed: a class-name read in the return expression has already been
    loaded into a temp, so the restore cannot change what is returned."""
    if pairs is None:
        pairs = gen._cattr_restores
    for _i in range(len(pairs)):
        gen._copy(f"{pairs[_i][0]}", f"{pairs[_i][1]}")


def _frame_enter(gen, node) -> None:
    """Push a Python-level frame record for the function being emitted, when its module
    mentions `_getframe` (`gen._frames_mods`). Called after `_begin_function` and BEFORE
    `_cattr_restore_begin`, so the record sits below the cattr/owned-local records and
    `_cattr_leave` can pop it last. The runtime pairs it with a cleanup record, so an
    exception unwinding past this function pops the frame too. A module that never says
    `_getframe` emits nothing here and its C is unchanged."""
    gen._frame_func = ''
    if (gen.module_name or '') not in gen._frames_mods:
        return
    gen._frame_func = _as_str(gen.current_func_name)
    _fn_shown = _as_str(getattr(node, 'display_name', None) or node.name)
    # A generator/coroutine body is lowered to `__mgco_<name>_body` (a method's
    # `<name>` is `<Struct>_<method>`); the frame is the SOURCE function's.
    if _fn_shown.startswith('__mgco_') and _fn_shown.endswith('_body'):
        _fn_shown = _fn_shown[len('__mgco_'):-len('_body')]
        for _sn in gen.struct_field_types:
            if _fn_shown.startswith(_as_str(_sn) + '_'):
                _fn_shown = _fn_shown[len(_as_str(_sn)) + 1:]
                break
    _fname = gen._new_val('char *', f'{gen._intern_string(gimple_ctypes._c_escape(_fn_shown))}')
    _ffile = gen._new_val('char *', f'{gen._intern_string(gimple_ctypes._c_escape(_as_str(getattr(gen, "_current_filename", "") or "")))}')
    _fline = gen._cast('int64_t', f'{int(getattr(node, "line", 0) or 0)}')
    gen._void_call('mojo_frame_enter',
                   [('char *', _fname), ('char *', _ffile), ('int64_t', _fline)])
    if _as_str(node.name).startswith('__mgco_') and _as_str(node.name).endswith('_body'):
        gen._rt_void('mojo_frame_bind_gen', [])


def _frame_enter_module(gen) -> None:
    """The `<module>` frame: module-level code runs in a frame of its own in CPython, and a
    walk up `f_back` (or a traceback) ends there. Same record as a function's."""
    gen._frame_func = ''
    if (gen.module_name or '') not in gen._frames_mods:
        return
    gen._frame_func = _as_str(gen.current_func_name)
    _fname = gen._new_val('char *', f'{gen._intern_string("<module>")}')
    _ffile = gen._new_val('char *', f'{gen._intern_string(gimple_ctypes._c_escape(_as_str(getattr(gen, "_current_filename", "") or "")))}')
    _fline = gen._new_val('int64_t', '(int64_t)1')
    gen._void_call('mojo_frame_enter',
                   [('char *', _fname), ('char *', _ffile), ('int64_t', _fline)])


def _frame_leave(gen) -> None:
    if gen._frame_func and _as_str(gen.current_func_name) == gen._frame_func:
        gen._rt_void('mojo_frame_leave', [])


def _cattr_leave(gen) -> None:
    """Leave the function body by a `return`: write the entry cells back and
    pop this body's unwind records (one per restored cell, pushed at entry by
    `_cattr_restore_begin`). Called after the owned-local frees, which pop the
    newer records above these."""
    _cattr_restore_emit(gen)
    if gen._cattr_restores:
        gen._rt_void('mojo_cleanup_cancel_n', [f"{len(gen._cattr_restores)}"])
    _frame_leave(gen)


def _cattr_restore_fallthrough(gen, fn) -> None:
    """`_cattr_leave` for a body that can fall off its end. Mirrors
    `ginf.emit_fallthrough_frees`: an unreachable restore after a final
    `return` would be dead C, so it is emitted only when the end is reachable."""
    if ginf._function_has_reachable_fallthrough(fn):
        _cattr_leave(gen)


def _cattr_restore_end(gen) -> None:
    """Forget the saved pointers once the function's body is fully emitted."""
    gen._cattr_restores = []
    gen._frame_func = ''


def _cattr_instance_read(gen, ov, ot, aname, gname, gtype):
    """Value of class attribute `aname` read through an INSTANCE `ov` of struct
    type `ot`, in CPython's lookup order: an attribute the instance itself holds
    (an instance write `ov.aname = ...` lands in its dynamic storage) shadows the
    class attribute, so the dynamic storage is probed first, under the nothrow
    flag, and the class value is the default. The class value is the cell this
    instance was built under (its hidden field), not the current one, which is
    what keeps `a = make(5); b = make(7); a.attr` at 5. Falls back to the
    current cell when `ov` is not a struct pointer, and skips the probe there
    (no dynamic storage can be reached through a non-pointer word)."""
    if not gimple_ctypes.TypeLattice.ends_in_star(ot) or _cattr_cell_type(gen, gname) is None:
        _classval = _cattr_read(gen, gname, gtype)
    else:
        _field = gimple_ctypes._safe_field(gimple_ctypes.cattr_cell_field(aname))
        _p = gen._new_val(f'{gtype} *', f'{ov}->{_field}')
        _classval = gen._new_val(gtype, f'*{_p}')
    if not gimple_ctypes.TypeLattice.ends_in_star(ot):
        return _classval
    build.assign(gen, f'_mojo_getattr_missed', f'0')
    build.assign(gen, f'_mojo_getattr_nothrow', f'1')
    _vp = gen._cast('void *', f"{ov}")
    _name = gen._new_val('char *', gen._intern_string(aname))
    _raw = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                          [('void *', _vp), ('char *', _name)])
    build.assign(gen, f'_mojo_getattr_nothrow', f'0')
    _missed = gen._new_val('int', '_mojo_getattr_missed')
    _cond = gen._cmp(_missed, '!=', '0')
    _hit = gen._cast(gtype, _raw)
    return gen._new_val(gtype, f'{_cond} ? {_classval} : {_hit}')


def _cattr_instance_dyn_read(gen, ov, ot, aname, gname, gtype):
    """Value of class attribute `aname` read through an INSTANCE `ov`. An
    instance attribute written on that object (`a.x = 9`) lives in the
    dynamic storage and SHADOWS the class attribute, so the dynamic lookup
    is consulted first; only a miss falls back to `_cattr_instance_read`.

    The lookup runs under the `_mojo_getattr_nothrow` probe the 3-arg
    `getattr` lowering uses, so a miss sets `_mojo_getattr_missed` and
    selects the fallback instead of raising AttributeError (the bug this
    replaces: `class A: x = 9` followed by `a.x` raised on every read).
    The hit value comes back as the runtime's int64 word and is cast to the
    class attribute's C type."""
    _vp = gen._cast('void *', f"{ov}")
    build.assign(gen, f'_mojo_getattr_missed', f'0')
    build.assign(gen, f'_mojo_getattr_nothrow', f'1')
    _r = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                        [('void *', _vp), ('char *', gen._intern_string(aname))])
    build.assign(gen, f'_mojo_getattr_nothrow', f'0')
    _missed = gen._new_val('int', '_mojo_getattr_missed')
    _hit = gen._cmp(_missed, '==', '0')
    t = gen._new_temp(gtype)
    _bb_h = gen._new_bb(); _bb_m = gen._new_bb(); _bb_e = gen._new_bb()
    gen._cond_goto(_hit, _bb_h, _bb_m)
    gen._emit_label(_bb_h)
    gen._cast_into(t, gtype, _r)
    gen._goto(_bb_e)
    gen._emit_label(_bb_m)
    _fb = _cattr_instance_read(gen, ov, ot, aname, gname, gtype)
    gen._copy(t, f"{_fb}")
    gen._goto(_bb_e)
    gen._emit_label(_bb_e)
    return gtype, t


def _selfhost_sibling_member_kind(gen, module_name: str, method_name: str):
    """`'func'` if `<module_name>.<method_name>` names a registered top-level
    function of a self-host sibling module, `'other'` if the alias is a
    self-host sibling but the member is something else (a re-exported struct /
    AST-node type, a constant, …), else None.

    When it's a self-host sibling alias the qualifier is ALWAYS a removable
    Python-import artifact, so both cases re-dispatch on the bare name — only
    the entry point into the bare-name machinery differs."""
    if not _is_selfhost_sibling_alias(gen, module_name):
        return None
    if (method_name in getattr(gen, 'func_param_types', {})
            or method_name in getattr(gen, 'func_return_types', {})):
        return 'func'
    return 'other'


def _sibling_member_decl(gen, module_name: str, member_name: str) -> None:
    """Declare a `-> None` sibling member in THIS section before its call.

    The inliner places an inlined sibling module's code AFTER the importer's,
    so `ginf.push_emit_frame(...)` can precede its definition by thousands of
    lines. `_gmp_emit_imported_symbol_stubs` deliberately skips a name this TU
    defines (`inline_defined`) — a second, independently-typed declaration
    once contradicted a definition — and `_early_forwarders` emits its bridge
    beside the DEFINITION (after the call). Measured in the whole closure: the
    two remaining gcc errors were exactly this shape.

    Deliberately narrow: ONLY an explicit `-> None` annotation, whose emitted
    return type is `void` without any body inference. An unannotated or
    value-annotated return needs the definition's own inference (or a type the
    caller may not know), and a wrong guess is a hard conflicting-types error.
    The parameter list is the one the call site hashes, and the symbol is the
    one the call will name, so the declaration and the bridge/definition it
    faces agree by construction; `_elaborated_externs` is spliced into `parts`
    before the function bodies."""
    try:
        _mm = module_member_function_csym(gen, module_name, member_name)
        if not _mm:
            return
        _fs = _mm[3]
        _ra = getattr(_fs, 'return_type', None)
        if _ra is None:
            return
        if not (isinstance(_ra, gimple_ctypes.NoneLiteral)
                or _as_str(_ra) in ('None', 'NoneType')):
            return
        _sym = _as_str(gen._func_csym(member_name))
        _pts = _ggf._effective_param_types(gen, member_name)
        if not _pts:
            return
        _params = ', '.join([_as_str(_p) for _p in _pts])
        if not _params or '...' in _params:
            return
        _decl = f"extern void {_sym} ({_params});"
        _elab = getattr(gen, '_elaborated_externs', None)
        if _elab is not None and _decl not in _elab:
            _elab.append(_decl)
    except Exception:
        pass


def _register_sibling_module_member(gen, module_name: str, method_name: str,
                                    sub_ref=None):
    """Record `<module_name>.<method_name>` as an imported top-level FUNCTION
    of the sibling module the alias names, so re-dispatching the call on the
    bare name resolves to that definition's real mangled symbol.

    Two steps, and BOTH are required:

    1. `_note_own_func_home` pins the name's home module, so `_func_qualifier`
       can qualify a bare name the caller's own flat tables don't know yet
       (the defining module may be compiled LATER in an import cycle —
       `emit_infra <-> emit_stmts`, `emit_infra -> emit_calls -> emit_exprs ->
       emit_infra`).
    2. Register the MEMBER itself. `_note_own_func_home` alone is NOT enough
       and is recorded here so nobody re-lands it: a bare `import X as alias`
       records `imported_symbols[alias]` for the MODULE, never for its
       members, and `_func_mangleable`/`_func_csym` key off the SYMBOL's own
       entry. Without it the re-dispatched bare call has no signature, emits
       `__attribute__((weak)) ... "unavailable in compiled mode"`, returns 0,
       and exits 0 — a silent wrong value, which is what lets the whole-
       closure dump link and produce a wrong `.ci`.

    The signature is rebuilt from the DEFINING module's own parsed
    `FunctionDef` through `_resolved_export_entry`, NOT from
    `module_loader`'s text scan: the scan answers `int64_t f (void)` for an
    unannotated `def f(x)`, which as the only prototype in the file would
    reject its own call site.

    Registration happens ONLY when nothing has registered the name already.
    An import this compile already resolved properly — `_emit_stdlib_import_
    externs` for a stdlib/test module, `_register_link_imports` for a
    `from X import Y` — has an entry whose signature came from the DEFINING
    module's own compile, and overwriting it with a locally rebuilt one
    produced `non-trivial conversion in 'function_decl'` across
    `std/builtin/dtype.mojo` and `std/python/_cpython.mojo` (measured). A
    missing entry is the whole bug; an existing one is not this code's to
    improve.

    Shared by the two module-qualified-call branches — the self-host sibling
    one (`_selfhost_sibling_member_kind`, above) and the generic local-
    project one (further down) — instead of each keeping its own copy of
    these steps.

    Returns `(sub_ref, raw_export_entry)`: the module ref the alias names, as
    written in the import, and the scan's (un-upgraded) entry when the member
    was not registered yet AND the defining module exports it, else None.
    The generic branch's factory-value accessor still keys on that raw entry.

    The steps themselves live in `funcs_shared.register_module_member_
    function`. The module-qualified VALUE spelling (`x = m.f`) does not come
    here: it is keyed by the module-qualified C symbol
    (`funcs_shared.register_module_member_value`), so a bare name that the
    importer's own class or def also holds cannot answer for it.
    """
    return register_module_member_function(gen, module_name, method_name,
                                           sub_ref)


def _lower_bound_method_value(gen, struct_name: str, method: str,
                               self_type: str, self_val: str) -> tuple[str, str]:
    """Lower a method referenced as a plain value (not called at this
    site): `f = self.b`, `readline.set_completer(self.complete)`.

    Produces a `MojoBoundMethod *` (runtime/fire_runtime.h) pairing the
    method's real C function pointer with the already-lowered `self`
    receiver, reusing the same static-void*-var mechanism `_lower_
    IdentExpr` already uses to take the address of a free function used
    as a value (GIMPLE forbids `&func_name` as an rvalue) — see the
    `func_return_types`/`BUILTIN_VALUE_MAP` branches above. A later call
    through the resulting value (`f(...)`) is lowered by
    _lower_bound_method_call, which re-supplies `self` as the method's
    implicit first argument.

    No call-site args exist yet at a bare-reference site, so overload
    resolution can't pick among candidates by arity/type — only the
    unambiguous case (a single overload) is resolved to its exact
    mangled symbol; anything else falls back to _struct_method_csym's
    own unsuffixed-name convention (matches its behavior for any other
    caller that has no candidate list to resolve against).

    Refuses (RuntimeError, the established "fall back to interpreting
    this module from source" convention — see e.g. the AwaitExpr
    RuntimeError a few hundred lines up) when `method` is itself a
    compiled GENERATOR method (registered in
    self._generator_method_api, Milestone C step 3): a generator
    method's real callable surface is 4 separate extern "C" functions,
    `<base>_start/_resume/_value/_destroy` (see
    _gen_cpp_generator_unit's docstring) — there is no ordinary
    `struct_method_csym`-mangled C function for it at all (gen_module's
    Phase 2a skips emitting one, see the `_supported_generator_methods`
    check there). Before this check, this method computed `mangled`
    via `_struct_method_csym` exactly as if it named an ordinary
    method, and unconditionally emitted `static void * _funcptr_
    {mangled} = (void *){mangled};` (via `_funcptr_builtins_needed`)
    referencing that never-emitted symbol -- a hard, confusing GCC
    "'<mangled>' undeclared here (not in a function)" failure at
    `-fgimple` compile time instead of a clean, honest refusal here.
    Real-world case: Lib/glob.py's `_GlobberBase.selector` does
    `return self.select_exists` (glob.py:399), a bare reference to
    the generator method `select_exists` (glob.py:534, itself `yield`s
    directly) as a plain VALUE, not a call — see
    Lib/glob.py's `iglob` (fixed 2026-10-31). Even setting the
    undeclared-symbol crash aside, a `MojoBoundMethod*`'s own calling
    convention (`mojo_bound_method_call_N`, ONE call returning a
    single `int64_t`) has no way to represent "returns an iterable
    generator" at all -- correctly supporting this shape needs a new
    bound-method-value variant carrying the 4-function coroutine API
    through to a later call site, not just a declaration fix; out of
    scope for this narrow refusal.
    """
    if (struct_name, method) in gen._generator_method_api:
        raise RuntimeError(
            f"cannot compile module: `self.{method}` on struct "
            f"{struct_name!r} is a compiled GENERATOR method "
            "referenced as a plain value (not called here) -- a "
            "generator method's real callable surface is its "
            "`<base>_start/_resume/_value/_destroy` C++ coroutine "
            "API, which a MojoBoundMethod* (single-call, scalar-"
            "return) value can't represent -- falling back to "
            "interpreting this module from source instead")
    candidates = gen._struct_method_signatures.get(_gmm_sms_key(struct_name, method))
    if candidates and len(candidates) >= 2:
        raise RuntimeError(
            f"cannot compile module: method {struct_name}.{method!r} has "
            f"{len(candidates)} overloads and is referenced as a plain value; "
            "an overloaded method has no single address to bind -- falling "
            "back to interpreting this module from source instead")
    overload_id = ''
    if candidates and len(candidates) == 1:
        overload_id = candidates[0].get('overload_id', '') or ''
    mangled = _gmm_as_str(_ggf._struct_method_csym(gen, struct_name, method, overload_id))
    ret_type = gen.func_return_types.get(
        _gmm_as_str(mangled), gen.func_return_types.get(f"{struct_name}_{method}", 'int64_t'))
    gen._funcptr_builtins_needed.add(mangled)
    # This static feeds `mojo_bound_method_new` — the bound-method dispatch
    # supplies the receiver itself, so the symbol takes the RECEIVER-form word
    # entry (`module_gen._word_entry`), not the free function's (see
    # `_bound_method_fnptr_syms`).
    gen._bound_method_fnptr_syms.add(mangled)
    static_name = f'_funcptr_{mangled}'
    fn_ptr = gen._new_val('void *', static_name)
    if f"{struct_name}_{gimple_ctypes._safe_name(method)}" in gen._classmethod_names:
        # A @classmethod referenced through an instance binds `cls` to
        # the CLASS (the type tag), not the instance -- the same fix as
        # the direct-call receiver prepend in `_lower_struct_method_call`
        # and the reflection bound arms in module_gen. Binding the
        # instance made the callee observe a struct pointer as `cls`.
        # The tag is the RECEIVER's class when the receiver type names
        # one: an inherited classmethod read through a subclass instance
        # binds `cls` to the subclass (CPython), while `struct_name`
        # here is the DEFINING struct the fn pointer was resolved
        # against. Erased receivers (int64_t/void *) keep the defining
        # tag, exactly as before.
        _cls_tag_struct = gimple_exprtypes._struct_name_of(self_type)
        if _cls_tag_struct not in (getattr(gen, 'struct_field_types', None) or {}):
            _cls_tag_struct = struct_name
        # The shared class HANDLE, not the bare tag: `cls` is a class VALUE
        # like any other, and the word renderer / predicates answer handles
        # (`print(cls)`, `isinstance(x, cls)`, `type(cls)`), so a tag bound
        # here would print as an integer where CPython spells the class
        # (the int-equal-to-class-tag printing bug).
        self_void = (f'(void *)(intptr_t)'
                     f'{ginf.class_handle_word(gen, _cls_tag_struct)}')
    else:
        self_void = self_val if gimple_ctypes.TypeLattice.is_voidp(self_type) else gen._cast('void *', self_val)
    t = gen._call_expr('MojoBoundMethod *', 'mojo_bound_method_new',
                         [('void *', fn_ptr), ('void *', self_void)])
    gen._bound_method_ret_types[t] = ret_type
    # Record the callee's C symbol so a call through this bound-method
    # VALUE can consult _ret_boxed_word_funcs (the maybe-None mark a
    # `return` of a boxed-unknown word recorded) -- the same fact the
    # named struct-method call path reads at its result site. Without
    # this, `f = s.stored; v = f('a')` returned an unmarked word and
    # `not v` tested the box pointer bits instead of the boxed None.
    gen._func_value_names[t] = _as_str(mangled)
    return 'MojoBoundMethod *', t


# (receiver ctype, method) -> the fire_runtime.c function that serves as
# the bound-method `fn` when the value is boxed (see
# _lower_builtin_method_value). The shim receives the receiver as `self`
# (the bound-method calling convention: `bm->fn(bm->self, args)`) and must
# perform the same container-method call a direct spelling lowers to —
# `mojo_list_append_int` pushes the argument as the same raw slot word a
# direct `l.append(item)` call writes (int, struct-pointer and string
# elements all store their word verbatim). Extend this table, one runtime
# shim per (container, method) pair, as new escaped-value shapes appear.
_BUILTIN_METHOD_VALUE_SHIMS = {
    ('MojoList *', 'append'): 'mojo_builtin_list_append',
}


def _lower_builtin_method_value(gen, ot: str, ov: str, method: str) -> tuple[str, str]:
    """Lower a BUILTIN-CONTAINER method referenced as a plain value —
    `append = l.append` (python_mapdef_code's accumulator idiom in
    Tools/unicode/gencodec.py), `add = myset.add`, etc.

    Also covers `MojoBytes *` (bytes/bytearray) and `MojoMemoryView *`
    receivers — `append = result.append` on a bytearray held in a local
    (Lib/zipfile/__init__.py's `_ZipDecrypter.decrypter`).

    _lower_bound_method_value above covers USER-STRUCT methods only: a
    struct method has a real, statically-known mangled C symbol to take
    a function pointer of. A builtin container (MojoList*/MojoDict*/
    MojoSet*/MojoBytes*/MojoMemoryView*) has NO per-method C function at all — its methods are
    lowered inline at each direct call site (`mojo_list_append_int` vs
    `mojo_list_append_str` chosen by the ARGUMENT's type at that call).

    For a (container, method) pair that has a runtime shim in
    _BUILTIN_METHOD_VALUE_SHIMS the value is a REAL `MojoBoundMethod *`
    box (`mojo_bound_method_new(<shim fnptr>, <receiver>)`): the registered
    box stays callable when it ESCAPES the creating function (passed as a
    callback argument, returned, stored) — the generic dispatch at the
    call site (`mojo_fnptr_call_N` / `mojo_maybe_bound_call_N`) recognizes
    it and calls the shim with the receiver as `self`. Before the box,
    the value kept the container POINTER as its "callable" and the
    dispatch's bare-fnptr arm jumped into the container's heap allocation
    (SIGBUS — analyzer.py's `find_stores_in_tokens(stmt.contents,
    res.append)`, root cause #6 of
    COMPILE_FAIL_Tools_cases_generator_analyzer-part3-part2, doc deleted with the fix).

    For pairs without a shim the legacy binding is kept:
    - the receiver pointer is materialized into its own hidden void*
      local ONCE here, so the bound value keeps pointing at the ORIGINAL
      list even if the source variable is rebound afterwards (Python
      aliasing semantics);
    - the value itself stays the established boxed-int64_t handle
      (exactly what the generic getattr fallback produced before), so
      variable declarations, coercions and ABI are all unchanged;
    - the (receiver ctype, hidden local, method name) triple rides in
      gen._builtin_method_values keyed by this temp's C name, propagated
      onto assigned variable names by the same side-table carry-through
      AssignStmt/VarDecl already do for _bound_method_ret_types;
    - a later call through such a var (_lower_builtin_bound_method_call)
      dispatches into _lower_list_method/_lower_dict_method/
      _lower_set_method verbatim — identical behavior and element-type
      tracking to spelling the call directly on the container.

    Uses of the value OTHER than calling it in the same function keep
    that opaque-handle behavior — unsupported there (same pre-existing
    gap as before the box), unchanged."""
    recv = gen._cast('void *', ov)
    shim = _BUILTIN_METHOD_VALUE_SHIMS.get((ot, method))
    if shim is None:
        t = gen._new_temp('int64_t')
        gen._cast_into(t, 'int64_t', recv)
        gen._builtin_method_values[t] = (ot, recv, method)
        return 'int64_t', t
    # Boxed bound method: the shim is the runtime function the dispatch
    # calls with the receiver as `self`; `_funcptr_<shim>` is the same
    # pre-declared-static-void* mechanism every other function value uses
    # (the shim is a fire_runtime.c function, so the static's initializer
    # resolves at link). `append` returns None -> int 0 through the
    # bound-method dispatch.
    gen._funcptr_builtins_needed.add(shim)
    fp = gen._new_val('void *', f'_funcptr_{shim}')
    t = gen._call_expr('MojoBoundMethod *', 'mojo_bound_method_new',
                       [('void *', fp), ('void *', recv)])
    gen._bound_method_ret_types[t] = 'int64_t'
    # In-function calls through the value still prefer the direct
    # container-method dispatch (identical semantics, keeps element-type
    # tracking at the call site); the entry is keyed by the box temp, so
    # the legacy carry-through and lookup are unchanged.
    gen._builtin_method_values[t] = (ot, recv, method)
    return 'MojoBoundMethod *', t


def _lower_builtin_bound_method_call(gen, fname_raw: str,
                                     node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Call through a builtin-container method previously bound as a
    VALUE (`append = l.append; ...; append(x)`) — see
    _lower_builtin_method_value for why this can't go through the
    MojoBoundMethod* fn-pointer machinery. Dispatches to the exact same
    per-container lowering a direct `<recv>.<method>(...)` call uses, so
    argument typing (int vs str append), element-type propagation and
    return types all match the direct-call spelling exactly."""
    recv_ct, recv_v, method = gen._builtin_method_values[fname_raw]
    if gimple_ctypes.TypeLattice.is_list(recv_ct):
        return gen._lower_list_method(recv_v, method, node.args, node.kwargs)
    if gimple_ctypes.TypeLattice.is_dict(recv_ct):
        return gen._lower_dict_method(recv_v, method, node.args, node.kwargs)
    if gimple_ctypes.TypeLattice.is_bytes(recv_ct):
        return gen._lower_bytes_method(recv_v, method, node.args, node.kwargs)
    if gimple_ctypes.TypeLattice.is_memoryview(recv_ct):
        return gen._lower_memoryview_method(recv_v, method, node.args, node.kwargs)
    return gen._lower_set_method(recv_v, method, node.args)


def _auto_invoke_bound_method_value(gen, bm_val: str) -> tuple[str, str]:
    """Auto-invoke a deferred, uncalled `MojoBoundMethod *` value (`ov`)
    and return the invoked result's (ctype, value) — the shared lowering
    for every direct-consumer context where real Python auto-invokes a
    bare 0-arg property/method read before using it (chained member
    access `self.prop.attr`, binary-operator operands `self.prop + x`,
    subscript reads `self.prop[key]`).

    `mojo_bound_method_call_0` always returns an int64_t-typed C value;
    the method's STATICALLY INFERRED return type (`_bound_method_ret_
    types`, recorded from func_return_types at bound-method construction)
    is what every other consumer of that inference sees. When the two
    disagree — most commonly an inferred plain 'int' (the unannotated-
    field/param default) against the int64_t call result — the claimed
    ctype MUST be materialized into its own correctly-typed temp via an
    explicit cast: claiming 'int' while handing callers the raw int64_t
    temp made every later use emit mismatched-operand GIMPLE (GCC:
    "type mismatch in binary expression", `int = int64_t + int64_t`;
    real repro Lib/pathlib/__init__.py's PurePath.anchor,
    `return self.drive + self.root`, both @property getters inferred
    'int' from their `_drv`/`_root` field defaults). 'int64_t' needs no
    temp (the call result already is one); 'void' degrades to a scalar
    0 like the pre-consolidation copies did.
    """
    ret_type = gen._bound_method_ret_types.get(bm_val, 'int64_t')
    if gimple_ctypes.TypeLattice.is_double(ret_type):
        raw_t = gen._call_expr('double', 'mojo_bound_method_call_d0',
                                [('MojoBoundMethod *', bm_val)])
        return ret_type, raw_t
    raw_t = gen._call_expr('int64_t', 'mojo_bound_method_call_0',
                            [('MojoBoundMethod *', bm_val)])
    if gimple_ctypes.TypeLattice.is_word(ret_type):
        if _as_str(bm_val) in getattr(gen, '_bound_method_tagged', ()):
            gen._word_mark_boxed(raw_t)
            gen._word_mark_tagged(raw_t)
        return 'int64_t', raw_t
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        # The call already ran through the word helper above; a void
        # callee's Python value is `None`, answered with the marked
        # refs-none convention (`_mutator_none_value`), not a bare int 0
        # that prints `0` and folds `is None` to False.
        return _mutator_none_value(gen)
    return ret_type, gen._cast(ret_type, raw_t)


def _dunder_ctype_family(ct) -> str:
    """The coarse C-type family two spellings of one value can share.

    `_lower_struct_subscript_dunder` receives ALREADY-LOWERED argument
    ctypes, and a literal's lowered type (`int` for `0`) is not spelled the
    way the parameter's declaration is (`int64_t`). Discriminating same-arity
    overloads needs the family, not the exact spelling; `char *` (a string)
    and a container pointer stay distinct from the numeric families.
    """
    t = _gmm_as_str(ct or '').strip()
    if not t:
        return ''
    if gimple_ctypes.TypeLattice.ends_in_star(t):
        return 'char *' if gimple_ctypes.TypeLattice.is_cstr(t) else 'ptr'
    if (gimple_ctypes.TypeLattice.is_double(t) or gimple_ctypes.TypeLattice.is_c_float(t)):
        return 'float'
    if gimple_ctypes.TypeLattice.is_bool(t):
        return 'bool'
    if t.startswith('int') or t.startswith('uint') or t.endswith('_t'):
        return 'int'
    return t


def _struct_method_candidates(gen, sn, method):
    """The registered overloads for a struct method, or None.

    Shared by the subscript dispatch and the comparison lowering: both need
    the same candidate set before they can name a concrete overload.
    """
    sms = getattr(gen, '_struct_method_signatures', None) or {}
    # Membership, never `.get(...)` + truthiness: a missing key makes `.get`
    # return the shared None box, a non-zero word that the self-hosted `if not`
    # reads as present, and the caller then iterates it (mojo_iter_boxed_list
    # TypeError on `text[...]` during module_loader.py's stage2 dump).
    key = _gmm_sms_key(sn, method)
    if key in sms and sms[key]:
        return sms[key]
    for key_try in (f"{sn}:{method}", f"{sn}_{method}",
                    f"{sn}.{method}", f"{sn}__{method}"):
        if key_try in sms and sms[key_try]:
            return sms[key_try]
    for k in sms:
        if isinstance(k, str):
            if k == f'{sn}_{method}' or (k.endswith(':' + method)
                                         and sn in k.split(':')[0]):
                return sms[k]
            if method == '__setitem__' and sn in k and '__setitem__' in k:
                return sms[k]
    return None


def struct_set_eq_shim(gen, ctype):
    """The `_mojo_struct_eq_<S>` comparator for a struct-pointer `ctype`, or
    '' when this type cannot be a VALUE element of a set.

    A struct is a set element by value only when it has both an `__eq__` and
    a `__hash__` — Python's requirement for any hashable value. A
    `@dataclass` gets both synthesized (`ast_rewriter.
    add_dataclass_eq_methods`); a hand-written struct with both methods gets
    the same treatment. Without them the set keeps its old pointer-identity
    behaviour, which is the correct answer for an identity-comparing type.

    The returned name is written into the generated C, so the request is
    recorded in `gen._struct_set_eq_needed` and the reflection preamble emits
    exactly that shim (the `_elem_repr_needed` contract). A unit that emits no
    reflection preamble of its own (`emit_struct_defs=False`) names no shim —
    unless it is being spliced into a root that does (`_struct_set_hosted`).
    """
    if not (getattr(gen, 'emit_struct_defs', False)
            or getattr(gen, '_struct_set_hosted', False)):
        return ''
    if not gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return ''
    sn = gimple_exprtypes._struct_name_of(ctype)
    if not sn:
        return ''
    names = gen._struct_method_names.get(sn, ())
    if '__eq__' not in names or '__hash__' not in names:
        return ''
    cands = _struct_method_candidates(gen, sn, '__eq__')
    oid = ''
    if cands:
        oid = (_pick_overload_by_ctype(cands, [ctype]) or {}).get('overload_id', '') or ''
    csym = gen._struct_method_csym(sn, '__eq__', oid)
    ret = gen.func_return_types.get(csym)
    # A known non-bool `__eq__` cannot be the comparator (the shim casts the
    # result to int); the identity fallback stays in place for it.
    if isinstance(ret, str) and ret and not gimple_ctypes.TypeLattice.is_bool(ret):
        return ''
    gen._struct_set_eq_needed.add(sn)
    gen._struct_set_eq_csym[sn] = csym
    return f'_mojo_struct_eq_{sn}'


def _pick_overload_by_ctype(cands, arg_ctypes):
    """The candidate whose declared parameter ctypes best match arg_ctypes.

    Compares by FAMILY: the lowered `int` of a literal must match a declared
    `int64_t`, while `char *` (a string) and a container pointer stay
    distinct. Returns None when nothing matches, so a caller keeps its
    existing refusal/fallback instead of guessing.
    """
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]
    _best = None
    _best_score = 0
    for _c in cands:
        _score = 0
        _pcs = _c.get('param_ctypes') or []
        for _i in range(len(arg_ctypes)):
            if _i >= len(_pcs):
                break
            if (_dunder_ctype_family(arg_ctypes[_i])
                    == _dunder_ctype_family(_pcs[_i])):
                _score += 1
        if _score > _best_score:
            _best = _c
            _best_score = _score
    return _best


def _lower_struct_subscript_dunder(gen, ot: str, ov: str, method: str,
                                   arg_pairs: list) -> tuple[str, str] | None:
    """Dispatch `obj[key]` / `obj[key] = v` protocol on a USER-STRUCT
    instance to its own (or inherited, via the merged-methods view)
    `__getitem__` / `__setitem__` C method, with the arguments supplied
    as ALREADY-LOWERED (ctype, value) pairs so every call site keeps its
    existing single-evaluation guarantee (the surrounding statement
    lowering has usually already emitted code for the key/value exprs).

    Returns None when `ot` is not a known struct pointer or the class
    doesn't register that dunder — builtin containers (MojoList/
    MojoDict/MojoSet) never do, so their ordinary container branches are
    unaffected. Without this dispatch the struct-pointer fallbacks treat
    the instance itself as an array container (`_struct_data_field`
    pointer arithmetic) or degrade the read to an opaque int64_t handle;
    the latter is also a hard `-fgimple` error at any struct-valued
    element ("invalid types in nop conversion") and always silently-wrong
    semantics. Real: Lib/collections/__init__.py's `UserDict.get`
    (`return self[key]`) against UserDict's own `__getitem__`.
    """
    sn = gimple_exprtypes._struct_name_of(ot)
    if not sn or not gimple_ctypes.TypeLattice.ends_in_star(ot):
        return None
    cands = _struct_method_candidates(gen, sn, method)
    if not cands:
        return None
    chosen = None
    if len(cands) == 1:
        chosen = cands[0]
    else:
        n = len(arg_pairs)
        matching = [c for c in cands
                    if c.get('min_arity', 0) <= n <= c.get('max_arity')
                    if c.get('max_arity') is not None] or \
                   [c for c in cands if c.get('min_arity', 0) <= n]
        if len(matching) == 1:
            chosen = matching[0]
        elif len(matching) > 1:
            # Same-arity overloads: the reference must name ONE concrete
            # overload, never the suffix-less catch-all. The bare-name twin
            # of this dispatch scores the same way in `_resolve_overload`.
            chosen = _pick_overload_by_ctype(
                matching, [p[0] for p in arg_pairs])
            if chosen is None:
                # No ctype signal at all. Every survivor already has this
                # call's arity, and `_emit_call` coerces each argument to
                # the chosen overload's declared C parameter type, so any
                # survivor is ABI-valid; naming one is strictly better than
                # the bare symbol no overload defines. Deterministic first,
                # the same tie-break `_pick_overload_by_ctype` itself uses
                # when two candidates score equally. Measured:
                # `StringDict[StringSpan, Int][StringSpan("fruit")]` — both
                # `__getitem__` overloads erase to `(self, int64_t)`.
                chosen = matching[0]
    overload_id = (chosen or {}).get('overload_id', '') or ''
    mangled = _gmm_as_str(_ggf._struct_method_csym(gen, sn, method, overload_id))
    ret_type = (chosen or {}).get('ret_type') or gen.func_return_types.get(
        _gmm_as_str(mangled), gen.func_return_types.get(f"{sn}_{method}", 'int64_t'))
    # S3 `erased` (doc/TYPE_SOLVER.md): a `__getitem__` the solver answers `dyn` returns
    # the tagged word (`emit_funcs.method_erasable`). The read takes the word as its ctype
    # and is tagged, as a named method's call site is (`emit_methods`' method path), so the
    # consumer renders it by the box's kind instead of casting the word to the measured
    # pointer. Both keys are asked: the bare `Cls_m` an in-file method has, and the qualified
    # C symbol an imported one is named by.
    #
    # The name's presence in `_ret_may_hold_mixed` alone does NOT make the
    # definer emit the tagged word: the evidence pass (`_one`, module_gen)
    # records a name there for a mixed FIELD read (`return self.first` where
    # the field's class is mixed) while the definer's measured signature
    # stays the pointer (`char * Pair___getitem__`, whose `None` arm is the
    # NULL the return emitter's `mojo_box_word` unwrap produces). Forcing
    # the word here then handed the caller a tagged-word expectation over a
    # plain `char *` ABI: the packed NULL word failed `mojo_word_is_none`
    # and `q[0] is None` printed False (`classes/25_getitem_method`). The
    # erased read therefore also requires the PUBLISHED return type to be
    # the word -- the same gate the named-method path applies before it
    # tags its result (`is_word(ret_type)` above `_word_mark_tagged`).
    _pub_ret = gen.func_return_types.get(_gmm_as_str(mangled))
    if _pub_ret is None:
        _pub_ret = gen.func_return_types.get(f"{sn}_{method}")
    if _pub_ret is None:
        _pub_ret = ret_type
    _erased_read = method == '__getitem__' and (
        f"{sn}_{method}" in getattr(gen, '_ret_may_hold_mixed', ())
        or _gmm_as_str(mangled) in getattr(gen, '_ret_may_hold_mixed', ())) \
        and gimple_ctypes.TypeLattice.is_word(_pub_ret)

    if _erased_read:
        ret_type = 'int64_t'
    all_pairs = [(ot, ov)] + list(arg_pairs)
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        gen._emit_call('void', '', mangled, all_pairs)
        if method == '__setitem__':
            # Statement-context store: the callers (AssignStmt/AugAssign
            # subscript-target branches) discard the pair wholesale.
            return 'void', ''
        # A subscript READ always yields a value in real Python — but a
        # raise-only `__getitem__` body (e.g. _collections_abc.Mapping's
        # abstract `raise KeyError`, whose inferred C signature correctly
        # collapses to `void`) gives this call no result to hand back.
        # Emitting `('void', '')` here made every value-consuming context
        # synthesize garbage C: a `void _tN;` temp plus an empty-RHS
        # assignment (`_tN = ;`) — "variable or field '_tN' declared
        # void" / "expected expression before ';' token", 22 errors in
        # _collections_abc.py alone (Mapping.get's `return self[key]`
        # inside try/except, MutableMapping.update, Sequence indices...).
        # Return a typed zero placeholder instead: unreachable at runtime
        # (the callee raises first), valid C everywhere.
        zero = gen._new_val('int64_t', '0')
        return 'int64_t', zero
    t = gen._call_expr(ret_type, mangled, all_pairs)
    if _erased_read:
        gen._word_mark_boxed(t)
        gen._word_mark_tagged(t)
    if mangled in gen._return_elem_types:
        _elem_put(gen, t, gen._return_elem_types[mangled])
        if mangled in gen._return_nested_elem_types:
            gen._nested_elem_types[t] = gen._return_nested_elem_types[mangled]
    # The per-slot twin of the block above. A struct method that RETURNS a
    # heterogeneous tuple (`_ListIter.bounds` -> `(iter_len, {iter_len})` —
    # int slot + MojoSet* slot) records its per-slot ctypes at the return
    # (emit_stmts.py's `_return_slot_types[current_func_name]`), but this
    # method-call path re-keyed only the JOINED elem (`_return_elem_types`),
    # whose join is a single pointer type: the caller's `a, b = m()` unpack
    # then read slot 0 with the joined `MojoSet *` — `a + n` became pointer
    # arithmetic over an incomplete type, a hard gcc error (an ICE under
    # -fgimple). `_lower_named_call`'s own identical block covers bare-name
    # calls; this is the method-call half of the same gap.
    if mangled in gen._return_slot_types:
        gen._tuple_slot_types[t] = gen._return_slot_types[mangled]
    if mangled in gen._return_bool_slots:
        gen._tuple_bool_slots[t] = gen._return_bool_slots[mangled]
    return ret_type, t


def _lower_bound_method_call(gen, fname_raw: str, node: gimple_ctypes.CallExpr,
                              stored_ctype: str = 'MojoBoundMethod *') -> tuple[str, str]:
    """Call a `MojoBoundMethod *` value (see _lower_bound_method_value):
    `f = self.b; ...; f()`. Mirrors _lower_fnptr_call's runtime-helper
    indirection (GIMPLE can't cast-and-call in one expression), but
    through mojo_bound_method_call_N, which re-supplies the bound `self`
    as the method's implicit first argument.

    `stored_ctype` is `fname_raw`'s own declared C type — usually
    `MojoBoundMethod *` directly, but the var-type-inference pre-pass can
    default an assigned-from variable to `int64_t` (boxing the pointer,
    same convention every other unfamiliar struct pointer gets in this
    codegen); recover the real pointer through the same int64_t->void*->
    real-type cast dance `_lower_MemberExpr`'s object-lowering path uses
    for the identical situation.

    The NAME is resolved exactly as `_lower_fnptr_call` and
    `_lower_maybe_bound_call` resolve it, and for the same reason: a
    module-level global is stored in this module's globals STRUCT, so
    `gen._c_names.get(fname_raw, fname_raw)` on its own emits a reference
    to a bare C identifier that does not exist — gcc's "'f' undeclared".
    `f = m.truthy` at module scope followed by `f()` reached this function
    (through the `_actual_types` overlay the global store records, which is
    what makes the callee a bound method at all) and then failed to build
    for exactly this reason. A captured name goes through `_lower_IdentExpr`
    too, so it reads `_env->f`.
    """
    if fname_raw in gen._captures and gen._env_param:
        _bt, bm_raw = gen.lower_expr(gimple_ctypes.IdentExpr(name=fname_raw))
    elif fname_raw not in gen.var_types and fname_raw in gen._global_var_types:
        _bt, bm_raw = gen.lower_expr(gimple_ctypes.IdentExpr(name=fname_raw))
    else:
        bm_raw = gen._c_names.get(fname_raw, fname_raw)
    if gimple_ctypes.TypeLattice.is_bound_method(stored_ctype):
        bm_type, bm = 'MojoBoundMethod *', bm_raw
    else:
        ip = gen._ensure_local(stored_ctype, bm_raw)
        vp = gen._cast('void *', ip)
        bm = gen._cast('MojoBoundMethod *', vp)
    ret_type = gen._bound_method_ret_types.get(fname_raw)
    if ret_type is None:
        # The whole-program half: a bound method stored into a module global
        # and called from a DIFFERENT function than the one that stored it.
        # `_bound_method_ret_types` is reset per function, so by the time the
        # call is emitted the store's entry is gone; `_note_global_callable_
        # store` carries it to `_global_callable_ret_types` (keyed by name),
        # which is what survives the box. Without this `f = None; global f;
        # f = m.truthy` in one function and `f()` in another printed `1` for
        # a `-> bool` method.
        ret_type = gen._global_callable_ret_types.get(fname_raw, 'int64_t')
    _callee_name = (getattr(gen, '_func_value_names', {}).get(fname_raw)
                    or getattr(gen, '_func_value_names', {}).get(gen._cname(fname_raw))
                    or getattr(gen, '_func_value_names', {}).get(bm_raw)
                    or getattr(gen, '_func_value_names', {}).get(bm))
    return gen._lower_bound_method_call_value(bm, node, ret_type, _callee_name)


def _has_runtime_arity_spread(node) -> bool:
    """Does the call spread a `*x` whose length is only known at run time? The
    arity-numbered bound-call helpers cannot express it; `mojo_dyn_call` can."""
    for a in node.args:
        if isinstance(a, UnaryOp) and _as_str(a.op) == '*' \
                and not isinstance(a.operand, ListExpr):
            return True
    return False


def _bound_call_args_partition(gen, node):
    """Split a bound-value call's `node.args` into the positional values
    and the `**` spread operands, lowering each argument exactly once in
    written order. Returns `(widened, spreads)`: widened positional value
    strings (word-typed, as both bound call arms spell them) and the
    spread operands' lowered `(ctype, value)` pairs in written order.

    The parser puts a `**d` spelling in `args` as `UnaryOp(op='**')`
    beside the positional arguments (never in `node.kwargs`), and
    lowering that node is the operand identity (emit_exprs), so the
    bound-value arms used to widen it into ONE positional word: for
    argparse's `_ArgumentGroup.__init__` hop
    `super_init(description=description, **kwargs)` the generated C was
    `mojo_bound_method_call_kw_1(super_init, _kw, (int64_t)kwargs)` --
    the kwargs dict pointer occupied slot 0 (where `description`
    belongs) and every remaining registered slot missed its by-name
    lookup in the description-only packed dict, padding `0` (measured:
    `ValueError: invalid conflict_resolution value: 0` from
    `_ActionsContainer._get_handler`, the `conflict_handler` slot).
    A `*` spread whose operand is a statically-known LIST LITERAL is
    expanded into one positional value per element (each element's own
    type-aware word cast); a dynamic `*` spread (operand not a ListExpr)
    stays in `widened` exactly as before (its runtime-arity positional
    expansion is the direct-call path's spread consumer, not this arm's
    -- recorded residual, unchanged)."""
    widened = []
    spreads = []
    _box_floats = is_float_call(gen, node)
    for a in node.args:
        if isinstance(a, UnaryOp) and _as_str(a.op) == '**':
            st, sv = gen.lower_expr(a.operand)
            spreads.append((st, sv))
        elif isinstance(a, UnaryOp) and _as_str(a.op) == '*' \
                and isinstance(a.operand, ListExpr):
            # Expand `*[1, 2, ...]` into one positional value per element,
            # keeping each element's type-aware word cast as a separate slot.
            for _el in a.operand.elements:
                _et, _ev = gen.lower_expr(_el)
                widened.append(_ev if gimple_ctypes.TypeLattice.is_word(_et)
                               else gen._cast('int64_t', _ev))
        else:
            at, av = gen.lower_expr(a)
            widened.append(word_argument(gen, at, av, _box_floats))
    return (widened, spreads)


def is_float_call(gen, node) -> bool:
    """Does the method call or construction `node`, on a value whose class is not known
    here, reach a parameter the build proved a float slot? (`cross_module.float_callee`)"""
    if not ginf.attr_dispatch_boxes_floats(gen):
        return False
    if isinstance(node.func, gimple_ctypes.MemberExpr):
        return _cross_module.float_callee(node.func.member)
    return isinstance(node.func, gimple_ctypes.IdentExpr) and _cross_module.float_callee(node.func.name)


def word_argument(gen, atype: str, aval: str, box_floats: bool) -> str:
    """One argument of a call through a value, as the int64_t word such a call passes."""
    if gimple_ctypes.TypeLattice.is_word(atype):
        return aval
    if box_floats and gimple_ctypes.TypeLattice.is_double(atype):
        return gen._rt_call('int64_t', 'mojo_box_from_double', [aval])
    return gen._cast('int64_t', aval)


def _bound_call_kw_dict(gen, kwargs, spreads):
    """Build the packed kwargs `MojoDict *` for a bound-value call: the
    literal keywords (the existing `_pack_kwargs_dict` spelling, byte-
    identical when there is no spread) merged over copies of the `**`
    spread dicts in written order -- the direct-call convention
    (`mojo_dict_copy` the first spread so the caller's dict is never
    mutated, `mojo_dict_update` each later spread and finally the
    literals, so a literal keyword wins). A spread operand whose
    lowered type is not already a dict (an erased word holding the
    pointer) is cast to `MojoDict *` first."""
    if spreads:
        _kw = None
        for _sp in spreads:
            _st = _as_str(_sp[0])
            _sv = _sp[1]
            if not gimple_ctypes.TypeLattice.is_dict(_st):
                _sv = gen._cast('MojoDict *', _sv)
            if _kw is None:
                _kw = gen._rt_call('MojoDict *', 'mojo_dict_copy', [_sv])
            else:
                gen._rt_void('mojo_dict_update', [_kw, _sv])
        if kwargs:
            # Keys through this module's `str` view (`_gmm_as_str`): the raw
            # tuple-unpacked `kn` erases to int64_t on the self-hosted path
            # and `_pack_kwargs_dict` embeds each key as a literal, so the
            # literal would be its pointer decimal.
            _lit = gen._pack_kwargs_dict(
                {_gmm_as_str(kn): gen.lower_expr(kv) for kn, kv in kwargs})
            gen._rt_void('mojo_dict_update', [_kw, _lit])
        return _kw
    return gen._pack_kwargs_dict({_gmm_as_str(kn): gen.lower_expr(kv) for kn, kv in kwargs})


def _lower_maybe_bound_call(gen, fname_raw: str,
                            node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Call through a local that may hold EITHER a `MojoBoundMethod *` or a
    plain function pointer (see _assign_target's `_bm_tainted_locals`).
    Emits `mojo_maybe_bound_call_N`, which checks the runtime bound-method
    registry: a registered `MojoBoundMethod *` dispatches through
    `mojo_bound_method_call_N` (re-supplying `self`), anything else
    through `mojo_fnptr_call_N`. GIMPLE can't cast-and-call in one
    expression, hence the runtime helper — same indirection style as
    _lower_fnptr_call / _lower_bound_method_call."""
    fp_raw = gen._c_names.get(fname_raw, fname_raw)
    if fname_raw in gen._captures and gen._env_param:
        _t, fp_raw = gen.lower_expr(gimple_ctypes.IdentExpr(name=fname_raw))
    elif fname_raw not in gen.var_types and fname_raw in gen._global_var_types:
        _t, fp_raw = gen.lower_expr(gimple_ctypes.IdentExpr(name=fname_raw))
    fp_void = gen._cast('void *', f"{fp_raw}")
    if _has_runtime_arity_spread(node):
        _rt = gen._bound_method_ret_types.get(fname_raw)
        if _rt is None:
            _rt = gen._global_callable_ret_types.get(fname_raw, 'int64_t')
        return ggc._lower_fnptr_spread_call(gen, 'void *', fp_void, node, _rt)
    _part = _bound_call_args_partition(gen, node)
    widened = _part[0]
    _spreads = _part[1]
    n = len(widened)
    # A call that WRITES KEYWORD ARGUMENTS goes through the `_kw_` twin, which
    # threads the packed MojoDict through to a callee that declares
    # `**kwargs` (a variadic lambda — see runtime/fire_runtime.h's "Variadic
    # callables"). This local is branch-joined from a lambda and something
    # else, so the call site cannot know which; the `_kw_` helpers are
    # identical to their twins for every other kind of callee.
    _kwargs = getattr(node, 'kwargs', None) or []
    if _kwargs or _spreads:
        _kw = _bound_call_kw_dict(gen, _kwargs, _spreads)
        helper = f'mojo_maybe_bound_call_kw_{min(n, 8)}'
        lead = [('void *', fp_void), ('void *', _kw)]
    else:
        helper = f'mojo_maybe_bound_call_{min(n, 8)}'
        lead = [('void *', fp_void)]
    ret_type = gen._bound_method_ret_types.get(fname_raw)
    if ret_type is None:
        ret_type = gen._global_callable_ret_types.get(fname_raw, 'int64_t')
    raw_t = gen._call_expr('int64_t', helper, lead +
                             [('int64_t', w) for w in widened[:8]])
    if gimple_ctypes.TypeLattice.is_int_word(ret_type):
        if fname_raw in getattr(gen, '_bound_method_tagged', ()) \
                or fname_raw in getattr(gen, '_callable_tagged', ()):
            gen._word_mark_boxed(raw_t)
            gen._word_mark_tagged(raw_t)
        return ret_type, raw_t
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        return _mutator_none_value(gen)
    t = gen._cast(ret_type, raw_t)
    return ret_type, t


def _lower_bound_method_call_value(gen, bm: str, node: gimple_ctypes.CallExpr,
                                    ret_type: str = 'int64_t', _callee_name=None) -> tuple[str, str]:
    """Emit a call through an already-lowered `MojoBoundMethod *` VALUE
    (`bm`), the value-based twin of _lower_bound_method_call (shared so
    an arbitrary callable VALUE — `make_adder2(100)(2)`'s inner call
    result, `f = self.b; f()` — dispatches through the same runtime
    helper). `mojo_bound_method_call_N` re-supplies `bm->self` as the
    lifted function's implicit first argument (the captured env / bound
    receiver)."""
    if _callee_name is None:
        _callee_name = getattr(gen, '_func_value_names', {}).get(bm)
    if _has_runtime_arity_spread(node):
        return ggc._lower_fnptr_spread_call(gen, 'MojoBoundMethod *', bm, node, ret_type)
    # Unpack `lower_expr`'s `tuple[str, str]` return DIRECTLY per arg,
    # not `for at, av in [<comprehension>]` — a nested unpack over a list
    # comprehension of tuple-returning calls boxes both slots on the
    # self-hosted path, so `f'(int64_t){av}'` stringified the boxed `av`
    # pointer (`add5(37)` -> `(int64_t)41453655152` instead of
    # `(int64_t)37`). The partition also lifts `**` spread operands out
    # of the positional list (see `_bound_call_args_partition`): they
    # merge into the packed kwargs dict below instead of occupying a
    # positional slot as the dict pointer.
    _part = _bound_call_args_partition(gen, node)
    widened = _part[0]
    _spreads = _part[1]
    n = len(widened)
    # Keyword arguments through a bound VALUE (`superinit = super(...).__init__`
    # then `superinit(description=..., ...)`): pack the dict and go through
    # the `..._kw_N` twin, whose runtime arm binds by name from the
    # method-signature registry (see `mojo_bound_method_call_kw` in
    # fire_runtime.h). Without this the keyword values were never even
    # evaluated and the callee read register garbage in every named slot.
    # The `_lower_maybe_bound_call` pattern, verbatim. A `double`-returning
    # bound method with keywords keeps today's path (recorded decline: the
    # kw core returns a word).
    _kwargs = getattr(node, 'kwargs', None) or []
    if (_kwargs or _spreads) and not gimple_ctypes.TypeLattice.is_double(ret_type):
        _kw = _bound_call_kw_dict(gen, _kwargs, _spreads)
        helper = f'mojo_bound_method_call_kw_{min(n, 8)}'
        raw_t = gen._call_expr('int64_t', helper,
                               [('MojoBoundMethod *', bm), ('void *', _kw)] +
                               [('int64_t', w) for w in widened[:8]])
        if gimple_ctypes.TypeLattice.is_int_word(ret_type):
            if _callee_name and _as_str(_callee_name) in getattr(gen, '_ret_boxed_word_funcs', ()):
                gen._word_mark_maybe_none(raw_t)
            return ret_type, raw_t
        if gimple_ctypes.TypeLattice.is_void(ret_type):
            return _mutator_none_value(gen)
        t = gen._cast(ret_type, raw_t)
        return ret_type, t
    # A `double`-returning bound method has NO `dN` twin any more, the same
    # as a double-returning function value (`_lower_fnptr_call_value`): the
    # VALUE's `fn` is the receiver-form word wrapper
    # (`module_gen._float_value_word_entry` -> `_word_entry`), which boxes the
    # double return into the word, so the word family reads it in the
    # general-purpose register. The box is unboxed here. The `_d` twin read
    # the raw method's xmm0 and passed a double-box-unaware word argument, so
    # a forwarded or local call disagreed with the value it was handed.
    if gimple_ctypes.TypeLattice.is_double(ret_type):
        helper = f'mojo_bound_method_call_{min(n, 8)}'
        raw_t = gen._call_expr('int64_t', helper, [('MojoBoundMethod *', bm)] +
                              [('int64_t', w) for w in widened[:8]])
        return ret_type, gen._rt_call('double', 'mojo_box_double', [raw_t])
    helper = f'mojo_bound_method_call_{min(n, 8)}'
    raw_t = gen._call_expr('int64_t', helper, [('MojoBoundMethod *', bm)] +
                             [('int64_t', w) for w in widened[:8]])
    if gimple_ctypes.TypeLattice.is_int_word(ret_type):
        if _callee_name and _as_str(_callee_name) in getattr(gen, '_ret_boxed_word_funcs', ()):
            gen._word_mark_maybe_none(raw_t)
        return ret_type, raw_t
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        return _mutator_none_value(gen)
    t = gen._cast(ret_type, raw_t)
    return ret_type, t


# The two `struct.Struct` attributes that are DATA, not methods — name mapped
# to the Python type CPython's "not callable" message names for its value.
# See _lower_struct_attr_call, which is the only consumer.
_STRUCT_FMT_DATA_ATTRS = {'format': 'str', 'size': 'int'}


def _struct_build_value_list(gen, arg_nodes: list, codes):
    """Lower `arg_nodes` into a fresh MojoList* suitable for
    mojo_struct_pack_list / mojo_struct_pack_h. `codes` (may be None)
    drives per-field coercion when the format is statically known."""
    lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
    if any(isinstance(a, UnaryOp) and a.op in ('*', '**') for a in arg_nodes):
        codes = None   # a splat arg makes the per-index code mapping meaningless
    for idx, a in enumerate(arg_nodes):
        if isinstance(a, UnaryOp) and a.op in ('*', '**'):
            # `struct.pack(fmt, a, *rest)` — extend from the iterable's raw
            # int64 slots (struct splat args are ints in practice:
            # zipfile `_write_end_record`'s `*extra`).
            _it, _iv = gen.lower_expr(a.operand)
            _ip = (gen._ensure_local('MojoList *', _iv) if gimple_ctypes.TypeLattice.is_list(_it)
                   else gen._coerce_to_type('int64_t', 'MojoList *', gen._to_int64(_it, _iv)))
            gen._emit_call('void', '', 'mojo_list_extend', [('MojoList *', lst), ('MojoList *', _ip)])
            continue
        at, av = gen.lower_expr(a)
        code = codes[idx] if (codes is not None and idx < len(codes)) else None
        want_bytes = (code == 's') or (code is None and (gimple_ctypes.TypeLattice.is_bytes(at) or gimple_ctypes.TypeLattice.is_cstr(at)))
        want_double = (code in ('f', 'd')) or (code is None and (gimple_ctypes.TypeLattice.is_double(at) or gimple_ctypes.TypeLattice.is_c_float(at)))
        if want_bytes:
            if gimple_ctypes.TypeLattice.is_bytes(at):
                bp = gen._ensure_local('MojoBytes *', av)
            elif gimple_ctypes.TypeLattice.is_cstr(at):
                bp = gen._call_expr('MojoBytes *', 'mojo_bytes_from_cstr', [('char *', av)])
            else:
                vp = gen._cast('void *', av)
                bp = gen._coerce_to_type('void *', 'MojoBytes *', vp)
            cp = gen._cast('char *', bp)
            gen._emit_call('void', '', 'mojo_list_append_str', [('MojoList *', lst), ('char *', cp)])
        elif want_double:
            gen._emit_call('void', '', 'mojo_list_append_double', [('MojoList *', lst), ('double', av)])
        else:
            gen._emit_call('void', '', 'mojo_list_append_int', [('MojoList *', lst), ('int64_t', av)])
    return lst


# ── `struct` argument binding: which parameters may arrive BY NAME ──────────
#
# `struct`'s call surface is POSITIONAL-ONLY, with three exceptions. This
# table is a MEASUREMENT of CPython 3.14, not an inference from the docs: every
# candidate name below was passed to the real module and to a real
# `struct.Struct` instance, and only the three rows with a non-empty `kw` came
# back without a TypeError. Getting this wrong is not cosmetic in either
# direction — the omission this replaces read `node.args` and never looked at
# `node.kwargs` at all, so `struct.unpack_from(fmt, buf, offset=2)` ran with
# offset 0 and returned well-formed data read from the WRONG PLACE, and
# `struct.calcsize(fmt='<HH')` returned 0 where CPython raises.
#
# Per entry point:
#   kw       parameter name -> its positional index. A name absent from this
#            map is rejected with CPython's own message (see _struct_bind_args).
#   pos      the leading parameter names, in order (only used to name a
#            required parameter that a keyword left unfilled).
#   req      how many leading parameters are REQUIRED.
#   posonly  how many of those required leading parameters are
#            POSITIONAL-ONLY. This is why `struct.unpack_from` can accept
#            `offset=` but not `format=`: format is positional-only there, so
#            leaving it to a keyword reports "takes at least 1 positional
#            argument" rather than binding.
#   msg      the name CPython puts in its own message. Not derivable: the
#            module functions are `_struct.calcsize`/`_struct.pack`/... but
#            BOTH `unpack_from`s report as bare `unpack_from()`, because
#            `Struct.unpack_from` is the same C function reached through a
#            bound method.
_STRUCT_CALL_SIGS = {
    'calcsize':           {'kw': {}, 'pos': ('format',), 'req': 1, 'posonly': 1,
                          'msg': '_struct.calcsize'},
    'pack':               {'kw': {}, 'pos': ('format',), 'req': 1, 'posonly': 1,
                          'msg': '_struct.pack'},
    'unpack':             {'kw': {}, 'pos': ('format', 'buffer'), 'req': 2, 'posonly': 2,
                          'msg': '_struct.unpack'},
    'unpack_from':        {'kw': {'buffer': 1, 'offset': 2},
                          'pos': ('format', 'buffer', 'offset'), 'req': 2, 'posonly': 1,
                          'msg': 'unpack_from'},
    'iter_unpack':        {'kw': {}, 'pos': ('format', 'buffer'), 'req': 2, 'posonly': 2,
                          'msg': '_struct.iter_unpack'},
    'pack_into':          {'kw': {}, 'pos': ('format', 'buffer', 'offset'),
                          'req': 3, 'posonly': 3, 'msg': '_struct.pack_into'},
    'Struct':             {'kw': {'format': 0}, 'pos': ('format',), 'req': 1, 'posonly': 0,
                          'msg': 'Struct'},
    'Struct.pack':        {'kw': {}, 'pos': (), 'req': 0, 'posonly': 0,
                          'msg': 'Struct.pack'},
    'Struct.unpack':      {'kw': {}, 'pos': ('buffer',), 'req': 1, 'posonly': 1,
                          'msg': 'Struct.unpack'},
    'Struct.unpack_from': {'kw': {'buffer': 0, 'offset': 1},
                          'pos': ('buffer', 'offset'), 'req': 1, 'posonly': 0,
                          'msg': 'unpack_from'},
    'Struct.pack_into':   {'kw': {}, 'pos': ('buffer', 'offset'), 'req': 2, 'posonly': 2,
                          'msg': 'Struct.pack_into'},
}

# The never-taken value a `mojo_raise_type_error` call site hands back: a
# zero of whatever ctype the entry point's return type is, which is every
# ctype in `_STRUCT_MODULE_FN_RETVALS` plus the instance methods' `int`. A
# bare `0` initializes all of them, pointer temps included (C's null-pointer
# constant), so one entry covers the whole set.
_STRUCT_RAISE_STUB = '0'


def _struct_kwarg_rejection(sig, key, kw_name, npos, nkw):
    """CPython's TypeError text for a keyword `struct` call cannot accept.

    Which shape applies is decided by the ENTRY POINT, not by the name: an
    entry point with no nameable parameter at all is arg-clinic's
    `_struct.calcsize() takes no keyword arguments`, the two `unpack_from`s
    are hand-written FASTCALL|KEYWORDS C functions that name the offending
    keyword, and `struct.Struct` is arg-clinic over a single `format`
    parameter, whose first check is the total argument COUNT — so an unknown
    name there is reported as an overflow, never as an unknown keyword.
    """
    if not sig['kw']:
        return f"{sig['msg']}() takes no keyword arguments"
    if key == 'Struct':
        # `format` supplied positionally makes it a positional-argument
        # count; supplied by keyword (or absent) it is a keyword count.
        if npos:
            return f'Struct() takes at most 1 argument ({npos + nkw} given)'
        return f'Struct() takes at most 1 keyword argument ({nkw} given)'
    return f"{sig['msg']}() got an unexpected keyword argument '{kw_name}'"


def _struct_missing_required(sig, slots, npos):
    """CPython's TypeError text for a required parameter left unfilled, or
    None. A parameter that is POSITIONAL-ONLY and unfilled cannot be named,
    so CPython reports the whole call as short of positionals instead
    (`unpack_from() takes at least 1 positional argument (0 given)`); one
    that could have arrived by name is named outright (`unpack_from() missing
    required argument 'buffer' (pos 1)`)."""
    first_empty = 0
    while first_empty < len(slots) and slots[first_empty] is not None:
        first_empty += 1
    if first_empty >= sig['req']:
        return None
    if first_empty < sig['posonly']:
        plural = '' if sig['posonly'] == 1 else 's'
        return (f"{sig['msg']}() takes at least {sig['posonly']} positional "
                f"argument{plural} ({npos} given)")
    return (f"{sig['msg']}() missing required argument "
            f"'{sig['pos'][first_empty]}' (pos {first_empty + 1})")


def _struct_bind_args(node: gimple_ctypes.CallExpr, key):
    """Bind a `struct` call's arguments into CPython's positional order.

    Returns `(slots, err)`: `slots[i]` is the expression node bound to
    positional parameter `i` (None where nothing was supplied), and `err` is
    CPython's TypeError text, or None when the call binds.

    Arguments are bound positionals-first and then keywords-by-name, because
    that is the order in which Python both evaluates the argument expressions
    and fills the parameters — so a rejected call still runs its arguments'
    side effects, which is what `_lower_struct_attr_call` already does for the
    same reason.

    The ORDER the three possible errors are reported in is CPython's, not
    this function's convenience, and it is measurable: an entry point with no
    nameable parameter refuses every keyword before anything else is
    examined (that is where `struct.unpack(fmt=..., buffer=...)` gets "takes
    no keyword arguments" rather than a complaint about a format it never
    received), while on `unpack_from` an unfilled REQUIRED parameter outranks
    an unknown keyword (`s.unpack_from(offset=2, bogus=1)` reports the missing
    `buffer`). A keyword that names an already-filled slot is third.

    Only the errors a KEYWORD can cause are reported. A purely positional call
    that is short an argument keeps reaching the lowerings below and fails
    there, exactly as it did before: CPython's own text for those is a
    different string per entry point ("unpack expected 2 arguments, got 1",
    "missing format argument", "pack_into expected offset argument"), and
    reproducing that catalogue is not what the keyword bug was about. The one
    exception is a required parameter left empty *by* a keyword, which is this
    function's own doing and is therefore its own message.
    """
    sig = _STRUCT_CALL_SIGS[key]
    npos = len(node.args)
    slots = list(node.args)
    kws = list(getattr(node, 'kwargs', None) or [])
    if kws and not sig['kw']:
        return slots, f"{sig['msg']}() takes no keyword arguments"
    if kws and key == 'Struct' and npos + len(kws) > 1:
        # `struct.Struct` takes at most ONE argument, and its binder checks
        # that COUNT before it looks at any name — so a second argument is
        # the same "takes at most 1 ..." message whether it is a positional,
        # a second keyword, or `format` supplied twice.
        return slots, _struct_kwarg_rejection(sig, key, kws[0][0], npos, len(kws))
    unknown = None
    conflict = None
    for kwname, kwexpr in kws:
        if kwname not in sig['kw']:
            if unknown is None:
                unknown = kwname
            continue
        i = sig['kw'][kwname]
        while len(slots) <= i:
            slots.append(None)
        if slots[i] is not None:
            if conflict is None:
                conflict = (kwname, i + 1)
            continue
        slots[i] = kwexpr
    err = _struct_missing_required(sig, slots, npos)
    if err is None:
        if conflict is not None:
            err = (f"argument for {sig['msg']}() given by name "
                   f"('{conflict[0]}') and position ({conflict[1]})")
        elif unknown is not None:
            err = _struct_kwarg_rejection(sig, key, unknown, npos, len(kws))
    return slots, err


def _struct_bind_or_raise(gen, node: gimple_ctypes.CallExpr, key, rtype):
    """`_struct_bind_args`, with a rejected call turned into the CPython
    exception at RUNTIME.

    A call-arity error is a runtime raise, not a codegen error: real Python
    raises it while binding, and the surrounding program is expected to catch
    it (`try: struct.calcsize(fmt=f) except TypeError:`), which a codegen-time
    abort could not express. `mojo_raise` longjmps, so the zero this returns
    is only ever read on a path that cannot be reached — it exists so the
    enclosing expression still typechecks, the same convention
    `_lower_struct_attr_call` uses.
    """
    slots, err = _struct_bind_args(node, key)
    if err is None:
        return slots, None
    for a in node.args:
        gen.lower_expr(a)
    for _k, v in (getattr(node, 'kwargs', None) or []):
        gen.lower_expr(v)
    gen._emit_call('void', '', 'mojo_raise_type_error',
                   [('char *', gen._intern_string(gimple_ctypes._c_escape(err)))])
    return slots, gen._stub_result(rtype, _STRUCT_RAISE_STUB,
                                   f'struct {key} — {err}')


def _struct_buffer_arg(gen, node_arg):
    """Lower a struct unpack/pack_into buffer argument to a MojoBytes*."""
    bt, bv = gen.lower_expr(node_arg)
    if gimple_ctypes.TypeLattice.is_bytes(bt):
        return gen._ensure_local('MojoBytes *', bv)
    if gimple_ctypes.TypeLattice.is_cstr(bt):
        return gen._call_expr('MojoBytes *', 'mojo_bytes_from_cstr', [('char *', bv)])
    if gimple_ctypes.TypeLattice.is_memoryview(bt):
        return gen._call_expr('MojoBytes *', 'mojo_memoryview_tobytes', [('MojoMemoryView *', bv)])
    # A WORD of unknown kind (a slot read out of a list whose element type
    # the compile could not name, e.g. an untyped parameter's `buf[0]`): the
    # bytes object is the tagged word's PAYLOAD, and casting the box handed
    # the unpacker a MojoBytes header made of the box -- SIGSEGV with no
    # output (gimple_struct_mixed_reads_survive_a_function_boundary).
    if (gimple_ctypes.TypeLattice.is_word(bt)
            and (gen._word_may_be_box(_as_str(bv)) or gen._word_is_dyn(_as_str(bv)))):
        bv = gen._call_expr('int64_t', 'mojo_box_word', [('int64_t', bv)])
    vp = gen._cast('void *', bv)
    return gen._coerce_to_type('void *', 'MojoBytes *', vp)


def _struct_tag_unpack_result(gen, t, codes):
    gen._actual_types[t] = 'MojoList *'
    _elem_put(gen, t, _struct_elem_ctype(codes))
    # Per-slot kinds, so a format that mixes ints and floats still reads
    # each slot with the right accessor (see _struct_slot_kinds). Recorded
    # for EVERY format, not just mixed ones: it is the precise answer, and
    # it costs one dict write.
    kinds = _struct_slot_kinds(codes)
    if kinds:
        gen._struct_slot_kinds[t] = kinds
    # A MIXED format also marks its value as one whose slot kinds are
    # recorded on the VALUE itself, so a read with no compile-time index
    # (iteration, a computed subscript) can still be right: the runtime
    # returns a BOX for such a slot and the consumer resolves it by tag
    # (see _maybe_kinds_vals in gimple_codegen and mojo_list_get_boxed).
    # A uniform format does not mark, because its answer is the same either
    # way and an ordinary list must keep the plain accessor it always had.
    if len(set(kinds)) > 1:
        gen._word_mark_slot_kinds(t)


def _lower_struct_module_call(gen, node, method_name):
    """`struct.<fn>(...)` module-level call lowering (Stage 1/2/3).

    Every `return` below yields the C type this codegen assigns to the call's
    VALUE, taken from `gimple_ctypes._STRUCT_MODULE_FN_RETVALS` rather than
    spelled out again: the type estimator `_quick_type` consults the same table
    to write the enclosing function's PROTOTYPE, and a prototype the body must
    box its real value to satisfy is how a returned `MojoStructFmt *` used to
    arrive at its consumers as an `int64_t` (and `s.size` with it). One table,
    both sides, no second place to forget to update.
    """
    _RT = gimple_ctypes._STRUCT_MODULE_FN_RETVALS
    rtype = _RT[method_name]
    # Bind positionals and keywords BEFORE touching `args`: a keyword the
    # entry point does not accept is CPython's TypeError, and the arguments
    # must still have been evaluated when it is raised.
    args, raised = _struct_bind_or_raise(gen, node, method_name, rtype)
    if raised is not None:
        return raised
    if method_name == 'Struct':
        st, sv = gen.lower_expr(args[0])
        sv = _text_arg(gen, st, sv)
        t = gen._call_expr(rtype, 'mojo_struct_new', [('char *', sv)])
        # Remember a const-foldable format against the handle it produced, so
        # the INSTANCE methods can recover the same per-slot kinds the module
        # functions read straight off their own format argument (see
        # _lower_struct_instance_method).
        _sfmt = gen._try_const_fold_str(args[0])
        if _sfmt is not None:
            gen._struct_formats[t] = _sfmt
        return rtype, t

    fmt_node = args[0]
    fmt_codes = _struct_value_codes(gen._try_const_fold_str(fmt_node))
    ft, fv = gen.lower_expr(fmt_node)
    fv = _text_arg(gen, ft, fv)

    if method_name == 'calcsize':
        return _RT['calcsize'], gen._call_expr(_RT['calcsize'], 'mojo_struct_calcsize', [('char *', fv)])

    if method_name == 'pack':
        lst = _struct_build_value_list(gen, args[1:], fmt_codes)
        return _RT['pack'], gen._call_expr(_RT['pack'], 'mojo_struct_pack_list',
                                           [('char *', fv), ('MojoList *', lst)])

    if method_name in ('unpack', 'unpack_from', 'iter_unpack'):
        buf = _struct_buffer_arg(gen, args[1])
        if method_name == 'unpack_from' and len(args) >= 3:
            ot, ov = gen.lower_expr(args[2])
            off = gen._cast('int64_t', ov) if not gimple_ctypes.TypeLattice.is_word(ot) else ov
            t = gen._call_expr(_RT['unpack_from'], 'mojo_struct_unpack_from',
                               [('char *', fv), ('MojoBytes *', buf), ('int64_t', off)])
        elif method_name == 'unpack_from':
            zero = gen._new_val('int64_t', '(int64_t)0')
            t = gen._call_expr(_RT['unpack_from'], 'mojo_struct_unpack_from',
                               [('char *', fv), ('MojoBytes *', buf), ('int64_t', zero)])
        else:
            t = gen._call_expr(_RT[method_name], 'mojo_struct_unpack',
                               [('char *', fv), ('MojoBytes *', buf)])
        _struct_tag_unpack_result(gen, t, fmt_codes)
        return _RT[method_name], t

    if method_name == 'pack_into':
        buf = _struct_buffer_arg(gen, args[1])
        ot, ov = gen.lower_expr(args[2])
        off = gen._cast('int64_t', ov) if not gimple_ctypes.TypeLattice.is_word(ot) else ov
        lst = _struct_build_value_list(gen, args[3:], fmt_codes)
        gen._emit_call('void', '', 'mojo_struct_pack_into',
                       [('char *', fv), ('MojoBytes *', buf), ('int64_t', off), ('MojoList *', lst)])
        return _RT['pack_into'], gen._new_val(_RT['pack_into'], '0')

    raise RuntimeError(f'struct.{method_name}: unsupported')


def _lower_struct_instance_method(gen, fmt_val, method, node):
    """`s.<method>(...)` where `s` holds a `MojoStructFmt *` (struct.Struct)."""
    rtype = {'pack': 'MojoBytes *', 'unpack': 'MojoList *', 'unpack_from': 'MojoList *',
             'iter_unpack': 'MojoList *', 'pack_into': 'int'}[method]
    # Same keyword binding as the module functions, against the `Struct.*`
    # rows of _STRUCT_CALL_SIGS: `s.unpack_from(buf, offset=2)` is a real
    # CPython call whose offset used to be dropped, so the unpack read offset
    # 0 and returned a well-formed tuple of the wrong fields.
    args, raised = _struct_bind_or_raise(gen, node, f'Struct.{method}', rtype)
    if raised is not None:
        return raised
    fp = gen._ensure_local('MojoStructFmt *', fmt_val)
    if method == 'pack':
        lst = _struct_build_value_list(gen, args, None)
        return rtype, gen._call_expr(rtype, 'mojo_struct_pack_h',
                                     [('MojoStructFmt *', fp), ('MojoList *', lst)])
    if method in ('unpack', 'unpack_from', 'iter_unpack'):
        buf = _struct_buffer_arg(gen, args[0])
        if method == 'unpack_from' and len(args) >= 2:
            ot, ov = gen.lower_expr(args[1])
            off = gen._cast('int64_t', ov) if not gimple_ctypes.TypeLattice.is_word(ot) else ov
            t = gen._call_expr(rtype, 'mojo_struct_unpack_from_h',
                               [('MojoStructFmt *', fp), ('MojoBytes *', buf), ('int64_t', off)])
        elif method == 'unpack_from':
            zero = gen._new_val('int64_t', '(int64_t)0')
            t = gen._call_expr(rtype, 'mojo_struct_unpack_from_h',
                               [('MojoStructFmt *', fp), ('MojoBytes *', buf), ('int64_t', zero)])
        else:
            t = gen._call_expr(rtype, 'mojo_struct_unpack_h',
                               [('MojoStructFmt *', fp), ('MojoBytes *', buf)])
        # The instance's format is only known at RUNTIME (it lives in the
        # compiled MojoStructFmt), so the per-slot kinds come from the
        # const-folded format recorded when this handle was built — the
        # same answer the module functions get for free, and the difference
        # between `s.unpack(buf)` reading a mixed format's float slot as its
        # IEEE-754 bits and reading it as a float.
        _struct_tag_unpack_result(
            gen, t, _struct_value_codes(gen._struct_formats.get(fmt_val)))
        return rtype, t
    if method == 'pack_into':
        buf = _struct_buffer_arg(gen, args[0])
        ot, ov = gen.lower_expr(args[1])
        off = gen._cast('int64_t', ov) if not gimple_ctypes.TypeLattice.is_word(ot) else ov
        lst = _struct_build_value_list(gen, args[2:], None)
        gen._emit_call('void', '', 'mojo_struct_pack_into_h',
                       [('MojoStructFmt *', fp), ('MojoBytes *', buf), ('int64_t', off), ('MojoList *', lst)])
        return rtype, gen._new_val(rtype, '0')
    raise RuntimeError(f'struct.Struct.{method}: unsupported')


# `struct.Struct`'s instance namespace is CLOSED, and this codegen models all
# of it, so a member call on a `MojoStructFmt *` receiver that is not one of
# the five pack/unpack methods is not "unknown" — it is a determinate error
# with a determinate exception, and this is the only place that can say which.
#
# Two shapes, and the split is real Python's, not a guess:
#
#   * `format` and `size` are DATA attributes. In CPython both are
#     getset_descriptors on the type (`struct.Struct.format` is the format
#     STRING, `struct.Struct.size` the computed byte count) — there is no
#     `Struct.format()` method for either to shadow, and the struct module
#     has no formatting entry point at all, so reading one is a `str`/`int`
#     and CALLING one is `TypeError: '<type>' object is not callable`. The
#     READ half is already correct and routed to `mojo_struct_format` /
#     `mojo_struct_size` (see emit_exprs.py's `MojoStructFmt *` +
#     ('size', 'format') attribute case); this is the call half of the same
#     fact.
#   * any other name is not an attribute of the type at all, so it is an
#     `AttributeError` — the same answer `mojo_obj_getattr` already gives on
#     a miss (see fire_runtime.c's mojo_raise_attribute_error).
#
# Before this, the caller's method-name whitelist let both shapes escape to
# the generic receiver dispatch, where they landed in one of two wrong
# places depending on nothing more than the spelling of the name:
#
#   * `format` is in the container-method name list further down in
#     `_lower_method_call`, so `s.format(70)` emitted
#     `mojo_obj_call1(handle, "format", 70)` — a runtime function that is a
#     documented hardcoded `return 0` ("Stub: dynamic method call on opaque
#     Python object"). A silent 0, exit 0, for a call CPython rejects
#     outright: the worst possible outcome, since nothing distinguishes it
#     from a real 0.
#   * `size` is NOT in that list, so `s.size()` fell all the way through to
#     `_lower_struct_method_call` and emitted a call to the phantom C symbol
#     `_MojoStructFmt_size` that nothing ever defines — a link failure on a
#     shape whose correct answer is a two-line try/except.
#
# Neither is reachable from real stdlib code, which is why both survived, but
# the point of closing the branch is that the NEXT name added to that
# container list cannot silently reopen the same hole on this closed type.
# Arguments are still lowered first: real Python evaluates them before it
# discovers the callee is not callable, so `s.format(side_effect())` must
# run `side_effect()`.
def _struct_attr_format(gen, member_node):
    """The const-folded format string of the `struct.Struct('<fmt>')` a
    `MojoStructFmt *` receiver was read from, or None.

    `member_node` is the receiver expression, e.g. the `r.F` of `r.F.unpack(b)`.
    The owner is recovered in three ways, in decreasing order of how much can
    be concluded from it:

      * a local of a KNOWN struct type (`var r: Rec` / `r = Rec()`), from the
        receiver's declared `var_types` entry;
      * `self` inside that struct's own method, from `_current_struct_name`;
      * the class named directly (`A.F`).

    With an owner, the answer comes from the `(owner, attr)` table and is
    exact even when two classes declare the same attribute name with
    DIFFERENT formats. With no owner, the name-only table answers only while
    the name is unambiguous across the whole module — a collision records
    None rather than a guess, and the read falls back to the runtime's own
    per-slot kinds (correct for the whole-result repr, untyped for the rest).
    """
    owner = getattr(member_node, 'obj', None)
    attr = member_node.member
    if isinstance(owner, gimple_ctypes.IdentExpr):
        cands = []
        vt = _elem_name(gen.var_types.get(owner.name))
        if isinstance(vt, str) and gimple_ctypes.TypeLattice.ends_in_star(vt):
            cands.append(vt[:-2])
        if owner.name == 'self':
            cur = getattr(gen, '_current_struct_name', None)
            if cur:
                cands.append(_as_str(cur))
        cands.append(owner.name)
        for c in cands:
            fmt = gen._struct_attr_formats_scoped.get((c, attr))
            if fmt:
                return fmt
    return gen._struct_attr_formats.get(attr)


def _lower_struct_attr_call(gen, method, node: gimple_ctypes.CallExpr):
    for a in node.args:
        gen.lower_expr(a)
    for _, kv in (getattr(node, 'kwargs', None) or []):
        gen.lower_expr(kv)
    # `_emit_call`, not a raw `gen._emit`: the detail is a string-pool global,
    # and passing a `_slit_N` straight as a call argument is rejected inside a
    # `__GIMPLE`-tagged function ("invalid argument to gimple call", gcc
    # -fgimple strict mode) — the pool global has to be loaded into a local
    # first, which is exactly what `_emit_call`'s coercion loop does for a
    # `_slit_` operand.
    if method in _STRUCT_FMT_DATA_ATTRS:
        # The CPython text names the type of the VALUE read, not the
        # receiver: `s.format` is a str and `s.size` is an int, so those are
        # the two messages, in the same order as the table.
        detail = f"'{_STRUCT_FMT_DATA_ATTRS[method]}' object is not callable"
        raiser = 'mojo_raise_type_error'
    else:
        detail = f"'_struct.Struct' object has no attribute '{method}'"
        raiser = 'mojo_raise_attribute_error'
    gen._emit_call('void', '', raiser,
                   [('char *', gen._intern_string(gimple_ctypes._c_escape(detail)))])
    # mojo_raise() longjmps and never returns, so this value is dead on every
    # path that reaches it; it exists only so the surrounding expression still
    # typechecks, exactly as the other never-taken raise sites in this file
    # return a zero of the shape their caller wanted.
    return gen._stub_result('int64_t', '(int64_t)0',
                            f'struct.Struct.{method}() — raises at runtime')


# A `M.<fn>` call on a module THIS compile cannot resolve, where `M.<fn>` is a
# libm symbol. `import math` binds a module MARKER (an `int64_t` global
# initialised to 0) because there is no Mojo source for `math` under this
# checkout's stdlib — but every member below is a C library function, `<math.h>`
# is already in every generated preamble (module_gen's preamble block), and
# `_LIBC_SIGS` already pins most of these symbols' signatures for argument
# coercion. So the call is a libc call wearing a module's name, and lowering it
# as one is not a shortcut: it is the whole implementation.
#
#   member -> (C symbol, result C type, argument C types, truncate to int?)
#
# The last flag is `math.floor` / `math.ceil` and nothing else: Python's two
# return an `int` and C's two return a `double`, so without the truncation
# `print(math.floor(1.5))` prints `1.0` where CPython prints `1`. The other
# members return a float in both languages and go through unchanged.
#
# NOT here, deliberately, and each for its own reason rather than by omission:
# a module CONSTANT (`math.pi` — a value, not a call, and it needs a
# different mechanism than a lowered call); the INTEGER members (`math.gcd`,
# `math.factorial`), which are not libm at all; and anything with a non-libm
# implementation. A member absent from this table is a named failure, which is
# what `mojo_module_not_compiled` says, and is the correct answer for a member
# this table cannot honour.
_MODULE_MEMBER_LIBC: dict[str, dict[str, tuple]] = {
    'math': {
        'floor': ('floor', 'int64_t', ['double'], True),
        'ceil': ('ceil', 'int64_t', ['double'], True),
        'trunc': ('trunc', 'int64_t', ['double'], True),
        'sqrt': ('sqrt', 'double', ['double'], False),
        'fabs': ('fabs', 'double', ['double'], False),
        'pow': ('pow', 'double', ['double', 'double'], False),
        'exp': ('exp', 'double', ['double'], False),
        'log': ('log', 'double', ['double'], False),
        'log2': ('log2', 'double', ['double'], False),
        'log10': ('log10', 'double', ['double'], False),
        'log1p': ('log1p', 'double', ['double'], False),
        'expm1': ('expm1', 'double', ['double'], False),
        'sin': ('sin', 'double', ['double'], False),
        'cos': ('cos', 'double', ['double'], False),
        'tan': ('tan', 'double', ['double'], False),
        'asin': ('asin', 'double', ['double'], False),
        'acos': ('acos', 'double', ['double'], False),
        'atan': ('atan', 'double', ['double'], False),
        'atan2': ('atan2', 'double', ['double', 'double'], False),
        'sinh': ('sinh', 'double', ['double'], False),
        'cosh': ('cosh', 'double', ['double'], False),
        'tanh': ('tanh', 'double', ['double'], False),
        'hypot': ('hypot', 'double', ['double', 'double'], False),
        'copysign': ('copysign', 'double', ['double', 'double'], False),
        'fmod': ('fmod', 'double', ['double', 'double'], False),
        'erf': ('erf', 'double', ['double'], False),
        'erfc': ('erfc', 'double', ['double'], False),
    },
}


def module_member_libc(module: str, member: str):
    """`(symbol, result ctype, arg ctypes, truncate)` for a libm-backed member
    of an uncompiled module marker, or None.

    None is the answer for every member this table does not carry, and the
    caller then raises — which is the behaviour that was right for all of them
    before the table existed, and is still right for the ones it cannot
    honour. The ARITY is checked by the caller, not here, because a member
    spelled with the wrong number of arguments is a different error (a Python
    TypeError at run time) and not a licence to call the C function anyway."""
    _mods = _MODULE_MEMBER_LIBC.get(_as_str(module))
    if _mods is None:
        return None
    return _mods.get(_as_str(member))


def _mojo_declares(path: str, name: str) -> bool:
    """True when the Mojo source at `path` declares or re-exports `name`.

    A name is declared by a top-level `def`/`fn`/`struct`/`trait`/`enum`/
    `alias`/`comptime`/`var`/`let`, or re-exported by a `from ... import`
    (the `__init__.mojo` package surface is a re-export list, not a set of
    `def`s, so a declaration-only check falsely rejects every name a
    package exposes — e.g. `std.math.exp`, which is re-exported from
    `math.mojo` by `math/__init__.mojo`).

    Best-effort: a read failure is "not declared" (the caller then reports
    the missing declaration, which is the safer direction for a diagnostic)."""
    import re as _re
    try:
        with open(path, 'r') as _f:
            _txt = _f.read()
    except Exception:
        return False
    _pat = _re.compile(r'^\s*(?:def|fn|struct|trait|enum|alias|comptime|var|let)\s+'
                       + _re.escape(name) + r'\b', _re.M)
    if _pat.search(_txt) is not None:
        return True
    # Re-export: `from .mod import name` / `from .mod import (..., name, ...)`.
    # The multiline form puts the name on its own line inside the parens.
    _imp = _re.compile(r'^\s*from\s+\S+\s+import\b.*\b' + _re.escape(name) + r'\b', _re.M)
    if _imp.search(_txt) is not None:
        return True
    _imp_item = _re.compile(r'^\s+' + _re.escape(name) + r'\s*,?\s*(?:#.*)?$', _re.M)
    if _imp_item.search(_txt) is not None:
        return True
    return False


def _uncompiled_module_marker(gen, node) -> str:
    """The module name behind `mod.member(...)` when `mod` is a bare-import
    marker for a module THIS COMPILE never compiled, else `''`.

    `import argparse` in a compiled program binds a module MARKER: an
    `int64_t` global initialised to 0 (`_root_globals.argparse = 0`), because
    `module_loader.can_resolve_module_path('argparse')` is false — there is no
    source under this checkout's stdlib to compile. Every method on that marker
    then used to be answered by this file's generic scalar passthrough, which
    echoes the receiver unchanged: so `ArgumentParser(...)` "constructed" a 0,
    `add_argument`/`parse_args` echoed the 0 back, and the program computed
    with a parser that is not a parser, silently, until the first attribute
    read off the result died with an `AttributeError` naming an attribute of a
    class the program never built
    (DELETED commit 319ab932c).

    Keyed on `_module_alias_names`, NOT `imported_symbols`, for the reason that
    set's own docstring gives at length (an unresolved `from X import name`
    binding has the identical dict shape, and taking the broader set once
    wrongly excluded the genuine `block_idx.x` GPU-intrinsic accessor shape).
    The `MemberExpr`/`IdentExpr` shape is required too: a marker reached by any
    other spelling is not a call on it.

    Cached per name on `gen` because the answer is a filesystem question and
    the call site is not."""
    fn = getattr(node, 'func', None)
    if not isinstance(fn, gimple_ctypes.MemberExpr):
        return ''
    obj = fn.obj
    if not isinstance(obj, gimple_ctypes.IdentExpr):
        return ''
    name = _as_str(obj.name)
    method = _as_str(getattr(fn, 'member', '') or '')
    if name not in getattr(gen, '_module_alias_names', ()):
        return ''
    # A module this compiler answers at COMPILE TIME (`re`: see
    # `module_shared._COMPILE_TIME_CALL_MODULES`) is exempt, and the exemption
    # is the SAME table the recogniser that makes it compile-time handled reads.
    # `can_resolve_module_path` below is false for `re` — it asks whether there
    # is Mojo SOURCE for a module under `TEST_PATH`/`std*`, and the real Python
    # stdlib is neither — so without this the raise fired on a marker whose
    # value nothing reads: `re.compile("...")` is stubbed to 0 and `.finditer()`
    # is answered from `_regex_patterns`, which is the whole design, and raising
    # turned a working `for m in re.compile(p).finditer(src)` into
    # `NotImplementedError: module 're' is not compiled into this binary`. That
    # is a regression against master, caught by
    # `test_silent_noop_iter.py::finditer_still_lowered`.
    if gimple_ctypes.compile_time_call_module(name):
        return ''
    # A module THIS compile emitted is not a marker, whatever the filesystem
    # says. `can_resolve_module_path` below answers "is there Mojo SOURCE for
    # this name under std*/test*", which is false for every PYTHON module of
    # the compiler itself — `ownership_check`, `ownership_destruct`,
    # `regex_compile` — yet those are compiled into the binary (they are
    # `_COMPILER_SOURCES`, hashed into the CAS key for exactly that reason) and
    # their calls are real extern calls into emitted code. Without this the
    # raise fired on them, and the self-hosted compiler died on its first
    # compile with
    #
    #   NotImplementedError: ownership_check.check_module_ownership: module
    #   'ownership_check' is not compiled into this binary
    #
    # naming a module that was, from a call site (`gimple_codegen.
    # _check_ownership`) that has been in the compiler since 2026-09-15 and
    # whose diagnostics every compile depends on.
    #
    # `_compiled_modules` is the emission record itself, so this asks the
    # question that matters — did I write this module's code — rather than a
    # proxy for it. The two exemptions answer opposite halves and neither
    # subsumes the other: `compile_time_call_module` is for a module that is
    # NOT compiled and whose value nobody reads, this one for a module that IS
    # compiled.
    if name in (getattr(gen, '_compiled_modules', None) or ()):
        return ''
    cache = getattr(gen, '_uncompiled_marker_cache', None)
    if cache is None:
        cache = {}
        gen._uncompiled_marker_cache = cache
    _ckey = name + '\x00' + method
    if _ckey in cache:
        return cache[_ckey]
    _info = (gen.imported_symbols or {}).get(name)
    _mod = _as_str(_info.get('module') or '') if isinstance(_info, dict) else ''
    # The check above asks about the NAME the call is spelled with, which for
    # `import mojo.middle.import_ambiguity as _import_ambiguity` is the alias, not
    # the module. `_compiled_modules` records module spellings, so the alias's
    # MODULE is what says whether its code was emitted. Without this the call in
    # `module_gen` raised `module 'mojo.middle.import_ambiguity' is not compiled
    # into this binary` in the self-hosted compiler on its first compile.
    # Only a PYTHON module: a `.mojo` module answers the caller's "has no
    # declaration" check (`_lower_module_marker_call`), which needs the marker.
    if _mod and _mod in (getattr(gen, '_compiled_modules', None) or ()):
        _src_path = gen._submodule_source_path(_mod)
        if not (_src_path and _src_path.endswith('.mojo')):
            cache[_ckey] = ''
            return ''
    _resolvable = True
    if _mod:
        try:
            import module_loader as _mlmod_marker
            _resolvable = _mlmod_marker.can_resolve_module_path(_mod)
        except Exception:
            _resolvable = True      # cannot ask -> assume the module is fine
    if _resolvable and method:
        _src_path = None
        try:
            _src_path = gen._submodule_source_path(_mod or name)
        except Exception:
            _src_path = None
        if _src_path and os.path.isfile(_src_path) and not _mojo_declares(_src_path, method):
            _resolvable = False
    cache[_ckey] = '' if _resolvable else (_mod or name)
    return cache[_ckey]


def _is_callable_field_name(gen, member: str) -> bool:
    """`member` names a FIELD of some struct this program defines and a METHOD
    of none: `obj.<member>(...)` on an untyped box can then only be a call
    through the field's value (see the callable-field arm in
    `_lower_method_call`). A name that is a method anywhere keeps the method
    paths, which is the conservative direction."""
    _m = _as_str(member)
    _seen = False
    for _sn in gen.struct_field_types:
        _fm: dict = gen.struct_field_types[_as_str(_sn)]
        if _m in _fm:
            _seen = True
            break
    if not _seen:
        return False
    for _sn2 in gen._struct_method_names:
        if _m in _as_set(gen._struct_method_names[_as_str(_sn2)]):
            return False
    return True


# Methods of a run-time compiled pattern / its match objects, called on a word whose
# static kind nothing recorded (`magic_check.search(s)`, `m.group(1)`).
_RE_DYN_METHODS = frozenset(('match', 'search', 'fullmatch', 'findall', 'group', 'groups',
                             'start', 'end', 'span', 'sub', 'split', 'finditer'))


def _re_word_of(gen, t, v):
    """A lowered value (type `t`, value `v`) as an int64_t word (a string as its pointer)."""
    if gimple_ctypes.TypeLattice.is_double(t):
        return gen._call_expr('int64_t', 'mojo_box_from_double', [('double', v)])
    return gen._to_int64(t, v)


def _held_word(gen, t, v):
    """`v` as the word it already is: `_to_int64` boxes a Python int, which an
    `int64_t` value of unknown kind (a string box, say) must not be."""
    return v if t == 'int64_t' else gen._to_int64(t, v)


def _re_word_arg(gen, expr):
    """Lower `expr` to an int64_t word (a string as its pointer)."""
    t, v = gen.lower_expr(expr)
    return _re_word_of(gen, t, v)


def _re_result_elem(subj_t):
    """The element type of a pattern method's list result. The pieces are the
    SUBJECT's kind (the runtime tags each one), so a bytes subject's are bytes
    objects and anything else's are str."""
    return 'MojoBytes *' if gimple_ctypes.TypeLattice.is_bytes(subj_t) else 'char *'


def _text_arg(gen, ctype: str, val: str) -> str:
    """`val` as the `char *` a runtime function reads TEXT through.

    A word can hold the pointer itself or a string BOX (a mixed-type local, a
    mixed-return function), and a bare cast of the box hands over its header
    bytes: the compiled `re.sub` answered an empty string and `re.escape`
    escaped `\\x01`. The view takes the string out of the box."""
    if gimple_ctypes.TypeLattice.is_cstr(ctype):
        return val
    return gen._call_expr('char *', 'mojo_word_str_view',
                          [('int64_t', gen._to_int64(ctype, val))])


def _path_text(gen, ctype: str, val: str) -> tuple[str, str]:
    """A `os.path` str operand: a word may be a string BOX (`d = None` then
    `d = os.path.dirname(..)`), which the path runtime cannot read."""
    if gimple_ctypes.TypeLattice.is_word(ctype):
        return 'char *', _text_arg(gen, ctype, val)
    return ctype, val


def _lower_re_dynamic_call(gen, node: gimple_ctypes.CallExpr, recv, method):
    """`obj.method(*args, **kw)` on a word of unknown kind: the run time decides
    whether it is a pattern / match (`mojo_re_call`)."""
    if method == 'split' and len(node.args) <= 1 and not getattr(node, 'kwargs', None):
        # str.split and pattern.split share a name: the run time tells them apart.
        if node.args:
            at, av = gen.lower_expr(node.args[0])
            a0 = _re_word_of(gen, at, av)
        else:
            at, a0 = 'int64_t', gen._new_val('int64_t', '0')
        r = gen._call_expr('int64_t', 'mojo_split_dyn',
                           [('int64_t', gen._to_int64('int64_t', recv)), ('int64_t', a0)])
        lt = gen._coerce_to_type('int64_t', 'MojoList *', r)
        _elem_put(gen, lt, _re_result_elem(at))
        return 'MojoList *', lt
    lst = gen._call_expr('MojoList *', 'mojo_list_new', [])
    # The subject decides the kind of the result: the first argument of
    # findall/split/finditer, the second of sub (repl, string, count).
    subj_idx = 1 if method == 'sub' else 0
    subj_t = 'int64_t'
    for i, a in enumerate(node.args):
        at, av = gen.lower_expr(a)
        if i == subj_idx:
            subj_t = at
        w = _re_word_of(gen, at, av)
        gen._void_call('mojo_list_append_int', [('MojoList *', lst), ('int64_t', w)])
    for _kn, _kv in (getattr(node, 'kwargs', None) or []):
        gen.lower_expr(_kv)
    kw = gen._new_val('MojoDict *', gen._container_null('MojoDict'))
    r = gen._call_expr('int64_t', 'mojo_re_call',
                       [('int64_t', gen._to_int64('int64_t', recv)),
                        ('char *', gen._intern_string(_as_str(method))),
                        ('MojoList *', lst), ('MojoDict *', kw)])
    # The result kinds the methods have, so a consumer (a list of groups, a print)
    # reads them as what they are rather than as an unknown word. A group's kind
    # is the SUBJECT's, known only at run time (a str or a bytes), so it is a
    # pointer word the runtime kinds, like DirEntry.name's.
    if method == 'group':
        gen._word_mark_dyn(r)
        return 'int64_t', r
    if method == 'sub':
        if gimple_ctypes.TypeLattice.is_bytes(subj_t):
            return 'MojoBytes *', gen._coerce_to_type('int64_t', 'MojoBytes *', r)
        # A runtime-kinded subject (unknown static type) produces a result whose
        # kind is only known at run time: a word, not a fixed char *.
        if gimple_ctypes.TypeLattice.is_word(subj_t):
            gen._word_mark_dyn(r)
            return 'int64_t', r
        return 'char *', gen._coerce_to_type('int64_t', 'char *', r)
    if method in ('groups', 'findall', 'split', 'finditer'):
        lt = gen._coerce_to_type('int64_t', 'MojoList *', r)
        # A group's kind is the match's (not known statically): a str element.
        # A finditer element is a match object: a dynamic word.
        if method == 'finditer':
            _elem_put(gen, lt, 'int64_t')
        else:
            _elem_put(gen, lt, 'char *' if method == 'groups' else _re_result_elem(subj_t))
        return 'MojoList *', lt
    if method == 'span':
        lt = gen._coerce_to_type('int64_t', 'MojoList *', r)
        _elem_put(gen, lt, 'int64_t')
        return 'MojoList *', lt
    gen._word_mark_dyn(r)
    return 'int64_t', r


def _lower_re_module_call(gen, node: gimple_ctypes.CallExpr, method):
    """`re.compile(p, flags)` / `re.match|search|fullmatch(p, s, flags)` /
    `re.findall(p, s)` with a pattern known only at run time: a compiled pattern
    handle, or the match."""
    args = node.args
    # `split`'s third positional argument is maxsplit; its flags come after.
    flags_at = 1 if method == 'compile' else (3 if method == 'split' else 2)
    flags_expr = args[flags_at] if len(args) > flags_at else None
    # Lower pattern once, saving value and type
    if args:
        pat_t, pat_v = gen.lower_expr(args[0])
    else:
        pat_t, pat_v = 'char *', '0'
    pat_word = gen._to_int64(pat_t, pat_v)
    if flags_expr is not None:
        fl = _re_word_arg(gen, flags_expr)
    else:
        fl = gen._new_val('int64_t', '0')
    # Select bytes vs str compile based on argument static type
    if gimple_ctypes.TypeLattice.is_bytes(pat_t):
        h = gen._call_expr('int64_t', 'mojo_re_compile_bytes',
                           [('MojoBytes *', pat_v), ('int64_t', fl)])
    else:
        pat_s = _text_arg(gen, 'int64_t', pat_word)
        h = gen._call_expr('int64_t', 'mojo_re_compile', [('char *', pat_s), ('int64_t', fl)])
    gen._word_mark_dyn(h)
    if method == 'compile':
        return 'int64_t', h
    if len(args) < 2:
        return 'int64_t', h
    sw_t, sw_v = gen.lower_expr(args[1])
    sw_word = gen._to_int64(sw_t, sw_v)
    if method in ('findall', 'finditer', 'split'):
        # All return a LIST computed by the runtime: findall's elements are the
        # matched texts, finditer's are match objects (words) -- the same shape
        # the dynamic-receiver path builds. finditer must be a list too, or a
        # `for m in re.finditer(...)` loop iterates over a non-list word and runs
        # zero times (the silent miscompile this lowering exists to prevent).
        lst = gen._call_expr('MojoList *', 'mojo_list_new', [])
        gen._void_call('mojo_list_append_int', [('MojoList *', lst), ('int64_t', sw_word)])
        if method == 'split' and len(args) > 2:
            ms = _re_word_arg(gen, args[2])
            gen._void_call('mojo_list_append_int', [('MojoList *', lst), ('int64_t', ms)])
        kw = gen._new_val('MojoDict *', gen._container_null('MojoDict'))
        r = gen._call_expr('int64_t', 'mojo_re_call',
                           [('int64_t', h), ('char *', gen._intern_string(method)),
                            ('MojoList *', lst), ('MojoDict *', kw)])
    else:
        mode = {'match': 0, 'search': 1, 'fullmatch': 2}[method]  # finditer returned above
        zero = gen._new_val('int64_t', '0')
        neg1 = gen._new_val('int64_t', '-1')
        md = gen._new_val('int64_t', str(mode))
        if gimple_ctypes.TypeLattice.is_bytes(sw_t):
            r = gen._call_expr('int64_t', 'mojo_re_exec_bytes',
                               [('int64_t', h), ('MojoBytes *', sw_v),
                                ('int64_t', zero), ('int64_t', neg1), ('int64_t', md)])
        else:
            s_s = _text_arg(gen, 'int64_t', sw_word)
            r = gen._call_expr('int64_t', 'mojo_re_exec',
                               [('int64_t', h), ('char *', s_s), ('int64_t', zero),
                                ('int64_t', neg1), ('int64_t', md)])
    if method in ('findall', 'split'):
        lt = gen._coerce_to_type('int64_t', 'MojoList *', r)
        _elem_put(gen, lt, 'char *')
        return 'MojoList *', lt
    if method == 'finditer':
        lt = gen._coerce_to_type('int64_t', 'MojoList *', r)
        _elem_put(gen, lt, 'int64_t')   # match objects: dynamic words, as re.match's result is
        return 'MojoList *', lt
    gen._word_mark_dyn(r)
    return 'int64_t', r


_FRAME_VALUED_MEMBERS = frozenset(('f_back', 'tb_frame', 'gi_frame', 'cr_frame', 'ag_frame'))


def _is_frame_expr(gen, node) -> bool:
    """Is this expression statically a Python-level frame word? A frame is an int64 word, so
    `x.clear()` cannot be told from `list.clear()` by type; the evidence is where the value came
    from: `sys._getframe(...)`, a frame-valued attribute (`f_back`, `tb_frame`, `gi_frame`), or a
    name bound to one of those (`_frame_vars`, filled by `_gen_stmt_AssignStmt`). Only consulted in
    a compile where some module uses frames."""
    if len(gen._frames_mods) == 0:
        return False
    if isinstance(node, gimple_ctypes.IdentExpr):
        return _as_str(node.name) in gen._frame_vars
    if isinstance(node, gimple_ctypes.MemberExpr):
        return _as_str(node.member) in _FRAME_VALUED_MEMBERS
    if isinstance(node, gimple_ctypes.CallExpr):
        f = node.func
        return (isinstance(f, gimple_ctypes.MemberExpr) and _as_str(f.member) == '_getframe'
                and isinstance(f.obj, gimple_ctypes.IdentExpr) and _as_str(f.obj.name) == 'sys')
    return False


def _lower_sys_exit(gen, node) -> tuple:
    """`sys.exit([status])`: raise SystemExit so try/except/finally run.

    No argument and None mean exit code 0, a number is the code, anything else
    is a message (uncaught: printed to stderr, exit 1) -- matching CPython. The
    exception is raised (not a process exit) so `except SystemExit` catches it
    and `finally` blocks run; an uncaught SystemExit is turned into the right
    process exit by mojo_raise's uncaught-exception path."""
    from mojo.backend_gimple.emit_calls import _build_exc_text
    exc_tid = f"{gen._exc_type_id('SystemExit')}"
    if not node.args or gen._is_none_literal(node.args[0]):
        # No-arg / None: code is None, str(e) is '', uncaught exits 0.
        gen._rt_void('mojo_exc_set_empty', [exc_tid])
        gen._void_call('mojo_exc_value_set', [('int64_t', gen._new_val('int64_t', '(int64_t)0'))])
        gen._rt_void('mojo_raise', [])
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0')

    at, av = gen.lower_expr(node.args[0])
    if gimple_ctypes.TypeLattice.is_int_word_or_bool(at):
        # `sys.exit(main())`: a None box reads as 0.
        word = gen._call_expr('int64_t', 'mojo_box_int',
                              [('int64_t', gen._to_int64(at, av))])
        code = gen._cast('int', word)
        msg_v = gen._stringify_value(at, av, node.args[0])
        exc_text = _build_exc_text(gen, 'SystemExit', msg_v)
        gen._rt_void('mojo_exc_type_set', [exc_tid])
        gen._rt_void('mojo_exc_obj_set', [exc_text])
        gen._rt_void('mojo_exc_msg_set', [exc_text])
        gen._void_call('mojo_exc_value_set', [('int64_t', gen._cast('int64_t', code))])
    else:
        # String/other code: uncaught prints the message to stderr and exits 1.
        msg_v = gen._stringify_value(at, av, node.args[0])
        exc_text = _build_exc_text(gen, 'SystemExit', msg_v)
        gen._rt_void('mojo_exc_type_set', [exc_tid])
        gen._rt_void('mojo_exc_obj_set', [exc_text])
        gen._rt_void('mojo_exc_msg_set', [exc_text])
        # no exc_value: the uncaught handler treats this as a string code.
    gen._rt_void('mojo_raise', [])
    return 'int64_t', gen._new_val('int64_t', '(int64_t)0')


# The bit accessors of a float scalar (`SIMD[Float32, 1]` / `Float64`). Their
# stdlib signatures return an INTEGER, so the result is the integer word of the
# IEEE-754 pattern, not the receiver's own value (see the generic scalar-method
# stub, which answers the receiver unchanged).
_FLOAT_BIT_ACCESSORS = frozenset({'to_bits', '_to_bits_signed'})


def _lower_float_bit_accessor(gen, ov_local, ot, method):
    """`x.to_bits()` / `x._to_bits_signed()` on a `float` or `double` scalar.

    Returns the bit pattern as an `int64_t` word, through the runtime's bit
    reinterpretations (`mojo_float_to_bits` / `mojo_double_to_bits`), so the
    result is an integer and `(x.to_bits() & mask).eq(...)` is an integer
    expression. For a 32-bit float `_to_bits_signed` is the SIGNED reading of
    the 32-bit pattern (sign-extended); `to_bits` is the unsigned one
    (zero-extended). A double's 64-bit pattern is the same word either way.

    The narrow scalars (`__fp16` = Float16, `__bf16` = BFloat16) are the same
    shape at 16 bits: `_to_bits_signed` sign-extends from the 16-bit pattern."""
    if gimple_ctypes.TypeLattice.is_double(ot):
        bits = f'mojo_double_to_bits ({ov_local})'
    elif gimple_ctypes.TypeLattice.is_fp16(ot):
        bits = f'mojo_half_to_bits ({ov_local})'
        if method == '_to_bits_signed':
            bits = f'(int64_t)(int16_t)({bits})'
    elif gimple_ctypes.TypeLattice.is_bf16(ot):
        bits = f'mojo_bfloat16_to_bits ({ov_local})'
        if method == '_to_bits_signed':
            bits = f'(int64_t)(int16_t)({bits})'
    else:
        bits = f'mojo_float_to_bits ({ov_local})'
        if method == '_to_bits_signed':
            bits = f'(int64_t)(int32_t)({bits})'
    t = gen._new_temp('int64_t')
    build.assign(gen, f'{t}', f'(int64_t)({bits})')
    return 'int64_t', t


# `int.bit_count()` (Python 3.10+ / 3.8 `int.bit_length` sibling): the popcount
# of the receiver's magnitude. CPython defines it on the SIGN-MAGNITUDE value
# (`(-5).bit_count() == (5).bit_count() == 2`, `(-1).bit_count() == 1`), so a
# negative receiver is taken absolute first — in the receiver's own width, so
# `Int8(-128).bit_count() == 1`, not the 64-bit two's-complement reading.
# Width/signedness per scalar-int C spelling; `char` is deliberately absent
# (its signedness is the platform's, and no Python-level receiver carries it).
_INT_TYPE_INFO = {
    'int8_t': (8, True), 'uint8_t': (8, False),
    'int16_t': (16, True), 'uint16_t': (16, False),
    'int32_t': (32, True), 'uint32_t': (32, False),
    'int': (32, True), 'unsigned int': (32, False),
    'int64_t': (64, True), 'uint64_t': (64, False),
    '_Bool': (8, False),
}


def _lower_int_bit_accessor(gen, ov_local, ot):
    """`x.bit_count()` on an integer scalar receiver.

    Returns the popcount of |x| (CPython semantics: `bit_count` counts the
    1-bits of the absolute value) as an `int64_t` word (the count is <= 64,
    so it always fits), via `__builtin_popcountll` on the unsigned lane.
    The absolute value is the branchless two's-complement trick in the
    64-bit lane — `(u ^ s) - s` with `s` the arithmetic sign extension
    (0 or -1) — which needs no branch and cannot overflow (unsigned wrap),
    then masked back to the receiver's width for narrow signed types, whose
    cast to the 64-bit lane sign-extends."""
    width, signed = _INT_TYPE_INFO[_elem_name(ot)]
    u = gen._new_temp('unsigned long long')
    gen._cast_into(u, 'unsigned long long', ov_local)
    if signed:
        ov64 = gen._new_temp('int64_t')
        gen._cast_into(ov64, 'int64_t', ov_local)
        sgn = gen._new_temp('int64_t')
        gen._binop_into(f'{sgn}', f'{ov64}', '>>', f'{width - 1}')
        sgnu = gen._new_temp('unsigned long long')
        gen._cast_into(sgnu, 'unsigned long long', sgn)
        xored = gen._new_temp('unsigned long long')
        gen._binop_into(f'{xored}', f'{u}', '^', f'{sgnu}')
        absu = gen._new_temp('unsigned long long')
        gen._binop_into(f'{absu}', f'{xored}', '-', f'{sgnu}')
        u = absu
        if width < 64:
            mask = (1 << width) - 1
            masked = gen._new_temp('unsigned long long')
            gen._binop_into(f'{masked}', f'{u}', '&', f'{mask}ULL')
            u = masked
    t = gen._new_temp('int64_t')
    build.assign(gen, f'{t}', f'(int64_t)__builtin_popcountll({u})')
    return 'int64_t', t


def _lmc_scalar_receiver(gen, node: gimple_ctypes.CallExpr, func, method: str, ot: str, ov) -> tuple[str, str]:
    """A method on a scalar receiver (int, float, bool).

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    # Load the object into a properly-typed local (GIMPLE: no compound exprs).
    if ot != _elem_name(gen.var_types.get(ov, ot)):
        ov_local = gen._cast(ot, f"{ov}")
    else:
        ov_local = gen._ensure_local(ot, ov)
    # `self.<f>.m()` where `<f>` is a constructor slot that received two or
    # more different struct pointers (`_poly_slot_cands`, module_gen.py): the
    # word holds one of those structs, so the call dispatches on its runtime
    # tag through the generated `_mojo_poly_<m>_*` switch instead of the
    # scalar no-op stub below, which answered the receiver's own bits.
    # Zero-argument, `int64_t`-returning methods only (`poly_dispatch_plan`);
    # a candidate set that disagrees on arity or return type is refused here,
    # at the call, rather than stubbed.
    _pm_recv = node.func.obj if isinstance(node.func, gimple_ctypes.MemberExpr) else None
    if (gimple_ctypes.TypeLattice.is_int_word(ot)
            and isinstance(_pm_recv, gimple_ctypes.MemberExpr)
            and isinstance(_pm_recv.obj, gimple_ctypes.IdentExpr)
            and _pm_recv.obj.name == 'self'
            and getattr(gen, '_current_struct_name', None)):
        _pm_slot = f"{gen._current_struct_name}::{_pm_recv.member}"
        _pm_plan = poly_dispatch_plan(gen)
        _pm_refused = _pm_plan['refused'].get(_pm_slot, {}).get(method)
        if _pm_refused:
            raise RuntimeError(_pm_refused)
        _pm_name = _pm_plan['slots'].get(_pm_slot, {}).get(method)
        if _pm_name and not node.args and not node.kwargs:
            _pm_t = gen._call_expr('int64_t', _pm_name, [('int64_t', gen._to_int64(ot, ov_local))])
            return 'int64_t', _pm_t
    # A call on a MODULE MARKER — `argparse.ArgumentParser(...)` and every
    # `.method()` after it — is not a scalar operation at all, and the
    # generic passthrough at the bottom of this block (which returns the
    # receiver unchanged) is the wrong answer for every one of them: the
    # program computes with a value that is not the object it named, and
    # nothing says so until an unrelated attribute read dies naming an
    # attribute of a class the program never built. Raise at the CALL
    # instead, which is where it becomes true, and which is catchable so a
    # program that genuinely probes for the capability can still say so.
    #
    # Above the comparison/arithmetic arms deliberately: none of them means
    # anything on a marker either, and `argparse.__doc__ == x` should say
    # the module is missing rather than answer about the integer 0.
    _marker_mod = _uncompiled_module_marker(gen, node)
    # `_thread.RLock()` / `Lock()` / `allocate_lock()` (and their
    # `threading` spellings): the runtime is single-threaded, so a lock is
    # an uncontended registered handle whose `acquire`/`release`/`locked`/
    # `with` methods are real calls (see `mojo_lock_new`). Lib/_py_warnings.py
    # does `_lock = _thread.RLock()` at module scope, which without this
    # raise-and-abort kept every dylib-linked binary from loading.
    if (_marker_mod in ('_thread', 'threading')
            and method in ('RLock', 'Lock', 'allocate_lock')
            and not node.args and not node.kwargs):
        return 'int64_t', gen._call_expr('int64_t', 'mojo_lock_new', [])
    # `_contextvars.ContextVar(name[, default])`: one live value (see
    # `mojo_contextvar_new`; the name is kept for repr/debugging).
    if (_marker_mod == '_contextvars' and method == 'ContextVar'
            and node.args and not node.kwargs):
        _cv_t, _cv_v = gen.lower_expr(node.args[0])
        return 'int64_t', gen._call_expr(
            'int64_t', 'mojo_contextvar_new',
            [('char *', gen._coerce_to_type(_cv_t, 'char *', _cv_v))])
    if (_marker_mod == 'sys' and method == 'exit'
            and len(node.args) <= 1 and not node.kwargs):
        return _lower_sys_exit(gen, node)
    _libm_mod = _marker_mod
    # Also handle std.math calls
    if not _libm_mod and isinstance(getattr(node,'func',None), gimple_ctypes.MemberExpr):
        try:
            _obj = node.func.obj
            if isinstance(_obj, gimple_ctypes.IdentExpr):
                _mn = _as_str(_obj.name)
                if _mn in ('std.math', 'math') or _mn.endswith('.math'):
                    _libm_mod = 'math'
        except Exception:
            pass
    if _libm_mod:
        _lc = module_member_libc(_libm_mod, method)
        if _lc is not None and len(_lc[2]) == len(node.args):
            # A libm symbol behind a module marker: lower it as the libc
            # call it always was. `os.environ` / `os.path.isdir` /
            # `os.unlink` already work for the same reason — ast_rewriter
            # handles those, and this is the shape for the members it has
            # no rule for. See `_MODULE_MEMBER_LIBC` for what is in the
            # table and, more usefully, for what is NOT and why.
            _sym, _ret, _params, _trunc = _lc
            _largs = []
            for _pi, _pa in enumerate(node.args):
                _at, _av = gen.lower_expr(_pa)
                # A boxed word (a no-default `d.get(k)` on a double domain)
                # handed to a libm `double` parameter: unbox its value, not
                # its address.
                if gimple_ctypes.TypeLattice.is_double(_params[_pi]) \
                        and gimple_ctypes.TypeLattice.is_word(_at) \
                        and gen._word_may_be_box(_av):
                    _av = gen._rt_call('double', 'mojo_box_double', [_av])
                    _at = 'double'
                _largs.append((_params[_pi],
                               gen._coerce_to_type(_at, _params[_pi], _av)))
            # `_emit_call` writes into a result NAME (it does not return
            # the value), so the temp is made here and coerced after —
            # never a cast applied inline to the call's own operand, which
            # `-fgimple` refuses as "invalid operand in unary operation".
            _raw = gen._new_temp(_ret)
            gen._emit_call(_ret, _raw, _sym, _largs)
            if _trunc:
                return 'int64_t', gen._coerce_to_type(_ret, 'int64_t', _raw)
            return _ret, _raw
        # Lower the arguments ONCE (the raise path below previously dropped
        # kwargs unlowered): the tagged-allocation attempt and the raise
        # both consume these temps.
        _widened = []
        for _ea in node.args:
            _at, _av = gen.lower_expr(_ea)
            _widened.append(word_argument(gen, _at, _av, is_float_call(gen, node)))
        _kwds = getattr(node, 'kwargs', None) or []
        _kwv = (gen._pack_kwargs_dict({kn: gen.lower_expr(kv) for kn, kv in _kwds})
                if _kwds else None)
        # A CAPITALIZED member is a class construction (`argparse.ArgumentParser(...)`):
        # allocate the home TU's tagged struct by tag (alloc-by-tag registry)
        # and run its `__init__` through the cross-unit dispatcher, instead
        # of the module-not-compiled raise below. Unregistered tags (no home
        # allocation registered) keep the raise exactly as before.
        # `itertools.islice(iterable, stop)` / `(iterable, start, stop)`:
        # itertools has no TU in the dylib (it is a CPython builtin
        # module), so the call fell to the unavailable-callable stub
        # (`NotImplementedError: itertools.islice`, a20n467:
        # summarize_stats' pair-count table over
        # `islice(sorted(...), 100)`). The word-slice runtime entry is
        # exactly islice's contract for the shapes this receiver can
        # hold (a list answers its slice; an iterable word is consumed
        # through the same iterator protocol `x[a:b]` already uses).
        # Keyword `stop=`/`start=` spellings keep the previous raise.
        if _marker_mod == 'itertools' and method == 'islice' \
                and not _kwds and len(_widened) in (2, 3):
            if len(_widened) == 2:
                _is_raw = gen._call_expr(
                    'int64_t', 'mojo_word_slice_step',
                    [('int64_t', gen._cast('int64_t', _widened[0])),
                     ('int', '0'), ('int64_t', '0'),
                     ('int', '1'), ('int64_t', _widened[1]), ('int64_t', '1')])
            else:
                _is_raw = gen._call_expr(
                    'int64_t', 'mojo_word_slice_step',
                    [('int64_t', gen._cast('int64_t', _widened[0])),
                     ('int', '1'),
                     ('int64_t', _widened[1]), ('int', '1'),
                     ('int64_t', _widened[2]), ('int64_t', '1')])
            return 'MojoList *', gen._cast('MojoList *', _is_raw)
        # `collections.defaultdict(factory)` has NO home TU in the dylib
        # (the Mojo stdlib collections port defines no such class), so
        # the alloc-by-tag attempt below could only raise — build it
        # from the runtime's plain-dict-plus-factory backing instead
        # (a20n467: summarize_stats' `collections.defaultdict(list)`).
        if _marker_mod == 'collections' and method == 'defaultdict':
            _fac = _widened[0] if _widened else '0'
            _dd_res = gen._call_expr('int64_t', 'mojo_defaultdict_new',
                                     [('int64_t', _fac)])
            return 'int64_t', _dd_res
        if method[:1].isupper() and len(_widened) <= 8:
            _tag = str(gimple_exprtypes._struct_type_id(method))
            _res = gen._new_temp('int64_t')
            _bb_dc = gen._new_bb()
            _bb_alloc = gen._new_bb()
            _bb_done = gen._new_bb()
            # A dataclass has no emitted `__init__`: its home TU registers a
            # tag builder that allocates through `_init_<S>`/`_alloc_<S>` and
            # runs the same field/default/post-init construction a local
            # `D(...)` call does. Consult it before the `__init__` lookup;
            # ordinary classes have no builder and keep the old path.
            _dc_has = gen._call_expr(
                'int', 'mojo_dc_construct_registered', [('int64_t', _tag)])
            _dc_nz = gen._new_temp('_Bool')
            gen._binop_into(_dc_nz, _dc_has, '!=', '0')
            gen._cond_goto(_dc_nz, _bb_dc, _bb_alloc)
            gen._emit_label(_bb_dc)
            _dc_pairs = [('int64_t', _tag), ('int64_t', str(len(_widened)))]
            for _w in _widened:
                _dc_pairs.append(('int64_t', _w))
            for _pi in range(8 - len(_widened)):
                _dc_pairs.append(('int64_t', '0'))
            if _kwv is not None:
                _dc_pairs.append(('void *', gen._cast('void *', f"{_kwv}")))
            else:
                _dc_pairs.append(('void *', '0'))
            _dc_obj = gen._call_expr(
                'int64_t', 'mojo_dc_construct_words', _dc_pairs)
            build.assign(gen, f'{_res}', f'{_dc_obj}')
            gen._goto(_bb_done)
            gen._emit_label(_bb_alloc)
            _alloc_v = gen._call_expr(
                'int64_t', 'mojo_struct_alloc_by_tag',
                [('int64_t', _tag)])
            _bb_ok = gen._new_bb()
            _bb_raise = gen._new_bb()
            _nz = gen._new_temp('_Bool')
            gen._binop_into(_nz, _alloc_v, '!=', '0')
            gen._cond_goto(_nz, _bb_ok, _bb_raise)
            gen._emit_label(_bb_ok)
            _init_name = gen._new_val('char *', gen._intern_string('__init__'))
            _bound = gen._call_expr('int64_t', 'mojo_getattr_default',
                                    [('void *', gen._cast('void *', f"{_alloc_v}")),
                                     ('char *', _init_name), ('int64_t', '0')])
            _has = gen._new_temp('_Bool')
            gen._binop_into(_has, _bound, '!=', '0')
            _bb_call = gen._new_bb()
            gen._cond_goto(_has, _bb_call, _bb_raise)
            gen._emit_label(_bb_call)
            if _kwv is not None:
                gen._call_expr('int64_t', f'mojo_maybe_bound_call_kw_{len(_widened)}',
                               [('void *', gen._cast('void *', f"{_bound}")),
                                ('void *', gen._cast('void *', f"{_kwv}"))]
                               + [('int64_t', _w) for _w in _widened])
            else:
                gen._call_expr('int64_t', f'mojo_maybe_bound_call_{len(_widened)}',
                               [('void *', gen._cast('void *', f"{_bound}"))]
                               + [('int64_t', _w) for _w in _widened])
            build.assign(gen, f'{_res}', f'{_alloc_v}')
            gen._goto(_bb_done)
            gen._emit_label(_bb_raise)
            gen._emit_call(
                'void', '', 'mojo_module_not_compiled',
                [('char *', gen._intern_string(_as_str(_marker_mod))),
                 ('char *', gen._intern_string(_as_str(method)))])
            _st_t, _st_v = gen._stub_result(ot, ov_local,
                                            f'{_marker_mod}.{method}() — raises: module '
                                            f'not compiled')
            gen._copy(_res, _st_v)
            gen._emit_label(_bb_done)
            return 'int64_t', _res
        # A qualified access `mod.name` where `mod` resolves to a local
        # `.mojo` module that does NOT declare `name` is a hard compile
        # error (modular's import_qualified_member_no_leak.mojo), not a
        # runtime "module not compiled" stub. Only a resolvable Mojo
        # module is checked — a Python module (`os`, `argparse`, ...) or
        # an external package keeps the existing stub behaviour.
        _mm_path = None
        try:
            _mm_path = gen._submodule_source_path(_marker_mod)
        except Exception:
            _mm_path = None
        if (_marker_mod and _marker_mod.strip('.')
                and _mm_path and _mm_path.endswith('.mojo')
                and not _mojo_declares(_mm_path, method)):
            _mln = getattr(node, 'line', 0) or 0
            _mlc = getattr(node, 'col', 0) or 0
            _mfn = getattr(gen, '_current_filename', '') or ''
            _mat = f'{_mfn}:{_mln}:{_mlc}: ' if _mfn else f'{_mln}:{_mlc}: '
            raise RuntimeError(
                f"{_mat}error: module '{_marker_mod.lstrip('.')}' has no declaration '{method}'")
        gen._emit_call(
            'void', '', 'mojo_module_not_compiled',
            [('char *', gen._intern_string(_as_str(_marker_mod))),
             ('char *', gen._intern_string(_as_str(method)))])
        # `mojo_module_not_compiled` longjmps and never returns, so this
        # value is dead on every path that reaches it; it exists only so
        # the surrounding expression still typechecks, exactly as the
        # other never-taken raise sites in this file return a zero of the
        # shape their caller wanted.
        return gen._stub_result(ot, ov_local,
                                f'{_marker_mod}.{method}() — raises: module '
                                f'not compiled')
    if gimple_ctypes.TypeLattice.is_int_word(ot) and method in _RE_DYN_METHODS:
        return _lower_re_dynamic_call(gen, node, ov_local, method)
    if ((gimple_ctypes.TypeLattice.is_double(ot) or gimple_ctypes.TypeLattice.is_c_float(ot)
         or gimple_ctypes.TypeLattice.is_narrow_float(ot)) and not node.args
            and method in _FLOAT_BIT_ACCESSORS):
        return _lower_float_bit_accessor(gen, ov_local, ot, method)
    # `x.bit_count()` on a PROVEN integer scalar (a typed Int64/UInt64/Int8...
    # local or parameter): popcount of the magnitude (see
    # `_lower_int_bit_accessor`). On a WORD-typed (`int64_t`/`int`) receiver a
    # dyn-word — whose kind only the runtime knows — keeps the getattr
    # fallback, so a struct instance that defines its own `bit_count` still
    # dispatches to it; a non-word scalar receiver (`uint64_t` &c.) needs no
    # such guard, since its C type already proves the value is that integer.
    if (method == 'bit_count' and not node.args
            and not getattr(node, 'kwargs', None)
            and _elem_name(ot) in _INT_TYPE_INFO
            and (not gimple_ctypes.TypeLattice.is_int_word(ot)
                 or not (isinstance(func, gimple_ctypes.MemberExpr)
                         and gen._is_dyn_word(func.obj, ov)))):
        return _lower_int_bit_accessor(gen, ov_local, ot)
    if node.args:
        at, av = gen.lower_expr(node.args[0])
        # Coerce argument to the same type; GIMPLE requires separate cast stmt.
        # Route through _coerce_to_type (not a raw C cast) since av may be a
        # pointer (e.g. os.path.isdir(char *) stubbed to this int branch) —
        # a direct (int)ptr cast is a -Wpointer-to-int-cast size mismatch.
        if at != ot:
            av_local = gen._coerce_to_type(at, ot, av)
        else:
            av_local = gen._ensure_local(at, av)
    else:
        av_local = ov_local
    _CMP_OPS = {
        'eq': '==', 'ne': '!=', '__ne__': '!=',
        'lt': '<',  '__lt__': '<',
        'le': '<=', '__le__': '<=',
        'gt': '>',  '__gt__': '>',
        'ge': '>=', '__ge__': '>=',
    }
    if method in _CMP_OPS:
        t = gen._new_temp('_Bool')
        op = _CMP_OPS[method]
        gen._binop_into(f"{t}", f"{ov_local}", f"{op}", f"{av_local}")
        return '_Bool', t
    if method in ('cast', '__cast__', '__int__', '__index__', 'value', 'cast_value'):
        t = gen._new_temp(ot); gen._copy(f"{t}", f"{ov_local}"); return ot, t
    if method == 'select' and len(node.args) >= 2:
        # Bool.select(true_val, false_val) — ternary. GIMPLE COND_EXPR
        # requires both branches and the result to share one type, so
        # unify them (e.g. a double and an int64_t branch → double).
        tt, tv = gen.lower_expr(node.args[0])
        ft, fv = gen.lower_expr(node.args[1])
        res_type = gimple_ctypes.TypeLattice.join(tt, ft)
        tv_local = gen._ensure_local(tt, tv)
        if tt != res_type:
            tmp = gen._new_temp(res_type)
            gen._safe_coerce_emit(tt, res_type, tv_local, tmp)
            tv_local = tmp
        fv_local = gen._ensure_local(ft, fv)
        if ft != res_type:
            tmp = gen._new_temp(res_type)
            gen._safe_coerce_emit(ft, res_type, fv_local, tmp)
            fv_local = tmp
        t = gen._new_val(res_type, f"{ov_local} ? {tv_local} : {fv_local}")
        return res_type, t
    # `x.unsafe_take()` — the Optional's CONSUMING read (real fire:
    # `Optional.unsafe_take` takes the value out and leaves the
    # Optional `None`). The single construction path that needs it is
    # `_PeekableIterator.__next__` (std/iter/__init__.mojo):
    # `if self._next: return self._next.unsafe_take()` — without the
    # consume, the cached word is never cleared, `next()` returns the
    # FIRST element forever, the iterator never exhausts, and every
    # `with assert_raises(): next(iter)` expects a StopIteration that
    # never comes (measured on test/iter/test_peek: 4 identical
    # `wrap_next: _next=1` returns on a 3-element list). In this
    # runtime's word model `None == 0`, so the consume is read-then-
    # zero-store. Only the one receiver shape with a writable lvalue
    # in hand is lowered — a single field on a plain struct-pointer
    # local/param (`self._next`); any other receiver falls through to
    # the echo stub below, unchanged.
    if (method == 'unsafe_take'
            and not node.args
            and not getattr(node, 'kwargs', None)
            and isinstance(func.obj, gimple_ctypes.MemberExpr)
            and isinstance(func.obj.obj, gimple_ctypes.IdentExpr)):
        _ut_base = func.obj.obj.name
        _ut_field = _as_str(func.obj.member)
        _ut_var = gen._c_names.get(_ut_base, _ut_base)
        if re.match(r'^[A-Za-z_]\w*$', _as_str(_ut_var)):
            _ut_lv = f'{_ut_var}->{gimple_ctypes._c_id(_ut_field)}'
            t = gen._new_temp(ot)
            gen._copy(f"{t}", _ut_lv)
            # GIMPLE wants the zero in a register first (a bare `0` is
            # "non-trivial conversion in 'integer_cst'" and an inline
            # cast store is "non-register as LHS of unary operation" —
            # the same two-step temp pattern the loop emitters use).
            z = gen._new_temp(ot)
            build.assign(gen, f'{z}', f'({ot})0')
            gen._copy(_ut_lv, z)
            # PART 6 (2026-10-22, family C): the consume clears the
            # field, so a TAGGED-Optional field's side-band must clear
            # with it — the plain-AssignStmt writer hook in
            # emit_stmts does not see this store (it is emitted here,
            # not from a `self._x = None` statement). Measured miss:
            # `_PeekableIterator.__next__`'s `bb_3` zeroed the word
            # without the tag, so the next `if self._next:` (tag
            # reader) re-served the stale cached value — test_peek's
            # `test_peekable_with_peeking` got word 0 where the
            # consume+refetch sequence expected a fresh element.
            # `ot` is the FIELD's value type here (the temp holds the
            # consumed word), so the struct name comes from the
            # RECEIVER's lowered type (the `self` IdentExpr — no
            # emission, just a name lookup).
            _ut_rtype, _ut_rval = gen.lower_expr(func.obj.obj)
            _ut_struct = gimple_exprtypes._struct_name_of(_ut_rtype)
            if (_ut_struct in gen._tagged_optional_fields
                    and _ut_field in gen._tagged_optional_fields[_ut_struct]):
                _zb = gen._new_val('_Bool', '0')
                build.assign(gen,
                             f'{_ut_var}->{gimple_ctypes._safe_field(_ut_field)}_is_some',
                             _zb)
            return ot, t
    # `.__bool__()` on an integer-scalar receiver — the boxed
    # PythonObject truthiness (2026-10-21 part 4, further,
    # test_python_object): the receiver is an int64 box whose word is
    # a number (truthy when non-zero), a char * (truthy only when
    # NON-EMPTY — the identity echo below would answer a non-NULL
    # pointer true, but Python's `bool("")` is False: measured,
    # test_boolean_operations' `assert_false(PythonObject("").
    # __bool__())` died on a heap word), or a container pointer
    # (truthy only when its length is non-zero). The runtime answers
    # from the box. Only the no-argument dunder on an integer-scalar
    # receiver — any other shape keeps the echo exactly as before.
    if (method == '__bool__' and gimple_ctypes.TypeLattice.is_int_word(ot)
            and not node.args and not getattr(node, 'kwargs', None)):
        # mojo_pyobject_truthy returns `int`; raw GIMPLE requires the
        # result in a same-type temp, and the box word materializes
        # first (a cast expression is not a valid call argument).
        # Measured 2026-10-21 part 4 integration: the int64_t-slot
        # shape broke std/collections/dict's `__bool__` under the
        # sweep's -fgimple gate.
        _boxv = gen._new_val('int64_t', ov_local)
        _tr = gen._call_expr('int', 'mojo_pyobject_truthy',
                             [('int64_t', _boxv)])
        return ot, gen._cast(ot, _tr)
    # `.__hash__()` on the same boxed receiver (part 4, further,
    # test_python_object): a registered container is unhashable —
    # real Python raises `TypeError: unhashable type: 'list'`
    # (measured: test_hash's `with assert_raises(contains="unhashable
    # type")`); a number hashes to itself (CPython's hash(n) == n);
    # a string/pointer box answers from the pointer so same-object
    # calls agree within a run while differing from any small int
    # hash (test_hash asserts 42's hash != "hello"'s, not values).
    # `.__hash__(hasher)` on a scalar (the stdlib's element hash inside a
    # LinkedList/List `__hash__`): fold the value into the hasher. The hasher
    # is the word `mojo_hasher_new` made; the stdlib's `mut hasher` is that
    # same word, so nothing needs to be returned. Returns no value (`None`).
    # The hasher word replicates Mojo's default `AHasher[0]` bit-for-bit
    # (runtime/fire_runtime.c), matching each scalar `__hash__`'s
    # `hasher._update_with_simd(self)`: one 64-bit lane, the value's bits
    # ZERO-extended from its own width (measured against tools/mojo:
    # Int8(-1) hashes as 255, not as a sign-extended -1). Truncating to the
    # receiver's width and zero-extending gives that canonical lane
    # whatever extension the word model stored. Float lanes go through the
    # runtime's bit folds (-0.0 hashes as 0.0, as SIMD.__hash__ does).
    # A String element arrives retagged `int64_t` (its `char *` word) --
    # `_resolve_member_expr_type` cannot name the field type -- so the
    # bytes arm keys on the receiver VARIABLE's declared type, the one
    # place the `char *` survives.
    if (method == '__hash__'
            and len(node.args) == 1 and not getattr(node, 'kwargs', None)):
        _hash_ut = {
            'int8_t': 'uint8_t', 'int16_t': 'uint16_t',
            'int32_t': 'uint32_t', 'int': 'uint32_t',
            'unsigned int': 'unsigned int', '_Bool': '_Bool',
            'uint8_t': 'uint8_t', 'uint16_t': 'uint16_t',
            'uint32_t': 'uint32_t', 'uint64_t': 'uint64_t',
            'int64_t': 'uint64_t',
        }.get(ot)
        _recv_vt = _as_str((getattr(gen, 'var_types', None) or {}).get(ov, ot))
        if (gimple_ctypes.TypeLattice.is_double(ot)
                or gimple_ctypes.TypeLattice.is_c_float(ot)
                or _hash_ut is not None
                or gimple_ctypes.TypeLattice.is_cstr(_recv_vt)):
            _ht, _hv = gen.lower_expr(node.args[0])
            # Concrete struct hasher (not the erased runtime-hasher int64_t
            # word): dispatch to the hasher's own update method instead of the
            # hardcoded AHasher runtime replication.  This is the minimal safe
            # step toward true Some[Hasher] monomorphization: when the hasher
            # argument is a concrete struct type (e.g. a user-defined hasher
            # passed as a concrete param), honour it.  The default/erased path
            # (hasher is the int64_t word from mojo_hasher_new / Some[Hasher]
            # erased to a word) keeps the runtime replication below.
            _hsn = (gimple_exprtypes._struct_name_of(_ht)
                    if isinstance(_ht, str)
                    and gimple_ctypes.TypeLattice.ends_in_star(_ht) else '')
            if _hsn and (_hsn in getattr(gen, 'struct_field_types', {})
                         or _hsn in getattr(gen, '_struct_method_names', {})):
                _ucsym = gen._struct_method_csym(_hsn, 'update', '')
                _uparams = (gen.func_param_types.get(_ucsym) or [])
                # A hasher with `_update_with_simd` is the trait's own shape:
                # scalars go there, through the runtime's dispatch below.
                _scsym = gen._struct_method_csym(_hsn, '_update_with_simd', '')
                if (_ucsym in gen.func_return_types
                        and _scsym not in gen.func_return_types
                        and len(_uparams) >= 2):
                    _uv_t = _as_str(_uparams[1])
                    # Only handle scalar-compatible update(value) shapes;
                    # real trait update(Span[UInt8]) / _update_with_simd(SIMD)
                    # need full monomorphization (see focus doc).
                    if (gimple_ctypes.TypeLattice.is_int_word_or_bool(_uv_t)
                            or gimple_ctypes.TypeLattice.is_double(_uv_t)
                            or gimple_ctypes.TypeLattice.is_c_float(_uv_t)
                            or gimple_ctypes.TypeLattice.is_cstr(_uv_t)):
                        if gimple_ctypes.TypeLattice.is_cstr(_recv_vt):
                            _uv = gen._cast(_uv_t, ov)
                        else:
                            _uv = gen._cast(_uv_t, ov_local)
                        gen._emit_call('void', '', _ucsym,
                                       [(_ht, _hv), (_uv_t, _uv)])
                        return 'int64_t', gen._new_val('int64_t', '0')
                # Concrete struct hasher but no scalar-compatible update:
                # fall through to runtime replication only as a last resort
                # would be wrong for custom hashers; report and keep the
                # runtime path so default/erased cases remain unchanged.
            _hw = gen._cast('int64_t', _hv)
            if gimple_ctypes.TypeLattice.is_double(ot):
                gen._emit_call('void', '', 'mojo_hasher_update_double',
                               [('int64_t', _hw), ('double', ov_local)])
            elif gimple_ctypes.TypeLattice.is_c_float(ot):
                gen._emit_call('void', '', 'mojo_hasher_update_float',
                               [('int64_t', _hw), ('float', ov_local)])
            elif gimple_ctypes.TypeLattice.is_cstr(_recv_vt):
                gen._emit_call('void', '', 'mojo_hasher_update_bytes',
                               [('int64_t', _hw), ('char *', ov)])
            else:
                _ut_v = gen._cast(_hash_ut, ov_local)
                _uv = gen._cast('uint64_t', _ut_v)
                gen._emit_call('void', '', 'mojo_hasher_update_int',
                               [('int64_t', _hw), ('int64_t', _uv)])
            return 'int64_t', gen._new_val('int64_t', '0')
    if (method == '__hash__' and gimple_ctypes.TypeLattice.is_int_word(ot)
            and not node.args and not getattr(node, 'kwargs', None)):
        # mojo_pyobject_hash returns `int64_t` — same raw-GIMPLE
        # same-type-target / plain-var-argument rules as `__bool__`.
        _boxv = gen._new_val('int64_t', ov_local)
        _hv = gen._call_expr('int64_t', 'mojo_pyobject_hash',
                             [('int64_t', _boxv)])
        return ot, gen._cast(ot, _hv)
    # PART 6 (2026-10-23, family S): the Codepoint word-model accessors
    # — in this char*/word model a Codepoint IS its ordinal word
    # (`Codepoint.ord("a")` reaches mojo_ord → the word 97, measured in
    # test_codepoint's green C), so the two accessors
    # test/collections/string/test_iterators pins are identities on the
    # word receiver: `iter.__next__().to_u32()` must answer 97 and
    # `s1_iter.next().value()` the ordinal. The pre-branch stub here
    # answered 0 to both — the latent value error those asserts would
    # have made live. Only the no-argument word-receiver accessors
    # change; every other scalar stub keeps its pre-branch behaviour.
    if method in ('to_u32', 'value') and gimple_ctypes.TypeLattice.is_int_word(ot) \
            and not node.args:
        return ot, ov_local
    # to_endian/from_endian for scalar types
    if method in ('to_endian', 'from_endian', 'from_bytes'):
        is_big = False
        for a in node.args:
            try:
                s = str(a)
                sl = s.lower()
                if 'big' in sl and 'little' not in sl:
                    is_big = True
                    continue
                if sl == '.big' or sl.endswith('.big'):
                    is_big = True
                    continue
                # Check AST
                try:
                    from fire_compiler import MemberExpr, IdentExpr
                    if isinstance(a, gimple_ctypes.MemberExpr) and getattr(a, 'member', '') == 'big':
                        is_big = True
                        continue
                    if isinstance(a, gimple_ctypes.IdentExpr):
                        name = getattr(a, 'name', '')
                        if name == 'big':
                            is_big = True
                            continue
                        # Try to resolve from type parameter bindings
                        try:
                            if hasattr(gen, '_type_param_values'):
                                for k, v in getattr(gen, '_type_param_values').items():
                                    if k == name or name in str(k):
                                        vs = str(v).lower()
                                        if 'big' in vs and 'little' not in vs:
                                            is_big = True
                                            break
                                if is_big:
                                    break
                        except Exception:
                            pass
                except Exception:
                    pass
            except Exception:
                pass
        if method == 'from_bytes' and node.args:
            # from_bytes takes bytes/byte sequence
            try:
                bytes_arg = node.args[-1]  # usually the last arg is the bytes
                bt, bv = gen.lower_expr(bytes_arg)
                # Try to read bytes from list
                # For simplicity, handle common cases
                if gimple_ctypes.TypeLattice.is_list(bt) or gimple_ctypes.TypeLattice.is_word(bt):
                    # Try to extract bytes
                    result = gen._new_temp(ot)
                    if (gimple_ctypes.TypeLattice.is_short(ot) or gimple_ctypes.TypeLattice.is_i16(ot) or gimple_ctypes.TypeLattice.is_u16(ot) or gimple_ctypes.TypeLattice.is_ushort(ot)):
                        if is_big:
                            # big endian: bytes[0]<<8 | bytes[1]
                            b0 = gen._new_temp('int64_t')
                            b1 = gen._new_temp('int64_t')
                            gen._rt_into(b0, 'mojo_list_get_int', [bv, '0'])
                            gen._rt_into(b1, 'mojo_list_get_int', [bv, '1'])
                            build.assign(gen, f'{result}', f'(({ot})(({b0} & 255LL) << 8)) | (({ot})({b1} & 255LL))')
                        else:
                            b0 = gen._new_temp('int64_t')
                            b1 = gen._new_temp('int64_t')
                            gen._rt_into(b0, 'mojo_list_get_int', [bv, '0'])
                            gen._rt_into(b1, 'mojo_list_get_int', [bv, '1'])
                            build.assign(gen, f'{result}', f'(({ot})({b0} & 255LL)) | (({ot})(({b1} & 255LL) << 8))')
                        return ot, result
                    elif (gimple_ctypes.TypeLattice.is_c_int(ot) or gimple_ctypes.TypeLattice.is_u32(ot) or gimple_ctypes.TypeLattice.is_unsigned_int(ot) or gimple_ctypes.TypeLattice.is_i32(ot)):
                        if is_big:
                            b0 = gen._new_temp('int64_t'); gen._rt_into(b0, 'mojo_list_get_int', [bv, '0'])
                            b1 = gen._new_temp('int64_t'); gen._rt_into(b1, 'mojo_list_get_int', [bv, '1'])
                            b2 = gen._new_temp('int64_t'); gen._rt_into(b2, 'mojo_list_get_int', [bv, '2'])
                            b3 = gen._new_temp('int64_t'); gen._rt_into(b3, 'mojo_list_get_int', [bv, '3'])
                            build.assign(gen, f'{result}', f'(({ot})(({b0}&255LL)<<24)) | (({ot})(({b1}&255LL)<<16)) | (({ot})(({b2}&255LL)<<8)) | (({ot})({b3}&255LL))')
                        else:
                            b0 = gen._new_temp('int64_t'); gen._rt_into(b0, 'mojo_list_get_int', [bv, '0'])
                            b1 = gen._new_temp('int64_t'); gen._rt_into(b1, 'mojo_list_get_int', [bv, '1'])
                            b2 = gen._new_temp('int64_t'); gen._rt_into(b2, 'mojo_list_get_int', [bv, '2'])
                            b3 = gen._new_temp('int64_t'); gen._rt_into(b3, 'mojo_list_get_int', [bv, '3'])
                            build.assign(gen, f'{result}', f'(({ot})({b0}&255LL)) | (({ot})(({b1}&255LL)<<8)) | (({ot})(({b2}&255LL)<<16)) | (({ot})(({b3}&255LL)<<24))')
                        return ot, result
            except Exception:
                pass
        result = ov_local
        if method in ('to_endian', 'from_endian') and is_big:
            if (gimple_ctypes.TypeLattice.is_short(ot) or gimple_ctypes.TypeLattice.is_i16(ot) or gimple_ctypes.TypeLattice.is_u16(ot) or gimple_ctypes.TypeLattice.is_ushort(ot)):
                try:
                    result = gen._new_val(ot, f'__builtin_bswap16((unsigned short){ov_local})')
                except Exception:
                    result = ov_local
            elif (gimple_ctypes.TypeLattice.is_c_int(ot) or gimple_ctypes.TypeLattice.is_u32(ot) or gimple_ctypes.TypeLattice.is_unsigned_int(ot) or gimple_ctypes.TypeLattice.is_i32(ot)):
                try:
                    result = gen._new_val(ot, f'__builtin_bswap32((unsigned int){ov_local})')
                except Exception:
                    result = ov_local
            elif (gimple_ctypes.TypeLattice.is_word(ot) or gimple_ctypes.TypeLattice.is_uword(ot)):
                try:
                    result = gen._new_val(ot, f'__builtin_bswap64((unsigned long long){ov_local})')
                except Exception:
                    result = ov_local
        return ot, result
    # as_bytes for scalar types - return byte array representation
    if method == 'as_bytes':
        # Don't apply scalar byte serialization to CStringSpan or other struct types
        # that have their own as_bytes method
        try:
            from fire_compiler import IdentExpr
            if isinstance(func.obj, gimple_ctypes.IdentExpr) and func.obj.name == 'unsafe_from_utf8':
                # Let it fall through to struct method dispatch
                pass
            else:
                raise Exception("check")
        except Exception:
            is_big = False
            for a in node.args:
                try:
                    s = str(a)
                    if 'big' in s.lower():
                        is_big = True
                        continue
                    try:
                        from fire_compiler import MemberExpr, IdentExpr
                        if isinstance(a, gimple_ctypes.MemberExpr) and getattr(a, 'member', '') == 'big':
                            is_big = True
                            continue
                        if isinstance(a, gimple_ctypes.IdentExpr) and getattr(a, 'name', '') == 'big':
                            is_big = True
                            continue
                    except Exception:
                        pass
                except Exception:
                    pass
            t = gen._new_temp('MojoList *')
            gen._rt_into(t, 'mojo_list_new', [])
            _ov_cast = gen._new_temp('unsigned long long')
            gen._cast_into(_ov_cast, 'unsigned long long', ov_local)
            if (gimple_ctypes.TypeLattice.is_short(ot) or gimple_ctypes.TypeLattice.is_i16(ot) or gimple_ctypes.TypeLattice.is_u16(ot) or gimple_ctypes.TypeLattice.is_ushort(ot)):
                if is_big:
                    for i in range(1, -1, -1):
                        b = gen._new_temp('int64_t')
                        _t_shift = gen._new_temp('unsigned long long')
                        _t_masked = gen._new_temp('unsigned long long')
                        gen._binop_into(_t_shift, _ov_cast, '>>', f"{i*8}")
                        gen._binop_into(_t_masked, _t_shift, '&', '255ULL')
                        gen._cast_into(f"{b}", 'int64_t', _t_masked)
                        gen._rt_void('mojo_list_append_int', [t, f"{b}"])
                else:
                    for i in range(2):
                        b = gen._new_temp('int64_t')
                        _t_shift = gen._new_temp('unsigned long long')
                        _t_masked = gen._new_temp('unsigned long long')
                        gen._binop_into(_t_shift, _ov_cast, '>>', f"{i*8}")
                        gen._binop_into(_t_masked, _t_shift, '&', '255ULL')
                        gen._cast_into(f"{b}", 'int64_t', _t_masked)
                        gen._rt_void('mojo_list_append_int', [t, f"{b}"])
            elif (gimple_ctypes.TypeLattice.is_c_int(ot) or gimple_ctypes.TypeLattice.is_u32(ot) or gimple_ctypes.TypeLattice.is_unsigned_int(ot) or gimple_ctypes.TypeLattice.is_i32(ot)):
                if is_big:
                    for i in range(3, -1, -1):
                        b = gen._new_temp('int64_t')
                        _t_shift = gen._new_temp('unsigned long long')
                        _t_masked = gen._new_temp('unsigned long long')
                        gen._binop_into(_t_shift, _ov_cast, '>>', f"{i*8}")
                        gen._binop_into(_t_masked, _t_shift, '&', '255ULL')
                        gen._cast_into(f"{b}", 'int64_t', _t_masked)
                        gen._rt_void('mojo_list_append_int', [t, f"{b}"])
                else:
                    for i in range(4):
                        b = gen._new_temp('int64_t')
                        _t_shift = gen._new_temp('unsigned long long')
                        _t_masked = gen._new_temp('unsigned long long')
                        gen._binop_into(_t_shift, _ov_cast, '>>', f"{i*8}")
                        gen._binop_into(_t_masked, _t_shift, '&', '255ULL')
                        gen._cast_into(f"{b}", 'int64_t', _t_masked)
                        gen._rt_void('mojo_list_append_int', [t, f"{b}"])
            elif (gimple_ctypes.TypeLattice.is_word(ot) or gimple_ctypes.TypeLattice.is_uword(ot)):
                if is_big:
                    for i in range(7, -1, -1):
                        b = gen._new_temp('int64_t')
                        _t_shift = gen._new_temp('unsigned long long')
                        _t_masked = gen._new_temp('unsigned long long')
                        gen._binop_into(_t_shift, _ov_cast, '>>', f"{i*8}")
                        gen._binop_into(_t_masked, _t_shift, '&', '255ULL')
                        gen._cast_into(f"{b}", 'int64_t', _t_masked)
                        gen._rt_void('mojo_list_append_int', [t, f"{b}"])
                else:
                    for i in range(8):
                        b = gen._new_temp('int64_t')
                        _t_shift = gen._new_temp('unsigned long long')
                        _t_masked = gen._new_temp('unsigned long long')
                        gen._binop_into(_t_shift, _ov_cast, '>>', f"{i*8}")
                        gen._binop_into(_t_masked, _t_shift, '&', '255ULL')
                        gen._cast_into(f"{b}", 'int64_t', _t_masked)
                        gen._rt_void('mojo_list_append_int', [t, f"{b}"])
            else:
                b = gen._new_temp('int64_t')
                _t_masked = gen._new_temp('unsigned long long')
                gen._binop_into(_t_masked, _ov_cast, '&', '255ULL')
                gen._cast_into(f"{b}", 'int64_t', _t_masked)
                gen._rt_void('mojo_list_append_int', [t, f"{b}"])
            _elem_put(gen, t, 'int64_t')
            return 'MojoList *', t
        except Exception:
            pass
    # A FLOAT scalar's bit accessors (`to_bits` / `_to_bits_signed`) were
    # lowered above, before this scalar-method dispatch: the result is the
    # integer IEEE-754 pattern, through `_lower_float_bit_accessor`. Do not
    # lower them a second time here — a "type it as an integer" copy at this
    # point is unreachable (the earlier arm returns first) and, when the
    # float case went through a widen-to-double, answered the WRONG bits.
    # A method call on a word whose kind only the runtime knows (a
    # TypeVar-annotated parameter, a generic-call result): resolve the
    # method at run time through the per-type getattr dispatch and call
    # the binding, instead of the silent identity stub below. The stub
    # answered the RECEIVER — for `self.getpos()` in
    # Tools/cases_generator/parsing.py's contextual_wrapper (the
    # `self: P` TypeVar parameter) that bound begin/end to the PARSER
    # POINTER and the stubbed `self.setpos(begin)` was a no-op, so
    # every node the wrapper wrapped carried a context whose .begin /
    # .owner were the parser (COMPILE_FAIL_Tools_cases_generator_
    # analyzer-part3-part2). The runtime's per-type getattr arms
    # answer a real object's methods (a Parser/PLexer receiver gets
    # `mojo_bound_method_new(<S>_getpos, obj)`); a word that is no
    # object raises the same AttributeError CPython does. `.py` only:
    # a Mojo `Int`'s methods are real scalar methods the arms above
    # already answered, and this file's own field-name coincidence must
    # not redirect them (the callable-field arm's own gate).
    if (gimple_ctypes.TypeLattice.is_int_word(ot) and len(node.args) <= 8
            and _as_str(getattr(gen, '_current_filename', '') or '').endswith('.py')):
        # A dyn word by NAME (`_is_dyn_word`) OR a word of unknown kind that
        # reached here because no specific arm claimed the call — a `d[k]`
        # read, a list slot, a call result. Those are words too, and "return
        # the receiver" (the stub below) is never Python's answer for a method
        # call: `players["ann"].win()` answered the Player POINTER and the
        # method's mutation never happened (classes/15). Asking the runtime's
        # per-tag class table is the only lowering that can be right, and a
        # word that is not an object raises the AttributeError CPython raises.
        return _lmc_dyn_object_call(gen, node, method, gen._to_int64(ot, ov))
    # `recv.__floor__()` / `__ceil__()` / `__trunc__()` on a FLOAT scalar
    # (std's `SIMD.__floor__` is elementwise `pop.floor`, std/simd.mojo, and
    # a `SIMD[float, 1]` erases to `double`/`float`, so `std.math.floor`'s
    # `value.__floor__()` arrives here): the libm `floor`/`ceil`/`trunc`
    # (and f-forms), all already in `_LIBC_SIGS`. Without this arm the call
    # took the echo stub below and answered the RECEIVER unchanged, so
    # `exp`'s range reduction kept k = 1.9426... unfloored and `exp(1.0)`
    # printed 1.4142135623738712 (measured). `__round__` is deliberately
    # NOT here: `pop.round` is ties-to-even (`nearbyint`), not C `round`.
    # A NARROW float scalar (`__bf16` / `__fp16`: a `SIMD[bfloat16, N]` or
    # `SIMD[float16, N]` erases to it) has no libm entry of its own. The libm
    # call is made at `float` (both are exact subsets of `float`, so the
    # rounded value is exact) and the result is narrowed back to `ot`. Calling
    # `__builtin_floor` directly on a `__bf16` temp assigned a `double` into a
    # narrow temp, and gcc rejected the call (`invalid conversion in gimple
    # call`). Left unclaimed, the call instead elaborated the stdlib SIMD
    # method for the narrow instance, whose body could not type its own
    # `-> Self` return; `_ensure_generic_struct` now refuses that instance
    # outright (`gimple_ctypes.ERASED_SCALAR_STRUCTS`).
    _ff_narrow = gimple_ctypes.TypeLattice.is_narrow_float(ot)
    if (method in ('__floor__', '__ceil__', '__trunc__')
            and len(node.args) == 0 and not node.kwargs
            and (gimple_ctypes.TypeLattice.is_double(ot)
                 or gimple_ctypes.TypeLattice.is_c_float(ot)
                 or _ff_narrow)):
        _ff_sym = {'__floor__': 'floor', '__ceil__': 'ceil',
                   '__trunc__': 'trunc'}[method]
        if _ff_narrow:
            _ff_wide = gen._coerce_to_type(ot, 'float', ov_local)
            _ff_res = gen._new_temp('float')
            gen._emit_call('float', _ff_res, _ff_sym + 'f', [('float', _ff_wide)])
            return ot, gen._coerce_to_type('float', ot, _ff_res)
        if gimple_ctypes.TypeLattice.is_c_float(ot):
            _ff_sym += 'f'
        _ff_raw = gen._new_temp(ot)
        gen._emit_call(ot, _ff_raw, _ff_sym, [(ot, ov_local)])
        return ot, _ff_raw
    # `recv.clamp(lower, upper)` on a FLOAT scalar (std's `SIMD.clamp` is
    # `max(min(self, upper), lower)`, std/simd.mojo): the echo stub below
    # answered the receiver, so `exp`'s `x.clamp(-709..., 709...)` never
    # clamped (measured `double.clamp() stubbed` in the caller-TU `exp`;
    # harmless only while the input was already in range). Two ternary
    # selects — min then max — in `ot`, mirroring the definition; `av_local`
    # already holds args[0] (lower) lowered and coerced to `ot` above.
    if (method == 'clamp' and len(node.args) == 2 and not node.kwargs
            and (gimple_ctypes.TypeLattice.is_double(ot)
                 or gimple_ctypes.TypeLattice.is_c_float(ot))):
        _cl_hi_t, _cl_hi_v = gen.lower_expr(node.args[1])
        _cl_hi = (gen._coerce_to_type(_cl_hi_t, ot, _cl_hi_v)
                  if _cl_hi_t != ot else gen._ensure_local(_cl_hi_t, _cl_hi_v))
        _cl_min = gen._new_val(ot, f"{ov_local} < {_cl_hi} ? {ov_local} : {_cl_hi}")
        _cl_res = gen._new_val(ot, f"{_cl_min} < {av_local} ? {av_local} : {_cl_min}")
        return ot, _cl_res
    # `recv.fma(multiplier, accumulator)` on a FLOAT scalar (a
    # `SIMD[float, 1]` erases to `double`/`float`, so std's
    # `SIMD.fma` — `self*multiplier + accumulator`, std/simd.mojo —
    # arrives here): the libm `fma`/`fmaf` (already in `_LIBC_SIGS`, so the
    # preamble declares it). Without this arm the call took the echo stub
    # below and answered the RECEIVER, so `std.math.polynomial`'s Horner
    # loop (`result.fma(x, c)`) never accumulated — measured with the
    # comptime-float reads fixed beside it: `exp(1.0)` -> 2.0.
    # `av_local` already holds args[0] lowered and coerced to `ot` above.
    if (method == 'fma' and len(node.args) == 2 and not node.kwargs
            and (gimple_ctypes.TypeLattice.is_double(ot)
                 or gimple_ctypes.TypeLattice.is_c_float(ot))):
        _fbt, _fbv = gen.lower_expr(node.args[1])
        _fbv_local = (gen._coerce_to_type(_fbt, ot, _fbv) if _fbt != ot
                      else gen._ensure_local(_fbt, _fbv))
        _fsym = ('fmaf' if gimple_ctypes.TypeLattice.is_c_float(ot)
                 else 'fma')
        _fraw = gen._new_temp(ot)
        gen._emit_call(ot, _fraw, _fsym,
                       [(ot, ov_local), (ot, av_local), (ot, _fbv_local)])
        return ot, _fraw
    # FormatStruct handle (erased writer word): support params/fields.
    if (method in ('params', 'fields')
            and gimple_ctypes.TypeLattice.is_int_word(ot)
            and ov_local in getattr(gen, '_format_struct_words', set())):
        _wlocal = gen._ensure_local('int64_t', ov_local)
        def _cstr(s):
            return ('char *', gen._emit_string_literal(s))
        if method == 'params':
            def _typenames_str(_node):
                # TypeNames[*Ts]() is a zero-field struct whose write_to is
                # an empty no-op (the size-param write_sequence_to overload
                # is not lowered). Render the compile-time type parameter
                # names directly so FormatStruct.params(TypeNames[T]()) emits
                # the type name instead of a stringified zero word.
                if not isinstance(_node, gimple_ctypes.CallExpr):
                    return None
                _callee = getattr(_node, 'func', None)
                if _callee is None:
                    _callee = getattr(_node, 'value', None)
                _base = None
                _targs = []
                if isinstance(_callee, gimple_ctypes.SubscriptExpr):
                    _bv = getattr(_callee, 'obj', None)
                    if _bv is None:
                        _bv = getattr(_callee, 'value', None)
                    if isinstance(_bv, gimple_ctypes.IdentExpr):
                        _base = _as_str(_bv.name)
                    _sl = getattr(_callee, 'index', None)
                    if _sl is None:
                        _sl = getattr(_callee, 'slice', None)
                    if isinstance(_sl, (list, tuple)):
                        _targs = list(_sl)
                    elif isinstance(_sl, gimple_ctypes.TupleExpr):
                        _targs = list(getattr(_sl, 'elements', []) or [])
                    elif _sl is not None:
                        _targs = [_sl]
                elif isinstance(_callee, gimple_ctypes.IdentExpr):
                    _base = _as_str(_callee.name)
                if _base != 'TypeNames':
                    return None
                _names = []
                for _ta in _targs:
                    if isinstance(_ta, gimple_ctypes.IdentExpr):
                        _names.append(_as_str(_ta.name))
                    elif isinstance(_ta, gimple_ctypes.StringLiteral):
                        _names.append(_as_str(getattr(_ta, 'value', '')))
                    elif isinstance(_ta, gimple_ctypes.MemberExpr):
                        _names.append(_as_str(getattr(_ta, 'member', '')))
                    else:
                        _nm = _as_str(getattr(_ta, 'name', None) or '')
                        if _nm:
                            _names.append(_nm)
                        else:
                            return None
                return ', '.join(_names)
            gen._void_call('int_write', [('int64_t', _wlocal), _cstr('[')])
            for _pi, _pa in enumerate(node.args):
                if _pi:
                    gen._void_call('int_write', [('int64_t', _wlocal), _cstr(', ')])
                _tns = _typenames_str(_pa)
                if _tns is not None:
                    gen._void_call('int_write', [('int64_t', _wlocal), ('char *', gen._emit_string_literal(_tns))])
                else:
                    _pt, _pv = gen.lower_expr(_pa)
                    _pstr = gen._stringify_value(_pt, _pv)
                    gen._void_call('int_write', [('int64_t', _wlocal), ('char *', _pstr)])
            gen._void_call('int_write', [('int64_t', _wlocal), _cstr(']')])
            return ot, ov_local
        gen._void_call('int_write', [('int64_t', _wlocal), _cstr('(')])
        # Callback form: fields(write_fields) where write_fields is a closure
        # or callable value that takes (mut w: Some[Writer]). The LinkedList
        # repr/write_repr_to path uses this (see stdlib collections/linked_list.mojo).
        _cb_handled = False
        if len(node.args) == 1:
            _a0 = node.args[0]
            if isinstance(_a0, gimple_ctypes.IdentExpr):
                _cb = _as_str(_a0.name)
                _closures = (getattr(gen, '_all_closures', {}).get(getattr(gen, 'current_func_name', ''), {}) or {})
                _ci = _closures.get(_cb)
                _env_var = (getattr(gen, '_closure_envs', {}) or {}).get(_cb)
                if _ci is not None and _env_var is not None:
                    _lifted = _as_str(_ci.lifted_name)
                    _fname_c = gimple_ctypes._safe_name(_lifted)
                    _arg_pairs = [('int64_t', _wlocal)]
                    if len(_env_var) > 0:
                        _env_base = _env_var[1:]
                        _env_type = (getattr(gen, 'func_param_types', {}).get(_lifted) or [f"{_env_base} *" if '_env_' in _env_var else 'void *'])[0]
                        _full = [(_env_type, _env_var)] + _arg_pairs
                    else:
                        _full = _arg_pairs
                    _ret = (getattr(gen, 'func_return_types', {}) or {}).get(_lifted, 'void')
                    gen._emit_call(_ret, None, _fname_c, _full)
                    _cb_handled = True
            if not _cb_handled:
                # Callable value (bound method / fnptr) passed as arg.
                _pt, _pv = gen.lower_expr(node.args[0])
                _pv_local = gen._ensure_local(_pt, _pv)
                if gimple_ctypes.TypeLattice.is_bound_method(_pt):
                    # Callback takes (writer_word) as int64_t.
                    gen._rt_void('mojo_bound_method_call_1', [('MojoBoundMethod *', _pv_local), ('int64_t', _wlocal)])
                    _cb_handled = True
                elif gimple_ctypes.TypeLattice.is_vararg_fn(_pt):
                    # Vararg callable: route through generic fnptr call with 1 arg.
                    # Bind writer to a temp so the synthetic CallExpr can reference it.
                    _wtmp = gen._ensure_local('int64_t', _wlocal)
                    # Build a synthetic call; _lower_fnptr_call_value lowers args itself.
                    # We pass an arg expr that lowers to the writer word.
                    # Use an IntLiteral placeholder is wrong; instead emit directly.
                    gen._rt_void('mojo_fnptr_call_1', [('void *', _pv_local), ('int64_t', _wtmp)])
                    _cb_handled = True
                else:
                    # Normal single value: stringify.
                    _pstr = gen._stringify_value(_pt, _pv)
                    gen._void_call('int_write', [('int64_t', _wlocal), ('char *', _pstr)])
                    _cb_handled = True
        if not _cb_handled:
            for _pi, _pa in enumerate(node.args):
                if _pi:
                    gen._void_call('int_write', [('int64_t', _wlocal), _cstr(', ')])
                _pt, _pv = gen.lower_expr(_pa)
                _pstr = gen._stringify_value(_pt, _pv)
                gen._void_call('int_write', [('int64_t', _wlocal), ('char *', _pstr)])
        gen._void_call('int_write', [('int64_t', _wlocal), _cstr(')')])
        return 'void', '0'
    # Other scalar methods: pass the receiver through unchanged
    for ea in node.args[1:]: gen.lower_expr(ea)
    return gen._stub_result(ot, ov_local, f'{ot}.{method}() stubbed')


_LOGGING_METHOD_LEVELS = {
    'debug': 10, 'info': 20,
    'warning': 30, 'warn': 30,
    'error': 40, 'exception': 40,
    'critical': 50, 'fatal': 50,
}
_LOGGING_MODULE_LEVELS = dict(_LOGGING_METHOD_LEVELS)
_LOGGING_MODULE_LEVELS['log'] = 0   # the level is the first ARGUMENT


def _lmc_logging_method(gen, node: gimple_ctypes.CallExpr, method: str, ot: str, ov) -> tuple[str, str] | None:
    """A `logging` shim method on an opaque word receiver (logger or handler).

    The runtime model is ONE shared logger handle and ONE process-wide level
    (see runtime/fire_runtime.c's block comment), so these arms only need the
    level a call names and its message. `setLevel` on a handler sets the same
    shared level — `c_common/logging.py` calls it with the value the logger
    just received, so the two agree where it matters.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    _h = gen._to_int64(ot, ov)
    # Every mutating arm below returns Python's `None`: the marked
    # refs-none convention (`_mutator_none_value`), not a bare int 0 that
    # prints `0` (same convention as the dict/set mutator arms).
    if method in ('addHandler', 'removeHandler'):
        if node.args:
            _at, _av = gen.lower_expr(node.args[0])
            gen._rt_void('mojo_logging_%s_handler' % (
                'add' if method == 'addHandler' else 'remove'),
                [_h, gen._to_int64(_at, _av)])
        for _a in node.args[1:]:
            gen.lower_expr(_a)
        return _mutator_none_value(gen)
    if method == 'setLevel':
        _lvl = '30'
        if node.args:
            _lt, _lv = gen.lower_expr(node.args[0])
            _lvl = gen._to_int64(_lt, _lv)
        gen._rt_void('mojo_logging_set_level', [_h, _lvl])
        return _mutator_none_value(gen)
    if method == 'getEffectiveLevel':
        return 'int64_t', gen._rt_call('int64_t', 'mojo_logging_get_level', [_h])
    if method == 'isEnabledFor' and node.args:
        _lt, _lv = gen.lower_expr(node.args[0])
        _lvl = gen._to_int64(_lt, _lv)
        _cur = gen._rt_call('int64_t', 'mojo_logging_get_level', [_h])
        return '_Bool', gen._cmp(_lvl, '>=', _cur)
    if method in _LOGGING_METHOD_LEVELS:
        _level = str(_LOGGING_METHOD_LEVELS[method])
        _msg = gen._new_val('char *', gen._intern_string(''))
        if node.args:
            _mt, _mv = gen.lower_expr(node.args[0])
            _mv = _text_arg(gen, _mt, _mv)
            _msg = _mv
        for _a in node.args[1:]:
            # printf-style arguments have no interpolation in the shim; they
            # are still evaluated for their side effects (see the runtime
            # comment: the message argument alone is printed).
            gen.lower_expr(_a)
        gen._rt_void('mojo_logging_emit', [_h, _level, _msg])
        return _mutator_none_value(gen)
    if method == 'log' and len(node.args) >= 2:
        _lt, _lv = gen.lower_expr(node.args[0])
        _lvl = gen._to_int64(_lt, _lv)
        _mt, _mv = gen.lower_expr(node.args[1])
        _mv = _text_arg(gen, _mt, _mv)
        for _a in node.args[2:]:
            gen.lower_expr(_a)
        gen._rt_void('mojo_logging_emit', [_h, _lvl, _mv])
        return _mutator_none_value(gen)
    return None


def _lmc_file_handle(gen, node: gimple_ctypes.CallExpr, method: str, ot: str, ov) -> tuple[str, str] | None:
    """A file-handle method on an integer handle (`read`, `write`, `close`, ...).

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    if method == 'read' and not node.args:
        t = gen._rt_call('char *', 'int_read', [f"{ov}"])
        return 'char *', t
    if (method == 'write' or method == 'write_string') and node.args:
        ov_cast = gen._coerce_to_type(ot, 'int64_t', ov)
        # Write every argument in order: a real `Writer.write(...)` is
        # variadic, and the file-handle (erased-word) model renders each
        # value through int_write. Non-string scalars go through
        # mojo_repr_int / mojo_repr_float so the buffer receives their
        # textual form rather than an (invalid) bit-cast pointer.
        for _arg in node.args:
            _dt, _dv = gen.lower_expr(_arg)
            if gimple_ctypes.TypeLattice.is_float(_dt):
                _dv_cast = gen._rt_call('char *', 'mojo_repr_float', [_dv])
            elif _dt == 'int64_t' and not ginf._proven_plain_number(gen, _dv):
                # A word of unknown kind: the string it holds, if it holds one.
                _dv_cast = gen._call_expr('char *', 'mojo_word_str_or_none', [('int64_t', _dv)])
            elif (gimple_ctypes.TypeLattice.is_int_word(_dt)
                  or gimple_ctypes.TypeLattice.is_c_int(_dt)):
                _dv_cast = gen._rt_call('char *', 'mojo_repr_int',
                                        [gen._coerce_to_type(_dt, 'int64_t', _dv)])
            elif gimple_ctypes.TypeLattice.is_cstr(_dt):
                _dv_cast = gen._coerce_to_type(_dt, 'char *', _dv)
            else:
                _dv_cast = gen._coerce_to_type(_dt, 'char *', _dv)
            gen._rt_void('int_write', [ov_cast, _dv_cast])
        return 'int64_t', '0'
    if method == 'close':
        # Stub: mojo_close is defined by stdlib and may not be visible here,
        # so the handle is not actually closed (a pre-existing gap; the
        # process exit flushes it). The VALUE is still Python's `None`:
        # answer the marked refs-none convention, keeping the stubbed-
        # operation note `_stub_result` would have emitted, instead of a
        # bare int 0 that prints `0`.
        gimple_ctypes._debug_note('stubbed operation', f'{ot}.close() — stubbed')
        return _mutator_none_value(gen)
    if method == 'flush':
        # `mojo_flush` is declared unguarded in fire_runtime.h (unlike the
        # stdlib-defined mojo_close above), so the real flush is callable
        # here; `_rt_void` casts the int64_t handle word to the parameter's
        # `void *`. The VALUE is Python's `None`, like close's.
        gen._rt_void('mojo_flush', [f"{ov}"])
        return _mutator_none_value(gen)
    return None


def _lmc_word_update(gen, node: gimple_ctypes.CallExpr, ot: str, ov) -> tuple[str, str]:
    """`x.update(other)` on an untyped word: set or dict decided at run time.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    ip = gen._new_temp('int64_t')
    ov_local = gen._ensure_local(ot, ov)
    if gimple_ctypes.TypeLattice.is_word(ot):
        gen._copy(ip, f"{ov_local}")
    else:
        gen._cast_into(ip, 'int64_t', ov_local)
    other_type, other_val = gen.lower_expr(node.args[0])

    def _emit_set_update_loop(sp: str) -> None:
        lv = gen._materialize_as_list(other_type, other_val)
        _elem = gen._elem_of(lv)
        _suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, lv))
        _len = gen._rt_call('int64_t', 'mojo_list_len', [lv])
        _idx = gen._new_val('int64_t', "(int64_t)0")
        bb_cond = gen._new_bb(); bb_body = gen._new_bb(); bb_loop_after = gen._new_bb()
        gen._loop_head(_idx, _len, bb_cond, bb_body, '', bb_loop_after, False)
        if _suf == 'str':
            _elv = gen._rt_call('char *', 'mojo_list_get_str', [lv, _idx])
            gen._rt_void('mojo_set_add_str', [sp, _elv])
        else:
            _elv = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [lv, _idx])
            # Unrecorded element kind: the word may be a string (the
            # updated set and its source are both erased words), and
            # `add_int` would file its ADDRESS where no lookup finds it.
            _addfn = 'mojo_set_add_int'
            if not _elem or gimple_ctypes.TypeLattice.is_word(_as_str(_elem)):
                _addfn = 'mojo_set_add_word'
            gen._rt_void(_addfn, [sp, _elv])
        gen._loop_tail(_idx, bb_cond, '', bb_loop_after, False)

    # A statically MojoList*/MojoSet*-typed argument can NEVER be a
    # valid dict.update() argument in this runtime (mojo_dict_update
    # only ever accepts another MojoDict*) — unambiguous set.update()
    # evidence, so skip the runtime dict/set dispatch and its dict
    # branch entirely. Emitting that dict branch anyway would call
    # `_coerce_to_type(other_type, 'MojoDict *', ...)` with a
    # STATICALLY incompatible container-kind pair, which trips
    # DESIGN.html R2's chokepoint at EMISSION time regardless of the
    # runtime `if` guarding which branch actually executes — the
    # chokepoint is a compile-time check on the C being generated,
    # not a runtime one.
    if (gimple_ctypes.TypeLattice.is_set(other_type) or gimple_ctypes.TypeLattice.is_list(other_type)):
        sp = gen._coerce_to_type('int64_t', 'MojoSet *', ip)
        _emit_set_update_loop(sp)
        return _mutator_none_value(gen)

    bb_set = gen._new_bb(); bb_not_set = gen._new_bb(); bb_after = gen._new_bb()
    iss = gen._call_expr('int', 'mojo_is_registered_set', [('int64_t', ip)])
    gen._cond_goto(iss, bb_set, bb_not_set)
    gen._emit_label(bb_set)
    sp = gen._coerce_to_type('int64_t', 'MojoSet *', ip)
    _emit_set_update_loop(sp)
    gen._goto(bb_after)
    gen._emit_label(bb_not_set)
    dp = gen._coerce_to_type('int64_t', 'MojoDict *', ip)
    _od_sub = gen._dict_subclass_of(other_type)
    if _od_sub:
        other_val = gen._new_val('MojoDict *', f"{other_val}->_data")
        other_type = 'MojoDict *'
    if gimple_ctypes.TypeLattice.is_dict(other_type):
        other_val_cast = gen._coerce_to_type(other_type, 'MojoDict *', other_val)
        gen._rt_void('mojo_dict_update', [dp, other_val_cast])
    elif gimple_ctypes.TypeLattice.is_generator(other_type):
        # A generator expression / generator call is an iterable of pairs: a
        # raw A3 handle has no runtime registry entry, so drain it statically
        # (`_materialize_as_list`'s generator arm) and use the pair walk.
        gen._rt_void('mojo_dict_update_pairs',
                     [dp, gen._materialize_as_list(other_type, other_val)])
    else:
        # The receiver is a dict at run time but its ARGUMENT need not be: an
        # opaque word that may be a mapping or any iterable of pairs goes
        # through the runtime dispatch (see `mojo_dict_update_any`).
        gen._rt_void('mojo_dict_update_any',
                     [dp, gen._to_int64(other_type, other_val)])
    gen._emit_label(bb_after)
    return _mutator_none_value(gen)


def _lmc_word_remove_clear(gen, node: gimple_ctypes.CallExpr, method: str, ot: str, ov) -> tuple[str, str]:
    """`x.remove(...)` / `x.clear()` on an untyped word: list, set or dict decided at run time.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    # `.remove()` is a real method on BOTH list and set; `.clear()` is
    # real on list, dict, AND set. On a boxed/opaque receiver these
    # can't be resolved by method name alone the way the other names
    # below can — the old code picked ONE static guess (set for
    # remove, list for clear) with no runtime check, so e.g. a boxed
    # value that was actually a MojoList* had `.remove(x)` routed to
    # `_lower_set_method`, which has no 'remove' case at all and
    # silently no-op'd instead of removing the element. Runtime-
    # dispatch via the kind registries instead (DESIGN.html R5). See
    # CODEGEN_boxed_method_name_list_set_ambiguity, closed and
    # removed with the runtime kind registries.
    ip = gen._new_temp('int64_t')
    ov_local = gen._ensure_local(ot, ov)
    if gimple_ctypes.TypeLattice.is_word(ot):
        gen._copy(ip, f"{ov_local}")
    else:
        gen._cast_into(ip, 'int64_t', ov_local)
    result = gen._new_temp('int64_t')
    # `remove`/`clear` answer Python's `None` on every arm: the join temp
    # carries the marked refs-none convention (an `int64_t` 0, so the
    # branch stores are same-type and the mark survives the join), instead
    # of a bare int 0 that printed `0`.
    gen._word_mark_refs_none(result)
    if method == 'clear':
        bb_dict = gen._new_bb(); bb_not_dict = gen._new_bb()
        bb_set = gen._new_bb(); bb_not_set = gen._new_bb()
        bb_after = gen._new_bb()
        isd = gen._call_expr('int', 'mojo_is_registered_dict', [('int64_t', ip)])
        gen._cond_goto(isd, bb_dict, bb_not_dict)
        gen._emit_label(bb_dict)
        dp = gen._coerce_to_type('int64_t', 'MojoDict *', ip)
        gen._rt_void('mojo_dict_clear', [dp])
        gen._cast_into(result, 'int64_t', '0')
        gen._goto(bb_after)
        gen._emit_label(bb_not_dict)
        iss = gen._call_expr('int', 'mojo_is_registered_set', [('int64_t', ip)])
        gen._cond_goto(iss, bb_set, bb_not_set)
        gen._emit_label(bb_set)
        sp = gen._coerce_to_type('int64_t', 'MojoSet *', ip)
        gen._rt_void('mojo_set_clear', [sp])
        gen._cast_into(result, 'int64_t', '0')
        gen._goto(bb_after)
        gen._emit_label(bb_not_set)
        lp = gen._coerce_to_type('int64_t', 'MojoList *', ip)
        gen._rt_void('mojo_list_clear', [lp])
        gen._cast_into(result, 'int64_t', '0')
        gen._emit_label(bb_after)
        return 'int64_t', result
    # method == 'remove'
    if not node.args:
        return _mutator_none_value(gen)
    at, av = gen.lower_expr(node.args[0])
    bb_set = gen._new_bb(); bb_not_set = gen._new_bb(); bb_after = gen._new_bb()
    iss = gen._call_expr('int', 'mojo_is_registered_set', [('int64_t', ip)])
    gen._cond_goto(iss, bb_set, bb_not_set)
    gen._emit_label(bb_set)
    sp = gen._coerce_to_type('int64_t', 'MojoSet *', ip)
    if gimple_ctypes.TypeLattice.is_cstr(at):
        gen._emit_call('void', '', 'mojo_set_discard_str', [('MojoSet *', sp), ('char *', av)])
    else:
        av64 = gen._to_int64(at, av)
        gen._emit_call('void', '', 'mojo_set_discard_int', [('MojoSet *', sp), ('int64_t', av64)])
    gen._cast_into(result, 'int64_t', '0')
    gen._goto(bb_after)
    gen._emit_label(bb_not_set)
    lp = gen._coerce_to_type('int64_t', 'MojoList *', ip)
    if gimple_ctypes.TypeLattice.is_cstr(at):
        gen._emit_call('void', '', 'mojo_list_remove_str', [('MojoList *', lp), ('char *', av)])
    elif gimple_ctypes.TypeLattice.is_double(at) or gimple_ctypes.TypeLattice.is_c_float(at):
        gen._emit_call('void', '', 'mojo_list_remove_double', [('MojoList *', lp), ('double', av)])
    else:
        gen._emit_call('void', '', 'mojo_list_remove_int', [('MojoList *', lp), (at, av)])
    gen._cast_into(result, 'int64_t', '0')
    gen._emit_label(bb_after)
    return 'int64_t', result


def _lmc_word_pop(gen, node: gimple_ctypes.CallExpr, ot: str, ov) -> tuple[str, str]:
    """`x.pop(...)` on an untyped word: dict or list decided at run time.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    # `.pop()` is real on BOTH dict and list (a set has no pop) — the
    # guess block below coerced it to `char *` (its else arm), so a dict
    # operand arrived as a string and the str table stubbed the call to 0
    # (`kwargs.pop('action', default)` in argparse's `_pop_action_class`
    # answering 0 -> "unknown action 0"). Runtime-dispatch via the dict
    # registry, exactly like `_lmc_word_remove_clear`.
    ip = gen._new_temp('int64_t')
    ov_local = gen._ensure_local(ot, ov)
    if gimple_ctypes.TypeLattice.is_word(ot):
        gen._copy(ip, f"{ov_local}")
    else:
        gen._cast_into(ip, 'int64_t', ov_local)
    if not node.args:
        return 'int64_t', gen._new_val('int64_t', '0')
    result = gen._new_temp('int64_t')
    bb_dict = gen._new_bb(); bb_not_dict = gen._new_bb(); bb_after = gen._new_bb()
    isd = gen._call_expr('int', 'mojo_is_registered_dict', [('int64_t', ip)])
    gen._cond_goto(isd, bb_dict, bb_not_dict)
    gen._emit_label(bb_dict)
    dp = gen._coerce_to_type('int64_t', 'MojoDict *', ip)
    _dt, _dv = gen._lower_dict_method(dp, 'pop', node.args, node.kwargs)
    gen._copy(result, gen._coerce_to_type(_dt, 'int64_t', _dv))
    gen._goto(bb_after)
    gen._emit_label(bb_not_dict)
    lp = gen._coerce_to_type('int64_t', 'MojoList *', ip)
    _lt, _lv = gen._lower_list_method(lp, 'pop', node.args, node.kwargs)
    gen._copy(result, gen._coerce_to_type(_lt, 'int64_t', _lv))
    gen._emit_label(bb_after)
    return 'int64_t', result


# Method NAMES the opaque-word arm of `_lower_method_call` coerces to a container
# (or to a str) by name. A word receiver that is not dyn-evidenced takes that
# coercion; a dyn word takes the run-time split in
# `_lmc_dyn_word_container_split` instead.
_WORD_CONTAINER_GUESS_METHODS = gimple_ctypes._WORD_CONTAINER_GUESS_METHODS


def _lmc_dyn_object_call(gen, node: gimple_ctypes.CallExpr, method: str, recv64) -> tuple[str, str]:
    """`recv.<method>(args)` on a word whose kind only the run time knows, when it is
    an object: the runtime's per-tag class table answers the method (through
    `_mojo_dispatch_getattr`), and `mojo_maybe_bound_call_N` calls it. Returns
    `(ctype, value)`: the registered `_Bool` return of a method whose owners all
    agree on it (so the word call keeps the bool spelling the print/repr
    consumers need), else the tagged `int64_t` result word. A word that is
    not an object raises what CPython raises.

    Keyword arguments (and `**` spreads) pack through the same partition
    + dict helpers the bound-value arms use and thread through the
    `mojo_maybe_bound_call_kw_N` twin (a20n467): without this arm the
    caller's `not node.kwargs` gate sent every keyword call on a word
    receiver to the echo stub, answering the RECEIVER — `p._get_
    positional_kwargs('inputs', nargs='*')` in a client TU bound `kw`
    to the ArgumentParser itself, so `add_argument`'s internal
    `self._get_positional_kwargs(*args, **kwargs)` hop (and every
    dyn-receiver keyword call like it) silently never ran."""
    _dynm_vp = gen._cast('void *', recv64)
    _dynm_fn = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                              [('void *', _dynm_vp), ('char *', f'"{method}"')])
    _dynm_fp = gen._cast('void *', _dynm_fn)
    _widened, _spreads = _bound_call_args_partition(gen, node)
    _kwargs = getattr(node, 'kwargs', None) or []
    if _kwargs or _spreads:
        _kw = _bound_call_kw_dict(gen, _kwargs, _spreads)
        _dynm_args = [('void *', _dynm_fp), ('void *', _kw)]
        _helper = f'mojo_maybe_bound_call_kw_{min(len(_widened), 8)}'
    else:
        _dynm_args = [('void *', _dynm_fp)]
        _helper = f'mojo_maybe_bound_call_{min(len(_widened), 8)}'
    _dynm_args += [('int64_t', _w) for _w in _widened[:8]]
    _dynm_res = gen._call_expr('int64_t', _helper, _dynm_args)
    _dynm_ret = gimple_exprtypes._method_registered_return(gen, node)
    if _dynm_ret and gimple_ctypes.TypeLattice.is_bool(_dynm_ret):
        _dynm_b = gen._new_temp('_Bool')
        gen._cast_into(_dynm_b, '_Bool', _dynm_res)
        return '_Bool', _dynm_b
    # When the call site cannot name the method's owner (e.g. a builtin-named
    # method such as `get`/`find` on an erased word), the runtime's registered
    # callee return KIND still says whether the actual method returns a bool;
    # `mojo_fpret` boxes such a result so the dynamic-word consumers render it
    # True/False. Unregistered callees pass their word through unchanged.
    _dynm_res = gen._call_expr('int64_t', 'mojo_fpret',
                               [('void *', _dynm_fp), ('int64_t', _dynm_res)])
    gen._word_mark_dyn(_dynm_res)
    return 'int64_t', _dynm_res


def _lmc_dyn_word_container_split(gen, node: gimple_ctypes.CallExpr, method: str, ot: str, ov) -> tuple[str, str]:
    """`w.<method>(args)` where `w` is a dyn word (a join of two or more class
    pointers, or a loop/unpack word of unknown kind) and `method` is a container
    method NAME (`_WORD_CONTAINER_GUESS_METHODS`).

    The name is no evidence of the receiver's kind: `add` is a set's method and a
    class's method alike, and coercing the word to `MojoSet *` by name aborts when
    the word is an instance (exit 134 in `mojo_set_add_str` on a class pointer).
    So the KIND decides at run time, as `_lower_re_dynamic_call` does for `split`:
    an instance of a compiled class takes the tag dispatch (`_lmc_dyn_object_call`),
    anything else takes the container lowering the name selects, which is what a
    real container word has always taken. Both arms join in one word (or in a
    `_Bool` when the method's unanimous registered return is bool). A
    `_thread` lock / `_contextvars` handle word takes the tag dispatch too
    (its method names are tested against the handle registries first; see
    the `_handle_pred` arm in the body)."""
    recv64 = gen._to_int64(ot, ov)
    _split_ret = gimple_exprtypes._method_registered_return(gen, node)
    _split_bool = bool(_split_ret and gimple_ctypes.TypeLattice.is_bool(_split_ret))
    _res_t = '_Bool' if _split_bool else 'int64_t'
    res = gen._new_temp(_res_t)
    bb_obj = gen._new_bb()
    bb_cont = gen._new_bb()
    bb_join = gen._new_bb()
    # A `_thread` lock handle or a `_contextvars.ContextVar` handle is a
    # plain int64 word the struct test below cannot see (its first word is
    # a magic, not a type tag), so a direct `lock.locked()` / `cv.get()`
    # took the container arm's scalar echo and answered the RECEIVER --
    # measured 2026-12-14 (a20n354): `print(lock.locked())` printed the
    # handle address and `cv.set(7); cv.get()` printed 0, while `with
    # lock:` (which lowers through `_mojo_dispatch_getattr` directly)
    # worked. The handle kinds decide at run time like the struct kind
    # does: a registered lock/contextvar takes the same tag-dispatch call
    # (`_lmc_dyn_object_call`, whose `_mojo_builtin_method_attr` arms bind
    # the handle's methods), and every other word falls through to the
    # arms below unchanged -- an int or a dict answering `get`, a struct
    # instance defining its own `acquire`, keep their existing answers.
    _handle_pred = None
    if method in ('acquire', 'release', 'locked', '__enter__', '__exit__'):
        _handle_pred = 'mojo_is_lock'
    elif method in ('get', 'set', 'reset'):
        _handle_pred = 'mojo_is_contextvar'
    if _handle_pred is not None:
        _bb_handle = gen._new_bb()
        _bb_kind = gen._new_bb()
        _uw = gen._call_expr('int64_t', 'mojo_box_word', [('int64_t', recv64)])
        _is_handle = gen._call_expr('int', _handle_pred, [('int64_t', _uw)])
        gen._cond_goto(_is_handle, _bb_handle, _bb_kind)
        gen._emit_label(_bb_handle)
        _hc, _hv = _lmc_dyn_object_call(gen, node, method, recv64)
        gen._copy(res, gen._coerce_to_type(_hc, _res_t, _hv))
        gen._goto(bb_join)
        gen._emit_label(_bb_kind)
    isobj = gen._call_expr('int', 'mojo_is_struct_instance', [('int64_t', recv64)])
    if method in ('acquire', 'release', 'locked', '__enter__', '__exit__',
                  'get', 'set', 'reset'):
        _is_lock = gen._call_expr('int', 'mojo_is_lock', [('int64_t', recv64)])
        _is_cv = gen._call_expr('int', 'mojo_is_contextvar',
                                [('int64_t', recv64)])
        _any_handle = gen._new_temp('int')
        gen._binop_into(_any_handle, _is_lock, '|', _is_cv)
        _any_obj = gen._new_temp('int')
        gen._binop_into(_any_obj, isobj, '|', _any_handle)
        isobj = _any_obj
    gen._cond_goto(isobj, bb_obj, bb_cont)
    gen._emit_label(bb_obj)
    _oc, _ov = _lmc_dyn_object_call(gen, node, method, recv64)
    gen._copy(res, gen._coerce_to_type(_oc, _res_t, _ov))
    gen._goto(bb_join)
    gen._emit_label(bb_cont)
    # The container arm is the ordinary lowering of this same call, with the split
    # switched off for this node so it does not recurse back here.
    _ct, _cv = _lower_method_call(gen, node, _no_dyn_split=True)
    if gimple_ctypes.TypeLattice.is_void(_as_str(_ct)) or not _cv:
        # A void arm (the Future-shim `set_result` lowering returns
        # ('void', '')) has no word to join with: coercing the empty
        # value emitted `void _t22; _t22 = ;` -- a gcc error in the
        # enclosing function. The join word only carries a value when
        # the call is used as an expression, and a void call's Python
        # answer is None, for which 0 is the empty word here.
        _z = gen._new_val('int64_t', '(int64_t)0')
        gen._copy(res, gen._coerce_to_type('int64_t', _res_t, _z))
    else:
        gen._copy(res, gen._coerce_to_type(_ct, _res_t, _cv))
    gen._goto(bb_join)
    gen._emit_label(bb_join)
    if not _split_bool:
        gen._word_mark_dyn(res)
    return _res_t, res


_PATH_METHOD_HELPERS = {
    # pathlib method name -> (runtime helper, result ctype). The word
    # helpers take the receiver word and answer kind-blind (bytes/unboxed
    # char* alike), exactly the os.path.* spellings the GIMPLE path uses.
    'is_file': ('mojo_os_path_isfile_w', '_Bool'),
    'is_dir': ('mojo_os_path_isdir_w', '_Bool'),
    'exists': ('mojo_os_path_exists_w', '_Bool'),
}


def _lmc_path_iterdir_joined(gen, recv64) -> str:
    """`mojo_listdir(recv)` rebuilt with `mojo_path_join(recv, name)`
    per element: `Path.iterdir()` yields joined paths, `mojo_listdir`
    answers bare names (os.listdir semantics) — the bare name reaching
    `open(filename)` raised FileNotFoundError (a20n467)."""
    _raw = gen._call_expr('MojoList *', 'mojo_listdir', [('char *', recv64)])
    _joined = gen._call_expr('MojoList *', 'mojo_list_new', [])
    _raw_len = gen._call_expr('int64_t', 'mojo_list_len', [('MojoList *', _raw)])
    _idx = gen._new_temp('int64_t')
    gen._copy(_idx, gen._new_val('int64_t', '0'))
    _bb_loop = gen._new_bb()
    _bb_body = gen._new_bb()
    _bb_done = gen._new_bb()
    gen._goto(_bb_loop)
    gen._emit_label(_bb_loop)
    _lt = gen._new_temp('_Bool')
    gen._binop_into(_lt, _idx, '<', _raw_len)
    gen._cond_goto(_lt, _bb_body, _bb_done)
    gen._emit_label(_bb_body)
    _nm = gen._call_expr('char *', 'mojo_list_get_str',
                         [('MojoList *', _raw), ('int64_t', _idx)])
    _joined_path = gen._call_expr('char *', 'mojo_path_join',
                                  [('char *', recv64), ('char *', _nm)])
    gen._rt_void('mojo_list_append_str', [_joined, _joined_path])
    _idx2 = gen._new_temp('int64_t')
    gen._binop_into(_idx2, _idx, '+', gen._new_val('int64_t', '1'))
    gen._copy(_idx, _idx2)
    gen._goto(_bb_loop)
    gen._emit_label(_bb_done)
    return _joined


def _lmc_path_method_split(gen, node: gimple_ctypes.CallExpr, method: str,
                           ot: str, ov) -> tuple[str, str]:
    """`recv.is_file()` / `.is_dir()` / `.exists()` / `.iterdir()` where
    `recv` is a word of unknown kind (a20n467).

    In this codegen a `pathlib.Path(x)` value IS its char* (the opaque
    ctor passthrough in `_lower_opaque_ctor`), but a receiver that
    arrived through an erased parameter (`def load(input: Path)`) is a
    plain int64_t word, so the method call reached the tag dispatch on
    a char* word and raised `AttributeError: is_file`. The kind decides
    at run time, as in `_lmc_dyn_word_container_split`: a struct
    instance takes the tag dispatch (a real `Path` object from an
    alloc-by-tag construction, a DirEntry, any class defining the
    method), a registered string takes the runtime os.path helper for
    the char* path representation, and anything else takes the tag
    dispatch too (which raises the AttributeError CPython raises).
    `iterdir` has no word helper: `mojo_listdir` on the char* view
    answers the same filename list the char* model iterates elsewhere.
    """
    recv64 = gen._to_int64(ot, ov)
    if method == 'iterdir':
        _res_t = 'MojoList *'
        _helper = 'mojo_listdir'
        _helper_args = [('char *', recv64)]
    else:
        _helper, _res_t = _PATH_METHOD_HELPERS[method]
        _helper_args = [('int64_t', recv64)]
    res = gen._new_temp(_res_t)
    bb_obj = gen._new_bb()
    bb_path = gen._new_bb()
    bb_helper = gen._new_bb()
    bb_join = gen._new_bb()
    _isobj = gen._call_expr('int', 'mojo_is_struct_instance',
                            [('int64_t', recv64)])
    gen._cond_goto(_isobj, bb_obj, bb_path)
    gen._emit_label(bb_obj)
    _obj_ct, _obj_res = _lmc_dyn_object_call(gen, node, method, recv64)
    gen._copy(res, _obj_res if _as_str(_obj_ct) == _as_str(_res_t)
              else gen._coerce_to_type(_obj_ct, _res_t, _obj_res))
    gen._goto(bb_join)
    gen._emit_label(bb_path)
    _isstr = gen._call_expr('int', 'mojo_boxed_is_str',
                            [('int64_t', recv64)])
    gen._cond_goto(_isstr, bb_helper, bb_obj)
    gen._emit_label(bb_helper)
    if method == 'iterdir':
        gen._copy(res, _lmc_path_iterdir_joined(gen, recv64))
    else:
        _hres = gen._call_expr(_res_t, _helper, _helper_args)
        gen._copy(res, _hres)
    gen._goto(bb_join)
    gen._emit_label(bb_join)
    gen._word_mark_dyn(res)
    return _res_t, res


def _lmc_tagged_word_receiver(gen, node: gimple_ctypes.CallExpr, method: str, ot: str, ov) -> tuple[str, str] | None:
    """A method on a tagged word: dispatch on the kind the word carries at run time.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    _tw = gen._new_temp('int64_t')
    _twl = gen._ensure_local(ot, ov)
    if gimple_ctypes.TypeLattice.is_word(ot):
        gen._copy(_tw, _twl)
    else:
        gen._cast_into(_tw, 'int64_t', _twl)
    # List-only names: the only container kind that has them here is a
    # list (the return widening refuses a dict/set/struct pointer arm),
    # so `mojo_word_as_list` is the whole dispatch and raises otherwise.
    if method in ('append', 'extend', 'insert', 'pop', 'sort',
                  'reverse', 'copy', 'remove', 'clear'):
        _lp = gen._call_expr('MojoList *', 'mojo_word_as_list',
                             [('int64_t', _tw)])
        return gen._lower_list_method(_lp, method, node.args, node.kwargs)
    # Names that are a real list method AND a real str method: the two
    # arms produce the same `int64_t`, so pick by the word's kind at run
    # time. The str arm is what raises for a float/int/None word.
    if method in ('count', 'index') and len(node.args) == 1 \
            and not getattr(node, 'kwargs', None):
        _bb_list = gen._new_bb()
        _bb_str = gen._new_bb()
        _bb_after = gen._new_bb()
        _uw = gen._call_expr('int64_t', 'mojo_box_word', [('int64_t', _tw)])
        _is_list = gen._call_expr('int', 'mojo_is_registered_list',
                                  [('int64_t', _uw)])
        gen._cond_goto(_is_list, _bb_list, _bb_str)
        _tw_res = gen._new_temp('int64_t')
        gen._emit_label(_bb_list)
        _lp = gen._call_expr('MojoList *', 'mojo_word_as_list',
                             [('int64_t', _tw)])
        _lt, _lv = gen._lower_list_method(_lp, method, node.args)
        gen._copy(_tw_res, f"{_lv}")
        gen._goto(_bb_after)
        gen._emit_label(_bb_str)
        _tx = gen._call_expr('char *', 'mojo_word_as_text', [('int64_t', _tw)])
        _st, _sv = gen._lower_str_method(_tx, method, node.args)
        gen._copy(_tw_res, f"{_sv}")
        gen._emit_label(_bb_after)
        return 'int64_t', _tw_res
    # str-only names: unbox the kind-'p' text pointer (or a bare string)
    # and keep the existing str lowering, which is already total over the
    # rest of the tag's value model (a tuple of affixes, a word needle).
    if method in ('startswith', 'endswith', 'strip', 'lstrip', 'rstrip',
                  'split', 'join', 'replace', 'find', 'lower', 'upper',
                  'format', 'encode', 'rfind', 'rindex'):
        _tx = gen._call_expr('char *', 'mojo_word_as_text',
                             [('int64_t', _tw)])
        return gen._lower_str_method(_tx, method, node.args,
                                     node.kwargs)
    return None


_IMPLICIT_COPY_RUNTIME = {
    'MojoList *': 'mojo_list_copy',
    'MojoDict *': 'mojo_dict_copy',
    'MojoSet *': 'mojo_set_copy',
    'MojoBytes *': 'mojo_bytes_copy',
}


def _emit_fieldwise_copy_into(gen, dst, src_local, sname, depth):
    """Copy every registered field of `sname` from `src_local` into `dst`.

    This is real Mojo's implicit copy for a fieldwise struct: one copy per
    field (struct_field_types, the same table the ctor fallback writes),
    DEEP for runtime CONTAINER fields (`MojoList`/`MojoDict`/`MojoSet`/
    `MojoBytes` have their own `*_copy`) and for in-TU struct-pointer
    fields. A raw word copy would alias the source's mutable state —
    measured: the cycle wrapper's aliased inner cursor (test_cycle_copyable),
    and `BinaryHeap[Int](copy=heap)` sharing `_data` so popping one heap
    drained the other. GIMPLE: a component_ref is not a valid store RHS
    (`invalid RHS for gimple memory store: 'component_ref'`, measured) —
    every field read and every copied store goes through a local.
    """
    for _fn in (gen.struct_field_types.get(sname) or {}):
        _fnm = gimple_ctypes._safe_field(_as_str(_fn))
        _ft = _as_str((gen.struct_field_types.get(sname) or {})[_fn])
        _fv = gen._new_temp(_ft)
        build.assign(gen, f'{_fv}', f'{src_local}->{_fnm}')
        _cpy = _IMPLICIT_COPY_RUNTIME.get(_ft)
        if _cpy is not None:
            _fv = gen._call_expr(_ft, _cpy, [(_ft, _fv)])
        # `''`, not None: compiled, a str-or-None local is a box, and the
        # struct was registered under the box's bytes (an empty-named
        # `_alloc_` in the self-built compiler's output).
        _fsn = (gimple_exprtypes._struct_name_of(_ft)
                if gimple_ctypes.TypeLattice.ends_in_star(_ft) else '')
        if (_fsn and depth < 4
                and _fsn in getattr(gen, '_intu_prereg_structs', ())):
            _sub = gen._new_temp(_ft)
            gen._struct_allocs_needed.add(_fsn)
            gen._rt_into(_sub, f"_alloc_{_fsn}", [])
            # PART 6 (2026-10-23, family D piece 2): a field whose
            # struct type registers an EXPLICIT copy constructor (an
            # __init__ resolvable on the `copy` kwarg — Observable's,
            # CopyCounter's) is copied THROUGH that constructor, not by
            # raw fieldwise recursion: real Mojo's implicit field copy
            # invokes the field type's copy ctor, and that ctor is exactly
            # where the counting side effect lives (the Observable copy
            # ctor's `self._copies.value()[] += 1` — the raw recursion
            # would copy the pointer word and skip the increment, leaving
            # copy_b at 0). Structs with no copy ctor (the _ListIterOwned
            # family) keep the raw recursion in the else.
            _fcands = gen._struct_method_signatures.get(
                _gmm_sms_key(_fsn, '__init__'))
            _fch = None
            if _fcands:
                _fch = gen._resolve_overload(
                    _fcands, [],
                    [('copy', gimple_ctypes.IdentExpr(name=_fv))])
            # A `**kwargs` __init__ now resolves on ANY keyword name
            # (`_resolve_overload`'s pack exemption) — it does not declare
            # a copy parameter, so it is not a copy constructor: keep the
            # fieldwise copy for it, exactly as before the exemption.
            if _fch is not None and 'copy' not in (_fch.get('param_names') or []):
                _fch = None
            if _fch is not None:
                init_fname = gen._struct_method_csym(
                    _fsn, '__init__', _fch['overload_id'])
                gen._rt_void(f"{init_fname}", [_sub, f"{_fv}"])
            else:
                _emit_fieldwise_copy_into(gen, _sub, _fv, _fsn, depth + 1)
            _fv = _sub
        build.assign(gen, f'{dst}->{_fnm}', f'{_fv}')
        # PART 6 (2026-10-22, family C): a TAGGED-Optional field's is_some
        # side-band is a layout-only member (module_gen's typedef renderer
        # adds it; it is NOT in struct_field_types), so this fieldwise loop
        # never copies it — the fresh object's tag byte would be malloc
        # garbage (its _alloc is a plain malloc) and every tag reader
        # (`if self._f:` -> `f_is_some`) would act on uninitialized state.
        # Measured: test_once's `it.copy()` copied the word, not the tag.
        _tagged_f = gen._tagged_optional_fields.get(sname)
        if _tagged_f and _as_str(_fn) in _tagged_f:
            _sv = gen._new_temp('_Bool')
            build.assign(gen, f'{_sv}', f'{src_local}->{_fnm}_is_some')
            build.assign(gen, f'{dst}->{_fnm}_is_some', f'{_sv}')
    # The presence words are not in struct_field_types (see
    # StructDef.presence_fields), so the loop above never copies them: a
    # copy of an object that had a minted field set must keep answering
    # hasattr True.
    gimple_ctypes.presence_copy_emit(
        gen, gen._struct_name_owner.get(sname), dst, src_local, '->')


def _lower_implicit_struct_copy(gen, csn, ot, ov):
    """Allocate `csn` and fill it with a fieldwise copy of `ov`.

    Returns `(ctype, value)` or None when this struct's layout was never
    registered (a reflected/dylib-only struct has no fields to copy).
    """
    if not gen.struct_field_types.get(csn):
        return None
    t = gen._new_temp(f'{csn} *')
    gen._struct_allocs_needed.add(csn)
    gen._rt_into(t, f"_alloc_{csn}", [])
    _recv_local = gen._ensure_local(ot, ov)
    _emit_fieldwise_copy_into(gen, t, _recv_local, csn, 0)
    return f'{csn} *', t


def _lmc_copy(gen, node: gimple_ctypes.CallExpr, ot: str, ov) -> tuple[str, str]:
    """`x.copy()`.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    # A BUILTIN CONTAINER's `.copy()` is a real SHALLOW copy — a fresh
    # container sharing the elements (`d.copy()` leaves two dicts; a later
    # `dcopy["k"].append(2)` still shares the inner list, exactly as CPython
    # does). The blanket identity at the end of this function aliased all
    # three, so `by_copy_method = original.copy(); original[0] = 100` left
    # `by_copy_method[0]` at 100 (containers/34). These receivers used to be
    # intercepted by the per-container method dispatch, which
    # `_lower_method_call` now reaches AFTER this arm, so the copy belongs
    # here.
    if len(node.args) == 0 and not getattr(node, 'kwargs', None):
        if gimple_ctypes.TypeLattice.is_list(ot):
            return 'MojoList *', gen._rt_call('MojoList *', 'mojo_list_copy', [ov])
        if gimple_ctypes.TypeLattice.is_dict(ot):
            return 'MojoDict *', gen._rt_call('MojoDict *', 'mojo_dict_copy', [ov])
        if gimple_ctypes.TypeLattice.is_set(ot):
            return 'MojoSet *', gen._rt_call('MojoSet *', 'mojo_set_copy', [ov])
    # A STRUCT-POINTER receiver is NOT an identity: `.copy()` is the
    # Copyable protocol — alloc + copy constructor. The blanket
    # identity was a measured aliasing bug (test_take_copy_
    # independent_advance: `it2 = it1.copy()` lowered to `it2 = it1`,
    # so two "independent" cursors advanced one object). Scoped to
    # in-TU materialized structs (the only shapes with the lowering
    # ingredients in this pass; every other receiver keeps the
    # historical identity):
    #   (a) a registered `__init__` overload set that resolves on the
    #       `copy` kwarg (the explicit copy constructor spelling —
    #       the take/drop wrappers) -> the constructor machinery
    #       (alloc + that __init__), the same _lower_struct_
    #       constructor the factory ctor calls use;
    #   (b) no __init__ overload resolvable on the `copy` kwarg
    #       (the fieldwise structs: _ListIterOwned, _CycleIterator)
    #       -> a synthesized FIELDWISE copy: alloc + one copy per
    #       source field (struct_field_types, the same table the ctor
    #       fallback writes), deep for in-TU struct-pointer fields —
    #       real Mojo's implicit copy for a fieldwise struct (the
    #       `_list` buffer is shared, the `_index` cursor is
    #       independent — exactly what the tests' independent-
    #       advance asserts need).
    # The gate ORs in `gen._intu_local_copy_structs` (part 6 family D
    # piece 2): the LOCAL struct names an in-TU product's direct-ctor
    # record received as inners — test_product's TestCopyIterator,
    # which the spliced `_Product2.__init__` copies via `inner_b.copy()`.
    # Local, deliberately NOT `_intu_prereg_structs`: that set carries
    # the snapshot-exclusion semantics the read-field pass relies on.
    if (len(node.args) == 0 and not (getattr(node, 'kwargs', None))
            and isinstance(ot, str) and gimple_ctypes.TypeLattice.ends_in_star(ot)):
        _csn = gimple_exprtypes._struct_name_of(ot)
        if (_csn and (_csn in getattr(gen, '_intu_prereg_structs', ())
                      or _csn in getattr(
                          gen, '_intu_local_copy_structs', ()))):
            _ccands = gen._struct_method_signatures.get(
                _gmm_sms_key(_csn, '__init__'))
            _cch = None
            if _ccands:
                _recv_local = gen._ensure_local(ot, ov)
                _recv_expr = gimple_ctypes.IdentExpr(name=_recv_local)
                _cch = gen._resolve_overload(
                    _ccands, [], [('copy', _recv_expr)])
            # As at the fieldwise-copy site above: a `**kwargs` __init__
            # resolving on the name 'copy' declares no copy parameter.
            if _cch is not None and 'copy' not in (_cch.get('param_names') or []):
                _cch = None
            if _cch is not None:
                # Emit the ctor call DIRECTLY (both operands are
                # simple locals; the preamble's prototype for the
                # in-TU method type-checks them). NOT via
                # _lower_struct_constructor: its arg coercion reads
                # func_param_types[<ctor>], which at statement-loop
                # emission time still holds the erased int64_t for
                # the `copy: Self` param (the module-level refresh
                # that refines it runs AFTER the function bodies
                # are emitted) — measured: the receiver pointer was
                # boxed `_tN = (int64_t)(void *)recv` and gcc-15
                # rejected the call with "makes pointer from
                # integer without a cast".
                t = gen._new_temp(f'{_csn} *')
                gen._struct_allocs_needed.add(_csn)
                gen._rt_into(t, f"_alloc_{_csn}", [])
                init_fname = gen._struct_method_csym(
                    _csn, '__init__', _cch['overload_id'])
                gen._rt_void(f"{init_fname}", [f"{t}", _recv_local])
                return f'{_csn} *', t
            # (b) no copy __init__ resolvable on the `copy` kwarg
            # (the fieldwise structs: _ListIterOwned, and the
            # _CycleIterator wrapper — note the latter DOES register
            # a fieldwise __init__, so the gate is "resolvable on
            # the copy kwarg", not "has any __init__"). Synthesize
            # real Mojo's implicit fieldwise copy; see
            # `_emit_fieldwise_copy_into`.
            _implicit = _lower_implicit_struct_copy(gen, _csn, ot, ov)
            if _implicit is not None:
                return _implicit
    return ot, ov


def _declared_method_return(gen, struct_name: str, method: str):
    """The C return type of `Class.method` from its ANNOTATION, or None.

    Needed when the class belongs to a module this compile has not finished yet
    (an import cycle compiles the caller first): the method is registered, but its
    return type is not in `func_return_types` until its own module is compiled. An
    annotation is a fact that needs no inference, so the call can be lowered
    now and not stubbed."""
    sdef = gen._struct_name_owner.get(struct_name)
    if sdef is None:
        return None
    for m in _as_structdef_node(sdef).methods:
        fm = _as_funcdef_node(m)
        if _as_str(fm.name) == method and fm.return_type:
            return gen._resolve_type(fm.return_type)
    return None


def _lmc_unbound_class_receiver(gen, node: gimple_ctypes.CallExpr, func, method: str, ot: str, ov) -> tuple[str, str]:
    """`Class.method(...)` where `Class` is not a variable or a compiled module.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    # The call symbol and `_classmethod_names`/`func_return_types` keys are the
    # DEFINING class's, so an import alias (`from M import C as _C`) resolves
    # here exactly as the gate above resolved it.
    struct_name = _struct_import_alias(gen, _as_str(func.obj.name))
    # Inherited method reached through a subclass name (`Sub.no_colors()`
    # where `no_colors` is defined on `Sub`'s base): the keys below are
    # the DEFINING class's (see the comment above), so resolve through
    # the MRO first — otherwise the composed symbol is the phantom
    # `<Sub>_<method>` no TU defines, and a base @classmethod is not
    # recognized, so its `cls` argument is never prepended either
    # (`_colorize`'s fourteen `Section.no_colors()` sites, gcc
    # "implicit declaration" on the whole TU). `_lmc_defining_struct`
    # is defined below; the lookup is at call time.
    _defining_u = _lmc_defining_struct(gen, struct_name, method)
    if _defining_u and _defining_u != _as_str(struct_name):
        struct_name = _defining_u
    # A statically sized `*` spread (`A.m(*[True, None])`) is its element NODES,
    # as in a written-out call, so each element has its own node for the
    # tagged-argument boxing at the end of this function. Only when no runtime
    # spread is left: the unknown-arity expansion below reads `node` itself.
    _call_args_u = expand_static_star_call_args(node.args)
    if any(isinstance(_sa, gimple_ctypes.UnaryOp) and _as_str(_sa.op) in ('*', '**')
           for _sa in _call_args_u):
        _call_args_u = node.args
    # _static_methods is keyed by the historical BARE mangled name
    # (populated elsewhere from source, never module-qualified), so
    # the membership check below must use that bare form even though
    # the actual emitted call target is qualified.
    bare_mangled = f"{struct_name}_{gimple_ctypes._safe_name(method)}"
    mangled = _gmm_as_str(_ggf._struct_method_csym(gen, struct_name, method, ''))
    ret_type = gen.func_return_types.get(f"{struct_name}_{method}", 'char *')
    if f"{struct_name}_{method}" not in gen.func_return_types:
        _decl_ret = _declared_method_return(gen, struct_name, method)
        if _decl_ret is not None:
            ret_type = _as_str(_decl_ret)
    # An unknown-arity spread expands across the method's slots (the
    # `_expand_method_unknown_spread` consumer the instance path uses);
    # per-arg `lower_expr` bound the container itself as parameter 0
    # (`Calc.make3(*args)` computed with the list as `a`). A real
    # classmethod's receiver pair prepends AFTER expansion over the
    # non-self slots; a staticmethod / unbound instance method supplies
    # every slot from the call arguments. Written kwargs keep the old
    # append-after-positionals lowering below.
    _is_cm_u: int = 0
    if bare_mangled in gen._classmethod_names:
        _is_cm_u = 1
    _ptypes_u = (gen.func_param_types.get(_gmm_as_str(mangled))
                 or gen.func_param_types.get(f"{struct_name}_{method}"))
    # No `arg_pairs = None` sentinel: a name bound to a container here and
    # to the None word is refused when this file is itself compiled.
    _have_exp_u: int = 0
    arg_pairs: list = []
    if not getattr(node, 'kwargs', None) and _ptypes_u:
        _has_spread_u: int = 0
        for _au in _call_args_u:
            if isinstance(_au, gimple_ctypes.UnaryOp) and _as_str(_au.op) in ('*', '**'):
                _has_spread_u = 1
        if _has_spread_u:
            _cand_u = None
            _cands_u = gen._struct_method_signatures.get(_gmm_sms_key(struct_name, method))
            if _cands_u is not None and len(_cands_u) == 1:
                _cand_u = _cands_u[0]
            _lcap_u = ggc.lower_call_arg_pairs(gen, _call_args_u)
            _exp_u = _expand_method_unknown_spread(
                gen, node, mangled, struct_name, method, _lcap_u[0],
                _lcap_u[1], _ptypes_u, bool(_is_cm_u), _cand_u)
            if _exp_u is not None:
                _have_exp_u = 1
                if _is_cm_u:
                    arg_pairs.append((ot, ov))
                for _eu in _exp_u:
                    arg_pairs.append(_eu)
    if not _have_exp_u:
        actual_args = [gen.lower_expr(a) for a in _call_args_u]
        # Keyword arguments (e.g. TestReport.skipped(name=...)) are real
        # parameters — append their values after the positional ones so the
        # call arity matches the definition.
        for _kn, _kexpr in (getattr(node, 'kwargs', None) or []):
            actual_args.append(gen.lower_expr(_kexpr))
    # Only a REAL classmethod (`self._classmethod_names`, populated
    # from an explicit `@classmethod` decorator or the two dunders
    # Python makes implicit classmethods) gets the class-ref value
    # implicitly prepended as `cls`. This call-site shape
    # (`IdentExpr(ClassName).method(args)`) also covers the common
    # unbound-instance-method idiom used for pre-`super()`
    # cooperative-inheritance dispatch — e.g.
    # `Mailbox.__init__(self, path, factory, create)` (real code,
    # Lib/mailbox.py:634) or `IPv4Address.__eq__(self, other)` (real
    # code, Lib/ipaddress.py:1435) — where `method` is an ORDINARY
    # instance method and the caller is REQUIRED by Python semantics
    # to already pass `self` explicitly as `actual_args[0]`.
    # Unconditionally prepending `(ot, ov)` for every non-static
    # method (the historical behavior) double-counted `self` in that
    # case, producing a call with one extra argument ("too many
    # arguments to function ..."). `self._static_methods` no longer
    # needs an explicit branch here: a real staticmethod is never in
    # `_classmethod_names` either (the two sets are populated by
    # mutually-exclusive checks — see their construction beside
    # Pass 1b), so it already falls into the `else` (no-prepend)
    # branch, same end result as before for that case.
    if not _have_exp_u:
        if bare_mangled in gen._classmethod_names:
            arg_pairs = [(ot, ov)] + actual_args
        else:
            arg_pairs = actual_args
    # A call that omits a trailing DEFAULTED parameter (e.g.
    # `P.call(func)` where `P.call(func, args=None)`) must still pass
    # the full arity — P_call's C signature expects every param. Fill
    # the missing trailing args with None (0), mirroring how a missing
    # default is Python-`None` in the common self-host helper classes.
    _ptypes = (gen.func_param_types.get(_gmm_as_str(mangled))
               or gen.func_param_types.get(f"{struct_name}_{method}"))
    if _ptypes and len(arg_pairs) < len(_ptypes):
        # A slot with NO recorded default is required: CPython raises for
        # it, and the zero fill below bound it silently. Raise (by name
        # when the aligned candidate names resolve) before padding.
        _miss_u: list = []
        _cand_u2 = None
        _cands_u2 = gen._struct_method_signatures.get(_gmm_sms_key(struct_name, method))
        if _cands_u2 is not None and len(_cands_u2) == 1:
            _cand_u2 = _cands_u2[0]
        _names_u: list = []
        if _cand_u2 is not None:
            _names_u = _slot_param_names(_cand_u2)
            _recv_name_u = ''
            if _is_cm_u:
                _recv_name_u = 'cls'
            elif bare_mangled not in gen._static_methods:
                _recv_name_u = 'self'
            if _recv_name_u:
                _prefixed_u: list = []
                _prefixed_u.append(_recv_name_u)
                for _nu in _names_u:
                    _prefixed_u.append(_nu)
                _names_u = _prefixed_u
        _dflt_u: dict = {}
        _gpd_u = gen._func_param_defaults.get(mangled) or gen._func_param_defaults.get(f"{struct_name}_{method}") or []
        for _dpu in _gpd_u:
            if isinstance(_dpu, tuple) and len(_dpu) == 2:
                _dflt_u[_as_str(_dpu[0])] = _dpu[1]
        for _pad_i in range(len(arg_pairs), len(_ptypes)):
            if _gmm_as_str(_ptypes[_pad_i]) == '...':
                continue
            if _pad_i < len(_names_u):
                _nm_u = _gmm_as_str(_names_u[_pad_i])
                if _nm_u != '*' and _nm_u not in _dflt_u:
                    _miss_u.append(_nm_u)
        if _miss_u:
            gen._emit_call('void', '', 'mojo_raise_type_error',
                           [('char *', gen._intern_string(gimple_ctypes._c_escape(ggc._spread_missing_message(f"{struct_name}.{method}", _miss_u))))])
        for _pad_i in range(len(arg_pairs), len(_ptypes)):
            arg_pairs.append(('int64_t', gen._new_val('int64_t', '(int64_t)0')))
    _mret_api = None
    _mrt = getattr(gen, '_method_returns_generator', None)
    if _mrt:
        _mret_api = _mrt.get((struct_name, method))
    _mret_call_word = False
    if _mret_api is not None:
        ret_type = 'MojoGenerator *'
        # THE CALLEE'S EMITTED SIGNATURE IS A WORD, not a pointer. A method
        # whose body is `return cls._gen(...)` (A3) ends in
        # `mojo_gen_note_a3(handle, kind)`, which returns the handle as an
        # `int64_t`, so the definition is `int64_t m(...)`. Declaring the CALL
        # temp as `MojoGenerator *` made the assignment an implicit
        # int-to-pointer conversion gcc refuses ("invalid conversion in gimple
        # call", the c-analyzer `info.py` declaration family): call into a word
        # and cast, which is what the same call does on the class-value path.
        _mret_call_word = True
    # A `None`/bool LITERAL bound for a TAGGED-word parameter is boxed by kind
    # here exactly as the instance path boxes it (`_lower_struct_method_call`,
    # `_box_param_call_args` over `_method_param_names`). Without this the
    # argument reaches `_emit_call` as a bare word and its `mojo_unbox_plain`
    # strips the box it was given, so `A.m(True, None)` printed `1 0`. Only
    # the receiver-free shapes are boxed: a classmethod's prepended `cls` is
    # skipped (pnames exclude it), a staticmethod has no receiver at all. An
    # unbound instance call (`A.m(self, x)`) passes its explicit `self` as a
    # positional, which pnames do not carry, so it stays as it was.
    if _is_cm_u or bare_mangled in gen._static_methods:
        _bx_mkey = f"{struct_name}_{method}"
        _bx_mnames = (getattr(gen, '_method_param_names', None) or {}).get(_bx_mkey)
        if _bx_mnames is not None:
            _bx_head = arg_pairs[:1] if _is_cm_u else []
            arg_pairs = _bx_head + ginf._box_param_call_args(
                gen, _bx_mkey, arg_pairs[len(_bx_head):],
                _call_args_u, getattr(node, 'kwargs', None),
                _bx_mnames)
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        return gen._void_call(mangled, arg_pairs)
    if _mret_call_word:
        _w = gen._call_expr('int64_t', mangled, arg_pairs)
        t = gen._cast('MojoGenerator *', _w)
    else:
        t = gen._call_expr(ret_type, mangled, arg_pairs)
    if _mret_api is not None:
        gen._generator_var_api[t] = _mret_api
        gen._actual_types[t] = 'MojoGenerator *'
        # The method returned a freshly constructed generator: own it, so a
        # direct consumer of the result destroys it after draining (see
        # _generator_value_owned).
        gen._generator_value_owned[t] = True
    return ret_type, t


def _gm_api_via_mro(gen, struct_name, method):
    """(owner_struct, api) for `struct_name.method` resolved through the
    MRO, or None. The stack-switch pass registers a compiled async method
    under its DEFINING struct only, so an inherited protocol method
    (`CM(Deco, ACM)` calling `self.__aenter__()`, defined on ACM) misses
    the direct `(CM, method)` key and used to fall through to the
    unavailable-stub — silently wrong where CPython dispatches to the
    inherited method. Walks `_struct_bases` depth-first in declaration
    order (the same order `_merge_struct_inheritance` copies methods
    in); the first registered owner wins, which is the MRO answer for
    the single-inheritance protocol shapes this reaches."""
    _api = gen._generator_method_api.get((struct_name, method))
    if _api is not None:
        return (struct_name, _api)
    _bases_map = getattr(gen, '_struct_bases', None) or {}
    _seen = set()
    _seen.add(struct_name)
    _stack = []
    for _b in reversed(list(_bases_map.get(struct_name) or ())):
        _stack.append(_as_str(_b))
    while _stack:
        _cur = _stack.pop()
        if _cur in _seen:
            continue
        _seen.add(_cur)
        _api = gen._generator_method_api.get((_cur, method))
        if _api is not None:
            return (_cur, _api)
        for _b in reversed(list(_bases_map.get(_cur) or ())):
            _stack.append(_as_str(_b))
    return None


def _lmc_async_protocol_tag_dispatch(gen, node: gimple_ctypes.CallExpr, _recv_ot_raw: str, _recv_ov_raw, method: str, ot: str, ov):
    """Runtime-tag dispatch for `recv.__aenter__()` / `recv.__aexit__(...)`
    when the receiver's STATIC type owns no compiled protocol unit --
    the `async with self._recreate_cm():` shape, where the declared
    return type is the decorator base (which defines no protocol) but
    the runtime object is a subclass that does. One arm per struct
    whose MRO resolves the method (`_gm_api_via_mro`), selected on
    `mojo_read_type_tag_safe(recv)` -- the same keying the C++ backend's
    `_cpw_async_with` table uses, mirrored here for the stack-switch
    call path. No arm -> a catchable TypeError at run time, never a
    guessed pick and never the unavailable-stub.

    Restricted to the two protocol names with side-effect-free
    arguments (literals/names only, no kwargs): each arm re-lowers the
    argument expressions through `_lmc_generator_method`, which is
    exact for pure operands and would double-evaluate a call -- those
    keep the previous fall-through behaviour instead of being widened
    silently. The fabricated protocol calls `_async_with_stmts` emits
    (`__aenter__()` / `__aexit__(0, 0, 0)`) are exactly this shape."""
    if method != '__aenter__' and method != '__aexit__':
        return None
    if getattr(node, 'kwargs', None):
        return None
    for _a in (getattr(node, 'args', None) or []):
        for _n in _walk_ast(_a):
            if isinstance(_n, gimple_ctypes.CallExpr):
                return None
    _arms = []
    for _tname in sorted(gen.struct_field_types):
        _tname = _as_str(_tname)
        _hit = _gm_api_via_mro(gen, _tname, method)
        if _hit is not None:
            _arms.append((_tname, _hit[0], _hit[1]))
    if not _arms or len(_arms) > 64:
        return None
    if isinstance(ot, str) and gimple_ctypes.TypeLattice.ends_in_star(ot):
        _recv_word = gen._cast('int64_t', ov)
    elif gimple_ctypes.TypeLattice.is_int_word(ot):
        _recv_word = ov
    else:
        _recv_word = gen._cast('int64_t', ov)
    _tag = gen._call_expr('int64_t', 'mojo_read_type_tag_safe',
                          [('int64_t', _recv_word)])
    _h = gen._new_temp('MojoGenerator *')
    gen._cast_into(_h, 'MojoGenerator *', '0')
    _bb_done = gen._new_bb()
    for _tname, _owner, _api in _arms:
        _bb_arm = gen._new_bb()
        _bb_next = gen._new_bb()
        _eq = gen._new_temp('_Bool')
        gen._binop_into(_eq, _tag, '==',
                        str(gimple_exprtypes._struct_type_id(_tname)))
        gen._cond_goto(_eq, _bb_arm, _bb_next)
        gen._emit_label(_bb_arm)
        # An explicit cast, not _ensure_local: when the receiver is a
        # typed local of a DIFFERENT struct pointer (`self` is `CM *`,
        # the arm's owner is `ACM *`) _ensure_local reuses it uncast and
        # gcc rejects the incompatible-pointer assignment; the cast is
        # the bit-preserving reinterpretation the start ABI expects.
        _recv_typed = gen._cast(f"{_owner} *", ov)
        _rt, _rtext = _lmc_generator_method(
            gen, node, _api, _recv_ot_raw, _recv_ov_raw, method,
            f"{_owner} *", _recv_typed)
        gen._cast_into(_h, 'MojoGenerator *', _rtext)
        gen._goto(_bb_done)
        gen._emit_label(_bb_next)
    gen._emit_call('void', '', 'mojo_raise_type_error',
                   [('char *', gen._intern_string(gimple_ctypes._c_escape(
                       f"async with: the manager's runtime class has no compiled {method} method")))])
    gen._cast_into(_h, 'MojoGenerator *', '0')
    gen._emit_label(_bb_done)
    gen._generator_value_owned[_h] = True
    return 'MojoGenerator *', _h


def _lmc_generator_method(gen, node: gimple_ctypes.CallExpr, _gm_api, _recv_ot_raw: str, _recv_ov_raw, method: str, ot: str, ov) -> tuple[str, str]:
    """A call to a compiled generator METHOD: build the generator and record its API.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    # A compiled @staticmethod GENERATOR has NO receiver slot: its start
    # signature's slot 0 is the method's first REAL parameter, so
    # prepending the class-ref here (which every other receiver-carrying
    # generator method needs) is a wrong-arity call. The api entry's
    # `receiver` key — fire_compiler.method_receiver_kind's verdict,
    # recorded at registration — is the authority; a MISSING key is
    # refused rather than guessed, because guessing wrong here is a
    # silent argument shift.
    from mojo.backend_gimple.cpp_core import _MISSING
    _gm_rcv = _gm_api.get('receiver', _MISSING)
    if _gm_rcv is _MISSING:
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            f"generator method {method!r} has no recorded `receiver` in "
            "its api entry, so its call arity cannot be determined")
    # The receiver pair (empty for a staticmethod) is computed FIRST, so a
    # `**dict` spread can be bound by name below BEFORE any argument is
    # lowered: the binder lowers each argument itself, exactly once, and
    # lowering the spread operand here as a positional pair would put the
    # dict into the `*args` pack (and leave the `**kw` slot null).
    _gm_recv_pairs: list = []
    if _gm_rcv == '':
        pass
    # A compiled @classmethod GENERATOR's start function declares its
    # receiver slot as an opaque, never-read int64_t `cls` placeholder
    # (see gimple_cpp_async.py's param_ctypes cls handling — the unit
    # resolves every `cls.<...>` access purely by NAME, never by
    # reading the value). Slot 0 of a registered generator-method
    # start signature is 'int64_t' exactly when the method is such a
    # classmethod (an ordinary `self` generator's slot 0 is the real
    # `{Struct} *`; gimple_cpp_async refuses any other first param).
    # When the receiver ALSO lowered to a SCALAR (the `cls.split(data)`
    # shape inside another classmethod: `cls` is a plain int64_t C
    # parameter), pass that raw pair straight through. Passing the
    # post-resolution pair instead would coerce the struct-POINTER-
    # tagged type into the int64_t slot via
    # _ensure_local('{Struct} *', 'cls') — materializing a
    # `{Struct} *`-declared temp from an int64_t scalar ("assignment
    # to '_Extra *' from 'int64_t' makes pointer from integer without
    # a cast", zipfile's _Extra.strip calling cls.split(data)). A
    # class-level call (`Widget.make_range(...)`) already lowers its
    # receiver to int64_t so this swap is a no-op there, and a genuine
    # instance receiver (`obj.split(data)`) keeps the struct-pointer
    # pair below, whose ptr->int64_t coercion is legal C.
    elif (gimple_ctypes.TypeLattice.is_int_word(_recv_ot_raw)
          and _gm_api.get('params')
          and gimple_ctypes.TypeLattice.is_word(_gm_api['params'][0])):
        _gm_recv_pairs = [('int64_t', _recv_ov_raw)]
    else:
        _gm_recv_pairs = [(ot, ov)]
    # A call-site `**dict` spread is not a positional argument: bind it by
    # parameter NAME with the by-name binder, exactly as the free-function
    # generator-start path does (`_emit_generator_start_call`). This arm
    # used to lower every argument positionally, so the spread dict rode
    # into the `*args` pack and the `**kw` slot was left null (`g.gen(2,
    # 3, **{"a": 1})` on a star-slotted generator method). The binder's
    # slots EXCLUDE the receiver (prepended below, as for any direct
    # call), so the api's star/kwargs slot indices — recorded in start-
    # signature order, receiver first — shift by one when a receiver pair
    # is present, and the star spellings are stripped from the names (one
    # name per NAMED slot). A decline falls through to the positional
    # path unchanged; the binder decides before lowering anything.
    if ggc._call_has_double_star_spread(node):
        _gm_exp_b = list(gen.func_param_types.get(f"{_gm_api['base']}_start", []))
        _gm_kw_b = _gm_api.get('kwargs_slot')
        _gm_kw_b = -1 if _gm_kw_b is None else _gm_kw_b
        _gm_star_b = _gm_api.get('star_slot')
        _gm_star_b = -1 if _gm_star_b is None else _gm_star_b
        # One name per NAMED slot, receiver first: exclude the star slots
        # by INDEX as well as by '*' spelling — a C++-path method api
        # records bare names (`['self', 'n', 'xs', 'kw']`), which the
        # spelling test alone would bind as ordinary parameters. The
        # index exclusion applies only to a slot-aligned name list.
        _gm_pnames_b = list(_gm_api.get('param_names') or [])
        _gm_aligned_b = len(_gm_pnames_b) == len(_gm_exp_b)
        _gm_bind_names = []
        for _gb_i in range(len(_gm_pnames_b)):
            _gb_pn = _gmm_as_str(_gm_pnames_b[_gb_i])
            if _gb_pn.startswith('*'):
                continue
            if _gm_aligned_b and _gm_star_b >= 0 and _gb_i == _gm_star_b:
                continue
            if _gm_aligned_b and _gm_kw_b >= 0 and _gb_i == _gm_kw_b:
                continue
            _gm_bind_names.append(_gb_pn)
        if _gm_recv_pairs:
            _gm_exp_b = _gm_exp_b[1:]
            _gm_bind_names = _gm_bind_names[1:]
            if _gm_kw_b >= 0:
                _gm_kw_b -= 1
            if _gm_star_b >= 0:
                _gm_star_b -= 1
        _gm_dflts_b = (gen._func_param_defaults.get(f"{_gm_api['base']}_start")
                       or _gm_api.get('defaults') or [])
        _gm_spread_pairs = ggc._try_lower_call_with_dict_spreads(
            gen, node, f"{_gm_api['base']}_start", method,
            _gm_exp_b, _gm_dflts_b, _gm_bind_names,
            kwslot=_gm_kw_b, for_generator_start=True, star_slot=_gm_star_b)
        if _gm_spread_pairs is not None:
            # The binder owns the pack and the dict slots; the positional
            # packing below must NOT run again (it would fold them into a
            # new list and leave the start call short).
            all_args = _gm_recv_pairs + _gm_spread_pairs
            t = gen._call_expr('MojoGenerator *', f"{_gm_api['base']}_start", all_args)
            gen._generator_var_api[t] = _gm_api
            gen._generator_value_owned[t] = True
            return 'MojoGenerator *', t
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    all_args = _gm_recv_pairs + arg_pairs
    # Pad missing trailing params with keyword args / real
    # defaults — see the identical free-function generator-call
    # padding in _lower_call's `fname_raw in self._generator_api`
    # branch for the full rationale (same root cause: a keyword
    # or defaulted argument was silently dropped, producing "too
    # few arguments to function '<base>_start'"). `self` occupies
    # slot 0 here, so padding starts from `all_args`, not
    # `arg_pairs`.
    _gm_kwargs = getattr(node, 'kwargs', []) or []
    _gm_expected = gen.func_param_types.get(f"{_gm_api['base']}_start", [])
    # `*args` callee: pad the fixed slots (self included) up to its slot,
    # then pack the positionals from there on -- see
    # ggc._emit_generator_start_call, which this mirrors.
    _gm_star = gen._generator_star_slot(_gm_api, node)
    _gm_nfixed = _gm_star if _gm_star is not None else len(_gm_expected)
    # The call's keyword arguments are lowered ONCE here, into a name-keyed
    # dict the pre-pack padding and the post-pack `**kw` fill both consume
    # from (see the free-function twin in `_emit_generator_start_call`).
    # Explicit loop, NOT `{kn: gen.lower_expr(ke) for kn, ke in
    # _gm_kwargs}` — the comprehension's tuple-unpacked key `kn`
    # erases to int64_t (the pointer-decimal key trap) and the
    # comprehension itself is the documented self-host hazard.
    _gm_kwarg_dict = {}
    for _gm_kn, _gm_ke in _gm_kwargs:
        _gm_kwarg_dict[_gmm_as_str(_gm_kn)] = gen.lower_expr(_gm_ke)
    _gm_padded = False
    if _gm_expected and len(all_args) < _gm_nfixed:
        _gm_padded = True
        _gm_kwarg_values = list(_gm_kwarg_dict.values())
        _gm_pnames = _gm_api.get('param_names') or []
        _gm_dflts = gen._func_param_defaults.get(f"{_gm_api['base']}_start", [])
        while len(all_args) < _gm_nfixed:
            # The callee's own `**kwargs` slot (receiver included in the
            # index): pack every keyword into a MojoDict, an empty one
            # when there are none -- see ggc._emit_generator_start_call.
            if _gm_api.get('kwargs_slot') is not None and len(all_args) == _gm_api['kwargs_slot']:
                all_args.append(('MojoDict *', ggc._pack_kwargs_dict(gen, _gm_kwarg_dict)))
                _gm_kwarg_dict = {}
                _gm_kwarg_values = []
                continue
            # A keyword argument binds to the slot of its own NAME, not the
            # next free slot in sequence (the free-function twin in
            # emit_calls got this right; the method twin popped values in
            # dict order, so `obj.m(commands='yo')` landed in the first
            # omitted positional slot).
            _gm_pos = len(all_args)
            if (_gm_kwarg_dict and len(_gm_pnames) == len(_gm_expected)
                    and _gm_pos < len(_gm_pnames)
                    and _gm_pnames[_gm_pos] in _gm_kwarg_dict):
                _gm_kv = _gm_kwarg_dict[_gm_pnames[_gm_pos]]
                all_args.append(_gm_kv)
                if _gm_kv in _gm_kwarg_values:
                    _gm_kwarg_values.remove(_gm_kv)
                continue
            if _gm_kwarg_values and not (_gm_kwarg_dict and len(_gm_pnames) == len(_gm_expected)):
                all_args.append(_gm_kwarg_values.pop(0))
                continue
            # -1 shifts BOTH the total-param count and the missing
            # slot index past `self`: `self` occupies slot 0 in
            # all_args but has no entry in param_defaults (defaults
            # are keyed by the ORIGINAL Python params, which exclude
            # `self`). The shared helper applies the trailing-run
            # offset — plain `_gm_dflts[_pos]` indexing missed every
            # time once a leading required non-self param exists
            # (`def m(self, n, step=2)` called as `obj.m(5)` padded
            # step with 0 instead of 2).
            _pos = len(all_args) - 1
            _dv = gimple_exprtypes._trailing_default_at(
                _gm_dflts, _gm_nfixed - 1, _pos)
            if _dv is not None:
                all_args.append(ggc._default_expr_to_pair(gen, _dv))
            else:
                all_args.append(('int', '0'))
    if _gm_star is not None:
        all_args = gen._pack_generator_star_args(all_args, _gm_star)
    # Post-pack fill, mirroring `_emit_generator_start_call`: slots
    # between the pack and the `**kw` dict slot (keyword-only params
    # after `*args`), then the dict slot itself (an empty dict when no
    # keyword remains). Without it a star-slotted generator method
    # called without a spread was one argument short at the start call.
    # When the pre-pack padding ran, it consumed keyword values by
    # position, so the dict entries no longer name their unconsumed
    # remainder reliably: filled slots then take defaults only and the
    # dict is empty, rather than binding a value twice.
    _gm_kwslot_post = _gm_api.get('kwargs_slot')
    if _gm_expected and _gm_kwslot_post is not None and len(all_args) <= _gm_kwslot_post:
        _gm_pnames_post = list(_gm_api.get('param_names') or [])
        _gm_dflts_post = list(gen._func_param_defaults.get(f"{_gm_api['base']}_start", []) or [])
        if not _gm_dflts_post:
            _gm_dflts_post = list(_gm_api.get('defaults') or [])
        _gm_dflt_by_name = {}
        for _gd2 in _gm_dflts_post:
            if isinstance(_gd2, tuple) and len(_gd2) == 2:
                _gm_dflt_by_name[_gmm_as_str(_gd2[0])] = _gd2[1]
        while len(all_args) < _gm_kwslot_post:
            _pos = len(all_args)
            _pname2 = (_gmm_as_str(_gm_pnames_post[_pos])
                       if _pos < len(_gm_pnames_post) else '')
            if not _gm_padded and len(_pname2) > 0 and _pname2 in _gm_kwarg_dict:
                all_args.append(_gm_kwarg_dict.pop(_pname2))
                continue
            _dv2 = _gm_dflt_by_name.get(_pname2) if len(_pname2) > 0 else None
            if _dv2 is not None:
                all_args.append(ggc._default_expr_to_pair(gen, _dv2))
            else:
                all_args.append(('int', '0'))
        if len(all_args) == _gm_kwslot_post:
            if _gm_padded:
                all_args.append(('MojoDict *', ggc._pack_kwargs_dict(gen, {})))
            else:
                all_args.append(('MojoDict *', ggc._pack_kwargs_dict(gen, _gm_kwarg_dict)))
    t = gen._call_expr('MojoGenerator *', f"{_gm_api['base']}_start", all_args)
    gen._generator_var_api[t] = _gm_api
    # Fresh construction: own the handle, so a direct consumer destroys it
    # after draining (see _generator_value_owned).
    gen._generator_value_owned[t] = True
    return 'MojoGenerator *', t


def _lmc_native_future_api(gen, node: gimple_ctypes.CallExpr, func, method: str, ot: str, ov) -> tuple[str, str] | None:
    """The asyncio Future / Event methods under the stack-switch coroutine runtime.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    _fut_sn = (gimple_exprtypes._struct_name_of(ot)
               if isinstance(ot, str) and gimple_ctypes.TypeLattice.ends_in_star(ot) else None)
    _fut_user_method = bool(
        _fut_sn and _fut_sn in gen.struct_field_types
        and method in (gen.struct_field_types.get(_gmm_as_str(_fut_sn)) or ()))
    # A container receiver's `.set()` / `.clear()` is dict/set/list
    # mutation, never an Event op. `ot` is often just `int64_t` for a
    # boxed module global (e.g. gimple_gen_coro.py's own `_PARAM_NAMES:
    # dict = {}` / `_TASK_VARS: set = set()`), so also consult the
    # semantic type of a bare-name / `self.`-field receiver — otherwise
    # `_PARAM_NAMES.clear()` lowered to `__mojo_event_clear` and the
    # next `_PARAM_NAMES[k] = v` hit a wrecked handle (SIGBUS in
    # `mojo_dict_set_int`, only under MOJO_NO_SHIM=1).
    _fut_recv_sem = ot
    _fut_recv_obj = getattr(func, 'obj', None)
    if (not isinstance(_fut_recv_sem, str)
            or not (gimple_ctypes.TypeLattice.is_set(_fut_recv_sem) or gimple_ctypes.TypeLattice.is_dict(_fut_recv_sem) or gimple_ctypes.TypeLattice.is_list(_fut_recv_sem))):
        if isinstance(_fut_recv_obj, gimple_ctypes.IdentExpr):
            _fut_recv_sem = (_elem_name(gen.var_types.get(_fut_recv_obj.name))
                             or gen._global_var_types.get(_fut_recv_obj.name)
                             or _fut_recv_sem)
        elif (isinstance(_fut_recv_obj, gimple_ctypes.MemberExpr)
              and isinstance(_fut_recv_obj.obj, gimple_ctypes.IdentExpr)
              and _fut_recv_obj.obj.name == 'self'
              and gen._current_struct_name):
            _fut_recv_sem = (gen.struct_field_types.get(_gmm_as_str(gen._current_struct_name), {})
                             .get(_fut_recv_obj.member) or _fut_recv_sem)
    _fut_container_recv = (isinstance(_fut_recv_sem, str)
                           and (gimple_ctypes.TypeLattice.is_set(_fut_recv_sem) or gimple_ctypes.TypeLattice.is_dict(_fut_recv_sem) or gimple_ctypes.TypeLattice.is_list(_fut_recv_sem)))
    if not _fut_user_method and not _fut_container_recv:
        if method == 'create_future' and not node.args:
            return 'int64_t', gen._call_expr('int64_t', '__mojo_future_new', [])
        if method in ('Future', 'Event') and not node.args:
            shim = '__mojo_event_new' if method == 'Event' else '__mojo_future_new'
            return 'int64_t', gen._call_expr('int64_t', shim, [])
        if method in ('set', 'clear') and not node.args:
            shim = '__mojo_event_set' if method == 'set' else '__mojo_event_clear'
            gen._emit_call('void', '', shim, [('int64_t', ov)])
            return 'void', ''
        if method == 'is_set' and not node.args:
            return 'int64_t', gen._call_expr('int64_t', '__mojo_event_is_set', [('int64_t', ov)])
        if method == 'done' and not node.args:
            return 'int64_t', gen._call_expr('int64_t', '__mojo_future_done', [('int64_t', ov)])
        if method == 'result' and not node.args:
            return 'int64_t', gen._call_expr('int64_t', '__mojo_future_result', [('int64_t', ov)])
        if method == 'set_result' and len(node.args) == 1:
            # `set_result(None)` carries a 0 payload; the awaiting
            # coroutine reads it back via __mojo_future_result. _emit_call
            # runs the backend's standard →int64_t arg coercion (the same
            # path the shim's registered int64_t param type drives on the
            # async side).
            _at, _av = gen.lower_expr(node.args[0])
            gen._emit_call('void', '', '__mojo_future_set_result',
                           [('int64_t', ov), (_at, _av)])
            return 'void', ''
        if method == 'set_exception' and len(node.args) == 1:
            _ea = node.args[0]
            _ename = None
            _emsg = None
            if (isinstance(_ea, gimple_ctypes.CallExpr)
                    and isinstance(_ea.func, gimple_ctypes.IdentExpr)):
                _ename = _ea.func.name
                if len(_ea.args) == 1 and isinstance(_ea.args[0], gimple_ctypes.StringLiteral):
                    _emsg = _ea.args[0]
            elif (isinstance(_ea, gimple_ctypes.IdentExpr)
                  and _ea.name[:1].isupper()
                  and (_ea.name.endswith('Error') or _ea.name.endswith('Exception'))):
                _ename = _ea.name
            _tag = gen._exc_type_id(_ename) if _ename else 0
            if _emsg is not None:
                _mt, _mv = gen.lower_expr(_emsg)
            else:
                _mt, _mv = 'char *', '(char *)""'
            gen._emit_call('void', '', '__mojo_future_set_exception',
                           [('int64_t', ov), ('int64_t', str(_tag)), (_mt, _mv)])
            return 'void', ''
        if method == 'exception' and not node.args:
            return 'int64_t', gen._call_expr('int64_t', '__mojo_future_exception', [('int64_t', ov)])
        if method == 'cancel' and not node.args:
            return 'int64_t', gen._call_expr('int64_t', '__mojo_future_cancel', [('int64_t', ov)])
        if method == 'cancelled' and not node.args:
            return 'int64_t', gen._call_expr('int64_t', '__mojo_future_cancelled', [('int64_t', ov)])
        if method == 'set_running_or_notify_cancel' and not node.args:
            return 'int64_t', gen._call_expr(
                'int64_t', '__mojo_future_set_running_or_notify_cancel', [('int64_t', ov)])
        if method == 'add_done_callback' and len(node.args) == 1:
            _ct, _cv = gen.lower_expr(node.args[0])
            _tag = gen._future_done_callback_kind_tag(_ct)
            gen._emit_call('void', '', '__mojo_future_add_done_callback',
                           [('int64_t', ov), (_ct, _cv), ('int64_t', str(_tag))])
            return 'void', ''
        if method == 'remove_done_callback' and len(node.args) == 1:
            _ct, _cv = gen.lower_expr(node.args[0])
            _tag = gen._future_done_callback_kind_tag(_ct)
            return 'int64_t', gen._call_expr('int64_t', '__mojo_future_remove_done_callback',
                                             [('int64_t', ov), (_ct, _cv), ('int64_t', str(_tag))])
    return None


def _is_struct_module_call(gen, func) -> bool:
    """`struct.<fn>(...)` that `_lower_struct_module_call` claims: the bare
    `struct` module name (not shadowed by a local) and one of the module's
    own functions. The single predicate for that claim: `_lmc_name_receiver`
    gates the static lowering on it, and the dynamic receiver split in
    `_lower_method_call` must step aside for exactly the same calls. Were
    they to disagree, the split would wrap the static call in a runtime tag
    test and join its `MojoList *` result into an int64_t word, losing the
    result's element type and per-slot kinds (`t[0]` read a float's bits)."""
    return (isinstance(func, gimple_ctypes.MemberExpr)
            and isinstance(func.obj, gimple_ctypes.IdentExpr)
            and func.obj.name == 'struct'
            and func.member in gimple_ctypes._STRUCT_MODULE_FN_RETVALS
            and func.obj.name not in gen.var_types)


def _lmc_name_receiver(gen, node: gimple_ctypes.CallExpr, func) -> tuple[str, str] | None:
    """`name.method(...)` where the receiver is a plain name: a module, a class, or a known variable.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    module_name = func.obj.name
    method_name = func.member
    # The CANONICAL module behind an aliased spelling (`import re as _re`):
    # the compile-time module arms below key on it, so `_re.compile(...)`
    # reaches the runtime-re lowering instead of an extern symbol nothing
    # defines (`_re_compile_2dbb98`, measured undefined in the argparse
    # dylib TU). `module_name` itself stays raw: the self-host sibling arm
    # below keys on the alias spelling.
    _canon_mod = module_name
    _mod_entry = gen.imported_symbols.get(module_name) if isinstance(getattr(gen, 'imported_symbols', None), dict) else None
    if isinstance(_mod_entry, dict):
        _canon_mod = _as_str(_mod_entry.get('module') or module_name) or module_name

    # `struct` module (binary pack/unpack). Guarded so a local variable
    # named `struct` (or a real Mojo `struct` type used as a value)
    # can't be hijacked: `struct` must not be a known local/param. The
    # name set IS the shared return-type table (see
    # mojo/middle/types.py) — the lowering's gate and the type estimator's
    # rows are one dict, so a method this branch accepts can never be one
    # `_quick_type` answers `int64_t` for. Keyword arguments are NOT
    # excluded here: `_struct_bind_args` binds the three names CPython
    # accepts and raises CPython's TypeError for the rest, which is both
    # correct and strictly better than letting the call fall through to
    # the generic receiver dispatch (that answered `0`).
    if _is_struct_module_call(gen, func):
        return _lower_struct_module_call(gen, node, method_name)

    # Self-hosting bootstrap: a module-qualified call to one of this
    # compiler's OWN extracted sibling backend modules'
    # (`import gimple_gen_calls as ggc` etc.) top-level functions —
    # `ggc._lower_call(self, node)`, `gmg.gen_module_impl(self, stmts)`,
    # `ginf._dedup_variadic_externs(parts)`, …. The function-extraction
    # refactor turned ~300 former GimpleGen methods into thin
    # `return <alias>.<impl>(self, ...)` delegates; without this the
    # `<alias>` module handle is an opaque int64_t and every one of
    # those calls stubbed to 0, so the self-hosted `compile_to_gimple`
    # returned an empty `.ci`. Resolve to the same mangled C symbol a
    # bare-name call would use (the `ast_rewriter.rewrite` special case
    # below is the original, hand-written instance of this — now
    # generalized). Gated to this compiler's own `gimple*.py` sources
    # so it can never intercept a real stdlib module method.
    if _selfhost_sibling_member_kind(gen, module_name, method_name) is not None:
        # Pin the member's home to the sibling module the alias names AND
        # register the member itself, so bare-name resolution below can
        # qualify it even when that module is compiled later in a cycle
        # (emit_infra <-> emit_stmts) and the member is not yet present
        # in this gen's flat func_param_types/func_return_types tables.
        # Without the member registration, the re-dispatch resolves to
        # an unqualified bare symbol and emits a weak "unavailable in
        # compiled mode" stub while the real definition is emitted under
        # its qualified mangled name. The steps are shared with the
        # generic module-qualified branch — see
        # `_register_sibling_module_member`'s own docstring for why
        # `_note_own_func_home` alone is not enough.
        _register_sibling_module_member(gen, module_name, method_name)
        _sibling_member_decl(gen, module_name, method_name)
        # A LOCAL of the member's own name (`label` the parameter beside
        # `build.label(gen, label, ...)`) would answer the bare name: the
        # re-dispatched call became a call THROUGH the local, a function-pointer
        # call on a string (`mojo_fnptr_call_3(label, gen, label, hint)`), and
        # every compiled `while`/`for`/`if` jumped to a heap address. The
        # module-qualified C symbol names the member without the bare name.
        _sib_callee = method_name
        if method_name in gen.var_types:
            _sib_csym = register_module_member_value(gen, module_name, method_name)
            if _sib_csym is not None:
                _sib_callee = _as_str(_sib_csym[0])
        # Re-dispatch as a BARE-name call: the alias qualifier is a
        # Python-import artifact only. `_lower_call` owns struct-ctor
        # allocation, default-argument padding, keyword ordering and
        # vararg packing (and falls through to `_lower_named_call` for a
        # plain function) — none of which a hand-rolled call here would
        # get right (the sibling impls have many defaulted params, and
        # re-exported AST-node types register a `Name *` return type
        # that would otherwise look like a function).
        _bare_node = gimple_ctypes.CallExpr(
            func=gimple_ctypes.IdentExpr(
                name=_sib_callee, line=getattr(node, 'line', 0)),
            args=list(node.args),
            kwargs=list(getattr(node, 'kwargs', None) or []))
        return gen._lower_call(_bare_node)

    # Check if this is a known module method
    if (module_name == 'os' and method_name in ('fspath', 'fsdecode') and len(node.args) == 1
            and not getattr(node, 'kwargs', None)):
        # `os.fspath(p)` of a str / bytes path is the path itself (a path-like object's
        # `__fspath__` is not modelled); evaluated once, type kept.
        return gen.lower_expr(node.args[0])
    # `gettext.gettext(msg)` / `gettext.ngettext(s, p, n)` (module-qualified
    # twin of emit_calls' bare arm): identity with no catalog loaded. Gated
    # off when this TU compiled gettext itself, so real definitions answer.
    _gt_mod = _as_str(gen.imported_symbols.get(module_name, {}).get('module') or module_name)
    if (_gt_mod.lstrip('.') == 'gettext'
            and method_name in ('gettext', 'dgettext', 'pgettext',
                                  'ngettext', 'dngettext', 'npgettext')
            and 'gettext' not in (getattr(gen, '_compiled_modules', None) or ())):
        return ggc._lower_gettext_call(gen, node, method_name)
    if _canon_mod == 're' and method_name == 'escape' and len(node.args) == 1:
        # re.escape(p) — escape regex metacharacters so `p` can be embedded
        # as a literal in a larger pattern. Previously there was NO
        # lowering at all, so the call fell to the generic
        # scalar-receiver stub (`int64_t.escape() stubbed`) and returned
        # 0: every `rf'\b{re.escape(name)}\b'` pattern silently lost the
        # name it was supposed to anchor on (16 sites across this
        # backend, e.g. _emit_stdlib_import_externs' qualified-symbol
        # rename and _find_generic_source's struct/generic scans).
        arg_type, arg_val = gen.lower_expr(node.args[0])
        arg_type, arg_val = 'char *', _text_arg(gen, arg_type, arg_val)
        t = gen._call_expr('char *', 'mojo_re_escape', [(arg_type, arg_val)])
        return 'char *', t
    if _canon_mod == 're' and method_name in ('compile', 'match', 'search', 'fullmatch', 'findall', 'finditer', 'split') \
            and not getattr(node, 'kwargs', None) and node.args:
        return _lower_re_module_call(gen, node, method_name)
    if _canon_mod == 're' and method_name == 'sub':
        # re.sub(pattern, repl, src[, count][, flags]): repl is a replacement
        # STRING or a CALLBACK — CPython calls a callback with the MATCH
        # object. Route EVERY form through the run-time pattern-HANDLE path
        # (`mojo_re_compile` + `mojo_re_call(pat, "sub", ...)` -> `_re_sub`),
        # the one entry `pat.sub(cb, subj)` already takes: `_re_sub` both
        # expands the template (backreferences, `\g<name>`) and honours
        # `count`, which the old static-table / POSIX string arms did not.
        # The handle engine compiles the full Python `re` syntax
        # (fire_re_engine.inc), a superset of what the compile-time folding
        # and POSIX regcomp offered, so routing through it loses no pattern
        # the old arms accepted.
        if len(node.args) >= 3:
            repl_arg = node.args[1]
            src_type, src_val = gen.lower_expr(node.args[2])
            pat_t, pat_v = gen.lower_expr(node.args[0])
            if gimple_ctypes.TypeLattice.is_bytes(pat_t):
                h = gen._call_expr('int64_t', 'mojo_re_compile_bytes',
                                   [('MojoBytes *', pat_v), ('int64_t', '0')])
            else:
                pat_s = _text_arg(gen, pat_t, pat_v)
                h = gen._call_expr('int64_t', 'mojo_re_compile',
                                   [('char *', pat_s), ('int64_t', '0')])
            # Collect any trailing count: positional args[3:] (CPython's
            # `count`, then `flags`) and a `count=` keyword. The runtime
            # reads the first trailing word as `count` and ignores the rest,
            # so passing `flags` through is harmless.
            extra_args = list(node.args[3:])
            for _kn, _kv in (getattr(node, 'kwargs', None) or []):
                if _kn == 'count':
                    extra_args.append(_kv)
            lst = gen._call_expr('MojoList *', 'mojo_list_new', [])
            repl_t, repl_v = gen.lower_expr(repl_arg)
            for at, av in ((repl_t, repl_v), (src_type, src_val)) + tuple(
                    gen.lower_expr(a) for a in extra_args):
                w = _re_word_of(gen, at, av)
                gen._void_call('mojo_list_append_int',
                               [('MojoList *', lst), ('int64_t', w)])
            kw = gen._new_val('MojoDict *', gen._container_null('MojoDict'))
            r = gen._call_expr('int64_t', 'mojo_re_call',
                               [('int64_t', h),
                                ('char *', gen._intern_string('sub')),
                                ('MojoList *', lst), ('MojoDict *', kw)])
            if gimple_ctypes.TypeLattice.is_bytes(src_type):
                return 'MojoBytes *', gen._coerce_to_type('int64_t', 'MojoBytes *', r)
            if gimple_ctypes.TypeLattice.is_word(src_type):
                gen._word_mark_dyn(r)
                return 'int64_t', r
            return 'char *', gen._coerce_to_type('int64_t', 'char *', r)

    # shlex.join(iterable) — a *module-level* function (one arg: the
    # iterable), not a string method. Without this, `func.obj` being
    # the opaque, unresolved `shlex` module reference (an untyped
    # global that defaults to 0/NULL) fell through to the generic
    # char*.join() dispatch below, treating the module reference
    # itself as the separator string — `mojo_str_join(NULL, parts)`
    # returns "" unconditionally regardless of `parts`, silently
    # dropping every element. See
    # CODEGEN_map_over_untyped_param_arg (the `shlex.join(map(str,
    # args))` repro this surfaced in) — mojo_shlex_join is a real
    # runtime helper (space-joins its parts, POSIX-quoting each one
    # via shlex.quote's own rule) rather than reusing str.join's
    # separator-based mojo_str_join with a wrong/absent separator.
    if module_name == 'shlex' and method_name == 'join' and len(node.args) == 1:
        arg_type, arg_val = gen.lower_expr(node.args[0])
        # DESIGN.html R1: shared with all()/any()/enumerate()/
        # str.join()/bytes.join() - see _materialize_as_list.
        arg_val = gen._materialize_as_list(arg_type, arg_val)
        t = gen._call_expr('char *', 'mojo_shlex_join', [('MojoList *', arg_val)])
        return 'char *', t

    # textwrap.dedent(text): a pure string function with no compiled `textwrap` behind
    # it (the module is not in the binary, so the call raised NotImplementedError at
    # run time: c_common/tables.py runs it at import, in `ColumnSpec.REGEX`).
    if module_name == 'textwrap' and method_name == 'dedent' and len(node.args) == 1:
        arg_type, arg_val = gen.lower_expr(node.args[0])
        # The argument's lowered type is not always `char *`: a name bound by
        # iterating a tuple of strings is an int64_t box holding the pointer
        # (elaborate.py's `for _src in (module_src, template_src)`). Passing the
        # box as `char *` is a gcc "makes pointer from integer" error, so convert
        # the representation explicitly.
        arg_val = _text_arg(gen, arg_type, arg_val)
        t = gen._call_expr('char *', 'mojo_textwrap_dedent', [('char *', arg_val)])
        return 'char *', t

    # textwrap.indent(text, prefix[, predicate]): the sibling of `dedent` above,
    # missing for the same reason (no compiled `textwrap`). c_parser/_regexes.py
    # calls it at import (`text = textwrap.indent(text, indent)`), and with no
    # arm the call fell to the unresolved-module stub, leaving `text` an opaque
    # word whose later attribute read raised `AttributeError` at startup.
    # CPython's third argument is a PREDICATE; the runtime helper implements
    # only the default `line.strip()` rule, so a call that passes a predicate
    # (positionally or as `predicate=`) is refused here rather than silently
    # getting the default one.
    if module_name == 'textwrap' and method_name == 'indent' and 2 <= len(node.args) <= 3:
        if len(node.args) > 2 or getattr(node, 'kwargs', None):
            raise RuntimeError(
                'textwrap.indent(..., predicate) is not supported by the '
                'compiled backend: only CPython\'s default predicate is '
                'implemented (runtime mojo_textwrap_indent)')
        arg_type, arg_val = gen.lower_expr(node.args[0])
        arg_val = _text_arg(gen, arg_type, arg_val)
        pre_type, pre_val = gen.lower_expr(node.args[1])
        pre_val = _text_arg(gen, pre_type, pre_val)
        t = gen._call_expr('char *', 'mojo_textwrap_indent',
                           [('char *', arg_val), ('char *', pre_val)])
        return 'char *', t

    # `logging`: a diagnostics SHIM (see runtime/fire_runtime.c's block
    # comment). The module is not compiled into a built program, so every
    # `logging.X` used to be an attribute read on the unresolved module marker
    # (0) — `AttributeError: getLogger` at import
    # (Tools/c-analyzer/c_common/logging.py:9). One shared logger handle, one
    # process-wide level (WARNING), `warning`+ to stderr, handlers/formatters
    # accepted and ignored. Level differences are carried here because they
    # are the only per-call fact the runtime needs.
    if module_name == 'logging':
        if method_name == 'getLogger':
            if node.args:
                _lg_at, _lg_av = gen.lower_expr(node.args[0])
                _lg_av = _text_arg(gen, _lg_at, _lg_av)
            else:
                _lg_av = gen._new_val('char *', gen._intern_string(''))
            _lg_t = gen._call_expr('int64_t', 'mojo_logging_get_logger',
                                   [('char *', _lg_av)])
            return 'int64_t', _lg_t
        if method_name in ('StreamHandler', 'FileHandler', 'Formatter',
                           'Handler', 'NullHandler', 'Filter'):
            # No handler model: the constructor's arguments are evaluated for
            # their side effects and the handle is a plain word. `setLevel` /
            # `addHandler` on it are the no-op arms of the logger shim.
            for _lg_a in node.args:
                gen.lower_expr(_lg_a)
            for _lg_kn, _lg_kv in (getattr(node, 'kwargs', None) or []):
                gen.lower_expr(_lg_kv)
            return 'int64_t', gen._new_val('int64_t', '0')
        if method_name == 'basicConfig':
            # `level=` sets the shared threshold; every other keyword
            # (filename/stream/format/handlers/...) is accepted and ignored.
            _lg_lvl = None
            for _lg_a in node.args:
                gen.lower_expr(_lg_a)
            for _lg_kn, _lg_kv in (getattr(node, 'kwargs', None) or []):
                _lg_kt, _lg_kv2 = gen.lower_expr(_lg_kv)
                if _lg_kn == 'level':
                    _lg_lvl = gen._to_int64(_lg_kt, _lg_kv2)
            if _lg_lvl is not None:
                gen._rt_void('mojo_logging_set_level', ['1', _lg_lvl])
            return _mutator_none_value(gen)
        if method_name in ('addLevelName', 'disable', 'captureWarnings',
                           'shutdown', 'setLoggerClass'):
            for _lg_a in node.args:
                gen.lower_expr(_lg_a)
            for _lg_kn, _lg_kv in (getattr(node, 'kwargs', None) or []):
                gen.lower_expr(_lg_kv)
            # `captureWarnings` answers the PREVIOUS setting (a bool), not
            # None; its previous-value answer stays stubbed at 0, every
            # other name here genuinely returns None.
            if method_name == 'captureWarnings':
                return 'int', gen._new_val('int', '0')
            return _mutator_none_value(gen)
        _lg_lvl = _LOGGING_MODULE_LEVELS.get(method_name)
        if _lg_lvl is not None:
            # `logging.warning("...")` and friends: the same emit through the
            # shared root handle.
            _lg_msg = gen._new_val('char *', gen._intern_string(''))
            _lg_off = 1 if method_name == 'log' else 0
            _lg_lvl_v = str(_lg_lvl)
            if method_name == 'log':
                if len(node.args) < 2:
                    return 'int', gen._new_val('int', '0')
                _lg_lt, _lg_lv = gen.lower_expr(node.args[0])
                _lg_lvl_v = gen._to_int64(_lg_lt, _lg_lv)
            if len(node.args) > _lg_off:
                _lg_mt, _lg_mv = gen.lower_expr(node.args[_lg_off])
                _lg_mv = _text_arg(gen, _lg_mt, _lg_mv)
                _lg_msg = _lg_mv
            for _lg_a in node.args[_lg_off + 1:]:
                gen.lower_expr(_lg_a)
            gen._rt_void('mojo_logging_emit', ['1', _lg_lvl_v, _lg_msg])
            return _mutator_none_value(gen)

    # os.getcwd() -> char* (runtime helper int_getcwd, a real getcwd(3)
    # call). This call shape had NO lowering case anywhere in this file
    # (or gimple_gen_exprs.py/gimple_gen_calls.py — confirmed via a full
    # grep for "getcwd" across every gimple_gen_*.py before adding this),
    # despite int_getcwd already existing and being correctly implemented
    # in runtime/fire_runtime.c and even documented as "looks correct" in
    # an earlier round of this investigation. With no case here, `os.
    # getcwd()` fell all the way through to the generic opaque-module-
    # call fallback, which stubs an UNRECOGNIZED module method call to a
    # bare `int64_t 0` — not a boxing/type-inference bug at all: the
    # runtime function was simply never called. That explains this
    # session's `len(os.getcwd())` reading back as exactly 0 self-hosted
    # (len() on a NULL char* returns 0) while every OTHER os.getcwd()
    # call site in the SAME compile (e.g. gimple_codegen.py's module-
    # level `_SELFHOST_DIR = os.path.dirname(os.path.abspath(__file__))`
    # constant) got the right answer only because the python3 SHIM
    # evaluates those call sites directly in real CPython — this bug is
    # compiled-path-only and was invisible to every shim-only check.
    # Found via module_loader.py's `load_module_from_path`'s self-host
    # directory gate (`_selfhost_dir = os.path.dirname(os.path.
    # abspath(__file__))` compared against a candidate path derived
    # ultimately from `os.getcwd()`).
    if module_name == 'os' and method_name == 'getcwd' and not node.args:
        # int_getcwd's real runtime.c signature (and its gimple_codegen.py
        # _KNOWN_SIGS table entry) is genuinely `int64_t int_getcwd(int64_t)`
        # (a boxed char*, same convention as int_abspath/int_dirname just
        # above) -- declaring the call's OWN C return type 'char *' here
        # directly (this case's first version) left the emitted temp
        # declared char* while _emit_call still emits a bare
        # `_t = int_getcwd(0);` (int64_t-returning call assigned straight
        # into a char*-declared temp) -- a hard `-fgimple`
        # "makes pointer from integer without a cast" error, invisible to
        # every one of this session's earlier isolated repros because
        # THIS exact call only gets compiled via fire.py build's
        # generator-aware `compile_to_gimple_with_cpp` path (taken
        # because fire.py's own source mentions `yield`/`async def`),
        # never through the plainer `compile_to_gimple_cached` path this
        # session's manual repros all happened to exercise. Same explicit
        # int64_t-call-then-cast fix as abspath/dirname.
        t = gen._call_expr('int64_t', 'int_getcwd', [('int64_t', '0')])
        cast = gen._cast('char *', t)
        return 'char *', cast

    # os.listdir(path) -> real list[str] of directory entries (runtime
    # helper mojo_listdir, opendir/readdir, "."/".." excluded). This call
    # shape previously fell through every module-method case to the
    # generic opaque-receiver stub, which returned the `os` module marker
    # ITSELF (int64_t) as the "list" — a for-loop over it then hit the
    # runtime's not-a-registered-container fallback and silently ran zero
    # times (mojo_unsupported_iter). Found via Tools/unicode/gencodec.py:
    # `mapnames = os.listdir(dir)` / `for mapname in mapnames:`.
    if module_name == 'os' and method_name == 'listdir' and len(node.args) == 1:
        arg_type, arg_val = gen.lower_expr(node.args[0])
        arg_val = _text_arg(gen, arg_type, arg_val)
        t = gen._call_expr('MojoList *', 'mojo_listdir', [('char *', arg_val)])
        _elem_put(gen, t, 'char *')
        return 'MojoList *', t

    # os.scandir(path) -> iterator of DirEntry objects (runtime helper
    # mojo_os_scandir). This call shape previously fell through every module-method
    # case to the generic opaque-receiver stub, which returned the `os` module marker
    # ITSELF (int64_t) as the "list" — a for-loop over it then hit the runtime's
    # not-a-registered-container fallback and silently ran zero times (mojo_unsupported_iter).
    if module_name == 'os' and method_name == 'scandir' and len(node.args) == 1:
        arg_type, arg_val = gen.lower_expr(node.args[0])
        arg_val = _text_arg(gen, arg_type, arg_val)
        t = gen._call_expr('MojoList *', 'mojo_os_scandir', [('char *', arg_val)])
        # The iterator returns a MojoList of DirEntry handles; we treat it as an
        # iterable that yields the handles. The `with` statement expects a context
        # manager, but we'll treat the returned list as the iterable for simplicity.
        _elem_put(gen, t, 'int64_t')  # DirEntry handle is a boxed word
        return 'MojoList *', t

    # os.stat(path, follow_symlinks=, dir_fd=) -> int64_t (boxed MojoStat).
    # Handles both `os.stat(path)` and `os.stat(path, dir_fd=fd)` /
    # `os.stat(path, follow_symlinks=True, dir_fd=fd)`.
    if module_name == 'os' and method_name == 'stat':
        # `node.kwargs` is a list of (name, value) tuples -- convert to a dict
        # once, then fall back to CPython defaults (follow_symlinks=True,
        # dir_fd=-1/none).
        _kw = {kn: gen.lower_expr(kv) for kn, kv in (node.kwargs or [])}
        t_type, t_val = gen.lower_expr(node.args[0])
        # Extract the varname from the lowered kwarg, or fall back to IntLiteral
        # AST node (which will later be lowered-to-string by _as_str in _call_expr).
        f_entry = _kw.get('follow_symlinks')
        d_entry = _kw.get('dir_fd')
        f_val = f_entry[1] if f_entry else '1'
        d_val = d_entry[1] if d_entry else '-1'
        t = gen._call_expr('int64_t', 'mojo_os_stat', [('char *', t_val),
                                                       ('int64_t', f_val),
                                                       ('int64_t', d_val)])
        return 'int64_t', t

    # os.walk(top) / glob.glob(pat) / glob.iglob(pat): eager runtime
    # helpers (mojo_os_walk / mojo_glob) returning a list. A walk is a
    # list of (dirpath, dirnames, filenames) tuples; a glob a list[str].
    if ((module_name == 'os' and method_name == 'walk')
            or (module_name == 'glob' and method_name in ('glob', 'iglob'))) \
            and len(node.args) == 1 and not node.kwargs:
        arg_type, arg_val = gen.lower_expr(node.args[0])
        arg_val = _text_arg(gen, arg_type, arg_val)
        _wsym = 'mojo_os_walk' if method_name == 'walk' else 'mojo_glob'
        t = gen._call_expr('MojoList *', _wsym, [('char *', arg_val)])
        if method_name == 'walk':
            _elem_put(gen, t, 'MojoList *')
            gen._elem_tuple_slots[t] = ['char *', 'MojoList *', 'MojoList *']
        else:
            _elem_put(gen, t, 'char *')
        return 'MojoList *', t

    # sysconfig.get_config_var(name) — real Python signature returns
    # `str | None` (the build-config value for `name`, e.g.
    # "BUILD_GNU_TYPE"/"BUILD_DIR"), never int. Not previously
    # modeled anywhere in this codegen at all (no _KNOWN_SIGS/
    # module-dispatch entry) — the whole `module_name == 'sysconfig'`
    # shape simply fell through every case in this if/elif chain to
    # the generic unresolved-module-call default (int64_t), so a
    # value that's genuinely a pointer at runtime got typed as a
    # scalar. That's silently wrong on its own, and a hard
    # `-fgimple` "invalid operands to binary /" error the moment the
    # result feeds a pathlib `/` join (real repro: Tools/wasm/wasi/
    # __main__.py's module-level `BUILD_DIR = CROSS_BUILD_DIR /
    # sysconfig.get_config_var("BUILD_GNU_TYPE")`). This codegen has
    # no real sysconfig data (that's a whole separate, much bigger
    # "model libpython's build config" project) — stub to an empty
    # string via the same `_stub_result` convention every other
    # not-really-implemented-but-correctly-typed call in this file
    # uses, rather than pretending to implement it.
    if module_name == 'sysconfig' and method_name == 'get_config_var':
        for _a in node.args:
            gen.lower_expr(_a)
        return gen._stub_result('char *', gen._intern_string(''),
                                  'sysconfig.get_config_var() stubbed')

    if (module_name == 'gimple_codegen' and method_name in (
            'compile_to_gimple', 'compile_to_gimple_cached',
            # `compile_to_gimple_parallel_frozen` (b30d14b21) has a body
            # IDENTICAL to `compile_to_gimple`'s -- both forward to
            # `_run_pipeline` + `_refuse_dropped_companion` -- and fire.py's
            # `--dump-full` handler calls it. It was added to fire.py without
            # being added here, so the compiled binary's own `--dump-full`
            # fell through to the weak stub
            # (`compile_to_gimple_parallel_frozen: unavailable in compiled
            # mode`) and wrote a 0-byte .ci: `test_selfhost.py`'s
            # run_produced_binary half, which counts those diagnostics.
            'compile_to_gimple_parallel_frozen')):
        # gimple_codegen.compile_to_gimple(src, do_imports=False, filename="") → returns char*
        # compile_to_gimple_cached lowers to the SAME C runtime wrapper
        # (gimple_codegen_compile_to_gimple, runtime/fire_runtime.c):
        # caching is a Python-process concern; the compiled wrapper just
        # calls the in-binary native compile_to_gimple directly (same
        # output, uncached, no subprocess involved at all).
        if len(node.args) >= 1:
            src_type, src_val = gen.lower_expr(node.args[0])
            # Cast to char* if needed (legacy int-cast strings)
            # Extract casts to temps (GIMPLE requires SSA values in call args).
            src_val = _text_arg(gen, src_type, src_val)
            # do_imports/filename are almost always passed as KEYWORD args
            # at the real call site (`compile_to_gimple(src, do_imports=True,
            # filename=input_file)`, e.g. fire.py's own --dump handler) —
            # node.args is positional-only, so len(node.args) >= 2/3 was
            # never true for that shape and both silently defaulted to
            # False/"" here, regardless of what the caller actually passed.
            # That meant every self-hosted `--dump`/`--dump-full` lost its
            # transitive-import closure: the compiled binary always asked
            # this subprocess-fallback for a do_imports=False single-file
            # compile. Check node.kwargs too, positional args still win.
            node_kwargs = getattr(node, 'kwargs', None) or []
            kwarg_map = {_gmm_as_str(k): v for k, v in node_kwargs}
            # Extract do_imports if provided, default to 0 (false)
            do_imports_val = '0'
            if len(node.args) >= 2:
                di_type, di_val = gen.lower_expr(node.args[1])
                do_imports_val = di_val
            elif 'do_imports' in kwarg_map:
                di_type, di_val = gen.lower_expr(kwarg_map['do_imports'])
                do_imports_val = di_val
            # Extract filename if provided, default to ""
            filename_val = '""'
            if len(node.args) >= 3:
                fn_type, fn_val = gen.lower_expr(node.args[2])
                filename_val = fn_val
            elif 'filename' in kwarg_map:
                fn_type, fn_val = gen.lower_expr(kwarg_map['filename'])
                filename_val = fn_val
            # Bare `os.environ.get`, NOT `os.environ`: the
            # ast_rewriter `os.environ.get(...)` -> `mojo_c_getenv(...)`
            # rule only matches `obj=IdentExpr('os')`, so the qualified
            # form stayed a real attr access on the opaque `os` module
            # marker and raised `AttributeError: environ` when a
            # self-hosted mojoc lowered fire.py's own
            # `gimple_codegen.compile_to_gimple(...)` call sites (in
            # `build_executable` / the `--dump` handler) — silently
            # truncating those functions from the output.
            # Always emit a call to the C runtime wrapper
            # (gimple_codegen_compile_to_gimple), never the native
            # `compile_to_gimple` symbol directly: the wrapper calls the
            # native in-binary `compile_to_gimple` itself unconditionally
            # now (its own former python3-subprocess fallback was
            # deleted once check-native-dumpfull, formerly check-noshim-
            # dumpfull, proved the native path byte-identical to the
            # python3-interpreted reference for fire.py's whole
            # transitive closure). This codegen used to pick between
            # emitting a call to the native symbol directly vs the
            # wrapper based on `os.environ.get('MOJO_NO_SHIM')` at
            # COMPILE time (of whichever process was generating this C —
            # the python3 reference interpreter or a self-hosted `mojoc`
            # compiling itself) — a real, confirmed source of whole-
            # program `--dump-full` divergence between the two, since
            # they'd pick different call-site text for the identical
            # source line. Always emitting the wrapper call sidesteps
            # that entirely: there is now only one dispatch decision,
            # made once, inside the wrapper itself.
            t = gen._rt_call('char *', 'gimple_codegen_compile_to_gimple', [f"{src_val}", f"{do_imports_val}", f"{filename_val}"])
            return 'char *', t

    # Calls to this module's own compiled sibling modules'
    # top-level FUNCTIONS (`ast_rewriter.rewrite(...)`,
    # `ast_rewriter.rewrite_node(...)`, `mlir.type_to_c(...)`,
    # `regex_compile.compile_pattern(...)`) — a module-qualified
    # call. Without this they fell through to the generic
    # "int64_t.<method>() stubbed" path, returning 0/garbage in the
    # self-hosted binary (the module global is an opaque int64_t
    # the generic dispatch can't call): the compiled
    # compile_to_gimple's `stmts = ast_rewriter.rewrite(...)` came
    # back NULL, so gen_module saw an empty statement list and the
    # whole native .ci lost every function body. Resolve to the
    # same mangled C symbol a bare-name call would use.
    if (module_name == 'ast_rewriter' and method_name in ('rewrite', 'rewrite_node')):
        arg_pairs = [gen.lower_expr(a) for a in node.args]
        _csym = gen._func_csym(method_name)
        _ret = 'MojoList *' if method_name == 'rewrite' else 'int64_t'
        return _ret, gen._call_expr(_ret, _csym, arg_pairs)

    # Step C (compiled-path async/await codegen project):
    # `asyncio.run(f())` — the explicit top-level bridge from sync
    # to async code, mirroring real Python's own idiom
    # (`asyncio.run(main())`) and this project's own interpreter's
    # precedent (real asyncio itself drives myinterpreter.py's
    # MojoCoroutine the same way — see test_async_execution.py).
    # This is the ONLY place a compiled async function's result may
    # actually be driven to completion and consumed as a value —
    # reusing Step A's own scheduler API exactly as Step B's
    # (reverted) eager-execution branch briefly did, now correctly
    # gated behind this EXPLICIT driver call instead of firing on
    # every value-consuming reference to `f()` (see
    # CODEGEN_compiled_async_eager_execution_semantic_mismatch
    # — that bug's fix, 9a3a62b, deliberately left bare `x = f()`
    # (no `asyncio.run`) refused, and this still does not touch
    # that: `fname_raw in self._async_api` in _lower_call, a few
    # thousand lines below, is untouched and still raises for that
    # shape). Narrow shape only: exactly one argument, itself a
    # bare, param-less call to a function this module actually
    # compiled to the C++20 coroutine path (registered in
    # self._async_api by gen_module's async pre-pass) — composing
    # `asyncio.run(...)` around anything else (a non-call
    # expression, a call to an unsupported/uncompiled async
    # function, extra arguments) is an honest whole-module refusal
    # instead of guessing at a lowering.
    if module_name == 'asyncio' and method_name == 'run':
        inner = node.args[0] if len(node.args) == 1 else None
        # A bracket call to a nested async function/closure with
        # its OWN comptime bracket parameter(s), e.g.
        # test_asyncrt.mojo's `asyncio.run(test_asyncrt_add[1]
        # (10))` — see gen_module's "Async closures/functions
        # NESTED INSIDE A TOP-LEVEL FUNCTION" discovery pass /
        # _async_closure_api's 'comptime_params' entry. Unlike the
        # bare-name, param-less-only case just below (the existing,
        # narrower Step C shape), this narrow addition allows real
        # ordinary arguments too, threaded the same way the direct-
        # call site (_lower_call's own SubscriptExpr+IdentExpr
        # branch, a few thousand lines up) does — bracket args
        # first (in comptime_params order), then ordinary call
        # args, then any free-variable captures.
        if (len(node.args) == 1 and not getattr(node, 'kwargs', None)
                and isinstance(inner, gimple_ctypes.CallExpr) and not getattr(inner, 'kwargs', None)
                and isinstance(inner.func, gimple_ctypes.SubscriptExpr)
                and isinstance(inner.func.obj, gimple_ctypes.IdentExpr)):
            _acl_key3 = (gen.current_func_name, inner.func.obj.name)
            _api3 = gen._async_closure_api.get(_acl_key3)
            if _api3 is not None and _api3.get('comptime_params'):
                _cp_list3 = _api3['comptime_params']
                _idx3 = inner.func.index
                _elems3 = _idx3.elements if isinstance(_idx3, gimple_ctypes.TupleExpr) else [_idx3]
                if len(_elems3) == len(_cp_list3):
                    # Ordinary args FIRST, then bracket (comptime)
                    # elements, then any trailing captures --
                    # matches the callee's REAL compiled signature
                    # order (see the sibling composition sites'
                    # identical fix/comment: _gen_cpp_async_unit
                    # emits `fn.params` before `extra_captures`,
                    # never the reverse).
                    _arg_pairs3 = [gen.lower_expr(a) for a in inner.args]
                    _arg_pairs3 += [gen.lower_expr(a) for a in _elems3]
                    for _cap_name3, _ in _api3['captures'][len(_cp_list3):]:
                        _arg_pairs3.append(gen.lower_expr(gimple_ctypes.IdentExpr(name=_cap_name3)))
                    return gen._emit_asyncio_run_drive(
                        _api3['base'], _api3['value_ctype'], _arg_pairs3)
        if (len(node.args) == 1 and not getattr(node, 'kwargs', None)
                and isinstance(inner, gimple_ctypes.CallExpr)
                and isinstance(inner.func, gimple_ctypes.IdentExpr)
                and inner.func.name in gen._async_api
                and not inner.args):
            api = gen._async_api[inner.func.name]
            return gen._emit_asyncio_run_drive(api['base'], api['value_ctype'], [])
        # The same bare-name, top-level compiled async call WITH ordinary
        # arguments (`asyncio.run(outer(inc))`, part 2's own acceptance
        # shape). The arguments are threaded exactly as _lower_call's own
        # compiled-async-call branch packs them (one implementation: the
        # shared `_pack_generator_star_args`), so a trailing `*args` tail
        # lands in the callee's `MojoList *` slot the same way a direct
        # `outer(inc, 1, 2, 3)` call's does. Keyword arguments are still
        # refused here rather than silently dropped.
        if (len(node.args) == 1 and not getattr(node, 'kwargs', None)
                and isinstance(inner, gimple_ctypes.CallExpr)
                and isinstance(inner.func, gimple_ctypes.IdentExpr)
                and not getattr(inner, 'kwargs', None)
                and inner.func.name in gen._async_api):
            api = gen._async_api[inner.func.name]
            arg_pairs = [gen.lower_expr(a) for a in inner.args]
            _ar_star = api.get('star_slot')
            _ar_pack_ok = True
            if _ar_star is not None:
                for _ar_a in (inner.args or []):
                    if isinstance(_ar_a, gimple_ctypes.UnaryOp) and _as_str(_ar_a.op) == '*':
                        _ar_pack_ok = False
                        break
                if _ar_pack_ok:
                    arg_pairs = ggc._pack_generator_star_args(
                        gen, arg_pairs, _ar_star)
            if _ar_pack_ok:
                # The callee's own `**kwds` slot: this call site carries no
                # keywords (guarded above), so it gets an empty dict — the
                # same "nothing to merge" value a direct call would pass.
                if api.get('kwargs_slot') is not None:
                    arg_pairs.append(('MojoDict *', gen._rt_call(
                        'MojoDict *', 'mojo_dict_new', [])))
                return gen._emit_asyncio_run_drive(
                    api['base'], api['value_ctype'], arg_pairs)
        raise RuntimeError(
            "cannot compile module: asyncio.run(...) is only "
            "supported for the shape `asyncio.run(<call to a "
            "supported, parameter-less compiled async function>)` "
            "-- async-awaits-async composition, arguments, or "
            "asyncio.run() of anything else is not supported yet "
            "-- falling back to interpreting this module from "
            "source instead")
    # A reference to `asyncio.sleep(...)` reaching THIS (ordinary,
    # non-coroutine-body) call-lowering path means it's being used
    # somewhere other than directly as `await asyncio.sleep(...)`
    # inside a compiled async function body (the only place
    # GimpleGen._cpp_stmt's own AwaitExpr case gives it real
    # meaning, translating it to a genuine co_await on Step A's
    # timer queue) — e.g. called without `await`, or from ordinary
    # sync code. There is no real `asyncio` module at compiled-
    # program runtime to fall back to (see _is_asyncio_sleep_call's
    # docstring), so honestly refuse rather than silently emitting
    # a nonsensical call to an undefined symbol.
    if module_name == 'asyncio' and method_name == 'sleep':
        raise RuntimeError(
            "cannot compile module: asyncio.sleep(...) is only "
            "supported directly as `await asyncio.sleep(...)` "
            "inside a compiled async function body -- falling "
            "back to interpreting this module from source instead")
    # Step F: same reasoning as the asyncio.sleep(...) refusal just
    # above, for asyncio.sock_recv(...) reaching this ordinary call-
    # lowering path (i.e. used without `await`, or outside a
    # compiled async function body) -- see _is_asyncio_sock_recv_
    # call's docstring.
    if module_name == 'asyncio' and method_name == 'sock_recv':
        raise RuntimeError(
            "cannot compile module: asyncio.sock_recv(...) is only "
            "supported directly as `await asyncio.sock_recv(<fd>)` "
            "inside a compiled async function body -- falling "
            "back to interpreting this module from source instead")

    # Generic module-qualified call to an ARBITRARY imported
    # module's plain top-level function (`base2.doubleval(21)`,
    # real: `from . import base2` then `base2.doubleval(...)`) —
    # the general case `_selfhost_sibling_member_kind` above only
    # covers this compiler's own 3 hardcoded internal sibling
    # modules for. Without this, `module_name` is an opaque
    # `int64_t` marker (see `_gen_stmt_FromImportStmt`'s "module
    # marker" branch a few thousand lines up) and the call fell all
    # the way through this function's generic scalar-receiver
    # dispatch, which matched `method_name` against unrelated
    # BUILTIN scalar-type method stubs by bare name coincidence
    # (`base2.doubleval(21)` renamed to `double` matched
    # `int64_t.double()`) — a silent WRONG VALUE, not a compile
    # error. See bugs/CODEGEN_link_mode_module_qualified_call_
    # silent_wrong_value.md.
    #
    # A prior attempt at this (2026-08-28, reverted) resolved
    # `method_name` directly against the shared, FLAT, bare-name-
    # keyed `func_return_types` table — which is exactly the
    # same-bare-name-collision hazard `bugs/hard/CODEGEN_same_
    # bare_name_struct_collision_across_modules.md` documents for
    # struct fields, and broke `make check-selfhost` for real
    # (`fire_compiler.py`'s own `re.compile(...)` silently called a
    # DIFFERENT, unrelated 2-argument `compile` elsewhere in the
    # self-hosted source). This version is safe against that
    # exact hazard: it registers the call's OWN, syntactically-known
    # module reference into `_own_imported_func_home` (via
    # `_note_own_func_home`, module-qualified) and resolves the C
    # symbol through `_func_csym`/`_func_qualifier`'s existing tier
    # system — the SAME qualifier-aware machinery every ordinary
    # `from X import f; f(...)` call already goes through — which
    # raises a loud, honest error on a genuine cross-module bare-
    # name collision instead of silently guessing (see
    # `_note_own_func_home`'s own `_AMBIGUOUS_FUNC_HOME` handling).
    #
    # Narrow guard, deliberately conservative: `module_name` must be
    # a REGISTERED import alias/marker (`_module_alias_names` —
    # covers both a bare `from . import SUBMODULE` marker and a
    # plain `import SUBMODULE as alias`), any argument shape (keyword
    # arguments included: they are forwarded to the bare-name call,
    # which binds them exactly as the `from X import f` spelling does),
    # and `method_name` must be independently confirmed — by actually
    # reading and regex-scanning the target module's OWN source, never guessed
    # — to be a plain (non-generic, non-overloaded, no sibling
    # struct of the same name) top-level `def`/`fn`, so this never
    # misfires on a name meant for a completely different
    # elaboration mechanism (generics, overloads, struct
    # construction) that some earlier, more specific branch in this
    # very function already owns.
    # Excluded entirely for this compiler's OWN self-hosting sources:
    # `_func_qualifier` deliberately returns '' (an UNQUALIFIED bare
    # symbol) for the functions such a module defines, so self-hosting
    # relies on flat, hand-verified bare-name registration (see doc/
    # "self-host hardcoded struct tables"), not module-qualified
    # mangling. `_note_own_func_home`/`_func_csym` still WORK in that
    # mode (returning the bare name), but calling `_call_expr` directly
    # here bypasses whatever separate bookkeeping the NORMAL bare-name
    # call path (`_lower_call`/`_lower_named_call`) performs to get that
    # bare symbol actually forward-declared/defined in the self-hosted
    # output — confirmed via a real regression: routing
    # `build_stdlib_dylib`'s `_imported_sigs`/`build` through this
    # branch during `imports.py`'s own self-host compile produced
    # `implicit declaration of function '_imported_sigs'` (no forward
    # decl ever emitted), where the pre-existing behavior (falling
    # through to whatever handled it before this branch existed) at
    # least compiled clean.
    #
    # "This compiler's own source" is `_is_selfhost_source_file`, the
    # shared answer to exactly that question (it lives beside
    # `_is_selfhost_sibling_alias`, which adds the name of the thing
    # being referenced on top of it). It used to be spelled inline here
    # as a bare `_SELFHOST_DIR` equality/prefix test on `_current_filename`
    # — the same predicate MINUS its "and only the compiler's own
    # modules" half, and a file's location is not something the language
    # gives a compiler any reason to treat specially. Anything checked
    # out inside the compiler's own tree (a test fixture, a scratch
    # script, a downstream project's subdirectory) was therefore denied
    # this resolution, so a `<marker>.<plain_top_level_fn>(...)` call
    # fell through to the generic scalar-receiver stub and answered a
    # literal `0` — a silent wrong value, exit 0, no diagnostic.
    #
    # Measured, byte-identical source text, one process, only the
    # fixture's directory differing:
    #   <repo>/.tmp/fi/pkg2/main.py -> `_t4 = _t2;  /* int64_t.doubleval()
    #                                           stubbed */`     (prints 0)
    #   /tmp/fi/pkg2/main.py        -> `_t2 = base2_doubleval_9f63a2 (_t3);`
    # `test_link_mode.py` builds its packages with
    # `tempfile.TemporaryDirectory()`, so `$TMPDIR` — not the compiler —
    # decided whether the registered `linkmode` gate step passed, which
    # is why the very same case was red in some checkouts and green in
    # every other. Pinned now by that file's
    # `test_bare_submodule_import_call_inside_source_tree`, which builds
    # the identical package at a path under this checkout so the
    # invariant is tested in BOTH locations however the suite is run.
    _mgc_is_selfhost = _is_selfhost_source_file(
        getattr(gen, '_current_filename', None))
    if (not _mgc_is_selfhost
            and module_name in getattr(gen, '_module_alias_names', ())):
        _mgc_info = gen.imported_symbols.get(module_name)
        _mgc_sub_ref = (_mgc_info.get('module')
                        if isinstance(_mgc_info, dict) else None) or module_name
        _mgc_path = None
        for _mgc_cand in gen._module_candidate_paths(_mgc_sub_ref):
            if os.path.exists(_mgc_cand):
                _mgc_path = _mgc_cand
                break
        if _mgc_path:
            try:
                _mgc_src = open(_mgc_path).read()
            except Exception:
                _mgc_src = ''
            _mgc_def_count = len(gimple_ctypes.source_decl_ends(
                _mgc_src, ['fn', 'def'], method_name, '('))
            # A module that only RE-EXPORTS the member (`from impl import
            # double_it as dt`) has no `def dt` of its own; the definition —
            # and therefore the mangled symbol and the plain-function call —
            # lives in the module the hop names, under the DEFINER's
            # spelling. Resolve both halves through the one hop walk the
            # VALUE spelling uses (`_find_symbol_home_module` with
            # `_find_symbol_home_pair`, then the same `_register_sibling_module_member`
            # below), instead of falling through to the
            # `mojo_module_not_compiled` raise for a function that is
            # perfectly compilable.
            _mgc_def_src = _mgc_src
            _mgc_def_name = method_name
            if _mgc_def_count == 0:
                try:
                    _mgc_home = _find_symbol_home_pair(
                        gen, _mgc_sub_ref, method_name, 'fn')
                except Exception:
                    _mgc_home = None
                _mgc_home_ref = _as_str(_mgc_home[0]) if _mgc_home else ''
                if _mgc_home_ref and _mgc_home_ref != _mgc_sub_ref:
                    for _mgc_cand in gen._module_candidate_paths(_mgc_home_ref):
                        if os.path.exists(_mgc_cand):
                            try:
                                _mgc_def_src = open(_mgc_cand).read()
                            except Exception:
                                _mgc_def_src = _mgc_src
                            break
                    _mgc_def_name = _as_str(_mgc_home[1])
                    _mgc_def_count = len(gimple_ctypes.source_decl_ends(
                        _mgc_def_src, ['fn', 'def'], _mgc_def_name, '('))
            # Try libm for math functions early
            try:
                _libm_m = None
                if module_name in ('math', 'std.math') or (isinstance(module_name,str) and module_name.endswith('.math')):
                    _libm_m = 'math'
            except Exception:
                pass
            _mgc_is_plain_fn = (
                _mgc_def_count == 1
                and not gimple_ctypes.source_declares(_mgc_def_src, ['fn', 'def'], _mgc_def_name, '[')
                and not gimple_ctypes.source_declares(_mgc_def_src, ['struct'], _mgc_def_name, '[(:'))
            _mgc_module_compiled = _mgc_sub_ref in (getattr(gen, '_compiled_modules', None) or ())
            # A dylib member's function has one top-level definition even when
            # a class of the module has a method of the same name
            # (`textwrap.fill` beside `TextWrapper.fill`), which the source
            # text count above cannot tell apart.
            import mojo.backend_gimple.emit_resolve as _er_mem
            if (_er_mem._dylib_member_link_target(gen, _mgc_sub_ref)
                    and module_member_function_csym(gen, module_name, method_name) is not None):
                _mgc_module_compiled = True
                _mgc_is_plain_fn = True
            if _mgc_module_compiled and (_mgc_is_plain_fn or method_name in (getattr(gen, '_generator_api', None) or {}) or method_name in (getattr(gen, '_imported_generator_bindings', None) or {})):
                # Re-dispatch as a BARE-name call through `_lower_call`
                # (exactly `_selfhost_sibling_member_kind`'s own
                # pattern above) rather than hand-rolling `_call_expr`
                # here: `_lower_call`/`_lower_named_call` own ALL the
                # supporting bookkeeping a plain call needs (forward
                # declarations, default-argument padding, keyword
                # ordering, vararg packing) — duplicating just the
                # symbol-resolution half and skipping the rest is
                # exactly what caused the self-host regression noted
                # above.
                # The two steps this bare re-dispatch needs — pin the
                # member's home module, then register the MEMBER itself,
                # which a bare `import X` never did — are ONE shared
                # helper (see `_register_sibling_module_member`'s
                # docstring for the measured failure and why
                # `_note_own_func_home` alone is the "partial fix that
                # is NOT enough, recorded so nobody re-lands it" in
                # `bugs/CODEGEN_bare_import_module_qualified_call_
                # answers_zero.md`). `_mgc_raw` is the un-registered
                # export entry, when there was one, for the factory-value
                # accessor below.
                # The member is registered under its module-qualified C
                # SYMBOL (`register_module_member_value`, the same writer the
                # VALUE spelling uses), and the re-dispatch names THAT symbol.
                # Keying the call on the bare name let an importer's own
                # class or def of the same name answer it (`class double_it`
                # beside `h.double_it(21)` built the class). A member that
                # has no single plain definition (an overload set) is not
                # answered here, and keeps the bare-name registration.
                _mgc_csym = register_module_member_value(
                    gen, module_name, method_name)
                # A compiled GENERATOR member is not a plain call: its callable
                # surface is `<base>_start/_resume/_value/_destroy`, and
                # `_generator_api` is keyed by the definer's bare name. Re-
                # dispatching it by the C symbol lowers a plain call to a
                # function nothing defines (`mlines_iter_lines_9f63a2`, undefined
                # at link time). It takes the bare-name route, as it did before
                # the symbol route existed, and `_lower_call` finds its api.
                # Generators may also be imported (`from X import Y as Z`);
                # those are tracked in `_imported_generator_bindings` under the
                # alias/bare name. If the member is a generator (local or
                # imported), use the bare name; otherwise use the C symbol.
                if _mgc_csym is not None:
                    _def_name = _as_str(_mgc_csym[1])
                    _is_generator = (
                        _def_name in (getattr(gen, '_generator_api', None) or {})
                        or _def_name in (getattr(gen, '_imported_generator_bindings', None) or {})
                    )
                    if _is_generator:
                        _mgc_raw = None
                        _mgc_callee = _def_name
                    else:
                        _mgc_raw = None
                        _mgc_callee = _as_str(_mgc_csym[0])
                else:
                    _mgc_sub_ref, _mgc_raw = _register_sibling_module_member(
                        gen, module_name, method_name, _mgc_sub_ref)
                    _mgc_callee = method_name
                # The factory-value shape (the 2026-10-24 os.py shadow
                # class, its ENTRY-side half): `f = _mk()` is a VALUE,
                # not a top-level `def`, so the export scan carries no
                # entry for it (`_mgc_raw` is None and nothing
                # registered above) and the bare reconstruction below
                # used to lower `f` to the "ct param or undeclared"
                # NULL placeholder — `mojo_fnptr_call_1(NULL, 41)`, the
                # measured SIGSEGV (`import a_os; a_os.f(41)`, rc 139,
                # no output; the prefix C pair for the current tree
                # shows `_t2 = (int64_t)0; /* ct param or undeclared:
                # f */` immediately before the fnptr call). When the
                # receiver module IS compiled into this binary (inlined:
                # its `_<mod>_toplev` globals struct and the synthesized
                # `_<mod>__mojo_global_get_<attr>` accessor live in this
                # same translation unit, the getter defined before the
                # entry code that calls it) and the attribute is a
                # function-pointer-typed global of that module (a
                # `void *` field, written by the factory), register the
                # accessor in `_imported_global_accessors` — the table
                # `_lower_IdentExpr` checks BEFORE the NULL placeholder
                # (its BUG-2026-009 branch) and the exact registration
                # the other two cross-module global-read paths use (the
                # module_loader path in emit_infra and the kind-2
                # reflection path in emit_resolve). The bare
                # reconstruction then lowers `f` to the accessor call —
                # a real `void *` function value — and the call
                # machinery's fnptr guard emits `mojo_fnptr_call_N`,
                # the same convention the already-correct `from a_os
                # import f; f(41)` spelling lowers to (measured 42;
                # CPython 42). Deliberately narrow: only the
                # unregistered shape (a registered export keeps its
                # measured byte-for-byte path), only `void *` fields (a
                # non-fnptr unexported value keeps today's placeholder
                # behavior), and first-wins on the accessor table, the
                # same policy as the other two registration sites.
                #
                # The S3-erased twin of the `void *` field (the linkmode
                # gate regression, measured 2026-12-12): a factory the
                # solver answers `dyn` (`def _mk(): def f(x): ...; return f`
                # — the nested-def binding is `dyn` in the summarizer) now
                # RETURNS THE TAGGED WORD (`emit_funcs._solver_erased_word`),
                # so `_mk` is `int64_t`, the global it binds (`f = _mk()`)
                # is declared `int64_t` by every global scan that keys on
                # the callee's return type, and the definer's accessor is
                # `int64_t ..._mojo_global_get_f`. The word is the RAW
                # fnptr bits (`_box_mixed_return_arm`'s fallthrough for a
                # pointer with no box kind), so the accessor read is a
                # callable value `_lower_fnptr_call_value` casts to
                # `void *` — but only under evidence it IS callable: a
                # plain `int64_t` field with no callable store on record
                # keeps the placeholder behavior above. The evidence is
                # `_global_callable_ret_types`, the whole-program table
                # `_note_global_callable_store` writes for exactly a
                # callable stored into a module global (keyed by bare
                # name, the same key `_lower_fnptr_call` already trusts
                # for a global callee) — plus, for a factory-bound global
                # like this one, the Phase-1.7 pre-scan's syntactic
                # record (`module_gen._factory_returns_defined_callable`),
                # because the runtime carry at the toplevel store runs
                # before the factory's body is emitted and records
                # nothing there. The accessor is registered under
                # the FIELD's own ctype, not a hardcoded `void *`: the
                # definer's accessor is generated from the same
                # `_module_globals` triple, so the importer's extern and
                # the definition cannot disagree.
                _mg_ft = None
                if (not _mgc_raw
                        and method_name not in gen.imported_symbols
                        and _mgc_sub_ref in getattr(gen, '_compiled_modules', ())):
                    _mg_ft = gen._module_global_field_type(
                        _mgc_sub_ref, method_name)
                if (_mg_ft
                        and (gimple_ctypes.TypeLattice.is_voidp(_mg_ft[0])
                             or (gimple_ctypes.TypeLattice.is_word(_mg_ft[0])
                                 and method_name in (getattr(
                                     gen, '_global_callable_ret_types', None) or {})))
                        and method_name not in gen._imported_global_accessors):
                    _mg_csym = (f"{gimple_ctypes._c_field_name(str(_mgc_sub_ref))}"
                                f"__mojo_global_get_"
                                f"{gimple_ctypes._c_field_name(method_name)}")
                    gen._imported_global_accessors[method_name] = (_mg_ft[0], _mg_csym)
                _bare_node = gimple_ctypes.CallExpr(
                    func=gimple_ctypes.IdentExpr(
                        name=_mgc_callee, line=getattr(node, 'line', 0)),
                    args=list(node.args),
                    kwargs=list(getattr(node, 'kwargs', None) or []))
                return gen._lower_call(_bare_node)
    return None


def _lmc_hub_module_ref(gen, alias: str) -> str:
    """The MODULE ref a local alias names: `gimple_ctypes` ->
    `mojo.middle.types`, `gimple_codegen` -> `gimple_codegen`, and a bare
    sibling module name (`ast_rewriter`) -> itself."""
    _info = (getattr(gen, 'imported_symbols', None) or {}).get(alias)
    if isinstance(_info, dict):
        _mod = _info.get('module')
        if isinstance(_mod, str) and _mod:
            return _mod
    return alias


def _lmc_two_hop_module_call(gen, node: gimple_ctypes.CallExpr, func) -> tuple[str, str] | None:
    """`pkg.mod.f(...)` after `import pkg.mod`, and `base.member.f(...)`
    where `base.member` is a module `base`'s own namespace binds
    (`gimple_codegen.gimple_gen_coro.lower(...)`: the compiler's own
    `gimple_codegen.py` does `import mojo.middle.coro as gimple_gen_coro`).

    The receiver is resolved by `funcs_shared.module_receiver_ref`, the same
    answer the VALUE read gives, and the call is re-dispatched on the real
    module ref. One arm of `_lower_method_call`, which tests the condition
    and calls this."""
    _th_ref = module_receiver_ref(gen, func.obj)
    if not _th_ref:
        return None
    _th_node = gimple_ctypes.CallExpr(
        func=gimple_ctypes.MemberExpr(
            obj=gimple_ctypes.IdentExpr(
                name=_th_ref, line=getattr(func.obj, 'line', 0)),
            member=func.member,
            line=getattr(func, 'line', 0), col=getattr(func, 'col', 0)),
        args=list(node.args),
        kwargs=list(getattr(node, 'kwargs', None) or []),
        line=getattr(node, 'line', 0), col=getattr(node, 'col', 0))
    return _lower_method_call(gen, _th_node)


def _lmc_dotted_receiver(gen, node: gimple_ctypes.CallExpr, func) -> tuple[str, str] | None:
    """`a.b.method(...)`: the receiver is itself an attribute (`os.path.join`, a module member, ...).

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    inner_obj = func.obj.obj
    inner_member = func.obj.member
    outer_member = func.member

    # Self-hosting bootstrap, ONE LEVEL DEEPER than the plain
    # `gimple_ctypes.<module>.<method>(...)` strip just below:
    # `os.path.dirname(source)` (a real shape in this
    # compiler's own `_register_link_imports` — `os` reached through
    # the `gimple_ctypes` hub, then `.path.dirname(...)` on top of
    # that) has `inner_obj` itself be a MemberExpr (`gimple_ctypes.
    # os`), so it never matched the single-level `isinstance(inner_obj,
    # IdentExpr)` check below at all — neither hub-strip branch fired,
    # and the whole 4-deep chain fell past the "Handle os.path.*
    # calls" block too (which itself requires a BARE `os` IdentExpr
    # receiver), landing in the generic dynamic-dispatch fallback: an
    # opaque `int`-typed stub (always `0`) standing in for `os.path.
    # dirname`'s real `char *` result. `_pkg_dir = os.
    # path.dirname(source)` then declared its local as plain `int`
    # (4 bytes) from that stub's type, and every later use of
    # `_pkg_dir` as a path (`os.path.isdir(_pkg_dir)`, `os.listdir
    # (_pkg_dir)`, `os.path.join(_pkg_dir, ...)`) cast that 4-byte
    # `int` straight to a pointer type — a real `-Wint-to-pointer-
    # cast: cast to pointer from integer of different size` warning
    # for EVERY such site of a genuinely wrong value (path operations
    # on a truncated stub, not the intended real dirname), not just a
    # diagnostic. Peel off the LEADING `gimple_ctypes.` (or any other
    # sibling-hub alias) qualifier from the innermost MemberExpr,
    # leaving the rest of the chain (`.os.path.dirname(...)`) intact,
    # and re-dispatch — the single-level branch immediately below
    # then peels no further (its own `inner_obj` is already a bare
    # `os` IdentExpr) and the real `os.path.*` handling further down
    # this same function fires normally.
    if (isinstance(inner_obj, gimple_ctypes.MemberExpr)
            and isinstance(inner_obj.obj, gimple_ctypes.IdentExpr)
            and _is_selfhost_sibling_alias(gen, inner_obj.obj.name)):
        # Resolve the HUB's attribute as a name in the hub's OWN namespace
        # when the hub re-exports a module under an alias that is not that
        # module's tail (`import mojo.middle.coro as gimple_gen_coro` in
        # `gimple_codegen.py`). Stripping the hub alone would leave the
        # bare alias `gimple_gen_coro`, which names no file anywhere, so
        # the call fell through every module-qualified branch: `lower`
        # became `string_lower` and `register` an `int64_t.register()
        # stubbed` word in the self-hosted closure's own source. Resolving
        # through the hub's imports yields `mojo.middle.coro`, whose
        # `def lower` / `def register` are real registrations.
        _hub_ref = _lmc_hub_module_ref(gen, inner_obj.obj.name)
        _hub_attr = resolve_module_attr_ref(gen, _hub_ref, inner_obj.member)
        if _hub_attr or not _hub_member_is_global(gen, _hub_ref, inner_obj.member):
            _rewritten = gimple_ctypes.CallExpr(
                func=gimple_ctypes.MemberExpr(
                    obj=gimple_ctypes.MemberExpr(
                        obj=gimple_ctypes.IdentExpr(
                            name=_hub_attr or inner_obj.member,
                            line=getattr(node, 'line', 0)),
                        member=inner_member),
                    member=outer_member),
                args=list(node.args),
                kwargs=list(getattr(node, 'kwargs', None) or []))
            return gen._lower_method_call(_rewritten)

    # Self-hosting bootstrap: `gimple_ctypes.ast_rewriter.rewrite(...)`,
    # `gimple_ctypes.mlir.lower_op(...)`, `gimple_ctypes.Parser(...)` etc.
    # — this compiler's own backend modules reach sibling modules through
    # the `gimple_ctypes` re-export hub. The hub qualifier plus the
    # re-exported module name are both Python-import artifacts; strip
    # them and re-dispatch on `<real_module>.<member>(...)`.
    if (isinstance(inner_obj, gimple_ctypes.IdentExpr)
            and _is_selfhost_sibling_alias(gen, inner_obj.name)):
        _hub_ref = _lmc_hub_module_ref(gen, inner_obj.name)
        _hub_attr = resolve_module_attr_ref(gen, _hub_ref, inner_member)
        if _hub_attr or not _hub_member_is_global(gen, _hub_ref, inner_member):
            _rewritten = gimple_ctypes.CallExpr(
                func=gimple_ctypes.MemberExpr(
                    obj=gimple_ctypes.IdentExpr(
                        name=_hub_attr or inner_member,
                        line=getattr(node, 'line', 0)),
                    member=outer_member),
                args=list(node.args),
                kwargs=list(getattr(node, 'kwargs', None) or []))
            return gen._lower_method_call(_rewritten)

    # Handle os.path.* calls. Keyed on the CANONICAL module behind the
    # spelling (`import os as _os`): the value read of `_os.path` already
    # canonicalizes to the os.path module marker (emit_exprs), but this
    # call arm keyed on the bare `os`, so `_os.path.basename(x)` fell to
    # `_mojo_dispatch_getattr(<marker 0>, "basename")` and raised
    # `AttributeError: basename` at run time (Lib/argparse.py's
    # `_prog_name`, measured in its generated C). Same `_canon_mod`
    # resolution `_lmc_name_receiver` uses for `import re as _re`.
    _os_canon = _as_str(inner_obj.name) if isinstance(inner_obj, gimple_ctypes.IdentExpr) else ''
    if isinstance(inner_obj, gimple_ctypes.IdentExpr):
        _os_entry = gen.imported_symbols.get(_os_canon) if isinstance(getattr(gen, 'imported_symbols', None), dict) else None
        if isinstance(_os_entry, dict):
            _os_canon = _as_str(_os_entry.get('module') or _os_canon) or _os_canon
    if isinstance(inner_obj, gimple_ctypes.IdentExpr) and _os_canon == 'os' and inner_member == 'path':
        if outer_member == 'basename' and len(node.args) == 1:
            arg_type, arg_val = gen.lower_expr(node.args[0])
            if gimple_ctypes.TypeLattice.is_word_or_bytes(arg_type):
                t = gen._call_expr('int64_t', 'mojo_os_path_basename_w', [('int64_t', gen._to_int64(arg_type, arg_val))])
                # A str or bytes result by the argument's kind: a word the
                # runtime answers for (truthiness, len), not a plain int.
                gen._word_mark_dyn(t)
            else:
                t = gen._call_expr('char *', 'int64_t_basename', [(arg_type, arg_val)])
            return ('int64_t' if gimple_ctypes.TypeLattice.is_word_or_bytes(arg_type) else 'char *'), t
        elif outer_member == 'splitext' and len(node.args) == 1:
            arg_type, arg_val = gen.lower_expr(node.args[0])
            if gimple_ctypes.TypeLattice.is_bytes(arg_type):
                # Bytes parts: the (root, ext) pair is built by the runtime
                # (mojo_os_path_splitext_w) with unrecorded element kinds, so
                # the subscript reads each part as a word of unknown kind.
                return 'MojoList *', gen._call_expr(
                    'MojoList *', 'mojo_os_path_splitext_w',
                    [('int64_t', gen._to_int64(arg_type, arg_val))])
            root = gen._call_expr('char *', 'int64_t_splitext', [(arg_type, arg_val)])
            # Python splitext(p) is a (root, ext) pair; every call site does
            # `splitext(p)[0]`. Model it as a 2-element string list so the
            # subscript recovers the root as a char* (not a single char from
            # indexing into a bare string). ext is unused by the compiler.
            lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
            gen._emit_call('void', '', 'mojo_list_append_str',
                            [('MojoList *', lst), ('char *', root)])
            gen._emit_call('void', '', 'mojo_list_append_str',
                            [('MojoList *', lst), ('char *', '""')])
            _elem_put(gen, lst, 'char *')
            return 'MojoList *', lst
        elif outer_member == 'split' and len(node.args) == 1:
            # os.path.split(p) -> the real (head, tail) pair, materialized
            # as a 2-element string list exactly like the splitext case
            # above (runtime helper: int64_t_path_split mirrors cpython's
            # posixpath.split verbatim). Previously this call shape fell
            # through every os.path.* case to the generic module-receiver
            # dispatch: receiver = the opaque `os.path` module marker
            # (int64_t), method 'split' -> the generic string-.split()
            # path with the marker coerced to the SEPARATOR argument —
            # mojo_str_split((char *)0, p) — so `os.path.split(name)[1]`
            # indexed element 1 of a whitespace-split of the whole path
            # (usually out of range). Found via Tools/unicode/
            # gencodec.py's convertdir(): `name = os.path.split(mapname)[1]`.
            arg_type, arg_val = gen.lower_expr(node.args[0])
            if gimple_ctypes.TypeLattice.is_word(arg_type) or gimple_ctypes.TypeLattice.is_bytes(arg_type):
                if gimple_ctypes.TypeLattice.is_bytes(arg_type):
                    t = gen._call_expr('MojoList *', 'mojo_os_path_split_w',
                                        [('int64_t', f'(int64_t)(intptr_t){arg_val}')])
                    # Bytes parts: the element kind is NOT recorded. An
                    # unrecorded kind is a word of unknown kind to the
                    # subscript (`_mark_unknown_list_elem`), which is what
                    # the bytes-or-str word actually is; `int64_t` would
                    # read as a plain number and lose the bytes kind.
                    return 'MojoList *', t
                # A word argument is a str OR a bytes path (the runtime
                # decides which), so the parts are words of UNKNOWN kind:
                # the element kind is left unrecorded, as the bytes arm
                # above does. Recording `int64_t` here typed each unpacked
                # part as a plain number, so `if not head:` became
                # `head == 0`, and an empty str head (a live non-NULL
                # pointer) read as true.
                t = gen._call_expr('MojoList *', 'mojo_os_path_split_w',
                                    [(arg_type, arg_val)])
                return 'MojoList *', t
            t = gen._call_expr('MojoList *', 'int64_t_path_split',
                                [(arg_type, arg_val)])
            _elem_put(gen, t, 'char *')
            return 'MojoList *', t
        elif outer_member == 'splitdrive' and len(node.args) == 1:
            # os.path.splitdrive(p) -> (drive, tail). POSIX: always
            # ('', p). Materialized as a 2-element string list exactly
            # like os.path.split above. Call site (zipfile/__init__.py:
            # `os.path.splitdrive(arcname)[1]`) subscripts element 1.
            arg_type, arg_val = gen.lower_expr(node.args[0])
            arg_type, arg_val = _path_text(gen, arg_type, arg_val)
            t = gen._call_expr('MojoList *', 'int64_t_path_splitdrive',
                                [(arg_type, arg_val)])
            _elem_put(gen, t, 'char *')
            return 'MojoList *', t
        elif outer_member == 'splitroot' and len(node.args) == 1:
            # os.path.splitroot(p) -> (drive, root, tail); POSIX
            # posixpath.splitroot semantics (see the runtime helper).
            # Materialized as a 3-element string list.
            arg_type, arg_val = gen.lower_expr(node.args[0])
            arg_type, arg_val = _path_text(gen, arg_type, arg_val)
            t = gen._call_expr('MojoList *', 'int64_t_path_splitroot',
                                [(arg_type, arg_val)])
            _elem_put(gen, t, 'char *')
            return 'MojoList *', t
        elif outer_member == 'normcase' and len(node.args) == 1:
            # POSIX `normcase` is `os.fspath`: the path itself.
            arg_type, arg_val = gen.lower_expr(node.args[0])
            if (gimple_ctypes.TypeLattice.is_voidp(arg_type) or gimple_ctypes.TypeLattice.is_cstr(arg_type)):
                return 'char *', gen._coerce_to_type(arg_type, 'char *', arg_val)
            return arg_type, arg_val
        elif outer_member == 'expanduser' and len(node.args) == 1:
            arg_type, arg_val = gen.lower_expr(node.args[0])
            arg_type, arg_val = _path_text(gen, arg_type, arg_val)
            t = gen._call_expr('char *', 'int64_t_expanduser', [(arg_type, arg_val)])
            return 'char *', t
        elif outer_member == 'abspath' and len(node.args) == 1:
            # int_abspath's real runtime.c signature is genuinely
            # `int64_t int_abspath(int64_t, int64_t)` (a boxed char*,
            # like int_dirname below) — but gimple_exprtypes.py's own
            # local-variable-type inference (`fn_return_types`-style
            # scan, ~line 840) has always declared os.path.abspath()
            # results 'char *' for every CONSUMER of this call (matches
            # the real semantic: it's a path string). Returning the raw
            # 'int64_t' call result here left that declared-vs-actual
            # mismatch for the assignment/declaration lowering to
            # silently paper over, invisible until a caller's C
            # declared type and this call's C return type collided in
            # a single statement with no implicit int64_t->char*
            # conversion allowed. Cast explicitly here (same pattern
            # 'expanduser' a few lines up already uses, just via a
            # runtime function whose C signature already says char*
            # instead of needing this local cast) so this call's own
            # returned (type, value) pair matches what every caller
            # already assumes. Found via module_loader.py's
            # `cwd = os.path.abspath(os.getcwd())`.
            arg_type, arg_val = gen.lower_expr(node.args[0])
            arg_type, arg_val = _path_text(gen, arg_type, arg_val)
            t = gen._call_expr('int64_t', 'int_abspath', [('int64_t', '0'), (arg_type, arg_val)])
            cast = gen._cast('char *', t)
            return 'char *', cast
        elif outer_member == 'dirname' and len(node.args) == 1:
            # Same boxed-int64_t-vs-declared-char* mismatch as abspath
            # just above; identical fix.
            arg_type, arg_val = gen.lower_expr(node.args[0])
            if gimple_ctypes.TypeLattice.is_word_or_bytes(arg_type):
                t = gen._call_expr('int64_t', 'mojo_os_path_dirname_w', [('int64_t', gen._to_int64(arg_type, arg_val))])
                gen._word_mark_dyn(t)   # str or bytes, by the argument's kind
                return 'int64_t', t
            t = gen._call_expr('int64_t', 'int_dirname', [('int64_t', '0'), (arg_type, arg_val)])
            cast = gen._cast('char *', t)
            return 'char *', cast
        elif outer_member == 'join':
            t = gen._new_temp('int64_t')
            _join_has_spread = any(
                isinstance(_ja, UnaryOp) and _ja.op == '*'
                for _ja in node.args)
            if len(node.args) == 0:
                gen._cast_into(t, 'int64_t', '0')
            elif len(node.args) == 1 and not _join_has_spread:
                # os.path.join(*list) — single arg is a MojoList*
                arg_type, arg_val = gen.lower_expr(node.args[0])
                if gimple_ctypes.TypeLattice.is_list(arg_type):
                    gen._emit_call('int64_t', t, 'int_join_list', [('int64_t', '0'), (arg_type, arg_val)])
                elif gimple_ctypes.TypeLattice.is_word(arg_type):
                    # might be word; try word join if unsure
                    gen._emit_call('int64_t', t, 'mojo_os_path_join_w', [('int64_t', '0'), (arg_type, arg_val), ('int64_t', '0')])
                else:
                    # Single non-list arg: just return it
                    gen._emit_call('int64_t', t, 'int_join', [('int64_t', '0'), (arg_type, arg_val), ('int64_t', '0')])
            elif _join_has_spread or len(node.args) > 2:
                # `os.path.join(d, *parts, suffix)` (a `*` spread mixed
                # with fixed args, or 3+ args): the old 2-arg fast path
                # BELOW silently dropped every arg past the second, and
                # the spread pass-through handed the raw MojoList to
                # `int_join` as if it were one path part. Real divergence
                # found via `_resolve_test_relative_module`'s
                # `os.path.join(d, *rel_parts, '__init__.mojo')` under
                # stage2: the candidate path came out wrong, so a sibling
                # import from a `stage2` CWD never resolved and every
                # imported function became a weak stub. Build ONE
                # MojoList of all parts (expanding spreads) and join it.
                _jl = gen._new_temp('MojoList *')
                gen._rt_into(_jl, 'mojo_list_new', [])
                for _ja in node.args:
                    if isinstance(_ja, UnaryOp) and _ja.op == '*':
                        _jat, _jav = gen.lower_expr(_ja.operand)
                        if gimple_ctypes.TypeLattice.is_list(_jat):
                            _jcat = gen._call_expr(
                                'MojoList *', 'mojo_list_concat',
                                [('MojoList *', _jl), ('MojoList *', _jav)])
                            gen._copy(_jl, _jcat)
                            continue
                        _javs = _jav if gimple_ctypes.TypeLattice.is_cstr(_jat) else gen._stringify_value(_jat, _jav)
                        gen._emit_call('void', '', 'mojo_list_append_str',
                                       [('MojoList *', _jl), ('char *', _javs)])
                    else:
                        _jat, _jav = gen.lower_expr(_ja)
                        _javs = _jav if gimple_ctypes.TypeLattice.is_cstr(_jat) else gen._stringify_value(_jat, _jav)
                        gen._emit_call('void', '', 'mojo_list_append_str',
                                       [('MojoList *', _jl), ('char *', _javs)])
                gen._emit_call('int64_t', t, 'int_join_list', [('int64_t', '0'), ('MojoList *', _jl)])
            else:
                # os.path.join(a, b) — two path args
                arg_type, arg_val = gen.lower_expr(node.args[0])
                arg2_type, arg2_val = gen.lower_expr(node.args[1])
                if gimple_ctypes.TypeLattice.is_word(arg_type) or gimple_ctypes.TypeLattice.is_word(arg2_type) or gimple_ctypes.TypeLattice.is_bytes(arg_type) or gimple_ctypes.TypeLattice.is_bytes(arg2_type):
                    # Each operand through `_to_int64`, which lands it in a
                    # temp: a bare `(int64_t)(intptr_t)<val>` is not a GIMPLE
                    # call operand ("invalid argument to gimple call"), which
                    # broke `os.path.join(self.dir, f"{name}.c")` whenever
                    # the first part was a word-typed attribute.
                    gen._emit_call('int64_t', t, 'mojo_os_path_join_w', [('int64_t', gen._to_int64(arg_type, arg_val)), ('int64_t', gen._to_int64(arg2_type, arg2_val))])
                else:
                    gen._emit_call('int64_t', t, 'int_join', [('int64_t', '0'), (arg_type, arg_val), (arg2_type, arg2_val)])
            return 'int64_t', t
        elif outer_member == 'exists' and len(node.args) == 1:
            arg_type, arg_val = gen.lower_expr(node.args[0])
            if gimple_ctypes.TypeLattice.is_word_or_bytes(arg_type):
                _tw = gen._call_expr('int64_t', 'mojo_os_path_exists_w', [('int64_t', gen._to_int64(arg_type, arg_val))])
                t = gen._cast('int', _tw)   # the runtime's word wrapper returns int64_t
            else:
                t = gen._call_expr('int', 'int_exists', [('int64_t', '0'), (arg_type, arg_val)])
            return 'int', t
        elif outer_member == 'isdir' and len(node.args) == 1:
            arg_type, arg_val = gen.lower_expr(node.args[0])
            if gimple_ctypes.TypeLattice.is_word_or_bytes(arg_type):
                _tw = gen._call_expr('int64_t', 'mojo_os_path_isdir_w', [('int64_t', gen._to_int64(arg_type, arg_val))])
                t = gen._cast('int', _tw)   # the runtime's word wrapper returns int64_t
            else:
                t = gen._call_expr('int', 'int_isdir', [('int64_t', '0'), (arg_type, arg_val)])
            return 'int', t
        elif outer_member == 'isabs' and len(node.args) == 1:
            # os.path.isabs(p) → check if first char is '/'
            arg_type, arg_val = gen.lower_expr(node.args[0])
            arg_val = _text_arg(gen, arg_type, arg_val)
            t = gen._new_temp('int')
            # `p != 0 && *p == '/'` short-circuits (must not deref a
            # NULL p), so it CANNOT be a compact C `&&` expression —
            # -fgimple rejects `_t = (p != 0 && *p == '/')` ("expected
            # expression before '('"). Branch: p non-null (via
            # _ensure_bool_cond's pointer check) gates the deref.
            bb_true = gen._new_bb(); bb_false = gen._new_bb(); bb_merge = gen._new_bb()
            nonnull = gen._ensure_bool_cond('char *', arg_val)
            gen._cond_goto(f"{nonnull}", bb_true, bb_false)
            gen._emit_label(bb_true)
            # GIMPLE: a memory deref must be its own statement — load
            # *p into a char temp, then compare (a bare `_t = (*p ==
            # '/')` is rejected: "expected expression before '('").
            ch = gen._new_temp('char')
            build.assign(gen, f'{ch}', f'*{arg_val}')
            # GIMPLE: compare as ints (a char-vs-char-literal compare
            # is a "mismatching comparison operand types").
            ci = gen._cast('int', ch)
            eq = gen._new_temp('_Bool')
            gen._binop_into(eq, f"{ci}", '==', '47')
            gen._cast_into(t, 'int', eq)
            gen._goto(bb_merge)
            gen._emit_label(bb_false)
            gen._cast_into(t, 'int', '0')
            gen._emit_label(bb_merge)
            return 'int', t
        elif outer_member == 'normpath' and len(node.args) == 1:
            # os.path.normpath(p): the real lexical normalization
            # (`int_normpath`, posixpath semantics). It used to return `p`
            # unchanged, so a path built with `..` stayed unnormalized and
            # the self-hosted binary's `#line` directives and module-path
            # keys spelled `.../stage2/../mojo/x.py` where the Python
            # reference spells `.../mojo/x.py`.
            arg_type, arg_val = gen.lower_expr(node.args[0])
            arg_type, arg_val = _path_text(gen, arg_type, arg_val)
            t = gen._call_expr('int64_t', 'int_normpath', [('int64_t', '0'), (arg_type, arg_val)])
            cast = gen._cast('char *', t)
            return 'char *', cast
        elif outer_member == 'isfile' and len(node.args) == 1:
            # os.path.isfile(p) — real S_ISREG stat check (int_isfile in
            # runtime/fire_runtime.c), mirroring the isdir/exists cases
            # above. Previously a literal-0 stub ("not a file"), which
            # made `if not os.path.isfile(p): continue` unconditional —
            # every loop iteration silently skipped (found via
            # Tools/unicode/gencodec.py's convertdir()).
            arg_type, arg_val = gen.lower_expr(node.args[0])
            if gimple_ctypes.TypeLattice.is_word_or_bytes(arg_type):
                _tw = gen._call_expr('int64_t', 'mojo_os_path_isfile_w', [('int64_t', gen._to_int64(arg_type, arg_val))])
                t = gen._cast('int', _tw)   # the runtime's word wrapper returns int64_t
            else:
                t = gen._call_expr('int', 'int_isfile', [('int64_t', '0'), (arg_type, arg_val)])
            return 'int', t
        elif outer_member == 'getmtime' and len(node.args) == 1:
            # os.path.getmtime(p): the real stat mtime (`mojo_os_path_getmtime`). It had no case and fell to a
            # dynamic attribute lookup (`AttributeError: getmtime`) in the compiled compiler.
            _gm_t, _gm_v = gen.lower_expr(node.args[0])
            if not gimple_ctypes.TypeLattice.is_cstr(_gm_t):
                _gm_v = gen._cast('char *', gen._ensure_local(_gm_t, _gm_v))
            return 'double', gen._call_expr('double', 'mojo_os_path_getmtime', [('char *', _gm_v)])
        elif outer_member == 'relpath' and 1 <= len(node.args) <= 2:
            # os.path.relpath(p[, start]) -- the real posixpath answer
            # (`int_relpath`). It was the identity, so the self-hosted
            # compiler named its own modules by their absolute paths.
            _rp_t, _rp_v = gen.lower_expr(node.args[0])
            if len(node.args) == 2:
                _rs_t, _rs_v = gen.lower_expr(node.args[1])
            else:
                _rs_t, _rs_v = 'char *', gen._new_val('char *', '(char *)0')
            if not gimple_ctypes.TypeLattice.is_cstr(_rp_t):
                _rp_v = gen._cast('char *', gen._ensure_local(_rp_t, _rp_v))
            if not gimple_ctypes.TypeLattice.is_cstr(_rs_t):
                _rs_v = gen._cast('char *', gen._ensure_local(_rs_t, _rs_v))
            return 'char *', gen._call_expr('char *', 'int_relpath',
                                            [('char *', _rp_v), ('char *', _rs_v)])
        elif outer_member == 'samefile' and len(node.args) == 2:
            # os.path.samefile(a, b) -- stats both (int_samefile). It had
            # no case here and fell to the scalar stub, `0`, so the
            # self-hosted compiler never recognised its own source
            # directory (module_loader's python-sibling gate).
            _sa_t, _sa_v = gen.lower_expr(node.args[0])
            _sb_t, _sb_v = gen.lower_expr(node.args[1])
            t = gen._call_expr('int', 'int_samefile',
                               [(_sa_t, _sa_v), (_sb_t, _sb_v)])
            return '_Bool', gen._cmp(f"{t}", '!=', '0')
        elif outer_member == 'realpath' and len(node.args) == 1:
            # os.path.realpath(p) — real runtime support via POSIX
            # realpath(3) (int64_t_realpath, already used by the
            # pathlib.Path.resolve() case above — see its docstring).
            # This os.path.* dispatch had every OTHER sibling
            # (basename/splitext/split/.../isfile/relpath) but no case
            # for 'realpath' at all, so it fell all the way through
            # this whole os.path.* chain (func.obj is the MemberExpr
            # `os.path`, not a plain IdentExpr, so the generic
            # "module_name.method(...)" dispatch just below never
            # matches either) to the final scalar-receiver fallback,
            # which stubs any unrecognized method to a literal `0` --
            # every self-hosted `os.path.realpath(x)` silently returned
            # NULL. Root cause of BLOW.md's ~15.8 GB/180 G-instruction
            # fixed compile-time cost: the backend's
            # `module_gen.py` self-host predicate compared two
            # `os.path.realpath(...)` results, both of which came back
            # 0 == 0 (trivially equal) for ANY input directory once
            # compiled, so it always classified every compile as
            # "compiling the compiler's own source" and re-tokenized
            # this project's entire source tree on every invocation.
            arg_type, arg_val = gen.lower_expr(node.args[0])
            arg_type, arg_val = _path_text(gen, arg_type, arg_val)
            t = gen._call_expr('char *', 'int64_t_realpath', [(arg_type, arg_val)])
            return 'char *', t
    return None


def _lmc_exc_super_init(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`super().__init__(*args)` in an exception class whose bases are builtin
    exceptions: record the live exception's message, which is `str(e)`.

    CPython's `str(e)` is '' for no arguments, `str()` of a sole argument, and
    the `str()` of the argument tuple otherwise."""
    line = getattr(node, 'line', 0)

    def _str_of(x):
        return gimple_ctypes.CallExpr(
            func=gimple_ctypes.IdentExpr(name='str', line=line), args=[x], kwargs=[], line=line)

    args = list(node.args)
    empty = gimple_ctypes.StringLiteral(value='', line=line)
    spread = None
    if (len(args) == 1 and isinstance(args[0], gimple_ctypes.UnaryOp)
            and _gmm_as_str(args[0].op) == '*'):
        spread = args[0].operand
    if spread is not None:
        def _count(n):
            return gimple_ctypes.CompareChain(
                operands=[gimple_ctypes.CallExpr(
                    func=gimple_ctypes.IdentExpr(name='len', line=line), args=[spread],
                    kwargs=[], line=line), gimple_ctypes.IntLiteral(value=n, line=line)],
                ops=['=='], line=line)
        first = gimple_ctypes.SubscriptExpr(
            obj=spread, index=gimple_ctypes.IntLiteral(value=0, line=line), line=line)
        text = gimple_ctypes.TernaryExpr(
            condition=_count(1), then_val=_str_of(first),
            else_val=gimple_ctypes.TernaryExpr(
                condition=_count(0), then_val=empty, else_val=_str_of(spread),
                line=line),
            line=line)
    elif not args:
        text = empty
    elif len(args) == 1:
        text = _str_of(args[0])
    else:
        text = _str_of(gimple_ctypes.TupleExpr(elements=args, line=line))
    mt, mv = gen.lower_expr(text)
    if gimple_ctypes.TypeLattice.is_cstr(mt):
        gen._rt_void('mojo_exc_msg_set', [
            gen._call_expr('char *', 'mojo_str_dup_registered', [('char *', _gmm_as_str(mv))])])
    return 'int64_t', gen._new_val('int64_t', '(int64_t)0')


def _lmc_super_call(gen, node: gimple_ctypes.CallExpr, func) -> tuple[str, str]:
    """`super().method(...)`: call the first base class's method.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    base_name = None
    cur_struct = getattr(gen, '_current_struct_name', None)
    method = func.member
    # Walk the bases IN DECLARATION ORDER (Python MRO order for the
    # non-diamond hierarchies this codegen models) and pick the first
    # base that BOTH has a resolvable StructDef AND actually DEFINES
    # the called method (`{Base}_{method}` registered as a compiled
    # function, or a known method-signature entry). The old behavior
    # stopped at the FIRST struct-typed base regardless of what it
    # defines: zipfile/_path's `CompleteDirs(InitializedState,
    # zipfile.ZipFile)` then resolved `super().getinfo(...)`/
    # `super().namelist()` to `{InitializedState}_getinfo`/`_namelist`
    # — symbols NOTHING defines (the mix-in doesn't have those
    # methods; they live on the SECOND base) — satisfying -fgimple
    # against a weak stub declaration but failing the final LINK with
    # "Undefined symbols". A base whose own merged view carries the
    # method via inheritance still counts: its `{Base}_{method}`
    # C symbol may not exist, so ONLY bases with a direct definition
    # are eligible; if NO base directly defines the method there is
    # nothing to call — degrade to the same evaluate-args-and-no-op
    # convention the no-resolvable-base case below already uses
    # rather than emitting an unresolvable symbol.
    def _base_defines_method(b):
        return (f"{b}_{gimple_ctypes._safe_name(method)}" in gen.func_return_types
                or _gmm_sms_key(b, method) in gen._struct_method_signatures)
    for b in (gen._struct_bases.get(_gmm_as_str(cur_struct)) or []) if cur_struct else ():
        # Only a base with an actual known definition (fields/methods
        # registered in struct_field_types) has a real C function to
        # call into. A base we never resolved a StructDef for — e.g.
        # an external/unmodeled class like html.parser.HTMLParser —
        # has no native method to link against.
        if b in gen.struct_field_types and _base_defines_method(b):
            base_name = b
            break
    if (base_name is None and method == '__init__' and cur_struct
            and gimple_ctypes._is_user_exception_class(gen, _gmm_as_str(cur_struct))):
        return _lmc_exc_super_init(gen, node)
    if base_name is None:
        # No resolvable base DEFINES the method: there is nothing to
        # call. Still evaluate the arguments for side effects, then
        # no-op — the same "can't fully support this construct,
        # degrade gracefully" convention _stub_only_modules below
        # uses for symbols with no native definition, rather than
        # emitting an unresolvable call.
        if method == '__new__':
            # Check if it's type.__new__ style call (possibly with **kwargs unpacking)
            args = list(node.args)
            # Remove trailing ** unpacking if it's just empty kwargs
            if args and hasattr(args[-1], 'op') and getattr(args[-1], 'op') == '**':
                args = args[:-1]
            if len(args) == 4:
                try:
                    fake = gimple_ctypes.CallExpr(func=gimple_ctypes.MemberExpr(obj=gimple_ctypes.IdentExpr(name='type'), member='__new__'), args=args, kwargs=[])
                    return ggc._lower_call(gen, fake)
                except Exception:
                    pass
        for a in node.args:
            gen.lower_expr(a)
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0')
    self_type, self_val = gen.lower_expr(gimple_ctypes.IdentExpr(name='self', line=getattr(node, 'line', 0)))
    # The DERIVED receiver, kept for the presence set below: the cast to
    # the base pointer type is correct for the method call, but the
    # presence words live in the DERIVED struct — the base's own layout
    # may carry no `__mojo_present` array at all. A bare local (the method's
    # own `self` parameter), since GIMPLE rejects a parenthesized component
    # base.
    _self_derived = gen._ensure_local(self_type, self_val)
    fake_obj_type = f"{base_name} *"
    # `self`'s REAL declared C type is the DERIVED struct (e.g.
    # `_LiteralGenericAlias *`), not `fake_obj_type` (the base
    # struct pointer type used below purely for method-resolution
    # bookkeeping in `_lower_struct_method_call`). Passing `self_val`
    # unchanged used to lie to `_emit_call`'s own arg-coercion pass
    # (gimple_codegen.py's `_emit_call`): since it saw the caller's
    # claimed arg type (`fake_obj_type`) already equal the callee's
    # declared param type (also `fake_obj_type`, i.e. `{base_name}
    # *`), it skipped emitting any cast — producing a real C
    # pointer-type mismatch at the call site GCC correctly flagged
    # ("passing argument 1 ... from incompatible pointer type"),
    # confirmed via a `super().__dir__()`/`__mro_entries__()`/
    # `copy_with()` multi-level-inheritance repro against
    # Lib/typing.py's `_LiteralGenericAlias`/`_SpecialGenericAlias`/
    # `_CallableType`/etc. chains (~11 occurrences in a `fire.py
    # build Lib/subprocess.py` run). A base-class pointer cast is
    # always a valid, safe C conversion (same struct-pointer-cast
    # convention every OTHER method-dispatch site in this file
    # already relies on for its own `(StructName *)obj_val` casts),
    # so materialize it here instead of merely asserting it via the
    # type label.
    if self_type != fake_obj_type:
        self_val = gen._cast(fake_obj_type, self_val)
    # STATIC binding: `super().m()` is the base's own definition, never the
    # virtual dispatch (that would call back into this very override --
    # `Square.info`'s `super().info()` recursed until the stack died,
    # classes/19_super_init).
    _ret_t, _ret_v = gen._lower_struct_method_call(self_val, fake_obj_type,
                                                   func.member, node,
                                                   virtual=False)
    if func.member == '__init__' and cur_struct:
        # `super().__init__` writes the base's fields straight into THIS
        # instance, but the derived struct presence-tracks a base field
        # whenever the class's OWN __init__ does not assign it (see
        # _mark_presence_field): `c.name` after `super().__init__(name)`
        # then raised AttributeError, because the base constructor wrote
        # through its own emission and never set the derived's bit. Set
        # the derived bits for exactly the fields the base constructor
        # assigns; a derived __init__ that skips super() leaves them
        # clear, which keeps CPython's AttributeError for the attribute
        # that was never set.
        _sd6 = (getattr(gen, '_struct_def_nodes', None) or {}).get(_gmm_as_str(cur_struct))
        _base_sd6 = (getattr(gen, '_struct_def_nodes', None) or {}).get(base_name)
        if _sd6 is not None and _base_sd6 is not None:
            for _bm6 in _base_sd6.methods:
                if _gmm_as_str(getattr(_bm6, 'name', '')) != '__init__':
                    continue
                _assigned6 = set()
                for _n6 in _walk_ast(_bm6.body):
                    _tgts6 = []
                    if isinstance(_n6, AssignStmt):
                        _tgts6 = [_n6.target]
                    elif isinstance(_n6, MultiAssignStmt):
                        _tgts6 = list(_n6.targets)
                    for _t6 in _tgts6:
                        _leaves6 = [_t6]
                        if isinstance(_t6, (TupleExpr, ListExpr)):
                            _leaves6 = list(_t6.elements)
                        for _lf6 in _leaves6:
                            if (isinstance(_lf6, MemberExpr) and isinstance(_lf6.obj, IdentExpr)
                                    and _as_str(_lf6.obj.name) == 'self'):
                                _assigned6.add(_as_str(_lf6.member))
                for _f6 in sorted(_assigned6):
                    # No parens around the receiver: GIMPLE rejects a
                    # parenthesized component base (`(self)->x` is "expected
                    # expression before '('"). `self` here is the method's
                    # own parameter, a bare local.
                    gimple_ctypes.presence_set_emit(gen, _sd6, _f6,
                                                    f"{_self_derived}", '->')
                break
    return _ret_t, _ret_v


def _lmc_taskgroup_wait(gen, _wait_obj) -> tuple[str, str]:
    """`tg.wait()` on a task-group variable: run and collect every task.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    tg_api = gen._taskgroup_var_api[_wait_obj.name]
    list_expr = _wait_obj.name
    if tg_api.get('stackswitch'):
        # A3 stack-switch backend: each handle in the group is a
        # MojoGenerator constructed (not scheduled) by its
        # `{base}_start` call -- drive each to completion via
        # `__mojo_async_run_gen` (the same drive the single-task
        # stack-switch `.wait()` rewrite uses, see gimple_gen_coro.
        # _rewrite_asyncio_run), then destroy it. No cpp-scheduler
        # drain (`mojo_async_run_until_complete`) and no `{base}_
        # translate_pending_exc` (the stack-switch trampoline emits
        # neither) -- exception propagation matches the single-task
        # stack-switch path exactly (via the resume contract).
        len64 = gen._rt_call('int64_t', 'mojo_list_len', [f"{list_expr}"])
        idx64 = gen._new_val('int64_t', "(int64_t)0")
        bb_cond = gen._new_bb(); bb_body = gen._new_bb(); bb_after = gen._new_bb()
        gen._loop_head(idx64, len64, bb_cond, bb_body, '', bb_after, False)
        raw_h = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [f"{list_expr}", idx64])
        gen._rt_void('__mojo_async_run_gen', [raw_h])
        gen._rt_void('__mojo_gen_destroy', [raw_h])
        gen._loop_tail(idx64, bb_cond, '', bb_after, False)
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0')
    gen._rt_void('mojo_async_run_until_complete', [])
    if tg_api['base'] is not None:
        base = tg_api['base']
        len64 = gen._rt_call('int64_t', 'mojo_list_len', [f"{list_expr}"])
        idx64 = gen._new_val('int64_t', "(int64_t)0")
        bb_cond = gen._new_bb(); bb_body = gen._new_bb()
        bb_post = gen._new_bb(); bb_after = gen._new_bb()
        gen._loop_head(idx64, len64, bb_cond, bb_body, bb_post, bb_after, False)
        raw_h = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [f"{list_expr}", idx64])
        h_expr = gen._cast('MojoAsync *', raw_h)
        gen._rt_void(f"{base}_translate_pending_exc", [f"{h_expr}"])
        # 'int', not '_Bool' -- see the identical comment on this
        # same pattern a bit further up in this method.
        pending_t = gen._rt_call('int', 'mojo_exc_pending_get', [])
        bb_pending = gen._new_bb()
        bb_ok = gen._new_bb()
        gen._cond_goto(pending_t, bb_pending, bb_ok)
        gen._emit_label(bb_pending)
        gen._rt_void('mojo_exc_pending_set', ['0'])
        gen._rt_void(f"{base}_destroy", [f"{h_expr}"])
        gen._rt_void('mojo_raise', [])
        gen._emit_label(bb_ok)
        gen._rt_void(f"{base}_destroy", [f"{h_expr}"])
        gen._loop_tail(idx64, bb_cond, bb_post, bb_after, False)
    return 'int64_t', gen._new_val('int64_t', '(int64_t)0')


def _lmc_taskgroup_create_task(gen, node: gimple_ctypes.CallExpr, _wait_obj) -> tuple[str, str]:
    """`tg.create_task(coro)` on a task-group variable.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    tg_api = gen._taskgroup_var_api[_wait_obj.name]
    _resolved = gen._resolve_and_start_task(node.args[0])
    if _resolved is None:
        raise RuntimeError(
            "cannot compile module: TaskGroup.create_task(...) is "
            "only supported for a call to another compiled async "
            "function this module already compiled -- falling "
            "back to interpreting this module from source instead")
    handle, api = _resolved
    if tg_api['base'] is not None and tg_api['base'] != api['base']:
        raise RuntimeError(
            "cannot compile module: this TaskGroup already holds "
            f"tasks of a different compiled async unit ({tg_api['base']!r} "
            f"vs {api['base']!r}) -- this codegen only supports a "
            "single, homogeneous task type per TaskGroup -- falling "
            "back to interpreting this module from source instead")
    tg_api['base'] = api['base']
    tg_api['value_ctype'] = api['value_ctype']
    if api.get('stackswitch'):
        tg_api['stackswitch'] = True
    handle_i64 = gen._cast('int64_t', f"{handle}")
    gen._rt_void('mojo_list_append_int', [f"{_wait_obj.name}", handle_i64])
    return 'int64_t', gen._new_val('int64_t', '(int64_t)0')


def _lmc_async_wait(gen, _wait_obj) -> tuple[str, str]:
    """`task.wait()` on a variable that holds one async task.

    One arm of `_lower_method_call`, which tests the condition and calls this."""
    api = gen._async_var_api[_wait_obj.name]
    if api.get('stub'):
        # See _lower_call's create_task/create_raising_task stub
        # branch — this handle names a real async function this
        # codegen couldn't compile (documented, narrow degrade for
        # provably-unreachable dead code, not silent wrongness).
        # `.wait()` on it degrades the exact same way: a loud,
        # honest runtime abort() instead of trying to call
        # nonexistent extern "C" API functions for a `base` that
        # was never generated.
        build.call_void(gen, 'fprintf', ['stderr',
            '"mojo: .wait() reached on a stub '
            'create_task/create_raising_task handle (deliberate '
            'stub -- see gimple_codegen.py\'s _lower_call comment) '
            '-- aborting\\n"'], True)
        gen._rt_void('abort', [])
        result = gen._new_val('int64_t', '(int64_t)0')
        return 'int64_t', result
    base, vct = api['base'], api['value_ctype']
    handle_expr = _wait_obj.name
    gen._rt_void('mojo_async_run_until_complete', [])
    gen._rt_void(f"{base}_translate_pending_exc", [f"{handle_expr}"])
    # 'int', not '_Bool': fire_runtime.h's real prototype is `int
    # mojo_exc_pending_get(void);` -- a '_Bool'-typed temp here is
    # invalid under STRICT `-fgimple` mode ("invalid conversion in
    # gimple call"), confirmed via a hand-reduced repro. Silently
    # tolerated everywhere this pattern was reached before (every
    # existing passing test's own `.wait()` call sites all
    # compile through gen_func's LENIENT, non-`__GIMPLE`-tagged
    # top-level function path, which accepts the implicit int->
    # _Bool narrowing the same way ordinary C does) -- first
    # surfaced for real once `.wait()` became reachable from
    # inside a strict-`__GIMPLE` NESTED closure (test_locks.mojo's
    # `test_atomic()` calling `tg.wait(...)` transitively via the
    # gap-(1) transitive-capture-propagation fix). `int` still
    # works identically as an `if (pending_t) ...` condition.
    pending_t = gen._rt_call('int', 'mojo_exc_pending_get', [])
    bb_pending = gen._new_bb()
    bb_ok = gen._new_bb()
    gen._cond_goto(pending_t, bb_pending, bb_ok)
    gen._emit_label(bb_pending)
    gen._rt_void('mojo_exc_pending_set', ['0'])
    gen._rt_void(f"{base}_destroy", [f"{handle_expr}"])
    gen._rt_void('mojo_raise', [])
    gen._emit_label(bb_ok)
    # A genuinely void-returning task (mutable-capture project:
    # `create_task(inc())` where `inc()`'s whole body is side
    # effects on a captured variable, no `return <value>` at all --
    # test_locks.mojo's own `inc()` shape) has no real `current_
    # value` to read back -- a `void` GIMPLE local is invalid C, and
    # `{base}_value`'s own C++ body has nothing meaningful to
    # return for this case anyway. Mirrors `_emit_asyncio_run_
    # drive`'s identical void-skip exactly (the same underlying
    # `_start`/`_value`/`_destroy` API, just reached via `.wait()`
    # instead of `asyncio.run(...)`) -- this exact combination
    # (`create_task`+`.wait()` on a VOID async function) was never
    # exercised before the mutable-capture work, since every prior
    # `create_task`/`.wait()` test drove a value-returning task.
    if gimple_ctypes.TypeLattice.is_void(vct):
        gen._rt_void(f"{base}_destroy", [f"{handle_expr}"])
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0')
    result = gen._rt_call(vct, f"{base}_value", [f"{handle_expr}"])
    gen._rt_void(f"{base}_destroy", [f"{handle_expr}"])
    return vct, result


def _class_attr_callable_call(gen, node):
    """`Cls.attr(args)` where `attr` is a class-body attribute whose VALUE is a
    callable (a function, or a module member reached through an alias): the
    call goes through the attribute's own `_classattr_` global, which the class
    body's store wrote the function's address into.

    Without this the callee was looked up dynamically on the class value. That
    value is the class's type TAG (`(int64_t)67LL`), not an object pointer, so
    the runtime's getattr never reaches the class-attribute reader and the read
    raised `AttributeError: attr` (`class C: f = h.double_it` then `C.f(21)`).
    A literal-valued attribute is not callable, so it is not routed here; a
    method of the same name keeps its own meaning. Returns None when the call
    is not this shape."""
    func = node.func
    if not isinstance(func.obj, gimple_ctypes.IdentExpr):
        return None
    _cls = _as_str(func.obj.name)
    if (_cls not in gen._struct_bases or _cls in gen.var_types
            or _cls in gen._global_var_types):
        return None
    _attr = _as_str(func.member)
    _gname = (gen._class_attrs.get(_cls) or {}).get(_attr)
    if _gname is None or _attr in (gen._struct_method_names.get(_cls) or ()):
        return None
    if _as_str(_gname) not in gen._callable_cattr_globals:
        return None
    _gtype = gen._global_var_types.get(_gname, 'int64_t')
    _fv = _cattr_read(gen, _gname, _gtype)
    return gen._lower_fnptr_call_value('void *', gen._cast('void *', _fv), node, 'int64_t')


def _erased_span_local_receiver(gen, node):
    """`(ctype, value)` for a method call whose receiver is a LOCAL whose
    proven Mojo type is an erased fat-pointer mention (`Span[X, o]`), else None.

    Such a local is a BOXED WORD at the C level — `var interval = stack.pop()`
    from a `List[Span[T, origin]]` is an `int64_t` slot holding the span header —
    so `interval.unsafe_ptr()` reached the word-receiver stub and emitted
    `/* int64_t.unsafe_ptr() stubbed */`, leaving `Span_unsafe_ptr` (the builtin
    name nothing defines) in the caller's reference set. The proof of the local's
    type is the whole difference between a stub and the materialized instance's
    real method: cast the word to the instance pointer and lower it as an
    ordinary struct-method call on the instance's cname, which composes
    `{instance}_{method}` exactly as a `Span *` receiver does.

    Only fires where the unit knows the struct's source
    (`_imported_generic_structs`, an isolated instantiation), so an ordinary
    module keeps its existing lowering byte for byte."""
    f = getattr(node, 'func', None)
    obj = getattr(f, 'obj', None)
    method = getattr(f, 'member', None)
    if not isinstance(obj, gimple_ctypes.IdentExpr) or not isinstance(method, str):
        return None
    name = _gmm_as_str(obj.name)
    if not name or name in (gen.struct_field_types or {}):
        return None
    import mojo.backend_gimple.emit_resolve as _er
    mt = _er._proven_local_mojo_type(gen, name)
    if not isinstance(mt, str) or '[' not in mt:
        return None
    base = mt.split('[', 1)[0].strip()
    if base not in gimple_ctypes.ERASED_SPAN_STRUCTS:
        return None
    if base not in (getattr(gen, '_imported_generic_structs', None) or {}):
        return None
    inner = mt[mt.find('[') + 1:]
    if inner.endswith(']'):
        inner = inner[:-1]
    args = [a.strip() for a in gimple_ctypes._split_top_level_commas(inner)
            if a.strip()]
    if not args:
        return None
    for a in args:
        if not gimple_exprtypes._is_concrete_type_arg(a, gen.struct_field_types):
            return None
    cname = gen._ensure_generic_struct(base, args)
    if not cname:
        return None
    _wt, _wv = gen.lower_expr(obj)
    ip = gen._ensure_local('int64_t', _wv)
    tp = gen._new_temp(_gmm_as_str(cname) + ' *')
    build.assign(gen, tp, '(%s *) %s' % (_gmm_as_str(cname), ip))
    return (_gmm_as_str(cname) + ' *', tp)


def _lower_variadic_consume_elements(gen, node):
    """`recv^.consume_elements(handler)` on a variadic receiver collapsed
    to `MojoList *`, lowered as the method's own body shape:
    `for i in range(len(recv)): handler(i, recv[i])`.

    `VariadicList.consume_elements` is an ordinary method on the real
    struct, but a `var *args` parameter never materializes that struct:
    it is typed `MojoList *` from the start, so method dispatch found no
    candidate and the call stubbed to a silent 0 -- the loop vanished and
    every variadic container `__init__` (LinkedList, List, Deque) built
    an EMPTY list from its elements (measured: the variadic
    `LinkedList.__init__` body ended in `_t6 = 0;` with the handler never
    called). Declines (None) unless the receiver is statically
    `MojoList *` and the handler is a local nested def with a registered
    lifted signature; the caller then takes the old path unchanged. The
    element fetch suffix follows the handler's declared element ctype
    (the same `list_suffix` choice a subscript read makes), with a
    coercion from the fetched word when the two differ."""
    _handler = node.args[0]
    _fname = _as_str(_handler.name)
    _env_var = _as_str(gen._closure_envs.get(_fname, ''))
    _ci_by_func = gen._all_closures.get(gen.current_func_name, {})
    _ci = _ci_by_func.get(_fname) if _ci_by_func else None
    if _ci is None:
        return None
    if not gimple_ctypes.TypeLattice.is_list(_as_str(gen._quick_type(node.func.obj))):
        return None
    _lifted = _as_str(_ci.lifted_name)
    _params = gen.func_param_types.get(_lifted, [])
    _has_env = len(_env_var) > 0
    _elt_idx = 2 if _has_env else 1
    if len(_params) <= _elt_idx:
        return None
    _elt_t = _as_str(_params[_elt_idx])
    _ot, _ov = gen.lower_expr(node.func.obj)
    _lv = gen._ensure_local(_ot, _ov)
    _len = gen._rt_call('int64_t', 'mojo_list_len', [_lv])
    _idx = gen._new_val('int64_t', '(int64_t)0')
    bb_cond = gen._new_bb(); bb_body = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(_idx, _len, bb_cond, bb_body, '', bb_after, False)
    _suf = gimple_ctypes.TypeLattice.list_suffix(_elt_t)
    if _suf == 'str':
        _raw_t = 'char *'
    elif gimple_ctypes.TypeLattice.is_double(_suf):
        _raw_t = 'double'
    else:
        _raw_t = 'int64_t'
    if _suf == gimple_ctypes.LIST_SUFFIX_INT:
        # The loop-controlled int fetch: the lenient inlinable twin (the
        # load stays in this TU instead of a registry-probing call).
        _raw = gen._rt_call(_raw_t, 'mojo_list_get_int_fast_lenient', [_lv, _idx])
    else:
        _raw = gen._rt_call(_raw_t, 'mojo_list_get_' + _suf, [_lv, _idx])
    _elt = _raw
    if _raw_t != _elt_t:
        _elt = gen._new_temp(_elt_t)
        gen._safe_coerce_emit(_raw_t, _elt_t, _raw, _elt)
    _pairs = []
    if _has_env:
        _pairs.append((_as_str(_params[0]), _env_var))
    _pairs.append(('int64_t', _idx))
    _pairs.append((_elt_t, _elt))
    gen._void_call(gimple_ctypes._safe_name(_lifted), _pairs)
    gen._loop_tail(_idx, bb_cond, '', bb_after, False)
    return 'int64_t', gen._new_val('int64_t', '(int64_t)0')


def _mh_slots_and_defs(gen):
    """`(handle-slot names, definer names)` for the TU whose statements are
    `gen._current_module_stmts`, cached on the gen keyed by that list object.

    A HANDLE SLOT is a module global installed as a module object after
    creation: top-level initialised to `None`, never assigned anything else
    at top level, and every `global G` assignment inside a function is a
    plain store of one of that function's parameters (a setter:
    `def _set_module(module): global _wm; _wm = module` — Lib/_py_warnings.py's
    shape, fed `sys.modules['warnings']` by warnings.py). The definers are
    this TU's top-level function/struct names. Anything the walk cannot
    classify (an augmented assign, a non-parameter store, a missing setter)
    disqualifies the candidate, so the set stays narrow by construction."""
    _stmts = getattr(gen, '_current_module_stmts', None)
    _cache = getattr(gen, '_mh_slot_cache', None)
    if _stmts is not None and _cache is not None and _cache[0] is _stmts:
        return _cache[1], _cache[2]
    _slots = []
    _defs = []
    _funcs = []
    _top_none = []
    _top_bad = []
    if _stmts:
        for _si in range(len(_stmts)):
            _s = _stmts[_si]
            if isinstance(_s, gimple_ctypes.FunctionDef):
                _defs.append(_as_str(_s.name))
                _funcs.append(_s)
            elif isinstance(_s, gimple_ctypes.StructDef):
                _defs.append(_as_str(_s.name))
                _ms = getattr(_s, 'methods', None) or []
                for _mi in range(len(_ms)):
                    _funcs.append(_ms[_mi])
            else:
                for _n in _walk_ast(_s):
                    if isinstance(_n, AssignStmt):
                        _tg = getattr(_n, 'target', None)
                        if isinstance(_tg, IdentExpr):
                            _tn = _as_str(_tg.name)
                            if _is_none_literal(getattr(_n, 'value', None)):
                                if _tn not in _top_none:
                                    _top_none.append(_tn)
                            elif _tn not in _top_bad:
                                _top_bad.append(_tn)
                    elif isinstance(_n, AugAssignStmt):
                        _tg = getattr(_n, 'target', None)
                        if isinstance(_tg, IdentExpr):
                            _tn = _as_str(_tg.name)
                            if _tn not in _top_bad:
                                _top_bad.append(_tn)
    for _ci in range(len(_top_none)):
        _cand = _top_none[_ci]
        if _cand in _top_bad:
            continue
        _ok = True
        _setter = False
        for _fi in range(len(_funcs)):
            _f = _funcs[_fi]
            _gnames = []
            _assigns = []
            _aug = False
            for _n in _walk_ast(_f):
                if isinstance(_n, GlobalStmt):
                    _ns = getattr(_n, 'names', None) or []
                    for _gi in range(len(_ns)):
                        _gn = _as_str(_ns[_gi])
                        if _gn not in _gnames:
                            _gnames.append(_gn)
                elif isinstance(_n, AssignStmt):
                    _tg = getattr(_n, 'target', None)
                    if (isinstance(_tg, IdentExpr)
                            and _as_str(_tg.name) == _cand):
                        _assigns.append(getattr(_n, 'value', None))
                elif isinstance(_n, AugAssignStmt):
                    _tg = getattr(_n, 'target', None)
                    if (isinstance(_tg, IdentExpr)
                            and _as_str(_tg.name) == _cand):
                        _aug = True
            if _cand not in _gnames:
                continue
            if _aug:
                _ok = False
                break
            if _assigns:
                _pnames = []
                _ps = getattr(_f, 'params', None) or []
                for _pi in range(len(_ps)):
                    _pnames.append(_as_str(_ps[_pi][0]).lstrip('*'))
                for _ai in range(len(_assigns)):
                    _v = _assigns[_ai]
                    if not (isinstance(_v, IdentExpr)
                            and _as_str(_v.name) in _pnames):
                        _ok = False
                        break
                if not _ok:
                    break
                _setter = True
        if _ok and _setter:
            _slots.append(_cand)
    if _stmts is not None:
        try:
            gen._mh_slot_cache = [_stmts, _slots, _defs]
        except Exception:
            pass
    return _slots, _defs


def _mh_no_kw_omits_defaults(gen, meth: str, node: gimple_ctypes.CallExpr) -> bool:
    """True when `node` (a no-keyword call through a module-handle slot)
    supplies FEWER positional arguments than the same-TU plain definer
    `meth` declares, and every unsupplied parameter has a declared
    default. Such a call cannot take the dynamic dispatch: the handle
    answers a bare fnptr, which carries no signature to pad the missing
    trailing slots from (`mojo_fnptr_call_N` passes exactly the written
    arity, so the omitted slots read ABI garbage -- measured a20n392:
    `_wm.simplefilter('ignore')` raised the definer's own TypeError on a
    garbage `lineno`). Binding it to the definer (the bare-name call)
    pads from the definer's signature, boxed arms included. Declines
    (dynamic dispatch kept) for: a spread argument, a variadic definer,
    a call supplying every parameter, an unsupplied parameter with no
    default, and any name this TU does not define as a plain function."""
    for _a in (getattr(node, 'args', None) or []):
        if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) in ('*', '**'):
            return False
    _stmts = getattr(gen, '_current_module_stmts', None) or []
    for _si in range(len(_stmts)):
        _st = _stmts[_si]
        if not isinstance(_st, gimple_ctypes.FunctionDef):
            continue
        if _as_str(_st.name) != meth:
            continue
        _names = []
        for _pn, _pt in (getattr(_st, 'params', None) or []):
            _pns = _as_str(_pn)
            if _pns.startswith('*'):
                return False
            _names.append(_pns)
        if len(node.args) >= len(_names):
            return False
        _dflts = getattr(_st, 'param_defaults', None) or {}
        for _pi in range(len(node.args), len(_names)):
            if _names[_pi] not in _dflts:
                return False
        return True
    return False


def _lmc_module_handle_call(gen, node: gimple_ctypes.CallExpr, func) -> tuple[str, str] | None:
    """`_wm.<name>(args, kw=...)` where `_wm` is this TU's module-handle slot
    (`_mh_slots_and_defs`) and `<name>` is a function/struct THIS TU defines:
    bind the call to the definer at compile time, guarded at run time by
    `mojo_is_module_object` on the receiver word.

    Why compile-time binding, not the dynamic dispatch the no-keyword calls
    take: the handle answers a bare function pointer / class tag / live cell
    (the round-6 accessor delegation), and a bare fnptr carries no signature
    — `mojo_fnptr_call_kw_N` DROPS the packed kwargs, so
    `_wm._add_filter(action, msg, cat, mod, lineno, append=append)` (a
    `*item, append` variadic) cannot bind through it at all. The scalar
    arm it fell to instead (`int64_t._add_filter() stubbed`) answered the
    receiver and populated nothing — `warnings.filters` stayed empty in a
    compiled binary (Lib/_py_warnings.py's `_setup_defaults` and both
    `filterwarnings`/`simplefilter` bodies are exactly these calls).
    Re-dispatching as the bare-name call (`gen._lower_call`, the
    sibling-module precedent above) binds parameters, keyword-only
    parameters, `*args` packing and defaults with the definer's own
    signature — the same rows a bare call in this TU uses. The run-time
    guard keeps the binding honest: it fires only while the slot actually
    holds a module object; any other word takes the previous lowering
    unchanged (the `_no_dyn_split` arm below). Calls WITHOUT keywords keep
    their dynamic dispatch (live reassignment through the handle) — this
    arm exists only for the shapes that shape cannot bind: a keyword call,
    and (a20n397) a no-keyword call that OMITS trailing parameters the
    definer defaults (`_mh_no_kw_omits_defaults`): the dynamic arm passes
    exactly the written arity to a bare fnptr, so the omitted slots read
    ABI garbage instead of the declared defaults."""
    _recv = _as_str(func.obj.name)
    _meth = _as_str(func.member)
    _vt = getattr(gen, 'var_types', None) or {}
    if _recv in _vt or _meth in _vt:
        return None
    _imp = getattr(gen, 'imported_symbols', None) or {}
    if _recv in _imp:
        return None
    # The slot/definer analysis reads `_current_module_stmts` (the TU being
    # emitted; the cache is keyed by that list's identity, so an inlined
    # sibling's statements never answer for this TU). The module-global
    # registries (`_module_globals`/`_module_global_names`) are populated by
    # a later declare pass and are still empty at function-lowering time —
    # measured — so they cannot tie the receiver to this TU here; the
    # `var_types`/imported-symbol guards above plus the run-time
    # module-object guard below carry that instead.
    _slots, _defs = _mh_slots_and_defs(gen)
    if _recv not in _slots or _meth not in _defs:
        return None
    if not (getattr(node, 'kwargs', None) or []):
        # No-keyword call: bind only the shape the dynamic dispatch cannot
        # pad (omitted trailing defaults of a same-TU plain definer);
        # every other no-keyword call keeps its live-reassignment dispatch.
        if not _mh_no_kw_omits_defaults(gen, _meth, node):
            return None
    _ot, _ov = gen.lower_expr(func.obj)
    if not gimple_ctypes.TypeLattice.is_int_word(_ot):
        return None
    # The receiver read of a boxed global (`_wm` is None-initialised, so its
    # bare reads box) arrives as a kind-'v' box word; the predicate wants the
    # raw handle bits, and `mojo_unbox_plain` is the identity on a bare word,
    # so unbox unconditionally (measured: the boxed spelling answered
    # mojo_is_module_object on the BOX pointer and never fired).
    _recv64 = gen._call_expr('int64_t', 'mojo_unbox_plain',
                             [('int64_t', gen._to_int64(_ot, _ov))])
    _res = gen._new_temp('int64_t')
    _bb_direct = gen._new_bb()
    _bb_else = gen._new_bb()
    _bb_join = gen._new_bb()
    _ismod = gen._call_expr('int', 'mojo_is_module_object',
                            [('int64_t', _recv64)])
    gen._cond_goto(_ismod, _bb_direct, _bb_else)
    gen._emit_label(_bb_direct)
    _bare = gimple_ctypes.CallExpr(
        func=gimple_ctypes.IdentExpr(
            name=_meth, line=getattr(node, 'line', 0)),
        args=list(node.args),
        kwargs=list(getattr(node, 'kwargs', None) or []))
    _bt, _bv = gen._lower_call(_bare)
    if gimple_ctypes.TypeLattice.is_void(_as_str(_bt)) or not _bv:
        gen._copy(_res, gen._new_val('int64_t', '(int64_t)0'))
    else:
        gen._copy(_res, gen._coerce_to_type(_bt, 'int64_t', _bv))
    gen._goto(_bb_join)
    gen._emit_label(_bb_else)
    _et, _ev = _lower_method_call(gen, node, _no_dyn_split=True)
    if gimple_ctypes.TypeLattice.is_void(_as_str(_et)) or not _ev:
        gen._copy(_res, gen._new_val('int64_t', '(int64_t)0'))
    else:
        gen._copy(_res, gen._coerce_to_type(_et, 'int64_t', _ev))
    gen._goto(_bb_join)
    gen._emit_label(_bb_join)
    gen._word_mark_dyn(_res)
    return 'int64_t', _res


def _lmc_string_writer(gen, node: gimple_ctypes.CallExpr):
    """A `String` used as a `Writer`: `s.write(a, b)`, and `x.write_to(s)` /
    `x.write_repr_to(s)`. A compiled String is an immutable `char *`, so the
    write is an append to the variable or field holding it. None otherwise."""
    from mojo.backend_gimple import emit_calls as gcalls
    func = node.func
    method = _as_str(func.member)
    if method == 'write' or method == 'write_string':
        if not node.args or node.kwargs or not gcalls.is_string_writer_arg(gen, func.obj):
            return None
        value = func.obj
        for arg in node.args:
            text = gimple_ctypes.CallExpr(
                func=gimple_ctypes.IdentExpr(name='str'), args=[arg], line=node.line)
            value = gimple_ctypes.BinaryOp(op='+', left=value, right=text)
        gen._gen_stmt_AssignStmt(gimple_ctypes.AssignStmt(
            target=func.obj, value=value, line=node.line))
        return _mutator_none_value(gen)
    if method != 'write_to' and method != 'write_repr_to':
        return None
    if len(node.args) != 1 or node.kwargs or not gcalls.is_string_writer_arg(gen, node.args[0]):
        return None
    word = gcalls.open_string_writer(gen)
    gen.lower_expr(gimple_ctypes.CallExpr(
        func=func, args=[gimple_ctypes.IdentExpr(name=word)], line=node.line))
    gcalls.close_string_writer(gen, node.args[0], word)
    return _mutator_none_value(gen)


def _opt_box_load(gen, ot: str, ov) -> tuple[str, str]:
    """The value held by a boxed `Optional`; the runtime aborts on None."""
    ct = gimple_ctypes.opt_box_payload(ot)
    cell = gen._cast('void *', ov)
    if ct == 'double' or ct == 'float' or ct == '__fp16':
        wide = gen._call_expr('double', 'mojo_opt_double', [('void *', cell)])
        return ct, wide if ct == 'double' else gen._cast(ct, wide)
    word = gen._call_expr('int64_t', 'mojo_opt_word', [('void *', cell)])
    return ct, word if ct == 'int64_t' else gen._cast(ct, word)


def _lmc_opt_box(gen, node, func, method: str, ot: str, ov) -> tuple[str, str] | None:
    """The methods of a boxed `Optional` (`types.opt_box_ctype_of`)."""
    if (method == 'value' or method == 'unsafe_value') and not node.args:
        return _opt_box_load(gen, ot, ov)
    if (method == 'take' or method == 'unsafe_take') and not node.args:
        ct, val = _opt_box_load(gen, ot, ov)
        # A move out: the Optional is left holding None.
        gen._gen_stmt_AssignStmt(gimple_ctypes.AssignStmt(
            target=func.obj, value=gimple_ctypes.NoneLiteral(), line=node.line))
        return ct, val
    if method == 'copy' and not node.args:
        return ot, ov
    if method == 'or_else' and len(node.args) == 1:
        ct = gimple_ctypes.opt_box_payload(ot)
        dt, dv = gen.lower_expr(node.args[0])
        fallback = gen._coerce_to_type(dt, ct, dv)
        res = gen._new_temp(ct)
        some = gen._new_bb()
        none = gen._new_bb()
        done = gen._new_bb()
        word = gen._cast('int64_t', ov)
        zero = gen._new_val('int64_t', '0LL')
        gen._cond_goto(gen._cmp(word, '!=', zero), some, none)
        gen._emit_label(some)
        loaded_t, loaded = _opt_box_load(gen, ot, ov)
        gen._copy(res, loaded)
        gen._goto(done)
        gen._emit_label(none)
        gen._copy(res, fallback)
        gen._goto(done)
        gen._emit_label(done)
        return ct, res
    return None


def _dict_get_opt_ctype(gen, node) -> str:
    """The boxed `Optional` type of `d.get(k)` on a `.mojo` local or parameter
    declared a `Dict` of value scalars; '' for any other call.

    Receives three sources of evidence that the receiver holds a
    `Dict[K, V]` of value scalars (in priority order):
      1. A struct field declared a `Dict[K, V]` (`self.d.get(k)`).
      2. A local/parameter declared a `Dict[K, V]` (`d.get(k)`),
         either recorded by `_note_opt_containers` or read off the
         parameter's declaration annotation.
      3. A local assigned from a callee whose declared return type is
         `Dict[K, V]` (`var m = make(); m.get(k)` where
         `make() -> Dict[String, Int]`).
    The callee's annotation survives only as its C type (`MojoDict *`), so
    we resolve it from the source AST in this pass.
    """
    func = node.func
    if _as_str(func.member) != 'get' or len(node.args) != 1 or node.kwargs:
        return ''
    if not isinstance(func.obj, gimple_ctypes.IdentExpr):
        # Struct field receiver: `self.d.get(k)` — look up the field's
        # declared annotation on the enclosing struct. Any other receiver
        # shape (e.g. a call) answers the bare word.
        if isinstance(func.obj, gimple_ctypes.MemberExpr):
            base = getattr(func.obj, 'obj', None)
            if (isinstance(base, gimple_ctypes.IdentExpr)
                    and _as_str(base.name) == 'self' and gen._current_struct_name):
                ann_key = gen._current_struct_name + '.' + _as_str(func.obj.member)
                ann = gen._field_annotations.get(ann_key)
                if ann:
                    return gimple_ctypes.opt_box_ctype_of_dict(_as_str(ann))
        return ''
    # Local/parameter receiver: `d.get(k)`.
    name = _as_str(func.obj.name)
    boxed = gen._opt_dict_locals.get(name, '')
    if not boxed:
        ann = gen._cur_param_decl_ann.get(name)
        if ann is None and name in gen.var_types:
            # Case 3: `var m = make()` where `make() -> Dict[String, Int]`:
            # find the binding in the current function body, take the
            # callee name, then read its declared return annotation.
            fn_node = getattr(gen, '_current_func_node', None)
            if fn_node is not None:
                body = getattr(fn_node, 'body', None) or []
                for st in body:
                    if (isinstance(st, gimple_ctypes.VarDecl)
                            and _as_str(st.name) == name):
                        val = getattr(st, 'value', None)
                        if (isinstance(val, gimple_ctypes.CallExpr)
                                and isinstance(val.func, gimple_ctypes.IdentExpr)):
                            callee = _as_str(val.func.name)
                            for mst in (getattr(gen, '_current_module_stmts',
                                                  None) or []):
                                if type(mst).__name__ != 'FunctionDef':
                                    continue
                                if getattr(mst, 'name', None) != callee:
                                    continue
                                rt = getattr(mst, 'return_type', None)
                                if (isinstance(rt, str)
                                        and rt.strip().startswith('Dict[')
                                        and rt.strip().endswith(']')):
                                    ann = rt.strip()
                                    break
                        break
        if ann and _as_str(getattr(gen, '_current_filename', '') or '').endswith('.mojo'):
            boxed = gimple_ctypes.opt_box_ctype_of_dict(_as_str(ann))
    return boxed


def _lower_method_call(gen, node: gimple_ctypes.CallExpr, _no_dyn_split: bool = False) -> tuple[str, str]:
    """`_lower_method_call_word`, with `Dict.get`'s `Optional` boxed."""
    boxed = _dict_get_opt_ctype(gen, node)
    wtype, value = _lower_method_call_word(gen, node, _no_dyn_split)
    if boxed:
        # The word is None for an absent key, else the stored value.
        return boxed, gen._coerce_to_type(wtype, boxed, value)
    return wtype, value


def _lower_method_call_word(gen, node: gimple_ctypes.CallExpr, _no_dyn_split: bool = False) -> tuple[str, str]:
    """Lower obj.method(args) — handles module calls, raw C pointers (UnsafePointer) and structs."""
    func = node.func  # MemberExpr

    _sw = _lmc_string_writer(gen, node)
    if _sw is not None:
        return _sw

    # `p.value()` on a parameter DECLARED `Optional[...]` and carried as one
    # word: an Optional is erased to its payload, so this is the identity.
    # Asked before the run-time kind splits below, whose object arm would look
    # `value` up on the payload itself (`Node.__init__`'s `prev.value() if
    # prev else ...` called the previous node's `value` FIELD).
    if (func.member in ('value', 'unsafe_value') and not node.args
            and isinstance(func.obj, gimple_ctypes.IdentExpr)):
        import mojo.backend_gimple.emit_resolve as _er_opt
        _opt_ann = _er_opt._param_ann_mojo_type(gen, func.obj)
        if _opt_ann and _opt_ann.startswith('Optional['):
            _opt_t, _opt_v = gen.lower_expr(func.obj)
            if gimple_ctypes.TypeLattice.is_int_word(_opt_t):
                return _opt_t, _opt_v

    # `date.today()` / `datetime.date.today()` and the `date(y, m, d)`
    # construction (a20n467): `datetime` has no TU in the dylib (the
    # Lib shim re-exports `date` from `_pydatetime`, which no compile
    # here inlines — inlining it cascades into the whole Lib closure
    # and still needs a `time` module the runtime does not model), so
    # a class-value receiver dispatched against a class table that
    # never contained `date` and raised AttributeError. The runtime
    # answers the two shapes a date consumer actually prints with the
    # ISO spelling (`mojo_date_today` / `mojo_date_new`, registered
    # strings), typed `char *` — the surface `print`/`str`/f-string of
    # a date consumes. Full `datetime` semantics (`.year`, arithmetic,
    # `repr`) remain the documented remainder. Gates are the recorded
    # import alias (shape A) / the canonical module behind the alias
    # (shape B), so a user's own local `date` class or variable keeps
    # its ordinary lowering.
    if isinstance(func, gimple_ctypes.MemberExpr) and not node.kwargs:
        _dt_recv = func.obj
        _dt_is_date_cls = False
        _dt_canon_mod = ''
        _dt_bind = ''
        if isinstance(_dt_recv, gimple_ctypes.IdentExpr):
            _dt_nm = _as_str(_dt_recv.name)
            _dt_bind = _dt_nm
            if (_dt_nm in gen._struct_import_aliases
                    and _struct_import_alias(gen, _dt_nm) == 'date'):
                _dt_is_date_cls = True
            _dt_entry = (gen.imported_symbols.get(_dt_nm)
                         if isinstance(getattr(gen, 'imported_symbols', None), dict)
                         else None)
            _dt_canon_mod = (_as_str(_dt_entry.get('module') or _dt_nm)
                             if isinstance(_dt_entry, dict) else _dt_nm)
        elif (isinstance(_dt_recv, gimple_ctypes.MemberExpr)
                and isinstance(_dt_recv.obj, gimple_ctypes.IdentExpr)
                and _as_str(_dt_recv.member) == 'date'):
            _dt_base = _as_str(_dt_recv.obj.name)
            _dt_bind = _dt_base
            _dt_entry = (gen.imported_symbols.get(_dt_base)
                         if isinstance(getattr(gen, 'imported_symbols', None), dict)
                         else None)
            _dt_canon_mod = (_as_str(_dt_entry.get('module') or _dt_base)
                             if isinstance(_dt_entry, dict) else _dt_base)
            if _dt_canon_mod == 'datetime':
                _dt_is_date_cls = True
        # A local/parameter binding of the receiver name shadows the
        # class/module — its ordinary lowering owns the call.
        if _dt_bind and (_dt_bind in gen.var_types
                         or _dt_bind in gen.func_param_types):
            _dt_is_date_cls = False
            _dt_canon_mod = ''
        if _dt_is_date_cls and func.member == 'today' and not node.args:
            return 'char *', gen._call_expr('char *', 'mojo_date_today', [])
        if _dt_canon_mod == 'datetime' and _as_str(func.member) == 'date' \
                and len(node.args) == 3:
            _dt_args = []
            for _da in node.args:
                _dat, _dav = gen.lower_expr(_da)
                _dt_args.append(('int64_t', gen._to_int64(_dat, _dav)))
            return 'char *', gen._call_expr('char *', 'mojo_date_new', _dt_args)

    # A keyword call through a MODULE-HANDLE slot global (`_wm._add_filter(
    # ..., append=append)` in Lib/_py_warnings.py): the receiver word is an
    # `int64_t` module handle, so every arm below either declines keywords
    # (the dyn splits) or stubs the call on the scalar receiver. Bind it to
    # this TU's definer under a run-time module-object guard instead — see
    # `_lmc_module_handle_call`. Checked before the splits, which require
    # no keywords and therefore never see this shape. A no-keyword call
    # enters too and declines inside unless it omits trailing defaults of
    # a same-TU definer -- the other shape the dynamic dispatch cannot pad.
    if (not _no_dyn_split and isinstance(func, gimple_ctypes.MemberExpr)
            and isinstance(func.obj, gimple_ctypes.IdentExpr)):
        _mh_call = _lmc_module_handle_call(gen, node, func)
        if _mh_call is not None:
            return _mh_call

    # A pathlib method on a path-shaped receiver (`input.is_file()` on an
    # erased `Path` parameter): in this codegen a Path value IS its char*
    # (the opaque-ctor passthrough), so the receiver word is a string the
    # tag dispatch cannot answer. Decide the kind at run time
    # (`_lmc_path_method_split`): struct instance -> tag dispatch, string
    # -> the os.path runtime helper. A statically char* receiver takes
    # the helper directly. Zero-argument calls only (the helpers' shape);
    # anything else falls through unchanged. See the split's docstring.
    if (not _no_dyn_split and isinstance(func, gimple_ctypes.MemberExpr)
            and (func.member in _PATH_METHOD_HELPERS or func.member == 'iterdir')
            and not node.args and not getattr(node, 'kwargs', None)):
        _pm_peek = gen._quick_type(func.obj)
        if (gimple_ctypes.TypeLattice.is_cstr(_pm_peek)
                or gimple_ctypes.TypeLattice.is_int_word(_pm_peek)):
            _pm_ot, _pm_ov = gen.lower_expr(func.obj)
            if gimple_ctypes.TypeLattice.is_cstr(_pm_ot):
                if func.member == 'iterdir':
                    _pm_res = _lmc_path_iterdir_joined(
                        gen, gen._to_int64(_pm_ot, _pm_ov))
                    return 'MojoList *', _pm_res
                _pm_helper, _pm_t = _PATH_METHOD_HELPERS[func.member]
                _pm_res = gen._call_expr(_pm_t, _pm_helper,
                                         [('int64_t', gen._to_int64(_pm_ot, _pm_ov))])
                return _pm_t, _pm_res
            return _lmc_path_method_split(gen, node, func.member, _pm_ot, _pm_ov)
        # A statically struct-typed receiver falls through to its direct
        # call below, unlowered (the peek above emitted nothing).

    # A container-named method on a DYN word local decides the receiver's kind at
    # run time (`_lmc_dyn_word_container_split`); see that function for why the name
    # alone is not evidence. The word is lowered here only to read its type; a
    # receiver that is not an int word falls through and is lowered again below.
    if (not _no_dyn_split and isinstance(func, gimple_ctypes.MemberExpr)
            and func.member in _WORD_CONTAINER_GUESS_METHODS
            and isinstance(func.obj, gimple_ctypes.IdentExpr)
            and _as_str(func.obj.name) in gen._dyn_word_locals
            and not getattr(node, 'kwargs', None) and len(node.args) <= 8):
        _sp_ot, _sp_ov = gen.lower_expr(func.obj)
        _sp_float_get = (func.member == 'get' and len(node.args) == 1
                         and isinstance(node.args[0], gimple_ctypes.FloatLiteral))
        if gimple_ctypes.TypeLattice.is_int_word(_sp_ot) and not _sp_float_get:
            return _lmc_dyn_word_container_split(gen, node, func.member, _sp_ot, _sp_ov)

    # ANY other method call on a plain int-word receiver decides the
    # receiver's kind at run time the same way (`_lmc_dyn_word_container_split`
    # is generic over the method name: struct instance -> tag dispatch
    # through `_lmc_dyn_object_call`, anything else -> the ordinary lowering
    # below with the split switched off). Without it, a word that holds a
    # struct instance -- an unannotated parameter, e.g. summarize_stats'
    # `output_markdown(obj)` calling `obj.part_iter(...)` where part_iter is
    # a generator function stored on the instance -- reached the scalar
    # receiver's echo stub (`int64_t.part_iter() stubbed`: the receiver
    # answered unchanged, arguments dropped), and a for loop over the call
    # then iterated the receiver's own bits as a boxed list. A genuine
    # integer receiver takes the else arm and every arm below it unchanged;
    # tagged words are excluded (their arm at `_lmc_tagged_word_receiver`
    # dispatches on the box kind first).
    if (not _no_dyn_split and isinstance(func, gimple_ctypes.MemberExpr)
            and isinstance(func.obj, gimple_ctypes.IdentExpr)
            # A module-alias receiver (`asyncio.run(...)`, `sys._getframe()`):
            # its specialized arm below lowers the arguments under its own
            # composition rules (driving the inner call directly), while this
            # split's object arm would lower them generically first -- and
            # refuse shapes the specialized arm accepts.
            and _as_str(func.obj.name) not in getattr(gen, 'imported_symbols', {})
            # A class reference (`Cls.m(...)`, and `cls.m(...)` inside a
            # @classmethod) ALSO lowers to a plain int64_t (see
            # `_lower_IdentExpr`'s class-ref branch), but it is not an
            # unknown-kind word: it names the class, so the static call
            # lowering (`is_class_ref` in `_lower_method_call`'s struct arm)
            # owns it. Routing it here joined the call's result with a
            # runtime tag test, so a generator method called through its
            # class (`P.gen(...)`, `@staticmethod` / `@classmethod`
            # generators) lost its generator type and its yields read as
            # garbage in the consuming `for`. Same test as `is_class_ref`.
            and _as_str(func.obj.name) not in gen.struct_field_types
            and _as_str(func.obj.name) != 'cls'
            # A `struct.<fn>` module call is a known static callee, not an
            # unknown-kind word: see _is_struct_module_call.
            and not _is_struct_module_call(gen, func)
            and not getattr(node, 'kwargs', None) and len(node.args) <= 8):
        _sp2_ot, _sp2_ov = gen.lower_expr(func.obj)
        if (gimple_ctypes.TypeLattice.is_int_word(_sp2_ot)
                and not gen._word_is_tagged(_sp2_ov)):
            return _lmc_dyn_word_container_split(gen, node, func.member, _sp2_ot, _sp2_ov)

    # `recv^.consume_elements(handler)` on a variadic receiver collapsed
    # to `MojoList *` (every container's `__init__` variadic arm):
    # `_lower_variadic_consume_elements` lowers the method's own loop
    # shape; it declines (None) for any other receiver/handler shape and
    # the call then takes the old path.
    if (isinstance(func, gimple_ctypes.MemberExpr)
            and _as_str(func.member) == 'consume_elements'
            and len(node.args) == 1
            and not getattr(node, 'kwargs', None)
            and getattr(func, 'index', None) is None
            and isinstance(node.args[0], gimple_ctypes.IdentExpr)):
        _ce = _lower_variadic_consume_elements(gen, node)
        if _ce is not None:
            return _ce

    # `Exception.__init__(self, msg)` written inside a user exception class's
    # own `__init__`. There is no Exception struct here (it is a builtin with
    # no fields), so the call used to fall to the unknown-scalar method stub
    # (`int64_t.__init__() stubbed`) and the message was thrown away: a
    # field-bearing exception raised as an instance then had no text, and
    # `print(e)`/`str(e)` had nothing to answer. CPython's contract is that
    # this call sets the exception's args/message; the compiled convention for
    # "the live exception's message" is the runtime's msg slot (the same one
    # every builtin raiser fills), so record it there. Registered copy, because
    # the fresh concat/f-string the caller built is an owned frame temp that
    # the unwind frees (`mojo_raise`'s own message arm does the same).
    if (func.member == '__init__'
            and isinstance(func.obj, gimple_ctypes.IdentExpr)
            and _gmm_as_str(func.obj.name) in ('Exception', 'BaseException')
            and func.obj.name not in gen.struct_field_types
            and len(node.args) >= 2):
        _ei_t, _ei_v = gen.lower_expr(node.args[1])
        for _ei_extra in node.args[2:]:
            gen.lower_expr(_ei_extra)
        if gimple_ctypes.TypeLattice.is_cstr(_ei_t):
            gen._rt_void('mojo_exc_msg_set', [
                gen._call_expr('char *', 'mojo_str_dup_registered',
                               [('char *', _gmm_as_str(_ei_v))])])
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0')

    # A receiver whose PROVEN type is an erased fat-pointer mention (`Span[X, o]`)
    # is a boxed word holding the span header: lower the call against the
    # materialized instance instead of the word stub (see the helper).
    _esl = _erased_span_local_receiver(gen, node)
    if _esl is not None:
        return _lower_struct_method_call(gen, _esl[1], _esl[0],
                                         _gmm_as_str(func.member), node)

    _cattr_call = _class_attr_callable_call(gen, node)
    if _cattr_call is not None:
        return _cattr_call

    # `sys._getframe(n)`: the frame word `n` callers up (default 0), for a module whose
    # functions are instrumented with frame records (emit_methods._frame_enter). Its
    # attributes are lowered in `_lower_MemberExpr`.
    if (func.member == '_getframe' and isinstance(func.obj, gimple_ctypes.IdentExpr)
            and func.obj.name == 'sys' and (gen.module_name or '') in gen._frames_mods
            and len(node.args) <= 1):
        if node.args:
            _gf_t, _gf_v = gen.lower_expr(node.args[0])
            _gf_d = gen._to_int64(_gf_t, _gf_v)
        else:
            _gf_d = gen._new_val('int64_t', '(int64_t)0')
        return 'int64_t', gen._call_expr('int64_t', 'mojo_getframe', [('int64_t', _gf_d)])

    # `frame.clear()` on a frame word: refuses an executing frame (RuntimeError), else a no-op.
    if (func.member == 'clear' and not node.args and not getattr(node, 'kwargs', None)
            and _is_frame_expr(gen, func.obj)):
        _fc_t, _fc_v = gen.lower_expr(func.obj)
        gen._void_call('mojo_frame_clear', [('int64_t', gen._to_int64(_fc_t, _fc_v))])
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0')

    # `mod_a.Dialog(...)` — a QUALIFIED CONSTRUCTOR CALL: the receiver names
    # a real module marker and the member names a real, already-inlined
    # STRUCT, so this is `Dialog(...)` reached through its owning module,
    # not a genuine method call. Checked first: none of the special-cases
    # below apply to a struct name (they key on specific method names like
    # 'send'/'alloc'), and the GENERIC receiver-lowering dispatch further
    # down has no "construct a class found via module attribute" case at
    # all — the receiver (the module marker, lowering to a placeholder
    # int64_t) was echoed straight back as the "result" (the same "generic
    # fallback just ECHOED the receiver back" class of bug the
    # collections.Counter special case in `_lower_call` documents), so
    # `x = mod_a.Dialog("a")` bound `x` to the MODULE HANDLE itself and a
    # later `x.widgetName` raised a genuine runtime `AttributeError`. See
    # CODEGEN_same_bare_name_struct_collision_across_modules
    # §4 ("module.Class(...) construction is unresolved on every path").
    #
    # The receiver is the disambiguating signal for a same-bare-named class:
    # resolve the member through the MODULE it was reached through, so
    # `mod_b.Dialog(...)` constructs mod_b's `Dialog` and not whichever of two
    # same-named classes won the bare-name race. With nothing colliding this
    # returns the bare name verbatim, i.e. the pre-existing behaviour exactly
    # (CODEGEN_same_bare_name_struct_collision_across_modules).
    # For a real module alias the class is answered by the MODULE
    # (`module_member_is_struct`), never by the TU-wide `struct_field_types`:
    # an importer's own class named like the module's function (`class
    # double_it` beside `h.double_it(21)`) is not the module's class, and
    # the bare-name test sent the call to the constructor.
    if (isinstance(func.obj, gimple_ctypes.IdentExpr)
            and func.obj.name in gen.imported_symbols
            and func.obj.name not in gen.struct_field_types
            and (module_member_is_struct(gen, func.obj.name, func.member)
                 and func.member in gen.struct_field_types
                 if func.obj.name in getattr(gen, '_module_alias_names', ())
                 else func.member in gen.struct_field_types)
            and func.member not in gen.var_types):
        # The member names a real, already-inlined STRUCT (the from-import
        # registration registers the layout in `struct_field_types`, and
        # the typedef rides the same registration). A struct that merely
        # EXISTS in the aliased module but is not inlined here (a generic
        # one the elaboration pass would have to monomorphize, or a plain
        # one the module-alias spelling cannot carry) falls through to the
        # generic module-qualified path, which emits the honest extern
        # stub -- the same disposition the `from M import S` spelling gives
        # it. Without the `struct_field_types` gate this branch emitted a
        # `_alloc_`/`_init_`/`sizeof` trio for a type nothing defines,
        # which is what broke the stdlib sweep's `fmt.FormatStruct(...)` /
        # `fmt.Repr(...)` / `testing.assert_raises(...)` call sites.
        _note_module_alias_struct_home(gen, func.obj.name, func.member)
        return gen._lower_struct_constructor(
            _ctor_cname_via_module(gen, func.obj.name, func.member),
            node.args, node.kwargs)

    # `mod.Class.method(args)` -- a classmethod / staticmethod reached through a
    # module alias (`gimple_ctypes.TypeLattice.is_word(t)`). The receiver
    # `mod.Class` is a class reference, which lowers to the zero placeholder, and
    # `.method` on that word was the unknown-method stub: every call returned 0.
    # The compiler itself calls `TypeLattice.<predicate>` through `gimple_ctypes`
    # about 2600 times, so the self-hosted compiler's type tests were all false
    # and every function came out with no return type. Resolve the class through
    # its module exactly as the qualified constructor above does, and lower the
    # call as `Class.method(args)`, the shape that already works in one module.
    _qrecv = func.obj
    if (isinstance(_qrecv, gimple_ctypes.MemberExpr)
            and isinstance(_qrecv.obj, gimple_ctypes.IdentExpr)
            and _qrecv.obj.name in gen.imported_symbols
            and _qrecv.obj.name in getattr(gen, '_module_alias_names', ())
            and _qrecv.obj.name not in gen.struct_field_types
            and _qrecv.obj.name not in gen.var_types
            and _qrecv.member in gen.struct_field_types
            and _qrecv.member not in gen.var_types
            and module_member_is_struct(gen, _qrecv.obj.name, _qrecv.member)):
        _note_module_alias_struct_home(gen, _qrecv.obj.name, _qrecv.member)
        _qcls = _as_str(_ctor_cname_via_module(gen, _qrecv.obj.name, _qrecv.member))
        if _qcls in gen.struct_field_types:
            _qfunc = gimple_ctypes.MemberExpr(
                obj=gimple_ctypes.IdentExpr(name=_qcls, line=_qrecv.line, col=_qrecv.col),
                member=func.member, line=func.line, col=func.col)
            _qnode = gimple_ctypes.CallExpr(
                func=_qfunc, args=node.args, kwargs=node.kwargs,
                line=node.line, col=node.col)
            return _lower_method_call(gen, _qnode)

    # `g.send(v)` — resuming a compiled generator with a value for the
    # `yield` it is suspended on: the rest of Python's generator protocol
    # alongside `next(g)` (see _lower_call). Checked FIRST, before any of
    # the module/struct/pointer receiver dispatch below: a generator value
    # is a `MojoGenerator *` handle, and without this case `g.send(1)` fell
    # through to the generic scalar-method stub, which read it as a FIELD
    # access on that object and emitted a call to an undefined
    # `_MojoGenerator_send` symbol — a link-time failure, so every
    # `.send()` in a compiled program failed to build.
    if func.member == 'send':
        at, av = gen.lower_expr(func.obj)
        at = gen._get_actual_type(at, av)
        if gimple_ctypes.TypeLattice.is_generator(at):
            api = gen._generator_var_api.get(av)
            if api is None:
                raise RuntimeError(
                    f"generator .send() on a value with no known generator "
                    f"API ({av!r}) — bind the generator to a variable first "
                    f"(g = gen(); g.send(v))")
            return gen._lower_generator_send(node, av, api)

    if func.member in ('send', 'throw', 'close'):
        at, av = gen.lower_expr(func.obj)
        at = gen._get_actual_type(at, av)
        if gimple_ctypes.TypeLattice.is_generator(at):
            api = gen._generator_var_api.get(av)
            if api is None:
                raise RuntimeError(
                    f"generator .{func.member}() on a value with no known "
                    f"generator API ({av!r}) — bind the generator to a "
                    f"variable first (g = gen(); g.{func.member}(...))")
            if func.member == 'send':
                return gen._lower_generator_send(node, av, api)
            if func.member == 'throw':
                return gen._lower_generator_throw(node, av, api)
            return gen._lower_generator_close(node, av, api)
        if func.member == 'throw' and gimple_ctypes.TypeLattice.is_word(at):
            # A generator handle traveling as an untyped word (a struct
            # field from a dyn construction — the shim __exit__'s
            # `self.gen.throw(value)`): stage + resume through the
            # runtime's gensig peek instead of falling through to a
            # generic method stub that silently dropped the throw
            # (contextlib inner part16).
            return gen._lower_dyn_generator_throw(node, av)

    # `UnsafePointer[T].alloc(n)` / `OwnedPointer[T].alloc(n)` etc. — the
    # static heap-allocation constructor, whose receiver is the type
    # subscript `UnsafePointer[T]` (a SubscriptExpr), not a value. Checked
    # before the receiver is lowered: lowering `UnsafePointer[T]` as an
    # ordinary subscript yields a bogus `mojo_list_get_int` temp and
    # `.alloc()` then falls through to the generic scalar-method stub (see
    # CODEGEN_int_of_alloc_struct_pointer_returns_zero).
    if (func.member == 'alloc'
            and isinstance(func.obj, gimple_ctypes.SubscriptExpr)
            and isinstance(func.obj.obj, gimple_ctypes.IdentExpr)
            and func.obj.obj.name in ('UnsafePointer', 'OwnedPointer', 'ArcPointer', 'Pointer')):
        return gen._lower_pointer_alloc(node)

    # `alloc(Layout[S].single()).unsafe_leak()`: one heap `S`, as a bare `S *`.
    if (func.member == 'unsafe_leak' and isinstance(func.obj, gimple_ctypes.CallExpr)
            and not node.args):
        _leak = gen._lower_alloc_single_leak(node)
        if _leak is not None:
            return _leak

    # `sys.getfilesystemencoding()`/`sys.getdefaultencoding()`/
    # `sys.getfilesystemencodeerrors()` — like the existing
    # `sys.platform` comptime-constant special case just below
    # (obj.name == 'sys'), these are genuinely string-returning calls
    # with no real filesystem/locale model in this codegen, so fixed
    # answers (PEP 686: UTF-8 is the default encoding) are a faithful
    # stand-in. Without this, the call fell through to the fully
    # generic "unknown method on scalar receiver" stub
    # (`_stub_result(ot, ...)`, several hundred lines below), which
    # passes the RECEIVER's type through unchanged — the `sys` module
    # reference itself resolves to a placeholder `int64_t`, so the
    # stubbed call result was typed `int64_t` too. Assigning that
    # result directly to a real `char *`-typed target (e.g.
    # `tarfile.py`'s module-level `ENCODING =
    # sys.getfilesystemencoding()`) is invalid C ("assignment to
    # 'char *' from 'int' makes pointer from integer without a cast")
    # — a hard compile failure, not just an imprecise stub. Found via
    # “CODEGEN_generator_function: Lib/tarfile.py”.
    if (isinstance(func.obj, gimple_ctypes.IdentExpr) and func.obj.name == 'sys'
            and func.member in ('getfilesystemencoding', 'getdefaultencoding',
                                 'getfilesystemencodeerrors')):
        for a in node.args: gen.lower_expr(a)
        if func.member == 'getfilesystemencodeerrors':
            # POSIX default (surrogateescape) — matches CPython on the
            # platforms this compiler targets.
            return 'char *', gen._intern_string('surrogateescape')
        return 'char *', gen._intern_string('utf-8')

    # `unicodedata.lookup(name)`: answered by the runtime from the system's
    # ICU. The compiler itself calls it to decode `\N{...}` in a literal.
    if (isinstance(func.obj, gimple_ctypes.IdentExpr) and func.obj.name == 'unicodedata'
            and func.member == 'lookup' and len(node.args) == 1
            # A function-level `import unicodedata` declares a marker local.
            and ('unicodedata' not in gen.var_types
                 or 'unicodedata' in gen._module_alias_names)):
        _t, _v = gen.lower_expr(node.args[0])
        return 'char *', gen._call_expr('char *', 'mojo_unicodedata_lookup', [(_t, _v)])

    # `hashlib.blake2b(...)`/`.md5(...)`/`.sha256(...)`: a mutable byte
    # accumulator (`h.update(x)` called repeatedly, `h.hexdigest()` read at
    # the end) — genuinely unsupported before this, so `h`'s type fell
    # through to opaque/unresolved, and its `.update()` call then matched
    # the receiver-type-unknown heuristic in _lower_call's dict/list/set
    # dispatch below (ANY unresolved receiver + method name 'update' was
    # guessed to be a dict) — a real self-host-only miscompile (see
    # DESIGN.html's R1/R4: guessing a concrete kind from a method NAME
    # alone, with no verification). Resolving `h`'s real type here as
    # `MojoBytes *` from construction sidesteps that heuristic entirely: a
    # correctly-typed receiver never reaches the guess. digest_size/
    # usedforsecurity kwargs are accepted and ignored — this only needs to
    # let hashlib-using source COMPILE under self-host; the compiled mojoc
    # binary never itself drives the Python-side build tooling
    # (cas.py/build_stdlib_dylib.py/py314_cache.py) that actually calls
    # hashlib, so exact digest-byte compatibility with CPython's real
    # blake2b/md5/sha256 is not required (see mojo_bytes_hash_hexdigest's
    # own comment in runtime/fire_runtime.c).
    if (isinstance(func.obj, gimple_ctypes.IdentExpr) and func.obj.name == 'hashlib'
            and func.member in ('blake2b', 'md5', 'sha1', 'sha256', 'sha512')):
        for a in node.args: gen.lower_expr(a)
        for _, kv in (getattr(node, 'kwargs', None) or []):
            gen.lower_expr(kv)
        return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_bytearray_new', [])

    # `<expr>.<SomeABCClass>.register(<arg>)` — real Python's
    # `abc.ABC.register()` virtual-subclass-registration idiom (real:
    # `os.PathLike.register(PurePath)`, pathlib/__init__.py:598).
    # `.register()` is a genuine behavioral no-op — it only affects
    # `isinstance()` checks against the registering ABC, never anything
    # this codegen's own control flow depends on — so this codegen has
    # ALWAYS stubbed a `.register()` call to a no-op (see the generic
    # scalar-method fallback's `_stub_result(ot, ov_local, ...)` further
    # below in this function). The bug: reaching that stub still requires
    # evaluating the RECEIVER first (`<expr>.<SomeABCClass>`), and for a
    # module-level ABC class never modeled as a real compiled struct
    # (`os.PathLike` — `os` itself is a stubbed/opaque module handle in
    # this codegen), that receiver evaluation goes through
    # `_mojo_dispatch_getattr`, which correctly raises a real, loud
    # `AttributeError` for an attribute name it has no registration for —
    # crashing the program before the (already-a-no-op) `.register()`
    # stub is ever reached, even though the stub's result is thrown away
    # unused either way. Skip evaluating the receiver entirely for this
    # exact shape rather than let a discarded value's evaluation crash
    # the program. Scoped narrowly to avoid stubbing a REAL user-defined
    # `.register()` method: only fires when the receiver is itself a
    # TWO-level member chain (`func.obj` a MemberExpr, e.g. `os.PathLike`,
    # not `self.register(x)`/`registry.register(x)`'s single-level
    # MemberExpr) whose own member name is PascalCase (the ABC/class-name
    # convention `os.PathLike` follows, not an ordinary lowercase
    # attribute like `self.registry.register(x)`'s `registry`) and isn't
    # itself a struct this codegen actually compiled (a real compiled
    # class's own `.register` classmethod, if one ever exists, still
    # dispatches normally below).
    if (func.member == 'register' and len(node.args) == 1
            and not getattr(node, 'kwargs', None)
            and isinstance(func.obj, gimple_ctypes.MemberExpr)
            and func.obj.member[:1].isupper()
            and func.obj.member not in gen.struct_field_types):
        for a in node.args:
            gen.lower_expr(a)
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0  /* ABC .register() no-op */')

    # Step I (create_task/Task/TaskGroup/RaisingTask project):
    # `task.wait()` or `task^.wait()` where `task` holds a
    # `MojoAsync *` handle produced by
    # `create_task(...)`/`create_raising_task(...)` (tracked in
    # self._async_var_api — see that dict's docstring). The `^`
    # transfer sigil (real Mojo's own idiom for `RaisingTask.wait(deinit
    # self)`'s ownership-transfer requirement) is NOT stripped by the
    # tokenizer — confirmed directly via the parser: `task^` produces
    # `UnaryOp(op='^', operand=IdentExpr('task'))` — so both shapes are
    # matched explicitly below; this codegen has no ownership/deinit
    # model to actually enforce, so `^` is simply unwrapped to the
    # underlying variable reference. Blocks the current (single-
    # threaded, cooperative) scheduler to completion — reuses the EXACT
    # SAME drive/translate/read/destroy sequence the `asyncio.run(...)`
    # bridge already uses (see _lower_call's `module_name == 'asyncio'
    # and method_name == 'run'` branch), since blocking-wait-for-
    # completion is semantically the same operation there and here,
    # just reached via a different Mojo-level spelling. No structural
    # distinction is made here between a plain `Task` and a
    # `RaisingTask` — this codegen's promise already stages ANY escaped
    # exception generically (Step E), regardless of whether the async
    # function was declared `raises`, so `create_raising_task(...)`
    # (below, in _lower_call) reuses this exact same tracking/handle
    # shape; the real Mojo-level `Task` vs. `RaisingTask` distinction
    # is a type-checking-only concern this codegen doesn't model.
    _wait_obj = func.obj
    if (isinstance(_wait_obj, gimple_ctypes.UnaryOp) and _wait_obj.op == '^'
            and isinstance(_wait_obj.operand, gimple_ctypes.IdentExpr)):
        _wait_obj = _wait_obj.operand
    if (isinstance(_wait_obj, gimple_ctypes.IdentExpr) and _wait_obj.name in gen._async_var_api
            and func.member == 'wait' and not node.args):
        return _lmc_async_wait(gen, _wait_obj)

    # Step I (create_task/Task/TaskGroup/RaisingTask project):
    # `tg.create_task(<call>)` where `tg` is a `TaskGroup` (see
    # `_lower_call`'s `TaskGroup()` construction docstring / `self.
    # _taskgroup_var_api`'s own docstring). Constructs + schedules the
    # task exactly like a bare `create_task(...)` (via the shared
    # `_resolve_and_start_task` helper), then appends the resulting
    # handle (cast to int64_t) onto the group's own `MojoList *` so
    # `.wait()` (below) can later drain every task this group ever
    # created. Every task added to ONE group must resolve to the SAME
    # compiled async unit (`api['base']` must match whatever earlier
    # `.create_task()` calls on this SAME group already established) --
    # an honest compile-time refusal, not silent wrongness, for the
    # genuinely heterogeneous case real Mojo's own type-erased
    # `_TaskGroupBox` supports and this narrower reinterpretation
    # doesn't (see that docstring for why this is an acceptable scope
    # limit for every real target shape).
    if (isinstance(_wait_obj, gimple_ctypes.IdentExpr) and _wait_obj.name in gen._taskgroup_var_api
            and func.member == 'create_task' and len(node.args) == 1
            and not getattr(node, 'kwargs', None)):
        return _lmc_taskgroup_create_task(gen, node, _wait_obj)

    # `tg.wait[origin]()` -- the bracket origin argument is already
    # dropped by the SubscriptExpr+MemberExpr routing a few thousand
    # lines up in `_lower_call` (no threaded-comptime-param entry ever
    # exists for `TaskGroup`'s intrinsic `wait`, so `extra_args` there
    # is always empty for it) -- reached here as a plain, no-argument
    # `.wait()` call, exactly like the ordinary `MojoAsync *` `.wait()`
    # case above, just over every handle the group has accumulated
    # instead of one. Drives Step A's SHARED scheduler to completion
    # exactly ONCE (it's a single global scheduler regardless of which
    # TaskGroup a task was created through, so one drive call finishes
    # every pending task, group or not), then walks the group's own
    # `MojoList *` (the same GIMPLE-safe goto-based length/index loop
    # `_compr_list_loop` already uses for iterating a MojoList),
    # translating/propagating any pending exception and destroying
    # each handle in turn -- mirrors the ordinary single-task `.wait()`
    # sequence above exactly, just looped.
    if (isinstance(_wait_obj, gimple_ctypes.IdentExpr) and _wait_obj.name in gen._taskgroup_var_api
            and func.member == 'wait' and not node.args):
        return _lmc_taskgroup_wait(gen, _wait_obj)

    # `super().method(args)` — resolve directly to the base struct's method
    # rather than falling through to the generic obj.method() dispatch below,
    # which would try to evaluate `super()` as an ordinary call to a bare
    # function named `super` (undefined symbol at link time — see
    # COMPILE_FAIL_cc_error_ld_returned_n_exit_status).
    # Mirrors myinterpreter.py's eval_IdentExpr/_eval_super: `super()` means
    # "the first base class of the struct the enclosing method belongs to".
    if (isinstance(func.obj, gimple_ctypes.CallExpr) and isinstance(func.obj.func, gimple_ctypes.IdentExpr)
            and func.obj.func.name == 'super' and len(func.obj.args) <= 2):
        # Zero-arg `super()` AND the explicit `super(Type, self)` /
        # `super(Type)` spellings (Lib/argparse.py:1559's
        # `super(_ActionsContainer, self).__init__()`): the zero-arg-only
        # gate sent the explicit form down the generic member-call path,
        # which evaluated `super(...)` as a call to the weak
        # unavailable-stub `super` function (returns 0) and then
        # dispatched `__init__` on 0 -- AttributeError inside every
        # argparse formatter/parser construction.
        return _lmc_super_call(gen, node, func)

    # `self.__class__(args)` / `<known struct instance>.__class__(args)` —
    # real Python CONSTRUCTS A NEW INSTANCE of the object's runtime class
    # (zipfile/_path's `Path._next`: `return self.__class__(self.root,
    # at)`). This codegen has no runtime class objects — `x.__class__`
    # read as a plain VALUE lowers to a runtime type-tag int64_t (see
    # gimple_gen_exprs.py's `_lower_MemberExpr` `__class__` case) — so
    # this call shape used to fall through to the unknown-struct-method
    # fallback and emit a call to the never-defined `{Struct}___class__`
    # symbol (`_Path___class__`), satisfying -fgimple against nothing at
    # all and failing the final LINK ("Undefined symbols"). When the
    # receiver's static struct type is known, lower as an ordinary struct
    # construction of THAT struct — the exact-type approximation this
    # static codegen makes for non-__class__-mutated instances.
    if func.member == '__class__':
        ot_cls, ov_cls = gen.lower_expr(func.obj)
        sn_cls = gimple_exprtypes._struct_name_of(ot_cls)
        if sn_cls in gen.struct_field_types:
            return gen._lower_struct_constructor(
                sn_cls, list(node.args), _gmm_callexpr_node(node).kwargs or [])
        for a in node.args:
            gen.lower_expr(a)
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0')

    # `coro._set_noop_callback()` / `coro^._take_handle()` — the two
    # std.builtin.coroutine.Coroutine methods device_context.mojo's
    # `enqueue_cpu_function`/`enqueue_cpu_range` call on the coroutine
    # object a compiled async closure's call site produces (see
    # _lower_async_closure_construct — a `MojoAsync *` handle, this
    # codegen's own opaque coroutine-handle representation). Real
    # Mojo's `Coroutine`/`RaisingCoroutine` wrap a raw MLIR
    # `!co.routine` handle (`AnyCoroutine`) with these two methods;
    # since this codegen already represents ITS OWN coroutine handles
    # as a `MojoAsync *` (not a real `Coroutine` struct instance), the
    # two methods are modeled directly against that representation
    # rather than attempting to compile std.builtin.coroutine's own
    # Mojo source (which uses raw `__mlir_op.co.resume`/`co.destroy`
    # ops this codegen has no general lowering for):
    #   `_set_noop_callback()` — a no-op here. Real Mojo uses this to
    #     arm a callback for genuinely ASYNCHRONOUS dispatch; this
    #     codegen's own runtime stub (AsyncRT_DeviceContext_
    #     enqueueHostFunction(Range), runtime/mojo_async_runtime.cpp)
    #     is a deliberate synchronous simplification that always
    #     drives the coroutine to completion with one direct resume()
    #     call — see that stub's own docstring — so there is no
    #     separate callback state to arm.
    #   `_take_handle()` — returns the SAME `MojoAsync *` handle this
    #     coroutine's own construction (`_start()`) already produced,
    #     reinterpreted as the plain `int64_t` handle representation
    #     `mojo_coro_resume_generic`/`mojo_coro_destroy_generic` (and
    #     the AsyncRT_DeviceContext_enqueueHostFunction(Range) stubs)
    #     expect — see runtime/fire_async_runtime.h's own docstring on
    #     why handles are plain int64_t there, matching real Mojo's
    #     own AnyCoroutine representation.
    #
    # Under the A3 stack-switch backend (MOJO_CORO=stackswitch,
    # gimple_gen_coro.py) a nested `@parameter async def wrapper()`'s
    # construction (`wrapper()`) instead produces a `MojoGenerator *`
    # handle (this backend's own opaque coroutine-handle representation —
    # see gimple_gen_coro.py's `_C_TRAMPOLINE_TMPL`, `{base}_start` returns
    # `MojoGenerator *`), so the same two methods are modeled the same way
    # against THAT representation: `_set_noop_callback()` a no-op, and
    # `_take_handle()` the same handle bits reinterpreted as int64_t —
    # `__mojo_gen_resume_once`/`__mojo_gen_destroy` (runtime/mojo_coro_gen.c)
    # are the stack-switch equivalent of `mojo_coro_resume_generic`/
    # `destroy_generic`, substituted in by gimple_codegen.py's
    # `BUILTIN_VALUE_MAP` override for `_coro_resume_fn`/`_coro_destroy_fn`
    # when the stack-switch backend is enabled — see bugs/hard/CODEGEN_
    # coro_detached_async_take_handle.md.
    if (func.member in ('_set_noop_callback', '_take_handle')
            and isinstance(func.obj, (gimple_ctypes.IdentExpr, gimple_ctypes.UnaryOp))):
        _obj_type, _obj_val = gen.lower_expr(func.obj)
        if (gimple_ctypes.TypeLattice.is_async(_obj_type) or gimple_ctypes.TypeLattice.is_generator(_obj_type)):
            if func.member == '_set_noop_callback' and not node.args:
                return 'int64_t', gen._new_val('int64_t', '(int64_t)0')
            if func.member == '_take_handle' and not node.args:
                t = gen._cast('int64_t', _obj_val)
                return 'int64_t', t

    # `<compile-time-known-pattern>.split(text)` — see _regex_prog_for.
    #
    # This arm exists because its absence was not a gap but a SILENT wrong
    # answer, and it was the reason the self-hosted compiler could not compile
    # its own source. `fire_compiler.py::_source_lines` asks
    # `_LINE_TERMINATORS.split(src)` for a file's physical lines, and with no
    # case here the receiver — a compiled-pattern object, which this codegen
    # binds to a 0 marker — fell through to the `char *` string-method table
    # and was emitted as
    #
    #     mojo_str_split ((char *)_LINE_TERMINATORS, src)
    #
    # i.e. the pattern OBJECT read as a C string and used as the separator. The
    # split therefore returned nothing, `raw_lines` was empty, and the
    # tokenizer emitted a single EOF token for every input: no tokens, no AST,
    # no `.ci`, which is the stage2 empty-dump bug (its doc was deleted with the fix), and
    # the `.pyi` was still right because it comes from a different pass.
    #
    # `re.split(pattern, text)` (the module-level spelling) lowers the same
    # way; `_LINE_TERMINATORS` is the only caller in the self-host closure.
    if (func.member == 'split' and len(node.args) == 1
            and isinstance(func.obj, gimple_ctypes.IdentExpr)
            and func.obj.name in gen._regex_patterns
            and not node.kwargs):
        info = gimple_ctypes.regex_prog_for(gen, gen._regex_patterns[func.obj.name])
        src_type, src_val = gen.lower_expr(node.args[0])
        if not (gimple_ctypes.TypeLattice.is_voidp(src_type) or gimple_ctypes.TypeLattice.is_cstr(src_type)):
            src_val = gen._cast('char *', gen._ensure_local(src_type, src_val))
        prog_local = gen._new_val('const ReNode *', gimple_ctypes.regex_compile.table_ref(info['prog_var']))
        ranges_local = gen._new_val('const ReRange *', gimple_ctypes.regex_compile.table_ref(info['ranges_var']))
        classinfo_local = gen._new_val('const ReClassInfo *', gimple_ctypes.regex_compile.table_ref(info['classinfo_var']))
        t = gen._call_expr('MojoList *', 'mojo_regex_split', [
            ('const ReNode *', prog_local), ('const ReRange *', ranges_local),
            ('const ReClassInfo *', classinfo_local),
            ('int', str(info['root'])), ('int', str(info['ngroups'])),
            ('char *', src_val)])
        _elem_put(gen, t, 'char *')
        return 'MojoList *', t

    # `m.group()`/`m.start()` where m is a regex-match for-loop variable
    # (see _gen_for_regex_iter / regex_compile.py / BACKLOG-CODEGEN.md §4f).
    # Only the no-arg forms py_tokenize's own `for m in _TOKEN_RE.finditer(...)`
    # uses are handled — `.group(n)`, `.span()`, etc. are not.
    if (isinstance(func.obj, gimple_ctypes.IdentExpr) and func.obj.name in gen._regex_match_vars
            and not node.args):
        ctx = gen._regex_match_vars[func.obj.name]
        if func.member == 'group':
            return 'char *', gen._call_expr('char *', 'mojo_regex_substr',
                                              [('char *', ctx['text_val']),
                                               ('int64_t', ctx['mstart_var']),
                                               ('int64_t', ctx['mend_var'])])
        if func.member == 'start':
            return 'int64_t', gen._call_expr('int64_t', 'mojo_utf8_codepoint_index',
                                                [('char *', ctx['text_val']),
                                                 ('int64_t', ctx['mstart_var'])])
        if func.member == 'end':
            return 'int64_t', gen._call_expr('int64_t', 'mojo_utf8_codepoint_index',
                                                [('char *', ctx['text_val']),
                                                 ('int64_t', ctx['mend_var'])])

    # `dataclasses.fields(x)`/`dataclasses.is_dataclass(x)` on a value
    # whose concrete struct type isn't known statically (e.g. any AST
    # node walked generically by ast_rewriter.py) — dispatch on the
    # runtime type tag via the _mojo_dispatch_* functions gen_module
    # emits once per program from struct_field_types (see there for why).
    # `fields()` returns a MojoList* of field-name strings rather than
    # real dataclasses.Field objects (the loop var's only ever-used
    # attribute in this codebase is `.name`; see the for-loop lowering's
    # _dataclass_fields_vars handling for how `f.name` resolves back to
    # `f` itself).
    # `copy.copy(x)`: a real shallow copy. It used to fall through to the
    # opaque-module receiver stub (`int64_t.copy() stubbed`), which hands back
    # the MODULE marker -- 0 -- so every compiled `copy.copy(node)` was None.
    # `_mojo_dispatch_shallow_copy` copies a reflected struct by its type tag,
    # copies a list/dict/set, and returns anything else (a scalar, a string, a
    # tuple -- immutable, so the object itself IS a copy) unchanged.
    if (gimple_ctypes._is_copy_module_ref(func.obj)
            and func.member == 'copy' and len(node.args) == 1):
        at, av = gen.lower_expr(node.args[0])
        if (gimple_ctypes.TypeLattice.is_u8(at) or gimple_ctypes.TypeLattice.is_i8(at) or gimple_ctypes.TypeLattice.is_uword(at) or gimple_ctypes.TypeLattice.is_i16(at) or gimple_ctypes.TypeLattice.is_u32(at) or gimple_ctypes.TypeLattice.is_cstr(at) or gimple_ctypes.TypeLattice.is_c_int(at) or gimple_ctypes.TypeLattice.is_bool(at) or gimple_ctypes.TypeLattice.is_u16(at) or gimple_ctypes.TypeLattice.is_c_float(at) or gimple_ctypes.TypeLattice.is_double(at) or gimple_ctypes.TypeLattice.is_i32(at)):
            return at, av
        vp = gen._ensure_local(at, av)
        w = gen._call_expr('int64_t', '_mojo_dispatch_shallow_copy', [(at, vp)])
        if gimple_ctypes.TypeLattice.is_word(at):
            return 'int64_t', w
        return at, gen._coerce_to_type('int64_t', at, w)
    if (gimple_ctypes._is_dataclasses_module_ref(func.obj)
            and func.member == 'fields' and len(node.args) == 1):
        at, av = gen.lower_expr(node.args[0])
        vp = gen._ensure_local(at, av)
        return 'MojoList *', gen._call_expr('MojoList *', '_mojo_dispatch_fields', [(at, vp)])
    if (gimple_ctypes._is_dataclasses_module_ref(func.obj)
            and func.member == 'is_dataclass' and len(node.args) == 1):
        at, av = gen.lower_expr(node.args[0])
        vp = gen._ensure_local(at, av)
        return 'int', gen._call_expr('int', '_mojo_dispatch_is_dataclass', [(at, vp)])
    # `dataclasses.replace(obj, **changes)` (used by this compiler's own
    # _subst_idents for comptime alias expansion): no generic struct-clone
    # runtime helper exists to build the real replaced copy, so — as
    # before this dispatch existed, when it fell through to the opaque
    # int/char* method-coercion path below and matched 'replace' there,
    # silently misrouting to a *string* .replace() and stubbing to 0 —
    # approximate with identity (the first positional arg unchanged).
    # Must be intercepted here, before the receiver ('dataclasses', an
    # opaque module reference) can reach the generic char*.replace()
    # dispatch and get a real but semantically wrong string-replace call.
    if (gimple_ctypes._is_dataclasses_module_ref(func.obj)
            and func.member == 'replace' and node.args):
        return gen.lower_expr(node.args[0])

    # Int/scalar MLIR accessors are identity on our scalar representation:
    # `x._int_mlir_index()` / `x.__mlir_index__()` just yield the machine word.
    # (For a real `Int *` receiver, the walked-in Int method handles it.)
    if func.member in ('_int_mlir_index', '__mlir_index__') and not node.args:
        rt, rv = gen.lower_expr(func.obj)
        if (gimple_ctypes.TypeLattice.is_word(rt) or gimple_ctypes.TypeLattice.is_c_int(rt) or gimple_ctypes.TypeLattice.is_i8(rt) or gimple_ctypes.TypeLattice.is_i16(rt) or gimple_ctypes.TypeLattice.is_i32(rt) or gimple_ctypes.TypeLattice.is_u8(rt) or gimple_ctypes.TypeLattice.is_u16(rt) or gimple_ctypes.TypeLattice.is_u32(rt) or gimple_ctypes.TypeLattice.is_uword(rt) or gimple_ctypes.TypeLattice.is_bool(rt)):
            return rt, rv

    # Handle chained attribute calls: os.path.basename(arg) → int64_t_basename(arg)
    # TODO: move to ast_rewriter — this whole os.path.* block is the same
    # kind of "Python idiom -> concrete runtime call" mapping the rewriter
    # (see ast_rewriter.py, e.g. the os_environ_* rules) is meant to hold,
    # just not yet migrated.
    if isinstance(func.obj, gimple_ctypes.MemberExpr):
        _arm_r = _lmc_dotted_receiver(gen, node, func)
        if _arm_r is not None:
            return _arm_r

    # `mod.submod.func(...)` where `mod` is a module marker: `submod` must be
    # either a real submodule of `mod` (`mod/submod.mojo`) or a name `mod`
    # declares. A sibling module that merely shares `mod`'s package is NOT a
    # member of `mod` — modular rejects the qualified access
    # (import_qualified_member_no_leak.mojo).
    if (isinstance(func.obj, gimple_ctypes.MemberExpr)
            and isinstance(func.obj.obj, gimple_ctypes.IdentExpr)):
        _bk_base = _as_str(func.obj.obj.name)
        _bk_member = _as_str(func.obj.member)
        if (_bk_base in getattr(gen, '_module_alias_names', ())
                and _bk_member and _bk_member != _bk_base):
            _bk_path = None
            try:
                _bk_path = gen._submodule_source_path(_bk_base)
            except Exception:
                _bk_path = None
            _bk_is_sub = False
            try:
                _bk_is_sub = bool(gen._submodule_source_path(_bk_base + '.' + _bk_member))
            except Exception:
                _bk_is_sub = False
            if (_bk_path and _bk_path.endswith('.mojo') and not _bk_is_sub
                    and not _mojo_declares(_bk_path, _bk_member)):
                _bln = getattr(func.obj, 'line', 0) or 0
                _blc = getattr(func.obj, 'col', 0) or 0
                _bfn = getattr(gen, '_current_filename', '') or ''
                _bat = f'{_bfn}:{_bln}:{_blc}: ' if _bfn else f'{_bln}:{_blc}: '
                raise RuntimeError(
                    f"{_bat}error: module '{_bk_base}' has no declaration '{_bk_member}'")

    # `import a.b` binds `a`, so `a.b.f(...)` is a TWO-hop attribute call
    # ...
    if (isinstance(func.obj, gimple_ctypes.MemberExpr)
            and isinstance(func.obj.obj, gimple_ctypes.IdentExpr)):
        _arm_r = _lmc_two_hop_module_call(gen, node, func)
        if _arm_r is not None:
            return _arm_r

    # Handle module method calls: module_name.function(args)
    if isinstance(func.obj, gimple_ctypes.IdentExpr):
        _arm_r = _lmc_name_receiver(gen, node, func)
        if _arm_r is not None:
            return _arm_r

    # PART 6 (2026-10-23, family S): `Codepoint.ord(<string>)` — a STATIC-
    # style call whose receiver is the TYPE name. `Codepoint` is an
    # imported scalar type this codegen never materializes (no struct in
    # `struct_field_types`, no value for the generic receiver path), so the
    # old route read the receiver as the `/* ct param or undeclared:
    # Codepoint */` placeholder word 0 and stubbed `.ord()` to 0 — a
    # compile-green, value-wrong 0. The real semantics (codepoint.mojo's
    # `def ord(string: StringSlice[_]) -> Codepoint`, "similar to the ord()
    # free function") is the first UTF-8 CODE POINT of the argument, and
    # test_iterators pins it EQUAL to the codepoints iterator's decoded
    # `__next__` (`assert_equal(s3_iter.__next__(), Codepoint.ord("߷"))` —
    # 2295, which the byte-based `mojo_ord` would answer 224). Gated on the
    # measured spelling + arity: a single-arg `ord` on the `Codepoint` type
    # name; any other shape falls through to the receiver path unchanged.
    if (func.member == 'ord'
            and isinstance(func.obj, gimple_ctypes.IdentExpr)
            and func.obj.name == 'Codepoint'
            and len(node.args) == 1
            and not (getattr(node, 'kwargs', None) or [])):
        _ord_at, _ord_av = gen.lower_expr(node.args[0])
        _ord_av = _text_arg(gen, _ord_at, _ord_av)
        return 'int64_t', gen._call_expr(
            'int64_t', 'mojo_str_first_codepoint', [('char *', _ord_av)])

    # A method named by a class of this program (`Base.k(self, n)`): the
    # receiver is the class's value word (its type tag), not an instance of
    # unknown kind. The word-receiver path below treated it as a dynamic
    # object and went through `mojo_getattr` + a bound call with only the
    # written arguments, so a parameter left out (a default) arrived as 0 —
    # or a NULL pointer for a container default that the callee followed.
    # Lower it as the static call `super()` makes: `_lower_struct_method_call`'s
    # class-ref arm keeps the written arguments (the first is `self` for an
    # instance method, or the prepended class tag for a classmethod) and pads
    # every omitted slot from the class's own default table.
    if (isinstance(func, gimple_ctypes.MemberExpr)
            and isinstance(func.obj, gimple_ctypes.IdentExpr)
            and _as_str(func.obj.name) in gen.struct_field_types
            and _as_str(func.obj.name) not in gen.var_types
            and _as_str(func.obj.name) not in getattr(gen, '_global_var_types', ())
            and _lmc_defining_struct(gen, _as_str(func.obj.name),
                                     _as_str(func.member))):
        _cr_ot, _cr_ov = gen.lower_expr(func.obj)
        return gen._lower_struct_method_call(
            _cr_ov, _cr_ot, _as_str(func.member), node)

    ot, ov = gen.lower_expr(func.obj)
    if gimple_ctypes.is_opt_box(ot):
        _oc = _lmc_opt_box(gen, node, func, _as_str(func.member), ot, ov)
        if _oc is not None:
            return _oc
    # `self._decolor(x)` where `_decolor` is a @property RETURNING a callable
    # (Lib/argparse.py >= 3.15: the getter returns `self._cached_decolor`):
    # the call is (read the property)(x), not a call ON the getter. Direct
    # struct dispatch passed x into the getter, whose signature has no slot
    # for it -- "too many arguments to function '...__decolor'; expected 1,
    # have 2" at all 63 sites, the whole module refused by the dylib build.
    # Read the property value (the ordinary MemberExpr lowering, whose
    # 0-arg re-dispatch still reaches the getter below -- hence the >= 1
    # guard) and call THAT through the maybe-bound helpers. A 0-arg call
    # spelling stays on the old path: it is indistinguishable from the
    # property read itself.
    _precv_struct = gimple_exprtypes._struct_name_of(ot)
    if (_precv_struct
            and _as_str(func.member) in gen._struct_property_names.get(_precv_struct, ())
            and not getattr(node, 'kwargs', None)
            and 1 <= len(node.args) <= 8):
        _pt, _pv = gen.lower_expr(func)
        _pwords = []
        for _pa in node.args:
            _pat, _pav = gen.lower_expr(_pa)
            _pwords.append(_pav if gimple_ctypes.TypeLattice.is_word(_pat)
                           else gen._cast('int64_t', _pav))
        _pres = gen._call_expr('int64_t', f'mojo_maybe_bound_call_{len(_pwords)}',
                               [('void *', gen._cast('void *', f"{_pv}"))]
                               + [('int64_t', _pw) for _pw in _pwords])
        gen._word_mark_dyn(_pres)
        return 'int64_t', _pres
    # `o.m(args)` on an instance of a class made at run time (or `Foo.m(args)` on the class):
    # the method is in the class table (found through the bases), never a container/struct
    # method of an untyped word.
    if (isinstance(func.obj, gimple_ctypes.IdentExpr)
            and gen._rtobj_kinds.get(('l', _as_str(func.obj.name)))
            and not getattr(node, 'kwargs', None)
            and not any(isinstance(a, gimple_ctypes.UnaryOp) and _as_str(a.op) in ('*', '**')
                        for a in node.args)):
        if len(node.args) > 7:
            raise RuntimeError(
                'cannot compile module: a method call on a class made at run time takes at '
                'most 7 arguments (bug:CODEGEN_enum_runtime_class_creation)')
        words = []
        for a in node.args:
            at, av = gen.lower_expr(a)
            words.append(gen._call_expr('int64_t', 'mojo_box_from_double', [('double', av)])
                         if gimple_ctypes.TypeLattice.is_double(at) else gen._to_int64(at, av))
        words += [gen._new_val('int64_t', '(int64_t)0')] * (7 - len(words))
        res = gen._call_expr('int64_t', 'mojo_rtobj_method_call',
                             [('int64_t', gen._to_int64(ot, ov)),
                              ('char *', gen._intern_string(_as_str(func.member))),
                              ('int64_t', gen._cast('int64_t', f"{len(node.args)}"))]
                             + [('int64_t', w) for w in words])
        gen._word_mark_dyn(res)
        return 'int64_t', res
    # The receiver's RAW lowered pair, before the resolution blocks below
    # may retag `ot` (the classmethod-receiver block can retag an
    # int64_t-typed `cls` to `{Struct} *`). The generator-method call
    # branch needs this original scalar tag: a compiled @classmethod
    # GENERATOR's start function takes an opaque, never-read int64_t
    # `cls` placeholder in its receiver slot, so the raw int64_t pair is
    # what must be passed for it (see the branch's own comment).
    _recv_ot_raw, _recv_ov_raw = ot, ov
    # A DICT whose value type this compile recorded as a struct pointer:
    # `players["ann"].win()` read the pointer through the boxed accessor (a
    # struct slot comes back as its pointer), so the receiver's static type is
    # known and the call resolves to the class's own method. That matters
    # beyond typing: a runtime-dispatched call cannot apply a method's
    # DEFAULTED arguments, so `win(points=10)` read an uninitialised register
    # and returned garbage (classes/15).
    if (gimple_ctypes.TypeLattice.is_int_word(ot)
            and isinstance(func.obj, gimple_ctypes.SubscriptExpr)
            and isinstance(func.obj.obj, gimple_ctypes.IdentExpr)):
        _dvt = _as_str(gen._dict_val_types.get(_as_str(func.obj.obj.name), ''))
        if (_dvt and gimple_ctypes.TypeLattice.ends_in_star(_dvt)
                and not gimple_ctypes.TypeLattice.is_cstr(_dvt)
                and _dvt[:-2].strip() in gen.struct_field_types):
            _dvt_w = gen._to_int64(ot, ov)
            ot, ov = _dvt, gen._coerce_to_type('int64_t', _dvt, _dvt_w)
    # `split` is both a string method and a pattern method: on a word of UNKNOWN kind
    # (a compiled pattern held in a local, `re.compile(...)`'s result) the run time
    # picks (`mojo_split_dyn`).
    if (_as_str(func.member) == 'split' and gimple_ctypes.TypeLattice.is_int_word(ot)
            and (gen._word_is_dyn(ov)
                 or (isinstance(func.obj, gimple_ctypes.IdentExpr)
                     and _as_str(func.obj.name) in gen._dyn_word_locals))
            and len(node.args) <= 1 and not getattr(node, 'kwargs', None)):
        return _lower_re_dynamic_call(gen, node, ov, 'split')
    # A receiver that lowers to a DEFERRED, uncalled bound-method value
    # (`self.name.rfind('.')` where `name` is a bare @property read —
    # pathlib/__init__.py's `PurePath.stem`) must be AUTO-INVOKED before
    # method dispatch: real Python evaluates `self.name` to its value,
    # then calls `.rfind(...)` on THAT. Left alone, the call fell through
    # to the generic unknown-receiver fallback which mangled
    # `{ot}_{method}` into a never-defined extern symbol
    # (`MojoBoundMethod_rfind`) — an undefined-symbol LINK failure.
    # Mirrors this file's own `_auto_invoke_bound_method_value`, already
    # used by the subscript/binary-operand/chained-member consumer paths
    # for the identical deferred-value shape; a stored local
    # (`f = self.b; f()`) is unaffected — it calls through the var path
    # (_lower_bound_method_call), never reaching this MemberExpr branch.
    if gimple_ctypes.TypeLattice.is_bound_method(ot):
        ot, ov = _auto_invoke_bound_method_value(gen, ov)
    method = func.member

    # Names only `str` has, on a word of unknown kind: the word is a string box
    # or a bare string, unless some class defines the method itself.
    if (method in ('removeprefix', 'removesuffix', 'expandtabs', 'splitlines', 'partition', 'rpartition')
            and gimple_ctypes.TypeLattice.is_int_word(ot)
            and not any(f'{_owner}_{method}' in gen.func_return_types for _owner in gen.struct_field_types)):
        _sv = gen._call_expr('char *', 'mojo_word_as_text', [('int64_t', _held_word(gen, ot, ov))])
        return gen._lower_str_method(_sv, method, node.args, node.kwargs)
    if (method == '__next__' and not node.args
            and not getattr(node, 'kwargs', None)
            and gimple_ctypes.TypeLattice.is_generator(gen._get_actual_type(ot, ov))):
        api = gen._generator_var_api.get(ov)
        if api is not None:
            return gen._lower_generator_next(ov, api)

    # `it.__next__()` on a resumable iterator local is `next(it)` — Python
    # spells the same operation both ways, and this branch used to fall
    # through to the stub that answers 0 for an unrecognised method call. A
    # caller draining an iterator with the explicit spelling therefore read
    # 0 and advanced nothing, silently, and `test/collections/test_span.mojo`
    # ends `test_iter` with exactly that call inside `assert_raises()`.
    # Routed to `_lower_next_iter_cursor` — the SAME body `next()` uses, not a
    # second copy — with an empty argument list, so exhaustion raises rather
    # than yielding a default.
    if (method == '__next__' and not node.args
            and not getattr(node, 'kwargs', None)
            and not gen._locally_binds_name('__next__')
            and isinstance(func.obj, gimple_ctypes.IdentExpr)):
        _cur = itc.cursor_for(gen, gen._cname(func.obj.name))
        if itc.has_cursor(gen, gen._cname(func.obj.name)):
            return gen._lower_next_iter_cursor(node, _cur, ())

    # struct.Struct instance namespace — receiver holds a compiled
    # `MojoStructFmt *`. Deliberately TOTAL (not gated on a method-name
    # whitelist that falls through): see _lower_struct_attr_call.
    if gimple_ctypes.TypeLattice.is_struct_fmt(ot):
        # A handle reached through a field or class attribute
        # (`self.F.unpack(buf)` with `var F = struct.Struct('<if')`) has no
        # local name for `_struct_formats` to be keyed on, so recover the
        # format from the attribute's declaration instead. Without it the
        # unpack result had no per-slot kinds at all and a mixed format's
        # float slot read back as its raw IEEE-754 bits on every statically
        # indexed read (`t[1]`, `a, b = t`) — the whole-result repr was
        # right only because the runtime records the kinds on the value
        # itself (see gimple_codegen's `_struct_attr_formats`). Looked up
        # once per call site, and only when the value key already missed, so
        # a local handle (`s = struct.Struct('<if')`) never pays for it.
        if ov not in gen._struct_formats and isinstance(func.obj, gimple_ctypes.MemberExpr):
            _afmt = _struct_attr_format(gen, func.obj)
            if _afmt:
                gen._struct_formats[ov] = _afmt
        if method in ('pack', 'unpack', 'unpack_from', 'pack_into',
                      'iter_unpack'):
            return _lower_struct_instance_method(gen, ov, method, node)
        return _lower_struct_attr_call(gen, method, node)

    # ── Awaitable protocol (Future/Event) — sync (non-coroutine) call sites ──
    # gimple_gen_coro.py's `_rewrite_async_expr` already rewrites
    # `create_future()` / `Event()` / `.set_result(v)` / `.set()` / `.done()`
    # / `.is_set()` / `.clear()` to the A3 runtime shims
    # (runtime/mojo_coro_gen.c) INSIDE an async coroutine body. asyncio's own
    # ORDINARY methods touch the very same int64_t handles from plain
    # synchronous code — `Queue.put_nowait` → `_wakeup_next(waiters)` →
    # `waiter.set_result(None)`, `Queue.__init__`'s `self._finished =
    # Event()` / `self._finished.set()` — so the identical rewrite has to
    # fire here too or the handle is treated as an unknown-method scalar
    # stub and the two paths disagree (anchor: bugs/COMPILE_FAIL_asyncio_
    # queues.md gap 1).
    #
    # Safety scoping:
    #   * Only when this module actually emitted a stack-switch coroutine
    #     unit (`_stackswitch_coro_c_units`) — that is exactly the condition
    #     under which gimple_module_gen.py emits the `extern` decls for
    #     these shims, and no coroutine-free module ever needs them.
    #   * Never when the receiver is a compiled struct that itself defines a
    #     same-named method (a real user class with its own `.set()` /
    #     `.done()` still dispatches normally below).
    # The Future/Event API names are otherwise unambiguous: no `.mojo`
    # source and no non-asyncio stdlib module calls them (grep-confirmed),
    # and the runtime shims are callable from any C context.
    if (os.environ.get('MOJO_CORO', 'stackswitch') != 'cpp'
            and (getattr(gen, '_stackswitch_coro_c_units', None)
                 or getattr(gen, '_native_future_bridge', False))
            and not getattr(node, 'kwargs', None)):
        _arm_r = _lmc_native_future_api(gen, node, func, method, ot, ov)
        if _arm_r is not None:
            return _arm_r

    # `cls.method(...)` inside a @classmethod: resolve `cls` to the struct
    # enclosing the current classmethod (current_func_name is e.g.
    # `TypeLattice_join_all`). Without this, `cls` lowers to a boxed
    # int64_t, `_struct_name_of('int64_t')` is 'int64_t', and `cls.join`
    # falls into the generic `mojo_obj_call1` dispatch (which for a class
    # ref is a NULL obj -> miscompile to mojo_str_join). Route it to the
    # struct-method call so `TypeLattice_join(...)` is emitted.
    # NOTE: key off `ov` (the lowered C name) rather than `func.obj.name`
    # — in the compiled binary, reading `.name` on a boxed IdentExpr
    # handle falls back to mojo_obj_getattr -> NULL, so an isinstance+name
    # check never fires; `ov` is the reliable `'cls'` value from lower_expr.
    #
    # Gate on `self.current_func_name in self._classmethod_names` too —
    # a bare `ov == 'cls'` match alone fires for ANY parameter/local
    # merely NAMED `cls`, not just a real classmethod's implicit first
    # argument. The descriptor protocol's `__get__(self, instance,
    # cls=None)` has exactly such a parameter: real Mojo/Python code
    # (`Lib/string/__init__.py`'s `_TemplatePattern.__get__` calling
    # `cls._compile_pattern()`, where `cls` is whatever class touched the
    # descriptor at the call site -- `Template` here, but in general
    # unknowable statically) would otherwise get `_cns` resolved from
    # `current_func_name`'s OWN enclosing struct (`_TemplatePattern`,
    # since it's a real struct-field-types member and the longest-prefix
    # loop below has no way to tell "the enclosing struct" apart from
    # "the struct this dynamically-typed value actually holds") and emit
    # a call to `_TemplatePattern__compile_pattern`, a symbol nothing
    # defines (`_compile_pattern` is only ever a method of `Template`) —
    # an undefined-symbol link failure, not a compile error, so it
    # slipped past every gcc-level check for a long time. `_classmethod_
    # names` (populated in gen_module's Pass 1b, exact-mangled-name match
    # like `_static_methods` — a known, accepted limitation for
    # overloaded methods, see `_static_methods`'s own callers) is only
    # populated for real `@classmethod`s plus the two dunders Python
    # treats as implicit classmethods (`__init_subclass__`/
    # `__class_getitem__`), so ordinary methods with a same-named
    # parameter no longer match.
    if (ov == 'cls' and gen.current_func_name
            and gen.current_func_name in gen._classmethod_names
            and not gen.current_func_name.endswith('___init_subclass__')
            and '__init_subclass__' not in gen.current_func_name):
        # Derive the enclosing struct name from current_func_name (the
        # mangled `<Struct>_<method>` form). A single rsplit('_', 1) is
        # WRONG when the METHOD name itself contains an underscore —
        # `TypeLattice_join_all` (join_all is the method) rsplit to
        # 'TypeLattice_join', so the `_cns`/`f'{_cns}_{method}'` checks
        # below saw a phantom struct and never fired, and cls.join fell
        # through to the string-`.join` path (mojo_str_join) — a hard
        # segfault (parts = a class ref read as a list). Match the
        # LONGEST `_`-separated prefix of current_func_name that names a
        # real struct (in struct_field_types) or a compiled classmethod
        # (`f'{prefix}_{method}'` in func_return_types). Longest-first
        # so a struct whose own NAME contains `_` (e.g. My_Class) still
        # resolves to the full name, not its leading fragment.
        _cns = None
        _parts = gen.current_func_name.split('_')
        for _k in range(len(_parts), 0, -1):
            _cand = '_'.join(_parts[:_k])
            if (_cand in gen.struct_field_types
                    or f'{_cand}_{method}' in gen.func_return_types):
                _cns = _cand
                break
        # Accept both real structs AND plain helper classes (TypeLattice,
        # etc.) whose static/classmethods are compiled functions.
        if (_cns is not None
                and (_cns in gen.struct_field_types
                     or f'{_cns}_{method}' in gen.func_return_types)):
            ot = f"{_cns} *"

    # Check if the value is a temp variable — if so, get its real type from var_types
    if ov.startswith('_t') and hasattr(gen, 'var_types') and ov in gen.var_types:
        ot = _elem_name(gen.var_types[ov])
    # Also check for regular variables
    elif isinstance(func.obj, gimple_ctypes.IdentExpr):
        _vname = func.obj.name
        _vtype = None
        if hasattr(gen, 'var_types'):
            _vtype = _elem_name(gen.var_types.get(_vname))
        if not _vtype and hasattr(gen, '_global_var_types'):
            _vtype = gen._global_var_types.get(_vname)
        if not _vtype and hasattr(gen, '_inferred_var_types'):
            _ft = getattr(gen, 'current_func_name', '')
            if _ft in gen._inferred_var_types:
                _vtype = gen._inferred_var_types[_ft].get(_vname)
        if _vtype and isinstance(_vtype, str):
            # If it's a struct type, prefer it
            for _sn_cand in getattr(gen, 'struct_field_types', {}).keys():
                if _sn_cand and _sn_cand in str(_vtype):
                    # For struct values passed by value as int64_t, we need to handle specially
                    pass  # Let struct method call handle it

    # Resolve actual type for int64_t-stored pointers (e.g. char* returned as int64_t)
    ot_orig = ot
    ot = gen._get_actual_type(ot, ov)
    # If _get_actual_type resolved int64_t → a pointer type (MojoDict*, MojoList*, etc.),
    # emit an explicit cast so ov is a properly-typed local — otherwise _emit_call will
    # see matching types and skip the coercion, leaving GCC with an int64_t where a
    # pointer is expected.
    if ot != ot_orig and gimple_ctypes.TypeLattice.ends_in_star(ot) and gimple_ctypes.TypeLattice.is_word(ot_orig):
        ov_local = gen._ensure_local('int64_t', ov)
        ip_cast = gen._new_temp('int64_t')
        np_cast = gen._new_temp(ot)
        gen._cast_into(ip_cast, 'int64_t', ov_local)
        gen._cast_into(np_cast, ot, ip_cast)
        if ov in gen._dict_val_types:
            gen._dict_val_types[np_cast] = gen._dict_val_types[ov]
        # The cast is the same module global's value (a global read whose
        # container type was resolved only here): carry its source so a
        # refinement of this receiver still reaches the name.
        if ov in gen._global_read_src:
            gen._global_read_src[np_cast] = gen._global_read_src[ov]
        ov = np_cast

    # Try to resolve the actual type of the receiver by inspecting the
    # member-expression chain (e.g. self.items → look up items's field type
    # on self's struct).  Runs unconditionally so every struct field access
    # gets a chance at the real type before the method-dispatch logic below.
    if isinstance(func.obj, gimple_ctypes.MemberExpr):
        resolved_type = gen._resolve_member_expr_type(func.obj)
        if resolved_type:
            ot = resolved_type
        elif (gimple_ctypes.TypeLattice.ends_in_star(ot)
              and not (gimple_ctypes.TypeLattice.is_list(ot)
                       or gimple_ctypes.TypeLattice.is_dict(ot)
                       or gimple_ctypes.TypeLattice.is_set(ot)
                       or gimple_ctypes.TypeLattice.is_bytes(ot)
                       or gimple_ctypes.TypeLattice.is_cstr(ot))
              and gimple_exprtypes._struct_name_of(ot) not in gen.struct_field_types):
            # Member expression on an unknown struct — we can't resolve
            # the field type, so treat the receiver as an opaque int64_t
            # to enable the container-method coercion below (e.g. for
            # self.items.append(Y) where items's List type is untracked).
            # A receiver whose lowered type is ALREADY a builtin container
            # (`sys.argv`, lowered to a MojoList * by mojo_get_argv) is not
            # an unknown struct and is not degraded: the opaque-word arm
            # below has no list arm for `pop`/`copy`, so `sys.argv.pop(1)`
            # answered the str stub (`TODO: char*.pop`, 0) and removed
            # nothing. That is the no-op fire.py's own `build`/`run`/
            # `--dump-full` argv stripping hit in the self-hosted binary.
            # A `char *` receiver is likewise already resolved (a String
            # field read through a ref-accessor call, e.g.
            # `curr[].value.__hash__(hasher)`): degrading it to the opaque
            # word folded the POINTER into hashers and stubbed every
            # string method, so it keeps its type and reaches the string
            # dispatch below.
            ov_local = gen._ensure_local(ot, ov)
            ip = gen._new_temp('int64_t')
            gen._cast_into(ip, 'int64_t', ov_local)
            ot = 'int64_t'
            ov = ip
    # compiled generator METHOD on obj's struct type (self._generator_
    # method_api, keyed by (struct_name, method_name) — see that dict's
    # docstring in __init__) — constructs the coroutine, binding `self`
    # to obj, via the C++20-emitted `<base>_start(self, args...)`,
    # mirroring the free-function generator call check in _lower_call
    # (`fname_raw in self._generator_api`) but routed through THIS
    # method-call path since the receiver is `obj.method(...)`, not a
    # bare identifier call. Checked here, after `ot` has been resolved
    # to the receiver's real struct-pointer type by the blocks just
    # above, and before every other struct-method special case below —
    # a generator-method call must never fall through to the ordinary
    # StructName_method(...) lowering (there is no such ordinary C
    # function for it; see gen_module's Phase 2a skip for
    # _supported_generator_methods).
    #
    # The lookup also fires for a CLASS-LEVEL receiver (`Widget.make_
    # range(...)` on a compiled @classmethod generator): there `ot` is
    # the class-ref lowering (int64_t), which never ends in ' *', so
    # the pointer-typed branch below used to miss it entirely and the
    # call fell through to the ordinary ClassName_method(...) lowering
    # — a symbol gen_module's Phase 2a deliberately never emits for a
    # compiled generator method ("implicit declaration of function
    # 'Widget_make_range'"). The api entry's emitted signature carries
    # an opaque int64_t placeholder in the receiver slot (never read by
    # the unit — see _gen_cpp_generator_unit's cls handling), so passing
    # the class-ref value positionally, exactly like the ordinary
    # classmethod branch below prepends `(ot, ov)`, is all the ABI
    # needs.
    _gm_struct_name = gimple_exprtypes._struct_name_of(ot) if isinstance(ot, str) and gimple_ctypes.TypeLattice.ends_in_star(ot) else None
    _gm_api = None
    if _gm_struct_name is not None:
        _gm_api = gen._generator_method_api.get((_gm_struct_name, method))
    elif (isinstance(func.obj, gimple_ctypes.IdentExpr)
            and func.obj.name not in gen.var_types
            and func.obj.name not in gen._compiled_modules
            and gimple_ctypes.TypeLattice.is_int_word(ot)):
        _gm_api = gen._generator_method_api.get((func.obj.name, method))
    if _gm_api is not None:
        return _lmc_generator_method(gen, node, _gm_api, _recv_ot_raw, _recv_ov_raw, method, ot, ov)
    # Inherited compiled generator/async method: the receiver's concrete
    # struct lists no unit of its own (the stack-switch pass registers
    # the DEFINING struct only), so resolve through the MRO -- CPython's
    # answer for `cm.__aenter__()` on a subclass instance is the base's
    # method, and the miss here used to stub it as unavailable.
    if _gm_struct_name is not None:
        _gm_mro = _gm_api_via_mro(gen, _gm_struct_name, method)
        if _gm_mro is not None:
            _gm_owner = _gm_mro[0]
            # Explicit cast (see the tag-dispatch arm): a typed receiver
            # local of the subclass pointer must convert to the owner
            # pointer explicitly or gcc rejects the assignment.
            _gm_recv = gen._cast(f"{_gm_owner} *", ov)
            return _lmc_generator_method(gen, node, _gm_mro[1], _recv_ot_raw, _recv_ov_raw, method, f"{_gm_owner} *", _gm_recv)
    # Async-context-manager protocol on a receiver whose STATIC type is a
    # base that defines no protocol (`async with self._recreate_cm():`
    # -- declared return the decorator base, runtime object a subclass
    # with one): dispatch on the runtime class tag, mirroring the C++
    # backend's `_cpw_async_with` table. See
    # `_lmc_async_protocol_tag_dispatch`.
    _pd = _lmc_async_protocol_tag_dispatch(gen, node, _recv_ot_raw, _recv_ov_raw, method, ot, ov)
    if _pd is not None:
        return _pd

    # ── Builtin-`dict` subclass container delegation ─────────────────────
    # A user struct whose transitive bases bottom out at builtin `dict`
    # (see gen_module_impl's `_dict_subclass_structs`) carries a hidden
    # `_data: MojoDict *` backing store. `.get()/.keys()/.values()/
    # .items()/.update()/.pop()/.setdefault()/.clear()` on such an instance
    # are real inherited `dict` methods — route them at `inst->_data`,
    # exactly like `d[k]` / `k in d` / `len(d)` already do — UNLESS this
    # struct (or a local base up its MRO) defines its own override, in
    # which case ordinary struct-method dispatch below wins. Counter /
    # OrderedDict / defaultdict use these heavily. See
    # bug:COMPILE_FAIL_collections___init__ (3-arg type() refusal; feature open). Checked here, right after
    # `ot` has been resolved to the receiver's real struct-pointer type
    # and BEFORE every generic fallback (opaque-int coerce, the
    # `_sn not in func_return_types` mojo_obj_call1 stub, struct-method
    # dispatch) that would otherwise mis-lower an inherited container call.
    if isinstance(ot, str) and gimple_ctypes.TypeLattice.ends_in_star(ot):
        _dsub_m = gen._dict_subclass_of(ot)
        if (_dsub_m
                and method in ('get', 'keys', 'values', 'items',
                               'update', 'pop', 'setdefault', 'clear')
                and not gen._dict_subclass_defines(_dsub_m, method)):
            _dsub_dp = gen._new_val('MojoDict *', f"{ov}->_data")
            return gen._lower_dict_method(_dsub_dp, method, node.args, node.kwargs)
        # ── Builtin-`bytes` subclass method delegation ──────────────────
        # An inherited bytes method (`.decode`/`.hex`/`.startswith`/
        # `.split`/`.replace`/`.strip`/`.find`/`.count`/...) on a
        # `class X(bytes)` instance routes to the backing MojoBytes,
        # unless the subclass defines its own override. See
        # bugs/COMPILE_FAIL_zipfile___init__.md.
        _bsub_m = gen._bytes_subclass_of(ot)
        if (_bsub_m
                and method in ('decode', 'hex', 'startswith', 'endswith',
                               'find', 'index', 'rfind', 'count', 'split',
                               'rsplit', 'splitlines', 'replace', 'strip',
                               'lstrip', 'rstrip', 'lower', 'upper', 'join',
                               '__len__', '__contains__')
                and not gen._struct_defines_method(_bsub_m, method)):
            _bsub_bp = gen._new_val('MojoBytes *', f"{ov}->_data")
            return gen._lower_bytes_method(_bsub_bp, method, node.args, node.kwargs)
        # ── Builtin-`list` subclass method delegation ──────────────────
        # An inherited list method (`.append`/`.extend`/`.insert`/`.pop`/
        # `.remove`/`.sort`/`.reverse`/`.index`/`.count`/`.clear`/`.copy`/
        # `.popleft`/`.appendleft`) on a `class B(list)` instance routes to
        # the backing MojoList, unless the subclass defines its own override
        # (the MRO walk is the dict arm's `_dict_subclass_defines`, which is
        # kind-agnostic). Without this arm the call fell to the dynamic
        # dispatch stub, which answers 0 — `b.append(x)` was a silent no-op
        # (the CODEGEN_list_subclass_has_no_container_backing_store bug).
        _lsub_m = gen._list_subclass_of(ot)
        if (_lsub_m
                and method in ('append', 'extend', 'insert', 'pop', 'remove',
                               'sort', 'reverse', 'index', 'count', 'clear',
                               'copy', 'popleft', 'appendleft')
                and not gen._dict_subclass_defines(_lsub_m, method)):
            _lsub_dp = gen._new_val('MojoList *', f"{ov}->_data")
            return gen._lower_list_method(_lsub_dp, method, node.args, node.kwargs)

    # ── UNBOUND BUILTIN-TYPE method call: `str.lower(s)`, `list.append(l, x)` ──
    # Python's `TypeName.method` is a plain function whose first parameter is
    # `self`, so `str.lower(s)` and `s.lower()` must lower to the same call.
    # Without this arm the TYPE name lowered as a value (`str` is in
    # `BUILTIN_VALUE_MAP`, so `_funcptr_mojo_str`) and the member read fell to
    # the dynamic-dispatch stub, which answers 0: `sorted(words, key=str.lower)`
    # built an all-zero key list and returned the input order, exit 0 (the
    # c-analyzer corpus's strings/30_string_compare_sort row). Delegating to
    # the same `_lower_<kind>_method` a DIRECT call on the first argument uses
    # keeps one lowering for both spellings — no second copy to drift.
    if (isinstance(func.obj, gimple_ctypes.IdentExpr)
            and getattr(node, 'args', None)
            and func.obj.name in ('str', 'bytes', 'bytearray', 'list', 'dict',
                                  'set', 'frozenset', 'tuple')
            and func.obj.name not in gen.var_types
            and func.obj.name not in gen.struct_field_types
            and func.obj.name not in gen.imported_symbols):
        _ub_t, _ub_v = gen.lower_expr(node.args[0])
        _ub_rest = list(node.args[1:])
        _ub_kw = getattr(node, 'kwargs', None) or []
        _ub_name = _gmm_as_str(func.obj.name)
        if _ub_name == 'str':
            if gimple_ctypes.TypeLattice.is_word(_ub_t):
                _ub_v = gen._cast('char *', _ub_v)
            return gen._lower_str_method(_ub_v, _gmm_as_str(method), _ub_rest, _ub_kw)
        if _ub_name in ('bytes', 'bytearray'):
            if gimple_ctypes.TypeLattice.is_word(_ub_t):
                _ub_v = gen._coerce_to_type('int64_t', 'MojoBytes *', _ub_v)
            return gen._lower_bytes_method(_ub_v, _gmm_as_str(method), _ub_rest, _ub_kw)
        if _ub_name == 'dict':
            return gen._lower_dict_method(_ub_v, _gmm_as_str(method), _ub_rest, _ub_kw)
        if _ub_name in ('set', 'frozenset'):
            return gen._lower_set_method(_ub_v, _gmm_as_str(method), _ub_rest)
        # list / tuple: one MojoList lowering serves both (`.count`/`.index`
        # are the tuple methods, and a tuple value IS a MojoList here).
        return gen._lower_list_method(_ub_v, _gmm_as_str(method), _ub_rest, _ub_kw)

    # ── Class/static method call: ClassName.method(args) → ClassName_method(args) ──────
    # Must intercept BEFORE the opaque-int coerce below, which would misidentify
    # 'join' as a string method and corrupt the class ref.
    # The historical gate only matched `ot == 'int'` + `name in struct_field_types`.
    # Two gaps in it, both of which made a REAL classmethod call silently fall
    # through to the opaque-int coerce / string-`.join` special case below and
    # miscompile:
    #   (a) a class ref lowers to ('int64_t', 0) (see _lower_IdentExpr's class-ref
    #       branch), never 'int' — so the `ot == 'int'` check never fired for a
    #       genuine classmethod call at all;
    #   (b) a classmethod that is a REAL compiled function
    #       (`ClassName_method` ∈ func_return_types) must be resolved even when
    #       the class's struct_field_types entry is empty of that method.
    #       `TypeLattice.join(lt, rt)` (a plain helper class, no `join` field)
    #       fell through, got its receiver cast to `char *`, and resolved
    #       `.join` as a STRING method — `mojo_str_join(NULL, (MojoList*)lt)` —
    #       a hard segfault (parts = the "int64_t" type-string literal read as
    #       a list).
    # Fix: gate on the METHOD being a real compiled function (`ot` in
    # int/int64_t is the class-ref lowering), NOT on struct_field_types
    # membership — that's what distinguishes a real classmethod from a
    # hardcoded ctypes-structure shim (e.g. `_ReflectTable.in_dll` → a `char *`
    # dlsym stub in the unimplemented-helpers preamble, which is NOT in
    # func_return_types and must keep its historical opaque-int handling).
    # A static/classmethod reached through an IMPORT ALIAS (`from M import C as
    # _C`, then `_C.cm(...)`; the c-analyzer's `_KIND.get_group(k)`): both the
    # emitted call symbol and the `_classmethod_names`/`func_return_types`
    # entries are keyed by the DEFINING name, so the gate has to resolve the
    # alias first or the call fell through to the scalar-method stub and
    # answered the class tag.
    _cm_cls = None
    if isinstance(func.obj, gimple_ctypes.IdentExpr):
        _cm_cls = _struct_import_alias(gen, _as_str(func.obj.name))
    if (isinstance(func.obj, gimple_ctypes.IdentExpr)
            and func.obj.name not in gen.var_types
            and func.obj.name not in gen._compiled_modules
            and (f"{_cm_cls}_{gimple_ctypes._safe_name(method)}" in gen.func_return_types
                 or (_cm_cls in gen.struct_field_types
                     and _declared_method_return(gen, _cm_cls, method) is not None))
            and gimple_ctypes.TypeLattice.is_int_word(ot)):
        return _lmc_unbound_class_receiver(gen, node, func, method, ot, ov)

    # ── .copy() on Copyable scalars is an identity operation ──────────────
    # Must happen BEFORE the opaque-int→container coercion block, which
    # would cast int64_t to char* and route through _lower_str_method.
    if method == 'copy':
        return _lmc_copy(gen, node, ot, ov)

    # `.get(<float literal>)` on an opaque/unresolved int64_t receiver is
    # never real dict.get(key) usage (dict keys are essentially never
    # float literals in real Python) -- it's the AsyncResult.get(timeout)/
    # Queue.get(timeout)-style call (e.g. multiprocessing's `res.get(0.02)`,
    # a module this compiler doesn't model so `res` falls back to opaque
    # int64_t). The unconditional MojoDict coercion below then cast the
    # float timeout to `char *` as if it were a string dict key --
    # `(char *)0.02` is not a valid C cast (float->pointer), a hard GIMPLE
    # "cannot convert to a pointer type" error, not just a wrong answer.
    # Exclude only this narrow, unambiguous shape; every other `.get()`
    # call keeps going through the dict-coercion path below unchanged.
    _get_float_timeout = (
        method == 'get' and len(node.args) == 1
        and isinstance(node.args[0], gimple_ctypes.FloatLiteral)
    )

    # ── A TAGGED word as a METHOD receiver ───────────────────────────────
    # The result of a function whose arms mix a float with a list/tuple/str/
    # None is carried as the erased `int64_t` word (`_tagged_word_vals`), so
    # its kind is a runtime fact. Dispatching on the static C type took the
    # integer fallbacks: `.append`/`.extend`/... cast the BOX to `MojoList *`
    # and wrote through it (SIGSEGV), and `.count`/`.index` cast it to
    # `char *` and read the box header as text (answered 0 / -1). This is the
    # same gap the subscript closed with `mojo_word_subscript` and `len` with
    # `mojo_len_word`; the member call gets the same runtime kind dispatch.
    # A list word goes to the existing list arm, a str word to the existing
    # str arm, and any other kind raises instead of reading the box as a
    # container (CPython raises AttributeError; this runtime has one raiser
    # for a bad receiver, and the text is exact about the fact).
    if gimple_ctypes.TypeLattice.is_int_word(ot) and gen._word_is_tagged(ov):
        _arm_r = _lmc_tagged_word_receiver(gen, node, method, ot, ov)
        if _arm_r is not None:
            return _arm_r

    # ── A coroutine-body container PARAMETER routes by its proven kind ───
    # A generator's list/dict/set parameter crosses the stack-switch ABI as
    # an int64_t word (the `_body` prologue's `__mojo_gen_arg` read), and a
    # LIST kind is deliberately not seeded into `_actual_types`
    # (emit_funcs.gen_func's note: forcing it broke enumerate). But the
    # proof exists: `_mark_coro_param_elem_kinds` recorded it and module_gen
    # folded it into `_param_container_types[this body]`. Without consulting
    # it, `.index`/`.count` fell into the name-guess's else arm below and
    # ran `mojo_word_cstr_value` + `mojo_str_find` on the list header bytes
    # (indexes 0/1 read back 2/7, measured). A one-hop local alias of the
    # parameter (`l = lst; l.index(x)`) resolves through the cached
    # bindings table to the same proof.
    _recv_node = node.func.obj
    _recv_is_env_member = (isinstance(_recv_node, gimple_ctypes.MemberExpr)
                           and isinstance(_recv_node.obj, gimple_ctypes.IdentExpr)
                           and _as_str(_recv_node.obj.name) == '_env')
    if gimple_ctypes.TypeLattice.is_int_word(ot) and not _get_float_timeout \
            and (isinstance(_recv_node, gimple_ctypes.IdentExpr)
                 or _recv_is_env_member):
        # The proof table is keyed by the OWNING body. A lifted nested def
        # inside a coro body (`__mgco_g_body_h`) reads its captures as
        # `_env.<name>` members and its own `_pct` entry is empty; the
        # enclosing body's entry (a name-prefix of the lifted name — the
        # same derivation `closure_lifted_name` builds) carries the proof.
        _pct_all = getattr(gen, '_param_container_types', None) or {}
        _pct_src = gen.current_func_name
        if _pct_src not in _pct_all:
            _best_prefix = ''
            for _pct_key in _pct_all:
                _ks = _as_str(_pct_key)
                if _ks and _ks in _as_str(gen.current_func_name) \
                        and len(_ks) > len(_best_prefix):
                    _best_prefix = _ks
            if _best_prefix:
                _pct_src = _best_prefix
        _pct_fn = _pct_all.get(_pct_src, {}) or {}
        _pct_t = None
        if _recv_is_env_member:
            _recv_name = _as_str(_recv_node.member)
        else:
            _recv_name = _as_str(_recv_node.name)
        _seen_names = set()
        while _recv_name and _recv_name not in _seen_names:
            _seen_names.add(_recv_name)
            _hit = None
            for _pct_key in _pct_fn:
                if _as_str(_pct_key) == _recv_name:
                    _hit = _as_str(_pct_fn[_pct_key])
                    break
            if (gimple_ctypes.TypeLattice.is_set(_hit) or gimple_ctypes.TypeLattice.is_dict(_hit) or gimple_ctypes.TypeLattice.is_list(_hit)):
                _pct_t = _hit
                break
            if _recv_is_env_member:
                break
            _rbinds = ginf._local_bindings(gen, _recv_name)
            if len(_rbinds) != 1 or not isinstance(_rbinds[0], gimple_ctypes.IdentExpr):
                break
            _recv_name = _as_str(_rbinds[0].name)
        if _pct_t is not None:
            ov = gen._coerce_to_type('int64_t', _pct_t, ov)
            ot = _pct_t
            # Carry the parameter's proven ELEMENT type onto the coerced
            # temp: `_lower_list_method`'s needle-domain selection reads
            # `_elem_types[ov]`, and the temp is a fresh name the contract
            # seeding never saw. A capture's element type lives in the
            # OUTER body's `_param_elem_types` entry, not this function's
            # `_elem_types` seeding.
            if gimple_ctypes.TypeLattice.is_list(_pct_t):
                if _recv_name in gen._elem_types:
                    gen._elem_types[ov] = gen._elem_types[_recv_name]
                else:
                    _pe_src = (getattr(gen, '_param_elem_types', None) or {}).get(
                        _pct_src, {}) or {}
                    for _pe_key in _pe_src:
                        if _as_str(_pe_key) == _recv_name:
                            _pe_v = _pe_src[_pe_key]
                            _pe_e = _as_str(_pe_v[0]) if _pe_v else ''
                            if _pe_e:
                                gen._elem_types[ov] = _pe_e
                            break

    # ── Opaque int → coerce to appropriate container type FIRST ──────────
    # Must happen before container-type checks so the casted type is seen below.
    if gimple_ctypes.TypeLattice.is_int_word(ot) and not _get_float_timeout and method in (
        'remove', 'clear',
    ):
        return _lmc_word_remove_clear(gen, node, method, ot, ov)

    # `.update()` on a boxed/opaque receiver is genuinely ambiguous by
    # method name alone: it's real on BOTH dict and set (unlike
    # 'keys'/'values'/'items'/'get', which only exist on dict among this
    # runtime's builtin containers). The old code here unconditionally
    # guessed MojoDict* — correct for `d.update(...)` but silently wrong
    # for `s.update(...)` on a set whose static type never resolved (e.g.
    # a `gen`/`self`-typed struct field the self-hosting param-typing
    # pass didn't reach): the set was force-cast to MojoDict* and its
    # `update(<iterable-of-scalars>)` argument, correctly materialized as
    # a MojoList* for a real set, got coerced against `MojoDict *` —
    # DESIGN.html R2's chokepoint refusal ("incompatible container
    # kinds"). Runtime-dispatch via the kind registries instead, exactly
    # like the 'clear'/'remove' ambiguity fix above (DESIGN.html R5). See
    # commit e8a7135b8 Finding 4.
    if gimple_ctypes.TypeLattice.is_int_word(ot) and not _get_float_timeout and method == 'update' and node.args:
        return _lmc_word_update(gen, node, ot, ov)

    # `.pop()` on an untyped word: dict or list at run time (see
    # `_lmc_word_pop`); the guess block below would coerce it to `char *`.
    if gimple_ctypes.TypeLattice.is_int_word(ot) and not _get_float_timeout and method == 'pop':
        return _lmc_word_pop(gen, node, ot, ov)

    if gimple_ctypes.TypeLattice.is_int_word(ot) and not _get_float_timeout and method in _WORD_CONTAINER_GUESS_METHODS:
        ip = gen._new_temp('int64_t')
        ov_local = gen._ensure_local(ot, ov)
        if gimple_ctypes.TypeLattice.is_word(ot):
            gen._copy(ip, f"{ov_local}")  # same type, no cast
        else:
            gen._cast_into(ip, 'int64_t', ov_local)
        # `setdefault` exists on dict alone. Through the generic boxed-receiver
        # stub it answered the RECEIVER itself, so `seen[g].setdefault(p,
        # set()).add(k)` (coro's call-site scan) added a "set" element into
        # the DICT and the stage2 binary corrupted its own heap.
        if method in ('keys', 'values', 'items', 'get', 'setdefault'):
            dp = gen._coerce_to_type('int64_t', 'MojoDict *', ip)
            if ov in gen._dict_val_types:
                gen._dict_val_types[dp] = gen._dict_val_types[ov]
            ot, ov = 'MojoDict *', dp
        elif method in ('append', 'extend', 'sort', 'reverse'):
            lp = gen._coerce_to_type('int64_t', 'MojoList *', ip)
            if ov in gen._struct_field_owners:
                gen._struct_field_owners[lp] = list(gen._struct_field_owners[ov])
            ot, ov = 'MojoList *', lp
        elif method in ('add', 'discard'):
            sp = gen._coerce_to_type('int64_t', 'MojoSet *', ip)
            ot, ov = 'MojoSet *', sp
        else:
            cp = gen._call_expr('char *', 'mojo_word_cstr_value',
                                [('int64_t', ip)])
            ot, ov = 'char *', cp

    # ── Container / pointer / scalar dispatch ────────────────────────────
    if gimple_ctypes.TypeLattice.is_dict(ot):
        _res = gen._lower_dict_method(ov, method, node.args, node.kwargs)
        _free_fresh_read_receiver(gen, node, ov, method, is_dict=True)
        return _res
    if (_recv_is_env_member or isinstance(_recv_node, gimple_ctypes.IdentExpr)) \
            and gimple_ctypes.TypeLattice.is_list(ot) \
            and ov not in gen._elem_types:
        # A captured LOCAL list (its env field is already `MojoList *`, so
        # the proven-kind routing above never ran): seed the receiver
        # temp's element type from the enclosing body's folded locals, so
        # the needle-domain selection in `_lower_list_method` can see it.
        # The receiver arrives as a plain identifier (the `_env` rewrite
        # happens at read lowering, not in the AST), so resolve one alias
        # hop through the bindings table like the routing block does. The
        # owning body is found by name containment: `current_func_name`
        # carries a module qualifier the fold keys lack.
        _pct_all2 = getattr(gen, '_param_elem_types', None) or {}
        _src2 = gen.current_func_name
        if _src2 not in _pct_all2:
            _best2 = ''
            for _pk2 in _pct_all2:
                _ks2 = _as_str(_pk2)
                if _ks2 and _ks2 in _as_str(gen.current_func_name) \
                        and len(_ks2) > len(_best2):
                    _best2 = _ks2
            if _best2:
                _src2 = _best2
        _pe_fn = _pct_all2.get(_src2, {}) or {}
        _mem2 = _as_str(_recv_node.member) if _recv_is_env_member \
            else _as_str(_recv_node.name)
        _seen2 = set()
        while _mem2 and _mem2 not in _seen2 and _mem2 not in _pe_fn:
            _seen2.add(_mem2)
            if _recv_is_env_member:
                break
            _rb2 = ginf._local_bindings(gen, _mem2)
            if len(_rb2) != 1 or not isinstance(_rb2[0], gimple_ctypes.IdentExpr):
                break
            _mem2 = _as_str(_rb2[0].name)
        for _pe_key2 in _pe_fn:
            if _as_str(_pe_key2) == _mem2:
                _pe_v2 = _pe_fn[_pe_key2]
                _pe_e2 = _as_str(_pe_v2[0]) if _pe_v2 else ''
                if _pe_e2:
                    gen._elem_types[ov] = _pe_e2
                break
    if gimple_ctypes.TypeLattice.is_list(ot):
        _res = gen._lower_list_method(ov, method, node.args, node.kwargs,
                                      recv_global=_module_global_list_receiver(gen, node.func.obj))
        _free_fresh_read_receiver(gen, node, ov, method, is_dict=False)
        return _res
    if gimple_ctypes.TypeLattice.is_set(ot):
        return gen._lower_set_method(ov, method, node.args)
    if gimple_ctypes.TypeLattice.is_bytes(ot):
        return gen._lower_bytes_method(ov, method, node.args, node.kwargs)
    if gimple_ctypes.TypeLattice.is_memoryview(ot):
        return gen._lower_memoryview_method(ov, method, node.args, node.kwargs)
    # PART 6 (2026-10-23, family D piece 2): `.value()` on a NON-STRUCT
    # pointer receiver is the IDENTITY — the pointer payload itself.
    # Measured on test_utils' Observable copy ctor (`self._copies.value()[]
    # += 1` where `_copies` is the in-TU `int64_t *` field — an
    # Optional[Pointer[Int, origin]] unwrapped to a native pointer, None=
    # NULL already the distinguishable word, no tag sideband): real Mojo's
    # `Optional[Pointer[T]].value()` yields the POINTER, not a dereference
    # of it, and the `[] += 1` that follows is the raw-pointer subscript
    # (`*(_mojo_at_int64_t(p, 0)) = ...`, both directions natively
    # supported). The old path fell to the generic fallback, which
    # auto-stubbed the call as `int64_t_value(ptr)` — a declared-never-
    # defined extern — and the `[]` subscript of the stub's int64_t result
    # then routed to the LIST path (mojo_list_get_int on a garbage handle):
    # the zeroed-count red signature of the copies tests. Struct pointer
    # receivers are excluded: they have a real method dispatch above, and
    # this branch must not steal a user struct's own `value` method.
    if (gimple_ctypes.TypeLattice.ends_in_star(ot) and ot not in gen._RUNTIME_PTRS
            and method == 'value'
            and len(node.args or []) == 0
            and not (getattr(node, 'kwargs', None) or [])
            and gimple_exprtypes._struct_name_of(ot) not in (gen.struct_field_types or {})):
        t = gen._new_temp(ot)
        gen._copy(f"{t}", f"{ov}")
        return ot, t
    _RAW_PTR_METHODS = frozenset({
        'load', 'store', 'offset', 'free', 'bitcast', 'address_of',
        'destroy_pointee', 'take_pointee', 'initialize_pointee',
        'init_pointee_copy', 'init_pointee_move', 'init_pointee_explicit_copy',
        'strided_load', 'gather', 'strided_store', 'scatter',
        'unsafe_mut_cast', 'unsafe_origin_cast', 'unsafe_ptr_cast',
        'origin_cast', 'mut_cast', 'decay', 'as_noalias_ptr',
        'as_unsafe_any_origin', 'as_imm', 'as_mut',
        'unsafe_offset', 'unsafe_take_pointee', 'unsafe_write',
        'unsafe_write_move_from', 'swap_pointees',
    })
    if (gimple_ctypes.TypeLattice.ends_in_star(ot) and ot not in gen._RUNTIME_PTRS
            and (ot[:-2] not in getattr(gen, '_structs_with_unresolved_base', ())
                 # Mojo's pointer spellings are never an inherited Python
                 # method (a `.mojo` struct's trait list reads as unmodeled
                 # bases: `LinkedList.Node`).
                 or method.startswith(('unsafe_', 'init_pointee_')))
            and method in _RAW_PTR_METHODS):
        # NOTE the unresolved-base exclusion: a USER-STRUCT instance
        # whose class extends an external/unmodeled base (`class
        # DBUnpickler(pickle.Unpickler)` — Doc/includes/dbpickle.py)
        # calling an INHERITED method spelled like a raw-pointer
        # protocol method (`unpickler.load()`) must go to struct-method
        # dispatch (which auto-stubs the never-defined inherited symbol
        # honestly), NOT here — treating the struct pointer as an
        # UnsafePointer emitted `_t = *recv;` (a whole-struct BY-VALUE
        # copy) cast to whatever the surrounding context expected,
        # GCC: "cannot convert to a pointer type". A genuine Mojo
        # `UnsafePointer[T]` receiver keeps raw-pointer semantics: T
        # itself has no unresolvable base-class inheritance.
        #
        # NOTE the user-method exclusion, which is the same bug one step
        # narrower: a user struct that DEFINES a method spelled like a
        # raw-pointer protocol method must dispatch to its OWN method, not
        # to `*{recv}`. `class _LazyImportTarget: ... def load(self):`
        # (myinterpreter.py, PEP 810 lazy imports) compiled
        # `module = self.load()` to `_t = *self; module = _t;` — the call
        # dropped, the whole struct copied by value — so the self-host
        # closure's `_LazyImportTarget_load` returned a struct where gcc
        # wanted a word ("aggregate value used where an integer was
        # expected", "non-register as LHS of unary operation"), and
        # `_LazyImportType.resolve`'s `self._target.load()` became a
        # `*self->_target` deref. The `value` branch above already excludes
        # every known struct; the discriminator here is narrower on purpose:
        # only a struct that actually DEFINES the name, because a genuine
        # `UnsafePointer[T]` receiver has no `load` in `_struct_method_names`
        # and must keep its raw-pointer meaning.
        _recv_struct = gimple_exprtypes._struct_name_of(ot)
        if not (_recv_struct in (gen.struct_field_types or {})
                and method in gen._struct_method_names.get(_recv_struct, ())):
            return gen._lower_pointer_method(ov, ot, method, node.args)
    if gimple_ctypes.TypeLattice.is_voidp(ot):
        return gen._lower_file_method(ov, method, node.args)

    # A raw single 'char' (this codegen's string-indexing/for-loop-over-
    # a-string result — see _gen_for_cstr/_lower_slice's `char` return
    # for `s[i]`) calling a str method (`c.isalnum()`, `c.isdigit()`,
    # ...): box it to a real 1-char string first and reuse the char*
    # method dispatch below rather than duplicating it. Without this,
    # `ot == 'char'` fell through every dispatch branch to the generic
    # struct-method fallback, which had no notion of a "char" struct
    # and mangled the call into a bogus, never-defined extern symbol
    # (e.g. `char_mojo_isalnum`) — an undefined-symbol LINK failure,
    # not a silent wrong answer. Only reachable at all once
    # _gen_for_cstr existed to compile `for c in some_str:` in the
    # first place — found via gimple_codegen.py's OWN `_lower_external_
    # call`, whose `cname = ''.join(... for c in cname)` self-hosts as
    # exactly this shape.
    if gimple_ctypes.TypeLattice.is_char(ot):
        ov = gen._call_expr('char *', 'mojo_char_to_str', [('char', ov)])
        ot = 'char *'

    # char* string method calls
    if gimple_ctypes.TypeLattice.is_cstr(ot):
        _sres = gen._lower_str_method(ov, method, node.args, node.kwargs)
        # `s.lower().lstrip()`: these methods always return a COPY, so a
        # temporary receiver (a `+`, or a call known to return a fresh string)
        # is dead once the call has read it. Only methods whose lowering
        # provably copies qualify (upper/lower/strip/lstrip/rstrip, and replace
        # with its two arguments); anything that might hand the receiver back
        # (join's no-iterable path, identity accessors) must not free it.
        if ((method in ('upper', 'lower', 'strip', 'lstrip', 'rstrip')
             or (method == 'replace' and len(node.args) >= 2))
                and isinstance(node.func, gimple_ctypes.MemberExpr)
                and gen._is_fresh_operand(node.func.obj, ov)):
            gen._emit_call('void', '', 'free', [('char *', ov)])
            gen._fresh_vals.discard(ov)
        return _sres

    # `obj.f(args)` where `obj` is an untyped box and `f` is a FIELD holding a
    # callable (`rule.build(bindings)` over `self.build = build`), not a
    # method: read the field and call through it, whatever it holds (a plain
    # function pointer, a bound method, a variadic). The scalar-receiver
    # stub below answered the RECEIVER instead -- the self-hosted compiler's
    # `ast_rewriter.try_rewrite` then spliced a RewriteRule into the AST in
    # place of every rewrite it had just matched. Python sources only: a
    # Mojo `Int`'s methods are real scalar methods, and a field-name
    # coincidence there must not redirect them.
    if (gimple_ctypes.TypeLattice.is_int_word(ot) and len(node.args) <= 8
            and _as_str(getattr(gen, '_current_filename', '') or '').endswith('.py')
            and _is_callable_field_name(gen, method)):
        return _lmc_dyn_object_call(gen, node, method, gen._to_int64(ot, ov))

    # A str-only method on a word of unknown kind (a key from the dict arm
    # of an untyped `for`, an untyped attribute read): the word is a string,
    # so ask the runtime for the `char *` view and take the string dispatch.
    # The scalar-receiver stub below answered the receiver instead.
    if (gimple_ctypes.TypeLattice.is_int_word(ot) and gimple_ctypes.is_string_only_method(method)
            and isinstance(node.func, gimple_ctypes.MemberExpr)
            and gen._is_dyn_word(node.func.obj, ov)):
        # ...but a word may also be an INSTANCE of a compiled class that
        # defines the same name: a heterogeneous list's element calling
        # `.title()` (classes/20) is a `Manager`, and the str table's
        # `mojo_str_title` read the object as a C string. The runtime's own
        # registry decides which of the two the word is; both arms produce a
        # WORD, so the merge is one int64_t (the object arm's answer carries
        # the runtime kind a str result needs for print) — zero-argument
        # calls only, because the two lowerings would otherwise evaluate the
        # arguments twice.
        if not node.args and not node.kwargs and not gen._locally_binds_name(method):
            _dw_res = gen._new_temp('int64_t')
            _dw_isobj = gen._call_expr('int', 'mojo_is_struct_instance',
                                       [('int64_t', gen._to_int64(ot, ov))])
            _bb_obj = gen._new_bb()
            _bb_str = gen._new_bb()
            _bb_join = gen._new_bb()
            gen._cond_goto(_dw_isobj, _bb_obj, _bb_str)
            gen._emit_label(_bb_obj)
            _dw_obj = gen._to_int64(ot, ov)
            _dw_vp = gen._cast('void *', _dw_obj)
            _dw_fn = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                                    [('void *', _dw_vp), ('char *', f'"{method}"')])
            _dw_fp = gen._cast('void *', _dw_fn)
            _dw_call = gen._call_expr('int64_t', 'mojo_maybe_bound_call_0',
                                      [('void *', _dw_fp)])
            gen._copy(_dw_res, _dw_call)
            gen._goto(_bb_join)
            gen._emit_label(_bb_str)
            _sw = gen._call_expr('char *', 'mojo_cstr_or_int_str',
                                 [('int64_t', gen._to_int64(ot, ov))])
            _str_r = gen._lower_str_method(_sw, method, node.args, node.kwargs)
            _str64 = gen._coerce_to_type(_str_r[0], 'int64_t', _str_r[1])
            gen._copy(_dw_res, _str64)
            gen._emit_label(_bb_join)
            gen._word_mark_dyn(_dw_res)
            return 'int64_t', _dw_res
        _sw = gen._call_expr('char *', 'mojo_cstr_or_int_str',
                             [('int64_t', gen._to_int64(ot, ov))])
        return gen._lower_str_method(_sw, method, node.args, node.kwargs)

    # File handle operations (int64_t handles from mojo_open_file)
    if gimple_ctypes.TypeLattice.is_int_word(ot):
        _arm_r = _lmc_logging_method(gen, node, method, ot, ov)
        if _arm_r is not None:
            return _arm_r
        _arm_r = _lmc_file_handle(gen, node, method, ot, ov)
        if _arm_r is not None:
            return _arm_r

    # Methods on any scalar numeric type (int32_t, uint8_t, etc.) —
    # lower comparison/arithmetic methods to direct C expressions.
    # The narrow float scalars (`__fp16`, `__bf16`) are the erased C types of
    # `SIMD[float16, N]` / `SIMD[bfloat16, N]`: a receiver of either is a scalar,
    # not a struct. Left out, the call fell through to the struct-method path,
    # which named a `__bf16` struct that does not exist (a weak "unavailable in
    # compiled mode" stub at run time).
    _ALL_SCALARS = frozenset({
        'int', 'int64_t', 'int32_t', 'int16_t', 'int8_t',
        'unsigned int', 'uint64_t', 'uint32_t', 'uint16_t', 'uint8_t',
        '_Bool', 'double', 'float', '__fp16', '__bf16',
    })
    if ot in _ALL_SCALARS:
        # A Pointer[...] receiver is erased to one word: give its methods the
        # element size the word cannot carry before the scalar stub answers
        # the receiver itself (see `_lmc_pointer_word`).
        _pw = _lmc_pointer_word(gen, node, func, method, ot, ov)
        if _pw is not None:
            return _pw
        return _lmc_scalar_receiver(gen, node, func, method, ot, ov)

    # Stub string-type methods when called on wrong receiver types
    if method == 'isdigit':
        return gen._stub_result('int', '0', f'{ot}.isdigit() stubbed')
    if method == 'endswith' and not (gimple_ctypes.TypeLattice.is_voidp(ot) or gimple_ctypes.TypeLattice.is_cstr(ot)) and (not gimple_ctypes.TypeLattice.ends_in_star(ot) or (gimple_ctypes.TypeLattice.is_set(ot) or gimple_ctypes.TypeLattice.is_dict(ot) or gimple_ctypes.TypeLattice.is_list(ot))):
        return gen._stub_result('int', '0', f'{ot}.endswith() stubbed')
    if method in ('strip', 'lstrip', 'rstrip') and not (gimple_ctypes.TypeLattice.is_voidp(ot) or gimple_ctypes.TypeLattice.is_cstr(ot)) and not ot.startswith('Mojo'):
        # strip/lstrip/rstrip on non-string: these already have TODO stubs,
        # but catch cases where they'd generate an invalid method name
        if gimple_ctypes.TypeLattice.is_number_scalar(ot):
            return gen._stub_result('char *', gen._intern_string(''), f'{ot}.{method}() stubbed')
    if method == 'get' and gimple_ctypes.TypeLattice.is_number_scalar(ot):
        for a in node.args: gen.lower_expr(a)
        return gen._stub_result('int64_t', '(int64_t)0', f'{ot}.get() stubbed')
    if method in ('strip', 'lstrip', 'rstrip') and (gimple_ctypes.TypeLattice.is_set(ot) or gimple_ctypes.TypeLattice.is_dict(ot) or gimple_ctypes.TypeLattice.is_list(ot)):
        for a in node.args: gen.lower_expr(a)
        return gen._stub_result('int', '0', f'{ot}.{method}() stubbed')
    # Stub string methods called on Mojo container types (would generate invalid struct method)
    if method in ('replace', 'find', 'lower', 'upper', 'join', 'split', 'format',
                  'startswith', 'encode', 'decode') and (gimple_ctypes.TypeLattice.is_set(ot) or gimple_ctypes.TypeLattice.is_dict(ot) or gimple_ctypes.TypeLattice.is_list(ot)):
        for a in node.args: gen.lower_expr(a)
        return gen._stub_result('char *', gen._intern_string(''), f'{ot}.{method}() stubbed')

    # MojoSet.copy() → mojo_set_copy()
    if method == 'copy' and gimple_ctypes.TypeLattice.is_set(ot):
        t = gen._call_expr('MojoSet *', 'mojo_set_copy', [('MojoSet *', ov)])
        return 'MojoSet *', t

    # .values()/.items() called on wrong receiver: unbox int64_t to MojoDict * first
    # NOT routed through the R2 chokepoint (DESIGN.html R3 exception): `ot`
    # can genuinely be 'MojoList *' here — this is a DELIBERATE reinterpret
    # of a value whose static type was wrongly inferred as a list, and it's
    # the whole point of this branch. gen._coerce_to_type('MojoList *',
    # 'MojoDict *', ...) would hard-raise (both are container-kind types),
    # breaking this recovery path for currently-working code.
    if method in ('values', 'items') and (gimple_ctypes.TypeLattice.is_list(ot) or gimple_ctypes.TypeLattice.is_int_word(ot)):
        vp = gen._new_temp('void *'); gen._cast_into(vp, 'void *', f"{ov}")
        dp = gen._new_temp('MojoDict *'); gen._cast_into(dp, 'MojoDict *', vp)
        rt = 'MojoList *'
        t = gen._new_temp(rt)
        fn = 'mojo_dict_values' if method == 'values' else 'mojo_dict_items'
        gen._emit_call(rt, t, fn, [('MojoDict *', dp)])
        return rt, t

    # Method calls on boxed int64_t values (dict/list elements stored as pointers-as-int64_t)
    # Unbox to the actual struct type and call the real method.
    if gimple_ctypes.TypeLattice.is_int_word(ot) and method in ('emit_typedef', 'emit_table_init', 'emit_dispatch_call'):
        for a in node.args: gen.lower_expr(a)
        vp = gen._new_temp('void *'); gen._cast_into(vp, 'void *', f"{ov}")
        dt = gen._new_temp('DispatchTable *'); gen._cast_into(dt, 'DispatchTable *', vp)
        ret = 'char *'
        t = gen._call_expr(ret, f'DispatchTable_{method}', [('DispatchTable *', dt)])
        return ret, t

    # Boxed int64_t value that actually holds a struct pointer with a known method.
    # Common when accessing methods on list elements (e.g. errors[0].kind_name())
    # where the element type is known from _field_elem_types.
    if gimple_ctypes.TypeLattice.is_int_word(ot) and ov in gen._actual_types:
        _actual_ptr_type = gen._actual_types[ov]
        _sn_method = gimple_exprtypes._struct_name_of(_actual_ptr_type)
        _sig_key = f'{_sn_method}_{method}'
        if _sn_method and _sig_key in gen.func_return_types:
            _obj = gen._cast(_actual_ptr_type, f"{ov}")
            arg_pairs = [(_actual_ptr_type, _obj)]
            for a in node.args:
                arg_pairs.append(gen.lower_expr(a))
            t = gen._call_expr(gen.func_return_types[_sig_key], _sig_key, arg_pairs)
            return gen.func_return_types[_sig_key], t

    # Opaque Python object (int-typed): use mojo_obj_call1 for generic method dispatch
    if gimple_ctypes.TypeLattice.is_int_word(ot) and not (isinstance(func.obj, gimple_ctypes.IdentExpr)
                                           and func.obj.name in gen.struct_field_types):
        method_slit = gen._intern_string(gimple_ctypes._c_escape(method))
        method_key = gen._new_val('char *', f"{method_slit}")
        obj64 = gen._to_int64(ot, ov)
        # Lower the first argument (if any), or pass 0
        if node.args:
            arg_type, arg_val = gen.lower_expr(node.args[0])
            arg64 = gen._new_temp('int64_t')
            gen._safe_coerce_emit(arg_type, 'int64_t', arg_val, arg64)
        else:
            arg64 = gen._new_val('int64_t', "(int64_t)0")
        t = gen._call_expr('int64_t', 'mojo_obj_call1',
                        [('int64_t', obj64), ('char *', method_key), ('int64_t', arg64)])
        # Lower remaining args (for side effects) even though we can't pass them
        for extra_arg in node.args[1:]:
            gen.lower_expr(extra_arg)
        return 'int64_t', t

    # Unknown struct pointer with container method: use runtime dispatch
    # instead of generating StructName_method(...) that doesn't exist.
    # This handles e.g. a param reassigned `args = []` where var_types
    # still shows the original type but the actual value is a MojoList*.
    # NOT `... if ot.endswith(' *') else None`: that ternary's result type
    # is join(str, None) — which the self-hosted backend lowers as int64_t,
    # boxing the `char *` struct name so `f'{_sn}_{method}'` stringifies a
    # pointer decimal and the `in func_return_types` check below always
    # misses (a real compiled-path miscompile: `c.get()` on a genuine
    # user-struct instance fell through to `mojo_obj_call1` dynamic
    # dispatch instead of the real `Counter_get`).
    _sn = ''
    if gimple_ctypes.TypeLattice.ends_in_star(ot):
        _sn = gimple_exprtypes._struct_name_of(ot)
    if _sn == 'MojoList':
        _res = gen._lower_list_method(ov, method, node.args, node.kwargs,
                                      recv_global=_module_global_list_receiver(gen, node.func.obj))
        _free_fresh_read_receiver(gen, node, ov, method, is_dict=False)
        return _res
    if _sn == 'MojoDict':
        _res = gen._lower_dict_method(ov, method, node.args, node.kwargs)
        _free_fresh_read_receiver(gen, node, ov, method, is_dict=True)
        return _res
    if _sn == 'MojoSet':
        return gen._lower_set_method(ov, method, node.args)
    if _sn == 'MojoStr':
        return gen._lower_str_method(ov, method, node.args, node.kwargs)
    if _sn == 'MojoBytes':
        return gen._lower_bytes_method(ov, method, node.args, node.kwargs)
    if (len(_sn) > 0
            and (_sn not in gen.struct_field_types
                 or f'{_sn}_{method}' not in gen.func_return_types)
            and method in ('append', 'extend', 'sort', 'reverse', 'clear',
                           'keys', 'values', 'items', 'get', 'update', 'pop',
                           'add', 'discard', 'remove',
                           'startswith', 'endswith', 'strip', 'lstrip', 'rstrip',
                           'split', 'join', 'replace', 'find', 'lower', 'upper',
                           'format', 'encode')):
        obj64 = gen._to_int64(ot, ov)
        method_slit = gen._intern_string(gimple_ctypes._c_escape(method))
        method_key = gen._new_val('char *', f"{method_slit}")
        if node.args:
            arg_type, arg_val = gen.lower_expr(node.args[0])
            arg64 = gen._new_temp('int64_t')
            gen._safe_coerce_emit(arg_type, 'int64_t', arg_val, arg64)
        else:
            arg64 = gen._new_val('int64_t', "(int64_t)0")
        t = gen._call_expr('int64_t', 'mojo_obj_call1',
                        [('int64_t', obj64), ('char *', method_key), ('int64_t', arg64)])
        for extra_arg in node.args[1:]:
            gen.lower_expr(extra_arg)
        return 'int64_t', t

    # A call through a struct FIELD that holds a callable value
    # (`Wrapper.__call__`'s `self.func(*args)`,
    # `Stopwatch.__exit__`'s `stopwatch.get_time()` — the field assigned
    # in `__init__` from a constructor argument, e.g.
    # `self.func = func`). The old fallthrough below resolved ANY
    # member call on a struct-typed receiver as a same-named STRUCT
    # METHOD, emitting a call to a phantom `<Struct>_<field>` C symbol
    # nothing ever defines — it compiled against a bare variadic
    # declaration and then failed at LINK ("symbol(s) not found") for
    # every such site. When the name IS a declared field of the
    # receiver's struct and is NOT also a real compiled method, load
    # the field's VALUE and dispatch through the existing
    # mojo_fnptr_call_N indirect-call helpers instead
    # (_lower_fnptr_call_value).
    _recv_struct = gimple_exprtypes._struct_name_of(ot) if gimple_ctypes.TypeLattice.ends_in_star(ot) else None
    # `.value()` / `.unsafe_value()` on a STRUCT-POINTER receiver whose struct
    # has no such METHOD is the unwrap of an `Optional[Pointer[S, o]]` that
    # the elaborator typed as the bare `S *` (NULL = None, see
    # `elab_intu._erased_pointee_struct`): the identity, exactly the
    # non-struct-pointer branch above. It must come BEFORE the callable-field
    # rule below, which would otherwise read a same-named FIELD
    # (`LinkedList.Node.value: T`) and call it through `mojo_fnptr_call_0`
    # (`self.curr.value()[].next()` in `_LinkedListIter.__next__`).
    # `[unsafe_]take_pointee()` of such a pointer is the same word: a struct
    # value is already carried as its `S *`, so the "move out" is the pointer
    # (`var node = nn.unsafe_take_pointee()` in `LinkedList.pop`).
    #
    # EXCEPT `unsafe_take_pointee`, which must COPY (see the arm below):
    # take is a move OUT of the pointee -- the canonical use frees the
    # pointee's storage right after (`var node = nn.unsafe_take_pointee()`
    # ... `dealloc(nn)` ... `return node^._into_value()` in LinkedList.pop/
    # maybe_pop), so handing back the pointee's own address made the return
    # read freed memory (measured: `maybe_pop` on Float64(2.5) returned the
    # double whose bits are 1024 -- the freed chunk's first word).
    if (_recv_struct is not None and _recv_struct in gen.struct_field_types
            and method in ('value', 'unsafe_value', 'take_pointee',
                           'unsafe_take_pointee')
            and not node.args and not (getattr(node, 'kwargs', None) or [])
            and f'{_recv_struct}_{method}' not in gen.func_return_types
            # A struct reflected from a module dylib has its methods under the
            # MODULE-QUALIFIED symbol (`rs_cnt_Counter_value`), which the bare
            # key above never names, so its own `value()` was read as the
            # pointer-wrapper accessor and answered the receiver's address.
            and gen._struct_method_csym(_recv_struct, method, '') not in gen.func_return_types
            and method not in gen._struct_method_names.get(_recv_struct, ())
            and _gmm_sms_key(_recv_struct, method) not in getattr(gen, '_struct_method_signatures', {})):
        if method == 'unsafe_take_pointee':
            _src = gen._ensure_local(ot, ov)
            _sz = gen._new_temp('int64_t')
            _vp = gen._new_temp('void *')
            # `sizeof(S)` is not a valid GIMPLE operand ("expected
            # expression before 'sizeof'"): reach the size through the
            # non-GIMPLE accessor `_alloc_<S>` itself uses.
            gen._rt_into(_sz, f"{gen._c_sizeof_helper(_recv_struct)}", [])
            gen._rt_into(_vp, 'malloc', [_sz])
            t = gen._new_temp(ot)
            build.assign(gen, f'{t}', f'({_recv_struct} *) {_vp}')
            gen._rt_void('memcpy', [f'{t}', f'{_src}', _sz])
            return ot, t
        t = gen._new_temp(ot)
        gen._copy(f"{t}", f"{ov}")
        return ot, t
    # A method defined only on a SUBCLASS of the receiver's static type
    # (`_ActionsContainer.add_argument` calling
    # `self._get_validation_formatter()`, defined on `ArgumentParser`):
    # no MRO walk from the receiver's struct can name it (the defining
    # struct is BELOW), and the callable-field rule below read a phantom
    # presence-checked field minted for the name, raising AttributeError
    # on the never-set slot — after `hasattr(self, ...)` (which dispatch-
    # probes at run time) had just answered True. Dispatch on the
    # runtime tag instead: the dispatch table answers the subclass's own
    # bound method for the actual instance. Gated on a descendant really
    # defining the name (an unrelated struct's same-named method must not
    # hijack a genuine callable-field call), and on no MRO definition
    # (an inherited method keeps its static binding above).
    if (_recv_struct is not None and _recv_struct in gen.struct_field_types
            and not node.kwargs
            and not _lmc_struct_defines_method(gen, _recv_struct, method)
            and not _lmc_defining_struct(gen, _recv_struct, method)):
        _sub_def = False
        _bases_s = getattr(gen, '_struct_bases', None) or {}
        for _sn_s in list(getattr(gen, '_struct_method_names', {}) or {}):
            if _as_str(_sn_s) == _as_str(_recv_struct):
                continue
            if method not in _as_set(gen._struct_method_names.get(_sn_s) or ()):
                continue
            _seen_s = {_as_str(_sn_s)}
            _stack_s = [_as_str(_b) for _b in (_bases_s.get(_as_str(_sn_s)) or ())]
            while _stack_s:
                _cur_s = _stack_s.pop()
                if _cur_s in _seen_s:
                    continue
                _seen_s.add(_cur_s)
                if _cur_s == _as_str(_recv_struct):
                    _sub_def = True
                    break
                for _b_s in (_bases_s.get(_cur_s) or ()):
                    _stack_s.append(_as_str(_b_s))
            if _sub_def:
                break
        if _sub_def:
            return _lmc_dyn_object_call(
                gen, node, method, gen._to_int64(ot, ov))
    # A nested class of the receiver's struct called through `self`
    # (`self._Section(self, None)` in HelpFormatter.__init__): the class
    # value is its type tag, and the tag-construct arm in the fnptr-call
    # helpers allocates + binds `__init__` by name. Without this arm the
    # callable-field rule below read the phantom minted field instead.
    if (_recv_struct is not None
            and (getattr(gen, '_nested_struct_parent', None) or {}).get(method) == _recv_struct):
        # Seed the alloc-by-tag registration: construction through the
        # tag word needs `_alloc_<Nested>` registered, and in program
        # mode that set is seeded only by direct constructions — this
        # call IS the construction site (library units register every
        # struct regardless).
        gen._struct_allocs_needed.add(_as_str(method))
        _tag_t = gen._new_temp('int64_t')
        build.assign(gen, f'{_tag_t}',
                     f"(int64_t){gimple_exprtypes._struct_type_id(_as_str(method))}LL",
                     f'  /* nested class {_recv_struct}.{method} as value */')
        return gen._lower_fnptr_call_value('int64_t', _tag_t, node, 'int64_t')
    if (_recv_struct is not None and _recv_struct in gen.struct_field_types
            and method in gen.struct_field_types[_recv_struct]
            and f'{_recv_struct}_{method}' not in gen.func_return_types
            and _gmm_sms_key(_recv_struct, method) not in getattr(gen, '_struct_method_signatures', {})):
        _has_spread = any(isinstance(a, gimple_ctypes.UnaryOp) and a.op in ('*', '**')
                          for a in node.args)
        fp_type, fp_val = gen.lower_expr(node.func)
        if _has_spread:
            # Dynamic arity: `mojo_dyn_call` takes the pair (args, kwargs).
            return ggc._lower_fnptr_spread_call(gen, fp_type, fp_val, node, 'int64_t')
        return gen._lower_fnptr_call_value(fp_type, fp_val, node, 'int64_t')

    # Struct method call: obj.method(args) → StructName_method(self, args)
    return gen._lower_struct_method_call(ov, ot, method, node)


def _dict_key_probe(gen, key_type: str, key_val: str,
                    key_node=None) -> tuple[str, str, bool]:
    """Normalise a dict KEY operand to the domain it is probed in, as
    `(ctype, cvalue, is_bytes)`.

    A `bytes` key lives in its own key domain in the runtime (see
    _DictSlot.keykind) precisely so that `d[b'x']` and `d['x']` stay the two
    distinct entries Python says they are. Every read path therefore has to
    ask which domain it is in BEFORE choosing a runtime helper, and this is
    that one question: the old code had each of get/pop/setdefault answer
    it separately, and only setdefault remembered — the other two ran
    `_char_to_cstr` on the `MojoBytes *`, casting the POINTER to a `char *`
    and probing the str domain under an address, so `d[b'a'] = 7;
    d.get(b'a')` read 0 and `d.pop(b'a')` neither found nor removed the
    key. One function, so the next reader cannot forget."""
    if gimple_ctypes.TypeLattice.is_bytes(key_type):
        return 'MojoBytes *', key_val, True
    kt, kv = gen._char_to_cstr(key_type, key_val, True, True, key_node)
    return kt, kv, False


def _ldm_setdefault(gen, ov: str, args: list) -> tuple:
    """dict.setdefault(key, default): the stored default is converted to the dict's value type and returned, and the key is inserted when absent.

    One arm of `_lower_dict_method`, which tests the condition and calls this."""
    gen._rt_void('mojo_frozendict_check_no_mut_method', [f"{ov}", '"setdefault"'])
    # `d.setdefault(key[, default])` — real Python: insert `default`
    # (None if omitted) under `key` when absent, then return the current
    # value. The previous lowering was just `mojo_dict_get_int`, which
    # returns 0 for an absent key and NEVER inserts — so the ubiquitous
    # `d.setdefault(k, []).append(x)` accumulator pattern (this compiler's
    # own `gen_module_impl` uses it) appended to a NULL list and
    # segfaulted the self-hosted binary.
    # `setdefault` is a STORE when the key is absent, so the key domain it can
    # create is the dict's. Recorded from the operand's pre-conversion type and
    # value — lowered ONCE, then handed to the probe — the same way the
    # subscript store records it.
    _sd_kt, _sd_kv = gen.lower_expr(args[0])
    gen._join_dict_key(ov, args[0], _sd_kt, _sd_kv)
    key_type, key_val, key_is_bytes = _dict_key_probe(gen, _sd_kt, _sd_kv, args[0])
    if len(args) >= 2:
        dt, dv = gen.lower_expr(args[1])
        _none_default = gen._is_none_literal(args[1])
    else:
        dt, dv = 'int64_t', '0'
        _none_default = True
    if key_is_bytes:
        # bytes keys live in their own dict key domain — see
        # _DictSlot.keykind. `_char_to_cstr` would have cast the
        # MojoBytes POINTER to char*, so the insert went into the str
        # domain under an address and the read-back never found it.
        dv64 = gen._to_int64(dt, dv)
        return 'int64_t', gen._call_expr(
            'int64_t', 'mojo_dict_setdefault_bytes_int',
            [('MojoDict *', ov), ('MojoBytes *', key_val), ('int64_t', dv64)])
    if _none_default:
        # No-arg / None default: insert None and answer the slot's boxed
        # word (a None box on miss, the hit's own kind on hit). The boxed
        # answer keeps a stored None distinct from a stored 0.
        _sd = gen._call_expr(
            'int64_t', 'mojo_dict_setdefault_none',
            [('MojoDict *', ov), (key_type, key_val)])
        gen._word_mark_boxed(_sd)
        gen._word_mark_tagged(_sd)
        gen._word_mark_dyn(_sd)
        if getattr(gen, '_dict_get_boxed_temps', None) is None:
            gen._dict_get_boxed_temps = set()
        gen._dict_get_boxed_temps.add(_as_str(_sd))
        return 'int64_t', _sd
    if gimple_ctypes.TypeLattice.is_double(dt):
        # Double default: insert a kind-1 slot and answer the boxed
        # double. The boxed answer works for both known- and unknown-
        # domain dicts and avoids the old int64 truncation of float
        # defaults.
        _sd = gen._call_expr(
            'int64_t', 'mojo_dict_setdefault_boxed_double',
            [('MojoDict *', ov), (key_type, key_val), ('double', dv)])
        gen._word_mark_boxed(_sd)
        gen._word_mark_tagged(_sd)
        gen._word_mark_dyn(_sd)
        if getattr(gen, '_dict_get_boxed_temps', None) is None:
            gen._dict_get_boxed_temps = set()
        gen._dict_get_boxed_temps.add(_as_str(_sd))
        return 'int64_t', _sd
    if gimple_ctypes.TypeLattice.is_cstr(dt):
        return 'char *', gen._call_expr(
            'char *', 'mojo_dict_setdefault_str',
            [('MojoDict *', ov), (key_type, key_val), ('char *', dv)])
    if (not gen._dict_val_is_known(ov)
            and gimple_ctypes.TypeLattice.is_int_word_or_bool(dt)):
        # An UNOBSERVED dict's scalar-default setdefault (the unknown-domain
        # conflation bug, doc deleted with the fix): the typed spelling below answers the RAW slot
        # word, and a stored None's raw word IS 0 -- conflated with the integer
        # 0, so `v = d.setdefault('n', 0); v is None` read a stored 0 as None
        # (the generic identity arm) and would read a stored None by the same
        # coincidence. The boxed spelling answers the hit by the slot's OWN
        # kind (a kind-4 slot answers the shared None box) and inserts the
        # default exactly as the typed spelling does, so the miss answers the
        # bare default word -- a STORED value under the boxed convention, never
        # None. The word carries FLAG_INT_READ like every boxed dict read, so
        # the `is None` test asks the box's kind (`_lbt_is_int_dict_read`).
        # Only a scalar int/bool default rides here: a container/pointer
        # default keeps the typed spelling's static type below, which a chained
        # `.append(...)` / `[...]` resolves against.
        _sd = gen._call_expr(
            'int64_t', 'mojo_dict_setdefault_boxed',
            [('MojoDict *', ov), (key_type, key_val),
             ('int64_t', gen._to_int64(dt, dv))])
        gen._word_mark_boxed(_sd)
        gen._word_mark_tagged(_sd)
        gen._word_mark_dyn(_sd)
        gen._word_mark_int_read(_sd)
        if getattr(gen, '_dict_get_boxed_temps', None) is None:
            gen._dict_get_boxed_temps = set()
        gen._dict_get_boxed_temps.add(_as_str(_sd))
        return 'int64_t', _sd
    dv64 = gen._to_int64(dt, dv)
    raw = gen._call_expr(
        'int64_t', 'mojo_dict_setdefault_int',
        [('MojoDict *', ov), (key_type, key_val), ('int64_t', dv64)])
    # Preserve a container/pointer default's static type so a chained
    # `.append(...)` / `[...]` resolves against the real runtime type.
    if not (gimple_ctypes.TypeLattice.is_number_scalar(dt) or gimple_ctypes.TypeLattice.is_no_type(dt)):
        typed = gen._cast(dt, raw)
        _elem_put(gen, typed, gen._elem_types.get(dv, gen._elem_types.get(_gmm_as_str(raw))))
        return dt, typed
    if len(args) >= 2 and gimple_ctypes.TypeLattice.is_int_word_or_bool(dt) \
            and not _none_default:
        _mark_int_dict_read(gen, ov, gen._dict_val_of(ov), raw)
    return 'int64_t', raw


def _pop_tagged_ok(ctype) -> bool:
    """Whether a `d.pop(k, default)` operand of this C type can ride in a TAGGED
    word (`_dict_slot_tagged` / `box_word_value`).

    The tagged word is one int64_t plus the runtime's own kind tag, so a type
    the runtime can spell from that tag alone qualifies: an integer, a float, a
    str, bytes, `None`, and a LIST/TUPLE (the word is its pointer and the
    registry says what it is — `mojo_cstr_or_int_str` renders it by kind). A
    struct pointer does NOT: its spelling is the DICT's recorded `val_repr` shim
    (`emit_dict_int_value_store`), a property of the dict rather than of the
    word, so a tagged read of a struct-valued slot would print the bare pointer.
    Neither does a DICT or a SET: their repr is generated per TU
    (`_mojo_repr_dict`) and `mojo_cstr_or_int_str` has no arm for either, so a
    tagged word holding one also spells as an address. Those are the types this
    answers False for; `_ldm_pop` refuses a cross-domain default of one rather
    than answering a pointer decimal.
    """
    t = _as_str(ctype)
    return (gimple_ctypes.TypeLattice.is_int_word_or_bool(t)
            or gimple_ctypes.TypeLattice.is_number_scalar(t)
            or gimple_ctypes.TypeLattice.is_cstr(t)
            or gimple_ctypes.TypeLattice.is_str(t)
            or gimple_ctypes.TypeLattice.is_bytes(t)
            or gimple_ctypes.TypeLattice.is_voidp(t)
            or gimple_ctypes.TypeLattice.is_list(t))


def _ldm_pop(gen, ov: str, args: list) -> tuple:
    """dict.pop(key[, default]): removes the key, returning its stored value (converted to the dict's value type) or the default when the key is absent.

    One arm of `_lower_dict_method`, which tests the condition and calls this."""
    gen._rt_void('mojo_frozendict_check_no_mut_method', [f"{ov}", '"pop"'])
    # `d.pop(k)` / `d.pop(k, default)`. Two things were lost here and both
    # were silent wrong answers rather than refusals:
    #
    # * the DEFAULT. `mojo_dict_pop_int` had no `dflt` parameter, so the
    #   `-1` the source wrote was never lowered and a MISS answered 0 — a
    #   real value in this model, so a "remove if present, else report
    #   absence" idiom got a plausible number with exit 0
    #   (“CODEGEN: `d.pop(k, default)` returns 0 on a MISS”);
    # * the VALUE accessor. Only the int spelling existed, so a str-valued
    #   dict popped its value as a raw pointer decimal
    #   (“A dict's value accessor is guessed from the DEFAULT argument”).
    #
    # Both are one implementation now: the runtime carries the same three
    # value domains in both key domains, and this picks the domain and
    # hands the default to it.
    # A `None` key is its own key domain (keykind 3): `None` lowers to the bare
    # word 0, which the str-key probe would take for the int-0 key. It is
    # decided from the AST (`is_none_needle`), the same predicate `.get(None)`
    # and `in` use, and its probe is skipped rather than run on the word.
    _none_key = is_none_needle(gen, args[0])
    _ky_t, _ky_v = gen.lower_expr(args[0])
    if _none_key:
        key_type, key_val, key_is_bytes = None, None, False
    else:
        key_type, key_val, key_is_bytes = _dict_key_probe(gen, _ky_t, _ky_v, args[0])
    # The key argument of every runtime call below: none in the None domain
    # (the helper names the one key), the probed key otherwise.
    _key_args = [] if _none_key else [(key_type, key_val)]
    val_type = gen._dict_val_of(ov)
    val_known = gen._dict_val_is_known(ov)
    # A dict whose stores DISAGREE on value type (see `_dict_val_mixed`): its
    # slots carry their own runtime kind, so the pop answer has to be the tagged
    # word rather than any one typed reader. `_dict_val_of` answers 'int64_t'
    # for this dict (the marker is not a C type), which is exactly what made the
    # old typed dispatch read `{"x": 1, "z": ""}`'s string slot as an integer.
    val_mixed = gen._dict_val_mixed(ov)
    dflt_is_none = False
    # `d.pop(key, *args)` (weakref's WeakKeyDictionary.pop): the default is the
    # first spread element when there is one, else absent. A packed `*args` list
    # is a MojoList, which is not a value of the dict's slot type, so the usual
    # default-type check below would refuse it; select the element instead.
    _pop_spread = (args[1] if len(args) == 2
                   and isinstance(args[1], gimple_ctypes.UnaryOp)
                   and args[1].op == '*' else None)
    if _pop_spread is not None and gimple_ctypes.TypeLattice.is_int_word(val_type):
        _sl_t, _sl_v = gen.lower_expr(_pop_spread.operand)
        if gimple_ctypes.TypeLattice.is_list(_sl_t):
            _sl_n = gen._call_expr('int64_t', 'mojo_list_len', [(_sl_t, _sl_v)])
            _sl_0 = gen._call_expr('int64_t', 'mojo_list_get_int',
                                   [(_sl_t, _sl_v), ('int64_t', gen._new_val('int64_t', '(int64_t)0'))])
            _sl_z = gen._new_val('int64_t', '(int64_t)0')
            dflt_ty = 'int64_t'
            _sl_c = gen._cmp(_sl_n, '>', _sl_z)
            dflt_val = gen._new_val('int64_t', f'{_sl_c} ? {_sl_0} : {_sl_z}')
            _pop_spread_done = True
        else:
            _pop_spread_done = False
    else:
        _pop_spread_done = False
    if _pop_spread_done:
        pass
    elif len(args) > 1:
        dflt_ty, dflt_val = gen.lower_expr(args[1])
        dflt_is_none = bool(_is_none_literal(args[1]))
        if not dflt_is_none and isinstance(args[1], gimple_ctypes.IdentExpr):
            # A forwarded `= None` PARAMETER (`kwargs.pop('action', default)`
            # in argparse's `_pop_action_class`, `default=None`): the default
            # expression is an identifier, not a literal, but the word it
            # reads is the bind-tagged None word (`_cur_default_none_params`
            # seeds the read temp tagged), and the plain int arm below handed
            # it to `mojo_dict_pop_int` through `_to_int64` -- `mojo_box_int`
            # DE-boxes it to the bare 0, indistinguishable from int 0 and
            # from a stored None slot's raw word, so the caller answered int
            # 0 where CPython answers None (`unknown action 0`). Declaring
            # the default may-be-None routes this pop through the tagged arm
            # below (slot read by kind, default boxed by kind), one
            # implementation with the literal-`None` default. Only a
            # parameter DECLARED `= None` counts (`param_default_is_none`):
            # `_cur_default_none_params` also holds call-site-literal-tagged
            # parameters, whose rejected other-kind arguments keep today's
            # plain-arm behaviour.
            _dn = _as_str(args[1].name)
            if _dn in (getattr(gen, '_cur_default_none_params', None) or ()) \
                    and ginf.param_default_is_none(
                        getattr(gen, '_current_func_node', None), _dn):
                dflt_is_none = True
    else:
        dflt_ty, dflt_val = None, None
    # Whether a default was SUPPLIED, as a bool. `dflt_val` is None for an absent
    # default, but `None` is the erased word 0 on the self-hosted path, where
    # `dflt_val is not None` answered True for `d.pop(k)` and sent the call down
    # the refusal below with dflt_ty '' (funcs/21, containers/21_dict_del_pop.py).
    _dflt_given = len(args) > 1
    if not val_known:
        # An unobserved dict takes the DEFAULT's type as its result type:
        # that is the only thing known about what the slot holds, and it is
        # the `get` lowering's existing rule (the arm above).
        val_type = dflt_ty if (gimple_ctypes.TypeLattice.is_cstr(dflt_ty) or gimple_ctypes.TypeLattice.is_double(dflt_ty)) else 'int64_t'
    _container_vt = (gimple_ctypes.TypeLattice.is_set(val_type) or gimple_ctypes.TypeLattice.is_dict(val_type) or gimple_ctypes.TypeLattice.is_list(val_type))
    # ── The RUNTIME-KIND spellings ────────────────────────────────────────────
    # CPython answers the default on a miss and the stored value on a hit, and
    # the two can be different KINDS. One int64_t slot cannot be both as a
    # plain word: `(char *)<an int>` is a wild pointer that `print` then calls
    # `strlen` on, and `<the bits of a char *>` prints as a pointer decimal.
    # So for those shapes the answer is a TAGGED word — the slot read by
    # `_dict_slot_tagged` (every kind but a plain int boxed by its own kind) and
    # the default boxed by its own by `box_word_value` — and every reader
    # (`print`/`str`, `is None`, arithmetic) dispatches on the tag. That is the
    # same answer `_ldm_get` already gives `.get` on the same dicts, which is
    # what makes `d.pop("x")` print `1` and `d.pop("nope", "default")` print
    # `default`.
    #
    # Three shapes reach here, one implementation on purpose:
    # * a MIXED dict (`{"x": 1, "z": ""}`): its value kind exists only at run
    #   time, so a typed reader is wrong for half the slots by construction.
    #   With no default the boxed word is the answer, in its RAISING spelling
    #   (`pop_boxed_raise`: the hit is the same boxed word `pop_boxed` answers,
    #   the miss raises instead of answering 0); with one, the tagged word.
    # * a default in a DIFFERENT value domain from the slot (`{"a": 1}` with a
    #   `"default"` string). This used to be refused; the refusal was honest,
    #   but the tagged word answers both halves correctly and `.get` already
    #   does exactly that without refusing.
    # * a `None` default, which is in every domain but must stay None: the
    #   domain's absent value is 0/NULL/0.0, so `d.pop(k, None)` printed `0`.
    #
    # NOT a struct pointer (`dict[str, FunctionDef *]`): its spelling is the
    # dict's recorded `val_repr` shim, which a bare word does not carry, and not
    # a container, which has its own typed branch below. `_pop_tagged_ok` is
    # that judgement, and it is asked of BOTH the slot's type and the default's.
    _tagged_ok = (not _container_vt) and _pop_tagged_ok(val_type)
    if (not val_known and not _dflt_given and not _pop_spread_done):
        # An UNOBSERVED dict's no-default pop (the typed-path bug, doc
        # deleted with the fix): CPython's pop without a default is an ERROR on a
        # miss, not the absent box. The typed spelling below passes the
        # domain's zero, so a miss answered a plausible value with exit 0
        # where CPython raised (`KeyError`, caught by `except KeyError` or
        # visible in the exit status alone), AND the raw slot word it answers
        # conflates a stored 0 with a stored None (a kind-4 slot's raw word
        # IS 0, so `v is None` took the generic identity arm and said True
        # for the integer 0). The boxed spelling answers a hit by the slot's
        # own kind -- a kind-4 slot answers the shared None box, so
        # `d.pop('n') is None` is True for a stored None and False for a
        # stored 0 -- and raises the real catchable KeyError on a miss, the
        # same one `d[k]` and `del d[k]` raise. Every word it answers carries
        # FLAG_INT_READ (the boxed convention: a bare 0 here is a STORED
        # value, never None), so the `is None` test asks the box's kind
        # (`_lbt_is_int_dict_read`), exactly as the no-default `.get` read
        # above in `_ldm_get_lookup` does.
        if _none_key:
            _pr = gen._call_expr(
                'int64_t', 'mojo_dict_pop_none_key_boxed_raise',
                [('MojoDict *', ov)])
        else:
            _pr = gen._call_expr(
                'int64_t',
                'mojo_dict_pop_bytes_boxed_raise' if key_is_bytes
                else 'mojo_dict_pop_boxed_raise',
                [('MojoDict *', ov)] + _key_args)
        gen._word_mark_boxed(_pr)
        gen._word_mark_tagged(_pr)
        gen._word_mark_dyn(_pr)
        gen._word_mark_int_read(_pr)
        # Store-side provenance, the same the boxed `.get` read registers: a
        # word whose value domain is only `int64_t`-by-default may really be
        # a container, and `emit_stmts` unwraps it instead of refusing when
        # it lands in a container/pointer local.
        if getattr(gen, '_dict_get_boxed_temps', None) is None:
            gen._dict_get_boxed_temps = set()
        gen._dict_get_boxed_temps.add(_as_str(_pr))
        return 'int64_t', _pr
    if (not _pop_spread_done and not key_is_bytes and _tagged_ok
            and val_mixed and not _dflt_given):
        # A MIXED dict's no-default pop takes the RAISING boxed spelling: the
        # hit is the slot's own boxed word -- the same word `mojo_dict_pop_boxed`
        # answers, so nothing a hit sees changes -- and the miss raises the real
        # catchable KeyError where the non-raising spelling answered 0, the
        # domain's absent value (the mixed-domain half of the no-default miss
        # bug, doc deleted with the fix). A bytes key keeps the typed arm below
        # (as `.get` does for the same shape); its no-default pop takes that
        # arm's raising spelling instead.
        _pb = gen._call_expr(
            'int64_t',
            'mojo_dict_pop_none_key_boxed_raise' if _none_key
            else 'mojo_dict_pop_boxed_raise',
            [('MojoDict *', ov)] + _key_args)
        gen._word_mark_boxed(_pb)
        gen._word_mark_tagged(_pb)
        gen._word_mark_dyn(_pb)
        return 'int64_t', _pb
    if (not _pop_spread_done and not key_is_bytes and _tagged_ok
            and _dflt_given and _pop_tagged_ok(dflt_ty)
            and (val_mixed or dflt_is_none or gen._word_may_be_box(dflt_val)
                 or _dict_val_domain(val_type) != _dict_val_domain(dflt_ty)
                 or not gen._dict_val_is_known(ov))):
        # `gen._word_may_be_box(dflt_val)`: a default arriving as a boxed
        # word (a `= None` parameter's box) must ride the tagged spelling
        # too — the typed branch below runs it through `_to_int64`, which
        # flattens a kind-'n' box to its bits (0), and the pop answer
        # then reads as the integer 0 downstream (`kwargs.pop('action',
        # default)` in argparse answering 0 instead of None, and the
        # registry lookup for the None action key missing).
        _pbv, _pbt = ginf.box_word_value(gen, args[1], dflt_ty, dflt_val)
        _pt = gen._call_expr(
            'int64_t', 'mojo_dict_pop_none_key_tagged' if _none_key else 'mojo_dict_pop_tagged',
            [('MojoDict *', ov)] + _key_args + [('int64_t', _pbv)])
        gen._word_mark_boxed(_pt)
        gen._word_mark_tagged(_pt)
        gen._word_mark_dyn(_pt)
        # The tagged/boxed convention: a bare 0 in such a word is a STORED
        # value or the answered default, never None -- a stored None is
        # answered by the shared box and `is None` asks the box's kind
        # (`_lbt_is_int_dict_read`). Mark unconditionally, known value
        # domain or not: an unknown-domain slot may hold a None box, whose
        # raw word IS 0, and the typed read's known-domain gate would leave
        # that unmarked (the conflation this arm exists to avoid). Mirrors
        # the boxed-get arm in `_ldm_get_lookup`.
        gen._word_mark_int_read(_pt)
        return 'int64_t', _pt
    if val_known and not _tagged_ok and not dflt_is_none and _dflt_given \
            and _dict_val_domain(val_type) != _dict_val_domain(dflt_ty):
        # A value type with NO tagged spelling — a struct pointer, whose repr
        # is the dict's recorded `val_repr` shim and therefore not a property of
        # the word — against a default in another domain. The refusal stays
        # here: choosing either side would make one half a wrong answer, and
        # there is no box that carries the other (`_pop_tagged_ok` says which
        # types have one).
        raise RuntimeError(
            f"d.pop(key, default) with a {dflt_ty} default on a dict whose "
            f"values are {val_type}: one dict slot cannot hold both, so "
            f"the hit and the miss cannot share a result type (use a "
            f"default of the dict's own value type, or a dict whose value "
            f"type is not statically known)")
    if (val_known and not _pop_spread_done and not _container_vt
            and _dflt_given and not dflt_is_none
            and not _pop_tagged_ok(dflt_ty)
            and _dict_val_domain(val_type) != _dict_val_domain(dflt_ty)):
        # The same refusal for the other half: a DEFAULT with no tagged
        # spelling (a dict or set default — see `_pop_tagged_ok`) on a dict
        # whose slot is in another domain. Refused rather than tagged because
        # the tagged word would print the default's ADDRESS on a miss, which is
        # a silent wrong answer where the previous code said so out loud.
        # Measured and kept: an UNOBSERVED dict (`st = {}; st.pop("cls", {})`)
        # takes the int-word path below and keeps working through dynamic
        # dispatch, so `val_known` gates this exactly as it gates the refusal
        # above.
        #
        # A default in the slot's OWN domain needs neither refusal: when
        # both sides are the same struct pointer (`Type *` values with a
        # `Type *` default), no tagged word is needed to tell the halves
        # apart, and the word path below (pop the raw int64_t slot word,
        # cast it back to the value type) already carries a struct pointer
        # on both the hit and the miss. The domain test is therefore part
        # of the condition, exactly as in the refusal above: without it a
        # same-type struct default was refused even though the refusal
        # above's own suggested remedy ("use a default of the dict's own
        # value type") was the thing being written.
        raise RuntimeError(
            f"d.pop(key, default) with a {dflt_ty} default on a dict whose "
            f"values are {val_type}: this runtime has no way to answer that "
            f"default for an absent key (only a scalar, str, bytes or list "
            f"default can be returned by kind)")
    if not _dflt_given:
        # The KNOWN-domain no-default pop (this bug's known-domain half, doc
        # deleted with the fix): CPython's pop without a default is an ERROR on
        # a miss, and the typed arm below pads the domain's own absent value in
        # as the default (0 / NULL / 0.0), so a miss answered a plausible value
        # with exit 0 where CPython raised KeyError (a `try`/`except KeyError`,
        # or the exit status alone, saw the silent zero). The raise spelling
        # answers the HIT by the SAME raw slot word the defaulted spelling
        # answers -- no boxed shape, nothing a program that always hits sees
        # changes -- and the miss raises the real catchable KeyError the
        # subscript and `del` families raise. `val_known` is implied: the
        # unknown-domain branch took every no-default pop of a dict whose value
        # type nobody observed (and a spread default implies a default), and a
        # mixed dict took the boxed raise branch above. The marking is the
        # defaulted arm's own (`_mark_int_dict_read`), so the hit's downstream
        # reading is unchanged.
        _rrt = _DICT_POP_RT.get(val_type)
        _rsfx = _rrt[0] if _rrt else 'int'
        _rb = ('mojo_dict_pop_none_key' if _none_key
               else 'mojo_dict_pop_bytes' if key_is_bytes
               else 'mojo_dict_pop')
        _rr = gen._call_expr(
            _rrt[1] if _rrt else 'int64_t', f'{_rb}_{_rsfx}_raise',
            [('MojoDict *', ov)] + _key_args)
        if _rrt is None:
            # Not one of the three scalar value domains: a container or a struct
            # pointer. Pop the raw WORD and cast it back -- the same shape the
            # defaulted arm below uses for those (its comment is the reason) --
            # with the miss raising instead of answering the padded zero.
            t = gen._cast(val_type, _rr)
            _nd = gen._dict_nested_val_types.get(ov)
            if _nd:
                if gimple_ctypes.TypeLattice.is_dict(val_type):
                    gen._dict_val_types[t] = _nd
                else:
                    _elem_put(gen, t, _nd)
            return val_type, t
        _mark_int_dict_read(gen, ov, val_type, _rr)
        return val_type, _rr
    _sfx = '_bytes' if key_is_bytes else ''
    # The helper family: `mojo_dict_pop_<kind>` (str keys), `_bytes_<kind>`
    # (bytes keys) or `_none_key_<kind>` (the None key, which takes no key).
    _pop_base = 'mojo_dict_pop_none_key' if _none_key else f'mojo_dict_pop{_sfx}'
    # This arm answers a SUPPLIED default (a `None` default included -- its
    # domain zero stands in until the tagged branch boxes it). The NO-default
    # pop no longer comes here: the branch above routes it to the raising
    # spelling, because CPython's no-default pop is an error on a miss, not
    # the domain's absent value. (The claim that used to sit here -- "this
    # model has no such error" -- was stale: the runtime has carried the
    # catchable KeyError all along, and padding the domain's zero in was the
    # bug this fix removed. The `not _dflt_given` disjunct below stays as a
    # defensive fallback only.)
    # Materialised as a typed GIMPLE value, not the text `NULL` / `0.0`: the
    # macro `NULL` is not a legal GIMPLE call argument ("invalid argument to
    # gimple call"), which is what `os.environ.pop(k, None)` in mojo/middle/
    # coro.py hit once a dict-typed `os.environ` receiver reached this arm.
    if gimple_ctypes.TypeLattice.is_cstr(val_type):
        _absent = gen._new_val('char *', '(char *)0')
    elif gimple_ctypes.TypeLattice.is_double(val_type):
        _absent = gen._new_val('double', '0.0')
    else:
        _absent = '0'
    if not _dflt_given or dflt_is_none:
        dflt_expr, dflt_ct = _absent, val_type
    elif gimple_ctypes.TypeLattice.is_cstr(val_type):
        dflt_expr, dflt_ct = dflt_val, 'char *'
    elif gimple_ctypes.TypeLattice.is_double(val_type):
        dflt_expr, dflt_ct = gen._coerce_to_type(dflt_ty, 'double', dflt_val), 'double'
    elif _container_vt:
        # The empty-container-literal reifier the `get` arm above uses: an
        # empty `[]`/`{}`/`set()` default carries no evidence for a
        # particular container KIND, so build the kind this dict holds.
        _reified = gimple_ctypes.reify_empty_container_literal(gen, dflt_ty, val_type, args[1])
        if _reified is None and dflt_ty == val_type:
            # The default is ALREADY the dict's own container kind, so there is
            # nothing to reify — and its content is none of this lowering's
            # business (CPython answers the default as-is on a miss, empty or
            # not: `{"k": [1]}.pop("zz", [2])` is `[2]`). Asking the reifier
            # first made that a refusal, because it declines exactly the
            # same-kind case it has nothing to do for.
            _reified = dflt_val
        if _reified is None:
            raise RuntimeError(
                f"d.pop(key, default) with a {dflt_ty} default on a dict "
                f"whose values are {val_type}: only an EMPTY "
                f"{val_type} literal can stand in for an absent "
                f"{val_type}, and this one is not")
        dflt_expr, dflt_ct = gen._to_int64(dflt_ty, _reified), 'int64_t'
    else:
        dflt_expr, dflt_ct = gen._to_int64(dflt_ty, dflt_val), 'int64_t'
    _rt = _DICT_POP_RT.get(val_type)
    if _rt is None:
        # Not one of the three SCALAR value domains: a container, or a
        # struct pointer (`self._owner[fn.name] = fn` — `d.pop(k)` on a
        # `dict[str, FunctionDef *]` reaches here, and a plain
        # `_DICT_POP_RT[val_type]` raised `KeyError: 'FunctionDef *'`).
        # A dict slot is one raw int64_t either way, so pop the WORD and
        # cast it back — the same shape the `get` arm and `d[k]` both use
        # for a non-scalar-valued dict, and the only one that can carry a
        # container or a struct pointer.
        raw = gen._call_expr(
            'int64_t', f'{_pop_base}_int',
            [('MojoDict *', ov)] + _key_args + [('int64_t', dflt_expr)])
        t = gen._cast(val_type, raw)
        _nd = gen._dict_nested_val_types.get(ov)
        if _nd:
            if gimple_ctypes.TypeLattice.is_dict(val_type):
                gen._dict_val_types[t] = _nd
            else:
                _elem_put(gen, t, _nd)
        return val_type, t
    _popped = gen._call_expr(
        _rt[1], f'{_pop_base}_{_rt[0]}',
        [('MojoDict *', ov)] + _key_args + [(dflt_ct, dflt_expr)])
    if not dflt_is_none:
        _mark_int_dict_read(gen, ov, val_type, _popped)
    return val_type, _popped


def _free_fresh_read_receiver(gen, node, ov: str, method: str, is_dict: bool) -> None:
    """Free a fresh display receiver once `dict.get` / `list.pop` has read it.

    `get` answers a value copied out of the dict or a default, and `pop` answers
    one element it removed; neither keeps the container. The release is
    SHELL-ONLY: `mojo_dict_free` / `mojo_list_free` free the container and its
    slot buffer (and a dict's key copies), never the values or elements. So a
    `str` value or a popped string, which the slots reference, outlives the free.
    An owned-strings release (`mojo_list_free_owned_strs`) is deliberately not
    used: it would dangle a popped owned string (`"b,a".split(",").pop()`).
    A list that owns its strings therefore leaks those strings, as before.

    The predicate is `is_fresh_container_operand`, the one every consumer uses:
    a name or a field (`t.pop()`, `self.xs.pop()`) keeps its owner and is not
    freed here. Called AFTER the method has emitted its read, so the free lands
    behind it."""
    if is_dict:
        if method != 'get' or not node.args:
            return
        fn = 'mojo_dict_free'
    else:
        if method != 'pop':
            return
        fn = 'mojo_list_free'
    if not ginf.is_fresh_container_operand(gen, node.func.obj, ov):
        return
    gen._rt_void(fn, [ov])
    gen._fresh_vals.discard(ov)
    gen._owned_str_elem_vals.discard(ov)


def _mark_int_dict_read(gen, ov: str, val_type: str, word: str) -> None:
    """Mark `word`, read out of dict `ov`, when the dict is KNOWN to hold ints
    or bools: its 0 is then the integer and not an absent key
    (`valueinfo.FLAG_INT_READ`). An unknown value domain is left alone, since
    such a slot may hold a NULL pointer stored as the word 0."""
    if (gen._dict_val_is_known(ov) and not gen._dict_val_mixed(ov)
            and gimple_ctypes.TypeLattice.is_int_word_or_bool(val_type)):
        gen._word_mark_int_read(word)


def _ldm_get(gen, ov: str, args: list) -> tuple:
    """dict.get(key[, default]): reads the slot with the dict's key type and returns the value (converted to the dict's value type), or the default when the key is absent.

    One arm of `_lower_dict_method`, which tests the condition and calls this.
    A fresh `char *` key (`d.get(s[1:4])`) is read once by the lookup and kept
    by nothing, so it is freed right after it; the lookup itself is
    `_ldm_get_lookup`. The key is probed through `_char_to_cstr`, which hands a
    `char *` key back as the value it was given (its final `return typ, val`),
    so the freed value is the one the lookup read."""
    _ky_t, _ky_v = gen.lower_expr(args[0])
    _res = _ldm_get_lookup(gen, ov, args, _ky_t, _ky_v)
    if gimple_ctypes.TypeLattice.is_cstr(_ky_t):
        ginf.free_fresh_read_operand(gen, args[0], _ky_t, _ky_v)
    return _res


def _ldm_get_lookup(gen, ov: str, args: list, _ky_t: str, _ky_v: str) -> tuple:
    """The lookup half of `dict.get`: `args[0]` is already lowered to `_ky_t`/`_ky_v`
    (the caller frees a fresh key behind the read)."""
    key_type, key_val, key_is_bytes = _dict_key_probe(gen, _ky_t, _ky_v, args[0])
    default_ty = None
    default_val = None
    if len(args) > 1:
        default_ty, default_val = gen.lower_expr(args[1])
    val_type = gen._dict_val_of(ov)
    # `dict.get(k, <char* default>)` on a dict whose value type is
    # UNKNOWN: the default must NOT be coerced through a list accessor.
    # If the caller supplied a char* default, treat the result as char* —
    # a plain pointer round-trip, never a `mojo_list_get_int(default, 0)`
    # (a hard segfault on the self-hosted `--dump myinterpreter.py`).
    #
    # "Unknown" has to mean unknown, which is what
    # `_dict_val_is_known` is for. `_dict_val_of` answers `'int64_t'` for a
    # dict that is KNOWN to hold ints as well as for one nobody has
    # observed, so the old `val_type == 'int64_t'` test also matched the
    # first — and a `char *` default then overrode a known int value type:
    # `d = {"a": 1}; print(d.get("a", "y"))` emitted
    # `mojo_dict_get_str(d, "a")`, `print` called `strlen(1)` and the
    # program died. The MISS rows passed because the absent-key path never
    # reads the slot at all, which is what made this look like a
    # default-type question rather than an evidence question. See
    # “A dict's value accessor is guessed from the DEFAULT argument”.
    if not gen._dict_val_is_known(ov) and gimple_ctypes.TypeLattice.is_cstr(default_ty):
        val_type = 'char *'
    # A MIXED dict with a default: ONE lookup, tagged. The entry is read with every kind boxed
    # (`mojo_dict_get_or_tagged`), the default boxed by its own kind; a stored 0 or "" is a hit.
    if (default_val is not None and not key_is_bytes and not gen._is_none_literal(args[0])
            and gen._dict_val_mixed(ov)):
        _dbv, _dbt = ginf.box_word_value(gen, args[1], default_ty, default_val)
        _gt = gen._call_expr('int64_t', 'mojo_dict_get_or_tagged',
                             [('MojoDict *', ov), (key_type, key_val), ('int64_t', _dbv)])
        gen._word_mark_boxed(_gt)
        gen._word_mark_tagged(_gt)
        gen._word_mark_dyn(_gt)
        return 'int64_t', _gt
    # A literal `None` default on a dict whose values are known scalars is the
    # no-default read: a miss must be None, and the typed getters below would
    # spell it 0 (or 0.0), which is a value of the dict.
    if (default_val is not None and gen._is_none_literal(args[1])
            and gen._dict_val_is_known(ov) and not gen._dict_val_mixed(ov)
            and (gimple_ctypes.TypeLattice.is_int_word_or_bool(val_type)
                 or gimple_ctypes.TypeLattice.is_double(val_type))):
        default_val = None
    # An int-valued dict with an int default: ONE lookup answers the stored value or the default.
    # The getter-then-test below reads the value 0 as absent, so a stored 0 took the default.
    if (default_val is not None and not key_is_bytes and not gen._is_none_literal(args[0])
            and gen._dict_val_is_known(ov) and not gen._dict_val_mixed(ov)
            and gimple_ctypes.TypeLattice.is_int_word_or_bool(val_type)
            and gimple_ctypes.TypeLattice.is_int_word_or_bool(default_ty)):
        _gdv = gen._to_int64(default_ty, default_val)
        _got = gen._call_expr('int64_t', 'mojo_dict_get_int_or',
                              [('MojoDict *', ov), (key_type, key_val), ('int64_t', _gdv)])
        gen._word_mark_int_read(_got)
        return 'int64_t', _got
    # The runtime keeps a bytes key in its own domain, so the VALUE
    # accessor has to be the bytes one too — the `_bytes` suffixed
    # helpers are the only ones that probe that domain at all. Pairing
    # the key domain with the value domain is the whole fix: both
    # halves existed and only the pairing was missing, so
    # `d[b'a'] = 7; d.get(b'a')` read the str domain and answered 0.
    _sfx = '_bytes' if key_is_bytes else ''
    # NO DEFAULT ARGUMENT on a scalar/unknown value domain: CPython answers
    # the stored value on a hit and `None` on a miss, and the
    # `mojo_dict_get_*` getters answer the domain's absent value (0 / NULL /
    # 0.0) either way, so `print({"a": 1}.get("zz"))` printed `0` (the
    # None-prints-as-0 and None-equals-0 bug, doc deleted with the fix). The
    # boxed read answers a hit by the slot's own kind (`_dict_slot_boxed`)
    # and a miss with the shared None box, so the result is a TAGGED word:
    # print/str render it by kind, `is None` asks the box's kind, and
    # arithmetic dispatches by it.
    # It must be the ONLY key lookup emitted: a transient key's release is
    # emitted right after its call, so a spare raw read first would free the
    # key before this one ran and this one always missed.
    # A str value domain keeps its `char *` result (the NULL miss is the
    # nullable-pointer convention); a CONTAINER domain keeps its container C
    # type. A DOUBLE domain joins the boxed read: the box carries the value's
    # kind ('d'), the local bound to it is declared the word (the assignment's
    # hint override), and a `double` consumer unboxes with `mojo_box_double`.
    if default_val is None and not gimple_ctypes.TypeLattice.is_cstr(val_type) \
            and not (gimple_ctypes.TypeLattice.is_set(val_type) or gimple_ctypes.TypeLattice.is_dict(val_type)
                     or gimple_ctypes.TypeLattice.is_list(val_type) or gimple_ctypes.TypeLattice.is_bytes(val_type)):
        if gen._is_none_literal(args[0]):
            _boxed = gen._call_expr('int64_t', 'mojo_dict_get_boxed_none',
                                    [('MojoDict *', ov)])
        elif key_is_bytes:
            _boxed = gen._call_expr('int64_t', 'mojo_dict_get_boxed_bytes',
                                    [('MojoDict *', ov), (key_type, key_val)])
        else:
            _boxed = gen._call_expr('int64_t', 'mojo_dict_get_boxed',
                                    [('MojoDict *', ov), (key_type, key_val)])
        gen._word_mark_boxed(_boxed)
        gen._word_mark_tagged(_boxed)
        gen._word_mark_dyn(_boxed)
        # Provenance for the store side: a `.get` word whose value domain is
        # only `int64_t`-by-default may really be a container (the caller's
        # target name says so). `emit_stmts` unwraps the word instead of
        # refusing when it lands in a container/pointer local.
        if getattr(gen, '_dict_get_boxed_temps', None) is None:
            gen._dict_get_boxed_temps = set()
        gen._dict_get_boxed_temps.add(_as_str(_boxed))
        # EVERY boxed read carries FLAG_INT_READ, known value domain or not:
        # the lowering's own convention says a miss is the shared None box and
        # a stored `None` is a kind-4 slot answered with that same box (the
        # store side records it -- see `emit_dict_int_value_store`'s
        # kind-4 audit), so the bare 0 this word can answer is a STORED
        # value, never None -- the fact `_lbt_is_int_dict_read` needs to drop
        # the union's `== 0` half. A TYPED read keeps the known-domain gate
        # (`_mark_int_dict_read`): its miss IS the bare 0.
        gen._word_mark_int_read(_boxed)
        return 'int64_t', _boxed
    if gen._is_none_literal(args[0]):
        # `d.get(None)`: the None-key entry (keykind 3), which the integer 0
        # the literal lowers to would miss (it reads the int-0 entry).
        if gimple_ctypes.TypeLattice.is_cstr(val_type):
            raw = gen._call_expr('char *', 'mojo_dict_get_none_key_str', [('MojoDict *', ov)])
        elif gimple_ctypes.TypeLattice.is_double(val_type):
            raw = gen._call_expr('double', 'mojo_dict_get_none_key_double', [('MojoDict *', ov)])
        else:
            raw = gen._call_expr('int64_t', 'mojo_dict_get_none_key_int', [('MojoDict *', ov)])
    elif gimple_ctypes.TypeLattice.is_cstr(val_type):
        raw = gen._call_expr('char *', f'mojo_dict_get{_sfx}_str', [('MojoDict *', ov), (key_type, key_val)])
    elif gimple_ctypes.TypeLattice.is_double(val_type):
        raw = gen._call_expr('double', f'mojo_dict_get{_sfx}_double', [('MojoDict *', ov), (key_type, key_val)])
    else:
        raw = gen._call_expr('int64_t', f'mojo_dict_get{_sfx}_int', [('MojoDict *', ov), (key_type, key_val)])
    if default_val is not None:
        # dict.get(key, default) must return the default when the key
        # is ABSENT — the plain mojo_dict_get_* helpers return 0/NULL
        # for a missing key, so the previous lowering silently DROPPED
        # the default (e.g. `BUILTIN_VALUE_MAP.get(fname_raw,
        # _func_csym(fname_raw))` → 0/NULL for every non-builtin
        # function name — a NULL `fname` that later crashed the
        # `fname in self.imported_symbols` containment check). Fall
        # back to the default when the raw get returns the absent
        # sentinel (0/NULL), matching how this codebase everywhere
        # treats 0 as the None/absent box. When the dict's value type
        # isn't statically known (defaults to int64_t), the default
        # argument's own type is the real result type. Lowered with
        # explicit if/else basic blocks (NOT a `cond ? a : b`
        # ternary): a GIMPLE cond_expr in a __GIMPLE body was silently
        # miscompiled by gcc here (the compiled mojoc then emitted raw
        # heap/static addresses as variable/type names), so the
        # default-application is spelled as branch-and-assign.
        result_type = val_type
        _container_vt = (gimple_ctypes.TypeLattice.is_set(val_type) or gimple_ctypes.TypeLattice.is_dict(val_type)
                         or gimple_ctypes.TypeLattice.is_list(val_type) or gimple_ctypes.TypeLattice.is_bytes(val_type))
        # CPython's `get(k, default)` has a HETEROGENEOUS result: the
        # stored value on a hit, the default on a miss, and those two can
        # be different types. One C slot cannot be both, so the result type
        # is the one that is SAFE to hold either, and the side that is not
        # in that domain is materialised into it:
        #
        # * a `char *` result can hold any domain, because the model
        #   already has `mojo_cstr_or_int_str` (an int64 word read as
        #   "itself if it really is a `char *`, else its decimal") — so
        #   if EITHER side is a string, the result is `char *`;
        # * otherwise the result is the dict's value domain when that is
        #   KNOWN, and the default's when it is not (there the default is
        #   the only thing known about the slot).
        #
        # Reading the value type off the DEFAULT instead — which is what the
        # `int64_t`-means-unknown confusion above used to do — is what made
        # `d = {"a": 1}; d.get("a", "y")` call `strlen(1)`. Taking the
        # result type from the value domain and only widening to `char *`
        # when a side needs it is what makes BOTH disagreeing rows right:
        # `d.get("a", "y")` prints `1` and `d.get("z", "y")` prints `y`.
        _dflt_scalar = (gimple_ctypes.TypeLattice.is_bool(default_ty) or gimple_ctypes.TypeLattice.is_cstr(default_ty) or gimple_ctypes.TypeLattice.is_double(default_ty)) or gimple_ctypes.TypeLattice.is_int_word(default_ty)
        if not _container_vt and (gimple_ctypes.TypeLattice.is_cstr(val_type) or gimple_ctypes.TypeLattice.is_cstr(default_ty)):
            result_type = 'char *'
        elif not _container_vt and not (gimple_ctypes.TypeLattice.is_bool(result_type) or gimple_ctypes.TypeLattice.is_cstr(result_type) or gimple_ctypes.TypeLattice.is_double(result_type)):
            result_type = (val_type if gen._dict_val_is_known(ov)
                           and gimple_ctypes.TypeLattice.is_int_word_or_bool(val_type)
                           else (default_ty if _dflt_scalar and (gimple_ctypes.TypeLattice.is_bool(default_ty) or gimple_ctypes.TypeLattice.is_double(default_ty))
                                 else 'int64_t'))
        # The HIT read, in the RESULT's domain. A `char *` result over a
        # non-string slot cannot use `mojo_dict_get_str` (that reads the
        # slot's word as a pointer and `print` then calls `strlen` on the
        # integer 1), and cannot use `mojo_dict_get_int` either (that hands
        # the default's string bits back as a word, which prints as a
        # pointer decimal) — `mojo_cstr_or_int_str` is the model's own
        # answer to exactly this question.
        _pres_word = None
        if (gimple_ctypes.TypeLattice.is_cstr(result_type) and not gimple_ctypes.TypeLattice.is_cstr(val_type)
                and not _container_vt):
            # A `char *` result can hold a scalar domain's word only by
            # rendering an int/bool as text (`mojo_cstr_or_int_str`). That
            # rendering is WRONG for a pointer/struct value domain: the slot's
            # word already IS the object pointer, and turning it into its
            # decimal spelling loses the object (`gen.var_types.get(k, 'char *')`
            # over a dict of Type objects then fed `_elem_name` the address as
            # text: funcs/32's compiled-compiler loop dispatch picked the
            # wrong arm and emitted `_shadow1_x = (char *) key` instead of
            # boxing the key). Detect the pointer/struct domain positively
            # (`TypeLattice.is_pointer`, the spelling `*` test) so every
            # scalar spelling -- including the aliases outside the ranked
            # table, e.g. `ssize_t`/`long` -- keeps the text conversion.
            if gimple_ctypes.TypeLattice.is_pointer(val_type):
                _pres_word = raw
                _raw_vp = gen._cast('void *', gen._to_int64('int64_t', raw))
                raw = gen._cast('char *', _raw_vp)
            else:
                # An int-valued dict's `raw` above IS the int getter's word:
                # reuse it. A second call would read the key again, and a
                # container key's placeholder was consumed by the first, so the
                # second call missed (`t.get(("a", 1), "dflt")` printed the
                # default for a stored value).
                if gimple_ctypes.TypeLattice.is_int_word_or_bool(val_type):
                    _pres_word = raw
                else:
                    _pres_word = gen._call_expr(
                        'int64_t', f'mojo_dict_get{_sfx}_int',
                        [('MojoDict *', ov), (key_type, key_val)])
                raw = gen._call_expr('char *', 'mojo_cstr_or_int_str',
                                     [('int64_t', _pres_word)])
            val_type = 'char *'
        if (gimple_ctypes.TypeLattice.is_cstr(result_type) and not (gimple_ctypes.TypeLattice.is_str(default_ty) or gimple_ctypes.TypeLattice.is_cstr(default_ty))
                and default_ty is not None):
            # The DEFAULT also has to be in the result's domain, and a
            # `(char *)<an int>` is a wild pointer. Materialise it the same
            # way, so `d.get(k, 7)` prints `7` on a str-valued dict.
            if (gimple_ctypes.TypeLattice.is_double(default_ty) or gimple_ctypes.TypeLattice.is_c_float(default_ty)):
                _dm = gen._call_expr('char *', 'mojo_str_from_double',
                                     [('double', gen._coerce_to_type(
                                         default_ty, 'double', default_val))])
            elif (isinstance(args[1], gimple_ctypes.NoneLiteral)
                    or (isinstance(args[1], gimple_ctypes.IdentExpr)
                        and args[1].name == 'None')):
                # `d.get(k, None)`: None in a `char *` slot is the NULL
                # word (the 'p' slot kind's own convention). Through
                # `mojo_cstr_or_int_str` it became the STRING "0", so
                # `d.get(k, None) is None` was False on every miss -- the
                # self-hosted compiler's own
                # `func_return_types.get(m, func_return_types.get(b, None))`
                # then typed every unknown method call's result `0`.
                _dm = gen._new_temp('char *')
                build.assign(gen, f'{_dm}', f'(char *)0')
            elif gimple_ctypes.TypeLattice.is_pointer(default_ty):
                # Same rule as the HIT arm above for a pointer-valued default
                # beside a scalar/unknown value domain: keep its bits, do not
                # spell an object pointer as its decimal address. Scalar
                # defaults (including the ranked aliases such as `int32_t`
                # that `_dflt_scalar` omits) keep the numeric text conversion
                # below -- casting a scalar as a pointer would print its
                # value as an address or let `print` dereference it.
                _dval64 = gen._to_int64(default_ty, default_val)
                _dvp = gen._cast('void *', _dval64)
                _dm = gen._cast('char *', _dvp)
            else:
                _dm = gen._call_expr('char *', 'mojo_cstr_or_int_str',
                                     [('int64_t', gen._to_int64(default_ty, default_val))])
            default_val, default_ty = _dm, 'char *'
        if _container_vt:
            # `d.get(k, {})` on `d: dict[K, <container>]` — keep the
            # container type (was collapsed to int64_t, losing every
            # downstream `x[k2]` / `x.items()` / `member in x`).
            raw_r = gen._cast(result_type, raw)
        else:
            raw_r = gen._coerce_to_type(val_type, result_type, raw)
        # `d.get(k, ())` / `d.get(k, [])` / `d.get(k, set())` used
        # purely as an "empty, container-kind-agnostic fallback" (real:
        # gimple_cpp_core.py/gimple_cpp_async.py's `d.get(k, ())` on a
        # dict[str, Set[...]], only ever consumed via `in`/iteration) —
        # see gimple_ctypes.reify_empty_container_literal.
        _reified = (gimple_ctypes.reify_empty_container_literal(gen, default_ty, result_type, args[1])
                    if _container_vt else None)
        if _reified is not None:
            default_r = _reified
        else:
            default_r = gen._coerce_to_type(default_ty, result_type, default_val)
        # Presence test on the RAW int64_t (0 == absent, per the comment
        # above) — NOT `_ensure_bool_cond(result_type, raw_r)`, which for
        # a container result type emits `mojo_list_len(raw_r)` and
        # dereferences: a dict whose value slot happens to hold a small
        # non-pointer int (a stale/garbage `func_param_types` entry) then
        # segfaulted in `mojo_list_len(1)` instead of falling to the
        # default.
        if _container_vt:
            cond = gen._ensure_bool_cond('int64_t', raw)
        elif _pres_word is not None:
            # The materialised `char *` read is TRUTHY for a miss — the
            # absent slot is 0, and "0" is a non-empty string — so the
            # presence test has to stay on the int64 word it came from, not
            # on the string. Testing the string made every miss take the HIT
            # branch and print `0` instead of the default.
            cond = gen._ensure_bool_cond('int64_t', _pres_word)
        elif gimple_ctypes.TypeLattice.is_cstr(result_type):
            # A STRING hit is tested for PRESENCE, not truth: an empty
            # string is a real value, and `d.get(k, k)` over `{k: ''}`
            # answered `k` -- the self-hosted compiler's
            # `_inline_module_qualifiers.get('root', 'root')` turned the
            # root module's '' qualifier into `root_` symbols nothing
            # defines.
            #
            # The test is on the RAW pointer word (NULL == absent, and ""
            # is a non-NULL pointer), NOT a second `mojo_dict_contains`
            # probe: a content-keyed (tuple/container) key is a one-shot
            # placeholder `_apply_kw_keys` consumes at the FIRST dict call
            # that takes it, so a second lookup with the same key value
            # probed the plain char* domain and always missed
            # (`d.get(("a", 1), "none")` answered "none" on a hit).
            cond = gen._ensure_bool_cond('int64_t',
                                         gen._to_int64('char *', raw))
        else:
            cond = gen._ensure_bool_cond(result_type, raw_r)
        t = gen._new_temp(result_type)
        bb_true = gen._new_bb()
        bb_false = gen._new_bb()
        bb_done = gen._new_bb()
        gen._cond_goto(f"{cond}", bb_true, bb_false)
        gen._emit_label(bb_true)
        gen._copy(f"{t}", f"{raw_r}")
        gen._goto(bb_done)
        gen._emit_label(bb_false)
        gen._copy(f"{t}", f"{default_r}")
        gen._emit_label(bb_done)
        if _container_vt:
            _nd = gen._dict_nested_val_types.get(ov)
            if _nd:
                if gimple_ctypes.TypeLattice.is_dict(result_type):
                    gen._dict_val_types[t] = _nd
                else:
                    # `dict[K, list[E]]` / `dict[K, set[E]]`: E is the
                    # ELEMENT type of the container this .get() returns,
                    # so `d.get(k)[i]` / `for x in d.get(k)` reads with
                    # the right accessor rather than boxing the pointer.
                    _elem_put(gen, t, _nd)
        # A value of a dict nobody recorded the value type of is a word of
        # unknown kind (`_mark_unknown_dict_value`'s rule for `d[k]`, here
        # for `.get`): its truth value, its str() and its == have to ask
        # the runtime -- `not sym_info.get('c_parameters')` called an
        # empty list true. Only the MERGED result is marked: the presence
        # test above is on the raw word, where 0 means absent.
        if gimple_ctypes.TypeLattice.is_word(result_type) and not gen._dict_val_is_known(ov):
            gen._word_mark_dyn(t)
        return result_type, t
    if gimple_ctypes.TypeLattice.is_cstr(val_type):
        return 'char *', raw
    elif gimple_ctypes.TypeLattice.is_double(val_type):
        return 'double', raw
    elif (gimple_ctypes.TypeLattice.is_set(val_type) or gimple_ctypes.TypeLattice.is_dict(val_type)
          or gimple_ctypes.TypeLattice.is_list(val_type) or gimple_ctypes.TypeLattice.is_bytes(val_type)):
        t = gen._cast(val_type, raw)
        _nd = gen._dict_nested_val_types.get(ov)
        if _nd:
            if gimple_ctypes.TypeLattice.is_dict(val_type):
                gen._dict_val_types[t] = _nd
            else:
                _elem_put(gen, t, _nd)
        return val_type, t
    else:
        if not gen._dict_val_is_known(ov):
            gen._word_mark_dyn(raw)
        return 'int64_t', raw


def _ldm_fromkeys(gen, ov: str, args: list) -> tuple:
    """dict.fromkeys(keys[, value]): builds a dict from the key collection, tagging each slot with the value's kind (double, string, bool, None or int) so the stored bits read back as the right type.

    One arm of `_lower_dict_method`, which tests the condition and calls this."""
    _keys_t, _keys_v = gen.lower_expr(args[0])
    _keys_v = gen._materialize_as_list(_keys_t, _keys_v)
    _vkind = '4'
    _vval = '0'
    _vstr = gen._new_val('char *', '(char *)0')
    if len(args) > 1:
        _vt, _vv = gen.lower_expr(args[1])
        if gimple_ctypes.TypeLattice.is_double(_vt):
            _vkind = '1'
            _tmp = gen._new_val('int64_t', '0')
            gen._rt_void('memcpy', [f"&{_tmp}", f"&{_vv}", '8'])
            _vval = _tmp
        elif (gimple_ctypes.TypeLattice.is_str(_vt) or gimple_ctypes.TypeLattice.is_cstr(_vt)):
            _vkind = '2'
            _vval = gen._new_val('int64_t', f'(int64_t)(intptr_t){_vv}')
        elif isinstance(args[1], gimple_ctypes.NoneLiteral) or (
                isinstance(args[1], gimple_ctypes.IdentExpr)
                and args[1].name == 'None'):
            _vkind = '4'; _vval = '0'
        elif gimple_ctypes.TypeLattice.is_bool(_vt):
            _vkind = '3'; _vval = gen._cast('int64_t', _vv)
        else:
            _vkind = '0'; _vval = gen._cast('int64_t', _vv)
    t = gen._rt_call('MojoDict *', 'mojo_dict_fromkeys_on', [ov, _keys_v, f"{_vval}", _vkind, _vstr])
    return 'MojoDict *', t


def _ldm_values(gen, ov: str) -> tuple:
    """dict.values(): builds the value list and records the dict's value type on it, so element reads (and the repr walker) use the value's own kind instead of the int64_t default.

    One arm of `_lower_dict_method`, which tests the condition and calls this."""
    t = gen._rt_call('MojoList *', 'mojo_dict_values', [ov])
    # Carry the dict's VALUE type onto the value-list temp (mirrors
    # `keys()` recording 'char *') so `for v in d.values():` types `v`
    # from it instead of the int64_t default — without this a
    # `for sd in track_best.values()` over a dict of `StructDef *`
    # left `sd` boxed and every `sd.name` read a pointer-decimal.
    # Record int64_t EXPLICITLY too, not just the pointer-ish cases.
    # Leaving an int-valued dict's element type unset is what made
    # `z = {"a": 0}.values()` print `[None]`: with nothing recorded, the
    # repr walker hit its int-vs-pointer heuristic on the boxed 0. An
    # int list is an int list, and saying so is what every other
    # container lowering here does.
    _vt = gen._dict_val_of(ov)
    # A dict that RECORDED a struct repr shim is proof that its values are
    # not plain ints, so an `int64_t` answer here is the "cannot name this
    # value" default rather than a fact -- and recording it picks the INT
    # repr walker for a list whose elements the runtime is about to hand to
    # that struct's own shim (`mojo_dict_values` copies `d->val_repr` onto
    # the list it builds, the same bargain `mojo_list_inherit_kinds`
    # makes). Leaving the element type unrecorded instead is what routes
    # the read through `_list_repr_fn`'s generic walker, the one that asks
    # `mojo_list_repr_elem` per slot.
    #
    # Reachable, and measured both ways: `emit_dict_int_value_store`
    # records the shim from the value's own ctype, and a dict whose values
    # arrive through a comprehension append has no `_dict_val_types` entry
    # to name them. The literal case now names its struct values
    # (`dict_literal_val_ctype`), so `e = {"k": p}` records `P *` and this
    # guard does not fire for it -- but it is the same guard for the
    # comprehension-built dict, and without it `print(d.values())` renders
    # each element with `mojo_repr_int`, i.e. the struct's own pointer as a
    # decimal.
    if not (gimple_ctypes.TypeLattice.is_word(_vt) and gen._dict_val_repr.get(ov)) and _vt:
        _elem_put(gen, t, _vt)
    # A MIXED value domain ('mixed' / 'mixedbox' — disagreeing stores, or a
    # None store) is NOT one statically-known kind, and the runtime already
    # describes the result per slot: `mojo_dict_values` builds a kinds row
    # from the dict's per-slot kind bytes (`fire_runtime.c`). What was
    # missing is the CODEGEN half of that row: without the mark, every
    # element reader took the homogeneous int arm and read each slot with
    # the plain int accessor, so a None slot arrived as the bare 0 — the
    # same word as the integer 0 — and iteration could not tell them
    # apart. Measured (2026-12-15, dict-values None-kind loss; pinned by
    # test_dict_read_source_propagation.py Test 26):
    # `[v for v in d.values() if v is None]` over `{"a": 0, "b": None,
    # "c": 7}` printed `[]` where CPython prints `[None]`, the `is not
    # None` filter printed `[0, 0, 7]`, and the `for` statement over the
    # same list missed the None too. Marking the temp is how every
    # kinded-list reader (`_compr_list_loop`, `_gen_for_list`,
    # `loops_shared`) routes the element reads through the boxed/tagged
    # accessor and how `_list_repr_fn` picks the kinds walker for
    # `print(d.values())` — the same mark the `keys()` arm sets for a
    # runtime-kinded key domain (`_dict_key_list_elem`) and the `items()`
    # arm sets for every pair's value slot. Deliberately NOT for a
    # homogeneous domain: its single accessor is exact, and the
    # containers/19 (all-int scores) paths depend on it staying exact.
    if ginf._dict_val_mixed(gen, ov):
        gen._word_mark_slot_kinds(t)
    return 'MojoList *', t


def _ldm_update(gen, ov: str, args: list, kwargs: list) -> tuple:
    """dict.update(other[, **kw]): copies `other`'s entries into the receiver, then the
    keyword pairs.

    One arm of `_lower_dict_method`, which tests the condition and calls this."""
    gen._rt_void('mojo_frozendict_check_no_mut_method', [f"{ov}", '"update"'])
    # `d.update(x)` accepts a MAPPING (`d2`, or a builtin-`dict` subclass
    # instance's hidden `_data`) or a SEQUENCE OF PAIRS — `[("f", None)]`, a
    # tuple of pairs, `zip(a, b)`, all MojoLists here. The old arm lowered EVERY
    # `x` as a `MojoDict *` and copied it, so a list of pairs was refused at
    # codegen ("cannot coerce MojoList * to MojoDict *", containers/22's first
    # error) and `d.update(g=7)` dropped its keyword arguments entirely (the arm
    # required `args`, and the no-arg fallthrough never stored anything, so
    # `d["g"]` answered 0 / raised KeyError).
    ov_cast = gen._coerce_to_type('MojoDict *', 'MojoDict *', ov)
    if args:
        other_type, other_val = gen.lower_expr(args[0])
        _od_sub = gen._dict_subclass_of(other_type)
        if _od_sub:
            # `d1.update(d2)` where d2 is itself a builtin-`dict` subclass
            # instance — the real dict lives in its hidden `_data` field, not
            # at the struct pointer itself.
            other_val = gen._new_val('MojoDict *', f"{other_val}->_data")
            other_type = 'MojoDict *'
        if gimple_ctypes.TypeLattice.is_list(other_type):
            # A sequence of pairs goes to the runtime's kinds-aware pair walk
            # (`mojo_dict_update_pairs`): each pair's key domain and value slot
            # kind are properties of its own kinds row, which no static type at
            # this call site can name.
            gen._rt_void('mojo_dict_update_pairs', [ov_cast, other_val])
            # ...and that is exactly why the receiver's statically recorded
            # value type stops being evidence: `d = {"a": 1};
            # d.update([("b", 1.5)])` would keep reading `d["b"]` with the int
            # accessor. 'mixed' is the honest domain for "its slots carry their
            # own kinds", and it is what an UNOBSERVED dict already reads as.
            # 'mixedbox' is preserved rather than overwritten: it additionally
            # says a `None` was stored AS THE BOX (see `_dict_slot_none_is_box`).
            if gen._dict_val_types.get(ov) != ginf._DICT_VAL_MIXEDBOX_MARKER:
                gen._dict_val_types[ov] = ginf._DICT_VAL_MIXED_MARKER
        elif gimple_ctypes.TypeLattice.is_dict(other_type):
            other_val_cast = gen._coerce_to_type(other_type, 'MojoDict *', other_val)
            gen._rt_void('mojo_dict_update', [ov_cast, other_val_cast])
            # ...and the source's KEY DOMAIN, which `mojo_dict_update` carries at
            # run time (its entries keep their keykind/key object) but which the
            # codegen has to record too: without it a later `d.keys()` on the
            # receiver falls back to the runtime-kinded default and reads every
            # entry through the boxed accessor instead of the one its domain
            # allows.
            ginf._merge_dict_key_domain(gen, ov, _as_str(other_val))
            ginf._merge_dict_key_domain(gen, ov, _as_str(other_val_cast))
        elif gimple_ctypes.TypeLattice.is_generator(other_type):
            # A generator expression / generator call: drain it to the pair
            # list its yields spell (`_materialize_as_list`'s generator arm),
            # then the kinds-aware pair walk. A raw A3 handle has no runtime
            # registry entry, so the generic word dispatch could not drain it.
            _gpairs = gen._materialize_as_list(other_type, other_val)
            gen._rt_void('mojo_dict_update_pairs', [ov_cast, _gpairs])
            if gen._dict_val_types.get(ov) != ginf._DICT_VAL_MIXEDBOX_MARKER:
                gen._dict_val_types[ov] = ginf._DICT_VAL_MIXED_MARKER
        else:
            # Any OTHER argument is CPython's second update form: an iterable
            # of key/value pairs. The runtime dispatch decides
            # mapping-vs-iterable, because the same call site can be reached
            # with a word whose kind only the runtime knows. `mixed` for the
            # same reason as the list arm.
            other_val_word = gen._to_int64(other_type, other_val)
            gen._rt_void('mojo_dict_update_any', [ov_cast, other_val_word])
            if gen._dict_val_types.get(ov) != ginf._DICT_VAL_MIXEDBOX_MARKER:
                gen._dict_val_types[ov] = ginf._DICT_VAL_MIXED_MARKER
    for _kw_key, _kw_val in (kwargs or []):
        # `d.update(g=7)`: the SAME per-pair store the dict literal and
        # `dict(k=v)` use (`_emit_dict_pair_store`), so the key coercion and the
        # per-value-type setter dispatch stay in one place. The store's lowered
        # value type is fed back through `_join_dict_store` — the one store-side
        # writer — so a keyword value of a new kind makes the receiver 'mixed'
        # instead of leaving a stale concrete domain behind.
        _kw_vt = gen._emit_dict_pair_store(
            ov_cast,
            gimple_ctypes.StringLiteral(
                value=_kw_key,
                line=getattr(_kw_val, 'line', 0),
                col=getattr(_kw_val, 'col', 0)),
            _kw_val)
        if _kw_vt:
            gen._join_dict_store(ov, _kw_val, _kw_vt)
    return _mutator_none_value(gen)


def _gmm_dict_items_arm(gen, ov: str) -> tuple:
    """The items()/keys()/values() arms of a dict method call: answer the runtime view list for each.

    One arm of `_lower_dict_method`, which tests the condition and calls this."""
    # An INT-keyed dict takes the existing integer-key reader: its pair
    # slot 0 is the integer, and `_dict_items_int_keys` is what the pair
    # walkers consult for slot 0's accessor.
    if ginf._dict_key_int(gen, ov):
        t = gen._rt_call('MojoList *', 'mojo_dict_items_int', [ov])
        gen._dict_items_int_keys.add(t)
        gen._dict_items_val_elems[t] = gen._dict_val_of(ov)
        return 'MojoList *', t
    t = gen._rt_call('MojoList *', 'mojo_dict_items', [ov])
    # Record the dict's VALUE type on the item-list temp so the
    # for-loop tuple branch can read the (boxed) value slot with the
    # right accessor — the key slot is always a string (see
    # _dict_items_val_elems's docstring).
    gen._dict_items_val_elems[t] = gen._dict_val_of(ov)
    # A RUNTIME-KINDED key domain (mixed stores, a tuple key) means the
    # pair's slot 0 is not always a `char *`: the runtime records its kind
    # in the pair's kinds row, so the key slot must be read boxed — the
    # same marking the value slot already gets below, now also applied to
    # the key half (`_dict_items_mixed_keys` is what
    # `_tuple_unpack_slot_elems` consults for slot 0's C type).
    if ginf._dict_key_runtime_kinded(gen, ov):
        gen._dict_items_mixed_keys.add(t)
    # The pair's value slot carries its RUNTIME kind in the pair's kinds
    # row (mojo_dict_items sets it from the dict slot's setter): a loop
    # that unpacks the pair must read the value slot through the
    # kind-aware accessor, or a bool/None/double value prints as its raw
    # int word (True printed as 1, None as 0). Pairs are container slots,
    # so the pair ITSELF still reads raw (a container is never boxed by
    # mojo_list_get_boxed).
    gen._word_mark_slot_kinds(t)
    return 'MojoList *', t


def _lower_dict_method(gen, ov: str, method: str, args: list, kwargs: list = None) -> tuple:
    """Lower MojoDict * method calls."""
    args = expand_static_star_call_args(args)
    if method == 'keys':
        t = gen._rt_call('MojoList *', 'mojo_dict_keys', [ov])
        # The list holds key OBJECTS (see the runtime's `mojo_dict_keys`), so
        # its element type is the dict's KEY DOMAIN — not the `char *` this arm
        # used to record unconditionally. That single line is what made
        # `sorted(squares.keys())` sort the decimal spellings and print them
        # quoted (containers/15), and it is why the runtime half cannot land
        # alone.
        _ke, _kk = ginf._dict_key_list_elem(gen, ov)
        _elem_put(gen, t, _ke)
        if _kk:
            gen._word_mark_slot_kinds(t)
        return 'MojoList *', t
    if method == 'values':
        return _ldm_values(gen, ov)
    if method == 'items':
        return _gmm_dict_items_arm(gen, ov)
    if method == 'fromkeys' and args:
        return _ldm_fromkeys(gen, ov, args)
    if method == 'get' and args:
        return _ldm_get(gen, ov, args)
    if method == 'update':
        return _ldm_update(gen, ov, args, kwargs)
    if method == 'pop' and args:
        return _ldm_pop(gen, ov, args)
    if method in ('copy',):
        t = gen._rt_call('MojoDict *', 'mojo_dict_copy', [ov])
        gen._copy_dict_metadata(t, ov)
        return 'MojoDict *', t
    if method == 'clear':
        gen._rt_void('mojo_frozendict_check_no_mut_method', [f"{ov}", '"clear"'])
        gen._rt_void('mojo_dict_clear', [ov])
        return _mutator_none_value(gen)
    if method == 'setdefault' and args:
        return _ldm_setdefault(gen, ov, args)
    if method == 'popitem':
        gen._rt_void('mojo_frozendict_check_no_mut_method', [f"{ov}", '"popitem"'])
        t = gen._rt_call('MojoList *', 'mojo_dict_popitem', [ov])
        # The result is a (key, value) tuple pair. Give the unpacker the
        # per-slot types so `k, v = d.popitem()` reads each slot with the
        # right accessor (the same type decision the items() list metadata
        # encodes, but on this single pair). Mixed key/value domains keep
        # the runtime's per-slot kinds row as the truth.
        _int_key = ginf._dict_key_int(gen, ov)
        _mixed_key = ginf._dict_key_runtime_kinded(gen, ov)
        _mixed_val = ginf._dict_val_mixed(gen, ov)
        _val_elem = gen._dict_val_of(ov) or 'int64_t'
        if _mixed_key or _mixed_val:
            gen._word_mark_slot_kinds(t)
            gen._tuple_slot_types[t] = ['int64_t', 'int64_t']
        else:
            _kct = 'int64_t' if _int_key else 'char *'
            gen._tuple_slot_types[t] = [_kct, _val_elem]
        return 'MojoList *', t
    if method == '__setitem__':
        _dict = gen._cast('MojoDict *', f"{ov}")
        _isnull = gen._bool_not('MojoDict *', f"{_dict}")
        _bb_chk = gen._new_bb()
        _bb_raise = gen._new_bb()
        _bb_after = gen._new_bb()
        gen._cond_goto(_isnull, _bb_after, _bb_chk)
        gen._emit_label(_bb_chk)
        _frozen = gen._new_val('int', f"{_dict}->frozen")
        _is_frozen = gen._cmp(_frozen, '!=', '0')
        gen._cond_goto(_is_frozen, _bb_raise, _bb_after)
        gen._emit_label(_bb_raise)
        gen._rt_void('mojo_raise_type_error',
                     ['"\'frozendict\' object does not support item assignment"'])
        gen._emit_label(_bb_after)
        return _mutator_none_value(gen)
    if method == '__delitem__':
        _dict = gen._cast('MojoDict *', f"{ov}")
        _isnull = gen._bool_not('MojoDict *', f"{_dict}")
        _bb_chk = gen._new_bb()
        _bb_raise = gen._new_bb()
        _bb_after = gen._new_bb()
        gen._cond_goto(_isnull, _bb_after, _bb_chk)
        gen._emit_label(_bb_chk)
        _frozen = gen._new_val('int', f"{_dict}->frozen")
        _is_frozen = gen._cmp(_frozen, '!=', '0')
        gen._cond_goto(_is_frozen, _bb_raise, _bb_after)
        gen._emit_label(_bb_raise)
        gen._rt_void('mojo_raise_type_error',
                     ['"\'frozendict\' object does not support item deletion"'])
        gen._emit_label(_bb_after)
        return _mutator_none_value(gen)
    if method == '__or__' and args:
        ot2, ov2 = gen.lower_expr(args[0])
        if not gimple_ctypes.TypeLattice.is_dict(ot2):
            ov2 = gen._coerce_to_type(ot2, 'MojoDict *', ov2)
        t = gen._rt_call('MojoDict *', 'mojo_dict_union', [ov, ov2])
        if ov in gen._dict_val_types:
            gen._dict_val_types[t] = gen._dict_val_types[ov]
        # A union holds the keys of BOTH operands, so its key domain is the
        # join of the two (`_merge_dict_key_domain`).
        ginf._merge_dict_key_domain(gen, t, ov)
        ginf._merge_dict_key_domain(gen, t, ov2)
        return 'MojoDict *', t
    if method == '__ror__' and args:
        ot2, ov2 = gen.lower_expr(args[0])
        if not gimple_ctypes.TypeLattice.is_dict(ot2):
            ov2 = gen._coerce_to_type(ot2, 'MojoDict *', ov2)
        t = gen._rt_call('MojoDict *', 'mojo_dict_union', [ov2, ov])
        if ov in gen._dict_val_types:
            gen._dict_val_types[t] = gen._dict_val_types[ov]
        ginf._merge_dict_key_domain(gen, t, ov)
        ginf._merge_dict_key_domain(gen, t, ov2)
        return 'MojoDict *', t
    if method == '__ior__':
        gen._rt_void('mojo_frozendict_check_no_mut_method', [f"{ov}", '"__ior__"'])
        return 'MojoDict *', ov
    return 'int64_t', gen._new_val('int64_t', '0')


def _index_or_raise(gen, at, detail: str):
    """`index` = the family's find helper, raising ValueError on a miss.

    `at` is the find helper's result (-1 when absent); `detail` is the C
    string literal of the ValueError text CPython uses for that family.
    Every `index` arm (list, str, bytes) goes through here so the raise is
    one runtime function, mojo_index_or_raise, not three copies."""
    return gen._call_expr('int64_t', 'mojo_index_or_raise',
                          [('int64_t', at), ('char *', detail)])


def _module_global_list_receiver(gen, obj) -> str | None:
    """The module-global NAME a list method's receiver node reads, or None.

    Asks the same question a bare read does (`bare_global_read_plan`), so a
    `global seen` inside a function, where `var_types` also holds `seen`, is
    still the global. Such a read does not go through `_lie_global_window`,
    so its temp is absent from `_global_read_src`; the caller hands the name
    to `_lower_list_method` so `_refine_list_elem` can record the refinement
    where the next read looks. Membership-gated, not `.get`: on the
    self-hosted path a missing key reads back as 0."""
    if not isinstance(obj, gimple_ctypes.IdentExpr):
        return None
    name = obj.name
    if not bare_global_read_plan(gen, name)[0]:
        return None
    if name not in gen._global_var_types:
        return None
    if not gimple_ctypes.TypeLattice.is_list(gen._global_var_types[name]):
        return None
    return name


def _list_needle_as_elem_domain(gen, ov: str, arg_node, at, av):
    """The needle's (type, value) for a list `remove`/`index`/`count` arm,
    with the receiver's proven ELEMENT domain applied.

    A needle that arrives as a bare word variable (a coroutine-body
    parameter crosses the stack-switch ABI as an `int64_t` word) carries no
    static domain: lowered on its own it reads `int64_t`, and the arms
    below took the int compare — pointer identity against the char*
    slots, which misses every equal string. When the receiver's element
    type is proven `char *` (`gen._elem_types[ov]`, seeded from the
    call-site container contract), the word IS the char* bits, so the
    needle takes the str domain. Gated to a bare-identifier needle: a
    literal/expression needle keeps its own proven domain (an int literal
    needle over a str list must stay the int compare that raises, never a
    cast to a NULL char*)."""
    if (isinstance(arg_node, gimple_ctypes.IdentExpr)
            and gimple_ctypes.TypeLattice.is_int_word_or_voidp(at)
            and ov in gen._elem_types
            and gimple_ctypes.TypeLattice.is_cstr(gen._elem_types[ov])):
        return 'char *', gen._cast('char *', av)
    return at, av


def _is_mixed_slot_tuple(gen, av: str) -> bool:
    """Whether `av` is a tuple whose slots differ in C type. Its joined element
    type (`(name, [..], 3)` joins to `MojoList *`) describes no single slot, so
    it must not become the appended-to list's nested element type: a later
    `for a, b, c in lst` would declare every target with it."""
    if av not in gen._tuple_slot_types:
        return False
    slots: list = gen._tuple_slot_types[av]
    for i in range(1, len(slots)):
        if _gmm_as_str(slots[i]) != _gmm_as_str(slots[0]):
            return True
    return False


def _refine_list_elem(gen, ov: str, elem, recv_global=None) -> None:
    """Record `elem` as the element type of list receiver `ov` after an append.

    The ONE writer of an append's element refinement, so the append arms
    cannot drift. `ov` is a read-back temp when the list is a module global
    (`_lie_global_window`); the refinement must reach the NAME too, or the
    next read of the global (e.g. `print(seen)` after `seen.append('a')`)
    takes the store-time element type (`int64_t`) and prints the string
    pointers as integers. The name is reached through the temp's recorded
    source (`_global_read_src`), or through `recv_global` — the receiver
    AST node read as a module global (`_module_global_list_receiver`) —
    never by a bare name lookup, so a same-named local is untouched.

    The name write also reaches `gen._global_elem_types`, the table
    `_reset_func` reseeds `_elem_types` from at every function start and
    which is itself never reset: a refinement made inside a function
    (`global seen`; `seen.append('x')`) must survive that reset or a later
    module-level `print(seen)` takes the store-time snapshot and walks the
    strings as ints.
    """
    _elem_put(gen, ov, elem)
    _gname = recv_global
    # Membership-gated, not `.get`: on the self-hosted path a missing key reads
    # back as 0, which would be taken for a name.
    if _gname is None and ov in gen._global_read_src:
        _gname = gen._global_read_src[ov]
    if _gname is not None:
        _elem_put(gen, _gname, elem)
        gen._global_elem_types[_gname] = elem


def _mutator_none_value(gen):
    """The compiled convention for a mutator's value -- Python's `None`.

    The list/deque mutators (`append`/`extend`/`insert`/`appendleft`/
    `sort`/`reverse`/`clear`) answer the bare int 0 (the convention the
    `sort` arm documents: "shared with append/extend/reverse"). The temp
    is MARKED refs-none so both None consumers read it as the word
    convention says it is: `_lbt_boxed_none_compare`'s plain-int fold
    excludes refs-none words (unmarked, `l.sort() is None` folded False
    where CPython answers True -- params/39_sorted_copy_vs_inplace), and
    print/str spell the 0 `None` through `mojo_word_str_or_none` (the
    same fact a refs-only field read carries, stage 5c rule 1).

    The spelling is `int64_t`, the word's own C type, not the `int` the
    convention predates: a local bound from the result (`y = x.sort()`)
    is declared `int64_t`, and `_copy` carries the value facts only
    across a SAME-type store -- the `int` spelling made the store a
    cast and the mark died with the temp."""
    _mv = gen._new_val('int64_t', '0')
    gen._word_mark_refs_none(_mv)
    return 'int64_t', _mv


def _lower_list_method(gen, ov: str, method: str, args: list,
                       kwargs: list = None, recv_global=None) -> tuple:
    """Lower MojoList * method calls. `recv_global` is the module-global name
    the receiver reads, when it is one (see `_module_global_list_receiver`);
    every append arm's refinement goes through `_refine_list_elem` with it."""
    args = expand_static_star_call_args(args)
    # list.insert(i, v) (BUG-2026-023 residual, box.3d/game's
    # FileSystem.current_dir_path): previously UNHANDLED — the unknown-method
    # fallback silently dropped the whole call, so `path_parts.insert(0,
    # name)` never stored anything and every built path stayed "/". Lower to
    # the runtime's typed insert helpers; element type comes from the same
    # _elem_of tracking every other list method uses.
    # collections.deque methods on the MojoList * representation
    # (“COMPILE_FAIL: asyncio/queues.py” gap 2): a deque field
    # (`self._getters = deque()`) is typed MojoList *, and asyncio
    # round-trips Future handles through popleft/append/appendleft.
    if method == 'popleft' and not args:
        _z = gen._new_val('int', '0')
        _z64 = gen._cast('int64_t', _z)
        raw = gen._call_expr('int64_t', 'mojo_list_pop_at',
                             [('MojoList *', ov), ('int64_t', _z64)])
        elem = gen._elem_of(ov)
        if gimple_ctypes.TypeLattice.list_suffix(elem) == 'str':
            return 'char *', gen._cast('char *', raw)
        return 'int64_t', raw
    if method == 'appendleft' and args:
        at, av = gen.lower_expr(args[0])
        nv = gen._to_int64(at, av)
        _z = gen._new_val('int', '0')
        _z64 = gen._cast('int64_t', _z)
        gen._emit_call('void', '', 'mojo_list_insert_int',
                       [('MojoList *', ov), ('int64_t', _z64), ('int64_t', nv)])
        if gimple_ctypes.TypeLattice.ends_in_star(at) and ov in gen._struct_field_owners:
            for _sn, _fn in gen._struct_field_owners[ov]:
                gen._field_elem_types.setdefault(_sn, {})[_fn] = at
        return _mutator_none_value(gen)
    if method == 'insert' and len(args) >= 2:
        it, iv_ = gen.lower_expr(args[0])
        at, av = gen.lower_expr(args[1])
        idx64 = gen._new_val('int64_t', f"(int64_t) {iv_}")
        elem = gen._elem_of(ov)
        if gimple_ctypes.is_opt_box(elem):
            at, av = elem, gen._coerce_to_type(at, elem, av)
        # The insert flavour follows the VALUE's kind, exactly as the
        # subscript store's does (`_list_store_decision` in emit_stmts):
        # choosing it from the list's element type truncated a double
        # inserted into an all-int list to its int part under kind 'i',
        # and stored a string's pointer as an int word. A value whose
        # kind only its word carries takes `mojo_list_insert_word`.
        from mojo.backend_gimple.emit_stmts import _list_store_suffix, _note_list_store_kinds
        suf = _list_store_suffix(gen, at, elem, av)
        ev_cast = gen._cast_for_list(at, av, suf)
        _note_list_store_kinds(gen, ov, elem, at, av, suf)
        _vt = 'double' if gimple_ctypes.TypeLattice.is_double(suf) else 'char *' if suf == 'str' else 'int64_t'
        gen._emit_call('void', '', f'mojo_list_insert_{suf}',
                       [('MojoList *', ov), ('int64_t', idx64), (_vt, ev_cast)])
        return _mutator_none_value(gen)
    if method == 'append' and args:
        at, av = gen.lower_expr(args[0])
        _opt_elem = gen._elem_of(ov)
        if gimple_ctypes.is_opt_box(_opt_elem):
            _cell = gen._coerce_to_type(at, _opt_elem, av)
            gen._emit_call('void', '', 'mojo_list_append_int',
                           [('MojoList *', ov), ('int64_t', gen._cast('int64_t', _cell))])
            return _mutator_none_value(gen)
        # A literal `None` appended beside other kinds is the shared None box,
        # under its own slot kind; otherwise `[1, 2].append(None)` stored the
        # integer 0 and printed `[1, 2, 0]` (flow/34_none_then_list).
        if gen._is_none_literal(args[0]):
            _nw = gen._call_expr('int64_t', 'mojo_box_none', [])
            gen._emit_call('void', '', 'mojo_list_append_word',
                           [('MojoList *', ov), ('int64_t', _nw)])
            gen._word_mark_slot_kinds(ov)
            ginf.note_field_slot_kinds(gen, ov)
            return _mutator_none_value(gen)
        # A real Python `str[i]` result is itself a 1-character STRING
        # (not a scalar) — this compiler's `char` representation for it
        # (see mojo_str_char_at) breaks that invariant, so `.append(c)`
        # must still store a real string, not raw ASCII (mojo_list_append_int
        # would silently turn a `list[str]` accumulator into a list of
        # ints; a later `"".join(buf)` then reads each "string" as a
        # garbage pointer at its numeric value — e.g. crashing at address
        # 0x20 for a space). `at == 'char'` catches a direct `s[i]` call
        # result; `self._actual_types.get(av) == 'char'` catches reading it
        # back through a named variable whose declared type was widened to
        # int64_t by joining with other assignment sites in the same
        # function (see the AssignStmt fix tracking this). Found via
        # fire_compiler.py's own `_split_on_separators`'s `c = s[i]` then
        # `buf.append(c)` / `"".join(buf)`.
        if gimple_ctypes.TypeLattice.is_char(at) or gimple_ctypes.TypeLattice.is_char(gen._actual_types.get(av)):
            cv = av if gimple_ctypes.TypeLattice.is_char(at) else gen._cast('char', av)
            av = gen._call_expr('char *', 'mojo_char_to_str', [('char', cv)])
            at = 'char *'
        if gimple_ctypes.TypeLattice.is_cstr(at):
            if gen._word_has_slot_kinds(ov):
                # A list that already carries a per-slot kinds row (a bool or
                # float append created one) must record this slot too, or the
                # kinds-aware repr reads it with the int fallback and prints the
                # string pointer as a decimal. The plain helper only updates
                # the static element type, which is not what that repr reads.
                _prior = gimple_ctypes.TypeLattice.slot_kind_byte(
                    gen._elem_types.get(ov) or 'int64_t')
                gen._emit_call('void', '', 'mojo_list_append_kinded',
                               [('MojoList *', ov),
                                ('int64_t', gen._coerce_to_type('char *', 'int64_t', av)),
                                ('char', "'p'"), ('char', "'" + _prior + "'")])
            else:
                gen._emit_call('void', '', 'mojo_list_append_str', [('MojoList *', ov), ('char *', av)])
            _refine_list_elem(gen, ov, 'char *', recv_global)
            # Propagate _field_elem_types for char * append (was missing
            # — the str path had no propagation, only the int path did).
            if ov in gen._struct_field_owners:
                for _sn, _fn in gen._struct_field_owners[ov]:
                    if _sn not in gen._field_elem_types:
                        gen._field_elem_types[_sn] = {}
                    gen._field_elem_types[_sn][_fn] = 'char *'
        elif gimple_ctypes.TypeLattice.is_double(at):
            # A float is not an int: stored through the int64_t slot below it
            # is converted by C (2.5 -> 2), so the element read back is the
            # truncated int. Store the double's bits under the 'd' kind, and
            # record the list's static kind for the slots already present
            # (`prior`: a str list's are 'p', an int list's or an empty list's
            # are 'i'), so the per-slot kinds row describes every element.
            # The list is kind-mixed from here on, so it takes the same
            # per-slot compare path a mixed literal does (`_maybe_kinds_vals`).
            _prior = gimple_ctypes.TypeLattice.slot_kind_byte(
                gen._elem_types.get(ov) or 'int64_t')
            gen._emit_call('void', '', 'mojo_list_append_double_kinded',
                           [('MojoList *', ov), ('double', av), ('char', "'" + _prior + "'")])
            gen._word_mark_slot_kinds(ov)
            ginf.note_field_slot_kinds(gen, ov)
            # Widen the recorded element type to `double` when the list is
            # still int-typed -- the `int64_t` an empty literal pins through
            # `_infer_list_elem_type`, or no record at all. Without this a
            # later `1 in ds` (for `ds = []; ds.append(1.0)`) reads the
            # recorded int64_t element type, picks the int view, and
            # word-compares the needle against the slot's double bits
            # (CODEGEN_empty_list_pins_int_elem_then_append_double); the
            # float needle survived only because it falls to the per-slot
            # mixed compare. This is the same widening `extend` already does
            # (`xs = [1, 2]; xs.extend([3.5])`).
            #
            # Gated on the int pin because a list positively recorded as
            # another kind (a str list's `char *`, a struct pointer list)
            # must keep that record: the kinds row above already describes
            # this slot as 'd', and the membership arm's per-slot helpers
            # compare each slot in its own domain, whereas recording
            # `double` over a str list would send a str needle to the
            # double suffix. A later int append does not re-refine (the int
            # arm records no element type), so an int appended afterwards
            # keeps the double record and the kinds row carries its 'i'
            # slot -- `1 in ds` still answers through the double-list
            # per-slot compare, as `extend`'s widened lists already do.
            if ov not in gen._elem_types:
                _widen_to_double = True
            else:
                _cur_elem = gen._elem_types[ov]
                _widen_to_double = (
                    gimple_ctypes.TypeLattice.is_unsolved(_cur_elem)
                    or gimple_ctypes.TypeLattice.is_int_word_or_bool(_cur_elem))
            if _widen_to_double:
                _refine_list_elem(gen, ov, 'double', recv_global)
                if ov in gen._struct_field_owners:
                    for _sn, _fn in gen._struct_field_owners[ov]:
                        if _sn not in gen._field_elem_types:
                            gen._field_elem_types[_sn] = {}
                        gen._field_elem_types[_sn][_fn] = 'double'
        elif gimple_exprtypes.is_python_bool_expr(gen, args[0]):
            # A Python bool is the same 0/1 word as an int (`_Bool` lowers to
            # `int`), so the value alone cannot tell the printer which spelling
            # it wants. The append site is the last place that CAN tell — the
            # expression is still in hand — and it pushes the slot under
            # MOJO_KIND_BOOL, exactly as `_list_literal_slot_kind` does for a
            # literal's slot. Without it `[True]` printed `[1]` when the list
            # was built `e = []; e.append(True)` rather than spelled as a
            # literal. `prior` describes the slots already present, like the
            # double path above: a bool appended to a list of ints must not make
            # those ints render as bools.
            _prior = gimple_ctypes.TypeLattice.slot_kind_byte(
                gen._elem_types.get(ov) or 'int64_t')
            if (gimple_ctypes.TypeLattice.is_c_int(at) or gimple_ctypes.TypeLattice.is_bool(at)):
                av = gen._coerce_to_type(at, 'int64_t', av)
                at = 'int64_t'
            gen._emit_call('void', '', 'mojo_list_append_kinded',
                           [('MojoList *', ov), ('int64_t', av),
                            ('char', "'b'"), ('char', "'" + _prior + "'")])
            gen._word_mark_slot_kinds(ov)
            ginf.note_field_slot_kinds(gen, ov)
        else:
            # Coerce a bare `int`/`_Bool` literal to `int64_t` HERE rather
            # than leaving it to `_emit_call`'s param-type lookup: in the
            # self-hosted compiler `_KNOWN_SIGS` is an empty dict and
            # `mojo_list_append_int` has no `func_param_types` entry, so
            # `_emit_call` skipped the widening and emitted `append_int(l, 4)`
            # instead of the `(int64_t)4` temp the Python reference builds
            # (byte-parity drift on `list_append`). `mojo_list_append_int`'s
            # 2nd param is always int64_t, so this is unconditionally correct.
            if gimple_ctypes.TypeLattice.is_word(at) and gen._word_is_struct_union(av):
                # A RAW struct pointer of one of several unrelated struct types
                # (`funcs_shared.returns_struct_union`): a plain slot with NO
                # kind row and no recorded element type. The int kind the arm
                # below writes made `repr` of the list print addresses (stage2's
                # `.ast`), and no single element type is true; the generic list
                # walker dispatches each element on its own type tag.
                gen._emit_call('void', '', 'mojo_list_append_int',
                               [('MojoList *', ov), ('int64_t', av)])
                # `void *`, overriding the `int64_t` an empty `[]` literal
                # starts with: a typed integer element table sends `repr` of
                # the list to `mojo_repr_list_ints`; `void *` falls to the
                # generic `_mojo_repr_list`.
                _refine_list_elem(gen, ov, 'void *', recv_global)
                # The list's own element repr wins over every slot kind at the
                # runtime's list walker (`mojo_repr_list_kinds`): without it a
                # plain slot prints through `mojo_repr_int`, which cannot
                # dispatch on a struct's type tag. The generic walker handles a
                # struct, a nested list/dict and `None` (0), exactly the union.
                gen._emit_call('void', '', 'mojo_list_set_elem_repr',
                               [('MojoList *', ov),
                                ('void *', ginf.elem_repr_operand(gen, '_mojo_generic_elem_repr'))])
            elif gimple_ctypes.TypeLattice.is_word(at) and ginf.is_box_word_expr(gen, args[0], av):
                # A TAGGED word -- the loop variable of a generator whose yields
                # are mixed kinds (`for v in g(): out.append(v)`). Append it under
                # the kind it carries (a None box as a None slot, a float as a
                # double, ...) rather than as a raw int, which would store the
                # box's address. Same helper the comprehension and generator-
                # iteration sites use (`mojo_list_append_word`).
                gen._emit_call('void', '', 'mojo_list_append_word',
                               [('MojoList *', ov), ('int64_t', av)])
                gen._word_mark_slot_kinds(ov)
                ginf.note_field_slot_kinds(gen, ov)
            else:
                # A pointer element on a list that already carries a kinds row
                # must extend that row, or the kinds-aware repr reads the slot
                # with the int fallback and prints a pointer decimal. The row is
                # created by a bool/float append (the two kinds the static
                # element type cannot express); a struct pointer maps to the
                # int fallback and needs no byte of its own.
                _ptr_elem = at
                if not gimple_ctypes.TypeLattice.ends_in_star(_ptr_elem):
                    _ptr_elem = gen._actual_types.get(_gmm_as_str(av), at)
                _row_kind = ''
                if gimple_ctypes.TypeLattice.ends_in_star(_ptr_elem):
                    _row_kind = gimple_ctypes.TypeLattice.slot_kind_byte(_ptr_elem)
                if _row_kind not in ('', 'i'):
                    # A container/str element makes the list heterogeneous
                    # even when no static kinds row was recorded yet: a list
                    # built by `nums = [1, 2]; nums += [3]` then
                    # `nums.append([])` has a RUNTIME row ('iii') the static
                    # mark never saw, and the appended slot must extend it or
                    # the repr printed the nested list's address
                    # (containers/07). `append_kinded` creates/extends the
                    # row, and the two marks make the repr ask the value's
                    # own row (`_RUNTIME_KINDED_ROW`) instead of the typed int
                    # walker.
                    _prior = gimple_ctypes.TypeLattice.slot_kind_byte(
                        gen._elem_types.get(ov) or 'int64_t')
                    gen._emit_call('void', '', 'mojo_list_append_kinded',
                                   [('MojoList *', ov),
                                    ('int64_t', gen._coerce_to_type(_ptr_elem, 'int64_t', av)),
                                    ('char', "'" + _row_kind + "'"),
                                    ('char', "'" + _prior + "'")])
                    ginf.mark_runtime_kinded_container(gen, ov)
                    ginf.note_field_slot_kinds(gen, ov)
                else:
                    # A value whose static type is a non-word fixed-width
                    # integer (uint64_t &c.) is a PLAIN word by its C type --
                    # no 'v' box can be held in it -- so its append may take
                    # the inlinable mojo_list_append_int_fast, which stores
                    # in the caller's TU when the list has capacity, no
                    # kinds row and no tuple marker, and defers to
                    # mojo_list_append_int for every other shape (row
                    # extension, tuple refusal, growth). Captured HERE,
                    # before the c_int/_Bool coercion below retypes `at` to
                    # the word: word-typed values keep the kinded arm (an
                    # int64_t word may be a box). Mirrors the bit_count
                    # guard's non-word arm (_INT_TYPE_INFO).
                    _append_fw_plain = (_elem_name(at) in _INT_TYPE_INFO
                                        and not gimple_ctypes.TypeLattice.is_int_word(at))
                    if (gimple_ctypes.TypeLattice.is_c_int(at) or gimple_ctypes.TypeLattice.is_bool(at)):
                        av = gen._coerce_to_type(at, 'int64_t', av)
                        at = 'int64_t'
                    # Stage 5c: an INT element records its slot kind too. An
                    # unkinded list is rendered by the generic walker, which
                    # answers `None` for a zero word (it cannot tell an int 0
                    # from a boxed None), so `row = []; row.append(0)` inside
                    # `grid.append(row)` printed `[[None, 1, ...]]`. The row is
                    # the runtime's private amortised kinds buffer
                    # (`_list_word_push`), and `prior` describes the slots an
                    # existing row does not (an int list's are 'i').
                    if gimple_ctypes.TypeLattice.is_int_word(at):
                        _prior_i = gimple_ctypes.TypeLattice.slot_kind_byte(
                            gen._elem_types.get(ov) or 'int64_t')
                        gen._emit_call('void', '', 'mojo_list_append_kinded',
                                       [('MojoList *', ov), ('int64_t', av),
                                        ('char', "'i'"),
                                        ('char', "'" + _prior_i + "'")])
                        gen._word_mark_slot_kinds(ov)
                        ginf.note_field_slot_kinds(gen, ov)
                    elif _append_fw_plain:
                        # Explicit int64_t coercion, as the c_int arm above:
                        # the self-hosted compiler has no sig entry to widen
                        # by (see that arm's comment).
                        gen._emit_call('void', '', 'mojo_list_append_int_fast',
                                       [('MojoList *', ov),
                                        ('int64_t', gen._coerce_to_type(at, 'int64_t', av))])
                    else:
                        gen._emit_call('void', '', 'mojo_list_append_int', [('MojoList *', ov), (at, av)])
            # If the appended value was a list literal, record its element type
            # as the container's nested element type so that later `container[i][j]`
            # reads with the right accessor (mojo_list_get_double_checked instead
            # of mojo_word_subscript).  Without this, grid.append([1.0, 2.0]) leaves
            # grid[0][0] reading through the int accessor and returning raw int bits.
            if (gimple_ctypes.TypeLattice.is_list(at) and av in gen._elem_types
                    and not _is_mixed_slot_tuple(gen, av)):
                gen._nested_elem_types[ov] = _elem_name(gen._elem_types[av])
            # Per-slot tuple types of the appended element (see
            # `note_elem_tuple_slots`): agree-or-drop across appends.
            ginf.note_elem_tuple_slots(gen, ov, av)
            # A CALLABLE appended to a list, so a later `lst[0](...)` can
            # dispatch. The list literal records through the same helper (see
            # `_lower_list_literal`), and this is the `append` half: without
            # it a list built one element at a time -- the shape every
            # dispatch table assembled in a loop has -- was still stubbed, so
            # the table's key would depend on whether the list was written
            # `[f]` or `[]; .append(f)`. A non-callable element is a no-op
            # inside the helper.
            gen._note_container_callable_ret(ov, av, at, args[0])
            # An argument whose pointer type exists only because an enclosing
            # `isinstance(x, Struct)` guard NARROWED it says nothing about the
            # list: `if isinstance(_s, TryStmt): out.append(_s)` / `else:
            # out.append(_s)` appends two different static types of the SAME
            # heterogeneous value, and recording the narrowed one typed the whole
            # list `TryStmt *` -- so `stmts = out` (gen_module_impl's
            # `_try_replaced`) made every later `for s in stmts` declare `s` as a
            # `TryStmt *`, and `s.body` on a FunctionDef read the NAME. The
            # narrowed type holds in the branch, not in the container.
            _arg_narrowed = (gen._narrow_key_for_expr(args[0])
                             in getattr(gen, '_narrowed_exprs', {}))
            if (not _arg_narrowed) and (gimple_ctypes.TypeLattice.ends_in_star(at) or (gimple_ctypes.TypeLattice.is_word(at) and av in gen._actual_types and gimple_ctypes.TypeLattice.ends_in_star(gen._actual_types[av]))):
                actual_elem = gen._actual_types.get(_gmm_as_str(av), at)
                _refine_list_elem(gen, ov, actual_elem, recv_global)
                if (gimple_ctypes.TypeLattice.is_list(actual_elem) and av in gen._elem_types
                        and not _is_mixed_slot_tuple(gen, av)):
                    gen._nested_elem_types[ov] = _elem_name(gen._elem_types[av])
                ginf.note_elem_tuple_slots(gen, ov, av)
                # Propagate to _field_elem_types when ov originated from a
                # struct field (e.g. self.errors / self.blocks). The
                # field-access read path in _lower_MemberExpr checks
                # _field_elem_types to recover element type info when the
                # list is read back later (possibly from a different
                # function/module entirely). This must fire for ANY
                # pointer-typed element (a plain struct pointer like
                # `Block *`, not just the nested-list `MojoList *` case
                # above) — previously this was nested inside the
                # `actual_elem == 'MojoList *'` check, so appending a
                # struct instance (e.g. `self.blocks.append(Block())`)
                # never recorded the element type, and a later read of
                # that field elsewhere fell back to opaque int64_t and
                # runtime dynamic-dispatch getattr instead of a direct
                # `->block_type` field access (AttributeError: block_type
                # in dlopen'd dylibs — box.3d/game's
                # DYLIB_dlopen_extern_fn_attributeerror.md).
                if ov in gen._struct_field_owners:
                    for _sn, _fn in gen._struct_field_owners[ov]:
                        if _sn not in gen._field_elem_types:
                            gen._field_elem_types[_sn] = {}
                        gen._field_elem_types[_sn][_fn] = actual_elem
        return _mutator_none_value(gen)
    if method == 'extend' and args:
        at, av = gen.lower_expr(args[0])
        # `mojo_list_extend` copies the elements out of its source, so a source
        # that is a fresh container (`l.extend([10, 20])`, `l.extend(s.split())`)
        # is dead once it returns.
        _ext_fresh = gimple_ctypes.TypeLattice.is_list(at) and gen._is_fresh_container_operand(args[0], av)
        # Remembered BEFORE the `char *` source is converted below: the fold
        # question at the end of this arm asks whether the source's slots can
        # mix kinds, and a string's characters are 'p' slots whatever the
        # converted `MojoList *` temp says about itself.
        _ext_src_str = gimple_ctypes.TypeLattice.is_cstr(at)
        if gimple_ctypes.TypeLattice.is_cstr(at):
            # `list.extend("ab")` appends the string's CHARACTERS (each a
            # one-character string). `mojo_list_extend` is declared to take a
            # `MojoList *`, so passing the `char *` straight through read a
            # list header out of the string and SIGSEGV'd
            # (`containers/07_list_append_extend`). `mojo_str_chars` is the
            # runtime's own "iterate this string" answer, already used by the
            # `[*s]` spread for the same reason.
            _ext_chars = gen._new_temp('MojoList *')
            gen._emit_call('MojoList *', _ext_chars, 'mojo_str_chars', [('char *', av)])
            at, av = 'MojoList *', _ext_chars
            _ext_fresh = True
        gen._emit_call('void', '', 'mojo_list_extend', [('MojoList *', ov), (at, av)])
        if _ext_fresh:
            gen._free_fresh_container(av, 'MojoList *')
        # Folding the source's slots in can leave the destination holding
        # slots its one static element type cannot describe: the runtime
        # copies each slot under the kind THAT slot has, so a double folded
        # onto an all-int list gives the result a kinds row while the
        # codegen side still answers one accessor for every read --
        # `xs = [1, 2]; xs.extend([3.5]); print(xs[0])` read the int slot
        # through the double accessor (5e-324) while `print(xs)` was already
        # correct. Mark the destination the way the append arm marks a
        # kind-mixing append (`_word_mark_slot_kinds` + the field note), so
        # later subscript reads ask the runtime row (`_ls_list`'s boxed
        # arm). Computed BEFORE the `_elem_put` below widens the
        # destination's element type to the source's: the widened type is
        # the answer that is wrong for the destination's own slots. A
        # string source is the same fold with the kinds known -- its
        # characters are 'p' slots -- so the mark fires unless the
        # destination is already a string list.
        _dst_elem = None
        if ov in gen._elem_types:
            _dst_elem = gen._elem_types[ov]
        if (ginf.fold_kinds_may_mix(gen, ov, av)
                or (_ext_src_str and not (_dst_elem is not None
                                          and gimple_ctypes.TypeLattice.is_cstr(_dst_elem)))):
            gen._word_mark_slot_kinds(ov)
            ginf.note_field_slot_kinds(gen, ov)
        if gimple_ctypes.TypeLattice.is_list(at) and av in gen._elem_types:
            _elem_put(gen, ov, gen._elem_types[av])
            if av in gen._nested_elem_types:
                gen._nested_elem_types[ov] = gen._nested_elem_types[av]
        return _mutator_none_value(gen)
    if method == 'pop':
        # Was `mojo_list_pop(ov)` unconditionally — any index argument
        # (e.g. `argv.pop(1)`, removing a specific element, not the
        # last) was silently ignored; always popped the last element.
        if args:
            idx_type, idx_v = gen.lower_expr(args[0])
            idx64 = ginf.index_int64(gen, idx_v)
        else:
            # GIMPLE rejects a bare `(int64_t)-1` initializer directly
            # ("non-trivial conversion in integer_cst") — needs the
            # int-then-cast two-step used elsewhere in this file.
            neg1 = gen._new_val('int', '-1')
            idx64 = gen._cast('int64_t', neg1)
        if gen._word_has_slot_kinds(ov):
            # The list describes its own slots (a bool/None/str element beside
            # ints), so the popped value must carry its kind out: the raw
            # accessor answers the slot word, and a None/bool box's payload 0
            # then printed as the integer 0.
            t = gen._call_expr('int64_t', 'mojo_list_pop_at_boxed',
                               [('MojoList *', ov), ('int64_t', idx64)])
            gen._word_mark_boxed(t)
            return 'int64_t', t
        raw = gen._call_expr('int64_t', 'mojo_list_pop_at', [('MojoList *', ov), ('int64_t', idx64)])
        elem = gen._elem_of(ov)
        suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, ov))
        if suf == 'str':
            t = gen._cast('char *', raw)
            return 'char *', t
        return 'int64_t', raw
    if method == 'sort':
        # Was `mojo_list_sort(ov)` — and THAT was a no-op stub in the runtime
        # (`{ (void)l; }`), so `l.sort()` returned the list in its original
        # order with exit 0 and said nothing. The two spellings of one
        # operation disagreed: `sorted(l)` was right, `l.sort(); x = l` was
        # silently wrong.
        #
        # A MojoList slot is a raw int64_t, so the runtime cannot tell a
        # number from a pointer and needs to be TOLD: `gen._elem_of(ov)` is
        # this backend's element-type inference for the receiver, and
        # TypeLattice.slot_kind_byte turns it into the one byte-per-slot
        # alphabet mojo_list_set_kinds already uses. It is threaded through as
        # an argument rather than left to the runtime's guess, exactly as
        # _lower_builtin_sorted picks mojo_list_sorted_str over mojo_sorted for
        # the same reason. 0 (`MOJO_KIND_INT` is 'i', so pass 0) means "I do
        # not know", and the runtime then consults the per-slot kinds side
        # table and its own discriminator before deciding.
        _skind = '0'
        _elem = gen._elem_of(ov)
        if not gimple_ctypes.TypeLattice.is_word(_elem) or gen._elem_types.get(ov):
            # A recorded element type — including a recorded `int64_t`, which
            # is a real answer for a list of ints. `TypeLattice.slot_kind_byte`
            # is the shared element-type -> alphabet-byte mapping (the same one
            # a list literal's per-slot kinds are built from).
            _b = gimple_ctypes.TypeLattice.slot_kind_byte(_elem)
            _skind = gimple_ctypes.TypeLattice.slot_kind_const(_b)
        # else: nothing recorded at all, and `_elem_of`'s 'int64_t' is its
        # ABSENCE answer rather than a fact. Pass 0 — "I do not know" — and
        # let the runtime consult the per-slot kinds side table and its own
        # discriminator before deciding, rather than committing this call site
        # to a type it has no evidence for.
        # A list of `.items()` pairs orders by the pair (container compare),
        # whatever its element record says: `items = list(d.items()); items.sort()`
        # recorded no element type and sorted the pair POINTERS (kind 0).
        _pair_kind = ginf.dict_items_sort_kind(gen, ov)
        if _pair_kind is not None:
            _skind = _pair_kind
        # `key=` / `reverse=` are real Python ordering options that used to be
        # dropped on the floor here too (`l.sort(key=f)` sorted as if neither
        # were given). The key list is built by the SAME builder sorted()'s
        # lowering uses, and the runtime orders by it in place.
        _key_expr = None
        _reverse = False
        for _k, _v in (kwargs or []):
            if _k == 'key':
                _key_expr = _v
            elif _k == 'reverse':
                _reverse = not (isinstance(_v, gimple_ctypes.BoolLiteral)
                                and not _v.value)
        _keys_val = 'NULL'
        if _key_expr is not None:
            _keys_val = gen._build_sort_keys(ov, _elem, _key_expr)
            # The KEYS are what get compared, so the kind argument describes
            # them, not the elements (the same split mojo_sorted_by_keys
            # makes). Its own recorded type is the one the builder just
            # appended with.
            _kb = gimple_ctypes.TypeLattice.slot_kind_byte(
                gen._elem_of(_keys_val))
            _skind = gimple_ctypes.TypeLattice.slot_kind_const(_kb)
        # The `keys` argument, materialized into a LOCAL rather than
        # written inline at the call.
        #
        # Two gimple-strict-mode rules bite here, and neither fires in an
        # ordinary C body — which is why the module-level-FUNCTION spelling
        # of this call has always compiled and the METHOD spelling never
        # has (a method body is `void __GIMPLE <Struct>_<method> (...)`,
        # where GCC's gimple frontend parses the text itself):
        #
        #   1. `NULL` is a preprocessor MACRO, not a gimple expression, so
        #      it cannot appear as a call operand at all.
        #   2. A cast EXPRESSION cannot appear inline as a call operand
        #      either — `(MojoList *)0` is rejected just as hard, which is
        #      why the obvious "swap NULL for a typed null" fix is not one.
        #
        # Both are shown by a ten-line standalone probe (a `__GIMPLE`
        # function calling `mojo_list_sort` with each spelling in turn):
        # only the form that puts a value in a local first compiles.
        #
        # `_build_sort_keys`'s own no-key answer stays the literal text
        # `NULL` — both of ITS callers test for that exact string, so the
        # sentinel is unchanged and only the emitted text differs.
        _keys_arg = _keys_val
        if _keys_arg == 'NULL':
            _keys_null = gen._new_val('MojoList *', '(MojoList *)0')
            _keys_arg = _keys_null
        gen._emit_call('void', '', 'mojo_list_sort',
                       [('MojoList *', ov), ('int', _skind),
                        ('int', '1' if _reverse else '0'),
                        ('MojoList *', _keys_arg)])
        # Python's list.sort() returns None; the compiled path's convention for
        # a mutator's value is int 0 (shared with append/extend/reverse) --
        # marked refs-none by `_mutator_none_value` so the None question keeps
        # the word compare (see its docstring).
        return _mutator_none_value(gen)
    if method in ('reverse', 'clear'):
        gen._rt_void(f"mojo_list_{method}", [ov])
        return _mutator_none_value(gen)
    if method == 'copy':
        return 'MojoList *', gen._rt_call('MojoList *', 'mojo_list_copy', [ov])
    if method == 'remove' and args:
        if _is_none_literal(args[0]):
            # `l.remove(None)` scans the kinds row: the None slot is 'n', and
            # the int 0 that shares its word is not it.
            return gen._void_call('mojo_list_remove_none', [('MojoList *', ov)])
        at, av = gen.lower_expr(args[0])
        at, av = _list_needle_as_elem_domain(gen, ov, args[0], at, av)
        if (gimple_ctypes.TypeLattice.is_list(at)
                or gimple_ctypes.TypeLattice.is_dict(at)
                or gimple_ctypes.TypeLattice.is_set(at)):
            _nv = gen._to_int64(at, av)
            return gen._void_call('mojo_list_remove_value',
                                  [('MojoList *', ov), ('int64_t', _nv)])
        if gimple_ctypes.TypeLattice.is_cstr(at):
            return gen._void_call('mojo_list_remove_str', [('MojoList *', ov), ('char *', av)])
        if gimple_ctypes.TypeLattice.is_double(at) or gimple_ctypes.TypeLattice.is_c_float(at):
            # A float needle keeps its double domain: as an int64_t it was
            # truncated (`c.remove(2.5)` removed 2, or raised ValueError).
            return gen._void_call('mojo_list_remove_double', [('MojoList *', ov), ('double', av)])
        return gen._void_call('mojo_list_remove_int', [('MojoList *', ov), (at, av)])
    if method == 'index' and args:
        # Every domain below answers the find helper's -1 on a miss, and
        # CPython's list.index RAISES ValueError there; _index_or_raise turns
        # the -1 into that raise (`x not in list`), so a missing needle is an
        # exception rather than a silent -1.
        _LIST_MISS = '"list.index(x): x not in list"'
        if _is_none_literal(args[0]):
            # The kinds row names the None slots; the old `_int` call compared
            # the needle's 0 word and found the first int 0 instead
            # (`t.index(None)` over `(0, "", None, "abc")` answered 0).
            return 'int64_t', _index_or_raise(gen, gen._call_expr(
                'int64_t', 'mojo_list_index_none', [('MojoList *', ov)]), _LIST_MISS)
        at, av = gen.lower_expr(args[0])
        # An unclassified WORD may be a str box, so it is not the `char *` the
        # element type would suggest: the runtime classifies it, as `in` does.
        if (gimple_ctypes.TypeLattice.is_word(at)
                and not gen._word_is_int_word(av)):
            return 'int64_t', _index_or_raise(gen, gen._call_expr(
                'int64_t', 'mojo_list_index_word',
                [('MojoList *', ov), ('int64_t', av)]), _LIST_MISS)
        # A CONTAINER needle: `index` is `==`, by value for tuples/lists, not
        # the pointer identity `_int` compares (see mojo_list_index_value).
        if (gimple_ctypes.TypeLattice.is_list(at)
                or gimple_ctypes.TypeLattice.is_dict(at)
                or gimple_ctypes.TypeLattice.is_set(at)):
            _nv = gen._to_int64(at, av)
            return 'int64_t', _index_or_raise(gen, gen._call_expr(
                'int64_t', 'mojo_list_index_value',
                [('MojoList *', ov), ('int64_t', _nv)]), _LIST_MISS)
        if gimple_ctypes.TypeLattice.is_cstr(at):
            return 'int64_t', _index_or_raise(gen, gen._call_expr(
                'int64_t', 'mojo_list_index_str',
                [('MojoList *', ov), ('char *', av)]), _LIST_MISS)
        if gimple_ctypes.TypeLattice.is_double(at) or gimple_ctypes.TypeLattice.is_c_float(at):
            # A float needle keeps its double domain: as an int64_t it was
            # truncated at the call site (`d.index(2.5)` over `[1, 2.5, 3]`
            # searched for the integer 2 and answered -1, and over `[2.5, 2]`
            # it answered 1, the slot of a different value). Same predicate
            # the `remove` arm above uses.
            return 'int64_t', _index_or_raise(gen, gen._call_expr(
                'int64_t', 'mojo_list_index_double',
                [('MojoList *', ov), ('double', av)]), _LIST_MISS)
        return 'int64_t', _index_or_raise(gen, gen._call_expr(
            'int64_t', 'mojo_list_index_int',
            [('MojoList *', ov), ('int64_t', av)]), _LIST_MISS)
    if method == 'count' and args:
        # `l.count(x)` counts OCCURRENCES; `x in l` only asks whether there
        # is one, and the two share no runtime helper. This case did not
        # exist at all, so every `list.count(...)` fell to the dummy 0-stub
        # below and answered 0 for a list that plainly contained the value:
        # `[1,2,1].count(1)` was 0 where CPython says 2 — a silent wrong
        # value, not an error. `mojo_list_count_int` / `_str` / `_bytes`
        # count slots; the bytes one is needed because a bytes needle is a
        # boxed pointer, and comparing that as a raw slot would compare
        # addresses (see mojo_list_contains_bytes's own comment).
        if _is_none_literal(args[0]):
            # Same kinds-row rule as index: `[0, None].count(None)` is 1.
            return 'int64_t', gen._call_expr('int64_t', 'mojo_list_count_none', [('MojoList *', ov)])
        at, av = gen.lower_expr(args[0])
        at, av = _list_needle_as_elem_domain(gen, ov, args[0], at, av)
        if (gimple_ctypes.TypeLattice.is_list(at)
                or gimple_ctypes.TypeLattice.is_dict(at)
                or gimple_ctypes.TypeLattice.is_set(at)):
            _nv = gen._to_int64(at, av)
            return 'int64_t', gen._call_expr('int64_t', 'mojo_list_count_value',
                                             [('MojoList *', ov), ('int64_t', _nv)])
        if gimple_ctypes.TypeLattice.is_cstr(at):
            return 'int64_t', gen._call_expr('int64_t', 'mojo_list_count_str', [('MojoList *', ov), ('char *', av)])
        if gimple_ctypes.TypeLattice.is_bytes(at):
            return 'int64_t', gen._call_expr('int64_t', 'mojo_list_count_bytes', [('MojoList *', ov), ('MojoBytes *', av)])
        if gimple_ctypes.TypeLattice.is_double(at) or gimple_ctypes.TypeLattice.is_c_float(at):
            # A float needle keeps its double domain, the same rule the
            # `remove` arm uses: as an int64_t it was truncated
            # (`[1, 2.5, 3].count(2.5)` counted the integer 2 and answered
            # 0, `[1, 2, 3].count(2.5)` answered 1).
            return 'int64_t', gen._call_expr('int64_t', 'mojo_list_count_double', [('MojoList *', ov), ('double', av)])
        return 'int64_t', gen._call_expr('int64_t', 'mojo_list_count_int', [('MojoList *', ov), ('int64_t', av)])
    if method == '__len__':
        # The builtin `len(x)` call form already lowers to mojo_list_len
        # (see the len() handling in _lower_call), but the dunder-method
        # CALL form `x.__len__()` fell through to this function's dummy
        # 0-stub with no dedicated case — e.g. `l.__len__() - 1` always
        # computed `-1` regardless of the list's real length.
        return 'int64_t', gen._rt_call('int64_t', 'mojo_list_len', [ov])
    if method == '__bool__' and not args:
        # Boxed PythonObject list / list local (2026-10-21 part 4, further,
        # test_python_object): `list_obj.__bool__()` and
        # `empty_list.__bool__()` — truthy only when NON-EMPTY. The box is
        # the MojoList * itself (a PythonObject list local unboxes to it
        # before dispatch; `empty_list: PythonObject = []` lowers to an
        # owned MojoList * local directly), so the runtime's registered-
        # list branch reads the length. The 0-stub below would answer
        # EVERY list falsy — measured: test_boolean_operations'
        # `assert_true(list_obj.__bool__())` died on the stub.
        # Two-step box materialization: the pointer word goes through a
        # `MojoList *` temp first (a cast may only be the WHOLE RHS in
        # raw GIMPLE, never a call argument or a nested cast), then a
        # plain int64 temp carries it into the call. mojo_pyobject_truthy
        # returns `int` — the result lands in an `int` temp and bridges
        # to the int64_t slot. Measured 2026-10-21 part 4 integration.
        _ovp = gen._new_val('MojoList *', ov)
        _boxv = gen._cast('int64_t', _ovp)
        _tr = gen._call_expr('int', 'mojo_pyobject_truthy',
                             [('int64_t', _boxv)])
        return 'int64_t', gen._cast('int64_t', _tr)
    if method == '__hash__' and not args:
        # Boxed-list receiver (2026-10-21 part 4, further, test_python_
        # object's test_hash): `list_obj.__hash__()` on a PythonObject
        # list local — the receiver unboxes to MojoList * before dispatch
        # (the same shape as __bool__ above), so the scalar-branch arm
        # never sees it. Registered containers are UNHASHABLE — the
        # runtime raises `TypeError: unhashable type: 'list'` (real
        # Python; the driver's assert_raises only needs the raise).
        # Same two-step box materialization as `__bool__` above; the hash
        # call returns `int64_t`, matching the slot.
        _ovp = gen._new_val('MojoList *', ov)
        _boxv = gen._cast('int64_t', _ovp)
        return 'int64_t', gen._call_expr('int64_t', 'mojo_pyobject_hash',
                                         [('int64_t', _boxv)])
    return 'int', gen._new_val('int', '0')


def _lower_set_method(gen, ov: str, method: str, args: list) -> tuple:
    """Lower MojoSet * method calls."""
    args = expand_static_star_call_args(args)
    if method == 'update' and args:
        other_type, other_val = gen.lower_expr(args[0])
        if gimple_ctypes.TypeLattice.is_set(other_type):
            return gen._void_call('mojo_set_update', [('MojoSet *', ov), ('MojoSet *', other_val)])
        # `set.update(x)` accepts ANY iterable in real Python (a list, a
        # dict — its keys —, or a genuinely boxed/unknown handle), not
        # just another set; mojo_set_update only accepts a MojoSet*.
        # DESIGN.html R1/R5: materialize via the same shared helper
        # all()/any()/enumerate()/*.join() use (dict -> keys, boxed handle
        # -> runtime-guarded dict/set/list dispatch), then add each
        # element individually via mojo_set_add_str/int, picking the
        # accessor from the materialized list's tracked element type.
        lv = gen._materialize_as_list(other_type, other_val)
        _elem = gen._elem_of(lv)
        _suf = gimple_ctypes.TypeLattice.list_suffix(_elem) if _elem else 'int'
        _len = gen._rt_call('int64_t', 'mojo_list_len', [lv])
        _idx = gen._new_val('int64_t', "(int64_t)0")
        bb_cond = gen._new_bb(); bb_body = gen._new_bb(); bb_after = gen._new_bb()
        gen._loop_head(_idx, _len, bb_cond, bb_body, '', bb_after, False)
        if _suf == 'str':
            _elv = gen._rt_call('char *', 'mojo_list_get_str', [lv, _idx])
            gen._rt_void('mojo_set_add_str', [ov, _elv])
        else:
            _elv = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [lv, _idx])
            # See `_lmc_word_update`: a word of unknown kind may be a string.
            _addfn = 'mojo_set_add_int'
            if not _elem or gimple_ctypes.TypeLattice.is_word(_as_str(_elem)):
                _addfn = 'mojo_set_add_word'
            gen._rt_void(_addfn, [ov, _elv])
        gen._loop_tail(_idx, bb_cond, '', bb_after, False)
        return _mutator_none_value(gen)
    if method == 'add' and args:
        if is_none_needle(gen, args[0]):
            # None is its own slot domain (tag 3), so it contributes a kind
            # like every other add: `{0, None}` must be known to be MIXED or
            # the materialized list is read through one uniform accessor and
            # the 0 becomes a NULL string.
            ginf.note_set_elem_kind(gen, ov, 'n')
            return gen._void_call('mojo_set_add_none', [('MojoSet *', ov)])
        at, av = gen.lower_expr(args[0])
        # A struct value is a member by VALUE (tag 4). This arm must precede
        # the generic int one, which stored the pointer bits and made
        # `s.add(a)` and `a in s` compare addresses.
        if (gimple_ctypes.TypeLattice.ends_in_star(at)
                and ginf.emit_set_add_struct(gen, ov, at, av)):
            if ov not in gen._elem_types:
                _elem_put(gen, ov, at)
            return _mutator_none_value(gen)
        # Record the set's element type on the RECEIVER the same way a
        # `{...}` literal does (`_lower_set_literal`) — `s = set()` then
        # `s.add(x)` in a loop never went through that literal path, so
        # `sorted(s)`/`for v in s:` later defaulted `s`'s element type to
        # `int64_t` unconditionally, silently misreading real string
        # elements as boxed addresses (a real, reproducible `make
        # bootstrap` crash chain: `ownership_destruct.py`'s `_FuncFacts.
        # candidates()` builds exactly this `out = set(); ...
        # out.add(name)` shape, and the caller's `sorted(candidates)`
        # loop var then fed a mis-typed `name` into a dict lookup that
        # segfaulted in `strcmp`).
        if gimple_ctypes.TypeLattice.is_cstr(at) and ov not in gen._elem_types:
            _elem_put(gen, ov, 'char *')
        if gimple_ctypes.TypeLattice.is_bytes(at):
            # bytes elements live in their own slot domain (set tag 2), so
            # `s.add(b'a')` twice is still one element and `b'a' in s` hits —
            # an int slot would store the raw pointer and give both failures.
            ginf.note_set_elem_kind(gen, ov, 's')
            if gimple_ctypes.TypeLattice.is_word_or_none(gimple_ctypes._elem_type_of(gen, ov)):
                _elem_put(gen, ov, 'MojoBytes *')
            return gen._void_call('mojo_set_add_bytes', [('MojoSet *', ov), ('MojoBytes *', av)])
        if gimple_ctypes.TypeLattice.is_cstr(at):
            ginf.note_set_elem_kind(gen, ov, 'p')
            return gen._void_call('mojo_set_add_str', [('MojoSet *', ov), ('char *', av)])
        if gimple_ctypes.TypeLattice.is_word(at) and not gen._word_is_int_word(av):
            # A word of unknown kind: see mojo_set_add_word. It classifies
            # at run time, so a set statically typed `str` takes this arm too:
            # casting the word to `char *` stored an `id()` in such a set as
            # the text at that address. The type can come from a loop arm that
            # never runs (the file-lines arm of `for x in <word>`).
            _str_set = gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._elem_type_of(gen, ov))
            ginf.note_set_elem_kind(gen, ov, 'p' if _str_set else 'w')
            _wfn = 'mojo_set_add_strword' if _str_set else 'mojo_set_add_word'
            return gen._void_call(_wfn, [('MojoSet *', ov), ('int64_t', av)])
        ginf.note_set_elem_kind(gen, ov, ginf.set_elem_kind_byte(at))
        av64 = gen._to_int64(at, av)
        return gen._void_call('mojo_set_add_int', [('MojoSet *', ov), ('int64_t', av64)])
    if method == 'discard' and args:
        if is_none_needle(gen, args[0]):
            # A None member owns the tag-3 slot: the bare word 0 would discard
            # the int 0 slot instead. Same predicate as `add` and `remove`.
            return gen._void_call('mojo_set_discard_none', [('MojoSet *', ov)])
        at, av = gen.lower_expr(args[0])
        if (gimple_ctypes.TypeLattice.ends_in_star(at)
                and ginf.emit_set_probe_struct(gen, 'discard', ov, at, av)):
            return _mutator_none_value(gen)
        if gimple_ctypes.TypeLattice.is_cstr(at):
            return gen._void_call('mojo_set_discard_str', [('MojoSet *', ov), (at, av)])
        if gimple_ctypes.TypeLattice.is_word(at) and not gen._word_is_int_word(av):
            return gen._void_call('mojo_set_discard_word', [('MojoSet *', ov), ('int64_t', av)])
        av64 = gen._to_int64(at, av)
        return gen._void_call('mojo_set_discard_int', [('MojoSet *', ov), ('int64_t', av64)])
    if method == 'remove' and args:
        # `set.remove(x)` is discard + KeyError when absent. There was NO
        # arm here at all: the call fell to the dummy `0` stub, so it
        # evaluated its argument and silently did nothing — `s.remove(None)`
        # left the element in place and `len(s)` unchanged
        # (`containers/26_set_add_discard`, exit 0). Same accessor dispatch
        # as `discard` above, with the `_none` domain handled explicitly:
        # `None` lowers to the bare word 0, which the int arm would discard
        # as the integer (a different slot domain).
        if is_none_needle(gen, args[0]):
            return gen._void_call('mojo_set_remove_none', [('MojoSet *', ov)])
        at, av = gen.lower_expr(args[0])
        if (gimple_ctypes.TypeLattice.ends_in_star(at)
                and ginf.emit_set_probe_struct(gen, 'remove', ov, at, av)):
            return _mutator_none_value(gen)
        if gimple_ctypes.TypeLattice.is_cstr(at):
            return gen._void_call('mojo_set_remove_str', [('MojoSet *', ov), (at, av)])
        if gimple_ctypes.TypeLattice.is_word(at) and not gen._word_is_int_word(av):
            return gen._void_call('mojo_set_remove_word', [('MojoSet *', ov), ('int64_t', av)])
        av64 = gen._to_int64(at, av)
        return gen._void_call('mojo_set_remove_int', [('MojoSet *', ov), ('int64_t', av64)])
    if method == 'copy':
        return 'MojoSet *', gen._call_expr('MojoSet *', 'mojo_set_copy', [('MojoSet *', ov)])
    # The iterable-argument methods. Python accepts ANY iterable here (a
    # `{...}` literal is only the common case), so the argument goes through
    # `mojo_set_from_iterable` inside the runtime; see the comment there.
    # Without these arms the call fell to the unknown-method stub below and
    # answered the literal 0 — `print(a.issubset({1, 2, 3, 4}))` printed `0`
    # where CPython prints `True` (containers/25), and `a.union([10, 1])`
    # printed an empty list.
    if method in ('issubset', 'issuperset', 'isdisjoint') and args:
        _cn = {'issubset': 'mojo_set_is_subset_iter',
               'issuperset': 'mojo_set_is_superset_iter',
               'isdisjoint': 'mojo_set_is_disjoint_iter'}[method]
        at, av = gen.lower_expr(args[0])
        _w = gen._to_int64(at, av)
        # The runtime answers 0/1 (`int`), and a `_Bool` is what the print and
        # truthiness paths render as `True`/`False` and `not` as a real bool.
        _r = gen._call_expr('int', _cn, [('MojoSet *', ov), ('int64_t', _w)])
        return '_Bool', gen._cmp(_r, '!=', '0')
    if method in ('union', 'intersection', 'difference') and args:
        _cn = {'union': 'mojo_set_union_iter',
               'intersection': 'mojo_set_intersection_iter',
               'difference': 'mojo_set_difference_iter'}[method]
        _acc = gen._call_expr('MojoSet *', _cn, [
            ('MojoSet *', ov),
            ('int64_t', gen._to_int64(*gen.lower_expr(args[0])))])
        # `a.intersection(b, {3})` takes any NUMBER of iterables: fold each
        # further argument into a fresh result, freeing the one it replaces
        # (both are runtime-allocated copies, not the receiver).
        for _ai in range(1, len(args)):
            _next = gen._call_expr('MojoSet *', _cn, [
                ('MojoSet *', _acc),
                ('int64_t', gen._to_int64(*gen.lower_expr(args[_ai])))])
            gen._rt_void('mojo_set_free', [_acc])
            _acc = _next
        return 'MojoSet *', _acc
    # The in-place `*_update` mutators (measured separately from the None
    # spelling: with no arm they fell to the stub below, Python's None
    # answered as a bare int 0 AND the mutation never happened --
    # `{"x","y","z"}.intersection_update({"y","z","w"})` left the receiver
    # at length 3, the same gap `ownership_destruct.py` routes around).
    # Each folds its arguments through the runtime's `*_iter` helpers into
    # a FRESH result set, then replaces the receiver's contents in place
    # (clear + merge + free the result: `_set_add_entry` copies every
    # entry, so the clear cannot free payload the result still names).
    # `symmetric_difference_update` takes exactly one iterable and has no
    # runtime helper: (a - b) | (b - a) from the difference/union pair.
    if method in ('intersection_update', 'difference_update') and args:
        _cn = ('mojo_set_intersection_iter' if method == 'intersection_update'
               else 'mojo_set_difference_iter')
        _acc = ov
        _acc_owned = False
        for _ai in range(len(args)):
            _next = gen._call_expr('MojoSet *', _cn, [
                ('MojoSet *', _acc),
                ('int64_t', gen._to_int64(*gen.lower_expr(args[_ai])))])
            if _acc_owned:
                gen._rt_void('mojo_set_free', [_acc])
            _acc = _next
            _acc_owned = True
        gen._rt_void('mojo_set_clear', [ov])
        gen._rt_void('mojo_set_update', [ov, _acc])
        gen._rt_void('mojo_set_free', [_acc])
        return _mutator_none_value(gen)
    if method == 'symmetric_difference_update' and args:
        _other_w = gen._to_int64(*gen.lower_expr(args[0]))
        _b = gen._call_expr('MojoSet *', 'mojo_set_from_iterable', [('int64_t', _other_w)])
        _d1 = gen._call_expr('MojoSet *', 'mojo_set_difference', [('MojoSet *', ov), ('MojoSet *', _b)])
        _d2 = gen._call_expr('MojoSet *', 'mojo_set_difference', [('MojoSet *', _b), ('MojoSet *', ov)])
        _acc = gen._call_expr('MojoSet *', 'mojo_set_union', [('MojoSet *', _d1), ('MojoSet *', _d2)])
        gen._rt_void('mojo_set_free', [_d1])
        gen._rt_void('mojo_set_free', [_d2])
        gen._rt_void('mojo_set_free', [_b])
        gen._rt_void('mojo_set_clear', [ov])
        gen._rt_void('mojo_set_update', [ov, _acc])
        gen._rt_void('mojo_set_free', [_acc])
        return _mutator_none_value(gen)
    if method == 'clear':
        gen._rt_void('mojo_set_clear', [ov])
        return _mutator_none_value(gen)
    return 'int', gen._new_val('int', '0')


def is_none_needle(gen, e) -> bool:
    """Is the set/dict membership or element NEEDLE `e` STATICALLY `None`?
    True for a `None` literal, and for a plain word local that holds `None` at
    join points (flow-sensitive). The one predicate every static None arm
    (`in` / `add` / `discard` / `remove` / dict key) asks: a None needle owns
    the tag-3 slot, and the bare word 0 it would otherwise lower to is the int
    0 slot.

    A BOX-HOLDING local (`mixed_box_name`: None beside a provable scalar or
    container, or every binding None) is deliberately NOT answered here. Its
    word carries the runtime kind -- the shared None box or an int/str/float/
    bool/container word -- so the word-aware helpers (`mojo_in_dispatch_int`,
    `mojo_set_add_word`, `mojo_dict_key_word`) answer the None question
    exactly on every path. Claiming None statically for such a local is what
    made `n = None; if cond: n = 1` take the None arm on the path where `n`
    was 1."""
    if isinstance(e, NoneLiteral) or _is_none_literal(e):
        return True
    if isinstance(e, IdentExpr):
        name = _as_str(_as_ident_node(e).name)
        try:
            if ginf.mixed_box_name(gen, name):
                return False
            flow_state = getattr(gen, '_flow_none_state', {}) or {}
            if flow_state.get(name) is True:
                return True
        except Exception:
            pass
    return False


_SCALAR_ELEM_CTYPES = frozenset(
    gimple_ctypes._SCALAR_INT_TYPES | gimple_ctypes._DTYPE_SCALAR_CTYPES)


def _elem_is_struct_ctype(ctype: str) -> bool:
    """Whether a pointer's element C type is a STRUCT (a value type).

    This codegen carries struct VALUES as `Struct *`, so a subscript that
    reads one must hand back the ELEMENT ADDRESS, not a by-value struct load
    (a `struct X _t = *addr;` then casts the value back to a pointer at the
    method call, which gcc rejects as "cannot convert to a pointer type").
    The predicate is the complement of the scalar C types: anything else
    (`struct X`, a Zig/C typedef name) is a struct."""
    if not isinstance(ctype, str) or not ctype:
        return False
    if ctype in _SCALAR_ELEM_CTYPES:
        return False
    if gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return False
    return not gimple_ctypes.TypeLattice.is_void(ctype)


def _pointer_element_address(gen, node, ot, ov) -> tuple:
    """`_pointer_element_address_at` for the element designator with no explicit index word.
    A separate fixed-arity function, not a `idx_val=None` default: the compiled compiler's
    module-attribute call does not pad defaults, so a short call declared a second, conflicting
    prototype."""
    return _pointer_element_address_at(gen, node, ot, ov, 0, 0)


def _pointer_element_address_at(gen, node, ot, ov, idx_val, has_idx: int) -> tuple:
    """`(ptr_ctype, addr, elem_ctype)` for the element designator `p[i]` /
    `p[unsafe_offset=i]` / `p[]` on a POINTER, else None.

    `_mojo_at_<T>` is this codegen's one definition of "element i of a
    `T *`", so a struct element and a scalar both go through it. The element
    type comes from the receiver's own C type when it still has one, and
    otherwise from the PROVEN Mojo pointer type
    (`emit_resolve._pointer_mojo_type`) — the erased `int64_t` word case.
    """
    if not isinstance(node, gimple_ctypes.SubscriptExpr):
        return None
    idx_expr = None
    _attrs = getattr(node, 'attrs', None)
    if _attrs:
        for _n, _v in _attrs:
            _nm = _as_str(_n) if _n is not None else ''
            if _nm == 'unsafe_offset':
                idx_expr = _v
                break
            if _nm:
                # `byte=` and the other bracket keywords are not element
                # indices; leave them to their own arms.
                return None
        if idx_expr is None and all(_n is None for _n, _ in _attrs):
            idx_expr = _attrs[0][1] if len(_attrs) == 1 else None
        if idx_expr is None:
            return None
    else:
        _ix = node.index
        if _ix is None:
            return None
        idx_expr = _ix
    elem_ct = None
    if isinstance(ot, str) and gimple_ctypes.TypeLattice.ends_in_star(ot):
        if (ot in gen._RUNTIME_PTRS
                or gimple_ctypes.TypeLattice.is_list(ot)
                or gimple_ctypes.TypeLattice.is_dict(ot)
                or gimple_ctypes.TypeLattice.is_set(ot)
                or gimple_ctypes.TypeLattice.is_bytes(ot)
                or gimple_ctypes.TypeLattice.is_str(ot)
                or gimple_ctypes.TypeLattice.is_span(ot)
                or gimple_ctypes.TypeLattice.is_voidp(ot)
                or gimple_ctypes.TypeLattice.is_cstr(ot)):
            return None
        elem_ct = ot[:-2].strip()
    elif gimple_ctypes.TypeLattice.is_int_word(ot):
        import mojo.backend_gimple.emit_resolve as _er
        ptype = _er._pointer_mojo_type(gen, node.obj)
        elem_ct = _er._pointer_elem_ctype(gen, ptype) if ptype else None
    if not elem_ct:
        return None
    ptr_ct = f'{elem_ct} *'
    word = gen._ensure_local(ot, ov)
    base = gen._new_val(ptr_ct, f'({ptr_ct}){word}')
    if has_idx == 1:
        iv = idx_val
    else:
        _, iv = gen.lower_expr(idx_expr)
    idx64 = ginf.index_int64(gen, iv)
    gen._ptr_helpers_needed.add(elem_ct)
    addr = gen._rt_call(ptr_ct, f'_mojo_at_{gimple_ctypes._c_id(elem_ct)}',
                        [base, idx64])
    return ptr_ct, addr, elem_ct


def _lmc_pointer_word(gen, node, func, method: str, ot: str, ov) -> tuple[str, str] | None:
    """A `Pointer[...]` method on a receiver carried as one ERASED word.

    One arm of `_lower_method_call`, which tests the condition and calls
    this. The pointer structs are erased to a single `int64_t`
    (`gimple_ctypes.ERASED_WORD_STRUCTS`), so a receiver the syntax proves
    is `Pointer[Int]` still arrives as a word; without this arm every method
    on it fell to the scalar no-op stub (`_lmc_scalar_receiver`) and the
    receiver itself was answered. Measured on std.builtin.sort: `array =
    span.as_ref().as_unsafe_any_origin()` and every `unsafe_offset` /
    `unsafe_take_pointee` / `unsafe_write` on it was a silent
    `/* int64_t.…() stubbed */`, so `sort(p)` linked, ran, printed no
    message, and left the list byte-identical.

    The element size comes from the PROVEN Mojo type
    (`emit_resolve._pointer_mojo_type`: a `Pointer[X]` annotation, an
    identity cast, a Span `as_ref`/`unsafe_ptr`, an `unsafe_offset`), never
    from the word."""
    if not gimple_ctypes.TypeLattice.is_int_word(ot):
        return None
    if not isinstance(func, gimple_ctypes.MemberExpr):
        return None
    import mojo.backend_gimple.emit_resolve as _er
    ptype = _er._pointer_mojo_type(gen, func.obj)
    if not ptype:
        return None
    elem = _er._pointer_elem_mojo(ptype)
    elem_ct = _er._pointer_elem_ctype(gen, ptype)
    if not elem or not elem_ct:
        return None
    ptr_ct = f'{elem_ct} *'
    word = gen._ensure_local(ot, ov)
    if not gimple_ctypes.TypeLattice.is_word(ot):
        # `ot` is an int_word that is not the 64-bit one (a receiver inference
        # erased to `int`): `(int8_t *)(int)` is a size-changing cast, which
        # gcc reports as -Wint-to-pointer-cast and `tools/gimple_lint.py`
        # codes as `cast-narrow-int-to-ptr` (std/format/_utils.mojo:439).
        # Widen through the erased word first, which is the type the value
        # really travels as.
        word = gen._cast('int64_t', word)
    base = gen._new_val(ptr_ct, f'({ptr_ct}){word}')

    def _other_pointer(_arg):
        _at, _av = gen.lower_expr(_arg)
        if gimple_ctypes.TypeLattice.ends_in_star(_at):
            return _av
        return gen._new_val(ptr_ct, f'({ptr_ct}){gen._to_int64(_at, _av)}')

    if method in _er._POINTER_IDENTITY_METHODS:
        # Same address, same pointee: the origin/mutability casts are a
        # type-system operation, not a runtime one.
        return ot, word
    if method in ('unsafe_bitcast', 'bitcast'):
        return ot, word
    if method in ('unsafe_offset', 'offset'):
        if len(node.args) != 1:
            return None
        _, _iv = gen.lower_expr(node.args[0])
        idx64 = gen._new_val('int64_t', f'(int64_t) {_iv}')
        gen._ptr_helpers_needed.add(elem_ct)
        return ptr_ct, gen._rt_call(ptr_ct,
                                    f'_mojo_at_{gimple_ctypes._c_id(elem_ct)}',
                                    [base, idx64])
    if method == 'unsafe_take_pointee':
        if node.args:
            return None
        if _elem_is_struct_ctype(elem_ct):
            # Move the pointee OUT into fresh storage (alloc + bit-copy):
            # the caller may free the source storage right after the take
            # (LinkedList.pop's `dealloc(nn)` before `node^._into_value()`),
            # so the pointee's own address would dangle. The scalar arm
            # already loads a copy; only the struct arm aliased.
            _sz = gen._new_temp('int64_t')
            _vp = gen._new_temp('void *')
            gen._rt_into(_sz, f"{gen._c_sizeof_helper(elem_ct)}", [])
            gen._rt_into(_vp, 'malloc', [_sz])
            _t = gen._new_temp(ptr_ct)
            build.assign(gen, f'{_t}', f'({elem_ct} *) {_vp}')
            gen._rt_void('memcpy', [f'{_t}', f'{base}', _sz])
            return ptr_ct, _t
        return elem_ct, gen._new_val(elem_ct, f'*{base}')
    if method == 'unsafe_write':
        if len(node.args) != 1:
            return None
        _at, _av = gen.lower_expr(node.args[0])
        sv = gen._new_temp(elem_ct)
        # Both one-word POINTERS: the store is an explicit unsafe write to
        # memory the caller typed, so a container-kind mismatch is the
        # caller's claim (`unsafe_bitcast[Array[...]]().unsafe_write({…})`
        # in test/memory/test_alloc.mojo lowers the `{fill = …}` struct
        # literal as a dict). `_safe_coerce_emit`'s container guard is for
        # ordinary assignments, not for a raw store through a proven element
        # type, and it raised there.
        if (gimple_ctypes.TypeLattice.ends_in_star(_at)
                and gimple_ctypes.TypeLattice.ends_in_star(elem_ct)):
            gen._cast_into(sv, elem_ct, _av)
        else:
            gen._safe_coerce_emit(_at, elem_ct, _av, sv)
        build.assign(gen, f'*{base}', f'{sv}')
        return 'int64_t', gen._new_val('int64_t', '0')
    if method == 'unsafe_write_move_from':
        if len(node.args) != 1:
            return None
        src = _other_pointer(node.args[0])
        if _elem_is_struct_ctype(elem_ct):
            _n = gen._new_val('int64_t', f'(int64_t)sizeof({elem_ct})')
            gen._rt_void('memcpy', [f'{base}', f'{src}', _n])
        else:
            sv = gen._new_temp(elem_ct)
            gen._copy(sv, f'*{src}')
            build.assign(gen, f'*{base}', f'{sv}')
        return 'int64_t', gen._new_val('int64_t', '0')
    if method == 'swap_pointees':
        if len(node.args) != 1 or _elem_is_struct_ctype(elem_ct):
            return None
        other = _other_pointer(node.args[0])
        a = gen._new_temp(elem_ct)
        b = gen._new_temp(elem_ct)
        gen._copy(a, f'*{base}')
        gen._copy(b, f'*{other}')
        build.assign(gen, f'*{base}', f'{b}')
        build.assign(gen, f'*{other}', f'{a}')
        return 'int64_t', gen._new_val('int64_t', '0')
    return None


def _lower_pointer_method(gen, ov: str, ot: str, method: str, args: list) -> tuple:
    """Lower raw pointer (UnsafePointer) method calls."""
    elem = gimple_ctypes._elem_type(ot)
    if method == 'load':
        return elem, gen._new_val(elem, f"*{ov}")
    if method in ('store', 'unsafe_write') and args:
        at, av = gen.lower_expr(args[0])
        # Spill through a register: a pointer→int64_t coercion is a double cast
        # `(int64_t)(void*)x` which GIMPLE rejects inside `*p = ...`.
        ovl = gen._ensure_local(ot, ov)
        if elem in gen.struct_field_types and not at == elem:
            # A struct value is carried as its `S *`, possibly boxed in a word
            # (a generic call's result): copy the pointee, never cast the
            # word to the struct.
            elem_ptr = elem + ' *'
            av_ptr = av if at == elem_ptr else gen._cast(elem_ptr, av)
            build.assign(gen, f'*{ovl}', f'*{av_ptr}')
            return 'int', gen._new_val('int', '0')
        sv = gen._new_temp(elem)
        # See `_lmc_pointer_word`'s `unsafe_write`: a pointer-to-pointer
        # raw store is an explicit unsafe write, not an ordinary assignment
        # the container-kind guard should refuse.
        if (gimple_ctypes.TypeLattice.ends_in_star(at)
                and gimple_ctypes.TypeLattice.ends_in_star(elem)):
            gen._cast_into(sv, elem, av)
        else:
            gen._safe_coerce_emit(at, elem, av, sv)
        build.assign(gen, f'*{ovl}', f'{sv}')
        return 'int', gen._new_val('int', '0')
    if method in ('offset', 'unsafe_offset') and args:
        _, nv = gen.lower_expr(args[0])
        cn = gimple_ctypes._c_id(elem)
        gen._ptr_helpers_needed.add(elem)
        idx64 = gen._new_val('int64_t', f"(int64_t) {nv}")
        return ot, gen._rt_call(ot, f"_mojo_at_{cn}", [ov, idx64])
    if method in ('unsafe_take_pointee',) and not args:
        # The "move the pointee out" read. A STRUCT value is carried as its
        # own pointer in this codegen, so the address alone would be the
        # value -- but a take is a MOVE: callers free the source storage
        # right after (LinkedList.pop's `dealloc(nn)` before
        # `node^._into_value()`), so the struct arm bit-copies the pointee
        # into fresh storage instead of aliasing it; a scalar is a real
        # load. (`take_pointee` keeps the placement-init meaning the arm
        # below gives it — only the `unsafe_` spelling is a read.)
        if _elem_is_struct_ctype(elem):
            _src = gen._ensure_local(ot, ov)
            _sz = gen._new_temp('int64_t')
            _vp = gen._new_temp('void *')
            gen._rt_into(_sz, f"{gen._c_sizeof_helper(elem)}", [])
            gen._rt_into(_vp, 'malloc', [_sz])
            t = gen._new_temp(ot)
            build.assign(gen, f'{t}', f'({elem} *) {_vp}')
            gen._rt_void('memcpy', [f'{t}', f'{_src}', _sz])
            return ot, t
        return elem, gen._new_val(elem, f"*{ov}")
    if method in ('unsafe_write_move_from',) and args:
        # `dest.unsafe_write_move_from(src)`: store the value AT `src` into
        # this address. Both are addresses; a scalar moves through a load.
        at, av = gen.lower_expr(args[0])
        ovl = gen._ensure_local(ot, ov)
        src_ct = at if gimple_ctypes.TypeLattice.ends_in_star(at) else ot
        src = (av if src_ct == at
               else gen._new_val(src_ct, f'({src_ct}){gen._to_int64(at, av)}'))
        if _elem_is_struct_ctype(elem):
            _n = gen._new_val('int64_t', f'(int64_t)sizeof({elem})')
            gen._rt_void('memcpy', [f'{ovl}', f'{src}', _n])
        else:
            sv = gen._new_temp(elem)
            gen._copy(sv, f'*{src}')
            build.assign(gen, f'*{ovl}', f'{sv}')
        return 'int', gen._new_val('int', '0')
    if method in ('swap_pointees',) and args:
        # `p.unsafe_origin_cast[O]().swap_pointees(q)`: exchange the two
        # pointees. Scalars through a register; a struct element through a
        # byte-wise temp is deliberately NOT attempted (it would need a
        # storage buffer this emitter has no shape for).
        if _elem_is_struct_ctype(elem):
            return 'int', gen._new_val('int', '0')
        at, av = gen.lower_expr(args[0])
        ovl = gen._ensure_local(ot, ov)
        src_ct = at if gimple_ctypes.TypeLattice.ends_in_star(at) else ot
        other = (av if src_ct == at
                 else gen._new_val(src_ct, f'({src_ct}){gen._to_int64(at, av)}'))
        a = gen._new_temp(elem)
        b = gen._new_temp(elem)
        gen._copy(a, f'*{ovl}')
        gen._copy(b, f'*{other}')
        build.assign(gen, f'*{ovl}', f'{b}')
        build.assign(gen, f'*{other}', f'{a}')
        return 'int', gen._new_val('int', '0')
    if method == 'free':
        gen._rt_void('free', [ov])
        return 'int', gen._new_val('int', '0')
    if method in ('bitcast', 'address_of',
                  'unsafe_mut_cast', 'unsafe_origin_cast', 'unsafe_ptr_cast',
                  'origin_cast', 'mut_cast', 'decay', 'as_noalias_ptr',
                  'as_unsafe_any_origin', 'as_imm', 'as_mut',
                  'get_unsafe_pointer', '_get_unsafe_pointer',
                  'get_ref_with_unsafe_interior_origin',
                  '_get_ref_with_unsafe_interior_origin',
                  'get_ref_with_origin', '_get_ref_with_origin'):
        t = gen._new_temp(ot)
        build.assign(gen, f'{t}', f'{ov}', f'  /* {method}: pass-through */')
        return ot, t
    if method in ('destroy_pointee', 'take_pointee', 'initialize_pointee',
                  'init_pointee_copy', 'init_pointee_move', 'init_pointee_explicit_copy'):
        # Placement init/copy/move all write the value into the pointee.
        if args and method != 'destroy_pointee' and method != 'take_pointee':
            at, av = gen.lower_expr(args[0])
            # GIMPLE requires the pointer operand of `*` to be a register, so
            # spill ov (which may be a member access like self->_data) first.
            ovl = gen._ensure_local(ot, ov)
            if elem in gen.struct_field_types:
                # The constructed value (av) is itself a pointer to the
                # struct (struct constructors return `StructName *`, see
                # _lower_struct_constructor) — write through by
                # dereferencing it. Coercing into a by-value struct temp
                # (the scalar path below) would cast a pointer directly to
                # a VALUE type, which GCC rejects ("conversion to
                # non-scalar type requested") — a pointer needs a
                # dereference here, not a cast.
                elem_ptr = elem + ' *'
                av_ptr = av if at == elem_ptr else gen._cast(elem_ptr, av)
                build.assign(gen, f'*{ovl}', f'*{av_ptr}')
            else:
                # Spill the value too: a pointer→int64_t coercion is a
                # double cast `(int64_t)(void*)x` that GIMPLE rejects
                # inside `*p = ...`.
                sv = gen._new_temp(elem)
                gen._safe_coerce_emit(at, elem, av, sv)
                build.assign(gen, f'*{ovl}', f'{sv}')
        return 'int', gen._new_val('int', '0')
    if method in ('strided_load', 'gather'):
        return gen._stub_result(elem, f'*{ov}', f'TODO: {method}')
    if method in ('strided_store', 'scatter'):
        return gen._stub_result('int', '0', f'TODO: {method}')
    return 'int', gen._new_val('int', '0')


def _lower_file_method(gen, ov: str, method: str, args: list) -> tuple:
    """Lower void * file-handle method calls."""
    if method == 'write' and args:
        data_type, data_val = gen.lower_expr(args[0])
        if gimple_ctypes.TypeLattice.is_cstr(data_type):
            return 'int64_t', gen._rt_call('int64_t', 'mojo_write', [ov, data_val, '-1'])
    if method == 'close':
        gen._rt_void('mojo_close', [ov])
        return _mutator_none_value(gen)
    if method == 'flush':
        gen._rt_void('mojo_flush', [ov])
        return _mutator_none_value(gen)
    return 'int', gen._new_val('int', '0')


def _format_arg_word(gen, at: str, av: str) -> str:
    """One `str.format` argument as the WORD `mojo_str_format_words` reads:
    an integer or a string pointer as itself (the runtime tells them apart,
    and `!r` needs to know which it was), anything else rendered with
    `str()` here, where its type is still known."""
    if gimple_ctypes.TypeLattice.is_word(at) and gen._word_is_tagged(av):
        return av   # an int, or a float's box, which the runtime reads by its kind
    if (gimple_ctypes.TypeLattice.is_word(at) or gimple_ctypes.TypeLattice.is_c_int(at) or gimple_ctypes.TypeLattice.is_i8(at) or gimple_ctypes.TypeLattice.is_i16(at) or gimple_ctypes.TypeLattice.is_i32(at) or gimple_ctypes.TypeLattice.is_u8(at) or gimple_ctypes.TypeLattice.is_u16(at) or gimple_ctypes.TypeLattice.is_u32(at) or gimple_ctypes.TypeLattice.is_uword(at)):
        return gen._to_int64(at, av)
    if at in gimple_ctypes._FLOAT_TYPES:
        # a double travels as a box so the runtime can apply `:.2f` to it
        return gen._rt_call('int64_t', 'mojo_box_from_double',
                            [gen._cast('double', av)])
    if gimple_ctypes.TypeLattice.is_list(at):
        # A list/tuple travels as a REAL container (a kind-'l' box): the
        # runtime renders it exactly as the str() form did, and an INDEXED
        # field (`"{0[0]} {0[1]}".format(["zero", "one"])`) can reach its
        # elements. Stringifying here lost the container, and `{0[0]}`
        # parsed the bracket text as digits and raised IndexError.
        return gen._call_expr('int64_t', 'mojo_box_from_list',
                              [('MojoList *', av)])
    if gimple_ctypes.TypeLattice.is_dict(at):
        # A dict is a registered pointer the runtime already recognises; its
        # own word keeps `{0[key]}` indexable and its repr correct.
        return gen._cast('int64_t', av)
    if not gimple_ctypes.TypeLattice.is_cstr(at):
        at, av = 'char *', gen._stringify_value(at, av)
    _l = gen._ensure_local('char *', av)
    return gen._cast('int64_t', _l)


def _lower_str_format_call(gen, tmpl: str, arg_pairs: list, kwargs,
                           arg_nodes: list = None) -> tuple:
    """`tmpl.format(*args, **kwargs)` -> `mojo_str_format_words` (see its
    definition: before this the call answered the template unchanged).

    A `*xs` argument contributes its ELEMENTS (`mojo_format_words_extend`),
    not itself: `TERNARY_OPS[name].format(*args)` used to hand the list over
    as one argument, rendered as its repr by the reference and as its
    address by the self-hosted compiler."""
    lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
    kd = None   # created lazily by a `**d` spread, else once after the loop
    _nodes = arg_nodes or []
    for _ai in range(len(arg_pairs)):
        _fa = arg_pairs[_ai]
        _fat = _as_str(_fa[0])
        _fav = _as_str(_fa[1])
        _an = _nodes[_ai] if _ai < len(_nodes) else None
        if (isinstance(_an, gimple_ctypes.UnaryOp) and _an.op == '*'
                and (gimple_ctypes.TypeLattice.is_list(_fat) or gimple_ctypes.TypeLattice.is_word(_fat))):
            _src = _fav
            if gimple_ctypes.TypeLattice.is_word(_fat):
                _src = _as_str(gen._materialize_as_list('int64_t', _fav))
            gen._emit_call('void', '', 'mojo_format_words_extend',
                           [('MojoList *', lst), ('MojoList *', _src)])
            continue
        # `**d` is a DICT SPREAD, not a positional argument: its entries are
        # the format's named fields. Handing the dict over as one positional
        # value rendered it as `{...}` (or its address), so
        # `"{first} {last}".format(**d)` raised `KeyError: first` at run time.
        if (isinstance(_an, gimple_ctypes.UnaryOp) and _an.op == '**'
                and (gimple_ctypes.TypeLattice.is_dict(_fat)
                     or gimple_ctypes.TypeLattice.is_word(_fat))):
            if kd is None:
                kd = gen._rt_call('MojoDict *', 'mojo_dict_new', [])
            _dsrc = _fav
            if not gimple_ctypes.TypeLattice.is_dict(_fat):
                _dsrc = gen._coerce_to_type('int64_t', 'MojoDict *', _fav)
            gen._rt_void('mojo_dict_update', [kd, _dsrc])
            continue
        # `None` as a format argument is the shared None box, not the integer
        # 0 the literal lowers to, or `"{}".format(None)` said `0` where
        # CPython says `None` (strings/13, 14). The runtime renders the box
        # by its kind (`_fmt_render_word` -> `mojo_cstr_or_int_str`).
        if isinstance(_an, gimple_ctypes.NoneLiteral) or (
                isinstance(_an, gimple_ctypes.IdentExpr)
                and gimple_ctypes.TypeLattice.is_none_type(_as_str(_an.name))):
            _nw = gen._call_expr('int64_t', 'mojo_box_none', [])
            gen._rt_void('mojo_list_append_int', [lst, f"{_nw}"])
            continue
        if isinstance(_an, gimple_ctypes.BoolLiteral):
            # A bool is the int 1/0 word; the runtime renders its own kind as
            # True/False (`"{}".format(True)` said `1`).
            _bw = gen._call_expr(
                'int64_t', 'mojo_box_from_bool',
                [('int64_t', gen._to_int64(_fat, _fav))])
            gen._rt_void('mojo_list_append_int', [lst, f"{_bw}"])
            continue
        _w = _format_arg_word(gen, _fat, _fav)
        gen._rt_void('mojo_list_append_int', [lst, f"{_w}"])
    if kd is None:
        kd = gen._rt_call('MojoDict *', 'mojo_dict_new', [])
    for _kp in (kwargs or []):
        _kt, _kv = gen.lower_expr(_kp[1])
        if isinstance(_kp[1], gimple_ctypes.NoneLiteral) or (
                isinstance(_kp[1], gimple_ctypes.IdentExpr)
                and gimple_ctypes.TypeLattice.is_none_type(_as_str(_kp[1].name))):
            _w = gen._call_expr('int64_t', 'mojo_box_none', [])
        elif isinstance(_kp[1], gimple_ctypes.BoolLiteral):
            _w = gen._call_expr(
                'int64_t', 'mojo_box_from_bool',
                [('int64_t', gen._to_int64(_kt, _kv))])
        else:
            _w = _format_arg_word(gen, _kt, _kv)
        _kn = gen._new_val('char *', gen._intern_string(_as_str(_kp[0])))
        gen._rt_void('mojo_dict_set_int', [kd, _kn, f"{_w}"])
    return 'char *', gen._call_expr('char *', 'mojo_str_format_words',
                                    [('char *', tmpl), ('MojoList *', lst),
                                     ('MojoDict *', kd)])


def _free_fresh_str_arg(gen, node, ctype: str, val: str) -> None:
    """Free a fresh `char *` ARGUMENT of a str method once its runtime call has
    read it.

    The str arms whose runtime helper only reads its argument (the replacement
    and old string of `replace`, the needle of `find`/`index`/`rfind`/`count`/
    `startswith`/`endswith`, the separator of `split`) keep nothing: the
    helpers copy what they return. A fresh slice passed as one of them
    (`s.find(s[1:3])`) was therefore leaked on every evaluation. A named
    argument is not in `_fresh_vals` and is left alone; `node` must be the
    expression that produced `val`, which the shared predicate checks. Only
    `char *` is freed here: a fresh container passed to these arms (a tuple
    of affixes) is not something these runtime helpers are known to copy.
    """
    if node is None or not gimple_ctypes.TypeLattice.is_cstr(ctype):
        return
    ginf.free_fresh_read_operand(gen, node, ctype, val)


def _str_sep_arg(gen, sep_type: str, sep_val: str, sep_node) -> tuple:
    """The `(ctype, value)` to pass as a `str.split`/`rsplit` separator.

    The runtime's whitespace split is keyed on a NULL `char *`, but a `None`
    separator does not always arrive as one: a None LITERAL (or a flow-None
    local) lowers to the shared None BOX word, and `_emit_call`'s coercion
    to the pinned `char *` parameter cast that box pointer straight through
    -- the runtime then split on the box header's magic bytes as the literal
    separator and `"a b c d".split(None, 2)` returned the unsplit string
    (`min/str_split_max`). The bytes twin solved this first with
    `mojo_bytes_sep_or_none`; this is its str mirror. A statically-None
    separator is NULL here; a word-typed one goes through the helper, which
    answers NULL for the None box and unboxes a str box to its string (a
    plain pointer word passes through unchanged). An absent separator
    (`sep_node is None`) keeps the caller's `0` default."""
    if sep_node is None:
        return sep_type, sep_val
    if is_none_needle(gen, sep_node):
        return 'char *', '0'
    if gimple_ctypes.TypeLattice.is_word(sep_type):
        _conv = gen._cast('char *', sep_val)
        _sep = gen._call_expr('char *', 'mojo_str_sep_or_none',
                              [('char *', _conv), ('int64_t', sep_val)])
        return 'char *', _sep
    return sep_type, sep_val


def _lower_str_method(gen, ov: str, method: str, args: list, kwargs=None) -> tuple:
    """Lower char * string method calls."""
    args = expand_static_star_call_args(args)
    # Lower each argument exactly once. Calling self.lower_expr(a) twice
    # per argument (once for [0], once for [1]) used to re-run codegen for
    # the SAME subexpression, emitting it twice into the function body —
    # harmless for a pure literal, but for something with real codegen
    # side effects (e.g. `map(str, args)` inside `sep.join(map(str, args))`)
    # this duplicated the entire mojo_map(...) call and left the first,
    # unused copy's temp with a mismatched/dead type. See
    # CODEGEN_map_over_untyped_param_arg.
    arg_pairs = [gen.lower_expr(a) for a in args]
    loaded_args = []
    for at, av in arg_pairs:
        if av.startswith('_slit_') or av in gen._str_pool.values():
            av = gen._new_val(at, f'{av}')
        loaded_args.append(av)
    arg_vals = loaded_args
    stored_type = _var_spelling(gen, ov, 'char *')
    if (gimple_ctypes.TypeLattice.is_word(stored_type)
            or (gimple_ctypes.TypeLattice.is_pointer(stored_type)
                and not gimple_ctypes.TypeLattice.is_cstr(stored_type))):
        # A word holding the buffer, or a string handle type
        # (`MojoString *`, `MojoStr *`): the runtime takes a `char *`, and
        # in this codegen's model a String IS its char* buffer. Cast the
        # handle (or box the word) so the call's argument has the
        # parameter's type instead of a different pointer type.
        cstr_ov = gen._cast('char *', ov)
    else:
        cstr_ov = ov
    if method == '__len__':
        return 'int64_t', gen._rt_call('int64_t', 'mojo_str_codepoint_len', [f"{cstr_ov}"])
    if method == '__hash__' and len(args) == 1 and not kwargs:
        # Mojo's `String.__hash__(mut hasher)` (via StringSlice): fold the
        # bytes into the hasher word, which replicates the default
        # AHasher (runtime/fire_runtime.c). The no-argument Python form
        # keeps its existing dispatch. `arg_vals[0]` was lowered above.
        gen._emit_call('void', '', 'mojo_hasher_update_bytes',
                       [('int64_t', gen._cast('int64_t', arg_vals[0])),
                        ('char *', cstr_ov)])
        return 'int64_t', gen._new_val('int64_t', '0')
    if method == 'hex':
        # `str` has NO `hex` in Python — `'abc'.hex()` is an AttributeError.
        # This compiler had a `mojo_hex` for it (an INTEGER formatter, used
        # by the `%x` printf path), so the name resolved to a stub that
        # answered a raw int 0: `'abc'.hex()` printed 0, and `'ab'.hex(' ')`
        # printed 0 too. Raise the real AttributeError, the same shape
        # _BYTES_STR_ONLY_PREDICATES uses on the bytes side.
        gen._emit_call(
            'void', '', 'mojo_raise_attribute_error',
            [('char *', gen._intern_string("'str' object has no attribute 'hex'"))])
        return 'char *', gen._new_temp('char *')
    if method == 'group':
        return 'char *', cstr_ov
    if method in ('as_c_string_slice', 'unsafe_cstr_ptr', 'unsafe_ptr', 'data'):
        # A Mojo string is already represented as a bare char* here, so
        # these C-string accessors are identity — return the same pointer.
        return 'char *', cstr_ov
    _CSTR_METHODS: dict[str, str] = {
        'lower': 'string_lower', 'upper': 'string_upper',
        'strip': 'string_strip',
        'lstrip': 'mojo_str_lstrip', 'rstrip': 'mojo_str_rstrip',
    }
    if method == 'expandtabs':
        tabsize = arg_vals[0] if arg_vals else '8'
        return 'char *', gen._rt_call('char *', 'mojo_str_expandtabs', [f"{cstr_ov}", f"{tabsize}"])
    if method in ('removeprefix', 'removesuffix') and len(arg_vals) == 1:
        _affix = arg_vals[0]
        if not gimple_ctypes.TypeLattice.is_cstr(arg_pairs[0][0]):
            _affix = gen._call_expr('char *', 'mojo_word_as_text',
                                    [('int64_t', _held_word(gen, arg_pairs[0][0], arg_pairs[0][1]))])
        return 'char *', gen._rt_call('char *', f'mojo_str_{method}', [f"{cstr_ov}", _affix])
    if method == 'translate' and len(arg_vals) == 1:
        return 'char *', gen._rt_call(
            'char *', 'mojo_str_translate',
            [f"{cstr_ov}", gen._to_int64(arg_pairs[0][0], arg_pairs[0][1])])
    # casefold / swapcase / title / capitalize. None of these had a case
    # here, so each fell to the generic unknown-method stub and answered a
    # raw int 0 — printed as `0`, which is neither the string nor even a
    # plausible-looking false. `casefold` is additionally in
    # _BYTES_STR_ONLY_PREDICATES, because `b'a'.casefold()` is an
    # AttributeError: the method exists on str and not on bytes.
    _CSTR_CASE_METHODS: dict[str, str] = {
        'casefold': 'mojo_str_casefold', 'swapcase': 'mojo_str_swapcase',
        'title': 'mojo_str_title', 'capitalize': 'mojo_str_capitalize',
    }
    if method in _CSTR_CASE_METHODS:
        return 'char *', gen._rt_call('char *', _CSTR_CASE_METHODS[method], [f"{cstr_ov}"])
    # ljust / rjust / center / zfill: the runtime had the first three and none
    # was wired for a `char *` receiver, so each answered a raw int 0.
    if method in ('ljust', 'rjust', 'center', 'zfill'):
        _w = None
        _fill = None
        for _kn, _kv in (kwargs or []):
            if _as_str(_kn) == 'width':
                _wt, _wv = gen.lower_expr(_kv)
                _w = gen._to_int64(_wt, _wv)
            elif _as_str(_kn) == 'fillchar':
                _fill = gen.lower_expr(_kv)[1]
        if _w is None and arg_pairs:
            _w = gen._to_int64(arg_pairs[0][0], arg_vals[0])
        if _fill is None and len(arg_vals) > 1:
            _fill = arg_vals[1]
        if _w is None:
            _w = '0'
        if method == 'zfill':
            return 'char *', gen._rt_call('char *', 'mojo_str_zfill', [f"{cstr_ov}", f"{_w}"])
        if _fill is None:
            _fill = gen._new_val('char *', gen._intern_string(' '))
        return 'char *', gen._rt_call('char *', f'mojo_str_{method}',
                                      [f"{cstr_ov}", f"{_w}", f"{_fill}"])
    if method in _CSTR_METHODS:
        # `str.rstrip(chars)` / `str.lstrip(chars)` with a chars argument:
        # the plain mojo_str_rstrip/lstrip only strip whitespace and IGNORE
        # the argument, so `.rstrip(' *')` left the '*' on
        # ("MojoFunction *") — breaking gimple_codegen.py's own struct-
        # typedef dependency check (`base_type = field_type.rstrip(' *')`)
        # in the self-hosted binary and emitting structs out of order.
        if method in ('strip', 'rstrip', 'lstrip') and arg_vals:
            fn = {'strip': 'mojo_str_strip_chars', 'rstrip': 'mojo_str_rstrip_chars',
                  'lstrip': 'mojo_str_lstrip_chars'}[method]
            _a0t, _a0v = arg_pairs[0]
            if not gimple_ctypes.TypeLattice.is_cstr(_a0t) and not gimple_ctypes.TypeLattice.is_voidp(_a0t):
                _a0v = gen._coerce_to_type(_a0t, 'char *', _a0v)
            return 'char *', gen._rt_call('char *', fn, [f"{cstr_ov}", f"{_a0v}"])
        return 'char *', gen._rt_call('char *', _CSTR_METHODS[method], [f"{cstr_ov}"])
    if method == 'join':
        if arg_vals:
            iter_val = arg_vals[0]
            iter_type = arg_pairs[0][0] if arg_pairs else 'MojoList *'
            # DESIGN.html R1: shared with all()/any()/enumerate()/
            # bytes.join()/shlex.join() - see _materialize_as_list (real,
            # common Python idiom: `sep.join(some_dict)` joins its keys —
            # a real repro in std/builtin/simd.mojo).
            iter_val = gen._materialize_as_list(iter_type, iter_val)
            _jres = gen._call_expr('char *', 'mojo_str_join', [('char *', cstr_ov), ('MojoList *', iter_val)])
            # `mojo_str_join` copies every element into a new buffer and keeps
            # neither the list nor its strings, so a fresh iterable
            # (`",".join(s.split(","))`) is released behind the join. A name,
            # or an iterable that `_materialize_as_list` rebuilt, is not in
            # `_fresh_vals` under this value and is left alone.
            ginf.free_fresh_read_operand(gen, args[0], iter_type, iter_val)
            return 'char *', _jres
        t = gen._new_temp('char *')
        build.assign(gen, f'{t}', f'{cstr_ov}', f'  /* join: no iterable */')
        return 'char *', t
    # ── the `[start[, end]]` window family ───────────────────────────────────
    # startswith/endswith/find/index/rfind/rindex/count all take an optional
    # window, and it used to be DROPPED on every one of them: each arm took
    # only its needle and called the no-window runtime helper, so
    # `s.startswith(p, i)` compared from byte 0 and `s.rfind(sep, 0, n)` /
    # `s.count(sep, 0, n)` searched the WHOLE string.
    #
    # That is not a local imprecision — it is what stopped the self-hosted
    # compiler from compiling its own source. `fire_compiler.py`'s
    # `_scan_string_end` asks `src.startswith(delim, j)` whether the literal
    # opening at `i` closes at `j`, and `_unterminated_quote_pos` asks
    # `line.startswith(delim, i)` the same; answered against byte 0 they are
    # "does the whole FILE start with this delimiter", which is false for every
    # file not beginning with a quote. So every source with an ordinary string
    # literal was refused as "unterminated string literal" (25 of the 46
    # bootstrap inputs, exit 1) and the 21 that DO begin with a `"""` docstring
    # matched at every position instead — so every literal "ended" one
    # character in and the file collapsed to a 2-token stream (just EOF) where
    # the reference has tens of tokens. The exit-1 class and the
    # silent-empty-dump class of the stage2 empty-dump bug (its doc was deleted with the fix)
    # are therefore the SAME defect. `_src_loc`'s `src.count('\n', 0, pos)` /
    # `src.rfind('\n', 0, pos)` are how those diagnostics came to report a
    # NEGATIVE column.
    #
    # `_range_opts` is the resolver the bytes half of this file already uses
    # for the identical Python surface (`mojo_bytes_find_from` and friends),
    # and the `_from` runtime helpers clamp the window the same way; the no-
    # window call site still gets the 2-argument helper, so nothing that does
    # not pass a window changes shape.
    if method in ('startswith', 'endswith') and arg_vals:
        # The runtime answers an int; Python answers a bool, and so does
        # `exprtypes` for this call. Declaring the raw int here made
        # `print(f.startswith("x"))` on a word receiver print `1`.
        is_start = method == 'startswith'
        arg0_type = arg_pairs[0][0] if arg_pairs else 'char *'
        arg0_val = arg_vals[0]
        st, sp, full_window = _str_window(gen, args, kwargs)
        if full_window and gimple_ctypes.TypeLattice.is_word_or_list(arg0_type):
            # A tuple of affixes, or a word that may be one: see
            # mojo_str_startswith_word.
            fn = 'mojo_str_startswith_word' if is_start else 'mojo_str_endswith_word'
            _pw = gen._to_int64(arg0_type, arg0_val)
            t = gen._call_expr('int', fn, [('char *', cstr_ov), ('int64_t', _pw)])
        elif full_window and gimple_ctypes.TypeLattice.is_char(arg0_type):
            fn = 'mojo_str_startswith_char' if is_start else 'mojo_str_endswith_char'
            t = gen._new_temp('int')
            gen._emit_call('int', t, fn, [('char *', cstr_ov), ('char', arg0_val)])
        elif full_window:
            fn = 'mojo_str_startswith' if is_start else 'mojo_str_endswith'
            t = gen._call_expr('int', fn, [('char *', cstr_ov), (arg0_type, arg0_val)])
        else:
            fn = 'mojo_str_startswith_from' if is_start else 'mojo_str_endswith_from'
            ntype, nval = _cstr_needle(gen, arg0_type, arg0_val)
            t = gen._call_expr('int', fn, [
                ('char *', cstr_ov), (ntype, nval),
                ('int64_t', st), ('int64_t', sp)])
        _free_fresh_str_arg(gen, args[0], arg0_type, arg0_val)
        return '_Bool', gen._cmp(f"{t}", '!=', '0')
    if method in ('find', 'index', 'rfind', 'rindex', 'count') and arg_vals:
        # index and rindex are find and rfind with ValueError instead of -1
        # on a miss: they share the search helper and wrap the result in
        # mojo_index_or_raise (see _index_or_raise). find and rfind keep -1.
        # This is the same split CPython makes; the compiled path used to
        # answer -1 for rindex too (it shared rfind's helper unwrapped).
        raising = method in ('index', 'rindex')
        sep_type = arg_pairs[0][0] if arg_pairs else 'char *'
        st, sp, full_window = _str_window(gen, args, kwargs)
        if full_window:
            fn = {'count': 'mojo_str_count',
                  'rfind': 'mojo_str_rfind', 'rindex': 'mojo_str_rfind',
                  'find': 'mojo_str_find', 'index': 'mojo_str_find'}[method]
            _at = gen._call_expr('int64_t', fn,
                                 [('char *', cstr_ov), (sep_type, arg_vals[0])])
            _free_fresh_str_arg(gen, args[0], sep_type, arg_vals[0])
            if raising:
                _at = _index_or_raise(gen, _at, '"substring not found"')
            return 'int64_t', _at
        if method == 'count':
            fn = 'mojo_str_count_from'
        elif method in ('rfind', 'rindex'):
            fn = 'mojo_str_rfind_from'
        else:
            fn = 'mojo_str_find_from'
        ntype, nval = _cstr_needle(gen, sep_type, arg_vals[0])
        _at = gen._call_expr('int64_t', fn, [
            ('char *', cstr_ov), (ntype, nval),
            ('int64_t', st), ('int64_t', sp)])
        _free_fresh_str_arg(gen, args[0], sep_type, arg_vals[0])
        if raising:
            _at = _index_or_raise(gen, _at, '"substring not found"')
        return 'int64_t', _at
    if method == 'split':
        # No-arg split() (or split(None)) means whitespace-split — was
        # `and arg_vals`-gated, so the no-arg call fell through to the
        # unknown-method stub (silently an empty list). Real bug found
        # via py_cflags = getenv_output.strip().split() corrupting a
        # subprocess argv (see mojo_str_split's doc comment).
        sep_type = arg_pairs[0][0] if arg_pairs else 'char *'
        sep_val = arg_vals[0] if arg_vals else '0'
        sep_node = args[0] if args else None
        # `split(sep, maxsplit)` / `split(maxsplit=n)`: the limit was dropped,
        # so `"a,b,,c".split(",", 1)` split at every comma.
        _ms = arg_vals[1] if len(arg_vals) > 1 else None
        _ms_t = arg_pairs[1][0] if len(arg_pairs) > 1 else 'int64_t'
        for _kn, _kv in (kwargs or []):
            if _as_str(_kn) == 'maxsplit':
                _ms_t, _ms = gen.lower_expr(_kv)
            elif _as_str(_kn) == 'sep':
                sep_type, sep_val = gen.lower_expr(_kv)
                sep_node = _kv
        _sep_t, _sep_v = _str_sep_arg(gen, sep_type, sep_val, sep_node)
        if _ms is not None:
            t = gen._call_expr('MojoList *', 'mojo_str_split_n',
                               [('char *', cstr_ov), (_sep_t, _sep_v),
                                ('int64_t', gen._to_int64(_ms_t, _ms))])
            _free_fresh_str_arg(gen, sep_node, sep_type, sep_val)
            _elem_put(gen, t, 'char *')
            return 'MojoList *', t
        t = gen._call_expr('MojoList *', 'mojo_str_split', [('char *', cstr_ov), (_sep_t, _sep_v)])
        _free_fresh_str_arg(gen, sep_node, sep_type, sep_val)
        _elem_put(gen, t, 'char *')
        return 'MojoList *', t
    if method == 'rsplit':
        sep_type = arg_pairs[0][0] if arg_pairs else 'char *'
        sep_val = arg_vals[0] if arg_vals else '0'
        sep_node = args[0] if args else None
        for _kn, _kv in (kwargs or []):
            if _as_str(_kn) == 'sep':
                sep_type, sep_val = gen.lower_expr(_kv)
                sep_node = _kv
        _sep_t, _sep_v = _str_sep_arg(gen, sep_type, sep_val, sep_node)
        maxsplit_val = arg_vals[1] if len(arg_vals) > 1 else '-1'
        t = gen._call_expr('MojoList *', 'mojo_str_rsplit',
                             [('char *', cstr_ov), (_sep_t, _sep_v), ('int64_t', maxsplit_val)])
        _elem_put(gen, t, 'char *')
        return 'MojoList *', t
    if method == 'splitlines':
        keepends = ''
        for _kn, _kv in (kwargs or []):
            if _as_str(_kn) == 'keepends':
                keepends = gen._to_int64(*gen.lower_expr(_kv))
        if arg_vals:
            keepends = gen._to_int64(arg_pairs[0][0], arg_vals[0])
        if keepends:
            t = gen._call_expr('MojoList *', 'mojo_str_splitlines_keep',
                                 [('char *', cstr_ov), ('int', keepends)])
        else:
            t = gen._call_expr('MojoList *', 'mojo_str_splitlines', [('char *', cstr_ov)])
        _elem_put(gen, t, 'char *')
        return 'MojoList *', t
    if method in ('partition', 'rpartition') and arg_vals:
        sep_type = arg_pairs[0][0] if arg_pairs else 'char *'
        fn = 'mojo_str_partition' if method == 'partition' else 'mojo_str_rpartition'
        t = gen._call_expr('MojoList *', fn, [('char *', cstr_ov), (sep_type, arg_vals[0])])
        _elem_put(gen, t, 'char *')
        return 'MojoList *', t
    if method == 'replace' and len(arg_vals) >= 2 and (
            len(arg_vals) >= 3 or any(_as_str(_kn) == 'count' for _kn, _kv in (kwargs or []))):
        # `replace(old, new, count)`: the count was dropped (every occurrence
        # was replaced).
        _cnt_t, _cnt = ('int64_t', '-1')
        if len(arg_vals) >= 3:
            _cnt_t, _cnt = arg_pairs[2]
        for _kn, _kv in (kwargs or []):
            if _as_str(_kn) == 'count':
                _cnt_t, _cnt = gen.lower_expr(_kv)
        _o0t, _o0v = arg_pairs[0]
        _o1t, _o1v = arg_pairs[1]
        t = gen._call_expr('char *', 'mojo_str_replace_n',
                           [('char *', cstr_ov), (_o0t, arg_vals[0]), (_o1t, arg_vals[1]),
                            ('int64_t', gen._to_int64(_cnt_t, _cnt))])
        _free_fresh_str_arg(gen, args[0], _o0t, arg_vals[0])
        _free_fresh_str_arg(gen, args[1], _o1t, arg_vals[1])
        gen._fresh_vals.add(t)
        return 'char *', t
    if method == 'replace' and len(arg_vals) >= 2:
        arg0_type = arg_pairs[0][0] if len(arg_pairs) > 0 else 'char *'
        arg1_type = arg_pairs[1][0] if len(arg_pairs) > 1 else 'char *'
        # `_char_replace_impl` takes words, so nothing downstream opens a boxed
        # `old`/`new` (a loop target unpacked from a tuple of pairs): the box
        # itself was searched for, and the replace silently did nothing.
        _old_t, _old_v = arg0_type, arg_vals[0]
        if gimple_ctypes.TypeLattice.is_word(arg0_type):
            _old_t, _old_v = 'char *', gen._call_expr(
                'char *', 'mojo_word_cstr_value', [('int64_t', arg_vals[0])])
        _new_t, _new_v = arg1_type, arg_vals[1]
        if gimple_ctypes.TypeLattice.is_word(arg1_type):
            _new_t, _new_v = 'char *', gen._call_expr(
                'char *', 'mojo_word_cstr_value', [('int64_t', arg_vals[1])])
        t = gen._new_temp('int64_t')
        gen._emit_call('int64_t', t, '_char_replace_impl',
                         [('char *', cstr_ov), (_old_t, _old_v), (_new_t, _new_v)])
        _free_fresh_str_arg(gen, args[0], arg0_type, arg_vals[0])
        _free_fresh_str_arg(gen, args[1], arg1_type, arg_vals[1])
        _rep = gen._cast('char *', t)
        gen._fresh_vals.add(_rep)   # _char_replace_impl always returns a copy
        return 'char *', _rep
    # Character-class predicates (str.isalnum/isdigit/...) — real runtime
    # helpers, previously hardcoded-0 stubs (always False), which broke
    # e.g. fire_compiler.py's own `raw[i].isdigit()` / `prev.isalnum()`.
    # All ten go through the runtime's one shared kernel, so this table and
    # the `bytes` one (_bytes_is_kind) cannot drift apart — they are the
    # same Python rules, and while they were two hand-written copies the
    # bytes copy answered `b''.isalpha()` True and `b'ab1'.islower()` False.
    # istitle/isascii/isprintable/isnumeric were missing here entirely and
    # fell to the generic stub as a raw int 0 — printed as `0`, not `False`,
    # and `True`/`False`-incompatible for `"".isprintable()`.
    _STR_PREDICATES = {
        'isalnum': 'mojo_str_isalnum', 'isdigit': 'mojo_str_isdigit',
        'isalpha': 'mojo_str_isalpha', 'isspace': 'mojo_str_isspace',
        'isupper': 'mojo_str_isupper', 'islower': 'mojo_str_islower',
        'istitle': 'mojo_str_istitle', 'isascii': 'mojo_str_isascii',
        'isprintable': 'mojo_str_isprintable', 'isnumeric': 'mojo_str_isnumeric',
        'isidentifier': 'mojo_str_isidentifier',
    }
    if method in _STR_PREDICATES and not arg_vals:
        t = gen._new_temp('int')
        gen._emit_call('int', t, _STR_PREDICATES[method], [('char *', cstr_ov)])
        return '_Bool', gen._cmp(f"{t}", '!=', '0')
    # pathlib.Path.readlink() — this codegen has no real symlink-target
    # resolution (no runtime helper exists), so honestly stub to an
    # identity passthrough of the receiver rather than falling to the
    # generic 'int' stub below — same simplification precedent as the
    # GIMPLE path's own isfile/normpath/relpath stubs elsewhere in this
    # file ("normpath/relpath -> identity"). Without this, ANY chained
    # `path / other_path.readlink()` (a real Path.readlink() call site
    # feeding straight into `/`, e.g. Apple/testbed/__main__.py's
    # symlink-rewriting helper) hit the generic 'int' stub, producing a
    # hard "invalid operands to binary / (have 'char *' and 'int')"
    # compile error instead of just an honestly-approximate stub value.
    if method == 'resolve':
        # pathlib.Path.resolve() (strict=False) on a path-shaped char*
        # value — real runtime support via POSIX realpath(3), mirroring
        # the os.path helper family this table already dispatches to
        # (int64_t_basename/int_dirname/...). Python's strict=False
        # convention (unresolvable tail returned as-is, never raised) is
        # implemented inside int64_t_realpath itself. Without this,
        # `Path(x).resolve()` fell to the scalar-stub passthrough (the
        # receiver typed int64_t), which silently kept a RELATIVE path
        # where real Python returns an absolute one.
        return 'char *', gen._call_expr('char *', 'int64_t_realpath',
                                        [('char *', cstr_ov)])
    if method == 'format':
        return _lower_str_format_call(gen, cstr_ov, arg_pairs, kwargs, args)
    if method == '__fspath__' and not arg_vals:
        # String.__fspath__ (stdlib string.mojo) returns the receiver
        # UNCHANGED — in this codegen's model a String IS its char* buffer,
        # so the call is the identity: no stub, no runtime hop. This is the
        # os.fspath-shaped call site the stdlib `getsize`/`stat` family
        # spells (`stat(path.__fspath__())` in std/os/path/path.mojo), and
        # the generic 'int' 0-stub below made it a dangling `stat(0)` — the
        # wrong value where the real answer is the path itself. (Non-String
        # receivers — Path objects — never reach this char*-receiver
        # handler, so this cannot mask a real fspath on them.)
        return 'char *', cstr_ov
    # PART 6 (2026-10-23, family S): the StringSlice / StaticString method
    # subset test/collections/string/test_iterators.mojo pins — the measured
    # char*-intrinsic set. `byte_length` / `count_codepoints` are real
    # runtime reads of the char* buffer (`mojo_strlen` / the existing
    # `mojo_str_codepoint_len` UTF-8 scan the `__len__` branch above already
    # uses — no new runtime helper). `as_bytes` boxes the char* into a WORD
    # with the pre-branch static type (the zero stub was int64): a real
    # MojoBytes* here broke a MEASURED consumer — test/collections/
    # string/test_utf8's comptime list `List("a".as_bytes())` element joins
    # its static type into the `materialize[...]() ` unroll's loop variable
    # (the first-decl-wins `_declare_var` in emit_loops), and the sibling
    # list-literal elements then refused (`cannot coerce MojoList * to
    # MojoBytes *` — the C->E the first full sweep of this piece surfaced).
    # The pinned `s.as_bytes()[i]` byte value does NOT come from this return
    # type: _lower_subscript special-cases the subscript-on-as_bytes() shape
    # (mojo_bytes_from_cstr + mojo_bytes_get_checked — the existing MojoBytes
    # subscript arm's own runtime pair) without changing what `as_bytes()`
    # returns to any other consumer. `bytes` / `codepoints` /
    # `codepoint_slices_reversed` construct the hand-built in-TU iterator
    # struct the elab factory seed registered for this compile; the
    # `in gen.struct_field_types` gate keeps a call in a compile the seed
    # did not register on the pre-branch zero stub (byte-identical old
    # behaviour) rather than emitting a call to an undefined `_alloc_`.
    if method == 'byte_length' and not arg_vals:
        return 'int64_t', gen._call_expr('int64_t', 'mojo_strlen',
                                         [('char *', cstr_ov)])
    if method == 'count_codepoints' and not arg_vals:
        return 'int64_t', gen._rt_call('int64_t', 'mojo_str_codepoint_len', [f"{cstr_ov}"])
    if method == 'as_bytes' and not arg_vals:
        _wp = gen._cast('void *', f"{cstr_ov}")
        t = gen._cast('int64_t', _wp)
        return 'int64_t', t
    if method in ('bytes', 'codepoints', 'codepoint_slices_reversed') \
            and not arg_vals:
        _sn = {'bytes': '_SIterBytes', 'codepoints': '_SIterCodepoints',
               'codepoint_slices_reversed': '_SIterCodepointSlices'}[method]
        if _sn in (gen.struct_field_types or {}):
            t = gen._rt_call(f'{_sn} *', f"_alloc_{_sn}", [f"{cstr_ov}"])
            return f'{_sn} *', t
    if method == 'encode':
        # str.encode(encoding='utf-8', errors='strict') -> bytes. It was an
        # identity stub typed char*, so `s.encode()` printed as the str and
        # `len()` of it counted UTF-8 codepoints' bytes wrong. The result is a
        # real MojoBytes * (the same runtime constructor `bytes(s)` uses). The
        # encoding is passed through as a char*; the runtime's
        # mojo_bytes_from_str resolves it against its codec table (utf-8,
        # ascii, latin-1; anything else is a LookupError). `errors` is the
        # second positional argument or the `errors=` keyword, forwarded to
        # the runtime, which honours strict (default), replace and ignore.
        if arg_pairs:
            _enc = arg_pairs[0]
        else:
            _enc = next(((gen.lower_expr(_kv)) for _kn, _kv in (kwargs or [])
                         if _kn == 'encoding'), None)
        if _enc is None:
            _enc_val = gen._intern_string('utf-8')
        else:
            _enc_val = _enc[1] if gimple_ctypes.TypeLattice.is_cstr(_enc[0]) else gen._coerce_to_type(_enc[0], 'char *', _enc[1])
        # `s.encode("ascii", "replace")` passes `errors` positionally; it was
        # read from the keyword only, so the positional handler was dropped and
        # every codec ran strict (UnicodeEncodeError where CPython replaces).
        if len(arg_pairs) > 1:
            _err = arg_pairs[1]
        else:
            _err = next(((gen.lower_expr(_kv)) for _kn, _kv in (kwargs or [])
                         if _kn == 'errors'), None)
        if _err is None:
            _err_val = gen._intern_string('strict')
        else:
            _err_val = _err[1] if gimple_ctypes.TypeLattice.is_cstr(_err[0]) else gen._coerce_to_type(_err[0], 'char *', _err[1])
        _enc_b = gen._call_expr('MojoBytes *', 'mojo_bytes_from_str',
                                [('char *', cstr_ov), ('char *', _enc_val), ('char *', _err_val)])
        # `mojo_bytes_from_str` always allocates: note the result fresh so a
        # read-once consumer (`len(s.encode())`) releases it behind its read,
        # the same credit `_lc_bytes_ctor` gives `bytes(s)`. A name or return
        # claims it through the usual bind path.
        ginf.note_fresh_result(gen, _enc_b)
        return 'MojoBytes *', _enc_b
    if method in ('decode', 'readlink'):
        return gen._stub_result('char *', cstr_ov, f'TODO: {method}')
    # Unknown method on char* — stub
    return gen._stub_result('int', '0', f'TODO: char*.{method}')


# Bytes methods that return a NEW bytes value (never a str).
_BYTES_RETURNING_METHODS = frozenset({
    'replace', 'strip', 'lstrip', 'rstrip', 'upper', 'lower',
    'split', 'rsplit', 'splitlines', 'join',  # (split family returns list — handled explicitly)
})


def _coerce_to_bytes(gen, t: str, v: str) -> str:
    """Coerce a lowered (type, value) to a `MojoBytes *` C value."""
    if gimple_ctypes.TypeLattice.is_bytes(t):
        return v
    if gimple_ctypes.TypeLattice.is_cstr(t):
        return gen._call_expr('MojoBytes *', 'mojo_bytes_from_str',
                              [('char *', v), ('char *', '"utf-8"'), ('char *', '"strict"')])
    # narrow scalar: widen through int64_t then route through the
    # chokepoint (safe - a scalar can never be a different container kind).
    if (gimple_ctypes.TypeLattice.is_int_word_or_bool(t) or gimple_ctypes.TypeLattice.is_char(t)):
        v = gen._cast('int64_t', v)
        return gen._coerce_to_type('int64_t', 'MojoBytes *', v)
    # Genuinely unknown pointer (DESIGN.html R3 exception, NOT routed
    # through the chokepoint): `t` could in principle be another
    # container-kind type reaching this generic fallback (e.g. an
    # ill-typed `some_bytes.startswith(a_list)`), which would hard-raise
    # via gen._coerce_to_type. Left as a direct cast; no real corpus
    # example of this actually firing on a non-bytes-like value found
    # during this pass.
    return gen._cast('MojoBytes *', v)


def _bytes_translate_arg(gen, node, pair) -> str:
    """One `bytes.translate` argument (the table, or the delete set) as a C
    `MojoBytes *`. `None` is NULL: the runtime reads a NULL table as "keep
    every byte" and a NULL delete as "delete nothing". `node` is the AST
    argument, `pair` its lowered (type, value).

    `None` is decided from the AST via `is_none_needle`, not from the lowered
    type: a None literal lowers to the boxed word `mojo_box_none()` (typed
    int64_t), so a check on void/void-pointer types missed it and the box was
    cast to a `MojoBytes *`, which crashed the binary."""
    if is_none_needle(gen, node):
        return 'NULL'
    return _coerce_to_bytes(gen, *pair)


def _bytes_is_kind(method: str) -> int | None:
    """Map a `bytes.isX()` predicate name to its MOJO_IS_* code (see
    mojo_is_kind in fire_runtime.c). Returns None for a non-predicate name.

    This is EXACTLY CPython's set for `bytes` — isalnum, isalpha, isascii,
    isdigit, islower, isspace, istitle, isupper — and nothing else. The
    list used to carry ten names on the strength of "Python defines only
    the ASCII flavours of these on bytes", which is not what CPython does:
    `isprintable` and `isnumeric` are `str`-only and `b'a'.isprintable()`
    is an AttributeError in CPython and in this compiler's own interpreter
    reference (myinterpreter.py leaves it to Python's bytes). Implementing
    them here answered a question nobody asked with a value that could not
    be right, so they are raised instead (_BYTES_STR_ONLY_PREDICATES)."""
    return {
        'isalpha': 0, 'isalnum': 1, 'isdigit': 2, 'isspace': 3,
        'isupper': 4, 'islower': 5, 'istitle': 6, 'isascii': 8,
    }.get(method)


# `str`-only predicates: real names that are NOT `bytes` methods, so the
# honest answer is the same AttributeError the interpreter gives. Raising
# beats both alternatives this used to have — implementing them (a silent
# value that disagrees with CPython on the only inputs that reach it) and
# dropping them (the generic unknown-method stub, a silent int 0 that also
# happens to be `False` for two of the ten and not for the rest).
#
# `casefold` is here for a different reason but the same answer: it is not a
# `str`-only method, it is a str-ONLY method (`'abc'.casefold()` is real), so
# `b'abc'.casefold()` is an AttributeError in CPython. It answered a silent
# int 0 here — the generic unknown-method stub, printed as `0` rather than
# even a plausible-looking False.
_BYTES_STR_ONLY_PREDICATES = ('isprintable', 'isnumeric', 'casefold')


def _raise_bytes_str_only_predicate(gen, method: str) -> None:
    """Emit the real AttributeError for a `str`-only predicate asked of a
    `bytes` receiver. `_lower_struct_attr_call` uses the same
    mojo_raise_attribute_error + dead-value convention: the raise longjmps,
    so the value the surrounding expression wants is dead on every path
    that reaches it and only has to typecheck."""
    gen._emit_call(
        'void', '', 'mojo_raise_attribute_error',
        [('char *', gen._intern_string(f"'bytes' object has no attribute '{method}'"))])


def _opt_arg(gen, args, kwargs, name, want, default):
    """Resolve one optional positional-or-keyword argument of a bytes /
    memoryview method: `args` is the positional list, `kwargs` the
    `[(str, Expr)]` pairs. Returns a lowered C value of type `want`.

    Positional lookup is by the parameter's position among the method's
    OPTIONAL parameters (`slot`, 0-based); an explicit keyword always wins
    over a positional, as in Python."""
    for k, v in (kwargs or []):
        if k == name:
            return gen.lower_expr(v)[1]
    if gimple_ctypes.TypeLattice.is_word(want):
        lo, hi = _OPT_SLOTS.get(name, (None, None))
        if lo is not None and len(args) > lo:
            return gen._to_int64(*gen.lower_expr(args[lo]))
    elif gimple_ctypes.TypeLattice.is_cstr(want) and args:
        t, v = gen.lower_expr(args[0])
        return v if gimple_ctypes.TypeLattice.is_cstr(t) else default
    elif gimple_ctypes.TypeLattice.is_bytes(want):
        lo, hi = _OPT_SLOTS.get(name, (None, None))
        if lo is not None and len(args) > lo:
            return _coerce_to_bytes(gen, *gen.lower_expr(args[lo]))
    return default


def _bytes_fill_char(gen, args, kwargs) -> str:
    """`ljust`/`rjust`/`center`'s `fillchar`, as the C `int` byte value the
    runtime's pad helper wants.

    CPython accepts ONE spelling: a one-byte `bytes` (`b'a'.ljust(4, b'.')`);
    an int is a TypeError there. This compiler also accepts the bare int
    (a fire extension, kept because the repo's own corpus and its
    `gimple_bytes_case_and_affix_methods` case use it), so both spellings
    have to resolve — and they are different C domains.

    The bytes spelling used to be resolved by asking `_opt_arg` for an
    `int64_t`, i.e. running `_to_int64` on a `MojoBytes *`: a
    pointer-to-integer cast whose low byte is a heap address, so
    `b'a'.ljust(4, b'.')` emitted a DIFFERENT wrong byte on every run. The
    length check cannot live here — the fill is not a compile-time
    constant — so it is mojo_bytes_fill_byte's, in the runtime, where it
    raises TypeError instead of silently padding with the first byte."""
    lo, _hi = _OPT_SLOTS['fillchar']
    for k, v in (kwargs or []):
        if k == 'fillchar':
            ft, fv = gen.lower_expr(v)
            break
    else:
        if len(args) <= lo:
            return '32'  # Python's default fillchar is a single space
        ft, fv = gen.lower_expr(args[lo])
    if gimple_ctypes.TypeLattice.is_bytes(ft):
        return gen._call_expr('int', 'mojo_bytes_fill_byte', [('MojoBytes *', fv)])
    if gimple_ctypes.TypeLattice.is_cstr(ft):
        # A str fillchar is what `b'a'.ljust(4, '.')` writes in Mojo's own
        # spelling; take its first byte, which for the one-character fill
        # this is written for is the whole thing.
        fv = _coerce_to_bytes(gen, ft, fv)
        return gen._call_expr('int', 'mojo_bytes_fill_byte', [('MojoBytes *', fv)])
    return gen._to_int64(ft, fv)


# Optional-parameter positional slots, per method family: (first_positional,
# last_positional) counted over the method's OPTIONAL parameters only (the
# required leading argument is handled separately by each case below).
_OPT_SLOTS = {
    'start': (0, 1), 'end': (1, 1), 'maxsplit': (1, 1), 'width': (0, 0),
    'fillchar': (1, 1), 'keepends': (0, 0), 'sep': (0, 0), 'upper': (1, 1),
    'do_left': (1, 2), 'do_right': (2, 2),
}


def _range_opts(gen, args, kwargs, first_optional):
    """Resolve the optional `[start[, end]]` of a find/index/count family
    call into a (start, stop) C pair, using the MOJO_SLICE_STOP_OMITTED
    sentinel for "not given" so the runtime's own clamping handles negatives
    and start > end exactly like Python's slice bounds."""
    start = '0'
    stop = 'MOJO_SLICE_STOP_OMITTED'
    for k, v in (kwargs or []):
        if k == 'start':
            start = gen._to_int64(*gen.lower_expr(v))
        elif k == 'end':
            stop = gen._to_int64(*gen.lower_expr(v))
    if len(args) > first_optional:
        start = gen._to_int64(*gen.lower_expr(args[first_optional]))
    if len(args) > first_optional + 1:
        stop = gen._to_int64(*gen.lower_expr(args[first_optional + 1]))
    return start, stop


def _str_window(gen, args, kwargs):
    """`(start, stop, is_no_window)` for a `str` method's optional
    `[start[, end]]`, over `_range_opts`'s sentinel spelling.

    Module-level and called only from the arms that actually take a window, for
    the reason `_range_opts` itself is not called at the top of
    `_lower_str_method`: it LOWERS the optional arguments it is handed, so
    calling it for a method that does not have them (`s.replace(a, b, n)`'s
    `b`/`n`) would emit a second, dead copy of those subexpressions into the
    function body — the exact duplication `_lower_str_method`'s own header
    comment is about. Deliberately not a nested closure for the same reason
    `fire_compiler.py` inlines its `pending_pad` flushes.
    """
    start, stop = _range_opts(gen, args, kwargs, 1)
    return start, stop, start == '0' and stop == 'MOJO_SLICE_STOP_OMITTED'


def _cstr_needle(gen, needle_type: str, needle_val: str) -> tuple:
    """`(ctype, value)` for a search needle, ready to drop into a call's
    argument list.

    A one-character argument can arrive typed `char` (`src.find('\\n', i)`),
    which is not a `char *` at all — so it is materialised through
    `mojo_char_to_str` here. Every OTHER type is passed through with its own
    type, NOT with the callee's: `_emit_call` coerces a mismatched argument
    against the callee's pinned parameter types (which is how an unannotated
    `delim = None` local — typed `int64_t` by its first assignment — reaches a
    `char *` parameter), and declaring the argument's type as what it is not
    would switch that coercion off and hand gcc an `int64_t` where it wants a
    pointer.
    """
    if gimple_ctypes.TypeLattice.is_char(needle_type):
        return 'char *', gen._call_expr('char *', 'mojo_char_to_str',
                                        [('char', needle_val)])
    return needle_type, needle_val


def _lower_bytes_method(gen, ov: str, method: str, args: list, kwargs=None) -> tuple:
    """Lower `MojoBytes *` method calls (mirrors _lower_str_method, but
    bytes-typed: .decode/.hex return char*, everything else returns bytes,
    split-family returns list-of-bytes)."""
    args = expand_static_star_call_args(args)
    arg_pairs = [gen.lower_expr(a) for a in args]

    if method == '__len__':
        return 'int64_t', gen._call_expr('int64_t', 'mojo_bytes_len', [('MojoBytes *', ov)])

    if method == 'decode':
        # bytes.decode(encoding='utf-8', errors='strict'): the codec is the
        # first positional or the `encoding=` keyword, the same shape as
        # str.encode's lowering in _lower_str_method. The default is interned.
        _enc = arg_pairs[0] if arg_pairs else None
        for k, v in (kwargs or []):
            if k == 'encoding':
                _enc = gen.lower_expr(v)
        if _enc is None:
            enc = gen._intern_string('utf-8')
        elif gimple_ctypes.TypeLattice.is_cstr(_enc[0]):
            enc = _enc[1]
        else:
            enc = gen._coerce_to_type(_enc[0], 'char *', _enc[1])
        # The handler is the second positional or the `errors=` keyword, the
        # same as str.encode above: `b"\xff".decode("ascii", "replace")` dropped
        # a positional handler and ran strict.
        if len(arg_pairs) > 1:
            _err = arg_pairs[1]
        else:
            _err = next(((gen.lower_expr(_kv)) for _kn, _kv in (kwargs or [])
                         if _kn == 'errors'), None)
        if _err is None:
            err = gen._intern_string('strict')
        else:
            err = _err[1] if gimple_ctypes.TypeLattice.is_cstr(_err[0]) else gen._coerce_to_type(_err[0], 'char *', _err[1])
        return 'char *', gen._call_expr('char *', 'mojo_bytes_decode',
                                        [('MojoBytes *', ov), ('char *', enc), ('char *', err)])

    # hashlib(...)'s `.update(data)`/`.hexdigest()` — see _lower_method_call's
    # `hashlib.blake2b/md5/...` construction, which types the accumulator as
    # a real `MojoBytes *` so it lands here instead of the receiver-type-
    # unknown dict/list/set guess-by-method-name heuristic.
    if method == 'update' and arg_pairs:
        pv = _coerce_to_bytes(gen, *arg_pairs[0])
        gen._emit_call('void', '', 'mojo_bytearray_extend', [('MojoBytes *', ov), ('MojoBytes *', pv)])
        return _mutator_none_value(gen)
    if method == 'hexdigest':
        return 'char *', gen._call_expr('char *', 'mojo_bytes_hash_hexdigest', [('MojoBytes *', ov)])
    if method == 'hex':
        # `bytes.hex()` takes NO arguments in Python (unlike `str.hex` —
        # and `str` has no `hex` at all, see the str case below). The
        # comment claiming that used to be the whole implementation: the
        # argument was dropped on the floor, so `b'abc'.hex(2)` answered the
        # same string as `b'abc'.hex()` where CPython raises TypeError.
        if arg_pairs or kwargs:
            gen._emit_call(
                'void', '', 'mojo_raise_type_error',
                [('char *', gen._intern_string("hex() takes no arguments"))])
        return 'char *', gen._call_expr('char *', 'mojo_bytes_hex', [('MojoBytes *', ov)])

    if method in ('startswith', 'endswith') and arg_pairs:
        pv = _coerce_to_bytes(gen, *arg_pairs[0])
        # The optional [start[, end]] window. It was silently DROPPED: the
        # call site passed only (bytes, prefix), so the comparison ran over
        # the whole string and `b'abc'.startswith(b'a', 1, 2)` answered True
        # where CPython says False. `_range_opts` is the same resolver the
        # find/index/count family below already uses, and the `_from`
        # variants clamp the window the same way.
        st, sp = _range_opts(gen, args, kwargs, 1)
        fn = ('mojo_bytes_startswith_from' if method == 'startswith'
              else 'mojo_bytes_endswith_from')
        t = gen._call_expr('int', fn, [('MojoBytes *', ov), ('MojoBytes *', pv),
                                       ('int64_t', st), ('int64_t', sp)])
        return '_Bool', gen._cmp(t, '!=', '0')

    # find/index/rindex/rfind/count. The needle is EITHER a bytes value or a
    # single byte as an int (`b.index(0x2c)` — the form bytearray's own
    # index/count are nearly always called with). Both take an optional
    # clamped [start[, end]] range.
    if method in ('find', 'index', 'rfind', 'rindex', 'count') and arg_pairs:
        backward = method in ('rfind', 'rindex')
        by_value = (gimple_ctypes.TypeLattice.is_int_word_or_bool(arg_pairs[0][0]) or gimple_ctypes.TypeLattice.is_char(arg_pairs[0][0]))
        st, sp = _range_opts(gen, args, kwargs, 1)
        full = st == '0' and sp == 'MOJO_SLICE_STOP_OMITTED'
        if by_value:
            v = gen._to_int64(*arg_pairs[0])
            if method == 'count':
                fn = 'mojo_bytes_count_int'
            elif backward:
                # find/rfind answer -1 when absent; index/rindex RAISE.
                # All four used to route to the raising pair, so
                # `b'abc'.find(b'z')` raised where CPython returns -1 —
                # the same conflation in the other direction that made
                # `index` answer -1.
                fn = 'mojo_bytes_rindex_int' if method == 'rindex' else 'mojo_bytes_rfind_int'
            else:
                fn = 'mojo_bytes_index_int' if method == 'index' else 'mojo_bytes_find_int'
            return 'int64_t', gen._call_expr('int64_t', fn,
                                             [('MojoBytes *', ov), ('int64_t', v),
                                              ('int64_t', st), ('int64_t', sp)])
        sv = _coerce_to_bytes(gen, *arg_pairs[0])
        if method == 'count':
            if full:
                return 'int64_t', gen._call_expr('int64_t', 'mojo_bytes_count',
                                                 [('MojoBytes *', ov), ('MojoBytes *', sv)])
            return 'int64_t', gen._call_expr('int64_t', 'mojo_bytes_count_from',
                                             [('MojoBytes *', ov), ('MojoBytes *', sv),
                                              ('int64_t', st), ('int64_t', sp)])
        if full and method in ('find', 'rfind'):
            fn = 'mojo_bytes_rfind' if backward else 'mojo_bytes_find'
            return 'int64_t', gen._call_expr('int64_t', fn,
                                             [('MojoBytes *', ov), ('MojoBytes *', sv)])
        fn = 'mojo_bytes_rfind_from' if backward else 'mojo_bytes_find_from'
        at = gen._call_expr('int64_t', fn,
                            [('MojoBytes *', ov), ('MojoBytes *', sv),
                             ('int64_t', st), ('int64_t', sp)])
        if method in ('index', 'rindex'):
            # `index`/`rindex` over a BYTES needle are the same search as
            # over a byte value, with the same difference in failure: -1 for
            # find/rfind, ValueError for index/rindex. Without this,
            # `b'abc'.index(b'z')` printed -1 with exit 0.
            return 'int64_t', _index_or_raise(gen, at, '"subsection not found"')
        return 'int64_t', at

    if method in ('split', 'rsplit'):
        # The separator is the first positional or the `sep=` keyword. An
        # absent one, or a None one, is the whitespace split: NULL to
        # mojo_bytes_split_max. Only an explicit zero-length `b''` may raise
        # "empty separator", so a None must never reach it as bytes. A None
        # is known statically (literal / flow-None) or only at run time (a
        # word-typed value that holds the None box).
        sep = 'NULL'
        sep_pair = arg_pairs[0] if arg_pairs else None
        sep_node = args[0] if args else None
        if sep_pair is None:
            for k, v in (kwargs or []):
                if k == 'sep':
                    sep_pair = gen.lower_expr(v)
                    sep_node = v
        if (sep_pair is not None and not gimple_ctypes.TypeLattice.is_void(sep_pair[0])
                and not is_none_needle(gen, sep_node)):
            if gimple_ctypes.TypeLattice.is_word(sep_pair[0]):
                # The word may be the None box. The conversion is unconditional
                # (a cast), and the helper picks NULL when the word is None.
                _conv = _coerce_to_bytes(gen, *sep_pair)
                sep = gen._call_expr('MojoBytes *', 'mojo_bytes_sep_or_none',
                                     [('MojoBytes *', _conv), ('int64_t', sep_pair[1])])
            else:
                sep = _coerce_to_bytes(gen, *sep_pair)
        maxsplit = 'MOJO_SLICE_STOP_OMITTED'
        for k, v in (kwargs or []):
            if k == 'maxsplit':
                maxsplit = gen._to_int64(*gen.lower_expr(v))
        if len(args) > 1:
            maxsplit = gen._to_int64(*arg_pairs[1])
        t = gen._call_expr('MojoList *', 'mojo_bytes_split_max',
                           [('MojoBytes *', ov), ('MojoBytes *', sep),
                            ('int64_t', maxsplit), ('int', '1' if method == 'rsplit' else '0')])
        _elem_put(gen, t, 'MojoBytes *')
        return 'MojoList *', t
    if method == 'splitlines':
        keepends = '0'
        for k, v in (kwargs or []):
            if k == 'keepends':
                keepends = gen._to_int64(*gen.lower_expr(v))
        if arg_pairs and not gimple_ctypes.TypeLattice.is_void(arg_pairs[0][0]):
            keepends = gen._to_int64(*arg_pairs[0])
        t = gen._call_expr('MojoList *', 'mojo_bytes_splitlines_keep',
                           [('MojoBytes *', ov), ('int', keepends)])
        _elem_put(gen, t, 'MojoBytes *')
        return 'MojoList *', t
    if method in ('partition', 'rpartition') and arg_pairs:
        sep = _coerce_to_bytes(gen, *arg_pairs[0])
        fn = 'mojo_bytes_rpartition' if method == 'rpartition' else 'mojo_bytes_partition'
        t = gen._call_expr('MojoList *', fn, [('MojoBytes *', ov), ('MojoBytes *', sep)])
        _elem_put(gen, t, 'MojoBytes *')
        return 'MojoList *', t

    if method == 'join' and arg_pairs:
        # DESIGN.html R1/R5: shared with all()/any()/enumerate()/str.join()/
        # shlex.join() - see _materialize_as_list (`b''.join(some_dict)`
        # joins its keys, real Python semantics); a genuinely-unknown boxed
        # handle is now also runtime-guarded (mojo_is_registered_dict/_set)
        # there instead of blindly assuming list.
        it = gen._materialize_as_list(arg_pairs[0][0], arg_pairs[0][1])
        _je = gen._elem_types.get(_gmm_as_str(it)) or gen._elem_types.get(arg_pairs[0][1])
        if _je and gen._bytes_subclass_of(_je):
            # Elements are `class X(bytes)` instances — `b''.join(...)`
            # operates on their `_data: MojoBytes *` payloads, not the
            # struct pointers. Build a converted MojoBytes* list first.
            # See bugs/COMPILE_FAIL_zipfile___init__.md.
            _conv = gen._rt_call('MojoList *', 'mojo_list_new', [])
            _jlen = gen._rt_call('int64_t', 'mojo_list_len', [f"{it}"])
            _ji = gen._new_temp('int64_t')
            build.assign(gen, f'{_ji}', f'0')
            _bc = gen._new_bb(); _bb = gen._new_bb(); _ba = gen._new_bb()
            gen._goto(_bc)
            gen._emit_label(_bc)
            _jc = gen._cmp(_ji, '<', _jlen)
            gen._cond_goto(_jc, _bb, _ba)
            gen._emit_label(_bb)
            _raw = gen._cast(
                _je, gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [f"{it}", f"{_ji}"]))
            _pl = gen._new_val('int64_t', f"(int64_t) {_raw}->_data")
            gen._emit_call('void', '', 'mojo_list_append_int',
                           [('MojoList *', _conv), ('int64_t', _pl)])
            gen._binop_into(_ji, _ji, '+', '1')
            gen._goto(_bc)
            gen._emit_label(_ba)
            it = _conv
        return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_bytes_join',
                                             [('MojoBytes *', ov), ('MojoList *', it)])

    if method == 'replace' and arg_pairs:
        # `replace(old, new, count=-1)` — count 0 is a legal no-op replace.
        a0 = _coerce_to_bytes(gen, *arg_pairs[0])
        a1 = _coerce_to_bytes(gen, *arg_pairs[1])
        if len(arg_pairs) < 3 and not any(k == 'count' for k, _ in (kwargs or [])):
            return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_bytes_replace',
                                                [('MojoBytes *', ov), ('MojoBytes *', a0),
                                                 ('MojoBytes *', a1)])
        cnt = 'MOJO_SLICE_STOP_OMITTED'
        for k, v in (kwargs or []):
            if k == 'count':
                cnt = gen._to_int64(*gen.lower_expr(v))
        if len(arg_pairs) > 2:
            cnt = gen._to_int64(*arg_pairs[2])
        return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_bytes_replace_n',
                                            [('MojoBytes *', ov), ('MojoBytes *', a0),
                                             ('MojoBytes *', a1), ('int64_t', cnt)])

    if method in ('strip', 'lstrip', 'rstrip'):
        chars = 'NULL'
        if arg_pairs and not gimple_ctypes.TypeLattice.is_void(arg_pairs[0][0]):
            chars = _coerce_to_bytes(gen, *arg_pairs[0])
        do_left = '1' if method in ('strip', 'lstrip') else '0'
        do_right = '1' if method in ('strip', 'rstrip') else '0'
        return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_bytes_strip',
                                             [('MojoBytes *', ov), ('MojoBytes *', chars),
                                              ('int', do_left), ('int', do_right)])

    if method in ('upper', 'lower'):
        fn = 'mojo_bytes_upper' if method == 'upper' else 'mojo_bytes_lower'
        return 'MojoBytes *', gen._call_expr('MojoBytes *', fn, [('MojoBytes *', ov)])

    if method in ('title', 'capitalize', 'swapcase'):
        return 'MojoBytes *', gen._call_expr('MojoBytes *', f'mojo_bytes_{method}',
                                             [('MojoBytes *', ov)])

    if method in ('ljust', 'rjust', 'center', 'zfill'):
        # `width` is a named parameter, so `b'a'.ljust(width=4, fillchar=b'.')`
        # is legal Python and must not read the KEYWORD's value as the width:
        # taking arg_pairs[0] unconditionally made that call pad with the
        # width taken from `fillchar` and answered b'a'. The keyword wins,
        # then the first positional, as in Python.
        width = None
        for k, v in (kwargs or []):
            if k == 'width':
                width = gen._to_int64(*gen.lower_expr(v))
        if width is None:
            width = gen._to_int64(*arg_pairs[0]) if arg_pairs else '0'
        if method == 'zfill':
            return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_bytes_zfill',
                                                [('MojoBytes *', ov), ('int64_t', width)])
        fill = _bytes_fill_char(gen, args, kwargs)
        return 'MojoBytes *', gen._call_expr('MojoBytes *', f'mojo_bytes_{method}',
                                             [('MojoBytes *', ov), ('int64_t', width),
                                              ('int', fill)])

    if method in ('removeprefix', 'removesuffix') and arg_pairs:
        pv = _coerce_to_bytes(gen, *arg_pairs[0])
        return 'MojoBytes *', gen._call_expr('MojoBytes *', f'mojo_bytes_{method}',
                                             [('MojoBytes *', ov), ('MojoBytes *', pv)])

    if method == 'translate' and arg_pairs:
        # `b.translate(table[, delete])`. The second positional (or the
        # `delete=` keyword) is a delete SET; both are optional, and `None`
        # for either is CPython's own spelling of "no table" / "no delete
        # set", which lowers to a NULL pointer. `None` is recognised from
        # the AST (`_bytes_none_arg`), not from the lowered type: it lowers
        # to a boxed word, not a void pointer.
        tbl = _bytes_translate_arg(gen, args[0], arg_pairs[0])
        dele = 'NULL'
        for k, v in (kwargs or []):
            if k == 'delete':
                dele = _bytes_translate_arg(gen, v, gen.lower_expr(v))
        if len(arg_pairs) > 1:
            dele = _bytes_translate_arg(gen, args[1], arg_pairs[1])
        return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_bytes_translate',
                                             [('MojoBytes *', ov), ('MojoBytes *', tbl),
                                              ('MojoBytes *', dele)])

    if method == 'expandtabs':
        # `tabsize` is a named parameter, so `b.expandtabs(tabsize=4)` is
        # legal Python: the keyword wins, then the first positional, and
        # omitting both means CPython's default of 8. There was no bytes
        # case at all, so every spelling answered a raw int 0.
        tabsize = None
        for k, v in (kwargs or []):
            if k == 'tabsize':
                tabsize = gen._to_int64(*gen.lower_expr(v))
        if tabsize is None:
            tabsize = gen._to_int64(*arg_pairs[0]) if arg_pairs else '8'
        return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_bytes_expandtabs',
                                             [('MojoBytes *', ov), ('int64_t', tabsize)])

    _is_kind = _bytes_is_kind(method)
    if _is_kind is not None:
        t = gen._call_expr('int', 'mojo_bytes_is', [('MojoBytes *', ov), ('int', str(_is_kind))])
        return '_Bool', gen._cmp(t, '!=', '0')

    if method in _BYTES_STR_ONLY_PREDICATES:
        _raise_bytes_str_only_predicate(gen, method)
        return gen._stub_result('_Bool', '0', f'bytes.{method}() — raises at runtime')

    if method in ('encode',):
        return 'MojoBytes *', ov

    # ── bytearray mutation (bytearray shares the MojoBytes * C type) ──────
    # Every mutator answers Python's `None` (`_mutator_none_value`). These
    # arms used to return `('void', ov)` -- the RECEIVER as a void value --
    # so a mutator used as a value either declared a void temp (GCC:
    # "variable or field '_tN' declared void") or printed the receiver's
    # pointer instead of `None`.
    if method == 'append' and arg_pairs:
        v = gen._to_int64(*arg_pairs[0])
        gen._rt_void('mojo_bytearray_append', [ov, f"{v}"])
        return _mutator_none_value(gen)
    if method == 'extend' and arg_pairs:
        other = _coerce_to_bytes(gen, *arg_pairs[0])
        gen._rt_void('mojo_bytearray_extend', [ov, f"{other}"])
        return _mutator_none_value(gen)
    if method == 'insert' and arg_pairs:
        i = gen._to_int64(*arg_pairs[0])
        v = gen._to_int64(*arg_pairs[1])
        gen._rt_void('mojo_bytearray_insert', [ov, f"{i}", f"{v}"])
        return _mutator_none_value(gen)
    if method == 'remove' and arg_pairs:
        v = gen._to_int64(*arg_pairs[0])
        gen._rt_void('mojo_bytearray_remove', [ov, f"{v}"])
        return _mutator_none_value(gen)
    if method == 'reverse':
        # No arm meant the stub below answered 0 and never reversed. The
        # runtime's reversed-bytes copy spliced over the receiver's whole
        # length is the in-place reverse (the `clear` arm's splice form).
        _rev = gen._call_expr('MojoBytes *', 'mojo_bytes_reverse', [('MojoBytes *', ov)])
        gen._rt_void('mojo_bytearray_splice', [ov, '0', f"mojo_bytes_len ({ov})", _rev])
        gen._rt_void('mojo_bytes_free', [_rev])
        return _mutator_none_value(gen)
    if method == 'pop':
        i = gen._to_int64(*arg_pairs[0]) if arg_pairs else 'MOJO_SLICE_STOP_OMITTED'
        return 'int64_t', gen._call_expr('int64_t', 'mojo_bytearray_pop',
                                         [('MojoBytes *', ov), ('int64_t', i)])
    if method == 'clear':
        gen._rt_void('mojo_bytearray_splice', [ov, '0', f"mojo_bytes_len ({ov})", 'mojo_bytearray_new ()'])
        return _mutator_none_value(gen)
    if method == 'copy':
        return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_bytearray_copy',
                                             [('MojoBytes *', ov)])
    if method == 'tobytes':
        return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_bytes_copy',
                                             [('MojoBytes *', ov)])

    return gen._stub_result('int', '0', f'TODO: bytes.{method}')


def _memoryview_attr_value(gen, mv: str, method: str):
    """`(ctype, cexpr)` for a `MojoMemoryView *` ATTRIBUTE -- the answer for
    `mv.<method>` -- or None when `method` is not one of the attributes that
    has a real lowering here.

    ONE table for a question with TWO spellings. `mv.shape` (an attribute
    read, emit_exprs.py) and `mv.shape()` (a method call,
    `_lower_memoryview_method` below) are the same question, and each site
    used to carry its own copy of the member -> runtime-entry-point mapping.
    Both copies even carried the same comment claiming the rule lives in
    "ONE place", which was true of the runtime and false of these two
    tables -- so a fix to one was invisible to the other. The method form is
    a superset of the attribute form (`tolist`, `release`, the context
    manager, `__len__`, `cast`, ... have no attribute spelling here), so the
    extra names stay at their call site and this answers the shared subset.

    The contiguity triple really is constant-foldable -- a 1-D byte window
    over contiguous memory is C-contiguous by construction -- but it is
    ASKED of the runtime rather than folded, so the rule has one home
    instead of one per spelling of the question.
    """
    if method in ('nbytes', 'itemsize'):
        fn = ('mojo_memoryview_nbytes' if method == 'nbytes'
              else 'mojo_memoryview_itemsize')
        return 'int64_t', gen._call_expr('int64_t', fn,
                                         [('MojoMemoryView *', mv)])
    if method == 'format':
        return 'char *', gen._call_expr('char *', 'mojo_memoryview_format',
                                        [('MojoMemoryView *', mv), ('char *', '"B"')])
    if method == 'obj':
        return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_memoryview_obj',
                                             [('MojoMemoryView *', mv)])
    if method in ('shape', 'strides', 'suboffsets'):
        # The tuple-valued descriptors. Neither spelling had a case, so each
        # fell to the generic unknown-member path and printed its own heap
        # ADDRESS as a decimal: `mv.shape` printed 4341225952 where CPython
        # prints `(4,)`. The runtime returns the spelling string, which is
        # exact for this always-1-D representation -- and `suboffsets` is the
        # one descriptor the runtime takes no receiver for.
        if method == 'suboffsets':
            return 'char *', gen._call_expr(
                'char *', 'mojo_memoryview_suboffsets_str', [])
        return 'char *', gen._call_expr(
            'char *', 'mojo_memoryview_' + method + '_str',
            [('MojoMemoryView *', mv)])
    if method == 'ndim':
        return 'int64_t', gen._call_expr('int64_t', 'mojo_memoryview_ndim',
                                         [('MojoMemoryView *', mv)])
    if method == 'readonly':
        # A real query, not a constant fold: the answer is the MUTABILITY of
        # the object the view was taken over, which the view records from
        # its source (see MojoMemoryView's `readonly` field in
        # fire_runtime.h) -- True over a bytes, False over a bytearray,
        # exactly as CPython. Folding it to a constant answered
        # `memoryview(b'abcd').readonly` False: the fold's own reasoning
        # ("this representation is always a writable window") is a true
        # statement about the WINDOW and an irrelevant one about the ANSWER.
        t = gen._call_expr('int', 'mojo_memoryview_readonly',
                           [('MojoMemoryView *', mv)])
        return '_Bool', gen._cmp(t, '!=', '0')
    if method in ('c_contiguous', 'f_contiguous', 'contiguous'):
        t = gen._call_expr('int', 'mojo_memoryview_' + method,
                           [('MojoMemoryView *', mv)])
        return '_Bool', gen._cmp(t, '!=', '0')
    return None


def _lower_memoryview_method(gen, ov: str, method: str, args: list, kwargs=None) -> tuple:
    """Lower `MojoMemoryView *` method calls (1-D byte view)."""
    args = expand_static_star_call_args(args)
    arg_pairs = [gen.lower_expr(a) for a in args]
    if method == '__len__':
        return 'int64_t', gen._call_expr('int64_t', 'mojo_memoryview_len',
                                         [('MojoMemoryView *', ov)])
    if method == 'tobytes':
        return 'MojoBytes *', gen._call_expr('MojoBytes *', 'mojo_memoryview_tobytes',
                                             [('MojoMemoryView *', ov)])
    if method == 'hex':
        return 'char *', gen._call_expr('char *', 'mojo_memoryview_hex',
                                        [('MojoMemoryView *', ov)])
    if method == 'cast':
        fmt = '"B"'
        for k, v in (kwargs or []):
            if k == 'format':
                fmt = gen.lower_expr(v)[1]
        if arg_pairs and gimple_ctypes.TypeLattice.is_cstr(arg_pairs[0][0]):
            fmt = arg_pairs[0][1]
        return 'MojoMemoryView *', gen._call_expr('MojoMemoryView *', 'mojo_memoryview_cast',
                                                  [('MojoMemoryView *', ov), ('char *', fmt)])
    # Everything below is the shared attribute set -- `mv.<m>` and `mv.<m>()`
    # ask the same question, so they are answered by one table rather than
    # one table each. See `_memoryview_attr_value`.
    _shared = _memoryview_attr_value(gen, ov, method)
    if _shared is not None:
        return _shared
    if method == 'tolist':
        # The view's elements as a real list of ints; this answered a raw
        # int 0 from the unknown-member stub.
        return 'MojoList *', gen._call_expr('MojoList *', 'mojo_memoryview_tolist',
                                            [('MojoMemoryView *', ov)])
    if method in ('release', '__enter__', '__exit__'):
        # No refcount model — context-manager / release is a no-op that
        # yields the view itself (so `with memoryview(x) as m:` binds m).
        return 'MojoMemoryView *', ov
    return gen._stub_result('int', '0', f'TODO: memoryview.{method}')


def _repack_method_call_spread_args(gen, mangled: str, struct_name: str,
                                     method: str, call_args: list,
                                     arg_pairs: list) -> list:
    """Fix up `obj.method(fixed_arg, *args, **kwargs)` when `method`'s
    own declared signature is `(self, fixed_param, *args, **kwargs)`.

    `_lower_named_call` (free functions) already has an equivalent fix
    for the pure-forwarding shape `f(*a, **k)` — `_lower_UnaryOp`
    passes an already-packed `MojoList *`/`MojoDict *` straight
    through for a spread, which is exactly the right shape when the
    ONLY call-site args are spreads. But `_lower_struct_method_call`'s
    generic arg-building (`[self.lower_expr(a) for a in node.args]`)
    never had the analogous fix — that file's own comment on
    `_func_kwargs_slot` explicitly says so ("never fires for struct
    methods, a separate call-lowering path, out of scope") — so a
    MIXED call site with a real fixed positional arg (that doesn't
    correspond to one of the callee's own fixed params) followed by a
    `*args`/`**kwargs` spread produced one raw C argument per AST arg
    (arity/type mismatch against the callee's real, packed signature)
    instead of merging the extra leading arg into the vararg list.
    Real instance: `BoundMethod.__call__` (myinterpreter.py) calling
    `f(self.interpreter, self.instance, *args, **kwargs)` where `f` is
    a `MojoFunction` whose own `__call__(self, interpreter, *args,
    **kwargs)` has exactly ONE real fixed param (`interpreter`) — see
    “setting/getting an arbitrary attribute on a generically-typed object”'s
    "Segfault root-caused" section. Invisible under a `__GIMPLE`-
    tagged caller (raw GIMPLE bypasses gcc's normal call-argument
    arity/type checking); surfaced once the caller genuinely lost
    `__GIMPLE` for an unrelated, correct reason.

    A complete no-op unless `_func_kwargs_slot` has an entry for this
    exact method (never populated for ordinary struct methods today —
    only explicitly hardcoded self-host entries, e.g.
    `MojoFunction___call__` — so this can't affect any other call
    site), keeping the blast radius to exactly the shape it exists
    to fix.
    """
    kw_i = gen._func_kwargs_slot.get(
        mangled, gen._func_kwargs_slot.get(f"{struct_name}_{method}", -1))
    if kw_i < 0:
        return arg_pairs
    # Explicit loop, NOT `any(<genexpr>)` — the genexpr/`any` shape is the
    # established self-hosted trap (its materialized list came back garbage
    # and `mojo_list_get_int` on it SIGSEGV'd).
    has_spread = False
    for _ca0 in call_args:
        if isinstance(_ca0, gimple_ctypes.UnaryOp) and _ca0.op in ('*', '**'):
            has_spread = True
            break
    if not has_spread:
        return arg_pairs
    # Through `_callee_has_vararg` (typed-local presence tests, bool read
    # back by `== True` comparison, same-module `str` view): an untyped
    # `.get()` chain here read a stored `False` back as a truthy box word,
    # the same defect that file documents for `_pack_kwargs_slot_call`'s
    # readers. One implementation of this lookup, with the
    # primary/secondary key order and the `True` default unchanged.
    has_vararg = ggc._callee_has_vararg(
        gen, mangled, f"{struct_name}_{method}", True)
    # kw_i counts `self` at index 0 and the vararg (`*args`, collapsed
    # to one MojoList* slot) immediately before it -- so the real
    # number of ordinary fixed params AFTER self is kw_i - 2 (or
    # kw_i - 1 when there's no `*args`, just `**kwargs` directly).
    n_fixed = max(0, kw_i - (2 if has_vararg else 1))
    if len(arg_pairs) <= n_fixed:
        return arg_pairs  # already the right shape (e.g. f(*a, **k))
    fixed_pairs = arg_pairs[:n_fixed]
    rest_args = call_args[n_fixed:]
    rest_pairs = arg_pairs[n_fixed:]
    dict_pair = None
    # Indexed loops, NOT `zip(rest_args, rest_pairs)` with a nested
    # `for a_node, (a_t, a_v)` tuple unpack — that shape is the same
    # self-hosted tuple/zip boxing trap the rest of this codebase
    # documents (`_gen_for_zip`, `_as_str` element views).
    if has_vararg:
        lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
        for _pi0 in range(len(rest_pairs)):
            a_node = rest_args[_pi0]
            _ap0 = rest_pairs[_pi0]
            a_t = _ap0[0]
            a_v = _ap0[1]
            if isinstance(a_node, gimple_ctypes.UnaryOp) and a_node.op == '*':
                gen._rt_void('mojo_list_extend', [lst, f"{a_v}"])
            elif isinstance(a_node, gimple_ctypes.UnaryOp) and a_node.op == '**':
                dict_pair = (a_t, a_v)
            else:
                av = gen._coerce_to_type(a_t, 'int64_t', a_v)
                gen._rt_void('mojo_list_append_int', [lst, av])
        fixed_pairs.append(('MojoList *', lst))
    else:
        for _pi1 in range(len(rest_pairs)):
            a_node = rest_args[_pi1]
            _ap1 = rest_pairs[_pi1]
            a_t = _ap1[0]
            a_v = _ap1[1]
            if isinstance(a_node, gimple_ctypes.UnaryOp) and a_node.op == '**':
                dict_pair = (a_t, a_v)
    if dict_pair is None:
        dict_pair = ('MojoDict *', ggc._pack_kwargs_dict(gen, {}))
    fixed_pairs.append(dict_pair)
    return fixed_pairs


def _imported_method_declared_ret(gen, struct_name: str, method: str):
    """C return type of `struct_name.method` read from the method's DECLARED
    `-> T` annotation in its home module, or None.

    The ordinary answer is `func_return_types[<mangled>]`, which the HOME
    module's own emission writes. In a whole-closure compile the importing
    module can be emitted BEFORE its import is (`emit_funcs` calls
    `LayoutSolver.solve`, `solvers` is emitted later), so the slot is still
    empty and the call used to be typed `int64_t` while the extern prototype
    said `MojoDict *`: gcc's `assignment to 'int64_t' from 'MojoDict *'`. The
    annotation is the same fact the definition will publish, so reading it
    here cannot disagree with it; an unannotated method, an overloaded name,
    or an unresolvable home keeps the old answer (None)."""
    _homes = []
    _h0 = gen._imported_struct_home.get(struct_name)
    if _h0:
        _homes.append(_h0)
    try:
        _h1 = gen._struct_method_qualifier(struct_name)
    except Exception:
        _h1 = ''
    if _h1 and _h1 not in _homes:
        _homes.append(_h1)
    _imp = None
    for _home in _homes:
        try:
            _imp = gen._parsed_import(_home)
        except Exception:
            _imp = None
        if _imp and _imp[2]:
            break
    _stmts = _imp[2] if _imp else None
    if not _stmts:
        return None
    for _st in _stmts:
        if isinstance(_st, gimple_ctypes.StructDef) and _st.name == struct_name:
            _cands = [_m for _m in _st.methods if _m.name == method]
            if len(_cands) != 1:
                return None
            if not _cands[0].return_type:
                # NO annotation: the DEFINITION's own inference decides, and a
                # body with no value-returning `return` and no `yield` is
                # `void`. Measured case: `Printer.info(self, *args, **kwargs)`
                # in the c-analyzer's logging module — the declaration this
                # unit carries is `void logging_Printer_info (...)` while the
                # call site defaulted to `int64_t`, allocated a temp and gcc
                # rejected `t = <void call>` ("invalid use of void
                # expression"). A generator/async body is left to the
                # generator path, which owns its handle type.
                _has_value_return = False
                for _nd in gimple_exprtypes._walk_own_body(_cands[0].body):
                    if isinstance(_nd, gimple_ctypes.YieldExpr):
                        return None
                    if (isinstance(_nd, gimple_ctypes.ReturnStmt)
                            and getattr(_nd, 'value', None) is not None):
                        _has_value_return = True
                return None if _has_value_return else 'void'
            _ann = str(_cands[0].return_type).strip()
            if not _ann:
                return None
            if gimple_ctypes.TypeLattice.is_none_type(_ann):
                return 'void'
            _ct = gen._resolve_type(_ann)
            if _ct and _ct != 'unknown':
                return _ct
            return None
    return None


def _lsmc_autostub(gen, method: str, mangled: str, struct_name: str) -> tuple | None:
    """call to a struct method whose mangled C name has no known declaration: emits the stub the call site needs, unless the method body is already emitted in this translation unit.

    One arm of `_lower_struct_method_call`, which tests the condition and calls this."""
    _stub_guard = gimple_ctypes._stub_guard_name(f'{struct_name}_{method}')
    # A struct with at least one base class we couldn't resolve to a
    # known StructDef (e.g. `class IDGatherer(html.parser.HTMLParser)`
    # — an external/unmodeled class) may call inherited methods
    # (`self.feed(...)`) that are genuinely never defined anywhere in
    # this program — not now, not later in this TU, not in any other
    # module. A bare forward declaration below (`int64_t X (...);`)
    # is fine for the ordinary case this auto-stub exists for (a
    # same-struct sibling method not yet emitted, which gets a real
    # definition later), but here it just leaves an undefined symbol
    # at link time (bugs/consolidated/
    # COMPILE_FAIL_cc_error_ld_returned_n_exit_status.md). Emit an
    # actual (weak) definition instead, matching the existing
    # "unavailable in compiled mode" convention _stub_only_modules
    # uses just below for imports from unresolvable modules.
    if struct_name in getattr(gen, '_structs_with_unresolved_base', ()):
        # The first parameter must match the real call site's actual
        # receiver type (`{struct_name} *`, the same struct this
        # method is being called on) — not int64_t. A bare int64_t
        # here mismatched the real pointer argument every call site
        # passes, producing a *new* `-Wint-conversion` "makes integer
        # from pointer without a cast" hard error (a different entry
        # in the same bugs/consolidated/ compile-fail catalog) in
        # place of the undefined-symbol error this stub exists to fix.
        _stub = (f'#ifndef {_stub_guard}\n#define {_stub_guard}\n'
                  f'__attribute__((weak)) int64_t {mangled} ({struct_name} *_self, ...) '
                  f'{{ (void)_self; mojo_print ((char *)'
                  f'"{struct_name}.{method}: unavailable in compiled mode '
                  f'(inherited from an unmodeled base class)"); return (int64_t)0; }}\n#endif')
    else:
        if mangled == 'int64_t_as_unsafe_any_origin':
            # fire_runtime DEFINES this as `int64_t
            # int64_t_as_unsafe_any_origin (int64_t v)` — a plain
            # single-param word identity, no variadic. The declaration
            # must match: with a zero-named `(...)` decl the AArch64
            # caller puts the word on the stack while the definition
            # reads its named register param — the pointer args of the
            # ladder's test_dict PyDict_Next came back garbage
            # (measured 2026-10-22). See fire_runtime.c.
            _stub = (f'#ifndef {_stub_guard}\n#define {_stub_guard}\n'
                      f'int64_t {mangled} (int64_t);\n#endif')
        else:
            # A declaration-only extern here leaves an UNDEFINED symbol
            # whenever no unit in the program defines the method at all:
            # std/python/python.mojo's `Pointer(to=...).as_imm()` is
            # lowered against the receiver's boxed CPython* type, so the
            # call site named `std_python__cpython_CPython_as_imm` while
            # nothing defines it and `_cpython.mojo` never could (the
            # method belongs to `Pointer`, not `CPython`). A weak
            # DEFINITION under the caller-visible name is the existing
            # convention for a body this backend cannot lower (see
            # `_lower_named_call`'s "unavailable in compiled mode" stub),
            # and a strong definition elsewhere in the program still wins
            # over it at link time — so the ordinary "sibling method
            # emitted later in another unit" case is unaffected.
            _stub = (f'#ifndef {_stub_guard}\n#define {_stub_guard}\n'
                      f'__attribute__((weak)) int64_t {mangled} (...) '
                      f'{{ mojo_print ((char *)'
                      f'"{struct_name}.{method}: unavailable in compiled mode"); '
                      f'return (int64_t)0; }}\n#endif')
    if _stub not in gen._elaborated_externs:
        gen._elaborated_externs.append(_stub)
    gen._auto_stubbed.add(mangled)
    return None


def _lsmc_dict_spread_pairs(gen, mangled, struct_name, method, node,
                            full_param_list, drop_receiver, dflts):
    """`obj.method(..., **dict)`: bind the method's parameters from `dict` by name.

    The spread arm of `_lower_struct_method_call`. The ordinary path lowers
    the `**dict` pair as a positional argument, so it lands in the first slot
    after the receiver (`c.m(**d)` printed a heap address); the free-function
    binder `_try_lower_call_with_dict_spreads` does the by-name binding
    correctly, and this hands it the method's own slots. Returns the arguments
    in C slot order WITHOUT the receiver when `drop_receiver` (the caller
    prepends it as for any direct call), with every parameter bound, or None
    when the binder declines the shape so the ordinary path runs unchanged.

    Declined: a method whose parameter names are not recorded (an imported
    struct's method), and a `*args` pack, whose positional binding the binder
    does not model for a method. A class-reference call (`C.m(**d)`) keeps the
    receiver as an ordinary parameter, which is Python's own rule: the dict
    must then supply `self` by name.
    """
    _mkey = f"{struct_name}_{method}"
    if _as_str(mangled) in gen._full_param_names:
        _mkey = _as_str(mangled)
    _names_src = gen._full_param_names.get(_mkey)
    _kwonly_src = gen._func_kwonly.get(_mkey)
    if _names_src is None or _kwonly_src is None or not full_param_list:
        return None
    _pnames = []
    for _pn in _names_src:
        _pnames.append(_as_str(_pn))
    if len(_pnames) != len(full_param_list):
        return None
    _ptypes = []
    for _pt in full_param_list:
        _ptypes.append(_pt)
    if drop_receiver:
        if not _pnames:
            return None
        _pnames = _pnames[1:]
        _ptypes = _ptypes[1:]
    _kwslot = -1
    for _i in range(len(_pnames)):
        _n = _pnames[_i]
        if _n.startswith('**'):
            _kwslot = _i
        elif _n.startswith('*'):
            return None
    return ggc._try_lower_call_with_dict_spreads(
        gen, node, _as_str(mangled), method, _ptypes, dflts, _pnames,
        kwslot=_kwslot, kwonly=_kwonly_src, star_slot=-1)


def _lsmc_pad_defaults(gen, _is_cls_receiver: bool, _method_dflt_map: dict, _slot_names: list, arg_pairs: list, expected_non_self, full_param_list, is_class_ref: bool, callee_label: str = '', _self_in_args: bool = False) -> tuple | None:
    """call that omits trailing method arguments: appends each missing slot's recorded default, or a typed NULL for a pointer parameter, so the emitted call matches the method's C signature.

    One arm of `_lower_struct_method_call`, which tests the condition and calls this.

    `_method_dflt_map` is the callee's recorded defaults keyed by PARAMETER NAME,
    and `_slot_names` the slot-aligned names (`*args` as `'*'`, see
    `_slot_param_names`, which excludes the receiver). Each omitted slot is
    resolved by its own name: an offset into the defaults list counted the star
    slot, which has no default, so every later default shifted by one, and a
    `*args` method call padded its pack slot with a bare 0
    (test_gir_selfhost_worklist_part8_part3.py).

    `_self_in_args` is the unbound spelling `Class.method(self, ...)`: the
    written arguments include the receiver in slot 0, so `_slot_names` (which
    never carries the receiver) is indexed one lower than `_pos`."""
    # Pad missing trailing args with the method's OWN recorded defaults
    # (`def _emit_label(self, label, freq_hint='')` called as
    # `gen._emit_label(label)` must pad with `""`, not `0`), mirroring
    # `_lower_named_call`'s free-function padding.
    # `full_param_list` carries the RECEIVER in slot 0 unless this is a
    # static method reached through an instance, and `arg_pairs` does
    # not — so a padded slot's declared type is read at `_pos + shift`.
    _recv_shift = 0 if (is_class_ref and not _is_cls_receiver) else 1
    _slot_off = 1 if _self_in_args else 0
    _pos = len(arg_pairs)
    while len(arg_pairs) < expected_non_self:
        # "No value" for a POINTER parameter is a typed NULL, not the
        # integer 0: 0 coerced into a `char *` parameter becomes the
        # one-character string "0" (via `mojo_cstr_or_int_str`), which
        # is true. Same fix as `_lower_named_call`'s identical loop; see
        # `_default_expr_to_pair`'s `param_ctype` for the self-hosted
        # parser failure it caused (`Parser._expect(self, kind, value: str
        # = None)` delivered "0" and refused every file).
        _pct = (full_param_list[_pos + _recv_shift]
                if 0 <= _pos + _recv_shift < len(full_param_list) else None)
        # A `'...'` packing sentinel is not a fillable parameter — see
        # `_lnc_pad_args`'s identical skip: the vararg packing pass emits
        # the `MojoList *` pair for this slot, and padding it with 0 made
        # a method with `*args` see a PHANTOM element when no extra
        # argument was passed (bugs/CODEGEN_varargs_count_wrong_and_
        # star_elements_unboxed). Skip the slot and keep padding the
        # trailing params that follow it.
        if _as_str(_pct) == '...':
            _pos += 1
            continue
        _pname = (_as_str(_slot_names[_pos - _slot_off])
                  if 0 <= _pos - _slot_off < len(_slot_names) else None)
        # The `*args` slot with no argument is an EMPTY marked pack, never a
        # bare 0: a NULL `MojoList *` reads back as a one-element/garbage pack
        # downstream (`_lower_varargs_pack([])` is the one place that builds
        # the marked empty list, the same one a call with no pack args uses).
        if _pname == '*':
            arg_pairs.append(gen._lower_varargs_pack([]))
            _pos += 1
            continue
        _dv = _method_dflt_map.get(_pname) if _pname is not None else None
        if _dv is not None:
            # A bool/None default into a word parameter fills TAGGED, the
            # same convention `_expand_sole_spread_into_fixed_slots` uses
            # for a spread that does not reach the slot: the bare word
            # printed `1`/`0` where CPython prints `True`/`None`.
            if gimple_ctypes.TypeLattice.is_word(_pct) and ggc._is_bool_default(_dv):
                _bv_pad = ggc._spread_default_value(gen, _dv, _pct)
                gen._word_mark_tagged(_bv_pad)
                arg_pairs.append(('int64_t', _bv_pad))
            elif gimple_ctypes.TypeLattice.is_word(_pct) and gen._is_none_literal(_dv):
                _nv_pad = gen._call_expr('int64_t', 'mojo_box_none', [])
                gen._word_mark_tagged(_nv_pad)
                arg_pairs.append(('int64_t', _nv_pad))
            else:
                arg_pairs.append(ggc._default_expr_to_pair(gen, _dv,
                                                       param_ctype=_pct))
        else:
            # No recorded default for this slot: CPython raises TypeError
            # for the missing required argument. The typed zero this arm
            # used to append bound it silently (a literal-spread too-few
            # call computed with 0). Raise when the slot is NAMED (a
            # resolved signature); an unnamed slot keeps the zero fill.
            # The `**kwargs` slot is neither: it pads with an empty dict.
            if _pname is not None and _pname.startswith('**'):
                arg_pairs.append(('MojoDict *', ggc._pack_kwargs_dict(gen, {})))
                _pos += 1
                continue
            if _pname is not None:
                _miss_m: list = []
                for _mi3 in range(_pos, expected_non_self):
                    _si3 = _mi3 - _slot_off
                    if 0 <= _si3 < len(_slot_names):
                        _mn3 = _as_str(_slot_names[_si3])
                        if _mn3 != '*' and not _mn3.startswith('**') and _mn3 not in _method_dflt_map:
                            _miss_m.append(_mn3)
                if _miss_m:
                    gen._emit_call('void', '', 'mojo_raise_type_error',
                                   [('char *', gen._intern_string(gimple_ctypes._c_escape(ggc._spread_missing_message(callee_label, _miss_m))))])
            if _is_pointer_ctype(_pct):
                arg_pairs.append((_pct, '0'))
            else:
                arg_pairs.append(('int', '0'))
        _pos += 1
    return None


def _virt_dispatch_plan(gen, struct_name, method, overload_id) -> list[str]:
    """Virtual dispatch for a method call on a receiver whose DECLARED
    struct type is a base class. Returns [cname, ctype] (a two-element `list[str]`: the helper's C name and
    its return ctype)
    for the tag-switch helper `_mojo_virt_<base_csym>` (defined in
    module_gen._emit_reflection_dispatch, prototyped right after
    _emit_struct_method_prototypes), or an EMPTY list when dispatch is inapplicable
    or impossible, in which case the caller keeps the static binding.

    Why: CPython resolves `obj.method(...)` on the runtime object's class.
    This codegen statically binds the call to the method registered on the
    receiver's DECLARED struct, so a `Stmt *` receiver (a `list[Stmt]`
    element) calls `Stmt.tokens` — the base's `raise NotImplementedError`
    — even when the runtime object is a BlockStmt whose own `tokens`
    generator is what should run. Measured on Tools/cases_generator:
    parsing.py's BlockStmt.tokens does `yield from stmt.tokens()` over its
    `list[Stmt]` body, so every compiled analyzer died with an unhandled
    NotImplementedError before yielding a single token.

    The helper switches on the receiver's stamped `__mojo_type_id` (the
    same tag `_mojo_dispatch_getattr` switches on — see module_gen's
    `_emit_reflection_dispatch`) and forwards to the concrete subclass's
    method: the generator trampoline `__mgco_<C>_<m>_start` when
    `C.method` is a compiled generator (its `MojoGenerator *` handle is
    exactly what the `yield from` / for-loop consumer already knows how
    to drive through `mojo_iter_gen_handle`), else the ordinary
    `{qualifier_}C_m` symbol. Objects whose type never defines the method
    fall through to the base's own definition — CPython's MRO fallback
    for a flat hierarchy (Stmt -> {IfStmt, BlockStmt, ...}).

    Self-host-safe: explicit loops, no f-strings, `_gmm_as_str` on every
    table read (the `_gmm_as_str` pattern — boxed dict reads erase to
    int64_t and would miss the str-keyed table)."""
    struct_name = _gmm_as_str(struct_name)
    method = _gmm_as_str(method)
    overload_id = _gmm_as_str(overload_id)
    if not struct_name:
        return []
    if struct_name not in (gen.struct_field_types or {}):
        return []
    base_csym = _gmm_as_str(_ggf._struct_method_csym(
        gen, struct_name, method, overload_id))
    if base_csym not in (gen.func_return_types or {}):
        return []
    base_ret = _gmm_as_str(gen.func_return_types[base_csym])
    base_p = (gen.func_param_types or {}).get(base_csym)
    if base_p is None:
        base_p = (gen.func_param_types or {}).get(
            struct_name + '_' + method + overload_id)
    if not base_p:
        return []
    self_ctype = _gmm_as_str(base_p[0])
    if not gimple_ctypes.TypeLattice.ends_in_star(self_ctype):
        return []
    # Transitive subclasses from `gen._struct_bases` (bare name -> base
    # names, module_gen): invert to child -> [parents], then DFS the
    # child edges from the receiver's declared type.
    children = {}
    for _cn, _bn in (gen._struct_bases or {}).items():
        _cn = _gmm_as_str(_cn)
        for _b in (_bn or []):
            _b = _gmm_as_str(_b)
            if _b in children:
                children[_b].append(_cn)
            else:
                children[_b] = [_cn]
    sub = []
    seen = set()
    stack = [struct_name]
    while stack:
        _c = stack.pop()
        for _ch in children.get(_c, ()):
            # Re-view the untyped child name as `str` before it is tested or
            # stored: `sorted(sub)` below takes its element type from the
            # list, and an untyped element sorts by POINTER in the compiled
            # binary (mojo_sorted), so `Dog` came before `Cat` and the
            # _mojo_virt_* case order flipped (classes/18, classes/20).
            _chs = _gmm_as_str(_ch)
            if _chs in seen:
                continue
            seen.add(_chs)
            sub.append(_chs)
            stack.append(_chs)
    cases = []
    for _c in sorted(sub):
        if _c not in (gen.struct_field_types or {}):
            continue
        _api = (gen._generator_method_api or {}).get((_c, method))
        # The generator vkind of this case; -1 = "not a generator trampoline". An int
        # sentinel, NOT None: this tuple field is read through an untyped unpack
        # (`module_gen.py`'s virtual-dispatch emitter), where a stored None is the erased
        # word 0 and `is None` is false, so every ordinary override was wrapped in
        # `mojo_gen_note_a3(...)`. 0 is a real kind (an int64_t word), so truthiness
        # cannot stand in for the test either.
        _vk: int = -1
        if _api is not None:
            # Compiled generator: the trampoline returns a MojoGenerator *
            # handle boxed to an int64_t word — only admissible when the
            # base's own result is that same word (the consumer drives
            # the handle via mojo_iter_gen_handle). The handle must be
            # REGISTERED before returning: `__mgco_` trampolines have no
            # runtime signature of their own (see emit_calls'
            # _finish_generator_start comment), so the registration is the
            # vkind-classified `mojo_gen_note_a3` (the same mapping the
            # itertools.chain lowering uses — an int64_t word is vkind 0,
            # which the runtime reclassifies per element, the case for a
            # struct-pointer yield like parsing.py's tokens()).
            if not gimple_ctypes.TypeLattice.is_word(base_ret):
                continue
            _vkt = {'int64_t': 0, '_Bool': 1, 'double': 2, 'char *': 3}
            _vk_key: str = _gmm_as_str(_api.get('value_ctype') or '')
            if _vk_key not in _vkt:
                continue
            _vk = _vkt[_vk_key]
            _callee = _gmm_as_str(_api['base']) + '_start'
            _p = (gen.func_param_types or {}).get(_callee)
            _ret = 'int64_t'
        else:
            _callee = _gmm_as_str(_ggf._struct_method_csym(
                gen, _c, method, overload_id))
            if _callee not in (gen.func_return_types or {}):
                continue
            _p = (gen.func_param_types or {}).get(_callee)
            if _p is None:
                _p = (gen.func_param_types or {}).get(
                    _c + '_' + method + overload_id)
            _ret = _gmm_as_str(gen.func_return_types[_callee])
        if not _p:
            continue
        if len(_p) != len(base_p):
            continue
        if _ret != base_ret:
            continue
        # Snapshot this case's own parameter list. It is only a FALLBACK for
        # emission time (the current table wins when it has the same arity),
        # but the plan can be created before the case's body refined a
        # `*args`/`**kwargs` slot, so the forward must be able to re-read the
        # refinement and, when the base never declared one (`*args` on the
        # SUBCLASS only), convert the word the helper holds back to the
        # pointer that slot expects.
        _cpts = []
        for _px in _p:
            _cpts.append(_gmm_as_str(_px))
        cases.append((_c, _callee, _gmm_as_str(_p[0]),
                      _vk, _cpts))
    if not cases:
        return []
    helpers = getattr(gen, '_virt_dispatch_helpers', None)
    if helpers is None:
        helpers = {}
        gen._virt_dispatch_helpers = helpers
    helper = '_mojo_virt_' + base_csym
    # The helper's ACTUAL ABI return type: boxed word types (MojoBoundMethod *,
    # etc.) are erased to int64_t. This is a property of the helper, not of
    # this call to the planner, so compute it before the "is it already
    # planned" test: a SECOND call site for the same base method returns an
    # existing helper, and returning an undefined `_helper_ret` there raised
    # `UnboundLocalError: cannot access local variable '_helper_ret'` and
    # dropped the whole module (the globcompiled failure: glob.py's
    # `selector` is called from two sites, so only the virt stubs survived
    # and gcc reported the callees as undeclared).
    _boxed_word_types = {
        'MojoBoundMethod *', 'MojoGenerator *', 'MojoAsync *',
        'MojoTStrTemplate *', 'MojoExc *',
    }
    _helper_ret = 'int64_t' if base_ret in _boxed_word_types else base_ret
    if helper not in helpers:
        _pct = [self_ctype]
        for _x in base_p[1:]:
            _pct.append(_gmm_as_str(_x))
        helpers[helper] = {
            'self_ctype': self_ctype,
            'param_ctypes': _pct,
            # The key the plan's own `func_param_types` lookup falls back to;
            # `_virt_refresh_param_ctypes` must read the same slot, or a
            # refinement written only there is invisible at emission time.
            'param_key': struct_name + '_' + method + overload_id,
            'default_param_ctypes': [_gmm_as_str(_x) for _x in base_p],
            'ret': base_ret,
            'cases': cases,
            'default_callee': base_csym,
        }
        # Store the helper's return type in func_return_types so call sites
        # can look it up (the erased word per Mojo ABI for boxed types).
        gen.func_return_types[helper] = _helper_ret
    # Return the helper's ACTUAL return type (int64_t for boxed word types)
    # so call sites use the correct type. The plan stores base_ret in 'ret'
    # for the definition emission.
    return [helper, _helper_ret]


def _free_fresh_args_of_static_method_call(gen, struct_name, method: str, node, arg_pairs) -> None:
    """After `obj.method(args)` has emitted a DIRECT call to the static binding
    of `method` on `struct_name`, free the fresh arguments that method does not
    let escape (see `ginf.free_fresh_nonescaping_call_args`, `methods=` form).

    The caller guarantees the emitted call is the static one (no virtual
    dispatch helper, not a generator, an instance receiver, not `cls.`), so the
    body that ran is `_analysis_structs[struct][method]`. The table already
    excludes structs with bases, decorated methods, overloads and async or
    generator methods, so a name it does not hold frees nothing. A struct this
    unit does not define but imports is read from its own definition instead
    (see `ginf.imported_struct_method_table`)."""
    sn = _gmm_as_str(struct_name)
    if not sn:
        return
    row = (getattr(gen, '_analysis_structs', None) or {}).get(sn)
    if row:
        callee = row.get(_gmm_as_str(method))
        if callee is None:
            return
        ginf.free_fresh_nonescaping_call_args(gen, callee, node, arg_pairs, row, True, True)
        return
    # Not one of this unit's own structs: an IMPORTED struct's method is the
    # same static binding, and its table is read off the struct's own
    # definition (`imported_struct_method_table`), with the callee judged in
    # the imported module's scope rather than this unit's.
    row = ginf.imported_struct_method_table(gen, sn)
    if not row:
        return
    callee = row.get(_gmm_as_str(method))
    if callee is None:
        return
    ginf.free_fresh_nonescaping_call_args(gen, callee, node, arg_pairs, row,
                                          True, False)


def _expand_method_unknown_spread(gen, node, mangled, struct_name, method,
                                  arg_pairs, arg_kinds, full_param_list: list,
                                  has_receiver, cand):
    """`obj.m(*args)` (and `**kw` beside it) against an ordinary method: expand
    the unknown-arity spread across the method's non-self slots.

    The ordinary arg path lowered each source argument to ONE pair, so a
    `*args` container pair went to the C call as parameter 0 (`calc.add3(*args)`
    bound the LIST itself to `a` — measured `[1, 2, 3]` for CPython's `321` —
    and `str` parameters then crash printing a list pointer as a string).
    `_repack_method_call_spread_args` only fires for the hardcoded
    `_func_kwargs_slot` methods, so ordinary methods had no expansion at all.

    Fixed-arity methods go through `_expand_sole_spread_into_fixed_slots`
    with the aligned candidate names as the layout hint (tagged reads,
    missing/surplus TypeErrors — the same judgments as a free function).
    `*args` methods go through `_bind_spread_vararg_call` with the non-self
    parameter types as the override (its slot indices carry no receiver).
    Returns the expanded pairs, or None to keep `arg_pairs` as they were
    (no signature, no aligned names, or a binder decline)."""
    _exp: list = []
    _start0: int = 1 if has_receiver else 0
    for _ei in range(_start0, len(full_param_list)):
        # A `str`-typed local for the element read: `full_param_list` reaches
        # this function as an untyped word, so the bare subscript compiles to
        # `mojo_word_subscript`, whose str element comes back BOXED; appending
        # that box word stored the box pointer as the type string. Downstream
        # the fixed-slot consumer unboxed it once and used the inner box's
        # bytes as the C type (`\x01 _t18;` declarations, body identical —
        # `method_var_spread` probe, 11 diff lines), and the `'...'` fallback
        # below compared the box bytes instead of the sentinel. The typed
        # local makes the compiled read unbox to the string value
        # (`mojo_unbox_plain` on the box, the bare pointer otherwise).
        _ep_m: str = _gmm_as_str(full_param_list[_ei])
        _exp.append(_ep_m)
    if not _exp:
        return None
    _names_m: list = []
    _star_m: int = -1
    if cand is not None:
        _names_m = _slot_param_names(cand)
        for _ni in range(len(_names_m)):
            # Same typed-read reason as `_ep_m` above: the element may be a
            # boxed string word, and a raw compare reads the box header.
            _nm_m: str = _gmm_as_str(_names_m[_ni])
            if _nm_m == '*':
                _star_m = _ni
    if _star_m < 0:
        for _ei2 in range(len(_exp)):
            if _exp[_ei2] == '...':
                _star_m = _ei2
    _fname_raw_m = f"{struct_name}.{method}"
    if _star_m >= 0:
        if len(_names_m) == len(_exp) - 1:
            # The star was found on `_exp`'s `'...'` sentinel but the
            # candidate names arrived unspliced (no `'*'` slot): splice it
            # at the star index so the binder's slot alignment holds. In
            # the reference execution `_slot_param_names` already spliced,
            # so this is unreachable there; compiled, a names read that
            # missed the splice (or an absent candidate row for a pure
            # `*args` method, whose fixed-name list is empty) lands here
            # and previously declined to the generic pack path with the
            # container bound as one vararg element
            # (`method_vararg_spread` probe, 57 diff lines).
            _names_m = _names_m[:_star_m] + ['*'] + _names_m[_star_m:]
        if not _names_m or len(_names_m) != len(_exp):
            return None
        _kw_m: int = -1
        for _ni2 in range(len(_names_m)):
            _nm_k: str = _gmm_as_str(_names_m[_ni2])
            if _nm_k.startswith('**'):
                _kw_m = _ni2
        # `ptypes_override` is passed POSITIONALLY (with the omitted
        # `kwarg_exprs` as its None default): as a keyword it arrived as
        # None in the self-hosted binary — the by-name binding of a
        # keyword at a sibling-module call site did not carry it — and
        # the binder fell back to the free-function layout lookup, which
        # misses for a method callee and declined (`_ptypes_raw` empty),
        # leaving the generic pack to bind the container as one vararg
        # element (`method_vararg_spread`, traced on the binary).
        return ggc._bind_spread_vararg_call(
            gen, mangled, _fname_raw_m, node, arg_pairs, _kw_m, _names_m,
            _star_m, arg_kinds, None, _exp)
    if _names_m and len(_names_m) == len(_exp):
        return ggc._expand_sole_spread_into_fixed_slots(
            gen, node, mangled, _fname_raw_m, arg_pairs, _exp, arg_kinds,
            hint_names=_names_m, hint_star=-1)
    return ggc._expand_sole_spread_into_fixed_slots(
        gen, node, mangled, _fname_raw_m, arg_pairs, _exp, arg_kinds)


def _expand_method_spread_with_kwargs(gen, node, mangled, struct_name, method,
                                      arg_pairs, arg_kinds, full_param_list,
                                      has_receiver, cand, dflt_map):
    """`obj.m(*args, name=val)` against an ordinary/chosen method: expand the
    unknown-arity spread with the written keywords beside it.

    Both spread consumers decline a node carrying written kwargs (they own
    only the `**` spread), and the candidate builder that then runs binds
    the `*args` container as parameter 0 and zero-pads, dropping the
    keyword values (measured: `calc.add3(*args, c=3)` emitted the list
    pointer cast to int64_t as `a` and literal 0 for `b`/`c`). Packing the
    written keywords into one dict pair and presenting it as a synthesized
    `**` spread (the node is shimmed for the expansion call and restored
    after) gives by-name supply, multiple-values and unexpected-keyword
    judgments from the consumer's own machinery, exactly as for a literal
    `**{...}` beside the spread. A consumer decline (it hands the shim
    pairs back unchanged, or the vararg binder returns None) falls back to
    the builder's by-name overlay on the already-lowered pairs for a fixed
    callee, reusing the keyword pairs lowered for the dict; a vararg
    decline keeps the lowered pairs untouched (the pre-existing shape)."""
    _pairs_s = list(arg_pairs)
    _kinds_s = list(arg_kinds)
    _kw_dict_s: dict = {}
    _kw_exprs_s: dict = {}
    for _kn_s, _kv_s in node.kwargs:
        _kw_dict_s[_gmm_as_str(_kn_s)] = gen.lower_expr(_kv_s)
        _kw_exprs_s[_gmm_as_str(_kn_s)] = _kv_s
    # The expression map is what lets `_pack_kwargs_dict` store a
    # None/bool written keyword through the shared dict store's
    # node-decided arm: without it `c=False` packed with
    # `mojo_dict_set_int(0)` and read back through the consumer's
    # boxed dict read as the plain int 0 (`1|None|0` for CPython's
    # `1|None|False`, measured on `calc.show3(*args, b=None, c=False)`).
    _kw_pair_s = ('MojoDict *', gen._pack_kwargs_dict(_kw_dict_s, _kw_exprs_s))
    _pairs_s.append(_kw_pair_s)
    _kinds_s.append('dstar')
    _saved_kwargs_s = node.kwargs
    _saved_args_s = node.args
    _shim_args_s = list(_saved_args_s)
    _dummy_op_s = _saved_args_s[0]
    _shim_args_s.append(gimple_ctypes.UnaryOp('**', _dummy_op_s))
    node.args = _shim_args_s
    node.kwargs = []
    _walk_ast_invalidate(node)
    _bound_s = _expand_method_unknown_spread(
        gen, node, mangled, struct_name, method, _pairs_s,
        _kinds_s, full_param_list, has_receiver, cand)
    node.args = _saved_args_s
    node.kwargs = _saved_kwargs_s
    _walk_ast_invalidate(node)
    _declined_s: int = 1
    if _bound_s is not None and _bound_s is not _pairs_s:
        _declined_s = 0
    if not _declined_s:
        # The fixed-slot consumer has no leftover arm (the vararg binder
        # raises unexpected-keyword itself): a written keyword naming no
        # parameter of a fixed callee with no `**kwargs` slot must raise
        # here, on a popped copy, instead of being silently dropped.
        if cand is not None and not cand.get('has_varargs'):
            _names_l = _slot_param_names(cand)
            _has_kwslot_l: int = 0
            for _nm_l in _names_l:
                if _gmm_as_str(_nm_l).startswith('**'):
                    _has_kwslot_l = 1
            if not _has_kwslot_l and _names_l:
                _left_l = gen._rt_call('MojoDict *', 'mojo_dict_copy',
                                       [_gmm_as_str(_kw_pair_s[1])])
                _zero_l = gen._new_val('int64_t', '0')
                for _nl in _names_l:
                    gen._rt_void('mojo_dict_pop_int',
                                 [_left_l, gen._intern_string(_gmm_as_str(_nl)), _zero_l])
                _left_n_l = gen._rt_call('int64_t', 'mojo_dict_len', [_left_l])
                _has_left_l = gen._cmp(f"{_left_n_l}", '!=',
                                       gen._cast('int64_t', '0'))
                _bb_left_l, _bb_done_l = gen._new_bb(), gen._new_bb()
                gen._cond_goto(_has_left_l, f"{_bb_left_l}", f"{_bb_done_l}")
                gen._emit_label(_bb_left_l)
                gen._emit_call('void', '', 'mojo_raise_unexpected_keyword',
                               [('char *', gen._intern_string(
                                   gimple_ctypes._c_escape(f"{struct_name}.{method}"))),
                                ('MojoDict *', _left_l)])
                gen._emit_label(_bb_done_l)
        return _bound_s
    if cand is None or cand.get('has_varargs'):
        return arg_pairs
    _names_s = _slot_param_names(cand)
    _exp_s: list = []
    _start0_s: int = 1 if has_receiver else 0
    for _ei_s in range(_start0_s, len(full_param_list)):
        _exp_s.append(_gmm_as_str(full_param_list[_ei_s]))
    _out_s = list(arg_pairs)
    for _kn_s2, _kv_s2 in _saved_kwargs_s:
        _idx_s: int = -1
        for _ni_s in range(len(_names_s)):
            if _gmm_as_str(_names_s[_ni_s]) == _gmm_as_str(_kn_s2):
                _idx_s = _ni_s
        if _idx_s < 0:
            continue
        while len(_out_s) <= _idx_s:
            _fill_s = len(_out_s)
            _ct_s = _exp_s[_fill_s] if _fill_s < len(_exp_s) else 'int64_t'
            _out_s.append(gen._default_expr_to_pair(
                dflt_map.get(_names_s[_fill_s]), param_ctype=_ct_s))
        _out_s[_idx_s] = _kw_dict_s[_gmm_as_str(_kn_s2)]
    return _out_s


def _lmc_struct_defines_method(gen, sname, method) -> bool:
    """True when `sname` itself is a struct this unit knows DEFINES `method`:
    a same-file signature candidate, a name in the parse-time method-name
    registration (which includes grafted inherited methods when the
    inheritance merge ran), or a home-unit signature under the method's
    C symbol. `func_return_types` is deliberately NOT consulted: the
    return-type inference pass registers a subclass key for an inherited
    method whose body is never emitted under the subclass name (measured:
    `Child_greet` present in `func_return_types` while `Child`'s
    method-name registration holds only its own `run`), so that table
    cannot distinguish "defines" from "inherits". The
    `_struct_method_names` read goes through `_as_set`: on the
    self-hosted path the bare `method in <set>` reads the set as a
    list (see the `_methods_here` comment in `_lower_struct_method_call`)."""
    _cands = (getattr(gen, '_struct_method_signatures', None) or {}).get(
        _gmm_sms_key(sname, method))
    if _cands is not None and len(_cands) > 0:
        return True
    _mh = (getattr(gen, '_struct_method_names', None) or {}).get(sname)
    if _mh and method in _as_set(_mh):
        return True
    _cs = _gmm_as_str(_ggf._struct_method_csym(gen, sname, method, ''))
    if _cs in (getattr(gen, '_home_struct_method_sigs', None) or {}):
        return True
    return False


def _lmc_defining_struct(gen, struct_name, method) -> str:
    """The struct in `struct_name`'s MRO that DEFINES `method`, or '' when
    none this unit knows does. Walks `_struct_bases` depth-first in
    declaration order (the `_gm_api_via_mro` walk); the first defining
    struct wins, which is the MRO answer.

    Why this exists: a typed call `self.inherited_method(...)` inside a
    subclass that the inheritance MERGE could not graft (its merge aborted
    incomplete — a base absent from the merge's by-name map, e.g.
    `_ActionsContainer(object)` poisoning `ArgumentParser`, or
    `ThemeSection(Mapping[str, str])` poisoning `_colorize`'s sections)
    used to compose the callee symbol from the RECEIVER's struct name
    (`argparse_ArgumentParser_add_argument`,
    `_colorize_Sub_no_colors`) — a symbol no TU defines or declares, so
    gcc refused the whole module TU (`implicit declaration`) and the
    dylib driver skipped it. The method's body IS emitted, under its
    defining struct (`argparse__ActionsContainer_add_argument`), and the
    subclass layout carries the base fields first (the merged field
    order), so binding the call to the defining struct — whose candidate
    signature, defaults and `_recv_expect` the caller then reads — is
    both the MRO answer and layout-correct. A subclass that OVERRIDES
    the method defines it itself (the walk stops at the receiver), and
    a grafted subclass defines it under its own name (the parse-time
    registration includes grafted methods), so both keep today's
    binding exactly."""
    struct_name = _gmm_as_str(struct_name)
    method = _gmm_as_str(method)
    if not struct_name or not method:
        return ''
    if _lmc_struct_defines_method(gen, struct_name, method):
        return struct_name
    _bases_map = getattr(gen, '_struct_bases', None) or {}
    if struct_name not in _bases_map:
        return ''
    _seen = set()
    _seen.add(struct_name)
    _stack = []
    for _b in reversed(list(_bases_map.get(struct_name) or ())):
        _stack.append(_as_str(_b))
    while _stack:
        _cur = _as_str(_stack.pop())
        if _cur in _seen:
            continue
        _seen.add(_cur)
        if _lmc_struct_defines_method(gen, _cur, method):
            return _cur
        for _b in reversed(list(_bases_map.get(_cur) or ())):
            _stack.append(_as_str(_b))
    return ''


def _lsmc_packs_before_params(candidate: dict, args: list) -> bool:
    """Whether `candidate` has a `*args` pack followed by more parameters and
    `_build_call_args_for_candidate` can bind this call: no `*` spread
    reaches into the parameters before the pack."""
    if not candidate.get('has_varargs'):
        return False
    pre_n = candidate['pre_star_count']
    if len(candidate['param_names']) <= pre_n:
        return False
    n_positional = 0
    has_star = False
    for a in args:
        op = _as_str(a.op) if isinstance(a, gimple_ctypes.UnaryOp) else ''
        if op == '**':
            continue
        if op == '*':
            has_star = True
            if n_positional < pre_n:
                return False
        n_positional += 1
    return not has_star or n_positional >= pre_n


def _lower_struct_method_call(gen, ov: str, ot: str, method: str, node,
                              virtual: bool = True) -> tuple:
    """Lower struct/class method calls: obj.method(args) → StructName_method(self, args).

    `virtual=False` forces the STATIC binding: `super().m()` must call the
    base's own definition even when a subclass overrides `m`, and the virtual
    helper would dispatch straight back into the override (`Square.info`'s
    `super().info()` became an infinite recursion, containers/.. classes/19).
    """
    func = node.func
    # Origin/ref accessors are semantically pointer identity in this
    # codegen's lowered representation (refs/origins erase to addresses).
    # Lower as pass-through when no concrete compiled method is known for
    # the receiver, to avoid emitting undefined symbols like
    # `int64_t__get_ref_with_unsafe_interior_origin`.
    if method in ('get_ref_with_unsafe_interior_origin',
                  '_get_ref_with_unsafe_interior_origin',
                  'get_ref_with_origin', '_get_ref_with_origin',
                  'get_unsafe_pointer', '_get_unsafe_pointer'):
        _sn_pt = gimple_exprtypes._struct_name_of(ot) if isinstance(ot, str) and gimple_ctypes.TypeLattice.ends_in_star(ot) else ''
        _has_concrete = False
        if _sn_pt:
            _has_concrete = (
                f'{_sn_pt}_{method}' in gen.func_return_types
                or method in gen._struct_method_names.get(_sn_pt, ())
                or gen._struct_method_csym(_sn_pt, method, '') in gen.func_return_types
            )
        if not _has_concrete and not (getattr(node, 'args', None) or getattr(node, 'kwargs', None)):
            t = gen._new_temp(ot)
            build.assign(gen, f'{t}', f'{ov}', f'  /* {method}: pass-through */')
            return ot, t
    is_class_ref = False
    # `cls.method(...)` inside a @classmethod: the receiver `cls` (in `ov`)
    # IS a real argument that must be prepended, exactly like `self` on an
    # instance-method call — unlike `StructName.method(...)` (a name-call
    # with no receiver value). Tracked separately so the "first C param
    # isn't `Struct *`" heuristic below (which is meant for `StructName.
    # staticmethod()`) does not wrongly suppress the `cls` argument.
    _is_cls_receiver = False
    if isinstance(func.obj, gimple_ctypes.IdentExpr) and func.obj.name in gen.struct_field_types:
        struct_name = func.obj.name
        is_class_ref = True
    elif isinstance(func.obj, gimple_ctypes.IdentExpr) and func.obj.name == 'cls':
        # `cls` is the classmethod receiver — resolve it to the struct
        # enclosing the current classmethod (current_func_name is e.g.
        # `TypeLattice_join_all` for a @classmethod inside TypeLattice).
        # Without this, `cls.join(...)` inside a classmethod compiled to
        # mojo_str_join (the `cls` receiver lowered to an opaque int and
        # `.join` resolved as a string method) — a hard segfault once the
        # self-host gate made these classmethod bodies actually compile.
        _cn = gen.current_func_name
        # Longest `_`-separated prefix that names a real struct or a
        # compiled `{prefix}_{method}` — NOT `rsplit('_', 1)`, which is
        # wrong when the ENCLOSING method's own name has an underscore
        # (`TypeLattice_join_all` -> 'TypeLattice_join', so `cls.join`
        # fell through here, `is_class_ref` stayed false, and the "first
        # param isn't Struct *" heuristic then dropped the `cls` arg and
        # padded a NULL — `join_all`'s inner `cls.join(result, t)` became
        # `TypeLattice_join(result, t, 0)`, corrupting every multi-element
        # `_infer_list_elem_type` / return-type join).
        _sn = ''
        if _cn:
            _pp = _cn.split('_')
            for _kk in range(len(_pp), 0, -1):
                _cand = '_'.join(_pp[:_kk])
                if (_cand in gen.struct_field_types
                        or f'{_cand}_{method}' in gen.func_return_types):
                    _sn = _cand
                    break
        if _sn and (_sn in gen.struct_field_types
                    or f'{_sn}_{method}' in gen.func_return_types):
            struct_name = _sn
            # `cls.a_staticmethod(...)` inside a @classmethod: unlike an
            # ordinary/classmethod target, a @staticmethod takes NO
            # implicit receiver at all — `cls` here is just the lookup
            # path, not an argument. Without this check every such call
            # (e.g. tarfile.py's `TarInfo.create_pax_header`, a
            # @classmethod, calling `cls._create_header(...)`, a
            # @staticmethod) got `cls` wrongly prepended as arg 0,
            # producing "too many arguments; expected N, have N+1".
            _is_cls_receiver = (
                f"{_sn}_{gimple_ctypes._safe_name(method)}" not in gen._static_methods)
        else:
            struct_name = gimple_exprtypes._struct_name_of(ot)
    else:
        struct_name = gimple_exprtypes._struct_name_of(ot)
        # If we couldn't determine struct from C type, try to look up variable's declared type
        if ((gimple_ctypes.TypeLattice.is_int_word(struct_name) or gimple_ctypes.TypeLattice.is_c_long(struct_name) or gimple_ctypes.TypeLattice.is_no_type(struct_name)) 
                and isinstance(func.obj, gimple_ctypes.IdentExpr)):
            _vname = func.obj.name
            # Check var_types, global var types, etc.
            _vtype = getattr(gen, 'var_types', {}).get(_vname) or getattr(gen, '_global_var_types', {}).get(_vname) or getattr(gen, '_inferred_var_types', {}).get(getattr(gen, 'current_func_name', ''), {}).get(_vname)
            if _vtype:
                # Try to extract struct name from Mojo type
                # Could be like "StringSpan[...]" or just "StringSpan"
                _vtype_str = str(_vtype)
                # Look for known struct names
                for _sn_cand in getattr(gen, 'struct_field_types', {}).keys():
                    if _sn_cand in _vtype_str and _sn_cand != '':
                        struct_name = _sn_cand
                        break
                else:
                    # Try common patterns
                    if 'StringSpan' in _vtype_str:
                        struct_name = 'StringSpan'
                    elif 'Span' in _vtype_str and 'StringSpan' not in _vtype_str:
                        # But Span is handled separately
                        pass
        if gimple_ctypes.TypeLattice.is_c_int(struct_name) and method in ('set', '__call__'):
            if isinstance(func.obj, gimple_ctypes.MemberExpr) and isinstance(func.obj.obj, gimple_ctypes.IdentExpr):
                if func.obj.obj.name == 'self':
                    if method == 'set' and func.obj.member == 'parent':
                        struct_name = 'Scope'
    # Inherited-method binding: when the receiver's struct does not itself
    # define `method` but a base in its MRO does, bind to the DEFINING
    # struct (see `_lmc_defining_struct` — the unmerged-subclass phantom
    # symbol `Child_<inherited>` that no TU declares). Every table read
    # below (candidates, defaults, `_recv_expect`, the virtual plan) then
    # keys on the struct that actually carries the method.
    _defining_struct = _lmc_defining_struct(gen, struct_name, method)
    if _defining_struct and _defining_struct != _gmm_as_str(struct_name):
        struct_name = _defining_struct
    # A classmethod called through its class (`Class.cm(x)`) binds `cls` to
    # the class tag exactly as `cls.cm(x)` does: prepend it, instead of
    # treating the written arguments as if they included `cls`.
    if (is_class_ref and not _is_cls_receiver
            and f"{struct_name}_{gimple_ctypes._safe_name(method)}" in gen._classmethod_names):
        _is_cls_receiver = True
    # Decorated method: the class attribute is the DECORATOR'S RESULT, not
    # the raw function — `@contextual def inst_def(self)` installs
    # `contextual(inst_def)`, a closure holding the raw function, and the
    # call must run that wrapper (which sets the parsed node's `context`;
    # the raw call left it None and `Node.first_token`'s
    # `assert context is not None` trapped). The wrapper value is built
    # lazily by the per-(struct, method) getter module_gen's
    # `_emit_struct_method_prototypes` emitted beside the raw prototype;
    # it is a compiled closure (a bound method whose self slot is the
    # capturing env), so the call is `mojo_maybe_bound_call_N` with the
    # receiver in the FIRST argument slot (the wrapper's own `self`
    # parameter) plus the call's arguments. Only a bare instance receiver
    # reaches this: a class reference (`Cls.m(...)`) has no object, and a
    # method a subclass redefines unwrapped shadows the inherited wrapper
    # (the virtual plan below keeps answering those statically — the
    # analyzer's Parser/PLexer pair has no such override). Python-mode
    # only, like the dyn-word dispatch arm: a `.mojo` struct's methods
    # have no decorators in this subset.
    _mrt0 = getattr(gen, '_method_returns_generator', None)
    _dw_gen_meth = (_mrt0 is not None) and (_mrt0.get((struct_name, method)) is not None)
    if (not is_class_ref and isinstance(ot, str) and gimple_ctypes.TypeLattice.ends_in_star(ot)
            and struct_name in (gen.struct_field_types or {})
            and not node.kwargs and not _dw_gen_meth):
        _dw_dec = (getattr(gen, '_decorated_method_wrapped', None) or {}).get((struct_name, method))
        if _dw_dec is None:
            _dw_bases = (gen._struct_bases or {}).get(struct_name)
            if _dw_bases:
                for _dw_b0 in _dw_bases:
                    _dw_dec = (getattr(gen, '_decorated_method_wrapped', None) or {}).get((_as_str(_dw_b0), method))
                    if _dw_dec is not None:
                        break
        if _dw_dec is not None:
            _dw_w = gen._new_temp('int64_t')
            gen._rt_into(_dw_w, _as_str(_dw_dec), [])
            _dw_wv = gen._cast('void *', _dw_w)
            _dw_args = [('void *', _dw_wv), ('int64_t', gen._to_int64(ot, ov))]
            for _dw_a in node.args:
                _dw_at, _dw_av = gen.lower_expr(_dw_a)
                _dw_args.append(('int64_t', gen._to_int64(_dw_at, _dw_av)))
            _dw_t = gen._call_expr('int64_t',
                                   f'mojo_maybe_bound_call_{1 + len(node.args)}', _dw_args)
            gen._word_mark_dyn(_dw_t)
            return 'int64_t', _dw_t
    # Same-file overload resolution: if this method's overloads were
    # registered from the CURRENT file's own AST (Pass 2b-bis), pick the
    # one matching this call site's arity/types instead of always
    # building the unsuffixed name — which is only ever actually defined
    # when the method isn't overloaded (see _struct_method_overload_ids:
    # overload_id is '' unless 2+ methods share this name). A struct
    # known only via dylib reflection has no entry here and falls
    # through to the unsuffixed name unchanged (cross-module overload
    # resolution is a separate follow-on, elaborate.py extension).
    _method_candidates = gen._struct_method_signatures.get(_gmm_sms_key(struct_name, method))
    _method_overload_suffix = ''
    _chosen_method = None
    # `len > 1` alone (the original gate) skipped overload resolution
    # entirely for a NON-overloaded method (the overwhelmingly common
    # case: exactly 1 registered candidate) -- fine for a positional-only
    # call site (the `else` branch below, `[gen.lower_expr(a) for a in
    # node.args]`, already handles that correctly), but a call site using
    # KEYWORD arguments against that single candidate fell through to the
    # SAME plain-positional `else` branch, which reads only `node.args`
    # and completely ignores `node.kwargs` -- every keyword argument was
    # silently dropped, later padded with the callee's own DEFAULT value
    # by the "pad missing trailing args" step below, regardless of what
    # was actually passed. `_resolve_overload` already handles a
    # single-entry candidate list correctly (returns it outright once
    # arity/kwarg-name checks pass), so also engaging it here for the
    # `node.kwargs` case reuses the same, already-correct,
    # kwargs-by-name-to-positional-slot binding
    # (`_build_call_args_for_candidate`) the genuinely-overloaded case
    # already relies on. Root-caused via `self._parse_funcdef(decs,
    # is_async=is_async)` in this compiler's own fire_compiler.py:
    # self-hosted, EVERY call site passing `is_async=True`/`is_async=
    # is_async` compiled to a hardcoded `(int64_t)0` regardless of the
    # real value, because `_parse_funcdef` has exactly one definition (no
    # overloads) -- confirmed by inspecting the generated GIMPLE C
    # directly (`_t60 = (int64_t)0;` at every one of the 5 real call
    # sites, even the literal `is_async=True` one). Downstream effect:
    # `FunctionDef.is_async` read back False for every genuinely-async
    # function parsed by the self-hosted compiler, corrupting the A3
    # stack-switch coroutine-detection prepass for any FILE COMPILED BY
    # THE SELF-HOSTED BINARY (gimple_gen_coro.py's `lower()`), a
    # plausible major contributor to the aside/bside sweep's CI-DIFF
    # backlog for any async-using file.
    # `_as_callexpr_node`: read `node.args`/`node.kwargs` as DIRECT struct
    # fields. A reflective `node.kwargs` read goes through
    # `_mojo_dispatch_getattr`, whose per-type table does not reliably carry
    # a CallExpr case (see bugs/CODEGEN_noshim_dumpfull_preexisting_
    # divergence.md continuation 7) — the miss sentinel 1 then made
    # `len(node.kwargs)` SIGSEGV in mojo_list_len(0x1). Same fix family as
    # `_gmm_as_str`/`_as_ident_node`.
    _cnode = _gmm_callexpr_node(node)
    # Compute counts into explicit ints and compare them, rather than
    # letting a MojoList-valued operand (`_cnode.kwargs`) participate in the
    # `or`/`and`. On the self-hosted path a boolean `or` whose operands are
    # `(<int> > <int>)` and a `MojoList *` was itself typed `MojoList *`, so
    # the enclosing `if` lowered to `mojo_list_len(<the boolean>)` and
    # SIGSEGV'd on `mojo_list_len(0x1)` for a 1-element candidate list
    # (std/collections/interval.mojo's IntervalTree.insert). All-bool
    # operands keep the condition's type bool.
    _n_candidates = 0
    if _method_candidates is not None:
        _n_candidates = len(_method_candidates)
    _n_kwargs = 0
    if _cnode.kwargs is not None:
        _n_kwargs = len(_cnode.kwargs)
    if _n_candidates > 0 and (_n_candidates > 1 or _n_kwargs > 0):
        _chosen_method = ggc._resolve_overload(gen, _method_candidates, _cnode.args, _cnode.kwargs)
        if _chosen_method is not None:
            _method_overload_suffix = _chosen_method['overload_id']
    elif _n_candidates == 1 and _lsmc_packs_before_params(_method_candidates[0], _cnode.args):
        # `def f(self, *args, **kw)` called `f(1)`: the pack is not the
        # last C parameter, so `_emit_call`'s trailing packer never ran and
        # the integer 1 was passed as the list.
        _chosen_method = _method_candidates[0]
        _method_overload_suffix = _chosen_method['overload_id']
    # `_gmm_as_str`: `_struct_method_csym`'s `-> str` return type goes
    # UNRESOLVED at this call site (an imported/GimpleGen method), so the
    # codegen typed `mangled` int64_t and every following
    # `dict.get(mangled)` key-coercion rewrote the key through
    # `mojo_str_from_int(<pointer>)` — the pointer's DECIMAL ADDRESS, never
    # the real "Struct_method" key. Every `_func_param_defaults` /
    # `func_return_types` / `_KNOWN_SIGS` lookup by mangled name then
    # missed. Re-tag as `str`.
    mangled = _gmm_as_str(_ggf._struct_method_csym(gen, struct_name, method, _method_overload_suffix))
    # An ERASED fat-pointer receiver (`Span *`) whose materialized instance this
    # unit registered for the parameter (`funcs_shared._erased_note_param_instance`,
    # part 5's step 4): the call must name the INSTANCE's symbol. The builtin
    # `Span_<method>` it used to compose is a name nothing defines — measured as
    # `U _Span_unsafe_ptr` from `_quicksort`'s object. The receiver stays a
    # `Span *` (decision A): the registered signature's first parameter is the
    # instance pointer, and `_emit_call` casts the same-address argument to it.
    _erased_inst = ''
    _eri = getattr(gen, '_erased_receiver_instances', None)
    if _eri and struct_name in gimple_ctypes.ERASED_SPAN_STRUCTS:
        _inst = _eri.get(_gmm_as_str(ov))
        if _inst:
            _alt_sym = _as_str(_inst) + '_' + _as_str(method) + _as_str(_method_overload_suffix)
            if _alt_sym in (gen.func_return_types or {}):
                mangled = _alt_sym
                _erased_inst = _as_str(_inst)
    # Virtual dispatch: when the declared receiver type is a base class
    # that subclasses override `method` with, the static binding would run
    # the base's definition (its `raise NotImplementedError`) on objects
    # whose runtime type defines the real method — see
    # _virt_dispatch_plan's docstring for the measured
    # Tools/cases_generator BlockStmt.tokens failure. Class references
    # (`Cls.method(...)` — the receiver is the class marker, not an
    # instance) and `cls.method(...)` classmethod receivers keep the
    # static binding: there is no object tag to switch on.
    # Typed `str` slots, not a dict-or-None: an untyped `None` is the word 0
    # in the self-hosted compiler and `is not None` on it is TRUE, which sent
    # every virtual call through `_vdp['helper']` (TypeError: object is not
    # subscriptable) once the plan's return type was inferred as a word.
    _vdp_helper: str = ''
    _vdp_ret: str = ''
    if (virtual and not is_class_ref
            and not (isinstance(func.obj, gimple_ctypes.IdentExpr)
                     and _gmm_as_str(func.obj.name) == 'cls')):
        _vdp_plan: list[str] = _virt_dispatch_plan(gen, struct_name, method, _method_overload_suffix)
        if len(_vdp_plan) == 2:
            _vdp_helper = _vdp_plan[0]
            _vdp_ret = _vdp_plan[1]
    _vdp_on: bool = _vdp_helper != ''
    if _vdp_on:
        mangled = _vdp_helper
    # Prefer the candidate's own precomputed return type (Pass 2b-bis) over
    # func_return_types[suffixed_key], which is only populated once THAT
    # overload's own body is emitted (Phase 2a, declaration order) — a call
    # from an earlier sibling overload's body would otherwise see nothing
    # yet and silently default to int64_t below.
    # Check the actually-emitted (possibly module-qualified) name FIRST —
    # a struct known only via dylib reflection (_register_reflected_struct)
    # registers its return/param types ONLY under the qualified key, since
    # that's the only symbol name that really exists; the bare fallback
    # below still matters for in-file/same-module methods, whose entries
    # are registered under the bare key by the earlier pre-pass.
    # Fallback to func_return_types[mangled] for structs not covered by
    # _struct_method_signatures (imported/reflected structs registered
    # after Pass 2b-bis, notably via _register_imported_structs).
    ret_type = _chosen_method['ret_type'] if _chosen_method is not None else \
        gen.func_return_types.get(mangled,
            gen.func_return_types.get(f"{struct_name}_{method}{_method_overload_suffix}", None))
    if ret_type is None and mangled in gen._KNOWN_SIGS:
        ret_type = gen._KNOWN_SIGS[mangled][0]
    if ret_type is None:
        ret_type = _imported_method_declared_ret(gen, struct_name, method)
    if (ret_type is None and method == 'copy'
            and f"{struct_name}_copy" not in gen.func_return_types
            and f"{struct_name}_copy" not in gen._KNOWN_SIGS):
        return 'int64_t', gen._cast('int64_t', ov)
    if ret_type is None:
        if method in ('get', 'get_symbol_type', 'pop', 'keys', 'values', 'items'):
            ret_type = 'char *' if method in ('get', 'get_symbol_type', 'pop') else 'MojoList *'
        elif method in ('load',):
            ret_type = 'int64_t'
        else:
            ret_type = 'int64_t'
    # THE DECLARATION IN THIS UNIT WINS WHEN IT SAYS VOID. An unannotated
    # method with no `return` (`def info(self, *args, **kwargs): ...`) is
    # inferred `void` by the definition/declaration pass, while the signature
    # pre-pass's placeholder for an unannotated name is `int64_t`. The call
    # then allocates an int64 temp and gcc rejects the assignment:
    # "invalid use of void expression" at every `printer.info(...)` statement
    # (the c-analyzer `__main__.py` chain). Only VOID overrides: a non-void
    # declaration never contradicts a more specific answer here.
    _hsms = getattr(gen, '_home_struct_method_sigs', None) or {}
    _decl_ret = None
    if _as_str(mangled) in _hsms:
        # The DEFINING unit's final signature — body-lowered, shared with every
        # importer's declaration pass in this whole-program compile. For a
        # method of a module compiled into this TU (`Printer.info` in the
        # c-analyzer's logging module) this is the ONLY place the `void`
        # answer exists when the call site is lowered before any import-time
        # signature carries it, and it is exactly what the prototype pass will
        # emit for that symbol.
        _decl_ret = _as_str(_as_list(_hsms[_as_str(mangled)])[0])
    if _decl_ret is None:
        _decl_ret = gen.func_return_types.get(_as_str(mangled))
    if (gimple_ctypes.TypeLattice.is_void(_as_str(_decl_ret))
            and not gimple_ctypes.TypeLattice.is_void(ret_type)):
        ret_type = _decl_ret
    # The virtual-dispatch helper RETURNS exactly the base method's result
    # (the plan refused to build one on any ret-type disagreement), so the
    # heuristic lookups above — which key on the helper name and would miss
    # — must not stand: force the planned type.
    if _vdp_on:
        ret_type = _vdp_ret
    # Bind keyword args to the resolved overload's parameter positions,
    # and (when the overload has a `*args` pack, e.g. DeviceGraphBuilder.
    # add_function's *Ts-typed variadic overloads) box the pack-matched
    # positional args into the MojoList* the real signature expects
    # instead of trying to pass them one-for-one by flat position — see
    # _build_call_args_for_candidate. Previously a kwarg-only call always
    # went through the unsuffixed catch-all variadic stub, which silently
    # dropped kwargs since it accepts any args; now that a real,
    # concretely-typed candidate is resolved, the value must actually be
    # passed.
    # Recorded parameter defaults for this method (gimple_module_gen.py's
    # Pass 10 populates `_func_param_defaults[f"{struct}_{method}"]` from
    # `m.param_defaults` — same source `_lower_named_call` uses for free
    # functions). `[(pname, default_ast), ...]`, only params that HAVE a
    # default, starting at the first defaulted position.
    _gpd1 = gen._func_param_defaults.get(mangled)
    _method_dflts = (_gpd1
                     or gen._func_param_defaults.get(
                         f"{struct_name}_{method}{_method_overload_suffix}")
                     or gen._func_param_defaults.get(f"{struct_name}_{method}")
                     or [])
    # Explicit loop, NOT `{pn: dv for pn, dv in _method_dflts}` (self-host
    # comprehension trap; tuple-unpacked `pn` also erases to int64_t).
    _method_dflt_map = {}
    for _dflt in _method_dflts:
        if not isinstance(_dflt, tuple):
            continue
        _pn0, _dv0 = _dflt
        _method_dflt_map[_gmm_as_str(_pn0)] = _dv0
    full_param_list = gen.func_param_types.get(mangled,
        gen.func_param_types.get(f"{struct_name}_{method}{_method_overload_suffix}", []))
    # The method-parameter registration passes key `func_param_types` by
    # the RAW method name (`ZipFile_open`), but `mangled` runs the name
    # through `_safe_name`, which rewrites C-reserved names (`open` ->
    # `mojo_open`). `_emit_call` only looks up `func_param_types[fname]`
    # with `fname == mangled`, so for such a method it found nothing and
    # skipped ALL argument coercion — a `char *` filename passed straight
    # into an `int64_t name` slot ("makes integer from pointer without a
    # cast"). Mirror the known signature onto the mangled key here.
    # COMPILE_FAIL_zipfile___init__.md blocker 2.
    if full_param_list and mangled not in gen.func_param_types:
        gen.func_param_types[mangled] = list(full_param_list)
    # `_erased_inst`: the receiver is an ERASED `Span *` this unit has a
    # materialized instance for (`_erased_receiver_instances`), so the callee's
    # own first parameter IS that instance's pointer — the receiver is a real
    # argument, and the comparison below must expect the instance type or this
    # heuristic reads the call as a static one and DROPS the receiver (measured:
    # `Span_..._unsafe_ptr (0)`).
    _recv_expect = f"{struct_name} *"
    if _erased_inst:
        _recv_expect = _erased_inst + ' *'
    # A REAL classmethod's slot 0 is the `cls` placeholder (`int64_t`), not
    # the struct pointer, so this heuristic must not read it as a static:
    # the receiver is still prepended (as `cls`), and flipping here shifted
    # every instance-classmethod call by one slot (`calc.make3(1, 2, 3)`
    # reached the body as cls=1, a=2, b=3, c=pad-0).
    if (not is_class_ref and not _is_cls_receiver
            and f"{struct_name}_{gimple_ctypes._safe_name(method)}" not in gen._classmethod_names
            and full_param_list and full_param_list[0] != _recv_expect):
        is_class_ref = True
    # A @staticmethod called THROUGH AN INSTANCE (`obj.my_staticmethod()`
    # — real Python allows this; the instance is simply not passed,
    # unlike an ordinary/classmethod call) still needs no implicit
    # receiver arg, exactly like the class-name-call path above already
    # special-cases via `_static_methods`. The `full_param_list[0] !=
    # "{struct_name} *"` heuristic just above can't detect this for a
    # TRULY zero-parameter static method (`full_param_list` itself is
    # empty, so the `and full_param_list` guard short-circuits) — found
    # via Tools/ftscalingbench/ftscalingbench.py's `obj.my_staticmethod()`
    # ("too many arguments... expected 0, have 1").
    if (not is_class_ref and not _is_cls_receiver
            and f"{struct_name}_{gimple_ctypes._safe_name(method)}" in gen._static_methods):
        is_class_ref = True
    # `_is_cls_receiver`: `cls` is prepended as arg 0 (like `self`), so one
    # C parameter is supplied by the receiver — same as `not is_class_ref`.
    expected_non_self = len(full_param_list) - (0 if (is_class_ref and not _is_cls_receiver) else 1)

    # A call-site `**dict` spread binds by parameter NAME, never as one
    # positional argument (the ordinary path below would put the dict in the
    # first slot after the receiver). The receiver is bound here, so the
    # binder sees the method's own parameters. An overloaded method, or a
    # shape `_lsmc_dict_spread_pairs` declines, takes the ordinary path.
    _dict_spread_pairs = None
    if _chosen_method is None and ggc._call_has_double_star_spread(node):
        _dict_spread_pairs = _lsmc_dict_spread_pairs(
            gen, mangled, struct_name, method, node, full_param_list,
            (not is_class_ref) or _is_cls_receiver, _method_dflts)
    if _dict_spread_pairs is not None:
        arg_pairs = _dict_spread_pairs
    elif _chosen_method is not None and _lsmc_packs_before_params(_chosen_method, _cnode.args):
        arg_pairs = ggc._build_call_args_for_candidate(
            gen, _chosen_method, _cnode.args, _cnode.kwargs, defaults=_method_dflt_map)
    elif _chosen_method is not None:
        # An unknown-arity spread bypasses the candidate builder (it binds
        # the container pair as parameter 0 and zero-pads): expand across
        # the chosen overload's slots instead, with the same judgments as
        # the ordinary path. Ref-scalar parameters keep the builder (its
        # per-arg conv dispatch). Written kwargs beside a spread also bypass
        # it: the builder lowered the `*args` container as parameter 0 and
        # zero-padded the rest, dropping the keyword values outright
        # (measured: `calc.add3(*args, c=3)` emitted the list pointer cast
        # to int64_t as `a` and literal 0 for `b`/`c`). Instead the written
        # keywords are packed into one dict pair and handed to the spread
        # consumer as a synthesized `**` spread (the node is shimmed for the
        # call and restored after), so by-name supply, multiple-values and
        # unexpected-keyword judgments are the consumer's own, exactly as
        # for a literal `**{...}` beside the spread.
        _use_spread_c: int = 0
        _kw_shim_c: int = 0
        _has_star_c: int = 0
        _has_dstar_c: int = 0
        _n_kwargs_c: int = 0
        if _cnode.kwargs is not None:
            _n_kwargs_c = len(_cnode.kwargs)
        for _ac in _cnode.args:
            if isinstance(_ac, gimple_ctypes.UnaryOp) and _as_str(_ac.op) == '*':
                _has_star_c = 1
            if isinstance(_ac, gimple_ctypes.UnaryOp) and _as_str(_ac.op) == '**':
                _has_dstar_c = 1
        if _n_kwargs_c == 0 and (_has_star_c or _has_dstar_c):
            _use_spread_c = 1
        _convs_c = _chosen_method.get('param_convs') or []
        for _cv_c in _convs_c:
            if _cv_c is not None and _cv_c != 'owned':
                _use_spread_c = 0
        if _n_kwargs_c > 0 and _has_star_c and not _has_dstar_c:
            _kw_shim_c = 1
            for _cv_c2 in _convs_c:
                if _cv_c2 is not None and _cv_c2 != 'owned':
                    _kw_shim_c = 0
        if _use_spread_c and full_param_list:
            _lcap_c = ggc.lower_call_arg_pairs(gen, _cnode.args)
            _bound_c = _expand_method_unknown_spread(
                gen, _cnode, mangled, struct_name, method, _lcap_c[0],
                _lcap_c[1], full_param_list,
                (not is_class_ref) or _is_cls_receiver, _chosen_method)
            if _bound_c is None:
                _bound_c = _lcap_c[0]
            arg_pairs = _bound_c
        elif _kw_shim_c and full_param_list:
            _lcap_c = ggc.lower_call_arg_pairs(gen, _cnode.args)
            arg_pairs = _expand_method_spread_with_kwargs(
                gen, _cnode, mangled, struct_name, method, _lcap_c[0],
                _lcap_c[1], full_param_list,
                (not is_class_ref) or _is_cls_receiver, _chosen_method,
                _method_dflt_map)
        else:
            arg_pairs = ggc._build_call_args_for_candidate(
                gen, _chosen_method, _cnode.args, _cnode.kwargs, defaults=_method_dflt_map)
    else:
        # Explicit accumulation loop, NOT `[gen.lower_expr(a) for a in
        # _cnode.args]` — a list comprehension is the established
        # self-hosted trap (result erased to the garbage non-list 1).
        _lcap_m = ggc.lower_call_arg_pairs(gen, _cnode.args)
        arg_pairs = _lcap_m[0]
        _arg_kinds_m = _lcap_m[1]
        arg_pairs = _repack_method_call_spread_args(
            gen, mangled, struct_name, method, _cnode.args, arg_pairs)
        # An ordinary method (no hardcoded kwargs slot — the repack above
        # is a no-op for those) never expanded an unknown-arity spread:
        # the container pair bound as parameter 0. Expand it across the
        # non-self slots with the free-function consumer, including its
        # tagged reads and runtime arity judgments.
        _kw_i_m = gen._func_kwargs_slot.get(
            mangled, gen._func_kwargs_slot.get(f"{struct_name}_{method}", -1))
        if _kw_i_m < 0 and full_param_list:
            _has_unknown_m: int = 0
            for _ak_m in _arg_kinds_m:
                if _ak_m == 'star' or _ak_m == 'dstar':
                    _has_unknown_m = 1
            if _has_unknown_m:
                _cand_m = None
                if _method_candidates is not None and len(_method_candidates) == 1:
                    _cand_m = _method_candidates[0]
                _has_star_m: int = 0
                _has_dstar_m: int = 0
                for _ak2_m in _arg_kinds_m:
                    if _ak2_m == 'star':
                        _has_star_m = 1
                    if _ak2_m == 'dstar':
                        _has_dstar_m = 1
                _n_kwargs_m: int = 0
                if _cnode.kwargs is not None:
                    _n_kwargs_m = len(_cnode.kwargs)
                if _has_star_m and not _has_dstar_m and _n_kwargs_m > 0:
                    # Written keywords beside the spread: the plain consumer
                    # declines on `node.kwargs` and hands the container back
                    # as parameter 0 (then zero-padded below). Use the
                    # written-kwargs shim instead.
                    arg_pairs = _expand_method_spread_with_kwargs(
                        gen, _cnode, mangled, struct_name, method, arg_pairs,
                        _arg_kinds_m, full_param_list,
                        (not is_class_ref) or _is_cls_receiver, _cand_m,
                        _method_dflt_map)
                else:
                    _bound_m = _expand_method_unknown_spread(
                        gen, _cnode, mangled, struct_name, method, arg_pairs,
                        _arg_kinds_m, full_param_list,
                        (not is_class_ref) or _is_cls_receiver, _cand_m)
                    if _bound_m is not None:
                        arg_pairs = _bound_m
            else:
                # A spread beside written keywords, with no unknown-arity
                # container to expand (a literal/tuple-elem spread already
                # lowered to positional pairs): the consumers above decline
                # on `node.kwargs`, so the keywords were silently dropped
                # and the slots zero-padded (measured: `calc.add3(*[1, 2],
                # c=3)` passed c=0). Route through the same written-kwargs
                # shim the chosen-candidate branch uses.
                _has_star_o: int = 0
                _has_dstar_o: int = 0
                for _ao in _cnode.args:
                    if isinstance(_ao, gimple_ctypes.UnaryOp) and _as_str(_ao.op) == '*':
                        _has_star_o = 1
                    if isinstance(_ao, gimple_ctypes.UnaryOp) and _as_str(_ao.op) == '**':
                        _has_dstar_o = 1
                _n_kwargs_o: int = 0
                if _cnode.kwargs is not None:
                    _n_kwargs_o = len(_cnode.kwargs)
                if _n_kwargs_o > 0 and _has_star_o and not _has_dstar_o:
                    _cand_o = None
                    if _method_candidates is not None and len(_method_candidates) == 1:
                        _cand_o = _method_candidates[0]
                    arg_pairs = _expand_method_spread_with_kwargs(
                        gen, _cnode, mangled, struct_name, method, arg_pairs,
                        _arg_kinds_m, full_param_list,
                        (not is_class_ref) or _is_cls_receiver, _cand_o,
                        _method_dflt_map)
    # CPython's binding TypeError for an ordinary instance-method call: the
    # unexpected keyword, the surplus, and the missing required parameters,
    # judged by the one shared helper (`_method_binding_message`) that the
    # free-function and constructor binders use. Judged only for a plain
    # instance method whose name is not overloaded: the recorded
    # `_full_param_names` row is then the signature the call resolves to. The
    # raise runs AFTER the arguments are lowered, because Python evaluates them
    # before binding. Without it a misspelled keyword was dropped and the call
    # ran (`o.m(1, 2, z=3)` printed `1 2` where CPython raises).
    _mb_static = (f"{struct_name}_{gimple_ctypes._safe_name(method)}" in gen._static_methods
                  or f"{struct_name}_{gimple_ctypes._safe_name(method)}" in gen._classmethod_names)
    if (not is_class_ref and not _is_cls_receiver and not _mb_static
            and _method_candidates is not None and len(_method_candidates) == 1):
        # The comptime bracket arguments threaded on as trailing runtime
        # parameters are not the user's positionals: CPython's count is over
        # what the user wrote (`c.m[f]()` on `def m(self)` is zero arguments).
        _mb_all = list(getattr(node, 'args', None) or [])
        _mb_user = _mb_all[:len(_mb_all) - _cnode.comptime_args]
        _mb_msg = ggc._method_binding_message(
            gen, struct_name, method, _mb_user,
            list(getattr(node, 'kwargs', None) or []), _method_dflt_map)
        if _mb_msg:
            ggc._emit_binding_type_error(gen, _mb_msg)
    # Static surplus judgment: a literal/elem-expanded spread (or a plain
    # over-arity call) has a compile-time argument count, and a fixed
    # method has nowhere for the surplus to go — CPython's TypeError,
    # emitted here because the alternative is a gcc "too many arguments"
    # hard error (`calc.add3(*[1, 2, 3, 4])` did not compile at all).
    # The raise diverges at run time; truncating afterwards only keeps
    # the unreachable emission gcc-valid. A vararg callee packs the
    # surplus instead and is exempt.
    if full_param_list and len(arg_pairs) > expected_non_self:
        _has_var_m: int = 0
        for _ft_m in full_param_list:
            if _gmm_as_str(_ft_m) == '...':
                _has_var_m = 1
        _cand_v = _chosen_method
        if _cand_v is None and _method_candidates is not None and len(_method_candidates) == 1:
            _cand_v = _method_candidates[0]
        if _cand_v is not None and _cand_v.get('has_varargs'):
            _has_var_m = 1
        if not _has_var_m:
            gen._emit_call('void', '', 'mojo_raise_too_many_positional',
                           [('char *', gen._intern_string(gimple_ctypes._c_escape(f"{struct_name}.{method}"))),
                            ('int64_t', gen._cast('int64_t', f"{expected_non_self}")),
                            ('int64_t', gen._cast('int64_t', f"{len(arg_pairs)}"))])
            arg_pairs = arg_pairs[:expected_non_self]
    if full_param_list and len(arg_pairs) < expected_non_self:
        # Slot names for the by-name default lookup: the resolved overload's, or
        # the sole candidate's when there was no overload resolution (a
        # positional-only call against a non-overloaded method).
        _slot_cand = _chosen_method
        if _slot_cand is None and _method_candidates is not None and len(_method_candidates) == 1:
            _slot_cand = _method_candidates[0]
        _slot_names = _slot_param_names(_slot_cand) if _slot_cand is not None else []
        _arm_r = _lsmc_pad_defaults(gen, _is_cls_receiver, _method_dflt_map, _slot_names, arg_pairs, expected_non_self, full_param_list, is_class_ref, callee_label=f"{struct_name}.{method}", _self_in_args=(is_class_ref and not _is_cls_receiver and not _mb_static))
        if _arm_r is not None:
            return _arm_r
    # Auto-stub if the mangled method name has no known declaration. Check
    # both the suffixed key (this specific overload) and the bare key
    # (set for ANY overload by Pass 2b's return-type inference, which
    # runs to a fixpoint before any method body is lowered) — a same-
    # struct call from one overload's body into a not-yet-processed
    # sibling overload only has the bare key available at this point,
    # since the suffixed key is only set when THAT overload's own
    # definition is emitted, which may happen later in emission order.
    # Is this method's BODY going to be emitted in this translation unit at
    # all? `gen_module_impl`'s StructDef arm emits one body per method of
    # every StructDef in the module's statements, and `_struct_method_names`
    # is the registration of exactly those StructDefs' methods — populated at
    # parse/registration time, so it is already answered for a transitively
    # imported module by the time a ROOT-module call site asks, and SHARED
    # with every nested temp_gen so a root call site sees a sibling's struct.
    # The two `func_return_types` lookups below cannot: at the call site in
    # `lm/main.py` neither `lm_helper_Thing_show` nor `Thing_show` is in it
    # yet, because the module that defines the method is inlined into the same
    # parts list LATER.
    #
    # Needed because the stub is a bare `int64_t f (...);` guarded by
    # `_MOJO_STUB_<Struct>_<method>`, and that guard is DEFINED by the stub
    # itself — so nothing can suppress it afterwards, and the real definition
    # that follows is a hard "conflicting types for '<mangled>'; have
    # 'int64_t(Thing *)'" on every one of its call sites. Measured in link
    # mode over three modules (`lm/main.py` -> `lm/mid.py` -> `lm/helper.py`,
    # `t = lm.mid.make(7); print(t.show())`): the root emitted
    # `int64_t lm_helper_Thing_show (...);` and the inlined `lm/helper.py`
    # emitted the real `int64_t __GIMPLE lm_helper_Thing_show (Thing * self)`.
    # The struct-typedef pass's OWN guard is `_MOJO_STUB_<Struct>` (no method
    # name), so it could never have suppressed this one.
    # `_as_set`: `_struct_method_names` is `dict[str, set[str]]`, but the value
    # type is not recorded on the self-hosted path, so the bare lookup was
    # compiled as a LIST and `method not in _methods_here` ran
    # `mojo_list_contains_str` over a `MojoSet` -- a strcmp on garbage, the
    # SIGSEGV that killed every self-hosted compile that lowered a method call.
    _mh_raw = (getattr(gen, '_struct_method_names', {}) or {}).get(struct_name)
    _methods_here: set = set()
    if _mh_raw:
        _methods_here = _as_set(_mh_raw)
    if (mangled not in gen._KNOWN_SIGS
            and mangled not in gen.func_return_types
            and f'{struct_name}_{method}{_method_overload_suffix}' not in gen.func_return_types
            and f'{struct_name}_{method}' not in gen.func_return_types
            and method not in _methods_here
            and mangled not in gen._auto_stubbed
            and mangled not in gimple_codegen._SELFHOST_HARDCODED_FUNCS
            and f'{struct_name}_{method}' not in gimple_codegen._SELFHOST_HARDCODED_FUNCS):
        _arm_r = _lsmc_autostub(gen, method, mangled, struct_name)
        if _arm_r is not None:
            return _arm_r

    # For a `cls.` receiver the value passed is the classmethod's own
    # `int64_t cls` (a class-tag placeholder, not a real struct pointer) —
    # prepend it as `int64_t` so call-site parameter inference doesn't
    # decide the callee's `cls` param is a `Struct *`.
    # Explicit cast, not a type change: the receiver's `_elem_types`/
    # `_actual_types` entries (if any) key on `ov`, and the caller's own
    # use of the receiver var is untouched.
    if (mangled == 'int64_t_as_unsafe_any_origin' and ot
            and '*' in _as_str(ot) and not _is_cls_receiver):
        # fire_runtime DEFINES this as `int64_t
        # int64_t_as_unsafe_any_origin (int64_t v)` — a single int64_t
        # param. A pointer receiver (`Pointer(to=x)`) hands over its
        # address; the explicit cast keeps the TYPED declaration
        # gcc-clean (measured 2026-10-22: `passing argument 1 of
        # 'int64_t_as_unsafe_any_origin' makes integer from pointer
        # without a cast`). Word receivers already arrive as int64_t.
        # The cast goes through `_new_val` (a GIMPLE temp), NOT inline
        # in the argument: a `__GIMPLE`-tagged function's body must be
        # RAW GIMPLE (one op per statement) and a cast directly inside
        # a call argument is rejected there (measured 2026-10-22:
        # "expected expression before '(' token" in
        # std/python/bindings.mojo's `PyType_FromSpec` call site —
        # same strict-parser family _new_val's negative-literal note
        # documents). See the decl branch above + fire_runtime.c.
        _recv_pair = ('int64_t', gen._cast('int64_t', ov))
    elif _is_cls_receiver:
        _recv_pair = ('int64_t', ov)
    elif (not is_class_ref
            and f"{struct_name}_{gimple_ctypes._safe_name(method)}" in gen._classmethod_names):
        # A REAL @classmethod called THROUGH AN INSTANCE
        # (`default_theme.no_colors()` in Lib/_colorize.py's top level):
        # CPython binds `cls` to the receiver's CLASS, but the plain
        # instance prepend below handed the method the instance POINTER
        # as `cls` -- the body's `cls(**state)` construction then called
        # the instance word as a function pointer (SIGBUS at load, the
        # frame's callee address being the heap instance). Prepend the
        # receiver struct's shared class HANDLE instead, the same word the
        # class-name call arm prepends (`(ot, ov)` there already IS the
        # class-ref value, and a class value is a handle, never a bare
        # tag -- the int-equal-to-class-tag printing bug).
        _recv_pair = ('int64_t', ginf.class_handle_word(gen, struct_name))
    else:
        _recv_pair = (ot, ov)
    _prepend_recv = (not is_class_ref) or _is_cls_receiver
    # Explicit accumulation, NOT `([_recv_pair] + arg_pairs) if _prepend_recv
    # else arg_pairs`: a list-literal `+` concat is the established
    # self-hosted trap (element/element-type erasure; here it produced the
    # garbage non-list 1, which `_call_expr` then iterated -> `mojo_list_len
    # (0x1)` SIGSEGV compiling std/collections/dict.mojo).
    # A parameter that is the TAGGED word (`def m(self, x=None)`, or one the body
    # contradicts) is passed boxed by kind, an omitted `= None` argument as the
    # None box: the callee reads it with `mojo_word_is_none`, and the bare 0 the
    # padding supplies is the integer, not None. The free-function call lowerings
    # do this (`_lower_named_call`); a method call did not, so the self-hosted
    # compiler's `self._infer_return_type(body)` handed `func_def=None` to its
    # callee as 0 and the callee dereferenced it.
    _mkey = f"{struct_name}_{_as_str(method)}"
    _mnames = (getattr(gen, '_method_param_names', None) or {}).get(_mkey)
    if _mnames is not None:
        arg_pairs = ginf._box_param_call_args(
            gen, _mkey, arg_pairs, getattr(node, 'args', None),
            getattr(node, 'kwargs', None), _mnames)
    all_arg_pairs = []
    if _prepend_recv:
        all_arg_pairs.append(_recv_pair)
    for _ap0 in arg_pairs:
        all_arg_pairs.append(_ap0)
    # A fresh argument the static callee does not keep is freed AFTER the call
    # (the callee has finished reading it). Only the plain static instance call
    # qualifies: a virtual-dispatch helper may run an override with a different
    # body, a `Cls.m(...)` / `cls.m(...)` call has no receiver argument to
    # offset from, and a generator method's frame outlives the call.
    _free_static_args = (not _vdp_on and not is_class_ref and not _is_cls_receiver)
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        _void_res = gen._void_call(mangled, all_arg_pairs)
        if _free_static_args and (getattr(gen, '_method_returns_generator', None) or {}).get((struct_name, method)) is None:
            _free_fresh_args_of_static_method_call(gen, struct_name, method, node, arg_pairs)
        return _void_res
    _mret_api = None
    _mrt = getattr(gen, '_method_returns_generator', None)
    if _mrt:
        _mret_api = _mrt.get((struct_name, method))
    _mret_call_word = False
    if _mret_api is not None and ret_type != 'MojoGenerator *':
        ret_type = 'MojoGenerator *'
        # The callee's emitted signature is a WORD — its body ends in
        # `mojo_gen_note_a3(...)`, which returns the handle as an `int64_t` —
        # so call into a word and cast, exactly as the class-value path does.
        # Assigning the word straight to a `MojoGenerator *` temp is the
        # implicit int-to-pointer conversion gcc refuses ("invalid conversion
        # in gimple call"), which is the c-analyzer `info.py` family.
        _mret_call_word = True
    if _mret_call_word:
        _gw = gen._call_expr('int64_t', mangled, all_arg_pairs)
        t = gen._cast('MojoGenerator *', _gw)
    else:
        t = gen._call_expr(ret_type, mangled, all_arg_pairs)
    if _free_static_args and not _mret_call_word:
        _free_fresh_args_of_static_method_call(gen, struct_name, method, node, arg_pairs)
    # Stage 5c: a METHOD whose return slot is a scalar beside `None`
    # (`_gmp_collect_boxed_return_names`) returns the tagged word, exactly as a
    # free function in `_ret_may_hold_mixed` does. Mark the result so a caller
    # that binds or prints it renders by the box's kind instead of the integer
    # 0 the None arm shares its bits with. Both the bare `Struct_method` key
    # the pass records and the qualified C symbol are asked: the bare key is
    # what an in-file method has, the qualified one covers a reflected/imported
    # struct registered under its module symbol.
    if gimple_ctypes.TypeLattice.is_word(ret_type) \
            and (_as_str(struct_name) + '_' + _as_str(method)
                 in getattr(gen, '_ret_may_hold_mixed', ())
                 or _as_str(mangled) in getattr(gen, '_ret_may_hold_mixed', ())):
        gen._word_mark_boxed(t)
        gen._word_mark_tagged(t)
    # A method whose returns mix UNRELATED struct pointers
    # (`funcs_shared.returns_struct_union`): the word is a RAW struct pointer.
    if gimple_ctypes.TypeLattice.is_word(ret_type) \
            and (_as_str(struct_name) + '_' + _as_str(method)
                 in getattr(gen, '_ret_struct_union', ())
                 or _as_str(mangled) in getattr(gen, '_ret_struct_union', ())):
        gen._word_mark_struct_union(t)
    # H2/rule 1: a REFS-ONLY return slot (the method's defining unit decided
    # every non-None return value is a reference). The bare 0 IS None, so
    # print/str spell it by the runtime's word-or-None rule. The bare key is
    # an in-file method's; the qualified one an imported method's published
    # signature (see `_imported_refs_ret_syms`).
    if gimple_ctypes.TypeLattice.is_word(ret_type) \
            and (_as_str(struct_name) + '_' + _as_str(method)
                 in getattr(gen, '_ret_refs_names', ())
                 or _as_str(mangled) in getattr(gen, '_ret_refs_names', ())
                 or _as_str(mangled) in getattr(gen, '_imported_refs_ret_syms', ())):
        gen._word_mark_refs_none(t)
    # A METHOD whose return slot is a word of unknown kind: its own body's
    # return handler observed a BOX/DYN word there and recorded the function
    # name in `_ret_boxed_word_funcs` (emit_stmts' ReturnStmt) -- the shape
    # `def stored(self, k): return self.d.get(k)`, whose boxed get answers a
    # miss (and a stored `None`) with the shared None BOX. The FREE-function
    # call site consults that set (`emit_calls._lnc_boxed_word_ret`); the
    # method call site did not, so `v = s.stored(k)` handed an UNMARKED word
    # to the bind and `if not v` lowered to `v == 0`: the None box is a
    # non-zero pointer, so the condition read truthy where CPython reads
    # falsy (and `bool(v)` / `while v:` / `v is None` disagreed with it too,
    # bugs/CODEGEN_not_on_unannotated_none_typed_as_int). The mark is
    # MAYBE-NONE alone -- the narrow fact whose whole contract is "only the
    # None question asks the box": the truthiness consumers (`_ensure_bool_cond`,
    # the `not` arm, the `bool()` builtin) then answer through
    # `mojo_truthy_word`, and `_lbt_boxed_none_compare` reads the box's kind.
    # NOT the free channel's boxed+tagged triple: `mark_boxed` sets the
    # BIND-side flag, and a bind of a BIND-box word takes the unwrap path
    # (`mojo_box_word`), which turns the None box into its bare 0 bits --
    # the very conflation this mark exists to avoid, for `is None` this time.
    # The flag travels with the bind (`carry` moves FLAG_MAYBE_NONE) and
    # through the module-global store/read hop (`_note_global_store_types` /
    # `_lie_global_window`), so a local or global `v` keeps it to its
    # consumers. Both the bare `Struct_method` key the return handler
    # records and the qualified C symbol are asked, as the arms above are.
    if gimple_ctypes.TypeLattice.is_word(ret_type) \
            and ((_as_str(struct_name) + '_' + _as_str(method)
                 in getattr(gen, '_ret_boxed_word_funcs', ())
                 or _as_str(mangled) in getattr(gen, '_ret_boxed_word_funcs', ()))
                or (_as_str(struct_name) + '_' + _as_str(method)
                 in getattr(gen, '_ret_maybe_none_flagged_word_funcs', ())
                 or _as_str(mangled) in getattr(gen, '_ret_maybe_none_flagged_word_funcs', ()))):
        gen._word_mark_maybe_none(t)
    if _mret_api is not None:
        gen._generator_var_api[t] = _mret_api
        gen._actual_types[t] = 'MojoGenerator *'
        # The method returned a freshly constructed generator: own it, so a
        # direct consumer of the result destroys it after draining (see
        # _generator_value_owned). This is the `obj.method()` generator the
        # comprehension drain used to leak per call.
        gen._generator_value_owned[t] = True

    if mangled in gen._return_elem_types:
        _elem_put(gen, t, gen._return_elem_types[mangled])
        if mangled in gen._return_nested_elem_types:
            gen._nested_elem_types[t] = gen._return_nested_elem_types[mangled]
        if gimple_ctypes.TypeLattice.is_int_word(ret_type):
            gen._actual_types[t] = 'MojoList *'
    # The per-slot twin of the block above. A struct method that RETURNS a
    # heterogeneous tuple (`_ListIter.bounds` -> `(iter_len, {iter_len})` —
    # an int slot + a MojoSet* slot) records its per-slot ctypes at the
    # return (emit_stmts.py's `_return_slot_types[current_func_name]`), but
    # this struct-method-call path re-keyed only the JOINED elem, whose join
    # is a single pointer type: the caller's `a, b = m()` unpack then read
    # slot 0 with the joined `MojoSet *`, and `a + n` became pointer
    # arithmetic over an incomplete type — a hard gcc error (an ICE under
    # -fgimple, tree.cc:5208). `_lower_named_call`'s own block covers
    # bare-name calls; this is the struct-method half of the same gap.
    if mangled in gen._return_slot_types:
        gen._tuple_slot_types[t] = gen._return_slot_types[mangled]
    if mangled in gen._return_bool_slots:
        gen._tuple_bool_slots[t] = gen._return_bool_slots[mangled]
    return ret_type, t

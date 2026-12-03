# Moved from gimple_gen_calls.py - gimple C/GIMPLE backend (mojo/backend_gimple).
# Shared analysis lives in mojo/middle/*; this file is emission.
"""Call/constructor/subscript lowering for the GIMPLE backend.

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
    _as_str, _sms_key, _as_ident_node,
)
import regex_compile
import mlir
import mojo.backend_gimple.device_glue as _gmi_glue
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _var_put
from mojo.middle.types import _elem_name, _elem_put
import mojo.ir.build as build
import mojo.middle.simd_width as _simd_width
import mojo.middle.float8_dtype as _float8_dtype
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
from mojo.middle.stmts_shared import _annotation_container_elem_type
import fire_compiler as N
from fire_compiler import is_fstring_literal, decode_c_escapes
from mojo.middle.exprtypes import _walk_ast_invalidate
import mojo.middle.itcursor as itc
import mojo.middle.lambdareduce as _gld
import mojo.middle.loops_shared as _gls
import mojo.middle.iter_factory as iter_factory
import gimple_codegen
import mojo.backend_gimple.emit_exprs as gex
import mojo.backend_gimple.emit_methods as gmp
import mojo.backend_gimple.emit_infra as ginf
import mojo.backend_gimple.emit_calls as ggc

# Re-export shared helpers from mojo.middle.calls_shared via explicit imports.
# (Was globals().update(dir(_shared)); self-hosted globals() is a
# weak stub returning NULL — see runtime/fire_runtime.c _globals.)
from mojo.middle.calls_shared import *  # noqa: F401,F403
from mojo.middle.types import _SCALAR_INT_TYPES, _SCALAR_FLOAT_TYPES  # underscore: `import *` won't carry them
from mojo.middle.funcs_shared import _find_symbol_home_module, callee_return_slot_unknown, param_default_pairs
import mojo.middle.funcs_shared as _gfs  # `_resolve_struct_cname`: the module-qualified class identity
from fire_compiler import _as_dict
from mojo.middle.calls_shared import (
    _is_pointer_ctype, _null_default_pair,
    _as_str, _build_call_args_for_candidate, _callable_default_generator,
    _callable_param_generator_apis, _callable_param_ret_types, _callable_value_symbol, _default_expr_to_pair,
    _ident_call_name, _isinstance_type_name, _pack_kwargs_dict,
    _resolve_overload, _sms_key
)
from mojo.middle.stmts_shared import _annotation_container_elem_type
from mojo.middle.methods_shared import _is_selfhost_source_file

# `isinstance(x, bool)`'s SOURCE spelling: a Python type name, not a C type.
_PY_BOOL_TYPE_NAME = 'bool'

def _module_generic_function_names(gen) -> set:
    """Names of this module's top-level generic FUNCTIONS (a `comptime_params`
    list on a FunctionDef), read from the root statements the pipeline gave the
    generator. A generic is instantiated only in link mode."""
    names = set()
    for stmts in (getattr(gen, '_closure_call_stmts', None) or []):
        for st in stmts or []:
            if type(st).__name__ == 'FunctionDef' and getattr(st, 'comptime_params', None):
                names.add(st.name)
    return names


def _refuse_in_process_bracket_call(gen, node) -> None:
    """Raise for a bracketed call `f[...](...)` to a generic FUNCTION of this
    module, compiled in the single-unit path (not link mode).

    Link mode instantiates the generic; the single-unit path cannot deliver
    the instance (its text has no definition, and the instance object is not
    part of the returned C), and a stub `0` here would be a silent wrong
    answer (`print(f[1]())` printed 0, the build prints 2). Refusing names
    link mode, which is the path that does instantiate it."""
    if (isinstance(node.func, gimple_ctypes.SubscriptExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and not getattr(gen, 'link_imports', False)
            and node.func.obj.name in _module_generic_function_names(gen)):
        raise RuntimeError(
            f"cannot compile in-process: a bracketed call "
            f"{node.func.obj.name}[...]() needs the generic instantiated, which "
            f"the single-unit path does not do; link mode (fire build) does")


def _generator_star_slot(api: dict, node) -> int | None:
    """The C-signature slot of a generator's `*args` parameter, when this
    call packs its positional arguments into it, else None.

    A `*args` coroutine takes ONE `MojoList *` slot (see `_star_slot` in
    mojo/middle/coro.py), so the caller must build that list from the
    trailing positional arguments. A call that spreads an iterable into the
    argument list (`gen(*xs)`) is NOT packed here: its element count is not
    known at compile time, so it keeps the spread's own lowering and this
    returns None."""
    _star = api.get('star_slot')
    if _star is None:
        return None
    for _a in getattr(node, 'args', None) or []:
        if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '*':
            return None
    return _star


def _pack_generator_star_args(gen, arg_pairs: list, star: int) -> list:
    """Replace the trailing positional arguments from slot `star` on with
    one `MojoList *` built from them. Each element is appended with the
    accessor its own C type needs and its slot recorded with the kind that
    accessor stores (`_append_vararg_element` / `_vararg_elem_kind` /
    `_pack_vararg_kinds`, shared with every other `*args` packing site) --
    so the body's element reads (`mojo_list_get_str` / `_get_double` /
    `_get_int`, chosen from the call-site element kind) see the same bits
    they were stored as, and the list's per-slot kinds describe a `char *`
    or a double instead of leaving it to the int-vs-pointer heuristic. The
    scanner refuses a call whose trailing arguments disagree in kind, so
    one list never mixes accessors. Expects every fixed slot before `star`
    to be filled already."""
    _fixed = arg_pairs[:star]
    _lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
    _kind_bytes = []
    for _gi in range(len(arg_pairs) - star):
        _gt = _as_str(arg_pairs[star + _gi][0])
        _gv = _as_str(arg_pairs[star + _gi][1])
        _kind_bytes.append(_append_vararg_element(gen, _lst, _gt, _gv))
    if _kind_bytes:
        _pack_vararg_kinds(gen, _lst, ''.join(_kind_bytes))
    _mark_varargs_pack(gen, _lst)
    return _fixed + [('MojoList *', _lst)]


def _generator_api_for_start_symbol(gen, start_name: str):
    """The registered coroutine api whose `_start` symbol is `start_name`
    (`<api base>_start`), or None. The api registry is keyed by source name,
    which a `__mgco_<name>_start` symbol does not carry, so the lookup goes
    through the api's own `base`."""
    for _api in gen._generator_api.values():
        if f"{_api.get('base')}_start" == start_name:
            return _api
    return None




def _call_has_double_star_spread(node) -> bool:
    for _a in getattr(node, 'args', None) or []:
        if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '**':
            return True
    return False


def _callee_expected_params(gen, fname, fname_raw):
    """The C parameter types the callee `fname_raw` (emitted as `fname`)
    expects, or an empty list when nothing is known about it."""
    # Function-local import: gimple_gen_funcs already imports this module.
    import mojo.backend_gimple.emit_funcs as _ggf_eff
    # For a call this module resolved to ONE of its own same-named free
    # functions, the arity/coercion contract is THAT overload's, not the
    # canonical first declaration's: `_effective_param_types(fname_raw)` reads
    # tier 1 (`_local_def_pts`) by bare name, so a 1-argument `b64encode(span)`
    # was padded to the 2-argument sibling's arity ("too many arguments").
    # `_local_overload_call_symbol` recorded the chosen overload's ctypes under
    # the emitted `fname`; prefer it exactly when the name is an overload set.
    _ov_nodes = (getattr(gen, '_local_def_overloads', None) or {}).get(fname_raw)
    if _ov_nodes and len(_ov_nodes) >= 2:
        expected_params = gen.func_param_types.get(fname) or []
    else:
        expected_params = _ggf_eff._effective_param_types(gen, fname_raw)
    if not expected_params:
        expected_params = gen.func_param_types.get(fname_raw, [])
    if not expected_params and fname_raw in gen._KNOWN_SIGS:
        expected_params = gen._KNOWN_SIGS[fname_raw][1]
    elif not expected_params and fname in gen._KNOWN_SIGS:
        # `fname_raw` (the ORIGINAL Python name, e.g. 'eval') is never
        # itself a _KNOWN_SIGS key — only its `BUILTIN_VALUE_MAP`-renamed
        # C symbol ('mojo_eval') is. Python's 1-arg `eval(expr)` (the
        # overwhelmingly common form; globals/locals default to the
        # caller's own scope) called this renamed 3-arg C function with
        # only 1 argument, a hard "too few arguments" compile error —
        # found via Tools/build/generate_token.py's own `eval(string)`.
        # mojo_eval's own globals/locals params are unused anyway (a
        # documented eval() stub — real eval() can't run in a compiled
        # C bootstrap), so padding with NULL below is exactly right,
        # not just "doesn't crash."
        expected_params = gen._KNOWN_SIGS[fname][1]
    return expected_params


def _try_lower_call_with_dict_spreads(gen, node, fname, fname_raw,
                                      expected_params, defaults,
                                      param_names, kwslot=-1,
                                      for_generator_start=False):
    """Bind a call that contains `**dict` argument spreads by parameter NAME.

    Returns a full `arg_pairs` list when handled, or None when this helper
    cannot safely lower the shape (so callers may fall back). Raises
    RuntimeError to refuse an ambiguous/unsupported spread shape rather than
    miscompiling it (a positional guess is never correct).
    """
    args = list(getattr(node, 'args', None) or [])
    kwargs = list(getattr(node, 'kwargs', None) or [])
    spread_args = []
    pos_nodes = []
    has_star_spread = False
    for _a in args:
        if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '**':
            spread_args.append(_a.operand)
        elif isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '*':
            has_star_spread = True
            pos_nodes.append(_a)
        else:
            pos_nodes.append(_a)
    if not spread_args:
        return None
    # Shapes this helper does not bind are left to the ordinary call path
    # (return None), exactly as before this helper existed. They must not be
    # a compile error: the compiler's own interpreter forwards
    # `_mojo_minmax(True, *args, **kwargs)`, and a refusal here made
    # myinterpreter.py uncompilable. The decision is taken BEFORE anything is
    # lowered, so the fallback evaluates each argument once.
    #   - several `**` spreads, or `*` mixed with `**`;
    #   - a callee whose parameter names are not known statically;
    #   - more positional arguments than named slots;
    #   - a `double` parameter (no runtime pop for it yet).
    # A `*` spread of a LITERAL beside the `**` one: its arity is a
    # compile-time fact, so its elements become positional argument NODES and
    # the call binds by name like any other -- `add3(*[], **kwargs)` and
    # `label(*["a", "-"], **{"tail": ""})` are ordinary Python. Before this
    # the whole call declined to the fallback, which passed the spread list as
    # parameter 0 (a pointer printed for `add3(*[], **kwargs)`, funcs/28). A
    # spread whose arity is not literal still declines, as does a literal that
    # itself contains a starred element.
    if has_star_spread:
        _expanded = []
        for _a in pos_nodes:
            if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '*':
                _op = _a.operand
                if not isinstance(_op, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr)):
                    return None
                for _el in list(_op.elements):
                    if isinstance(_el, gimple_ctypes.UnaryOp) and _as_str(_el.op) in ('*', '**'):
                        return None
                    _expanded.append(_el)
            else:
                _expanded.append(_a)
        pos_nodes = _expanded
        has_star_spread = False
    if len(spread_args) != 1 or has_star_spread:
        return None
    if not param_names or not expected_params or len(param_names) != len(expected_params):
        return None
    _named_slots = len(expected_params)
    if kwslot is not None and 0 <= kwslot < _named_slots:
        _named_slots -= 1
    if len(pos_nodes) > _named_slots:
        return None
    if 'double' in expected_params:
        return None
    # Disallow duplicate explicit keyword names (should not parse, but be safe).
    seen_kw = set()
    for _kn, _ in kwargs:
        _ks = _as_str(_kn)
        if _ks in seen_kw:
            raise RuntimeError(
                f"cannot compile module: duplicate keyword argument {_ks!r} "
                f"in call to {fname_raw!r}")
        seen_kw.add(_ks)

    nparams = len(expected_params)
    # Build defaults by parameter name (trailing-defaults convention).
    dflt_by_name = {}
    if defaults:
        # defaults are usually list of (name, expr) or just exprs aligned to tail;
        # handle common forms.
        try:
            if defaults and isinstance(defaults[0], tuple):
                for _dn, _dv in defaults:
                    dflt_by_name[_as_str(_dn)] = _dv
            else:
                _first = nparams - len(defaults)
                for _i, _dv in enumerate(defaults):
                    _pi = _first + _i
                    if 0 <= _pi < len(param_names):
                        dflt_by_name[_as_str(param_names[_pi])] = _dv
        except Exception:
            pass

    # Lower positional args and explicit kwargs.
    pos_pairs = [gen.lower_expr(_a) for _a in pos_nodes]
    kw_pairs = { _as_str(_kn): gen.lower_expr(_kv) for _kn, _kv in kwargs }
    # Validate positional count.
    if len(pos_pairs) > nparams:
        # let normal arity handling/refusal deal with surplus in general,
        # but with spread binding it's unsafe to guess.
        pass
    # Bind fixed params by name, collecting extras for **kwargs slot if present.
    bound = [None] * nparams
    # Positionals fill in order, but skip kwslot (if it's a real slot position).
    pos_i = 0
    # Determine which slots are "fixed" user params. kwslot is callee's **kwargs.
    # For generator starts, kwslot semantics come from api/registration.
    fixed_slots = list(range(nparams))
    if kwslot is not None and kwslot >= 0:
        # **kwargs slot is filled specially.
        pass

    # First assign positionals left-to-right to slots, but do not assign into
    # a **kwargs-only slot when it represents packed kwargs dict? kwslot in
    # _func_kwargs_slot is the C signature slot index of MojoDict* for **kwargs.
    # A positional arg should not go there unless callee expects it (rare). We
    # follow normal rule: fill slots in order up to kwslot/nparams.
    #
    # A callee that ALSO declares a real `*args` pack owns a slot of its own,
    # and every positional argument from that slot on is an ELEMENT of the
    # pack, never the pack's own value. Without this the `*x` spread's
    # already-packable list was bound to the first parameter after the fixed
    # prefix (`configure("g", *[9, 8], **{"x": 1})` put the two-element list
    # in `retries`, params/30). The pack is the one place a starred argument
    # belongs; positional pairs after it are appended into the same list, and
    # a lone list pair that IS the star passes through (it already has the
    # right shape, and re-wrapping it would box the pointer as one element).
    _var_slot = None
    if kwslot is not None and kwslot >= 0:
        _var_slot = gen._func_vararg_slot.get(fname_raw)
        if _var_slot is None:
            _var_slot = gen._func_vararg_slot.get(fname)
        if _var_slot is None and gen._func_kwargs_has_vararg.get(
                fname_raw, gen._func_kwargs_has_vararg.get(fname, False)):
            _var_slot = kwslot - 1
    for _i in range(nparams):
        if pos_i >= len(pos_pairs):
            break
        if kwslot is not None and _i == kwslot and kwslot >= 0:
            # if kwslot is also where positional filling would go, still fill? no,
            # **kwargs slot isn't a positional param. skip it.
            continue
        if _var_slot is not None and _i == _var_slot:
            _rest = pos_pairs[pos_i:]
            _rest_nodes = pos_nodes[pos_i:] if len(pos_nodes) == len(pos_pairs) else []
            _starred = (len(_rest_nodes) == 1
                        and isinstance(_rest_nodes[0], gimple_ctypes.UnaryOp)
                        and _rest_nodes[0].op == '*'
                        and gimple_ctypes.TypeLattice.is_list(_as_str(_rest[0][0])))
            if _starred:
                _pl = _rest[0][1]
            else:
                _pl = gen._rt_call('MojoList *', 'mojo_list_new', [])
                _pl_kinds = []
                for _pp in _rest:
                    _pt = _as_str(_pp[0])
                    _pv = _as_str(_pp[1])
                    _pl_kinds.append(_append_vararg_element(gen, _pl, _pt, _pv))
                if _pl_kinds:
                    _pack_vararg_kinds(gen, _pl, ''.join(_pl_kinds))
            _mark_varargs_pack(gen, _pl)
            bound[_var_slot] = ('MojoList *', _pl)
            pos_i = len(pos_pairs)
            continue
        bound[_i] = pos_pairs[pos_i]
        pos_i += 1
    # If there are leftover positionals and kwslot wasn't consumed in order,
    # try to place remaining before/after carefully.
    # (simple cases are enough for this bug; complex cases refuse below)
    if pos_i < len(pos_pairs):
        # left over positionals - could be going to *args/vararg or error; refuse
        # for spread-binding path to be safe.
        raise RuntimeError(
            f"cannot compile module: call to {fname_raw!r} with **dict "
            f"spread has positional arguments that cannot be bound safely")

    # Apply explicit keywords to named slots.
    for _k, _v in list(kw_pairs.items()):
        if _k in param_names:
            _idx = param_names.index(_k)
            if bound[_idx] is not None:
                raise RuntimeError(
                    f"cannot compile module: multiple values for argument "
                    f"{_k!r} in call to {fname_raw!r}")
            bound[_idx] = _v
            del kw_pairs[_k]
        else:
            # extra explicit kwarg: only ok if callee has **kwargs slot
            if kwslot is None or kwslot < 0:
                raise RuntimeError(
                    f"cannot compile module: unexpected keyword argument {_k!r} "
                    f"in call to {fname_raw!r} with **dict spread")

    # Prepare spread dict (copy so pops don't mutate original in unexpected ways).
    _spr_t, _spr_v = gen.lower_expr(spread_args[0])
    if not gimple_ctypes.TypeLattice.is_dict(_spr_t):
        _spr_v = gen._cast('MojoDict *', _spr_v)
    _dvar = gen._rt_call('MojoDict *', 'mojo_dict_copy', [f"{_spr_v}"])

    # Fill remaining slots by name from spread dict or defaults.
    # For kwslot, build a kwargs dict: start with copy? easier to merge remaining
    # explicit extras (none expected now except if kwslot exists) and any unconsumed
    # spread keys that don't map to fixed params - but we must consume fixed params
    # by name. So for each fixed param slot != kwslot, if unbound, try pop from _dvar.
    # Remaining keys in _dvar plus explicit extra kw_pairs go to kwslot if present.
    for _i, _name in enumerate(param_names):
        if kwslot is not None and _i == kwslot and kwslot >= 0:
            continue
        if bound[_i] is not None:
            continue
        _name_s = _as_str(_name)
        _pct = expected_params[_i] if _i < len(expected_params) else 'int64_t'
        _dflt_expr = dflt_by_name.get(_name_s)
        # Compute default value expression/pair.
        if _dflt_expr is not None:
            _dv_pair = gen._default_expr_to_pair(_dflt_expr, param_ctype=_pct)
        else:
            # No static default known: for spread binding this is unsafe to guess 0
            # except maybe not possible; but we can try to produce typed null/0.
            _dv_pair = _null_default_pair(_pct)
        # Runtime lookup in spread dict by parameter name.
        # Support int64_t and char* directly; other pointer/scalar types best-effort.
        _key = f'"{_name_s}"'
        _has = gen._call_expr('int', 'mojo_dict_contains', [('MojoDict *', _dvar), ('char *', _key)])
        if gimple_ctypes.TypeLattice.is_cstr(_pct):
            _dct = _dv_pair[0]
            _dcv = _dv_pair[1]
            if not gimple_ctypes.TypeLattice.is_cstr(_dct):
                _dcv = gen._cast('char *', _dcv) if gimple_ctypes.TypeLattice.ends_in_star(_dct) else gen._cast('char *', _dcv)
            _val = gen._call_expr('char *', 'mojo_dict_pop_str',
                                  [('MojoDict *', _dvar), ('char *', _key), ('char *', _dcv)])
            bound[_i] = ('char *', _val)
        elif gimple_ctypes.TypeLattice.is_double(_pct):
            # no pop_double helper known; refuse unsupported for now.
            raise RuntimeError(
                f"cannot compile module: **dict spread for double parameter "
                f"{_name_s!r} in call to {fname_raw!r} is not yet supported")
        else:
            # Treat as int64_t-like scalar/pointer word.
            _dct = _dv_pair[0]
            _dcv = _dv_pair[1]
            if not gimple_ctypes.TypeLattice.is_word(_dct):
                _dcv = gen._cast('int64_t', _dcv)
            _val = gen._call_expr('int64_t', 'mojo_dict_pop_int',
                                  [('MojoDict *', _dvar), ('char *', _key), ('int64_t', _dcv)])
            # Cast back to expected param type if needed.
            if not gimple_ctypes.TypeLattice.is_word(_pct):
                _val = gen._cast(_pct, _val)
                bound[_i] = (_pct, _val)
            else:
                bound[_i] = ('int64_t', _val)

    # Fill **kwargs slot if present: merge remaining spread keys with explicit extra kwargs.
    if kwslot is not None and kwslot >= 0:
        # start with remaining spread dict _dvar (it still has unconsumed keys)
        _kwdict = gen._rt_call('MojoDict *', 'mojo_dict_copy', [f"{_dvar}"])
        # merge explicit extra kwargs (kw_pairs now only has extras)
        for _k, (_vt, _vv) in kw_pairs.items():
            # best-effort set by type
            if gimple_ctypes.TypeLattice.is_cstr(_vt):
                gen._rt_void('mojo_dict_set_str', [('MojoDict *', _kwdict), ('char *', f'"{_k}"'), ('char *', _vv)])
            elif gimple_ctypes.TypeLattice.is_double(_vt):
                gen._rt_void('mojo_dict_set_double', [('MojoDict *', _kwdict), ('char *', f'"{_k}"'), ('double', _vv)])
            else:
                _wv = _vv if gimple_ctypes.TypeLattice.is_word(_vt) else gen._cast('int64_t', _vv)
                gen._rt_void('mojo_dict_set_int', [('MojoDict *', _kwdict), ('char *', f'"{_k}"'), ('int64_t', _wv)])
        bound[kwslot] = ('MojoDict *', _kwdict)
        kw_pairs = {}
    else:
        # No **kwargs slot: remaining spread keys / extra kwargs would be TypeError
        # in Python. We can't easily detect unconsumed keys at compile time except
        # by runtime check, but for correctness prefer to at least not miscompile;
        # a conservative refusal would be safer, yet common case has all keys consumed.
        # We'll leave _dvar possibly non-empty; ignore extras for now? Better refuse? 
        # To avoid breaking, we only refuse if there were explicit extra kwargs (done above).
        pass

    # Any still-unbound slots: use default/null.
    for _i in range(nparams):
        if bound[_i] is None:
            if kwslot is not None and _i == kwslot and kwslot >= 0:
                bound[_i] = ('MojoDict *', gen._rt_call('MojoDict *', 'mojo_dict_new', []))
            else:
                _pct = expected_params[_i]
                _name_s = _as_str(param_names[_i]) if _i < len(param_names) else ''
                _dflt_expr = dflt_by_name.get(_name_s)
                if _dflt_expr is not None:
                    bound[_i] = gen._default_expr_to_pair(_dflt_expr, param_ctype=_pct)
                else:
                    bound[_i] = _null_default_pair(_pct)
    return bound


def _emit_generator_start_call(gen, node: gimple_ctypes.CallExpr, api: dict,
                               fname_raw: str) -> str:
    """Shared lowering for every bare-call CONSTRUCTION of a compiled
    free-function generator (`counter(3)` on a local definition, or
    `walk_a("x")` where walk_a is an aliased import of another module's
    compiled generator): lowers each argument with the ordinary
    lower_expr-per-arg path, pads missing trailing params from keyword
    arguments / real defaults (see _lower_named_call's identical padding
    for ordinary functions), emits `<base>_start(args...)`, and records
    the result temp -> api in _generator_var_api so every later consumer
    of the handle (a `for` loop, next(), list()) recovers the right
    resume/value/destroy API. Consolidates what used to be two verbatim
    copies of this block (local-definition vs imported-binding branches
    of _lower_call) so the padding/kwslot/registration logic can't drift.
    """
    _record_generator_value_kind(api)
    _gen_kwargs = getattr(node, 'kwargs', []) or []
    _gen_expected = gen.func_param_types.get(f"{api['base']}_start", [])
    _gen_is_cpp = not _as_str(api['base']).startswith('__mgco_')
    _gen_kwslot = gen._func_kwargs_slot.get(
        fname_raw, gen._func_kwargs_slot.get(f"{api['base']}_start", -1))
    if api.get('kwargs_slot') is not None:
        _gen_kwslot = api['kwargs_slot']
    _gen_star = _generator_star_slot(api, node)
    _gen_nfixed = _gen_star if _gen_star is not None else len(_gen_expected)
    _gen_dflts = (gen._func_param_defaults.get(f"{api['base']}_start")
                  or api.get('defaults') or [])
    _gen_pnames = list(api.get('param_names')
                       or gen._func_param_names.get(fname_raw) or [])

    # A call-site `**dict` spread is not a positional argument: bind by
    # parameter name with runtime lookups. A positional guess is never correct.
    # (call-site **dict spread miscompile)
    _spread_pairs = _try_lower_call_with_dict_spreads(
        gen, node, f"{api['base']}_start", fname_raw,
        _gen_expected, _gen_dflts, _gen_pnames,
        kwslot=_gen_kwslot, for_generator_start=True)
    if _spread_pairs is not None:
        arg_pairs = _spread_pairs
        if _gen_star is not None:
            arg_pairs = _pack_generator_star_args(gen, arg_pairs, _gen_star)
        ginf._tag_mixed_list_call_args(gen, fname_raw, arg_pairs)
        return _finish_generator_start(gen, api, arg_pairs)

    # Argument lowering reuses the exact same gen.lower_expr(a)-per-
    # arg + _call_expr/_emit_call path every ordinary function call
    # in this file uses — func_param_types[f"{base}_start"] (registered in
    # gen_module's generator pre-pass, or setdefault'd from the api entry's
    # own 'params' for a cross-module binding at its import site) is what
    # lets _emit_call's existing coercion logic (int literal -> int64_t,
    # etc.) apply here with no separate/duplicated coercion code.
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    # Pad missing trailing params with keyword args / real defaults,
    # mirroring _lower_named_call's identical padding for ordinary
    # functions (see its own comment on `greet()` vs `def greet(name
    # = "world")`). Without this, a generator call omitting any
    # keyword-or-defaulted param (e.g. `tokenize(src, filename=
    # filename)`, real code in Tools/cases_generator/lexer.py) only
    # ever passed the bare positional args straight through — the
    # keyword argument was silently DROPPED entirely and no default
    # value filled the gap either, producing a hard "too few
    # arguments to function '<base>_start'" compile error since
    # `<base>_start`'s real C signature has one slot per Python
    # parameter, unconditionally.
    if _gen_expected and len(arg_pairs) < _gen_nfixed:
        _gen_kwarg_dict = {kn: gen.lower_expr(ke) for kn, ke in _gen_kwargs}
        _gen_kwarg_values = list(_gen_kwarg_dict.values())
        while len(arg_pairs) < _gen_nfixed:
            _pos = len(arg_pairs)
            if _gen_kwslot >= 0 and _pos == _gen_kwslot:
                arg_pairs.append(('MojoDict *', gen._pack_kwargs_dict(_gen_kwarg_dict)))
                _gen_kwarg_values = []
                continue
            # A keyword argument binds to the slot of its own NAME, not to the
            # next free slot in sequence.
            if (_gen_kwarg_dict and len(_gen_pnames) == len(_gen_expected)
                    and _pos < len(_gen_pnames)
                    and _gen_pnames[_pos] in _gen_kwarg_dict):
                _kv = _gen_kwarg_dict[_gen_pnames[_pos]]
                arg_pairs.append(_kv)
                if _kv in _gen_kwarg_values:
                    _gen_kwarg_values.remove(_kv)
                continue
            if _gen_kwarg_values and not (_gen_kwarg_dict and len(_gen_pnames) == len(_gen_expected)):
                arg_pairs.append(_gen_kwarg_values.pop(0))
                continue
            _dv = gimple_exprtypes._trailing_default_at(
                _gen_dflts, _gen_nfixed, _pos)
            if _dv is not None:
                if _gen_is_cpp and isinstance(_dv, (gimple_ctypes.IdentExpr, gimple_ctypes.MemberExpr)) \
                        and not (isinstance(_dv, gimple_ctypes.IdentExpr)
                                 and _dv.name in ('None', 'True', 'False')):
                    _gsv = _callable_value_symbol(
                        gen, gimple_ctypes.IdentExpr(fname_raw, node.line, node.col))
                    if _gsv is not None:
                        _gw = gen._call_expr('int64_t', 'mojo_gen_default_word',
                                             [('void *', _gsv[1]), ('int64_t', str(_pos))])
                        arg_pairs.append(('int64_t', _gw))
                        continue
                _pct = _gen_expected[_pos] if _pos < len(_gen_expected) else None
                arg_pairs.append(gen._default_expr_to_pair(_dv, param_ctype=_pct))
            else:
                _gsv0 = (_callable_value_symbol(
                    gen, gimple_ctypes.IdentExpr(fname_raw, node.line, node.col))
                    if _gen_is_cpp else None)
                if _gsv0 is not None:
                    _gw0 = gen._call_expr('int64_t', 'mojo_gen_default_word',
                                          [('void *', _gsv0[1]), ('int64_t', str(_pos))])
                    arg_pairs.append(('int64_t', _gw0))
                else:
                    _pct0 = _gen_expected[_pos] if _pos < len(_gen_expected) else None
                    arg_pairs.append(_null_default_pair(_pct0))
    else:
        for _, _ke in _gen_kwargs:
            gen.lower_expr(_ke)
    if _gen_star is not None:
        arg_pairs = _pack_generator_star_args(gen, arg_pairs, _gen_star)
    ginf._tag_mixed_list_call_args(gen, fname_raw, arg_pairs)
    return _finish_generator_start(gen, api, arg_pairs)


def _record_generator_value_kind(api: dict) -> None:
    """Record the container kind a generator's value slot carries, on the
    api entry every consumer of the handle reads (`boxed_container`)."""
    if api.get('value_ctype') and gimple_ctypes.TypeLattice.ends_in_star(api['value_ctype']):
        # Container pointer type (MojoList *, MojoDict *, MojoSet *, etc.)
        api['boxed_container'] = api['value_ctype'][:-2]
    else:
        api['boxed_container'] = None


def _finish_generator_start(gen, api: dict, arg_pairs: list) -> str:
    """Emit `<base>_start(arg_pairs...)` and bind its handle to `api`, so
    every later consumer of the handle recovers the right resume/value/
    destroy API. Shared by the free-function and the captured-nested
    construction paths."""
    t = gen._call_expr('MojoGenerator *', f"{api['base']}_start", arg_pairs)
    gen._generator_var_api[t] = api
    # Register the live handle against its start symbol's runtime signature
    # (`mojo_gen_sig_register` registered it at unit init), so consumers that
    # lose static _generator_var_api tracking — e.g. a handle stored in a
    # container and later used as a @contextlib.contextmanager — can still
    # discover the resume/value/destroy API at runtime.
    _base = api.get('base')
    # Only a C++-path generator registers a runtime signature; a stack-switch
    # (`__mgco_`) one has none, so noting its handle would be a no-op call.
    if _base and not _as_str(_base).startswith('__mgco_'):
        _start_sym = f"{_base}_start"
        # -fgimple cannot parse `(void *)&sym` (nor a cast applied to a bare
        # function name): its grammar has no expression form for a function
        # address. `&sym` alone IS accepted, and assigning it to the
        # `void *` temp performs the same conversion the cast asked for, so
        # materialise the address with no cast text.
        _start_ptr = gen._new_val('void *', f"&{_start_sym}")
        # Keep the handle in MojoGenerator* form; mojo_gen_note returns the
        # same handle word and records it in the runtime handle table.
        _h = gen._new_temp('int64_t')
        gen._safe_coerce_emit('MojoGenerator *', 'int64_t', t, _h)
        _noted = gen._call_expr('int64_t', 'mojo_gen_note',
                                [('int64_t', _h), ('void *', _start_ptr)])
        _coerced = gen._new_temp('MojoGenerator *')
        gen._safe_coerce_emit('int64_t', 'MojoGenerator *', _noted, _coerced)
        t = _coerced
        gen._generator_var_api[t] = api
    # Fresh construction: the returned temp is this handle's only named
    # reference until it is bound to a variable or a module global, which
    # re-marks the BOUND name False on the way (emit_stmts.py). A consumer
    # that drains the temp directly must destroy it afterwards (see the
    # _generator_value_owned docstring in GimpleGen.__init__).
    gen._generator_value_owned[t] = True
    return t


def _nested_generator_start_arg_pairs(gen, node: gimple_ctypes.CallExpr,
                                      api: dict) -> list:
    """User positional argument pairs followed by captured enclosing values,
    the assembly shared by every backend that constructs a nested generator
    (GIMPLE here, and the C++ coroutine delegate). Only the plain positional
    form is threaded; a keyword or defaulted argument is refused rather than
    silently mis-slotted into a capture's position."""
    user_n = len(api['params']) - len(api['captures'])
    if getattr(node, 'kwargs', None) or len(node.args) != user_n:
        raise RuntimeError(
            "cannot compile module: call to nested generator "
            f"{api.get('nested_name', '<nested>')!r} with keyword or defaulted "
            "arguments is not supported (only the plain positional form is "
            "threaded, together with its enclosing-scope captures)")
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    arg_pairs += [gen.lower_expr(gimple_ctypes.IdentExpr(_cn))
                  for _cn, _ in api['captures']]
    return arg_pairs


def _emit_nested_generator_start_call(gen, node: gimple_ctypes.CallExpr,
                                      api: dict) -> str:
    """Construction of a nested generator that reads enclosing names
    (`_compile_nested_generator_closures`): the user's positional arguments
    first, then the captured enclosing values read HERE, at the call site,
    as ordinary identifiers in scope -- the same construct convention
    `_lower_async_closure_construct` uses for a nested async closure. Only
    the plain positional form is threaded; a keyword or defaulted argument
    is refused rather than silently mis-slotted into a capture's position."""
    arg_pairs = _nested_generator_start_arg_pairs(gen, node, api)
    _record_generator_value_kind(api)
    return _finish_generator_start(gen, api, arg_pairs)


def _tagged_word_value(gen, node) -> str:
    """Lower `node` as a TAGGED word, the int64_t form a `mojo_repr_boxed`
    consumer renders by kind: None -> `mojo_box_none`, a float / bool -> its
    box, and anything else by its int64_t value (an int as itself, a string
    as its pointer). Used for a `next(it, default)` default on a tagged
    generator, whose result is read through the same word."""
    if (isinstance(node, gimple_ctypes.NoneLiteral)
            or (isinstance(node, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(node.name))):
        return gen._call_expr('int64_t', 'mojo_box_none', [])
    dt, dv = gen.lower_expr(node)
    if gimple_ctypes.TypeLattice.is_double(dt):
        return gen._call_expr('int64_t', 'mojo_box_from_double', [('double', dv)])
    if (gimple_ctypes.TypeLattice.is_bool(dt) or gimple_ctypes.TypeLattice.is_cpp_bool(dt)):
        return gen._call_expr('int64_t', 'mojo_box_from_bool', [('int64_t', dv)])
    w = gen._new_temp('int64_t')
    gen._safe_coerce_emit(dt, 'int64_t', dv, w)
    return w


def _stop_value_attach(gen, av, base) -> None:
    """Right after the exhaustion `mojo_exc_type_set(StopIteration)`: hand the finished generator's
    `return` value to the exception (`ex.value`). Only a stack-switch generator (`__mgco_`) has the
    runtime handle that holds it; a C++20-coroutine generator keeps the old (None) answer."""
    if _as_str(base).startswith('__mgco_'):
        gen._void_call('__mojo_gen_stop_value', [('int64_t', gen._to_int64('MojoGenerator *', av))])


def _lower_generator_next(gen, av: str, api: dict) -> tuple[str, str]:
    # An async GENERATOR's yield channel carries a wait-descriptor
    # (is_wd=1) for every parking `await` as well as a real value (is_wd=0)
    # for every `yield` -- see mojo_coro.h. Every caller of `next()` here
    # is ordinary C with no channel of its own to forward a descriptor
    # into, so a descriptor that reached one would be returned as the
    # value: real, silent, garbage. Measured: a generator awaiting
    # `asyncio.sleep(0)` and then yielding 10 printed a heap ADDRESS for
    # `next(g)`, exit 0, no diagnostic. `no_wd_forward` on the api is
    # coro.py's `_compute_no_wd_forward` fixed point over the module's
    # async functions; drive the clean ones, refuse the rest. The same
    # guard on the `async for` driver is in gimple_gen_loops.py's
    # `_gen_for_iter` -- two consumers of the same channel, so the question
    # is asked twice, and each refusal says which one it is.
    if api.get('is_async_gen') and not api.get('no_wd_forward'):
        raise RuntimeError(
            "cannot compile module: `next()` on async generator "
            f"{api.get('base') or av!r} — that generator's body can "
            "suspend (it has an `await` that may park), so its yield "
            "channel carries a wait-descriptor that an ordinary function "
            "has no channel of its own to forward; `next()` can only drive "
            "a generator whose every yield is a real value")
    base, vct = api['base'], api['value_ctype']
    resumed = gen._rt_call('_Bool', f"{base}_resume", [av])
    bb_ok = gen._new_bb(); bb_exhausted = gen._new_bb(); bb_merge = gen._new_bb()
    bb_stopiter = gen._new_bb()
    gen._cond_goto(resumed, bb_ok, bb_exhausted)
    gen._emit_label(bb_exhausted)
    gen._emit_generator_pending_exc_check(av, base, False, bb_stopiter)
    gen._emit_label(bb_stopiter)
    gen._rt_void('mojo_exc_type_set', [f"{gen._exc_type_id('StopIteration')}"])
    _stop_value_attach(gen, av, base)
    gen._rt_void('mojo_raise', [])
    gen._goto(bb_merge)
    gen._emit_label(bb_ok)
    result = gen._rt_call(vct, f"{base}_value", [av])
    if api.get('boxed_container'):
        gen._word_mark_boxed_container(result)
    if api.get('mixed_slots') and gimple_ctypes.TypeLattice.is_word(vct):
        gen._word_mark_boxed(result)       # a tagged word: rendered by kind
        gen._word_mark_tagged(result)
    gen._goto(bb_merge)
    gen._emit_label(bb_merge)
    return vct, result


def _gen_slot_box(gen, st: str, sv: str, vct: str) -> str:
    """Box a value into a generator's int64_t value/argument slot.

    The slot carries integers and pointers directly; a `double`-valued
    generator bit-casts (its `<base>_value`/`__mojo_gen_arg_d` counterparts
    memcpy the bits back out, exactly as the start-call site does for a
    double PARAMETER — see gimple_gen_coro's arg_fwd)."""
    if gimple_ctypes.TypeLattice.is_double(vct) and (gimple_ctypes.TypeLattice.is_double(st) or gimple_ctypes.TypeLattice.is_c_float(st)):
        box = gen._new_temp('int64_t')
        raw = gen._new_val('double', sv)
        gen._rt_void('__builtin_memcpy', [f"&{box}", f"&{raw}", '8'])
        return box
    return gen._to_int64(st, sv)


def _lower_generator_send(gen, node: gimple_ctypes.CallExpr, av: str, api: dict) -> tuple[str, str]:
    """`g.send(v)` — resume the generator, handing it `v` as the value of
    the `yield` expression it is suspended on. Real Python's semantics,
    including the StopIteration on exhaustion (the generator protocol's
    uniform "ran out of values" signal, not a silent end).

    Two resume entries carry the sent word, one per backend:
    - the default stack-switch path: `__mojo_gen_resume(gen, send)`, the
      runtime entry the `<base>_resume(g)` trampoline also funnels into (it
      sends the shared None box, which is why this calls the runtime directly);
    - the C++20 path (`_mojogen_` base): `{base}_send(g, send)`, the unit's
      own entry, which stores the word where the suspended `x = yield` reads
      it (cpp_async.py's generator promise). `{base}_resume` is the same
      resume with the None box."""
    is_cpp = _as_str(api.get('base', '')).startswith('_mojogen_')
    if is_cpp and api.get('is_async_gen'):
        # An async generator's yield channel carries wait-descriptors as well
        # as values (see _lower_generator_next), so a sent word has no
        # consumer-side protocol to ride on yet on the cpp path.
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            "`.send()` on a C++20-coroutine async generator is not supported: "
            "its yield channel carries wait-descriptors, so the sent word has "
            "no protocol on that path (MOJO_CORO=cpp)")
    vct = api['value_ctype']
    if len(node.args) == 1:
        arg = node.args[0]
        if (gimple_ctypes.TypeLattice.is_word(vct)
                and (isinstance(arg, gimple_ctypes.NoneLiteral)
                     or (isinstance(arg, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(arg.name)))):
            # `g.send(None)` on an int-valued generator ('i' or 'w', both
            # int64_t): the same None box a plain resume sends (coro.py's
            # trampoline), not the raw 0 that `x = yield` reads as zero.
            send = gen._call_expr('int64_t', 'mojo_box_none', [])
        else:
            st, sv = gen.lower_expr(arg)
            send = _gen_slot_box(gen, st, sv, vct)
    else:
        send = '0'
    if is_cpp:
        resumed = gen._rt_call('_Bool', f"{api['base']}_send", [av, f"{send}"])
    else:
        handle = gen._to_int64('MojoGenerator *', av)
        resumed = gen._rt_call('_Bool', '__mojo_gen_resume', [handle, f"{send}"])
    bb_ok = gen._new_bb(); bb_exhausted = gen._new_bb(); bb_merge = gen._new_bb()
    bb_stopiter = gen._new_bb()
    gen._cond_goto(resumed, bb_ok, bb_exhausted)
    gen._emit_label(bb_exhausted)
    gen._emit_generator_pending_exc_check(av, api['base'], False, bb_stopiter)
    gen._emit_label(bb_stopiter)
    gen._rt_void('mojo_exc_type_set', [f"{gen._exc_type_id('StopIteration')}"])
    _stop_value_attach(gen, av, api['base'])
    gen._rt_void('mojo_raise', [])
    gen._goto(bb_merge)
    gen._emit_label(bb_ok)
    result = gen._rt_call(vct, f"{api['base']}_value", [av])
    gen._goto(bb_merge)
    gen._emit_label(bb_merge)
    return vct, result


def _lower_generator_throw(gen, node: gimple_ctypes.CallExpr, av: str, api: dict) -> tuple[str, str]:
    """`g.throw(Exc[, exc[, tb]])` — raise `Exc` inside the generator at its
    suspend point, exactly as if its body had raised it there. If the body
    catches it and yields again, that value is returned; if the exception
    propagates out of the generator or the generator ends, it is re-raised
    on the CALLER's frame through the same pending-exception mechanism
    `next()` uses, so an `except ValueError:` around the `.throw()` call
    matches exactly as it would in real Python.

    The exception is identified by the same CRC tag scheme
    `_exc_type_id`/`mojo_exc_type_set` use for every other raise/except in
    this backend. `g.throw(ValueError)` with no instance is treated as
    `ValueError()` — real Python's own normalization."""
    if not node.args:
        return _lower_generator_next(gen, av, api)
    exc_node = node.args[0]
    exc_name = None
    if isinstance(exc_node, gimple_ctypes.IdentExpr):
        exc_name = exc_node.name
    elif isinstance(exc_node, gimple_ctypes.CallExpr) and \
            isinstance(exc_node.func, gimple_ctypes.IdentExpr):
        exc_name = exc_node.func.name
    if exc_name is None or exc_name not in gen._KNOWN_EXCEPTION_NAMES:
        raise RuntimeError(
            f"generator .throw(): expected an exception class name "
            f"(e.g. g.throw(ValueError)), got {type(exc_node).__name__}")
    handle = gen._to_int64('MojoGenerator *', av)
    # `g.throw(ValueError("boom"))`: the message rides in the same exc_msg
    # slot a `raise ValueError("boom")` uses, so an `except ValueError as
    # e:` body reads the same text.
    msg = '0'
    if isinstance(exc_node, gimple_ctypes.CallExpr) and exc_node.args:
        mt, mv = gen.lower_expr(exc_node.args[0])
        msg = gen._to_int64(mt, mv)
    vct = api['value_ctype']
    thrown = gen._rt_call('_Bool', '__mojo_gen_throw', [handle, f"{gen._exc_type_id(exc_name)}", msg, '0'])
    bb_ok = gen._new_bb(); bb_exhausted = gen._new_bb(); bb_merge = gen._new_bb()
    bb_stopiter = gen._new_bb()
    gen._cond_goto(thrown, bb_ok, bb_exhausted)
    gen._emit_label(bb_exhausted)
    # The body propagated something (or ended): re-raise it HERE, on the
    # consumer's own frame, exactly as _lower_generator_next does. The
    # runtime call itself does not longjmp — the injected exception is
    # caught by the body's own trampoline and handed back as the pending
    # flag, which is what makes the caller's `except` see it.
    gen._emit_generator_pending_exc_check(av, api['base'], False, bb_stopiter)
    gen._emit_label(bb_stopiter)
    gen._rt_void('mojo_exc_type_set', [f"{gen._exc_type_id('StopIteration')}"])
    _stop_value_attach(gen, av, api['base'])
    gen._rt_void('mojo_raise', [])
    gen._goto(bb_merge)
    gen._emit_label(bb_ok)
    result = gen._rt_call(vct, f"{api['base']}_value", [av])
    gen._goto(bb_merge)
    gen._emit_label(bb_merge)
    return vct, result


def _lower_generator_close(gen, node, av: str, api: dict):
    """`g.close()` — throw GeneratorExit into the generator so a
    `try`/`finally` in its body still runs its cleanup, then mark it
    finished. Real Python makes this a no-op on an already-exhausted
    generator, and raises RuntimeError if the body yields again instead of
    exiting (which is what `__mojo_gen_close`'s return value reports).
    Consuming a generator does not free it, so this deliberately does not
    destroy the handle either."""
    if _as_str(api.get('base', '')).startswith('_mojogen_'):
        # a C++20-coroutine generator: `close()` destroys the frame (its
        # destructors run as it unwinds) -- there is no stack-switch runtime
        # (`__mojo_gen_close`) in a module whose generators are all C++20.
        gen._void_call(f"{api['base']}_destroy", [('MojoGenerator *', av)])
        return 'void', None
    handle = gen._to_int64('MojoGenerator *', av)
    # `__mojo_gen_close` returns int64_t: assigning that call straight into a
    # `_Bool` temp is a hard `-fgimple` "invalid conversion in gimple call", so
    # compare the word against zero (same-type operands, `_Bool` target).
    closed_word = gen._rt_call('int64_t', '__mojo_gen_close', [handle, f"{gen._exc_type_id('GeneratorExit')}"])
    zero_word = gen._new_val('int64_t', '0')
    ignored = gen._cmp(closed_word, '!=', zero_word)
    bb_ok = gen._new_bb(); bb_ignored = gen._new_bb()
    gen._cond_goto(ignored, bb_ignored, bb_ok)
    gen._emit_label(bb_ignored)
    # Real Python: "RuntimeError: generator ignored GeneratorExit" when a
    # close()d generator yields again instead of unwinding.
    gen._rt_void('mojo_exc_type_set', [f"{gen._exc_type_id('RuntimeError')}"])
    gen._rt_void('mojo_raise', [])
    gen._emit_label(bb_ok)
    return 'void', None


def _lower_pointer_ctor(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """BUG-2026-027: `UnsafePointer[T](x)` / `OwnedPointer[T](x)` /
    `ArcPointer[T](x)` / `Pointer[T](x)` — the generic pointer-wrapper
    constructor call. This codegen has no separate boxed representation for
    these types: `_mojo_type`/`_resolve_type` already erase `UnsafePointer[T]`
    straight to `T *` for any variable/parameter annotated with it, and
    `.data` on such a value is identity (see the `.data` fix in
    `gimple_gen_exprs.py`'s `_lower_MemberExpr`, which assumes the same
    thing). So constructing one is just producing a `T *` value from
    whatever the argument is — before this fix, `CallExpr(func=
    SubscriptExpr(...))` for this shape fell all the way through
    `_lower_call` to its final "indirect call via SubscriptExpr" catch-all,
    silently dropping the argument and always yielding NULL.
    """
    idx = node.func.index
    elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
    elem_ann = gen._type_expr_to_ann(elems[0]) if elems else None
    # Reconstruct the full "UnsafePointer[T]"-shaped annotation string and
    # hand it to `_resolve_type`, which already special-cases a struct
    # element type to a SINGLE `T *` (struct locals/globals/params are
    # themselves always `T *` — see BUG-2026-030 — so "a pointer to a
    # struct" is just `T *`, not `T **`). Recomputing that logic here (e.g.
    # naively appending " *" to `_resolve_type(elem_ann)`, which for a
    # struct elem_ann already returns `T *` on its own) would double the
    # pointer depth and mistype every `UnsafePointer[SomeStruct]` local as
    # `T **`.
    base = node.func.obj.name
    ptr_ctype = gen._resolve_type(f"{base}[{elem_ann}]") if elem_ann else 'int64_t *'
    if not node.args:
        # The `to=` keyword form (`Pointer[T](to=x)`) points AT the
        # argument's storage; delegate to the one lowering that knows how
        # (the same one the unbracketed `Pointer(to=x)` spelling uses).
        # Before this, the bracket spelling dropped every keyword and
        # returned a NULL pointer: std's `Span.as_ref` is exactly
        # `Self._PointerType(to=self._data[unsafe_offset=0])`, so every
        # span's `as_ref` was NULL and std.builtin.sort read and wrote
        # nothing.
        if (getattr(node, 'kwargs', None) or []):
            _kw_r = _lc_pointer_ctor_to_kwarg(gen, node)
            if _kw_r is not None:
                return _kw_r
        # UnsafePointer[T]() — no-arg form: a null pointer.
        return ptr_ctype, gen._new_val(ptr_ctype, f"({ptr_ctype})0")
    at, av = gen.lower_expr(node.args[0])
    if at == ptr_ctype:
        return ptr_ctype, av
    if gimple_ctypes.TypeLattice.ends_in_star(at):
        # Pointer-to-pointer reinterpret (e.g. wrapping another
        # UnsafePointer's raw value, or a `.unsafe_ptr()` result of a
        # different element type) — straight cast.
        return ptr_ctype, gen._cast(ptr_ctype, av)
    # Integer address -> pointer. GIMPLE rejects a direct int64_t->T* cast
    # in one statement ("invalid conversion"); go through void* in two
    # single-cast statements, the same pattern `_strided_data_ptr` uses.
    av64 = av if gimple_ctypes.TypeLattice.is_word(at) else gen._cast('int64_t', av)
    vp = gen._cast('void *', f"{av64}")
    return ptr_ctype, gen._cast(ptr_ctype, vp)


def _lower_immpointer_ctor(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`ImmPointer[T](to=x)` — the `to:` constructor, whose real-fire
    signature is `ref to: Self.T` (std/memory/pointer.mojo: `lit.ref.
    to_pointer`): the result is a pointer to x's OWN storage. The
    construction sites in the tree are `_PeekableIterator.peek`
    (std/iter/__init__.mojo:821, `to=` kwarg — the ORIGINAL one this
    lowering was built for):

        return ImmPointer[Self.Element](to=self._next.unsafe_value())

    i.e. "a pointer at the wrapper's cached next-element slot", and
    `Python.__init__` (std/python/python.mojo:90, `to=` kwarg, a
    `__GIMPLE`-tagged struct METHOD — the site that forced the
    emission-context split documented below):

        self._impl = ImmPointer[CPython, MutAnyOrigin](to=cpython)

    This codegen cannot take a field's address from an expression
    (`&self->_next` has no generic emitter), so it materializes the
    pointer the way the consumer of such a value reads it, using a
    one-element VIEW LIST whose element 0 is the value — the storage
    shape and the indirection depth depend on the consumer AND on the
    emission context (the strict -fgimple address-of rules); the two
    measured site/consumer pairs and the split are documented below.

    The `to=` argument of `self._field.unsafe_value()` lowers through
    the RECEIVER directly: an Optional is a raw word in this runtime, so
    `unsafe_value()` is identity and the receiver IS the value (its
    storage is exactly what the pointer must refer to).

    Two construction sites exist in the tree, and they are lowered in
    two different EMISSION contexts, so there are two storage shapes
    (chosen on `gen._emitting_plain_func`, set around gen_func's body
    loop — the ONE emission context whose C is never `__GIMPLE`-tagged;
    struct methods and lifted closures ARE tagged unless their body
    used setjmp):

    SAFE-UNTAGGED CONTEXTS (the only places the static shape may
    appear): (1) a top-level function body (`gen._emitting_plain_func` —
    never tagged), and (2) any function whose body has ALREADY emitted
    a setjmp frame (`gen._func_used_setjmp` — the tag rule
    `'' if _func_used_setjmp else '__GIMPLE '` makes it untagged, and a
    later setjmp can only reinforce that). The verified `peek` site is
    case (2): its `next(self._inner)` call lowers a setjmp try-frame
    before the `ImmPointer` construction. `&` of a function-scoped
    `static` is rejected inside a `__GIMPLE`-tagged function (measured,
    2026-10-21: std/python/python.mojo's `Python.__init__`, a tagged
    method, got "expected expression before '&' token" / "non-register
    as LHS of unary operation" on this exact shape; `&local`, `&static`
    and `&global` all fail there — the strict -fgimple dialect takes
    the address of nothing but allocated storage), so the static shape
    is confined to the safe-untagged contexts. Its consumer is
    `_lower_subscript`'s fixed word-fallback (`W = *P`, then
    `mojo_list_get_<elem>((MojoList *)W, 0)`) — hence the two-level
    P → word → view indirection.

    EVERY OTHER CONTEXT (methods, lifted closures, toplevel): a HEAP
    shape — `mojo_list_new()` + `mojo_list_append_int(view, word)` and
    the returned pointer is the VIEW LIST ITSELF (one allocation, no
    `&` anywhere, valid in both tagged and untagged C). Its consumer is
    the measured one: the `self._impl[]` accessor in python.mojo loads
    the field and casts it DIRECTLY to `MojoList *` (no word
    indirection — `mojo_list_get_int((MojoList *)P, 0)`), so P = the
    list is exactly the value the read-back needs. (The word-slot
    contract and this one are mutually exclusive per site; each existing
    site's consumer was measured, and the flag keys on the emission
    context in which each site lowers. A FUTURE site in a method
    context whose consumer is the word-fallback would need the slot
    shape in allocated storage — none exists; document it if one does.)
    One leak per construction (the static shape's stated tradeoff
    inverted): these are constructor sites, not hot loops.
    """
    _to_expr = None
    for _ki in range(len(getattr(node, 'kwargs', None) or [])):
        _kp = (getattr(node, 'kwargs', None) or [])[ _ki]
        if _as_str(_kp[0]) == 'to':
            _to_expr = _kp[1]
            break
    if _to_expr is None:
        if node.args:
            return _lower_pointer_ctor(gen, node)
        # `ImmPointer[T]()` — null pointer, matching _lower_pointer_ctor.
        idx = node.func.index
        elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
        elem_ann = gen._type_expr_to_ann(elems[0]) if elems else None
        ptr_ctype = gen._resolve_type(f"ImmPointer[{elem_ann}]") if elem_ann else 'int64_t *'
        if not gimple_ctypes.TypeLattice.ends_in_star(ptr_ctype):
            ptr_ctype = ptr_ctype + ' *'
        return ptr_ctype, gen._new_val(ptr_ctype, f"({ptr_ctype})0")
    if (isinstance(_to_expr, gimple_ctypes.CallExpr)
            and isinstance(_to_expr.func, gimple_ctypes.MemberExpr)
            and _to_expr.func.member == 'unsafe_value'
            and not _to_expr.args):
        at, av = gen.lower_expr(_to_expr.func.obj)
    else:
        at, av = gen.lower_expr(_to_expr)
    av64 = av if gimple_ctypes.TypeLattice.is_word(at) else gen._cast('int64_t', av)
    # The static word-slot shape is only emitted where the enclosing C
    # function is GUARANTEED untagged: a top-level function (never
    # tagged) or a function whose body has ALREADY emitted a setjmp
    # frame (the tag decision is `'' if gen._func_used_setjmp else
    # '__GIMPLE '` — a later setjmp can only REMOVE the tag, never add
    # it, so the heap shape below stays valid in either world; the
    # reverse — static where a tag will appear — is the measured
    # python.mojo breakage). The verified `peek` site is the second
    # case: its body lowers `next(self._inner)` (a setjmp try-frame)
    # BEFORE the `ImmPointer` construction.
    if (getattr(gen, '_emitting_plain_func', False)
            or getattr(gen, '_func_used_setjmp', False)):
        # The static word-slot shape (measured-clean ONLY in untagged C —
        # see the docstring). A function-scoped `static` provides the
        # stability (a local word would be dead stack when the consumer
        # derefs after return). Single-threaded, and the consumer reads
        # immediately in the same statement, so one shared slot per TU-
        # instantiation is sound.
        if not getattr(gen, '_lk_peek_view_done', False):
            gen._lk_peek_view_done = True
            gen.decls.append('  static int64_t _lk_peekdata;')
            gen.decls.append('  static MojoList _lk_peekview;')
            gen.decls.append('  static int64_t _lk_peekword;')
        build.assign(gen, f'_lk_peekdata', f'{av64}')
        build.assign(gen, f'_lk_peekview.data', f'(int64_t *)&_lk_peekdata')
        build.assign(gen, f'_lk_peekview.len', f'(int64_t)1')
        build.assign(gen, f'_lk_peekview.cap', f'(int64_t)1')
        build.assign(gen, f'_lk_peekword', f'(int64_t)&_lk_peekview')
        t = gen._new_temp('int64_t *')
        build.assign(gen, f'{t}', f'(int64_t *)&_lk_peekword')
        return 'int64_t *', t
    # Heap shape: the returned pointer IS the one-element view list (the
    # measured python.mojo accessor contract — direct `(MojoList *)P`
    # cast, no word indirection). Valid in strict GIMPLE: calls and casts
    # only, no address-of.
    tview = gen._new_temp('MojoList *')
    gen._rt_into(tview, 'mojo_list_new', [])
    gen._rt_void('mojo_list_append_int', [tview, f"{av64}"])
    t = gen._new_temp('int64_t *')
    gen._cast_into(t, 'int64_t *', tview)
    return 'int64_t *', t


def _lower_pointer_alloc(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`UnsafePointer[T].alloc(n)` (also `OwnedPointer`/`ArcPointer`/`Pointer`)
    — the static heap-allocation constructor. `node.func` is a MemberExpr
    (`.alloc`) whose `.obj` is the SubscriptExpr `UnsafePointer[T]`.

    Before this, the `UnsafePointer[T]` receiver was lowered as an ordinary
    subscript (→ `mojo_list_get_int`) and `.alloc(n)` fell through to the
    generic "unknown method on a scalar receiver" stub, which hands the
    receiver value straight back — so the `.alloc()` result was a bogus
    list-get temp. In-function field access through it happened to still
    work in some shapes, but `Int(UnsafePointer[T].alloc(n))` read the
    bogus temp (0) and any round-trip of that handle through `Int()` back
    into a pointer produced a null deref. See
    `CODEGEN_int_of_alloc_struct_pointer_returns_zero`.

    Lowered to a per-element-type `_alloc_n_<T>` helper (plain C, emitted in
    the preamble alongside `_alloc_<T>` / `_mojo_at_<T>`): a `calloc(n,
    sizeof(T))` cast to `T *`, and — for a struct element type — every
    element's leading `__mojo_type_id` header is set, so struct-pointer
    field access (the sibling deref bug's fix, which reads that tag) keeps
    working on `.alloc()`'d memory too.
    """
    sub = node.func.obj  # SubscriptExpr: UnsafePointer[T]
    idx = sub.index
    elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
    elem_ann = gen._type_expr_to_ann(elems[0]) if elems else None
    base = sub.obj.name
    # Same struct-vs-scalar erasure as _lower_pointer_ctor: `_resolve_type`
    # already collapses `UnsafePointer[SomeStruct]` to a single `T *`.
    ptr_ctype = gen._resolve_type(f"{base}[{elem_ann}]") if elem_ann else 'int64_t *'
    if not gimple_ctypes.TypeLattice.ends_in_star(ptr_ctype):
        ptr_ctype = ptr_ctype + ' *'
    elem_ctype = ptr_ctype[:-2].strip()
    # Count argument. Real Mojo's `.alloc(count)` requires it; default to 1
    # for the degenerate no-arg spelling rather than emit invalid C.
    if node.args:
        nt, nv = gen.lower_expr(node.args[0])
        n_val = nv if gimple_ctypes.TypeLattice.is_word(nt) else gen._cast('int64_t', nv)
    else:
        n_val = gen._new_val('int64_t', '(int64_t)1')
    for a in node.args[1:]:
        gen.lower_expr(a)
    gen._ptr_alloc_n_needed.add(elem_ctype)
    t = gen._new_temp(ptr_ctype)
    gen._rt_into(t, f"_alloc_n_{gimple_ctypes._c_id(elem_ctype)}", [f"{n_val}"])
    return ptr_ctype, t


def _layout_single_elem(node):
    """The element type expression `S` of `alloc(Layout[S].single())`, or
    None when `node` is not that call shape."""
    if not (isinstance(node, gimple_ctypes.CallExpr)
            and isinstance(node.func, gimple_ctypes.IdentExpr)
            and node.func.name == 'alloc' and len(node.args) == 1
            and not getattr(node, 'kwargs', None)):
        return None
    lay = node.args[0]
    if not (isinstance(lay, gimple_ctypes.CallExpr) and not lay.args
            and isinstance(lay.func, gimple_ctypes.MemberExpr)
            and lay.func.member == 'single'
            and isinstance(lay.func.obj, gimple_ctypes.SubscriptExpr)
            and isinstance(lay.func.obj.obj, gimple_ctypes.IdentExpr)
            and lay.func.obj.obj.name == 'Layout'):
        return None
    idx = lay.func.obj.index
    elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
    return elems[0] if len(elems) == 1 else None


def _lower_alloc_single_leak(gen, node: gimple_ctypes.CallExpr):
    """`alloc(Layout[S].single()).unsafe_leak()` -- one zeroed `S` on the heap,
    handed out as a bare `S *` (the leak is the point: the caller owns it and
    frees it with `dealloc(ThinAllocation(unsafe_owned_ptr=p)...)`). Shares
    the `_alloc_n_<S>` helper with `UnsafePointer[S].alloc(1)`, so a struct
    element gets its `__mojo_type_id` header set. Returns None when `node` is
    not that exact shape."""
    elem = _layout_single_elem(node.func.obj)
    if elem is None or node.args:
        return None
    ann = gen._type_expr_to_ann(elem)
    if not ann:
        return None
    ptr_ctype = gen._resolve_type(f'UnsafePointer[{ann}]')
    if not gimple_ctypes.TypeLattice.ends_in_star(ptr_ctype):
        ptr_ctype = ptr_ctype + ' *'
    elem_ctype = ptr_ctype[:-2].strip()
    n_val = gen._new_val('int64_t', '(int64_t)1')
    gen._ptr_alloc_n_needed.add(elem_ctype)
    t = gen._new_temp(ptr_ctype)
    gen._rt_into(t, f"_alloc_n_{gimple_ctypes._c_id(elem_ctype)}", [n_val])
    return ptr_ctype, t


def _lower_dealloc_thin_allocation(gen, node: gimple_ctypes.CallExpr):
    """`dealloc(ThinAllocation(unsafe_owned_ptr=p).unsafe_with_layout(...))` --
    free the block `p` points at (the other half of
    `_lower_alloc_single_leak`). Returns None for any other call shape."""
    if not (isinstance(node.func, gimple_ctypes.IdentExpr)
            and node.func.name == 'dealloc' and len(node.args) == 1
            and not getattr(node, 'kwargs', None)):
        return None
    wl = node.args[0]
    if not (isinstance(wl, gimple_ctypes.CallExpr)
            and isinstance(wl.func, gimple_ctypes.MemberExpr)
            and wl.func.member == 'unsafe_with_layout'
            and isinstance(wl.func.obj, gimple_ctypes.CallExpr)):
        return None
    ta = wl.func.obj
    kw = list(getattr(ta, 'kwargs', None) or [])
    if not (isinstance(ta.func, gimple_ctypes.IdentExpr)
            and ta.func.name == 'ThinAllocation' and not ta.args
            and len(kw) == 1 and kw[0][0] == 'unsafe_owned_ptr'):
        return None
    pt, pv = gen.lower_expr(kw[0][1])
    if not gimple_ctypes.TypeLattice.ends_with_star(pt):
        return None
    gen._emit_call('void', '', 'free', [(pt, pv)])
    return 'int64_t', gen._new_val('int64_t', '(int64_t)0')


def _future_done_callback_kind_tag(cb_ctype: str) -> int:
    """Tag stored with a `fut.add_done_callback(cb)` handle so the runtime
    (`__mojo_future_invoke_callback`, runtime/mojo_coro_gen.c) invokes it
    through the matching ABI:
      0 -- bare C function pointer: a top-level `def cb(fut)` by name or a
           non-capturing nested closure (`_funcptr_<csym>` / `void *`),
           called `((void(*)(int64_t))h)(fut)`.
      1 -- `MojoBoundMethod *`: a bound method `self.on_done` or a capturing
           closure (env carried as `self`), invoked `fn(self, fut)` a la
           runtime/fire_runtime.h's mojo_bound_method_call_1.
    Keyed off the lowered C type -- authoritative for both a syntactic
    `self.cb` and a capturing closure passed by name."""
    return 1 if gimple_ctypes.TypeLattice.is_bound_method(cb_ctype) else 0


def _lower_future_done_callback(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Lower `__mojo_future_add_done_callback` / `_remove_done_callback`,
    supplying the callable-kind tag as the 3rd argument from the lowered C
    type of the callback value (see _future_done_callback_kind_tag). The
    async-body hook (gimple_gen_coro._rewrite_async_expr) emits these calls
    with just (future, cb); this fills in the tag centrally so both the
    async and the sync (gimple_gen_methods) hooks agree."""
    fname = node.func.name
    fut_t, fut_v = gen.lower_expr(node.args[0])
    cb_t, cb_v = gen.lower_expr(node.args[1])
    tag = _future_done_callback_kind_tag(cb_t)
    args = [('int64_t', fut_v), (cb_t, cb_v), ('int64_t', str(tag))]
    if fname.endswith('add_done_callback'):
        gen._emit_call('void', '', fname, args)
        return 'void', ''
    return 'int64_t', gen._call_expr('int64_t', fname, args)


def _ggc_as_str(x) -> str:
    """Same-module `str`-view identity helper. The IMPORTED
    `fire_compiler._as_str`'s `-> str` return type is not resolved at a
    module-level call site in this file, so a key routed through it still
    quick-typed as int64_t and `_emit_dict_pair_store` stringified the
    pointer via `mojo_str_from_int` (see the `kwarg_dict` build in
    `_lower_named_call`). A SAME-MODULE `-> str` function resolves, so the
    key comes out `char *` and is stored by name."""
    return x


def _lower_device_launch(gen, node: gimple_ctypes.CallExpr) -> tuple:
    """A call whose target is an offloaded DEVICE function.

    A `@gpu` function has no C definition -- it is MSL, living in the
    sidecar's string -- so an ordinary call would emit a reference to an
    undefined C symbol and fail at link time. Instead the call is routed to
    the generated host wrapper `_mg_launch_<name>`, which the sidecar emits
    with the kernel's real parameter list. Keeping the *wrapper* named after
    the kernel and the *signature* mirroring it is what makes the host side
    look like an ordinary function call at the call site.

    Returns None when the callee is not a device kernel, so the caller falls
    through to the ordinary path. Returns (type, value) like every other
    lowering: kernels return void, so the value is a `void`-typed int64_t 0
    only if someone writes the call in value position -- which is an error
    the type layer should catch, and returning 0 is the honest "nothing"
    rather than a plausible-looking garbage int.
    """
    if not isinstance(node.func, gimple_ctypes.IdentExpr):
        return None
    if node.func.name not in getattr(gen, '_device_kernels', ()):
        return None
    _kname = node.func.name
    _wname = '_mg_launch_' + gimple_ctypes._safe_name(_kname)
    _argtypes = getattr(gen, '_device_launch_args', {}).get(_kname)
    if _argtypes is None:
        raise RuntimeError(
            f'cannot compile module: call to GPU kernel {_kname!r} has no '
            f'recorded parameter types, so the host marshalling wrapper '
            f'cannot be generated for it')
    # The kernel's length parameter indexes BOTH the device-side bound and the
    # host-side marshalling, so a list can be sized for the conversion. It is
    # recorded per kernel by the classification pass (module_gen), because a
    # DEVICE function never runs through gen_func and so has no inferred
    # signature to read a length out of.
    _count_idx = getattr(gen, '_device_launch_count', {}).get(_kname, -1)
    # Two passes, because the marshalling for buffer i needs the count
    # argument's C value, and the count argument is itself one of the lowered
    # arguments -- which does not exist until the first pass has run.
    _lowered = []
    for _a in node.args:
        _lowered.append(gen.lower_expr(_a))
    _count_val = _lowered[_count_idx][1] if 0 <= _count_idx < len(_lowered) else None

    _parts = []
    _unpacks = []
    _frees = []
    for _i, _a in enumerate(node.args):
        # `_device_launch_args` holds (name, c_type, is_buffer) triples so the
        # wrapper generator can tell buffers from scalars; the call site only
        # needs the C type and the is_buffer flag.
        _spec = _argtypes[_i]
        _want = _spec.ctype if isinstance(_spec, _gmi_glue.LaunchArg) else _spec[1]
        _is_buf = (_spec.is_buffer if isinstance(_spec, _gmi_glue.LaunchArg)
                   else (len(_spec) > 2 and _spec[2]))
        _t, _v = _lowered[_i]
        # PER-BUFFER LENGTH. A kernel may give a buffer its own element-count
        # expression (`LaunchArg.length`), because one count cannot describe a
        # GEMM: A is M*K, B is K*N, C is M*N. Falling back to the kernel's
        # single Int parameter keeps every existing kernel byte-identical.
        _len_expr = (_spec.length
                     if isinstance(_spec, _gmi_glue.LaunchArg) else None)
        if _is_buf and gimple_ctypes.TypeLattice.is_list(_t):
            # A boxed list where the kernel wants a `T *`.
            #
            # This is the conversion that MUST NOT be a cast: a MojoList is
            # a struct whose first field is a data pointer, so `(float *)l`
            # points at the struct HEADER and `p[i]` reads data/len/cap/the
            # inline buffer as floats. It links, runs, and returns garbage.
            # So the list is packed into a real contiguous buffer, dispatched
            # against that, and written back afterwards.
            if _count_val is None:
                raise RuntimeError(
                    f'cannot compile module: GPU kernel {_kname!r} was given a '
                    f'list for argument {_spec.name!r}, which needs the '
                    f"kernel's length parameter to size the buffer, but no "
                    f'length parameter was recorded')
            _elem = _want[:-2] if gimple_ctypes.TypeLattice.ends_in_star(_want) else 'float'
            _pack = _gmi_glue._c_helper_name(_elem)
            # A buffer the kernel declared with an IMMUTABLE origin is written
            # back by nobody, so the copy-back -- two O(n) passes plus a free,
            # per dispatch -- is pure waste. The pack is still needed: the
            # kernel reads a contiguous `T *` and a MojoList is not one.
            #
            # Conservative by construction: an annotation with no origin, or a
            # mutable one, is writable, so a kernel that writes through a
            # buffer without saying so still gets its write-back. Only an
            # explicit immutable promise skips it.
            _writable = (_spec.writable if isinstance(_spec, _gmi_glue.LaunchArg)
                         else True)
            _unpack = _gmi_glue._c_unpack_name(_elem) if _writable else None
            gen._list_marshalling_needed.add(_elem)
            _buf = gen._new_temp(f'{_elem} *')
            # The count handed to the unpacker is the SAME expression the
            # packer got. Both helpers clamp it to the list's length, and the
            # list cannot change length in between because the callee is
            # handed a plain buffer and has no way to reach the list -- so
            # recomputing the clamp on the other side is not an approximation
            # of a count the packer knew, it is the same count. (The first
            # design passed it back through an `int64_t *` out-parameter; that
            # needed an extra uninitialised pointer local at every call site,
            # which segfaults inside the helper. See _PACK_TEMPLATE.)
            _use = _len_expr if _len_expr else _count_val
            build.assign(gen, f'{_buf}', f'{_pack}({_v}, (int64_t)({_use}))')
            _parts.append(_buf)
            if _unpack is not None:
                _unpacks.append((_v, _buf, _use, _unpack))
            else:
                # Still has to be released, just not written back -- and the
                # release must come AFTER the dispatch, like the write-back
                # does. Emitting the free here, next to the pack, frees the
                # buffer while the kernel is still reading it: measured, the
                # read-only inputs came back as garbage and the output list
                # was left at its sentinel.
                _frees.append(_buf)
            continue
        if _t != _want:
            # _safe_coerce_emit returns None -- it writes the coercion into
            # the lhs temp it is handed, so the value to pass on is the temp,
            # not a result.
            _tmp = gen._new_temp(_want)
            gen._safe_coerce_emit(_t, _want, _v, _tmp)
            _v = _tmp
        _parts.append(_v)
    build.call_void(gen, _wname, _parts, True)
    for _list_v, _buf_v, _n_v, _unpack in _unpacks:
        build.if_block(gen, _buf_v)
        build.call_void(gen, _unpack,
                        [_list_v, _buf_v, f'(int64_t){_n_v}'], True, 4)
        build.call_void(gen, 'free', [_buf_v], False, 4)
        build.end_block(gen)
    # Read-only buffers: released here, after the dispatch has finished
    # reading them.
    for _buf_v in _frees:
        build.if_call(gen, _buf_v, 'free', [_buf_v])
    return 'void', '0'


# PART 6 (2026-10-23, family S): the hand-built string-iterator emit helpers.
# The elab side (elab_intu._siter_register + the siter_enum record) registered
# the concrete structs in this compile; these two functions are the ONLY emit
# sites that reference their `_alloc_`/`___next__` symbols directly.


def _lower_siter_enum_call(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str] | None:
    """`enumerate(<s.iter>())` over the hand-built enumerate PAIR record. The
    real `_Enumerate` cannot be spliced in (trait-constraint header), so the
    pair is built directly: lower the inner iterator argument (the char*
    table branch answers `_SIterBytes *`), evaluate the optional start
    (default 0, the real `_Enumerate.__init__` default), and call the pair
    allocator. The loop consuming this value goes through
    `_gen_for_struct_iter`'s multi-target unpack against the record's
    2-slot `multi_args` (count, element)."""
    at, av = gen.lower_expr(node.args[0])
    if not gimple_ctypes.TypeLattice.is_siter_bytes(at):
        return None
    start = '0'
    if len(node.args) >= 2:
        _, sv = gen.lower_expr(node.args[1])
        start = f'(int64_t){sv}'
    t = gen._rt_call('_SIterEnumPair *', '_alloc__SIterEnumPair', [av, start])
    return '_SIterEnumPair *', t


def _lower_siter_collect_list(gen, it_v: str) -> tuple[str, str] | None:
    """`List[Byte](<bytes iterator>)` — the measured collector shape
    (test/collections/string/test_iterators' `List[Byte](s.bytes())`): a
    fresh MojoList plus the setjmp-guarded collect loop, the same frame the
    struct-iter for loop pushes (bump _mojo_exc_top, checkpoint the cleanup
    stack, setjmp) — each iteration appends the inner `___next__` element
    and the exhaustion StopIteration longjmps to bb_exc, which pops the
    frame and returns the list built so far. `it_v` is the already-lowered
    `_SIterBytes *` value (the caller lowers the argument exactly once, the
    double-lower rule this file's argument handling follows). Elements are
    byte words, so append_int is the whole store (the List[Byte] subscript
    index the source spells is Byte = the word, the only element kind this
    collector builds — measured)."""
    gen._func_used_setjmp = True
    l = gen._new_temp('MojoList *')
    gen._rt_into(l, 'mojo_list_new', [])
    bb_loop = gen._new_bb()
    bb_exc = gen._new_bb()
    top1 = gen._new_temp('int')
    inc = gen._new_temp('int')
    top2 = gen._new_temp('int')
    build.assign(gen, f'{top1}', f'_mojo_exc_top')
    gen._binop_into(inc, top1, '+', '1')
    build.assign(gen, f'_mojo_exc_top', f'{inc}')
    build.assign(gen, f'{top2}', f'_mojo_exc_top')
    gen._rt_void('mojo_cleanup_checkpoint_save', [])
    sj = gen._new_temp('int')
    gen._rt_into(sj, 'setjmp', [f"_mojo_exc_stack[{top2}]"])
    ct = gen._new_temp('_Bool')
    gen._binop_into(ct, sj, '!=', '0')
    gen._cond_goto(ct, bb_exc, bb_loop)
    gen._emit_label(bb_loop)
    e = gen._rt_call('int64_t', '_SIterBytes___next__', [it_v])
    gen._rt_void('mojo_list_append_int', [l, e])
    gen._goto(bb_loop)
    gen._emit_label(bb_exc)
    gen._rt_void('mojo_exc_pop', [])
    return 'MojoList *', l


def _lower_factory_call(gen, node: gimple_ctypes.CallExpr, rec: dict) -> tuple[str, str]:
    """Reconstruct a dependent-return iterator factory call from the record
    the elab side (`elab_intu._seed_factories`) filed: exactly what the
    factory BODY would have produced — `iter(container)`, then the wrapper
    constructor. `rec` is a pure function of this call's (name, argument
    signatures), so the same record the elab side computed is recomputed here
    by `iter_factory.factory_call_key` without shared state.

    For a List container this is the container's own `__iter__`:
      borrowed  -> `_ListIter(0, l.unsafe_ptr(), l._len)`
                   (== `_ListIter(0, l.data, l.len)` at this representation)
      owned     -> `_ListIterOwned(l, 0)`  (the `return {self^, 0}` shape)
    For a NESTED factory the container is the inner factory's wrapper pointer
    (its `comptime IteratorType[...] = Self`), so there is no `_ListIter`
    construction — the pointer IS the inner. The wrapper is then built with
    the inner positionally and the factory's trailing parameter (`count` /
    `start`) as the wrapper `__init__`'s keyword."""
    if rec['kind'] == 'direct':
        # `count()` / `count(start=10, step=20)`: the wrapper IS the return
        # value — a concrete struct constructed from the factory's own
        # parameters, in order (the seed gate proved field order == factory
        # parameter order), with a missing parameter filled from the
        # factory's own parameter default (captured from the home source in
        # the record — a copy of what the factory body `return {start,
        # step}` would construct, not a guess).
        _kwn = {}
        for _kn, _kv in (getattr(node, 'kwargs', None) or []):
            _kwn[_kn] = _kv
        _args = []
        for _i, _pn in enumerate(rec['param_names']):
            if _i < len(node.args):
                _args.append(node.args[_i])
            elif _pn in _kwn:
                _args.append(_kwn[_pn])
            else:
                _dflt = rec['param_defaults'].get(_pn)
                if _dflt is None:
                    # A parameter the call omits with no factory default:
                    # this reconstruction cannot express the call — return
                    # None and let the old path's honest refusal stand, no
                    # partial C.
                    return None
                _args.append(_dflt)
        _wt, wv = gen._lower_struct_constructor(rec['wrapper_mangled'], _args)
        return _wt, wv
    if rec['kind'] == 'out-res':
        # Part 4: reconstruct the factory body from the call arguments —
        # allocate the wrapper (no `__init__`: the constructor call below
        # is the allocation only), write the cursor field (chain's
        # `res._idx = 0`; zip's body has no cursor), then one inner per
        # container argument into the wrapper's tuple field
        # (`res._iterators[i]` / `res._values[i]` — the synthesized tuple
        # struct's `_N` fields, constant index: the spliced body is
        # unrolled the same way, so call site and body cannot drift).
        # Every fall-through returns None and the old path's honest
        # refusal stands — no partial C.
        _wt, wv = gen._lower_struct_constructor(rec['wrapper_mangled'], [])
        _tf = rec.get('tuple_field')
        if _tf is None:
            return None
        if rec.get('idx_field'):
            build.assign(gen, f'{wv}->{rec["idx_field"]}', f'0')
        _arginfo = rec.get('args') or []
        for _i, _ainf in enumerate(_arginfo):
            if _i >= len(node.args):
                return None
            _arg_node = node.args[_i]
            # The bare-spelling constructor rvalue (measured 2026-10-21
            # part 4: the owned `chain(List([1, 2, 3]), ...)`): the
            # generic constructor arm requires the `List[T]` subscript
            # spelling, so the bare `List(<literal>)` erases to int64_t
            # on the ordinary path — but the LITERAL is the container, so
            # lower it directly, exactly the way `var l = [1, 2, 3]` is
            # lowered (`_lower_list_literal` / `_lower_set_literal`).
            _f_node = getattr(_arg_node, 'func', None)
            if (isinstance(_f_node, gimple_ctypes.IdentExpr)
                    and _f_node.name in ('List', 'Set')
                    and _ainf['kind'] in ('list', 'set')):
                _a_list = getattr(_arg_node, 'args', None) or ()
                if len(_a_list) == 1 and isinstance(
                        _a_list[0], (gimple_ctypes.ListExpr,
                                     gimple_ctypes.SetExpr)):
                    _arg_node = _a_list[0]
            _cont_t, _cont_v = gen.lower_expr(_arg_node)
            _cont_t = gen._get_actual_type(_cont_t, _cont_v)
            _cont_arg = _arg_node
            if _ainf['kind'] == 'set':
                # the same insertion-order materialization the return-
                # value subpath feeds (`mojo_set_to_list`)
                if not gimple_ctypes.TypeLattice.is_set(_cont_t):
                    return None
                _set_list = gen._call_expr('MojoList *', 'mojo_set_to_list',
                                           [('MojoSet *', _cont_v)])
                _cont_arg = gimple_ctypes.IdentExpr(name=_set_list)
                _cont_t = 'MojoList *'
            if _ainf['kind'] == 'factory':
                # a NESTED factory argument: its wrapper pointer IS the
                # inner (the wrapper's own `__iter__` returns Self)
                _inner_v, _inner_t = _cont_v, _cont_t
            elif _ainf['kind'] == 'struct':
                # a USER-DEFINED iterator struct (part 4:
                # test_zip_bounds's `zip(TestIter(2, {2}), ...)`): the
                # constructor rvalue lowers to the struct pointer the
                # wrapper's `_values[i]` holds; `__next__`/`bounds`
                # dispatch on the struct's own in-TU methods.
                if not (_cont_t is not None and gimple_ctypes.TypeLattice.ends_in_star(_cont_t)):
                    return None
                _inner_v, _inner_t = _cont_v, _cont_t
            elif rec['moved']:
                # owned inner: `_ListIterOwned(<container ptr>, 0)`
                if not (_cont_t is not None and gimple_ctypes.TypeLattice.ends_in_star(_cont_t)):
                    return None
                _zero = gimple_ctypes.IntLiteral(value=0)
                _it, _inner_v = gen._lower_struct_constructor(
                    _ainf['inner_mangled'], [_cont_arg, _zero])
                _inner_t = f"{_ainf['inner_mangled']} *"
            else:
                # borrowed inner: `_ListIter(0, l.unsafe_ptr(), l._len)` —
                # the public MojoList representation only
                if not gimple_ctypes.TypeLattice.is_list(_cont_t):
                    return None
                _elem = gen._elem_types.get(_cont_v) or _ainf['elem_ctype']
                _data = gen._new_val(f'{_elem} *',
                                     f'({_elem} *){_cont_v}->data')
                _ln = gen._new_val('int64_t', f'{_cont_v}->len')
                _idx0 = gimple_ctypes.IntLiteral(value=0)
                _it, _inner_v = gen._lower_struct_constructor(
                    _ainf['inner_mangled'],
                    [_idx0, gimple_ctypes.IdentExpr(name=_data),
                     gimple_ctypes.IdentExpr(name=_ln)])
                _inner_t = f"{_ainf['inner_mangled']} *"
            build.assign(gen, f'{wv}->{_tf}._{_i}', f'{_inner_v}')
        return _wt, wv
    if rec.get('multi_args'):
        # The MULTI-CONTAINER dependent return (part 4: product) — the
        # factory body is reconstructed per argument: each container
        # argument gets its OWN inner exactly the way the single-container
        # path builds its one (`iter(<arg>)`), and the wrapper's fieldwise
        # `__init__` takes the per-argument inners POSITIONALLY, in the
        # call's argument order — `product(a, b)` is `_Product2(iter(a),
        # iter(b))`. The wrapper's `__init__` does the real move/copy work
        # (`self._inner_a = inner_a^`, `self._inner_b = inner_b.copy()`,
        # ...), so no field writes are needed at the call site.
        _inners = []
        for _i, _ainf in enumerate(rec['multi_args']):
            if _i >= len(node.args):
                return None
            _arg_node = node.args[_i]
            # The bare-spelling constructor rvalue (the owned `product(
            # List([1, 2]), ...)` shape — the same correction the out-res
            # branch applies: lower the LITERAL, not the erased call).
            _f_node = getattr(_arg_node, 'func', None)
            if (isinstance(_f_node, gimple_ctypes.IdentExpr)
                    and _f_node.name in ('List', 'Set')
                    and _ainf['kind'] in ('list', 'set')):
                _a_list = getattr(_arg_node, 'args', None) or ()
                if len(_a_list) == 1 and isinstance(
                        _a_list[0], (gimple_ctypes.ListExpr,
                                     gimple_ctypes.SetExpr)):
                    _arg_node = _a_list[0]
            _cont_t, _cont_v = gen.lower_expr(_arg_node)
            _cont_t = gen._get_actual_type(_cont_t, _cont_v)
            _cont_arg = _arg_node
            if _ainf['kind'] == 'set':
                if not gimple_ctypes.TypeLattice.is_set(_cont_t):
                    return None
                _set_list = gen._call_expr('MojoList *', 'mojo_set_to_list',
                                           [('MojoSet *', _cont_v)])
                _cont_arg = gimple_ctypes.IdentExpr(name=_set_list)
            if _ainf['kind'] == 'factory':
                # a NESTED factory argument: its wrapper pointer IS the inner
                _inner_v = _cont_v
            elif _ainf['kind'] == 'struct-fn':
                # A LOCAL FUNCTION CALL argument (2026-10-22 part 5:
                # test_product's `product(_owned3(1, 2, 3), _owned2(10,
                # 20))`): the same reconstruction as the single-container
                # struct-fn branch below - the fn call is the in-TU
                # container, and its in-TU `__iter__` (the var-self
                # overload, zero arguments) returns the inner. When the
                # fn's declared return is a boxed word (its return
                # annotation's generic mention unmaterialized in the
                # signature pass) the word IS exactly the container
                # pointer: the type-accurate cast to the seed's determined
                # mangled struct (the pyobj-list unbox's scale).
                if not (_cont_t is not None and gimple_ctypes.TypeLattice.ends_in_star(_cont_t)):
                    if gimple_ctypes.TypeLattice.is_word(_cont_t) and _ainf.get('sname_mangled'):
                        _cont_v = gen._cast(f"{_ainf['sname_mangled']} *", f"{_cont_v}")
                        _cont_t = f"{_ainf['sname_mangled']} *"
                    else:
                        return None
                _mc = gimple_ctypes.CallExpr(
                    func=gimple_ctypes.MemberExpr(
                        obj=gimple_ctypes.IdentExpr(name=_cont_v),
                        member='__iter__',
                        line=getattr(_arg_node, 'line', 0)),
                    args=[], kwargs=[],
                    line=getattr(_arg_node, 'line', 0))
                try:
                    _it, _inner_v = gen._lower_method_call(_mc)
                except Exception:
                    return None
                if not gimple_ctypes.TypeLattice.ends_in_star(_it) and gimple_ctypes.TypeLattice.is_word(_it) \
                        and _ainf.get('inner_mangled'):
                    # the spliced `__iter__` answers the inner as a word
                    # (its `Self.<member>` return annotation erases); the
                    # word IS the pointer - the same type-accurate cast
                    # the single-container branch applies
                    _inner_v = gen._cast(
                        f"{_ainf['inner_mangled']} *", f"{_inner_v}")
            elif _ainf['moved']:
                if not (_cont_t is not None and gimple_ctypes.TypeLattice.ends_in_star(_cont_t)):
                    return None
                _zero = gimple_ctypes.IntLiteral(value=0)
                _it, _inner_v = gen._lower_struct_constructor(
                    _ainf['inner_mangled'], [_cont_arg, _zero])
            else:
                if not gimple_ctypes.TypeLattice.is_list(_cont_t):
                    return None
                _elem = gen._elem_types.get(_cont_v) or _ainf['elem_ctype']
                _data = gen._new_val(f'{_elem} *',
                                     f'({_elem} *){_cont_v}->data')
                _ln = gen._new_val('int64_t', f'{_cont_v}->len')
                _idx0 = gimple_ctypes.IntLiteral(value=0)
                _it, _inner_v = gen._lower_struct_constructor(
                    _ainf['inner_mangled'],
                    [_idx0, gimple_ctypes.IdentExpr(name=_data),
                     gimple_ctypes.IdentExpr(name=_ln)])
            _inners.append(gimple_ctypes.IdentExpr(name=_inner_v))
        _wt, wv = gen._lower_struct_constructor(
            rec['wrapper_mangled'], _inners)
        return _wt, wv
    if rec['kind'] == 'pyobj-list':
        # `enumerate(list_obj.__iter__())` (2026-10-21 part 4, further,
        # test_python_object): the argument is the PythonObject local's own
        # `__iter__()` call; the seed resolved it as a borrowed-list cursor
        # over the runtime list the box wraps. Lower the RECEIVER (the box)
        # and unbox it — the list box is the MojoList * pointer itself
        # (measured: the method dispatch unboxes with
        # `(MojoList *)(int64_t)<box>`) — and the borrowed inner
        # construction below then runs on the public MojoList
        # representation exactly as for a list local.
        _f = getattr(node.args[0], 'func', None)
        _recv = getattr(_f, 'obj', None)
        if type(_recv).__name__ != 'IdentExpr':
            return None
        _box_t, _box_v = gen.lower_expr(_recv)
        if not gimple_ctypes.TypeLattice.is_word(_box_t):
            return None
        cont_v = gen._cast('MojoList *', _box_v)
        cont_t = 'MojoList *'
        _cont_arg = _recv
    else:
        cont_t, cont_v = gen.lower_expr(node.args[0])
        cont_t = gen._get_actual_type(cont_t, cont_v)
        _cont_arg = node.args[0]
    if rec['kind'] == 'set':
        # A set container is a list container via the runtime's insertion-
        # order materialization (`mojo_set_to_list` — the same order the
        # runtime set for-loop iterator walks, see emit_loops' set branch):
        # the converted list replaces the container expression for the inner
        # construction below. The wrapped list is the TU's documented
        # in-TU-iterator leak class (the owned inner never frees it).
        if not gimple_ctypes.TypeLattice.is_set(cont_t):
            return None
        _set_list = gen._call_expr('MojoList *', 'mojo_set_to_list',
                                   [('MojoSet *', cont_v)])
        _cont_arg = gimple_ctypes.IdentExpr(name=_set_list)
    if rec['kind'] == 'factory':
        inner_v, inner_t = cont_v, cont_t
    elif rec['kind'] == 'struct-fn':
        # A LOCAL FUNCTION CALL container (2026-10-22 part 5, measured on
        # test_cycle's `cycle(_owned3(1, 2, 3))`): the fn call lowered above
        # is the in-TU container struct (its body builds the in-TU
        # instantiation the seed materialized), and the container's in-TU
        # `__iter__` (the var-self overload, zero arguments - the only
        # overload on the measured user structs) returns the inner pointer
        # the wrapper constructor below consumes. When the fn's declared
        # return is a boxed word (the signature pass left the generic
        # mention in the return annotation unmaterialized) the word IS
        # exactly the container pointer: the type-accurate cast to the
        # seed's determined mangled struct (the pyobj-list unbox's scale).
        if not (cont_t is not None and gimple_ctypes.TypeLattice.ends_in_star(cont_t)):
            if gimple_ctypes.TypeLattice.is_word(cont_t) and rec.get('sname_mangled'):
                cont_v = gen._cast(f"{rec['sname_mangled']} *", f"{cont_v}")
                cont_t = f"{rec['sname_mangled']} *"
            else:
                return None
        _mc = gimple_ctypes.CallExpr(
            func=gimple_ctypes.MemberExpr(
                obj=gimple_ctypes.IdentExpr(name=cont_v),
                member='__iter__',
                line=getattr(node, 'line', 0)),
            args=[], kwargs=[], line=getattr(node, 'line', 0))
        try:
            _it, inner_v = gen._lower_method_call(_mc)
        except Exception:
            return None
        if gimple_ctypes.TypeLattice.ends_in_star(_it):
            inner_t = _it
        elif gimple_ctypes.TypeLattice.is_word(_it) and rec.get('inner_mangled'):
            # The spliced `__iter__`'s return annotation - a `Self.<member>`
            # comptime reference this codegen does not splice - erases to a
            # word: the body's pointer->word cast at the return point makes
            # the word EXACTLY the inner pointer (the wrapper family's
            # established convention - every materialized `__iter__` in the
            # iterator protocol answers a word), so the type-accurate cast
            # to the seed's determined inner mangle recovers it.
            inner_v = gen._cast(
                f"{rec['inner_mangled']} *", f"{inner_v}")
            inner_t = f"{rec['inner_mangled']} *"
        else:
            return None
    else:
        _is_ptr = cont_t is not None and gimple_ctypes.TypeLattice.ends_in_star(cont_t)
        if rec['moved']:
            # Owned iterator: `List.__iter__(var self)` returns `{self^, 0}`
            # — the fieldwise `_ListIterOwned(list, 0)`. The constructor's
            # first C parameter is a pointer, so ANY container pointer ctype
            # works — a list local is `MojoList *` in some TUs and the
            # in-TU-materialized `List_1_T_3_Int *` in others (the same
            # `List[Int]` value, two representations; both are what the
            # in-TU `List[T]` constructor hands back, and the constructor
            # body stores the pointer in the by-value `container` field
            # either way). A non-pointer (a box) is a container this
            # reconstruction cannot express: fall through to the old path
            # (honest refusal there) rather than emitting a store of a box
            # into a pointer field.
            if not _is_ptr:
                return None
            _zero = gimple_ctypes.IntLiteral(value=0)
            _it, inner_v = gen._lower_struct_constructor(
                rec['inner_mangled'], [_cont_arg, _zero])
        else:
            # Borrowed iterator: `List.__iter__(ref self)` returns
            # `_ListIter(0, self.unsafe_ptr(), self._len)`; `unsafe_ptr()` is
            # the `data` slot and `_len` the `len` slot of the MojoList —
            # the PUBLIC representation only. The in-TU `List_N_T...` layout
            # has no `data` slot, so a borrowed container that is not a
            # MojoList falls through (returns None) to the old path instead
            # of guessing at field names.
            if not gimple_ctypes.TypeLattice.is_list(cont_t):
                return None
            _elem = gen._elem_types.get(cont_v) or rec['elem_ctype']
            # `cont->data` is an `int64_t *` (the runtime list's word
            # slots); the `_data` field is `<elem> *` — an explicit cast,
            # because a non-Int element (`char *`, `_Bool`) makes a bare
            # assignment an incompatible-pointer error under gcc-15.
            _data = gen._new_val(f'{_elem} *', f'({_elem} *){cont_v}->data')
            _ln = gen._new_val('int64_t', f'{cont_v}->len')
            _idx = gimple_ctypes.IntLiteral(value=0)
            _it, inner_v = gen._lower_struct_constructor(
                rec['inner_mangled'],
                [_idx, gimple_ctypes.IdentExpr(name=_data),
                 gimple_ctypes.IdentExpr(name=_ln)])
        inner_t = f"{rec['inner_mangled']} *"
    if rec.get('wrapper') is None:
        # Bare `iter(<container>)`: the container's OWN iterator IS the
        # return value — no wrapper constructor to feed the inner to. For a
        # list container that is the freshly built `_ListIter*`; for a
        # nested-factory container it is the container pointer itself
        # (the wrapper's `__iter__` returns Self).
        if (rec['kind'] == 'factory'
                and gimple_ctypes.TypeLattice.ends_in_star(inner_t)
                and gimple_exprtypes._struct_name_of(inner_t) in
                getattr(gen, '_intu_prereg_structs', ())
                and isinstance(node.args[0], gimple_ctypes.IdentExpr)):
            # `iter(<in-TU iterator struct local>)`: the container's own
            # `__iter__` is the family's ref overload, whose spliced body
            # is exactly `return self.copy()` (measured in all five
            # wrappers). The identity above was a measured aliasing bug
            # (test_cycle_iterator_protocol: `it2 = iter(it)` shared it's
            # cursor — next(it)=1, then next(it2)=2, expected 1). Lower
            # it as the protocol copy (the same branch `.copy()` takes:
            # alloc + copy ctor, or the deep fieldwise copy). A
            # non-local container expression (a nested factory call)
            # keeps the historical identity — no lifted test shape has
            # it, and re-lowering a call expression as a receiver would
            # build the factory twice.
            _member = gimple_ctypes.MemberExpr(
                obj=node.args[0], member='copy',
                line=getattr(node, 'line', 0))
            return gen._lower_method_call(gimple_ctypes.CallExpr(
                func=_member, args=[], kwargs=[],
                line=getattr(node, 'line', 0)))
        return inner_t, inner_v
    # The wrapper's `__init__` takes the inner positionally and the factory's
    # trailing parameter as a keyword (`_TakeIterator(<it>, count=count)`).
    # The keyword is spelled at the factory call either as the trailing
    # positional (`take(nums, 3)`) or as a keyword (`enumerate(l, start=1)`);
    # search the keywords first, then the trailing positional.
    _kwargs = []
    _wk = rec.get('wrapper_kwarg')
    if _wk:
        for _kn, _kv in (getattr(node, 'kwargs', None) or []):
            if _kn == _wk:
                _kwargs.append((_kn, _kv))
                break
        if not _kwargs and len(node.args) > 1:
            _kwargs.append((_wk, node.args[1]))
    _wt, wv = gen._lower_struct_constructor(
        rec['wrapper_mangled'], [gimple_ctypes.IdentExpr(name=inner_v)],
        kwargs=_kwargs)
    return _wt, wv


def _class_struct_of_arg(gen, a) -> str:
    """The struct a class-valued argument names: `Cls` (a known struct, not shadowed by a local)
    or `cls` inside a classmethod; None otherwise."""
    if not isinstance(a, gimple_ctypes.IdentExpr):
        return None
    nm = _as_str(a.name)
    if nm == 'cls':
        cur_fn = getattr(gen, 'current_func_name', '') or ''
        if cur_fn.endswith('___init_subclass__') or '__init_subclass__' in cur_fn:
            return None
        cur = getattr(gen, '_current_struct_name', None)
        return _as_str(cur) if cur and _as_str(cur) in gen._struct_bases and 'cls' in gen.var_types else None
    if nm in gen._struct_bases and nm not in gen.var_types and nm not in gen._global_var_types:
        return nm
    return None


def _lower_class_attr_builtin(gen, node: gimple_ctypes.CallExpr, fn):
    """The four attribute builtins on a class. A name the class body declares (a class-level
    attribute, a method) keeps its static meaning; anything else is the run-time class table."""
    struct = _class_struct_of_arg(gen, node.args[0])
    name_node = node.args[1] if len(node.args) > 1 else None
    lit = (_as_str(name_node.value) if isinstance(name_node, gimple_ctypes.StringLiteral)
           and not is_fstring_literal(name_node) else None)
    if lit is not None and (lit in gen._class_attrs.get(struct, {})
                            or lit in gen._struct_method_names.get(struct, ())):
        return None   # static: the ordinary lowering owns it
    tag = gen._new_val('int64_t', f'{gimple_exprtypes._struct_type_id(struct)}LL')
    nt, nv = gen.lower_expr(name_node)
    nm = nv if gimple_ctypes.TypeLattice.is_cstr(nt) else gen._cast('char *', gen._to_int64(nt, nv))
    if fn == 'hasattr':
        if len(node.args) != 2:
            return None
        r = gen._call_expr('int', 'mojo_class_hasattr', [('int64_t', tag), ('char *', nm)])
        return '_Bool', gen._cmp(r, '!=', '0')
    if fn == 'getattr':
        if len(node.args) == 2:
            r = gen._call_expr('int64_t', 'mojo_class_getattr', [('int64_t', tag), ('char *', nm)])
        else:
            dt, dv = gen.lower_expr(node.args[2])
            dw = gen._call_expr('int64_t', 'mojo_box_from_double', [('double', dv)]) if gimple_ctypes.TypeLattice.is_double(dt) \
                else gen._to_int64(dt, dv)
            r = gen._call_expr('int64_t', 'mojo_class_getattr_default',
                               [('int64_t', tag), ('char *', nm), ('int64_t', dw)])
        gen._word_mark_dyn(r)
        return 'int64_t', r
    if fn == 'setattr' and len(node.args) == 3:
        vt, vv = gen.lower_expr(node.args[2])
        vw = gen._call_expr('int64_t', 'mojo_box_from_double', [('double', vv)]) if gimple_ctypes.TypeLattice.is_double(vt) \
            else gen._to_int64(vt, vv)
        gen._void_call('mojo_class_setattr', [('int64_t', tag), ('char *', nm), ('int64_t', vw)])
        return 'int64_t', gen._new_val('int64_t', '0')
    if fn == 'delattr' and len(node.args) == 2:
        gen._void_call('mojo_class_delattr', [('int64_t', tag), ('char *', nm)])
        return 'int64_t', gen._new_val('int64_t', '0')
    return None


def _lower_type_new(gen, node, args=None, meta=None):
    """`type(name, (Base, ..), {'attr': value, ..})` with a literal base tuple/list and a literal
    dict of string keys: a class made at run time (stage 3 of
    CODEGEN_enum_runtime_class_creation). It is a class-table entry (`mojo_type_new`) whose
    bases are the listed classes and whose dict starts from the namespace; the value is a class
    handle word that `Foo.x`, `Foo.x = v` and `getattr(Foo, ..)` read through the class table.
    None when the arguments are not that literal shape (the caller refuses by name).
    `args` overrides `node.args` (`type.__new__(type, n, b, ns)` passes its last three).
    `meta` is the metaclass argument of `type.__new__(Meta, ..)` when `Meta` is a local bound to
    a class made at run time: the new class records it, and an attribute the class and its bases
    lack is then answered by `Meta` (its attributes, then `Meta.__getattr__`)."""
    name_n, bases_n, ns_n = node.args if args is None else args
    # Python evaluates the arguments left to right; a call-result namespace can have effects.
    nt, nv = gen.lower_expr(name_n)
    nm = nv if gimple_ctypes.TypeLattice.is_cstr(nt) else gen._cast('char *', gen._to_int64(nt, nv))
    literal_bases = isinstance(bases_n, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr))
    bases_list = None
    if not literal_bases:
        # COMPUTED bases (`EnumType.__new__` passes a variable): a list of class words, walked
        # at run time. Anything that is not a list-typed variable/attribute is refused.
        if not isinstance(bases_n, (gimple_ctypes.IdentExpr, gimple_ctypes.MemberExpr)):
            return None
        bst, bsv = gen.lower_expr(bases_n)
        if not gimple_ctypes.TypeLattice.is_list(bst):
            return None
        bases_list = bsv
    keys = []
    if isinstance(ns_n, gimple_ctypes.DictExpr):
        for k, _v in ns_n.pairs:
            if not isinstance(k, gimple_ctypes.StringLiteral) or is_fstring_literal(k):
                return None
            keys.append(_as_str(k.value))
    elif not isinstance(ns_n, (gimple_ctypes.IdentExpr, gimple_ctypes.MemberExpr,
                               gimple_ctypes.CallExpr)):
        return None
    ns_dict = None
    if not isinstance(ns_n, gimple_ctypes.DictExpr):
        # a COMPUTED namespace (a variable or a call result): only a dict value can be walked
        # into the table
        try:
            nst, nsv = gen.lower_expr(ns_n)
            if gimple_ctypes.TypeLattice.is_dict(nst):
                ns_dict = nsv
            else:
                # Be very permissive for custom dict subclasses (e.g. EnumDict):
                # route through the R2 chokepoint rather than an ad-hoc cast
                # (no-new-casts guard), so a true container-kind mismatch is
                # caught instead of reinterpreted.
                try:
                    ns_dict = gen._coerce_to_type(nst, 'MojoDict *', nsv)
                except Exception:
                    ns_dict = gen._coerce_to_type(
                        'int64_t', 'MojoDict *', gen._to_int64(nst, nsv))
        except Exception:
            # Last resort: try to pass it through as-is
            try:
                if isinstance(ns_n, (gimple_ctypes.IdentExpr, gimple_ctypes.MemberExpr)):
                    nt, nv = gen.lower_expr(ns_n)
                    ns_dict = gen._coerce_to_type(nt, 'MojoDict *', nv)
                else:
                    return None
            except Exception:
                return None
    cls = gen._call_expr('int64_t', 'mojo_type_new', [('char *', nm)])
    if bases_list is not None:
        gen._void_call('mojo_type_add_bases_from_list', [('int64_t', cls), ('MojoList *', bases_list)])
    if meta is not None:
        mt, mv = gen.lower_expr(meta)
        gen._void_call('mojo_type_set_meta', [('int64_t', cls), ('int64_t', gen._to_int64(mt, mv))])
    for b in (bases_n.elements if literal_bases else ()):
        if (isinstance(b, gimple_ctypes.IdentExpr) and b.name == 'type'
                and 'type' not in gen.var_types):
            continue  # `class Meta(type)`: `type` is the implicit root, not a class-table base
        st = _class_struct_of_arg(gen, b)
        if st is not None:
            bw = gen._new_val('int64_t', f'{gimple_exprtypes._struct_type_id(st)}LL')
        else:
            bt, bv = gen.lower_expr(b)
            bw = gen._call_expr('int64_t', 'mojo_classobj_tag', [('int64_t', gen._to_int64(bt, bv))])
        gen._void_call('mojo_type_add_base', [('int64_t', cls), ('int64_t', bw)])
    if ns_dict is not None:
        gen._void_call('mojo_type_fill_from_dict', [('int64_t', cls), ('MojoDict *', ns_dict)])
    else:
        for key, (_k, vnode) in zip(keys, ns_n.pairs):
            vt, vv = gen.lower_expr(vnode)
            vw = (gen._call_expr('int64_t', 'mojo_box_from_double', [('double', vv)])
                  if gimple_ctypes.TypeLattice.is_double(vt) else gen._to_int64(vt, vv))
            gen._void_call('mojo_classobj_setattr',
                           [('int64_t', cls), ('char *', gen._intern_string(key)), ('int64_t', vw)])
    # Try to call __init_subclass__ on bases (only for static bases that define it)
    try:
        base_list = []
        if literal_bases:
            for b in bases_n.elements:
                if isinstance(b, gimple_ctypes.IdentExpr) and b.name == 'type' and 'type' not in gen.var_types:
                    continue
                base_list.append(b)
        if base_list:
            b = base_list[0]
            st = _class_struct_of_arg(gen, b)
            if st is not None:
                try:
                    mname = f'{st}___init_subclass__'
                    if (hasattr(gen, '_classmethod_names') and mname in gen._classmethod_names) or \
                       (hasattr(gen, 'func_param_types') and mname in gen.func_param_types):
                        gen._void_call(mname, [('int64_t', cls)])
                except Exception:
                    pass
    except Exception:
        pass
    gen._word_mark_dyn(cls)
    gen._rtobj_kinds[('v', cls)] = 'class'
    gen._rt_classes_made = True
    return 'int64_t', cls


# Names Python itself binds in `builtins`: only these can be SHADOWED by a module-level
# assignment (see the shadowing guard in `_lower_call`). Any other global callee keeps the
# ordinary path, which has several arms (inlined lambdas, bound-method taint, ...) this
# guard must not preempt.
import builtins as _py_builtins
_PY_BUILTIN_NAMES = frozenset(n for n in dir(_py_builtins) if not n.startswith('_'))


# Deliberately NOT `int64_t`: that is also the erased word for any value this
# backend has no struct type for (a `Coord[...]`, a tuple), so `c.cast[.uint32]()`
# on one would be read as an integer conversion and break it (test_coord).
_CAST_SCALAR_CTYPES = frozenset({
    '_Bool', 'int8_t', 'int16_t', 'int32_t', 'uint8_t', 'uint16_t',
    'uint32_t', 'uint64_t', 'float', 'double', '__fp16'})

#: The C types a `bitcast[...]` / `SIMD[...](from_bits=)` target may name: the
#: real float scalars. An integer target stays the int64_t word (the bits are
#: read through that word), and float8/float16 are not bitcast targets.
_FLOAT_BITCAST_CTYPES = frozenset({'float', 'double'})


def _float_dtype_arg_ctype(e):
    """The C float type named by a dtype bracket argument, in any of its
    spellings — `DType.float32`, the dot-relative `.float32`, or the scalar
    name `Float32` an elaborated instantiation substitutes for a dtype
    parameter — or None when it is not a float dtype.

    FLOAT-only on purpose: this feeds `bitcast[...]` and
    `SIMD[...](from_bits=)`, where an integer target is still the `int64_t`
    word and a float8/float16 target has no bit pattern this codegen can
    reinterpret. The shared resolver answers the integer dtypes too; this
    filters its answer to the real float C types."""
    if isinstance(e, gimple_ctypes.DottedLiteral):
        key = _as_str(e.path)
    elif (isinstance(e, gimple_ctypes.MemberExpr)
            and isinstance(e.obj, gimple_ctypes.IdentExpr)
            and _as_str(e.obj.name) == 'DType'):
        key = 'DType.' + _as_str(e.member)
    elif isinstance(e, gimple_ctypes.IdentExpr):
        key = _as_str(e.name)
    else:
        return None
    ctype = gimple_ctypes._dtype_token_ctype(key)
    if ctype in _FLOAT_BITCAST_CTYPES:
        return ctype
    return None


def _lower_bitcast_call(gen, node):
    """`bitcast[Float32, 1](bits)` and its float-to-integer converse: a bit
    REINTERPRETATION, not a conversion. Returns (ctype, value), or None when
    the call is not a float bitcast (the caller keeps its catch-all).

    The integer side is the int64_t word the codegen uses for every integer,
    so an int-to-float bitcast reads that word's low bits through the
    runtime (`mojo_float_from_bits` / `mojo_double_from_bits`), and a
    float-to-int bitcast takes the pattern (`mojo_float_to_bits` /
    `mojo_double_to_bits`). Before this, `bitcast[...]` fell into the
    catch-all and produced `0`, which is a silently wrong answer."""
    if not (isinstance(node.func, gimple_ctypes.SubscriptExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and _as_str(node.func.obj.name) == 'bitcast'
            and len(node.args) == 1 and not node.kwargs):
        return None
    _ix = node.func.index
    _idxs = _ix.elements if isinstance(_ix, gimple_ctypes.TupleExpr) else [_ix]
    if not _idxs:
        return None
    target = _float_dtype_arg_ctype(_idxs[0])
    if target is None:
        return None
    at, av = gen.lower_expr(node.args[0])
    if (gimple_ctypes.TypeLattice.is_double(at) or gimple_ctypes.TypeLattice.is_c_float(at)):
        # float -> float: the same bits, already the right type.
        if at == target:
            return target, av
        return None
    return _emit_bits_to_float(gen, target, at, av)


def _emit_bits_to_float(gen, target, at, av):
    """Reinterpret the integer word `av` (C type `at`) as a `target` float or
    double: the one lowering behind `bitcast[...]` and `SIMD[...](from_bits=)`.
    Returns (target, temp)."""
    word = gen._coerce_to_type(at, 'int64_t', av) if hasattr(gen, '_coerce_to_type') else av
    fn = 'mojo_double_from_bits' if gimple_ctypes.TypeLattice.is_double(target) else 'mojo_float_from_bits'
    t = gen._new_temp(target)
    build.assign(gen, f'{t}', f'({target}){fn} ({word})')
    return target, t


def _dtype_arg_name(e):
    """The dtype VALUE spelling a bracket argument names — `DType.float32`,
    the dot-relative `.float32`, or the scalar name `Float32` — or '' when it
    is not a dtype value (an expression, a parameter name)."""
    if isinstance(e, gimple_ctypes.DottedLiteral):
        return _as_str(e.path)
    if isinstance(e, gimple_ctypes.MemberExpr):
        return _as_str(e.member)
    if isinstance(e, gimple_ctypes.IdentExpr):
        return _as_str(e.name)
    return ''


def _dtype_cast_ctype(e, gen=None):
    """C type named by a dtype bracket argument — `DType.int32`, the
    dot-relative `.int32`, or (with GEN) a comptime-bound name whose folded
    value is a dtype — or None when it is anything else (a parameter, an
    expression).

    The comptime-bound arm is the `comptime integral_type = DType.int32`
    then `cast[integral_type]()` / `SIMD[integral_type, 1](...)` shape of the
    stdlib's _ldexp_impl family: the name is not a dtype spelling, it is a
    binding whose folded VALUE is (`gen._comptime_vals` stores the marker
    tuple or its REPR string, which the shared dtype table reads), so the
    lookup goes through `_dtype_token_ctype` on the value, the same table
    the constructor arm reads. A float8 dtype (`mojo.middle.float8_dtype`)
    answers that module's private C type, so a `SIMD`/`Scalar` constructor
    of one carries the dtype rather than erasing to an integer."""
    if isinstance(e, gimple_ctypes.DottedLiteral):
        return gimple_ctypes._dtype_token_ctype(_as_str(e.path))
    if (isinstance(e, gimple_ctypes.MemberExpr)
            and isinstance(e.obj, gimple_ctypes.IdentExpr)
            and _as_str(e.obj.name) == 'DType'):
        return gimple_ctypes._dtype_token_ctype(_as_str(e.member))
    if isinstance(e, gimple_ctypes.IdentExpr) and gen is not None:
        _cv = getattr(gen, '_comptime_vals', None)
        if _cv:
            _v = _cv.get(_as_str(e.name))
            if _v is not None:
                return gimple_ctypes._dtype_token_ctype(_v)
    return None


def _comptime_conforms_to_pred(gen):
    """The conforms_to predicate every comptime fold in this module uses: one
    definition, in emit_infra (`_conforms_to_pred`)."""
    return ginf._conforms_to_pred(gen)


def _comptime_conformance_map(gen) -> dict:
    """The declared conformance map, from emit_infra's single builder. The
    `-> dict` matches emit_infra's own annotation: without it this wrapper's
    return type was inferred as int64_t from the cross-module call, so the
    importers' externs and the body disagreed with the MojoDict * definition."""
    return ginf._comptime_conformance_map(gen)


def _eval_constrained_msg(gen, msg_node, node):
    msg = None
    if msg_node is not None:
        try:
            import mojo.middle.comptime as _comptime_eval
            m = _comptime_eval.eval_const(msg_node, getattr(gen, '_comptime_vals', {}) or {},
                                          conforms_to_pred=_comptime_conforms_to_pred(gen))
            if isinstance(m, str):
                msg = m
            elif m is not None:
                msg = str(m)
        except Exception:
            pass
        if msg is None:
            try:
                mt, mv = gen.lower_expr(msg_node)
                if isinstance(mv, str):
                    s = mv
                    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
                        s = s[1:-1]
                    msg = s
            except Exception:
                pass
    if msg is None:
        msg = 'constraint failed'
    return msg


def _constrained_compile_error(gen, node, msg, cond_node=None):
    if getattr(gen, '_comptime_runtime_depth', 0) > 0:
        gimple_ctypes._debug_note(
            f'constrained false in runtime-degraded comptime-if branch: {msg}')
        return False
    # Poison-pill literal-False guards in struct/custom-self methods are for
    # specialization dispatch or unsupported-path markers; suppress in method
    # bodies to avoid false positives during template/module compilation.
    _in_method = (getattr(gen, '_in_struct_method_body', 0) > 0
                  or getattr(gen, '_in_custom_self_method', 0) > 0)
    if _in_method and cond_node is not None:
        if type(cond_node).__name__ == 'BoolLiteral' and getattr(cond_node, 'value', None) is False:
            gimple_ctypes._debug_note(
                f'constrained[False] suppressed in struct/custom-self method: {msg}')
            return False
    loc = ''
    fn = getattr(gen, '_current_filename', '') or ''
    line = getattr(node, 'line', 0) or 0
    col = getattr(node, 'col', 0) or 0
    if fn and line:
        loc = f'{fn}:{line}:{col}: '
    elif line:
        loc = f'{line}:{col}: '
    raise RuntimeError(f'{loc}constraint failed: {msg}')


def _try_lower_constrained(gen,
                            node: gimple_ctypes.CallExpr) -> tuple:
    """Compile-time diagnostic for `constrained[cond, msg]()` / `constrained(cond, msg)`.

    The Mojo builtin `constrained` is a compile-time check: a provably-false
    condition must fail compilation with a diagnostic. Returns a lowered
    no-op result when handled (condition false -> raises; unknown/true -> no-op),
    or the integer `0` to fall through to normal call lowering.

    The miss sentinel is the INTEGER `0`, and BOTH halves are load-bearing on
    the compiled path. Two callers (this module's `_lower_call` and
    `emit_stmts._gen_stmt_ExprStmt`) test the result with `if result:`, which
    compiles to a plain `result != 0`, so the miss must be the zero WORD:
    `None` became the shared None box (non-zero) in a slot whose other arms
    are tuples, and `()` became a heap MojoList pointer (also non-zero). With
    either, the caller returned BEFORE its `print`/call lowering on every
    statement-position call and the compiled compiler emitted a lone
    `(int64_t)0` for `print(1)` / `len(x)` / `f()` (lldb-measured: both
    `isinstance` checks pass, the callee returns a non-zero word, and
    `_lower_call`/`_gen_print` are never entered).

    The CALLER-side `if cond_node is None:` is gone for the same reason: a
    bare 0 word is not the None box, so that test read every non-constrained
    call as a constrained one, evaluated its `None` condition and returned a
    REAL tuple for it. Detection is now an explicit `_is_constrained` flag set
    only by the name match.
    """
    func = node.func
    cond_node = None
    msg_node = None
    name = None
    _is_constrained = False
    if isinstance(func, gimple_ctypes.SubscriptExpr):
        base = func.obj
        if isinstance(base, gimple_ctypes.IdentExpr):
            name = _as_str(base.name)
        elif isinstance(base, gimple_ctypes.MemberExpr):
            name = _as_str(base.member)
        if name == 'constrained':
            _is_constrained = True
            idx = func.index
            if isinstance(idx, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)):
                elems = list(getattr(idx, 'elements', []) or [])
            else:
                elems = [idx]
            if elems:
                cond_node = elems[0]
            if len(elems) > 1:
                msg_node = elems[1]
    elif isinstance(func, gimple_ctypes.IdentExpr) and _as_str(func.name) == 'constrained':
        # Paren form: constrained(cond, msg)
        _is_constrained = True
        if node.args:
            cond_node = node.args[0]
        if len(node.args) > 1:
            msg_node = node.args[1]
    elif isinstance(func, gimple_ctypes.MemberExpr) and _as_str(func.member) == 'constrained':
        _is_constrained = True
        if node.args:
            cond_node = node.args[0]
        if len(node.args) > 1:
            msg_node = node.args[1]
    if not _is_constrained:
        return 0
    # Only treat as the compile-time builtin when not shadowed by a local.
    if name is None:
        name = 'constrained'
    if gen._locally_binds_name(name):
        return 0
    try:
        import mojo.middle.comptime as _comptime_eval
        cvals = getattr(gen, '_comptime_vals', {}) or {}
        _cpred = _comptime_conforms_to_pred(gen)
        state = _comptime_eval.eval_const_bool_state(cond_node, cvals,
                                                     conforms_to_pred=_cpred)
    except Exception:
        state = None
    if state == 0:  # CONST_FALSE / provably false
        if _constrained_compile_error(gen, node, _eval_constrained_msg(gen, msg_node, node), cond_node) is False:
            return 'int64_t', gen._new_val('int64_t', '0')
    # Unknown or true: constrained has no runtime effect.
    return 'int64_t', gen._new_val('int64_t', '0')


def self_recursive_uninstantiable(gen, func) -> str | None:
    """The base name of a bracketed callee that calls the function being
    compiled with type arguments that cannot be instantiated, else None.

    `self_recursion[i + 1]()` inside `self_recursion` is an infinite loop: the
    argument is not a concrete type, so there is no instantiation to call, and
    stubbing the call would be a silent wrong answer. The decision is made on
    the ARGUMENTS, not the name alone. A name match is a false positive for
    `test[.uint8]()` inside `test_simd` (a different function that shares a
    prefix) and for `SIMD[.uint32, 4](...)` inside a method of `SIMD` (another
    instantiation of the struct, perfectly materializable). A concrete argument
    list is left to the instantiation path, which is what elab_intu's
    `_collect_inner` does for the same shape.

    Both the stub path in `_lower_call` and `_elaborate_generic_call` ask this,
    so the two cannot disagree about which calls are refused."""
    if not (isinstance(func, gimple_ctypes.SubscriptExpr)
            and isinstance(func.obj, gimple_ctypes.IdentExpr)):
        return None
    base = func.obj.name
    # `SIMD[.uint32, Self.length](...)` inside a method of `SIMD` is a struct
    # CONSTRUCTOR, not a function that can recurse. Its name is shared with the
    # enclosing method's prefix (`SIMD_cast`), and its arguments are the
    # method's own unbound parameters while the template body is emitted. The
    # generator registers a generic struct in these tables, so they are the
    # discriminator (func_return_types lists struct methods too, so it is not).
    if (base in getattr(gen, 'struct_field_types', ())
            or base in getattr(gen, '_imported_generic_structs', ())):
        return None
    cfn = getattr(gen, 'current_func_name', None)
    # The enclosing function is either the bare base (`self_recursion`) or its
    # mangled instance (`self_recursion_1_i_1_3`), so both spellings are checked.
    if not cfn or not (base == cfn or cfn.startswith(base + '_')):
        return None
    idx = func.index
    elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]

    def _concrete(e) -> bool:
        # `.uint8` is a DType variant named by its spelling: always concrete.
        if isinstance(e, gimple_ctypes.DottedLiteral):
            return True
        # An expression (`i + 1`), an unsubstituted `Self.x`, or any shape
        # `_type_expr_to_ann` cannot render comes back '' or non-concrete.
        return gimple_exprtypes._is_concrete_type_arg(gen._type_expr_to_ann(e))

    if all(_concrete(e) for e in elems):
        return None
    return base


def _spells_a_string(node) -> bool:
    """Whether an expression contains a string literal, e.g. the intrinsic
    spelling `instruction + " $0, $1;"`. A string-valued comptime expression
    concatenates a fixed spelling; it is not a progressing integer to unfold."""
    if isinstance(node, (gimple_ctypes.StringLiteral,
                         gimple_ctypes.TstringLiteral)):
        return True
    if isinstance(node, gimple_ctypes.BinaryOp):
        return _spells_a_string(node.left) or _spells_a_string(node.right)
    if isinstance(node, gimple_ctypes.UnaryOp):
        return _spells_a_string(node.operand)
    return False


# A bracket argument is a progressing RECURSION index when it is written with
# an arithmetic operator (see _progressing_bracket_arg). Literals, `.dtype`
# variants, containers, calls and type names are fixed comptime values or
# type expressions, not an unfolding index, and keep the stub below. The
# operators here are the ones a never-converging instantiation argument is
# written with: `f[i + 1]`, `f[i * 2]`, `f[(i << 1) | 1]`. Comparisons and
# boolean operators are deliberately absent — a boolean-valued comptime
# expression is fixed once its operands are, not an unfolding index.
_PROGRESSING_BRACKET_OPS = frozenset(
    ('+', '-', '*', '/', '//', '%', '**', '<<', '>>', '&', '|', '^'))


def _is_simple_progression_operand(e) -> bool:
    """Whether `e` is the kind of operand a stepping recursion index is built
    from: a name/literal and arithmetic over them. A CallExpr, SubscriptExpr,
    attribute/type-expression access, or any other non-stepping shape inside
    an arithmetic bracket argument means the value is a fixed comptime
    computation (e.g. `2 * Int(Self.length)`), not an index that advances
    across recursive instantiations (`i + 1`)."""
    if isinstance(e, (gimple_ctypes.IntLiteral, gimple_ctypes.FloatLiteral,
                      gimple_ctypes.BoolLiteral, gimple_ctypes.IdentExpr,
                      gimple_ctypes.DottedLiteral)):
        return True
    if isinstance(e, gimple_ctypes.BinaryOp):
        if _as_str(e.op) not in _PROGRESSING_BRACKET_OPS:
            return False
        return (_is_simple_progression_operand(e.left)
                and _is_simple_progression_operand(e.right))
    if isinstance(e, gimple_ctypes.UnaryOp):
        if _as_str(e.op) not in ('-', '+', '~'):
            return False
        if isinstance(e.operand, (gimple_ctypes.IntLiteral,
                                  gimple_ctypes.FloatLiteral)):
            return True  # a negative literal
        return _is_simple_progression_operand(e.operand)
    return False


def _is_constant_operand(e) -> bool:
    """True for a numeric literal, or a unary sign chain whose innermost operand
    is one. Used by `_progressing_bracket_arg`: a constant of any sign depth is
    a value, never a recursion step."""
    if isinstance(e, (gimple_ctypes.IntLiteral, gimple_ctypes.FloatLiteral)):
        return True
    if isinstance(e, gimple_ctypes.UnaryOp) and _as_str(e.op) in ('-', '+', '~'):
        return _is_constant_operand(e.operand)
    return False


def _progressing_bracket_arg(e) -> bool:
    """Whether one bracket argument at an elaborated call site is the
    progressing RECURSION shape the refusal below exists to catch (`i + 1`),
    rather than a fixed comptime value or a type expression.

    The refusal's subject is an instantiation that would unfold forever
    (`a[i + 1]` -> `b[i + 1]` -> `a[i + 2]` ...), which the comment on the
    refusal states and which this predicate implements. Treating "not a
    concrete type" as the test instead — the shape the first version had —
    refused 23 real stdlib files (measured on master b099ff00): the
    intrinsic-name idiom `llvm_intrinsic["llvm.sin", type_of(x)]`,
    `_llvm_unary_fn["llvm.sqrt"]`, `_truncate[.uint32]`,
    `AHasher[SIMD[.uint64, 4](...)]`, `polynomial_evaluate[[...]]`, and
    `bitcast[T]` for a local `comptime T = _integral_type_of[dtype]()` are
    all fixed comptime VALUES or type expressions, and `_type_expr_to_ann`
    returning '' (or a bare `T`) for them is not evidence of an unbound
    type parameter that can never be instantiated.
    """
    if isinstance(e, gimple_ctypes.BinaryOp):
        if _as_str(e.op) not in _PROGRESSING_BRACKET_OPS:
            return False
        if _spells_a_string(e):
            return False
        return _is_simple_progression_operand(e)
    if isinstance(e, gimple_ctypes.UnaryOp):
        if _as_str(e.op) not in ('-', '+', '~'):
            return False
        if _is_constant_operand(e.operand):
            # A negative literal, or a sign chain over one (`-shift` with
            # shift = -2 substituted is `-(-2)`): fixed values, not arithmetic
            # over a parameter, so not a progression.
            return False
        if _spells_a_string(e):
            return False
        return _is_simple_progression_operand(e)
    return False


def _lower_tuple_box_call(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`__mojo_tuple_box_N(a, b, ...)`: a generator's yielded tuple, boxed slot by
    slot (see mojo/middle/coro.py). A slot whose C value is a string or a double
    is boxed BY ITS C TYPE here, because the yield site cannot always know it: a
    loop target read with `mojo_list_get_str` is a `char *` only at this point,
    and a raw pointer recorded as a word read back as an int."""
    slot_pairs = []
    for a in node.args:
        at, av = gen.lower_expr(a)
        if gimple_ctypes.TypeLattice.is_cstr(at):
            bv = gen._call_expr('int64_t', 'mojo_box_from_str', [('char *', av)])
        elif gimple_ctypes.TypeLattice.is_double(at):
            bv = gen._call_expr('int64_t', 'mojo_box_from_double', [('double', av)])
        elif gen._word_may_be_box(_as_str(av)):
            # Already a tagged box (a loop target read with mojo_list_get_boxed):
            # pass the box itself. Unwrapping it to its bits would drop the kind
            # the tuple records, so a string box read back as an int.
            bv = _as_str(av)
        else:
            bv = gen._to_int64(at, av)
        slot_pairs.append(('int64_t', bv))
    return 'int64_t', gen._call_expr('int64_t', _as_str(node.func.name), slot_pairs)


def _is_default_init_literal(node) -> bool:
    """True for `{}` (or `{field = value}`), Mojo's default-initializer
    spelling in a value position such as `Array[T, N](fill={})`.

    The parser has no node for it: an empty brace literal and a struct
    initializer both arrive as a `DictExpr` with no pairs (see
    `fire_compiler.Parser._parse_dict_or_set`). In an ordinary value
    position that same node lowers to a `MojoDict *`; in a default-initializer
    position it means `T()` for each element, which is the caller's to decide
    because only the caller knows `T`."""
    return isinstance(node, gimple_ctypes.DictExpr) and not node.pairs


def _lc_getattr(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`getattr(obj, name[, default])`.

    One arm of `_lower_call`, which tests the condition and calls this."""
    # `getattr(f, "_cached", None)` where `f` is a free function
    # memoizing a value on itself (see `_func_attrs`'s pre-scan
    # docstring, gen_module Phase 1) — read the real backing global
    # instead of falling through to `_mojo_dispatch_getattr` (a
    # struct-instance reflection helper; `f` boxed as a function
    # pointer has no type tag it recognizes, so it always silently
    # returned a bogus "not found" value — the memoization compiled
    # without error but never actually cached anything).
    _fattrs_g = gen._func_attrs
    if (_fattrs_g and isinstance(node.args[0], gimple_ctypes.IdentExpr)
            and node.args[0].name in _fattrs_g
            and isinstance(node.args[1], gimple_ctypes.StringLiteral)
            and _as_str(node.args[1].value) in _fattrs_g[node.args[0].name]):
        mangled = _fattrs_g[node.args[0].name][_as_str(node.args[1].value)]
        gtype = gen._global_var_types.get(mangled, 'int64_t')
        return gtype, gen._new_val(gtype, mangled)
    # A5: `getattr(s, 'elifs', [])` / `getattr(handler, 'body', None)`
    # on a BOXED AST handle. The generic path below drops the default
    # arg and returns untyped int64_t, so `for _cond, elif_body in
    # getattr(s, 'elifs', []):` saw an opaque int64_t and fell to
    # mojo_unsupported_iter (the codegen's own structural walkers
    # silently skipped every if/else body in the compiled binary).
    # Mirror _lower_MemberExpr's A5 handling: when the attr names an
    # unambiguous struct field, resolve its static C type and read it
    # through the typedef. _mojo_dispatch_getattr returns 0 for a
    # missing/unknown field, so a provided default (the codegen's own
    # defensive `getattr(s, 'elifs', [])` pattern) is substituted.
    # `getattr(x, '__dict__', None)`: `vars(x)` for an object with
    # fields, the default otherwise -- see the `hasattr(x, '__dict__')`
    # note above; no struct has a field of that name to probe.
    if (isinstance(node.args[1], gimple_ctypes.StringLiteral)
            and _as_str(node.args[1].value) == '__dict__'
            and len(node.args) == 3):
        ot, ov = gen.lower_expr(node.args[0])
        vp = gen._new_val('void *', ov if gimple_ctypes.TypeLattice.is_voidp(ot) else f'(void *){ov}')
        gen._asdict_dispatch_needed.add(1)
        _res = gen._new_temp('MojoDict *')
        _isdc = gen._call_expr('int', '_mojo_dispatch_is_dataclass', [('void *', vp)])
        _bb_y = gen._new_bb(); _bb_n = gen._new_bb(); _bb_e = gen._new_bb()
        gen._cond_goto(_isdc, _bb_y, _bb_n)
        gen._emit_label(_bb_y)
        _d = gen._call_expr('MojoDict *', '_mojo_dispatch_asdict', [('void *', vp)])
        gen._copy(f"{_res}", _d)
        gen._goto(_bb_e)
        gen._emit_label(_bb_n)
        _dt, _dv = gen.lower_expr(node.args[2])
        if gimple_ctypes.TypeLattice.is_dict(_dt):
            gen._copy(f"{_res}", _dv)
        else:
            _dvw = gen._to_int64(_dt, _dv)
            _dvp = gen._cast('void *', _dvw)
            gen._cast_into(f"{_res}", 'MojoDict *', _dvp)
        gen._goto(_bb_e)
        gen._emit_label(_bb_e)
        return 'MojoDict *', _res
    if (isinstance(node.args[1], gimple_ctypes.StringLiteral)
            and len(node.args) in (2, 3)):
        # `_as_str`: `node.args[1]` is a boxed MojoList element, so the
        # self-hosted backend types this `.value` read as int64_t. The
        # bits are the real `char *`, but `f'"{_attr}"'` below then
        # formats the POINTER as a quoted decimal and interns it — the
        # generated C gets `_mojo_dispatch_getattr(obj, "40424334336")`
        # (a per-run heap address, invalid, and different every run).
        _attr = _as_str(node.args[1].value)
        # `_known_field_type` resolves `_attr`'s C type ONLY when
        # every struct across the WHOLE-PROGRAM-shared `struct_
        # field_types` that happens to have a field of this bare
        # name agrees on its type — true even when only a SINGLE,
        # totally unrelated struct anywhere in the huge transitive
        # compile happens to define it (see that helper's own
        # docstring, gimple_gen_infra.py). That is sound for the A5
        # idiom this branch was built for (this compiler's OWN self-
        # hosted `getattr(s, 'elifs', [])`-style reads on a boxed AST
        # NODE handle, where `_attr` genuinely does name one of a
        # small, closed set of AST-node field names), but unsound
        # for an arbitrary third-party `getattr(obj, name, default)`
        # call on an opaque receiver with NO relationship at all to
        # whichever struct happens to own that field name elsewhere
        # in the program — common, generic field names like
        # 'buffer'/'raw'/'name' collide easily across a huge stdlib
        # corpus. Confirmed real regression: `Lib/tempfile.py`'s
        # `raw = getattr(file, 'buffer', file)` (file/raw both
        # genuinely opaque `_io.open()` results, no relation to any
        # user struct) picked up SOME unrelated class's own `buffer:
        # String` field's `char *` type purely by name coincidence,
        # mistyping `raw` as `char *` — then `raw.name = name` (a
        # LATER, separate real attribute write) tried a literal `.`
        # member access on that `char *`, a hard GCC "request for
        # member 'name' in something not a structure or union"
        # error. Scoped to this compiler's OWN self-hosted source
        # (the same path-based gate `gen_module`'s `_is_selfhost_
        # file`/`DispatchSolver(allow_assume_all_methods=...)` use)
        # since that's the only place this A5 idiom is meant to
        # fire; every other file falls through to the generic
        # untyped-int64_t path below unchanged (the ONLY behavior
        # this ever had before A5 was added).
        # `_is_selfhost_source_file`, the shared answer to "is the file
        # being compiled one of the compiler's OWN modules" — see its
        # docstring for why the bare `_SELFHOST_DIR` prefix test this
        # replaced was wrong (it answered yes for anything merely under
        # the install directory, so a fixture or a downstream project's
        # subdirectory got this self-host-only type hint, and
        # `_lower_method_call`'s module-qualified-call branch was denied
        # its resolution outright — a silent wrong value whose only
        # trigger was where the file sat).
        _is_selfhost_file = _is_selfhost_source_file(
            getattr(gen, '_current_filename', None))
        _boxed_ft = gen._known_field_type(_attr) if _is_selfhost_file else None
        # OR the receiver's OWN declared field, when the receiver's
        # static type proves which struct it is and that struct really
        # has this field. This is the sound version of the name-keyed
        # lookup above, and it is exactly the evidence
        # `_lower_MemberExpr`'s own `o.x` read uses (see its
        # `_resolved_field` branch) — so `getattr(o, 'x', d)` and `o.x`
        # now agree by construction instead of one of them being right
        # by accident. It also matters MORE than usual right now
        # because a dynamically-set attribute is stored in a real
        # (phantom-minted) field, which the generated
        # `_mojo_getattr_<Struct>` reads back
        # (`strcmp(attr, "x") == 0 ? obj->x : ...`), so the value IS
        # there and only the call site's cast was missing — a
        # string attribute read through `getattr` printed the pointer's
        # decimal. Deliberately NOT the bare `_known_field_type` name
        # lookup, which is unsound for an arbitrary receiver and is why
        # that one is gated on the self-hosted source above.
        _gattr_ot = ''
        _gattr_ov = ''
        if _boxed_ft is None:
            _gattr_ot, _gattr_ov = gen.lower_expr(node.args[0])
            if gimple_ctypes.TypeLattice.ends_in_star(_gattr_ot):
                _gsn = gimple_exprtypes._struct_name_of(_gattr_ot)
                if _gsn in gen.struct_field_types:
                    _boxed_ft = gen.struct_field_types[_gsn].get(_attr)
        if _boxed_ft is not None:
            ot, ov = (_gattr_ot, _gattr_ov) if _gattr_ot else gen.lower_expr(node.args[0])
            if (gimple_ctypes.TypeLattice.is_c_int(ot) or gimple_ctypes.TypeLattice.is_char(ot)):
                ov = gen._cast('int64_t', f"{ov}")
            vp = gen._cast('void *', f"{ov}")
            _nothrow3 = len(node.args) >= 3
            if _nothrow3:
                # `_mojo_dispatch_getattr` RAISES on a miss (its fallback
                # is `mojo_obj_getattr`), so the default below could never
                # win — probe under the runtime's nothrow flag, which
                # makes a miss set `_mojo_getattr_missed` and return 0.
                build.assign(gen, f'_mojo_getattr_missed', f'0')
                build.assign(gen, f'_mojo_getattr_nothrow', f'1')
            raw = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                                  [('void *', vp), ('char *', f'"{_attr}"')])
            if _nothrow3:
                build.assign(gen, f'_mojo_getattr_nothrow', f'0')
                dt, dv = gen.lower_expr(node.args[2])
                if not gimple_ctypes.TypeLattice.is_word(dt):
                    dv = gen._cast('int64_t', f"{dv}")
                _missed = gen._new_val('int', '_mojo_getattr_missed')
                # GIMPLE: the ?: condition must be a _Bool temp (an
                # inline `!=` in the selector is "bogus comparison
                # result type" / "expected ';' before '?'").
                cond = gen._cmp(_missed, '!=', '0')
                raw = gen._new_val('int64_t', f'{cond} ? {dv} : {raw}')
            if gimple_ctypes.TypeLattice.ends_in_star(_boxed_ft):
                t = gen._cast(_boxed_ft, raw)
            else:
                t = gen._new_temp(_boxed_ft)
                gen._cast_into(t, _boxed_ft, raw)
            return _boxed_ft, t
    pairs = [gen.lower_expr(a) for a in node.args[:2]]
    if len(node.args) >= 3:
        # 3-arg `getattr(obj, name, default)` with a NON-literal `name`
        # (the literal case is the A5 branch above). `_mojo_dispatch_
        # getattr`'s fallback (`mojo_obj_getattr`) RAISES AttributeError
        # on a miss, so the default would never win. Probe under the
        # runtime's `_mojo_getattr_nothrow` flag — which makes a miss set
        # `_mojo_getattr_missed` and return 0 instead of raising — then
        # select the caller's default whenever the miss flag is set.
        dt, dv = gen.lower_expr(node.args[2])
        # The RESULT is presented in the DEFAULT's own domain, which is the
        # domain both answers share: a `char *` default makes the whole
        # expression a `char *`. Boxing it as `int64_t` (as this arm used
        # to) means `print` reads it with the numeric path and prints the
        # STRING'S OWN ADDRESS — the miss flag and the default were both
        # already correct in the emitted C, and `_t9 = missed ? dflt :
        # raw` was computed and then formatted with `%ld`. That is the
        # whole of the dynamic-attribute string-read miss (missing cast to
        # the default's domain) — see fix commit
        # residual 2: not a missing ternary, a missing CAST, in the
        # opposite direction from the one that branch was looking for.
        _res = dt if (gimple_ctypes.TypeLattice.is_cstr(dt) or gimple_ctypes.TypeLattice.is_double(dt)) else 'int64_t'
        if not gimple_ctypes.TypeLattice.is_word(_res):
            raw_dt = dv
        else:
            raw_dt = dv if gimple_ctypes.TypeLattice.is_word(dt) else gen._cast('int64_t', f"{dv}")
        build.assign(gen, f'_mojo_getattr_missed', f'0')
        build.assign(gen, f'_mojo_getattr_nothrow', f'1')
        raw = gen._call_expr('int64_t', '_mojo_dispatch_getattr', pairs)
        build.assign(gen, f'_mojo_getattr_nothrow', f'0')
        _missed = gen._new_val('int', '_mojo_getattr_missed')
        cond = gen._cmp(_missed, '!=', '0')
        if gimple_ctypes.TypeLattice.is_word(_res):
            _gres = gen._new_val('int64_t', f'{cond} ? {raw_dt} : {raw}')
            # An untyped attribute read: a word of unknown kind (see
            # `_dyn_word_vals`), exactly like `obj.<untyped member>`.
            gen._word_mark_dyn(_gres)
            return 'int64_t', _gres
        # `raw` is the dispatch's own int64_t word; in a `char *` result it
        # is either a borrowed string pointer (a hit) or 0 (the miss, which
        # the conditional never selects).
        hit = gen._cast(_res, raw)
        return _res, gen._new_val(_res, f'{cond} ? {raw_dt} : {hit}')
    _gw = gen._call_expr('int64_t', '_mojo_dispatch_getattr', pairs)
    gen._word_mark_dyn(_gw)   # see the identical note above
    return 'int64_t', _gw


def _lc_sum(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`sum(x)` and `sum(x, start)`: the second argument is added to the total
    (it was a gcc "too many arguments" error). A float start, or a float
    total, makes the result a double.

    The single-argument form follows.

    One arm of `_lower_call`, which tests the condition and calls this."""
    rt, rv = _lc_sum_one(gen, node)
    if len(node.args) < 2:
        return rt, rv
    st, sv = gen.lower_expr(node.args[1])
    if rt in gimple_ctypes._FLOAT_TYPES or st in gimple_ctypes._FLOAT_TYPES:
        a = gen._cast('double', rv if rt in gimple_ctypes._FLOAT_TYPES
                      else gen._to_int64(rt, rv))
        b = gen._cast('double', sv if st in gimple_ctypes._FLOAT_TYPES
                      else gen._to_int64(st, sv))
        return 'double', gen._binop('double', f"{a}", '+', f"{b}")
    return 'int64_t', gen._binop('int64_t', gen._to_int64(rt, rv), '+', gen._to_int64(st, sv))


def _lc_sum_one(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """The total of `sum(x)`'s first argument."""
    at, av = gen.lower_expr(node.args[0])
    _refuse_namedtuple_tuple_use(gen, at, 'calling sum on')
    # `sum(a_dict)`/`sum(a_set)` of numbers is real Python, and even a
    # genuinely-untyped boxed handle deserves the same runtime guard —
    # DESIGN.html R1/R5, shares _materialize_as_list. mojo_sum/_double
    # themselves unconditionally reinterpret their arg as MojoList* at
    # the C level with NO dispatch of their own, so without this a
    # MojoDict*/MojoSet* argument was reinterpreted as a list header
    # (the exact R2-violation shape) rather than just an ad-hoc cast
    # in this codegen.
    if gimple_ctypes.TypeLattice.is_bytes(at):
        # Iterating `bytes` yields its INTEGERS, so this is a sum of
        # byte values. Materializing it as a list first would WORK but
        # allocate a container to throw away; before this case existed
        # the argument was reinterpreted as a MojoList* — the exact
        # R2-violation shape the comment above names — so `sum(b'abc')`
        # summed whatever the bytes header's first words happened to be
        # and printed a heap-pointer decimal where CPython prints 294.
        return 'int64_t', gen._call_expr('int64_t', 'mojo_bytes_sum', [('MojoBytes *', av)])
    if not gimple_ctypes.TypeLattice.is_list(at):
        av = gen._materialize_as_list(at, av)
        at = 'MojoList *'
    _esum = gimple_ctypes._elem_stored(gen, av)
    if gimple_ctypes.TypeLattice.is_double(_esum):
        acast = av if gimple_ctypes.TypeLattice.is_voidp(at) else gen._cast('void *', f"{av}")
        return 'double', gen._call_expr('double', 'mojo_sum_double', [('void *', acast)])
    if (gimple_ctypes.TypeLattice.is_word(_esum)
            or _esum is None
            or gen._word_has_slot_kinds(_as_str(av))):
        # An element kind that is a run-time fact (an untyped `list` parameter,
        # a mixed literal): add each slot by its OWN kind. A double slot summed
        # through `mojo_sum` contributed its IEEE-754 bits (`average([2.5, 0])`
        # printed 2e18, flow/23_mixed_int_float); the answer is a word, marked
        # dynamic so print and arithmetic ask its kind.
        acast = av if gimple_ctypes.TypeLattice.is_voidp(at) else gen._cast('void *', f"{av}")
        _sw = gen._call_expr('int64_t', 'mojo_sum_word', [('void *', acast)])
        gen._word_mark_dyn(_sw)
        return 'int64_t', _sw
    acast = av if gimple_ctypes.TypeLattice.is_voidp(at) else gen._cast('void *', f"{av}")
    return 'int64_t', gen._call_expr('int64_t', 'mojo_sum', [('void *', acast)])


def _lc_hash(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`hash(x)`.

    One arm of `_lower_call`, which tests the condition and calls this."""
    ht, hv = gen.lower_expr(node.args[0])
    if gimple_ctypes.TypeLattice.is_int_word_or_bool(ht):
        return 'int64_t', gen._to_int64(ht, hv)
    if (gimple_ctypes.TypeLattice.is_str(ht) or gimple_ctypes.TypeLattice.is_cstr(ht)):
        hv = gen._stringify_value(ht, hv) if not gimple_ctypes.TypeLattice.is_cstr(ht) else hv
        return 'int64_t', gen._call_expr('int64_t', 'mojo_hash_str', [('char *', hv)])
    _sn_hash = gimple_exprtypes._struct_name_of(ht) if isinstance(ht, str) and gimple_ctypes.TypeLattice.ends_in_star(ht) else ''
    if _sn_hash and '__hash__' in gen._struct_method_names.get(_sn_hash, ()):
        _csym = None
        for _cand in (gen._struct_method_csym(_sn_hash, '__hash__', ''),
                      f'{_sn_hash}___hash__',
                      f'{_sn_hash}__hash__'):
            if (_cand in gen.func_return_types
                    or _cand in gen.func_param_types
                    or _cand in getattr(gen, '_KNOWN_SIGS', {})):
                _csym = _cand
                break
        if _csym is None:
            _csym = gen._struct_method_csym(_sn_hash, '__hash__', '')
        _params = gen.func_param_types.get(_csym) or gen.func_param_types.get(f'{_sn_hash}___hash__') or []
        # hasher-based __hash__(self, hasher)
        if len(_params) >= 2:
            _hv = gen._call_expr('int64_t', 'mojo_hasher_new', [])
            gen._emit_call('void', '', _csym, [(ht, hv), ('int64_t', _hv)])
            return 'int64_t', gen._call_expr('int64_t', 'mojo_hasher_finish', [('int64_t', _hv)])
    return 'int64_t', gen._call_expr('int64_t', 'mojo_hash', [('int64_t', gen._to_int64(ht, hv))])


def _lc_bytearray_ctor(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`bytearray(...)` with up to three arguments.

    One arm of `_lower_call`, which tests the condition and calls this."""
    if len(node.args) == 0:
        return 'MojoBytes *', gen._rt_call('MojoBytes *', 'mojo_bytearray_new', [])
    at, av = gen.lower_expr(node.args[0])
    for _extra in node.args[1:]:
        gen.lower_expr(_extra)
    if gimple_ctypes.TypeLattice.is_bytes(at):
        _b = gen._call_expr('MojoBytes *', 'mojo_bytearray_copy', [('MojoBytes *', av)])
    elif gimple_ctypes.TypeLattice.is_memoryview(at):
        _b = gen._call_expr('MojoBytes *', 'mojo_memoryview_tobytes',
                            [('MojoMemoryView *', av)])
    elif (gimple_ctypes.TypeLattice.is_str(at) or gimple_ctypes.TypeLattice.is_cstr(at)):
        sv = av if gimple_ctypes.TypeLattice.is_cstr(at) else gen._stringify_value(at, av)
        enc = gen._new_val('char *', gen._intern_string('utf-8'))
        err = gen._new_val('char *', gen._intern_string('strict'))
        _b = gen._call_expr('MojoBytes *', 'mojo_bytes_from_str',
                            [('char *', sv), ('char *', enc), ('char *', err)])
    elif (gimple_ctypes.TypeLattice.is_voidp(at) or gimple_ctypes.TypeLattice.is_set(at) or gimple_ctypes.TypeLattice.is_dict(at) or gimple_ctypes.TypeLattice.is_list(at)):
        # `bytearray(a_dict)`/`bytearray(a_set)` of ints - same real
        # Python shape as bytes() above.
        lv = gen._materialize_as_list(at, av)
        _b = gen._call_expr('MojoBytes *', 'mojo_bytes_from_list',
                            [('MojoList *', lv)])
    else:
        nv = gen._to_int64(at, av)
        _b = gen._call_expr('MojoBytes *', 'mojo_bytes_zeros', [('int64_t', nv)])
    return 'MojoBytes *', gen._call_expr(
        'MojoBytes *', 'mojo_bytearray_mark', [('MojoBytes *', _b)])


def _python_repr_text(text: str) -> str:
    """CPython's `repr()` of a str for the characters a C string cannot
    carry (only the NUL is handled specially by the caller; the rest of the
    literal repr stays on the runtime path).

    The quote choice and the escapes are CPython's own rule: single quotes
    unless the text contains a single quote and no double quote; backslash,
    the quote, `\n`/`\r`/`\t` and every other non-printable ASCII byte are
    escaped, the last group as a hex escape."""
    _q = '"' if ("'" in text and '"' not in text) else "'"
    _out = [_q]
    for _ch in text:
        if _ch == '\\':
            _out.append('\\\\')
        elif _ch == _q:
            _out.append('\\' + _ch)
        elif _ch == '\n':
            _out.append('\\n')
        elif _ch == '\r':
            _out.append('\\r')
        elif _ch == '\t':
            _out.append('\\t')
        elif _ch < ' ' or _ch == '\x7f':
            _out.append('\\x%02x' % ord(_ch))
        else:
            _out.append(_ch)
    _out.append(_q)
    return ''.join(_out)


def _lc_bytes_ctor(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`bytes(...)` with up to three arguments.

    One arm of `_lower_call`, which tests the condition and calls this."""
    if len(node.args) == 0:
        return 'MojoBytes *', gen._rt_call('MojoBytes *', 'mojo_bytes_empty', [])
    at, av = gen.lower_expr(node.args[0])
    for _extra in node.args[1:]:
        gen.lower_expr(_extra)
    if gen._bytes_subclass_of(at):
        # `bytes(<X(bytes) instance>)` -> a plain copy of its payload.
        av = gen._new_val('MojoBytes *', f"{av}->_data")
        at = 'MojoBytes *'
    if gimple_ctypes.TypeLattice.is_bytes(at):
        # A real independent copy: the arg may be a bytearray (same C
        # type), and `bytes(ba)` must not alias its mutable buffer.
        return 'MojoBytes *', gen._call_expr(
            'MojoBytes *', 'mojo_bytes_copy', [('MojoBytes *', av)])
    if gimple_ctypes.TypeLattice.is_memoryview(at):
        return 'MojoBytes *', gen._call_expr(
            'MojoBytes *', 'mojo_memoryview_tobytes', [('MojoMemoryView *', av)])
    if (gimple_ctypes.TypeLattice.is_str(at) or gimple_ctypes.TypeLattice.is_cstr(at)):
        sv = av if gimple_ctypes.TypeLattice.is_cstr(at) else gen._stringify_value(at, av)
        enc = gen._new_val('char *', gen._intern_string('utf-8'))
        err = gen._new_val('char *', gen._intern_string('strict'))
        return 'MojoBytes *', gen._call_expr(
            'MojoBytes *', 'mojo_bytes_from_str',
            [('char *', sv), ('char *', enc), ('char *', err)])
    if (gimple_ctypes.TypeLattice.is_voidp(at) or gimple_ctypes.TypeLattice.is_set(at) or gimple_ctypes.TypeLattice.is_dict(at) or gimple_ctypes.TypeLattice.is_list(at)):
        # `bytes(a_dict)`/`bytes(a_set)` of ints is real Python (an
        # iterable of ints is a valid bytes() source; a dict's own
        # iteration yields its keys) — DESIGN.html R1/R5, shares
        # _materialize_as_list with the tuple/list-unpack sites.
        lv = gen._materialize_as_list(at, av)
        return 'MojoBytes *', gen._call_expr(
            'MojoBytes *', 'mojo_bytes_from_list', [('MojoList *', lv)])
    # int / bool / other scalar -> zero-filled bytes of that length
    nv = gen._to_int64(at, av)
    return 'MojoBytes *', gen._call_expr(
        'MojoBytes *', 'mojo_bytes_zeros', [('int64_t', nv)])


def _lc_iter(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`iter(x)` with one argument.

    One arm of `_lower_call`, which tests the condition and calls this."""
    # `iter(<in-TU iterator struct local>)` is NOT identity: real Mojo
    # calls x.__iter__(), and for the lifted iterator family the ref
    # overload's spliced body is exactly `return self.copy()` (family
    # convention, measured in all five wrappers). The identity model
    # was a measured aliasing bug (test_cycle_iterator_protocol:
    # `it2 = iter(it)` shared it's cursor — next(it)=1, then
    # next(it2)=2, expected 1). Lower it as the protocol copy (the
    # same branch `.copy()` takes for in-TU structs: alloc + copy
    # ctor, or the deep fieldwise copy). Every other argument shape
    # keeps the historical identity.
    if isinstance(node.args[0], gimple_ctypes.IdentExpr):
        _argt, _ = gen.lower_expr(node.args[0])
        _arg_sn = (gimple_exprtypes._struct_name_of(_argt)
                   if isinstance(_argt, str) and gimple_ctypes.TypeLattice.ends_in_star(_argt)
                   else None)
        if (_arg_sn and _arg_sn in
                getattr(gen, '_intu_prereg_structs', ())):
            return gen._lower_method_call(gimple_ctypes.CallExpr(
                func=gimple_ctypes.MemberExpr(
                    obj=node.args[0], member='copy',
                    line=getattr(node, 'line', 0)),
                args=[], kwargs=[],
                line=getattr(node, 'line', 0)))
    return gen.lower_expr(node.args[0])


def _lc_reversed(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`reversed(x)` with one argument.

    One arm of `_lower_call`, which tests the condition and calls this."""
    # Only intercept `reversed(x)` when the name does NOT resolve to a real
    # (user/stdlib) `reversed` free function — the real stdlib
    # `std/builtin/reversed.mojo` defines overloads that call
    # `value.__reversed__()`, and those (plus `reversed(range(...))`,
    # `reversed(<deque>)`, `reversed(<Span>)`, ...) must keep routing to
    # the generic call path. This builtin lowering is for the
    # do_imports=False / no-prelude case (e.g. the zipfile probe:
    # `reversed(sorted(self.filelist, ...))`) where `reversed` is
    # otherwise an unresolved stub producing a silently-dropped loop.
    #
    # The argument's STATIC type is deliberately not part of this gate.
    # It used to be, and that is what made the named offender in
    # FORMAL.md §11.2 real: an unannotated parameter lowers to a boxed
    # `int64_t`, so `_quick_type` answered `int64_t`, the gate closed,
    # and the call fell to `BUILTIN_VALUE_MAP`'s `mojo_reversed` —
    # a `('void *', ['void *'])` identity stub. `for x in
    # reversed(scopes)` then iterated a `void *` this backend can only
    # refuse, so the loop ran zero times (emit_funcs.py's
    # `_in_any_import_frame` had to be rewritten to avoid `reversed`
    # for exactly this reason).
    #
    # The static-type test was also redundant: the guards above it —
    # the ones that stop a real user/stdlib `reversed` from being
    # hijacked — are the actual precondition, and
    # `_lower_builtin_reversed` handles every argument shape itself,
    # including (as of the boxed arm below) the one this gate used to
    # exclude.
    return gen._lower_builtin_reversed(node)


def _lc_next_word_receiver(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`next(word[, default])`: the receiver is an untyped word, stepped at run time.

    One arm of `_lower_call`, which tests the condition and calls this."""
    # A WORD receiver (`next(iterator, *default)` in the interpreter's own `_mojo_next`):
    # stepped at run time when the word is a generator handle the run time knows.
    _w_t, _w_v = gen.lower_expr(node.args[0])
    # `void *` is an opaque handle, a word like `int64_t`: the compiled
    # compiler infers `iterator` in `_mojo_next(iterator, *default)` that
    # way from its call sites (the Python reference infers int64_t), and the
    # refusal below then rejected the interpreter's own next() wrapper.
    if gimple_ctypes.TypeLattice.is_int_word_or_voidp(_w_t) and not isinstance(
            node.args[0], (gimple_ctypes.ListExpr, gimple_ctypes.DictExpr)):
        _hasd = gen._new_val('int', '0')
        _dw = gen._new_val('int64_t', '0')
        if len(node.args) == 2:
            _a1 = node.args[1]
            if isinstance(_a1, gimple_ctypes.UnaryOp) and _a1.op == '*':
                # `*default`: a (possibly empty) tuple holding the default
                _dt, _dv = gen.lower_expr(_a1.operand)
                _dl = gen._coerce_to_type(_dt, 'MojoList *', _dv) if not gimple_ctypes.TypeLattice.is_list(_dt) else _dv
                _n = gen._call_expr('int64_t', 'mojo_list_len', [('MojoList *', _dl)])
                _zero = gen._new_val('int64_t', '0')
                _nz = gen._cmp(_n, '>', f"{_zero}")
                _hasd = gen._cast('int', _nz)
                _first = gen._call_expr('int64_t', 'mojo_list_get_int',
                                        [('MojoList *', _dl), ('int64_t', _zero)])
                _dw = _first
            else:
                _hasd = gen._new_val('int', '1')
                _dt2, _dv2 = gen.lower_expr(_a1)
                _dw = gen._to_int64(_dt2, _dv2)
        _nr = gen._call_expr('int64_t', 'mojo_next_word',
                             [('int64_t', gen._to_int64(_w_t, _w_v)), ('int', _hasd),
                              ('int64_t', _dw)])
        gen._word_mark_dyn(_nr)
        return 'int64_t', _nr
    _shape = 'next(%s)' % (
        type(node.args[0]).__name__
        if len(node.args) == 1
        else '%s, default' % (type(node.args[0]).__name__,))
    # The receiver's C TYPE is the load-bearing half of this message and
    # was missing: "no lowering for next(IdentExpr)" says the shape is
    # unsupported, when the actual question is always "why did the
    # receiver not type as a struct?". `int64_t` there means the value
    # came from an un-elaborated imported generic (see
    # the user-iterator next() bug (doc deleted in db724c4d6)),
    # which is a different bug with a different fix than an unsupported
    # shape. Re-lowering here is safe precisely because every branch
    # above that lowers the receiver has already returned by now.
    _rt_shape = ''
    try:
        _rt_shape = gen._get_actual_type(*gen.lower_expr(node.args[0])) or '?'
    except Exception:
        _rt_shape = '?'
    # The EMITTING FUNCTION is the other half of the load-bearing context:
    # the same receiver type is a call-site bug in a test TU and a
    # definition-site generic-method-erasure bug in the home TU, and the
    # fix differs — "which function was being lowered" was missing from
    # this message, so the two were indistinguishable from the sweep log.
    _fn_ctx = ' in function `%s`' % gen.current_func_name \
        if getattr(gen, 'current_func_name', None) else ''
    raise RuntimeError(
        f"cannot compile module: `next(...)` on {_shape} "
        f"(receiver typed `{_rt_shape}`){_fn_ctx} has no lowering "
        f"in this codegen — every fall-through here emitted a call to a "
        f"`next` symbol that does not exist, which fails at LINK rather "
        f"than here. Supported: next(<MojoGenerator*>), "
        f"next(<list-iterator local>), next(<generator expression>), "
        f"next(iter(<set|list>)), and the 2-arg `<default>` form of each. "
        f"Iterate the value with a `for` loop, or pass an explicit "
        f"default.")


def _lc_next_struct_protocol(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str] | None:
    """`next(x)` where `x` is a struct that defines `__next__`.

    One arm of `_lower_call`, which tests the condition and calls this."""
    # `next(self._inner)` — the BY-VALUE struct-FIELD receiver (part 4:
    # product's spliced `_Product2.__next__` does `next(self._inner_a)`
    # on its `var _inner_a: Self.IteratorTypeA` field). The pointer path
    # below cannot see it (its ctype carries no `*`), and the ordinary
    # MemberExpr lowering would COPY the field into a temp — calling
    # `__next__` on that copy would advance a throwaway, never the
    # field. So the receiver is emitted as the lvalue itself
    # (`&(obj->field)`), which the `mut self` `__next__` mutates in
    # place. Only an IDENT obj is accepted: lowering a non-ident obj
    # (a call) twice would double-emit the call, and no measured shape
    # has one — it falls through to the refusal below, which names the
    # shape. The field must be an in-TU struct type known to
    # struct_field_types; otherwise this is not the field-receiver shape
    # and the ordinary path decides (and refuses).
    _arg0 = node.args[0]
    if (isinstance(_arg0, gimple_ctypes.MemberExpr)
            and isinstance(getattr(_arg0, 'obj', None),
                           gimple_ctypes.IdentExpr)):
        _obj_t, _obj_v = gen.lower_expr(_arg0.obj)
        _obj_t = gen._get_actual_type(_obj_t, _obj_v)
        if _obj_t is not None and gimple_ctypes.TypeLattice.ends_in_star(_obj_t):
            _osn = gimple_exprtypes._struct_name_of(_obj_t)
            _ofields = gen.struct_field_types.get(_osn, {})
            _ftype = _ofields.get(_arg0.member)
            if _ftype in gen.struct_field_types:
                _fld = gimple_ctypes._safe_field(_arg0.member)
                _nfn = gen._struct_method_csym(_ftype, '__next__', '')
                if _nfn in gen.func_return_types:
                    _nvct = gen.func_return_types[_nfn]
                    if gimple_ctypes.TypeLattice.is_void(_nvct):
                        _nvct = 'int64_t'
                    _lval = f'{_obj_v}->{_fld}'
                    return _nvct, gen._call_expr(
                        _nvct, _nfn, [(f'{_ftype} *', f'&{_lval}')])
    _recv_t, _recv_v = gen.lower_expr(node.args[0])
    _recv_t = gen._get_actual_type(_recv_t, _recv_v)
    _rbase = _struct_ptr_name(gen, _recv_t)
    if _rbase:
        # `gen._struct_method_csym`, the tree's ONE composer for a struct
        # method's C name, not an f-string `{Struct}___{method}__` spelled
        # out again: the hand-written form omits the home-module qualifier,
        # so `from mod import Struct` + `next(obj)` emitted a call to the
        # BARE name — "implicit declaration of function 'It___next__'; did
        # you mean 'itmod_It___next__'?" — which gcc's implicit-int
        # fallback then made an `int`, so the call returned a pointer's
        # bits as a value. `_gen_for_struct_iter` had the identical defect
        # on all three of its symbols; see its own comment.
        _rnext = gen._struct_method_csym(_rbase, '__next__', '')
        # `__iter__` may hand back a DIFFERENT iterator type; the
        # for-loop path resolves that, so this must too, or `next()` and
        # `for` would advance different objects.
        _ritr = gen._struct_method_csym(_rbase, '__iter__', '')
        # An OVERLOADED `__iter__` is not callable under the bare name, so
        # it cannot say which iterator type `__iter__` hands back — which is
        # the same guard `emit_loops._gen_for_struct_iter` applies, for the
        # same measured reason (see its comment). Keeping the receiver's own
        # type is the correct answer for every `std/iter` iterator.
        if (_ritr in gen.func_return_types
                and (_rbase, '__iter__') not in gen._ambiguous_struct_methods):
            _rit = gen.func_return_types[_ritr]
            _rnext_base = _struct_ptr_name(gen, _rit)
            if _rnext_base:
                _rnext = gen._struct_method_csym(
                    _rnext_base, '__next__', '')
        if _rnext in gen.func_return_types:
            return _lower_next_struct_iter(
                gen, node, _recv_t, _recv_v, _rnext)
    return None


def _lc_next_with_default(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str] | None:
    """`next(it, default)` on a generator or a list iterator.

    One arm of `_lower_call`, which tests the condition and calls this."""
    at, av = gen.lower_expr(node.args[0])
    at = gen._get_actual_type(at, av)
    if gimple_ctypes.TypeLattice.is_generator(at):
        api = gen._generator_var_api.get(av)
        if api is not None:
            base, vct = api['base'], api['value_ctype']
            resumed = gen._rt_call('_Bool', f"{base}_resume", [f"{av}"])
            result = gen._new_temp(vct)
            bb_ok = gen._new_bb(); bb_exhausted = gen._new_bb(); bb_merge = gen._new_bb()
            gen._cond_goto(resumed, bb_ok, bb_exhausted)
            gen._emit_label(bb_ok)
            ok_val = gen._rt_call(vct, f"{base}_value", [f"{av}"])
            if api.get('boxed_container'):
                gen._word_mark_boxed_container(ok_val)
            gen._safe_coerce_emit(vct, vct, ok_val, result)
            gen._goto(bb_merge)
            gen._emit_label(bb_exhausted)
            # `default` is only evaluated on the exhausted branch —
            # real Python semantics (a non-trivial default expr must
            # not run when the iterator actually yields a value).
            if api.get('mixed_slots') and gimple_ctypes.TypeLattice.is_word(vct):
                # A tagged-word generator: the default is itself a word
                # of its own kind, so `next(it, None)` / `next(it, 1.5)`
                # render as their values, not as a coerced int.
                dw = _tagged_word_value(gen, node.args[1])
                gen._safe_coerce_emit('int64_t', vct, dw, result)
            else:
                dt, dv = gen.lower_expr(node.args[1])
                gen._safe_coerce_emit(dt, vct, dv, result)
            gen._goto(bb_merge)
            gen._emit_label(bb_merge)
            if api.get('boxed_container'):
                gen._word_mark_boxed_container(result)
            if api.get('mixed_slots') and gimple_ctypes.TypeLattice.is_word(vct):
                gen._word_mark_boxed(result)       # a tagged word: rendered by kind
                gen._word_mark_tagged(result)
            return vct, result
    return None


#: Bit width of the scalar Mojo types an llvm_intrinsic's type argument may name.
_INTRINSIC_TYPE_WIDTH = {
    'Int8': 8, 'UInt8': 8, 'Int16': 16, 'UInt16': 16, 'Int32': 32, 'UInt32': 32,
    'Int64': 64, 'UInt64': 64, 'Int': 64, 'UInt': 64,
    'int8_t': 8, 'uint8_t': 8, 'int16_t': 16, 'uint16_t': 16,
    'int32_t': 32, 'uint32_t': 32, 'int64_t': 64, 'uint64_t': 64,
}
#: The C-type width used when the type argument does not name a scalar.
_CTYPE_WIDTH = _INTRINSIC_TYPE_WIDTH


def _intrinsic_width(gen, type_expr, arg_ctype) -> int | None:
    """The bit width an integer intrinsic works at: from its type argument when
    that names a scalar (`Int32`, `DType.int32` is not a width and is refused),
    else from the first argument's C type. None when neither is known."""
    try:
        ann = _as_str(gen._type_expr_to_ann(type_expr))
    except Exception:
        ann = ''
    if ann in _INTRINSIC_TYPE_WIDTH:
        return _INTRINSIC_TYPE_WIDTH[ann]
    return _CTYPE_WIDTH.get(_as_str(arg_ctype))


def _lower_llvm_intrinsic(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`llvm_intrinsic["llvm.name", Type, ...](args)` on the CPU.

    The stdlib writes its bit and math primitives this way, and this path used to
    fall through to the generic indirect-call stub, which emitted 0: a silent wrong
    answer (`rotate_bits_right[2](104)` printed 0, not 26). Each intrinsic that has a
    CPU lowering here is implemented; any other name is REFUSED with a diagnostic, so
    no call can compute 0 silently. The GPU-only intrinsics are refused the same way.
    """
    idx = node.func.index
    elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
    if not elems or not isinstance(elems[0], gimple_ctypes.StringLiteral):
        return _trap_unsupported_intrinsic(gen, "<non-literal name>")
    name = _as_str(elems[0].value)
    pairs = [gen.lower_expr(a) for a in node.args]
    if name in ('llvm.fshl', 'llvm.fshr', 'llvm.ctpop', 'llvm.ctlz', 'llvm.cttz',
                'llvm.bswap', 'llvm.usub.sat'):
        if not pairs:
            raise RuntimeError(f"{name}: no operands")
        width = _intrinsic_width(gen, elems[1] if len(elems) > 1 else None, pairs[0][0])
        if width is None:
            return _trap_unsupported_intrinsic(gen, name + " (bit width unknown)")
        ops = [('int64_t', gen._to_int64(t, v)) for t, v in pairs]
        if name in ('llvm.fshl', 'llvm.fshr'):
            if len(ops) != 3:
                raise RuntimeError(f"{name}: expects three operands")
            fn = 'mojo_fshl' if name == 'llvm.fshl' else 'mojo_fshr'
            return 'int64_t', gen._call_expr('int64_t', fn, ops + [('int64_t', str(width))])
        if name == 'llvm.usub.sat':
            if len(ops) != 2:
                raise RuntimeError(f"{name}: expects two operands")
            return 'int64_t', gen._call_expr('int64_t', 'mojo_usub_sat',
                                             ops + [('int64_t', str(width))])
        fn = {'llvm.ctpop': 'mojo_ctpop', 'llvm.ctlz': 'mojo_ctlz',
              'llvm.cttz': 'mojo_cttz', 'llvm.bswap': 'mojo_bswap'}[name]
        return 'int64_t', gen._call_expr('int64_t', fn, ops[:1] + [('int64_t', str(width))])
    if name == 'llvm.expect' and pairs:
        return pairs[0]
    if name == 'llvm.assume':
        return 'int64_t', '0'
    return _trap_unsupported_intrinsic(gen, name)


def _trap_unsupported_intrinsic(gen, name: str) -> tuple[str, str]:
    """An intrinsic with no CPU lowering. The call TRAPS when it is reached (a
    message naming it, exit nonzero) instead of yielding a value: the compiled
    stdlib contains GPU intrinsics in code the CPU never runs, so this cannot be
    a compile-time refusal, and it cannot be a silent 0 either. The value after
    the trap is the integer word the call has always produced, which is what the
    surrounding C was written against (a struct- or pointer-typed result here
    breaks the callers that take the word)."""
    gen._rt_void('mojo_unsupported_intrinsic', ['"' + name.replace('"', '') + '"'])
    t = gen._new_temp('int64_t')
    gen._cast_into(t, 'int64_t', '0')
    return 'int64_t', t


def _lc_non_ident_callee(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """A callee that is not a plain name: the result of a call, a subscript, a lambda, ...

    One arm of `_lower_call`, which tests the condition and calls this."""
    # Calling the RESULT of a call expression directly —
    # `factory()(5)`, `make_adder2(100)(2)`, `pick(1)(x)` — where the
    # inner call returns a first-class callable VALUE. Previously
    # stubbed to 0 (silently wrong; returned 0 instead of calling).
    # Dispatch on the inner value's type exactly like an ordinary
    # identifier-backed call: a `MojoBoundMethod *` (a capturing
    # closure / bound method bundle) re-supplies its env via
    # mojo_bound_method_call_N; a bare function pointer
    # (`void *`/int64_t-boxed, a non-capturing closure or free fn)
    # goes through mojo_fnptr_call_N.
    # ONLY a CallExpr callee (a genuine chained call) and a
    # LambdaExpr callee (an immediately-invoked lambda — a real
    # runtime callable value) are value-lowered here. A
    # SubscriptExpr callee is handled further down, after the generic
    # bracket-argument case it shares a node type with.
    if isinstance(node.func, (gimple_ctypes.CallExpr, gimple_ctypes.LambdaExpr)):
        _callee_t, _callee_v = gen.lower_expr(node.func)
        if gimple_ctypes.TypeLattice.is_bound_method(_callee_t):
            # `factory()(...)` where the factory returns a capturing
            # closure: its return type rides on the CallExpr node, the
            # same way the bare-pointer arm below reads it.
            return gen._lower_bound_method_call_value(
                _callee_v, node, getattr(node.func, '_callable_ret', 'int64_t'))
        if gimple_ctypes.TypeLattice.is_voidp(_callee_t) or gimple_ctypes.TypeLattice.is_int_word_or_bool(_callee_t):
            # `factory()(...)`, where the factory returns a callable: the
            # callee's own return type rides on its CallExpr node (see
            # `lower_expr`'s own comment) because the result has already
            # been cast into `_callee_v` by the time this runs, so no
            # value-keyed table can still match it.
            return gen._lower_fnptr_call_value(
                _callee_t, _callee_v, node,
                getattr(node.func, '_callable_ret', 'int64_t'))
    # `SomeGeneric[ExplicitArg](args)` where SomeGeneric ALSO has
    # implicit/inferred bracket params this elaborator can't bind
    # (e.g. std.python.numpy.from_numpy_array[mut, //, dtype,
    # origin] — only `dtype` is ever passed explicitly; `mut`/
    # `origin` are inferred from the argument's own lifetime, which
    # this codegen has no model for) never reaches
    # _elaborate_generic_call's success path and falls all the way
    # here. Stubbing to a bare int64_t 0 (below) is fine on its
    # own, but a caller doing `for x in from_numpy_array(...):`
    # then hits _gen_for_iter's boxed-dict/list runtime-dispatch
    # fallback (the ONLY thing an opaque int64_t can mean there),
    # which unconditionally declares the loop var `char *` (the
    # dict-key type) — a hard C type error once the loop body uses
    # it as anything else (`total: Float64 ... total += value`,
    # real, in stdlib's test_numpy.mojo). Reading just the callee's
    # OWN `-> ReturnType:` annotation and resolving its outer
    # container shape (Span/List/Dict/Set) lets the stub return a
    # well-typed NULL of the right pointer kind instead — the for
    # loop then correctly takes the "no iterator protocol" path
    # and drops the loop body (still functionally a stub, but one
    # that compiles) rather than colliding types.
    #
    # BEFORE the runtime-subscript value-lowering below, deliberately:
    # this is the ONE SubscriptExpr callee that is a comptime bracket
    # argument rather than a runtime value read, and
    # `_static_generic_return_ctype` is what tells the two apart — it
    # answers only for a base NAME this compile recorded as an IMPORTED
    # GENERIC (`Scalar`, `from_numpy_array`, ...). The other order
    # would reintroduce the math.mojo `Scalar[x.dtype](...)` miscompile
    # the comment above records.
    if isinstance(node.func, gimple_ctypes.SubscriptExpr) and isinstance(node.func.obj, gimple_ctypes.IdentExpr):
        _static_ct = gen._static_generic_return_ctype(node.func.obj.name)
        if _static_ct is not None:
            for a in node.args: gen.lower_expr(a)
            t = gen._new_val(_static_ct, f'({_static_ct})0')
            gimple_ctypes._debug_note('un-elaboratable generic call statically-typed stub',
                        (node.func.obj.name, _static_ct))
            return _static_ct, t
    # `rebind_var[T](x)` is the IDENTITY in this C representation. The
    # monomorphizer already rewrites exactly this spelling to `x`
    # (monomorphize.py: `rebind_var\[[^\]]*\]\((...)\)` -> `\1`), so the
    # emit side must agree, and it did not: the call fell through to the
    # catch-all below, which returns integer 0 and DISCARDS the argument.
    # Measured on std/itertools/itertools.mojo: `_Product3.__next__` emitted
    # `_t1 = (int64_t)0;  /* indirect call via SubscriptExpr */` and returned
    # it, so the whole `_flatten(next(self._inner))` call vanished --
    # `_flatten` and `forget_deinit` occurred ZERO times in that module's C.
    # A POSITIVE test on the base NAME is right here: `rebind_var` is a
    # builtin, never a container a callable was recorded being stored into,
    # so unlike the runtime-subscript arm below it needs no type-table
    # discriminator.
    if (isinstance(node.func, gimple_ctypes.SubscriptExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and _as_str(node.func.obj.name) == 'rebind_var'
            and len(node.args) == 1):
        return gen.lower_expr(node.args[0])
    # The OTHER SubscriptExpr callee: a RUNTIME subscript read of a
    # callable held as a first-class value — `d['k'](2, 3)`, a name-keyed
    # dispatch table. This was lumped in with the generic case above and
    # stubbed to 0, a SILENT wrong answer with exit 0 for a shape common
    # enough that anything relying on it is already broken.
    #
    # What is left of the discriminator is a POSITIVE test, and it has to
    # be one: this container is one a callable was actually recorded
    # being stored into (see `note_container_callable_ret`). A negative test
    # ("the base looks like a container") is not enough, and finding that
    # out cost a real regression — `re`'s own `_RE.finditer(src)` reaches
    # this branch with a TUPLE index and a base whose actual type is a
    # plain `int64_t`, and value-lowering it emitted the finditer result
    # into the wrong place in the generator's C++, which then failed at
    # RUNTIME with `dyld: symbol not found in flat namespace
    # '_std_memory___init___is_trivially_copyable'`. A speculatively
    # lowered callee is the real hazard, independent of the test: lowering
    # has side effects (it emits statements and allocates temps), so
    # probing with `gen.lower_expr` and then discarding the result emits
    # the same code twice. Hence the base is read from the type TABLES by
    # name and never lowered on this path.
    #
    # A base that is not a plain Name (`a[i]['k']()`, `self.d['k']()`)
    # keeps the old stub: there is nothing cheap and side-effect-free to
    # read its type from, and guessing is what this bug was.
    if (isinstance(node.func, gimple_ctypes.SubscriptExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and (node.func.obj.name in gen._container_callable_ret
                 or node.func.obj.name in gen._global_container_callable_ret
                 # A module-level container that may have had a callable
                 # appended to it inside some other function (e.g. a nested
                 # `def` stored in a global list) is not in either table --
                 # the store happened in a different scope. Its subscript
                 # read is still a potential first-class callable, and the
                 # runtime helper dispatches on the value's actual tag, so
                 # attempt the call instead of stubbing it to 0.
                 or node.func.obj.name in getattr(gen, '_global_var_types', {})
                 # A LOCAL list/tuple of callables — `ops = make_ops();
                 # ops[1](-1)`, where `make_ops` returns three nested defs
                 # (funcs/35) — is the same first-class callee read. The
                 # store that put the closures in it happened inside the
                 # CALLEE, so no store-site table here names the local. A
                 # local whose static type really IS `MojoList *` is
                 # distinguishable from the `re._RE.finditer(src)` shape the
                 # paragraph above warns about: there the base is a bare
                 # int64_t word whose real kind is not a container, and
                 # lowering it speculatively duplicated a generator's call.
                 # Subscripting a real list cannot be that mistake; the
                 # element arrives as the int64_t word every closure is
                 # stored as, and `mojo_fnptr_call_N` dispatches its bound
                 # method.
                 or gimple_ctypes.TypeLattice.is_list(
                     _elem_name(gen.var_types.get(node.func.obj.name))))):
        _callee_t, _callee_v = gen.lower_expr(node.func)
        if gimple_ctypes.TypeLattice.is_bound_method(_callee_t):
            return gen._lower_bound_method_call_value(_callee_v, node)
        if gimple_ctypes.TypeLattice.is_voidp(_callee_t) or gimple_ctypes.TypeLattice.is_int_word_or_bool(_callee_t):
            # A dict's own value type is a single slot, so what the
            # callables stored in it were recorded as is usable only when
            # it is UNANIMOUS, which is the same "unanimity or nothing"
            # rule every other inference in this file follows — and it is
            # enforced at the store (see `note_container_callable_ret`), which
            # records '' once a second distinct return type appears. A
            # dict holding callables of different return types therefore
            # keeps the int64_t answer, i.e. exactly the behaviour before
            # any of this existed.
            #
            # `or 'int64_t'` also covers a dict that was never recorded
            # at all. It used to be `next(iter(_seen))` over a set of
            # every stored type, and THAT is what the self-host closure
            # could not compile: `gen._container_callable_ret` is set by
            # attribute assignment, so it has no StructDef `type_ann`,
            # its `.get()` came back `int64_t` rather than `MojoSet *`,
            # and `next(...)` matched no lowering at all — it emitted a
            # call to a `next` symbol that does not exist, so
            # `fire.py --dump-full` compiled clean and then failed at
            # `ld: undefined _next` out of this very function.
            _vt = gen._container_callable_ret.get(node.func.obj.name)
            if _vt is None:
                # A dict held in a MODULE GLOBAL, read from `_toplevel`.
                # `_reset_func`'s seed excludes any name this function
                # binds itself, and `_toplevel` binds every module-level
                # name by definition — so only the never-reset
                # whole-program table can answer here. Same two-table
                # shape as `_lower_fnptr_call`'s global callee lookup.
                _vt = gen._global_container_callable_ret.get(node.func.obj.name)
            # A LITERAL key names ONE dict entry, and its callable's return
            # type was recorded at the store (the container-wide rule forgets
            # every entry once two return kinds appear; funcs/08's table of
            # lambdas has five). This is the specific answer, so it wins.
            _kidxn = getattr(node.func, 'index', None)
            if isinstance(_kidxn, gimple_ctypes.StringLiteral):
                _kvt = ((getattr(gen, '_dict_key_callable_ret', None) or {}).get(
                    (_as_str(node.func.obj.name),
                     _as_str(getattr(_kidxn, 'value', '')))))
                if _kvt:
                    _vt = _kvt
            if not _vt:
                _vt = 'int64_t'
            # Stage 5c: a container holding a callable whose lifted body
            # returns a scalar beside None. Mark the element VALUE so
            # `_lower_fnptr_call_value` marks the call result a tagged word
            # (`ops[3](7, 0)` -> None, not 0).
            if (getattr(gen, '_container_callable_tagged', None) or {}).get(
                    node.func.obj.name):
                gen._callable_tagged.add(_as_str(_callee_v))
            return gen._lower_fnptr_call_value(_callee_t, _callee_v, node, _vt)
    if isinstance(node.func, gimple_ctypes.SubscriptExpr):
        # A bracket-parametrized call to a function that needs
        # link-mode specialisation (comptime parameters bound at
        # call site) — the single-TU path has no mechanism for
        # this, so refusing loudly is the correct answer (see
        # bugs/CODEGEN_bracket_call_to_a_runtime_paramless_function_
        # is_a_zero.md). Returning 0 was a silent wrong answer.
        #
        # The refusal is OWNERSHIP-scoped, though: it fires only for a
        # callee THIS translation unit defines itself (in
        # func_return_types, not in imported_symbols) — the measured
        # shape, `def a[T: Int](): ...; a[7]()`, where the compiler
        # owns the callee, knows it has a comptime parameter, and
        # simply has no single-TU specialisation, so a loud refusal is
        # the honest answer (pinned by
        # test_comptime_bracket_params.py::test_paramless_function_
        # bracket_refused_in_single_tu). A name that crosses the module
        # boundary (`size_of` from std.sys, `SIMD`/`Array` from
        # std.collections, `llvm_intrinsic`, `alloc`, `global_constant`,
        # ...) does NOT refuse: the single-TU module-boundary discipline
        # for imported symbols is forward declaration + zero stub, and
        # link mode is what resolves the real symbol. Refusing there
        # instead took 180 of the 610 stdlib modules down at once
        # (measured 2026-10-27: every one of the failures was this
        # catch-all raising on an imported name — `count * size_of
        # [type]()` at std/memory/memory.mojo:149, `Array[Byte,
        # CONTAINER_SIZE](fill=...)` at
        # _parsing_numbers/parsing_floats.mojo:127 — each of which the
        # pre-refusal build emitted as the stub below, byte for byte).
        # A non-plain-Name base (`a[i]['k']()`) has no ownership answer
        # either, and keeps the stub. A base that is a GENERIC STRUCT —
        # local or imported (`SIMD` inside std/simd.mojo itself, `Bar`
        # in test_some.mojo, `StringDict`, `TakesStringLiteral`,
        # `_fdopen`): the constructor dispatch above already tried the
        # struct elaboration and bailed (a type arg it will not guess,
        # e.g. a keyword-bound `foo=Foo[4]()`), and the pre-refusal
        # build stubbed those bail-outs too; rejecting them instead
        # left exactly these six modules red. Struct bases are in
        # _imported_generic_structs either way (a same-file struct is
        # registered under its own filename, see
        # _register_imported_generic_structs), which the condition
        # above uses to keep the stub.
        if (isinstance(node.func.obj, gimple_ctypes.IdentExpr)
                and node.func.obj.name in gen.func_return_types
                # A name with a generic DECLARATION is not "owned" by the
                # plain overload that happens to share it: a bracketed call
                # really names the generic, and when that generic cannot be
                # instantiated here the pre-existing disposition is the stub
                # below, not a refusal (the generic itself was stripped from
                # `func_return_types` before plain overloads were kept).
                and node.func.obj.name not in getattr(
                    gen, '_local_generic_func_names', ())
                and node.func.obj.name not in gen.imported_symbols
                and node.func.obj.name not in gen._imported_generic_structs
                # ...but only when the callee really IS this TU's generic
                # template. A module may declare a PLAIN function beside a
                # same-named generic one (std/sys/info.mojo's
                # `is_amd_gpu()` / `is_amd_gpu[arch: StaticString]()`), and
                # the plain def puts the bare name in `func_return_types`
                # without making `is_amd_gpu[arch]()` an instantiable
                # local generic. Those bracket calls (inside the module's
                # own `comptime for` target queries) have always lowered to
                # the stub below; refusing them turned a compiling module
                # into a hard failure. The measured refusal case —
                # `def a[T: Int]()` with NO plain sibling — is unchanged.
                and node.func.obj.name not in getattr(
                    gen, '_local_plain_func_names', ())):
            _base_name = node.func.obj.name
            raise RuntimeError(
                f"cannot compile module: a bracketed call {_base_name}[...]() "
                f"needs link-mode specialisation, which this build does not do")
    # Declined elaboration of a bracketed call to this module's own generic:
    # the same refusal, for the calls elaboration did not take.
    _refuse_in_process_bracket_call(gen, node)
    # A SELF-RECURSIVE generic call (`self_recursion[i + 1]()` inside the
    # monomorphized `self_recursion`) cannot be materialized, and stubbing
    # it to 0 (below) would be a silent wrong answer. Refuse loudly.
    _rec = self_recursive_uninstantiable(gen, node.func)
    if _rec is not None:
        raise RuntimeError(
            f"cannot compile module: self recursive call to "
            f"{_rec!r} will cause an infinite loop")
    # Inside a concrete (elaborated) instantiation, a bracketed generic
    # call whose bracket argument is a PROGRESSING expression over the
    # instantiation's own comptime parameters is a MUTUAL or unbounded
    # recursion: it cannot be materialized, and stubbing it would be a
    # silent wrong answer (a partial answer, not a diagnostic). Refuse it.
    # The predicate is deliberately narrower than "not a concrete type"
    # (which refused 23 real stdlib files — see _progressing_bracket_arg):
    # fixed comptime values, string spellings and type expressions the
    # renderer cannot spell keep the documented module-boundary stub.
    if (getattr(gen, '_is_elaborated_instantiation', False)
            and isinstance(node.func, gimple_ctypes.SubscriptExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)):
        _g = node.func.obj.name
        # A struct CONSTRUCTOR cannot recurse — its bracket arguments are
        # its own type/value parameters, not another instantiation of
        # itself — and a non-concrete one was stubbed before this refusal
        # existed. Same discriminator as self_recursive_uninstantiable,
        # plus `_struct_bases` for a struct whose elaborated layout is not
        # registered yet.
        _is_struct_ctor = (_g in getattr(gen, 'struct_field_types', ())
                           or _g in getattr(gen, '_imported_generic_structs', ())
                           or _g in getattr(gen, '_struct_bases', ()))
        _ix = node.func.index
        _el = _ix.elements if isinstance(_ix, gimple_ctypes.TupleExpr) else [_ix]
        if not _is_struct_ctor and any(
                _progressing_bracket_arg(e) for e in _el):
            raise RuntimeError(
                f"cannot materialize instantiation of generic {_g!r}: "
                f"its bracket arguments advance without converging, "
                f"which would cause infinite recursion")
    _bc = _lower_bitcast_call(gen, node)
    if _bc is not None:
        return _bc
    gimple_ctypes._debug_note('indirect call stubbed', type(node.func).__name__)
    t = gen._new_temp('int64_t')
    build.assign(gen, f'{t}', f'(int64_t)0', f'  /* indirect call via {type(node.func).__name__} */')
    return 'int64_t', t


def _lc_pointer_ctor_to_kwarg(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str] | None:
    """`UnsafePointer(to=x)` and the other pointer wrappers called with no positional argument.

    One arm of `_lower_call`, which tests the condition and calls this."""
    _to_kwargs = getattr(node, 'kwargs', None) or []
    # Explicit index loop, NOT `next((v for k, v in _to_kwargs if k ==
    # 'to'), None)`: the genexpr's 2-tuple unpack boxes both slots to
    # int64_t self-hosted, so `k == 'to'` never matched and `_to_expr`
    # stayed None — `UnsafePointer(to=value)` then fell through to the
    # null-pointer branch (`_t2 = (uint64_t *)0;` instead of `&value`;
    # repro: std/test/memory/uninit_check/test_uninit_check_float64_poison).
    _to_expr = None
    for _ki in range(len(_to_kwargs)):
        _kp = _to_kwargs[_ki]
        if _as_str(_kp[0]) == 'to':
            _to_expr = _kp[1]
            break
    if _to_expr is not None:
        # A bare-identifier `to=` target is ALWAYS already in
        # `_addressed_locals` by this point — `_seed_addressed_locals`
        # pre-scans the WHOLE function body for every such call before
        # any statement compiles (see its own docstring for why this
        # must be a whole-body pre-pass, not marked lazily here at the
        # call site). Resolved DIRECTLY to its raw C variable,
        # bypassing `_lower_IdentExpr`'s own materialize-through-a-
        # fresh-temp handling for that name (needed for ORDINARY value
        # reads of an addressed local, see that branch's own
        # docstring): taking `x`'s address needs `x`'s own identity,
        # not the address of a throwaway temp holding a copy of its
        # value at some other read site — a real, hand-hit segfault
        # from a naive first version of this fix that only bypassed
        # materialization for a name's SECOND `to=` occurrence.
        _is_ident = isinstance(_to_expr, gimple_ctypes.IdentExpr)
        _tname = ''
        if _is_ident:
            _tname = _as_str(_as_ident_node(_to_expr).name)
        # `Pointer(to=p[unsafe_offset=n])` / `Pointer(to=p[])`: the `to=`
        # argument DESIGNATES an lvalue, so its address is the element's
        # address — not a value load, and not the honest NULL an
        # unaddressable temp gets below. std's `Span.as_ref` is
        # `Self._PointerType(to=self._data[unsafe_offset=0])`, which used to
        # lower to `(int64_t *)0`: every span's `as_ref` was NULL, so the
        # sort that starts `span.as_ref()` read and wrote nothing.
        if isinstance(_to_expr, gimple_ctypes.SubscriptExpr):
            _ot_e, _ov_e = gen.lower_expr(_to_expr.obj)
            _pe = gmp._pointer_element_address(gen, _to_expr, _ot_e, _ov_e)
            if _pe is not None:
                return _pe[0], _pe[1]
        # A name this closure CAPTURES BY VALUE lives in its environment, not in a C
        # local of this function: its address is the address of the env field. The
        # bare name here is `&base` with no `base` in scope (a nested def's
        # `Pointer(to=outer_local)`; test_variadic's `make_elem_ptr`).
        if _is_ident and gen._env_param and _tname in gen._captures:
            _cap_t = _as_str(gen._captures.get(_tname) or 'int64_t')
            if not gimple_ctypes.TypeLattice.ends_in_star(_cap_t):
                _fld = gimple_ctypes._c_field_name(_tname)
                _ptr_ct = f'{_cap_t} *'
                return _ptr_ct, gen._new_val(_ptr_ct, f'&{gen._env_param}->{_fld}')
        if _is_ident and _tname in gen._addressed_locals and not (
                gen._env_param and _tname in gen._captures):
            # A CAPTURE is excluded: its storage is the closure environment's
            # field, so `gen._c_names` has no entry for the bare name and the
            # `.get(..., tname)` fallback emitted an UNDECLARED identifier
            # (`_t14 = a2;` in test_variadic's `make_elem_ptr`, whose `a2` is
            # `_env->a2`). A captured POINTER falls through to
            # `gen.lower_expr`, which answers the env field; a captured
            # scalar was already answered as `&_env->field` above.
            at = gen._type_of(_tname)
            av = gen._c_names.get(_tname, _tname)
        else:
            at, av = gen.lower_expr(_to_expr)
        if gimple_ctypes.TypeLattice.ends_in_star(at):
            # `to=` names a struct-typed local/param/field: this
            # codegen already erases `SomeStruct`-typed values straight
            # to `SomeStruct *` (BUG-2026-030 — see _lower_pointer_ctor's
            # own docstring), so the value in hand IS already "the
            # address of the struct" — no separate address-of needed.
            return at, av
        # Scalar `to=`: need the real address of the C variable backing
        # it. Only a genuine declared local/parameter (not an arbitrary
        # expression's throwaway temp) is safely addressable this way.
        # NOT `_scalar_arg_is_addressable_local` (BUG-2026-016's
        # out-parameter-aliasing check): that helper excludes any name
        # tracked in `_actual_types`/`_global_var_types` because ITS
        # narrower purpose is telling an opaque-pointer-boxed-as-
        # int64_t handle apart from a genuine numeric local when `at
        # == 'int64_t'` — irrelevant here, since a struct/container
        # pointer already returned via the `at.endswith(' *')` branch
        # above, so reaching this point means `at` is ALREADY a
        # concrete non-pointer scalar ctype (uint64_t, double, …).
        # Reusing that helper wholesale rejected every well-typed
        # scalar PARAMETER whose ctype isn't literally 'int64_t' (ANY
        # UInt64/Float64/Int32/… parameter gets registered into
        # `_actual_types` purely so OTHER dispatch sites can recover
        # its real type — see the param-registration comment in
        # gimple_gen_funcs.py — which made `_scalar_arg_is_addressable_
        # local` treat it as a suspected disguised pointer and silently
        # fall through to the null-pointer branch below instead —
        # confirmed via std/sys/_amdgpu.mojo's `hsa_signal_add(sig:
        # UInt64, ...)`, `UnsafePointer(to=sig)`).
        if isinstance(_to_expr, gimple_ctypes.IdentExpr) and gen._addressable_to_target(at, av):
            # `-fgimple` rejects a stack local's address being taken
            # ANYWHERE in the function if that same local is also
            # cast-assigned or directly `return`ed/read-raw elsewhere
            # in the SAME function ("non-register as LHS of unary
            # operation" / "invalid operand in return statement" —
            # the identical restriction `_seed_mut_captured_local_
            # types` documents and works around by heap-boxing for
            # the `{mut}`-capture case). `_seed_addressed_locals`
            # already pre-registered this name in `_addressed_locals`
            # before this function's body started compiling, so
            # `_lower_IdentExpr` materializes every OTHER read of it
            # (before or after this statement) through a fresh
            # register temp instead of handing back the now-
            # addressable variable directly — sidesteps the
            # restriction for the realistic "take address, mutate via
            # callee, then read/return" idiom this constructor shape
            # exists for, without needing this local's ctype known
            # ahead of its own VarDecl (infeasible in general for an
            # unannotated `var result = Self()` — see bugs/CODEGEN_
            # unsafepointer_to_kwarg_dropped.md).
            ptr_ctype = f'{at} *'
            return ptr_ctype, gen._new_val(ptr_ctype, f'&{av}')
        # Not a directly-addressable lvalue (e.g. a call-result temp) —
        # an honest null pointer rather than aliasing dead storage.
        ptr_ctype = f'{at} *'
        return ptr_ctype, gen._new_val(ptr_ctype, f'({ptr_ctype})0')
    return None


def _is_function_ctype(ctype: str) -> bool:
    """Check if a C type represents a function pointer (e.g., function-typed comptime param)."""
    return ctype.endswith('(*)') or '(*' in ctype

def _is_type_ctype(ctype: str) -> bool:
    """Check if a C type represents a type parameter (like DType)."""
    return gimple_ctypes.TypeLattice.is_type_param(ctype)

def _is_function_value(node, gen) -> bool:
    """Check if a bracket argument AST node is a function value."""
    if isinstance(node, gimple_ctypes.IdentExpr):
        name = node.name
        # Check if it's a locally bound function
        if name in gen._comptime_vals:
            return True
        # Check if it's a known function
        if name in gen.func_return_types:
            return True
    if isinstance(node, gimple_ctypes.MemberExpr):
        # Could be a method reference like `obj.method`
        return True
    return False

def _is_type_value(node, gen) -> bool:
    """Check if a bracket argument AST node is a type value."""
    if isinstance(node, gimple_ctypes.IdentExpr):
        name = node.name
        # Check if it's a known type name
        if name in gen.struct_field_types:
            return True
        if name in gimple_ctypes._TYPE_MAP:
            return True
    if isinstance(node, gimple_ctypes.MemberExpr):
        if isinstance(node.obj, gimple_ctypes.IdentExpr):
            # Could be `DType.float32` or similar
            if node.obj.name in ('DType', 'dtype'):
                return True
    return False


def _lc_generic_method_call(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`obj.method[T](...)`: a method call with explicit type arguments.

    One arm of `_lower_call`, which tests the condition and calls this."""
    method_name = node.func.obj.member
    extra_args = []
    # Resolve the receiver's struct name cheaply (no side effects —
    # _quick_type is a pure lookup) so the (struct_name, method_name)
    # key can't cross-contaminate an unrelated struct's same-named
    # method (see _method_threaded_comptime_params' docstring for
    # why struct-name-blind keying is unsafe: std/builtin/
    # variadics.mojo's VariadicList.consume_elements — an ordinary,
    # non-generic method — vs. the unrelated VariadicPack.
    # consume_elements[elt_handler: def[idx: Int](...)]).
    _recv_ct = gen._quick_type(node.func.obj.obj)
    _struct_name = _recv_ct[:-2] if gimple_ctypes.TypeLattice.ends_in_star(_recv_ct) else _recv_ct
    orders_by_oid = gen._method_comptime_param_order.get((_struct_name, method_name))
    idx = node.func.index
    # Keyword-form bracket arguments
    _bracket_attrs = getattr(node.func, 'attrs', None) or []
    _kw_bracket = {nm: val for nm, val in _bracket_attrs if nm is not None}
    if _bracket_attrs:
        elems = [val for nm, val in _bracket_attrs if nm is None]
    else:
        elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
    # Special case: if there's exactly one bracket argument and it's a subscript
    # expression with multiple type arguments, and the target method expects
    # multiple comptime parameters, unpack the inner type arguments.
    # This handles patterns like `def_py_init[_raising_py_init_wrapper[T, init_func]]()`
    # where the inner subscript has multiple type args that should be forwarded
    # as separate bracket arguments to the outer method.
    if (len(elems) == 1 and isinstance(elems[0], gimple_ctypes.SubscriptExpr)
            and orders_by_oid):
        _inner_sub = elems[0]
        _inner_idx = _inner_sub.index
        _inner_elems = _inner_idx.elements if isinstance(_inner_idx, gimple_ctypes.TupleExpr) else [_inner_idx]
        # Check if any candidate expects multiple bracket params
        _multi_param = any(len(order) > 1 for order in orders_by_oid.values())
        if _multi_param and len(_inner_elems) > 1:
            # Use the inner type arguments as the bracket arguments
            elems = _inner_elems
    if orders_by_oid:
        # Which sibling overload does this call site's bracket-
        # argument COUNT match?
        _candidates = [oid for oid, order in orders_by_oid.items()
                       if len(order) == len(elems) + len(_kw_bracket)]
        if len(_candidates) == 1:
            oid = _candidates[0]
            order = orders_by_oid[oid]
            threaded = gen._method_threaded_comptime_params.get((_struct_name, method_name), {}).get(oid, [])
            for i, cp_name in enumerate(order):
                if cp_name not in threaded:
                    continue
                _arg = _kw_bracket.get(cp_name)
                if _arg is None and i < len(elems):
                    _arg = elems[i]
                if _arg is not None and _arg not in extra_args:
                    extra_args.append(_arg)
            # Fallback: check method signature directly for function-typed params
            # (threaded list may be empty for monomorphized structs)
            _key = gmp._gmm_sms_key(_struct_name, method_name)
            _signatures = gen._struct_method_signatures.get(_key, [])
            for _s in _signatures:
                if _as_str(_s.get('overload_id', '')) == oid:
                    _param_ctypes = _s.get('param_ctypes', [])
                    _param_names = _s.get('param_names', [])
                    _n_bracket = len(elems) + len(_kw_bracket)
                    for i, cp_name in enumerate(order):
                        if i < _n_bracket and i < len(_param_ctypes):
                            _param_ctype = _param_ctypes[i]
                            if _is_function_ctype(_param_ctype):
                                # This is a function-typed comptime param, forward the bracket arg
                                if i < len(elems):
                                    _arg = elems[i]
                                    if _arg is not None and _arg not in extra_args:
                                        extra_args.append(_arg)
                    break
        elif len(_candidates) > 1:
            # Multiple overloads with same bracket arg count — try to
            # disambiguate by matching bracket argument kinds to parameter
            # types (e.g. function-typed params vs type params vs values).
            _key = gmp._gmm_sms_key(_struct_name, method_name)
            _signatures = gen._struct_method_signatures.get(_key, [])
            # Get comptime param info for this method
            _comptime_order = gen._method_comptime_param_order.get((_struct_name, method_name), {}).get(_candidates[0], []) if _candidates else []
            _threaded_func = gen._method_threaded_comptime_params.get((_struct_name, method_name), {})
            _best_oid = None
            _best_score = -1
            for _oid in _candidates:
                # Find signature for this overload
                _sig = None
                for _s in _signatures:
                    if _as_str(_s.get('overload_id', '')) == _oid:
                        _sig = _s
                        break
                if _sig is None:
                    continue
                _param_ctypes = _sig.get('param_ctypes', [])
                # Get comptime param order for this specific overload
                _comptime_order = gen._method_comptime_param_order.get((_struct_name, method_name), {}).get(_oid, [])
                _threaded = _threaded_func.get(_oid, [])
                _n_bracket = len(elems) + len(_kw_bracket)
                _score = 0
                for i, _elem in enumerate(elems):
                    if i < _n_bracket:
                        # This is a comptime bracket parameter
                        if i < len(_comptime_order):
                            _cp_name = _comptime_order[i]
                            if _cp_name in _threaded:
                                # Function-typed comptime param
                                if _is_function_value(_elem, gen):
                                    _score += 10
                                else:
                                    _score += 1
                            else:
                                # Type parameter
                                if _is_type_value(_elem, gen):
                                    _score += 10
                                else:
                                    _score += 1
                        else:
                            # No comptime param info — weak match
                            _score += 1
                    elif i < len(_param_ctypes):
                        # Runtime parameter
                        _param_ctype = _param_ctypes[i]
                        if _is_function_ctype(_param_ctype):
                            if _is_function_value(_elem, gen):
                                _score += 10
                        elif _is_type_ctype(_param_ctype):
                            if _is_type_value(_elem, gen):
                                _score += 10
                        else:
                            _score += 1
                # Also score keyword bracket args
                for _kn, _kv in _kw_bracket.items():
                    # Check if it's a comptime param
                    if _kn in _comptime_order:
                        _kn_idx = _comptime_order.index(_kn)
                        if _kn in _threaded:
                            if _is_function_value(_kv, gen):
                                _score += 10
                            else:
                                _score += 1
                        else:
                            if _is_type_value(_kv, gen):
                                _score += 10
                            else:
                                _score += 1
                    else:
                        # Runtime kwarg
                        try:
                            _param_idx = _sig.get('param_names', []).index(_kn)
                            if _param_idx < len(_param_ctypes):
                                _param_ctype = _param_ctypes[_param_idx]
                                if _is_function_ctype(_param_ctype) and _is_function_value(_kv, gen):
                                    _score += 10
                                elif _is_type_ctype(_param_ctype) and _is_type_value(_kv, gen):
                                    _score += 10
                                else:
                                    _score += 1
                        except ValueError:
                            pass
                if _score > _best_score:
                    _best_score = _score
                    _best_oid = _oid
            if _best_oid is not None:
                oid = _best_oid
                order = orders_by_oid[oid]
                threaded = gen._method_threaded_comptime_params.get((_struct_name, method_name), {}).get(oid, [])
                for i, cp_name in enumerate(order):
                    if cp_name not in threaded:
                        continue
                    _arg = _kw_bracket.get(cp_name)
                    if _arg is None and i < len(elems):
                        _arg = elems[i]
                    if _arg is not None and _arg not in extra_args:
                        extra_args.append(_arg)
    if method_name in ('to_endian', 'from_endian', 'as_bytes', 'from_bytes'):
        for _e in elems:
            if _e in extra_args:
                continue
            try:
                _s = str(_e)
                sl = _s.lower()
                if 'big' in sl and 'little' not in sl:
                    extra_args.append(_e)
                    continue
                if '.big' in sl:
                    extra_args.append(_e)
                    continue
            except Exception:
                pass
            try:
                from fire_compiler import MemberExpr, IdentExpr
                if isinstance(_e, MemberExpr) and getattr(_e, 'member', '') == 'big':
                    extra_args.append(_e)
                    continue
                if isinstance(_e, IdentExpr) and getattr(_e, 'name', '') == 'big':
                    extra_args.append(_e)
                    continue
            except Exception:
                pass
        for _kn, _kv in _kw_bracket.items():
            if _kv in extra_args:
                continue
            try:
                _s = str(_kv)
                sl = _s.lower()
                if 'big' in sl and 'little' not in sl:
                    extra_args.append(_kv)
                    continue
                if '.big' in sl:
                    extra_args.append(_kv)
                    continue
            except Exception:
                pass
            try:
                from fire_compiler import MemberExpr, IdentExpr
                if isinstance(_kv, MemberExpr) and getattr(_kv, 'member', '') == 'big':
                    extra_args.append(_kv)
                    continue
                if isinstance(_kv, IdentExpr) and getattr(_kv, 'name', '') == 'big':
                    extra_args.append(_kv)
                    continue
            except Exception:
                pass
    # `x.cast[DType.int32]()` / `x.cast[.int32]()` on a plain scalar: convert
    # to the named dtype's C type. The generic method path below echoed the
    # receiver back with its OWN type, so the cast was a no-op and the
    # result kept the source width — which then chose the wrong overload
    # (`readfirstlane(id.cast[.int32]())` picked the pointer overload and
    # passed a uint64 as `int64_t *`). Only a statically scalar receiver and
    # a dtype that resolves to a fixed C type; anything else (SIMD, a
    # dtype that is a parameter) keeps the old path.
    if (method_name == 'cast' and not node.args and not extra_args
            and len(elems) == 1 and not _kw_bracket
            and _recv_ct in _CAST_SCALAR_CTYPES):
        # GEN so a comptime-bound target (`cast[integral_type]()` for
        # `comptime integral_type = DType.int32`) resolves to its folded
        # dtype rather than echoing the receiver.
        _cast_target = _dtype_cast_ctype(elems[0], gen)
        if _cast_target is not None:
            _cot, _cov = gen.lower_expr(node.func.obj.obj)
            if _cot == _cast_target:
                return _cot, _cov
            return _cast_target, gen._new_val(
                _cast_target, gen._coerce_to_type(_cot, _cast_target, _cov))
    inner = gimple_ctypes.CallExpr(func=node.func.obj, args=list(node.args) + extra_args,
                     kwargs=getattr(node, 'kwargs', []), line=getattr(node, 'line', 0))
    return gen._lower_method_call(inner)


def _lc_pointer_bitcast(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str] | None:
    """`ptr.bitcast[T]()` / `ptr.unsafe_ptr_cast[T]()` on a raw pointer receiver.

    One arm of `_lower_call`, which tests the condition and calls this."""
    # `ptr.bitcast[T]()` / `ptr.unsafe_ptr_cast[T]()` on a raw
    # UnsafePointer/Pointer/OwnedPointer/ArcPointer receiver — a
    # genuine pointer REINTERPRET, not a no-op. The generic
    # SubscriptExpr+MemberExpr routing just below this (shared with
    # ordinary struct methods' comptime bracket-parameter threading)
    # always stripped the bracket type entirely before forwarding to
    # `_lower_method_call`/`_lower_pointer_method` (whose own
    # `bitcast` case never saw it and could only pass the value
    # through UNCHANGED, keeping the receiver's OWN ctype) — wrong
    # whenever the receiver isn't already the requested type: e.g.
    # `UnsafePointer(to=sig).bitcast[UnsafePointer[SomeStruct]]()`
    # kept the ORIGINAL scalar pointer's ctype, so a later `[0].field`
    # dereference on the (wrongly still-scalar-pointer) result
    # mismatched (std/sys/_amdgpu.mojo's `hsa_signal_add`) — invisible
    # before `UnsafePointer(to=x)` itself worked (see bugs/CODEGEN_
    # unsafepointer_to_kwarg_dropped.md), since everything downstream
    # was already uniformly bogus. Resolved here directly, before the
    # generic bracket-stripping dispatch: a concrete target ctype
    # (from a `[T]` naming a known scalar/struct/pointer type) gets a
    # real cast; anything else (an opaque/unresolvable bracket) keeps
    # today's harmless same-type pass-through.
    _bc_ot, _bc_ov = gen.lower_expr(node.func.obj.obj)
    if gimple_ctypes.TypeLattice.ends_in_star(_bc_ot) and _bc_ot not in gen._RUNTIME_PTRS:
        _bc_idx = node.func.index
        _bc_elems = _bc_idx.elements if isinstance(_bc_idx, gimple_ctypes.TupleExpr) else [_bc_idx]
        _bc_ann = gen._type_expr_to_ann(_bc_elems[0]) if _bc_elems else None
        _bc_target = gen._resolve_type(_bc_ann) if _bc_ann else None
        # `_resolve_type` already special-cases a BARE struct name
        # (BUG-2026-030: this codegen represents every struct VALUE
        # as one level of pointer already) to `"StructName *"`
        # directly — that pointer level IS the struct's own value
        # representation, not a second indirection, so `bitcast[
        # SomeStruct]()`'s result needs no MORE pointer depth added.
        # A bracket type that's ITSELF a pointer-ctor annotation
        # (`UnsafePointer[Float32, ...]`, `Pointer[...]`, …) is
        # different: `_resolve_type` there ALSO gives one pointer
        # level (its own `X *` value representation — matching
        # `UnsafePointer[X]`'s own ctype), but `bitcast[UnsafePointer[
        # X]]()` genuinely means "reinterpret as a pointer THAT
        # HOLDS an `UnsafePointer[X]` value", i.e. a real SECOND
        # level of indirection over that already-one-level value —
        # unconditionally add one more `*` for this shape (confirmed
        # via test/asyncrt/test_nested_device_pointer_kernel.mojo's
        # `UnsafePointer(to=arg).bitcast[UnsafePointer[Float32,
        # MutAnyOrigin]]()[]`, which needs `float **`, not `float *`,
        # for the trailing `[]` deref to land on a real `float *`).
        _bc_ptr_ctor_target = (
            isinstance(_bc_ann, str) and '[' in _bc_ann
            and _bc_ann.split('[', 1)[0].strip() in ('UnsafePointer', 'OwnedPointer', 'ArcPointer', 'Pointer'))
        if _bc_target and _bc_ptr_ctor_target:
            _bc_target = f'{_bc_target} *'
        elif _bc_target and not gimple_ctypes.TypeLattice.ends_in_star(_bc_target) and not gimple_ctypes.TypeLattice.is_void(_bc_target):
            _bc_target = f'{_bc_target} *'
        if _bc_target and _bc_target != _bc_ot:
            return _bc_target, gen._cast(_bc_target, _bc_ov)
        return _bc_ot, _bc_ov
    return None


def _lc_member_callee_builtins(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """A `MemberExpr` callee that is a builtin spelled with a dot (`dict.fromkeys`, ...); anything else is a method call.

    One arm of `_lower_call`, which tests the condition and calls this."""
    # `dict.fromkeys(...)` / `frozendict.fromkeys(...)` (Python 3.15).
    _mf = node.func
    if (isinstance(_mf.obj, gimple_ctypes.IdentExpr)
            and _mf.member == 'fromkeys'
            and _mf.obj.name in ('dict', 'frozendict')
            and not gen._locally_binds_name(_mf.obj.name)):
        _keys_t, _keys_v = gen.lower_expr(node.args[0]) if node.args else ('MojoList *', '0')
        _keys_v = gen._materialize_as_list(_keys_t, _keys_v)
        _vkind = '4'
        _vval = '0'
        _vstr = gen._new_val('char *', '(char *)0')
        if len(node.args) > 1:
            _vt, _vv = gen.lower_expr(node.args[1])
            if gimple_ctypes.TypeLattice.is_double(_vt):
                _vkind = '1'
                _tmp = gen._new_val('int64_t', '0')
                gen._rt_void('memcpy', [f"&{_tmp}", f"&{_vv}", '8'])
                _vval = _tmp
            elif (gimple_ctypes.TypeLattice.is_str(_vt) or gimple_ctypes.TypeLattice.is_cstr(_vt)):
                _vkind = '2'
                _vval = gen._new_val('int64_t', f'(int64_t)(intptr_t){_vv}')
            elif isinstance(node.args[1], (gimple_ctypes.NoneLiteral,)) or (
                    isinstance(node.args[1], gimple_ctypes.IdentExpr)
                    and node.args[1].name == 'None'):
                _vkind = '4'; _vval = '0'
            elif gimple_ctypes.TypeLattice.is_bool(_vt):
                _vkind = '3'; _vval = gen._cast('int64_t', _vv)
            else:
                _vkind = '0'; _vval = gen._cast('int64_t', _vv)
        _rtfn = 'mojo_frozendict_fromkeys' if _mf.obj.name == 'frozendict' else 'mojo_dict_fromkeys'
        t = gen._rt_call('MojoDict *', f"{_rtfn}", [f"{_keys_v}", f"{_vval}", _vkind, _vstr])
        return 'MojoDict *', t
    return gen._lower_method_call(node)


def _lc_bytes_static_helper(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str] | None:
    """`bytes.fromhex(...)` / `bytearray.maketrans(...)`: a helper called on the builtin type itself.

    One arm of `_lower_call`, which tests the condition and calls this."""
    _cls = node.func.obj.name
    _meth = node.func.member
    if _meth == 'fromhex' and len(node.args) == 1:
        _, hv = gen.lower_expr(node.args[0])
        return 'MojoBytes *', gen._call_expr(
            'MojoBytes *', 'mojo_bytes_fromhex', [('char *', hv)])
    if _meth == 'maketrans' and len(node.args) in (2, 3):
        # `bytes.maketrans(a, b)` deletes the listed characters; the
        # three-argument form maps them onto a third value.
        ft, fv = gen.lower_expr(node.args[0])
        tt, tv = gen.lower_expr(node.args[1])
        fb = gmp._coerce_to_bytes(gen, ft, fv)
        if len(node.args) >= 3:
            # 3-arg form: the third value is a DELETE list. Python builds
            # its table by mapping the deleted bytes to THEMSELVES, which
            # is exactly the identity default the 2-arg table already has
            # — so a deleted byte is simply left untranslated, and there
            # is nothing extra to encode.
            gen.lower_expr(node.args[2])
        tb2 = gmp._coerce_to_bytes(gen, tt, tv)
        return 'MojoBytes *', gen._call_expr(
            'MojoBytes *', 'mojo_bytes_maketrans', [('MojoBytes *', fb), ('MojoBytes *', tb2)])
    if _meth == 'hex' and _cls == 'bytes' and len(node.args) == 1:
        bt, bv = gen.lower_expr(node.args[0])
        bb = gmp._coerce_to_bytes(gen, bt, bv)
        return 'char *', gen._call_expr('char *', 'mojo_bytes_hex', [('MojoBytes *', bb)])
    return None


def _lc_async_closure_subscript_call(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str] | None:
    """`name[T](...)` where `name` is an async closure of the current function.

    One arm of `_lower_call`, which tests the condition and calls this."""
    _acl_key2 = (gen.current_func_name, node.func.obj.name)
    _api2 = gen._async_closure_api.get(_acl_key2)
    if _api2 is None:
        for (encl, name), cand in getattr(gen, '_async_closure_api', {}).items():
            if name == node.func.obj.name:
                _api2 = cand
                break
    if _api2 is not None and _api2.get('comptime_params'):
        _cp_list = _api2['comptime_params']
        _idx2 = node.func.index
        _elems2 = _idx2.elements if isinstance(_idx2, gimple_ctypes.TupleExpr) else [_idx2]
        if len(_elems2) == len(_cp_list):
            # Ordinary args FIRST, then bracket (comptime) elements,
            # then any trailing captures -- matches the callee's
            # REAL compiled signature order (_gen_cpp_async_unit:
            # `fn.params` then `extra_captures`), not bracket-
            # elements-first. See the sibling coroutine-body
            # composition site's own identical fix (a few thousand
            # lines down, `_bc9_args`) for the hand-verified repro
            # that caught this same ordering bug (masked here too
            # by every existing caller's own commutative arithmetic
            # -- never independently exercised until test_tracing.
            # mojo's real shape).
            arg_pairs2 = [gen.lower_expr(a) for a in node.args]
            arg_pairs2 += [gen.lower_expr(a) for a in _elems2]
            for cap_name, _cap_ctype in _api2['captures'][len(_cp_list):]:
                arg_pairs2.append(gen.lower_expr(gimple_ctypes.IdentExpr(name=cap_name)))
            handle2 = gen._call_expr('MojoAsync *', f"{_api2['base']}_start", arg_pairs2)
            if not gimple_ctypes.TypeLattice.is_void(_api2['value_ctype']):
                raise RuntimeError(
                    "cannot compile module: call to nested async "
                    f"function {node.func.obj.name!r} whose result "
                    "is consumed as a value and carries a real "
                    "return value — this codegen has no await/"
                    "top-level-run mechanism yet to drive it to "
                    "completion here (use asyncio.run(...) to "
                    "drive a single such call directly instead)")
            return 'MojoAsync *', handle2
    return None


def _lc_create_task(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`create_task(coro)` / `create_raising_task(coro)` with one argument.

    One arm of `_lower_call`, which tests the condition and calls this."""
    _fname = node.func.name
    inner = node.args[0]
    # Resolve any keyword arguments on the inner call (e.g. real
    # Mojo's own `create_raising_task(conditional_raise(should_fail
    # =False))`) against the callee's real parameter order — see
    # _resolve_kwargs_for_known_async_call's own docstring; reused
    # here (not re-implemented) since this is the SAME "keyword-
    # argument call to a known async function" shape
    # _normalize_await_kwargs already handles for the `await
    # <call>` composition case, just reached from ordinary
    # (non-coroutine-body) code instead.
    gen._resolve_kwargs_for_known_async_call(inner)
    # A nested async def with no comptime bracket parameters is
    # normally captured by gen_module's own _compile_nested_async_
    # functions pass (registered into self._nested_async_api, then
    # scoped-pushed into self._async_api for this enclosing
    # function's body compile — see that pass's docstring) and
    # resolves via the self._async_api lookup just below. But
    # gen_module also has a SEPARATE, independently-built nested-
    # in-top-level-function discovery pass (the comptime-bracket-
    # parametrized one — see _async_closure_api's 'comptime_params'
    # key) that targets the identical parent shape (an ordinary
    # top-level function's body) and, for a param-less nested
    # async def, would produce an equally valid compiled unit —
    # gen_module's pass ORDERING already guarantees only one of the
    # two ever actually claims any given nested async def (each
    # pops its id out of the shared `_async_fns` on success, and
    # the other checks that first), so no double-compile occurs.
    # This fallback exists purely so create_task(...)'s own lookup
    # doesn't silently regress if a future change to that ordering
    # (or a bracket-param-free call to a function that happens to
    # be comptime-parametrized) ever lets the OTHER pass claim it
    # first instead.
    _resolved = gen._resolve_and_start_task(inner)
    if _resolved is not None:
        handle, api = _resolved
        gen._async_var_api[handle] = api
        return 'MojoAsync *', handle
    # DELIBERATE, DOCUMENTED SIMPLIFICATION (not silent wrongness —
    # see this project's own standing "honest, documented
    # simplification" standard, e.g. bugs/CODEGEN_device_context_
    # host_function_enqueue_synchronous_stub.md): the inner call
    # names a REAL `async def` somewhere in this module (found by
    # gen_module's own initial `_walk_ast` scan — self.
    # _all_async_fn_names — regardless of whether it ended up
    # eligible for this codegen's narrow C++20-coroutine path), but
    # it never got compiled (e.g. a non-scalar/String return type —
    # this codegen's shared coroutine-body emitter is deliberately
    # scalar-only throughout, see _gen_cpp_async_unit's docstring).
    # Concretely hit by test_raising_asyncrt.mojo's own
    # `test_raising_async_error_message_via_wrapper` — a test the
    # file's OWN author already disabled at its one call site in
    # `main()` (commented out, citing a genuine, separate upstream
    # Mojo MLIR bug, MOCO-3408) — so this specific function is
    # provably unreachable in that file, yet (unlike a function
    # body this codegen simply never emits) still has to COMPILE
    # since every top-level function gets a C definition regardless
    # of whether anything calls it.
    #
    # Rather than hard-refusing the WHOLE MODULE over one
    # genuinely-dead, upstream-acknowledged-broken function, this
    # emits a loud, honest RUNTIME failure in its place — a real
    # `abort()` with a diagnostic message, not a silently wrong
    # value — so if this specific call path were ever, contrary to
    # the analysis above, actually reached, it fails LOUDLY at run
    # time instead of returning a plausible-looking but bogus
    # result. Scoped narrowly to names already confirmed to be
    # real async functions (not a catch-all for any unresolved
    # name) — an undefined/typo'd name still hits the ordinary
    # hard compile-time refusal below.
    inner_func = getattr(inner, 'func', None)
    fname_check = getattr(inner_func, 'name', None) if inner_func is not None else None
    if fname_check is None and inner_func is not None and hasattr(inner_func, 'member'):
        fname_check = getattr(inner_func, 'member')
    if fname_check in gen._all_async_fn_names:
        for a in inner.args:
            gen.lower_expr(a)  # side effects, if any
        build.call_void(gen, 'fprintf', ['stderr',
            f'"mojo: {_fname}({inner.func.name}(...)) '
            f'reached at runtime, but {fname_check!r} could not be '
            'compiled to a real coroutine by this codegen (deliberate '
            'stub -- see gimple_codegen.py\'s _lower_call comment on '
            'create_task/create_raising_task) -- aborting\\n"'], True)
        gen._rt_void('abort', [])
        handle = gen._new_val('MojoAsync *', '(MojoAsync *)0')
        # Marked 'stub' (no real base/value_ctype exists) so a
        # later `.wait()` on whatever variable this gets assigned
        # to (see _lower_method_call's own `MojoAsync *`.`wait()`
        # case) also degrades to the same abort()-based fallback
        # instead of trying to call a nonexistent extern "C" API.
        gen._async_var_api[handle] = {'stub': True}
        return 'MojoAsync *', handle
    raise RuntimeError(
        f"cannot compile module: {_fname}(...) is only "
        "supported for the shape "
        f"`{_fname}(<call to a supported compiled async "
        "function>)` -- falling back to interpreting this module "
        "from source instead")


def _lc_type_new(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`type.__new__(metacls, name, bases, ns)`: build a run-time class.

    One arm of `_lower_call`, which tests the condition and calls this."""
    _m = node.args[0]
    if isinstance(_m, gimple_ctypes.IdentExpr) and _m.name == 'type':
        _cls = _lower_type_new(gen, node, node.args[1:])
        if _cls is not None:
            return _cls
    elif (isinstance(_m, gimple_ctypes.IdentExpr)
            and gen._rtobj_kinds.get(('l', _as_str(_m.name))) == 'class'):
        # a metaclass made at run time (`Meta = type('Meta', (type,), {..})`)
        _cls = _lower_type_new(gen, node, node.args[1:], meta=_m)
        if _cls is not None:
            return _cls
    elif isinstance(_m, gimple_ctypes.IdentExpr):
        # Accept EnumType/metaclasses from enum module
        _mname = _as_str(_m.name)
        if (_mname in ('EnumType', 'EnumMeta') or _mname.endswith(('EnumType', 'EnumMeta'))
                or 'Enum' in str(_mname) or 'Flag' in str(_mname)
                or 'IntFlag' in str(_mname) or str(_mname).endswith('_mcls')
                or 'EnumType' in _mname):
            _cls = _lower_type_new(gen, node, node.args[1:], meta=_m)
            if _cls is not None:
                return _cls
        # Accept if it's a runtime class metaclass
        if gen._rtobj_kinds.get(('l', _mname)) == 'class':
            _cls = _lower_type_new(gen, node, node.args[1:], meta=_m)
            if _cls is not None:
                return _cls
        # Be permissive for metaclass parameters passed as variables in certain contexts
        # but not for statically defined user classes
        if _mname == 'metacls' or _mname == 'cls':
            _is_static_class = (_mname in getattr(gen, '_struct_bases', set())
                                and _mname not in getattr(gen, 'var_types', {})
                                and _mname not in getattr(gen, '_global_var_types', {}))
            if not _is_static_class and gen._rtobj_kinds.get(('l', _mname)) != 'class':
                _cls = _lower_type_new(gen, node, node.args[1:], meta=_m)
                if _cls is not None:
                    return _cls
        # Be permissive and try anyway only for non-static cases
        _is_static_class = (_mname in getattr(gen, '_struct_bases', set())
                            and _mname not in getattr(gen, 'var_types', {})
                            and _mname not in getattr(gen, '_global_var_types', {}))
        if not _is_static_class or gen._rtobj_kinds.get(('l', _mname)) == 'class':
            _cls = _lower_type_new(gen, node, node.args[1:], meta=_m)
            if _cls is not None:
                return _cls
    raise RuntimeError(
        'cannot compile module: type.__new__(metacls, name, bases, namespace) creates a '
        'class at run time, which the compiled path models only for metacls `type`, a '
        'literal, dict-variable or dict-call-result namespace and tuple/list bases '
        '(bug:CODEGEN_enum_runtime_class_creation)')


def _lcx_fromkeys_callee(gen, node: gimple_ctypes.CallExpr, fname_raw: str) -> tuple[str, str] | None:
    """`f(...)` where `f` is a local bound to `dict.fromkeys` / `frozendict.fromkeys`: builds the container from the key collection, tagging each slot with the value's kind.

    One arm of `_lower_call`, which tests the condition and calls this."""
    _fd_fromkeys_vars = getattr(gen, '_frozendict_fromkeys_callables', set())
    _d_fromkeys_vars = getattr(gen, '_dict_fromkeys_callables', set())
    _is_fd_fk = fname_raw in _fd_fromkeys_vars
    _is_d_fk = fname_raw in _d_fromkeys_vars
    if (_is_fd_fk or _is_d_fk) and node.args:
        _keys_t, _keys_v = gen.lower_expr(node.args[0])
        _keys_v = gen._materialize_as_list(_keys_t, _keys_v)
        _vkind = '4'; _vval = '0'; _vstr = gen._new_val('char *', '(char *)0')
        if len(node.args) > 1:
            _vt, _vv = gen.lower_expr(node.args[1])
            if gimple_ctypes.TypeLattice.is_double(_vt):
                _vkind = '1'
                _tmp = gen._new_val('int64_t', '0')
                gen._rt_void('memcpy', [f"&{_tmp}", f"&{_vv}", '8'])
                _vval = _tmp
            elif (gimple_ctypes.TypeLattice.is_str(_vt) or gimple_ctypes.TypeLattice.is_cstr(_vt)):
                _vkind = '2'
                _vval = gen._new_val('int64_t', f'(int64_t)(intptr_t){_vv}')
            elif isinstance(node.args[1], (gimple_ctypes.NoneLiteral,)) or (
                    isinstance(node.args[1], gimple_ctypes.IdentExpr) and node.args[1].name == 'None'):
                _vkind = '4'; _vval = '0'
            elif gimple_ctypes.TypeLattice.is_bool(_vt):
                _vkind = '3'; _vval = gen._cast('int64_t', _vv)
            else:
                _vkind = '0'; _vval = gen._cast('int64_t', _vv)
        _rtfn = 'mojo_frozendict_fromkeys' if _is_fd_fk else 'mojo_dict_fromkeys'
        t = gen._rt_call('MojoDict *', f"{_rtfn}", [f"{_keys_v}", f"{_vval}", _vkind, _vstr])
        return 'MojoDict *', t
    return None


def _lcx_generic_ctor(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str] | None:
    """`List[T]()` / `Dict[K, V]()` / `Set[T]()` with no arguments: an empty container literal, built in the stack storage the solver reserved for the statement or in a fresh heap one.

    One arm of `_lower_call`, which tests the condition and calls this."""
    base = node.func.obj.name
    # An EMPTY `List[T]()` / `Dict[K, V]()` / `Set[T]()` is a container
    # literal in all but spelling: it takes the stack storage the solver
    # reserved for the statement, or a fresh heap one, and is registered
    # fresh, exactly as `[]` / `{}` are.
    _generic_ctype = {'List': 'MojoList *', 'Dict': 'MojoDict *',
                      'Set': 'MojoSet *'}.get(base, '')
    if _generic_ctype != '' and not node.args and len(node.kwargs or []) == 0:
        t = gen._new_temp(_generic_ctype)
        gen._emit_container_new(t, _generic_ctype)
        gen._note_fresh_result(t)
        return _generic_ctype, t
    if base in ('SIMD', 'Scalar'):
        # SIMD/Scalar constructor: dispatch on the bracket's dtype argument.
        # Float dtypes keep their scalar C type (not erased to int64_t);
        # integer dtypes keep the existing int64_t lowering. This avoids the
        # "indirect call via SubscriptExpr" placeholder for these ctors.
        _idx = node.func.index
        _idxs = _idx.elements if isinstance(_idx, gimple_ctypes.TupleExpr) else [_idx]
        # The lane count is a compile-time constant at this spelling
        # (`SIMD[DType.float32, 3]`). Reject an illegal one BEFORE lowering,
        # exactly as the interpreter's `_MojoSIMDType.__getitem__` does for
        # `fire.py run`; a width that does not fold (`SIMD[dtype, width]`
        # inside a still-generic body) is not this guard's to decide.
        _simd_w = None
        if base == 'SIMD' and len(_idxs) >= 2:
            _simd_w = gen._eval_const_int(_idxs[1])
            if _simd_w is not None:
                _simd_width.reject_invalid_width(_simd_w, _dtype_arg_name(_idxs[0]))
        _dt_ctype = _dtype_cast_ctype(_idxs[0], gen) if _idxs else None
        # The SCALAR TYPE NAME spelling (`SIMD[Float32, 4](1.5)`): the shared
        # resolver normalises every spelling to the one dtype table. A
        # `_dtype_cast_ctype` miss is a `DType.x`/`.x` shape this arm does not
        # know, so this widening pass is the second and last lookup.
        if _dt_ctype is None and _idxs:
            try:
                _dt_name = gen._type_expr_to_ann(_idxs[0]) if hasattr(gen, '_type_expr_to_ann') else None
                if _dt_name:
                    _dt_ctype = gimple_ctypes._dtype_token_ctype(str(_dt_name))
            except Exception:
                _dt_ctype = None
        if (_dt_ctype in _CAST_SCALAR_CTYPES
                or _float8_dtype.float8_spelling_of_ctype(_dt_ctype) is not None):
            # Any scalar C type the dtype table answers is the constructor's
            # target: a `Scalar[DType.uint8](250)` is a `uint8_t`, not the
            # erased word. A float8 dtype's private C type arrives here from
            # `_dtype_token_ctype`; a conversion INTO the dtype is allowed,
            # and the two uses with no rule are refused at the coercion
            # and binary-operation chokepoints (mojo.middle.float8_dtype).
            _target = _dt_ctype
        elif (_dt_ctype in gimple_ctypes._NARROW_INT_CTYPES
                and (base == 'Scalar'
                     or len(_idxs) == 1 or _simd_w == 1)):
            # An INTEGER dtype is a real C word exactly where the ANNOTATION
            # resolver gives one: `Scalar[DType.x]` always, and a width-1
            # `SIMD[DType.x, 1]` (a width-1 SIMD is a scalar; the two are
            # the same type) — the same split `_simd_float_dtype_ctype`
            # makes, which is what keeps the constructor's local and the
            # declared variable agreeing. A WIDER integer SIMD is a vector
            # and keeps the int64_t word (pinned by test_codegen_erased_
            # container_values: `SIMD[DType.int32, 4](1)` -> `int64_t i;`).
            # `int64_t` itself is the word, never this arm. The arg is
            # converted INTO the dtype, truncating above the width
            # (`Scalar[DType.uint8](256)` is 0), through `_coerce_to_type`
            # below.
            _target = _dt_ctype
        else:
            _target = 'int64_t'
        # `SIMD[Float32, 1](from_bits=bits)`: the value whose IEEE pattern
        # is `bits`. A float-typed scalar with no positional value, so a
        # reinterpretation rather than a zero (see _lower_bitcast_call).
        _from_bits = [_kv for _kv in (getattr(node, 'kwargs', None) or [])
                      if _as_str(_kv[0]) == 'from_bits']
        if _from_bits and _idxs and not node.args:
            _fb_target = _float_dtype_arg_ctype(_idxs[0])
            if _fb_target is not None:
                _fb_at, _fb_av = gen.lower_expr(_from_bits[0][1])
                return _emit_bits_to_float(gen, _fb_target, _fb_at, _fb_av)
        if node.args:
            _at, _av = gen.lower_expr(node.args[0])
            for _a in node.args[1:]:
                gen.lower_expr(_a)
            for _kw in (getattr(node, 'kwargs', None) or []):
                try:
                    gen.lower_expr(_kw[1])
                except Exception:
                    pass
            _cv = gen._coerce_to_type(_at, _target, _av) if hasattr(gen, '_coerce_to_type') else _av
            return _target, gen._new_val(_target, _cv)
        # No args: zero value of the scalar dtype.
        for _kw in (getattr(node, 'kwargs', None) or []):
            try:
                gen.lower_expr(_kw[1])
            except Exception:
                pass
        _zv = '0.0' if (gimple_ctypes.TypeLattice.is_fp16(_target) or gimple_ctypes.TypeLattice.is_double(_target) or gimple_ctypes.TypeLattice.is_c_float(_target)) else '0'
        return _target, gen._cast(_target, f"{_zv}")
    if base in ('Array', 'FixedSizeArray'):
        # Array/FixedSizeArray constructor: produce a tracked MojoList *
        # so element reads and Span views can inherit the element type
        # (CODEGEN_simd_and_array_values_erase_to_int64 part 1/2).
        _idx = node.func.index
        _idxs = _idx.elements if isinstance(_idx, gimple_ctypes.TupleExpr) else [_idx]
        _elem_ann = None
        if _idxs:
            _e0 = _idxs[0]
            if isinstance(_e0, gimple_ctypes.IdentExpr):
                _elem_ann = _e0.name
            elif isinstance(_e0, gimple_ctypes.MemberExpr):
                _elem_ann = _as_str(_e0)
            else:
                _elem_ann = _as_str(_e0)
        _ann_inner = ', '.join([gen._type_expr_to_ann(e) or '' for e in _idxs]) if hasattr(gen, '_type_expr_to_ann') else (_elem_ann or '')
        _ann = '%s[%s]' % (base, _ann_inner)
        _elem_ct = _annotation_container_elem_type(gen, _ann, 'MojoList *')
        if not _elem_ct and _elem_ann:
            _elem_ct = _annotation_container_elem_type(gen, 'Array[%s]' % _elem_ann, 'MojoList *')
        if not _elem_ct and _elem_ann:
            try:
                _rt = gen._resolve_type(_elem_ann)
            except Exception:
                _rt = None
            if _rt and not gimple_ctypes.TypeLattice.is_word(_rt):
                _elem_ct = _rt
        if gimple_ctypes.TypeLattice.is_c_float(_elem_ct):
            _elem_ct = 'double'
        t = gen._rt_call('MojoList *', 'mojo_list_new', [])
        if hasattr(gen, '_note_fresh_result'):
            gen._note_fresh_result(t)
        if _elem_ct:
            _elem_put(gen, t, _elem_ct)
        # Determine fill value and element count N when statically known.
        _fill_node = None
        for _kw in (getattr(node, 'kwargs', None) or []):
            try:
                _kn, _kv = _kw
            except Exception:
                continue
            if _as_str(_kn) == 'fill':
                _fill_node = _kv
                break
        if _fill_node is None and node.args:
            _fill_node = node.args[0]
        _ncount = None
        if len(_idxs) > 1:
            _nnode = _idxs[1]
            try:
                if isinstance(_nnode, gimple_ctypes.IntLiteral):
                    _ncount = int(_nnode.value)
                else:
                    # `gen._eval_const_int` — NOT `_try_eval_const_int`:
                    # no method of that name exists on GimpleGen, so this
                    # arm was dead under CPython (its hasattr guard answered
                    # False) while the COMPILED compiler still EMITS the
                    # branch body — and that body called
                    # `GimpleGen__try_eval_const_int`, which nothing defines.
                    # The self-host link failed with
                    # `"_GimpleGen__try_eval_const_int", referenced from
                    # _mojo_backend_gimple_emit_calls__lower_call_d1d4ed`.
                    # `_eval_const_int` is the real method (emit_funcs.py
                    # calls `gen._eval_const_int(a)` unconditionally), and
                    # the surrounding try/except already covers a node it
                    # cannot evaluate.
                    _ncount = gen._eval_const_int(_nnode)
            except Exception:
                _ncount = None
        if _fill_node is not None and _ncount is not None and _ncount > 0:
            _et = _elem_ct or 'int64_t'
            if _is_default_init_literal(_fill_node):
                # `{}` in a `fill=` position is Mojo's DEFAULT
                # INITIALIZER, not an empty dict value: `fill: Self.T`
                # asks for `T()` at each of the `_ncount` indices
                # (`Array[Float32, 23](fill={})` is 23 zero floats).
                # Lowering it as a literal produces a `MojoDict *`, and
                # the numeric arm below then cast that POINTER to
                # `double` — a C constraint violation, reported by
                # gcc -fgimple as `pointer value use` on
                # test/algorithm/test_vectorize.mojo:109. The element
                # type, not the fill expression, names the zero.
                _zero = ('0.0' if gimple_ctypes.TypeLattice.is_double(_et)
                         else '""' if gimple_ctypes.TypeLattice.is_cstr(_et) else '0')
                for _ in range(_ncount):
                    if gimple_ctypes.TypeLattice.is_double(_et):
                        gen._rt_void('mojo_list_append_double', [t, f"{_zero}"])
                    elif gimple_ctypes.TypeLattice.is_cstr(_et):
                        gen._rt_void('mojo_list_append_str', [t, f"{_zero}"])
                    else:
                        gen._rt_void('mojo_list_append_int', [t, f"{_zero}"])
            else:
                _fat, _fav = gen.lower_expr(_fill_node)
                # A non-numeric fill cannot become a `double` element:
                # `(double)<pointer>` is the same constraint violation
                # the default-initializer arm above avoids. Lower it for
                # its side effects and do not fabricate elements, the
                # same fallback the unknown-count branch uses. (Every
                # other element kind has a legal cast for any fill.)
                _numeric = (not gimple_ctypes.TypeLattice.is_double(_et)
                            or gimple_ctypes.TypeLattice.is_int(_fat)
                            or gimple_ctypes.TypeLattice.is_float(_fat))
                if _numeric:
                    for _ in range(_ncount):
                        if gimple_ctypes.TypeLattice.is_double(_et) or gimple_ctypes.TypeLattice.is_double(_fat):
                            _cv = gen._coerce_to_type(_fat, 'double', _fav) if hasattr(gen, '_coerce_to_type') else _fav
                            gen._rt_void('mojo_list_append_double', [t, f"{_cv}"])
                        elif gimple_ctypes.TypeLattice.is_cstr(_et) or gimple_ctypes.TypeLattice.is_cstr(_fat):
                            _cv = gen._coerce_to_type(_fat, 'char *', _fav) if hasattr(gen, '_coerce_to_type') else _fav
                            gen._rt_void('mojo_list_append_str', [t, f"{_cv}"])
                        else:
                            if hasattr(gen, '_coerce_to_type'):
                                _cv = gen._coerce_to_type(_fat, 'int64_t', _fav)
                            elif hasattr(gen, '_to_int64'):
                                _cv = gen._to_int64(_fat, _fav)
                            else:
                                _cv = _fav
                            gen._rt_void('mojo_list_append_int', [t, f"{_cv}"])
        elif _fill_node is not None:
            # Unknown count: evaluate fill for side effects but do not guess.
            gen.lower_expr(_fill_node)
        for _a in (node.args[1:] if (node.args and _fill_node is node.args[0]) else []):
            gen.lower_expr(_a)
        return 'MojoList *', t
    if base in ('List', 'InlineList', 'SmallVector', 'DynamicVector', 'InlineArray',
                'Buffer', 'NDBuffer'):
        t = gen._rt_call('MojoList *', 'mojo_list_new', [])
        for a in node.args: gen.lower_expr(a)
        return 'MojoList *', t
    if base in ('Dict', 'OrderedDict'):
        t = gen._rt_call('MojoDict *', 'mojo_dict_new', [])
        for a in node.args: gen.lower_expr(a)
        return 'MojoDict *', t
    if base in ('Set', 'FrozenSet'):
        t = gen._rt_call('MojoSet *', 'mojo_set_new', [])
        for a in node.args:
            at, av = gen.lower_expr(a)
            # Add the element to the set (measured 2026-10-21 (further):
            # `Set[Int](1, 2, 3)` in test/collections/test_set — the
            # pre-fix loop evaluated the arguments and DROPPED them,
            # silently constructing an empty set).
            ginf.note_set_elem_kind(gen, t, ginf.set_elem_kind_byte(_as_str(at)))
            if gimple_ctypes.TypeLattice.is_int_word_or_bool(at):
                gen._rt_void('mojo_set_add_int', [t, f"{av}"])
            elif gimple_ctypes.TypeLattice.is_cstr(at):
                gen._rt_void('mojo_set_add_str', [t, f"{av}"])
            elif gimple_ctypes.TypeLattice.is_bytes(at):
                gen._rt_void('mojo_set_add_bytes', [t, f"{av}"])
            # Any other element type has no runtime add in this
            # runtime: the argument stays evaluated but unadded (the
            # pre-fix behavior), not a guess at a nonexistent call.
        return 'MojoSet *', t
    if base == 'Optional':
        if node.args:
            at, av = gen.lower_expr(node.args[0])
            t = gen._new_val('int64_t', f'(int64_t){av}' if gimple_ctypes.TypeLattice.ends_in_star(at) else av)
            return 'int64_t', t
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0')
    if base == 'ImmPointer':
        # `ImmPointer[T](to=x)` — the `to:` ref constructor; see
        # _lower_immpointer_ctor for why it is NOT _lower_pointer_ctor
        # (that one reinterprets a pointer argument, this one points AT
        # the argument's storage).
        return _lower_immpointer_ctor(gen, node)
    if base in ('UnsafePointer', 'OwnedPointer', 'ArcPointer', 'Pointer'):
        return _lower_pointer_ctor(gen, node)
    return None


def _lcx_subscript_callee(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str] | None:
    """`f(...)` where the callee is itself a subscript: `rebind(T)(...)` and callable-table lookups lower the indexed function and call its result.

    One arm of `_lower_call`, which tests the condition and calls this."""
    _rb_obj = node.func.obj
    _rb_name = None
    if isinstance(_rb_obj, gimple_ctypes.IdentExpr):
        _rb_name = _as_str(_rb_obj.name)
    elif isinstance(_rb_obj, gimple_ctypes.MemberExpr):
        _rb_name = _as_str(getattr(_rb_obj, 'member', None))
    if _rb_name == 'rebind':
        _rb_idx = node.func.index
        _dc_call = None
        if isinstance(_rb_idx, gimple_ctypes.SubscriptExpr):
            _dc_obj = _rb_idx.obj
            _dc_name = _as_str(getattr(_dc_obj, 'name', None)) if isinstance(_dc_obj, gimple_ctypes.IdentExpr) else None
            if _dc_name == 'downcast':
                _dc_call = _rb_idx
        if _dc_call is not None:
            _dc_args = _dc_call.index
            _dc_elems = _dc_args.elements if isinstance(_dc_args, gimple_ctypes.TupleExpr) else [_dc_args]
            if len(_dc_elems) >= 2:
                def _rb_type_name(e):
                    if isinstance(e, gimple_ctypes.IdentExpr):
                        return _as_str(e.name)
                    if isinstance(e, gimple_ctypes.MemberExpr):
                        return _as_str(e.member)
                    if isinstance(e, gimple_ctypes.StringLiteral):
                        return _as_str(e.value)
                    # best-effort text
                    try:
                        return _as_str(getattr(e, 'name', None)) or str(e)
                    except Exception:
                        return None
                _src_t = _rb_type_name(_dc_elems[0])
                _trait_t = _rb_type_name(_dc_elems[1])
                # Only diagnose when src type is concrete (not a generic param).
                _generic = False
                try:
                    fn = getattr(gen, '_current_function_def', None) or getattr(gen, '_func_node', None)
                    cparams = getattr(fn, 'comptime_params', None) or []
                    # normalize names
                    cpn = set()
                    for p in cparams:
                        if isinstance(p, str): cpn.add(p)
                        elif isinstance(p, (list, tuple)) and p: cpn.add(p[0])
                        elif hasattr(p, 'name'): cpn.add(getattr(p, 'name'))
                    if _src_t in cpn:
                        _generic = True
                    # also if unresolved in comptime vals as concrete type name marker? keep simple
                except Exception:
                    pass
                # treat unknown/placeholder names conservatively? if it's literally 'Self' or param-like
                if _src_t and not _generic:
                    # try to decide if concrete struct we know about
                    sb = getattr(gen, '_struct_bases', None) or {}
                    tb = getattr(gen, '_trait_bases', None) or {}
                    is_known_struct = _src_t in sb
                    is_known_trait = _trait_t in tb or True  # trait may be local
                    # If src_t equals a comptime param in _comptime_vals resolved to something else, prefer resolved
                    try:
                        cv = (getattr(gen, '_comptime_vals', None) or {}).get(_src_t)
                        if isinstance(cv, str) and cv:
                            _src_t_res = cv
                        else:
                            _src_t_res = _src_t
                    except Exception:
                        _src_t_res = _src_t
                    # if resolved is still a param name, skip
                    try:
                        fn = getattr(gen, '_current_function_def', None) or getattr(gen, '_func_node', None)
                        cparams = getattr(fn, 'comptime_params', None) or []
                        cpn = set()
                        for p in cparams:
                            if isinstance(p, str): cpn.add(p)
                            elif isinstance(p, (list, tuple)) and p: cpn.add(p[0])
                            elif hasattr(p, 'name'): cpn.add(getattr(p, 'name'))
                        if _src_t_res in cpn:
                            _generic = True
                    except Exception:
                        pass
                    if not _generic:
                        # Only check when we can identify a concrete struct context.
                        # Accept if undecidable/generic-like.
                        if is_known_struct or (_src_t_res and _src_t_res[:1].isupper()):
                            # Closed-world decision over the declared bases
                            # (module declarations, then stdlib trait
                            # declarations). ok None = undecidable: accept.
                            modname = (getattr(gen, '_diag_module_name', None)
                                       or getattr(gen, '_module_name', None) or '')
                            if not modname:
                                fnm = getattr(gen, '_current_filename', '') or 't.mojo'
                                modname = os.path.splitext(os.path.basename(fnm))[0]
                            ok, trait_qual = None, None
                            if _trait_t:
                                try:
                                    import mojo.middle.comptime as _ce
                                    ok, trait_qual = _ce.conforms_to_closed(
                                        _src_t_res, _trait_t,
                                        _comptime_conformance_map(gen) or {}, modname)
                                except Exception:
                                    ok, trait_qual = None, None
                            if ok is False:
                                struct_q = f"{modname}::{_src_t_res}" if modname else _src_t_res
                                trait_q = trait_qual or _trait_t or 'Trait'
                                # No location: `node.line` is a line of the
                                # instantiated copy, not of the user's file.
                                raise RuntimeError(
                                    "error: function instantiation failed\n"
                                    f"note: struct '{struct_q}' does not have witness table for trait '{trait_q}'"
                                )
        # Lower as identity: return the (single) argument.
        if node.args:
            return gen.lower_expr(node.args[0])
        return 'int64_t', '0'
    return None


def _root_function_def(gen, name: str) -> FunctionDef:
    """The one top-level FunctionDef a call to NAME reaches, or None.

    A name this module defines is read from its own top-level statements; an
    imported name from its home module's parsed statements (under the name it
    has THERE). Only a plain (non-generic, non-overloaded) free function
    qualifies: an overload set or a generic is resolved by the normal path."""
    def _scan(stmts, want):
        hits = []
        for st in stmts or []:
            if (type(st).__name__ == 'FunctionDef' and _as_str(st.name) == want
                    and not getattr(st, 'comptime_params', None)):
                hits.append(st)
        return hits
    found = _scan(getattr(gen, '_current_module_stmts', None) or [], name)
    if not found:
        _info = (getattr(gen, 'imported_symbols', None) or {}).get(name) or {}
        _mod = _as_str(_info.get('module')) if _info else ''
        # An import entry names its home function `original_name` only when it
        # was renamed on import; otherwise the local name is the home name.
        _orig = (_as_str(_info.get('original_name')) if _info else '') or name
        if _mod and _orig:
            found = _scan(gen._parsed_import(_mod)[2] or [], _orig)
    return found[0] if len(found) == 1 else None


def _lower_out_param_call(gen, node):
    """A call to a free function with an `out` parameter, which the caller
    does not pass: the callee writes its result through a pointer to an object
    the caller owns, so allocate that object here and pass it.

    Rewritten to the same call with the temp in the out slot, then the temp is
    the call's value (`def make(out r: Box)`; `var b = make()`). Only a struct
    result is supported (`Name *` in C, `_alloc_Name()` to create it); anything
    else returns None and takes the normal path."""
    if not isinstance(node.func, gimple_ctypes.IdentExpr) or getattr(node, 'kwargs', None):
        return None
    _name = _as_str(node.func.name)
    _fs = _root_function_def(gen, _name)
    if _fs is None:
        return None
    _convs = getattr(_fs, 'param_convs', None) or {}
    _params = _fs.params or []
    if not any(_convs.get(_as_str(_p[0])) == 'out' for _p in _params):
        return None
    _outs = [_as_str(_p[0]) for _p in _params if _convs.get(_as_str(_p[0])) == 'out']
    if len(node.args) != len(_params) - len(_outs):
        return None
    _seq = getattr(gen, '_out_param_seq', 0)
    gen._out_param_seq = _seq + 1
    _args = []
    _pos = iter(node.args)
    _first_tmp = None
    for _p in _params:
        _pn = _as_str(_p[0])
        _pt = _as_str(_p[1]) if len(_p) > 1 and _p[1] is not None else ''
        if _convs.get(_pn) != 'out':
            _args.append(next(_pos))
            continue
        if _pn == 'self' or _pt not in gen.struct_field_types:
            return None
        _tmp = f"__out_{_seq}_{len(_args)}"
        gen._declare_var(_tmp, f"{_pt} *")
        _ct, _av = gen.lower_expr(gimple_ctypes.CallExpr(
            func=gimple_ctypes.IdentExpr(_pt), args=[]))
        build.assign(gen, f'{gen._c_names.get(_tmp, _tmp)}', f'{_av}')
        _args.append(gimple_ctypes.IdentExpr(_tmp))
        if _first_tmp is None:
            _first_tmp = _tmp
    _call = gimple_ctypes.CallExpr(func=node.func, args=_args, kwargs=[],
                                   line=getattr(node, 'line', 0), col=getattr(node, 'col', 0))
    gen.lower_expr(_call)
    return gen.lower_expr(gimple_ctypes.IdentExpr(_first_tmp))


def _lower_call(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    _out_call = _lower_out_param_call(gen, node)
    if _out_call is not None:
        return _out_call
    if (isinstance(node.func, gimple_ctypes.IdentExpr)
            and re.match(r'^__mojo_tuple_box_\d+$', _as_str(node.func.name))):
        return _lower_tuple_box_call(gen, node)
    # std.sys.inlined_assembly: handle inline assembly calls directly
    if (isinstance(node.func, gimple_ctypes.SubscriptExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and _as_str(node.func.obj.name) == 'inlined_assembly'):
        gimple_ctypes._debug_note(f'_lower_call: calling _lower_inlined_assembly_call at line {node.line}')
        return _lower_inlined_assembly_call(gen, node)
    # Module-scope `globals()`: the compiled namespace is the module's own
    # globals struct and its earlier bindings are statically known, so answer
    # it here instead of letting it reach the unknown-builtin weak stub (which
    # printed `globals: unavailable in compiled mode` and returned NULL — the
    # Tools/cases_generator/lexer.py analyzer bug). See
    # `emit_infra.lower_module_globals_read` for the precise bound.
    if ginf.is_module_globals_call(gen, node):
        return ginf.lower_module_globals_read(gen, node)
    # `typing.cast(type, value)`: the run-time no-op that returns value
    # unchanged. `from typing import cast` lands in
    # _unresolved_import_aliases (the compiler does not compile CPython's
    # Lib/typing.py), and without this the call bound to the weak
    # "unavailable in compiled mode" stub that returned 0 — the
    # Tools/cases_generator analyzer's
    # `kind = cast(Literal["inst", "op"], tkn.text)` then misclassified
    # every instruction. See `emit_infra.is_typing_cast_call` for the
    # precise bound.
    if ginf.is_typing_cast_call(gen, node):
        return ginf.lower_typing_cast_call(gen, node)
    _c = _try_lower_constrained(gen, node)
    if _c:
        return _c
    _dealloc = gen._lower_dealloc_thin_allocation(node)
    if _dealloc is not None:
        return _dealloc
    # `itertools.chain(a, b, ...)`: the elements of each argument in turn. Built eagerly
    # into one list that records its own slot kinds; a generator handle argument is
    # registered first so the run time can drain it.
    if (isinstance(node.func, gimple_ctypes.MemberExpr)
            and _as_str(node.func.member) == 'chain'
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and _as_str(gen.imported_symbols.get(node.func.obj.name, {}).get('module')
                        or node.func.obj.name) == 'itertools'
            and not getattr(node, 'kwargs', None)):
        _ch = gen._call_expr('MojoList *', 'mojo_list_new', [])
        for _ca in node.args:
            _cat, _cav = gen.lower_expr(_ca)
            if gimple_ctypes.TypeLattice.is_generator(_cat) and _cav in gen._generator_var_api:
                _capi = gen._generator_var_api[_cav]
                _cvk = {'int64_t': 0, '_Bool': 1, 'double': 2, 'char *': 3}.get(
                    _as_str(_capi.get('value_ctype') or 'int64_t'))
                _cw = gen._to_int64(_cat, _cav)
                if _as_str(_capi.get('base') or '').startswith('__mgco_') and _cvk is not None:
                    _cw = gen._call_expr('int64_t', 'mojo_gen_note_a3',
                                         [('int64_t', _cw), ('int64_t', gen._new_val('int64_t', str(_cvk)))])
            else:
                _cw = gen._to_int64(_cat, _cav)
            gen._void_call('mojo_chain_extend', [('MojoList *', _ch), ('int64_t', _cw)])
        gen._struct_slot_kinds[_ch] = ginf._RuntimeKinded(['int', 'str'])
        gen._word_mark_slot_kinds(_ch)
        return 'MojoList *', _ch
    # `type.__new__(type, name, bases, ns)` is `type(name, bases, ns)` spelled through the
    # metaclass slot (what `EnumType.__new__` writes as `type.__new__(metacls, ..)`). Only the
    # plain `type` metaclass and a run-time-class metaclass are modelled; a static user metaclass
    # (`class Meta(type)`, stage 4) is refused by name.
    if (isinstance(node.func, gimple_ctypes.MemberExpr)
            and _as_str(node.func.member) == '__new__'
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and node.func.obj.name == 'type'
            and 'type' not in gen.var_types
            and len(node.args) == 4 and not getattr(node, 'kwargs', None)):
        return _lc_type_new(gen, node)
    # `setattr(Cls, name, v)` / `getattr(Cls, name[, d])` / `hasattr(Cls, name)` / `delattr(Cls, name)`
    # where the first argument is a CLASS (a struct name, or `cls` in a classmethod): attributes
    # the class body never declared live in the run-time class table.
    if (isinstance(node.func, gimple_ctypes.IdentExpr)
            and _as_str(node.func.name) in ('setattr', 'getattr', 'hasattr', 'delattr')
            and not gen._locally_binds_name(_as_str(node.func.name))
            and not getattr(node, 'kwargs', None) and node.args
            and _class_struct_of_arg(gen, node.args[0]) is not None):
        _kcls = _lower_class_attr_builtin(gen, node, _as_str(node.func.name))
        if _kcls is not None:
            return _kcls
    # `functools.lru_cache(maxsize=N)(f)` / `functools.cache(f)`: memoization is an
    # optimization with no observable effect here, so the decorated value IS `f`.
    _lc = node.func
    if (isinstance(_lc, gimple_ctypes.CallExpr) and len(node.args) == 1
            and ((isinstance(_lc.func, gimple_ctypes.MemberExpr)
                  and _as_str(_lc.func.member) in ('lru_cache', 'cache')
                  and isinstance(_lc.func.obj, gimple_ctypes.IdentExpr)
                  and _as_str(gen.imported_symbols.get(_lc.func.obj.name, {}).get('module')
                              or _lc.func.obj.name) == 'functools')
                 or (isinstance(_lc.func, gimple_ctypes.IdentExpr)
                     and _as_str(_lc.func.name) in ('lru_cache', 'cache')))):
        return gen.lower_expr(node.args[0])
    # `sys.audit(event, *args)`: this runtime installs no audit hooks, so raising
    # an audit event has no observable effect. Its arguments are still
    # evaluated (side effects, errors) and the call yields None.
    if (isinstance(node.func, gimple_ctypes.MemberExpr)
            and _as_str(node.func.member) == 'audit'
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and (_as_str(gen.imported_symbols.get(node.func.obj.name, {}).get('module') or node.func.obj.name) == 'sys')):
        for _a in node.args:
            gen.lower_expr(_a)
        return 'int64_t', gen._new_val('int64_t', '0')
    # `fnmatch.filter(names, pat)` (POSIX): the runtime's fnmatch(3) filter.
    if (isinstance(node.func, gimple_ctypes.MemberExpr)
            and _as_str(node.func.member) == 'filter'
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and _as_str(gen.imported_symbols.get(node.func.obj.name, {}).get('module')
                        or node.func.obj.name) == 'fnmatch'
            and len(node.args) == 2 and not node.kwargs):
        _nt, _nv = gen.lower_expr(node.args[0])
        _pt, _pv = gen.lower_expr(node.args[1])
        _nl = _nv if gimple_ctypes.TypeLattice.is_list(_nt) else gen._materialize_as_list(_nt, _nv)
        _res = gen._call_expr('MojoList *', 'mojo_fnmatch_filter',
                              [('MojoList *', _nl), ('int64_t', gen._to_int64(_pt, _pv))])
        gen._struct_slot_kinds[_res] = ginf._RuntimeKinded(['int', 'str'])
        gen._word_mark_slot_kinds(_res)
        return 'MojoList *', _res
    _dev = _lower_device_launch(gen, node)
    if _dev is not None:
        return _dev
    if (isinstance(node.func, gimple_ctypes.IdentExpr)
            and node.func.name in ('__mojo_future_add_done_callback',
                                   '__mojo_future_remove_done_callback')
            and len(node.args) == 2):
        return _lower_future_done_callback(gen, node)
    # Step I (create_task/Task/TaskGroup/RaisingTask project):
    # `create_task(f())` / `create_raising_task(f())` where `f` is a
    # supported compiled async function (top-level OR nested — a
    # nested one is only resolvable here while THIS enclosing
    # function's body is being compiled, via gen_module's scoped
    # push into self._async_api — see
    # _compile_nested_async_functions's docstring). Constructs the
    # coroutine via `{base}_start(args...)` (exactly like the
    # generator-call path elsewhere in this method) and schedules it
    # onto Step A's ready queue via `mojo_async_schedule_ready` -- but,
    # unlike `asyncio.run(...)`'s bridge, does NOT drive the scheduler
    # to completion here: real Mojo's own `create_task` returns a
    # `Task` immediately, without blocking, and this project's
    # single-threaded cooperative scheduler only actually RUNS
    # scheduled work when something later drains it (`.wait()` -- see
    # _lower_method_call's own `MojoAsync *`.`wait()` case -- or
    # another `await`). The resulting `MojoAsync *` handle is tracked
    # in self._async_var_api (mirrors self._generator_var_api's
    # identical "value -> api" side-table pattern exactly) so a later
    # `.wait()` on the variable it gets assigned to can recover which
    # extern "C" API/value_ctype to use. No structural difference is
    # made here between `create_task` and `create_raising_task` -- see
    # _lower_method_call's own docstring on why this codegen's promise
    # already stages ANY escaped exception generically regardless of a
    # `raises` annotation, so both map onto the identical handle shape.
    #
    # Checked FIRST, before ANY other dispatch in this method
    # (including the generic-import elaboration a little further
    # down): real Mojo's own `create_task`/`create_raising_task` are
    # themselves imported, generic-looking free functions from
    # `std.runtime.asyncrt` (`create_raising_task[type: Movable,
    # origins: OriginSet](...)`), so `_elaborate_generic_call` would
    # otherwise try to elaborate their REAL body (raw MLIR ops,
    # ThinAllocation, ...) instead of ever reaching this special case
    # — and worse, that path unconditionally lowers every argument
    # (`self.lower_expr(a) for a in node.args`, BEFORE its own
    # try/except) to drive type inference, which would eagerly
    # evaluate `f()` as a value-consuming call and hit THIS module's
    # own, unrelated "async function called as a value" honest
    # refusal a few hundred lines down — a confusing, wrong failure
    # for a perfectly supported create_task/create_raising_task shape.
    # Intercepting here, before that dispatch is even attempted, avoids
    # it entirely rather than trying to special-case around it deeper
    # in the shared generic-elaboration machinery.
    # `_create_task(f(...), desired_worker_id=<hint>)` (test_asyncrt.
    # mojo's `test_create_task_with_affinity_runs_coroutine`) is real
    # Mojo's own affinity-hinted variant of `create_task` -- the hint is
    # documented as purely advisory (correctness must hold whether or
    # not the runtime honours it; see that test's own docstring), and
    # this codegen's scheduler has no worker-affinity concept at all, so
    # the hint is simply dropped (still lowered via `self.lower_expr`
    # for its side effects, matching every other discarded-value
    # argument elsewhere in this file) and the call is treated exactly
    # like a bare `create_task(f(...))` -- an honest, documented
    # simplification (the hint's own contract permits this), not a
    # silent correctness gap.
    # `TaskGroup()` (test_locks.mojo's own idiom: `var tg = TaskGroup();
    # ...; tg.create_task(inc()); ...; tg.wait[origin]()`) -- real
    # Mojo's own `TaskGroup` (std/runtime/asyncrt.mojo) is a genuinely
    # deep struct (raw MLIR ops, an atomic counter, a `_Chain` low-
    # level completion primitive, a `List[_TaskGroupBox]`) nowhere near
    # reachable by this codegen's general (non-async) struct-compiling
    # path -- reinterpreted here exactly like `create_task`/
    # `create_raising_task` already are: not by compiling TaskGroup's
    # REAL body, but as a small set of intrinsics this codegen
    # understands directly. A TaskGroup is represented as a plain
    # `MojoList *` of `(int64_t)` `MojoAsync *` handles (this project's
    # EXISTING mojo_list_new/mojo_list_append_int/mojo_list_get_int/
    # mojo_list_len infrastructure, reused rather than inventing a
    # parallel dynamic-array type -- see CLAUDE.md's consolidation
    # principle) -- `self._taskgroup_var_api` (name -> {'base',
    # 'value_ctype'}, populated lazily by the FIRST `.create_task(...)`
    # call on it, see `_lower_method_call`) tags which names are really
    # task groups, mirroring `self._async_var_api`'s identical name-
    # keyed "value -> api" side-table pattern for a bare `create_task`
    # handle. Every task added to ONE group must compile to the SAME
    # async unit (an honest compile-time refusal if a second, different
    # one is ever added -- see `.create_task()`'s own check below) --
    # real Mojo's TaskGroup allows heterogeneous tasks (type-erased via
    # `_TaskGroupBox`), but every real target shape only ever adds ONE
    # kind of task to a given group, so this narrower contract is
    # honest (a hard refusal, not silent wrongness) rather than solving
    # the fully general heterogeneous case.
    # `collections.deque(...)` / `deque(...)` / `deque[T](...)` -- this
    # codegen represents a deque as a plain MojoList * (append / popleft /
    # appendleft lower onto mojo_list_* in gimple_gen_methods.py). asyncio
    # (queues.py, locks.py) uses deque as a FIFO of Future handles
    # (“COMPILE_FAIL: asyncio/queues.py” gap 2). Route it to the same
    # builtin lowering as list().
    _deque_base = node.func
    if isinstance(_deque_base, gimple_ctypes.SubscriptExpr):
        _deque_base = _deque_base.obj
    if ((isinstance(_deque_base, gimple_ctypes.IdentExpr)
         and _deque_base.name == 'deque'
         and not gen._locally_binds_name('deque'))
        or (isinstance(_deque_base, gimple_ctypes.MemberExpr)
            and _deque_base.member == 'deque'
            and isinstance(_deque_base.obj, gimple_ctypes.IdentExpr)
            and _deque_base.obj.name == 'collections')):
        if len(node.args) <= 1:
            return gen._lower_builtin_list(
                gimple_ctypes.CallExpr(func=gimple_ctypes.IdentExpr(name='list'),
                                       args=list(node.args), kwargs=[]))

    # Awaitable protocol (Future/Event) — BARE free-function call sites on
    # the synchronous compiled path (`create_future()` / `Event()` /
    # `Future()` called with no receiver, e.g. from a struct `__init__` or
    # any ordinary helper). Mirrors gimple_gen_methods.py's member-form
    # sync hook and gimple_gen_coro.py's async-body rewrite; same safety
    # scoping (only when this module emitted a stack-switch coroutine unit,
    # which is exactly when the shim externs are declared), and never when
    # a compiled struct defines its own same-named method/global collides.
    if (isinstance(node.func, gimple_ctypes.IdentExpr)
            and node.func.name in ('create_future', 'Event', 'Future')
            and not node.args and not getattr(node, 'kwargs', None)
            and os.environ.get('MOJO_CORO', 'stackswitch') != 'cpp'
            and (getattr(gen, '_stackswitch_coro_c_units', None)
                 or getattr(gen, '_native_future_bridge', False))
            and node.func.name not in gen.struct_field_types
            and node.func.name not in gen.func_return_types):
        shim = '__mojo_event_new' if node.func.name == 'Event' else '__mojo_future_new'
        return 'int64_t', gen._call_expr('int64_t', shim, [])

    if (isinstance(node.func, gimple_ctypes.IdentExpr) and node.func.name == 'TaskGroup'
            and not node.args and not getattr(node, 'kwargs', None)):
        handle = gen._call_expr('MojoList *', 'mojo_list_new', [])
        gen._taskgroup_var_api[handle] = {'base': None, 'value_ctype': None}
        return 'MojoList *', handle
    _ct_kwargs = getattr(node, 'kwargs', None) or []
    if (isinstance(node.func, gimple_ctypes.IdentExpr) and node.func.name == '_create_task'
            and len(node.args) == 1 and len(_ct_kwargs) == 1
            and _ct_kwargs[0][0] == 'desired_worker_id'):
        gen.lower_expr(_ct_kwargs[0][1])
        node = gimple_ctypes.CallExpr(func=gimple_ctypes.IdentExpr(name='create_task'), args=node.args, kwargs=[])
    if (isinstance(node.func, gimple_ctypes.IdentExpr)
            and node.func.name in ('create_task', 'create_raising_task')
            and len(node.args) == 1 and not getattr(node, 'kwargs', None)):
        return _lc_create_task(gen, node)
    # rebind[T](x) / rebind[downcast[T, Trait]](x): identity in this backend.
    # The downcast-witness form must diagnose when concrete T does not conform
    # to Trait (missing witness table).
    if isinstance(node.func, gimple_ctypes.SubscriptExpr):
        _arm_r = _lcx_subscript_callee(gen, node)
        if _arm_r is not None:
            return _arm_r

    # __get_address_as_owned_value(addr)  →  *(int64_t *)addr
    # Mojo ownership intrinsic: load the value at a raw-pointer address.
    if isinstance(node.func, gimple_ctypes.IdentExpr) and node.func.name == '__get_address_as_owned_value' \
            and len(node.args) == 1:
        at, av = gen.lower_expr(node.args[0])
        ptr = gen._new_temp('int64_t *')
        gen._safe_coerce_emit(at, 'int64_t *', av, ptr)
        val = gen._new_temp('int64_t')
        build.assign(gen, f'{val}', f'*{ptr}')
        return 'int64_t', val
    if isinstance(node.func, gimple_ctypes.SubscriptExpr) and isinstance(node.func.obj, gimple_ctypes.IdentExpr) \
            and node.func.obj.name in ('external_call', '_external_call_const'):
        return gen._lower_external_call(node)
    mlir_call = gen._maybe_lower_mlir_op(node)
    if mlir_call is not None:
        return mlir_call
    # Dependent-return iterator factory (`peekable(l)`, `enumerate(l)`,
    # `take(l, 3)`, ...): the RETURN type depends on the container argument's
    # static type, which the `.o` route erases to a boxed int64_t (so
    # `next(<local>)` below would refuse). `elab_intu._seed_factories`
    # evaluated the dependency, spliced the wrapper struct in-TU, and filed a
    # record per call site — this branch reconstructs the factory body from
    # it. It must precede the `_imported_generic_structs` /
    # `_imported_overloads` / `_imported_generics` arms: those would
    # re-elaborate the factory on the `.o` route and hand back the erased
    # type. A miss (no record — the call site was refused, e.g. a parameter
    # container) falls through to those arms unchanged.
    if isinstance(node.func, gimple_ctypes.IdentExpr):
        _fc_name = node.func.name
    elif (isinstance(node.func, gimple_ctypes.SubscriptExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)):
        # The explicit type-arg spelling (measured 2026-10-21 (further):
        # `take_while[less_than_5](nums)` — a FUNCTION passed as a type
        # argument). Same record; the key folds the type arg into the
        # signature (factory_call_key), so a miss here is exactly the
        # pre-subpath fall-through.
        _fc_name = node.func.obj.name
    else:
        _fc_name = None
    if _fc_name is not None:
        _fk = iter_factory.factory_call_key(_fc_name, node)
        _frec = getattr(gen, '_intu_factory_records', {}).get(_fk)
        if _frec is not None:
            # PART 6 (2026-10-23, family S): the hand-built enumerate PAIR
            # record — its wrapper is not a spliced in-TU struct, so
            # `_lower_factory_call` cannot reconstruct it; build the pair
            # directly from the lowered inner iterator instead.
            if _frec.get('kind') == 'siter_enum':
                _se = _lower_siter_enum_call(gen, node)
                if _se is not None:
                    return _se
            _fr = _lower_factory_call(gen, node, _frec)
            if _fr is not None:
                return _fr
            # A record exists but the container's C shape is not the one this
            # reconstruction expresses (a borrowed container that is not a
            # MojoList, an owned container that boxed to a non-pointer). Fall
            # through to the arms below — the call site behaves exactly as it
            # did before this module existed (honest refusal), no partial C.
    # PART 6 (2026-10-23, family S): `List[Byte](<bytes iterator>)` — the
    # hand-built collector (the argument lowers to the in-TU `_SIterBytes *`
    # only through this pass's char* table branch, so this gate is the
    # subset's exact shape; any other `List[X](...)` spelling falls through
    # to the arms below byte-identically). The gate inspects the argument
    # STRUCTURALLY before lowering anything: the first version lowered the
    # whole argument here to test its type and then fell through, so the
    # downstream arms lowered it a SECOND time — every `List[Int]([1, 2,
    # 3, 4, 5])` site in the tree double-evaluated its literal (measured in
    # test/collections/test_asan_annotations_list: +108 lines, an extra
    # `mojo_list_new` + append group + set_kinds per site, the leaked first
    # copy), and a non-`bytes()` member-argument (a dynamic dispatch call)
    # would have run twice. Structural check + receiver char* check first;
    # only the pinned shape lowers (the receiver is read once here and once
    # inside the call — a local read both times in the measured shape), and
    # `_lower_siter_collect_list` returns unconditionally, so nothing behind
    # this gate ever sees its argument pre-lowered.
    if (isinstance(node.func, gimple_ctypes.SubscriptExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and node.func.obj.name == 'List'
            and len(node.args) == 1
            and not (getattr(node, 'kwargs', None) or [])
            and isinstance(node.args[0], gimple_ctypes.CallExpr)
            and isinstance(node.args[0].func, gimple_ctypes.MemberExpr)
            and getattr(node.args[0].func, 'member', None) == 'bytes'
            and not node.args[0].args
            and not (getattr(node.args[0], 'kwargs', None) or [])):
        _rt0, _rv0 = gen.lower_expr(node.args[0].func.obj)
        if gimple_ctypes.TypeLattice.is_cstr(_rt0):
            _at0, _av0 = gen.lower_expr(node.args[0])
            if gimple_ctypes.TypeLattice.is_siter_bytes(_at0):
                _lc = _lower_siter_collect_list(gen, _av0)
                if _lc is not None:
                    return _lc
    # A `.mojoc` struct record carries no template, but a `Struct[Args](...)`
    # naming one still has a bracket bound to check — route it through the
    # same arm so `_ensure_generic_struct` can refuse a non-conforming type
    # argument with the ordinary conformance diagnostic.
    _mojoc_structs = getattr(gen, '_mojoc_structs', None) or {}
    if (isinstance(node.func, gimple_ctypes.SubscriptExpr) and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and (node.func.obj.name in gen._imported_generic_structs
                 or node.func.obj.name in _mojoc_structs)) or \
           (isinstance(node.func, gimple_ctypes.IdentExpr) and (
                node.func.name in gen._imported_generic_structs
                or node.func.name in _mojoc_structs)):
        # The BARE-name form (`ThinAllocation(unsafe_owned_ptr=x)`) is the
        # common spelling in the stdlib — Mojo writes the constructor's types
        # in the parameters, so the bracket arguments are usually omitted
        # entirely. Without this arm every one of those fell through to the
        # ordinary call path and emitted a bare call to a symbol nothing
        # defines; `elaborate_generic_struct_inferred` recovers the type args
        # from the `__init__` annotations. See
        # bugs/imported-generic-elaboration-defect.
        res = gen._elaborate_generic_struct_call(node)
        if res is not None:
            return res
    if isinstance(node.func, gimple_ctypes.IdentExpr) and node.func.name in gen._imported_overloads:
        res = gen._elaborate_overload_call(node)
        if res is not None:
            return res
    _gen = (isinstance(node.func, gimple_ctypes.SubscriptExpr) and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and node.func.obj.name in gen._imported_generics) or \
           (isinstance(node.func, gimple_ctypes.IdentExpr) and node.func.name in gen._imported_generics)
    # A call to a SIBLING generic of the instantiation this unit is compiling
    # (monomorphize.instantiate's `generic_paths`), bracketed or bare: the
    # sibling map is only ever non-empty inside an isolated instantiation TU,
    # and a call that cannot elaborate declines and takes the ordinary path
    # (see emit_resolve._elaborate_generic_call). A BARE call that names the
    # instantiation's own function (`sin(...)` inside `sin_5_...`'s body) is a
    # self-call, not a sibling call: it keeps the ordinary stub the same way
    # every other bare self-call in this gate does (a live one is
    # unmaterializable — the bracketed form carries the self-recursion
    # diagnostic, `self_recursive_uninstantiable`; a comptime-dead one must
    # not fail the build — measured on std.math's `sin`, whose narrowing arm
    # `comptime if size_of[dtype]() < size_of[.float32](): return sin(...)`
    # is dead for every dtype >= .float32 and elaborating it raised the
    # self-recursion refusal on an ordinary `from std.math import sin` module).
    _sib = getattr(gen, '_sibling_generic_paths', None) or {}
    _cfn = getattr(gen, 'current_func_name', None)
    _bare = node.func.name if isinstance(node.func, gimple_ctypes.IdentExpr) else None
    _bare_self = _bare is not None and bool(_cfn) and (
        _bare == _cfn or _cfn.startswith(_bare + '_'))
    _gen = _gen or (isinstance(node.func, gimple_ctypes.SubscriptExpr)
                    and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
                    and node.func.obj.name in _sib) \
        or (_bare is not None and _bare in _sib and not _bare_self)
    if _gen:
        # Elaboration runs first: it is where an instance's own diagnostics
        # (a failing `comptime assert` in its body) are raised. When it
        # succeeds for a bracketed call to this module's OWN generic, the
        # instance is compiled into its own object (recorded on
        # `gen._link_objects`), which this single-unit text cannot carry, so
        # the call would reach an undefined symbol. Refuse then. An elaborated
        # instantiation keeps elaborating its module's sibling generics
        # (`_sibling_generic_paths`): that is its own instance chain.
        res = gen._elaborate_generic_call(node)
        if res is not None:
            if not getattr(gen, '_is_elaborated_instantiation', False):
                _refuse_in_process_bracket_call(gen, node)
            return res
    # Bracket call to a nested async function/closure with its OWN
    # comptime bracket parameter(s), e.g. test_asyncrt.mojo's
    # `test_asyncrt_add[1](rhs)` (`test_asyncrt_add` is a sibling
    # nested `async def` inside the SAME enclosing function currently
    # being compiled — see gen_module's "Async closures/functions
    # NESTED INSIDE A TOP-LEVEL FUNCTION" discovery pass). The bracket
    # argument(s) were threaded through as ordinary trailing
    # parameters at definition time (in comptime_params order, before
    # any free-variable captures) — forward them here the same way.
    if isinstance(node.func, gimple_ctypes.SubscriptExpr) and isinstance(node.func.obj, gimple_ctypes.IdentExpr):
        _arm_r = _lc_async_closure_subscript_call(gen, node)
        if _arm_r is not None:
            return _arm_r
    # bytes.fromhex / bytes.maketrans — the two CLASS-level constructors /
    # helpers with no receiver. Attribute reads on the builtin `bytes`
    # object itself have no other lowering, so they used to vanish and the
    # whole call expression came out as nothing.
    if (isinstance(node.func, gimple_ctypes.MemberExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and node.func.obj.name in ('bytes', 'bytearray')
            and not gen._locally_binds_name(node.func.obj.name)):
        _arm_r = _lc_bytes_static_helper(gen, node)
        if _arm_r is not None:
            return _arm_r

    # `itertools.filterfalse(f, xs)` — the QUALIFIED spelling, which is the
    # one `Lib/importlib/resources/_common.py:105` uses. Placed with the
    # other module-member call shapes above (`bytes.fromhex`,
    # `collections.Counter`) because it is the same kind of thing: a member of
    # an imported module object that this codegen models itself rather than
    # routing to `_lower_method_call`, which would treat the module as a
    # receiver value.
    if (isinstance(node.func, gimple_ctypes.MemberExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and node.func.obj.name == 'itertools'
            and node.func.member == 'filterfalse'
            and not gen._locally_binds_name('itertools')
            and 'filterfalse' not in gen.func_return_types
            and 'filterfalse' not in getattr(gen, '_imported_func_home', ())
            and 'filterfalse' not in getattr(gen, '_own_imported_func_home', ())):
        return _lower_itertools_filterfalse(gen, node)

    if isinstance(node.func, gimple_ctypes.MemberExpr):
        return _lc_member_callee_builtins(gen, node)
    # Subscripted method call: obj.method[TypeParam](...) — unwrap type param and route as method call.
    # A method whose comptime bracket parameter is function-typed and
    # actually used (registered in _method_threaded_comptime_params —
    # see its docstring / bugs/CODEGEN_device_context_captured_function_
    # parameter_closures_broken.md's Repro 1) is compiled with that
    # parameter as an ordinary TRAILING C parameter (_gen_struct_method),
    # so the bracket argument(s) here must be forwarded as extra
    # positional args, in the same order as the method's own
    # comptime_params — dropping them silently (the pre-existing
    # behavior, still correct for every OTHER bracket parameter: a pure
    # type-bound never referenced as a plain identifier, or an Int/Bool/
    # other comptime parameter this narrow mechanism doesn't touch)
    # left `func` unresolved inside the method body / its nested
    # closures, emitted as a bogus, never-defined bare C identifier call.
    # Python collections-module constructors: collections.Counter[T](...),
    # collections.defaultdict(...) / collections.OrderedDict(...) — in
    # bracketed AND bare form. These used to fall through to the
    # subscripted-MemberExpr METHOD dispatch below (receiver = the module
    # object's own boxed handle), whose generic fallback just ECHOED the
    # receiver back ("int64_t.Counter() stubbed") — so `stats =
    # collections.Counter[str]()` bound the MODULE handle itself as the
    # "counter", and every later `stats[k] += ...` store then wrote
    # through a bogus pointer (segfault; real repro:
    # Tools/scripts/summarize_stats.py's load_raw_data). A Counter IS a
    # dict in this codegen's model (str keys, subscript read/write, +=)
    # — construct a real MojoDict. The bracket parameter(s) are a typing
    # alias at runtime (real Python: `Counter[str]` is just Counter), so
    # they're lowered-and-discarded exactly like the List[T]/Dict[K,V]
    # block below.
    if ((isinstance(node.func, gimple_ctypes.MemberExpr)
         and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
         and node.func.obj.name == 'collections'
         and node.func.member in ('Counter', 'defaultdict', 'OrderedDict'))
        or (isinstance(node.func, gimple_ctypes.SubscriptExpr)
            and isinstance(node.func.obj, gimple_ctypes.MemberExpr)
            and isinstance(node.func.obj.obj, gimple_ctypes.IdentExpr)
            and node.func.obj.obj.name == 'collections'
            and node.func.obj.member in ('Counter', 'defaultdict', 'OrderedDict'))):
        t = gen._rt_call('MojoDict *', 'mojo_dict_new', [])
        for a in node.args: gen.lower_expr(a)
        return 'MojoDict *', t
    if (isinstance(node.func, gimple_ctypes.SubscriptExpr) and isinstance(node.func.obj, gimple_ctypes.MemberExpr)
            and node.func.obj.member in ('bitcast', 'unsafe_ptr_cast') and not node.args):
        _arm_r = _lc_pointer_bitcast(gen, node)
        if _arm_r is not None:
            return _arm_r
    if isinstance(node.func, gimple_ctypes.SubscriptExpr) and isinstance(node.func.obj, gimple_ctypes.MemberExpr):
        return _lc_generic_method_call(gen, node)
    # `UnsafePointer(to=x)` / `Pointer(to=x)` / `OwnedPointer(to=x)` /
    # `ArcPointer(to=x)` — the PLAIN-CALL keyword-argument constructor shape
    # (no `[T]` subscript), real Mojo's and this project's own
    # myinterpreter.py `_MojoUnsafePointerType.__call__(self, to=None,
    # **kwargs)` idiom for "address of a local". Previously this shape
    # matched none of `_lower_call`'s dispatch branches (only the
    # SubscriptExpr form `UnsafePointer[T](x)`, handled by
    # `_lower_pointer_ctor` above, was recognized) and fell all the way to
    # the generic "unresolved call" default, silently dropping the `to=`
    # argument entirely and yielding a null/zero pointer with no diagnostic.
    if (isinstance(node.func, gimple_ctypes.IdentExpr)
            and node.func.name in ('UnsafePointer', 'OwnedPointer', 'ArcPointer', 'Pointer')
            and len(node.args or []) == 0):
        _arm_r = _lc_pointer_ctor_to_kwarg(gen, node)
        if _arm_r is not None:
            return _arm_r
    # A module-local `alias` naming a constructible type, used as the callee
    # of a constructor call (`F2(1.0)`): expand to the aliased type's text
    # and dispatch through the existing SIMD/Scalar and Array/FixedSizeArray
    # constructor arms below. Scoped to the callee position; a local variable
    # of the same name shadows the alias and must not be rewritten.
    if isinstance(node.func, gimple_ctypes.IdentExpr):
        _alias_name = _as_str(node.func.name)
        _type_aliases = getattr(gen, '_type_aliases', None)
        if (_alias_name and _type_aliases and _alias_name in _type_aliases
                and _alias_name not in getattr(gen, 'var_types', {})):
            _alias_target = _type_aliases.get(_alias_name)
            if _alias_target:
                try:
                    _alias_stmts = N.Parser(N.py_tokenize(str(_alias_target))).parse_module()
                    if (_alias_stmts and isinstance(_alias_stmts[0], gimple_ctypes.ExprStmt)):
                        _alias_func = _alias_stmts[0].value
                        if (isinstance(_alias_func, gimple_ctypes.SubscriptExpr)
                                and isinstance(_alias_func.obj, gimple_ctypes.IdentExpr)
                                and _as_str(_alias_func.obj.name) in (
                                    'SIMD', 'Scalar', 'Array', 'FixedSizeArray')):
                            try:
                                import dataclasses as _dc
                                node = _dc.replace(node, func=_alias_func)
                            except Exception:
                                _node2 = gimple_ctypes.CallExpr(
                                    func=_alias_func,
                                    args=getattr(node, 'args', None),
                                    kwargs=getattr(node, 'kwargs', None),
                                    line=getattr(node, 'line', 0),
                                    col=getattr(node, 'col', 0),
                                )
                                node = _node2
                except Exception:
                    pass
    # Generic container constructors: List[T](...), Dict[K,V](...), Set[T](...), Optional[T](...)
    if isinstance(node.func, gimple_ctypes.SubscriptExpr) and isinstance(node.func.obj, gimple_ctypes.IdentExpr):
        _arm_r = _lcx_generic_ctor(gen, node)
        if _arm_r is not None:
            return _arm_r
    # Bare `Set(<set value>)` copy constructor (measured 2026-10-21
    # (further): `Set(Set[Int](1, 2, 3))` in test/collections/test_set —
    # the pre-fix shape emitted a bare extern `Set` that nothing defines,
    # an undefined symbol at link): the single argument is a set value, the
    # result is its copy — the runtime's mojo_set_copy. Any other argument
    # type falls through to the ordinary call path (the pre-fix behavior).
    if (isinstance(node.func, gimple_ctypes.IdentExpr)
            and node.func.name == 'Set' and len(node.args) == 1
            and len(node.kwargs or []) == 0):
        at, av = gen.lower_expr(node.args[0])
        if gimple_ctypes.TypeLattice.is_set(at):
            t = gen._rt_call('MojoSet *', 'mojo_set_copy', [f"{av}"])
            gen._note_fresh_result(t)
            return 'MojoSet *', t
    if (isinstance(node.func, gimple_ctypes.SubscriptExpr)
            and isinstance(node.func.obj, gimple_ctypes.IdentExpr)
            and node.func.obj.name == 'llvm_intrinsic'):
        return _lower_llvm_intrinsic(gen, node)
    # `type_of(x)(v)`: the value `v` converted to the type of `x` (the stdlib's
    # idiom for the element type of a SIMD operand). Lowered directly; a runtime
    # `type_of` symbol does not exist.
    if (isinstance(node.func, gimple_ctypes.CallExpr)
            and isinstance(node.func.func, gimple_ctypes.IdentExpr)
            and node.func.func.name == 'type_of'
            and len(node.func.args) == 1 and len(node.args) == 1
            and not gen._locally_binds_name('type_of')):
        ot, _ov = gen.lower_expr(node.func.args[0])
        vt, vv = gen.lower_expr(node.args[0])
        return ot, gen._cast(ot, f"{vv}")
    if not isinstance(node.func, gimple_ctypes.IdentExpr):
        return _lc_non_ident_callee(gen, node)

    fname_raw = gen._ident_call_name(node.func)
    # `fk = frozendict.fromkeys` / `dk = dict.fromkeys` callable-value calls
    # (Python 3.15 frozendict support). Tracked by emit_stmts/emit_exprs.
    if isinstance(node.func, gimple_ctypes.IdentExpr) and isinstance(fname_raw, str):
        _arm_r = _lcx_fromkeys_callee(gen, node, fname_raw)
        if _arm_r is not None:
            return _arm_r
    # `String(x)` is the same operation as `str(x)`, and the interpreter
    # already treats it that way (`String(7)` -> '7' — see
    # myinterpreter's _setup_builtins). Normalize the name here, ONCE, so
    # every `str` special case below applies to the capitalized spelling
    # too, instead of each needing its own duplicate.
    #
    # Without it, `String(i)` fell through to the generic call path and was
    # emitted as a plain C cast of the argument — `"item" + String(i)`
    # became `mojo_str_cat("item", (char *)(int64_t)i)`, concatenating the
    # raw pointer/integer bits as a string (real repro: a generator building
    # 'item0'/'item1'/'item2' printed 'item' three times, then would have
    # crashed on a real pointer value).
    #
    # ONE argument only. `String(a, b, c, ...)` is real Mojo's multi-part
    # string builder (static_tuple.mojo's `return String("StaticTuple[",
    # reflect[...].name(), ", ", ...)`), NOT a `str()` call — aliasing it
    # routed those to `mojo_str` and produced "too many arguments to
    # function 'mojo_str'; expected 1, have 6" across a dozen stdlib files.
    # Those keep whatever lowering they had before.
    #
    # `Int`/`Float`/`Bool` are deliberately NOT aliased, even though the
    # interpreter maps them to `int`/`float`/`bool`: this codegen's own
    # generic call path already lowers them correctly, including for a
    # STRUCT argument (`Int(BFloat16(3.0))` in
    # test/builtin/test_bfloat16.mojo), where the `int` builtin's
    # stringifying path instead emitted "cannot convert to a pointer type".
    # Only `String` had a real wrong-answer bug to fix.
    #
    # Gated on the name not being locally bound, exactly like every
    # `str`/`int`/... special case below: a module may define its own
    # `def String(...)` (Lib/locale.py defines its own `str`), and the
    # alias must not steal that call.
    if (fname_raw == 'String' and len(node.args) == 1
            and not gen._locally_binds_name('String')
            and not gen._locally_binds_name('str')):
        fname_raw = 'str'
    # `String(py=<box>)` — the PythonObject -> String conversion (2026-10-
    # 21 part 4, further, test_python_object): the value arrives ONLY
    # through the `py=` kwarg (no positional arg), so the positional
    # `String(x)` rename above never fires here. The runtime answers the
    # box by class: a registered list reprs through its per-slot kinds
    # (`[1, 2, 3, "food"]` -> `[1, 2, 3, 'food']` — measured: test_setitem),
    # a string pointer is its content, a number its decimal, 0 -> None.
    if (fname_raw == 'String' and not node.args
            and not gen._locally_binds_name('String')
            and _py_kwarg(node) is not None):
        _bt, _bv = gen.lower_expr(_py_kwarg(node))
        _b64 = gen._to_int64(_bt, _bv)
        _b64v = gen._new_val('int64_t', _b64)
        return 'char *', gen._call_expr('char *', 'mojo_pyobject_str',
                                        [('int64_t', _b64v)])
    if fname_raw.startswith('mojo_python_'):
        gen._python_api_needed = True
    # An async closure NESTED INSIDE THIS METHOD (device_context.mojo's
    # `async def wrapper(...) capturing -> None:` shape — see
    # gen_module's dedicated discovery pass / _async_closure_api).
    # Constructs via `{base}_start(<ordinary args>, <captures>)`,
    # mirroring the top-level-async-function construct convention
    # exactly (Step B: never runs the body immediately). Captures are
    # read HERE, at the call site, as ordinary already-in-scope
    # identifiers (this method's own param/threaded-comptime-param) —
    # not pre-populated into an env struct at the nested `async def`
    # statement itself (see _gen_stmt_FunctionDef's matching skip).
    _acl_key = (gen.current_func_name, fname_raw)
    if _acl_key in gen._async_closure_api:
        handle, vct = gen._lower_async_closure_construct(_acl_key, node)
        if not gimple_ctypes.TypeLattice.is_void(vct):
            raise RuntimeError(
                "cannot compile module: call to nested async closure "
                f"{fname_raw!r} whose result is consumed as a value "
                "and carries a real return value — this codegen has no "
                "await/top-level-run mechanism yet to drive a nested "
                "async closure to completion and read a real value "
                "back out of it; only a void-returning nested async "
                "closure (device_context.mojo's own shape) may have its "
                "raw, un-driven handle captured this way")
        return 'MojoAsync *', handle
    # Milestone B: `counter()` where `counter` is a supported generator
    # function — constructs the coroutine (via its C++20-emitted
    # `<base>_start()`) WITHOUT running any body code yet, matching real
    # Python/Mojo "calling a generator function returns a generator
    # object" semantics. Checked before every other CallExpr special
    # case below (mirrors how `_gen_for_iter`'s .finditer() structural
    # check runs before the generic path) since a generator call must
    # never fall through to the ordinary function-call lowering (there is
    # no ordinary C function with this name to call — see gen_module's
    # Phase 2a skip for _supported_generators).
    # A nested generator that reads enclosing names (see
    # _compile_nested_generator_closures), called from the def that encloses
    # it. Keyed like the nested async closure below, so it cannot collide
    # with a same-named generator elsewhere.
    _ng_key = (gen.current_func_name, fname_raw)
    if _ng_key in gen._nested_generator_api:
        return 'MojoGenerator *', _emit_nested_generator_start_call(
            gen, node, gen._nested_generator_api[_ng_key])
    if fname_raw in gen._generator_api:
        return 'MojoGenerator *', _emit_generator_start_call(
            gen, node, gen._generator_api[fname_raw], fname_raw)
    # A coroutine nested INSIDE an ordinary function (`@parameter async def
    # wrapper()` / a nested `async def gen()`), whose call site coro.py's
    # `_rewrite_asyncio_run` has ALREADY rewritten from the bare name to
    # the QUALIFIED `{base}_start(...)` -- two different enclosing
    # functions may each define a same-named nested helper, so a bare-name
    # lookup cannot work (see `_hoist_nested_async`'s own docstring, and
    # cpp_async's identical `_ss_base` recovery for the same reason).
    # The bare-name dispatch above can therefore not see it, and without
    # this branch the call fell through to the ordinary function-call
    # lowering: the handle was constructed (func_return_types says
    # `MojoGenerator *`) but NOTHING recorded which generator it is, so
    # every later consumer of the value — `async for x in gen():` in the
    # enclosing function above all — found no api in `_generator_var_api`
    # and dropped the loop body with a `mojo_unsupported_iter` warning.
    # That is a real silent miscompile: the shape -- a nested async
    # GENERATOR consumed by `async for` in its own enclosing function --
    # prints 0 in the compiled program where CPython prints 11, exit 0,
    # no error.
    #
    # Keyed on the STRIPPED `_start` name rather than a bare name, so it
    # is exactly the set of NESTED bases (a top-level generator registers
    # under its bare name and is handled above), and gated on the callee's
    # own registered return type so an ordinary function that happens to be
    # spelled `<something>_start` can never be mistaken for one.
    _ss_base = (fname_raw[:-len('_start')] if fname_raw.endswith('_start')
                else None)
    if (_ss_base is not None and _ss_base in gen._generator_api
            and gimple_ctypes.TypeLattice.is_generator(gen.func_return_types.get(fname_raw))):
        return 'MojoGenerator *', _emit_generator_start_call(
            gen, node, gen._generator_api[_ss_base], _ss_base)
    # The same construction under its SYMBOL name, `__mgco_<name>_start`:
    # coro.py's `await f(args)` / `async for x in f(args)` lowering emits that
    # spelling, and a top-level coroutine is registered under its bare name,
    # so neither lookup above finds it. Without this the call fell through to
    # an ordinary call that passed the arguments flat -- `await total(1, 2,
    # 3)` against a `*xs` coroutine became `__mgco_total_start(1)`, silently
    # dropping 2 and 3. Matched on the api's own `base`, the one the
    # coroutine's `_start` symbol was emitted under.
    if (fname_raw.endswith('_start')
            and gimple_ctypes.TypeLattice.is_generator(gen.func_return_types.get(fname_raw))):
        _sym_api = _generator_api_for_start_symbol(gen, fname_raw)
        if _sym_api is not None:
            return 'MojoGenerator *', _emit_generator_start_call(
                gen, node, _sym_api, _sym_api['base'])
    # Same construction, but the callee is a generator this module only
    # knows through an (optionally aliased) cross-module import (`from a
    # import walk as walk_a`): _imported_generator_bindings — populated at
    # each FromImportStmt site from the whole-program _generator_home_api
    # registry, keyed (defining module's qualifier, ORIGINAL function
    # name) so two sibling modules' same-named generators stay distinct —
    # carries the defining module's own api entry ('base' is already the
    # DEFINING module-qualified `_mojogen_<qual>_<name>`, matching the
    # coroutine translation unit that module's compile emitted). Without
    # this branch the call fell through to the ordinary-function lowering,
    # emitting a call to a plain `<qual>_<name>_<overload-suffix>` symbol
    # no module ever defines ("too many arguments to function 'a_walk_...';
    # expected 0" — Phase 2a skips ordinary emission for compiled
    # generators, and the arity came from a guessed bare extern).
    # func_param_types/_func_param_defaults are per-GimpleGen (the api's
    # params were registered in the DEFINING temp_gen's own dicts), so the
    # binding's own 'params'/'defaults' snapshot seeds THIS gen's dicts
    # before emission — setdefault, never overwrite: a same-named local
    # definition must keep winning (it takes the _generator_api branch
    # above first anyway).
    _imp_gen_api = getattr(gen, '_imported_generator_bindings', {}).get(fname_raw)
    if _imp_gen_api is not None:
        gen.func_param_types.setdefault(
            f"{_imp_gen_api['base']}_start", list(_imp_gen_api.get('params') or []))
        if _imp_gen_api.get('defaults'):
            gen._func_param_defaults.setdefault(
                f"{_imp_gen_api['base']}_start", list(_imp_gen_api['defaults']))
        return 'MojoGenerator *', _emit_generator_start_call(
            gen, node, _imp_gen_api, fname_raw)
    # Step B (revised — see bugs/CODEGEN_compiled_async_eager_execution_
    # semantic_mismatch.md): `f()` where `f` is a supported compiled
    # async function, with its result actually CONSUMED as a value
    # (assigned, passed as an argument, ...). Calling an async function
    # NEVER runs its body — it produces a not-yet-started coroutine
    # object (real Python semantics; this project's own interpreter's
    # MojoCoroutine matches). The correct lowering is therefore to
    # CONSTRUCT the coroutine handle ({base}_start) and return it as a
    # first-class MojoAsync* value — the body never runs until/unless
    # something later drives it (await / a top-level driver). Used for
    # real by types.py's metaprogramming idiom
    # `async def _c(): pass; _c = _c()` (a coroutine object created for
    # type(_c)/.close() without ever being run).
    if fname_raw in gen._async_api:
        api = gen._async_api[fname_raw]
        arg_pairs = [gen.lower_expr(a) for a in node.args]
        _async_star = api.get('star_slot')
        if _async_star is not None:
            # Do not pack spread-arg calls (element count unknown at compile time).
            _can_pack = True
            for _a in (getattr(node, 'args', None) or []):
                if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '*':
                    _can_pack = False
                    break
            if _can_pack:
                arg_pairs = _pack_generator_star_args(gen, arg_pairs, _async_star)
        handle = gen._call_expr('MojoAsync *', f"{api['base']}_start", arg_pairs)
        gen._async_var_api[handle] = api
        return 'MojoAsync *', handle
    # next(g) where `g` is (or holds) a MojoGenerator* — the compiled-
    # generator "first-class value" gap (bugs/CODEGEN_compiled_generator_
    # not_first_class_value.md, second failure): previously `next` had NO
    # real lowering at all anywhere in this file (only a variadic FIXME
    # extern declaration for the generic builtin — see the `next` entry
    # in the always-declared-externs table — that has no definition
    # anywhere and fails at LINK time, not compile time, for ANY use of
    # next(), not just on generators; confirmed via grep, there is no
    # pre-existing "next() on some other iterable type" convention to
    # reuse here). Mirrors _gen_for_generator_iter's own resume()/value()
    # driving exactly (same "returns 2 things" scheme, not invented
    # fresh), but signals exhaustion as a real StopIteration exception
    # via the SAME mojo_exc_type_set()/mojo_raise() mechanism
    # _gen_stmt_RaiseStmt uses for `raise StopIteration`, rather than a
    # third, novel signaling convention — so `except StopIteration:`
    # around a next() call in the same function catches it correctly.
    # `next(<generator expression>[, default])` — checked before the two
    # MojoGenerator* forms below, which only match a real coroutine handle
    # and would otherwise let a comprehension argument fall through to the
    # undefined variadic `next(...)` stub. See _lower_next_over_comprehension.
    if (fname_raw == 'next' and 1 <= len(node.args) <= 2
            and isinstance(node.args[0], gimple_ctypes.Comprehension)
            and not gen._locally_binds_name('next')):
        return _lower_next_over_comprehension(gen, node)
    # `next(iter(x))` — the ordinary Python spelling of "some element of x",
    # over a set or a list. See _lower_next_iter_container. The container's
    # type is decided WITHOUT lowering it here: `lower_expr` has side effects
    # (it emits statements and allocates temps), so probing with it and then
    # falling through would emit the same code twice — the hazard the
    # SubscriptExpr-callee branch's own comment spells out.
    #
    # Two side-effect-free ways to learn it, in order. The tables are exact
    # for a bare name (`x`), which is what this branch originally accepted and
    # is still the common case. `_quick_type` is a pure static estimator —
    # it reads tables and dispatches on node shape, emitting nothing — so it
    # is equally safe as a probe, and it is what covers an `x` that is itself
    # an expression: `next(iter(d.items()))`, `next(iter(HOSTS[p].keys()))`.
    # That is not a rare spelling to decline: reading a dict's first entry
    # with it is the ordinary Python idiom, and refusing it pushed the
    # whole-module refusal onto real files
    # (`Apple/__main__.py`'s `next(iter(slice_parts.items()))`).
    if (fname_raw == 'next' and 1 <= len(node.args) <= 2
            and isinstance(node.args[0], gimple_ctypes.CallExpr)
            and isinstance(node.args[0].func, gimple_ctypes.IdentExpr)
            and node.args[0].func.name == 'iter'
            and len(node.args[0].args) == 1
            and not gen._locally_binds_name('next')):
        _it_inner = node.args[0].args[0]
        if isinstance(_it_inner, gimple_ctypes.IdentExpr):
            _it_name = _it_inner.name
            _it_at = (_elem_name(gen.var_types.get(_it_name))
                      or getattr(gen, '_global_var_types', {}).get(_it_name)
                      or getattr(gen, '_actual_types', {}).get(_it_name) or '')
        else:
            try:
                _it_at = gen._quick_type(_it_inner)
            except Exception:
                _it_at = ''
        if (gimple_ctypes.TypeLattice.is_set(_it_at) or gimple_ctypes.TypeLattice.is_list(_it_at)):
            return _lower_next_iter_container(gen, node)
    # `next(it)` / `next(it, default)` on a resumable list-iterator local
    # (bound earlier by `it = iter(<list>)`, tracked in `_list_iter_cursor`).
    # Reads the element at the shared cursor and advances it; exhaustion
    # raises a real tagged StopIteration via the SAME mojo_exc_type_set()/
    # mojo_raise() path `raise StopIteration` and next()-on-a-generator use
    # (so an enclosing `except StopIteration:` catches it), unless a 2nd
    # `default` argument opts out — real Python `next(it, default)` semantics.
    if (fname_raw == 'next' and 1 <= len(node.args) <= 2
            and isinstance(node.args[0], gimple_ctypes.IdentExpr)
            and itc.cursor_for(gen, gen._cname(node.args[0].name)) is not None
            and not gen._locally_binds_name('next')):
        return _lower_next_iter_cursor(
            gen, node, itc.cursor_for(gen, gen._cname(node.args[0].name)),
            node.args)
    # `next(<bare list>)`: map/filter materialize to a list but Python still
    # treats the binding as a single-pass iterator. Bind its cursor on first
    # use, so a later `list(it)` consumes the tail, not the whole list again.
    if (fname_raw == 'next' and 1 <= len(node.args) <= 2
            and isinstance(node.args[0], gimple_ctypes.IdentExpr)
            and not gen._locally_binds_name('next')):
        if _bare_list_is_single_pass(gen, node.args[0].name):
            return _lower_next_iter_cursor(
                gen, node, _bind_bare_list_cursor(gen, node.args[0].name),
                node.args)
    if fname_raw == 'next' and len(node.args) == 1:
        at, av = gen.lower_expr(node.args[0])
        at = gen._get_actual_type(at, av)
        if gimple_ctypes.TypeLattice.is_generator(at):
            api = gen._generator_var_api.get(av)
            if api is not None:
                return _lower_generator_next(gen, av, api)
            gimple_ctypes._debug_note('next() on MojoGenerator* with no known _generator_var_api entry '
                        '(unreachable in normal use — see assign-then-next() propagation)', av)
    # next(g, default) — same MojoGenerator* driving as the 1-arg form
    # above, but exhaustion returns `default` instead of raising
    # StopIteration (real Python semantics: the 2-arg form is exactly
    # how callers opt OUT of the exception — e.g. importlib/resources/
    # _itertools.py's `first_value = next(it, default)`). Before this,
    # the 2-arg form fell through to the SAME declared-but-never-
    # defined variadic `next(...)` stub the 1-arg form used to hit
    # (undefined symbol at link time), since the check above only
    # matched `len(node.args) == 1`.
    if fname_raw == 'next' and len(node.args) == 2:
        _arm_r = _lc_next_with_default(gen, node)
        if _arm_r is not None:
            return _arm_r
    # `next(obj)` / `next(obj, default)` where `obj` is a USER-DEFINED STRUCT
    # carrying the iterator protocol — Python's `next()` on any object is
    # `type(obj).__next__(obj)`, and Mojo spells that method `__next__`. The
    # `for`-loop lowering already speaks this protocol (`emit_loops`
    # `_gen_for_struct_iter`), so this is that same call, once, instead of a
    # loop.
    #
    # The receiver is LOWERED exactly once and its value reused: `lower_expr`
    # emits statements and allocates temps, so a probe whose result is then
    # thrown away (because no `__next__` matched) would emit the same code
    # twice — the hazard the SubscriptExpr-callee branch's own comment spells
    # out. So this branch is entered only when the fall-through below would
    # REFUSE (never lower), which is the only case where a wasted probe could
    # double-emit: a locally-bound or imported `next` skips both.
    _next_is_builtin = (not gen._locally_binds_name('next')
                        and fname_raw not in gen.imported_symbols)
    if fname_raw == 'next' and len(node.args) >= 1 and _next_is_builtin:
        _arm_r = _lc_next_struct_protocol(gen, node)
        if _arm_r is not None:
            return _arm_r
    # A `next(...)` that reached here matched none of the forms above, so it
    # would fall through to `_lower_named_call` and emit a call to the
    # always-DECLARED-but-never-DEFINED variadic `next(...)` extern
    # (`module_gen.py`'s FIXME entry). That is not a compile error — it is an
    # `undefined symbol: _next` at LINK, attributed to whatever function
    # happens to contain the call, thousands of lines from the mistake. That
    # is how this compiler's own `next(iter(_seen))` in
    # `_lower_call` surfaced: `fire.py --dump-full` compiled clean and then
    # `ld: undefined _next` out of `_mojo_backend_gimple_emit_calls__lower_call`.
    # Refuse instead, so the module falls back to source with a message that
    # names the shape — the same rule `_verify_desugared_genexps` and the
    # whole-module generator refusal already follow for the same failure mode.
    #
    # NOT a silent regression for the stdlib, though: the 21 stdlib files this
    # started refusing (`test/iter/*`, `test/itertools/*`,
    # `std/itertools/itertools.mojo`, `std/collections/string/iterators.mojo`,
    # `test/collections/test_set.mojo`, ...) each compiled at HEAD into a call
    # to that same undefined `next` — `compile_stdlib.py` is a SYNTAX check,
    # so it never noticed, and nothing else links the `test/` tree. The
    # struct-protocol branch above is what makes them honest.
    if (fname_raw == 'next' and 1 <= len(node.args) <= 2
            and _next_is_builtin):
        return _lc_next_word_receiver(gen, node)
    # A local variable of a callable struct type, invoked like a function:
    # obj(args) → obj.__call__(args).
    if (fname_raw in gen.var_types and fname_raw not in gen.func_return_types
            and fname_raw not in gen._global_inline_defs):
        _csn = gimple_exprtypes._struct_name_of(_elem_name(gen.var_types[fname_raw]))
        if _csn and _csn in getattr(gen, '_callable_structs', set()):
            _cm = gimple_ctypes.MemberExpr(obj=node.func, member='__call__',
                             line=getattr(node, 'line', 0))
            return gen._lower_method_call(gimple_ctypes.CallExpr(
                func=_cm, args=node.args,
                kwargs=getattr(node, 'kwargs', []), line=getattr(node, 'line', 0)))
    # Only redirect to the synthesized entry point when 'main' really is
    # this module's own entry-point function. `from foo import main;
    # main()` (e.g. Lib/idlelib/idle.py) binds 'main' to an *imported*
    # function with its own real signature — rewriting that call to
    # _gimple_main/_lib_main mismatches the synthesized stub's signature
    # and produces "conflicting types for '_gimple_main'".
    if (fname_raw == 'main' and gen.current_func_name != 'main'
            and fname_raw not in gen.imported_symbols
            and fname_raw not in gen._unresolved_import_aliases):
        if gen.emit_entry_points:
            fname_raw = '_gimple_main'
        else:
            _mod_id = gen.module_name.replace('.', '_').replace('-', '_') if gen.module_name else ''
            fname_raw = f"_{_mod_id}_main" if _mod_id else '_lib_main'
        # _lower_named_call's missing-arg padding (below, via
        # self.func_param_types.get(fname_raw, [])) looks up the
        # RENAMED symbol, but _collect_function_param_types registered
        # main's arity under its original name 'main' — so a call with
        # fewer args than main declares (relying on a default, e.g.
        # `def main(args=None): ...` called as bare `main()`) found no
        # expected_params here and never got padded, unlike the exact
        # same call written as a bare top-level statement (a separate,
        # unaffected code path). Only reachable as a *nested* call
        # (`sys.exit(main())`, `identity(main())`, ...) — found via
        # mojolib BUG-2026-032's compiler.mojo. Mirror the arity under
        # the new key too, so the lookup below succeeds either way.
        if 'main' in gen.func_param_types and fname_raw not in gen.func_param_types:
            gen.func_param_types[fname_raw] = gen.func_param_types['main']
        # Same problem one step further down _lower_named_call: its
        # "completely unknown name" auto-stub check
        # (fname_raw not in self.func_return_types and ...) also looks
        # up the renamed symbol, found nothing (func_return_types has
        # 'main', not '_gimple_main'), and treated the call as an
        # opaque external function — emitting a variadic
        # `int64_t _gimple_main (...);` stub that conflicts with the
        # real, concretely-typed definition ("conflicting types for
        # '_gimple_main'; have 'int64_t(int64_t)'").
        if 'main' in gen.func_return_types and fname_raw not in gen.func_return_types:
            gen.func_return_types[fname_raw] = gen.func_return_types['main']

    # A BUILTIN name this module ITSELF binds at module scope (`repr = aRepr.repr`,
    # `open = _open_impl`) is not the builtin: Python scoping decides that before
    # "is it a builtin?" ever matters. The builtin arms below key on the bare name
    # only, so `repr(5)` after `repr = mine` lowered as the builtin and printed
    # `5` where CPython printed `<5>`, exit 0, no diagnostic. Own-overlay only
    # (`_own_global_var_types`, this module's conclusions), never the shared
    # table, so another module's global of the same name cannot shadow a builtin
    # here. A def of that name is handled by the arms' own `_locally_binds_name`
    # gates, hence the func_return_types exclusion.
    if (fname_raw in gen._own_global_var_types
            and fname_raw not in gen.func_return_types
            and fname_raw not in gen.var_types
            and fname_raw in _PY_BUILTIN_NAMES
            and fname_raw not in (getattr(gen, '_inlined_lambdas', None) or {})
            and fname_raw not in gen._builtin_method_values
            and fname_raw not in getattr(gen, '_bm_tainted_locals', ())):
        _own_ct = gen._global_var_types.get(fname_raw, '')
        if gimple_ctypes.TypeLattice.is_bound_method(gen._get_actual_type(_own_ct, fname_raw)):
            return gen._lower_bound_method_call(fname_raw, node, _own_ct)
        if _callee_is_fnptr_value(gen, fname_raw):
            return gen._lower_fnptr_call(fname_raw, _own_ct, node)

    # Builtin dispatch
    if fname_raw == 'strided_load' and node.args:
        return gen._lower_strided(node, store=False)
    if fname_raw == 'strided_store' and len(node.args) >= 2:
        return gen._lower_strided(node, store=True)
    # `_locally_binds_name` gate: `len` is an ordinary identifier a
    # module could shadow with its own top-level def — same class of
    # gate as `open`/`filter`/`any`/`all` elsewhere in this file (no
    # confirmed real-world stdlib instance found for `len` specifically,
    # but the gate is a single cheap lookup and keeps this dispatch
    # consistent with every other BUILTIN_VALUE_MAP-adjacent name).
    if (fname_raw == 'len' and node.args
            and not gen._locally_binds_name('len')):
        return gen._lower_builtin_len(node)
    # `index(x)` (std.builtin.int `index[T: Indexer]`) on an integer is the
    # integer. The free function is renamed `mojo_index` (C's `index`) and no
    # library defines it, so an elaborated generic that calls it
    # (`LinkedList.pop`/`insert`/`_get_node_ptr`: `self._get_node_ptr(index(i))`)
    # left an undefined `_mojo_index` at link. A local or imported `index` wins.
    if (fname_raw == 'index' and len(node.args) == 1 and not node.kwargs
            and not gen._locally_binds_name('index')
            and 'index' not in gen.imported_symbols):
        _ix_t, _ix_v = gen.lower_expr(node.args[0])
        if (gimple_ctypes.TypeLattice.is_word(_ix_t) or gimple_ctypes.TypeLattice.is_c_int(_ix_t) or gimple_ctypes.TypeLattice.is_i8(_ix_t) or gimple_ctypes.TypeLattice.is_i16(_ix_t) or gimple_ctypes.TypeLattice.is_i32(_ix_t) or gimple_ctypes.TypeLattice.is_u8(_ix_t) or gimple_ctypes.TypeLattice.is_u16(_ix_t) or gimple_ctypes.TypeLattice.is_u32(_ix_t) or gimple_ctypes.TypeLattice.is_uword(_ix_t) or gimple_ctypes.TypeLattice.is_bool(_ix_t)):
            return 'int64_t', gen._coerce_to_type(_ix_t, 'int64_t', _ix_v)
    # BUG-2026-028: `addr(x)` had NO real lowering at all — any call fell
    # through to a declared-but-never-defined variadic stub
    # (`int64_t addr(...);`), an undefined symbol at link time (same shape
    # of gap `ord`/`chr` used to have, fixed just below). Struct locals/
    # globals/params, UnsafePointer values, and MojoList*/MojoDict*/
    # MojoSet* are ALL already represented as a real C pointer at this
    # codegen's C level (see BUG-2026-030's "structs are always T *"
    # convention and `_lower_pointer_ctor`/`.data` for UnsafePointer) — for
    # any of those, the value already IS its own address, so `addr(x)` is
    # just `x` reinterpreted as an integer, exactly like `.address`.
    # Scoped to that case only: taking the real address of a plain SCALAR
    # local's stack slot is a separate, harder problem this codegen has no
    # support for (`-fgimple` rejects an address-taken local that is later
    # cast or returned — see the general {mut}-capture-spec closure fix's
    # heap-boxing workaround for the same underlying constraint) and is
    # left as the pre-existing undefined-symbol gap for that shape.
    if fname_raw == 'addr' and len(node.args) == 1:
        at, av = gen.lower_expr(node.args[0])
        if gimple_ctypes.TypeLattice.ends_in_star(at):
            return 'int64_t', gen._cast('int64_t', f"{av}")
    # ord()/chr() had NO real lowering at all — any call fell through to
    # a declared-but-never-defined variadic stub (`int64_t ord(...);`),
    # an undefined symbol at link time. Found via regex_compile.py's own
    # ord(c) calls. mojo_ord/mojo_chr operate on the first byte only
    # (this codebase's strings are plain bytes, not full Unicode).
    if fname_raw == 'ord' and len(node.args) == 1:
        at, av = gen.lower_expr(node.args[0])
        if gimple_ctypes.TypeLattice.is_char(at):
            return 'int64_t', gen._cast('int64_t', f"{av}")
        if not (gimple_ctypes.TypeLattice.is_str(at) or gimple_ctypes.TypeLattice.is_cstr(at)):
            av = gen._cast('char *', gen._ensure_local(at, av))
        return 'int64_t', gen._call_expr('int64_t', 'mojo_ord', [('char *', av)])
    if fname_raw == 'chr' and len(node.args) == 1:
        at, av = gen.lower_expr(node.args[0])
        av64 = av if gimple_ctypes.TypeLattice.is_word(at) else gen._cast('int64_t', f"{av}")
        return 'char *', gen._call_expr('char *', 'mojo_chr', [('int64_t', av64)])
    # `_floor` is defined generically over `SIMD`, so a call on a scalar
    # argument (a `Scalar`/float word, not a `SIMD *`) reaches the generic
    # lowering as a pointer cast of a non-pointer value — \"cannot convert to
    # a pointer type\". Bridge scalars to C's `floor` directly. (stdlib
    # std/simd.mojo `_powf_scalar` is the trigger.)
    if fname_raw == '_floor' and len(node.args) == 1:
        at, av = gen.lower_expr(node.args[0])
        _int_types = {'int8_t','uint8_t','int16_t','uint16_t','int32_t','uint32_t','int64_t','uint64_t','int','unsigned','long','size_t','_Bool'}
        if at in _int_types:
            return at, av
        dv = av if gimple_ctypes.TypeLattice.is_double(at) else gen._cast('double', f"{av}")
        if gimple_ctypes.TypeLattice.is_c_float(at):
            dv = gen._cast('double', f"{av}")
        res = gen._new_val('double', f'floor({dv})')
        return 'int64_t', gen._cast('int64_t', f"{res}")
    if fname_raw == 'isinstance'      and len(node.args) == 2:  return gen._lower_builtin_isinstance(node)
    # The interpreter's float8 scalar (`myinterpreter._MojoFloat8Value`): a
    # float that carries its dtype's spelling. Compiled, it is a float8 BOX in
    # the tagged word (runtime mojo_box_from_f8), so a value returned beside a
    # float is a word of one kind, not a pointer the boxing refuses.
    if fname_raw == '_MojoFloat8Value' and len(node.args) == 2:
        return _lower_float8_value_box(gen, node)
    if fname_raw == '_float8_spelling_of' and len(node.args) == 1:
        # The runtime returns `const char *` (fire_runtime.h). The temp must
        # carry that qualifier too: typed `char *`, the assignment from the
        # call is a "discards 'const' qualifier" warning in every build.
        vt, vv = gen.lower_expr(node.args[0])
        return 'const char *', gen._call_expr('const char *', 'mojo_f8_spelling',
                                              [('int64_t', gen._to_int64(vt, vv))])
    if fname_raw == 'issubclass'      and len(node.args) == 2:  return gen._lower_builtin_issubclass(node)
    # `callable(x)` — does the word denote a function at run time? The runtime's
    # `mojo_is_callable_word` answers from the function/bound-method/variadic-
    # thunk registries and `dladdr` (a value whose address IS a symbol), which
    # is the same helper the C++ generator body path uses. Without this arm the
    # name fell through to a weak stub that PRINTED
    # "callable: unavailable in compiled mode" to stdout and answered 0 — real:
    # Tools/c-analyzer's `_normalize_fix_read` (`if callable(fix):`) put that
    # line in a consumer's output between the program's real rows.
    if (fname_raw == 'callable' and len(node.args) == 1
            and not gen._locally_binds_name('callable')):
        at, av = gen.lower_expr(node.args[0])
        return 'int', gen._call_expr(
            'int', 'mojo_is_callable_word', [('int64_t', gen._to_int64(at, av))])
    # `_locally_binds_name` gate: a module can define its OWN top-level
    # `any`/`all` (e.g. tokenize.py's `def any(*choices): return
    # group(*choices) + '*'`, called with exactly 1 arg at
    # `Ignore = Whitespace + any(r'\\\r?\n' + Whitespace) + maybe(...)`).
    # Without this gate, that call was misrouted to the builtin
    # all-args-truthy/any-args-truthy runtime helper instead of the
    # user's own function — same class of bug as the `open` gate just
    # below, and the same fix.
    if (fname_raw in ('all', 'any') and len(node.args) == 1
            and not gen._locally_binds_name(fname_raw)):
        return gen._lower_builtin_all_any(fname_raw, node)
    # `_locally_binds_name` gates below: `dir`/`sorted`/`zip`/`set`/
    # `frozenset`/`dict`/`list`/`tuple` are all ordinary identifiers a
    # module could shadow with its own top-level def/import — same class
    # of gate as `open`/`filter`/`any`/`all`/`len` elsewhere in this
    # file. `__import__` is left unguarded: it is not a plausible name
    # for real Python source to redefine as an ordinary function.
    if fname_raw == 'dir' and not gen._locally_binds_name('dir'):
        return gen._lower_builtin_dir(node)
    if (fname_raw == 'sorted' and node.args
            and not gen._locally_binds_name('sorted')):
        return gen._lower_builtin_sorted(node)
    # `zip(...)` as a VALUE (not as a `for` iterable — that has its own
    # tuple-target lowering in emit_loops). The threshold is 2, not >2: the
    # 2-argument form used to fall through to BUILTIN_VALUE_MAP's `mojo_zip`
    # with its arguments UNMATERIALIZED, so a generator argument was walked
    # as if it were a list header (a hard crash).
    if (fname_raw == 'zip' and len(node.args) >= 1
            and not gen._locally_binds_name('zip')):
        return _lower_builtin_zip_n(gen, node)
    # map(f, xs[, ys, ...]) / filter(f, xs) in VALUE position. Intercepted
    # when the name does NOT resolve to a real user/stdlib function, mirroring
    # the `reversed` gate below. `filter` implements one iterable (Python's
    # own arity) and refuses the rest honestly; `map` takes any number, since
    # an unsupported arity used to fall through to the identity stub and
    # return the FIRST iterable as the answer (see _lower_builtin_map).
    if (fname_raw in ('map', 'filter') and len(node.args) >= 2
            and (fname_raw == 'map' or len(node.args) == 2)
            and not gen._locally_binds_name(fname_raw)
            and fname_raw not in gen.func_return_types
            and fname_raw not in getattr(gen, '_imported_func_home', ())
            and fname_raw not in getattr(gen, '_own_imported_func_home', ())):
        if fname_raw == 'map':
            return _lower_builtin_map(gen, node)
        return _lower_builtin_filter(gen, node)
    # `filterfalse(f, xs)` spelled BARE, after `from itertools import
    # filterfalse` — the same gate as `map`/`filter` above, which is also
    # what keeps a real compiled `filterfalse` (a Mojo `itertools` module in
    # the closure registers its own functions' home modules in those tables)
    # the winner instead of this lowering.
    if (fname_raw == 'filterfalse' and len(node.args) == 2
            and not gen._locally_binds_name('filterfalse')
            and 'filterfalse' not in gen.func_return_types
            and 'filterfalse' not in getattr(gen, '_imported_func_home', ())
            and 'filterfalse' not in getattr(gen, '_own_imported_func_home', ())):
        return _lower_itertools_filterfalse(gen, node)
    if (fname_raw == 'reversed' and len(node.args) == 1
            and not gen._locally_binds_name('reversed')
            and 'reversed' not in gen.func_return_types
            and 'reversed' not in getattr(gen, '_imported_func_home', ())
            and 'reversed' not in getattr(gen, '_own_imported_func_home', ())):
        return _lc_reversed(gen, node)
    if fname_raw == '__import__':                                return gen._lower_builtin_import(node)
    if (fname_raw in ('set', 'frozenset')
            and not gen._locally_binds_name(fname_raw)):
        return gen._lower_builtin_set(node)
    if fname_raw == 'dict' and not gen._locally_binds_name('dict'):
        return gen._lower_builtin_dict(node)
    if fname_raw == 'frozendict' and not gen._locally_binds_name('frozendict'):
        return _lower_builtin_frozendict(gen, node)
    if (fname_raw in ('list', 'tuple') and len(node.args) <= 1
            and not gen._locally_binds_name(fname_raw)):
        return gen._lower_builtin_list(node)
    if fname_raw == 'open'            and not gen._locally_binds_name('open'):
        return gen._lower_builtin_open(node)
    if fname_raw == 'Self':                                      return gen._lower_self_ctor(node)
    # iter(x) — the container is already iterable (for-loops consume it directly),
    # so model the builtin as identity rather than emitting an undefined `iter` call.
    if fname_raw == 'iter' and len(node.args) == 1 and 'iter' not in gen.func_return_types:
        return _lc_iter(gen, node)

    # repr(x): dispatch by the argument's own static type instead of
    # boxing everything through one generic runtime function. The old
    # single mojo_repr(int) both truncated any 64-bit value AND treated
    # a string/list/struct pointer as a plain integer, printing a
    # plausible-looking-but-wrong decimal number for anything that wasn't
    # a small int. Real strings need quoting (Python's repr("hi") ==
    # "'hi'"); anything else (list/dict/set/struct pointer) has no
    # runtime field-metadata table to reconstruct a real Python repr
    # from, so it's formatted as an address rather than silently
    # mistaken for a number. Found via fire.py's own `--dump`'s
    # `repr(ast)` on a parsed AST list.
    if fname_raw == 'repr' and node.args:
        # `repr(None)` is "None": the literal lowers to the integer word 0,
        # so the generic int path spelled it "0" (str(None) has the same
        # guard right below).
        if gen._is_none_literal(node.args[0]):
            return 'char *', gen._new_val('char *', gen._intern_string('None'))
        # A string LITERAL containing a NUL cannot travel as a C string at
        # all (every reader stops at the NUL): `repr("\x00")` printed `''`.
        # The text is a compile-time constant, so Python's own repr is
        # computed here instead of asking the runtime to re-read a truncated
        # string. Only the NUL case is folded — every other literal relies on
        # the runtime's quoting, which is already exact.
        _rlit = node.args[0]
        if (isinstance(_rlit, gimple_ctypes.StringLiteral)
                and not getattr(_rlit, 'is_bytes', False)):
            _rtxt = decode_c_escapes(_as_str(getattr(_rlit, 'value', '')))
            if '\x00' in _rtxt:
                # `_c_escape` must NOT see the repr's own backslashes: it
                # turns a raw NUL into a C octal escape, and the string then
                # ends at that NUL again (`repr("\x00")` printed `'`). The
                # repr text keeps the two characters `\` `x`, so the
                # backslash is doubled for the C source first.
                _rtext = _python_repr_text(_rtxt).replace('\\', '\\\\')
                return 'char *', gen._new_val(
                    'char *', gen._intern_string(
                        gimple_ctypes._c_escape(_rtext)))
        rat, rav = gen.lower_expr(node.args[0])
        # The operand NODE as well as its lowered type: a bool's C type here
        # is a plain `int`, so `repr(b)` for a `b = True` printed `1` unless
        # the node is consulted too (see is_python_bool_expr).
        return 'char *', gen._repr_value(rat, rav, node.args[0])

    # bytes(...): construct a MojoBytes value.
    #   bytes()            -> empty
    #   bytes(<int n>)     -> n zero bytes
    #   bytes(<list ints>) -> those bytes
    #   bytes(<bytes>)     -> copy (returned as-is; MojoBytes is immutable)
    #   bytes(<str>[, enc]) -> encode (utf-8 / ascii; source is already UTF-8)
    if (fname_raw == 'bytes' and not gen._locally_binds_name('bytes')
            and len(node.args) <= 3):
        return _lc_bytes_ctor(gen, node)

    # bytearray(...): mutable bytes. Same C representation as bytes
    # (MojoBytes *), so every read op is inherited — only construction and
    # the mutation ops differ. Mutability is a property of the CONSTRUCTOR
    # SPELLING, not of the source value, and C cannot tell the two apart
    # once both are a MojoBytes *, so every result here goes through
    # mojo_bytearray_mark — including the ones that reuse an immutable
    # constructor. It is what lets `memoryview(ba).readonly` answer False
    # (CPython) instead of whatever the shared constructor happened to say.
    if (fname_raw == 'bytearray' and not gen._locally_binds_name('bytearray')
            and len(node.args) <= 3):
        return _lc_bytearray_ctor(gen, node)

    # memoryview(<bytes|bytearray>): a non-copying 1-D byte view.
    if (fname_raw == 'memoryview' and not gen._locally_binds_name('memoryview')
            and len(node.args) == 1):
        at, av = gen.lower_expr(node.args[0])
        if gimple_ctypes.TypeLattice.is_memoryview(at):
            return 'MojoMemoryView *', av
        if gimple_ctypes.TypeLattice.is_bytes(at):
            return 'MojoMemoryView *', gen._call_expr(
                'MojoMemoryView *', 'mojo_memoryview_from_bytes', [('MojoBytes *', av)])
        # unknown/opaque — coerce through MojoBytes*
        bv = gen._coerce_to_type('int64_t', 'MojoBytes *', gen._to_int64(at, av))
        return 'MojoMemoryView *', gen._call_expr(
            'MojoMemoryView *', 'mojo_memoryview_from_bytes', [('MojoBytes *', bv)])

    # str(x): dispatch on the argument's static type via _stringify_value
    # (int → mojo_str_from_int, float → mojo_repr_float, ...) rather than
    # the generic mojo_str(void *), which can't tell a real int value of 0
    # apart from a NULL pointer and returns "None" for it — `str(0)`,
    # `str(x)` where x==0, etc. all printed None. Same dispatch f-strings
    # and %-formatting already use; this just routes the bare builtin
    # through it too. (char*/unknown-pointer args still reach mojo_str via
    # _stringify_value's fallthrough, unchanged.)
    # `_locally_binds_name` gate: `str` is an ordinary identifier a
    # module can shadow with its own top-level def (e.g. Lib/locale.py's
    # own `def str(val):`) — confirmed via a real shadowing repro
    # (without this gate the call was routed to `mojo_str_from_int`
    # instead of the user's own function). Same class of bug/fix as the
    # `open`/`filter`/`enumerate` gates elsewhere in this file.
    if (fname_raw == 'str' and len(node.args) == 1
            and not gen._locally_binds_name('str')):
        # `str(None)` is "None", not "0": the literal lowers to the word 0
        # (the integer) and the generic int arm spelled that decimal.
        if gen._is_none_literal(node.args[0]):
            return 'char *', gen._new_val('char *', gen._intern_string('None'))
        et, ev = gen.lower_expr(node.args[0])
        # A bool lowers with ctype 'int' (not '_Bool' — _lower_BoolLiteral
        # does this deliberately; other sites depend on it), so str(True)
        # would take the int path → "1". Recover the bool intent from the
        # AST, which is the only place it survives: the node itself for a
        # literal, and `gen._bool_valued` for a name bound to one. The
        # recognition is `is_python_bool_expr` — one predicate with the print
        # dispatch, `repr()` and the dict store — so `str(b)`, `print(b)`,
        # `repr(b)` and `{'k': b}` cannot disagree about the same value.
        # (They did: at module scope all but `repr` said `1`.)
        if gimple_exprtypes.is_python_bool_expr(gen, node.args[0]):
            et = '_Bool'
        # The operand node rides along, as it does for f-strings: an
        # unknown-kind LOCAL is recognised by its name (`_dyn_word_locals`).
        return 'char *', gen._stringify_value(et, ev, node.args[0])

    # str(bytes_obj, encoding[, errors]): real Python's bytes-decode
    # form. This codegen has no real `bytes` type (bytes-like values are
    # already represented as plain `char *`, same as str -- see
    # BACKLOG-CODEGEN.md/bugs/hard's own notes on bytes()), so decoding
    # is a no-op: the first argument already IS the decoded string.
    # Before this, the 2/3-arg form fell through to the generic call
    # path, which still routed to the 1-arg `mojo_str(void *)` runtime
    # helper with 2-3 arguments -- "too many arguments to function
    # 'mojo_str'; expected 1, have 2/3" -- found via encodings/idna.py's
    # `str(label, "ascii")` and encodings/punycode.py's `str(text[:pos],
    # "ascii", errors)`. `encoding`/`errors` are still evaluated (for
    # any side effects a real decode call would have) and now threaded
    # through to the runtime decode (default 'strict', as in CPython).
    # Lowered to the same runtime decode `bytes.decode` uses, with
    # `errors` threaded through (default 'strict', as in CPython). A
    # value whose kind only the runtime knows (a bytes or a str word)
    # goes through mojo_str_from_word, which returns a str word unchanged.
    if (fname_raw == 'str' and len(node.args) in (2, 3)
            and not gen._locally_binds_name('str')):
        # str(data, encoding[, errors]): the DECODE of a bytes object. The
        # encoding is the second argument, errors the third (default
        # 'strict', as in CPython); both are threaded to the runtime decode.
        et, ev = gen.lower_expr(node.args[0])
        enc_t, enc_v = gen.lower_expr(node.args[1])
        enc = enc_v if gimple_ctypes.TypeLattice.is_cstr(enc_t) else gen._coerce_to_type(enc_t, 'char *', enc_v)
        if len(node.args) == 3:
            err_t, err_v = gen.lower_expr(node.args[2])
            err = err_v if gimple_ctypes.TypeLattice.is_cstr(err_t) else gen._coerce_to_type(err_t, 'char *', err_v)
        else:
            err = gen._intern_string('strict')
        if gimple_ctypes.TypeLattice.is_bytes(et):
            return 'char *', gen._call_expr('char *', 'mojo_bytes_decode',
                                            [('MojoBytes *', ev), ('char *', enc), ('char *', err)])
        # a value whose kind only the runtime knows (a bytes or a str word)
        return 'char *', gen._call_expr('char *', 'mojo_str_from_word',
                                        [('int64_t', gen._to_int64(et, ev)), ('char *', enc), ('char *', err)])

    # divmod(a, b) with a FLOAT operand: Python's float divmod is
    # `(floor(a / b), a - floor(a / b) * b)` with the remainder taking the
    # DIVISOR's sign. The generic entry point below declares both parameters
    # `int64_t`, so `divmod(17.5, 5)` truncated its arguments and answered
    # `(3, 2)` where CPython answers `(3.0, 2.5)` (flow/24); the pair also
    # carries a per-slot kinds row so repr keeps the `.0`.
    if (fname_raw == 'divmod' and len(node.args) == 2
            and not gen._locally_binds_name('divmod')):
        _dla, _dlv = gen.lower_expr(node.args[0])
        _dlb, _dlv2 = gen.lower_expr(node.args[1])
        if (gimple_ctypes.TypeLattice.is_double(_dla)
                or gimple_ctypes.TypeLattice.is_c_float(_dla)
                or gimple_ctypes.TypeLattice.is_double(_dlb)
                or gimple_ctypes.TypeLattice.is_c_float(_dlb)):
            return 'MojoList *', gen._call_expr(
                'MojoList *', 'mojo_divmod_double',
                [('double', gen._coerce_to_type(_as_str(_dla), 'double', _as_str(_dlv))),
                 ('double', gen._coerce_to_type(_as_str(_dlb), 'double', _as_str(_dlv2)))])

    # pow(base, exp, mod): real Python's 3-arg modular-exponentiation
    # form -- integer semantics, entirely distinct from the ordinary
    # 2-arg pow(x, y) (which stays real-valued, routed to libc's own
    # `pow(double, double)` via _KNOWN_SIGS below). Before this, the
    # 3-arg form fell through to that SAME 2-arg libc signature —
    # "too many arguments to function 'pow'; expected 2, have 3" —
    # found via Modules/_decimal/libmpdec/literature/fnt.py's and
    # Modules/_decimal/tests/bignum.py's own `pow(base, exp, mod)`.
    if fname_raw == 'pow' and len(node.args) == 3:
        bt, bv = gen.lower_expr(node.args[0])
        et, ev = gen.lower_expr(node.args[1])
        mt, mv = gen.lower_expr(node.args[2])
        bv = gen._to_int64(bt, bv)
        ev = gen._to_int64(et, ev)
        mv = gen._to_int64(mt, mv)
        return 'int64_t', gen._call_expr(
            'int64_t', 'mojo_pow_mod',
            [('int64_t', bv), ('int64_t', ev), ('int64_t', mv)])

    # pow(int, non-negative int) is an INTEGER in Python; the libc
    # `pow(double, double)` `_KNOWN_SIGS` entry below answered a double, so
    # `print(pow(2, 10))` printed `1024.0` (min/minmax_args). mojo_ipow is the
    # same repeated-squaring loop the `**` operator already uses; it is only
    # valid for a non-negative exponent (a negative one is a FLOAT in Python,
    # `pow(2, -1) == 0.5`, which the double path below still answers).
    #
    # The exponent is CONSTANT-FOLDED, not required to be an IntLiteral: a
    # spelled-out constant expression (`pow(3, -1 + 3)`) is just as provably
    # non-negative, and without the fold it took the double path and printed
    # `9.0` where CPython prints `9` (flow/24). A genuinely runtime exponent
    # still takes the double path, since its sign is a runtime fact this
    # static dispatch cannot branch on.
    _pow_exp_const = None
    if fname_raw == 'pow' and len(node.args) == 2:
        if isinstance(node.args[1], gimple_ctypes.IntLiteral):
            _pow_exp_const = node.args[1].value
        else:
            try:
                from mojo.middle.comptime import eval_const_int as _pow_ev_int
                _pow_exp_const = _pow_ev_int(node.args[1], {})
            except Exception:
                _pow_exp_const = None
    if (fname_raw == 'pow' and len(node.args) == 2
            and _pow_exp_const is not None and _pow_exp_const >= 0):
        _pb, _pv = gen.lower_expr(node.args[0])
        if gimple_ctypes.TypeLattice.is_int_word(_pb):
            _pe = gen.lower_expr(node.args[1])
            return 'int64_t', gen._call_expr(
                'int64_t', 'mojo_ipow',
                [('int64_t', gen._to_int64(_pb, _pv)),
                 ('int64_t', gen._to_int64(_pe[0], _pe[1]))])

    # hash(x): was previously only a bare, never-defined forward
    # declaration (`_util_pairs`'s preamble stub) — compiled fine but
    # failed to LINK ("undefined symbols: _hash") the instant anything
    # actually called it. Found via Modules/_decimal/tests/bignum.py's
    # `xhash` (calls hash() on nothing directly, but sits alongside
    # the pow(base, exp, mod) fix above in the same file/investigation)
    # and importlib/metadata/_text.py. Dispatch on the STATICALLY known
    # argument type when possible (matching Python's real hash(int) ==
    # int for the common int case, real content hashing for a string)
    # rather than always routing through the generic opaque-value
    # fallback (mojo_hash, which can't tell a small int from a real
    # string apart from a raw int64_t without a static type hint).
    # For a struct that defines __hash__(self, hasher), lower to the
    # hasher protocol: new -> __hash__ -> finish (same as Python).
    if (fname_raw == 'hash' and len(node.args) == 1
            and not gen._locally_binds_name('hash')):
        return _lc_hash(gen, node)

    # sum(list_of_doubles): the generic `mojo_sum` (BUILTIN_VALUE_MAP
    # below) always reads each MojoList slot via mojo_list_get_int and
    # returns int64_t -- for a list this codegen tracks (via
    # _elem_types, e.g. from a `[3.5, 2.5]` literal or a param inferred
    # from float usage) as holding doubles, that silently misreads
    # every element's raw int64_t bit pattern as if it were an integer
    # instead of a float. Route to the double-aware runtime helper
    # instead, mirroring _list_repr_fn's identical "route through
    # _elem_types" pattern for repr(). Found via Tools/lockbench/
    # lockbench.py's `sum(values)`/`sum(x**2 for x in values)` on a
    # list of floats.
    if (fname_raw == 'sum' and len(node.args) in (1, 2)
            and not gen._locally_binds_name('sum')):
        return _lc_sum(gen, node)

    # `hasattr(obj, attr)`: the `mojo_hasattr` runtime helper is a stub that
    # returns 1 for ANY non-null object (the typed field list lives in the
    # generated `_mojo_dispatch_getattr`, not the runtime lib), so a compiled
    # `if hasattr(n, 'condition'):` always took the true branch and the
    # `getattr(n, 'condition')` inside it then RAISED AttributeError on a node
    # that has no such field. Probe the real generated dispatch under the
    # nothrow flag instead (same mechanism the 3-arg getattr default uses):
    # a miss sets `_mojo_getattr_missed`, so `missed == 0` is the answer.
    # `hasattr(x, '__dict__')` is the question "is this an object with
    # fields?" -- the generic AST walkers (mojo/middle/coro.py's `vars(node)`
    # rewrites) ask it before recursing. No struct has a FIELD named
    # `__dict__`, so the probe below answered False for every node and each of
    # those walkers was a no-op in the compiled compiler: the stage2 binary's
    # generator bodies kept their raw `yield` (`/* TODO: unknown expr
    # YieldExpr */`). A reflected struct instance is exactly what has a
    # `vars()` view (`_mojo_dispatch_asdict`), so that is the answer.
    if (fname_raw == 'hasattr' and len(node.args) == 2
            and not gen._locally_binds_name('hasattr')
            and isinstance(node.args[1], gimple_ctypes.StringLiteral)
            and _as_str(node.args[1].value) == '__dict__'):
        ot, ov = gen.lower_expr(node.args[0])
        vp = gen._new_val('void *', ov if gimple_ctypes.TypeLattice.is_voidp(ot) else f'(void *){ov}')
        _isdc = gen._call_expr('int', '_mojo_dispatch_is_dataclass', [('void *', vp)])
        return '_Bool', gen._cmp(_isdc, '!=', '0')
    # Builtin containers (MojoList*, MojoDict*, MojoSet*, MojoStr*,
    # MojoBytes*, MojoMemoryView*) have no fields registered in the static
    # dispatch table, so the generic arm below answers False for every
    # method name. Check known method names directly for these types.
    if (fname_raw == 'hasattr' and len(node.args) == 2
            and not gen._locally_binds_name('hasattr')):
        _quick_type_result = gen._quick_type(node.args[0]) if hasattr(gen, '_quick_type') else None
        _is_builtin_container = False
        if _quick_type_result and gimple_ctypes.TypeLattice.ends_in_star(_quick_type_result):
            _base = _quick_type_result[:-2]
            _is_builtin_container = _base in (
                'MojoList', 'MojoDict', 'MojoSet', 'MojoStr',
                'MojoBytes', 'MojoMemoryView',
            )
        if (_is_builtin_container
                and isinstance(node.args[1], gimple_ctypes.StringLiteral)):
            _attr_name = _as_str(node.args[1].value)
            _container_methods = {
                'append', 'extend', 'sort', 'reverse', 'clear',
                'keys', 'values', 'items', 'get', 'update', 'pop',
                'add', 'discard', 'remove',
                'startswith', 'endswith', 'strip', 'lstrip', 'rstrip',
                'split', 'join', 'replace', 'find', 'lower', 'upper',
                'format', 'encode', 'count', 'index', 'rfind', 'rindex',
                'insert', 'copy', 'popleft', 'appendleft',
            }
            if _attr_name in _container_methods:
                return '_Bool', gen._new_val('_Bool', '1')
    if (fname_raw == 'hasattr' and len(node.args) == 2
            and not gen._locally_binds_name('hasattr')):
        ot, ov = gen.lower_expr(node.args[0])
        at, av = gen.lower_expr(node.args[1])
        vp = gen._new_val('void *', ov if gimple_ctypes.TypeLattice.is_voidp(ot) else f'(void *){ov}')
        ap = av if gimple_ctypes.TypeLattice.is_cstr(at) else gen._cast('char *', f"{av}")
        build.assign(gen, f'_mojo_getattr_missed', f'0')
        build.assign(gen, f'_mojo_getattr_nothrow', f'1')
        gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                       [('void *', vp), ('char *', ap)])
        build.assign(gen, f'_mojo_getattr_nothrow', f'0')
        _missed = gen._new_val('int', '_mojo_getattr_missed')
        return '_Bool', gen._cmp(_missed, '==', '0')

    # `enumerate(x)` in VALUE position — the runtime's identity-passthrough
    # helper cannot answer this (see _lower_builtin_enumerate_value). The
    # `for i, v in enumerate(x)` form has its own lowering in emit_loops and
    # never reaches here.
    if (fname_raw == 'enumerate' and node.args
            and not gen._locally_binds_name('enumerate')):
        return _lower_builtin_enumerate_value(gen, node)

    # format(value, spec) is the builtin form of `{value:spec}`; reuse the
    # same runtime format-spec engine the f-string lowering calls. Without
    # this it fell through to the generic unknown-call stub and printed
    # "format: unavailable in compiled mode" (strings/09).
    if (fname_raw == 'format' and len(node.args) == 2
            and not gen._locally_binds_name('format')):
        _pairs = [gen.lower_expr(a) for a in node.args]
        _vt, _vv = _pairs[0]
        _st, _sv = _pairs[1]
        if gimple_ctypes.TypeLattice.is_cstr(_st):
            if _vt in gimple_ctypes._FLOAT_TYPES:
                return 'char *', gen._call_expr('char *', 'mojo_fmt_float',
                    [('double', gen._cast('double', _vv)), ('char *', _sv)])
            if _vt in gimple_ctypes._SIGNED_INT_TRUE_DIV_TYPES:
                return 'char *', gen._call_expr('char *', 'mojo_fmt_int',
                    [('int64_t', gen._to_int64(_vt, _vv)), ('char *', _sv)])
            if gimple_ctypes.TypeLattice.is_cstr(_vt):
                return 'char *', gen._call_expr('char *', 'mojo_fmt_str',
                    [('char *', _vv), ('char *', _sv)])
    # Trivial builtins: lower_expr all args, call runtime fn
    _SIMPLE_BUILTINS = {
        'str':       ('char *',  'mojo_str'),
        'enumerate': ('void *',  'mojo_enumerate'),
        'hasattr':   ('int',     'mojo_hasattr'),
    }
    # `_locally_binds_name` gate: `enumerate`/`hasattr`/`str` are all
    # ordinary identifiers a module can shadow with its own top-level def
    # (e.g. Lib/threading.py's `def enumerate():`). Without this, a
    # locally-defined `enumerate` was routed straight to the builtin
    # `mojo_enumerate` runtime helper instead of the user's own function
    # (confirmed via a real shadowing repro — same class of bug as the
    # `open`/`filter` gates elsewhere in this file).
    if (fname_raw in _SIMPLE_BUILTINS and node.args
            and not gen._locally_binds_name(fname_raw)):
        rt, fn = _SIMPLE_BUILTINS[fname_raw]
        pairs = [gen.lower_expr(a) for a in node.args]
        return rt, gen._call_expr(rt, fn, pairs)
    # `vars(obj)` — same real MojoDict* field view as `obj.__dict__` just
    # above in `_lower_MemberExpr` (see that call site's own comment; this
    # is Step 0 of “setting/getting an arbitrary attribute on a generically-typed object”,
    # `vars()`/`__dict__` are the same operation in real Python).
    #
    # `_mojo_dispatch_asdict(void *obj)` (gimple_module_gen.py) is ALREADY
    # a fully-general RUNTIME dispatcher: it reads the object's own type
    # tag via `mojo_read_type_tag_safe` and picks the matching
    # `_mojo_asdict_<struct>` at RUNTIME — it never needed the STATIC type
    # to be known at compile time. The previous version of this code only
    # called it `if gimple_exprtypes._struct_name_of(at) in gen.
    # struct_field_types` (statically-known struct), and otherwise let
    # `vars(x)` fall through to the generic "unresolved builtin" weak-stub
    # path (a print-and-return-0 no-op) — exactly the R4 "absence of proof
    # treated as a negative answer" pattern DESIGN.html describes, when a
    # perfectly good runtime answer was available all along (R5). Found by
    # tracing commit e8a7135b8:
    # gimple_gen_coro.py's own AST-walking helpers use `for k, v in
    # vars(node).items():` on a GENERICALLY-typed `node` parameter (by
    # design — it walks many different AST node types uniformly), so
    # EVERY one of those calls hit the useless stub once this compiler
    # self-hosted (compiled gimple_gen_coro.py's own source), silently
    # no-op'ing the coroutine-detection walk across the entire self-hosted
    # build instead of raising or working.
    if fname_raw == 'vars' and len(node.args) == 1:
        at, av = gen.lower_expr(node.args[0])
        gen._asdict_dispatch_needed.add(1)
        vp = av if gimple_ctypes.TypeLattice.is_voidp(at) else gen._cast('void *', f"{av}")
        return 'MojoDict *', gen._call_expr(
            'MojoDict *', '_mojo_dispatch_asdict', [('void *', vp)])
    if fname_raw == 'getattr' and len(node.args) >= 2:
        return _lc_getattr(gen, node)
    # The 3-argument `type(name, bases, namespace)` builds a NEW class at run
    # time from a dict of functions (collections.namedtuple's own
    # `type(typename, (tuple,), class_namespace)`). The compiled path models
    # classes as static structs, so there is no C to emit for it. Before this
    # refusal it fell through to the 1-argument `mojo_type` runtime stub and
    # produced a C call with three arguments, a gcc hard error with no
    # pointer back to the Mojo construct. Refuse it here, by name.
    if fname_raw == 'type' and len(node.args) == 3:
        _cls = _lower_type_new(gen, node)
        if _cls is not None:
            return _cls
        raise RuntimeError(
            'cannot compile module: 3-argument type(name, bases, namespace) '
            'creates a class at run time, which the compiled path does not '
            'model unless the bases are a literal tuple/list and the namespace a '
            'dict of string keys (bug:CODEGEN_enum_runtime_class_creation)')
    # A `namedtuple(...)` the module-level desugar (fire_compiler.
    # desugar_namedtuples) did not lower: a call inside a function, a
    # different typename, `rename=`/`defaults=`, a computed field list. It
    # has no static struct to emit, so refuse it here by name. Before this
    # it lowered to collections' unresolved-import stub, which printed
    # `namedtuple: unavailable in compiled mode` and exited 0.
    if fname_raw == 'namedtuple':
        raise RuntimeError(
            'cannot compile namedtuple(...) here: the compiled path lowers only '
            'a module-level `Name = namedtuple("Name", [literal fields])` '
            '(bug:COMPILE_FAIL_collections___init__)')
    if fname_raw == 'type'    and len(node.args) == 1:
        _, av = gen.lower_expr(node.args[0])
        # Read the struct's real leading __mojo_type_id field (see
        # mojo_read_type_tag_safe) instead of mojo_type()'s always-0 stub —
        # `type(node).__name__` needs it to dispatch (see the __name__
        # member-expr handling above). int64_t return (mojo_read_type_tag_
        # safe's own type); the old 'int' boxed the 64-bit tag into a 32-bit
        # temp, a hard gcc "invalid conversion in gimple call" error.
        av64 = gen._cast('int64_t', f"{av}")
        if gen._rt_classes_made:
            # a run-time class's metaclass / an instance's class, else the struct tag
            return 'int64_t', gen._call_expr('int64_t', 'mojo_type_of', [('int64_t', av64)])
        _tn_tag = gen._rt_call('int64_t', 'mojo_read_type_tag_safe', [f"{av64}"])
        # `type(x).__name__` reads only the TAG, and a tag cannot tell a string
        # word from an integer one — the word can, so carry it across (see
        # `_lme_name_member`'s tag path).
        gen._type_tag_words[_as_str(_tn_tag)] = av64
        return 'int64_t', _tn_tag
    if fname_raw == 'setattr' and len(node.args) >= 3:
        pairs = [gen.lower_expr(a) for a in node.args[:3]]
        return gen._void_call('_mojo_dispatch_setattr', pairs)
    if fname_raw == 'delattr' and len(node.args) >= 2:
        # `del obj.attr` (myinterpreter.py's execute_DelStmt) — the compiled
        # runtime has no dynamic attribute deletion (attributes are struct
        # fields), so this is a documented no-op that still compiles/links.
        pairs = [gen.lower_expr(a) for a in node.args[:2]]
        return gen._void_call('mojo_delattr', pairs)

    # Struct constructors. Map a C-keyword struct name (`auto()`) to its
    # renamed registration (`_kw_auto`) so the constructor resolves.
    _fname_ctor = gen._c_kw_struct_renames.get(fname_raw, fname_raw)
    # ...and an IMPORT ALIAS to the struct's own bare name (`from M import
    # Dialog as ADialog; ADialog(...)`). `struct_field_types` is keyed by
    # the name as written in the DEFINING module, so without this the alias
    # missed every struct table and fell into `_lower_opaque_ctor`, which
    # returns a lone string argument unchanged — `x` became the literal
    # `"a"` and `x.widgetName` then dispatched getattr on a `char *`
    # (“OPEN: `from mod import Class as Alias”).
    # Applied AFTER the keyword rename because `_struct_import_aliases`
    # already records the renamed name (see `_note_struct_import_alias`).
    _aliases_ctor = getattr(gen, '_struct_import_aliases', None) or {}
    _ctor_was_aliased = _fname_ctor in _aliases_ctor
    if _ctor_was_aliased:
        _fname_ctor = _aliases_ctor[_fname_ctor]
    # ...and a class declared INSIDE a function body, which is hoisted to
    # module scope so the struct pipeline will give it a layout at all. A
    # hoisted name that collided with an existing struct is renamed, and the
    # rename is recorded against the function it was written in — which is
    # what `current_func_name` is here, the same key a closure lookup uses.
    # A hoisted class whose bare name was free has no entry, so its call site
    # reads exactly as a module-level class's does. See
    # `_gmi_hoist_nested_structs`.
    _fname_ctor = gmp._resolve_fn_scoped_struct_name(gen, _fname_ctor)
    # Cross-module collision, local-first (see `_local_cname_map`): a bare
    # `StackEffect(...)` in analyzer.py constructs analyzer.py's own class,
    # which the collision pass renamed `analyzer_StackEffect`, not the
    # winner that holds the bare name in the shared `struct_field_types`
    # (the old path allocated the parsing-side `StackEffect(Node)` layout
    # for the analyzer-side `StackEffect(inputs, outputs)` value). The
    # import-alias spelling (`from parsing import StackEffect as PSE;
    # PSE(...)`) explicitly names the imported struct, so it is never
    # remapped.
    if not _ctor_was_aliased:
        _lcm_ctor = getattr(gen, '_local_cname_map', None)
        if _lcm_ctor and _fname_ctor in _lcm_ctor:
            _fname_ctor = _lcm_ctor[_fname_ctor]
    # ...and the module THIS module's own `from M import K` bound the name
    # from. `struct_field_types`/`_imported_struct_home` are keyed by bare name
    # across the whole compile, so when two modules define the same class the
    # bare name is the FIRST one processed — and `import m1` alone (which does
    # not bind `K`) is enough to make m1's class win. A bare `K(1, 2)` in a
    # module whose own `from m2 import K` brought m2's class must construct
    # m2's, which the collision pass renamed `m2_K`; without this the call
    # bound m1's one-argument `__init__` and gcc rejected the unit with "too
    # many arguments to function 'm1_K___init__'" (bugs/CODEGEN_import_name_
    # resolves_to_a_same_named_class_elsewhere.md). Only a name this module
    # ITSELF imported is remapped, and only when the home-qualified cname is
    # one this compile really has a layout for.
    _own_home_ctor = (getattr(gen, '_own_imported_struct_home', None) or {}).get(_fname_ctor) \
        or (getattr(gen, '_own_imported_struct_home', None) or {}).get(fname_raw)
    if _own_home_ctor and _fname_ctor not in getattr(gen, '_local_struct_names', ()):
        _homed_ctor = _gfs._resolve_struct_cname(gen, _fname_ctor, _own_home_ctor)
        if (_homed_ctor and _homed_ctor != _fname_ctor
                and _homed_ctor in gen.struct_field_types):
            _fname_ctor = _homed_ctor
    if _fname_ctor in gen.struct_field_types:
        # `node.kwargs` (a direct CallExpr field read) NOT
        # `getattr(node, 'kwargs', None)` — the 3-arg getattr lowers to a
        # dynamic `_mojo_dispatch_getattr` on the self-hosted path, which
        # doesn't see a plain dataclass list field and returns the None
        # default, so every `Struct(field=...)` kwarg-only constructor
        # (e.g. `CallExpr(func=IdentExpr(name='main'))` at fire.py:127)
        # silently lowered to a bare `_alloc_Struct()` with no field inits.
        return gen._lower_struct_constructor(_fname_ctor, node.args, node.kwargs)
    if gen.func_return_types.get(fname_raw) == f'{fname_raw} *':
        return gen._lower_imported_struct_ctor(fname_raw, node)

    # Scalar type constructors (Float32, Int8, etc.) — before opaque-uppercase check
    if (fname_raw in gimple_ctypes._SCALAR_CTORS and fname_raw not in gen.func_return_types
            and fname_raw not in gen.imported_symbols):
        return gen._lower_scalar_ctor(fname_raw, gimple_ctypes._SCALAR_CTORS[fname_raw], node)
    # Comptime type aliases (e.g. `comptime socklen_t = c_uint` where c_uint = UInt32)
    _ct_alias = getattr(gen, '_comptime_vals', {}).get(fname_raw)
    if (isinstance(_ct_alias, str) and _ct_alias in gimple_ctypes._SCALAR_CTORS
            and fname_raw not in gen.func_return_types
            and fname_raw not in gen.imported_symbols
            and fname_raw not in gimple_ctypes._C_RESERVED_FUNCS):
        return gen._lower_scalar_ctor(fname_raw, gimple_ctypes._SCALAR_CTORS[_ct_alias], node)

    # Closure / recursive self-call
    inner_name = getattr(gen, '_inner_func_name', '')
    if inner_name and fname_raw == inner_name and gen._env_param:
        return gen._lower_recursive_self_call(fname_raw, node)
    if fname_raw in gen._closure_envs:
        return gen._lower_closure_call(fname_raw, node)
    # Lambda body references an outer closure — call the lifted version with null env
    outer_ci = getattr(gen, '_lambda_outer_closures', {}).get(fname_raw)
    if outer_ci:
        return gen._lower_outer_closure_call(fname_raw, outer_ci, node)

    _ctor_rt = gen.func_return_types.get(fname_raw, 'int64_t')
    # Bare `List(...)` — the container constructor with its element type
    # inferred from the argument, NOT an opaque uppercase type. Every other
    # resolution above has had its chance, so a user struct/local/function
    # named `List` still wins; what is left is the builtin spelling, which
    # must be a `MojoList *` (see _lower_bare_list_ctor for the measured
    # integer erasure this replaces).
    if (fname_raw == 'List'
            and (gimple_ctypes.TypeLattice.is_word(_ctor_rt) or gimple_ctypes.TypeLattice.is_no_type(_ctor_rt))
            and fname_raw not in gen.var_types
            and fname_raw not in gen.func_param_types
            and fname_raw not in gen.struct_field_types
            and fname_raw not in gen._KNOWN_SIGS
            and fname_raw not in gimple_ctypes._C_RESERVED_FUNCS
            and fname_raw not in gen.BUILTIN_VALUE_MAP
            and not gen._locally_binds_name('List')):
        return _lower_bare_list_ctor(gen, node)

    # Opaque uppercase constructor (imported type not in any table).
    # `fname_raw in _STR_WRAPPER_CTORS` bypasses the `imported_symbols`
    # exclusion specifically: StringSlice/StaticString have no real struct
    # layout in this codegen even when explicitly imported (`from
    # std.collections.string import StringSlice`), so treating an import as
    # proof a "real resolvable struct" exists here (like it does for actual
    # user-defined structs) is wrong for these two — see gimple_ctypes.py's
    # `_STR_WRAPPER_CTORS` docstring for the full failure this fixes.
    # `_ctor_rt == ''` too, NOT `not gen.func_return_types.get(...)`: a
    # self-hosted `not <string>` is lowered as POINTER-NULLITY, so an
    # EMPTY-STRING entry (this compiler's own `func_return_types
    # ['StringRef'] == ''`) is non-null and `not` yields False, where the
    # python3 reference's `not ''` is True (string truthiness). Comparing
    # the value against both the default and the empty string avoids that.
    if ((gimple_ctypes.TypeLattice.is_word(_ctor_rt) or _ctor_rt == '')
            and fname_raw[0:1].isupper()
            # a LOCAL holding a class word (`Foo = type('Foo', (), {})`) is a value to call
            # through `mojo_fnptr_call_N`, not an imported type this table does not know
            and fname_raw not in gen.var_types
            and fname_raw not in gen.func_param_types
            and (fname_raw not in gen.imported_symbols
                 or fname_raw in gimple_ctypes._STR_WRAPPER_CTORS)
            and fname_raw not in gen._KNOWN_SIGS
            and fname_raw not in gimple_ctypes._C_RESERVED_FUNCS
            and fname_raw not in gen.BUILTIN_VALUE_MAP):
        return gen._lower_opaque_ctor(fname_raw, node)

    # Local variable holding a bound-method value (`f = self.b; ...; f()`
    # — see _lower_bound_method_value/bugs/
    # CODEGEN_bound_method_as_value_not_resolved). Must be checked
    # before the plain-function-pointer case just below: a
    # `MojoBoundMethod *` also needs `self` re-supplied as the implicit
    # first argument, which a bare fn-ptr call has no way to do. The var
    # may be declared as a real `MojoBoundMethod *` OR boxed through
    # `int64_t` — the general-purpose var-type-inference pre-pass has no
    # idea about this new pointer type and can default an assigned-from
    # variable to int64_t, same as it does for every other unfamiliar
    # struct pointer; _get_actual_type resolves that the same way
    # _lower_MemberExpr's own object-lowering path already does.
    # Fall back to the GLOBAL type table when fname_raw isn't a known
    # local — a bare reference to a module-level global inside a
    # function that never declared `global fname_raw` (no assignment to
    # it in this function, only a read/call, so Python/Mojo scoping
    # doesn't require the declaration) never gets seeded into
    # `self.var_types` here (contrast `_gen_stmt_GlobalStmt`, which DOES
    # seed it — see gen_module's `if name in self._global_var_types and
    # name not in self.var_types: self.var_types[name] = ...`, but only
    # runs for an explicit `global` statement). Without this fallback, a
    # module-level global holding a function pointer obtained via
    # `alias = m.some_func` (see `_lower_MemberExpr`'s module-alias
    # function-value resolution) and later called from a DIFFERENT
    # function than the one that assigned it — the common "lazy-init a
    # global once, call it from anywhere" pattern, e.g. BUG-2026-049's
    # `_helper_add = m.helper_add` in `ensure_helper()` then
    # `_helper_add(...)` in `main()` — fell all the way through to
    # `_lower_named_call` below, which just guesses the call target is a
    # C function literally named after the Mojo variable (never true
    # here) instead of recognizing it as a real function-pointer value.
    # Local variable holding a BUILTIN-container method bound as a value
    # (`append = l.append; ...; append(x)`) — must be checked BEFORE both
    # bound-method/fnptr guards below: the boxed handle var is declared
    # int64_t exactly like a plain fnptr value, so the fnptr guard would
    # otherwise emit mojo_fnptr_call_N on an opaque getattr box. See
    # _lower_builtin_method_value / _lower_builtin_bound_method_call.
    if fname_raw in gen._builtin_method_values:
        return gen._lower_builtin_bound_method_call(fname_raw, node)

    _fname_var_ctype = _elem_name(gen.var_types.get(fname_raw)) or gen._global_var_types.get(fname_raw, '')
    if gimple_ctypes.TypeLattice.is_bound_method(gen._get_actual_type(_fname_var_ctype, fname_raw)):
        return gen._lower_bound_method_call(fname_raw, node, _fname_var_ctype)

    # A local that has held a `MojoBoundMethod *` in at least one branch
    # but whose declared type is void*/int64_t (branch-joined with a plain
    # fn-pointer / lambda value). Dispatch dynamically at runtime — see
    # _assign_target's `_bm_tainted_locals` bookkeeping.
    if fname_raw in getattr(gen, '_bm_tainted_locals', ()):
        return gen._lower_maybe_bound_call(fname_raw, node)

    # Local variable (or captured variable) holding a function pointer.
    # Emit a proper function-pointer call via a C cast. Any name that is
    # a LOCAL VARIABLE here (not a known function/builtin, which the
    # dispatch above already handled) MUST be a function pointer — e.g.
    # `func(self.interpreter)` where func came from a `for name, func in
    # test_funcs:` tuple loop. Its declared type can be a misleading
    # first-decl-wins `char *` (a sibling `_gen_for_dict` branch declared
    # it for the dict-iteration arm), so treat any var-types local as a
    # fnptr call rather than guessing it names a C function.
    # A CAPTURING lambda bound to a local and called only through that
    # local: lower its body right here, in this scope, where the captured
    # names already resolve. Lifted to a function pointer the body named
    # variables that don't exist in it, and each read stubbed to 0 — a
    # silent wrong answer with exit 0. Guarded by mojo/middle/lambdareduce's
    # escape analysis, so a lambda that outlives its call site never
    # reaches here.
    _red = getattr(gen, '_inlined_lambdas', None) or {}
    _red_lambda = _red.get(fname_raw)
    if _red_lambda is not None:
        return _lower_inlined_lambda_call(gen, _red_lambda, node)

    if _callee_is_fnptr_value(gen, fname_raw):
        _ct, _cv = gen._lower_fnptr_call(fname_raw, _fname_var_ctype, node)
        # `Foo(..)` on a local holding a run-time class makes an INSTANCE of it
        if gen._rtobj_kinds.get(('l', fname_raw)) == 'class':
            gen._rtobj_kinds[('v', _cv)] = 'inst'
        return _ct, _cv

    # PART 6 (2026-10-23, closing piece): the system stat() C-ABI FFI — see
    # _CABI_STAT_BLOCK's own comment for the full measured chain, the
    # closed <sys/stat.h> route, and the validation. Gated to the exact
    # shape nothing else can serve: a BARE `stat(<one char* arg>)` call in
    # a TU that has no import or local binding for `stat` — the isolated
    # monomorphized getsize[PathLike] TU, where `stat` is the stdlib
    # generic (std/os/fstat.mojo:179) the bound body still spells bare.
    # Every main-pipeline TU is excluded by construction: path.mojo
    # IMPORTS stat (from ..fstat — `stat in gen.imported_symbols`) and
    # fstat.mojo locally Binds it, so the gate cannot fire there (their
    # C is byte-identical to master — verified by the full-tree A/B).
    # The ONE positional argument must lower to `char *` (the pinned
    # String-path convention: after the part-5 __fspath__ identity fix the
    # arg IS the path buffer, exactly what the real 2-arg signature
    # `int stat(const char *, struct stat *)` takes as arg 1 — the
    # as_c_string_span view over the same buffer). A stat call with any
    # other argument type keeps the pre-branch path exactly (the honest
    # declared-red, not a widened guess).
    if (fname_raw == 'stat'
            and isinstance(node.func, gimple_ctypes.IdentExpr)
            and not node.kwargs
            and len(node.args) == 1
            and 'stat' not in gen.imported_symbols
            and not gen._locally_binds_name('stat')):
        _stat_rt, _stat_rv = gen.lower_expr(node.args[0])
        if gimple_ctypes.TypeLattice.is_cstr(_stat_rt):
            gen._needs_cabi_stat = True
            if 'gs_stat_result' not in gen.struct_field_types:
                gen.struct_field_types['gs_stat_result'] = _CABI_STAT_RESULT_FIELDS
            if 'gs_ctimespec' not in gen.struct_field_types:
                gen.struct_field_types['gs_ctimespec'] = _CABI_STAT_CTIMESPEC_FIELDS
            # The call returns a gs_stat_result * (this codegen's universal
            # struct-as-pointer convention) so the chained `.st_size` read
            # resolves through _lower_MemberExpr's static field branch
            # (`struct_field_types['gs_stat_result']` was just registered)
            # as a direct `->st_size` field read — NOT the pre-branch
            # boxed-word + dynamic `_mojo_dispatch_getattr` model.
            _stat_t = gen._rt_call('gs_stat_result *', 'stat_8_PathLike_6_String', [_stat_rv])
            return 'gs_stat_result *', _stat_t

    return gen._lower_named_call(fname_raw, node)


def _lower_builtin_len(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    # A resumable iterator local answers with what is LEFT, not with its
    # container's total length — this branch has to come before the storage
    # dispatch below, which would otherwise read `mojo_list_len(it)` and
    # report the length the container had BEFORE any `next()` ran. It was
    # silent and exit 0, and it is what `test/collections/test_span.mojo`'s
    # `assert_equal(len(it), 0)` after draining the iterator is written
    # against. See mojo/middle/itcursor.py's `remaining`.
    _cur = None
    if (isinstance(node.args[0], gimple_ctypes.IdentExpr)
            and not gen._locally_binds_name('len')):
        _cur = itc.cursor_for(gen, gen._cname(node.args[0].name))
    if _cur is not None:
        return 'int64_t', itc.remaining(gen, _cur)
    at, av = gen.lower_expr(node.args[0])
    _refuse_namedtuple_tuple_use(gen, at, 'calling len on')
    # An in-TU iterator-factory wrapper (`z = enumerate(x)` / `take(x, n)`
    # / ... after the lift — the pre-pass's builtin table still types the
    # binding `MojoList *`, but the emitted value is a lazy
    # `_Enumerate_... *` / `_TakeIterator_... *` struct). `len` must answer
    # the element count WITHOUT consuming, and the wrapper's in-TU
    # `bounds()` is exactly the non-consuming length: it returns a
    # 2-element tuple list [lower, upper] and `upper` is the number of
    # elements left — enumerate delegates to its inner list's bounds
    # (upper = remaining length), take's rewritten body answers
    # min(count, remaining), drop's max(0, len - n) (all measured in the
    # ladder C, where `bounds(e)` reads back as a boxed tuple list and the
    # consumer takes `mojo_list_get_int(tup, 1)`). The module-GLOBAL read-
    # back arrives boxed (int64_t) with the wrapper pointer carried in
    # `_actual_types` by _note_global_store_types, so resolve the actual
    # type first. Without this the call fell to the struct branch below,
    # found no `_len` field / `__len__` method, and silently answered 0 —
    # and with the stale `MojoList *` local type it was worse:
    # `mojo_list_len` on the struct header printed pointer bits
    # (measured: test_gimple_runner's gimple_enumerate_value_printed).
    _wct = None
    if isinstance(at, str) and gimple_ctypes.TypeLattice.ends_in_star(at) \
            and at[:-2] in getattr(gen, '_intu_prereg_structs', ()):
        _wct = at
    else:
        _wact = gen._get_actual_type(at, av)
        if isinstance(_wact, str) and gimple_ctypes.TypeLattice.ends_in_star(_wact) \
                and _wact[:-2] in getattr(gen, '_intu_prereg_structs', ()):
            _wct = _wact
            av = gen._cast(_wact, av)
    if _wct is not None and _struct_defines_method(gen, _wct[:-2], 'bounds'):
        _csn = _wct[:-2]
        _bsym = gen._struct_method_csym(_csn, 'bounds', '')
        # The in-TU `bounds()`'s return is representation-dependent: the
        # spliced `_Enumerate` one answers the 2-element [lower, upper]
        # tuple list UNBOXED (`MojoList *` — measured 2026-10-22,
        # gimplerunner `print(len(enumerate([7, 8])))`: the old boxed-word
        # temp was gcc's `makes integer from pointer without a cast`), the
        # older ladder spellings boxed it. Type the temp on the registered
        # return, and take the unboxed pointer without a cast.
        _bret = gen.func_return_types.get(_bsym, 'int64_t')
        if gimple_ctypes.TypeLattice.is_list(_bret):
            _tupl = gen._rt_call('MojoList *', f"{_bsym}", [f"{av}"])
        else:
            _tup64 = gen._rt_call('int64_t', f"{_bsym}", [f"{av}"])
            # The chokepoint (R3 guard: test_no_new_container_casts.py counts
            # ad-hoc container-kind casts outside emit_resolve.py), not a
            # hand-written (MojoList *) — same emitted cast, counted cast.
            _tupl = gen._coerce_to_type('int64_t', 'MojoList *', _tup64)
        _i1 = gen._new_val('int64_t', '(int64_t)1')
        return 'int64_t', gen._rt_call('int64_t', 'mojo_list_get_int', [_tupl, _i1])
    _LEN_FNS = {
        'MojoStr *':  f'mojo_str_codepoint_len ({av}->data)',
        'MojoBytes *': f'mojo_bytes_len ({av})',
        'MojoMemoryView *': f'mojo_memoryview_len ({av})',
        'MojoList *': f'mojo_list_len ({av})',
        'MojoDict *': f'mojo_dict_len ({av})',
        'MojoSet *':  f'mojo_set_len ({av})',
    }
    if at in _LEN_FNS:
        # `len(<fresh container>)` (`len(mk(i))`, `len(s.split())`, `len([..])`)
        # reads the length once and the operand is never seen again, so it is
        # freed here. This is the builtin call only: the same `mojo_list_len`
        # also backs truthiness tests, whose operand the caller may reuse, which
        # is why the free lives in this lowering and not in the runtime call.
        _len_fresh = ((gimple_ctypes.TypeLattice.is_set(at) or gimple_ctypes.TypeLattice.is_dict(at) or gimple_ctypes.TypeLattice.is_list(at))
                      and gen._is_fresh_container_operand(node.args[0], av))
        _len_t = gen._new_val('int64_t', _LEN_FNS[at])
        if _len_fresh:
            gen._free_fresh_container(av, at)
        return 'int64_t', _len_t
    if gimple_ctypes.TypeLattice.is_cstr(at):
        # A plain string (the overwhelmingly common representation of
        # Mojo/Python `str` in this compiler) had no case here at all —
        # fell all the way to the final "unsupported type" fallback,
        # so len(any_string) always silently returned 0. Found via
        # len(c_code) on a real compiled program's C output.
        # A FRESH string temp (`len(mk(i))`, `len(s[1:3])`, `len("a" + b)`)
        # is a malloc block nothing else can name, and the length is all this
        # call reads — so it is freed here, the same bargain the container
        # branch above makes, and AFTER the length has been read (the call is
        # emitted first: freeing before it is a use-after-free, which is what
        # the first version of this did). `_owned_free_runtime_fn` answers ''
        # for a `char *`, which is why the branch it now takes is spelled out.
        _lit = node.args[0]
        if (isinstance(_lit, gimple_ctypes.StringLiteral)
                and not getattr(_lit, 'is_interpolated', False)
                and not getattr(_lit, 'is_bytes', False)):
            # A raw literal keeps its backslashes as characters, and the
            # compiled string pool emits them doubled; decoding C escapes
            # here counted r"\n" as one character where CPython says two.
            if getattr(_lit, 'is_raw', False):
                _cp = len(_lit.value)
            else:
                _cp = len(decode_c_escapes(_lit.value))
            return 'int64_t', gen._new_val('int64_t', str(_cp))
        # A word of unknown kind (`'w'` — bytes value, or `or` of bytes that
        # yields a word): dispatch at runtime through `mojo_len_word`.
        if _is_dyn_word_operand(gen, node.args[0], av) or (
                isinstance(node.args[0], gimple_ctypes.IdentExpr)
                and _as_str(node.args[0].name) in getattr(gen, '_dyn_word_locals', ())):
            return 'int64_t', gen._call_expr('int64_t', 'mojo_len_word',
                                            [('int64_t', gen._to_int64('char *', av))])
        _len_t = gen._call_expr('int64_t', 'mojo_str_codepoint_len', [('char *', av)])
        if gen._is_fresh_container_operand(node.args[0], av):
            gen._free_fresh_container(av, at)
        return 'int64_t', _len_t
    _dsub_len = gen._dict_subclass_of(at)
    if _dsub_len and not gen._struct_defines_method(_dsub_len, '__len__'):
        dp = gen._new_val('MojoDict *', f"{av}->_data")
        return 'int64_t', gen._rt_call('int64_t', 'mojo_dict_len', [dp])
    _bsub_len = gen._bytes_subclass_of(at)
    if _bsub_len and not gen._struct_defines_method(_bsub_len, '__len__'):
        bp = gen._new_val('MojoBytes *', f"{av}->_data")
        return 'int64_t', gen._call_expr('int64_t', 'mojo_bytes_len', [('MojoBytes *', bp)])
    if gimple_ctypes.TypeLattice.ends_in_star(at) and at[:-2] in gen.struct_field_types:
        _sn = at[:-2]
        if '_len' in gen.struct_field_types[_sn]:
            return 'int64_t', gen._new_val('int64_t', f'{av}->_len')
        # `len(obj)` where obj is a user class that DEFINES `__len__` is a
        # call to that method — Python's rule, and the same one the
        # dict/bytes branches above already honour via
        # `_struct_defines_method`. Without it the call fell through to the
        # final "unsupported type" fallback and silently answered 0: a
        # model's `len(self.vocab)` reported a 0-token vocabulary while
        # every other number on the same line was right. The `_len` FIELD
        # is the runtime's own convention (Span/Slice); a Python class
        # spells it as a method instead, and both spellings are real.
        if gen._struct_defines_method(_sn, '__len__'):
            import mojo.backend_gimple.emit_funcs as _gef
            _msym = _gef._struct_method_csym(gen, _sn, '__len__', '')
            return 'int64_t', gen._call_expr(
                'int64_t', _msym, [(at, av)])
    if gimple_ctypes.TypeLattice.is_int_word(at) and isinstance(node.args[0], gimple_ctypes.IdentExpr) \
            and _as_str(node.args[0].name) in ginf.mixed_value_locals(gen):
        # A container/scalar name (`mixed_value_locals`) is a box-holding word
        # whose kind changes with each store, so the static `_actual_types`
        # arms below would answer for the store that happened to be seen last
        # (`x = [1, 2]; len(x); x = 5; len(x)` read a list header out of the
        # int 5). The runtime answers by kind: a list/dict/set/bytes/str its
        # length, anything else (an int) a TypeError, as CPython raises.
        return 'int64_t', gen._call_expr('int64_t', 'mojo_len_word',
                                        [('int64_t', gen._ensure_local('int64_t', av))])
    if gimple_ctypes.TypeLattice.is_int_word(at):
        # `at` is just the local's declared storage type — for a value
        # widened to int64_t because it's joined with other assignment
        # sites in the same function (e.g. `rest = raw[prefix_len:]`
        # then `rest = raw`, both really char*), the actual pointer kind
        # survives in _actual_types (set wherever the value was stored;
        # see AssignStmt's "Track actual type if storing a pointer as
        # int64_t"). Blindly assuming MojoList* here — the previous,
        # only case — misroutes a boxed char* through mojo_list_len,
        # which then reads len*8 bytes off the string as if they were a
        # MojoList header. Found via fire_compiler.py's own
        # _strip_string_prefix_and_quotes: len(rest) on a `rest` that's
        # really a string segfaulted deep in mojo_list_get_int.
        actual = gen._actual_types.get(av)
        if gimple_ctypes.TypeLattice.is_cstr(actual):
            cp = gen._cast('char *', av)
            return 'int64_t', gen._call_expr('int64_t', 'mojo_strlen', [('char *', cp)])
        if gimple_ctypes.TypeLattice.is_dict(actual):
            dp = gen._coerce_to_type('int64_t', 'MojoDict *', av)
            return 'int64_t', gen._rt_call('int64_t', 'mojo_dict_len', [dp])
        if gimple_ctypes.TypeLattice.is_set(actual):
            sp = gen._coerce_to_type('int64_t', 'MojoSet *', av)
            return 'int64_t', gen._rt_call('int64_t', 'mojo_set_len', [sp])
        if gimple_ctypes.TypeLattice.is_list(actual):
            # A statically RECORDED kind, so this is the fast path and not the
            # question `mojo_list_len` used to be answering by accident: no
            # registry query is needed for a slot whose kind `_actual_types`
            # already knows, and the three arms above it are the same fast path
            # for the other two. Only the arm BELOW this one is the query.
            lp = gen._coerce_to_type('int64_t', 'MojoList *', av)
            return 'int64_t', gen._rt_call('int64_t', 'mojo_list_len', [lp])
        # NO recorded kind: the slot really is polymorphic, so ASK — and ask
        # the same way `repr` does. A parameter whose call sites are a list AND
        # a string, a conditional that assigns two kinds, a value forwarded from
        # either: for all of them `_actual_types` has nothing (there is no
        # single store to record — the slot is one C type and several kinds),
        # and committing to `mojo_list_len` was a header read out of whatever
        # the word addressed, non-deterministically, since that is whatever
        # follows the bytes. That defect's doc is deleted with its fix, so it is
        # named here by the mechanism: `len()` had no type-erasure
        # discriminator at all, and its lowering committed to the one accessor
        # the slot's DECLARED C type implied.
        #
        # `emit_infra._len_of_boxed` is `mojo_cstr_or_int_str`'s discriminator
        # asked the length question, and it is the SAME chain
        # `emit_infra._repr_boxed_container` already walks for the repr side, so
        # `len` and `print` cannot disagree about what a boxed word holds. Its
        # last arm is this very `mojo_list_len`, so an input none of the
        # registries recognise keeps exactly the answer it had — which is what
        # makes it a strict improvement rather than a change of behaviour for
        # everything else. Its `_ensure_local` fetch is what makes it compile
        # under `-fgimple` when the slot is declared as some other scalar
        # (`mojo/middle/coro.py`'s `int pininfo`); `_new_val` casts literals
        # only and emits a non-trivial conversion gcc rejects outright.
        return 'int64_t', ginf._len_of_boxed(gen, av)
    return 'int64_t', gen._new_val('int64_t', f'(int64_t)0  /* len() on unsupported type {at} */')


def _isinstance_one_type(gen, obj_type: str, obj_val: str, type_name: str,
                         obj_node=None) -> str:
    """Emit the check for `isinstance(x, SingleType)` and return a _Bool
    value name. Factored out of _lower_builtin_isinstance so `isinstance(x,
    (A, B, ...))` (a tuple of types) can OR together one of these per
    alternative instead of the previous always-False stub."""
    # A `char *`-declared variable that is really a word of unknown kind (the
    # shared loop variable of an untyped `for`'s dict/list dispatch): its C
    # type says nothing, so the question goes to the runtime, as for any
    # boxed handle.
    if gimple_ctypes.TypeLattice.is_cstr(obj_type) and _as_str(obj_val) in gen._dyn_word_locals:
        obj_val = gen._cast('int64_t', obj_val)
        obj_type = 'int64_t'
    if gen._rtobj_kinds.get(('l', type_name)) == 'class':
        # a class made at run time: the class table answers (instance's class or a base of it)
        cw = gen._new_val('int64_t', type_name)
        r = gen._call_expr('int', 'mojo_isinstance_rtclass',
                           [('int64_t', gen._to_int64(obj_type, obj_val)), ('int64_t', cw)])
        return gen._cast('_Bool', r)
    if type_name == 'type':
        if gen._rt_classes_made:
            # a class made at run time is an instance of `type`
            r = gen._call_expr('int', 'mojo_isinstance_type',
                               [('int64_t', gen._to_int64(obj_type, obj_val))])
            return gen._cast('_Bool', r)
        return gen._new_val('_Bool', '0')  # no run-time class in this module: nothing is a `type`
    if type_name == '_MojoFloat8Value':
        # A float8 scalar is a float8 box in the tagged word (mojo_box_from_f8).
        r = gen._call_expr('int', 'mojo_is_f8_box',
                           [('int64_t', gen._to_int64(obj_type, obj_val))])
        return gen._cast('_Bool', r)
    if type_name == 'tuple':
        # A tuple's runtime representation is a MojoList carrying the
        # `mojo_mark_as_tuple` marker (see _lower_tuple_literal). Neither
        # the static C type (MojoList *, shared with plain lists) nor the
        # scalar _TYPE_IDS table can answer `isinstance(x, tuple)` — it
        # needs the runtime marker check (mojo_isinstance_p type_id 8).
        # Without this every `isinstance(top, tuple)` on a boxed/popped
        # heterogeneous value fell through to `mojo_isinstance_p(_, 0)`,
        # which is unconditionally false — so the tuple branch was dead.
        iv = gen._cast('int64_t', obj_val)
        res = gen._new_temp('int')
        gen._rt_into(res, 'mojo_isinstance_p', [iv, '8'])
        return gen._cast('_Bool', res)
    if type_name in gen.struct_field_types:
        # A real user-defined struct/dataclass type: compare the
        # object's runtime type tag (see mojo_read_type_tag in
        # runtime/fire_runtime.c, and the tag stamped by every
        # _alloc_<StructName> helper) against this type's own
        # deterministic hash — NOT the always-false mojo_isinstance()
        # stub below, which only covers scalar builtins with no
        # tagged runtime representation. Was a real, general bug:
        # isinstance(node, AnyStructType) always took the "not this
        # type" branch when compiled, found via find_imports() (used
        # by `fire.py --dump`'s own do_imports resolution) never
        # recognizing an import statement nested in a function/if/try
        # block once self-hosted.
        target_id = gimple_exprtypes._struct_type_id(type_name)
        # A value statically typed as a container/string runtime type
        # (`char *`/`MojoList *`/`MojoSet *`/`MojoDict *`) can never be an
        # instance of a user-defined struct/dataclass under this runtime's
        # object model — none of these carry the tagged-struct header
        # `mojo_read_type_tag` expects as its first 8 bytes. Falling
        # through to the `obj_type.endswith(' *')` branch below (true for
        # ALL FOUR, since they're pointer types too) cast the string/
        # container pointer straight into `mojo_read_type_tag` as if it
        # WERE a struct address — a real, ASan-confirmed heap-buffer-
        # overflow (8-byte read on e.g. a 5-byte `char *` token substring
        # from `mojo_regex_substr`, reached via `isinstance(<AST leaf>,
        # SomeNodeType)` during `fire_compiler._scan_yield_bearing`'s
        # generic recursive walk) as well as a semantically wrong result
        # even when it happened not to fault. Statically false, no read.
        if (gimple_ctypes.TypeLattice.is_set(obj_type) or gimple_ctypes.TypeLattice.is_dict(obj_type) or gimple_ctypes.TypeLattice.is_cstr(obj_type) or gimple_ctypes.TypeLattice.is_list(obj_type)):
            return gen._new_val('_Bool', '0')
        if gimple_ctypes.TypeLattice.ends_in_star(obj_type):
            ov_local = gen._ensure_local(obj_type, obj_val)
            vp = gen._cast('void *', ov_local)
            addr = gen._cast('int64_t', vp)
        elif gimple_ctypes.TypeLattice.is_word(obj_type):
            addr = obj_val
        else:
            addr = gen._cast('int64_t', obj_val)
        # MRO-aware, in the runtime: a subclass instance's tag is the
        # SUBCLASS's, so plain `tag == _struct_type_id(base)` fails
        # `isinstance(dog, Animal)`. mojo_struct_isinst answers the
        # derivation from the registered class table (base edges) and falls
        # back to plain tag equality for structs with no bases, which are
        # never registered — so same-class isinstance keeps working for
        # every struct.
        target = gen._cast('int64_t', f"{target_id}")
        res = gen._call_expr('int', 'mojo_struct_isinst',
                             [('int64_t', addr), ('int64_t', target)])
        cmp_t = gen._new_temp('_Bool')
        gen._binop_into(cmp_t, res, '!=', '0')
        if gen._rt_classes_made:
            # an instance of a class made at run time that derives this static class: its
            # header is not a struct tag, the class table knows the bases
            rt = gen._call_expr('int', 'mojo_isinstance_rtclass', [('int64_t', addr), ('int64_t', target)])
            # The cast goes in its own statement: a GIMPLE binary operand must
            # be a bare SSA name, so `a | (_Bool)b` is `expected expression
            # before '(' token` in every function that reaches this arm.
            rt_b = gen._cast('_Bool', rt)
            both = gen._new_temp('_Bool')
            gen._binop_into(both, cmp_t, '|', f"{rt_b}")
            return both
        return cmp_t
    _TYPE_IDS = {'bool': '1', 'int': '2', 'float': '3', 'str': '4',
                 'list': '5', 'dict': '6', 'set': '7', 'tuple': '8',
                 'bytes': '9', 'bytearray': '9', 'frozenset': '7',
                 'frozendict': '10'}
    type_id = _TYPE_IDS.get(type_name, '0')
    # Scalar isinstance by STATIC type. The runtime mojo_isinstance stub
    # always returns 0 (false), so e.g. `isinstance(node.name, str)` was
    # ALWAYS False for a char* name once compiled — every VarDecl's
    # `isinstance(node.name, str)` guard (gimple_codegen.py's own
    # `_gen_stmt_VarDecl`) then treated node.name as a non-string and
    # formatted the char* as an integer, emitting raw heap addresses as
    # variable/type names in the native .ci (A5 part 2). A char* IS str,
    # an int64_t/int IS int, a MojoList* IS list, etc. — this codebase's
    # representation makes the static C type a sound verdict. Only an
    # ambiguous boxed int64_t falls through to the (still always-false)
    # mojo_isinstance stub.
    _SCALAR_TYPE_MATCH = {
        'str':   ('char *', 'MojoStr *'),
        'int':   ('int', 'int64_t', 'uint64_t', 'int8_t', 'int16_t', 'int32_t',
                  'uint8_t', 'uint16_t', 'uint32_t', 'long', 'short', 'size_t', '_Bool'),
        'float': ('double', 'float', '__fp16'),
        'bool':  ('_Bool',),
        'list':  ('MojoList *',),
        'dict':  ('MojoDict *',),
        'frozendict': ('MojoDict *',),
        'set':   ('MojoSet *',),
        # bytes / bytearray share the MojoBytes * representation, so at the
        # C-type level they are indistinguishable — `isinstance(x, bytes)`
        # and `isinstance(x, bytearray)` both match any MojoBytes * value.
        # A type tag on MojoBytes would be needed to discriminate; not
        # worth the struct-layout churn for this compiler.
        'bytes': ('MojoBytes *',),
        'bytearray': ('MojoBytes *',),
        'memoryview': ('MojoMemoryView *',),
    }
    # A builtin-`bytes` subclass instance (`class _Extra(bytes)`) IS a
    # `bytes` for isinstance purposes even though its C type is the
    # subclass struct pointer, not `MojoBytes *`. See
    # COMPILE_FAIL_zipfile___init__.
    if type_name in ('bytes', 'bytearray') and gen._bytes_subclass_of(obj_type):
        return gen._new_val('_Bool', '(_Bool)1')

    # An `int64_t` that is a word of UNKNOWN kind -- an unannotated or
    # `object` parameter, an untyped attribute read, a local bound from one --
    # is not thereby an int: it holds AST nodes, strings and containers as
    # often. Answering `isinstance(value, int)` True from the C type made
    # `isinstance(value, (str, bytes, int, float))` True for every node in the
    # self-hosted compiler's generic AST walks, which then pruned every child.
    # The runtime answers it instead (`mojo_isinstance_p`'s int arm).
    _ov_name = _as_str(obj_val)
    _unknown_word = (gimple_ctypes.TypeLattice.is_c_int(type_name) and gimple_ctypes.TypeLattice.is_word(obj_type)
                     and (gen._word_is_dyn(_ov_name)
                          or _ov_name in gen._dyn_word_locals
                          or _ov_name in getattr(gen, '_cur_untyped_params', ())))
    # `isinstance(True, bool)`: a BoolLiteral lowers to a plain C `int` (the
    # same word an integer literal takes), so the C-type table cannot tell
    # the two apart and the runtime stub answered False -- where CPython says
    # True for the literal and False for the int 1 (flow/33's
    # `not isinstance(item, bool)` then counted a True as an int). The
    # SOURCE expression's static type can tell: ask `_quick_type`, which
    # answers `_Bool` for a bool literal and for every name it inferred as a
    # bool.
    if obj_node is not None and type_name == _PY_BOOL_TYPE_NAME:
        try:
            _bq = _as_str(gen._quick_type(obj_node))
        except Exception:
            _bq = ''
        if gimple_ctypes.TypeLattice.is_bool(_bq):
            return gen._new_val('_Bool', '1')
    if type_name in _SCALAR_TYPE_MATCH and not _unknown_word:
        if obj_type in _SCALAR_TYPE_MATCH[type_name]:
            # `isinstance(t, list)` where `t` may be a TUPLE. A tuple is a
            # MojoList carrying the mojo_mark_as_tuple marker (there is no
            # separate container type — see _lower_tuple_literal), so the
            # static C type cannot answer this one, and answering it
            # statically made every tuple report itself a list:
            # `isinstance(b'a=b'.partition(b'='), list)` was True. Checked
            # BEFORE the NULL branch below, which is also a pointer case:
            # a NULL is not a tuple either, so both agree there and the
            # order is only about keeping this one visible.
            if gimple_ctypes.TypeLattice.is_list(obj_type) and type_name == 'list':
                # Every step below is one GIMPLE operation with no
                # parenthesised sub-expression, because a `__GIMPLE`
                # function's body must ALREADY be valid GIMPLE — GCC
                # parses it with the raw GIMPLE parser rather than
                # parsing C and gimplifying it. That grammar has no `!`
                # ("'!' not valid in GIMPLE"), no `&&`
                # ("'&&' not valid in GIMPLE"), and no cast in a call
                # ARGUMENT ("invalid argument to gimple call"), and it
                # rejects a parenthesised RHS outright ("expected
                # expression before '(' token"). So: `not x` becomes
                # `x == 0`, `a && b` becomes `a * b` over two
                # already-normalised 0/1 temps, and the `mojo_is_tuple`
                # cast is applied by `_call_expr`'s own argument
                # coercion (which routes a differing type through a temp)
                # instead of being written into the call text.
                #
                # This used to be written as
                #     _t = !mojo_is_tuple ((MojoList *)v);
                #     _b = (_a != 0) && (_t != 0);
                # which is fine C and rejected GIMPLE — it compiled for
                # every NON-`__GIMPLE` body, so the failure only appeared
                # where this isinstance() sits inside a closure-lifted
                # nested function (which IS `__GIMPLE`): 4 errors in
                # `_scan_container_elems_walk` alone, in
                # `mojo/middle/infra_infer.py`'s recursive `walk`, and
                # the same lowering breaks 3 more `__GIMPLE` closure
                # bodies later in the file.
                iv = gen._cast('int64_t', obj_val)
                isl = gen._call_expr('int', 'mojo_is_registered_list',
                                     [('int64_t', iv)])
                tup = gen._call_expr('int', 'mojo_is_tuple',
                                     [('MojoList *', obj_val)])
                isl_b = gen._cmp(isl, '!=', '0')
                notup_b = gen._cmp(tup, '==', '0')
                # `*` on two temps each normalised to strict 0/1 above is
                # exactly `&&`, and is a single GIMPLE binary operation.
                return gen._binop('_Bool', isl_b, '*', notup_b)
            # Python 3.15: `dict` and `frozendict` share MojoDict * but are
            # disjoint types (a frozendict is NOT a dict instance). The
            # frozen flag decides, so the static non-null shortcut is wrong.
            if gimple_ctypes.TypeLattice.is_dict(obj_type) and type_name in ('dict', 'frozendict'):
                res = gen._new_temp('int')
                iv = gen._cast('int64_t', obj_val)
                gen._rt_into(res, 'mojo_isinstance_p', [iv, f"{type_id}"])
                return gen._cast('_Bool', res)
            if gimple_ctypes.TypeLattice.ends_in_star(obj_type):
                # A NULL pointer here means None (e.g. the "default"
                # branch of a dynamic getattr(obj, attr, None) on a
                # struct that doesn't have this field — see the A5
                # getattr-with-default lowering above, which types the
                # result by the FIELD NAME across all structs, not by
                # this particular object). isinstance(None, list) must
                # be False even though the static C type matches —
                # checking the static type alone made every such
                # "attribute absent" NULL look like a real empty-or-full
                # list, which then got pushed onto a caller's worklist
                # and iterated as if non-null (real bug: unbounded
                # memory growth / wild-pointer crash self-hosting a
                # large file, root-caused via _register_imported_structs
                # __collect's `getattr(st, attr, None)` +
                # `isinstance(sub, list)` walk).
                iv = gen._cast('int64_t', obj_val)
                zero = gen._new_val('int64_t', '(int64_t)0')
                return gen._cmp(f"{iv}", '!=', zero)
            return gen._new_val('_Bool', '(_Bool)1')
        # A `char *` slot that may hold a BYTES WORD. The static verdict
        # "`char *` is a str, so it is not bytes" is unsound for bytes:
        # an unannotated parameter defaults to `char *` (str) and an
        # untyped caller passes a registered `MojoBytes *` word through
        # that slot bit-pattern-wise — `glob.has_magic(s)` with
        # `s=b'*.py'` (CPython's `isinstance(s, bytes)` dispatch) folded
        # to `0 != 0`, took the str branch, and matched a str-compiled
        # pattern against the bytes object's own struct header: no match,
        # so `_iglob` walked the no-magic branch, lstat'd the pattern
        # itself, and `sorted(glob.glob(b'*.py', root_dir=...))` printed
        # `[]` instead of `[b'a.py']` (bugs/SUITE_globcompiled). The
        # registry answers soundly — a real C string is never a
        # registered bytes object, so the probe changes no str's answer —
        # exactly the way the `int64_t`-word arm below already goes to
        # `mojo_isinstance_p`.
        if type_name in ('bytes', 'bytearray') and (gimple_ctypes.TypeLattice.is_voidp(obj_type) or gimple_ctypes.TypeLattice.is_cstr(obj_type)):
            res = gen._new_temp('int')
            iv = gen._cast('int64_t', obj_val)
            gen._rt_into(res, 'mojo_isinstance_p', [iv, f"{type_id}"])
            return gen._cast('_Bool', res)
        if not (gimple_ctypes.TypeLattice.is_word(obj_type) or gimple_ctypes.TypeLattice.is_voidp(obj_type) or gimple_ctypes.TypeLattice.is_no_type(obj_type)):
            return gen._new_val('_Bool', '(_Bool)0')
    res = gen._new_temp('int')
    if (gimple_ctypes.TypeLattice.is_voidp(obj_type) or gimple_ctypes.TypeLattice.is_list(obj_type) or gimple_ctypes.TypeLattice.is_cstr(obj_type) or gimple_ctypes.TypeLattice.is_dict(obj_type) or gimple_ctypes.TypeLattice.is_set(obj_type)) or gimple_ctypes.TypeLattice.ends_in_star(obj_type):
        iv  = gen._cast('int64_t', obj_val)
        # `mojo_isinstance_p` (int64_t arg), NOT `mojo_isinstance((int)iv)`:
        # the old cast truncated the pointer to 32 bits so the runtime's
        # list/dict registry lookup always missed. The full-width entry
        # point makes `isinstance(node, list)` / `isinstance(node, dict)`
        # actually work for a boxed handle — the compiler's own generic
        # AST walkers depend on it when self-hosted.
        gen._rt_into(res, 'mojo_isinstance_p', [iv, f"{type_id}"])
    else:
        # Widen through an explicit int64_t temp here too. The operand at
        # this point is typically an `int64_t`-typed BOXED handle (an
        # unannotated AST-node parameter, e.g. `_walk_ast_into(node, ...)`),
        # i.e. exactly the case that must not be truncated — see
        # mojo_isinstance's own definition for what the 32-bit form cost.
        _iv = gen._cast('int64_t', obj_val)
        gen._rt_into(res, 'mojo_isinstance_p', [_iv, f"{type_id}"])
    return gen._cast('_Bool', res)




def _lower_float8_value_box(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`_MojoFloat8Value(spelling, value)` in compiled code: a float8 box word."""
    st, sv = gen.lower_expr(node.args[0])
    if not gimple_ctypes.TypeLattice.is_cstr(st):
        sv = gen._cast('char *', f"{sv}")
    vt, vv = gen.lower_expr(node.args[1])
    dv = vv if gimple_ctypes.TypeLattice.is_double(vt) else gen._cast('double', f"{vv}")
    return 'int64_t', gen._call_expr('int64_t', 'mojo_box_from_f8',
                                     [('double', dv), ('char *', sv)])


def _lower_builtin_isinstance(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    obj_type, obj_val = gen.lower_expr(node.args[0])
    type_arg = node.args[1]
    # `_Bool`, like any()/all(): an isinstance result printed as a bool (print(isinstance(1, int)) -> True).
    t = gen._new_temp('_Bool')
    _single_tn = _isinstance_type_name(type_arg)
    if _single_tn is not None:
        cmp_t = gen._isinstance_one_type(obj_type, obj_val, _single_tn,
                                         obj_node=node.args[0])
        gen._cast_into(t, '_Bool', f"{cmp_t}")
    elif isinstance(type_arg, gimple_ctypes.TupleExpr):
        # isinstance(x, (A, B, ...)) — OR together a per-alternative check
        # (see _isinstance_one_type). Previously stubbed to always-False,
        # which silently broke every `isinstance(s, (VarDecl, AssignStmt))`-
        # style filter once compiled — e.g. Parser._parse_struct's own
        # `[s for s in body if isinstance(s, (VarDecl, AssignStmt))]`
        # always produced an empty struct field list.
        acc = None
        for alt in type_arg.elements:
            _alt_tn = _isinstance_type_name(alt)
            if _alt_tn is None:
                continue
            # `_as_str`: the returned temp NAME is erased to int64_t on the
            # self-hosted path, so formatting it straight into the join below
            # printed the string's ADDRESS — `_t19 = 40139116528 | _t18;`.
            # A raw heap address in emitted code is both invalid C and a
            # per-run difference, since addresses move under ASLR.
            one = _as_str(gen._isinstance_one_type(obj_type, obj_val, _alt_tn,
                                                   obj_node=node.args[0]))
            # `|` not `||`: GIMPLE rejects a raw `||` token in a plain
            # assignment RHS ("not valid in GIMPLE") — only simple binary
            # ops are allowed. Bitwise OR on two already-computed _Bool
            # (0/1) values is equivalent and GIMPLE-legal.
            acc = one if acc is None else gen._new_val('_Bool', _as_str(acc) + ' | ' + one)
        if acc is None:
            acc = gen._new_val('_Bool', '0')
        gen._cast_into(t, '_Bool', f"{acc}")
    else:
        gimple_ctypes._debug_note('isinstance with complex type arg stubbed to 0')
        build.assign(gen, f'{t}', f'0', f'  /* TODO: isinstance with complex type arg */')
    return '_Bool', t


def _issubclass_class_name(gen, node) -> str:
    """The class NAME `node` syntactically names, or '' when it is a value.

    * a class declared in the source this gen has collected (`Base`, an
      import alias, a module-qualified `m.Derived`) -> its bare name;
    * `object` -> 'object': the top of every hierarchy, which is not in
      `_struct_bases` because it is never declared;
    * a variable/parameter/literal/expression -> '' (a word whose class-ness,
      if any, only the runtime can decide).

    A name the module binds as a local/global shadows a class of the same
    name, exactly as `_class_struct_of_arg` decides it for the other
    class-valued builtins.
    """
    tn = _isinstance_type_name(node)
    if tn is None:
        return ''
    if tn == 'object':
        return 'object'
    if isinstance(node, gimple_ctypes.IdentExpr):
        if tn in gen.var_types or tn in getattr(gen, '_global_var_types', ()):
            return ''
        # `from M import Class as Alias`: the alias's identity is the class's
        # defining name (the same map emit_exprs' class-as-value arm uses).
        tn = (getattr(gen, '_struct_import_aliases', None) or {}).get(tn, tn)
        if tn in (getattr(gen, '_struct_bases', None) or {}):
            return tn
        return ''
    # Module-qualified (`m.Derived`): the trailing name IS the class's name.
    # An imported module's structs are in `_struct_bases` by the time a
    # function body is lowered (the import is inlined first); should one be
    # collected later, the bare name is still what the class tag is hashed
    # from, and the runtime class table answers the hierarchy question.
    return tn


def _static_class_derives(gen, child: str, base: str) -> bool:
    """`child` is `base` or derives from it, by walking the PARSED hierarchy
    (`gen._struct_bases`, direct bases and bases of bases).

    `object` is not in that map: it is the top of every hierarchy, and the
    caller answers it before asking this. Cycle-safe, like the runtime's
    depth-limited `_class_derives` this mirrors.
    """
    if child == base:
        return True
    bases_map = getattr(gen, '_struct_bases', None) or {}
    seen: set = set()
    stack = [child]
    while stack:
        cur = stack.pop()
        for b in bases_map.get(cur, ()):
            bn = _as_str(b)
            if bn == base:
                return True
            if bn not in seen:
                seen.add(bn)
                stack.append(bn)
    return False


# Values whose AST shape alone proves they are not a class: a literal of any
# scalar kind, or a container literal. (A tuple is excluded here because a
# tuple of classes is a legal second argument and is handled separately.)
_ISSUBCLASS_NONCLASS_LITERALS = (
    IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral,
    EllipsisLiteral, NoneLiteral, ListExpr, DictExpr, SetExpr,
)


def _issubclass_operand_text(node) -> str:
    """Human-readable spelling of an operand for the refusal message."""
    if isinstance(node, (IntLiteral, FloatLiteral, BoolLiteral)):
        return _as_str(node.value)
    if isinstance(node, StringLiteral):
        return repr(_as_str(node.value))
    if isinstance(node, NoneLiteral):
        return 'None'
    if isinstance(node, EllipsisLiteral):
        return '...'
    if isinstance(node, IdentExpr):
        return _as_str(node.name)
    return type(node).__name__


def _issubclass_refuse(gen, node, why: str) -> None:
    """Honest compile-time refusal, the convention `asyncio.sleep(...)` uses:
    an operand that cannot name a class is never a weak stub / silent False."""
    raise RuntimeError(
        "cannot compile in-process: issubclass() argument "
        f"{_issubclass_operand_text(node)!r} is not a class ({why})")


def _issubclass_refuse_known_nonclass(gen, node, ctype: str) -> None:
    """Refuse an operand whose STATIC C type proves it is not a class word.

    A class word is `int64_t` (a static class lowers to its type tag;
    `_lower_IdentExpr`'s class-as-value arm) or a run-time class handle, which
    also travels as `int64_t`. A container or a struct/class INSTANCE cannot
    be one. Scalars are deliberately NOT refused here: an unannotated
    parameter that a module only ever passes into `issubclass` can be typed
    `char *` (or a narrow scalar) by call-site unanimity while really holding
    a class word, and the class table already answers 0 for a word that is not
    a class. Literals are refused by their AST shape before lowering.
    """
    if (gimple_ctypes.TypeLattice.is_set(ctype) or gimple_ctypes.TypeLattice.is_dict(ctype) or gimple_ctypes.TypeLattice.is_list(ctype)):
        _issubclass_refuse(gen, node, f"statically typed {ctype}")
    if gimple_ctypes.TypeLattice.ends_in_star(ctype) and ctype[:-2] in getattr(gen, 'struct_field_types', {}):
        _issubclass_refuse(gen, node, f"an instance of {ctype[:-2]}")


def _issubclass_word(gen, node, name: str) -> str:
    """The `int64_t` class WORD for one `issubclass` operand.

    A class-named operand is its type tag (`_struct_type_id`, the number every
    allocation site stamps and the runtime class table files it under);
    anything else is lowered as an ordinary expression and its static type is
    checked first (see `_issubclass_refuse_known_nonclass`).
    """
    if name != '':
        return gen._new_val('int64_t',
                            f'{gimple_exprtypes._struct_type_id(name)}LL')
    at, av = gen.lower_expr(node)
    _issubclass_refuse_known_nonclass(gen, node, at)
    return gen._to_int64(at, av)


def _issubclass_one(gen, a, b) -> str:
    """Emit `issubclass(a, b)` for ONE class `b`, return a `_Bool` value name.

    Three arms, one per way the operands can be known:

    * both operands are classes in this gen's parsed hierarchy -> the answer
      is a constant, from `_static_class_derives`;
    * otherwise a class-named operand becomes its type tag and any other a
      word, and the runtime class table answers (`mojo_issubclass_rtclass`,
      which reuses `_class_derives`, the same hierarchy walk `isinstance`
      uses). That covers a class made at run time (`Foo = type(...)`) and a
      word whose kind only the runtime knows (the compiler's own
      `issubclass(value, BaseException)`);
    * `object` is the top of every hierarchy, so it is answered statically
      (or, for a runtime word, by `mojo_is_classword`, which is True exactly
      for the words that name a class).
    """
    bases = getattr(gen, '_struct_bases', None) or {}
    an = _issubclass_class_name(gen, a)
    bn = _issubclass_class_name(gen, b)
    if an == '' and isinstance(a, _ISSUBCLASS_NONCLASS_LITERALS):
        _issubclass_refuse(gen, a, "a literal, not a class")
    if bn == '' and isinstance(b, _ISSUBCLASS_NONCLASS_LITERALS):
        _issubclass_refuse(gen, b, "a literal, not a class")
    if bn == 'object':
        if an != '':
            return gen._new_val('_Bool', '1')
        aw = _issubclass_word(gen, a, '')
        r = gen._call_expr('int', 'mojo_is_classword', [('int64_t', aw)])
        return gen._cast('_Bool', r)
    if an != '' and bn != '' and an in bases and bn in bases:
        ok = _static_class_derives(gen, an, bn)
        return gen._new_val('_Bool', '1' if ok else '0')
    if an == 'object':
        # `object` derives only from itself, and `bn == 'object'` was handled
        # above, so the answer is known without a table query even when the
        # other operand is not in this gen's map.
        return gen._new_val('_Bool', '0')
    aw = _issubclass_word(gen, a, an)
    bw = _issubclass_word(gen, b, bn)
    r = gen._call_expr('int', 'mojo_issubclass_rtclass',
                       [('int64_t', aw), ('int64_t', bw)])
    return gen._cast('_Bool', r)


def _lower_builtin_issubclass(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`issubclass(a, b)` — see `_issubclass_one` for the arms.

    A second operand that is a TUPLE of classes ORs one check per alternative
    (`isinstance`'s own tuple arm is the model); an empty tuple is False, as in
    CPython. `_Bool`, like isinstance/any/all, so a printed result says
    True/False.
    """
    t = gen._new_temp('_Bool')
    type_arg = node.args[1]
    if isinstance(type_arg, gimple_ctypes.TupleExpr):
        acc = None
        for alt in type_arg.elements:
            one = _as_str(_issubclass_one(gen, node.args[0], alt))
            # `|` not `||`: GIMPLE rejects a raw `||` token in an assignment
            # RHS; bitwise OR on two 0/1 _Bool values is equivalent.
            acc = one if acc is None else gen._new_val('_Bool', _as_str(acc) + ' | ' + one)
        if acc is None:
            acc = gen._new_val('_Bool', '0')
        gen._cast_into(t, '_Bool', _as_str(acc))
    else:
        cmp_t = _issubclass_one(gen, node.args[0], type_arg)
        gen._cast_into(t, '_Bool', _as_str(cmp_t))
    return '_Bool', t


def _bare_list_is_single_pass(gen, name) -> bool:
    """True when `name` is a bare list local bound by `map`/`filter`/`filterfalse`
    (see `_bind_bare_list_cursor`). A predicate on purpose: the caller used to take the
    record from `_bind_bare_list_cursor`, which answered None for every other name, and
    the compiled build does not test that None-or-record result with `is not None`
    (the `KeyError: cursor` the stage-2 dump of myinterpreter.py hit)."""
    if name not in itc.single_pass_names(getattr(gen, '_cur_func_body', None)):
        return False
    _at = gen._get_actual_type(_elem_name(gen.var_types.get(name, 'int64_t')),
                               gen._cname(name))
    return gimple_ctypes.TypeLattice.is_list(_at)


def _bind_bare_list_cursor(gen, name) -> dict:
    """Bind a resumable cursor for a bare `MojoList *` local, lazily.
    Only called once `_bare_list_is_single_pass` has said yes.

    `map(f, xs)` and `filter(f, xs)` materialize to a list (see
    `_lower_builtin_map`), so `it = map(...)` is a LIST local that Python
    still treats as a single-pass iterator. `next(it)` used to refuse: the
    cursor registry only knew cursors bound by `it = iter(<list>)`. Bind one
    on first `next()` here, so the following `list(it)` reads what is LEFT.

    Only a name bound from `map`/`filter`/`filterfalse` qualifies. A plain
    list local is NOT an iterator (`next(xs)` raises TypeError in CPython),
    and answering it with the first element is the silent wrong value the
    refusal in `_lc_next_word_receiver` exists to prevent. A non-list name is
    left alone -- the other next() arms decide it.
    """
    _cname = gen._cname(name)
    _rec = itc.cursor_for(gen, _cname)
    if _rec is not None:
        return _rec
    _cur = gen._new_temp('int64_t')
    gen._cast_into(_cur, 'int64_t', '0')
    _full = gen._call_expr('int64_t', 'mojo_list_len', [('MojoList *', _cname)])
    _elem = gen._elem_of(_cname) or 'int64_t'
    _rec = {'kind': 'list', 'src': _cname, 'cursor': _cur, 'full': _full,
            'elem': _elem, 'vct': itc.slot_ctype(_elem)}
    gen._list_iter_cursor[_cname] = _rec
    return _rec


def _materialize_cursor_remaining(gen, rec) -> tuple[str, str]:
    """`list(it)` where `it` has a live cursor: the UNCONSUMED tail only."""
    _res = gen._rt_call('MojoList *', 'mojo_list_new', [])
    _cur = rec['cursor']
    _n = gen._new_val('int64_t', rec['full'])
    _bc = gen._new_bb(); _bb = gen._new_bb(); _bd = gen._new_bb()
    gen._goto(_bc)
    gen._emit_label(_bc)
    gen._cond_goto(gen._cmp(_cur, '<', _n), _bb, _bd)
    gen._emit_label(_bb)
    _vct, _val = itc.read_at(gen, rec, _cur)
    if gimple_ctypes.TypeLattice.is_cstr(_vct):
        gen._rt_void('mojo_list_append_str', [_res, _val])
    elif gimple_ctypes.TypeLattice.is_double(_vct):
        gen._rt_void('mojo_list_append_double', [_res, _val])
    else:
        gen._rt_void('mojo_list_append_int', [_res, gen._to_int64(_vct, _val)])
    gen._copy(_cur, gen._inc_val(_cur))
    gen._goto(_bc)
    gen._emit_label(_bd)
    _elem_put(gen, _res, rec.get('elem') or 'int64_t')
    return 'MojoList *', _res


def _lower_next_iter_cursor(gen, node, rec, args) -> tuple[str, str]:
    """`next(it)` / `next(it, default)` on a resumable iterator local (see
    `_try_bind_iter_cursor`), and the `it.__next__()` spelling of the same
    operation — Python's `__next__` IS `next()`, so it is lowered here rather
    than by a second implementation.

    Advances the shared cursor; raises a tagged StopIteration on exhaustion
    (1-arg) or yields `default` (2-arg). Every question about the cursor — its
    element type, how to read the element at the cursor, how many are left —
    is asked of `mojo/middle/itcursor.py`, which is also what the `for` and
    `len` paths ask, so the three cannot disagree.
    """
    cur = rec['cursor']
    vct = itc.element_ctype(rec)
    result = gen._new_temp(vct)
    # Exhaustion is `cursor >= full`, NOT `cursor >= remaining`: the cursor is
    # an INDEX and the remaining count is `full - cursor`, so the second test
    # would be true only while the cursor sits below the count itself and
    # would declare a five-element iterator exhausted after two `next()`s.
    n = gen._new_val('int64_t', rec['full'])
    bb_ok = gen._new_bb(); bb_miss = gen._new_bb(); bb_merge = gen._new_bb()
    cond = gen._cmp(f"{cur}", '<', n)
    gen._cond_goto(cond, bb_ok, bb_miss)
    gen._emit_label(bb_ok)
    _rvct, ok = itc.read_at(gen, rec, cur)
    gen._safe_coerce_emit(_rvct, vct, ok, result)
    nxt = gen._inc_val(cur)
    gen._copy(f"{cur}", nxt)
    gen._goto(bb_merge)
    gen._emit_label(bb_miss)
    if len(args) == 2:
        # `default` only evaluated on the exhausted branch (real Python
        # semantics — a non-trivial default expr must not run on a hit).
        dt, dv = gen.lower_expr(args[1])
        gen._safe_coerce_emit(dt, vct, dv, result)
    else:
        gen._rt_void('mojo_exc_type_set', [f"{gen._exc_type_id('StopIteration')}"])
        gen._rt_void('mojo_raise', [])
    gen._goto(bb_merge)
    gen._emit_label(bb_merge)
    return vct, result



def _lower_next_over_comprehension(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`next(<generator expression>[, default])` — the "first element
    satisfying a predicate, else a fallback" idiom.

    The generator expression materializes to a `MojoList *` through the
    ordinary comprehension lowering (the same convention `any()`/`all()`
    already use for a generator argument — see `_lower_builtin_all_any`),
    then element 0 is taken when the list is non-empty. The 2-arg form
    yields `default` on empty; the 1-arg form raises StopIteration, exactly
    like the MojoGenerator* paths in `_lower_call`.

    Before this, a generator-expression argument matched neither of those
    `MojoGenerator *` branches and fell through to the declared-but-never-
    defined variadic `next(...)` stub, failing at LINK time with an
    undefined `_next` symbol. That stayed invisible for as long as no
    reachable code evaluated such an expression — this compiler's own
    `gen_module_impl` has one inside a `for m, oid in zip(...)` loop, which
    ran zero iterations until `zip()` itself got a for-loop lowering.

    NOTE (deliberate, matches `any`/`all`): the comprehension is fully
    materialized rather than short-circuited at the first match. Real
    Python stops early; every predicate this form is used with here is
    side-effect-free, so the only difference is wasted work on long
    sequences."""
    lt, lv = gen.lower_expr(node.args[0])
    if not gimple_ctypes.TypeLattice.is_list(lt):
        lv = gen._coerce_to_type(lt, 'MojoList *', lv)
    elem = gen._elem_of(lv) or 'int64_t'
    n_t = gen._rt_call('int64_t', 'mojo_list_len', [lv])
    zero = gen._new_val('int64_t', "(int64_t)0")
    have = gen._cmp(n_t, '>', zero)
    result = gen._new_temp(elem)
    bb_have = gen._new_bb(); bb_empty = gen._new_bb(); bb_done = gen._new_bb()
    gen._cond_goto(have, bb_have, bb_empty)

    gen._emit_label(bb_have)
    suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, lv))
    if suf == 'str':
        first = gen._rt_call('char *', 'mojo_list_get_str', [lv, zero])
        gen._safe_coerce_emit('char *', elem, first, result)
    elif gimple_ctypes.TypeLattice.is_double(suf):
        first = gen._rt_call('double', 'mojo_list_get_double', [lv, zero])
        gen._safe_coerce_emit('double', elem, first, result)
    else:
        first = gen._rt_call('int64_t', 'mojo_list_get_int', [lv, zero])
        gen._safe_coerce_emit('int64_t', elem, first, result)
    gen._goto(bb_done)

    gen._emit_label(bb_empty)
    if len(node.args) == 2:
        # `default` is only evaluated on the empty branch — real Python
        # semantics, and the same ordering the 2-arg MojoGenerator* path
        # above uses for its own exhausted branch.
        dt, dv = gen.lower_expr(node.args[1])
        gen._safe_coerce_emit(dt, elem, dv, result)
    else:
        gen._rt_void('mojo_exc_type_set', [f"{gen._exc_type_id('StopIteration')}"])
        gen._rt_void('mojo_raise', [])
        # `mojo_raise()` does not return, but the merge block below still
        # needs `result` definitely-assigned on every incoming edge for
        # GIMPLE's own SSA construction.
        gen._safe_coerce_emit('int64_t', elem, zero, result)
    gen._goto(bb_done)
    gen._emit_label(bb_done)
    return elem, result


def _lower_next_iter_container(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`next(iter(x))` / `next(iter(x), default)` where `x` is a `MojoSet *`
    or a `MojoList *` — the ordinary Python spelling of "some element of this
    container", and the one this compiler's own source uses
    (`emit_calls._lower_call`'s `next(iter(_seen))` over the set of return
    ctypes recorded for a name-keyed dispatch table).

    `iter(x)` is the identity on both of these representations — the set's own
    iterator (`mojo_set_iter_new`) and the list's index cursor are both just
    "walk the elements in order" — so the honest lowering is the FIRST element
    of `x`, with the container's own element type. A set goes through
    `mojo_set_to_list` (insertion order, the same order its `for`-loop
    lowering walks), which is also how `sorted(set)`-shaped code already reads
    one; a list is read in place.

    Exhaustion is a real tagged `StopIteration` (1-arg) or the `default`
    (2-arg), exactly as in `_lower_next_over_comprehension` and the
    `MojoGenerator *` paths, so an enclosing `except StopIteration:` catches
    it.

    Before this, this shape matched NONE of the `next(...)` forms in
    `_lower_call` and fell through to the always-declared-but-never-defined
    variadic `next(...)` extern (`module_gen.py`'s FIXME entry), which is not
    a compile error — it is an undefined `_next` symbol at LINK time,
    thousands of lines from the call that caused it. That is how
    `fire.py --dump-full` of this compiler reached `ld: undefined _next` from
    `_mojo_backend_gimple_emit_calls__lower_call`."""
    _it = node.args[0]
    _inner = _it.args[0] if getattr(_it, 'args', None) else None
    at, av = gen.lower_expr(_inner)
    # The element type of `x`, which for a DICT-ITEMS list is a pair — a
    # 2-element MojoList — and not the dict's value type. `_elem_of` reports
    # `int64_t` here because `.items()` records the dict's VALUE type on
    # `_dict_items_val_elems` (for the for-loop tuple branch's slot 1), not
    # the list's element type, so the lookup fell through to the default and
    # this read became `mojo_list_get_int` — a `char *` key read as a decimal
    # pointer, or (worse, `at` being an `int64_t`-boxed handle) a
    # `-Wint-conversion` error naming the caller's line.
    #
    # A pair also needs its two SLOT types, which is what the destructuring
    # target `k, v = next(iter(d.items()))` reads through
    # (`_tuple_elem_value`'s `_tuple_slot_types` branch): slot 0 is always
    # the string key, slot 1 the dict's recorded value type. Same two facts
    # `_gen_for_list`'s dict-items tuple branch uses, from the same table.
    _dict_items_val = None
    if av in gen._dict_items_val_elems:
        elem = 'MojoList *'
        _dict_items_val = gen._dict_items_val_elems[av] or 'int64_t'
    else:
        elem = gen._elem_of(av) or 'int64_t'
    suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, av))
    if gimple_ctypes.TypeLattice.is_set(at):
        src = gen._rt_call('MojoList *', 'mojo_set_to_list', [av])
    else:
        src = av
    result = gen._new_temp(elem)
    if _dict_items_val is not None:
        # Slot 0 is the key OBJECT, so its type is the dict's key domain — not
        # the `char *` this recorded unconditionally (`_dict_key_list_elem`).
        _dik, _ = ginf._dict_key_list_elem(gen, av)
        gen._tuple_slot_types[result] = [_dik, _dict_items_val]
    n_t = gen._rt_call('int64_t', 'mojo_list_len', [f"{src}"])
    zero = gen._new_val('int64_t', "(int64_t)0")
    have = gen._cmp(n_t, '>', zero)
    bb_have = gen._new_bb(); bb_empty = gen._new_bb(); bb_done = gen._new_bb()
    gen._cond_goto(have, bb_have, bb_empty)
    gen._emit_label(bb_have)
    if suf == 'str':
        first = gen._rt_call('char *', 'mojo_list_get_str', [f"{src}", zero])
    elif gimple_ctypes.TypeLattice.is_double(suf):
        first = gen._rt_call('double', 'mojo_list_get_double', [f"{src}", zero])
    else:
        first = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{src}", zero])
    gen._safe_coerce_emit(suf, elem, first, result)
    gen._goto(bb_done)
    gen._emit_label(bb_empty)
    if len(node.args) == 2:
        dt, dv = gen.lower_expr(node.args[1])
        gen._safe_coerce_emit(dt, elem, dv, result)
    else:
        gen._rt_void('mojo_exc_type_set', [f"{gen._exc_type_id('StopIteration')}"])
        gen._rt_void('mojo_raise', [])
        # mojo_raise() does not return, but the merge block still needs
        # `result` definitely-assigned on every incoming edge for GIMPLE's
        # own SSA construction -- same reason _lower_next_over_comprehension
        # keeps its dead store.
        gen._safe_coerce_emit('int64_t', elem, zero, result)
    gen._goto(bb_done)
    gen._emit_label(bb_done)
    return elem, result


def _struct_ptr_name(gen, ctype) -> str:
    """The struct `ctype` POINTS AT, or '' when it points at nothing this
    compile registered — the test `struct_name_of` cannot be used for.

    `_struct_name_of` is a pure spelling operation: it strips `const` and the
    pointer star, so it answers `'int64_t'` for `'int64_t'`, `'char'` for
    `'char *'`, and `''` only for the empty string. Every caller that wants to
    know "is this a STRUCT" must therefore ask the registry, and the `next()`
    struct-protocol branch did not: it used `_struct_name_of(_rit)` as a
    boolean, so a `__iter__` whose erased return type is the scalar `int64_t`
    read as "yes, a different iterator struct" and the branch then dispatched
    `__next__` on `int64_t` — a symbol nothing defines, for the one family of
    structs whose `__iter__` returns something other than a struct pointer.

    A struct name in `_TYPE_MAP` is excluded too: the scalar newtypes (`Int`,
    `UInt8`, `Bool`, …) really are `struct X` definitions in the stdlib and so
    can appear in `struct_field_types`, but this codegen erases them to raw C
    scalars on purpose, and that convention must win here or `alloc[Int64]`'s
    return would be read back as a struct pointer."""
    if not isinstance(ctype, str) or not gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return ''
    name = gimple_exprtypes._struct_name_of(ctype)
    if not name or gimple_ctypes.type_map_has(name):
        return ''
    return name if name in gen.struct_field_types else ''


def _lower_next_struct_iter(gen, node: gimple_ctypes.CallExpr, recv_t: str,
                            recv_v: str, next_fn: str) -> tuple[str, str]:
    """`next(obj)` for a user-defined iterator struct: one
    `{Struct}___next__(obj)` call.

    `__next__` carries its own exhaustion behaviour — Mojo's is
    `raises StopIteration`, and a struct that declares it that way raises
    through the callee's own setjmp machinery — so there is nothing to test
    here and no separate raise to emit: the `for`-loop protocol this mirrors
    (`emit_loops._gen_for_struct_iter`) takes exactly the same view, calling
    `__next__` unconditionally and letting `__has_next__` decide.

    `recv_t`/`recv_v` are the receiver's ALREADY-LOWERED type and value, not
    something to lower again: `_lower_call` has lowered this statement's
    argument once to decide the shape, and lowering emits statements.

    The 2-arg `next(obj, default)` form is refused, deliberately: its
    `default` exists to replace the StopIteration the call raises, and a
    raised exception cannot currently be recovered into a local value here.
    Say so rather than emit a `default` no `next()` can ever reach."""
    if len(node.args) == 2:
        raise RuntimeError(
            "`next(<struct>, default)` — the two-argument form on a "
            f"user-defined iterator struct ({next_fn}) — is not implemented "
            f"in this codegen. Its `default` would have to replace the "
            f"StopIteration the call raises, and a raised exception cannot "
            f"currently be recovered into a local value here. Use the "
            f"one-argument form inside a `with assert_raises()` / "
            f"try-except, or a `for` loop.")
    vct = gen.func_return_types.get(next_fn, 'int64_t')
    if gimple_ctypes.TypeLattice.is_void(vct):
        vct = 'int64_t'
    return vct, gen._call_expr(vct, next_fn, [(recv_t, recv_v)])


def _lower_builtin_all_any(gen, fname_raw: str, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    runtime_fn = 'mojo_list_all' if fname_raw == 'all' else 'mojo_list_any'
    stub_val   = '1'             if fname_raw == 'all' else '0'
    at, av = gen.lower_expr(node.args[0])
    _refuse_namedtuple_tuple_use(gen, at, f'calling {fname_raw} on')
    t = gen._new_temp('int')
    if gimple_ctypes.TypeLattice.is_bytes(at):
        # Checked BEFORE the pointer branch below, which `at.endswith(' *')`
        # would otherwise claim: a `bytes` value is a `MojoBytes *`, and it
        # was being handed to _materialize_as_list, which built an EMPTY
        # list for it — so `all(b'abc')` was `all([])`, i.e. True-by-
        # accident for `any` and, for `all`, whatever the materialization
        # produced. Iterating `bytes` yields its INTEGERS, so the list
        # helpers above are the wrong ones regardless; this is its own case
        # because the representation is not a MojoList.
        bf = 'mojo_bytes_all' if fname_raw == 'all' else 'mojo_bytes_any'
        gen._emit_call('int', t, bf, [('MojoBytes *', av)])
    elif (gimple_ctypes.TypeLattice.is_list(at) or gimple_ctypes.TypeLattice.is_dict(at) or gimple_ctypes.TypeLattice.is_set(at)
          or (gimple_ctypes.TypeLattice.is_int_word_or_bool(at) or gimple_ctypes.TypeLattice.is_cstr(at) or gimple_ctypes.TypeLattice.is_str(at))
          or gimple_ctypes.TypeLattice.ends_in_star(at)):
        # DESIGN.html R1/R5: dict/set materialization (all(d)/any(s) over a
        # dict's keys / a set's elements, not a reinterpret of the header —
        # see CODEGEN_all_any_dict_set_miscompile) shares
        # _materialize_as_list with enumerate()/str.join()/bytes.join()/
        # shlex.join(); a genuinely-unknown boxed handle is now also
        # runtime-guarded (mojo_is_registered_dict/_set) there instead of
        # blindly assuming list.
        #
        # An `int64_t`/`int`/`_Bool` ARGUMENT belongs here too, and used to
        # take the stub arm below: `all(5)` printed `True` and `any(7)`
        # printed `False`, both with exit 0, where CPython raises
        # `TypeError: 'int' object is not iterable`. A statically-typed
        # scalar has no container to find, but it can still BE a boxed
        # handle (`all(ident(some_list))` — an unannotated parameter), and
        # the registry probes answer that case correctly where the stub
        # answered `True` without looking at the value at all. So this arm is
        # strictly more correct on both counts, and `_materialize_as_list`'s
        # not-a-container arm is what raises (see
        # so a program's loop body is silently skipped, exit 0).
        #
        # A `char *` was excluded from this arm only because the
        # materialization could not answer it — a string IS iterable, so the
        # exclusion kept the raise off one. What it kept instead was the stub,
        # and the stub never looks at the value: `any("ab")` printed `False`
        # where CPython prints `True` (`all("")` was right by the stub's own
        # accident). Now the string becomes its characters and both answers
        # are read off the real thing.
        lv = gen._materialize_as_list(at, av)
        gen._emit_call('int', t, runtime_fn, [('MojoList *', lv)])
    else:
        build.assign(gen, f'{t}', f'{stub_val}', f'  /* {fname_raw}() stubbed */')
    # `_Bool`, the type `_quick_type` already answers for both: as `int` the
    # value printed `1`/`0` where CPython prints `True`/`False`.
    return '_Bool', gen._cmp(t, '!=', '0')


def _lower_builtin_dir(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    for a in node.args: gen.lower_expr(a)
    _dir_list = gen._rt_call('MojoList *', 'mojo_list_new', [])
    build.comment(gen, '/* dir() stubbed */')
    return 'MojoList *', _dir_list


def _callable_return_elem_type(gen, fn_expr) -> str:
    """Element type a `map`/key callable's results should be recorded as.

    `char *` only when the callee is known to produce a string. A lambda's
    results always come back through `mojo_fnptr_call_N`, which widens every
    return to int64_t, so a string-returning lambda is indistinguishable from
    an int one HERE — recording int64_t for it is not a lie that misprints
    (the repr's own discriminator recognises a boxed `char *` on sight), it
    just declines the extra precision. Guessing `char *` instead would send
    an int result through `mojo_list_append_str`."""
    if isinstance(fn_expr, gimple_ctypes.IdentExpr):
        _rt = gen.func_return_types.get(fn_expr.name, '')
        if gimple_ctypes.TypeLattice.is_cstr(_rt):
            return 'char *'
    # Ask the estimator about the CALL, with a placeholder argument, so a
    # builtin callee is answered from the same tables the rest of the
    # compiler uses — `map(str, xs)` yields strings, and without this the
    # result was recorded int64_t, so `list(map(str, [1, 2]))` printed the
    # two string ADDRESSES as decimals. Reading `func_return_types` alone
    # cannot answer it: `str` is a builtin, not a compiled function, so it
    # has no entry there. The placeholder's own type does not matter — every
    # row consulted here (the scalar ctors, the container builtins, the
    # opaque-ctor passthrough) is callee-driven, and a callee whose answer
    # DOES depend on the argument falls through to the same int64_t default.
    try:
        _probe = gimple_ctypes.CallExpr(
            func=fn_expr, args=[gimple_ctypes.IdentExpr('_fc_arg')],
            line=getattr(fn_expr, 'line', 0), col=getattr(fn_expr, 'col', 0))
        _qt = gen._quick_type(_probe)
    except Exception:
        _qt = 'int64_t'
    if gimple_ctypes.TypeLattice.is_cstr(_qt):
        return 'char *'
    return 'int64_t'


def _bind_callable_param_types(gen, fn_expr, types: list) -> dict:
    """Bind a callable EXPRESSION's own parameter NAMES to the types their
    arguments have at this synthesized call, in POSITIONAL order, and record
    the same types ON THE NODE so the lifted function it becomes is given
    them too. `types` is per parameter; a parameter past the end keeps
    `int64_t`.

    One consumer of the mechanism, two spellings of the binding: the
    single-iterable `map`/`filter` path passes one type for every parameter
    (`_bind_callable_element_param`), the multi-iterable `map(f, xs, ys)`
    passes one per iterable, because `a` and `b` really are read from
    different lists (see `_lower_builtin_map`).

    The rest of the contract is `_bind_callable_element_param`'s: the live
    `var_types` binding keeps a lambda's FORWARD DECLARATION in step with its
    definition (a container-typed param declared `int64_t f(int64_t)` in one
    place and `int64_t f(MojoList *)` in the other is a GCC "conflicting
    types"), and the node stamp (`_call_site_param_types`) carries the fact
    about THIS call to the lifted function, whose own parameter resolution is
    usage-based. Plain loops, NOT comprehensions: a comprehension whose
    target unpacks a `list[tuple[str, str]]` boxes BOTH slots to int64_t on
    the self-hosted compiled path (see `_lower_LambdaExpr`'s own `syn_params`
    loop for the same reason)."""
    saved: dict = {}
    if isinstance(fn_expr, gimple_ctypes.LambdaExpr):
        _stamp: dict = {}
        _i = 0
        for _pn, _pd in fn_expr.params:
            _t = types[_i] if _i < len(types) else 'int64_t'
            saved[_pn] = _elem_name(gen.var_types.get(_pn, None))
            _var_put(gen, _pn, _t)
            _stamp[_pn] = _t
            _i = _i + 1
        fn_expr._call_site_param_types = _stamp
    return saved


def _bind_callable_element_param(gen, fn_expr, kelem_t: str) -> dict:
    """Bind EVERY parameter of `fn_expr` to the element type `kelem_t` for
    the duration of one synthesized call, and record that type ON THE NODE so
    the lifted function it becomes can be given it too.

    Two consumers, one binding:

    * The live `var_types` binding. A lambda's FORWARD DECLARATION types
      its params from `var_types[<param name>]` while the definition takes
      the call site's argument type, so binding the element to the lambda's
      own param name keeps the two in step — otherwise a container-typed
      param declares `int64_t f(int64_t)` in one place and
      `int64_t f(MojoList *)` in the other, which GCC rejects as
      "conflicting types".
    * The node stamp (`_call_site_param_types`). The element type is a
      fact about THIS CALL, and the lifted function's own parameter
      resolution is usage-based (`_gen_lifted_closure` seeds
      `var_types[pname]` from `_infer_param_types`), so a lambda whose body
      carries no evidence of its own — `key=lambda s: k3(s)`, where `s` is
      only ever handed to a helper — came out `int64_t` however the call
      site typed it, and the call site then passed a real string pointer
      into an `int64_t` slot. `sorted(names, key=lambda s: k3(s))` over a
      module-level list of strings printed the input order, because each
      key was `mojo_str_from_int(<address>) + "!"` and every key therefore
      compared as a different decimal of a different address. See
      CODEGEN_sorted_key_of_runtime_built_strings_sorts_by_address.

    The stamp is a node attribute rather than a `gen` side table because the
    value belongs to THIS reference of the lambda, not to the lambda: the
    same lambda text is a fresh AST node at every reference site, and
    `_lower_LambdaExpr` may lift each one separately. Same convention as
    `node._callable_ret`.

    Returns the saved `var_types` entries for
    `_unbind_callable_element_param`, and `{}` for a non-lambda callee.
    """
    if not isinstance(fn_expr, gimple_ctypes.LambdaExpr):
        return {}
    _types: list = []
    for _pn, _pd in fn_expr.params:
        _types.append(kelem_t)
    return _bind_callable_param_types(gen, fn_expr, _types)


def _unbind_callable_element_param(gen, fn_expr, saved: dict) -> None:
    """Undo `_bind_callable_element_param`'s `var_types` binding. The node
    stamp is deliberately NOT undone: it describes the lambda this call site
    lowered, and the lifted function it produced has already read it."""
    for _pn, _old_t in saved.items():
        if _old_t is None:
            gen.var_types.pop(_pn, None)
        else:
            _var_put(gen, _pn, _old_t)


def _carry_elem_types(gen, src: str, dst: str) -> None:
    """Carry a list's element typing across a coercion hop.

    `_coerce_to_type` mints a fresh temp and, like every other bare cast in
    this backend, records nothing about what the value holds — so the
    `(MojoList *)x` a boxed container is recovered through arrives with no
    element type, and every later consumer reads its slots with the int
    accessor. The two tables are a property of the VALUE, so a pure re-typing
    of it must carry them (the same carry `_note_global_store_types` does
    for a store into the globals struct).
    """
    if src == dst:
        return
    if src in gen._elem_types:
        _elem_put(gen, dst, gen._elem_types[src])
    if src in gen._nested_elem_types:
        gen._nested_elem_types[dst] = gen._nested_elem_types[src]


def _is_dyn_word_operand(gen, node, val: str) -> bool:
    """Is this operand a word whose kind only the runtime knows (see
    `_dyn_word_vals` / `_dyn_word_locals`)?"""
    if gen._word_is_dyn(val):
        return True
    return (isinstance(node, gimple_ctypes.IdentExpr)
            and _as_str(node.name) in gen._dyn_word_locals)


def _resolve_container_kind(gen, at: str, av: str) -> tuple[str, str]:
    """The container KIND of `av` for the callers that dispatch on it.

    A module-level container is stored in the globals struct as a boxed
    `int64_t`, so at the read its C type is `int64_t` while its real kind is
    recorded in `_actual_types` (`_lower_IdentExpr`'s global-read arm). Every
    such dispatch is a question about the KIND — MojoSet vs MojoDict vs a list
    of strings vs a list of ints — and a bare `int64_t` answers none of them:
    `sorted(names)` over a module-level list of strings took the generic
    int64-slot sorter and ordered the strings by ADDRESS, non-deterministically
    across runs. A statically known kind is a real fact and is worth reading;
    a genuinely unknown one still goes through `_materialize_as_list`'s
    runtime registry checks, which is the right answer for a dynamic value
    (and the reason this resolves only the three CONTAINER kinds — a
    boxed `char *` or a boxed struct has no such branch to reach).

    Returns `(kind, value)`, where `value` is a fresh coercion temp when the
    kind had to be recovered (with its element typing carried across it).
    """
    if gimple_ctypes.TypeLattice.is_int_word_or_voidp(at):
        _known = gen._actual_types.get(av) or ''
        if (gimple_ctypes.TypeLattice.is_set(_known) or gimple_ctypes.TypeLattice.is_dict(_known) or gimple_ctypes.TypeLattice.is_list(_known)):
            _cast = gen._coerce_to_type(at, _known, av)
            _carry_elem_types(gen, av, _cast)
            return _known, _cast
    return at, av


def _build_per_element_list(gen, fn_expr, it_val: str, elem: str | None,
                            keep: str = 'map',
                            var_prefix: str = '_fcall_elem',
                            more: list = None):
    """New MojoList built by applying `fn_expr` to each element of `it_val`,
    selected by `keep`:

    * `'map'` — append `fn_expr(<element>)` itself (`map(f, xs)`);
    * `'truthy'` — append the INPUT element when `fn_expr(<element>)` is
      truthy (`filter(f, xs)`);
    * `'falsy'` — append the INPUT element when `fn_expr(<element>)` is
      FALSY (`itertools.filterfalse(f, xs)`).

    The shared body of `map`, `filter`, `itertools.filterfalse` and
    `sorted(xs, key=f)`'s key list.

    The runtime CANNOT do this itself: `mojo_map`/`mojo_filter` are identity
    stubs (fire_runtime.c) because a `char *` function pointer cannot call
    back into a GIMPLE-compiled body. `map(...)` therefore produced the input
    list UNCHANGED (so `list(map(f, xs))` printed the input, and
    `for v in map(f, xs):` ran over the wrong values), and `filter(...)` was
    the same. Building the list here also means the result's element type is
    known, so a leading 0 prints as `0` and not as the None sentinel.

    `elem` is the input list's element type; it decides how the loop variable
    is read (and typed), so a container element stays a `MojoList *` and a
    lambda key can index it. The predicate is applied on the call's RESULT,
    and the two filtering modes differ only in which branch of that verdict
    appends — and both append the INPUT element, never the verdict: appending
    the verdict (as `'map'` does with its result) made
    `filter(lambda v: v > 1, [1, 2, 3])` produce `[1, 1]`.

    `more` is the `(value, element type)` of every FURTHER iterable of a
    multi-iterable `map` (`map(f, xs, ys)`), in source order after `it_val`:
    the callee is called with ONE argument per iterable, bound positionally
    like Python's own `map`, and the walk stops at the SHORTEST input, which
    is `zip`'s rule. `keep` only ever reads the first iterable (filter takes
    exactly one), so it ignores `more`.
    """
    _keeps_element = keep in ('truthy', 'falsy')
    # The iterables in Python's order: the callee binds its parameters to
    # them positionally, so this order is part of the semantics.
    _iters: list = [(it_val, elem)]
    if more:
        for _m in more:
            _iters.append(_m)
    _n_iter = len(_iters)
    # Unique per call: `_declare_var` is first-decl-wins, so two `map`/`filter`
    # calls in one function would otherwise share the first one's element type
    # and emit a conflicting-types error.
    _base = f'{var_prefix}_{gen.temp_counter}'
    gen.temp_counter += 1
    # One element local and one element C type per iterable. `_first_t` is
    # also the INPUT element's type the keep-element append reads.
    _vars: list = []
    _ctypes: list = []
    _reads64: list = []
    _kinded_flags: list = []
    _first_t = 'int64_t'
    for _i in range(_n_iter):
        _iv = _as_str(_iters[_i][0])
        _ie = _iters[_i][1]
        _kt = 'int64_t'
        if gimple_ctypes.TypeLattice.is_double(_ie):
            _kt = 'double'
        elif _ie and gimple_ctypes.TypeLattice.ends_in_star(_ie):
            _kt = _ie
        # A list that describes its slots PER SLOT (a heterogeneous literal,
        # a `struct.unpack` of a mixed format, a copy of one) has no single
        # element accessor: the promoted element type says `char *` for
        # `[1, "a", None]`, and reading the int slot through it handed the
        # callee `(char *)-1` (funcs/16's `map(lambda x: str(x) + "!", ...)`
        # printed `''` for both the 1 and the None). The kinded read is the
        # one rule the `for` statement, `enumerate` and the comprehension
        # clause already share (`loops_shared.loop_elem_needs_kinded_read`);
        # the loop variable is then the kind-neutral word, which is what the
        # callee's parameter is stamped with below.
        _kinded = _gls.loop_elem_needs_kinded_read(gen, _iv, _iv)
        if _kinded:
            _kt = 'int64_t'
        if _i == 0:
            _first_t = _kt
        _vars.append(f'{_base}_{_i}')
        _ctypes.append(_kt)
        _kinded_flags.append(_kinded)
    res = gen._new_temp('MojoList *')
    gen._rt_into(res, 'mojo_list_new', [])
    # The shortest input decides the walk (zip's rule).
    klen = gen._rt_call('int64_t', 'mojo_list_len', [_as_str(_iters[0][0])])
    for _i in range(1, _n_iter):
        _nl = gen._rt_call('int64_t', 'mojo_list_len', [_as_str(_iters[_i][0])])
        _cmp = gen._cmp(_nl, '<', klen)
        klen = gen._select_val('int64_t', '_Bool', _cmp, _nl, klen)
    kidx = gen._new_val('int64_t', '(int64_t)0')
    bb_cond = gen._new_bb(); bb_body = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(kidx, klen, bb_cond, bb_body, '', bb_after, False)
    for _i in range(_n_iter):
        _iv = _as_str(_iters[_i][0])
        _kt = _ctypes[_i]
        _kv = _vars[_i]
        _read64 = gen._rt_call('int64_t', 'mojo_list_get_int', [_iv, kidx])
        _reads64.append(_read64)
        if _kinded_flags[_i]:
            # The same read the `for` statement takes (`_gen_for_list`'s tagged
            # read): a plain `mojo_list_get_boxed` leaves an int slot's ZERO
            # bare, and the one ambiguous word is then None/absent to every
            # kind test -- `filter(lambda x: isinstance(x, int), [0, 1])`
            # dropped the 0 (funcs/17). A list of CALLABLES keeps the plain
            # read for the reason `_gen_for_list` documents: its int slot is a
            # function pointer and the integer VALUE box would be called.
            if gen._container_callable_ret.get(_iv):
                _read = gen._rt_call('int64_t', 'mojo_list_get_boxed', [_iv, kidx])
            else:
                _read = gen._rt_call('int64_t', 'mojo_list_get_boxed_tagged',
                                     [_iv, kidx])
        elif gimple_ctypes.TypeLattice.is_double(_kt):
            _read = gen._rt_call('double', 'mojo_list_get_double', [_iv, kidx])
        elif gimple_ctypes.TypeLattice.is_word(_kt):
            _read = _read64
        else:
            _read = gen._coerce_to_type('int64_t', _kt, _read64)
        gen._declare_var(_kv, _kt)
        gen._copy(f"{gen._cname(_kv)}", f"{_read}")
        if _kinded_flags[_i]:
            # The element is a word whose kind only the box carries: mark it so
            # the callee's body (and this loop's own consumers) dispatch on it
            # (`mojo_str_word_fresh` for `str(x)`, `mojo_add_words` for `+`).
            gen._word_mark_boxed(_kv)
            gen._word_mark_dyn(_kv)
    _saved_param_types = _bind_callable_param_types(gen, fn_expr, _ctypes)
    try:
        _call_args: list = []
        for _i in range(_n_iter):
            _call_args.append(gimple_ctypes.IdentExpr(_vars[_i]))
        kret_t, kret_v = gen.lower_expr(gimple_ctypes.CallExpr(
            func=fn_expr, args=_call_args,
            line=getattr(fn_expr, 'line', 0), col=getattr(fn_expr, 'col', 0)))
    finally:
        _unbind_callable_element_param(gen, fn_expr, _saved_param_types)
    if _keeps_element:
        # The predicate's verdict selects the element; `'falsy'` is
        # `itertools.filterfalse`, which keeps exactly the elements whose
        # verdict is FALSE, so its yes-branch is the negated test.
        #
        # A verdict that is a WORD OF UNKNOWN KIND (`lambda x: x` — the
        # element itself, whose kind the runtime knows: "" is a string
        # pointer, 0.0 a double box, None the None box) is tested with
        # PYTHON truthiness (`mojo_truthy_word`), not `word != 0`: an empty
        # string is a live non-zero pointer, so `filter(lambda x: x, [0, 1,
        # -2, "", "x", None, False, 7])` kept the `""` (funcs/17).
        _verdict = kret_v
        if (gimple_ctypes.TypeLattice.is_word(kret_t)
                and gen._word_is_dyn(kret_v)):
            _verdict = gen._rt_call('int', 'mojo_truthy_word', [kret_v])
        bb_yes = gen._new_bb(); bb_no = gen._new_bb()
        if keep == 'falsy':
            _t = gen._cmp(f'({_verdict})', '==', '0')
        else:
            _t = gen._cmp(f'({_verdict})', '!=', '0')
        gen._cond_goto(_t, bb_yes, bb_no)
        gen._emit_label(bb_yes)
        if gimple_ctypes.TypeLattice.is_double(_first_t):
            gen._void_call('mojo_list_append_double',
                           [('MojoList *', res), ('double', gen._cname(_vars[0]))])
        elif gimple_ctypes.TypeLattice.is_word(_first_t):
            if _kinded_flags[0]:
                # The element is a tagged word: append it as the word so the
                # list records each slot's kind. `append_int` unboxed the 0's
                # integer VALUE box and the row-less result then printed that
                # slot through the None-sentinel heuristic (`[None, 1, -2,
                # False, 7]`, funcs/17).
                gen._void_call('mojo_list_append_word',
                               [('MojoList *', res),
                                ('int64_t', gen._cname(_vars[0]))])
                gen._struct_slot_kinds[res] = ginf._RuntimeKinded(['int', 'str'])
                gen._word_mark_slot_kinds(res)
            else:
                gen._void_call('mojo_list_append_int',
                               [('MojoList *', res), ('int64_t', gen._cname(_vars[0]))])
        else:
            # A container element keeps its pointer: the accessor hands back
            # an int64_t slot, which is exactly what the append takes.
            gen._void_call('mojo_list_append_int',
                           [('MojoList *', res),
                            ('int64_t', _as_str(_reads64[0]))])
        gen._emit_label(bb_no)
    elif gimple_ctypes.TypeLattice.is_cstr(kret_t):
        gen._void_call('mojo_list_append_str', [('MojoList *', res), ('char *', kret_v)])
    else:
        _kret = gen._to_int64(kret_t, kret_v)
        gen._void_call('mojo_list_append_int', [('MojoList *', res), ('int64_t', _kret)])
    # The RESULT's element type is what the append arm just stored, which is
    # the one fact the caller cannot re-derive: `map`'s callee returns through
    # a function VALUE, and `list()` copies this record onto the copy it
    # builds (`_lower_ctor_from_iterable`'s `_copy_src` hand-off), so a record
    # of `int64_t` for a string-returning callee printed `list(map(lambda s:
    # s.upper(), xs))` as the elements' ADDRESSES (funcs/16). The verdict is
    # this function's own — `kret_t` from the call it lowered — not a second
    # guess made by the caller.
    _res_elem = 'int64_t'
    if _keeps_element:
        _res_elem = _first_t
    elif gimple_ctypes.TypeLattice.is_cstr(kret_t):
        _res_elem = 'char *'
    elif gimple_ctypes.TypeLattice.is_double(kret_t):
        _res_elem = 'double'
    elif gimple_ctypes.TypeLattice.is_bool(kret_t):
        # A predicate (`map(lambda x: x == 0, ...)`) returns a Python bool:
        # the slot holds 0/1, so only the recorded kind can make the repr say
        # True/False (`mojo_repr_list_bools`, funcs/16's last line).
        _res_elem = '_Bool'
    _elem_put(gen, res, _res_elem)
    gen._loop_tail(kidx, bb_cond, '', bb_after, False)
    return res


def _lower_builtin_map(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`map(f, xs)` as a value: materialize the per-element calls here (see
    `_build_per_element_list` for why the runtime cannot). Eagerly, which is
    what every call site in this codebase consumes — the same trade
    `_lower_builtin_reversed` documents for `reversed`.

    Python's multi-iterable form (`map(f, xs, ys)`) is lowered too: the walk
    stops at the shortest input and `f` is called with one argument per
    iterable, bound positionally. Before this it fell through to
    BUILTIN_VALUE_MAP's `mojo_map`, which is an identity STUB — so
    `list(map(lambda a, b: a + b, [1, 2, 3], [10, 20, 30]))` printed the
    FIRST list, `[1, 2, 3]`, where CPython prints `[11, 22, 33]` (funcs/16).
    A silent wrong answer is worse than `_lower_builtin_map`'s old honest
    refusal, which is why the gate below now admits every arity.
    """
    if len(node.args) < 2:
        raise RuntimeError(
            f"map() with {len(node.args)} argument(s) is not supported "
            f"(map(f, xs[, ys, ...]))")
    fn_expr = node.args[0]
    _more: list = []
    _at, _av = gen.lower_expr(node.args[1])
    if not gimple_ctypes.TypeLattice.is_list(_at):
        _av = gen._materialize_as_list(_at, _av)
    for _ai in range(2, len(node.args)):
        _bt, _bv = gen.lower_expr(node.args[_ai])
        if not gimple_ctypes.TypeLattice.is_list(_bt):
            _bv = gen._materialize_as_list(_bt, _bv)
        _more.append((_bv, gen._elem_of(_bv)))
    elem = gen._elem_of(_av)
    res = _build_per_element_list(gen, fn_expr, _av, elem, var_prefix='_map_elem',
                                  more=_more)
    return 'MojoList *', res


def _lower_builtin_filter(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`filter(f, xs)` as a value: the same per-element build, keeping only
    the elements whose predicate call is truthy. The result holds the INPUT's
    elements, so its element type is the input's.
    """
    return _lower_predicate_filter(gen, node, keep='truthy', what='filter')


def _lower_itertools_filterfalse(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`itertools.filterfalse(f, xs)` as a value: `filter` with the verdict
    INVERTED, which is the whole difference between the two.

    Reaching this at all was the bug: `filterfalse` had no lowering, so its
    result was an unmodelled handle of unknown type, and the `next(...)` over
    it in `Lib/importlib/resources/_common.py:105` had no honest answer and
    the module fell back to source. Built the same way as `filter` (see
    `_build_per_element_list`'s `'falsy'`), so the result is a real
    `MojoList *` and every consumer of a filtered list keeps working.

    Deliberately NOT the same as `filter`: CPython's `filterfalse` keeps the
    elements whose predicate is FALSE, so a lowering that reused the truthy
    branch would return the complement of the answer — a plausible wrong
    value rather than a refusal, which is the worse outcome.
    """
    return _lower_predicate_filter(gen, node, keep='falsy',
                                   what='itertools.filterfalse')


def _lower_predicate_filter(gen, node: gimple_ctypes.CallExpr, keep: str,
                            what: str) -> tuple[str, str]:
    """`filter(f, xs)` / `itertools.filterfalse(f, xs)` — one body, `keep`
    selecting which predicate verdicts append the input element. The result
    holds the INPUT's elements, so its element type is the input's, which is
    what makes `next(iter(...))` and a `for` loop over it read the right
    kind."""
    if len(node.args) != 2:
        raise RuntimeError(
            f"{what}() with {len(node.args)} iterables is not supported yet "
            f"(only {what}(f, xs))")
    fn_expr = node.args[0]
    at, av = gen.lower_expr(node.args[1])
    if not gimple_ctypes.TypeLattice.is_list(at):
        av = gen._materialize_as_list(at, av)
    elem = gen._elem_of(av)
    res = _build_per_element_list(gen, fn_expr, av, elem, keep=keep,
                                  var_prefix='_filter_elem')
    if elem and not gimple_ctypes.TypeLattice.is_word(elem):
        _elem_put(gen, res, elem)
    return 'MojoList *', res


def _build_sort_keys(gen, av: str, elem: str, key_expr) -> str:
    """The key LIST for a `key=` ordering, shared by `sorted(x, key=f)`
    and `l.sort(key=f)`.

    The compiled path has no per-element callback in the runtime, so the
    keys are built HERE: `key_expr` is called once per element through the
    ordinary call path and each result appended to a fresh list, which the
    runtime then orders by (mojo_sorted_by_keys for `sorted`, mojo_list_sort
    for the method).  `av` is the list value (already a MojoList *), `elem`
    its recorded element type ('int64_t' when unknown).

    Returns the keys value, or the literal text 'NULL' when there is no
    `key=` to apply — which is how both callers spell "no keys".
    """
    if key_expr is None:
        return 'NULL'
    # Bind each element to a real local and lower a synthesized
    # `key(<element>)` CALL through the ordinary call path, rather than
    # resolving the callee to a C symbol here: a lambda lowers to a
    # function-POINTER VARIABLE (`_funcptr_main_lambda_1`), not to its
    # function's name, so calling it by name emitted "called object
    # `_t5` is not a function or function pointer". Going through the
    # call path handles a lambda, a plain function, and a bound method
    # uniformly — whatever this backend can call, it can call as a key.
    # Unique per call: `_declare_var` is first-decl-wins, so two
    # `sorted(..., key=...)` calls in one function would otherwise share
    # the first one's element type and emit a conflicting-types error.
    _kvar = f'_sorted_key_elem_{gen.temp_counter}'
    gen.temp_counter += 1
    # The element keeps its REAL type. A scalar key is read straight, but
    # a list/tuple element must be bound as `MojoList *` (the accessor
    # always hands back an int64_t slot, so it needs the same coercion
    # the `for`-loop tuple path uses) — binding it as int64_t made
    # `sorted([(2, "b"), (1, "a")], key=lambda t: t[0])` emit
    # "conflicting types" instead of sorting.
    _kelem_t = 'int64_t'
    if gimple_ctypes.TypeLattice.is_double(elem):
        _kelem_t = 'double'
    elif elem and gimple_ctypes.TypeLattice.ends_in_star(elem):
        _kelem_t = elem
    # A list that records its OWN per-slot kinds (a set materialized by
    # `mojo_set_to_list`, a heterogeneous literal) must be read BOXED: its
    # `_elem_of` is one uniform ctype — `char *` for a set holding a string
    # beside an int and a None — so the plain accessor below read the int 0
    # and the None word as a NULL `char *`, every key became "", and the
    # `key=str` order was the input order (`sorted({0, "", None},
    # key=str)`, containers/26_set_add_discard). The boxed word keeps each
    # slot's kind, and `str()` renders it by that kind (see
    # `_stringify_value`'s `_word_may_be_box` arm).
    _kinds_vals = gen._word_has_slot_kinds(av)
    if _kinds_vals:
        _kelem_t = 'int64_t'
    keys = gen._new_temp('MojoList *')
    gen._rt_into(keys, 'mojo_list_new', [])
    klen = gen._rt_call('int64_t', 'mojo_list_len', [av])
    kidx = gen._new_val('int64_t', '(int64_t)0')
    bb_cond = gen._new_bb(); bb_body = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(kidx, klen, bb_cond, bb_body, '', bb_after, False)
    _read64 = gen._rt_call('int64_t', 'mojo_list_get_boxed' if _kinds_vals
                           else 'mojo_list_get_int', [av, kidx])
    if gimple_ctypes.TypeLattice.is_double(_kelem_t):
        _read = gen._rt_call('double', 'mojo_list_get_double', [av, kidx])
    elif gimple_ctypes.TypeLattice.is_word(_kelem_t):
        _read = _read64
    else:
        _read = gen._coerce_to_type('int64_t', _kelem_t, _read64)
    gen._declare_var(_kvar, _kelem_t)
    if _kinds_vals:
        gen._word_mark_boxed(gen._cname(_kvar))
    gen._copy(f"{gen._cname(_kvar)}", f"{_read}")
    # The element is a TUPLE when the list records per-slot types for its
    # elements. Bind that record to the lambda's own parameter name for the
    # duration of the synthesized call, so `key=lambda p: p[0]` reads slot 0
    # with ITS type. Without it the subscript was an untyped int64_t address,
    # the key was appended with `mojo_list_append_int`, and a keyed sort of
    # `[("bob", 3), ...]` by `p[0]` compared the string POINTERS. The binding
    # is saved and restored around the call because `_tuple_slot_types` is
    # keyed by value name, and a parameter name is not unique across the
    # functions one compile emits.
    _elem_slots = gen._tuple_slot_types.get(av)
    if _elem_slots is None:
        # A named local bound to a list literal of same-shape tuples (see
        # resolve_shared._list_literal_tuple_slots): its slot types are the
        # static record the lambda's tuple parameter reads through.
        _elem_slots = gen._prepass_local_tuple_slots.get(av)
    _slot_param = ''
    _slot_had = False
    _slot_old = None
    if (_elem_slots is not None
            and isinstance(key_expr, gimple_ctypes.LambdaExpr)
            and len(key_expr.params) > 0):
        _slot_param = _as_str(key_expr.params[0][0])
        _slot_had = _slot_param in gen._tuple_slot_types
        _slot_old = gen._tuple_slot_types.get(_slot_param)
        gen._tuple_slot_types[_slot_param] = _elem_slots
    _saved_param_types = _bind_callable_element_param(gen, key_expr, _kelem_t)
    try:
        kret_t, kret_v = gen.lower_expr(gimple_ctypes.CallExpr(
            func=key_expr, args=[gimple_ctypes.IdentExpr(_kvar)],
            line=getattr(key_expr, 'line', 0), col=getattr(key_expr, 'col', 0)))
        # A lambda invoked through a function POINTER
        # (mojo_fnptr_call_N) always reports the generic homogenized
        # `int64_t` return type, regardless of what the lambda body
        # actually returns — even when the VALUE handed back is a
        # genuine `char *` bit pattern (an identity-shaped key,
        # `lambda s: s`, with `s` bound to `_kelem_t == 'char *'`
        # above). Without this, `kret_t == 'char *'` just below never
        # fired for a lambda key, so a STRING key was appended via
        # `mojo_list_append_int` (the pointer's raw ADDRESS, not its
        # content) and `mojo_sorted_by_keys` compared addresses:
        # `sorted(["bb", "a", "ccc"], key=lambda s: s)` silently sorted
        # by heap layout instead of lexicographically, exit 0. The
        # param bindings are still in effect here (restored in
        # `finally`, below), so `_quick_type` sees the same `char *`
        # `s` the call itself was just made with.
        if (isinstance(key_expr, gimple_ctypes.LambdaExpr) and not gimple_ctypes.TypeLattice.is_cstr(kret_t)
                and gimple_ctypes.TypeLattice.is_cstr(gen._quick_type(key_expr.body))):
            # A WORD result may be a str BOX (the lambda's `p[0]` is a boxed
            # read when the tuple records per-slot kinds), and a raw cast would
            # key the sort on the box's memory. `mojo_word_cstr_value` unboxes
            # a str box to its pointer and passes a bare pointer through.
            if gimple_ctypes.TypeLattice.is_word(kret_t):
                kret_v = gen._call_expr('char *', 'mojo_word_cstr_value',
                                        [('int64_t', kret_v)])
            else:
                kret_v = gen._coerce_to_type(kret_t, 'char *', kret_v)
            kret_t = 'char *'
    finally:
        _unbind_callable_element_param(gen, key_expr, _saved_param_types)
        if _slot_param:
            if _slot_had:
                gen._tuple_slot_types[_slot_param] = _slot_old
            else:
                gen._tuple_slot_types.pop(_slot_param, None)
    # A `char *` key is a STRING to compare (strcmp), not an address to
    # compare as an int64_t slot — `sorted(words, key=lambda w: w)` with
    # the int path ordered by address. The key's own lowered return type
    # is what decides that, and it is recorded on the keys list so the
    # in-place `l.sort(key=f)` path can hand the runtime the same answer
    # (mojo_sorted_by_keys re-derives it with the runtime's own probe).
    #
    # A DOUBLE key is its IEEE bits in an int64_t slot, so appending it as an
    # int ordered every negative key after every positive one; append it as a
    # double and record 'd' for the same reason a string key records 'p'.
    # The int fallback records nothing: an int64_t here may equally be a box
    # whose real kind only the runtime can answer, and the runtime's probe
    # (_mojo_sort_keys_kind) already answers that case.
    _key_kind = ''
    if gimple_ctypes.TypeLattice.is_cstr(kret_t):
        gen._void_call('mojo_list_append_str', [('MojoList *', keys), ('char *', kret_v)])
        _elem_put(gen, keys, 'char *')
        _key_kind = "'p'"
    elif kret_t in gimple_ctypes._FLOAT_TYPES:
        _kdbl = kret_v if gimple_ctypes.TypeLattice.is_double(kret_t) else gen._coerce_to_type(kret_t, 'double', kret_v)
        gen._void_call('mojo_list_append_double', [('MojoList *', keys), ('double', _kdbl)])
        _key_kind = "'d'"
    elif gimple_ctypes.TypeLattice.is_list(kret_t):
        # A tuple or list key: appended as the container, recorded under the nested kind so
        # the ordering is elementwise. Appended by address, its order was the allocation order.
        _kcont = gen._coerce_to_type(kret_t, 'MojoList *', kret_v)
        gen._void_call('mojo_list_append_list_key', [('MojoList *', keys), ('MojoList *', _kcont)])
        _key_kind = "'l'"
    else:
        kret = gen._to_int64(kret_t, kret_v)
        gen._void_call('mojo_list_append_int', [('MojoList *', keys), ('int64_t', kret)])
    gen._loop_tail(kidx, bb_cond, '', bb_after, False)
    if _key_kind:
        gen._emit_call('void', '', 'mojo_list_set_kinds_uniform',
                       [('MojoList *', keys), ('char', _key_kind)])
    return keys


def _lower_builtin_sorted_keyed(gen, node, arg0, key_expr, reverse: bool):
    """`sorted(x, key=f)` / `sorted(x, reverse=True)` / both.

    The compiled path has no per-element callback in the runtime, so the key
    LIST is built here: `f` is called once per element and each result
    appended, then `mojo_sorted_by_keys` orders the original list by it.

    The key callable is invoked through the ordinary call path (see below),
    so it may be a lambda, a function name, or a bound method — whatever
    this backend can already call.

    What this does NOT fix: key functions that are themselves already broken
    in the compiled path. Two measured, independent of sorted:
      * a dict-subscripted global read from inside a lifted lambda returns 0
        (`d = {...}` then `key=lambda k: d[k]`);
      * an UNANNOTATED named function taking a string element gets the
        string bits in an `int64_t` param and mismeasures it
        (`key=bylen` where `def bylen(s): return len(s)`).
    A lambda key and a builtin key both handle string elements correctly."""
    at, av = gen.lower_expr(arg0)
    _refuse_namedtuple_tuple_use(gen, at, 'sorting')
    at, av = _resolve_container_kind(gen, at, av)
    if not gimple_ctypes.TypeLattice.is_list(at):
        av = gen._materialize_as_list(at, av)
        at = 'MojoList *'
    elem = gen._elem_of(av)

    keys_val = _build_sort_keys(gen, av, elem, key_expr)
    if keys_val == 'NULL':
        # No key: keep the type-aware sort the keyless path already picks
        # (mojo_list_sorted_str for strings, mojo_sorted for ints, ...) and
        # reverse its RESULT. Sorting by the raw int64_t slots here instead
        # would order strings by address, not lexicographically.
        res = _lower_builtin_sorted(gen, node, keyed=False)
        if not reverse:
            return res
        res_t, res_v = res
        out = gen._call_expr('MojoList *', 'mojo_list_reversed', [(res_t, res_v)])
        if elem and not gimple_ctypes.TypeLattice.is_word(elem):
            _elem_put(gen, out, elem)
        return 'MojoList *', out

    res = gen._call_expr('MojoList *', 'mojo_sorted_by_keys',
                         [('MojoList *', av), ('MojoList *', keys_val),
                          ('int', '1' if reverse else '0')])
    if elem and not gimple_ctypes.TypeLattice.is_word(elem):
        _elem_put(gen, res, elem)
    # sorted() only reorders: the pair shape of a `d.items()` list and the
    # slot types of a list of tuples ride along, so `for k, v in sorted(
    # d.items(), key=...)` unpacks with the same accessors `for k, v in
    # d.items()` does.
    if av in gen._dict_items_val_elems:
        gen._dict_items_val_elems[res] = gen._dict_items_val_elems[av]
    # ...and the KEY half of the pair shape, on the same route: slot 0's
    # accessor is decided from these two sets (`_tuple_unpack_slot_elems`), so
    # a keyed sort of an int- or tuple-keyed `.items()` list must carry them or
    # the unpack reads an integer key as a `char *`.
    if av in gen._dict_items_int_keys:
        gen._dict_items_int_keys.add(res)
    if av in gen._dict_items_mixed_keys:
        gen._dict_items_mixed_keys.add(res)
    if av in gen._nested_elem_types:
        gen._nested_elem_types[res] = gen._nested_elem_types[av]
    return 'MojoList *', res


_LIST_CTYPES = ('MojoList *',)


def _lower_minmax_keyed(gen, fname_raw: str, node, arg_pairs: list) -> tuple:
    """`max(xs, key=f)` / `min(xs, key=f)`: the element whose key is extreme.

    The keys are built exactly as `sorted(xs, key=f)` builds them; `max` takes
    the first element of the keys' DESCENDING stable order and `min` of the
    ascending one, which is the first extreme element, as Python returns."""
    key_expr = None
    default_expr = None
    for _k, _v in (getattr(node, 'kwargs', []) or []):
        if _k == 'key':
            key_expr = _v
        elif _k == 'default':
            default_expr = _v
    at, av = _as_str(arg_pairs[0][0]), _as_str(arg_pairs[0][1])
    # `min(a, b, key=f)` — the MULTI-ARGUMENT form: the key is applied to
    # each ARGUMENT (not to the elements of an iterable) and the extreme
    # ARGUMENT is returned unchanged. It used to fall through to the scalar
    # ternary fold, which ignores keywords, so `min((2, 9), (2, 3), key=lambda
    # t: t[1])` answered the packed list's address (funcs/18 printed `0` for
    # CPython's `(2, 3)`). Packing the arguments into one list with their
    # per-slot kinds lets the same key/sort/select tail answer it, and the
    # kinded read keeps each argument's own type (a str argument stays a
    # string, a tuple stays a list).
    _packed_args = len(arg_pairs) > 1
    _elem = None
    if _packed_args:
        _lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
        _kbytes: list = []
        for _ap in arg_pairs:
            _kbytes.append(_append_vararg_element(
                gen, _lst, _as_str(_ap[0]), _as_str(_ap[1])))
        _pack_vararg_kinds(gen, _lst, ''.join(_kbytes))
        gen._word_mark_slot_kinds(_lst)
        av = _lst
        _elem = 'int64_t'
    else:
        at, av = _resolve_container_kind(gen, at, av)
        if at not in _LIST_CTYPES:
            av = gen._materialize_as_list(at, av)
        _elem = gen._elem_of(av)
    elem = _elem
    keys_val = _build_sort_keys(gen, av, elem, key_expr)
    if keys_val == 'NULL':
        return None
    srt = gen._call_expr('MojoList *', 'mojo_sorted_by_keys',
                         [('MojoList *', av), ('MojoList *', keys_val),
                          ('int', '1' if fname_raw == 'max' else '0')])
    zero = gen._new_val('int64_t', '(int64_t)0')
    if default_expr is not None:
        # `min(xs, key=f, default=d)` / `max(...)`: the default answers an
        # EMPTY iterable. Without this arm the keyword was dropped and the
        # element read below indexed slot 0 of an empty sorted list, answering
        # 0 (containers/29's `max([], default=...)` sibling; measured with
        # `min([], key=abs, default=5)`). Both branch values are the same
        # KINDED WORD the unkeyed arm builds — the winning element's own kind
        # from `mojo_list_get_boxed`, the default's from `box_word_value` —
        # because the winner is the argument itself in Python, not a value
        # converted to the list's element type.
        dt, dv = gen.lower_expr(default_expr)
        res = gen._new_temp('int64_t')
        n = gen._new_temp('int64_t')
        gen._rt_into(n, 'mojo_list_len', [f"{srt}"])
        empty = gen._cmp(n, '==', zero)
        bb_empty = gen._new_bb(); bb_value = gen._new_bb(); bb_after = gen._new_bb()
        gen._cond_goto(empty, bb_empty, bb_value)
        gen._emit_label(bb_empty)
        _dv, _ = ginf.box_word_value(gen, default_expr, dt, dv)
        gen._copy(res, _dv)
        gen._goto(bb_after)
        gen._emit_label(bb_value)
        _w = gen._call_expr('int64_t', 'mojo_list_get_boxed',
                            [('MojoList *', srt), ('int64_t', zero)])
        gen._copy(res, _w)
        gen._goto(bb_after)
        gen._emit_label(bb_after)
        gen._word_mark_boxed(res)
        gen._word_mark_dyn(res)
        return 'int64_t', res
    if _packed_args:
        # The winning ARGUMENT, by its own runtime kind.
        _pw = gen._call_expr('int64_t', 'mojo_list_get_boxed',
                             [('MojoList *', srt), ('int64_t', zero)])
        gen._word_mark_boxed(_pw)
        gen._word_mark_dyn(_pw)
        return 'int64_t', _pw
    if gimple_ctypes.TypeLattice.is_float(elem):
        return 'double', gen._call_expr('double', 'mojo_list_get_double',
                                        [('MojoList *', srt), ('int64_t', zero)])
    w = gen._call_expr('int64_t', 'mojo_list_get_int',
                       [('MojoList *', srt), ('int64_t', zero)])
    if gimple_ctypes.TypeLattice.is_cstr(elem):
        return 'char *', gen._cast('char *', w)
    return 'int64_t', w


def _lower_builtin_sorted(gen, node: gimple_ctypes.CallExpr,
                        keyed: bool = True) -> tuple[str, str]:
    arg0 = node.args[0]
    # `key=` / `reverse=` — real Python ordering options this lowering used
    # to drop on the floor: `sorted([1, 3, 2], key=lambda v: -v)` sorted
    # ASCENDING (silently wrong) and `reverse=True` did nothing. The C++20
    # companion path implements both, so the same source also sorted
    # differently depending on which backend handled it.
    kwargs = getattr(node, 'kwargs', []) or []
    key_expr = None
    reverse = False
    for _k, _v in kwargs:
        if _k == 'key':
            key_expr = _v
        elif _k == 'reverse':
            # `reverse=<anything truthy>`; only a literal False/0 is
            # statically decidable, and anything else is treated as True
            # (the Python truthiness rule for a flag argument).
            if isinstance(_v, gimple_ctypes.BoolLiteral) and not _v.value:
                reverse = False
            elif isinstance(_v, gimple_ctypes.IntLiteral) and _v.value == 0:
                reverse = False
            else:
                reverse = True
    # Ahead of the `.items()` fast path below, which sorts by the dict KEY and
    # nothing else: it used to run first and drop `key=`/`reverse=` on the
    # floor, so `sorted(d.items(), key=lambda kv: kv[1])` ordered by key --
    # the self-hosted compiler's own string-pool registration
    # (`module_gen`, sorted by pool NAME) came out in dict-key order and every
    # stage2 `.ci` differed from stage1's in that constructor.
    if keyed and (key_expr is not None or reverse):
        return _lower_builtin_sorted_keyed(gen, node, arg0, key_expr, reverse)
    # sorted(dict.items()) — a list of (key, value) tuples sorted by key.
    # Without this, mojo_sorted's int64-payload sort orders the tuple
    # POINTERS, a non-deterministic order that diverges from Python (this
    # drives generated struct-typedef field order via
    # `for field_name, field_type in sorted(fields.items()):`).
    if (isinstance(arg0, gimple_ctypes.CallExpr) and isinstance(arg0.func, gimple_ctypes.MemberExpr)
            and arg0.func.member == 'items' and not arg0.args):
        ov_t, ov_v = gen.lower_expr(arg0.func.obj)
        ov_c = gen._coerce_to_type(ov_t, 'MojoDict *', ov_v)
        for a in node.args[1:]: gen.lower_expr(a)
        t = gen._call_expr('MojoList *', 'mojo_dict_items_sorted', [('MojoDict *', ov_c)])
        # Mirror .items(): the sorted item-list has the same [char* key,
        # boxed value] pair shape — carry the dict's value type through.
        # Look up from the ORIGINAL lowered value first (ov_c is a fresh
        # coercion temp with no value-type entry of its own).
        _siv = gen._dict_val_types.get(ov_v) or gen._dict_val_types.get(ov_c)
        if _siv is None and isinstance(arg0.func.obj, gimple_ctypes.MemberExpr) \
                and isinstance(arg0.func.obj.obj, gimple_ctypes.IdentExpr):
            # `sorted(self.FIELD.items())` — the dict's value type for a
            # struct FIELD lives in _field_dict_val_types, not the local
            # _dict_val_types map keyed by var/temp name.
            _fsn = gimple_exprtypes._struct_name_of(
                _elem_name(gen.var_types.get(arg0.func.obj.obj.name, '')))
            if _fsn:
                _siv = gen._field_dict_val_types.get(_fsn, {}).get(arg0.func.obj.member)
        # 'mixed' is the store-side join of a dict whose values disagree: it is
        # no C type, and its items carry the boxed word (as `_dict_val_of` says).
        if _siv in ('mixed', 'mixedbox'):
            _siv = 'int64_t'
        gen._dict_items_val_elems[t] = _siv or 'int64_t'
        # ...and the KEY half, which `mojo_dict_items` now records per pair
        # (integer / None / tuple objects beside str). The pair walkers ask
        # these two sets for slot 0's accessor, so leaving them unset here
        # would type an integer or tuple key as `char *` — the SIGSEGV shape
        # the whole change exists to avoid.
        if ginf._dict_key_int(gen, ov_v) or ginf._dict_key_int(gen, ov_c):
            gen._dict_items_int_keys.add(t)
        elif ginf._dict_key_runtime_kinded(gen, ov_v) or ginf._dict_key_runtime_kinded(gen, ov_c):
            gen._dict_items_mixed_keys.add(t)
        return 'MojoList *', t

    at, av = gen.lower_expr(arg0)
    _refuse_namedtuple_tuple_use(gen, at, 'sorting')
    for a in node.args[1:]: gen.lower_expr(a)
    # A module-level container's C type is a box at the read (see
    # `_resolve_container_kind`), and every dispatch below asks about the
    # KIND.
    at, av = _resolve_container_kind(gen, at, av)
    # Dispatch on the container type so `sorted(...)` matches Python's
    # semantics instead of running mojo_sorted's generic int64 payload
    # bubble-sort over the wrong layout (a MojoSet has a completely
    # different struct layout from MojoList — mojo_sorted(set) read
    # garbage and could segfault; and sorting a list-of-strings by its
    # char* pointer values gives a non-deterministic, non-alphabetical
    # order that diverges from `python3 fire.py --dump` output).
    if gimple_ctypes.TypeLattice.is_set(at):
        t = gen._call_expr('MojoList *', 'mojo_set_sorted', [(at, av)])
        # sorted() only reorders — carry the set's element type onto the
        # result list (mirrors the MojoList branch below), or a later
        # `for x in sorted(a_set_of_str):` typed `x` int64_t and every
        # string use of it operated on the pointer bits (`for sn in
        # sorted(self._struct_allocs_needed):` -> `_alloc_<decimal>`).
        _se = gen._elem_of(av)
        if _se and not gimple_ctypes.TypeLattice.is_word(_se):
            _elem_put(gen, t, _se)
        return 'MojoList *', t
    if gimple_ctypes.TypeLattice.is_dict(at):
        t = gen._call_expr('MojoList *', 'mojo_dict_sorted_keys', [(at, av)])
        # `sorted(d)` is `sorted(d.keys())`, so it takes the same key-domain
        # element type `_lower_dict_method`'s `keys` arm records — the runtime
        # half (`mojo_dict_sorted_keys` → `mojo_list_sorted_str`) already
        # orders by the per-slot kinds row, and this is what makes the RESULT
        # readable as the objects that row describes.
        _ke, _kk = ginf._dict_key_list_elem(gen, av)
        _elem_put(gen, t, _ke)
        if _kk:
            gen._word_mark_slot_kinds(t)
        return 'MojoList *', t
    if gimple_ctypes.TypeLattice.is_bytes(at):
        # Iterating `bytes` yields its INTEGERS, so `sorted(b'cba')` is
        # `[97, 98, 99]`. Not routed through the branch below on purpose:
        # that one hands a non-MojoList to _materialize_as_list and then to
        # mojo_sorted, which walks it as a MojoList header — `sorted` of a
        # bytes object SEGFAULTED (rc -11), reading the MojoBytes struct's
        # first words as a data pointer and length.
        t = gen._call_expr('MojoList *', 'mojo_bytes_sorted_list', [(at, av)])
        _elem_put(gen, t, 'int64_t')
        return 'MojoList *', t
    if gimple_ctypes.TypeLattice.is_list(at) and gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._elem_type_of(gen, av)):
        t = gen._call_expr('MojoList *', 'mojo_list_sorted_str', [(at, av)])
    else:
        # The element contract is evidence the CONTAINER kind does not give:
        # a generator body's list parameter arrives as an int64_t box (its
        # type is fixed by the ABI), yet `_param_elem_types` has already told
        # `_elem_types` that its elements are strings. Sorting such a value
        # with the generic int64-payload sort ordered it by ADDRESS —
        # `list(p for p in sorted(xs))` printed `['b', 'a']` for
        # `xs = ["b", "a"]`. Read the element type BEFORE the materialize
        # (the fresh probe temp has none) and take the same string sorter the
        # statically typed `MojoList *` arm above takes. Only `char *` is
        # answered: the probe can equally be a list of ints or doubles, and
        # claiming a string sort for those would be a different wrong answer.
        _elem_before = gen._elem_of(av)
        if not gimple_ctypes.TypeLattice.is_list(at):
            # Any other iterable — a generator (a generator call or a
            # compiled generator expression) above all. Every runtime
            # sorter here walks a MojoList, so a MojoGenerator* argument
            # was sorted by reinterpreting a coroutine object as a list
            # header (a hard crash). Drain it through the shared
            # chokepoint first, exactly as sum()/any()/max() now do.
            av = gen._materialize_as_list(at, av)
            at = 'MojoList *'
        if gimple_ctypes.TypeLattice.is_cstr(_elem_before):
            t = gen._call_expr('MojoList *', 'mojo_list_sorted_str', [(at, av)])
            _elem_put(gen, t, 'char *')
        else:
            # Tell the runtime what the slots HOLD, exactly as the method
            # path already does (emit_methods' `l.sort()` arm). Without it
            # mojo_sorted ordered the raw int64_t payloads, so `sorted([[2],
            # [1, 2], [1]])` kept its input order (tuple/list POINTERS) and
            # `sorted([-1.5, 2.5, 0.5])` ordered the IEEE bits. 0 stays "I
            # do not know" and the runtime falls back to its own kinds table
            # and discriminator.
            _ek = _elem_before
            if not _ek or gimple_ctypes.TypeLattice.is_word(_ek):
                _ek = gen._elem_of(av)
            _ekind = '0'
            if not gimple_ctypes.TypeLattice.is_word(_ek) or gen._elem_types.get(av):
                _eb = gimple_ctypes.TypeLattice.slot_kind_byte(gimple_ctypes._elem_type_of(gen, av))
                _ekind = gimple_ctypes.TypeLattice.slot_kind_const(_eb)
            t = gen._call_expr('MojoList *', 'mojo_sorted_kind',
                               [(at, av), ('int', _ekind)])
    # sorted() only reorders — the result keeps the input's element /
    # nested-element (tuple-pair) types, so a later `for x, y in
    # sorted(lst):` tuple-target loop reads slots with the right accessor.
    if gimple_ctypes.TypeLattice.is_list(at) and av in gen._nested_elem_types:
        gen._nested_elem_types[t] = gen._nested_elem_types[av]
    if gimple_ctypes.TypeLattice.is_list(at) and av in gen._elem_types:
        _elem_put(gen, t, gen._elem_types[av])
    return 'MojoList *', t


def _zip_elem_kind(gen, arg_node, arg_val: str):
    """The one-byte slot kind a zip input yields, or None when unknown.

    From the list's statically recorded element type (`_elem_types`), which
    covers a list literal and a comprehension; a runtime row would be exact
    too, but the per-slot kind the pair needs at index i is per ELEMENT, and a
    uniform static element type is the shape every zip input in practice has.
    None (unknown) keeps `mojo_zip`'s kind-less behaviour."""
    _et = gen._elem_types.get(_as_str(arg_val))
    if not _et:
        return None
    # A list that carries its OWN per-slot kinds row (`[None, False]`, a mixed
    # literal) says more than its promoted element type: the row is per SLOT,
    # and the kind-less `mojo_zip` reads it for each element. Answering the
    # promoted 'i' here forced both pair slots to int and `zip("ab", [None,
    # False])` printed `[('a', 0), ('b', 0)]` (funcs/37).
    if gen._word_has_slot_kinds(_as_str(arg_val)):
        return None
    _b = gimple_ctypes.TypeLattice.slot_kind_byte(_as_str(_et))
    return _b if _b in ('i', 'd', 'p', 's', 'b', 'l') else None


def _lower_builtin_zip_n(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """zip(a, b, ...) as a value — chain as mojo_zip(mojo_zip(a, b), c, ...).
    Every argument is materialized to a MojoList first (see the loop body),
    so a generator or any other non-list iterable zips correctly."""
    arg_pairs = []
    for a in node.args:
        at, av = gen.lower_expr(a)
        _refuse_namedtuple_tuple_use(gen, at, 'zipping')
        if not gimple_ctypes.TypeLattice.is_list(at):
            # mojo_zip walks MojoList*; a generator argument (or any other
            # non-list iterable) was reinterpreted as a list header and
            # crashed. Materialize first — same chokepoint as above.
            av = gen._materialize_as_list(at, av)
            at = 'MojoList *'
        arg_pairs.append((at, av))
    # A ONE-input zip (`zip(names)`) yields one-slot tuples; the two-input
    # chain below passed a 0 second operand and produced an empty list.
    if len(node.args) == 1:
        _k1 = _zip_elem_kind(gen, node.args[0], arg_pairs[0][1])
        return 'void *', gen._call_expr('void *', 'mojo_zip1_kinds', [
            arg_pairs[0], ('char', "'" + (_k1 or 'i') + "'")])
    # A TWO-input zip whose element kinds are statically known builds each
    # pair under its own per-slot kinds, so an integer 0 slot renders `0`
    # rather than the generic walker's None (`containers/31_zip_range_negstep`).
    # An unknown kind keeps `mojo_zip` (today's generic behaviour).
    if len(node.args) == 2:
        _ka = _zip_elem_kind(gen, node.args[0], arg_pairs[0][1])
        _kb = _zip_elem_kind(gen, node.args[1], arg_pairs[1][1])
        if _ka is not None and _kb is not None:
            acc_v = gen._call_expr('void *', 'mojo_zip2_kinds', [
                arg_pairs[0], arg_pairs[1],
                ('char', "'" + (_ka or 'i') + "'"),
                ('char', "'" + (_kb or 'i') + "'")])
            return 'void *', acc_v
    # Fold left: mojo_zip(mojo_zip(a,b), c)
    acc_v = gen._call_expr('void *', 'mojo_zip', [arg_pairs[0], arg_pairs[1]])
    for ap in arg_pairs[2:]:
        acc_v = gen._call_expr('void *', 'mojo_zip', [('void *', acc_v), ap])
    # Deliberately the SAME `void *` result type the BUILTIN_VALUE_MAP path
    # returned, with no nested-element typing attached. Typing it as a
    # MojoList* of 2-slot pairs looks like an improvement (`len(z)`/`print(z)`
    # would work) but it breaks a real self-host shape: a comprehension with
    # a NESTED tuple target over `zip`, e.g. funcs_shared.py's own
    #   [ct + ' ' + pn.lstrip('*') for ct, (pn, pt) in zip(pts, fn.params)]
    # whose 3-slot target read a 2-slot pair spec and indexed a list where a
    # string was expected ("cannot use 'list' as a dict key" inside
    # TypeLattice.list_suffix, which then failed the whole self-host
    # compile). The for-loop zip form (`for x, y in zip(...)`) has its own
    # dedicated lowering with correct pair typing and is unaffected.
    return 'void *', acc_v


def _lower_builtin_reversed(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """reversed(x) — a reverse iterator over a sequence.

    Modeled as an eagerly reversed COPY (semantically identical for the
    single forward consumption every real call site does: `for x in
    reversed(seq)` / `list(reversed(seq))`). Before this, `reversed(...)`
    had no lowering at all and fell through to the generic dynamic-dispatch
    stub, producing a `void *` value — and `for x in reversed(...)` over
    that `void *` was SILENTLY DROPPED by _gen_stmt_ForStmt (real
    miscompile: zipfile/__init__.py:1612's central-directory concordance
    loop `for zinfo in reversed(sorted(self.filelist, key=...))` ran zero
    times). A list/str/bytes arg is reversed properly; anything else is an
    honest refusal, not a silent drop.
    """
    at, av = gen.lower_expr(node.args[0])
    _refuse_namedtuple_tuple_use(gen, at, 'reversing')
    if gimple_ctypes.TypeLattice.is_list(at):
        cp = gen._call_expr('MojoList *', 'mojo_list_copy', [('MojoList *', av)])
        gen._emit_call('void', '', 'mojo_list_reverse', [('MojoList *', cp)])
        # reversed() only reorders — carry element / nested-element types
        # through so a later `for x in ...` / `for a, b in ...` binds slots
        # with the right accessor (mirrors _lower_builtin_sorted).
        if av in gen._elem_types:
            _elem_put(gen, cp, gen._elem_types[av])
        if av in gen._nested_elem_types:
            gen._nested_elem_types[cp] = gen._nested_elem_types[av]
        return 'MojoList *', cp
    if (gimple_ctypes.TypeLattice.is_str(at) or gimple_ctypes.TypeLattice.is_cstr(at)):
        sv = av if gimple_ctypes.TypeLattice.is_cstr(at) else gen._stringify_value(at, av)
        return 'char *', gen._call_expr('char *', 'mojo_cstr_reverse', [('char *', sv)])
    if gimple_ctypes.TypeLattice.is_bytes(at):
        return 'MojoBytes *', gen._call_expr(
            'MojoBytes *', 'mojo_bytes_reverse', [('MojoBytes *', av)])
    if gimple_ctypes.TypeLattice.is_dict(at):
        # `reversed(dict)` iterates keys in reverse-insertion order; the
        # generic dict iteration path already walks keys, and for the
        # common `for k in reversed(d):` consumption order rarely matters
        # to correctness of a compile check. Reverse a key list copy.
        _keys = gen._call_expr('MojoList *', 'mojo_dict_keys', [('MojoDict *', av)])
        gen._emit_call('void', '', 'mojo_list_reverse', [('MojoList *', _keys)])
        _elem_put(gen, _keys, 'char *')
        return 'MojoList *', _keys
    if gimple_ctypes.TypeLattice.is_int_word_or_voidp(at):
        # A BOXED handle: an unannotated parameter, a comprehension result,
        # or anything else this codegen erased to an untyped int64_t. The
        # value is a real container at run time — it is the STATIC type that
        # was lost — and this backend already has the one chokepoint that
        # recovers it, `_materialize_as_list` (DESIGN.html R1), which
        # consults the runtime container registries rather than assuming
        # (DESIGN.html R5).
        #
        # The unrecognized-type fallthrough below used to handle this shape
        # by returning the value UNCHANGED, and that is a silent WRONG
        # ANSWER, not a neutral pass-through: the consuming `for` loop takes
        # its own generic path and iterates the container in FORWARD order,
        # so `for x in reversed(seq)` computed the right elements in the
        # wrong order and nothing said so. Materialize, then reverse the
        # copy for real.
        try:
            _lp = gen._materialize_as_list(at, av)
        except Exception as e:
            gimple_ctypes._debug_note(
                'reversed() could not materialize its argument as a list', e)
            return at, av
        cp = gen._call_expr('MojoList *', 'mojo_list_copy', [('MojoList *', _lp)])
        gen._emit_call('void', '', 'mojo_list_reverse', [('MojoList *', cp)])
        _e = gen._elem_of(_lp)
        if _e:
            _elem_put(gen, cp, _e)
        _n = gen._nested_elem_types.get(_lp)
        if _n:
            gen._nested_elem_types[cp] = _n
        return 'MojoList *', cp
    # An unrecognized argument type (a Mojo container struct with its own
    # `__reversed__`, a struct pointer, …). A real general fix is
    # `__reversed__` dispatch + the struct iterator protocol (see
    # CODEGEN_generator_function_Lib_collections___init__'s
    # `reversed()` discussion). Until then, fall through to the generic
    # dynamic-dispatch value the pre-`reversed()`-lowering code produced —
    # the consuming `for` loop then takes its own generic path. NOT a
    # `raise`: that turned five previously-compiling stdlib files (which
    # used `reversed()` on these shapes) into hard failures.
    gimple_ctypes._debug_note('reversed() on unrecognized type — generic fallthrough', at)
    return at, av


def _lower_builtin_import(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    for a in node.args: gen.lower_expr(a)
    return 'int', gen._new_val('int', '0  /* __import__ stubbed */')


def _lower_builtin_enumerate_value(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`enumerate(x)` (and `list(enumerate(x))`) — a real list of
    (index, value) PAIR lists, the shape `mojo_zip` produces.

    The runtime's `mojo_enumerate` is an identity passthrough
    (`return iterable`), so a value-position `enumerate(...)` used to hand
    the caller its own argument back: `list(enumerate([7, 8]))` returned
    `[7, 8]` — the values with no indices at all — and over a GENERATOR,
    whose "unchanged" value is a coroutine handle, the consuming `list()`
    found nothing iterable in it and produced an EMPTY list, silently.

    Routed through a comprehension instead (which is what `list(x)` does),
    which cannot work here: that path synthesizes a SINGLE-slot target, so
    the enumerate loop bound the INDEX to it and dropped the value —
    `list(enumerate([7, 8]))` came out as `[0, 1]`. Built directly instead.

    `for i, v in enumerate(x)` is unaffected: it has its own lowering in
    emit_loops, with correct index/element typing."""
    if not node.args:
        raise RuntimeError("enumerate() requires an argument")
    at, av = gen.lower_expr(node.args[0])
    _refuse_namedtuple_tuple_use(gen, at, 'enumerating')
    # Start value: enumerate(x, start) counts from there.
    start = '0'
    if len(node.args) > 1:
        st, sv = gen.lower_expr(node.args[1])
        start = gen._to_int64(st, sv)
    elif getattr(node, 'kwargs', None):
        # enumerate(x, start=...) — the keyword form real callers use.
        for k, v in node.kwargs:
            if k == 'start':
                st, sv = gen.lower_expr(v)
                start = gen._to_int64(st, sv)
    av = gen._materialize_as_list(at, av)
    elem = gen._elem_of(av)
    # When the list's slots are described per slot at RUNTIME (a mixed
    # literal, a value whose element type nothing recorded), the pair's second
    # slot is the value's KINDED WORD, appended with `mojo_list_append_word` so
    # the pair's own kinds row records what it holds. Reading with the int
    # accessor recorded the list-wide element type on the pair instead, so
    # `list(enumerate(["", 0, None]))` printed `[(0, ''), (1, ''), (2, '')]`
    # — the None and the int 0 both read back through the string accessor
    # (containers/30). Same rule as the `for`-statement enumerate; see
    # `loop_elem_needs_kinded_read`.
    _kinded_elem = ginf.loop_elem_needs_kinded_read(gen, at, av)
    if _kinded_elem:
        elem = 'int64_t'
    res = gen._new_temp('MojoList *')
    gen._rt_into(res, 'mojo_list_new', [])
    len64 = gen._rt_call('int64_t', 'mojo_list_len', [av])
    # POSITION counter, kept separate from the index actually stored in each
    # pair: `enumerate(x, start)` starts counting at `start`, so the loop
    # bound has to be the position (0..len) or the first `start` iterations
    # are skipped.
    pos = gen._new_val('int64_t', '(int64_t)0')
    idx = gen._new_val('int64_t', start)
    bb_cond = gen._new_bb(); bb_body = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    cond = gen._cmp(pos, '<', len64)
    gen._cond_goto(cond, bb_body, bb_after)
    gen._emit_label(bb_body)
    pair = gen._new_temp('MojoList *')
    gen._rt_into(pair, 'mojo_list_new', [])
    gen._void_call('mojo_list_append_int', [('MojoList *', pair), ('int64_t', idx)])
    if _kinded_elem:
        # The value's own kind (a str/int/None/double slot of a mixed list)
        # travels into the pair's kinds row, so every later read of the pair
        # asks the runtime rather than the list-wide type. One read, not a
        # get_int beside it: that accessor is the WRONG read for these slots.
        boxed = gen._rt_call('int64_t', 'mojo_list_get_boxed', [av, pos])
        gen._void_call('mojo_list_append_word', [('MojoList *', pair), ('int64_t', boxed)])
    else:
        raw = gen._rt_call('int64_t', 'mojo_list_get_int', [av, pos])
        # `mojo_list_get_int` already hands back the element's stored word
        # (a list boxes container pointers as int64), so the old double cast
        # was value-identical to a copy — but it is a NESTED cast, and gcc
        # -fgimple rejects nested casts in a conversion statement inside
        # `__GIMPLE`-tagged functions (`expected expression before '(' token`
        # at the inner cast; the tag rule is `'' if gen._func_used_setjmp
        # else '__GIMPLE '`, so every no-setjmp method is affected). Measured
        # 2026-10-25: Lib/mailbox.py:942/986/1432/1433 — four
        # `_generate_toc`-family methods of the `dict(enumerate(zip(...)))`
        # row — fail on exactly this line; the identity copy emits the same
        # bits and parses as gimple.
        boxed = gen._new_val('int64_t', raw)
        gen._void_call('mojo_list_append_int', [('MojoList *', pair), ('int64_t', boxed)])
    gen._void_call('mojo_mark_as_tuple', [('MojoList *', pair)])
    # The pair's SECOND slot holds the element, so record its type or a
    # consumer reads a string back as a raw integer.
    if elem and not gimple_ctypes.TypeLattice.is_word(elem):
        _elem_put(gen, pair, elem)
    # The pair pointer rides out as a word; the cast is HOISTED into a
    # pre-declared temp: gcc -fgimple rejects a cast sitting inside a
    # call's argument list in `__GIMPLE`-tagged functions (single or
    # nested — the argument-position twin of the nested-cast rejection
    # above, same measured mailbox 942/986/1432/1433 hit). A single cast
    # in a conversion statement parses, and appends the same word.
    pword = gen._cast('int64_t', pair)
    gen._void_call('mojo_list_append_int', [('MojoList *', res), ('int64_t', pword)])
    # The increment is computed INSIDE the loop body on purpose: hoisting it
    # (what `gen._new_val` does at the point of writing) evaluates
    # `pos + 1` once before the loop, so `pos = <that pre-loop value>`
    # re-assigns the same number every iteration and the loop never
    # terminates.
    one = gen._new_val('int64_t', '(int64_t)1')
    npos = gen._binop('int64_t', pos, '+', one)
    gen._copy(pos, npos)
    if start == '0':
        gen._copy(idx, pos)
    else:
        nidx = gen._binop('int64_t', pos, '+', start)
        gen._copy(idx, nidx)
    gen._goto(bb_cond)
    gen._emit_label(bb_after)
    gen._nested_elem_types[res] = ['int64_t', elem or 'int64_t']
    # Also record the plain element type: the assignment sites propagate
    # `_elem_types`/`_nested_elem_types` from a value to the variable it is
    # bound to under an `_elem_types` guard, so without this entry a
    # `z = enumerate(x); print(z)` lost the pair typing and fell back to
    # the generic repr (which printed the first index as `None`).
    _elem_put(gen, res, 'MojoList *')
    return 'MojoList *', res


# The iterable C types `_lower_comprehension` has a real arm for: a `range`
# is a NODE shape (`is_range`), not a type, so it is not in here. Anything
# outside this set reaching that function's dispatch produced an empty
# comprehension with a `/* TODO: comprehension over <type> */` marker and no
# diagnostic, which is why the callers that can see an ambiguous handle have to
# resolve it themselves rather than hand it over. Named here, beside the one
# caller that needs it, so it cannot drift from `_lower_comprehension`'s own
# dispatch chain — check them against each other if either changes.
_COMPREHENSION_ITER_TYPES = (
    'MojoList *', 'MojoStr *', 'char *', 'MojoDict *', 'MojoSet *',
    'MojoGenerator *', 'MojoBytes *',
)


def _lower_bare_list_ctor(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`List(...)` with NO bracket argument: an inferred-element container.

    `List[T](...)` takes the generic-constructor arm; the bare spelling used
    to reach `_lower_opaque_ctor`'s uppercase rule, which returns an
    `int64_t`. So `var a = List([1, 2])` declared `a` as an integer and
    `a * 3` became integer multiplication — the compiled program SEGFAULTS
    where the interpreter answers 3 (bug:gate-stdlib-syntax class 2, and the
    reason an elaborated `buckets = List([0]) * n` could not compile).

    The element type is whatever the argument supplies, so a single
    positional iterable is `list(...)`'s own lowering
    (`_lower_ctor_from_iterable`), not a second iteration scheme;
    `List(1, 2, 3)` is the variadic form, a list display. `List(length=, fill=)` has no iterable
    argument; it is a synthetic `[fill for _ in range(length)]`, which
    reuses the comprehension loop and therefore also handles a length that
    is only known at run time (the fill is lowered ONCE, outside the loop,
    because Mojo evaluates it once and copies it).
    """
    _length = None
    _fill = None
    for _kw in node.kwargs:
        try:
            _kn, _kv = _kw
        except Exception:
            continue
        _kname = _as_str(_kn)
        if _kname == 'length':
            _length = _kv
        elif _kname == 'fill':
            _fill = _kv
    if _length is not None and _fill is not None:
        _ft, _fv = gen.lower_expr(_fill)
        _ft = gen._get_actual_type(_ft, _fv) or _ft
        if gimple_ctypes.TypeLattice.is_c_float(_ft):
            _ft = 'double'
        # A named temp, not `_ensure_local`: a literal fill has no name of
        # its own, and the comprehension's element is an IdentExpr.
        _fill_local = gen._new_val(_ft, _fv)
        _range = gimple_ctypes.CallExpr(
            func=gimple_ctypes.IdentExpr('range', node.line, node.col),
            args=[_length], line=node.line, col=node.col)
        gen.temp_counter += 1
        _gen0 = gimple_ctypes.Generator(
            target=f'_List_fill_elem{gen.temp_counter}', iterable=_range,
            conditions=[], line=node.line, col=node.col)
        _compr = gimple_ctypes.Comprehension(
            kind='list',
            element=gimple_ctypes.IdentExpr(_fill_local, node.line, node.col),
            generators=[_gen0], line=node.line, col=node.col)
        _rt, _rv = gen._lower_comprehension(_compr)
        # Any other keyword (`capacity=`, a misspelt one) is still an
        # expression the source evaluated: lower it for its side effects.
        for _kw in node.kwargs:
            try:
                _kn, _kv = _kw
            except Exception:
                continue
            if _as_str(_kn) not in ('length', 'fill'):
                gen.lower_expr(_kv)
        return 'MojoList *', _rv
    if len(node.args) > 1:
        # Mojo's variadic element form: `List(1, 2, 3)`. It is a list
        # DISPLAY in all but spelling, so lower it as one rather than
        # evaluating (and dropping) all but the first argument.
        _lit = gimple_ctypes.ListExpr(elements=list(node.args))
        _lt, _lv = gen._lower_list_literal(_lit)
        return 'MojoList *', _lv
    if not node.args:
        # The length/fill pair is the only keyword pair that builds
        # elements; everything else (`capacity=`, and a `length=` with no
        # `fill=` this model cannot fill) is evaluated for its side effects
        # and leaves this an empty list, which is still a `MojoList *`.
        for _kw in node.kwargs:
            try:
                _kn, _kv = _kw
            except Exception:
                continue
            gen.lower_expr(_kv)
        _t = gen._rt_call('MojoList *', 'mojo_list_new', [])
        if hasattr(gen, '_note_fresh_result'):
            gen._note_fresh_result(_t)
        return 'MojoList *', _t
    return _lower_ctor_from_iterable(gen, 'list', node)


def _lower_ctor_from_iterable(gen, kind: str, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Shared `set(iterable)` / `list(iterable)` lowering: build a
    synthetic `{x for x in <arg>}` / `[x for x in <arg>]` Comprehension
    node and hand it to `_lower_comprehension`, so `set(...)`/`list(...)`
    get the exact same generic-iterable handling (range/MojoList*/
    MojoStr*/MojoDict*(keys)/MojoSet*, plus the int64_t-boxed-pointer
    resolution `_lower_comprehension` already does) as real
    comprehensions and `for x in <iterable>:` loops, instead of a third,
    narrower iteration scheme. See CODEGEN_set_list_ctor_ignores_iterable_arg.

    NB: first param is named `gen` (not `_g`) so the self-hosted backend
    types it `GimpleGen *` — an unrecognized name is typed `int64_t`, and
    then `gen._lower_comprehension(...)` stubs to a no-op that returned the
    instance pointer itself (a segfault at the `list(x)` call site).
    """
    if not node.args:
        new_fn = 'mojo_set_new' if kind == 'set' else 'mojo_list_new'
        res_type = 'MojoSet *' if kind == 'set' else 'MojoList *'
        return res_type, gen._rt_call(res_type, f"{new_fn}", [])
    # `set(<a set>)` / `frozenset(<a set>)` copies SLOTS, exactly as
    # `dict(<a dict>)` already lowers to mojo_dict_copy above, instead of
    # going round the generic comprehension. That is not just an
    # optimization: a MojoSet keeps `val_i` and `val_s` in separate fields
    # (MojoList/MojoDict store one word that both views share), so the
    # comprehension's int-view read + int-view add DOWNGRADES every str
    # slot to an int slot holding the char* — after which `x in <copy>`,
    # which emits mojo_set_contains_str, misses every element.
    # Real repro: gimple_ctypes' own `_C_RESERVED_FUNCS = frozenset({...})`
    # came out all-int-slots, so `name in _C_RESERVED_FUNCS` was False for
    # every libc name and the compiler emitted a weak `int64_t abs ()`
    # stub that collides with <stdlib.h>'s — one error cascading into 849
    # more in fire_compiler.py's own translation unit. mojo_set_copy
    # dispatches per slot on its tag, so both kinds survive.
    _arg0 = node.args[0]
    # `list(reversed(<bytes>))` — the general comprehension route below
    # cannot iterate a `reversed(...)` call (it builds a Generator over the
    # CallExpr, whose iteration path does not know the reversed shim), so it
    # produced an EMPTY list: `list(reversed(b'abc'))` was `[]` where CPython
    # says `[99, 98, 97]`. `reversed(b)` and `bytes(reversed(b))` and a
    # `for x in reversed(b)` loop were all already correct — only the
    # materialization through `list()` was wrong, which is why this is
    # narrow. The elements are the bytes' INTEGERS, as iteration yields.
    if (kind == 'list' and isinstance(_arg0, gimple_ctypes.CallExpr)
            and isinstance(_arg0.func, gimple_ctypes.IdentExpr)
            and _arg0.func.name == 'reversed'
            and len(_arg0.args) == 1
            and not gen._locally_binds_name('reversed')):
        _rit, _riv = gen.lower_expr(_arg0.args[0])
        if gimple_ctypes.TypeLattice.is_bytes(_rit):
            return 'MojoList *', gen._call_expr(
                'MojoList *', 'mojo_bytes_reversed_list', [('MojoBytes *', _riv)])
    if kind == 'set':
        _st, _av = gen.lower_expr(_arg0)
        _at = gen._get_actual_type(_st, _av) or _st
        if gimple_ctypes.TypeLattice.is_set(_at):
            if gimple_ctypes.TypeLattice.is_int_word(_st):
                # A module-GLOBAL set reads back BOXED: the C storage is an
                # int64_t word carrying the pointer, the real kind recoverable
                # only via _actual_types (see _lower_IdentExpr's read side).
                # Handing the raw word to mojo_set_copy was the measured
                # failure — `s2 = frozenset(s)` with a top-level `s` died
                # "mojo_set_copy ... makes pointer from integer" (2026-10-24)
                # — so route the word through the coercion chokepoint first,
                # the identical arm _lower_builtin_len uses for its boxed
                # globals (a hand-written (MojoSet *) would also trip the R3
                # container-cast guard, test_no_new_container_casts).
                _av = gen._coerce_to_type(_st, 'MojoSet *', _av)
            t = gen._new_temp('MojoSet *')
            gen._emit_call('MojoSet *', t, 'mojo_set_copy', [('MojoSet *', _av)])
            return 'MojoSet *', t
        if gimple_ctypes.TypeLattice.ends_in_star(_st):
            # A REAL pointer value (a local, a literal, a call with a known
            # pointer return — `range` materializes to a list, `dict`/`str`
            # results are their own pointers): hand the ALREADY-lowered value
            # on as a plain name rather than re-lowering `node.args[0]` (which
            # would emit its side effects twice). A name registered in
            # `var_types` lowers straight back to itself with this ctype, so
            # the comprehension's cast block neither needs nor fires.
            _var_put(gen, _av, _st)
            _arg0 = gimple_ctypes.IdentExpr(_av, node.line, node.col)
        elif (_at in _COMPREHENSION_ITER_TYPES
              and not isinstance(_arg0, gimple_ctypes.CallExpr)):
            # A BOXED word (static int64_t, real type a known iterable): this
            # is exactly how a module-GLOBAL list/dict reads back. Stay with
            # the ORIGINAL expression — _lower_comprehension re-lowers it into
            # a fresh temp and inserts the int64_t -> pointer cast in its own
            # _get_actual_type block (see the comment there: "it_val's
            # C-declared storage is still int64_t ... cast it"), the identical
            # arm the list arm leaves this case to. Substituting the raw
            # boxed temp here while var_types claimed the pointer type over
            # int64_t storage was the pre-fix bug: the comprehension's cast
            # block never fired (recorded type == actual type) and the walk
            # passed the word raw — `iskeyword =
            # frozenset(kwlist).__contains__` at Lib/keyword.py:63 died
            # "mojo_list_len ... makes pointer from integer" (2026-10-24: the
            # new first gcc error on rows 6/22/24/25), and `set(<global dict>)`
            # died the same class at mojo_dict_iter_new.
            pass
        else:
            # An OPAQUE handle — neither a pointer nor a kind the
            # comprehension can walk. Materialize a walkable list exactly as
            # the list arm does (a dict materializes its KEYS, which is what
            # Python yields for set(<dict>); an unregistered handle goes
            # through the R5 runtime kind registries).
            _ml = gen._materialize_as_list(_at, _av)
            _var_put(gen, _ml, 'MojoList *')
            _arg0 = gimple_ctypes.IdentExpr(_ml, node.line, node.col)
    # `list` and `tuple` both walk their argument through the comprehension
    # below, which dispatches on the argument's STATIC type and has no arm for
    # a value of unknowable kind — it emits `/* TODO: comprehension over
    # int64_t */` and produces an EMPTY list. That is how
    # `self.func_param_types[_mangled] = list(_pcs)` silently became `[]` for
    # every `GimpleGen_*` signature in the SELF-HOSTED compiler (the frozen
    # signature table's element type is erased there, so `_pcs` arrives as a
    # bare handle), and how `list(_dflts)` walked a list of `(name, default)`
    # pairs as though it were a dict.
    #
    # So resolve the argument ONCE, here — one lowering, no duplicated side
    # effects — and if its kind is not statically knowable, hand it to the
    # `_materialize_as_list` chokepoint DESIGN.html R1/R5 exists for. That
    # helper already answers "give me a list I can walk" for an ambiguous
    # handle by consulting the runtime registries (`mojo_is_registered_dict`
    # /`_set`) instead of guessing, and it is what keeps `list(x)` agreeing
    # with `all(x)`, `enumerate(x)` and `','.join(x)` about what an ambiguous
    # handle is. Reusing it is the point: a second spelling of that dispatch
    # here is exactly the kind of drift the R1 consolidation removed.
    #
    # `_copy_src` is the per-slot kinds hand-off: `list(<a list>)` is a
    # slot-for-slot copy, so the result must describe its slots exactly as the
    # source does — for a list carrying its own per-slot kinds (a
    # `struct.unpack` of a mixed format, a heterogeneous literal) that
    # description is the only thing standing between a copy and raw IEEE-754
    # bit patterns. The comprehension emits the copy as an explicit append
    # loop, which loses the kinds by itself. Looked up at RUNTIME rather than
    # from the codegen's own table on purpose: the source is reached through a
    # value the codegen may have no kinds for (a copy of a copy, a list
    # returned from a function) while the runtime does. Only for `list` — a
    # `set` re-reads its elements through the set's own per-slot accessors and
    # genuinely produces a different container.
    # '' = no source (a value temp is never empty), NOT `None`: an optional str held as
    # an unknown word on the self-hosted path made the `in gen._elem_types` tests below
    # hash the word, never find the source, and the copy lost its element type
    # (`a == list((1, 2, 3))` compared with the 'unknown elements' code).
    _copy_src: str = ''
    if kind == 'list' or kind == 'tuple':
        _ct, _cv = gen.lower_expr(_arg0)
        if gimple_ctypes.TypeLattice.is_list(_ct):
            # Hand the ALREADY-lowered value on as a plain name rather than
            # re-lowering `node.args[0]` (which would emit its side effects
            # twice); a name registered in `var_types` lowers straight back to
            # itself with this ctype.
            _var_put(gen, _cv, _ct)
            _arg0 = gimple_ctypes.IdentExpr(_cv, node.line, node.col)
            if kind == 'list':
                _copy_src = _cv
        elif ((gen._get_actual_type(_ct, _cv) or _ct)
              not in _COMPREHENSION_ITER_TYPES):
            # Opaque handle: get a walkable list for it, per the dispatch
            # above. A dict materializes its KEYS and a set its own insertion
            # order, which is what Python does for both.
            #
            # Only for a type NOBODY can read, and deliberately NOT for one
            # `_get_actual_type` merely refines to `MojoList *`: that arm is
            # left to `_lower_comprehension`, which re-lowers the iterable
            # into a fresh temp and carries the element-type record onto that
            # new name (see its own `_get_actual_type` block). Substituting
            # the pre-existing boxed name here instead loses that record, and
            # the record is the only thing that says whether the slots hold
            # ints or strings — `list(ident([1, 2, 3]))` next to
            # `",".join(ident(["a", "b"]))` in one function read the first
            # through `mojo_list_get_str` and stopped compiling.
            _ml = gen._materialize_as_list(
                gen._get_actual_type(_ct, _cv) or _ct, _cv)
            _var_put(gen, _ml, 'MojoList *')
            _arg0 = gimple_ctypes.IdentExpr(_ml, node.line, node.col)
            if kind == 'list':
                _copy_src = _ml
    # A source that records its OWN per-slot kinds (a heterogeneous literal,
    # a `struct.unpack` of a mixed format) is copied as RAW WORDS, with its
    # kinds: `mojo_list_copy` is exactly that. The typed walk below cannot
    # copy such a list: its element type is the promoted one ('double' for
    # `[1, 2.5]`), so `mojo_list_get_double` reads the int slot's bits as a
    # double (`list(f)` printed `[5e-324, 2.5]`), and the result would inherit
    # that promoted type as its element repr, which then wins over the kinds
    # row at print time. Nothing is lost by skipping the walk: a copy holds
    # the same words, and the copy's kinds row is the same row.
    if _copy_src != '' and gen._word_has_slot_kinds(_copy_src):
        _cp = gen._call_expr('MojoList *', 'mojo_list_copy',
                             [('MojoList *', _copy_src)])
        gen._word_mark_slot_kinds(_cp)
        return 'MojoList *', _cp
    gen.temp_counter += 1
    var = f"_ctor_elem{gen.temp_counter}"
    synth_gen = gimple_ctypes.Generator(target=var, iterable=_arg0, conditions=[],
                     line=node.line, col=node.col)
    # `tuple(x)` has no comprehension kind of its own (_lower_comprehension
    # knows list/set/dict/generator), and adding one would mean teaching the
    # comprehension machinery a container type that differs from a list in
    # nothing but its marker. So it builds an ordinary list here and the
    # marker is applied below, which is exactly what a tuple literal does
    # (see _lower_tuple_literal). Every OTHER kind is passed through
    # unchanged — `set`/`dict` have real comprehension lowerings of their
    # own, and flattening them to 'list' silently turned `set([1,2,3])`
    # into a list.
    _compr_kind = 'list' if kind == 'tuple' else kind
    compr = gimple_ctypes.Comprehension(kind=_compr_kind, element=gimple_ctypes.IdentExpr(var, node.line, node.col),
                           generators=[synth_gen], line=node.line, col=node.col)
    res_type, res = gen._lower_comprehension(compr)
    # The two hand-offs below are on disjoint kinds — `_copy_src` is only
    # ever set for 'list' (see above), the marker only for 'tuple' — so
    # neither order could be observed; they are written kinds-alphabetical
    # because both are the same shape: the comprehension has just built a
    # FRESH container, and one property of the source it cannot know has to
    # be copied across by hand.
    if _copy_src != '' and _copy_src != res:
        gen._emit_call('void', '', 'mojo_list_inherit_kinds',
                       [('MojoList *', res), ('MojoList *', _copy_src)])
        # Carry the compile-time element / nested-element typing across the
        # copy too: `mojo_list_inherit_kinds` only copies the RUNTIME kinds
        # string, and `_list_repr_fn` consults these compile-time tables to
        # route to the pair-aware helpers. Without this, a runtime-built pair
        # list copied through `list(...)` loses its 2-slot spec and prints
        # indices as `None` / pair pointers as decimals.
        # The element type and the static per-slot kinds are the source's own
        # facts and carry over whenever the source has them. The source's
        # NESTED spec does not carry over when it has none: an opaque/boxed
        # source (e.g. a zip handle) yields tuple-pairs at runtime, so do not
        # let a stray int64 record route the copy's repr through the int helper.
        # (This used to pop the element type under that same `else`, which
        # made `list(t)` of a mixed `struct.unpack` result print its slots as
        # raw IEEE-754 bits, since the copy's repr then had no element type.)
        if _copy_src in gen._elem_types:
            _elem_put(gen, res, gen._elem_types[_copy_src])
        else:
            gen._elem_types.pop(res, None)
        if _copy_src in gen._struct_slot_kinds:
            gen._struct_slot_kinds[res] = gen._struct_slot_kinds[_copy_src]
        if _copy_src in gen._nested_elem_types:
            gen._nested_elem_types[res] = gen._nested_elem_types[_copy_src]
        else:
            gen._nested_elem_types.pop(res, None)
    # `tuple(x)` builds a TUPLE, and the marker is the only thing that makes
    # a value one (see mojo_mark_as_tuple's doc comment). Applied AFTER the
    # comprehension is complete, which is required: every mutating MojoList
    # entry point refuses a marked list, so a mark placed before the fills
    # would make `tuple(x)` raise out of its own construction.
    if kind == 'tuple':
        gen._rt_void('mojo_mark_as_tuple', [f"{res}"])
    return res_type, res


def _lower_builtin_set(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    return gen._lower_ctor_from_iterable('set', node)


def _lower_builtin_dict(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    if not node.args and len(node.kwargs or []) == 0:
        return 'MojoDict *', gen._rt_call('MojoDict *', 'mojo_dict_new', [])
    # `dict(k=v, ...)` kwarg form — previously silently DROPPED (an
    # all-kwargs call hit the `not node.args` early return above and built
    # an EMPTY dict; kwargs-mixed-with-args never reached here either).
    # Real repro: argparse.py's own `text % dict(prog=self._prog)` inside
    # HelpFormatter — the dict-keyed `%` lowering routes that call's result
    # into mojo_str_format_dict, which then raised a genuine runtime
    # KeyError('prog') because nothing ever stored the key. Pairs lower
    # through the SAME per-pair store helper the `{k: v}` literal uses, so
    # key coercion and per-type setter dispatch stay in one place.
    if len(node.kwargs or []) > 0 and not node.args:
        t = gen._rt_call('MojoDict *', 'mojo_dict_new', [])
        for _kw_key, _kw_val in node.kwargs:
            # StringLiteral.value is the parser's already-quote-stripped
            # text, so the bare key name is the correct literal payload.
            gex._emit_dict_pair_store(gen, t,
                                      gimple_ctypes.StringLiteral(value=_kw_key,
                                                                  line=node.line, col=node.col),
                                      _kw_val)
        return 'MojoDict *', t
    at, av = gen.lower_expr(node.args[0])
    t = gen._new_temp('MojoDict *')
    if gimple_ctypes.TypeLattice.is_list(at):
        gen._emit_call('MojoDict *', t, 'mojo_dict_from_pairs', [('MojoList *', av)])
    elif gimple_ctypes.TypeLattice.is_int_word(at) or not gimple_ctypes.TypeLattice.ends_in_star(at) or gimple_ctypes.TypeLattice.is_voidp(at):
        raw = gen._coerce_to_type(at, 'MojoDict *', av)
        gen._emit_call('MojoDict *', t, 'mojo_dict_copy', [('MojoDict *', raw)])
        av = raw
    else:
        gen._emit_call('MojoDict *', t, 'mojo_dict_copy', [(at, av)])
    # A copy holds the same values, so it describes them the same way -- see
    # `_copy_dict_metadata`, which is the one place that says so (and which
    # `d.copy()` calls too). Function-local import, not a top-level one:
    # `emit_infra` imports THIS module, so a top-level edge the other way is a
    # cycle. Same arrangement as `emit_funcs._struct_method_qualifier`, and for
    # the reason `module_gen.py`'s own header spells out.
    import mojo.backend_gimple.emit_infra as _gdi
    _gdi._copy_dict_metadata(gen, t, av)
    return 'MojoDict *', t


def _lower_builtin_frozendict(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Python 3.15 `frozendict(...)` builtin: immutable dict value."""
    import mojo.backend_gimple.emit_exprs as gex
    if not node.args and len(node.kwargs or []) == 0:
        return 'MojoDict *', gen._rt_call('MojoDict *', 'mojo_frozendict_new', [])
    if len(node.kwargs or []) > 0 and not node.args:
        t = gen._rt_call('MojoDict *', 'mojo_frozendict_new', [])
        gen._emit_call('void', '', 'mojo_dict_set_frozen', [('MojoDict *', t), ('int', '0')])
        for _kw_key, _kw_val in node.kwargs:
            gex._emit_dict_pair_store(gen, t,
                                      gimple_ctypes.StringLiteral(value=_kw_key,
                                                                  line=node.line, col=node.col),
                                      _kw_val)
        gen._emit_call('void', '', 'mojo_dict_set_frozen', [('MojoDict *', t), ('int', '1')])
        return 'MojoDict *', t
    if len(node.args) == 1 and len(node.kwargs or []) == 0:
        at, av = gen.lower_expr(node.args[0])
        t = gen._new_temp('MojoDict *')
        if gimple_ctypes.TypeLattice.is_list(at):
            gen._emit_call('MojoDict *', t, 'mojo_frozendict_from_pairs', [('MojoList *', av)])
        elif gimple_ctypes.TypeLattice.is_dict(at):
            gen._emit_call('MojoDict *', t, 'mojo_frozendict_from_dict', [('MojoDict *', av)])
        elif gimple_ctypes.TypeLattice.is_int_word(at) or not gimple_ctypes.TypeLattice.ends_in_star(at) or gimple_ctypes.TypeLattice.is_voidp(at):
            raw = gen._coerce_to_type(at, 'MojoDict *', av)
            gen._emit_call('MojoDict *', t, 'mojo_frozendict_from_dict', [('MojoDict *', raw)])
        else:
            gen._emit_call('MojoDict *', t, 'mojo_frozendict_from_dict', [(at, av)])
        if gimple_ctypes.TypeLattice.is_dict(at):
            import mojo.backend_gimple.emit_infra as _gdi
            _gdi._copy_dict_metadata(gen, t, av)
        return 'MojoDict *', t
    if len(node.args) == 1:
        at, av = gen.lower_expr(node.args[0])
        t = gen._new_temp('MojoDict *')
        if gimple_ctypes.TypeLattice.is_list(at):
            gen._emit_call('MojoDict *', t, 'mojo_frozendict_from_pairs', [('MojoList *', av)])
        elif gimple_ctypes.TypeLattice.is_dict(at):
            gen._emit_call('MojoDict *', t, 'mojo_frozendict_from_dict', [('MojoDict *', av)])
        else:
            raw = gen._coerce_to_type(at, 'MojoDict *', av)
            gen._emit_call('MojoDict *', t, 'mojo_frozendict_from_dict', [('MojoDict *', raw)])
        gen._emit_call('void', '', 'mojo_dict_set_frozen', [('MojoDict *', t), ('int', '0')])
        for _kw_key, _kw_val in (node.kwargs or []):
            gex._emit_dict_pair_store(gen, t,
                                      gimple_ctypes.StringLiteral(value=_kw_key,
                                                                  line=node.line, col=node.col),
                                      _kw_val)
        gen._emit_call('void', '', 'mojo_dict_set_frozen', [('MojoDict *', t), ('int', '1')])
        if gimple_ctypes.TypeLattice.is_dict(at):
            import mojo.backend_gimple.emit_infra as _gdi
            _gdi._copy_dict_metadata(gen, t, av)
        return 'MojoDict *', t
    return 'MojoDict *', gen._rt_call('MojoDict *', 'mojo_frozendict_new', [])


def _lower_builtin_list(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    # `list(enumerate(x))` is already the pair list enumerate builds — the
    # comprehension route below cannot express it (single-slot target, see
    # _lower_builtin_enumerate_value).
    if (node.args and isinstance(node.args[0], gimple_ctypes.CallExpr)
            and isinstance(node.args[0].func, gimple_ctypes.IdentExpr)
            and node.args[0].func.name == 'enumerate'
            and not gen._locally_binds_name('enumerate')):
        return _lower_builtin_enumerate_value(gen, node.args[0])
    # `tuple(x)` shares this path (its dispatch passes 'tuple' below) but
    # builds a TUPLE, not a list — the constructor's KIND is what says which,
    # and the comprehension alone cannot tell them apart. An
    # already-enumerated argument is the enumerate shortcut above, whose
    # pairs are tuples already (mojo_enumerate marks them), so it is exempt.
    _kind = 'tuple' if (isinstance(node.func, gimple_ctypes.IdentExpr)
                        and node.func.name == 'tuple'
                        and not gen._locally_binds_name('tuple')) else 'list'
    # A BOUND in-TU iterator-factory wrapper local (`z = enumerate(x)` /
    # `z = take(x, n)` after the lift): the comprehension route below has
    # no arm for the in-TU struct pointer and would emit an empty list —
    # a regression against the baseline, whose materialized pair list
    # `list(z)`-ed fine. Consume it with the same materializer print()
    # uses. The module-global read-back arrives boxed — resolve the
    # actual type first (mirrors _lower_builtin_len's identical handling).
    if (_kind == 'list' and len(node.args) == 1
            and isinstance(node.args[0], gimple_ctypes.IdentExpr)
            and not gen._locally_binds_name('list')):
        _cur_rec = itc.cursor_for(gen, gen._cname(node.args[0].name))
        if _cur_rec is not None:
            return _materialize_cursor_remaining(gen, _cur_rec)
    if _kind == 'list' and len(node.args) == 1:
        _lat, _lav = gen.lower_expr(node.args[0])
        _refuse_namedtuple_tuple_use(gen, _lat, 'calling list on')
        _wct = None
        if isinstance(_lat, str) and gimple_ctypes.TypeLattice.ends_in_star(_lat) \
                and _lat[:-2] in getattr(gen, '_intu_prereg_structs', ()):
            _wct = _lat
        else:
            _lact = gen._get_actual_type(_lat, _lav)
            if isinstance(_lact, str) and gimple_ctypes.TypeLattice.ends_in_star(_lact) \
                    and _lact[:-2] in getattr(gen, '_intu_prereg_structs', ()):
                _wct = _lact
                _lav = gen._cast(_lact, _lav)
        if _wct is not None and _struct_defines_method(
                gen, _wct[:-2], '__next__'):
            return 'MojoList *', gen._materialize_in_tu_wrapper(_wct[:-2], _lav)
    return gen._lower_ctor_from_iterable(_kind, node)


def _lower_builtin_open(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    # open(path) — read mode
    if len(node.args) == 1:
        fn_type, fn_val = gen.lower_expr(node.args[0])
        return 'int64_t', gen._call_expr('int64_t', 'mojo_open_file', [(fn_type, fn_val)])
    if not node.args:
        # open() with no args — a bare `open` reference used as a value
        # (e.g. tarfile's `fileobj = open` or `self._open`). Return a
        # generic function-pointer-ish placeholder rather than crashing.
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0')
    # open(path, mode)
    fn_type,   fn_val   = gen.lower_expr(node.args[0])
    mode_type, mode_val = gen.lower_expr(node.args[1])
    fn_val   = gen._ensure_local('char *', gen._coerce_to_type(fn_type,   'char *', fn_val))
    mode_val = gen._ensure_local('char *', gen._coerce_to_type(mode_type, 'char *', mode_val))
    tmp = gen._rt_call('void *', 'mojo_open', [fn_val, mode_val])
    return 'int64_t', gen._cast('int64_t', tmp)


def _lower_self_ctor(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    # Direct field access (not getattr): keeps `char *` on the self-hosted
    # path so the `Name___new` stub decl / call symbol is the struct name,
    # not a per-run heap address. `_current_struct_name` is always set (to
    # "" when outside a method body) before any body lowering.
    sname = _as_str(gen._current_struct_name)
    if sname:
        # A struct whose `{sname}___new` THIS unit will not emit: an in-TU
        # materialized struct (`_intu_structs`), and also an ELABORATED
        # INSTANCE whose object carries no `__new__` at all — std's `Span` is
        # the measured case (66 defined symbols, none named `new`), where the
        # stub call left `_Span_1_T_3_Int_…___new` undefined at link. Both are
        # constructed inline the way a call site would: allocation + the
        # `__init__` overload the real argument types select.
        _sbase = _as_str(sname).split('_', 1)[0]
        _no_new = (_sbase in gimple_ctypes.ERASED_SPAN_STRUCTS
                   and (sname + '___new') not in
                   (getattr(gen, 'func_return_types', None) or {}))
        if sname in getattr(gen, '_intu_structs', {}) or _no_new:
            # An in-TU materialized struct has no separately-compiled object
            # defining `<sname>___new` — the stub declaration would be a
            # dangling link reference even in a body nothing calls (measured
            # 2026-10-22, part 5: CopyCounter's in-TU `__init__(out self)`
            # body `self = Self(Self.T())` left `CopyCounter_...___new`
            # undefined at ladder link). Construct inline exactly the way a
            # call site would — allocation + the `__init__` overload the real
            # argument types select — and box the pointer the way the
            # historical `___new` call's result boxed it (the consumer casts
            # the word back to the struct pointer).
            _cands = gen._struct_method_signatures.get(
                _sms_key(sname, '__init__'))
            _chosen = (gen._resolve_overload(_cands, node.args,
                                             getattr(node, 'kwargs', None) or [])
                       if _cands else None)
            if _chosen is not None:
                _ct, _cv = gen._lower_struct_constructor(
                    sname, list(node.args),
                    getattr(node, 'kwargs', None) or [])
                return 'int64_t', gen._cast('int64_t', f"{_cv}")
            # No overload the real argument types select: the old path's
            # stub call stands (honest — the call site would fail the same
            # resolution), never a partial inline.
        arg_pairs = [gen.lower_expr(a) for a in node.args]
        gen._self_ctor_stubs[sname] = True
        return 'int64_t', gen._call_expr('int64_t', f'{sname}___new', arg_pairs)
    for a in node.args: gen.lower_expr(a)
    return 'int64_t', gen._new_val('int64_t', '0  /* Self() constructor: no struct context */')


def _lower_imported_struct_ctor(gen, fname_raw: str, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    t = gen._new_temp('int64_t')
    if arg_pairs:
        atype, aval = arg_pairs[0]
        if gimple_ctypes.TypeLattice.ends_in_star(atype):
            gen._cast_into(t, 'int64_t', f"{aval}")
        else:
            gen._cast_into(t, 'int64_t', gen._ensure_local(atype, aval))
    else:
        gen._cast_into(t, 'int64_t', '0')
    return 'int64_t', t


def _py_kwarg(node):
    """The `py=` kwarg's value node, or None (part 4, further,
    test_python_object): the PythonObject-conversion keyword the stdlib's
    `String`/`Float64`/`Int8`/... constructors take to convert a boxed
    value (`String(py=ll)`, `Float64(py=py_float)`)."""
    for _k in (getattr(node, 'kwargs', None) or []):
        try:
            _kn, _kv = _k[0], _k[1]
        except (TypeError, IndexError):
            continue
        if gimple_ctypes._as_str(_kn) == 'py':
            return _kv
    return None


def _py_box_is_double_bits(gen, expr, box64):
    """Does the box expression statically hold a double literal's BITS?

    `PythonObject(0.123456789121212)` inline, or a local recorded by
    `_gen_stmt_VarDecl` (`var py_float = PythonObject(0.123...)`). Such a
    word needs a BITCAST (mojo_pyobject_box_as_double) — a numeric
    conversion would read the IEEE pattern as a huge value. The `box64`
    arg is the lowered word (unused here, kept for the call site's
    clarity); the decision is purely on the expression's shape."""
    if type(expr).__name__ == 'CallExpr':
        _f = getattr(expr, 'func', None)
        _args = getattr(expr, 'args', None) or ()
        if (type(_f).__name__ == 'IdentExpr' and _f.name == 'PythonObject'
                and len(_args) == 1):
            _pa = _args[0]
            if (type(_pa).__name__ == 'FloatLiteral'
                    or (type(_pa).__name__ == 'IntLiteral'
                        and isinstance(getattr(_pa, 'value', None), float))):
                return True
    if type(expr).__name__ == 'IdentExpr':
        return expr.name in getattr(gen, '_pybox_double_vars', ())
    return False


def _lower_scalar_ctor(gen, fname_raw: str, ctype: str, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    t = gen._new_temp(ctype)
    if node.args:
        at, av = gen.lower_expr(node.args[0])
        for xa in node.args[1:]: gen.lower_expr(xa)
        if gimple_ctypes.TypeLattice.ends_in_star(at) and (gimple_ctypes.TypeLattice.is_fp16(ctype) or gimple_ctypes.TypeLattice.is_bool(ctype) or gimple_ctypes.TypeLattice.is_double(ctype) or gimple_ctypes.TypeLattice.is_c_float(ctype)):
            # `Float64(some_struct)`/`Bool(some_struct)` is a genuinely
            # different call shape from `Int64(some_struct)` below — real
            # Mojo source uses it to invoke a `__float__`/conversion method
            # (e.g. FloatLiteral.__float__'s own `return Float64(self)`),
            # not to reinterpret an address. A *pointer*-to-floating-point
            # (or -to-_Bool) cast is invalid C, not just semantically wrong
            # a real `-fgimple` "invalid types in conversion to
            # floating-point" compile error (found via compile_stdlib.py
            # regressing on std/builtin/float_literal.mojo when the
            # BUG-2026-028 fix below first landed without this exclusion).
            # This codegen has no model for calling a user-defined
            # `__float__`/`__bool__` here, so keep the pre-existing (if
            # still "unsupported") placeholder for exactly this shape.
            build.assign(gen, f'{t}', f'({ctype})0', f'  /* {fname_raw}(struct) unsupported */')
        elif gimple_ctypes.TypeLattice.ends_in_star(at):
            # BUG-2026-028: `Int64(x)`/`Int(x)`/etc. on a pointer-typed value
            # (a struct — struct locals/globals/params are ALWAYS `T *` in
            # this codegen's representation, see BUG-2026-030 — a
            # MojoList*/MojoDict*/MojoSet*, an UnsafePointer's already-erased
            # `T *`, ...) used to always drop the value and emit a constant 0
            # ("unsupported"). A pointer-to-INTEGER cast is a perfectly
            # ordinary single GIMPLE statement (the same pattern `.address`
            # in `gimple_gen_exprs.py` already relies on for exactly this),
            # so just take it — this is what callers actually want: the raw
            # bits of the object's address.
            gen._cast_into(t, ctype, av)
        else:
            gen._cast_into(t, ctype, gen._ensure_local(at, av))
    else:
        # `Float64(py=<box>)` / `Int8(py=<box>)` / ... (2026-10-21 part 4,
        # further, test_python_object): the PythonObject-conversion kwarg —
        # convert the box word to the target ctype. A double-literal box
        # BITCASTS (its word is the IEEE pattern); a numeric word value-
        # converts (the `Int8(py=256)` -> 0 wrap is C's own); a string /
        # container box is a TypeError — real Python raises there
        # (measured: `with assert_raises(contains="must be real number,
        # not str"): _ = Float64(py=py_str)`).
        _pyv = _py_kwarg(node)
        if _pyv is not None:
            _bt, _bv = gen.lower_expr(_pyv)
            # Materialize the box word into a plain `int64_t` temp: raw
            # GIMPLE rejects a cast expression in a call-argument slot and
            # a cast applied to a call as the RHS of `=` (measured
            # 2026-10-21 part 4 integration).
            _b64 = gen._to_int64(_bt, _bv)
            _b64v = gen._new_val('int64_t', _b64)
            if (gimple_ctypes.TypeLattice.is_fp16(ctype) or gimple_ctypes.TypeLattice.is_double(ctype) or gimple_ctypes.TypeLattice.is_c_float(ctype)):
                if _py_box_is_double_bits(gen, _pyv, _b64):
                    # The double bits land in their own `double` temp — a
                    # cast may not be applied to a call expression in raw
                    # GIMPLE ("invalid operand in unary operation") — then
                    # take the target width.
                    _bd = gen._rt_call('double', 'mojo_pyobject_box_as_double', [_b64v])
                    if gimple_ctypes.TypeLattice.is_double(ctype):
                        gen._copy(t, _bd)
                    else:
                        gen._cast_into(t, ctype, _bd)
                else:
                    # Runtime class check: a container or a pointer-range
                    # word (a char * string box) is not a real number.
                    # Double-bit words OUTSIDE the pointer range are not
                    # distinguishable from huge values here — the measured
                    # double boxes are all static (the bitcast arm above);
                    # a dynamic word that big is converted as a value.
                    _bb_bad = gen._new_bb(); _bb_good = gen._new_bb()
                    _bb_c2 = gen._new_bb(); _bb_c3 = gen._new_bb()
                    # -fgimple's raw-GIMPLE parser (see `_bool_and`'s
                    # docstring): an int-returning call must land in an
                    # `int` temp, comparison operands must be same-TYPE
                    # temps (no cast literals), `&&` is not a GIMPLE
                    # operator, and a parenthesized/cast constant must be
                    # precomputed. Measured 2026-10-21 part 4 integration:
                    # this arm broke the py-conversion paths under the
                    # sweep's -fgimple gate.
                    _pc1 = gen._rt_call('int', 'mojo_pyobject_is_container', [_b64v])
                    gen._cond_goto(_pc1, _bb_bad, _bb_c2)
                    gen._emit_label(_bb_c2)
                    _z32 = gen._binop('int64_t', '1LL', '<<', '32')
                    _pc2 = gen._cmp(_b64v, '>=', _z32)
                    gen._cond_goto(_pc2, _bb_c3, _bb_good)
                    gen._emit_label(_bb_c3)
                    _z48 = gen._binop('int64_t', '1LL', '<<', '48')
                    _pc3 = gen._cmp(_b64v, '<', _z48)
                    gen._cond_goto(_pc3, _bb_bad, _bb_good)
                    gen._emit_label(_bb_bad)
                    gen._emit_call('void', '', 'mojo_raise_type_error',
                                   [('char *', gen._intern_string(
                                       gimple_ctypes._c_escape(
                                           "must be real number, not str")))])
                    build.assign(gen, f'{t}', f'({ctype})0')
                    gen._emit_label(_bb_good)
                    if gimple_ctypes.TypeLattice.is_double(ctype):
                        gen._cast_into(t, 'double', _b64v)
                    else:
                        # int64 -> double -> float: the nested-cast RHS
                        # `(float)(double)x` is itself rejected in raw
                        # GIMPLE, so the double step gets its own temp.
                        _dv = gen._cast('double', _b64v)
                        gen._cast_into(t, ctype, _dv)
            else:
                _bb_bad = gen._new_bb(); _bb_good = gen._new_bb()
                _bb_c2 = gen._new_bb()
                # -fgimple's raw-GIMPLE parser (see `_bool_and`'s
                # docstring): an int-returning call must land in an `int`
                # temp, comparison operands must be same-TYPE temps (no
                # cast literals), and the constant must be precomputed.
                # Measured 2026-10-21 part 4 integration: this arm broke
                # the py-conversion paths under the sweep's -fgimple gate.
                _pc1 = gen._rt_call('int', 'mojo_pyobject_is_container', [_b64v])
                gen._cond_goto(_pc1, _bb_bad, _bb_c2)
                gen._emit_label(_bb_c2)
                _z32 = gen._binop('int64_t', '1LL', '<<', '32')
                _pc2 = gen._cmp(_b64v, '>=', _z32)
                gen._cond_goto(_pc2, _bb_bad, _bb_good)
                gen._emit_label(_bb_bad)
                gen._emit_call('void', '', 'mojo_raise_type_error',
                               [('char *', gen._intern_string(
                                   gimple_ctypes._c_escape(
                                       "int() argument must be a real "
                                       "number, not 'str'")))])
                build.assign(gen, f'{t}', f'({ctype})0')
                gen._emit_label(_bb_good)
                gen._cast_into(t, ctype, _b64v)
        else:
            build.assign(gen, f'{t}', f'({ctype})0')
    return ctype, t


def _lower_opaque_ctor(gen, fname_raw: str, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    # Single-STRING-argument opaque constructor passthrough (real:
    # `pathlib.Path(x)` / any imported class this compile never inlined,
    # constructed from one path-shaped string). This codegen represents
    # path-like values AS their char* string — the established convention
    # `/` on a char* receiver already relies on (lowered to mojo_path_join)
    # and every `.name`/`.parent`/`.resolve()` member/method dispatch below
    # consumes — so return the argument UNCHANGED with its own 'char *'
    # static type instead of re-boxing it to int64_t. Re-boxing broke that
    # convention end-to-end: the boxed result then reached member access as
    # an untyped int64_t, fell to the generic dynamic-getattr dispatch, and
    # raised a fatal runtime `AttributeError: name` (real:
    # Apple/__main__.py's module level `SCRIPT_NAME = Path(__file__).name`,
    # crashing the program before main()). Only the exact one-positional-
    # -arg, zero-kwargs, char*-argument shape takes this path; every other
    # opaque construction keeps the original first-arg-as-int64_t behavior
    # below unchanged.
    # `len(...) == 0`, NOT `not getattr(node, 'kwargs', None)`: an empty
    # kwargs list is a NON-NULL MojoList* pointer, which is truthy under
    # the self-hosted backend's pointer-nullity `not`, so the old gate was
    # False for a call with NO keywords and the char*-argument fast path
    # never ran (a real `StringRef("")` stage1-vs-stage2 divergence).
    _ctor_kw = getattr(node, 'kwargs', None) or []
    if (len(node.args) == 1 and len(_ctor_kw) == 0
            and gimple_ctypes.TypeLattice.is_cstr(gen._quick_type(node.args[0]))):
        at, av = gen.lower_expr(node.args[0])
        return at, av
    ctor_args = [gen.lower_expr(a) for a in node.args]
    t = gen._new_temp('int64_t')
    if ctor_args:
        at, av = ctor_args[0]
        if gimple_ctypes.TypeLattice.ends_in_star(at):       gen._cast_into(t, 'int64_t', f"{av}")
        elif gimple_ctypes.TypeLattice.is_word(at):       gen._copy(t, f"{av}")
        else:                       gen._cast_into(t, 'int64_t', gen._ensure_local(at, av))
    else:
        gen._cast_into(t, 'int64_t', '0')
        # PART 6 (2026-10-23, family S): the zero-argument STRING
        # constructor. In this model the empty string IS word 0, and the
        # local that receives it must be tracked as a char* from the FIRST
        # assignment: the `+` dispatch's `_as_charptr` (emit_exprs) can only
        # tell a string word from a real numeric zero through `_actual_types`,
        # which is a COMPILE-TIME table — a `concat += v` inside a loop is
        # lowered once, before the loop body's own writes have emitted, so
        # the record must exist at the constructor. Without it the dispatch
        # takes the "String + numeric" stringify arm and decimal-formats the
        # accumulator through mojo_str_from_int (measured 2026-10-23:
        # test_iterators' reversed-concat loop answered "4376482240a" — the
        # POINTER DECIMAL of the second iteration's result plus the last
        # slice — where the reference answers "cba").
        if fname_raw in ('String', 'StringSlice', 'StaticString',
                         'StringSpan'):
            gen._actual_types[t] = 'char *'
    return 'int64_t', t


def _lower_recursive_self_call(gen, fname_raw: str, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    lifted   = gen.current_func_name
    env_var  = gen._env_param
    ret_type = gen.func_ret_type or gen.func_return_types.get(lifted, 'int64_t')
    # Route through _emit_call/_call_expr (like _lower_closure_call's
    # sibling-closure-call path just below) so each argument is coerced
    # to the callee's DECLARED param type instead of passed as whatever
    # raw C type happened to fall out of lower_expr. This was always a
    # real gap here (never applied, unlike every other call-emission
    # path in this file) — previously invisible only because a
    # `__GIMPLE`-tagged lifted closure's raw pre-lowered GIMPLE body
    # bypasses gcc's normal call-argument type checking; a recursive
    # closure whose own body also contains try/except (and therefore
    # must drop `__GIMPLE`, see _reset_func's `_func_used_setjmp`
    # comment) gets compiled by the ordinary strict C frontend instead,
    # which correctly flags a mismatched arg (e.g. int64_t passed where
    # a struct pointer is declared) as a hard error. See
    # “setting/getting an arbitrary attribute on a generically-typed object”.
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    env_type = gen.func_param_types.get(lifted, ['void *'])[0]
    full_arg_pairs = [(env_type, env_var)] + arg_pairs
    fname_c  = gimple_ctypes._safe_name(lifted)
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        return gen._void_call(fname_c, full_arg_pairs)
    return ret_type, gen._call_expr(ret_type, fname_c, full_arg_pairs)


def _build_outer_closure_env(gen, ci):
    """The env to hand a SIBLING nested closure `ci` from inside another lifted closure:
    a fresh `ci.env_struct`, each captured field copied from the current closure's own env
    where the name matches (else from local scope), or a NULL env when this scope owns
    nothing to copy. Shared by a CALL to the sibling (`_lower_outer_closure_call`) and by
    its use as a VALUE (`emit_exprs._closure_value`): the value path used to pass a NULL
    env unconditionally, so a capturing closure handed on from inside another closure
    crashed when its callee read a capture."""
    _cur_env = getattr(gen, '_env_param', '')
    _cur_caps = getattr(gen, '_captures', {}) or {}
    if _cur_env and getattr(ci, 'captures', None):
        new_env = gen._new_temp(f'{ci.env_struct} *')
        gen._rt_into(new_env, gimple_ctypes._safe_name("_alloc_" + ci.env_struct), [])
        for vname, vtype in ci.captures:
            fld = gimple_ctypes._c_field_name(vname)
            # The FIELD's type, not the capture's value type: a
            # by-reference capture (`ci.mut_names`) is a pointer to the
            # owner's box, and this store is the only thing that has to
            # agree with the typedef. See
            # `gimple_ctypes._env_field_ctype`.
            fct = gimple_ctypes._env_field_ctype(ci, _as_str(vname))
            if vname in _cur_caps:
                # Forwarding from THIS closure's own env, which holds the
                # name under its OWN field type: `_gimple_mut_ptr` is the
                # box pointer `_gen_lifted_closure` preloaded for a
                # by-reference capture, so it is both the discriminator
                # and the value (a by-value capture arrives through
                # `_env-><name>`, and a value the callee wants by
                # reference has to be boxed -- through a plain local,
                # because GIMPLE cannot take a component_ref's address).
                _own_box = (getattr(gen, '_gimple_mut_ptr', None) or {}).get(vname)
                _cur_t = _as_str(_cur_caps.get(vname) or 'int64_t')
                _cur_is_ptr = gimple_ctypes.TypeLattice.ends_in_star(_cur_t)
                if _own_box:
                    tmp = gen._new_val(
                        fct, _own_box if gimple_ctypes.TypeLattice.ends_in_star(fct) else f'*{_own_box}')
                elif gimple_ctypes.TypeLattice.ends_in_star(fct) and not _cur_is_ptr:
                    _boxed = gen._new_val(_cur_t, f'{_cur_env}->{fld}')
                    tmp = gen._new_val(fct, f'&{_boxed}')
                else:
                    tmp = gen._new_val(fct, f'{_cur_env}->{fld}')
                build.assign(gen, f'{new_env}->{fld}', f'{tmp}')
            elif vname in gen.var_types:
                if _boxed_capture_applies(gen, vname):
                    _boxed = _boxed_capture_source(gen, vname, fct)
                    gen._safe_coerce_emit(_boxed[0], fct, _boxed[1],
                                          f'{new_env}->{fld}')
                else:
                    gen._safe_coerce_emit(_elem_name(gen.var_types.get(vname, vtype)), fct,
                                          gen._write_dest(vname),
                                          f'{new_env}->{fld}')
        return new_env
    return gen._new_val(f'{ci.env_struct} *', f'({ci.env_struct} *)0')


def _lower_outer_closure_call(gen, fname_raw: str, ci, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Call a SIBLING nested closure of the same parent from inside another
    lifted closure/lambda body (`gen_module_impl`'s `_scan_body_for_local_
    field_access` calling `_scan_stmt_var_candidates`, both nested in
    `gen_module_impl`, both capturing `self`).

    The sibling's own env local belongs to the parent's scope and isn't
    visible here — but we ARE inside a lifted closure with its OWN env
    param, and sibling closures of one parent capture overlapping variables
    (`self` above all). Build a fresh env for the callee, copying each of
    its captured fields from the current env where the name matches (else
    from local scope). Only when neither source has a capture do we fall
    back to a NULL field. Previously this ALWAYS passed a NULL env — a
    documented "compiles and links, segfaults at runtime" stopgap that
    made the self-hosted `compile_to_gimple` crash the moment
    `gen_module_impl`'s field-scan helpers actually ran.
    """
    lifted    = ci.lifted_name
    ret_type  = gen.func_return_types.get(lifted, 'int64_t')
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    # Keyword arguments and omitted-with-default parameters bind here too,
    # through the same helper the direct closure-call path uses -- see
    # _bind_closure_kwargs's docstring for what silently went wrong when
    # this line stood alone.
    arg_pairs = _bind_closure_kwargs(gen, ci, node, arg_pairs)
    arg_pairs = _pack_closure_star_slots(gen, ci, node, arg_pairs)
    fname_c   = gimple_ctypes._safe_name(lifted)
    if ci.env_struct:
        full_arg_pairs = [(f'{ci.env_struct} *', _build_outer_closure_env(gen, ci))] + arg_pairs
    else:
        full_arg_pairs = arg_pairs
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        return gen._void_call(fname_c, full_arg_pairs)
    return ret_type, gen._call_expr(ret_type, fname_c, full_arg_pairs)


def _bind_closure_kwargs(gen, ci, node, arg_pairs):
    """Fill a lifted closure call's MISSING positional slots from the call's
    keyword arguments and the closure's own declared defaults.

    ONE implementation for both closure-call paths. It used to live only
    inline in `_lower_closure_call` (the direct path, where the call site
    sits in the closure's own enclosing function), which left
    `_lower_outer_closure_call` -- a call to a SIBLING closure from inside
    another lifted closure -- building its argument list from `node.args`
    alone and SILENTLY DROPPING every keyword argument. That is not a
    compile error: the callee's C prototype carries no defaults, so the
    omitted trailing parameters simply receive whatever happened to be in
    the argument registers and the callee falls back to its own defaults.
    Real: `module_gen.py`'s `_collect_method_scalar_obs` calling
    `_arg_scalar_type(caller_name, a, deep_str=True,
    prefer_refined_param=True)` observed neither flag -- and the
    resulting call, having three arguments against a six-parameter
    prototype, is only diagnosed by GCC at all when the CALLER's own
    return type is a pointer (GIMPLE's call check rides on that path), so
    it can sit here silently for a long time.

    `param_names` is the callee's OWN parameter names in declaration order
    (its `FunctionDef.params`, star prefixes stripped), which is what makes
    the name-keyed lookup below correct: `_func_param_defaults[lifted]`
    holds an entry only for the parameters that HAVE a default and starts
    at the first defaulted position, so indexing it by the call's absolute
    argument position silently mis-binds every default that follows a
    required parameter -- `def inner(a, deep=False, refine=False)` called
    `inner(x, deep=True, refine=True)` bound `refine`'s value to `deep` and
    passed a hard 0 for `refine`. The previous positional indexing was
    right only when the defaulted parameters happened to start at slot 0.

    `arg_pairs` is mutated in place and returned. An env-struct pointer
    prepended to `arg_pairs` by the caller is NOT one of the closure's own
    parameters, so callers must pass the argument list WITHOUT it (both
    call sites do: each prepends its env only after this returns).
    """
    param_names = _closure_param_names(ci)
    lifted = ci.lifted_name
    user_param_count = len(param_names)
    if user_param_count <= len(arg_pairs):
        return arg_pairs
    kwargs = getattr(node, 'kwargs', []) or []
    kwarg_dict = {kname: gen.lower_expr(kexpr) for kname, kexpr in kwargs}
    # Stash for _pack_closure_star_slots: a callee that ALSO declares a
    # `**kwargs` parameter packs the keyword arguments this dict did not
    # consume positionally, and re-lowering them there would emit every
    # side-effectful keyword expression a second time.
    node._kw_lowered = kwarg_dict
    _dflt_by_name = {}
    for _dpn, _ddv in (gen._func_param_defaults.get(lifted) or []):
        _dflt_by_name[_dpn] = _ddv
    while len(arg_pairs) < user_param_count:
        _pname = param_names[len(arg_pairs)]
        if _pname in kwarg_dict:
            arg_pairs.append(kwarg_dict[_pname])
        elif _pname in _dflt_by_name:
            # Evaluate the default AST directly (self.lower_expr), not the
            # literal-only _default_expr_to_pair used for top-level free
            # functions: the extremely common
            # `def _inject(iterator=iterator, suffix=suffix): ...` idiom
            # binds the OUTER function's own live variable as the default,
            # and that variable is still in scope at the call site.
            arg_pairs.append(gen.lower_expr(_dflt_by_name[_pname]))
        else:
            arg_pairs.append(('int', '0'))
    return arg_pairs


def _closure_param_names(ci) -> list:
    """The callee closure's own parameter names, in declaration order, with
    `*`/`**` prefixes stripped (`_as_str` on each: the self-hosted backend
    erases a bare list-of-tuples element to a boxed int64_t, and a boxed
    name would miss every dict lookup in `_bind_closure_kwargs`).
    Non-`*args`/`**kwargs` positions only -- those are packed into a single
    trailing slot by `_gen_lifted_closure`'s own signature builder, so
    counting them as fillable positional slots would fabricate arguments.
    Falls back to an empty list, which makes the caller emit exactly the
    positional arguments it has, i.e. this helper's absence is never worse
    than the behaviour it replaces."""
    _names = []
    try:
        for _pp in (getattr(ci.inner_def, 'params', None) or []):
            _raw = gimple_ctypes._as_str(_pp[0])
            if _raw.startswith('*'):
                break
            _names.append(_raw.lstrip('*'))
    except Exception:
        return []
    return _names


def _pack_closure_star_slots(gen, ci, node: gimple_ctypes.CallExpr, arg_pairs: list) -> list:
    """Pack a lifted-closure call's loose positional tail and keyword
    arguments into the `*args`/`**kwargs` slots of a callee that declares a
    `**kwargs` parameter, and return the rebuilt argument list.

    `_gen_lifted_closure`'s signature registration spells the `*args` slot of
    such a callee as a CONCRETE `MojoList *` — a `'...'` packing sentinel
    would only be meaningful as the LAST slot, and the `**kwargs` `MojoDict *`
    follows it — so `_emit_call`'s trailing-sentinel packing never fires for
    these call sites. Without this helper a call to a nested
    `def f(*a, **kw)` — exactly the shape `_lower_escaping_generators` leaves
    behind as the trampoline of an ESCAPING nested generator (`def gen(
    *__esc_a, **__esc_kw): return mojo_gen_call_with(...)`) — or to a plain
    nested `def f(**kw)` passes the loose elements where the C prototype
    wants two pointers ("too few arguments to function 'make_gen'") and
    silently drops every keyword argument.

    No-op (the list returned unchanged) when the callee declares NO
    `**kwargs` parameter: a `*args`-only callee keeps the trailing `'...'`
    sentinel that `_emit_call` already packs (re-packing here would
    double-box the list), and a starless callee has nothing to pack.
    Likewise no-op when the call SPREADs an iterable into its argument list
    (`f(*xs)` / `f(**d)`): the element count is not known at compile time, so
    such a call keeps the spread's own lowering — today's behaviour for that
    corner, unchanged.

    The positional elements beyond the fixed prefix are packed by
    `_pack_generator_star_args` (the shared generator-call packing, whose
    per-kind append accessors — str/double/int — keep the stored bits the
    callee's element reads see), and the call's REMAINING keyword arguments
    — those whose name is not one of the callee's fixed parameters, which
    `_bind_closure_kwargs` has already bound positionally — into a real
    `MojoDict` via `_pack_kwargs_dict`, reusing the lowered values
    `_bind_closure_kwargs` stashed on the node (`_kw_lowered`) when it had to
    lower them for default padding. A call with no remaining keywords still
    gets an EMPTY dict: CPython hands `**kw` `{}`, not a NULL.

    `arg_pairs` carries no env pointer: both call sites prepend the env AFTER
    this returns, the same contract `_bind_closure_kwargs` documents.
    """
    try:
        _params = ci.inner_def.params
    except Exception:
        return arg_pairs
    _fixed_names = []
    _has_args = False
    _has_kw = False
    for _pp in _params:
        _raw = gimple_ctypes._as_str(_pp[0])
        if _raw.startswith('**'):
            _has_kw = True
        elif _raw.startswith('*'):
            _has_args = True
        else:
            _fixed_names.append(_raw)
    if not _has_kw:
        return arg_pairs
    for _a in getattr(node, 'args', None) or []:
        if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '*':
            return arg_pairs
    _kwargs = getattr(node, 'kwargs', []) or []
    for _kname, _kexpr in _kwargs:
        if isinstance(_kname, gimple_ctypes.UnaryOp) and _as_str(_kname.op) == '**':
            return arg_pairs
    _n_fixed = len(_fixed_names)
    if _has_args:
        _tail = _pack_generator_star_args(gen, arg_pairs, _n_fixed)
    else:
        _tail = list(arg_pairs[:_n_fixed])
    _pre_lowered = getattr(node, '_kw_lowered', None)
    _kw_pairs = {}
    for _kname, _kexpr in _kwargs:
        if not _kname or _as_str(_kname) in _fixed_names:
            continue
        if isinstance(_pre_lowered, dict) and _kname in _pre_lowered:
            _kw_pairs[_as_str(_kname)] = _pre_lowered[_kname]
        else:
            _kw_pairs[_as_str(_kname)] = gen.lower_expr(_kexpr)
    _tail.append(('MojoDict *', _pack_kwargs_dict(gen, _kw_pairs)))
    return _tail


def _lower_closure_call(gen, fname_raw: str, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    lifted   = f'{gen.current_func_name}_{fname_raw}'
    env_var  = gen._closure_envs[fname_raw]
    ret_type = gen.func_return_types.get(lifted, 'int64_t')
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    # Pad missing positional args with the closure's own declared
    # defaults (`def _inject(iterator=iterator, suffix=suffix): ...`
    # called bare as `_inject()`) -- see the defaults registration in
    # the closure-scan pass (Pass 3) for why nested closures need
    # their own entry here rather than sharing the top-level
    # free-function one.
    # `len(env_var) > 0`, not a bare `if env_var`: a NON-capturing nested
    # closure has `_closure_envs[name] == ''`, and an empty C string is a
    # non-null pointer -> truthy in the self-hosted backend, so a bare
    # check wrongly prepended an empty env arg (`outer_inner (, x)`).
    _has_env = len(env_var) > 0
    _ci_here = (gen._all_closures.get(gen.current_func_name, {}) or {}).get(fname_raw)
    if _ci_here is not None:
        arg_pairs = _bind_closure_kwargs(gen, _ci_here, node, arg_pairs)
        arg_pairs = _pack_closure_star_slots(gen, _ci_here, node, arg_pairs)
    fname_c  = gimple_ctypes._safe_name(lifted)
    if _has_env:
        # No slice inside the f-string: the self-hosted f-string parser
        # reads `[1:]` as a format spec and mis-parses the interpolation.
        env_base = env_var[1:]
        env_type = gen.func_param_types.get(lifted, [f"{env_base} *" if '_env_' in env_var else 'void *'])[0]
        full_arg_pairs = [(env_type, env_var)] + arg_pairs
    else:
        full_arg_pairs = arg_pairs
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        return gen._void_call(fname_c, full_arg_pairs)
    t = gen._call_expr(ret_type, fname_c, full_arg_pairs)
    # A lifted CLOSURE whose `return`s — or whose RETURNED LOCAL — produce
    # containers of MORE THAN ONE kind has a box for its return slot, exactly
    # as a free function does: `emit_stmts._gen_stmt_ReturnStmt` records it in
    # `gen._multi_kind_return_funcs` under `gen.current_func_name`, and inside
    # the closure's own body that IS the `lifted` name computed on this
    # function's first line. Without this the caller reads the box as
    # whichever kind `_actual_types` happened to record (whose default is
    # `MojoList *`), so `print(consume(flag))` formats the box's own ADDRESS
    # where CPython prints `{'a': 1}` — silent, exit 0.
    #
    # `_lower_named_call` has carried this marking since the free-function
    # case was fixed; a closure call is the same statement about a different
    # callee spelling, so it gets the same lines rather than the inference
    # being re-derived here. Deliberately ONLY the boxed-container marking and
    # not the `_return_elem_types`/`_actual_types` pair that precedes it there:
    # an element type is meaningless across container kinds, which is why
    # `_lower_named_call` declines to record one on this arm either.
    if gimple_ctypes.TypeLattice.is_int_word(ret_type) and lifted in gen._multi_kind_return_funcs:
        gen._word_mark_boxed_container(t)
    return ret_type, t


def _ast_child_nodes(value, out: list) -> None:
    """APPEND to `out` the AST nodes directly reachable from ONE field value: a
    node, or the nodes inside a list / tuple / dict of them.

    All three containers have to be opened, not just `list`:
    `CallExpr.kwargs` and `DictExpr.pairs` are lists of 2-TUPLES
    (`[('x', <expr>)]`, `[(<key>, <value>)]`) and `FunctionDef.param_defaults`
    is a dict of name -> default expression. A walk that only descended
    `list` pushed the tuples themselves and stopped.

    Appends to a caller-supplied list rather than yielding, because this file
    is in the subset the self-hosted compiler lowers and that subset has no
    generators (see CLAUDE.md / test_selfhost.py)."""
    # `not value` as well as `is None`: a field a node does not have comes back
    # from the compiled `getattr(n, name, None)` as the NULL word, which is not
    # the boxed `None` the identity test knows. It was pushed as a node, its 50
    # field reads each answered NULL again and pushed 50 more, and the stack
    # grew exponentially until the machine ran out of memory (any lambda: the
    # `key=` of `sorted`/`.sort()`). Every falsy value is a leaf or an empty
    # container with nothing to append, so nothing a Python run pushes is lost.
    if value is None or not value or isinstance(value, (str, bytes, int, float)):
        return
    if isinstance(value, (list, tuple)):
        for _x in value:
            _ast_child_nodes(_x, out)
        return
    if isinstance(value, dict):
        for _x in value.values():
            _ast_child_nodes(_x, out)
        return
    out.append(value)


def _ast_walk(body) -> list:
    """Every AST node under `body`, as a list. A local, structural walk: the
    lambda-capture check below only needs IdentExpr/AssignStmt/ForStmt/
    VarDecl/NamedExpr shapes, and reuses this file's existing node imports
    rather than the middle-tier walkers (whose results are self-hosted-boxed
    and would cost more than they explain here).

    The attribute list below is the WHOLE set of child-node fields on the
    parser's AST dataclasses, not the subset that happened to be needed
    first. It has to be: an unlisted field is an UNDER-approximation of what
    the lambda body reads, and this walk feeds the capture list directly, so
    a name the body needs is a name the closure does not get — the env struct
    comes out without it and the body reads a hard
    `(int64_t)0; /* ct param or undeclared: p */` instead, which is a silent
    wrong answer at exit 0. Measured, one omission at a time, every one of
    these a name the body really does read:

      - `condition` (a TernaryExpr's test) — `lambda k: d[k] if p else 0`,
        the shape “CODEGEN: a captured `char *` local reads as falsey inside the closure body” reports
        as "a captured string reads falsey". It read as 0 because it was
        never captured at all; the truthiness coercion was never involved.
      - `index` — `lambda k: d[p]`, a captured name used as a subscript key.
      - `pairs` — `lambda: {'k': s}`. The list said `key`/`val`, which no
        AST node has had for a while, so a dict literal's value half was
        invisible; a lambda whose only capture was inside a dict literal got
        NO env struct at all.
      - `operands`, `start`, `stop`, `step`, `kwargs`, `generators`,
        `iterable`, and the statement-shaped `handlers`/`finally_body`
        (the list said `handler`/`finalbody`, singular).

    `mojo/middle/types.py`'s `_used_idents_node` is the same question with
    the same answer for a nested `def` — it is complete, which is why
    `discover_closures` never saw any of this — and it is NOT used here
    because it cannot also report which names the body BINDS, which is the
    other half of this walk. `str`/`bytes`/`int`/`float` leaves are skipped
    by the isinstance tests below, so a name that is also a scalar is free.
    """
    # A lambda's `body` is a single EXPRESSION, not a statement list, so
    # normalize before walking.
    #
    # A LIST of the nodes, not a generator: this file is in the self-host
    # closure, where a generator's frame is not something the compiled
    # compiler drives (the self-host subset has no generators), and the walk
    # came back EMPTY there -- every lambda the stage2 binary lifted captured
    # nothing, so `lambda: compile_to_gimple(mojo_src, ...)` read its
    # captures as 0. Same nodes, same order as the generator gave.
    #
    # And every container is opened by `_ast_child_nodes`, the one helper that
    # knows the shapes (list, tuple, dict). This walk used to open them itself
    # with `for x in n` over a popped node, and in the compiled compiler the
    # stack's element type came out `char *` (its first `append` was a loop
    # variable over the untyped `body`), so `isinstance(n, (list, tuple))`
    # folded to False, `isinstance(x, str)` to True, no child was ever pushed,
    # and the walk returned the root alone.
    out: list = []
    stack: list = []
    _ast_child_nodes(body, stack)
    while len(stack) > 0:
        n: object = stack.pop()
        out.append(n)
        for _attr in _AST_CHILD_FIELDS:
            _ast_child_nodes(getattr(n, _attr, None), stack)
    return out

# Every child-node field on the parser's AST dataclasses (`fire_compiler.py`),
# as one table. `_ast_walk`'s attribute list was hand-grown and had drifted
# from this: `key`/`val` are not fields any more (DictExpr carries `pairs`),
# `handler`/`finalbody` are `handlers`/`finally_body`, and six fields that DO
# exist were never in it. One named table, checked against the dataclasses,
# is what keeps the next new node field from having to be remembered here.
_AST_CHILD_FIELDS = (
    'args', 'body', 'cases', 'captures', 'clauses', 'comptime_params',
    'condition', 'conditions', 'decorators', 'element', 'elements', 'elifs',
    'else_body', 'else_val', 'exc_type', 'expr', 'extra', 'fields', 'finally_body',
    'func', 'generators', 'guard', 'handlers', 'index', 'items', 'iterable',
    'key', 'kwargs', 'kwonly', 'left', 'methods', 'names', 'obj', 'operand',
    'operands', 'pairs', 'params', 'param_convs', 'param_defaults',
    'param_types', 'patterns', 'return_type', 'right', 'start', 'step', 'stop',
    'subject', 'target', 'targets', 'then_body', 'then_val', 'types',
    'value',
)


def _bound_names(gen) -> set:
    """Names that are NOT enclosing locals: module globals, plus everything
    reachable as a builtin/attribute rather than a bare identifier."""
    out = set(getattr(gen, '_global_var_types', {}) or {})
    out |= set(getattr(gen, 'func_return_types', {}) or {})
    out |= set(getattr(gen, 'struct_field_types', {}) or {})
    out |= set(getattr(gen, 'imported_symbols', {}) or {})
    out |= set(getattr(gen, '_class_attrs', {}) or {})
    return out


def _lambda_site(node) -> str:
    _l = getattr(node, 'line', None)
    return f"line {_l}" if _l else "an unknown line"


def _boxed_capture_applies(gen, name: str) -> bool:
    """True when `name` is a local of the enclosing function that is heap-boxed
    for a by-reference closure capture, and is not itself a capture. A
    PREDICATE, not an Optional return: the self-hosted binary reads
    `x is not None` on an Optional result as true for a miss, so callers test
    this and only then ask `_boxed_capture_source` (see that docstring)."""
    if name not in gen._boxed_mut_locals:
        return False
    if name in gen._captures:
        return False
    return True


def _boxed_capture_source(gen, name: str, field_ctype: str) -> tuple[str, str]:
    """(C type, C value) to store for capturing `name`, when `name` is a
    local of the ENCLOSING function that is heap-boxed because a nested
    closure captures it by reference (`gen._boxed_mut_locals`), else None.

    Such a local is declared as a POINTER to its box (`int64_t * k`), so its
    C type in `var_types` is the box's type, not its value's. Reading the
    value is `*k` (the pointee type); the box itself is `k` (the pointer
    type). The field's C type decides which one the env needs: a by-VALUE
    field (`int64_t k`) takes the value, a by-REFERENCE field (`int64_t *
    k`) takes the box. Callers that took `var_types[name]` as the source
    type for either one emitted a pointer-typed temp holding a dereferenced
    integer, which `-fgimple` rejects at the store (`assignment to 'int64_t
    *' from 'int64_t'`, from `def outer(): k = 5; def inc(c): nonlocal k
    ...; def get(c): return k + c`, where `get` only reads the cell `inc`
    mutates).

    The value text is a register temp for the by-value case: a store of
    `*k` straight into an env field would be a memory-to-memory assignment,
    which GIMPLE does not allow."""
    # Only valid when `_boxed_capture_applies(gen, name)`. It used to return
    # None for a name that is not boxed and every caller tested `is not None`;
    # on the self-hosted path that test is true for a miss, so the caller
    # unpacked a non-tuple (TypeError: object is not iterable on
    # module_loader.py). The test is the predicate above now.
    _pointee = gen._boxed_mut_locals[name]
    _box = gen._cname(name)
    if gimple_ctypes.TypeLattice.ends_in_star(_as_str(field_ctype)):
        return f'{_pointee} *', _box
    return _pointee, gen._new_val(_pointee, f'*{_box}')


def _env_field_value(gen, name: str, field_ctype: str,
                     src_text: str = None, src_ctype: str = None) -> str:
    """The value to STORE into a closure env's `name` field, coerced to the
    FIELD's declared ctype. One implementation, because the two env-fill
    loops (the variadic lambda's and the closing lambda's) plus each one's
    default-argument arm each hand-rolled the coercion, and each got it
    differently right.

    The bug this replaces: every site hard-coded `(int64_t)` for the scalar
    case, with `double` the only exception spelled out. So a capture whose
    field is `int` -- `int s;`, from `s = 9` in the enclosing scope -- was
    stored as `_t4 = (int64_t)s; _env->s = _t4;`, and `-fgimple` rejects a
    GIMPLE assignment whose RHS is not already the assigned variable's exact
    type: a hard `non-trivial conversion in 'var_decl'` BUILD FAILURE for the
    whole program, out of `def outer(): s = 9; return (lambda: s)`. `char` and
    `_Bool` fields fail the same way.

    The FIELD's ctype is the destination because the field's declaration is
    what the struct says, and `ci.captures` (which
    `gimple_ctypes._env_field_ctype` reads, and which the typedef is built
    from) is where it comes from. The SOURCE is the local's own declared type,
    read LIVE here rather than from the list `_lower_LambdaExpr` snapshotted
    while scanning for captures: this store is emitted after `gen.var_types`
    has been restored to the enclosing function's, and the typedef before it,
    so the two can otherwise disagree about the same field.

    A POINTER field on its own says nothing about what belongs in it: a
    by-VALUE capture of a pointer wants the local's VALUE, and a by-REFERENCE
    capture wants its ADDRESS. The local's OWN C type is the only thing that
    tells them apart -- a third behaviour ("always coerce", "always take the
    address") is wrong in one of the two, and both were real:
    `sorted(d, key=lambda k: d[k])` (a by-VALUE `MojoDict *` capture stored as
    `&d`, so the body read the first 8 bytes of the local's own address) and
    benchmarks/memory/bench_heap_parallel's `{mut checksum}` (a scalar name
    coerced against an `int64_t *` temp).

    `src_text`/`src_ctype` are for a capture whose value is a default
    ARGUMENT expression evaluated here (`lambda e, self=self: ...`), where
    there is no local to read a type from and `lower_expr` has already
    produced one."""
    _ft = _as_str(field_ctype)
    if src_text is not None:
        return gen._coerce_to_type(_as_str(src_ctype or 'int64_t'), _ft, src_text)
    if name in gen._captures and gen._env_param:
        # The value is not a local of THIS function but a field of its own
        # closure env: a lambda inside a nested `def` that reads a name the
        # `def` captured from ITS enclosing scope (`def outer(): n = 2; def
        # inner(y): g = lambda z: z + n`). Storing the bare name copied an
        # identifier with no declaration in this C function (`'n' undeclared`
        # to gcc). Read it the way the body does, through the env, so the
        # lambda receives the captured value.
        _cap_t, _cap_v = gen.lower_expr(gimple_ctypes.IdentExpr(name=name))
        if _as_str(_cap_t) == _ft:
            return _cap_v
        return gen._coerce_to_type(_as_str(_cap_t), _ft, _cap_v)
    if _boxed_capture_applies(gen, name):
        _boxed = _boxed_capture_source(gen, name, _ft)
        return gen._coerce_to_type(_boxed[0], _ft, _boxed[1])
    if gimple_ctypes.TypeLattice.ends_in_star(_ft):
        _local_t = _as_str(_elem_name(gen.var_types.get(name, 'int64_t')))
        if gimple_ctypes.TypeLattice.ends_in_star(_local_t):
            return gen._coerce_to_type(_local_t, _ft, name)
        box = gen._new_temp(_ft)
        build.assign(gen, f'{box}', f'({_ft}) &{name}')
        return box
    _src_t = _as_str(_elem_name(gen.var_types.get(name, 'int64_t')))
    if _src_t == _ft:
        return name
    return gen._coerce_to_type(_src_t, _ft, name)



def _append_value_is_text(gen, node) -> bool:
    """Does `node` lower to a `char *` even though `_quick_type` cannot say so?

    `_quick_type` answers a best-effort C type WITHOUT evaluating, and it does
    not know the two shapes whose result is a string by their own lowering:
    `type(x).__name__` (a MemberExpr over the `type` builtin) and the string
    builtins. `seen.append(type(x).__name__)` therefore looked like an int64_t
    append to the capture seed (funcs/34)."""
    if (isinstance(node, gimple_ctypes.MemberExpr)
            and _as_str(node.member) == '__name__'
            and isinstance(node.obj, gimple_ctypes.CallExpr)
            and isinstance(node.obj.func, gimple_ctypes.IdentExpr)
            and _as_str(node.obj.func.name) == 'type'):
        return True
    if (isinstance(node, gimple_ctypes.CallExpr)
            and isinstance(node.func, gimple_ctypes.IdentExpr)
            and _as_str(node.func.name) in ('str', 'repr', 'chr', 'hex', 'oct', 'bin')
            and not gen._locally_binds_name(_as_str(node.func.name))):
        return True
    return False


def _seed_captured_append_kinds(gen, lam_node) -> None:
    """Record the ELEMENT kind a lambda's `capture.append(<value>)` gives a
    captured list, on the ENCLOSING function's record.

    A captured `seen = []` is built by the enclosing function and appended by
    the lifted lambda. The lifted body is emitted AFTER the enclosing
    function (gen_module flushes `_lambda_parts` later), so the append's own
    `_elem_put` lands too late to choose the enclosing `print(seen)`'s repr —
    which used the empty literal's `int64_t` DEFAULT and printed the appended
    strings' addresses (`mojo_repr_list_ints`, funcs/34). The kind is a
    compile-time fact about the lambda's source, so it is read here, at the
    point the enclosing function still has time to use it.

    Only a capture whose recorded element type is the empty-literal default
    is updated: a list that already has positive evidence (`[1, 2]`, an
    appended int) keeps it, so this cannot turn a real int list into a str
    one. Only the two kinds with no int64_t spelling need the record."""
    if getattr(gen, '_env_param', ''):
        # We are INSIDE a lifted closure ourselves: the names belong to this
        # body's own scope, whose records are already the right ones.
        return
    for _n in gimple_exprtypes._walk_ast([lam_node.body]):
        if not (isinstance(_n, gimple_ctypes.CallExpr)
                and isinstance(_n.func, gimple_ctypes.MemberExpr)
                and _as_str(_n.func.member) == 'append'
                and isinstance(_n.func.obj, gimple_ctypes.IdentExpr)
                and getattr(_n, 'args', None)):
            continue
        _cap = _as_str(_n.func.obj.name)
        _cur = gimple_ctypes._elem_name(gen._elem_types.get(_cap))
        if _cur not in (None, '', 'int64_t', 'int'):
            continue
        _an = _n.args[0]
        _vt = _as_str(gen._quick_type(_an) or '')
        if (gimple_ctypes.TypeLattice.is_cstr(_vt)
                or _append_value_is_text(gen, _an)):
            _elem_put(gen, _cap, 'char *')
        elif gimple_ctypes.TypeLattice.is_double(_vt):
            _elem_put(gen, _cap, 'double')


def _lower_LambdaExpr(gen, node) -> tuple:
    """Lift a lambda expression to a top-level C function.

    Returns a (void *, static_ptr_name) pair so the lambda can be passed
    as a function pointer.  The actual body is accumulated in
    self._lambda_parts and flushed by gen_module into func_parts.
    """
    # A capturing lambda whose local never escapes is beta-reduced at its
    # call sites (see _lower_inlined_lambda_call), so it must NOT also be
    # lifted: the lifted pass would emit the same body a second time, as a
    # top-level function naming variables that do not exist in it.
    # Check the STAMP, not the map: the map is rebuilt per function and
    # cleared whenever a lifted closure calls `_reset_func`, so a lambda
    # lowered after that point would see an empty map even though the scan
    # already classified it. The stamp is set on the node once, at the
    # enclosing function's `_reset_func`, and persists.
    # A captured `acc = []` the lambda appends to (see the helper's own note).
    _seed_captured_append_kinds(gen, node)
    _bl = getattr(node, '_bound_local', None)
    if _bl:
        # Record the reduction under the LOCAL's name. The call site reads
        # this map rather than re-scanning, because by the time a call is
        # lowered `gen._cur_func_body` may belong to some other function: a
        # lifted closure calls `_reset_func` too, and a re-scan then sees
        # the closure's body instead of the enclosing one's. Recording at
        # the assignment is scope-correct by construction — that is
        # definitionally the enclosing function's own statement — and the
        # map is cleared at the real per-function entry points.
        _inl = getattr(gen, '_inlined_lambdas', None)
        if _inl is None:
            _inl = {}
            gen._inlined_lambdas = _inl
        _inl[_bl] = node
        return 'int64_t', gen._new_val('int64_t', '0')

    # A capturing lambda we could NOT reduce — because its local escapes, is
    # rebound, or it declares *args/**kwargs — still lifts to a top-level
    # function that does not contain the names it reads, and each such read
    # stubs to 0. That is a real remaining defect, and NOT fixed here.
    #
    # It was tempting to refuse these outright, as the generator and
    # nested-async paths do, but the escape analysis is new and static, and
    # the blast radius is not: it fires on real, CENTRAL stdlib modules —
    # importlib/util.py (8 sites, including the LazyLoader
    # `lambda *args, **kwargs: cls(loader(*args, **kwargs))` this bug doc
    # names), functools.py (4), enum.py (3). Refusing those would trade a
    # silently-wrong value inside an otherwise-compiling module for a module
    # that stops compiling, on the strength of a false positive in a
    # same-day heuristic. Not a good trade.
    #
    # So: land the unconditional win (an ordinary capturing lambda called
    # through its local is now inlined and CORRECT, verified below) and
    # record the rest as the remaining work, with the corpus instances named
    # so whoever extends this to the env-struct path starts from evidence
    # rather than a search. See
    # the (since-fixed) compiled-generator lambda-expression bug.

    outer_ctx = gen.current_func_name or 'root'
    gen._lambda_counter += 1
    # Qualify with the module when there is one. `_lambda_counter` is PER GEN,
    # and a flattened do_imports/link compile spins up one temp_gen per inlined
    # module, each starting at 0 — so two modules that both lift a lambda from
    # a same-named enclosing function (`_comptime_conforms_to_pred` in
    # emit_calls.py and emit_stmts.py) produced the SAME
    # `_comptime_conforms_to_pred_lambda_1` and gcc rejected the second as a
    # redefinition. Same `_mod_id` rule as the `main` renaming just below
    # (empty module name -> no prefix, so a standalone compile's
    # `f_lambda_1` is unchanged).
    _lmod = gen.module_name.replace('.', '_').replace('-', '_') if gen.module_name else ''
    lifted_name = (f'{_lmod}_{outer_ctx}_lambda_{gen._lambda_counter}'
                   if _lmod else f'{outer_ctx}_lambda_{gen._lambda_counter}')

    # Build a synthetic FunctionDef whose body is `return <lambda.body>`
    # The synthetic statements carry the lambda's own line: the lifted body is
    # emitted into its own C function, and its lines are numbered from these.
    syn_body = [gimple_ctypes.ReturnStmt(value=node.body, line=node.line, col=node.col)]
    # ...except for `print(...)`, the one STATEMENT-level builtin reachable
    # from a lambda's expression body. `print`'s separators and its trailing
    # newline live ONLY in `gen._gen_print`, which the statement dispatcher
    # (`_gen_stmt_ExprStmt`) is the sole route into; a lambda body wrapped in
    # `ReturnStmt` is an expression, so the generic call path took it instead
    # and every lambda print came out with no `' '` between arguments and no
    # line ending — `lambda: print("A")` three times over printed `ABC` on one
    # line for CPython's `A\nB\nC\n`, exit 0.
    #
    # The value of a `print` call is `None` in Python, and the lambda returns
    # its body's value, so the honest lowering is "do the statement, then
    # return None" rather than a `return` of the (never observed) print
    # result. `_gen_print`'s own per-argument ladder also replaces the
    # generic path's `mojo_str_from_int` coercion, which is what printed a
    # lambda's `int64_t` string parameter as a raw pointer decimal.
    if (isinstance(node.body, gimple_ctypes.CallExpr)
            and isinstance(node.body.func, gimple_ctypes.IdentExpr)
            and gen._ident_call_name(node.body.func) == 'print'):
        syn_body = [gimple_ctypes.ExprStmt(value=node.body, line=node.line, col=node.col),
                    gimple_ctypes.ReturnStmt(value=gimple_ctypes.NoneLiteral(), line=node.line, col=node.col)]
    # Lambda params are (pname, default_value) not (pname, type_ann).
    # Strip defaults so _gen_lifted_closure doesn't try to resolve them as types.
    # Plain unpack loop, NOT `[(p, None) for p, _ in node.params]` — a
    # comprehension's target unpack over a `list[tuple[str, str]]` boxes
    # both slots to int64_t self-hosted.
    syn_params = []
    for _pn, _pt in node.params:
        syn_params.append((_pn, None))
    syn_def  = gimple_ctypes.FunctionDef(
        name=lifted_name,
        params=syn_params,
        return_type=None,
        body=syn_body,
    )
    # Which parameters the body only ever asks the KIND of (`isinstance(x, T)`,
    # `type(x)`). A call through an ordinary def boxes those at the call site
    # (`_box_param_call_args`), but a lambda is not in `_param_box_names` — it
    # has no FunctionDef in the module — so the answer is stamped on the NODE
    # and `_lower_fnptr_call_value` reads it for this reference (funcs/17's
    # `filter(lambda x: isinstance(x, int), vals)`).
    try:
        _kt = ginf.param_kind_test_names(gen, syn_def)
    except Exception:
        _kt = set()
    if _kt:
        node._kind_tested_params = _kt

    # Infer param types from captures + existing var_types context.
    # `node.params` elements are (pname, default_value_AST_or_None) —
    # NOT (pname, type_ann) — so the `pname` branch below only ever
    # fires for a default-less param; a defaulted param's second
    # element is an expression node (never `None`), so it always
    # skipped this loop entirely. That silently missed the standard
    # tkinter-callback idiom `lambda e, self=self: ...` (bind an
    # outer-scope value into the lambda without a real closure) —
    # including the common `lambda e, w=window: ...` shape where the
    # default's identifier differs from the param name — so a
    # captured struct-pointer param like `self` never got its real
    # ctype recorded here and fell back to a generic `int64_t` default
    # a few lines down in `_gen_lifted_closure`, while the forward
    # declaration built from THIS list (a few lines below) kept
    # whatever `pname` itself resolved to. Two lambdas differing only
    # in whether their default-bound param happened to coincide with
    # `pname` could each end up with a mismatched decl-vs-definition
    # ctype for the same lifted name, a "conflicting types" hard
    # error (real repro: Tools/unittestgui/unittestgui.py's
    # `errorListbox.bind("<Double-1>", lambda e, self=self: self.
    # showSelectedError())`).
    # Only an EXPLICIT default binds an outer value (`lambda e, self=self: ...`,
    # the tkinter idiom). The old `default is None and pname in var_types`
    # fallback treated ANY parameter that happened to share a name with a
    # visible variable as a capture — and a call site that types the callee's
    # parameters before lowering the call (map/filter/sorted keys bind the
    # element variable to the lambda's param name) makes that true for every
    # parameter. With the env-based capture below, such a param also got an
    # env FIELD it never read, and the body then emitted `_env->v` against a
    # struct with no such member ("'main_lambda_1_env' has no member named
    # 'v'"). A real default is the only thing that can capture here.
    #
    # ...and only while no call site of this lambda SUPPLIES the parameter. The
    # env field holds the default, so it and an argument at a call site name
    # the same thing, and the env read wins inside the lifted body because that
    # is what `gen._captures` resolves the name to: the default silently
    # overrides the value the program actually passed. Measured on this tree,
    # both silent and at exit 0:
    #
    #     lambda x=n, *a: x + a[0]   e(0, 5)   CPython 5   compiled 8   (n + n)
    #     lambda x, y=n, z=10: ...    e(4)      CPython 17  compiled 135
    #
    # recorded in the commit "A lambda's declared defaults reach the call,
    # and the two refusals are gone". The
    # `lambda e, self=self:` idiom this loop exists for is untouched by the
    # guard: its parameter is never supplied — that is what the idiom means
    # — so the capture stands and the env still carries the outer value.
    #
    # The unsupplied parameters with a NON-identifier default (`z=10` above)
    # are the other half of that doc's second row and are still wrong: nothing
    # pads them at the call, which is why the doc is kept rather than deleted.
    _supplied_params = _gld.params_supplied_at_calls(gen, node)
    captures = []
    for pname, default in node.params:
        if pname in _supplied_params:
            continue
        if isinstance(default, gimple_ctypes.IdentExpr) and default.name in gen.var_types:
            captures.append((pname, _elem_name(gen.var_types[default.name])))

    # A lambda's own parameter is physically `int64_t` whatever it is handed
    # (`_gen_lifted_closure`'s definition types an unannotated one that way,
    # and the `mojo_fnptr_call_N` convention widens every argument to
    # `int64_t` to pass it), so a string handed to one arrives as its pointer
    # bits with nothing recorded anywhere -- and `print(x)` in the body then
    # fell through to the generic `%ld` arm and printed the ADDRESS.
    #
    # The evidence is collected HERE because this is the only point at which
    # it exists: the enclosing scope's AST is still in hand
    # (`gen._cur_func_body`), and the lambda's own body has not been lowered
    # yet. A module-level pass cannot do it -- a lambda is lifted here, at
    # emission time, which is AFTER every call site of it was emitted -- and
    # deferring it to the call site is impossible for the same reason.
    #
    # Positive evidence only, the same rule the module pass's equivalent
    # collector follows (`expr_provably_str`: a str literal, or a `%`/`+`
    # chain with one). Silence means silence; nothing is inferred from the
    # body, and NO C SIGNATURE changes -- the slot stays `int64_t` and the
    # consumer asks the runtime's discriminator
    # (`_is_may_hold_str_param` -> `mojo_cstr_or_int_str`), whose documented
    # bound is the bound the whole `_int64_may_hold_str` table already
    # accepts.
    _may_str: set = set()
    _caller = getattr(gen, 'current_func_name', '') or ''
    _local = _gld.bound_local_name(gen, node)
    _cbody = getattr(gen, '_cur_func_body', None)
    if _cbody and _local and _local != '?':
        _lpns = _gld._param_names(node)
        _nparams = len(node.params)
        for _cn in _gld._walk_body(_cbody):
            if (not isinstance(_cn, gimple_ctypes.CallExpr)
                    or not isinstance(_cn.func, gimple_ctypes.IdentExpr)
                    or _as_str(_cn.func.name) != _local):
                continue
            # Index-walks, not an `enumerate` unpack: a two-element for-target
            # unpack boxes both slots on the self-hosted path, which is why the
            # file's own `_lower_fnptr_call_value` comment says to index
            # `_ap[0]` / `_ap[1]` instead of unpacking them.
            _cargs = _cn.args or []
            for _cai in range(len(_cargs)):
                if _cai >= _nparams:
                    break
                if _cai >= len(_lpns):
                    break
                if gimple_exprtypes.expr_provably_str(_cargs[_cai]):
                    _may_str.add(_lpns[_cai])
    if _may_str:
        _mi = getattr(gen, '_int64_may_hold_str', None)
        if _mi is None:
            _mi = {}
            gen._int64_may_hold_str = _mi
        # Named local, not a chained `setdefault(...).update(...)`: the
        # intermediate has no static type self-hosted (the `_scalar_obs`
        # loop in module_gen.py splits its own out for this reason).
        _mset = _mi.setdefault(lifted_name, set())
        _mset.update(_may_str)

    # A lambda that reads an ENCLOSING FUNCTION'S LOCAL cannot be lifted to a
    # top-level C function as-is: there is no env to read it from, and the
    # bare-function-pointer calling convention (`mojo_fnptr_call_N`, which is
    # also what `map`/`filter`/`sorted(key=)` use) has nowhere to put one.
    # It used to be emitted anyway, with the local read as a hard 0:
    #     d = {"a": 1}
    #     f = lambda k: d[k]
    #     print(f("a"))          ->  0
    # so the program ran and produced a WRONG answer. Refuse instead, so the
    # module falls back to interpreting from source and the answer is right
    # (the same trade every other unsupported shape makes here).
    #
    # Module GLOBALS are not a capture — a lifted lambda reads those through
    # `_root_globals` and works — so they are excluded, as are the lambda's
    # own params/bindings and anything reachable only through a default
    # argument (`lambda e, self=self: ...`, the existing capture form).
    _bound = set()
    for _pn, _pd in node.params:
        _bound.add(_pn)
    for _n2 in _ast_walk(node.body):
        if isinstance(_n2, gimple_ctypes.AssignStmt) and isinstance(_n2.target, gimple_ctypes.IdentExpr):
            _bound.add(_n2.target.name)
        elif type(_n2).__name__ == 'ForStmt':
            _tg = getattr(_n2, 'target', None)
            for _tv in (_tg if isinstance(_tg, list) else [_tg]):
                if isinstance(_tv, gimple_ctypes.IdentExpr):
                    _bound.add(_tv.name)
        elif isinstance(_n2, gimple_ctypes.VarDecl):
            _bound.add(_n2.name)
        elif type(_n2).__name__ == 'NamedExpr':
            _bound.add(_n2.target.name)
    _captured = []
    for _n2 in _ast_walk(node.body):
        if isinstance(_n2, gimple_ctypes.IdentExpr):
            _nm = _n2.name
            if _nm in _bound or _nm in _bound_names(gen):
                continue
            if _nm in gen.var_types and _nm not in gen._global_var_types:
                if _nm not in _captured:
                    _captured.append(_nm)
    # Real captures. A lambda that reads the enclosing function's locals
    # cannot be a bare function pointer — the values have nowhere to live in
    # a code address — so it becomes a MojoBoundMethod: the lifted function
    # takes a heap env as its FIRST parameter (the same "self, then N
    # ordinary args" shape every compiled struct method and
    # mojo_bound_method_call_N already use) and the value materialized at the
    # reference site is `mojo_bound_method_new(fn, env)`. Every call site
    # already routes through mojo_fnptr_call_N, which dispatches on the
    # callee, so a closing lambda works anywhere a plain one does — as a
    # map/filter/sorted callable, called directly, or handed to code this
    # compiler never saw.
    #
    # It used to be emitted with every capture read as a hard 0:
    #     def cached(...):
    #         return cas.get_or_build_text(key, ext,
    #             lambda: compile_to_gimple(mojo_src, do_imports, filename), cache)
    # built the WRONG artifact from a null source. That stayed latent only
    # because the self-hosted binary compiles uncached and never calls the
    # builder.
    _capture_types = []
    for _cn in _captured:
        _ct = _elem_name(gen.var_types.get(_cn, 'int64_t'))
        if (gimple_ctypes.TypeLattice.is_number_scalar(_ct)
                or gimple_ctypes.TypeLattice.is_char(_ct)
                or gimple_ctypes.TypeLattice.ends_in_star(_ct)):
            _capture_types.append((_cn, _ct))
        else:
            _capture_types.append((_cn, 'int64_t'))
    # The env must have a field for EVERY name the body reads through it, and
    # `_gen_lifted_closure` sets `gen._captures` from the whole `ci.captures`
    # — which includes the default-argument captures (`lambda k, d=d: d[k]`).
    # Emitting fields for the implicit captures alone left the body reading
    # `_env->d` against a struct without one. So the env covers both, and the
    # materialization site fills both (a default's value is its own default
    # expression, evaluated where the lambda is referenced).
    _env_fields = [(pn, ct) for pn, ct in captures] + _capture_types
    _seen_f = set()
    _env_fields = [(n, c) for n, c in _env_fields if not (n in _seen_f or _seen_f.add(n))]
    _env_struct = f'{lifted_name}_env' if _env_fields else ''

    ci = gimple_solvers.ClosureInfo(
        lifted_name=lifted_name,
        env_struct=_env_struct,
        captures=_env_fields,
        inner_def=syn_def,
    )
    # The CALL SITE's parameter types, when it had them: `map`/`filter`/
    # `sorted(key=)` bind each element to the lambda's own param name
    # before lowering the call (`_bind_callable_element_param`), and that
    # binding is a real fact about the value — unlike a same-named variable
    # that merely happens to be visible, it cannot be wrong about this
    # lambda. The lifted body resolves its parameters usage-based
    # (`_gen_lifted_closure` -> `_infer_param_types`), so without this a
    # lambda whose body carries no evidence of its own came out `int64_t`
    # whatever the call site knew. `sorted(names, key=lambda s: k3(s))` over
    # a module-level list of strings is the measured case: each key came out
    # `mojo_str_from_int(<address>) + "!"`, so every key was a distinct
    # decimal of a distinct address and the sort returned the INPUT order.
    # See CODEGEN_sorted_key_of_runtime_built_strings_sorts_by_address.
    ci.call_site_param_types = getattr(node, '_call_site_param_types', None) or {}
    # Register return type and param types now so call sites resolve correctly
    ret_type = gen._infer_return_type(syn_body)
    try:
        if getattr(node, 'return_type', None):
            try:
                rt = gen._resolve_type(node.return_type)
                if rt:
                    ret_type = rt
            except Exception:
                pass
    except Exception:
        pass
    gen.func_return_types[lifted_name] = ret_type
    param_ctypes = []
    seen_lambda_varargs = False
    _panns = getattr(node, 'param_types', None) or []
    for _pi, (pname, ptype) in enumerate(node.params):
        # A lambda's own *args/**kwargs
        if pname.startswith('**'):
            param_ctypes.append('MojoDict *')
            continue
        elif pname.startswith('*'):
            if not seen_lambda_varargs:
                param_ctypes.append('MojoList *')
                seen_lambda_varargs = True
            else:
                param_ctypes.append('int64_t')
            continue
        # Try to use explicit param type annotation
        if _pi < len(_panns) and _panns[_pi]:
            try:
                pct = gen._resolve_type(_panns[_pi])
                if pct:
                    param_ctypes.append(pct)
                    continue
            except Exception:
                pass
        # Lambda params: second element is default value (AST node), not a type annotation.
        if pname in gen.var_types:
            param_ctypes.append(_elem_name(gen.var_types[pname]))
        else:
            param_ctypes.append('int64_t')
    gen.func_param_types[lifted_name] = param_ctypes

    # Generate the lifted function body and queue for emission.
    #
    # `_gen_lifted_closure` runs `_reset_func` for the lambda's own body, IN
    # THE MIDDLE of the enclosing function, so every per-function table is
    # the parent's and must come back intact: the C body and its counters,
    # `var_types`, `_c_names` (a shadowed C keyword's rename -- losing it
    # changed the SPELLING of the parent's own local, `elab_intu._mentions`'s
    # `close`), the callable-value maps (`d['j'] = lambda: 1` then
    # `d['j']()`), the container element/pair tables (`sorted(d.items(),
    # key=lambda kv: kv[1])` lost the pair record of the list it sorted), ...
    # This was a hand-kept list of ~20 names that had to agree "name for name"
    # with `_reset_func`'s ~70 and did not. `save_func_state` is generated
    # from `_reset_func`'s own list, and test_gimple.py holds the two together.
    _parent_state = ginf.save_func_state(gen)
    saved_closure_envs = dict(gen._closure_envs)
    # The lambda body starts with no callable-value knowledge of its own
    # (`_reset_func` would empty these too; done here, ahead of the env
    # computation below, which must not see the parent's).
    gen._callable_ret_types = {}
    gen._container_callable_ret = {}

    # Expose outer closure info so the lambda body can resolve calls to parent
    # nested functions (e.g. compile_one_object) via their lifted C names with
    # a null env pointer (safe at link time; runtime env is unavailable in lambda).
    outer_closures_for_lambda = {}
    outer_all_closures = gen._all_closures.get(outer_ctx, {})
    for _inner_n, _env_v in saved_closure_envs.items():
        _outer_ci = outer_all_closures.get(_inner_n)
        if _outer_ci:
            outer_closures_for_lambda[_inner_n] = _outer_ci
    gen._lambda_outer_closures = outer_closures_for_lambda

    body_code = gen._gen_lifted_closure(ci)
    gen._lambda_outer_closures = {}

    if _env_struct:
        # Built from `ci.captures` AFTER the body was generated, not from the
        # list computed up front, and unioned with the read set scanned out
        # of that body below: it is `ci.captures` that becomes
        # `gen._captures`, i.e. what the body reads as `_env-><name>`, and a
        # struct built from a shorter list compiles fine until the body
        # references a member the struct does not have. The definition is
        # emitted ahead of the forward declaration, so the typedef still
        # precedes both in the output.
        # The definitive read set is the generated body itself: with an env
        # present, `_lower_IdentExpr` emits `_env-><name>` for every name it
        # could not resolve locally, so the body names exactly the fields the
        # struct must have. Deriving them from the emitted text (rather than
        # from ci.captures or gen._captures, which are the SEED and neither
        # covers what the lowering went on to read) is what keeps the struct
        # and the body in agreement — a struct missing a field the body reads
        # is a hard "'X_env' has no member named 'Y'", and the names involved
        # are ordinary enclosing locals (`gcc`, `workdir`, `module_name`) plus
        # the genexp induction variables and whatever the C++ paths resolve
        # for themselves.
        # A plain scan, not `import re as _re; _re.findall(...)`: the compiled
        # compiler lowers no call through a function-local regex alias, so it
        # raised `re.findall: module 're' is not compiled into this binary`.
        _read = set()
        _bc = _as_str(body_code) if body_code else ''
        _bcn = len(_bc)
        _k = _bc.find('_env->')
        while _k >= 0:
            _s = _k + 6
            _e = _s
            if _s < _bcn and not ('0' <= _bc[_s] <= '9'):
                while _e < _bcn and gimple_ctypes._c_ident_char(_bc[_e]):
                    _e += 1
            if _e > _s:
                _read.add(_bc[_s:_e])
            _k = _bc.find('_env->', _e)
        _final = []
        _seen_c = set()
        # …unioned with the two seeding sources, because not every lifted
        # lambda's body lands in `body_code`: the C++ emitters (async units,
        # for/zip-longest) emit theirs into their own text, and for those the
        # body scan sees nothing while `gen._captures`/`ci.captures` do.
        for _src in (getattr(gen, '_captures', None) or {},
                     getattr(ci, 'captures', None) or []):
            # `gen._captures` is a dict, `ci.captures` a list of pairs.
            _read |= set(_src.keys()) if isinstance(_src, dict) else {n for n, _c in _src}
        _known = {n: c for n, c in _env_fields}
        _known.update({n: c for n, c in (getattr(ci, 'captures', None) or [])})
        _known.update(dict(getattr(gen, '_captures', None) or {}))
        for _cn in sorted(_read):
            if _cn in _seen_c:
                continue
            _seen_c.add(_cn)
            _ct = _known.get(_cn)
            if not (gimple_ctypes.TypeLattice.is_number_scalar(_ct)
                    or gimple_ctypes.TypeLattice.is_char(_ct)
                    or gimple_ctypes.TypeLattice.ends_in_star(_ct or '')):
                _ct = 'int64_t'
            _final.append((_cn, _ct))
        # Dedupe the typedef as a BLOCK, keyed by its closing line — never
        # per line. The per-line form silently DROPPED a field whose
        # declaration text an EARLIER lambda in the same enclosing function
        # had already contributed, because a field line
        # (`  int64_t _IL;`) says nothing about which struct it belongs to:
        # `_gen_stmt_ForStmt`'s `_neg1 = lambda: ... _IL(1)` emitted
        # `_gen_stmt_ForStmt_lambda_1_env`'s block with `  int64_t _IL;`, and
        # the very next lambda (`_minus1 = lambda e: _BO('-', e, _IL(1))`,
        # which reads BOTH `_BO` and `_IL` through the env) then found its
        # own `  int64_t _IL;` "already emitted" and skipped it — so its
        # struct came out with `_BO` only, while the body still emitted
        # `_env->_IL`, a hard "'_gen_stmt_ForStmt_lambda_2_env' has no
        # member named '_IL'". Same shape for
        # `_gen_cpp_generator_unit_lambda_1_env`'s `  GimpleGen * gen;`
        # starving `_gen_cpp_async_unit_lambda_2_env` (empty struct, body
        # reading `_env->gen`), and for
        # `_gen_for_zip_longest_lambda_1_env`'s `  int64_t p;` starving
        # lambda_2/lambda_3 (three identical-field structs, so the last two
        # came out EMPTY). A repeated capture is the NORMAL case — sibling
        # lambdas in one function overwhelmingly share the enclosing
        # locals — so the per-line guard dropped a field in almost every
        # multi-lambda function. `} <name>;` is unique per struct, so
        # testing the closing line keys the block correctly, and appending
        # all-or-nothing keeps a struct's fields contiguous (appending a
        # late field line after another struct's `};` would not compile
        # either).
        _env_typedef = ([f'typedef struct {_env_struct} {{']
                        + [f'  {_ct} {_cn};' for _cn, _ct in _final]
                        + [f'}} {_env_struct};'])
        if _env_typedef[-1] not in gen._elaborated_externs:
            for _line in _env_typedef:
                gen._elaborated_externs.append(_line)
            # A closing lambda's env is heap-allocated from a `__GIMPLE` body,
            # and `sizeof` is not a valid GIMPLE operand — so the size comes
            # from a plain-C accessor, defined HERE, next to the typedef it
            # needs and ahead of every body that allocates one. This env's
            # typedef is emitted into the preamble rather than by
            # gen_module's closure-typedef passes, so the accessor has to be
            # registered here too or the beta-reduced/inlined form
            # (`_inlined_lambdas`, the shape that inlines the lambda body into
            # the enclosing function) calls an undefined helper.
            # See GimpleGen._c_sizeof_helper / _c_helper_def.
            _env_h = gen._c_sizeof_helper(_env_struct)
            _env_hd = gen._c_helper_def(_env_h)
            if _env_hd:
                gen._elaborated_externs.append(_env_hd)
                gen._elaborated_externs.append('')

    ginf.restore_func_state(gen, _parent_state)

    gen._lambda_parts.append(body_code)
    gen._lambda_parts.append('')

    # Forward declaration so the preamble's static pointer initialiser can
    # reference the function before its definition appears in the output.
    # Param names must have their `*`/`**` prefix stripped here too (bare
    # `args`/`kwargs`, matching _gen_lifted_closure's real definition) —
    # left raw, `MojoList * *args` parses in C as `args: MojoList **`
    # (an extra, unintended level of pointer-ness from the literal `*`
    # character surviving into the declared NAME), a second, subtler
    # "conflicting types" mismatch beyond the ctype-only bug fixed above.
    params_str = ', '.join(
        f'{ct} {pn.lstrip("*")}' for ct, (pn, _) in zip(param_ctypes, node.params)
    ) or 'void'
    if _env_struct:
        # The env leads, matching both `_gen_lifted_closure`'s real
        # definition and the "self, then N ordinary args" convention
        # mojo_bound_method_call_N calls through.
        params_str = f'{_env_struct} * _env' + (', ' + params_str if not gimple_ctypes.TypeLattice.is_void(params_str) else '')
    # Mirror the DEFINITION's own parameter resolution, which
    # `_gen_lifted_closure` caches in `ci.inferred_params` for precisely this
    # purpose. `param_ctypes` above is an INDEPENDENT computation, and the two
    # can disagree whenever a call site has typed the callee's parameters
    # before lowering the call — `sorted(d, key=lambda k: d[k])` binds the
    # dict's `char *` key element to the lambda's parameter, so the
    # declaration said `char * k` while the definition inferred `int64_t`,
    # and GCC rejected the pair as conflicting types.
    _inferred = getattr(ci, 'inferred_params', None)
    if _inferred:
        _mirrored = []
        for _pn, _ in node.params:
            _bare = _pn.lstrip('*')
            _ct = _inferred.get(_pn) or _inferred.get(_bare)
            if not _ct:
                continue
            # A `*args`/`**kwargs` parameter is emitted under its BARE name
            # by _gen_lifted_closure's own `pname.startswith('*')` branches
            # (only the plain-parameter branch runs it through
            # _param_safe_name), so mirror that exactly — renaming one side
            # and not the other is a "conflicting types" error.
            _safe = _bare if _pn.startswith('*') else gen._param_safe_name(_bare)
            _mirrored.append(f'{_ct} {_safe}')
        if _mirrored:
            params_str = ', '.join(_mirrored)
            if _env_struct:
                params_str = f'{_env_struct} * _env, ' + params_str
    # Re-read the return type from func_return_types instead of the
    # `ret_type` local computed above (BEFORE the body was generated):
    # `_gen_lifted_closure` (just above) independently re-infers the
    # real return type from the SAME body and overwrites `func_return_
    # types[lifted_name]` with its own answer (gimple_codegen.py's
    # `self.func_return_types[ci.lifted_name] = ret_type` inside
    # `_gen_lifted_closure`) — and the two inference calls can DISAGREE
    # (different `self` context/state at each call site: this one runs
    # before any capture/var_types seeding for the lifted function,
    # `_gen_lifted_closure`'s runs after). Using the stale early value
    # here produced a forward declaration with the WRONG return type,
    # invisible until the struct-method `_lambda_parts`-flush fix above
    # started actually emitting the (correct) definition next to it —
    # confirmed via Lib/zipfile/__init__.py's `ZipFile.open`'s `lambda:
    # self._writing`: forward-declared `_Bool ZipFile_open_lambda_1
    # (void)` (this function's own early, pre-body-gen guess) but
    # DEFINED `int64_t ZipFile_open_lambda_1 (void)` (the real,
    # post-body-gen answer) — a hard "conflicting types" error.
    ret_type = gen.func_return_types.get(lifted_name, ret_type)
    fwd_decl = f'{ret_type} {lifted_name} ({params_str});'
    if fwd_decl not in gen._elaborated_externs:
        gen._elaborated_externs.append(fwd_decl)
    # The closing-lambda reference site builds a `mojo_bound_method_new(fn,
    # env)`, and casting the function designator is not a valid GIMPLE
    # operand, so it goes through a plain-C accessor — defined HERE, after the
    # forward declaration above (which is what makes the name declared at this
    # point in the file) and before every body that takes its address.
    # See GimpleGen._c_fnaddr_helper / _c_helper_def.
    _fa_h = gen._c_fnaddr_helper(lifted_name)
    _fa_hd = gen._c_helper_def(_fa_h)
    if _fa_hd:
        gen._elaborated_externs.append(_fa_hd)
        gen._elaborated_externs.append('')
    if lifted_name not in gen.func_return_types:
        gen.func_return_types[lifted_name] = ret_type

    # A VARIADIC lambda's value is a MojoVarargFn, not a bare function
    # pointer. `mojo_fnptr_call_N` picks its runtime helper by the number of
    # arguments written at the call and passes them positionally as
    # scalars; a `lambda *a: ...` callee instead wants them packed into a
    # `MojoList *` (and `**kwargs` into a `MojoDict *`), which the value now
    # records so the runtime can do that packing. Before this, the callee
    # received the first argument as the integer 4 where a `MojoList *` was
    # wanted and dereferenced address 4 — a SIGSEGV, not a wrong value.
    # (see runtime/fire_runtime.h's "Variadic callables" comment)
    # `kind` mirrors the lifted C parameter list `_gen_lifted_closure` builds
    # from the same `node.params` order: 0 = `*args`, 1 = `*args, **kwargs`,
    # 2 = `**kwargs` alone. `n_fixed` counts the ORDINARY parameters
    # declared before the first starred one — the callee takes those as
    # scalars, so they must not be packed.
    _n_fixed = 0
    _kind = -1
    for _pn, _ in node.params:
        if _pn.startswith('**'):
            _kind = 1 if _kind == 0 else 2
        elif _pn.startswith('*'):
            if _kind < 0:
                _kind = 0
        elif _kind < 0:
            _n_fixed += 1
    if _kind >= 0:
        if _n_fixed > 4:
            # mojo_vararg_call_N passes at most four leading scalars through
            # un-packed, so a callee wanting more would be handed the wrong
            # arguments. Refuse loudly rather than emit that: the backend's
            # RuntimeError makes the module fall back to interpreting from
            # source, which is right. (`lambda a, b, c, d, e, *rest: ...` —
            # five ordinary parameters ahead of a `*args` — is not a shape
            # real code writes; `lambda a, b, c, d, *rest: ...` works.)
            raise RuntimeError(
                f"a lambda with {_n_fixed} ordinary parameters before its "
                f"*args is not supported (at most 4)")
        # Materialize the env exactly as the closing-lambda path below does;
        # a variadic lambda that ALSO captures is the same `self, then the
        # real parameters` convention, just with the tail packed.
        _env_void = gen._new_val('void *', '(void *)0')
        if _env_struct:
            _vp = gen._new_temp('void *')
            _sz = gen._new_temp('int64_t')
            # `sizeof(S)` and a bare `(void *)f` are both invalid GIMPLE
            # operands (see GimpleGen._c_sizeof_helper / _c_fnaddr_helper),
            # which is why the closing-lambda path a few lines below reaches
            # both through tiny `static` accessors the body calls. Same two
            # helpers here; this path previously spelled both out inline and
            # so failed to compile only when its lambda was referenced from a
            # `__GIMPLE`-tagged body.
            gen._rt_into(_sz, f"{gen._c_sizeof_helper(_env_struct)}", [])
            gen._rt_into(_vp, 'malloc', [_sz])
            _envp = gen._new_temp(f'{_env_struct} *')
            build.assign(gen, f'{_envp}', f'({_env_struct} *) {_vp}')
            _default_src = {pn: dv for pn, dv in node.params if dv is not None}
            for _cn, _ct in _env_fields:
                _src = _default_src.get(_cn)
                if _src is not None:
                    _st, _sv = gen.lower_expr(_src)
                    _cv = _env_field_value(gen, _cn, _ct, _sv, _st)
                else:
                    _cv = _env_field_value(gen, _cn, _ct)
                build.assign(gen, f'{_envp}->{_cn}', f'{_cv}')
            _env_void = gen._cast('void *', _envp)
        _fnv = gen._new_temp('void *')
        gen._rt_into(_fnv, f"{gen._c_fnaddr_helper(lifted_name)}", [])
        _nfv = gen._new_val('int64_t', str(_n_fixed))
        _kdv = gen._new_val('int64_t', str(_kind))
        _hsv = gen._new_val('int64_t', str(1 if _env_struct else 0))
        # The three counts go through `_new_val` as real temps, NOT as
        # parenthesized literals. A parenthesized sub-expression is not a
        # legal GIMPLE operand, so `(0)` here is a hard parse failure — but
        # only inside a `__GIMPLE`-tagged body, which is why it went
        # unnoticed: a `lambda *a: ...` referenced from an ordinary top-level
        # or free function compiled fine (GCC lowers plain C to GIMPLE
        # itself) and the same lambda inside a struct method or a nested
        # `def` died with "expected expression before '(' token" and
        # "invalid argument to gimple call". `_new_val`'s own cast handling
        # is what makes `(int64_t)0` safe as a STATEMENT; an argument slot is
        # where a cast is not.
        _vf = gen._call_expr('MojoVarargFn *', 'mojo_vararg_fn_new',
                             [('void *', _fnv), ('void *', _env_void),
                              ('int64_t', _nfv),
                              ('int64_t', _kdv),
                              ('int64_t', _hsv)])
        # NOT in `_funcptr_builtins_needed`: the bare static function-pointer
        # form has the wrong signature for this shape, same as the env case.
        _vft = gen._cast('void *', _vf)
        # The same return-type record the static and closing arms make just
        # below: the variadic value is a different carrier, not a different
        # callee, so a call through it must narrow its box back the same way
        # (`e = lambda *a: False; print(e())` printed `0`).
        gen._callable_ret_types[_vft] = ret_type
        gen._func_value_names[_vft] = '<lambda>'
        return 'void *', _vft

    if not _env_struct:
        gen._funcptr_builtins_needed.add(lifted_name)
        static_name = f'_funcptr_{lifted_name}'
        t = gen._new_val('void *', static_name)
        # The VALUE's real return type, so a later call through it does not
        # lose it. `mojo_fnptr_call_N` is the homogenized `int64_t`
        # convention — that IS the right thing for the box it hands back —
        # but the CALLEE is the one that knows the type, and a `_Bool`, a
        # `double` or a `char *` returned that way came back widened:
        # `e = lambda: False; print(e())` printed `0` and
        # `e = lambda: "hi"; print(e())` printed the pointer decimal. The
        # lifted function's own declared return type is right here
        # (`ret_type` is re-read from `func_return_types` just above for
        # exactly this reason), so record it against the value and let
        # `_lower_fnptr_call_value` narrow the result through.
        gen._callable_ret_types[t] = ret_type
        gen._func_value_names[t] = '<lambda>'
        return 'void *', t

    # A closing lambda's value: a heap env holding the captured values,
    # wrapped in the bound method that re-supplies it as the leading
    # argument. NOT registered in `_funcptr_builtins_needed` — the bare
    # static function-pointer form is wrong for this shape (its signature
    # now leads with the env), and nothing needs it.
    _vp = gen._new_temp('void *')
    _envp = gen._new_temp(f'{_env_struct} *')
    # The size comes from a non-GIMPLE accessor, and likewise the function
    # address below: `sizeof(S)` and `(void *)f` are both invalid GIMPLE
    # operands ("expected expression before 'sizeof'", "invalid operand in
    # unary operation"), so they are reached through tiny `static` accessors
    # the body calls. See GimpleGen._c_sizeof_helper / _c_fnaddr_helper.
    _sz = gen._new_temp('int64_t')
    gen._rt_into(_sz, f"{gen._c_sizeof_helper(_env_struct)}", [])
    gen._rt_into(_vp, 'malloc', [_sz])
    build.assign(gen, f'{_envp}', f'({_env_struct} *) {_vp}')
    # Which names come from a default argument (value = that expression at
    # this reference site) rather than from an enclosing local (value = the
    # variable).
    _default_src = {pn: dv for pn, dv in node.params if dv is not None}
    # `_env_field_value` -- whose docstring carries the pointer branch's
    # reasoning and the two real programs that pinned it.
    for _cn, _ct in _env_fields:
        _src = _default_src.get(_cn)
        if _src is not None:
            _st, _sv = gen.lower_expr(_src)
            _cv = _env_field_value(gen, _cn, _ct, _sv, _st)
        else:
            _cv = _env_field_value(gen, _cn, _ct)
        build.assign(gen, f'{_envp}->{_cn}', f'{_cv}')
    _fnv = gen._new_temp('void *')
    gen._rt_into(_fnv, f"{gen._c_fnaddr_helper(lifted_name)}", [])
    _bm = gen._call_expr('MojoBoundMethod *', 'mojo_bound_method_new',
                        [('void *', _fnv), ('void *', gen._new_val('void *', _envp))])
    _val = gen._cast('void *', _bm)
    # Same reason as the non-capturing case just above: a call through this
    # value goes through the homogenized `int64_t` helper, so the return
    # type has to travel with the value or it is lost.
    gen._callable_ret_types[_val] = ret_type
    # This value, and the `_envp` it carries, are one allocation unit: the env
    # is the `malloc` one instruction above and nothing else holds either half.
    # Marked so the ownership machinery can free the pair with
    # `mojo_closure_free` when the binding this lands in provably cannot
    # escape (ownership_destruct.lambda_value_owned) — a captured lambda is
    # otherwise a `malloc(sizeof env)` plus a `malloc(sizeof MojoBoundMethod)`
    # plus a `_reg_bound_method` entry per creation, ~74 B/iteration measured
    # over 100k and 400k iterations. The value MARKED is the one RETURNED (it
    # is `_tN = (void *) _tM`, a different temp from the `_call_expr`'s), since
    # that is what a declaration's `_decl_rhs_val` records.
    gen._closure_vals.add(_val)
    gen._func_value_names[_val] = '<lambda>'
    return 'void *', _val


def _lower_async_closure_construct(gen, key: tuple, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Construct (never run the body of) a nested async closure — see
    _async_closure_api's registration in gen_module and this call
    site's caller in _lower_call. Returns (handle_expr, value_ctype);
    the caller decides whether consuming that handle as a value is
    allowed (only when gimple_ctypes.TypeLattice.is_void(value_ctype) — see the caller)."""
    api = gen._async_closure_api[key]
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    for cap_name, cap_ctype in api['captures']:
        arg_pairs.append(gen.lower_expr(gimple_ctypes.IdentExpr(name=cap_name)))
    handle = gen._call_expr('MojoAsync *', f"{api['base']}_start", arg_pairs)
    return handle, api['value_ctype']


def _emit_asyncio_run_drive(gen, base: str, vct: str, arg_pairs: list) -> tuple[str, str]:
    """`asyncio.run(f(...))`'s real drive-to-completion sequence for
    ANY compiled-async-coroutine API sharing the `_start`/`_value`/
    `_destroy`/`_translate_pending_exc` shape (self._async_api's
    top-level functions AND self._async_closure_api's nested async
    closures/functions alike) — construct via `_start`, schedule +
    run Step A's scheduler to completion, translate any pending
    exception (Step E's own convention — see _gen_cpp_async_unit's
    promise exc/exc_pending fields), then read back the value (skipped
    for a genuinely void-returning coroutine, matching device_
    context.mojo's own wrapper closures — a `void` GIMPLE local is
    invalid C) and destroy the frame. Factored out of _lower_call's
    `asyncio.run(...)` branch so the nested-async-closure case (test_
    asyncrt.mojo's `asyncio.run(test_asyncrt_add[1](10))`) doesn't
    duplicate this same real sequence a second time."""
    handle = gen._call_expr('MojoAsync *', f"{base}_start", arg_pairs)
    gen._rt_void('mojo_async_schedule_ready', [handle])
    gen._rt_void('mojo_async_run_until_complete', [])
    gen._rt_void(f"{base}_translate_pending_exc", [handle])
    pending_t = gen._rt_call('int', 'mojo_exc_pending_get', [])
    bb_pending = gen._new_bb()
    bb_ok = gen._new_bb()
    gen._cond_goto(pending_t, bb_pending, bb_ok)
    gen._emit_label(bb_pending)
    gen._rt_void('mojo_exc_pending_set', ['0'])
    gen._rt_void(f"{base}_destroy", [handle])
    gen._rt_void('mojo_raise', [])
    gen._emit_label(bb_ok)
    if gimple_ctypes.TypeLattice.is_void(vct):
        gen._rt_void(f"{base}_destroy", [handle])
        return 'int64_t', gen._new_val('int64_t', '(int64_t)0')
    result = gen._rt_call(vct, f"{base}_value", [handle])
    gen._rt_void(f"{base}_destroy", [handle])
    return vct, result


def _lower_inlined_lambda_call(gen, lam, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Lower `f(args)` where `f` is a beta-reducible capturing lambda, by
    binding the lambda's parameters to the arguments as ordinary locals of
    the CURRENT scope and lowering its body expression right there.

    The parameters are declared and then un-declared around the body: a
    lambda's parameter names are its own scope, so leaving them in
    `var_types` would let a later statement in the enclosing function see
    a name that does not exist there. Restoring `var_types` (and only it)
    afterwards is what keeps the binding invisible."""
    pnames = _gld._param_names(lam)
    defaults = _gld._param_defaults(lam)
    saved = dict(gen.var_types)
    try:
        for i, pname in enumerate(pnames):
            if i < len(node.args):
                at, av = gen.lower_expr(node.args[i])
                gen._declare_var(pname, at)
                gen._safe_coerce_emit(at, at, av, gen._write_dest(pname))
            else:
                dv = defaults[i] if i < len(defaults) else None
                if dv is None:
                    continue
                dt, dvv = gen.lower_expr(dv)
                gen._declare_var(pname, dt)
                gen._safe_coerce_emit(dt, dt, dvv, gen._write_dest(pname))
        return gen.lower_expr(lam.body)
    finally:
        gen.var_types = saved


def _callee_is_fnptr_value(gen, fname_raw: str) -> bool:
    """True when a bare-name callee is a function VALUE to call through
    `mojo_fnptr_call_N`, not a C function to call by name.

    A local variable always is. A module-global holding a scalar box is too,
    unless the name is a known C function: a decorated `def` is rebound to a
    module global (`step = deco(step_undecorated)`), and calling it by bare
    name is a call to a symbol that does not exist. Both the expression and
    the statement call paths ask this, so a discarded `step(7)` at module
    scope and `print(step(7))` lower the same way."""
    _ctype = _elem_name(gen.var_types.get(fname_raw)) or gen._global_var_types.get(fname_raw, '')
    return (fname_raw in gen.var_types) or (
        (gimple_ctypes.TypeLattice.is_int_word_or_voidp(_ctype) or gimple_ctypes.TypeLattice.is_bool(_ctype))
        and fname_raw not in gen._mangled_funcs
        and fname_raw not in gen.func_return_types)


def _lower_fnptr_call(gen, fname_raw: str, var_ctype: str,
                      node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Emit a call through a function pointer stored in a local/captured variable.

    Uses mojo_fnptr_call_N() runtime helpers because __GIMPLE functions cannot
    cast-and-call in a single expression.  All args are widened to int64_t;
    the result is then narrowed to the expected return type.
    """
    # The arguments are lowered ONCE, by the value-based twin this delegates
    # to below (`_lower_fnptr_call_value`). Lowering them here as well
    # evaluated every argument TWICE: `return f(f(x))` called `f(x)` twice, a
    # discarded call plus the real one — `twice(lambda s: s + "!", "hi")`
    # printed "!!" and a side-effecting argument ran twice (funcs/31).
    # `n` was computed from that list and never used.
    # Load the raw function pointer value.
    # For captured vars, _lower_IdentExpr reads from _env->name.
    # For a module-level GLOBAL not shadowed by a same-named local (the
    # `fname_raw not in self.var_types` half of the caller's ctype
    # lookup — see _lower_call's `_global_var_types.get(...)` fallback,
    # added for BUG-2026-049), the raw Mojo name is NOT a valid C
    # identifier on its own: a global is stored in the `_root_globals`
    # struct (or a per-module globals struct — see `_global_to_module`),
    # not as a bare C variable, so `self._c_names.get(fname_raw,
    # fname_raw)` below would emit a reference to an undeclared local
    # named e.g. `_helper_add` instead of the real `_root_globals.
    # _helper_add` field. Route through the SAME general IdentExpr
    # lowering every other global read already uses (`_lower_IdentExpr`,
    # ~line 6521 "Module-level global variable") instead of
    # hand-rolling the field access here a second time.
    if fname_raw in gen._captures and gen._env_param:
        fp_type, fp_raw = gen.lower_expr(gimple_ctypes.IdentExpr(name=fname_raw))
    elif fname_raw in getattr(gen, '_boxed_mut_locals', {}):
        # A callable local BOXED by the by-reference capture machinery
        # (`_seed_mut_captured_local_types` -- a nested closure's `{mut}`
        # capture, or a class-capture fix's enclosing local): the C name is
        # the BOX, not the value. Calling the box address passed the address
        # of the box to `mojo_fnptr_call_N` and jumped into heap data (the
        # enclosing function printed its lines before the call and the
        # `print` of the result never ran). Route through the ordinary
        # IdentExpr lowering, whose boxed-local branch emits `*name`.
        fp_type, fp_raw = gen.lower_expr(gimple_ctypes.IdentExpr(name=fname_raw))
    elif fname_raw not in gen.var_types and fname_raw in gen._global_var_types:
        fp_type, fp_raw = gen.lower_expr(gimple_ctypes.IdentExpr(name=fname_raw))
    else:
        fp_raw = gen._c_names.get(fname_raw, fname_raw)
        fp_type = var_ctype
    ret_type = gen.func_return_types.get(fname_raw, 'int64_t')
    if gimple_ctypes.TypeLattice.is_word(ret_type):
        # A callable held in a MODULE GLOBAL. `_callable_ret_types` is keyed
        # by the VALUE (`_tN`, or a local's C name), and the value a global
        # callee reads back through is a fresh temp loaded out of
        # `_root_globals`, so the NAME is the only key that survives the box
        # — which is exactly why a `lambda: False` printed `0` at module
        # scope while the same lambda bound to a local printed `False`.
        # Both tables are consulted because they answer for different
        # scopes: `_global_callable_ret_types` is the module-global one and
        # never reset, while `_callable_ret_types` also carries this name
        # when `_reset_func` seeded it for a function that does not rebind
        # the global (`_toplevel` itself rebinds it, so it is excluded from
        # that seed by the usual shadowing rule and only the global table
        # can answer there).
        _grt = gen._global_callable_ret_types.get(fname_raw)
        if _grt is None:
            _grt = gen._callable_ret_types.get(fname_raw)
        if _grt is not None:
            ret_type = _grt
    # A libm call's C return type is a property of the C FUNCTION, not of
    # this module's inference: `sqrt` is `double sqrt(double)` whatever the
    # argument infers as. Without this the call was typed int64_t and the
    # double result was truncated on the way out — `sqrt(x) + exp(x) +
    # log(x)` at x=1.0 printed `3` where CPython prints 3.718281828459045.
    # Same table BUILTIN_VALUE_MAP's symbol entries come from, so the
    # symbol and its type cannot disagree.
    if fname_raw in gimple_ctypes._LIBM_FN_RETVALS and fname_raw not in gen.func_return_types:
        ret_type = gimple_ctypes._LIBM_FN_RETVALS[fname_raw]
    return gen._lower_fnptr_call_value(fp_type, fp_raw, node, ret_type)


def _pad_lambda_defaults(gen, node: gimple_ctypes.CallExpr,
                         arg_pairs: list) -> None:
    """Append the DEFAULTS of a local-bound lambda's unsupplied parameters to
    `arg_pairs`, in place.

    Python binds a declared default only when the argument is ABSENT, and a
    lambda's lifted C signature has no defaults to bind (they are stripped,
    because they are expressions rather than type annotations). So every
    parameter past the last supplied argument, and any parameter the call site
    left unbound by keyword, has to be filled from the lambda's own
    declaration at the call.

    Deliberately conservative in three directions, each for a stated reason:

      * a call that passes KEYWORDS routes to the `_kw_` runtime helper, whose
        signature is not "positional args then the callee's parameters", so
        this leaves it alone rather than guessing at that shape;
      * a `*args` / `**kwargs` parameter ends the padding — the variadic
        machinery already owns the tail, and a default is not expressible for
        either of them;
      * a parameter with no default and no argument stays absent, exactly as
        before. It is not padded with 0: this function fixes a value the
        source states, and inventing one for a source that states none would
        turn a visible failure into a silent answer.

    A parameter whose default is an IDENTIFIER bound in the enclosing scope
    (`lambda e, self=self: ...`, `lambda x=n: ...`) is the ONE case left to
    the lambda's ENV: `_lower_LambdaExpr` stores that value in the env struct
    under the parameter's name, so the lifted body reads it from there, and
    the env field and a call-site argument would name the same slot (the env
    read wins, silently overriding the value the program passed — the
    measured `lambda x=n, *a: x + a[0]` printed 8 for CPython's 5). Such a
    parameter is padded only while NO call site supplies it, which is what
    makes the idiom work. A default that is a LITERAL or any other expression
    is NOT captured, so it is padded at each call that omits it: without
    that, `power = lambda x, k=2: x ** k; power(3)` called a two-parameter C
    function with ONE argument and `k` took whatever the ABI left there
    (funcs/09 printed `-278600621316844415`).
    """
    if getattr(node, 'kwargs', None):
        return
    _callee = node.func
    if not isinstance(_callee, gimple_ctypes.IdentExpr):
        return
    _lam = _gld.lambda_bound_to(gen, _callee.name)
    if _lam is None:
        return
    _supplied = _gld.params_supplied_at_calls(gen, _lam)
    _n_pos = len(getattr(node, 'args', None) or [])
    _params = list(getattr(_lam, 'params', None) or [])
    if any(not isinstance(_pn, str) or _pn.startswith('*') for _pn, _ in _params):
        return
    # Which parameter slots this call CONTRIBUTES an argument for: supplied
    # positionally, or padded below. The C signature is positional, so a
    # skipped ENV parameter that precedes a contributing one still needs a
    # PLACEHOLDER here — `r_dup`'s `lambda x, y=n, z=10` called as `e(4)`
    # passed (4, 10) and `z`'s 10 landed in `y`'s slot (the body's env read
    # of `y` hid that, and `z` took garbage: a pointer printed for 17).
    _contributes = []
    for _i, (_pn0, _pd0) in enumerate(_params):
        if _i < _n_pos:
            _contributes.append(True)
            continue
        _cap0 = (isinstance(_pd0, gimple_ctypes.IdentExpr)
                 and _as_str(_pd0.name) in gen.var_types)
        if (_cap0 and _pn0 not in _supplied) or _pd0 is None:
            _contributes.append(False)
            continue
        _contributes.append(True)
    _idx = 0
    for _pi, (_pname, _pdefault) in enumerate(_params):
        _here = _idx < _n_pos
        _idx = _idx + 1
        if _here:
            # Supplied by THIS call, positionally.
            continue
        # An identifier default bound in the enclosing scope
        # (`lambda e, self=self: ...`) rides in the lambda's ENV, and the
        # lifted body reads it from there: padding it would only pass a
        # value nothing reads. Left to the env whenever no call site passes
        # it by name, exactly as before.
        if not _contributes[_pi]:
            if any(_contributes[_pi + 1:]):
                # Later parameters DO contribute: keep their positions by
                # passing a placeholder THIS slot's body never reads.
                arg_pairs.append(('int64_t', gen._new_val('int64_t', '(int64_t)0')))
            continue
        _dt, _dv = gen.lower_expr(_pdefault)
        if not gimple_ctypes.TypeLattice.is_word(_dt):
            _dv = gen._cast('int64_t', _dv)
        arg_pairs.append(('int64_t', _dv))


def _lower_fnptr_spread_call(gen, fp_type: str, fp_raw: str, node: gimple_ctypes.CallExpr,
                             ret_type: str = 'int64_t') -> tuple[str, str]:
    """A call through a function VALUE whose argument list has a `*x` / `**x`
    spread (`f(3, **kw)`, `g(*a)`): the arity-based `mojo_fnptr_call_N`
    convention cannot express it (the `**kw` dict used to travel as ONE
    positional word, so a callee's keyword parameter received the dict's
    address). The call is packed into a positional `MojoList *` and a keyword
    `MojoDict *` and dispatched by `mojo_dyn_call`, exactly as the C++-path
    twin (`cpp_core`, `mojo_args_extend_word` / `mojo_kwargs_merge_word`) does:
    a registered compiled generator binds by name, a variadic value binds the
    pair itself, a plain function pointer takes the words positionally.

    Argument order is preserved: a plain positional after a `*x` is appended
    after the spread's elements. A double travels as its bit pattern tagged as
    a double (`mojo_list_append_double_kinded` records the 'd' kind of THAT slot
    at run time, so it may sit before or after a `*` spread whose length is
    unknown here; `mojo_dict_set_double` for a keyword)."""
    if not gimple_ctypes.TypeLattice.is_voidp(fp_type):
        fp_void = gen._cast('void *', fp_raw)
    else:
        fp_void = fp_raw
    _a = gen._rt_call('MojoList *', 'mojo_list_new', [])
    _kw_spreads = []
    for _node_arg in node.args:
        _is_spread = isinstance(_node_arg, gimple_ctypes.UnaryOp) and _node_arg.op in ('*', '**')
        _t, _v = gen.lower_expr(_node_arg.operand if _is_spread else _node_arg)
        _t, _v = _as_str(_t), _as_str(_v)
        if _is_spread:
            _w = _v if gimple_ctypes.TypeLattice.is_word(_t) else gen._cast('int64_t', f"{_v}")
        else:
            _w = None
        if _is_spread and _node_arg.op == '*':
            gen._rt_void('mojo_args_extend_word', [_a, f"{_w}"])
        elif _is_spread:
            _kw_spreads.append(_w)
        elif gimple_ctypes.TypeLattice.is_double(_t):
            gen._rt_void('mojo_list_append_double_kinded', [f"{_a}", f"{_v}", "'i'"])
        else:
            _w = _v if gimple_ctypes.TypeLattice.is_word(_t) else gen._cast('int64_t', f"{_v}")
            gen._rt_void('mojo_list_append_int', [_a, f"{_w}"])
    _kw_pairs = {kn: gen.lower_expr(kv) for kn, kv in (getattr(node, 'kwargs', None) or [])}
    _k = gen._pack_kwargs_dict(_kw_pairs)
    for _w in _kw_spreads:
        gen._rt_void('mojo_kwargs_merge_word', [f"{_k}", f"{_w}"])
    if gimple_ctypes.TypeLattice.is_word(ret_type):
        ret_type = gen._callable_ret_types.get(fp_raw, ret_type)
    _fn = gen._cast('int64_t', f"{fp_void}")
    raw_t = gen._rt_call('int64_t', 'mojo_dyn_call', [_fn, _a, f"{_k}"])
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        return 'int', gen._new_val('int', '0')
    if gimple_ctypes.TypeLattice.is_word(ret_type):
        gen._word_mark_dyn(raw_t)
    return 'int64_t', raw_t


def _lower_fnptr_call_value(gen, fp_type: str, fp_raw: str, node: gimple_ctypes.CallExpr,
                            ret_type: str = 'int64_t') -> tuple[str, str]:
    """Emit a call through an already-lowered function-pointer VALUE
    (`fp_raw`, of C type `fp_type`), the value-based twin of
    _lower_fnptr_call (shared so an arbitrary callable VALUE — e.g. the
    result of a chained `factory()(5)` call expression — dispatches
    through the same mojo_fnptr_call_N runtime helpers).

    `ret_type` is the callee's declared C return type when the call site
    knows it. When it does not, `_callable_ret_types` is the second source:
    a callable VALUE carries its own return type from where it was
    materialized (see `_lower_LambdaExpr`), because the `int64_t` the
    homogenized helper hands back is a BOX, not the value's real type — so
    without it a `lambda: False` prints `0` and a `lambda: "hi"` prints its
    own pointer decimal. `_narrow_callable_result` is that one conversion."""
    if any(isinstance(_a, gimple_ctypes.UnaryOp) and _a.op in ('*', '**')
           for _a in node.args):
        return _lower_fnptr_spread_call(gen, fp_type, fp_raw, node, ret_type)
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    # A LAMBDA's declared defaults, applied here rather than in the env, is the
    # other half of the fix and the reason `_lower_LambdaExpr` strips them from
    # the lifted signature at all: a lifted function sees every declared
    # parameter as an ordinary one, so an argument the call site OMITS has to
    # be filled in by whoever knows the default — and this is that place.
    # Without it, `lambda x, y=n, z=10: x + y + z` called `e(4)` passed ONE
    # argument to a three-parameter C function and the two missing slots took
    # whatever the ABI left in the argument registers: `135` where CPython
    # prints `17`. `mojo_fnptr_call_N` cannot do this — it has no idea what a
    # given callable's defaults are, and a plain function pointer value does
    # not carry them either.
    #
    # Only a lambda BOUND TO A LOCAL in this function: that is the one callee
    # whose parameter list is still recoverable (`lambda_bound_to`). Anything
    # else is left exactly as it was, because "pad with zeros" would be a
    # guess.
    _pad_lambda_defaults(gen, node, arg_pairs)
    n = len(arg_pairs)
    # Cast to void * so the runtime helper receives a stable pointer type.
    if not gimple_ctypes.TypeLattice.is_voidp(fp_type):
        fp_void = gen._cast('void *', fp_raw)
    else:
        fp_void = fp_raw
    # Widen each arg to int64_t. Index the pair (`_ap[0]`/`_ap[1]`), don't
    # unpack it in the for-clause (`for at, av in arg_pairs`) — the
    # established boxing bug: a 2-tuple unpack re-boxes `av` to int64_t
    # even when it was a char*/pointer, and the erased value then landed
    # in `f'(int64_t){av}'` as a decimal address — confirmed via a real
    # --dump-full fire.py determinism diff at myinterpreter.py:1027's
    # `return func(interpreter, *args, **kwargs)`.
    # Which of THIS callee's parameters only ever ask the value's KIND
    # (`isinstance(x, T)` / `type(x)`) — stamped by `_lower_LambdaExpr`, and
    # resolvable here for a lambda the enclosing body binds to a local.
    _lam_node = None
    if isinstance(node.func, gimple_ctypes.LambdaExpr):
        _lam_node = node.func
    elif isinstance(node.func, gimple_ctypes.IdentExpr):
        try:
            _lam_node = _gld.lambda_bound_to(gen, _as_str(node.func.name))
        except Exception:
            _lam_node = None
    _kt_names = (set(getattr(_lam_node, '_kind_tested_params', ()) or ())
                 if _lam_node is not None else set())
    _kt_slots: set = set()
    if _kt_names:
        _psi = 0
        for _pn, _pd in (getattr(_lam_node, 'params', None) or []):
            if _as_str(_pn) in _kt_names:
                _kt_slots.add(_psi)
            _psi += 1
    # A FUNCTION-VALUE PARAMETER bound (at some call site) to a lambda whose
    # body only asks a value's KIND: the forwarding call must keep the tagged
    # word, because unboxing it is what made `type(x).__name__` say "int" for
    # a False that crossed `for_each`'s callback (funcs/34). See
    # `infra_infer.callback_kind_param_names`.
    _kind_fwd = (isinstance(node.func, gimple_ctypes.IdentExpr)
                 and _as_str(node.func.name)
                 in ((getattr(gen, '_param_callback_kind', None) or {}).get(
                     _as_str(gen.current_func_name)) or ()))
    _node_args = list(getattr(node, 'args', None) or [])
    _aligned = len(_node_args) == len(arg_pairs)
    widened = []
    for _ai in range(len(arg_pairs)):
        _ap = arg_pairs[_ai]
        at, av = _as_str(_ap[0]), _as_str(_ap[1])
        _anode = _node_args[_ai] if (_aligned and _ai < len(_node_args)) else None
        # Both special arms run BEFORE the C-type split below: `None` and a
        # bool LITERAL lower to the C type `int`, not the word, so a test on
        # `is_word(at)` never saw them (funcs/06's `is_zero(None)` was passed
        # as `mojo_unbox_plain(0)` and `x == 0` answered True).
        if _ai in _kt_slots:
            # The parameter asks the value's KIND, so it must NOT be unboxed:
            # a bare 0 is also the NULL/None word, so `isinstance(0, int)`
            # answered False for both the int 0 and False (funcs/17's filter).
            # A LITERAL int/bool/None has no address to preserve and is boxed
            # explicitly (the integer VALUE box, so a literal 0 keeps its
            # tag). Everything else passes through as it already is: a struct
            # instance is recognised by its own type tag, a str by the
            # string registry, a container by its registry — and boxing an
            # unknown word would tag a POINTER as an integer (`check(o)` over
            # a list of instances answered "unrelated", classes/26).
            _bw, _bt = av, at
            _is_lit = (_anode is not None
                       and (gen._is_none_literal(_anode)
                            or isinstance(_anode,
                                          (gimple_ctypes.BoolLiteral,
                                           gimple_ctypes.IntLiteral))))
            if _is_lit:
                _bw, _bt = ginf.box_word_value(gen, _anode, at, av,
                                               kind_word=True)
            elif gimple_ctypes.TypeLattice.is_double(at):
                _bw, _bt = ginf.box_word_value(gen, _anode, at, av)
            widened.append(gen._cast('int64_t', _bw))
            continue
        if (_anode is not None
                and (gen._is_none_literal(_anode)
                     or isinstance(_anode, gimple_ctypes.BoolLiteral))):
            # A None / bool LITERAL argument: its bare word is the integer 0,
            # so the BOX is the value — the callee's `x == 0` then answers
            # False for None and True for False.
            _bw, _bt = ginf.box_word_value(gen, _anode, at, av)
            widened.append(gen._cast('int64_t', _bw))
            continue
        if gimple_ctypes.TypeLattice.is_double(at):
            # A double has no int64_t spelling: the `mojo_unbox_plain((int64_t)
            # <double>)` below truncates it to the integer (funcs/06's
            # `concat(0, 0.5)` answered 0). The word functions dispatch on a
            # double BOX, which is how every other tagged word carries one.
            _bw, _bt = ginf.box_word_value(gen, _anode, at, av)
            widened.append(gen._cast('int64_t', _bw))
            continue
        if _kind_fwd:
            # Pass the tagged word through untouched (a bare word is its own
            # box here): the callee's body dispatches on the kind.
            widened.append(gen._cast('int64_t', av))
            continue
        if gimple_ctypes.TypeLattice.is_word(at):
            # The callee's C ABI is positional and typed, and the call site
            # cannot see it: a tagged word's BOX is not the value a
            # `char *`/int parameter wants. Both lanes fixed this shape; the
            # unbox is applied to EVERY word argument (identity for one that
            # is not a box), which is what the params lane measured for a
            # container element read out of a list, and it keeps a None box
            # (a kind test inside the callee) and a double box (no word
            # spelling) rather than flattening them.
            widened.append(gen._call_expr(
                'int64_t', 'mojo_fnptr_unbox_arg', [('int64_t', av)]))
        else:
            widened.append(gen._call_expr(
                'int64_t', 'mojo_unbox_plain',
                [('int64_t', gen._cast('int64_t', f"{av}"))]))
    # The callee's real return type: what the caller knew, else what the
    # callable VALUE carries from where it was materialized. Both must be
    # settled BEFORE the helper is chosen — the helper's own return type is
    # the whole point for a `double`.
    if gimple_ctypes.TypeLattice.is_word(ret_type):
        ret_type = gen._callable_ret_types.get(fp_raw, ret_type)
    # Emit the runtime-helper call; the helpers exist for 0..8 arguments.
    #
    # A call that WRITES KEYWORD ARGUMENTS goes through the `_kw_` twin,
    # which threads the (already packed) MojoDict through to a callee that
    # declares `**kwargs`. That is the variadic case: `lambda *a, **k: ...`
    # is a first-class value here, so a call site cannot know whether the
    # value it holds wants them — which is why the packing and the decision
    # both live in the runtime helper, not here. The `_kw_` helpers behave
    # IDENTICALLY to their non-`_kw_` twins for every other kind of callee
    # (the dict is dropped), so this changes nothing for a call whose callee
    # cannot use them.
    _kwargs = getattr(node, 'kwargs', None) or []
    if _kwargs:
        _kw_pairs = {kn: gen.lower_expr(kv) for kn, kv in _kwargs}
        _kw = gen._pack_kwargs_dict(_kw_pairs)
        helper = f'mojo_fnptr_call_kw_{min(n, 8)}'
        call_args = [fp_void, _kw] + widened[:8]
    else:
        helper = f'mojo_fnptr_call_{min(n, 8)}'
        call_args = [fp_void] + widened[:8]
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        # `void` still has to be CALLED, so it goes through the int64_t
        # helper and discards the result.
        gen._rt_void(helper, call_args)
        return 'int', gen._new_val('int', '0')
    if gimple_ctypes.TypeLattice.is_double(ret_type):
        # A `double`-returning callee cannot be called through the `int64_t`
        # helper at all — the value comes back in an SSE register the `int64_t`
        # return does not read, so what the caller got was whatever the ABI
        # happened to leave in the general-purpose one (measured:
        # `d = lambda: 1.5; print(d())` printed 2.1393696074e-314). This is the
        # `double` twin of the helper family, not a reinterpretation of its
        # result; a reinterpretation cannot work because the bits are not there
        # to reinterpret.
        #
        # KNOWN GAP, stated rather than hidden: the runtime defines
        # `mojo_fnptr_call_d0..d4` and no `_d` twin of the `_kw_` family, so a
        # call that both passes KEYWORDS and wants a double is emitted through
        # the `_d` twin with its positional arguments only — the packed dict is
        # not passed. Neither branch had a helper that could, and inventing one
        # here is a runtime change rather than a merge decision; the alternative
        # (narrowing the `int64_t` helper's result) is the silent wrong value
        # this arm exists to stop.
        t = gen._call_expr('double', f'mojo_fnptr_call_d{min(n, 4)}',
                           [('void *', fp_void)] + [('int64_t', w) for w in widened[:4]])
        return 'double', t
    raw_t = gen._rt_call('int64_t', helper, call_args)
    if gimple_ctypes.TypeLattice.is_bool(ret_type):
        # A callee this call site KNOWS returns a bool: `mojo_fpret` may have
        # boxed it (the runtime cannot tell a typed call site from a
        # forwarding one), and every consumer of a `_Bool` value here expects
        # the plain 0/1 word — the print arm CASTS it, so a box would read as
        # its non-null address and a False printed True (funcs/06, funcs/16,
        # funcs/17 regressed before this). Unbox, keeping the old contract.
        _unb = gen._rt_call('int64_t', 'mojo_box_int', [f"{raw_t}"])
        return '_Bool', gen._cast('_Bool', _unb)
    if gimple_ctypes.TypeLattice.is_word(ret_type):
        if _as_str(fp_raw) in getattr(gen, '_callable_tagged', ()):
            # Stage 5c: the callee's lifted body returns a scalar beside None,
            # so the word is a tagged box (None on one path), not an unknown
            # plain word.
            gen._word_mark_boxed(raw_t)
            gen._word_mark_tagged(raw_t)
        else:
            gen._word_mark_dyn(raw_t)   # nothing says what the callee returns: a word of unknown kind
    # Calling a HIGHER-ORDER PARAMETER whose declared default is a compiled
    # generator of this compile (`def walk_tree(root, *, walk=_walk_tree)`
    # — Tools/c-analyzer/c_common/fsutil.py's whole idiom, and the shape
    # `the (since-fixed) c_common/fsutil.py compile failure` names as
    # "the real blocker is invoking a kw-only parameter as a callee"). The
    # returned box IS a `MojoGenerator *`; recording that, plus the default
    # generator's api on this temp, is exactly what a DIRECT generator
    # call records (`_emit_generator_start_call` / the `_fn_returns_generator`
    # arm of `_emit_named_call`), so `for f in walk(root):` / `yield from
    # walk(root)` take `_gen_for_generator_iter`'s ordinary drive path
    # instead of the `mojo_unsupported_iter` zero-iteration stub they hit
    # before.
    #
    # `fp_raw` is the local's own lowered name (a parameter, here), so the
    # api is keyed by it; `_lower_fnptr_call` loads a global/captured
    # callable through the IdentExpr path instead, in which case there is
    # no parameter default to consult and nothing is recorded.
    # The ordinary-function sibling of the arm below: a parameter whose
    # declared default names a plain top-level function of this compile
    # (`def apply_to(items, _f=upper)`) returns that function's real type,
    # so `_lower_fnptr_call_N`'s box is read as the `char *` / `MojoList *` it
    # actually holds. Consulted for the same reason and at the same point:
    # the helper's own return type is what every consumer below dispatches
    # on, and `int64_t` is the box, not the value.
    _cpt = (getattr(gen, '_callable_param_ret_types', None) or {}).get(fp_raw)
    if _cpt and gimple_ctypes.TypeLattice.is_word(ret_type):
        if gimple_ctypes.TypeLattice.is_double(_cpt):
            return 'double', gen._cast('double', raw_t)
        if not gimple_ctypes.TypeLattice.is_void(_cpt):
            return _cpt, gen._cast(_cpt, raw_t)
    _cap_api = (getattr(gen, '_callable_param_gen_api', None) or {}).get(fp_raw)
    if _cap_api is not None:
        _gen_t = gen._cast('MojoGenerator *', raw_t)
        gen._actual_types[_gen_t] = 'MojoGenerator *'
        gen._generator_var_api[_gen_t] = _cap_api
        # The call returned a freshly constructed generator: own it, so a
        # direct consumer of this result destroys it after draining (see
        # _generator_value_owned).
        gen._generator_value_owned[_gen_t] = True
        return 'MojoGenerator *', _gen_t
    if gimple_ctypes.TypeLattice.is_int_word(ret_type):
        return ret_type, raw_t
    # Narrow back to declared return type.
    t = gen._cast(ret_type, raw_t)
    return ret_type, t


def _annotated_call_slots(gen, operand):
    """The `-> tuple[...]` per-slot types of the callee `operand` calls (a
    free function `f(...)` or a method `obj.m(...)` on a struct-typed
    receiver), or None. See funcs_shared.record_annotated_tuple_slots."""
    if not isinstance(operand, gimple_ctypes.CallExpr):
        return None
    fn = operand.func
    if isinstance(fn, gimple_ctypes.IdentExpr):
        return gen._return_ann_slot_types.get(_as_str(fn.name))
    if isinstance(fn, gimple_ctypes.MemberExpr):
        rt = _as_str(gen._quick_type(fn.obj))
        if gimple_ctypes.TypeLattice.ends_in_star(rt):
            sname = rt[:-2].strip()
            return gen._return_ann_slot_types.get(sname + '_' + _as_str(fn.member))
    return None


def _box_escaping_dict_slot_read(gen, enode, vtype: str, v: str) -> tuple[str, str]:
    """Box a `d[k]` read whose runtime kind lives on the slot so the kind
    survives when the value escapes this frame (return, call argument, etc.).
    Only values of unknown static kind are boxed; a statically-typed read
    (or a non-slot-read) is returned unchanged."""
    if not gimple_ctypes.TypeLattice.is_int_word(vtype):
        return vtype, v
    _dsr = getattr(gen, '_dict_slot_reads', None)
    if not _dsr:
        return vtype, v
    _hit = _dsr.get(v)
    if _hit is None and enode is not None and isinstance(enode, gimple_ctypes.IdentExpr):
        _hit = _dsr.get(_as_str(enode.name))
    if _hit is None:
        return vtype, v
    _dv, _kv, _kk = _hit
    if _kk == 'str':
        v = gen._call_expr('int64_t', 'mojo_dict_slot_boxed',
                           [('MojoDict *', _dv), ('char *', _kv)])
    elif _kk == 'bytes':
        v = gen._call_expr('int64_t', 'mojo_dict_slot_boxed_bytes',
                           [('MojoDict *', _dv), ('MojoBytes *', _kv)])
    elif _kk == 'none':
        v = gen._call_expr('int64_t', 'mojo_dict_slot_boxed_none',
                           [('MojoDict *', _dv)])
    else:
        return vtype, v
    # Record as boxed so kind-aware consumers can see it via _dict_slot_reads
    # (the dict kind is stored per-key, not in _tagged_word_vals). Do NOT add
    # to _tagged_word_vals: that set is for tagged generator words only and
    # falsely triggers MIXED_NAME_NON_INT64_REFUSAL when a dict read name is
    # later rebound to a non-int64 C type.
    return 'int64_t', v


def _truthy_operand(e):
    """`bool(A or B)` / `bool(A and B)` asks only for TRUTHINESS, never for the
    selected operand, so it is `bool(A) or bool(B)` (`and` likewise) -- the same
    answer and the same short-circuit, with every operand lowered on its own
    terms. Lowering the `or` first made a value of the two operands' joined C
    type, which cannot exist when they are different containers (a list on one
    side, a dict on the other: `getattr(f, 'params', None) or getattr(f,
    'annotations', None)`) -- the self-host's `cannot coerce MojoDict * to
    MojoList *`. Recursive, so a chain is rewritten throughout; any other
    expression is returned untouched."""
    if (isinstance(e, gimple_ctypes.BinaryOp) and _as_str(e.op) in ('and', 'or')):
        return gimple_ctypes.BinaryOp(
            op=e.op, left=_truthy_call(e.left), right=_truthy_call(e.right),
            line=getattr(e, 'line', 0), col=getattr(e, 'col', 0))
    return e


def _truthy_call(e):
    inner = _truthy_operand(e)
    if inner is not e:
        return inner     # already a chain of `_Bool` operands
    return gimple_ctypes.CallExpr(
        func=gimple_ctypes.IdentExpr(name='bool', line=getattr(e, 'line', 0),
                                     col=getattr(e, 'col', 0)),
        args=[e], kwargs=[], line=getattr(e, 'line', 0), col=getattr(e, 'col', 0))


def lower_call_args(gen, args: list) -> list:
    """Lower a call's positional arguments, expanding `*x` when `x` is a
    tuple of statically known ARITY into that many positional pairs.

    `f(g, *h())` with `h` returning a 2-tuple is two arguments, not one: the
    spread used to pass through as a single `MojoList *` pair, so the callee
    got the whole tuple in its second slot and its own second argument
    shifted out -- the compiled compiler's `_dict_key_probe(gen,
    *gen.lower_expr(k))` probed with the key TUPLE as the key type and an
    empty key value, emitting `(char *);`. The arity comes from the value's
    own per-slot record (`_tuple_slot_types`: a tuple literal, or a
    multi-value return re-keyed onto its call result), and each slot is read
    with its own type (`_tuple_elem_value`). A spread of unknown arity keeps
    the old single-pair shape, which `_expand_sole_spread_into_fixed_slots`
    and the vararg packing still handle."""
    out: list = []
    for a in args:
        if isinstance(a, gimple_ctypes.UnaryOp) and _as_str(a.op) == '*':
            # A Mojo pointer DEREFERENCE (`f(*p)`) is `_lower_UnaryOp`'s, not a
            # spread. A generator is the exception: `f(*(<generator
            # expression>))` is an iterable unpack, and `*<generator-handle>`
            # would dereference the incomplete `MojoGenerator` typedef (gcc:
            # "storage size of '_t10' isn't known", "invalid use of
            # incomplete typedef 'MojoGenerator'"). It is materialized as a
            # list below and that list is unpacked.
            _qt = _as_str(gen._quick_type(a.operand) or '')
            if (gimple_ctypes.TypeLattice.ends_in_star(_qt) and not (gimple_ctypes.TypeLattice.is_voidp(_qt) or gimple_ctypes.TypeLattice.is_list(_qt) or gimple_ctypes.TypeLattice.is_cstr(_qt) or gimple_ctypes.TypeLattice.is_dict(_qt) or gimple_ctypes.TypeLattice.is_generator(_qt) or gimple_ctypes.TypeLattice.is_set(_qt))):
                _lt, _lv = gen.lower_expr(a)
                out.append(_box_escaping_dict_slot_read(gen, a, _lt, _lv))
                continue
            _st, _sv = gen.lower_expr(a.operand)
            if gimple_ctypes.TypeLattice.is_generator(_as_str(_st)):
                # `_quick_type` is only a hint and may not have known the
                # operand's type, so the lowered type is the authority.
                _sv = gen._materialize_as_list(_st, _as_str(_sv))
                _st = 'MojoList *'
            _slots = gen._tuple_slot_types.get(_sv)
            if _slots is None:
                _slots = _annotated_call_slots(gen, a.operand)
            if _slots is not None and len(_slots) > 0:
                for _i in range(len(_slots)):
                    _et, _ev = gen._tuple_elem_value(_st, _sv, _i)
                    out.append(_box_escaping_dict_slot_read(gen, None, _et, _ev))
                continue
            # A LIST/TUPLE LITERAL of statically known length is the same
            # evidence as a tuple with recorded slots: `f(*[1, 2])` passes the
            # two elements, not the list. Left as the single pass-through
            # pair, a callee's SECOND parameter received the list itself
            # (`configure("g", *[9, 8], **{"x": 1})` bound `retries` to
            # `[9, 8]`, params/30) and a fixed-arity callee got one argument
            # where CPython passes two. The elements are lowered from their
            # own nodes, once each, in source order.
            _lit_els = getattr(a.operand, 'elements', None)
            if (_lit_els is not None
                    and isinstance(a.operand, (gimple_ctypes.ListExpr,
                                               gimple_ctypes.TupleExpr))):
                for _el in _lit_els:
                    _lt2, _lv2 = gen.lower_expr(_el)
                    out.append(_note_literal_arg_node(
                        gen, _el,
                        _box_escaping_dict_slot_read(gen, _el, _lt2, _lv2)))
                continue
            # Unknown arity: the single pass-through pair the spread path
            # expects, built from the operand already lowered rather than
            # lowering it a second time.
            out.append((_st, _sv))
            continue
        _lt, _lv = gen.lower_expr(a)
        out.append(_note_literal_arg_node(
            gen, a, _box_escaping_dict_slot_read(gen, a, _lt, _lv)))
    return out


def _note_literal_arg_node(gen, node, pair) -> tuple:
    """Record that the argument pair `pair` was lowered from `node` and return
    the pair to use, for the `None`/bool LITERAL shapes whose Python kind
    survives in no C type (`None` is the word 0 and `False` the word 0 too).

    Only those two shapes are recorded: the table is read by
    `_append_vararg_element` when a call's extra positional arguments are
    packed into a `*args` list, and a `None`/`False` there used to become an
    int slot (`*[None, False]` printed `['0', '0']`, funcs/27). Recording
    every argument would keep one entry per call-argument temp for a whole
    compile; these two are the only ones the packer cannot classify from the
    C type.

    The pair is given a TEMP first: a literal lowers to the bare word `"0"`,
    which is not unique (every `None` and every `False` shares it, so the
    table answered one for the other) and is not a legal GIMPLE call argument
    anyway."""
    if not (gen._is_none_literal(node)
            or isinstance(node, gimple_ctypes.BoolLiteral)):
        return pair
    _ct, _cv = _as_str(pair[0]), _as_str(pair[1])
    if not _cv.startswith('_t'):
        _cv = gen._new_val(_ct, _cv)
    _tbl = getattr(gen, '_literal_arg_nodes', None)
    if _tbl is None:
        _tbl = {}
        gen._literal_arg_nodes = _tbl
    _tbl[_cv] = node
    return (_ct, _cv)


def _expand_sole_spread_into_fixed_slots(gen, node: gimple_ctypes.CallExpr, fname, fname_raw,
                                          arg_pairs, expected_params):
    """`f(*iterable)` against a callee with KNOWN, FIXED positional params
    (no `*args`/`**kwargs` of its own — those forwarding shapes are
    deliberately excluded below): real Python unpacks the iterable's
    ELEMENTS positionally into f's parameter slots. This call shape
    previously fell out of _lower_UnaryOp's spread pass-through as a
    single ('MojoList *', lst) pair, which the generic coercion then
    cast to the FIRST fixed param's type and passed as argument 0 —
    so `convertdir(*sys.argv[1:])` (Tools/unicode/gencodec.py's main)
    received the whole argv-slice LIST POINTER as its `char * dir`
    parameter, every downstream os.path/os.listdir operation on it hit
    garbage, and the loop silently ran zero times because
    opendir(list-pointer-as-path) fails.

    EVERY argument is packed into one fresh list in source order first — a
    positional argument as one element, a `*spread` as its own elements
    (`mojo_args_extend_word`) — and that list is then expanded across ALL
    fixed slots, each guarded by an in-range check: slot i past the list's
    end falls back to the callee's own recorded parameter DEFAULT (same
    _func_param_defaults source the missing-argument padding loops use),
    else a typed zero — mirroring `convertdir(dir)` leaving dirprefix/
    nameprefix/comments at their defaults. Surplus elements beyond the fixed
    slots are ignored, matching _lower_named_call's documented surplus-drop
    convention.

    The packing is what makes MORE THAN ONE spread work: the old shape was
    "some leading positionals, then exactly one `*`", so `add3(*[1], *[2,
    3])` passed the two LISTS as parameters 0 and 1 and left `c` at 0 —
    printed `[1, 2, 3]` for CPython's `6` (funcs/28). A positional argument
    after a spread is appended in order for the same reason.

    `arg_pairs` are the ALREADY-lowered argument pairs, so no argument's side
    effects are emitted twice; each is appended with the accessor its C type
    needs (`_append_vararg_element`) and read back per the PARAMETER's type.

    Narrow shape on purpose: at least one '*'-spread, no '**'-spread, no
    literal keyword args, and only concrete fixed C param types. Returns
    arg_pairs unchanged for every other shape.

    Shared by `_lower_named_call` (value-consuming call sites) and
    _gen_stmt_ExprStmt's statement-level twin (bare, value-discarding
    calls — which never reach _lower_named_call at all)."""
    _nargs = len(node.args)
    if not (_nargs >= 1
            and not getattr(node, 'kwargs', None)
            and expected_params
            and len(arg_pairs) == _nargs):
        return arg_pairs
    # An explicit loop, not `any(<generator>)`: the compiled compiler has no
    # generators, the `any` answered False there, and a `*parts` forward to a
    # varargs callee was expanded into a slot typed `...`.
    for _ep in expected_params:
        _eps = _as_str(_ep)
        if '...' in _eps:
            return arg_pairs
    _has_star = False
    _has_dstar = False
    for _ea in node.args:
        if isinstance(_ea, gimple_ctypes.UnaryOp) and _ea.op == '*':
            _has_star = True
        elif isinstance(_ea, gimple_ctypes.UnaryOp) and _ea.op == '**':
            _has_dstar = True
    if not (_has_star or _has_dstar):
        return arg_pairs
    # A callee that itself declares `*args` and/or `**kwargs` needs the
    # CALLER-SIDE binder: its fixed slots are filled from the packed
    # positionals and the REMAINDER is its vararg tuple, while a `**spread`
    # supplies keywords by name. The plain slot expansion below cannot
    # express either (it bails on a `MojoList *`/`MojoDict *` parameter), so
    # `configure("g", *[9, 8], **{"x": 1})` passed the whole list as the
    # first fixed slot (params/30).
    _kwslot_x = gen._func_kwargs_slot.get(fname)
    if _kwslot_x is None:
        _kwslot_x = gen._func_kwargs_slot.get(fname_raw, -1)
    _layout_n = _kwslot_x + 1 if _kwslot_x >= 0 else len(expected_params)
    _slot_names_x, _star_slot_x = _callee_slot_layout(gen, fname_raw, _layout_n)
    if _slot_names_x is not None and _star_slot_x >= 0:
        _bound_x = _bind_spread_vararg_call(
            gen, fname, fname_raw, node, arg_pairs, _kwslot_x,
            _slot_names_x, _star_slot_x)
        if _bound_x is not None:
            return _bound_x
    for _ep in expected_params:
        _eps = _as_str(_ep)
        if gimple_ctypes.TypeLattice.is_list(_eps) or gimple_ctypes.TypeLattice.is_dict(_eps):
            return arg_pairs
    if not _has_star:
        return arg_pairs
    # Pack every argument in source order into one list. A spread contributes
    # its elements, whose own kinds `mojo_args_extend_word` preserves by
    # appending each `mojo_box_word` (a str/None/bool element stays tagged);
    # a positional argument is appended through its own accessor. NO static
    # kinds row: a spread's length is unknown here, so a
    # one-byte-per-argument row would describe the wrong slots. The slot
    # reads below are type-directed (`mojo_list_get_str` / `_get_double` /
    # `_get_int`), which do not need the row.
    _lst_v = gen._rt_call('MojoList *', 'mojo_list_new', [])
    # The `**` spread (if any) is the KEYWORD source, not a positional: its
    # pair is set aside and read by parameter name below.
    _dstar_at = -1
    _kwp = None
    for _ai in range(_nargs):
        _an = node.args[_ai]
        if isinstance(_an, gimple_ctypes.UnaryOp) and _an.op == '**':
            _dstar_at = _ai
            if _ai < len(arg_pairs):
                _kwp = arg_pairs[_ai]
    _kwnames = None
    if _kwp is not None:
        _kwnames, _ = _callee_slot_layout(gen, fname_raw, len(expected_params))
        if _kwnames is None or not gimple_ctypes.TypeLattice.is_dict(_as_str(_kwp[0])):
            return arg_pairs
    for _ai in range(_nargs):
        if _ai == _dstar_at:
            continue
        _an = node.args[_ai]
        _at = _as_str(arg_pairs[_ai][0])
        _av = _as_str(arg_pairs[_ai][1])
        if isinstance(_an, gimple_ctypes.UnaryOp) and _an.op == '*':
            _w = _av if gimple_ctypes.TypeLattice.is_word(_at) else gen._cast('int64_t', f"{_av}")
            if gimple_ctypes.TypeLattice.is_word(_at):
                # A word of unknown kind (a tuple read out of a list of
                # tuples): `_materialize_as_list` asks the runtime what the
                # word is, the same view a `for` over it gets.
                _w = _as_str(gen._materialize_as_list('int64_t', _w))
            gen._rt_void('mojo_args_extend_word', [_lst_v, f"{_w}"])
        else:
            _append_vararg_element(gen, _lst_v, _at, _av, _an)
    _dflts = gen._func_param_defaults.get(fname) or \
        gen._func_param_defaults.get(fname_raw) or []
    _first_dflt = len(expected_params) - len(_dflts)
    _expanded: list = []
    for _pos in range(len(expected_params)):
        _ptype = _as_str(expected_params[_pos])
        _idx64 = gen._cast('int64_t', f"{_pos}")
        _len64 = gen._call_expr('int64_t', 'mojo_list_len',
                                 [('MojoList *', _lst_v)])
        _inrange = gen._cmp(f"{_idx64}", '<', _len64)
        _bb_in, _bb_out, _bb_merge = gen._new_bb(), gen._new_bb(), gen._new_bb()
        # Result slot declared once, assigned in both branches (GIMPLE:
        # no phi nodes / no ternaries across divergent types).
        _slot = gen._new_temp(_ptype if not gimple_ctypes.TypeLattice.is_voidp(_ptype) else 'int64_t')
        gen._cond_goto(_inrange, f"{_bb_in}", f"{_bb_out}")
        gen._emit_label(_bb_in)
        if gimple_ctypes.TypeLattice.is_cstr(_ptype):
            gen._rt_into(_slot, 'mojo_list_get_str', [_lst_v, _idx64])
        elif gimple_ctypes.TypeLattice.is_double(_ptype):
            gen._rt_into(_slot, 'mojo_list_get_double', [_lst_v, _idx64])
        else:
            _raw = gen._rt_call('int64_t', 'mojo_list_get_int', [_lst_v, _idx64])
            build.assign(gen, _slot,
                         (f"({_ptype}){_raw}"
                          if not gimple_ctypes.TypeLattice.is_word(_ptype)
                          else f"{_raw}"))
        gen._goto(f"{_bb_merge}")
        gen._emit_label(_bb_out)
        _dv = None
        if _dflts and 0 <= _pos - _first_dflt < len(_dflts):
            _dv = _dflts[_pos - _first_dflt][1]
        if _kwp is not None and _kwnames is not None and _pos < len(_kwnames):
            # `describe(text, *args, **kwargs)`: the parameter's keyword may
            # come from the FORWARDED dict, which no compile-time binding can
            # see. Ask the dict at run time, and fall back to the default when
            # the name is absent. Without this arm the fixed-slot expansion
            # bailed on the `**` spread and the generic call path passed the
            # dict/list themselves as positional arguments (params/20's
            # `wrap("y", "-", 2)` — `describe` received the whole *args tuple
            # as `sep` and the kwargs dict as `count`).
            _pn2 = _as_str(_kwnames[_pos])
            _has2 = gen._rt_call('int', 'mojo_dict_contains',
                                 [_as_str(_kwp[1]), gen._intern_string(_pn2)])
            _bb_read2, _bb_def2, _bb_done2 = (gen._new_bb(), gen._new_bb(),
                                              gen._new_bb())
            gen._cond_goto(f"{_has2} != 0", _bb_read2, _bb_def2)
            gen._emit_label(_bb_read2)
            if gimple_ctypes.TypeLattice.is_cstr(_ptype):
                gen._rt_into(_slot, 'mojo_dict_get_str',
                             [_as_str(_kwp[1]), gen._intern_string(_pn2)])
            elif gimple_ctypes.TypeLattice.is_double(_ptype):
                gen._rt_into(_slot, 'mojo_dict_get_double',
                             [_as_str(_kwp[1]), gen._intern_string(_pn2)])
            else:
                _raw2 = gen._rt_call('int64_t', 'mojo_dict_get_int',
                                     [_as_str(_kwp[1]), gen._intern_string(_pn2)])
                build.assign(gen, _slot,
                             (f"({_ptype}){_raw2}"
                              if not gimple_ctypes.TypeLattice.is_word(_ptype)
                              else f"{_raw2}"))
            gen._goto(_bb_done2)
            gen._emit_label(_bb_def2)
        _dt, _dval = gen._default_expr_to_pair(_dv)
        if gimple_ctypes.TypeLattice.is_cstr(_ptype):
            if not gimple_ctypes.TypeLattice.is_cstr(_dt):
                # No string default: NULL (real Python would have raised
                # TypeError for a genuinely-required arg left unfilled).
                _dval = '(char *)0'
            gen._copy(_slot, f"{_dval}")
        elif gimple_ctypes.TypeLattice.is_double(_ptype):
            gen._cast_into(_slot, 'double', f"{_dval}")
        else:
            build.assign(gen, _slot,
                         (f"({_ptype}){_dval}"
                          if not gimple_ctypes.TypeLattice.is_word(_ptype)
                          else f"(int64_t){_dval}"))
        if _kwp is not None and _kwnames is not None and _pos < len(_kwnames):
            gen._goto(_bb_done2)
            gen._emit_label(_bb_done2)
        gen._goto(f"{_bb_merge}")
        gen._emit_label(_bb_merge)
        _expanded.append((_ptype, _slot))
    return _expanded


def _vararg_elem_kind(ctype: str) -> str:
    """The one byte per packed `*args` element that `mojo_list_set_kinds`'s
    alphabet uses (the same mapping `TypeLattice.slot_kind_byte` gives a list
    LITERAL, whose every consumer — the repr, the per-slot readers, the
    sorters — needs), with the one deliberate departure from it: a
    `MojoStr *` element is a pointer to the runtime's str STRUCT, not a
    `char *` the `'p'` arm would `strlen`, so it keeps the int-word answer
    instead of claiming to be a string.

    The packed list's slots are raw int64_t words, so without this record a
    `char *` element (the pointer's bits, stored by every accessor) prints as
    a decimal address and a double prints its IEEE bits — the compiled
    `show("a", "b")` gave `[4301523784, 4301523792]` where CPython gives
    `['b', 'c']` (bugs/CODEGEN_varargs_count_wrong_and_star_elements_unboxed).
    """
    if gimple_ctypes.TypeLattice.is_cstr(ctype):
        return 'p'
    if gimple_ctypes.TypeLattice.is_double(ctype):
        return 'd'
    if gimple_ctypes.TypeLattice.is_bytes(ctype):
        return 's'
    if (gimple_ctypes.TypeLattice.is_set(ctype) or gimple_ctypes.TypeLattice.is_dict(ctype) or gimple_ctypes.TypeLattice.is_list(ctype)):
        return 'l'
    return 'i'


def _append_vararg_element(gen, lst: str, ctype: str, cvalue: str,
                           node=None) -> str:
    """Append ONE packed `*args` element to the packed `MojoList *` `lst`
    through the accessor its own C type needs — `mojo_list_append_str` for a
    `char *`, `mojo_list_append_double` for a double, `mojo_list_append_int`
    otherwise (a pointer's raw bits for every other pointer ctype, the
    all-int64 storage every packed list used to have). The stored bits are
    identical to the old single-accessor spelling either way; the accessor is
    what GIMPLE's per-argument type check accepts without a hand-written
    cast, and it is paired with the slot's record in `_vararg_elem_kind` so
    the list describes each slot by what it actually holds. Shared by every
    `*args` packing site: `_emit_call`'s trailing- and mid-list-`'...'` arms,
    `_pack_vararg_trailing_params`, `_pack_kwargs_slot_call` and
    `_pack_generator_star_args` — the generator arm's own copy of the
    str/double/int dispatch is what this consolidated (see its docstring)."""
    # The element's source node decides whether the WORD it lowers to is the
    # whole story: a `None`/`False` argument is a 0 word under a kind only the
    # AST still knows (`*[None, False]` into a `*args` pack packed two int
    # slots, so `[str(i) for i in items]` printed `['0', '0']` where CPython
    # prints `['None', 'False']`, funcs/27). `lower_call_args` records the
    # node of every argument it lowers for this lookup; a node passed
    # explicitly wins.
    if node is None:
        node = (getattr(gen, '_literal_arg_nodes', None) or {}).get(cvalue)
    if node is not None and gen._is_none_literal(node):
        # A `None` argument in the pack is the shared None box, appended under
        # its own slot kind; the callee's `*args` is slot-kinded
        # (`_reset_func`), so `args[i]` reads it back as None, not 0.
        _nw = gen._call_expr('int64_t', 'mojo_box_none', [])
        gen._rt_void('mojo_list_append_word', [lst, f"{_nw}"])
        return 'n'
    if isinstance(node, gimple_ctypes.BoolLiteral):
        # A bool's slot is its own kind for the same reason: `False` is the
        # word 0, which an 'i' slot prints as `0` and a `None` slot IS None.
        _bw = gen._call_expr(
            'int64_t', 'mojo_box_from_bool',
            [('int64_t', gen._to_int64('_Bool', cvalue))])
        gen._rt_void('mojo_list_append_word', [lst, f"{_bw}"])
        return 'b'
    if gimple_ctypes.TypeLattice.is_cstr(ctype):
        gen._rt_void('mojo_list_append_str', [lst, f"{cvalue}"])
    elif gimple_ctypes.TypeLattice.is_double(ctype):
        gen._rt_void('mojo_list_append_double', [lst, f"{cvalue}"])
    else:
        cvalue = gen._coerce_to_type(ctype, 'int64_t', cvalue)
        gen._rt_void('mojo_list_append_int', [lst, f"{cvalue}"])
    return _vararg_elem_kind(ctype)


def _mark_varargs_pack(gen, lst: str) -> None:
    """Mark a freshly packed `*args` list as a TUPLE (`mojo_mark_as_tuple`).

    Python's `*args` parameter is a tuple, and a tuple is a `MojoList`
    carrying that marker in this value model — so without the mark
    `print(args)` said `[]` where CPython says `()`, and
    `isinstance(args, list)` said True. Measured: params/30's
    `configure("a")` printed `extra 0 []`.

    Called AFTER the last element is appended, never before: every mutating
    list entry point refuses a marked list (that is how `tuple` immutability
    is enforced), so a mark placed before the fills would make the pack's
    own construction raise."""
    gen._rt_void('mojo_mark_as_tuple', [lst])


def _bind_vararg_spread_call(gen, node, fname, fname_raw, arg_pairs, kwarg_dict,
                             kwarg_exprs=None):
    """`f(a, *xs, **kw)` for a callee that declares BOTH a real `*args` pack
    and `**kwargs`: bind the spread's elements where a positional list of them
    would go, put whatever overflows the named slots in the PACK, and the
    `**` mapping in the dict slot.

    Returns the completed `(arg_pairs, {})`, or None when the shape is not one
    this binder owns (so the caller keeps the previous behaviour). The shape
    has to be owned somewhere: the ordinary path bails out on ANY spread
    (`_pack_kwargs_slot_call` returns early), so `configure("g", *[9, 8],
    **{"x": 1})` handed the two-element list to `retries` and never built a
    pack at all — CPython prints `retries 9` (params/30) — and
    `_try_lower_call_with_dict_spreads` declines a variadic callee at all (it
    needs one concrete name per C slot, and the pack and the dict have none).

    How the elements are placed, which is exactly Python's own rule:

      * every positional argument before the spread fills the slots before the
        pack, in order (missing ones from their declared defaults);
      * the spread's elements CONTINUE that positional sequence — a
        statically known literal (`*[9, 8]`) therefore fills `retries` with 9
        and puts 8 in the pack — and anything past the pack's own slot is
        appended to the pack;
      * an unknown-length operand (`*xs`) is the pack itself, which is only
        expressible when the positional prefix already fills every named slot
        before it (otherwise the split point is a run-time fact).

    The narrow shaped refusals are all "return None": several `*` or `**`
    spreads, a spread after the `**`, positional args after the spread, an
    unknown-length spread that cannot be placed, and a callee whose two
    variadic slots were never registered.
    """
    if not (getattr(node, 'args', None) and arg_pairs):
        return None
    _kwslot = gen._func_kwargs_slot.get(fname)
    if _kwslot is None:
        _kwslot = gen._func_kwargs_slot.get(fname_raw, -1)
    if _kwslot < 0:
        return None
    _vslot = gen._func_vararg_slot.get(fname)
    if _vslot is None:
        _vslot = gen._func_vararg_slot.get(fname_raw)
    if _vslot is None:
        return None
    # `lower_call_args` expands a `*<literal>` into ONE PAIR PER ELEMENT, so
    # the node -> pair mapping is a span per argument node, not 1:1.
    _spans = []
    _pi = 0
    for _ai, _an in enumerate(node.args):
        _n = 1
        if isinstance(_an, gimple_ctypes.UnaryOp) and _as_str(_an.op) == '*':
            _els = getattr(_an.operand, 'elements', None)
            if (_els is not None
                    and isinstance(_an.operand, (gimple_ctypes.ListExpr,
                                                 gimple_ctypes.TupleExpr))):
                _n = len(_els)
        _spans.append((_ai, _pi, _n))
        _pi += _n
    if _pi != len(arg_pairs):
        return None
    _star_i = -1
    _star_start = -1
    _dstar_i = -1
    _dstar_start = -1
    for _ai, _st0, _n0 in _spans:
        _an = node.args[_ai]
        if isinstance(_an, gimple_ctypes.UnaryOp) and _as_str(_an.op) == '*':
            if _star_i >= 0:
                return None
            _star_i = _ai
            _star_start = _st0
        elif isinstance(_an, gimple_ctypes.UnaryOp) and _as_str(_an.op) == '**':
            if _dstar_i >= 0:
                return None
            _dstar_i = _ai
            _dstar_start = _st0
    if _star_i < 0:
        return None
    if _dstar_i >= 0 and _dstar_i < _star_i:
        return None
    if any(i > _star_i and i != _dstar_i for i in range(len(node.args))):
        return None
    if _dstar_i >= 0:
        _dt = _as_str(arg_pairs[_dstar_start][0])
        if not (gimple_ctypes.TypeLattice.is_dict(_dt)
                or gimple_ctypes.TypeLattice.is_voidp(_dt)
                or gimple_ctypes.TypeLattice.is_word(_dt)):
            return None
    # The callee's concrete parameter names (`*args`/`**kwargs` removed) sit
    # at C slots 0.._vslot-1 and then one slot LATER than their index, because
    # the pack owns a slot of its own.
    _names = (gen._func_param_names.get(fname)
              or gen._func_param_names.get(fname_raw) or [])
    _ptypes = _callee_expected_params(gen, fname, fname_raw)
    _dflts = {}
    for _td in (gen._func_param_defaults.get(fname)
                or gen._func_param_defaults.get(fname_raw) or []):
        if isinstance(_td, tuple) and len(_td) == 2:
            _dflts[_as_str(_td[0])] = _td[1]
    if not _dflts:
        _tfd = (getattr(gen, '_analysis_funcs', None) or {}).get(_as_str(fname_raw))
        for _tpn, _tpd in (getattr(_tfd, 'param_defaults', None) or {}).items():
            _dflts[_as_str(_tpn)] = _tpd

    def _slot_pair(_slot):
        """Value for C slot `_slot`: its keyword when the call names it, else
        its declared default, else a typed null — the order `_lnc_pad_args`
        uses."""
        _ni = _slot if _slot < _vslot else _slot - 1
        _pn2 = _as_str(_names[_ni]) if _ni < len(_names) else ''
        if _pn2 and _pn2 in kwarg_dict:
            return kwarg_dict.pop(_pn2)
        _ct2 = _ptypes[_slot] if _slot < len(_ptypes) else 'int64_t'
        if _pn2 and _pn2 in _dflts:
            return gen._default_expr_to_pair(_dflts[_pn2], param_ctype=_ct2)
        if _is_pointer_ctype(_ct2):
            return (_as_cstr(_ct2), '0')
        return ('int', '0')

    _pre = list(arg_pairs[:_star_start])
    _star_pairs = arg_pairs[_star_start:_star_start + (
        _spans[_star_i][2])]
    _runtime_list = (len(_star_pairs) == 1
                     and gimple_ctypes.TypeLattice.is_list(_as_str(_star_pairs[0][0])))
    if _runtime_list:
        # `*xs` with a length only the runtime knows: it can BE the pack, and
        # only when the positional prefix already fills every named slot
        # before it — otherwise which element goes to which slot is a runtime
        # fact this binder cannot split.
        if len(_pre) != _vslot:
            return None
        _pack_v = _star_pairs[0][1]
    else:
        _seq = _pre + list(_star_pairs)
        if len(_seq) < _vslot:
            while len(_seq) < _vslot:
                _seq.append(_slot_pair(len(_seq)))
            _pack_v = None
        else:
            _over = _seq[_vslot:]
            _seq = _seq[:_vslot]
            if not _over:
                _pack_v = None
            else:
                _pack_v = gen._rt_call('MojoList *', 'mojo_list_new', [])
                _pk = []
                for _pp in _over:
                    _pk.append(_append_vararg_element(
                        gen, _pack_v, _as_str(_pp[0]), _as_str(_pp[1])))
                if _pk:
                    _pack_vararg_kinds(gen, _pack_v, ''.join(_pk))
        _pre = _seq
    if _pack_v is None:
        _pack_v = gen._rt_call('MojoList *', 'mojo_list_new', [])
    _mark_varargs_pack(gen, _pack_v)
    _tail = []
    for _slot in range(_vslot + 1, _kwslot):
        _tail.append(_slot_pair(_slot))
    # The `**` mapping, merged with the call's literal keywords (a literal
    # keyword wins — Python's own rule for `f(**d, x=1)`).
    _kd = None
    if _dstar_i >= 0:
        _kd = gen._rt_call('MojoDict *', 'mojo_dict_copy',
                           [f"{_as_str(arg_pairs[_dstar_start][1])}"])
    if kwarg_dict:
        _lit = gen._pack_kwargs_dict(kwarg_dict, kwarg_exprs)
        if _kd is None:
            _kd = _lit
        else:
            gen._rt_void('mojo_dict_update', [_kd, _lit])
    if _kd is None:
        _kd = gen._rt_call('MojoDict *', 'mojo_dict_new', [])
    return _pre + [('MojoList *', _pack_v)] + _tail + [('MojoDict *', _kd)], {}


def _pack_vararg_kinds(gen, lst: str, kinds: str) -> None:
    """Record the per-slot kinds of a packed `*args` list on the VALUE
    (`mojo_list_set_kinds`, runtime/fire_runtime.c): without the row the
    packed list is undescribed, so every derived value (`list(rest)`, a
    slice, a copy, the whole result of a call that returns it) renders each
    slot by the generic int-vs-pointer heuristic instead of by what it
    holds — the string-element half of
    bugs/CODEGEN_varargs_count_wrong_and_star_elements_unboxed.

    `kinds` is one byte per slot in slot order and is empty when the pack
    held no elements (an empty list has no slot to describe, and its `[]`
    repr needs no row). The string travels as a codegen string-pool constant
    (`_intern_string`), which satisfies the runtime's lifetime contract for
    the row ("a codegen string-pool constant — never a temporary"), and the
    call goes through `_emit_call` because a `_slit_` name must be loaded
    into a `char *` temp before the call in `__GIMPLE` — the exact spelling
    a list LITERAL's own `mojo_list_set_kinds` uses (emit_exprs.py's
    `_lower_list_literal`). Every list->list copy inherits the row
    (`mojo_list_inherit_kinds`), so `list(rest)` of a kinds-carrying pack
    prints its elements right too."""
    if not kinds:
        return
    gen._emit_call('void', '', 'mojo_list_set_kinds',
                   [('MojoList *', lst),
                    ('const char *', gen._intern_string(kinds))])


def _pack_vararg_trailing_params(gen, fname, fname_raw, arg_pairs, kwarg_dict,
                                  call_has_spread=False):
    """Shared by `_lower_named_call` (value-consuming call sites) and
    `_gen_stmt_ExprStmt` (bare, value-discarding statement call sites —
    see that function's own duplicated general-call-building path for
    why it needs this too, not just _lower_named_call).

    `def f(fixed, *args, trailing_kwonly=default, ...)` — a vararg
    followed by more (keyword-only, per Python syntax) params, but NO
    `**kwargs`. `_emit_call`'s own packing check only fires when the
    `'...'` sentinel is the LAST entry of param_types; here it isn't
    (the trailing params come after it), so that check silently never
    fires — the call's extra positional args get coerced 1:1 against
    the trailing params' concrete C types instead of packed, and the
    trailing params themselves never receive a value at all. Real
    instance: importlib/_bootstrap.py's `_verbose_message(message,
    *args, verbosity=1)` called as `_verbose_message(fmt, a, b)`
    (verbosity left at its default) — `"too many arguments"` / a
    pointer-from-integer cast error at the call site. Python syntax
    guarantees anything textually after `*args` in a `def` is
    keyword-only, so it can NEVER be filled positionally by a call
    site — every entry of `arg_pairs` at/after the vararg's own
    position is unambiguously a vararg-pack candidate; the trailing
    param(s) must come from an explicit keyword argument (already in
    `kwarg_dict`, keyed by the call site's own real argument names) or
    their own default (`_func_param_defaults`, keyed by declared name
    — the trailing keyword-only slots are always exactly its LAST
    `len(_trailing_ptypes)` entries, since a param before `*args` is
    never keyword-only and so never appears in that tail).

    `func_param_types[name]`'s sentinel gets overwritten with the
    concrete real signature once the function's forward declaration
    is finalized (see _emit_call's own "starts life ending in the
    packing sentinel... gets overwritten... Every OTHER call site
    compiled afterwards then sees the concrete signature and
    silently skips packing" comment a few hundred lines up) — a call
    site compiled AFTER that point (the overwhelmingly common case
    for any function called more than once, or called from code
    textually after its own definition) sees a signature with no
    `'...'` at all, not even in the middle. `_mangled_signature_
    ctypes` preserves the original sentinel form untouched, so it's
    consulted FIRST here — `_emit_call`'s own existing fallback to it
    only checks `mangled_sig[-1] == '...'`, which is exactly as blind
    to a NON-final sentinel as the primary check it's guarding, so
    this reimplements that preference for the non-final case too
    rather than assuming `_emit_call`'s narrower version covers it.

    Returns the (possibly repacked) `(arg_pairs, kwarg_dict)`.
    """
    if call_has_spread:
        return arg_pairs, kwarg_dict
    _vararg_ptypes = (gen._vararg_trailing_param_types.get(fname)
                      or gen._vararg_trailing_param_types.get(fname_raw)
                      or gen._mangled_signature_ctypes.get(fname)
                      or gen._mangled_signature_ctypes.get(fname_raw)
                      or gen.func_param_types.get(fname)
                      or gen.func_param_types.get(fname_raw))
    if not (_vararg_ptypes and '...' in _vararg_ptypes and _vararg_ptypes[-1] != '...'):
        return arg_pairs, kwarg_dict
    _sentinel_idx = _vararg_ptypes.index('...')
    _n_fixed2 = _sentinel_idx
    _trailing_ptypes = _vararg_ptypes[_sentinel_idx + 1:]
    _trailing_dflts = (gen._func_param_defaults.get(fname)
                       or gen._func_param_defaults.get(fname_raw) or [])
    _trailing_names_defaults = (_trailing_dflts[-len(_trailing_ptypes):]
                                if _trailing_ptypes else [])
    _fixed2 = arg_pairs[:_n_fixed2]
    _vararg2 = arg_pairs[_n_fixed2:]
    _lst2 = gen._rt_call('MojoList *', 'mojo_list_new', [])
    _kind_bytes2 = []
    for _v2i in range(len(_vararg2)):
        _at2 = _as_str(_vararg2[_v2i][0])
        _av2 = _as_str(_vararg2[_v2i][1])
        _kind_bytes2.append(_append_vararg_element(gen, _lst2, _at2, _av2))
    if _kind_bytes2:
        _pack_vararg_kinds(gen, _lst2, ''.join(_kind_bytes2))
    _mark_varargs_pack(gen, _lst2)
    _trailing_pairs = []
    for _i2, _tpt in enumerate(_trailing_ptypes):
        _tname = (_trailing_names_defaults[_i2][0]
                 if _i2 < len(_trailing_names_defaults) else None)
        if _tname is not None and _tname in kwarg_dict:
            _trailing_pairs.append(kwarg_dict.pop(_tname))
        elif (_i2 < len(_trailing_names_defaults)
              and _trailing_names_defaults[_i2][1] is not None):
            _trailing_pairs.append(
                gen._default_expr_to_pair(_trailing_names_defaults[_i2][1]))
        else:
            _trailing_pairs.append((_tpt, '0'))
    arg_pairs = _fixed2 + [('MojoList *', _lst2)] + _trailing_pairs
    return arg_pairs, kwarg_dict


def _ensure_libc_self_extern(gen, fname_raw: str) -> None:
    """Record a self-emitted prototype for a plain (unrenamed) libc call
    whose declaring header is NOT in this compile's prelude — the shared
    half of `_lower_named_call`'s and `_gen_stmt_ExprStmt's general-call
    path's identical needs (a bare `mkdir(name, mode)` reaches BOTH,
    depending on whether its result is consumed). No-op for every name
    outside `_NEEDS_SELF_EXTERN` and when something already recorded the
    symbol; see the call-site comment there for the full rationale."""
    if fname_raw not in gen._external_protos \
            and fname_raw in gen._NEEDS_SELF_EXTERN:
        _self_extern_sig = gen._LIBC_SIGS.get(fname_raw) \
            or gen._KNOWN_SIGS.get(fname_raw)
        if _self_extern_sig:
            gen._external_protos[fname_raw] = (
                _self_extern_sig[0], list(_self_extern_sig[1]))


def _kwarg_param_names(gen, fname_raw: str, fname: str, n_expected: int, kwarg_dict: dict):
    """The callee's parameter NAMES, positionally aligned with its C parameter
    list, or None when that alignment cannot be trusted.

    A keyword argument has to land in the slot of the parameter it NAMES. The
    padding loops used to append the keyword values in the order the call site
    wrote them, to whichever slot was next missing: `f(1, d=x)` against
    `def f(a, b=None, c=None, d=None)` bound `x` to `b` and padded `d` with 0 --
    and `coro.lower`'s `_eligible(s, prop_names=_prop_names)` therefore handed a
    property table to `struct_name`, so every plain generator was refused as a
    "generator method without a plain self first param" and the self-hosted
    compiler could not lower a single generator. Both padding loops (the
    expression form here and `_gen_stmt_ExprStmt`'s statement twin) ask this one
    function.

    Only trusted when the name list and the C list agree in length: anything
    else -- a `*args` shift, an unregistered callee, a stale keyword -- keeps the
    old by-order behaviour, which is what every existing caller relied on."""
    if not kwarg_dict:
        return None
    names = gen._func_param_names.get(fname_raw) or gen._func_param_names.get(fname) or []
    if len(names) == n_expected:
        return names
    return None


# PART 6 (2026-10-23, closing piece): the system stat() C-ABI FFI, spelled
# in codegen for the monomorphized getsize[PathLike] TU. The isolated TU
# (monomorphize.build: `GimpleGen(module_name='', no_mangle={mangled})`
# over the bound source `return stat(path.__fspath__()).st_size`) carries
# NO import knowledge, so the bare `stat(path)` call it contains fell to
# _lower_named_call's reserved-name path with no prototype (gcc: implicit
# declaration of function 'stat' — a C23 hard error) and its result was
# modelled as a boxed int64_t word reinterpreted void* with a dynamic
# `_mojo_dispatch_getattr(..., "st_size")` — both wrong: the real chain
# (measured from the stdlib source) is
#   getsize[PathLike] (std/os/path/path.mojo:382)
#     -> stat[PathLike] (std/os/fstat.mojo:179; comptime-if
#        CompilationTarget.is_macos() arm -> _stat_macos(fspath^).
#        _to_stat_result())
#     -> _stat (std/os/_macos.mojo:136, alias _stat_macos):
#        external_call["stat", Int32](path.as_c_string_span(),
#        Pointer(to=stat)) — the REAL `int stat(const char *, struct
#        stat *)` FILLING A CALLER-OWNED struct (OUT parameter),
#        `var stat = _c_stat()` default-init, err == -1 -> raise
#        Error("unable to stat '", path, "'")
#     -> _to_stat_result (std/os/_macos.mojo:114): the 15-field projection
#        (11 Int() casts + 4 _CTimeSpec pass-throughs) into stat_result
#        (std/os/fstat.mojo:44).
# The `#include <sys/stat.h>` route stays CLOSED — the header's prototype
# conflicts with the _macos TU's own external_call declaration of `stat`
# (`extern int32_t stat (int, _c_stat *)` — first arg a truncated word),
# the same <time.h>/clock_gettime precedent documented at
# runtime/fire_runtime.h — so the C-ABI layout is spelled HERE instead.
# `gs_cstat` mirrors the platform's REAL struct stat, measured with an
# offsetof probe compiled by the same gcc against the SDK header (sizeof
# 144, align 8; offsets 0/4/6/8/16/20/24/32/48/64/80/96/104/112/116/120/
# 124/128 — note the packed dev/mode/nlink/ino head is THIS platform's
# measured ABI, not the x86_64-era layout). The spelling was validated
# two ways before landing: (1) an offsetof comparison of the spelled
# struct against the header's, all 18 fields + sizeof + align matching;
# (2) a real run of the exact block shape (own struct, own 2-arg
# prototype, system stat call) against a real scratch file, returning
# byte-identical size/ino/mode/uid/dev to the system-header reference.
# The prototype is the REAL 2-arg signature — no 1-arg, no word-arg.
# `stat_8_PathLike_6_String` is the campaign mangle of stat[PathLike]
# with PathLike=String (monomorphize.mangle, same scheme as the caller's
# own getsize_8_PathLike_6_String); it is static (one definition per TU
# is all the link needs — the call stays inside this TU, and static
# keeps two TUs that ever both materialize stat from colliding at link
# time).
# `gs_stat_result` / `gs_ctimespec` (the Mojo-level stat_result, 15
# fields in fstat.mojo declaration order, and its _CTimeSpec timespecs)
# are registered in gen.struct_field_types by the branch: that is what
# makes (a) the chained `.st_size` read resolve through
# _lower_MemberExpr's static field branch as a direct `->st_size` field
# read, and (b) the TU's own struct-emit pass spell their typedefs in
# the struct section (with the campaign's __mojo_type_id header). This
# block therefore spells only what the pass does NOT spell: the C-ABI
# `gs_cstat` (a system-ABI layout the campaign emitter would lay out in
# declaration order with widened fields — the measured layout blocker),
# the REAL 2-arg system-stat prototype, and the static helper.
_CABI_STAT_RESULT_FIELDS = {
    'st_mode': 'int64_t',
    'st_ino': 'int64_t',
    'st_dev': 'int64_t',
    'st_nlink': 'int64_t',
    'st_uid': 'int64_t',
    'st_gid': 'int64_t',
    'st_size': 'int64_t',
    'st_atimespec': 'gs_ctimespec',
    'st_mtimespec': 'gs_ctimespec',
    'st_ctimespec': 'gs_ctimespec',
    'st_birthtimespec': 'gs_ctimespec',
    'st_blocks': 'int64_t',
    'st_blksize': 'int64_t',
    'st_rdev': 'int64_t',
    'st_flags': 'int64_t',
}
_CABI_STAT_CTIMESPEC_FIELDS = {'tv_sec': 'int64_t', 'tv_nsec': 'int64_t'}
_CABI_STAT_BLOCK = """
/* PART 6 (2026-10-23, closing piece): C-ABI-FFI system stat() for the
   monomorphized getsize[PathLike] call site — see emit_calls.py's
   _CABI_STAT_BLOCK comment for the measured chain, the closed
   <sys/stat.h> route, and the offsetof/real-run validation of this
   spelling. gs_ctimespec/gs_stat_result (the Mojo-level stat_result)
   are spelled by this TU's own struct-emit pass above (driven by the
   struct_field_types registration in the lowering branch, with the
   campaign's __mojo_type_id header); this block adds only the C-ABI
   layout the pass cannot lay out, the REAL 2-arg system-stat
   prototype, and the static materialized helper.
   The timespecs inside gs_cstat are INLINED 16-byte C-ABI structs, NOT
   the TU's gs_ctimespec typedef: the struct-emit pass spells that one
   with the campaign's 8-byte type-tag header (24 bytes measured), and
   embedding it shifted st_size from its real ABI offset 96 to 128 —
   the system stat() writes at 96, so the first field read after the
   timespecs returned 0 (measured in the ladder: 15-byte file -> 0).
   Inlining keeps gs_cstat exactly the 144-byte ABI layout validated
   above; the helper copies the 4 timespecs WORD BY WORD (C forbids
   assigning between distinct struct types). */
typedef struct {
  uint32_t st_dev; uint16_t st_mode; uint16_t st_nlink; uint64_t st_ino;
  uint32_t st_uid; uint32_t st_gid; uint32_t st_rdev;
  struct { int64_t tv_sec; int64_t tv_nsec; } st_atimespec;
  struct { int64_t tv_sec; int64_t tv_nsec; } st_mtimespec;
  struct { int64_t tv_sec; int64_t tv_nsec; } st_ctimespec;
  struct { int64_t tv_sec; int64_t tv_nsec; } st_birthtimespec;
  int64_t st_size; int64_t st_blocks; int32_t st_blksize;
  uint32_t st_flags; uint32_t st_gen; int32_t st_lspare; int64_t st_qspare[2];
} gs_cstat;
extern int stat (const char *, gs_cstat *);
static gs_stat_result * stat_8_PathLike_6_String (char * path)
{
  gs_cstat _cs;
  memset (&_cs, 0, sizeof(_cs));
  int _rc = stat (path, &_cs);
  if (_rc == -1) {
    char * _msg = mojo_str_cat (mojo_str_cat ((char *)"unable to stat '", path), (char *)"'");
    mojo_exc_type_set (471634805);
    mojo_exc_msg_set (_msg);
    mojo_exc_obj_set (_msg);
    mojo_raise ();
  }
  gs_stat_result * _r = (gs_stat_result *) malloc (sizeof (gs_stat_result));
  _r->st_mode = (int64_t)_cs.st_mode;
  _r->st_ino = (int64_t)_cs.st_ino;
  _r->st_dev = (int64_t)_cs.st_dev;
  _r->st_nlink = (int64_t)_cs.st_nlink;
  _r->st_uid = (int64_t)_cs.st_uid;
  _r->st_gid = (int64_t)_cs.st_gid;
  _r->st_size = (int64_t)_cs.st_size;
  _r->st_atimespec.tv_sec = _cs.st_atimespec.tv_sec;
  _r->st_atimespec.tv_nsec = _cs.st_atimespec.tv_nsec;
  _r->st_mtimespec.tv_sec = _cs.st_mtimespec.tv_sec;
  _r->st_mtimespec.tv_nsec = _cs.st_mtimespec.tv_nsec;
  _r->st_ctimespec.tv_sec = _cs.st_ctimespec.tv_sec;
  _r->st_ctimespec.tv_nsec = _cs.st_ctimespec.tv_nsec;
  _r->st_birthtimespec.tv_sec = _cs.st_birthtimespec.tv_sec;
  _r->st_birthtimespec.tv_nsec = _cs.st_birthtimespec.tv_nsec;
  _r->st_blocks = (int64_t)_cs.st_blocks;
  _r->st_blksize = (int64_t)_cs.st_blksize;
  _r->st_rdev = (int64_t)_cs.st_rdev;
  _r->st_flags = (int64_t)_cs.st_flags;
  return _r;
}
"""


class _NamedSlotFill:
    """Result of `_fill_named_slots_before_kwargs`: the argument pairs for the
    named parameters, and the keyword arguments left for `**kwargs`."""

    def __init__(self, pairs: list, rest: dict):
        self.slot_pairs = pairs
        self.left_kwargs = rest


def _callee_slot_layout(gen, fname_raw: str, n_expected: int):
    """`(names, star_slot)` for a free function this compile defines: the
    parameter names positionally aligned with the emitted C parameter list,
    INCLUDING the `*args` slot (one `MojoList *`) and the `**kwargs` slot (one
    `MojoDict *`), plus the C index of the `*args` slot (-1 when there is
    none); `(None, -1)` when the definition is not in this compile or the two
    lists disagree in length.

    `_func_param_names` records only the ORDINARY parameters — for
    `def configure(name, retries=3, *extra, verbose=False, **options)` it is
    `['name', 'retries', 'verbose']` — so it cannot be aligned with the five
    C slots. The packing below needs exactly that alignment: without it the
    empty `*extra` list was appended AFTER the named-slot fill had already
    used slot 2 for `verbose`, and `configure(name="d", color=None)` passed
    the list as `verbose` and `verbose`'s False as `extra` (the callee then
    crashed printing a list where it expected a bool: params/30)."""
    _fd = _root_function_def(gen, fname_raw)
    if _fd is None:
        return None, -1
    _names: list = []
    _star = -1
    for _p in (getattr(_fd, 'params', None) or []):
        _pn = _as_str(_p[0] if isinstance(_p, (tuple, list)) else _p)
        if _pn.startswith('**'):
            _names.append(_pn[2:])
            continue
        if _pn.startswith('*'):
            if _star < 0:
                _star = len(_names)
            _names.append(_pn[1:])
            continue
        _names.append(_pn)
    if len(_names) != n_expected:
        return None, -1
    return _names, _star


def _fill_named_slots_before_kwargs(gen, fname, fname_raw, fixed_pairs: list,
                                    n_fixed: int, kwarg_dict: dict, names: list = None):
    """Bind the named parameters `len(fixed_pairs) .. n_fixed-1` of a callee
    that also takes `**kwargs`: from the call's keyword of that name, else
    from the parameter's default. Returns a `_NamedSlotFill`, or None when the
    callee's parameter names are not known or a parameter has neither (the
    caller then keeps what it had).

    `names` are the C-slot-aligned parameter names when the caller already
    has them (`_callee_slot_layout`), else `_func_param_names`."""
    _names = names if names is not None else (
        gen._func_param_names.get(fname_raw)
        or gen._func_param_names.get(fname) or [])
    _ptypes = _callee_expected_params(gen, fname, fname_raw)
    if len(_names) < n_fixed:
        return None
    _dflt_by_name = {}
    for _d in (gen._func_param_defaults.get(fname)
               or gen._func_param_defaults.get(fname_raw) or []):
        if isinstance(_d, tuple) and len(_d) == 2:
            _dflt_by_name[_as_str(_d[0])] = _d[1]
    _taken = set()
    _plan = []
    _i = len(fixed_pairs)
    while _i < n_fixed:
        _pn = _as_str(_names[_i])
        if _pn in kwarg_dict:
            _taken.add(_pn)
        elif _pn not in _dflt_by_name:
            return None
        _plan.append(_pn)
        _i += 1
    _pairs = list(fixed_pairs)
    _i = len(fixed_pairs)
    for _pn in _plan:
        if _pn in _taken:
            _pairs.append(kwarg_dict[_pn])
        else:
            _pct = _ptypes[_i] if _i < len(_ptypes) else 'int64_t'
            _pairs.append(gen._default_expr_to_pair(_dflt_by_name[_pn], param_ctype=_pct))
        _i += 1
    _rest = {}
    for _k in kwarg_dict:
        if _as_str(_k) not in _taken:
            _rest[_k] = kwarg_dict[_k]
    return _NamedSlotFill(_pairs, _rest)


def _bind_spread_vararg_call(gen, fname, fname_raw, node, arg_pairs,
                             kwslot: int, slot_names: list, star_slot: int,
                             kwarg_exprs=None):
    """`f(..., *xs, **kw)` against a callee that declares `*args` and/or
    `**kwargs`, bound to its own C slots; returns the new `arg_pairs` (with
    the trailing `**kwargs` dict last), or None when the shape is not one
    this binder can express.

    Python binds the call's POSITIONAL arguments (the written ones and the
    elements of every `*spread`, in source order) to the callee's parameters
    left to right, and everything past the last fixed one becomes the
    `*args` tuple. A `**spread` supplies keyword arguments by name.

    The packing skipped this shape entirely (`call_has_spread` returned the
    pairs unchanged), so `configure("g", *[9, 8], **{"x": 1})` handed the
    whole list to `retries` and an EMPTY extra tuple where CPython binds
    retries=9, extra=(8,) (params/30).

    Each fixed slot is read under a runtime in-range test (the packed
    argument count is a runtime fact), then from the keyword dict by the
    parameter's own name, then from its default — the same three sources
    `_expand_sole_spread_into_fixed_slots` uses for a spread-only callee.
    Every branch assigns the SAME slot temp and converges, because this
    target has no phi nodes.
    """
    _ptypes = _callee_expected_params(gen, fname, fname_raw)
    if not _ptypes or len(_ptypes) != len(slot_names):
        return None
    # Locate the `**` spread among the lowered pairs (the parser keeps it in
    # `node.args` as a `**` UnaryOp, and arg_pairs is 1:1 with node.args
    # here). Its pair is the keyword source; every other pair contributes to
    # the positional pack.
    _kw_pair = None
    _dstar_idx = -1
    for _ai in range(len(node.args or [])):
        _an = node.args[_ai]
        if isinstance(_an, gimple_ctypes.UnaryOp) and _as_str(_an.op) == '**':
            if _dstar_idx >= 0 or _ai >= len(arg_pairs):
                return None
            _dstar_idx = _ai
            _kw_pair = arg_pairs[_ai]
    if _kw_pair is not None and not gimple_ctypes.TypeLattice.is_dict(_as_str(_kw_pair[0])):
        return None
    _kwv = _as_str(_kw_pair[1]) if _kw_pair is not None else ''
    _lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
    _kind_bytes = []
    for _ai in range(len(arg_pairs)):
        if _ai == _dstar_idx:
            continue
        _at = _as_str(arg_pairs[_ai][0])
        _av = _as_str(arg_pairs[_ai][1])
        _an = node.args[_ai]
        if isinstance(_an, gimple_ctypes.UnaryOp) and _as_str(_an.op) == '*':
            _w = _av if gimple_ctypes.TypeLattice.is_word(_at) else gen._cast('int64_t', f"{_av}")
            if gimple_ctypes.TypeLattice.is_word(_at):
                _w = gen._materialize_as_list('int64_t', _w)
            gen._rt_void('mojo_args_extend_word', [_lst, f"{_w}"])
            continue
        _append_vararg_element(gen, _lst, _at, _av, _an)
        _kind_bytes.append(_vararg_elem_kind(_at))
    if _kind_bytes:
        _pack_vararg_kinds(gen, _lst, ''.join(_kind_bytes))
    _dflt_by_name = {}
    for _dp in (gen._func_param_defaults.get(fname)
                or gen._func_param_defaults.get(fname_raw) or []):
        if isinstance(_dp, tuple) and len(_dp) == 2:
            _dflt_by_name[_as_str(_dp[0])] = _dp[1]
    _n_fixed = star_slot if star_slot >= 0 else kwslot
    # `kwslot < 0` means the callee has a `*args` but NO `**kwargs`: its C
    # parameter list ends at the packed list (plus any keyword-only params),
    # and there is no dict to append.
    _has_kwdict = kwslot >= 0
    _trail_end = kwslot if _has_kwdict else len(_ptypes)
    _expanded = []
    for _pos in range(_n_fixed):
        _ptype = _as_str(_ptypes[_pos])
        _pn = _as_str(slot_names[_pos])
        _idx64 = gen._cast('int64_t', f"{_pos}")
        _len64 = gen._rt_call('int64_t', 'mojo_list_len', [_lst])
        _bb_in, _bb_kw, _bb_read = gen._new_bb(), gen._new_bb(), gen._new_bb()
        _bb_dflt, _bb_done = gen._new_bb(), gen._new_bb()
        _slot = gen._new_temp(_ptype if not gimple_ctypes.TypeLattice.is_voidp(_ptype) else 'int64_t')
        gen._cond_goto(f"{_idx64} < {_len64}", _bb_in, _bb_kw)
        gen._emit_label(_bb_in)
        _read_from = None
        if gimple_ctypes.TypeLattice.is_cstr(_ptype):
            gen._rt_into(_slot, 'mojo_list_get_str', [_lst, _idx64])
        elif gimple_ctypes.TypeLattice.is_double(_ptype):
            gen._rt_into(_slot, 'mojo_list_get_double', [_lst, _idx64])
        else:
            _raw = gen._rt_call('int64_t', 'mojo_list_get_int', [_lst, _idx64])
            build.assign(gen, _slot,
                         (f"({_ptype}){_raw}" if not gimple_ctypes.TypeLattice.is_word(_ptype)
                          else f"{_raw}"))
        gen._goto(_bb_done)
        gen._emit_label(_bb_kw)
        if _kw_pair is not None and _pn in _dflt_by_name:
            _has = gen._rt_call('int', 'mojo_dict_contains',
                                [_kwv, gen._intern_string(_pn)])
            gen._cond_goto(f"{_has} != 0", _bb_read, _bb_dflt)
        else:
            gen._goto(_bb_dflt)
        gen._emit_label(_bb_read)
        if gimple_ctypes.TypeLattice.is_cstr(_ptype):
            gen._rt_into(_slot, 'mojo_dict_get_str', [_kwv, gen._intern_string(_pn)])
        elif gimple_ctypes.TypeLattice.is_double(_ptype):
            gen._rt_into(_slot, 'mojo_dict_get_double', [_kwv, gen._intern_string(_pn)])
        else:
            _raw = gen._rt_call('int64_t', 'mojo_dict_get_int',
                                [_kwv, gen._intern_string(_pn)])
            build.assign(gen, _slot,
                         (f"({_ptype}){_raw}" if not gimple_ctypes.TypeLattice.is_word(_ptype)
                          else f"{_raw}"))
        gen._goto(_bb_done)
        gen._emit_label(_bb_dflt)
        if _pn in _dflt_by_name:
            _dtp, _dval = gen._default_expr_to_pair(_dflt_by_name[_pn], param_ctype=_ptype)
        elif _is_pointer_ctype(_ptype):
            _dval = '0'
        else:
            _dval = '0'
        gen._copy(_slot, f"{_dval}")
        gen._goto(_bb_done)
        gen._emit_label(_bb_done)
        _expanded.append((_ptype, _slot))
    # The `*args` tuple is the packed arguments from the first vararg slot on.
    _trailing = []
    if star_slot >= 0:
        _len2 = gen._rt_call('int64_t', 'mojo_list_len', [_lst])
        _start = gen._cast('int64_t', f"{_n_fixed}")
        _rest = gen._rt_call('MojoList *', 'mojo_list_slice', [_lst, _start, _len2])
        _trailing.append(('MojoList *', _rest))
        # Keyword-only parameters between `*args` and `**kwargs`: the keyword
        # naming one is not expressible here (the parser puts written keywords
        # in `node.kwargs`, and this binder owns only the `**` spread), so
        # each takes its recorded default.
        for _pos in range(star_slot + 1, _trail_end):
            _ptype = _as_str(_ptypes[_pos])
            _pn = _as_str(slot_names[_pos])
            if _pn not in _dflt_by_name:
                return None
            _trailing.append(gen._default_expr_to_pair(_dflt_by_name[_pn],
                                                      param_ctype=_ptype))
    if not _has_kwdict:
        return _expanded + _trailing
    _dict_pair = _kw_pair if _kw_pair is not None else (
        'MojoDict *', gen._pack_kwargs_dict({}, kwarg_exprs))
    return _expanded + _trailing + [_dict_pair]

def _pack_kwargs_slot_call(gen, fname, fname_raw, arg_pairs, kwarg_dict,
                           call_has_spread=False, kwarg_exprs=None):
    """Pack a call's LITERAL keyword arguments into the callee's own `**kwargs`
    slot (a real `MojoDict *`), and its surplus positionals into the `*args`
    list when it has one. A no-op unless `_func_kwargs_slot` records a
    `**kwargs` parameter for this callee (only genuine user free functions
    are registered) and the call has no `*x` / `**x` spread.

    Shared by `_lower_named_call` (value-consuming call sites) and
    `_gen_stmt_ExprStmt`'s statement-level twin (bare, value-discarding calls
    never reach `_lower_named_call`): the twin had no such step, so
    `go(1, scale=2)` as a statement passed the raw keyword VALUE where the
    `MojoDict *` belongs (`(MojoDict *)2.5`, a gcc error for a float; a wild
    dict pointer for an int). Returns `(arg_pairs, kwarg_dict)`; the dict is
    emptied once packed.

    A call that is BOTH a `**d` spread and carries literal keywords —
    `describe(**extra, o=[])` — is the exception to "no packing with a
    spread": the forwarded dict already sits at the callee's `**kwargs` slot
    (the last arg_pairs entry), and Python's answer is a NEW mapping of
    `d`'s entries plus the literal ones. Without this the literal keywords
    were silently DROPPED (the packing below is skipped for a spread and the
    arity already matched, so no padding ran), and `describe(**extra,
    o=[])` reported 2 entries where CPython reports 3
    (`funcs/26_kwargs_sorted_items`). Guarded on the forwarded dict being
    EXACTLY at the kwargs slot, so a literal keyword that names a fixed
    parameter is still bound to that parameter by the padding path."""
    _kwslot_for_pack = gen._func_kwargs_slot.get(fname)
    if _kwslot_for_pack is None:
        _kwslot_for_pack = gen._func_kwargs_slot.get(fname_raw, -1)
    if (call_has_spread and kwarg_dict and _kwslot_for_pack >= 0
            and len(arg_pairs) == _kwslot_for_pack + 1
            and gimple_ctypes.TypeLattice.is_dict(_as_str(arg_pairs[-1][0]))):
        _lit = gen._pack_kwargs_dict(kwarg_dict, kwarg_exprs)
        _dst = gen._rt_call('MojoDict *', 'mojo_dict_copy',
                            [_as_str(arg_pairs[-1][1])])
        gen._rt_void('mojo_dict_update', [_dst, _lit])
        arg_pairs = list(arg_pairs)
        arg_pairs[-1] = ('MojoDict *', _dst)
        kwarg_dict = {}
    if _kwslot_for_pack >= 0 and not call_has_spread:
        # Whether the callee ALSO declares a real `*args` before its
        # `**kwargs` (the `f(self, *args, **kwargs)` forwarding pattern,
        # which gets a concrete `MojoList *` C param) — as opposed to
        # `**kwargs` being its only vararg-style parameter (`def
        # f(**kwargs)`, exactly one `MojoDict *` C param; see
        # `_func_kwargs_has_vararg`'s own docstring). Defaults to True
        # (the old, always-pack-a-list-too behavior) when unknown, since
        # every call site that reaches this branch at all necessarily
        # has a `_func_kwargs_slot` entry, and both dicts are populated
        # together at the exact same registration site — this fallback
        # only matters for some other, not-yet-audited path that might
        # populate `_func_kwargs_slot` without its sibling.
        _has_vararg = gen._func_kwargs_has_vararg.get(
            fname, gen._func_kwargs_has_vararg.get(fname_raw, True))
        # The C-slot layout, when the definition is in this compile. It names
        # slot 2 of `def configure(name, retries=3, *extra, verbose=False,
        # **options)` as the `*args` list and slot 3 as `verbose`, which is
        # what lets the fill/default/trailing steps below put each value in
        # ITS OWN slot. See `_callee_slot_layout` for the measured swap this
        # prevents (params/30).
        _slot_names, _star_slot = (None, -1)
        if _has_vararg:
            _slot_names, _star_slot = _callee_slot_layout(
                gen, fname_raw, _kwslot_for_pack + 1)
        # `_n_fixed` is the number of parameters BEFORE the `*args` slot. The
        # old arithmetic (`kwslot - 1`) also counted every keyword-only
        # parameter that sits BETWEEN `*args` and `**kwargs`, so for
        # configure it was 3 instead of 2 and `verbose`'s default was filled
        # into the `extra` list slot.
        if _star_slot >= 0:
            _n_fixed = _star_slot
        else:
            _n_fixed = (max(0, _kwslot_for_pack - 1) if _has_vararg
                        else _kwslot_for_pack)
        _fixed_pairs = arg_pairs[:_n_fixed]
        _vararg_pairs = arg_pairs[_n_fixed:] if _has_vararg else []
        # Fewer positionals than named parameters before the `*args`/`**kw`
        # slots: each missing one is bound by its keyword if the call names
        # it, else by its default. Without this the packed dict was passed
        # in the first missing slot and that parameter's default landed in
        # the `**kw` slot (`def outer(items, groups=5, **kw)` called as
        # `outer(x, group=7)` received `kw == 5` and crashed on first use).
        if len(_fixed_pairs) < _n_fixed:
            _fill = _fill_named_slots_before_kwargs(
                gen, fname, fname_raw, _fixed_pairs, _n_fixed, kwarg_dict,
                _slot_names)
            if _fill is not None:
                _fixed_pairs = _fill.slot_pairs
                kwarg_dict = _fill.left_kwargs
        # The keyword-only parameters AFTER `*args` and before `**kwargs` are
        # their own C slots between the packed list and the dict. They are
        # filled like any named slot: by the keyword naming them, else their
        # default. Leaving them to the generic padding loop put them after
        # the dict (slot 3 held the dict, slot 4 `verbose`'s default, and
        # the call had one argument too many and the wrong ones).
        _trailing_pairs = []
        _trailing_left = {}
        if _star_slot >= 0 and _slot_names is not None:
            _tptypes = _callee_expected_params(gen, fname, fname_raw)
            _tdflt = {}
            for _td in (gen._func_param_defaults.get(fname)
                        or gen._func_param_defaults.get(fname_raw) or []):
                if isinstance(_td, tuple) and len(_td) == 2:
                    _tdflt[_as_str(_td[0])] = _td[1]
            for _si in range(_star_slot + 1, _kwslot_for_pack):
                _sn = _as_str(_slot_names[_si])
                _spt = _tptypes[_si] if _si < len(_tptypes) else 'int64_t'
                if _sn in kwarg_dict:
                    _trailing_pairs.append(kwarg_dict[_sn])
                elif _sn in _tdflt:
                    _trailing_pairs.append(
                        gen._default_expr_to_pair(_tdflt[_sn], param_ctype=_spt))
                else:
                    # A required keyword-only parameter the call omits: the
                    # call-site TypeError check (`_direct_call_binding_message`)
                    # has already raised for this shape, so the word here only
                    # keeps the C valid on the never-taken path.
                    _trailing_pairs.append(
                        (_spt, '0') if _is_pointer_ctype(_spt) else ('int', '0'))
            for _tk in kwarg_dict:
                if _as_str(_tk) not in _slot_names[_star_slot + 1:_kwslot_for_pack]:
                    _trailing_left[_tk] = kwarg_dict[_tk]
            kwarg_dict = _trailing_left
        _packed_dict_pair = ('MojoDict *',
                             gen._pack_kwargs_dict(kwarg_dict, kwarg_exprs))
        if _has_vararg:
            _lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
            _kind_bytes = []
            for _kp in range(len(_vararg_pairs)):
                _at = _as_str(_vararg_pairs[_kp][0])
                _av = _as_str(_vararg_pairs[_kp][1])
                _kind_bytes.append(_append_vararg_element(gen, _lst, _at, _av))
            if _kind_bytes:
                _pack_vararg_kinds(gen, _lst, ''.join(_kind_bytes))
            arg_pairs = _fixed_pairs + [('MojoList *', _lst)] \
                + _trailing_pairs + [_packed_dict_pair]
        else:
            # No `*args` slot at all: any leftover positional args (a
            # real Python-level TypeError against a kwargs-only
            # signature, but this codegen has no type-checker to catch
            # it earlier) have nowhere valid to go — pass them through
            # unchanged ahead of the single `MojoDict *` param rather
            # than silently discarding them, mirroring `_fixed_pairs`'
            # existing "leave it to the generic arity/coercion handling
            # further down" convention for a genuinely malformed call.
            _packed_dict_pair = ('MojoDict *',
                                 gen._pack_kwargs_dict(kwarg_dict, kwarg_exprs))
            arg_pairs = _fixed_pairs + _vararg_pairs + [_packed_dict_pair]
        kwarg_dict = {}

    return arg_pairs, kwarg_dict


def _lnc_bool(gen, arg_pairs: list) -> tuple[str, str] | None:
    """`bool(x)` with one argument: a container answers `len(x) != 0`, and every other value is converted through its own ctype to a truth value.

    One arm of `_lower_named_call`, which tests the condition and calls this."""
    _bt, _bv = arg_pairs[0]
    if _bt in gen._CONTAINER_LEN_FN:
        # GIMPLE-valid statement form, identical to
        # _ensure_bool_cond's own container branch (a bare
        # `len != 0` expression typed int is rejected as a "bogus
        # comparison result type").
        _n = gen._call_expr('int64_t', gen._CONTAINER_LEN_FN[_bt],
                             [(_bt, _bv)])
        _b = gen._new_temp('_Bool')
        _z = gen._new_temp('int64_t')
        gen._cast_into(_z, 'int64_t', '0')
        gen._binop_into(_b, _n, '!=', _z)
        return '_Bool', _b
    if (gimple_ctypes.TypeLattice.is_cstr(_bt)
            or (gimple_ctypes.TypeLattice.is_double(_bt) or gimple_ctypes.TypeLattice.is_c_float(_bt))
            or (gimple_ctypes.TypeLattice.is_word(_bt) and (
                gen._word_is_dyn(_bv) or _bv in gen._dyn_word_locals
                or _bv in getattr(gen, '_cur_untyped_params', ())
                or ginf.mixed_box_name(gen, _as_str(_bv))))) :
        # A string's truth is its length, a float's is `x != 0.0` (not
        # "its integer part is nonzero"), and a word of unknown kind's is
        # whatever the runtime finds there -- the one place that answers
        # all of these is `_ensure_bool_cond`, which `if x:` already uses,
        # so `bool(x)` and `if x:` cannot disagree. Measured: `bool(_mode)`
        # over the '' slot of a `(mode, recv)` unpack was True in the
        # compiled compiler (the pointer is not 0), and every dict loop
        # was lowered as an Int-keyed one.
        return '_Bool', gen._ensure_bool_cond(_bt, _bv)
    if gimple_ctypes.TypeLattice.ends_in_star(_bt):
        # A user-class instance with `__bool__`/`__len__` answers through the
        # object's protocol, exactly as `if obj:` does (`_ensure_bool_cond`
        # is the one place that rule lives). `classes/33`'s `bool(empty)`
        # printed the integer `1` because it fell through to the generic
        # `mojo_make_bool((int)ptr)` conversion below.
        _sn = gimple_exprtypes._struct_name_of(_bt)
        if _sn:
            _tb = ginf.struct_instance_truthiness(gen, _sn, _bt, _bv)
            if _tb is not None:
                return '_Bool', _tb
    return None


def _lnc_int(gen, arg_pairs: list) -> tuple[str, str] | None:
    """`int(x)` with one argument: parses the digits of a value the type tracking knows is a boxed string, converts through the value's ctype otherwise, and drops stale tracked types.

    One arm of `_lower_named_call`, which tests the condition and calls this."""
    at, av = arg_pairs[0]
    # A var statically declared int64_t but _actual_types-tracked as
    # 'char *' holds a BOXED STRING (e.g. a tuple-unpack slot typed by
    # the loop machinery's int64_t convention while the runtime value
    # came from `line.split(":")`). Python `int(x)` on it must PARSE
    # the digits — returning x unchanged leaked that same
    # _actual_types['char *'] entry into the enclosing expression,
    # where binary '+' then dispatched to string concatenation
    # (`mojo_str_from_int(old) + str_cat(...)`) instead of integer
    # addition; even type-correct consumers read the pointer bits as
    # the "int". Route through mojo_make_int, exactly like the
    # statically-char* `int("42")` case this special case already
    # handles. Real repro: Tools/scripts/summarize_stats.py's
    # load_raw_data: `stats[key.strip()] += int(value)`.
    if gimple_ctypes.TypeLattice.is_int_word_or_bool(at) and gimple_ctypes.TypeLattice.is_cstr(gen._actual_types.get(av)):
        cp = gen._cast('char *', f"{av}")
        _mk = gen._call_expr('int64_t', 'mojo_make_int', [('char *', cp)])
        gen._word_mark_int_word(_mk)
        gen._word_mark_boxed(_mk)
        return 'int64_t', _mk
    if gimple_ctypes.TypeLattice.is_double(at):
        return 'int64_t', gen._cast('int64_t', f"{av}")
    # A word of UNKNOWN KIND in an int64_t slot: the old pass-through
    # (`return av`) assumed every int64_t word is a plain integer, so a
    # string slice (`mojo_word_slice`), a kind-mixed list slot, or a
    # boxed double handed straight on: `result.replicated =
    # int(anno[10:-1])` in Tools/cases_generator/analyzer.py's make_uop
    # stored the string's ADDRESS, and the following
    # `for oparg in range(result.replicated):` loop spun forever
    # (bugs/COMPILE_FAIL_Tools_cases_generator_analyzer: a 170K-
    # generator/sec BlockStmt.tokens drain instead of CPython's 55ms).
    # `mojo_int_of_word` is the kind-aware read (its runtime comment
    # names the cases): identity for a genuinely numeric word, digit
    # parse for a bare or boxed string, truncation for a double box —
    # it also subsumes the former `av in _boxed_vals` special case
    # (mojo_box_int answered a boxed string with the pointer, the same
    # defect, and a None box with 0 where CPython raises).
    if gimple_ctypes.TypeLattice.is_word(at):
        _iow = gen._call_expr('int64_t', 'mojo_int_of_word',
                              [('int64_t', gen._ensure_local('int64_t', av))])
        # `mojo_int_of_word` ALWAYS yields an integer -- identity for a
        # numeric word, digit parse for a bare or boxed string, truncation for
        # a double box -- so its result is a PROVABLE int word and belongs in
        # `_int_word_vals` (see `_mark_known_int`'s contract: an operation that
        # cannot reinterpret its operands' bits may record its result). Without
        # this the word reached a dict site untracked, so `_char_to_cstr` fell
        # to its `_kw` placeholder and the runtime's range-guessing twin
        # decided the key; the INSERT of the same expression had already
        # stringified it (`mojo_cstr_or_int_str`), so the two sides keyed the
        # entry differently. Measured: `d = {int(id(a)): 'v'}; d[int(id(a))]`
        # stored under "140..." and looked up in the integer domain, returning
        # None -- or raising `unhashable type: 'list'` when a prior line made
        # the token's kind visible.
        gen._word_mark_int_word(_iow)
        # `int(<str>)` is unbounded in Python: the parse hands back an 'I' box
        # when the digits do not fit int64_t (strings/33). The int record above
        # keeps dict-key/range dispatch; this one makes every renderer ask the
        # box (`_gen_print`'s may-be-box arm, `mojo_repr_int`'s own box arm).
        gen._word_mark_boxed(_iow)
        return 'int64_t', _iow
    if (gimple_ctypes.TypeLattice.is_c_int(at) or gimple_ctypes.TypeLattice.is_bool(at)):
        return 'int64_t', gen._cast('int64_t', f"{av}")
    return None


def _lnc_minmax(gen, fname_raw: str, arg_pairs: list) -> tuple[str, str] | None:
    """`min(xs)` / `max(xs)` with one (non-key) argument: a single scalar folds to itself, and a container or generator is drained and scanned for its extreme element.

    One arm of `_lower_named_call`, which tests the condition and calls this."""
    at, av = arg_pairs[0]
    # `MojoGenerator *` is in this list for the same reason the other
    # containers are: `max(x for x in xs)` / `max(some_generator())` is
    # real Python, and _materialize_as_list drains it. Without the case
    # it fell through to the scalar ternary-fold below, which returned
    # the coroutine handle itself as the "maximum" (a hard crash on the
    # next use).
    if gimple_ctypes.TypeLattice.is_list(at) or gimple_ctypes.TypeLattice.is_dict(at) or gimple_ctypes.TypeLattice.is_set(at) \
            or gimple_ctypes.TypeLattice.is_generator(at) \
            or gimple_ctypes.TypeLattice.is_cstr(at) \
            or gimple_ctypes.TypeLattice.is_int_word_or_voidp(at):
        # `min(a_dict)`/`max(a_set)` is real Python (min/max KEY, or
        # element) — DESIGN.html R1/R5, shares _materialize_as_list.
        #
        # A `str` is in this list for the same reason: Python iterates it as
        # 1-char strings, and _materialize_as_list's `char *` arm builds
        # exactly that list. Without the case `min("hello")` lowered to
        # `mojo_min(_slit_...)` — the string POINTER handed to a function that
        # reads its argument as a `MojoList *` header — so `print(min("hello"),
        # max("hello"))` SIGSEGV'd inside `_mojo_sort_kind` (containers/29).
        # (The one-arg `_STRINGY` fold below cannot take it: that arm is the
        # two-or-more-argument lexicographic compare.)
        lp = gen._materialize_as_list(at, av)
        # The ELEMENT type of the list actually being scanned, not of `av`:
        # for a dict/set/generator that is the materialized view, and for a
        # str it is the char list `_materialize_as_list` just built (whose
        # element record is 'char *'). Reading it off `av` missed both — a
        # str's own name records nothing, so `min("hello")` would have kept
        # the unkinded int compare even once materialized.
        _ek = gimple_ctypes._elem_type_of(gen, lp)
        if gimple_ctypes.TypeLattice.is_double(_ek):
            # A MIXED numeric list's winner keeps its OWN kind: Python returns
            # the winning argument, not a value converted to the list's
            # promoted type, so `max([3, 3.0, 2])` is the int 3 while the
            # double-typed call below can only answer 3.0 (containers/29).
            # `_word_has_slot_kinds` is exactly "this value's slots disagree",
            # which is the only case where the promoted type is not the
            # answer; a homogeneous float list keeps the plain double call.
            if gen._word_has_slot_kinds(_as_str(av)) or gen._word_has_slot_kinds(_as_str(lp)):
                return _lnc_minmax_word(gen, fname_raw, lp)
            return 'double', gen._call_expr(
                'double', f"mojo_{fname_raw}_double", [('void *', lp)])
        # The element kind the call site knows (a tuple or str list): a tuple records no per-slot
        # kind, so the runtime cannot order it by content. 'l' tuples, 'p' strings.
        _kc = 'l' if (_ek and gimple_ctypes.TypeLattice.is_list(_ek)) else (
            'p' if (_ek and gimple_ctypes.TypeLattice.is_cstr(_ek)) else None)
        if _kc is not None:
            # The RESULT of min/max over a str or tuple list is a WORD that
            # holds that element: the runtime returns the slot's own pointer.
            # Declaring it int64_t made a consumer treat a str result as an
            # integer -- `min(["b","a"]), max(["b","a"])` built a tuple whose
            # slots were int64_t, so its repr printed the two string POINTERS
            # as decimals. The C type is the codegen's statement about what
            # the word is, and for these two kinds it is the pointer.
            _rt = 'MojoList *' if _kc == 'l' else 'char *'
            _rv = gen._call_expr(
                'int64_t', f"mojo_{fname_raw}_kinded", [('void *', lp), ('int', f"'{_kc}'")])
            return _rt, gen._cast(_rt, _rv)
        return 'int64_t', gen._call_expr(
            'int64_t', f"mojo_{fname_raw}", [('void *', lp)])
    if gimple_ctypes.TypeLattice.is_bytes(at):
        # Iterating `bytes` yields its INTEGERS, so `max(b'abc')` is the
        # largest byte value, 99. The `MojoList *` list above is not in
        # this branch's condition, so a bytes argument fell to the
        # scalar ternary-fold further down, which treated the
        # `MojoBytes *` as a number and compared its ADDRESS:
        # `max(b'abc')` printed a heap pointer and `min(b'abc')` printed
        # 0 — the same value `min` prints for a genuinely-zero argument.
        return 'int64_t', gen._call_expr(
            'int64_t', f'mojo_bytes_{fname_raw}', [('MojoBytes *', av)])
    return None


def _lnc_minmax_word(gen, fname_raw: str, lp: str) -> tuple[str, str]:
    """`min(list)`/`max(list)` answered as the winning slot's own KINDED WORD.

    `mojo_min_word`/`mojo_max_word` return `mojo_list_get_boxed`'s answer for
    the winning slot: a bare int verbatim, every other kind a box the print and
    repr paths already spell by its kind. That is what Python returns — the
    argument itself — where a value converted to the list's element type loses
    the kind. The caller marks the result the same way `_gen_for_list` marks a
    loop target read from a kind-mixed list, so every consumer asks the word
    rather than trusting one C type.

    One arm of `_lnc_minmax`, which tests the condition and calls this."""
    _t = gen._call_expr('int64_t', f"mojo_{fname_raw}_word", [('void *', lp)])
    gen._word_mark_boxed(_t)
    gen._word_mark_dyn(_t)
    return 'int64_t', _t


def _lnc_minmax_default(gen, fname_raw: str, node, arg_pairs: list):
    """`min(xs, default=d)` / `max(xs, default=d)`: the default only when the iterable is EMPTY.

    The keyword used to be dropped entirely, so `max([], default="none")`
    compiled to a plain `mojo_max` over an empty list and printed `0`
    (containers/29). Both sides of the branch are the same KINDED WORD —
    the extreme's own kind from `mojo_min_word`/`_max_word`, the default's from
    the shared `box_word_value` — because the two can be of different types
    (`max(xs, default=None)` over a list of strings), and a single C type for
    the result is exactly the guess that would lose one of them. Returns None
    for an argument shape `_lnc_minmax` does not own, so the ordinary paths
    decide it.

    One arm of `_lower_named_call`, which tests the condition and calls this."""
    at, av = arg_pairs[0]
    if not (gimple_ctypes.TypeLattice.is_list(at) or gimple_ctypes.TypeLattice.is_dict(at)
            or gimple_ctypes.TypeLattice.is_set(at)
            or gimple_ctypes.TypeLattice.is_generator(at)
            or gimple_ctypes.TypeLattice.is_cstr(at)
            or gimple_ctypes.TypeLattice.is_int_word_or_voidp(at)):
        return None
    default_expr = None
    for _k, _v in (getattr(node, 'kwargs', []) or []):
        if _k == 'default':
            default_expr = _v
    if default_expr is None:
        return None
    dt, dv = gen.lower_expr(default_expr)
    lp = gen._materialize_as_list(at, av)
    res = gen._new_temp('int64_t')
    n = gen._new_temp('int64_t')
    gen._rt_into(n, 'mojo_list_len', [f"{lp}"])
    zero = gen._new_val('int64_t', '(int64_t)0')
    empty = gen._cmp(n, '==', zero)
    bb_empty = gen._new_bb(); bb_value = gen._new_bb(); bb_after = gen._new_bb()
    gen._cond_goto(empty, bb_empty, bb_value)
    gen._emit_label(bb_empty)
    # The default as the same kinded word the non-empty arm answers with: a
    # str/float/bool/None is BOXED by its kind (so print/repr read it back as
    # that value), an int is its own word, a container its pointer.
    _dv, _ = ginf.box_word_value(gen, default_expr, dt, dv)
    gen._copy(res, _dv)
    gen._goto(bb_after)
    gen._emit_label(bb_value)
    _w = gen._call_expr('int64_t', f"mojo_{fname_raw}_word", [('void *', lp)])
    gen._copy(res, _w)
    gen._goto(bb_after)
    gen._emit_label(bb_after)
    gen._word_mark_boxed(res)
    gen._word_mark_dyn(res)
    return 'int64_t', res


def _lnc_abs(gen, arg_pairs: list) -> tuple[str, str] | None:
    """`abs(x)` with one argument: every integer ctype is inlined as a conditional negation and every float ctype as a conditional sign flip, so libc `abs` never sees a narrowed integer type.

    One arm of `_lower_named_call`, which tests the condition and calls this."""
    at, av = arg_pairs[0]
    # EVERY integer ctype, not just int64_t/long long. A narrower one
    # ('int' from a bool-typed comparison, 'int32_t' from an explicit
    # annotation) used to fall through to the real libc `abs`, whose
    # gimplified builtin gimple then refused to convert into the
    # int64_t local it was assigned to — "invalid conversion in gimple
    # call" at the enclosing statement, pointing at the wrong line
    # entirely. The inline has no such overload problem: it is an
    # ordinary conditional expression, widened once at the end.
    if at in _SCALAR_FLOAT_TYPES:
        # abs() of a FLOAT, not just an integer. This used to fall
        # through to the libc `abs`, which truncates to int: `abs(-3.5)`
        # returned `3` where CPython returns `3.5`. Wrong with no error
        # at all -- the one failure mode a test suite catches last --
        # and every float `abs()` in the tree hit it.
        #
        # Through `mojo_abs_double` (fabs), NOT the inline conditional
        # negation this used to emit: `-0.0 < 0` is false, so the inline
        # answered `-0.0` where CPython's `abs(-0.0)` is `0.0`
        # (flow/24). The double round-trip is exact for every float type
        # here (abs only clears a sign bit), so no precision is lost.
        v = gen._ensure_local(at, av)
        return at, gen._cast(at, gen._call_expr(
            'double', 'mojo_abs_double', [('double', gen._cast('double', v))]))
    if at in _SCALAR_INT_TYPES or at == 'long long' or gimple_ctypes.TypeLattice.ends_in_star(at):
        v = gen._ensure_local('int64_t', av if not gimple_ctypes.TypeLattice.ends_in_star(at)
                               else gen._cast('int64_t', f"{av}"))
        zero = gen._new_val('int64_t', '(int64_t)0')
        neg  = gen._cmp(v, '<', zero)
        negv = gen._new_val('int64_t', f'-{v}')
        return 'int64_t', gen._new_val('int64_t', f'{neg} ? {negv} : {v}')
    return None



def _imported_function_param_defaults(gen, bare_name: str) -> list:
    """`[(name, default_node), ...]` of the free function `bare_name` as the
    module this compile pinned for it defines it; `[]` for no pin, an ambiguous
    one, a function with no defaults, or an overload set.

    `_func_param_defaults` is keyed by the C symbol (`<qualifier>_<name><hash>`)
    and filled while the definer compiles, so a call site whose hash was taken
    earlier, or whose module compiled first in an import cycle, found nothing
    and padded `0`/NULL: the self-hosted compiler lost `indent: int = 2` of
    `build.assign(...)` and wrote every statement at column 0. The pin
    (`_note_own_func_home`) is made by the call's own `<alias>.<fn>` or
    `from M import fn` resolution, before the call lowers."""
    if bare_name in gen._local_top_level_func_names:
        # A def of this module's own answers the bare name (its defaults are
        # registered by its own pass); the pin below may name a homonym.
        return []
    _ref = None
    _stack = gen._import_scope_stack
    for _si in range(len(_stack) - 1, -1, -1):
        _frame = _as_dict(_stack[_si])
        if bare_name in _frame:
            _ref = _as_str(_frame[bare_name])
            break
    if _ref is None:
        _own = _as_dict(gen._own_imported_func_home)
        if bare_name in _own:
            _ref = _as_str(_own[bare_name])
    if not _ref or _ref == gimple_codegen._AMBIGUOUS_FUNC_HOME:
        return []
    _stmts = gen._parsed_import(_ref)[2] or []
    _defs = [s for s in _stmts
             if isinstance(s, gimple_ctypes.FunctionDef) and _as_str(s.name) == bare_name]
    if len(_defs) != 1:
        return []
    return param_default_pairs(getattr(_defs[0], 'param_defaults', None) or {})


def _lnc_keyword_only_check(gen, fname_raw: str, node) -> tuple[str, str] | None:
    """Refuse a call that violates the callee's KEYWORD-ONLY parameters, the
    way CPython does: a positional argument for a parameter declared after a
    bare `*`, or a required keyword-only parameter the call never names.

    Both facts are static once the callee's declaration is known, so this is a
    compile-time decision and the emitted code is the runtime's own TypeError
    (`mojo_raise_type_error`), which the enclosing `try`/`except TypeError`
    catches exactly as it would from CPython. Before this the surplus
    positional arguments were silently DROPPED (the arity truncation) and a
    missing one arrived as 0, so `area(3, 4)` and `area(height=2)` against
    `def area(*, width, height=1)` both printed a number (params/08).

    Returns a `(ctype, value)` pair when it raised — the caller returns it
    instead of emitting the call. Only a plain, uniquely named, undecorated
    callee of THIS module is asked (`_analysis_funcs`); anything else keeps the
    previous behaviour, which is the same conservative line every other
    signature-based padding site draws.
    """
    _fn = (getattr(gen, '_analysis_funcs', None) or {}).get(_as_str(fname_raw))
    if _fn is None:
        return None
    _kwonly = [gimple_ctypes._as_str(_k) for _k in (getattr(_fn, 'kwonly', None) or [])]
    if not _kwonly:
        return None
    _params = getattr(_fn, 'params', None) or []
    _n_pos = 0
    _has_star_args = False
    for _p in _params:
        _pn = gimple_ctypes._as_str(_p[0] if isinstance(_p, (tuple, list)) else _p)
        if _pn.startswith('*'):
            if not _pn.startswith('**'):
                _has_star_args = True
            break
        _n_pos += 1
    _kwargs = {gimple_ctypes._as_str(_kn) for _kn, _ke in (getattr(node, 'kwargs', None) or [])}
    _msg = None
    # A `*args` pack absorbs every surplus positional, so only the bare-`*`
    # spelling can reject one.
    if not _has_star_args and len(getattr(node, 'args', None) or []) > _n_pos:
        _msg = (f"{_as_str(fname_raw)}() takes {_n_pos} positional argument"
                f"{'' if _n_pos == 1 else 's'} but {len(node.args)} were given")
    if _msg is None:
        _dflts = getattr(_fn, 'param_defaults', None) or {}
        _missing = [k for k in _kwonly
                    if k not in _kwargs and _dflts.get(k) is None]
        if _missing:
            _msg = (f"{_as_str(fname_raw)}() missing required keyword-only "
                    f"argument: '{_missing[0]}'")
    if _msg is None:
        return None
    gen._emit_call('void', '', 'mojo_raise_type_error',
                   [('char *', gen._intern_string(gimple_ctypes._c_escape(_msg)))])
    return 'int64_t', gen._new_val('int64_t', '0')


def _lnc_pad_args(gen, fname_raw: str, node: gimple_ctypes.CallExpr, _call_has_spread: bool, arg_pairs: list, expected_params: list, fname: str, kwarg_dict: dict) -> tuple[str, str] | None:
    """`f(...)` that supplies fewer positional arguments than the callee declares: pads each missing slot with the parameter's recorded default, or a typed NULL for a pointer parameter.

    One arm of `_lower_named_call`, which tests the condition and calls this."""
    # The ORIGINAL keyword expressions, so a literal kwarg whose lowered type
    # is ambiguous (`None`/`False`/a nested container) is stored with its real
    # kind by the one shared dict store (see `_pack_kwargs_dict`). Without a
    # map this padding path asks for the type-only dispatch, which stores
    # every `None` as int 0 and every nested dict as its address — and the
    # name `kwarg_exprs` was previously read HERE, where nothing bound it
    # (a NameError on the self-hosted closure's padding path).
    _kwx: dict = {}
    for _kwn_x, _kexpr_x in (getattr(node, 'kwargs', None) or []):
        _kwx[_as_str(_kwn_x)] = _kexpr_x
    kwarg_values = list(kwarg_dict.values()) if kwarg_dict else []
    # Free-function param defaults: `def greet(name: String = "world")`
    # called as `greet()` must pad with "world", not NULL/0.
    _dflts = gen._func_param_defaults.get(fname) or gen._func_param_defaults.get(fname_raw) or []
    if not _dflts:
        _dflts = _as_dict(gen._csym_defaults).get(fname) or _imported_function_param_defaults(gen, fname_raw)
    _dflt_by_pos = {pn: _dv for pn, _dv in _dflts}
    # `param_defaults` only holds entries for params THAT HAVE one,
    # starting at the first defaulted position — i.e. the last
    # len(_dflts) slots (a leading required param like
    # `check_like(name, ok=True)` shifts the run off zero, and plain
    # `_dflts[_pos]` indexing then missed every time, padding the
    # omitted arg with 0 — BUG-2026-020).
    _first_dflt = len(expected_params) - len(_dflts)
    # `**kwargs` slot: pack the LITERAL keyword arguments into a real
    # MojoDict (see _func_kwargs_slot). `f(**d)` forwarding is a
    # different shape — the parser flattens the spread into a single
    # positional arg, so it never reaches this padding loop.
    _kw_slot = gen._func_kwargs_slot.get(fname)
    if _kw_slot is None:
        _kw_slot = gen._func_kwargs_slot.get(fname_raw, -1)
    # `f(a, b, **fwd)` forwarding shape: `fwd` already landed as the
    # LAST arg_pairs entry (a real MojoDict*, not literal kwargs --
    # `_lower_UnaryOp`'s spread pass-through), but when the callee has
    # one or more keyword-only params (with defaults) between the
    # last fixed positional and its own trailing `**kwargs` slot
    # (e.g. c_parser/info.py's `_fix_filename(filename, relroot, *,
    # formatted=True, **kwargs)`), `len(arg_pairs) < _kw_slot` here --
    # the loop below used to treat the forwarded dict as filling the
    # NEXT missing slot positionally (silently binding the real
    # kwargs dict to `formatted` instead of `kwargs`) and then
    # fabricate a brand new EMPTY dict for the real `**kwargs` slot,
    # losing every forwarded override and shifting the tail of the
    # signature by one (GCC: "makes pointer from integer without a
    # cast" on `formatted`/whatever else came after). Set the real
    # forwarded dict aside here so it lands at its own slot below
    # instead of a freshly-packed empty one.
    _fwd_kw_pair = None
    if (_call_has_spread and arg_pairs and gimple_ctypes.TypeLattice.is_dict(arg_pairs[-1][0])
            and node.args and isinstance(node.args[-1], gimple_ctypes.UnaryOp)
            and node.args[-1].op == '**'
            and 0 <= len(arg_pairs) - 1 < _kw_slot):
        _fwd_kw_pair = arg_pairs.pop()
    _kwn_names = _kwarg_param_names(gen, fname_raw, fname, len(expected_params), kwarg_dict)
    _pos = len(arg_pairs)
    while _pos < len(expected_params):
        # A `'...'` packing sentinel is not a fillable parameter: the vararg
        # packing pass (`_emit_call`'s own `'...'` arm, or
        # `_pack_vararg_trailing_params` upstream for a mid-list sentinel)
        # emits the `MojoList *` pair for this slot, and padding it with 0
        # made the callee see a PHANTOM element when no extra argument was
        # passed — `show("a")` against `def show(first, *rest)` gave
        # `rest == [0]` where CPython gives `rest == ()` (bugs/CODEGEN_
        # varargs_count_wrong_and_star_elements_unboxed). Skip the slot and
        # keep padding the trailing keyword-only params that follow it.
        if _as_str(expected_params[_pos]) == '...':
            _pos += 1
            continue
        if _kw_slot >= 0 and _pos == _kw_slot:
            arg_pairs.append(_fwd_kw_pair if _fwd_kw_pair is not None
                              else ('MojoDict *',
                                    gen._pack_kwargs_dict(kwarg_dict,
                                                          _kwx)))
            kwarg_values = []
            _pos += 1
            continue
        if _kwn_names is not None:
            _kwn_here = _ggc_as_str(_kwn_names[_pos])
            if _kwn_here in kwarg_dict:
                arg_pairs.append(kwarg_dict[_kwn_here])
                _pos += 1
                continue
        elif kwarg_values:
            arg_pairs.append(kwarg_values.pop(0))
            _pos += 1
            continue
        # Map the missing positional slot to its param name via the
        # C-type-list position (param names aren't in expected_params).
        _dv = None
        if _dflts and 0 <= _pos - _first_dflt < len(_dflts):
            _dv = _dflts[_pos - _first_dflt][1]
        # `expected_params[_pos]` is this slot's DECLARED parameter type,
        # and it is what decides the shape of "no value": for a POINTER
        # parameter the padding has to be a typed NULL, because an integer
        # 0 handed to a `char *` is coerced through
        # `mojo_cstr_or_int_str` into the one-character string "0" — a
        # true, non-null pointer. That is not hypothetical: it made every
        # `self._expect("LPAREN")` in the self-hosted parser believe a
        # value had been passed (`Parser._expect(self, kind, value: str =
        # None)`), so the parser refused every file with "Expected '0'
        # got ')'". See `_default_expr_to_pair`'s `param_ctype`.
        _pct = (expected_params[_pos]
                if 0 <= _pos < len(expected_params) else None)
        if _dv is not None:
            arg_pairs.append(gen._default_expr_to_pair(_dv, param_ctype=_pct))
        elif _is_pointer_ctype(_pct):
            arg_pairs.append((_pct, '0'))
        else:
            arg_pairs.append(('int', '0'))
        _pos += 1
    return None


def _lnc_unknown(gen, fname_raw: str, fname: str) -> tuple[str, str] | None:
    """`f(...)` where `f` resolves to no known function: an unresolved import alias is called through its imported C symbol, and any other unknown name is taken as a bool-valued builtin or gets a forward declaration.

    One arm of `_lower_named_call`, which tests the condition and calls this."""
    _stub_key = gimple_ctypes._stub_guard_name(fname)
    if fname_raw in gen._unresolved_import_aliases:
        # See bugs/hard/CODEGEN_aliased_external_import_no_backing_
        # symbol.md: a name imported from a module load_module()
        # couldn't resolve (relative import, or a real external/
        # unmodeled package) will NEVER get a real definition
        # anywhere in this compile — unlike the ordinary "unknown
        # name" case just below (ret_type=int64_t bare forward
        # decl), which is fine because it's typically a same-TU
        # forward reference that a real definition follows later.
        # A bare decl here just moves the failure to link time
        # ("undefined symbols for architecture arm64"), exactly
        # the same shape _lower_struct_method_call's own auto-stub
        # path already hit and fixed (weak definition instead of
        # decl-only) for the analogous "inherited from an
        # unmodeled base class" case.
        _stub_decl = (f'#ifndef {_stub_key}\n#define {_stub_key}\n'
                      f'__attribute__((weak)) int64_t {fname} (...) '
                      f'{{ mojo_print ((char *)"{fname_raw}: unavailable in compiled mode '
                      f'(imported from an unresolved external/relative module)"); '
                      f'return (int64_t)0; }}\n#endif')
    else:
        # See the _unresolved_import_aliases branch just above for
        # the general reasoning (bugs/hard/CODEGEN_aliased_
        # external_import_no_backing_symbol.md). This is the SAME
        # "declared but never defined" shape for the remaining
        # _is_unknown cases (Python builtins this codegen has no
        # lowering for — `vars`/`bytes`/`hash`/`next`/`object`/
        # `divmod`/`callable`/... — and the "bracket params,
        # implicit fnptrs" placeholders the comment above
        # mentions). By construction, anything reaching this branch
        # is NOT in func_return_types — and every top-level
        # function's return type is pre-registered in an earlier
        # pass (well before any function body is lowered, see
        # gen_module's Pass 1/1.3 registration), so a genuine
        # same-TU forward reference to a function defined later in
        # this file can never actually reach `_is_unknown=True` —
        # only a name that will NEVER be defined anywhere in this
        # compile does. A bare decl here was therefore never
        # actually saving anything: it only postponed today's
        # inevitable "implicit declaration" compile failure into an
        # equally inevitable "undefined symbols" LINK failure for
        # any such name that's actually called at runtime (dead/
        # never-called placeholders are unaffected either way).
        # Confirmed empirically via the full quality gate (compile_
        # stdlib.py 664/664 unchanged, 0 new skips) before landing.
        # A name imported from a module this closure DOES compile can still
        # reach this arm in a temp_gen that has not registered the import's
        # signature yet, while another temp_gen emits the real call. The stub
        # then gets `int64_t fire_compiler__as_list_9f63a2 (...)` and the
        # DEFINITION `MojoList * ... (int64_t)` is a hard "conflicting types"
        # error — and every call site in the first temp_gen is typed
        # `int64_t`, which is the cascade of "assignment to 'MojoList *' from
        # 'int64_t'" throughout the closure (`_as_list` alone accounts for most
        # of them). Ask the definer's own published return type; use it for
        # the stub (a matching-return, no-prototype weak definition is
        # compatible with the real prototype) and keep the int64_t default
        # only when nothing is known.
        _stub_rt = 'int64_t'
        _stub_sig = '...'
        _decl_only = False
        try:
            _home_rt = gen._func_return_type_for_call(fname_raw, '')
        except Exception:
            _home_rt = ''
        if (isinstance(_home_rt, str) and _home_rt
                and not gimple_ctypes.TypeLattice.is_word(_home_rt)
                and not _home_rt.startswith('MojoTuple_')):
            _stub_rt = _home_rt
            # ...and the DEFINER's parameter list, because this gcc reads a
            # bare `(...)` as a NON-VARIADIC zero-parameter prototype in C23:
            # `MojoList *f(...)` then conflicts with the real
            # `MojoList *f(int64_t)`. With both halves known the symbol IS
            # defined somewhere in this closure, so the entry here must be a
            # DECLARATION: a weak DEFINITION beside the strong one in one TU
            # is `redefinition of ...` (gcc 15), and the declaration is what
            # gives the call sites in this region the right return type (the
            # `_as_list` cascade). The weak body remains for a genuinely
            # unresolved name, where nothing else defines it.
            try:
                import mojo.backend_gimple.emit_funcs as _ggf_hp
                _home_pts = _ggf_hp._effective_param_types(gen, fname_raw)
            except Exception:
                _home_pts = None
            if _home_pts and '...' not in [_as_str(_hp) for _hp in _home_pts]:
                _stub_sig = ', '.join([_as_str(_hp) for _hp in _home_pts])
                _decl_only = True
        if _decl_only:
            _stub_decl = (f'#ifndef {_stub_key}\n#define {_stub_key}\n'
                          f'extern {_stub_rt} {fname} ({_stub_sig});\n#endif')
        else:
            _stub_decl = (f'#ifndef {_stub_key}\n#define {_stub_key}\n'
                          f'__attribute__((weak)) {_stub_rt} {fname} ({_stub_sig}) '
                          f'{{ mojo_print ((char *)"{fname_raw}: unavailable in compiled mode"); '
                          f'return ({_stub_rt})0; }}\n#endif')
    if _stub_decl not in gen._elaborated_externs:
        gen._elaborated_externs.append(_stub_decl)
    return None


def _local_overload_call_symbol(gen, fname_raw: str, node: gimple_ctypes.CallExpr):
    over = getattr(gen, '_local_def_overloads', None) or {}
    nodes = over.get(fname_raw)
    if not nodes or len(nodes) < 2:
        return None
    return _choose_overload_symbol(gen, fname_raw, node, nodes, None)


def _imported_overload_home_module(gen, fname_raw: str):
    """The ABSOLUTE module that DEFINES the overloads a `from <module> import <fname_raw>`
    statement of this module names (a relative import such as `from ._macos import f` is
    followed to its defining module through any package re-export), or None. A wildcard or
    no import of the name gives None."""
    from mojo.middle.funcs_shared import _find_symbol_home_module
    for _st in getattr(gen, '_current_module_stmts', None) or []:
        if type(_st).__name__ == 'FromImportStmt' and not _st.wildcard:
            if any(str(_n) == fname_raw for _n, _a in (_st.names or [])):
                _home = _find_symbol_home_module(gen, str(_st.module), fname_raw, 'fn', want_abs=True)
                return str(_home or _st.module)
    return None


def _imported_overload_call_symbol(gen, fname_raw: str, node: gimple_ctypes.CallExpr, arg_ctypes=None):
    """The C symbol for a call to an IMPORTED free function that its home module
    defines more than once, or None when the name is not such an overload set.

    The import scan keeps one entry per name, and a name defined more than once
    is recorded as a variadic `name(...)` stub, so the caller had no signature to
    name the overload by (`stdlib/std/collections/bitset.mojo` calls
    `unsafe_memset_zero(ptr, count)` and got the bare stub). The overloads are
    read from the home module's own parsed statements instead. A generic template
    (`comptime_params`) is not a plain callee, so it is left out of the choice; a
    name with a single plain overload and a generic one still chooses the plain
    one, since the generic cannot be called without its brackets."""
    # Only where the import scan gave up on the name and emitted the variadic stub
    # (that is the case that leaves the call with no overload to name), and never
    # for a name with a builtin mapping (`abort`, `print`): those keep their builtin.
    _ent = (getattr(gen, 'imported_symbols', None) or {}).get(fname_raw) or {}
    if not str(_ent.get('signature') or '').endswith('(...)') or fname_raw in gen.BUILTIN_VALUE_MAP:
        return None
    _mod = None
    for _st in getattr(gen, '_current_module_stmts', None) or []:
        if type(_st).__name__ == 'FromImportStmt' and not _st.wildcard:
            if any(str(_n) == fname_raw for _n, _a in (_st.names or [])):
                _mod = str(_st.module)
                break
    if _mod is None:
        return None
    # The named module may only re-export the name (a package `__init__.mojo`); the
    # overloads live in the module that DEFINES it.
    _home_name = _find_symbol_home_module(gen, _mod, fname_raw, 'fn', want_abs=True) or _mod
    _mod = _home_name
    _home = gen._parsed_import(_mod)[2] or []
    _all = [h for h in _home if type(h).__name__ == 'FunctionDef' and str(h.name) == fname_raw]
    _plain = [h for h in _all if not getattr(h, 'comptime_params', None)]
    if not _plain or len(_all) < 2:
        return None
    _fit = [h for h in _plain if len(h.params) == len(node.args)]
    if arg_ctypes is None:
        # Without the argument C types only a single arity match is decided: two
        # plain overloads of one arity differ only in argument types, which are not
        # known yet (`b64encode("a")`: a string and a byte span both take one
        # argument), so the call keeps the stub rather than a guess.
        if len(_fit) != 1:
            return None
        return _choose_overload_symbol(gen, fname_raw, node, _fit, _mod)
    # With the lowered argument C types, the choice is the one arity match whose
    # parameter C types are exactly the arguments': `time.sleep(1.5)` against
    # `(Float64)` and `(Int)`. Anything else (none, or two) keeps the stub.
    if len(_fit) == 1:
        return _choose_overload_symbol(gen, fname_raw, node, _fit, _mod)
    def _norm(t):
        # A literal lowers to C `int`; Mojo's Int (and every integer parameter) is
        # the 64-bit word. Both are the same argument for this choice.
        _c = gimple_ctypes.c_client_callable_ctype(t)
        return 'int64_t' if gimple_ctypes.TypeLattice.is_c_int(_c) else _c
    _want = [_norm(t) for t in arg_ctypes]
    _exact = []
    for h in _fit:
        _pts = [_norm(t) for t in gen._home_signature_ctypes(_mod, h)]
        if _pts == _want:
            _exact.append(h)
    if len(_exact) != 1:
        return None
    return _choose_overload_symbol(gen, fname_raw, node, _exact, _mod)


def _choose_overload_symbol(gen, fname_raw: str, node, nodes, home):
    """Choose one overload of FNAME_RAW for NODE among NODES and return its C
    symbol. HOME is the defining module for an imported overload set (its nodes'
    parameter types are read as the home unit types them, and the chosen overload
    is declared here, since its definition lives in another unit), or None for a
    module's own overloads (defined in this translation unit)."""
    """The C symbol for a call to one of THIS module's own same-named free
    functions, or None when the name is not an overload set.

    A module may declare two overloads of one free function
    (`def pick(x: Int)` / `def pick(x: Bool)`,
    `std/bit/mask.mojo`'s `splat`, `std/memory/memory.mojo`'s `_free`).
    Both definitions now emit, each under the symbol its own parameter
    signature mangles to; the call must name ONE of them. The selection is
    `_resolve_overload` — the same arity/keyword/argument-type scorer the
    struct-method and imported-overload paths use — over candidate dicts
    built from the defining nodes. A truly indistinguishable pair falls
    back to the first in declaration order, which is also the canonical
    cross-module signature (see emit_funcs._def_is_canonical), so the call
    still names a definition that exists rather than a bare stub."""
    cands = []
    for n in nodes:
        pnames = []
        _raw_pts = (gen._home_signature_ctypes(home, n) if home is not None
                    else gen._signature_ctypes(n.params, n))
        pts = [gimple_ctypes.c_client_callable_ctype(t) for t in _raw_pts]
        star_idx = -1
        for _ppn, _ppt in n.params:
            pnames.append(_as_str(_ppn).lstrip('*'))
            if star_idx < 0 and _ppn.startswith('*') and not _ppn.startswith('**'):
                star_idx = len(pnames) - 1
        defaults = getattr(n, 'param_has_default', None) or {}
        _real = [(pn, pt) for pn, pt in n.params
                 if not (pn.startswith('*') and not pn.startswith('**'))]
        if star_idx >= 0:
            _pre = n.params[:star_idx]
            min_arity = 0
            for _pn, _pt in _pre:
                if _pn not in defaults:
                    min_arity += 1
            max_arity = float('inf')
            pts = [c for c in pts if c != '...']
        else:
            min_arity = 0
            for _pn, _pt in _real:
                if _pn not in defaults and not _pn.startswith('**'):
                    min_arity += 1
            max_arity = len(_real)
        cands.append({
            'overload_id': '',
            'param_names': pnames,
            'param_ctypes': pts,
            'min_arity': min_arity,
            'max_arity': max_arity,
            'has_varargs': star_idx >= 0,
            'pre_star_count': star_idx if star_idx >= 0 else None,
        })
    # Prefer a candidate that is NOT the function currently being emitted.
    # A source call to one's own name inside one's own body is normally a
    # call to a DIFFERENT overload (`to_integer(...)` inside `to_integer`), and
    # when type erasure cannot separate two overloads (`b64encode(span)`
    # inside a sibling `b64encode`) choosing self would emit a self-recursive
    # body with the wrong arity. Only when every surviving candidate is the
    # enclosing function does this stay a genuine recursive call.
    _cur_node = getattr(gen, '_current_func_node', None)
    _nonself = []
    _nonself_nodes = []
    for _ci in range(len(cands)):
        if nodes[_ci] is not _cur_node:
            _nonself.append(cands[_ci])
            _nonself_nodes.append(nodes[_ci])
    chosen = None
    if _nonself:
        chosen = _resolve_overload(gen, _nonself, node.args,
                                   getattr(node, 'kwargs', None))
    if chosen is not None:
        cands = _nonself
        nodes = _nonself_nodes
    else:
        chosen = _resolve_overload(gen, cands, node.args,
                                   getattr(node, 'kwargs', None))
    # Recover the NODE by candidate identity. Never carry the FunctionDef
    # inside the candidate dict: the self-hosted backend erases a dict's
    # values to one boxed word, so a node stored there comes back as an
    # opaque int and `_func_csym` would read its fields off that word.
    _def = nodes[0]
    for _ci in range(len(cands)):
        if cands[_ci] is chosen:
            _def = nodes[_ci]
            break
    if home is not None:
        # An imported choice must fit the call's arity. `_resolve_overload` picks a
        # best candidate even when none fits, and a wrong pick here would emit a
        # prototype the call cannot satisfy ("too few arguments"); decline instead,
        # and the call keeps the variadic stub it had.
        # The imported call path does not fill a chosen overload's defaults, so the
        # call must supply every parameter itself: a defaulted or keyword-only
        # overload is declined (`assert_equal(a, b)` against `(lhs, rhs, msg="",
        # *, location=None)` would be emitted with two of four arguments).
        _plain_params = [pn for pn, _pt in _def.params]
        if any(str(pn).startswith('*') for pn in _plain_params) or len(node.args) != len(_plain_params) \
                or (getattr(node, 'kwargs', None) or []):
            return None
        if any(_def.param_has_default.get(pn) for pn in _plain_params) if getattr(_def, 'param_has_default', None) else False:
            return None
    _raw_def_pts = (gen._home_signature_ctypes(home, _def) if home is not None
                    else gen._signature_ctypes(_def.params, _def))
    _def_pts = [gimple_ctypes.c_client_callable_ctype(t) for t in _raw_def_pts]
    _sym = (getattr(gen, '_def_sym_by_id', None) or {}).get(id(_def)) \
        or gen._func_csym(fname_raw, _def_pts)
    # The chosen overload's own parameter/return types, under its own symbol
    # (the bare-name slots belong to whichever overload was registered last).
    gen.func_param_types[_sym] = _def_pts
    _ret_ann = getattr(_def, 'return_type', None)
    if _ret_ann is not None:
        # The same rule the definition applies (`gen_func`): the annotation
        # decides, whatever node type the parser gave it. Testing for a
        # plain string skipped every Mojo annotation (`-> Float32` is a type
        # node), so an annotated overload was inferred from its body as
        # `void` and its prototype contradicted its definition
        # (stdlib test/benchmark/test_quick_bench.mojo, "conflicting types").
        import mojo.backend_gimple.emit_funcs as _ggf_ret
        _rt_ann = gen._resolve_type(_ret_ann)
        if (isinstance(_rt_ann, str) and _rt_ann.startswith('MojoTuple_')
                and not _ggf_ret._body_builds_struct_tuple(
                    getattr(_def, 'body', None))):
            _rt_ann = 'MojoList *'
        gen.func_return_types[_sym] = _rt_ann
    else:
        # An unannotated overload (the `raises`-only validators here) is not
        # the bare-name slot's `char *`/`int64_t` from a sibling; infer THIS
        # body. Left at the sibling's type, a void callee was used as an
        # expression ("invalid use of void expression").
        try:
            _rt = gen._infer_return_type(_def.body, _def)
        except Exception:
            _rt = 'void'
        gen.func_return_types[_sym] = _rt or 'void'
    if home is not None:
        # The definition is in the home unit: declare the chosen overload here, with
        # the return type this file already uses for it (the same record the call
        # reads), so the prototype and every other declaration of the symbol agree.
        # The same return type the import scan records for the name (the declaration
        # the importer already emits for it), so the two prototypes cannot conflict.
        # The scan takes the return type from the last overload, so for an overload
        # set this can differ from the definer's; a statement call discards it.
        _dret = str((getattr(gen, 'imported_symbols', None) or {}).get(fname_raw, {}).get('c_return_type')
                    or gen.func_return_types.get(_sym) or 'void')
        _dguard = gimple_ctypes._stub_guard_name(_sym)
        gen._link_import_decl_list.append(
            f"#ifndef {_dguard}\n#define {_dguard}\n"
            f"extern {_dret} {_sym} ({', '.join(_def_pts) if _def_pts else 'void'});\n#endif")
    return _sym


def _direct_call_binding_error(gen, fname_raw: str, node) -> tuple[str, str] | None:
    """CPython's own argument-BINDING errors at a call site, for a direct call
    to a function THIS module defines: too many positional arguments, or a
    keyword the function does not accept.

    Without this both shapes silently succeeded. `make_box(w, *, h=1)` called
    `make_box(2, 3)` bound 3 to `h` positionally — the surplus-positional
    convention the rest of this file follows — where CPython raises TypeError,
    and `join_all(*parts, sep=" ")` called `join_all("a", "b", "c", sepp="x")`
    dropped the misspelled keyword and ran the call. Both printed a line and
    exited 0 instead of reaching the program's `except TypeError` arm
    (funcs/29).

    Only the shapes whose arity is a COMPILE-TIME fact are judged:

      * a `*`/`**` spread makes the positional count a runtime value, so such
        a call is left alone (the spread binders own it);
      * a callee declaring `*args` accepts any positional surplus (`'...'` in
        its recorded C parameter list) and is judged only for keywords;
      * a callee with a `**kwargs` slot accepts any keyword;
      * an overload set is keyed last-def-wins in `_func_param_names` (the
        same rule the interpreter binds by), so this is the arity the call
        resolves to.

    The raise is `mojo_raise_type_error`, the same call `_lower_container_ord_
    refusal` makes for CPython's other TypeError shapes: it longjmps into the
    innermost try frame, so `except TypeError` catches it. The never-taken word
    returned beside it keeps the expression typechecking. Called AFTER the
    arguments are lowered, because Python evaluates them before binding.
    """
    _msg = _direct_call_binding_message(gen, fname_raw, node)
    if not _msg:
        return None
    return _emit_binding_type_error(gen, _msg)


def _direct_call_binding_message(gen, fname_raw: str, node) -> str:
    """The TypeError text CPython would raise for this direct call, or ''.

    Split from `_direct_call_binding_error` because a bare statement call
    (`_gen_stmt_ExprStmt`) never reaches `_lower_named_call` and has to ask
    the same question before it lowers the arguments itself."""
    _names = gen._func_param_names.get(fname_raw)
    if not _names:
        return ''
    # `_func_param_names` is built from THIS module's `all_functions`, so a
    # hit already means "a definition of this translation unit"; its key is
    # the SOURCE name while `func_return_types` is keyed by the mangled
    # symbol, so that table cannot answer this question.
    for _a in (node.args or []):
        if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) in ('*', '**'):
            return ''
    _kwonly = getattr(gen, '_func_kwonly', {}).get(fname_raw) or ()
    _has_star = '...' in (gen.func_param_types.get(fname_raw) or [])
    if not _has_star:
        # A callee with `*args` accepts any positional surplus, and its
        # concrete C signature no longer carries the `'...'` sentinel once the
        # forward declaration is finalized (see `_pack_vararg_trailing_
        # params`). Ask the definition itself, or `configure("c", 1, 2, 3,
        # mode="fast")` raised a spurious "takes 2 positional arguments but 4
        # were given" (params/30) before the callee could pack its varargs.
        _fdv = _root_function_def(gen, fname_raw)
        for _pv in (getattr(_fdv, 'params', None) or []):
            _pvs = _as_str(_pv[0] if isinstance(_pv, (tuple, list)) else _pv)
            if _pvs.startswith('*') and not _pvs.startswith('**'):
                _has_star = True
                break
    _has_kwargs = fname_raw in gen._func_kwargs_slot
    _n_pos = len(_names) - len(_kwonly)
    _nargs = len(node.args or [])
    if not _has_star and _nargs > _n_pos:
        return '%s() takes %d positional argument%s but %d %s given' % (
            _as_str(fname_raw), _n_pos, '' if _n_pos == 1 else 's',
            _nargs, 'was' if _nargs == 1 else 'were')
    if not _has_kwargs:
        for _kn, _kv in (getattr(node, 'kwargs', None) or []):
            if _as_str(_kn) not in _names:
                return "%s() got an unexpected keyword argument '%s'" % (
                    _as_str(fname_raw), _as_str(_kn))
    # A REQUIRED keyword-only parameter the call names nowhere: CPython raises
    # TypeError, and the padding loop used to supply 0 instead (its positional
    # `_first_dflt` arithmetic cannot see that `*, width, height=1` has a
    # required param BEFORE a defaulted one), so `area(height=2)` computed
    # `0 * 2` and the program just ended where CPython prints the caught
    # handler's line (params/08, `width missing`).
    #
    # The signature is read from the callee's own FunctionDef — `kwonly` and
    # `param_has_default` are the parser's declarations, so this cannot drift
    # from what the binder does. Only a *required* keyword-only name can be
    # "missing" here: a positional one is covered by the pad-with-0 convention
    # (a call the compile cannot see the argument for), which is deliberately
    # left alone, and a `**kwargs` callee accepts anything by name.
    if _kwonly and not _has_kwargs:
        _given = set()
        for _kn, _kv in (getattr(node, 'kwargs', None) or []):
            _given.add(_as_str(_kn))
        _fd = _root_function_def(gen, fname_raw)
        _has_dflt = getattr(_fd, 'param_has_default', None) if _fd is not None else None
        if _has_dflt is None:
            _has_dflt = {}
            for _pn, _dv in (gen._func_param_defaults.get(fname_raw) or []):
                _has_dflt[_as_str(_pn)] = True
        _missing = []
        for _kn in _kwonly:
            _kn = _as_str(_kn)
            if _kn not in _given and not _has_dflt.get(_kn):
                _missing.append("'%s'" % _kn)
        if _missing:
            if len(_missing) == 1:
                return "%s() missing 1 required keyword-only argument: %s" % (
                    _as_str(fname_raw), _missing[0])
            return "%s() missing %d required keyword-only arguments: %s" % (
                _as_str(fname_raw), len(_missing),
                ', '.join(_missing[:-1]) + ' and ' + _missing[-1])
    return ''


def _emit_binding_type_error(gen, msg: str) -> tuple[str, str]:
    """Emit `raise TypeError(msg)` at a call site and hand back the never-taken
    word the surrounding expression still typechecks with."""
    _m = gen._intern_string(gimple_ctypes._c_escape(msg))
    gen._emit_call('void', '', 'mojo_raise_type_error', [('char *', _m)])
    return 'int64_t', gen._new_val('int64_t', '(int64_t)0')


def _lower_named_call(gen, fname_raw: str, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Final dispatch for user-defined and C stdlib functions."""
    # `_locally_binds_name` gate: BUILTIN_VALUE_MAP's entries (open,
    # filter, enumerate, str, len, sorted, ...) are all ordinary
    # identifiers a module can legally shadow with its own top-level
    # def/import (e.g. Lib/fnmatch.py's `def filter(names, pat):`,
    # Lib/tokenize.py's `def open(filename):`). Every per-branch early
    # return above this point in `_lower_call` already special-cases the
    # handful of names it recognizes structurally (some gated on this
    # same check, some not — see each one's own comment), but ANY
    # BUILTIN_VALUE_MAP name that falls all the way through to this
    # final, generic dispatch (either because it has no dedicated early
    # branch at all — `filter`/`map`/`print`/`range`/`max`/`min`/... — or
    # because its own early branch's gate correctly declined to intercept
    # a locally-bound name and let it fall through) must NOT be re-routed
    # to the builtin runtime symbol here: `self.BUILTIN_VALUE_MAP.get(
    # fname_raw, self._func_csym(fname_raw))`'s `.get()` unconditionally
    # preferred the map entry whenever `fname_raw` was a key, completely
    # ignoring whether THIS module shadows it — e.g. `open`'s own
    # dedicated early-return gate (a few hundred lines up) correctly
    # skips `_lower_builtin_open` when shadowed, but the call then fell
    # through everything else unmatched and landed HERE, where `'open' in
    # BUILTIN_VALUE_MAP` won regardless, still emitting a call to
    # `mojo_open_file` instead of the user's own `_func_csym('open')`
    # symbol (confirmed via a real shadowing repro: `fn open(x: Int) ->
    # Int: ...` compiled to `mojo_open_0c85c9` but every call site still
    # read `mojo_open_file(...)`). `_func_csym` already produces the
    # exact right symbol for a shadowing definition (same `_safe_name` +
    # overload-suffix scheme the definition itself used), so route
    # straight to it, bypassing BUILTIN_VALUE_MAP entirely, whenever this
    # module locally binds the name.
    _over_sym = _local_overload_call_symbol(gen, fname_raw, node)
    if _over_sym is None:
        _over_sym = _imported_overload_call_symbol(gen, fname_raw, node)
    if _over_sym:
        fname = _over_sym
    elif fname_raw in gen.BUILTIN_VALUE_MAP and gen._locally_binds_name(fname_raw):
        fname = gen._func_csym(fname_raw)
    # C reserved function renaming
    elif (fname_raw in gimple_ctypes._C_RESERVED_FUNCS and fname_raw not in gen.func_return_types
            and fname_raw not in gimple_ctypes._FORCE_RENAME_RESERVED
            and (fname_raw not in gen.imported_symbols
                 or fname_raw in gen._unresolved_import_aliases)):
        # A real implementation recorded in BUILTIN_VALUE_MAP beats the
        # weak stub this branch otherwise binds to. `math` is the case that
        # needs it: `math` is not a resolvable module here
        # (module_loader's `can_resolve_module_path('math')` is False), so
        # every `from math import sqrt` lands in _unresolved_import_aliases
        # and the call bound to the stub's `mojo_sqrt` — a symbol nothing
        # defines, which linked only against the auto-stub in the small case
        # (answering 0, so `sqrt(x)+exp(x)+log(x)` printed 0) and failed to
        # link outright in the whole-closure build. BUILTIN_VALUE_MAP
        # exists precisely to record the names that DO have a backing
        # implementation, and the libm entries added there are that answer
        # for math, so consult it first. Every other name still routes to
        # the stub, which is the entire point of the branch.
        if fname_raw in gen.BUILTIN_VALUE_MAP:
            fname = gen.BUILTIN_VALUE_MAP[fname_raw]
        elif fname_raw in gen._unresolved_import_aliases:
            # A relative/external import this compile could never resolve
            # (`from .os_helper import unlink` at module scope — the name
            # lands in _unresolved_import_aliases, NOT imported_symbols).
            # The preamble's weak-stub pass names that stub via
            # `_func_csym(sym_name)` (= `_safe_name`, i.e. `mojo_unlink`);
            # the call site must bind to the SAME symbol. Emitting the raw
            # reserved name here instead silently retargeted the call at
            # libc's same-named function with no visible prototype —
            # "implicit declaration of function 'unlink'" (a hard error)
            # for Lib/test/support/import_helper.py's forget().
            fname = gen._func_csym(fname_raw)
        else:
            fname = gen.BUILTIN_VALUE_MAP.get(fname_raw, fname_raw)
    else:
        # _func_csym applies the same overload suffix the definition used.
        fname = gen.BUILTIN_VALUE_MAP.get(fname_raw, gen._func_csym(fname_raw))
    if fname == 'main' and fname_raw in gen._unresolved_import_aliases:
        # See bugs/hard/CODEGEN_aliased_external_import_no_backing_
        # symbol.md: `from X import Y as main; main()` — 'main' is kept
        # a fixed, unmangled C name for THIS module's own synthesized
        # entry point (see the NO_OVERLOAD_MANGLE note above), so an
        # imported name that merely happens to be ALIASED to 'main'
        # must never be emitted (stub or call) under that same literal
        # C symbol — "conflicting types for 'main'; have
        # 'int(int, const char **)'" otherwise. Mirrors _C_RESERVED_
        # FUNCS's own definition/call-site rename chokepoint pattern.
        fname = '_unresolved_import_main'
    # Plain (unrenamed) libc call whose declaring header is NOT in this
    # compile's prelude (<unistd.h>/<sys/stat.h>/<sys/wait.h>/<stdlib.h>'s
    # unsetenv): nothing else records a prototype for it — the
    # `_external_protos` recording at the external_call FFI path only
    # covers `external_call["..."]( ... )` shapes, and most stdlib code
    # reaches these through QUALIFIED `os.unlink(...)`-style member calls
    # whose own path handles declaration — so os.py's own BARE wrappers
    # (`mkdir(name, mode)`, `rmdir(name)`, `execv(file, args)`,
    # `execve(...)`, `fork()`, `unsetenv(key)`) emitted raw calls with no
    # visible declaration: "implicit declaration of function 'mkdir'"
    # plus pointer-coercion mismatches against GCC's builtin knowledge,
    # 9 errors in Lib/os.py in any whole-program build whose closure
    # includes it. Register the pinned signature into `_external_protos`
    # so gen_module's existing preamble pass emits `extern int mkdir
    # (char *, int);` exactly once per translation unit (its
    # _LIBC_DECLARED/_NEEDS_SELF_EXTERN gate is precisely what routes
    # these self-emitted prototypes through), and every later call site
    # sees a real prototype.
    _ensure_libc_self_extern(gen, fname_raw)
    # `fname` first, `fname_raw` second. `fname` is the symbol THIS call site
    # emits (computed a few lines above, which is why it is available here), and
    # `_func_csym` has already mirrored the defining unit's own return type
    # under it — reading it therefore asks "what does the function I am calling
    # return", while the bare name asks "what does some function of this name
    # somewhere in the translation unit return". Those differ exactly when two
    # modules of one closure define one bare name (measured: offload.py's
    # `_mentions(...) -> bool` typed as `MojoList *` after
    # elab_intu.py's unannotated `_mentions` claimed the shared bare slot, so
    # the call temp was declared `MojoList *` and gcc rejected the assignment).
    # The bare entry stays the fallback, and `fname` is also the right first
    # choice for a name only one module defines — there the two agree.
    # Nothing consults the bare slot before this that a per-definition answer
    # would contradict, so the whole correction is this one lookup order.
    ret_type = gen.func_return_types.get(
        fname, gen.func_return_types.get(fname_raw, 'int64_t'))

    # Self-host hardcoded functions declared via concrete prototypes in
    # gen_module's `_is_selfhost_file` block.  Their return types are not
    # in `func_return_types` (they live in sibling modules), so fall back
    # to the known-correct type from _SELFHOST_FUNC_RETURN_TYPES to avoid
    # the `int64_t` default truncating pointer return values.
    if fname in gimple_codegen._SELFHOST_HARDCODED_FUNCS:
        ret_type = gen._selfhost_func_return_type(fname)

    # `object()` — the bare base-object constructor: this model has no
    # Python-object representation, so lower to a quiet null placeholder.
    # Before this, `object()` fell through to the unknown-name weak stub,
    # which PRINTS "object: unavailable in compiled mode" on every call —
    # and module-init code calls it eagerly (`c_common/__init__.py`'s
    # `NOT_SET = object()`, the compiler's own `funcs_shared._PARSE_FAILED`),
    # polluting stdout once per process for any program whose transitive
    # closure contains that idiom. Mirrors the coroutine-body emitter's own
    # existing `object()` case (which returns an opaque allocation, same "no
    # representation, stay quiet" intent).
    #
    # This MUST precede the `_is_unknown` test below. That test is true for
    # `object` (no definition, no import entry), and `_lnc_unknown` emits a
    # weak "unavailable in compiled mode" DEFINITION for it before this arm
    # can return the real lowering. The definition is then dead — the call
    # site below emits the constant 0 — but it is still a stub in the
    # dumped `.ci`, which is exactly what `bootstrap-stage1-transitive`'s
    # closure-completeness half counts. Only the construction is claimed;
    # `object` as a bare value of a user-visible name is left alone.
    if (fname_raw == 'object' and not node.args
            and not gen._locally_binds_name('object')
            and 'object' not in gen.func_return_types):
        return 'int64_t', gen._new_val('int64_t', '0')

    # Auto-stub completely unknown names (e.g. bracket params like `cmp_fn: fn(T,T)->Bool`
    # that the parser skips). Without a declaration GCC gives "implicit function declaration".
    # Skip the self-host hardcoded forward-declared symbols — gen_module's
    # `_is_selfhost_file` block declares those concretely, and a variadic
    # stub here would conflict ("conflicting types").
    _is_unknown = (fname_raw not in gen.func_return_types
                   and fname_raw not in gen.imported_symbols
                   and fname not in gen._KNOWN_SIGS
                   and fname_raw not in gen.BUILTIN_VALUE_MAP
                   and fname_raw not in gimple_ctypes._C_RESERVED_FUNCS
                   and fname not in gimple_codegen._SELFHOST_HARDCODED_FUNCS
                   and fname_raw not in gimple_codegen._SELFHOST_HARDCODED_FUNCS)
    if _is_unknown:
        _arm_r = _lnc_unknown(gen, fname_raw, fname)
        if _arm_r is not None:
            return _arm_r
    if fname in gen._KNOWN_SIGS:
        ret_type = gen._KNOWN_SIGS[fname][0]
    elif fname in gen._LIBC_SIGS and fname_raw not in gen.func_return_types:
        # A bare (unrenamed) libc call reaching this generic dispatch --
        # e.g. os.py's `unlink(name)`/`mkdir(name, mode)` -- otherwise
        # keeps the `int64_t` default set above, but the real libc
        # signature (`_LIBC_SIGS`, already consulted for the self-
        # emitted extern/prototype and for `_emit_call`'s argument
        # coercion) may declare a narrower C return type (e.g. `int`).
        # Assigning that call's actual `int` result into an `int64_t`-
        # declared GIMPLE temp is an invalid conversion GCC's `-fgimple`
        # frontend rejects outright ("invalid conversion in gimple
        # call") -- found via `unlink`'s real 4-byte `int` return
        # colliding with this default (save_env.py's
        # restore_urllib_requests__url_tempfiles). Only applies when no
        # local Mojo definition of the same bare name shadows it.
        ret_type = gen._LIBC_SIGS[fname][0]

    # A renamed C-reserved *builtin* passthrough (e.g. calling libm exp2 with
    # no local def) needs a variadic extern. But if there's a local Mojo def of
    # the same name (now overload-mangled), it already has a typed forward decl
    # — emitting the variadic stub too would conflict. Skip those.
    if (fname != fname_raw and fname_raw in gimple_ctypes._C_RESERVED_FUNCS
            and fname_raw not in gen._mangled_funcs):
        if fname not in gen._renamed_builtin_calls:
            gen._renamed_builtin_calls[fname] = ret_type

    # A GENERIC the unit registered but could not elaborate, in an ISOLATED
    # INSTANCE unit: its type arguments are unbound there (a method-level
    # `[U: Copyable]` inside a struct instance), so no instance can exist and
    # the imported-symbol extern below is a name nothing defines — measured as
    # `U _unsafe_memcpy` from std's `Span` (`unsafe_init_copy_from[U]`'s
    # `unsafe_memcpy(dest=…, src=…, count=…)`). An honest weak stub — which a
    # real definition still overrides — is the answer, exactly as the
    # unknown-name path gives for a name nothing in the compile defines.
    if (fname_raw in getattr(gen, '_imported_generics', {})
            and fname_raw not in gen.func_return_types
            and getattr(gen, '_is_elaborated_instantiation', False)):
        for _ga in node.args:
            gen.lower_expr(_ga)
        for _gk, _ge in (getattr(node, 'kwargs', None) or []):
            gen.lower_expr(_ge)
        _stub_r = _lnc_unknown(gen, fname_raw, fname)
        if _stub_r is not None:
            return _stub_r
    _args = node.args
    # A keyword-only violation is a static fact about the callee, decided
    # BEFORE any argument is lowered only for the raise itself; the arguments
    # are still evaluated (CPython evaluates them before binding), so the
    # check runs after `arg_pairs` exists, just below.
    _kwonly_raise = None
    if (gimple_ctypes.TypeLattice.is_cpp_bool(fname_raw) and len(_args) == 1 and not node.kwargs
            and not gen._locally_binds_name('bool')):
        _args = [_truthy_operand(_args[0])]
    # A call-site `**dict` spread binds by parameter NAME with runtime
    # lookups; passing the dict as the next positional argument is wrong.
    # Decided HERE, before any argument is lowered: the binder lowers the
    # arguments itself, so lowering them first evaluated every argument
    # twice (`f(g(), **d)` called `g` twice).
    _spread_bound = None
    if _call_has_double_star_spread(node):
        _sb_kwslot = gen._func_kwargs_slot.get(fname)
        if _sb_kwslot is None:
            _sb_kwslot = gen._func_kwargs_slot.get(fname_raw, -1)
        _spread_bound = _try_lower_call_with_dict_spreads(
            gen, node, fname, fname_raw,
            _callee_expected_params(gen, fname, fname_raw),
            (gen._func_param_defaults.get(fname)
             or gen._func_param_defaults.get(fname_raw) or []),
            (gen._func_param_names.get(fname_raw)
             or gen._func_param_names.get(fname) or []),
            kwslot=_sb_kwslot, for_generator_start=False)
    if _spread_bound is not None:
        arg_pairs = _spread_bound
    else:
        arg_pairs = lower_call_args(gen, _args)
    # CPython's own argument-binding errors, for the shapes whose arity is a
    # compile-time fact (funcs/29). AFTER the arguments are lowered, because
    # Python evaluates them before it binds. See
    # `_direct_call_binding_error`'s docstring for the shapes left alone.
    _bind_err = _direct_call_binding_error(gen, fname_raw, node)
    if _bind_err is not None:
        return _bind_err
    if fname_raw in ('min', 'max', 'iter') and not gen._locally_binds_name(fname_raw):
        for _at, _ in arg_pairs:
            _refuse_namedtuple_tuple_use(gen, _at, f'calling {fname_raw} on')
    # The arguments are evaluated; Python then binds them, and a keyword-only
    # violation is a TypeError at that point (see the helper).
    if _spread_bound is None:
        _kwonly_raise = _lnc_keyword_only_check(gen, fname_raw, node)
        if _kwonly_raise is not None:
            return _kwonly_raise
    # `PythonObject(<int literal>)` (2026-10-21 part 4, further,
    # test_python_object): the constructor's C extern is VARIADIC
    # (`int64_t PythonObject (int64_t, ...)` — a named dummy before the
    # box; see fire_runtime.c — the codegen cannot see the
    # stdlib's parameter types), so a plain int literal argument is
    # stored 32-bit with an UNSPECIFIED upper half in the varargs slot —
    # the runtime's identity box (fire_runtime's `PythonObject`) would
    # then read a garbage word (measured: a clean stack answers zero, a
    # dirty one 0xFFFF???? — the assert driver's b32-tolerance exists for
    # exactly this). Widen the integer literal to `(int64_t)` at the only
    # call site that names the phantom constructor. Every argument must
    # arrive in the GP/stack VARG area: integer literals widen to
    # `(int64_t)` (a 32-bit literal leaves an unspecified upper half), and
    # DOUBLE arguments go through `mojo_double_to_bits` (fire_runtime.h) —
    # a double VARG sits in the FP register/stack area while the runtime's
    # `va_arg(v, long long)` box read is a GP-area read, so reading a plain
    # double VARG as a word is UNDEFINED (measured 2026-10-22: with the
    # named dummy the ladder's `PythonObject(0.123456789121212)` box came
    # back a GP-register residue 0x200000000 instead of
    # 0x3fbf9add37bea984, while the same file's earlier single-VARG
    # spelling answered the bits — allocation luck, not an ABI guarantee).
    # A non-variadic helper call carries the double per the ABI with no
    # ambiguity, and its int64 result travels as a normal GP word. Every
    # non-literal, non-float argument arrives as a 64-bit word already.
    if fname_raw == 'PythonObject':
        _wid = []
        for _i, (_at, _av) in enumerate(arg_pairs):
            _a = node.args[_i] if _i < len(node.args) else None
            if (isinstance(_a, gimple_ctypes.IntLiteral)
                    and not isinstance(_a.value, float)):
                # Materialize the widening in a GIMPLE temp, NOT inline:
                # a cast directly inside a call argument is rejected in a
                # `__GIMPLE`-tagged function's raw-GIMPLE body (measured
                # 2026-10-22: "expected expression before '(' token" —
                # the same strict-parser family that broke the inline
                # `int64_t_as_unsafe_any_origin` cast in
                # std/python/bindings.mojo's PyType_FromSpec site). The
                # temp form (`_tN = (int64_t)42;`) is valid raw GIMPLE
                # in both tagged and untagged functions.
                _av = gen._cast('int64_t', f"{_av}")
            elif (gimple_ctypes.TypeLattice.is_double(_at) or gimple_ctypes.TypeLattice.is_c_float(_at)):
                _av = f'mojo_double_to_bits(({_av}))'
            _wid.append((_at, _av))
        # The runtime definition is `PythonObject(int64_t _first, ...)`:
        # ISO C requires a named parameter before `...` and the x86_64
        # driver (Apple clang) fails the zero-named spelling the arm64
        # driver (Homebrew GCC-15) accepts, so the box travels as the
        # VARG behind a named dummy (see fire_runtime.c); spell it here.
        arg_pairs = [('int64_t', '0')] + _wid
    kwargs    = getattr(node, 'kwargs', []) or []
    # `_as_str(kname)`: the dict-comprehension's tuple-unpack reads
    # `kwargs[i][0]` (the kwarg NAME, a str) via `mojo_list_get_int`, so
    # `kname` erases to int64_t and the old bare `{kname: ...}` key used
    # `mojo_dict_set_int(d, mojo_str_from_int(kname), v)` — the char*
    # POINTER stringified as its DECIMAL ADDRESS, not the name. Every
    # `'do_imports' in kwarg_dict` / `kwarg_dict['filename']` then missed
    # and the real kwarg was replaced by the callee's default. Real
    # stage1-vs-stage2 divergence: mojo.mojo's
    # `gimple_codegen.compile_to_gimple(src, do_imports=True,
    # filename=input_file)` compiled natively to `(src, 0, "")` instead of
    # `(src, 1, input_file)`. The `-> str` re-view restores the real key.
    kwarg_dict = {}
    if _spread_bound is None:
        kwarg_dict = {_ggc_as_str(kname): gen.lower_expr(kexpr) for kname, kexpr in kwargs}

    # Disambiguate a call to a `(*args, **kwargs)`-declared callee by
    # the CALL SITE's own shape, not the callee's signature alone (see
    # bugs/hard/CODEGEN_args_kwargs_signature_assumed_forwarding_only.
    # md). _signature_ctypes types such a callee's `*args` as a plain
    # concrete `MojoList *` (no packing) — correct for the spread-
    # forwarding idiom (`f(*a, **k)`: the parser wraps each spread in
    # UnaryOp(op='*'/'**', operand=...), and _lower_UnaryOp passes an
    # already-packed MojoList*/MojoDict* through UNCHANGED, so
    # `arg_pairs` already has the right shape and must be left alone)
    # — but WRONG for an ordinary literal-argument call to the same
    # shape (`CFUNCTYPE(c_void_p, c_void_p, c_void_p, c_size_t)`, no
    # spreads at all): the extra positional args would otherwise be
    # coerced 1:1 against `*args`'s/`**kwargs`'s concrete param types
    # instead of being packed, producing an arity mismatch or a silent
    # type-confusion bug. Detect a real spread from the ORIGINAL AST
    # args — a UnaryOp(op='*'/'**', ...) survives lowering as a
    # same-shaped pass-through, so it can't be told apart from a real
    # packed value after the fact. `_func_kwargs_slot` is only
    # populated for genuine user free functions (gen_module's own
    # FunctionDef registration pass), so this never fires for struct
    # methods (a separate call-lowering path, out of scope here) or
    # unresolved/imported names with no recorded signature.
    _call_has_spread = any(isinstance(_a, gimple_ctypes.UnaryOp) and _a.op in ('*', '**')
                           for _a in node.args)
    if _spread_bound is not None:
        _call_has_spread = False
    else:
        # `f(a, *xs, **kw)` against a callee with BOTH variadic slots: the
        # pack and the mapping are each at a known slot, so the spread can be
        # bound rather than falling through to positional padding (see
        # `_bind_vararg_spread_call`).
        _vsb = None
        if _call_has_spread:
            _vsb = _bind_vararg_spread_call(
                gen, node, fname, fname_raw, arg_pairs, kwarg_dict,
                {_ggc_as_str(_kn): _ke for _kn, _ke in kwargs})
        if _vsb is not None:
            arg_pairs, kwarg_dict = _vsb
            _call_has_spread = False
        else:
            arg_pairs, kwarg_dict = gen._pack_kwargs_slot_call(
                fname, fname_raw, arg_pairs, kwarg_dict, _call_has_spread,
                {_ggc_as_str(_kn): _ke for _kn, _ke in kwargs})

    # `def f(fixed, *args, trailing_kwonly=default, ...)` — a vararg
    # followed by more (keyword-only) params but no `**kwargs`; see
    # `_pack_vararg_trailing_params`'s own docstring for the full
    # rationale (shared with `_gen_stmt_ExprStmt`'s statement-level
    # twin call path below).
    if _spread_bound is None:
        arg_pairs, kwarg_dict = gen._pack_vararg_trailing_params(
            fname, fname_raw, arg_pairs, kwarg_dict, _call_has_spread)

    expected_params = _callee_expected_params(gen, fname, fname_raw)

    # General kwarg padding when expected param count is known. A call
    # compiled in isolation (e.g. monomorphize.py's instantiate(), which
    # builds a brand-new GimpleGen per generic instantiation with none of
    # the surrounding module's imports registered) never populates
    # func_param_types for an imported function — but a C-stdlib-style
    # function like `memcpy` still has its real arity in `_KNOWN_SIGS`.
    # Falling back to that (rather than leaving expected_params empty)
    # is what lets a keyword-only call like std.memory's
    # `memcpy(dest=.., src=.., count=..)` still get its arguments bound
    # here instead of silently emitting a bare, argument-less `memcpy()`
    # — confirmed cause of a cascading, confusing GCC error that broke
    # every cold-CAS-cache stdlib build (investigated 2026-07-15). Purely
    # additive/narrower than dropping kwargs outright: a name with no
    # entry in _KNOWN_SIGS either (e.g. a struct constructor like
    # ARM64JIT, called with stale/vestigial kwargs its real 0-arg
    # constructor ignores) is untouched, exactly as before.
    # BUG-2026-024: same tiered truth _overload_suffix/_func_csym's mirror
    # use — the raw bare-name slot oscillates whenever sibling homonyms
    # exist (refinedstorage: controller's start_crafting vs crafting_
    # monitor's start_crafting), and padding/truncating against whichever
    # sibling registered last produced both "too few" and "too many
    # arguments" GCC errors against the correctly-suffixed prototype.

    # `f(*iterable)` unpacking against a fixed-arity callee — shared with
    # _gen_stmt_ExprStmt's statement-level twin path (see that site).
    arg_pairs = gen._expand_sole_spread_into_fixed_slots(
        node, fname, fname_raw, arg_pairs, expected_params)

    if len(expected_params) > 0 and len(arg_pairs) < len(expected_params):
        _arm_r = _lnc_pad_args(gen, fname_raw, node, _call_has_spread, arg_pairs, expected_params, fname, kwarg_dict)
        if _arm_r is not None:
            return _arm_r
    if kwarg_dict and not arg_pairs:
        # An ALL-KEYWORD call to a callee whose parameter list this unit does
        # not know: the generic path declined (e.g. `unsafe_memcpy(dest=…,
        # src=…, count=…)` in std.memory, whose instance could not be
        # elaborated inside an isolated instantiation), `expected_params` is
        # empty, and every keyword argument used to be dropped — the call was
        # emitted as the bare `unsafe_memcpy ()` of a variadic extern, a
        # silent miscompile and one of the undefined symbols that stopped
        # `sort(p)` linking (CODEGEN_prelude_sort_is_not_resolved, part 5).
        # Pass the values in the order WRITTEN: a call written out of the
        # callee's declaration order then fails at gcc (visible), which is
        # strictly better than silently passing nothing.
        arg_pairs = list(kwarg_dict.values())

    # Arity parity with myinterpreter.py (BUG-2026-024 follow-up,
    # test_primal_mod/test_refined_storage_mod): the interpreter binds
    # positional args loosely — SURPLUS positional args are evaluated and
    # silently discarded (`f(1, 2, 3)` against `def f(a: Int) -> Int`
    # returns 10; minimal repro confirmed). The compiled path forwarded
    # every lowered arg into the C call instead, tripping GCC's "too many
    # arguments to function" against the callee's real prototype. Drop the
    # round() — handled HERE, above the arity truncation below, because that
    # truncation clamps the argument list to the callee's known C signature
    # and `round`'s is libc's `double round(double)` — ONE parameter. So
    # `round(x, ndigits)` lost its second argument before the old
    # two-argument branch could ever run (it sat below the truncation, i.e.
    # dead code), and `round(2.567, 2)` silently computed `round(2.567)` and
    # printed `3`. Dispatch on the AST's arg count, not the (already
    # truncated) arg_pairs.
    # round(x) — the one-argument form, which Python answers with an INT
    # (round-half-to-even), not a float. It had no case at all and fell
    # through to the generic path, so `print(round(2.6))` printed `3.0`.
    # `rint` is the C half-to-even rounding (the default FP mode), matching
    # Python exactly: round(2.5) == 2 and round(-2.5) == -2, where C's
    # `round()` would give 3 and -3.
    if fname_raw == 'round' and len(node.args) == 1:
        (xt, xv), = arg_pairs
        xd = xv if gimple_ctypes.TypeLattice.is_double(xt) else gen._cast('double', f"{xv}")
        _r = gen._rt_call('double', 'rint', [f"{xd}"])
        return 'int64_t', gen._cast('int64_t', _r)

    # round(x, ndigits): the runtime rounds the exact binary value (2.675 -> 2.67)
    if fname_raw == 'round' and len(node.args) == 2:
        (xt, xv), (nt, nv) = arg_pairs
        xd = xv if gimple_ctypes.TypeLattice.is_double(xt) else gen._cast('double', f"{xv}")
        nd = gen._to_int64(nt, nv)
        return 'double', gen._rt_call('double', 'mojo_round_ndigits', [f"{xd}", f"{nd}"])

    # A double bound for a parameter whose call sites also passed integers is
    # a box, not its bits (see `_box_float_call_args`). After the padding, so
    # position `i` is parameter `i`, and before the emission below.
    arg_pairs = ginf._box_float_call_args(gen, fname_raw, arg_pairs)
    arg_pairs = ginf._box_param_call_args(gen, fname_raw, arg_pairs,
                                          getattr(node, 'args', None),
                                          getattr(node, 'kwargs', None))
    ginf._tag_mixed_list_call_args(gen, fname_raw, arg_pairs)

    # surplus pairs here — each dropped arg's lower_expr already ran while
    # building arg_pairs, so its side effects still happen exactly once,
    # matching the interpreter's evaluate-then-ignore order. Never applied
    # to variadic callees: a '...' signature takes the extras by
    # convention, and a MojoList* parameter slot means this call was (or
    # will be) pack-lowered, where extras belong INSIDE the pack.
    # `len(...) > 0`, not a bare `if expected_params`: an empty list is
    # TRUTHY in the self-hosted compiler (container-truthiness gap), so
    # `if expected_params and len(arg_pairs) > 0` fired for a callee with
    # NO known signature and truncated `arg_pairs` to `[:0]` — every
    # such call (`py_tokenize(src)` in mojo_main.py, ...) emitted arity-0
    # and GCC rejected it against the runtime header's real prototype.
    # int(s, base): the string parsed IN that base. Dropping the base (what
    # this used to do) parsed `int('1f', 16)` as decimal and answered 1 --
    # the compiled tokenizer's `\x1f` escape decoded to `\x01`. Ahead of the
    # arity truncation below, which would cut it to `mojo_make_int`'s one
    # parameter.
    if (gimple_ctypes.TypeLattice.is_c_int(fname_raw) and len(arg_pairs) == 2
            and gimple_ctypes.TypeLattice.is_word_or_cstr(arg_pairs[0][0])
            and not gen._locally_binds_name('int')):
        _ist, _isv = arg_pairs[0]
        _ibt, _ibv = arg_pairs[1]
        if not gimple_ctypes.TypeLattice.is_cstr(_ist):
            _isv = gen._cast('char *', gen._ensure_local(_ist, _isv))
        if not gimple_ctypes.TypeLattice.is_word(_ibt):
            _ibv = gen._cast('int64_t', gen._ensure_local(_ibt, _ibv))
        return 'int64_t', gen._call_expr('int64_t', 'mojo_make_int_base',
                                         [('char *', _isv), ('int64_t', _ibv)])
    if (len(expected_params) > 0 and len(arg_pairs) > len(expected_params)
            and not any('...' in p or gimple_ctypes.TypeLattice.is_list(p)
                        for p in expected_params)):
        arg_pairs = arg_pairs[:len(expected_params)]

    # exit(msg)/quit(msg): Python's builtin exit()/quit() (and
    # sys.exit(), which redirects here the same way) accept an
    # arbitrary object, not just an int — a string prints as an error
    # message (exit code 1), matching real Python's SystemExit(msg)
    # behavior on an uncaught exit. `exit`/`quit` are otherwise treated
    # as a direct passthrough to libc's real `exit(int status)` (see
    # _C_RESERVED_FUNCS), so `exit("some message")` — real code, e.g.
    # Tools/build/generate_token.py's own `exit('\n'.join(...))` —
    # passed a `char *` straight to libc exit(), a hard "makes integer
    # from pointer without a cast" compile error, not just wrong
    # behavior. A bare int arg (the common case) is unaffected: this
    # only intercepts when the argument ISN'T already int-shaped.
    if fname_raw in ('exit', 'quit') and len(arg_pairs) == 1:
        _ex_t, _ex_v = arg_pairs[0]
        if not gimple_ctypes.TypeLattice.is_int_word_or_bool(_ex_t):
            _msg = gen._stringify_value(_ex_t, _ex_v)
            gen._emit_call('void', '', 'mojo_print_stderr', [('char *', _msg)])
            gen._rt_void('exit', ['1'])
            return 'int64_t', gen._new_val('int64_t', '(int64_t)0')

    if gimple_ctypes.TypeLattice.is_c_int(fname_raw) and len(arg_pairs) > 1:
        arg_pairs = arg_pairs[:1]

    # abs of an integer → inline `x < 0 ? -x : x`.
    # We deliberately do NOT call the libc `llabs`: gcc -fgimple ICEs
    # (gimplify_var_or_parm_decl) when the recognized builtin llabs is applied
    # to a local computed temp. Inlining is also strictly better — no libc call
    # for a one-instruction operation.
    # TODO(gimple-builtins): revisit once the gcc -fgimple builtin-arg ICE is
    # fixed upstream; we could then route abs back through llabs if desired.
    if fname_raw in ('abs', 'mojo_abs') and len(arg_pairs) == 1:
        _arm_r = _lnc_abs(gen, arg_pairs)
        if _arm_r is not None:
            return _arm_r

    # range(stop) or range(start, stop, step)
    if fname_raw == 'range':
        if len(arg_pairs) == 1:
            _zero = gen._new_val('int64_t', '(int64_t) 0')
            arg_pairs = [('int64_t', _zero), arg_pairs[0]]
        elif len(arg_pairs) == 3:
            fname = 'mojo_range3'
        # `MojoList *`, not `void *`: mojo_range/mojo_range3 build a real
        # MojoList of int slots, and declaring the result `void *` left every
        # consumer with no type to work from — `z = range(3)` printed
        # `[None, 1, 2]`, because with no recorded element type the repr
        # walker hit its int-vs-pointer heuristic on the boxed 0 and printed
        # the None sentinel.
        _rng = gen._call_expr('MojoList *', fname, arg_pairs)
        _elem_put(gen, _rng, 'int64_t')
        return 'MojoList *', _rng

    # Single-arg min()/max() is ALWAYS the "reduce over an iterable" form in
    # Python — the scalar form needs >= 2 positional args. Route it to the
    # runtime mojo_min/mojo_max (which walk a MojoList*), before the scalar
    # ternary-fold below, which would otherwise see the lone `int64_t`-boxed
    # list handle as a "numeric arg" and hand it straight back unchanged
    # (returning the list POINTER as the min/max value — garbage). Real in an
    # A3 stack-switch generator body: `yield min(xs)` on an unannotated param.
    # `min(a, b, key=f)` is the multi-argument form of the same question, and
    # `_lower_minmax_keyed` owns both (see its own comment).
    if (fname_raw in ('min', 'max') and arg_pairs
            and not gen._locally_binds_name(fname_raw)
            and 'key' in {k for k, _ in getattr(node, 'kwargs', []) or []}):
        _kr = _lower_minmax_keyed(gen, fname_raw, node, arg_pairs)
        if _kr is not None:
            return _kr
    # `min(xs, default=d)`/`max(xs, default=d)` — an empty iterable answers
    # the default. Checked before the plain arm below, which ignores every
    # keyword but `key` and so answered 0 for `max([], default="none")`.
    if (fname_raw in ('min', 'max') and len(arg_pairs) == 1
            and not gen._locally_binds_name(fname_raw)
            and 'default' in {k for k, _ in getattr(node, 'kwargs', []) or []}):
        _dr = _lnc_minmax_default(gen, fname_raw, node, arg_pairs)
        if _dr is not None:
            return _dr
    if (fname_raw in ('min', 'max') and len(arg_pairs) == 1
            and not gen._locally_binds_name(fname_raw)
            and 'key' not in {k for k, _ in getattr(node, 'kwargs', []) or []}):
        _arm_r = _lnc_minmax(gen, fname_raw, arg_pairs)
        if _arm_r is not None:
            return _arm_r

    # min/max over scalar args → fold into nested ternaries (avoids the
    # mojo_min(void*) variadic-pack signature, which we don't emit packs for).
    _NUM = ('int64_t', 'int', '_Bool', 'double', 'float',
            'uint64_t', 'int32_t', 'uint32_t', 'int16_t', 'uint16_t',
            'int8_t', 'uint8_t', 'size_t', 'long', 'short')
    if (fname_raw in ('min', 'max') and arg_pairs
            and all(t in _NUM for t, _ in arg_pairs)):
        op = '<' if fname_raw == 'min' else '>'
        # LITERAL-ONLY call: the winner is known here, so return THAT
        # argument as itself, with its own kind. Python's `max(1.5, 2)` is
        # the int 2 (the winning argument is returned unchanged), and the
        # double promotion below can only answer `2.0`
        # (CODEGEN_minmax_mixed_result_kind's probe). Fold at compile time;
        # the runtime promotion still covers non-literal operands, whose
        # winner is not a compile-time fact.
        def _num_lit(node):
            if isinstance(node, gimple_ctypes.IntLiteral):
                return node.value
            if isinstance(node, gimple_ctypes.FloatLiteral):
                return float(node.value)
            if isinstance(node, gimple_ctypes.BoolLiteral):
                return int(node.value)
            if (isinstance(node, gimple_ctypes.UnaryOp) and node.op in ('-', '+')
                    and isinstance(node.operand, (gimple_ctypes.IntLiteral,
                                                  gimple_ctypes.FloatLiteral))):
                _v = node.operand.value
                return (-_v if node.op == '-' else _v)
            return None
        _lits = [_num_lit(_an) for _an in (node.args or [])]
        if node.args and all(_lv is not None for _lv in _lits):
            _best_i = 0
            for _li in range(1, len(_lits)):
                if ((_lits[_li] < _lits[_best_i]) if fname_raw == 'min'
                        else (_lits[_li] > _lits[_best_i])):
                    _best_i = _li
            _win = node.args[_best_i]
            if isinstance(_win, gimple_ctypes.BoolLiteral):
                return '_Bool', gen._new_val('_Bool', '1' if _win.value else '0')
            if isinstance(_win, gimple_ctypes.FloatLiteral):
                return 'double', gen._new_val('double', repr(float(_win.value)))
            # int / bool / signed literal: an integer, printed as Python does
            return 'int64_t', gen._new_val('int64_t', str(int(_lits[_best_i])))
        # A DOUBLE argument makes the whole comparison (and the answer) a
        # float: Python's `min(3, 2.5)` is 2.5, and comparing the double's
        # IEEE bits as an int64_t ordered every negative float after every
        # positive one. The int fold below truncated it to `2`. Promote
        # every operand the same way the ordinary binary-op tail does
        # (int → double is exact up to 2**53) and return a double.
        if any(t in gimple_ctypes._FLOAT_TYPES for t, _ in arg_pairs):
            def _as_dbl(t, v):
                _v = _as_str(v)
                return _v if gimple_ctypes.TypeLattice.is_double(t) else gen._cast('double', _v)
            acc = _as_dbl(_as_str(arg_pairs[0][0]), arg_pairs[0][1])
            for _ap in arg_pairs[1:]:
                bv = _as_dbl(_as_str(_ap[0]), _ap[1])
                cond = gen._binop('_Bool', _as_str(acc), f"{op}", f"{bv}")
                acc = gen._new_val('double', f'{cond} ? {_as_str(acc)} : {bv}')
            return 'double', acc
        def _as_i64(t, v):
            # `_as_str(v)`: `v` is a C-expr string, but reading it out of the
            # 2-tuple (`arg_pairs[k][1]`) re-boxes the slot to int64_t on the
            # self-hosted path, so `f'(int64_t){v}'` emitted `(int64_t)<addr>`
            # (a live heap pointer as a GIMPLE integer constant) — different
            # every run. Index, don't unpack, and re-tag the slot.
            _v = _as_str(v)
            return _v if gimple_ctypes.TypeLattice.is_word(t) else gen._cast('int64_t', _v)
        acc = _as_i64(_as_str(arg_pairs[0][0]), arg_pairs[0][1])
        for _ap in arg_pairs[1:]:
            bv = _as_i64(_as_str(_ap[0]), _ap[1])
            cond = gen._binop('_Bool', _as_str(acc), f"{op}", f"{bv}")
            acc = gen._new_val('int64_t', f'{cond} ? {_as_str(acc)} : {bv}')
        return 'int64_t', acc

    # min/max over string-ish (char* and/or single-char) args → same
    # ternary-fold approach as the numeric case above, but lexicographic
    # comparison needs a real strcmp-style call (`<`/`>` directly on two
    # char* pointers compares ADDRESSES, not string content) —
    # mojo_cstr_cmp mirrors the string-equality lowering above (`==`/
    # `!=`) doing the identical strcmp-based comparison for the same
    # char* representation. A bare 'char' operand (e.g. a value read via
    # `_mojo_at_char`/string indexing, as opposed to a char*-boxed
    # single-character string) is normalized to a real 1-char string via
    # mojo_char_to_str first, mirroring the equality lowering's own
    # `_to_char_star` helper immediately above. Without this, a 2-arg
    # call mixing these representations, like Tools/build/deepfreeze.py's
    # `maxchar = max(maxchar, c)` (maxchar: char*, c: char, from
    # iterating a str), fell through to the generic call-expr path
    # below, calling the real runtime's `mojo_max(void *args)`
    # (single-iterable-of-ints signature) with 2 scalar args — a hard
    # "too many arguments to function 'mojo_max'" -fgimple compile
    # error, not a subtler runtime bug.
    _STRINGY = ('char *', 'char')
    if (fname_raw in ('min', 'max') and len(arg_pairs) >= 2
            and all(t in _STRINGY for t, _ in arg_pairs)
            and any(gimple_ctypes.TypeLattice.is_cstr(t) for t, _ in arg_pairs)):
        def _as_cstr(t, v):
            _v = _as_str(v)  # slot re-boxed by tuple read; re-tag (see numeric fold above)
            if gimple_ctypes.TypeLattice.is_cstr(t):
                return _v
            return gen._call_expr('char *', 'mojo_char_to_str', [('char', _v)])
        acc = _as_cstr(_as_str(arg_pairs[0][0]), arg_pairs[0][1])
        for _ap in arg_pairs[1:]:
            cv = _as_cstr(_as_str(_ap[0]), _ap[1])
            cmp_i = gen._call_expr('int', 'mojo_cstr_cmp', [('char *', _as_str(acc)), ('char *', cv)])
            cmp64 = gen._cast('int64_t', cmp_i)
            zero = gen._new_val('int64_t', '(int64_t)0')
            # cmp64 < 0 means acc sorts strictly before cv (acc is the
            # lexicographically smaller string); max wants the larger of
            # the two, so max replaces acc with cv exactly when
            # cmp64 < 0, min replaces when cmp64 > 0 — equal strings
            # keep acc either way, matching the numeric fold's identical
            # "keep acc on tie" behavior above.
            replace_op = '<' if fname_raw == 'max' else '>'
            cond = gen._binop('_Bool', f"{cmp64}", f"{replace_op}", zero)
            acc = gen._new_val('char *', f'{cond} ? {cv} : {_as_str(acc)}')
        return 'char *', acc

    # min/max over TWO OR MORE LISTS (`min([3, 1], [2, 9])`): Python compares
    # them LEXICOGRAPHICALLY, element by element, and answers the winning
    # argument itself. The generic arms below cannot: the numeric fold reads
    # each argument as an int (a `MojoList *` pointer compared by address),
    # and the "unsupported types" refusal answered a literal 0 -- CPython
    # prints `[2, 9]` (flow/24). `mojo_list_cmp` is the same three-way
    # predicate the `<` operator already uses for two lists, so the ordering
    # rule (including an unorderable element pair, which raises TypeError)
    # cannot drift between the two. The element codes come from the SAME
    # `_eq_elem_code` the operator path uses: 0 when the list carries its own
    # per-slot kinds row, else the list-wide element type.
    if (fname_raw in ('min', 'max') and len(arg_pairs) >= 2
            and not gen._locally_binds_name(fname_raw)
            and all(gimple_ctypes.TypeLattice.is_list(t) for t, _ in arg_pairs)):
        acc = _as_str(arg_pairs[0][1])
        for _ap in arg_pairs[1:]:
            cv = _as_str(_ap[1])
            _ea = gex._eq_elem_code(gen, 'list', acc)
            _eb = gex._eq_elem_code(gen, 'list', cv)
            _cmp_i = gen._call_expr(
                'int', 'mojo_list_cmp',
                [('MojoList *', acc), ('MojoList *', cv),
                 ('int', str(int(_ea))), ('int', str(int(_eb))),
                 ('int', '0')])
            _cmp64 = gen._cast('int64_t', _cmp_i)
            _lzero = gen._new_val('int64_t', '(int64_t)0')
            # min replaces the accumulator when it sorts AFTER the candidate,
            # max when it sorts before; ties keep the first argument, as in
            # the numeric and string folds.
            _replace = '>' if fname_raw == 'min' else '<'
            _cond = gen._binop('_Bool', f"{_cmp64}", f"{_replace}", _lzero)
            acc = gen._new_val('MojoList *', f'{_cond} ? {cv} : {acc}')
        return 'MojoList *', acc

    # min/max with unsupported types (e.g., struct pointers like SIMD):
    # Don't fall through to generic call which would incorrectly call
    # mojo_min/mojo_max(void *args) with multiple arguments.
    if fname_raw in ('min', 'max') and arg_pairs:
        # Check if we've handled this case above (numeric, string)
        all_numeric = all(t in _NUM for t, _ in arg_pairs)
        all_stringy = all(t in _STRINGY for t, _ in arg_pairs)
        if not all_numeric and not all_stringy:
            # Emit a clear compile-time error instead of generating invalid code
            build.comment(gen, f'/* min/max: unsupported argument types {[t for t, _ in arg_pairs]} */')
            # Use a sentinel value to avoid the generic call path
            dummy = gen._new_val('int64_t', '(int64_t)0')
            build.comment(gen, '/* ERROR: min/max not supported for these types */')
            return 'int64_t', dummy

    # int(x) — direct cast for already-numeric types. Only a STRING
    # argument (`int("42")`) should route through the mojo_make_int
    # runtime helper (parses digits, _KNOWN_SIGS declares it as
    # `int64_t mojo_make_int(char *)`); a numeric argument
    # (`int(self.fraction * float(totalWidth))`, `int(True)`, an
    # already-int64_t value) previously fell through to that same
    # generic BUILTIN_VALUE_MAP['int'] = 'mojo_make_int' call
    # unconditionally, and generic arg coercion then blindly cast the
    # numeric value to the callee's declared `char *` param type
    # (`_t8 = (char *)_t6;` reinterpreting a double's bit pattern as a
    # pointer) instead of converting it — a `-fgimple` "invalid types
    # in conversion to integer" hard error at the following
    # `mojo_make_int(_t8)` call (real repro: Tools/unittestgui/
    # unittestgui.py's `ProgressBar.paint`: `width = int(self.fraction
    # * float(totalWidth))`). C's double->int64_t cast truncates
    # toward zero, matching Python's `int(float)` semantics, so a
    # straight cast is correct here — mirrors the analogous `float(x)`
    # direct-cast special case immediately below.
    if gimple_ctypes.TypeLattice.is_c_int(fname_raw) and len(arg_pairs) == 1:
        _arm_r = _lnc_int(gen, arg_pairs)
        if _arm_r is not None:
            return _arm_r

    # float(x) — direct cast for numeric types
    if gimple_ctypes.TypeLattice.is_c_float(fname_raw) and arg_pairs:
        at, av = arg_pairs[0]
        # Same boxed-string trap as int() above: `(double)<char*>` casts
        # pointer BITS, silently producing garbage; parse instead.
        if gimple_ctypes.TypeLattice.is_int_word_or_bool(at) and gimple_ctypes.TypeLattice.is_cstr(gen._actual_types.get(av)):
            cp = gen._cast('char *', f"{av}")
            return 'double', gen._call_expr('double', 'mojo_make_float', [('char *', cp)])
        # A tagged/boxed word: `mojo_box_double` returns the double a 'd' box
        # holds, promotes an int/None/bool box's word to double, and is a
        # no-op cast for a plain int. Without this, float(x) of a boxed 2.5
        # read the box pointer's bits as a double.
        if gimple_ctypes.TypeLattice.is_int_word_or_bool(at) and gen._word_may_be_box(av):
            return 'double', gen._call_expr('double', 'mojo_box_double', [('int64_t', av)])
        if gimple_ctypes.TypeLattice.is_int_word_or_bool(at): return 'double', gen._cast('double', f"{av}")
        if gimple_ctypes.TypeLattice.is_double(at):                    return 'double', av

    # bool(x) — Python truthiness is container LENGTH, not pointer
    # identity (`bool([])`/`bool({})`/`bool(set())` are False even though
    # each empty container's pointer is a real, non-NULL allocation). The
    # generic `bool(...)` → `mojo_make_bool((int)ptr)` path compared
    # pointer-non-nullness, so the self-hosted binary compiled `bool(empty
    # container)` to True — a native-vs-Python divergence (same semantics
    # `_ensure_bool_cond` already implements for if/while conditions via
    # _CONTAINER_LEN_FN, but a bool() CALL was the one path that never
    # used it). Mirror that here so both paths agree.
    if gimple_ctypes.TypeLattice.is_cpp_bool(fname_raw) and len(arg_pairs) == 1:
        # `bool(None)` is False, not the integer 0 the literal lowers to
        # (stage 5c; `strings/17_str_repr_bool_none`). A None-valued NAME is
        # covered by `_lnc_bool`'s mixed-box arm.
        if node.args and gen._is_none_literal(node.args[0]):
            return '_Bool', gen._new_val('_Bool', '0')
        _arm_r = _lnc_bool(gen, arg_pairs)
        if _arm_r is not None:
            return _arm_r

    if gimple_ctypes.TypeLattice.is_void(ret_type):
        return gen._void_call(fname, arg_pairs)
    # `node.args` positionally, so an argument coercion can tell what each
    # argument MEANT (see `_emit_call`'s `arg_nodes`).
    t = gen._call_expr(ret_type, fname, arg_pairs, node.args)
    # A mixed-return callee returns the TAGGED WORD
    # (`module_gen._ret_may_hold_mixed`). Every piece of bookkeeping below is
    # about ONE container shape, and this result has none: it may be a float
    # box, a bool box, a str/list/tuple box or a plain int. Recording one of
    # those shapes would make a consumer cast the box's own address to a
    # container (`f(1)[0:1]` sliced the box cell as a list). The word is marked
    # as tagged for the consumers that dispatch by kind instead.
    if fname_raw in getattr(gen, '_ret_may_hold_mixed', ()):
        gen._word_mark_boxed(t)
        gen._word_mark_tagged(t)
        return ret_type, t
    if (gimple_ctypes.TypeLattice.is_word(ret_type) and isinstance(t, str)
            and fname_raw in getattr(gen, '_ret_struct_union', ())):
        # The callee's returns mix UNRELATED struct pointers
        # (`funcs_shared.returns_struct_union`): the word holds a RAW struct
        # pointer, which is neither an integer nor a box. `append` and
        # `repr` must dispatch on the object's own type tag.
        gen._word_mark_struct_union(t)
    if (gimple_ctypes.TypeLattice.is_word(ret_type) and isinstance(t, str)
            and callee_return_slot_unknown(gen, _as_str(fname_raw))):
        # A callee of another module whose return slot this compile cannot
        # vouch for (see `callee_return_slot_unknown`): a word of unknown kind.
        # Here, not in `lower_expr`'s CallExpr arm, because a module-qualified
        # call (`gmp.f(x)`) is re-dispatched as a bare-name call and only
        # reaches this point.
        gen._word_mark_dyn(t)
    if (gimple_ctypes.TypeLattice.is_int_word(_as_str(ret_type))
            and fname_raw in getattr(gen, '_ret_refs_names', ())):
        # A refs-only return slot (stage 5c rule 1): the bare 0 IS None.
        gen._word_mark_refs_none(t)
        return ret_type, t
    # A multi-value return's per-slot types, carried across the call (see
    # gen._return_slot_types's declaration). Same reason and same shape as
    # the `_return_elem_types` block just below: the callee's slot types are
    # keyed by ITS internal value, so they have to be re-keyed by this
    # result for `a, b = f()` to read slot 0 with slot 0's type.
    if fname_raw in getattr(gen, '_ret_boxed_word_funcs', ()):
        # The callee returns a word of unknown kind (see emit_stmts' return
        # handler): the result carries a kind, so `is None`/print/arithmetic
        # must ask it rather than read the word's bits.
        gen._word_mark_boxed(t)
        gen._word_mark_maybe_none(t)
        gen._word_mark_dyn(t)
    if fname_raw in gen._return_slot_types:
        gen._tuple_slot_types[t] = gen._return_slot_types[fname_raw]
    if fname_raw in getattr(gen, '_return_runtime_kinded', ()):
        # the callee returns a list that carries its own per-slot kinds
        gen._struct_slot_kinds[t] = ginf._RuntimeKinded(['int', 'str'])
        gen._word_mark_slot_kinds(t)
    if fname_raw in gen._return_elem_types:
        # Annotated `-> tuple[...]` functions resolve to boxed int64_t (see
        # _mojo_type), so unlike the MojoList*-typed case above the elem
        # must be recorded for ANY ret_type — consumers resolve the boxed
        # handle back via _actual_types. Keyed on the callee having a
        # recorded return elem type, which only true container returns get.
        #
        # `_return_elem_types` holds ONE answer per function, so it is the
        # JOIN of every call site's element type, and a function called with
        # two different ones gives every call site the wrong one. The one
        # shape that can answer per CALL is the one whose result IS an
        # argument (`def ident(x): return x`): there the argument's own
        # recorded element type is not an inference about the callee at all,
        # it is a fact about the value that came in. Membership in
        # `_elem_types`, not `_elem_of` — an `int64_t` there means "recorded
        # as integers" and is as much an answer as `char *`, and only the
        # membership test distinguishes it from "not recorded" (which is
        # `_elem_of`'s answer for both).
        #
        # Measured on the shape below, both pipelines: `ident` over
        # `[1, 2, 3]` and over `["a", "b"]` in one program made
        # `list(ident([1, 2, 3]))` print five garbage bytes out of a
        # three-element list, and `sorted(ident([3, 1, 2]))` return
        # `[3, 1, 2]` — the string comparator saw three values below the
        # pointer window, called them all equal, and left the list alone.
        _pt_idx = getattr(gen, '_passthrough_param_idx', {}).get(fname_raw)
        _pt_arg = None
        if _pt_idx is not None and _pt_idx < len(arg_pairs):
            _pt_at, _pt_av = arg_pairs[_pt_idx]
            if (gimple_ctypes.TypeLattice.is_set(_pt_at) or gimple_ctypes.TypeLattice.is_dict(_pt_at) or gimple_ctypes.TypeLattice.is_list(_pt_at)) \
                    and _pt_av in gen._elem_types:
                _pt_arg = gen._elem_types[_pt_av]
        if _pt_arg is not None:
            _elem_put(gen, t, _pt_arg)
        else:
            _elem_put(gen, t, gen._return_elem_types[fname_raw])
        if gimple_ctypes.TypeLattice.is_list(ret_type):
            gen._actual_types[t] = ret_type
        elif gimple_ctypes.TypeLattice.is_int_word(ret_type) \
                and not gen._multi_kind_return_funcs.get(fname_raw):
            gen._actual_types[t] = 'MojoList *'
    # The `MojoList *` default just above is only correct for a callee that
    # returns containers of ONE kind, and the statement "this callee's
    # returns (or its returned local) disagree on kind" lives in
    # `_multi_kind_return_funcs`, recorded by `emit_stmts`' return handler.
    # When they do disagree, `MojoList *` here is a guess, and a wrong one
    # reads another container's memory: `_mojo_repr_list` on a `MojoSet`'s
    # slots is an out-of-bounds read past the set's slot array, i.e. a SEGV
    # rather than a wrong answer. Record the kind as genuinely unknown
    # instead, so consumers dispatch on the runtime registries
    # (`_repr_boxed_container`, `_coerce_to_list`'s opaque arm). An element
    # type is likewise meaningless across kinds and is not recorded.
    #
    # This is its OWN statement, deliberately NOT nested inside the
    # `_return_elem_types` guard above. Nesting it there made the marking
    # conditional on an UNRELATED fact — that the callee recorded a return
    # ELEMENT type — so a multi-kind callee that returned a forwarded box
    # (`def outer(flag): return consume(flag)`, whose returned temp is a
    # call result and therefore carries no element type) was relabelled
    # `MojoList *` anyway, and `print(outer(1))` printed the box's own
    # decimal ADDRESS where CPython prints `{'a': 1}`. The two facts are
    # independent: an element type is about a single-kind callee's slots,
    # and this is about a callee that has none to give.
    if gimple_ctypes.TypeLattice.is_int_word(ret_type) and gen._multi_kind_return_funcs.get(fname_raw):
        gen._word_mark_boxed_container(t)
    # A function that RETURNS a generator (`def mk(): return counter(3)`,
    # typed `MojoGenerator *` by Pass 1.3e/1.3f) — record the underlying
    # generator function's api on the call's result temp (Pass 1.3f-gen
    # pre-pass populates self._fn_returns_generator), so any later
    # consumer of the value (`g = mk(); for x in g:`, `for x in mk():`,
    # `consume(mk())`) recovers the right base/value_ctype exactly like a
    # direct generator call's own call-site recording (see _lower_call's
    # generator branch). See bugs/CODEGEN_compiled_generator_not_first_
    # class_value.md.
    if gimple_ctypes.TypeLattice.is_generator(ret_type):
        _gf = gen._fn_returns_generator.get(fname_raw)
        if _gf is not None and _gf in gen._generator_api:
            gen._generator_var_api[t] = gen._generator_api[_gf]
            # `mk()` returned a freshly constructed generator: own it, so a
            # direct consumer of the result destroys it after draining (a
            # `g = mk()` binding re-marks the bound name False, see
            # _generator_value_owned).
            gen._generator_value_owned[t] = True
    # A callee that RETURNS a kinds-carrying value: the result is still
    # described, but the compile-time NAME the per-slot kinds were recorded
    # against died with the callee's frame. Mark it so a read with no
    # compile-time index (iteration, a computed subscript) is lowered as a
    # BOXED read — `f = make_tuple(); f[0]`, `for x in make_tuple():`.
    # Inferred by the same whole-program scan that fills `_return_elem_types`
    # (see _infer_return_maybe_kinds in module_gen.py), so it is keyed by
    # the same bare callee name. A callee NOT in the set keeps the plain
    # accessor, which is what every other list-returning function has always
    # emitted.
    if gimple_ctypes.TypeLattice.is_list(ret_type) and fname_raw in getattr(gen, '_return_maybe_kinds', ()):
        gen._word_mark_slot_kinds(t)
    # ...and, for a returned heterogeneous list LITERAL, the per-slot kinds
    # themselves. Same whole-program scan (`_infer_return_maybe_kinds`), same
    # key, one step finer: the boolean above can only tell a read with no
    # compile-time index to ask the runtime, while a literal's slot kinds ARE
    # compile-time facts and die at the function boundary unless they are
    # carried. Seeded under `_struct_slot_kinds` — the table that already
    # means "the per-slot kinds of this value, known statically", filled for a
    # `struct.unpack` result — so every statically indexed read (the MojoList
    # subscript arm below, `a, b = t` destructuring, the whole-result repr)
    # picks its accessor with no new site. Without it:
    # `def mixed(x: Float64, s: String): return [x, 1, s]` gave the caller's
    # local the unknown-element default `str`, `a[0]` handed `2.5`'s
    # IEEE-754 bits to `strlen` (SIGSEGV), and `a[2]` answered the decimal of
    # its own pointer — bugs/CODEGEN_list_element_read_defaults_to_str_across
    # _a_call.md.
    if gimple_ctypes.TypeLattice.is_list(ret_type):
        _rsk = getattr(gen, '_return_value_slot_kinds', {}).get(fname_raw)
        if _rsk:
            gen._struct_slot_kinds[t] = _rsk
    # A passthrough (`def ident(x): return x`) whose parameter was joined
    # with a container at another call site is emitted ONCE with an
    # `int64_t` parameter and returns that box, so a `str` argument arrives
    # boxed and the result looks like an opaque handle. The argument's own
    # static type is the truth for THIS call: record the result as the `char *`
    # it is, so `list(ident("abc"))` iterates it as a string instead of
    # through the runtime's boxed-list dispatch (which read the characters as
    # ints). Last of the `_actual_types` writers above, because the
    # `_return_elem_types` block sets `MojoList *` on this same temp for a
    # callee that also returns lists. Same idiom as the boxed container
    # returns.
    _pt_idx = getattr(gen, '_passthrough_param_idx', {}).get(fname_raw)
    if (_pt_idx is not None and _pt_idx < len(arg_pairs)
            and gimple_ctypes.TypeLattice.is_cstr(arg_pairs[_pt_idx][0])
            and gimple_ctypes.TypeLattice.is_int_word(ret_type)):
        gen._actual_types[t] = 'char *'
    return ret_type, t




def _lower_varargs_pack(gen, pack_args: list) -> tuple:
    """Lower the call-site positional args matched to a `*args` pack
    parameter into a single MojoList* value. A lone arg that already
    lowers to a MojoList* (e.g. `*args` re-forwarded from the caller's
    own pack param, as in `def f(*args): g(*args)`) is passed straight
    through unchanged; otherwise each value is boxed individually,
    mirroring _emit_call's trailing-'...' packing convention."""
    lowered = [gen.lower_expr(a) for a in pack_args]
    if len(lowered) == 1 and gimple_ctypes.TypeLattice.is_list(lowered[0][0]):
        return lowered[0]
    lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
    for _vi in range(len(lowered)):
        atype = _as_str(lowered[_vi][0])
        aval = _as_str(lowered[_vi][1])
        if _vi < len(pack_args) and gen._is_none_literal(pack_args[_vi]):
            # A `None` in the pack is the shared None box, appended under its
            # own slot kind; the callee's `*args` is slot-kinded
            # (`_reset_func`), so `args[i]` reads it back as None, not 0.
            _nw = gen._call_expr('int64_t', 'mojo_box_none', [])
            gen._void_call('mojo_list_append_word', [('MojoList *', lst),
                                                     ('int64_t', _nw)])
            gen._word_mark_slot_kinds(lst)
            continue
        aval = gen._coerce_to_type(atype, 'int64_t', aval)
        gen._rt_void('mojo_list_append_int', [lst, f"{aval}"])
    _mark_varargs_pack(gen, lst)
    return ('MojoList *', lst)






def _lower_struct_constructor(gen, struct_name: str,
                              args: list, kwargs: list = None) -> tuple[str, str]:
    """
    Lower TypeName(field1, field2, ...) to allocation + field init + __init__ call.

    Uses _alloc_StructName() helper (emitted in preamble) because
    sizeof(T) is invalid in __GIMPLE body when T is not in the signature.
    """
    ctype  = f"{struct_name} *"
    t      = gen._new_temp(ctype)
    gen._struct_allocs_needed.add(struct_name)
    # An owned local that never escapes may have reserved frame storage for
    # this very constructor (maybe_stack_alloc_owned_ctor): initialise that in
    # place instead of allocating. Consumed at ENTRY, before the arguments are
    # lowered, so a nested constructor of the same struct never takes it.
    _st = gen._literal_storage
    if _st != '' and gen._literal_storage_ctype == ctype:
        gen._literal_storage = ''
        gen._rt_void(f"_init_{struct_name}", [f"&{_st}"])
        build.assign(gen, f'{t}', f'&{_st}')
    else:
        gen._rt_into(t, f"_alloc_{struct_name}", [])

    # builtin-`bytes` subclass (`class _Extra(bytes)`): populate the
    # synthesized `_data: MojoBytes *` payload from the constructor
    # argument the subclass's `__new__` forwards to
    # `super().__new__(cls, <arg>)` (payload arg index precomputed in
    # gen_module_impl; defaults to 0). The `__new__` body itself is not
    # emitted as a callable method — its sole job in the scoped shape is
    # this payload construction. `__init__` still runs afterwards for any
    # extra instance attributes (`self.id = id`). See
    # COMPILE_FAIL_zipfile___init__.
    if struct_name in getattr(gen, '_bytes_subclass_structs', ()):
        _bidx = gen._bytes_subclass_payload_argidx.get(struct_name, 0)
        if args and 0 <= _bidx < len(args):
            _bt, _bv = gen.lower_expr(args[_bidx])
            _mb = gmp._coerce_to_bytes(gen, _bt, _bv)
            build.assign(gen, f'{t}->_data', f'{_mb}')
        else:
            # No payload argument (`X()`): an empty bytes value, so
            # inherited ops never deref a NULL `_data`.
            _mb = gen._rt_call('MojoBytes *', 'mojo_bytes_empty', [])
            build.assign(gen, f'{t}->_data', f'{_mb}')

    # Explicit length-based flags — a bare `if kwargs:` / `kwargs or args`
    # on a `list`-typed param is unreliable on the self-hosted path (the
    # compiled `or` of two pointer operands can fold to a falsy int64_t
    # even when the list is non-empty), which silently skipped the
    # field-assignment branch for every no-__init__ struct kwarg ctor.
    _n_kw = len(kwargs) if kwargs else 0
    _n_args = len(args) if args else 0
    # `T(copy=x)` is real Mojo's copy-constructor spelling. A struct that
    # declares its own copy ctor registers an `__init__` candidate taking
    # the `copy` keyword (resolved below). A fieldwise struct does not:
    # `Copyable` synthesizes the copy, so the call is a fieldwise copy of
    # `x`, NOT a call to any declared `__init__`. Without this arm the
    # call fell through to the unsuffixed `__init__` (a symbol no overload
    # defines, now that an overloaded dunder's bare declaration is
    # suppressed) with the `copy` value dropped — `BinaryHeap[Int]
    # (copy=heap)` compiled to a zero-capacity heap.
    _copy_src = None
    if not _n_args and _n_kw == 1 and _as_str(kwargs[0][0]) == 'copy':
        _copy_src = kwargs[0][1]

    # Same-file overload resolution: if this struct's __init__ overloads
    # (including any @fieldwise_init-synthesized one) were registered from
    # the CURRENT file's own AST, pick the one matching this call site's
    # arity/types instead of assuming there's only one. Structs known only
    # via dylib reflection (_struct_has_init set without a
    # _struct_method_signatures entry — see ~line 2672) fall through to
    # the single-signature path below unchanged; cross-module overload
    # resolution is a separate follow-on (elaborate.py extension).
    # The leading None lines the receiver pair up with the call site's own
    # `args`, so an argument coercion can still tell what each argument MEANT
    # (see `_emit_call`'s `arg_nodes`).
    _arg_nodes = [None] + list(args) if args else None
    _init_candidates = gen._struct_method_signatures.get(_sms_key(struct_name, '__init__'))
    if _init_candidates:
        _chosen = gen._resolve_overload(_init_candidates, args, kwargs)
        if _chosen is not None:
            init_fname = gen._struct_method_csym(struct_name, '__init__', _chosen['overload_id'])
            _iinit = _as_str(struct_name) + '___init__'
            _ipairs = gen._build_call_args_for_candidate(
                _chosen, args, kwargs,
                gen._struct_init_defaults.get(struct_name, {}))
            if (getattr(gen, '_param_box_names', None) or {}).get(_iinit):
                _ipairs = ginf._box_param_call_args(
                    gen, _iinit, _ipairs, list(args), kwargs,
                    (getattr(gen, '_method_param_names', None) or {}).get(_iinit))
            arg_pairs = [(f"{struct_name} *", t)] + _ipairs
            gen._emit_call('void', '', init_fname, arg_pairs, _arg_nodes)
            return ctype, t
        # No candidate could be resolved — either no candidate's arity fits
        # this call at all, or (same arity, but every candidate erases to
        # an identical C signature — e.g. two structurally different Mojo
        # generics both boxed as int64_t — so there's no type signal to
        # pick between them). Either way, guessing a specific overload_id
        # would be worse than what this struct has always done before
        # same-file resolution existed: fall straight through to the
        # single-signature path below (unsuffixed call if __init__ exists
        # at all, field-assignment otherwise) rather than returning here.

    # No declared candidate accepted `copy=` (see `_copy_src`): the struct
    # gets its implicit copy constructor from `Copyable`, so synthesize
    # real Mojo's fieldwise copy into the storage already allocated above.
    # This must come BEFORE the `_struct_has_init` fallback, whose
    # unsuffixed `__init__` is not a symbol any overload defines.
    if _copy_src is not None and gen.struct_field_types.get(struct_name):
        _copy_t, _copy_v = gen.lower_expr(_copy_src)
        if _copy_t == ctype:
            _copy_local = gen._ensure_local(_copy_t, _copy_v)
            gmp._emit_fieldwise_copy_into(
                gen, t, _copy_local, struct_name, 0)
            return ctype, t

    # If struct has __init__, call it with the provided arguments.
    # A plain `elif` after this (large) block is unreliable on the
    # self-hosted path — track whether we took it with an explicit flag
    # and gate the field-assignment fallback on `not _did_init_call`
    # instead.
    _did_init_call = False
    if struct_name in gen._struct_has_init:
        _did_init_call = True
        init_fname = gen._struct_method_csym(struct_name, '__init__', '')
        arg_pairs = [(f"{struct_name} *", t)]  # self parameter
        for arg in args:
            arg_pairs.append(gen.lower_expr(arg))
        full_params = gen.func_param_types.get(init_fname, [])
        expected = len(full_params) - 1  # -1 for self
        # Bind keyword args to the __init__ parameters. For a struct whose
        # source we have, init_pnames gives the parameter names, so a kwarg
        # binds at the position of its named parameter. For a reflected
        # struct (no param names from the C signature), bind kwargs in source
        # order after the positional args.
        init_pnames = gen._struct_init_params.get(struct_name, [])
        init_defaults = gen._struct_init_defaults.get(struct_name, {})
        # A cross-module struct whose __init__ signature was registered only
        # via _register_closure_struct_inits (do_imports closure) has the
        # param NAMES but not func_param_types, so `expected` above is -1 —
        # fall back to the name count so the padding loop below fills every
        # __init__ parameter (an under-filled call is `too few arguments to
        # GimpleGen___init__`).
        if expected < 0 and init_pnames:
            expected = len(init_pnames)
        if kwargs and init_pnames:
            kw = dict(kwargs)
            for idx, pname in enumerate(init_pnames):
                if pname not in kw:
                    continue
                pos = idx + 1  # +1 for self slot
                while len(arg_pairs) <= pos:
                    _gap_i = len(arg_pairs) - 1
                    _gap_dflt = (init_defaults.get(init_pnames[_gap_i])
                                 if 0 <= _gap_i < len(init_pnames) else None)
                    arg_pairs.append(gen._default_expr_to_pair(_gap_dflt))
                arg_pairs[pos] = gen.lower_expr(kw[pname])
            # `**kwargs`: pack every keyword that isn't a named parameter
            # into a real MojoDict (see _pack_kwargs_dict). Without this
            # the padding below left `(MojoDict *)0` in that slot, so
            # `def __init__(self, t, **fields): self.fields = fields`
            # stored a null dict — the compiled-path half of
            # ast_rewriter's `for fname in pat.fields:` failure.
            _kw_i = -1
            for _i, _pn in enumerate(init_pnames):
                if _pn.startswith('**'):
                    _kw_i = _i
                    break
            if _kw_i >= 0:
                _named = set(init_pnames)
                _rest = {}
                for _kn in kw:
                    if _kn not in _named:
                        _rest[_kn] = gen.lower_expr(kw[_kn])
                _pos = _kw_i + 1  # +1 for self slot
                while len(arg_pairs) <= _pos:
                    _gap_i = len(arg_pairs) - 1
                    _gap_dflt = (init_defaults.get(init_pnames[_gap_i])
                                 if 0 <= _gap_i < len(init_pnames) else None)
                    arg_pairs.append(gen._default_expr_to_pair(_gap_dflt))
                arg_pairs[_pos] = ('MojoDict *', gen._pack_kwargs_dict(_rest))
        elif kwargs:
            for _kn, kexpr in kwargs:
                arg_pairs.append(gen.lower_expr(kexpr))
        # Pad any still-missing args with their declared default value (or 0
        # when no default is known). Padding with a bare `('int', '0')`
        # unconditionally silently flipped every `bool`/string default to
        # FALSE/0 in the compiled binary (e.g. `GimpleGen(do_imports=...)`
        # lost emit_str_pool/emit_struct_defs/emit_entry_points=True, so the
        # self-hosted gen_module skipped its whole struct-typedef preamble),
        # while real Python kept the true defaults — an A/B divergence
        # (python3 fire.py --dump vs MOJO_NO_SHIM=1 ./mojoc --dump) that
        # dropped every struct typedef / dispatch helper from the native
        # output.
        while len(arg_pairs) - 1 < expected:
            _missing_pname = init_pnames[len(arg_pairs) - 1] if init_pnames and len(arg_pairs) - 1 < len(init_pnames) else None
            _dflt = init_defaults.get(_missing_pname) if _missing_pname else None
            arg_pairs.append(gen._default_expr_to_pair(_dflt))
        # Coerce each argument to its declared __init__ param C type — the
        # field-assignment fallback path below runs _safe_coerce_emit per
        # field, but this __init__-call path historically emitted the raw
        # arg_pairs, so a cross-module `Class(module_name=<boxed local>,
        # aset={..})` passed an int64_t into `char *` / a MojoSet* into
        # `int64_t` uncast (GCC -Wint-conversion, hard error under -fgimple).
        # Stage 5c: a `__init__` parameter tagged at its call sites (a
        # `None`/bool literal, or mixed kinds) is boxed by kind here exactly
        # as a method/function call's argument is; the ctor path built the
        # pairs itself and skipped `_box_param_call_args`.
        _iinit2 = _as_str(struct_name) + '___init__'
        if (getattr(gen, '_param_box_names', None) or {}).get(_iinit2):
            _ipairs2 = ginf._box_param_call_args(
                gen, _iinit2, arg_pairs[1:], list(args), kwargs,
                (getattr(gen, '_method_param_names', None) or {}).get(_iinit2)
                or init_pnames or None)
            arg_pairs = [arg_pairs[0]] + _ipairs2
        _init_full = gen.func_param_types.get(init_fname, [])
        if len(_init_full) == len(arg_pairs):
            for _ai in range(1, len(arg_pairs)):
                _want = _init_full[_ai]
                _have_t, _have_v = arg_pairs[_ai]
                if _want and _have_t and _want != _have_t:
                    _cv = gen._new_temp(_want)
                    gen._safe_coerce_emit(_have_t, _want, _have_v, _cv)
                    arg_pairs[_ai] = (_want, _cv)
        gen._emit_call('void', '', init_fname, arg_pairs, _arg_nodes)
    # `Span(<list>)` is a VIEW of the list's element buffer, not a
    # reinterpretation of the list pointer, and the by-position field writer
    # below gets both halves of that wrong: it assigns the list POINTER to
    # `_data` (a `char *` cast of a `MojoList *`, so every `span[i]` read the
    # list's own header) and assigns nothing at all to `_len`, so `len(span)`
    # answered whatever the fresh allocation happened to hold. Both silent,
    # both exit 0. Recognized here, lowered ONCE, and emitted correctly in the
    # Span branch below; the generic by-position writer is skipped for it so
    # the two do not both write the same struct.
    _span_list = None
    if (struct_name == 'Span' and not _did_init_call
            and _n_args == 1 and _n_kw == 0):
        _sat, _sav = gen.lower_expr(args[0])
        if gimple_ctypes.TypeLattice.is_list(gen._get_actual_type(_sat, _sav)):
            _span_list = _sav
    elif (struct_name == 'Span' and not _did_init_call
            and _n_args == 0 and _n_kw == 1
            and _as_str((kwargs or [('', '')])[0][0]) == 'list'):
        _sat, _sav = gen.lower_expr((kwargs or [('', '')])[0][1])
        if gimple_ctypes.TypeLattice.is_list(gen._get_actual_type(_sat, _sav)):
            _span_list = _sav
    if (not _did_init_call) and (_span_list is None) and (_n_kw > 0 or _n_args > 0):
        # Positional args + keyword args — assign fields by position then by
        # name. Iterate `gen.struct_field_types[struct_name]` (a real dict)
        # directly rather than `list(... .items())` / `dict(...)` — on the
        # self-hosted path a `.items()` 2-tuple comprehension + `list()`/
        # `dict()` round-trip boxes the field-name keys, so the
        # `kname in fields_dict` test below missed every kwarg and
        # `Point(x=3, y=4)` lowered to a bare `_alloc_Point()`.
        _sft = gen.struct_field_types.get(struct_name, {})
        _fnames = []
        for _fn0 in _sft:
            _fnames.append(_as_str(_fn0))
        # CPython's synthesized dataclass __init__ takes a positional
        # parameter ONLY for init fields: a field declared in a base class
        # that is not itself a dataclass is storage the constructor never
        # takes an argument for, and so is a `field(init=False, ...)`
        # declaration. `gen._struct_noninit_fields` (module_gen, recorded
        # at desugar time — the only pipeline point that sees the `init=`
        # flag — and read back post-merge, in the order the merged layout
        # folds base attributes in) names exactly those merged-layout
        # slots for every
        # dataclass struct — filtering here is what keeps a
        # `@dataclass class InstDef(Node)` with a `Node.context` base
        # attribute from shifting its six positional constructor args one
        # slot right (every node read then answered its neighbour — the
        # measured Tools/cases_generator `assert node.kind == "op"` trap).
        # A struct absent from the table (not a dataclass, or a
        # cross-module collision the capture could not see) keeps the
        # legacy full-layout mapping.
        _nif = getattr(gen, '_struct_noninit_fields', None)
        if _nif is not None and struct_name in _nif:
            _excl = _nif[struct_name]
            if _excl:
                _excl_set = set()
                for _en in _excl:
                    _excl_set.add(_as_str(_en))
                _fnames2 = []
                for _fn in _fnames:
                    if _fn not in _excl_set:
                        _fnames2.append(_fn)
                _fnames = _fnames2
        # Assign positional args first (by field declaration order)
        for i, arg in enumerate(args):
            if i < len(_fnames):
                _fnm = _fnames[i]
                _ft = _sft[_fnm]
                at, av = gen.lower_expr(arg)
                gen._safe_coerce_emit(at, _ft, av, f"{t}->{gimple_ctypes._safe_field(_fnm)}")
        # Then assign kwargs by name (may override positional, as in Python)
        for kname, kexpr in (kwargs or []):
            _kn = _as_str(kname)
            if _kn in _sft:
                ftype = _sft[_kn]
                at, av = gen.lower_expr(kexpr)
                gen._safe_coerce_emit(at, ftype, av, f"{t}->{gimple_ctypes._safe_field(_kn)}")
    if struct_name == 'Span':
        # Span is erased to a hardcoded fat-pointer {_data, _len} struct
        # with no notion of its real element type (see struct_field_types
        # seed + _mojo_type's Span/StringSlice branch) — track it
        # ourselves, mirroring the existing _elem_types side-table
        # already used for MojoList *, so _lower_subscript's Span arm can
        # answer `span[i]` with the real element type instead of always
        # assuming a raw byte. Only covers the constructor shapes this
        # file actually needs (Span(ptr=.., length=..), Span(list_var),
        # Span(list=list_var)); anything else leaves _elem_types
        # untracked and _lower_subscript falls back to its existing
        # byte-oriented behavior unchanged.
        kw = dict(kwargs or [])
        elem_ct = None
        if _span_list is not None:
            # `_data` is the list's ELEMENT buffer (MojoList.data is
            # `int64_t *`, per runtime/fire_runtime.h) and `_len` its length.
            # The element type comes from the same `_elem_types` side-table
            # `Span(list)` already registered, so `span[i]`, `len(span)` and
            # the cursor `iter(span)` binds all read one consistent type.
            # `MojoList.data` is `int64_t *` (runtime/fire_runtime.h). Two
            # GIMPLE grammar constraints shape the next three statements, both
            # measured against gcc-15 -fgimple and both about a CAST in an
            # assignment RHS:
            #   - applied directly to a COMPONENT_REF it is `error: invalid
            #     operand in unary operation` (the cast folds onto a MEM_REF,
            #     which a unary op cannot take), so the field is read into a
            #     temp first;
            #   - NESTED (`(char *)(int64_t *)x`) it is `error: expected
            #     expression before '(' token`, so each conversion is its own
            #     statement and a conversion that would be a no-op is dropped
            #     rather than written out.
            # A `char * _data` field must receive a `char *`: handing it the
            # `int64_t *` buffer as-is is `-Wincompatible-pointer-types`.
            _lraw = gen._new_val('int64_t *', f"{_span_list}->data")
            _lelem = gen._elem_of(_span_list) or 'int64_t'
            _lptr = _lelem + ' *'
            _lval = _lraw
            if not gimple_ctypes.TypeLattice.is_word_ptr(_lptr):
                _lval = gen._cast(_lptr, _lraw)
            _dct = gen.struct_field_types.get('Span', {}).get('_data') or 'char *'
            _dbuf = _lval if _dct == _lptr else gen._cast(_dct, f"{_lval}")
            build.assign(gen, f'{t}->_data', f'{_dbuf}')
            _llen = gen._rt_call('int64_t', 'mojo_list_len', [f"{_span_list}"])
            build.assign(gen, f'{t}->_len', f'{_llen}')
            elem_ct = _lelem
        elif 'ptr' in kw and isinstance(kw['ptr'], gimple_ctypes.IdentExpr):
            ptr_ct = _elem_name(gen.var_types.get(kw['ptr'].name))
            if ptr_ct:
                elem_ct = gimple_ctypes._elem_type(ptr_ct)
        elif 'list' in kw and isinstance(kw['list'], gimple_ctypes.IdentExpr):
            elem_ct = gen._elem_types.get(kw['list'].name)
        elif args and isinstance(args[0], gimple_ctypes.IdentExpr):
            elem_ct = gen._elem_types.get(args[0].name)
        if elem_ct:
            _elem_put(gen, t, elem_ct)
    return ctype, t


def _array_field_elem_ptr(gen, member_expr) -> tuple[str, str] | None:
    """If `member_expr` (a MemberExpr, e.g. `world.blocks`) reads a
    fixed-size-array struct field (`var blocks: [Block; N]` — see
    _FIXED_ARRAY_ANN_RE and self._array_field_sizes, populated at struct
    registration in gen_module), return (elem_ptr_ctype, c_expr) where
    c_expr is the array field DECAYED to a real pointer to its first
    element (ordinary C array-to-pointer decay: `obj->field` used where
    a pointer value is expected). Returns None for every other MemberExpr
    (the ordinary field-read path handles those).

    This is the one place that understands the fixed-array field shape's
    C representation; both `_lower_subscript` (read: `obj.field[idx]`
    and, chained, `obj.field[idx].member`) and `_gen_stmt_AssignStmt`'s
    SubscriptExpr-target branch (write: `obj.field[idx] = ...`) call this
    BEFORE falling through to the ordinary `self.lower_expr(member_expr)`
    MemberExpr-read codegen, which has no notion of "this field is a
    whole embedded array, not a scalar or pointer" and could not
    otherwise produce it as a single valid C value. Once this returns a
    real pointer-to-element-type value, every existing pointer-based
    struct/array subscript mechanism elsewhere in this codegen (the
    working List[Struct]-element path, the generic `_mojo_at_` scaled-
    pointer-arithmetic helpers, and the existing whole-struct-array-
    element assignment field-by-field-copy branch) already handles it
    correctly with no further special-casing needed. See
    BUG-2026-008 (box.3d/game) for the motivating real-world case
    (`World.blocks: [Block; MAX_BLOCKS]`)."""
    if not isinstance(member_expr, gimple_ctypes.MemberExpr):
        return None
    base_t, base_v = gen.lower_expr(member_expr.obj)
    if not gimple_ctypes.TypeLattice.ends_in_star(base_t):
        return None
    sn = gimple_exprtypes._struct_name_of(base_t)
    info = gen._array_field_sizes.get(sn, {}).get(member_expr.member)
    if not info:
        return None
    elem_ct, _n = info
    safe_fn = gimple_ctypes._safe_field(member_expr.member)
    ptr_t = f"{elem_ct} *"
    # `-fgimple` rejects a bare array-typed component-ref assigned
    # directly to a pointer variable ("non-trivial conversion in
    # 'component_ref'") — ordinary C's implicit array-to-pointer decay
    # isn't a legal single GIMPLE rvalue; the address of the first
    # element (`&obj->field[0]`, an ADDR_EXPR of an ARRAY_REF) is.
    arr_base = gen._new_val(ptr_t, f"&{base_v}->{safe_fn}[0]")
    return ptr_t, arr_base


def _struct_data_field(gen, ctype: str):
    """Return (field_name, field_ctype) if ctype is a struct pointer with a pointer _data/data field, else (None, None)."""
    if not gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return None, None
    sn = gimple_exprtypes._struct_name_of(ctype)
    if sn in getattr(gen, '_dict_subclass_structs', ()):
        # A builtin-`dict` subclass's `_data` is a synthesized MojoDict *
        # backing store, NOT a Span/List-style raw element buffer —
        # subscript ops on it route through the dict-subclass path, not
        # `_mojo_at_` pointer arithmetic.
        return None, None
    if sn in getattr(gen, '_bytes_subclass_structs', ()):
        # A builtin-`bytes` subclass's `_data` is a synthesized MojoBytes *
        # payload, NOT a Span/List raw element buffer — inherited ops route
        # through the bytes-subclass path, not `_mojo_at_` arithmetic.
        return None, None
    sft = gen.struct_field_types.get(sn, {})
    for fname in ('_data', 'data'):
        ft = sft.get(fname, '')
        if ft and isinstance(ft, str) and gimple_ctypes.TypeLattice.ends_in_star(ft):
            return fname, ft
    return None, None


def _bytes_subclass_of(gen, ctype: str) -> str:
    """If `ctype` is a pointer to a user struct that subclasses builtin
    `bytes` (see gen_module_impl), return the struct name, else ''."""
    if not gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return ''
    sn = gimple_exprtypes._struct_name_of(ctype)
    bsc = getattr(gen, '_bytes_subclass_structs', None)
    if bsc is not None and sn in bsc:
        return sn
    return ''


def _dict_subclass_of(gen, ctype: str) -> str:
    """If `ctype` is a pointer to a user struct that subclasses builtin
    `dict` (see gen_module_impl), return the struct name, else ''."""
    if not gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return ''
    sn = gimple_exprtypes._struct_name_of(ctype)
    dsc = getattr(gen, '_dict_subclass_structs', None)
    if dsc is not None and sn in dsc:
        return sn
    return ''


def _struct_defines_method(gen, sn: str, mname: str) -> bool:
    if not sn:
        return False
    sig = gen._struct_method_signatures.get(_sms_key(sn, mname))
    return sig is not None and len(sig) > 0


def _dict_subclass_defines(gen, sn: str, method: str) -> bool:
    """True if `sn` OR a local base up its inheritance chain defines its
    own `method` — an override that must win over builtin-`dict`
    delegation through the hidden `_data` backing store. The builtin
    terminal base (`dict`) contributes no method bodies of its own."""
    if not sn:
        return False
    seen = set()
    stack = [sn]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        if gen._struct_defines_method(cur, method):
            return True
        for b in (getattr(gen, '_struct_bases', {}).get(cur) or []):
            stack.append(b)
    return False


def _emit_struct_subscript_write(gen, obj_v: str, obj_t: str, idx_v: str, val: str, val_t: str) -> bool:
    """Emit `obj[idx] = val` for a struct-with-_data pointer. Returns True if handled."""
    fname, ftype = gen._struct_data_field(obj_t)
    if fname is None:
        return False
    if ftype and isinstance(ftype, str) and gimple_ctypes.TypeLattice.ends_in_star(ftype):
        dp = gen._new_val(ftype, f"{obj_v}->{fname}")
        # GIMPLE: can't chain casts in one expr; split into two steps
        vp = gen._cast('void *', dp)
        i64p = gen._cast('int64_t *', vp)
    elif ftype and isinstance(ftype, str) and gimple_ctypes.TypeLattice.is_int_word(ftype):
        dp = gen._new_val(ftype, f"{obj_v}->{fname}")
        vp = gen._cast('void *', dp)
        i64p = gen._cast('int64_t *', vp)
    else:
        dp = gen._new_val(ftype, f"{obj_v}->{fname}")
        vp = gen._cast('void *', dp)
        i64p = gen._cast('int64_t *', vp)
    idx64 = gen._new_val('int64_t', f"(int64_t) {idx_v}")
    gen._ptr_helpers_needed.add('int64_t')
    addr = gen._rt_call('int64_t *', '_mojo_at_int64_t', [f"{i64p}", idx64])
    v64 = gen._new_temp('int64_t')
    gen._safe_coerce_emit(val_t, 'int64_t', val, v64)
    build.assign(gen, f'*{addr}', f'{v64}')
    return True


def _mark_unknown_list_elem(gen, list_val: str, t: str) -> None:
    """`xs[i]` of a list whose element kind was never recorded is a word of
    unknown kind, for the reason `_mark_unknown_dict_value` gives: the
    measured case is `_pnames[_i]` over a dict value holding unpacked
    parameter NAMES, whose `key + '::' + _pnames[_i]` rendered the address."""
    if gen._elem_types.get(list_val) is None:
        gen._word_mark_dyn(t)


def _record_dict_read_src(gen, t: str, dict_val: str, key_val: str, key_ctype: str) -> None:
    """Remember where a dict read's value came from, so an identity test against None
    can re-read the entry with every kind boxed (`mojo_dict_subscript_tagged`). The
    re-read is only ever emitted for a `None` literal comparison, which has no side
    effects, so the dict is unchanged between the read and the test."""
    if getattr(gen, '_dict_read_src', None) is None:
        gen._dict_read_src = {}
    gen._dict_read_src[_as_str(t)] = (_as_str(dict_val), _as_str(key_val), _as_str(key_ctype))


def _mark_unknown_dict_value(gen, dict_val: str, t: str, key_val: str = None, key_kind: str = None) -> None:
    """`d[k]` read through the int view of a dict whose VALUE type was
    never recorded is a word of unknown kind -- the measured case is the
    self-hosted compiler's own `api = gen._generator_api[name]` record
    (`{'base': str, 'params': list, ...}`), whose `f"{api['base']}_start"`
    formatted the name's ADDRESS as a decimal and called
    `519088207808_start`. Recorded as such, a stringification asks the
    runtime (`mojo_cstr_or_int_str`), which renders an integer as its
    decimal and a string as itself. We also remember (dict,key,key_kind)
    for reads whose slot kind is only known at runtime so repr/stringify can
    recover it (None/True/1.5, etc.) instead of printing the raw int64_t word."""
    if dict_val not in gen._dict_val_types:
        gen._word_mark_dyn(t)
    # The accessor is `mojo_dict_subscript_boxed`, which answers a kind-4
    # slot (a stored `None`) with the SHARED NONE BOX and every other slot
    # with its own word. A dict whose recorded domain is a SCALAR (or a
    # scalar beside a reference, stored 'mixed') therefore spells its None
    # as that box, and `d[k] is None` must ask the box's kind rather than
    # compare the word with 0: the box's address is non-zero, so
    # `{"tags": None}["tags"] is None` printed False
    # (containers/39_list_of_dicts). `_dict_slot_none_is_box` is the one
    # rule for that domain test: a REFERENCES-only domain's None is NULL and
    # an unrecorded one is silence (stage 5c rule 1 / rule 3), and marking
    # those made `d[k] is None` False for a NULL struct pointer (the
    # `pick(d, "b")` deref). The flag only changes the None
    # identity/equality gate; `mojo_word_is_none` is a registry test that
    # answers False for an int 0, a string pointer and the double/bool boxes.
    if ginf._dict_slot_none_is_box(gen, dict_val):
        gen._word_mark_maybe_none(t)
    _dsr = getattr(gen, '_dict_slot_reads', None)
    if _dsr is None:
        return
    if key_kind == 'str' and key_val is not None:
        # A transient dict-key string may be released after the read/get call;
        # keep it alive for later boxing or slot-repr lookups.
        _cks = getattr(gen, '_cstr_key_src', None)
        if _cks is not None:
            _cks.pop(key_val, None)
        _dsr[t] = (dict_val, key_val, 'str')
    elif key_kind == 'bytes' and key_val is not None:
        _dsr[t] = (dict_val, key_val, 'bytes')
    elif key_kind == 'none':
        _dsr[t] = (dict_val, None, 'none')


def _refuse_namedtuple_tuple_use(gen, ot: str, use: str) -> None:
    """Refuse a tuple operation (`use`: "indexing", ...) on a value whose
    static C type `ot` is a namedtuple class lowered by fire_compiler.
    desugar_namedtuples. The lowered class has named fields only, so the
    operation would read struct storage as a tuple: `pts[0][0]` printed a
    stack address with exit 0. Keyed on the static type, so it also catches a
    namedtuple reached through a container, which the desugar's name tracking
    cannot see."""
    if not isinstance(ot, str):
        return
    _base = ot.rstrip(' *')
    if _base in gen._namedtuple_class_names:
        raise RuntimeError(
            f'cannot compile module: {use} a namedtuple {_base} value; the compiled '
            'path lowers it as a class with named fields and has no tuple protocol '
            '(bug:COMPILE_FAIL_collections___init__)')


def _list_slot_bytes(gen, list_val: str, idx64: str) -> tuple[str, str]:
    """A `bytes` slot read off a list at a constant index.

    The slot is held in the list's raw int64_t word and the word IS the
    `MojoBytes *` pointer (see fire_runtime.h's MojoList comment), so the
    accessor reads the int and the cast rebuilds the pointer. Shared by the
    two constant-index slot arms in `_lower_subscript` -- the per-slot
    `_struct_slot_kinds` table and the `_tuple_slot_types` table -- which
    would otherwise spell the same coercion twice: the no-new-casts guard
    counts spellings, and a duplicate is a second site to keep in sync.
    """
    _bt = gen._rt_call('int64_t', 'mojo_list_get_int', [list_val, idx64])
    return 'MojoBytes *', gen._new_val(
        'MojoBytes *', f"(MojoBytes *)(uintptr_t){_bt}")


def _ls_pointer_arith(gen, iv, ot, ov) -> tuple[str, str]:
    """`x[i]` where `x` is a pointer to a struct: a tracked element type on a raw span reads one tracked element through the scaled-arithmetic helper, and every other pointer reads its element size by byte arithmetic.

    One arm of `_lower_subscript`, which tests the condition and calls this."""
    tracked = gimple_ctypes._elem_name(gen._elem_types.get(ov))
    # ANY tracked element type, not only a known struct. Gating on
    # `tracked in gen.struct_field_types` made the tracked path
    # unreachable for every SCALAR span, so `span[2]` on a `Span([1,2,3])`
    # fell to the byte-oriented fallback below and read ONE BYTE where the
    # element is eight — silently, exit 0, and the byte happened to be
    # part of the right number often enough to look plausible.
    if tracked:
        # Span's hardcoded {_data, _len} model always assumes a raw
        # byte element (see struct_field_types['Span'] and
        # _struct_data_field) — but this particular Span * was
        # constructed from a real struct-typed source and its element
        # type was tracked (_lower_struct_constructor's Span
        # handling), mirroring the existing _elem_types side-table
        # already used for MojoList *. Cast the raw byte _data
        # pointer through the real element pointer type and reuse the
        # same generic _mojo_at_ scaled-arithmetic helper (already
        # works for any element C type, struct or scalar — no new
        # helper-generation code needed) instead of the byte-oriented
        # fallback below.
        fname, ftype = gen._struct_data_field(ot)
        if fname is not None:
            raw = gen._new_val(ftype, f"{ov}->{fname}")
            et_ptr = tracked + ' *'
            dp = gen._cast(et_ptr, raw)
            cn = gimple_ctypes._c_id(tracked)
            gen._ptr_helpers_needed.add(tracked)
            idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
            addr = gen._rt_call(et_ptr, f"_mojo_at_{cn}", [f"{dp}", idx64])
            t = gen._new_val(tracked, f"*{addr}")
            return tracked, t
    fname, ftype = gen._struct_data_field(ot)
    if fname is not None:
        dp = gen._new_val(ftype, f"{ov}->{fname}")
        et = gimple_ctypes._elem_type(ftype)
        cn = gimple_ctypes._c_id(et)
        gen._ptr_helpers_needed.add(et)
        idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
        addr = gen._rt_call(ftype, f"_mojo_at_{cn}", [f"{dp}", idx64])
        if gimple_ctypes.TypeLattice.is_void(et):
            return ftype, addr
        t = gen._new_val(et, f"*{addr}")
        return et, t
    # No `_data`/`data` sugar field on this struct: this is NOT a
    # Span/List-style container providing `container[i]` sugar over
    # its own internal buffer — it's genuine pointer-to-struct-array
    # arithmetic, i.e. `p[i]` for a bare `p: UnsafePointer[T]` (or
    # `OwnedPointer`/`ArcPointer`/`Pointer`) whose pointee type T
    # simply doesn't happen to have a `_data` field. `p[i]` there
    # means "the T at this address plus i elements" — kept as a
    # `T *` (this codegen's universal "a struct value is always T *"
    # convention, BUG-2026-030), NOT collapsed to an opaque int64_t
    # handle, so a chained `.field` read/write off the result routes
    # through the ordinary `ptr->member` path instead of falling to
    # the dynamic/boxed `mojo_obj_getattr` fallback (which doesn't
    # know this struct's real layout and raises "AttributeError:
    # `<field>`" at runtime — see bugs/CODEGEN_struct_pointer_deref_
    # field_access_crash.md; previously EVERY struct-typed
    # UnsafePointer subscript without a `_data` field hit exactly
    # this bug, since `_struct_data_field` only recognizes the
    # Span/List sugar shape, not plain data structs).
    cn = gimple_ctypes._c_id(ot[:-2])
    gen._ptr_helpers_needed.add(ot[:-2])
    idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
    addr = gen._rt_call(ot, f"_mojo_at_{cn}", [f"{ov}", idx64])
    return ot, addr


def _ls_scalar_word(gen, idx_type, iv, ot, ov, obj_node=None) -> tuple[str, str]:
    """`x[i]` where `x` is an int, int64_t or bool word: a word of unknown kind dispatches on its runtime kind here, a tagged word there, and an untagged word is read as a list of boxed values.

    One arm of `_lower_subscript`, which tests the condition and calls this."""
    # A WORD OF UNKNOWN KIND — an unannotated parameter, a dyn local, a
    # dict-slot read — may hold a list, a str, a bytes or a dict, and the
    # subscript lowering used to guess `MojoList *` for it. That guess was a
    # SIGSEGV for every string receiver: `mojo_list_get_untyped` on a
    # `char *` reads the string's own bytes as a list header (measured:
    # `def by_last(s): return s[-1]` called with a word from `sorted(...,
    # key=by_last)`, and `lambda w: w[-1:]`, funcs corpus 2026-12-02).
    # `mojo_word_subscript` is the same runtime dispatcher `mojo_len_word`
    # and `mojo_word_slice` already provide for this value model, and it
    # raises TypeError for a scalar receiver instead of reading its heap
    # cell as a container. Checked FIRST because unlike the tagged arm below
    # there is no box to read a kind from: the name is the only evidence.
    if obj_node is not None and _is_dyn_word_operand(gen, obj_node, ov):
        _wi = gen._to_int64(idx_type, iv)
        _wt = gen._call_expr('int64_t', 'mojo_word_subscript',
                             [('int64_t', ov), ('int64_t', _wi)])
        gen._word_mark_dyn(_wt)
        return 'int64_t', _wt
    # A TAGGED word (`_tagged_word_vals`: the result of a float+pointer
    # mixed return, or a kind-mixed yield) may hold a list/tuple, a str,
    # a bytes or a scalar. Its kind is a runtime fact, so the subscript is
    # dispatched there (`mojo_word_subscript`) instead of guessing one
    # container from the erased int64_t — a guess that read a str's bytes
    # as a list header. A list slot's float comes back BOXED, which is the
    # same tagged word the rest of this path already consumes.
    if gen._word_is_tagged(ov):
        _wi = gen._to_int64(idx_type, iv)
        _wt = gen._call_expr('int64_t', 'mojo_word_subscript',
                             [('int64_t', ov), ('int64_t', _wi)])
        gen._word_mark_boxed(_wt)
        gen._word_mark_tagged(_wt)
        gen._word_mark_dyn(_wt)
        return 'int64_t', _wt
    # Check actual type for globals loaded as int64_t
    actual_type = gen._get_actual_type(ot, ov)
    if gimple_ctypes.TypeLattice.is_cstr(actual_type):
        # A string boxed as int64_t (its declared storage type was
        # widened joining with other assignment sites in the same
        # function — see _lower_builtin_len's identical blind spot,
        # fixed alongside this) still needs real char indexing, not
        # the MojoList* fallback below: that reinterprets the
        # string's own bytes as a MojoList header and segfaults deep
        # in mojo_list_get_int. Found via fire_compiler.py's own
        # `rest[0]` in _strip_string_prefix_and_quotes.
        cp = gen._cast('char *', gen._ensure_local(ot, ov))
        idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
        # `s[i]` on a str is a 1-char STRING, not a character code —
        # the same rule as _gen_for_cstr / _compr_cstr_loop (see those
        # for what returning a bare `char` broke). `mojo_char_at_str` is
        # `mojo_char_to_str` reached through the string and the index,
        # because gimple rejects a `char` argument ("invalid argument
        # to gimple call" — a char is promoted to int64_t
        # non-trivially) so the two-step spelling is not available here.
        # It shares mojo_char_to_str's immortal 256-entry table, so a
        # character costs no allocation; `mojo_cstr_slice(s, i, i + 1)`
        # was correct and leaked one malloc per character, owned by
        # nobody (see runtime/fire_runtime.c's own comment: 1226 bytes a
        # pass over a 96-character line, measured).
        # `_mojo_at_char` is not emitted here: it returns a pointer INTO
        # the string, which is not NUL-terminated and so is not a str.
        return 'char *', gen._rt_call('char *', 'mojo_char_at_str_cp', [cp, idx64])
    # A STRING index proves the container is a dict even when its own
    # type is opaque: no list is indexable by a string. `pat.fields`
    # in ast_rewriter.py is exactly this — the A5 boxed-member read
    # can't type it (Node.fields is a boxed int64_t while
    # StructDef.fields is a MojoList*, so _known_field_type is
    # ambiguous), and `pat.fields[fname]` with `fname` a dict key then
    # fell to the MojoList* fallback below, reinterpreting the dict
    # header as a list and faulting inside mojo_list_get_int.
    _idx_is_str = ((gimple_ctypes.TypeLattice.is_str(idx_type) or gimple_ctypes.TypeLattice.is_cstr(idx_type))
                   or gimple_ctypes.TypeLattice.is_cstr(gen._get_actual_type(idx_type, iv)))
    if gimple_ctypes.TypeLattice.is_dict(actual_type) or (_idx_is_str and not (gimple_ctypes.TypeLattice.is_set(actual_type) or gimple_ctypes.TypeLattice.is_list(actual_type))):
        # Dict subscript: int64_t → MojoDict *
        dp = gen._coerce_to_type(ot, 'MojoDict *', gen._ensure_local(ot, ov))
        # Propagate dict value type from source (ov) so _dict_val_of
        # below returns the correct value type (char * etc.) instead
        # of defaulting to int64_t — fixes BUG-2026-043.
        if ov in gen._dict_val_types:
            gen._dict_val_types[dp] = gen._dict_val_types[ov]
        # Ensure index is char * for dict access (all dict keys are strings in runtime)
        idx_type_for_dict, idx_for_dict = gen._char_to_cstr(idx_type, iv, True, True)
        val_ctype = gen._dict_val_of(dp)
        if gimple_ctypes.TypeLattice.is_double(val_ctype):
            t = gen._call_expr('double', 'mojo_dict_subscript_double', [('MojoDict *', dp), (idx_type_for_dict, idx_for_dict)])
            return 'double', t
        if gimple_ctypes.TypeLattice.is_cstr(val_ctype):
            t = gen._call_expr('char *', 'mojo_dict_subscript_str', [('MojoDict *', dp), (idx_type_for_dict, idx_for_dict)])
            return 'char *', t
        if gimple_ctypes.TypeLattice.is_cstr(idx_type_for_dict):
            _cks = getattr(gen, '_cstr_key_src', None)
            if _cks is not None:
                _cks.pop(idx_for_dict, None)
        t = gen._call_expr('int64_t', 'mojo_dict_subscript_boxed', [('MojoDict *', dp), (idx_type_for_dict, idx_for_dict)])
        _mark_unknown_dict_value(gen, dp, t, idx_for_dict, 'str')
        return 'int64_t', t
    # Otherwise treat as MojoList* stored as int; cast and subscript
    lp = gen._coerce_to_type(ot, 'MojoList *', gen._ensure_local(ot, ov))
    idx64 = gen._to_int64(idx_type, iv)
    # Copy element type tracking from the int64_t temp to the MojoList * temp
    # This is critical for nested list access: when lp came from arr[i], we need to know
    # what elements lp contains so subsequent accesses like lp[j] use the right function
    if ov in gen._elem_types:
        _elem_put(gen, lp, gen._elem_types[ov])
    if ov in gen._nested_elem_types:
        gen._nested_elem_types[lp] = gen._nested_elem_types[ov]
    # The same list, cast: it keeps the per-slot kinds the word carried (a
    # module global's, see _note_global_slot_kinds), or a mixed slice reads
    # its doubles' bits as ints.
    if gen._word_has_slot_kinds(_as_str(ov)):
        gen._word_mark_slot_kinds(_as_str(lp))
    if _as_str(ov) in gen._struct_slot_kinds:
        gen._struct_slot_kinds[_as_str(lp)] = gen._struct_slot_kinds[_as_str(ov)]
    # Get element type: check _elem_types (if ov is a tracked temp), else check _nested_elem_types
    elem = gen._elem_of(ov)
    if not elem or gimple_ctypes.TypeLattice.is_word(elem):
        # Check if ov came from a subscript that returned a list with tracked nested elements
        if ov in gen._elem_types:
            elem = gen._elem_types[ov]
        elif ov in gen._nested_elem_types:
            elem = gen._nested_elem_types[ov]
    # A list that records its own per-slot kinds (a mixed literal, a slice of
    # one, a module global holding one) reads each slot through the boxed
    # accessor, as the direct list branch does: its tracked element type is
    # the promoted one, wrong for the int slots.
    if gen._word_has_slot_kinds(_as_str(lp)):
        t = gen._rt_call('int64_t', 'mojo_list_get_boxed', [lp, idx64])
        gen._word_mark_boxed(t)
        return 'int64_t', t
    if gimple_ctypes.TypeLattice.is_cstr(elem):
        t = gen._rt_call('char *', 'mojo_list_get_str', [lp, idx64])
        return 'char *', t
    if gimple_ctypes.TypeLattice.is_double(elem):
        t = gen._rt_call('double', 'mojo_list_get_double', [lp, idx64])
        return 'double', t
    t = gen._rt_call('int64_t', 'mojo_list_get_int', [lp, idx64])
    # Any OTHER pointer element type (struct pointers like Recipe*,
    # or MojoDict*/MojoList*/MojoSet*) was falling all the way
    # through to the plain int64_t return below, unlike the direct
    # `ot == 'MojoList *'` branch above which already casts back to
    # `elem` when it ends in ' *'. Every global container is boxed
    # as int64_t at the C struct level (see "Globals are stored at
    # C level as int64_t" elsewhere in this file), so a global
    # `List[Struct]` ALWAYS arrives here via this opaque-cast path,
    # never the direct branch -- meaning a struct-element global
    # list's reads always silently degraded to raw int64_t instead
    # of the real struct pointer, and a later `.field` access on
    # that mistyped int64_t fell back to dynamic `_mojo_dispatch_
    # getattr`, which only recognizes the FIRST field of the
    # boxed-int64_t "value" mojo_list_get_int actually returned
    # (the pointer's own low bytes were being read further, not the
    # struct's memory at all) -- e.g. `r.width`/`r.output_id` in
    # box.3d/game/lib/recipes.mojo's `match_shaped` reading garbage
    # for every recipe. See bugs/DYLIB_struct_list_index_reads_
    # first_field_only_wrong_craft_results.md.
    if elem and gimple_ctypes.TypeLattice.ends_in_star(elem):
        gen._actual_types[t] = elem
        cast_t = gen._cast(elem, t)
        gen._actual_types[cast_t] = elem
        if gimple_ctypes.TypeLattice.is_list(elem):
            if ov in gen._tuple_slot_types:
                gen._tuple_slot_types[cast_t] = gen._tuple_slot_types[ov]
                gen._tuple_slot_types[t] = gen._tuple_slot_types[ov]
            if ov in gen._nested_elem_types:
                _elem_put(gen, cast_t, gen._nested_elem_types[ov])
                _elem_put(gen, t, gen._nested_elem_types[ov])
        if gimple_ctypes.TypeLattice.is_dict(elem) and ov in gen._dict_val_types:
            gen._dict_val_types[cast_t] = gen._dict_val_types[ov]
        return elem, cast_t
    _mark_unknown_list_elem(gen, lp, t)
    return 'int64_t', t


def _ls_dict(gen, idx_type, iv, ov) -> tuple[str, str]:
    """`x[k]` where `x` is a `MojoDict *`: the slot is probed and read in the key's own domain (bytes keys by content) and returned converted to the dict's value type.

    One arm of `_lower_subscript`, which tests the condition and calls this."""
    # A bytes KEY reads from its own key domain (see _DictSlot.keykind);
    # `_char_to_cstr` on a `MojoBytes *` would cast the POINTER to char*
    # and probe for that address, which never matches what the write side
    # stored. Keyed by content, exactly like the str path.
    if gimple_ctypes.TypeLattice.is_bytes(idx_type):
        val_ctype = gen._dict_val_of(ov)
        _mixed = gen._dict_val_mixed(ov)
        if gimple_ctypes.TypeLattice.is_cstr(val_ctype) and not _mixed:
            return 'char *', gen._call_expr('char *', 'mojo_dict_subscript_bytes_str',
                                            [('MojoDict *', ov), ('MojoBytes *', iv)])
        if gimple_ctypes.TypeLattice.is_double(val_ctype) and not _mixed:
            return 'double', gen._call_expr('double', 'mojo_dict_subscript_bytes_double',
                                            [('MojoDict *', ov), ('MojoBytes *', iv)])
        if gimple_ctypes.TypeLattice.is_bytes(val_ctype) and not _mixed:
            # A bytes VALUE stored under a bytes key: the slot holds the
            # `MojoBytes *` word. The boxed reader raises for a miss (the
            # subscript contract) and hands back the int slot's own word.
            _raw_b = gen._call_expr('int64_t', 'mojo_dict_subscript_bytes_boxed',
                                    [('MojoDict *', ov), ('MojoBytes *', iv)])
            return val_ctype, gen._cast(val_ctype, _raw_b)
        t = gen._call_expr('int64_t', 'mojo_dict_subscript_bytes_boxed',
                           [('MojoDict *', ov), ('MojoBytes *', iv)])
        _mark_unknown_dict_value(gen, ov, t, iv, 'bytes')
        return 'int64_t', t
    # Ensure index is char * for dict subscript access (all dict keys are strings in runtime)
    idx_type, iv = gen._char_to_cstr(idx_type, iv, True, True)
    val_ctype = gen._dict_val_of(ov)
    _mixed = gen._dict_val_mixed(ov)   # a dict of disagreeing values: only the boxed read keeps each slot's kind
    if gimple_ctypes.TypeLattice.is_double(val_ctype) and not _mixed:
        t = gen._call_expr('double', 'mojo_dict_subscript_double', [('MojoDict *', ov), (idx_type, iv)])
        return 'double', t
    if gimple_ctypes.TypeLattice.is_cstr(val_ctype) and not _mixed:
        t = gen._call_expr('char *', 'mojo_dict_subscript_str', [('MojoDict *', ov), (idx_type, iv)])
        return 'char *', t
    if (gimple_ctypes.TypeLattice.is_set(val_ctype) or gimple_ctypes.TypeLattice.is_dict(val_ctype)
            or gimple_ctypes.TypeLattice.is_list(val_ctype) or gimple_ctypes.TypeLattice.is_bytes(val_ctype)):
        # Pointer value stored boxed as int64_t; recover the real type so a
        # later v[k2] / v.get(...) dispatches on the right container. BYTES
        # is the same shape: its slot holds the `MojoBytes *` word, and a
        # `char *`-only read printed a set repr for it (`print(d["a"])`).
        raw = gen._call_expr('int64_t', 'mojo_dict_subscript_int', [('MojoDict *', ov), (idx_type, iv)])
        t = gen._cast(val_ctype, raw)
        # `d[k]` where `d: dict[K, dict[K2, V2]]` — carry V2 onto the inner
        # dict temp so `d[k][k2]` / `d[k].items()` type right (bug: every
        # `member in gen.struct_field_types[sn]` no-op'd on an int64_t).
        _nd = gen._dict_nested_val_types.get(ov)
        if _nd and gimple_ctypes.TypeLattice.is_dict(val_ctype):
            gen._dict_val_types[t] = _nd
        return val_ctype, t
    # Keep the key alive for later slot-repr/boxing lookups (recorded below).
    if gimple_ctypes.TypeLattice.is_cstr(idx_type):
        _cks = getattr(gen, '_cstr_key_src', None)
        if _cks is not None:
            _cks.pop(iv, None)
    # A CONTAINER key (a tuple) is passed as its word; the placeholder is
    # renamed to the `_kw` twin, which reads it by content. Recording the
    # slot read below under the key's CHARACTERS would make a later read of
    # the same name (`print(x)`) look the tuple up by its pointer, and miss.
    _word_key = _as_str(iv) in gen._kw_key_src
    t = gen._call_expr('int64_t', 'mojo_dict_subscript_boxed', [('MojoDict *', ov), (idx_type, iv)])
    _record_dict_read_src(gen, t, ov, iv, idx_type)
    if not _word_key:
        _mark_unknown_dict_value(gen, ov, t, iv, 'str' if gimple_ctypes.TypeLattice.is_cstr(idx_type) else None)
    return 'int64_t', t


def _ls_list(gen, node: gimple_ctypes.SubscriptExpr, iv, ov) -> tuple[str, str]:
    """`xs[i]` where `xs` is a `MojoList *`: a literal index on a list with per-slot or per-element kinds reads the slot with its own accessor, and every other index reads the list's uniform element type.

    One arm of `_lower_subscript`, which tests the condition and calls this."""
    elem = gen._elem_of(ov)
    # A `struct.unpack(...)` result has ONE container ctype but a
    # per-slot real kind, known statically from the format. Prefer it
    # over the uniform element type so a format mixing ints and floats
    # reads each slot correctly instead of handing back a float's raw
    # IEEE bits. Needs a literal index (the overwhelmingly common shape:
    # `a, b = struct.unpack('<if', buf)` then `a`/`b`); a computed
    # index genuinely has no static answer, so it keeps the uniform
    # fallback rather than guessing.
    _sk = gen._struct_slot_kinds.get(ov)
    if isinstance(_sk, ginf._RuntimeKinded):
        _sk = None      # kinds only known at run time: the boxed read below
    if _sk and isinstance(node.index, gimple_ctypes.IntLiteral):
        _si = node.index.value
        if 0 <= _si < len(_sk):
            _skd = _sk[_si]
            idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
            if gimple_ctypes.TypeLattice.is_double(_skd):
                return 'double', gen._rt_call('double', 'mojo_list_get_double_checked', [f"{ov}", idx64])
            if _skd == 'none' or _skd == 'n':
                t = gen._rt_call('int64_t', 'mojo_list_get_boxed', [f"{ov}", idx64])
                gen._word_mark_boxed(t)
                gen._word_mark_tagged(t)
                return 'int64_t', t
            if _skd == 'bytes':
                return _list_slot_bytes(gen, ov, idx64)
            if _skd == 'str':
                # A `char *` slot, held in the raw int64_t slot (see
                # fire_runtime.h's MojoList comment), so this is the
                # string accessor and NOT a coercion: the word IS the
                # pointer. `'str'` reaches this table two ways — a
                # `struct.unpack` format can never produce it, so it is
                # always a heterogeneous list LITERAL, including one that
                # came back through a `return`
                # (`gen._return_value_slot_kinds`).
                return 'char *', gen._rt_call('char *', 'mojo_list_get_str_checked', [f"{ov}", idx64])
            # The slot's kind IS an int, so `is None` on it is False -- but
            # the lowered test is `word == 0`, which is TRUE for the int 0.
            # Marking the read "may be the None box" routes the identity
            # test through `mojo_word_is_none`, whose raw-word answer is the
            # correct False (`swap(None, 0)[0] is None` printed True,
            # params/13_return_tuple_unpack).
            _it = gen._rt_call('int64_t', 'mojo_list_get_int_checked', [f"{ov}", idx64])
            gen._word_mark_maybe_none(_it)
            return 'int64_t', _it
    # A tuple (or any list with per-slot C types recorded) subscripted at
    # a compile-time constant index: the slot's own C type is the answer.
    # This must run BEFORE the generic `_maybe_kinds_vals` boxed read,
    # because `mojo_list_get_boxed` returns a raw container pointer for a
    # nested-list slot (MOJO_KIND_LIST is "its own answer") while the
    # lowering would still type it as a boxed int64_t — so `print(t[0])`
    # on `t = ([1, 2], 3)` printed the list's address as a decimal instead
    # of `[1, 2]` (`test_runtime_diff.py::tuple_with_a_nested_container_
    # slot`). `_tuple_slot_types` carries the static C type; use it and
    # propagate the slot value's nested tracking the same way the uniform
    # pointer-element path does below.
    # Membership on the typed `dict[str, list]` field, not `getattr(..., {}).get(ov)`:
    # an untyped `.get` miss is the shared None BOX (non-zero), so on the self-hosted
    # path every list took this arm with a garbage slot row and read `argv[0]` of a
    # `List[String]` through the int accessor instead of the str one.
    _ts: list = []
    if ov in gen._tuple_slot_types:
        _ts = gen._tuple_slot_types[ov]
    if _ts and isinstance(node.index, gimple_ctypes.IntLiteral):
        _si = node.index.value
        if 0 <= _si < len(_ts):
            _sct = _as_str(_ts[_si])
            idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
            if gimple_ctypes.TypeLattice.is_double(_sct):
                return 'double', gen._rt_call('double', 'mojo_list_get_double_checked', [f"{ov}", idx64])
            if gimple_ctypes.TypeLattice.is_cstr(_sct):
                return 'char *', gen._rt_call('char *', 'mojo_list_get_str_checked', [f"{ov}", idx64])
            if gimple_ctypes.TypeLattice.is_bytes(_sct):
                return _list_slot_bytes(gen, ov, idx64)
            if gimple_ctypes.TypeLattice.is_bool(_sct):
                return '_Bool', gen._cast(
                    '_Bool',
                    gen._rt_call('int64_t', 'mojo_list_get_int_checked', [f"{ov}", idx64]))
            # A WORD slot of a tuple whose kinds are a RUNTIME row (a
            # returned tuple, a heterogeneous literal) must be read BOXED,
            # exactly as the `_word_has_slot_kinds` arm below does: this
            # static record only names the C type, and for a mixed tuple the
            # None slot is the shared box while the int slot is a bare word.
            # The plain read handed both back as 0, so `swap(None, 0)[0] is
            # None` (a bare 0) compared TRUE (params/13_return_tuple_unpack).
            # The boxed read is the identity for an int slot, and the
            # maybe-none mark routes the identity test through the box's
            # kind instead of `word == 0`.
            if (gimple_ctypes.TypeLattice.is_word(_sct)
                    and gen._word_has_slot_kinds(ov)):
                t = gen._rt_call('int64_t', 'mojo_list_get_boxed', [f"{ov}", idx64])
                gen._word_mark_boxed(t)
                gen._word_mark_maybe_none(t)
                return 'int64_t', t
            t = gen._rt_call('int64_t', 'mojo_list_get_int_checked', [f"{ov}", idx64])
            if _sct and gimple_ctypes.TypeLattice.ends_in_star(_sct):
                gen._actual_types[t] = _sct
                cast_t = gen._cast(_sct, t)
                gen._actual_types[cast_t] = _sct
                if gimple_ctypes.TypeLattice.is_list(_sct):
                    if ov in gen._tuple_slot_types:
                        gen._tuple_slot_types[cast_t] = gen._tuple_slot_types[ov]
                        gen._tuple_slot_types[t] = gen._tuple_slot_types[ov]
                    if ov in gen._nested_elem_types:
                        _elem_put(gen, cast_t, gen._nested_elem_types[ov])
                        _elem_put(gen, t, gen._nested_elem_types[ov])
                    else:
                        _elem_put(gen, t, gen._elem_types.get(ov, 'int64_t'))
                        if (gimple_ctypes.TypeLattice.is_word(gimple_ctypes._elem_stored(gen, t))
                                and ov in gen._elem_types):
                            _elem_put(gen, cast_t, gen._elem_types[ov])
                if gimple_ctypes.TypeLattice.is_dict(_sct) and ov in gen._dict_val_types:
                    gen._dict_val_types[cast_t] = gen._dict_val_types[ov]
                return _sct, cast_t
            _mark_unknown_list_elem(gen, ov, t)
            return 'int64_t', t
    suf  = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, ov))
    idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
    # A list that records its OWN per-slot kinds, read at an index that is
    # not a compile-time constant, is the one read with no static answer:
    # the loop variable of `for x in struct.unpack('<if', buf)` and the
    # value of `struct.unpack('<if', buf)[i]` both used to come out of
    # one accessor, which hands back a float slot's raw IEEE-754 bits.
    # The runtime knows the kind, so read it there and let the box carry
    # it out of the slot; the consumer resolves it (see gen._boxed_vals).
    # Checked BEFORE the uniform-suffix branches, because a heterogeneous
    # list's tracked element type is its PROMOTED one — 'double' for
    # `[1, 2.5]` — which is exactly the answer that is wrong for its int
    # slot. A list with no kinds of its own is unaffected: a set
    # membership test at compile time, and the identical accessor
    # otherwise.
    if gen._word_has_slot_kinds(ov):
        t = gen._rt_call('int64_t', 'mojo_list_get_boxed', [f"{ov}", idx64])
        gen._word_mark_boxed(t)
        # An int slot comes back as its raw word (not a box), so the
        # identity test must ask the runtime rather than compare the word
        # with 0 (see the static-kind arm above; same defect).
        gen._word_mark_maybe_none(t)
        # A list-of-lists slot: the boxed read hands back the inner list's
        # container pointer, so the word keeps the inner list's type and its
        # element type. Without it `grid[0][0]` read a double row through
        # `mojo_list_get_int` (the ints' accessor) and returned its raw bits.
        if elem and gimple_ctypes.TypeLattice.is_list(elem) and ov in gen._nested_elem_types:
            gen._actual_types[t] = elem
            _elem_put(gen, t, gen._nested_elem_types[ov])
        return 'int64_t', t
    if gimple_ctypes.TypeLattice.is_double(suf):
        t = gen._rt_call('double', 'mojo_list_get_double_checked', [f"{ov}", idx64])
        return 'double', t
    if suf == 'str':
        t = gen._rt_call('char *', 'mojo_list_get_str_checked', [f"{ov}", idx64])
        return 'char *', t
    if gen._elem_types.get(ov) is None and not (elem and gimple_ctypes.TypeLattice.ends_in_star(elem)):
        # A list whose element kind was never recorded here (a parameter such
        # as `def f(args: list)`, or a slice of one): the static answer is
        # "unknown", so the RUNTIME kind is the only true one. The plain
        # `mojo_list_get_int_checked` returned the bare slot word, which made
        # a str slot an int when it was re-appended (`rest.append(args[i])`
        # in fire.py's `_extract_diagnostic_format` stored `--dump-full` as an
        # int, and `'--dump-full' in sys.argv` then skipped it). The boxed
        # read keeps the kind; the assignment keeps the box too (see
        # `_untyped_elem_box` in emit_stmts `_gen_stmt_AssignStmt`).
        t = gen._rt_call('int64_t', 'mojo_list_get_untyped', [f"{ov}", idx64])
        # The same element with a None kept as its box, for an equality against
        # a box (emit_exprs' box-eq arm): the unwrapped word cannot say None.
        _keep = gen._rt_call('int64_t', 'mojo_list_get_untyped_keep_none', [f"{ov}", idx64])
        if getattr(gen, '_untyped_keep_none', None) is None:
            gen._untyped_keep_none = {}
        gen._untyped_keep_none[_as_str(t)] = _keep
        gen._word_mark_boxed(t)
        gen._word_mark_maybe_none(t)
        gen._word_mark_dyn(t)
        return 'int64_t', t
    t = gen._rt_call('int64_t', 'mojo_list_get_int_checked', [f"{ov}", idx64])
    # Return the actual pointer type for pointer elements (MojoDict*,
    # MojoList*, MojoSet*) so downstream consumers (subscript, method
    # dispatch) see the real type instead of raw int64_t.  Without this,
    # x = lst[0]; x["key"] on a list-of-dicts field fails because
    # var_types[x] is int64_t and x["key"] dispatches on int64_t instead
    # of MojoDict* — see BUG-2026-044.
    if elem and gimple_ctypes.TypeLattice.ends_in_star(elem):
        gen._actual_types[t] = elem
        cast_t = gen._cast(elem, t)
        gen._actual_types[cast_t] = elem
        # Propagate nested element types for MojoList* (list-of-lists)
        if gimple_ctypes.TypeLattice.is_list(elem):
            # A list of HETEROGENEOUS tuples (`[(body, 0)]`): the container
            # carries each inner slot's own type, so the element read
            # inherits them and `body, idx = stack[-1]` reads `idx` as an
            # int, not as the joined list element type.
            if ov in gen._tuple_slot_types:
                gen._tuple_slot_types[cast_t] = gen._tuple_slot_types[ov]
                gen._tuple_slot_types[t] = gen._tuple_slot_types[ov]
            if ov in gen._nested_elem_types:
                _elem_put(gen, cast_t, gen._nested_elem_types[ov])
                _elem_put(gen, t, gen._nested_elem_types[ov])
            else:
                _elem_put(gen, t, gen._elem_types.get(ov, 'int64_t'))
                if (gimple_ctypes.TypeLattice.is_word(gimple_ctypes._elem_stored(gen, t))
                        and ov in gen._elem_types):
                    _elem_put(gen, cast_t, gen._elem_types[ov])
        # For MojoDict* elements, propagate dict value type from the
        # container (list variable) so subsequent ["key"] subscript
        # dispatches to mojo_dict_get_str instead of mojo_dict_get_int.
        if gimple_ctypes.TypeLattice.is_dict(elem) and ov in gen._dict_val_types:
            gen._dict_val_types[cast_t] = gen._dict_val_types[ov]
        return elem, cast_t
    _mark_unknown_list_elem(gen, ov, t)
    return 'int64_t', t


def _ls_dict_subclass(gen, _dsub_r, idx_type, iv, ot, ov) -> tuple[str, str]:
    """`x[k]` where `x` is a dict subclass instance: a present key reads the boxed slot, and an absent key calls the subclass's own `__missing__`.

    One arm of `_lower_subscript`, which tests the condition and calls this."""
    dp = gen._new_val('MojoDict *', f"{ov}->_data")
    kt, kv = gen._char_to_cstr(idx_type, iv)
    if gen._struct_defines_method(_dsub_r, '__missing__'):
        has = gen._call_expr('int', 'mojo_dict_contains',
                             [('MojoDict *', dp), (kt, kv)])
        res = gen._new_temp('int64_t')
        bb_hit = gen._new_bb()
        bb_miss = gen._new_bb()
        bb_done = gen._new_bb()
        gen._cond_goto(f"{has} != 0", bb_hit, bb_miss)
        gen._emit_label(bb_hit)
        hv = gen._call_expr('int64_t', 'mojo_dict_slot_boxed',
                            [('MojoDict *', dp), (kt, kv)])
        gen._copy(res, hv)
        gen._goto(bb_done)
        gen._emit_label(bb_miss)
        miss_mangled = gen._struct_method_csym(_dsub_r, '__missing__', '')
        mv = gen._call_expr('int64_t', miss_mangled, [(ot, ov), (kt, kv)])
        gen._copy(res, mv)
        gen._goto(bb_done)
        gen._emit_label(bb_done)
        # The __missing__ result is a computed word, not a dict slot. Recording
        # a slot read here makes escaping consumers (print, return, ...) re-read
        # the absent key as 0 instead of using the __missing__ value. The hit
        # value is already boxed by mojo_dict_slot_boxed.
        if dp not in gen._dict_val_types:
            gen._word_mark_dyn(res)
        return 'int64_t', res
    t = gen._call_expr('int64_t', 'mojo_dict_subscript_boxed',
                       [('MojoDict *', dp), (kt, kv)])
    _record_dict_read_src(gen, t, dp, kv, kt)
    _mark_unknown_dict_value(gen, dp, t, kv, 'str')
    return 'int64_t', t


def _lower_subscript(gen, node: gimple_ctypes.SubscriptExpr) -> tuple[str, str]:
    # Keyword-parametrized slice, e.g. `x[byte=:-1]` (slice by byte offset).
    # The parser stashes the real SliceExpr in node.attrs (obj=None, since
    # the object wasn't known yet at that point) and leaves node.index as a
    # dummy IntLiteral(0) placeholder — attach the real object and lower it
    # as an actual slice instead of falling through to the scalar-index path.
    if node.attrs:
        for _attr_name, _attr_val in node.attrs:
            if _attr_name == 'byte' and isinstance(_attr_val, gimple_ctypes.SliceExpr):
                _attr_val.obj = node.obj
                _walk_ast_invalidate(_attr_val)
                return gen._lower_slice(_attr_val)

    # `x[slice(a, b, c)]` — the parser cannot fold this into a SliceExpr
    # (the bounds are runtime values), so the index arrives as a call to the
    # `slice` builtin. Without this arm it fell through to the scalar-index
    # path, which cast the slice object to an integer and read ONE element:
    # comptime.py's `_eval_subscript` does `base[slice(start, stop, step)]` on
    # a comptime-known str/list, and the self-hosted compiler then emitted
    # `mojo_char_at_str_cp (base, (int64_t)slice (...))` — a character read
    # where a slice was meant. `slice` itself was also an undefined symbol at
    # link time (declared in module_gen's `_util_pairs`, never defined), so
    # `make bootstrap` could not link stage2/mojo at all.
    if (isinstance(node.index, gimple_ctypes.CallExpr)
            and isinstance(node.index.func, gimple_ctypes.IdentExpr)
            and _as_str(node.index.func.name) == 'slice'
            and not gen._locally_binds_name('slice')
            and not node.index.kwargs
            and 1 <= len(node.index.args or []) <= 3):
        def _sl_arg(_i):
            # `slice(None, stop)` is the ordinary "from the start" spelling,
            # so a NoneLiteral bound means the same as an omitted bound.
            if _i >= len(node.index.args):
                return None
            _a = node.index.args[_i]
            return None if isinstance(_a, gimple_ctypes.NoneLiteral) else _a
        _sl = gimple_ctypes.SliceExpr(
            obj=node.obj,
            start=_sl_arg(0), stop=_sl_arg(1), step=_sl_arg(2),
            line=getattr(node, 'line', 0), col=getattr(node, 'col', 0))
        _walk_ast_invalidate(_sl)
        return gen._lower_slice(_sl)

    # Regular slice subscript: node.index is a bare SliceExpr (obj=None)
    # whose object is really the SubscriptExpr's own obj — forward it so
    # _lower_slice can determine the container type and call the correct
    # runtime function (mojo_list_slice, mojo_str_slice, etc.) instead of
    # falling through to the generic pointer-arithmetic path below which
    # would return the raw address of the first element as int64_t.
    if isinstance(node.index, gimple_ctypes.SliceExpr):
        node.index.obj = node.obj
        _walk_ast_invalidate(node.index)
        return gen._lower_slice(node.index)

    # Fixed-size-array struct field: `obj.field[idx]` (and, chained,
    # `obj.field[idx].member`). See _array_field_elem_ptr's own
    # docstring for why this must run BEFORE the generic
    # `self.lower_expr(node.obj)` just below.
    if isinstance(node.obj, gimple_ctypes.MemberExpr):
        _arr = gen._array_field_elem_ptr(node.obj)
        if _arr is not None:
            _ot, _ov = _arr
            _elem_ct = _ot[:-2]  # strip trailing ' *'
            _idx_type, _iv = gen.lower_expr(node.index)
            _idx64 = gen._new_val('int64_t', f"(int64_t) {_iv}")
            gen._ptr_helpers_needed.add(_elem_ct)
            _addr = gen._rt_call(_ot, f"_mojo_at_{gimple_ctypes._c_id(_elem_ct)}", [f"{_ov}", _idx64])
            if _elem_ct in gen.struct_field_types:
                # Struct-valued element: return a POINTER to it (this
                # codegen's universal struct-field convention — same
                # shape the working List[Struct]-element path returns),
                # so a chained `.member` read/write off this subscript
                # routes through the ordinary `ptr->member` path.
                return _ot, _addr
            _t = gen._new_val(_elem_ct, f"*{_addr}")
            return _elem_ct, _t

    # PART 6 (2026-10-23, family S): `s.as_bytes()[i]` — a subscript on the
    # RESULT of as_bytes() (the pinned test/collections/string/
    # test_iterators shape: `assert_equal(next(bytes), s.as_bytes()[0])`).
    # In this codegen the char* subscript answers a 1-CHAR STRING pointer
    # (`mojo_char_at_str` — the measured Python-str rule the green files
    # rely on), which compared wrong against the byte word `next(bytes)`
    # answers (measured: `words 97 / <pointer>`). Real Mojo's
    # `as_bytes()[i]` is a BYTES subscript (unsigned byte 0-255), so the
    # measured shape gets the MojoBytes subscript arm's own runtime pair —
    # `mojo_bytes_from_cstr` (the NUL-terminated copy) +
    # `mojo_bytes_get_checked` — applied to the receiver directly. Gated to
    # the exact shape: a zero-arg `as_bytes()` call on a provably char*
    # receiver; anything else (a local `b = s.as_bytes(); b[0]`, a non-
    # char* receiver, a slice index) keeps the pre-branch path exactly.
    if (isinstance(node.obj, gimple_ctypes.CallExpr)
            and isinstance(node.obj.func, gimple_ctypes.MemberExpr)
            and node.obj.func.member == 'as_bytes'
            and not node.obj.args and not node.obj.kwargs):
        _recv_t, _recv_v = gen.lower_expr(node.obj.func.obj)
        if gimple_ctypes.TypeLattice.is_cstr(_recv_t):
            _b = gen._rt_call('MojoBytes *', 'mojo_bytes_from_cstr', [_recv_v])
            _it, _iv = gen.lower_expr(node.index)
            _idx64 = gen._new_val('int64_t', f"(int64_t) {_iv}")
            t = gen._rt_call('int64_t', 'mojo_bytes_get_checked', [_b, _idx64])
            return 'int64_t', t

    ot, ov = gen.lower_expr(node.obj)
    _refuse_namedtuple_tuple_use(gen, ot, 'indexing')

    # A POINTER element designator: `p[unsafe_offset=n]` and the dereference
    # `p[]`. `unsafe_offset=` is an ELEMENT index (its own bracket keyword,
    # not the `byte=` slice keyword), and `p[]` is element 0. The receiver
    # may already be one ERASED `int64_t` word, so the element size comes
    # from the PROVEN Mojo pointer type. Without this the word took the
    # scalar-word arm below (`_ls_scalar_word`), i.e. the pointer was read as
    # a `MojoList *`: `array[unsafe_offset=j]` became
    # `mojo_list_get_int((MojoList *)array, j)` (measured in
    # std.builtin.sort's `_insertion_sort`).
    if (isinstance(node.obj, (gimple_ctypes.IdentExpr, gimple_ctypes.MemberExpr,
                              gimple_ctypes.CallExpr))
            and (getattr(node, 'attrs', None)
                 or (isinstance(node.index, gimple_ctypes.IntLiteral)
                     and getattr(node.index, 'raw', None) == ''))):
        _pe = gmp._pointer_element_address(gen, node, ot, ov)
        if _pe is not None:
            _pe_t, _pe_a, _pe_elem = _pe
            # A STRUCT element is carried as its ADDRESS in this codegen; a
            # by-value load would be cast back to a pointer at the method
            # call and gcc rejects that ("cannot convert to a pointer
            # type", measured on std/random's
            # `_get_global_random_state()[].seed(...)`).
            if gmp._elem_is_struct_ctype(_pe_elem):
                return _pe_t, _pe_a
            return _pe_elem, gen._new_val(_pe_elem, f'*{_pe_a}')

    # `self.prop[key]` where `prop` is a 0-arg property/method accessed
    # without call syntax lowers `self.prop` alone to a deferred,
    # uncalled `MojoBoundMethod *` value (see _lower_bound_method_
    # value) — correct when the consuming context is itself a call
    # (`self.prop()`), but a subscript is NOT a call: real Python
    # auto-invokes `prop` (the property getter / bound method) first,
    # THEN subscripts its actual return value. Left unhandled, the
    # generic "opaque/unknown pointer type" fallback further below
    # tried to treat the MojoBoundMethod* itself as an array base
    # pointer (a `_mojo_at_MojoBoundMethod` GIMPLE pointer-arithmetic
    # helper on a struct with no such element shape — "cannot convert
    # to a pointer type" / "non-trivial conversion") and, worse,
    # reinterpreted the subscript's STRING key as a raw integer byte
    # offset. Confirmed via Lib/importlib/metadata/__init__.py's
    # `Distribution.name`/`.version` properties, both `return self.
    # metadata['Name']`/`self.metadata['Version']` where `metadata` is
    # an inherited `@property` defined on the base class — the
    # subscript's own object expression is a bare, uncalled bound
    # method the same way any deferred `f = self.method` reference is.
    if gimple_ctypes.TypeLattice.is_bound_method(ot):
        ot, ov = gmp._auto_invoke_bound_method_value(gen, ov)

    idx_type, iv  = gen.lower_expr(node.index)

    # A USER-STRUCT instance whose class defines `__getitem__`: `obj[key]`
    # is real Python protocol dispatch to that method — NOT a container
    # read (see _lower_struct_subscript_dunder). Must sit after the
    # MojoList/MojoDict branches' guard conditions can't fire for user
    # structs anyway, but before the struct-pointer fallbacks below.
    _getitem_r = gmp._lower_struct_subscript_dunder(gen, ot, ov, '__getitem__',
                                                    [(idx_type, iv)])
    if _getitem_r is not None:
        return _getitem_r

    # Constant-integer subscript on a synthesized `Tuple[...]` value —
    # part 4: the chain/zip out-parameter wrapper's `_iterators` /
    # `_values` tuple-of-inners fields, and the VALUE TUPLE zip's
    # `__next__` hands back (`elem[0]` / `elem[1]` in the tests). The C
    # representation is a by-value struct with one field per element
    # (`_tuple_cname` / `_ensure_tuple_struct`), so this is a MEMBER
    # ACCESS with the element ctype straight off the registered field
    # table. A non-constant or out-of-range index falls through to the
    # old path (honest refusal / array-arithmetic, as before).
    if (isinstance(ot, str) and ot.startswith('MojoTuple_')
            and isinstance(node.index, gimple_ctypes.IntLiteral)):
        _tf = gen.struct_field_types.get(ot, {})
        _ef = f'_{int(node.index.value)}'
        if _ef in _tf:
            # Materialize the member read into a gimple REGISTER: a
            # member expression is a valid assignment RHS but NOT a
            # call argument, a call receiver, or a unary operand (gcc
            # -fgimple: `invalid argument to gimple call` on
            # `_ListIterOwned_..._bounds (_t7._0)` — measured part 4,
            # the wrapper `bounds()` methods'
            # `self._iterators[i].bounds()` receiver).
            return _tf[_ef], gen._new_val(_tf[_ef], f'{ov}.{_ef}')

    # `d[k]` on a builtin-`dict` subclass with no `__getitem__` override:
    # read from the backing MojoDict. On a miss, if the class defines
    # `__missing__`, `d[k]` is `type(d).__missing__(d, k)` (Counter uses
    # this to yield 0). See bug:COMPILE_FAIL_collections___init__.
    _dsub_r = gen._dict_subclass_of(ot)
    if _dsub_r:
        return _ls_dict_subclass(gen, _dsub_r, idx_type, iv, ot, ov)

    # `x[i]` on a builtin-`bytes` subclass with no `__getitem__` override:
    # a single-byte read (int) against the backing MojoBytes. See
    # COMPILE_FAIL_zipfile___init__.
    _bsub_r = gen._bytes_subclass_of(ot)
    if _bsub_r and not gen._struct_defines_method(_bsub_r, '__getitem__'):
        bp = gen._new_val('MojoBytes *', f"{ov}->_data")
        idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
        return 'int64_t', gen._rt_call('int64_t', 'mojo_bytes_get_checked', [bp, idx64])

    if gimple_ctypes.TypeLattice.is_list(ot):
        return _ls_list(gen, node, iv, ov)

    if gimple_ctypes.TypeLattice.is_str(ot):
        idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
        t = gen._rt_call('char *', 'mojo_char_at_str_cp', [f"mojo_str_data({ov})", idx64])
        return 'char *', t

    if gimple_ctypes.TypeLattice.is_bytes(ot):
        # b[i] -> int 0-255 (never a 1-char str; bytes is not conflated
        # with str). Negative index handled in mojo_bytes_get. An
        # out-of-range index RAISES (the _checked helper): it used to answer
        # 0, which is not a neutral value here — 0 is a real byte, so
        # `if b[i] == 0:` on a short buffer silently took the true branch.
        idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
        t = gen._rt_call('int64_t', 'mojo_bytes_get_checked', [f"{ov}", idx64])
        return 'int64_t', t

    if gimple_ctypes.TypeLattice.is_memoryview(ot):
        # mv[i] -> int (1-D byte view). Negative index handled in the helper.
        idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
        t = gen._rt_call('int64_t', 'mojo_memoryview_get', [f"{ov}", idx64])
        return 'int64_t', t

    if gimple_ctypes.TypeLattice.is_dict(ot) and gen._is_none_literal(node.index):
        # `d[None]`: the None-key entry (keykind 3), not the integer-0 one.
        val_ctype = gen._dict_val_of(ov)
        _mixed = gen._dict_val_mixed(ov)
        if gimple_ctypes.TypeLattice.is_double(val_ctype) and not _mixed:
            return 'double', gen._call_expr('double', 'mojo_dict_subscript_none_double', [('MojoDict *', ov)])
        if gimple_ctypes.TypeLattice.is_cstr(val_ctype) and not _mixed:
            return 'char *', gen._call_expr('char *', 'mojo_dict_subscript_none_str', [('MojoDict *', ov)])
        t = gen._call_expr('int64_t', 'mojo_dict_subscript_none_boxed', [('MojoDict *', ov)])
        _mark_unknown_dict_value(gen, ov, t, None, 'none')
        return 'int64_t', t

    if gimple_ctypes.TypeLattice.is_dict(ot):
        return _ls_dict(gen, idx_type, iv, ov)

    # Opaque Python object (typed as int) — treat as MojoList via cast
    # `_Bool` is included here too: a SIMD comparison result (`simd_val.lt(...)`)
    # collapses to a scalar _Bool (SIMD itself has no width tracking — every
    # SIMD[dtype, N] value is scalar-erased regardless of N; subscripting the
    # vector directly, e.g. `simd_val[0]`, already goes through this exact
    # same MojoList-cast fakery below and "compiles" the same way). Without
    # this, `_Bool` falls to the final generic-pointer-deref fallback further
    # down, which assumes its receiver is a real pointer and errors trying to
    # dereference a bare _Bool.
    if gimple_ctypes.TypeLattice.is_int_word_or_bool(ot):
        # A WORD that is really a returned TUPLE: `r = f()` where `f`'s body
        # returns `a, b` of mixed C types leaves `r` typed as a word (the
        # callee's C return type is `MojoList *`, but the caller's static
        # type for the handle is the erased one). `_tuple_slot_types` records
        # the per-slot C types, and only `_ls_list` consults them -- the
        # scalar-word arm reads the slot through `mojo_list_get_boxed`, so a
        # `char *` slot came back as its raw pointer and `r[0] + r[1]`
        # printed `8744529064` instead of `ab`. Coerce to the container and
        # hand it to the list arm with the slot record carried across.
        _tsv = gen._tuple_slot_types.get(_as_str(ov))
        if _tsv:
            _lp = gen._coerce_to_type(ot, 'MojoList *', gen._ensure_local(ot, ov))
            gen._tuple_slot_types.setdefault(_as_str(_lp), _tsv)
            return _ls_list(gen, node, iv, _lp)
        return _ls_scalar_word(gen, idx_type, iv, ot, ov, node.obj)

    # Struct pointer subscript: Span[i] → Span->_data[i] etc. Guarded to
    # EXACTLY one level of pointer (`ot[:-2]` itself must not also end in
    # ' *'): `_struct_name_of` strips every ' *' occurrence, not just
    # one, so without this guard a genuine DOUBLE pointer (`amd_signal_t
    # * *` — e.g. `UnsafePointer(to=x).bitcast[UnsafePointer[T]]()[]`'s
    # own intermediate subscript, once `.bitcast[...]()` correctly
    # returns a real two-level pointer type — see the `bitcast`/
    # `unsafe_ptr_cast` handling in `_lower_call`) would ALSO match "bare
    # struct name amd_signal_t", treating a pointer-to-pointer as
    # Span-style struct sugar and mis-subscripting it (confirmed via
    # std/sys/_amdgpu.mojo's `hsa_signal_add`). A real double pointer
    # needs plain pointer-arithmetic dereference instead — falls through
    # to the generic "p[i] via _mojo_at_ helper" case below, which
    # already handles it correctly (strips exactly one level via
    # `_elem_type`).
    if (gimple_ctypes.TypeLattice.ends_in_star(ot) and not gimple_ctypes.TypeLattice.ends_in_star(ot[:-2])
            and gimple_exprtypes._struct_name_of(ot) in gen.struct_field_types):
        return _ls_pointer_arith(gen, iv, ot, ov)

    # Scalar-erased SIMD/Scalar lane READ. `mlir.py` states the model: every
    # `SIMD[dtype, N]` value is scalar-erased — width 1 IS the scalar, and the
    # C backend does not store wider lanes — so a lane of an erased value is
    # the value itself. A scalar C type has no other legal Mojo subscript, so
    # this cannot shadow a real container. Without it, `v[i]` fell through to
    # the pointer helper below and emitted `_mojo_at_int64_t (double_value, i)`
    # (invalid C: expected `int64_t *`, have `double`) — the regression that
    # made test_simd/test_math fail to compile once a float SIMD constructor
    # started producing its scalar C type (2026-11-12). The same failure came
    # back for integer dtypes once `_dtype_token_ctype` answered them
    # (`_swisstable`'s `ctrl[i]` over `SIMD[.uint8, GROUP_WIDTH]`), which is
    # why this reads the dtype table's C types rather than a float tuple.
    # `int64_t` and `_Bool` are already handled just above (their own
    # word/boxed-list arms), so they are not re-routed here.
    if (ot in gimple_ctypes._DTYPE_SCALAR_CTYPES
            and not (gimple_ctypes.TypeLattice.is_word(ot) or gimple_ctypes.TypeLattice.is_bool(ot))):
        return ot, ov
    # p[i] via _mojo_at_ helper (ptr arithmetic not allowed in __GIMPLE)
    et = gimple_ctypes._elem_type(ot)
    cn = gimple_ctypes._c_id(et)
    idx64 = gen._new_val('int64_t', f"(int64_t) {iv}")
    # A `char *` is this codegen's plain `str`, so `_elem_type` says `char`
    # and the generic branch below would hand back the character CODE — as a
    # pointer INTO the string, which is not even NUL-terminated. But `s[i]` on
    # a Python str is a 1-char STRING, the same rule as _gen_for_cstr /
    # _compr_cstr_loop / the boxed-string subscript branch above, all of which
    # return `char *`. Without it every string index disagreed with every
    # string iteration: `s[0]` was 97 while `for c in s` bound 'a'.
    #
    # FIRST, before the `_mojo_at_char` helper is asked for and its result
    # bound to a temp: that temp is dead on this path, and a dead assignment
    # in the generated C is a reader's false lead about what the subscript
    # costs (it is how the leak below survived a reading of the C).
    if gimple_ctypes.TypeLattice.is_char(et):
        # Codepoint-aware indexing
        return 'char *', gen._rt_call('char *', 'mojo_char_at_str_cp', [f"{ov}", idx64])
    gen._ptr_helpers_needed.add(et)
    addr = gen._rt_call(ot, f"_mojo_at_{cn}", [f"{ov}", idx64])
    # Can't dereference void* (no element type); return the pointer itself
    if gimple_ctypes.TypeLattice.is_void(et):
        return ot, addr
    # Struct types: return int64_t (opaque handle) — can't cast struct→int64_t in GIMPLE
    if et in gen.struct_field_types:
        t = gen._cast('int64_t', addr)
        return 'int64_t', t
    t = gen._new_val(et, f"*{addr}")
    return et, t


def _emit_slice_step_zero_check(gen, step_v: str) -> str:
    """Emit `if (step == 0) raise ValueError(...)` for a slice's step, and
    return the typed int64 temp that holds the step.

    `x[a:b:0]` is a ValueError in CPython -- a zero step is a contradiction,
    not an empty range. Every slice helper treats step 0 as "step 1", so the
    check has to live at the lowered call site, where a spelled step is
    still visible.

    Raw-GIMPLE hygiene: the comparison goes into a `_Bool` temp whose
    operands are same-TYPE plain vars. A parenthesized comparison as the
    whole RHS (`_t = (1 == _s)`) and a literal operand of the wrong width
    are both rejected by gcc's strict grammar in a `__GIMPLE` function, and
    the slice bodies that carry this check are `__GIMPLE` once their
    enclosing method returns a pointer. Both the bytes and the list slice
    use this one emitter.
    """
    _stepv = gen._new_val('int64_t', step_v)
    _z0 = gen._new_val('int64_t', '0')
    _stepzero = gen._cmp(_stepv, '==', _z0)
    _lb = gen._new_bb(); _lo = gen._new_bb()
    gen._cond_goto(_stepzero, _lb, _lo)
    gen._emit_label(_lb)
    gen._emit_call('void', '', 'mojo_raise_value_error',
                   [('char *', gen._intern_string('slice step cannot be zero'))])
    gen._goto(_lo)
    gen._emit_label(_lo)
    return _stepv


def _lower_slice_bounds(gen, node: gimple_ctypes.SliceExpr) -> tuple[str, str]:
    """Compute (start_v, stop_v) C expressions for a SliceExpr's bounds
    — shared by _lower_slice (read a sub-range) and the DelStmt lowering
    for `del container[a:b]` (remove a sub-range in place), since both
    need the identical bound normalization."""
    if node.start is not None:
        _st, sv = gen.lower_expr(node.start)
        # Use the REAL type lower_expr just gave `sv`, not _quick_type's
        # static estimate — _quick_type(IntLiteral) always guesses
        # 'int64_t', but _lower_UnaryOp('-', IntLiteral) actually emits a
        # plain C `int`-typed temp for a negated literal (its "pointer
        # negate" special-case only widens to int64_t for pointer
        # operands). _to_int64 trusted the estimate and skipped the
        # int->int64_t cast, so `groups[:-1]` on a struct method (any
        # context where `_ensure_local` couldn't already coerce it)
        # passed a bare 32-bit -1 where mojo_list_slice's `int64_t stop`
        # expects one — GIMPLE calls don't do C's usual argument
        # promotion, so the raw bits got zero-extended into
        # 4294967295 instead of sign-extended into -1, `stop < 0` came
        # back false, and the slice silently returned the WHOLE list
        # instead of dropping the last element. Found via a from-scratch
        # minimal repro (struct method + `lst[:-1]` comprehension) while
        # chasing `make bootstrap`'s verify byte-identity failures.
        start_v = gen._to_int64(_st, sv)
    else:
        start_v = '0'
    if node.stop is not None:
        _et, ev = gen.lower_expr(node.stop)
        stop_v = gen._to_int64(_et, ev)
    else:
        # Sentinel for "to end" — must NOT be a plain -1, which a real
        # `x[:-1]` (drop the last char/element) also produces; see
        # MOJO_SLICE_STOP_OMITTED's doc comment in fire_runtime.h.
        stop_v = 'MOJO_SLICE_STOP_OMITTED'
    return start_v, stop_v


def _slice_slot_kinds(gen, ov: str, node, t: str) -> None:
    """Record the per-slot kinds of `t`, a slice of the mixed list `ov`.

    Slot k of the slice is slot start + k*step of `ov`, so its kinds are `ov`'s
    kinds PICKED at those slots -- not `ov`'s whole kinds list. Copying the whole
    list made `c = a[1:]` on `a = [1, 2.5]` read slot 0 as an int (the first
    kind), so the float's bits printed as an integer. With constant bounds the
    pick is Python's own slice of the static list. With a bound known only at
    run time the static kinds cannot say, so the result is runtime-kinded: the
    list's own kinds row (kept by the runtime's slice) answers the reads.
    """
    src = gen._struct_slot_kinds.get(ov)
    if src is None:
        gen._struct_slot_kinds.pop(t, None)
        return
    if isinstance(src, ginf._RuntimeKinded):
        gen._struct_slot_kinds[t] = src
        return
    bounds = []
    for part in (node.start, node.stop, getattr(node, 'step', None)):
        if part is None:
            bounds.append(None)
        elif isinstance(part, gimple_ctypes.IntLiteral):
            bounds.append(part.value)
        else:
            gen._struct_slot_kinds[t] = ginf._RuntimeKinded(['int', 'str'])
            return
    if bounds[2] == 0:
        # A zero step is a run-time error; the runtime reports it.
        gen._struct_slot_kinds[t] = ginf._RuntimeKinded(['int', 'str'])
        return
    gen._struct_slot_kinds[t] = list(src)[slice(*bounds)]


def _lower_slice(gen, node: gimple_ctypes.SliceExpr) -> tuple[str, str]:
    ot, ov = gen.lower_expr(node.obj)
    # A BOXED receiver carries its real kind in `_actual_types`, and every
    # other container dispatch in this codegen resolves it through
    # `_get_actual_type` before choosing a helper (`_lower_Subscript`'s
    # `ot = gen._get_actual_type(ot, ov)` plus its cast, `_gen_print`, the
    # `in` test). Slicing was the one that did not, so it fell through
    # every branch below to the generic pointer-arithmetic fallback and did
    # INTEGER addition on the box: a module-level `L = [10, 20, 30, 40]`
    # reads back as an `int64_t` field, so `L[1:]` emitted `t + 1` and
    # printed `33067958273` where CPython prints `[20, 30, 40]`. The
    # subscript form `L[2]` was already right, which is what made this a
    # silent wrong answer rather than a visible failure.
    #
    # The cast is not optional once the type resolves: every branch below
    # spells `ov` as a real pointer, so resolving the type without also
    # re-typing the value turns `mojo_cstr_slice`'s `char *` argument into a
    # bare `int64_t` (std/sys/info.mojo's `osver[byte = : osver.find(".")]`
    # — `-Wint-conversion`). Same two-step int64_t-then-pointer dance, for
    # the same GIMPLE reason, as `_lower_MemberExpr` just above.
    _ot_orig = ot
    ot = gen._get_actual_type(ot, ov)
    if ot != _ot_orig and gimple_ctypes.TypeLattice.ends_in_star(ot) and gimple_ctypes.TypeLattice.is_word(_ot_orig):
        _ov_local = gen._ensure_local('int64_t', ov)
        _ip_cast = gen._new_temp('int64_t')
        _np_cast = gen._new_temp(ot)
        gen._cast_into(_ip_cast, 'int64_t', _ov_local)
        gen._cast_into(_np_cast, ot, _ip_cast)
        # The re-typed value is the same list: it keeps the element kinds the
        # original carried (a module global's, see _note_global_slot_kinds).
        if gen._word_has_slot_kinds(_as_str(ov)):
            gen._word_mark_slot_kinds(_np_cast)
        if _as_str(ov) in gen._struct_slot_kinds:
            gen._struct_slot_kinds[_np_cast] = gen._struct_slot_kinds[_as_str(ov)]
        ov = _np_cast
    start_v, stop_v = gen._lower_slice_bounds(node)

    # `x[a:b]` on a builtin-`bytes` subclass instance -> a plain bytes
    # slice of its payload (CPython returns `bytes`, not the subclass).
    # See COMPILE_FAIL_zipfile___init__.
    if gen._bytes_subclass_of(ot) and not gen._struct_defines_method(
            gen._bytes_subclass_of(ot), '__getitem__'):
        ov = gen._new_val('MojoBytes *', f"{ov}->_data")
        ot = 'MojoBytes *'

    if gimple_ctypes.TypeLattice.is_str(ot):
        t = gen._rt_call('MojoStr *', 'mojo_str_slice', [f"{ov}", f"{start_v}", f"{stop_v}"])
        return 'MojoStr *', t

    if gimple_ctypes.TypeLattice.is_bytes(ot):
        if getattr(node, 'step', None) is not None:
            _kt, kv = gen.lower_expr(node.step)
            step_v = gen._to_int64(_kt, kv)
        else:
            step_v = '1'
        # `x[a:b:0]` is a ValueError in CPython — a zero step is a
        # contradiction, not an empty range. Every slice helper here treats
        # step 0 as "step 1" (the `if (step == 0) step = 1;` in
        # mojo_bytes_slice and mojo_list_slice), so the compiled path
        # answered the WHOLE sequence: `b'abc'[1:2:0]` was `b'abc'` and
        # `[1,2,3][0:3:0]` was `[1, 2, 3]`, where CPython raises for both.
        # The check lives HERE rather than in each runtime slice helper
        # because only a lowered call site knows a step was spelled at all:
        # an omitted step passes the literal 1, and the runtime's own
        # defensive default stays for the paths that pass 0 deliberately.
        _emit_slice_step_zero_check(gen, step_v)
        # Omitted start: pass the OMITTED sentinel (not 0) so mojo_bytes_slice
        # can pick the right endpoint for a negative step (`b[::-1]`).
        bstart_v = 'MOJO_SLICE_STOP_OMITTED' if node.start is None else start_v
        t = gen._rt_call('MojoBytes *', 'mojo_bytes_slice', [f"{ov}", f"{bstart_v}", f"{stop_v}", step_v])
        return 'MojoBytes *', t

    if gimple_ctypes.TypeLattice.is_memoryview(ot):
        # mv[a:b] -> a sub-view into the SAME buffer (no copy). Step not
        # supported for a non-contiguous view; sentinel start like bytes.
        bstart_v = 'MOJO_SLICE_STOP_OMITTED' if node.start is None else start_v
        t = gen._rt_call('MojoMemoryView *', 'mojo_memoryview_slice', [f"{ov}", f"{bstart_v}", f"{stop_v}", '1'])
        return 'MojoMemoryView *', t

    if gimple_ctypes.TypeLattice.is_list(ot):
        # A list slice has no step in the STEP-LESS runtime function
        # (mojo_list_slice takes only start/stop), but the SPELLING
        # `l[a:b:c]` must keep its step: CPython walks the strided range,
        # and dropping it silently answered the plain slice (measured
        # 2026-10-21 part 4, further, test_python_object's
        # test_advanced_slicing: `data[-1::-2]` is [9, 7, 5, 3, 1], the
        # dropped-step path answered [9]). With a spelled step the call
        # goes to mojo_list_slice_step instead — same index math as
        # `lst[a:b:c] = ...` (mojo_list_assign_step's helpers). The
        # zero-step refusal below is unchanged: CPython raises ValueError,
        # and the bytes branch above carries the identical check. The
        # has_* flags tell the runtime which bounds were omitted —
        # _lower_slice_bounds's defaults (0 start / STOP_OMITTED stop) are
        # ignored when the flag is 0.
        if getattr(node, 'step', None) is not None:
            _kt, kv = gen.lower_expr(node.step)
            step_v = gen._to_int64(_kt, kv)
            _stepv = _emit_slice_step_zero_check(gen, step_v)
            _hs = '0' if node.start is None else '1'
            _he = '0' if node.stop is None else '1'
            # Materialize the bounds: a cast expression (what `_to_int64`
            # returns for a narrower word) is not a valid raw-GIMPLE call
            # argument.
            _ovv = gen._new_val('MojoList *', ov)
            _sv = gen._new_val('int64_t', start_v)
            _ev = (gen._new_val('int64_t', stop_v)
                   if node.stop is not None else '0')
            t = gen._rt_call('MojoList *', 'mojo_list_slice_step', [_ovv, f"{_hs}", _sv, f"{_he}", f"{_ev}", f"{_stepv}"])
        else:
            t = gen._rt_call('MojoList *', 'mojo_list_slice', [f"{ov}", f"{start_v}", f"{stop_v}"])
        if gen._word_has_slot_kinds(ov):
            gen._word_mark_slot_kinds(t)
            _slice_slot_kinds(gen, ov, node, t)
            gen._elem_types.pop(t, None)
            return 'MojoList *', t
        # propagate elem type
        if ov in gen._elem_types:
            _elem_put(gen, t, gen._elem_types[ov])
        return 'MojoList *', t

    if gimple_ctypes.TypeLattice.is_span(ot):
        # Span is the fat-pointer {_data, _len} struct (see _mojo_type's
        # Span/StringSlice branch) — slicing it means allocating a new Span
        # whose _data is advanced by `start` bytes and whose _len is
        # shortened accordingly, not raw pointer-to-the-struct arithmetic
        # (which is what the generic fallback below would do, corrupting it).
        gen._struct_allocs_needed.add('Span')
        t = gen._new_temp('Span *')
        gen._rt_into(t, '_alloc_Span', [])
        old_data = gen._new_val('char *', f"{ov}->_data")
        old_data_i = gen._cast('int64_t', old_data)
        start_i = gen._cast('int64_t', f"{start_v}")
        new_data_i = gen._binop('int64_t', f"{old_data_i}", '+', f"{start_i}")
        new_data = gen._cast('char *', new_data_i)
        build.assign(gen, f'{t}->_data', f'{new_data}')
        old_len = gen._new_val('int64_t', f"{ov}->_len")
        if node.stop is not None:
            # GIMPLE strict mode: a bare literal stop bound (e.g. `[:0]`)
            # comes back from _to_int64 uncast (its _ensure_local fast path
            # treats a bare digit as "already fine"), so re-cast defensively
            # here — mirroring start_i just above — or `stop_v - start_i`
            # mixes an untyped int literal with an int64_t and GIMPLE
            # rejects the binary expression outright.
            stop_i = gen._cast('int64_t', f"{stop_v}")
            new_len = gen._binop('int64_t', f"{stop_i}", '-', f"{start_i}")
        else:
            new_len = gen._binop('int64_t', old_len, '-', f"{start_i}")
        build.assign(gen, f'{t}->_len', f'{new_len}')
        return 'Span *', t

    if gimple_ctypes.TypeLattice.is_cstr(ot):
        # A spelled step (`s[::2]`, `s[::-1]`) keeps its step: the step-less
        # helper below answered the whole string for both.
        if getattr(node, 'step', None) is not None:
            _kt, kv = gen.lower_expr(node.step)
            _stepv = _emit_slice_step_zero_check(gen, gen._to_int64(_kt, kv))
            _hs = '0' if node.start is None else '1'
            _he = '0' if node.stop is None else '1'
            _sv = gen._new_val('int64_t', start_v)
            _ev = (gen._new_val('int64_t', stop_v)
                   if node.stop is not None else '0')
            t = gen._rt_call('char *', 'mojo_cstr_slice_step',
                             [f"{ov}", f"{_hs}", _sv, f"{_he}", f"{_ev}", f"{_stepv}"])
            return 'char *', t
        # Codepoint-aware slicing for char* strings
        t = gen._rt_call('char *', 'mojo_cstr_slice_cp', [f"{ov}", f"{start_v}", f"{stop_v}"])
        return 'char *', t

    if gimple_ctypes.TypeLattice.is_word(ot):
        # A word of unknown kind -- NOT a pointer to step through: see
        # mojo_word_slice. The result is another such word.
        # Spelled inline like the `mojo_cstr_slice` arm: `stop_v` may be the
        # MOJO_SLICE_STOP_OMITTED macro, which GIMPLE will not take as a cast
        # operand in a separate statement.
        _wl = gen._ensure_local('int64_t', ov)
        t = gen._rt_call('int64_t', 'mojo_word_slice', [_wl, f"{start_v}", f"{stop_v}"])
        gen._word_mark_dyn(t)
        return 'int64_t', t

    # Plain pointer: return pointer to start (no bounds check)
    # GIMPLE: no pointer+integer; cast pointer through int64_t; both operands
    # must be plain variables (no cast expressions in binary operands).
    t = gen._new_temp(ot)
    cast_t = gen._cast('int64_t', f"{ov}")
    # Cast start to int64_t in a separate statement (GIMPLE binary operands
    # must be variables, not cast expressions)
    if start_v.lstrip('-').isdigit():
        sv_cast = gen._cast('int64_t', f"{start_v}")
    else:
        # start_v is already a variable; ensure it's int64_t
        sv_cast = gen._cast('int64_t', f"{start_v}")
    add_t = gen._binop('int64_t', f"{cast_t}", '+', f"{sv_cast}")
    gen._cast_into(t, ot, add_t)
    return ot, t


def _lower_inlined_assembly_call(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Lower a call to std.sys.inlined_assembly to GCC inline assembly.

    The call structure:
      inlined_assembly[
          "asm string",      # asm template with $0, $1 for operands
          result_type,       # NoneType for void, or a type for output
          constraints="...", # LLVM-style constraint string (optional)
          has_side_effect=..., # boolean (optional)
      ](*args)

    The type parameters are in the SubscriptExpr's index (a TupleExpr).
    The runtime arguments are in node.args.
    """
    gimple_ctypes._debug_note(f'_lower_inlined_assembly_call: called at line {node.line}')
    func = node.func
    if not isinstance(func, gimple_ctypes.SubscriptExpr):
        gimple_ctypes._debug_note(f'_lower_inlined_assembly_call: not a SubscriptExpr')
        return None
    gimple_ctypes._debug_note(f'_lower_inlined_assembly_call: is SubscriptExpr')

    index = func.index
    if not isinstance(index, gimple_ctypes.TupleExpr):
        gimple_ctypes._debug_note(f'_lower_inlined_assembly_call: index not TupleExpr')
        return None

    elements = index.elements
    if len(elements) < 2:
        gimple_ctypes._debug_note(f'_lower_inlined_assembly_call: not enough elements: {len(elements)}')
        return None

    # Extract type parameters
    # elements[0] = asm template (StringLiteral)
    # elements[1] = result_type (IdentExpr or other type)
    # elements[2] = constraints (StringLiteral, optional)
    # elements[3] = has_side_effect (BoolLiteral, optional)

    asm_template = None
    result_type = 'void'
    constraints = ""
    has_side_effect = True

    # asm template (required)
    if isinstance(elements[0], gimple_ctypes.StringLiteral):
        asm_template = elements[0].value

    # result_type
    if len(elements) > 1:
        if isinstance(elements[1], gimple_ctypes.IdentExpr):
            result_type_name = elements[1].name
            if result_type_name == 'NoneType':
                result_type = 'void'
            else:
                result_type = gen._resolve_type(result_type_name)
        else:
            # Try to resolve the type
            result_type = gen._resolve_type(elements[1])

    # constraints (optional)
    if len(elements) > 2 and isinstance(elements[2], gimple_ctypes.StringLiteral):
        constraints = elements[2].value

    # has_side_effect (optional)
    if len(elements) > 3 and isinstance(elements[3], gimple_ctypes.BoolLiteral):
        has_side_effect = elements[3].value

    gimple_ctypes._debug_note(f'_lower_inlined_assembly_call: asm_template={asm_template}, constraints={constraints}, has_side_effect={has_side_effect}, result_type={result_type}')

    return ginf._emit_inline_asm(
        gen, asm_template, constraints, has_side_effect, result_type,
        lambda: [gen.lower_expr(arg)[1] for arg in node.args],
        '/* inlined_assembly: no asm template */')

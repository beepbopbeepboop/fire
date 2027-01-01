"""Shared middle-end extracted from gimple_gen_funcs.py.

These helpers perform AST analysis / name+type resolution with no
C/GIMPLE emission. The original module keeps the emission paths and
imports this module for the shared pieces.
"""
from __future__ import annotations

from __future__ import annotations
import os
import re
from fire_compiler import IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral, EllipsisLiteral, NoneLiteral, IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr, SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr, ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension, VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt, ReturnStmt, RaiseStmt, BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt, ImportStmt, FromImportStmt, IfStmt, WhileStmt, ForStmt, FunctionDef, TryStmt, WithStmt, ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt, GlobalStmt, NonlocalStmt, DelStmt, MatchStmt, StructDef, TraitDef, YieldExpr, YieldFromExpr, AwaitExpr, Parser, py_tokenize, _as_str, _as_dict, _as_list, _pair_key, _as_structdef_node, _as_funcdef_node, conv_is_read_only, conv_is_exclusive, conv_is_transfer
from fire_compiler import split_top_level_commas, _ann_absent, is_fstring_literal, _float_c_literal
import ast_rewriter
import regex_compile
import mlir
from mojo.middle.types import *  # noqa: F401,F403
from mojo.middle.types import _body_builds_struct_tuple  # noqa: F401
from mojo.middle.exprtypes import *  # noqa: F401,F403
from mojo.middle.solvers import *  # noqa: F401,F403
import mojo.middle.coro as _coro
import mojo.middle.cross_module as _cross_module
# NO module-level `import gimple_codegen` here, and that is the layering rule
# rather than an omission: the edge middle-tier -> `gimple_codegen` (which
# imports the whole `mojo/backend_gimple/*` tier at its own top level,
# gimple_codegen.py:738) -> that tier reading this module back at ITS top level
# (`mojo/backend_gimple/emit_funcs.py`) is an import CYCLE, and the failure it
# produces is an `ImportError` about a name in a half-built module, a long way
# from the edge that closed the loop. The two names this file wanted
# (`_SELFHOST_DIR`, `_selfhost_impl_py_files`) are read at their use site
# instead, inside `_selfhost_extracted_fn_index`, which is where both are used
# and which validates once per top-level compile rather than per call. The rule
# in full, and why a function-local `import X` survives where `from X import
# NAME` cannot, is in `mojo/middle/methods_shared.py`'s header comment.
import mojo.middle.types as gimple_ctypes
from mojo.middle.module_parse import parse_module_file, parse_module_source
from mojo.tsolve.summarize import ModuleFile
from mojo.tsolve.sty import _str_eq
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
# NOT `from mojo.middle.module_shared import module_qualifier` here:
# `module_shared` imports `_resolved_export_entry` from this module at its
# own top level, so that would be a cycle. It is imported at the one use
# site instead — see `_struct_method_qualifier._sanitize_qualifier`.

def _from_import_name_is_submodule(gen, module: str, name: str) -> bool:
    """True when `from module import name` binds a real SUBMODULE FILE
    (`module/name.py` or `module/name/__init__.py`), as opposed to an
    ordinary symbol (function/class/global) defined inside `module`'s
    own source — e.g. `from test.support import os_helper`, where
    `os_helper` names the file `test/support/os_helper.py`, not a name
    looked up inside `test/support/__init__.py` (see bugs/CODEGEN_
    generator_function_Lib_test_test_support.md's 2026-08-09 root-
    cause). A real top-level def/class/global-assignment for `name`
    inside `module`'s own parsed body always wins FIRST — mirrors
    CPython, where an attribute `__init__.py` actually sets on the
    package object (a function, class, or plain assignment) shadows
    the submodule-autoimport binding of the same name — so this only
    probes the filesystem once no such symbol is found. Uses
    `_parsed_import` (the same cached parse `_find_imported_struct`/
    `_find_generic_source` already use) and `_submodule_source_path`
    (the same search-path resolution `_compile_imported_module` uses)
    rather than inventing new resolution logic."""
    _path, _src, _stmts = gen._parsed_import(module)
    if _stmts:
        for s in _stmts:
            if isinstance(s, (gimple_ctypes.FunctionDef, gimple_ctypes.StructDef)) and s.name == name:
                return False
            if isinstance(s, gimple_ctypes.VarDecl) and s.name == name:
                return False
            if isinstance(s, gimple_ctypes.AssignStmt) and isinstance(s.target, gimple_ctypes.IdentExpr) \
                    and s.target.name == name:
                return False
            if isinstance(s, gimple_ctypes.MultiAssignStmt):
                for _t in s.targets:
                    if isinstance(_t, gimple_ctypes.IdentExpr) and _t.name == name:
                        return False
            # Real, common idiom: `module`'s own `__init__` RE-EXPORTS
            # `name` by importing it from one of ITS OWN submodules —
            # e.g. `std/memory/__init__.mojo` has `from .alloc import
            # alloc` (the free FUNCTION `alloc`, re-exported under the
            # same bare name as the submodule FILE `std/memory/
            # alloc.mojo` that defines it). Without this check, `from
            # std.memory import alloc` misclassified `alloc` as THE
            # SUBMODULE (the bare filesystem probe below finds `std/
            # memory/alloc.mojo` and, having no other evidence,
            # concludes "submodule") instead of the re-exported
            # function — confirmed via a real regression this exact
            # case caused (`dict.mojo`'s `_ensure_capacity` calling
            # `alloc(...)` as a bare function lost its extern
            # declaration entirely, "implicit declaration of function
            # 'alloc'"). Mirrors real Python: `__init__.py` executing
            # `from .alloc import alloc` REBINDS the package's `alloc`
            # attribute to the function, overwriting whatever the
            # submodule auto-import step bound it to first — an
            # explicit later rebinding always wins, exactly like the
            # def/class/assignment cases above.
            if (isinstance(s, gimple_ctypes.FromImportStmt) and not getattr(s, 'wildcard', False)):
                for _fip0 in (getattr(s, 'name_alias_strs', None) or []):
                    _rn = gimple_ctypes._fi_name(_fip0)
                    _ra = gimple_ctypes._fi_alias(_fip0)
                    if (_ra if _ra else _rn) == name:
                        return False
    return gen._submodule_source_path(
        gimple_ctypes._join_import_member(module, name)) is not None

def _resolve_reexported_closure_func(gen, module: str, name: str, _depth: int = 0):
    """Follow a closure module's own `from SIBLING import (...)` re-exports
    to the top-level FunctionDef that actually defines `name`. Returns
    (FunctionDef, defining_module_name) or (None, None). Bounded recursion;
    parses are `_parsed_import`-cached so this is cheap."""
    if _depth > 4:
        return None, None
    _stmts = None
    try:
        _pi = gen._parsed_import(module)
        # An if/else rather than `_pi[2] if _pi else None`: the ternary's
        # None arm makes the codegen treat the result as a MIXED word and
        # mark it a tagged box, and this function's `_stmts` is also bound to
        # a list below (`parse_module_source`), so the store refused the whole
        # module ("a name bound to a container ... and also to a tagged
        # generator word ... refused"). The two branch stores keep the
        # subscript's own word type (a list pointer slot) and the None as the
        # NULL of that slot -- the DECISION's refs-only rule -- and the
        # closure stops falling back to source for this module.
        if _pi:
            _stmts = _pi[2]
        else:
            _stmts = None
    except Exception:
        _stmts = None
    if not _stmts:
        # _parsed_import (imports.resolve_source) can't see a bare repo-local
        # `.py` sibling; resolve it the way _compile_imported_module does and
        # seed the shared cache so this parse is done at most once.
        try:
            _mp = None
            for _c in gen._module_candidate_paths(module):
                if os.path.exists(_c):
                    _mp = _c
                    break
            if _mp:
                with open(_mp) as _mf:
                    _msrc = _mf.read()
                _stmts = parse_module_source(_msrc, _mp)
                gen._imported_src_cache[module] = (_mp, _msrc, _stmts)
        except Exception:
            _stmts = None
    if not _stmts:
        return None, None
    for _s in _stmts:
        if isinstance(_s, FunctionDef) and _s.name == name:
            return _s, module
    for _s in _stmts:
        if not isinstance(_s, gimple_ctypes.FromImportStmt) or getattr(_s, 'wildcard', False):
            continue
        for _fp in (getattr(_s, 'name_alias_strs', None) or []):
            _rn = gimple_ctypes._fi_name(_fp); _ra = gimple_ctypes._fi_alias(_fp)
            if (_ra if _ra else _rn) == name:
                _fn, _home = _resolve_reexported_closure_func(
                    gen, _s.module, _rn, _depth + 1)
                if _fn is not None:
                    return _fn, _home
    return None, None

def _inferred_param_entry(gen, fn_key, pname) -> str:
    """`gen._inferred_param_types[fn_key][pname]` as a C type, or `''` when the
    entry is absent OR blank (empty or whitespace-only).

    The one absence rule every signature/prototype reader shares: a blank
    entry is not a type, so the caller falls through to the same default
    evidence a missing entry gets. Presence tests, not `.get(...)`, for the
    compiled compiler's sake (see `_ipt_get` in module_gen.py)."""
    _f: str = _as_str(fn_key)
    _p: str = _as_str(pname)
    if _f not in gen._inferred_param_types:
        return ''
    _tbl: dict = _as_dict(gen._inferred_param_types[_f])
    if _p not in _tbl:
        return ''
    _v: str = _as_str(_tbl[_p])
    if not _v.strip():
        return ''
    return _v


def _signature_ctypes(gen, params, node, self_struct=None, sentinel='...') -> list:
    """C param-type list for a function/method.
    - **kwargs -> 'MojoDict *' (a real trailing parameter).
    - *args     -> 'MojoList *' when the function ALSO has **kwargs (the
      forwarding pattern f(self, *args, **kwargs): the parser flattens the
      call's spreads, so the caller passes the list/dict directly -> concrete
      params, no packing). Otherwise the packing `sentinel` ('...' for
      func_param_types, 'MojoList *' for emitted declarations), and the rest
      collapse into it.
    """
    # The self-hosted compiler's frozen `class GimpleGen` signature table is
    # AUTHORITATIVE, and this is the definition-side half of that promise.
    # `_selfhost_gimplegen_frozen_sigs` computes each method's C signature once
    # (annotations, delegate target, call-site inference, then the parameter's
    # own default VALUE: a `= False` default is `_Bool`) and
    # `gen_module_impl` installs it for the method EXTERNS. The DEFINITION's
    # prototype is built HERE, from `_signature_ctypes`, which inferred the
    # same parameter `int64_t` (no annotation, and the call-site evidence is a
    # word) — so `fire.ci` carried two prototypes for the same symbol and gcc
    # refused the whole closure: `conflicting types for
    # 'GimpleGen__pack_kwargs_slot_call'; have '... _Bool ...'` (extern) vs
    # `'... int64_t ...'` (definition), and the same for
    # `GimpleGen__pack_vararg_trailing_params` (measured 2026-11-28 on the
    # whole-closure dump; both were already present at HEAD, so no commit
    # introduced them). Answering the frozen row here makes the definition,
    # the extern and every call site hash and emit the same list by
    # construction.
    #
    # Only a callable method of the synthetic GimpleGen struct has a row; the
    # table is None unless this process registered the class (the self-host
    # root compile), so a plain user compile is untouched. GimpleGen's methods
    # are unique Python method names (no overload ids), which is why the key is
    # the bare `GimpleGen_<name>`.
    _fz_sigs = getattr(gen, '_selfhost_gimplegen_sigs', None)

    # The DEFINITION of a GimpleGen method reaches this function from
    # `_def_param_ctypes`/`_commit_home_def_pts` with NO `self_struct` (the
    # caller has a FunctionDef, not a StructDef), but `_current_struct_name`
    # IS set while that method's body is being emitted. Without this second
    # test the definition kept its own inference (`int64_t` for a
    # `= False` parameter and for `arg_pairs`) while the extern used the
    # frozen row (`_Bool`, `MojoList *`): the same symbol with two
    # prototypes, which is a hard gcc error in the whole closure.
    if (not (self_struct and _as_str(self_struct) == 'GimpleGen')
            and _fz_sigs
            and _as_str(getattr(gen, '_current_struct_name', '')) == 'GimpleGen'):
        self_struct = 'GimpleGen'
    if _fz_sigs and self_struct and _as_str(self_struct) == 'GimpleGen':
        _fz_row = _fz_sigs.get(f"GimpleGen_{_as_str(node.name)}")
        if _fz_row:
            _fz_list = _as_list(_fz_row[1])
            _fz_out = []
            for _fz_i in range(len(_fz_list)):
                _fz_out.append(_as_str(_fz_list[_fz_i]))
            if _fz_out:
                return _fz_out
    has_kw = False
    for _hk0 in (params or []):
        if _hk0[0].startswith('**'):
            has_kw = True
            break
    out = []
    seen_vararg = False
    for i, (pn, pt) in enumerate(params or []):
        if pn.startswith('**'):
            out.append('MojoDict *')
        elif pn.startswith('*'):
            if has_kw:
                out.append('MojoList *')      # pass-through: concrete list param
            elif not seen_vararg:
                out.append(sentinel)          # packing convention
                seen_vararg = True
            # After *args, continue to catch any trailing `out` params that also
            # appear in the definition and must match the forward declaration.
        elif i == 0 and pn == 'self' and self_struct:
            # `_as_str`: `self_struct` arrives through a parameter that
            # defaults to None, so the self-hosted backend types it int64_t.
            # `f"{self_struct} *"` then formats the struct name's `char *`
            # bits as a DECIMAL and stores `"45740546496 *"` into
            # `func_param_types[method]` — every later `({that}){self}`
            # receiver cast in the generated C is then a raw heap address
            # (`_t34 = (45740546496 *)self;`), invalid and ASLR-unstable.
            out.append(f"{_as_str(self_struct)} *")
        elif i == 0 and _selfhost_gen_self_param_ctype(gen, pn, pt, node):
            out.append('GimpleGen *')
        elif (self_struct and isinstance(pt, str) and pt.split('[', 1)[0].strip() == self_struct
                and self_struct in gen.struct_field_types):
            # A non-self param whose annotation is a bracketed generic
            # instantiation of THIS SAME struct (e.g. List.extend(mut
            # self, var other: List[Self.T, ...])) means "another
            # instance of the struct I'm compiling," not the builtin
            # generic — but _mojo_type's List/Dict/Set/Span bracket
            # handling can't distinguish those and always erases to the
            # runtime's boxed representation (MojoList*/MojoDict*/...).
            # That's correct for every OTHER file merely using List[T]/
            # Dict[K,V]/etc, but wrong here, in the one file that IS
            # List/Dict/Set/Span's own real implementation — `other`
            # needs the real struct pointer so `other->_len` etc. resolve
            # against the actual fields, not the runtime's builtin ones.
            out.append(f"{_as_str(self_struct)} *")
        elif (self_struct and isinstance(pt, str)
                and pt.strip() in ('Self', 'self')):
            # part 4 (measured 2026-10-22, std/simd.mojo): a param annotated
            # `Self` (e.g. `def eq(self, rhs: Self)`) is another instance of
            # the struct being compiled — a pointer to it, exactly like the
            # bracketed-generic branch above. `Self` has no stateless ctype:
            # the p3-era word erasure handed it to _mojo_type, which answered
            # int64_t, so the REGISTERED param type was int64_t while the
            # definition emits `SIMD *` — _emit_call then saw ptype==atype and
            # skipped the cast, and gcc flagged the raw word arg against the
            # real `SIMD *` prototype (measured: __divmod__'s
            # `denominator.eq(0)` / `.lt(0)` — the p4 `MojoList *`-returning
            # divmod is the function context in which gcc-mp-15 diagnoses the
            # int->pointer arg; p3's int64-returning divmod hid the identical
            # shape, so the explicit cast below is p3's value made explicit).
            # NO struct_field_types guard (measured 2026-10-22, second round):
            # the early signature-registration passes run BEFORE the struct
            # enters struct_field_types, so a guarded branch silently no-ops
            # at registration time and only the LATE refresh sees the struct
            # — that left the bare func_param_types slot stale (int64_t) while
            # the refreshed Pass 2b-bis table carried `SIMD *`. The `self`
            # param branch above emits `struct *` with no guard for exactly
            # this reason: a method of struct X implies X's type exists.
            out.append(f"{_as_str(self_struct)} *")
        else:
            # Method context: consult the method's QUALIFIED
            # "Struct_method" inferred-param entry (usage-based inference
            # and the cross-call scalar contract both store there) before
            # falling back to _param_ctype, which can only see BARE
            # function-name keys and so silently missed every method's
            # resolved types — leaving unannotated varargs-method params
            # at the int64_t default in _mangled_signature_ctypes /
            # func_param_types even after the qualified registry held the
            # real type, so pre-definition call sites converted arguments
            # against the stale boxed type ("makes pointer from integer
            # without a cast", self-hosted myinterpreter.py's
            # Interpreter__call_dunder). Mirrors the precedence the
            # gen_module forward-declaration loop applies.
            # `_as_str` on both halves of the key, for the reason the `self`
            # arm above gives: `self_struct` defaults to None, so the
            # compiled compiler formatted the struct name's pointer as a
            # DECIMAL here, every lookup missed, and the `*args` method's
            # unannotated params stayed int64_t in `func_param_types` while
            # the definition declared the inferred type -- the stage2 binary
            # then boxed `'__enter__'` to int64_t at every
            # `self._call_dunder(ctx, '__enter__')` the reference passed bare.
            # A blank entry is absent (`_inferred_param_entry`): it falls
            # through to `_param_ctype`'s default evidence, the same answer a
            # missing entry gets, never `''` in the definition or prototype.
            _msig_ct = ''
            if _ann_absent(pt) and self_struct and hasattr(gen, '_inferred_param_types'):
                _msig_ct = _inferred_param_entry(
                    gen, f"{_as_str(self_struct)}_{_as_str(node.name)}", pn)
            if _msig_ct:
                # S4: this table answer bypasses `_param_ctype`, so the solver is asked here too.
                out.append(_solver_param_adoption(gen, pn, node, _msig_ct, _as_str(self_struct)))
            else:
                # S4: name the class of a method for `_solver_param_adoption` (the solver keys a
                # method `Cls.m`; `_current_struct_name` is only set while a body is emitted).
                gen._tsolve_param_struct = _as_str(self_struct)
                out.append(gen._param_ctype(pn, pt, node, self_struct=self_struct))
                gen._tsolve_param_struct = ''
    return out


def _note_vararg_trailing_param_types(gen, s) -> None:
    """Called immediately after `self.func_param_types[s.name] =
    self._signature_ctypes(...)` sets a free function's CORRECT,
    fully-inferred signature — copies it into `self._vararg_
    trailing_param_types` when the packing sentinel isn't in the
    LAST position (a `(fixed, *args, trailing_kwonly=default, ...)`
    shape with no `**kwargs`). `func_param_types[name]` itself later
    gets its sentinel overwritten with the concrete signature once
    the function's forward declaration is finalized (see
    `_vararg_trailing_param_types`'s own docstring) — this side
    table is where `_lower_named_call`'s trailing-keyword-only-param
    packing fix reads from instead, so it stays correct regardless
    of how much LATER a given call site is compiled. Deliberately
    NOT computed once at registration time (a first, reverted
    attempt did that — `_param_ctype`'s own type inference for an
    unannotated param isn't fully settled that early, confirmed via
    a real repro where it wrongly produced `int64_t` for a `char *`
    message param). Piggybacking on the SAME already-correct value
    this line just computed avoids re-deriving anything."""
    if not isinstance(s, gimple_ctypes.FunctionDef) or not s.params:
        return
    _has_kw2 = False
    for _hk1 in s.params:
        if _hk1[0].startswith('**'):
            _has_kw2 = True
            break
    if not _has_kw2:
        _last_pn = s.params[-1][0]
        if not _last_pn.startswith('*'):
            _sig = gen.func_param_types.get(s.name)
            if _sig and '...' in _sig and _sig[-1] != '...':
                gen._vararg_trailing_param_types[s.name] = _sig
                try:
                    gen._vararg_trailing_param_types[gen._func_csym(s.name)] = _sig
                except Exception:
                    pass

def _callsite_container_ctype(gen, func_name, pname):
    """The container kind EVERY call site of `func_name` passes for `pname`
    (`gen._param_container_types[func_name][pname]`, a list/set/dict C type),
    or `None` when there is no such evidence.

    One helper for both readers of the call-site table: `_param_ctype` (the
    signature resolver, which picks the default type) and
    `param_binding_ctype` (the reconcile pass). Unanimity is the contract's
    job, not this function's: disagreeing call sites are recorded as `''`,
    which is not a container kind and so answers `None` here.

    Membership, then indexing -- never `.get(...)` and a `None` test. `_pct`
    is a LOCAL built by `getattr(...) or {}`, so the compile has no recorded
    value type for it, and the two paths do not agree on what a one-arg
    `.get()` miss IS: an inferred container domain misses to that type's
    absent value (a NULL `MojoList *`), an unknown domain misses to the
    shared None box. `_xcf is None` then answers False for the box and the
    next statement calls `.get` ON the box. "Is the key present, then index"
    is the one spelling whose answer is the same on both paths -- the rule
    `_inferred_param_entry` above and `_gmh_resolve_param_containers` in
    module_gen already follow.
    """
    _pct: dict = getattr(gen, '_param_container_types', None) or {}
    _fn_key: str = _as_str(func_name)
    if _fn_key not in _pct:
        return None
    _xcf: dict = _as_dict(_pct[_fn_key])
    _p_key: str = _as_str(pname)
    if _p_key not in _xcf:
        return None
    _xc = _xcf[_p_key]
    if (gimple_ctypes.TypeLattice.is_set(_xc) or gimple_ctypes.TypeLattice.is_dict(_xc) or gimple_ctypes.TypeLattice.is_list(_xc)):
        return _xc
    return None


def param_binding_ctype(gen, func_name: str, pname: str, ctype: str) -> str:
    """The container kind `pname`'s own BINDINGS say it holds, when that
    disagrees with the container kind USAGE evidence concluded as `ctype`.

    Two estimators type a parameter, and they see different things.
    `_infer_param_types` reads USES — a subscript, an iteration, a method
    call, a call it is passed to — and it runs before this function's body
    exists, so it cannot see a single assignment.
    `resolve_shared._infer_local_var_types` reads BINDINGS: every assignment
    to the name, in the whole body, through every branch.

    When both land on a container kind and disagree, the binding-driven
    answer is the stronger one, and it is the one the body's stores are
    checked against — the result becomes the DECLARED slot type (`gen_func`'s
    signature loop seeds `var_types[bare]` from `_param_ctype`, and
    `_declare_var` is first-decl-wins), so a wrong guess here is not a hint a
    store refines; it is what every store is then refused against by
    `_sce_simple_emit`'s container-kind guard.

    Applied by `gen_module_impl`'s `_reconcile_param_container_kinds`, which
    rewrites `_inferred_param_types` ITSELF rather than correcting one
    reader: that table feeds the forward DECLARATION as well as the
    definition, so correcting the definition and not the declaration is
    `conflicting types for 'pick'` — measured on the first attempt at this,
    and the reason it is one write to the shared table and not a hook inside
    `_param_ctype`.

    Real: `Tools/c-analyzer/c_parser/match.py`'s
    `match_storage(decl, expected)`. `expected` is iterated and tested for
    truth, which is equally consistent with a list, so usage said
    `MojoList *`; all four branches assign a SET (`{default}`,
    `{expected or default}`, `_info.STORAGE` — a frozenset — and a set
    comprehension), so bindings said `MojoSet *` and the module did not
    compile at all.

    Narrow on purpose, so that it cannot be the thing that breaks something
    else. Only when BOTH answers are container kinds among the three this
    runtime has a distinct struct for, so no scalar, `char *`,
    `MojoBytes *` or struct-pointer conclusion is touched. A genuinely
    multi-kind parameter needs no case here: `_infer_local_var_types` joins
    that to the box, which is not a container kind, so this returns `ctype`
    unchanged and the body's own multi-kind handling decides (see
    `resolve_shared._infer_local_var_types`'s `_multi_kind_locals` and
    `_gen_stmt_AssignStmt`'s `_pin_to_ground_truth`).
    """
    # Membership, then indexing -- never a chained `.get(fn, {}).get(p)` on
    # a `getattr(...) or {}` local: its value type is unrecorded, so a miss
    # has no single spelling across the two paths and the inner `.get`
    # would run on whatever the outer miss produced (see
    # `_callsite_container_ctype`).
    _vts: dict = getattr(gen, '_inferred_var_types', None) or {}
    _bound = None
    _fn_key: str = _as_str(func_name)
    if _fn_key in _vts:
        _own: dict = _as_dict(_vts[_fn_key])
        _p_key: str = _as_str(pname)
        if _p_key in _own:
            _bound = _own[_p_key]
    if (gimple_ctypes.TypeLattice.is_set(_bound) or gimple_ctypes.TypeLattice.is_dict(_bound) or gimple_ctypes.TypeLattice.is_list(_bound)) and _bound != ctype:
        return _bound
    # ...and the third estimator: what every call site of this function
    # actually PASSES. `_infer_param_types` sees the body and nothing else, and
    # an iteration-shaped body is equally consistent with a list and a set, so
    # it answers `MojoList *` for both and the set is then read through the
    # list accessors -- which works, because `MojoSet`'s first two fields are
    # `len` and `data` exactly as `MojoList`'s are, and is therefore invisible
    # until it is not: a `for` over such a parameter took the LIST path
    # (`_gen_for_set` is the one that iterates in insertion order, so the
    # hash-table order came out), and a set of strings printed
    # `[4294967295, 0, 0]` before the process segfaulted.
    #
    # Checked AFTER `_bound`, not before: the callee's own bindings are a
    # stronger statement than what its call sites pass (a body that rebinds
    # the slot to a list says what it stores there whatever arrives), and the
    # whole point of this function's narrowness is that a slot with no
    # binding-site evidence is the only one it touches. The contract's
    # unanimity rule is what keeps it honest from there: disagreeing call
    # sites resolve to `''`, which is not a container kind and so is ignored.
    _xc = _callsite_container_ctype(gen, func_name, pname)
    if _xc is not None and _xc != ctype:
        return _xc
    if not (gimple_ctypes.TypeLattice.is_set(ctype) or gimple_ctypes.TypeLattice.is_dict(ctype) or gimple_ctypes.TypeLattice.is_list(ctype)):
        return ctype
    return ctype


_REF_SCALAR_ANN_SET = frozenset({
    'Int', 'UInt', 'Int8', 'Int16', 'Int32', 'Int64',
    'UInt8', 'UInt16', 'UInt32', 'UInt64',
    'Float16', 'Float32', 'Float64', 'Bool', 'Byte'})
_REF_SCALAR_CSET = frozenset({
    'int64_t', 'int', 'long', 'double', 'float', '_Bool',
    'uint8_t', 'uint16_t', 'uint32_t', 'uint64_t'})


def param_aug_rebinding_ctype(gen, func, pname: str, base_ctype: str):
    """The widened C type a parameter's single slot needs after its body
    REBINDS it with an augmented assignment, or the EMPTY STRING.

    The miss is `''`, never `None`, and that is load-bearing on the compiled
    path: every caller tests "did it widen?" on the returned WORD, and a
    `None` from an unannotated function whose other arm is a string came back
    as the shared None box (non-NULL) — `param_aug_rebinding_ctype`'s sloppy
    miss therefore retyped EVERY unannotated parameter as the box pointer, and
    the signature came out `char *` where the reference's `int64_t` is right
    (lldb-measured on `def g(a): return a + 1`; the same class as
    `_try_lower_constrained`'s miss). Callers test
    `len(_as_str(answer)) > 0`, the spelling the cache-hit path below already
    uses for exactly this reason.

    A parameter is one C variable for its whole life, so `def f(x): x /= 2`
    cannot declare a fresh local for the result: the type has to be the
    slot's. `resolve_shared._infer_local_var_types_core`'s augmented-
    assignment join deliberately leaves a name whose only binding is `x OP=
    v` out of the local table (a local declaration there would shadow the
    parameter), so the parameter slot is where that same answer belongs.

    The rebinding type comes from `resolve_shared._aug_assign_value_type`
    (the one statement of what `x OP= v` binds), with `base_ctype` passed as
    the target's type because the body's `var_types` does not exist yet when
    the signature is resolved. Only a NUMERIC widening is returned: the
    documented case is an int slot that would truncate a float (`x /= 2`,
    `x += 0.5`), while a pointer/container answer is left to the existing
    parameter-rebinding paths rather than guessed at here.

    Memoized per (body identity, name, base type), like
    `infra_infer._param_annotation_cached`: the signature passes ask this
    same question several times and a large body walk is not free.
    """
    if not pname or pname.startswith('*') or not base_ctype:
        return ''
    if not gimple_ctypes.TypeLattice.is_numeric(base_ctype):
        return ''
    cache = getattr(gen, '_param_aug_rebind_cache', None)
    if cache is None:
        cache = {}
        gen._param_aug_rebind_cache = cache
    key = (id(func) * 2 + 1, _as_str(pname), _as_str(base_ctype))
    if key in cache:
        # `_as_str` + `len`, not `cache[key] if cache[key] else None`: the compiled
        # compiler reads the slot as a bare word and tests `!= 0`, so the cached `''` (the
        # "no widening" answer) was a non-null pointer and came back as the type `''`
        # for every unannotated parameter from the second query on.
        _hit = _as_str(cache[key])
        if len(_hit) > 0:
            return _hit
        return ''
    # The walk is per FUNCTION, not per parameter: a signature pass resolves
    # every parameter of every function, and re-walking a large body once
    # per parameter would make this quadratic. `by_name` records every
    # augmented assignment to every name in one pass; the per-name result
    # is then answered from that list (the join is still per base type,
    # because `/` between two int slots is true division).
    func_cache = getattr(gen, '_param_aug_nodes_cache', None)
    if func_cache is None:
        func_cache = {}
        gen._param_aug_nodes_cache = func_cache
    by_name = func_cache.get(id(func))
    if by_name is None:
        by_name = {}

        def walk(nodes):
            for node in (nodes or []):
                if (isinstance(node, AugAssignStmt)
                        and isinstance(node.target, IdentExpr)):
                    _bn = _as_str(node.target.name)
                    _lst = by_name.get(_bn)
                    if _lst is None:
                        _lst = []
                        by_name[_bn] = _lst
                    _lst.append(node)
                elif isinstance(node, IfStmt):
                    walk(node.then_body)
                    if node.else_body:
                        walk(node.else_body)
                    for _elif in (node.elifs or []):
                        walk(_elif[1])
                elif isinstance(node, (WhileStmt, ForStmt)):
                    walk(node.body)
                    if node.else_body:
                        walk(node.else_body)
                elif isinstance(node, TryStmt):
                    walk(node.body)
                    for _h in (node.handlers or []):
                        walk(getattr(_h, 'body', None))
                    if node.else_body:
                        walk(node.else_body)
                    if node.finally_body:
                        walk(node.finally_body)
                elif isinstance(node, WithStmt):
                    walk(node.body)
                # Deliberately no FunctionDef descent: a nested def's names
                # are its own locals, the same boundary the local pre-pass
                # stops at.

        walk(getattr(func, 'body', None))
        func_cache[id(func)] = by_name
    from mojo.middle.resolve_shared import _aug_assign_value_type
    found = None
    for _an in (by_name.get(pname) or []):
        _t = _aug_assign_value_type(gen, _an, base_ctype)
        found = _t if found is None else gimple_ctypes.TypeLattice.join(found, _t)
    widened = None
    _has_wide = False
    if found is not None:
        _join = gimple_ctypes.TypeLattice.join(base_ctype, found)
        if (_join != base_ctype
                and gimple_ctypes.TypeLattice.is_numeric(_join)):
            widened = _join
            _has_wide = True
    cache[key] = widened if _has_wide else ''
    return widened if _has_wide else ''


def _erased_note_param_instance(gen, pname, ptype) -> None:
    """Record, for an ERASED fat-pointer parameter (`span: Span[X, o]`), the
    MATERIALIZED instance whose methods this unit can call.

    `Span[...]` erases to one `Span *` C type everywhere — the decision part 5's
    plan calls A, and the reason the caller's extern and the callee's definition
    agree without either spelling the instance name. That leaves the method CALL
    with no instance: `span.unsafe_ptr()` composed the builtin
    `Span_unsafe_ptr`, which nothing defines (`U _Span_unsafe_ptr` in the
    `_quicksort` object). So the receiver's instance is recorded here, under the
    parameter's C value name, and `emit_methods._lower_struct_method_call`
    composes the instance's own symbol for it.

    Only fires when this unit KNOWS the struct's source
    (`_imported_generic_structs`, filled for an isolated instantiation by
    `monomorphize.instantiate`'s `generic_struct_paths`) — an ordinary module
    has no such registration for `Span` and is therefore untouched.

    Every argument must be concrete: a still-generic `Span[Self.T, origin]`
    inside a definition-site body would monomorphize against placeholders."""
    if not isinstance(ptype, str):
        return
    # `Self` in a METHOD of an erased fat-pointer struct IS the enclosing
    # instance (`__copyinit__(out self, *, rhs: Self)`, `__moveinit__`): the C
    # type is the builtin `Span *`, and without this the call on `rhs` composed
    # the builtin `Span_unsafe_ptr` — the last reference of it in the Span
    # instance unit (measured: `_t15 = Span_unsafe_ptr (rhs)`).
    if ptype.strip() == 'Self':
        _encl_self = _as_str(getattr(gen, '_current_struct_name', '') or '').lstrip('_')
        for _fam in gimple_ctypes.ERASED_SPAN_STRUCTS:
            if _encl_self.startswith(_fam + '_'):
                _sm = getattr(gen, '_erased_receiver_instances', None)
                if _sm is None:
                    _sm = {}
                    gen._erased_receiver_instances = _sm
                _sm[_as_str(pname).lstrip('*')] = _encl_self
                return
        return
    if '[' not in ptype:
        return
    base = ptype.split('[', 1)[0].strip()
    if base not in gimple_ctypes.ERASED_SPAN_STRUCTS:
        return
    if base not in (getattr(gen, '_imported_generic_structs', None) or {}):
        return
    inner = ptype[ptype.find('[') + 1:]
    if inner.endswith(']'):
        inner = inner[:-1]
    args = [a.strip() for a in gimple_ctypes._split_top_level_commas(inner)
            if a.strip()]
    if not args:
        return
    # A `_` WILDCARD argument (`other: Span[Self.T, _]`, monomorphized to
    # `Span[Int, _]`) is the ERASED origin: the annotation deliberately says the
    # origin does not matter. The receiver is a `Span *` either way, so the
    # instance to call is the ENCLOSING one whenever this is the same base —
    # which is exactly the Span instance unit's own name (`_current_struct_name`
    # during method emission). Without this the mention was not concrete and
    # every call on it kept the builtin `Span_unsafe_ptr` (a name nothing
    # defines: `U _Span_unsafe_ptr`, measured).
    if any(a == '_' for a in args):
        _encl = _as_str(getattr(gen, '_current_struct_name', '') or '')
        if not (_encl.startswith(base + '_')
                or _encl.startswith('_' + base + '_')):
            return
        _m = getattr(gen, '_erased_receiver_instances', None)
        if _m is None:
            _m = {}
            gen._erased_receiver_instances = _m
        _m[_as_str(pname).lstrip('*')] = _encl.lstrip('_')
        return
    for a in args:
        if not gimple_exprtypes._is_concrete_type_arg(a, gen.struct_field_types):
            return
    try:
        cname = gen._ensure_generic_struct(base, args)
    except Exception:
        cname = None
    if not cname:
        return
    _m = getattr(gen, '_erased_receiver_instances', None)
    if _m is None:
        _m = {}
        gen._erased_receiver_instances = _m
    _m[_as_str(pname).lstrip('*')] = _as_str(cname)


def _default_literal_param_ctype(ctype, pname: str, ptype, defaults, body=None,
                                 gen=None) -> str:
    """Apply DEFAULT-VALUE evidence to an unannotated parameter's C type.

    The default expression is type evidence exactly as strong as an
    annotation for the omitted-argument case: every call site that omits the
    param gets the literal padded in (`_default_expr_to_pair`), and the
    literal has an unambiguous C representation. Only fires on the unresolved
    generic `int64_t` box (or, for a `bytes` default, on a weak usage-
    inferred `char *`), so explicit annotations and stronger inference keep
    their precedence.

    Extracted because TWO halves of one signature consult it: `_param_ctype`
    for the definition and `module_gen`'s forward-declaration pass for the
    prototype. They must answer identically or gcc rejects the pair with
    "conflicting types" (measured on `add_output_cli(parser, *,
    default='summary')`: `int64_t` prototype against a `char *` definition).

    `body` is the function's: a parameter it binds to a value of another
    kind (`def f(roots=()): roots = set(roots or ())`, or a string/scalar
    bound beside the container default) keeps the word (the box), so the
    runtime tag can say which kind the one slot holds.
    """
    _pdflt = (defaults or {}).get(_as_str(pname).lstrip('*'))
    # `_ann_absent`, not `ptype is None`: an absent annotation is the word 0
    # in the compiled compiler (`0 is None` is false there), so the
    # None-only gate let no default evidence fire on the self-hosted path
    # and an unannotated `prefix=''` parameter came out `int64_t` where the
    # reference declares `char *` -- the definition/prototype divergence
    # `_param_ctype`'s own `_ann_absent` gates already avoid.
    if (_ann_absent(ptype) and gimple_ctypes.TypeLattice.is_word(ctype)
            and isinstance(_pdflt, StringLiteral)):
        # A `b'...'` default is a `bytes` param; a plain string default is a
        # `str` (char *). bytes must NOT be conflated with str — b[i] is an
        # int, not a 1-char string.
        return 'MojoBytes *' if getattr(_pdflt, 'is_bytes', False) else 'char *'
    if (_ann_absent(ptype) and gimple_ctypes.TypeLattice.is_cstr(ctype)
            and isinstance(_pdflt, StringLiteral)
            and getattr(_pdflt, 'is_bytes', False)):
        # A `b'...'` default outranks a usage-inferred `char *` (len(b) is
        # the only body signal for many bytes params and resolves to str).
        return 'MojoBytes *'
    if (_ann_absent(ptype) and gimple_ctypes.TypeLattice.is_word(ctype)
            and isinstance(_pdflt, FloatLiteral)):
        # `scale=0.5` is a float parameter; the int64_t box padded the
        # omitted argument with the literal's bits as an integer.
        return 'double'
    if (_ann_absent(ptype) and gimple_ctypes.TypeLattice.is_word(ctype)
            and isinstance(_pdflt, (DictExpr, TupleExpr, ListExpr, SetExpr))):
        # A container-literal default states the container kind. A
        # tuple/list is a MojoList (NOT the dict answer): `no_mangle=()`
        # against a definition that inferred `MojoList *` from
        # `set(no_mangle)` was a "conflicting types" that took out
        # bootstrap-stage2-cc, selfhost, mojoc and stdlib-syntax together.
        _pdflt_name = type(_pdflt).__name__
        _dct: str = 'MojoDict *'
        if _pdflt_name in ('TupleExpr', 'ListExpr'):
            _dct = 'MojoList *'
        elif _pdflt_name == 'SetExpr':
            _dct = 'MojoSet *'
        # Imported here for the cycle `_param_ctype` describes.
        from mojo.middle.infra_infer import (
            _rebound_to_other_container, _param_binds_kind_other_than)
        if _rebound_to_other_container(body or [], _as_str(pname), _dct):
            return ctype
        _default_kind = {'MojoList *': 'list', 'MojoDict *': 'dict',
                         'MojoSet *': 'set'}.get(_dct, '')
        if _default_kind and _param_binds_kind_other_than(
                gen, body or [], _as_str(pname), _default_kind):
            return ctype
        return _dct
    return ctype


def _tsolve_flag(name: str) -> bool:
    """Whether the S4-S6 adoption switch `name` is on: ON unless the environment variable is `0`.

    Flipped to default ON on 2026-12-21 (doc/TYPE_SOLVER.md): the closure dump with
    all three switches is gcc-clean (0 errors, `tools/tsolve_closure_bisect.py all`), the corpus
    runtime comparison is 297/297 OK with the switches off AND on, and the fleet build + probe
    is identical. `FIRE_TSOLVE_<X>=0` is the way back. (Reverted once, 2026-12-15, when the
    closure dump showed each switch breaking the self-host compile.)"""
    return not _str_eq(_as_str(os.environ.get(name, '')), '0')


def _tsolve_params_enabled() -> bool:
    """FIRE_TSOLVE_PARAMS=1 turns on S4, the solver's answer for an unannotated parameter."""
    return _tsolve_flag('FIRE_TSOLVE_PARAMS')


def _tsolve_fields_enabled() -> bool:
    """FIRE_TSOLVE_FIELDS=1 turns on S5, the solver's answer for an unannotated class field."""
    return _tsolve_flag('FIRE_TSOLVE_FIELDS')


def _tsolve_locals_enabled() -> bool:
    """FIRE_TSOLVE_LOCALS=1 turns on S6, the solver's answer for an unannotated local."""
    return _tsolve_flag('FIRE_TSOLVE_LOCALS')


def _tsolve_where(gen) -> str:
    """The absolute path of the file whose definitions are being compiled, as the solver keys
    them: the definer's file an importer snapshot names (`_tsolve_param_path`), else
    `_current_filename`; '' when neither is known."""
    where = ''
    if getattr(gen, '_tsolve_param_path', ''):
        where = _as_str(gen._tsolve_param_path)
    elif getattr(gen, '_current_filename', ''):
        where = _as_str(gen._current_filename)
    if not where:
        return ''
    return os.path.abspath(where)


def _solver_struct_hint(gen, struct_name: str = '') -> str:
    """The class a method computation is working for: the caller's `struct_name`
    first, else the `_tsolve_param_struct` a signature pass set, else
    `_current_struct_name` while a method body is emitted; '' when none is known."""
    if struct_name:
        return _as_str(struct_name)
    if getattr(gen, '_tsolve_param_struct', ''):
        return _as_str(gen._tsolve_param_struct)
    if getattr(gen, '_current_struct_name', ''):
        return _as_str(gen._current_struct_name)
    return ''


def _solver_param_key(gen, path: str, node, struct_name: str = '') -> str:
    """The solver's key for `node` in module `path`: `Cls.m` for a method being compiled
    (`_current_struct_name`), else the bare name of a free function; '' when the closure does
    not define it. Both are checked, so a free function compiled while a struct name is still
    set answers by its own key."""
    sol = gen._tsolve
    name = _as_str(node.name)
    sname = _solver_struct_hint(gen, struct_name)
    if sname and sol.knows(path, sname + '.' + name):
        return sname + '.' + name
    if sol.knows(path, name):
        return name
    return ''


def _solver_param_lookup(gen, apath: str, node, struct_name: str = '') -> tuple:
    """`(path, key)` of `node`'s solver summary: `apath` when the closure defines it
    there (the definer's own compile), else — an IMPORTER resolving another module's
    method, whose `_current_filename` is its own — the unique path defining
    `Cls.m` (then the bare name), via `Solution.path_of`. `('', '')` when neither
    file answers. The importer-miss is S4's cross-module gap (the free-function
    twin names the definer's file in `_home_signature_ctypes`; a method's several
    signature passes have no such snapshot, so the unique-name route is the one
    place they can all share): a name defined in two files answers nothing from
    either route, and the caller's parameter name/index match below still has to
    agree before anything is adopted."""
    sol = gen._tsolve
    key = _solver_param_key(gen, apath, node, struct_name)
    if key:
        return (apath, key)
    name = _as_str(node.name)
    sname = _solver_struct_hint(gen, struct_name)
    if sname:
        _p2 = _as_str(sol.path_of(sname + '.' + name))
        if _p2:
            return (_p2, sname + '.' + name)
    _p3 = _as_str(sol.path_of(name))
    if _p3:
        return (_p3, name)
    return ('', '')


def _solver_param_adoption(gen, pname: str, node, measured: str, struct_name: str = '') -> str:
    """The S4 decision for one unannotated parameter: the solver's ctype when it REFINES the
    backend's boxed word `measured` (`int64_t`) into a POINTER, else `measured`. Off unless
    FIRE_TSOLVE_PARAMS=1 and a solver exists (link mode / do_imports).

    The solver answers by `(definer path, key)`. The definer's own compile reads the path from
    `_current_filename`; an importer's snapshot of the definer's signature
    (`_home_signature_ctypes`) sets `_tsolve_param_path` to the definer's file, because the
    importer's node is a re-parse and the importer's `_current_filename` is not the definer's.
    The parameter must sit at the same index under the same name in the solver's summary and in
    `node`, or the solver is not talking about this function and `measured` stands.
    `struct_name` is the class of a method when the caller knows it (`_signature_ctypes`'
    `self_struct`); otherwise `_current_struct_name` stands in. A method with no
    snapshot naming its definer's file (every importer-side signature pass) falls
    back to the unique defining path (`_solver_param_lookup`). One ledger
    line per parameter (`adopted <key>#<i> solver=<ctype>`).

    Three measured exclusions (flags-on corpus runtime harness, 2026-12-15; each
    was a wrong answer exit 0 with the wider rule):
    - `_Bool`/`double` answers are NOT taken (the S5/S6 pointer-only rule). A
      `double` answer can be the lattice's int⊔float promotion over MIXED
      call sites (`divide(7, 2)` beside `divide(7.0, 0)`), which is not an ABI:
      declaring the parameter `double` turned `7 // 2` into `3.0`.
    - A parameter stage 5c boxed (`gen._param_box_names`: a bool/None literal
      or default at some call site, or a body contradiction) is NEVER refined:
      callers box its arguments by kind (`mojo_box_from_bool(...)`), and a
      refined pointer/`_Bool` declaration would receive the box's address as
      the value (`params/32`'s `show=False` read True).
    - A tuple-kind answer is NOT taken: a runtime tuple lowers to
      `MojoList *`, but the declaration changes the body's subscript readers
      to the plain element accessors and loses the per-slot boxed reads
      (`params/35`'s `(None, ...)` slot came back as the bare word 0)."""
    if not _tsolve_params_enabled():
        return measured
    # An importer-side signature snapshot of an EXTERNAL definer (the gate
    # `_home_signature_ctypes` sets): the compile that emitted the symbol
    # this snapshot must name is a `compile_module_to_c` module build, which
    # has NO solver (`GimpleGen.__init__` leaves `_tsolve` None; only
    # `_run_pipeline` builds one), so its emitted parameter list carries no
    # adoption. This gen's solver answers from THIS compile's evidence — the
    # importer's own call sites — which the definer never saw, so adopting
    # here refines a parameter the definition keeps at the boxed word and the
    # two halves hash different suffixes: measured, a link-mode client's
    # `warnings.filterwarnings('ignore', ...)` named `_32e796` (`char *
    # action`) against the dylib's `_37cfd8` (`int64_t action`) definition —
    # the dylib-client/definer symbol divergence. When the
    # definer IS inline-compiled in this TU the gate stays open and both
    # halves read this same solver — see `_home_signature_ctypes`.
    if getattr(gen, '_tsolve_snapshot_gate', False):
        return measured
    sol = getattr(gen, '_tsolve', None)
    if not sol or not _str_eq(measured, 'int64_t'):
        return measured
    apath = _tsolve_where(gen)
    if not apath:
        return measured
    _lkp = _solver_param_lookup(gen, apath, node, struct_name)
    apath = _as_str(_lkp[0])
    key = _as_str(_lkp[1])
    if not key:
        return measured
    names = sol.param_names(apath, key)
    plist = _as_list(getattr(node, 'params', None) or [])
    if len(names) != len(plist):
        return measured
    idx = -1
    for i in range(len(plist)):
        if _str_eq(_as_str(plist[i][0]), pname):
            idx = i
            break
    if idx < 0 or not _str_eq(_as_str(names[idx]), pname):
        return measured
    solver = _as_str(sol.param_ctype(gen, apath, key, idx))
    if not solver or _str_eq(solver, measured):
        return measured
    if not gimple_ctypes.TypeLattice.ends_in_star(solver):
        return measured
    if _str_eq(_as_str(sol.param_kind(apath, key, idx)), 'tuple'):
        return measured
    # A `= None` default is never refined: the definition's boxing analysis also reads its OWN
    # call sites (`callsite_tagged_literal_params`), which an importer's snapshot cannot see, so
    # the two units disagreed on whether the parameter is the tagged word (the closure's
    # `jit_compile_and_execute(..., gcc_extra_flags=None)`: definition `MojoList *`, every
    # importer's prototype `int64_t`). A decision read off the FunctionDef alone is the same on
    # both sides.
    from mojo.middle.infra_infer import param_default_is_none as _default_is_none
    if _default_is_none(node, pname):
        return measured
    _pb_tbl = getattr(gen, '_param_box_names', None) or {}
    _pb_keys = [_as_str(node.name)]
    _hint = _solver_struct_hint(gen, struct_name)
    if _hint:
        _pb_keys.append(_hint + '_' + _as_str(node.name))
    for _pbk in _pb_keys:
        if _pbk in _pb_tbl:
            _pb_set = _pb_tbl[_pbk]
            if _pb_set is not None and _as_str(pname) in _pb_set:
                return measured
    _lk = 'adopted-param:' + apath + ':' + key + '#' + str(idx)
    if _lk not in gen._tsolve_logged:
        gen._tsolve_logged[_lk] = True
        gen._tsolve_ledger.append('adopted ' + key + '#' + str(idx) + ' solver=' + solver + ' measured=' + measured)
    return solver


def _solver_field_class_pointer(gen, cname: str, fname: str) -> str:
    """`Cls *` when the solver types field `cname.fname` as an instance of ONE closure class
    `Cls` (the class is seen once in the closure, so its C name is its source name), else ''.
    Off unless FIRE_TSOLVE_FIELDS=1 and a solver exists. The solver's own `field_ctype` spells a
    class through `gen._resolve_type`, which answers the boxed word until the class's unit has
    registered it; a caller that runs before that (`gimple_codegen`'s seed adoption of the
    `GimpleGen` table) uses this instead."""
    if not _tsolve_fields_enabled():
        return ''
    sol = getattr(gen, '_tsolve', None)
    if not sol:
        return ''
    t = sol.field_sty(cname, fname)
    if t is None or not _str_eq(_as_str(t.kind), 'struct'):
        return ''
    _cls = _as_str(t.name)
    if not _cls or not sol.prog.class_is_unique(_cls):
        return ''
    if not _solver_field_class_same_home(sol, cname, _cls + ' *'):
        return ''
    return _cls + ' *'


def _solver_field_class_same_home(sol, cname: str, solver: str) -> bool:
    """A field typed as an instance of ANOTHER module's class (`GimpleGen._tsolve: Solution`) keeps the
    boxed word: a unit that compiles before the class's module has registered it has no home identity to
    qualify the class's method symbols with, so each `self._tsolve.knows(...)` was lowered to the bare
    `Solution_knows` (a weak "unavailable in compiled mode" stub) and the self-hosted solver answered
    nothing. Runtime containers and `char *` have no such symbols and always adopt; a class pointer
    adopts only when the class is defined in the same file as the class that owns the field."""
    base = solver[:-1].strip()
    if gimple_ctypes.TypeLattice.is_char(base) or base.startswith('Mojo'):
        return True
    classes = sol.prog.classes
    if base not in classes or cname not in classes:
        return False
    return _str_eq(_as_str(classes[base].path), _as_str(classes[cname].path))


def _solver_field_adoption(gen, cname: str, fname: str, measured: str) -> str:
    """The S5 decision for one unannotated field of closure class `cname`: the solver's pointer
    ctype when the backend declared the field the boxed word `measured` (`int64_t`), else
    `measured`. Off unless FIRE_TSOLVE_FIELDS=1 and a solver exists. Only a pointer refines a
    field: a `_Bool`/`double` field has side tables (`struct_bool_fields`, the print path) the
    solver does not own, and an annotated field is pinned in the solver. One ledger line per
    field (`adopted-field Cls.f solver=<ctype> measured=int64_t`)."""
    if not _tsolve_fields_enabled():
        return measured
    sol = getattr(gen, '_tsolve', None)
    if not sol or not _str_eq(measured, 'int64_t'):
        return measured
    solver = _as_str(sol.field_ctype(gen, cname, fname))
    if not solver or not gimple_ctypes.TypeLattice.ends_in_star(solver):
        return measured
    if not _solver_field_class_same_home(sol, cname, solver):
        return measured
    _lk = 'adopted-field:' + cname + '.' + fname
    if _lk not in gen._tsolve_logged:
        gen._tsolve_logged[_lk] = True
        gen._tsolve_ledger.append('adopted-field ' + cname + '.' + fname + ' solver=' + solver + ' measured=' + measured)
    return solver


def _solver_container_kind(kind: str) -> bool:
    """A solver kind whose C type is a container pointer (`MojoList *` / `MojoDict *` / `MojoSet *`).
    Not adopted for a LOCAL: the adoption names the pointer only, so the element/value types the
    backend tracks beside the name are not there, and a `for` over the adopted local reads every
    element through the int accessor -- `_infer_param_types`'s `_evidence_fields = _struct_evidence_list`
    adopted `MojoList *`, `_f0 not in sfields` then compared a pointer, and the self-hosted binary typed
    `lambda it: it.name`'s parameter `int64_t` where the reference says `Item *`. A tuple is the same
    (its slots are boxed per slot), as S4 already decides for a parameter."""
    return (_str_eq(kind, 'tuple') or _str_eq(kind, 'list') or _str_eq(kind, 'dict')
            or _str_eq(kind, 'set'))


def _solver_local_class_ok(gen, solver: str) -> bool:
    """May a LOCAL take the solver's pointer type `solver`? A runtime container or `char *` always;
    a class pointer `Cls *` only when `Cls` is defined in the unit being compiled. Another module's
    class reaches this unit without the home-module identity its method symbols are qualified by
    (`_struct_method_qualifier`), so every method call on the adopted local was lowered to the bare
    `Solution_knows` -- no such symbol, a weak "unavailable in compiled mode" stub -- and the
    self-hosted binary's solver answered nothing (`sol = gen._tsolve` in emit_funcs/funcs_shared:
    six `Solution` methods stubbed, 60 corpus programs diverged)."""
    if not gimple_ctypes.TypeLattice.ends_in_star(solver):
        return False
    base = solver[:-1].strip()
    if gimple_ctypes.TypeLattice.is_char(base) or base.startswith('Mojo'):
        return True
    return base in getattr(gen, '_local_struct_names', ())


def _solver_local_adoption(gen, func: gimple_ctypes.FunctionDef, types: dict) -> dict:
    """The S6 decision for the unannotated locals of `func`: `types` (the backend's inferred
    local ctypes) with every local it boxed to `int64_t` replaced by the solver's pointer ctype
    (`MojoList *`, `char *`, a class pointer). Off unless FIRE_TSOLVE_LOCALS=1 and a solver
    exists. The solver answers by `(definer path, key)`; the function must have the same
    parameter names in the same order as the solver's summary, and a method (`self` first) is
    only claimed when its class is known, so a free function of the same name is never read
    for it. A parameter is never a local, and a `_Bool`/`double` local keeps the backend's
    answer (its truthiness and print paths read side tables the solver does not own). One
    ledger line per local (`adopted-local <key>:<name> solver=<ctype> measured=int64_t`)."""
    if not _tsolve_locals_enabled():
        return types
    sol = getattr(gen, '_tsolve', None)
    if not sol:
        return types
    apath = _tsolve_where(gen)
    if not apath:
        return types
    key = _solver_param_key(gen, apath, func)
    if not key:
        return types
    names = sol.param_names(apath, key)
    plist = _as_list(getattr(func, 'params', None) or [])
    if len(names) != len(plist):
        return types
    pnames: list = []
    for i in range(len(plist)):
        if not _str_eq(_as_str(names[i]), _as_str(plist[i][0])):
            return types
        pnames.append(_as_str(plist[i][0]))
    if len(pnames) > 0 and _str_eq(pnames[0], 'self') and not ('.' in key):
        return types
    out: dict = dict(types)
    # A local the program ANNOTATES (`_is: IfStmt = _st`), or binds to `None` somewhere, keeps the measured
    # word (the dict below is named for the first case). An annotation is its declaration:
    # adopting the solver's pointer type ahead of the store makes the annotated store look like a
    # tagged generator word reaching a container-declared name, which the backend refuses
    # (`_gmi_collect_return_values`, module_shared.py: the whole module is dropped).
    _annotated: dict = {}
    _hint_nodes: list = []
    gimple_exprtypes._walk_ast_into(getattr(func, 'body', None) or [], _hint_nodes)
    for _vn in _hint_nodes:
        if isinstance(_vn, gimple_ctypes.VarDecl):
            _vd: gimple_ctypes.VarDecl = _vn
            if not _ann_absent(_vd.type_ann):
                _annotated[_as_str(_vd.name)] = True
        elif isinstance(_vn, gimple_ctypes.AssignStmt):
            # `x: T = v` parses as an AssignStmt carrying `type_ann`, not as a VarDecl.
            _as: gimple_ctypes.AssignStmt = _vn
            if isinstance(_as.target, gimple_ctypes.IdentExpr) and not _ann_absent(_as.type_ann):
                _ai: gimple_ctypes.IdentExpr = _as.target
                _annotated[_as_str(_ai.name)] = True
            # A local bound to `None` anywhere (`in_str = None` ... `in_str = c`) holds the tagged
            # None box word on that path; declared `char *` the store casts the box to a non-null
            # pointer, `if in_str:` is true from the first character, and `_split_on_separators`
            # never split a statement again (the self-hosted parser: `Unexpected SEMICOLON`).
            if isinstance(_as.target, gimple_ctypes.IdentExpr) and gimple_exprtypes.is_none_literal_expr(_as.value):
                _an: gimple_ctypes.IdentExpr = _as.target
                _annotated[_as_str(_an.name)] = True
            elif isinstance(_as.target, gimple_ctypes.TupleExpr) and isinstance(_as.value, gimple_ctypes.TupleExpr):
                # `parts, buf, in_str, depth = [], [], None, 0`: pair the targets with the values.
                _tt: gimple_ctypes.TupleExpr = _as.target
                _tv: gimple_ctypes.TupleExpr = _as.value
                _tte: list = _as_list(_tt.elements)
                _tve: list = _as_list(_tv.elements)
                if len(_tte) == len(_tve):
                    for _ti in range(len(_tte)):
                        if isinstance(_tte[_ti], gimple_ctypes.IdentExpr) and gimple_exprtypes.is_none_literal_expr(_tve[_ti]):
                            _tn: gimple_ctypes.IdentExpr = _tte[_ti]
                            _annotated[_as_str(_tn.name)] = True
    for lname in sol.local_names(apath, key):
        ln = _as_str(lname)
        if ln in pnames or ln not in out or ln in _annotated:
            continue
        if not _str_eq(_as_str(out[ln]), 'int64_t'):
            continue
        solver = _as_str(sol.local_ctype(gen, apath, key, ln))
        if not solver or not _solver_local_class_ok(gen, solver):
            continue
        if _solver_container_kind(_as_str(sol.local_kind(apath, key, ln))):
            continue
        out[ln] = solver
        _lk = 'adopted-local:' + apath + ':' + key + ':' + ln
        if _lk not in gen._tsolve_logged:
            gen._tsolve_logged[_lk] = True
            gen._tsolve_ledger.append('adopted-local ' + key + ':' + ln + ' solver=' + solver + ' measured=int64_t')
    return out


def _solver_loop_target_ctype(gen, varname: str) -> str:
    """The S6 decision for ONE loop target: the solver's pointer ctype for the local
    `varname` of the function currently being emitted (`gen._current_func_node`), or
    '' when the solver claims nothing (FIRE_TSOLVE_LOCALS off, no solver, a
    parameter, a non-pointer answer). The same guards as `_solver_local_adoption`
    (same parameter names in the same order, a method's `self` only under its
    `Cls.m` key): a name the solver answers for a DIFFERENT function must never
    type this loop. One ledger line per (function, local)
    (`adopted-loop <key>:<name> solver=<ctype> measured=int64_t`).

    This is the loop twin `_solver_local_adoption` cannot reach: a `for` target
    is not in the inferred-locals dict it post-processes (`_infer_local_var_types`
    never records a ForStmt target), so its declaration and element read come
    from the loop emitter's own element type — which is `int64_t` whenever the
    iterable's element type nothing recorded (a `sorted(d.keys())` result, say).
    The emitter asks here, before it declares the target and chooses the read
    accessor, and only when its own element type is unknown."""
    if not _tsolve_locals_enabled():
        return ''
    sol = getattr(gen, '_tsolve', None)
    if not sol:
        return ''
    node = getattr(gen, '_current_func_node', None)
    if not node:
        return ''
    apath = _tsolve_where(gen)
    if not apath:
        return ''
    key = _solver_param_key(gen, apath, node)
    if not key:
        return ''
    names = sol.param_names(apath, key)
    plist = _as_list(getattr(node, 'params', None) or [])
    if len(names) != len(plist):
        return ''
    pnames: list = []
    for i in range(len(plist)):
        if not _str_eq(_as_str(names[i]), _as_str(plist[i][0])):
            return ''
        pnames.append(_as_str(plist[i][0]))
    if len(pnames) > 0 and _str_eq(pnames[0], 'self') and not ('.' in key):
        return ''
    vn = _as_str(varname)
    if vn in pnames:
        return ''
    solver = _as_str(sol.local_ctype(gen, apath, key, vn))
    if not solver or not _solver_local_class_ok(gen, solver):
        return ''
    if _solver_container_kind(_as_str(sol.local_kind(apath, key, vn))):
        return ''
    _lk = 'adopted-loop:' + apath + ':' + key + ':' + vn
    if _lk not in gen._tsolve_logged:
        gen._tsolve_logged[_lk] = True
        gen._tsolve_ledger.append('adopted-loop ' + key + ':' + vn + ' solver=' + solver + ' measured=int64_t')
    return solver


def _param_ctype(gen, pname: str, ptype, node: gimple_ctypes.FunctionDef,
                 is_self: bool = False, self_struct=None) -> str:
    """Resolve parameter C type, applying argument convention qualifiers.

    A METHOD's tables are keyed by its qualified symbol `Struct_method`
    (`_inferred_param_types`, `_param_container_types`), never its bare
    method name: a free function of the same name in the same unit owns the
    bare row (`def names(stmt, roots)` beside `C.names` made the method read
    the function's `char * stmt`). `self_struct` is the owning class; when
    absent the signature pass may have set `gen._tsolve_param_struct`."""
    if is_self:
        return f"{node.name} *"
    _sh = _selfhost_gen_self_param_ctype(gen, pname, ptype, node)
    if _sh is not None:
        return _sh
    _owner = _as_str(self_struct) if self_struct else ''
    if not _owner:
        _owner = _as_str(getattr(gen, '_tsolve_param_struct', '') or '')
    _fn_key = (_owner + '_' + _as_str(node.name)) if _owner else _as_str(node.name)
    # Check inferred parameter types first (for unannotated parameters).
    # `.get` into a local (typed MojoDict* via the field's declared
    # `dict[str, dict[str, str]]` shape), NOT a double `[fn][pname]`
    # subscript — the latter left the inner dict typed int64_t in the
    # self-hosted backend, so `pname in it` lowered to the `/* TODO: 'in'
    # for int64_t */` no-op and no usage-inferred type was ever found.
    ctype = None
    # `_ann_absent`: an absent annotation is the word 0 in the compiled compiler, so `ptype is None` never held
    # and every unannotated free-function parameter was int64_t at its definition (prototype said char *).
    if _ann_absent(ptype) and hasattr(gen, '_inferred_param_types'):
        _ipt_v = _inferred_param_entry(gen, _fn_key, pname)
        if _ipt_v:
            ctype = _ipt_v
    # An UNANNOTATED generator parameter that usage inference could not type
    # takes the unanimous kind its call sites pass, when the whole-module
    # scan recorded one, instead of the generic int64_t box. coro's
    # `_static_env` reads that same registry to type the yield slot, so the C
    # signature and the yield slot must agree on it or the generator is
    # refused with "yields do not agree". Real: Lib/ctypes/macholib/dyld.py's
    # `dyld_default_search(name, env)` -- `name` was declared int64_t while
    # `os.path.join` yields were char *. Usage inference that DID type the
    # param wins (ctype is set above); a conflicted or untypable slot is
    # absent from the registry and keeps the box.
    if ctype is None and _ann_absent(ptype):
        _ck = _coro._CALLSITE_PARAM_KINDS.get(node.name, {}).get(pname)
        if isinstance(_ck, str) and _ck in _coro._KIND_TO_SLOT_CTYPE:
            ctype = _coro._KIND_TO_SLOT_CTYPE[_ck]
        elif isinstance(_ck, str) and _ck == 'w':
            ctype = 'int64_t'
    # The unanimous call-site CONTAINER answer, applied here at the default
    # rather than only by the later reconcile pass (`param_binding_ctype`,
    # which reads the same helper), so the signature and its prototype do not
    # depend on that pass having run. Scalar and conflicting evidence is not a
    # container kind and leaves the default alone.
    if ctype is None and _ann_absent(ptype):
        ctype = _callsite_container_ctype(gen, _fn_key, pname)
    if ctype is None:
        # Convert annotation AST node to string for _resolve_type
        from mojo.middle.types import _walk_type_expr
        ann_str = _walk_type_expr(ptype) if not isinstance(ptype, str) else ptype
        ctype = gen._resolve_type(ann_str)
    # An erased `Span[...]` parameter of an ISOLATED instantiation: the C type
    # stays the builtin `Span *` (the ABI every call site already uses), and
    # what is recorded is which materialized instance this receiver is, so the
    # method calls on it can name that instance's symbols instead of the
    # builtin `Span_<method>` nothing defines. Only possible where the unit
    # knows the struct's source (`mm.instantiate`'s `generic_struct_paths`,
    # part 5's step 3), which is exactly what the guard below tests.
    _erased_note_param_instance(gen, pname, ptype)
    # An UNANNOTATED parameter whose declared default value is a string
    # literal IS a string parameter. The default expression is type
    # evidence exactly as strong as an annotation for the omitted-
    # argument case: every call site that omits this param gets the
    # literal padded in via _default_expr_to_pair, which lowers a
    # StringLiteral default to a real ('char *', '"..."') C string —
    # previously coerced INTO the int64_t box this resolver produced,
    # so the callee then did int-arithmetic/str-from-int on a genuine
    # char* pointer (`convertdir(dir, dirprefix='', nameprefix='')` in
    # Tools/unicode/gencodec.py printing the pointer's decimal digits
    # instead of the prefix text for `dirprefix + name`). Only fires on
    # the unresolved generic int64_t box: explicit annotations, usage-
    # based inference results, and the cross-call scalar contract all
    # keep their existing precedence. param_defaults is keyed by the
    # bare declared name (the parser stores no star prefixes there),
    # matching how dup_def_signature_key looks the same table up.
    ctype = _default_literal_param_ctype(
        ctype, pname, ptype, getattr(node, 'param_defaults', None) or {},
        getattr(node, 'body', None), gen=gen)
    # Compile-time string types (StaticString, StringLiteral, StringRef,
    # StringSlice) are REAL strings in this codegen — a NUL-terminated
    # `char *`. The general resolver boxes them as opaque int64_t handles
    # (the libc-stub `int64_t StaticString(...)`), which breaks a param
    # used as a string: `file_name[byte=0:i]` on a `file_name: StaticString`
    # param then slices an int64_t and lowers to int64_t, and passing it to
    # a String-taking ctor is a `makes pointer from integer` error. Mirror
    # _imported_field_ctype's handling (std/pathlib/path.mojo:90).
    #
    # The rule itself lives in `param_annotation_ctype` (mojo/middle/types.py)
    # because module_loader.py's export text scan and reflect.py's signature
    # emitter need the SAME annotation -> parameter-ctype answer, and their
    # own copies had boxed `StringSlice[_]` to `int64_t *` — a different C
    # type from the definition's `Span *`, hence a different overload suffix,
    # hence a call to a `_std_*_<hex>` symbol nothing defines (the
    # stdlib-dylib red). One statement of the rule, three readers.
    if is_bare_string_param_annotation(ptype):
        ctype = param_annotation_ctype(ptype)
    if gimple_ctypes.TypeLattice.is_void(ctype):
        # _mojo_type('None') correctly maps NoneType -> void for RETURN
        # types, but a named PARAMETER can never be typed void in a
        # multi-argument C signature (only the sole, unnamed `(void)` no-
        # args marker is legal) — e.g. Bool.__init__(out self, value:
        # None). Box it the same generic way every other
        # no-runtime-representation type already is throughout this file.
        ctype = 'int64_t'
    # S4 (doc/TYPE_SOLVER.md), behind FIRE_TSOLVE_PARAMS=1 (default off): an
    # UNANNOTATED parameter the backend boxed to the word takes the solver's pointer.
    # Deliberately BEFORE the two late overrides below (the augmented-assignment rebinding and
    # the mixed-kind box): those box to `int64_t` on purpose and must still win.
    if _ann_absent(ptype):
        ctype = _solver_param_adoption(gen, pname, node, ctype)
    # A body that REBINDS the parameter with an augmented assignment
    # (`x /= 2`, `x += 0.5`) changes the value's kind, and the parameter is
    # one C variable for its whole life, so the SLOT must take that kind.
    # Without this the int64_t slot truncated the double the emitter really
    # computed (`4` where CPython prints `4.5`) — the parameter half of the
    # float augmented-assignment bug. Deliberately BEFORE the annotation
    # conflict check below: a genuine value-kind contradiction still boxes
    # to the tagged int64_t word, and the box is the broader answer.
    #
    # This applies to an ANNOTATED parameter too. `x: Int` states a static
    # type in Mojo source, but this codegen also compiles Python source
    # (`.py` filenames), where an annotation is not enforced and Python's
    # rebinding rule wins; truncating to the annotation would be a silently
    # WRONG value, which is the worst answer here. Widening the one slot is
    # the same trade `_infer_local_var_types` already makes for an annotated
    # LOCAL that an augmented assignment rebinds, and it keeps the
    # definition and every call site in agreement because both read this
    # resolver (or `_inferred_param_types`, which `module_gen`'s
    # `_gmh_reconcile_augmented_param_types` fills from the same rule).
    _aug_wide = param_aug_rebinding_ctype(gen, node, pname, ctype)
    if len(_as_str(_aug_wide)) > 0:
        ctype = _aug_wide
    # An ANNOTATED parameter whose BODY stores a value of another kind cannot
    # keep the annotation's C type for its whole life. `def f(x: str): x =
    # [x]` (Tools/c-analyzer's `normalize_selection` shape) declared the slot
    # `char *`, so the list pointer went through the string slot and every
    # later string operation read the list struct's bytes as text -- a wrong
    # value at exit 0, not a diagnostic. The tagged `int64_t` word is the
    # only single C variable that describes both values; the body's stores
    # and reads are boxed by kind (see `mixed_box_name` and
    # `boxed_param_names`). A same-kind rebinding is not this case and keeps
    # the annotation's real container/string type.
    if not _ann_absent(ptype):
        # Function-local import: `funcs_shared` is imported by the backend,
        # and a top-level edge the other way is the import cycle this file's
        # header describes. The rule itself lives in `infra_infer` so the
        # codegen's mixed-kind scans (which also run on this body) classify
        # the same annotation and the same binding the same way.
        from mojo.middle.infra_infer import param_annotation_conflicts
        if param_annotation_conflicts(gen, pname, ctype,
                                      getattr(node, 'body', None)):
            ctype = 'int64_t'
    elif not _as_str(pname).startswith('*'):
        # The UNANNOTATED twin of the rule above, and it must OVERRULE
        # whatever the resolutions above picked: there is no annotation to
        # contradict, so both sides of the comparison come from the body
        # itself — a binding to one kind beside a read as another
        # (`selected = [selected]` beside `isinstance(selected, str)`), the
        # shape the usage inference resolves to one kind (`frozenset(
        # selected)` says `MojoList *`) while the body disproves. The tagged
        # word is the same answer, and it is the LAST word so the table
        # entry, the coro registry and the default-literal refinement cannot
        # keep the kind the body disproves. Star params are the packed
        # MojoList/MojoDict slots, not words of unknown kind.
        from mojo.middle.infra_infer import untyped_param_mixed_kinds
        if untyped_param_mixed_kinds(gen, pname, getattr(node, 'body', None),
                                     getattr(node, 'param_defaults', None)):
            ctype = 'int64_t'
    conv  = (getattr(node, 'param_convs', {}) or {}).get(pname)
    # PART 6 (2026-10-23, family D piece 2): a read-only-conv SCALAR param is
    # a pointer to the CALLER's variable — the reference semantics real Mojo
    # has and this codegen erased to a by-value copy. Measured across the
    # whole stdlib sweep: exactly ONE such parameter exists — test_product's
    # local TestCopyIterator.__init__'s `ref[Self.CopyOrigin] copies: Int` —
    # and it is the counting mechanism: `Pointer(to=copies)` must point at
    # the caller's copy_a/copy_b, not the parameter's dead copy (today the
    # Observable increment lands in the dead copy and the tests read 0).
    # The gate is the general mechanism, deliberately narrow rather than a
    # blanket switch of every read-only param (~1050 `mut`/`ref` params,
    # most with erased type-param annotations like product's `IterableTypeA`,
    # where the scalar test cannot be answered safely): read-only conv AND a
    # BARE scalar annotation AND a concrete scalar ctype. The call side
    # (calls_shared._build_call_args_for_candidate) passes the address of an
    # addressable lvalue argument — or boxes an rvalue in a temp and passes
    # the temp's address, preserving today's value semantics for that arg.
    if (conv_is_read_only(conv) and isinstance(ptype, str)
            and ptype.strip() in _REF_SCALAR_ANN_SET
            and ctype in _REF_SCALAR_CSET):
        return ctype + ' *'
    # `conv_is_read_only` is the ONE definition of "immutable borrow" — it
    # covers `read`, `ref` and `imm` together (fire_compiler's `_CONV_READ_ONLY`).
    # This used to carry its own literal `('read', 'ref')` tuple, so the stdlib's
    # new `imm` convention silently lost the `const` qualification it means until
    # someone remembered to add it here. Asking the shared question is the fix;
    # adding a fourth spelling to a second hardcoded tuple would not be.
    if conv_is_read_only(conv) and gimple_ctypes.TypeLattice.is_pointer(ctype):
        # Immutable borrow of a pointer arg → const T *
        # Only add const if not already present
        if not ctype.startswith('const '):
            ctype = 'const ' + ctype
    # Span/StringSlice's `mut` comptime Bool bracket-parameter is erased by
    # _mojo_type/_resolve_type down to the fat-pointer `Span *` above, with
    # no record of what it was bound to — but the literal is still visible
    # in the raw annotation text here (e.g. "StringSlice[mut=True,...]").
    # Recorded so _lower_MemberExpr can answer `b.mut` instead of emitting
    # an invalid field access on the erased struct.
    if isinstance(ptype, str):
        m = gimple_ctypes.re.search(r'\b(?:Span|StringSlice)\[.*\bmut\s*=\s*(True|False)\b', ptype)
        if m:
            gen._span_mut_params[pname] = (m.group(1) == 'True')
    return ctype

def _resolve_import_module_qualifier(gen, mod: str) -> str:
    """Canonical module qualifier for a `from <mod> import ...` statement
    — the string _func_qualifier must use for a name that statement binds,
    so a call site and the defining module's own compile derive the
    identical qualified C symbol. Mirrors _emit_stdlib_import_externs:
    resolve a relative module ref against this file's own package, then
    module_loader.resolve_module_path + module_name_for_path. Returns ''
    when the module can't be resolved (callers then skip scope tracking
    for that import, falling back to the flat dict / existing tiers)."""
    import module_loader as _mlmod
    if gen.do_imports and gen._inline_module_qualifiers:
        inline_path = gen._submodule_source_path(mod)
        if inline_path:
            inline_key = os.path.abspath(inline_path)
            if inline_key in gen._inline_module_qualifiers:
                mod_key = mod.lstrip('.').replace('.', '_').replace('-', '_')
                # A bare relative import (`from . import x`) sanitizes to
                # the empty key -- the root compile's own module name.
                # Planting '' -> <package> there remaps every root-defined
                # function through the importing package. Never write it;
                # the empty-name reader guard is defence in depth, not
                # the invariant.
                if mod_key:
                    gen._inline_module_qualifiers[mod_key] = gen._inline_module_qualifiers[inline_key]
    path = None
    if mod.startswith('.'):
        fn = getattr(gen, '_current_filename', '') or ''
        if not fn:
            return ''
        d = os.path.dirname(os.path.abspath(fn))
        dots = len(mod) - len(mod.lstrip('.'))
        rest = mod.lstrip('.')
        for _ in range(dots - 1):
            p = os.path.dirname(d)
            if p == d:
                break
            d = p
        if rest:
            cand = os.path.join(d, *rest.split('.'), '__init__.mojo')
            if not os.path.exists(cand):
                cand = os.path.join(d, *rest.split('.')) + '.mojo'
        else:
            cand = os.path.join(d, '__init__.mojo')
        if os.path.exists(cand):
            path = cand
        if path is None:
            return ''
    else:
        # Guard first (compiled try/except is not reliable — see
        # ModuleLoader.can_resolve_module_path's docstring).
        path = None
        if _mlmod.can_resolve_module_path(mod):
            try:
                path = _mlmod.resolve_module_path(mod)
            except Exception:
                path = None
        if not path or not os.path.exists(path):
            # Not a stdlib/test module (e.g. a sibling project module,
            # `alpha_module` in a fire.py build test dir) — fall back to
            # the module string itself, matching the do_imports
            # inline-compile loop, which keys its registrations by the
            # module string.
            # The root entry module is not resolvable through module_loader
            # (it is not stdlib/test), but it is compiled under the empty
            # qualifier, so an import of it must resolve there.
            if mod and mod == getattr(gen, '_entry_module_name', ''):
                return ''
            return mod
    # The root entry module is compiled under the EMPTY qualifier even
    # though its public name (module_name_for_path) is non-empty (e.g.
    # `fire` for fire.py). An import of that same module from a sibling
    # must resolve to the same empty qualifier, or the extern is emitted
    # under `fire_...` against a definition under the bare name.
    try:
        _entry_fn = getattr(gen, '_entry_filename', '') or ''
        if _entry_fn and os.path.abspath(path) == os.path.abspath(_entry_fn):
            return ''
        _entry_mod = getattr(gen, '_entry_module_name', '') or ''
        q = _mlmod.module_name_for_path(path)
        if _entry_mod and q == _entry_mod:
            return ''
    except Exception:
        return mod
    return q or mod

def _imported_field_ctype(gen, type_ann: str) -> str:
    """Resolve an imported struct field's type to C. Compile-time string types
    are char* here (they back string fields like emission_kind) even though the
    general resolver keeps them as opaque int64_t handles elsewhere."""
    if type_ann in ('StaticString', 'StringLiteral', 'StringSlice', 'StringRef', 'String'):
        return 'char *'
    return gen._resolve_type(type_ann) if type_ann else 'int64_t'

def _ris_collect(params_by_struct: dict, fn) -> None:
    """Hoisted out of `_register_imported_structs` (module-level, not a
    nested, RECURSIVE closure mutating a captured dict) — a real
    --dump-full fire.py determinism diff showed `_register_imported_
    structs__collect (_env__collect, _t60);` on one run vs `..., 0);` (an
    extra, spurious trailing argument) on another for the IDENTICAL call
    site — the lifted-closure env for this closure's own recursive self-
    calls carried an inconsistent apparent arity, the same class of bug
    already fixed for `_locally_bound_names`'s `walk` this session (and
    with the same fix: thread the captured mutable dict as an explicit
    parameter instead)."""
    for _pn, _pt in (getattr(fn, 'params', None) or []):
        b = _ris_base(_pt)
        if b:
            params_by_struct.setdefault(b, set()).add(
                gimple_ctypes._strip_mojo_param_modifiers(_pn.lstrip('*')))
    # Nested `def`s (e.g. a raises-helper closure declared inside a
    # test function, typed on an imported struct) live inside the
    # enclosing statement's body/orelse/handler blocks, not at
    # top-level — walk those too (iteratively: a nested generator
    # calling itself doesn't survive self-host closure-lifting) so
    # their typed params count too.
    _worklist = [getattr(fn, 'body', None)]
    while _worklist:
        _blk = _worklist.pop()
        for _st in (_blk or []):
            if isinstance(_st, gimple_ctypes.FunctionDef):
                _ris_collect(params_by_struct, _st)
            for _attr in ('body', 'orelse', 'finally_body'):
                _sub = getattr(_st, _attr, None)
                if isinstance(_sub, list):
                    _worklist.append(_sub)
            _handlers = getattr(_st, 'handlers', None)
            if isinstance(_handlers, list):
                for _h in _handlers:
                    _hb = getattr(_h, 'body', None)
                    if isinstance(_hb, list):
                        _worklist.append(_hb)

def _find_imported_struct(gen, module: str, name: str):
    """The StructDef for `name` defined directly in `module`'s source, or None."""
    _path, _src, mod = gen._parsed_import(module)
    if mod is None:
        return None
    for s in mod:
        if isinstance(s, gimple_ctypes.StructDef) and s.name == name:
            return s
    return None

def _resolved_export_entry(gen, module: str, name: str, info):
    """`info` (one `module_loader` export-table entry) upgraded to the
    DEFINING module's own parsed signature when the scan's is lossy.

    `module_loader`'s export table is a TEXT scan: for an unannotated
    `def tri(x)` it emits `int64_t tri (void)` — no parameters — because it
    reads signatures off the text rather than off the parse tree. That is
    survivable while a sibling import is inlined into the SAME translation
    unit: the definition itself carries the true prototype, and the extern
    preamble deliberately skips any symbol this TU defines. But the
    re-export path RE-EMITS the entry for a symbol this TU does NOT define,
    so the lossy prototype became the only declaration in the file:

        too many arguments to function 'sub_tri_9f63a2'; expected 0, have 1

    Rebuild it from the parsed FunctionDef — the same resolver the
    definition side itself uses, so the two agree — and keep the scan's
    return type when the def carries no annotation, since an absent
    annotation means int64_t everywhere else in this path too.

    Returns `info` unchanged when it is not a dict with a signature, or the
    module's own source has no such top-level FunctionDef (nothing better to
    say). Only the re-export callers use this; the ordinary
    already-resolved import is left exactly as it was.
    """
    if not isinstance(info, dict) or not info.get('signature'):
        return info
    _fn = None
    try:
        for _fs in (gen._parsed_import(module)[2] or []):
            if isinstance(_fs, gimple_ctypes.FunctionDef) and _fs.name == name:
                _fn = _fs
                break
    except Exception:
        _fn = None
    if _fn is None:
        return info
    _ret = _as_str(info.get('c_return_type') or 'int64_t')
    if _fn.return_type:
        # The definer's own answer (see annotated_return_ctype).
        _ret = annotated_return_ctype(gen, _fn)
    # The DEFINER's parameter types, not the importer's resolver's: a parameter typed with a class
    # of `module` that this unit never imported would otherwise be the `int64_t` word, and the
    # overload suffix (a hash of this list) would name a symbol the definer does not define.
    _pts = _home_signature_ctypes(gen, module, _fn)
    _cparams = []
    for _i, _cpt in enumerate(_pts):
        _pn = (_fn.params or [])[_i][0] if _i < len(_fn.params or []) else ''
        _cparams.append(_cpt + ' ' + _as_str(_pn).lstrip('*'))
    _out = dict(info)
    _out['c_return_type'] = _ret
    _out['c_parameters'] = _cparams
    _out['signature'] = (_ret + ' ' + _as_str(name) + ' ('
                         + (', '.join(_cparams) or 'void') + ')')
    # Store the original function params AND the FunctionDef node so
    # register_imported_symbol can compute the correct sentinel form ('...')
    # for func_param_types, instead of using the concrete emitted form
    # (MojoList *). The node is needed by _signature_ctypes for self-param
    # handling and other context.
    _out['fn_params'] = _fn.params
    _out['fn_node'] = _fn
    # WHETHER `_ret` was measured or defaulted, because a consumer must be able
    # to tell. An unannotated `def make(n): return Thing(n)` has no annotation
    # for `_resolve_type` to read, so `_ret` is the `int64_t` fallback and the
    # DEFINING module's own emission recorded the truth (`Thing *`, from the
    # `return` statement's own type) under the mangled name. A default is not
    # evidence, and `register_imported_symbol` must not let one overwrite a
    # measurement -- see its own comment and the bug doc named there.
    _out['c_return_type_is_default'] = not _fn.return_type
    return _out

def record_annotated_tuple_slots(gen, key: str, ann) -> None:
    """Record the per-slot C types a `-> tuple[A, B, ...]` annotation states,
    under the callee key a call site can name (`f`, `Struct_method`).

    `_return_slot_types` is filled from a body's own `return a, b` literal,
    which is both too late (a caller emitted before the callee sees nothing)
    and absent for a body that returns another call's tuple (`return
    ginf.lower_expr(self, node)` -- which is exactly how `GimpleGen.lower_expr`
    returns). The ANNOTATION is the declaration of the same fact and is
    known at signature time. Only the ARITY and per-slot types are taken;
    a bare `tuple`, a variadic `tuple[X, ...]` or an unparseable annotation
    records nothing. Kept in its own table rather than merged into
    `_return_slot_types` so the body-derived record, which every tuple
    unpack already reads, keeps meaning exactly what it meant."""
    a = _as_str(ann).strip() if ann is not None else ''
    if gimple_ctypes.TypeLattice.is_c_int(a):
        gen._return_ann_int_keys.add(key)
    slots = _annotated_tuple_slot_types(gen, a)
    if slots is not None:
        gen._return_ann_slot_types[key] = slots
        return
    # `-> list[tuple[A, B, ...]]`: the RETURNED value is a list whose every
    # element is a row with those slots. The row's per-slot types go in their
    # own table, not `_return_ann_slot_types` above, because a tuple's own
    # slots (read by `a, b = f()`) and a list's row slots (read by
    # `for a, b in f()`) are different facts about the same callee.
    lb = a.find('[')
    if lb <= 0 or not a.endswith(']') or _as_str(a[:lb]).strip() not in ('list', 'List'):
        return
    row = _annotated_tuple_slot_types(gen, a[lb + 1:-1].strip())
    if row is not None:
        gen._return_ann_row_slot_types[key] = row


def _annotated_tuple_slot_types(gen, a: str):
    """The per-slot C types of a `tuple[A, B, ...]` annotation text `a`, or
    None when `a` is not such a tuple, is bare, or is variadic."""
    lb = a.find('[')
    if lb <= 0 or not a.endswith(']'):
        return None
    head = a[:lb].strip()
    if head not in ('tuple', 'Tuple'):
        return None
    parts = split_top_level_commas(a[lb + 1:-1])
    slots: list = []
    for p in parts:
        ps = _as_str(p).strip()
        if ps == '' or ps == '...':
            return None
        slots.append(gen._resolve_type(ps))
    return slots if len(slots) > 0 else None


def register_imported_symbol(gen, name: str, info: dict,
                             original_name: str = None,
                             write_param_types: bool = True) -> None:
    """The three table writes an IMPORTED free function needs, in one place.

    `imported_symbols[name]` is what every downstream consumer reads --
    `_func_mangleable` (a name with a `signature` there IS mangleable),
    `_func_csym` (which reads `original_name` for an alias), and the re-export
    extern block -- and `func_return_types` / `func_param_types` are what the
    call site's own emission reads. An entry that is missing from one and
    present in the other is exactly the half-registered state this function
    exists to prevent, and there are TWO import spellings that can produce
    one: `_register_link_imports`' `from X import Y` and the bare-`import`
    module-qualified call site in `emit_methods._lower_method_call`.
    Both spellings' gaps were closed 2026-10-02; the regression is
    `test_link_mode.py`'s
    `test_bare_import_sibling_function_call_through_module`.

    `write_param_types=False` keeps `func_param_types` untouched while still
    recording the entry. That is `_register_sym`'s rule for a module whose
    definition THIS compile will emit anyway: the definition's own signature
    is authoritative, and a second, differently-keyed entry here is what a
    stale cross-module hint reads instead.

    `original_name` is recorded ONLY for a genuine alias. For an unaliased
    import it equals `name`, and storing it makes `_func_csym` read it back
    (MojoDict get -> int64_t, then a POINTER `!=` against the bare name that
    is always true self-hosted) take its alias branch and emit
    `_safe_name(<erased ptr>)` -- a decimal-address guard name, different
    every run.
    """
    _sk = _as_str(name)
    _info = _as_dict(dict(info or {}))
    _orig = _as_str(original_name) if original_name is not None else None
    if not _orig or _orig == _sk:
        _info.pop('original_name', None)
    else:
        _info['original_name'] = _orig
    _as_dict(gen.imported_symbols)[_sk] = _info
    # `func_return_types` is the CALL SITE's answer, and the defining module's
    # own emission has usually already recorded a MEASURED one under the
    # mangled name (and propagated it here). So a `c_return_type` that
    # `_resolved_export_entry` marked as its own `int64_t` fallback is
    # recorded in `imported_symbols` -- where `_func_mangleable` and
    # `_func_csym` want it -- and NOT written over that measurement.
    #
    # Without the guard: `import lm.mid` + `lm.mid.make(7)`, where
    # `def make(n): return Thing(n)` is UNANNOTATED. The entry's default
    # `int64_t` reached `func_return_types['make']`, the call site minted
    # `int64_t _t2` for a `Thing *` return, and gcc rejected the whole
    # translation unit:
    #
    #   lm/main.py:4:7: error: assignment to 'int64_t' from 'Thing *'
    #   makes integer from pointer without a cast
    #
    # measured, and it is the shape `test_link_mode.py`'s
    # `test_transitive_struct_method_is_not_variadic_stubbed` and
    # `test_unannotated_param_with_disagreeing_call_sites` build. Found while
    # merging the ten bugs4 branches: bugs4-1 added this registration (for a
    # DIFFERENT bug -- a bare `import <sibling>` recorded no member, so the
    # re-dispatched bare call found nothing and emitted a weak 0-returning
    # stub), and master, which had no such registration, was green.
    _c_ret = _info.get('c_return_type')
    # A `global_var` export is a module-level VARIABLE (`_SIGNED: dict = {..}`
    # in generated_dispatch.py), not a function. Its `c_return_type` is the
    # global's C type, and recording it here as a FUNCTION return type made
    # `calls_shared._callable_value_symbol` answer "a function value" for every
    # alias of it: `class TypeLattice: _FLOAT = _GD_FLOAT` emitted a
    # file-scope `static void * _funcptr__FLOAT = (void *)_FLOAT;` in the
    # whole-closure translation unit, where `_FLOAT` is not declared
    # ("'_FLOAT' undeclared here", the three group D gcc errors). The global
    # itself is typed through `imported_symbols` / `_global_var_types`, which
    # this guard leaves alone.
    if _info.get('kind') == 'global_var':
        _c_ret = None
    if _c_ret and not _info.get('c_return_type_is_default'):
        if isinstance(_c_ret, str) and _c_ret.startswith('MojoTuple_'):
            # Part 4 (measured 2026-10-21 integration, `split`'s
            # `-> Tuple[String, String]`): the export scan's `c_return_type`
            # resolves a `Tuple[...]` RETURN annotation to the synthesized
            # by-value struct, but the defining unit makes the body-sensitive
            # decision (a body that builds the tuple as a RUNTIME list-backed
            # literal returns `MojoList *`) and its answer — when this unit
            # publishes it — wins via the home store. This bare-slot write
            # runs at import-registration time, before any defining unit has
            # compiled, so the home store usually misses; `MojoList *` is the
            # only shape a runtime tuple literal has, so it is the honest
            # fallback. Left unguarded, this write put the struct name in the
            # bare slot with "measured" authority, and `_func_csym`'s
            # bare-slot fallback then copied it to the mangled key and every
            # import-extern path emitted an `extern MojoTuple_...` for a
            # definition whose prototype is `MojoList *` (the `test/os/path`
            # C files' 7-file C->E regression in the part 4 A/B).
            _home_ret = gen._func_return_type_for_call(_sk, None)
            if not (_home_ret and _home_ret.startswith('MojoTuple_')):
                _c_ret = _home_ret if _home_ret else 'MojoList *'
        _c_ret = _upgrade_home_struct_return(gen, _as_str(_info.get('module') or ''),
                                             _as_str(name), _c_ret)
        gen.func_return_types[_sk] = _c_ret
    _c_params = _info.get('c_parameters')
    if write_param_types:
        # Prefer the sentinel form ('...') for varargs functions so call sites
        # pack arguments correctly. If fn_params is available (from
        # _resolved_export_entry), use it to compute the signature with the
        # sentinel. Otherwise fall back to c_parameters (for non-inlined imports
        # where the text scan doesn't provide fn_params).
        _fn_params = _info.get('fn_params')
        _fn_node = _info.get('fn_node')
        if _fn_params is not None:
            _home_mod = _as_str(_info.get('module') or '')
            # S4: this registration is an importer-side snapshot of the DEFINER's signature, so it
            # names the definer's file for the solver and applies the definer's own boxed set (the
            # same two things `_home_signature_ctypes` does), or it adopted `MojoList *` where the
            # definition keeps the tagged word. The boxed-set seed closes the solver's EXCLUSION
            # side; the POSITIVE side gets the same gate `_home_signature_ctypes` applies — an
            # EXTERNAL definer's compile had no solver, so this gen's adoption would refine
            # parameters the definition never saw (the dylib-client/definer symbol divergence).
            _reg_tok = None
            _reg_name = _as_str(getattr(_fn_node, 'name', '') or '')
            _reg_gate_prev = getattr(gen, '_tsolve_snapshot_gate', False)
            _reg_gate = False
            if _home_mod and _fn_node is not None:
                gen._tsolve_param_path = _as_str(gen._parsed_import(_home_mod)[0] or '')
                _reg_tok = _seed_home_boxed_params(gen, _fn_node, _reg_name)
                _reg_gate = not _definer_in_this_tu(gen, _home_mod)
                if _reg_gate:
                    gen._tsolve_snapshot_gate = True
            try:
                _sentinel_pts = gen._signature_ctypes(_fn_params, _fn_node, sentinel='...')
            finally:
                if _home_mod and _fn_node is not None:
                    gen._tsolve_snapshot_gate = _reg_gate_prev
                    _restore_home_boxed_params(gen, _reg_name, _reg_tok)
                    gen._tsolve_param_path = ''
            if _home_mod:
                # A class of the DEFINER's module this unit never imported must not fall to the
                # `int64_t` word, or the overload suffix names a symbol the definer does not
                # define.
                _sentinel_pts = _upgrade_home_struct_params(gen, _home_mod, _fn_params, _sentinel_pts)
            gen.func_param_types[_sk] = [
                gimple_ctypes.c_client_callable_ctype(t) for t in _sentinel_pts
            ]
        elif _c_params is not None:
            gen.func_param_types[_sk] = [
                (' '.join(cp.split()[:-1]) if len(cp.split()) > 1 else cp)
                for cp in (_c_params or [])
            ]
    # The int-default kind-tested parameters (`lineno=0` validated by
    # `isinstance(lineno, int)` in the definer): the definer's TU holds such
    # a parameter as the tagged word, so THIS TU's call -- bare from-import
    # name and module-qualified C symbol alike, both of which register
    # through here -- must box an integer argument and the omitted
    # default's pad as a kind-'v' box, or the bare 0 word reaches the
    # definer's own kind test as None and its validation rejects its own
    # default. Recorded under the name (or symbol) the call is emitted
    # with; without these rows `_box_param_call_args` sees an ordinary
    # callee. Scoped to this one evidence class off the definer's parsed
    # FunctionDef (`fn_node`, when the export scan carried one); the
    # definer's other tagged parameters keep their existing cross-TU
    # answers. Local import: infra_infer reads this module at its use sites.
    _fn_node = _info.get('fn_node')
    if _fn_node is not None and _info.get('kind') != 'global_var':
        try:
            import mojo.middle.infra_infer as _ginf
            _int_tested = _ginf.param_default_int_tested_names(
                gen, _fn_node, _sk)
            _none_tested = _ginf.param_none_test_names(gen, _fn_node)
            _none_box = _ginf.param_none_box_names(gen, _fn_node)
        except Exception:
            _int_tested = set()
            _none_tested = set()
            _none_box = set()
        # A parameter that holds ints and floats receives a float as its box, as in the
        # definer's own calls; an int stays the plain word, so it is not a kind test's.
        _numbers: set = number_params(_fn_node)
        if _numbers:
            gen._number_words = True
            _nbt = getattr(gen, '_param_box_names', None)
            _nbd = getattr(gen, '_param_box_defaults', None)
            if _nbt is not None and _nbd is not None:
                _as_dict(_nbt).setdefault(_sk, set()).update(_numbers)
                _as_dict(_nbd).setdefault(_sk, {}).update(
                    _ginf.param_tagged_defaults(_fn_node, _numbers))
        if _int_tested:
            for _tbl_name in ('_param_box_names', '_param_kind_names'):
                _tbl = getattr(gen, _tbl_name, None)
                if _tbl is not None:
                    _as_dict(_tbl).setdefault(_sk, set()).update(_int_tested)
            _dbt = getattr(gen, '_param_box_defaults', None)
            if _dbt is not None:
                _as_dict(_dbt).setdefault(_sk, {}).update(
                    _ginf.param_tagged_defaults(_fn_node, _int_tested))
        # Imported callee parameters that TEST against None (`param_none_test_names`):
        # the definer holds them as the tagged word so `v is None` tells None apart
        # from 0. The importer must box a None (and other) argument the same way.
        # Preserve the reference-word exception: `param_none_test_names` already
        # excludes parameters used as a reference (attribute/subscript/for).
        if _none_tested:
            _nbt2 = getattr(gen, '_param_box_names', None)
            if _nbt2 is not None:
                _as_dict(_nbt2).setdefault(_sk, set()).update(_none_tested)
            _ntt2 = getattr(gen, '_param_none_test_names', None)
            if _ntt2 is not None:
                _as_dict(_ntt2).setdefault(_sk, set()).update(_none_tested)
            _dbt2 = getattr(gen, '_param_box_defaults', None)
            if _dbt2 is not None:
                _as_dict(_dbt2).setdefault(_sk, {}).update(
                    _ginf.param_tagged_defaults(_fn_node, _none_tested))
            try:
                _ginf.record_none_defaults(gen, _sk, _fn_node,
                                          _ginf.param_tagged_defaults(
                                              _fn_node, _none_tested))
            except Exception:
                pass
        # Every unannotated non-reference parameter also takes a literal None
        # as the shared None BOX (param_none_box_names): the body prints or
        # consumes the word even when it never tests `is None`, and unboxing
        # the literal to the bare 0 erased None (`show_pair(None, 0)` printed
        # `0` for the None argument). These names only join the None-box table
        # (`_param_none_test_names`), not the full boxed set, so non-None
        # arguments keep the word they already had.
        if _none_box:
            _ntt3 = getattr(gen, '_param_none_test_names', None)
            if _ntt3 is not None:
                _as_dict(_ntt3).setdefault(_sk, set()).update(_none_box)
        # The `_func_param_names` slot alignment for an imported bare
            # name is recorded by module_gen's `_gmh_record_param_box_names`
            # sweep (this registration can run before that table exists on
            # this gen); the module-qualified symbol's row is written by
            # `register_module_member_value` below.


def register_module_member_function(gen, module_name: str, member_name: str,
                                    sub_ref=None):
    """Record `<module_name>.<member_name>` as an imported top-level FUNCTION
    of the module a bare `import M as module_name` alias names, so a use site
    resolves to that definition's real mangled symbol.

    This is the module-qualified CALL writer (`m.f(...)`, `_lower_method_call`'s
    two branches, which re-dispatch on the bare name). The module-qualified
    VALUE (`x = m.f`) does NOT use it: that form is answered by
    `register_module_member_value`, keyed by the module-qualified C symbol, so
    a same-named class or local def of the importer cannot shadow it. The
    value form used to be answered from `func_return_types` alone, and that
    table only carries THIS module's own defs plus the defs of modules a
    whole-program INLINE compile pulled in. The per-file (`do_imports=False`) path the bootstrap
    dumps use inlines nothing, so `f = _fc._as_comptimevar_node` missed the
    branch and fell through to the generic dynamic-dispatch fallback — a
    `_mojo_dispatch_getattr(NULL, "_as_comptimevar_node")` on the module
    marker, which is a fatal `AttributeError: _as_comptimevar_node` the
    instant the statement runs, at compile time of every later file.

    Three steps, and all are required:

    1. Resolve through re-exports: `_find_symbol_home_module` answers the
       module that DEFINES the name (`emit_resolve` re-exports a sibling's
       helpers), because the mangled symbol is qualified by the DEFINER.
    2. `_note_own_func_home` pins that home for `_func_qualifier`, which
       matters when the definer is compiled later in an import cycle.
    3. Register the MEMBER itself. A bare `import X as alias` records the
       MODULE in `imported_symbols`, never its members, and `_func_csym`/
       `_func_mangleable` key off the SYMBOL's own entry — without it the
       use site emits `_funcptr_<unqualified name>`, or a weak
       "unavailable in compiled mode" stub, and links to nothing.

    Registration happens ONLY when nothing registered the name already: an
    import this compile resolved properly (`_emit_stdlib_import_externs`, a
    `from X import Y`) has the DEFINING module's own signature, and
    overwriting it with a locally rebuilt one was measured to produce
    `non-trivial conversion in 'function_decl'`.

    Returns `(sub_ref, raw_export_entry)`: the module ref the alias names
    after re-export hops, and the scan's (un-upgraded) entry when the member
    was not registered yet AND that module exports it, else None.
    """
    if sub_ref is None:
        _info = (getattr(gen, 'imported_symbols', None) or {}).get(module_name)
        sub_ref = ((_info.get('module') if isinstance(_info, dict) else None)
                   or module_name)
    # A MISS is answered from a per-gen cache: every module-alias attribute
    # read that is not a function (`re.X`, `json.Y`, a constant the earlier
    # branches did not special-case) would otherwise re-read and re-scan the
    # aliased module's whole source on every use site. Keyed as one string, not
    # a tuple: on the self-hosted path a tuple key hashes by ADDRESS.
    _misses = getattr(gen, '_module_member_fn_misses', None)
    if _misses is None:
        _misses = {}
        gen._module_member_fn_misses = _misses
    _miss_key = module_name + '.' + member_name
    if _miss_key in _misses:
        # `_as_str`: a dict VALUE read back on the self-hosted path is
        # int64_t, and this return value is a module ref every caller uses as
        # a string (the same reason `_as_str` guards every other dict read in
        # this file).
        return _as_str(_misses[_miss_key]), None
    # The DEFINER and the name it knows the member by, from ONE walk. A
    # re-export that RENAMES (`from impl import double_it as dt`) binds `dt`
    # only in the re-exporting namespace; `impl` exports `double_it`, and
    # the export lookup below — and the mangled symbol `_func_csym` builds
    # from the registered entry — are keyed on the DEFINER's spelling.
    # `_find_symbol_home_pair` answers both halves from the same hop walk the module-only
    # question uses, so the two cannot drift.
    _def_name = member_name
    _defining = None
    try:
        _home = _find_symbol_home_pair(gen, sub_ref, member_name, 'fn')
    except Exception:
        _home = None
    if _home:
        _home_mod = _as_str(_home[0])
        _home_name = _as_str(_home[1])
        if _home_mod:
            _defining = _home_mod
        if _home_name:
            _def_name = _home_name
    if _defining and _defining != sub_ref:
        sub_ref = _defining
    try:
        gen._note_own_func_home(member_name, sub_ref, record_scope=False)
    except Exception:
        pass
    if member_name in (getattr(gen, 'imported_symbols', None) or {}):
        return sub_ref, None
    try:
        _exps, _qual = gen._local_sibling_module_exports(sub_ref)
    except Exception:
        _exps, _qual = None, None
    _raw = (_exps or {}).get(_def_name)
    if _raw:
        _entry = gen._resolved_export_entry(sub_ref, _def_name, _raw)
        if _entry:
            _entry = dict(_entry)
            _entry['module'] = sub_ref
            gen._register_imported_symbol(member_name, _entry, _def_name,
                                          write_param_types=True)
    else:
        _misses[_miss_key] = sub_ref
    return sub_ref, _raw


def py_class_init_fields(sdef) -> list | None:
    """The complete field list of a Python class whose layout is fully stated by
    annotated stores in its `__init__`, as `VarDecl`s in layout order, else None.

    An importer in a separate compile gets a FRESH parse of the class, whose
    `fields` list is empty: the definer fills it in during its own compile
    (`self.x: T = v` -> a typed slot), and only a whole-closure compile shares that
    object. A struct pointer reads its fields by offset, so a PARTIAL field list would
    read the wrong memory; the answer is therefore all or nothing. It is all when the
    class has no base, an `__init__`, and every `self.<name>` store in any of its
    methods names a field that `__init__` stores with an annotation. Anything else is
    None, and the importer treats the class as opaque (dynamic attribute dispatch)."""
    if getattr(sdef, 'bases', None):
        return None
    _init = None
    for _m in sdef.methods:
        if _as_str(_m.name) == '__init__':
            _init = _m
    if _init is None:
        return None
    _order: list = []
    _anns: dict = {}
    _init_nodes: list = []
    gimple_exprtypes._walk_ast_into(_init.body, _init_nodes)
    for _st in _init_nodes:
        if isinstance(_st, AssignStmt) and isinstance(_st.target, MemberExpr) \
                and isinstance(_st.target.obj, IdentExpr) and _st.target.obj.name == 'self':
            _fname = _as_str(_st.target.member)
            _ann = _st.type_ann
            if _ann is not None and isinstance(_ann, str) and _fname not in _anns:
                _anns[_fname] = _ann
                _order.append(_fname)
    for _m in sdef.methods:
        _mnodes: list = []
        gimple_exprtypes._walk_ast_into(_m.body, _mnodes)
        for _st in _mnodes:
            if isinstance(_st, AssignStmt) and isinstance(_st.target, MemberExpr) \
                    and isinstance(_st.target.obj, IdentExpr) \
                    and _st.target.obj.name == 'self' \
                    and _as_str(_st.target.member) not in _anns:
                return None
            # `self.a, self.b = ...` states no type: the layout is the definer's alone.
            _untyped = None
            if isinstance(_st, MultiAssignStmt):
                _untyped = _st.targets
            elif isinstance(_st, AssignStmt) and isinstance(_st.target, TupleExpr):
                _untyped = _st.target
            if _untyped is not None:
                _tg_nodes: list = []
                gimple_exprtypes._walk_ast_into(_untyped, _tg_nodes)
                for _tg in _tg_nodes:
                    if isinstance(_tg, MemberExpr) and isinstance(_tg.obj, IdentExpr) \
                            and _tg.obj.name == 'self' and _as_str(_tg.member) not in _anns:
                        return None
    return [VarDecl(name=_n, type_ann=_anns[_n], value=None) for _n in _order]


def py_layout_is_stated(sdef, names: list) -> bool:
    """Does `names`, the fields an importer read off the class `sdef`, name every attribute
    its methods store on `self`? If not, the definer's struct is larger than the importer's
    typedef, and only the definer can allocate one."""
    if getattr(sdef, 'bases', None):
        return False
    for _m in sdef.methods:
        _body_nodes: list = []
        gimple_exprtypes._walk_ast_into(_m.body, _body_nodes)
        for _st in _body_nodes:
            _tgts: list = []
            if isinstance(_st, (AssignStmt, AugAssignStmt)):
                gimple_exprtypes._walk_ast_into(_st.target, _tgts)
            elif isinstance(_st, MultiAssignStmt):
                gimple_exprtypes._walk_ast_into(_st.targets, _tgts)
            for _tg in _tgts:
                if isinstance(_tg, MemberExpr) and isinstance(_tg.obj, IdentExpr) \
                        and _tg.obj.name == 'self' and _as_str(_tg.member) not in names:
                    return False
    return True


def dataclass_defaults(sdef) -> list:
    """`[(field, kind, value, plain)]` for the fields of the `@dataclass` `sdef` (merged with its
    bases, an override last) that state a default. The kinds:

      * 'value': an expression of constants, the same whenever it is evaluated;
      * 'list' / 'dict' / 'set': `field(default_factory=...)`, a new container each time;
      * 'make': any other `default_factory`; the value is the name of the method that stores
        what it returns (`ast_rewriter.add_factory_methods`);
      * 'class': anything else. It was evaluated once, by the class statement, and only the
        class attribute of the defining unit holds the result.

    `plain` is False when the value was written `field(default=value)`: the class attribute
    was then declared from the `field` call and holds nothing."""
    rows: list = []
    names: list = []
    if not ast_rewriter._struct_is_dataclass(sdef):
        return rows
    for _f in (sdef.fields or []):
        if isinstance(_f, AssignStmt) and isinstance(_f.target, IdentExpr):
            _name = _as_str(_f.target.name)
        elif isinstance(_f, VarDecl):
            _name = _as_str(_f.name)
        else:
            continue
        _ann = _as_str(_f.type_ann) if _f.type_ann else ''
        if not _ann or 'ClassVar' in _ann or 'InitVar' in _ann:
            continue
        _kind = ''
        _value = _f.value
        _res = ast_rewriter._field_call_default(_value)
        if _res is not None:
            _kind = _as_str(_res[0])
            _value = ast_rewriter.factory_method_name(_name) if _kind == 'make' else _res[1]
        elif _value is None and isinstance(_f, AssignStmt):
            # A desugared `default_factory` (`ast_rewriter.desugar_field_defaults`).
            for _c in ('list', 'dict', 'set'):
                if _ann.lower().startswith(_c):
                    _kind = _c
        if _kind == '' or _kind == 'value':
            if _value is None:
                _kind = ''
            else:
                _kind = 'value' if _is_constant_expr(_value) else 'class'
        if _name in names:
            rows[names.index(_name)] = (_name, _kind, _value, _res is None)
        else:
            names.append(_name)
            rows.append((_name, _kind, _value, _res is None))
    return [_r for _r in rows if _r[1] != '']


def class_method_def(gen, struct_name: str, method: str):
    """The FunctionDef of `method` in the class this unit knows as `struct_name`, or in the
    nearest base that has one, or None."""
    seen: list = []
    todo: list = [struct_name]
    while todo:
        name: str = _as_str(todo.pop(0))
        if name in seen:
            continue
        seen.append(name)
        if name in gen._imported_dataclass_defs:
            sdef = gen._imported_dataclass_defs[name]
        else:
            sdef = (gen._struct_name_owner or {}).get(name)
        if sdef is not None:
            for m in sdef.methods:
                if _as_str(m.name) == method:
                    return m
        if name in gen._struct_bases:
            for b in gen._struct_bases[name]:
                todo.append(_as_str(b))
    return None


def in_library_dylib(path) -> bool:
    """Does the Python file at `path` ship in a library dylib, as an object of its own?
    Such a module keeps the code it has always had: no method that
    `ast_rewriter.add_factory_methods` writes, and no `__post_init__` call."""
    if not path or not _as_str(path).endswith('.py'):
        return False
    import build_stdlib_dylib
    return build_stdlib_dylib._is_library_member(_as_str(path))


def has_post_init(gen, struct_name: str) -> bool:
    """Has the dataclass `struct_name` a `__post_init__` whose parameters match?
    `__post_init__(self)` when the class has no `InitVar`, or
    `__post_init__(self, *initvars)` taking one parameter per `InitVar` in
    declaration order."""
    m = class_method_def(gen, struct_name, '__post_init__')
    if m is None or in_library_dylib(gen._current_filename):
        return False
    fn: FunctionDef = _as_funcdef_node(m)
    sdef = dataclass_def(gen, struct_name)
    n_initvar = len(ast_rewriter.dataclass_initvars(sdef)) if sdef is not None else 0
    return len(fn.params) == 1 + n_initvar


def returns_number(fn) -> bool:
    """Is `fn` declared to return an int at one time and a float at another? A generator's
    result is its handle, whatever the annotation says."""
    f: FunctionDef = _as_funcdef_node(fn)
    return (gimple_ctypes.is_number_union(f.return_type) and not f.is_generator
            and not f.is_async)


def number_params(fn) -> set:
    """The parameters of `fn` that take an int in one call and a float in another."""
    out: set = set()
    if fn.is_generator or fn.is_async:
        return out
    for p in fn.params or []:
        if len(p) > 1 and gimple_ctypes.is_number_union(p[1]):
            out.add(_as_str(p[0]))
    return out


def number_field(gen, struct_name: str, field: str) -> bool:
    """Does `struct_name.field` hold an int, or None, at one time and a float at another?

    Decided by the class source (`self.<field>: int | float = ...`, written there by
    `cross_module.type_module` or by the programmer) and, for a field no method of the class
    stores, by the number slots themselves; so the definer, an importer and a subclass
    answer the same. A field declared in the class body (a dataclass's) is one by its
    declaration (`x: float | None`)."""
    if gen._closure_number_slots and _cross_module.field_slot_kind(
            gen._closure_number_slots, gen._struct_bases, struct_name, field) == 'num':
        return True
    seen: list = []
    todo: list = [struct_name]
    while todo:
        name: str = _as_str(todo.pop())
        if name in seen:
            continue
        seen.append(name)
        if (name + '\x1f' + field) in _number_fields_of(gen, name):
            gen._number_words = True
            return True
        if name in gen._struct_bases:
            for b in gen._struct_bases[name]:
                todo.append(_as_str(b))
    return False


def number_member_everywhere(gen, member: str) -> bool:
    """Is `member` a field that holds ints and floats in every class that has one of that
    name? Then a read of it from a value of unknown class is a tagged word."""
    if not gen._number_words:
        return False
    found = False
    for sn in gen.struct_field_types:
        if member in gen.struct_field_types[sn]:
            if not number_field(gen, _as_str(sn), member):
                return False
            found = True
    return found or _cross_module.number_member(gen._closure_number_slots, member)


def _class_field_name(d) -> str:
    """The name a class-body declaration (`x: T` or `x: T = v`) declares, or ''."""
    if isinstance(d, VarDecl):
        return _as_str(d.name)
    if isinstance(d, AssignStmt) and isinstance(d.target, IdentExpr):
        return _as_str(d.target.name)
    return ''


def _number_fields_of(gen, name: str) -> dict:
    """{class SEP field: 1} of the number fields the body of class `name` declares, for every
    class asked about so far."""
    cache: dict = gen._number_field_cache
    if name in cache:
        return cache
    if name in gen._imported_dataclass_defs:
        sdef = gen._imported_dataclass_defs[name]
    else:
        sdef = (gen._struct_name_owner or {}).get(name)
    if sdef is None:
        return cache            # not registered yet: ask again
    cache[name] = 1
    for d in sdef.fields:
        if isinstance(d, (VarDecl, AssignStmt)) and gimple_ctypes.is_boxed_number_ann(d.type_ann):
            cache[name + '\x1f' + _class_field_name(d)] = 1
    for m in sdef.methods:
        fn: FunctionDef = _as_funcdef_node(m)
        _num_nodes: list = []
        gimple_exprtypes._walk_ast_into(fn.body, _num_nodes)
        for n in _num_nodes:
            if (isinstance(n, AssignStmt) and isinstance(n.target, MemberExpr)
                    and isinstance(n.target.obj, IdentExpr) and _as_str(n.target.obj.name) == 'self'
                    and gimple_ctypes.is_number_union(n.type_ann)):
                cache[name + '\x1f' + _as_str(n.target.member)] = 1
    return cache


def dataclass_def(gen, struct_name: str):
    """The StructDef of the `@dataclass` this unit knows as `struct_name`, or None."""
    if struct_name in gen._imported_dataclass_defs:
        return gen._imported_dataclass_defs[struct_name]
    _sd = (gen._struct_name_owner or {}).get(struct_name)
    if _sd is not None and ast_rewriter._struct_is_dataclass(_sd):
        return _sd
    return None


# Scalar annotation words that mark a field as a box.
_SCALAR_ANN_WORDS = frozenset(('int', 'bool', 'float', 'object', 'Any', 'Int', 'Bool'))

def dataclass_none_kind(gen, struct_name: str, field: str) -> str:
    """How the dataclass field `field` with the default `None` holds it, from the class source
    alone, so that every unit that reads the field answers the same:

      * 'box': the slot is a word that can also be a number (`int | None`, `object`): `None`
        is the shared box, or it would be the integer 0;
      * 'null': the slot holds a reference, and `None` is 0;
      * '': no such default, or a slot (`double`) that has no None."""
    sdef = dataclass_def(gen, struct_name)
    if sdef is None:
        return ''
    for _r in dataclass_defaults(sdef):
        if _r[0] != field:
            continue
        if not (_r[1] == 'value' and _is_none_value(_r[2])):
            return ''
        _ct = _as_str(gen.struct_field_types.get(struct_name, {}).get(field) or '')
        if gimple_ctypes.TypeLattice.ends_in_star(_ct):
            return 'null'
        if not gimple_ctypes.TypeLattice.is_word(_ct):
            return ''
        for _f in sdef.fields:
            if isinstance(_f, AssignStmt) and isinstance(_f.target, IdentExpr) \
                    and _as_str(_f.target.name) == field:
                for _w in re.split(r'[^A-Za-z0-9_]+', _as_str(_f.type_ann or '')):
                    if _w in _SCALAR_ANN_WORDS:
                        return 'box'
        return 'null'
    return ''


def _is_none_value(node) -> bool:
    return isinstance(node, NoneLiteral) or (
        isinstance(node, IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(_as_str(node.name)))


def dataclass_default_text(gen, struct_name: str, field: str, value) -> str:
    """The C value `_init_<S>` stores for a number, bool or None default, or ''."""
    if _is_none_value(value):
        return 'mojo_box_none ()' if dataclass_none_kind(gen, struct_name, field) == 'box' else ''
    _ct = _as_str(gen.struct_field_types.get(struct_name, {}).get(field) or '')
    if gimple_ctypes.TypeLattice.ends_in_star(_ct) or '[' in _ct:
        return ''
    _neg = False
    if isinstance(value, UnaryOp) and _as_str(value.op) == '-':
        _neg = True
        value = value.operand
    if isinstance(value, BoolLiteral):
        _txt = '1' if value.value else '0'
    elif isinstance(value, IntLiteral):
        if abs(value.value) >= (1 << 63):
            return ''
        _txt = str(value.value) + 'LL'
    elif isinstance(value, FloatLiteral) and gimple_ctypes.TypeLattice.is_double(_ct):
        _txt = _float_c_literal(value.value)
    elif isinstance(value, FloatLiteral) and number_field(gen, struct_name, field):
        return 'mojo_box_from_double (' + ('-' if _neg else '') + _float_c_literal(value.value) + ')'
    else:
        return ''
    return '(' + _ct + ')' + ('-' if _neg else '') + _txt


def _is_constant_expr(node) -> bool:
    """Is `node` built from literals alone?"""
    if isinstance(node, (IntLiteral, FloatLiteral, BoolLiteral, NoneLiteral)):
        return True
    if isinstance(node, StringLiteral):
        return not is_fstring_literal(node)
    if isinstance(node, IdentExpr):
        return gimple_ctypes.TypeLattice.is_none_type(_as_str(node.name))
    if isinstance(node, UnaryOp):
        return _as_str(node.op) in ('-', '+', '~', 'not') and _is_constant_expr(node.operand)
    if isinstance(node, BinaryOp):
        return _is_constant_expr(node.left) and _is_constant_expr(node.right)
    if isinstance(node, TupleExpr):
        for _e in node.elements:
            if not _is_constant_expr(_e):
                return False
        return True
    return False


def annotated_return_ctype(gen, fn_node: gimple_ctypes.FunctionDef) -> str:
    """The C return type of an ANNOTATED function, as its definer publishes it
    (the GIR type solver precision fix, 4.4): the annotation resolved by the backend, except a
    `MojoTuple_*` whose body builds a RUNTIME (list-backed) tuple literal is `MojoList *` (the
    by-value struct is only for a body that builds the struct). An importer's early decision and
    the definer's own record both call this, so the two cannot disagree by construction."""
    # `-> type_of(x)` where `x` is a parameter (std.math's `exp`/`expm1`/
    # `floor` family: `def expm1[dtype, width](x: SIMD[dtype, width]) ->
    # type_of(x)`): `_resolve_type` alone reads `type_of(x)` as an unknown
    # type name and answers the `int64_t` default, so the DEFINITION was
    # emitted returning `int64_t` and every `return` coerced the real
    # `double` result down to an integer (`expm1(-2.0)` -> 0 through
    # `tanh`). Resolve the name against this function's own parameter
    # annotations — `type_of(param)` IS that parameter's type.
    _ret_ann = getattr(fn_node, 'return_type', None)
    if isinstance(_ret_ann, str):
        _m = re.match(r'\s*type_of\(\s*([A-Za-z_]\w*)\s*\)\s*$', _ret_ann)
        if _m:
            for _p in getattr(fn_node, 'params', None) or []:
                try:
                    _pname, _pann = _p
                except (TypeError, ValueError):
                    continue
                if _pname == _m.group(1) and isinstance(_pann, str) and _pann:
                    return gen._resolve_type(_pann)
    ret = gen._resolve_type(fn_node.return_type)
    if (isinstance(ret, str) and ret.startswith('MojoTuple_')
            and not _body_builds_struct_tuple(getattr(fn_node, 'body', None))):
        return 'MojoList *'
    return ret


def sanitize_module_qualifier(gen, q) -> str:
    """The C qualifier a module's free functions carry in THIS compile: the
    `module_qualifier` string rule, with the per-compile
    `_inline_module_qualifiers` remap applied. An empty module name means "no
    module" and sanitizes to no qualifier (the root compile's own GimpleGen is
    built without one). `emit_funcs._func_qualifier` and
    `module_member_function_csym` both need exactly this answer; this is the
    one copy."""
    from mojo.middle.module_shared import module_qualifier
    if not q:
        return ''
    key = module_qualifier(q)
    resolved = gen._inline_module_qualifiers.get(key, key)
    return module_qualifier(resolved)


def generator_home_spellings(gen, qual: str) -> list:
    """Every `_generator_home_api` qualifier spelling that names the same
    module as `qual` in THIS compile, canonical first.

    The registry is written by two passes and read by many, and a reader only
    has the module ref ITS OWN binding spells (a relative `from . import
    sibling` yields a bare `sibling`), while a definer files under the
    per-compile CANONICAL spelling (`sanitize_module_qualifier`). One file
    reached by two spellings in one build therefore missed itself — real:
    with `import c_analyzer.match` in the program, `c_common/strutil.py`'s
    canonical spelling is `c_common.strutil` (it was reached as
    `import c_common.strutil`), so its A3 generator
    `_iter_significant_lines` was filed as `c_common_strutil::...`, while
    `c_common/tables.py`'s `from . import strutil` looks it up as
    `strutil::...`. The miss made
    `next(strutil._iter_significant_lines(infile))` an "unresolved callee",
    which took `read_table`/`parse_table` out of the compiled path into their
    weak "unavailable in compiled mode" stubs (and parse_table's own
    refusal).

    The canonical spelling is build-order dependent (it is chosen among the
    spellings this compile happened to see, see
    `_gmp_pre_register_inline_module_names`), so a reader cannot reproduce
    it; the writers must file every spelling instead. That set is exactly
    the keys of `_inline_module_qualifiers`, the per-compile map Part 7 seeds
    with an entry for every spelling of every imported file — the same map
    `sanitize_module_qualifier` reads — grouped here by the one canonical
    qualifier they resolve to. Abspath keys are skipped: no binding spells a
    module that way.

    Writers file under every returned spelling; readers that hold a `gen`
    probe each in turn. Readers without one (the `exprtypes` mirrors of this
    lookup) keep their single `module_qualifier(mod)` probe, which the writers
    cover because the raw spelling is in the returned list."""
    from mojo.middle.module_shared import module_qualifier
    if not qual:
        return []
    canon = sanitize_module_qualifier(gen, qual)
    if not canon:
        return []
    out = [canon]
    _iq = getattr(gen, '_inline_module_qualifiers', None) or {}
    for _k in _iq:
        _ks = _as_str(_k)
        if not _ks or '/' in _ks or '\\' in _ks:
            continue
        if sanitize_module_qualifier(gen, _ks) != canon:
            continue
        if _ks not in out:
            out.append(_ks)
    _raw = module_qualifier(_as_str(qual))
    if _raw and _raw not in out:
        out.append(_raw)
    return out


_SELF_POINTER_STRUCTS = ('UnsafePointer', 'OwnedPointer', 'ArcPointer', 'Pointer')


def self_pointer_return_ctype(struct_name: str, ret_ann) -> str | None:
    """`'<Struct> *'` when `ret_ann` is a bracketed generic instantiation of the
    struct's OWN pointer-family type, else None.

    ONE definition because TWO passes must agree on it: the signature pre-pass
    (`module_gen`'s per-method loop, which registers `func_return_types`) and
    the definition pass (`emit_funcs._gen_struct_method`, which computes the
    body's `func_ret_type` and re-registers it).  When the pre-pass answered
    `_resolve_type`'s hardcoded `int64_t *` and the definition answered
    `Pointer *`, a call emitted BEFORE that method's definition (a sibling
    method earlier in the same module) created its result temp as `int64_t *`
    and gcc refused the assignment:

        int64_t * _t45;
        _t45 = std_memory_pointer_Pointer_unsafe_bitcast (self);   /* Pointer * */
        error: assignment to 'int64_t *' from incompatible pointer type 'Pointer *'

    Measured at `std/memory/pointer.mojo:1429/1441/1855`.

    Deliberately NARROW — the same four structs and the same "own base name"
    test the definition pass uses. A broader rule in `_resolve_type` was tried
    and broke sibling parameters and the boxed `SIMD` returns."""
    if not isinstance(ret_ann, str):
        return None
    if ret_ann.split('[', 1)[0].strip() != struct_name:
        return None
    if struct_name not in _SELF_POINTER_STRUCTS:
        return None
    return struct_name + ' *'


def _module_member_home(gen, module_name: str, member_name: str, kind: str):
    """`(module_ref, definer, defined_name)` for `<alias>.<member>` where
    `alias` is a bare `import M as alias` binding, resolved through the
    alias's own module and its re-export hops; None when no module behind the
    alias defines `member` as a `kind` ('fn' or 'struct').

    Answered by the MODULE, never by the TU-wide bare-name tables: a same-named
    class or function in the importer is not a candidate at all."""
    _info = (getattr(gen, 'imported_symbols', None) or {}).get(module_name)
    sub_ref = ((_info.get('module') if isinstance(_info, dict) else None)
               or module_name)
    try:
        if kind == 'struct':
            _defining = gen._find_struct_home_module(sub_ref, member_name)
            if not _defining:
                return None
            return sub_ref, _as_str(_defining), member_name
        _home = _find_symbol_home_pair(gen, sub_ref, member_name, kind)
    except Exception:
        return None
    if not _home or not _as_str(_home[0]):
        return None
    return sub_ref, _as_str(_home[0]), (_as_str(_home[1]) or member_name)


def module_member_is_struct(gen, module_name: str, member_name: str) -> bool:
    """Does the module `module_name` binds define `member_name` as a class?

    The class-as-value read (`W = h.Widget`) asks THIS, not the TU-wide
    `struct_field_types`, which holds only the classes of modules this compile
    inlined: a per-file compile inlines nothing, so the class was invisible
    and the read fell through to a dynamic `getattr` on the module marker."""
    return _module_member_home(gen, module_name, member_name, 'struct') is not None


def module_member_is_generator(gen, module_name: str, member_name: str) -> bool:
    """Is `<module_name>.<member_name>` a generator (or async) function of the
    module the alias names?"""
    _found = module_member_function_csym(gen, module_name, member_name)
    if _found is None:
        return False
    _fs = _found[3]
    return bool(getattr(_fs, 'is_generator', False)
                or getattr(_fs, 'is_async', False))


def _record_csym_variadic_slots(gen, sym: str, fs) -> None:
    """The `*args` / `**kwargs` slots of a module member called by its C
    symbol, in the tables a call binds against (`module_gen` fills them for
    this compile's own functions). Without them a call into another unit's
    `def fill(text, width=70, **kwargs)` passed no dict for the kwargs slot
    and refused every keyword the slot exists to take."""
    names: list = []
    full: list = []
    index = 0
    star = -1
    kw = -1
    for pn, _pt in (fs.params or []):
        _pn = _as_str(pn)
        full.append(_pn)
        if _pn.startswith('**'):
            kw = index
            break
        if _pn.startswith('*'):
            if star < 0 and len(_pn) > 1:
                star = index
                index += 1
            continue
        names.append(_pn)
        index += 1
    if star < 0 and kw < 0:
        return
    gen._func_param_names[sym] = names
    gen._full_param_names[sym] = full
    if star >= 0:
        gen._func_vararg_slot[sym] = star
    if kw >= 0:
        gen._func_kwargs_slot[sym] = kw
        gen._func_kwargs_has_vararg[sym] = star >= 0


def module_member_function_csym(gen, module_name: str, member_name: str):
    """`(c_symbol, definer, defined_name, fs)` for `<alias>.<member>` read as a
    FREE FUNCTION of the module the alias names, or None when no module behind
    it defines a plain (non-generic) function of that name.

    The C symbol is the one the DEFINING module's own compile emitted for
    `def_name`: `<qualifier>_<name><overload suffix>` where the qualifier is the
    definer's `sanitize_module_qualifier` and the suffix hashes the definer's
    own parameter list (`_home_signature_ctypes`). Nothing here reads
    `_func_csym(bare_name)`, `_func_mangleable(bare_name)` or any other
    bare-name table, so an importer's class or local def of the same name
    cannot change the answer (the case that used to hand back the class
    typedef's address: `class double_it` beside `h.double_it`).

    A name the definer defines twice (overloads) is not answered here: which
    overload a bare value means needs a signature the value form does not
    have, so None is returned and the caller keeps its own answer."""
    _home = _module_member_home(gen, module_name, member_name, 'fn')
    if _home is None:
        return None
    _sub_ref, definer, def_name = _home
    _stmts = gen._parsed_import(definer)[2] or []
    _defs = [s for s in _stmts
             if isinstance(s, gimple_ctypes.FunctionDef) and _as_str(s.name) == def_name]
    if len(_defs) != 1 or getattr(_defs[0], 'comptime_params', None):
        return None
    fs = _defs[0]
    base = _as_str(gimple_ctypes._safe_name(def_name))
    if def_name in gen._NO_OVERLOAD_MANGLE or def_name in gen._extra_no_mangle:
        sym = base
    else:
        qualifier = sanitize_module_qualifier(gen, definer)
        # `definer` as a REF feeds the registry tier of
        # `_definer_committed_pts`: when the definer was compiled in its own
        # instance (a separate compile) its committed signature is not in
        # THIS gen's store, and only the definer's own answer may hash the
        # suffix (the per-file `undefined symbol _helper_f_9f63a2` against
        # the definition's `helper_f_815e8f` — the importer's own
        # `_home_signature_ctypes` fallback hashed its view, not the
        # definer's).
        _pts = _definer_committed_pts(gen, qualifier, def_name,
                                      module_ref=definer)
        if _pts is None:
            _pts = gen._home_signature_ctypes(definer, fs)
        suffix = _as_str(gen.overload_suffix_for(_pts))
        sym = (qualifier + '_' + base if qualifier else base) + suffix
    gen._csym_bare[_as_str(sym)] = _as_str(def_name)
    _record_csym_variadic_slots(gen, _as_str(sym), fs)
    _fd = param_default_pairs(getattr(fs, 'param_defaults', None) or {})
    if len(_fd) > 0:
        gen._csym_defaults[_as_str(sym)] = _fd
    return sym, definer, def_name, fs


# The DEFINER's committed free-function parameter signatures, published by
# `publish_definer_committed_pts` at the end of every module compile and read
# by a SEPARATELY compiled importer (its own `GimpleGen` instance,
# `do_imports=False`, which never sees the definer's per-instance
# `_home_def_param_types` store). Keyed by the definer's SOURCE FILE path plus
# the function name, not by the module-qualifier spelling: the definer was
# compiled under the name its own compile command line chose, while the
# importer refers to it by the spelling of its own import statement, and the
# two spellings are a different string whenever the import is relative or
# abbreviated — the exact qualifier-drift class `_record_home_def_pts`'s
# docstring records. The path is the one identity both sides resolve
# independently (the publisher knows its own file; the reader resolves the
# definer's ref through `_parsed_import`), so the key cannot drift.
# Process-wide on purpose: the definer's instance is gone before the
# importer's compiles (`compile_module_to_c` per file), and `fire dylib`'s
# serial build compiles every module in one process. A dump fanout or a
# `fire dylib -j>1` worker is a different process, starts with an empty table,
# and falls back to exactly today's answer — never to a stale one.
# Value: `(source_text, [param ctypes])`; the source is a staleness guard,
# checked by the reader only when both sides know it (a publish that could
# not recover its own source stores '', which matches everything rather than
# matching nothing).
_PUBLISHED_DEF_PTS: dict = {}


def _published_def_pts_key(path: str, name: str) -> str:
    """Registry key: the definer's file path (absolutized, so a relative
    publish and an absolute resolve of the same file share a key) + a
    non-NUL separator (the self-hosted backend's string concat is
    strlen-based, so a NUL separator would collapse, as in `_pair_key`) +
    the function name."""
    return os.path.abspath(path) + '\x1f' + name


def publish_definer_committed_pts(gen) -> None:
    """Copy `gen`'s committed DEFINITION-side free-function parameter
    signatures into the process-wide `_PUBLISHED_DEF_PTS` registry.

    Called once per finished `gen_module_impl`, after emission is complete,
    so the value published is the one the emitted symbol/prototype consumed
    (`_commit_home_def_pts`'s commit is the last plain-assignment write to a
    key — a later guess can only fill a key that has no committed answer,
    and a first-wins `_record_home_def_pts` write against a committed key is
    a no-op). The registry therefore holds the emitted signature by the time
    the next module in the process compiles against it.

    The store is keyed by `_pair_key(qualifier, name)` and the registry by
    (path, name), so the name is recovered by REBUILDING the store key with
    the same computation the writers used (`_func_qualifier` over this
    module's own top-level function names, whose tier-1 check answers from
    the module being compiled itself and never reaches the ambiguity tiers)
    rather than by splitting the pair key — whose NUL separator the
    self-hosted backend cannot split back out.

    A failure here must never fail the compile: the registry is a
    cross-instance cache for a LATER separate compile, not part of this
    artifact, so the caller wraps the call and skips on exception. In a
    `do_imports` compile (the inline shape) this publishes entries that the
    shared instance store already holds — a strict subset of it — so a
    same-process importer still answers from tier 0 and the inline behavior
    is unchanged."""
    store = getattr(gen, '_home_def_param_types', None)
    if not store:
        return
    path = _as_str(getattr(gen, '_current_filename', '') or '')
    if not path:
        return
    names = getattr(gen, '_local_top_level_func_names', None)
    if not names:
        return
    base = os.path.abspath(path)
    src = _as_str(getattr(gen, '_source_text', '') or '')
    store = _as_dict(store)
    for name in list(names):
        try:
            qual = _as_str(gen._func_qualifier(name))
            entry = store.get(_pair_key(qual, name))
        except Exception:
            continue
        if entry is None:
            continue
        _PUBLISHED_DEF_PTS[_published_def_pts_key(base, _as_str(name))] = (
            src, list(entry))


def _published_def_pts(gen, module_ref: str, name: str):
    """The parameter ctypes a SEPARATELY compiled definer published for
    `name`, or None when this process never compiled that definer's file (a
    dump fanout's fresh process, a `fire dylib -j>1` worker) or its source
    has changed since the publish. `module_ref` is the definer's module as
    the IMPORTER spells it (a ref, not a qualifier): `_parsed_import`
    resolves it to the very file the definer's own compile was run on, which
    is the registry's key half — the qualifier spelling the importer's
    `_func_qualifier` computes is deliberately NOT part of the lookup, so the
    two halves of one mangled symbol cannot drift on a module-name spelling
    disagreement."""
    if not module_ref:
        return None
    try:
        _path, _src, _stmts = _parsed_import(gen, module_ref)
    except Exception:
        return None
    if not _path:
        return None
    entry = _PUBLISHED_DEF_PTS.get(_published_def_pts_key(_path, name))
    if entry is None:
        return None
    _stored_src = entry[0]
    if _stored_src and _src and _stored_src != _src:
        return None
    return list(entry[1])


def _definer_committed_pts(gen, qualifier: str, def_name: str,
                           module_ref: str = None):
    """The parameter ctypes the DEFINING unit committed for `def_name`: the
    whole-program `_home_def_param_types` entry `emit_funcs._commit_home_def_pts`
    writes when the definition is emitted (the tier-0 read
    `emit_funcs._imported_def_pts` makes for a bare name), else — when the
    definer was compiled in its OWN `GimpleGen` instance (a separate compile,
    `do_imports=False`) whose store this instance never sees — the entry that
    definer's compile published to the process-wide registry
    (`_published_def_pts`, keyed by the definer's source file), or None when
    that definition has not been compiled in this process yet.

    An importer must not hash its OWN resolution of the callee's parameters
    instead. An unannotated parameter is typed from usage and from the
    call-site evidence in the importing unit, and each compile's
    `_inferred_param_types` is per-instance. An importer that calls
    `glob.escape("a*b")` infers `pathname: char *`, while the definer, which
    sees no such call, emits `escape(int64_t pathname)`. Hashing the importer's
    view named `glob_escape_d719e0` against the definition's
    `glob_escape_9f63a2` (the `globcompiled` gate job's link failure).

    `module_ref` is the definer's module as a REF (the reader's spelling),
    used only for the registry tier: it is what `_parsed_import` opens, and
    the `qualifier` half above stays exactly what it was for the in-instance
    read."""
    _committed = _as_dict(getattr(gen, '_home_def_param_types', None)).get(
        _pair_key(qualifier, def_name))
    if _committed is None and module_ref is not None:
        _committed = _published_def_pts(gen, module_ref, def_name)
    if _committed is None:
        return None
    return list(_committed)


def body_returns_mixed_word(gen, body) -> bool:
    """Does the function whose body is `body` return the TAGGED WORD?

    Inference decides it per BODY: `_infer_return_type` widens a return slot
    that mixes a pointer with a value no pointer can hold (or a scalar beside
    `None`) to `int64_t` and records the body's identity in
    `_mixed_return_bodies`, and the return emitter then boxes every arm
    (`return None` is the shared None box, not 0). The answer is the
    membership test, after asking inference once for a body it has not seen,
    so a call site emitted before the definition cannot miss it.

    The one question two callers ask: `module_gen`'s per-callee name set
    (`_ret_may_hold_mixed`, the functions of this compile), and
    `register_module_member_value` below (the functions of a MODULE reached
    as `<alias>.<fn>`, which the call names by C symbol, not by that set's
    bare names)."""
    if body is None:
        return False
    if gimple_exprtypes._nid(body) not in gen._mixed_return_bodies:
        try:
            gen._infer_return_type(body)
        except Exception:
            return False
    return gimple_exprtypes._nid(body) in gen._mixed_return_bodies


def _struct_derives_from(gen, sub: str, base: str) -> bool:
    """Is struct `sub` a (transitive) subclass of struct `base`, by the
    compile's own `_struct_bases` table."""
    _seen: dict = {}
    _todo: list = [sub]
    while _todo:
        _cur = _as_str(_todo.pop())
        if _cur in _seen:
            continue
        _seen[_cur] = True
        if _cur == base and _cur != sub:
            return True
        if _cur in gen._struct_bases:
            for _b in gen._struct_bases[_cur]:
                _todo.append(_as_str(_b))
    return False


def _arm_is_struct_union_call(gen, arm, owner: str, known: set) -> bool:
    """Is the return arm expression a call to a function or method already
    recorded as returning a struct union (`known`: the names set)?"""
    if not isinstance(arm, CallExpr):
        return False
    _fn = arm.func
    if isinstance(_fn, IdentExpr):
        return _as_str(_fn.name) in known
    if isinstance(_fn, MemberExpr) and isinstance(_fn.obj, IdentExpr):
        _on = _as_str(_fn.obj.name)
        _m = _as_str(_fn.member)
        if _on == 'self' and owner != '':
            return (owner + '_' + _m) in known
        if _on == 'self':
            for _k in known:
                if _as_str(_k).endswith('_' + _m):
                    return True
    return False


def returns_struct_union(gen, acc: list, arms: list, owner: str, known: set) -> bool:
    """Does a function with these return arms return a RAW struct pointer of
    one of several unrelated struct types?

    `TypeLattice.join` of two distinct pointers is the plain word `int64_t`, so
    the function is emitted returning a word and every caller reads the result
    as an integer: `append` records an int slot kind and `repr` of the list
    prints addresses (stage2's `.ast` was `[4365682528]`). The value is a RAW
    struct pointer, not a box, so this is NOT the tagged-word case
    (`body_returns_mixed_word`): the return emitter must not box it. Callers
    mark the call RESULT (`_word_mark_struct_union`).

    Every arm must be a registered struct pointer, a CALL to a callee already
    recorded in `known` (a union passes through `return self.parse_x()`; the
    caller iterates to a fixpoint), a container pointer (`MojoList *`,
    `MojoDict *`, `MojoSet *`: `_parse_stmt` returns a node, a LIST of nodes, or
    `None`) or a `None` literal. A scalar or a string anywhere makes it another
    decision. It is a union when at least one arm is a struct pointer or a union
    call AND either a union call or an unknown word arm is present, or two or more
    distinct KINDS remain:
    unrelated struct roots (a base and its subclass are one) plus distinct
    container types. A single struct type beside `None` is not a union: the join
    answers that pointer type itself.

    `acc` and `arms` are `_collect_return_types`'s parallel lists."""
    if len(acc) == 0 or len(acc) != len(arms):
        return False
    _names: dict = {}
    _order: list = []
    _containers: dict = {}
    _calls = 0
    _unknown = 0
    for _i in range(len(acc)):
        _ts = _as_str(acc[_i])
        _arm = arms[_i]
        if _arm is None or gen._is_none_literal(_arm):
            continue
        if gimple_ctypes.TypeLattice.ends_in_star(_ts):
            _sn = _as_str(_ts[:-2].strip())
            if _sn in gen.struct_field_types:
                if _sn not in _names:
                    _names[_sn] = True
                    _order.append(_sn)
                continue
            if (gimple_ctypes.TypeLattice.is_list(_ts) or gimple_ctypes.TypeLattice.is_dict(_ts)
                    or gimple_ctypes.TypeLattice.is_set(_ts)):
                _containers[_ts] = True
                continue
        if _arm_is_struct_union_call(gen, _arm, owner, known):
            _calls += 1
            continue
        # A word-typed arm that is a call, a name, a field or an element read: the
        # inference lost what it holds (`return left`, `return self.parse_x()`
        # of a word-returning callee), so it MAY be a raw struct pointer. A
        # literal or arithmetic is a real scalar and disqualifies the function.
        if (gimple_ctypes.TypeLattice.is_word(_ts)
                and (isinstance(_arm, CallExpr) or isinstance(_arm, IdentExpr)
                     or isinstance(_arm, MemberExpr) or isinstance(_arm, SubscriptExpr))):
            _unknown += 1
            continue
        return False
    if len(_order) == 0 and _calls == 0:
        return False
    if _calls > 0 or _unknown > 0:
        return True
    _roots = 0
    for _n in _order:
        _derived = False
        for _o in _order:
            if _o != _n and _struct_derives_from(gen, _n, _o):
                _derived = True
        if not _derived:
            _roots += 1
    return (_roots + len(_containers)) >= 2


def callee_return_slot_unknown(gen, name: str) -> bool:
    """Is `name` an unannotated function of ANOTHER module, whose return slot
    this compile cannot vouch for?

    Whether a return slot is the tagged word (`return None` is the None box,
    not 0) is decided where the function is DEFINED, from that unit's own
    parameter and local type tables (`_gmp_collect_boxed_return_names`). An
    importer re-deriving it from ITS tables can answer differently for the
    same body -- `return cands[0]` is a value word when nothing is known of
    `cands`, and no evidence at all when the importer typed `cands` -- and a
    sibling in an import cycle (`emit_exprs` <-> `emit_methods`) may not have
    been decided yet. `_ret_may_hold_mixed` therefore cannot say that a
    foreign callee is NOT tagged, and reading its None box as the pointer its
    C type says crashed the compiled compiler (`(pick(...) or {}).get(k)`).

    The honest answer for such a callee is a word of unknown kind; the caller
    marks the result dyn so every consumer asks the runtime. Not in the
    question: a function of the module being compiled (its own decision is
    `_ret_may_hold_mixed`), a local of that name, an annotated return (the
    annotation IS the C type), and a name no other module defines (an
    ambiguous home resolves to no module, hence no definition)."""
    if name in gen.var_types or name in getattr(gen, '_local_top_level_func_names', ()):
        return False
    _home = _as_dict(getattr(gen, '_imported_func_home', None) or {}).get(name)
    if not _home:
        return False
    _stmts = gen._parsed_import(_as_str(_home))[2] or []
    for _st in _stmts:
        if isinstance(_st, FunctionDef) and _as_str(_st.name) == name:
            return getattr(_st, 'return_type', None) is None
    return False


def register_module_member_value(gen, module_name: str, member_name: str) -> tuple:
    """`(c_symbol, defined_name)` for the module-member function VALUE
    `<alias>.<member>`, registering its extern under the C SYMBOL, or None
    when the member is not a function of the aliased module.

    The registration is keyed by `c_symbol` (e.g. `helper_double_it_9f63a2`),
    not by the bare member name. A bare key is what the extern pass and every
    `_func_csym(bare)` read go through, and that key is occupied TU-wide by any
    same-named class, local def or other import, so a bare registration either
    loses to it or is skipped (`_gmp_emit_imported_symbol_stubs` skips any
    name in `struct_field_types`). A `csym` on the entry is the
    extern's own name (`module_gen._gmp_emit_imported_symbol_stubs` reads it
    before deriving one), and the signature is rewritten to say it too.

    Idempotent: a second read of the same member finds the entry and returns."""
    _found = module_member_function_csym(gen, module_name, member_name)
    if _found is None:
        return None
    sym, definer, def_name, _fs = _found
    # A member whose return slot is the tagged word (a `None` arm beside a
    # value arm) is called by its C SYMBOL, so the bare-name set
    # `module_gen` built (`_ret_may_hold_mixed`) never matches the call. Without
    # the symbol in it the result is read as the pointer the callee's arms
    # joined to and a `None` box is taken for a truthy dict
    # (`(m.pick(c) or {}).get(k)` read the box as a MojoDict). An annotated
    # return type is the C return type and is not a tagged word, exactly as
    # `module_gen` skips it for this compile's own functions.
    #
    # The decision is recorded per body OBJECT, and `_fs` is the reader's
    # separate parse of the definer, so it is the definer's COMPILED
    # definition (`_module_stmts`, the objects the return emitter and
    # `_gmp_collect_boxed_return_names` keyed) that must be asked; `_fs` is the
    # answer only for a module this compile never lowered.
    _def_node = _fs
    for _ms in _as_list((getattr(gen, '_module_stmts', None) or {}).get(definer) or []):
        if isinstance(_ms, FunctionDef) and _as_str(_ms.name) == def_name:
            _def_node = _ms
            break
    if (getattr(_def_node, 'return_type', None) is None
            and body_returns_mixed_word(gen, getattr(_def_node, 'body', None))):
        _mixed_syms = getattr(gen, '_ret_may_hold_mixed', None)
        if _mixed_syms is not None:
            _mixed_syms.add(sym)
    _syms = _as_dict(gen.imported_symbols)
    if sym in _syms:
        return sym, def_name
    try:
        _exps, _qual = gen._local_sibling_module_exports(definer)
    except Exception:
        return None
    _raw = (_exps or {}).get(def_name)
    if not _raw:
        return None
    _entry = gen._resolved_export_entry(definer, def_name, _raw)
    if not _entry:
        return None
    _entry = dict(_entry)
    _entry['module'] = definer
    _entry['csym'] = sym
    # The DEFINING unit's measured return type, from its per-definition store
    # (`_home_def_return_types`, keyed by the definer's qualifier and name —
    # the same answer the extern emitter reads for a bare name). The scan's
    # own `int64_t` is only a default for an unannotated `def`; left in place
    # it declares `int64_t sym (void)` against a definition that returns
    # `MojoList *` (measured: `import fgn_b; fgn_b.make()` conflicting types).
    _measured_ret = gen._home_def_return_type_of(sanitize_module_qualifier(gen, definer), def_name)
    if _measured_ret:
        _ret = _as_str(_measured_ret)
        _entry['c_return_type'] = _ret
        _entry['c_return_type_is_default'] = False
        if _entry.get('signature'):
            _sig = _as_str(_entry['signature'])
            _m = re.match(r'.*?' + re.escape(def_name), _sig)
            if _m and _m.end() < len(_sig):
                _entry['signature'] = _ret + ' ' + def_name + _sig[_m.end():]
    # The DEFINER's parameter list, when it committed one (see
    # `_definer_committed_pts`, whose registry tier answers for a definer
    # compiled in its own instance — the separate-compile shape — so the
    # prototype says what the definition emits, `int64_t pathname`, not the
    # importer's `char * pathname`). Otherwise the extern and the definition
    # disagree in one translation unit (`conflicting types for
    # 'glob_escape_9f63a2'`, the `globcompiled` job). Only the parameter list
    # is rewritten, and only when it lines up one-to-one with the definition's
    # parameters: a `*args`/`**kwargs` shape keeps the scan's answer.
    _committed = _definer_committed_pts(gen, sanitize_module_qualifier(gen, definer), def_name,
                                        module_ref=definer)
    _fs_params = list(_fs.params or [])
    if (_committed is not None and len(_committed) == len(_fs_params)
            and not any(_as_str(_pn).startswith('*') for _pn, _pt in _fs_params)):
        _params = [f"{_as_str(_ct)} {_as_str(_pn)}"
                   for _ct, (_pn, _pt) in zip(_committed, _fs_params)]
        _entry['c_parameters'] = _params
        if _entry.get('signature'):
            _sig = _as_str(_entry['signature'])
            _open = _sig.find('(')
            if _open >= 0 and _sig.endswith(')'):
                _entry['signature'] = _sig[:_open] + '(' + ', '.join(_params) + ')'
    if _entry.get('signature'):
        _entry['signature'] = gimple_ctypes._replace_first_ident(
            _as_str(_entry['signature']), def_name, sym)
    gen._register_imported_symbol(sym, _entry, None, write_param_types=True)
    # The call is re-dispatched on `sym`, so its keyword arguments are mapped
    # to slots by the table `_kwarg_param_names` reads under the name the call
    # is emitted with. Without a `sym` entry that lookup misses and a keyword
    # argument pads by position: `m.f('x', recursive=True)` bound `True` to
    # `root` (the `globcompiled` job's recursive glob). Mirrors the parameter
    # types the registration above already keys under `sym`.
    _names_tbl = getattr(gen, '_func_param_names', None)
    if _names_tbl is not None:
        _as_dict(_names_tbl)[sym] = [
            _as_str(_pn) for _pn, _pt in _fs_params if not _as_str(_pn).startswith('*')]
    return sym, def_name


def _module_defines_symbol(gen, module: str, name: str, kind: str) -> bool:
    """Does `module`'s OWN top-level source define `name`? `kind` is
    'struct' (a StructDef), 'fn' (a top-level FunctionDef), or 'comptime'
    (a top-level `comptime NAME ...` alias).

    Top-level only by construction: `_parsed_import`'s statement list is
    the module's own body, so a METHOD that happens to share the name (a
    `__init__` inside a class, say) is never matched.
    """
    if kind == 'struct':
        return gen._find_imported_struct(module, name) is not None
    _p, _s, _stmts = gen._parsed_import(module)
    for _st in (_stmts or []):
        if kind == 'comptime':
            if (isinstance(_st, gimple_ctypes.ComptimeVarStmt)
                    and _st.target == name):
                return True
            continue
        if isinstance(_st, gimple_ctypes.FunctionDef) and _st.name == name:
            return True
    return False

def _find_symbol_home_module(gen, module: str, name: str, kind: str, depth: int = 0,
                              want_abs: bool = False) -> str | None:
    """The module ref that defines `name`: the first half of
    `_find_symbol_home_pair`'s answer, or None when no reachable module does. See that
    function for what the ref means and what `want_abs` selects."""
    _pair = _find_symbol_home_pair(gen, module, name, kind, depth, want_abs)
    if not _pair:
        return None
    return _as_str(_pair[0])


def _find_symbol_home_pair(gen, module: str, name: str, kind: str, depth: int = 0,
                           want_abs: bool = False):
    """The module ref whose own source DIRECTLY defines top-level `name`,
    starting from `module` and following its `from X import name` statements
    transitively (re-export chains). None if no reachable module defines it
    — an honest "not found", never a guess. `kind` is 'fn', 'struct' or
    'comptime'.

    `want_abs` selects the ABSOLUTIZED spelling of the same answer (`.sub`
    -> `p.sub`) instead of the one as written (`.sub`), for the callers
    that need to OPEN the file rather than to spell its C symbol prefix.
    Both spellings name the same module; which one is correct depends
    entirely on the question, so both are first-class here instead of each
    caller absolutizing for itself and getting the base wrong (a relative
    ref resolved against the IMPORTING module is a different file whenever
    the hop chain is more than one level deep).

    The answer is `(module, defined_name)` — the name the walk's LAST hop
    exported, which differs from the caller's `name` exactly when a re-export
    RENAMES (`from impl import double_it as dt` binds `dt` locally but the
    defining module knows the symbol as `double_it`, and both the export
    lookup and the mangled symbol are keyed on the DEFINER's spelling) — or
    the EMPTY tuple when nothing defines it. ONE shape on every path: this used
    to answer the bare module string unless a flag asked for the
    pair, so the self-hosted compiler (one C return type per function) read a
    string through a tuple's slots and crashed (`_module_member_home`).
    `_find_symbol_home_module` is the module-only view.

    Why this exists: the module a client imports a symbol FROM and the
    module that DEFINES it are two different modules whenever the former
    re-exports the latter, which is the standard layout for a Python
    package (`p/__init__.py` doing `from .sub import tri`). The compiled
    path's symbol mangling is `<qualifier>_<name>_<suffix>`, and the
    qualifier half is supposed to be "the module that defines this symbol"
    — every mangled name is emitted twice, once by the definer (keyed by the
    module name IT was compiled under) and once by each importer, and the
    two halves must name the same binding. Deriving the call site's half
    from the import statement's own module string therefore emits
    `p_tri_<suffix>` against a definition emitted as `sub_tri_<suffix>`:
    a hard `implicit declaration of function 'p_tri_...'; did you mean
    'sub_tri_...'?` on the single-TU path, and — because the same wrong
    qualifier is what keys the `_imported_home_param_types` /
    `_home_def_param_types` lookup beside it — a SILENTLY mis-typed result
    wherever the mismatch is a field/inference key rather than a symbol
    name (bugs/CODEGEN_reexported_function_import_qualifier_names_the_
    wrong_module.md, and the struct-through-a-re-export shape
    “OPEN: `from mod import Class as Alias” sits
    next to).

    Each hop matches on the LOCAL name the importing module binds, and
    recurses under the name the SUBMODULE exports (`from .sub import tri
    as triple` binds `triple` locally but the definition is `tri`), so a
    re-export that renames still resolves.

    The returned ref is the spelling AS WRITTEN in the re-exporting
    statement (`st.module`), not the absolutized one the walk had to build
    to parse the next hop, and that distinction is load-bearing: the
    defining module compiles under exactly the spelling the import that
    first pulled it in used (`modules_to_compile` is keyed by the import
    string), and `_note_own_func_home` canonicalizes that spelling by
    stripping LEADING DOTS only (`_func_qualifier._sanitize_qualifier`'s
    own docstring records why the dot-stripped form is the convergent
    one). So the same file reached as `.sub` and as `p.sub` compiles under
    `sub` and `p_sub` respectively, and a caller that absolutized before
    sanitizing would emit `p_sub` for the `.sub`-reached module — the very
    mismatch this function exists to remove. Consumers that need to open
    the file use `gen._submodule_source_path`, which resolves a relative
    ref against the current module, or `_abs_module` with the base they
    already know.

    A re-export chain must terminate and a cycle (`p/__init__.py`
    re-exporting from `q`, `q/__init__.py` from `p`) must not hang: the
    memo stores None for an in-progress (kind, module, name) BEFORE
    recursing, so a re-entry reads that None and stops, and the depth cap
    is a second belt.
    """
    if depth > 5 or not module:
        return ()
    cache = _as_dict(gen._struct_home_cache)
    # String key, not a (kind, module, name) tuple: a 3-tuple set-key
    # coerces to a boxed int64_t on the self-hosted path, so `key in cache`
    # would never hit and every call would re-walk the whole chain (the
    # same trap `_find_generic_source`'s docstring records for its own key).
    key = kind + '\x1f' + module + '\x1f' + name
    if want_abs:
        key = key + '\x1fabs'
    if key in cache:
        return _as_list(cache[key])
    cache[key] = ()
    if _module_defines_symbol(gen, module, name, kind):
        _home = (module, name)
        cache[key] = _home
        return _home
    _path, _src, stmts = gen._parsed_import(module)
    if not stmts:
        return ()
    # Descend into top-level `try`/`if` bodies for the import scan
    # (a20n467): the CPython `datetime` shim is
    # `try: from _datetime import *` / `except ImportError: from
    # _pydatetime import *` — both re-exports nest inside the TryStmt,
    # so the flat top-level scan found no hop and the home walk
    # answered None for every name the shim re-exports.
    _flat_stmts = list(stmts)
    _fi = 0
    while _fi < len(_flat_stmts):
        _fst = _flat_stmts[_fi]
        _fi += 1
        if isinstance(_fst, gimple_ctypes.TryStmt):
            _flat_stmts.extend(getattr(_fst, 'body', None) or [])
            for _fh in (getattr(_fst, 'handlers', None) or []):
                _flat_stmts.extend(getattr(_fh, 'body', None) or [])
            _flat_stmts.extend(getattr(_fst, 'else_body', None) or [])
            _flat_stmts.extend(getattr(_fst, 'finally_body', None) or [])
        elif isinstance(_fst, gimple_ctypes.IfStmt):
            _flat_stmts.extend(getattr(_fst, 'then_body', None) or [])
            for _fel in (getattr(_fst, 'elifs', None) or []):
                _flat_stmts.extend(_fel[1] or [])
            _flat_stmts.extend(getattr(_fst, 'else_body', None) or [])
    for st in _flat_stmts:
        if not isinstance(st, gimple_ctypes.FromImportStmt):
            continue
        if getattr(st, 'wildcard', False):
            # `from X import *` re-exports every public name of X into this
            # module's namespace without listing them, so the defining home of
            # `name` is wherever X (or X's own re-export chain) defines it.
            # Recurse with `name` unchanged — a star import never renames —
            # and keep the cycle/depth guards the walk already has.
            sub = gen._abs_module(st.module, module) if st.module.startswith('.') else st.module
            r = _find_symbol_home_pair(gen, sub, name, kind, depth + 1,
                                       want_abs=want_abs)
            if r:
                # Both halves through `_as_str`: a tuple read back through a
                # recursive call is not statically a string on the self-hosted path.
                _rm = _as_str(r[0])
                if not want_abs and st.module.startswith('.'):
                    _rm = _as_str(st.module)
                _raw = (_rm, _as_str(r[1]))
                cache[key] = _raw
                return _raw
            continue
        for _fip6 in (getattr(st, 'name_alias_strs', None) or []):
            nm = gimple_ctypes._fi_name(_fip6)
            alias = gimple_ctypes._fi_alias(_fip6)
            if (alias or nm) != name:
                continue
            sub = gen._abs_module(st.module, module) if st.module.startswith('.') else st.module
            r = _find_symbol_home_pair(gen, sub, nm, kind, depth + 1,
                                       want_abs=want_abs)
            if r:
                # `r` is the spelling the NEXT hop used to reach the
                # definition, which for a relative hop is absolute
                # (`p.sub` for `.sub`). What the defining module actually
                # compiles under is `st.module` — the spelling THIS
                # statement used — so re-derive it for the case where they
                # differ. `r == sub` (the non-relative, therefore identical
                # case) is by far the common one and is left untouched. With
                # `want_abs` the caller asked for the parseable spelling, so
                # `r` is already the answer. The pair answers both halves:
                # the same module spelling, and the name THIS hop exported.
                _rm = _as_str(r[0])
                if not want_abs and st.module.startswith('.'):
                    _rm = _as_str(st.module)
                _raw = (_rm, _as_str(r[1]))
                cache[key] = _raw
                return _raw
    return ()

def _module_attr_module(gen, module: str, attr: str) -> str:
    """The MODULE ref that `module`'s own namespace binds `attr` to, or
    None when `attr` is not a module binding of `module`.

    `a.b.f(...)` is real Python for "the module object `a` exposes as its
    attribute `b`, then its function `f`" — `import pkg.sub as s` in one
    module makes `s.f()` valid from every module that can reach that one
    through `import pkg.mod`. Only the TWO spellings Python itself provides
    are answered: a plain import (`import M [as N]`) and a module brought
    in by `from ... import N` (a submodule file, never a function of the
    same name — that is checked against the filesystem, because
    `from M import helper` binds a FUNCTION and `M.helper.attr` is not a
    module attribute).

    Why this is not folded into `_find_symbol_home_module`: that walk
    answers "which module DEFINES this function/struct name" through
    `from X import name` re-exports, keyed on the symbol's own bare name.
    This one answers "which MODULE OBJECT does this module's namespace
    hold", keyed on an ATTRIBUTE of a module, and its caller re-dispatches
    a `<module>.<function>` call rather than mangling a symbol.

    The self-host closure's `gimple_codegen.gimple_gen_coro.lower(...)` /
    `.register(...)` (`mojo/backend_gimple/emit_resolve.py`) are this
    shape: `gimple_codegen.py` does `import mojo.middle.coro as
    gimple_gen_coro`, so the outer module's attribute is a module, not a
    sibling module of the caller and not a file named
    `gimple_codegen/gimple_gen_coro.py`. Without this the call fell
    through every module-qualified branch to the generic scalar-receiver
    dispatch, which emitted `string_lower(...)` for `lower` and an
    `int64_t.register() stubbed` word for `register` — an exit-0 silent
    wrong answer, and the weak `lower`/`mojo_register` stubs in the
    `--dump-full` closure.
    """
    if not module or not attr:
        return None
    _path, _src, stmts = gen._parsed_import(module)
    if not stmts:
        return None
    for _st in stmts:
        if isinstance(_st, gimple_ctypes.ImportStmt):
            for _m, _a in gimple_ctypes._import_targets(_st):
                _mod = _as_str(_m)
                _alias = _as_str(_a)
                # `import a.b` binds `a` (the package the submodule hangs
                # off), while an aliased import binds the alias to the
                # WHOLE dotted target. Same rule `_gen_stmt_ImportStmt`
                # uses for the local name.
                if _alias:
                    _local = _alias
                    _target = _mod
                else:
                    # `import a.b` binds `a` (the package the submodule
                    # hangs off). Built by per-character concatenation,
                    # NOT `_mod[:_i]` slicing: a sliced string hashes
                    # wrongly as a dict key on the self-hosted path (see
                    # `_fi_name`'s docstring in mojo/middle/types.py), and
                    # `_local` is compared with the caller's attribute and
                    # the target goes straight into `_module_alias_names`.
                    _i = _mod.find('.')
                    if _i >= 0:
                        _local = ''
                        for _ci in range(_i):
                            _local += _mod[_ci]
                    else:
                        _local = _mod
                    _target = _local
                if _local == attr and _target:
                    return _target
        elif isinstance(_st, gimple_ctypes.FromImportStmt):
            if getattr(_st, 'wildcard', False):
                continue
            for _fip in (getattr(_st, 'name_alias_strs', None) or []):
                _nm = gimple_ctypes._fi_name(_fip)
                _al = gimple_ctypes._fi_alias(_fip)
                if (_al or _nm) != attr:
                    continue
                _joined = gimple_ctypes._join_import_member(
                    _as_str(_st.module), _nm)
                _ref = (gen._abs_module(_joined, module)
                        if _joined.startswith('.') else _joined)
                if _module_ref_is_source(gen, _ref, _path):
                    return _ref
    return None

def resolve_module_attr_ref(gen, base_ref: str, attr: str) -> str:
    """The module ref that `base_ref` binds `attr` to, registered in this
    generation unit as a module namespace, or None.

    `base_ref` is a MODULE ref (not the local alias a source statement
    used), so `base_ref.attr` is a read of that module's namespace. The
    answer comes from the defining module's own import statements
    (`_module_attr_module`, which parses its source once and caches it) —
    never from a name guess, because the same attribute name can be an
    ordinary function or constant.

    Registration is what makes the re-dispatched `<target>.<member>` read
    lower as a module-qualified access instead of an attribute read on an
    opaque int64_t marker: both `_selfhost_sibling_member_kind` and the
    generic module-qualified branch gate on `_module_alias_names`, and both
    read the alias's `imported_symbols` entry for the target module. An
    entry with `return_type: 'unknown'` is the exact module-marker shape
    `_gen_stmt_ImportStmt` writes, and the imported-symbol stub pass skips
    that shape.

    The `-> str` on this and on `_module_attr_module` is load-bearing: an
    unannotated `str | None` return is a tagged BOX compiled, and the box went
    into the re-dispatched `IdentExpr.name`, which matched no module alias
    (`python_objects.R.EXCEPTIONS` read the placeholder 0).
    """
    try:
        ref: str = _as_str(gen._module_attr_module(base_ref, attr))
    except Exception:
        ref = ''
    if not ref:
        return None
    if ref not in gen._module_alias_names:
        gen._module_alias_names.add(ref)
    if ref not in gen.imported_symbols:
        gen.imported_symbols[ref] = {
            'module': ref, 'return_type': 'unknown',
        }
    return ref


def module_receiver_ref(gen, recv):
    """The MODULE ref the member read `recv` denotes, or None.

    `recv` is the RECEIVER of an outer member access: `h.sub` in
    `h.sub.double_it`. It answers only when `h` is a module alias this
    compile registered, and then either `h.sub` is a submodule file
    (`import pkg.impl` makes `pkg.impl` a module object) or `h`'s own module
    binds `sub` to a module (`import helper as h`, where `helper.py` does
    `import impl as sub`). Every other receiver — a class instance's field,
    a plain local — answers None and keeps its existing lowering.

    The one answer both spellings consult: the CALL re-dispatch
    (`emit_methods._lmc_two_hop_module_call`) and the VALUE read
    (`emit_exprs._lower_MemberExpr`) reach the same module for the same
    receiver, so `h.sub.f(21)` and `f = h.sub.f` cannot disagree about which
    module `f` belongs to.
    """
    if not isinstance(recv, gimple_ctypes.MemberExpr):
        return None
    if not isinstance(recv.obj, gimple_ctypes.IdentExpr):
        return None
    _base = _as_str(recv.obj.name)
    _member = _as_str(recv.member)
    if _base not in getattr(gen, '_module_alias_names', ()):
        return None
    # `import pkg.impl` binds `pkg`, and `pkg.impl` is then a submodule
    # file: the dotted name is the module itself.
    _dotted = _base + '.' + _member
    if gen._submodule_source_path(_dotted):
        # The plain-`import` pre-pass records only the BOUND name (`pkg`),
        # and the full dotted target is registered later, after the toplevel
        # body is lowered — so register it here, as the module-globals pass
        # will (same dict, same shape, first writer wins).
        if _dotted not in gen._module_alias_names:
            if _dotted not in gen.imported_symbols:
                gen.imported_symbols[_dotted] = {
                    'module': _dotted, 'return_type': 'unknown',
                }
            gen._module_alias_names.add(_dotted)
        return _dotted
    # Otherwise the receiver's base is a module whose own namespace binds
    # `member` to a module (`import helper as h` + `helper: import impl as
    # sub`). Resolve through the base's REAL module, not its local alias.
    _info = (getattr(gen, 'imported_symbols', None) or {}).get(_base)
    _base_ref = ((_info.get('module') if isinstance(_info, dict) else None)
                 or _base)
    return resolve_module_attr_ref(gen, _base_ref, _member)


def _module_ref_is_source(gen, ref: str, base_path: str) -> bool:
    """Does `ref` name a real module FILE reachable from the module whose
    source is `base_path`? Used to tell a `from PKG import name` that binds
    a SUBMODULE from one that binds an ordinary function/constant of the
    same name: only the former makes `PKG.name.attr` a module attribute
    read."""
    if not ref:
        return False
    try:
        import imports as _imp
        if _imp.resolve_source(ref):
            return True
    except Exception:
        pass
    try:
        if gen._submodule_source_path(ref):
            return True
    except Exception:
        pass
    # A RELATIVE from-import is resolved against the module that wrote it,
    # whose directory is the only correct place to look: the current
    # file's directory is a different package whenever the caller is not
    # the base module itself. `_abs_module` already turned `.sub` into
    # `pkg.sub`; its leaf file lives beside the declaring module's file
    # (`pkg/` for both `pkg/__init__.py` and `pkg/hub.py`).
    _parts = ref.split('.') if ref else []
    _leaf = _parts[len(_parts) - 1] if _parts else ''
    _dir = os.path.dirname(base_path or '')
    if _dir and _leaf:
        for _cand in (os.path.join(_dir, _leaf + '.py'),
                      os.path.join(_dir, _leaf, '__init__.py'),
                      os.path.join(_dir, _leaf + '.mojo'),
                      os.path.join(_dir, _leaf, '__init__.mojo')):
            if os.path.isfile(_cand):
                return True
    return False

def _reexported_defining_qualifier(gen, module: str, name: str,
                                   kind: str = 'fn') -> str:
    """The C module qualifier of the module that DEFINES `name`, for a
    `from <module> import <name>` binding whose named module does not
    define it itself (a package `__init__.mojo` that only re-exports it:
    `from .memory import unsafe_memset_zero`). `''` means "the named
    module IS the defining module, or nothing reachable defines it" — the
    caller keeps its own spelling of the named module in that case,
    because which spelling is right depends on the pipeline (a dylib's
    export table is path-derived, an inline compile is keyed by the import
    string; see `_find_symbol_home_module`'s docstring).

    The whole point is that the qualifier half of a mangled symbol must
    name the module the DEFINITION was compiled under. Deriving it from
    the path of the re-exporting `__init__` emitted
    `std_memory___init___unsafe_memset_zero` (extern, `#ifndef` guard and
    call) against a definition emitted as
    `std_memory_memory_unsafe_memset_zero`: an undefined reference a
    client only trips over when it reaches the call. The re-export walk
    itself is `_find_symbol_home_module` (memoized, cycle-guarded,
    generic); this helper is the path half both import-registration
    passes need, so one binding cannot be spelled two ways by them.

    The defining module's PATH is what `module_name_for_path` is applied
    to, and the walker's absolutized spelling is what is opened: its
    as-written answer for a relative hop (`.memory`) is relative to the
    REEXPORTING package, so opening it against this importing file would
    read a different module. An unresolvable home keeps the walker's own
    canonical dot-stripped spelling, the same fallback
    `_collect_body_import_bindings` uses.
    """
    home = _find_symbol_home_module(gen, module, name, kind)
    if not home or home == module:
        return ''
    ref = (_find_symbol_home_module(gen, module, name, kind, want_abs=True)
           or home)
    try:
        path = gen._submodule_source_path(ref)
    except Exception:
        path = None
    if path:
        try:
            import module_loader as _mlmod
            qual = _mlmod.module_name_for_path(path)
        except Exception:
            qual = None
        if qual:
            return qual
    return home.lstrip('.').replace('.', '_').replace('-', '_')

def _note_struct_attr_alias(gen, module: str, alias: str, member: str) -> str | None:
    """Record `alias -> member` in `gen._struct_import_aliases` when
    `alias = <module>.<member>` binds a CLASS under a new bare name — the
    assignment spelling of `_note_struct_import_alias`'s `from M import C
    as A` — and return the real bare name it was recorded under (or None).

    Real Python has no distinct "class value": `Lit = gctypes.IntLiteral`
    binds the class object itself, and every later `Lit(...)` constructs
    `IntLiteral`. This compiler does not model a class as a value (the
    assignment itself lowers to a stubbed 0, with a comment saying so), but
    the NAME it introduces is exactly as resolvable as the from-import
    spelling's — and it has to be recorded, because the constructor
    dispatch and the return-type estimator both key on the bare name. Left
    unrecorded, they resolve it by bare-name lookup against every struct in
    the whole-program closure, which is a different question:

      * the right struct usually has the alias's OWN name in these shapes
        (`comptime.py`'s `IntLiteral = _fc.IntLiteral`), so it works by
        luck;
      * otherwise the call silently builds whichever unrelated struct in
        the closure happens to be spelled like the alias. Real, in the
        self-host closure: `mojo/middle/offload.py`'s
        `Lit = gctypes.IntLiteral` built `ast_rewriter.py`'s own
        `class Lit` (its pattern-matcher primitive, nothing to do with
        literals) — a hard gcc error there, because the local `Lit` and
        the struct type `Lit` are one identifier, and a silently wrong AST
        everywhere else;
      * and where NO struct matches the alias, the call fell through to the
        opaque-constructor path. Real, and worse than wrong: this
        compiler's own `emit_stmts.py` writes `_IL = gimple_ctypes.
        IntLiteral` and then `_IL(1)`, so the self-hosted compiler built
        `UnaryOp.operand` for a negative-step `range` by calling a NULL
        class value through `mojo_fnptr_call_1`.

    The confirmation is that the aliased module itself defines `member` as a
    class (`module_member_is_struct`), and that the class is one this compile
    registered (`struct_field_types`). The base test is
    `gen._module_alias_names` — the set the plain-`import X as Y` scan
    fills, and the only one that means "namespace, not value"
    (`imported_symbols` also holds every `from X import name` binding, so
    it cannot answer it; see that set's own docstring in gimple_codegen.py).
    """
    if not alias or not member or alias == member:
        return None
    if member not in gen.struct_field_types:
        return None
    if module not in getattr(gen, '_module_alias_names', ()):
        return None
    # `member in struct_field_types` is a TU-wide bare-name test: a class of the
    # IMPORTER with the same name would pass it, and `f = h.double_it` (where
    # `h` is a module that defines only a FUNCTION `double_it`) then recorded
    # `f -> double_it`, so every later `f(21)` built the importer's class
    # instead of calling the function. The aliased module has to define the
    # class itself; that is the confirmation the comment above relies on.
    if not module_member_is_struct(gen, module, member):
        return None
    if module in gen.var_types or module in gen.struct_field_types:
        return None
    _real = gen._c_kw_struct_renames.get(member, member)
    # First-writer-wins, exactly like `_note_struct_import_alias`: one bare
    # name, one meaning, whichever spelling claimed it first.
    if alias not in gen._struct_import_aliases:
        gen._struct_import_aliases[alias] = _real
    return gen._struct_import_aliases[alias]

def _note_struct_import_alias(gen, module: str, alias: str, orig_name: str) -> str | None:
    """Record `alias -> orig_name` in `gen._struct_import_aliases` when
    `from <module> import <orig_name> [as <alias>]` names a CLASS, and return
    the real bare name it was recorded under (or None).

    One implementation for both spellings that need it — the module-scope
    `_register_sym` and the function-scoped `_gen_stmt_FromImportStmt` — so
    the two can never disagree about what a class import means. The
    UNALIASED spelling is a class binding too (`from module_loader import
    ModuleLoader`, the `bootstrap-stage2-cc` shape); treating it as an
    imported FUNCTION made the constructor call site emit `C (...)` against
    the class's own typedef and every read of the class value a weak
    "unavailable in compiled mode" stub.

    Two gates keep this off the hot path, because the alternative (a probe
    per `from X import Y`) would re-parse an import for every imported
    FUNCTION, which is the overwhelmingly common case:

    * `orig_name` must already be a key of `gen.struct_field_types`. That
      table is keyed by the struct's own bare name as written in its
      defining module and is populated from the whole-program closure
      BEFORE any import registration runs, so membership here is a free
      dict test and says "some module in this closure defines a struct
      with exactly this name".
    * when it is NOT there, the name is confirmed against the named
      module's own source (`_find_imported_struct` — the parser, not the
      closure table), and the class's REAL parsed StructDef + method
      signatures are published into this gen (`_publish_imported_class`).
      That is the case the closure table cannot see: a class whose defining
      module a sibling subtree compiled, or an ancestor is still compiling
      (the function-scoped-import-in-a-cycle shape on
      `bootstrap-stage2-cc`). An import that is not a class in that module
      still costs one scan of its cached statements and nothing else.
    * that membership (or the published layout) is then CONFIRMED against
      `module`'s own source, by the same re-export-hop walk
      `_find_struct_home_module` already does. Without the confirmation a
      `from mod_b import f` for a FUNCTION `f` would be captured whenever
      some other module happens to declare a struct also named `f`, and
      `f(...)` would then construct that struct instead of calling the
      function. With it, the answer is "the class really is reachable from
      the module the import statement names", so a same-named struct in an
      unrelated module is not enough.

    The C-keyword rename (`auto` -> `_kw_auto`, `module_gen.py`'s
    `_c_kw_struct_renames`) is applied to the RECORDED name, because the
    consumer (the constructor dispatch) applies it to the name it is
    handed before looking it up, and both must agree.
    """
    if not alias:
        return None
    # The compiler's OWN self-host type is never class-bound here:
    # `GimpleGen`'s tables come from the self-host registries (a frozen
    # signature table, a synthetic layout whose real node only takes the
    # bare name over), and the pre-fix behaviour for an import of it is what
    # every file in the compiler's own closure already relies on. Measured
    # on the emit_resolve closure: recording `GimpleGen` as a class here
    # turned a call site the closure lowers as an opaque 0 into a real
    # `_alloc_GimpleGen` in a module section whose `_classattr_GimpleGen__*`
    # definitions land much later — 200 hard C errors. Same exemption
    # `_struct_method_qualifier` already makes for it.
    if orig_name == 'GimpleGen':
        return None
    if orig_name not in gen.struct_field_types:
        if _find_imported_struct(gen, module, orig_name) is None:
            # A re-export shim (`datetime.py` is 331 bytes of
            # `from _datetime import *` / `from _pydatetime import *`):
            # the class lives in the home module the chain walks to
            # (a20n467). Publish from there when the home module is in
            # this unit; when it is not (a Lib module this compile
            # never inlines), publication rightly declines — but the
            # alias record below is still the correct answer for a
            # class VALUE read, whose tag word the cross-TU dispatch
            # answers against the home TU. The confirmation walk
            # below still has to agree before anything is recorded.
            _home = gen._find_struct_home_module(module, orig_name)
            if not _home or _find_imported_struct(gen, _home, orig_name) is None:
                return None
            gen._publish_imported_class(_home, orig_name)
        elif not gen._publish_imported_class(module, orig_name):
            return None
    else:
        # The layout is already in the shared table, but it may have been
        # registered by a SIBLING subtree's compile — in which case this
        # gen's own per-module tables (`func_return_types` is re-seeded per
        # `gen_module`) have no method signatures and `C(...).m()` lowers
        # through the dynamic dispatch. Publishing them is best-effort: a
        # class from an un-inlined module (a dylib's) has a layout but no
        # in-unit methods, and that must keep working exactly as before.
        gen._publish_imported_class(module, orig_name)
    if not gen._find_struct_home_module(module, orig_name):
        return None
    _real = gen._c_kw_struct_renames.get(orig_name, orig_name)
    # First-writer-wins, matching `struct_field_types`'s own collision
    # semantics: two modules exporting the same class name under the same
    # alias resolve to one of them the same way the struct table resolves a
    # bare name to one of them.
    if alias not in gen._struct_import_aliases:
        gen._struct_import_aliases[alias] = _real
    return gen._struct_import_aliases[alias]

def _resolve_test_relative_module(gen, module: str) -> str | None:
    """Fallback for local test-only packages (e.g. `test_utils`) that
    `imports.py`'s resolver can't find: it only searches MOJO_PATH/
    PYTHONPATH/the stdlib root, none of which include a plain `test/`
    subtree, so a bare `test_utils` (living at `test/test_utils/`,
    imported test-relatively by sibling files like
    `test/memory/test_span.mojo`) is unresolvable there at any level —
    not a re-export-chain issue, the module itself has no path. Walk
    upward from the currently-compiled file's directory (bounded to
    avoid escaping the stdlib checkout) looking for `<dir>/<module path>/
    __init__.mojo` or `<dir>/<module path>.mojo`. `module` may itself be
    dotted (e.g. `test_utils.types`, produced when following a re-export
    chain via _find_generic_source — not just the bare top-level name)."""
    if not gen._current_filename:
        return None
    rel_parts = module.split('.')
    d = os.path.dirname(os.path.abspath(gen._current_filename))
    for _ in range(6):
        cand_pkg = os.path.join(d, *rel_parts, '__init__.mojo')
        if os.path.isfile(cand_pkg):
            return cand_pkg
        cand_mod = os.path.join(d, *rel_parts[:-1], rel_parts[-1] + '.mojo')
        if os.path.isfile(cand_mod):
            return cand_mod
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None

def _home_struct_field_table(gen, module: str) -> dict:
    """`{struct_name: {field_name: 'int64_t'}}` for every StructDef in
    `module`'s own source. Field NAMES only (the ctype is a dummy):
    `_infer_param_types`' struct-evidence match reads membership, and the
    names are the declarations plus every `self.<field>` member the methods
    touch — the same fields the definer's registration pass mints from those
    self-assigns — plus in-module bases' fields. This is the definer's
    `struct_field_types` as its own pre-pass saw it, rebuilt from source so
    an importer can run the same inference (see `_home_signature_ctypes`)."""
    _stmts = gen._parsed_import(module)[2] or []
    _structs: dict = {}
    _names: list = []
    for _s in _stmts:
        if isinstance(_s, StructDef):
            _sn = _as_str(_s.name)
            if _sn and _sn not in _structs:
                _structs[_sn] = _s
                _names.append(_sn)
    _out: dict = {}
    for _sn in _names:
        _s = _structs[_sn]
        _fields: dict = {}
        for _f in (_s.fields or []):
            if isinstance(_f, VarDecl) and _as_str(_f.name):
                _fields[_as_str(_f.name)] = 'int64_t'
            elif isinstance(_f, AssignStmt) and isinstance(_f.target, IdentExpr):
                _fields[_as_str(_f.target.name)] = 'int64_t'
        for _m in (_s.methods or []):
            if isinstance(_m, FunctionDef):
                _infer_nodes: list = []
                gimple_exprtypes._walk_ast_into(_m.body or [], _infer_nodes)
                for _n in _infer_nodes:
                    if (isinstance(_n, MemberExpr)
                            and isinstance(_n.obj, IdentExpr)
                            and _as_str(_n.obj.name) == 'self'):
                        _fields[_as_str(_n.member)] = 'int64_t'
        _out[_sn] = _fields
    for _sn in _names:
        for _b in (getattr(_structs[_sn], 'bases', None) or []):
            _bn = _as_str(_b)
            if _bn in _out:
                for _fk in _out[_bn]:
                    if _fk not in _out[_sn]:
                        _out[_sn][_fk] = 'int64_t'
    return _out


def _seed_home_boxed_params(gen, fs, fname: str):
    """S4: put the DEFINER's own boxed-parameter set into `gen._param_box_names[fname]` for one
    importer-side signature snapshot, and return the token `_restore_home_boxed_params` takes.

    The definition declines the solver's refinement of a parameter its own analysis boxes
    (`= None` default, a kind test, a body contradiction; `gen._param_box_names`, see
    `_solver_param_adoption`). That table is per-compile and an importer never ran the definer's
    analysis, so it adopted `MojoList *` for a parameter the definition keeps as the tagged
    `int64_t` word: `conflicting types for 'jit_compile_and_execute'`, and an overload hash that
    differs between the two units. Off unless FIRE_TSOLVE_PARAMS=1 (None = nothing seeded)."""
    if not _tsolve_params_enabled() or not fname:
        return None
    pbn = getattr(gen, '_param_box_names', None)
    if not isinstance(pbn, dict):
        return None
    from mojo.middle.infra_infer import param_boxed_names as _home_boxed_names
    home: set = _home_boxed_names(gen, fs, fname, False)
    if not home:
        return None
    had: bool = fname in pbn
    prev = pbn[fname] if had else None
    merged: set = set(home)
    if had and prev:
        merged = merged | set(prev)
    pbn[fname] = merged
    return (had, prev)


def _restore_home_boxed_params(gen, fname: str, token) -> None:
    """Undo `_seed_home_boxed_params`: put back what `gen` held for `fname` (or remove the row)."""
    if token is None:
        return
    pbn = getattr(gen, '_param_box_names', None)
    if not isinstance(pbn, dict):
        return
    if token[0]:
        pbn[fname] = token[1]
    elif fname in pbn:
        del pbn[fname]


def _foreign_py_classes(gen, module: str) -> set:
    """The imported classes registered in this unit that the Python module `module` does not
    register in its own compile, which it does for a class it imports and constructs."""
    out: set = set()
    _path, _src, _stmts = gen._parsed_import(module)
    if not (_path or '').endswith('.py'):
        return out
    _called: set = set()
    _named: set = set()
    for _n in gimple_exprtypes._walk_ast(_stmts or []):
        if isinstance(_n, CallExpr) and isinstance(_n.func, IdentExpr):
            _called.add(_as_str(_n.func.name))
        elif isinstance(_n, FromImportStmt):
            for _pair in (_n.names or []):
                _named.add(_as_str(_pair[1] or _pair[0]))
    for _k in gen._imported_struct_names:
        if _as_str(_k) not in _called or _as_str(_k) not in _named:
            out.add(_as_str(_k))
    return out


def _definer_in_this_tu(gen, module: str) -> bool:
    """Whether THIS compile's translation unit inline-compiles `module`'s
    definitions itself.

    The two shapes that do: `do_imports` (every import is inlined into the
    one TU) and link mode's `_link_inline_modules` (the imports with no
    dylib behind them — a local sibling's functions/structs/globals are
    compiled into the client TU instead of an extern). Everything else —
    a dylib-backed member like Lib's `warnings`/`_py_warnings`, a module
    reached only through reflection — is EXTERNAL: its definitions were
    emitted by some other compile (a dylib member by
    `build_stdlib_dylib.compile_module_to_c`), and this TU only ever names
    the symbol that compile produced.

    The membership half reads `_link_inline_modules` by the same raw module
    ref the existing membership checks use (`emit_funcs`' bare-import arm,
    `module_shared`'s registration guard): the re-export inline route keys
    the set by `_find_symbol_home_module`'s answer, the very resolver a
    home-signature snapshot's `module` argument is."""
    if getattr(gen, 'do_imports', False):
        return True
    _lim = getattr(gen, '_link_inline_modules', None) or ()
    return _as_str(module) in _lim


def _home_signature_ctypes(gen, module: str, fs) -> list:
    """`_signature_ctypes` of an IMPORTED function's own FunctionDef `fs`
    (defined in `module`), as the DEFINING unit would type it.

    The importer's resolver knows only the structs it has itself registered, so
    a parameter typed with a struct PRIVATE to `module` (never imported here:
    `benchmark._run_impl(opts: _RunOptions)`) falls to the `int64_t` word. The
    definition emits `_RunOptions *`, and the overload suffix is a hash of that
    list, so the caller named a symbol (`..._run_impl_<hash of int64_t>`) the
    definer never defines. A parameter whose annotation names a `struct`
    declared in the home module's own source is therefore `struct Name *` here
    (the tag spelling of the definer's `Name *`; `overload_suffix_for` hashes
    them alike, and an importer has no `Name` typedef to spell).

    The same "as the defining unit would type it" duty covers the
    USAGE-inferred parameters `_param_ctype`'s first tier reads from
    `gen._inferred_param_types[node.name]`: that table is per-compile, and
    this (importer) gen never ran the definer's pre-pass, so an unannotated
    parameter the definer's BODY proves to be a string (`message.format(...)`
    in `_py_warnings._deprecated`) hashed here as `int64_t` while the
    definition emitted `char *` — two suffixes for one function
    (`_py_warnings__deprecated_736984` referenced by warnings.py compiled
    first-in-process vs `..._ab3516` defined by _py_warnings; compiling the
    definer first flipped the importer because the tier-0 published/committed
    stores then answered). Seed the entry from `_infer_param_types(fs)` —
    the definer body's own usage inference, a pure function of the definer's
    source available identically on both sides — for the duration of the
    resolution, restoring any entry this gen already held (its own same-named
    function's). This gen's own node for the name keeps its pre-pass entry
    (call-site grounding included), which the seed must not downgrade. The
    struct-evidence arm of that inference matches field accesses against
    `gen.struct_field_types`, which on this gen holds this unit's structs,
    not the definer's — so the home module's structs (rebuilt from its
    source by `_home_struct_field_table`) are swapped in for the inference,
    this unit's own structs excluded (the definer's table never had them),
    and the table is restored after.
    """
    # S4: the solver answers by the DEFINER's file, so name it while the importer resolves the
    # definer's own FunctionDef (see `_solver_param_adoption`).
    gen._tsolve_param_path = _as_str(gen._parsed_import(module)[0] or '')
    _fname: str = _as_str(getattr(fs, 'name', '') or '')
    _ipt = getattr(gen, '_inferred_param_types', None)
    _seeded = False
    _have_prev = False
    _prev = None
    _own_node = (getattr(gen, '_local_def_nodes', None) or {}).get(_fname) is fs
    if isinstance(_ipt, dict) and _fname and not _own_node:
        _sft = getattr(gen, 'struct_field_types', None)
        _swapped_ft = False
        if isinstance(_sft, dict):
            try:
                _home_ft = _home_struct_field_table(gen, module)
            except Exception:
                _home_ft = {}
            # A class this unit IMPORTED is no more the definer's than one it declares:
            # `a.v = x` in the home of `upd(a, x)` typed `a` as the importer's own `A`.
            _foreign: set = _foreign_py_classes(gen, module)
            if _home_ft or _foreign:
                _local_names = getattr(gen, '_local_struct_names', None) or ()
                _seed_ft: dict = {}
                for _k in _sft:
                    if _k not in _local_names and _k not in _foreign:
                        _seed_ft[_k] = _sft[_k]
                for _k in _home_ft:
                    _seed_ft[_k] = _home_ft[_k]
                gen.struct_field_types = _seed_ft
                _swapped_ft = True
        # The seed must reproduce the DEFINER's own inference, not the
        # importer's. An external definer (a dylib member compiled by
        # compile_module_to_c) runs with do_imports=False/link_imports=False,
        # so its iteration-only parameter falls to the kind-neutral word
        # (`int64_t`): the body-only guess cannot know the caller-side
        # container kind. This (link-mode) importer gen has link_imports=True,
        # which makes the same evidence guess `MojoList *` and hash a suffix
        # the definer never emitted (CODEGEN_dylib_client_inference_seed_
        # divergence). Force the definer's import-off context for the seed when
        # the definer is external; an in-TU definer shares this gen's context.
        _imports_save = None
        if not _definer_in_this_tu(gen, module):
            _imports_save = (getattr(gen, 'do_imports', False),
                             getattr(gen, 'link_imports', False))
            gen.do_imports = False
            gen.link_imports = False
        try:
            try:
                _inferred = gen._infer_param_types(fs) or {}
            except Exception:
                _inferred = {}
        finally:
            if _imports_save is not None:
                gen.do_imports, gen.link_imports = _imports_save
        if _swapped_ft:
            gen.struct_field_types = _sft
        if _inferred:
            if _fname in _ipt:
                _have_prev = True
                _prev = _ipt[_fname]
            _ipt[_fname] = _inferred
            _seeded = True
    # S4: the definition declines the solver's refinement of a parameter its own analysis boxes
    # (`= None` default, a kind test, a body contradiction: `gen._param_box_names`, see
    # `_solver_param_adoption`). That table is per-compile, and this importer never ran the
    # definer's analysis, so it adopted `MojoList *` for a parameter the definition keeps the
    # tagged `int64_t` word: `conflicting types for 'jit_compile_and_execute'` and a symbol hash
    # (`overload_suffix_for`) that differs between the two units. Seed the DEFINER's own boxed
    # set for the duration of the snapshot, restoring what this gen held, exactly as the
    # inferred types above are seeded.
    _pb_tok = _seed_home_boxed_params(gen, fs, _fname) if not _own_node else None
    # The boxed-set seed above closes the solver's EXCLUSION side; the POSITIVE
    # side needs the same discipline, and it cannot be seeded — the solver's
    # evidence is the whole closure's call sites, not a function of the
    # definer's source. For an EXTERNAL definer (`_definer_in_this_tu`
    # False) the compile that emitted the symbol had no solver at all (a
    # dylib member's `compile_module_to_c`), so this gen's adoption would
    # refine parameters the definition never saw and hash a suffix nothing
    # defines: measured, the link-mode `warnings.filterwarnings` client's
    # `_32e796` against the dylib's `_37cfd8` — the dylib-client/definer
    # symbol divergence. The gate
    # stays OPEN when the definer is inline-compiled here — `do_imports`, or
    # a link-mode `_link_inline_modules` member — because there the
    # definition pass runs in THIS closure on THIS gen's solver and adopts
    # the same answer, which is what keeps the two halves on one symbol.
    _gate_prev = getattr(gen, '_tsolve_snapshot_gate', False)
    if not _own_node and not _definer_in_this_tu(gen, module):
        gen._tsolve_snapshot_gate = True
    try:
        pts = gen._signature_ctypes(fs.params, fs)
    finally:
        gen._tsolve_snapshot_gate = _gate_prev
    _restore_home_boxed_params(gen, _fname, _pb_tok)
    if _seeded:
        if _have_prev:
            _ipt[_fname] = _prev
        elif _fname in _ipt:
            del _ipt[_fname]
    gen._tsolve_param_path = ''
    return _upgrade_home_struct_params(gen, module, fs.params, pts)


def _upgrade_home_struct_return(gen, module: str, fname: str, c_ret):
    """`c_ret` for a Python function whose return annotation names a class of its own module,
    when the export scan answered the `int64_t` word (the importer never saw the class): the
    same `struct Name *` the definer returns, so a local bound to the call is typed."""
    # Only where definer and importers share one translation unit: separate per-module units
    # agree on the word ABI, and typing the result there made a local's type depend on order.
    if not gen.do_imports:
        return c_ret
    if not module or not isinstance(c_ret, str) or not gimple_ctypes.TypeLattice.is_word(c_ret):
        return c_ret
    _ue_path = gen._parsed_import(module)[0] or ''
    if not _ue_path.endswith('.py'):
        return c_ret
    _ue_stmts = gen._parsed_import(module)[2] or []
    for _ue_fn in _ue_stmts:
        if isinstance(_ue_fn, gimple_ctypes.FunctionDef) and _as_str(_ue_fn.name) == fname:
            _ue_ra = getattr(_ue_fn, 'return_type', None)
            if isinstance(_ue_ra, str):
                _ue_base = _ue_ra.split('[', 1)[0].strip()
                for _ue_st in _ue_stmts:
                    if isinstance(_ue_st, StructDef) and _as_str(_ue_st.name) == _ue_base:
                        # A pointer to a class whose layout this unit does not have would make
                        # every field access an "undefined type" error: register the layout
                        # first, and keep the word when it cannot be derived.
                        if gen._materialize_imported_struct(module, _ue_base, _ue_base):
                            return 'struct ' + _ue_base + ' *'
                        return c_ret
            break
    return c_ret


def _dotted_home_struct_names(gen, module: str, prefix: str) -> list:
    """The struct names declared by the module that `prefix` names inside `module`'s source
    (`import fire_compiler as N` makes `N` the module `fire_compiler`), as a plain `list[str]`.

    An annotation `fd: N.FunctionDef` names a class of ANOTHER module through that alias; the
    definer types the parameter `FunctionDef *`, but an importer that sees only the dotted text has
    the `int64_t` word, and the two prototypes then conflict in a whole-program unit
    (`mojo_middle_coro__ParamFlow_use_ok`: `FunctionDef *` against `int64_t`)."""
    names: list[str] = []
    target: str = ''
    for _st in (gen._parsed_import(module)[2] or []):
        if isinstance(_st, ImportStmt):
            _alias: str = _as_str(_st.alias or '')
            _mod: str = _as_str(_st.module)
            if _alias == prefix or (_alias == '' and _mod == prefix):
                target = _mod
                break
    if target == '':
        return names
    for _hs in (gen._parsed_import(target)[2] or []):
        if isinstance(_hs, StructDef) and _hs.name:
            names.append(_as_str(_hs.name))
    return names


def _upgrade_home_struct_params(gen, module: str, params, pts: list) -> list:
    """`pts` (the C types of `params`, resolved by an importer) with each word parameter whose
    annotation names a `struct` declared in `module` spelled `struct Name *`, as the definer
    types it. `pts` comes back unchanged when it is not one entry per parameter."""
    params = params or []
    if len(pts) != len(params):
        return pts
    structs = set()
    for _hs in (gen._parsed_import(module)[2] or []):
        if isinstance(_hs, StructDef) and _hs.name:
            structs.add(_as_str(_hs.name))
    out = list(pts)
    for _i, (_pn, _pt) in enumerate(params):
        # `void *` is the other spelling an importer gives a parameter whose class it never
        # saw (`frame: EmitFrame`, `st: FuncState` in emit_infra): the definition takes
        # `EmitFrame *`, and an extern that says `void *` is a hard gcc `conflicting types`
        # in a whole-program unit.
        _slot = _as_str(out[_i])
        if ((gimple_ctypes.TypeLattice.is_word(_slot) or gimple_ctypes.TypeLattice.is_voidp(_slot))
                and isinstance(_pt, str)):
            _base = _pt.split('[', 1)[0].strip()
            if _base in structs:
                out[_i] = 'struct ' + _base + ' *'
            elif '.' in _base:
                _dot: int = _base.rfind('.')
                _tail: str = _base[_dot + 1:]
                if _tail in _dotted_home_struct_names(gen, module, _base[:_dot]):
                    out[_i] = 'struct ' + _tail + ' *'
    return out


def _parsed_import(gen, module: str):
    """(path, source_text, stmts) for an imported module, parsed once and
    cached. (None, '', None) on failure."""
    # `_as_dict`: the field read is erased to int64_t on the self-hosted path
    # (assignment to 'int64_t' from 'MojoList *'), so view it as the dict it is.
    cache = _as_dict(gen._imported_src_cache)
    closure_module = gen.do_imports and module in gen._compiled_modules
    if module not in cache or (closure_module and not cache[module][0]):
        try:
            import imports as _imp
            path = _imp.resolve_source(module) or gen._resolve_test_relative_module(module)
            # Neither helper above resolves a LOCAL PROJECT SIBLING, which
            # is most of what this compiler is asked to compile:
            #
            #  * `imports.py`'s `resolve_source` only understands
            #    MOJO_PATH-relative dotted names (`_find`'s
            #    `name.replace('.', os.sep)` turns a leading dot into a
            #    leading path separator, which `os.path.join` then treats
            #    as absolute and silently DISCARDS the search directory it
            #    was joined onto — `os.path.join('/foo', '/base.mojo') ==
            #    '/base.mojo'`), and
            #  * `_resolve_test_relative_module` only tries the `.mojo`
            #    extension, so a bare `insp` next to a `insp.py` never
            #    matches, and it mis-splits a leading dot into an empty
            #    path component.
            #
            # Both gaps used to be "harmless everywhere else
            # `_parsed_import` is called from" (struct/generic lookups
            # degrade to "not found" the same as any other unresolvable
            # module). They are not harmless, and the first place they
            # turned into a genuine crash was `_register_link_imports`
            # (link mode's `fire build`): failing to resolve `.base` meant
            # `triple` never got registered at all, `f = triple` fell
            # through to the generic "undeclared identifier" placeholder
            # (a literal `0`), and calling through that placeholder
            # (`f(14)`) called a NULL function pointer — `Segmentation
            # fault: 11` (see bugs/CODEGEN_link_mode_from_submodule_import_
            # symbol_value_call_segfault.md). The second was SILENT and is
            # why this is no longer restricted to dotted/closure names: a
            # function-scoped `from _colorize2 import can_colorize` in a
            # sibling `.py` (this compiler's own `Lib/argparse.py`'s
            # `from _colorize import can_colorize`, inside a method) made
            # `_exports` return `(exports={}, from_reflection=False,
            # source=None)`, so the `if source:` fallbacks below all
            # short-circuited, NOTHING was registered, and the call bound
            # to the extern-preamble's `weak` "unavailable in compiled
            # mode" stub — printing into the program's own stdout and
            # returning 0, exit 0 (bugs/hard/CODEGEN_function_scoped_
            # import_module_not_inlined.md, row 0). The module was never
            # inlined because this helper could not find it, not because
            # the single-TU path deliberately skips function-scoped
            # imports.
            #
            # Reuse `_submodule_source_path` (i.e.
            # `_module_candidate_paths`), the do_imports=True inline
            # path's OWN resolver — it anchors at the IMPORTING file's
            # directory and its ancestors, honours recorded
            # `sys.path.insert(...)` dirs, handles the
            # dot-count-as-level Python semantics, and tries `.py` before
            # `.mojo`. It was already correct for every one of these
            # shapes, just gated to dotted/closure names here, which left
            # it inconsistent with `_compile_imported_module`, which calls
            # the same function for EVERY module name. Unconditional
            # because the two resolvers must agree: a name this helper
            # cannot resolve is a name `_compile_imported_module` will
            # not inline either, and that divergence is the whole bug.
            if not path:
                path = gen._submodule_source_path(module)
            if not path and module in ('datetime', '_pydatetime', '_datetime'):
                # Host-Lib LAST-RESORT probe for the parse path only
                # (a20n467): `datetime` is a 331-byte Lib shim
                # re-exporting `date` from `_pydatetime`; neither
                # resolves from any entry outside a CPython checkout,
                # so `_parsed_import` missed, the home walk answered
                # None, and `from datetime import date` recorded no
                # class alias — every read of `date` lowered to the
                # undeclared placeholder 0. Gated to the datetime
                # shim family, deliberately: an earlier ungated probe
                # (tried first) also fed `_publish_imported_class` for
                # `pathlib.Path`, flipping the opaque-char* Path model
                # the path arms assume (struct-published `Path *`
                # parameters made `SOURCE_DIR / filepath` emit a raw
                # numeric division — measured on summarize_stats,
                # triggered by any annotated function ahead of the
                # use in the file). And deliberately NOT in
                # `_module_candidate_paths_from`: broadening there
                # also feeds `_compile_imported_module`'s source
                # location, so Lib modules that previously fell to
                # extern/dylib routes suddenly inline-compiled from
                # host sources and several (contextlib/ipaddress/enum
                # generator bodies) failed link-inline g++ — also
                # measured. Here the probe only lets the SYMBOL-HOME
                # walks read the file; inlining decisions still see
                # no candidate and keep their previous answers.
                _hr_roots = []
                try:
                    import build_stdlib_dylib as _bsdm_hr2
                    _hr_roots = list(_bsdm_hr2._cpython_lib_roots())
                except Exception:
                    try:
                        from host_python import host_stdlib_dir
                        _hr_roots = [host_stdlib_dir()]
                    except Exception:
                        _hr_roots = []
                _hr_parts = module.split('.')
                for _hr_root in _hr_roots:
                    if not _hr_root:
                        continue
                    for _hr_cand in (
                            os.path.join(_hr_root, *_hr_parts) + '.py',
                            os.path.join(_hr_root, *_hr_parts, '__init__.py'),
                            os.path.join(_hr_root, *_hr_parts) + '.mojo'):
                        if os.path.isfile(_hr_cand):
                            path = _hr_cand
                            break
                    if path:
                        break
            src = open(path).read() if path else ''
            _pst = ast_rewriter.rewrite(Parser(py_tokenize(src)).parse_module()) if src else None
            if _pst is not None:
                # A pointer-typed `out` result is a pointer return (see middle/out_result).
                from mojo.middle.out_result import lower_pointer_out_results
                lower_pointer_out_results(_pst)
                from mojo.middle.writable_defaults import synthesize_writable_defaults
                synthesize_writable_defaults(_pst)
                if in_library_dylib(path):
                    ast_rewriter.drop_factory_methods(_pst)
                _cross_module.type_module(_pst, path)
                gen._type_closure_module(_pst, path)
            cache[module] = (path, src, _pst)
        except Exception:
            gimple_ctypes._debug_note('cannot resolve/parse module', module)
            cache[module] = (None, '', None)
    return cache[module]

def _local_sibling_module_exports(gen, module: str):
    """(exports_dict, qualifier) for a `from module import ...` that
    module_loader.load_module() can't resolve because it isn't a
    tracked stdlib/test module — i.e. a LOCAL project sibling file (see
    DYLIB_sibling_import_calls_bind_to_weak_stubs, box.3d/game
    repo). (None, None) when `module` genuinely can't be found anywhere
    (a real external/unmodeled package, or a bare relative import), in
    which case the caller falls back to the existing weak-stub/
    unresolved-alias behavior.

    `fire dylib` (driver.compile_dylib -> build_stdlib_dylib.build)
    compiles each module SEPARATELY — one private GimpleGen instance per
    file, do_imports=False, link_imports=False — so neither
    _register_link_imports (link_imports-only) nor the do_imports
    inline-compile loop's _imported_func_home bookkeeping ever runs for
    this shape; the only registration pass that always runs
    (_emit_stdlib_import_externs, and this gen_module's own "Process
    imports" loop) previously just gave up on any non-stdlib module
    name, degrading a same-dylib sibling to the SAME "genuinely
    external, unmodeled package" weak-stub path real third-party C
    packages use — even though the real definition compiles into the
    very same output dylib (driver._expand_dylib_modules already walks
    the same sibling-import closure to include it). The call sites just
    never learned the sibling's module qualifier, so they emitted an
    UNQUALIFIED call that bound to the weak stub instead of the real
    module-qualified symbol sitting right there in the dylib.

    Resolves via `_parsed_import` — the SAME sibling-resolution
    machinery (imports.resolve_source, falling back to
    _resolve_test_relative_module's walk-up-from-this-file directory
    search) `_find_imported_struct`/`_find_generic_source` already use
    for cross-module struct/generic lookups — then extracts real
    fn/def signatures via module_loader.load_module_from_path (the same
    text-scan logic load_module() itself uses for stdlib/test modules,
    just entry-pointed by file path instead of by stdlib-relative
    module name, since resolve_module_path is deliberately restricted
    to STDLIB_PATH/TEST_PATH and cannot see a project's own local
    files)."""
    path, _src, _stmts = gen._parsed_import(module)
    if not path:
        return None, None
    import module_loader as _mlmod
    exports = _cross_module.typed_exports(_mlmod.load_module_from_path(path), _stmts, path)
    path_key = os.path.abspath(path)
    if gen.do_imports and path_key in gen._inline_module_qualifiers:
        module_key = module.lstrip('.').replace('.', '_').replace('-', '_')
        # See _resolve_import_module_qualifier: a bare relative import
        # (`from . import x`) sanitizes to the empty key, which is the
        # root compile's own module name -- never write '' -> <package>.
        if module_key:
            gen._inline_module_qualifiers[module_key] = gen._inline_module_qualifiers[path_key]
    if gen.do_imports and module in gen._compiled_modules:
        exports = dict(exports)
        for fn in (_stmts or []):
            if not isinstance(fn, FunctionDef):
                continue
            info = exports.get(fn.name, {})
            if not isinstance(info, dict) or not fn.return_type:
                continue
            info = dict(info)
            ret = _sgfs_resolve_ann(gen, fn.return_type)
            if (isinstance(ret, str) and ret.startswith('MojoTuple_')
                    and not _body_builds_struct_tuple(
                            getattr(fn, 'body', None))):
                # The same body-sensitive decision the defining unit's own
                # resolution makes (see module_gen's all-functions loop): a
                # `-> Tuple[...]` return built as a RUNTIME (list-backed)
                # tuple literal is a `MojoList *`, not the synthesized
                # by-value struct — the inlined module's export signature
                # feeds the importer's extern preamble and must agree with
                # the instance TU's prototype (measured 2026-10-21 part 4
                # integration on `split`'s `-> Tuple[String, String]`).
                ret = 'MojoList *'
            pts = gen._signature_ctypes(fn.params, fn, sentinel='MojoList *')
            c_params = [ct + ' ' + pn.lstrip('*')
                        for ct, (pn, pt) in zip(pts, fn.params)]
            info['c_return_type'] = ret
            info['c_parameters'] = c_params
            info['signature'] = ret + ' ' + fn.name + ' (' + (', '.join(c_params) or 'void') + ')'
            exports[fn.name] = info
    qualifier = _mlmod.module_name_for_path(path)
    return exports, (qualifier or None)

def _find_generic_source(gen, module: str, name: str, kind: str = 'fn', depth: int = 0) -> str | None:
    """Source path of the module that DEFINES generic `name` (a free
    function when kind='fn', a struct when kind='struct'), reachable from
    `module` by following `from X import (...)` re-export hops (e.g.
    std.os re-exports listdir from .os = os.mojo). None if not generic."""
    # String key, NOT a `(module, name, kind)` tuple — a tuple set-key is
    # coerced to a boxed int64_t on the self-hosted path so `key in
    # visited` never hits, forcing a full re-scan on every repeat call.
    key = module + '\x1f' + name + '\x1f' + kind
    if key in gen._find_generic_visited:
        return None
    gen._find_generic_visited.add(key)
    if depth > 3 or not module:
        return None
    path, src, mod = gen._parsed_import(module)
    if not src:
        return None
    # `source_declares` / `name_in_import_list`, not regexes built around the
    # name: the compiled compiler has no run-time regex engine (see
    # `source_decl_ends`), so both searches answered 0 there.
    _heads = ['struct'] if kind == 'struct' else ['fn', 'def']
    if gimple_ctypes.source_declares(src, _heads, name, '['):
        return path
    # Flat [mod0, names0, mod1, names1, ...] scan instead of two
    # `re.finditer(...)` loops with `mm.group(1)/.group(2)` — the
    # self-hosted backend has no lowering for `re.finditer` (emits
    # `mojo_unsupported_iter`, loop body runs zero times) nor for
    # `.group(n)` with an argument, so on the compiled path re-export
    # hop resolution here was silently dead.
    _fi = _scan_from_imports_flat(src)
    _j = 0
    while _j < len(_fi):
        _fmod = _fi[_j]
        _fnames = _fi[_j + 1]
        _j += 2
        if gimple_ctypes.name_in_import_list(_as_str(_fnames), name):
            r = gen._find_generic_source(gen._abs_module(_fmod, module), name, kind, depth + 1)
            if r:
                return r
    return None

def _struct_method_overload_ids(stmt: StructDef) -> list:
    """Overload-id per method, aligned with stmt.methods. Must match the
    emission loop in gen_module so the method's C symbol, its closure-lookup
    key (current_func_name), and the pre-pass closure registration all agree.
    Empty string for a non-overloaded method. A @staticmethod (no `self` use)
    so reflect.py's collect_exports can call the exact same logic when
    building each method's exported C symbol — reflect.py previously used a
    bare `Struct_method` name unconditionally, which silently diverged from
    this hash-suffix scheme for any overloaded method and produced a
    reflection-table entry (and forward-declared `extern` in the dylib's
    merged reflect table) pointing at a symbol nothing ever defines.

    `stmt: StructDef` is load-bearing for the self-hosted build, not
    decoration: unannotated, `stmt` compiles to an opaque int64_t, so
    `stmt.methods` resolves through `_known_field_type('methods')` — which
    is AMBIGUOUS (`MojoList *` on StructDef/TraitDef, `MojoDict *` on the
    interpreter's runtime MojoClass) and therefore answers None. The loop
    then fell to the runtime dict-or-list dispatch whose dict branch binds
    the loop variable as `char *`, so `m.name` hit `_lower_MemberExpr`'s
    pathlib `.name`->basename special case and every method collapsed onto
    ONE `counts` key. Compiled mojoc consequently believed every method of
    every struct was overloaded and emitted `Counter___init___0` /
    `Counter_inc_0_2` / `Counter_get_0_3` where the reference emits plain
    `Counter___init__` / `Counter_inc` / `Counter_get`."""
    counts = {}
    for m in stmt.methods:
        # `_as_funcdef_node`: same static-view requirement as the `stmt:
        # StructDef` annotation above — `m` is an untyped list element, so
        # `m.name`/`m.params` otherwise lower through runtime dispatch. When
        # `.params` came back as the miss sentinel, EVERY overload of a name
        # hashed `_param_sig_str(())` to the SAME id (`CStringSlice___
        # init___cbf29c`, then `_cbf29c_2`/`_3` disambiguation) where the
        # reference emits distinct `_d264de`/`_76edc3`/`_10ada0`.
        m = _as_funcdef_node(m)
        counts[m.name] = counts.get(m.name, 0) + 1
    used: dict = {}
    ids = []
    for m in stmt.methods:
        m = _as_funcdef_node(m)
        oid = ''
        if counts[m.name] > 1:
            oid = gimple_ctypes._method_overload_id(tuple(m.params or []), stmt.name, m.name)
            seen = used.setdefault(m.name, {})
            c = seen.get(oid, 0)
            seen[oid] = c + 1
            if c > 0:
                oid = f"{oid}_{c + 1}"
        ids.append(oid)
    return ids

def _struct_is_local(gen, struct_name: str) -> bool:
    """Whether `struct_name` identifies a struct THIS gen owns.

    Once module_gen's collision pass has run it leaves `_local_struct_cnames`
    (the cnames — C identities — of this module's SOURCE-DECLARED StructDefs),
    and the test must key on that identity: a local class whose bare name
    lost a cross-module collision was renamed (`_local_cname_map`), so its
    bare source name now names the imported winner, not this module's struct.
    The cname set deliberately does NOT include the generic instantiations
    `elab_intu` materialized in this TU: those are not this module's classes,
    and their method symbols stay BARE on purpose — that is the spelling the
    CAS object's own `module_name=''` elaboration build emits for the same
    instantiation, and qualifying them here would break that agreement (see
    the position comment above `_elab_intu.run` in module_gen). Before the
    collision pass, or on a gen that never runs it (synthetic gens in the
    self-host method-symbol tests), fall back to the source-name set."""
    _local_cnames = getattr(gen, '_local_struct_cnames', None)
    if _local_cnames is None:
        return struct_name in getattr(gen, '_local_struct_names', ())
    return struct_name in _local_cnames


def _struct_method_qualifier(gen, struct_name: str) -> str:
    """Home-module prefix for struct_name's method C symbols, or '' when
    no real module identity should apply.

    struct_name may be either a struct DEFINED in the module currently
    being compiled (self.module_name — already correct and unique per
    stdlib source file, see build_stdlib_dylib.py's use of
    module_loader.module_name_for_path) or one reached via `from X
    import Struct` and registered into _imported_struct_home (see the
    import-registration block that populates _imported_typedef_structs,
    and _register_reflected_struct for the dylib-reflection-only case).
    The imported case is checked first since an imported name is by
    definition not locally defined.

    Self-hosting exemption: gated on the file CURRENTLY being compiled
    being one of this repo's own .py sources, NOT on `self.module_name`
    being empty — module_name is NOT reliably empty for a self-hosted
    file: do_imports=True's _compile_imported_module recursion passes a
    real dotted-module-name-derived module_name for EVERY imported
    module, including when fire.py's own self-hosting bootstrap pulls in
    gimple_codegen.py/monomorphize.py/etc. as sibling imports of ITSELF
    (confirmed regression: those nested compiles got
    module_name='gimple_codegen'/'monomorphize', producing calls like
    `gimple_codegen_Parser___init__` that the hardcoded self-host tables
    — which assume bare names — don't recognize, breaking
    `make check-selfhost`).

    Deliberately narrower than the `_is_selfhost_file` path-only check
    used elsewhere (~13130) for the hardcoded field/method tables: that
    check alone (just "is this file under the repo directory") ALSO
    matches ordinary .mojo test fixtures written into runtime/ by the
    test suite (e.g. test_module_cache.py's rs_cnt.mojo, itself under
    this same repo tree) — confirmed regression: it wrongly suppressed
    qualification for a real user struct (Counter) with no connection to
    the self-hosting bootstrap at all. The self-hosting bootstrap is
    always this compiler's own Python implementation, always .py — no
    .mojo source is ever part of it — so requiring a .py extension here
    (in addition to the directory check) distinguishes the two exactly.

    Synthetic cross-module ABI types exemption: `Span` is unconditionally
    seeded into struct_field_types (gen_module, NOT gated on
    _is_selfhost_file, unlike every other hardcoded entry there — see
    that seed's own comment) as a compiler-synthesized fat-pointer
    convenience type, not a real struct owned by any one module's
    source. Its `.unsafe_ptr()`/`.__len__()` calls fall through to a
    SEPARATE, older "utility stub" fallback-declaration mechanism (the
    `_util_pairs` table, unrelated to this composer) that always
    forward-declares a single, permanently bare `Span_unsafe_ptr(...)`
    shared across every compile — confirmed regression: qualifying the
    CALL SITE only (there's nothing to qualify on the definition side;
    Span has no real source module) produced a call to
    `<qualifier>_Span_unsafe_ptr` with no matching declaration anywhere,
    since the stub table still (correctly, for this shared synthetic
    type) emits the bare name. Exempt it the same way MojoList/MojoDict
    (the other synthetic runtime-representation types) are naturally
    exempt by never going through struct-method mangling at all."""
    if struct_name == 'Span':
        return ''
    # An already-QUALIFIED struct cname (a same-bare-name collision loser's;
    # see `_struct_cname_by_id` in GimpleGen.__init__) carries its own module
    # prefix, so it must compose to `{cname}_{method}` with NOTHING prepended.
    # Prefixing again would name the symbol `mod_b_mod_b_Dialog___init__`,
    # which nothing defines — and answering '' is exactly what keeps such a
    # struct's method symbols byte-identical to what this codegen emitted for
    # it before the collision fix, since the pre-fix spelling was already
    # `{qualifier}_{Name}_{method}`.
    if struct_name in getattr(gen, '_struct_qualified_cnames', ()):
        return ''
    # GimpleGen: same shape of exemption as Span just above, for a
    # different reason. GimpleGen genuinely DOES have a real home module
    # (gimple_codegen.py) and a normal per-file compile of THAT file
    # correctly finds it via `_local_struct_names` (tier 1 below),
    # qualifying its `overload_suffix`/`overload_suffix_for`/etc. methods
    # as `gimple_codegen_GimpleGen_*` — but GimpleGen is also registered
    # as a SYNTHETIC struct (`_selfhost_register_gimplegen`) for every
    # OTHER gimple_*.py file's own compile (so `gen`/`self` params can be
    # typed `GimpleGen *`), and those OTHER files never see a real
    # `from gimple_codegen import GimpleGen`-shaped import to populate
    # `_imported_struct_home` with a matching qualifier — they fall
    # through to this function's own trailing bare `return ''` instead.
    # Removing the old blanket "any self-hosting file -> bare" override
    # (see _func_qualifier's matching comment) exposed exactly this:
    # confirmed via `make check-selfhost` linker errors ("_GimpleGen__
    # overload_suffix"/"_GimpleGen_overload_suffix_for" referenced but
    # undefined, the real bodies emitted as `gimple_codegen_GimpleGen_*`
    # only when gimple_codegen.py itself is the file being compiled).
    # GimpleGen's own methods must be bare EVERYWHERE, consistently,
    # regardless of which file references or defines them — the same
    # requirement Span has, just for a different underlying reason.
    if struct_name == 'GimpleGen' and getattr(gen, '_selfhost_gimplegen_registered', False):
        return ''
    # Every source below can hand back a raw module_name — which, for a
    # DOTTED package import (`import pkg.helper as m`, module_name ==
    # "pkg.helper"), contains '.' characters that are not valid in a C
    # identifier. _func_qualifier (the free-function analog of this
    # method) already sanitizes for exactly this reason (BUG-2026-049);
    # this struct-method sibling was missed at the time, so a struct
    # DEFINED in a dotted-package module (e.g. `compiler.ast_rewrite`)
    # got an unsanitized qualifier like "compiler.ast_rewrite" here,
    # producing an invalid C function name
    # (`compiler.ast_rewrite_Rewriter__rewrite_param_list_ids`) that
    # GCC's parser chokes on at the literal '.' — and, once desynced,
    # goes on to misparse unrelated later lines in the same function
    # (BUG-2026-052: the "'compiler' undeclared" errors reported deep
    # inside a docstring are that parser desync, not a real reference to
    # an undefined symbol). See _func_qualifier's own comment for the
    # same fix applied to the free-function case.
    def _sanitize_qualifier(q):
        # `module_qualifier` (mojo/middle/module_shared.py) owns the string
        # rule — leading dots stripped BEFORE the '.'->'_' substitution,
        # since a raw relative-import spelling (`.base`) would otherwise
        # sanitize to `_base` while `_emit_stdlib_import_externs`' own
        # relative-import resolution already produced `base`. See that
        # function's docstring for the full failure mode the divergence
        # caused and the three other copies this one replaces. Kept as a
        # one-line wrapper so the struct- and free-function qualifiers read
        # identically instead of re-spelling the chain.
        #
        # Imported HERE, not at module scope, and that is load-bearing rather
        # than a micro-optimization: `module_shared` imports
        # `_resolved_export_entry` from THIS module at its own top level, so a
        # module-scope import back is a cycle and whichever of the two the
        # process happens to reach first fails. The measured symptom was the
        # formal build path refusing every program:
        #
        #   formal/model.py `runtime_abi` -> `import reflect` ->
        #   `gimple_codegen` -> `mojo.backend_gimple.emit_methods` ->
        #   `emit_funcs` -> `mojo.middle.module_shared` -> (line 29)
        #   `mojo.middle.funcs_shared` -> (this import) `module_qualifier`
        #   ImportError: cannot import name 'module_qualifier' from
        #   partially initialized module 'mojo.middle.module_shared'
        #
        # — i.e. the cycle closed on the one path that has no other way in.
        # `mojo/backend_gimple/emit_resolve.py` already imports the same name
        # at its use site for the same reason; the direction that stays
        # top-level is `module_shared` -> `funcs_shared`.
        from mojo.middle.module_shared import module_qualifier
        return module_qualifier(q)
    # NOT an early self-hosting-file bare short-circuit — see the free-
    # function sibling `_func_qualifier`'s matching comment: unconditionally
    # bare-ifying every struct reference from a self-hosting-flagged file
    # broke a genuine cross-module reference to a struct defined in a
    # DIFFERENT, non-self-hosting submodule (a downstream project's own
    # nested package). Removing it is a no-op for genuine self-hosting-
    # internal references (falls through to this function's own trailing
    # `return ''`) while letting a real `_imported_struct_home` resolution
    # win when one exists.
    # A struct genuinely DECLARED in the file currently being compiled
    # (gen_module's _local_struct_names, set once per GimpleGen instance
    # from that instance's own top-level stmts) always wins THIS
    # instance's own qualifier, checked BEFORE the shared, whole-
    # program `_imported_struct_home` registry below. `_imported_struct_
    # home` is keyed purely on bare struct name and shared across every
    # nested temp_gen in the whole transitive closure — when a locally-
    # defined class happens to share a bare name with an unrelated (or,
    # as here, a genuine base-class) struct some OTHER module in the
    # closure legitimately registered there, checking it first
    # mislabels THIS module's own struct as belonging to that OTHER
    # module, qualifying its methods with the WRONG (foreign) prefix.
    # Concrete real-world repro: `Lib/mailbox.py` defines its own
    # `class Message(email.message.Message):` — both classes are
    # legitimately named "Message" (a genuine subclass relationship,
    # not a coincidence), and `_merge_struct_inheritance` correctly
    # splices the base's own (shared, by-reference) FunctionDef method
    # objects into mailbox.py's derived struct's own `.methods` list so
    # each concrete struct gets its own callable copies (no C++ vtable
    # here). But with the OLD priority order, mailbox.py's own "Message"
    # struct-method-emission loop looked up `_imported_struct_home
    # ['Message'] == 'email.message'` (registered when Phase 0 compiled
    # the REAL imported email.message.Message) and reused THAT
    # qualifier for its own struct too — emitting EVERY one of
    # mailbox.py's own Message methods (both genuinely inherited ones
    # and its own locally-overridden ones like `__init__`) under the
    # exact same C symbols
    # (`email_message_Message___str__`/`___init__`/...) the real
    # email.message.Message module already emits once for itself,
    # producing ~45 GCC "redefinition of ..." errors in the SAME
    # translation unit (see bugs/CODEGEN_generator_function_Lib_
    # mailbox.md / bugs/hard/CODEGEN_same_bare_name_struct_collision_
    # across_modules.md). Reordering only changes behavior for this
    # exact ambiguous case (name present in BOTH _local_struct_names
    # AND _imported_struct_home simultaneously) — the overwhelmingly
    # common case where only one of the two is true is completely
    # unaffected, since a struct's OWN compiling temp_gen registers
    # ITS OWN `module_name` into `_imported_struct_home` under the same
    # value `_local_struct_names`-based qualification would produce
    # anyway (see `_compile_imported_module`'s Phase 0 registration),
    # so the two branches agree whenever there's no real collision.
    # The local test keys on the struct's C identity (cname) once the
    # collision pass has assigned one (see `_struct_is_local`).
    if _struct_is_local(gen, struct_name):
        return _sanitize_qualifier(gen.module_name) or ''
    # Only apply an IMPORTED module's qualifier to a struct genuinely
    # reached via `from X import Struct` and registered into
    # _imported_struct_home (or the dylib-reflection-only case) — never
    # as a guess for a name this compile doesn't recognize as either
    # local or (registered-)imported. An imported struct _register_
    # imported_structs' narrow registration gate missed must stay
    # unqualified (the historical, safe behavior) rather than get
    # mislabeled as belonging to this module.
    home = getattr(gen, '_imported_struct_home', None)
    if home and struct_name in home:
        return _sanitize_qualifier(home[struct_name])
    return ''


# ---------------------------------------------------------------------------
# Module-qualified struct IDENTITY (same-bare-name collisions across modules)
# ---------------------------------------------------------------------------

def _sanitize_cname_qualifier(q):
    """The C-identifier form of a module qualifier. Deliberately the same
    transformation as `_struct_method_qualifier`'s own `_sanitize_qualifier`
    just above, so a qualified struct cname and a qualified method symbol of
    the same struct always agree: `{cname}_{method}` and
    `{qualifier}_{Name}_{method}` are the same string."""
    return q.lstrip('.').replace('.', '_').replace('-', '_') if q else q


def _resolve_struct_cname(gen, name: str, home: str = '') -> str:
    """The C identity (`cname`) a reference to the class spelled `name`
    resolves to, optionally disambiguated by the MODULE it was reached
    through.

    With no `home`, this is the historical answer: the bare name for every
    struct that never collided, and the WINNER's cname for one that did
    (`_struct_cname_of_name`). With a `home` module qualifier, a class owned
    by THAT module resolves to its own cname instead — the whole point:
    `mod_b.Dialog(...)` must construct mod_b's `Dialog`, not whichever of two
    same-named classes won the bare-name race.

    Returns the bare `name` unchanged when nothing is registered for it, so
    this is safe to call on any name (a builtin, a local, a not-yet-scanned
    struct) and degrades exactly to the pre-existing behaviour."""
    if not name:
        return name
    if home:
        _q = _sanitize_cname_qualifier(home)
        if _q:
            _hit = getattr(gen, '_struct_cname_by_home', None)
            if _hit:
                _v = _hit.get(_q + '::' + name)
                if _v:
                    return _v
    _owner = getattr(gen, '_struct_cname_of_name', None)
    if _owner:
        _v2 = _owner.get(name)
        if _v2:
            return _v2
    return name


def _ctor_cname_via_module(gen, binding: str, name: str) -> str:
    """`_resolve_struct_cname` keyed by the module a qualified-constructor
    receiver (`mod_b.Dialog(...)`) actually names.

    `binding` is the SOURCE-LEVEL spelling of the receiver, which is a LOCAL
    alias, not necessarily the module's own name (`import mod_b as mb` binds
    `mb`). `imported_symbols[binding]['module']` resolves the alias back to
    the real module — the key `_struct_cname_by_home` was registered under. A
    binding with no recorded module (a builtin, a local name) resolves to the
    bare name, the historical answer."""
    _info = getattr(gen, 'imported_symbols', None)
    if _info:
        _e = _info.get(binding)
        if isinstance(_e, dict):
            _m = _e.get('module')
            if _m:
                return _resolve_struct_cname(gen, name, _m)
    return _resolve_struct_cname(gen, name)


# ---------------------------------------------------------------------------
# Dependencies extracted with the shared API (originally gimple_gen_funcs.py)
# ---------------------------------------------------------------------------

# --- dependency _selfhost_gen_self_param_ctype (from gimple_gen_funcs.py) ---
def param_default_pairs(d) -> list:
    """`[(name, default_node), ...]` of a `param_defaults` dict, in order, built
    by an explicit loop over the keys. `[(k, v) for k, v in d.items()]` and
    `list(d.items())` box each pair's slots on the self-hosted path: the
    recorded defaults came out as a list holding the integer 2, and
    `lower_struct_method_call` indexed `[1]` of it (a SIGSEGV for any program
    calling a defaulted GimpleGen method)."""
    pairs = []
    dd = _as_dict(d)
    for k in dd:
        pairs.append((_as_str(k), dd[k]))
    return pairs


def _selfhost_gen_self_param_ctype(gen, pname, ptype, node) -> str | None:
    """Self-hosting bootstrap only: in this compiler's OWN extracted GIMPLE
    backend modules (`gimple_*.py`), the former `GimpleGen` methods now live
    as module-level functions whose first parameter is the `GimpleGen`
    instance, conventionally named `gen` (`gimple_gen_*.py` / `gimple_cpp_*.py`)
    or `self` (`gimple_module_gen.py`'s `gen_module_impl`). Those params carry
    no annotation, so the generic resolver boxes them to opaque `int64_t` —
    and then EVERY `gen.<field>` / `gen.<method>(...)` inside the function
    lowers to a stubbed no-op or a runtime `_mojo_dispatch_getattr`, gutting
    the function body in the self-hosted binary (the compiled `compile_to_gimple`
    silently produced an empty `.ci` for every input; see doc/architecture.html
    §6 "roadmap to remove the shim"). Typing that first param as the real
    `GimpleGen *` struct pointer restores static field/method resolution.

    Narrow by construction: only an UNANNOTATED FIRST parameter named exactly
    `gen`/`self`, only for a function that IS actually one of this
    compiler's own extracted backend helpers, and only when `GimpleGen`
    is actually a registered struct in this compile.

    Originally checked `gen._current_filename`'s basename/directory instead
    of the function-name-index membership below — WRONG: `gen` here is
    WHICHEVER temp_gen happens to currently be compiling SOME file, not
    necessarily the file `node` (the function whose param we're typing) was
    itself defined in. A direct measurement (MOJO_DEBUG_SELFHOST_GEN,
    instrumenting the old file-based check) on a real `--dump-full fire.py`
    run showed every single rejection was `bad_basename` — meaning this
    function gets asked to type a gen/self param belonging to a
    gimple_gen_*.py-defined helper WHILE `gen._current_filename` is set to
    some OTHER, non-"gimple"-prefixed file (fire_compiler.py, module_
    loader.py, myinterpreter.py, fire.py, ...) that merely REFERENCES that
    helper — e.g. during a signature/forward-decl computation triggered
    from that other file's own compile, which then gets cached (`func_
    param_types` etc, shared dicts, first-computation-wins) and never
    recomputed once the helper's OWN home-file compile runs. Measured
    effect: only ~12 of 345 gen/self-first-param functions ended up typed
    `GimpleGen *` in the final output despite `_selfhost_gimplegen_
    registered` being True and the directory check passing on EVERY single
    call (only `bad_basename` ever fired) — confirming the file-identity
    check, not the registration-timing, was the actual gap.
    `_selfhost_extracted_fn_index()` already answers "is this function name
    one of the ones actually found, by a genuine `gimple_*.py` file scan, to
    have an unannotated gen/self first param" — independent of whichever
    gen happens to be asking. Using that instead fixes the false rejections
    without weakening the check at all (a name NOT in that index still
    correctly returns None)."""
    if not _ann_absent(ptype):
        return None
    bare = pname.lstrip('*')
    if bare not in ('gen', 'self'):
        return None
    ps = getattr(node, 'params', None) or []
    if not ps or ps[0][0].lstrip('*') != bare:
        return None
    # The registration check is FIRST because it is the only CHEAP one, and
    # because the next step is not: `_selfhost_extracted_fn_index()` builds
    # its index by running the full parser + ast_rewriter over every
    # `gimple_*.py` / `mojo/middle` / `mojo/backend_gimple` file. This
    # function is asked about a `gen`/`self` first param on essentially every
    # parameter of every function in EVERY compile, but
    # `_selfhost_gimplegen_registered` is only ever set for an entry point
    # under this compiler's own source dir (see gimple_codegen's own comment
    # where it is set). So on every ordinary user/stdlib compile the old order
    # built that index and then threw the answer away at the guard that used
    # to sit below. Pure reordering of two independent, side-effect-free
    # conditions: both must hold, so the result is unchanged, and the index is
    # now simply never built when it cannot be used. Verified the index really
    # is skipped now (its cache key stays absent after a whole
    # Lib/contextlib.py compile) and that it still builds when it is needed.
    # (Found by a cProfile of Lib/contextlib.py, which attributed 21s of
    # cumtime to this index build — 715 calls with py_tokenize / parse_module
    # / _rewrite_node underneath. cProfile inflates that heavily: timing the
    # build directly gives ~1.5s for 448 entries, so the real win is ~1.5s
    # per process, paid once. Small but free, and a larger fraction of a
    # quick `fire.py build small.mojo` than of a whole-stdlib sweep. See
    # the `_walk_ast` re-scan bug (fixed; the remaining per-level costs are
    # the struct self-assign scan memo and the text join, both landed in
    # the same commit).)
    #
    # The flag itself: set once the GimpleGen registry pre-pass has run for
    # this (shared) compile — see _selfhost_register_gimplegen in
    # gimple_codegen.py, which parses `class GimpleGen`, unions in the fields
    # the extracted backend helpers bind (`_selfhost_scan_gimplegen_extra_
    # fields`), routes the synthetic StructDef through
    # `_imported_typedef_structs`, and locks a frozen `GimpleGen_*` signature
    # table via `_selfhost_locked_param_types`. Without that, typing `self` as
    # a struct pointer just trades "silently stubbed" for hard arity /
    # pointer-vs-int errors at every `self.<method>()` call site.
    if not getattr(gen, '_selfhost_gimplegen_registered', False):
        return None
    if getattr(node, 'name', None) not in _selfhost_extracted_fn_index():
        return None
    return 'GimpleGen *'

# --- dependency _sgfs_resolve_ann (from gimple_gen_funcs.py) ---
def _sgfs_resolve_ann(gen, _ann: str) -> str:
    """`gen._resolve_type(_ann)`, but checking the compiler's own FIXED
    AST-node classes (FunctionDef, VarDecl, ...) FIRST — these are real
    Python classes always importable from `gimple_ctypes`/`fire_compiler`,
    unlike an arbitrary user struct, which only becomes a known name once
    something registers it into the (deliberately near-empty, for this
    frozen-sig pass) `gen.struct_field_types`. Without this, an explicitly
    annotated `func: FunctionDef` parameter on one of `class GimpleGen`'s
    own methods (e.g. the `_infer_local_var_types` delegate) resolved to
    plain `int64_t` — `_resolve_type`'s `ann in gen.struct_field_types`
    check is correctly deterministic in general, but FunctionDef hadn't
    been registered into THIS root gen's struct_field_types yet at the
    point this one-time frozen-sig scan runs. That untyped `func` then made
    every `isinstance(node, ...)` check inside `_infer_local_var_types`'s
    own nested node-scanning closure operate on an opaque int64_t instead
    of a real AST-node pointer — for at least one real VarDecl node, the
    isinstance dispatch landed in the wrong elif branch (MultiAssignStmt)
    and read a garbage `.targets` field, SIGSEGV in strcmp on virtually any
    compiled program with at least one local variable, once the unrelated
    `_ensure_bool_cond` fix (see its own docstring) stopped an earlier
    crash from masking this one."""
    if _ann in _parser_node_class_names():
        return f"{_ann} *"
    return gen._resolve_type(_ann)


# `{class name}` of every class `mojo.middle.types` (`gimple_ctypes`) binds --
# the ones it imports from `fire_compiler` and the ones it defines -- read from
# the PARSED sources rather than from the live module (`getattr(gimple_ctypes,
# name)` + `isinstance(.., type)`): a module attribute looked up by a run-time
# string is something the self-hosted compiler cannot do, so there every
# `node: CallExpr` parameter of a GimpleGen delegate came out `int64_t` while
# the reference typed it `CallExpr *`. The parsed answer is the same in both,
# and it is cached for the process like every other source scan here.
_PARSER_NODE_CLASSES: dict = {}


def _parser_node_class_names() -> dict:
    """`{name: True}` for the classes `gimple_ctypes` binds."""
    _hit = _PARSER_NODE_CLASSES.get('names')
    if _hit is not None:
        return _hit
    import gimple_codegen
    _sd = _as_str(gimple_codegen._SELFHOST_DIR)
    # Validate the directory this module-global read handed back: on the
    # compiled path it can arrive corrupted (`<tree>/\x01`, gate-ab-native
    # class C -- the same unreliable object-graph read class A's
    # `_extra_no_mangle` took), and the join below then named a file in a
    # directory that does not exist. A compiler tree is recognised by
    # `fire_compiler.py` beside it (the `_is_compiler_root` marker);
    # when the read fails that test, recompute the directory through
    # `module_loader.compiler_source_dir` -- the ONE function both
    # `_SELFHOST_DIR` and module_loader's own gate answer from -- and
    # keep the original read if even that cannot answer. The reference
    # path never takes the fallback (its read is valid by construction).
    if not os.path.isfile(os.path.join(_sd, 'fire_compiler.py')):
        _sd_fb = ''
        try:
            import module_loader
            _sd_fb = _as_str(module_loader.compiler_source_dir('<bootstrap>'))
        except Exception:
            _sd_fb = ''
        if os.environ.get('MOJO_DEBUG'):
            gimple_ctypes._debug_note(
                '_parser_node_class_names _SELFHOST_DIR rejected',
                f'read={_sd!r} fallback={_sd_fb!r}')
        if _sd_fb and os.path.isfile(os.path.join(_sd_fb, 'fire_compiler.py')):
            _sd = _sd_fb
    elif os.environ.get('MOJO_DEBUG'):
        gimple_ctypes._debug_note(
            '_parser_node_class_names _SELFHOST_DIR', f'read={_sd!r}')
    _fc_classes: dict = {}
    for _st in _selfhost_parsed_source(os.path.join(_sd, 'fire_compiler.py')):
        if isinstance(_st, StructDef):
            _fc_classes[_as_str(_st.name)] = True
    _names: dict = {}
    _types_src = os.path.join(_sd, 'mojo', 'middle', 'types.py')
    for _st in _selfhost_parsed_source(_types_src):
        if isinstance(_st, StructDef):
            _names[_as_str(_st.name)] = True
        elif (isinstance(_st, FromImportStmt)
                and _as_str(getattr(_st, 'module', '')) == 'fire_compiler'):
            for _entry in (getattr(_st, 'name_alias_strs', None) or []):
                _nm = _as_str(gimple_ctypes._fi_name(_entry))
                if _nm in _fc_classes:
                    _names[_nm] = True
    _PARSER_NODE_CLASSES['names'] = _names
    return _names

def _is_parser_dataclass_name(name: str) -> bool:
    """Is `name` one of the `@dataclass` node classes `gimple_ctypes` binds?

    The by-name form of `isinstance(getattr(gimple_ctypes, name, None), type) and
    dataclasses.is_dataclass(...)`, which the self-hosted compiler answers False for
    EVERY name (its module getattr has no class to hand back), so `_infer_param_types`'
    struct-evidence match kept all 58 AST layouts and `lambda it: it.name` (a field
    every node has) matched no single struct (funcs/13). `Parser` and `TypeLattice`
    are bound there too but are not dataclasses."""
    if name == 'Parser':
        return False
    if name == 'TypeLattice':
        return False
    return name in _parser_node_class_names()


# --- dependency _ris_base (from gimple_gen_funcs.py) ---
def _ris_base(ann) -> str:
    """Hoisted out of `_register_imported_structs` — see `_ris_collect`'s
    docstring for why."""
    return ann.split('[', 1)[0].split('.')[0].strip() if isinstance(ann, str) else ''

# --- dependency _scan_from_imports_flat (from gimple_gen_funcs.py) ---
# Source text -> its `from X import ...` list. `_find_generic_source` asks once per (module, name, kind) it
# hops through, and each ask re-split and re-stripped the whole source line by line (millions of permanent
# strings in a whole-closure compile). Callers only read the list.
_FROM_IMPORTS_MEMO: dict[str, list] = {}


def _scan_from_imports_flat(src: str) -> list:
    if src in _FROM_IMPORTS_MEMO:
        return _FROM_IMPORTS_MEMO[src]
    res: list = _scan_from_imports_flat_uncached(src)
    _FROM_IMPORTS_MEMO[src] = res
    return res


def _scan_from_imports_flat_uncached(src: str) -> list:
    """Every `from X import ...` in `src` as a flat list
    [mod0, names0, mod1, names1, ...] — a flat list (not a list of
    2-tuples, not a tuple return) so the self-hosted backend can iterate
    it by index without boxing. A parenthesised, multi-line import list
    (`from X import (\n a,\n b,\n)`) is joined into one names string.

    The matching `)` of a parenthesised list is found by a depth-counted
    scan that skips `#` comments and quoted string literals, so a `)` inside
    either (e.g. a TODO/JIRA id in a comment) cannot truncate the list — the
    same hazard `elaborate._bracket_depth_by_line` documents and solves for
    source text.
    """
    out: list = []
    lines = src.split('\n')
    _i = 0
    _n = len(lines)
    while _i < _n:
        _ln = lines[_i].strip()
        _i += 1
        if not _ln.startswith('from '):
            continue
        _rest = _ln[5:]
        _p = _rest.find(' import')
        if _p < 0:
            continue
        _mod = _rest[:_p].strip()
        _names = _rest[_p + 7:].lstrip()
        if _names.startswith('('):
            depth = 1
            _in_str = None  # None, or '"', "'", '"""', "'''", '`'
            _collected = []
            _done = False
            _first = True
            _seg = _names[1:]
            while not _done:
                if _first:
                    _s = _seg
                    _first = False
                else:
                    if _i >= _n:
                        break
                    _s = lines[_i]
                    _i += 1
                _j = 0
                _sn = len(_s)
                while _j < _sn and not _done:
                    _c = _s[_j]
                    if _in_str:
                        if _in_str in ('"""', "'''"):
                            if _s.startswith(_in_str, _j):
                                _collected.append(_in_str)
                                _j += 3
                                _in_str = None
                                continue
                        else:
                            if _c == '\\' and _in_str != '`':
                                _collected.append(_c)
                                if _j + 1 < _sn:
                                    _collected.append(_s[_j + 1])
                                    _j += 2
                                else:
                                    _j += 1
                                continue
                            if _c == _in_str:
                                _in_str = None
                        _collected.append(_c)
                        _j += 1
                        continue
                    if _c == '#':
                        break
                    if _s.startswith('"""', _j) or _s.startswith("'''", _j):
                        _in_str = _s[_j:_j + 3]
                        _collected.append(_in_str)
                        _j += 3
                        continue
                    if _c in ('"', "'", '`'):
                        _in_str = _c
                        _collected.append(_c)
                        _j += 1
                        continue
                    if _c in '([{':
                        depth += 1
                        _collected.append(_c)
                        _j += 1
                        continue
                    if _c in ')]}':
                        depth -= 1
                        if depth == 0:
                            _done = True
                            break
                        _collected.append(_c)
                        _j += 1
                        continue
                    _collected.append(_c)
                    _j += 1
                if not _done and _in_str is not None and _in_str not in ('"""', "'''"):
                    _in_str = None
            _names = ''.join(_collected)
        out.append(_mod)
        out.append(_names)
    return out


# ---------------------------------------------------------------------------
# Dependencies extracted with the shared API (originally gimple_gen_funcs.py)
# ---------------------------------------------------------------------------


# --- dependency _selfhost_extracted_fn_index (from gimple_gen_funcs.py) ---
def _selfhost_extracted_fn_index() -> dict:
    """`{fn_name: FunctionDef}` for every top-level `def fn(gen|self, ...)`
    across this compiler's implementation sources (root `gimple_*.py` +
    `mojo/middle` + `mojo/backend_gimple`) — the extracted helper that a
    `class GimpleGen` delegate method `return <alias>.<fn>(self, ...)`
    forwards to. Cached with the field scanner's cache key."""
    # Validated once per top-level compile (see `_selfhost_begin_compile`), not
    # on every call: this is asked once per function parameter, and each
    # validation listed the source directories and stat'ed ~60 files, building
    # a fresh path list and key string that nothing freed (~1.3 GB on
    # `--dump-full fire.py`).
    _validated = _SELFHOST_FNIDX_VALIDATED.get('idx')
    if _validated is not None:
        return _validated
    # FUNCTION-LOCAL, per the note at the top of this file. And QUALIFIED —
    # `gimple_codegen._SELFHOST_DIR`, not `from gimple_codegen import
    # _SELFHOST_DIR`: on the SELF-HOSTED path a function-level `from X import
    # name` binds an int64_t and the assignment to a `char *` is a hard gcc
    # error (`assignment to 'char *' from 'int64_t' makes pointer from integer
    # without a cast`), while the qualified read is the shape
    # `_seed_selfhost_module_globals` already types for this call site — see
    # `methods_shared._is_selfhost_source_file`, whose own comment names the
    # boxed-int64_t hazard and guards it with `if not _base`. Measured: the
    # function-level spelling fails `test_selfhost.py`'s whole-closure compile
    # at `mojo/middle/funcs_shared.py:1654`, which is the only error in it.
    import gimple_codegen
    _sd = gimple_codegen._SELFHOST_DIR
    _files: list[str] = sorted(gimple_codegen._selfhost_impl_py_files(_sd))
    _key = 'fnidx#' + _selfhost_files_key(_files)
    _hit = _SELFHOST_EXTRA_FIELD_CACHE.get(_key)
    if _hit is not None:
        _SELFHOST_FNIDX_VALIDATED['idx'] = _hit
        return _hit
    _idx: dict = {}
    for _f in _files:
        _mod: list = _selfhost_parsed_source(_f)
        for _fn in _mod:
            if (isinstance(_fn, FunctionDef) and _fn.params
                    and _fn.params[0][0].lstrip('*') in ('gen', 'self')
                    and _fn.name not in _idx):
                _idx[_fn.name] = _fn
    _SELFHOST_EXTRA_FIELD_CACHE[_key] = _idx
    _SELFHOST_FNIDX_VALIDATED['idx'] = _idx
    return _idx


# The fn-index answer already checked against the source files' mtimes during
# this compile; emptied by `_selfhost_begin_compile` so the next top-level
# compile re-validates (an edited source file is still picked up).
_SELFHOST_FNIDX_VALIDATED: dict = {}


def _selfhost_begin_compile() -> None:
    """Start of one top-level compile: forget which source-file-derived answers
    were validated, so they are checked once more (and only once)."""
    _SELFHOST_FNIDX_VALIDATED.clear()


# --- the compiler's own sources, parsed ONCE per process ------------------
#
# Three passes need the parsed compiler sources: `_selfhost_parsed_modules`
# (module_shared.py), `_selfhost_extracted_fn_index` above, and
# emit_funcs._selfhost_scan_gimplegen_extra_fields. Each used to run its own
# `py_tokenize` + `parse_module` + `ast_rewriter.rewrite` over the same ~60
# files and keep its own copy. All of them now read this one cache.
#
# The cache key is a STRING, `path@mtime`. A tuple `(path, mtime)` looks right
# and is right under CPython, and it USED to be wrong here: a self-hosted tuple
# used as a dict key hashed by the tuple object's ADDRESS, so every lookup
# missed and every pass re-tokenized and re-parsed the whole compiler on every
# call, per imported module, retaining each copy: ~16 GB of tokenizer garbage in
# `mojoc --dump-full fire.py`. The general defect is FIXED — a tuple dict key is
# now keyed by its CONTENT (runtime `mojo_dict_key_for`), see
# test_dict_tuple_key.py — and this string key stays because it is what the
# comment above the original said it was, not as a workaround.
#
# `{ path + '@' + str(mtime): stmts }`, plus the distinguished `_PARSE_FAILED`
# entry recording a file that failed to parse (not re-attempted on every
# pass). A module-level sentinel rather than `None`: a parse can legitimately
# produce `None`, and `None` as a cache value would be indistinguishable from
# a miss.
_SELFHOST_PARSE_CACHE: dict = {}
_PARSE_FAILED = object()


def _selfhost_parsed_source(_f: str) -> list:
    """The rewritten statement list of the compiler source `_f`, tokenized,
    parsed and rewritten exactly once per (path, mtime). `[]` when the file
    is unreadable or does not parse: every caller treats a failed file as
    contributing nothing, and an empty statement list contributes nothing."""
    # `getmtime` INSIDE the try: it raised FileNotFoundError for a path
    # whose directory component the compiled binary had corrupted
    # (`<tree>/\x01/fire_compiler.py`, gate-ab-native class C), escaping
    # the `[]`-on-unreadable contract this docstring promises and
    # killing the whole compile instead of contributing nothing.
    _entry = _PARSE_FAILED
    _ck = ''
    try:
        _mtime = os.path.getmtime(_f)
        _ck = _f + '@' + str(_mtime)
        if _ck in _SELFHOST_PARSE_CACHE:
            _entry = _SELFHOST_PARSE_CACHE[_ck]
        else:
            with open(_f) as _fh:
                _src = _fh.read()
            _entry = parse_module_source(_src, _f)
            _SELFHOST_PARSE_CACHE[_ck] = _entry
    except Exception as _e15:
        _entry = _PARSE_FAILED
        if _ck:
            _SELFHOST_PARSE_CACHE[_ck] = _entry
        if os.environ.get('MOJO_DEBUG'):
            gimple_ctypes._debug_note(
                'selfhost parsed source unreadable', _f)
    if _entry is _PARSE_FAILED:
        return []
    return _entry


def _selfhost_files_key(_files: list[str]) -> str:
    """Content-hashable fingerprint of a source-file list: every path with
    its mtime, as ONE string (see the tuple-key note above)."""
    _parts: list[str] = []
    for _f in _files:
        _parts.append(_f + '@' + str(os.path.getmtime(_f)))
    return '\n'.join(_parts)


# --- dependency _SELFHOST_EXTRA_FIELD_CACHE (from gimple_gen_funcs.py) ---
# Result cache for the passes above, keyed `<pass>#<files fingerprint>`.
_SELFHOST_EXTRA_FIELD_CACHE: dict = {}


# path -> statements first parsed for it (the per-loader `_parsed` dict this
# replaces, hoisted to module level like `_FROM_IMPORTS_MEMO` above: the
# instance field `self._parsed: dict[str, list]` was the gcc `var_decl`
# non-trivial-conversion locus at the self-host build, funcs_shared.py:4050).
_CLOSURE_PARSED: dict[str, list] = {}


def _closure_candidate_paths(gen, ref: str, importer_path: str) -> list:
    """`gen._module_candidate_paths_from(ref, importer_path)`, called from a
    module-level function so `ClosureLoader`'s field stays an opaque word. The
    field is NOT named `gen`: a field named `gen` (or a member call on it)
    made the compiled field scan type it `GimpleGen *` while `__init__`'s unannotated parameter and
    temps stayed `int64_t`: gcc `non-trivial conversion` in `var_decl` /
    `component_ref` (funcs_shared.py:4050/4066) once the closure's
    `GimpleGen` was visible (a20n237 locus 1b)."""
    return gen._module_candidate_paths_from(ref, importer_path)


class ClosureLoader:
    """The `load(ref, importer_path)` the whole-closure type solver uses
    (doc/TYPE_SOLVER.md, 2.3).

    It returns the file `_compile_imported_module` compiles for `ref`: the first
    existing candidate of `_module_candidate_paths_from`, the same lookup the compile
    uses, parsed by the same helper. A precompiled `.mojoc` artifact, or no candidate
    at all, is an external module: None. The solver and the compile therefore see
    one tree per module."""

    def __init__(self, gen):
        # A one-element holder, not a `GimpleGen`-typed field: the compiled field scan types a bare field
        # that is later passed to a `gen` parameter as `GimpleGen *`, while this `__init__`'s unannotated
        # `gen` stays `int64_t`: gcc `non-trivial conversion` in `var_decl` / `component_ref` at both the
        # store and the read (funcs_shared.py:4060/4083, a20n237 locus 1b). The holder is a plain list.
        self.owner_cell: list = [gen]
        # path -> the statements first parsed for it. The solver asks once per import STATEMENT of
        # every module in the closure and keeps only the first tree it gets for a path (a later answer
        # for a path it has seen is read for `.path` and dropped), so every repeat ask used to parse
        # the whole file again, into a tree nobody read. The compiled binary never frees it.
        # (Only the statement list is kept: the ModuleFile wrapper is built fresh per ask, exactly as
        # before; handing one stored ModuleFile back through a dict made the compiled solver's
        # `res.path` read fail with `AttributeError: path`.)

    def _stmts_for(self, path: str) -> list:
        if path in _CLOSURE_PARSED:
            return _CLOSURE_PARSED[path]
        stmts: list = parse_module_file(path)
        _CLOSURE_PARSED[path] = stmts
        return stmts

    def resolve(self, ref: str, importer_path: str):
        """A ModuleFile for `ref` as the compile would load it, or None (external)."""
        _owner = self.owner_cell[0]
        for path in _closure_candidate_paths(_owner, ref, importer_path):
            if os.path.exists(path):
                if path.endswith('.mojoc'):
                    return None
                return ModuleFile(os.path.abspath(path), self._stmts_for(path))
        return None

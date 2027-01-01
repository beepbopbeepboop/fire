# Moved from gimple_gen_funcs.py - gimple C/GIMPLE backend (mojo/backend_gimple).
# Shared analysis lives in mojo/middle/*; this file is emission.
"""Function/method generation for the GIMPLE backend.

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
    GlobalStmt, DelStmt, MatchStmt,
    StructDef, TraitDef,
    YieldExpr, YieldFromExpr, AwaitExpr,
    Parser, py_tokenize, _as_str, _as_dict, _as_list, _pair_key,
    _as_structdef_node, _as_funcdef_node, _ann_absent,
    for_target_is_tuple, for_target_names,
    _as_comptimevar_node, _as_intlit_node, _as_boollit_node,
)
import ast_rewriter
import regex_compile
import mlir
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _elem_name
from mojo.middle.types import _var_put, _var_setdefault
from mojo.middle.types import _elem_put
import mojo.ir.build as build
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
import gimple_codegen
from gimple_codegen import _merge_struct_inheritance, _selfhost_impl_py_files
import mojo.backend_gimple.emit_methods as gmp
import mojo.backend_gimple.emit_calls as ggc
import mojo.backend_gimple.emit_exprs as gex
import mojo.backend_gimple.emit_infra as ginf
# NOT `from mojo.middle.module_shared import module_qualifier` at module
# scope: this file is reached FROM `gimple_codegen`, which the middle
# tier reaches in turn, so a top-level import back into
# `mojo.middle.module_shared` closes a cycle and whichever module the
# process reaches first dies with `ImportError: cannot import name
# ... from partially initialized module`. It is imported at each use
# site instead (`mojo/backend_gimple/emit_resolve.py` already did so
# for the same reason).

# Re-export shared helpers from mojo.middle.funcs_shared via explicit imports.
# (Was globals().update(dir(_shared)); self-hosted globals() is a
# weak stub returning NULL — see runtime/fire_runtime.c _globals.)
from mojo.middle.funcs_shared import *  # noqa: F401,F403
from mojo.middle.funcs_shared import (
    _SELFHOST_EXTRA_FIELD_CACHE, _as_dict, _as_funcdef_node, _as_str, _as_structdef_node, _find_generic_source,
    _find_imported_struct, _find_symbol_home_module, _from_import_name_is_submodule, _resolved_export_entry, _imported_field_ctype, _local_sibling_module_exports, _module_attr_module, _note_struct_attr_alias, _note_struct_import_alias, _note_vararg_trailing_param_types, _pair_key,
    _home_signature_ctypes, _param_ctype, _solver_param_adoption, _parsed_import, _published_def_pts, _reexported_defining_qualifier, _resolve_import_module_qualifier, _resolve_reexported_closure_func, _resolve_test_relative_module, _ris_base,
    _parser_node_class_names, _ris_collect, _scan_from_imports_flat, _selfhost_begin_compile, _selfhost_extracted_fn_index, _selfhost_files_key, _selfhost_gen_self_param_ctype, _selfhost_parsed_source, _sgfs_resolve_ann, _signature_ctypes,
    _struct_is_local, _struct_method_overload_ids, _struct_method_qualifier
)
from mojo.middle.types import _body_builds_struct_tuple
from mojo.middle.stmts_shared import _note_dict_rebind

def _gen_stmt_FunctionDef(gen, node: FunctionDef):
    # The body that OWNS this nested `def`'s environment — read ONCE, here,
    # before anything nested is lifted. It is emphatically NOT the AST body of
    # whatever function was lowered most recently: lifting `mid`'s own body
    # lowers `inner`'s environment statement, and it is `mid`'s body that owns
    # that environment, not `outer`'s. That is not a near miss -- `outer`'s
    # body never mentions `inner` at all, so asking about the wrong body always
    # answers "yes, safe", and
    #     def outer():
    #         total = 0
    #         def mid():
    #             def inner(k):
    #                 nonlocal total
    #                 total = total + k
    #             return inner        # <-- a real escape
    #         f = mid(); f(3); f(4)
    # emitted `free (_env_inner)` in `mid` immediately after handing that same
    # pointer back as its return value, and the caller's first `f(3)` then
    # dereferenced freed memory (SIGSEGV, test_nonlocal.py's "two closure
    # levels deep" pair). `mid`'s own body DOES mention `inner` as a returned
    # value, so the same rule asked of the right body declines to free it.
    #
    # `gen._cur_func_body` is that right body, and it is right here because
    # `_reset_func` -- the one place that begins lowering a body -- sets it, so
    # `_gen_lifted_closure` sets it too. The ownership analysis used to read a
    # SECOND field for this (`_own_fn_body`), which only `begin_function`
    # assigned, so every one of those questions was answered about a top-level
    # function's body even while a closure was being lowered; the two fields
    # are one field now, and the same class of stale read is documented at
    # `emit_calls.py`'s `_cur_func_body` note.
    owner_body = gen._cur_func_body
    # A nested `async def` (not an async generator) — whether nested
    # inside a struct method (device_context.mojo's `async def
    # wrapper(...) capturing -> None:` shape, discovered by gen_module's
    # dedicated struct-method-nested pass and registered in
    # _async_closure_api — see that dict's docstring) or nested inside
    # an ordinary top-level function's own body (Step I's
    # `@parameter async def wrapper(): ...` shape, discovered by
    # _compile_nested_async_functions and registered in
    # _nested_async_api) — was already fully compiled to its own C++20
    # coroutine unit by one of those two (disjoint-parent-shape)
    # discovery passes. It gets NO ordinary GIMPLE body/env-struct-alloc
    # here at all, exactly mirroring how a top-level supported async
    # function's FunctionDef is skipped entirely in gen_module's own
    # Phase 2a loop. Any call site referencing it resolves through
    # _async_closure_api (keyed by (current_func_name, name)) or
    # self._async_api's scoped push (for the top-level-function-nested
    # case — see gen_module's per-statement loop), not through anything
    # this statement itself would emit. A nested async def that turned
    # out NOT eligible for either discovery pass is also skipped here
    # (never falls through to ordinary closure-lifting, which has no
    # `await` support at all) — any call site referencing it then hits
    # its own honest, already-existing refusal instead.
    if node.is_async and not node.is_generator:
        return
    # A nested sync generator that reads enclosing names was compiled to its
    # own coroutine unit by _compile_nested_generator_closures; like the async
    # case above it has no ordinary closure body here. Its call sites resolve
    # through _nested_generator_api, keyed (current_func_name, name).
    if node.is_generator and (gen.current_func_name, node.name) in gen._nested_generator_api:
        return
    _outer_closures_map = getattr(gen, '_all_closures', {}).get(
        gen.current_func_name, {})
    outer_closures = dict(sorted(_outer_closures_map.items(), key=lambda _x: _as_str(_x[0])))
    ci = outer_closures.get(node.name)
    if ci is None:
        build.comment(gen, f"/* TODO: closure '{node.name}' (no pre-pass info) */")
        return
    # `len(...) > 0`, not a bare `if ci.captures`: a non-capturing nested
    # `def` has `ci.captures == []`, and an empty MojoList is a non-null
    # pointer -> truthy in the self-hosted backend, so a bare check made
    # every non-capturing closure allocate a bogus env and its call sites
    # prepend an empty env arg (`outer_inner (, x)`).
    if len(ci.captures) > 0:
        env_var  = f"_env_{node.name}"
        alloc_fn = f"_alloc_{ci.env_struct}"
        gen._declare_var(env_var, f"{ci.env_struct} *")
        gen._rt_into(env_var, alloc_fn, [])
        for vname, vtype in ci.captures:
            # The FIELD's type, once, for every branch below — a by-reference
            # capture (`ci.mut_names`) is stored as a pointer to the owner's
            # box, and this is the code that has to agree with the typedef
            # emitted elsewhere. See `gimple_ctypes._env_field_ctype`.
            _fct = gimple_ctypes._env_field_ctype(ci, _as_str(vname))
            _own_mut_ptr = (getattr(gen, '_gimple_mut_ptr', None) or {}).get(vname)
            if vname in ci.mut_names and _own_mut_ptr:
                # DOUBLY-NESTED by-reference capture. This function is
                # ITSELF a lifted closure that captured `vname` by
                # reference (`_gen_lifted_closure` preloaded the box
                # pointer into `_mutptr_<name>`), and the closure it is
                # building right now ALSO captures it by reference. Hand
                # the grandchild the SAME box pointer, so the whole chain
                # of levels shares the one cell the owner allocated —
                # Python's cell model, and the only way a write three
                # levels down is visible back in the owner.
                #
                # Storing `gen._cname(vname)` here (the by-value seed
                # below, or the `&`-style address the `{mut}` draft
                # first used) is what this branch replaced. Both were
                # wrong in the same way: the intermediate holds a
                # POINTER, not the value, so seeding a value into a
                # pointer field is a hard `int64_t` -> `int64_t *`
                # `-Wint-conversion` error (hit for real by
                # `Tools/wasm/wasi/__main__.py`'s
                # `subdir` -> `decorator` -> `wrapper` chain, whose
                # `wrapper` declares `nonlocal working_dir`).
                build.assign(
                    gen, f"{env_var}->{gimple_ctypes._c_field_name(vname)}",
                    _own_mut_ptr)
            elif vname in ci.mut_names and not (vname in gen._captures and gen._env_param):
                # `{mut}`-capture-spec closure (ClosureInfo.mut_names):
                # store the local's own POINTER (not its dereferenced
                # value) so a write inside the nested closure's body is
                # visible here after it returns. `vname` is already a
                # heap-boxed pointer local at this point (`_seed_mut_
                # captured_local_types` declared it as `{vtype} *
                # vname` and _gen_stmt_VarDecl allocated it) -- NOT the
                # address of an ordinary stack scalar (`&vname`), which
                # this mechanism's first draft used and which `-fgimple`
                # rejects once that same local is also cast-assigned or
                # `return`ed elsewhere in this function (see _seed_mut_
                # captured_local_types's docstring for the hand-reduced
                # repro that surfaced this, via std/memory/span.mojo's
                # real `Span.count`).
                #
                # A capture that's ALSO already captured (by reference)
                # in the CURRENT function's own env is a doubly-nested
                # closure; it is handled by the branch immediately above
                # (which hands the grandchild the same box pointer), and
                # only a name the enclosing function captures by VALUE
                # despite this closure wanting it by reference -- which
                # `discover_closures`'s transitive fixup now rules out --
                # falls through to the by-value branch below rather than
                # emit something silently wrong.
                ptr_val = gen._new_val(_fct, gen._cname(vname))
                build.assign(gen, f'{env_var}->{gimple_ctypes._c_field_name(vname)}', f'{ptr_val}')
            # If vname is captured in the current function's own env, read from _env->vname.
            elif vname in gen._captures and gen._env_param:
                # GIMPLE: cannot use component_ref directly as RHS of struct store;
                # load into a temp first.
                _cur_t = _as_str(gen._captures.get(vname) or 'int64_t')
                if gimple_ctypes.TypeLattice.ends_in_star(_fct) and not gimple_ctypes.TypeLattice.ends_in_star(_cur_t):
                    # THIS function holds the name by VALUE while the closure it
                    # is building wants it by REFERENCE: forward a box, not the
                    # value. Through a plain local, since a component_ref's
                    # address is not a GIMPLE operand.
                    _boxed = gen._new_val(_cur_t, f"{gen._env_param}->{gimple_ctypes._c_field_name(vname)}")
                    tmp = gen._new_val(_fct, f'&{_boxed}')
                else:
                    tmp = gen._new_val(_fct, f"{gen._env_param}->{gimple_ctypes._c_field_name(vname)}")
                build.assign(gen, f'{env_var}->{gimple_ctypes._c_field_name(vname)}', f'{tmp}')
            elif (vname not in gen.var_types
                  and vname not in (getattr(gen, '_captures', None) or {})):
                # A TRANSITIVE capture: the name is the nested closure's OWN
                # local that a function nested INSIDE it captures
                # (`_arm_is_scalar`'s `_vn`/`_bound`, read by its `_visit`).
                # The cell has to live in THIS env for the grandchild, but the
                # enclosing function has no such variable to copy: reading the
                # parent's name emitted `_t61 = _bound;` for a C variable that
                # does not exist, and the whole closure refused to compile
                # (`_bound`/`_vn` undeclared, module_gen.py:15144). The child
                # assigns every such local before any closure reads it, so a
                # zero of the field type is the correct initial cell.
                build.assign(gen, f"{env_var}->{gimple_ctypes._c_field_name(vname)}",
                             f"({_fct})0")
            else:
                # Use _safe_coerce_emit to handle int→int64_t and other conversions.
                # A heap-boxed local's var_types entry is the BOX's pointer type,
                # so its source is the value `*box` (see _boxed_capture_source).
                if gen._boxed_capture_applies(vname):
                    _boxed = gen._boxed_capture_source(vname, _fct)
                    local_type = _boxed[0]
                    cname = _boxed[1]
                else:
                    local_type = _elem_name(gen.var_types.get(vname, vtype))
                    cname = gen._write_dest(vname)  # resolve capture path if nested
                gen._safe_coerce_emit(local_type, _fct, cname, f"{env_var}->{gimple_ctypes._c_field_name(vname)}")
        gen._closure_envs[node.name] = env_var
        # Take ownership of the environment this nested `def` just allocated,
        # if the enclosing body proves nothing can hold it past this scope.
        # A no-op otherwise, which is today's leak and never a double free.
        # See `ginf.register_nested_env_free`.
        gen._register_nested_env_free(node.name, env_var, owner_body)
    else:
        gen._closure_envs[node.name] = ''
    # `def f(...)` is a BINDING of `f` in the enclosing scope. When `f` is also an
    # ordinary local there -- `if c: f = other  else: def f(...)`, the join of two
    # branches -- the name is a declared word variable, and a bare read of it loads
    # that variable (`_lower_IdentExpr` prefers a local over a closure name). The
    # `def` has to store its value into it, or the branch that only `def`s it
    # returns the variable uninitialised (the caller's first call through it was a
    # SIGBUS).
    if node.name in gen.var_types:
        _vt, _vv = gen._closure_value(node.name, ci)
        gen._safe_coerce_emit(_vt, _elem_name(gen.var_types[node.name]), _vv, gen._write_dest(node.name))


def _gen_stmt_ImportStmt(gen, node):
    # import module [as alias][, module2 [as alias2], ...] — handle every
    # target in a comma-separated list (node.extra), not just the first.
    for module, alias in gimple_ctypes._import_targets(node):
        # `_as_str` into FRESH names (`_mod`/`_al`, never reassigning the
        # loop vars): `ImportStmt.alias` is typed `object` so the self-hosted
        # backend erases it to int64_t, and reassigning `module`/`alias`
        # in place would unify those locals to int64_t too — then
        # `imported_symbols[local_name]` stringifies the char* pointer as a
        # decimal dict key. A name only ever assigned an `_as_str(...)`
        # (`-> str`) stays `char *`.
        _mod = _as_str(module)
        _al = _as_str(alias)
        # `import a.b.c` (no alias) binds the top-level package name `a` in
        # scope (Python semantics) — not the invalid C identifier "a.b.c".
        if _al:
            local_name = _al
        elif '.' in _mod:
            local_name = _mod[:_mod.index('.')]
        else:
            local_name = _mod
        gen.imported_symbols[local_name] = {
            'module': _mod,
            'return_type': 'unknown',
        }
        gen._module_alias_names.add(local_name)
        # Declare the module as an int marker for attribute access
        # This allows code like os.path.basename() to work
        if local_name not in gen.var_types:
            gen._declare_var(local_name, 'int64_t')
            # `_declare_var` renames a C-keyword module name to a safe
            # C identifier (e.g. `import struct` -> declares `_struct`,
            # since `struct` is a reserved C keyword) but the marker
            # assignment right below used the RAW `local_name` — a
            # mismatch between what got declared and what got assigned
            # to, producing literally invalid C ("struct = ...", parsed
            # as an anonymous-struct declaration missing its `{`) —
            # "expected '{' before '=' token". Route through _cname so
            # the assignment targets the SAME (possibly renamed) C
            # identifier the declaration used. Found via ctypes/util.py's
            # own `import struct`.
            # GIMPLE: an int64_t lvalue needs an int64_t-typed constant, not a
            # bare `0` (which is `int`) — that is a non-trivial integer_cst.
            build.assign(gen, f'{gen._cname(local_name)}', f'(int64_t)0', f'  /* module marker */')







def _gen_stmt_FromImportStmt(gen, node):
    # from module import name1, name2, ...
    # Per-lexical-scope import tracking: this statement executes in the
    # current lexical scope (a function/method body — top-level
    # FromImportStmts never reach here; gen_module's Phase 2a skips them),
    # so bind each imported name to its module in the CURRENT innermost
    # import scope. A later same-name import in the same body shadows the
    # earlier one, and a call site after this statement resolves to the
    # right module (the pre-scan in gen_func/_gen_struct_method/
    # _gen_lifted_closure already did the same, so even pre-passes agree).
    if not getattr(node, 'wildcard', False) and gen._import_scope_stack:
        for _fip1 in (getattr(node, 'name_alias_strs', None) or []):
            name = gimple_ctypes._fi_name(_fip1)
            alias = gimple_ctypes._fi_alias(_fip1)
            if _is_dead_handler_import(gen, _as_str(alias if alias else name)):
                # Dead `except` handler re-import: the try body binds this
                # name statically (see `_collect_body_import_arms`).
                continue
            # Qualify by the module that DEFINES the name, not the one this
            # statement names. A module that only RE-EXPORTS the name (a
            # package `__init__.py`) is not the module it was compiled
            # under, and this frame is the FIRST tier `_func_qualifier`
            # consults for the name — so writing the re-exporting module's
            # qualifier here wins over the correct value
            # `_note_own_func_home` records further down, and every call
            # site inside this body then emitted `p_tri_<suffix>` against a
            # definition emitted as `sub_tri_<suffix>` ("implicit
            # declaration of function 'p_tri_...'; did you mean
            # 'sub_tri_...'?") with no other diagnostic to explain it.
            # When the defining module cannot be resolved to a path, fall
            # back to the canonical dot-stripped spelling rather than to
            # the re-exporting module.
            _sc_home = gen._find_symbol_home_module(node.module, name, 'fn')
            if _sc_home and _sc_home != node.module:
                _scope_qual = (gen._resolve_import_module_qualifier(_sc_home)
                               or _sc_home.lstrip('.').replace('.', '_')
                               .replace('-', '_'))
            else:
                _scope_qual = gen._resolve_import_module_qualifier(node.module)
            if _scope_qual:
                gen._import_scope_stack[-1][alias if alias else name] = _scope_qual
    for _fip2 in (getattr(node, 'name_alias_strs', None) or []):
        name = gimple_ctypes._fi_name(_fip2)
        alias = gimple_ctypes._fi_alias(_fip2)
        # `_as_str` on the ternary result: without it the self-hosted
        # backend erased `symbol_name` to int64_t (whole-function
        # unification off the `(_fi_home, symbol_name)` tuple key that used
        # to live below), so `gen.imported_symbols[symbol_name] = {...}`
        # stringified the `char *` bits as a DECIMAL and stored the address
        # as the dict key — `sorted(imported_symbols.keys())` then ordered
        # the `/* from .<mod> */` re-export externs by ADDRESS, differently
        # every run.
        symbol_name = _as_str(alias if alias else name)
        if _is_dead_handler_import(gen, symbol_name):
            continue
        # A compiled free-function generator reached through a
        # function-body-scoped cross-module import: bind it exactly like
        # the top-level registration loop does (shared _generator_home_api,
        # keyed by "<DEFINING module's qualifier>::<ORIGINAL name>") and
        # skip the ordinary-symbol resolution below —
        # the defining module never emitted an ordinary C function for a
        # compiled generator (Phase 2a skip), so an ordinary extern/call
        # would reference a symbol nothing defines. do_imports-only, same
        # reason as the top-level site.
        if (getattr(gen, 'do_imports', False)
                and not getattr(node, 'wildcard', False)):
            _fi_gmh = getattr(gen, '_generator_home_api', {}).get(
                node.module.replace('.', '_').replace('-', '_') + '::' + name)
            if _fi_gmh is not None:
                gen._imported_generator_bindings[symbol_name] = _fi_gmh
                continue
        # `from PKG import SUBMOD` where SUBMOD names a real submodule
        # FILE (PKG/SUBMOD.py or PKG/SUBMOD/__init__.py), not a symbol
        # defined inside PKG's own source — register it exactly like
        # a plain `import PKG.SUBMOD as SUBMOD` would (_gen_stmt_
        # ImportStmt, just below): a genuine module marker (an int64_t
        # local declared and assigned 0), not a func/class symbol
        # entry. Without this, `_lower_MemberExpr` never recognizes
        # SUBMOD as a module at all — `SUBMOD.some_global` silently
        # fell through to the fully-dynamic runtime getattr dispatch on
        # an unresolved-identifier NULL placeholder instead of reading
        # the real cross-module global (see bugs/CODEGEN_generator_
        # function_Lib_test_test_support.md's 2026-08-09 root-cause:
        # `TESTFN = os_helper.TESTFN` via `from test.support import
        # os_helper`). A CALL through the member (`os_helper.foo(...)`)
        # is unaffected either way — that already goes through the
        # separate, already-working `_lower_call` member-call path.
        if not getattr(node, 'wildcard', False) \
                and gen._from_import_name_is_submodule(node.module, name):
            _sub_mod = f"{node.module}.{name}"
            if not (isinstance(gen.imported_symbols.get(symbol_name), dict)
                    and 'signature' in gen.imported_symbols[symbol_name]):
                gen.imported_symbols[symbol_name] = {
                    'module': _sub_mod,
                    'return_type': 'unknown',
                }
            gen._module_alias_names.add(symbol_name)
            if symbol_name not in gen.var_types:
                gen._declare_var(symbol_name, 'int64_t')
                # See _gen_stmt_ImportStmt's identical marker-assignment
                # comment: route through _cname so the assignment
                # targets the same (possibly C-keyword-renamed) local
                # _declare_var just declared.
                build.assign(gen, gen._cname(symbol_name), '(int64_t)0',
                             '  /* module marker (from-import submodule) */')
            continue
        # A module-level VALUE imported from a module that is inline-compiled
        # into this same whole-program unit (`def test(): from ctypes import
        # cdll` where ctypes/__init__.py's `cdll = LibraryLoader(CDLL)` ran in
        # this closure): bind the alias to the OWNING module's globals-struct
        # field — the exact same `_{module}_globals.<field>` read the
        # `submod.GLOBAL` MemberExpr branch in _lower_MemberExpr emits for
        # qualified reads, including the pointer-boxing dance for globals
        # whose declared C type is a pointer but which are boxed int64_t at
        # the statement level. Without this, the alias fell through to the
        # bare no-signature registration below, every use compiled against a
        # weak variadic stub ("unavailable in compiled mode") or an
        # undeclared-identifier placeholder, and `cdll` never reached the
        # real LibraryLoader instance its defining module constructs.
        # `_global_to_module`/`_global_var_types` are whole-transitive-tree
        # tables populated when Phase 0 inline-compiles the owner module,
        # which strictly precedes any function-body walk that could contain
        # this statement. Owner must match EXACTLY (`_global_to_module` is
        # first-writer-wins across the tree — mirrors the identical caveat on
        # the MemberExpr branch). Aliases rename only the LOCAL symbol; the
        # field name stays the DEFINING module's own. A same-named genuine
        # local shadows nothing here: `symbol_name not in gen.var_types`
        # defers to it exactly like the submodule branch above.
        _gv_owner = getattr(gen, '_global_to_module', {}).get(name)
        if (not getattr(node, 'wildcard', False)
                and _gv_owner is not None
                and _gv_owner == node.module
                and name in gen._global_var_types
                and symbol_name not in gen.var_types):
            _gv_type = gen._global_var_types[name]
            _gv_ctype = ('int64_t'
                         if (gimple_ctypes.TypeLattice.is_set(_gv_type) or gimple_ctypes.TypeLattice.is_dict(_gv_type) or gimple_ctypes.TypeLattice.is_list(_gv_type))
                         else _gv_type)
            gen._declare_var(symbol_name, _gv_ctype)
            safe_owner = gimple_ctypes._c_field_name(_gv_owner) if _gv_owner else "root"
            _gv_field = f"_{safe_owner}_globals.{gimple_ctypes._c_field_name(name)}"
            _gv_decl = gen._global_c_decl_types.get(name, _gv_ctype)
            if gimple_ctypes.TypeLattice.is_word(_gv_ctype) and gimple_ctypes.TypeLattice.ends_in_star(_gv_decl):
                # Declared pointer C type boxed as int64_t: load through the
                # matching pointer type first, then cast via void * (the same
                # two-step GIMPLE-safe sequence _lower_IdentExpr's global-read
                # branch and the submod.GLOBAL branch both emit).
                raw_ptr = gen._new_val(_gv_decl, f'{_gv_field}')
                vp = gen._cast('void *', raw_ptr)
                gen._cast_into(f"{gen._cname(symbol_name)}", 'int64_t', vp)
            else:
                gen._copy(f"{gen._cname(symbol_name)}", _gv_field)
            continue
        # BUG-2026-021: resolve the name for real when the module is
        # resolvable — a function-scoped `from sibling import f` used to fall
        # straight to the bare no-signature registration below, so the
        # extern-preamble pass read it as "never resolved to any real
        # implementation" and emitted a WEAK STUB (`int64_t f (...)`
        # "unavailable in compiled mode") alongside the REAL `extern void
        # f (void);` another pass had already declared from the same import —
        # conflicting C types, hard GCC failure. Mirrors the top-level
        # Process-imports loop's own resolution chain: load_module() first
        # (stdlib/test modules), then the local-sibling source fallback.
        _fi_exports = None
        _fi_qual = None
        import module_loader as _mlmod_fi
        # Guard BEFORE calling load_module/resolve_module_path, not just
        # try/except around the call: this codegen's compiled try/except
        # does not reliably catch a raised exception, so a genuine
        # non-mojo-stdlib Python import (`from dataclasses import ...`,
        # real stdlib source myinterpreter.py itself uses) reached
        # module_loader's `raise` UNCAUGHT and crashed the whole
        # `MOJO_NO_SHIM=1 --dump` compile. See ModuleLoader.
        # can_resolve_module_path's docstring.
        if _mlmod_fi.can_resolve_module_path(node.module):
            try:
                _fi_exports = _mlmod_fi.load_module(node.module)
                _fi_path = _mlmod_fi.resolve_module_path(node.module)
                if _fi_path and os.path.exists(_fi_path):
                    _fi_qual = _mlmod_fi.module_name_for_path(_fi_path)
            except Exception:
                _fi_exports = None
        _fi_exports_local = False
        if _fi_exports is None:
            try:
                _fi_exports, _fi_qual = gen._local_sibling_module_exports(node.module)
                _fi_exports_local = True
            except Exception:
                _fi_exports = None
        _fi_info = (_fi_exports or {}).get(name)
        if _fi_info and _fi_exports_local:
            # A project sibling's export table is a TEXT scan, lossy for an unannotated
            # parameter (`def f(a: str, loader)` scans as two parameters); the definer's own
            # parse gives the list its symbol suffix hashes (`_resolved_export_entry`).
            _fi_info = _resolved_export_entry(gen, node.module, name, _fi_info)
        # A function-body `from REEXPORTER import name` where REEXPORTER
        # only re-exports it (the package-`__init__.py` layout) hit the same
        # dead end the module-scope `_register_sym` did, and the same fix
        # applies: resolve the DEFINING module through the re-export hops
        # and take ITS export entry. `_fi_info` was empty here (the
        # re-exporting module's text scan finds no `def`), so the whole
        # `'signature'` branch below was skipped and the call site emitted a
        # reference to a symbol nothing declares:
        #
        #   implicit declaration of function 'p_tri_9f63a2';
        #     did you mean 'sub_tri_9f63a2'?
        #
        # Gate `not _fi_info` so the ordinary case does no extra work, and
        # `_find_symbol_home_module`'s own memo/cycle-guard so a re-export
        # loop cannot hang here.
        _fi_eff_mod = node.module
        if not _fi_info and not getattr(node, 'wildcard', False):
            _fi_home = gen._find_symbol_home_module(node.module, name, 'fn')
            if _fi_home and _fi_home != node.module:
                # ABSOLUTIZED ref for opening the file, as-spelled ref for
                # the C symbol prefix — see the module-scope twin in
                # `_register_sym` and `_find_symbol_home_module`'s own
                # docstring for why both spellings are first-class.
                _fi_home_abs = gen._find_symbol_home_module(
                    node.module, name, 'fn', want_abs=True) or _fi_home
                try:
                    _fi_hexp, _fi_hqual = gen._local_sibling_module_exports(_fi_home_abs)
                except Exception:
                    _fi_hexp = None
                    _fi_hqual = None
                _fi_hinfo = _fi_hexp.get(name) if _fi_hexp else None
                if _fi_hinfo:
                    _fi_eff_mod = _fi_home
                    # The DEFINING module's parsed signature, not the text
                    # scan's — same reason as the module-scope twin in
                    # `_register_sym`, and see `_resolved_export_entry`.
                    _fi_info = _resolved_export_entry(gen, _fi_home, name,
                                                     _fi_hinfo)
                    if _fi_hqual:
                        _fi_qual = _fi_hqual
        if isinstance(_fi_info, dict) and _fi_info.get('signature'):
            if not (isinstance(gen.imported_symbols.get(symbol_name), dict)
                    and 'signature' in gen.imported_symbols[symbol_name]):
                # The signature stays under the DEFINING name, exactly as
                # the module-scope path (`_register_sym`) stores it: it
                # describes the defining function, and the local alias is
                # only a binding. The import-extern block renames the
                # original identifier to the C symbol (`original_name` ->
                # `csym` below); renaming it to the alias here made that
                # rename a no-op and left the extern under the alias name.
                _fi_sig = _fi_info['signature']
                gen.imported_symbols[symbol_name] = {
                    # `_fi_eff_mod`, not `node.module`: when the name only
                    # REACHES this module through a re-export, every reader
                    # of this entry ("which module defines this symbol") has
                    # to be told about the defining one, and the call site's
                    # own qualifier below is derived from the same value —
                    # the two halves of a mangled name must name one binding.
                    'module': _fi_eff_mod,
                    'original_name': name,
                    'c_return_type': _fi_info.get('c_return_type', 'int64_t'),
                    'return_type': _fi_info.get('return_type'),
                    'parameters': _fi_info.get('parameters'),
                    'c_parameters': _fi_info.get('c_parameters'),
                    'signature': _fi_sig,
                }
            ret = _fi_info.get('c_return_type', 'int64_t')
            if symbol_name not in gen.func_return_types:
                if isinstance(ret, str) and ret.startswith('MojoTuple_'):
                    # Same part 4 decision as `register_imported_symbol`
                    # (see there): the scanned `Tuple[...]` return annotation
                    # answers the synthesized struct; the runtime-literal
                    # shape is `MojoList *`.
                    _home_ret = gen._func_return_type_for_call(
                        symbol_name, None)
                    if not (_home_ret and _home_ret.startswith('MojoTuple_')):
                        ret = _home_ret if _home_ret else 'MojoList *'
                gen.func_return_types[symbol_name] = ret
            if _fi_qual:
                # Same mode-dependent qualifier rule as the top-level
                # Process-imports loop (a module this compile INLINES is
                # keyed by the import string sanitized; a module satisfied
                # by a dylib uses the path-derived qualifier). `lstrip('.')`
                # is load-bearing and was missing here, the same way it was
                # missing in `_register_sym` (mojo/middle/module_shared.py)
                # — it made this the outlier among the call sites that mangle
                # a module string into a C symbol prefix (`_note_own_func_home`
                # and `_func_qualifier._sanitize_qualifier` both strip it
                # already, so a leading depth dot survived ONLY here):
                #
                #   def f():
                #       from .sub import tri     # `node.module` == '.sub'
                #       return tri(14)
                #     here        : '.sub' -> '_sub'  (dot + the module's own
                #                   name, with the module's real leading
                #                   underscore now doubled in)
                #     definition : 'sub'    (leading dot dropped)
                #   => call site emitted `_sub_tri_<suffix>(...)` against a
                #      definition emitted as `sub_tri_<suffix>(...)`:
                #      `implicit declaration of function '_sub_tri_...'`.
                #
                # The link-mode arm is gated the same way as the top-level
                # one: only a module link mode actually INLINES
                # (`_link_inline_modules`, the imports with no dylib behind
                # them) is compiled under the import-string spelling, so only
                # that one must spell the qualifier that way.
                if (getattr(gen, 'do_imports', False)
                        or node.module in getattr(gen, '_link_inline_modules', ())):
                    # `_fi_eff_mod` — the DEFINING module — for the reason
                    # its own docstring gives: a re-exporting `p/__init__.py`
                    # is not the module `tri` was compiled under, so
                    # qualifying by it emitted `p_tri_<suffix>` against a
                    # definition emitted as `sub_tri_<suffix>`. Identical to
                    # `node.module` when nothing was re-exported.
                    _fi_home = (_fi_eff_mod.lstrip('.').replace('.', '_')
                                .replace('-', '_'))
                else:
                    _fi_home = _fi_qual
                gen._note_own_func_home(symbol_name, _fi_home,
                                        record_flat=False)
                # BUG-2026-024: record the home module's own parameter
                # ctypes for THIS binding, exactly like the top-level
                # Process-imports loop's snapshot beside its
                # _note_own_func_home call. Function-body-scoped aliased
                # imports (`from mod.thaumic_tinkerer.eldritch_table import
                # add_essentia as et_add_ess` inside a test function) used
                # to leave _imported_home_param_types empty for the name,
                # so the call site's suffix fell through to the shared
                # bare-name slot and came up EMPTY (suffix-less symbol vs
                # the definition's suffixed one — implicit declaration).
                # Same "TYPE NAME" -> ctype transform as the top-level
                # site's c_parameters mirroring. Preferred source is the
                # DEFINING module's own FunctionDef resolved through THIS
                # gen's _signature_ctypes — the exact resolver the
                # definition side uses — because export-table c_parameters
                # can carry placeholder ctypes for struct params the
                # export pass didn't have registered (add_essentia's
                # EldritchTable * exported as int64_t hashed a different
                # suffix than the same function's own definition). Falls
                # back to c_parameters when the AST isn't resolvable.
                _fi_pts = None
                try:
                    for _fs in (gen._parsed_import(_fi_eff_mod)[2] or []):
                        if (isinstance(_fs, gimple_ctypes.FunctionDef)
                                and _fs.name == name
                                and not (getattr(_fs, 'comptime_params', None) or [])):
                            _fi_pts = gen._home_signature_ctypes(_fi_eff_mod, _fs)
                            break
                except Exception:
                    _fi_pts = None
                if not _fi_pts:
                    _fi_cps = _fi_info.get('c_parameters')
                    if _fi_cps:
                        _fi_pts = [
                            ' '.join(cp.split()[:-1]) if len(cp.split()) > 1 else cp
                            for cp in _fi_cps
                        ]
                if _fi_pts:
                    gen._imported_home_param_types[_pair_key(_fi_home, symbol_name)] = list(_fi_pts)
            if symbol_name != name or gen._import_scope_stack:
                gen.imported_symbols[symbol_name]['csym'] = _as_str(
                    gen._func_csym(symbol_name))
            # Param defaults too — same gap as the top-level loop had
            # before its own BUG-2026-020 fix.
            try:
                _fi_fn = None
                for _fs in (gen._parsed_import(_fi_eff_mod)[2] or []):
                    if (isinstance(_fs, gimple_ctypes.FunctionDef)
                            and _fs.name == name
                            and not (getattr(_fs, 'comptime_params', None) or [])):
                        _fi_fn = _fs
                        break
                _pd = getattr(_fi_fn, 'param_defaults', None) or {} if _fi_fn else {}
                if _pd:
                    _dl = param_default_pairs(_pd)
                    gen._func_param_defaults.setdefault(symbol_name, _dl)
                    try:
                        gen._func_param_defaults.setdefault(
                            gen._func_csym(symbol_name), _dl)
                    except Exception:
                        pass
            except Exception:
                pass
            continue
        # do_imports closure: a function-local `from M import name` where M
        # RE-EXPORTS `name` from a sibling (`from gimple_codegen import
        # _mojo_type`, gimple_codegen re-exporting it from gimple_ctypes).
        # Neither load_module (M isn't a stdlib/test module) nor _local_
        # sibling_module_exports (no .py path) resolves it, so it fell to
        # the bare no-signature registration → the extern pass emitted a
        # weak `int64_t name (...)` "unavailable in compiled mode" NULL
        # stub, and the call site bound to that (bare, unmangled) instead
        # of the real `name_<suffix>` the sibling's own compile emitted →
        # strcmp(NULL)/segfault on the shimless closure path. Follow M's
        # own `from SIBLING import (...)` re-exports to the real def and
        # register a properly-typed mangleable imported symbol.
        if (getattr(gen, 'do_imports', False)
                and not getattr(node, 'wildcard', False)
                and symbol_name == name
                and not (isinstance(gen.imported_symbols.get(symbol_name), dict)
                         and 'signature' in gen.imported_symbols[symbol_name])):
            _rx_fn, _rx_home = _resolve_reexported_closure_func(gen, node.module, name)
            if _rx_fn is not None and _rx_fn.return_type:
                _rx_ret = gen._resolve_type(_rx_fn.return_type)
                _rx_pts = []
                for _rxi, (_rxpn, _rxpt) in enumerate(_rx_fn.params):
                    if _rxi == 0 and _rxpn == 'self':
                        continue
                    _rx_pts.append(gen._param_ctype(_rxpn, _rxpt, _rx_fn))
                _rx_sig = f"{_rx_ret} {name} ({', '.join(_rx_pts) if _rx_pts else 'void'})"
                gen.imported_symbols[symbol_name] = {
                    'module': _rx_home,
                    'original_name': name,
                    'c_return_type': _rx_ret,
                    'return_type': _rx_ret,
                    'c_parameters': list(_rx_pts),
                    'signature': _rx_sig,
                }
                gen._mangled_funcs.add(name)
                gen.func_return_types.setdefault(name, _rx_ret)
                gen.func_param_types.setdefault(name, list(_rx_pts))
                if _rx_home:
                    gen._note_own_func_home(
                        name, _rx_home.replace('.', '_').replace('-', '_'),
                        record_flat=False)
                continue
        # A function-scoped `from M import Class as Alias` is the same shape
        # the module-scope path records (see `_register_sym` in
        # mojo/middle/module_shared.py) and had the same hole: the export
        # table has no class exports, so the alias reached neither the
        # `'signature'` branch above nor anything the constructor dispatch
        # consults, and `Alias(...)` inside the function built the generic
        # opaque-constructor fallback. Same shared writer, so the two
        # scopes cannot disagree about what the alias names.
        #
        # When the writer confirms the aliased name IS a class, stop here:
        # the module-scope twin deliberately never puts a class binding in
        # `imported_symbols` ("a function I can emit an extern for"), and
        # falling through to the bare no-signature tail below did exactly
        # that — the extern pass emitted a weak `int64_t Alias (...)`
        # "unavailable in compiled mode" stub and every value read of the
        # alias bound to it (`g = Alias` printed `<function Alias at ...>`).
        # The alias's identity lives in `_struct_import_aliases`, which the
        # constructor dispatch and the IdentExpr class-value lowering both
        # consult. First-writer-wins is preserved by the shared writer.
        _is_class_alias = None
        if not getattr(node, 'wildcard', False):
            _is_class_alias = gen._note_struct_import_alias(node.module, symbol_name, name)
        if _is_class_alias is not None:
            continue
        # Use known signature if available. Default to 'int64_t' (NOT
        # 'int') for unknown symbols — this must match the fallback
        # return type every other unknown-callee path in this file
        # uses (e.g. func_return_types.get(fname, 'int64_t') at many
        # call sites, and the unavailable-stub generator's own
        # `int64_t <name> (...)` fallback signature below). A function-
        # scoped `from mod import Name` (e.g. `from inspect import
        # Parameter, Signature` inside enum.py's __signature__, `from
        # _colorize import can_colorize` inside argparse.py's
        # _set_color, `from struct import unpack` inside gettext.py's
        # gettext) for a symbol with no _KNOWN_SIGS entry used to
        # register 'int' here — but the call site's own SSA temp gets
        # pre-declared 'int64_t' by the (separate, generic) prescan
        # that seeds var/temp types, and the "unavailable in compiled
        # mode" stub emitted for any never-linked symbol is ALSO
        # declared to return 'int64_t'. The stale 'int' registration
        # here was the only thing disagreeing with both, producing a
        # real 'int'/'int64_t' GIMPLE type mismatch ("invalid
        # conversion in gimple call") at the call site — confirmed via
        # a minimal repro (`from _colorize import can_colorize` inside
        # a method, then `if can_colorize(): ...`) and seen at scale
        # across Lib/argparse.py (~15x), Lib/enum.py (~10x),
        # Lib/gettext.py (~5x) in a `fire.py build
        # Lib/subprocess.py` run.
        sig = gen._KNOWN_SIGS.get(symbol_name)
        ret = sig[0] if sig else 'int64_t'
        # Don't clobber an entry link-mode's Phase 0 pre-pass
        # (_register_link_imports, gen_module, self.link_imports=True
        # only) already resolved to the real defining module's C
        # signature — this statement-lowering path runs AFTER that
        # pre-pass (it fires while walking the function BODY that
        # contains this FromImportStmt, whereas Phase 0 runs before any
        # body is walked at all), so an unconditional overwrite here
        # DOWNGRADES an already-correctly-resolved entry (with a real
        # 'signature'/'c_return_type', enough for the extern-decl
        # preamble to link against the real symbol) back down to this
        # bare 'module'+'return_type'-only shape, which the preamble's
        # imported_symbols loop (~gimple_codegen.py:32472's "no
        # 'signature' was ever attached" branch) reads as "never
        # resolved to any real implementation" and emits a
        # do_imports=False-mode bare `extern` with no real definition
        # ever linked in — an undefined symbol at LINK time (confirmed
        # via `Lib/runpy.py`'s function-scoped `from pkgutil import
        # read_code`/`get_importer`, see bugs/hard/CODEGEN_function_
        # scoped_import_call_unresolved_at_link.md). Only fall through
        # to the bare-stub registration below when Phase 0 didn't
        # already resolve this exact name to a real signature.
        if not (isinstance(gen.imported_symbols.get(symbol_name), dict)
                and 'signature' in gen.imported_symbols[symbol_name]):
            gen.imported_symbols[symbol_name] = {
                'module': node.module,
                'return_type': ret,
            }
        # Track in func_return_types so calls know the return type
        if symbol_name not in gen.func_return_types:
            gen.func_return_types[symbol_name] = ret


def _gen_stmt_ComptimeIfStmt(gen, node):
    # Handle MatchCaseIf
    cond = node.condition
    if type(cond).__name__ == 'MatchCaseIf':
        try:
            value_node = cond.value
            vtype, cond_v = gen.lower_expr(value_node)
            try:
                cond_v_bool = gen._ensure_bool_cond(vtype, cond_v)
            except Exception:
                cond_v_bool = cond_v
            bb_merge = gen._new_bb()
            bb_true = gen._new_bb()
            bb_false = bb_merge
            gen._cond_goto(f"{cond_v_bool}", bb_true, f"{bb_false}")
            gen._emit_label(bb_true)
            _bscope = ginf._open_block_scope(gen)
            for s in node.then_body:
                gen.gen_stmt(s)
            ginf._close_block_scope(gen, _bscope)
            gen._goto(bb_merge)
            gen._emit_label(bb_merge)
            if getattr(node, 'else_body', None):
                for s in node.else_body:
                    gen.gen_stmt(s)
            return
        except Exception:
            pass
    # The int tri-state, not a `bool | None` spelling: compiled, the
    # latter cannot tell "unknown" from "false" (comptime.CONST_UNKNOWN).
    val = gen._eval_const_bool_state(node.condition)
    if val == 1:
        _bscope = ginf._open_block_scope(gen)
        for s in node.then_body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
        # If the taken branch has a top-level ReturnStmt, the function ends here
        if any(isinstance(s, ReturnStmt) for s in node.then_body):
            gen._function_ended = True
        return
    if val == 0:
        # Try each elif branch before falling to else
        for elif_cond, elif_body in (getattr(node, 'elifs', None) or []):
            elif_val = gen._eval_const_bool_state(elif_cond)
            if elif_val == 1:
                _bscope = ginf._open_block_scope(gen)
                for s in elif_body:
                    gen.gen_stmt(s)
                ginf._close_block_scope(gen, _bscope)
                # If the taken elif branch has a top-level ReturnStmt, the function ends here
                if any(isinstance(s, ReturnStmt) for s in elif_body):
                    gen._function_ended = True
                return
            if elif_val == 0:
                continue
            # Unknown at compile time: emit as runtime branch
            _, cv = gen.lower_expr(elif_cond)
            bb_t = gen._new_bb(); bb_m = gen._new_bb()
            gen._cond_goto(cv, bb_t, bb_m)
            gen._emit_label(bb_t)
            gen._comptime_runtime_depth = getattr(gen, '_comptime_runtime_depth', 0) + 1
            try:
                _bscope = ginf._open_block_scope(gen)
                for s in elif_body:
                    gen.gen_stmt(s)
                ginf._close_block_scope(gen, _bscope)
            finally:
                gen._comptime_runtime_depth -= 1
            gen._goto(bb_m)
            gen._emit_label(bb_m)
            return
        if node.else_body:
            _bscope = ginf._open_block_scope(gen)
            for s in node.else_body:
                gen.gen_stmt(s)
            ginf._close_block_scope(gen, _bscope)
        return
    # Condition unknown at compile time: emit full runtime if-elif-else chain
    _, cond_v = gen.lower_expr(node.condition)
    bb_merge = gen._new_bb()
    elifs = getattr(node, 'elifs', None) or []
    has_else = bool(node.else_body)
    gen._comptime_runtime_depth = getattr(gen, '_comptime_runtime_depth', 0) + 1
    try:
        # First branch
        if elifs or has_else:
            bb_false = gen._new_bb()
        else:
            bb_false = bb_merge
        bb_true = gen._new_bb()
        gen._cond_goto(cond_v, bb_true, f"{bb_false}")
        gen._emit_label(bb_true)
        _bscope = ginf._open_block_scope(gen)
        for s in node.then_body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
        gen._goto(bb_merge)
        # elif chains
        for _elif_idx, (elif_cond, elif_body) in enumerate(elifs):
            gen._emit_label(bb_false)
            elif_tt, elif_cv = gen.lower_expr(elif_cond)
            elif_cv = gen._ensure_bool_cond(elif_tt, elif_cv)
            bb_elif_true = gen._new_bb()
            if _elif_idx < len(elifs) - 1 or has_else:
                bb_false = gen._new_bb()
            else:
                bb_false = bb_merge
            gen._cond_goto(f"{elif_cv}", bb_elif_true, f"{bb_false}")
            gen._emit_label(bb_elif_true)
            _bscope = ginf._open_block_scope(gen)
            for _elif_stmt in elif_body:
                gen.gen_stmt(_elif_stmt)
            ginf._close_block_scope(gen, _bscope)
            gen._goto(bb_merge)
        if has_else:
            gen._emit_label(bb_false)
            _bscope = ginf._open_block_scope(gen)
            for s in node.else_body:
                gen.gen_stmt(s)
            ginf._close_block_scope(gen, _bscope)
            gen._goto(bb_merge)
        gen._emit_label(bb_merge)
    finally:
        gen._comptime_runtime_depth -= 1


def _gen_stmt_ComptimeVarStmt(gen, node):
    # Comptime variables are compile-time only and don't generate runtime
    # code, but a later comptime `if`/expression may reference this name
    # (e.g. `comptime FOO = 1` then `if FOO == 1:`) — record the folded
    # value so _eval_const's IdentExpr case can resolve it.
    # `_as_str(node.target)`: the target name read off the (boxed, untyped)
    # ComptimeVarStmt node came back as its POINTER, so the dict was keyed by
    # that pointer and every later `name in gen._comptime_vals` / `.get(name)`
    # STRING lookup MISSED — a local `comptime idx = 0` then `t[idx]` fell to
    # the `/* ct param or undeclared: idx */` placeholder where the reference
    # folds it (repro: std/test/utils/test_static_tuple.mojo).
    _ct_target = _as_str(node.target)
    # `_as_comptimevar_node(node).value` for a DIRECT field read: reading
    # `.value` off the boxed, untyped ComptimeVarStmt node went through
    # reflective dispatch and came back as the miss sentinel, so `_eval_const`
    # did not recognise the IntLiteral and returned None — `val is not None`
    # was then False and the value was never recorded (a local
    # `comptime idx = 0` then `t[idx]` hit the placeholder).
    _ct_node = _as_comptimevar_node(node)
    val = gen._eval_const(_ct_node.value)
    if val is not None:
        if isinstance(val, str):
            gen._comptime_str_names.add(_ct_target)
        gen._comptime_vals[_ct_target] = val
    else:
        # A comptime binding of an UNDER-SUPPLIED bracket specialization is a
        # program error, not an unfoldable constant. `comptime f = param_fn[2]`
        # for `def param_fn[x: Int, y: Int]` leaves `y` unbound: this path
        # folded it to None, recorded nothing, and `f()` later fell to the
        # weak-stub path (`f: unavailable in compiled mode`, then 0) -- a
        # silent wrong answer. The CALL form `param_fn[2](1)` already
        # diagnoses (emit_resolve's `unbound_type_parameter` guard); this is
        # the same rule for the binding form, using the same helper.
        _rhs0 = _ct_node.value
        if isinstance(_rhs0, SubscriptExpr):
            _b0 = getattr(getattr(_rhs0, 'obj', None), 'name', '')
            _b0 = _as_str(_b0) if _b0 is not None else ''
            _ix0 = getattr(_rhs0, 'index', None)
            _els0 = (_ix0.elements if isinstance(_ix0, TupleExpr) else [_ix0])
            _cfn0 = getattr(gen, '_current_filename', '') or ''
            try:
                _targs0 = [gen._type_expr_to_ann(e) for e in _els0]
            except Exception:
                _targs0 = None
            if _b0 and _targs0 and _cfn0:
                try:
                    import elaborate as _elab0
                    _tmpl0 = _elab0.extract_fn_source(
                        gen._generic_source_text(_cfn0), _b0)
                    _unb0 = (_elab0.unbound_type_parameter(_tmpl0, _targs0)
                             if _tmpl0 else None)
                    if (_unb0 and not _elab0.unbound_param_is_inferable(
                            _tmpl0, _unb0)):
                        _cln0 = getattr(_ct_node, 'line', 0) or 0
                        _clc0 = getattr(_ct_node, 'col', 0) or 0
                        _cat0 = (f'{_cfn0}:{_cln0}:{_clc0}: ' if _cfn0
                                 else f'{_cln0}:{_clc0}: ')
                        raise RuntimeError(
                            f"{_cat0}error: failed to infer parameter "
                            f"'{_unb0}', specify the parameter or use '_' or "
                            f"'...' to unbind the parameter explicitly")
                except RuntimeError:
                    raise
                except Exception:
                    pass
        # Handle type aliases like `comptime socklen_t = c_uint` where
        # c_uint is itself a comptime alias to UInt32 (a scalar type).
        rhs = _ct_node.value
        if isinstance(rhs, IdentExpr):
            rhs_name = _as_str(rhs.name)
            # Direct scalar type constructor
            if rhs_name in gimple_ctypes._SCALAR_CTORS:
                gen._comptime_vals[_ct_target] = rhs_name
            # Follow comptime alias chain
            elif rhs_name in getattr(gen, '_comptime_vals', {}):
                _aliased = gen._comptime_vals[rhs_name]
                if isinstance(_aliased, str) and _aliased in gimple_ctypes._SCALAR_CTORS:
                    gen._comptime_vals[_ct_target] = _aliased
    if isinstance(_ct_node.value, gimple_ctypes.ListExpr):
        gen._comptime_list_asts[_ct_target] = _ct_node.value
    elif (isinstance(_ct_node.value, gimple_ctypes.CallExpr)
            and isinstance(_ct_node.value.func, gimple_ctypes.IdentExpr)
            and _as_str(_ct_node.value.func.name) == 'List'
            and len(_ct_node.value.args or []) == 1
            and not (_ct_node.value.kwargs or [])
            and isinstance(_ct_node.value.args[0], gimple_ctypes.ListExpr)):
        # `comptime coefficients = List([...])` (std.math._exp_taylor): the
        # same comptime list in constructor-call dress. Record the inner
        # list AST so a later slice of the name (`coefficients[:]`,
        # `coefficients[:8]`) can render to its concrete elements — without
        # it the bracket argument of `polynomial_evaluate[...]` rendered to
        # '' and the call stubbed to 0 in the isolated instance.
        gen._comptime_list_asts[_ct_target] = _ct_node.value.args[0]
    return


def _gen_stmt_GlobalStmt(gen, node: gimple_ctypes.GlobalStmt):
    # Mark each listed name as a module-level global so reads/writes in this
    # function route to the module struct (_modname_globals.x) rather than a local.
    for name in node.names:
        gen._func_declared_globals.add(name)
        # Also seed var_types with the global's type for type-inference purposes,
        # but do NOT let it shadow the global-access path: _func_declared_globals
        # is checked before var_types in the IdentExpr read/write paths.
        if name in gen._global_var_types and name not in gen.var_types:
            _var_put(gen, name, gen._global_var_types[name])


def _gen_stmt_NonlocalStmt(gen, node: gimple_ctypes.NonlocalStmt):
    # A `nonlocal` DECLARATION. Like `global` it is a statement that changes no
    # value; unlike `global` it does not name a module-level binding, so the
    # work it asks for is in the closure pass: the declared names must be
    # treated as FREE variables of this function (so they are captured from the
    # enclosing frame) and, because the function rebinds them, as
    # by-REFERENCE captures (so the write reaches that frame). Recording the
    # names here is what lets `discover_closures` do that; see
    # `mojo/middle/closures.py`.
    for name in node.names:
        gen._func_declared_nonlocals.add(name)


def _comptime_for_unroll_ctype(values):
    """The ctype a comptime-for loop variable must be declared with so it can
    hold every value in `values`: bool/int -> `int64_t` (the variable's
    historical ctype — bool elements assign through the existing int-coercing
    path, so a bool column stays exactly what it always emitted), str ->
    `char *`. `None` when the values do not share one representable ctype
    (an empty list, object values, or a mix such as Int and String).
    `None` is NOT "do not unroll": the caller falls back to the historical
    `int64_t` declaration and still unrolls the body — the per-element
    assignment chain emits only bool/int/str, so such elements simply get no
    assignment while their comptime values are inlined into the body (the
    `DType.int8`-list shape in test/bit/test_bit.mojo unrolls 12 body
    executions that reference no C variable at all; dropping the loop there
    silently deleted the test body). The established emit-nothing fallback
    belongs to the non-const case (an element `_eval_const` cannot resolve),
    which is decided by the caller's `all_ok` gate before this helper runs.

    The caller has to declare the variable in this ctype BEFORE the
    per-element assignments: the 2026-11-07 stdlib-syntax red
    (`benchmarks/collections/string/bench_atof.mojo`'s
    `comptime for filename in files`, `std/sys/info.mojo`'s
    `comptime for arch in <list>`) was the int64_t default declared first
    and the string assignment `filename = "canada";` emitted second — a hard
    gcc error. The wrong declaration shipped silently because the str
    assignment used to die in the `AttributeError` of the missing
    `_emit_string_literal` method (whose addition for the self-host link
    error is what woke the path up); deriving one ctype from the elements
    and declaring it once, before any assignment, is what rules that shape
    out.

    An isinstance chain, not a `type()`-keyed lookup: a type()-keyed dict is
    unreliable in the self-hosted binary (see `_selfhost_literal_ctype`'s
    own note); no set algebra, so the helper lowers the same self-hosted.
    """
    _single = None
    for _v in values:
        if isinstance(_v, bool) or isinstance(_v, int):
            _ct = 'int64_t'
        elif isinstance(_v, str):
            _ct = 'char *'
        else:
            return None
        if _single is None:
            _single = _ct
        elif _ct != _single:
            return None
    return _single


def _gen_stmt_ComptimeForStmt(gen, node):
    # The unroll binds every target name directly (`_safe_coerce_emit`
    # per iteration, below), bypassing the assignment chokepoints where
    # `_note_dict_read_src` runs -- so a record the target carried from an
    # earlier `x = d[k]` read survived the loop and every consumer plus
    # the repr re-read the OLD entry (measured 2026-12-12,
    # reference-compiled vs CPython: `x = d["f"]; comptime for x in
    # range(2): pass; if x:` printed falsy and `print(x)` printed False
    # where CPython prints truthy / 1; the same on the list, tuple-unpack
    # and `reversed(range(...))` arms). This is the one point before any
    # arm binds -- the twin of `_gen_stmt_ForStmt`'s dispatcher clear --
    # so every arm (range / reversed / product / literal / resolved) is
    # covered, an arm that runs zero iterations keeps the marks the empty
    # case needs, and any record the body itself makes stands. A starred
    # leaf binds its name without the star.
    for _drt in for_target_names(node.target):
        _note_dict_rebind(gen, _drt[1:].strip() if _drt.startswith('*') else _drt)
    unrolled = False
    if (isinstance(node.iterable, gimple_ctypes.CallExpr) and
            isinstance(node.iterable.func, gimple_ctypes.IdentExpr) and
            node.iterable.func.name == 'range'):
        args = node.iterable.args
        ivals = [gen._eval_const_int(a) for a in args]
        if len(ivals) == 1 and ivals[0] is not None:
            start, stop, step = 0, ivals[0], 1
            unrolled = True
        elif len(ivals) == 2 and all(v is not None for v in ivals):
            start, stop, step = ivals[0], ivals[1], 1
            unrolled = True
        elif len(ivals) == 3 and all(v is not None for v in ivals):
            start, stop, step = ivals[0], ivals[1], ivals[2]
            unrolled = True
        if unrolled and step != 0:
            if node.target not in gen.var_types:
                gen._declare_var(node.target, 'int64_t')
            # The induction variable's own ctype is whatever the loop target
            # resolved to (int64_t unless something already declared it
            # otherwise) — do NOT assume it here, and do NOT emit a bare
            # decimal into it either. A raw `i = 0;` into an `int64_t` is
            # `non-trivial conversion in 'integer_cst'` under -fgimple (an
            # unadorned integer literal has C type `int`, and GIMPLE's
            # verifier rejects the widening rather than inserting the
            # conversion the C front end would), which is exactly how the
            # `comptime for idx in range(2)` inside std/utils/index.mojo's
            # `IndexList.__init__` failed to compile as its own
            # instantiation TU. Route it through the same coercion
            # chokepoint every other store uses (`_sce_simple_emit`'s
            # literal-to-int64_t branch), so the emitted form is decided by
            # the destination type rather than re-derived per call site.
            # See bug:CODEGEN_imported_generic_never_elaborated_calls_
            # nothing_defines.md.
            dst = _elem_name(gen.var_types.get(node.target)) or 'int64_t'
            _ct_saved = (node.target in gen._comptime_vals,
                         gen._comptime_vals.get(node.target))
            i = start
            while (step > 0 and i < stop) or (step < 0 and i > stop):
                gen._safe_coerce_emit('int', dst, str(i), node.target)
                gen._comptime_vals[node.target] = i
                _bscope = ginf._open_block_scope(gen)
                for s in node.body:
                    gen.gen_stmt(s)
                ginf._close_block_scope(gen, _bscope)
                i += step
            if _ct_saved[0]:
                gen._comptime_vals[node.target] = _ct_saved[1]
            else:
                gen._comptime_vals.pop(node.target, None)
            return
    elif (isinstance(node.iterable, gimple_ctypes.CallExpr)
            and isinstance(node.iterable.func, gimple_ctypes.IdentExpr)
            and node.iterable.func.name == 'reversed'
            and len(node.iterable.args or []) == 1
            and isinstance(node.iterable.args[0], gimple_ctypes.CallExpr)
            and isinstance(node.iterable.args[0].func, gimple_ctypes.IdentExpr)
            and node.iterable.args[0].func.name == 'range'):
        # `comptime for i in reversed(range(...))` (std.math.polynomial's
        # `_horner_evaluate`: `reversed(range(num_coefficients - 2))`): the
        # range arm above matches only a bare `range(...)`, so this spelling
        # fell through every arm to the emit-nothing drop and the Horner
        # loop ran ZERO iterations — only the seed `fma` survived, and
        # `exp(1.0)` printed 1.0 through `max(..., xc)`. Same const-int
        # arities as the range arm, values reversed, then the identical
        # unroll emission (declare, save/restore the comptime binding).
        _rargs = node.iterable.args[0].args
        _rivals = [gen._eval_const_int(a) for a in _rargs]
        _rvals = None
        if len(_rivals) == 1 and _rivals[0] is not None:
            _rvals = list(range(0, _rivals[0]))
        elif len(_rivals) == 2 and all(v is not None for v in _rivals):
            _rvals = list(range(_rivals[0], _rivals[1]))
        elif (len(_rivals) == 3 and all(v is not None for v in _rivals)
                and _rivals[2] != 0):
            _rvals = list(range(_rivals[0], _rivals[1], _rivals[2]))
        if _rvals is not None:
            _rvals.reverse()
            if node.target not in gen.var_types:
                gen._declare_var(node.target, 'int64_t')
            dst = _elem_name(gen.var_types.get(node.target)) or 'int64_t'
            _ct_saved = (node.target in gen._comptime_vals,
                         gen._comptime_vals.get(node.target))
            for i in _rvals:
                gen._safe_coerce_emit('int', dst, str(i), node.target)
                gen._comptime_vals[node.target] = i
                _bscope = ginf._open_block_scope(gen)
                for s in node.body:
                    gen.gen_stmt(s)
                ginf._close_block_scope(gen, _bscope)
            if _ct_saved[0]:
                gen._comptime_vals[node.target] = _ct_saved[1]
            else:
                gen._comptime_vals.pop(node.target, None)
            return
    elif (isinstance(node.iterable, gimple_ctypes.CallExpr)
            and isinstance(node.iterable.func, gimple_ctypes.IdentExpr)
            and node.iterable.func.name == 'product'):
        # PART 6 (2026-10-23, family B): `comptime for i, j in product(range(2),
        # range(2))` — the test_product._param family (ladder idx 4/10/16).
        # Real Mojo runs a comptime loop in the COMPILER: the 4/8/16 body
        # executions happen at compile time, so the runtime assert sees the
        # accumulated trip_count. Before this branch every non-`range`
        # iterable fell through to the `if not unrolled: pass` drop below —
        # the body never emitted, trip_count stayed 0, and the ladder's idx
        # 4/10/16 asserted 0 against 4/8/16 (measured: `FAIL assert_equal:
        # words 0 / 42949673xx` + abort rc=134, the same signature D2 carried
        # for all three). Unroll the Cartesian product when EVERY argument is
        # a const-int `range(...)` — per axis, the same three arities the
        # range branch above evaluates — and emit the body once per
        # combination with each target bound to its concrete value, rightmost
        # axis varying fastest (the product order test_product4_order pins:
        # "Rightmost iterator varies fastest"). Every body statement lowers
        # through the ordinary runtime path; the emitted statements are the
        # same shapes as test_product4's green RUNTIME loop body, measured in
        # the D2-era C (tuple-literal MojoList construction,
        # mojo_list_contains_int membership, std_testing___init___assert_true,
        # the trip_count AugAssign) — only the loop mechanics differ.
        #
        # The gate stays narrow on purpose: multi-target only, and at least
        # two iterables — a 1-iterable `product(...)` would bind each target
        # a 1-tuple in real Mojo, a shape no measured test uses, and guessing
        # its scalar-vs-tuple semantics here would be the speculative-green
        # this branch exists to avoid. Any gate miss (non-range argument,
        # non-const argument, target/argument arity mismatch) falls through
        # to the pre-branch drop, exactly today's behaviour. The cap only
        # ever makes the branch MORE conservative — beyond it the loop drops
        # red with a named reason, never a false green: the Cartesian product
        # is multiplicatively explosive in a way the single-axis range
        # unroll is not, while the measured tests use ≤ 16 combinations.
        _ranges = []
        for _a in node.iterable.args:
            if not (isinstance(_a, gimple_ctypes.CallExpr)
                    and isinstance(_a.func, gimple_ctypes.IdentExpr)
                    and _a.func.name == 'range'):
                _ranges = None
                break
            _ivals = [gen._eval_const_int(x) for x in _a.args]
            if len(_ivals) == 1 and _ivals[0] is not None:
                _ranges.append((0, _ivals[0], 1))
            elif len(_ivals) == 2 and all(v is not None for v in _ivals):
                _ranges.append((_ivals[0], _ivals[1], 1))
            elif len(_ivals) == 3 and all(v is not None for v in _ivals):
                _ranges.append((_ivals[0], _ivals[1], _ivals[2]))
            else:
                _ranges = None
                break
        if (_ranges is not None and len(_ranges) >= 2
                and for_target_is_tuple(node.target)):
            _axes = []
            for _s, _e, _st in _ranges:
                _vals = []
                _i = _s
                while (_st > 0 and _i < _e) or (_st < 0 and _i > _e):
                    _vals.append(_i)
                    _i += _st
                _axes.append(_vals)
            _names = for_target_names(node.target)
            if len(_names) == len(_ranges):
                _combs = [()]
                for _ax in _axes:
                    _combs = [_c + (_v,) for _c in _combs for _v in _ax]
                if len(_combs) <= 256:
                    for _t in _names:
                        if _t not in gen.var_types:
                            gen._declare_var(_t, 'int64_t')
                    _ct_saved = [(n, n in gen._comptime_vals,
                                  gen._comptime_vals.get(n)) for n in _names]
                    for _combo in _combs:
                        for _t, _v in zip(_names, _combo):
                            _dst = _elem_name(gen.var_types.get(_t)) or 'int64_t'
                            gen._safe_coerce_emit(
                                'int', _dst, str(_v), _t)
                            gen._comptime_vals[_t] = _v
                        _bscope = ginf._open_block_scope(gen)
                        for s in node.body:
                            gen.gen_stmt(s)
                        ginf._close_block_scope(gen, _bscope)
                    for _n, _had, _old in _ct_saved:
                        if _had:
                            gen._comptime_vals[_n] = _old
                        else:
                            gen._comptime_vals.pop(_n, None)
                    return
    elif isinstance(node.iterable, (ListExpr, TupleExpr, gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr)) or isinstance(getattr(node.iterable, '__class__', None), type) and getattr(node.iterable.__class__, '__name__', '') == 'DictExpr' or (DictExpr is not None and isinstance(node.iterable, DictExpr)):
        # `comptime for x in [1, 2, 3]` / `(...,)`: unroll over compile-time
        # constant elements. The loop variable is bound in gen._comptime_vals
        # each iteration so comptime assert / constrained diagnostics that depend
        # on it evaluate correctly (comptime-for shapes beyond the gimple
        # unroller's bound forms).
        if DictExpr is not None and isinstance(node.iterable, DictExpr):
            pairs = getattr(node.iterable, 'pairs', None) or []
            cvals = []
            all_ok = True
            for pair in pairs:
                if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                    all_ok = False
                    break
                _v = gen._eval_const(pair[0])
                if _v is None:
                    all_ok = False
                    break
                cvals.append(_v)
        else:
            elems = getattr(node.iterable, 'elements', None) or []
            cvals = []
            all_ok = True
            for _e in elems:
                _v = gen._eval_const(_e)
                if _v is None:
                    all_ok = False
                    break
                cvals.append(_v)
        if all_ok and not for_target_is_tuple(node.target):
            dst = _elem_name(gen.var_types.get(node.target))
            if dst is None:
                # The elements decide the loop variable's ctype (a string
                # list is `char *`, not the old int64_t default — see
                # `_comptime_for_unroll_ctype` for the red that shipped).
                # None (object values, mixed or empty) keeps the historical
                # int64_t default and unrolls the body exactly as before:
                # such elements emit no assignment, only their comptime
                # values are inlined (see the helper's note).
                dst = _comptime_for_unroll_ctype(cvals)
                if dst is None:
                    dst = 'int64_t'
                gen._declare_var(node.target, dst)
            _ct_saved = (node.target in gen._comptime_vals,
                         gen._comptime_vals.get(node.target))
            for _v in cvals:
                gen._comptime_vals[node.target] = _v
                if isinstance(_v, bool):
                    gen._safe_coerce_emit('int', dst, '1' if _v else '0', node.target)
                elif isinstance(_v, int) and not isinstance(_v, bool):
                    gen._safe_coerce_emit('int', dst, str(_v), node.target)
                elif isinstance(_v, str):
                    try:
                        _sv = gen._emit_string_literal(_v)
                        if (not gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._var_of(gen, node.target))):
                            _var_put(gen, node.target, 'char *')
                        gen._safe_coerce_emit('char *', 'char *', _sv, node.target)
                    except Exception:
                        pass
                _bscope = ginf._open_block_scope(gen)
                for s in node.body:
                    gen.gen_stmt(s)
                ginf._close_block_scope(gen, _bscope)
            if _ct_saved[0]:
                gen._comptime_vals[node.target] = _ct_saved[1]
            else:
                gen._comptime_vals.pop(node.target, None)
            return
        if all_ok and for_target_is_tuple(node.target):
            _names = for_target_names(node.target)
            _rows = []
            _ok_unpack = True
            for _i, _e in enumerate(elems):
                _cv = cvals[_i]
                if isinstance(_cv, (tuple, list)) and len(_cv) == len(_names):
                    _rows.append(list(_cv))
                    continue
                _sub = getattr(_e, 'elements', None)
                if _sub is None or len(_sub) != len(_names):
                    _ok_unpack = False
                    break
                _row = []
                for _se in _sub:
                    _sv = gen._eval_const(_se)
                    if _sv is None:
                        _ok_unpack = False
                        break
                    _row.append(_sv)
                if not _ok_unpack:
                    break
                _rows.append(_row)
            if _ok_unpack and _rows:
                for _ci, _t in enumerate(_names):
                    if _t not in gen.var_types:
                        # Per-column ctype, declared before the assignments:
                        # a string column under the int64_t default is the
                        # same red as the single-variable case above.
                        # None keeps the historical int64_t default (see the
                        # helper's note on the object/mixed/empty case).
                        _ct = _comptime_for_unroll_ctype(
                            [_r[_ci] for _r in _rows])
                        if _ct is None:
                            _ct = 'int64_t'
                        gen._declare_var(_t, _ct)
                _ct_saved = [(n, n in gen._comptime_vals,
                              gen._comptime_vals.get(n)) for n in _names]
                for _row in _rows:
                    for _t, _v in zip(_names, _row):
                        gen._comptime_vals[_t] = _v
                        _dst = _elem_name(gen.var_types.get(_t)) or 'int64_t'
                        if isinstance(_v, bool):
                            gen._safe_coerce_emit('int', _dst, '1' if _v else '0', _t)
                        elif isinstance(_v, int) and not isinstance(_v, bool):
                            gen._safe_coerce_emit('int', _dst, str(_v), _t)
                        elif isinstance(_v, str):
                            try:
                                _sv = gen._emit_string_literal(_v)
                                if (not gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._var_of(gen, _t))):
                                    _var_put(gen, _t, 'char *')
                                gen._safe_coerce_emit('char *', 'char *', _sv, _t)
                            except Exception:
                                pass
                    _bscope = ginf._open_block_scope(gen)
                    for s in node.body:
                        gen.gen_stmt(s)
                    ginf._close_block_scope(gen, _bscope)
                for _n, _had, _old in _ct_saved:
                    if _had:
                        gen._comptime_vals[_n] = _old
                    else:
                        gen._comptime_vals.pop(_n, None)
                return
    else:
        # Comptime for over a non-literal iterable that resolves to a constant
        # list/tuple/str (e.g. a comptime alias: `comptime vals = [1,2]; for i in
        # vals`, or `comptime s = "ab"; for c in s`). Bind loop targets in
        # gen._comptime_vals so comptime assert / constrained diagnostics that
        # depend on them evaluate correctly
        # (iteration over non-literal comptime values; subscript/string
        # collection ops).
        _resolved = gen._eval_const(node.iterable)
        if isinstance(_resolved, (list, tuple, str)) or isinstance(_resolved, dict):
            cvals = list(_resolved.keys()) if isinstance(_resolved, dict) else list(_resolved)
            elems = [None] * len(cvals)
            if not for_target_is_tuple(node.target):
                dst = _elem_name(gen.var_types.get(node.target))
                if dst is None:
                    # The elements decide the loop variable's ctype (a string
                    # list is `char *`, not the old int64_t default — see
                    # `_comptime_for_unroll_ctype` for the red that shipped).
                    # None (object values, mixed or empty) keeps the
                    # historical int64_t default and unrolls the body exactly
                    # as before (see the helper's note).
                    dst = _comptime_for_unroll_ctype(cvals)
                    if dst is None:
                        dst = 'int64_t'
                    gen._declare_var(node.target, dst)
                _ct_saved = (node.target in gen._comptime_vals,
                             gen._comptime_vals.get(node.target))
                for _v in cvals:
                    gen._comptime_vals[node.target] = _v
                    if isinstance(_v, bool):
                        gen._safe_coerce_emit('int', dst, '1' if _v else '0', node.target)
                    elif isinstance(_v, int) and not isinstance(_v, bool):
                        gen._safe_coerce_emit('int', dst, str(_v), node.target)
                    elif isinstance(_v, str):
                        try:
                            _sv = gen._emit_string_literal(_v)
                            if (not gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._var_of(gen, node.target))):
                                _var_put(gen, node.target, 'char *')
                            gen._safe_coerce_emit('char *', 'char *', _sv, node.target)
                        except Exception:
                            pass
                    _bscope = ginf._open_block_scope(gen)
                    for s in node.body:
                        gen.gen_stmt(s)
                    ginf._close_block_scope(gen, _bscope)
                if _ct_saved[0]:
                    gen._comptime_vals[node.target] = _ct_saved[1]
                else:
                    gen._comptime_vals.pop(node.target, None)
                return
            else:
                _names = for_target_names(node.target)
                _rows = []
                _ok_unpack = True
                for _cv in cvals:
                    if isinstance(_cv, (tuple, list)) and len(_cv) == len(_names):
                        _rows.append(list(_cv))
                    else:
                        _ok_unpack = False
                        break
                if _ok_unpack and _rows:
                    for _ci, _t in enumerate(_names):
                        if _t not in gen.var_types:
                            # Per-column ctype, declared before the
                            # assignments (see the literal-list sibling above).
                            # None keeps the historical int64_t default (see
                            # the helper's note on the object/mixed/empty case).
                            _ct = _comptime_for_unroll_ctype(
                                [_r[_ci] for _r in _rows])
                            if _ct is None:
                                _ct = 'int64_t'
                            gen._declare_var(_t, _ct)
                    _ct_saved = [(n, n in gen._comptime_vals,
                                  gen._comptime_vals.get(n)) for n in _names]
                    for _row in _rows:
                        for _t, _v in zip(_names, _row):
                            gen._comptime_vals[_t] = _v
                            _dst = _elem_name(gen.var_types.get(_t)) or 'int64_t'
                            if isinstance(_v, bool):
                                gen._safe_coerce_emit('int', _dst, '1' if _v else '0', _t)
                            elif isinstance(_v, int) and not isinstance(_v, bool):
                                gen._safe_coerce_emit('int', _dst, str(_v), _t)
                            elif isinstance(_v, str):
                                try:
                                    _sv = gen._emit_string_literal(_v)
                                    if (not gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._var_of(gen, _t))):
                                        _var_put(gen, _t, 'char *')
                                    gen._safe_coerce_emit('char *', 'char *', _sv, _t)
                                except Exception:
                                    pass
                        _bscope = ginf._open_block_scope(gen)
                        for s in node.body:
                            gen.gen_stmt(s)
                        ginf._close_block_scope(gen, _bscope)
                    for _n, _had, _old in _ct_saved:
                        if _had:
                            gen._comptime_vals[_n] = _old
                        else:
                            gen._comptime_vals.pop(_n, None)
                    return
    if not unrolled:
        pass






def _selfhost_literal_ctype(_val):
    """ctype for a literal / builtin-container-call RHS, or None.

    Deliberately an isinstance chain, NOT a `type(_val)`-keyed dict
    lookup: confirmed by hand that `type()` yields an unreliable
    (non-uniquely-identifying) tag self-hosted — the exact same bug
    class already found and fixed for `_WALK_FIELD_NAMES_CACHE` in
    gimple_exprtypes.py. A `dict.get(type(_val))` lookup against real
    class-object keys silently returned None for almost every value
    self-hosted (confirmed: ctok dropped from 141 matches via the shim
    to 22 self-hosted with the dict-lookup form), even though the
    lookup worked perfectly via the shim (CPython's `type()` IS a
    real, uniquely-identifying class object)."""
    if isinstance(_val, DictExpr):
        return 'MojoDict *'
    if isinstance(_val, ListExpr):
        return 'MojoList *'
    if isinstance(_val, TupleExpr):
        return 'MojoList *'
    if isinstance(_val, SetExpr):
        return 'MojoSet *'
    if isinstance(_val, StringLiteral):
        return 'char *'
    if isinstance(_val, BoolLiteral):
        return '_Bool'
    if isinstance(_val, IntLiteral):
        return 'int64_t'
    if isinstance(_val, CallExpr) and isinstance(_val.func, IdentExpr):
        _fn = _as_str(_val.func.name)
        if _fn == 'set' or _fn == 'frozenset':
            return 'MojoSet *'
        if _fn == 'dict':
            return 'MojoDict *'
        if _fn == 'list':
            return 'MojoList *'
    if isinstance(_val, TernaryExpr):
        # `X if cond else Y` (e.g. `gen._cpp_pending_tuple_slots =
        # list(_pre_slots) if (_pre_ok and _pre_slots) else None`, real
        # extracted-helper code in gimple_cpp_async.py) -- neither
        # branch alone is the whole RHS, so the top-level isinstance
        # checks above never matched and this field silently defaulted
        # to `int64_t` on BOTH the shim and self-hosted before this
        # case existed (the shim independently resolved the correct
        # type some other way downstream; self-hosted did not, which
        # is what this fix closes). Recurse into whichever branch
        # resolves to a real ctype first (a bare `None` branch
        # correctly yields nothing to prefer over the other).
        _tc = _selfhost_literal_ctype(_val.then_val)
        if _tc is not None:
            return _tc
        return _selfhost_literal_ctype(_val.else_val)
    return None


_SELFHOST_ANN_CTM = {'dict': 'MojoDict *', 'Dict': 'MojoDict *',
                     'list': 'MojoList *', 'List': 'MojoList *',
                     'set': 'MojoSet *', 'Set': 'MojoSet *',
                     'frozenset': 'MojoSet *',
                     'str': 'char *', 'String': 'char *',
                     'bool': '_Bool', 'Bool': '_Bool',
                     'int': 'int64_t', 'Int': 'int64_t',
                     'float': 'double', 'Float64': 'double'}


def _selfhost_ann_ctype(_ann):
    """ctype for a class-body / param type annotation string, or None.
    `X | None` / `Optional[X]` → `X *` for a struct name X; builtins mapped
    via _SELFHOST_ANN_CTM. Conservative: unknown → None (caller keeps its
    own default)."""
    # NOT `isinstance(_ann, str)`: callers pass `AssignStmt.type_ann` /
    # `VarDecl.type_ann`, both hardcoded ambiguous `int64_t` in
    # gimple_module_gen.py's struct_field_types (the field is legitimately
    # `str | None`, but the table lumps it in with the polymorphic
    # target/value slots). `mojo_isinstance`/`mojo_isinstance_p`
    # (runtime/fire_runtime.c) never implement type_id 4 (str) for an
    # ambiguous boxed int64_t -- they unconditionally return 0 -- so
    # `isinstance(_ann, str)` is FALSE self-hosted for every real string
    # value here, not just malformed ones (confirmed: this is what made
    # `.type_ann` look "corrupted, neither str nor None" throughout the
    # Finding 5 investigation -- it wasn't corruption, isinstance(x, str)
    # simply cannot answer True for this field's representation). `is None`
    # is unaffected (a direct sentinel-value compare, not a type dispatch),
    # and `_as_str` is this codebase's established zero-cost cast for
    # exactly this "backend erased a real str to int64_t" shape -- same
    # fix pattern as every other `_as_str(...)` call in this file.
    if _ann is None:
        return None
    _s = _as_str(_ann).strip()
    for _drop in (' | None', 'None | ', 'Optional[', ']'):
        _s = _s.replace(_drop, '')
    _s = _s.strip()
    if not _s:
        return None
    _base = _s.split('[', 1)[0].split('.')[-1].strip()
    if _base in _SELFHOST_ANN_CTM:
        return _SELFHOST_ANN_CTM[_base]
    # A bare CapWord names a struct type → pointer.
    if _base and _base[0].isupper() and _base.isidentifier():
        return f'{_base} *'
    return None


def _selfhost_merge_field(_fields: dict[str, str], _name: str, _ct: str):
    _cur = _fields.get(_name)
    # A generic default (`int`/`int64_t`) must yield to ANY more specific
    # ctype seen later for the same field, not just a pointer type -- the
    # earlier `_ct.endswith(' *')`-only check let a `_Bool` literal seen
    # after an `int64_t` default get silently dropped (a real, confirmed
    # shim-vs-noshim divergence: `_selfhost_gimplegen_registered` etc.
    # stuck at `int64_t` self-hosted while the shim correctly settled on
    # `_Bool`).
    if _cur is None or (gimple_ctypes.TypeLattice.is_int_word_or_bool(_cur)
                         and (gimple_ctypes.TypeLattice.ends_in_star(_ct) or gimple_ctypes.TypeLattice.is_bool(_ct))):
        _fields[_name] = _ct


def _selfhost_walk_stmts_for_assign_targets(stmts: list, p0, fields):
    """Narrow, statement-only recursive walker used ONLY by
    `_selfhost_scan_gimplegen_extra_fields` — deliberately NOT the shared
    `gimple_exprtypes._walk_ast` (a full generic-dataclass-reflection
    walker used ~48 places across the compiler, and the documented
    subject of a well-known, actively-tracked O(N^2) whole-program
    rescan cost — see the `_walk_ast` re-scan bug,
    closed). `self.x = <literal>` assignments are always
    direct statements, never nested inside an expression, so this only
    needs to recurse into STATEMENT-level body-bearing fields (if/while/
    for/try/with/match/comptime blocks) — far cheaper and, critically,
    self-hosted-safe: an attempt to instead fix `_walk_ast` itself
    (reordering its `dataclasses.is_dataclass` check ahead of its
    scalar-leaf isinstance checks, which were found to misclassify real
    AST dataclass instances as scalars self-hosted) made the shared
    walker recurse correctly for the FIRST time self-hosted — and that
    alone was enough to trigger the above O(N^2) rescan's real cost on
    literally any file's `--dump-full` self-compile (confirmed
    reproducing standalone on `gimple_gen_loops.py` alone, unrelated to
    this scan), causing multi-GB RSS growth and a SIGSEGV. Fixing the
    shared utility is out of scope for this investigation; this
    dedicated walker sidesteps it entirely for GimpleGen's own narrow
    need. Mutates `fields` via `_selfhost_merge_field`; no return value.

    NOTE: `isinstance(x, (A, B))` with a tuple of types is unreliable
    self-hosted (always evaluates False) — every check below is a
    separate `isinstance(x, A) or isinstance(x, B)` chain instead."""
    for _n in stmts:
        if isinstance(_n, MultiAssignStmt):
            _targets = _n.targets
        elif isinstance(_n, AssignStmt):
            _targets = [_n.target]
        else:
            _targets = None
        if _targets is not None:
            for _tgt in _targets:
                # `_as_str()` on `_tgt.obj.name` — a boxed self-hosted
                # AST-field read compared directly with `==` against
                # `p0` is the exact established bug class this codebase
                # has hit repeatedly; confirmed by hand this was the
                # single remaining self-hosted divergence at this layer.
                if (isinstance(_tgt, MemberExpr)
                        and isinstance(_tgt.obj, IdentExpr)
                        and _as_str(_tgt.obj.name) == _as_str(p0)):
                    _ct = _selfhost_literal_ctype(_n.value)
                    if _ct is not None:
                        # `_as_str()` on the field name — a boxed
                        # self-hosted AST-field read used directly as a
                        # dict key is a recurring corruption bug class
                        # in this codebase.
                        _selfhost_merge_field(fields, _as_str(_tgt.member), _ct)
        if isinstance(_n, IfStmt):
            _selfhost_walk_stmts_for_assign_targets(_n.then_body, p0, fields)
            for _ec, _eb in _n.elifs:
                _selfhost_walk_stmts_for_assign_targets(_eb, p0, fields)
            if _n.else_body:
                _selfhost_walk_stmts_for_assign_targets(_n.else_body, p0, fields)
        elif isinstance(_n, ComptimeIfStmt):
            _selfhost_walk_stmts_for_assign_targets(_n.then_body, p0, fields)
            for _ec, _eb in _n.elifs:
                _selfhost_walk_stmts_for_assign_targets(_eb, p0, fields)
            if _n.else_body:
                _selfhost_walk_stmts_for_assign_targets(_n.else_body, p0, fields)
        elif isinstance(_n, WhileStmt) or isinstance(_n, ForStmt) or isinstance(_n, ComptimeForStmt):
            _selfhost_walk_stmts_for_assign_targets(_n.body, p0, fields)
            _eb2 = getattr(_n, 'else_body', None)
            if _eb2:
                _selfhost_walk_stmts_for_assign_targets(_eb2, p0, fields)
        elif isinstance(_n, TryStmt):
            _selfhost_walk_stmts_for_assign_targets(_n.body, p0, fields)
            for _h in _n.handlers:
                _selfhost_walk_stmts_for_assign_targets(_h.body, p0, fields)
            if _n.else_body:
                _selfhost_walk_stmts_for_assign_targets(_n.else_body, p0, fields)
            if _n.finally_body:
                _selfhost_walk_stmts_for_assign_targets(_n.finally_body, p0, fields)
        elif isinstance(_n, WithStmt):
            _selfhost_walk_stmts_for_assign_targets(_n.body, p0, fields)
        elif isinstance(_n, MatchStmt):
            for _c in _n.cases:
                _selfhost_walk_stmts_for_assign_targets(_c.body, p0, fields)


def _selfhost_scan_gimplegen_extra_fields(_src_dir=None) -> dict[str, str]:
    """`{attr_name: ctype}` for every GimpleGen instance attribute first
    bound OUTSIDE `class GimpleGen`'s own body — i.e. `gen.<attr> = <literal>`
    / `self.<attr> = <literal>` inside the extracted backend helper functions
    (`gen.bb_counter = 2` in emit_infra.py, `gen._loop_depth = ...` in
    emit_calls.py, ...). The `class GimpleGen` scan can't see these, so they
    default to opaque `int` and a real pointer stored into that field
    truncates → segfault.

    Only literal RHS is trustworthy for a ctype; `gen.x = f()` gives nothing
    and is left to `_inferred_param_types` / the frozen table. Cached on the
    mtime set of implementation sources under the resolved source dir
    (root `gimple_*.py` + `mojo/middle` + `mojo/backend_gimple`).

    `_src_dir` (`gen._selfhost_src_dir`, threaded through from
    `_selfhost_register_gimplegen`) is tried FIRST, then
    `gimple_codegen._SELFHOST_DIR` — the same fallback order as
    `_selfhost_load_gimplegen_class` in gimple_codegen.py. The process CWD
    and its parent are deliberately NOT candidates (part 10 parts 1/3): a
    directory that happens to hold a `gimple_*.py` would otherwise be
    scanned as compiler source. In the COMPILED binary `_SELFHOST_DIR` is
    the build-time source directory (`module_loader.compiler_source_dir`,
    part 2), not the CWD, so no CWD fallback is needed there either.

    File discovery goes through `gimple_codegen._selfhost_impl_py_files`
    (os.listdir-based): confirmed by hand that `glob.glob` silently returns
    0 matches self-hosted regardless of directory correctness."""
    _files: list[str] = []
    for _cand_dir in (_src_dir, gimple_codegen._SELFHOST_DIR):
        if _cand_dir is None:
            continue
        _cand_files: list[str] = _selfhost_impl_py_files(_cand_dir)
        _cand_files = [f for f in _cand_files if os.path.isfile(f)]
        if _cand_files:
            _files = _cand_files
            break
    _key = 'k#' + _selfhost_files_key(_files)
    _hit = _SELFHOST_EXTRA_FIELD_CACHE.get(_key)
    if _hit is not None:
        return _hit
    _fields: dict[str, str] = {}
    for _f in _files:
        _mod: list = _selfhost_parsed_source(_f)
        for _fn in _mod:
            if not (isinstance(_fn, FunctionDef) and _fn.params
                    and _fn.params[0][0].lstrip('*') in ('gen', 'self')):
                continue
            _p0 = _fn.params[0][0].lstrip('*')
            _selfhost_walk_stmts_for_assign_targets(_fn.body, _p0, _fields)
    _SELFHOST_EXTRA_FIELD_CACHE[_key] = _fields
    return _fields


def _selfhost_gimplegen_field_types(gg_cls, _src_dir=None) -> dict:
    """`{field_name: ctype}` for `class GimpleGen` — its own `__init__` /
    method / class-body `self.X = <literal>` writes (compact literal-only
    inference, everything else → `int64_t`, refined later by
    `_inferred_param_types` / `_mojo_dispatch_getattr`), UNIONed with the
    extracted-helper writes (`_selfhost_scan_gimplegen_extra_fields`).

    This is what a nested temp_gen that never sees `class GimpleGen`'s
    StructDef in its own `stmts`/`imported_stmts` registers into the shared
    `struct_field_types['GimpleGen']` so `self`/`gen` params can be typed."""
    # Not `dict(_selfhost_scan_gimplegen_extra_fields())` — the self-hosted
    # backend's dict-copy-constructor is unreliable for this shape (same
    # class of bug as gimple_module_gen.py's matching fix, e8598e1):
    # rebuild via an indexed loop + _as_str instead of trusting dict() to
    # preserve key/value C types across the copy.
    _fields: dict = {}
    _sf_src = _selfhost_scan_gimplegen_extra_fields(_src_dir)
    for _sfk in _sf_src:
        _fields[_as_str(_sfk)] = _as_str(_sf_src[_sfk])
    if gg_cls is None:
        return _fields
    # class-body attrs (`_KNOWN_SIGS = {...}`, `_cpp_kwfwd_counter = 0`, ...)
    for _fld in getattr(gg_cls, 'fields', []):
        if isinstance(_fld, AssignStmt) and isinstance(_fld.target, IdentExpr):
            _ct = (_selfhost_ann_ctype(getattr(_fld, 'type_ann', None))
                   or _selfhost_literal_ctype(_fld.value))
            if _ct is not None:
                _selfhost_merge_field(_fields, _as_str(_fld.target.name), _ct)
        elif isinstance(_fld, VarDecl) and _fld.name:
            _ct = _selfhost_ann_ctype(getattr(_fld, 'type_ann', None))
            _selfhost_merge_field(_fields, _as_str(_fld.name), _ct or 'int64_t')
    # `__init__(self, ..., module_name="", ...)` param defaults: a bare
    # `self.module_name = module_name` in the body carries no literal RHS,
    # so infer the field ctype from the parameter's own default value /
    # annotation. Without this `module_name` stayed int64_t and every
    # `gen.module_name`-based module-name compare (`_global_to_module`
    # ownership, `_<mod>_globals` struct routing) read boxed garbage.
    _init_param_ct: dict = {}
    # NOT `_m.name != '__init__'` (even wrapped in `_as_str()`) -- confirmed
    # by hand that reading `.name` off a FunctionDef from THIS specific
    # object graph (the runtime meta-reparse of gimple_codegen.py done by
    # `_selfhost_load_gimplegen_class`, invoking the self-hosted-compiled
    # Parser as a library call rather than through the ordinary compile
    # flow) comes back as outright corrupted garbage self-hosted for EVERY
    # method (logged: every one of 363 methods printed the same nonsense
    # bytes, not merely a comparison failure) -- a different, deeper bug
    # than any `_as_str()` fix addresses. `__init__` is reliably the FIRST
    # method GimpleGen declares (confirmed via the shim's own method-name
    # log), so use position instead of a name read/compare that's known
    # broken on this object graph.
    _gg_methods_list = getattr(gg_cls, 'methods', [])
    if _gg_methods_list:
        _m = _gg_methods_list[0]
        for _pn, _pt in (getattr(_m, 'params', None) or []):
            _bare = _as_str(_pn).lstrip('*')
            _pc = _selfhost_ann_ctype(_pt)
            if _pc is not None:
                _init_param_ct[_bare] = _pc
        for _pn2, _dv in (getattr(_m, 'param_defaults', None) or {}).items():
            _bare2 = _as_str(_pn2).lstrip('*')
            if _bare2 not in _init_param_ct:
                _lc = _selfhost_literal_ctype(_dv)
                if _lc is not None:
                    _init_param_ct[_bare2] = _lc
    # `self.X = <literal>` in every method body (dominated by __init__).
    # Deliberately NOT `gimple_exprtypes._walk_ast(_m.body)` -- the same
    # shared-utility bug already worked around in
    # `_selfhost_scan_gimplegen_extra_fields` (isinstance(node, str/int/
    # float/bool) misclassifies real AST dataclass instances self-hosted,
    # so the walker barely recurses past the top level of a method body)
    # applies here too; any `self.X = <literal>` nested inside an if/for/
    # try/with/match block in `__init__` or another method went
    # undetected self-hosted, defaulting those fields to `int64_t`.
    # Confirmed by hand: after this class's whole GimpleGen struct
    # matched the shim in total field COUNT, ~19 fields (`do_imports`,
    # `_dispatch_solver`, `_cpp_gen_self_struct`, ...) still showed
    # `int64_t` self-hosted where the shim had the correct `_Bool`/
    # `char *`/`DispatchSolver *`/etc — this scan is where they're set.
    for _m in getattr(gg_cls, 'methods', []):
        _selfhost_walk_stmts_for_self_assigns(_m.body, _fields, _init_param_ct)
    return _fields


def _selfhost_walk_stmts_for_self_assigns(stmts: list, fields, init_param_ct):
    """Narrow, statement-only recursive walker for `self.X = <literal>`
    assignments inside a GimpleGen method body — the sibling of
    `_selfhost_walk_stmts_for_assign_targets` (same rationale: avoids
    the shared, self-hosted-broken `gimple_exprtypes._walk_ast`).
    Mutates `fields` via `_selfhost_merge_field`; no return value."""
    for _n in stmts:
        if (isinstance(_n, AssignStmt)
                and isinstance(_n.target, MemberExpr)
                and isinstance(_n.target.obj, IdentExpr)
                and _as_str(_n.target.obj.name) == 'self'):
            # NOTE: `getattr(_n, 'type_ann', None)` was confirmed by hand
            # to read as non-string garbage self-hosted for at least some
            # assignments in this method body (e.g. `self._dispatch_
            # solver: DispatchSolver | None = None`) -- the same class of
            # attribute-read corruption already found on `.name` for
            # FunctionDef objects from this same runtime-meta-reparsed
            # `class GimpleGen` object graph (see `_selfhost_gimplegen_
            # field_types`'s docstring/comments). `_selfhost_ann_ctype`
            # safely returns None for a non-string input, so this doesn't
            # crash -- it just silently loses the annotation-based type
            # for whichever fields hit it, leaving them at the generic
            # `int64_t` fallback. NOT fixed here; flagged as a deeper,
            # unresolved followup in bugs/CODEGEN_noshim_dumpfull_
            # preexisting_divergence.md — reading ANY attribute off an
            # object from this object graph may be unreliable, not just
            # `.name`/`.type_ann` specifically, so a real fix likely needs
            # to avoid re-parsing `class GimpleGen` via this runtime path
            # at all rather than patching individual field reads.
            _swfsa_member = _as_str(_n.target.member)
            if _swfsa_member == '_dispatch_solver':
                # `self._dispatch_solver: DispatchSolver | None = None` --
                # confirmed by hand (env-gated diagnostic) that `.type_ann`
                # reads back as neither a string NOR None self-hosted for
                # THIS one assignment (genuine value corruption on this
                # object graph, not a comparison/typing bug any `_as_str()`
                # cast can fix -- unlike every other `X | None`-annotated
                # GimpleGen field, all of which use a BUILTIN type name
                # (list/str/dict) resolved via `_SELFHOST_ANN_CTM` rather
                # than this function's separate bare-CapWord-struct-name
                # branch). `DispatchSolver` is a real, always-known struct
                # (gimple_solvers.py) for this one specific field, so
                # hardcode it directly -- same shape of narrow, name-based
                # exception `_struct_method_qualifier` already uses for
                # `Span`/`GimpleGen`.
                _selfhost_merge_field(fields, _swfsa_member, 'DispatchSolver *')
                continue
            _ct = (_selfhost_ann_ctype(getattr(_n, 'type_ann', None))
                   or _selfhost_literal_ctype(_n.value))
            if _ct is None and isinstance(_n.value, IdentExpr):
                _ct = init_param_ct.get(_as_str(_n.value.name))
            _selfhost_merge_field(fields, _swfsa_member, _ct or 'int64_t')
        if isinstance(_n, IfStmt):
            _selfhost_walk_stmts_for_self_assigns(_n.then_body, fields, init_param_ct)
            for _ec, _eb in _n.elifs:
                _selfhost_walk_stmts_for_self_assigns(_eb, fields, init_param_ct)
            if _n.else_body:
                _selfhost_walk_stmts_for_self_assigns(_n.else_body, fields, init_param_ct)
        elif isinstance(_n, ComptimeIfStmt):
            _selfhost_walk_stmts_for_self_assigns(_n.then_body, fields, init_param_ct)
            for _ec, _eb in _n.elifs:
                _selfhost_walk_stmts_for_self_assigns(_eb, fields, init_param_ct)
            if _n.else_body:
                _selfhost_walk_stmts_for_self_assigns(_n.else_body, fields, init_param_ct)
        elif isinstance(_n, WhileStmt) or isinstance(_n, ForStmt) or isinstance(_n, ComptimeForStmt):
            _selfhost_walk_stmts_for_self_assigns(_n.body, fields, init_param_ct)
            _eb2 = getattr(_n, 'else_body', None)
            if _eb2:
                _selfhost_walk_stmts_for_self_assigns(_eb2, fields, init_param_ct)
        elif isinstance(_n, TryStmt):
            _selfhost_walk_stmts_for_self_assigns(_n.body, fields, init_param_ct)
            for _h in _n.handlers:
                _selfhost_walk_stmts_for_self_assigns(_h.body, fields, init_param_ct)
            if _n.else_body:
                _selfhost_walk_stmts_for_self_assigns(_n.else_body, fields, init_param_ct)
            if _n.finally_body:
                _selfhost_walk_stmts_for_self_assigns(_n.finally_body, fields, init_param_ct)
        elif isinstance(_n, WithStmt):
            _selfhost_walk_stmts_for_self_assigns(_n.body, fields, init_param_ct)
        elif isinstance(_n, MatchStmt):
            for _c in _n.cases:
                _selfhost_walk_stmts_for_self_assigns(_c.body, fields, init_param_ct)


def _dvt_val_cts(_ann):
    if not isinstance(_ann, str):
        return None
    _s = _ann.strip()
    if not ((_s.startswith('dict[') or _s.startswith('Dict['))
            and _s.endswith(']')):
        return None
    _inner = _s[_s.index('[') + 1:-1]
    _parts = gimple_ctypes._split_top_level_commas(_inner)
    if len(_parts) != 2:
        return None
    _vann = _parts[1].strip()
    _outer = _selfhost_ann_ctype(_vann)
    if _outer is None:
        _outer = 'int64_t'
    _nested = None
    if gimple_ctypes.TypeLattice.is_dict(_outer):
        _nv = _dvt_val_cts(_vann)
        if _nv is not None:
            _nested = _nv[0]
    elif (gimple_ctypes.TypeLattice.is_set(_outer) or gimple_ctypes.TypeLattice.is_list(_outer)):
        # `dict[K, list[E]]` / `dict[K, set[E]]` — E, so `d.get(k)[i]`
        # / `for x in d.get(k)` reads with the right accessor instead
        # of boxing (e.g. `func_param_types: dict[str, list[str]]` ->
        # `func_param_types.get(fn)[0]` must be a real `char *`, not a
        # pointer-decimal cast target).
        _vbase = _vann.split('[', 1)[0].strip()
        if _vbase in ('list', 'List', 'set', 'Set', 'frozenset') and '[' in _vann:
            _einner = _vann[_vann.index('[') + 1:_vann.rindex(']')].strip()
            _eparts = gimple_ctypes._split_top_level_commas(_einner)
            if len(_eparts) == 1 and _eparts[0].strip():
                _ec = _selfhost_ann_ctype(_eparts[0].strip())
                if _ec is not None and not gimple_ctypes.TypeLattice.is_word(_ec):
                    _nested = _ec
    return (_outer, _nested)



def _dvt_consider(_out, _tgt, _ann):
    _fname = None
    if (isinstance(_tgt, MemberExpr) and isinstance(_tgt.obj, IdentExpr)
            and _tgt.obj.name == 'self'):
        _fname = _tgt.member
    elif isinstance(_tgt, IdentExpr):
        _fname = _tgt.name
    if _fname is None or _fname in _out:
        return
    _r = _dvt_val_cts(_ann)
    if _r is not None:
        _out[_fname] = (_r[0], _r[1], str(_ann).strip())



def _elem_ann_consider(out: dict, tgt, ann) -> None:
    """One `set[X]` / `list[X]` field annotation into `out` (field -> `X`)."""
    fname = None
    if (isinstance(tgt, MemberExpr) and isinstance(tgt.obj, IdentExpr)
            and tgt.obj.name == 'self'):
        fname = _as_str(tgt.member)
    elif isinstance(tgt, IdentExpr):
        fname = _as_str(tgt.name)
    if fname is None or fname in out or ann is None:
        return
    a = _as_str(str(ann)).strip()
    lb = a.find('[')
    if lb <= 0 or not a.endswith(']'):
        return
    head = a[:lb].strip()
    if head not in ('set', 'Set', 'frozenset', 'list', 'List'):
        return
    inner = a[lb + 1:-1].strip()
    if inner == '' or ',' in inner:
        return
    out[fname] = inner


def _selfhost_gimplegen_elem_anns(gg_cls) -> dict:
    """`{field_name: element_annotation}` for every `class GimpleGen` field
    annotated `set[X]` / `list[X]` -- the element-type half of what
    `_selfhost_gimplegen_dict_val_types` recovers for dicts, for the same
    reason: a nested temp_gen compiling a backend module never sees `class
    GimpleGen`'s StructDef, so `gen.<field>` read there carried no element
    type, and `gen._extra_no_mangle.add(m['body_name'])` put a string word
    under the INT tag where `name in gen._extra_no_mangle` (a `char *`
    probe) could never find it -- every generator body the self-hosted
    compiler emitted was then overload-mangled under a name its trampoline
    does not call."""
    out: dict = {}
    if gg_cls is None:
        return out
    for _fld in getattr(gg_cls, 'fields', []):
        if isinstance(_fld, AssignStmt):
            _elem_ann_consider(out, _fld.target, getattr(_fld, 'type_ann', None))
        elif isinstance(_fld, VarDecl) and _fld.name:
            _elem_ann_consider(out, IdentExpr(_fld.name), getattr(_fld, 'type_ann', None))
    for _m in getattr(gg_cls, 'methods', []):
        for _n in gimple_exprtypes._walk_ast(_m.body):
            if isinstance(_n, AssignStmt) and getattr(_n, 'type_ann', None):
                _elem_ann_consider(out, _n.target, str(_n.type_ann))
    return out


def _selfhost_gimplegen_dict_val_types(gg_cls) -> dict:
    """`{field_name: (outer_val_ctype, nested_val_ctype_or_None, raw_ann)}` for every
    `class GimpleGen` instance/class field annotated `dict[K, V]` (or
    `dict[K, dict[K2, V2]]`) — parsed straight from the real declared
    annotation, bracket-aware (so `dict[str, dict[str, str]]` yields
    `('MojoDict *', 'char *')`, not a mangled 3-way naive split).

    A nested temp_gen compiling a backend `gimple_*.py` module never sees
    `class GimpleGen`'s StructDef, so `_seed_struct_field_types`'
    `_annotation_dict_val_type` seeding of `_field_dict_val_types` /
    `_field_dict_nested_val_types` never runs for it — `gen.struct_field_types
    [k]` / `.get(k, {})` then loses its `MojoDict *` value type and every
    `member in field_map` / `_known_field_type` lookup silently no-ops on an
    int64_t. This recovers exactly that seeding for GimpleGen."""
    _out: dict = {}
    if gg_cls is None:
        return _out

    for _fld in getattr(gg_cls, 'fields', []):
        if isinstance(_fld, AssignStmt):
            _dvt_consider(_out, _fld.target, getattr(_fld, 'type_ann', None))
        elif isinstance(_fld, VarDecl) and _fld.name:
            _dvt_consider(_out, IdentExpr(_fld.name), getattr(_fld, 'type_ann', None))
    for _m in getattr(gg_cls, 'methods', []):
        for _n in gimple_exprtypes._walk_ast(_m.body):
            if isinstance(_n, AssignStmt) and getattr(_n, 'type_ann', None):
                _dvt_consider(_out, _n.target, str(_n.type_ann))
    return _out




def _sgfs_fn_delegate_target(_m, _idx: dict):
    """Hoisted out of `_selfhost_gimplegen_frozen_sigs` (module-level, not a
    nested closure) — see that function's docstring for why: a nested
    closure capturing `gen`/other locals from inside a function this big
    is exactly the "lifted closure" shape that has repeatedly erased or
    nondeterministically allocated its env struct elsewhere this session
    (see gimple_gen_exprs.py's `_lb_as_set`/`_lower_binary_set_op`, and
    this same bug class's own occurrence right here — confirmed via a real
    --dump-full fire.py determinism diff showing `_alloc_..._inferred_env
    ()` vs `(...*)0` for the SAME call site across two runs)."""
    _body = [s for s in _m.body
             if not (isinstance(s, ExprStmt)
                     and isinstance(s.value, StringLiteral))]
    if (len(_body) == 1 and isinstance(_body[0], ReturnStmt)
            and isinstance(_body[0].value, CallExpr)
            and isinstance(_body[0].value.func, MemberExpr)
            and isinstance(_body[0].value.func.obj, IdentExpr)):
        # `in` + index, not `.get()`: on the self-hosted path a `.get()` miss
        # answers a truthy box rather than None, which then read `.params`
        # off a non-node (AttributeError: params). `_as_str` makes the key a
        # real `char *` so the lookup is by content.
        _mem = _as_str(_body[0].value.func.member)
        if _mem in _idx:
            return _idx[_mem]
    return None


def _sgfs_inferred(gen, _inf_cache: dict, _fn):
    """Hoisted out of `_selfhost_gimplegen_frozen_sigs` — see
    `_sgfs_fn_delegate_target`'s docstring."""
    _k = id(_fn)
    if _k not in _inf_cache:
        try:
            _inf_cache[_k] = gen._infer_param_types(_fn) or {}
        except Exception:
            _inf_cache[_k] = {}
    return _inf_cache[_k]




def _sgfs_param_ct(gen, _inf_cache: dict, _ann, _pn, _tgt_fn, _tgt_pn, _pos, _self_fn):
    """Hoisted out of `_selfhost_gimplegen_frozen_sigs` — see
    `_sgfs_fn_delegate_target`'s docstring."""
    if not _ann_absent(_ann):
        return _sgfs_resolve_ann(gen, _ann)
    if _tgt_fn is not None and _pos < len(_as_funcdef_node(_tgt_fn).params):
        _ta = _as_funcdef_node(_tgt_fn).params[_pos][1]
        if not _ann_absent(_ta):
            return _sgfs_resolve_ann(gen, _ta)
    # `in` + index rather than `.get()` (a self-hosted `.get()` miss answers
    # a truthy box, not None); '' stands for "no evidence" (a C type is
    # never the empty string).
    _ct: str = ''
    if _tgt_fn is not None:
        _it: dict = _sgfs_inferred(gen, _inf_cache, _tgt_fn)
        if _as_str(_tgt_pn) in _it:
            _ct = _as_str(_it[_as_str(_tgt_pn)])
    if not _ct:
        _is: dict = _sgfs_inferred(gen, _inf_cache, _self_fn)
        if _as_str(_pn) in _is:
            _ct = _as_str(_is[_as_str(_pn)])
    if _ct:
        return _ct
    # A parameter's own default VALUE is type evidence (mirrors
    # gimple_module_gen.py's method-param pass): `sentinel='...'` is
    # `char *`, `is_self=False` is `_Bool`.
    for _dsrc in (_self_fn, _tgt_fn):
        if _dsrc is None:
            continue
        _dv = (getattr(_dsrc, 'param_defaults', None) or {}).get(
            _self_fn is _dsrc and _pn or _tgt_pn)
        if isinstance(_dv, StringLiteral):
            return 'char *'
        if isinstance(_dv, BoolLiteral):
            return '_Bool'
    return 'int64_t'


def _sgfs_inferred_ret(gen, _fn):
    """`gen._infer_return_type(_fn.body, _fn)` with this compiler's own
    AST-node class names PRESENT (presence only, `{}` fields) in
    `struct_field_types` for the duration, restored after.

    The frozen pass runs against the near-empty root gen — by design (see
    `_selfhost_gimplegen_frozen_sigs`) — but return inference's
    isinstance-pin arm (`if isinstance(s, StructDef): return s`) answers
    `int64_t` for a struct name nothing has registered yet, where the
    definition-side inference that emits the prototype, run later with the
    full registry, answers `StructDef *`; every caller reading the frozen
    table then declared the result `int64_t` (the `-Wint-conversion`
    errors at `gen._find_imported_struct(...)` call sites). Presence is
    the whole condition that arm tests (measured: a bare
    `'StructDef': {}` entry flips that inference to `StructDef *`), and
    presence-only seeding cannot engage the field-shape-matching
    inference this pass avoids — there are no fields to match — so the
    near-empty-registry design of the pass is otherwise untouched. Every
    name seeded is a real Python class this compiler always has: the
    same rule `_sgfs_resolve_ann` applies.

    What presence cannot fix is a bare field-read return (`return
    fn.body`): the receiver parameter is untyped here and
    `_known_field_type` abstains on the one dissenting field annotation
    (`LambdaExpr.body: object`) — measured `int64_t` with parsed field
    maps and param seeding alike. That shape is closed at the source
    instead: the method carries a return annotation, which both sides
    honor (see `GimpleGen._get_fn_body`)."""
    _seeded = []
    _sft = gen.struct_field_types
    for _nm0 in _parser_node_class_names():
        _nm = _as_str(_nm0)
        if _nm not in _sft:
            _sft[_nm] = {}
            _seeded.append(_nm)
    _r = None
    try:
        _r = gen._infer_return_type(_fn.body, _fn)
    except Exception:
        _r = None
    finally:
        for _nm in _seeded:
            del _sft[_nm]
    return _r or None


def _sgfs_ret_ct(gen, _m, _tgt_fn):
    """Hoisted out of `_selfhost_gimplegen_frozen_sigs` — see
    `_sgfs_fn_delegate_target`'s docstring.

    The METHOD's own annotation is authoritative (the definition side
    honors it the same way). A delegate TARGET's annotation is only a
    proxy, and a lossy one: a bare `-> tuple` resolves to `int64_t`, which
    must not outvote the body inference the definition side measures from —
    that pairing is exactly what declared `GimpleGen__closure_value`'s
    result `int64_t` at every caller while the definition emitted
    `MojoList *` (a hard -Wint-conversion error under `gcc -fgimple`).
    So: a non-word annotation wins; a word annotation (or none) yields to
    a non-word body inference; otherwise the annotation/word stands."""
    if getattr(_m, 'return_type', None) is not None:
        return _sgfs_resolve_ann(gen, _m.return_type)
    _ann_c = None
    if _tgt_fn is not None and getattr(_tgt_fn, 'return_type', None) is not None:
        _ann_c = _sgfs_resolve_ann(gen, _tgt_fn.return_type)
        if _ann_c and not gimple_ctypes.TypeLattice.is_word(_ann_c):
            return _ann_c
    _body_c = _sgfs_inferred_ret(gen, _tgt_fn) if _tgt_fn is not None else None
    if _body_c is None or gimple_ctypes.TypeLattice.is_word(_body_c):
        _m_body = _sgfs_inferred_ret(gen, _m)
        if _m_body is not None and not gimple_ctypes.TypeLattice.is_word(_m_body):
            _body_c = _m_body
        elif _body_c is None:
            _body_c = _m_body
    if _body_c and not gimple_ctypes.TypeLattice.is_word(_body_c):
        return _body_c
    if _ann_c:
        return _ann_c
    return _body_c or 'int64_t'


def _selfhost_gimplegen_frozen_sigs(gen, gg_cls) -> dict:
    """`{GimpleGen_<m>: (ret_ctype, [param_ctypes], [(pname, default_ast)])}` —
    a deterministic signature for every `class GimpleGen` method, computed
    ONCE against the root gen and shared/locked into every temp_gen so
    forward-decl and definition agree by construction (`_infer_param_types`
    is not pure — it reads the growing per-instance `struct_field_types`).

    Return/param types: the method's own annotation if it has one; else, for
    a one-line forwarding delegate `return <alias>.<fn>(self, ...)`, the
    extracted helper `<fn>`'s annotation at the same position; else
    `int64_t`. `self` → `GimpleGen *`.

    The four helper closures this used to nest directly (`_fn_delegate_
    target`, `_inferred`, `_param_ct`, `_ret_ct`) are now module-level
    functions (`_sgfs_*`, above) taking `gen`/`_inf_cache`/`_idx` explicitly
    — a real --dump-full fire.py determinism diff caught one of them
    (`_inferred`'s lifted-closure env) being allocated on one run and
    replaced with a null pointer on another, for the identical call site."""
    if gg_cls is None:
        return {}
    _idx = _selfhost_extracted_fn_index()
    # Signal-based param inference for the extracted helpers and for a
    # method's own body. Run against the (nearly-empty struct_field_types)
    # root gen so the impure struct-field-shape-matching branch of
    # `_infer_param_types` never engages — only the pure list/dict/string/
    # iteration/`len()` signals — keeping the result identical in every
    # temp_gen.
    _inf_cache: dict = {}

    _out: dict = {}
    _gg_methods = _as_structdef_node(gg_cls).methods
    for _mi in range(len(_gg_methods)):
        _m = _as_funcdef_node(_gg_methods[_mi])
        if _as_str(_m.name) == '__init__':
            continue
        _tgt = _sgfs_fn_delegate_target(_m, _idx)
        _rc = _sgfs_ret_ct(gen, _m, _tgt)
        _pcs = []
        _has_star = False
        _mparams = _m.params
        for _i in range(len(_mparams)):
            _pn = _as_str(_mparams[_i][0])
            _pt = _mparams[_i][1]
            if _pn.startswith('*'):
                _has_star = True
                break
            if _i == 0 and _pn == 'self':
                _pcs.append('GimpleGen *')
            else:
                # delegate forwards self as its own arg 0, so target pos == _i
                _tgt_pn = _pn
                if _tgt is not None and _i < len(_as_funcdef_node(_tgt).params):
                    _tgt_pn = _as_str(_as_funcdef_node(_tgt).params[_i][0])
                _pcs.append(_sgfs_param_ct(gen, _inf_cache, _pt, _pn, _tgt, _tgt_pn, _i, _m))
        if _has_star:
            continue   # variadic — leave to the normal passes
        # Index arg_pairs[i][0]/[1] directly rather than tuple-unpacking a
        # for-clause target (`for pn, dv in (...).items()`) — the
        # established boxing bug.
        # An explicit loop over the KEYS: a comprehension over `.items()` pairs
        # boxes both slots of each pair on the self-hosted path, so the frozen
        # table's default entries were not `(name, node)` pairs at all and
        # `lower_struct_method_call`'s `_method_dflts[k][1]` read the integer 2.
        _dflts = param_default_pairs(getattr(_m, 'param_defaults', None) or {})
        _out[f'GimpleGen_{_m.name}'] = (_rc, _pcs, _dflts)
    return _out






def _fixed_param_ctypes(gen, params, node, self_struct=None) -> list:
    """C types of the parameters that precede the first *-param, for a
    function with *args. The varargs are packed into a single trailing
    MojoList* by the caller; **kwargs is not a positional parameter. Callers
    append the '...' sentinel (func_param_types) or 'MojoList *' (signatures).
    Including these fixed params is essential: e.g. __call__(self, interpreter,
    *args) must keep `interpreter`, or the forward decl and definition disagree
    on arity."""
    out = []
    for i, (pn, pt) in enumerate(params or []):
        if pn.startswith('*'):
            break
        if i == 0 and pn == 'self' and self_struct:
            out.append(f"{_as_str(self_struct)} *")  # see _signature_ctypes
        else:
            out.append(gen._param_ctype(pn, pt, node, self_struct=self_struct))
    return out


def _param_struct_name(gen, ptype) -> str | None:
    """If a parameter annotation names a known struct (a bare struct
    name, or a bracketed generic whose base is a registered struct,
    e.g. `ArcPointer[Self.T]` → 'ArcPointer'), return the bare struct
    name — used to recover the real semantic type of a param the ABI
    boxed to a generic scalar (`downgrade: ArcPointer[Self.T]` is
    declared `int64_t` in the C signature). Returns None for scalar
    annotations and struct names not registered in struct_field_types.

    ptype is a raw annotation (string or AST node)."""
    # `not ptype` as well as `is None`: an unannotated parameter's annotation reaches
    # the compiled compiler as the word 0, which is not the None object, and the
    # `.split(...)[0]` below then indexed an empty list.
    if ptype is None or not ptype:
        return None
    if not isinstance(ptype, str):
        ptype = gimple_ctypes._walk_type_expr(ptype)
    base = ptype.split('[', 1)[0].split('.')[0].strip()
    if base in gen.struct_field_types:
        return base
    return None



def overload_suffix_for(c_param_types) -> str:
    """A short stable suffix from a function's C parameter-type list. Shared by
    the codegen and reflect (reflect.func_overload_suffix) so both agree.

    Uses zlib.crc32 (available in the self-hosted runtime as mojo_zlib_crc32,
    already used by `_exc_type_id`), NOT hashlib.md5 — the compiled compiler
    has no md5, so `md5(...).hexdigest()` was stubbed to 0 and EVERY function
    mangled to the same `_0` suffix (`fib_0`, `add_0`) once mojoc ran its own
    codegen. The 6 hex digits are built with `chr()` (a per-digit 1-char
    string) rather than indexing a hex-alphabet string — compiled char*
    subscription yields the byte's integer value, not a 1-char string."""
    if not c_param_types:
        return ''
    # An explicit loop over `_as_str` views, not `any(<genexp>)`: the
    # elements are type strings read out of an untyped list, and the compiled
    # compiler answered the generator form False for a variadic `...`
    # signature, so it suffixed `_mojo_iota` (`*args`) where the reference
    # compiler left it bare -- a different symbol for the same definition.
    for _cpt in c_param_types:
        if '...' in _as_str(_cpt):
            return ''
    # Hand-rolled polynomial hash over the joined string's bytes — same
    # `while i < n` + `if isinstance(c, str): c = ord(c)` shape as
    # `_struct_type_id`. Neither hashlib.md5 NOR zlib.crc32 is available in
    # the self-hosted runtime (both stub to 0), so the previous md5 form
    # mangled every function to the same `_0` suffix once mojoc ran its
    # own codegen. 6 hex digits emitted via `chr()` (compiled char*
    # subscription yields the byte value, not a 1-char string, so a
    # hex-alphabet index would not work).
    # An importer's parameter list can carry `struct Name *` for a struct
    # private to the defining module (see `_effective_param_types_hash`: the
    # importer has no `Name` typedef, so the tag spells it), where the
    # definer's own list says `Name *`. Hash the definer's spelling so both
    # sides name one symbol. Plain slicing, no regex: this runs in the
    # self-hosted compiler.
    _norm = []
    for _cpt in c_param_types:
        _t = _as_str(_cpt)
        if _t[:7] == 'struct ':
            _t = _t[7:]
        _norm.append(_t)
    _s = ','.join(_norm)
    _h = 0
    _i = 0
    _sn = len(_s)
    while _i < _sn:
        _ch = _s[_i]
        _code = ord(_ch)
        _h = (_h * 31 + _code) & 0x7FFFFFFF
        _i = _i + 1
    _h = _h & 0xFFFFFF
    _out = ''
    _k = 0
    while _k < 6:
        _d = _h % 16
        _h = _h // 16
        if _d < 10:
            _out = chr(48 + _d) + _out
        else:
            _out = chr(87 + _d) + _out
        _k = _k + 1
    return '_' + _out


def dup_def_signature_key(fn) -> tuple:
    """Signature-identity key for deciding whether two same-named top-level
    FunctionDefs are genuine OVERLOADS of each other or a REDEFINITION
    (BUG-2026-021). Shared by gen_module's duplicate-def pre-pass and
    reflect.collect_exports_src so both sides classify a duplicated name
    identically — codegen decides which single definition survives, and the
    reflection table must advertise exactly that survivor, never zero entries
    (which stranded the entry point behind an empty `_gimple_main`) and never
    two competing ones.

    Key = per-parameter (star-prefix, annotation text, has-default) plus the
    comptime bracket-param list. Deliberately EXCLUDED, matching
    myinterpreter.py's last-def-wins binding semantics: the parameter NAME
    (a rename doesn't change the interpreter's binding, and call sites never
    saw two live choices), the return type (Mojo overloads can't be selected
    by return type alone, so differing returns still mean "same call shape,
    last def wins"), decorators, and body."""
    key = []
    for pname, ptype in (getattr(fn, 'params', None) or []):
        star = '**' if pname.startswith('**') else ('*' if pname.startswith('*') else '')
        has_dflt = bool((getattr(fn, 'param_has_default', None) or {}).get(pname.lstrip('*')))
        key.append((star, ptype, has_dflt))
    return (tuple(key), tuple(getattr(fn, 'comptime_params', None) or ()))


def _def_param_ctypes(gen, node) -> list:
    """The parameter ctypes a DEFINITION of `node` emits and hashes.

    Same spelling as `_effective_param_types`'s successful answer
    (`c_client_callable_ctype` over `_signature_ctypes`), so a definition and
    every call site that resolves to it hash the identical suffix. Computed
    from THIS NODE, never from the bare name: a module may define several
    overloads of one name, and each has its own symbol."""
    return [gimple_ctypes.c_client_callable_ctype(t)
            for t in gen._signature_ctypes(node.params, node)]


def _def_is_canonical(gen, node) -> bool:
    """Whether `node` is the FIRST definition of its name in this unit.

    The name-keyed registries (`_local_def_param_types`, the shared
    `_home_def_param_types` store, `func_param_types`) can hold one answer per
    bare name. For a single-definition name that answer is this node's. For an
    overload set the first declared overload is the canonical one: it is what
    a caller that cannot type-dispatch records at import time
    (`module_shared`'s and `_gen_stmt_FromImportStmt`'s snapshot loops both
    take the first NON-GENERIC declaration), so publishing anything else
    under the bare name would make the two halves of the cross-module symbol
    disagree."""
    over = getattr(gen, '_local_def_overloads', None) or {}
    lst = over.get(node.name)
    if not lst:
        return True
    return lst[0] is node


def _local_def_pts(gen, bare_name: str) -> list | None:
    """BUG-2026-019 helper: THIS compile unit's own ctypes for `bare_name`,
    resolved lazily from the module's own FunctionDef node (see gen_module's
    seeding comment for why lazily — struct-typed params need the struct
    registration passes to have run first). Memoized in
    `_local_def_param_types`; None when this unit doesn't define the name or
    its signature can't be resolved.

    Every successful resolution here is ALSO the DEFINITION-side truth for
    this (home module, name) pair — the same resolution gen_func uses for
    the emitted definition's own mangled symbol — so it is recorded into
    the WHOLE-PROGRAM-SHARED `_home_def_param_types` store. Importers'
    `_imported_def_pts` consults that store FIRST: an importer's own eager
    `_signature_ctypes` snapshot of the callee can legitimately disagree
    with the definer's (each gen's `_inferred_param_types` is per-instance,
    so call-site literal evidence an importer sees — e.g. every _global.py
    call passing a string literal as log_match's `group` — is invisible to
    the definer, which has no call sites of its own and freezes int64_t).
    Without this store the two halves of one mangled free-function symbol
    hashed different suffixes (`__common_log_match_c52cbf` call sites vs
    the `..._7a6366` definition — "implicit declaration of function" at
    g++). Only the defining unit ever writes here (only it has the node),
    and a miss falls through to the prior tiers unchanged."""
    # The EMITTED definition outranks this unit's registration-time snapshot.
    # Another section of the same whole-closure TU can have emitted the
    # definition already, with the refined list (`_commit_home_def_pts`), and
    # a call site compiled now must both NAME and COERCE against that exact
    # signature. The committing gen corrects its own memo in place; a
    # different gen sharing the whole-program store cannot, which is how the
    # closure emitted `_seed_out_res_factory_9a8914 (GimpleGen *, _Work *,
    # ..., MojoDict *, ..., char *, ModuleEntry *, ...)` called with seven
    # bare int64_t words.
    _st = getattr(gen, '_home_def_param_types', None)
    if _st:
        _ck = _pair_key(_func_qualifier(gen, bare_name), bare_name)
        if _ck in getattr(gen, '_home_def_pts_committed', ()):
            _be = _as_dict(
                _as_dict(getattr(gen, 'imported_symbols', None)).get(bare_name)) or {}
            _bon = _as_str(_be.get('original_name'))
            if not (_bon and _bon != bare_name):
                _cv = _st.get(_ck)
                if _cv:
                    return list(_cv)
    m = getattr(gen, '_local_def_param_types', None)
    if m is None:
        return None
    if bare_name in m:
        # Re-assert the DEFINITION-side truth on the memo hit too (see
        # _record_home_def_pts): the write is one dict assignment guarded by
        # an existing key, so it costs nothing here, while leaving it to the
        # first — memoizing — call loses the entry permanently for every
        # importer if that one call ran before the name's own qualifier was
        # resolvable, which is precisely the failure the store exists to
        # prevent.
        _record_home_def_pts(gen, bare_name, m[bare_name])
        return m[bare_name]
    node = getattr(gen, '_local_def_nodes', {}).get(bare_name)
    if node is None:
        return None
    try:
        pts = gen._signature_ctypes(node.params, node)
    except Exception:
        return None
    if not pts:
        return None
    m[bare_name] = pts
    _record_home_def_pts(gen, bare_name, pts)
    return pts


def _module_relative_alias_qualifier(gen) -> str:
    """The basename-derived qualifier a RELATIVE import of this unit's file
    computes — the second spelling one file's committed signature must be
    readable under.

    When this unit is compiled under a RELATIVE module name
    (`.parser._regexes`, produced by `from .parser._regexes import ...` in a
    module of the parent package), `_func_qualifier` spells its own emitted
    symbol prefix `parser__regexes`; a sibling in the SAME directory that
    imports it as `from ._regexes import ...` derives `_regexes` from its own
    import string (`module_shared._register_sym`'s `_qual`). Both name one
    file. Without a second key the sibling's `_imported_def_pts` misses the
    committed entry, the extern keeps the text scan's erased `int64_t`
    parameters while the symbol suffix came from the definer's refined list —
    measured as the c-analyzer's
    `parser__regexes__ind_0f1876: conflicting types ... have
    'char *(int64_t, int64_t, char *)'` against the definition's
    `char *(char *, int64_t, char *)`, plus `passing argument 1 ... makes
    integer from pointer`.

    `module_loader.module_name_for_path` answers the file's basename for
    either spelling, so `module_qualifier` of that is the shared identity.
    Only RELATIVE-named units need the alias: an absolute module name already
    matches what its importers derive. Returns '' when there is no alias."""
    name = _as_str(getattr(gen, 'module_name', '') or '')
    if not name.startswith('.') or not name.strip('.'):
        return ''
    path = _as_str(getattr(gen, '_current_filename', '') or '')
    if not path:
        return ''
    try:
        import module_loader as _ml_alias
        from mojo.middle.module_shared import module_qualifier
        return module_qualifier(_ml_alias.module_name_for_path(path))
    except Exception:
        return ''


def _record_home_def_pts(gen, bare_name: str, pts: list) -> None:
    """Publish `bare_name`'s DEFINITION-side parameter ctypes into the
    whole-program-shared `_home_def_param_types` store, under the qualifier
    the definition's own emitted symbol was built from — so every importer's
    `_imported_def_pts` hashes the SAME suffix that definition uses (this is
    the log_match failure `_local_def_pts`'s own docstring describes).

    That qualifier must be the one `_func_qualifier` returns: the exact
    computation gen_func and `_register_free_generator` use for the emitted
    `base`/symbol prefix. The version that used to be inlined here spelled it
    `module_name.replace('.', '_').replace('-', '_')`, which DOUBLE-COUNTED
    the leading depth dot of a relative-import module: `._common` became
    `__common`, while every importer resolved the same module as `_common`
    (`node.module.lstrip('.').replace(...)` at FromImportStmt time). The store
    entry was therefore written under a key NOTHING looks up, the importer's
    tier-0 read always missed, and it fell through to tier 2's all-int64_t
    snapshot — a DIFFERENT overload hash from the one the definition emitted.
    Real: `implicit declaration of function
    '_common_set_capture_groups_37bd8e'; did you mean
    '_common_set_capture_groups_6aabcf'?` (that 37bd8e suffix happened to
    coincide with an unrelated `_global._parse_next`), which refused
    c_parser/parser/__init__.py outright (that file compiles and links as of
    2026-12-01; this suffix disagreement was the first error of its chain).

    The spelling RULE is `module_qualifier` (one copy, see its docstring);
    this call is about picking the RIGHT module, not sanitizing a fifth way.

    FIRST-WINS is deliberate and is the GUESS half of the discipline pair —
    the AUTHORITATIVE half is `_commit_home_def_pts`, called from gen_func
    at the moment the definition is EMITTED, which plain-assigns the exact
    param types the emitted symbol/prototype consumed. Together they give
    the invariant importers need: once the definition has been emitted, the
    store holds the emitted signature, and no later write can disturb it —
    a later importer's re-compile of the same module (in a flattened
    do_imports TU the defining module is compiled once per importer, each
    with its own per-instance `_inferred_param_types`) only GUESSES, and its
    first-wins write is a no-op against the committed key.

    Neither half alone suffices — both were measured 2026-10-25, row
    COMPILE_FAIL_zipfile___init__ (class B):

    * First-wins alone froze the FIRST compile's answer and the emitting
      compile's publish was a no-op, so importers hashed a stale suffix.
      `import posixpath` + `posixpath.dirname(s.rstrip("/"))` in
      zipfile/_path/__init__.py: the first inlined compile froze the
      unannotated `p` to char * (suffix d719e0); the compile that emitted
      the definition refined it to MojoList * and emitted
      `int64_t posixpath_dirname_815e8f (MojoList * p)`; the call sites
      emitted `posixpath_dirname_d719e0 (...)` — "implicit declaration of
      function 'posixpath_dirname_d719e0'; did you mean
      'posixpath_dirname_815e8f'". The emit commit fixes this: it lands
      after the stale guess and overwrites it.

    * Blanket LAST-WINS (the 2026-10-25 first attempt) fixed the dirname
      half (there the emitting compile happened to be the LAST writer) but
      broke the mirror case: for `_bootstrap._verbose_message`, the FIRST
      compile of importlib/_bootstrap.py is the one that emits the
      definition (inferred param 1 = char *, prototype
      `void _bootstrap__verbose_message (char *, MojoList *, int64_t)`),
      and a LATER importer's non-emitting re-compile re-inferred param 1 as
      int64_t — last-wins let that guess clobber the emitted signature, and
      _bootstrap_external.py's call sites boxed their char * argument 1 to
      int64_t: 15 `passing argument 1 of '_bootstrap__verbose_message'
      makes pointer from integer without a cast`. The emit commit fixes
      this too: the committed key is immune to later guesses, and the emit
      is the last plain-assignment write to a key (one definition is
      emitted per (qualifier, name))."""
    store = getattr(gen, '_home_def_param_types', None)
    if store is None or not pts:
        return
    key = _pair_key(_func_qualifier(gen, bare_name), bare_name)
    if key not in store:
        store[key] = list(pts)
    # The same file under the basename spelling a sibling's relative import
    # derives — see `_module_relative_alias_qualifier`.
    _alias_q = _module_relative_alias_qualifier(gen)
    if _alias_q:
        _akey = _pair_key(_alias_q, bare_name)
        if _akey not in store:
            store[_akey] = list(pts)


def _commit_home_def_pts(gen, node) -> list:
    """Commit the EMITTING compilation's own signature into the shared
    `_home_def_param_types` store — the authoritative twin of
    `_record_home_def_pts` (a first-wins guess until this commit).

    Returns the node's own signature list (possibly empty) in EVERY branch
    — the caller (gen_func) uses it to pick THIS definition's suffix for an
    overload set, so the annotation is `list`, not `None`: a `-> None` here
    makes the self-hosted bootstrap type the call's result `void` and
    declare `_def_pts` void (`bootstrap-stage2-cc`: `variable or field
    '_def_pts' declared void` + `invalid use of void expression` in
    gen_func's symbol mirror).

    Called from gen_func BEFORE `safe = gen._func_csym(node.name)` builds
    the emitted definition's symbol, with the function node, and commits
    `gen._signature_ctypes(node.params, node)` — the SAME refined,
    emit-time param ctypes the emitted prototype's parameters were built
    from (the *args slot keeps the '...' packing sentinel, so the
    overload suffix stays variadic). After the commit:

    * every importer whose tier-2 `_imported_def_pts` hits this key hashes
      the suffix AND coerces its argument types against EXACTLY the
      signature the definition emitted — agreement by construction;
    * the tier-1 local snapshot is corrected IN PLACE to the same value
      first (the same discipline `func_return_types[bare_name]` follows —
      its return-type twin documents the in-place correction), so the
      definition's OWN suffix read through tier 1 inside `_func_csym`
      hashes the committed value, not the registration-time snapshot.

    The commit value must be the SIGNATURE, not the tier-1 snapshot
    `_effective_param_types` reads: the two disagree in the measured
    failure case (2026-10-25, row COMPILE_FAIL_zipfile___init__, class B).
    The adopting compile of importlib/_bootstrap.py refined param 1 of
    `_verbose_message` to char * for the emitted prototype
    (`void _bootstrap__verbose_message (char *, MojoList *, int64_t)`)
    while its registration-time tier-1 snapshot still said int64_t —
    committing the snapshot made every importer box its char * argument 1
    to int64_t (15+ `makes pointer from integer without a cast` in
    importlib/_bootstrap_external.py AND in _bootstrap.py's own in-module
    call). See `_record_home_def_pts`'s docstring for the companion
    failure (a later NON-EMITTING re-compile clobbering the emitted
    value) that rules out blanket last-wins."""
    sig = _def_param_ctypes(gen, node)
    if not sig:
        return sig
    store = getattr(gen, '_home_def_param_types', None)
    if store is None:
        return sig
    # An overload set has no single bare-name signature. Only the canonical
    # (first-declared) overload may own the name-keyed entries; the others are
    # emitted under symbols built from their own `sig` (returned to gen_func
    # either way), and a caller that cannot type-dispatch names the canonical
    # one because that is the signature its import snapshot records.
    if not _def_is_canonical(gen, node):
        return sig
    local = getattr(gen, '_local_def_param_types', None)
    if local is not None and node.name in local:
        local[node.name] = list(sig)
    key = _pair_key(_func_qualifier(gen, node.name), node.name)
    store[key] = list(sig)
    gen._home_def_pts_committed.add(key)
    # The basename spelling a sibling's relative import of this same file
    # derives (`from ._regexes import ...`); the commit is authoritative for
    # both keys, exactly like the primary one.
    _alias_q = _module_relative_alias_qualifier(gen)
    if _alias_q:
        _akey = _pair_key(_alias_q, node.name)
        store[_akey] = list(sig)
        gen._home_def_pts_committed.add(_akey)
    return sig


def _record_home_def_return_type(gen, stmt, bare_name: str, ctype: str) -> str:
    """Publish one free function's DEFINITION-side return ctype into the
    whole-program-shared `_home_def_return_types`, under the qualifier its own
    emitted symbol was built from — the return-type twin of
    `_record_home_def_pts`, for the same reason `func_return_types[bare_name]`
    cannot be trusted on its own (see that store's declaration).

    `stmt` is how "this unit actually DEFINES the name" is decided, and it has
    to be: every return-type inference pass walks `all_functions` — this
    module's own `stmts` PLUS the flat transitive closure — so most of the
    statements it visits belong to a sibling whose own unit publishes them.
    Publishing from here without that test would let a sibling's answer land
    under THIS unit's key for any bare name the two share, and since `stmts`
    comes FIRST in `all_functions` the sibling would be the last writer and
    would win. The test is statement IDENTITY against this unit's own top-level
    FunctionDefs rather than the name-based `_local_top_level_func_names`,
    because a name in that set can still be a sibling's definition being
    visited here — it is exactly the same two-modules-one-bare-name case.

    Plain assignment, NOT `_record_home_def_pts`'s first-wins `setdefault`: the
    value is REFINED by three successive passes in the same unit (Pass 1.3's
    first inference, then Pass 2.3e's and Pass 3b's re-inference once param
    and closure-value inference have run), so the last writer is the one that
    knows most. That is the discipline `func_return_types[bare_name]` itself
    follows, and it is why `_func_csym` re-mirrors on every call rather than
    freezing the first value it sees.

    Returns the EFFECTIVE ctype, which the definer must use for its own
    function: the early answer the type solver froze for this name when an
    importer needed it before this unit ran (`_early_return_decision`). A
    frozen answer wins over the measured one, and a disagreement is a ledger
    `conflict` line (doc/TYPE_SOLVER.md, S1; the acceptance count is 0).
    Without a freeze, or when nothing is recorded, the measured ctype comes back.
    """
    store = getattr(gen, '_home_def_return_types', None)
    if store is None or not ctype:
        return ctype
    if id(stmt) not in gen._local_top_level_func_stmt_ids:
        return ctype
    # Overload sets: see `_commit_home_def_pts`. The bare-name key can hold
    # only the canonical overload's answer; the others publish their own
    # return type under their own symbol at the definition (gen_func).
    if not _def_is_canonical(gen, stmt):
        return ctype
    # Never raises for a name this unit defines: `_func_qualifier`'s tier-1
    # check (`bare_name in _local_top_level_func_names`) answers from the
    # module being compiled itself, ahead of the `_AMBIGUOUS_FUNC_HOME`
    # refusal that tiers 2/3 can raise.
    qualifier = _func_qualifier(gen, bare_name)
    key = _pair_key(qualifier, bare_name)
    frozen = gen._tsolve_frozen.get(key)
    if frozen is not None:
        # An erased answer frozen at a back-edge is the boxed word the definer must
        # now return too (`_adopt_solver_refinement`'s erased arm), not a `weak` row.
        if (gimple_ctypes.TypeLattice.is_word(frozen)
                and _solver_erased_word(gen, bare_name, ctype)):
            _mark_erased_body(gen, getattr(stmt, 'body', None))
            _tsolve_log(gen, 'adopted:' + qualifier + '.' + bare_name,
                        'adopted ' + qualifier + '.' + bare_name
                        + ' solver=dyn measured=' + ctype)
            return frozen
        kind = _return_disagreement(frozen, ctype)
        if kind != 'same':
            _tsolve_log(gen, kind + ':' + qualifier + '.' + bare_name,
                        kind + ' ' + qualifier + '.' + bare_name
                        + ' early=' + frozen + ' measured=' + ctype)
        return frozen
    # S3 (doc/TYPE_SOLVER.md): where the backend measured the boxed word and
    # the solver knows a pointer or `_Bool` (a `refined` row), the definition and
    # every importer take the solver's type. Everything else keeps the measured one.
    ctype = _adopt_solver_refinement(gen, bare_name, qualifier + '.' + bare_name, ctype,
                                     body=getattr(stmt, 'body', None))
    store[key] = ctype
    return ctype


def _solver_erased_word(gen, solver_name: str, measured: str, path=None) -> bool:
    """S3 `erased` (doc/TYPE_SOLVER.md): the solver's answer for this unannotated
    free function in the module being compiled is `dyn` (the honest join of unlike
    kinds, which lowers to the boxed word), and the backend measured a pointer or a
    `_Bool` for it. Such a definition RETURNS THE TAGGED WORD: every return arm is
    boxed by its kind (the mixed-return machinery), and the solver is the side the
    backend's erasure disagreed with. The decision is a function of the solver's
    answer and the measured type only, so the definer, an importer's early freeze and
    the module-level call-site set all reach the same answer."""
    if not _is_boxable_ctype(measured):
        return False
    sol = gen._tsolve
    sol_on: bool = gen._tsolve_on
    if not sol_on or not (path or gen._current_filename):
        return False
    # `_ret_kind_or_empty` is `ret_sty`'s kind as a typed string ('' = no answer): the compiled
    # binary cannot test an STy for None.
    rk: str = sol._ret_kind_or_empty(os.path.abspath(path or gen._current_filename), solver_name)
    return rk == 'dyn'


def _mark_erased_body(gen, body) -> None:
    """Record that `body` returns the tagged word, so the return emitter boxes each arm
    (`emit_stmts._is_mixed_return`). The same set the mixed-return widening writes."""
    if body is not None:
        gen._mixed_return_bodies.add(gimple_exprtypes._nid(body))


def method_measured_ret(gen, node) -> str:
    """The backend's measured return ctype for an UNANNOTATED method definition.

    The one inference both `_gen_struct_method` (the definer) and the boxed-return
    pre-pass (`module_gen._gmp_collect_boxed_return_names`, which decides S3 erasure
    before any body is emitted) read, so the two cannot disagree about the measured
    type the erasure predicate is given. Locals the body's own statements declare are
    seeded for the inference, the way the definer always has.

    `node` is taken through `_as_funcdef_node` so `node.body` / `node.params` are
    direct `FunctionDef` field loads: on the untyped handle the compiled compiler
    resolves `.body` by bare name across every class of the closure, and it read a
    different class's slot (an empty list), so every unannotated method measured
    `void` (mojoc162: `int64_t Rectangle_area` emitted `void`)."""
    # A NEW name: `node` is declared `MojoFunction *` in the compiled compiler, so
    # rebinding it to the `FunctionDef` view kept the `MojoFunction` layout and
    # `node->body` read NULL (every unannotated method measured `void`).
    _mmr_fd: FunctionDef = _as_funcdef_node(node)
    _saved_lv = dict(gen.var_types)
    try:
        for _lvn, _lvt in gen._infer_local_var_types(_mmr_fd).items():
            if gimple_ctypes._seedable_local_ctype(_lvt):
                _var_setdefault(gen, _lvn, _lvt)
        # Seed an unannotated parameter from the cross-call refinement
        # (`_inferred_param_types`) exactly as the signature pre-pass
        # (`module_gen._gmp_infer_struct_method_return_types`) seeds it.
        # The definer's param loop adopts only char*/double refinements,
        # so a struct-pointer refinement (`BinaryTree._insert`'s `node`
        # -> `TreeNode *`) read as the int64_t word here and the join
        # with `return TreeNode(key)` erased the measured return to the
        # word -- while the pre-pass stored `TreeNode *`, and every
        # earlier-sibling call site typed its result `TreeNode *`
        # against an `int64_t` prototype (classes/13, gcc-red).
        _msn = _as_str(getattr(gen, '_current_struct_name', '') or '')
        if _msn:
            _mref = (getattr(gen, '_inferred_param_types', None)
                     or {}).get(f"{_msn}_{_as_str(_mmr_fd.name)}") or {}
            for _mpn, _mpt in (_mmr_fd.params or []):
                _mpns = _as_str(_mpn)
                if _ann_absent(_mpt) and _mpns in _mref:
                    _var_put(gen, _mpns, _as_str(_mref[_mpns]))
    except Exception:
        pass
    ret_type = gen._infer_return_type(_mmr_fd.body, _mmr_fd)
    gen.var_types = _saved_lv
    if gimple_ctypes.TypeLattice.is_void(ret_type):
        ret_type = 'void'
    return ret_type


#: The protocol dunders whose OPERATOR lowering tags the call's result (S3). A dunder is
#: reached by its operator, and an operator lowering that reads only the callee's MEASURED
#: type for the expression it produces hands its consumer a word that prints as an address
#: (`classes/25_getitem_method.py`'s `Pair.__getitem__`, before this was listed). `__getitem__`
#: is the one whose lowering is audited: `emit_methods._lower_struct_subscript_dunder` takes
#: the erased word as its ctype and tags it. Every other dunder (`__len__`, `__str__`, the
#: operators) keeps its measured pointer until its own consumer is audited the same way.
_ERASABLE_DUNDERS = frozenset({'__getitem__'})


def method_erasable(name) -> bool:
    """Can a method of this name return the erased tagged word (S3, doc/TYPE_SOLVER.md)?

    A named method is erasable: `_lower_method_call` tags its result at the call site. A
    protocol dunder is erasable only when its operator lowering tags the result as well
    (`_ERASABLE_DUNDERS`)."""
    n = _as_str(name)
    if n.startswith('__') and n.endswith('__'):
        return n in _ERASABLE_DUNDERS
    return True


def method_definer_ret(gen, struct_name: str, node, path=None) -> tuple[str | None, str | None]:
    """The S3 return decision for a METHOD `Cls.m`, as its DEFINER makes it: `(ctype, reason)`
    with `reason` as in `_solver_adoption` (`'dyn'` = erased, the solver's ctype = refined,
    None = the measured type stands).

    The pre-pass asks this once per unannotated, non-overloaded method, before any call
    site is emitted, and `_gen_struct_method` repeats the same decision through
    `_adopt_solver_refinement`. `path` is the DEFINER's file when the method belongs to an
    imported module (an importer asks on the definer's behalf). The solver's row is checked
    first: the backend's inference of a body is not free (and is side-effecting), so it
    runs only for a method the solver knows."""
    sol = gen._tsolve
    sol_on: bool = gen._tsolve_on
    where = path or gen._current_filename
    # Typed `FunctionDef` view: `node` is an untyped handle here (a method taken from an
    # untyped `_st.methods` element), and compiled `node.name` / `node.body` resolve by bare
    # name across every class of the closure (see `method_measured_ret`). The key then named
    # the wrong thing, `sol.knows` missed, and no method was ever erased/refined.
    _mdr_fd: FunctionDef = _as_funcdef_node(node)
    _mdr_name: str = _as_str(_mdr_fd.name)
    key = f"{_as_str(struct_name)}.{_mdr_name}"
    if not sol_on or not where or not sol.knows(os.path.abspath(where), key):
        return None, None
    body = _mdr_fd.body if method_erasable(_mdr_name) else None
    _mdr_res = _solver_adoption(gen, key, method_measured_ret(gen, _mdr_fd), body=body, path=path)
    return _mdr_res


def _publish_method_return(gen, struct_name: str, method: str, ctype: str) -> None:
    """Publish the S3-decided return `ctype` of a method `Cls.m` into the return-type tables a
    call site reads, under its bare key and its qualified C symbol: the same type the
    definer's `_gen_struct_method` gives it. A caller emitted before that definition, or in
    another module, would otherwise read the measured type and disagree with the definition."""
    _bare = f"{_as_str(struct_name)}_{_as_str(method)}"
    gen.func_return_types[_bare] = ctype
    _q = gen._struct_method_qualifier(_as_str(struct_name))
    if _q:
        gen.func_return_types[_struct_method_csym_static(_q, _as_str(struct_name),
                                                         _as_str(method), '')] = ctype


def _adopt_solver_refinement(gen, solver_name: str, label: str, measured: str,
                             body=None) -> str:
    """The solver's return ctype for an unannotated definer when it refines the
    measured boxed word (`_return_disagreement` == 'refined'), else `measured`.

    The S3 `erased` arm (`_solver_erased_word`) applies only where `body` is given,
    i.e. a FREE function: its call sites are keyed by bare name (`_ret_may_hold_mixed`),
    which is what lets them unbox the word. A method keeps its measured pointer.

    `solver_name` is the solver's key for the definition: `f` for a free function,
    `Cls.m` for a method (the closure keys methods that way, `summary.func_key`).
    `label` is the spelling the ledger's `adopted` line uses. One line per function.
    The decision is `_solver_adoption`'s; this is only the definer's ledger line."""
    ctype, reason = _solver_adoption(gen, solver_name, measured, body=body)
    if reason is None:
        return measured
    if reason == 'dyn':
        _mark_erased_body(gen, body)
    _tsolve_log(gen, 'adopted:' + label,
                'adopted ' + label + ' solver=' + reason + ' measured=' + measured)
    return ctype


def _solver_adoption(gen, solver_name: str, measured: str, body=None,
                     path=None) -> tuple[str, str | None]:
    """The one S3 return decision for an unannotated definition: `(ctype, reason)`.

    `reason` is `'dyn'` for the `erased` arm (the tagged word; only with `body`, see
    `_adopt_solver_refinement`), the solver's ctype for the `refined` arm, or None when
    the measured type stands. `path` is the DEFINER's file (an importer decides on the
    definer's behalf, `method_definer_ret`); it defaults to the file being compiled.

    Both sides of a cross-module call read this, so the definer's emitted return type
    and the importer's view of it cannot disagree. A refined answer the importer did not
    also adopt is exactly how a call site typed `int64_t` met a definer that returned
    `char *` (`test_enum_desugar.py`'s imported-module case)."""
    sol = gen._tsolve
    sol_on: bool = gen._tsolve_on
    where = path or gen._current_filename
    if not sol_on or not where:
        return measured, None
    apath = os.path.abspath(where)
    if not sol.knows(apath, solver_name) or sol.is_annotated(apath, solver_name):
        return measured, None
    if body is not None and _solver_erased_word(gen, solver_name, measured, path=path):
        return 'int64_t', 'dyn'
    solver = sol.ret_ctype(gen, apath, solver_name)
    if not solver or _return_disagreement(solver, measured) != 'refined':
        return measured, None
    return solver, solver


def record_inferred_return_type(gen, stmt, name: str, inferred: str):
    """Publish an INFERRED return ctype for a free function — unless it is a
    GENERATOR, whose name does not denote its body's return type.

    Calling a generator produces a HANDLE; its body has no `return` at all, so
    every inference pass answers `void` for it. Recording that as the NAME's
    type makes a read of the name as a VALUE a void value — measured on the
    c-analyzer chain, `return (_iter_decls_tsv, _write_decls_tsv)` joined the
    tuple literal's element type to `void` and `read_all, _ =
    _get_format_handlers(...)` declared `void read_all;`, then "invalid use of
    void expression" at its call; `printer.info(...)` (a skipped variadic
    method) has the same shape one level out.

    ONE definition because TWO passes infer and publish this answer
    (`_gmp_infer_return_types` and `_gmp_infer_return_types_late`; the 2.3e
    pass was the same measurement and is deleted); the first was fixed alone
    and the other kept overwriting the entry.

    Returns the ctype to store under `func_return_types[name]`, or None when
    the name is a generator and nothing should be stored (the generator pass
    owns `<base>_start/_resume/_value/_destroy`; a plain read keeps the word
    default). `inferred` itself is returned unchanged for every other name.
    """
    if getattr(stmt, 'is_generator', False):
        return None
    return _record_home_def_return_type(gen, stmt, name, inferred)


def _home_def_return_type(gen, qualifier: str, bare_name: str):
    """The return ctype the DEFINING unit published for `bare_name` under
    `qualifier`, or None when this name has no per-definition entry (a name no
    unit in the closure defines, or a definition that is not being inlined into
    this unit at all — a dylib in link mode, whose return type comes from
    `imported_symbols` instead).

    `qualifier` is passed in rather than resolved here, and that is deliberate:
    the caller is `_func_csym`, which has ALREADY called `_func_qualifier` to
    build the symbol this entry is about to be mirrored under. Asking again
    would be a second walk of the same tiers whose only added effect could be
    the `_AMBIGUOUS_FUNC_HOME` RuntimeError, on a path that already raises it
    microseconds later. Reusing the one answer is also what makes the two
    halves agree by construction rather than by two independent computations
    happening to match.

    The empty qualifier is a real key, not a wildcard: it is what a unit with
    no module identity of its own publishes under, and only such a unit can
    write it, so a reference that resolves to the empty qualifier is asking
    about exactly that definition.
    """
    store = getattr(gen, '_home_def_return_types', None)
    if store is None:
        return None
    # An imported symbol's key is the MANGLED symbol (`<qualifier>_<name>_<hash>`).
    # The store and the solver are keyed by the definer's bare name, which the
    # symbol carries; `_definer_name` recovers it, and only a name the closure
    # defines counts.
    name = _definer_name(gen, qualifier, bare_name)
    if name is not None:
        bare_name = name
    key = _pair_key(qualifier, bare_name)
    _hrt: dict = _as_dict(store)
    if key not in _hrt:
        return _early_return_decision(gen, qualifier, bare_name)
    return _hrt[key]


def _effective_def_name(gen, module: str, declared_name, symbol) -> str:
    """The DEFINING function's bare name for an import record.

    `declared_name` (`sym_info['original_name']`) is the definition's name when
    the registration recorded one. It can legitimately be None: an entry made
    from a CALL SITE carries only the mangled `symbol`, and the store keys are
    `(module_qualifier(module), <bare name>)` — so looking a mangled symbol up
    directly misses and the extern fell through to the importer's snapshot
    (measured: `c_analyzer___main___cmd_check_f944d5` asked as-is returned
    `MojoList *` for a parameter the definition types `int64_t`, a hard gcc
    `conflicting types`). Recover the name part of the mangled symbol
    (`<module_qualifier>_<name>_<6 hex>`), which is the spelling the store uses.
    """
    _n = _as_str(declared_name)
    if _n and not gimple_ctypes.TypeLattice.is_none_type(_n) and _n != 'unknown':
        return _n
    _sym = _as_str(symbol)
    from mojo.middle.module_shared import module_qualifier
    _q = module_qualifier(_as_str(module))
    _pre = _q + '_'
    if _q and _sym.startswith(_pre) and len(_sym) > len(_pre) + 7 and _sym[-7] == '_':
        _tail = _sym[-6:]
        _hexok = True
        for _ch in _tail:
            if _ch not in '0123456789abcdef':
                _hexok = False
                break
        if _hexok:
            return _sym[len(_pre):len(_sym) - 7]
    return _n


def _home_def_return_type_by_module(gen, module: str, bare_name: str):
    """`_home_def_return_type` addressed by the symbol's actual HOME MODULE.

    An import record carries both halves of the definition's identity
    (`module`, `original_name`), and the store the DEFINING unit wrote is
    keyed `(module_qualifier(module), name)`. The name-based
    `_func_qualifier` tiers it otherwise goes through are first-claim shared
    registries, so two same-named definitions in one closure make them answer
    for the wrong module — the measured
    `c_parser.preprocessor.get_preprocessor` (returns a closure,
    `MojoBoundMethod *`) vs `cpython._parser.get_preprocessor` (`int64_t`),
    where the extern took the latter and gcc refused the unit with
    `conflicting types`.

    None when that module's definition was not compiled into this closure
    (a dylib link, or a re-export whose module does not define the name), so
    every caller keeps its existing fallback unchanged.
    """
    _store = getattr(gen, '_home_def_return_types', None)
    _mod = _as_str(module)
    _name = _as_str(bare_name)
    if _store is None or not _mod or not _name or _mod == 'unknown':
        return None
    from mojo.middle.module_shared import module_qualifier
    _hrt: dict = _as_dict(_store)
    _hkey: str = _pair_key(module_qualifier(_mod),
                           _effective_def_name(gen, _mod, _name, _name))
    if _hkey not in _hrt:
        return None
    return _hrt[_hkey]


def _definer_name(gen, qualifier: str, sym: str):
    """The bare name of the definition a mangled symbol `sym` names, or None.

    A mangled symbol is `<qualifier>_<name>_<6 hex digits>`, and the solver's
    table tells us which `name` is a real definition in the qualifier's module,
    so a symbol that is not a mangled name of a closure definition gives None."""
    sol = gen._tsolve
    sol_on: bool = gen._tsolve_on
    if not sol_on:
        return None
    path = gen._qualifier_paths.get(qualifier)
    if not path:
        return None
    pre = qualifier + '_'
    if not sym.startswith(pre) or len(sym) < len(pre) + 8:
        return None
    if sym[len(sym) - 7] != '_':
        return None
    for ch in sym[len(sym) - 6:]:
        if ch not in '0123456789abcdef':
            return None
    cand = sym[len(pre):len(sym) - 7]
    if sol.knows(path, cand):
        return cand
    return None


def _early_return_decision(gen, qualifier: str, bare_name: str):
    """The solver's return ctype for a definition whose module has started but has
    not finished its return-type analysis (an import-cycle back-edge): stored and
    frozen, so the importer and the definer agree. None otherwise.

    A module reading its OWN functions before its own return passes run is not a
    back-edge (its passes are about to answer), so it is not decided here.
    Deciding it would freeze every program's functions, not just cyclic ones."""
    sol = gen._tsolve
    sol_on: bool = gen._tsolve_on
    if not sol_on:
        return None
    path = gen._qualifier_paths.get(qualifier)
    if not path or path in gen._analyzed_paths:
        return None
    if gen._current_filename and path == os.path.abspath(gen._current_filename):
        return None
    # Only a NAME the closure defines is a decision. An imported-symbol key (a
    # mangled `a_make_<hash>`) is not a definition, so there is nothing to decide.
    if not sol.knows(path, bare_name):
        return None
    key = _pair_key(qualifier, bare_name)
    if sol.is_annotated(path, bare_name):
        # An annotated return is a fact: the definer's own routine answers it (4.4).
        definition = sol.definition(path, bare_name)
        # If the annotated return type is a class defined in the definer's module,
        # materialize it in this gen so _resolve_type can find it (R1 fix).
        if definition is not None:
            _materialize_annotated_return_struct(gen, qualifier, definition)
        ctype = annotated_return_ctype(gen, definition) if definition is not None else None
        suffix = ' annotated'
    else:
        ctype = sol.ret_ctype(gen, path, bare_name)
        suffix = ''
    if ctype is None:
        _tsolve_log(gen, 'undecided:' + qualifier + '.' + bare_name,
                    'undecided ' + qualifier + '.' + bare_name
                    + ' reason=' + sol.why_none(path, bare_name))
        return None
    gen._home_def_return_types[key] = ctype
    gen._tsolve_frozen[key] = ctype
    _tsolve_log(gen, 'early:' + qualifier + '.' + bare_name,
                'early ' + qualifier + '.' + bare_name + ' ' + ctype + suffix)
    return ctype


def _materialize_annotated_return_struct(gen, qualifier: str, definition) -> None:
    """If the annotated return type is a class (IdentExpr, MemberExpr, or string), materialize
    it in this gen so _resolve_type can resolve it to a struct pointer.
    This fixes weak early decisions where the solver gives int64_t but the backend
    knows the precise struct pointer type (the GIR type solver precision fix, R1)."""
    ret_ann = getattr(definition, 'return_type', None)
    if ret_ann is None:
        return
    # Extract the class name from the annotation.
    # Handles: IdentExpr('ModuleEntry'), MemberExpr(IdentExpr('imports'), 'ModuleEntry'), or string 'ModuleEntry'
    class_name = None
    ann_qualifier = qualifier  # default to function's defining module
    if isinstance(ret_ann, IdentExpr):
        class_name = ret_ann.name
    elif isinstance(ret_ann, MemberExpr):
        # Dotted annotation: qualifier.ClassName
        if isinstance(ret_ann.obj, IdentExpr):
            ann_qualifier = ret_ann.obj.name
            class_name = ret_ann.member
    elif isinstance(ret_ann, str):
        # Plain string annotation like 'ModuleEntry'
        class_name = ret_ann
    if class_name is not None:
        # Materialize the struct from the module where the class is defined (ann_qualifier)
        gen._materialize_imported_struct(ann_qualifier, class_name, class_name)


def _return_disagreement(frozen: str, measured: str) -> str:
    """How a frozen early return ctype and the definer's measured one differ
    (the GIR type solver precision fix, 4.5):
      same     -- identical;
      refined  -- the frozen answer is a pointer or `_Bool` and the measured one the boxed
                  word `int64_t`: the solver knew more than the backend (allowed, listed);
      weak     -- the frozen answer is the boxed word and the measured one a pointer or
                  `_Bool`: the solver lost a type the backend knew (must be 0);
      conflict -- anything else (two pointer types, a word or pointer against `double`,
                  `void` against a value): a miscompile risk (must be 0).
    A boxed word and a pointer are representation-compatible (`mojo_box_word` converts)."""
    if frozen == measured:
        return 'same'
    if gimple_ctypes.TypeLattice.is_word(frozen) and _is_boxable_ctype(measured):
        return 'weak'
    if gimple_ctypes.TypeLattice.is_word(measured) and _is_boxable_ctype(frozen):
        return 'refined'
    return 'conflict'


def _is_boxable_ctype(ctype: str) -> bool:
    """`_Bool` or a pointer: a value the runtime boxes into the boxed word."""
    return gimple_ctypes.TypeLattice.is_bool(ctype) or gimple_ctypes.TypeLattice.ends_in_star(ctype)


def _tsolve_log(gen, dedupe_key: str, line: str) -> None:
    """Append one ledger line per key: a decision is made once, a read of it is not
    a new decision (the GIR type solver precision fix, 4.5)."""
    if dedupe_key in gen._tsolve_logged:
        return
    gen._tsolve_logged[dedupe_key] = True
    gen._tsolve_ledger.append(line)


def _shadow_check(gen, bare_name: str, measured: str) -> None:
    """Ledger only (no C change): for an unannotated definer the solver answers and that
    was not frozen, record when the solver's lowered return differs from the backend's
    measured one. This is the S2 shadow report, measured over the whole closure by the
    same acceptance run (the GIR type solver precision fix, 4.5)."""
    sol = gen._tsolve
    sol_on: bool = gen._tsolve_on
    if not sol_on or not measured or not gen._current_filename:
        return
    path = os.path.abspath(gen._current_filename)
    if not sol.knows(path, bare_name):
        return
    qualifier = _func_qualifier(gen, bare_name)
    if _pair_key(qualifier, bare_name) in gen._tsolve_frozen:
        return
    solver = sol.ret_ctype(gen, path, bare_name)
    if solver is None or solver == measured:
        return
    _tsolve_log(gen, 'shadow:' + qualifier + '.' + bare_name,
                'shadow ' + qualifier + '.' + bare_name + ' solver=' + solver
                + ' measured=' + measured)


def _idp_entry(gen, bare_name: str) -> dict:
    """`gen.imported_symbols[bare_name]` as a dict, `{}` when absent.

    `in` + an indexed read rather than `.get(bare_name)`: a `.get()` miss is a
    truthy BOX in the self-hosted compiler, which `_as_dict(...) or {}` then
    kept and `.get('original_name')` dereferenced as a dict (SIGSEGV in
    `_imported_def_pts` under `gmp_emit_imported_symbol_stubs`, mojoc84)."""
    syms: dict = _as_dict(getattr(gen, 'imported_symbols', None) or {})
    entry: dict = {}
    if bare_name in syms:
        entry = _as_dict(syms[bare_name])
    return entry


def _idp_str(entry: dict, key: str) -> str:
    """`entry[key]` as a `str`, '' when the key is absent (see `_idp_entry`)."""
    if key in entry:
        return _as_str(entry[key])
    return ''


def _imported_def_pts(gen, bare_name: str) -> list | None:
    """BUG-2026-024 helper: the parameter ctypes recorded for `bare_name` by
    its HOME module at FromImportStmt registration time
    (_imported_home_param_types, keyed (sanitized_home_qualifier, name)),
    or None when nothing was recorded.

    This is the suffix-half twin of _func_qualifier: that function decides
    WHICH module's `bare_name` a reference means (walking the same tiers in
    the same order — lexical scope stack innermost-first, then this unit's
    own flat import registrations, then the shared first-claim fallback);
    THIS function then supplies THAT module's signature for the mangled
    symbol's overload hash. Reading the shared func_param_types[bare] slot
    instead is exactly what drifted: sibling modules' inline compiles keep
    re-registering their own same-named defs into that one bare-name key,
    so an importer whose two homonyms come from different modules hashed
    whichever module compiled last (mod.computer.computer_case.get_energy
    vs mod.computer.network.get_energy -> call sites emitted
    computer_case_get_energy_77b31a against definition ..._0ed997).

    Both tiers below are read for every caller. The import-extern block used
    to pass `definer_only=True` so an extern could only be re-typed from a
    definition really in the translation unit, but that left it with
    `module_loader`'s text-scan arity whenever the definition belonged to
    ANOTHER unit (the ordinary single-module compile): the scan drops
    unannotated parameters, so the extern declared fewer arguments than the
    call sites — whose mangled suffix comes from `_effective_param_types` —
    passed. It now reads the same list the name was hashed from, which is
    what both tiers exist to supply.

    Never raises: an _AMBIGUOUS_FUNC_HOME entry resolves to None here so
    the caller falls through to the shared-slot tier; the authoritative
    refusal for genuinely ambiguous references stays in _func_qualifier,
    which every _func_csym call runs anyway.

    Tier 0, ahead of this instance's own eager snapshot: the SHARED
    `_home_def_param_types` store the DEFINING unit populated when its own
    `_local_def_pts` resolved (only a unit that actually defines the name
    can write there). The definer's committed signature is authoritative —
    exactly one definition symbol gets emitted — while an importer's own
    `_signature_ctypes` snapshot of the same FunctionDef can legitimately
    disagree: each gen's `_inferred_param_types` is per-instance, so an
    importer's call-site literal evidence (`log_match('literal', ...)`
    freezing `group` to char * in _global.py) is invisible to the definer,
    which has no call sites and freezes int64_t. Preferring the definer's
    truth keeps both halves of one mangled symbol on one suffix regardless
    of which module's inference saw what."""
    _def_store: dict = _as_dict(
        getattr(gen, '_home_def_param_types', None) or {})
    store: dict = _as_dict(
        getattr(gen, '_imported_home_param_types', None) or {})
    if not store and not _def_store:
        return None

    def _sanitize(_qref: str) -> str:
        # `module_qualifier`, not a fourth spelling of the rule: this half
        # receives an ALREADY-sanitized FromImportStmt home (`_common`), so
        # its own lstrip is a no-op here — but keeping it means the read
        # side stays correct even for a home recorded with a leading dot,
        # which is the same class of drift that kept `_local_def_pts`'s
        # write side from ever matching this one (see
        # _record_home_def_pts).
        from mojo.middle.module_shared import module_qualifier
        return module_qualifier(_qref)

    # Tier order deliberately mirrors _func_qualifier (scope stack, then
    # _own_imported_func_home, then shared _imported_func_home) so both
    # halves of one mangled symbol resolve the same binding.
    candidate_quals: list[str] = []
    # Typed views (`_as_list` / `_as_dict`), not the bare `getattr` word: the
    # self-hosted path indexes an untyped word through `mojo_word_subscript`,
    # which refuses a container it has not registered (TypeError: object is
    # not subscriptable, module_loader.py under stage2).
    scopes = _as_list(getattr(gen, '_import_scope_stack', None) or [])
    if scopes:
        # reverse-index walk (innermost scope wins), NOT `reversed(scopes)`
        # — no self-hosted `reversed(<list>)` lowering (mojo_unsupported_iter,
        # zero iterations).
        for _si in range(len(scopes) - 1, -1, -1):
            frame = _as_dict(scopes[_si])
            if bare_name in frame:
                candidate_quals.append(frame[bare_name])
                break
    if not candidate_quals:
        own_home: dict = _as_dict(
            getattr(gen, '_own_imported_func_home', None) or {})
        if own_home and bare_name in own_home:
            _own_q: str = _as_str(own_home[bare_name])
            if _own_q != gimple_codegen._AMBIGUOUS_FUNC_HOME:
                candidate_quals.append(_own_q)
    if not candidate_quals:
        shared_home: dict = _as_dict(
            getattr(gen, '_imported_func_home', None) or {})
        if shared_home and bare_name in shared_home:
            candidate_quals.append(_as_str(shared_home[bare_name]))
    if not candidate_quals:
        # Last-resort candidate: the symbol's OWN import entry, the exact
        # mirror of _func_qualifier's tier 4 (same guards: a 'signature' is
        # present, `return_type` is not `unknown`, the module is real). A
        # FUNCTION-BODY import binds its home only in the enclosing function's
        # scope frame (record_flat=False, _gen_stmt_FromImportStmt's body
        # pass), and gen_module's import-extern preamble runs after that frame
        # is popped, so every tier above misses in the preamble while
        # _func_qualifier STILL answers the name half from the entry — the
        # param half then hashes the empty list and the extern goes out
        # UNSUFFIXED next to the call site's suffixed symbol:
        #   module_loader.py: implicit declaration of function
        #   'mojo_middle_types_param_annotation_ctype_9f63a2' ...
        #   conflicting types ... have 'char *(int64_t)'
        # (bootstrap-stage2-cc). The one-half answer the entry carries is also
        # what the call site hashed while the frame was live, so reading it
        # here keeps name and params on one binding. The store keys below are
        # (sanitized home module, name), so a same-bare-name entry from a
        # different module (a reflected struct or global) cannot hit.
        _imp_entry = _idp_entry(gen, bare_name)
        if (_imp_entry and _idp_str(_imp_entry, 'signature')
                and _idp_str(_imp_entry, 'return_type') != 'unknown'):
            _entry_mod = _idp_str(_imp_entry, 'module')
            if _entry_mod and _entry_mod != 'unknown':
                # The root entry module is compiled under the empty qualifier
                # even though its public name (e.g. `fire`) is non-empty. Map
                # it to '' so the definer's committed signature (keyed by the
                # empty qualifier) is found.
                if _entry_mod == getattr(gen, '_entry_module_name', ''):
                    candidate_quals.append('')
                else:
                    candidate_quals.append(_entry_mod)
    for _cq in candidate_quals:
        _sq: str = _sanitize(_cq)
        _be = _idp_entry(gen, bare_name)
        _bon = _idp_str(_be, 'original_name')
        _bmod = _idp_str(_be, 'module')
        if (_bon and _bon != bare_name and _bmod
                and _sanitize(_bmod) == _sq):
            _ak = _pair_key(_sq, _bon)
            if _def_store and _ak in _def_store:
                _apts = _def_store[_ak]
                if _apts is not None:
                    return _apts
            if store and _ak in store:
                _apts = store[_ak]
                if _apts is not None:
                    return _apts
            _apts = _imported_alias_def_pts(gen, bare_name)
            if _apts is not None:
                return _apts
        _pk = _pair_key(_sq, bare_name)
        if _def_store and _pk in _def_store:
            pts = _def_store[_pk]
            if pts is not None:
                return pts
        # A SEPARATELY compiled definer committed its signature into ITS OWN
        # instance's store, which this gen never sees; its compile published
        # it to the process-wide registry keyed by the definer's source file
        # (`_published_def_pts`, same helper `_definer_committed_pts` uses
        # for the module-member spelling). It outranks the registration-time
        # snapshot below for the same reason the in-instance store does: it
        # is the signature the emitted definition symbol was hashed from,
        # while the snapshot is this importer's own view of the same
        # FunctionDef (`_home_signature_ctypes`), which for an unannotated
        # parameter can freeze a different type and hash a different suffix
        # (the per-file `undefined symbol _helper_f_9f63a2` against the
        # definition's `helper_f_815e8f`). `_cq` is the UNsanitized ref
        # `_parsed_import` opens — the sanitizer is a display rule for the
        # store keys, not part of file resolution.
        pts = _published_def_pts(gen, _cq, bare_name)
        if pts is not None:
            return pts
        if store and _pk in store:
            pts = store[_pk]
            if pts is not None:
                return pts
    return None


def _opaque_struct_tags(gen, pts):
    """PTS with each `struct N *` (the tag spelling of a struct private to an
    imported function's home module, see `_effective_param_types_hash`)
    replaced by what THIS unit can name: `N *` when the unit really knows the
    struct, else the opaque `int64_t` word every unknown struct is boxed as.
    Anything else is returned unchanged, and None stays None.

    The bare spelling `N *` of an imported GENERIC template the unit does
    NOT otherwise know takes the same erasure: this unit's typedefs for
    such an `N` are its mangled instantiations (`_Opts_1_T_1_1`), never
    the bare template name, so spelling `N *` in an extern or a call
    temp is an unknown-type error (measured: the lazy-undefined-refs p7
    synthetic, `extern int64_t p7s_def__impl_9f8d69 (_Opts * o)` against
    a TU spelling only `_Opts_1_T_1_1` — gcc `unknown type name
    '_Opts'`; `_Opts` absent from `struct_field_types` there). A generic
    name the unit DOES know (`Span`, present in `struct_field_types`)
    keeps its bare spelling on every path — the stdlib extern block
    declares it from the export signature text, and erasing only here
    made the two declarations of one symbol disagree (`conflicting
    types ... have 'int64_t(Span *)'`, measured on
    `std/collections/string/string_span.mojo`). The hash list
    (`_effective_param_types_hash`) is untouched, so the overload suffix
    still agrees with the definer."""
    if not pts:
        return pts
    _known = getattr(gen, 'struct_field_types', None)
    _imp_gen = getattr(gen, '_imported_generic_structs', None) or {}
    _out = []
    for _p in pts:
        _s = _as_str(_p)
        if _s[:7] == 'struct ' and _s[-2:] == ' *':
            _base = _s[7:-2].strip()
            if _known and _base in _known:
                _out.append(_base + ' *')
            else:
                _out.append('int64_t')
        elif (_s[-2:] == ' *' and _s[:-2].strip() in _imp_gen
              and not (_known and _s[:-2].strip() in _known)):
            _out.append('int64_t')
        else:
            _out.append(_p)
    return _out


_PTS_MEMO_NONE = '\x01none'


def _pts_memo_put(memo: dict, key: str, have: bool, pts: list) -> None:
    """Store an answer in a per-gen memo dict: `pts` when `have`, else the
    "no answer" marker.

    "No answer" is a flag, not `pts is None`: the self-hosted backend has two
    spellings of None (word 0 and the shared box), so `is None` on an untyped
    local that was initialised `= None` is not reliable there (mojoc86 iterated
    the word 0 in `list(pts)`)."""
    if have:
        memo[key] = pts  # same object, NOT a copy: callers pad it in place and the memo must see that
    else:
        memo[key] = [_PTS_MEMO_NONE]


def _pts_memo_get(memo: dict, key: str) -> list | None:
    """The inverse of `_pts_memo_put` (the caller checked `key in memo`)."""
    hit: list = _as_list(memo[key])
    if len(hit) == 1 and _as_str(hit[0]) == _PTS_MEMO_NONE:
        return None
    return hit


def _imported_src_def_pts(gen, bare_name: str) -> list | None:
    """Parameter ctypes from the DEFINING module's own source, for an imported
    name whose textual import signature was unusable.

    `module_loader`'s text scan produces ONE signature per name; a module that
    declares the name more than once gets the unhelpful `(...)` variadic form
    (`imported_symbols['_free']['signature'] == 'int64_t _free (...)'`). That
    left `func_param_types[bare]` with the '...' packing sentinel, so
    `overload_suffix_for` returned '' and every caller named the bare,
    null-argument symbol while the definition emitted `..._9f63a2` — the
    `(void)` extern class of the stdlib-dylib lazy-undefined-refs bug fixed
    on 2026-11-15 (two same-name free functions in one module).

    The answer is the FIRST NON-GENERIC declaration of `name` in the defining
    module — exactly the overload the definition pass emits as canonical
    (`_def_is_canonical`) and the import-time snapshot records when it can
    (`module_shared`). Both halves therefore hash the same suffix.

    The declaration's parameter list is resolved with
    `_home_signature_ctypes` — the defining unit's own resolver — so a
    parameter typed with a struct private to the home module hashes as
    the definer spells it (part 7's class), not as the importer's
    `int64_t` word.

    Memoized per gen in `_imported_src_param_types`, keyed by
    (defining module, bare name): every `_func_csym` call for the name asks,
    and re-parsing a module per call site is the thing this cache exists to
    avoid. Returns None when the module or the declaration cannot be found,
    leaving the previous fallbacks untouched."""
    mod0: dict = _idp_entry(gen, bare_name)
    mod: str = _idp_str(mod0, 'module')
    if not mod or mod == 'unknown':
        return None
    memo: dict = gen._imported_src_param_types
    _key = _as_str(mod) + '::' + _as_str(bare_name)
    if _key in memo:
        return _pts_memo_get(memo, _key)
    src_name: str = _idp_str(mod0, 'original_name') or bare_name
    home = mod
    try:
        found = _find_symbol_home_module(gen, mod, src_name, 'fn')
        if found:
            home = found
    except Exception:
        pass
    pts: list = []
    have: bool = False
    try:
        _pi = _parsed_import(gen, home)
        _src = _as_str(_pi[1]) if _pi else ''
        # ONLY an overloaded name needs this: with one declaration the
        # text-scan signature is already the defining unit's, and overriding it
        # from here would change the ctype of perfectly good single-definition
        # imports (e.g. `std/collections/string/_unicode.mojo`'s
        # `StringSlice[_]` parameters, whose bracket lowering is `Span *` in
        # the definer but whose scanned/consumer form is `char *` — part 6's
        # own open problem, not this one's).
        if _src and (len(gimple_ctypes.source_decl_ends(
                _src, ['fn', 'def'], src_name, '('))
                     + len(gimple_ctypes.source_decl_ends(
                         _src, ['fn', 'def'], src_name, '['))) > 1:
            for _fs in (_pi[2] or []):
                if (isinstance(_fs, gimple_ctypes.FunctionDef)
                        and _as_str(_fs.name) == src_name
                        and not (getattr(_fs, 'comptime_params', None) or [])):
                    # The DEFINING unit's own resolver: a parameter
                    # typed with a struct private to `home` is `struct
                    # N *` there (part 7's tier 2b hashes it as the
                    # definer's `N *`); the raw importer resolver would
                    # fall to `int64_t` and hash a suffix the definer
                    # never emits.
                    pts = gen._home_signature_ctypes(home, _fs)
                    have = True
                    break
    except Exception:
        have = False
    _pts_memo_put(memo, _key, have, pts)
    if have:
        return pts
    return None


def _imported_src_def_return_type(gen, bare_name: str):
    mod0 = _as_dict(_as_dict(getattr(gen, 'imported_symbols', None)).get(bare_name))
    mod = _as_str(_as_dict(mod0).get('module')) if mod0 else ''
    if not mod or mod == 'unknown':
        return None
    memo = getattr(gen, '_imported_src_return_types', None)
    if memo is None:
        memo = {}
        gen._imported_src_return_types = memo
    _key = _as_str(mod) + '::' + _as_str(bare_name)
    if _key in memo:
        return memo[_key]
    src_name = _as_str(_as_dict(mod0).get('original_name')) or bare_name
    ret = None
    memo[_key] = None
    try:
        home = mod
        found = _find_symbol_home_module(gen, mod, src_name, 'fn')
        if found:
            home = found
        _pi = _parsed_import(gen, home)
        _fdf = None
        for _fs in (_pi[2] or []):
            if (isinstance(_fs, FunctionDef)
                    and _as_str(_fs.name) == src_name
                    and not (getattr(_fs, 'comptime_params', None) or [])):
                _fdf = _as_funcdef_node(_fs)
                break
        if _fdf is not None and getattr(_fdf, 'return_type', None) is None and _as_str(_fdf.name) != 'main':
            _saved_types = dict(gen.var_types)
            _saved_fcn = gen.current_func_name
            try:
                gen.var_types.clear()
                gen.current_func_name = _as_str(_fdf.name)
                _ps = _fdf.params
                for _pi2 in range(len(_ps)):
                    _pn = _as_str(_ps[_pi2][0])
                    _pt = _ps[_pi2][1]
                    if _pn.startswith('**'):
                        gen.var_types[_pn[2:]] = 'MojoDict *'
                    elif _pn.startswith('*'):
                        gen.var_types[_pn[1:]] = 'MojoList *'
                    else:
                        gen.var_types[_pn] = gen._param_ctype(_pn, _pt, _fdf)
                _inferred = _as_str(gen._infer_return_type(_fdf.body, _fdf))
                if _inferred:
                    ret = _inferred
            finally:
                gen.var_types.clear()
                gen.var_types.update(_saved_types)
                gen.current_func_name = _saved_fcn
    except Exception:
        ret = None
    memo[_key] = ret
    return ret


def _imported_alias_def_pts(gen, bare_name: str) -> list | None:
    """Parameter ctypes of the function an ALIASED import binding names,
    read from its defining module's own source. The local-name store key can
    belong to a DIFFERENT function of that module (`get_preprocessor as
    _get_preprocessor` vs the module's own `_get_preprocessor`)."""
    info: dict = _idp_entry(gen, bare_name)
    orig: str = _idp_str(info, 'original_name')
    if not orig or orig == bare_name:
        return None
    mod: str = _idp_str(info, 'module')
    if not mod or mod == 'unknown':
        return None
    memo: dict = gen._imported_alias_pts
    _key = mod + '::' + orig
    if _key in memo:
        return _pts_memo_get(memo, _key)
    home = mod
    try:
        found = _find_symbol_home_module(gen, mod, orig, 'fn')
        if found:
            home = found
    except Exception:
        pass
    pts: list = []
    have: bool = False
    try:
        for _fs in (_parsed_import(gen, home)[2] or []):
            if (isinstance(_fs, gimple_ctypes.FunctionDef)
                    and _as_str(_fs.name) == orig
                    and not (getattr(_fs, 'comptime_params', None) or [])):
                pts = gen._home_signature_ctypes(home, _fs)
                have = True
                break
    except Exception:
        have = False
    _pts_memo_put(memo, _key, have, pts)
    if have:
        return pts
    return None


def _effective_param_types(gen, bare_name: str) -> list | None:
    """The parameter ctypes a reference to `bare_name` in THIS compile unit
    must honor when it CALLS it (argument coercion, the mangled-key mirror,
    the extern's re-typing): `_effective_param_types_hash` with a struct private
    to the home module spelled as this unit can name it (an opaque word unless
    the unit knows the struct). `_overload_suffix` hashes the unfiltered list."""
    return _opaque_struct_tags(gen, _effective_param_types_hash(gen, bare_name))


def _effective_param_types_hash(gen, bare_name: str) -> list | None:
    """The parameter ctypes a reference to `bare_name` in THIS compile unit
    must honor — the single source of truth for the mangled free-function
    symbol: `_overload_suffix` hashes this list. A parameter typed with a
    struct private to the DEFINING module is `struct N *` here (its tag form;
    `overload_suffix_for` hashes it as the definer's `N *`), which is why
    callers that coerce arguments use `_effective_param_types`, not this.
    Tier order:
    1. _local_def_pts — this unit defines the name (BUG-2026-019).
    2. _imported_def_pts — an imported name's home-module signature,
       recorded at FromImportStmt registration (BUG-2026-024).
    2b. _imported_private_struct_pts — the same home signature, asked for
       directly, when it names a struct private to the home module.
    2c. _imported_src_def_pts — the defining module's own first non-generic
       declaration, for a name whose textual import signature is the
       unhelpful `(...)` form (two or more declarations).
    3. shared func_param_types[bare] — legacy fallback; permanently
       oscillates when same-named siblings exist, so tiers 1/2 exist."""
    pts = _local_def_pts(gen, bare_name)
    if pts is None:
        pts = _imported_def_pts(gen, bare_name)
    if pts is None:
        # A parameter typed with a struct private to the home module hashes as
        # the definer's `N *`. The text scan boxes the unknown name to
        # `int64_t`, and the extern's own registration stores THAT in
        # `func_param_types` just before it asks for the mangled name, so this
        # must outrank the shared slot (tier 2 is not recorded yet then).
        pts = _imported_private_struct_pts(gen, bare_name)
    if pts is None:
        # The defining module's own first declaration, for a name whose
        # textual import signature was unusable (two overloads -> `(...)`).
        pts = _imported_src_def_pts(gen, bare_name)
    if pts is None:
        _fpt: dict = _as_dict(gen.func_param_types)
        if bare_name in _fpt:
            pts = _fpt[bare_name]
    if pts is None:
        pts = _import_entry_param_types(gen, bare_name)
    if pts:
        pts = [gimple_ctypes.c_client_callable_ctype(p) for p in pts]
    return pts


def _home_private_struct_pts(gen, info: dict) -> list | None:
    """`_home_signature_ctypes` of the one FunctionDef an import entry names, but
    ONLY when it names a struct private to the home module (some element is
    `struct N *`); else None, so every other import keeps its scanned types.

    `info` is an `imported_symbols` entry: `module` is where the function is
    defined and `original_name` its name there. None when the module does not
    parse, the name is not defined exactly once (overloads share a name and the
    extern is variadic), or the entry is a re-export (the FunctionDef is not in
    that file)."""
    _mod = _idp_str(info, 'module')
    _name = _idp_str(info, 'original_name')
    if not _mod or not _name:
        return None
    _stmts = gen._parsed_import(_mod)[2] or []
    _found = None
    _n = 0
    for _fs in _stmts:
        if isinstance(_fs, gimple_ctypes.FunctionDef) and _fs.name == _name:
            _found = _fs
            _n = _n + 1
    if _n != 1:
        return None
    # A generic template is elaborated per call, never named by an extern's
    # overload hash, so the definer's list does not apply to it.
    if getattr(_found, 'comptime_params', None):
        return None
    _pts = gen._home_signature_ctypes(_mod, _found)
    # A struct private to the home module is spelled two ways in the home unit's own
    # signature: the tag form `struct N *`, and the bare `N *` for a struct the module
    # defines (`_GraphemeBreakState *`, `_RandomState *`). The importer does not know
    # either, so both take the definer's list.
    _home_structs = set()
    _generic_structs = set()
    for _hs in _stmts:
        if isinstance(_hs, gimple_ctypes.StructDef):
            if _hs.bracket_params:
                _generic_structs.add(_as_str(_hs.name))
            else:
                _home_structs.add(_as_str(_hs.name))
    _named = False
    for _p in _pts:
        _ps = _as_str(_p)
        _base = _ps[7:] if _ps[:7] == 'struct ' else _ps
        if gimple_ctypes.TypeLattice.ends_in_star(_base):
            _base = _base[:-2].strip()
        if _base in _generic_structs:
            return None
        if _ps[:7] == 'struct ' or _base in _home_structs:
            _named = True
    return _pts if _named else None


def _imported_private_struct_pts(gen, bare_name: str) -> list | None:
    """`_home_private_struct_pts` for the import entry named BARE_NAME, memoized
    per generator (every reference to the name asks, and the home module's
    statements are scanned each time otherwise). The cache holds `[]` for
    "no home-private struct" so the typed field never holds None."""
    _info: dict = _idp_entry(gen, bare_name)
    if not _info or not _idp_str(_info, 'signature'):
        return None
    _kmod = _idp_str(_info, 'module')
    _kname = _idp_str(_info, 'original_name')
    if not _kmod or not _kname:
        return None
    _key = _kmod + '\x00' + _kname
    _cache = gen._private_struct_pts_cache
    if _key in _cache:
        _hit = _cache[_key]
        return _hit if _hit else None
    _pts = _home_private_struct_pts(gen, _info)
    _cache[_key] = list(_pts) if _pts else []
    return _pts


def _import_entry_param_types(gen, bare_name: str) -> list | None:
    """Bare c parameter types read out of the symbol's OWN import entry.

    The designated tiers above are all populated by registration passes that
    run after gen_module's early `/* from <mod> */` extern block, so on that
    first pass they are empty and `_overload_suffix` hashed the empty list —
    the extern went out as `extern char * mojo_middle_types__mojo_type
    (char * ann)` (right qualifier, NO suffix) while every call site,
    resolved later, emitted `mojo_middle_types__mojo_type_d719e0`. Two spellings
    of one function: gcc reports the call as an implicit declaration, then
    "conflicting types" against the real prototype.

    `imported_symbols[name]['c_parameters']` is the one store that IS filled by
    then, but it keeps the parameter NAMES (`['char * ann']`) while the
    overload hash is defined over the BARE types (`['char *']` -> `_d719e0`).
    Strip the trailing identifier and the hash matches the defining module's
    own compile. Guarded on a `'signature'` being present so a module ALIAS
    entry (`{module, return_type: 'unknown'}`) can never be hashed as a
    function.
    """
    _info: dict = _idp_entry(gen, bare_name)
    if not _info or not _idp_str(_info, 'signature'):
        return None
    if 'c_parameters' not in _info:
        return None
    _cps: list = _as_list(_info['c_parameters'])
    if not _cps:
        return None
    _out = []
    for _cp in _cps:
        _s = _as_str(_cp)
        if not _s:
            continue
        _out.append(re.sub(r'\s+[A-Za-z_][A-Za-z0-9_]*$', '', _s))
    return _out or None


def _overload_suffix(gen, bare_name: str) -> str:
    # BUG-2026-019 (box.3d/game mod families): prefer THIS compile unit's own
    # definition of `bare_name` over the shared whole-program registry. In a
    # flattened do_imports/link-fallback compile every nested module's
    # registration passes re-write the SHARED bare-name slot
    # (func_param_types['can_craft']) once per sibling that defines a
    # same-named function — tuff.mojo's `can_craft(t: Tuff)` and
    # tuff_bricks.mojo's `can_craft(t: TuffBricks)` fight over one key, so
    # whichever wrote last/first at any given moment decided BOTH modules'
    # overload suffixes. That mismatched tuff_bricks's own definition/call
    # symbols against its correctly-typed forward decl and dylib-reflection
    # extern ("expected 'TuffBricks *' but argument is of type 'Tuff *'").
    # The qualifier tier already disambiguates the NAME; this gives the
    # SUFFIX the same per-module truth.
    _pts = _effective_param_types_hash(gen, bare_name)
    _sfx = gen.overload_suffix_for(_pts)
    # `_effective_param_types_hash` prefers the EMITTED definition's
    # committed signature for this name (`_local_def_pts`'s tier-0 read), so
    # a call site compiled after the definition names and coerces against
    # the one symbol that exists, even when its own memo is stale.
    _note_early_def_pts(gen, bare_name, _pts, _sfx)
    return _sfx


def _note_early_def_pts(gen, bare_name: str, pts, suffix: str) -> None:
    """Remember the parameter list a call site hashed for a function whose
    DEFINITION has not been emitted yet.

    Inside an import cycle an importer can be compiled before its definer; it
    hashes the definer's parameters from the snapshot (`int64_t` for a
    parameter only the definer's call sites refine), and the definer then emits
    its own, different suffix: an undefined symbol at link. The definer reads
    this record in `_early_forwarders` and also defines the suffix the earlier
    call sites named.

    A LOCAL name is recorded too, which used to be skipped ("this unit is the
    definer"). Being the definer does not make the two lists equal: the
    memoized local signature a call site hashes (`_local_def_pts`) can predate
    the emit-time refinement the definition itself commits
    (`_commit_home_def_pts`), so a call site emitted BEFORE the definition
    still names a suffix nothing defines. Measured in the whole closure:
    `_seed_out_res_factory` exists as `_9a8914` (`_Work *`/`MojoDict *`/...)
    while its call site in the same file, fifty lines above it, named
    `_2f7fd5`. `_early_forwarders` drops an entry whose suffix EQUALS the
    definition's own, so a matching local call site still costs no shim."""
    if not pts or suffix == '':
        return
    _key = _pair_key(_func_qualifier(gen, bare_name), bare_name)
    if _key in gen._home_def_pts_committed:
        return
    gen._early_def_pts_used[_key + '\x1f' + suffix] = list(pts)


def _early_forwarders(gen, node, safe: str, ret_type: str, def_pts: list) -> list:
    """C text of one forwarding definition per suffix an earlier call site
    hashed for this function (`_note_early_def_pts`) that is not the suffix the
    definition itself carries. Each forwarder has the parameter types that
    call site assumed and calls the real definition, casting between the word
    and the pointer the definer refined it to. Empty when nothing was hashed
    early, or when a difference is not a word/pointer one (a double against a
    word needs a boxing call, not a cast)."""
    _key = _pair_key(_func_qualifier(gen, node.name), node.name)
    _own = _as_str(gen.overload_suffix_for(def_pts))
    _out: list = []
    _eks: list = []
    # Filter BEFORE sorting: every local call site now records an entry (see
    # `_note_early_def_pts`), so the whole table is large and only this
    # definition's own entries can match.
    for _ek0 in gen._early_def_pts_used.keys():
        _ek1 = _as_str(_ek0)
        if _ek1.startswith(_key + '\x1f'):
            _eks.append(_ek1)
    _eks.sort()
    for _ek in _eks:
        _sfx = _ek[len(_key) + 1:]
        if _sfx == _own or not _own or _sfx == '' or not safe.endswith(_own):
            continue
        _used = gen._early_def_pts_used[_ek]
        if len(_used) != len(def_pts):
            continue
        _args = []
        _decls = []
        _ok = True
        for _i in range(len(_used)):
            _u = _as_str(_used[_i])
            _d = _as_str(def_pts[_i])
            if _u == '...' or _d == '...' or _u[:7] == 'struct ':
                _ok = False
                break
            _decls.append(f"{_u} _p{_i}")
            if _u == _d:
                _args.append(f"_p{_i}")
            elif gimple_ctypes.TypeLattice.is_double(_u) or gimple_ctypes.TypeLattice.is_double(_d):
                _ok = False
                break
            elif gimple_ctypes.TypeLattice.ends_in_star(_u) or gimple_ctypes.TypeLattice.ends_in_star(_d):
                _args.append(f"({_d})(intptr_t)_p{_i}")
            else:
                _args.append(f"({_d})_p{_i}")
        if not _ok:
            continue
        _fsym = safe[:len(safe) - len(_own)] + _sfx
        _arg_s = ', '.join(_args)
        _call = f"{safe} ({_arg_s})"
        _decl_s = ', '.join(_decls) if _decls else 'void'
        if gimple_ctypes.TypeLattice.is_void(ret_type):
            _out.append(f"void {_fsym} ({_decl_s}) {{ {_call}; }}")
        else:
            _out.append(f"{ret_type} {_fsym} ({_decl_s}) {{ return {_call}; }}")
    return _out


def _note_own_func_home(gen, bare_name: str, module_name: str,
                        record_scope: bool = True,
                        record_flat: bool = True) -> None:
    """Register bare_name's home module into THIS instance's own
    _own_imported_func_home (see its own comment) — or, if bare_name is
    already registered to a DIFFERENT module within this SAME compile
    unit, mark it _AMBIGUOUS_FUNC_HOME instead of silently keeping
    whichever module happened to be processed first.

    When record_scope is True (default), ALSO bind bare_name in the
    CURRENT lexical scope of _import_scope_stack (a later same-name
    import in the same scope shadows the earlier one, Python/Mojo
    semantics) — the per-lexical-scope half of the fix that lets
    _func_qualifier resolve an _AMBIGUOUS_FUNC_HOME entry by which
    `from X import bare_name` statement lexically encloses the reference.
    Callers that register names which are NOT this module's own lexical
    imports (gen_module's do_imports/`_register_link_imports` transitive
    fallback registrations, whose function-body scopes are properly
    populated by _gen_stmt_FromImportStmt when the body is generated)
    pass record_scope=False so they never pollute a module scope they
    don't lexically belong to.

    `record_flat=False` is for a FUNCTION-BODY-scoped import
    (`_gen_stmt_FromImportStmt`): that binding is lexical — its frame in
    `_import_scope_stack` is the authoritative answer for every reference
    inside the body — and the flat map is module-scope state. Writing the
    body binding there too made it visible to functions that lexically
    cannot see it at all (`_func_qualifier`'s tier 2 is consulted by every
    function), silently resolving an unbound sibling reference to the
    module some OTHER function happened to import
    (IMPORT_ambiguous_sibling_function). The binding still lands in
    `_lexical_func_import_homes` (see that registry), which is what lets
    the resolver tell a genuinely unbound reference apart from one that a
    different lexical scope binds elsewhere.

    This genuine same-instance conflict is narrower than it looks: it
    can only fire when ONE gen_module call's own transitive import
    discovery (find_imports) pulls in two DIFFERENT sibling modules that
    both define a function with the SAME bare name — e.g. one file with
    two different nested scopes each locally importing a same-named
    function from two different sibling modules (do_imports=True; a
    real repro found via `fire.py build`, not build_stdlib_dylib.py's
    per-module-standalone-compile path, which never shares/nests
    GimpleGen instances this way). It does NOT fire across DIFFERENT
    compile instances (e.g. two sibling WRAPPER modules each importing
    their own same-named dependency) — those each get their OWN private
    _own_imported_func_home dict, so there's nothing to conflict with;
    that shape is the one this whole tier exists to get right, and is
    covered by test_sb1_wrapper_modules_distinct_symbols.

    _func_qualifier only raises for _AMBIGUOUS_FUNC_HOME if the
    ambiguous name is actually looked up — an unrelated, coincidentally
    same-named private helper in two sibling modules that this compile
    unit never actually CALLS by that bare name never triggers an
    error, only a genuinely ambiguous reference does (never silently
    miscompile, but also never spuriously refuse an innocuous
    same-named-but-unused coincidence).

    `module_name` is normalized by stripping LEADING dots before storage/
    comparison: two call sites can legitimately register the SAME
    relative import under different spellings — `_register_link_imports`'
    link-mode fallback (and `_compile_imported_module`'s temp_gen
    `module_name=` param) pass `stmt.module` through completely raw
    (`.base`, dots preserved), while `_emit_stdlib_import_externs`
    resolves the identical statement via `_resolve_relative` first
    (`base`, dots already stripped). Comparing the raw strings marked
    every such import falsely `_AMBIGUOUS_FUNC_HOME` even though both
    sides name the exact same module — see `_func_qualifier`'s
    `_sanitize_qualifier` (which now strips the same leading dots for
    the same reason) and bugs/CODEGEN_link_mode_from_submodule_import_
    symbol_value_call_segfault.md."""
    if module_name:
        module_name = module_name.lstrip('.')
    scopes = gen._import_scope_stack
    if record_scope and scopes:
        # Per-lexical-scope: within the CURRENT scope, a later import of
        # the same bare name shadows the earlier one (myinterpreter.py's
        # Scope.define does exactly this), so overwrite, don't mark
        # ambiguous — two top-level `from X import alloc` /
        # `from Y import alloc` in std/memory/__init__.mojo bind `alloc`
        # to the SECOND module for every reference after it.
        scopes[-1][bare_name] = module_name
    if not record_flat:
        return
    home = gen._own_imported_func_home
    cur = home.get(bare_name)
    if cur is None:
        home[bare_name] = module_name
    elif cur != gimple_codegen._AMBIGUOUS_FUNC_HOME and cur != module_name:
        home[bare_name] = gimple_codegen._AMBIGUOUS_FUNC_HOME


def _push_import_scope(gen) -> dict:
    """Push a fresh lexical-scope import-binding map onto
    _import_scope_stack (see its docstring) and return it — used at the
    start of every function/method body compile. Popped (not strictly
    required on the exception path: a raise abandons the whole
    gen_module call and its GimpleGen instance) when the body is done."""
    frame: dict = {}
    gen._import_scope_stack.append(frame)
    return frame


def _pop_import_scope(gen) -> None:
    if gen._import_scope_stack:
        gen._import_scope_stack.pop()




def _statically_bound_import_names(gen, stmts) -> set:
    """Local names that the top-level `from M import N` statements of `stmts`
    bind to a STATICALLY resolved definition (a sibling or stdlib function
    with a home module). Used for a `try` body: a name it binds this way
    cannot fail to import, so the `except` handlers that re-bind it are dead
    code and must not bind it (see `_collect_body_import_arms`)."""
    out = set()
    for st in stmts or []:
        if not isinstance(st, gimple_ctypes.FromImportStmt) or getattr(st, 'wildcard', False):
            continue
        for _fip in (getattr(st, 'name_alias_strs', None) or []):
            nm = gimple_ctypes._fi_name(_fip)
            alias = gimple_ctypes._fi_alias(_fip)
            if gen._find_symbol_home_module(st.module, nm, 'fn'):
                out.add(gimple_ctypes._as_str(alias if alias else nm))
    return out


def _push_dead_handler_imports(gen, names: set) -> None:
    """Enter the lowering of an `except` handler whose try body statically
    binds `names`: while it is open, `_gen_stmt_FromImportStmt` does not
    rebind those names (the handler is unreachable, and its rebinding would
    otherwise pin every post-construct reference to the dead arm's symbol)."""
    _stack = getattr(gen, '_dead_handler_import_stack', None)
    if _stack is None:
        _stack = []
        gen._dead_handler_import_stack = _stack
    _stack.append(names)


def _pop_dead_handler_imports(gen) -> None:
    gen._dead_handler_import_stack.pop()


def _is_dead_handler_import(gen, local: str) -> bool:
    for _names in (getattr(gen, '_dead_handler_import_stack', None) or []):
        if local in _names:
            return True
    return False


def _collect_body_import_bindings(gen, node_list: list, scope: dict,
                                  nested_defs: list | None = None,
                                  sibling_homes: dict | None = None,
                                  skip_names: set | None = None) -> None:
    """Record every `from X import ...` in a function body into `scope`
    (the lexical scope of that body), so a bare-name reference anywhere in
    the body resolves to the module its lexically-closest import statement
    bound it to. Descends into compound-statement bodies (Python/Mojo have
    no block scoping) but does NOT cross FunctionDef/LambdaExpr boundaries
    — a nested def's imports belong to that nested def's OWN scope, which
    is compiled by its own gen entry point (_gen_lifted_closure /
    _gen_struct_method) and populated by its own call to this method.

    `nested_defs` (optional, used only by the whole-module pre-scan) is
    appended every IMMEDIATE nested FunctionDef this body contains —
    control-flow bodies are descended into, a nested def's own body is
    not — so the pre-scan can recurse into each nested scope under the
    lifted name its body will actually be emitted under.

    MUTUALLY EXCLUSIVE ARMS are recorded independently, not as one flat
    sequence: an `if`/`elif`/`else` chain's arms and a `try` body versus its
    `except` handlers can never both bind the same name in one execution, so
    two different modules imported in two different arms is NOT an ambiguity.
    CPython's own `random.Random.seed` is that idiom — `from _sha2 import
    sha512 as _sha512` / `except ImportError: from hashlib import sha512 as
    _sha512` — and flattening the two arms used to refuse `random` outright.
    A `try`'s `else` runs only after its body completed, so body+else is ONE
    arm (sequential inside it); `finally` runs after every arm and is
    sequential with the whole statement. `while`/`for`/`with` bodies are
    sequential with their surroundings (a loop body either runs or not, and
    its bindings are ordered relative to the outside), so they recurse
    directly. Conflicts WITHIN one arm, or between an arm and a binding the
    arm can co-execute with, are still refused exactly as before — see
    `_collect_body_import_arms` for the merge.

    Every binding recorded here is also appended to
    `gen._lexical_func_import_homes` (name -> module spellings seen in
    any lexical body of this compile unit). `_func_qualifier` consults it
    when a reference is bound by NO lexical scope and only the shared
    sibling registry can answer: if some other body binds the same name
    to a different module, the unbound reference is ambiguous and is
    refused rather than silently resolved to either one."""
    for stmt in node_list:
        if isinstance(stmt, gimple_ctypes.ImportStmt):
            # A plain `import M as A` binds a MODULE NAMESPACE in this
            # lexical scope, not a symbol: record it exactly as
            # `_gen_stmt_ImportStmt` will when the body is emitted (module
            # alias set + a `{module, return_type: 'unknown'}` entry), and
            # record the name -> qualifier binding in the scope frame the
            # same way the `FromImportStmt` branch below does. Without the
            # frame entry, a lifted closure (`_gen_lifted_closure_body`
            # seeds its scope from `_func_import_frames`, and the
            # whole-module pre-scan fills that BEFORE any body is emitted)
            # cannot see an alias its enclosing function binds, so
            # `A.member(...)` inside the closure lowers on an unknown
            # name: a placeholder receiver plus a bare/stubbed callee
            # instead of the qualified symbol. Without the alias-set entry
            # the module-marker branches (`_lower_MemberExpr`,
            # `_lower_IdentExpr`, the module-qualified call paths) never
            # recognize it as a namespace at all.
            #
            # `__impmod__` marks the binding as a plain-import alias so the
            # `FromImportStmt` ambiguity check below does not treat a later
            # `from Y import A` (a legal Python shadow, not an ambiguous
            # same-name import) as an error.
            for _im_mod_raw, _im_alias_raw in gimple_ctypes._import_targets(stmt):
                _im_mod = gimple_ctypes._as_str(_im_mod_raw)
                _im_alias = gimple_ctypes._as_str(_im_alias_raw)
                # `import a.b` (no alias) binds the top-level package name
                # `a` — same rule as `_gen_stmt_ImportStmt`.
                if _im_alias:
                    _im_local = _im_alias
                elif '.' in _im_mod:
                    _im_local = _im_mod[:_im_mod.index('.')]
                else:
                    _im_local = _im_mod
                if not _im_local:
                    continue
                _im_q = gen._resolve_import_module_qualifier(_im_mod)
                if not _im_q:
                    continue
                scope[_im_local] = _im_q
                scope['__mod__' + _im_local] = _im_mod
                scope['__impmod__' + _im_local] = _im_mod
                gen._module_alias_names.add(_im_local)
                gen.imported_symbols[_im_local] = {
                    'module': _im_mod,
                    'return_type': 'unknown',
                }
        elif isinstance(stmt, gimple_ctypes.FromImportStmt) and not getattr(stmt, 'wildcard', False):
            for _fip3 in (getattr(stmt, 'name_alias_strs', None) or []):
                nm = gimple_ctypes._fi_name(_fip3)
                alias = gimple_ctypes._fi_alias(_fip3)
                # Same defining-module resolution as `_gen_stmt_FromImportStmt`'s
                # own scope write, and it has to be the SAME answer: this
                # pre-scan fills the frame BEFORE the body is lowered, and
                # the body pass writes the same frame again, so whichever
                # ran first with the wrong module string would leave every
                # call site in the body qualified by the re-exporting
                # module ("implicit declaration of function 'p_tri_...';
                # did you mean 'sub_tri_...'?") with no diagnostic pointing
                # at the import at all.
                _cb_mod = stmt.module
                _cb_home = gen._find_symbol_home_module(stmt.module, nm, 'fn')
                if _cb_home and _cb_home != stmt.module:
                    _cb_mod = _cb_home
                q = gen._resolve_import_module_qualifier(_cb_mod)
                if not q and _cb_mod != stmt.module:
                    # Unresolvable to a path: the canonical dot-stripped
                    # spelling of the DEFINING module, never the
                    # re-exporting one (which is what produced the
                    # mismatch).
                    q = _cb_mod.lstrip('.').replace('.', '_').replace('-', '_')
                if not q:
                    continue
                _local_nm = alias if alias else nm
                if skip_names is not None and _local_nm in skip_names:
                    # A dead `except` handler's re-import of a name its
                    # try body binds statically: see
                    # `_collect_body_import_arms`.
                    continue
                if sibling_homes is not None:
                    # This arm is one of several MUTUALLY EXCLUSIVE arms (see
                    # `_collect_body_import_arms`). Two arms binding one local
                    # name to *statically compiled* definitions cannot be
                    # represented: the post-construct reference would have to
                    # be one C symbol, and the body pass pins it to whichever
                    # arm it lowered last (measured: a sibling-.mojo pair here
                    # emitted `m2_thing` while only `m1` was registered, i.e.
                    # a call to the fallback's symbol on the happy path). Keep
                    # refusing that pair, with the same message as a
                    # same-arm conflict. A pair with NO static home on either
                    # side is left alone: `random.Random.seed`'s
                    # `_sha2`/`hashlib` `sha512` are dynamic/unresolved, so
                    # both arms lower through the same dynamic path and the
                    # choice cannot pick a wrong static symbol.
                    _sib_mod = sibling_homes.get(_local_nm)
                    if _sib_mod is not None and _sib_mod != stmt.module:
                        _sib_home = gen._find_symbol_home_module(
                            _sib_mod, nm, 'fn')
                        _my_home = gen._find_symbol_home_module(
                            stmt.module, nm, 'fn')
                        if _sib_home and _my_home:
                            from mojo.middle.import_ambiguity import (
                                ambiguous_import_error)
                            raise RuntimeError(ambiguous_import_error(
                                gen, _local_nm, _sib_mod, stmt.module,
                                getattr(stmt, 'line', 0) or 0))
                    else:
                        sibling_homes[_local_nm] = stmt.module
                _prev_q = scope.get(_local_nm)
                if (_prev_q is not None and _prev_q != q
                        and ('__impmod__' + _local_nm) not in scope):
                    # The same name imported from two different modules into
                    # one function scope is ambiguous (modular's
                    # import_fn_scope_ambiguous.mojo). A re-import from the
                    # SAME module is a harmless shadow, and so are two
                    # spellings of ONE re-exported definition — that is what
                    # `import_ambiguity._canonical_home` answers, and the
                    # module-scope check has always used it (`random`'s
                    # `_sha2`/`hashlib` pair is caught by the ARM rule below,
                    # but a same-arm pair must not be refused on spelling
                    # alone). Checked here, in the pre-scan, so the diagnostic
                    # points at the SECOND import (the body pass runs after
                    # this map is already filled and would otherwise flag the
                    # first one).
                    # The message and its notes come from the one shared
                    # formatter (mojo/middle/import_ambiguity.py), the same one
                    # the module-scope check uses.
                    from mojo.middle.import_ambiguity import (
                        _canonical_home, ambiguous_import_error)
                    _prev_mod = gimple_ctypes._as_str(
                        scope.get('__mod__' + _local_nm) or '')
                    if (_canonical_home(gen, _prev_mod, nm)
                            != _canonical_home(gen, stmt.module, nm)):
                        raise RuntimeError(ambiguous_import_error(
                            gen, _local_nm, _prev_mod, stmt.module,
                            getattr(stmt, 'line', 0) or 0))
                scope[_local_nm] = q
                scope['__mod__' + _local_nm] = stmt.module
                if gen._from_import_name_is_submodule(stmt.module, nm):
                    # `from PKG import SUBMOD as A` binds a MODULE NAMESPACE,
                    # exactly like the plain-`import` arm above, and needs
                    # the same pre-scan registration for the same reason:
                    # a lifted nested closure is emitted BEFORE the
                    # enclosing body, so `_gen_stmt_FromImportStmt`'s
                    # submodule branch (the only other writer of
                    # `_module_alias_names`/`imported_symbols` for this
                    # spelling) has not run when a direct `A.member(...)`
                    # call inside the closure lowers -- it fell through
                    # to dynamic getattr on the captured alias word and
                    # raised `AttributeError: <member>` at run time
                    # (418c53a7e's `_walk_b` calling
                    # `_gex_ogb._fwg_children(...)` made the self-hosted
                    # binary fail every compile). Mirror the body pass's
                    # registration exactly, signature-entry guard included.
                    _sub_mod = f"{stmt.module}.{nm}"
                    if not (isinstance(gen.imported_symbols.get(_local_nm), dict)
                            and 'signature' in gen.imported_symbols[_local_nm]):
                        gen.imported_symbols[_local_nm] = {
                            'module': _sub_mod,
                            'return_type': 'unknown',
                        }
                    gen._module_alias_names.add(_local_nm)
                    scope['__impmod__' + _local_nm] = _sub_mod
                _lex = getattr(gen, '_lexical_func_import_homes', None)
                if _lex is not None:
                    _prev_lex = _lex.get(_local_nm)
                    if _prev_lex is None:
                        _lex[_local_nm] = q
                    else:
                        _lex[_local_nm] = _prev_lex + '|' + q
        elif isinstance(stmt, gimple_ctypes.FunctionDef):
            if nested_defs is not None:
                nested_defs.append(stmt)
        elif isinstance(stmt, gimple_ctypes.IfStmt):
            # Arms of ONE if/elif/else chain are mutually exclusive; record
            # each against the pre-chain scope (see the docstring).
            _arms = [stmt.then_body]
            for _, _eb in stmt.elifs:
                _arms.append(_eb)
            if stmt.else_body:
                _arms.append(stmt.else_body)
            _collect_body_import_arms(gen, _arms, scope, nested_defs,
                                      skip_names)
        elif isinstance(stmt, (gimple_ctypes.WhileStmt, gimple_ctypes.ForStmt, gimple_ctypes.WithStmt)):
            # Sequential with their surroundings, but still inside THIS arm —
            # so the arm registry travels with them (a bare `gen.` delegate
            # call would drop it: the delegate has no such slot).
            _collect_body_import_bindings(gen, stmt.body, scope, nested_defs,
                                          sibling_homes, skip_names)
            if getattr(stmt, 'else_body', None):
                _collect_body_import_bindings(gen, stmt.else_body, scope,
                                              nested_defs, sibling_homes,
                                              skip_names)
        elif isinstance(stmt, gimple_ctypes.TryStmt):
            # body+else is ONE arm (the else runs only after the body
            # completed), each handler is its own arm, and `finally` is
            # sequential with the whole statement.
            _arms = []
            _arm0 = []
            for _s0 in (stmt.body or []):
                _arm0.append(_s0)
            for _s0 in (getattr(stmt, 'else_body', None) or []):
                _arm0.append(_s0)
            _arms.append(_arm0)
            # A handler runs only when the try body raised. A name the try
            # body binds to a STATICALLY resolved definition cannot fail to
            # import, so every handler re-binding of it is dead: skip it
            # there (in this pre-scan and, via `_is_dead_handler_import`, in
            # the body pass). Left in, the handler's binding is the last one
            # written and pins the post-construct reference to the dead arm.
            _dom = _statically_bound_import_names(gen, _arm0)
            _arm_skips = [skip_names]
            for h in stmt.handlers:
                _arms.append(getattr(h, 'body', None) or [])
                _hskip = set(_dom)
                for _x in (skip_names or ()):
                    _hskip.add(_x)
                _arm_skips.append(_hskip)
            _collect_body_import_arms(gen, _arms, scope, nested_defs,
                                      arm_skips=_arm_skips)
            if getattr(stmt, 'finally_body', None):
                _collect_body_import_bindings(gen, stmt.finally_body, scope,
                                              nested_defs, sibling_homes,
                                              skip_names)


def _collect_body_import_arms(gen, arms: list, scope: dict,
                              nested_defs: list | None = None,
                              skip_names: set | None = None,
                              arm_skips: list | None = None) -> None:
    """Record the import bindings of mutually exclusive statement `arms`.

    Each arm is walked against a snapshot of the scope OUTSIDE the compound
    statement, so a binding in one arm is never compared with (and can never
    be refused against) a binding in a sibling arm: at most one arm executes.
    Conflicts inside an arm are still raised by
    `_collect_body_import_bindings`, which sees the inherited snapshot.

    Back into `scope` goes only what the arms AGREE on. A name bound by one
    arm is propagated; a name two arms bind with the SAME qualifier is
    propagated; a name two arms bind to DIFFERENT modules is dropped, so a
    reference AFTER the construct is resolved by the ordinary machinery
    instead of being silently pinned to whichever arm happened to be walked
    last. Two such bindings that are both STATICALLY bound definitions are
    additionally refused AT the second import by the `sibling_homes` check in
    `_collect_body_import_bindings`: there the post-construct reference would
    have to be one C symbol, and pinning either arm is a real miscompile —
    measured on a sibling-.mojo pair, which emitted `m2_thing` while only
    `m1` was registered (gcc: `implicit declaration of function 'm2_thing';
    did you mean 'm1_thing'?`). A pair with no static home on at least one
    side is the case this exemption exists for: CPython's
    `random.Random.seed` imports `sha512` from `_sha2` and falls back to
    `hashlib`, neither of which is a sibling-module function home, so both
    arms lower through the same dynamic/unresolved path a single-arm import
    already used and no static symbol can be picked wrongly.

    Deliberately flat dicts and plain loops (no container of dicts, no tuple
    unpacking): this file is inside the self-host closure, where a tuple's
    element type and a nested container's shape are the documented failure
    modes (see the surrounding comments and `_prescan_func_import_frames`'s
    note)."""
    if len(arms) <= 1:
        if arms:
            _collect_body_import_bindings(
                gen, arms[0], scope, nested_defs, None,
                arm_skips[0] if arm_skips is not None else skip_names)
        return
    _base = {}
    for _k in scope:
        _base[_k] = scope[_k]
    _merged = {}
    _disagreed = {}
    _sib = {}
    _i = len(arms) - 1
    while _i >= 0:
        # Reset to the pre-chain state, then walk this arm alone.
        for _k in list(scope.keys()):
            if _k not in _base:
                del scope[_k]
        for _k in _base:
            scope[_k] = _base[_k]
        # Direct module-level call, NOT the `gen.` delegate: the delegate's
        # signature has no `sibling_homes` slot (it lives in gimple_codegen.py),
        # and the arm registry must reach the walk.
        _collect_body_import_bindings(
            gen, arms[_i], scope, nested_defs, _sib,
            arm_skips[_i] if arm_skips is not None else skip_names)
        for _k in scope:
            if _k in _disagreed:
                continue
            if _k in _base and scope[_k] == _base[_k]:
                continue          # this arm did not touch it
            if _k not in _merged:
                _merged[_k] = scope[_k]
            elif _merged[_k] != scope[_k]:
                del _merged[_k]
                _disagreed[_k] = 1
        _i -= 1
    # A name the arms DISAGREE on must not keep whichever arm happened to be
    # walked last: restore the pre-construct binding (usually none), so the
    # post-construct reference is resolved by the ordinary machinery instead
    # of being silently pinned to one arm.
    for _k in _disagreed:
        if _k in _base:
            scope[_k] = _base[_k]
        elif _k in scope:
            del scope[_k]
    for _k in _merged:
        scope[_k] = _merged[_k]


def _prescan_func_import_frames(gen, body: list, owner_name: str) -> None:
    """Record `body`'s lexical import bindings under `owner_name` before
    any function body is emitted, recursing into every immediate nested
    `def` under the lifted name its body will be emitted under
    (`<owner>_<inner>`, the `closure_lifted_name` rule).

    Two readers need this to be a PRE-pass rather than whatever each body
    happened to register when its turn came:

    * `_gen_lifted_closure_body` seeds a lifted closure's scope frame from
      its enclosing function's frame. Closures are emitted depth-first,
      BEFORE the enclosing function's body, so the frame would not exist
      yet if it were only recorded during that body's own compile.
    * `_func_qualifier`'s unbound-reference check must see every lexical
      binding in the unit regardless of source order: a reference is
      ambiguous because SOME other body binds the name differently, and
      "some other body" may be emitted after the reference.

    Owner names match what `_gen_lifted_closure` receives: a top-level
    function's or method's own name, then each nested def's lifted name
    (parent_lifted + '_' + inner.name)."""
    frame: dict = {}
    nested: list = []
    gen._collect_body_import_bindings(body, frame, nested)
    # Merge rather than replace: two REDEFINED top-level defs (or a method
    # overridden in the same StructDef) share one owner name, and the
    # last-def-wins binding must not erase the first definition's imports —
    # every reference is resolved against the union, with the later def's
    # own binding winning where both name the same bare name.
    _prev_frame = _as_dict(gen._func_import_frames.get(owner_name))
    if _prev_frame is None:
        gen._func_import_frames[owner_name] = frame
    else:
        _prev_frame = _as_dict(_prev_frame)
        for _fm_nm in frame:
            _prev_frame[_fm_nm] = frame[_fm_nm]
    for child in nested:
        _prescan_func_import_frames(
            gen, getattr(child, 'body', None) or [],
            owner_name + '_' + _as_str(child.name))


def _ambiguous_func_import_error(bare_name: str) -> str:
    """The one ambiguity diagnostic for a free-function reference this
    program's imports do not select. Shared by both refusal sites in
    `_func_qualifier` (the flat own map's `_AMBIGUOUS_FUNC_HOME` sentinel
    and the unbound tier-3 reference whose lexical siblings disagree) so
    the two cannot drift and a caller can match one prefix.

    Same wording as modular's own `error: import of 'X' is ambiguous`, with
    the scope explanation fire has to add: neither `from ... import` in
    scope selects one."""
    return (f"error: import of '{bare_name}' is ambiguous: this program "
            f"transitively imports two different sibling modules that "
            f"both define a free function named '{bare_name}', and no "
            f"enclosing `from ... import {bare_name}` in scope selects one")


def _func_qualifier(gen, bare_name: str) -> str:
    # An import of the root entry module is compiled under the empty
    # qualifier, even when it is reached through its public module name.
    # `_resolve_import_module_qualifier` already answers '' for such a
    # module, but `_func_qualifier`'s tiered lookup can otherwise resolve
    # the recorded public name (`fire`) and hash a different suffix.
    _entry_mod = getattr(gen, '_entry_module_name', '') or ''
    if _entry_mod:
        _imp_be = _as_dict(getattr(gen, 'imported_symbols', None) or {}) or {}
        _info_be = _as_dict(_imp_be.get(bare_name)) or {}
        if _as_str(_info_be.get('module')) == _entry_mod:
            return ''
    """Module-qualifier prefix for a free function's mangled C symbol — the
    free-function analog of _struct_method_qualifier (same exemptions,
    same "only when this compile genuinely knows a home module" rule),
    added to fix SB-1 (doc/STDLIB-BUGS.md): two modules' same-named free
    function overloads that box down to the same C parameter shape (e.g.
    math.abs(SIMD) vs complex.abs(Complex), both boxing to a lone
    int64_t) hash to the identical overload_suffix_for(...) suffix and
    collide at link, since the C types have already collapsed by the
    time that hash runs — no amount of re-hashing the SAME collapsed
    input fixes it. Prefixing the symbol with the function's owning
    module's name distinguishes them without touching the hash at all.

    Three-tier priority, most-specific first — this ordering is
    load-bearing, not cosmetic, and was tightened twice after two
    DIFFERENT real miscompiles surfaced via `fire.py build`'s actual
    multi-file driver path (do_imports=True inline compilation), neither
    of which build_stdlib_dylib.py's per-module-standalone-compile tests
    could ever exercise (its GimpleGen instances are never shared or
    nested the way do_imports=True's are):

    1. _local_top_level_func_names (THIS exact gen_module call's own
       top-level FunctionDefs) — a bare_name declared directly in the
       module THIS instance is compiling is always authoritative for
       itself, full stop. Needed because _imported_func_home (tier 3) is
       a single dict SHARED (by object identity,
       _compile_imported_module's `temp_gen._imported_func_home = self.
       _imported_func_home`) across every nested temp_gen a
       do_imports=True build spins up, keyed by bare function NAME
       ALONE via setdefault — so when two sibling modules being inlined
       together each define a same-named function, whichever is
       processed first "claims" that bare name, and the second module's
       OWN nested temp_gen would otherwise silently inherit the FIRST
       module's qualifier for its OWN local definition (repro: beta_
       module's own `sb1_probe_x` got emitted under
       `alpha_module_sb1_probe_x_...`, colliding with alpha_module's own
       definition at link).
    2. _own_imported_func_home (THIS exact gen_module call's own
       FromImportStmt scan — _emit_stdlib_import_externs /
       _register_link_imports, operating only on `stmts`, never shared
       across temp_gens) — for a bare_name NOT locally defined here but
       imported here. Needed because tier 3 alone is insufficient even
       for a name that ISN'T a collision at its own definition site: two
       sibling WRAPPER modules (e.g. alpha_wrapper.mojo doing `from
       alpha_module import f`, beta_wrapper.mojo doing `from beta_module
       import f`, both transitively pulled into one program) each
       correctly compute their own `f`'s true home via their own
       FromImportStmt — but if that result were written into the SAME
       shared dict tier-3 uses, beta_wrapper's correct `f -> beta_module`
       registration would be a setdefault no-op (alpha_module's do_imports
       Phase-0 registration already claimed the bare key `f` first), so
       beta_wrapper's call site would silently CALL alpha_module's `f`
       instead of beta_module's — a real, silent, wrong-result
       miscompile with no build error at all, not just a naming
       collision. Every module that references an imported name
       necessarily has that name's own FromImportStmt in ITS OWN
       top-level stmts (Mojo/Python scoping requires it), so this
       per-instance (never shared) dict is always authoritative for any
       name referenced while compiling THIS module's own body.
    3. _imported_func_home (see its own comment — populated only by
       gen_module's do_imports inline-compile loop, shared across nested
       temp_gens) — the last-resort fallback, kept for whatever a
       bare_name that is neither locally defined nor locally imported in
       THIS exact compile still needs it for (its own known limitation:
       first-registered-module-wins on a same-bare-name collision — the
       same class of accepted, documented limitation
       _imported_struct_home already has for structs, see
       test_module_cache.py's test_module_qualified_struct_symbols
       "aliasing an imported struct" comment).
    """
    # Every tier below can hand back a raw module_name — which, for a
    # DOTTED package import (`import pkg.helper as m`, module_name ==
    # "pkg.helper"), contains '.' characters that are not valid in a C
    # identifier. Every OTHER qualifier-prefix computation in this file
    # sanitizes the same way (`self.module_name.replace('.', '_')
    # .replace('-', '_')` — see the several `_mod_id = ...` sites), so
    # do the same here before returning: previously this tier-1 return
    # handed back "pkg.helper" verbatim, producing an invalid C
    # identifier like `pkg.helper_helper_add_...` for the imported
    # module's OWN definition (BUG-2026-049 — caught once
    # _compile_imported_module was fixed to actually find and inline a
    # dotted submodule's file at all; before that fix this tier was
    # never reached for a dotted import in the first place).
    def _sanitize_qualifier(q):
        # `module_qualifier` (mojo/middle/module_shared.py) owns the
        # string rule — leading dots stripped BEFORE the '.'->'_'
        # substitution, since a raw relative-import spelling (`.base`)
        # would otherwise sanitize to `_base` while the import statement's
        # own resolution already produced plain `base`. See its docstring
        # for the full failure mode that drift caused and for the three
        # other copies this one replaced. Kept as a one-line wrapper only
        # to layer on the per-compile `_inline_module_qualifiers` remap,
        # which needs a `gen`.
        from mojo.middle.module_shared import module_qualifier
        # An EMPTY module name means "no module" (the root compile's own
        # `GimpleGen` is built without one), so it must sanitize to no
        # qualifier. Without this guard the remap below answered for it:
        # `_inline_module_qualifiers` is keyed by the SANITIZED module of
        # every inlined file AND by `module.lstrip('.')...` for relative
        # imports (`funcs_shared.py:1276`), so a `from . import x` writes
        # the key `''` — and the last such writer in a whole-closure build
        # was `mojo.middle`, making `_sanitize_qualifier('')` return
        # `mojo_middle`. Every function the ROOT module defined then got a
        # spurious `mojo_middle_` prefix while its importers' call sites
        # (resolved through their own non-empty module) stayed bare:
        # fire.py's `build_executable` was emitted as
        # `mojo_middle_build_executable_d8f39a` against call sites emitting
        # `build_executable_d8f39a` — undefined symbol at link.
        if not q:
            return ''
        key = module_qualifier(q)
        resolved = gen._inline_module_qualifiers.get(key, key)
        out = module_qualifier(resolved)
        # The root entry module is compiled under the empty qualifier even
        # though its public/import name is non-empty (e.g. `fire` for
        # fire.py). Any reference that resolves to that name must use the
        # entry module's own empty qualifier.
        _entry_mod = getattr(gen, '_entry_module_name', '') or ''
        if _entry_mod and out == module_qualifier(_entry_mod):
            return ''
        return out
    # NOT an early `if self-hosting file: return ''` short-circuit here
    # (removed — see git history / bugs doc): that unconditionally bare-ified
    # EVERY reference made from within any self-hosting-flagged file,
    # including one that genuinely imports a DIFFERENT, non-self-hosting
    # submodule (a downstream project's own nested package, e.g. a `jit/`
    # subdirectory that sits one level below the sibling `fire_compiler.py`
    # check) — those callees are correctly compiled WITH a real module
    # prefix (tier 3 below resolves it correctly), so a caller-side bare
    # override produced an undeclared-symbol reference instead. Removing
    # it is a no-op for genuine self-hosting-internal references (tiers
    # 1-3 below simply find nothing for those, same as before, falling
    # through to this function's own unconditional trailing `return ''`)
    # while letting a real cross-module resolution win when one exists.
    if bare_name in getattr(gen, '_local_top_level_func_names', ()):
        return _sanitize_qualifier(gen.module_name) or ''
    # Per-lexical-scope import tracking: a bare-name reference is bound by
    # whichever `from X import bare_name` statement lexically encloses it
    # — the innermost enclosing scope that binds the name decides which
    # module's function the reference means (a function-body import
    # shadows a module-level one; a later same-scope import shadows an
    # earlier one). The scope stack is populated only from this module's
    # OWN lexical imports (_emit_stdlib_import_externs /
    # _gen_stmt_FromImportStmt / per-function body pre-scans), so it is
    # always authoritative for a name referenced while compiling THIS
    # instance's own body — consulted here ahead of the flat
    # _own_imported_func_home so a name whose flat entry is
    # _AMBIGUOUS_FUNC_HOME (two same-bare-name imports from different
    # sibling modules — std/memory/__init__.mojo's two `alloc` imports,
    # or the SB-1 nested-scope residual in doc/STDLIB-BUGS.md) still
    # resolves correctly instead of refusing.
    # Typed views (`_as_list` / `_as_dict`), not the bare `getattr` word: the
    # self-hosted path indexes an untyped word through `mojo_word_subscript`,
    # which refuses a container it has not registered (TypeError: object is
    # not subscriptable, module_loader.py under stage2).
    scopes = _as_list(getattr(gen, '_import_scope_stack', None) or [])
    if scopes:
        # reverse-index walk (innermost scope wins), NOT `reversed(scopes)`
        # — no self-hosted `reversed(<list>)` lowering.
        for _si in range(len(scopes) - 1, -1, -1):
            frame = _as_dict(scopes[_si])
            if bare_name in frame:
                return _sanitize_qualifier(frame[bare_name])
    own_home = _as_dict(getattr(gen, '_own_imported_func_home', None) or {})
    if own_home and bare_name in own_home:
        qualifier = own_home[bare_name]
        # _AMBIGUOUS_FUNC_HOME: this program transitively imports two
        # different sibling modules that each define `bare_name`, and the
        # lexical scope resolver above found no enclosing `from ... import`
        # that binds it. The reference cannot mean either module, so refuse.
        # Falling through to the shared whole-program registry (Tier 4)
        # here is a silent miscompile: it resolves the name to whichever
        # sibling registered last (IMPORT_ambiguous_sibling_function).
        # Callers that only ESTIMATE a type catch this via
        # _func_home_qualifier and treat it as "no answer".
        if qualifier == gimple_codegen._AMBIGUOUS_FUNC_HOME:
            raise RuntimeError(_ambiguous_func_import_error(bare_name))
        return _sanitize_qualifier(qualifier)
    # Tier 3 (whole-program shared registry) is the only answer left. For an
    # UNBOUND reference that is not safe to use blindly: the shared map is
    # first-claim/first-wins, so when this unit's own lexical imports bind the
    # SAME bare name to a DIFFERENT sibling module somewhere else, the
    # reference is ambiguous and must be refused — never resolved to whichever
    # of the two happened to claim tier 3. A binding in some other function's
    # scope is invisible to THIS reference (that is the leak
    # `_note_own_func_home`'s `record_flat=False` closes), but it is exactly
    # the evidence that two different siblings' same-named functions are live
    # in this program. When no lexical body binds the name at all, the shared
    # answer stands: tier 3 is also the deliberate fallback for
    # synthesized/transitive references.
    home = _as_dict(getattr(gen, '_imported_func_home', None) or {})
    if home and bare_name in home:
        _raw_home = _as_str(home[bare_name])
        # The root entry module is compiled under the empty qualifier even
        # though its public name (e.g. `fire`) is non-empty. An import of
        # that same module from a sibling must resolve to the empty qualifier,
        # not to `fire_...`.
        if _raw_home and _raw_home == getattr(gen, '_entry_module_name', ''):
            _cand = ''
        else:
            _cand = _sanitize_qualifier(_raw_home)
        _lex_homes = _as_dict(getattr(gen, '_lexical_func_import_homes', None) or {})
        if _lex_homes and bare_name in _lex_homes:
            for _lq in _as_str(_lex_homes[bare_name]).split('|'):
                if _sanitize_qualifier(_lq) != _cand:
                    raise RuntimeError(_ambiguous_func_import_error(bare_name))
        return _cand
    # Tier 4 — ...
    _imp4 = _as_dict(getattr(gen, 'imported_symbols', None) or {})
    if _imp4 and bare_name in _imp4:
        _info4 = _as_dict(_imp4[bare_name])
        if _as_str(_info4.get('signature')) and _info4.get('return_type') != 'unknown':
            _mod4 = _as_str(_info4.get('module'))
            if _mod4 and _mod4 != 'unknown':
                if (_mod4 == getattr(gen, '_entry_module_name', '')
                        or _mod4 == 'fire' and not getattr(gen, '_entry_module_name', '')):
                    return ''
                return _sanitize_qualifier(_mod4)
    return ''


def _func_home_qualifier(gen, bare_name: str) -> str:
    """`_func_qualifier`'s answer for `bare_name`, or `''` when the reference
    is the genuinely-AMBIGUOUS one that function refuses to answer — never an
    exception.

    For the readers that want a per-definition answer but must not be able to
    fail: `_quick_type` is a pure ESTIMATOR that runs over speculative paths
    all over inference, and turning "this reference is ambiguous" into a
    hard error there would introduce a failure mode that does not exist
    today, in a place that is not the one that reports it. `''` is the right
    "no answer" for such a reader anyway: it means no definition of its own to
    consult, so the caller falls back to the shared bare slot exactly as it
    did before.

    Same disposition as `_imported_def_pts`, which resolves to `None` for an
    `_AMBIGUOUS_FUNC_HOME` entry with the same reasoning written out; the
    authoritative refusal stays in `_func_qualifier`, which every `_func_csym`
    call — i.e. every call this compiler actually EMITS — runs anyway.
    """
    try:
        return _func_qualifier(gen, bare_name)
    except RuntimeError:
        return ''


def _locally_binds_name(gen, bare_name: str) -> bool:
    """Whether the module CURRENTLY being compiled itself defines or
    imports a free function named `bare_name` — i.e. tiers 1/2 of
    `_func_qualifier`'s three-tier lookup (this exact gen_module call's
    own top-level defs, its own lexical import-scope stack, and its own
    FromImportStmt scan), deliberately EXCLUDING tier 3
    (`_imported_func_home`, populated by scanning every sibling module
    in the whole-program transitive closure and shared by object
    identity across nested temp_gens).

    Needed for builtins whose bare name collides with an unrelated
    stdlib module's own same-named free function elsewhere in the
    transitive closure (e.g. `tokenize.py`'s own `def open(filename):`,
    `wave.py`'s `def open(f, mode=None):`) — a global `bare_name in
    self.func_return_types` check (populated by scanning ALL modules,
    not just this one) can't distinguish "some OTHER module defines
    this name" from "THIS module shadows the builtin", so a bare
    `open(path, mode)` call in a module that never touches `tokenize`
    at all was routed through the wrong arm (BUILTIN_VALUE_MAP's
    1-argument `mojo_open_file`, not `_lower_builtin_open`'s real
    2-argument handling) purely because some unrelated module
    elsewhere in the same whole-program build happens to define a
    function with the same bare name. See
    “CODEGEN_generator_function: Lib/symtable.py”'s `with open(path,
    'rb') as f:` repro (symtable.py imports tokenize transitively but
    never binds its `open`)."""
    if bare_name in getattr(gen, '_local_top_level_func_names', ()):
        return True
    # Typed views (`_as_list` / `_as_dict`), not the bare `getattr` word: the
    # self-hosted path indexes an untyped word through `mojo_word_subscript`,
    # which refuses a container it has not registered (TypeError: object is
    # not subscriptable, module_loader.py under stage2).
    scopes = _as_list(getattr(gen, '_import_scope_stack', None) or [])
    if scopes:
        # forward iteration (not `reversed(scopes)` — the self-hosted
        # backend has no `reversed(<list>)` lowering, emitting
        # mojo_unsupported_iter so the loop ran zero times): this is a
        # pure "is `bare_name` in ANY frame" membership test, order-
        # independent.
        for frame in scopes:
            if bare_name in frame:
                return True
    own_home = _as_dict(getattr(gen, '_own_imported_func_home', None) or {})
    if own_home and bare_name in own_home:
        return True
    return False


def _func_mangleable(gen, name: str) -> bool:
    """Whether a free function's C symbol is overload-mangled. True for a local
    user def (in _mangled_funcs) or an imported Mojo function (a concrete
    function export with a signature). False for entry points, struct types,
    and C stdlib symbols, whose names are fixed."""
    if (name in gen._NO_OVERLOAD_MANGLE
            or name in gen._extra_no_mangle
            or name in gen.struct_field_types):
        return False
    # An entry keyed by its OWN final C symbol (`funcs_shared.register_module_
    # member_value`: `helper_double_it_9f63a2`, recorded `csym == name`) is
    # already the mangled name. Mangling it again would double-qualify it, so
    # a call re-dispatched on that symbol emits exactly the extern the value
    # form and the import stubs name.
    _final = _as_dict(_as_dict(getattr(gen, 'imported_symbols', None)).get(name))
    if _final and _as_str(_final.get('csym')) == name:
        return False
    # A local user def is authoritative — mangle it even if it shares a name
    # with a libc symbol (e.g. `abs` overloaded in math vs complex: both rename
    # to mojo_abs and would otherwise collide at link).
    if name in gen._mangled_funcs:
        return True
    # An imported Mojo function whose home unit really defines it, even when
    # `imported_symbols` carries NO `signature`: the text scan cannot produce
    # one when the home source declares the name more than once (two
    # overloads), so the old test below called such a name UNMANGLED and every
    # reference was the bare, suffix-less symbol (the `(void)` extern
    # fallback this part's evidence shows for `std_bit_mask_splat`,
    # `std_memory_memory__free`, `std_memory_memory_unsafe_memset_zero`).
    # `_imported_def_pts` answers from the home module's own first non-generic
    # declaration — the same one this unit's definition pass emits as its
    # canonical overload — so the suffix now agrees with a definition that
    # exists.
    if _imported_def_pts(gen, name) is not None:
        return True
    if _imported_src_def_pts(gen, name) is not None:
        return True
    info = gen.imported_symbols.get(name)
    if info and 'signature' in info and _as_dict(info).get('kind') != 3:
        # A libc-NAMED imported wrapper must mangle too — but only on real
        # home evidence (a recorded defining module): `std.sys._libc`'s
        # `dup`/`dup2` (imported by `std/io/io.mojo`,
        # `std/testing/assert_aborts.mojo`) are DEFINED under their mangled
        # symbols in the home TU, so an importer that answered False here
        # emitted the unmangled `_safe_name` base (`mojo_dup`) — a symbol
        # nothing defines — against an extern pinned to libc `dup`, and
        # every exe linking the stdlib dylib aborted pre-main in dyld's
        # flat namespace. In a per-file TU the home-param tiers above are
        # unpopulated (no `_register_sym` snapshot ran), so this signature
        # tier is the evidence that survives; a signature naming no real
        # module proves no Mojo definition and keeps the plain libc name.
        if name in gen._LIBC_DECLARED:
            _home_mod = _idp_str(info, 'module')
            if not _home_mod or _home_mod == 'unknown':
                return False
        return True
    # A pure libc symbol (no recorded Mojo home definition and no imported
    # signature above) keeps its FIXED plain name.
    if name in gen._LIBC_DECLARED:
        return False
    return False


def _func_csym(gen, bare_name: str, def_pts: list | None = None) -> str:
    """The C symbol codegen gives a free function, recorded on `gen` so the
    export table can name the symbol the object actually defines.

    Every definition and call site asks this function for the name, so the
    record is the authoritative answer for each bare name in this module; see
    `_func_csym_impl` for how the name is built."""
    if def_pts is None:
        # An imported name whose home signature names a struct private to the
        # defining module was recorded with the definer's list when its import
        # entry was processed; every later name for it hashes that list.
        _hp = getattr(gen, '_home_private_pts_by_name', None)
        if _hp and bare_name in _hp:
            def_pts = _hp[bare_name]
    sym = _func_csym_impl(gen, bare_name, def_pts)
    rec = getattr(gen, '_func_csym_record', None)
    if rec is None:
        rec = {}
        gen._func_csym_record = rec
    rec.setdefault(bare_name, set()).add(sym)
    # Not when `bare_name` is already the symbol (a call site that resolved the
    # mangled name first asks again with it): that would erase the source name.
    if _as_str(sym) != _as_str(bare_name):
        gen._csym_bare[_as_str(sym)] = _as_str(bare_name)
    return sym


def _func_csym_impl(gen, bare_name: str, def_pts: list | None = None) -> str:
    """The C symbol for a free function: _safe_name + overload suffix when the
    function is a user/imported Mojo function eligible for mangling. Used at the
    definition, every forward declaration, and every call site so they agree.

    `def_pts` is the DEFINITION-side parameter ctype list (`_def_param_ctypes`)
    when this call is emitting a specific top-level FunctionDef. It exists for
    overloads: a module may define several same-named free functions, and each
    definition's suffix must hash ITS OWN signature rather than the one
    name-keyed registry slot. Call sites leave it None and resolve through the
    import/local tiers (`_overload_suffix`), or pick a concrete overload node
    and pass that node's ctypes (emit_calls._local_overload_call_symbol)."""
    # `from X import real_name as bare_name`: the DEFINING module compiled
    # `real_name` under ITS OWN bare (unaliased) name — an alias is purely a
    # local binding in the IMPORTING module, so this call site's mangled
    # symbol must be built from `real_name`, not the local alias, or it
    # disagrees with what the defining module's own compile actually
    # exports (e.g. `from b import add as plus` mangling to `b_plus_<hash>`
    # here while b.mojo's own standalone compile emits `b_add_<hash>` —
    # "implicit declaration"/undefined-symbol, not just a naming quirk).
    # `_as_dict` at BOTH levels: `gen.imported_symbols` is `dict[str, dict]`
    # but the self-hosted backend erases the OUTER field AND the nested
    # `.get()` value to int64_t, so `_imp_info.get('original_name')` and
    # `_safe_name(_orig)` stringified boxed pointers into decimal C
    # identifiers — the `#ifndef _Users_..._<addr>` re-export guards and
    # `extern <addr> <name>` decls, address-ordered / different every run.
    _imp_info = _as_dict(_as_dict(gen.imported_symbols).get(bare_name))
    _orig = _as_str(_as_dict(_imp_info).get('original_name')) if _imp_info else None
    # `_as_str` on the ternary: the phi'd `base` local came back typed
    # int64_t on the self-hosted path, so `f"{qualifier}_{base}"` below
    # emitted `mojo_str_from_int(base)` — the guard/decl name became a
    # decimal ADDRESS (`_Users_..._<addr>`, `extern <addr> <fn>`).
    if _orig and _orig != bare_name:
        base = _as_str(gimple_ctypes._safe_name(_orig))
    else:
        base = _as_str(gimple_ctypes._safe_name(bare_name))
    # Prevent forbidden C type names (e.g. int64_t) from being used as function symbols
    if base in frozenset({'int8_t', 'int16_t', 'int32_t', 'int64_t',
                          'uint8_t', 'uint16_t', 'uint32_t', 'uint64_t',
                          'intptr_t', 'uintptr_t', 'intmax_t', 'uintmax_t',
                          'size_t', 'ssize_t', 'ptrdiff_t', 'wchar_t', 'wint_t',
                          'time_t', 'suseconds_t', 'clock_t', 'off_t', 'socklen_t',
                          'pid_t', 'uid_t', 'gid_t', 'useconds_t', 'fd_set',
                          'sa_family_t', 'in_addr_t', 'in_port_t', 'sig_atomic_t'}):
        base = base + '_type'
    if not gen._func_mangleable(bare_name):
        return base
    qualifier = _as_str(gen._func_qualifier(bare_name))
    if qualifier:
        qualified_base = qualifier + '_' + base
    else:
        qualified_base = base
    if def_pts is not None:
        _suffix = _as_str(gen.overload_suffix_for(def_pts))
    else:
        _suffix = _as_str(gen._overload_suffix(bare_name))
    mangled = qualified_base + _suffix
    # Mirror the param/return types under the mangled key so _emit_call's
    # argument coercion and return typing (keyed by the emitted name) still
    # work — func_param_types/func_return_types are keyed by the bare name.
    # Plain assignment, NOT setdefault: `_func_csym` is called repeatedly
    # for the same function throughout compilation (every call site's
    # symbol resolution, every forward declaration), and the bare-name
    # entry it mirrors from is deliberately CORRECTED in place over time
    # by later passes (e.g. Pass 1.3e's "refresh return types now that
    # param inference is final", which re-infers an unannotated
    # function's return type once its real parameter shape is known and
    # overwrites func_return_types[bare_name] with the corrected value).
    # `setdefault` here meant whichever call happened to run FIRST froze
    # the mangled key at whatever the bare-name value was AT THAT MOMENT
    # — if that first call landed before Pass 1.3e's correction (e.g.
    # from a same-module caller compiled earlier in source order, which
    # resolves its own call site's symbol via this same method before
    # the callee itself has been fully return-type-inferred), the
    # mangled key stayed wrong FOREVER even after the bare key was
    # later fixed, since nothing ever re-mirrored it. `_emit_call`
    # looks up func_return_types BY THE MANGLED KEY (see its "Also
    # check func_return_types" mismatch-correction block) — a stale
    # mangled entry there overrides an otherwise-correct `ret_type`
    # with the wrong one, then emits the call's result straight into a
    # temp declared with that wrong type, with NO cast (an invalid,
    # uncaught type mismatch, since the whole point of that block is to
    # apply a cast when the two types differ — but it never even
    # considers that ITS OWN "authoritative" value might itself be
    # stale). Real: glob.py's `_join` (return type correctly inferred
    # 'char *' via Pass 1.3e) called from `_glob0` (compiled earlier in
    # source order) — `_func_csym('_join')` ran during `_glob0`'s OWN
    # compile before Pass 1.3e had corrected the bare key, freezing
    # `func_return_types['_join_abb124'] = 'int64_t'` permanently;
    # `_t8 = _join_abb124(_t5, _t7);` (a real char*-returning call
    # assigned into an int64_t temp with no cast) then failed
    # -Wint-conversion. Always re-mirroring the CURRENT value is strictly
    # more correct than freezing at first use — the whole reason
    # `func_return_types`/`func_param_types` get corrected after the
    # fact is that later passes have STRICTLY MORE information than
    # earlier ones, never less.
    if mangled != base:
        # Mirror from the SAME effective param types _overload_suffix just
        # used (this unit's own definition when it has one, the home
        # module's registration-time signature for an imported name —
        # BUG-2026-024 — shared registry otherwise — BUG-2026-019). All
        # three tiers MUST match _overload_suffix's exactly: this mirror is
        # what _emit_call keys its argument coercion by, so any disagreement
        # between the two halves emits call symbols whose suffix says one
        # module while the casts say another (the `(ComputerNetwork *)c`
        # argument at test_computer_mod.mojo's get_energy(c) call sites).
        _eff_pts = def_pts if def_pts is not None else _effective_param_types(gen, bare_name)
        if _eff_pts is not None:
            gen.func_param_types[mangled] = _eff_pts
        # The RETURN-type twin of `_effective_param_types` above, and the same
        # discipline for the same reason: read the DEFINING unit's answer, not
        # the shared bare-name slot. `func_return_types[bare_name]` cannot serve
        # a name two modules of this translation unit both define — it holds
        # whichever module's pass wrote last, so one of the two call sites is
        # typed by the other module's return type. Measured: offload.py's
        # `_mentions(...) -> bool` read `MojoList *` (elab_intu.py's
        # unannotated `_mentions`), so the call site's temp was declared
        # `MojoList *`, `mojo_list_len` was applied to a bool, and gcc failed
        # the whole self-host build with one -Wint-conversion. `qualifier` is
        # the same string this symbol's prefix was just built from, so the
        # entry consulted is by construction the one belonging to the
        # definition this call site actually emits a call to.
        #
        # Fallback stays the bare slot, so a name with no per-definition entry
        # (no unit in the closure defines it here — a dylib in link mode, whose
        # return type comes from `imported_symbols`) behaves exactly as before.
        #
        # A name this module defines SEVERAL times (an overload set) has no
        # single return type to mirror: the bare slot holds one overload's
        # answer, and writing it here put `void` (from `dummy() -> None`)
        # under the symbol of `dummy(x0, ..., x9) -> Float32` every time the
        # bare name was looked up, so that overload's prototype contradicted
        # its definition. Each overload's symbol gets its return type from
        # its own definition (`gen_func`) and from the call that resolved it
        # (`_local_overload_call_symbol`); nothing is mirrored for the set.
        _ov_set = (getattr(gen, '_local_def_overloads', None) or {}).get(bare_name)
        if _ov_set and len(_ov_set) >= 2:
            return mangled
        # The store is keyed by the DEFINER's name, which is `_orig` for an
        # imported alias (the same name the symbol base above was built from).
        _def_name = _orig if (_orig and _orig != bare_name) else bare_name
        _eff_ret = _home_def_return_type(gen, qualifier, _def_name)
        if _eff_ret is None and bare_name not in getattr(
                gen, '_local_top_level_func_names', ()):
            _eff_ret = _imported_src_def_return_type(gen, bare_name)
        if _eff_ret is None:
            _eff_ret = gen.func_return_types.get(bare_name)
        if _eff_ret is not None:
            gen.func_return_types[mangled] = _eff_ret
    return mangled


def _annotated_elem_ctype(gen, ann: str) -> str:
    """C type of a container element / variadic element annotation. The
    compile-time string types are REAL `char *` strings here, though the
    general resolver keeps them as opaque int64_t handles -- the same override
    a plain `p: StringSlice` parameter gets (funcs_shared, param ctype)."""
    if ann in ('StaticString', 'StringLiteral', 'StringRef', 'StringSlice'):
        return 'char *'
    return gen._resolve_type(ann)


def _seed_annotated_param_elem_types(gen, node) -> None:
    """Seed what a param's own declared annotation says about its contents.

    Shared by gen_func and _gen_struct_method, so a method's params get the
    same seed a free function's do. Two things are seeded, both straight from
    the annotation (the same static-truth seed struct fields already get; see
    gimple_module_gen.py's `list[tuple[T, T]]` field block):

    * the element type of a container param (`list[tuple[str, str]]`,
      `dict[str, list[str]]`, `Span[Tuple[A, B], _]`), so loop/unpack vars and
      `xs[i]` are not boxed int64_t inside the body;
    * a `Tuple[...]` param's by-value struct, registered in struct_field_types.
      The param pass resolves the ctype but does not register the struct, so
      `t[0]` on a Tuple param missed the member-access fast path and
      dereferenced the struct value (`invalid type argument of unary '*'`).
    """
    for pname, ptype in node.params:
        if ptype is None or not isinstance(ptype, str):
            continue
        bare = pname.lstrip('*')
        if pname.startswith('*'):
            # `*parts: T` arrives as ONE MojoList * whose elements are T, the
            # same contract a `list[T]` parameter gets. (`**kw` is a dict and
            # keeps its own handling.)
            if not pname.startswith('**'):
                _vc = _annotated_elem_ctype(gen, ptype.strip())
                # A fixed-width integer dtype seeds too, though it resolves
                # to the word `int64_t`: without the record the subscript
                # falls to the untyped boxed read (dyn-marked) and every
                # arithmetic consumer pays the bignum helper even under the
                # annotation's contract -- `inp[i]` for `inp: List[Int64]`
                # measured 12x the u64 spelling's cost in rustbench's
                # index_sum. The annotation is the same trust the float /
                # string seeds below already take.
                if _vc and (not gimple_ctypes.TypeLattice.is_word(_vc)
                        or ptype.strip() in gex._FW_INT_DTYPE_ANN):
                    gen._elem_types.setdefault(bare, _vc)
            continue
        _pa = ptype.strip()
        _pbase = _pa.split('[', 1)[0].strip()
        if _pbase in ('Tuple', 'tuple') and '[' in _pa:
            gen._ensure_tuple_struct(_pa)
        if _pbase not in ('list', 'List', 'set', 'Set', 'frozenset', 'dict', 'Dict', 'Span', 'Array', 'FixedSizeArray') or '[' not in _pa:
            continue
        _pin = gimple_ctypes._split_top_level_commas(
            _pa[_pa.index('[') + 1:_pa.rindex(']')].strip())
        if _pbase in ('dict', 'Dict'):
            if len(_pin) != 2:
                continue
            _vann = _pin[1].strip()
            _vc = gen._resolve_type(_vann)
            if _vc and not gimple_ctypes.TypeLattice.is_word(_vc):
                gen._dict_val_types.setdefault(bare, _vc)
            _vbase = _vann.split('[', 1)[0].strip()
            if _vbase in ('list', 'List', 'set', 'Set', 'frozenset') and '[' in _vann:
                _ei = gimple_ctypes._split_top_level_commas(
                    _vann[_vann.index('[') + 1:_vann.rindex(']')].strip())
                if len(_ei) == 1 and _ei[0].strip():
                    _ec = gen._resolve_type(_ei[0].strip())
                    if _ec and not gimple_ctypes.TypeLattice.is_word(_ec):
                        gen._dict_nested_val_types.setdefault(bare, _ec)
            continue
        # `Span[T, origin]` carries an origin parameter after the element
        # type, so its element is the FIRST bracket argument; List/Set take
        # exactly one. Without this a `Span[Tuple[A, B], _]` parameter had no
        # element type seeded, and `tuples[i][0]` read the element as a raw
        # char* (the `_mojo_at_int64_t` / `*` errors in python.mojo's
        # Python.dict(tuples: Span[Tuple[...], _]) body, which only became
        # visible once that overload's signature was correct).
        # `Array[T, N]` and `FixedSizeArray[T, N]` carry the count SECOND, so
        # they take their element from the first bracket argument too. Without
        # this their two-arg bracket fails the `len(_pin) != 1` gate below and
        # the parameter's element type was never seeded.
        if _pbase in ('Span', 'Array', 'FixedSizeArray'):
            if not _pin or not _pin[0].strip():
                continue
            _pin = [_pin[0]]
        if len(_pin) != 1 or not _pin[0].strip():
            continue
        _eann = _pin[0].strip()
        _ebase = _eann.split('[', 1)[0].strip()
        if _ebase in ('tuple', 'Tuple') and '[' in _eann:
            _slots = gimple_ctypes._split_top_level_commas(
                _eann[_eann.index('[') + 1:_eann.rindex(']')].strip())
            _sc = None
            _same = True
            for _sl in _slots:
                _sl = _sl.strip()
                if not _sl:
                    continue
                _t = gen._resolve_type(_sl)
                if _sc is None:
                    _sc = _t
                elif _t != _sc:
                    _same = False
                    break
            if _same and _sc and not gimple_ctypes.TypeLattice.is_word(_sc):
                gen._elem_types.setdefault(bare, 'MojoList *')
                gen._nested_elem_types.setdefault(bare, _sc)
        else:
            _ec = _annotated_elem_ctype(gen, _eann)
            if gimple_ctypes.TypeLattice.is_c_float(_ec):
                # `Float32` elements of a container are stored as C `double`
                # (the Array/FixedSizeArray constructor arm does the same:
                # `MojoList`'s float elements are doubles — emit_calls.py
                # `_elem_ct == 'float' -> 'double'`). Without this a
                # param-seeded element stayed `float`, so `a[0]` read
                # `mojo_list_get_float` and `Span(a)` read `_mojo_at_float`,
                # while the same value built by a constructor read
                # `mojo_list_get_double`/`_mojo_at_double`.
                _ec = 'double'
            # Fixed-width integer dtypes seed even though they resolve to
            # the word `int64_t` (see the variadic arm above): the record
            # is what routes `xs[i]` to the checked int accessor instead
            # of the untyped boxed read. A plain `Int`/`int` element does
            # NOT seed -- unbounded elements may be 'I' boxes whose raw
            # word the checked accessor would hand back as if it were the
            # integer.
            if _ec and (not gimple_ctypes.TypeLattice.is_word(_ec)
                    or _eann in gex._FW_INT_DTYPE_ANN):
                gen._elem_types.setdefault(bare, _ec)


def imported_main_symbol(gen, raw_name: str) -> str:
    """The C symbol to CALL for an imported function whose real name is `main`.

    `gen_func` emits an imported module's `main` under `_<module>_main`, while
    `_func_csym` pins `main` unmangled (`_NO_OVERLOAD_MANGLE`), so a call site
    emitted a bare `main (…)` nothing declares: `from helper import main;
    main(7)` -> `implicit declaration of function 'main'`. Returns '' for
    every other name, and for an ALIAS TO main (`from X import Y as main`),
    whose `original_name` is not 'main' and which keeps the
    `_unresolved_import_main` rule.
    """
    if _as_str(raw_name) != 'main':
        return ''
    _rec = _as_dict(_as_dict(getattr(gen, 'imported_symbols', None)).get('main'))
    if not _rec:
        return ''
    _orig = _as_str(_rec.get('original_name'))
    _mod = _as_str(_rec.get('module'))
    # A call-site-registered entry carries no `original_name`; keyed under
    # `main` that is the real name (an ALIAS to main records its own source
    # name here and is excluded below).
    if (_orig == 'main' or not _orig) and _mod:
        return _module_main_symbol(_mod)
    return ''


def _module_main_symbol(module_name: str) -> str:
    """The C symbol a LIBRARY module's `def main` is emitted under.

    `gen_func` renames an imported module's `main` to `_<module>_main` (and the
    root's, with entry points, to `_gimple_main`) so it cannot collide with the
    C entry point. `main` is pinned in `_NO_OVERLOAD_MANGLE`, so `_func_csym`
    cannot express this rule and a CALL site emitted a bare `main (…)` that
    nothing declares — measured: `from helper import main; main(7)` →
    `implicit declaration of function 'main'`. Both halves ask THIS function.

    The module spelling goes through `module_qualifier` — the one sanitization
    every cross-module registry uses — so a dotted name and its relative form
    agree (`cpython.__main__` → `cpython___main__`).
    """
    _m = _as_str(module_name)
    if not _m:
        return '_lib_main'
    from mojo.middle.module_shared import module_qualifier
    return f"_{module_qualifier(_m)}_main"


def _mark_float_ret_word_param(gen, pname: str, bare: str, safe_bare: str, ctype: str) -> None:
    """The float/word boundary mark for ONE parameter of a function or method
    whose C return type is a raw `double`.

    `/` (and every other true-division / float op) makes such a return a
    `double` whatever the evidence says, while an unannotated parameter that
    ESCAPES AS A VALUE stays an int64_t word (`exact.open_params` for
    `value_fns`) — the fnptr call convention passes words. The word a value
    call hands that parameter is then a double BOX (the word ABI carries a
    float as its box; see `mojo_box_double`), so every body read must dispatch
    on the box: a bare `(double)` cast of the word reads the box's ADDRESS
    (`def half(x): return x / 2` called through a value printed 2186332472.0
    for 1.5 — the float-function-called-through-a-value bug).

    The method twin (`_gen_struct_method`) and the free-function body
    (`gen_func`) both call this, so a bound method's forwarded call
    (`apply(b.m, 3.0)`, the bound-method double-forwarding bug)
    gets the same read as a free function's. The CALLER's half of the same
    contract is `emit_infra.float_ret_word_param`, asked by
    `_box_float_call_args`: a `double` argument to one of these word
    parameters travels as its box (`mojo_box_from_double`) instead of being
    cast to the slot, where its bits truncated to the integer they happen to
    name (`sorted(xs, key=neg)` keyed every element on `(int64_t)0.9 == 0`).
    A plain integer word still passes unboxed and still promotes
    (`mojo_box_double` answers a non-box as its own value).

    Marked under every spelling a read can arrive as — the bare name, the
    safe C name, and the by-reference-capture C name — exactly as the
    `_reset_func` param marks do (the bigint arm there is the same shape:
    boxed, NOT tagged, NOT dyn)."""
    if pname.startswith('*') or not ginf.float_ret_word_param(
            getattr(gen, 'func_ret_type', '') or '', ctype):
        return
    gen._word_mark_boxed(bare)
    if safe_bare != bare:
        gen._word_mark_boxed(safe_bare)
    try:
        _mcb = _as_str(gen._cname(bare))
    except Exception:
        _mcb = ''
    if _mcb and _mcb != bare:
        gen._word_mark_boxed(_mcb)
    if bare in gen._mut_boxed_param_c:
        gen._word_mark_boxed(_as_str(gen._mut_boxed_param_c[bare]))


def gen_func(gen, node: gimple_ctypes.FunctionDef) -> str:
    # A COROUTINE BODY is lowered by a dedicated pass whose body model is
    # scalar-only, so the lambda beta-reduction must not inline a capturing
    # lambda's body into it — see `_reset_func`'s own comment for the exact
    # miscompile (a captured `char *` collapsed to int64_t) and coro.py's
    # `_mojo_coro_body` marker for why the two is_generator/is_async flags
    # cannot be used to detect this. Read off the node rather than inferred
    # from the name: `*_body` is a legal user function name.
    _is_coro_body = bool(getattr(node, '_mojo_coro_body', False))
    gen._cur_func_is_coro = _is_coro_body
    gen._reset_func(node.body, node.params,
                    allow_lambda_reduction=not _is_coro_body,
                    param_defaults=getattr(node, 'param_defaults', None),
                    default_none_params=ginf.param_default_none_names(
                        gen, node, _as_str(node.name)),
                    none_default_params=(
                        ginf.param_none_default_word_names(
                            gen, node, _as_str(node.name))
                        # Item 4 of the dict-read-of-zero-is-None remainder:
                        # an annotated SCALAR parameter whose body asks a
                        # None question -- the call sites can hand it the
                        # shared None BOX whatever its annotation says, so
                        # the body's identity test must ask the box's kind
                        # and the proven-int fold must stay silent for it.
                        | ginf.param_none_box_question_params(gen, node)),
                    mixed_field_params=ginf.param_mixed_field_names(
                        gen, _as_str(node.name)),
                    bigint_params=ginf.param_bigint_names(
                        gen, _as_str(node.name)))
    # Per-FUNCTION record of which locals hold a beta-reducible
    # capturing lambda (see mojo/middle/lambdareduce). Cleared here,
    # at a real per-function entry point, rather than in `_reset_func`
    # — a lifted closure resets too, and clearing there would wipe the
    # enclosing function's entries mid-body.
    gen._inlined_lambdas = {}
    # This function's higher-order parameters whose default names a
    # compiled generator of this compile, so a call through one can be
    # typed and driven like a direct generator call. An ordinary function
    # answers from its own `param_defaults` (the parser records defaults
    # for keyword-only parameters too, in the same dict); an A3
    # stack-switch BODY answers from `_coro_body_callable_param_apis`,
    # because `_lower_one` moved every source parameter into a
    # `var p = __mojo_gen_arg(...)` local and the body therefore carries
    # none of the source's `param_defaults` — see
    # `mojo.middle.coro.register`'s second pass for where that map is
    # filled, and `calls_shared._callable_param_generator_apis` for what
    # the resulting typing is and is allowed to assume.
    if _is_coro_body:
        gen._callable_param_gen_api = dict(
            (getattr(gen, '_coro_body_callable_param_apis', None) or {})
            .get(node.name, {}))
        # A coroutine body carries the FACT (`_mojo_coro_callable_param_fns`,
        # attached by `coro._mark_coro_callable_param_fns`) rather than the
        # answer, because `register` is an AST pre-pass that runs before any
        # module-level function's `func_return_types` entry exists. Resolved
        # here, where it does exist -- see that function's docstring.
        gen._callable_param_ret_types = {}
        for _cpt_pn, _cpt_fn in (getattr(node, '_mojo_coro_callable_param_fns', None) or {}).items():
            _cpt_rt = gen.func_return_types.get(_as_str(_cpt_fn))
            if _cpt_rt and not gimple_ctypes.TypeLattice.is_void(_cpt_rt):
                gen._callable_param_ret_types[_as_str(_cpt_pn)] = _cpt_rt
    else:
        gen._callable_param_gen_api = gen._callable_param_generator_apis_of(node)
        gen._callable_param_ret_types = gen._callable_param_ret_types_of(node)
    # BUG-2026-016's allow-list: locals whose DECLARATION carries an
    # explicit NUMERIC/boolean annotation (`hin_id: UInt64 = 0`). Such a
    # variable can never legitimately hold a pointer, so when one is
    # passed to a pointer-to-scalar parameter it must mean out-param
    # aliasing -- take its address. The complement is exactly why this
    # allow-list exists: UNANNOTATED locals initialized from
    # pointer-returning calls (`var ptr = data.unsafe_ptr()`,
    # std/hashlib/_ahash.mojo; `var mbar = stack_allocation[...]`,
    # gpu/elementwise.mojo) routinely hold REAL addresses in int64_t
    # storage, and auto-addressing those corrupts the call (confirmed:
    # both stdlib modules regressed to GCC errors without this gate).
    gen._scalar_annotated_locals = set()
    for _dn in gimple_exprtypes._walk_ast(node.body):
        if isinstance(_dn, gimple_ctypes.VarDecl) and getattr(_dn, 'type_ann', None):
            if gimple_ctypes.is_scalar_annotation(str(_dn.type_ann).strip()):
                gen._scalar_annotated_locals.add(_dn.name)
        elif (isinstance(_dn, gimple_ctypes.AssignStmt) and isinstance(_dn.target, gimple_ctypes.IdentExpr)
                and getattr(_dn, 'type_ann', None)):
            if gimple_ctypes.is_scalar_annotation(str(_dn.type_ann).strip()):
                gen._scalar_annotated_locals.add(_dn.target.name)
    # Register generator-body local variables for unannotated generator params
    # as potentially may_be_box, so that `flag is None` (and similar) comparisons
    # in the body correctly use mojo_word_is_none instead of comparing with 0.
    # _lower_one moved every source parameter into a `var p = __mojo_gen_arg(...)` local,
    # and the body therefore carries these locals without any of the source's
    # param_defaults -- they must be recorded here so that lowering of `is None`
    # comparisons can treat them as may-be-boxed values.
    if _is_coro_body:
        _gen_body_unannotated = set()
        for _dn in gimple_exprtypes._walk_ast(node.body):
            if (isinstance(_dn, gimple_ctypes.VarDecl)
                    and _ann_absent(_dn.type_ann)
                    and isinstance(_dn.value, gimple_ctypes.CallExpr)
                    and isinstance(_dn.value.func, gimple_ctypes.IdentExpr)
                    and _as_str(_dn.value.func.name) == '__mojo_gen_arg'):
                _gen_body_unannotated.add(_as_str(_dn.name))
        gen._cur_untyped_params.update(_gen_body_unannotated)
    # Per-lexical-scope import tracking: this function body is its own
    # scope — push a fresh frame and pre-record every `from X import ...`
    # directly in the body so a bare-name call site resolves to the module
    # its lexically-closest import bound it to, even during the pre-passes
    # below (return-type inference etc.) that run before the body's
    # statements are generated one-by-one. Popped right before the return;
    # a raise abandons the whole compile and this GimpleGen instance, so
    # there is nothing to leak on the exception path.
    _func_scope = gen._push_import_scope()
    gen._collect_body_import_bindings(node.body, _func_scope)
    # Set module context for global field access
    gen._current_module_ctx = gen.module_name if len(gen.module_name) > 0 else "root"
    gen.current_func_name = node.name
    gen._current_func_node = node    # A module-level function is not a method: clear the struct a previous
    # METHOD body left behind (the method path sets it and never resets it).
    # A stale name made a local called `cls` here take the classmethod arm of
    # `_lower_MemberExpr`, lowering `cls.methods` to a dynamic
    # `mojo_class_getattr` word, which then reached `mojo_dict_get_int` as an
    # int ("makes pointer from integer") in myinterpreter's `__iter__` lookup.
    gen._current_struct_name = ""
    # Which of THIS function's parameters are annotated `bool` — see
    # `gimple_exprtypes.record_bool_params`. Recorded here because this is the
    # one place the annotation text and the emitted function name are both in
    # hand, and `is_python_bool_expr` reads it back while the body is lowered.
    gimple_exprtypes.record_bool_params(gen, node)

    # Seed param types into var_types BEFORE return-type inference so
    # _quick_type can resolve param names during the pre-pass. Unannotated
    # params use the inferred type (incl. cross-call scalar contract, e.g. a
    # double param), not the int64_t default, so return inference is right.
    #
    # Plain `for pname, ptype in node.params:` — NOT indexed access
    # (`node.params[_pi][0]`). That double-subscript form was tried here
    # and is itself broken on the self-hosted path: it comes back with a
    # working `==`/`.startswith()` but a BROKEN `len()` (reported 0 for a
    # real 1-char string) and every `in`/`.get()` dict lookup against it
    # misses, even though a plain for-loop unpack over the exact same
    # `list[tuple[str, str]]` hashes correctly. Confirmed via
    # unescape_c.py's `s` parameter: with indexed access, `_infer_param_
    # types`'s correctly-computed `{'s': 'char *'}` entry existed in
    # `gen._inferred_param_types['unescape_c']` but `.get(pname)` here
    # still missed it and fell through to the int64_t default; switching
    # this loop back to a plain unpack fixed it. Do not "index-ify" this
    # loop, or any other `for name, type in <FunctionDef>.params:` loop —
    # only tuple-of-tuples built ad hoc at runtime (e.g.
    # analyze_param_usage's `==`/`+` operand scans) need the indexed fix.
    for pname, ptype in node.params:
        bare = pname.lstrip('*')
        if pname.startswith('*'):
            ctype = 'MojoList *'
        else:
            # The functioning signature's own resolver, not a second direct
            # `_resolve_type`: an annotated parameter whose body contradicts
            # the annotation is the tagged `int64_t` word (`_param_ctype`),
            # and return inference must see that same type or the body's
            # `return selected` is typed by the annotation the body disproves.
            ctype = gen._param_ctype(pname, ptype, node)
        _var_put(gen, bare, ctype)
        # Register in _actual_types so _get_actual_type resolves the real
        # type for for-loop iterables and other dispatch paths.
        if not gimple_ctypes.TypeLattice.is_word(ctype):
            gen._actual_types[bare] = ctype
        # Record the semantic struct identity of a known-struct param so
        # member access can cast through the right struct pointer even
        # when the ABI boxed the param to a generic scalar (see
        # _param_struct_name / _lower_MemberExpr).
        pst = gen._param_struct_name(ptype)
        if pst:
            gen._param_struct_types[bare] = pst

    _seed_annotated_param_elem_types(gen, node)

    # Seed the cross-call element-type contract for container params, so
    # param[i][j] reads the inner element with the right getter and return
    # inference sees the real scalar (must precede return-type inference).
    # (Iterate keys + index, not `for k, (e, ne) in .items()`: a nested tuple
    # for-target over .items() isn't lowered correctly when self-compiled.)
    # `_pe` is typed `dict` and its key is a fresh `_as_str` name: untyped, and
    # with the loop key reusing the earlier `bare` (a str), `_pe[bare]` was
    # lowered as a LIST read of a dict and the stage2 binary segfaulted here for
    # any function that has a parameter-element record.
    _pe: dict = getattr(gen, '_param_elem_types', {}).get(node.name, {})
    for _pe_key in _pe:
        _pe_bare = _as_str(_pe_key)
        # `_pe[bare]` is a 2-tuple; `e, ne = _pe[bare]` boxes both slots
        # on the self-hosted path, so `_elem_types[bare]` got a garbage
        # ctype string and `_declare_var`'s `mojo_str_cat` ran `strlen()`
        # on it — a hard segfault on the single-TU `--dump myinterpreter.py`.
        _pe_v = _pe[_pe_bare]
        e = _as_str(_pe_v[0])
        ne = _as_str(_pe_v[1])
        if e:
            _elem_put(gen, _pe_bare, e)
            if ne:
                gen._nested_elem_types[_pe_bare] = ne
    # The CONTAINER-KIND half of that contract, and the reason it has to be
    # seeded here rather than left to `param_binding_ctype`: a stack-switch
    # generator body receives every source parameter as an `int64_t` ABI word
    # (`var p = __mojo_gen_arg(...)`), so the declared C type of a container
    # parameter is ALWAYS the box. `param_binding_ctype` can rewrite an
    # ordinary function's declaration and declaration+definition agree; a
    # generator body's declaration is fixed by the ABI and cannot.
    #
    # ONLY `MojoDict *` is seeded, deliberately. A dict's KIND is what makes
    # `sorted(d)` sort string keys and `d[k]` a dict read at all; without it
    # both fell to the int64_t path (the doc's `texts[p]` lowered as
    # `mojo_list_get_int((MojoList *)texts, ...)`). A LIST's kind, by
    # contrast, is not seeded: its element type already rides in
    # `_elem_types` (the contract above), and forcing `_actual_types` to
    # `MojoList *` changed the `enumerate` lowering from the kind-aware boxed
    # read to `mojo_list_get_int`, so a float list param printed its raw IEEE
    # bits (`generator_enumerate_float_element_*`). `_lower_builtin_sorted`
    # takes the element type directly instead (see its own note).
    # `_reset_func` has just emptied `_actual_types`, so each entry here is
    # this function's own evidence.
    _pct: dict = getattr(gen, '_param_container_types', {}).get(node.name, {})
    for _pct_key in _pct:
        _pct_bare = _as_str(_pct_key)
        _pct_t = _as_str(_pct[_pct_bare])
        if gimple_ctypes.TypeLattice.is_dict(_pct_t):
            gen._actual_types[_pct_bare] = _pct_t
    # ...and the dict-VALUE half of the same contract, for the same reason and
    # beside it. A dict parameter has no binding site inside the callee, so
    # without this every `d[k]` / `d.items()` in the body fell to the
    # `int64_t` default and read a `char *` slot through `mojo_dict_get_int` --
    # the stored pointer's own bits, printed as a decimal, exit 0 (measured:
    # `f({"x": "1"})` printed an address where CPython prints `1`, while the
    # same call with the literal bound to a local first was already correct).
    # ...and the kind-MIXED list-of-lists params: their inner lists disagree
    # on kind across call sites, so the loops over them must not trust the
    # joined (int64_t) answer. See module_gen's _record_param_elem.
    _pmx = getattr(gen, '_param_nested_mixed', {}).get(node.name, ())
    for _pmx_bare in _pmx:
        gen._nested_mixed_names.add(_as_str(_pmx_bare))
    _pem = getattr(gen, '_param_elem_mixed', {}).get(node.name, ())
    for _pem_bare in _pem:
        gen._word_mark_slot_kinds(_as_str(_pem_bare))
    _pdv: dict = getattr(gen, '_param_dict_val_types', {}).get(node.name, {})
    for _pdv_key in _pdv:
        _pdv_bare = _as_str(_pdv_key)
        # '' is the conflicting-call-sites marker (see _record_param_dict_val),
        # and an unseeded slot is already the `int64_t` default, so both are
        # no-ops here -- deliberately, rather than seeding a lie.
        _pdv_v = _as_str(_pdv[_pdv_bare])
        if _pdv_v:
            gen._dict_val_types[_pdv_bare] = _pdv_v
    # Seed local container element types too, so return inference can see
    # through nested subscripts on locals (e.g. `return bodies[0][0]` where
    # bodies is a local list-of-double-lists). Lowering re-derives the same.
    _loc_elem, _loc_nested, _loc_dict_val = gen._scan_container_elems(node.body)
    for v in _loc_elem:
        gen._elem_types.setdefault(_as_str(v), _as_str(_loc_elem[v]))
    for v in _loc_nested:
        gen._nested_elem_types.setdefault(_as_str(v), _as_str(_loc_nested[v]))
    for v in _loc_dict_val:
        gen._dict_val_types.setdefault(_as_str(v), _as_str(_loc_dict_val[v]))

    # Determine return type: annotation takes priority; infer if absent.
    if node.return_type:
        # The SAME body-sensitive decision the struct-method definition
        # pass makes below (`_gen_struct_method`); one routine for both
        # (annotated_return_ctype, the GIR type solver precision fix, 4.4).
        ret_type = annotated_return_ctype(gen, node)
    else:
        # Seed any local holding a closure VALUE (`var f = inner`) so
        # `return f` infers the closure's real MojoBoundMethod*/void*
        # shape instead of the int64_t default (which would make a
        # capturing-closure return box the env+fnptr bundle as a bare
        # scalar, corrupting the later call). Seeded temporarily: the
        # body's own VarDecl statements re-declare their locals.
        _closure_locals = gen._closure_value_locals(node.body)
        if _closure_locals:
            _saved_vt_rt = gen.var_types
            gen.var_types = dict(_saved_vt_rt)
            for _cln, _clt in _closure_locals.items():
                if _cln not in gen.var_types:
                    _var_put(gen, _cln, _clt)
            ret_type = gen._infer_return_type(node.body, node)
            gen.var_types = _saved_vt_rt
        else:
            ret_type = gen._infer_return_type(node.body, node)
        # Special case: main() should return int, not void
        if node.name == 'main' and gimple_ctypes.TypeLattice.is_void(ret_type):
            ret_type = 'int64_t'

    # The definer's answer, made effective first: a frozen early answer (the
    # solver decided this return type for an importer) wins over the measured one.
    ret_type = _record_home_def_return_type(gen, node, node.name, ret_type)
    _shadow_check(gen, node.name, ret_type)
    gen.func_ret_type = ret_type
    gen.current_func_ret_ann = (
        node.return_type if isinstance(node.return_type, str) else '')
    # Sync so forward declarations (Phase 2b) match Phase 2a inference
    gen.func_return_types[node.name] = ret_type
    # ...and so does every CALL SITE of this definition, which reaches this
    # function's answer through `_home_def_return_type` rather than through
    # the bare slot above. `gen_func` is the DEFINITION-side writer and the
    # most authoritative one there is — it has the real emitted body, and the
    # annotation when there is one — so its answer has to be the one a call
    # site uses, in preference to whatever any inference pass guessed.
    #
    # It is also the writer that made the collision observable in the first
    # place: definitions emit in source order, so a definition late in a file
    # lands in the shared slot AFTER a sibling module's inference passes had
    # put theirs there, and any bare reader in between sees whichever ran last
    # rather than whichever it means. Real: `offload._mentions`'s call site
    # (generated line 885606) precedes its own definition (885849), so the
    # definition's own answer was not in the slot yet and the call site read
    # elab_intu's `MojoList *`.
    # Run layout solver for struct locals
    solver = gimple_solvers.LayoutSolver(gen.struct_field_types)
    gen._struct_layout = solver.solve(node.params, node.body)

    # Which parameters a nested closure captures BY REFERENCE has to be
    # known BEFORE `param_strs` is built: such a parameter is declared
    # under a second C name so the heap box can carry the source-level
    # one. See _plan_mut_captured_params.
    gen._plan_mut_captured_params(node, node.name)

    param_strs = []
    has_varargs = gimple_ctypes._params_have_vararg(node.params)
    seen_varargs = False
    # The `*args` parameter's bare names, so the body's prologue can mark its
    # packed list as a TUPLE (see the prologue comment below).
    _vararg_bare: list = []
    # A function whose C return type is a raw `double` sits on the
    # float/word boundary: `/` (and every other true-division / float op)
    # makes the return a `double` whatever the evidence says, while an
    # unannotated parameter that ESCAPES AS A VALUE stays an int64_t word
    # (`exact.open_params` for `value_fns` — the fnptr call convention
    # passes words). The word a value call hands such a parameter is then
    # a double BOX (the word ABI carries a float as its box; see
    # `mojo_box_double`), and the body's float arithmetic must read it with
    # `mojo_box_double` — a bare `(double)` cast of the word reads the box's
    # ADDRESS (`def half(x): return x / 2` called through a value printed
    # 2186332472.0 for 1.5 — the float-function-called-through-a-value bug).
    # Marking every
    # word parameter may-be-box makes the arithmetic tail
    # (`_lower_binary`'s float arm) and every other box-dispatching reader
    # answer over the box; a plain integer word still promotes
    # (`mojo_box_double` answers a non-box as its own value), so the direct
    # call — which passes the truncated plain word — is unaffected.
    # Plain `for pname, ptype in node.params:` — NOT indexed. Unlike a
    # tuple-of-tuples built ad hoc at runtime (see analyze_param_usage's
    # `==`/`+` operand scans), a for-loop unpack over `node.params`
    # itself (a real, statically-typed `list[tuple[str, str]]` dataclass
    # field) lowers correctly on the self-hosted path — CONFIRMED by
    # direct comparison: `node.params[_pi][0]` (double subscript) came
    # back with a working `==`/`.startswith()` but a BROKEN `len()`
    # (reported 0 for a real 1-char string) and dict-membership lookups
    # against it always missed, while the plain unpack's `pname` had a
    # correct `len()` and dict lookups worked. Do not "fix" this shape
    # to indexed access — that conversion is what's actually broken here.
    for pname, ptype in node.params:
        bare = pname.lstrip('*')
        if pname.startswith('**'):
            # **kwargs: a real MojoDict* parameter (the forwarding pattern; the
            # caller passes the dict directly since the parser flattens **spreads)
            _var_put(gen, bare, 'MojoDict *')
            param_strs.append(f"MojoDict * {bare}")
            continue
        if pname.startswith('*'):
            if seen_varargs:
                continue  # only one MojoList* for all *args
            seen_varargs = True
            ctype = 'MojoList *'
            _vararg_bare.append(bare)
        else:
            ctype = gen._param_ctype(pname, ptype, node)
        # A callable-valued parameter is typed `std::function<...>` for C++
        # coroutine units, but a C-emitted function spells it as the runtime's
        # boxed word. `emit_funcs` writes C/GIMPLE output, so keep the C form
        # in the signature, stored param types and the body's var type.
        ctype = gimple_ctypes.c_client_callable_ctype(ctype)
        safe_bare = gen._param_safe_name(bare)
        _var_put(gen, bare, ctype)
        if safe_bare != bare:
            _var_put(gen, safe_bare, ctype)
            gen._c_names[bare] = safe_bare
        # The float/word boundary mark (see `_mark_word_params` above): this
        # parameter's slot is an int64_t word of a double-returning function,
        # so a value call hands it a double BOX and every body read must
        # dispatch on the box. Marked under every spelling a read can arrive
        # as — the bare name, the safe C name, and the by-reference-capture
        # C name — exactly as the `_reset_func` param marks do (the bigint
        # arm there is the same shape: boxed, NOT tagged, NOT dyn).
        _mark_float_ret_word_param(gen, pname, bare, safe_bare, ctype)
        # A parameter some nested closure captures BY REFERENCE is declared
        # under a SECOND C name: the heap box (`_boxed_mut_locals`, seeded
        # from `_plan_mut_captured_params`) has to carry the source-level
        # name, because every read/write of it, and the env-field store
        # that hands it to the closure, resolve through `_cname(bare)`.
        param_strs.append(
            f"{ctype} {gen._mut_boxed_param_c[bare]}"
            if bare in gen._mut_boxed_param_c else f"{ctype} {safe_bare}")

    # A param typed `MojoGenerator *` by the cross-call generator-value
    # contract (Pass 1.3f-gen) needs its generator's base/value_ctype
    # extern "C" api recoverable inside the body (`for x in g:` /
    # `next(g)`), but `_generator_var_api` is only populated at
    # construction/assignment sites (see its docstring) and a param
    # crossing a call boundary has no entry of its own. Seed it from the
    # provenance recorded at the call site — the value flows
    # `counter(3)` → `g` (in the caller) → `consume(g)` → this param.
    # Keyed by the param's C name, which is what `_lower_IdentExpr`
    # yields as the lowered value (so `_gen_for_iter`/`next` lookups
    # find it). See bugs/CODEGEN_compiled_generator_not_first_class_
    # value.md.
    # Annotated: a `.get` on an unannotated mapping read off the (untyped) `gen` dispatched
    # as an arbitrary object method compiled, so no parameter ever got its generator api.
    _pg_apis: dict = gen._param_generator_api.get(node.name, {})
    for _pp, _pt in node.params:
        _pb = _pp.lstrip('*')
        if _pp.startswith('*'):
            continue
        _gf = _pg_apis.get(_pb)
        if _gf is not None and gimple_ctypes.TypeLattice.is_generator(gimple_ctypes._var_of(gen, _pb)):
            _api24 = gen._generator_api.get(_gf)
            if _api24 is not None:
                gen._generator_var_api[gen._cname(_pb)] = _api24
                # A parameter crossed a call boundary: the caller holds the
                # value and may drain it again after this body returns, so
                # a drain here must not destroy it (see
                # _generator_value_owned).
                gen._generator_value_owned[gen._cname(_pb)] = False

    params_str = ', '.join(param_strs) if param_strs else 'void'
    # Record that this function takes varargs so call sites can pack args
    if has_varargs:
        gen.func_param_types[node.name] = [
            gimple_ctypes.c_client_callable_ctype(t)
            for t in gen._signature_ctypes(node.params, node)
        ]
        gen._note_vararg_trailing_param_types(node)
    # The emit is the authority for the shared signature store: commit the
    # exact param types this definition's symbol/prototype were built from,
    # BEFORE the symbol is resolved, so the def's own suffix (tier 1) and
    # every importer's tier-2 hash agree by construction (see
    # _commit_home_def_pts). The returned list is THIS node's signature, and
    # it — not the name-keyed registry — picks this definition's suffix, so
    # two same-named free functions get two distinct symbols.
    _def_pts = _commit_home_def_pts(gen, node)
    _def_sym_map = getattr(gen, '_def_sym_by_id', None) or {}
    safe = _as_str(_def_sym_map.get(id(node), '')) or gen._func_csym(node.name, _def_pts)
    # A disambiguated symbol (two source overloads that erase to the same C
    # signature get `_<n>` appended by gen_module so both bodies can exist)
    # was not the name `_func_csym` mirrored this definition's types under.
    # Mirror them here so a call that names the disambiguated symbol coerces
    # and types exactly as this definition emits.
    if _def_pts is not None:
        gen.func_param_types[safe] = _def_pts
    # The definition's own return type, under its own emitted symbol. The
    # bare-name entry below is last-overload-wins for an overload set; a call
    # site that resolved a specific overload reads this symbol-keyed entry
    # first (`_lower_named_call`'s `func_return_types.get(fname, ...)`).
    gen.func_return_types[safe] = ret_type

    # For main (in main module only), call class-attr initializer first
    if node.name == 'main' and gen.emit_struct_defs:
        gen._rt_void('_mojo_classattr_init', [])

    gen._seed_mut_captured_local_types(node.name)
    gen._seed_addressed_locals(node.body)
    # A parameter whose default is a mutable container gets its ONE shared
    # instance here, before the body can use it (see the helper's docstring:
    # Python evaluates the default once per `def`, and the call sites pad an
    # omitted argument with the NULL this substitutes).
    gen._emit_mutable_default_prologue(node)
    # Allocate each heap-boxed ({mut}-captured) local's box once, here in
    # the prologue -- NOT lazily at its first-binding statement (the old
    # VarDecl-time scheme): real Python source's first binding is a plain
    # AssignStmt that never reaches _gen_stmt_VarDecl, leaving the box
    # unallocated while every access dereferenced the pointer (a
    # mid-function segfault on Tools/cases_generator/analyzer.py's
    # `nonlocal next_opcode` closure). See _emit_mut_local_box_allocs.
    gen._emit_mut_local_box_allocs(node)

    # Don't emit bb_2 label at function start - let statements flow directly
    gen._genexp_narrow_names = set()
    gen._genexp_list_locals = {}
    gen._seed_genexp_list_narrowing(node)
    # doc/OWNERSHIP_MODEL.md Phase 3 codegen wiring (TODO item 1) — see
    # gimple_gen_infra.py's "Public entry points" section for the whole
    # feature; this file only ever calls in at these two points.
    #
    # `_emitting_plain_func` marks the body of a TOP-LEVEL function — the
    # ONE emission context whose C is never `__GIMPLE`-tagged (this
    # function's signature line above has no tag; struct methods and
    # lifted closures are tagged unless their body used setjmp).
    # emit_calls._lower_immpointer_ctor reads it to pick the ImmPointer
    # `to=` storage shape: only HERE may it take the address of a
    # function-scoped `static` (the strict -fgimple dialect rejects `&`
    # of ordinary variables inside a `__GIMPLE`-tagged function —
    # measured 2026-10-21 on std/python/python.mojo's `Python.__init__`:
    # "expected expression before '&' token"). Every other context gets
    # the heap shape, which is valid in both worlds. Set/restore spans
    # exactly the body lowering, where the call sites are emitted.
    gen._emitting_plain_func = True
    try:
        gen._begin_function(node)
        # `*args` IS A TUPLE in Python, and this backend hands the callee a
        # freshly packed MojoList (direct call, `mojo_vararg_call_N`,
        # `mojo_dyn_call` — every producer builds its own list, so marking it
        # here cannot reach a caller's value). Without the marker `print(args)`
        # spelled `[]` for CPython's `()`, `isinstance(args, tuple)` was False
        # and the mutating list entry points accepted an `args.append` Python
        # refuses (funcs/25). At the CALLEE entry because that is the one point
        # every call shape passes through; the marker's own contract is
        # `mojo_mark_as_tuple`'s in fire_runtime.c.
        for _vb in _vararg_bare:
            gen._rt_void('mojo_mark_as_tuple', [gen._cname(_vb)])
        gen._frame_enter(node)
        gen._cattr_restore_begin(node.body)
        for stmt in node.body:
            gen.gen_stmt(stmt)
            if getattr(gen, '_function_ended', False):
                break
        gen._emit_fallthrough_frees(node)
        gen._cattr_restore_fallthrough(node)
        gen._cattr_restore_end()
    finally:
        gen._emitting_plain_func = False

    # Stage 5c: a word-returning function that can reach the end of its body
    # returns Python's None there. When the return slot is proven scalar
    # beside None (`_gmp_collect_boxed_return_names`), that path is the shared
    # None box, exactly like an explicit `return None`; without this the C
    # function simply fell off the end and the caller read whatever the
    # register held. `main` keeps the integer 0: its return value is the
    # PROCESS EXIT CODE, not a Python value.
    if (gimple_ctypes.TypeLattice.is_word(ret_type) and node.name != 'main'
            and gimple_exprtypes._nid(node.body) in gen._mixed_return_bodies
            and ginf.body_may_fall_off(node.body)):
        gen._ret(gen._call_expr('int64_t', 'mojo_box_none', []))

    # Add implicit return 0 for main if it returns int but has no explicit
    # return. Deliberately NOT `gen.body_lines[-1:]`/`gen.body_lines[-1]`
    # (negative slicing/indexing) — the established self-hosted trap for a
    # real accumulated MojoList (see this file's own `for pname, ptype in
    # node.params:` comment a few dozen lines up for the sibling
    # subscript-vs-plain-iteration version of the same trap): confirmed by
    # hand via lldb, `mojo_list_len(NULL)` crashed here for the minimal
    # repro `def main(): return 3` (this exact line's own `gen.body_lines
    # and gen.body_lines[-1]` truthiness/negative-index pair), reproduced
    # in isolation and bisected to this line specifically (a sibling
    # top-level function named anything other than `main`, or `main`
    # itself with no explicit `return`, both compiled fine — only a
    # `main` with a single explicit `return <value>` statement, so
    # `body_lines` has exactly one real entry, hit the crash). Length +
    # a plain, positive-index lookup is the established-safe replacement.
    if node.name == 'main' and gimple_ctypes.TypeLattice.is_int_word(ret_type):
        _body_text = ginf.body_text(gen)
        _n_body_lines = len(_body_text)
        _last_body_line = (_body_text[_n_body_lines - 1]
                           if _n_body_lines > 0 else '')
        if not _last_body_line.strip().startswith('return'):
            gen._ret('0')

    # For main function in root module, rename to _gimple_main and create wrapper
    # For main function in library module, rename to _{module}_main to avoid collision
    if node.name == 'main':
        if gen.emit_entry_points:
            safe = '_gimple_main'
        else:
            # Sub-module's main: rename to avoid collision with root main().
            # Shared with the CALL site (`_lower_named_call`), which otherwise
            # emits a bare `main(…)` nothing declares; see
            # `_module_main_symbol`.
            safe = _module_main_symbol(gen.module_name)

    lines = [
        f"{ret_type} {safe} ({params_str})",
        "{",
        *gen.decls,
        *ginf.body_text(gen),
        "}",
    ]

    # Generate C wrapper for main that optionally initializes Python (root module only)
    if node.name == 'main' and gen.emit_entry_points:
        lines.append("")
        lines.append(f"int main (int argc, const char **argv) {{")
        lines.append(f"  mojo_set_argv(argc, argv);")
        lines.append(f"#if USE_PYTHON")
        lines.append(f"  Py_Initialize ();")
        lines.append(f"#endif")
        # Seed the class-attribute defaults BEFORE any sub-module toplevel runs.
        # A sub-module's toplevel can store a computed class attribute
        # (`Kind.TYPES = frozenset([Kind.TYPE])`); the seed for that global is
        # a zero container, and running it after the store clobbers the stored
        # value (CODEGEN_classattr_seed_clobbers_imported_posthoc_attr). The
        # root's `_toplevel` also calls it, but `_mojo_classattr_init` is
        # one-shot, so that later call is a no-op here.
        if gen.emit_struct_defs:
            lines.append(f"  _mojo_classattr_init ();")
        # Call sub-module toplevels first, then root's own _toplevel (if present)
        for sub_fn in gen._sub_toplevels:
            lines.append(f"  {sub_fn} ();")
        # Only call root's _toplevel if root actually has top-level statements;
        # pre-scanned into _has_toplevel_code so we trim the call when empty.
        # If it does AND that top-level code itself genuinely calls
        # `main(...)` somewhere (self._toplevel_calls_main — see
        # gen_module's own docstring on this flag for the real, pre-
        # existing bug this distinction fixes), _toplevel() already runs
        # the root module's own `if __name__ == '__main__': main()` (now
        # that __name__ correctly resolves per-module — see the
        # __name__ lowering above) — calling {safe}() again here
        # unconditionally was a real double-invocation bug, previously
        # masked because that guard never used to fire correctly
        # (__name__ was hardcoded to "__main__" everywhere). But if the
        # top-level code does NOT call main() itself (e.g. it's just an
        # ordinary module docstring — ubiquitous in real Mojo source,
        # which has no __name__/__main__ convention at all: `main()` is
        # simply the direct, unconditional entry point), the compiled
        # main function must still be called directly here, exactly
        # like the "no top-level code at all" branch below — otherwise
        # it silently never runs at all.
        if getattr(gen, '_has_toplevel_code', False) and getattr(gen, '_toplevel_calls_main', False):
            lines.append(f"  _toplevel ();")
            lines.append(f"  int result = 0;")
        elif getattr(gen, '_has_toplevel_code', False):
            lines.append(f"  _toplevel ();")
            call_args = ', '.join(['0'] * len(param_strs))
            # `def main() -> None:` (real, common — e.g. Tools/build/
            # generate_sbom.py) makes `ret_type` here 'void'. `void
            # result = ...;` is invalid C ("variable or field 'result'
            # declared void") -- a void function's call has no value to
            # capture in the first place. Call it as a bare statement
            # and keep `result` as a real `int` process exit code (this
            # wrapper's own C `main()` always returns `int`, regardless
            # of what the compiled Python `main()` itself returns).
            if gimple_ctypes.TypeLattice.is_void(ret_type):
                lines.append(f"  {safe} ({call_args});")
                lines.append(f"  int result = 0;")
            else:
                lines.append(f"  {ret_type} result = {safe} ({call_args});")
        else:
            # `def main(args=None):` (a legitimate, common pattern — the
            # file's own `if __name__ == '__main__': sys.exit(main())`
            # calls it with no args, relying on the default) declares
            # {safe} with real C params (params_str, above), but this
            # process-level C `main()` always called `{safe} ()` with
            # zero arguments regardless — "too few arguments to function
            # '_gimple_main'; expected 1, have 0". Every one of main's
            # own params is necessarily defaulted for a bare `main()`
            # call to even be valid Mojo/Python, so pass each default's
            # boxed-zero equivalent (`0`/NULL for every C type this
            # compiler uses — int64_t, char*, MojoList*, ... are all
            # represented as 0) rather than omitting the argument.
            # Found via mojolib BUG-2026-032: compiler.mojo's
            # `def main(args=None):`.
            call_args = ', '.join(['0'] * len(param_strs))
            # See the identical `ret_type == 'void'` guard above (`def
            # main() -> None:`) -- same fix, same reason.
            if gimple_ctypes.TypeLattice.is_void(ret_type):
                lines.append(f"  {safe} ({call_args});")
                lines.append(f"  int result = 0;")
            else:
                lines.append(f"  {ret_type} result = {safe} ({call_args});")
        lines.append(f"#if USE_PYTHON")
        lines.append(f"  Py_Finalize ();")
        lines.append(f"#endif")
        # `main` returns a C `int`; `result` has the Mojo `main`'s own type.
        lines.append(f"  return (int)result;")
        lines.append(f"}}")

    if node.name != 'main' and _def_pts:
        for _fwd in _early_forwarders(gen, node, safe, ret_type, _def_pts):
            lines.append("")
            lines.append(_fwd)

    gen._pop_import_scope()
    return '\n'.join(lines)


def _gen_toplevel(gen, toplevel_stmts: list) -> str:
    """Generate _toplevel() or _{module}_toplevel() function for top-level statements."""
    gen._reset_func(toplevel_stmts)
    gen._reset_no_candidates()
    # Set module context for global field access
    gen._current_module_ctx = gen.module_name if len(gen.module_name) > 0 else "root"
    # Choose function name based on whether this is the root module or a library module
    if gen.emit_entry_points:
        fn_name = '_toplevel'
    else:
        fn_name = gimple_ctypes._module_toplevel_name(gen.module_name)
    gen.current_func_name = fn_name
    gen._current_func_node = None
    gen._current_struct_name = ""   # top-level code is outside any method body    gen.func_ret_type = 'void'
    gen.current_func_ret_ann = ''
    gen.func_return_types[fn_name] = 'void'

    # Generate code for each top-level statement
    gen._in_toplevel_gen = True
    gen._toplevel_bound_globals = []
    gen._frame_enter_module()
    try:
        for stmt in toplevel_stmts:
            # A PEP 695 `type X = ...` statement binds a lazily evaluated
            # alias: its right-hand side is never run at module init.
            if not (isinstance(stmt, AssignStmt) and stmt.is_type_stmt):
                gen.gen_stmt(stmt)
            # AFTER the statement is lowered: a `globals()` inside this
            # statement must see only the names bound by earlier ones (see
            # `emit_infra.lower_module_globals_read`).
            ginf.note_toplevel_bindings(gen, stmt)
    finally:
        gen._in_toplevel_gen = False
    gen._frame_leave()
    gen._frame_func = ''

    # Dependency-init prelude: a `fire dylib` build compiles every
    # module SEPARATELY (see gen_module's population of
    # `_toplevel_dep_init_modules`) and links them together, each with
    # its own unprioritized `__attribute__((constructor))`. Constructor
    # firing order across translation units follows link/discovery
    # order (driver._expand_dylib_modules' BFS over `from X import`
    # statements), NOT the real import dependency graph — so a module
    # whose top-level code (or a ctor-invoked function it calls) reads
    # another module's globals has no guarantee that module's own ctor
    # has already run. Real Python/Mojo import semantics require an
    # imported module's top-level code to run before the importer's own
    # — restore that here explicitly by calling each directly-imported
    # local sibling's one-shot-guarded `<module>_init()` before this
    # module's own body executes. This composes transitively: if A
    # imports B and B imports C, A's prelude calls B_init() first,
    # whose OWN prelude (compiled the identical way) calls C_init()
    # first — so by the time A's own top-level statements run, both B
    # and C are fully initialized, regardless of ctor link order.
    # Reproduced via box.3d/game: `game_ffi.mojo`'s ctor called
    # `engine_create_world()` -> `init_default_conversions()` ->
    # `base/resource.mojo`'s `g_conversions.append(...)` while
    # `resource`'s own ctor (transitively imported via `engine_world`,
    # never directly by game_ffi) hadn't fired yet — `g_conversions`
    # was still unallocated, `mojo_list_append_int` on it segfaulted at
    # dlopen time. Only applies to standalone library-module compiles
    # (matches gen_module's own ctor/`_init()`-emission condition) —
    # a `do_imports=True` inline build has no separate per-module
    # `_init()` to call (everything is already inlined in true
    # execution order), and the root/emit_entry_points module has no
    # exported `_init()` name of its own to match against.
    _dep_init_lines = []
    if not gen.emit_entry_points and not gen.do_imports:
        for _dep_mod in gen._toplevel_dep_init_modules:
            _dep_init_fn = gimple_ctypes._module_init_name(_dep_mod)
            # WEAK: a dep resolved for typing (a CPython Lib sibling of a
            # `.py` library module) need not be IN this link at all --
            # Lib/argparse.py's TU calls `_gettext_init`, which no TU in
            # the monolithic dylib defines, and a hard reference crashed
            # every binary at load (`symbol not found in flat namespace`).
            # Weak-undefined resolves to 0 and the guarded call below is
            # the no-op it should be; a dep that IS linked runs as before.
            _dep_init_lines.append(f"extern void {_dep_init_fn} (void) __attribute__((weak));")
    _dep_init_calls = [f"  if ({gimple_ctypes._module_init_name(_dep_mod)}) {gimple_ctypes._module_init_name(_dep_mod)} ();"
                        for _dep_mod in gen._toplevel_dep_init_modules] \
        if (not gen.emit_entry_points and not gen.do_imports) else []

    # One-shot guard: this function may now be reached from more than one
    # caller — the executable path's own explicit call in `main()`'s
    # wrapper (unchanged, pre-existing), PLUS (library/dylib modules
    # only, see gen_module) an automatic `__attribute__((constructor))`
    # AND a publicly-exported `<module>_init()` a C host may call
    # directly (DYLIB_module_scope_never_executes). Whichever
    # combination of those actually fires at runtime, module-scope code
    # must run exactly once — the guard lives HERE, inside the single
    # underlying function every caller funnels through, rather than in
    # each caller, so it can't be bypassed by adding a new call site.
    # Plain C (this function is never `__GIMPLE`-tagged — see gen_module's
    # identically-shaped `main()` wrapper, which already freely uses
    # `if`/function calls/etc.), so a local `static` flag is safe here.
    # Initialize this module's class-attribute defaults before ANY of its
    # top-level statements run. `_mojo_classattr_init` is emitted (and
    # forward-declared) exactly when this module emits struct definitions
    # (`emit_struct_defs`), so this is the one place guaranteed to both see
    # the definition and run before the first construction. Previously the
    # call lived only in `gen_func`'s `node.name == 'main' and
    # emit_struct_defs` branch — correct for a single-module program, but
    # `main` belongs to the ROOT module while the struct table (and hence
    # the init body) can live in an IMPORTED module whose TU has no `main`.
    # The binary's whole-program build lands in exactly that shape: one
    # `_mojo_classattr_init` is emitted, never called, so every class-attr
    # default stays NULL/0. Reproduced with `IntLiteral.raw: str = ''`
    # (the synthetic `s[byte=i]` index literal dumped `raw=None` instead
    # of `raw=''`); harmless for most defaults only because a NULL
    # list/dict renders as `[]`/`{}` anyway, but visible for `char *`.
    _cai_call = []
    if gen.emit_struct_defs:
        _cai_call.append("  _mojo_classattr_init ();")
    lines = [
        *_dep_init_lines,
        f"void {fn_name} (void)",
        "{",
        *gen.decls,
        "  static int _ran = 0;",
        "  if (_ran) return;",
        "  _ran = 1;",
        *_cai_call,
        *_dep_init_calls,
        *ginf.body_text(gen),
        "}",
    ]

    return '\n'.join(lines)




def _materialize_imported_struct(gen, module: str, nm: str, local: str) -> bool:
    """Register `nm` (a struct defined directly in `module`'s real source,
    looked up via the real parser through `_find_imported_struct`) into
    this file's own `struct_field_types`/typedef bookkeeping under the
    local name `local`, exactly as if it were a struct this file defines
    itself: real field layout (`_imported_field_ctype`, the same
    resolver used for every other imported-struct field), a queued
    typedef (`_imported_typedef_structs`, emitted into THIS file's own
    translation unit — see gen_module's "Struct typedefs" section,
    which walks stmts + _imported_typedef_structs uniformly), and its
    home module (`_imported_struct_home`, for correct call-site/extern
    symbol qualification). Returns True iff `nm` is a genuine struct in
    `module`'s own source and registration succeeded (already-registered
    counts as success); False means `nm` isn't a struct there (caller
    keeps its own generic/opaque fallback — an honest "can't help" case,
    not a guess).

    Shared by two call sites that both need "give the CALLER real,
    parser-verified field-layout knowledge of a cross-module struct"
    rather than the opaque-int64_t-handle fallback: (1)
    _register_imported_structs below, for a struct named directly in a
    `from B import S` and actually constructed/field-accessed/method-
    called in this file; (2) _resolve_sibling_param_ctype, for a struct
    that only appears as a PARAMETER TYPE of some other imported
    function `f` (e.g. `from base.chest import chest_total_count` where
    chest_total_count's own signature takes a `Chest`, but this file
    never imports `Chest` itself) — see
    DYLIB_sibling_import_calls_bind_to_weak_stubs's "struct-
    typed function parameter" gap and
    bugs/hard/... crash-repro writeup for why a bare int64_t placeholder
    there is unsafe (a caller-side `S()`/field-write on that placeholder
    corrupts memory) and why symbol-hash-only patching without this real
    materialization was reverted."""
    if local in gen.struct_field_types:
        return True  # already registered (this call, or a prior one)
    if local in getattr(gen, '_imported_generic_structs', ()):
        return False  # generic imported struct: out of scope here
    if any(w in nm for w in gen._IMPORTED_STRUCT_SKIP_BASENAMES):
        return False
    sdef = gen._find_imported_struct(module, nm)
    # `not sdef`, not `sdef is None`: the finder's miss is a NULL word in the
    # compiled compiler, and a None question on a word asks the None BOX
    # (`mojo_word_is_none(0)` is false), so the miss fell through to
    # `sdef.fields` / `struct_method_overload_ids(NULL)` (SIGSEGV addr 0x18).
    # A StructDef node is never falsy.
    if not sdef:
        # Not defined directly in `module` itself -- chase `module`'s own
        # import statements transitively for the struct's REAL defining
        # module (BUG-2026-014/015: an importing module's reference to a
        # struct routinely crosses TWO hops -- `game_ffi.mojo` imports
        # `engine_view_slot` from `engine_world.mojo`, whose return type
        # `ItemSlot` is defined in `base/items.mojo` -- and every step
        # scoped to the immediate module gave up to the opaque int64_t
        # default, leaving caller-side field access on the dynamic
        # `_mojo_dispatch_getattr` path -> AttributeError/segfault).
        # Rebind `module` so EVERY downstream consumer below -- the
        # per-field ctype resolution (whose bare-name recursion passes
        # `module` on), the comptime-constant lookups against the home
        # module's AST, the List[X]/[X; N] element-struct transitive
        # pass, and the `_imported_struct_home` symbol qualification --
        # resolves against the struct's true home by construction.
        _home = gen._find_struct_home_module(module, nm)
        if _home is None or _home == module:
            return False
        sdef = gen._find_imported_struct(_home, nm)
        if not sdef:
            return False
        module = _home
    # `_imported_generic_structs` (checked above) is only reliable once
    # `_register_imported_generic_structs` has actually run — which
    # happens AFTER `_register_imported_structs` in gen_module's own
    # pass ordering, so it's empty on this call the first time a generic
    # struct (e.g. std/collections/interval.mojo's `struct Interval[T:
    # IntervalElement]`) reaches here. Don't rely on ordering: check the
    # struct's OWN home-module source text directly for the same
    # `struct Name[...]` shape `_find_generic_source` looks for. A
    # generic struct's un-elaborated field/method types reference its
    # own type parameters abstractly (e.g. `other: Self` resolving
    # differently per instantiation) — registering the raw template as
    # if it were a concrete struct produced a real regression
    # (confirmed: test/collections/test_interval.mojo's `Interval.union`
    # method extern ended up with a mismatched `int64_t` parameter type
    # against the call site's real `Interval *` argument — "makes
    # integer from pointer without a cast"). Elaboration/monomorphization
    # of generics is a separate, already-existing mechanism
    # (Elaborator.elaborate_generic_struct) this narrow, non-generic-only
    # materialization deliberately doesn't attempt to replace.
    _imp_path0, _imp_src0, _imp_mod0 = gen._parsed_import(module)
    if _imp_src0 and gimple_ctypes.source_declares(_imp_src0, ['struct'], nm, '['):
        return False
    _py_home = (_imp_path0 or '').endswith('.py')
    if _py_home and getattr(sdef, 'bases', None):
        # A subclass of a class of the same file: its definer copies the base's methods into
        # it (`helper_Sub_get`, `helper_Sub___init__`) and calls those. Without the same merge
        # here `Sub(1.5)` ran no `__init__` at all.
        _merge_struct_inheritance(
            [_hs for _hs in (_imp_mod0 or []) if isinstance(_hs, gimple_ctypes.StructDef)])
    # Fixed-size-array fields (`var x: [ElemType; N]`, BUG-2026-008's own
    # shape) need the SAME "ElemCtype[N]" marker string the own-module
    # struct-field-registration path produces (see gen_module's
    # `_FIXED_ARRAY_ANN_RE.match` handling below) — `_imported_field_ctype`
    # (-> `_resolve_type`) has no idea about this annotation shape and
    # falls back to a bare scalar (`int64_t`), which the typedef-emission
    # pass's "don't overwrite an already-registered field" guard then
    # locks in permanently, silently downgrading the field from a real
    # embedded struct array to an opaque int64_t (BUG-2026-010,
    # box.3d/game: `World.blocks: [Block; MAX_BLOCKS]` imported only via
    # `g_world = engine_create_world()`, never a direct `World(...)`
    # construction — see _register_imported_structs' own companion fix
    # for how `World` gets materialized in the first place). Resolved
    # against the STRUCT'S OWN home module's constants (`_imp_mod0`,
    # already parsed above), matching `_module_const_int`'s normal
    # same-module `comptime` scoping.
    fields = {}
    # Register the (still-empty) fields dict under `local` BEFORE
    # resolving any field's own ctype below, and mutate this same dict
    # object in place as fields are resolved (instead of building a
    # temporary dict and assigning it to struct_field_types only at the
    # end, as this function used to). This is what makes the recursive
    # bare-struct-field materialization a few lines down cycle-safe: two
    # structs whose fields reference each other (`struct A: b: B` /
    # `struct B: a: A`), or a struct referencing itself indirectly,
    # terminate because the SECOND recursive call's own
    # "if local in self.struct_field_types: return True" guard at the
    # top of this function now fires immediately (finding this same,
    # still-filling-in dict already present) instead of recursing
    # forever — `_resolve_type`'s callers only need the KEY's presence
    # to emit a pointer type (`f"{ann} *"`), not a fully-populated dict,
    # so an in-progress registration is already good enough for them.
    gen.struct_field_types[local] = fields
    _decl_fields = [_f0 for _f0 in sdef.fields if isinstance(_f0, gimple_ctypes.VarDecl)]
    if not _decl_fields:
        # A Python class declares its layout through annotated `self.x: T` stores in `__init__`,
        # which only the DEFINER's own compile turns into fields (a whole-closure compile
        # shares the `StructDef`, so there the fields are already filled in). When every field
        # is stated that way the layout is complete here; otherwise it stays as it was, no
        # fields, and the class's layout is the definer's alone (see `py_class_init_fields`).
        _decl_fields = py_class_init_fields(sdef) or []
    if _py_home and ast_rewriter._struct_is_dataclass(sdef):
        gen._imported_dataclass_defs[local] = sdef
        # Synthesize the dataclass's `__eq__` on the imported StructDef so the
        # importer's method-signature/extern pass declares the definer's
        # symbol (`<home>_D___eq__`) and `_struct_method_names` records
        # `__eq__` for this struct -- the same fact the defining unit's
        # `ast_rewriter.add_dataclass_eq_methods` establishes there. Without it
        # the importer treats the imported class as having no `__eq__` and
        # `==` falls back to pointer identity (False for two distinct instances).
        # Respect `eq=False` and a user-defined `__eq__` (already in methods).
        _dc_opts = ast_rewriter._dataclass_options(sdef) or {}
        _dc_eq = _dc_opts.get('eq', True)
        if _dc_eq and not any(_as_str(getattr(_m, 'name', '')) == '__eq__'
                              for _m in (sdef.methods or [])):
            _dc_fields = ast_rewriter._dc_field_names(sdef)
            _dc_eq_method = ast_rewriter._dc_eq_method(
                local, _dc_fields, getattr(sdef, 'line', 0) or 0)
            sdef.methods = list(sdef.methods or []) + [_dc_eq_method]
            gimple_exprtypes._walk_ast_invalidate(sdef)
            gen._struct_method_names.setdefault(local, set()).add('__eq__')
        for _dd in dataclass_defaults(sdef):
            if _dd[1] == 'class':
                # Its definer's allocator copies the value from the class attribute.
                gen._opaque_imported_classes.add(local)
        # `y: float = 2.5` in the class body is a field of the definer's struct as well.
        _decl_fields = []
        for _f0 in sdef.fields:
            if ast_rewriter.is_initvar_field(_f0):
                continue
            if isinstance(_f0, gimple_ctypes.VarDecl):
                _decl_fields.append(_f0)
            elif (isinstance(_f0, gimple_ctypes.AssignStmt) and _f0.type_ann
                    and isinstance(_f0.target, gimple_ctypes.IdentExpr)):
                _decl_fields.append(VarDecl(name=_as_str(_f0.target.name), type_ann=_f0.type_ann,
                                            value=_f0.value))
    if _py_home and not py_layout_is_stated(sdef, [_as_str(_df.name) for _df in _decl_fields]):
        gen._opaque_imported_classes.add(local)
    for f in _decl_fields:
        # NOT `isinstance(f.type_ann, str)`: VarDecl.type_ann is hardcoded
        # ambiguous `int64_t` in struct_field_types (struct_boxed_fields
        # includes it), and `mojo_isinstance`/`mojo_isinstance_p` never
        # answer True for type_id 4 (str) on an ambiguous boxed value --
        # see `_selfhost_ann_ctype`'s docstring for the full root-cause
        # writeup. `_as_str` is the zero-cost cast this codebase already
        # uses everywhere else for this exact "backend erased a real str
        # to int64_t" shape.
        _fann = _as_str(f.type_ann).strip() if not _ann_absent(f.type_ann) else ''
        _farr_m = gimple_ctypes._FIXED_ARRAY_ANN_RE.match(_fann) if _fann else None
        if _farr_m:
            _felem_nm, _fsize_txt = _farr_m.group(1), _farr_m.group(2)
            _fn_size = (int(_fsize_txt) if _fsize_txt.isdigit()
                        else gen._module_const_int(_fsize_txt, _imp_mod0 or [], None))
            if _fn_size is not None and _fn_size > 0:
                # Materialize the element struct FIRST (if it's one) so
                # struct_field_types already has it by the time this
                # marker is read back — mirrors the transitive-
                # materialization pass below, but must also run here
                # since this dict is consulted directly by callers that
                # never reach that loop (e.g. the array-index element
                # ctype lookup at typedef-emission time).
                if (_felem_nm not in gen._IMPORTED_STRUCT_SKIP_BASENAMES
                        and gen._materialize_imported_struct(module, _felem_nm, _felem_nm)):
                    _felem_ct = _felem_nm
                else:
                    _felem_ct = gimple_ctypes._mojo_type(_felem_nm)
                fields[f.name] = f"{_felem_ct}[{_fn_size}]"
                gen._array_field_sizes.setdefault(local, {})[f.name] = (_felem_ct, _fn_size)
                continue
        # A field whose annotation is a BARE capitalized name (no `[`,
        # no leading `*`, e.g. `inner: Inner` — as opposed to the
        # List[X]/[X; N] shapes already handled above/below) that names
        # a real struct defined in the SAME home `module` needs that
        # struct materialized too, BEFORE resolving this field's own
        # ctype — otherwise `_imported_field_ctype`
        # (-> `_resolve_type`) finds it absent from struct_field_types
        # and silently falls back to the generic `int64_t` default
        # (root cause of the cross-module nested-struct-field crash:
        # `Outer.inner: Inner` got typed `int64_t` in an IMPORTING
        # module whenever nothing else had separately materialized
        # `Inner` first, producing a DIFFERENT C layout for `Outer`
        # than the struct's own DEFINING module compiles — any code
        # that then did `.inner.val` fell through to the fully-dynamic
        # `_mojo_dispatch_getattr` runtime path on what it treated as
        # an opaque pointer, i.e. a real `AttributeError`/segfault, not
        # just a missed optimization). Mirrors the List[X]/[X; N]
        # transitive-materialization pass below, but must ALSO run
        # here (not only there) because THIS field's own ctype string
        # — resolved right below via `_imported_field_ctype` — is what
        # actually goes into `fields[f.name]`; running the equivalent
        # logic only in the later pass would be too late to affect it.
        if (_fann and _fann[0].isupper() and '[' not in _fann
                and '.' not in _fann and _fann not in gen.struct_field_types
                and _fann not in gen._IMPORTED_STRUCT_SKIP_BASENAMES
                and not gimple_ctypes.type_map_has(_fann)):
            gen._materialize_imported_struct(module, _fann, _fann)
        fields[f.name] = gen._imported_field_ctype(f.type_ann)
        if gimple_ctypes.is_boxed_number_ann(f.type_ann):
            fields[f.name] = 'int64_t'      # the tagged word, as in the definer's layout
    # Carry the struct's real methods along so the signature-registration
    # pass (all_structs_for_methods) resolves their return/param C types
    # and mangled names exactly as it would for an in-file struct (see
    # _register_imported_structs' original, longer comment on this same
    # pattern for the full rationale) — smoke-test the overload-id
    # computation first, falling back to a typedef-only (methods=[])
    # registration if it raises, rather than risk a broken signature.
    _methods_for_reg: list = []
    try:
        gen._struct_method_overload_ids(sdef)
        _methods_for_reg = sdef.methods
    except Exception as e:
        gimple_ctypes._debug_note(f'cannot resolve method signatures for imported struct {nm}', e)
    # `fields` was already registered under `local` (same dict object,
    # mutated in place as each field was resolved above) before this
    # function started resolving individual field ctypes, specifically
    # so bare-struct-typed-field recursion could see itself mid-
    # registration and terminate cycles — see the comment at this
    # function's `fields = {}` site. Left assigned again here is
    # redundant (same object, same key) but documents that `fields` is
    # now considered complete.
    gen.struct_field_types[local] = fields
    gen._imported_struct_names.add(local)
    _imp_path, _imp_src, _imp_mod = gen._parsed_import(module)
    if _imp_path:
        import module_loader as _mlmod
        # Prefer the ONE canonical compiled name the defining module was
        # actually compiled under, when this compile knows it. A struct's
        # method symbols are `{compiled-module-qualifier}_{Name}_{method}`
        # on the DEFINITION side, so the call site must use the same
        # qualifier. `_inline_module_qualifiers` (shared by every gen in
        # the closure) records the compiled spelling under both the
        # module's abspath and every spelling's sanitized form; when it has
        # nothing for this module (a standalone compile such as
        # build_stdlib_dylib's per-module build, or link mode's root before
        # any imported module has compiled) fall through to the shared
        # import-qualifier resolver rather than the file's basename — see
        # the comment at that branch for the measured c-analyzer symbols.
        _imp_abs = os.path.abspath(_imp_path)
        _iq = getattr(gen, '_inline_module_qualifiers', None)
        _home = None
        if _iq:
            _home = _iq.get(_imp_abs)
            if not _home:
                # `_gmp_pre_register_inline_module_names` also keys the map by
                # each spelling's sanitized form, so a map that has this
                # module at all answers for the spelling in hand too.
                _home = _iq.get(gimple_exprtypes.module_qualifier(module))
        if not _home:
            # The canonical answer for a `from <mod> import ...` binding is
            # the SAME one `_func_qualifier` uses for a free function from
            # that statement (`_resolve_import_module_qualifier`): the
            # module ref itself when it is not a resolvable stdlib/test
            # module, and `module_name_for_path` otherwise. The file's
            # BASENAME is not that answer for a package module — measured
            # on Tools/c-analyzer, `from c_common.logging import Printer`
            # registered `_imported_struct_home['Printer'] = 'logging'`
            # while `c_common/logging.py` compiled as `c_common.logging`,
            # so every `Printer(...)` call in `c_analyzer/__main__.py`
            # referenced `_logging_Printer___init__` / `_logging_Printer_
            # info` while the unit defined `_c_common_logging_Printer___init__`
            # / `_c_common_logging_Printer_info` — two undefined symbols at
            # link. Using the shared resolver keeps struct methods and free
            # functions from the same import statement on ONE qualifier.
            _home = _resolve_import_module_qualifier(gen, module)
        if not _home:
            _home = _mlmod.module_name_for_path(_imp_path)
        gen._imported_struct_home[local] = _home
    # Transitively materialize element structs of TWO field shapes whose
    # element type is itself a struct defined in the SAME home `module`:
    #   (1) `List[X]` (e.g. `World.blocks: List[Block]`,
    #   (2) fixed-size-array `[X; N]` (e.g. `World.blocks: [Block; MAX_BLOCKS]`,
    #       the BUG-2026-008 shape — see _FIXED_ARRAY_ANN_RE), both defined
    #       in engine_world.mojo).
    # `_imported_field_ctype`/`_resolve_type` erase `List[Block]` down to
    # the generic `MojoList *` (the runtime has no per-instantiation
    # list type), which loses the element type — without this, a caller
    # in a DIFFERENT module that only imports `World` (not `Block`
    # itself, since it never names `Block` directly — it only reaches
    # it transitively through `World.blocks`) has no registered
    # `struct_field_types['Block']` and no `_field_elem_types['World']
    # ['blocks']`, so `w.blocks[i].block_type` can't be resolved to a
    # direct `->block_type` C field access and falls back to the
    # runtime's fully-dynamic `_mojo_dispatch_getattr` (which returns 0 /
    # raises `AttributeError: block_type` for a struct that isn't
    # reflect-registered on this path) instead of a real, correct read.
    # Reproduced via box.3d/game's DYLIB_dlopen_extern_fn_attributeerror.md
    # (dlopen of a dylib whose module-scope var, in a DIFFERENT module
    # from World/Block's own definitions, reads `g_world.blocks[hash].
    # block_type`). Scoped to same-module element structs only (the
    # common real-world shape); an element struct defined in yet another,
    # third module would need the field's own annotation to carry that
    # module's name, which the plain `List[Block]`/`[Block; N]` spelling
    # doesn't.
    #
    # This transitive pass MUST run — and any recursive
    # `_imported_typedef_structs` append it triggers for the ELEMENT
    # struct MUST land — before `local`'s (the CONTAINING struct's) own
    # typedef is appended below. A fixed-size-array field embeds its
    # element type BY VALUE (`Block blocks[4096];`, not a pointer), so
    # the generated C typedef for World needs Block's typedef already
    # emitted earlier in the file — same-module compiles get this for
    # free from source declaration order (Block is textually declared
    # before World), but the cross-module materialization path has no
    # such natural order and must construct it explicitly here.
    for f in sdef.fields:
        # See `_selfhost_ann_ctype`'s docstring: VarDecl.type_ann is
        # ambiguous boxed int64_t, so `isinstance(f.type_ann, str)` is
        # unconditionally False self-hosted — use `is not None` + `_as_str`.
        if not isinstance(f, gimple_ctypes.VarDecl) or _ann_absent(f.type_ann):
            continue
        _ann = _as_str(f.type_ann).strip()
        _elem_name = None
        _is_list_field = _ann.startswith('List[') and _ann.endswith(']')
        if _is_list_field:
            _elem_name = _ann[len('List['):-1].strip()
        else:
            _arr_m = gimple_ctypes._FIXED_ARRAY_ANN_RE.match(_ann)
            if _arr_m:
                _elem_name = _arr_m.group(1).strip()
        if not _elem_name or not _elem_name[0].isupper():
            continue
        if _elem_name in gen._IMPORTED_STRUCT_SKIP_BASENAMES:
            continue
        if gen._materialize_imported_struct(module, _elem_name, _elem_name):
            if _is_list_field:
                gen._field_elem_types.setdefault(local, {})[f.name] = f"{_elem_name} *"
            # Fixed-size-array fields need no _field_elem_types entry: the
            # element type is embedded by value and picked up directly
            # from struct_field_types at typedef-emission time (gen_module's
            # `_elem_ct = _elem_nm if _elem_nm in self.struct_field_types
            # else _mojo_type(_elem_nm)`) — which now finds Block there
            # because of the ordering guarantee above.
    # Scalar/container element types for imported-struct LIST fields
    # (`variables: List[String]`, `variable_values: List[Int]` — box.3d/
    # game's ComputerCase). The transitive pass above only covers
    # UPPERCASE struct-element lists; a scalar-element list's importer-
    # side _field_elem_types entry was never seeded at all (the nested
    # temp_gen that compiled the defining module seeded ITS OWN instance
    # via gen_module's StructDef pass, but this map is per-instance and
    # not shared), so an importer read like `c.variables[i]` fell back to
    # int64_t and returned raw boxed handles instead of strings.
    # Annotation-derived static truth — mirrors the seeding just added to
    # gen_module's local StructDef pass (see its BUG-2026-023 comment).
    for f in sdef.fields:
        if not isinstance(f, gimple_ctypes.VarDecl) or _ann_absent(f.type_ann):
            continue
        if (not gimple_ctypes.TypeLattice.is_list(fields.get(f.name))):
            continue
        _ann2 = _as_str(f.type_ann).strip()
        if not (_ann2.startswith('List[') and _ann2.endswith(']')):
            continue
        _inner2 = gimple_ctypes._split_top_level_commas(
            _ann2[len('List['):-1].strip())
        if not _inner2:
            continue
        try:
            _et2 = gen._resolve_type(_inner2[0].strip())
        except Exception:
            _et2 = None
        if _et2 and not gimple_ctypes.TypeLattice.is_word(_et2):
            gen._field_elem_types.setdefault(local, {})[f.name] = _et2
    gen._imported_typedef_structs.append(
        gimple_ctypes.StructDef(name=local, fields=sdef.fields, methods=_methods_for_reg))
    return True


def _resolve_sibling_param_ctype(gen, module: str, raw_ptype) -> str | None:
    """For a sibling-imported FUNCTION's parameter whose raw Mojo type
    annotation (from module_loader's text scan, still the original Mojo
    source spelling — e.g. "Chest", not yet C-typed) names a struct
    defined directly in that function's own home `module`, materialize
    it (via _materialize_imported_struct, same field-layout resolution
    as any other imported struct) and return its real C pointer type
    (`"Chest *"`) for the caller to splice into that parameter's C
    signature text. Returns None — the honest "not a struct I can give
    you real layout for" case — for scalars, collection/pointer-like
    types (Dict/List/UnsafePointer/…), and any name that genuinely isn't
    a struct in `module`'s own source (a real external/unmodeled type,
    or a struct defined somewhere OTHER than the function's own home
    module — out of scope for this narrow, function-parameter-only
    resolution; such cases keep today's honest link-failure behavior
    rather than a guess)."""
    if not isinstance(raw_ptype, str):
        return None
    base = raw_ptype.split('[', 1)[0].split('.')[0].strip()
    if not base or not base[0].isupper():
        return None  # Mojo/Python convention: only structs are capitalized
    if base in gen._IMPORTED_STRUCT_SKIP_BASENAMES:
        return None
    if base in gen.struct_field_types:
        return f"{base} *"
    if gimple_ctypes.type_map_has(base):
        return None  # a real scalar/builtin Mojo type, not a struct
    if gen._materialize_imported_struct(module, base, base):
        return f"{base} *"
    return None






def _register_imported_structs(gen, stmts: list) -> None:
    """dylib mode: register a concrete imported struct's field layout + queue
    its typedef, for a struct used as a parameter type whose field is
    actually accessed here (so e.g. `info: CompiledFunctionInfo` +
    `info.emission_kind` works), OR a struct actually CONSTRUCTED locally
    (`s := S(...)` / `s = S(...)`) — the latter needs real field layout
    just as much as a param-typed field access does: without it, `S()`
    collapses to an opaque `int64_t` placeholder (see
    _lower_imported_struct_ctor) and a subsequent `s.x = 1` becomes a
    dynamic `_mojo_dispatch_setattr` on that placeholder — a crash, not
    merely a missed optimization (the exact shape a reverted symbol-hash-
    only fix for a related gap was found to reintroduce; see
    DYLIB_sibling_import_calls_bind_to_weak_stubs's "follow-on
    attempt #2" section). Tightly scoped beyond that to avoid disturbing
    the many imported structs a module merely passes through untouched."""
    if gen.do_imports or not getattr(gen, '_current_filename', None):
        return
    # A struct an imported function RETURNS is a value this module may dereference
    # or call methods on (`get()[].seed(...)`), which the parameter/constructor scan
    # below never sees. Register each such home struct by name, as the scan would.
    for _st in stmts or []:
        if type(_st).__name__ != 'FromImportStmt' or _st.wildcard:
            continue
        _imod = str(_st.module)
        _hstmts = gen._parsed_import(_imod)[2] or []
        for _name, _alias in (_st.names or []):
            _hfs = [h for h in _hstmts if type(h).__name__ == 'FunctionDef'
                    and str(h.name) == str(_name) and not getattr(h, 'comptime_params', None)]
            if len(_hfs) != 1 or not isinstance(_hfs[0].return_type, str):
                continue
            _rt = str(_hfs[0].return_type).strip()
            if any(type(h).__name__ == 'StructDef' and str(h.name) == _rt
                   and not getattr(h, 'bracket_params', None) for h in _hstmts):
                gen._materialize_imported_struct(_imod, _rt, _rt)
    try:
        src = open(gen._current_filename).read()
    except Exception:
        gimple_ctypes._debug_note('cannot read source for self-assign scan', gen._current_filename)
        return
    # struct base name -> set of parameter names with that type (so the field /
    # method checks below are specific to values actually of this struct, not a
    # coincidental `.field`/`.method(` on some other object).
    params_by_struct: dict = {}

    for st in stmts:
        if isinstance(st, gimple_ctypes.FunctionDef):
            _ris_collect(params_by_struct, st)
        elif isinstance(st, gimple_ctypes.StructDef):
            for m in st.methods:
                _ris_collect(params_by_struct, m)
    param_type_names = set(params_by_struct)

    # Local variable names directly assigned from a constructor call to
    # an imported struct name (`s := S(...)` / `s = S(...)`, including as
    # a VarDecl initializer), keyed by struct base name — the ASSIGNMENT
    # shape specifically, not any bare in-place use (`for x in S(...):`,
    # `f(S(...))`). A bare in-place use never gets a name to write a
    # field through, so the existing opaque-int64_t-handle convention
    # already handles it safely (confirmed: std/collections/string/
    # _utf8.mojo's UTF8Chunks is constructed inline as a for-loop
    # iterable, `for chunk in UTF8Chunks(x):`, with no assigned name —
    # registering it as a real struct anyway, tried first, broke this:
    # UTF8Chunks' own __iter__ overload signature couldn't be resolved
    # by _struct_method_overload_ids, so no extern got emitted for it,
    # regressing a previously-working dynamic dispatch call into an
    # "implicit declaration of function" compile error). An ASSIGNED
    # name, by contrast, is exactly the shape that needs real field
    # layout to be safe at all: `s := S()` with no registration lowers
    # to a bare `s = (int64_t)0` placeholder (_lower_imported_struct_ctor),
    # and a later `s.x = 1` becomes a dynamic `_mojo_dispatch_setattr`
    # call on that null placeholder — a crash, not merely imprecise
    # codegen (the exact shape a reverted symbol-hash-only fix for a
    # related gap was found to reintroduce; see
    # DYLIB_sibling_import_calls_bind_to_weak_stubs's "follow-on
    # attempt #2"). Combined with the existing _field_accessed check
    # below (which already requires an actual `name.field` textual
    # access, not just an assignment), this only pulls in structs that
    # are BOTH constructed AND field-accessed locally — the same
    # "genuinely needs real layout" bar the parameter-typed case already
    # applies, just widened to also recognize local-variable typing, not
    # only function-parameter typing.
    # Name -> home module for every `from X import name [as alias]` in
    # this file (functions as well as structs) — used just below to
    # recognize `g_world = engine_create_world()` (BUG-2026-010,
    # box.3d/game) as needing the SAME real-struct-layout treatment as a
    # direct `g_world = World()` constructor call: the assignment target
    # gets a struct via calling an IMPORTED FUNCTION, not the struct's
    # own constructor.
    _imported_name_to_module: dict = {}
    for _ist in gimple_exprtypes._walk_ast(stmts):
        if isinstance(_ist, gimple_ctypes.FromImportStmt) and not getattr(_ist, 'wildcard', False):
            for _fip4 in (getattr(_ist, 'name_alias_strs', None) or []):
                _inm = gimple_ctypes._fi_name(_fip4)
                _ialias = gimple_ctypes._fi_alias(_fip4)
                _imported_name_to_module.setdefault(_ialias or _inm, _ist.module)

    def _imported_func_return_struct(fname):
        """If `fname` is an imported free function whose OWN return-type
        annotation names a struct defined in that SAME home module,
        return that struct's bare name (e.g. 'World'). None otherwise.
        Scoped to same-module only — matches _materialize_imported_
        struct's existing List[X]/[X; N]-element scoping rationale: a
        function's return struct living in a THIRD module would need
        more than this narrow, function-call-site-only resolution."""
        _fmod = _imported_name_to_module.get(fname)
        if not _fmod:
            return None
        _fpath, _fsrc, _fstmts = gen._parsed_import(_fmod)
        if not _fstmts:
            return None
        for _fs in _fstmts:
            if isinstance(_fs, gimple_ctypes.FunctionDef) and _fs.name == fname and _fs.return_type:
                _rt = str(_fs.return_type).strip()
                _rbase = _rt.split('[', 1)[0].strip()
                if (_rbase and _rbase[0].isupper()
                        and _rbase not in gen._IMPORTED_STRUCT_SKIP_BASENAMES):
                    return _rbase
        return None

    _locally_constructed: dict = {}
    # The classes of a Python module this file constructs or derives from. Their layout and
    # methods are needed whatever is done with them: `Box(1.5)` with only `b.w` read after it
    # lowered to its bare argument, and a subclass's `__init__` is the imported one.
    _py_classes: set = set()
    for _node in gimple_exprtypes._walk_ast(stmts):
        _ctor_name = None
        _target_name = None
        # An imported class called anywhere (`Loader().method(...)`, an argument) is constructed
        # here too, not only one bound by an assignment: the call needs its layout either way.
        # Only for a class of a Python module: a Mojo stdlib struct keeps the narrower rule.
        if (isinstance(_node, gimple_ctypes.CallExpr) and isinstance(_node.func, gimple_ctypes.IdentExpr)
                and _as_str(_node.func.name) in _imported_name_to_module
                and _as_str(_node.func.name)[:1].isupper()
                and (gen._parsed_import(_imported_name_to_module[_as_str(_node.func.name)])[0] or '').endswith('.py')):
            _locally_constructed.setdefault(_as_str(_node.func.name), set())
            _py_classes.add(_as_str(_node.func.name))
        if isinstance(_node, gimple_ctypes.AssignStmt) and isinstance(_node.target, gimple_ctypes.IdentExpr):
            _target_name = _node.target.name
            _val = _node.value
        elif isinstance(_node, gimple_ctypes.VarDecl):
            _target_name = _node.name
            _val = _node.value
        else:
            continue
        if isinstance(_val, gimple_ctypes.CallExpr) and isinstance(_val.func, gimple_ctypes.IdentExpr):
            _ctor_name = _val.func.name
        if _ctor_name and _target_name:
            _locally_constructed.setdefault(_ctor_name, set()).add(_target_name)
            # `_ctor_name` may not be the struct's own constructor at
            # all, but an imported FUNCTION that returns one (see
            # _imported_func_return_struct above) — register the target
            # under the RETURN struct's own name too, so the lookup
            # below (keyed by the struct's name as imported) finds it.
            _ret_struct = _imported_func_return_struct(_ctor_name)
            if _ret_struct:
                _locally_constructed.setdefault(_ret_struct, set()).add(_target_name)

    # Imported class names used as receivers for method calls (e.g. M.f(...) where M is imported).
    # Static/class method calls on imported classes need the class to be materialized so the
    # call can be lowered to the definer's symbol (helper_M_f, helper_M_g).
    _called_as_receiver: set = set()
    for _node in gimple_exprtypes._walk_ast(stmts):
        if (isinstance(_node, gimple_ctypes.CallExpr)
                and isinstance(_node.func, gimple_ctypes.MemberExpr)
                and isinstance(_node.func.obj, gimple_ctypes.IdentExpr)):
            _recv_name = _as_str(_node.func.obj.name)
            if (_recv_name in _imported_name_to_module
                    and _recv_name[:1].isupper()
                    and (gen._parsed_import(_imported_name_to_module[_recv_name])[0] or '').endswith('.py')):
                _called_as_receiver.add(_recv_name)

    # A `from X import C` inside a function body names a class just as a top-level one does.
    for st in gimple_exprtypes._walk_ast(stmts):
        if not (isinstance(st, gimple_ctypes.FromImportStmt) and not getattr(st, 'wildcard', False)):
            continue
        for _fip5 in (getattr(st, 'name_alias_strs', None) or []):
            nm = gimple_ctypes._fi_name(_fip5)
            alias = gimple_ctypes._fi_alias(_fip5)
            local = alias or nm
            if (nm.startswith('_') or local in gen.struct_field_types
                    or local in gen._imported_generic_structs
                    or any(w in nm for w in gen._IMPORTED_STRUCT_SKIP_BASENAMES)):
                continue
            # Also check if used as type argument to LinkedList or other generic containers
            _used_as_element = False
            if local in src and 'LinkedList' in src and re.search(r'\b' + re.escape(local) + r'\b', src):
                _used_as_element = True
            if local in _py_classes and not gen.link_imports:
                # (A link-mode unit already holds every class of the closure, under the name the
                # collision pass gave it: a second, bare `K` would replace another module's.)
                try:
                    gen._materialize_imported_struct(st.module, nm, local)
                except Exception:
                    pass
                continue
            if local not in param_type_names and nm not in _locally_constructed and nm not in _called_as_receiver and not _used_as_element:
                continue
            sdef = gen._find_imported_struct(st.module, nm)
            if sdef is None:
                continue
            fields = {f.name: gen._imported_field_ctype(f.type_ann)
                      for f in sdef.fields if isinstance(f, gimple_ctypes.VarDecl)}
            pnames = set(params_by_struct.get(nm, set())) | _locally_constructed.get(nm, set())
            _field_accessed = fields and any(
                f"{pn}.{fn}" in src for pn in pnames for fn in fields)
            # A (non-trivial) method CALLED on this struct anywhere: common
            # trait/dunder methods are excluded (their names collide with
            # calls on unrelated objects, and they have generic handling
            # rather than a hard symbol).
            _uncommon = [m.name for m in sdef.methods
                         if m.name not in gimple_ctypes._COMMON_METHOD_NAMES]
            _called_uncommon = any(f".{mn}(" in src for mn in _uncommon)
            _is_static_classmethod_receiver = nm in _called_as_receiver
            if _used_as_element and not _field_accessed and not _called_uncommon:
                pass  # allow registration
            elif not fields and not _called_uncommon and not _is_static_classmethod_receiver:
                continue
            elif not _field_accessed and not _called_uncommon and not _is_static_classmethod_receiver:
                continue  # struct is merely passed through, untouched
            try:
                gen._materialize_imported_struct(st.module, nm, local)
            except Exception:
                pass




def _find_struct_home_module(gen, module: str, name: str, depth: int = 0) -> str | None:
    """The module ref whose own source DIRECTLY defines `struct {name}`,
    starting from `module` and following its `from X import ...`
    statements transitively (re-export chains -- BUG-2026-014/015,
    box.3d/game: `game_ffi.mojo` imports `engine_view_slot` from
    `engine_world`, whose return annotation names `ItemSlot`, but
    ItemSlot is DEFINED in `base.items`; every prior resolution step
    looked only in the immediate module and gave up with the opaque
    int64_t default).

    Returns a module-ref string usable with `_parsed_import`/
    `_materialize_imported_struct` (each hop's own `from X import`
    target -- relative spellings are absolutized against the importing
    module via `_abs_module`, mirroring `_find_generic_source`). None
    if no reachable module defines the struct (an honest "not found",
    never a guess). Memoized per (kind, module, name) in
    `gen._struct_home_cache`; the memo doubles as the cycle guard for
    re-export loops.

    The walk itself is `_find_symbol_home_module`
    (mojo/middle/funcs_shared.py), which the FREE-FUNCTION import
    qualifier needs too: "which module really defines this symbol" is one
    question, and the answer differs only in which kind of top-level
    definition counts. Two implementations of the same re-export walk
    would be two places for a cycle guard to be missing.
    """
    return _find_symbol_home_module(gen, module, name, 'struct', depth)


def _imported_class_struct_defs(stmts: list, name: str) -> list:
    """Every StructDef named `name` at `stmts`' module level, descending
    into top-level `if`/`try` bodies (a class declared under a comptime
    conditional is still that module's class; `gen_module_impl` flattens
    the same conditionals before its struct passes). Function and method
    bodies are not descended into — a class defined inside one is a
    different object (`_gmi_hoist_nested_structs` gives it its own
    spelling), never the module-level class an import names."""
    out = []
    nodes = list(stmts)
    i = 0
    while i < len(nodes):
        s = nodes[i]
        i += 1
        if isinstance(s, StructDef) and _as_str(s.name) == name:
            out.append(s)
            continue
        if isinstance(s, IfStmt):
            nodes.extend(getattr(s, 'then_body', None) or [])
            for el in (getattr(s, 'elifs', None) or []):
                nodes.extend(el[1] or [])
            nodes.extend(getattr(s, 'else_body', None) or [])
            continue
        if isinstance(s, TryStmt):
            nodes.extend(getattr(s, 'body', None) or [])
            for h in (getattr(s, 'handlers', None) or []):
                nodes.extend(getattr(h, 'body', None) or [])
            nodes.extend(getattr(s, 'else_body', None) or [])
            nodes.extend(getattr(s, 'finally_body', None) or [])
    return out


def _publish_imported_class(gen, module: str, name: str) -> bool:
    """Make `from M import C` — `C` a CLASS — fully known to THIS gen, and
    return True when it did.

    One implementation for the two scopes that need it (the function-scoped
    `_gen_stmt_FromImportStmt` pre-scan/emission and the module-scoped
    `_register_sym`), called through `_note_struct_import_alias`, so a class
    import cannot mean one thing at one import site and another at the next.

    The layout lives in the SHARED `struct_field_types`, but the tables a
    call site reads are per-`gen_module` (module_gen re-seeds
    `func_return_types` from `_RUNTIME_FUNCS` for every module it
    compiles), and the struct PASSES only see the StructDefs of the modules
    this gen itself inlined (`imported_stmts`). So a class whose defining
    module a SIBLING subtree compiled has a layout here but no method
    signatures — `C(3).get()` then lowers the `.get()` through the dynamic
    `mojo_obj_call1` dispatch, whose compiled-path answer for a struct
    receiver is a wrong value, not an error. And a class whose module is an
    ANCESTOR still mid-compile has neither, because that module's struct
    pass has not run yet: the constructor call site then never reaches the
    constructor dispatch (the name may even be stuck in `imported_symbols`
    as an "imported function") and emits `C (...)` against the typedef /
    weak stub — the hard gcc error this fixes on `bootstrap-stage2-cc`
    (`emit_resolve.py`'s `from module_loader import ModuleLoader`).

    Publication is the doc-prescribed route: the defining module's REAL
    parsed StructDef is registered through the normal passes —
    `_gmp_assign_struct_cnames`, the owner claim, and
    `_gmp_register_struct_fields` — and its method signatures through
    `_gmp_register_method_sigs`. Never a synthesized StructDef: the
    materializer types the `.py` class's `self`/parameters differently from
    the definition side and its prototypes conflicted with the real ones.
    (`_parsed_import` is per-gen, so the parsed node is usually a twin of
    the node a sibling's compile registered; the owner check below accepts
    that twin when it is the same class of the same defining module.)

    The in-unit gate (`_module_is_in_unit`) is load-bearing: `from os import
    PathLike` resolves a real class in CPython's source, but `os` is not
    inlined here, so publishing would mint a constructor against a typedef
    that will never be emitted."""
    if not module or not name:
        return False
    _nm = _as_str(name)
    # The compiler's OWN self-host type: its tables are the synthetic/frozen
    # self-host registries, not the parsed source node's (see
    # `_note_struct_import_alias`'s exemption). Publishing it desyncs a gen
    # that emits `_alloc_GimpleGen` from the section that defines
    # `_classattr_GimpleGen__*` (measured on this repo's own closure: 200
    # hard C errors).
    if _nm == 'GimpleGen':
        return False
    from mojo.backend_gimple.module_gen import (
        _module_is_in_unit, _module_source_path, _gmp_assign_struct_cnames,
        _gmp_register_struct_fields, _gmp_register_method_sigs)
    _pkey = _as_str(module) + '::' + _as_str(name)
    if _pkey in gen._published_class_keys:
        return True
    if not _module_is_in_unit(gen, module):
        return False
    home = gen._find_struct_home_module(module, name)
    if not home:
        return False
    ref = home
    try:
        ref = gen._find_symbol_home_module(
            module, name, 'struct', want_abs=True) or home
        stmts = gen._parsed_import(ref)[2] or []
    except Exception:
        return False
    defs = _imported_class_struct_defs(stmts, name)
    if not defs:
        return False
    # Which StructDef owns the layout this gen will address. Identity is NOT
    # reliable across gens (`_parsed_import` hands each gen its own parse
    # objects), so a DIFFERENT node is accepted when it belongs to the SAME
    # defining module (`_struct_home_by_id`) and kept the bare name — that
    # is the same class, parsed twice. Anything else is refused: the
    # compiler's synthetic/pre-seeded tables, and a cross-module
    # same-bare-name collision loser, must keep exactly the behaviour they
    # have (publishing the parsed source node alongside them desyncs the two
    # — measured as `_alloc_GimpleGen` emitted before its
    # `_classattr_GimpleGen__*` definitions, 200 hard C errors).
    _name = _as_str(name)
    _owner = gen._struct_name_owner.get(_name)
    _mine = False
    for sd in defs:
        if sd is _owner:
            _mine = True
            break
    _layout_here = _name in gen.struct_field_types
    if _layout_here and not _mine:
        _same_class = (_owner is not None
                       and gen._struct_home_by_id.get(id(_owner)) == _as_str(home)
                       and gen._struct_cname_by_id.get(
                           id(_owner), _name) == _name)
        if not _same_class:
            return False
    # Register the layout only when this gen has none. When it does,
    # `_gmp_register_struct_fields` still runs below to fill this gen's
    # PER-GEN `_class_attrs` for a class it owns (the field table itself is
    # shared), but it skips a same-class parsed twin — whose class-attr
    # globals the earlier defining section already emitted.
    if not _layout_here:
        # The home is normally recorded by the defining module's own compile
        # (module_gen's `_struct_home_by_id` setter). A mid-compile ancestor
        # has not reached it yet, so record it here from the module ref the
        # import names — the same input the owner's compile would use.
        for sd in defs:
            if id(sd) not in gen._struct_home_by_id and home:
                gen._struct_home_by_id[id(sd)] = _as_str(home)
        _gmp_assign_struct_cnames(gen, defs)
        for sd in defs:
            cname = gen._struct_cname_by_id.get(id(sd), _as_str(sd.name))
            if gen._struct_name_owner.get(cname) is not sd:
                continue
            if cname not in gen.struct_field_types:
                gen.struct_field_types[cname] = {}
    _gmp_register_struct_fields(gen, stmts, {}, defs, [])
    _gmp_register_method_sigs(gen, defs)
    # The CALL-SITE qualifier half of every method symbol: `_struct_method_
    # qualifier` derives it from `_imported_struct_home`, which the defining
    # module's own compile records — but a module still mid-compile (or one
    # this gen never inlined) has not recorded it yet, and an unqualified
    # call site then names a symbol the definition emits QUALIFIED.
    # `_module_source_paths` is the module-name -> path record every inline
    # compile creates, so the spelling on the compile stack is exactly the
    # qualifier the definition side will use. A path in NEITHER (the ROOT
    # module) defines unqualified methods — root classes keep ''.
    if not gen._imported_struct_home.get(_as_str(name)):
        _home_path = _module_source_path(gen, ref)
        if _home_path:
            _hp = os.path.abspath(_home_path)
            for _mk in getattr(gen, '_module_source_paths', {}):
                if os.path.abspath(_as_str(gen._module_source_paths[_mk])) == _hp:
                    gen._imported_struct_home[_as_str(name)] = _as_str(_mk)
                    break
    # This gen's own prototype section must declare the class's methods:
    # the defining module's section can come AFTER this one (an ancestor
    # still mid-compile emits its section last), and a call before the
    # prototype is an implicit declaration (a hard error in C99+).
    for sd in defs:
        _known = False
        for _pc in gen._published_class_defs:
            if _pc is sd:
                _known = True
                break
        if not _known:
            gen._published_class_defs.append(sd)
    gen._published_class_keys.add(_pkey)
    return True








def _abs_module(ref: str, base: str) -> str:
    """Resolve a possibly-relative import ref against the base package:
    `.os` from `std.os` -> `std.os.os`; `..fstat` from `std.os.path` ->
    `std.os.fstat`. Absolute refs unchanged."""
    if not ref.startswith('.'):
        return ref
    dots = len(ref) - len(ref.lstrip('.'))
    leaf = ref[dots:]
    parts = base.split('.')
    keep = parts[:len(parts) - (dots - 1)] if dots > 1 else parts
    return '.'.join(keep + ([leaf] if leaf else []))






def _register_imported_generics(gen, stmts: list) -> None:
    """Register `from M import gen` where gen is a generic free function
    (following re-export chains) so its call sites elaborate a concrete
    instantiation. This runs in the inline do_imports=True path too: there a
    bracketed call `gen[2](x)` to a sibling module's generic otherwise matched
    no registration and lowered to a zero stub (a silent miscompile; see
    bug:CODEGEN_dylib_generic_inline_copies_share_one_symbol (generic fn shared symbol)."""
    for st in stmts:
        if not (isinstance(st, gimple_ctypes.FromImportStmt) and not getattr(st, 'wildcard', False)):
            continue
        for _fip7 in (getattr(st, 'name_alias_strs', None) or []):
            nm = gimple_ctypes._fi_name(_fip7)
            alias = gimple_ctypes._fi_alias(_fip7)
            local = alias or nm
            if (local in gen._imported_generics or local in gen.struct_field_types
                    or nm != local):   # aliased: elaborator looks up the source name
                continue
            src = _find_generic_source(gen, st.module, nm)
            if src:
                gen._imported_generics.setdefault(local, src)
    for name, module in gen._PRELUDE_GENERICS.items():
        if name in gen._imported_generics or name in gen.struct_field_types:
            continue
        src = _find_generic_source(gen, module, name)
        if src:
            gen._imported_generics.setdefault(name, src)


def _register_imported_generic_structs(gen, stmts: list) -> None:
    """Register `from M import GenericStruct` (following re-export chains,
    same as _register_imported_generics does for free functions) so both
    `Struct[Args](...)` constructor call sites and a nested generic-struct
    TYPE ARGUMENT to another generic (_elaborate_generic_call's use of
    _ensure_generic_struct, e.g. `alloc[MoveOnly[Int]]`) can resolve it.

    It ALSO records this module's own from-import homes for every name in
    `gen._own_imported_struct_home` — see that field's declaration. The two
    facts come from one walk of one statement list on purpose: the shared
    `_imported_struct_home` is first-wins across the whole compile and cannot
    say which module THIS one imported a bare name from, and only this
    module's own `from M import S` lines can.

    Runs in the inline do_imports=True path too (same guard removal as
    _register_imported_generics, bug:CODEGEN_dylib_generic_inline_copies_share_one_symbol)."""
    for st in stmts:
        if not (isinstance(st, gimple_ctypes.FromImportStmt) and not getattr(st, 'wildcard', False)):
            continue
        for _fip8 in (getattr(st, 'name_alias_strs', None) or []):
            nm = gimple_ctypes._fi_name(_fip8)
            alias = gimple_ctypes._fi_alias(_fip8)
            local = alias or nm
            # The module a BARE `local` in THIS module means: only a
            # from-import of THIS module binds it here, and the from-import
            # is the one statement that says which module. Recorded for every
            # name (not only generic structs) because the consumer decides
            # from its own tables whether the name is a struct at all.
            gen._own_imported_struct_home.setdefault(local, st.module)
            if (local in gen._imported_generic_structs or local in gen.struct_field_types
                    or nm != local):
                continue
            src = _find_generic_source(gen, st.module, nm, kind='struct')
            if src:
                gen._imported_generic_structs.setdefault(local, src)
    # A generic struct DEFINED IN THIS SAME FILE (`struct MoveOnlyList[T:
    # ...]:` with no import at all — real, in stdlib's own
    # test_ref_iteration.mojo) was never registered here: the loop above
    # only ever looks at FromImportStmt. Elaborator.elaborate_generic_struct
    # only needs the struct's own source TEXT (extract_struct_source does
    # its own regex-based extraction), so the current file's own path
    # works exactly like an imported module's — same lookup, same
    # monomorphize-and-cache path, just skipping the "which file re-exports
    # this" search entirely. Without this, `MoveOnlyList[MoveOnlyInt]()`'s
    # `__next__`/`__iter__` stayed the UN-elaborated generic (T unresolved,
    # boxed int64_t), so a `for ref x in list: x.value += 1` loop var's
    # `.value` read hit a hard "not a structure or union" — the generic
    # struct was never actually monomorphized for this type argument.
    if gen._current_filename and any(isinstance(st, gimple_ctypes.StructDef) for st in stmts):
        try:
            _own_src = open(gen._current_filename).read()
        except OSError:
            _own_src = ''
        for st in stmts:
            if not isinstance(st, gimple_ctypes.StructDef):
                continue
            if st.name in gen._imported_generic_structs or st.name in gen.struct_field_types:
                continue
            if not gimple_ctypes.source_declares(_own_src, ['struct'], st.name, '['):
                continue
            gen._imported_generic_structs.setdefault(st.name, gen._current_filename)





def _ensure_struct_typedef_for_home(gen, module: str, name: str) -> None:
    """Queue the imported class's StructDef for THIS section's prototype pass.

    Qualifying a cross-module struct-method call is only half of the fix: C
    has no two-pass declarations, and the class's methods are DEFINED in the
    home module's own section, which the whole-closure TU can place after the
    caller. Without a prototype in front of the call, gcc reads the qualified
    symbol as an implicit `int` function and reports `conflicting types` when
    the definition arrives. The imported-struct extern loop
    (gen_module_impl's `_imported_typedef_structs` walk) emits exactly these
    prototypes — but it only walks structs registered for THIS section, and a
    class reached by MODULE ALIAS has its fields registered by the bare-name
    path, which does not append the StructDef. Append it here.

    Idempotent by name; a no-op when the home source cannot supply a
    StructDef (the call then keeps the previous, honest failure)."""
    try:
        _td = getattr(gen, '_imported_typedef_structs', None)
        if _td is None:
            return
        for _s0 in _td:
            if _as_str(_as_structdef_node(_s0).name) == name:
                return
        _sdef = None
        try:
            _sdef = gen._find_imported_struct(module, name)
        except Exception:
            _sdef = None
        if _sdef is None:
            # `_find_imported_struct` answers only for a module the loader
            # has already materialized in this gen; `imported_symbols` can
            # name a module whose source is in the parse cache but not in
            # that registry yet. Fall back to the parsed source itself.
            try:
                _stmts0 = gen._parsed_import(module)[2] or []
            except Exception:
                _stmts0 = []
            for _c0 in _stmts0:
                if (isinstance(_c0, gimple_ctypes.StructDef)
                        and _as_str(_c0.name) == name):
                    _sdef = _c0
                    break
        if _sdef is None:
            try:
                _hm = gen._find_struct_home_module(module, name)
            except Exception:
                _hm = None
            if _hm:
                try:
                    _sdef = gen._find_imported_struct(_as_str(_hm), name)
                except Exception:
                    _sdef = None
        if _sdef is None:
            return
        _ms = []
        try:
            gen._struct_method_overload_ids(_sdef)
            _ms = _sdef.methods
        except Exception:
            _ms = []
        _td.append(gimple_ctypes.StructDef(
            name=name, fields=_sdef.fields, methods=_ms))
    except Exception:
        pass


def _note_struct_typedef_once(gen, name: str, module: str) -> None:
    """`_ensure_struct_typedef_for_home`, memoized by name — this rides the
    struct-method symbol composer, which every call site invokes."""
    _done = getattr(gen, '_alias_typedef_done', None)
    if _done is None:
        _done = set()
        gen._alias_typedef_done = _done
    if name in _done:
        return
    _done.add(name)
    _ensure_struct_typedef_for_home(gen, module, name)


def _struct_method_csym(gen, struct_name: str, method_name: str, overload_id: str) -> str:
    """The one composer every struct-method symbol site should call:
    {qualifier_}StructName_method{overload_id}, qualifier omitted when
    the struct has no real module identity (see
    _struct_method_qualifier). Mirrors _func_csym's existing shape/trick
    for free functions (see gimple_codegen.py's _func_csym): mirrors
    func_return_types/func_param_types from the bare (unqualified)
    mangled key onto the newly-qualified key via setdefault, so any
    lookup still keyed by the historical bare mangled string keeps
    resolving — no call site needs a simultaneous flag-day rename."""
    qualifier = gen._struct_method_qualifier(struct_name)
    if qualifier and not _struct_is_local(gen, struct_name):
        # A QUALIFIED symbol means the struct belongs to another module, so
        # this section needs a prototype for it (see
        # `_ensure_struct_typedef_for_home`).
        _hm = (getattr(gen, '_imported_struct_home', None) or {}).get(struct_name)
        if _hm:
            _note_struct_typedef_once(gen, struct_name, _as_str(_hm))
    bare = f"{struct_name}_{gimple_ctypes._safe_name(method_name)}{overload_id}"
    if not qualifier:
        return bare
    qualified = f"{qualifier}_{bare}"
    if bare in gen.func_return_types:
        gen.func_return_types.setdefault(qualified, gen.func_return_types[bare])
    if bare in gen.func_param_types:
        gen.func_param_types.setdefault(qualified, gen.func_param_types[bare])
    if hasattr(gen, '_mangled_signature_ctypes') and bare in gen._mangled_signature_ctypes:
        gen._mangled_signature_ctypes.setdefault(qualified, gen._mangled_signature_ctypes[bare])
    return qualified

def _struct_method_csym_static(qualifier: str, struct_name: str, method_name: str, overload_id: str) -> str:
    """Pure version of _struct_method_csym reflect.py can call with no
    GimpleGen instance in hand — mirrors overload_suffix_for's existing
    @staticmethod pattern (see gimple_codegen.py's overload_suffix_for),
    used the same way _func_export_csym mirrors _func_csym for free
    functions. No setdefault mirroring here: reflect.py only needs the
    symbol STRING to embed in the reflection table, not a live lookup
    table to maintain."""
    bare = f"{struct_name}_{gimple_ctypes._safe_name(method_name)}{overload_id}"
    return f"{qualifier}_{bare}" if qualifier else bare


def _gen_struct_method(gen, struct_name: str, node: gimple_ctypes.FunctionDef, overload_id: str = '',
                       forward=None) -> str:
    """Emit one struct method's C definition.

    `forward`: None for an ordinary body, or `(home module ref, defining
    struct name)` for a FORWARDER — a method node the per-file inheritance
    merge grafted in from a base class of ANOTHER file. The bug doc
    CODEGEN_perfile_subclass_of_imported_class.md is deleted with the fix;
    pin: test_codegen_perfile_subclass_of_imported_class.py. A forwarder
    keeps this function's whole signature machinery (the prototype, the
    registered param/return tables and the call sites all read the same
    state, so the definition cannot drift from them) and replaces only the
    body: instead of recompiling the node — which is written against its
    HOME module's scope and would read this unit's unbound globals as 0,
    call this unit's missing functions through the weak stub and construct
    this unit's missing classes to nothing — it passes straight through to
    the definer's own symbol, which the definer compiles once in its own
    scope and which this TU's materialization pass has declared.
    """
    gen._reset_func(node.body, node.params,
                    param_defaults=getattr(node, 'param_defaults', None),
                    default_none_params=ginf.param_default_none_names(
                        gen, node,
                        f"{struct_name}_{_as_str(node.name)}{overload_id}"),
                    none_default_params=(
                        ginf.param_none_default_word_names(
                            gen, node,
                            f"{struct_name}_{_as_str(node.name)}{overload_id}")
                        | ginf.param_none_box_question_params(gen, node)),
                    mixed_field_params=ginf.param_mixed_field_names(
                        gen, f"{struct_name}_{_as_str(node.name)}{overload_id}"),
                    bigint_params=ginf.param_bigint_names(
                        gen, f"{struct_name}_{_as_str(node.name)}{overload_id}"))
    # Per-function, same reason and same placement as gen_func's.
    gen._inlined_lambdas = {}
    gen._reset_no_candidates()
    # In an elaborated generic instantiation, `@__allow_legacy_custom_self_type`
    # methods may be specialization overloads whose `self` type targets a
    # different instantiation than the one being compiled (e.g. an
    # OptionalReg[Pointer[...]] guard compiled while instantiating
    # OptionalReg[DevT]). Their `comptime assert(False)` / `constrained[False]`
    # poison-pill guards are correct when selected but false positives here.
    # Suppress comptime diagnostic escalation in that narrow context only.
    # Also track custom-self methods generally: a literal `False` guard in a
    # custom-self overload is a poison pill for specialization dispatch and
    # must not fail template/module compilation (only meaningful when the
    # overload is actually selected/instantiated).
    _suppress_inapplicable = False
    _is_custom_self = False
    for _d in (getattr(node, 'decorators', None) or []):
        _dn = _d if isinstance(_d, str) else (
            getattr(_d, 'name', None) if not isinstance(_d, gimple_ctypes.CallExpr)
            else (getattr(getattr(_d, 'func', None), 'name', None)))
        if _dn == '__allow_legacy_custom_self_type':
            _is_custom_self = True
            break
    if _is_custom_self and getattr(gen, '_is_elaborated_instantiation', False):
        _suppress_inapplicable = True
    # Seed container element types for this method's params and locals —
    # gen_func does both of these (the cross-call `_param_elem_types`
    # contract at its `_pe` seeding, and `_scan_container_elems` for
    # locals) and a method body got NEITHER, so a list handed to a method
    # (`self.q.backward(gq, n)`) was read back with mojo_list_get_int
    # whatever the caller stored: for a list of doubles that is the raw
    # IEEE-754 bit pattern flowing on as an ordinary int64_t — silently
    # wrong, exit 0. Keyed by the QUALIFIED `Struct_method` name the
    # call-site pre-pass records under.
    _seed_annotated_param_elem_types(gen, node)
    _mkey = f"{_as_str(struct_name)}_{_as_str(node.name)}"
    _mpe: dict = getattr(gen, '_param_elem_types', {}).get(_mkey, {})
    for _mbare0 in _mpe:
        _mbare = _as_str(_mbare0)
        _mpe_v = _mpe[_mbare]
        _me = _as_str(_mpe_v[0])
        _mne = _as_str(_mpe_v[1])
        if _me:
            _elem_put(gen, _mbare, _me)
            if _mne:
                gen._nested_elem_types[_mbare] = _mne
    # ...and the dict-VALUE half, same reason, same qualified key. Without it a
    # method handed a `{'k': 'v'}` reads that slot back as an integer.
    _mpmx = getattr(gen, '_param_nested_mixed', {}).get(_mkey, ())
    for _mpmx_bare in _mpmx:
        gen._nested_mixed_names.add(_as_str(_mpmx_bare))
    _mpdv: dict = getattr(gen, '_param_dict_val_types', {}).get(_mkey, {})
    for _mbare20 in _mpdv:
        _mbare2 = _as_str(_mbare20)
        _mpdv_v = _as_str(_mpdv[_mbare2])
        if _mpdv_v:
            gen._dict_val_types[_mbare2] = _mpdv_v
    _mloc_elem, _mloc_nested, _mloc_dict_val = gen._scan_container_elems(node.body)
    for _mv in _mloc_elem:
        gen._elem_types.setdefault(_as_str(_mv), _as_str(_mloc_elem[_mv]))
    for _mv2 in _mloc_nested:
        gen._nested_elem_types.setdefault(_as_str(_mv2), _as_str(_mloc_nested[_mv2]))
    for _mv3 in _mloc_dict_val:
        gen._dict_val_types.setdefault(_as_str(_mv3), _as_str(_mloc_dict_val[_mv3]))

    # Seed container element types for this method's params and locals —
    # gen_func does both of these (the cross-call `_param_elem_types`
    # contract at its `_pe` seeding, and `_scan_container_elems` for
    # locals) and a method body got NEITHER, so a list handed to a method
    # (`self.q.backward(gq, n)`, `Linear.forward(x, cache)`) was read
    # back with mojo_list_get_int regardless of what the caller stored:
    # for a list of doubles that is the raw IEEE-754 bit pattern flowing
    # on as an ordinary int64_t — silently wrong, exit 0. Same two seeds,
    # same helpers, keyed by the QUALIFIED `Struct_method` name the
    # pre-pass records under.
    # Set module context for global field access -- mirrors the identical
    # line in gen_func/_gen_toplevel (this method was missing it entirely).
    # Without this, `self._current_module_ctx` keeps whatever value the
    # PREVIOUS gen_func/_gen_toplevel call in this same GimpleGen instance
    # happened to leave it at (or its "" __init__ default, read as "root"
    # via the `self._current_module_ctx or "root"` fallback used at every
    # write-target resolution site) -- stale, order-dependent state that
    # is correct only by coincidence. Concretely: a class whose methods
    # are the FIRST thing processed in a module's own recursive compile
    # (e.g. typing.py's `_LazyAnnotationLib`, defined right after the
    # module's `__all__` list, before any ordinary function or executed
    # module-level statement) generated its `global` write-target (see
    # _gen_stmt_AssignStmt's `_func_declared_globals` branch) against
    # `_root_globals` instead of `_typing_globals` -- "struct
    # '_root_toplev' has no member named '_lazy_annotationlib'" at gcc
    # -fsyntax-only stage. Confirmed via direct `.ci` inspection on a
    # `fire.py build .../Lib/glob.py` run (typing.py transitively
    # imported): `typing__LazyAnnotationLib___getattr__`'s body wrote
    # `_root_globals._lazy_annotationlib = ...` even though the function
    # itself is correctly module-qualified "typing__"-prefixed and
    # `_typing_toplev`'s struct definition genuinely has that field. Same
    # class of bug (and identical fix shape: target
    # `self._current_module_ctx` directly) as the write-side misrouting
    # fixed for AssignStmt/MultiAssignStmt/_write_dest -- see
    # bugs/hard/CODEGEN_module_globals_cross_contamination_via_imported_
    # stmts.md's history -- just a 4th call site (struct/class methods)
    # that fix's audit didn't cover because it never SET the context in
    # the first place, rather than consulting the wrong (shared,
    # first-writer-wins) map.
    gen._current_module_ctx = gen.module_name if len(gen.module_name) > 0 else "root"
    # Per-lexical-scope import tracking: a method body is its own lexical
    # scope (its own local `from X import ...` statements shadow the
    # module-level same-named bindings).
    _method_scope = gen._push_import_scope()
    gen._collect_body_import_bindings(node.body, _method_scope)
    # Key by overload so overloaded methods don't share closure state (each
    # overload's lifted closures + capture env are distinct).
    gen.current_func_name = f"{struct_name}_{node.name}{overload_id}"
    # A `__repr__` (and a `__str__`, whose runtime twin the str shim frees the
    # same way) starts out owning its result, and every `return` in its body
    # can revoke that (see `_gen_stmt_ReturnStmt`). The shim reads the answer
    # once the body is done. Only the plain overload is the shim's dunder; an
    # overloaded one never gets this entry.
    if _as_str(node.name) in ('__repr__', '__str__') and not overload_id:
        gen._repr_returns_fresh[gen.current_func_name] = True
    gen._current_func_node = node
    gimple_exprtypes.record_bool_params(gen, node)
    gen._current_struct_name = struct_name  # for Self() constructor call lowering
    # Seed param types for pre-pass inference
    for i, (pname, ptype) in enumerate(node.params):
        # Strip Mojo parameter modifiers (inout, borrowed, etc.)
        bare = gimple_ctypes._strip_mojo_param_modifiers(pname.lstrip('*'))
        if pname == 'self':
            _var_put(gen, 'self', f"{struct_name} *")
            gen._actual_types['self'] = f"{struct_name} *"
        elif pname.startswith('*'):
            _var_put(gen, bare, 'MojoList *')
            gen._actual_types[bare] = 'MojoList *'
        else:
            if _ann_absent(ptype):
                ctype = gen._resolve_type(ptype)
                # The cross-call refinement (Pass 1.3e: every call site passes a
                # string / float) is what the definition's signature declares, so
                # the return-type inference below must read the parameter as it.
                _refined = gen._inferred_param_types.get(
                    f"{struct_name}_{node.name}", {}).get(pname)
                if (gimple_ctypes.TypeLattice.is_cstr(_refined) or gimple_ctypes.TypeLattice.is_double(_refined)):
                    ctype = _refined
                # S4 (FIRE_TSOLVE_PARAMS=1): the same solver decision the signature made.
                ctype = _solver_param_adoption(gen, pname, node, ctype, struct_name)
            else:
                ctype = gen._param_ctype(pname, ptype, node,
                                         self_struct=struct_name)
            _var_put(gen, bare, ctype)
            if not gimple_ctypes.TypeLattice.is_word(ctype):
                gen._actual_types[bare] = ctype
            pst = gen._param_struct_name(ptype)
            if pst:
                gen._param_struct_types[bare] = pst

    _locked_key = f"{struct_name}_{node.name}"
    _slpt: set = set(getattr(gen, '_selfhost_locked_param_types', None) or ())
    if (_locked_key in _slpt
            and _locked_key in gen.func_return_types):
        # Self-hosting bootstrap: the frozen GimpleGen signature table
        # (gimple_gen_funcs._selfhost_gimplegen_frozen_sigs, applied in
        # gen_module_impl) is authoritative for every `GimpleGen_*` symbol.
        # Emit the definition against it so it matches the forward decl
        # every temp_gen derived from the same table.
        ret_type = gen.func_return_types[_locked_key]
    elif node.return_type:
        # A method returning a bracketed generic instantiation of its OWN
        # enclosing struct (e.g. UnsafePointer.as_any_origin() -> UnsafePointer[
        # Self.type, AnyOrigin[mut=Self.mut], address_space=Self.address_space])
        # hits _mojo_type's hardcoded builtin-pointer-name shortcut (meant for
        # ordinary *uses* of these generic types elsewhere, e.g. a field
        # annotated UnsafePointer[Int]) and silently defaults to int64_t,
        # since the complex bracket contents aren't a simple type. Recognize
        # this specific case narrowly — only when the return annotation's
        # base name is literally this struct's own name AND the struct is
        # one of the pointer-family types actually represented as a real
        # struct pointer — rather than in _resolve_type generally (shared
        # by all parameter resolution; a broader fix there previously
        # mistyped sibling parameters like `other: UnsafePointer[...]`
        # that rely on the existing boxed-pointer representation), and
        # rather than for ANY self-referencing struct (tried that too:
        # broke SIMD, which returns bracketed Self-generics like
        # `SIMD[target, Self.size]` but is represented as a boxed scalar,
        # not a struct pointer — forcing `SIMD *` there broke every
        # SIMD-returning method).
        _self_ptr = self_pointer_return_ctype(struct_name, node.return_type)
        if _self_ptr is not None:
            ret_type = _self_ptr
        else:
            # `-> Self.Element`: resolve through the struct's comptime_aliases
            # first (see module_gen's Pass-2b-bis and _gmp_register_method_sigs
            # fixes). `_resolve_type` has no struct context and erases
            # 'Self.Element' to int64_t.
            _ret_ann_m = node.return_type
            if isinstance(_ret_ann_m, str):
                _ret_trim_m = _ret_ann_m.strip()
                _self_attr_m = ''
                if _ret_trim_m.startswith('Self.'):
                    _self_attr_m = _ret_trim_m[5:]
                elif _ret_trim_m.startswith(f"{struct_name}."):
                    _self_attr_m = _ret_trim_m[len(struct_name) + 1:]
                if _self_attr_m.isidentifier():
                    _sd_m = getattr(gen, '_struct_name_owner', {}).get(_as_str(struct_name))
                    if _sd_m is not None:
                        _aliases_m = getattr(_sd_m, 'comptime_aliases', None) or {}
                        _seen_m = set()
                        _res_m = None
                        while _self_attr_m in _aliases_m and _self_attr_m not in _seen_m:
                            _seen_m.add(_self_attr_m)
                            _an_m = _aliases_m[_self_attr_m]
                            _at_m = _an_m.name if isinstance(_an_m, IdentExpr) else ''
                            if _at_m.startswith('Self.'):
                                _self_attr_m = _at_m[5:]
                                continue
                            if _at_m:
                                _res_m = _at_m
                            break
                        if _res_m:
                            _ret_ann_m = _res_m
            ret_type = gen._resolve_type(_ret_ann_m)
            # Part 4: a `Tuple[...]` return needs the SAME body-sensitive
            # decision the signature pass made — the `bounds()` family
            # builds its tuple as a runtime (list-backed) tuple literal
            # (value a `MojoList *`; returning the synthesized struct
            # would cast a list pointer — invalid C), and only a body
            # that declares a `var <x>: Tuple[...]` local (zip's
            # `__next__`) hands the struct back by value. Without this,
            # this definition pass would overwrite the signature pass's
            # `MojoList *` back into `func_return_types` with the raw
            # `_resolve_type` answer, and the prototype (which reads
            # that table) would declare a struct return whose typedef
            # is no longer emitted (`unknown type name 'MojoTuple_...'`).
            if (isinstance(ret_type, str)
                    and ret_type.startswith('MojoTuple_')
                    and not _body_builds_struct_tuple(
                            getattr(node, 'body', None))):
                ret_type = 'MojoList *'
    else:
        # Seed inferred LOCAL var types so `return <local>` where the
        # local holds a pointer value (e.g. a bytes accumulator built
        # from a sliced self.<field> + `+=`, or the plain
        # `t = self.<field>; return t`) infers the real C return
        # type instead of int64_t — otherwise the definition's declared
        # return type disagrees with the body (which declares the local
        # correctly from _inferred_var_types) and every caller treats
        # the returned pointer as a scalar. COMPILE_FAIL_zipfile. The
        # rule is `gimple_ctypes._seedable_local_ctype`, shared by all three
        # call sites (not three private whitelists).
        ret_type = method_measured_ret(gen, node)
        # S3 (doc/TYPE_SOLVER.md): the same adoption a free function gets,
        # for a method the solver keys `Cls.m`. An overload set keeps its measured
        # answer (only the canonical overload is the bare name's own). `body=` lets
        # the `erased` arm apply (`method_erased_word`, decided once in the pre-pass).
        if len(_as_str(overload_id)) == 0:
            _mkey_s = f"{_as_str(struct_name)}.{_as_str(node.name)}"
            ret_type = _adopt_solver_refinement(
                gen, _mkey_s, _mkey_s, ret_type,
                body=node.body if method_erasable(node.name) else None)

    gen.func_ret_type = ret_type
    gen.current_func_ret_ann = (
        node.return_type if isinstance(node.return_type, str) else '')
    # Sync so forward declarations (Phase 2b) match Phase 2a inference.
    # Store BOTH the base name (for single-overload lookups) and the
    # per-overload keyed name (so multi-overload methods don't clobber each other).
    bare_key = f"{struct_name}_{node.name}"
    gen.func_return_types[bare_key] = ret_type
    if overload_id:
        gen.func_return_types[f"{bare_key}{overload_id}"] = ret_type
    # Also update the (possibly module-qualified) key so _emit_call's
    # func_return_types lookup (which uses the qualified symbol name)
    # sees the correct return type — Pass 1b set the bare key to the
    # _resolve_type fallback (int64_t for unresolved generics), and
    # _struct_method_csym's setdefault already copied that stale value
    # into the qualified key; without this overwrite, _emit_call would
    # create a result temp with the wrong type.
    qualifier = gen._struct_method_qualifier(struct_name)
    if qualifier:
        qualified_key = f"{qualifier}_{bare_key}"
        gen.func_return_types[qualified_key] = ret_type
        if overload_id:
            gen.func_return_types[f"{qualifier}_{bare_key}{overload_id}"] = ret_type

    solver = gimple_solvers.LayoutSolver(gen.struct_field_types)
    gen._struct_layout = solver.solve(node.params, node.body)

    # See the free-function path's identical call: a by-reference capture
    # target among this method's parameters must be declared under a second
    # C name, and that has to be decided before `param_strs` is built.
    gen._plan_mut_captured_params(node, gen.current_func_name)

    method_full_name = f"{struct_name}_{node.name}"
    has_varargs = gimple_ctypes._params_have_vararg(node.params)
    param_strs = []
    if has_varargs:
        # Keep self + any fixed params before *args, then pack the rest; e.g.
        # __call__(self, interpreter, *args) must keep `interpreter`.
        gen.func_param_types[method_full_name] = [
            gimple_ctypes.c_client_callable_ctype(t)
            for t in gen._signature_ctypes(node.params, node, struct_name)
        ]
    # Prefer THIS overload's own suffixed entry (registered in Pass 2b-bis,
    # gimple_codegen.py's per-struct-method overload-candidate pass) over
    # the bare/unsuffixed key. A later pre-pass (~line 10907, "CRITICAL:
    # must happen before Phase 2a") writes the bare key unconditionally for
    # every method sharing a name — last overload processed wins — so for
    # an overloaded method the bare key can hold a DIFFERENT overload's
    # param types entirely (confirmed: Logger.log(x: Int) vs
    # Logger.log(x: String) both ended up compiled with `x` as char*,
    # corrupting the Int overload's own body). The suffixed key is always
    # this specific overload's real signature.
    _suffixed_params = gen.func_param_types.get(f"{method_full_name}{overload_id}")
    hardcoded_params = (_suffixed_params if _suffixed_params is not None
                         else gen.func_param_types.get(method_full_name, []))
    seen_varargs = False
    _m_boxed: set = set((getattr(gen, '_param_box_names', None) or {}).get(
        method_full_name) or ())
    # The self-hosted compiler's frozen `class GimpleGen` signature table is
    # authoritative for this synthetic class, exactly as it is for the method
    # EXTERNS (`gen_module_impl`'s `_imported_typedef_structs` loop installs
    # the same rows). The definition's parameter loop below otherwise prefers
    # `func_param_types[<Struct>_<method>]`, which a pass can have filled
    # before the table existed / with its own inference — that is how
    # `GimpleGen__pack_kwargs_slot_call` got an `int64_t call_has_spread`
    # definition and a `_Bool` extern (two prototypes, a hard gcc error in
    # the whole closure; `_pack_vararg_trailing_params` was the same).
    # Reading the row HERE, where the emitted prototype is built, makes the
    # definition agree by construction.
    _fz_pcs = None
    if _as_str(struct_name) == 'GimpleGen':
        _fz_all = getattr(gen, '_selfhost_gimplegen_sigs', None)
        if _fz_all:
            _fz_row = _fz_all.get(f"GimpleGen_{_as_str(node.name)}")
            if _fz_row:
                _fz_pcs = _as_list(_fz_row[1])
    for i, (pname, ptype) in enumerate(node.params):
        # Strip Mojo parameter modifiers (inout, borrowed, etc.)
        bare = gimple_ctypes._strip_mojo_param_modifiers(pname.lstrip('*'))
        _fz_ctype = None
        if _fz_pcs is not None and i < len(_fz_pcs):
            _fz_ctype = _as_str(_fz_pcs[i])
        if _fz_ctype is not None:
            ctype = _fz_ctype
        elif pname == 'self':
            ctype = f"{struct_name} *"
        elif pname.startswith('**'):
            # **kwargs: a real MojoDict* parameter (forwarding pattern)
            _var_put(gen, bare, 'MojoDict *')
            param_strs.append(f"MojoDict * {bare}")
            continue
        elif pname.startswith('*'):
            if seen_varargs:
                continue
            seen_varargs = True
            ctype = 'MojoList *'
        elif ptype == 'Self':
            # A non-self parameter typed `Self` (e.g. the keyword copy ctor
            # `__init__(out self, *, copy: Self)`) is a pointer to this struct.
            ctype = f"{struct_name} *"
        elif ptype and ptype.split('[', 1)[0].split('.')[0].strip() in gen._imported_struct_names:
            # An explicit imported-struct parameter (info: CompiledFunctionInfo)
            # is authoritative — use the struct pointer, not a type a sibling
            # overload clobbered onto the shared base key.
            ctype = f"{ptype.split('[', 1)[0].split('.')[0].strip()} *"
        elif bare in _m_boxed:
            # Stage 5c: a parameter whose call sites pass a `None`/bool
            # literal (or a mixed field store) is the TAGGED WORD, even
            # though the pass that filled `func_param_types` ran before that
            # evidence existed and recorded the usage-inferred `char *`. The
            # call sites box the argument (`_box_param_call_args`), so the
            # definition must declare the word the argument really is.
            ctype = 'int64_t'
        elif (hardcoded_params and '...' not in hardcoded_params and i < len(hardcoded_params)
              and not (i == 0 and pname != 'self'
                       and hardcoded_params[i] == f"{struct_name} *")):
            # The guard skips a self-pointer leaked onto a non-self first param
            # from a sibling instance overload sharing this method's base key
            # (e.g. static fetch_add(ptr) vs instance fetch_add(self) on Atomic).
            hc_ctype = hardcoded_params[i]
            ctype = hc_ctype
        else:
            if _ann_absent(ptype) and hasattr(gen, '_inferred_param_types'):
                if method_full_name in gen._inferred_param_types and bare in gen._inferred_param_types[method_full_name]:
                    ctype = gen._inferred_param_types[method_full_name][bare]
                else:
                    ctype = gen._resolve_type(ptype)
            else:
                ctype = gen._param_ctype(pname, ptype, node,
                                         self_struct=struct_name)
        # A callable-valued parameter is typed `std::function<...>` for C++
        # coroutine units, but a C-emitted method spells it as the runtime's
        # boxed word.
        ctype = gimple_ctypes.c_client_callable_ctype(ctype)
        _var_put(gen, bare, ctype)
        # Register in _actual_types so _get_actual_type resolves the real
        # type for for-loop iterables and other dispatch paths. Must happen
        # for ALL params, not just the else branch, because GimpleGen
        # methods hit hardcoded_params first and never reach the else branch.
        if not gimple_ctypes.TypeLattice.is_word(ctype):
            gen._actual_types[bare] = ctype
        # Record the semantic struct identity of a known-struct param so
        # member access can cast through the right struct pointer even
        # when the ABI boxed the param to a generic scalar (see
        # _param_struct_name / _lower_MemberExpr).
        pst = gen._param_struct_name(ptype)
        if pst:
            gen._param_struct_types[bare] = pst
        safe_bare = gen._param_safe_name(bare)
        if safe_bare != bare:
            gen._c_names[bare] = safe_bare
            _var_put(gen, safe_bare, ctype)
        # The method twin of gen_func's float/word mark: a method whose
        # return is a `double` is called through its bound-method wrapper
        # with the word ABI (see `module_gen._word_entry`), so its word
        # parameters are boxes on the way in.
        _mark_float_ret_word_param(gen, pname, bare, safe_bare, ctype)
        # See the free-function path's identical branch: a by-reference
        # capture target is declared under a second C name so its heap box
        # can carry the source-level one.
        param_strs.append(
            f"{ctype} {gen._mut_boxed_param_c[bare]}"
            if bare in gen._mut_boxed_param_c else f"{ctype} {safe_bare}")

    # The DEFIVER's own parameter count, snapshotted before the threaded
    # additions below: a forwarder's forwarded call passes exactly these
    # (node.params is the definer's FunctionDef — the merge grafted the
    # node in as-is), and the definer's symbol does not take this unit's
    # threaded comptime arguments.
    _fw_nparams = len(param_strs)
    # Thread any function-typed, actually-used comptime bracket
    # parameter(s) through as ordinary trailing C parameters (opaque
    # callable pointers) — see _method_threaded_comptime_params'
    # docstring / bugs/CODEGEN_device_context_captured_function_
    # parameter_closures_broken.md's Repro 1. Call sites append the
    # matching bracket argument as an extra positional arg (see
    # _lower_call's "obj.method[...]" branch), so this signature and
    # that call-site lowering must stay in lockstep.
    for _cp_name in gen._method_threaded_comptime_params.get((struct_name, node.name), {}).get(overload_id, []):
        _var_put(gen, _cp_name, 'int64_t')
        param_strs.append(f"int64_t {_cp_name}")

    params_str = ', '.join(param_strs) if param_strs else 'void'
    mangled    = gen._struct_method_csym(struct_name, node.name, overload_id)
    gen._current_method_csym = mangled

    gen._seed_mut_captured_local_types(gen.current_func_name)
    gen._seed_addressed_locals(node.body)
    # Same prologue box-allocation contract as the plain-function path
    # above (see _emit_mut_local_box_allocs's docstring).
    gen._emit_mut_local_box_allocs(node)

    gen._emit_label("bb_2")
    gen._genexp_narrow_names = set()
    gen._genexp_list_locals = {}
    gen._seed_genexp_list_narrowing(node)
    # A method body is analyzed and freed exactly like a plain function's: its
    # locals are the same kind of local, `self` is a parameter (never a
    # candidate), and a store into `self.x` is an escape the analysis already
    # knows. The candidates computed here replace the empty set
    # `reset_no_candidates` left above.
    gen._begin_function(node)
    if not forward:
        gen._frame_enter(node)
        gen._cattr_restore_begin(node.body)
    else:
        # A forwarder runs none of the body: no runtime frame record (the
        # body's returns would be the only thing popping it, and there are
        # none — the single forwarded call is it), no class-cell save (the
        # body's `class` statements never run, so nothing repoints a cell).
        gen._frame_func = ''
        gen._cattr_restores = []
    if _suppress_inapplicable:
        gen._comptime_runtime_depth = getattr(gen, '_comptime_runtime_depth', 0) + 1
        gimple_ctypes._debug_note(
            f'suppressing comptime diagnostics in inapplicable custom-self '
            f'overload during elaboration: {struct_name}.{node.name}')
    if _is_custom_self:
        gen._in_custom_self_method = getattr(gen, '_in_custom_self_method', 0) + 1
    gen._in_struct_method_body = getattr(gen, '_in_struct_method_body', 0) + 1
    try:
        if not forward:
            for stmt in node.body:
                gen.gen_stmt(stmt)
                if getattr(gen, '_function_ended', False):
                    break
        else:
            # FORWARDER (CODEGEN_perfile_subclass_of_imported_class.md deleted
            # with the fix; design B): this method node was grafted in from a
            # base class of ANOTHER file, and its body is written against that
            # file's scope — its globals, its functions, its classes — none
            # of which are bound in this unit. Recompiling it here is wrong
            # by construction (a home-global read prints 0, a home function
            # call hits the weak "unavailable" stub, a home class
            # constructor raises), so the body is not compiled at all: the
            # single statement is a pass-through to the definer's own
            # symbol, which the definer compiles once in its own scope and
            # which this TU's materialization pass has declared with the
            # signatures the signature pass registers. `forward` is the
            # pool's definer-map entry (home module ref, defining struct
            # name); the symbol is the one the importer's existing
            # imported-class call sites compose — `_struct_method_csym`
            # over the materialized base, whose `_imported_struct_home`
            # entry the pool's materialization pass guarantees. The call
            # passes the DEFIVER's own parameters (the snapshot taken
            # before the threaded comptime additions, which belong to this
            # unit's call sites and are not part of the definer's
            # signature); `self` crosses as a `void *`, the one cast that
            # needs no typedef of the base (this TU may not carry one) and
            # converts to the definer's parameter pointer implicitly.
            _fw_home, _fw_sname = forward
            _fw_csym = gen._struct_method_csym(_fw_sname, node.name, overload_id)
            _fw_args: list = []
            _fw_i = 0
            while _fw_i < _fw_nparams:
                # param_strs entries are "<ctype> <cname>"; the C name is
                # the last token (a ctype never ends in a space).
                _fw_parts = _as_str(param_strs[_fw_i]).rsplit(' ', 1)
                _fw_cname = _fw_parts[len(_fw_parts) - 1]
                if _fw_i == 0 and _fw_cname == 'self':
                    _fw_args.append(gen._cast('void *', 'self'))
                else:
                    _fw_args.append(_fw_cname)
                _fw_i += 1
            if gimple_ctypes.TypeLattice.is_void(ret_type):
                gen._rt_void(_fw_csym, _fw_args)
            else:
                gen._ret(gen._rt_call(ret_type, _fw_csym, _fw_args))
    finally:
        gen._in_struct_method_body = getattr(gen, '_in_struct_method_body', 0) - 1
        if _is_custom_self:
            gen._in_custom_self_method = getattr(gen, '_in_custom_self_method', 0) - 1
        if _suppress_inapplicable:
            gen._comptime_runtime_depth = getattr(gen, '_comptime_runtime_depth', 0) - 1
    if not forward:
        gen._emit_fallthrough_frees(node)
        gen._cattr_restore_fallthrough(node)
    gen._cattr_restore_end()

    # Stage 5c: the implicit `return None` epilogue (gen_func's identical
    # block). A method whose return slot is proven scalar beside None reaches
    # the end of its body as the shared None box, not an uninitialised word.
    # A forwarder's return IS the definer's symbol's own answer (which
    # carried that unit's epilogue decision into its body), so the epilogue
    # is the definer's alone — emitting it here would be dead C after the
    # forwarded `return`.
    if (not forward
            and gimple_ctypes.TypeLattice.is_word(ret_type)
            and gimple_exprtypes._nid(node.body) in gen._mixed_return_bodies
            and ginf.body_may_fall_off(node.body)):
        gen._ret(gen._call_expr('int64_t', 'mojo_box_none', []))

    # Store per-overload param types so forward declarations can match definitions exactly
    param_ctypes_only = [s.rsplit(' ', 1)[0].strip() for s in param_strs]
    gen.func_param_types[mangled] = param_ctypes_only
    # Publish this DEFINITION's final signature for any IMPORTER's declaration
    # passes in the same whole-program compile (the
    # `_imported_typedef_structs` extern walk and
    # `_emit_struct_method_prototypes`, both of which also run in the ROOT for
    # a struct it merely imported). Those passes run in a different GimpleGen
    # whose `func_return_types`/`func_param_types` cannot carry this answer —
    # `gen_module_impl` replaces the return-type table per call — so without
    # this store they re-infer the method from their own state and can emit a
    # declaration that contradicts this definition (real: Python 3.15's
    # Lib/glob.py `_GlobberBase.special_selector` returns a captured nested
    # function, `MojoBoundMethod *` here vs the importer's `int64_t` default —
    # a hard gcc "conflicting types" in the shared TU). The pair stored is
    # exactly what this unit's own prototype and definition used.
    _hsms = getattr(gen, '_home_struct_method_sigs', None)
    if _hsms is not None:
        # A COPY: `param_ctypes_only` is the same list object other passes keep refining
        # in place (call-site evidence), and a record an importer reads later must be the
        # signature this unit's prototype and definition used, not whatever that list
        # became afterwards (the `ParamFlow.use_ok` `FunctionDef *` -> `int64_t` stub conflict).
        _hsms[mangled] = (ret_type, list(param_ctypes_only))

    # See _reset_func's own comment on `_func_used_setjmp`: a method
    # whose body emitted a real `setjmp` (try/except, or a `with`
    # using `__exit__`) must NOT be tagged `__GIMPLE` -- gcc -fgimple
    # never gives such a body's setjmp the "returns-twice" CFG
    # treatment a later `longjmp` needs, causing an unconditional
    # runtime segfault. Fall back to gen_func's existing LENIENT
    # (non-`__GIMPLE`) path for exactly those bodies; every other
    # method keeps `__GIMPLE` unchanged.
    # The tag goes in FRONT of the return type (declaration-specifier
    # position): after it (`C * __GIMPLE f`) gcc -fgimple ignores the tag
    # for a pointer return and the body is never GIMPLE-checked.
    _sig_kw = '' if gen._func_used_setjmp else '__GIMPLE '
    _body_lines = ginf.body_text(gen)
    lines = [
        f"{_sig_kw}{ret_type} {mangled} ({params_str})",
        "{",
        *gen.decls,
        *_body_lines,
        "}",
    ]
    gen._pop_import_scope()
    return '\n'.join(lines)

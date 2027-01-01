# Moved from gimple_gen_resolve.py - gimple C/GIMPLE backend (mojo/backend_gimple).
# Shared analysis lives in mojo/middle/*; this file is emission.
"""GimpleGen resolution: generics elaboration, imports/linking, closures, reset.

Function-extraction architecture: former GimpleGen methods as
module-level functions taking `gen` first; delegates remain on
the class; cross-module references are qualified.
"""
from __future__ import annotations

import os
import re

# Gated determinism tracing hook (see determinism_trace.py's module docstring
# and HOW-TO-DEBUG.html section 8b). `_DTRACE_ON` is read ONCE, here, so the
# per-call check in `_new_val` (the temp-allocation chokepoint every emitted
# statement flows through) is a single dead bool branch when tracing is off —
# no I/O, no allocation, and no perturbation of the heap layout being
# measured. Set `MOJO_TRACE=1` (and optionally `MOJO_TRACE_FILE=<path>`) to
# switch the iota+xorshift64 stream on for a directed divergence hunt.
import determinism_trace as _dtrace

from fire_compiler import for_target_is_tuple, for_target_single_name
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
    _as_str, _sms_key,
    _as_assignstmt_node, _as_vardecl_node, _as_multiassignstmt_node,
)
import regex_compile
import mlir
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _elem_name
from mojo.middle.types import _var_put
from mojo.middle.types import _elem_put
from mojo.middle.module_parse import parse_module_source
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
# The arm-liveness RULE (`live_branch_bodies`) is shared with the do_imports
# closure collector in `mojo.middle.module_shared`; only the condition FOLDER
# differs (this scan has a `gen`). `comptime` is a leaf, so this edge cannot
# close the `gimple_codegen` cycle the header warns about.
import mojo.middle.comptime as comptime_eval
import mojo.middle.float8_dtype as _float8_dtype
import gimple_codegen
import mojo.middle.rt_call as rt_call
import mojo.ir.build as build
import mojo.backend_gimple.emit_methods as gmp
import mojo.backend_gimple.emit_calls as ggc
import mojo.backend_gimple.emit_infra as ginf
import mojo.backend_gimple.emit_exprs as gex

# Re-export shared helpers from mojo.middle.resolve_shared via explicit imports.
# (Was globals().update(dir(_shared)); self-hosted globals() is a
# weak stub returning NULL — see runtime/fire_runtime.c _globals.)
from mojo.middle.funcs_shared import _scan_from_imports_flat
from mojo.middle.resolve_shared import *  # noqa: F401,F403
from mojo.middle.resolve_shared import (
    _as_assignstmt_node, _as_multiassignstmt_node, _as_str, _as_vardecl_node, _calls_in_stmts, _closure_value_locals,
    _collect_calls_in_stmt, _collect_local_container_elems, _collect_return_elems, _decode_str_literal_text, _dtrace, _eval_const,
    _infer_list_elem_type, _infer_local_var_types, _infer_return_elem_type, _scratch_dict_copy, _is_none_literal, _is_sys_stderr, _lbn_target_names,
    _lbn_walk, _module_const_int, _operand_is_dict, _parse_fstring_parts, _prepass_callee_key, _quick_type, _and_or_operand_type, _module_attr_call_return_type, _record_closure_alias,
    _refine_generic_return_type, _sms_key, _str_literal_to_slit, _subst_idents, _type_expr_to_ann
)
# The enumerate-loop element-read rule, shared with the `for` statement and
# `_gen_for_enumerate` (see its docstring in loops_shared).
from mojo.middle.loops_shared import loop_elem_needs_kinded_read, _tuple_unpack_slot_elems, _emit_boxed_slot_bind, _register_bare_tuple_target, _emit_enumerate_pair
# gimple_gen_coro is reached via `gimple_codegen.gimple_gen_coro` below,
# not a separate import of its own here -- see gimple_codegen.py's own
# module-level `import gimple_gen_coro` and its comment on why a
# function-local import (the pattern this used to follow) caused a real
# self-hosted whole-program redefinition collision.


def _locally_bound_names(gen, body: list, params: list = None) -> set:
    """Names bound as a LOCAL variable anywhere in this statement list,
    PLUS every parameter name — mirrors real Python's own scoping rule
    that any assignment target (or parameter) anywhere in a function
    makes that name local for the WHOLE function (even before its
    first lexical assignment), unless `global NAME` is declared. Used
    by _reset_func's global-container seeding (_global_elem_types/
    _global_dict_val_types) to avoid treating a LOCAL variable or
    PARAMETER that happens to share a global container's bare name as
    if it were still that global — see bugs/hard/CODEGEN_reset_func_
    wipes_global_container_type_inference.md's shadowing edge case
    (two real, confirmed segfaults without this guard: a local
    `path_separators = [42, 43]` and a parameter `def f(path_
    separators):`, both inheriting the global `path_separators`'s
    seeded char* element type instead of their own real types).

    Does NOT recurse into nested FunctionDef/LambdaExpr bodies (their
    own separate scope) or comprehension targets (scoped to the
    comprehension itself in real Python 3, never leaking to the
    enclosing function — this compiler's own comprehension lowering
    doesn't leak the loop variable into the enclosing scope either)."""
    bound: set = set()
    global_declared: set = set()
    for pname, _ in (params or []):
        bound.add(pname.lstrip('*'))

    _lbn_walk(bound, global_declared, body)
    return bound - global_declared


def _module_candidate_paths(gen, module_name: str) -> list:
    """`_module_candidate_paths_from` for the module the backend is compiling now."""
    return _module_candidate_paths_from(gen, module_name, getattr(gen, '_current_filename', None))


def _module_candidate_paths_from(gen, module_name: str, _importer) -> list:
    """Ordered candidate source-file paths for `module_name` (dotted or
    bare) — exactly the search-path/extension/dotted-package resolution
    logic `_compile_imported_module` uses to locate a `.py`/`.mojo`
    file, factored out so a caller that only needs to know WHETHER a
    module resolves to a real file (not compile it) reuses the exact
    same rules instead of re-implementing its own path-probing (see
    `_submodule_source_path`, used by `_gen_stmt_FromImportStmt` to
    distinguish a `from PKG import NAME` submodule from an ordinary
    symbol defined inside PKG's own source). Returns candidates in
    priority order; does not check existence — callers do that.
    """
    # Get the directory where gimple_codegen.py is located
    script_dir = os.path.dirname(os.path.abspath(__file__))

    # Look for module relative to the IMPORTING FILE's own directory and
    # the CWD first; only fall back to script_dir (this repo's own
    # top-level tool scripts — fire_compiler.py, elaborate.py, lexer.py,
    # parser.py, ast_nodes.py, ...) once neither has a match. This repo
    # ships several very generically-named top-level modules — of all
    # things, `parser.py` and `lexer.py` — because it IS a Mojo compiler.
    # Any external project that is itself compiler-adjacent (e.g. a
    # hand-written C++ parser in Mojo) is highly likely to define its own
    # same-named sibling module. Checking script_dir FIRST meant that
    # user module silently lost to this repo's unrelated same-named file
    # with no error — the user's real struct/fn definitions were never
    # even parsed, only whatever this repo's own file happened to define
    # under that name (see BUG-2026-014: `from parser import Parser`
    # resolved to gimple_codegen's own parser.py — which defines
    # TokenStream, not Parser at all — instead of the sibling
    # parser.mojo, and cross-module field access on the real Parser
    # struct failed because its fields were never registered).
    # Self-hosting the compiler on ITS OWN sources still works exactly as
    # before: those entry files (fire.py, gimple_codegen.py, ...) already
    # live IN script_dir, so their "importing file's own directory" IS
    # script_dir — it's just no longer checked ahead of a closer, more
    # specific match for everyone else.
    # Within one location, try .py first (the working Python reference
    # implementations), then .mojo (self-hosting versions) — but LOCATION
    # is the outer, primary priority: a real match in a closer/more
    # specific directory must win over an unrelated same-named file
    # merely because that one happens to be .py. Getting this backwards
    # (extension as the outer loop) meant ANY .py match anywhere — even
    # this repo's own unrelated script_dir/parser.py — was found before
    # EVERY .mojo location was even attempted, script_dir included
    # (BUG-2026-014).  Skip the mojo/ subdirectory (those .mojo files are
    # stale and use syntax the parser can't handle).
    extensions = ['.py', '.mojo']
    importer_dir = None
    if _importer:
        importer_dir = os.path.dirname(os.path.abspath(_importer))
    # RELATIVE imports (`from . import sibling` / `from ..pkg import mod`):
    # the parser keeps the leading dots in `module_name` (find_imports'
    # synthesized per-name candidates too: `from . import strutil` yields
    # both '.' and '.strutil'), and every candidate path below is built
    # by joining `module_name` into a search dir VERBATIM — so a
    # leading-dot name produced literal `<dir>/..strutil.py` filenames
    # that never exist. Relative imports therefore never resolved on the
    # compiled path at all (the INTERPRETER side has always handled them
    # — myinterpreter.py's execute_FromImportStmt level-based walk — so
    # any real-world Python package using intra-package imports silently
    # fell back from compilation to interpretation). Mirror the
    # interpreter's exact rule here: strip the dots to get the remaining
    # dotted suffix, count them as the level, anchor at the IMPORTING
    # FILE's own directory (the package directory containing it), and
    # walk up (level - 1) more parents; then resolve the remaining
    # suffix under that base exactly like an absolute name (flat file,
    # package __init__, and — for a genuinely dotted suffix — the
    # dotted-path forms below). A bare '.' (level 1, no suffix) names
    # the current package itself, i.e. its own __init__ source.
    # Names NOT starting with '.' are untouched — this only ever fires
    # for names that previously resolved to nothing, so no existing
    # resolution can change.
    _rel_level = 0
    if module_name.startswith('.'):
        _rel_suffix = module_name.lstrip('.')
        _rel_level = len(module_name) - len(_rel_suffix)
        if not _rel_suffix:
            # Bare package self-reference (`from . import X`): the names
            # live in the current package's own __init__ source.
            _rel_candidates = [('__init__', True)]
        else:
            _rel_candidates = [(_rel_suffix, False)]
        if importer_dir is None:
            return []
        _base_dir = importer_dir
        for _ in range(max(0, _rel_level - 1)):
            _base_dir = os.path.dirname(_base_dir)
        rel_mojo_paths = []
        for _suffix, _is_pkg_self in _rel_candidates:
            _parts = _suffix.split('.')
            _flat = '/'.join(_parts)
            for ext in extensions:
                rel_mojo_paths.append(os.path.join(_base_dir, f"{_flat}{ext}"))
            rel_mojo_paths.append(os.path.join(
                _base_dir, _flat, f"__init__.py"))
            rel_mojo_paths.append(os.path.join(
                _base_dir, _flat, f"__init__.mojo"))
            # A precompiled signature artifact stands in for a package whose
            # sources are gone (`fire.py precompile <pkg> -o <pkg>.mojoc`),
            # so it is tried only after every real source spelling.
            rel_mojo_paths.append(os.path.join(
                _base_dir, f"{_flat}.mojoc"))
        return rel_mojo_paths
    # Explicit `sys.path.insert(...)` directories win outright — the user
    # said "look here first" (see _record_sys_path_inserts) — then the
    # importing file's own directory, then ITS ANCESTOR directories
    # (nearest first, bounded — same bounded upward walk the INTERPRETER
    # side has always done for exactly the same reason: a nested package
    # member's imports are anchored at the package ROOT several levels up,
    # e.g. Lib/ctypes/macholib/dyld.py's `from ctypes.macholib.framework
    # import framework_info`, whose package root is .../Lib, two levels up
    # from the importing file's own directory — see myinterpreter.py's
    # matching search_dirs walk), then CWD and its parent, and only
    # then this repo's own installation directory as a last resort.
    search_dirs = list(gen._extra_search_paths)
    # Python 3 ABSOLUTE-import rule for a BARE name: a module inside a PACKAGE
    # does NOT search its own package directory — `import logging` in
    # `c_common/scriptutil.py` is the stdlib/installed `logging`, never the
    # sibling `c_common/logging.py` (that one is only reachable as
    # `c_common.logging`). Searching the importer's directory here compiled the
    # sibling under the BARE module name, so its own `import logging` became a
    # re-entrant self-import that the cycle guard skips, leaving module word 0 —
    # the c-analyzer's startup `AttributeError: getLogger`
    # (`_logging_toplevel` was `#line 9 .../c_common/logging.py`). Kept for:
    #   * RELATIVE imports (handled above, before this line); and
    #   * a FLAT importer (its directory has no `__init__.py`) — that is
    #     Python's script-directory behaviour this compiler has always
    #     supported (BUG-2026-014's sibling `parser.mojo`); and
    #   * the entry script's own directory, which IS sys.path[0] for every
    #     module of the program (`gen._entry_dir`).
    # Only the importer's OWN directory is dropped; the bounded ANCESTOR walk
    # below is kept for every importer, because it is what reaches a package
    # ROOT for a dotted absolute import from a nested package member (the
    # `Lib/ctypes/macholib/dyld.py` case in the comment below).
    _entry_dir = getattr(gen, '_entry_dir', '') or ''
    _importer_packaged = False
    if importer_dir:
        _importer_packaged = os.path.exists(
            os.path.join(importer_dir, '__init__.py'))
    _skip_importer_scope = bool(
        importer_dir) and _importer_packaged and (
            not _entry_dir
            or os.path.abspath(importer_dir)
            != os.path.abspath(_entry_dir))
    if importer_dir:
        if not _skip_importer_scope:
            search_dirs.append(importer_dir)
        _anc = os.path.dirname(importer_dir)
        for _ in range(6):
            if not _anc or _anc == '/':   # os.path.sep — opaque on the compiled path
                break
            search_dirs.append(_anc)
            _parent = os.path.dirname(_anc)
            if _parent == _anc:
                break
            _anc = _parent
    if _entry_dir and _entry_dir not in search_dirs:
        search_dirs.append(_entry_dir)
    search_dirs += ['.', '..', script_dir]
    # A CPython source checkout's `Lib/`, when the IMPORTING FILE is inside one.
    # Appended LAST on purpose: every directory above it is more specific — the
    # project's own tree, the CWD, this compiler's installation — so a name both
    # of those and CPython's `Lib` provide still resolves the way it did before,
    # and the ONLY thing that changes is a name nothing else provides. That is
    # the whole gap: `Lib` is a SIBLING of `Tools`, not an ancestor, so the
    # bounded upward walk above can never reach it from a `Tools/<tool>/x.py`
    # entry file and `import argparse` used to degrade to a receiver stub with
    # the source tree sitting right there on disk. Detection itself (and its
    # memo) lives in `imports.py` because this resolver's own `_find` needs the
    # same answer — see “The compiler has no way to see CPython's `Lib/` from an entry file outside it”.
    try:
        import imports as _imp_cpy
        _cpython_lib = _imp_cpy.cpython_lib_root(importer_dir) if importer_dir else None
    except Exception as e:
        _cpython_lib = None
        gimple_ctypes._debug_note(f'CPython Lib/ detection failed for {importer_dir!r}', e)
    if _cpython_lib:
        search_dirs.append(_cpython_lib)
    # A dylib-member module (`warnings`/`_py_warnings`/`argparse`/
    # `_colorize`, `build_stdlib_dylib.CPYTHON_DYLIB_MODULES`) reached from
    # a CLIENT compile whose importer sits nowhere near a CPython Lib:
    # the walk above can only find a checkout's `Lib/` from inside that
    # checkout, so a client in /tmp resolved `import warnings` to no
    # source at all -- `_find_symbol_home_pair` then could not walk
    # `warnings`' re-export to `_py_warnings`, and `warnings.simplefilter`
    # fell to the module-not-compiled marker stub although the dylib
    # defines it. Append the HOST Lib roots (the sysconfig anchor
    # `build_stdlib_dylib._cpython_lib_roots` uses, plus checkout anchors)
    # LAST, and only for a member name: any other module's resolution is
    # unchanged, so a project's own `os.py` (or the compiler's own
    # `import os`) can never be shadowed into inlining the host Lib.
    # Inlining is still refused for a member by
    # `_is_cpython_dylib_member_path` at the bare-import site; this only
    # makes the member's SOURCE readable for home resolution.
    try:
        _host_roots = _dylib_member_host_roots(gen, module_name)
    except Exception:
        _host_roots = []
    for _hr in _host_roots:
        if _hr and _hr not in search_dirs:
            search_dirs.append(_hr)
    mojo_paths = []
    # A dylib member importing another member links against the member the dylib
    # holds, which for a tree-local shim is not the host Lib file of that name.
    _shim = _dylib_sibling_shim(gen, module_name, _importer)
    if _shim:
        mojo_paths.append(_shim)
    _seen_dirs: list = []
    for d in search_dirs:
        if d in _seen_dirs:
            continue
        _seen_dirs.append(d)
        for ext in extensions:
            mojo_paths.append(os.path.join(d, f"{module_name}{ext}"))
            if '.' not in module_name:
                # BARE-package form: `from ctypes import cdll` names the PACKAGE
                # directory's own __init__ source when no sibling `ctypes.py`
                # exists — mirror the interpreter, which tries the
                # `<name>/__init__.<ext>` form for EVERY module name (see its
                # rel_pkg_path above), not just dotted ones. Without this, any
                # bare import of a real package (ctypes/, json/, ...) resolved
                # to nothing on the compiled path even though the identical
                # import worked interpreted.
                mojo_paths.append(os.path.join(
                    d, module_name, f"__init__{ext}"))
        # Precompiled signature artifact for a package whose sources are
        # gone. LAST in this directory, after every real source spelling
        # (flat `.py`/`.mojo` and the package `__init__`): a stale `.mojoc`
        # beside live sources must never shadow them.
        mojo_paths.append(os.path.join(d, f"{module_name}.mojoc"))
        # A dotted module `pkg.sub` may be served by the package-level
        # precompiled artifact `pkg.mojoc` (the package was precompiled as a
        # whole and its sources deleted), with no per-submodule artifact or
        # source tree. Try the top-level package artifact after the direct
        # submodule candidates so a real `pkg/sub` source still wins.
        if '.' in module_name:
            _top_pkg = module_name.split('.', 1)[0]
            mojo_paths.append(os.path.join(d, f"{_top_pkg}.mojoc"))
    # A DOTTED module_name (e.g. `import pkg.helper as m`, module_name ==
    # "pkg.helper") names a package-relative path, not a literal
    # filename with dots in it — the loop above only ever tried the
    # (non-existent) literal "pkg.helper.mojo"/"pkg.helper.py", so it
    # silently found nothing for every dotted, non-std import and
    # returned (None, []) below. That made `_imported_func_home` never
    # get populated for the module's functions (Phase 0's caller, around
    # gen_module's find_imports loop, only registers it when `code` is
    # truthy), so a later call site that had bound the function to a
    # plain variable (`x = m.helper_add`) recomputed an unqualified
    # symbol (`__helper_add`) that nothing defines — the module was
    # simply never compiled/inlined at all (BUG-2026-049). Mirror the
    # interpreter's own dotted-import resolution here (see
    # myinterpreter.py's `rel_path = module_name.replace('.', os.sep) +
    # '.mojo'` / `rel_pkg_path` two lines below it): try BOTH the flat
    # "pkg/helper.mojo" form and the package "pkg/helper/__init__.mojo"
    # form, for every extension, in every search dir. Only applies to
    # genuinely dotted names — a plain "helper" is unaffected (no '.' to
    # split on), and "std.*" is already handled by its own dedicated
    # ModuleLoader path just below.
    if '.' in module_name:
        _dotted_parts = module_name.split('.')
        # `'/'`, not `os.sep`: `gimple_ctypes.os` is an opaque module
        # marker in the compiled backend, so `.sep` raised
        # `AttributeError: sep`. Every supported target uses `/`.
        _rel_flat = '/'.join(_dotted_parts)
        _rel_pkg = os.path.join(_rel_flat, '__init__')
        for d in _seen_dirs:
            mojo_paths.append(os.path.join(d, f"{_rel_flat}.py"))
            mojo_paths.append(os.path.join(d, f"{_rel_flat}.mojo"))
            mojo_paths.append(os.path.join(d, f"{_rel_pkg}.py"))
            mojo_paths.append(os.path.join(d, f"{_rel_pkg}.mojo"))
        # `from tkinter import commondialog` inside tkinter/filedialog.py
        # itself: module_name is "tkinter.commondialog", but the
        # IMPORTING file's own directory (in search_dirs) already IS
        # ".../tkinter" — appending the full dotted path there doubles
        # the package segment (".../tkinter/tkinter/commondialog.py",
        # which doesn't exist), so the loop above never finds it. If a
        # search dir's own trailing path component matches the dotted
        # name's LEADING component, also try the dotted path's
        # remaining suffix directly under that dir (treating the dir
        # as already representing that first package level). See
        # COMPILE_FAIL_tkinter_filedialog.
        if len(_dotted_parts) > 1:
            _suffix_parts = _dotted_parts[1:]
            _rel_suffix_flat = '/'.join(_suffix_parts)
            _rel_suffix_pkg = os.path.join(_rel_suffix_flat, '__init__')
            for d in _seen_dirs:
                if os.path.basename(os.path.normpath(d)) == _dotted_parts[0]:
                    for ext in extensions:
                        mojo_paths.append(os.path.join(d, f"{_rel_suffix_flat}{ext}"))
                        mojo_paths.append(os.path.join(d, f"{_rel_suffix_pkg}{ext}"))

    # Cross the import/module boundary into the real stdlib: resolve std.* modules
    # to their .mojo source under STDLIB_PATH so we walk into (and compile) the
    # actual library implementation rather than relying on a runtime/*.c stub.
    if module_name.startswith('std.') or module_name == 'std':
        try:
            from module_loader import ModuleLoader
            stdlib_file = ModuleLoader().resolve_module_path(module_name)
            if stdlib_file and os.path.exists(stdlib_file):
                mojo_paths.append(stdlib_file)
        except Exception as e:
            gimple_ctypes._debug_note(f'stdlib path resolution failed for {module_name!r}', e)

    # A HOST SHIM under a NON-`std.*` canonical name (`contextlib`: CPython's
    # module, hand-ported at runtime/host_shims/contextlib.mojo) resolves to
    # no file anywhere above — there is no std/contextlib in the Mojo stdlib
    # checkout and the loader refuses bare non-`std` names — so without this
    # arm the name stayed unresolvable to `_compile_imported_module` (and to
    # `_parsed_import`/`_submodule_source_path`, which reuse these paths),
    # degraded to the opaque CPython-stdlib answer, and `AsyncExitStack()`
    # inside a compiled coroutine body refused the module as an unresolved
    # callee. Appended LAST, after every real search directory: a project
    # sibling or CPython-Lib source of the same name still wins exactly as
    # before, and the shim only ever answers a name nothing else provides.
    # (`std.*` shims already arrive through the branch above —
    # `resolve_module_path` returns `host_shim_source` for them — so this
    # duplicate candidate for those names is harmless.)
    try:
        from module_loader import host_shim_source as _host_shim_source_cand
        _shim_path = _host_shim_source_cand(module_name)
        if _shim_path and os.path.exists(_shim_path):
            mojo_paths.append(_shim_path)
    except Exception as e:
        gimple_ctypes._debug_note(f'host shim resolution failed for {module_name!r}', e)

    return mojo_paths


def _submodule_source_path(gen, module_name: str) -> str | None:
    """First existing file for dotted `module_name` on the same search
    path `_compile_imported_module` uses (`_module_candidate_paths`,
    reused rather than re-implemented) — checks EXISTENCE only, does
    not compile/parse anything. Used by `_gen_stmt_FromImportStmt` to
    tell whether `from PKG import NAME` binds a real submodule FILE
    (`PKG/NAME.py` or `PKG/NAME/__init__.py`) as opposed to an ordinary
    symbol defined inside PKG's own source."""
    for p in gen._module_candidate_paths(module_name):
        if os.path.exists(p):
            return p
    return None


def _module_missing(gen, module_name: str) -> bool:
    """True when `module_name` is neither importable as a real Python module
    nor resolvable to a source file on the compiler's search path. A missing
    module is a compile-time error (modular: `error: unable to locate module
    'X'`), not something to silently skipped.

    `module_name` may be a RELATIVE spelling (`._regexes`): the source probe
    must receive it verbatim (that is what anchors it at the importing
    package), while the host-importability checks use the stripped suffix —
    `find_spec('._regexes')` is not a thing. This used to strip the dots for
    BOTH, so a valid `from ._regexes import X` was checked as the ABSOLUTE
    `_regexes`; that only ever passed because the resolver searched the
    importer's own package directory, which Python-3 absolute-import
    semantics (correctly) no longer do — measured as the c-analyzer build's
    `unable to locate module '_regexes'`."""
    _dots = len(module_name or '') - len((module_name or '').lstrip('.'))
    _mn = (module_name or '').lstrip('.')
    if not _mn:
        return False
    if _mn == '__main__':
        # The running program's own module always exists. `find_spec` cannot
        # be asked: for a script or `-c` main CPython raises
        # `ValueError: __main__.__spec__ is None`, and the `except` below read
        # that as "missing" — measured on `pdb.py:2558`
        # (`import __main__; __main__.__dict__...`), a real module the runtime
        # always has, the same class as `sys`/`posix` which pass this check.
        # What the compiled runtime can DO with `__main__`'s attributes is a
        # separate (unmodelled) question; refusing the import at compile time
        # is simply the wrong answer to "does this module exist".
        return False
    if not _dots:
        # Host-importability is a question about an ABSOLUTE name only.
        import importlib.util as _ilu
        _probed = False
        try:
            if _ilu.find_spec(_mn) is not None:
                return False
            _probed = True
        except Exception:
            pass
        if not _probed or '.' not in _mn:
            # (A bare stdlib name is answered from the table even when the probe ran: the
            # table is the host's own `sys.stdlib_module_names`, so both agree, and the
            # compiled binary's probe is not trusted to raise rather than answer None.)
            # The self-hosted compiler has no host Python to ask (the probe above
            # raised), so the standard library is answered from the embedded name
            # table: without it `import os` was `unable to locate module` in the
            # compiled binary and its dump diverged from the reference run.
            try:
                import imports as _imp_std
                if _imp_std.is_stdlib_module(_mn):
                    return False
            except Exception:
                pass
    # A sibling/source module on the compiler's search path (the same
    # resolution `_compile_imported_module` uses). The ORIGINAL spelling:
    # a relative name resolves against the importing file's package.
    try:
        if gen._submodule_source_path(module_name):
            return False
    except Exception:
        pass
    if not _dots:
        # A dotted name may be a symbol inside its parent package, not a
        # module; only the leaf is missing when the parent resolves.
        try:
            import imports as _imp
            if _imp.resolve(_mn).source:
                return False
        except Exception:
            pass
    # LAST, and only after every real resolution above came back empty: a name
    # only SOME platform's CPython build provides is not a typo. `os.py` does
    # `import nt` in its `elif 'nt' in _names:` arm and
    # `multiprocessing/popen_spawn_win32.py` does `import _winapi` with no
    # guard at all, so a platform-neutral `Lib/` checkout names both sides of
    # the if; refusing them here made those stdlib modules uncompilable on the
    # other platform (the Lib/contextlib compile-fail bug, closed a20n490,
    # 2026-12-02). At this point membership means "the name is real; this
    # host's build just does not carry it", so the failure belongs to run time
    # (ImportError), not to compilation. Ordered AFTER `resolve()` on purpose:
    # on a POSIX host `posix`/`pwd`/`fcntl`/... are in that table AND
    # resolvable, and a resolvable module must be imported for real (see
    # `imports.is_platform_only`'s own contract).
    try:
        import imports as _imp2
        if _imp2.is_platform_only(_mn):
            return False
    except Exception:
        pass
    return True


def _raise_missing_module(gen, module_name: str, loc=None):
    """Raise the missing-module diagnostic for `module_name` at `loc`
    ("line:col"), unless it is a real Python module (runtime-provided).

    The diagnostic names the FIRST missing component of the dotted path:
    `import a.b.c` where `a` resolves but `c` does not reports `c`; a
    wrong-case root (`from TEST_BINARY_PACKAGE.inner1 import x`) reports
    `TEST_BINARY_PACKAGE`.
    """
    _dots = len(module_name or '') - len((module_name or '').lstrip('.'))
    _mn = (module_name or '')[_dots:]
    if not _module_missing(gen, module_name):
        return
    _leaf = _mn
    _parts = _mn.split('.')
    for _i in range(1, len(_parts) + 1):
        # Probe with the DEPTH DOTS kept: a relative import's source exists
        # relative to the importer, and `_module_missing` resolves it by the
        # spelling it is given.
        if _module_missing(gen, '.' * _dots + '.'.join(_parts[:_i])):
            _leaf = _parts[_i - 1]
            break
    _fn = getattr(gen, '_current_filename', '') or ''
    _ln = (loc or '0').split(':')[0]
    _at = f'{_fn}:{_ln}: ' if _fn else (f'{_ln}: ' if _ln != '0' else '')
    raise RuntimeError(f"{_at}error: unable to locate module '{_leaf}'")


def _register_closure_struct_inits(gen, stmts: list) -> None:
    """Populate `gen._struct_has_init` / `_struct_init_params` /
    `_struct_init_defaults` / `_struct_method_names` for every top-level
    StructDef in `stmts` that defines an `__init__`. Called for each module
    of a do_imports=True closure BEFORE its bodies are lowered, so a
    cross-module `Class(kw=...)` constructor resolves to the real
    `Class___init__` call instead of falling to the field-assignment
    fallback. Mirrors gen_module_impl's Pass 2b registration."""
    for s in stmts:
        if not isinstance(s, StructDef):
            continue
        for m in s.methods:
            gen._struct_method_names.setdefault(s.name, set()).add(m.name)
            if m.name == '__init__':
                gen._struct_has_init.add(s.name)
                gen._struct_init_params[s.name] = [
                    pn for pn, _pt in m.params if pn != 'self']
                _init_defaults = getattr(m, 'param_defaults', {}) or {}
                gen._struct_init_defaults[s.name] = {
                    pn: dv for pn, dv in _init_defaults.items() if pn != 'self'}
                # Full C signature too, so _lower_struct_constructor's
                # __init__-call path coerces every arg to its declared param
                # type (a cross-module `Class(kw=..., aset={..})` otherwise
                # passes a MojoSet* into an int64_t slot uncast → GCC
                # -Wint-conversion). Mirrors gen_module_impl Pass 2b.
                _mangled = s.name + "___init__"
                if _mangled not in gen.func_param_types:
                    _ctypes = [s.name + " *"]
                    for _i, (_pn, _pt) in enumerate(m.params):
                        if _i == 0 and _pn == 'self':
                            continue
                        _ctypes.append(gen._param_ctype(_pn, _pt, m,
                                                        self_struct=s.name))
                    gen.func_param_types[_mangled] = _ctypes


def publish_a3_generators(gen, meta) -> None:
    """Publish `gen`'s own A3-lowered (stack-switch) free-function
    generators into the whole-program `_generator_home_api` — the same
    cross-module registry `_register_free_generator`
    (mojo/backend_gimple/module_gen.py) publishes the C++20-coroutine-path
    ones into.

    Without it, `_cpp_resolve_generator_call_api`'s `<module>.<gen_fn>`
    shape — the only way a generator body of one module can construct a
    FOREIGN module's compiled generator handle — could resolve a
    cpp-lowered generator and never an A3-lowered one, because
    `mojo/middle/coro.py`'s `register` fills only the per-bare-name
    `_generator_api`. Both backends deliberately expose the IDENTICAL
    four-symbol ABI (`<base>_start` -> `MojoGenerator *`, `<base>_resume`
    -> `_Bool`, `<base>_value`, `<base>_destroy`, with matching
    `func_return_types`/`func_param_types` entries — coro.py's `register`
    sets the same keys `_register_free_generator` does), so a handle from
    either is drivable by one `next()` / for-loop lowering; only the
    registry entry was missing.

    Real: `c_common/tables.py`'s `read_table` doing
    `lines = strutil._iter_significant_lines(infile)` then `next(lines)`.
    `_iter_significant_lines` is A3-eligible while `read_table` is not
    (kwonly params → "kwonly params (v0)"), so `read_table` compiles
    through the cpp path and could not resolve the foreign handle,
    refusing the whole module with `a call to unresolved callee
    'next(...)'`. See the c_common/tables.py compile bug (fixed; its doc is deleted).

    Must be called at the A3 registration site, not from gen_module: by the
    time gen_module runs, `mojo/middle/coro.py`'s `lower()` has already
    REPLACED each generator's FunctionDef with its injected
    `__mgco_<name>_body`, so the original bare name is gone from
    `_local_top_level_func_names` and there is nothing left to key on. The
    `meta` list handed to `register` is the authoritative, per-module record
    of exactly what this module lowered.

    Qualifier: `module_qualifier(gen.module_name)`, NOT `_func_qualifier`.
    The A3 backend mangles a free generator's symbols UNQUALIFIED
    (`__mgco_<name>`, coro.py's own `base = f'__mgco_{fn.name}'`), so there
    is no per-call-site qualifier to consult — this module's own sanitized
    name IS the right half of the key, and it is exactly what a reader
    computing `module_qualifier(imported_symbols[bound_module]['module'])`
    produces for the same module (`strutil`, `._strutil`, `pkg.strutil` all
    land on the same spelling). First writer wins, so a cpp-lowered
    generator's own entry is never displaced."""
    from mojo.middle.module_shared import module_qualifier
    if not meta:
        return
    qual = module_qualifier(getattr(gen, 'module_name', None) or '')
    if not qual:
        return
    from mojo.middle.funcs_shared import generator_home_spellings
    _spellings = generator_home_spellings(gen, qual)
    for _m in meta:
        # A method goes to `_generator_method_api` (keyed by struct), an
        # async generator drives a different API (`last_yield_was_wd`), and
        # a nested `@parameter async def` is keyed by its qualified base
        # with no module-level binding at all — none of the three is a
        # `<module>.<free generator>` a cpp body can look up.
        if (_m.get('is_method') or _m.get('nested')
                or _m.get('is_async') or _m.get('is_async_gen')):
            continue
        _name = _m.get('name')
        if not _name:
            continue
        _api = (gen._generator_api or {}).get(_name)
        if _api is None:
            continue
        # Every spelling this compile can derive for this module — see
        # `funcs_shared.generator_home_spellings`; a reader only has the
        # spelling its own import binding produced.
        for _qual in _spellings:
            _key = _qual + '::' + _name
            if _key not in gen._generator_home_api:
                gen._generator_home_api[_key] = _api


def _record_mojoc_def_stmts(gen, art: dict, path: str, key: str) -> None:
    """Record a `.mojoc` package's top-level statements under `key` in
    `gen._imported_module_stmts`, the map the root's decorator check reads.

    The artifact stores the package's `.mojo` sources (`_package_sources`), so
    the defs an imported decorator names are re-parsed from them, exactly as
    `_compile_imported_module` parses a source module. They are NOT inlined:
    a `.mojoc` contributes signatures only, and the map has no other reader.
    Without this a scalar-returning decorator from a precompiled package was
    rebound unrefused and the call site jumped through the stored integer.

    Parsed once per key: every import of the package reaches this function.
    """
    stmts_map = getattr(gen, '_imported_module_stmts', None)
    if stmts_map is None or not key or key in stmts_map:
        return
    stmts = []
    for _fn, _src in sorted((art.get('sources') or {}).items()):
        if not isinstance(_src, str):
            continue
        try:
            stmts.extend(parse_module_source(_src, os.path.join(os.path.dirname(path), _fn)))
        except Exception as e:
            gimple_ctypes._debug_note('mojoc source unparseable', e)
    stmts_map[key] = stmts


def _load_mojoc_signatures(gen, path: str, module_name: str = None) -> None:
    """Register a precompiled `.mojoc` artifact's struct/trait records on
    `gen`.

    A `.mojoc` file stands in for a package whose sources are gone. It has no
    AST to inline (it is a stored signature, not code), so the import itself
    contributes no statements; what it does contribute is the signature an
    instantiation must be checked against — `_ensure_generic_struct` reads
    `gen._mojoc_structs` for that. Records keep their artifact spelling so
    the one record reader (`mojo/middle/mojoc_artifact.py`) stays the only
    reader of the format.

    When the same underlying artifact is reached under two different package
    names (dual mount), the alias is resolved before the artifact is read:
    warn once, and record the alias so the first name stays canonical.
    """
    try:
        from mojo.middle import mojoc_artifact
        art = mojoc_artifact.load_artifact(path)
    except Exception as e:
        gimple_ctypes._debug_note('mojoc artifact unreadable', e)
        return
    # Dual-mount detection: the package name as requested/imported (the top
    # component of module_name) may alias the artifact's own package identity
    # or another name that resolves to the same artifact file.
    _pkg = None
    if module_name:
        _pkg = module_name.split('.', 1)[0].lstrip('.')
    _art_pkg = art.get('package') or os.path.splitext(os.path.basename(path))[0]
    if not _pkg:
        _pkg = _art_pkg
    try:
        _real = os.path.realpath(path)
    except Exception:
        _real = os.path.abspath(path)
    _canon_map = getattr(gen, '_mojoc_pkg_canonical', None)
    _alias_map = getattr(gen, '_mojoc_pkg_alias', None)
    import sys as _sys
    # The artifact's declared package name is the canonical identity when
    # available; a different requested name is an alias (dual mount).
    _preferred = _art_pkg or _pkg
    if _canon_map is not None and _real in _canon_map:
        _canon = _canon_map[_real]
    elif _canon_map is not None:
        _canon = _preferred
        _canon_map[_real] = _canon
    else:
        _canon = _preferred
    # Warn if accessed via an alias name (different from canonical).
    if _pkg != _canon and _alias_map is not None and _pkg not in _alias_map:
        _alias_map[_pkg] = _canon
        print(
            f"warning: '{_pkg}' and '{_canon}' name the same package; "
            f"remove the duplicate import root or file that reaches it twice",
            file=_sys.stderr)
        print(
            f"note: '{_canon}' is the name used in error messages and debug info",
            file=_sys.stderr)
    # Also, if the artifact's own name differs from how it was first
    # registered under some other realpath-equivalent situation, ensure
    # consistency (canonical is already set).
    _canon_name = _canon if _canon_map is not None else _pkg
    _record_mojoc_def_stmts(gen, art, path, module_name or _art_pkg)
    for _n, _rec in (art.get('structs') or {}).items():
        if isinstance(_rec, dict):
            gen._mojoc_structs.setdefault(_n, _rec)
    # Expose the artifact's full records for symbol lookup by mojoc-backed
    # package imports (structs and functions).
    _pkg_recs = getattr(gen, '_mojoc_pkg_records', None)
    if _pkg_recs is not None:
        _entry = _pkg_recs.setdefault(_canon_name, {'structs': {}, 'functions': {}})
        for _k, _v in (art.get('structs') or {}).items():
            _entry['structs'].setdefault(_k, _v)
        for _k, _v in (art.get('functions') or {}).items():
            _entry['functions'].setdefault(_k, _v)
        if _pkg != _canon_name and _alias_map is not None:
            _pkg_recs.setdefault(_pkg, _pkg_recs.get(_canon_name, _entry))


def _release_import_snapshots(a: set, b: set, c: set, d: set, e: set, f: set, g: set, h: set,
                              i: set, j: set, k: set, l: set, m: set, n: set, o: set, q: set,
                              r: set, t: set) -> None:
    """Give back the rollback snapshots `_compile_imported_module` copies before each import.

    They are read only by the `except` rollback, so once an attempt has returned or been rolled
    back they are dead; `.clear()` is the one way a compiled set returns its table (a function
    with a `try` gets no automatic frees, so each of the ~2,900 imports of a `--dump-full` used
    to leave about eighteen copies of the whole registries behind for good)."""
    a.clear()
    b.clear()
    c.clear()
    d.clear()
    e.clear()
    f.clear()
    g.clear()
    h.clear()
    i.clear()
    j.clear()
    k.clear()
    l.clear()
    m.clear()
    n.clear()
    o.clear()
    q.clear()
    r.clear()
    t.clear()


def _compile_imported_module(gen, module_name: str, loc=None) -> tuple:
    """Find and compile an imported .mojo/.py module, extracting type
    information.

    Returns (code: str, stmts: list) where stmts are parsed statements from the module.

    `loc` is the "line:col" of the import statement that pulled this module
    in, used to point a missing-module diagnostic at the import site. It is
    None for a module the compiler itself synthesized (a `from X import Y`
    joined candidate, a link-inline module): those are not import sites and
    must not raise a missing-module error.
    """
    # If this module already failed in this root compile, skip re-compile
    # (rollback-recompile path is the root cause of the quadratic walk).
    if module_name in getattr(gen, '_failed_modules', set()):
        return (None, [])
    mojo_paths = gen._module_candidate_paths(module_name)
    for path in mojo_paths:
        if os.path.exists(path):
            # A dylib-member module's HOST Lib source is on the candidate list so
            # symbol-home resolution can READ it (`_dylib_member_host_roots`), but it
            # must never be COMPILED here: the dylib already defines its symbols, and
            # inlining it drags in the whole CPython Lib graph (`types`, `re`,
            # `email.*`, `pydoc`, ...), each refusing with `# ERROR: compiling imported
            # module` and re-compiled at every import site. A `fire.py build fire.py`
            # that ran ~25 min before the host roots were added then ran past 90 min.
            if _is_cpython_dylib_member_path(_as_str(module_name), _as_str(path)):
                continue
            if isinstance(path, str) and path.endswith('.mojoc'):
                # A precompiled signature artifact: read the signatures, no
                # statements to inline (there is no code in the artifact).
                _mojoc_base = os.path.splitext(os.path.basename(path))[0]
                _mod_top = module_name.split('.', 1)[0].lstrip('.') if module_name else ''
                _is_pkg_fallback = ('.' in (module_name or '')
                                    and _mojoc_base == _mod_top
                                    and _mojoc_base != module_name.lstrip('.'))
                if _is_pkg_fallback:
                    # Package-level mojoc used to serve a submodule import
                    # (e.g. utils.a -> utils.mojoc). Only when the package
                    # has no live sources; a real source package must win.
                    _pkg_dir = os.path.join(os.path.dirname(path), _mod_top)
                    if (os.path.isfile(os.path.join(_pkg_dir, '__init__.mojo'))
                            or os.path.isfile(os.path.join(_pkg_dir, '__init__.py'))
                            or os.path.isfile(os.path.join(os.path.dirname(path), _mod_top + '.mojo'))
                            or os.path.isfile(os.path.join(os.path.dirname(path), _mod_top + '.py'))):
                        continue
                _load_mojoc_signatures(gen, path, module_name=module_name)
                return (None, [])
            _abspath = os.path.abspath(path)
            # `_ap_key`: a fresh `_as_str`-typed local for the two
            # `_compiling_file_paths` set ops. `_abspath` derives from the
            # `for path in mojo_paths` loop var (int64_t on the self-hosted
            # backend), so `.add(_abspath)` lowered to `mojo_set_add_int`
            # and `_abspath in ...` to `mojo_set_contains_int` — a set keyed
            # by POINTER VALUE. `os.path.abspath` returns a fresh string
            # each call, so the cycle guard NEVER matched a re-entrant
            # import → infinite `_compile_imported_module` recursion through
            # the gimple_codegen ↔ gimple_gen_resolve import cycle → RSS
            # runaway on `MOJO_NO_SHIM=1 --dump-full`.
            _ap_key = _as_str(_abspath)
            if _ap_key in gen._inline_module_qualifiers:
                _module_key = module_name.lstrip('.').replace('.', '_').replace('-', '_')
                # Same empty-key invariant as the funcs_shared writers: a
                # bare relative module (`from . import x`, or an empty
                # module_name) sanitizes to '', the root compile's own
                # module name -- never write '' -> <package> into the map.
                if _module_key:
                    gen._inline_module_qualifiers[_module_key] = gen._inline_module_qualifiers[_ap_key]
            if _ap_key in gen._compiling_file_paths:
                # This candidate resolves (by real file identity, not by
                # the module NAME being looked up) to a file already
                # being compiled somewhere in the current whole-program
                # closure — most commonly the ROOT file itself, reached
                # via a same-basename bare import real Python would have
                # resolved to a DIFFERENT top-level module (see
                # `_compiling_file_paths`'s own declaration for the full
                # importlib/abc.py story). Treat it exactly like real
                # Python treats a re-entrant import of a module already
                # mid-initialization: do NOT compile it again — skip this
                # candidate and keep trying the remaining search
                # locations, so a genuinely different, correctly-
                # resolvable module of the same bare name elsewhere on
                # the search path is still found.
                continue
            modules_before = set(gen._compiled_modules)
            ptr_helpers_before = set(gen._emitted_ptr_helpers)
            emitted_structs_before = set(gen._emitted_structs)
            inline_defs_before = set(gen._global_inline_defs)
            emitted_allocs_before = set(gen._emitted_allocs)
            # AND the module-toplevel registration list, which is shared by
            # reference across every gen level (gimple_codegen.py declares it
            # "(shared)") and which the ROOT reads at emission time to write
            # one forward declaration per entry and one call per entry in
            # `main`. A name registered by an attempt that then raised has no
            # body anywhere: the exception destroyed the `imported_code` the
            # body lived in. Left behind, it becomes a declaration with
            # nothing behind it, and the link fails naming a module the
            # reader has no reason to connect to the module that actually
            # failed.
            #
            # Measured, on this tree: `mojo/backend_gimple/module_gen.py` has
            # a local named `_lens` that is a set comprehension in
            # `_register_free_generator` and a dict in `gen_module_impl`, and
            # the compiled path froze the name as `MojoSet *`, so the dict
            # assignment raised "cannot coerce MojoSet * to MojoDict *". That
            # one module carries four GPU siblings (`device_select`,
            # `emit_metal`, `metal_ops`, `offload`) in its own inline closure,
            # so its failure silently deleted all four of their bodies while
            # leaving all four registered:
            #
            #     Undefined symbols for architecture arm64:
            #       "__mojo_backend_gimple_device_select_toplevel", referenced from: _mojo_main
            #       "__mojo_backend_gimple_emit_metal_toplevel", ...
            #       "__mojo_middle_metal_ops_toplevel", ...
            #       "__mojo_middle_offload_toplevel", ...
            #
            # Four modules blamed for one module's bug, which is also how
            # the self-host link failure (undefined toplevel symbols from a
            # module-level _lens name collision) read
            # ("57 declarations, 0 bodies", "the blast radius is 57 modules;
            # the visible symptom is 5") before its own counts came off an
            # artifact that never finished generating.
            #
            # Truncate rather than clear: an OUTER module legitimately
            # registered its own name before this attempt started, and that
            # one is not this failed attempt's to retract.
            sub_toplevels_before = len(gen._sub_toplevels)
            # Same rollback rationale for the builtin-as-value funcptr pair:
            # a module whose gen_module raises mid-compile (e.g. the
            # "cannot compile module: `Counter[...] = ...` subscript store"
            # fallback for collections/inspect) has usually ALREADY run its
            # preamble-assembly pass, which marks every funcptr name it
            # discovered into the SHARED `_emitted_funcptr_builtins` — but
            # its generated text (containing those `static void *
            # _funcptr_X` declarations) is discarded by this very except
            # handler. Without rolling the marks back, every LATER module
            # that references the same name computes
            # `needed - emitted == {}`, emits no declaration of its own,
            # and the whole translation unit dies with "'_funcptr_mojo_len'
            # undeclared (first use in this function)" at the surviving
            # reference sites (real: re/_compiler.py's `_len = len`,
            # re/_parser.py:520, textwrap.py's `sum(map(len, ...))` in any
            # whole-program build whose closure contains collections or
            # inspect). Rolling `needed` back too keeps the pair symmetric:
            # names discovered ONLY by the failed subtree have no surviving
            # reference (their referencing text was discarded with it).
            funcptr_needed_before = set(gen._funcptr_builtins_needed)
            funcptr_emitted_before = set(gen._emitted_funcptr_builtins)
            # Every remaining per-TRANSLATION-UNIT "I already emitted this
            # definition" registry, for the same reason and with the same
            # consequence as the two above: the DEFINITION each of these
            # marks is keyed to lands in the module's OWN `parts`, and this
            # except handler throws those parts away whole. A mark that
            # survives its own text leaves every LATER module believing the
            # definition is already in the unit, so it emits nothing and the
            # surviving reference sites die on an undeclared name — the
            # *same* class of failure as `_funcptr_mojo_len` above, in the
            # four other registries that carry a definition rather than a
            # type:
            #
            #   `_str_pool_declared`        `static char * _slit_N;`
            #   `_emitted_c_helpers`        `static int64_t _mojo_sizeof_X (void)`
            #                               `static void * _mojo_fnaddr_f (void)`
            #   `_regex_progs_defined`      `static const ARRAY[] = {...}`
            #   `_emitted_list_marshalling` `_mg_pack_*`/`_mg_unpack_*`
            #   `_emitted_singletons`       `static char * _mojo_type_name (...)`
            #   `_emitted_unresolved_stub_syms` / `_auto_stubbed`  the
            #                               `#ifndef`-guarded "unavailable in
            #                               compiled mode" stub definitions
            #
            # Measured on Tools/c-analyzer/c_analyzer/__main__.py before this
            # fix: 13 distinct `_slit_N` names and `_mojo_elem_repr_*` used
            # with only their root-preamble definition, thousands of lines
            # later, because c_parser/info.py, c_parser/parser/_func_body.py,
            # c_parser/match.py and c_common/scriptutil.py each raise
            # mid-compile and their marks outlived their text.
            #
            # Rolling a mark back can only ever ADD an emission, never
            # remove one — and every one of these emissions is legal to
            # repeat (`static char * x;` is a tentative definition, and the
            # stubs are `#ifndef`-guarded), which is what makes the rollback
            # unconditionally safe. The registries deliberately NOT listed
            # here are the ones that hold KNOWLEDGE rather than an emission
            # mark — `_str_pool` (name identity for a literal must stay
            # stable across a retry, or the recompiled module would mint a
            # second `_slit_N` for the same text), `_external_protos`,
            # `struct_field_types`, `func_param_types`/`func_return_types`,
            # `_module_globals` — and `_struct_allocs_needed`, whose actual
            # emission is gated on `_emitted_allocs` (rolled back just above),
            # so a stale entry there cannot lose a definition. TWO more
            # classes of knowledge stay on purpose, and the distinction is
            # worth stating because it cost a real measurement to learn:
            # the SIGNATURE registries (`_home_def_param_types`,
            # `_home_def_return_types`, `_imported_home_param_types`) key
            # `(home-qualifier, name)` and are RE-PUBLISHED by any later
            # successful compilation of the defining file under whatever
            # spelling wins — so a failed attempt's early signature value
            # (even a mis-inferred one) is the ONLY source of that signature
            # for importers that compile BEFORE the defining module's
            # successful attempt (a unit's externs emission reads the store
            # in its current state; rolling the early value back exposed a
            # measured `conflicting types for 'info_get_default_storage_…'`
            # on c_analyzer/__main__.py, where the `_regexes` unit's
            # declaration fell back to int64 instead of the char * the
            # failed attempt had already inferred). Their wrong-value risk
            # is contained by SPelling ISOLATION: each successful spelling
            # publishes under its own key, and the spelling-CLAIM registries
            # below are what decide which key a call site consults. Only
            # those three claim registries are rolled back — a claim named
            # by a spelling whose compilation was discarded, and nothing
            # else. See the snapshot block below for the measured c_parser
            # poisoning chain.
            str_pool_declared_before = set(gen._str_pool_declared)
            emitted_c_helpers_before = set(gen._emitted_c_helpers)
            regex_progs_defined_before = set(gen._regex_progs_defined)
            emitted_list_marshalling_before = set(gen._emitted_list_marshalling)
            emitted_singletons_before = set(gen._emitted_singletons)
            stub_syms_before = set(gen._emitted_unresolved_stub_syms)
            auto_stubbed_before = set(gen._auto_stubbed)
            # The self-import guard set is ADD-ONLY elsewhere: the only
            # removal is this handler's rollback of the paths added during
            # THIS attempt. That one removal is load-bearing, not cosmetic.
            # A file whose attempt ends in failure has its `imported_code`
            # destroyed by the except handler below, yet its guard entry
            # (added just after this snapshot) survives — so the file is
            # permanently "mid-initialization" for every LATER importer of
            # it under ANY spelling: the guard's `continue` refuses the
            # candidate, `_compile_imported_module` returns (None, []), the
            # importer marks the name compiled-with-nothing, and the file's
            # definitions exist nowhere while its call sites still reference
            # the mangled symbols the (discarded) attempt registered in the
            # shared knowledge registries — gcc "implicit declaration of
            # function ...", measured on c_parser/parser/_common.py where
            # `c_parser/info.py`'s failed attempt compiled
            # `c_parser/parser/_regexes.py` as `.parser._regexes` and every
            # sibling's `._regexes` import was then refused by the stale
            # entry, dropping `_ind`'s definition from the whole unit. A
            # SUCCESSFUL attempt keeps its entries on purpose: a sibling
            # spelling must NOT re-compile a file whose code is already in
            # the unit (the "two spellings, one compilation" dedup this set
            # exists for), so only the failure path rolls back — and rolls
            # back ALL entries added during the attempt, not just `_ap_key`,
            # because every nested file's code lived in this attempt's
            # discarded `imported_code` too.
            compiling_paths_before = set(gen._compiling_file_paths)
            # THREE spelling-CLAIM knowledge registries, snapshotted the same
            # way (the SIGNATURE registries — `_home_def_param_types`,
            # `_home_def_return_types`, `_imported_home_param_types` — are
            # deliberately NOT: see the block above, where their measured
            # `conflicting types` consequence of being rolled back is
            # recorded). Every entry in these three makes a CLAIM keyed by a
            # module SPelling of a file: "references to this bare name /
            # struct mean the copy compiled under THIS spelling" / "this
            # spelling's C-qualifier is THAT". Such a claim is only true
            # while that spelling's own compilation is alive in the unit. A
            # failed attempt's nested SUCCESSFUL compile of a file under
            # spelling S publishes S's home claims and the spelling-remap
            # entries that unify later spellings of the same file to S —
            # then the attempt fails and S's code is discarded, but the
            # mark rollbacks above do not touch these (KNOWLEDGE, not
            # emission marks), so the corpse keeps dictating the survivors:
            #
            # Measured, on c_parser/parser/__init__.py: the failed
            # `..info` attempt compiled `_regexes.py` as `.parser.
            # _regexes` and published (a) the home claim `_imported_
            # func_home['_ind'] = '.parser._regexes'`, (b) the path-keyed
            # `_inline_module_qualifiers` remap `abs(_regexes.py) ->
            # '.parser._regexes'` (plus the `parser__regexes` spelling-key
            # copy this function makes at each re-import). The attempt
            # then failed on `rendered` and the code went, but the survivor
            # unit `._regexes` (nested in `._common`) started its import
            # with the path key still pointing at the corpse, so the
            # spelling-remap copy at the top of this function unified
            # `_regexes` to `.parser._regexes` and its OWN definition of
            # `_ind` was emitted as `parser__regexes__ind_0f1876` (the
            # corpse's qualifier, the survivor's suffix); `._common`'s call
            # site then resolved the QUALIFIER to `_regexes` (its own scope
            # registration — a different tier than the remap) while the
            # SUFFIX tier walked the shared home claim `.parser._regexes`
            # and hashed the corpse's mis-inferred param list into
            # `_regexes__ind_15d274` — gcc "implicit declaration of
            # function '_regexes__ind_15d274'; did you mean
            # '_regexes__ind_0f1876'?".
            #
            # The SIGNATURE stores the corpse also wrote (the def-side
            # param/return truth under key `parser__regexes`) are left
            # alone, for the two reasons the block above records: they are
            # re-published under each winning spelling's OWN key by any
            # later successful compile (so the survivor's correct signature
            # is not refused by the corpse's first-wins entry), and their
            # early values are the only source of a signature for units
            # that compile before the defining module's successful attempt.
            # Discarding exactly the claim keys ADDED during this attempt
            # (not clearing) is unconditionally safe: the only writer of a
            # claim for a spelling is a compilation OF that spelling, so a
            # claim absent before this attempt was made by this attempt's
            # own discarded code, and any later successful compilation of
            # the same file re-claims through the identical paths.
            imported_func_home_before = set(gen._imported_func_home)
            imported_struct_home_before = set(gen._imported_struct_home)
            inline_mod_qual_before = set(gen._inline_module_qualifiers)
            gen._compiling_file_paths.add(_ap_key)
            try:
                with open(path, 'r') as f:
                    source = f.read()
                # The compiler's own module_loader.py records its source
                # directory here (see bake_build_source_dir); every other file
                # comes back unchanged.
                source = gimple_codegen.bake_build_source_dir(source, path)
                # Any sys.path.insert(...) in THIS module's own source
                # extends the search path for modules IT imports too.
                gen._record_sys_path_inserts(source, os.path.dirname(os.path.abspath(path)))

                # Compile the module to get both code and type info
                stmts = parse_module_source(source, path)
                gen._type_closure_module(stmts, path)
                gen._imported_module_stmts[module_name] = stmts  # the root's decorator check reads the def an imported decorator names

                # Create a temporary codegen to extract types
                # Use do_imports=True for transitive closure; share dedup sets and type information
                # emit_str_pool=False so only main module emits the shared string pool
                # emit_struct_defs=False so only main module emits struct typedefs
                # emit_entry_points=False so imported module doesn't emit main/_gimple_main
                temp_gen = gimple_codegen.GimpleGen(do_imports=True, emit_str_pool=False, emit_struct_defs=False,
                                     emit_entry_points=False, module_name=module_name,
                                     relaxed_imports=True, gpu_target=gen._gpu_target,
                                     arch=gen._target_arch)
                # `_as_str(path)`: `path` is the raw `for path in
                # mojo_paths:` loop variable — but more fundamentally,
                # NOT the raw `path` at all, even `_as_str`-guarded:
                # `mojo_paths` (`_module_candidate_paths`) can list BOTH a
                # CWD-relative candidate (`search_dirs` includes a bare
                # `'.'`) and an absolute one for the SAME real file, and
                # WHICH ONE actually matches first (hence which literal
                # string `path` holds) depends on the enclosing gen's own
                # `_current_filename`/`importer_dir` state at resolution
                # time — itself dependent on which of several importers'
                # recursive compiles reaches this module first in the
                # whole-program closure, an order this session found is
                # not guaranteed identical between the shim and self-host
                # (see bugs/CODEGEN_selfhost_actual_types_identifier_
                # field_key.md). `_abspath` (already computed just above
                # for `_ap_key`) is canonical regardless of which
                # candidate matched, so `#line 1 "{...}"`
                # (gimple_module_gen.py) is stable either way. Observed
                # before this fix: `#line 1 "./module_loader.py"` on one
                # self-hosted `mojoc fire.py --dump-full` run vs the real
                # absolute path on the next, for the identical invocation.
                temp_gen._current_filename = _abspath  # Set filename for #line directives
                # The ROOT entry's directory (sys.path[0] for the whole
                # compile), not this module's: `_module_candidate_paths_from`
                # consults it to decide whether a packaged importer may search
                # its own directory (it may not — see the rule there).
                temp_gen._entry_dir = getattr(gen, '_entry_dir', '')
                temp_gen._entry_filename = getattr(gen, '_entry_filename', '')
                temp_gen._entry_module_name = getattr(gen, '_entry_module_name', '')
                # Record which FILE this module's statements really came
                # from, on the SHARED gen (and hand the same dict to the
                # temp_gen), so an ancestor that later re-emits one of
                # them — the inheritance merge copies a base class's
                # method node into the subclass and emits it a second
                # time as `Sub___m` — can still attribute its `#line`
                # directives to the defining module rather than to
                # itself. See GimpleGen._module_source_paths.
                gen._module_source_paths[module_name] = _abspath
                temp_gen._module_source_paths = gen._module_source_paths
                temp_gen._imported_module_stmts = gen._imported_module_stmts  # share: see GimpleGen._imported_module_stmts
                temp_gen._compiled_modules = gen._compiled_modules
                temp_gen._gettext_alias_fns = gen._gettext_alias_fns  # share: gettext-alias origins recorded in any nested unit must reach the root's call sites (see GimpleGen.__init__)
                temp_gen._inline_module_qualifiers = gen._inline_module_qualifiers
                temp_gen._compiling_file_paths = gen._compiling_file_paths  # share: path-identity self-import guard (see its own declaration)
                temp_gen._asdict_dispatch_needed = gen._asdict_dispatch_needed  # share: __dict__/vars() usage flag (see its own declaration)
                temp_gen._emitted_structs = gen._emitted_structs
                # share: the structs a container store asked an element-repr
                # shim for. This module's body is spliced into the ROOT's
                # translation unit and it is the ROOT's preamble that emits the
                # shim, so a request recorded on a private set was never seen
                # by that preamble and `print(imported.make())` over a list of
                # structs fell back to the generated field dump instead of the
                # struct's `__repr__`. `_elem_repr_hosted` says the shim will
                # exist (see `struct_elem_repr_shim`), inherited down a chain.
                temp_gen._elem_repr_needed = gen._elem_repr_needed
                temp_gen._elem_repr_hosted = (gen.emit_struct_defs
                                              or gen._elem_repr_hosted)
                # Same bargain for the struct-value set comparator: this
                # module's spliced body names `_mojo_struct_eq_<S>` and the
                # ROOT's preamble is what defines it.
                temp_gen._struct_set_eq_needed = gen._struct_set_eq_needed
                temp_gen._struct_set_eq_csym = gen._struct_set_eq_csym
                temp_gen._struct_set_hosted = (gen.emit_struct_defs
                                               or gen._struct_set_hosted)
                temp_gen._struct_allocs_needed = gen._struct_allocs_needed  # share: reflection dispatch scoping (see gen_module) needs every allocated struct visible, not just the root module's own
                temp_gen._str_pool = gen._str_pool
                temp_gen._str_pool_declared = gen._str_pool_declared  # share: one forward declaration per _slit_N in the TU, not one per module (see its own declaration)
                temp_gen._regex_patterns = gen._regex_patterns  # share: finditer() lowering (see BACKLOG-CODEGEN.md §4f)
                temp_gen._regex_progs = gen._regex_progs        # share: bubble compiled regex data up to root preamble
                temp_gen._regex_progs_defined = gen._regex_progs_defined  # share: avoid duplicate emission across recursive paths
                temp_gen._boxed_receiver_structs = gen._boxed_receiver_structs
                temp_gen._virt_dispatch_helpers = gen._virt_dispatch_helpers  # share: `_mojo_virt_` helper registrations made while lowering THIS imported module's bodies must reach the ROOT's _emit_reflection_dispatch (the only gen that emits definitions)
                temp_gen._getattr_method_arms = gen._getattr_method_arms  # share: bound-method getattr arms recorded by THIS imported module's prototype walk must reach the ROOT's _emit_reflection_dispatch (the only gen that emits the `_mojo_getattr_<S>` definitions) — an unshared dict left every imported struct's arm table empty there
                temp_gen._getattr_property_arms = gen._getattr_property_arms  # share: same, for the property (getter-call) arms — the erased-receiver `node.tokens` read must get the getter's RESULT on imported dataclasses, not an AttributeError
                temp_gen._getattr_decorated_arms = gen._getattr_decorated_arms  # share: decorated-method getattr arms — the ROOT's _mojo_getattr_<S> must answer the WRAPPED value for structs defined in any module of the closure
                temp_gen._decorated_method_wrapped = gen._decorated_method_wrapped  # share: call-site routing table (emit_methods' _lower_struct_method_call reads it while lowering THIS module's bodies; a sibling module's early pre-pass may have populated it first — first-wins, same getter name either way)
                temp_gen._decorated_method_dec_csym = gen._decorated_method_dec_csym  # share: the decorator symbol the getter definition's guarded declaration names
                temp_gen._emitted_decorated_getters = gen._emitted_decorated_getters  # share: one `_wrapped_<S>_<m>` DEFINITION per TU — the closure's sections all splice into the ROOT's unit, so per-gen dedup would double-define
                temp_gen._const_str_locals = gen._const_str_locals  # share: re.sub() compile-time pattern folding (see _try_const_fold_str)
                temp_gen.struct_field_types = gen.struct_field_types
                # share: the hidden `_clscell_<attr>` typedef fields of a
                # function-scoped class (`_struct_typedef_fields`) are
                # registered by whichever gen lowers the DEFINING module, but
                # the struct's typedef is rendered by the ROOT gen: an unshared
                # table left the typedef without the field the allocator and
                # every read site name ("has no member named `_clscell_x`").
                if getattr(gen, '_cell_struct_fields', None) is None:
                    gen._cell_struct_fields = {}
                temp_gen._cell_struct_fields = gen._cell_struct_fields
                # share: a struct's home-module qualifier (_struct_method_qualifier)
                # must be visible to every ancestor gen's call sites, not just the
                # one that happened to first compile the struct's defining module —
                # a 3-level-deep import chain (root -> A -> B, where B defines the
                # struct and A merely re-uses it) previously registered the
                # qualifier only into the A-compiling temp_gen's own (unshared)
                # dict, so the root's own call sites on that struct independently
                # recomputed an unqualified symbol the defining module never
                # exports under (BUG-2026-032's arena.mojo/ast_nodes.mojo chain,
                # discovered once the direct 2-level case above was fixed).
                temp_gen._imported_struct_home = gen._imported_struct_home
                # share: a skipped generator registered in a sibling unit
                # must be visible to THIS unit's import-extern emission
                # (`_unsupported_generator_names`, weak stub re-emission).
                temp_gen._unsupported_generator_names = gen._unsupported_generator_names
                # share: same reasoning as _imported_struct_home just above,
                # for free functions (SB-1 fix, _func_qualifier) — a 3-level
                # chain must see a function's home qualifier no matter which
                # ancestor temp_gen first registered it.
                temp_gen._imported_func_home = gen._imported_func_home
                temp_gen._c_kw_struct_renames = gen._c_kw_struct_renames  # share: C-keyword struct-name renames (auto/enum.auto) must agree across modules
                temp_gen.struct_boxed_fields = gen.struct_boxed_fields
                temp_gen.struct_bool_fields = gen.struct_bool_fields
                temp_gen.struct_bool_methods = gen.struct_bool_methods
                temp_gen._struct_name_owner = gen._struct_name_owner  # share: cross-module same-name collision guard
                # The module-qualified struct IDENTITY that guard feeds: which
                # C name each colliding StructDef is emitted under, and which
                # module owns it. Shared for the same reason — a sibling
                # module's temp_gen must classify the SAME StructDef node
                # identically, or the two halves of one class would disagree
                # about its own name. See GimpleGen._struct_cname_by_id.
                temp_gen._struct_cname_by_id = gen._struct_cname_by_id
                temp_gen._struct_cname_of_name = gen._struct_cname_of_name
                temp_gen._struct_cname_by_home = gen._struct_cname_by_home
                temp_gen._struct_qualified_cnames = gen._struct_qualified_cnames
                temp_gen._struct_home_by_id = gen._struct_home_by_id
                temp_gen._global_var_types = gen._global_var_types
                temp_gen._global_c_decl_types = gen._global_c_decl_types
                # share: definition-side free-function signature truth —
                # only the DEFINING unit writes it (its `_local_def_pts`
                # resolution), every importer reads it FIRST when hashing a
                # mangled call-site suffix, so both halves of one mangled
                # symbol always agree (log_match c52cbf-vs-7a6366 family).
                temp_gen._home_def_param_types = gen._home_def_param_types
                temp_gen._home_def_pts_committed = gen._home_def_pts_committed
                temp_gen._stores_without_presence = gen._stores_without_presence
                temp_gen._early_def_pts_used = gen._early_def_pts_used
                # share: the RETURN-type twin of the store just shared, for the
                # same reason and read by the same `_func_csym` mirror — a
                # call site's emitted symbol carries the module qualifier, so
                # only the defining unit's own answer for that qualifier can
                # type that call.
                temp_gen._home_def_return_types = gen._home_def_return_types
                # The struct-METHOD twin of the return-type store just above
                # (see its declaration in gimple_codegen.py): a method's
                # definition is emitted by the HOME module's own nested
                # temp_gen, and the importer's extern pass runs in a different
                # gen with a different `func_return_types` table, so the two
                # halves of one method symbol can only agree through a store
                # that is shared by reference for the whole program compile.
                temp_gen._home_struct_method_sigs = gen._home_struct_method_sigs
                # The SYMBOL-keyed emitted-signature record (see its
                # declaration): the importer's extern pass and a sibling
                # unit's duplicate closure prototype must read the
                # declaration the DEFINING unit actually emitted, and the two
                # halves live in different temp_gens of one whole-program
                # compile.
                temp_gen._emitted_sym_sigs = gen._emitted_sym_sigs
                # The type solver's state, shared by reference (see GimpleGen.__init__).
                # The first parameter inference per lifted closure name, shared so a unit that is
                # compiled AGAIN (a retry builds a fresh temp_gen) declares the closure as the first
                # compile did (see `emit_loops._gen_lifted_closure_body`).
                temp_gen._lifted_param_memo = gen._lifted_param_memo
                temp_gen._tsolve = gen._tsolve
                temp_gen._tsolve_on = gen._tsolve_on
                temp_gen._qualifier_paths = gen._qualifier_paths
                temp_gen._analyzed_paths = gen._analyzed_paths
                temp_gen._tsolve_frozen = gen._tsolve_frozen
                temp_gen._tsolve_ledger = gen._tsolve_ledger
                temp_gen._tsolve_logged = gen._tsolve_logged
                # Once per TRANSLATION UNIT, not once per module: a
                # single-TU closure carries ~160 modules and the GPU
                # introspection definitions are program-wide. Shared by
                # reference like the sets around it -- a bool would copy
                # its value and every module would emit its own copy.
                temp_gen._mg_introspection_emitted = (
                    gen._mg_introspection_emitted)
                # Nesting depth, shared by reference: a temp_gen's gen_module
                # is NOT the translation unit's outermost call (see
                # GimpleGen.gen_module), so it must not finish the unit.
                temp_gen._mg_tu_depth = gen._mg_tu_depth
                # By reference, not by value: these are per-TRANSLATION-UNIT
                # sets, and assigning a set copies it, which silently restores
                # the per-module scope that produced duplicate definitions.
                temp_gen._emitted_ptr_helpers = gen._emitted_ptr_helpers
                temp_gen._emitted_list_marshalling = (
                    gen._emitted_list_marshalling)
                # share by reference: the self-shadowing-temp counter must be
                # monotonic across the WHOLE closure, or two modules mint the
                # same `_shadowN_<name>` and -- since every module's decls land
                # in one translation unit -- the second inherits the first's
                # declared type. A bare int would not survive this copy.
                temp_gen._shadow_seq_box = gen._shadow_seq_box
                # share: a builtin-as-bare-value static (`_funcptr_mojo_make_dict`
                # etc.) must be declared at most once across the WHOLE transitive
                # closure, not once per submodule's own throwaway GimpleGen — see
                # _emitted_funcptr_builtins's docstring at its declaration.
                temp_gen._funcptr_builtins_needed = gen._funcptr_builtins_needed
                temp_gen._emitted_funcptr_builtins = gen._emitted_funcptr_builtins
                temp_gen._external_protos = gen._external_protos  # share: bubble extern protos up to root preamble
                temp_gen._global_inline_defs = gen._global_inline_defs
                temp_gen._emitted_allocs = gen._emitted_allocs
                temp_gen._emitted_singletons = gen._emitted_singletons
                # share by reference: a `sizeof`/`fnaddr` accessor is a
                # file-scope `static` and every module's parts land in ONE
                # translation unit, so a second module needing the same one is
                # a gcc "redefinition of". Without this each temp_gen started
                # with an empty dict AND an empty set, so `_c_helper_def`
                # returned a second definition of a helper the root gen had
                # already emitted. `_c_helpers_needed`'s own docstring says
                # why handing back `''` still leaves the definition ahead of
                # the caller.
                temp_gen._c_helpers_needed = gen._c_helpers_needed
                temp_gen._emitted_c_helpers = gen._emitted_c_helpers
                temp_gen._module_stmts = gen._module_stmts  # share: track all transitive stmts
                if getattr(gen, '_class_attr_rebinds', None) is None:
                    gen._class_attr_rebinds = {}
                if getattr(gen, '_class_attr_rebinds_scanned_ids', None) is None:
                    gen._class_attr_rebinds_scanned_ids = set()
                temp_gen._class_attr_rebinds = gen._class_attr_rebinds
                temp_gen._class_attr_rebinds_scanned_ids = gen._class_attr_rebinds_scanned_ids
                temp_gen._all_transitive_stmts_ordered = gen._all_transitive_stmts_ordered
                temp_gen._all_transitive_stmts_ids = gen._all_transitive_stmts_ids
                # share: Phase 2 per-statement field-access-scan caches
                # (see their own declaration next to
                # _all_transitive_stmts_ordered in __init__).
                temp_gen._field_scan_var_cache = gen._field_scan_var_cache
                temp_gen._field_scan_member_cache = gen._field_scan_member_cache
                # share: Phase 3 per-function param-usage-scan cache
                # (see its own declaration next to _field_scan_var_cache).
                temp_gen._param_usage_scan_cache = gen._param_usage_scan_cache
                # share: Phase 4 per-statement call-collection cache
                # (see its own declaration next to _param_usage_scan_cache).
                temp_gen._calls_in_stmts_cache = gen._calls_in_stmts_cache
                temp_gen._extra_search_paths = gen._extra_search_paths  # share: sys.path.insert dirs seen anywhere in the closure
                temp_gen.func_return_types = gen.func_return_types  # share across gens
                temp_gen.func_param_types = gen.func_param_types  # share across gens (mirrors func_return_types) — cross-module __init__ arg coercion
                # share: the self-host GimpleGen registry seed (parsed
                # `class GimpleGen` StructDef + the extracted-helper field
                # union + the frozen-signature flag). Read-only; every nested
                # temp_gen routes the same StructDef through its own
                # `_imported_typedef_structs` so `self`/`gen` params type
                # consistently. See gimple_codegen._selfhost_register_gimplegen.
                # EXPLICIT per-attribute copies, NOT the former
                # `for _sh_attr in ('_selfhost_gimplegen_stmts', ...):
                # hasattr(gen, _sh_attr) / setattr(temp_gen, _sh_attr, ...)`
                # loop: iterating a tuple of STRING literals boxes `_sh_attr`
                # to int64_t on the self-hosted path, so `hasattr(gen,
                # <boxed>)` was False for every entry and NO nested temp_gen
                # ever inherited `_selfhost_gimplegen_stmts`/`_sigs` — the
                # frozen GimpleGen signature table (362 entries on the
                # reference) was EMPTY in every nested temp_gen, so the
                # `GimpleGen__*` method externs (gimple_module_gen.py's
                # `_imported_typedef_structs` loop) were never emitted and
                # `./mojoc fire.py --dump-full` diverged from the python3
                # reference at the first `#ifndef _MOJO_STUB_GimpleGen_...`
                # block. Verified by file-tracing: reference
                # `stmts_none=0 nsigs=362` in all 36 gens, self-hosted
                # `stmts_none=1 nsigs=0` in 34 of 35.
                if hasattr(gen, '_selfhost_gimplegen_stmts'):
                    temp_gen._selfhost_gimplegen_stmts = gen._selfhost_gimplegen_stmts
                temp_gen._selfhost_gimplegen_loaded = gen._selfhost_gimplegen_loaded
                if hasattr(gen, '_selfhost_gimplegen_extra_fields'):
                    temp_gen._selfhost_gimplegen_extra_fields = gen._selfhost_gimplegen_extra_fields
                if hasattr(gen, '_selfhost_gimplegen_registered'):
                    temp_gen._selfhost_gimplegen_registered = gen._selfhost_gimplegen_registered
                if hasattr(gen, '_selfhost_gimplegen_sigs'):
                    temp_gen._selfhost_gimplegen_sigs = gen._selfhost_gimplegen_sigs
                if hasattr(gen, '_selfhost_gimplegen_dict_vts'):
                    temp_gen._selfhost_gimplegen_dict_vts = gen._selfhost_gimplegen_dict_vts
                if hasattr(gen, '_selfhost_gimplegen_elem_anns'):
                    temp_gen._selfhost_gimplegen_elem_anns = gen._selfhost_gimplegen_elem_anns
                # share: `self._compiled_modules`-based dedup (line above,
                # `_compiled_modules`) means a module can be Pass1b-scanned
                # exactly ONCE, in whichever temp_gen happens to compile it
                # first — a later sibling/ancestor module that also imports
                # the same (already-compiled, dedup-skipped) class and calls
                # one of its @staticmethod/@classmethod methods would find
                # the mangled name in the (correctly, globally-shared)
                # `func_return_types` above but NOT in a fresh, per-temp_gen
                # `_static_methods`/`_classmethod_names` — silently
                # mis-classifying a real static/classmethod call at the
                # call-site gate in `_lower_call` (~line 13020). Must be
                # shared the same way `func_return_types` is, not left to
                # each temp_gen's own disposable copy.
                temp_gen._static_methods = gen._static_methods
                temp_gen._classmethod_names = gen._classmethod_names
                temp_gen._sub_toplevels = gen._sub_toplevels  # share the ordered list of sub-toplevels
                temp_gen._module_globals = gen._module_globals  # share module globals tracking
                temp_gen._module_global_inits = gen._module_global_inits  # share global inits
                temp_gen._module_dyn_globals = gen._module_dyn_globals  # share the overflow-namespace modules (emit_infra)
                # share: "is this bare name a recognized imported MODULE"
                # (gimple_codegen.py __init__) -- an ALREADY real instance
                # attribute (not a bare local) that was never added to this
                # sharing block, same bug class as `_auto_stubbed` above. A
                # nested temp_gen with its own fresh, empty copy forgets
                # that e.g. `ownership_destruct` was imported as a module
                # in the enclosing context, so `ownership_destruct.analyze_
                # function(...)` (a real, correctly-resolved module-
                # qualified call everywhere else) gets misread as a method
                # call on an unknown local (inferred int64_t) and silently
                # auto-stubbed instead -- confirmed directly: self-hosted
                # `--dump t_list.mojo` then finds 0 ownership-free
                # candidates where python3 finds 1, a real stage1-vs-
                # stage2 `make bootstrap` divergence (missing `mojo_
                # cleanup_push_list`/`mojo_list_free`/`mojo_cleanup_
                # cancel_n` in t_list.ci).
                temp_gen._module_alias_names = gen._module_alias_names
                # share: the "unresolved import" stub-declaration dedup set
                # (see its own declaration in gimple_codegen.py __init__)
                # -- must be shared like _module_globals/_module_global_
                # inits just above, or each of a heavily-referenced
                # symbol's many importing fragments re-emits its own copy.
                temp_gen._emitted_unresolved_stub_syms = gen._emitted_unresolved_stub_syms
                # share: the "auto-stub a not-yet-resolved struct method"
                # dedup set (gimple_gen_methods.py's `_lower_struct_
                # method_call`) -- ALREADY a real instance attribute (not
                # a bare local), but never added to this sharing block,
                # so every nested temp_gen got its own fresh, empty copy
                # instead of sharing the root's. Confirmed as the actual
                # cause of a heavily-referenced class (e.g. GimpleGen
                # itself, ~363 methods) getting its auto-stub declarations
                # re-emitted once per importing fragment (~56x, 20328
                # total occurrences for 363 unique names in a real
                # `fire.py --dump-full`) -- each fragment's own empty set
                # independently concluded "I haven't stubbed this yet".
                temp_gen._auto_stubbed = gen._auto_stubbed
                # NOTE: `_elaborated_externs` (gimple_codegen.py __init__)
                # is deliberately NOT shared here, despite looking like an
                # obvious candidate (it's where GimpleGen's own ~363
                # method stub declarations get recorded as "already
                # emitted", and unshared it's the actual cause of those
                # stubs being re-emitted once per importing fragment --
                # confirmed directly). Sharing it makes things WORSE, not
                # better: gen_module_impl's own emission of this list
                # (`for _decl in self._elaborated_externs: parts.append(
                # _decl)`) runs ONCE PER FRAGMENT and dumps the list's
                # ENTIRE CURRENT CONTENTS every time, not just entries
                # added since that fragment's own last check -- sharing
                # the list so it keeps growing across fragments means
                # EACH LATER fragment's own emission re-dumps everything
                # every EARLIER fragment already emitted too, compounding
                # the duplication instead of fixing it (confirmed: total
                # occurrences went UP, 20328 -> 26136, when this sharing
                # line was tried). The actual fix is a POST-PROCESSING
                # dedup of the final assembled text (see gimple_codegen.
                # _dedup_guarded_blocks), the same technique already used
                # for the toplev-struct duplication -- not a sharing fix.
                if hasattr(gen, '_global_to_module'):
                    temp_gen._global_to_module = gen._global_to_module  # share global -> module mapping
                # share: async/generator API tables across modules so
                # cross-module async composition (await on an async fn
                # defined in another module) can resolve the callee's
                # API without failing (Phase 5).
                temp_gen._async_api = gen._async_api
                temp_gen._generator_api = gen._generator_api
                temp_gen._generator_method_api = gen._generator_method_api
                # share: the (home-qualifier, fn-name)-keyed cross-module
                # generator registry — every module inlined into this
                # whole-program compile must see every OTHER module's
                # compiled generators, or an aliased import of one (`from
                # a import walk as walk_a`) can't bind to its api at all.
                # _imported_generator_bindings deliberately stays
                # per-instance: each module's import bindings are its own.
                temp_gen._generator_home_api = gen._generator_home_api
                # share: a generator held in a module global (`_coro = _coro()`)
                # is recorded by its DEFINING module's store and read by an
                # importer through the accessor; both tables are keyed by
                # (defining module, name) so sharing them cannot cross-wire two
                # modules' same-named globals. See `ginf.global_generator_key`.
                temp_gen._global_generator_api = gen._global_generator_api
                temp_gen._global_generator_api_poisoned = gen._global_generator_api_poisoned
                # share: link mode's own link-line accumulators
                # (dylibs/objects the final `fire.py build` link step
                # needs — see compile_linked's own docstring) must be
                # visible to and mutated by EVERY nested temp_gen this
                # do_imports=True recursion spins up, not just the one
                # `self` happens to be at this particular nesting level
                # — a `_link_inline_modules`-fallback-compiled sibling
                # module (parsing.py) can itself `import` a further
                # sibling (lexer.py) that only THIS deeper temp_gen ever
                # sees; without sharing, anything that deeper temp_gen
                # adds to its own (fresh, per-instance) `_link_objects`/
                # `_link_needs_cxx_box` is invisible to the link_imports
                # =True ROOT `compile_linked` ultimately reads from (see
                # `_link_needs_cxx_box`'s own declaration for the fuller
                # story, and this method's own cpp-unit-compile call
                # site below for the concrete case that surfaced this —
                # “COMPILE_FAIL: Tools/cases_generator/parser.py”).
                # `_link_dylibs` shared for the identical reason (a
                # nested import's own further imports recording a
                # dylib). Harmless, unread dead data for a do_imports=
                # True-only (non-link) root build — nothing outside
                # `compile_linked` (always `link_imports=True`) ever
                # reads these three.
                temp_gen._link_objects = gen._link_objects
                temp_gen._link_dylibs = gen._link_dylibs
                temp_gen._link_needs_cxx_box = gen._link_needs_cxx_box
                temp_gen.link_program = gen.link_program
                temp_gen._needs_async_runtime_box = gen._needs_async_runtime_box
                # Companion .cpp texts this closure built for IMPORTED
                # modules: shared by reference so a companion discovered at
                # any nesting depth reaches the ROOT entry point's
                # `_refuse_dropped_companion` guard (the same reason the
                # three link-line accumulators just above are shared).
                temp_gen._dropped_companion_cpp = gen._dropped_companion_cpp
                # Cross-module generator scalar contracts: share the
                # importing side's collected hints with THIS temp_gen —
                # gen_module applies the entries matching its own
                # module_name right after its _inferred_param_types init
                # (see the merge there), so the generator eligibility pass
                # resolves each unannotated param via _param_ctype from the
                # caller's real char */double instead of int64_t defaults.
                if getattr(gen, '_xmod_gen_param_hints', None):
                    temp_gen._xmod_gen_param_hints = gen._xmod_gen_param_hints
                temp_gen._closure_number_slots = gen._closure_number_slots
                temp_gen._number_locals = gen._number_locals
                temp_gen._number_words = gen._number_words
                # Companion list-ELEMENT hints (see _xmod_gen_elem_hints's
                # docstring) — shared identically; the temp_gen merges the
                # entries matching its own module_name into
                # _param_list_elem_types, which _gen_cpp_generator_unit seeds
                # into the coroutine-body emitter's local-elem registry.
                if getattr(gen, '_xmod_gen_elem_hints', None):
                    temp_gen._xmod_gen_elem_hints = gen._xmod_gen_elem_hints
                # Cross-module CONSTRUCTOR field-type hints (see
                # _xmod_ctor_field_hints' docstring) — shared identically;
                # the temp_gen merges the entries matching its own
                # module_name straight into its own struct_field_types.
                if getattr(gen, '_xmod_ctor_field_hints', None):
                    temp_gen._xmod_ctor_field_hints = gen._xmod_ctor_field_hints
                    temp_gen._xmod_ctor_field_conflict = gen._xmod_ctor_field_conflict

                # Share the struct-__init__ registries by reference and
                # pre-register every StructDef.__init__ reachable in the
                # whole transitive closure BEFORE this module's bodies are
                # lowered. Without this, a cross-module `Class(kw=...)`
                # constructor whose class lives in a not-yet-lowered sibling
                # (e.g. gimple_gen_resolve.py's own
                # `gimple_codegen.GimpleGen(do_imports=True, ...)`) missed
                # `_struct_has_init`, fell to _lower_struct_constructor's
                # field-assignment fallback, and emitted `_alloc_GimpleGen()`
                # + raw field stores with NO `GimpleGen___init__(...)` call —
                # so every dict field (`_actual_types`, `_module_stmts`, ...)
                # stayed NULL and the shimless `--dump-full` SIGSEGV'd in
                # `_dict_set_raw_seq_kind`. (Invisible until now because
                # `stage2/mojo --dump-full` is shimmed to python3 in
                # `make bootstrap`.)
                temp_gen._struct_has_init = gen._struct_has_init
                temp_gen._struct_init_params = gen._struct_init_params
                temp_gen._struct_init_defaults = gen._struct_init_defaults
                temp_gen._struct_method_names = gen._struct_method_names
                _register_closure_struct_inits(gen, stmts)

                # A3 stack-switch coroutine lowering for this SIBLING module
                # too (mirrors _run_pipeline's own call). Without it, a
                # generator defined in an imported module still goes through
                # the gimple_cpp_* path while the root module's went through
                # gimple_gen_coro -- a split that leaves the client .c
                # referencing symbols nobody defines.
                # The importers' call sites (`gen._closure_call_stmts`) are
                # handed in so `<module_name>.<gen>(...)` types this module's
                # generator slots; the module's own statements are appended
                # for ITS imports, so a generator reached through a chain of
                # imports sees every call site compiled before it.
                # One-hop calls into gimple_codegen: the two-hop
                # `gimple_codegen.gimple_gen_coro.lower(...)` spelling is a module-attribute
                # read the compiled compiler resolved at RUN time and missed
                # (`AttributeError: gimple_gen_coro` compiling an imported module).
                _ss_pair: list = gimple_codegen.coro_lower_imported(
                    stmts, gen._closure_call_stmts, module_name, str(_abspath))
                stmts = _ss_pair[0]
                _ss_meta = _ss_pair[1]
                temp_gen._closure_call_stmts = gen._closure_call_stmts + [stmts]
                if _ss_meta:
                    gimple_codegen.coro_register_imported(temp_gen, _ss_meta)
                    publish_a3_generators(temp_gen, _ss_meta)

                code = temp_gen.gen_module(stmts)

                # Link mode's 4th coroutine-code source: a PLAIN (non-
                # generic) top-level generator/async function defined in
                # a transitively-imported SIBLING module (possibly
                # several `_compile_imported_module` levels deep — e.g.
                # parser.py -> parsing.py -> lexer.py, where `lexer` is
                # only ever reached via parsing.py's own `import lexer`,
                # not directly by the link_imports=True ROOT). compile_
                # linked's own docstring only ever documented 3 sources
                # of coroutine code to link (the root module's own
                # gen.generated_cpp, an elaborated generic's monomorphize
                # .instantiate cpp_object, dylib-resident stdlib
                # generators); this module's own `temp_gen.gen_module
                # (stmts)` call just above ALREADY independently computed
                # the correct self-contained C++ coroutine translation
                # unit for e.g. lexer.py's `tokenize()`
                # (temp_gen.generated_cpp, populated by the identical
                # "if self._generator_cpp_units:" preamble-assembly step
                # the root gen's own gen_module uses) -- it was simply
                # discarded here, returning only (code, stmts). That is
                # why parser.py's `.c` side always correctly REFERENCED
                # `_mojogen_lexer_tokenize_start/_resume/_value/_destroy`
                # (`_generator_api` is shared by reference with `self`,
                # a few lines up, so the call site sees the right
                # module-qualified base name -- `_func_qualifier` derives
                # it from temp_gen's own `module_name`, the SAME value
                # used to build the base name inside temp_gen.
                # generated_cpp itself, so the two sides always agree)
                # but nothing ever compiled or LINKED IN the actual
                # definition -- an undefined-symbol link failure, not a
                # compile error (see bugs/COMPILE_FAIL_Tools_cases_
                # generator_parser.md).
                #
                # Compile it into its own self-contained CAS-cached
                # object here, exactly like an elaborated generic's own
                # cpp_object (monomorphize.instantiate) gets compiled
                # and added onto the link line (_ensure_generic_struct /
                # _emit_generic_instantiation, above) -- same idea, a 4th
                # call site for it. `temp_gen.generated_cpp` is fully
                # self-contained (its own boilerplate/typedefs/extern
                # decls, assembled from temp_gen's own state), so
                # compiling it as its own separate translation unit
                # needs no merging with the root's own generated_cpp or
                # any other inline module's -- avoids the double-
                # compile/duplicate-symbol hazard a shared-TU merge
                # would risk.
                #
                # NOT gated on self.link_imports: `self` here can be an
                # intermediate do_imports=True-only temp_gen (compiling
                # parsing.py) rather than the link_imports=True ROOT —
                # `_link_objects`/`_link_needs_cxx_box`, shared by
                # reference all the way down from the root (see the
                # sharing block just above), are what actually carry
                # this to `compile_linked`, not the LOCAL truth of
                # `self.link_imports`/`self.do_imports` at whichever
                # nesting level happens to do the work. Unconditional,
                # mirroring `_ensure_generic_struct`/`_emit_generic_
                # instantiation`'s identical no-gating convention for
                # the exact same `_link_objects`/`_link_needs_cxx`
                # pair — a do_imports=True-only (non-link) ROOT build
                # never reads any of these back (see their own
                # declarations), so this is a harmless no-op there,
                # same as the existing generic-instantiation sites
                # already are for that pipeline.
                if temp_gen.generated_cpp:
                    # This companion's DEFINITIONS are not part of any
                    # artifact the inline entry points return (only
                    # `compile_linked`/`compile_to_gimple_with_cpp`'s
                    # `link_objects_out` can hand the compiled object on).
                    # Record the text so the ROOT's `_refuse_dropped_companion`
                    # can name the symbols the discarded `.ci` would otherwise
                    # leave undefined; an imported generator that only the
                    # C++ path accepts used to be a raw link error here.
                    gen._dropped_companion_cpp.append(temp_gen.generated_cpp)
                    _link_mod_cpp_obj = gen._compile_link_inline_cpp_unit(
                        temp_gen.generated_cpp)
                    if (_link_mod_cpp_obj is not None
                            and _link_mod_cpp_obj not in gen._link_objects):
                        gen._link_objects.append(_link_mod_cpp_obj)
                        gen._link_needs_cxx = True
                        gen._link_needs_cxx_box[0] = True

                # Store parsed stmts for this module so parent gens can access them
                # (importers read imported modules' signatures from it; without
                # it every cross-module call got an int64_t prototype).
                gen._module_stmts[module_name] = stmts
                # Pre-register functions from self-host sibling modules before
                # lowering dependent call sites (fixes cycles between siblings).
                try:
                    from fire_compiler import FunctionDef
                    _SH_PREFIXES = ('mojo.', 'gimple_', 'ast_rewriter', 'mlir', 'regex_compile',
                                    'module_loader', 'ownership_destruct', 'fire_compiler',
                                    'determinism_trace', 'imports', 'elaborate', 'monomorphize',
                                    'comptime', 'cas', 'build_stdlib_dylib', 'driver')
                    _is_sh = False
                    for _pref in _SH_PREFIXES:
                        if module_name.startswith(_pref):
                            _is_sh = True
                            break
                    if _is_sh and hasattr(gen, '_imported_func_home'):
                        for _ms in (stmts or []):
                            if isinstance(_ms, FunctionDef):
                                try:
                                    gen._imported_func_home.setdefault(_ms.name, module_name)
                                except Exception:
                                    pass
                except Exception:
                    pass
                # Incrementally extend the flat, pre-deduped mirror (see
                # the `_walk_ast` re-scan bug
                # Phase 1) — O(this module's own stmt count), done once
                # per module ever, instead of leaving every ancestor
                # level to re-flatten the whole (growing) _module_stmts
                # dict from scratch on its own way through gen_module.
                for _ts in stmts:
                    _tsid = id(_ts)
                    if _tsid not in gen._all_transitive_stmts_ids:
                        gen._all_transitive_stmts_ids.add(_tsid)
                        gen._all_transitive_stmts_ordered.append(_ts)
                # Return both code and parsed statements
                _release_import_snapshots(modules_before, ptr_helpers_before, emitted_structs_before,
                                          inline_defs_before, emitted_allocs_before, funcptr_needed_before,
                                          funcptr_emitted_before, str_pool_declared_before,
                                          emitted_c_helpers_before, regex_progs_defined_before,
                                          emitted_list_marshalling_before, emitted_singletons_before,
                                          stub_syms_before, auto_stubbed_before, compiling_paths_before,
                                          imported_func_home_before, imported_struct_home_before,
                                          inline_mod_qual_before)
                return (code, stmts)
            except Exception as e:
                # `print`, NOT `sys.stderr.write`: the self-hosted backend
                # has no lowering for `sys.stderr.write` (it faults —
                # `mojo_subprocess_stderr` deref of a NULL handle), so on a
                # shimless `--dump-full` a module whose compile legitimately
                # raises (and is meant to fall back to source inclusion via
                # the rollback below) instead crashed the whole run inside
                # this handler. `print(..., flush=True)` is the diagnostic
                # channel that works in the compiled binary.
                print(f"# ERROR: compiling imported module {module_name!r} from {path}: {e}", flush=True)
                # Rollback: remove any modules/helpers/structs added during this failed
                # compilation so the outer module can re-compile them and include their code.
                for _m in list(gen._compiled_modules - modules_before):
                    gen._compiled_modules.discard(_m)
                for _h in list(gen._emitted_ptr_helpers - ptr_helpers_before):
                    gen._emitted_ptr_helpers.discard(_h)
                for _s in list(gen._emitted_structs - emitted_structs_before):
                    gen._emitted_structs.discard(_s)
                for _d in list(gen._global_inline_defs - inline_defs_before):
                    gen._global_inline_defs.discard(_d)
                for _a in list(gen._emitted_allocs - emitted_allocs_before):
                    gen._emitted_allocs.discard(_a)
                for _n in list(gen._funcptr_builtins_needed - funcptr_needed_before):
                    gen._funcptr_builtins_needed.discard(_n)
                for _e in list(gen._emitted_funcptr_builtins - funcptr_emitted_before):
                    gen._emitted_funcptr_builtins.discard(_e)
                # The other per-TU "already emitted" registries — see the
                # snapshot block above for why each of these marks is tied to
                # text this handler is about to discard.
                for _d in list(gen._str_pool_declared - str_pool_declared_before):
                    gen._str_pool_declared.discard(_d)
                for _h in list(gen._emitted_c_helpers - emitted_c_helpers_before):
                    gen._emitted_c_helpers.discard(_h)
                for _p in list(gen._regex_progs_defined - regex_progs_defined_before):
                    gen._regex_progs_defined.discard(_p)
                for _m in list(gen._emitted_list_marshalling - emitted_list_marshalling_before):
                    gen._emitted_list_marshalling.discard(_m)
                for _s in list(gen._emitted_singletons - emitted_singletons_before):
                    gen._emitted_singletons.discard(_s)
                for _y in list(gen._emitted_unresolved_stub_syms - stub_syms_before):
                    gen._emitted_unresolved_stub_syms.discard(_y)
                for _b in list(gen._auto_stubbed - auto_stubbed_before):
                    gen._auto_stubbed.discard(_b)
                # The self-import guard entries this attempt added (this
                # file plus every nested file whose code lived in the
                # `imported_code` about to be destroyed) go with the code —
                # see the snapshot's own comment for the measured
                # `_regexes.py` consequence of the stale entry: a file
                # permanently "mid-initialization" whose later importers
                # are all refused, leaving call sites for symbols nothing
                # defines.
                for _p in list(gen._compiling_file_paths - compiling_paths_before):
                    gen._compiling_file_paths.discard(_p)
                # `_sub_toplevels` (snapshot at the top of the loop, `sub_
                # toplevels_before`) is the shared ordered list of submodule
                # toplevel-function names the root's `main()` must call, and
                # each entry's DEFINITION lands in that module's own parts —
                # the same `code` string this handler throws away whole. A
                # failed attempt's entry survives its definition, so the root
                # preamble declares the name (`void __X_toplevel(void);`) and
                # `main()` calls it while no object defines it — an
                # undefined-symbol link failure. Measured on the same
                # c_parser cluster as the guard leak above: the failed
                # `c_parser/info.py` attempt registered `__parser__regexes_
                # toplevel` (its `.parser._regexes` spelling) while the
                # sibling's later successful `._regexes` compile registered
                # `___regexes_toplevel` and defined only THAT one — the
                # stale name was declared and called from main with no body.
                # Truncate, don't clear: an outer module's own entry
                # (registered before this attempt's snapshot) is not this
                # failed attempt's to retract.
                del gen._sub_toplevels[sub_toplevels_before:]
                # The three spelling-claim registries — see the snapshot
                # block above for the measured c_parser poisoning chain
                # (corpse qualifier dictating the survivor's own definition
                # + the corpse's home claim dictating `._common`'s call-
                # site suffix) and for why the SIGNATURE registries are
                # deliberately NOT in this list (re-published per winning
                # spelling; rolling them back exposed a measured
                # `conflicting types` on c_analyzer/__main__.py).
                # An explicit scan, not `list(d.keys() - snapshot)`: compiled, `d.keys()` is a LIST and
                # `mojo_set_difference` reads its first operand as a set's slot array, so this walked a
                # list's memory as set slots (a `KeyError: 0` before, a crash in `_str_hash` once a module
                # actually failed and rolled back). Same keys: those added since the snapshot.
                for _k in list(gen._imported_func_home.keys()):
                    if _k not in imported_func_home_before:
                        if _k in gen._imported_func_home:
                            del gen._imported_func_home[_k]
                # An explicit scan, not `list(d.keys() - snapshot)`: compiled, `d.keys()` is a LIST and
                # `mojo_set_difference` reads its first operand as a set's slot array, so this walked a
                # list's memory as set slots (a `KeyError: 0` before, a crash in `_str_hash` once a module
                # actually failed and rolled back). Same keys: those added since the snapshot.
                for _k in list(gen._imported_struct_home.keys()):
                    if _k not in imported_struct_home_before:
                        if _k in gen._imported_struct_home:
                            del gen._imported_struct_home[_k]
                # An explicit scan, not `list(d.keys() - snapshot)`: compiled, `d.keys()` is a LIST and
                # `mojo_set_difference` reads its first operand as a set's slot array, so this walked a
                # list's memory as set slots (a `KeyError: 0` before, a crash in `_str_hash` once a module
                # actually failed and rolled back). Same keys: those added since the snapshot.
                for _k in list(gen._inline_module_qualifiers.keys()):
                    if _k not in inline_mod_qual_before:
                        if _k in gen._inline_module_qualifiers:
                            del gen._inline_module_qualifiers[_k]
                # doc/OWNERSHIP_MODEL.md Phase 3's per-function state
                # (gimple_gen_infra.py's begin_function/_owned_free_
                # candidates) is NOT tied to modules_before/etc like the
                # sets above, but a failed nested-module compile attempt
                # can still have called begin_function for some function
                # inside the module that just failed, leaving `gen.
                # _owned_free_candidates`/`_owned_free_pushed`/`_owned_
                # stack_allocated` pointing at sets built during (and
                # scoped to) that now-abandoned compile attempt. Whatever
                # code runs next (this module's own outer function, or
                # the next sibling) must not see that stale state — reset
                # exactly like `reset_no_candidates` does for a
                # struct-method/toplevel body this analysis doesn't
                # cover. Found via a real, reproducible `make bootstrap`
                # crash: `mojo_set_update` dereferencing a `MojoSet *`
                # whose bytes were garbage, immediately downstream of a
                # "cannot compile module: ... is ambiguous" rollback.
                gen._owned_free_candidates = set()
                gen._owned_free_pushed = set()
                gen._owned_stack_allocated = set()
                gen._scoped_free_candidates = set()
                gen._str_accumulators = set()
                gen._exc_free_names = set()
                gen._exc_free_bare = []
                gen._scope_armed = set()
                gen._scope_live = []
                gen._scope_live_depth = []
                gen._scope_live_fn = []
                # Remember this module failed for this root compile so the
                # next parent that imports it doesn't redo the failed compile.
                if hasattr(gen, '_failed_modules'):
                    gen._failed_modules.add(module_name)
                # Note: _module_globals / _module_global_inits are intentionally NOT
                # rolled back. Partial data from a failed compilation (e.g. build_stdlib_dylib
                # failing but having populated its globals) is still needed so that the
                # module's globals struct typedef can be emitted for callers that reference it.
                _release_import_snapshots(modules_before, ptr_helpers_before, emitted_structs_before,
                                          inline_defs_before, emitted_allocs_before, funcptr_needed_before,
                                          funcptr_emitted_before, str_pool_declared_before,
                                          emitted_c_helpers_before, regex_progs_defined_before,
                                          emitted_list_marshalling_before, emitted_singletons_before,
                                          stub_syms_before, auto_stubbed_before, compiling_paths_before,
                                          imported_func_home_before, imported_struct_home_before,
                                          inline_mod_qual_before)
                continue

    # Module not found (e.g. stdlib module like sys, os)
    #
    # A module that is a real Python module is provided by the runtime
    # (myinterpreter's importlib path) and is NOT an error. A module that is
    # neither on the search path nor importable as Python is a genuine
    # missing module: modular rejects it at compile time
    # (`error: unable to locate module 'X'`), and so do we (2026-11-09,
    # the diagnostics missing-validation work). `loc` is None for
    # a compiler-synthesized name (a `from X import Y` joined candidate, a
    # link-inline module), which is not an import site and must not raise.
    if isinstance(loc, str) and ':' in loc:
        _raise_missing_module(gen, module_name, loc)
    return (None, [])


def _source_defines_struct(name: str, text: str) -> bool:
    """Does `text` (a module's source) DEFINE a struct/class called `name`?

    `class X:` and `struct X:` are the same node to this parser —
    `fire_compiler._parse_struct` accepts `class X:` unconditionally and
    `_parse_statement` routes it straight there — so both spellings are
    matched, and both require a `(`-bearing base-class list or a `:` body
    so that a mere mention (`x = Box`, `def f(b: Box)`) is not mistaken
    for the definition.

    ONE definition, two callers: `_classify_unresolved_export` below (the
    `from M import X` spelling) and `_inline_bare_import_struct` (the
    `import M` + `M.X` spelling). They must agree, exactly as the two
    duplicated copies of the classifier this function replaced had to be
    collapsed for the same reason — see that function's own docstring."""
    return gimple_ctypes.source_declares(text, ['struct', 'class'], name, '(:')


def _type_param_member_mentioned(text: str, param: str, members: list) -> bool:
    """`re.search(rf'\\b{param}\\s*\\.\\s*(?:M1|M2|...)\\b', text)` without a
    run-time regex (see `gimple_ctypes.source_decl_ends`)."""
    n = len(text)
    for _st in gimple_ctypes.word_starts(text, param):
        j = int(_st) + len(param)
        while j < n and gimple_ctypes._decl_scan_space(text[j]):
            j += 1
        if not (j < n and text[j] == '.'):
            continue
        j += 1
        while j < n and gimple_ctypes._decl_scan_space(text[j]):
            j += 1
        for _m in members:
            ms = _as_str(_m)
            e = j + len(ms)
            if text.startswith(ms, j) and (
                    e >= n or not gimple_ctypes._decl_scan_word_char(text[e])):
                return True
    return False


def _classify_unresolved_export(gen, sym: str, name: str, inline_module: str,
                                 src_path: str, text: str) -> bool:
    """Link mode: how to make an imported name available when the module has
    no concrete export for it (no dylib reflection entry, not in
    module_loader's stdlib/test export table) — the only two answers are
    "elaborate it on demand at the use site" and "inline the whole module".
    Records the first and returns True if `name` was recognised in `text`
    (the source of `src_path`), else returns False having recorded nothing.

    `sym` is the name actually bound here (an alias, or `name` itself),
    `inline_module` the module string to add to `_link_inline_modules`.

    One function, not two: this classification used to be a 15-branch
    `if/elif` ladder written out TWICE inside `_register_link_imports` —
    once over the module's own source and once over its `__init__.mojo`
    package siblings — with only the scanned text and the recorded source
    path differing. The duplicated copy is the one that drifted: it knew
    `struct` and `def` but not `class`, so a name this compiler's OWN parser
    turns into a StructDef (`fire_compiler._parse_struct` accepts
    `class X:` unconditionally, and `_parse_statement` routes it straight
    there) matched nothing, the module was never inlined, and the client's
    `X.ATTR` / `X(...)` bound to the extern-preamble's `weak` "unavailable
    in compiled mode" stub — a wrong value printed into the program's own
    stdout, exit 0 (the cross-module-import report's rows 1-4; see the
    2026-09-29 section of bugs/hard/README.md). A source-text classifier
    cannot be exhaustive about
    spelling, so it has to be the same classifier everywhere.

    Text-based, deliberately: this only runs when the module is NOT reachable
    through any structured interface (no dylib, not a tracked stdlib/test
    module), and the authoritative answer for the single-TU path is the
    PARSED module — `_compile_imported_module` re-parses the same file
    anyway. The regexes are a routing decision, not a type decision; every
    type the imported name gets still comes from the inlined module's own
    compile."""
    # `source_declares`/`source_decl_ends`, not a regex built around the
    # name: see `source_decl_ends` for why the compiled compiler cannot run
    # one.
    if gimple_ctypes.source_declares(text, ['struct'], name, '['):
        gen._imported_generic_structs.setdefault(sym, src_path)
        return True
    # A declaration with a BRACKETED head (`def f[T]()`) makes this a generic;
    # one with a bare head (`def f()`) does not. A name with BOTH -- Mojo's
    # overloaded free functions routinely pair them (`is_apple_gpu()` and
    # `is_apple_gpu[subarch: StaticString]()`) -- must be registered as an
    # OVERLOAD too, or the call site has no overload set to match and emits
    # the unsuffixed symbol, which no overload defines. The opener set is
    # `'(['`, not `'('`: a bracketed head is a declaration of the same name.
    _is_generic_fn = gimple_ctypes.source_declares(text, ['fn', 'def'], name, '[')
    if _is_generic_fn:
        gen._imported_generics.setdefault(sym, src_path)
    if len(gimple_ctypes.source_decl_ends(text, ['fn', 'def'], name, '([')) > 1:
        gen._imported_overloads.setdefault(sym, src_path)
        return True
    if _is_generic_fn:
        return True
    # A struct DEFINITION (not a generic one): inline the whole module, which
    # brings the typedef, its `__init__`, its methods and its class
    # attributes with it. `_source_defines_struct` is shared with the bare
    # `import M` + `M.X` spelling's caller — see its own docstring.
    if _source_defines_struct(name, text):
        gen._link_inline_modules.add(inline_module)
        return True
    if gimple_ctypes.source_declares(text, ['fn', 'def'], name, '('):
        gen._link_inline_modules.add(inline_module)
        return True
    # A module-level GLOBAL (`NAME = ...` / `NAME: T = ...` at column 0,
    # or a `var NAME ...` decl): inline the whole module, the same answer
    # a struct/fn member gets, so its globals struct and its
    # `<mod>__mojo_global_get_<name>` accessors land in this TU. Without
    # this branch a bare `import M` + `M.X` read was half-served: the
    # sibling export scan registered the accessor EXTERN and the read
    # called it, but no dylib behind a sibling outside MOJO_PATH defined
    # it and this classifier never inlined for a VarDecl -- `ld: Undefined
    # symbols: "_a__mojo_global_get_X"` on `fire.py build`, masked until
    # the driver stopped falling back to the inline pipeline on a link
    # failure (and a struct-typed global, which the scan withholds,
    # fell to a dynamic getattr on the NULL module marker instead of
    # the static field read the compiled-in module provides).
    # Deliberately NOT inlining when `imports.resolve_source` finds the
    # module on MOJO_PATH: that route already builds and links its
    # dylib, whose accessors define the same symbols -- inlining too
    # would emit a second definition of every one of them.
    if (gimple_ctypes.source_declares_global(text, name)
            or len(gimple_ctypes.source_decl_ends(
                text, ['var'], name, ':=', True)) > 0):
        _has_mojo_path_route = False
        try:
            import imports as _imp_g
            _has_mojo_path_route = _imp_g.resolve_source(inline_module) is not None
        except Exception as e:
            gimple_ctypes._debug_note(
                'resolve_source failed in global classification', e)
        if not _has_mojo_path_route:
            gen._link_inline_modules.add(inline_module)
        return True
    return False


def _bare_import_bindings(stmt) -> list:
    """Flat `[module, local_name, module, local_name, ...]` for every name a
    bare `import` statement binds — `import M`, `import M as A`,
    `import a.b` (which binds `a`) and each `extra` clause of the same
    shape.

    The local-name rule is `gen_module_impl`'s own ImportStmt scan's, copied
    deliberately: the marker this is used to look up has to be the name the
    compiler actually BOUND, and a second, subtly different spelling rule
    would silently never match (the same reason that scan reads `s.module` /
    `s.alias` directly instead of going through a helper).

    Flat list rather than a list of 2-tuples, and consumed by index: a
    freshly-built tuple that is then subscripted is a self-host trap
    documented at length in `mojo/middle/module_shared.py`
    (`_collect_import_modules_rec`)."""
    out = []
    _mod = _as_str(stmt.module)
    _alias = _as_str(stmt.alias)
    out.append(_mod)
    out.append(_alias if _alias else _mod)
    for _ex in (getattr(stmt, 'extra', None) or []):
        _exm = _as_str(_ex[0])
        _exa = _as_str(_ex[1])
        out.append(_exm)
        out.append(_exa if _exa else _exm)
    return out


def _module_marker_attribute_reads(stmts: list) -> dict:
    """`{identifier: [attribute, ...]}` for every `ident.attr` anywhere in
    this module — ONE AST walk for the whole module, so a module with N bare
    imports costs one walk and not N (the walk is the expensive half of
    `_inline_bare_import_struct`; see
    the `_walk_ast` re-scan bug (fixed; the memo and self-assign scan fixes are
    in the same commit).)"""
    out: dict = {}
    for _n in gimple_exprtypes._walk_ast(stmts):
        if not isinstance(_n, gimple_ctypes.MemberExpr):
            continue
        _obj = _n.obj
        if not isinstance(_obj, gimple_ctypes.IdentExpr):
            continue
        _lst = out.setdefault(_as_str(_obj.name), [])
        _lst.append(_as_str(_n.member))
    return out


def _dylib_member_host_roots(gen, module_name: str) -> list:
    """The host CPython Lib roots to search for `module_name` when it is a
    monolithic-dylib member (`build_stdlib_dylib.CPYTHON_DYLIB_MODULES`),
    else an empty list. The membership tuple and the roots are computed
    once per gen and cached on it (`_dylib_members_cache` /
    `_dylib_host_roots_cache`, flat lists -- the self-host tuple trap
    `_bare_import_bindings` documents), because `_module_candidate_paths`
    asks per imported name and a live `import build_stdlib_dylib` per
    ask is a filesystem-free sys.modules hit in the interpreted compiler
    but a raise-and-catch per ask in the compiled one. Local imports
    only, same discipline as `_is_cpython_dylib_member_path` below (this
    runs inside the self-hosted compiler too)."""
    _members = getattr(gen, '_dylib_members_cache', None)
    if _members is None:
        _members = []
        try:
            import build_stdlib_dylib as _bsdm_hr
            for _mbr in _bsdm_hr.CPYTHON_DYLIB_MODULES:
                _members.append(_as_str(_mbr))
        except Exception:
            pass
        _roots = []
        try:
            from host_python import host_stdlib_dir
            _std = host_stdlib_dir()
            if _std:
                _roots.append(_as_str(_std))
        except Exception:
            pass
        try:
            import imports as _imp_hr
            from module_loader import compiler_source_dir
            _sd = compiler_source_dir(__file__)
            for _anchor in (_sd, os.getcwd()):
                _r = _imp_hr.cpython_lib_root(_anchor)
                if _r and _as_str(_r) not in _roots:
                    _roots.append(_as_str(_r))
        except Exception:
            pass
        try:
            gen._dylib_members_cache = _members
            gen._dylib_host_roots_cache = _roots
        except Exception:
            pass
        _roots_out = _roots
    else:
        _roots_out = getattr(gen, '_dylib_host_roots_cache', None) or []
    if _as_str(module_name) not in _members:
        return []
    return list(_roots_out)


def _dylib_shim_path(name: str) -> str:
    """The tree-local source of dylib member `name`
    (`runtime/dylib_members/<name>.py`), or ''."""
    import module_loader
    _p = os.path.join(module_loader.compiler_source_dir(module_loader.__file__), 'runtime', 'dylib_members',
                      name + '.py')
    return _p if os.path.exists(_p) else ''


def _dylib_member_link_target(gen, mod: str, importer=None) -> bool:
    """True when a call on `mod.<function>` may name the monolithic stdlib
    dylib's own symbol although this unit compiles none of `mod`: `mod` is a
    dylib member and the dylib is on this unit's link line -- the module being
    compiled (`importer`) is itself a member, or a link-mode client. A member
    that is a tree-local shim is partial (`shutil` has one function), so only
    another member may call it; a user program's calls on it stay loud."""
    try:
        import build_stdlib_dylib as _bsdm_lt
        _members = _bsdm_lt.CPYTHON_DYLIB_MODULES
    except Exception:
        return False
    _mod = _as_str(mod)
    if _mod not in _members:
        return False
    if not _dylib_shim_path(_mod) and getattr(gen, 'link_program', False):
        return True
    _cur = importer or getattr(gen, '_current_filename', None)
    if not _cur:
        return False
    _cur = _as_str(_cur)
    if not _cur.endswith('.py'):
        return False
    _name = os.path.basename(_cur)[:-3]
    if _name not in _members:
        return False
    return (_is_cpython_dylib_member_path(_name, _cur)
            or os.path.abspath(_cur) == _dylib_shim_path(_name))


def _dylib_sibling_shim(gen, mod: str, importer) -> str:
    """The shim source a dylib member's import of member `mod` resolves to, or ''."""
    if not _dylib_member_link_target(gen, mod, importer):
        return ''
    return _dylib_shim_path(_as_str(mod))


def _is_cpython_dylib_member_path(mod: str, path: str) -> bool:
    """True when `path` is the host CPython Lib file for a module compiled
    into the monolithic stdlib dylib (`build_stdlib_dylib.
    CPYTHON_DYLIB_MODULES` -- `argparse` today): inlining it into this TU
    would emit a second definition of symbols the dylib already defines,
    and its transitive closure is the whole Lib graph besides. The Lib
    test is path-shaped, not name-shaped, so a project's OWN same-named
    sibling module still inlines exactly as before: a `<checkout>/Lib`
    directory, the running interpreter's stdlib directory, or the
    directory `imports.cpython_lib_root` answers for the file's own dir.
    Local imports only (this runs inside the self-hosted compiler too,
    where `build_stdlib_dylib`/`imports` are closure modules)."""
    try:
        import build_stdlib_dylib as _bsdm_mbr
        if mod not in _bsdm_mbr.CPYTHON_DYLIB_MODULES:
            return False
    except Exception:
        return False
    _dir = os.path.dirname(os.path.abspath(path))
    if os.path.basename(_dir) == 'Lib':
        return True
    try:
        from host_python import host_stdlib_dir
        if _dir == host_stdlib_dir():
            return True
    except Exception:
        pass
    try:
        import imports as _imp_mbr
        _lib = _imp_mbr.cpython_lib_root(_dir)
        return bool(_lib) and _lib == _dir
    except Exception:
        return False


def _inline_bare_import_struct(gen, stmt, marker_reads) -> None:
    """`import M` + a use of `M.<Class>` — inline M, the way the
    `from M import <Class>` spelling already does.

    `_register_link_imports` handled ONLY `FromImportStmt`, so a module
    reached through its own module object was never a candidate for
    `_link_inline_modules` and never appeared in this translation unit at
    all. The struct then had no field table here, `_lower_method_call`'s
    qualified-constructor check (emit_methods.py) had nothing to resolve
    against, and `M.Class(...)` fell to the generic scalar-receiver stub —
    `_t = x;  /* int64_t.Parameter() stubbed */`, the module HANDLE echoed
    back as the constructed object. Two measured consequences on the real
    `fire.py build` link-mode path, both from programs CPython runs cleanly:

      * `import insp` + `def show(p): return p.label()` +
        `show(insp.Parameter('v', 7))` printed `0`, exit 0 — a silent wrong
        value, and the reason the last remaining row of
        CODEGEN_method_call_on_struct_param_mistyped was still
        red (the identical program spelled `from insp import Parameter`
        printed `v` in the SAME build; that doc is deleted as of this fix —
        see the 2026-09-30 section of bugs/hard/README.md);
      * `x = insp.Parameter('v', 7); print(x.v)` raised
        `AttributeError: v`, exit 1, on the module handle.

    The member CLASS no longer matters, because the classifier is the shared
    one. This used to ask only `_source_defines_struct`, deliberately scoped
    to a struct "because a FUNCTION reached through a bare marker is a
    separately tracked bug with its own filed doc" — that doc is
    the bare-`import` module-qualified-call doc, which is closed by this
    change, so the exclusion has nothing left to exclude.
    `_classify_unresolved_export` is the same classifier the `from M import X`
    spelling uses, it already answers for a plain top-level FUNCTION (inline
    the module) as well as a struct, and the docstring of the two duplicated
    copies it replaced is the argument for using it here too: a
    source-text classifier that is not exhaustive about SPELLING has to be
    the same classifier everywhere. Without inlining, the member's own
    definition is not in this translation unit and not behind any dylib on the
    link line, so the call site the sibling-module branch resolves to a
    correctly QUALIFIED, overload-suffixed symbol that nothing defines:
    `ld: symbol(s) not found for architecture arm64: _deep_deep_fn_9f63a2`.

    Still scoped to a LOCAL PROJECT SIBLING, deliberately: a stdlib module
    has a dylib (or module_loader's source-level export table) behind it, and
    inlining it here would emit a second definition of symbols the link
    already binds to that dylib. A HOST SHIM is the same class as a local
    sibling, not as a stdlib module, despite its canonical name: it is
    in-tree source (`module_loader.host_shim_source`) with NO dylib behind
    it, so the stdlib/test-path skip below must not turn it away either —
    its file sits under TEST_PATH (`runtime/`), which is exactly how a
    `import max.gpu.host as mgh` + `mgh.DeviceContext` program used to
    build cleanly and then refuse at run time with "module
    'std.gpu.host' is not compiled into this binary".

    Records into `gen._link_inline_modules` (or the generic/overload tables);
    returns nothing."""
    _pairs = _bare_import_bindings(stmt)
    for _i in range(0, len(_pairs), 2):
        _mod = _pairs[_i]
        _local = _pairs[_i + 1]
        if _local == _mod and '.' in _mod:
            _local = _mod[:_mod.index('.')]
        # Existence-only resolution FIRST: `_parsed_import` below parses and
        # rewrites the module's AST, and a bare `import os` must not pay for
        # that just to be turned away by the stdlib check on the next line.
        _path = _submodule_source_path(gen, _mod)
        if not _path:
            continue
        import module_loader as _mlmod_bis
        # The stdlib/test skip, ONLY for a module that is not a host shim:
        # a shim's canonical name looks stdlib and its source file sits
        # under TEST_PATH, but it is in-tree source with no dylib behind
        # it — the local-sibling class this function exists to inline.
        if (_mlmod_bis.host_shim_source(_mod) is None
                and (_path.startswith(_mlmod_bis.STDLIB_PATH)
                     or _path.startswith(_mlmod_bis.TEST_PATH))):
            continue
        # A CPython Lib module compiled into the monolithic dylib
        # (`argparse`): same skip, same reason -- the dylib behind it
        # defines the symbols, and construction/dispatch reach it through
        # the alloc-by-tag + tagged-dispatch paths instead.
        if _is_cpython_dylib_member_path(_mod, _path):
            continue
        # A local sibling has no dylib behind it, so its code is in the
        # program only if it is inlined, and `import` must run it whatever
        # is read from it. It was inlined only when a function or class was
        # reached through the module object: an import for its data built
        # cleanly, never ran the module, and raised AttributeError on read.
        gen._link_inline_modules.add(_mod)
        _members = marker_reads.get(_local)
        if not _members:
            continue
        _res = gen._parsed_import(_mod)
        if not _res:
            continue
        _text = _as_str(_res[1])
        if not _text:
            continue
        for _m in _members:
            _classify_unresolved_export(gen, _m, _m, _mod, _path, _text)


def _import_scan_cond_state(gen, cond) -> int:
    """`1`/`0`/`-1` (CONST_TRUE/FALSE/UNKNOWN) for a branch condition, folded
    with the SAME evaluator the lowering uses (`gen._eval_const_bool_state`,
    which folds `sys.platform` and `sys.byteorder` against the host).

    The import scan below must agree with the lowering about which branches
    can run. It did not: `scan` walked every arm of every `if`, so a
    platform-only import in an arm that the lowering drops — CPython's
    `if sys.platform == 'win32': import _winapi` idiom, `shutil.py:49` — was
    reported as `error: unable to locate module '_winapi'` while the emitted
    C contained no trace of the branch (measured: the same file builds, links
    and runs correctly once that diagnostic is suppressed; see
    the Lib/contextlib compile-fail bug, closed a20n490).
    A condition this compiler cannot fold answers `-1` and everything is
    scanned exactly as before, so an unprovable arm keeps its diagnostic.

    An exception is `-1`, never `0`: a fold that breaks must not silently
    delete a live branch's imports."""
    try:
        return gen._eval_const_bool_state(cond)
    except Exception as e:
        gimple_ctypes._debug_note('import-scan branch fold failed', e)
        return -1


def _register_link_imports(gen, stmts: list) -> list:
    """Link mode (MODULE_CACHE_DESIGN.md): `import` is the seam. For each
    imported symbol, resolve its signature from the module's dylib
    `__mojo_reflect` ABI (imports.import_exports → read_reflection), register
    its return/param C types (so call sites lower correctly), and emit the
    `extern` declaration. Bodies are NOT inlined — they live in the linked
    dylib. Falls back to module_loader's source-level extraction when no dylib
    is available. Scans top-level and nested imports.
    """
    decls: list[str] = []
    seen: set[str] = set()

    def _param_ctypes(c_parameters):
        # c_parameters are like ["int64_t a", "char * s"]; keep the type only.
        out = []
        for cp in c_parameters or []:
            toks = cp.split()
            out.append(' '.join(toks[:-1]) if len(toks) > 1 else cp)
        return out

    def _parse_c_sig(sig):
        # "int64_t name (int64_t, char *)" -> ('int64_t', ['int64_t', 'char *'])
        head, _, rest = sig.partition('(')
        params = rest.rstrip(') ').strip()
        toks = head.strip().rsplit(None, 1)        # split off the function name
        ret = toks[0] if len(toks) == 2 else 'int'
        if not params or gimple_ctypes.TypeLattice.is_void(params):
            ptypes = []
        else:
            ptypes = [p.strip() for p in params.split(',')]
        return ret, ptypes

    def _exports(module):
        # `import` resolves the module's dylib, records it on the program's
        # link line (so the program links every dylib its imports resolved
        # through — the loader binds the symbols), and returns the reflection
        # ABI. Falls back to source-level extraction if no dylib is available.
        try:
            import imports as _imp
            entry = _imp.resolve(module)   # the one authoritative module per name
            if entry.dylib:
                if entry.exports and entry.dylib not in gen._link_dylibs:
                    gen._link_dylibs.append(entry.dylib)
                return entry.exports, True, entry.source
        except Exception as e:
            gimple_ctypes._debug_note(f'imports.resolve({module!r}) failed; falling back to load_module', e)
        # `source` was previously hardcoded to None on both fallback returns
        # below, which starved the caller's source-text-based generic/
        # overload detection (and, before this fix, the plain-struct case
        # entirely) of any source to read for modules imports.py's
        # MOJO_PATH-based resolver can't find — e.g. an ordinary sibling
        # .mojo file in a project with no dylib-building setup of its own
        # (mojolib's cpp_parser/, BUG-2026-032). _parsed_import already
        # does this resolution correctly (walking up from the current
        # file, same as _find_imported_struct/_resolve_test_relative_module).
        _sib_path = gen._parsed_import(module)[0]
        # A precompiled `.mojoc` signature artifact: no bodies to link and no
        # source-level exports to scan, but the stored struct/trait records
        # are what an instantiation must be conformance-checked against.
        if isinstance(_sib_path, str) and _sib_path.endswith('.mojoc'):
            _load_mojoc_signatures(gen, _sib_path)
            return {}, False, _sib_path
        # Guard BEFORE calling load_module, not just try/except around it:
        # this codegen's compiled try/except does not reliably catch a
        # raised exception, so a sibling `.py` compiler module (not under
        # STDLIB_PATH/TEST_PATH) reached module_loader's `raise ValueError
        # ("Only stdlib and test imports supported")` UNCAUGHT. See
        # ModuleLoader.can_resolve_module_path's docstring.
        import module_loader as _mlmod_exp
        if not _mlmod_exp.can_resolve_module_path(module):
            return {}, False, _sib_path
        try:
            return gimple_ctypes.load_module(module), False, _sib_path
        except Exception as e:
            gimple_ctypes._debug_note(f'load_module({module!r}) failed; treating module as empty', e)
            return {}, False, _sib_path

    # ONE walk of this module's AST for the `ident.attr` reads the bare-import
    # branch below needs, computed here rather than inside that branch so a
    # module with several bare imports pays for one walk. Module-level
    # function call, not a closure over `stmts`: the self-hosted path treats
    # a nested function's capture of a mutable local unreliably (see
    # `mojo/middle/module_shared.py::_collect_import_modules`'s docstring).
    _marker_reads = _module_marker_attribute_reads(stmts)

    def scan(stmt_list: list, guarded: bool):
        # `guarded`: inside a `try` body whose handler catches a failed import
        # (`comptime.try_guards_import`). The same rule the do_imports closure
        # collector applies: a guarded missing module is handled at run time,
        # so it is not refused here.
        for stmt in stmt_list:
            if isinstance(stmt, gimple_ctypes.ImportStmt):
                # A missing module is a compile-time error, in link mode too
                # (modular: `error: unable to locate module 'X'`). Checked
                # here, before the dylib/source resolution below silently
                # skips an unresolvable name.
                if not guarded:
                    _raise_missing_module(gen, stmt.module,
                                          f"{getattr(stmt, 'line', 0)}:{getattr(stmt, 'col', 0)}")
                # `import M` needs TWO things registered here, and they are
                # the only two arms of this ladder that ever matched a bare
                # import — see the unreachable `elif isinstance(stmt,
                # ImportStmt)` further down, whose whole body used to live
                # there and which this arm made dead code (two branches
                # landing in the same `if`/`elif` chain from two different
                # merges; the earlier one is the arm that runs).
                #
                # 1. `import M` + `M.Class` — the OTHER spelling of the
                #    FromImportStmt branch below, which was the only one
                #    this scan considered. See `_inline_bare_import_struct`.
                _inline_bare_import_struct(gen, stmt, _marker_reads)
                # 2. A plain `import a.b` binds `a` and makes the SUBMODULE
                #    `a.b` reachable as an attribute, so `a.b.f(...)` is a
                #    real cross-module call whose symbol link mode has to be
                #    able to provide. Registering the submodule for inlining
                #    is what stops that call site binding the extern
                #    preamble's `weak` "unavailable in compiled mode" stub —
                #    printing `tri: unavailable in compiled mode` then `0`,
                #    exit 0, with the diagnostic on the program's own stdout
                #    (bugs/CODEGEN_import_dotted_name_two_hop_attribute_
                #    call_exits_1.md's link-mode half; `test_gimple.py`'s
                #    `dotted_import_two_hop_attribute_call` is its
                #    regression, both pipelines, against CPython).
                #
                #    Only the DOTTED form, and only when nothing else can
                #    provide the module: a real dylib/reflection entry keeps
                #    its own path, and `import a` (no dot) names a module the
                #    normal machinery already handles. `import a.b as q` is
                #    left alone — the alias names the submodule directly,
                #    which is the single-hop spelling `_register_sym`
                #    already resolves — EXCEPT a HOST SHIM
                #    (`module_loader.host_shim_source`): there `_register_sym`
                #    resolves nothing (no dylib, no export table behind the
                #    name), so an aliased shim import falls through to the
                #    same empty-exports inlining as the non-aliased form
                #    below. Without this arm `import max.gpu.host as mgh`
                #    built cleanly and then refused `mgh.DeviceContext` at
                #    run time as an uncompiled module.
                for _im_pair in ([(stmt.module, stmt.alias)]
                                 + list(getattr(stmt, 'extra', None) or [])):
                    _im_m = gimple_ctypes._as_str(_im_pair[0])
                    if '.' not in _im_m:
                        continue
                    if gimple_ctypes._as_str(_im_pair[1]):
                        import module_loader as _mlmod_shim
                        if _mlmod_shim.host_shim_source(_im_m) is None:
                            continue
                    _exp2, _refl2, _src2 = _exports(_im_m)
                    if _exp2:
                        continue
                    if _src2 and gen._submodule_source_path(_im_m):
                        gen._link_inline_modules.add(_im_m)
            elif isinstance(stmt, gimple_ctypes.FromImportStmt):
                if not guarded:
                    _raise_missing_module(gen, stmt.module,
                                          f"{getattr(stmt, 'line', 0)}:{getattr(stmt, 'col', 0)}")
                exports, from_reflection, source = _exports(stmt.module)
                for _fip11 in (getattr(stmt, 'name_alias_strs', None) or []):
                    name = gimple_ctypes._fi_name(_fip11)
                    alias = gimple_ctypes._fi_alias(_fip11)
                    info = exports.get(name)
                    sym = alias if alias else name
                    # A CLASS import (`from datetime import date`) must
                    # record its struct alias here too (a20n467): the
                    # module-scope twin `_register_sym` does, but link
                    # mode's registrations never reach it, so a bare
                    # read of the class name (`date.today()`) found no
                    # alias record and lowered to the undeclared-name
                    # placeholder 0 — the tag word the class-value arm
                    # in `_lower_IdentExpr` keys on was never recorded.
                    # The writer is self-gating (returns None harmlessly
                    # for functions), so recording unconditionally here
                    # cannot capture a function name.
                    gen._note_struct_import_alias(stmt.module, sym, name)
                    # Overload registration must NOT be gated on `not info`:
                    # `exports`/`info` (the dylib-reflection or source-scan
                    # ABI lookup) records exactly ONE signature per bare
                    # name, so a genuinely overloaded free function (two-plus
                    # `def <name>(...)` in `source` with different param
                    # types — e.g. pwd/_macos.mojo's `_getpw_macos(uid:
                    # UInt32)` / `_getpw_macos(var name: String)`) still gets
                    # an `info` hit (for whichever overload the ABI/scan
                    # happened to pick, almost always the first declared),
                    # which used to short-circuit the `if not info:` block
                    # below — the ONLY place that ever populated
                    # `_imported_overloads` — so `_elaborate_overload_call`'s
                    # per-call-site signature match (gimple_gen_calls.py)
                    # never even ran. Every call site then fell through to
                    # the generic single-signature path, which always
                    # emitted a call to THAT ONE cached signature's mangled
                    # symbol regardless of the actual argument types —
                    # `pwd.getpwnam(name: String)`'s `_getpw_macos(name)`
                    # silently called the `(UInt32)`-parameter overload,
                    # truncating the `char *` argument to `uint32_t` (a real
                    # `-Wpointer-to-int-cast` warning and a wrong value, not
                    # just a diagnostic). Scanning for and registering
                    # overloads FIRST, unconditionally, lets the real
                    # per-call-site resolution run whenever the source
                    # genuinely defines more than one `<name>(...)`, with
                    # `info` still available below for every other
                    # (non-overloaded) import.
                    if source:
                        try:
                            _ov_src = open(source).read()
                        except Exception:
                            _ov_src = ''
                        if len(gimple_ctypes.source_decl_ends(
                                _ov_src, ['fn', 'def'], name, '([')) > 1:
                            gen._imported_overloads.setdefault(sym, source)
                    # Record the module source for any imported name, so a
                    # comptime call to it can be evaluated at compile time.
                    if source:
                        gen._imported_fn_sources.setdefault(name, source)
                    # A struct TYPE from a `.py` provider is not reflectable.
                    # `reflect._struct_layout_sig` encodes only annotated
                    # fields, and a Python class's `self.x = ...` fields have
                    # none, so the dylib's descriptor is `struct Token { }`
                    # and the importer would register an empty (or, for a
                    # compiler-root name, the compiler's hardcoded) layout
                    # for it. Drop the reflected entry and fall through to the
                    # source classification below, which inlines the module
                    # and so brings the class's real StructDef -- exactly the
                    # route a `.py` sibling outside MOJO_PATH already takes.
                    # Functions from the same module still come from the
                    # dylib (the `info` of kind 1/2 is untouched).
                    if (info and info.get('kind') == 3
                            and source and source.endswith('.py')):
                        info = None
                    if not info:
                        # Not a concrete export — if this is a bare `from
                        # PKG import SUBMODULE` (module marker, not a
                        # symbol defined inside PKG's own source), the
                        # submodule's own top-level functions/globals must
                        # still be lowerable if later read as a plain VALUE
                        # off the marker (`isfuture = base_futures.
                        # isfuture` — a real function bound to a module-
                        # level name, not called). Phase 0 registration
                        # (gimple_module_gen.py's FromImportStmt scan)
                        # already binds the marker itself into
                        # `imported_symbols`, which is all a CALL through
                        # it needs (`base_futures.isfuture(...)`, routed by
                        # `_lower_method_call`'s import-aware path) — but a
                        # bare-value read goes through `_lower_MemberExpr`'s
                        # `node.member in gen.func_return_types` branch,
                        # which stays empty for the submodule's functions
                        # unless something actually compiles/registers
                        # them. Route through the existing `_link_inline_
                        # modules` fallback (same mechanism the generic-
                        # struct/fn-not-resolved branches below already use
                        # for a module this scan couldn't otherwise link
                        # against) — it inline-compiles the submodule into
                        # this same translation unit, which naturally
                        # populates func_return_types for all its top-
                        # level defs via the normal imported_stmts
                        # machinery, so no separate reflection/extern-decl
                        # bookkeeping is needed here.
                        if gen._from_import_name_is_submodule(stmt.module, name):
                            gen._link_inline_modules.add(
                                gimple_ctypes._join_import_member(stmt.module, name))
                            continue
                        # A module that only RE-EXPORTS `name` (a package
                        # `__init__.py` doing `from .sub import tri`) is the
                        # same dead end for a different reason: there is no
                        # `def` in its source for the classification below to
                        # find, and no submodule file of that name, so
                        # nothing at all was registered — while the call
                        # site's `extern` (emitted from the call-site
                        # registration in module_shared.py's
                        # `_register_sym`, which DOES follow the hop) names
                        # the DEFINING module's symbol. The program then
                        # failed to link with
                        # `Undefined symbols: "_sub_tri_9f63a2"`, where
                        # before the call-site half was fixed it had bound
                        # the extern preamble's `weak` "unavailable in
                        # compiled mode" stub and printed a wrong 0.
                        #
                        # Inline the DEFINING module, which is the same
                        # mechanism the submodule branch just above uses and
                        # needs no reflection bookkeeping: the inline-compile
                        # loop emits the real definition into this
                        # translation unit. The ref is the spelling that
                        # statement used, which is exactly what that loop
                        # keys its own compilation by.
                        _reex_home = gen._find_symbol_home_module(
                            stmt.module, name, 'fn')
                        if _reex_home and _reex_home != stmt.module:
                            gen._link_inline_modules.add(_reex_home)
                            continue
                        # Not a concrete export — classify `name` against the
                        # module's own SOURCE TEXT and record how to make it
                        # available: on-demand elaboration for a generic /
                        # overloaded `def`, whole-module inlining for
                        # anything else. See `_classify_unresolved_export`.
                        _found = False
                        if source:
                            try:
                                msrc = open(source).read()
                            except Exception as e:
                                gimple_ctypes._debug_note(f'cannot read module source {source!r}', e)
                                msrc = ''
                            _found = _classify_unresolved_export(
                                gen, sym, name, stmt.module, source, msrc)
                            # Package fallback: when the primary source is
                            # __init__.mojo and the name wasn't found there,
                            # search sibling .mojo files in the same package
                            # directory (common Mojo package pattern:
                            # __init__.mojo re-exports from sibling files
                            # like os.mojo, dict.mojo, etc.).
                            if not _found and source.endswith('__init__.mojo'):
                                _pkg_dir = os.path.dirname(source)
                                if os.path.isdir(_pkg_dir):
                                    for _sf in sorted(os.listdir(_pkg_dir)):
                                        if (not _sf.endswith('.mojo')
                                                or _sf == '__init__.mojo'):
                                            continue
                                        _sibling = os.path.join(_pkg_dir, _sf)
                                        try:
                                            _smsrc = open(_sibling).read()
                                        except Exception:
                                            continue
                                        if _classify_unresolved_export(
                                                gen, sym, name, stmt.module,
                                                _sibling, _smsrc):
                                            _found = True
                                            break
                        # Link mode: no dylib for a local module. Inline the
                        # module so its definitions (including global accessors)
                        # land in this TU. This is the route that `_link_inline_modules`
                        # already uses for functions and structs — it compiles the
                        # sibling module into this translation unit so its globals
                        # and their accessors are available on the link line.
                        if not _found and not from_reflection and source and source.endswith('.mojo'):
                            gen._link_inline_modules.add(stmt.module)
                        continue
                    if sym in seen:
                        continue
                    # A concrete struct TYPE import (kind 3, MOJO_SYM_TYPE):
                    # materialize its layout from the reflection table and
                    # register its methods (kind 1) as externs. This is the
                    # real-stdlib distribution path — the type + method bodies
                    # live in the compiled dylib; the client sees only the
                    # layout + extern method symbols (not inlined source).
                    if from_reflection and info.get('kind') == 3:
                        seen.add(sym)
                        gen._register_reflected_struct(
                            sym, info, exports, _parse_c_sig)
                        continue
                    # BUG-2026-029: a module-level global imported from
                    # ANOTHER module (kind 2 / SYM_GLOBAL — reflect.py's
                    # collect_exports). Before this, `g_world` fell all the
                    # way through this scan (no `info` at all — reflect.py
                    # never exported globals) to the generic identifier
                    # resolver's "ct param or undeclared" placeholder,
                    # silently reading as 0 — even with an explicit `from
                    # OtherModule import g_world`. A cross-module global has
                    # no locally-visible struct field to read directly (this
                    # module only sees the OWNING module's globals struct as
                    # an `__attribute__((incomplete))` forward decl) — route
                    # every read through the owning module's real accessor
                    # function instead, reusing the SAME
                    # `_imported_global_accessors` mechanism
                    # `_emit_imported_global_accessors` already populates
                    # for the (narrower, .py-selfhost-only) module_loader
                    # path — `_lower_IdentExpr` already checks it before
                    # falling back to a direct field read, so no read-path
                    # change is needed here, only registration. Deliberately
                    # QUALIFIED by the accessor's own module-prefixed C
                    # symbol (never a bare name) — see this function's
                    # module docstring on the bare-name collision hazard a
                    # sibling fix in this exact area hit and had to revert.
                    if from_reflection and info.get('kind') == 2:
                        seen.add(sym)
                        # The accessor symbol is the last token before '('
                        # in the advertised signature — same extraction
                        # reflect.py's own `export_csym` uses for every
                        # non-SYM_FUNCTION kind (methods, and now globals).
                        gsym = info['signature'].split('(', 1)[0].strip().split()[-1].lstrip('*')
                        # Register (and extern-declare) the accessor as
                        # returning `void *`, NOT the struct type reflect.py
                        # advertised (e.g. `World *`) — this importing
                        # translation unit has no `struct World { ... }`
                        # declaration at all (a SYM_GLOBAL export carries no
                        # field-layout information, unlike a SYM_TYPE import,
                        # which DOES bring one via `_register_reflected_
                        # struct`), so an extern decl naming the real struct
                        # type is a hard "unknown type name 'World'" compile
                        # error. `void *` is sufficient for every currently
                        # supported use of a cross-module global (BUG-2026-
                        # 029's own repro: `Int64(addr(g_world))`/
                        # `Int64(g_world)`, both of which only need the
                        # pointer's BITS — see `_lower_scalar_ctor`'s and the
                        # `addr` builtin's `at.endswith(' *')` checks, which
                        # accept any pointer type). Genuine cross-module
                        # FIELD access on an imported global (`g_world.x`)
                        # remains unsupported either way — that needs the
                        # struct's real layout imported too, a larger,
                        # separate feature.
                        gen._imported_global_accessors[sym] = ('void *', gsym)
                        guard = gimple_ctypes._stub_guard_name(gsym)
                        decls.append(
                            f'#ifndef {guard}\n#define {guard}\n'
                            f'extern void * {gsym} (void);\n#endif')
                        continue
                    sig = info.get('signature')
                    if not sig:
                        continue
                    seen.add(sym)
                    if from_reflection:
                        ret, ptypes = _parse_c_sig(sig)
                    else:
                        ret = info.get('c_return_type', 'int64_t')
                        ptypes = _param_ctypes(info.get('c_parameters'))
                    ret = gimple_ctypes.c_client_callable_ctype(ret)
                    ptypes = [gimple_ctypes.c_client_callable_ctype(p) for p in ptypes]
                    gen.func_return_types[sym] = ret
                    gen.func_param_types[sym] = ptypes
                    # Record this function's home module (SB-1 fix,
                    # _func_qualifier) so this call site's _func_csym
                    # computes the SAME module-qualified symbol the
                    # defining module's own compile actually emits —
                    # mirrors _register_reflected_struct's
                    # _imported_struct_home bookkeeping for structs.
                    # `source` is the resolved file path from _exports
                    # above (populated whether or not a dylib exists).
                    if source:
                        import module_loader as _mlmod
                        # The DEFINING module when this statement only
                        # reaches the name through a re-exporting package
                        # `__init__` (`''` for a direct import / an
                        # unresolvable name, where `source` is already the
                        # right answer). `_note_own_func_home` is the SAME
                        # registry `_emit_stdlib_import_externs` writes
                        # later in the same compile, so the two must agree:
                        # registering the named module here and the definer
                        # there would mark the name _AMBIGUOUS_FUNC_HOME for
                        # every reference instead of resolving it.
                        _qual = (gen._reexported_defining_qualifier(
                                     stmt.module, name, 'fn')
                                 or _mlmod.module_name_for_path(source))
                        if _qual:
                            # _own_imported_func_home (per-instance): see
                            # its own comment — this module's own import
                            # must win over any other module's claim on
                            # the same bare name.
                            # record_scope=False: scan() also recurses into
                            # function BODIES (its own scan handler below),
                            # and those nested imports must NOT land in the
                            # module scope — the correct lexical scope for
                            # them is the function's own, populated when
                            # the body is generated by _gen_stmt_FromImport
                            # Stmt / the body pre-scan. Top-level imports
                            # are also recorded into the module scope by
                            # _emit_stdlib_import_externs, which always
                            # runs, so nothing is lost here.
                            gen._note_own_func_home(sym, _qual, record_scope=False)
                    # Don't emit extern if: (a) locally defined in this module
                    # (would conflict), or (b) it's a C stdlib symbol GCC already
                    # declares (conflicting types when Mojo stub has different sig).
                    _locally_defined = sym in gen._global_inline_defs
                    _is_c_builtin = sym in gen._LIBC_DECLARED
                    if not _is_c_builtin:
                        # This imported Mojo function is overload-mangled by the
                        # defining module; the importer must mangle calls + its
                        # extern identically. Same param types (from the exported
                        # signature) ⇒ same suffix as the definition.
                        gen._mangled_funcs.add(sym)
                    if not _locally_defined and not _is_c_builtin:
                        _csym = gen._func_csym(sym)
                        decls.append(
                            f"extern {ret} {_csym} ({', '.join(ptypes) if ptypes else 'void'});")
            elif isinstance(stmt, gimple_ctypes.FunctionDef):
                # A function body runs at call time, outside any enclosing try.
                scan(stmt.body, False)
            elif isinstance(stmt, gimple_ctypes.IfStmt):
                # Fold-aware, matching the lowering: an arm whose condition is
                # provably false is not an import site (see
                # `_import_scan_cond_state`). `-1` (unfoldable) scans every
                # arm, so nothing that could run loses its diagnostic. Which
                # arms are live is `comptime.live_branch_bodies`, the SAME rule
                # the do_imports closure collector uses, so the two pipelines
                # cannot disagree about a dead arm again; only the folder is
                # per-site (this one has `gen`, the collector has a table).
                _states = [_import_scan_cond_state(gen, stmt.condition)]
                _bodies = [stmt.then_body]
                for _elif_pair in stmt.elifs:
                    _states.append(_import_scan_cond_state(gen, _elif_pair[0]))
                    _bodies.append(_elif_pair[1])
                for _arm in comptime_eval.live_branch_bodies(
                        _bodies, _states, stmt.else_body):
                    scan(_arm, guarded)
            elif isinstance(stmt, (gimple_ctypes.WhileStmt, gimple_ctypes.ForStmt)):
                scan(stmt.body, guarded)
            elif isinstance(stmt, gimple_ctypes.TryStmt):
                # Same arm rule as `module_shared._collect_import_modules_rec`:
                # only the body is guarded by the `try`'s own handlers; the
                # handler, else and finally arms carry the outer guard.
                scan(stmt.body, guarded or comptime_eval.try_guards_import(stmt.handlers))
                for _h in (stmt.handlers or []):
                    scan(_h.body or [], guarded)
                scan(stmt.else_body or [], guarded)
                scan(stmt.finally_body or [], guarded)

    scan(stmts, False)
    return decls


def _register_reflected_struct(gen, name, type_info, exports, parse_c_sig):
    """Materialize a concrete struct imported from a dylib's reflection table.

    `type_info` is the MOJO_SYM_TYPE entry (signature = a layout descriptor
    `struct Name { ctype field; ... }`); `exports` is the full reflection
    dict, from which we pick the struct's MOJO_SYM_METHOD entries
    (`Name.method`). We register the layout (so the typedef is emitted),
    declare each method extern, and record their return/param C types so call
    sites lower to the dylib's symbols. This is the import path a real,
    already-compiled stdlib type takes: only layout + externs cross the
    boundary — the bodies are linked from the dylib (see ABI.md, ELABORATION.md
    which complements this with the from-source generic-struct path)."""
    # Parse the layout descriptor into {field: ctype}, preserving order.
    sig = type_info.get('signature', '')
    fields: dict[str, str] = {}
    inner = sig.split('{', 1)[1].rsplit('}', 1)[0] if '{' in sig else ''
    for decl in inner.split(';'):
        decl = decl.strip()
        if not decl:
            continue
        parts = decl.rsplit(' ', 1)
        if len(parts) == 2:
            ctype, fname = parts[0].strip(), parts[1].strip()
            fields[fname] = ctype
    if not gen.struct_field_types.get(name):
        gen.struct_field_types[name] = fields
    # Register each method (kind 1) belonging to this struct.
    for ename in exports:   # not `.items()` — 2-tuple unpack boxes the key
        einfo = exports[ename]
        if einfo.get('kind') != 1 or not ename.startswith(name + '.'):
            continue
        msig = einfo.get('signature', '')
        if not msig:
            continue
        mret, mptypes = parse_c_sig(msig)
        # A reflected C++-typed callable parameter must be spelled as the
        # runtime's boxed word in a C-side extern/prototype (client TU).
        mret = gimple_ctypes.c_client_callable_ctype(mret)
        mptypes = [gimple_ctypes.c_client_callable_ctype(p) for p in mptypes]
        # Rebuild the extern signature from sanitized types so the
        # declaration matches the stored param types (a `std::function<...>`
        # in `msig` is not valid C).
        msig = gimple_ctypes.c_client_sanitize_signature_text(msig)
        # The C symbol is the function name inside the signature — this is
        # whatever the defining module's own compile actually emitted
        # (see GimpleGen._struct_method_csym_static / reflect.py's
        # collect_exports), i.e. already module-qualified if that module
        # had a real module_name. Record the qualifier (if any) into
        # _imported_struct_home so a CALL SITE on this struct
        # (_struct_method_qualifier / _struct_method_csym) derives the
        # exact same qualified symbol reflect.py already declared here —
        # otherwise the call site would independently recompute an
        # UNQUALIFIED name (Counter has no local source file to run
        # module_name_for_path on) and reference a symbol the dylib never
        # defines under that name.
        method_name = ename.split('.', 1)[1]
        _bare_prefix = f"{name}_{gimple_ctypes._safe_name(method_name)}"
        msym = msig.split('(', 1)[0].strip().split()[-1].lstrip('*')
        if msym.startswith(_bare_prefix):
            qualifier = ''
        else:
            qualifier, sep, _rest = msym.partition(f"_{_bare_prefix}")
            if not sep:
                qualifier = ''  # unrecognized shape; assume unqualified
        if qualifier:
            gen._imported_struct_home.setdefault(name, qualifier)
        gen.func_return_types[msym] = mret
        gen.func_param_types[msym] = mptypes
        bare_init = f"{name}___init__"
        if msym == bare_init or (qualifier and msym == f"{qualifier}_{bare_init}"):
            gen._struct_has_init.add(name)
            # The C signature gives no param names; record positional
            # placeholders so a kwarg ctor binds by source order (below).
            gen._struct_init_params.setdefault(name, [])
        decl = f'extern {msig};'
        if decl not in gen._elaborated_externs:
            gen._elaborated_externs.append(decl)


def _new_temp(gen, ctype: str) -> str:
    # `_as_str(ctype)` — a CHOKEPOINT guard, deliberately here rather than at
    # the hundreds of call sites. A C type is a plain `str`, and this backend
    # erases an uninferable `str` to int64_t; a caller that hands one over
    # would have its ADDRESS written as the declaration's type:
    #     47303466400 * _t34;          /* should be `Parser * _t34;` */
    # which is invalid C and different on every run (ASLR).
    ctype = gimple_ctypes._elem_name(ctype)
    gen.temp_counter += 1
    name = f"_t{gen.temp_counter}"
    gen.decls.append(f"  {gimple_ctypes._c_var_decl(ctype, name)};")
    _var_put(gen, name, ctype)
    return name


def _new_val(gen, ctype: str, rhs: str) -> str:
    """Alloc a GIMPLE temp, emit `t = rhs`, return t."""
    # Determinism-trace chokepoint: every emitted value flows through here,
    # so a per-call iota+xorshift64 step sees the first divergent value with
    # no other instrumentation. Entropy is CONTENT only (the ctype's and the
    # rhs text's stable hashes) — never an address — so two runs that agree
    # produce identical streams and diff lands on the first real divergence.
    # Dead branch when MOJO_TRACE is unset (the default).
    if _dtrace.enabled():
        _dtrace.note_text(_dtrace.str_hash(_as_str(ctype)) ^ _dtrace.str_hash(rhs),
                          'val ' + _as_str(ctype) + ' | ' + rhs)
    t = gen._new_temp(ctype)
    # GIMPLE strict mode: a bare integer literal (e.g. `0`) is typed
    # plain 'int' by the C frontend; assigning it to a temp declared
    # with any OTHER scalar type without an explicit cast is a
    # 'non-trivial conversion in integer_cst' error. 'int64_t' was the
    # only case handled here historically; '_Bool' has the identical
    # gap — confirmed via a real repro (`_new_val('_Bool', '0')`, used
    # by `_isinstance_one_type`'s `isinstance(x, type)`-always-False
    # stub and the `isinstance(x, (A, B, ...))` OR-accumulator seed)
    # producing "_Bool / int / _tN = 0;" on Lib/typing.py's
    # `_BaseGenericAlias.__mro_entries__`/`_GenericAlias._make_
    # substitution` (~22 occurrences in a `fire.py build
    # Lib/subprocess.py` run) — GCC's C frontend does NOT apply the
    # usual implicit int->_Bool conversion under `-fgimple`'s stricter
    # verifier, same as it doesn't for int->int64_t. Both need the
    # explicit cast.
    if (gimple_ctypes.TypeLattice.is_word(ctype) or gimple_ctypes.TypeLattice.is_bool(ctype)) and rhs.lstrip('-').isdigit():
        if rhs.startswith('-'):
            # A cast applied directly to a NEGATIVE literal
            # (`(int64_t)-1`, or even parenthesized: `(int64_t)(-1)`)
            # is rejected by a `__GIMPLE`-tagged function's STRICT
            # raw-GIMPLE parser ("expected expression before '-'/'('
            # token") — unlike an ordinary (non-`__GIMPLE`) C function,
            # which GCC itself lowers to GIMPLE and so tolerates normal
            # C expression syntax, a `__GIMPLE` function's body must
            # already BE valid GIMPLE: one operation per statement, no
            # literal directly following a cast when that literal is
            # negative. Real Mojo source `-1` (parsed as UnaryOp('-',
            # IntLiteral(1)), see _lower_UnaryOp) already produces
            # exactly this safe two-step shape — cast the POSITIVE
            # magnitude into its own temp first (valid: a cast of a
            # non-negative literal is fine), then negate that TEMP
            # (NEGATE_EXPR on an SSA name, not a literal, is always
            # valid GIMPLE) — mirror it here so a negative literal
            # reaching `_new_val` some other way (e.g. a folded
            # comptime int constant) gets the same safe lowering.
            # Found via a negative top-level `comptime` constant (e.g.
            # `comptime _InvalidTypeIndex: Int = -1`) read inside a
            # `__GIMPLE`-tagged struct method — see test_gimple.py's
            # "toplevel_comptime_const_visible_everywhere".
            mag = gen._new_temp(ctype)
            gen._cast_into(mag, ctype, f"{rhs[1:]}")
            build.assign(gen, t, f'-{mag}')
        else:
            gen._cast_into(t, ctype, rhs)
    else:
        gen._copy(t, rhs)
    return t


def _select_val(gen, ctype: str, cond_ctype: str, cond_val: str, then_val, else_val) -> str:
    """Branch-based `cond ? then : else`, producing a fresh temp of `ctype`.

    A `?:` expression is not a legal GIMPLE r-value when either arm is a
    call, and a parenthesized conditional is not a legal operand at all —
    gcc `-fgimple` rejects `t = (c ? call (x) : lit)` with "expected
    expression before '(' token" and `t = c ? call (x) : lit` with
    "invalid operands in ternary operation" (both measured with
    gcc-mp-15). So a select whose arms are not already plain variable
    operands must be emitted as the same three-block shape
    `_lower_TernaryExpr` uses: `if (cond) goto bb_then; else goto
    bb_else;`, one arm per block, result merged after.

    `then_val`/`else_val` are either GIMPLE values of `ctype` (strings) or
    zero-argument callables called INSIDE their branch to produce one. The
    callable form is what keeps a side effect (a user `__str__`/`__repr__`
    call, say) lazy: `gen._call_expr` emits immediately, so a value passed
    in ahead of time would already have run unconditionally — the branch
    would guard nothing. A value that is already computed is selected
    either way; a call is only emitted in its own block.
    """
    ctype = _as_str(ctype)
    result = gen._new_temp(ctype)
    cond = gen._ensure_bool_cond(cond_ctype, cond_val)
    bb_then = gen._new_bb()
    bb_else = gen._new_bb()
    bb_merge = gen._new_bb()
    gen._cond_goto(f"{cond}", bb_then, bb_else)
    gen._emit_label(bb_then)
    tv = then_val() if callable(then_val) else then_val
    gen._safe_coerce_emit(ctype, ctype, tv, result)
    gen._goto(bb_merge)
    gen._emit_label(bb_else)
    ev = else_val() if callable(else_val) else else_val
    gen._safe_coerce_emit(ctype, ctype, ev, result)
    gen._goto(bb_merge)
    gen._emit_label(bb_merge)
    return result


def _inc_val(gen, base: str) -> str:
    """`base + 1` as its own int64_t temp — the ONE way to spell a
    one-step advance in generated GIMPLE.

    A C-style cast is not a legal gimple OPERAND, so the obvious
    `f'{base} + (int64_t)1'` is a hard gimplification error
    ("expected expression before '(' token") that takes out the whole
    translation unit. `1LL` is the tree's existing width-correct int64_t
    literal idiom (see `_gen_for_range`'s own `step_v`), needs no cast,
    and IS a legal operand, so the whole expression is valid GIMPLE.

    Every counter/pos/cursor advance in the codegen goes through here
    rather than each spelling the cast itself: the five sites this
    replaced (the list-iterator cursor advance in `next(it)` and in
    `for x in it:`, the regex finditer/findall scan advance, and the
    enumerate-counter advance) were all still carrying the cast, and
    Tools/cases_generator/analyzer.py failed to compile on it — the
    module-level refusal is `cannot compile module` for the whole file
    because a GIMPLE parse error is not recoverable per-function."""
    return gen._binop('int64_t', base, '+', '1LL')


def _call_expr(gen, ret_type: str, fname: str, arg_pairs: list, arg_nodes: list = None) -> str:
    """Emit a call and return the result temp.

    `arg_nodes` is forwarded to `_emit_call` (see its docstring for what it
    is and why it is optional)."""
    t = gen._new_temp(ret_type)
    gen._emit_call(ret_type, t, fname, arg_pairs, arg_nodes)
    return t


def _bool_not(gen, ctype: str, val: str) -> str:
    """`_Bool` negation of `val` as its own temp, in valid GIMPLE.

    GIMPLE has no `!` operator: a `__GIMPLE`-tagged body's statement must
    already BE GIMPLE, and the raw parser rejects `_b = !x` outright
    ("'!' not valid in GIMPLE before '!' token"). The negation is a
    COMPARISON against zero, and a raw-GIMPLE comparison additionally
    requires both operands at the SAME C type ("mismatching comparison
    operand types"), so the zero is materialized at the value's own type and
    a pointer is widened through `int64_t` first — the same two-step every
    other pointer/scalar comparison in the tree already uses.

    This is the ONE place that knows that spelling, for the same reason
    `_inc_val` is the one place that knows the `+ 1LL` idiom: two callers
    had each hand-written it and each was a `!` (emit_calls.py's
    `isinstance(x, list)`-and-not-a-tuple test and emit_exprs.py's
    `x.__class__ is not T`), so the shape could not drift from what raw
    GIMPLE accepts.
    """
    if gimple_ctypes.TypeLattice.ends_in_star(ctype) or gimple_ctypes.TypeLattice.is_voidp(ctype):
        iv = gen._cast('int64_t', val)
        zt = 'int64_t'
    elif gimple_ctypes.TypeLattice.is_bool(ctype):
        iv = gen._cast('int', val)
        zt = 'int'
    elif gimple_ctypes.TypeLattice.is_int_word(ctype):
        iv = val
        zt = ctype
    else:
        iv = gen._cast('int64_t', val)
        zt = 'int64_t'
    # `0LL` for the 64-bit zero (a C-style cast is not a legal gimple
    # OPERAND — see _inc_val), `(int)0` for the int one, which does need the
    # cast because it is not a literal this emitter writes bare.
    zero = (gen._new_val('int64_t', '0LL') if gimple_ctypes.TypeLattice.is_word(zt)
            else gen._new_val('int', '(int)0'))
    t = gen._new_temp('_Bool')
    gen._binop_into(t, f"{iv}", '==', f"{zero}")
    return t


def _bool_and(gen, left: str, right: str) -> str:
    """`_Bool` conjunction of two `_Bool` temps as its own temp.

    `&&` is not a GIMPLE operator either ("'&&' not valid in GIMPLE"), and
    neither is a parenthesized sub-expression on the right of `=`, which is
    what the shape `_b = (_l != 0) && (_r != 0)` reduces to once the parser
    gives up on the `&&` ("expected expression before '(' token"). Each half
    must therefore already be a `_Bool` TEMP (built with `_bool_not` or a
    plain `_new_val('_Bool', 'x != 0')`), and the two combine with `&`.

    Bitwise `&` on two `_Bool`s is `&&` here: raw GIMPLE requires both
    operands of a bitwise op to be the same integer type, and these are.
    The short-circuit `&&` would give is only worth having when an operand
    has a side effect, which is why every caller of this passes two temps
    that were already computed.
    """
    t = gen._new_temp('_Bool')
    gen._binop_into(t, left, '&', right)
    return t


def _rt_args(gen, fname: str, args: list) -> list:
    """The argument list of a call to runtime function `fname`, one spelling
    per argument.

    `args` are VALUES (temp or variable names, or literal text), not
    `(ctype, value)` pairs: a call site states what it passes and never what
    type it believes it has.  The types come from the declarations
    (`gen.var_types`) and from the runtime headers (`rt_sigs.RT_SIGS`), and
    `_repr_fix_args` emits a conversion statement for any scalar argument
    whose declared representation is not the parameter's -- the same last
    step `_emit_call` takes, so a runtime call is converted the same way
    whichever of the two spells it."""
    fixed: list = ginf._repr_fix_args(gen, fname, args)
    parts: list = []
    for a in fixed:
        _a: str = _as_str(a)
        # A string-pool global (`_slit_N`) is a VAR_DECL, not a GIMPLE call
        # operand ("invalid argument to gimple call"): it reaches the call
        # through an SSA temp, like every other string argument.
        if _a.startswith('_slit_') and _a[6:].isdigit():
            _a = gen._new_val('char *', _a)
        parts.append(_a)
    return parts


def _note_opt_element(gen, dst: str, fname: str, args: list) -> None:
    """A word read out of a container of boxed `Optional`s is the cell itself,
    not a payload to box again."""
    if not (fname.startswith('mojo_list_get') or fname.startswith('mojo_list_pop')
            or fname.startswith('mojo_dict_get')) or len(args) == 0:
        return
    container = _as_str(args[0])
    held = (gen._dict_val_of(container) if fname.startswith('mojo_dict_')
            else gen._elem_of(container))
    if gimple_ctypes.is_opt_box(held):
        gen._actual_types[dst] = _as_str(held)


def _rt_call(gen, ret_type: str, fname: str, args: list) -> str:
    """`t = fname (args);` for a runtime function; returns the new temp.

    THE way to call a runtime function for its value.  Do not spell the call
    as text inside `gen._new_val(...)` (GIR stage 2)."""
    fixed: list = _rt_args(gen, fname, args)
    rhs: str = fname + '(' + ', '.join(fixed) + ')'
    if _dtrace.enabled():
        _dtrace.note_text(_dtrace.str_hash(_as_str(ret_type)) ^ _dtrace.str_hash(rhs),
                          'call ' + _as_str(ret_type) + ' | ' + rhs)
    t: str = gen._new_temp(ret_type)
    ginf.note_call_result(gen, t, fname)
    build.call_into(gen, t, fname, fixed)
    _note_opt_element(gen, t, fname, args)
    return t


def _rt_into(gen, dst: str, fname: str, args: list) -> None:
    """`dst = fname (args);` for a runtime function, into an existing temp."""
    ginf.note_call_result(gen, _as_str(dst).strip(), fname)
    build.call_into(gen, _as_str(dst), fname, _rt_args(gen, fname, args))
    _note_opt_element(gen, _as_str(dst), fname, args)


def _rt_void(gen, fname: str, args: list) -> None:
    """`fname (args);` for a runtime function called for its effect."""
    build.call_void(gen, fname, _rt_args(gen, fname, args))


def _ptr_cast_widen(gen, ctype: str, val: str) -> str:
    """`val`, widened through `int64_t` when it is about to be cast between a
    POINTER and an integer that is NOT the 64-bit word.

    `(uint8_t)(<pointer>)` and `(MojoList *)(<uint8_t>)` are reinterpretations
    that change size: gcc reports `-Wpointer-to-int-cast` /
    `-Wint-to-pointer-cast`, and `tools/gimple_lint.py` codes them as
    `cast-narrow-int-to-ptr`. Going through the 64-bit word states what the
    codegen means and keeps the same bits (measured on
    `std/simd.mojo:2803/2811`, `_t44 = (uint8_t)_t43` and
    `_t63 = (MojoList *)_t61`).

    Only a NARROWER integer is widened; `int64_t` <-> pointer is same-size and
    is left alone, as is any pointer->pointer cast."""
    src = _elem_name(gen.var_types.get(_as_str(val)))
    if not isinstance(src, str) or not src:
        return val
    _s_ptr = gimple_ctypes.TypeLattice.ends_in_star(src)
    _d_ptr = gimple_ctypes.TypeLattice.ends_in_star(_as_str(ctype))
    _widen = False
    if _d_ptr and not _s_ptr:
        if (_as_str(src) in gimple_ctypes._SCALAR_INT_TYPES
                and not gimple_ctypes.TypeLattice.is_int_word(src)
                and not gimple_ctypes.TypeLattice.is_bool(src)):
            _widen = True
    elif _s_ptr and not _d_ptr:
        if (_as_str(ctype) in gimple_ctypes._SCALAR_INT_TYPES
                and not gimple_ctypes.TypeLattice.is_int_word(_as_str(ctype))
                and not gimple_ctypes.TypeLattice.is_bool(_as_str(ctype))):
            _widen = True
    if not _widen:
        return val
    _w = gen._new_temp('int64_t')
    build.cast_into(gen, _w, 'int64_t', _as_str(val))
    return _w


def _is_int_literal_for_word(ctype: str, val: str) -> bool:
    """True when `val` is an integer literal headed for a word (`int64_t`) or
    `_Bool` destination of type `ctype`.

    A bare literal is typed `int` by the C front end, and `__GIMPLE` rejects
    both `t = 0;` ("non-trivial conversion in 'integer_cst'") and a cast
    applied to a negative literal (`(int64_t)-2`: "expected expression before
    '-' token"). `_new_val` is the one place that knows the safe spelling (the
    positive magnitude cast into its own temp, then negated), so such a
    literal is routed through it."""
    if len(val) == 0 or not val.lstrip('-').isdigit():
        return False
    return gimple_ctypes.TypeLattice.is_word(ctype) or gimple_ctypes.TypeLattice.is_bool(ctype)


def _is_number_word(gen, val: str) -> bool:
    """Is `val` a tagged word that may be a float's box, whose C conversion to `double` would
    convert the box's address?"""
    if gen._word_is_tagged(val):
        return True
    return gen._number_words and gen._word_may_be_box(val) and gen._word_is_dyn(val)


def _cast(gen, ctype: str, val: str) -> str:
    """`t = (ctype) val;` in a new temp of type `ctype`; returns the temp.

    THE way to convert a value's C representation.  The temp's type and the
    written cast are one argument, so they cannot disagree (GCC ignores the
    written type and converts to the LEFT side's type; a cast written as text
    could say one type and declare another).  Do not spell a cast as text
    inside `gen._new_val(...)` (GIR stage 2)."""
    ctype = gimple_ctypes._elem_name(ctype)
    _vty = gimple_ctypes._elem_name(gen.var_types.get(_as_str(val)))
    if gimple_ctypes.is_opt_box(ctype) or gimple_ctypes.is_opt_box(_vty):
        _ot = gen._new_temp(ctype)
        _cast_opt_box(gen, ctype, _as_str(val), _ot)
        return _ot
    val = _subclass_word_for_container(gen, ctype, val)
    val = _ptr_cast_widen(gen, ctype, val)
    _vs: str = _as_str(val)
    if gimple_ctypes.TypeLattice.is_double(ctype) and _is_number_word(gen, _vs):
        return gen._call_expr('double', 'mojo_box_double', [('int64_t', _vs)])
    if _vs.startswith('-') and _is_int_literal_for_word(ctype, _vs):
        return gen._new_val(ctype, _vs)
    return gen._new_val(ctype, '(' + ctype + ')' + _vs)


def _subclass_word_for_container(gen, ctype: str, val: str) -> str:
    """`val`, unwrapped through the runtime's subclass-word entry point when a
    WORD is about to be cast to `MojoList *` or `MojoDict *`.

    A `list`- or `dict`-typed slot can hold a subclass instance: `g.rows['x'] =
    Kinded([...])` with `rows: dict[str, list]` (or `Kd()` with `rows:
    dict[str, dict]`) stores the instance's struct pointer, and the outer dict
    read hands it back as an int64 word. Cast straight to the container type
    the accessors read the instance's type tag as the container header (a
    SIGSEGV in `mojo_list_get_boxed`; `len` returned an address for a dict).
    `mojo_listsub_word` / `mojo_dictsub_word` answer the instance's backing
    container for such a word and the word unchanged for everything else, so a
    real container word is untouched.

    Both casts into a container go through here (`_cast`, `_cast_into`), the
    same as the pointer-width widening above."""
    if gimple_ctypes.TypeLattice.is_list(ctype):
        unwrap = 'mojo_listsub_word'
    elif gimple_ctypes.TypeLattice.is_dict(ctype):
        unwrap = 'mojo_dictsub_word'
    else:
        return val
    src = gimple_ctypes._elem_name(gen.var_types.get(_as_str(val)))
    if not isinstance(src, str) or not gimple_ctypes.TypeLattice.is_word(src):
        return val
    _sw = gen._new_temp('int64_t')
    gen._rt_into(_sw, unwrap, [_as_str(val)])
    return _sw


def _cast_into(gen, dst: str, ctype: str, val: str) -> None:
    """`dst = (ctype) val;` into an existing temp, which must be declared
    `ctype`."""
    _ct = gimple_ctypes._elem_name(ctype)
    if _cast_opt_box(gen, _ct, _as_str(val), _as_str(dst)):
        return
    if gimple_ctypes.TypeLattice.is_uword(_ct) and _as_str(val) in gen._words.u64_literals:
        build.assign(gen, _as_str(dst), gen._new_val(
            'uint64_t', gen._words.u64_literals[_as_str(val)]))
        return
    val = _subclass_word_for_container(gen, _ct, val)
    val = _ptr_cast_widen(gen, _ct, val)
    if gimple_ctypes.TypeLattice.is_double(_ct) and _is_number_word(gen, _as_str(val)):
        gen._rt_into(_as_str(dst), 'mojo_box_double', [_as_str(val)])
        return
    if _as_str(val).startswith('-') and _is_int_literal_for_word(_ct, _as_str(val)):
        build.assign(gen, _as_str(dst), gen._new_val(_ct, _as_str(val)))
        return
    build.cast_into(gen, _as_str(dst), _ct, _as_str(val))


_C_COMPARE_OPS: dict[str, bool] = {'==': True, '!=': True, '<': True, '>': True,
                             '<=': True, '>=': True}


def _widen_operand(gen, want: str, v: str) -> str:
    """`v`, converted by its own cast statement when it is a variable whose
    declared scalar type differs from `want` in class or width (`int` in an
    `int64_t` sum, an integer in a `double` product, a `_Bool` in integer
    arithmetic).  Pointers, literals and expressions are returned unchanged."""
    dt = _elem_name(gen.var_types.get(v))
    if dt is None:
        return v
    dts: str = _as_str(dt)
    if dts == want:
        return v
    if rt_call.arg_needs_repr_cast(want, dts):
        return gen._cast(want, v)
    if rt_call.bool_into_int_needs_cast(want, dts):
        return gen._cast(want, v)
    return v


def _literal_as(ctype: str, text: str) -> str:
    """`text`, with the suffix of a 64-bit constant if it is a bare integer
    literal, for a comparison with a variable of `ctype`: a literal without one
    is an `int`, and GIMPLE wants the two sides to have one type."""
    if not text.lstrip('-').isdigit():
        return text
    if gimple_ctypes.TypeLattice.is_word(ctype):
        return text + 'LL'
    if gimple_ctypes.TypeLattice.is_uword(ctype):
        return text + 'ULL'
    return text


def _binop_operands(gen, ctype: str, a: str, op: str, b: str) -> list:
    """The two operand spellings of `a op b`, converted as GIMPLE requires.

    Arithmetic: both operands must have the result's type, so a narrower or
    differently-classed variable is widened to `ctype`.  Comparison: the two
    operands must have each other's type, so the narrower is widened to the
    wider (and an integer to a `double`), and a bare literal gets the suffix of
    a 64-bit variable's type (`_literal_as`); `ctype` (`_Bool`) is not consulted.

    Returned as a list rather than joined text so the builder can make the
    operation a statement shape; `_binop_text` is the joined form for the
    statements that are still text."""
    a = _as_str(a)
    b = _as_str(b)
    if op in _C_COMPARE_OPS:
        at = _elem_name(gen.var_types.get(a))
        bt = _elem_name(gen.var_types.get(b))
        if at is not None and bt is not None:
            ats: str = _as_str(at)
            bts: str = _as_str(bt)
            _side: int = rt_call.compare_widen_side(ats, bts)
            if _side == 1:
                a = gen._cast(bts, a)
            elif _side == 2:
                b = gen._cast(ats, b)
        elif at is not None:
            b = _literal_as(_as_str(at), b)
        elif bt is not None:
            a = _literal_as(_as_str(bt), a)
    elif ctype != '':
        a = _widen_operand(gen, ctype, a)
        b = _widen_operand(gen, ctype, b)
    parts: list = []
    parts.append(a)
    parts.append(b)
    return parts


def _binop_text(gen, ctype: str, a: str, op: str, b: str) -> str:
    """`a op b` as text; see `_binop_operands`."""
    parts: list = _binop_operands(gen, ctype, a, op, b)
    # `_as_str`: a list slot is a boxed word on the self-hosted path, and `+` on it
    # concatenated nothing (every binary operation came out as `_t1 = ;`).
    return _as_str(parts[0]) + ' ' + op + ' ' + _as_str(parts[1])


def _binop(gen, ctype: str, a: str, op: str, b: str) -> str:
    """`t = a op b;` in a new temp of type `ctype` -- THE way to emit
    arithmetic, a bit operation or a comparison.  `op` is the C operator
    ('+', '<<', '==', ...).  An operand is a temp, a local or literal text;
    a variable operand of the wrong scalar type is converted first."""
    return gen._new_val(ctype, _binop_text(gen, ctype, a, op, b))


def _cmp(gen, a: str, op: str, b: str) -> str:
    """`t = a op b;` in a new `_Bool` temp: a comparison."""
    return gen._new_val('_Bool', _binop_text(gen, '_Bool', a, op, b))


def _binop_into(gen, dst: str, a: str, op: str, b: str) -> None:
    """`dst = a op b;` into an existing variable; see `_binop`."""
    dst = _as_str(dst)
    dt = _elem_name(gen.var_types.get(dst))
    dts: str = '' if dt is None else _as_str(dt)
    parts: list = _binop_operands(gen, dts, a, op, b)
    build.binop_into(gen, dst, _as_str(parts[0]), op, _as_str(parts[1]))


def _loop_head(gen, idx: str, n: str, bb_cond: str, bb_body: str,
               bb_post: str, bb_after: str, stmt: bool) -> None:
    """The head of a counted loop `while idx < n:` -- THE spelling of it.

        bb_cond = gen._new_bb(); bb_body = gen._new_bb()
        bb_post = gen._new_bb(); bb_after = gen._new_bb()
        gen._loop_head(idx, n, bb_cond, bb_body, bb_post, bb_after, True)
        ... bind the element, lower the body ...
        gen._loop_tail(idx, bb_cond, bb_post, bb_after, True)

    `idx` is an `int64_t` variable the caller has set to its start value.
    Emits the jump to the test, the test, the branch, and the body's label.
    `stmt` is True for a `for` STATEMENT, whose body may `break` (to
    `bb_after`) or `continue` (to `bb_post`): the loop is then pushed on
    `gen.loop_stack`, the depth is counted, and the body label carries the
    iteration-count hint.  It is False for a comprehension or an internal
    loop.  Pass the same `stmt` to `_loop_tail`.

    `bb_post` is `''` for an internal loop that needs no `continue` target:
    the increment then sits at the end of the body block and no extra block
    is made.  Pass `''` to `_loop_tail` as well; `stmt` must be False."""
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    cond_t = gen._cmp(idx, '<', n)
    gen._cond_goto(cond_t, bb_body, bb_after)
    if stmt:
        gen._loop_depth += 1
        gen._emit_label(bb_body, f'count(guessed_local({10 ** gen._loop_depth}))')
        gen.loop_stack.append((bb_post, bb_after))
    else:
        gen._emit_label(bb_body)


def _loop_tail(gen, idx: str, bb_cond: str, bb_post: str, bb_after: str,
               stmt: bool) -> None:
    """The tail of a counted loop opened by `_loop_head`: `idx += 1`, back
    to the test, and the label after the loop."""
    if stmt:
        gen.loop_stack.pop()
        gen._loop_depth -= 1
    if bb_post != '':
        gen._goto(bb_post)
        gen._emit_label(bb_post)
    one = gen._new_val('int64_t', "(int64_t)1")
    nxt = gen._binop('int64_t', idx, '+', one)
    gen._copy(idx, nxt)
    gen._goto(bb_cond)
    gen._emit_label(bb_after)


def _copy(gen, dst: str, src: str) -> None:
    """`dst = src;` -- THE way to assign one value to another.

    `dst` is a temp, a local, or an lvalue (`p->f`, `_root_globals.x`); `src`
    is a temp, a local, or literal text.

    When both are declared variables whose types differ in representation
    (`int` vs `int64_t`, a pointer vs the `int64_t` it travels as), the
    conversion is written out: `dst = (T) src;`.  A caller does not have to
    know the two types to get a statement GCC's verifier accepts."""
    dst = _as_str(dst)
    src = _as_str(src)
    dt = _elem_name(gen.var_types.get(dst))
    st = _elem_name(gen.var_types.get(src))
    if dt is not None and _cast_opt_box(gen, _as_str(dt), src, dst):
        return
    if dt is not None and st is None and _is_int_literal_for_word(_as_str(dt), src):
        src = gen._new_val(_as_str(dt), src)
        st = _elem_name(gen.var_types.get(src))
    if dt is not None and st is not None:
        dts: str = _as_str(dt)
        sts: str = _as_str(st)
        if rt_call.copy_needs_cast(dts, sts):
            build.copy(gen, dst, src, dts)
            return
        if dts == sts:
            ginf.carry_value_info(gen, dst, src)
    build.copy(gen, dst, src)


def _goto(gen, label: str) -> None:
    """`goto label;` -- THE way to emit an unconditional jump."""
    label = _as_str(label)
    ginf._emit_cf(gen, 'goto', '  goto ' + label + ';', label, len(gen._emit_frames) - 1)


def _cond_goto(gen, cond: str, then_label: str, else_label: str) -> None:
    """`if (cond) goto then_label; else goto else_label;` -- THE way to emit a
    conditional jump.  `cond` is a `_Bool` temp (or a bare comparison)."""
    build.cond_br(gen, _as_str(cond), _as_str(then_label), _as_str(else_label))


def _ret(gen, val: str) -> None:
    """`return val;` -- THE way to return a value from the function."""
    val = _as_str(val)
    ginf._emit_cf(gen, 'ret', '  return ' + val + ';', val, len(gen._emit_frames) - 1)


def _ret_void(gen) -> None:
    """`return;` -- THE way to return from a void function."""
    ginf._emit_cf(gen, 'retv', gimple_codegen._RETURN, '', len(gen._emit_frames) - 1)


def _void_call(gen, fname: str, arg_pairs: list) -> tuple:
    """Emit a void call and answer its value: Python's `None`.

    A C-void callee is, in Python, a function/method that returns `None`
    (implicitly or by mutating its receiver), so the value handed back is
    the marked refs-none word (`emit_methods._mutator_none_value`: an
    `int64_t` 0 marked refs-none, so a same-type store carries the mark,
    `_lbt_boxed_none_compare` keeps the word compare, and print/str spell
    it `None` through `mojo_word_str_or_none`). The old bare `int` 0 was
    unmarked, so every void call used as a value -- a dict/set mutator,
    a logging shim method, a user void method, an `is_void(ret_type)`
    call -- printed `0` and folded `x is None` to False where CPython
    answers `None`/True. Callers that discard the result (every
    statement-position use) are unaffected: the marked temp is simply
    unused."""
    gen._emit_call('void', '', fname, arg_pairs)
    return gmp._mutator_none_value(gen)


def _emit_label(gen, label: str, freq_hint: str = ''):
    build.label(gen, label, freq_hint)
    gen._last_was_terminal = False


def _strided_data_ptr(gen, pt: str, pv: str) -> str:
    """An `int64_t *` to the scalar data for a strided op's pointer operand —
    `self->address` for an UnsafePointer struct, else the raw pointer itself.
    (int→ptr goes through void* in two single casts; GIMPLE rejects a double
    cast in one statement.)"""
    sn = gimple_exprtypes._struct_name_of(pt)
    if sn and 'address' in (gen.struct_field_types.get(sn) or {}):
        addr = gen._new_val('int64_t', f"{pv}->address")
        vp = gen._cast('void *', addr)
        return gen._cast('int64_t *', vp)
    if gimple_ctypes.TypeLattice.is_word_ptr(pt):
        return gen._ensure_local(pt, pv)
    if gimple_ctypes.TypeLattice.ends_in_star(pt):
        return gen._cast('int64_t *', gen._ensure_local(pt, pv))
    loc = gen._ensure_local('int64_t', pv)
    vp = gen._cast('void *', loc)
    return gen._cast('int64_t *', vp)


def _cast_opt_box(gen, ctype: str, val: str, lhs: str) -> bool:
    """`lhs = (ctype) val;` when either side is a boxed `Optional`: emit the
    conversion and answer True. False when neither is."""
    src = _declared_ctype(gen, _as_str(val)) or 'int64_t'
    if not (gimple_ctypes.is_opt_box(ctype) or gimple_ctypes.is_opt_box(src)):
        return False
    if src == ctype:
        build.assign(gen, lhs, val)
        return True
    _safe_coerce_emit(gen, src, ctype, val, lhs)
    return True


def _declared_ctype(gen, val: str) -> str:
    """The C type `val` is declared with: a variable's, or a field's for a
    `p->f` component ref; '' for literal text and anything else."""
    cut = val.find('->')
    if cut < 0:
        ct = gimple_ctypes._elem_name(gen.var_types.get(val))
        return _as_str(ct) if isinstance(ct, str) else ''
    base = _declared_ctype(gen, val[:cut])
    if not gimple_ctypes.TypeLattice.ends_in_star(base):
        return ''
    ct = gen.struct_field_types.get(base.rstrip()[:-1].rstrip(), {}).get(val[cut + 2:])
    return _as_str(ct) if isinstance(ct, str) else ''


def _store_opt_box(gen, src: str, dst: str, val: str, lhs: str) -> None:
    """`lhs = val` where `lhs` is a boxed `Optional` and `val` is not typed as
    one: a payload value is boxed, None stays NULL, and a word that already is
    the cell (read back from an erased slot) is cast."""
    cell = gen._new_temp('void *')
    actual = gen._actual_types.get(val)
    declared = _declared_ctype(gen, _as_str(val))
    if declared:
        src = declared
    payload = gimple_ctypes.opt_box_payload(dst)
    if val.endswith('*)0'):
        # `(T *)0` is how a None already lowered for a pointer slot is spelled.
        build.assign(gen, cell, '(void *)0')
    elif gimple_ctypes.TypeLattice.ends_in_star(src) or gimple_ctypes.is_opt_box(actual):
        build.assign(gen, cell, f'(void *){val}')
    elif gimple_ctypes.TypeLattice.is_float(payload):
        if gimple_ctypes.TypeLattice.is_int_word(src):
            # None, or an integer literal or boxed number for a float slot.
            gen._rt_into(cell, 'mojo_opt_some_float_word', [val])
        else:
            num = gen._new_temp('double')
            build.assign(gen, num, f'(double){val}')
            gen._rt_into(cell, 'mojo_opt_some_double', [num])
    elif gimple_ctypes.TypeLattice.is_int_word(src):
        gen._rt_into(cell, 'mojo_opt_some_word', [val])
    else:
        word = gen._new_temp('int64_t')
        build.assign(gen, word, f'(int64_t){val}')
        gen._rt_into(cell, 'mojo_opt_some', [word])
    # Through a temp: the destination may be a field, which GIMPLE will not
    # take a cast into.
    boxed = gen._new_temp(dst)
    build.cast_into(gen, boxed, dst, cell)
    build.assign(gen, lhs, boxed)


def _safe_coerce_emit(gen, src: str, dst: str, val: str, lhs: str) -> None:
    """Emit `lhs = val` coercing src→dst; routes struct-field LHS and literal RHS
    through register temps as required by GIMPLE."""
    # Same chokepoint guard as _new_temp: these two are C TYPE text, and an
    # erased one is emitted as its own address in the cast written below.
    src = gimple_ctypes._elem_name(src)
    dst = gimple_ctypes._elem_name(dst)
    # An erased/unknown type on either side is emitted as an EMPTY cast
    # `()val` (not even valid C). Common arrival: an unpack element whose
    # type could not be resolved. Fall back to int64_t, the lattice's own
    # default, rather than emit the broken cast (repro:
    # std/test/builtin/test_int.mojo's `var a, b = divmod(7, 3)`).
    if not src:
        src = 'int64_t'
    if not dst:
        dst = 'int64_t'

    # Into or out of a boxed `Optional` slot (`types.opt_box_ctype_of`).
    if src != dst and gimple_ctypes.is_opt_box(dst):
        _store_opt_box(gen, src, dst, val, lhs)
        return
    if src != dst and gimple_ctypes.is_opt_box(src):
        _cell = gen._new_temp('void *')
        build.assign(gen, _cell, f'(void *){val}')
        if gimple_ctypes.TypeLattice.is_voidp(dst):
            build.assign(gen, lhs, _cell)
            return
        _word = gen._new_temp('int64_t')
        build.assign(gen, _word, f'(int64_t){_cell}')
        # The word IS the cell, so casting it back must not box it again.
        gen._actual_types[_word] = src
        if gimple_ctypes.TypeLattice.is_word(dst):
            build.assign(gen, lhs, _word)
            gen._actual_types[lhs] = src
            return
        _narrow = gen._new_temp(dst)
        build.cast_into(gen, _narrow, dst, _word)
        build.assign(gen, lhs, _narrow)
        return

    # A store OUT of a float8 dtype this compiler has no conversion rule for
    # (`mojo.middle.float8_dtype`) is Modular's "not implemented" diagnostic,
    # not a silent cast. The dtype's C type is the module's private token, so
    # this one chokepoint sees every conversion site that reaches C: var
    # initialisers, plain assignments, struct fields, return slots and call
    # arguments (the last through `_coerce_to_type`, which delegates to
    # `_safe_coerce_emit`). A store INTO the dtype is allowed — the value is
    # converted FROM its own natural type, which Modular does implement — and
    # a copy of a value of the same dtype is `src == dst`, also allowed.
    _f8_src = _float8_dtype.float8_spelling_of_ctype(src)
    if _f8_src is not None and src != dst:
        if not _float8_dtype.has_float_conversion(
                _f8_src, _float8_dtype.spelling_of_ctype(dst)):
            raise RuntimeError(_float8_dtype.conversion_diagnostic(
                _f8_src, _float8_dtype.spelling_of_ctype(dst)))
    # A store INTO a float8 dtype rounds the value to that format (ties to
    # even, overflow per the format), as Modular's conversion does. The value
    # is then held as the exact double of the rounded result.
    _f8_dst = _float8_dtype.float8_spelling_of_ctype(dst)
    if _f8_dst is not None and src != dst:
        _eb, _mb, _bias, _kind = _float8_dtype.float8_format(_f8_dst)
        _kc = {'ieee': 0, 'fn': 1, 'fnuz': 2, 'ue8m0': 3}[_kind]
        _rt = gen._new_temp('double')
        gen._rt_into(_rt, 'mojo_f8_round', [f'(double){val}', str(_eb), str(_mb), str(_bias), str(_kc)])
        val = _rt
        src = 'double'

    # A BOXED word stored into a pointer-typed slot. `mojo_list_get_boxed` hands
    # back a box (a heap cell, kind 'l'/'p'/...) for every slot kind but a plain
    # int, and the tuple-unpack reader tags the word as such (`_boxed_vals`).
    # Cast straight to `MojoList *` it is the BOX, not the list the slot holds:
    # `out, nested, maps = hoist(out)` then read `out`'s length out of the box
    # header and crashed the self-hosted compiler (and, in a plain program,
    # dropped elements silently). `mojo_box_word` returns the slot's own word
    # for every box that has one and the input unchanged for a non-box.
    if (gimple_ctypes.TypeLattice.is_word(src) and gimple_ctypes.TypeLattice.ends_in_star(dst) and not dst.startswith('void')
            and gen._word_may_be_box(val)):
        _uw = gen._new_temp('int64_t')
        gen._rt_into(_uw, 'mojo_box_word', [f"{val}"])
        val = _uw

    # A dot-accessed struct member (e.g. a non-pointer module-globals
    # instance's own field, `_typing_globals.some_field`) needs the exact
    # same "coerce into a register temp first" treatment as an arrow-
    # accessed one: `-fgimple` rejects a cast expression's result being
    # stored directly through EITHER a COMPONENT_REF shape (`.` or `->`
    # are both COMPONENT_REF at the GIMPLE level, just through a value
    # vs. pointer base) — only checking for `->` here left every plain
    # dot-accessed struct-field LHS requiring a cast (e.g. a module
    # global whose declared C type is a struct pointer, assigned an
    # int64_t-boxed source value) emitting an invalid single combined
    # cast+store statement ("non-register as LHS of unary operation").
    # A bare C identifier (local var/temp name) never itself contains a
    # `.`, so this is unambiguous. Found via typing.py's `_lazy_
    # annotationlib` global (`global _lazy_annotationlib; ...;
    # _lazy_annotationlib = annotationlib` inside `_LazyAnnotationLib.
    # __getattr__`) once its write target was fixed to correctly resolve
    # to `_typing_globals._lazy_annotationlib` (see the module-context
    # fix in _gen_struct_method/_gen_lifted_closure) — this dot-access
    # gap was previously unreachable for that write because it hard-
    # failed even earlier (an entirely undeclared struct member) before
    # ever reaching -fgimple verification.
    # A WORD that may hold a BOX stored into a `_Bool` slot (`return A and B` in a
    # `-> Bool` function, where A is a bool and B an untyped call: the merge is a
    # word whose short-circuit arm is `mojo_box_from_bool(A)`). `(_Bool)word` tests
    # the box POINTER, so a boxed False read as True; ask the box for its truth.
    if (gimple_ctypes.TypeLattice.is_word(src) and gimple_ctypes.TypeLattice.is_bool(dst)
            and (gen._word_may_be_box(val) or gen._word_is_tagged(val)
                 or gen._word_is_dyn(val))):
        _tw = gen._call_expr('int', 'mojo_truthy_word', [('int64_t', gen._cast('int64_t', val))])
        _zero = gen._new_temp('int')
        gen._cast_into(_zero, 'int', '0')
        _tb = gen._new_temp('_Bool')
        gen._binop_into(_tb, _tw, '!=', _zero)
        val = _tb
        src = '_Bool'
    # The same word stored into a `double` slot (`self.v = self.f(x)` where `v` is a
    # float and `f` any function): `(double)word` converts the address of a float's box.
    # A word that is no box is converted as before.
    if (gimple_ctypes.TypeLattice.is_word(src) and gimple_ctypes.TypeLattice.is_double(dst)
            and (gen._word_may_be_box(val) or gen._word_is_tagged(val)
                 or gen._word_is_dyn(val))):
        val = gen._call_expr('double', 'mojo_box_double', [('int64_t', gen._cast('int64_t', val))])
        src = 'double'

    is_field = '->' in lhs or '.' in lhs
    # A dereferenced pointer lvalue (`*name`, e.g. a `{mut}`-capture-
    # spec's heap-boxed local -- see _seed_mut_captured_local_types)
    # needs the exact same "coerce into a register temp first, then a
    # plain (no embedded cast) store" treatment as a struct-field LHS:
    # `-fgimple` rejects a cast expression's result being stored
    # directly through an INDIRECT_REF just as it rejects one through
    # a COMPONENT_REF (confirmed via a hand-reduced repro: `*count =
    # (int64_t)0;` is invalid GIMPLE, `t = (int64_t)0; *count = t;`
    # is not).
    is_deref = lhs.startswith('*')
    # A bare identifier LHS naming a local `_seed_addressed_locals` has
    # flagged (its address gets taken somewhere in this function via
    # `UnsafePointer(to=x)` — see that pass's docstring): needs the
    # IDENTICAL "coerce into a register temp first, then a plain (no
    # embedded cast) store" treatment as a struct-field/deref LHS, for
    # the same underlying `-fgimple` reason — a cast expression's result
    # can't be stored directly into an ADDRESSABLE variable either, not
    # just through a COMPONENT_REF/INDIRECT_REF (confirmed via std/gpu/
    # host/device_context.mojo's `var result: Int32 = 0` — an initial
    # cast-assignment INTO an addressed local, happening before its own
    # `UnsafePointer(to=result)` a few lines later — see bugs/CODEGEN_
    # unsafepointer_to_kwarg_dropped.md).
    is_addressed = lhs in getattr(gen, '_addressed_locals', ())
    val_is_literal = val.startswith('"') or val.startswith("'") or (
        val.lstrip('-').replace('.','',1).isdigit())  # All numeric strings including single digits
    needs_temp = is_field or is_deref or is_addressed

    if needs_temp:
        t = gen._new_temp(dst)
        _sce_simple_emit(gen, t, val, src, dst)
        gen._copy(lhs, t)
    else:
        _sce_simple_emit(gen, lhs, val, src, dst)


def _sce_simple_emit(gen, dest: str, v: str, s: str, d: str) -> None:
    """Hoisted out of `_safe_coerce_emit` (was a nested closure showing the
    lifted-closure-env call-site arity flip) — `gen` threaded."""
    if (s != d and s in gimple_ctypes._CONTAINER_KIND_TYPES
            and d in gimple_ctypes._CONTAINER_KIND_TYPES
            and _as_str(v) in gen._guessed_container_reads):
        # The source container kind is a name-based guess (`_lower_MemberExpr`'s tie-break for
        # an attribute typed differently by different classes); the destination is the kind the
        # source text declared. The runtime value is whatever the object holds, so take the
        # declared one.
        gen._cast_into(dest, d, v)
        return
    if (s != d and s in gimple_ctypes._CONTAINER_KIND_TYPES
            and d in gimple_ctypes._CONTAINER_KIND_TYPES):
        # DESIGN.html R2: these are distinct, non-layout-compatible runtime
        # structs (MojoDict/MojoList/MojoSet/MojoBytes each have their own
        # slot layout) — a cast between them is not a conversion, it is
        # reinterpreting one struct's memory as another's. This is the
        # chokepoint every coercion already passes through; refusing here
        # turns a wrong container-kind inference (previously a 26ms SIGBUS
        # 34GB past a slot array, see ast_rewriter.py's `bindings`) into an
        # immediate build-time error naming both types and the value.
        filename = getattr(gen, '_current_filename', '') or '<unknown>'
        line = getattr(gen, '_current_line', None)
        if not line:
            # `_current_line` is rarely set; the statement the failing store
            # belongs to is named by the last `#line N "file"` directive
            # already emitted above it.
            _bl = ginf.body_text(gen)
            _k = len(_bl) - 1
            while _k >= 0 and _k > len(_bl) - 400:
                _ln = _bl[_k]
                if _ln.startswith('#line '):
                    _parts = _ln.split()
                    if len(_parts) >= 2 and _parts[1].isdigit():
                        line = int(_parts[1])
                    break
                _k -= 1
        loc = f'{filename}:{line}' if line else filename
        _fn = getattr(gen, 'current_func_name', None)
        if _fn:
            loc = f'{loc} in function `{_fn}`'
        # The last few statements emitted for the failing store: the temps in
        # the message (`_t111`) only mean something next to the C that made them.
        _ctx = []
        _bl2 = ginf.body_text(gen)
        _k2 = len(_bl2) - 1
        while _k2 >= 0 and len(_ctx) < 6 and _k2 > len(_bl2) - 200:
            _l2 = _bl2[_k2].strip()
            if _l2 and not _l2.startswith('#'):
                _ctx.append(_l2)
            _k2 -= 1
        _ctx.reverse()
        raise TypeError(
            f'cannot coerce {s} to {d} (incompatible container kinds) '
            f'at {loc}: value={v!r} dest={dest!r}; last emitted: '
            + ' | '.join(_ctx))
    # part 4 (measured 2026-10-22): a RUNTIME (list-backed) tuple stored into
    # a synthesized by-value `MojoTuple_*` struct. A direct `(MojoTuple_...)
    # <ptr/word>` cast is invalid C ("conversion to non-scalar type requested"
    # / "non-register as LHS of unary operation"). Real: parsing_floats's
    # `w_and_q = _get_w_and_q(...)` (local LHS) and _progress's
    # `self._term_dims = _get_terminal_size()` (field LHS, routed here through
    # `_safe_coerce_emit`'s needs_temp struct temp). Materialize each element
    # from the list slots instead — the same per-element list reads the
    # subscript/unpack paths use — one same-type temp per element (a call
    # result lands in a same-type temp; a cross-type store is cast explicitly;
    # a cast never stores through a component ref).
    if (d.startswith('MojoTuple_') and d in gen.struct_field_types
            and s != d
            and (gimple_ctypes.TypeLattice.ends_in_star(s) or s in gimple_ctypes._SCALAR_INT_TYPES)):
        _tf = gen.struct_field_types[d]
        if gimple_ctypes.TypeLattice.is_list(s):
            _lp = v
        else:
            _lv = gen._ensure_local(s, v)
            _lp = gen._cast('MojoList *', _lv)
        for _fn in sorted(_tf, key=lambda _f: int(_f[1:])):
            _i = int(_fn[1:])
            _fc = _tf[_fn]
            _idx = gen._cast('int64_t', f"{_i}")
            if (gimple_ctypes.TypeLattice.is_double(_fc) or gimple_ctypes.TypeLattice.is_c_float(_fc)):
                _rv = gen._rt_call('double', 'mojo_list_get_double', [f"{_lp}", _idx])
                if gimple_ctypes.TypeLattice.is_c_float(_fc):
                    _rv = gen._cast('float', _rv)
            elif gimple_ctypes.TypeLattice.is_cstr(_fc):
                _rv = gen._rt_call('char *', 'mojo_list_get_str', [f"{_lp}", _idx])
            elif gimple_ctypes.TypeLattice.ends_in_star(_fc):
                _rv = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{_lp}", _idx])
                _rv = gen._cast(_fc, _rv)
            else:
                _rv = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{_lp}", _idx])
                if not gimple_ctypes.TypeLattice.is_word(_fc):
                    _rv = gen._cast(_fc, _rv)
            build.assign(gen, f'{dest}.{_fn}', _rv)
        return
    if True:
        literal = v.lstrip('-').isdigit()
        if literal and s in gimple_ctypes._SCALAR_INT_TYPES and d in gimple_ctypes._SCALAR_INT_TYPES:
            if gimple_ctypes.TypeLattice.is_u8(d):
                gen._rt_into(dest, 'mojo_uint8_from_int64', [f"{v}LL"])
            elif gimple_ctypes.TypeLattice.is_u16(d):
                gen._rt_into(dest, 'mojo_uint16_from_int64', [f"{v}LL"])
            elif gimple_ctypes.TypeLattice.is_u32(d):
                gen._rt_into(dest, 'mojo_uint32_from_int64', [f"{v}LL"])
            elif gimple_ctypes.TypeLattice.is_uword(d):
                build.assign(gen, dest, f'{v}ULL')
            elif gimple_ctypes.TypeLattice.is_i8(d):
                gen._rt_into(dest, 'mojo_int8_from_int64', [f"{v}LL"])
            elif gimple_ctypes.TypeLattice.is_i16(d):
                gen._rt_into(dest, 'mojo_int16_from_int64', [f"{v}LL"])
            elif gimple_ctypes.TypeLattice.is_i32(d):
                gen._rt_into(dest, 'mojo_int32_from_int64', [f"{v}LL"])
            elif gimple_ctypes.TypeLattice.is_word(d):
                build.assign(gen, dest, f'{v}LL')
            elif gimple_ctypes.TypeLattice.is_bool(d):
                gen._cast_into(dest, '_Bool', f"{v}")
            else:
                gen._copy(dest, f"{v}")
            return
        # GIMPLE: integer constant assigned to int64_t/_Bool needs explicit cast
        if s == d:
            if gimple_ctypes.TypeLattice.is_word(d) and v.lstrip('-').isdigit():
                gen._cast_into(dest, 'int64_t', f"{v}")
            elif gimple_ctypes.TypeLattice.is_bool(d) and v.lstrip('-').isdigit():
                gen._cast_into(dest, '_Bool', f"{v}")
            else:
                # Same C type, but the value's *declared* type may still be
                # wider than this same-typed slot (an int64_t ABI param
                # assigned into a uint8_t local) — GIMPLE rejects the
                # implicit conversion, so cast explicitly.
                declared = gen._declared_int_ctype(v)
                if declared is not None and declared != s and s in gimple_ctypes._SCALAR_INT_TYPES:
                    gen._cast_into(dest, s, f"{v}")
                else:
                    gen._copy(dest, f"{v}")
        elif gimple_ctypes.TypeLattice.ends_in_star(s) and gimple_ctypes.TypeLattice.is_int_word(d):
            # Load global into local before casting (GIMPLE restriction)
            v = gen._ensure_local(s, v)
            # GIMPLE: non-void pointer → int64_t requires void * intermediate
            if not gimple_ctypes.TypeLattice.is_voidp(s):
                vp = gen._cast('void *', f"{v}")
                v = vp
            ip = gen._cast('int64_t', f"{v}")
            if gimple_ctypes.TypeLattice.is_word(d):
                gen._copy(dest, f"{ip}")
            else:
                gen._cast_into(dest, 'int', ip)
        elif gimple_ctypes.TypeLattice.is_cstr(d) and gimple_ctypes.TypeLattice.is_char(s):
            # A Python str of length 1 (a bare `char` in this codegen)
            # coerced into a `char *` STRING slot — e.g. the `char`
            # branch of a mixed-type ternary like `s[k-1] if k>0 else ''`
            # (one branch a single char, the other a real string), or a
            # char stored into a char*-typed field/variable. Build a real
            # 1-char heap string via mojo_char_to_str. The `(char *){v}`
            # cast the generic narrow-scalar branch below would apply
            # instead reinterprets the char's BYTE VALUE as a pointer
            # address (e.g. '_' → (char *)0x5f), which then segfaults the
            # instant anything dereferences it (strcmp/mojo_cstr_cmp/...).
            # Found via fire_compiler.py's own
            # `prev = src[k-1] if k>0 else ''` followed by `prev == '_'`
            # crashing the self-hosted `--dump` — the last 2/152
            # mojo.tok/.ast divergence in `make bootstrap` (a real
            # SIGSEGV, not just a mistokenization, once the surrounding
            # prefix-scan loop actually advanced far enough to reach a
            # non-empty `prev`).
            v = gen._ensure_local(s, v)
            sv = gen._call_expr('char *', 'mojo_char_to_str', [('char', v)])
            gen._copy(dest, sv)
        elif gimple_ctypes.TypeLattice.ends_in_star(d) and (gimple_ctypes.TypeLattice.is_int_word(s) or gimple_ctypes.TypeLattice.is_char(s)):
            # 'char' here too: a narrower-than-pointer scalar (e.g. a
            # single dereferenced byte from an unresolved generic
            # element access) cast directly to a pointer type is the
            # same -Wint-to-pointer-cast size mismatch as 'int' — widen
            # through int64_t first, same as the other narrow sources.
            #
            # A word of UNKNOWN KIND may be a TAGGED box, and the pointer is
            # the box's PAYLOAD, not its address: `struct.unpack('<if',
            # buf[0])` on an untyped list parameter passed the kind-'s' box
            # where the bytes object was expected and the unpacker read the
            # box header as a MojoBytes (SIGSEGV, no output). `mojo_box_word`
            # unwraps 'p'/'s'/'l' and keeps an int/'i'/'d' word (a cast,
            # exactly as before).
            _wbox = (gimple_ctypes.TypeLattice.is_int_word(s)
                     and (gen._word_may_be_box(_as_str(v))
                          or gen._word_is_dyn(_as_str(v))))
            v = gen._ensure_local(s, v)
            if _wbox:
                v = gen._call_expr('int64_t', 'mojo_box_word',
                                   [('int64_t', _as_str(v))])
            ip = gen._cast('int64_t', f"{v}")
            gen._cast_into(dest, d, ip)
        elif gimple_ctypes.TypeLattice.ends_in_star(d) and (gimple_ctypes.TypeLattice.is_double(s) or gimple_ctypes.TypeLattice.is_c_float(s)):
            # A FLOAT returned from a function whose inferred return type is a
            # pointer. `comptime.py`'s `eval_const` is the live case: it
            # genuinely returns bool/int/float/str/tuple, so its return-type
            # join lands on `char *` (the string branches), and the
            # `return node.value` for a FloatLiteral (added by 13b16397d) then
            # emitted a bare `(char *)<double>` — not valid C at all, gcc:
            # "cannot convert to a pointer type", which took down
            # `make mojoc`, `make stage2/mojo` and `test_selfhost.py`'s build.
            # The int→pointer spellings above are accepted by gcc with a
            # warning; a float→pointer is rejected outright, which is why only
            # this source kind needed a branch. Same two-step as everywhere
            # else in this file, and the same truncate-to-int word
            # `_to_int64('double', ...)` hands every other float consumer.
            v = gen._ensure_local(s, v)
            ip = gen._cast('int64_t', f"{v}")
            gen._cast_into(dest, d, ip)
        elif (gimple_ctypes.TypeLattice.is_double(d) or gimple_ctypes.TypeLattice.is_c_float(d)) and gimple_ctypes.TypeLattice.ends_in_star(s):
            # The mirror of the branch above, and the same C rule: a pointer
            # converts only to an INTEGER type. `(double)<ptr>` is rejected
            # outright ("pointer value used where a floating-point was
            # expected"); it needs the same two-step through the int64_t word
            # that every other pointer-to-number conversion here uses (see the
            # `ends_in_star(s) and is_int_word(d)` branch above,
            # including the void * intermediate GIMPLE requires).
            #
            # Found through `Array[Float32, buf_len](fill={})` in
            # test/algorithm/test_vectorize.mojo: the Array fill-unroll
            # coerces the `{}` fill value (a MojoDict *) to the element type,
            # and b0910af72 made that arm actually fire for a comptime width,
            # exposing this cast as gcc errors on every appended element.
            v = gen._ensure_local(s, v)
            if not gimple_ctypes.TypeLattice.is_voidp(s):
                v = gen._cast('void *', f"{v}")
            ip = gen._cast('int64_t', f"{v}")
            gen._cast_into(dest, d, ip)
        else:
            # GIMPLE: a cast operand must be a local, never a global decl
            # (e.g. a _slit_ string literal). Load it first.
            v = gen._ensure_local(s, v)
            gen._cast_into(dest, d, f"{v}")


def _param_safe_name(gen, bare: str) -> str:
    """The C identifier a function/method/closure PARAMETER named `bare`
    should actually be declared under, avoiding two distinct C-level name
    collisions real Mojo source can trigger:

    1. An ordinary C keyword/reserved word (`_kw_` prefix, pre-existing).
    2. A STRUCT TYPEDEF NAME (`_parm_` prefix, this case): every compiled
       struct emits `typedef struct X X;`, and C keeps typedef names and
       ordinary identifiers in ONE namespace — a parameter named `A` when
       a struct `A` exists SHADOWS that typedef for the rest of the
       function. Every later `A * <local>;`-shaped declaration inside the
       function body (e.g. a local of type `A *`) is then misparsed as an
       expression (`A * <local>` = multiply undeclared `<local>` by the
       parameter `A`) instead of a declaration, cascading into
       "undeclared" errors at every subsequent use of that local. Real:
       CPython's own Tools/scripts/var_access_benchmark.py defines `def
       read_classvar_from_instance(trials=trials, A=A):` — deliberately
       shadowing global class `A` with a same-named parameter (to
       benchmark local vs. global attribute access uniformly across
       sibling functions). Renaming just the C-level parameter identifier
       (not the struct/typedef, and not any bare-name struct/class LOOKUP
       elsewhere in this codegen) is sufficient here: `_cname`/`_c_names`
       already retarget every read/write of the Mojo-level name `bare`
       inside this function's body to the renamed C identifier, so the
       struct typedef `A` stays visible and usable throughout — nothing
       about actual struct/class name RESOLUTION changes, only which raw
       C token a value read from the parameter itself is stored under."""
    if bare in gimple_ctypes._C_KEYWORDS or bare in gimple_ctypes._C_PARAM_EXTRA_KEYWORDS:
        return f'_kw_{bare}'
    if bare in gen.struct_field_types:
        return f'_parm_{bare}'
    return bare


def _cname(gen, name: str) -> str:
    """Translate a Python variable name to its C name (handles C keyword renaming)."""
    return gen._c_names.get(name, name)






















def _collect_calls(gen, expr, out):
    """Append every CallExpr in an expression tree to out. A method (not a
    nested function) so it never goes through the closure-lift machinery."""
    if expr is None:
        return
    if isinstance(expr, gimple_ctypes.StringLiteral):
        for sub in gen._fstring_sub_exprs(expr):
            gen._collect_calls(sub, out)
    elif isinstance(expr, gimple_ctypes.CallExpr):
        out.append(expr)
        gen._collect_calls(expr.func, out)
        for a in expr.args:
            gen._collect_calls(a, out)
        for _k, kv in (getattr(expr, 'kwargs', None) or []):
            gen._collect_calls(kv, out)
    elif isinstance(expr, gimple_ctypes.BinaryOp):
        gen._collect_calls(expr.left, out); gen._collect_calls(expr.right, out)
    elif isinstance(expr, gimple_ctypes.CompareChain):
        for o in expr.operands:
            gen._collect_calls(o, out)
    elif isinstance(expr, gimple_ctypes.UnaryOp):
        gen._collect_calls(expr.operand, out)
    elif isinstance(expr, gimple_ctypes.SubscriptExpr):
        gen._collect_calls(expr.obj, out); gen._collect_calls(expr.index, out)
    elif isinstance(expr, gimple_ctypes.SliceExpr):
        gen._collect_calls(expr.obj, out); gen._collect_calls(expr.start, out); gen._collect_calls(expr.stop, out)
    elif isinstance(expr, gimple_ctypes.MemberExpr):
        gen._collect_calls(expr.obj, out)
    elif isinstance(expr, gimple_ctypes.TernaryExpr):
        gen._collect_calls(expr.condition, out); gen._collect_calls(expr.then_val, out); gen._collect_calls(expr.else_val, out)
    elif isinstance(expr, (gimple_ctypes.ListExpr, gimple_ctypes.SetExpr, gimple_ctypes.TupleExpr)):
        for x in expr.elements:
            gen._collect_calls(x, out)
    elif isinstance(expr, gimple_ctypes.DictExpr):
        for dk, dv in expr.pairs:
            gen._collect_calls(dk, out); gen._collect_calls(dv, out)





def _split_expr_format(src: str) -> str:
    """Split off format spec and conversion from an f-string expression.

    Only ':' and '!' at the top level (not inside brackets/parens/braces)
    separate the expression from the format spec or conversion."""
    depth = 0
    for i, ch in enumerate(src):
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth -= 1
        elif ch in ':!' and depth == 0:
            return src[:i].strip()
    return src.strip()




def _is_int_arithmetic(node) -> bool:
    """A negation or an arithmetic operator: what its integer result is."""
    if isinstance(node, gimple_ctypes.UnaryOp):
        return _as_str(node.op) == '-'
    if isinstance(node, gimple_ctypes.BinaryOp):
        return _as_str(node.op) in ('+', '-', '*', '//', '%')
    return False


def _mojo_repr_value(gen, rat: str, rav: str, enode) -> str | None:
    """The `repr()` builtin of a `.mojo` source on a scalar or a `String`, which differs from Python's:
    `Int(3)`, `Float32(2.5)`, and a single-quoted string whose `'` is always
    escaped. None for anything else (an integer word of unknown kind too)."""
    if gimple_ctypes.TypeLattice.is_cstr(rat):
        return gen._call_expr('char *', 'mojo_repr_mojo_str', [('char *', rav)])
    spelled = ''
    if rat in _MOJO_SCALAR_NAMES:
        spelled = _MOJO_SCALAR_NAMES[rat]
    elif (isinstance(enode, gimple_ctypes.IntLiteral)
          or (gimple_ctypes.TypeLattice.is_int_word(rat) and (_is_int_arithmetic(enode)
                                    or ginf._proven_plain_number(gen, rav)))):
        spelled = 'Int'
    if spelled == '' or (enode is not None
                         and gimple_exprtypes.is_python_bool_expr(gen, enode)):
        return None
    head = gen._new_val('char *', gen._intern_string(spelled + '('))
    body = gen._stringify_value(rat, rav)
    text = gen._call_expr('char *', 'mojo_str_cat', [('char *', head), ('char *', body)])
    tail = gen._new_val('char *', gen._intern_string(')'))
    return gen._call_expr('char *', 'mojo_str_cat', [('char *', text), ('char *', tail)])


_MOJO_SCALAR_NAMES = {
    'int8_t': 'Int8', 'int16_t': 'Int16', 'int32_t': 'Int32',
    'uint8_t': 'UInt8', 'uint16_t': 'UInt16', 'uint32_t': 'UInt32',
    'uint64_t': 'UInt64', 'float': 'Float32', 'double': 'Float64',
}


def _repr_value(gen, rat: str, rav: str, enode=None) -> str:
    """Convert an already-lowered (type, value) pair into a `char *` per
    Python `repr()` semantics. Shared by the `repr()` builtin, `%r` and an
    f-string's `!r` conversion.

    `enode` is the operand's AST node when the caller has it, and is the ONLY
    way a bool is distinguishable from the integer 1/0 it shares a slot with:
    a bool's C type here is a plain `int` (see `is_python_bool_expr`)."""
    # `repr(None)` / `'%r' % None` / `f'{None!r}'` is "None", not the decimal
    # of the integer word the literal lowers to (the `str()` route already
    # answers this; `repr` did not, so `'%r' % None` printed `0`).
    if enode is not None and gen._is_none_literal(enode):
        return gen._new_val('char *', gen._intern_string('None'))
    if gimple_ctypes.is_opt_box(rat):
        return ginf.opt_box_repr(gen, rat, rav)
    if gimple_ctypes.TypeLattice.is_tstr_template(rat):
        return gen._call_expr('char *', 'mojo_template_repr', [('MojoTStrTemplate *', rav)])
    if gimple_ctypes.TypeLattice.is_tstr_interpolation(rat):
        return gen._call_expr('char *', 'mojo_interpolation_repr', [('MojoTStrInterpolation *', rav)])
    # `_Bool` FIRST, before every other arm: Python's repr of a bool is
    # `True`/`False`, and with no arm for it a `_Bool` fell all the way to
    # the int64_t one and printed `1`/`0` — the right value, the wrong type.
    # `print()` was already right (`_gen_print`'s `_Bool` arm) and so was
    # `%s` and `f'{x}'`, which is exactly what let this survive: the obvious
    # smoke test passes, and the spellings that ship (`repr(x)`, `'%r' % (x,)`,
    # `f'{x!r}'`, a dict's repr) are the ones that are wrong.
    # `mojo_repr_bool` takes an `int`, not a `_Bool`, on purpose — this header
    # is included from the C++20 backend's translation units, where `_Bool`
    # does not exist — so the cast is the same one the print path makes.
    if gimple_ctypes.TypeLattice.is_bool(rat) or (enode is not None and gimple_ctypes.TypeLattice.is_int_word(rat)
                          and gimple_exprtypes.is_python_bool_expr(gen, enode)):
        return gen._call_expr('char *', 'mojo_repr_bool',
                              [('int', gen._cast('int', rav))])
    # A WORD whose kind only the runtime knows (a regex group, a match, a
    # DirEntry name), or a TAGGED/mixed-field word: its repr is spelled by the
    # kind the runtime reads off it. Without the box half `repr(self.x)` on a
    # mixed field holding an int box called the str helper on the box's
    # address (SIGSEGV, classes/21_str_and_repr).
    if gimple_ctypes.TypeLattice.is_int_word(rat) and gen._word_is_struct_union(rav):
        # A RAW struct pointer of one of several unrelated struct types (a call
        # to a function whose returns mix `Node *` / `Leaf *`): neither an
        # integer nor a box, so `mojo_repr_word` would print its address. The
        # per-struct field repr dispatches on the object's own type tag.
        _su_vp = gen._cast('void *', rav)
        return gen._call_expr('char *', '_mojo_dispatch_repr', [('void *', _su_vp)])
    if gimple_ctypes.TypeLattice.is_int_word(rat) and (
            gen._word_is_dyn(rav) or gen._word_may_be_box(rav)
            or (isinstance(enode, gimple_ctypes.IdentExpr)
                and _as_str(enode.name) in gen._dyn_word_locals)):
        return gen._call_expr('char *', 'mojo_repr_word', [('int64_t', rav)])
    # A BOXED CONTAINER — a module-global list/dict/set read back as an
    # `int64_t`, or a call result whose static type is the box but whose real
    # value, per `_get_actual_type`, is a container. `_stringify_value` (the
    # `str()` / `%s` / f-string route) already does exactly this re-typing,
    # and its absence here is why `repr(x)` and `'%r' % x` printed the box's
    # decimal address while `str(x)`, `print(x)` and `'%s' % x` were right.
    # The container arms below are the same ones `_stringify_value` uses.
    rat, rav = ginf.retype_boxed_container(gen, rat, rav)
    # A `d[k]` read whose value type was unknown at compile time: the read's
    # word IS the value, so its repr is the word's own kind (`mojo_repr_word`
    # dispatches by kind: a box by its kind byte, a str slot QUOTED, any other
    # word its decimal). This used to RE-READ the slot through (dict, key):
    # the re-read answers the slot's CURRENT value, so a mutation between the
    # read and the repr changed the answer — measured 2026-12-14
    # (reference-compiled vs CPython): `i = d["i"]; d["i"] = 99; repr(i)`
    # printed 99 for the stored 3 (an int-domain read is not dyn-marked, so
    # the kind arm above did not fire and this fallback re-read). The word
    # carries the kind itself, so the re-read is gone (the same principle as
    # `_box_escaping_dict_slot_read`'s fix); the record is still the gate that
    # says this word came from a `d[k]` read.
    _dsr = getattr(gen, '_dict_slot_reads', {})
    _dsr_hit = _dsr.get(rav)
    if _dsr_hit is None and enode is not None and isinstance(enode, gimple_ctypes.IdentExpr):
        _dsr_hit = _dsr.get(_as_str(enode.name))
    if gimple_ctypes.TypeLattice.is_int_word(rat) and _dsr_hit is not None:
        return gen._call_expr('char *', 'mojo_repr_word', [('int64_t', rav)])
    # A call result may be a boxed dict-slot value carrying its runtime kind.
    if gimple_ctypes.TypeLattice.is_int_word(rat) and isinstance(enode, gimple_ctypes.CallExpr):
        return gen._call_expr('char *', 'mojo_repr_word', [('int64_t', rav)])
    if gimple_ctypes.TypeLattice.is_cstr(rat):
        # A NULL str is None here (see mojo_repr_str_or_none in fire_runtime.c).
        return gen._call_expr('char *', 'mojo_repr_str_or_none', [('char *', rav)])
    if gimple_ctypes.TypeLattice.is_list(rat):
        # Unpacked into named locals, not splatted into the call: a `*call()`
        # of a returned tuple becomes ONE positional argument once
        # self-hosted (the whole `(fn, args)` pair printed as the callee).
        _lfn, _largs = gen._list_repr_call(rav)
        return gen._call_expr('char *', _lfn, _largs)
    if gimple_ctypes.TypeLattice.is_set(rat):
        return gen._call_expr('char *', '_mojo_repr_set', [('MojoSet *', rav)])
    if gimple_ctypes.TypeLattice.is_dict(rat):
        return gen._call_expr('char *', '_mojo_repr_dict', [('MojoDict *', rav)])
    if gimple_ctypes.TypeLattice.is_bytes(rat):
        return gen._call_expr('char *', 'mojo_bytes_repr', [('MojoBytes *', rav)])
    if gimple_ctypes.TypeLattice.is_memoryview(rat):
        return gen._call_expr('char *', 'mojo_memoryview_repr', [('MojoMemoryView *', rav)])
    if gimple_ctypes.TypeLattice.ends_in_star(rat) or gimple_ctypes.TypeLattice.is_voidp(rat):
        rav_local = gen._ensure_local(rat, rav)
        # A user-defined `__repr__` WINS over the generated field dump.
        # CPython calls it, and this compiler already emits the real method
        # body plus its extern declaration (`char * Foo___repr__ (Foo *)`) —
        # the generated `_mojo_repr_Foo` field-dump simply shadowed it, so a
        # perfectly correct `__repr__` compiled, was exported, and was never
        # called from anywhere, while `repr(obj)` printed
        # `Foo(a=1, b=2)` (or a raw pointer decimal, for a struct the
        # runtime has no field table for). Reproduces with no imports at
        # all — it was the repr half of the cross-module-import report's
        # rows 2/4 (see the 2026-09-29 section of `bugs/hard/README.md`),
        # which its `repr(p)` spelling reached through an import but which
        # is NOT an import bug.
        #
        # The lookup itself is `user_dunder_repr_call` in
        # mojo/middle/calls_shared.py, SHARED with `_stringify_value` (the
        # `str()` / `%s` / f-string route) so the two spellings cannot
        # disagree about which dunder a struct answers. `repr()` passes
        # `('__repr__',)` only: CPython's own fallback here is `__str__`, and
        # taking it would silently change the repr of every struct in the
        # tree that defines `__str__` without `__repr__` — a wide behaviour
        # change, recorded rather than smuggled in here.
        _rsn = rat[:-2].strip() if gimple_ctypes.TypeLattice.ends_in_star(rat) else ''
        if _rsn:
            # Writable fallback FIRST: a struct with write_to/write_repr_to
            # but no __repr__ renders through a memory-backed writer word.
            _wto = gen._struct_method_csym(_rsn, 'write_to', '')
            _wrepr = gen._struct_method_csym(_rsn, 'write_repr_to', '')
            _wmethod = ''
            _fpt = getattr(gen, 'func_param_types', {}) or {}
            _frt = getattr(gen, 'func_return_types', {}) or {}
            if (_wrepr in _frt
                    and len(_fpt.get(_wrepr, [])) == 2):
                _wmethod = _wrepr
            elif _wto in _frt:
                _wmethod = _wto
            if _wmethod:
                return ginf.repr_from_method_call(gen, _wmethod, rav_local)
            _rcall = ginf.struct_repr_owned_call(gen, _rsn, rat, rav_local,
                                                 ('__repr__',))
            if _rcall is not None:
                return _rcall
        # __repr__ can still render itself through a memory-backed writer
        # word (mojo_repr_from_method). Prefer write_repr_to when its
        # recorded arity is the (self, writer) shape.
        _wto = gen._struct_method_csym(_rsn, 'write_to', '')
        _wrepr = gen._struct_method_csym(_rsn, 'write_repr_to', '')
        _wmethod = ''
        _fpt = getattr(gen, 'func_param_types', {}) or {}
        _frt = getattr(gen, 'func_return_types', {}) or {}
        if (_wrepr in _frt
                and len(_fpt.get(_wrepr, [])) == 2):
            _wmethod = _wrepr
        elif _wto in _frt:
            _wmethod = _wto
        if _wmethod:
            return ginf.repr_from_method_call(gen, _wmethod, rav_local)
        # Dispatch through the per-struct field-by-field reprs generated
        # in gen_module (see reflect_structs) when the runtime type tag
        # is one this program actually allocates — falls back to the
        # address placeholder (mojo_repr_obj) for anything else, same
        # as before. Real bug found via fire.py's own `--dump`'s
        # `repr(ast)` on a parsed AST list: every node printed as a
        # meaningless `<object at 0x...>` instead of its real fields,
        # since only mojo_repr_obj (no field-metadata table) existed.
        vp = gen._cast('void *', rav_local)
        return gen._call_expr('char *', '_mojo_dispatch_repr', [('void *', vp)])
    if (gimple_ctypes.TypeLattice.is_double(rat) or gimple_ctypes.TypeLattice.is_c_float(rat)):
        rav_d = rav if gimple_ctypes.TypeLattice.is_double(rat) else gen._cast('double', rav)
        return gen._call_expr('char *', 'mojo_repr_float', [('double', rav_d)])
    rav64 = rav if gimple_ctypes.TypeLattice.is_word(rat) else gen._cast('int64_t', rav)
    # A word of unknown kind (boxed dict-slot value, tagged word, string
    # pointer held in int64_t, or plain integer): render via the runtime's
    # generic repr discriminator. For a plain integer it is the same decimal.
    if gimple_ctypes.TypeLattice.is_int_word(rat):
        return gen._call_expr('char *', 'mojo_repr_word', [('int64_t', rav64)])
    return gen._call_expr('char *', 'mojo_repr_int', [('int64_t', rav64)])




def _stub_result(gen, ctype: str, value: str, note: str) -> tuple[str, str]:
    """Emit a placeholder result for an operation codegen cannot lower.

    The generated program receives `value` (typically 0 or an empty
    string) instead of a real implementation, annotated with a
    `/* note */` comment.  Every use is reported through _debug_note so
    stubbed-out behavior is diagnosable with MOJO_DEBUG instead of
    silently returning wrong answers.
    """
    gimple_ctypes._debug_note('stubbed operation', note)
    t = gen._new_temp(ctype)
    build.assign(gen, t, value, f"  /* {note} */")
    return ctype, t


def _intern_string(gen, escaped: str) -> str:
    """Return the pool name (_slit_N) for an already-escaped C string.

    Adds the string to the module-level pool on first use.  All string
    literals must go through the pool: inline char[] literals are not
    valid in __GIMPLE assignments or call arguments.
    """
    if escaped not in gen._str_pool:
        gen._str_pool[escaped] = f'_slit_{gimple_codegen.STRING_POOL_BASE + len(gen._str_pool)}'
    return gen._str_pool[escaped]






def _format_percent_spec(gen, full_spec: str, conv: str, et: str, ev: str,
                         enode=None, width_ints: list | None = None,
                         bstr: bool = False) -> str:
    """Render one %-spec's operand to `char *`, applying any width or
    precision in `full_spec` via a real C sprintf (see _sprintf_n) for the
    conversions that can use it; str-formatting `%c` goes to the runtime's
    UTF-8/code-point renderer instead. The one exception is bytes `%c`
    (`bstr` with `conv == 'c'`), which renders straight to a fresh
    `MojoBytes *` through the byte-oriented runtime helpers: its caller in
    `_lower_bytes_percent_format` must not wrap that result in
    `mojo_bytes_from_cstr`, or a NUL byte would truncate it.

    `enode` is the operand's AST node when the caller has it. It carries the
    only thing that distinguishes a bool from an int 0/1 — a bool's lowered C
    type is a plain `int` — so `'%r' % (b,)` has no other way to print True
    (see `is_python_bool_expr` and `_repr_value`).

    `width_ints` are the already-lowered C `int` values a `*`-width and/or a
    `.*`-precision consumed, in that order; empty for every spec without one.
    They go in FRONT of the value, because that is where C reads them too —
    `'%0*X' % (4, 255)` is `sprintf (buf, "%0*llX", 4, 255LL)`. The spec text
    itself needs no rewriting for this: C spells a dynamic width with the same
    `*`, and the 64-bit length modifier the integer conversions add lands
    AFTER the width, which is exactly where C's grammar wants it
    (`%[flags][width][.precision][length]conv`)."""
    if width_ints is None:
        width_ints = []
    if conv == 's':
        sval = gen._stringify_value(et, ev, enode)
        if full_spec == '%s':
            # The piece IS the render: a char* operand's own value (the cat
            # frees it when fresh, through `_lower_percent_format`), or a
            # fresh stringify result for any other operand. The operand was
            # read by the render and kept nothing, so when the render is not
            # the operand itself a fresh one is released behind that read
            # (`"%s" % [1, 2]` leaked the list; the piece is the walker's
            # string, not the list).
            if sval != ev:
                ginf.free_fresh_read_operand(gen, enode, et, ev)
            return sval
        # Width/precision form: `_sprintf_n` copies the render into a buffer
        # it mallocs. The render and the operand it read are both dead once
        # the sprintf returns; the buffer is the piece, registered fresh so
        # the cat that copies it releases it.
        args = list(width_ints)
        args.append(sval)
        buf = gen._sprintf_n(full_spec[:-1] + 's', args)
        if sval != ev:
            ginf.free_fresh_render_temp(gen, sval)
        ginf.free_fresh_read_operand(gen, enode, et, ev)
        ginf.note_fresh_result(gen, buf)
        return buf
    if conv == 'r':
        rval = gen._repr_value(et, ev, enode)
        # The repr reads its operand and keeps nothing of it (the result is
        # a new string), so a fresh operand is released behind that read --
        # the same free the `repr()` builtin's arm and the f-string `!r` arm
        # make. A repr that handed back the operand itself keeps it (it never
        # does today; the guard is those arms').
        if rval != ev:
            ginf.free_fresh_read_operand(gen, enode, et, ev)
        if full_spec == '%r':
            return rval
        # Width form: the sprintf copies the repr into a buffer it mallocs.
        # The repr is dead once it returns; the buffer is the piece.
        args = list(width_ints)
        args.append(rval)
        buf = gen._sprintf_n(full_spec[:-1] + 's', args)
        ginf.free_fresh_render_temp(gen, rval)
        ginf.note_fresh_result(gen, buf)
        return buf
    if conv == 'c':
        # CPython's `%c` accepts an integer CODE POINT in [0, 0x110000) or a
        # ONE-CHARACTER STRING, renders it as UTF-8, and pads by code point
        # (width forms included). The old lowering routed the bare form
        # through `mojo_char_to_str((char)n)` and every width/prefixed form
        # through C `sprintf("%c")` -- both byte-level, so 233 came out as
        # raw E9 and 0x1f600 as the empty string (low byte 00). The runtime
        # helpers own the whole contract (UTF-8 encode, code-point padding,
        # CPython's OverflowError/TypeError messages); the codegen only
        # classifies the operand so a statically-typed str never goes
        # through a word cast and a float/bignum keeps its runtime kind.
        #
        # `bstr` is the BYTES %-formatting path: `b"%c" % 65` is one RAW
        # byte (never a UTF-8 code point), an int operand must be in
        # [0, 256), and a single-byte bytes operand contributes its byte.
        # The old lowering pointer-cast a `MojoBytes *` operand to int64_t
        # and printed the address's low byte (`b"%c" % b"\xe9"` -> `b'0'`),
        # accepted a str operand as if it were the byte, and truncated an
        # out-of-range int silently. The byte-oriented runtime helpers own
        # the whole contract (range/length validation, CPython's
        # OverflowError/TypeError messages, width padding) and return a
        # fresh `MojoBytes *` directly -- never a char *, so a NUL byte
        # survives the `mojo_bytes_from_cstr` wrap the caller applies to
        # every other spec. The codegen only classifies the operand: a
        # statically-typed bytes takes the `_bytes` entry point, a
        # statically-typed str is boxed as a 'p' word so the word helper
        # names it "str", and everything else follows the str arm's word
        # classification (a float/bignum keeps its runtime kind).
        if bstr:
            _spec_t = gen._new_val('char *', gen._intern_string(
                gimple_ctypes._c_escape(full_spec)))
            _dyn1 = (gen._to_int64('int', width_ints[0])
                     if len(width_ints) > 0 else '0LL')
            _dyn2 = (gen._to_int64('int', width_ints[1])
                     if len(width_ints) > 1 else '0LL')
            if gimple_ctypes.TypeLattice.is_bytes(et):
                buf = gen._call_expr(
                    'MojoBytes *', 'mojo_percent_c_bytes',
                    [('char *', _spec_t), ('int64_t', _dyn1),
                     ('int64_t', _dyn2), ('MojoBytes *', ev)])
                ginf.free_fresh_read_operand(gen, enode, et, ev)
            elif gimple_ctypes.TypeLattice.is_cstr(et):
                word = gen._call_expr('int64_t', 'mojo_box_from_str',
                                      [('char *', ev)])
                buf = gen._call_expr(
                    'MojoBytes *', 'mojo_percent_c_bytes_word',
                    [('char *', _spec_t), ('int64_t', _dyn1),
                     ('int64_t', _dyn2), ('int64_t', word)])
                ginf.free_fresh_read_operand(gen, enode, et, ev)
            else:
                if (gimple_ctypes.TypeLattice.is_fp16(et)
                        or gimple_ctypes.TypeLattice.is_double(et)
                        or gimple_ctypes.TypeLattice.is_c_float(et)):
                    fv = (ev if gimple_ctypes.TypeLattice.is_double(et)
                          else gen._cast('double', ev))
                    word = gen._call_expr('int64_t', 'mojo_box_from_double',
                                          [('double', fv)])
                elif enode is not None and gen._is_none_literal(enode):
                    word = gen._call_expr('int64_t', 'mojo_box_none', [])
                elif (gimple_ctypes.TypeLattice.is_int_word(et)
                      and (gen._word_may_be_box(_as_str(ev))
                           or gen._word_is_dyn(_as_str(ev)))):
                    word = _as_str(ev)
                else:
                    word = gen._to_int64(et, ev)
                buf = gen._call_expr(
                    'MojoBytes *', 'mojo_percent_c_bytes_word',
                    [('char *', _spec_t), ('int64_t', _dyn1),
                     ('int64_t', _dyn2), ('int64_t', word)])
            ginf.note_fresh_result(gen, buf)
            return buf
        _spec_t = gen._new_val('char *', gen._intern_string(
            gimple_ctypes._c_escape(full_spec)))
        _dyn1 = (gen._to_int64('int', width_ints[0])
                 if len(width_ints) > 0 else '0LL')
        _dyn2 = (gen._to_int64('int', width_ints[1])
                 if len(width_ints) > 1 else '0LL')
        if gimple_ctypes.TypeLattice.is_cstr(et):
            buf = gen._call_expr(
                'char *', 'mojo_percent_c_str',
                [('char *', _spec_t), ('int64_t', _dyn1),
                 ('int64_t', _dyn2), ('char *', ev)])
            ginf.free_fresh_read_operand(gen, enode, et, ev)
        else:
            if (gimple_ctypes.TypeLattice.is_fp16(et)
                    or gimple_ctypes.TypeLattice.is_double(et)
                    or gimple_ctypes.TypeLattice.is_c_float(et)):
                fv = (ev if gimple_ctypes.TypeLattice.is_double(et)
                      else gen._cast('double', ev))
                word = gen._call_expr('int64_t', 'mojo_box_from_double',
                                      [('double', fv)])
            elif enode is not None and gen._is_none_literal(enode):
                word = gen._call_expr('int64_t', 'mojo_box_none', [])
            elif (gimple_ctypes.TypeLattice.is_int_word(et)
                  and (gen._word_may_be_box(_as_str(ev))
                       or gen._word_is_dyn(_as_str(ev)))):
                # A tagged word: pass it whole so the runtime can see a
                # float/bignum/str/None box instead of `mojo_box_int`
                # truncating a float or unwrapping a box's payload.
                word = _as_str(ev)
            else:
                word = gen._to_int64(et, ev)
            buf = gen._call_expr(
                'char *', 'mojo_percent_c_word',
                [('char *', _spec_t), ('int64_t', _dyn1),
                 ('int64_t', _dyn2), ('int64_t', word)])
        ginf.note_fresh_result(gen, buf)
        return buf
    if conv in 'diouxX':
        nv = gen._to_int64(et, ev)
        # A may-be-box operand (`"%d" % (run_batch(...) & MASK)` -- the
        # rustbench harness checksum): sprintf-ing the word through %lld
        # prints the 'I' BOX POINTER when the value exceeds int64 (the
        # word helpers answer a box there), so a possibly-boxed operand
        # renders through `mojo_percent_int_word`, which reads the limb
        # vector itself. Proven-plain operands keep the sprintf fast path.
        if gen._word_may_be_box(ev) or gen._word_is_dyn(ev):
            _spec_t = gen._new_val('char *', gen._intern_string(full_spec))
            _dyn1 = width_ints[0] if len(width_ints) > 0 else '0LL'
            _dyn2 = width_ints[1] if len(width_ints) > 1 else '0LL'
            buf = gen._call_expr('char *', 'mojo_percent_int_word',
                                 [('char *', _spec_t), ('int64_t', _dyn1),
                                  ('int64_t', _dyn2), ('int64_t', nv)])
            ginf.note_fresh_result(gen, buf)
            return buf
        # Insert a 64-bit length modifier: Python %-specs never carry one
        # (Python ints have no fixed width), but this codebase's Int is a
        # 64-bit int64_t -- sprintf-ing that through a bare "%d" is
        # undefined behavior (only 32 bits of the varargs int64_t are
        # consumed on most ABIs). "%5d" -> "%5lld", etc.
        c_spec = full_spec[:-1] + 'll' + conv
        args = list(width_ints)
        args.append(nv)
        # The render is a fresh malloc whatever the operand was (`"%d" % n`
        # of a NAMED int too), so the piece is registered fresh: a cat that
        # copies it releases it, and so does any single consumer of a lone
        # piece (`print("%d" % n)`), exactly as for the width forms below.
        buf = gen._sprintf_n(c_spec, args)
        ginf.note_fresh_result(gen, buf)
        return buf
    if conv in 'fFeEgG':
        if gex._word_may_be_float(gen, et, _as_str(ev)):
            dv = gen._call_expr('double', 'mojo_box_double', [('int64_t', _as_str(ev))])
        else:
            dv = ev if gimple_ctypes.TypeLattice.is_double(et) else gen._cast('double', ev)
        args = list(width_ints)
        args.append(dv)
        buf = gen._sprintf_n(full_spec, args)
        ginf.note_fresh_result(gen, buf)
        return buf
    # Unknown/unsupported conversion (e.g. '%a') -- degrade to str().
    return gen._stringify_value(et, ev)


def _cast_for_list(gen, elem_type: str, val: str, suf: str) -> str:
    """Coerce a value to the API's expected type; always returns an lvalue (temp if cast needed)."""
    if suf == 'word':
        # `mojo_list_set_word` takes the value as a tagged int64_t word
        # and stamps the kind the word carries (see `_list_store_suffix`
        # in emit_stmts). A `_Bool` boxes (the 0/1 word alone cannot say
        # 'b'); an untyped word passes through RAW — `_to_int64` would
        # `mojo_box_int`-unwrap a may-be-box word and truncate a boxed
        # double to its int value before the store could stamp 'd';
        # anything else (a container/bytes/struct pointer) converts as
        # the int arm's pointer cast does.
        if gimple_ctypes.TypeLattice.is_bool(elem_type):
            iv = gen._to_int64(elem_type, val)
            return gen._call_expr('int64_t', 'mojo_box_from_bool',
                                  [('int64_t', iv)])
        if gimple_ctypes.TypeLattice.is_word(elem_type):
            return gen._ensure_local('int64_t', val)
        return gen._to_int64(elem_type, val)
    if gimple_ctypes.TypeLattice.is_c_int(suf):
        return gen._to_int64(elem_type, val)
    if gimple_ctypes.TypeLattice.is_double(suf):
        if gimple_ctypes.TypeLattice.is_double(elem_type):
            return val
        t = gen._cast('double', val)
        return t
    # str: a genuine single character (real C `char`/`int`/`int64_t` holding
    # a small ASCII code, e.g. from string indexing via mojo_str_char_at)
    # is a distinct representation from a char*-boxed-as-int64_t pointer —
    # reinterpreting its raw byte value as a pointer produces a garbage
    # address (e.g. 0x22 for '"'). `elem_type == 'char'` always means a raw
    # byte (only mojo_str_char_at produces that C type); a declared
    # 'int'/'int64_t' local is ambiguous — it's a real boxed pointer only
    # when _actual_types records one (set wherever a pointer got stored
    # into an int64_t elsewhere, see _gen_stmt_AssignStmt). Build a real
    # 1-char string in the unambiguous/small-value cases instead of
    # numeric-casting. Found via fire_compiler.py's own
    # `c in ('"', "'", '`')`, where `c`'s declared type ended up `int64_t`
    # (joined across other assignment sites in the same function) even
    # though every value actually stored in it here is a raw char byte.
    actual = gen._actual_types.get(val)
    # A genuine single char is 'char'-typed or tracked as 'char' in
    # _actual_types (e.g. `c = s[i]` reassigned into an int64_t local).
    # An int64_t with NO record is a BOXED char* pointer (the codegen's
    # storage convention) — the old "no pointer record → char byte" check
    # truncated it, appending the low byte of the pointer as a 1-char
    # string instead of the boxed string it points to.
    if suf == 'str' and (gimple_ctypes.TypeLattice.is_char(elem_type) or gimple_ctypes.TypeLattice.is_char(actual)):
        cval = val if gimple_ctypes.TypeLattice.is_char(elem_type) else gen._cast('char', val)
        return gen._call_expr('char *', 'mojo_char_to_str', [('char', cval)])
    # str: cast int-cast strings (boxed pointers stored as int64_t) to char*
    if suf == 'str' and gimple_ctypes.TypeLattice.is_int_word(elem_type):
        cp = gen._new_temp('char *')
        ip = gen._cast('int64_t', val)
        gen._cast_into(cp, 'char *', ip)
        return cp
    return val  # already char*




def _static_generic_return_ctype(gen, func_name: str) -> str | None:
    """Best-effort static return type for a generic free function this
    codegen could not fully elaborate (see the call site's docstring for
    why: implicit/inferred bracket params like `mut`/`origin` this
    elaborator has no lifetime model for). Reads ONLY the function's own
    `-> ReturnType:` annotation text from its defining module's source —
    no monomorphization, no method extraction, just enough to tell an
    opaque stub apart from a real container so a later `for x in
    <this call>:` doesn't take the boxed dict/list runtime-dispatch path
    (see _gen_for_iter) and declare the loop variable `char *` no matter
    what the loop body actually does with it."""
    src_path = gen._imported_generics.get(func_name)
    if not src_path:
        return None
    try:
        text = open(src_path).read()
    except OSError:
        return None
    _decl_ends = gimple_ctypes.source_decl_ends(text, ['fn', 'def'], func_name, '[')
    if not _decl_ends:
        return None
    # Scan forward tracking bracket/paren depth from the opening `[` of
    # the comptime param list, through the `(...)` value param list, to
    # find the return annotation right after the value params' closing
    # `)` — bracket-aware because a real signature nests brackets inside
    # brackets (`origin: Origin[mut=mut]`).
    i = int(_decl_ends[0]) - 1
    depth = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in '[(':
            depth += 1
        elif c in '])':
            depth -= 1
            if depth == 0 and c == ')':
                break
        i += 1
    else:
        return None
    rm = gimple_ctypes.re.match(r'\s*(?:raises\s*)?->\s*([^:\n]+):', text[i + 1:i + 300])
    if not rm:
        return None
    ctype = gimple_ctypes._mojo_type(rm.group(1).strip())
    return ctype if (gimple_ctypes.TypeLattice.is_set(ctype) or gimple_ctypes.TypeLattice.is_dict(ctype) or gimple_ctypes.TypeLattice.is_span(ctype) or gimple_ctypes.TypeLattice.is_list(ctype)) else None


def _literal_mojo_type(arg):
    """The Mojo type of a call argument that is a plain numeric literal, read
    from its syntax alone (`104` is `Int`, `2.5` is `Float64`), or None."""
    if isinstance(arg, gimple_ctypes.IntLiteral):
        return 'Int'
    if isinstance(arg, gimple_ctypes.FloatLiteral):
        return 'Float64'
    return None


def _param_ann_mojo_type(gen, arg):
    """The enclosing function's own PARAMETER annotation for `arg`, after
    monomorphization — the declaration is the only place that names a type
    an erased C type cannot say (`x: SIMD[Int64, 1]` erases to `int64_t`;
    `span: Span[Int, MutOrigin]` erases to `Span *`). None when `arg` is not
    a reference to a parameter of the function being compiled."""
    if not isinstance(arg, gimple_ctypes.IdentExpr):
        return None
    fn = getattr(gen, '_current_func_node', None)
    for _pname, _pann in (getattr(fn, 'params', None) or []):
        _pn = _as_str(_pname)
        if _pn is None:
            continue
        if _pn.lstrip('*') == _as_str(arg.name):
            # An UNANNOTATED parameter (`def f(x)`) has no type spelling:
            # `_as_str(None)` is None, and calling `.strip()` on it raised
            # AttributeError (measured on std/memory/pointer.mojo as soon as
            # a receiver proof asked this about every parameter).
            _pa = _as_str(_pann)
            return _pa.strip() if isinstance(_pa, str) else None
    return None


def _proven_arg_mojo_type(gen, arg, ctype):
    """The Mojo type of a call argument when the syntax (or the enclosing
    function's own declaration) proves it, else None: a numeric literal, a
    direct constructor call, a List whose element type the call site proves
    (a `MojoList *` erases it — `_list_arg_mojo_type`), or a parameter of the
    function being compiled whose annotation names the type after
    monomorphization (`x: SIMD[Int64, 1]`). The C type of an erased SIMD
    value is `int64_t`, which cannot say which dtype it is; the declaration
    can."""
    lit = _literal_mojo_type(arg)
    if lit is not None:
        return lit
    if isinstance(arg, gimple_ctypes.IdentExpr):
        ann = _param_ann_mojo_type(gen, arg)
        if ann is not None:
            return ann
        # A local whose one binding proves a generic-struct instantiation
        # (`var s = S(NotMovable(1))` -> `S[NotMovable]`): the erased
        # `S *` cannot name it, and it is the only proof a bound check on
        # the callee can consume (moco_4400).
        _loc = _generic_instantiation_mojo_type(
            gen, _proven_local_mojo_type(gen, _as_str(arg.name)) or '')
        if _loc is not None:
            return _loc
        if gimple_ctypes.TypeLattice.is_span(ctype):
            return _proven_span_arg_mojo_type(gen, arg)
        return _list_arg_mojo_type(gen, arg, ctype)
    if gimple_ctypes.TypeLattice.is_list(ctype):
        lst = _list_arg_mojo_type(gen, arg, ctype)
        if lst is not None:
            return lst
    if gimple_ctypes.TypeLattice.is_span(ctype):
        return _proven_span_arg_mojo_type(gen, arg)
    return _constructed_struct_type(gen, arg, ctype)


def _list_ctor_fill_type(gen, call):
    """The element type of a `List(length=n, fill=...)` constructor call,
    read from the fill its own lowering copies, or None when the call is
    not that shape or the fill is not a value the syntax can type. Two
    fill spellings are provable:
    * a plain numeric literal (`_literal_mojo_type` says `0` is an `Int`,
      so the list is a `List[Int]`);
    * a bracketed `Scalar[X](...)` construction, whose type its own
      bracket names (`Scalar[DType.int8](3)` fills a
      `List[Scalar[DType.int8]]`) — rendered by the one type-expression
      renderer, so a nested argument keeps its balanced spelling.
    Both keywords must be present: that is the `length/fill` arm
    `emit_calls`' own List lowering takes, and the other keyword spellings
    build elements no literal names."""
    if not (isinstance(call, gimple_ctypes.CallExpr)
            and isinstance(call.func, gimple_ctypes.IdentExpr)
            and call.func.name == 'List'):
        return None
    _length = _fill = None
    for _kn, _kv in (call.kwargs or []):
        _kname = _as_str(_kn)
        if _kname == 'length':
            _length = _kv
        elif _kname == 'fill':
            _fill = _kv
    if _length is None or _fill is None:
        return None
    _lit = _literal_mojo_type(_fill)
    if _lit is not None:
        return _lit
    if (isinstance(_fill, gimple_ctypes.CallExpr)
            and isinstance(_fill.func, gimple_ctypes.SubscriptExpr)
            and isinstance(_fill.func.obj, gimple_ctypes.IdentExpr)
            and _fill.func.obj.name == 'Scalar'):
        _ann = _type_expr_to_ann(gen, _fill.func)
        return _ann if _ann else None
    return None


def _list_ctor_mojo_type(gen, call):
    """`'List[X]'` for a `List` constructor call whose element type its own
    syntax NAMES, else None. Two spellings:
    * `List(length=n, fill=<literal>)` — the fill literal (`_list_ctor_
      fill_type`);
    * `List[X](...)` — the explicit bracket, rendered by the one type-
      expression renderer (`_type_expr_to_ann`, so `List[Span[T, o]]` keeps
      its balanced nested argument instead of a `[^]]` truncation)."""
    if not isinstance(call, gimple_ctypes.CallExpr):
        return None
    f = call.func
    if isinstance(f, gimple_ctypes.IdentExpr) and f.name == 'List':
        elem = _list_ctor_fill_type(gen, call)
        return 'List[%s]' % elem if elem else None
    if (isinstance(f, gimple_ctypes.SubscriptExpr)
            and isinstance(f.obj, gimple_ctypes.IdentExpr)
            and f.obj.name == 'List'):
        idx = f.index
        elems = (idx.elements if isinstance(idx, gimple_ctypes.TupleExpr)
                 else [idx])
        if not elems:
            return None
        elem = _type_expr_to_ann(gen, elems[0])
        return 'List[%s]' % elem if elem else None
    return None


def _bare_name_target_names(target) -> set:
    """The names a store target REBINDS (as opposed to mutates in place): a
    bare name, or the bare names of a tuple/list target (`a, b = ...`). A
    subscript or member target (`p[0] = 3`, `p.x = y`) names the object being
    mutated, not a rebinding of it — `_ex_target_names`' deliberate
    over-approximation would count it as a binding of `p`, which is exactly
    what a `List` local's element-type proof must not do (`sort(p)` after
    `p[0] = 3` must still see `p`'s element type)."""
    if target is None:
        return set()
    if isinstance(target, (gimple_ctypes.IdentExpr, gimple_ctypes.TupleExpr,
                           gimple_ctypes.ListExpr)):
        return gex._ex_target_names(target)
    if isinstance(target, str):
        return {target}
    return set()


# The pointer structs whose C representation is a single ERASED word
# (`gimple_ctypes.ERASED_WORD_STRUCTS`). Their Mojo type is the only place
# that says which element the address points at, so the calls that need an
# element size (`unsafe_offset`, `unsafe_take_pointee`, `unsafe_write`, …)
# read it from here — the word itself carries no pointee type. Measured on
# std.builtin.sort: `array = span.as_ref().as_unsafe_any_origin()` is one
# `int64_t`, and every Pointer method on it was a SILENT stub, so the sort
# ran, linked and reordered nothing.
_POINTER_MOJO_BASES = ('Pointer', 'UnsafePointer', 'OwnedPointer',
                       'ArcPointer', 'ImmPointer')
# Pointer methods that hand back the SAME address and pointee type. Mojo's
# origin/mutability casts change neither, and a bitcast's own bracket names
# the type it produces (handled separately in `_pointer_projection_type`).
_POINTER_IDENTITY_METHODS = frozenset((
    'as_unsafe_any_origin', 'as_imm', 'as_mut', 'unsafe_mut_cast',
    'unsafe_origin_cast', 'unsafe_ptr_cast', 'origin_cast', 'mut_cast',
    'decay', 'as_noalias_ptr'))


def _mojo_base_of(mojo_type):
    """The bare base name of a Mojo type spelling (`Pointer` for
    `Pointer[Int, MutOrigin]`), else ''."""
    if not isinstance(mojo_type, str):
        return ''
    text = mojo_type.strip()
    if '[' in text:
        return text.split('[', 1)[0].strip()
    return text


def _is_pointer_mojo(mojo_type):
    """Whether a Mojo type spelling names one of the pointer structs."""
    return _mojo_base_of(mojo_type) in _POINTER_MOJO_BASES


def _mojo_first_arg(mojo_type):
    """The first bracket argument of a Mojo type spelling, else None."""
    if not isinstance(mojo_type, str):
        return None
    text = mojo_type.strip()
    if '[' not in text or not text.endswith(']'):
        return None
    inner = text[text.index('[') + 1:-1]
    parts = gimple_ctypes._split_top_level_commas(inner)
    return parts[0].strip() if parts else None


def _pointer_elem_mojo(mojo_type):
    """The POINTEE Mojo type of a pointer spelling, else None."""
    return _mojo_first_arg(mojo_type) if _is_pointer_mojo(mojo_type) else None


def _pointer_elem_ctype(gen, mojo_type):
    """The C type of a pointer's pointee, else None.

    A known struct keeps its bare C name (this codegen carries struct VALUES
    as `Struct *` and emits `_mojo_at_<Struct>` over that element size), and
    every other spelling goes through `_mojo_type` (`Int` -> `int64_t`)."""
    elem = _pointer_elem_mojo(mojo_type)
    if not elem:
        return None
    if elem in (getattr(gen, 'struct_field_types', None) or {}):
        return elem
    return gimple_ctypes._mojo_type(elem)


def _type_arg_text(expr):
    """The SOURCE text of a bracket type argument (`Int`, `Pointer[Int]`,
    `DType.float32`), else None. Used only to name a proven pointer type;
    an unrenderable argument simply proves nothing."""
    if isinstance(expr, gimple_ctypes.IdentExpr):
        return _as_str(expr.name)
    if isinstance(expr, gimple_ctypes.MemberExpr):
        base = _type_arg_text(expr.obj)
        return (base + '.' if base else '') + _as_str(expr.member)
    if isinstance(expr, gimple_ctypes.SubscriptExpr):
        base = _type_arg_text(expr.obj)
        items = (expr.index.elements
                 if isinstance(expr.index, gimple_ctypes.TupleExpr)
                 else [expr.index])
        inner = ', '.join(t for t in (_type_arg_text(x) for x in items) if t)
        return f'{base}[{inner}]' if base and inner else None
    if isinstance(expr, gimple_ctypes.IntLiteral):
        return str(expr.value)
    return None


def _call_member_parts(node):
    """`(member, receiver, bracket_args)` for `recv.m(...)` / `recv.m[T](...)`,
    else None. A bracketed method call parses as a CallExpr whose func is a
    SubscriptExpr over the MemberExpr, so both spellings are one shape here."""
    if not isinstance(node, gimple_ctypes.CallExpr):
        return None
    f = node.func
    brackets = None
    if (isinstance(f, gimple_ctypes.SubscriptExpr)
            and isinstance(f.obj, gimple_ctypes.MemberExpr)):
        brackets = (list(f.attrs) if f.attrs is not None else
                    [('*', e) for e in
                     (f.index.elements
                      if isinstance(f.index, gimple_ctypes.TupleExpr)
                      else [f.index])])
        f = f.obj
    if not isinstance(f, gimple_ctypes.MemberExpr):
        return None
    return _as_str(f.member), f.obj, brackets


def _pointer_projection_type(gen, value, resolve, seen):
    """`'Pointer[X]'` when `value`'s own syntax proves a pointer of element
    X, else None.

    The erased C word loses the pointee, so the proofs are the spellings
    that NAME it: a `Pointer[X]` annotation or parameter, an identity cast
    (`as_unsafe_any_origin`, `unsafe_mut_cast`, … — same address and type),
    a `Span[X].as_ref()` / `.unsafe_ptr()`, an `unsafe_offset` of a proven
    pointer, and a `bitcast[Y]` whose bracket names Y. One-STEP walks only,
    the same rule `_projection_type` follows, because each step is a proof
    and a chain of guesses is not.

    `resolve` answers a LOCAL's proven type (and tracks its own `seen`), so
    this composes with `_proven_local_types` without re-entering it."""
    if isinstance(value, gimple_ctypes.IdentExpr):
        ann = _param_ann_mojo_type(gen, value)
        if ann is None:
            ann = resolve(_as_str(value.name), seen)
        ann = ann.strip() if isinstance(ann, str) else None
        return ann if _is_pointer_mojo(ann) else None
    if not isinstance(value, gimple_ctypes.CallExpr):
        return None
    parts = _call_member_parts(value)
    if parts is None:
        # A direct pointer constructor `Pointer[X](...)`: the bracket IS the
        # type, so it is the strongest proof there is.
        f = value.func
        if (isinstance(f, gimple_ctypes.SubscriptExpr)
                and isinstance(f.obj, gimple_ctypes.IdentExpr)
                and _as_str(f.obj.name) in _POINTER_MOJO_BASES):
            items = (f.index.elements
                     if isinstance(f.index, gimple_ctypes.TupleExpr) else [f.index])
            text = ', '.join(t for t in (_type_arg_text(x) for x in items) if t)
            return f'{_as_str(f.obj.name)}[{text}]' if text else None
        return None
    member, recv, brackets = parts
    if member in ('unsafe_bitcast', 'bitcast'):
        text = None
        for _bn, _bv in (brackets or []):
            text = _type_arg_text(_bv)
            if text:
                break
        if _is_pointer_mojo(text):
            return text
        return 'Pointer[%s]' % text if text else None
    if member in _POINTER_IDENTITY_METHODS:
        return _pointer_projection_type(gen, recv, resolve, seen)
    if member in ('as_ref', 'unsafe_ptr'):
        # `Span[X, o].as_ref()` / `.unsafe_ptr()` is a `Pointer[X]`; on a
        # pointer receiver the same names are the identity.
        span_t = None
        if isinstance(recv, gimple_ctypes.IdentExpr):
            span_t = (_param_ann_mojo_type(gen, recv)
                      or resolve(_as_str(recv.name), seen))
        if isinstance(span_t, str) and _mojo_base_of(span_t) in (
                gimple_ctypes.ERASED_SPAN_STRUCTS):
            elem = _mojo_first_arg(span_t)
            return 'Pointer[%s]' % elem if elem else None
        return _pointer_projection_type(gen, recv, resolve, seen)
    if member in ('unsafe_offset', 'offset'):
        return _pointer_projection_type(gen, recv, resolve, seen)
    return None


def _pointer_mojo_type(gen, expr):
    """The `Pointer[...]` Mojo type `expr`'s own syntax proves, else None.

    Read by the erased-pointer method lowering (`_lmc_pointer_word` and the
    subscript store arms): a receiver carried as one `int64_t` still needs
    its element size, and this is the only proof of it."""
    return _pointer_projection_type(
        gen, expr, lambda n, _s: _proven_local_mojo_type(gen, n), set())


def _container_ann_type(ann):
    """The Mojo type an annotation NAMES when it is a container this proof
    can project through (`List[X]`, `Span[X, origin]`, and a POINTER
    `Pointer[X, …]`), else None. Read with a balanced trailing-bracket test
    rather than a `[^][]` regex: the element of the list this exists for is
    itself a bracketed type (`List[Span[T, origin]]`, std.builtin.sort's
    `_quicksort` stack)."""
    text = ann.strip()
    for base in ('List', 'Span') + _POINTER_MOJO_BASES:
        if text.startswith(base + '[') and text.endswith(']'):
            inner = text[len(base) + 1:-1].strip()
            return '%s[%s]' % (base, inner) if inner else None
    return None


def _container_elem_type(mojo_type):
    """The element type of a proven `List[X]` / `Span[X, origin]`, else None.
    For a Span the first bracket argument is the element; the origin is the
    second (`Span[Int, MutOrigin]`)."""
    if not isinstance(mojo_type, str):
        return None
    for base in ('List', 'Span'):
        if mojo_type.startswith(base + '[') and mojo_type.endswith(']'):
            inner = mojo_type[len(base) + 1:-1].strip()
            if not inner:
                return None
            parts = gimple_ctypes._split_top_level_commas(inner)
            return parts[0].strip() if parts else None
    return None


def _generic_instantiation_mojo_type(gen, typ):
    """`typ` itself when it spells a CONCRETE instantiation `Base[Args]` of a
    generic struct this compile knows and does not erase to a word/scalar
    (`S[NotMovable]`), else None. The erased families (`Span`, `Pointer`,
    `SIMD`, ...) are excluded: their bracket is not a struct instantiation
    this proof may hand to a bound check, and every other site reads them in
    the erased form. Non-concrete arguments (a still-generic body's `S[T]`)
    prove nothing, exactly as the materializers' own guards read them."""
    if not isinstance(typ, str) or '[' not in typ or not typ.endswith(']'):
        return None
    text = typ.strip()
    base = text.split('[', 1)[0].strip()
    if base not in (getattr(gen, '_imported_generic_structs', None) or {}):
        return None
    if (base in gimple_ctypes.NEVER_MATERIALIZED_STRUCTS
            or base in gimple_ctypes.ERASED_SPAN_STRUCTS):
        return None
    inner = text[text.index('[') + 1:-1].strip()
    if not inner:
        return None
    args = [a.strip() for a in gimple_ctypes._split_top_level_commas(inner)]
    if not args or not all(gimple_exprtypes._is_concrete_type_arg(a, gen.struct_field_types) for a in args):
        return None
    return text


def _shape_ctype_for_mojo(typ):
    """A best-effort C spelling for a proven Mojo type, for the shape ctypes
    a syntax-only inference needs (nothing is lowered here, so the spelling
    only has to be the one `_unify_param_ann`'s shape arms discriminate on:
    `Span *` / `MojoList *` for the container shapes, `Base *` for a struct,
    the scalar maps for literals)."""
    if not isinstance(typ, str):
        return 'int64_t'
    text = typ.strip()
    if text.startswith('List['):
        return 'MojoList *'
    if text.startswith('Span['):
        return 'Span *'
    base = text.split('[', 1)[0].strip()
    _scalars = {'Int': 'int64_t', 'UInt': 'uint64_t', 'Float64': 'double',
                'Float32': 'float', 'Bool': '_Bool', 'String': 'char *'}
    if base in _scalars and '[' not in text:
        return _scalars[base]
    if base and base[0].isupper():
        return base + ' *'
    return 'int64_t'


def _bracket_ctor_mojo_type(gen, call):
    """`Base[Args]` for a bracketed constructor call `Base[Args](...)` of a
    generic struct this compile knows, else None. The bracket IS the type,
    so this is a proof, not an inference."""
    f = call.func
    if not (isinstance(f, gimple_ctypes.SubscriptExpr)
            and isinstance(f.obj, gimple_ctypes.IdentExpr)):
        return None
    base = _as_str(f.obj.name)
    if base not in (getattr(gen, '_imported_generic_structs', None) or {}):
        return None
    if (base in gimple_ctypes.NEVER_MATERIALIZED_STRUCTS
            or base in gimple_ctypes.ERASED_SPAN_STRUCTS):
        return None
    idx = f.index
    elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
    anns = []
    for e in elems:
        try:
            anns.append(gen._type_expr_to_ann(e))
        except Exception:
            return None
    if not anns or not all(a and gimple_exprtypes._is_concrete_type_arg(a, gen.struct_field_types)
                            for a in anns):
        return None
    return '%s[%s]' % (base, ', '.join(anns))


def _syntax_ctor_arg_proof(gen, expr, resolve, seen):
    """`(mojo_type, shape_ctype)` for one constructor argument, read from
    syntax alone (nothing is lowered). The mojo half is the type the
    expression's own spelling proves -- a literal, a proven local, a
    parameter annotation, a plain or generic struct construction -- or
    None; the ctype half is that type's shape spelling (or `_quick_type`'s
    non-emitting estimate when nothing is proven)."""
    lit = _literal_mojo_type(expr)
    if lit is not None:
        return lit, _shape_ctype_for_mojo(lit)
    if isinstance(expr, gimple_ctypes.IdentExpr):
        typ = None
        if resolve is not None:
            try:
                typ = resolve(_as_str(expr.name), seen)
            except Exception:
                typ = None
        if not typ:
            typ = _param_ann_mojo_type(gen, expr)
        if typ:
            return typ, _shape_ctype_for_mojo(typ)
        try:
            return None, _quick_type(gen, expr)
        except Exception:
            return None, 'int64_t'
    if isinstance(expr, gimple_ctypes.CallExpr):
        _br = _bracket_ctor_mojo_type(gen, expr)
        if _br is not None:
            return _br, _shape_ctype_for_mojo(_br)
        if isinstance(expr.func, gimple_ctypes.IdentExpr):
            _nm = _as_str(expr.func.name)
            if _nm in (getattr(gen, '_imported_generic_structs', None) or {}):
                _gst = _generic_struct_ctor_type(gen, expr, resolve, seen)
                if _gst is not None:
                    return _gst, _shape_ctype_for_mojo(_gst)
                return None, _nm + ' *'
            if _nm in (getattr(gen, 'struct_field_types', None) or {}):
                return _nm, _nm + ' *'
        try:
            return None, _quick_type(gen, expr)
        except Exception:
            return None, 'int64_t'
    try:
        return None, _quick_type(gen, expr)
    except Exception:
        return None, 'int64_t'


def _generic_struct_ctor_type(gen, value, resolve, seen):
    """`Base[Args]` for a bare generic-struct constructor call `Base(args)`
    whose type arguments the constructor's own annotations bind from the
    CALL's proven argument types, else None.

    This is the proof `_proven_local_types` was missing for
    `var s = S(NotMovable(1))`: `S` is a same-module generic struct, so the
    call lowered against the erased base struct and the local's
    `S[NotMovable]` was recorded nowhere -- a later `needs_iterator(s)`
    could not bind its `I` from the erased `S *` and the violated `Iterator`
    bound was never checked (moco_4400). The inference is the elaborator's
    own `infer_struct_type_args`, fed the syntax proofs above, so this pass
    and the elaborator cannot disagree about what the constructor binds.
    A keyword/spread argument or an unbound parameter declines, exactly as
    the strict inference declines."""
    if not isinstance(value, gimple_ctypes.CallExpr):
        return None
    if getattr(value, 'kwargs', None):
        return None
    _br = _bracket_ctor_mojo_type(gen, value)
    if _br is not None:
        return _br
    if not isinstance(value.func, gimple_ctypes.IdentExpr):
        return None
    base = _as_str(value.func.name)
    _known = getattr(gen, '_imported_generic_structs', None) or {}
    if base not in _known:
        return None
    if (base in gimple_ctypes.NEVER_MATERIALIZED_STRUCTS
            or base in gimple_ctypes.ERASED_SPAN_STRUCTS):
        return None
    _proofs = []
    _ctypes = []
    for _a in (value.args or []):
        if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) in ('*', '**'):
            return None
        _mt, _ct = _syntax_ctor_arg_proof(gen, _a, resolve, seen)
        _proofs.append(_mt)
        _ctypes.append(_ct)
    # Per-compile memo on the proven argument shape: the same construction
    # recurs across a module's bodies, and the inference re-reads the
    # struct's home module each time (measured stdlib-syntax regression,
    # 2026-12-12; the elaborator's own single-slot ctor cache covers the
    # parse, this covers the lookup). Keyed on everything the inference
    # reads -- base, home path, shape ctypes, proven Mojo types -- so a
    # hit is the same answer, including a cached decline.
    _src_path = _known.get(base)
    _cache = getattr(gen, '_generic_ctor_type_cache', None)
    if _cache is None:
        _cache = {}
        gen._generic_ctor_type_cache = _cache
    _ckey = (base, _src_path, tuple(_ctypes), tuple(_proofs))
    if _ckey in _cache:
        return _cache[_ckey]
    _result = None
    try:
        module_src = gen._generic_source_text(_src_path)
    except Exception:
        module_src = None
    if module_src:
        try:
            import elaborate
            _targs = elaborate.infer_struct_type_args(
                module_src, base, _ctypes, arg_mojo_types=_proofs)
        except Exception:
            _targs = None
        if _targs and all(_ta and gimple_exprtypes._is_concrete_type_arg(_ta, gen.struct_field_types)
                          for _ta in _targs):
            _result = '%s[%s]' % (base, ', '.join(_targs))
    _cache[_ckey] = _result
    return _result


def _proven_local_types(gen) -> dict:
    """{local name: Mojo type} for every local of the function being lowered
    whose type its own binding statement PROVES.

    The erased C types cannot say which element a container holds
    (`MojoList *`) or which element/origin a `Span *` is, so a generic
    parameter that names one (`Span[T, o]`) binds only from a PROVEN
    argument (`elaborate._unify_param_ann`). The spellings that prove a
    local's type are the ones that NAME it:

    * `var p: List[X]` / `var p: Span[X, o]` — the annotation;
    * `var p = List[X](...)` — the explicit bracket (`_list_ctor_mojo_type`);
    * `var p = List(length=n, fill=<literal>)` — the fill literal;
    * `var p = q.pop()` / `var p = q[i]` — a ONE-STEP projection from a
      proven `q: List[X]`/`Span[X, o]` (`_container_elem_type`). This is the
      shape std.builtin.sort's `_quicksort` takes: `var interval =
      stack.pop()` where `stack` is a `List[Span[T, origin]]`, whose own type
      is written by its `List[Span[T, origin]](capacity=...)` constructor —
      without it every bare helper call (`_insertion_sort(interval, ...)`)
      declined and stubbed.

    The local must be bound exactly once in the function: a REBIND of the
    name (a plain re-assignment, a loop or except target, a nested def's own
    name or parameter — counted through `_names_bound_by`, conservatively as
    `none_only_locals` does) ends the proof, but an in-place mutation (`p[0]
    = 3`, `p.append(...)`) does not rebind the name and so does not end it.
    A parameter is not a local: its annotation is read by
    `_proven_arg_mojo_type`'s own parameter check.

    Cached per function body keyed by `id(body)`, the way `_local_bindings`
    does, so a body swap that bypasses `_reset_func` cannot serve a stale
    answer and no save/restore slot is needed."""
    body = getattr(gen, '_cur_func_body', None)
    if body is None:
        return {}
    cache = getattr(gen, '_proven_local_types_cache', None)
    if cache is None:
        cache = {}
        gen._proven_local_types_cache = cache
    key = gimple_exprtypes._nid(body)    # not the bare list address (see `exprtypes._nid`)
    hit = cache.get(key)
    if hit is not None:
        return hit
    try:
        nodes = gimple_exprtypes._walk_ast(body)
    except Exception:
        nodes = []
    bound = {}

    def _bump(name):
        bound[name] = bound.get(name, 0) + 1

    for n in nodes:
        if isinstance(n, (gimple_ctypes.AssignStmt, gimple_ctypes.AugAssignStmt,
                          gimple_ctypes.MultiAssignStmt)):
            # A `None` store binds nothing new (`_names_bound_by`'s own
            # rule); a subscript/member target mutates in place (see
            # `_bare_name_target_names`).
            if (isinstance(n, gimple_ctypes.AssignStmt)
                    and gex._is_none_literal(n.value)
                    and isinstance(n.target, gimple_ctypes.IdentExpr)):
                continue
            _targets = (n.targets if isinstance(n, gimple_ctypes.MultiAssignStmt)
                        else [n.target])
            for _t in _targets:
                for _nm in _bare_name_target_names(_t):
                    _bump(_nm)
        else:
            for _nm in gex._names_bound_by(n):
                _bump(_nm)
    params = set(getattr(gen, '_cur_func_params', None) or ())
    decls = {}
    for n in nodes:
        if not isinstance(n, gimple_ctypes.VarDecl):
            continue
        name = _as_str(n.name)
        if name in params or bound.get(name) != 1:
            continue
        decls.setdefault(name, n)
    out = {}

    def _resolve(name, seen):
        if name in out:
            return out[name]
        d = decls.get(name)
        if d is None or name in seen:
            return None
        seen = seen | {name}
        typ = None
        if isinstance(d.type_ann, str):
            typ = _container_ann_type(d.type_ann)
            if typ is None:
                # `var s: S[NotMovable] = ...` names the instantiation in
                # its own annotation -- as much a proof as a container
                # annotation, and the same generic-struct family the
                # constructor inference below produces.
                typ = _generic_instantiation_mojo_type(gen, d.type_ann)
        if typ is None:
            typ = _projection_type(gen, d.value, _resolve, seen)
        if typ:
            out[name] = typ
        return typ

    for name in decls:
        _resolve(name, set())
    cache[key] = out
    return out


def _projection_type(gen, value, resolve, seen):
    """The proven Mojo type of a local's initializer expression: a `List`
    constructor (`_list_ctor_mojo_type`), a POINTER the expression's own
    syntax names (`_pointer_projection_type` — `span.as_ref()`, an identity
    cast, an `unsafe_offset`), a generic-struct constructor whose type
    arguments the constructor's own annotations bind from proven arguments
    (`_generic_struct_ctor_type` — `S(NotMovable(1))` is an `S[NotMovable]`),
    or a ONE-STEP projection out of a proven local container — `.pop()` and
    a non-slice subscript. Anything else is not a proof, and returns None
    rather than a guess."""
    ptr_t = _pointer_projection_type(gen, value, resolve, seen)
    if ptr_t:
        return ptr_t
    if isinstance(value, gimple_ctypes.CallExpr):
        ct = _list_ctor_mojo_type(gen, value)
        if ct:
            return ct
        f = value.func
        if (isinstance(f, gimple_ctypes.MemberExpr)
                and f.member == 'pop'
                and isinstance(f.obj, gimple_ctypes.IdentExpr)):
            return _container_elem_type(resolve(_as_str(f.obj.name), seen))
        return _generic_struct_ctor_type(gen, value, resolve, seen)
    if (isinstance(value, gimple_ctypes.SubscriptExpr)
            and isinstance(value.obj, gimple_ctypes.IdentExpr)
            and not isinstance(value.index, gimple_ctypes.SliceExpr)):
        return _container_elem_type(resolve(_as_str(value.obj.name), seen))
    return None


def _proven_list_locals(gen) -> dict:
    """{local name: 'List[X]'} for every local whose binding proves it is a
    `List[X]` — the List-only view of `_proven_local_types`, kept because the
    `MojoList *` argument proof (`_list_arg_mojo_type`) reads exactly that."""
    return {name: typ for name, typ in _proven_local_types(gen).items()
            if typ.startswith('List[')}


def _proven_local_mojo_type(gen, name):
    """The proven Mojo type of local `name` (`_proven_local_types`), else
    None. The proof is per function body, so a same-named local in another
    function cannot answer."""
    return _proven_local_types(gen).get(name)


def _list_arg_mojo_type(gen, arg, ctype):
    """`'List[X]'` when a `MojoList *` call argument's element type is
    provable from the argument's own syntax, else None.

    A `MojoList *` erases the element (its getters cannot say which), so the
    only proofs are the spellings that NAME it: the argument is the
    `List(length=n, fill=<literal>)` / `List[X](...)` constructor call
    itself, or a local whose one binding proves its type
    (`_proven_local_types`). Anything else is unprovable, and the caller
    declines the shape exactly as every other unprovable argument does
    (the unimported prelude `sort` bug: the stdlib's `sort[T,
    origin](span: Span[T, origin])` is the template this proof exists for)."""
    if not gimple_ctypes.TypeLattice.is_list(ctype):
        return None
    if isinstance(arg, gimple_ctypes.CallExpr):
        return _list_ctor_mojo_type(gen, arg)
    if isinstance(arg, gimple_ctypes.IdentExpr):
        typ = _proven_local_mojo_type(gen, _as_str(arg.name))
        return typ if typ and typ.startswith('List[') else None
    return None


def _proven_span_arg_mojo_type(gen, arg):
    """`'Span[X, o]'` for a `Span *` call argument whose type the call site
    proves, else None: a local whose binding proves it (`_proven_local_types`
    — a `Span` annotation, or a one-step `.pop()`/subscript projection from a
    proven `List[Span[X, o]]`), the enclosing function's own parameter
    annotation (`_param_ann_mojo_type`), or the argument expression itself
    when it is that projection (`f(stack.pop(), ...)`). The erased `Span *`
    C type cannot say either the element or the origin, and the nested
    Span-taking helper chain (`_quicksort` -> `_insertion_sort`/`_sort3`/
    `_quicksort_partition_*`) passes exactly this proven Span down."""
    if isinstance(arg, gimple_ctypes.IdentExpr):
        ann = _param_ann_mojo_type(gen, arg)
        if ann:
            return ann
        typ = _proven_local_mojo_type(gen, _as_str(arg.name))
        if typ and typ.startswith('Span['):
            return typ
        return None
    typ = _projection_type(gen, arg,
                           lambda n, _seen: _proven_local_mojo_type(gen, n),
                           set())
    return typ if typ and typ.startswith('Span[') else None


def _inferred_arg_mojo_type(gen, arg, ctype):
    """The argument's Mojo type for an INFERRED generic call's binding, when
    the syntax proves it: the direct-constructor case `_constructed_struct_
    type` always answered (`Foo()` is a `Foo`), — for a `MojoList *`
    argument — the element type `_list_arg_mojo_type` proves (`List[Int]`),
    and — for a `Span *` argument — the enclosing function's own parameter
    annotation after monomorphization, a proven local (`_proven_local_types`,
    including a one-step `List[Span[X, o]].pop()` projection), or the
    projection expression itself (`span: Span[Int, MutOrigin]`; the C type
    `Span *` cannot say which element/origin it is, and the proof is only
    CONCRETE in an elaborated instance — in a still-generic body the
    annotation is `Span[T, origin]` and `elaborate._unify_param_ann`'s
    concreteness guard keeps it binding nothing, exactly as before).
    Literal inference is deliberately UNCHANGED on this path (a literal's
    `int64_t` erasure binds nothing here), so no binding an existing inferred
    call has can move — the List/Span proofs are purely additive. The same
    holds for the generic-struct-local proof below: it binds only where the
    local's one binding already proved the instantiation, which no inferred
    call could bind from the erased `S *` before (moco_4400)."""
    if isinstance(arg, gimple_ctypes.IdentExpr):
        _loc = _generic_instantiation_mojo_type(
            gen, _proven_local_mojo_type(gen, _as_str(arg.name)) or '')
        if _loc is not None:
            return _loc
    if gimple_ctypes.TypeLattice.is_list(ctype):
        return _list_arg_mojo_type(gen, arg, ctype)
    if (gimple_ctypes.TypeLattice.is_word(ctype) or gimple_ctypes.TypeLattice.is_span(ctype)):
        return _proven_span_arg_mojo_type(gen, arg)
    return _constructed_struct_type(gen, arg, ctype)


def _constructed_struct_type(gen, arg, ctype):
    """The Mojo type of a call argument that is a direct constructor call of a
    concrete struct of this module (`Foo()` -> `Foo`), or None. The C type
    `Foo *` alone cannot name it (it is equally a `Pointer[Foo]`), so type
    inference for `x: T` is given the type only where the syntax proves it.

    The bracketed form (`S[NotMovable](...)` -> `S[NotMovable]`) proves the
    same way: the bracket names the instantiation, and the erased `S *`
    ctype is the one the bare form already answered for."""
    if (isinstance(arg, gimple_ctypes.CallExpr)
            and isinstance(arg.func, gimple_ctypes.IdentExpr)
            and arg.func.name in gen.struct_field_types
            and ctype == f'{arg.func.name} *'):
        return arg.func.name
    if isinstance(arg, gimple_ctypes.CallExpr):
        _br = _bracket_ctor_mojo_type(gen, arg)
        if _br is not None and ctype == _br.split('[', 1)[0].strip() + ' *':
            return _br
    return None


def _generic_paths_for(gen) -> dict:
    """The {name: source path} generic functions a call made from `gen` may
    elaborate: this unit's own imported generics, plus — inside an elaborated
    instantiation — the sibling generics its caller handed down. A nested
    instantiation needs the whole chain (`mid` calls `ident` while `top` is the
    unit that elaborated `mid`), so the sibling map is forwarded as well."""
    out = dict(getattr(gen, '_sibling_generic_paths', None) or {})
    out.update(gen._imported_generics)
    return out


def _generic_paths_with_module(gen, source, module_src) -> dict:
    """`_generic_paths_for(gen)` plus every generic function defined in the
    CALLEE's own source file. A generic body calling a sibling generic of its own
    module (`rotate_bits_right[-shift]` calling `rotate_bits_left` in bit.mojo)
    needs that sibling to elaborate; the caller's imports do not name it, and a
    missing sibling declined the call into a silent 0."""
    out = _generic_paths_for(gen)
    for _m in re.finditer(r'^def ([A-Za-z_]\w*)\s*\[', module_src or '', re.M):
        out.setdefault(_m.group(1), source)
    # Plus every generic FUNCTION the callee's own module imports
    # (`std.math` imports `polynomial_evaluate` from `.polynomial`): a
    # materialized body calling one (`_exp_taylor` ->
    # `polynomial_evaluate[...]`) has no other way to name its source in
    # the isolated unit — the import line is narrowed out there (bracketed
    # callees stay out of `_instance_import_text`) and the caller's imports
    # never named it, so the call stubbed to 0 (measured: `_exp_taylor`'s
    # isolated C `/* indirect call via SubscriptExpr */` -> 0, and
    # `exp(1.0)` printed 1.0). Resolve through the callee module's own
    # import lines in `module_src` — absolute modules by parsed import
    # (direct declaration, then re-export hops, as `_param_struct_paths`
    # does for structs; deliberately NOT `gen._find_generic_source`, whose
    # per-generator visited guard makes a second lookup of the same
    # (module, name) answer None), relative modules (`from .polynomial
    # import ...`) by the callee FILE's own directory, which is the one
    # naming authority always at hand here.
    _fi = _scan_from_imports_flat(module_src or '')
    _j = 0
    while _j < len(_fi):
        _fmod = _fi[_j]
        _fnames = _fi[_j + 1]
        _j += 2
        for _part in _as_str(_fnames).split(','):
            _part = _part.strip()
            if not _part:
                continue
            if ' as ' in _part:
                _orig, _local = (_s.strip() for _s in _part.split(' as ', 1))
            else:
                _orig = _local = _part
            if _local in out:
                continue
            _src = None
            if _fmod.startswith('.'):
                _src = _relative_generic_fn_source(source, _fmod, _orig)
            else:
                _src = _module_declares_generic_fn(gen, _fmod, _orig)
                if not _src:
                    for _hop in _struct_import_hops(gen, _fmod, _orig):
                        _src = _module_declares_generic_fn(gen, _hop, _orig)
                        if _src:
                            break
            if _src:
                out[_local] = _src
    return out


#: The PRELUDE generic structs, `{base: declaring module}` — visible in every
#: module without an import line, exactly like `GimpleGen._PRELUDE_GENERICS`
#: for prelude generic FUNCTIONS. Kept beside `_param_struct_paths` (its only
#: reader) rather than in the generator because nothing else may materialize
#: them: registering `Span` in every module's `_imported_generic_structs` would
#: change every field/return annotation site in the compile, and this table is
#: read only when an ISOLATED INSTANTIATION unit is being built.
_PRELUDE_STRUCT_MODULES = {'Span': 'std.collections.span'}


def _param_struct_paths(gen, source, module_src, fn_name, arg_count) -> dict:
    """{base name: source path} for every GENERIC STRUCT the callee's own
    PARAMETER annotations mention, resolved through the callee MODULE's imports
    (and through its own file).

    The isolated instantiation TU is compiled from the template's text alone, so
    a parameter annotation like `span: Span[T, origin]` — monomorphized to
    `Span[Int64, MutOrigin]` — has no source for `Span` there and every mention
    erases to the builtin `Span *`. `Span.unsafe_ptr()` then composed the
    UNQUALIFIED `Span_unsafe_ptr`, which nothing defines (measured:
    `U _Span_unsafe_ptr` from `_quicksort`'s object). Registering the struct's
    source on that unit's generator is what lets its annotation materializer
    (part 5's next step) reach the instance.

    Only names the callee module can actually name are resolved, only capital
    initials (a type), and nothing in the erased-word family (`Pointer`,
    `Optional`, ... — those are never materialized, by design). An unresolvable
    base is simply absent: the caller keeps the builtin erasure for it, exactly
    as before."""
    import elaborate
    tmpl = elaborate.extract_fn_source(module_src, fn_name, arg_count=arg_count)
    if not tmpl or '[' not in tmpl:
        return {}
    # The CALLEE module's own name, needed by `_find_generic_source` (it walks
    # THAT module's `from M import Base` lines). `declaring_module_name` answers
    # from the generator's own records, which an isolated instantiation (or a
    # probe) may not have yet, so the caller-supplied source PATH is inverted
    # through `_module_source_paths` as the second source.
    decl = ''
    try:
        decl = elaborate.declaring_module_name(gen, module_src) or ''
    except Exception:
        decl = ''
    if not decl and source:
        import os as _os
        _want = _os.path.abspath(str(source))
        for _mk, _mkp in (getattr(gen, '_module_source_paths', None) or {}).items():
            try:
                if _os.path.abspath(str(_mkp)) == _want:
                    decl = _mk
                    break
            except Exception:
                continue
    out: dict = {}

    def _add_base(base: str) -> None:
        if not base or base in out or base in gimple_ctypes.NEVER_MATERIALIZED_STRUCTS:
            return
        src = None
        # The callee module's own file first (a struct declared beside the
        # generic), then its own `from M import Base` hops, then the PRELUDE
        # table (std's `Span` is visible everywhere without an import line, so
        # no hop can name it).
        if decl:
            src = _module_declares_generic_struct(gen, decl, base)
        if not src and decl:
            for _m2 in _struct_import_hops(gen, decl, base):
                src = _module_declares_generic_struct(gen, _m2, base)
                if src:
                    break
        if not src and module_src and gimple_ctypes.source_declares(module_src, ['struct'], base, '['):
            # decl name could not be resolved, but the callee's own source
            # file is known (the function is being instantiated from it).
            src = source
        if not src and base in _PRELUDE_STRUCT_MODULES:
            src = _module_declares_generic_struct(
                gen, _PRELUDE_STRUCT_MODULES[base], base)
        if src:
            out[base] = src

    # Type-parameterized mentions (`Span[T]`, `Optional[...]`) in the template.
    for _m in re.finditer(r'\b([A-Z]\w*)\s*\[', tmpl):
        _add_base(_m.group(1))
    # Bare constructor/struct-name uses in the body (`_SequenceWriter(...)`,
    # `SomeStruct(...)`) where the generic struct is declared in the same
    # module as the callee but is not mentioned with brackets in this
    # template. Only resolves names that are actually generic structs in the
    # callee's own module/imports, so ordinary type names are ignored.
    for _m in re.finditer(r'\b([A-Z_]\w*)\s*\(', tmpl):
        _add_base(_m.group(1))
    return out


def _module_declares_generic_struct(gen, module: str, base: str):
    """`module`'s own source path when it declares `struct base[...]`, else None.

    Deliberately NOT `gen._find_generic_source`: that one keeps a per-generator
    `visited` guard for cycle protection, so a SECOND lookup of the same
    (module, name) answers None — and this helper is asked once per callee, many
    times in one compile. The question here is a plain "does this module declare
    it", answered from the cached parse."""
    try:
        _p, _src, _mod = gen._parsed_import(module)
    except Exception:
        return None
    if not _p or not _src:
        return None
    if gimple_ctypes.source_declares(_src, ['struct'], base, '['):
        return _p
    return None


def _module_declares_generic_fn(gen, module: str, name: str):
    """`module`'s own source path when it declares a generic `fn name[...]`
    free function, else None — the function twin of
    `_module_declares_generic_struct` above (same cached-parse reading, same
    refusal to spend `_find_generic_source`'s visited guard)."""
    try:
        _p, _src, _mod = gen._parsed_import(module)
    except Exception:
        return None
    if not _p or not _src:
        return None
    if gimple_ctypes.source_declares(_src, ['fn', 'def'], name, '['):
        return _p
    return None


def _relative_generic_fn_source(source_path, mod: str, name: str):
    """The file a RELATIVE `from .mod import name` in the module at
    `source_path` names, when that file declares generic `fn name[...]` —
    resolved against the importing FILE's directory (one leading dot =
    same package, each extra dot one directory up), which needs no module
    registry. None when the file is absent or declares no such generic."""
    if not source_path or not mod.startswith('.'):
        return None
    _dots = len(mod) - len(mod.lstrip('.'))
    _rest = mod.lstrip('.')
    _base = os.path.dirname(os.path.abspath(str(source_path)))
    for _ in range(_dots - 1):
        _base = os.path.dirname(_base)
    _parts = [p for p in _rest.split('.') if p]
    _cand = os.path.join(_base, *_parts) + '.mojo' if _parts else os.path.join(_base, '__init__.mojo')
    try:
        _text = open(_cand).read()
    except OSError:
        return None
    if gimple_ctypes.source_declares(_text, ['fn', 'def'], name, '['):
        return _cand
    return None


def _struct_import_hops(gen, module: str, base: str):
    """The modules `module`'s own `from M import Base` lines name for `base`
    (one hop), as module names — the re-export shape std uses to publish a
    struct from a private submodule."""
    try:
        _p, _src, _mod = gen._parsed_import(module)
    except Exception:
        return []
    if not _src:
        return []
    out = []
    try:
        _fi = _scan_from_imports_flat(_src)
    except Exception:
        return out
    _j = 0
    while _j < len(_fi):
        _fmod = _fi[_j]
        _fnames = _fi[_j + 1]
        _j += 2
        if gimple_ctypes.name_in_import_list(_fnames, base):
            out.append(_fmod)
    return out


def _violated_constraint_diagnostic(_cat, g, _exc_name, _msg):
    """The `invalid call ... violated constraint` diagnostic for a
    `ConformanceError` from `check_bounds`, with the missing-requirements
    sentence as its own `error:` line when the checker's message carries
    one as a complete quoted sentence (`'S[T]' does not implement all
    requirements for 'Iterable'` -- modular's standalone diagnostic shape
    for a failed conformance, and the line its FileCheck tests match).
    The full checker message stays on the note line either way, so no
    information moves; only the standalone sentence gains its own line."""
    _out = f"{_cat}error: invalid call to '{g}': violated constraint\n"
    _why = _msg.rsplit('): ', 1)[-1] if '): ' in _msg else ''
    if _why.startswith("'") and ' does not implement all requirements for ' in _why:
        _out += f"{_cat}error: {_why}\n"
    _out += f"note: {_exc_name}: {_msg}"
    return _out


def _check_bare_generic_call_bounds(gen, node: gimple_ctypes.CallExpr):
    """Raise the diagnostic for a bare generic call in STATEMENT position
    whose inferred type arguments provably violate the callee's bounds --
    without lowering the call at all.

    The statement fast path (`emit_stmts._gen_stmt_ExprStmt`) routes bare
    generic calls to `_elaborate_generic_call` only when the compile can
    carry the instance object (link mode); in the single-unit path the
    call falls through to a weak stub, so a violated bound was never
    checked there even when every argument's type was proven
    (`needs_iterator(s)` with `s: S[NotMovable]`, moco_4400). This check is
    the diagnostic half of that elaboration with the emission removed:
    argument types come from `_quick_type` (no emission) and the proven
    Mojo types `_inferred_arg_mojo_type` already computes, the binding is
    `elaborate.infer_type_args`'s own, and only a `ConformanceError` from
    `check_bounds` becomes the same RuntimeError `_elaborate_generic_call`
    raises for the link-mode route. The check runs only when the proven
    Mojo types are LOAD-BEARING -- the C types alone bind nothing, or bind
    different type args: a binding the C types already make is decided by
    the elaboration route in every mode that carries it, and re-checking
    it here per statement site cost whole-module parses (measured
    stdlib-syntax regression, 2026-12-12). Anything unprovable -- an unbound
    parameter, an argument with neither a specific C type nor a proven
    Mojo type, a keyword/spread call, a self-call inside the generic's own
    still-generic body, any checker-internal failure -- declines silently
    and the call keeps its previous stub lowering byte for byte."""
    if getattr(node, 'kwargs', None):
        return
    if not isinstance(node.func, gimple_ctypes.IdentExpr):
        return
    g = _as_str(node.func.name)
    _cfn = getattr(gen, 'current_func_name', None)
    if _cfn and (g == _cfn or _cfn.startswith(g + '_')):
        return
    source = gen._imported_generics.get(g)
    if not source:
        source = (getattr(gen, '_sibling_generic_paths', None) or {}).get(g)
    if not source:
        return
    import elaborate
    _ctypes = []
    _mojos = []
    for _a in (node.args or []):
        if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) in ('*', '**'):
            return
        try:
            _ct = _quick_type(gen, _a)
        except Exception:
            return
        _ctypes.append(_ct)
        _amo = _inferred_arg_mojo_type(gen, _a, _ct)
        if _amo is None and isinstance(_a, gimple_ctypes.CallExpr):
            # `_inferred_arg_mojo_type`'s bracket-constructor proof keys
            # on the LOWERED ctype (`S *`); the estimator above answers
            # its own spelling for a constructor call, so a direct
            # `S[NotMovable](...)` argument proves nothing here. The
            # syntax proof needs no ctype at all -- the bracket (or the
            # constructor's own annotations) names the type.
            _amo = _generic_struct_ctor_type(
                gen, _a,
                lambda _n, _s: _proven_local_mojo_type(gen, _n), set())
        _mojos.append(_amo)
    for _ci in range(len(_ctypes)):
        if (not elaborate.inferred_ctype_is_specific(_ctypes[_ci])
                and not _mojos[_ci]):
            return
    # Per-compile memo, keyed on everything the check reads: the same
    # (callee, argument shapes) recurs at many statement sites in a
    # module, and the uncached form re-extracted the template and
    # re-ran `check_bounds` -- several whole-module parses -- per site
    # (measured stdlib-syntax regression, 2026-12-12). Three entries per
    # shape: the inferred type args (`None` cached as `False`), the
    # C-type-only inference (for the load-bearing test below), and the
    # passed-bounds mark. The template text itself is cached too, but
    # only fetched on a shape's first check -- a repeat site, a decline,
    # and a passed check never re-read the callee's module.
    _cache = getattr(gen, '_bare_generic_check_cache', None)
    if _cache is None:
        _cache = {}
        gen._bare_generic_check_cache = _cache
    _ikey = ('infer', g, source, tuple(_ctypes), tuple(_mojos))
    if _ikey in _cache:
        _targs_list = _cache[_ikey]
    else:
        _tkey = ('tmpl', g, source, len(_ctypes))
        if _tkey in _cache:
            tmpl = _cache[_tkey]
        else:
            try:
                tmpl = elaborate.extract_fn_source(
                    gen._generic_source_text(source), g,
                    arg_count=len(_ctypes))
            except Exception:
                tmpl = None
            _cache[_tkey] = tmpl
        if not tmpl:
            return
        try:
            _targs_list = elaborate.infer_type_args(tmpl, _ctypes, _mojos)
        except Exception:
            return
        _cache[_ikey] = _targs_list
    if not _targs_list:
        return
    _pkey = ('plain', g, source, tuple(_ctypes))
    if _pkey in _cache:
        _plain = _cache[_pkey]
    else:
        _tkey = ('tmpl', g, source, len(_ctypes))
        tmpl = _cache.get(_tkey) if _tkey in _cache else None
        if not tmpl:
            return
        try:
            _plain = elaborate.infer_type_args(tmpl, _ctypes, None)
        except Exception:
            return
        _cache[_pkey] = _plain
    # Load-bearing test: when the C types alone already bind the same
    # type args, this check adds nothing the elaboration route does not
    # already decide in the modes that carry it -- and `check_bounds`
    # (whole-module parses per bound) is the expensive half. Only a
    # binding the proven Mojo types make possible (or change) is checked
    # here, which is exactly the moco_4400 shape.
    if _plain is not None and list(_plain) == list(_targs_list):
        return
    _ckey = ('bounds', g, source, tuple(_targs_list))
    if _ckey in _cache:
        return
    _tkey = ('tmpl', g, source, len(_ctypes))
    tmpl = _cache.get(_tkey) if _tkey in _cache else None
    if not tmpl:
        return
    try:
        module_src = gen._generic_source_text(source)
        _params = elaborate.type_param_names(tmpl)
        if len(_params) != len(_targs_list):
            return
        _targs = {}
        for _pi in range(len(_params)):
            _targs[_params[_pi]] = _targs_list[_pi]
        elaborate.check_bounds(module_src, tmpl, _targs)
    except elaborate.ConformanceError as _ce:
        _cf = getattr(gen, '_current_filename', '') or ''
        _cln = getattr(node, 'line', 0) or 0
        _clc = getattr(node, 'col', 0) or 0
        _cat = f'{_cf}:{_cln}:{_clc}: ' if _cf else f'{_cln}:{_clc}: '
        raise RuntimeError(_violated_constraint_diagnostic(
            _cat, g, 'ConformanceError', str(_ce)))
    except Exception:
        return
    _cache[_ckey] = True


def _elaborate_generic_call(gen, node: gimple_ctypes.CallExpr):
    """Elaborate a call to an imported generic into a concrete CAS-cached
    instantiation. Handles both the explicit form `Generic[TypeArgs](args)`
    and the inferred form `Generic(args)` (type args inferred from argument
    types — slice 2). Returns (ctype, val) if elaborated, else None."""
    explicit = isinstance(node.func, gimple_ctypes.SubscriptExpr)
    g = node.func.obj.name if explicit else node.func.name
    # A SELF-RECURSIVE generic call (`self_recursion[i + 1]()` inside
    # `self_recursion`) cannot be monomorphized: the arg is not a concrete
    # literal, so no instantiation exists, and the call would reach the
    # generated C as a declared-never-defined extern (a dangling symbol).
    # Refuse with a clear diagnostic instead. The bracketed form is decided on
    # its arguments (`self_recursive_uninstantiable`), not on the name alone.
    if explicit:
        _rec = ggc.self_recursive_uninstantiable(gen, node.func)
        if _rec is not None:
            raise RuntimeError(
                f'cannot compile module: self recursive call to {_rec!r} will '
                f'cause an infinite loop')
    # A BARE call (`log(y)` inside an instantiation of `log`) has no bracket
    # to inspect. It is a self-recursion only when it resolves to the SAME
    # instantiation, or to none at all; `log(x.cast[.float32]())` inside
    # `log[.float64, 1]` names a different one and is an ordinary call. So
    # the name match is only remembered here, and the decision is taken
    # below, once the type arguments have been inferred.
    _bare_in_own_instance = False
    if not explicit:
        _cfn = getattr(gen, 'current_func_name', None)
        if _cfn and (g == _cfn or _cfn.startswith(g + '_')):
            _bare_in_own_instance = True
    source = gen._imported_generics.get(g)
    if not source:
        # A sibling generic of the instantiation this unit is compiling
        # (monomorphize.instantiate's `generic_paths`). Bare names included:
        # `_sibling_generic_paths` is only ever populated inside an isolated
        # instantiation TU, so in an ordinary module this lookup cannot fire
        # at all, and there a bare `g(x)` that cannot elaborate (a
        # non-generic overload of the same name, or a call whose deduced
        # parameters bind nothing) simply returns None below and the ordinary
        # call path keeps its meaning, exactly as it did before bare names
        # reached this lookup.
        source = (getattr(gen, '_sibling_generic_paths', None) or {}).get(g)
    if not source:
        return None
    # An instantiation the in-TU pre-pass ALREADY DEFINED in this translation
    # unit is lowered as an ordinary local function call, so this must decline
    # BEFORE it lowers a single argument (see the note below on why returning
    # None after lowering would double-emit). Deliberately keyed on
    # `(name, explicit type args)`, so it fires only where `elab_intu` proved
    # the same instantiation — a bare `generic(<literals>)` call the pre-pass
    # refused still takes the `.o` route unchanged.
    _intu_arg = getattr(gen, '_intu_func_args', None) or {}
    if explicit:
        _ix = node.func.index
        _el = _ix.elements if isinstance(_ix, gimple_ctypes.TupleExpr) else [_ix]
        _hit = _intu_arg.get((g, tuple(gen._type_expr_to_ann(e) for e in _el)))
        if _hit:
            return None
    elif _intu_arg.get((g, ())):
        return None
    # Lower args once; their C types drive inference (and the emitted call).
    # Append keyword-argument values after the positionals (they fill the
    # trailing params in order — e.g. `_async_execute[T](h, desired_worker_id=-1)`).
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    for _kn, _kexpr in (getattr(node, 'kwargs', None) or []):
        arg_pairs.append(gen.lower_expr(_kexpr))
    module_src = None
    type_args = None
    try:
        module_src = gen._generic_source_text(source)
        import elaborate
        el = elaborate.Elaborator(arch=gen._target_arch)
        # A generic being elaborated here MAY contain a nested async/
        # generator def (test_tracing.mojo's own real shape: `def
        # test_tracing[level, enabled](): async def test_tracing_add
        # [enabled, lhs](...): ...`). This used to be an unconditional
        # honest refusal — monomorphize.py's substitution is purely
        # TEXTUAL over the whole extracted template block, which has no
        # notion of nested-scope shadowing (a nested nested nested
        # bracket-param re-declaring an OUTER template's own bracket-
        # param name), and `instantiate()`'s `build()` only ever
        # compiled the .c side, silently discarding the required
        # coroutine translation unit. Both are now handled: `monomorphize
        # _source`'s `_shadowed_spans`/`_sub_outside_spans` exclude any
        # nested function's own re-declared bracket-parameter scope from
        # the outer substitution, and `instantiate()` compiles+CAS-
        # caches a SECOND (.cpp-compiled) object whenever `GimpleGen.
        # generated_cpp` is non-empty (see that method's own docstring),
        # threaded through elaborate.py's returned dict as `cpp_object`
        # and collected onto `self._link_objects`/`self._link_needs_cxx`
        # by `_emit_generic_instantiation`/`_ensure_generic_struct`
        # below — no refusal needed here anymore.
        if explicit:
            idx = node.func.index
            elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
            type_args = [gen._type_expr_to_ann(e) for e in elems]
            # The bracket arguments supplied BY NAME (`address_space=.SHARED`):
            # the parser keeps them parallel to the elements (`kw_names` on
            # the subscript), and flattening the elements to annotation text
            # alone loses which slot each named value belongs to — the
            # elaborator then bound `.SHARED` positionally to `alignment`
            # (2026-12-11, the `unsafe_stack_allocation` recursion). Thread
            # the names through so binding is by name.
            _kw_names = list(getattr(node.func, 'kw_names', None) or [])
            _kw_names = (_kw_names + [None] * len(elems))[:len(elems)]
            if not any(_kw_names):
                _kw_names = None
            # Only instantiate for CONCRETE type args. Inside a still-generic
            # body the args are unbound type parameters (U, Self.T, *Ts,
            # Self.Types[i]); "instantiating" those just substitutes symbol for
            # symbol and recurses without converging — the call must stay
            # generic and resolve when the OUTER generic is instantiated.
            # A comptime LIST-literal argument (`polynomial_evaluate[[1.0,
            # ...]]`, a VALUE parameter) is concrete too: `_is_concrete_type_arg`
            # reads its outer base as '' and declines it, which stubbed
            # `_exp_taylor`'s polynomial call to 0 in its isolated unit.
            if not all(gimple_exprtypes._is_concrete_type_arg(t, gen.struct_field_types)
                       or t.lstrip().startswith('[') for t in type_args):
                return None
            # A type arg can itself be a generic-struct instantiation
            # (e.g. `alloc[MoveOnly[Int]]`). elaborate.py's monomorphizer
            # only does textual substitution — it has no notion that
            # "MoveOnly[Int]" mangles to a real struct "MoveOnly_Int" — so
            # pre-elaborate+register any such nested struct HERE (where
            # self._imported_generic_structs / struct_field_types are
            # available) and substitute its mangled name in place of the
            # raw generic text before handing type_args to the elaborator.
            # (The isolated monomorphized alloc_MoveOnly_Int_ body still
            # can't resolve the bare name "MoveOnly_Int" either — it falls
            # back to int64_t/int64_t* internally — but that's ABI-harmless
            # for a pointer return: see the return-type override below,
            # which corrects the CALLER-side declared type using this
            # instance's own struct-aware _resolve_type.)
            orig_type_args = type_args
            new_type_args = []
            for ta in type_args:
                base = ta.split('[', 1)[0].strip()
                if '[' in ta and base in gen._imported_generic_structs:
                    # Strip EXACTLY ONE trailing `]` — the annotation's own
                    # closing bracket — not EVERY trailing one. `.rstrip(']')`
                    # tore `Variant[NicheableType, EmptyAndTrivial[0]]` (a
                    # `size_of[...]` type arg whose LAST argument is itself a
                    # nested type application) apart as
                    # `NicheableType, EmptyAndTrivial[0`, dropping the last
                    # argument's own bracket. The corrupted arg monomorphized
                    # into the Variant body as the unbalanced
                    # `_VariantStorageFor[NicheableType, EmptyAndTrivial[0]`,
                    # and the re-parse of the instantiated .mojo died with
                    # `Expected RBRACKET got KW('comptime')` at the following
                    # `comptime __del__is_trivial = ...` line, so EVERY niche-
                    # variant instantiation was refused (measured 2026-10-27
                    # on test/utils/test_variant.mojo's
                    # `test_variant_niche_optimization_size`: the three
                    # `size_of[Variant[...]]` sites, the last arg `EmptyAnd-
                    # Trivial[0]`/`[1]` in each). The same hazard
                    # stmts_shared._bracket_inner's docstring records for
                    # `dict[str, dict[str, tuple[str, int]]]`. `ta` here is
                    # always the balanced rendering `_type_expr_to_ann` built
                    # (`base[inner]`), so its final char is its own `]`; the
                    # guard keeps a malformed, unterminated arg degrading the
                    # way the old rstrip left it (unbalanced -> refused
                    # downstream), never worse.
                    inner = ta.split('[', 1)[1]
                    if inner.endswith(']'):
                        inner = inner[:-1]
                    sub_args = [a.strip() for a in gimple_ctypes._split_top_level_commas(inner)]
                    # _is_concrete_type_arg only inspects the OUTER base
                    # name — "DictEntry[Self.K, Self.V, Self.H]" (inside
                    # Dict's own still-generic methods) has a concrete
                    # outer base ("DictEntry") but unbound nested args, so
                    # check those recursively before attempting to
                    # elaborate; otherwise this would try (and fail, or
                    # worse, wrongly succeed) to monomorphize a struct
                    # against unbound Self.X placeholders.
                    if not all(gimple_exprtypes._is_concrete_type_arg(sa, gen.struct_field_types) for sa in sub_args):
                        new_type_args.append(ta)
                        continue
                    mangled = gen._ensure_generic_struct(base, sub_args)
                    new_type_args.append(mangled if mangled else ta)
                else:
                    new_type_args.append(ta)
            type_args = new_type_args
            # A `//` in the callee's bracket head: the explicit list names only
            # the parameters after it, and the ones before it are deduced from
            # the argument types (`bitcast[dtype, width](x)` binds `src_dtype`
            # and `src_width` from `x`). Complete the list here so the
            # elaborator sees one argument per parameter. A deduction that
            # cannot be bound declines the instantiation, as an unbound
            # argument always has.
            _tmpl_dd = elaborate.extract_fn_source(
                module_src, g, arg_count=len(arg_pairs))
            if _tmpl_dd and elaborate.deduced_param_count(_tmpl_dd):
                type_args = elaborate.complete_explicit_type_args(
                    _tmpl_dd, type_args, [ct for ct, _ in arg_pairs],
                    [_proven_arg_mojo_type(gen, a, ct)
                     for a, (ct, _) in zip(node.args, arg_pairs)])
                if type_args is None:
                    return None
                # The completion REWROTE the list (deduced prefix filled):
                # the supplied names no longer align with it positionally.
                _kw_names = None
            info = el.elaborate_generic_call(
                module_src, g, type_args, arg_count=len(arg_pairs),
                kw_names=_kw_names,
                origin_module=elaborate.declaring_module_name(gen, module_src),
                generic_paths=_generic_paths_with_module(gen, source, module_src),
                generic_struct_paths=_param_struct_paths(
                    gen, source, module_src, g, len(arg_pairs)))
            if info:
                gen._refine_generic_return_type(
                    info, module_src, g, type_args, len(node.args),
                    materialize=lambda _a: _materialize_return_struct_mentions(
                        gen, _a, source))
        else:
            # False-green guard (2026-10-21, measured in clean master's C):
            # INSIDE a still-generic definition-site method body, an argument
            # read from a field whose annotation names an UNBOUND TYPE
            # PARAMETER of the enclosing struct has ERASED to a plain scalar
            # (`int64_t`) — inference then binds the callee's type parameter
            # to that scalar (`next(self._inner)` in `_MapIterator.__next__`
            # -> `next[IteratorType := Int64]`), and the emitted call
            # (`next_12_IteratorType_5_Int64`) is a monomorphization of a
            # template whose parameter is trait-bounded (Iterator) by a type
            # that does not conform — nothing that compiles can define it,
            # and the -fsyntax-only gate cannot see that. 4 such calls in
            # std/iter alone. Refuse, so the transactional fallback in
            # module_gen's struct-method loop drops THIS method to
            # prototype-only instead of emitting the guaranteed-undefined
            # call. Only fires where `gen._current_struct_type_params` is
            # non-None (the loop sets it around `_gen_struct_method` and
            # restores it after), so free functions / closures / the
            # instantiating TU elaborate exactly as before.
            #
            # The CONTAINER DISCRIMINATOR below is load-bearing, measured:
            # the first cut refused on the erased-field argument alone and
            # broke `StridedRange._unsigned_count` — its `ceildiv(
            # self.end - self.start, self.step)` arguments are the same
            # erased `Scalar[Self.dtype]` fields, but `ceildiv[T:
            # CeilDivable](numerator: T, denominator: T) -> T` has no
            # type-member access on `T`, so `ceildiv[Int64]` is a REAL
            # scalar monomorphization, defined by other TUs (measured:
            # bench_heap_parallel / test_math / _swisstable all define
            # `ceildiv_1_T_5_Int64`), and the Part 1 tree emitted exactly
            # this body and linked it. The discriminator: the guard fires
            # only when the callee's own template treats its type parameter
            # as a CONTAINER — a `<param>.Element` / `.IteratorType` /
            # `.IteratorOwnedType` type-member access in its signature or
            # body (`next[IteratorType: Iterator] -> IteratorType.Element`
            # matches; `ceildiv` does not).
            _tp = getattr(gen, '_current_struct_type_params', None)
            if _tp:
                for _a, (_ct, _v) in zip(node.args, arg_pairs):
                    if not (isinstance(_a, gimple_ctypes.MemberExpr)
                            and isinstance(_a.obj, gimple_ctypes.IdentExpr)
                            and _a.obj.name == 'self'):
                        continue
                    _sn = getattr(gen, '_current_struct_name', None)
                    _ann = (getattr(gen, '_field_annotations', None) or {}).get(
                        f"{_sn}.{_a.member}") if _sn else None
                    _mentions_tp = False
                    if _ann:
                        for p in _tp:
                            if gimple_ctypes.word_starts(_ann, p):
                                _mentions_tp = True
                                break
                    if not _mentions_tp:
                        continue
                    try:
                        _tmpl = elaborate.extract_fn_source(
                            module_src, g, arg_count=len(arg_pairs))
                    except Exception:
                        _tmpl = None
                    if not _tmpl:
                        continue
                    _container = False
                    for _p in elaborate.type_param_names(_tmpl):
                        if _type_param_member_mentioned(
                                _tmpl, _p,
                                ['Element', 'IteratorType', 'IteratorOwnedType']):
                            _container = True
                            break
                    if not _container:
                        continue
                    raise RuntimeError(
                        "cannot compile module: `{}(...)` in function "
                        "`{}` is called with a field whose annotation "
                        "(`{}`) names an unbound type parameter of the "
                        "enclosing struct — the field erases to a plain "
                        "scalar here, so the type argument inferred from it "
                        "is a placeholder, and the callee's own template "
                        "treats that parameter as a container — no "
                        "monomorphization of the callee can be defined "
                        "(measured: std/iter's `next_12_IteratorType_5_"
                        "Int64`, 1 declaration, 0 definitions); the "
                        "definition-site body cannot be emitted".format(
                            g, gen.current_func_name, _ann))
            info = el.elaborate_generic_call_inferred(
                module_src, g, [ct for ct, _ in arg_pairs],
                origin_module=elaborate.declaring_module_name(gen, module_src),
                arg_mojo_types=[_inferred_arg_mojo_type(gen, a, ct)
                                for a, (ct, _) in zip(node.args, arg_pairs)],
                generic_paths=_generic_paths_with_module(
                    gen, source, module_src),
                generic_struct_paths=_param_struct_paths(
                    gen, source, module_src, g, len(node.args)))
    except RuntimeError:
        # The nested-async-in-a-generic guard above raises RuntimeError
        # deliberately — an honest refusal, not a "try something else"
        # signal — so it must propagate, not be swallowed into the
        # silent `info = None` fallback the broad `except Exception`
        # below exists for (genuinely transient/inapplicable
        # elaboration failures elsewhere, e.g. a generic this
        # elaborator just can't handle yet).
        raise
    except Exception as _elab_e:
        # A `ConformanceError` from `check_bounds` is a real diagnostic
        # (`where` clause / trait bound violated by the call's type args),
        # not a transient elaboration failure — it must surface, not fall
        # through to the silent stub path (modular:
        # `error: invalid call to '<fn>': violated constraint`).
        if 'Conformance' in type(_elab_e).__name__:
            _cfn = getattr(gen, '_current_filename', '') or ''
            _cln = getattr(node, 'line', 0) or 0
            _clc = getattr(node, 'col', 0) or 0
            _cat = f'{_cfn}:{_cln}:{_clc}: ' if _cfn else f'{_cln}:{_clc}: '
            raise RuntimeError(_violated_constraint_diagnostic(
                _cat, g, type(_elab_e).__name__, str(_elab_e)))
        gimple_ctypes._debug_note('generic call elaboration failed')
        info = None
    if _bare_in_own_instance and (
            not info or info['symbol'] == getattr(gen, 'current_func_name', None)):
        # No instantiation to call (the call would reach the generated C as
        # a declared-never-defined extern), or the one being compiled.
        raise RuntimeError(
            f'cannot compile module: self recursive call to {g!r} will '
            f'cause an infinite loop')
    if not info:
        # An EXPLICIT bracket that supplies fewer CONCRETE arguments than the
        # callee's non-defaulted comptime parameters is a program error, not
        # an elaboration gap. `bind_type_args` declines it, and declining here
        # lets the call fall through `_lower_call`'s stub path, which emits 0
        # at exit 0 — a silent wrong answer (measured 2026-11-16:
        # `param_fn[2](1)` with `def param_fn[x: Int, y: Int]` built and
        # printed 0). The interpreter already names the mistake
        # (`myinterpreter._raise_unbound_comptime_error`: "failed to infer
        # parameter 'y' of 'param_fn'"); `test_interp_oracle.py`'s premise is
        # that the two engines agree, so this path renders the same words as a
        # user diagnostic. The check runs only when elaboration DECLINED and
        # the type args were all concrete, so a still-generic body
        # (`Self.T`, `U`) keeps declining exactly as before. `type_args` is
        # only assigned INSIDE the try (the explicit arm), so a failure before
        # its assignment keeps master's plain decline — the None init above
        # makes the guard total instead of raising UnboundLocalError.
        if explicit and module_src and type_args is not None:
            import elaborate  # the try above may have failed before its own import
            try:
                _tmpl = elaborate.extract_fn_source(
                    module_src, g, arg_count=len(arg_pairs))
            except Exception:
                _tmpl = None
            _unbound = (elaborate.unbound_type_parameter(_tmpl, type_args)
                        if _tmpl else None)
            if _unbound and not elaborate.unbound_param_is_inferable(_tmpl, _unbound):
                _cfn = getattr(gen, '_current_filename', '') or ''
                _cln = getattr(node, 'line', 0) or 0
                _clc = getattr(node, 'col', 0) or 0
                _cat = f'{_cfn}:{_cln}:{_clc}: ' if _cfn else f'{_cln}:{_clc}: '
                raise RuntimeError(
                    f"{_cat}error: failed to infer parameter "
                    f"'{_unbound}' of '{g}'")
        return None
    # Which boxed (`int64_t`-erased) arguments this call PROVED are Spans:
    # `_coerce_span_args` may only cast those back to `Span *` (see its own
    # note). Computed from the call's own syntax, so an explicit-type-args
    # call to a Span-taking generic keeps the old ABI and its old diagnostic.
    _span_proofs = [
        gimple_ctypes.TypeLattice.is_word(ct) and _proven_span_arg_mojo_type(gen, a) is not None
        for a, (ct, _v) in zip(node.args, arg_pairs)
    ]
    _arg_mojo_types = [_proven_arg_mojo_type(gen, _a, _ct)
                       for _a, (_ct, _v) in zip(node.args, arg_pairs)]
    return gen._emit_generic_instantiation(info, arg_pairs,
                                           span_proofs=_span_proofs,
                                           arg_mojo_types=_arg_mojo_types)




def _register_generic_structs_named(gen, source_path: str | None, names) -> None:
    """Register, in `_imported_generic_structs`, each of `names` that `source_path`
    defines as a `struct NAME[...]` template.

    Why this is needed, and why it is narrow. A module that imports the generic
    FUNCTION `empty` from `std.iter` gets `empty` in `_imported_generics`, but
    not the generic STRUCT `empty` returns: `_Empty` is named by
    `empty`'s return annotation, never by the importing module's own
    `from std.iter import …` line, and registration so far only ever reads
    those lines. So `_materialize_generic_struct_mentions` — which materializes
    `Base[Args]` mentions of a RETURN annotation — had nothing to materialize,
    `_Empty[T]` erased to `int64_t`, and `var it = empty[Int]()` typed the
    iterator as a boxed integer, leaving `next(it)` with no receiver type (see
    `mojo/backend_gimple/emit_calls.py::_lower_call`'s refusal).

    Narrow on purpose: only the base names actually MENTIONED in a return
    annotation this compile is refining are registered, never every generic
    struct the module happens to define, so this cannot turn a module full of
    never-called templates into materialization work. Each registration is
    skipped when the name is already known or is already a real struct in this
    compile, matching `_register_imported_generic_structs`'s own guards."""
    if not source_path:
        return
    todo = [n for n in names
            if n and n not in gen._imported_generic_structs
            and n not in gen.struct_field_types]
    if not todo:
        return
    try:
        text = open(source_path).read()
    except OSError:
        return
    for n in todo:
        if gimple_ctypes.source_declares(text, ['struct'], n, '[:'):
            gen._imported_generic_structs.setdefault(n, source_path)


def _materialize_return_struct_mentions(gen, ann: str, source_path: str | None) -> str:
    """`ann` with every generic-struct instantiation it mentions realized, for a
    RETURN annotation of a generic defined in `source_path`.

    Identifies the base names first so they can be registered (see
    `_register_generic_structs_named`), then defers to the shared
    materializer — so an annotation that names an elaborable struct gets the
    exact same treatment a FIELD annotation of the same text already gets, and
    one that names nothing new comes back byte-identical."""
    if '[' not in ann:
        return ann
    bases = [m.group(1) for m in gimple_ctypes.re.finditer(r'\b([A-Za-z_]\w*)\s*\[', ann)]
    _register_generic_structs_named(gen, source_path, bases)
    return _materialize_generic_struct_mentions(gen, ann)


def _materialize_generic_struct_mentions(gen, ann: str) -> str:
    """`ann` with every generic-struct INSTANTIATION it mentions (`Base[A]`)
    replaced by the concrete mangled struct name, materializing each one as a
    side effect (so its typedef, layout and methods exist in this compile).

    Innermost-first, and each replacement re-scanned, so a nested
    instantiation is resolved before the one containing it (`Outer[
    Inner[int64_t]]` → `Inner_int64_t` → `Outer_Inner_int64_t_`). A mention
    is left exactly as written — no exception, no refusal — when the base is
    not an elaborable generic struct, when a type argument is not concrete,
    or when elaboration fails; `_resolve_type` then gets its ordinary
    `_mojo_type` answer for that mention, which is the correct outcome for
    every base it declines (List/Dict/Optional/Pointer and friends, which
    `_mojo_type` does know) and the pre-existing boxed one for anything else.
    """
    _out = ann
    # Bounded by the annotation's own bracket depth: every round that changes
    # `_out` removes at least one bracket pair, so this cannot spin.
    for _ in range(8):
        _hit = None
        for _m in re.finditer(r'\b([A-Za-z_]\w*)\s*\[', _out):
            _base = _m.group(1)
            if _base not in gen._imported_generic_structs:
                continue
            # A base this codegen models as an ERASED value everywhere
            # (`Pointer`, `Optional`, and the scalar-erased `SIMD`/`Scalar`
            # builtins) is never materialized as a real struct here: every
            # other site reads the erased form, so a struct would disagree
            # with them. `gimple_ctypes.NEVER_MATERIALIZED_STRUCTS` is the one
            # table, shared with `elab_intu`'s in-TU route (which has always
            # declined these) and with `_ensure_generic_struct`, because the
            # routes must decline the same bases.
            if _base in gimple_ctypes.NEVER_MATERIALIZED_STRUCTS:
                continue
            _close = gimple_exprtypes._matching_bracket(_out, _m.end() - 1)
            if _close is None:
                continue
            # Innermost wins: a shorter bracket span cannot contain another.
            if _hit is None or (_close - _m.start()) < (_hit[1] - _hit[0].start()):
                _hit = (_m, _close)
        if _hit is None:
            return _out
        _m, _close = _hit
        _base = _m.group(1)
        _inner = _out[_m.end():_close].strip()
        # Empty pieces dropped (a trailing comma, as a substituted
        # annotation can carry): the parser accepts that spelling, and an
        # empty "argument" must not fail the concreteness gate below and
        # leave the mention unmaterialized -- the twin of elab_intu's
        # `_mentions` filter.
        _args = [a.strip() for a in gimple_ctypes._split_top_level_commas(_inner)
                 if a.strip()] \
            if _inner else []
        if not _args or not all(gimple_exprtypes._is_concrete_type_arg(a, gen.struct_field_types)
                                for a in _args):
            return _out
        _mangled = _ensure_generic_struct(gen, _base, _args)
        if not _mangled:
            return _out
        _out = _out[:_m.start()] + _mangled + _out[_close + 1:]
    return _out


def _generic_struct_field_types(gen, info: dict) -> dict:
    """field -> ctype for a monomorphized generic struct, resolved through THIS
    compile's own struct registry.

    `info['fields']` is the stateless reduction: `_mojo_type` of each field's
    Mojo annotation, with no access to `gen.struct_field_types`. That is
    correct for every scalar and built-in container annotation, and silently
    WRONG for one shape: a field whose type is another generic struct's
    instantiation. `_mojo_type` does not know that `Inner_int64_t` is a
    struct, so it answers `int64_t` and the field is boxed — which is how
    stdlib's `_PeekableIterator[InnerIterator]`'s `var _inner:
    Self.InnerIterator` ended up an integer, and how `next(self._inner)` /
    `next(it)` then had no receiver type to dispatch the iterator protocol
    through (`the user-iterator next() bug (db724c4d6)`).

    So: materialize the instantiation to its mangled name, then resolve with
    `gen._resolve_type`, which is the one resolver that consults
    `struct_field_types`. Every field whose annotation names no elaborable
    instantiation keeps `_mojo_type`'s answer byte for byte, so this is
    additive — the only fields that can change are the ones that were wrong.
    """
    _out = {f: ct for f, ct in info['fields']}
    for _fname, _kind, _idx, _ann in (info.get('anns') or []):
        if _kind != 'field' or _fname not in _out:
            continue
        if not isinstance(_ann, str) or '[' not in _ann:
            continue
        _resolved = _materialize_generic_struct_mentions(gen, _ann.strip())
        if _resolved != _ann.strip():
            _out[_fname] = gen._resolve_type(_resolved)
    return _out


def _ensure_generic_struct(gen, base_name: str, type_args: list) -> str | None:
    """Elaborate+register `base_name[type_args]` (idempotent) via
    elaborate.Elaborator.elaborate_generic_struct: materialize the concrete
    monomorphized struct (register its layout + typedef, declare its
    methods, record its object on the link line). Returns the mangled
    struct name, or None if base_name isn't a known imported generic
    struct or elaboration fails.

    Factored out of _elaborate_generic_struct_call so a nested generic
    struct used as a TYPE ARGUMENT to another generic (e.g. `alloc[
    MoveOnly[Int]]`) can also be resolved to a real struct, not just one
    used at a direct `Struct[Args](...)` construction call site."""
    # An instantiation the in-TU pre-pass ALREADY DEFINED in this translation
    # unit (`elab_intu`) needs no extern and no CAS object. Emitting either
    # beside the real definition is exactly `error: conflicting types for
    # '<name>'` — a definition with this codegen's real parameter types next
    # to a declaration with the elaborator's erased ones — which is the
    # regression that made the first in-TU attempt be reverted
    # (the user-iterator next() bug (doc deleted in db724c4d6)).
    # Keyed on `(base, args)` and NOT on "is this name already a struct here":
    # the second test would also fire for a struct this module defines itself,
    # which is a different situation with a different (unrelated) answer.
    _intu = getattr(gen, '_intu_struct_args', None) or {}
    _known = _intu.get((base_name, tuple(type_args)))
    if _known:
        return _known
    # The scalar-erased builtin type constructors are never structs: every
    # route that reads `SIMD[dtype, N]` / `Scalar[dtype]` reads ONE C scalar
    # of the element dtype (`gimple_ctypes._DTYPE_CTYPE`), so an instance built
    # here would disagree with the annotation resolver, the constructor arm
    # and the method arms alike. It cannot even compile: EVERY dtype's
    # instance resolves its `-> Self` returns to `int64_t`, so `__floor__`'s
    # `__builtin_floor` result lands in an integer and gcc reports "invalid
    # conversion in gimple call" (`gimple_ctypes.ERASED_SCALAR_STRUCTS`).
    # Decline BEFORE the elaborator: attempting it is exactly the gcc failure
    # whose stderr made a stdlib dylib skip std/simd.mojo and failed the
    # casesgen build drivers. `_elaborate_generic_struct_call` then returns
    # None and `_lower_call` takes the scalar constructor arm.
    #
    # Deliberately the SCALAR half of `NEVER_MATERIALIZED_STRUCTS`: the
    # pointer/optional family already declines in the annotation and in-TU
    # routes, and its remaining ctor-path behaviour is left exactly as it was
    # (a separate question, not this refusal's).
    if base_name in gimple_ctypes.ERASED_SCALAR_STRUCTS:
        return None
    # A struct whose signature came from a precompiled `.mojoc` artifact has
    # no source template to elaborate, but its stored bracket-parameter bound
    # is still a constraint the instantiation must satisfy. Check it here,
    # where a source-defined struct's own bound check would have run, and
    # refuse with the ordinary diagnostic rather than fall through to the
    # plain-constructor path (which is what made the modular
    # `import_mojoc_conformance_error` import succeed silently).
    _mojoc = getattr(gen, '_mojoc_structs', None) or {}
    _mojoc_rec = _mojoc.get(base_name)
    if _mojoc_rec is not None:
        if _mojoc_rec.get('kind') == 'struct':
            import mojo.middle.mojoc_conformance as _mojoc_conf
            _diag = _mojoc_conf.conformance_diagnostic(
                _mojoc_rec, [str(t) for t in type_args],
                getattr(gen, '_source_text', '') or '', _mojoc)
            if _diag:
                raise RuntimeError(_diag)
        # No template to monomorphize: the artifact carries a signature, not
        # a body. Conforming instantiations fall through unchanged.
        return None
    source = gen._imported_generic_structs.get(base_name)
    if not source:
        return None
    # Only instantiate for CONCRETE type args (mirrors the same guard
    # _elaborate_generic_call already has). Inside a still-generic body
    # a type arg can be an unbound placeholder (`Self.size`, `Self.K`,
    # a lone type param) — e.g. `StaticTuple[Self.size](...)` called from
    # StaticTuple's OWN generic methods, or `alloc[DictEntry[Self.K,
    # Self.V, Self.H]]` from Dict's own methods. Monomorphizing against
    # an unbound placeholder textually "succeeds" but produces a bogus,
    # inconsistently-mangled struct/symbol that collides with the real
    # compiled definition ("conflicting types") — confirmed regression
    # once _imported_generic_structs started actually being populated.
    if not all(gimple_exprtypes._is_concrete_type_arg(ta, gen.struct_field_types) for ta in type_args):
        return None
    try:
        module_src = gen._generic_source_text(source)
        import elaborate
        info = elaborate.Elaborator(arch=gen._target_arch).elaborate_generic_struct(module_src, base_name, type_args)
    except Exception as e:
        # `None` here means "not a generic struct I can elaborate", and the
        # call site reads it as exactly that: it falls through to the plain
        # struct-constructor path and lowers `Struct[Args](...)` against the
        # RAW TEMPLATE, whose type parameters are unbound and so typed
        # `int64_t`. The obvious fix — raise instead of swallowing — was
        # measured and it is wrong. Over the stdlib's own `std/` subtree (252
        # files, 2026-10-02) it takes six currently-compiling files to a hard
        # failure, among them `List[String]` in std/os/os.mojo and
        # `Array[Int, 3]` in std/python/_cpython.mojo: the elaborator's bound
        # check rejects types that genuinely conform. So the fall-through
        # stays, and what changed is what happens to the RESULT.
        #
        # The reason is recorded on the generator, which is what makes the
        # module that comes out of here UNCACHEABLE
        # (`build_stdlib_dylib.compile_module_to_c_cached`): one swallowed
        # failure used to write a wrong module into the content-addressed
        # store under the current compiler fingerprint, so every later run
        # replayed the wrong artifact and the failure outlived the condition
        # that caused it. `test/iter/test_ref_iteration.mojo` is the instance
        # that reached a gate: with the elaboration unavailable,
        # `for ref x in list` binds `x` to `int64_t` instead of
        # `MoveOnlyInt *` and `x.value += 1` becomes gcc's `request for
        # member 'value' in something not a structure or union`.
        #
        # The recorded reason is the whole point of keeping it: the elaborator
        # raises `ConformanceError` on purpose (a deliberate compile error)
        # and everything else it raises comes from the nested `gcc -c` over
        # the monomorphized template, whose stderr
        # `monomorphize.instantiate` now carries into the exception. Without
        # that, the failure had to be inferred from a gcc error three stages
        # downstream.
        #
        # EXCEPTION: a compile-time diagnostic produced while compiling the
        # instantiated body (provably-false `comptime assert` / `constrained`)
        # is a real user diagnostic, not an elaboration-capability failure.
        # Swallowing it accepts invalid instantiations silently
        # (comptime validation diagnostics). Re-raise those so
        # the diagnostic surfaces at the instantiation site.
        _emsg = str(e)
        if isinstance(e, RuntimeError) and (
                'constraint failed' in _emsg
                or 'comptime assertion failed' in _emsg
                or ('function instantiation failed' in _emsg
                    and 'struct alignment must be a positive power of 2' in _emsg)
                or ('function instantiation failed' in _emsg
                    and 'use of unknown declaration' in _emsg
                    and '@align' in _emsg)
                or _is_downcast_witness(e)):
            raise
        # A `where` clause of the struct that is provably false for these type
        # args is a real diagnostic (modular: `error: violated constraint`),
        # not an elaboration-capability failure. Only this subclass surfaces:
        # the bound check's other ConformanceErrors are the false positives the
        # fall-through above exists for.
        import elaborate as _elab_mod
        if isinstance(e, _elab_mod.WhereConformanceError):
            raise _elab_mod.where_violation_error('instantiation', base_name, e)
        gen._generic_struct_elaboration_failures.append(
            f"{base_name}[{', '.join(type_args)}] from {source}: "
            f"{type(e).__name__}: {e}")
        gimple_ctypes._debug_note('generic struct elaboration failed')
        info = None
    return _register_generic_struct(gen, base_name, info, type_args)


def _elaborate_generic_struct_call(gen, node: gimple_ctypes.CallExpr):
    """Elaborate Struct[TypeArgs](args) — or bare `Struct(args)`, whose type
    args the constructor's own annotations supply. Materialize the concrete
    monomorphized struct (register its layout + typedef, declare its methods,
    record its object on the link line), then lower the call as a
    constructor."""
    if isinstance(node.func, gimple_ctypes.SubscriptExpr):
        g = node.func.obj.name
        idx = node.func.index
        elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
        type_args = [gen._type_expr_to_ann(e) for e in elems]
        name = gen._ensure_generic_struct(g, type_args)
    elif isinstance(node.func, gimple_ctypes.IdentExpr):
        g = node.func.name
        if g not in gen._imported_generic_structs:
            return None
        source = gen._imported_generic_structs.get(g)
        try:
            module_src = gen._generic_source_text(source)
            import elaborate
            info = elaborate.Elaborator(arch=gen._target_arch).elaborate_generic_struct_inferred(
                module_src, g, [ct for ct, _ in
                                ([gen.lower_expr(a) for a in node.args]
                                 + [gen.lower_expr(k) for _, k in
                                    (getattr(node, 'kwargs', None) or [])])])
        except Exception as e:
            # A compile-time diagnostic (provably-false comptime assert /
            # constrained) from compiling the instantiated body is a real user
            # diagnostic — re-raise it instead of silently accepting an invalid
            # instantiation (comptime validation diagnostics).
            _emsg = str(e)
            if isinstance(e, RuntimeError) and (
                    'constraint failed' in _emsg
                    or 'comptime assertion failed' in _emsg
                    or ('function instantiation failed' in _emsg
                        and 'struct alignment must be a positive power of 2' in _emsg)
                    or ('function instantiation failed' in _emsg
                        and 'use of unknown declaration' in _emsg
                        and '@align' in _emsg)
                    or _is_downcast_witness(e)):
                raise
            gimple_ctypes._debug_note('inferred generic struct elaboration failed')
            info = None
        name = _register_generic_struct(gen, g, info) if info else None
    else:
        return None
    if not name:
        return None
    return gen._lower_struct_constructor(name, node.args, node.kwargs)


def _is_downcast_witness(e):
    """The `rebind[downcast[T, Trait]]` witness diagnostic (see
    elaborate.is_downcast_witness_diagnostic): re-raised at the instantiation
    site, never swallowed as an elaboration-capability failure."""
    import elaborate
    return elaborate.is_downcast_witness_diagnostic(e)


def _register_generic_struct(gen, base_name, info, type_args=None):
    """The registration half of `_ensure_generic_struct`, split out so the
    INFERRED constructor path (`Struct(...)` with no bracket arguments) can
    reuse it verbatim rather than re-implementing the layout/method/link-line
    bookkeeping. `_ensure_generic_struct` is now the `Base[Args](...)` spelling
    of exactly this, plus the template lookup and the concrete-type-argument
    guard.

    `type_args` is the concrete argument list when the caller knows it, and is
    recorded for the erased fat-pointer family only
    (`gen._erased_struct_instances`), which is the map a receiver cast reads to
    dispatch an erased `Span *` to a materialized instance's method."""
    if not info:
        return None
    name = info['name']
    # Whether THIS call is the one that registers the instance. A name already
    # in `struct_field_types` at entry was registered either by an earlier
    # object-route call in this TU (which already appended the object below)
    # or by the in-TU route (`_register_generic_structs_named` / a spliced
    # elaborated struct), whose bodies THIS TU emits itself. In the latter
    # case appending `info['object']` links a second, strong definition of
    # every method the TU already defines -- measured: `Node[String]` nested
    # in an in-TU-elaborated `LinkedList[String]` elaborated once through
    # `monomorphize.instantiate` as well, and `fire.py build` died with five
    # `duplicate symbol '_Node_1_T_6_String_*'` errors (inst `.o` vs client
    # `.o`). (`Node[Int]` linked only because the two routes spell the type
    # argument differently -- `T_3_Int` in-TU vs `T_5_Int64` in the object --
    # so the duplicate definitions never shared a name.) The appends below
    # therefore happen only on the registering call.
    _already_registered = name in gen.struct_field_types
    # Which family this base belongs to, needed BOTH inside the registration
    # block below (the narrowed refusal) and after it (the erased-instance
    # record), so it is computed once here rather than only on the first
    # registration of an instance — a second `_ensure_generic_struct` call for
    # the same name skips the block entirely.
    _erased = _as_str(base_name) in gimple_ctypes.ERASED_SPAN_STRUCTS
    if name not in gen.struct_field_types:
        # A method's C symbol is what the TU DEFINED, read back with `nm`
        # (`elaborate._defined_symbols`), and not a name composed here. That
        # is the whole reason this function consults the object at all: an
        # overloaded method is suffixed by a hash of its REAL C parameter
        # types, and this module's view of those is the erased one — so
        # `_mojo_type('*Ts')` and `_mojo_type('Some[def[T:Writer](mutT)]')`
        # are both `int64_t` and the two `FormatStruct[T, o].fields` overloads
        # are INDISTINGUISHABLE here while the TU named them `_fields_6ca16d`
        # and `_fields_93095a`. Composing a name locally cannot be right; the
        # object already knows. Measured on the two shapes that disagree:
        #
        #   struct MoveOnly[T] (4 distinct method names)
        #     the real TU: MoveOnly_Int___eq__  __hash__  __init__  write_to
        #     before this: MoveOnly_Int64_MoveOnly_Int64_*   (the TU's module
        #                 name was `mangled`, so it prefixed its own name)
        #
        #   struct _Empty[T] (`__iter__` overloaded, so suffixed)
        #     the real TU: _Empty_Int___iter___0120be / _0120be_2 / ___next__
        #
        # A method the TU defines under exactly ONE name registers under that
        # name — which is the name `_struct_method_csym(name, m, '')` composes
        # for a struct with no module identity, so `func_return_types` lookup
        # at the call site and the object's definition agree. A method the TU
        # defines under SEVERAL names registers each of them separately and
        # registers NO unsuffixed name, because there is none: a caller that
        # cannot compute a signature hash then finds nothing to dispatch to,
        # which is the honest state, instead of dispatching to a symbol
        # nothing defines.
        #
        # When `symbols` is unavailable (a re-entrant instantiation contributed
        # no object, or `nm` was unavailable), fall back to composing the
        # bare name — the pre-existing behavior, kept so a cycle does not
        # regress into declining the struct entirely.
        # Methods the instance built as traps (their `comptime assert` is false for it):
        # calling one is the compile error, so `_emit_call` raises it.
        _callee_asserts = getattr(gen, '_callee_deferred_asserts', None) or {}
        _callee_asserts.update(info.get('deferred_asserts') or {})
        gen._callee_deferred_asserts = _callee_asserts
        _syms = set(info.get('symbols') or ())
        # `nm` on Mach-O prints C symbols with the object format's own leading
        # underscore (`_Empty_Int___next__` for the C name
        # `Empty_Int___next__`); ELF prints the bare name. Strip exactly one
        # leading underscore from any symbol that still matches this struct's
        # own prefix afterwards, so the key is the C name on both platforms.
        # Anything that does not still match the prefix after stripping is not
        # this struct's and is dropped.
        _prefix = name + '_'
        _norm: set = set()
        for _s in _syms:
            if _s.startswith('_') and _s[1:].startswith(_prefix):
                _norm.add(_s[1:])
            elif _s.startswith(_prefix):
                _norm.add(_s)
        # An AMBIGUOUS method name still disqualifies the whole struct, and
        # reading the symbols has not changed that — it has made the reason
        # sharper. Two overloads of one source name are two C symbols, and
        # this module's caller composes only the UNSUFFIXED name
        # (`_struct_method_csym(name, m, '')`), which the object does not
        # define for an overloaded method; registering the struct anyway would
        # leave every one of its call sites with no declaration to bind to and
        # a `func_return_types` entry that resolves to the wrong arity —
        # measured: registering `FormatStruct[String, MutOrigin]` anyway
        # produced `error: too many arguments to function
        # 'FormatStruct_Int64_MutOrigin_params'; expected 2, have 3` at
        # test/format/test_utils.mojo:159, because `params(*args)`'s erased
        # parameter list is one slot wide while the call passes two. The
        # erasure is what makes the overloads look identical and it is the
        # same erasure that destroys the function `overload_suffix_for` is
        # computed from, so this cannot be resolved by composing harder — it
        # needs the CALLER's real argument types, which is the in-TU route
        # (see bug:CODEGEN_imported_generic_never_elaborated_calls_nothing_
        # defines.md).
        _ambiguous: set = set()
        for mname, _ret, _ps in info['methods']:
            if len([s for s in _norm
                    if s == f"{name}_{mname}" or s.startswith(f"{name}_{mname}_")]) > 1:
                _ambiguous.add(mname)
        _seen_names: dict = {}
        for _mn, _r, _p in info['methods']:
            _seen_names[_mn] = _seen_names.get(_mn, 0) + 1
        # The all-or-nothing duplicate-name refusal, with ONE family exempt:
        # the erased fat-pointer structs (`Span`/`ImmSpan`/`MutSpan`/
        # `StringSlice`, `gimple_ctypes.ERASED_SPAN_STRUCTS`). Their instance
        # type is erased to `Span *` everywhere, so a registered method whose
        # receiver is that pointer is ABI-correct — which is what makes the
        # `Span` runtime methods usable at all (part 5 of
        # The unimported prelude `sort` work: `as_ref`, `unsafe_get`,
        # `unsafe_swap_elements`, `unsafe_ptr` each occur ONCE, while
        # `__init__`/`__getitem__`/`__iter__`/... are overloaded and stay
        # unregistered below, exactly as the refusal would have left them).
        # Every other base keeps the refusal byte for byte: registering an
        # overloaded name there is what produced the measured
        # `too many arguments to function 'FormatStruct_..._params'`.
        if (_ambiguous or any(c > 1 for c in _seen_names.values())) and not _erased:
            return None
        _registered: dict = {}
        for mname, ret, ps in info['methods']:
            _base = f"{name}_{mname}"
            if _erased and (_seen_names.get(mname, 0) > 1 or mname in _ambiguous):
                # An overloaded method's instance symbol cannot be chosen from
                # this module's erased view (that is the whole reason for the
                # refusal above), so it is NOT registered: a call site that
                # composes the unsuffixed name then finds nothing, which is the
                # honest state, rather than dispatching to the wrong arity.
                #
                # ONE exception, and it is the one the CONSTRUCTOR path needs:
                # `__new__` is composed unsuffixed by every `Span(...)`
                # construction, and an erased struct's object defines exactly
                # ONE such symbol even when the source overloads it (measured on
                # std's `Span`: one `…___new`). Registering it when — and only
                # when — the object's own symbol set has a single match keeps
                # the no-guess rule: two symbols stay unregistered.
                _new_cands = sorted(s for s in _norm
                                    if s == _base or s.startswith(_base + '_'))
                if mname != '__new__' or len(_new_cands) != 1:
                    continue
            _cands = sorted(s for s in _norm
                            if s == _base or s.startswith(_base + '_'))
            if not _cands:
                _cands = [_base] if not _syms else []
            for _csym in _cands:
                if _csym in _registered:
                    continue
                _registered[_csym] = (ret, ps)
        # Register the layout; the struct-typedef section emits the typedef.
        # A struct with NO FIELDS registers exactly like any other, with an
        # empty layout: `struct _Empty[T]` (std/iter) has no fields at all,
        # and refusing it on that ground alone is what kept
        # `var it = empty[Int]()` typed as a boxed `int64_t` — the caller got
        # `None` from here, had no `_Empty_Int` name to resolve, and `next(it)`
        # had no receiver type to dispatch on. Field-count is not a soundness
        # property here; the symbol check above is the one that decides
        # whether the declarations are real.
        gen.struct_field_types[name] = _generic_struct_field_types(gen, info)
        for _csym, (_ret, _ps) in _registered.items():
            gen.func_return_types[_csym] = _ret
            gen.func_param_types[_csym] = [f"{name} *"] + list(_ps)
            decl = (f"extern {_ret} {_csym} "
                    f"({', '.join([name + ' *'] + list(_ps)) or 'void'});")
            if decl not in gen._elaborated_externs:
                gen._elaborated_externs.append(decl)
    if (_erased and type_args is not None):
        # The erased-receiver dispatch table: `(base, args) -> instance cname`.
        # A `Span[T, o]` PARAMETER stays the builtin `Span *` (the ABI every
        # call site already uses), so the only way a method call on it can
        # reach the materialized body is this record — see part 5's steps 4-6.
        _ei = getattr(gen, '_erased_struct_instances', None)
        if _ei is None:
            _ei = {}
            gen._erased_struct_instances = _ei
        _ei.setdefault((_as_str(base_name), tuple(str(a) for a in type_args)), name)
    if not _already_registered:
        if info['object'] not in gen._link_objects:
            gen._link_objects.append(info['object'])
        # The objects this instance's own methods call (a struct method that
        # materialized another generic struct): its `.o` only declares them.
        # Without this the Span instance materialized for a `Span *` parameter
        # never reached the top-level link line — measured as 0 Span symbols
        # defined with three undefined.
        for _nobj in info.get('nested_objects') or ():
            if _nobj and _nobj not in gen._link_objects:
                gen._link_objects.append(_nobj)
                if str(_nobj).endswith('.cpp.o'):
                    gen._link_needs_cxx = True
        cpp_obj = info.get('cpp_object')
        if cpp_obj is not None and cpp_obj not in gen._link_objects:
            gen._link_objects.append(cpp_obj)
            gen._link_needs_cxx = True
    return name


# Sub-word scalar element C types and their sizes, for the packed
# List -> Span conversion below. An element whose C type is not listed
# here (a pointer-carried struct, an 8-byte scalar) strides a word slot
# exactly as the packed layout does, so it needs no packing.
_SUBWORD_ELEM_SIZES = {'int8_t': 1, 'uint8_t': 1, '_Bool': 1, 'bool': 1,
                       'char': 1, 'int16_t': 2, 'uint16_t': 2,
                       'float': 4, 'int32_t': 4, 'uint32_t': 4}
_SUBWORD_ELEM_SIGNED = frozenset(('int8_t', 'int16_t', 'int32_t'))


def _coerce_span_args(gen, params, arg_pairs, span_proofs=None,
                      arg_mojo_types=None, writebacks=None):
    """Convert every argument whose instance parameter is a `Span *` into
    the span ABI, in the two spellings a call site produces:

    * `MojoList *` -> a fresh `Span` header over the list's own storage (the
      implicit List→Span conversion the stdlib's Span-taking generics rely
      on: `sort`'s `span: Span[T, origin]` is called with a `List`; a
      `List[X]` is a `Span[X, mut]` over the same data and length). The span
      does not own the storage — it is a view, and the list keeps it alive.
      EXCEPT when the proven element is a SUB-WORD scalar (`Scalar[DType.int8]`
      and kin): a MojoList stores one int64_t WORD per element while the
      Span's pointer arithmetic strides by the element size, so a raw view
      sorts the first `len` BYTES of the word array (measured:
      `List[Scalar[DType.int8]]` [3,1,2] -> [196608,1,2]). Those elements
      are PACKED into a temporary buffer for the call and copied back
      afterwards (the caller emits the writeback from `writebacks`);
      partial mutations are lost if the callee raises, the one semantic
      difference from the shared-storage view.
    * `int64_t` -> a `(Span *)` cast, but ONLY at an index `span_proofs`
      marks (a Span popped/subscripted out of a word-storing
      `List[Span[X, o]]`, proved by `_proven_span_arg_mojo_type`). An
      unproved `int64_t` keeps the old ABI: the cast is a consequence of the
      proof, not a guess from the C type.

    ONE helper for every `Span *` parameter, not a `sort`-only branch: any
    future generic that takes a `Span` from a `List` (or a boxed Span)
    argument converts here (the unimported prelude `sort` bug,
    planning decision 1a). `params` is the instance's C param types
    (elaborate's erased view), so the check is on the parameter, not the
    annotation text."""
    for i, (ctype, val) in enumerate(arg_pairs):
        if i >= len(params) or not gimple_ctypes.TypeLattice.is_span(params[i]):
            continue
        if gimple_ctypes.TypeLattice.is_list(ctype):
            gen._struct_allocs_needed.add('Span')
            sp = gen._new_temp('Span *')
            gen._rt_into(sp, '_alloc_Span', [])
            # The field reads are materialized into temps BEFORE the span
            # store, because `gcc -fgimple` rejects a component_ref in a
            # memory store (`_span->_len = items->len;` is "invalid RHS for
            # gimple memory store: 'component_ref'") and rejects a CAST over
            # one in any position ("invalid operand in unary operation").
            #
            # The data word needs a CAST too, and it goes on the TEMP (a cast
            # over a plain SSA name is the operand form GIMPLE accepts):
            # `MojoList.data` is `int64_t *` (fire_runtime.h: the list stores
            # WORDS), while `Span._data` is `char *` (the span is a raw view).
            # Assigning one to the other without the cast is an incompatible
            # pointer assignment, which is how stdlib-syntax went red on
            # test/builtin/test_sort.mojo:73 and test/math/test_tanh.mojo:200
            # (`_small_sort[length](list, _less_than)`):
            #   error: assignment to 'char *' from incompatible pointer type
            #   'int64_t *' {aka 'long long int *'}
            # The cast was there before this helper was generalized; the
            # generalization dropped it on the strength of the (wrong) note
            # that `MojoList._data` is already `char *`.
            _data = gen._new_temp('int64_t *')
            build.assign(gen, _data, f"{val}->data")
            _len = gen._new_temp('int64_t')
            build.assign(gen, _len, f"{val}->len")
            # Sub-word scalar element: pack the word slots into a
            # temporary packed buffer the Span can stride correctly, and
            # record the writeback for after the call (see the docstring).
            _elem = None
            if isinstance(arg_mojo_types, list) and i < len(arg_mojo_types):
                _elem = _container_elem_type(arg_mojo_types[i])
            _elem_ct = (_pointer_elem_ctype(gen, 'Pointer[%s]' % _elem)
                        if _elem else None)
            _esz = _SUBWORD_ELEM_SIZES.get(_elem_ct) if _elem_ct else None
            if _esz is not None:
                # Mode for the runtime pack/unpack pair: 2 when the word
                # slot holds the double representation of a float element,
                # 1 for a signed integer (sign-extend back), else 0.
                _mode = (2 if gimple_ctypes.TypeLattice.is_c_float(_elem_ct)
                         else 1 if _elem_ct in _SUBWORD_ELEM_SIGNED else 0)
                _bytes = gen._binop('int64_t', _len, '*', str(_esz))
                _buf = gen._new_temp('void *')
                gen._rt_into(_buf, 'malloc', [_bytes])
                gen._rt_void('mojo_pack_list_elems',
                             [_data, _buf, _len, str(_esz), str(_mode)])
                _data_c = gen._cast('char *', _buf)
                build.assign(gen, f"{sp}->_data", f'{_data_c}')
                build.assign(gen, f"{sp}->_len", _len)
                arg_pairs[i] = ('Span *', sp)
                if writebacks is not None:
                    writebacks.append((val, _buf, _len, _esz, _mode))
                continue
            # The cast must be materialized into its OWN temp before the
            # field store: `-fgimple` rejects a cast expression as the RHS
            # of a COMPONENT_REF store ("non-register as LHS of unary
            # operation"), which is exactly what this comment has said since
            # the cast was restored — only the spelling had it inline
            # (`_span->_data = (char *) _data;`), and it started being
            # rejected once the List->Span conversion's data temp became a
            # real `int64_t *` register (measured on
            # test/builtin/test_sort.mojo's `sort[stable=True](list, …)`).
            _data_c = gen._cast('char *', _data)
            build.assign(gen, f"{sp}->_data", f'{_data_c}')
            build.assign(gen, f"{sp}->_len", _len)
            arg_pairs[i] = ('Span *', sp)
        elif gimple_ctypes.TypeLattice.is_word(ctype) and span_proofs is not None and span_proofs[i]:
            # A Span carried in a boxed word — `List[Span[X, o]].pop()` and
            # `[i]` lower to the element's `int64_t` slot (the list stores
            # words, not typed values). The element-type proof in
            # `_proven_span_arg_mojo_type` is what established that the word
            # IS a `Span *` (and `span_proofs[i]` records that this call had
            # that proof), so cast it back; the pointer is the span header
            # the list stored (`emit_calls`' List element lowering boxes the
            # same address). An unproved `int64_t` deliberately keeps the
            # old ABI/diagnostic rather than casting a guess.
            sp = gen._new_temp('Span *')
            build.assign(gen, sp, f"(Span *) {val}")
            arg_pairs[i] = ('Span *', sp)
    return arg_pairs


def _emit_generic_instantiation(gen, info, arg_pairs, span_proofs=None,
                                arg_mojo_types=None):
    """Record an elaborated instantiation (object on the link line, extern in
    the preamble, signature for calls) and emit the concrete call."""
    sym = info['symbol']
    # A re-entrant (recursive-cycle) instantiation returns object=None — the
    # real .o is contributed by the outer frame; don't add a null link entry.
    if info['object'] is not None and info['object'] not in gen._link_objects:
        gen._link_objects.append(info['object'])
    _cpp_obj = info.get('cpp_object')
    if _cpp_obj is not None and _cpp_obj not in gen._link_objects:
        gen._link_objects.append(_cpp_obj)
        gen._link_needs_cxx = True
    # The callees this instantiation's body calls (see elaborate_generic_call's
    # `generic_paths`): its object only declares them, so they link here too.
    for _nobj in info.get('nested_objects') or ():
        if _nobj not in gen._link_objects:
            gen._link_objects.append(_nobj)
            if _nobj.endswith('.cpp.o'):
                gen._link_needs_cxx = True
    gen.func_return_types[sym] = info['ret']
    gen.func_param_types[sym] = info['params']
    # The template may have trailing params with a default value (e.g.
    # `alloc[type](count: Int, *, alignment: Int = align_of[type]())`);
    # the parser deliberately discards default-value expressions (no
    # comptime evaluator), so a call site that relies on the default
    # (`alloc[Int](5)`) legitimately has fewer args than `info['params']`.
    # Pad with the same best-effort placeholder used for every other
    # missing-argument case in this file (e.g. _lower_call's general kwarg
    # padding) — semantically a stand-in, but keeps the call C-typesafe.
    while len(arg_pairs) < len(info['params']):
        arg_pairs.append(('int', '0'))
    # A variadic pack param (`*args: *Ts`) collapses to a single generic
    # slot in the elaborated signature (elaborate.py's _signature has no
    # notion of packing N call-site args into one MojoList*), so a call
    # site passing more values than the template's own params can supply
    # more arg_pairs than info['params'] has slots. Truncate the excess —
    # a stand-in like the padding above, just in the other direction —
    # so the call stays argument-count-safe against the extern decl.
    if len(arg_pairs) > len(info['params']):
        arg_pairs = arg_pairs[:len(info['params'])]
    _writebacks: list = []
    arg_pairs = _coerce_span_args(gen, info['params'], arg_pairs,
                                  span_proofs=span_proofs,
                                  arg_mojo_types=arg_mojo_types,
                                  writebacks=_writebacks)
    _decl = f"extern {info['ret']} {sym} ({', '.join(info['params']) or 'void'});"
    if _decl not in gen._elaborated_externs:
        gen._elaborated_externs.append(_decl)
    def _emit_writebacks():
        # Copy packed sub-word Span mutations back into the list's word
        # slots and release the packed buffer (see `_coerce_span_args`).
        for _wb_list, _wb_buf, _wb_len, _wb_esz, _wb_mode in _writebacks:
            _wb_data = gen._new_temp('int64_t *')
            build.assign(gen, _wb_data, f"{_wb_list}->data")
            gen._rt_void('mojo_unpack_list_elems',
                         [_wb_buf, _wb_data, _wb_len, str(_wb_esz), str(_wb_mode)])
            gen._rt_void('free', [_wb_buf])

    if gimple_ctypes.TypeLattice.is_void(info['ret']):
        gen._emit_call('', '', sym, arg_pairs)
        _emit_writebacks()
        t = gen._new_temp('int')
        build.assign(gen, t, "0", "  /* void generic call */")
        return 'int', t
    t = gen._call_expr(info['ret'], sym, arg_pairs)
    _emit_writebacks()
    return info['ret'], t


def _as_ptr(gen, ctype: str, val: str) -> tuple[str, str]:
    """Ensure (ctype, val) is a C pointer; if type inference lost it, cast to
    a generic pointer.  Returns (pointer_ctype, pointer_val)."""
    if gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return ctype, val
    pv = gen._new_temp('int64_t *')
    v64 = gen._ensure_local(ctype, val)
    build.assign(gen, pv, f"(int64_t *) {v64}")
    return 'int64_t *', pv



def _literal_elements_include_none(gen, elements: list) -> bool:
    """True when a list/tuple literal's own source elements contain a
    literal `None` (directly, or as either branch of a top-level
    ternary — the common `x if cond else None` shape). MojoList stores
    every element as a raw int64_t slot with no per-element type tag,
    and `None` lowers to the same all-zero bit pattern a genuine int
    value of 0 does — `_list_repr_fn`'s int64_t-elem-type fast path
    (mojo_repr_list_ints, no None-sentinel check) is only safe for a
    list PROVABLY free of any real `None` element; a literal that
    spells one out explicitly is the one case this codegen can check
    cheaply and confidently. Not a full type-flow analysis (a `None`
    arriving via a function call or a variable already holding it is
    still missed, same accepted-risk shape `mojo_repr_list_doubles`
    already carries for an Optional[Float] list — see _list_repr_fn's
    docstring), just enough to stop this specific fix from regressing
    the single most common explicit-`None`-in-a-literal shape."""
    for el in elements:
        if gen._is_none_literal(el):
            return True
        if isinstance(el, gimple_ctypes.TernaryExpr) and (
                gen._is_none_literal(el.then_val)
                or gen._is_none_literal(el.else_val)):
            return True
    return False


def _compr_enumerate_loop(gen, node, gen0, res: str, res_type: str, it_val: str,
                          start_val: str | None):
    """`[... for i, x in enumerate(seq[, start]):]` (and dict/set
    equivalents) — walks `it_val` (the already-lowered underlying
    list) by index, assigning the (optionally `start`-offset) 0-based
    counter to the target's first slot and each element to the
    second. See `_lower_comprehension`'s call site for why this needs
    its own path rather than falling through to `_compr_list_loop`."""
    target_str = gen0.target.strip()
    # A SINGLE target (`[x for x in enumerate(seq)]`) binds the whole
    # (index, element) PAIR, exactly as CPython and the statement loop do;
    # the old split put the user's name in the index slot and dropped the
    # value into an internal `_enum_val`, so the result was `[0, 1]`. The
    # lowering reads the halves into fresh temps and builds the marked pair
    # (`_emit_enumerate_pair`) the append stores.
    single_target = None
    if not for_target_is_tuple(target_str):
        single_target = _as_str(for_target_single_name(target_str)).strip()
    if single_target is not None:
        idx_var = gen._new_temp('int64_t')
        val_var = None
    else:
        inner_str = (target_str[1:-1].strip()
                     if (target_str.startswith('(') and target_str.endswith(')'))
                     else target_str)
        # Bracket-AWARE split, matching every other loop path (_gen_for_list,
        # _gen_for_enumerate, _gen_for_zip): a naive `inner_str.split(',')` tore
        # the nested slot of `for i, (pn, _pt) in enumerate(params)` into the
        # fragments `(pn` / `_pt)`, and `(pn` was then handed straight to
        # `_declare_var` — emitting the hard C syntax error `int64_t (pn;`.
        # (Real: this compiler's own `_struct_method_overload_ids` param scan,
        # only reachable once `zip()` got a lowering and the enclosing pass
        # stopped running zero times.)
        parts = [p.strip() for p in gen._split_top_level_comma(inner_str)]
        idx_var = parts[0] if len(parts) >= 1 and parts[0] else '_enum_i'
        val_var = parts[1] if len(parts) >= 2 and parts[1] else '_enum_val'

    elem = gen._elem_of(it_val)
    # The list's per-slot kinds when only the RUNTIME knows them: the value
    # slot is the kinded word `mojo_list_get_boxed` answers, bound as
    # `int64_t`, not the promoted element type. Same rule as
    # `_gen_for_enumerate` / `_gen_for_list` — see
    # `loop_elem_needs_kinded_read`'s docstring for the crash it prevents
    # (`[... for i, v in enumerate(mixed)]`, containers/30).
    _kinded_elem = loop_elem_needs_kinded_read(gen, it_val, it_val)
    # `gi` collects `(source name, saved token)` for every binding this arm
    # makes, restored together at the loop's end. Both slots are a
    # comprehension's OWN bindings, so neither may take over the enclosing
    # function's variable -- or a module constant's -- for that source name;
    # `gi` is what makes the shadow last exactly as long as the comprehension
    # (`_compr_list_loop`'s single-target arm gives the reasoning at length,
    # and the failure it describes was real: a comprehension target named like
    # a module global rebound that global for the rest of the function).
    gi = []
    val_names = None
    _val_ctype = ('int64_t' if _kinded_elem
                  else (elem if elem else 'int64_t'))
    _single_had_tst = False
    _single_old_tst = None
    if single_target is not None:
        idx_c = _as_str(idx_var)
        val_var = gen._new_temp(_val_ctype)
        val_c = _as_str(val_var)
        _single_had_tst = single_target in gen._tuple_slot_types
        _single_old_tst = gen._tuple_slot_types.get(single_target)
        gi.append((single_target, ginf._compr_bind_target(
            gen, single_target, 'MojoList *')))
        _register_bare_tuple_target(gen, single_target,
                                    ['int64_t', _val_ctype])
    else:
        gi.append((idx_var, ginf._compr_bind_target(gen, _as_str(idx_var), 'int64_t')))
        # A nested tuple value slot (`for i, (a, b) in enumerate(pairs)`) is not
        # itself a variable: bind the element into a fresh temp and unpack its
        # own slots from that below, mirroring _gen_for_enumerate's val_is_tuple
        # path. `_nested_elem_types` supplies the inner slot accessor.
        if val_var.startswith('(') and val_var.endswith(')'):
            val_names = [v.strip() for v
                         in gen._split_top_level_comma(val_var[1:-1].strip())]
            val_var = gen._new_temp('int64_t')
            _var_put(gen, val_var, 'int64_t')
        else:
            gi.append((val_var, ginf._compr_bind_target(gen, _as_str(val_var),
                                                   'int64_t' if _kinded_elem
                                                   else (elem if elem else 'int64_t'))))
        # Emitted references go through _cname: _declare_var renames targets
        # colliding with C reserved identifiers (`index` is a POSIX function →
        # `_var_index`), and emitting the raw Python name wrote an UNDECLARED
        # identifier while body reads resolved through _c_names to the declared
        # but never-assigned mangled name (GCC: "lvalue required as left
        # operand of assignment"; real repro: Tools/scripts/summarize_stats.py's
        # `{kind_to_text(index, opcode): value for (index, value) in
        # enumerate(failure_kinds) if value}`).
        idx_c = gen._cname(idx_var)
        val_c = gen._cname(val_var)

    len64 = gen._rt_call('int64_t', 'mojo_list_len', [it_val])
    idx64 = gen._new_val('int64_t', '(int64_t)0')
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx64, len64, bb_cond, bb_body, bb_post, bb_after, False)
    if start_val is not None and len(start_val) > 0:
        disp_idx = gen._binop('int64_t', idx64, '+', f"{start_val}")
        gen._copy(f"{idx_c}", disp_idx)
    else:
        gen._copy(f"{idx_c}", idx64)
    suf = gimple_ctypes.TypeLattice.list_suffix(elem) if elem else 'int'
    # An element whose kind nothing recorded is a word of unknown kind (see
    # `_dyn_word_locals`), exactly as in the `for` statement's enumerate.
    if (not elem or gimple_ctypes.TypeLattice.is_word(elem)) and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, val_var)):
        gen._dyn_word_locals.add(_as_str(val_var))
    if _kinded_elem:
        # A runtime-described slot (see `loop_elem_needs_kinded_read`): the
        # kinded word, precisely as the `for`-statement enumerate reads it.
        _ew = gen._rt_call('int64_t', 'mojo_list_get_boxed', [it_val, idx64])
        gen._word_mark_boxed(val_c)
        build.assign(gen, val_c, f"(int64_t) {_ew}")
    elif gimple_ctypes.TypeLattice.is_double(suf):
        gen._rt_into(val_c, 'mojo_list_get_double', [it_val, idx64])
    elif suf == 'str':
        temp_str = gen._rt_call('char *', 'mojo_list_get_str', [it_val, idx64])
        target_type = gen._type_of(val_var)
        if gimple_ctypes.TypeLattice.is_cstr(target_type):
            gen._copy(f"{val_c}", temp_str)
        else:
            int_ptr = gen._cast('int64_t', temp_str)
            gen._copy(f"{val_c}", f"{int_ptr}")
    else:
        raw64 = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [it_val, idx64])
        target_type = gen._type_of(val_var)
        if target_type and not gimple_ctypes.TypeLattice.is_word(target_type):
            gen._safe_coerce_emit('int64_t', target_type, raw64, val_c)
        else:
            build.assign(gen, val_c, f"(int64_t) {raw64}")
    if val_names is not None:
        # Unpack the nested tuple slot bound above into its own names, with
        # the accessor matching the inner tuple's recorded slot type.
        _pair_ptr = gen._cast('MojoList *', f"{val_c}")
        # Per-slot inner types from the ONE shared rule, as in
        # `_gen_for_enumerate`: a `zip(...)` result records a pair-spec
        # LIST in `_nested_elem_types`, and the single joined type read
        # here crashed `list_suffix` on it.
        _slot_elems = _tuple_unpack_slot_elems(gen, it_val, len(val_names))
        for _vi in range(len(val_names)):
            _vn = val_names[_vi]
            if _vn == '_':
                continue
            _pair_elem = _slot_elems[_vi] if _vi < len(_slot_elems) else 'int64_t'
            _pair_suf = gimple_ctypes.TypeLattice.list_suffix(_pair_elem)
            gi.append((_vn, ginf._compr_bind_target(gen, _vn, _pair_elem)))
            _vc = gen._cname(_vn)
            _vt = _elem_name(gen.var_types.get(_vn, _pair_elem))
            if _pair_suf == 'str':
                _sv = gen._rt_call('char *', 'mojo_list_get_str', [_pair_ptr, f"{_vi}"])
                if gimple_ctypes.TypeLattice.is_cstr(_vt):
                    gen._copy(f"{_vc}", _sv)
                else:
                    _bv = gen._cast('int64_t', _sv)
                    gen._copy(f"{_vc}", f"{_bv}")
                    gen._actual_types[_vn] = 'char *'
            else:
                if gimple_ctypes.TypeLattice.is_word(_vt):
                    # The ONE shared unknown-kind slot bind
                    # (`loops_shared._emit_boxed_slot_bind`), exactly as
                    # `_gen_for_enumerate`'s tuple arm: the tagged read
                    # boxes the ambiguous zero as the shared 'v' VALUE box
                    # and the marks make `is None` ask the box instead of
                    # comparing the integer 0 with the None word (the
                    # comprehension twin of
                    # bugs/CODEGEN_tuple_slot_is_none_nested).
                    _emit_boxed_slot_bind(gen, _vc, _pair_ptr, f"{_vi}")
                else:
                    _iv = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [_pair_ptr, f"{_vi}"])
                    gen._safe_coerce_emit('int64_t', _vt, _iv, _vc)
    if single_target is not None:
        _pair = _emit_enumerate_pair(gen, idx_c, val_c, _val_ctype,
                                     kinded_value=_kinded_elem)
        gen._copy(f"{gen._cname(single_target)}", _pair)
    # The index slot holds this loop's plain int64 counter (plus `start`),
    # never None and never a pointer: carry the proven-integer mark across
    # the append so `i is None` folds instead of comparing the integer 0
    # with the bare-0 None word. Scoped to the append, like
    # `_compr_range_loop`'s target mark (emit_infra.py).
    if single_target is None:
        _idx_was_int = gen._word_is_int_word(idx_c)
        gen._word_mark_int_word(idx_c)
        gen._gen_compr_append(node, gen0, res, res_type, bb_post)
        if not _idx_was_int:
            gen._word_unmark_int_word(idx_c)
    else:
        gen._gen_compr_append(node, gen0, res, res_type, bb_post)
    gen._loop_tail(idx64, bb_cond, bb_post, bb_after, False)
    # The comprehension is over: every name it bound is the enclosing
    # function's own binding again (see `ginf._restore_binding`).
    for _gn in gi:
        ginf._restore_binding(gen, _gn[0], _gn[1])
    if single_target is not None:
        if _single_had_tst:
            gen._tuple_slot_types[single_target] = _single_old_tst
        elif single_target in gen._tuple_slot_types:
            del gen._tuple_slot_types[single_target]


def _compr_str_loop(gen, node, gen0, res: str, res_type: str, it_val: str):
    _iv = _as_str(it_val)   # see _compr_list_loop: keep the ptr a char* in the f-string
    saved_target = ginf._compr_bind_target(gen, _as_str(gen0.target), 'char')
    len64 = gen._rt_call('int64_t', 'mojo_str_len', [_iv])
    idx64 = gen._new_val('int64_t', '(int64_t)0')
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx64, len64, bb_cond, bb_body, bb_post, bb_after, False)
    gen._rt_into(gen._cname(gen0.target), 'mojo_char_at_str_cp', [f"mojo_str_data({_iv})", idx64])
    gen._gen_compr_append(node, gen0, res, res_type, bb_post)
    gen._loop_tail(idx64, bb_cond, bb_post, bb_after, False)
    ginf._restore_binding(gen, _as_str(gen0.target), saved_target)


def _compr_cstr_loop(gen, node, gen0, res: str, res_type: str, it_val: str):
    """`[... for c in s]`/`(... for c in s)` where `s` is a plain
    `char *` (this codegen's usual representation for an ordinary
    Python str local — MojoStr* is a separate, less common wrapped-
    string type _compr_str_loop already handles). Was completely
    unsupported here (no 'char *' case in _lower_comprehension's
    dispatch), matching _gen_for_iter's identical gap for a plain
    `for c in s:` statement loop — see _gen_for_cstr's own docstring
    for the real-world impact this had (fire_compiler.py's own
    `any(c in (...) for c in prefix)` silently evaluating empty/False
    for every self-hosted-compiled program). Mirrors _compr_str_loop's
    identical index-loop shape, codepoint-indexed throughout: the bound
    and the element must count the same unit, or a multi-byte character
    yields a phantom element and splits into its bytes."""
    _iv = _as_str(it_val)   # see _compr_list_loop
    # A comprehension over a str yields 1-char STRINGS, same rule as
    # _gen_for_cstr (see its comment for why `char` was wrong and what it
    # broke). This is the path `set(s)` / `sorted(s)` / `list(s)` all take,
    # since _lower_ctor_from_iterable rewrites them into comprehensions —
    # so with the target typed `char` they produced a set of character
    # CODES, and `sorted(set("hello world"))` came back as
    # [32, 100, 101, ...] instead of [' ', 'd', 'e', ...].
    saved_target = ginf._compr_bind_target(gen, _as_str(gen0.target), 'char *')
    # Bound and index are both CODEPOINTS (see _gen_for_cstr): a byte bound
    # with a byte index is what made `[c for c in "a\x00é"]` split the NUL
    # pair and the `é` into their bytes.
    len64 = gen._rt_call('int64_t', 'mojo_str_codepoint_len', [_iv])
    idx64 = gen._new_val('int64_t', '(int64_t)0')
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx64, len64, bb_cond, bb_body, bb_post, bb_after, False)
    # `mojo_char_at_str_cp`, for _gen_for_cstr's reason in full: gimple rejects a
    # `char` argument ("invalid argument to gimple call"), so the slice stood
    # in for `mojo_char_to_str` and allocated a two-byte buffer per character
    # of every character comprehension. It reaches the same shared immortal table
    # through an int64_t INDEX instead. The result is deliberately absent from
    # the codegen's `_FRESH_STRING_RETURNS`, so no generated path frees it.
    #
    # No `_ptr_helpers_needed.add('char')`: the helper is called through the
    # runtime and never through `_mojo_at_char`, so requesting that one emits a
    # `static` definition with no call site (master's note beside
    # `_gen_for_cstr` says the same).
    gen._rt_into(gen._cname(gen0.target), 'mojo_char_at_str_cp', [_iv, idx64])
    gen._gen_compr_append(node, gen0, res, res_type, bb_post)
    gen._loop_tail(idx64, bb_cond, bb_post, bb_after, False)
    ginf._restore_binding(gen, _as_str(gen0.target), saved_target)


def _gen_compr_append(gen, node: gimple_ctypes.Comprehension, gen0, res: str,
                      res_type: str, bb_skip: str):
    """`bb_skip` must be the loop's bb_post (advance-index-and-continue
    label), NOT bb_after (the loop-exit label) — every caller here used
    to pass bb_after, so a filter condition failing on ANY element
    jumped straight past the rest of the loop entirely instead of just
    skipping that one element, silently truncating the whole
    comprehension after its first non-matching item. E.g.
    `[s for s in body if isinstance(s, FunctionDef)]` returned [] as
    soon as body's FIRST entry wasn't a FunctionDef (a leading
    docstring ExprStmt, in the reproducing case), even though later
    entries would have matched."""
    if gen0.conditions:
        bb_append = gen._new_bb()
        for cond_expr in gen0.conditions:
            _ct, cv = gen.lower_expr(cond_expr)
            # A bare `if x` filter where `x` is a string must test
            # non-EMPTY (Python truthiness), not merely non-NULL — an
            # empty `char *` "" pointer is non-null and would wrongly pass.
            _cv0 = cv
            cv = gen._ensure_bool_cond(_ct, cv)
            # The filter's only use of its operand is this test, and the
            # test re-runs per element inside the loop block, so a fresh
            # filter temp is freed behind its own read each iteration.
            ginf.free_fresh_read_operand(gen, cond_expr, _ct, _cv0)
            bb_next = gen._new_bb()
            gen._cond_goto(f"{cv}", bb_next, bb_skip)
            gen._emit_label(bb_next)
        gen._emit_label(bb_append)

    # A comprehension with MORE THAN ONE `for` clause. Python evaluates it as
    # nested loops, but every `_compr_*_loop` helper takes a single generator
    # and `_lower_comprehension` binds only `node.generators[0]`, so the extra
    # clauses were silently DROPPED -- exit 0, wrong answer.
    #
    # Real, measured: `xs = [i + j for i in range(n) for j in range(n)]` with
    # n=5 returned a 5-element list summing to 10 where Python's 25-element
    # list sums to 100 (the inner `j` behaved as 0 throughout). That is
    # `x86-containers`' `nested-comprehension` case, marked expected-failure
    # with a reason pointing at a bug doc that no longer existed.
    #
    # The fix needs no change to the seven loop helpers, because they all
    # funnel the loop body through THIS function. When `_lower_comprehension`
    # sees a second clause it parks the remainder here; the clause-0 loop
    # still runs, and instead of appending one element per iteration this
    # lowers the remainder (recursively, so any depth works) and extends the
    # result with it. `for i in A for j in B` is then exactly
    # `extend([elt for j in B] for each i in A)`.
    #
    # The remainder is built WITHOUT conditions of its own because
    # `_gen_compr_append` already applied `gen0.conditions` above -- a filter
    # belongs to its own clause, and `node.generators[1:]` still carries its
    # own per-generator conditions, so `[x for x in a if p for y in b if q]`
    # filters at the right depth.
    _inner = getattr(gen, '_compr_pending_inner', None)
    if _inner is not None and node.kind in ('list', 'generator'):
        # Clear BEFORE lowering, so the recursive `_lower_comprehension` call
        # for the remainder installs its own pending inner instead of finding
        # this one still set and extending with itself forever.
        gen._compr_pending_inner = None
        _ir = gen.lower_expr(_inner)
        _it = _as_str(_ir[0])
        _iv_raw = _as_str(_ir[1])
        _iv = _iv_raw
        if gimple_ctypes.TypeLattice.ends_in_star(_it) and not gimple_ctypes.TypeLattice.is_list(_it):
            _iv = gen._cast('MojoList *', _iv_raw)
        gen._rt_void('mojo_list_extend', [res, f"{_iv}"])
        # Carry the inner result's ELEMENT TYPE onto the outer one. The
        # single-clause path ends with `gen._elem_types[res] = et`, and
        # returning early here without the equivalent left the outer list's
        # element type untracked: `len`, indexing and a `for`-loop sum were
        # all right, but printing the list in place read element 0 through
        # the wrong accessor, and an int 0 read as a `char *` is NULL --
        # so `[i + j for i in range(3) for j in range(3)]` printed
        # `[None, 1, 2, 1, 2, 3, 2, 3, 4]`. Keyed on the pre-cast name,
        # which is what `lower_expr` registered.
        if _iv_raw in gen._elem_types:
            _elem_put(gen, res, gen._elem_types[_iv_raw])
        if _iv_raw in gen._nested_elem_types:
            gen._nested_elem_types[res] = gen._nested_elem_types[_iv_raw]
        # ...and the TUPLE per-slot types, which are a THIRD map and not part
        # of the other two. Missing this one is what made
        # `[[i, j] for i in range(2) for j in range(2)]` print
        # `[(0, None), (0, 1), (1, None), (1, 1)]`: each slot defaulted to the
        # `char *` accessor, and an int 0 read as a `char *` is NULL, so every
        # zero-valued slot rendered as `None` while non-zero ones happened to
        # print. Same keying as the single-clause tuple branch below.
        if _iv_raw in gen._tuple_slot_types:
            gen._tuple_slot_types[res] = gen._tuple_slot_types[_iv_raw]
        if _iv_raw in gen._elem_tuple_slots:
            gen._elem_tuple_slots[res] = gen._elem_tuple_slots[_iv_raw]
        return

    if _inner is not None and node.kind == 'set':
        # A set comprehension with 2+ clauses. Same park-the-remainder shape
        # as the list branch below, but the merge is a per-ELEMENT ADD, not a
        # list extend: `mojo_set_update` walks the source's slots and re-adds
        # each element under its OWN tag (`mojo_set_add_int` / `mojo_set_add_str`),
        # so the result is deduplicated per element exactly as the single-clause
        # `mojo_set_add_*` arm is, not concatenated. `for i in A for j in B` is
        # `update({elt for j in B} for each i in A)`.
        gen._compr_pending_inner = None
        _ir = gen.lower_expr(_inner)
        _it = _as_str(_ir[0]); _iv_raw = _as_str(_ir[1])
        _iv = _iv_raw
        if gimple_ctypes.TypeLattice.ends_in_star(_it) and not gimple_ctypes.TypeLattice.is_set(_it):
            _iv = gen._cast('MojoSet *', _iv_raw)
        gen._emit_call('void', '', 'mojo_set_update',
                       [('MojoSet *', res), ('MojoSet *', _iv)])
        # The element type, as the single-clause set arm records it: without it
        # `sorted({s for s in strs for c in s})` cannot type its result and
        # yields raw char* decimals (see that arm's comment).
        if _iv_raw in gen._elem_types:
            _elem_put(gen, res, gen._elem_types[_iv_raw])
        return

    if _inner is not None and node.kind == 'dict':
        # `mojo_dict_update` is the dict sibling of `mojo_set_update`: it
        # re-inserts each live pair under its own `keykind`/`kind`, so an
        # integer-keyed pair stays integer-keyed and a string value stays a
        # string rather than being re-read as an int64_t. The inner
        # comprehension is a DICT comprehension (same `kind`), so its key/value
        # expressions are lowered by the same `_char_to_cstr` + typed-set path
        # the single-clause case uses -- `for i in A for j in B` is
        # `update({k: v for j in B} for each i in A)`.
        #
        # Without this arm `{(i, j): i * j for i in range(2) for j in range(2)}`
        # printed a TWO-entry dict whose keys were raw heap addresses baked
        # into the generated C as decimal literals -- the ASLR-dependent class
        # of wrong output, and the reason this case is worth its own arm rather
        # than a widened list extend.
        gen._compr_pending_inner = None
        _ir = gen.lower_expr(_inner)
        _it = _as_str(_ir[0]); _iv_raw = _as_str(_ir[1])
        _iv = _iv_raw
        if gimple_ctypes.TypeLattice.ends_in_star(_it) and not gimple_ctypes.TypeLattice.is_dict(_it):
            _iv = gen._cast('MojoDict *', _iv_raw)
        gen._emit_call('void', '', 'mojo_dict_update',
                       [('MojoDict *', res), ('MojoDict *', _iv)])
        # The dict's VALUE type, keyed as the single-clause dict arm's
        # consumers key it (`d[k]` / `d.get(k)` read `_dict_val_types`).
        if _iv_raw in gen._dict_val_types:
            gen._dict_val_types[res] = gen._dict_val_types[_iv_raw]
        # ...and the inner comprehension's KEY DOMAIN, on the same route: the
        # merge carries the entries' keykind/key objects at run time, and this
        # is what makes a later `.keys()` on the result read them as objects.
        ginf._merge_dict_key_domain(gen, res, _iv_raw)
        return

    if node.kind == 'list' or node.kind == 'generator':
        # `_lower_comprehension` initializes a 'generator' comprehension
        # identically to 'list' ("convert to list for simplicity" — see
        # its own comment), but this method never got the matching
        # 'generator' case added alongside 'list'/'set'/'dict' — so a
        # bare generator expression's body silently appended NOTHING,
        # leaving the backing list permanently empty regardless of the
        # source iterable. Any consumer expecting to see per-element
        # results (any()/all()/sum()/list(genexpr), or a `for` loop over
        # a saved generator expression) saw an empty result instead —
        # e.g. `any(c in (...) for c in prefix)` always evaluated
        # False/0. Found chasing make bootstrap's verify byte-identity
        # failures back through _gen_for_cstr's own motivating bug
        # (fire_compiler.py's `_process_nested_tstrings` uses exactly
        # this any(genexpr) shape).
        # Index the 2-tuple return rather than `et, ev = ...`: the unpack
        # boxes `et` on the self-hosted path, and `_elem_types[res] = et`
        # then stored a garbage ctype string that a later `_elem_of(res)`
        # (nested comprehension / `for` over the result) fed into
        # `_declare_var`'s `mojo_str_cat` -> `strlen()` segfault on the
        # single-TU `--dump myinterpreter.py`.
        _lr = gen.lower_expr(node.element)
        et = _as_str(_lr[0]); ev = _lr[1]
        if gimple_ctypes.TypeLattice.is_word(et) and gen._word_may_be_box(ev):
            # the element IS a tagged word taken straight off a tagged-word
            # generator (`list(g())`, `[v for v in g()]`): append it under the
            # kind it carries (a float box as a double, a bool as a bool, a
            # string as a string) instead of truncating it through mojo_box_int,
            # and let the list render itself from its own kinds row.
            gen._emit_call('void', '', 'mojo_list_append_word',
                           [('MojoList *', res), ('int64_t', ev)])
            ginf.mark_runtime_kinded_container(gen, res)
            return
        if gimple_ctypes.TypeLattice.is_word(et) and (gen._word_is_dyn(ev)
                                or gen._is_dyn_word(None, ev)):
            # A runtime-kinded word (e.g. re.Match.group() returns a str/bytes
            # word whose kind is only known at run time, and the lowering marks
            # it dyn_word). Appending it as an int and forcing int repr prints
            # the raw pointer; append under the kind it carries instead.
            gen._emit_call('void', '', 'mojo_list_append_word',
                           [('MojoList *', res), ('int64_t', ev)])
            ginf.mark_runtime_kinded_container(gen, res)
            return
        suf = gimple_ctypes.TypeLattice.list_suffix(et)
        ev_cast = gen._cast_for_list(et, ev, suf)
        # GIMPLE: load global string literals into temp before function call
        if suf == 'str' and ev_cast.startswith('_slit_'):
            temp = gen._new_val('char *', f'{ev_cast}')
            ev_cast = temp
        gen._rt_void(f"mojo_list_append_{suf}", [res, f"{ev_cast}"])
        # Track element type so downstream for-loops use the right accessor
        _elem_put(gen, res, et)
        # A CALLABLE comprehension element, so `[f for ...][0](...)` can
        # dispatch. The literal and the `append` paths record through the
        # same helper, and a comprehension is the third way to build the list
        # a dispatch table lives in; without this one the answer would depend
        # on which of the three spellings assembled it. Keyed on the PRE-cast
        # `ev`, which is the name the callable tables are keyed on.
        ginf.note_container_callable_ret(gen, res, ev, et, node.element)
        # A comprehension whose element is a TUPLE or a nested LIST
        # (`[(5, j) for j in range(3)]`, `[[5, y] for y in ys]`) has to
        # record BOTH maps the equivalent list LITERAL records at
        # emit_exprs.py's own "A list whose elements are TUPLES" branch —
        # `_nested_elem_types` AND `_tuple_slot_types`. Carrying only the
        # second was this bug, and it is silent and exit 0:
        # `_list_repr_fn` picks the repr helper from `_nested_elem_types`,
        # so a comprehension of tuples/lists fell to the generic
        # `_mojo_repr_list`, whose None-sentinel heuristic renders a raw 0
        # slot as `None`. Every non-zero slot happened to print, which is
        # why only the ZEROS exposed it and why the bug looked like "the
        # later slots lose their type": `[(5, j) for j in range(3)]`
        # printed `[(5, None), (5, 1), (5, 2)]`.
        #
        # The doc's control case (`[[5, y] for y in ys]`, all values
        # non-zero) is NOT actually correct, it is the same bug with the
        # zeros absent: `[[5, y] for y in [0, 8]]` printed
        # `[(5, None), (5, 8)]` — the zero AND the list element rendering
        # as a tuple. Both are this one missing map.
        #
        # `setdefault` (as the literal path also uses) so the first
        # iteration's answer is the one kept, exactly as the literal path
        # behaves when a literal mixes shapes.
        if gimple_ctypes.TypeLattice.is_list(et):
            if ev in gen._elem_types:
                # `_elem_types[res]` above stays 'MojoList *' (what res
                # CONTAINS); `_nested_elem_types` says what those hold.
                gen._nested_elem_types.setdefault(res, gen._elem_types[ev])
            ginf.note_elem_tuple_slots(gen, res, ev)
        elif (gimple_ctypes.TypeLattice.is_word(et) and ev in gen._elem_types
                and not gimple_ctypes.TypeLattice.is_word(gimple_ctypes._elem_stored(gen, ev))):
            # A BOXED tuple element: a call annotated `-> tuple[str, str]`
            # returns its pair as an `int64_t` handle (see `_mojo_type`) and
            # records the slots' type on the result value (`_return_elem_types`).
            # The list of such pairs -- `[gen.lower_expr(a) for a in args]` --
            # is a list of lists whose inner element type is that answer, and
            # recording it is what makes `at, av = pairs[0]` read both slots as
            # `char *`. Without it the unpack boxed them to `int64_t` and every
            # f-string over them printed an ADDRESS (`_t39 = (int64_t)5190...;`
            # where the reference prints `(int64_t)tokens;`).
            _elem_put(gen, res, 'MojoList *')
            gen._nested_elem_types.setdefault(res, gen._elem_types[ev])
            ginf.note_elem_tuple_slots(gen, res, ev)
    elif node.kind == 'set':
        # Index the 2-tuple, NOT `et, ev = gen.lower_expr(...)`: the
        # unpack boxes `et` on the self-hosted path, so `et == 'char *'`
        # failed for a genuinely-string element and EVERY `{s for s in
        # strs}` / `frozenset({...})` re-added its strings via
        # `mojo_set_add_int` — the set then had int-tagged slots holding
        # char* pointers and `name in <that set>` (mojo_set_contains_str)
        # always missed (e.g. `_SELFHOST_HARDCODED_FUNCS`, so
        # `Interpreter_execute` got a conflicting arity-variadic weak
        # stub on the shimless `--dump`).
        _sr = gen.lower_expr(node.element)
        et = _as_str(_sr[0]); ev = _sr[1]
        if gimple_ctypes.TypeLattice.is_word(et) and gen._word_is_maybe_none(ev):
            # The element may be the None box (a comprehension target over a
            # None-bearing set/list): record the 'n' kind on the RESULT, so
            # iterating the comprehension's set later takes the boxed read
            # too instead of spelling its None member as the int 0.
            # `mojo_set_add_word` below stores the box under tag 3.
            ginf.note_set_elem_kind(gen, res, 'n')
        # A struct value joins by value (tag 4) before the generic int arm
        # stores its pointer. `{e.call for e in escapes.values()}` is the
        # analyzer shape this exists for.
        if (gimple_ctypes.TypeLattice.ends_in_star(et)
                and ginf.emit_set_add_struct(gen, res, et, ev)):
            if res not in gen._elem_types:
                _elem_put(gen, res, et)
        else:
            if gimple_ctypes.TypeLattice.is_bytes(et):
                # A bytes element goes into the set's OWN tag-2 domain, exactly
                # as the `{b'a', b'b'}` literal does. The else arm below stored
                # its POINTER bit pattern through `mojo_set_add_int`, so the
                # result was a set of ints: `{x for x in [b'k', b'z']}` had two
                # elements but `b'k' in <it>` (mojo_set_contains_bytes, a tag-2
                # probe) answered False. Silent, exit 0 — the set is a
                # perfectly valid set of the wrong values.
                gen._emit_call('void', '', 'mojo_set_add_bytes',
                               [('MojoSet *', res), ('MojoBytes *', ev)])
            elif gimple_ctypes.TypeLattice.is_cstr(et):
                gen._emit_call('void', '', 'mojo_set_add_str', [('MojoSet *', res), ('char *', ev)])
            elif gimple_ctypes.TypeLattice.is_word(et) and not gen._word_is_int_word(ev):
                # A word of unknown kind: see mojo_set_add_word.
                gen._emit_call('void', '', 'mojo_set_add_word', [('MojoSet *', res), ('int64_t', ev)])
            else:
                ev64 = gen._to_int64(et, ev)
                gen._emit_call('void', '', 'mojo_set_add_int', [('MojoSet *', res), ('int64_t', ev64)])
            # Record the element type, exactly as the list branch just above
            # does for its own result. Without it the set is correct but
            # UNDESCRIBABLE: `sorted(set(text))` reads the set's element type
            # to type its result (`_lower_builtin_sorted`'s MojoSet branch),
            # found nothing, and the sorted list came back untyped — so
            # `sorted(set(s))` yielded raw char* DECIMALS
            # (4358361792, 4358361408, ...) instead of one-character strings.
            # The append above already dispatches on `et`, so the information
            # was available; it just was not written down where the consumer
            # looks for it.
            if et and not gimple_ctypes.TypeLattice.is_word(et):
                _elem_put(gen, res, et)
    elif node.kind == 'dict':
        # The parser stores a dict comprehension as element=key_expr,
        # key=val_expr, so the pair handed over is (key, value) — the same
        # argument order `_emit_dict_pair_store` documents for the dict LITERAL
        # and the `dict(k=v, ...)` builtin.
        #
        # ONE store, because there were THREE lowerings of it and they
        # disagreed. The comprehension's own coerced the key with
        # `_char_to_cstr(kt, kv)` — no `transient` / `word_ok`, which is the
        # flag pair that arms `_char_to_cstr`'s CONTAINER-key branch, the one
        # that hands the raw word over so `_apply_kw_keys` selects the `_kw`
        # twin and the runtime's `mojo_dict_key_for` renders the tuple's
        # CONTENT. Without those flags a `MojoList *` key fell through to a raw
        # `(char *)value`, so `{k: 1 for k in pairs}` stored its two tuples
        # under their HEAP ADDRESSES as the key TEXT: different on every run
        # (ASLR), which makes it worse than a stable wrong answer — and the
        # repr printed those address bytes, `{'\xef\xac\x99f': 1, ...}`. The
        # literal spelling `{k: 1 for k in pairs}` reached `_repr_value` and
        # keyed by content, so the two spellings of one key disagreed. See
        # CODEGEN_dict_comprehension_repr_is_separately_broken (tuple key
        # hashed by address) and CODEGEN_tuple_dict_key_hashed_by_address for
        # spelling that was fixed the same way.
        #
        # `_emit_dict_pair_store` lowers both operands itself, so the values
        # this used to lower here are not lowered twice, and its per-kind value
        # dispatch (float, `None`, bool, struct), `_kw`-twin key handling and
        # callable-return note are the shared ones rather than this site's
        # third copy of each.
        gex._emit_dict_pair_store(gen, res, node.element, node.value)





def _eval_const_compare_op(gen, op: str, left, right):
    """Apply one comparison-chain link's operator to two already
    compile-time-folded operands (used by _eval_const_int/_eval_const's
    CompareChain cases). A plain if/elif chain, not a dict of lambdas —
    self-hosting gimple_codegen.py couldn't link a dict-of-lambdas here
    (undefined `_GimpleGen__eval_const_lambda_N` symbols at self-host
    link time; this codegen's own closure-lowering doesn't support
    several small same-scope lambdas bound into one dict literal).
    Returns None for an unrecognized op, distinct from a real False."""
    if op == '==': return left == right
    if op == '!=': return left != right
    if op == '<':  return left < right
    if op == '<=': return left <= right
    if op == '>':  return left > right
    if op == '>=': return left >= right
    return None




# ── The C++ side of the container-kind chokepoint ───────────────────────────
# `_safe_coerce_emit` guards the GIMPLE C backend. The coroutine backend emits
# C++ TEXT, where a container-kind cast is spelled in the emitted source and
# there is no temp to route through it. These three helpers are the only place
# that text is composed, so `test_no_new_container_casts.py` (which exempts this
# file) still sees every other container-kind cast as a regression.

def cpp_container_cast_prefix(kind: str, via_intptr: bool) -> str:
    """`(MojoList *)(intptr_t)` or `(MojoList *)`: the cast a C++ coroutine
    expression applies to the operand text that follows. `kind` is the bare
    struct name (`MojoList`, `MojoDict`, `MojoSet`, `MojoBytes`)."""
    if via_intptr:
        return f"({kind} *)(intptr_t)"
    return f"({kind} *)"


def container_null(kind: str) -> str:
    """The typed NULL of a container kind, `(MojoDict *)0`."""
    return f"({kind} *)0"


def cpp_word_container_operator(kind: str, via_intptr: bool) -> str:
    """`operator MojoList *() const { return (MojoList *)w; }`, one conversion
    of the pointer-sized WORD struct the coroutine backend returns for a call
    whose C return type is not final yet."""
    return (f"operator {kind} *() const {{ return "
            f"{cpp_container_cast_prefix(kind, via_intptr)}w; }}")

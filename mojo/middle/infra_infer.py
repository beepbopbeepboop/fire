"""Shared middle-end extracted from gimple_gen_infra.py.

These helpers perform AST analysis / name+type resolution with no
C/GIMPLE emission. The original module keeps the emission paths and
imports this module for the shared pieces.
"""
from __future__ import annotations

from __future__ import annotations
from fire_compiler import _ann_absent
import dataclasses
import os
import re
from fire_compiler import IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral, EllipsisLiteral, NoneLiteral, IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr, SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr, ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension, VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt, ReturnStmt, RaiseStmt, BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt, ImportStmt, FromImportStmt, IfStmt, WhileStmt, ForStmt, Generator, WithItem, ExceptHandler, FunctionDef, TryStmt, WithStmt, ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt, GlobalStmt, NonlocalStmt, DelStmt, MatchStmt, StructDef, TraitDef, YieldExpr, YieldFromExpr, AwaitExpr, Parser, py_tokenize, _as_str, _as_set, _as_dict, _as_list, _as_int, _pair_key, _ptr_slot_in_range, _as_ident_node, _as_member_node, _as_callexpr_node, _as_funcdef_node, _as_lambda_node, _as_structdef_node, _sms_key
import regex_compile
import mlir
import ownership_destruct
from ownership_check import _block_terminates
from mojo.middle.spread_shared import expand_static_star_call_args
from mojo.middle.types import *  # noqa: F401,F403
from mojo.middle.types import _struct_value_codes  # underscore name: `import *` won't carry it
from mojo.middle.types import _FOREIGN_CALLABLES  # underscore name: `import *` won't carry it
from mojo.middle.types import _elem_name  # underscore name: `import *` won't carry it
from mojo.middle.exprtypes import *  # noqa: F401,F403
from mojo.middle.solvers import *  # noqa: F401,F403
# NO module-level `import gimple_codegen` here: nothing in this file reads
# anything from it (the import's comment claimed "constants used by some
# extracted helpers"; the only two mentions left are prose, at `_lower_slice`'s
# chase note and in `_local_field_types`'s docstring). THIS module was the one
# edge that made the middle tier unreachable-first — `gimple_codegen` imports
# the whole `mojo/backend_gimple/*` tier at its own top level
# (gimple_codegen.py:738) and `mojo/backend_gimple/emit_infra.py` reads `_FC_SEP`
# and friends back out of THIS module at its top level, so entering through any
# middle module ran `gimple_codegen` -> the backend -> back into a half-built
# `infra_infer`:
#
#   ImportError: cannot import name '_FC_SEP' from partially initialized
#   module 'mojo.middle.infra_infer' (most likely due to a circular import)
#
# Only `test_suite.py`'s declared exemption list kept that from being a red. A
# middle module that does need something from `gimple_codegen` imports it at its
# USE SITE, which is what `mojo/backend_gimple/module_gen.py:6727` and `:9368`
# already do for this very module and what `mojo/middle/types.py` does for the
# same reason. The rule in full, and why a function-local `import X` survives
# where `from X import NAME` cannot, is in
# `mojo/middle/methods_shared.py`'s header comment.
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _var_put
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
import mojo.middle.itcursor as itcursor
from mojo.middle.boundnames import bound_name_set

def _type_of(gen, name: str) -> str:
    boxed = getattr(gen, '_boxed_mut_locals', None)
    if boxed and name in boxed and name not in gen._captures:
        # See _seed_mut_captured_local_types: `var_types[name]` holds
        # the POINTER ctype (what the real C declaration needs), but
        # ordinary scalar type-inference (e.g. `count + 1`) must see
        # the pointee type instead, exactly like the async mutable-
        # capture mechanism's own `declared` dict does for the same
        # reason (see _gen_cpp_async_unit's docstring).
        return boxed[name]
    # `var_types` stores the `Type` (stage 4 W2); this is the C-type SPELLING
    # view every expression-type consumer still needs.
    return gimple_ctypes._var_spelling(gen, name, 'int64_t')

def _is_stdlib_source(gen) -> bool:
    """True when the module being compiled is a file under STDLIB_PATH (the
    same prefix test `closures.py` uses to tell a stdlib file from a user's)."""
    import module_loader as _ml
    _path = getattr(gen, '_current_filename', '') or ''
    if not _path:
        return False
    _pfx = os.path.abspath(str(_ml.STDLIB_PATH)).rstrip('/') + '/'
    return os.path.abspath(str(_path)).startswith(_pfx)


def _resolve_type(gen, ann: str | None) -> str:
    if ann == '_MojoFloat8Value':
        return 'int64_t'
    # Known AST node types that map to struct pointers in the C codegen.
    # These are the AST node types from fire_compiler that are represented as
    # struct pointers in the C codegen (see GimpleGen._compiler_preseed_struct_home).
    # Check this FIRST so compiler-internal types like N.FunctionDef are caught
    # before struct_field_types checks which may not have the struct compiled yet.
    _AST_NODE_TYPES = {
        'FunctionDef', 'StructDef', 'TraitDef', 'ClassDef', 'LambdaExpr',
        'CallExpr', 'BinaryOp', 'CompareChain', 'UnaryOp', 'TernaryExpr',
        'MemberExpr', 'IfStmt', 'WhileStmt', 'ForStmt', 'ExprStmt',
        'AssignStmt', 'AugAssignStmt', 'ReturnStmt', 'VarDecl',
        'MultiAssignStmt', 'BreakStmt', 'ContinueStmt', 'PassStmt',
        'AssertStmt', 'RaiseStmt', 'TryStmt', 'WithStmt', 'ComptimeIfStmt',
        'ComptimeForStmt', 'ComptimeVarStmt', 'GlobalStmt', 'NonlocalStmt',
        'DottedLiteral', 'DelStmt', 'MatchStmt', 'MatchCase', 'LambdaExpr',
        'SubscriptExpr', 'SliceExpr', 'Comprehension', 'Generator',
        'IdentExpr', 'IntLiteral', 'FloatLiteral', 'BoolLiteral',
        'EllipsisLiteral', 'NoneLiteral', 'StringLiteral', 'TstringLiteral',
        'ImagLiteral', 'TupleLiteral', 'TupleExpr', 'ListLiteral',
        'ListExpr', 'SetLiteral', 'SetExpr', 'DictLiteral', 'DictExpr',
        'WalrusExpr', 'YieldExpr', 'YieldFromExpr', 'AwaitExpr',
        'IdentExpr', 'EllipsisLiteral', 'DottedLiteral', 'ImagLiteral',
        'NoneLiteral', 'StringLiteral', 'TstringLiteral', 'BoolLiteral',
        'FloatLiteral', 'IntLiteral', 'EllipsisLiteral',
    }
    # Check for compiler-internal AST node types FIRST (before struct_field_types
    # which may not have the struct compiled yet). Handles both bare names and
    # module-qualified names like "N.FunctionDef" or "fire_compiler.FunctionDef".
    if isinstance(ann, str):
        _bare = ann.rsplit('.', 1)[-1] if '.' in ann else ann
        if _bare in _AST_NODE_TYPES:
            return f"{_bare} *"
    # Map a C-keyword struct name (`auto`) to its renamed form so a bare
    # `auto` annotation resolves to the struct registered under `_kw_auto`.
    if isinstance(ann, str):
        ann = gen._c_kw_struct_renames.get(ann, ann)
    # A module-local `alias NAME = <type>`: expand the name to the aliased
    # type's annotation text before any other resolution, recursively with a
    # seen-set so a cycle cannot hang codegen. Only module-local aliases are
    # in scope (gen._type_aliases); unknown names fall through unchanged.
    if isinstance(ann, str):
        _ta = getattr(gen, '_type_aliases', None)
        if _ta:
            _ann_s = ann.strip()
            _seen = set()
            while _ann_s in _ta and _ann_s not in _seen:
                _seen.add(_ann_s)
                _expanded = _ta.get(_ann_s)
                if _expanded is None:
                    break
                _ann_s = str(_expanded).strip()
                if not _ann_s:
                    break
            ann = _ann_s
    # Scope of the generic-struct annotation materializer. It is for a USER
    # module's own annotations (`def read(b: Box[Int])` where `Box` is the
    # program's generic struct): without it the parameter erased to `int64_t`
    # and `b.get()` read a dict-shaped fallback, so the program printed 0 with
    # exit 0. A STDLIB source keeps `_mojo_type`'s answer: its annotations name
    # imported generic structs whose elaboration is not part of that module's
    # contract, and materializing them there recurses — measured:
    # build_stdlib_dylib's module compile -> _resolve_type -> elaborate ->
    # instantiate -> a nested module compile -> _resolve_type again, without
    # end, on `import re`.
    #
    # The ERASED fat-pointer family (`Span`, `ImmSpan`, `MutSpan`,
    # `StringSlice`) is also left alone: its mentions stay the builtin `Span *`
    # C type, and the instance is recorded as a receiver by
    # funcs_shared._erased_note_param_instance (decision A). Materializing it
    # here turned `sort`'s `span: Span[T, origin]` into a struct pointer and
    # the prelude sort printed its input unchanged.
    if (isinstance(ann, str) and '[' in ann
            and not _is_stdlib_source(gen)
            and not any(re.search(r'(?<![\w.])' + _f + r'\s*\[', ann)
                        for _f in gimple_ctypes.ERASED_SPAN_STRUCTS)):
        _mg = getattr(gen, '_materialize_generic_struct_mentions', None)
        if _mg is not None:
            _mat = _mg(ann)
            if _mat != ann:
                ann = _mat
    # Cross-module collision, local-first: when THIS module defines a struct
    # under `ann`'s bare name and that struct is the collision LOSER (its C
    # name is qualified — recorded in `_local_cname_map`), a bare annotation
    # in this module's source means the LOCAL class, not the winner that
    # holds the bare name in the shared `struct_field_types` (measured:
    # analyzer.py's `families: dict[str, Family]` / `-> StackEffect` resolved
    # to parsing.py's `Family(Node)` / `StackEffect(Node)` layouts, so the
    # root-side constructor wrote into the wrong fields and the wrong method
    # table answered the dispatch). A dotted annotation is an explicit module
    # reference (`op: parser.InstDef`) and never remaps.
    if isinstance(ann, str) and '.' not in ann:
        _lcm_r = getattr(gen, '_local_cname_map', None)
        if _lcm_r and ann in _lcm_r:
            return f"{_lcm_r[ann]} *"
    if ann in gen.struct_field_types:
        return f"{ann} *"
    # A module-qualified annotation (`func: gimple_ctypes.FunctionDef` —
    # this compiler's OWN `gimple_gen_resolve.py` source annotates its
    # extracted-helper params this way) parses to the literal dotted text
    # "gimple_ctypes.FunctionDef" (see _walk_type_expr's MemberExpr
    # branch), which never matches `struct_field_types`'s BARE struct-name
    # keys ("FunctionDef") — so an explicitly annotated parameter fell
    # through to the plain int64_t default exactly as if it had no
    # annotation at all. Concrete failure: `_infer_local_var_types(gen,
    # func: gimple_ctypes.FunctionDef)` compiled with `func` as int64_t,
    # so its own `for node in nodes:` isinstance scan (see gimple_gen_
    # stmts.py's _ensure_bool_cond docstring for the sibling half of this
    # investigation) operated on opaque handles and mis-dispatched a real
    # VarDecl into the MultiAssignStmt branch — SIGSEGV in strcmp on a
    # garbage `.targets` field, on virtually any compiled program with at
    # least one local variable.
    if isinstance(ann, str) and '.' in ann:
        _bare = ann.rsplit('.', 1)[-1]
        if _bare in gen.struct_field_types:
            if ' | ' not in ann:
                return f"{_bare} *"
            # A union annotation is NOT one dotted name — the `_bare` above
            # is the LAST member's bare name (measured: CPython
            # Tools/cases_generator's analyzer.py `op: parser.InstDef |
            # parser.Pseudo` resolved to `Pseudo *`, and the body's field
            # reads used Pseudo's offsets on InstDef objects: `op->inputs`
            # answered `kind`, a string, and iterating it segfaulted).
            # When TWO OR MORE non-None members name known structs, no
            # single pointer type has every member's layout, so skip the
            # fast path: the `_mojo_type` union branch below boxes the
            # value to int64_t and every member access lowers to the
            # runtime tag dispatch (`_mojo_dispatch_getattr`), which reads
            # each concrete type's field at its own offsets (the shape
            # analyze_forest's boxed `node` already runs on). A one-struct
            # union (`parser.Node | None`) keeps the fast path — the one
            # struct IS the layout.
            _nsm = 0
            for _up in ann.split(' | '):
                _up = _up.strip()
                if gimple_ctypes.TypeLattice.is_none_type(_up):
                    continue
                if _up.rsplit('.', 1)[-1] in gen.struct_field_types:
                    _nsm += 1
            if _nsm < 2:
                return f"{_bare} *"
    # Dict views materialize as lists in this runtime (`mojo_dict_keys` /
    # `mojo_dict_values` / `mojo_dict_items` all build a MojoList), so a
    # `KeysView[str]` (or Values/Items, bare or module-qualified) annotation
    # is a list type -- resolving it to the int64_t fallback left a
    # generator's `for k in obj.get_names():` lowering to a range-for over
    # an integer (summarize_stats' `get_opcode_names -> KeysView[str]`).
    if isinstance(ann, str):
        _view_base = ann.strip().split('[', 1)[0].strip().rsplit('.', 1)[-1]
        if _view_base in ('KeysView', 'ValuesView', 'ItemsView'):
            return 'MojoList *'
    # _mojo_type is a stateless module-level function with no access to
    # struct_field_types, so a pointer-to-a-known-struct annotation like
    # `UnsafePointer[MoveOnly_Int, MutExternalOrigin]` would otherwise
    # fall through _mojo_type's UnsafePointer branch to its int64_t
    # default, even though the element type IS a real, known struct here.
    if isinstance(ann, str) and '[' in ann:
        base, rest = ann.split('[', 1)
        base = base.strip()
        if base in ('UnsafePointer', 'OwnedPointer', 'ArcPointer', 'Pointer'):
            elem_ann = gimple_ctypes._split_top_level_commas(rest.rstrip(']').strip())[0].strip()
            elem_ann = gen._c_kw_struct_renames.get(elem_ann, elem_ann)
            # Scalar newtypes (Int, UInt8, Bool, ...) ARE real `struct
            # X(...)` definitions in the stdlib and so CAN end up
            # registered in struct_field_types, but the codegen
            # deliberately erases them to raw C scalars everywhere via
            # _TYPE_MAP — that convention must win here, or e.g.
            # alloc[UInt8]'s return type gets wrongly boxed as "UInt8 *"
            # instead of the correct "uint8_t *".
            if elem_ann in gen.struct_field_types and elem_ann not in gimple_ctypes._TYPE_MAP:
                return f"{elem_ann} *"
        # `Scalar[X]` (= `SIMD[X, 1]`): a width-1 SIMD is a plain scalar in C.
        # Resolve X to its scalar C type when it is a known float dtype; keep
        # unknown/unresolvable dtypes conservative (fall through, do not guess).
        if base in ('Scalar', 'SIMD'):
            _parts = gimple_ctypes._split_top_level_commas(rest.rstrip(']').strip())
            _dtok = _parts[0].strip() if _parts else ''
            # Any width: a `SIMD[<float dtype>, N]` value has the dtype's SCALAR
            # C type in this codegen, so N does not change the answer. Width 1
            # used to be the only case resolved, which left `SIMD[dt, 2]` on
            # the int64_t fallback.
            if _dtok:
                def _dtype_ctype(tok):
                    # The ONE resolver: every spelling (tuple, tuple-REPR,
                    # DType./dtype./leading-dot, bare, f32/f64) and the one
                    # table live in types._dtype_token_ctype.
                    return gimple_ctypes._dtype_token_ctype(tok)

                def _resolve_dtype_token(tok):
                    _ct = _dtype_ctype(tok)
                    if _ct is not None:
                        return _ct
                    # comptime-bound local/param name: look up its folded value.
                    if isinstance(tok, str):
                        name = tok.strip()
                        if not name:
                            return None
                        _cv = getattr(gen, '_comptime_vals', None)
                        if _cv and name in _cv:
                            _ct = _dtype_ctype(_cv.get(name))
                            if _ct is not None:
                                return _ct
                        # Some comptime bindings may live on other maps; scan a
                        # few common containers defensively.
                        for _attr in ('_comptime_str_names',):
                            _m = getattr(gen, _attr, None)
                            # _comptime_str_names is a set of names; not a value map.
                            if isinstance(_m, dict) and name in _m:
                                _ct = _dtype_ctype(_m.get(name))
                                if _ct is not None:
                                    return _ct
                    return None

                _sct = _resolve_dtype_token(_dtok)
                if _sct is not None:
                    return _sct
    # Same gap as above, for Mojo's OTHER raw-pointer spelling: `*T`
    # (`fn f(p: *SomeStruct)`), parsed by fire_compiler.py as the literal
    # text "*" + T. `_mojo_type` (module-level, no struct_field_types
    # access) now resolves `*Int8`/`*Int64`/... via its own exact-
    # _TYPE_MAP-key check, but a struct element type needs this
    # instance's struct_field_types the same way the UnsafePointer[...]
    # branch above does — otherwise `*SomeStruct` falls through
    # _mojo_type's fallback to the generic int64_t default, same class
    # of bug as the UnsafePointer[MoveOnly_Int, ...] case this docstring
    # already describes.
    if (isinstance(ann, str) and len(ann) > 1 and ann[0] == '*' and ann[1] != '*'):
        elem_ann = gen._c_kw_struct_renames.get(ann[1:].strip(), ann[1:].strip())
        if elem_ann in gen.struct_field_types and elem_ann not in gimple_ctypes._TYPE_MAP:
            return f"{elem_ann} *"
    _ct = gimple_ctypes._mojo_type(ann)
    # A Python-mode module (a `.py` file — the self-hosted compiler's own
    # source) carries RUNTIME tuples: a `tuple[...]` value is a
    # mark_as_tuple'd container, never the synthesized by-value struct the
    # stdlib's `Tuple[...]` mechanism builds (part 4 — that mechanism needs
    # a `var x: Tuple[...]` struct construction, which `.py` has no spelling
    # for). Erasing the annotation to the struct is what broke the selfhost
    # TU (measured 2026-10-22: elaborate.py's
    # `_find_block_end(lines: list[str], depths: tuple[int, ...], ...)`:
    # the param erased to `MojoTuple_419c82de427b` — no typedef in the TU,
    # `len(depths)` stubbed to 0, and the callsite coerced the real
    # `MojoList *` tuple to the struct — three gcc rejections from one
    # annotation). The container spelling is exactly what every use wants:
    # `len()` -> mojo_list_len, `t[i]` -> mojo_list_get, unpack reads the
    # list-backed tuple (see `_body_builds_struct_tuple`'s note on the
    # bounds() family building RUNTIME tuples).
    if (_ct.startswith('MojoTuple_') and not gimple_ctypes.TypeLattice.ends_with_star(_ct)
            and isinstance(ann, str)
            and ann.strip().split('[', 1)[0].strip() in ('Tuple', 'tuple')
            and (getattr(gen, '_current_filename', '') or '').endswith('.py')):
        return 'MojoList *'
    return _ct


def _definitely_bytes_expr(e, bytes_vars: set, fn_ret_types: dict) -> bool:
    if isinstance(e, StringLiteral) and getattr(e, 'is_bytes', False):
        return True
    if isinstance(e, IdentExpr) and e.name in bytes_vars:
        return True
    if isinstance(e, SliceExpr):
        return _definitely_bytes_expr(e.obj, bytes_vars, fn_ret_types)
    if isinstance(e, BinaryOp) and e.op == '+':
        return (_definitely_bytes_expr(e.left, bytes_vars, fn_ret_types)
                or _definitely_bytes_expr(e.right, bytes_vars, fn_ret_types))
    if not isinstance(e, CallExpr) or not isinstance(e.func, IdentExpr):
        return False
    name = e.func.name
    return name in ('bytes', 'bytearray') or gimple_ctypes.TypeLattice.is_bytes(fn_ret_types.get(name))


def _collect_bytes_locals(nodes: list, fn_ret_types: dict, bytes_vars: set) -> set:
    changed = True
    while changed:
        changed = False
        for node in nodes:
            targets = []
            value = None
            if isinstance(node, AssignStmt):
                targets = [node.target]
                value = node.value
            elif isinstance(node, VarDecl):
                targets = [IdentExpr(node.name)]
                value = node.value
            elif isinstance(node, MultiAssignStmt):
                targets = node.targets
                value = node.value
            if value is not None and _definitely_bytes_expr(value, bytes_vars, fn_ret_types):
                for target in targets:
                    if isinstance(target, IdentExpr) and target.name not in bytes_vars:
                        bytes_vars.add(target.name)
                        changed = True
            elif isinstance(node, IfStmt):
                before = len(bytes_vars)
                _collect_bytes_locals(node.then_body, fn_ret_types, bytes_vars)
                if node.else_body:
                    _collect_bytes_locals(node.else_body, fn_ret_types, bytes_vars)
                _elifs = getattr(node, 'elifs', None) or []
                for _ei in range(len(_elifs)):
                    _collect_bytes_locals(_elifs[_ei][1], fn_ret_types, bytes_vars)
                changed = changed or len(bytes_vars) != before
            elif isinstance(node, (ForStmt, WhileStmt)):
                before = len(bytes_vars)
                _collect_bytes_locals(node.body, fn_ret_types, bytes_vars)
                if node.else_body:
                    _collect_bytes_locals(node.else_body, fn_ret_types, bytes_vars)
                changed = changed or len(bytes_vars) != before
            elif isinstance(node, TryStmt):
                before = len(bytes_vars)
                _collect_bytes_locals(node.body, fn_ret_types, bytes_vars)
                for handler in node.handlers:
                    _collect_bytes_locals(handler.body, fn_ret_types, bytes_vars)
                if node.else_body:
                    _collect_bytes_locals(node.else_body, fn_ret_types, bytes_vars)
                if node.finally_body:
                    _collect_bytes_locals(node.finally_body, fn_ret_types, bytes_vars)
                changed = changed or len(bytes_vars) != before
            elif isinstance(node, WithStmt):
                before = len(bytes_vars)
                _collect_bytes_locals(node.body, fn_ret_types, bytes_vars)
                changed = changed or len(bytes_vars) != before
    return bytes_vars


def _slice_root_is_param(e, param_name: str) -> bool:
    while isinstance(e, (SliceExpr, SubscriptExpr)):
        e = e.obj
    return isinstance(e, IdentExpr) and e.name == param_name


def _has_bytes_destination_param_slice(nodes: list, param_name: str,
                                       bytes_vars: set) -> bool:
    for node in nodes:
        if isinstance(node, (AssignStmt, VarDecl)):
            target = node.target if isinstance(node, AssignStmt) else IdentExpr(node.name)
            if (isinstance(target, IdentExpr) and target.name in bytes_vars
                    and isinstance(node.value, SliceExpr)
                    and _slice_root_is_param(node.value.obj, param_name)):
                return True
        elif isinstance(node, IfStmt):
            if _has_bytes_destination_param_slice(node.then_body, param_name, bytes_vars):
                return True
            if node.else_body and _has_bytes_destination_param_slice(node.else_body, param_name, bytes_vars):
                return True
            _elifs = getattr(node, 'elifs', None) or []
            for _ei in range(len(_elifs)):
                if _has_bytes_destination_param_slice(_elifs[_ei][1], param_name, bytes_vars):
                    return True
        elif isinstance(node, (ForStmt, WhileStmt)):
            if _has_bytes_destination_param_slice(node.body, param_name, bytes_vars):
                return True
            if node.else_body and _has_bytes_destination_param_slice(node.else_body, param_name, bytes_vars):
                return True
        elif isinstance(node, TryStmt):
            if _has_bytes_destination_param_slice(node.body, param_name, bytes_vars):
                return True
            for handler in node.handlers:
                if _has_bytes_destination_param_slice(handler.body, param_name, bytes_vars):
                    return True
            if node.else_body and _has_bytes_destination_param_slice(node.else_body, param_name, bytes_vars):
                return True
            if node.finally_body and _has_bytes_destination_param_slice(node.finally_body, param_name, bytes_vars):
                return True
        elif isinstance(node, WithStmt) and _has_bytes_destination_param_slice(node.body, param_name, bytes_vars):
            return True
    return False


def _is_parser_dataclass_struct(name: str) -> bool:
    """`funcs_shared._is_parser_dataclass_name`, imported at the use site: funcs_shared
    imports this tier at its own top level, so a module-level import here is a cycle."""
    import mojo.middle.funcs_shared as _fs
    return _fs._is_parser_dataclass_name(name)


def _infer_param_types(gen, func: gimple_ctypes.FunctionDef,
                       owner_struct: str | None = None) -> dict[str, str]:
    """Infer parameter types from member accesses and function calls in function body.

    First parameter MUST be named `gen` (it was `_g`): only an unannotated
    first param named exactly `gen`/`self` is typed `GimpleGen *` when this
    compiler compiles its own `gimple*.py` source (see `_selfhost_gen_self_
    param_type` in gimple_gen_funcs.py). Named anything else it is `int64_t`,
    so `gen.struct_field_types` became a boxed getattr, `sorted(...)` over it
    missed the `MojoDict *` branch (`mojo_dict_sorted_keys`, elem `char *`)
    and fell through to the generic `mojo_sorted`, which orders by POINTER.
    Heap addresses vary per run under ASLR, so the struct-evidence match
    below picked a different winner each time and this compiler emitted
    DIFFERENT output for the same input on two consecutive runs — observed
    as `_scan_yield_bearing`/`_as_ident_node`/`_as_funcdef_node`/
    `_detect_generator` flipping between `MojoList *` and `int64_t` params
    (and their mangled symbol suffixes with them).

    If a parameter is accessed with .field, infer it's a struct with that field.
    If a parameter is passed to a known function, infer type from that function.

    `owner_struct`: the StructDef whose method `func` is, when it is one —
    needed ONLY so the decision step below can resolve `self.<member>` AugAssign
    sinks against `gen.struct_field_types`; pure signal collection inside
    analyze_param_usage never touches it (see its Phase 3 memoization note).
    """
    inferred = {}

    # Map builtin/common functions to their first parameter type
    # `len` deliberately excluded: passing a param to `len()` means it's
    # a SIZED CONTAINER (str/list/dict/set/tuple — no single correct C type
    # to default to), not that the param's own type IS `int` —
    # that's len()'s RETURN type, not its argument's type. This entry
    # used to wrongly infer 'int' for any unannotated parameter whose
    # ONLY usage signal was `len(param)` (no subscript/iteration to
    # otherwise identify it as MojoList*/char*), producing a compiled
    # function whose parameter was declared `int` while every real
    # caller passed a genuine pointer (str/list) argument — "passing
    # argument 1 of '<fn>' makes integer from pointer without a cast".
    # Found via Doc/includes/ndiff.py's `def main(args): ... if
    # len(args) != 2: ...` (no subscript/for-loop over `args`
    # anywhere in the function, so `len(args)` was the only signal,
    # and this entry silently won).
    #
    # `print` removed for the IDENTICAL defect with the roles swapped, and it
    # was the worse of the two: `print(x)` says NOTHING about x's type —
    # print accepts a value of any type — so inferring `char *` from it
    # produced
    #
    #   void g (char * x) { mojo_print (x); ... }   /   g ((char *)((void *)1))
    #
    # and `g(1)` strlen'd address 1 and died with SIGSEGV (exit 139), while
    # `g(1.5)` did not even compile. The trigger is narrow because every
    # OTHER spelling of the same body was already right (`print("v=", x)`,
    # `print(str(x))`, `print(x + 1)`, `return x`): the parameter's ONLY use
    # being a bare `print` argument. The string call site is unaffected
    # because a `char *` parameter is still reached by the call-site
    # unanimity contract (Pass 1.3d in module_gen.py) and by the
    # string-only-evidence rules below, so removing the entry trades a crash
    # for nothing at all.
    #
    # `str` removed for the same reason as `print`: `str(x)` accepts a value
    # of any type, and inferring a 32-bit `int` from it truncated every
    # pointer that reached such a parameter -- `_elem_ann_consider(out, tgt,
    # ann)`, whose only use of `ann` is `str(ann)`, received the annotation
    # string's address cut to 32 bits, and the compiled compiler recovered no
    # GimpleGen set/list field element type at all.
    BUILTIN_PARAM_TYPES = {
        'open': 'char *',
        'mojo_open_file': 'char *',
    }


    # Methods that exist ONLY on Python str (never on list/dict/set), so a
    # `param.method(...)` call using one of these unambiguously identifies
    # `param` as a string even when it's also subscripted/sliced elsewhere
    # in the same function (e.g. `src[i]`, `src[a:b]`) — which otherwise
    # looks identical to list/sequence indexing to this analysis. Without
    # this, any unannotated closure parameter that is both subscripted
    # AND string-only-method-called (a very common shape for hand-rolled
    # char-by-char scanners, e.g. fire_compiler.py's own
    # `replace_multiline_strings(src)`) was inferred as `MojoList *`
    # instead of `char *`. That produced a compiled function whose `src`
    # parameter was declared as a MojoList* while the caller actually
    # passed a raw `char *` — every `src[i]` then lowered to
    # `mojo_list_get_int(src, i)`, which dereferences the char* as if it
    # were a MojoList struct pointer and reads garbage/crashes
    # (EXC_BAD_ACCESS) on real input. Found via `stage2/mojo --dump`
    # segfaulting in `mojo_list_get_int` called from
    # `py_tokenize_replace_multiline_strings`, with the faulting address
    # literally spelling out the first bytes of the source file's text —
    # proof `src`'s raw string bytes were being read as a pointer.
    # The set itself is `mojo.middle.types.is_string_only_method`'s, shared
    # with the codegen's method dispatch on an unknown-kind receiver.

    # Methods that exist ONLY on Python dict (never on list/set), so a
    # `param.method(...)` call using one of these unambiguously identifies
    # the param as a dict — same reasoning as STRING_ONLY_METHODS above.
    # Found via Tools/unicode/gencodec.py's `marshalmap(name, map,
    # marshalfile)`: the param's ONLY use is `for e,(u,c) in map.items():`,
    # and the bare member-access struct inference below matched the single
    # registered struct that happens to have an `items` FIELD — WithStmt,
    # an unrelated internal AST node (`WithStmt.items: list`) — typing the
    # param `WithStmt *`. Every real dict argument then flowed through a
    # wrong-struct signature, `.items()` fell to opaque runtime dispatch,
    # and the pair loop ran zero times (mojo_unsupported_iter).
    # `get` belongs here for the same reason as the other four: among this
    # runtime's builtin containers only a dict has it (list/set/tuple/str
    # do not), so `param.get(...)` is unambiguous "param is a dict"
    # evidence. A struct that happens to define its own `get` method is not
    # misidentified by adding it here, because `called_methods` (below) keeps
    # every method name out of the accessed-field struct match.
    DICT_ONLY_METHODS = {'items', 'keys', 'values', 'setdefault', 'get'}
    # Of DICT_ONLY_METHODS, the ones whose dict builtin REQUIRES at least
    # one argument: a call of such a method with zero arguments (e.g.
    # param.get()) is a Python TypeError on a real dict, so it is evidence
    # the receiver is NOT a dict (the zero-arg call names a struct
    # method, or the program is broken).
    _DICT_ONLY_METHODS_REQUIRING_ARG = {'setdefault', 'get'}

    # Builtins that ITERATE their arguments. A param handed to one of these
    # is a container, and that is as much evidence as `for x in param:` or
    # `param[i]`. `len` is deliberately absent: it takes any sized object
    # (str/list/dict/set/tuple), so it identifies no particular container --
    # the same reason it is excluded from BUILTIN_PARAM_TYPES below. `map`
    # is here because its arguments are lazy iterables rather than
    # containers in every call, but in the shape this fires on (a numeric
    # kernel) they are being consumed element-wise and the caller passes a
    # real list.
    #
    # `min`/`max`/`divmod`/`round` are here for their ONE-argument form only,
    # and `_SCALAR_ARITY_BUILTINS` below is what keeps that true — see its own
    # comment for why the arity test is not optional.
    _ITERABLE_CONSUMING_BUILTINS = {
        'map', 'zip', 'enumerate', 'sorted', 'reversed', 'iter',
        'list', 'tuple', 'set', 'frozenset', 'sum', 'any', 'all',
        'min', 'max', 'divmod', 'round',
    }

    # Builtins in `_ITERABLE_CONSUMING_BUILTINS` whose MULTI-argument form
    # consumes SCALARS and never iterates anything.
    #
    # Python's own arity rule: `max(iterable, ...)` is the reduce form and
    # does consume the argument; `max(a, b)` is `a if a > b else b` and
    # touches neither argument as a container. So the set membership above is
    # only half the question — it is necessary but not sufficient, and
    # treating it as sufficient types a SCALAR parameter as `MojoList *`.
    #
    # Real, and a hard compile error rather than an imprecision:
    # `Lib/zipfile/__init__.py:1180`'s `n = max(n, self.MIN_READ_SIZE)`
    # inside `ZipExtFile._read1` typed `n` as `MojoList *`, so the emitted
    # signature was `int64_t __GIMPLE ZipExtFile__read1 (ZipExtFile * self,
    # MojoList * n)` and the `max(n, ...)` call hit
    # "too many arguments to function 'mojo_max'; expected 1, have 2"
    # (`mojo_max`'s runtime prototype is the single-iterable
    # `int64_t mojo_max(void *args)`). Reduced to a self-contained repro:
    #
    #     class R:
    #         MIN_READ_SIZE = 4096
    #         def _read1(self, n):
    #             n = max(n, self.MIN_READ_SIZE)   # n: MojoList *, so the
    #             return n                          # 2-arg max() is a hard error
    #     R()._read1(3)
    #
    # `divmod(a, b)` and `round(x, n)` are the same shape and are listed for
    # the same reason; they are corrected here rather than when they are
    # first hit, because the rule is one rule and a partial list of names is
    # how the original defect survived.
    _SCALAR_ARITY_BUILTINS = frozenset(('min', 'max', 'divmod', 'round'))

    # Methods that exist ONLY on Python `bytes` (never on str/list/dict/set):
    # `.decode()` turns bytes into str, `.hex()` renders bytes as an ASCII
    # hex string. Neither name is shared with any str/list method this
    # analysis already keys on, so `param.decode(...)` / `param.hex()` is
    # unambiguous "param is bytes" evidence — the only body-usage signal
    # conservative enough to act on (indexing / `in` / `+` / iteration all
    # look identical to str/list and must NOT flip a param to bytes).
    BYTES_ONLY_METHODS = {'decode', 'hex'}

    def analyze_param_usage(nodes: list, param_name: str):
        """Analyze how a parameter is used in a list of statements."""
        accessed_fields = set()
        # Members CALLED as methods on the param (`param.items(...)`) —
        # method dispatch, distinct from bare field reads. Consulted to keep
        # every method name out of the struct-field match below, for the
        # WithStmt.items reason documented at DICT_ONLY_METHODS. This used to
        # record only the builtin-container method names
        # (append/extend/.../keys/values/items/get/update/setdefault/add/
        # discard), which left the other str-only and bytes-only names able to
        # poison the evidence set; see the `called_methods.add` site.
        called_methods: set = set()
        # Each entry is `function_name + _FC_SEP + str(arg_index)` — a
        # composite STRING, deliberately NOT a `(name, idx)` 2-tuple: a
        # tuple round-trips its `str` slot through an int64_t box on the
        # self-hosted path, after which `name == 'isinstance'` compared a
        # pointer to a string (and SIGSEGV'd in `_str_hash` when the pointer
        # was a small erased value). `_FC_SEP` is U+001F, not `\x00`: NUL
        # would be swallowed by `mojo_str_cat`'s `strlen`, collapsing the
        # separator on the compiled path so `.split()` could not recover the
        # index.
        function_calls = []
        # The boolean usage signals live in ONE mutable dict rather than as
        # separate `nonlocal` scalars: the nested `scan_expr`/`scan_nodes`/
        # `_track_derivation` closures mutate them, and a container captured
        # by reference propagates cleanly at any nesting depth in the
        # self-hosted backend, where a `nonlocal` SCALAR mut-capture across
        # two closure levels does not (it silently lost every write, so
        # every unannotated container/string parameter mis-inferred as
        # int64_t — the root of self-hosted param-inference weakness).
        _F: dict = {}
        # `is_subscripted`  : parameter used with `[...]`
        # `is_string_method`: `param.<str-only-method>(...)` called
        # `is_dict_method`  : `param.<dict-only-method>(...)` called
        # `is_iterated`     : parameter used as a for-loop iterable
        # Track if a single-character subscript of the param (`param[i]`,
        # directly or via a local it was assigned to, e.g. `c = param[i]`)
        # is ever compared against a string literal (`c == '"'`) — a
        # single char of a real Python list would be some non-string
        # element, never legitimately `==`-compared to a quote-character
        # string literal, so this is as unambiguous a "param is a string"
        # signal as a str-only method call, just one indirection removed.
        # Found chasing gimple_codegen's `_lower_slice`/`_decode_str_
        # literal_text` quote-corruption bug back to its real source:
        # fire_compiler.py's own `_strip_string_prefix_and_quotes(raw)`
        # does `prefix, rest = raw[:n], raw[n:]` (rest is a SLICE of the
        # param, one step removed) then `first = rest[0]; ... if first ==
        # '"' or first == "'": ...` (first is a subscript of THAT, two
        # steps removed) — no str-only method call anywhere, so `raw`
        # (only ever subscripted/sliced, directly or transitively) got
        # inferred as MojoList*, and the caller's real char* argument got
        # force-cast to a MojoList* pointer, corrupting every
        # self-hosted string literal whose own content happens to
        # start/end with a quote. Needs to trace through that whole
        # subscript-of-a-slice-of-the-param chain, not just a single hop.
        # Every local known to hold a value sliced/subscripted (directly
        # or transitively) FROM the param — `derived_from_param` answers
        # "does this trace back to the param at all", `single_char_vars`
        # (a subset) answers "and is this specific derivation a single
        # CHARACTER (non-slice subscript), not another substring".
        derived_from_param: set = {param_name}
        single_char_vars: set = set()
        # Locals assigned `list(<param>)` or `<param>` itself — a later
        # `for k in names: param[k]` subscript is a string-keyed dict access
        # (iterating a dict yields its keys, which are char* here).
        derived_from_list_param: dict[str, str] = {}
        # Dict-vs-list disambiguation signals for the param's own
        # subscripts. This runtime has exactly two subscriptable
        # containers — MojoList (int64_t indices) and MojoDict (char*
        # keys) — so a subscript whose KEY is provably a string is
        # impossible for a real list and identifies the param as a dict
        # (Lib/test/support/__init__.py's
        # `set_sanitizer_env_var(env, option)`: `env[name] += f':{option}'`
        # with `name` iterating a tuple of string literals was inferred
        # MojoList*, and the store emitted mojo_list_set_int with a char*
        # key/value — hard -Wint-conversion errors). Any OTHER subscript
        # key (int literal, arithmetic, unknown identifier) or any slice
        # keeps the historical sequence interpretation.
        str_vars: set = set()
        # DESIGN.html R4: a THIRD state alongside "provably a string"
        # (str_vars/_expr_is_stringish) and "provably NOT a string"
        # (int_vars/_expr_is_definitely_not_stringish) — a key this
        # analysis simply cannot classify either way must stay UNKNOWN and
        # carry no signal, never get folded into "not a string" (which the
        # subscript-key veto below used to do, via a plain `else:` on
        # `_expr_is_stringish`). See _expr_is_definitely_not_stringish's
        # own docstring for why this matters.
        int_vars: set = set()
        # Hoisted alias, NOT `gen.func_return_types` read directly inside
        # `_expr_is_stringish` below: the nested scanners close over plain
        # LOCALS of this function fine (`str_vars` does), but a nested
        # function reaching for the enclosing `gen` PARAMETER does not
        # survive self-hosting -- the lifted closure body compiled to
        # "error: 'gen' undeclared (first use in this function)". Explicit
        # `: dict` for the same reason the other hoisted-closure captures
        # in this codebase carry one (an unannotated captured dict/set
        # comes back untyped in the lifted function's signature).
        _fn_ret_types: dict = gen.func_return_types
        # `self.<member> += <param-derived value>` sinks (root ident name,
        # member name). An augmented assignment whose RHS involves the param
        # is real Python string/list CONCATENATION-INTO evidence, but the
        # scan itself can't tell a str sink from a list sink — only the
        # decision step can, by resolving the member's declared ctypes
        # against struct_field_types (populated from the class's own
        # `self.<member> = <init>` assignments by gen_module's
        # _collect_self_assigns pass). Collected here as pure names; judged
        # there.
        aug_member_targets: dict = {}

        def _is_param_ident(e) -> bool:
            """`e` is a bare read of this parameter. Routes the boxed AST
            handle through `_as_ident_node` so `.name` is a direct field
            load, not a `_mojo_dispatch_getattr` on an int64_t — an
            unguarded `e.name == param_name` here compared a pointer to a
            string and made the subscript / iteration / string-method
            signals for e.g. `py_tokenize.replace_multiline_strings`'s
            `src` register on some runs and not others, flipping the
            param's ctype run to run."""
            return (isinstance(e, gimple_ctypes.IdentExpr)
                    and _as_ident_node(e).name == param_name)

        def _expr_mentions_param(e):
            """Does expression `e` involve `param_name` directly (a bare
            identifier read, or a subscript/slice OF one)? Deliberately
            shallower than a full walk: concatenation sinks take simple
            values (`self._val += data`, `... += data[0:n]`), and every
            extra shape widened here would widen what counts as "param
            flows into this sink" without adding real certainty."""
            if isinstance(e, gimple_ctypes.IdentExpr):
                return _as_ident_node(e).name == param_name
            if isinstance(e, gimple_ctypes.SliceExpr):
                return (_expr_mentions_param(e.obj)
                        or (e.start is not None and _expr_mentions_param(e.start))
                        or (e.stop is not None and _expr_mentions_param(e.stop)))
            if isinstance(e, gimple_ctypes.SubscriptExpr):
                return (_expr_mentions_param(e.obj)
                        or _expr_mentions_param(e.index))
            if isinstance(e, gimple_ctypes.BinaryOp):
                return (_expr_mentions_param(e.left)
                        or _expr_mentions_param(e.right))
            if isinstance(e, gimple_ctypes.UnaryOp):
                return _expr_mentions_param(e.operand)
            return False

        def _const_fold_str(e):
            """The literal text of `e` when it is plainly a string literal.

            Deliberately not a real constant folder: this pre-pass has no
            value table, and every use here (a struct format string) is a
            literal in practice. Returns None rather than guessing, so a
            computed format simply contributes no evidence instead of
            wrong evidence.
            """
            if isinstance(e, gimple_ctypes.StringLiteral) and not e.is_bytes:
                return e.value
            return None

        def _expr_is_stringish(e):
            if isinstance(e, gimple_ctypes.StringLiteral):
                return True
            if isinstance(e, gimple_ctypes.TstringLiteral):
                return True
            if isinstance(e, gimple_ctypes.IdentExpr) and e.name in str_vars:
                return True
            # A call to a function whose RESOLVED return type is already
            # known to be `char *` is just as provably a string as a
            # literal — `gen.func_return_types` is populated from real
            # `-> str` annotations/inference, so this is genuine type
            # resolution, not a name whitelist. Without it, the ONLY
            # string-key evidence this analysis accepted was a literal
            # (or a local bound directly to one), so `d[_as_str(x)]` and
            # `k = _as_str(x); d[k]` both read as "key is not provably a
            # string" -> is_nondict_key_subscripted -> the param fell to
            # the `MojoList *` default below.
            #
            # That is exactly how ast_rewriter.py's `match_pattern
            # (pat, term, bindings)` got `MojoList * bindings`: its four
            # subscripts are `bindings[_vn]` (x2, `_vn = _as_str
            # (pat.name)`) and `bindings[_as_str(pat.tail...)]` (x2).
            # Callers pass a real `{}`, so codegen emitted
            # `(MojoList *)mojo_dict_new ()` and lowered every
            # `bindings[k]` to `mojo_list_get_int`/`mojo_list_set_int`.
            # Those index `((MojoList *)dict)->data[key_ptr]`, i.e.
            # `dict->slots + 8 * (int64_t)"key"` — ~34GB past the slot
            # array — so `MOJO_NO_SHIM=1 ./mojoc fire.py --dump-full`
            # took SIGBUS on fire.py's own line 27 (`os.environ['PATH']
            # = ...`, the one statement that reaches
            # `_rewrite_assign_stmt`) 200/200 runs, before writing any
            # output at all. Same class as the `src[i]` ->
            # `mojo_list_get_int(src, i)` char*-as-list bug already
            # described in this function's STRING_ONLY_METHODS note.
            if (isinstance(e, gimple_ctypes.CallExpr)
                    and isinstance(e.func, gimple_ctypes.IdentExpr)
                    and gimple_ctypes.TypeLattice.is_cstr(_fn_ret_types.get(
                        _as_ident_node(e.func).name))):
                return True
            return False

        def _expr_is_definitely_not_stringish(e):
            """DESIGN.html R4's third state: PROVABLY not a string (a real
            int literal, arithmetic on one, or a local bound to one) — as
            opposed to merely "not proven to be a string" (which also
            covers keys this analysis just cannot see through, e.g. a
            function parameter or an opaque call result). Only THIS
            predicate may veto the dict-key conclusion below; a genuinely
            unknown key must contribute no signal either way, or an
            unrelated unprovable key on one dict access wrongly overrides
            real string evidence from every other access to the same
            param (the exact bug class already fixed once for the
            evidence side in `_expr_is_stringish`; this is its mirror on
            the veto side)."""
            if isinstance(e, gimple_ctypes.IntLiteral):
                return True
            if (isinstance(e, gimple_ctypes.UnaryOp)
                    and isinstance(e.operand, gimple_ctypes.IntLiteral)):
                return True
            if (isinstance(e, gimple_ctypes.BinaryOp)
                    and e.op in ('+', '-', '*', '//', '%', '<<', '>>', '&', '|', '^')
                    and (_expr_is_definitely_not_stringish(e.left)
                         or _expr_is_definitely_not_stringish(e.right))):
                return True
            if isinstance(e, gimple_ctypes.IdentExpr) and e.name in int_vars:
                return True
            return False

        def _is_single_char_literal(e):
            return isinstance(e, gimple_ctypes.StringLiteral) and len(e.value) <= 3  # quotes + <=1 char

        def scan_expr(expr):
            """Recursively scan an expression."""
            if isinstance(expr, gimple_ctypes.Comprehension):
                # A list/set/dict/generator comprehension embedded inside
                # an expression (`sum(x**2 for x in values)`,
                # `[f(v) for v in values]` used as a call argument, ...)
                # has a structurally different shape (`.generators[i].
                # iterable`/`.element`/`.conditions`, not simple nested
                # expression fields) that this dispatch never recursed
                # into at all -- `values` being the comprehension's own
                # iterable was silently invisible to this whole
                # analysis, so a parameter used ONLY this way (no plain
                # `for x in values:` statement, no direct subscript)
                # got no type signal and defaulted to int64_t while
                # every real caller passed a genuine MojoList* — found
                # via Tools/lockbench/lockbench.py's `jains_fairness
                # (values)`, whose only two uses of `values` are
                # `sum(values)`/`len(values)` (no signal either, same
                # class of gap `len()` was already excluded from) and
                # `sum(x**2 for x in values)` (this exact shape).
                for gen in expr.generators:
                    if _is_param_ident(gen.iterable):
                        _F['is_iterated'] = True
                    scan_expr(gen.iterable)
                    for cond in (gen.conditions or []):
                        scan_expr(cond)
                if expr.value is not None:
                    scan_expr(expr.value)
                scan_expr(expr.element)
            elif isinstance(expr, gimple_ctypes.SubscriptExpr):
                # Check if the base (after unwrapping nested subscripts) is the parameter
                base = expr.obj
                while isinstance(base, gimple_ctypes.SubscriptExpr):
                    base = base.obj
                if _is_param_ident(base):
                    _F['is_subscripted'] = True
                    if _expr_is_stringish(expr.index):
                        _F['is_str_key_subscripted'] = True
                    elif _expr_is_definitely_not_stringish(expr.index):
                        _F['is_nondict_key_subscripted'] = True
                    # else: key is genuinely unprovable either way — no
                    # signal (DESIGN.html R4; previously this `else`
                    # branch folded "unknown" into "not a string", which
                    # could veto real string evidence from every OTHER
                    # subscript on the same param).
                scan_expr(expr.obj)
                scan_expr(expr.index)
            elif isinstance(expr, gimple_ctypes.SliceExpr):
                # Slicing a param means it is an indexable sequence, same as subscript.
                if _is_param_ident(expr.obj):
                    _F['is_subscripted'] = True
                    _F['is_nondict_key_subscripted'] = True
                scan_expr(expr.obj)
                if expr.start is not None: scan_expr(expr.start)
                if expr.stop is not None: scan_expr(expr.stop)
            elif isinstance(expr, gimple_ctypes.MemberExpr):
                if _is_param_ident(expr.obj):
                    accessed_fields.add(_as_str(_as_member_node(expr).member))
                scan_expr(expr.obj)
            elif isinstance(expr, gimple_ctypes.BinaryOp):
                if expr.op == '==':
                    # Indexed, NOT `for a, b in (...)` — a multi-target
                    # unpack over a tuple of AST-node pairs boxes both
                    # slots to int64_t on the self-hosted path (the same
                    # trap already fixed for the dispatch-cdecl reconcile
                    # loop and the module-global scan; see those commits),
                    # after which `isinstance(a, ...)` is always False and
                    # `is_char_compared` never gets set. Confirmed via
                    # unescape_c.py's `next_char == '\\'`-style char
                    # compares flipping the enclosing param's inferred type
                    # between `char *` (shim) and `MojoList *` (self-host).
                    _eq_pairs = ((expr.left, expr.right), (expr.right, expr.left))
                    for _pi in range(2):
                        a = _eq_pairs[_pi][0]
                        b = _eq_pairs[_pi][1]
                        is_direct = (isinstance(a, gimple_ctypes.SubscriptExpr)
                                     and not isinstance(a.index, gimple_ctypes.SliceExpr)
                                     and isinstance(a.obj, gimple_ctypes.IdentExpr)
                                     and a.obj.name in derived_from_param)
                        is_indirect = isinstance(a, gimple_ctypes.IdentExpr) and a.name in single_char_vars
                        if (is_direct or is_indirect) and _is_single_char_literal(b):
                            _F['is_char_compared'] = True
                if expr.op == 'in' and isinstance(expr.right, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)):
                    # `path[0] in ('.', ...)`: an element of the parameter tested
                    # against single-character string literals is a character of a
                    # string, exactly as `path[0] == '.'` is (Lib/glob.py's
                    # `_ishidden`).
                    _a_in = expr.left
                    if (isinstance(_a_in, gimple_ctypes.SubscriptExpr)
                            and not isinstance(_a_in.index, gimple_ctypes.SliceExpr)
                            and isinstance(_a_in.obj, gimple_ctypes.IdentExpr)
                            and _a_in.obj.name in derived_from_param):
                        for _el in expr.right.elements:
                            if _is_single_char_literal(_el):
                                _F['is_char_compared'] = True
                if expr.op == '+':
                    # `param + <string literal>` / `<string literal> +
                    # param` (directly, or through a local already known
                    # to hold a string) — real Python str concatenation,
                    # which only type-checks when BOTH operands are
                    # strings, so the param is one. Unambiguous even when
                    # the param is ALSO subscripted elsewhere (a list
                    # element + str would be a TypeError in real Python).
                    # Found via Lib/ctypes/macholib/dyld.py's `_inject`
                    # generator: `yield path[:-len('.dylib')] + suffix +
                    # '.dylib'` — `suffix` had no other string signal (no
                    # str-only method call, no subscript) and defaulted
                    # to int64_t, so the coroutine body's co_yield hit
                    # "invalid conversion from 'int64_t' to 'char*'".
                    # Indexed, NOT `for _a, _b in (...)` — same self-hosted
                    # boxed-2-tuple-unpack trap as the `==` case just above.
                    _add_pairs = ((expr.left, expr.right), (expr.right, expr.left))
                    for _pi in range(2):
                        _a = _add_pairs[_pi][0]
                        _b = _add_pairs[_pi][1]
                        if not _is_param_ident(_a):
                            continue
                        if _expr_is_stringish(_b):
                            _F['is_string_method'] = True
                        elif (isinstance(_b, gimple_ctypes.IdentExpr)
                                and _as_ident_node(_b).name != param_name
                                and _as_ident_node(_b).name in str_vars):
                            _F['is_string_method'] = True
                scan_expr(expr.left)
                scan_expr(expr.right)
            elif isinstance(expr, gimple_ctypes.CompareChain):
                for o in expr.operands: scan_expr(o)
            elif isinstance(expr, gimple_ctypes.UnaryOp):
                scan_expr(expr.operand)
            elif isinstance(expr, gimple_ctypes.CallExpr):
                # Track which functions this parameter is passed to
                if isinstance(expr.func, gimple_ctypes.IdentExpr):
                    func_name = _as_ident_node(expr.func).name
                    for i, arg in enumerate(expr.args):
                        if (isinstance(arg, gimple_ctypes.IdentExpr)
                                and _as_ident_node(arg).name == param_name):
                            function_calls.append(_as_str(func_name) + _FC_SEP + str(i))
                            # Passing the param to one of the builtins that
                            # CONSUME an iterable is iteration evidence, the
                            # same class of signal as a for-loop target or a
                            # subscript. Without it a param used only as
                            # `sum(map(mul, w, x))` has no signal at all and
                            # falls to the int64_t default, so a caller
                            # passing a real list hits "invalid operands to
                            # binary *" (real: a Linear-layer forward whose
                            # input vector reached it only through map()).
                            #
                            # `len(expr.args) > 1` is load-bearing for the
                            # scalar-arity builtins: `max(a, b)`/`min(a, b)`/
                            # `divmod(a, b)`/`round(x, n)` compare their
                            # arguments and iterate nothing, so treating
                            # membership alone as iteration evidence types a
                            # scalar param as `MojoList *` — which is a hard
                            # compile error, not an imprecision, because the
                            # 2-arg `max` then lowers to the single-iterable
                            # `mojo_max(void *args)`. See
                            # `_SCALAR_ARITY_BUILTINS`'s own comment and
                            # COMPILE_FAIL_zipfile___init__.
                            if (func_name in _ITERABLE_CONSUMING_BUILTINS
                                    and not (func_name in _SCALAR_ARITY_BUILTINS
                                             and len(expr.args) > 1)):
                                _F['is_iterated'] = True
                elif isinstance(expr.func, gimple_ctypes.MemberExpr):
                    # `struct.pack("<f", x)`: a statically-known format code
                    # of 'f'/'d' at the param's own position says the param
                    # IS a float, which is the only float evidence some
                    # functions have. `bf16(x)` is exactly that case: its
                    # body compares x only against float CONSTANTS
                    # (`x > FP32_MAX`, `x == INF`) and never does float
                    # arithmetic on it, so the param had no signal at all
                    # and fell to int64_t — the caller then passed a double
                    # through an int64_t parameter and the rounding loop
                    # lost its input. The code comes from the same
                    # centralized format analysis the unpack side uses
                    # (mojo/middle/types.py), so pack and unpack cannot
                    # disagree about what a format means.
                    _sf = _as_member_node(expr.func)
                    if (_sf.obj is not None
                            and isinstance(_sf.obj, gimple_ctypes.IdentExpr)
                            and _as_ident_node(_sf.obj).name == 'struct'
                            and _sf.member in ('pack', 'pack_into')
                            and expr.args):
                        _sfcodes = _struct_value_codes(
                            _const_fold_str(expr.args[0]))
                        if _sfcodes:
                            _sfoff = 1 if _sf.member == 'pack' else 3
                            for _si in range(_sfoff, len(expr.args)):
                                _sarg = expr.args[_si]
                                if (isinstance(_sarg, gimple_ctypes.IdentExpr)
                                        and _as_ident_node(_sarg).name == param_name
                                        and (_si - _sfoff) < len(_sfcodes)
                                        and _sfcodes[_si - _sfoff] in 'fd'):
                                    _F['is_float_arg'] = True
                    # `_as_member_node`: `expr.func` is a chained expr, which
                    # the self-hosted backend does not narrow through
                    # `isinstance`, so every `.obj`/`.member` read below would
                    # otherwise lower to `_mojo_dispatch_getattr` on an
                    # int64_t and compare a pointer to a string — the
                    # `src.find(...)` string-method evidence for
                    # `py_tokenize.replace_multiline_strings`'s `src` then
                    # registered on some runs and not others, flipping the
                    # param's ctype (char * <-> int64_t) run to run.
                    _efunc = _as_member_node(expr.func)
                    _efunc_obj = _efunc.obj
                    _efunc_obj_name = (_as_ident_node(_efunc_obj).name
                                       if isinstance(_efunc_obj, gimple_ctypes.IdentExpr)
                                       else None)
                    # Method-call evidence is recognized through a SLICE or
                    # SUBSCRIPT of the param too (`s[:-1].split(",")`,
                    # ftplib.py's mlsd): Python str methods return strs, so
                    # calling one on any slice/subscript chain rooted at the
                    # param proves the root is a string exactly as strongly
                    # as a direct call — previously only the DIRECT
                    # `param.method(...)` shape was recognized, so a param
                    # whose only string evidence was indirect fell through
                    # to the subscript/slice default below and got inferred
                    # MojoList*.
                    _meth_recv = _efunc_obj
                    while isinstance(_meth_recv, (gimple_ctypes.SubscriptExpr,
                                                  gimple_ctypes.SliceExpr)):
                        _meth_recv = _meth_recv.obj
                    # param.<str-only-method>(...) — see STRING_ONLY_METHODS
                    # comment above: unambiguous evidence param is a string,
                    # even if it's also subscripted elsewhere.
                    if (_efunc_obj_name == param_name
                            and gimple_ctypes.is_string_only_method(_efunc.member)):
                        _F['is_string_method'] = True
                    # param.<bytes-only-method>(...) — unambiguous "param is
                    # bytes" (see BYTES_ONLY_METHODS).
                    if ((_efunc_obj_name == param_name
                            or (_meth_recv is not _efunc_obj
                                and isinstance(_meth_recv, gimple_ctypes.IdentExpr)
                                and _as_ident_node(_meth_recv).name == param_name))
                            and _efunc.member in BYTES_ONLY_METHODS):
                        _F['is_bytes_method'] = True
                    # <slice/subscript-of-param>.<str-only-method>(...) —
                    # the indirect twin just above.
                    if (_meth_recv is not _efunc_obj
                            and isinstance(_meth_recv, gimple_ctypes.IdentExpr)
                            and _as_ident_node(_meth_recv).name == param_name
                            and gimple_ctypes.is_string_only_method(_efunc.member)):
                        _F['is_string_method'] = True
                    # param.<dict-only-method>(...) — same unambiguous
                    # "param is a dict" evidence (see DICT_ONLY_METHODS).
                    # dict.get/setdefault/pop each require at least one
                    # argument, so a zero-arg call like param.get() is
                    # evidence the receiver is NOT a dict (dict.get() with
                    # no key is a Python TypeError). Only treat the call as
                    # dict evidence when an argument is present;
                    # items/keys/values/update may legally be called with no
                    # args and remain unambiguous dict evidence.
                    if _efunc_obj_name == param_name:
                        if (_efunc.member in DICT_ONLY_METHODS
                                and (_efunc.member not in _DICT_ONLY_METHODS_REQUIRING_ARG
                                     or len(expr.args) > 0)):
                            _F['is_dict_method'] = True
                        # EVERY method called on the param is recorded as
                        # method dispatch, not as a FIELD read — not just the
                        # builtin-container names. `param.<m>(...)` is a
                        # CallExpr whose `func` is a MemberExpr, and
                        # `scan_expr(expr.func)` walks that MemberExpr
                        # through the generic branch, which adds `<m>` to
                        # `accessed_fields`. So without this, a method call
                        # POISONED the very counter the struct-inference
                        # branch gates on (`len(fields_accessed) > 0`): a
                        # method-only receiver looked like a struct with a
                        # field named after the method, matched no registered
                        # struct, and the param fell all the way through to
                        # the name-based fallbacks below. Concretely `find` —
                        # a str-only method whose name is in no struct — was
                        # supposed to reach the string branch at the bottom
                        # of this function and instead saw a non-empty
                        # `fields_accessed`, so the `len(...) == 0` guard
                        # there blocked it and the param defaulted to
                        # int64_t. Restricting the record to the
                        # builtin-container method names is what left
                        # `find`, `format`, `lower`, `upper`, `join`, ...
                        # able to do that; there is no shape for which a name
                        # called as a method is also evidence of a field of
                        # that name.
                        called_methods.add(_efunc.member)
                    # Handle re.sub(pattern, fn, src) → src (index 2) is char*
                    if (_efunc_obj_name == 're'
                            and _efunc.member == 'sub'
                            and len(expr.args) >= 3):
                        _a2 = expr.args[2]
                        if (isinstance(_a2, gimple_ctypes.IdentExpr)
                                and _as_ident_node(_a2).name == param_name):
                            function_calls.append('__re_sub_src' + _FC_SEP + '2')
                    # os.path.*(param, ...) — basename/splitext/expanduser/
                    # abspath/dirname/exists/join all take char* path
                    # arguments (see the os.path.* block in lower_expr).
                    # Not tracked before: a MemberExpr call func (anything
                    # but the re.sub special case above) was silently
                    # ignored here, so a parameter *only* ever used as
                    # os.path.basename(param) got no type hint at all and
                    # defaulted to int64_t. Real bug found via
                    # build_executable(input_file, ...) in fire.py, where
                    # input_file is used via
                    # os.path.basename(os.path.splitext(input_file)) —
                    # the parameter held a real char* pointer throughout,
                    # just declared with the wrong C type, so print(x)
                    # showed a raw address instead of the string.
                    elif (isinstance(_efunc_obj, gimple_ctypes.MemberExpr)
                            and isinstance(_as_member_node(_efunc_obj).obj, gimple_ctypes.IdentExpr)
                            and _as_ident_node(_as_member_node(_efunc_obj).obj).name == 'os'
                            and _as_member_node(_efunc_obj).member == 'path'
                            and _efunc.member in (
                                'basename', 'splitext', 'split', 'splitdrive',
                                'splitroot', 'expanduser',
                                'abspath', 'dirname', 'exists', 'join')):
                         for i, arg in enumerate(expr.args):
                             if (isinstance(arg, gimple_ctypes.IdentExpr)
                                    and _as_ident_node(arg).name == param_name):
                                function_calls.append('__os_path_arg' + _FC_SEP + str(i))
                scan_expr(expr.func)
                for arg in expr.args:
                    scan_expr(arg)

        def scan_nodes(node_list: list):
            """Recursively scan a list of statements."""
            def _track_derivation(target, value):
                """`x = <subscript/slice of something already known to
                derive from param>` — propagate that knowledge to `x` too,
                so a chain like `rest = raw[n:]` then `first = rest[0]`
                (two hops from the param) is still recognized. Single-index
                subscripts additionally join single_char_vars (a single
                CHARACTER, eligible for the `== '"'`-style check);  slices
                only join derived_from_param (still a string/substring,
                not a lone char)."""
                if not isinstance(target, gimple_ctypes.IdentExpr):
                    return
                _tname = _as_ident_node(target).name
                if (isinstance(value, gimple_ctypes.SubscriptExpr)
                        and not isinstance(value.index, gimple_ctypes.SliceExpr)
                        and isinstance(value.obj, gimple_ctypes.IdentExpr)
                        and _as_ident_node(value.obj).name in derived_from_param):
                    single_char_vars.add(_tname)
                    derived_from_param.add(_tname)
                elif (isinstance(value, gimple_ctypes.SliceExpr)
                        and isinstance(value.obj, gimple_ctypes.IdentExpr)
                        and _as_ident_node(value.obj).name in derived_from_param):
                    derived_from_param.add(_tname)
            for node in node_list:
                if isinstance(node, gimple_ctypes.AssignStmt):
                    if isinstance(node.target, gimple_ctypes.TupleExpr) and isinstance(node.value, gimple_ctypes.TupleExpr):
                        # `prefix, rest = raw[:n], raw[n:]` — pair up each
                        # target/value slot, same as fire_compiler.py's own
                        # `_strip_string_prefix_and_quotes`.
                        for t_el, v_el in zip(node.target.elements, node.value.elements):
                            _track_derivation(t_el, v_el)
                    else:
                        _track_derivation(node.target, node.value)
                    if (isinstance(node.target, gimple_ctypes.IdentExpr)
                            and _expr_is_stringish(node.value)):
                        # `_expr_is_stringish`, not just StringLiteral: a
                        # local bound to a `-> str` call (`_vn = _as_str
                        # (pat.name)`) is every bit as provably a string
                        # as one bound to a literal, and is the shape the
                        # `_as_str`/`_as_list` static-view cast idiom used
                        # all over this codebase actually produces. The
                        # literal-only form meant `k = _as_str(x); d[k]`
                        # left `k` untracked, so `d`'s key looked
                        # unprovable and `d` was typed `MojoList *` — see
                        # _expr_is_stringish's own note for the SIGBUS
                        # this produced in ast_rewriter.py.
                        str_vars.add(_as_ident_node(node.target).name)
                    elif (isinstance(node.target, gimple_ctypes.IdentExpr)
                            and _expr_is_definitely_not_stringish(node.value)):
                        # Mirror of the str_vars tracking just above, for
                        # the OTHER provable state (DESIGN.html R4): `k =
                        # some_int_expr; d[k]` is real evidence the key is
                        # NOT a string, same strength as a literal int key
                        # inline.
                        int_vars.add(_as_ident_node(node.target).name)
                    # Track locals assigned `list(<param>)` or `<param>`
                    # itself — a later `for k in names: param[k]`
                    # subscript is a string-keyed dict access.
                    if (isinstance(node.target, gimple_ctypes.IdentExpr)
                            and (_is_param_ident(node.value)
                                 or (isinstance(node.value, gimple_ctypes.CallExpr)
                                     and isinstance(node.value.func, gimple_ctypes.IdentExpr)
                                     and _as_ident_node(node.value.func).name == 'list'
                                     and node.value.args
                                     and _is_param_ident(node.value.args[0])))):
                        derived_from_list_param[_as_ident_node(node.target).name] = param_name
                    scan_expr(node.target)
                    scan_expr(node.value)
                elif isinstance(node, gimple_ctypes.ExprStmt):
                    scan_expr(node.value)
                elif isinstance(node, gimple_ctypes.ReturnStmt):
                    if node.value:
                        scan_expr(node.value)
                elif isinstance(node, gimple_ctypes.IfStmt):
                    scan_expr(node.condition)
                    scan_nodes(node.then_body)
                    if node.else_body:
                        scan_nodes(node.else_body)
                    for _, elif_body in node.elifs:
                        scan_nodes(elif_body)
                elif isinstance(node, (gimple_ctypes.WhileStmt, gimple_ctypes.ForStmt)):
                    if isinstance(node, gimple_ctypes.WhileStmt):
                        scan_expr(node.condition)
                    if isinstance(node, gimple_ctypes.ForStmt):
                        # Detect `for x in <param>:` — evidence param is a list
                        it = node.iterable
                        _ii_iter_derived = False
                        if _is_param_ident(it):
                            _F['is_iterated'] = True
                            _ii_iter_derived = True
                        elif isinstance(it, gimple_ctypes.IdentExpr) and _as_ident_node(it).name in derived_from_list_param:
                            _ii_iter_derived = True
                        if _ii_iter_derived:
                            # `for x in <param>:` / `for x in <list-of-param>:`
                            # iterates the container's keys; each loop target
                            # is a string var (a later `param[target]`
                            # subscript is a string-keyed dict access).
                            _ii_tgt = node.target
                            if isinstance(_ii_tgt, gimple_ctypes.IdentExpr):
                                str_vars.add(_as_ident_node(_ii_tgt).name)
                            elif isinstance(_ii_tgt, str):
                                str_vars.add(_ii_tgt)
                            elif isinstance(_ii_tgt, gimple_ctypes.TupleExpr):
                                for _it_el in _ii_tgt.elements:
                                    if isinstance(_it_el, gimple_ctypes.IdentExpr):
                                        str_vars.add(_as_ident_node(_it_el).name)
                        # `for name in ('A', 'B', ...):` — every element of
                        _ii_all0 = False
                        if isinstance(it, (gimple_ctypes.TupleExpr,
                                           gimple_ctypes.ListExpr,
                                           gimple_ctypes.SetExpr)):
                            if it.elements:
                                _ii_all0 = True
                                for _iel0 in it.elements:
                                    if not isinstance(_iel0, gimple_ctypes.StringLiteral):
                                        _ii_all0 = False
                                        break
                        if _ii_all0:
                            tgt = node.target
                            if isinstance(tgt, gimple_ctypes.IdentExpr):
                                str_vars.add(tgt.name)
                            elif isinstance(tgt, str):
                                str_vars.add(tgt)
                        scan_expr(node.iterable)
                    scan_nodes(node.body)
                    if node.else_body:
                        scan_nodes(node.else_body)
                elif isinstance(node, gimple_ctypes.AugAssignStmt):
                    scan_expr(node.target)
                    scan_expr(node.value)
                    # `self.<member> += <param-derived>` — record the sink
                    # member for the decision step (see aug_member_targets'
                    # declaration above). Found via Tools/gdb/libpython.py's
                    # TruncatedStringIO.write(self, data): both of data's
                    # non-len uses are `self._val += data` /
                    # `self._val += data[0:n]`, and __init__ declares
                    # `self._val = ''` — so struct_field_types knows the sink
                    # is char* and real Python semantics (str += <list> is a
                    # TypeError) make the param one too. Without this signal,
                    # the slice alone typed data MojoList*, the body lowered
                    # len()/slice as list ops against a char* self->_val, and
                    # the += emitted raw `char * + MojoList *` pointer
                    # addition — gcc -fgimple "internal compiler error: in
                    # build2, at tree.cc".
                    if isinstance(node.target, gimple_ctypes.MemberExpr) \
                            and _expr_mentions_param(node.value):
                        _aug_root = node.target.obj
                        while isinstance(_aug_root, gimple_ctypes.MemberExpr):
                            _aug_root = _aug_root.obj
                        if isinstance(_aug_root, gimple_ctypes.IdentExpr):
                            aug_member_targets[(_aug_root.name,
                                                node.target.member)] = True
                elif isinstance(node, gimple_ctypes.MultiAssignStmt):
                    for t in node.targets:
                        scan_expr(t)
                        # Chained `a = b = list(<param>)` / `= <param>` — same
                        # dict-key derivation as the plain AssignStmt branch.
                        if isinstance(t, gimple_ctypes.IdentExpr):
                            ln2 = _as_ident_node(t).name
                            if _is_param_ident(node.value):
                                derived_from_list_param[ln2] = param_name
                            elif (isinstance(node.value, gimple_ctypes.CallExpr)
                                    and isinstance(node.value.func, gimple_ctypes.IdentExpr)
                                    and _as_ident_node(node.value.func).name == 'list'
                                    and node.value.args
                                    and _is_param_ident(node.value.args[0])):
                                derived_from_list_param[ln2] = param_name
                    scan_expr(node.value)
                elif isinstance(node, gimple_ctypes.VarDecl):
                    if node.value:
                        scan_expr(node.value)
                elif isinstance(node, gimple_ctypes.WithStmt):
                    # Scan the context expressions (e.g., open(input_file))
                    for item in node.items:
                        scan_expr(item.expr)
                    scan_nodes(node.body)
                elif isinstance(node, gimple_ctypes.TryStmt):
                    scan_nodes(node.body)
                    for handler in node.handlers:
                        if handler.exc_type:
                            scan_expr(handler.exc_type)
                        scan_nodes(handler.body)
                    if node.else_body:
                        scan_nodes(node.else_body)
                    if node.finally_body:
                        scan_nodes(node.finally_body)

        scan_nodes(nodes)
        is_subscripted = bool(_F.get('is_subscripted'))
        is_string_method = bool(_F.get('is_string_method'))
        is_dict_method = bool(_F.get('is_dict_method'))
        is_iterated = bool(_F.get('is_iterated'))
        is_char_compared = bool(_F.get('is_char_compared'))
        is_str_key_subscripted = bool(_F.get('is_str_key_subscripted'))
        is_nondict_key_subscripted = bool(_F.get('is_nondict_key_subscripted'))
        is_bytes_method = bool(_F.get('is_bytes_method'))
        is_float_arg = bool(_F.get('is_float_arg'))
        return (accessed_fields, function_calls, is_subscripted, is_string_method,
                is_iterated, is_char_compared, is_str_key_subscripted,
                is_nondict_key_subscripted, called_methods, is_dict_method,
                aug_member_targets, is_bytes_method, is_float_arg)

    _bytes_locals = _collect_bytes_locals(func.body, gen.func_return_types, set())
    # A @classmethod's FIRST parameter is bound to the class object, not to
    # any value the body can reveal: `cls.join(x, y)` calls a method ON the
    # class, which says nothing whatever about the class's own type. It still
    # has to be pinned explicitly, because every heuristic below reads a
    # `cls.<name>(...)` shape as receiver evidence: `join` is in
    # STRING_ONLY_METHODS, so `TypeLattice.join_all`'s `cls` was inferred
    # `char *` while its sibling `TypeLattice.join`'s `cls` stayed the
    # `int64_t` default — and `join_all` then passed a `char *` where
    # `join` declared `int64_t` ("passing argument 1 ... makes integer from
    # pointer without a cast", self-hosted types.py:201).
    #
    # `int64_t` is this codegen's class-handle representation, and it is what
    # the int64_t default already produced for every classmethod `cls` that
    # did not happen to call a string-named method — so this pins the one
    # shape that could disagree instead of inventing a new type.
    # Element by element: compiled, `list(<untyped list>) == [<str>]` is False.
    _decos = getattr(func, 'decorators', None) or []
    _is_classmethod = (
        owner_struct is not None
        and len(_decos) == 1 and _as_str(_decos[0]) == 'classmethod')
    # For each parameter without a type annotation, infer from usage
    for pname, ptype in func.params:
        if _ann_absent(ptype):
            if _is_classmethod and pname == (func.params[0][0]
                                             if func.params else None):
                inferred[pname] = 'int64_t'
                continue
            if _has_bytes_destination_param_slice(func.body, pname, _bytes_locals):
                inferred[pname] = 'MojoBytes *'
                continue
            # Phase 3 (the `_walk_ast` re-scan bug,
            # closed): `analyze_param_usage` is an
            # expensive recursive body scan and a PURE function of
            # (func.body, pname) — no `self.*` state read anywhere in
            # scan_nodes/scan_expr (confirmed by inspection) — so its
            # raw usage-signal result is memoized here, keyed by
            # id(func)+pname, shared tree-wide via
            # `self._param_usage_scan_cache` exactly like
            # `_field_scan_var_cache` (Phase 2). Only the SIGNALS are
            # cached, not the final inferred type below, which also
            # depends on `self.struct_field_types` (grows monotonically
            # during compilation — the same time-dependent-filter trap
            # Phase 2 already had to work around) and must therefore
            # still be recomputed fresh on every call.
            # `_pair_key(str(id(func)), pname)`, NOT `(id(func), pname)`. The
            # 2-tuple form is keyed by the TUPLE's own heap address once
            # self-hosted — a fresh allocation per `.get()` — so a lookup
            # spuriously misses (or hits a stale unrelated entry, which fed
            # fire_compiler.py's `_emit_pair`'s `v` a `_value` field access
            # it never makes -> inferred `_MojoPointerBase *`). `id(func)` is
            # still address-based, but it is a within-run-stable per-object
            # int used ONLY as a memo key here (never emitted), exactly like
            # gimple_module_gen.py's own `_generator_fns[id(n)]` etc.;
            # stringifying it makes the dict key on CONTENT, not tuple-address.
            # The entry also holds `func` itself, and a hit requires that exact
            # object (`is`). `id()` is only unique among LIVE objects: a
            # FunctionDef that was freed (a temporary elaboration copy, say) can
            # hand its address to a later function, and the id-only key then
            # served that function the freed one's field evidence. Measured:
            # `module_gen._gmi_apply_class_ref_types(self)` took
            # `Parser`'s fields and was typed `Parser *` for some
            # PYTHONHASHSEED values (which change the allocation pattern) and
            # `GimpleGen *` for others. Holding `func` keeps its id from being
            # reused for as long as the entry exists.
            _pu_key = _pair_key(str(id(func)), pname)
            # Membership, then indexing -- never `.get(...)` + `is not None`: a miss
            # is the shared None box, a non-zero word on the self-hosted path, so
            # a first scan of a parameter took the CACHED branch and unpacked a
            # garbage entry.
            _pu_hit: bool = False
            if _pu_key in gen._param_usage_scan_cache:
                _pu_entry = gen._param_usage_scan_cache[_pu_key]
                _pu_hit = _pu_entry[0] is func
            if _pu_hit:
                (fields_accessed, function_calls, is_subscripted, is_string_method,
                 is_iterated, is_char_compared, is_str_key_subscripted,
                 is_nondict_key_subscripted, called_methods, is_dict_method,
                 aug_member_targets, is_bytes_method,
                 is_float_arg) = _pu_entry[1]
            else:
                (fields_accessed, function_calls, is_subscripted, is_string_method,
                 is_iterated, is_char_compared, is_str_key_subscripted,
                 is_nondict_key_subscripted, called_methods, is_dict_method,
                 aug_member_targets, is_bytes_method, is_float_arg
                 ) = analyze_param_usage(func.body, pname)
                gen._param_usage_scan_cache[_pu_key] = (func, (
                    fields_accessed, function_calls, is_subscripted, is_string_method,
                    is_iterated, is_char_compared, is_str_key_subscripted,
                    is_nondict_key_subscripted, called_methods, is_dict_method,
                    aug_member_targets, is_bytes_method, is_float_arg))
            # The SET slots round-trip through the return tuple as int64_t on
            # the self-hosted path (packed/unpacked with the int accessor) —
            # re-view them as `MojoSet *` so the struct-evidence set
            # arithmetic below works (`format_token(tok)` -> `Token *`).
            fields_accessed = _as_set(fields_accessed)
            called_methods = _as_set(called_methods)
            aug_member_targets = _as_dict(aug_member_targets)

            # If passed to isinstance() as first arg, it's polymorphic → keep as int64_t
            # Explicit indexed loop, NOT `any(fn == 'isinstance' and ai == 0
            # for fn, ai in function_calls)`. That one line stacked BOTH of
            # this backend's documented self-hosting traps:
            #   * `any(<generator expression>)` — a bare genexpr's body has
            #     appended nothing on the compiled path (see _gen_compr_
            #     append's own note), so `any(...)` answered False; and
            #   * `for fn, ai in <list of 2-tuples>` — a tuple unpack over
            #     list elements boxes BOTH slots to int64_t, after which
            #     `fn == 'isinstance'` compares a boxed pointer against a
            #     string. Same shape gimple_module_gen.py's module-globals
            #     loop had to index rather than unpack.
            # Indexing the tuple and recovering each slot's real type is the
            # established fix for both.
            #
            # This flag is load-bearing for DETERMINISM, not just accuracy:
            # it is what keeps a genuinely polymorphic parameter at int64_t.
            # `fire_compiler.py`'s own `_scan_yield_bearing(node, out_ids)`
            # is exactly that — `node` is a list, a dataclass, or None — and
            # when this came out False the `is_subscripted or is_iterated`
            # rule below typed `node` as `MojoList *` on the strength of the
            # `for item in node:` that sits INSIDE `if isinstance(node,
            # list):`. It did so on some runs and not others, which flipped
            # the function's mangled symbol, which reordered the string-
            # literal pool, which renumbered every `_slit_N` in the file:
            # the same binary emitted a different .ci for the same input on
            # consecutive runs.
            is_polymorphic = False
            for _fc in function_calls:
                _fcp = _as_str(_fc).split(_FC_SEP)
                if _fcp[0] == 'isinstance' and int(_fcp[1]) == 0:
                    is_polymorphic = True
                    break
            if is_polymorphic:
                continue  # leave as int64_t (default for unannotated)

            # ...and the same for `issubclass(param, X)`'s FIRST argument: by
            # the language's own contract that operand is a CLASS (or a tuple
            # of classes), never an element-typed container. A body that
            # iterates it (`for e in cls:` — enum.py's `set(e.value for e in
            # enumeration)`) or subscripts it therefore does not make it a
            # list: the caller passes a class word and the class table is what
            # answers for it.
            #
            # Measured: enum.py's `verify.__call__(self, enumeration)` does
            # `issubclass(enumeration, Flag)`, `enumeration.__members__...items()`
            # and `set(e.value for e in enumeration)`. As an ENTRY module the
            # parameter came out `int64_t` and the module compiled; as an
            # IMPORTED module the same body typed it `MojoList *` and the
            # module was refused with `issubclass() argument 'enumeration' is
            # not a class (statically typed MojoList *)` — which is what kept
            # every closure containing enum.py (contextlib's among them) from
            # compiling. The two paths run the same inference; this rule makes
            # the answer the same one the language requires, instead of
            # whichever of the two the pass ordering happened to produce.
            is_class_arg = False
            for _fc in function_calls:
                _fcp = _as_str(_fc).split(_FC_SEP)
                if _fcp[0] == 'issubclass' and int(_fcp[1]) == 0:
                    is_class_arg = True
                    break
            if is_class_arg:
                continue  # leave as int64_t (the kind-neutral class word)

            # `param.decode(...)` / `param.hex()` anywhere in the body is
            # unambiguous "param is bytes" — no str/list/dict method shares
            # those names. Wins over every other signal (subscript / `in` /
            # `+` / iteration all look list-or-str-shaped and must not, on
            # their own, reach here). See BYTES_ONLY_METHODS.
            if is_bytes_method:
                inferred[pname] = 'MojoBytes *'
                continue

            # `struct.pack("<f", param)` / `struct.pack_into(f, buf, 0, param)`
            # with a statically-known 'f' or 'd' code at this param's own
            # position: the format says the value IS a float. Definitive and
            # unconditional, so it is answered before the container signals
            # below — a float and a container are not both possible, and the
            # format code is the stronger of the two claims.
            if is_float_arg:
                inferred[pname] = 'double'
                continue

            # Passing the param to a user function whose own parameter at
            # that position was inferred as a CONTAINER is iteration
            # evidence: `dot(self.w.row(i), x)` says x is a list because
            # `dot`'s `a` is one (it is subscripted in dot's own body). This
            # is the argument-direction twin of `_callable_return_elem_type`
            # and it is what a helper-function call otherwise loses: with no
            # subscript and no for-loop over the param in this body, the
            # signal was empty, the param fell to the int64_t default, and
            # the caller passing a genuine list produced "invalid operands to
            # binary *" inside the callee.
            #
            # Strictly a lookup: a callee not yet inferred contributes
            # nothing, so this can only add evidence, never contradict.
            for _fc2 in function_calls:
                _fcp2 = _as_str(_fc2).split(_FC_SEP)
                # Presence, not `.get()` truthiness: a boxed-get miss is
                # the truthy None box on the compiled path, and the
                # subscript below then raises "object is not
                # subscriptable" (a20n493 locus 5, lldb-measured in the
                # sibling `_KNOWN_SIGS` arm of this same function).
                _fpn_tbl = getattr(gen, '_func_param_names', {})
                if _fcp2[0] not in _fpn_tbl:
                    continue
                _names2 = _fpn_tbl[_fcp2[0]]
                if not _names2:
                    continue
                try:
                    _pname2 = _names2[int(_fcp2[1])]
                except (ValueError, IndexError):
                    continue
                _pt2 = gen._inferred_param_types.get(_fcp2[0], {}).get(_pname2)
                if (gimple_ctypes.TypeLattice.is_set(_pt2) or gimple_ctypes.TypeLattice.is_dict(_pt2) or gimple_ctypes.TypeLattice.is_list(_pt2)):
                    is_iterated = True
                    break

            # If parameter is subscripted OR iterated (for x in param:), it's
            # indexable (list/dict/etc.) — UNLESS it's also called with a
            # str-only method (STRING_ONLY_METHODS above), in which case
            # indexing is char-by-char string scanning and the real type is
            # char*, not MojoList*. Check subscript/iteration FIRST to
            # override generic function-call inference like len() either way.
            if is_subscripted or is_iterated:
                if is_str_key_subscripted and not is_nondict_key_subscripted:
                    # Every provable subscript key is a string (a string
                    # literal, f-string, or a local bound to one) and there
                    # is no int-keyed subscript/slice anywhere — impossible
                    # for a real list under this runtime's int64_t-index
                    # lists, so the param is a dict. See the signals'
                    # declaration above for the motivating repro.
                    inferred[pname] = 'MojoDict *'
                else:
                    # `self.<member> += <param>` evidence: every such sink
                    # member whose declared ctype is resolvable must be char*
                    # (and at least one sink must exist) — a genuine list
                    # operand on a str sink would be a TypeError in real
                    # Python. Requires owner_struct to resolve `self`;
                    # unresolvable sinks make this signal silent (no flip),
                    # never wrong. Motivating repro in aug_member_targets's
                    # declaration above.
                    _aug_all0 = True
                    for _amt0 in aug_member_targets:
                        if not (_amt0[0] == 'self'
                                and gimple_ctypes.TypeLattice.is_cstr(gen.struct_field_types.get(owner_struct, {}).get(_amt0[1]))):
                            _aug_all0 = False
                            break
                    _aug_into_str = (
                        bool(aug_member_targets) and owner_struct is not None
                        and _aug_all0)
                    _mutates_as_list = False
                    for _lm in ('append', 'extend', 'insert', 'reverse', 'sort'):
                        if _lm in called_methods:
                            _mutates_as_list = True
                    if _mutates_as_list:
                        # No str has these, whatever its elements are asked
                        # (`chunks.reverse()` beside `chunks[-1].strip() == ''`,
                        # `TextWrapper._wrap_chunks`).
                        inferred[pname] = 'MojoList *'
                    elif is_string_method or is_char_compared or _aug_into_str:
                        inferred[pname] = 'char *'
                    elif is_dict_method:
                        # A dict-only method call (see DICT_ONLY_METHODS) is
                        # POSITIVE evidence that the param is a dict, whereas
                        # reaching this branch only means "some subscript key
                        # could not be PROVEN to be a string" — the absence of
                        # evidence, not evidence of a list. The unambiguous
                        # signal has to win, or a dict subscripted with a key
                        # whose stringness this analysis cannot see through
                        # (e.g. `d[f(x)]`, where `f` is a local helper
                        # returning str) is silently typed `MojoList *`.
                        #
                        # Real repro: gen_module_impl's own nested
                        # `_collect_self_assigns(body, param_types, found)`
                        # does `found.get(fn)` / `fn not in found` /
                        # `found[fn] = ft` with `fn = _self_member(...)`. The
                        # `found[fn]` subscript alone made this branch pick
                        # `MojoList *`, so every `self.X = ...` field the pass
                        # discovered was written into a dict-shaped value
                        # through list accessors and lost. Every class whose
                        # fields come only from `__init__` assignments then
                        # emitted as an empty `typedef struct X { int _dummy; }`
                        # stub on the self-hosted path, and each of its
                        # `_mojo_getattr_X`/`_mojo_repr_X` reflection helpers
                        # was referenced but never defined.
                        inferred[pname] = 'MojoDict *'
                    else:
                        # The last resort, and the only place in this whole
                        # function that GUESSES: nothing here can say WHICH
                        # container, so it names the one the runtime's
                        # subscript lowering defaults to. Before it does, one
                        # more piece of evidence — a DECLARED container return
                        # that hands this parameter straight back, which is
                        # `_returned_param_containers`'s whole job. It is
                        # evidence the RETURN SITE ALREADY ENFORCES (it
                        # coerces every `return` to the declared type and
                        # refuses a container-kind mismatch outright), so
                        # reading it here cannot turn a program that compiles
                        # today into one that does not: where this guess
                        # disagrees with the annotation the build was already
                        # a hard `cannot coerce`, and where it agrees the
                        # guess was wrong anyway.
                        #
                        # Real: `elaborate.py::_fill_erased_params(template_src,
                        # params, binding) -> dict` does
                        # `binding[p] = ERASED_TYPE_ARG` with `p` a loop
                        # variable over a list comprehension — a key whose
                        # stringness no amount of local analysis can prove —
                        # so `binding` took the `MojoList *` guess and the
                        # `return binding` under `-> dict` refused the build:
                        # "cannot coerce MojoList * to MojoDict * ... value=
                        # 'binding'", which took `selfhost`, `mojoc` and
                        # `bootstrap-stage2-cc` down together.
                        # A parameter handed to `os.path.*(...)` is a path (a
                        # string or bytes pointer in this model): slicing it
                        # (`pathname[:0]`) is a string slice, not a list's.
                        _os_path_arg = False
                        for _fcx in function_calls:
                            _fcxp = _as_str(_fcx).split(_FC_SEP)
                            if _fcxp[0] == '__os_path_arg':
                                _os_path_arg = True
                                continue
                            # ...or forwarded to a function whose own parameter
                            # was inferred a string.
                            _fpn_tbl2 = getattr(gen, '_func_param_names', {})
                            _fnames = _fpn_tbl2[_fcxp[0]] if _fcxp[0] in _fpn_tbl2 else []
                            if _fnames and len(_fcxp) > 1:
                                try:
                                    _fpn = _fnames[int(_fcxp[1])]
                                except (ValueError, IndexError):
                                    continue
                                if gimple_ctypes.TypeLattice.is_cstr(gen._inferred_param_types.get(_fcxp[0], {}).get(_fpn)):
                                    _os_path_arg = True
                        # ...or one handed on to another function's path-word
                        # parameter (`iglob` -> `_iglob`, a generator this
                        # inference never sees).
                        import mojo.middle.coro as _coro
                        if (pname in _coro._PTR_FORWARDED.get(_as_str(func.name), ())
                                or pname in getattr(func, '_ptr_forwarded', ())):
                            _os_path_arg = True
                        _fallback = 'MojoList *'
                        _iter_list_guess = False
                        # SUBSCRIPT-ONLY evidence (`return s[-1]`,
                        # `sorted(xs, key=lambda w: w[-1:])`) pins no kind
                        # either: the same source shape is a list element read
                        # or a str character read, and the runtime kind is a
                        # caller-side fact. The list guess committed a
                        # `MojoList *` parameter for a lambda the sort engine
                        # calls with a `char *` key, and `mojo_list_get_untyped`
                        # then read the string's own bytes as a list header
                        # (SIGSEGV; measured on the funcs corpus' `by_last` and
                        # `w[-1:]` programs, 2026-12-02). Leaving the slot the
                        # kind-neutral word is what the lowering now dispatches
                        # at run time (`mojo_word_subscript` / `mojo_word_slice`,
                        # the same pair the tagged-word arms already use), so
                        # both receivers work. A METHOD CALL or an ITERATION is
                        # real evidence and keeps the list answer below.
                        _has_method_use = len(called_methods) > 0
                        _sub_only = (is_subscripted and not is_iterated
                                     and not _has_method_use)
                        if not is_subscripted or _sub_only:
                            # ITERATION-ONLY evidence (`for x in param:` with no
                            # subscript anywhere) pins no container kind, and
                            # the runtime kind is a caller-side fact, not a
                            # body-side one: a SEPARATELY compiled definer
                            # (`compile_module_to_c`, one instance per file)
                            # never sees the call site, so the `MojoList *`
                            # guess would commit a static list loop for a
                            # parameter the caller fills with a string — a
                            # SIGSEGV in the list accessors, plus a mangled
                            # suffix the caller's own view cannot match
                            # soundly (CODEGEN_separate_compile_definer_
                            # signature_hash). Leaving the slot UNWRITTEN keeps
                            # it the generic `int64_t` word: the loop takes
                            # the runtime dispatch (emit_loops' word branch —
                            # list / dict keys / set / str / bytes decided at
                            # run time) and the committed signature is the
                            # kind-neutral word every caller hashes identically.
                            # Direct attribute reads (both are declared in
                            # GimpleGen.__init__): a `getattr(gen, 'do_imports', True)`
                            # answers its DEFAULT in the self-hosted binary, which kept
                            # the list guess for every iteration-only parameter of a
                            # single-unit compile (`def f(values): for v in values:`
                            # became `MojoList *` where the reference commits the
                            # kind-neutral `int64_t` word).
                            _imports_on: bool = gen.do_imports or gen.link_imports
                            if _sub_only or not _imports_on:
                                # Keep the kind-neutral word (see the two
                                # comments above for which evidence is enough).
                                _fallback = None
                            elif is_iterated and not _has_method_use:
                                # The list guess is KEPT here, on iteration-only
                                # evidence under `do_imports`/`link_imports`. It
                                # is not proof of a list (see the record below).
                                _iter_list_guess = True
                        # Three statements, not one `a.get(k) or b.get(k) or (x if c else
                        # None)` chain: a `.get` with no default on an unnamed value domain is
                        # the boxed read (a miss is the None BOX), while the ternary's `None`
                        # arm is the NULL word, so the merged local held a box on one path and
                        # a bare 0 on the other and `is not None` answered true for the 0. The
                        # self-hosted compiler then wrote `''` as every unannotated
                        # parameter's type. Both helpers return `dict[str, str]` so a miss is
                        # NULL, the same word the `None` arm is.
                        _anchor: str = _returned_param_containers(func).get(pname)
                        if not _anchor:
                            _anchor = _rebound_param_containers(gen, func).get(pname)
                        if not _anchor and _os_path_arg:
                            _anchor = 'char *'
                        if _iter_list_guess and not _anchor:
                            # The iteration-only list guess is the whole answer:
                            # record it for `_gmh_demote_unproven_iteration_lists`.
                            # A `dict[str, list[str]]` read by membership then
                            # index, written by `append`: the earlier
                            # `hasattr(...)` gate plus `.setdefault(k, set()).add(v)`
                            # recorded nothing in the self-hosted binary, so no
                            # iteration-only parameter was ever demoted back to
                            # the kind-neutral word and every one stayed
                            # `MojoList *`. (`gen._iter_list_guess` is always
                            # declared by GimpleGen's module setup.)
                            _igk: str = _as_str(func.name)
                            if _igk not in gen._iter_list_guess:
                                gen._iter_list_guess[_igk] = []
                            gen._iter_list_guess[_igk].append(_as_str(pname))
                        if _anchor or _fallback is not None:
                            inferred[pname] = _anchor or _fallback

            # If not subscripted, try to infer from function calls
            elif function_calls:
                # `function_calls` holds `name<_FC_SEP>idx` composite STRINGS,
                # not `(name, idx)` tuples — a tuple round-trips its `str`
                # slot through an int64_t box on the self-hosted path, after
                # which `func_name == '__re_sub_src'` compared a pointer to a
                # string and `gen._KNOWN_SIGS.get(func_name)` keyed a dict on
                # a pointer decimal (and, when that pointer was a small erased
                # value, SIGSEGV'd in `_str_hash`). The inferred ctype of e.g.
                # `py_tokenize.replace_multiline_strings`'s `src` then flipped
                # `char *` ↔ `int64_t` from run to run.
                for _fc in function_calls:
                    _fcp = _as_str(_fc).split(_FC_SEP)
                    func_name = _fcp[0]
                    arg_index = int(_fcp[1])
                    # re.sub src argument (index 2) is always char*
                    if func_name == '__re_sub_src':
                        inferred[pname] = 'char *'
                        break
                    # os.path.*(param) — see the MemberExpr scan above
                    if func_name == '__os_path_arg':
                        inferred[pname] = 'char *'
                        break
                    # Infer from known function signatures. Presence, not
                    # `.get(...)` + `is not None`: the boxed-get miss word
                    # (`mojo_box_word` of the None box is 0) reads as a
                    # present sig to the box-kind test, and `sig[1]` then
                    # raises "object is not subscriptable" in the
                    # self-hosted binary on any module whose functions
                    # call a name with no known signature (a20n493
                    # locus 5, classes_* corpus).
                    if func_name in gen._KNOWN_SIGS:
                        sig = gen._KNOWN_SIGS[func_name]
                        if arg_index < len(sig[1]):
                            inferred[pname] = sig[1][arg_index]
                            break
                    # For first argument (index 0) of known functions, use known types
                    if arg_index == 0 and func_name in BUILTIN_PARAM_TYPES:
                        inferred[pname] = BUILTIN_PARAM_TYPES[func_name]
                        break
                    # map(fn, iterable) — the iterable is arg index 1 (not 0,
                    # unlike list()/sorted()/len() above), and it must come out
                    # pointer-shaped (MojoList *) so it round-trips through
                    # mojo_map's `void *` iterable parameter/return instead of
                    # defaulting to int64_t, which produces a real GCC
                    # -Wint-conversion error at the mojo_map call site (passing
                    # an int64_t where mojo_map expects void*) — see
                    # CODEGEN_map_over_untyped_param_arg.
                    if func_name == 'map' and arg_index == 1:
                        inferred[pname] = 'MojoList *'
                        break

            # A member CALLED as a method on the param (`map.items()`) is
            # method dispatch, not field evidence — without this exclusion the
            # single registered struct with a same-named FIELD won
            # (WithStmt.items → `WithStmt *` for gencodec.py's
            # marshalmap/python_mapdef_code `map` params).
            # Build the evidence list from `sorted(<plain set>)` + explicit
            # membership, NOT `fields_accessed - called_methods` (a set
            # DIFFERENCE) — those compound set ops lose str-slot tracking on
            # the self-hosted path, so `sorted(...)` then `_as_str(elem)`
            # viewed GARBAGE bytes and the `elem not in sfields` check came
            # out non-deterministic (a struct-type collapse that differs run
            # to run — the `AssertStmt_parse_module` / spurious
            # `_funcptr_<S>_<f>` stage2-vs-stage3 diffs).
            #
            # The exclusion is every name in `called_methods`, not just the
            # builtin-container ones: a method call is never field evidence
            # (see the `called_methods.add` comment in analyze_param_usage).
            # This list is built ONCE and then read by BOTH the struct
            # inference below and the string-evidence fallback after it —
            # "no struct evidence" has to mean the same set in both places,
            # which it did not while one gated on the raw `fields_accessed`
            # and the other on this filtered list: a `param.find(...)` param
            # had `'find'` in the raw set (poisoned by the method call) and
            # so was refused the `char *` its str-only method call had
            # already proven.
            _struct_evidence_list = []
            for _fe in sorted(fields_accessed):
                _fes = _as_str(_fe)
                if _fes in called_methods:
                    continue
                _struct_evidence_list.append(_fes)

            # If no type inferred from functions, try from struct member accesses
            # Only infer struct type if exactly one struct matches (avoid ambiguity)
            if pname not in inferred and len(_struct_evidence_list) > 0:
                # Explicit nested loops, NOT `[sname for sname, sfields in
                # .items() if all(f in sfields for f in ...)]`: the
                # comprehension form (2-tuple `.items()` target + an
                # `all(genexpr)` whose inner `f in sfields` reads the dict
                # value slot) miscompiled on the self-hosted path — every
                # unannotated struct-typed parameter (e.g. fire.py's own
                # `format_token(tok)` -> `Token *`) stayed int64_t.
                # `sorted(struct_evidence)`, not a bare `for f in
                # struct_evidence`: iterating a str-SET lowers to
                # mojo_set_iter_val_int (0 for every string slot) on the
                # self-hosted path; `sorted()` goes through mojo_set_sorted
                # which handles string slots.
                # `_as_str` per element: `sorted()` of a str-set returns a
                # MojoList whose element type the backend doesn't track, so
                # `for f in _evidence_fields` reads each string via the int
                # accessor and `f in sfields` then stringifies the pointer.
                _evidence_fields = _struct_evidence_list
                matches: list = []
                _parser_matches = 0
                if len(_evidence_fields) > 0:
                    for sname in sorted(gen.struct_field_types):
                        sfields = gen.struct_field_types[_as_str(sname)]
                        _all_present = True
                        for _f0 in _evidence_fields:
                            if _f0 not in sfields:
                                _all_present = False
                                break
                        if _all_present:
                            # The compiler preloads ITS OWN AST-node layouts
                            # (`TryStmt`, `WithStmt`, ...) into
                            # struct_field_types for every compile, so a field
                            # name as generic as `handlers` or `body` can
                            # match one of them when the struct is really the
                            # program's own (or an opaque stdlib object).
                            # Real: c_common/logging.py's `logger.handlers`
                            # typed `logger` as `TryStmt *`, and the emitted
                            # `TryStmt_setLevel/addHandler` calls had no
                            # definition in the build. Such a name is only
                            # evidence when the module being compiled defines
                            # that very struct (the self-host case, where the
                            # AST nodes ARE the program).
                            _sn_s = _as_str(sname)
                            if (_is_parser_dataclass_struct(_sn_s)
                                    and _sn_s not in getattr(gen, '_local_struct_names', ())):
                                _parser_matches = _parser_matches + 1
                                continue
                            matches.append(_sn_s)
                # An AST node that also carries these fields keeps the name ambiguous
                # for any struct this module does not itself declare: `fd.params` /
                # `fd.body` on a `FunctionDef` typed `fd` `MojoFunction *` (the
                # interpreter's class, the one match left), and `fd.body` then read
                # `FunctionDef.return_type`'s slot.
                if len(matches) == 1 and (_parser_matches == 0
                                          or matches[0] in getattr(gen, '_local_struct_names', ())):
                    inferred[pname] = f"{matches[0]} *"
            # A dict-only method call with no better signal: the param is a
            # dict (see DICT_ONLY_METHODS above).
            if pname not in inferred and is_dict_method:
                inferred[pname] = 'MojoDict *'

            # Last resort: string-only evidence (a str-only method call or
            # string concatenation, with no field access suggesting a
            # struct) — see the BinaryOp '+' scan above for the motivating
            # dyld.py `suffix` shape. The gate is the FILTERED evidence list
            # for the reason given where that list is built.
            if pname not in inferred and is_string_method and len(_struct_evidence_list) == 0:
                inferred[pname] = 'char *'

    # An UNANNOTATED parameter whose declared default is a float literal IS a
    # float parameter, by the default-as-evidence rule `_param_ctype` applies
    # to its definition. Recorded here too so the body's return-type inference
    # (which seeds `var_types` from this table, not from `_param_ctype`) agrees
    # with the signature: `def keep(scale=0.5): return scale` inferred
    # `int64_t` and printed 0 for 0.5. Weaker than any usage evidence above.
    _fdefaults = getattr(func, 'param_defaults', None) or {}
    _foreign_callables = _FOREIGN_CALLABLES or {}

    def _foreign_callable_qualname(default):
        try:
            if isinstance(default, gimple_ctypes.IdentExpr):
                return _as_str(getattr(default, 'name'))
            if isinstance(default, gimple_ctypes.MemberExpr):
                # Build qualified name like csv.reader
                mems = []
                cur = default
                while isinstance(cur, gimple_ctypes.MemberExpr):
                    mems.append(_as_str(getattr(cur, 'member')))
                    cur = getattr(cur, 'obj')
                # Check for __import__('csv').reader pattern
                if isinstance(cur, gimple_ctypes.CallExpr):
                    try:
                        func = getattr(cur, 'func')
                        if isinstance(func, gimple_ctypes.IdentExpr) and _as_str(getattr(func, 'name')) == '__import__':
                            args = getattr(cur, 'args') or []
                            if args:
                                arg = args[0]
                                # String literal
                                if hasattr(arg, 'value'):
                                    mod = _as_str(arg.value)
                                    mems.reverse()
                                    if mems:
                                        return mod + '.' + '.'.join(mems)
                    except Exception:
                        pass
                if isinstance(cur, gimple_ctypes.IdentExpr):
                    mems.append(_as_str(getattr(cur, 'name')))
                    mems.reverse()
                    return '.'.join(mems)
            # also try direct attribute access patterns
        except Exception:
            pass
        return None
    for _fp in func.params:
        _fpn = _as_str(_fp[0]).lstrip('*')
        _fpn = _as_str(_fp[0]).lstrip('*')
        if _fpn not in inferred:
            _def = _fp[1] if len(_fp) > 1 else None
            if _def is None:
                _def = _fdefaults.get(_fpn)
            if _def is not None:
                # Try helper from master approach
                _qname = _foreign_callable_qualname(_def)
                if _qname:
                    if _qname in _FOREIGN_CALLABLES:
                        inferred[_fpn] = _FOREIGN_CALLABLES[_qname]
                        continue
                    if _foreign_callables and _qname in _foreign_callables:
                        inferred[_fpn] = _foreign_callables[_qname]
                        continue
                # HEAD's direct resolution as fallback
                if _foreign_callables:
                    _qname2 = None
                    try:
                        if isinstance(_def, MemberExpr):
                            if isinstance(getattr(_def, 'obj'), IdentExpr):
                                _qname2 = f"{getattr(_def.obj, 'name')}.{getattr(_def, 'member')}"
                            elif isinstance(getattr(_def, 'obj'), CallExpr):
                                _obj = _def.obj
                                if isinstance(getattr(_obj, 'func'), IdentExpr) and getattr(_obj.func, 'name') == '__import__':
                                    if getattr(_obj, 'args'):
                                        _a0 = _obj.args[0]
                                        try:
                                            _val = getattr(_a0, 'value')
                                        except Exception:
                                            _val = _as_str(_a0)
                                        _qname2 = f"{_val}.{getattr(_def, 'member')}"
                        elif isinstance(_def, IdentExpr):
                            _qname2 = getattr(_def, 'name')
                    except Exception:
                        _qname2 = None
                    if _qname2 and _qname2 in _foreign_callables:
                        inferred[_fpn] = _foreign_callables[_qname2]
                        continue
                if isinstance(_def, FloatLiteral):
                    inferred[_fpn] = 'double'
                    continue
        if (_ann_absent(_fp[1]) and _fpn not in inferred
                and isinstance(_fdefaults.get(_fpn), FloatLiteral)):
            inferred[_fpn] = 'double'


    # A parameter whose declared default is a name present in the foreign-
    # callable table (e.g. `def f(x, _g=csv.reader)`) is a callable-typed
    # parameter: bind its inferred type to the table's ctype instead of the
    # int64_t fallback. Mirrors `_param_ctype`'s default-as-evidence rule.
    try:
        from mojo.middle.types import _get_qualified_name
    except Exception:
        def _get_qualified_name(expr):
            if isinstance(expr, IdentExpr):
                return expr.name
            if isinstance(expr, MemberExpr):
                obj_name = _get_qualified_name(expr.obj)
                if obj_name is None:
                    return None
                return obj_name + '.' + getattr(expr, 'member')
            return None
    _fdefaults = getattr(func, 'param_defaults', None) or {}
    for _fp in func.params:
        _fpn = _as_str(_fp[0]).lstrip('*')
        if _fpn in inferred:
            continue
        _pd = _fdefaults.get(_fpn)
        _qname = _get_qualified_name(_pd) if _pd is not None else None
        if _qname is not None and _qname in _FOREIGN_CALLABLES:
            inferred[_fpn] = _FOREIGN_CALLABLES[_qname]
    # A container guess is only as good as the body's own use of the name. A
    # parameter the body REBINDS to a container of another kind (`live =`
    # set(live)` after a `for x in live`, or after `set(live)` alone) has one
    # C variable that must hold both, and no single container pointer does:
    # the store then reaches `_sce_simple_emit`'s container-kind refusal, and
    # the module falls back to source inclusion after compiling twice
    # (bugs/CODEGEN_selfhost_closure_set_kind_refusal_double_compiles_the_
    # module.md). This is the parameter form of the rule
    # `_prebound_local_ctypes` already applies to LOCALS: a name bound to two
    # container kinds is the box, not the first kind it happened to see.
    for pname in list(inferred):
        if inferred[pname] in gimple_ctypes._CONTAINER_KIND_TYPES and \
                _rebound_to_other_container(getattr(func, 'body', None) or [],
                                            pname, inferred[pname]):
            inferred[pname] = 'int64_t'

    return inferred


def _rebound_to_other_container(body: list, pname: str, ctype: str) -> bool:
    """True when a binding in `body` (not inside a nested def) assigns
    `pname` a container literal or empty constructor whose kind is not
    `ctype`. A non-container value, or a call whose kind this cannot read,
    does not count: the answer is only ever narrowed by a binding that
    provably disagrees."""
    for n in _each_binding(body):
        if not isinstance(n, AssignStmt):
            continue
        if not isinstance(n.target, IdentExpr) or _as_str(n.target.name) != pname:
            continue
        kind = _container_literal_ctype(n.value) or _empty_ctor_ctype(n.value)
        if kind is None and isinstance(n.value, CallExpr) \
                and isinstance(n.value.func, IdentExpr):
            # `set(x)` / `list(x)` / `dict(x)` build their kind whatever they
            # are handed, so the constructor name is the answer.
            kind = {'dict': 'MojoDict *', 'list': 'MojoList *',
                    'set': 'MojoSet *'}.get(_as_str(n.value.func.name))
        if kind is not None and kind != ctype:
            return True
    return False


# The C type spellings of the value kinds a PARAMETER annotation can name.
# Kept as one table so the annotation half and the binding half of the
# contradiction test below classify `str`, `int`, a list and a set the same
# way -- the defect this feeds is exactly "the annotation says one kind and
# the body stores another".
_PARAM_CTYPE_KIND = {
    'char *': 'str',
    'MojoStr *': 'str',
    'MojoBytes *': 'bytes',
    '_Bool': 'bool',
    'MojoList *': 'list',
    'MojoDict *': 'dict',
    'MojoSet *': 'set',
}


def _param_ctype_binding_kind(ctype) -> str | None:
    """The value kind a parameter's declared/annotated C type names, or None
    when the type is not one of the kinds a body binding can prove.

    Deliberately narrow: a struct pointer or an opaque `int64_t` says nothing
    about which Python kind a value is, so a rebinding of one of those is not
    evidence of a contradiction."""
    c = _as_str(ctype)
    _k = _PARAM_CTYPE_KIND.get(c)
    if _k is not None:
        return _k
    if gimple_ctypes.TypeLattice.is_float(c):
        return 'float'
    if gimple_ctypes.TypeLattice.is_signed(c) \
            or gimple_ctypes.TypeLattice.is_unsigned(c):
        return 'int'
    return None


# The arithmetic operators whose result is a SCALAR when both operands are
# (Python's `+ - * / // % ** & | ^ << >>`; `/` is true division and always a
# float). ONE definition: `emit_infra`'s scalar-binding classifier and
# `_param_value_binding_kind` below both ask it.
SCALAR_ARITH_OPS = frozenset({
    '+', '-', '*', '/', '//', '%', '**', '&', '|', '^', '<<', '>>',
})


def is_scalar_arith_op(op) -> bool:
    """Is `op` one of `SCALAR_ARITH_OPS`? Spelled as a literal comparison
    chain on the str-narrowed operator so the compiled compiler never reads the
    module-level frozenset (an imported global, unreliable there)."""
    _o = _as_str(op)
    return (_o == '+' or _o == '-' or _o == '*' or _o == '/' or _o == '//'
            or _o == '%' or _o == '**' or _o == '&' or _o == '|' or _o == '^'
            or _o == '<<' or _o == '>>')


def arith_expr_kind(gen, value) -> str | None:
    """'int' / 'float' for an arithmetic `BinaryOp` whose operands are
    integer/float words, else None.

    `_quick_type` answers '' for `n * 2` when `n` is a call result or a
    parameter, so such a binding contributed NO kind: a local also bound to
    a string read as str-only, was declared `char *`, and the int 0 store
    became NULL (`flow/14_try_else_finally` printed None for 0). A `*` on a
    string operand is repetition, not arithmetic, so a string operand keeps
    the answer None (the newline/string cases are not mis-typed)."""
    if not isinstance(value, gimple_ctypes.BinaryOp):
        return None
    _op = _as_str(value.op)
    if _op == '/':
        return 'float'
    if not is_scalar_arith_op(_op):
        return None
    def _tq(_v) -> str:
        try:
            return _as_str(gen._quick_type(_v))
        except Exception:
            return ''
    def _intish(_v) -> bool:
        if isinstance(_v, gimple_ctypes.IntLiteral):
            return True
        _t = _tq(_v)
        return bool(_t) and (gimple_ctypes.TypeLattice.is_int_word(_t)
                             or gimple_ctypes.TypeLattice.is_c_int(_t)
                             or gimple_ctypes.TypeLattice.is_bool(_t))
    def _provable(_v) -> bool:
        # A literal, or a C `int`/`bool` -- never the int64_t FALLBACK.
        # `s = 0.0; s = s + x` is a double sum whose operands both quick-type
        # as int64_t at this pass, and trusting that boxed a double local
        # (the float printed as its box's address, and the string-concat test
        # allocated a box per iteration). Requiring ONE provable operand
        # keeps `n * 2` (a call result times a literal) an int, which is the
        # shape `flow/14` needs.
        if isinstance(_v, gimple_ctypes.IntLiteral):
            return True
        _t = _tq(_v)
        return bool(_t) and (gimple_ctypes.TypeLattice.is_c_int(_t)
                             or gimple_ctypes.TypeLattice.is_bool(_t))
    if _intish(value.left) and _intish(value.right) \
            and (_provable(value.left) or _provable(value.right)):
        return 'int'
    return None


def _param_value_binding_kind(gen, value) -> str | None:
    """The value kind a BINDING's RHS provably produces, or None.

    Only literal-shaped evidence is accepted, for the same reason
    `_rebound_to_other_container` accepts only a container literal or a
    container constructor: a call or a name whose kind the pre-pass cannot
    resolve is silence, not a contradiction. `None` is returned separately as
    the `'none'` kind because rebinding a parameter to `None` is compatible
    with every annotation (the value model spells it as the NULL word)."""
    if value is None:
        return None
    if isinstance(value, gimple_ctypes.NoneLiteral):
        return 'none'
    if isinstance(value, gimple_ctypes.IdentExpr) \
            and gimple_ctypes.TypeLattice.is_none_type(_as_str(value.name)):
        return 'none'
    if isinstance(value, gimple_ctypes.StringLiteral):
        return 'bytes' if getattr(value, 'is_bytes', False) else 'str'
    if isinstance(value, gimple_ctypes.BoolLiteral):
        return 'bool'
    if isinstance(value, gimple_ctypes.IntLiteral):
        return 'int'
    if isinstance(value, gimple_ctypes.FloatLiteral):
        return 'float'
    if isinstance(value, gimple_ctypes.ListExpr) \
            or isinstance(value, gimple_ctypes.TupleExpr):
        return 'list'
    if isinstance(value, gimple_ctypes.DictExpr):
        return 'dict'
    if isinstance(value, gimple_ctypes.SetExpr):
        return 'set'
    _ak = arith_expr_kind(gen, value)
    if _ak is not None:
        return _ak
    if isinstance(value, gimple_ctypes.CallExpr) \
            and isinstance(value.func, gimple_ctypes.IdentExpr):
        # Same constructor rule `_rebound_to_other_container` uses: the
        # constructor builds its kind whatever it is handed.
        return {
            'list': 'list', 'tuple': 'list',
            'dict': 'dict', 'frozendict': 'dict',
            'set': 'set', 'frozenset': 'set',
            'str': 'str', 'bytes': 'bytes', 'bytearray': 'bytes',
            'int': 'int', 'float': 'float', 'bool': 'bool',
        }.get(_as_str(value.func.name))
    return None


def _param_kind_is_container(kind) -> bool:
    return kind in ('list', 'dict', 'set')


def _param_kinds_are_numeric(kind_a: str, kind_b: str) -> bool:
    """`bool` and `int` are one numeric family: `True` stored into an `Int`
    parameter is not the annotation lie this detector exists for."""
    return ((gimple_ctypes.TypeLattice.is_c_int(kind_a) or gimple_ctypes.TypeLattice.is_cpp_bool(kind_a)) and (gimple_ctypes.TypeLattice.is_c_int(kind_b) or gimple_ctypes.TypeLattice.is_cpp_bool(kind_b)))


def _param_annotation_conflict(gen, pname: str, ann_ctype, body) -> str | None:
    """`'container'`, `'scalar'`, or None: how a body binding CONTRADICTS the
    kind a parameter's annotation declares.

    A parameter is one C variable for its whole life. When its annotation
    says `str` (a `char *` slot) and the body does `selected = [selected]`,
    storing the list pointer through the string slot is a silent
    reinterpretation: every later string operation reads the list struct's
    bytes as text. The same is true of an `int` parameter rebound to a
    string, a list parameter rebound to an int, and every other pair of
    distinct value kinds. This is the annotation-aware twin of
    `_rebound_to_other_container` (which sees only the body's own bindings,
    never the annotation) and of `_prebound_local_ctypes` (which deliberately
    skips annotated names).

    Returns the CATEGORY of the disagreement, which is what the consumers
    need to pick a representation: `'container'` for two different container
    kinds (the existing bare-word container box), `'scalar'` for two
    different scalar kinds, and `'value'` for a container beside a scalar
    (the runtime box that dispatches by kind). None means no provable
    contradiction.
    """
    ann_kind = _param_ctype_binding_kind(ann_ctype)
    if ann_kind is None:
        return None
    for n in _each_binding(body):
        value = None
        if isinstance(n, gimple_ctypes.AssignStmt):
            if not isinstance(n.target, gimple_ctypes.IdentExpr) \
                    or _as_str(n.target.name) != pname:
                continue
            value = n.value
        elif isinstance(n, gimple_ctypes.VarDecl):
            if _as_str(getattr(n, 'name', '')) != pname:
                continue
            value = n.value
        else:
            continue
        val_kind = _param_value_binding_kind(gen, value)
        if val_kind is None or val_kind == 'none' or val_kind == ann_kind:
            continue
        if _param_kinds_are_numeric(ann_kind, val_kind):
            continue
        if _param_kind_is_container(ann_kind) \
                and _param_kind_is_container(val_kind):
            return 'container'
        if not _param_kind_is_container(ann_kind) \
                and not _param_kind_is_container(val_kind):
            return 'scalar'
        return 'value'
    return None


def _param_annotation_cached(gen, pname: str, ann_ctype, body) -> str | None:
    """`_param_annotation_conflict`, memoized per (body identity, name).

    The two signature passes and the body's own declaration sites all ask
    this same question for the same parameter, and a large function's body
    walk is not free. Cached on the generator rather than at module scope so
    a fresh compile cannot see a previous one's answer."""
    cache = getattr(gen, '_param_conflict_cache', None)
    if cache is None:
        cache = {}
        gen._param_conflict_cache = cache
    key = (id(body) * 2 + 1, _as_str(pname), _as_str(ann_ctype))  # odd: see exprtypes._nid
    got = cache.get(key)
    if got is not None:
        return got if got != '<none>' else None
    ans = _param_annotation_conflict(gen, pname, ann_ctype, body or [])
    cache[key] = '<none>' if ans is None else ans
    return ans


def param_annotation_conflicts(gen, pname: str, ann_ctype, body) -> str | None:
    """Public spelling of `_param_annotation_cached` for the codegen's
    parameter-type resolver (the middle tier owns the rule; the backend only
    consumes its answer, so the annotation/binding classification cannot
    drift between the two)."""
    return _param_annotation_cached(gen, pname, ann_ctype, body)


def param_default_is_none(func, pname: str) -> bool:
    """Is `pname`'s declared default the literal `None`?

    That declaration says the parameter is OPTIONAL (`value=None`), not that
    it is an integer zero that happens to be the default: a caller may pass
    None, the integer 0, or any other value, and the body is entitled to tell
    them apart with `is None` / `== None`."""
    _defs = getattr(func, 'param_defaults', None) or {}
    _d = _defs.get(_as_str(pname).lstrip('*'))
    if isinstance(_d, gimple_ctypes.NoneLiteral):
        return True
    return isinstance(_d, IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(_as_str(_d.name))


def param_default_is_bool(func, pname: str) -> bool:
    """Is `pname`'s declared default a bool literal (`recursive=False`)?

    A bool default is the same kind of evidence as `= None`: the value the
    omitted argument pads is a Python bool, and the bare word it pads with is
    the integer 0 / 1, which prints as that integer (`f(1)` answered `0` for
    `recursive=False`, CPython `False`)."""
    _d = (getattr(func, 'param_defaults', None) or {}).get(_as_str(pname).lstrip('*'))
    return isinstance(_d, BoolLiteral)


def param_default_is_int(func, pname: str) -> bool:
    """Is `pname`'s declared default an integer literal (`lineno=0`,
    `depth=-1`)? A bool literal is not: `BoolLiteral` is its own node, and
    the bool-default evidence above already owns that shape."""
    _d = (getattr(func, 'param_defaults', None) or {}).get(_as_str(pname).lstrip('*'))
    if isinstance(_d, IntLiteral):
        return True
    return isinstance(_d, UnaryOp) and _as_str(_d.op) == '-' \
        and isinstance(getattr(_d, 'operand', None), IntLiteral)


def _body_isinstance_tests_int(body, pname: str) -> bool:
    """Does `body` ask `isinstance(pname, int)` (or a tuple containing
    `int`) anywhere? The question's answer for the bare word 0 is False
    (`mojo_isinstance_p`'s int arm: 0 is also the None/NULL word), so a
    body that validates its parameter this way needs the kind of the word
    carried by the value itself -- see `param_default_int_tested_names`."""
    for _n in gimple_exprtypes._walk_ast(list(body or [])):
        if not isinstance(_n, CallExpr):
            continue
        _cn = _as_callexpr_node(_n)
        if not isinstance(_cn.func, IdentExpr) \
                or _as_str(_cn.func.name) != 'isinstance':
            continue
        _args = list(getattr(_cn, 'args', None) or [])
        if len(_args) < 2 or not isinstance(_args[0], IdentExpr) \
                or _as_str(_args[0].name) != _as_str(pname):
            continue
        _targ = _args[1]
        if isinstance(_targ, IdentExpr) and gimple_ctypes.TypeLattice.is_c_int(_as_str(_targ.name)):
            return True
        if isinstance(_targ, TupleExpr):
            for _el in (getattr(_targ, 'elements', None) or []):
                if isinstance(_el, IdentExpr) and gimple_ctypes.TypeLattice.is_c_int(_as_str(_el.name)):
                    return True
    return False


def param_default_int_tested_names(gen, func, func_key: str = None) -> set:
    """UNANNOTATED parameters with an INTEGER-LITERAL default whose body
    validates them with `isinstance(p, int)` (`_py_warnings.simplefilter`'s
    `lineno=0`): the tagged-word parameters of
    `param_default_none_names`' int twin.

    The omitted argument pads the bare word 0, and an explicit `f(0)` passes
    the same bits -- both read as None to the runtime kind test
    (`mojo_isinstance_p` answers word-0 False for `int`, deliberately: an
    absent optional is the commoner bare 0 in an untyped slot), so the
    definer's own validation raised its TypeError on its own default. The
    sound fix is the ABI, not a static answer: the parameter holds the
    tagged word, call sites box an integer argument as a kind-'v' box
    (`_param_kind_names` membership, `box_word_value`'s `kind_word` arm) and
    box the omitted default the same way, the body's value reads unbox
    through the tagged-word machinery, and a wrong-kind argument still
    arrives boxed by ITS kind -- so `isinstance` keeps answering False for
    it and the validation still raises, as CPython does.

    Gated like the bool-default source it mirrors: ordinary functions only
    (a generator/async body's slots belong to the coro ABI), the plain
    `int64_t` word slot (`_plain_word_slot` -- a slot usage inference typed
    as a pointer/container keeps that type), and an actual
    `isinstance(p, int)` in this body: an int default nobody kind-tests
    keeps its bare word and its arithmetic."""
    out: set = set()
    if bool(getattr(func, 'is_generator', False)
            or getattr(func, 'is_async', False)):
        return out
    _key = _as_str(func_key) if func_key is not None else _as_str(
        getattr(func, 'name', ''))
    _body = list(getattr(func, 'body', None) or [])
    if not _body:
        return out
    for _p in _as_list(getattr(func, 'params', None) or []):
        _p = _as_list(_p)
        _pn = _as_str(_p[0]) if _p else ''
        if not _pn or _pn.startswith('*'):
            continue
        _ann = _p[1] if len(_p) > 1 else None
        if _ann is not None and not _ann_absent(_ann) \
                and _as_str(_ann).strip() != 'object':
            continue
        if not param_default_is_int(func, _pn):
            continue
        if not _body_isinstance_tests_int(_body, _pn):
            continue
        try:
            if not _plain_word_slot(gen, func, _key, _pn):
                continue
        except Exception:
            continue
        out.add(_pn)
    return out


def _is_bool_or_none_literal(expr) -> bool:
    """A call argument whose value is a bool or None literal: the two kinds
    the `int64_t` word cannot carry (True is 1, None is 0)."""
    if isinstance(expr, (BoolLiteral, NoneLiteral)):
        return True
    return isinstance(expr, IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(_as_str(expr.name))


def callsite_tagged_literal_params(module_stmts, all_functions,
                                   all_structs_for_methods,
                                   extra_defs: dict = None) -> dict:
    """Whole-module call-site evidence for the tagged word: `{callee name:
    {parameter name}}` for every bare-name call to an ORDINARY module-level
    `def` that passes a bool or None LITERAL for one of its parameters.

    The callee's own body cannot know this: `f(True)` and `f(1)` reach an
    unannotated `v` as the same bits, so the kind has to be tagged at the
    call site and read back by the body. A name defined twice is dropped
    (no single callee to map arguments onto). Methods are not resolved by
    name, so a `obj.m(True)` call is not seen here; that is a known gap, not
    a claim that the parameter is untagged. A `*expr` / `**expr` unpack makes
    the call's arguments unmappable, so that call contributes nothing.
    `module_stmts` is the whole module (its top-level calls are call sites
    too); `all_functions` / `all_structs_for_methods` supply the callees.

    `extra_defs` supplies callee FunctionDefs the scan cannot find in
    `all_functions` itself: a stack-switch generator's def was REPLACED by
    its `__mgco_<g>_body` before this pass runs (module_gen's
    `_gmp_module_generator_defs` is where the caller gets them), so its
    construction call sites (`g(True)`) would otherwise contribute nothing.
    The generator's own body is NOT added as a caller: the body is not
    emitted under this name, and the calls inside it were invisible to this
    scan before and stay out of scope here. A name in `extra_defs` that a
    duplicate definition already dropped stays dropped."""
    defs: dict = {}
    dups: set = set()
    # Every call in the module is a root: a top-level `print(g(True))` lives
    # in `module_stmts`, outside any function body.
    bodies: list = [module_stmts]
    for s in all_functions:
        if isinstance(s, FunctionDef):
            _fd = _as_funcdef_node(s)
            _nm = _as_str(_fd.name)
            if _nm in defs:
                dups.add(_nm)
            defs[_nm] = _fd
            bodies.append(_fd.body)
    for s in all_structs_for_methods:
        if isinstance(s, StructDef):
            for m in s.methods:
                bodies.append(_as_funcdef_node(m).body)
    for _nm in dups:
        defs.pop(_nm, None)
    # The caller-supplied defs (this module's stack-switch generators, whose
    # FunctionDefs `lower` replaced before this scan ran): a construction
    # call `g(True)` is a call site like any other. Membership-then-index,
    # never `.get`: a dup-popped name stays dropped (the docstring's rule),
    # and an existing row is not overwritten by the extra view.
    for _edx in (extra_defs or {}):
        if _edx in dups or _edx in defs:
            continue
        defs[_edx] = extra_defs[_edx]
    out: dict = {}
    for _body in bodies:
        for _n in gimple_exprtypes._walk_ast(_body):
            if not isinstance(_n, CallExpr):
                continue
            _cn = _as_callexpr_node(_n)
            if not isinstance(_cn.func, IdentExpr):
                continue
            _cname = _as_str(_as_ident_node(_cn.func).name)
            _fd = defs.get(_cname)
            if _fd is None:
                continue
            _tag_literal_call_args(_fd, _cn, out)
    return out


def _tag_literal_call_args(fd, cn, out: dict, key: str = None) -> None:
    """Record into `out` the parameters of `fd` that call `cn` binds a bool or
    None literal to (positionally, then by keyword name).

    `key` is the row the parameters are recorded under: the callee's own bare
    name by default (the free-function collector's table), or the LIFTED name
    for a nested def — a nested def has no bare-name row of its own, and a
    module-level `def g` beside a nested `def g` must not share one row
    (`module_gen._gmi_closure_callsite_tagged_params`)."""
    for _a in expand_static_star_call_args(cn.args or []):
        if isinstance(_a, UnaryOp) and _as_str(_a.op) in ('*', '**'):
            return
    for _kw in (cn.kwargs or []):
        if isinstance(_kw[1], UnaryOp) and _as_str(_kw[1].op) == '**':
            return
    _params = list(getattr(fd, 'params', None) or [])
    _pairs: list = []
    for _i, _a in enumerate(expand_static_star_call_args(cn.args or [])):
        if _i >= len(_params):
            break
        _pn = _as_str(_params[_i][0] if isinstance(_params[_i], (tuple, list))
                      else _params[_i])
        if _pn.startswith('*'):
            break
        _pairs.append((_pn, _a))
    for _kw in (cn.kwargs or []):
        _pairs.append((_as_str(_kw[0]), _kw[1]))
    _rk = _as_str(fd.name) if key is None else _as_str(key)
    for _pn, _node in _pairs:
        if _is_bool_or_none_literal(_node):
            out.setdefault(_rk, set()).add(_pn)


_DICT_READ_MEMBERS = ('get', 'pop', 'setdefault')

# The literal shapes whose VALUE is a reference: a receiver dict with any of
# them stored gets a TYPED read (str getter / container C type) whose miss is
# the NULL the word compare answers, not the shared None box -- so a global
# written only from such a dict's reads is not an int-read global
# (`int_read_global_names`).
_REF_VALUE_NODES = (StringLiteral, ListExpr, DictExpr, SetExpr, TupleExpr)
# The builtins whose RESULT is a reference (a `M = list(...)` / `str(...)`
# receiver): the read of such a dict is typed the same way.
_REF_CALL_BUILTINS = frozenset({'str', 'list', 'dict', 'set', 'tuple',
                                'bytes', 'frozenset'})


def int_read_global_names(module_stmts, all_functions,
                          all_structs_for_methods) -> set:
    """The module-global names whose EVERY write is a dict read.

    `top = M.get('a')` at toplevel binds the global to a `.get` answer -- a
    miss is the shared None box, a stored value is the word -- and a read of
    `top` inside a function (`top is None`) has no local bindings to ask: the
    word facts are per-function, and the toplevel write's marks never reach
    this function's records (`_lbt_is_int_dict_read` asks only the current
    function's bindings today). This whole-module scan is the evidence that
    fills the gap (item 3 of the dict-read-of-zero-is-None remainder).

    A name qualifies when it is assigned at least once at TOPLEVEL and every
    assignment to it anywhere in the module -- toplevel, function bodies,
    method bodies; an in-function assignment counts even without a `global`
    declaration, the BUG-2026-018 bare-name write shape -- is a
    `.get`/`.pop`/`.setdefault` call with NO default on a plain-IdentExpr
    receiver whose toplevel value evidence (a dict literal's values, a
    subscript store's value) says scalar-or-unknown. A str/container
    evidence disqualifies: that read is typed and its miss is the NULL. ANY
    other binding shape -- a scalar/None store, a for/with/except/walrus/
    unpack target, an aug-assign, a toplevel def/class/import of the name --
    disqualifies it too. The scan is conservative in both directions: a name
    it cannot account for stays out (today's compare), and a write it cannot
    prove is a boxed read stays out.

    The same bodies `callsite_tagged_literal_params` walks: `module_stmts`
    (the toplevel), every free function and every method. Nodes under a
    NESTED def/class are skipped for the inner body's flag (their bindings
    are the nested scope's), except the def/class NAME itself, which the
    enclosing body's flag decides."""
    writes: dict = {}          # name -> list of (rhs node or None, toplevel)
    _domain_ev: dict = {}      # receiver name -> list of value nodes

    def _note_write(_nm, _rhs, _tl) -> None:
        writes.setdefault(_as_str(_nm), []).append((_rhs, _tl))

    def _note_domain(_nm, _vnode) -> None:
        _domain_ev.setdefault(_as_str(_nm), []).append(_vnode)

    def _target_writes(_t, _rhs, _tl) -> None:
        """Record every name a binding target writes. A Subscript target
        (`M[k] = v`) is an ELEMENT write: it does not rebind `M`, but its
        value is domain evidence for `M`."""
        if isinstance(_t, IdentExpr):
            _note_write(_t.name, _rhs, _tl)
        elif isinstance(_t, SubscriptExpr) \
                and isinstance(_t.obj, IdentExpr):
            if _rhs is not None:
                _note_domain(_t.obj.name, _rhs)
        elif isinstance(_t, (TupleExpr, ListExpr)):
            for _el in (_as_list(_t.elements) or []):
                if isinstance(_el, IdentExpr):
                    _note_write(_el.name, None, _tl)

    def _is_dict_read(_node) -> bool:
        return (isinstance(_node, CallExpr)
                and isinstance(_node.func, MemberExpr)
                and _as_str(_node.func.member) in _DICT_READ_MEMBERS
                and len(_as_list(getattr(_node, 'args', None) or [])) <= 1
                and not (getattr(_node, 'kwargs', None) or []))

    def _receiver_ok(_call) -> bool:
        """The write's receiver: a plain name whose toplevel evidence says
        scalar-or-unknown (no str/container value stored into it)."""
        _recv = getattr(_call.func, 'obj', None)
        if not isinstance(_recv, IdentExpr):
            return False
        _rn = _as_str(_recv.name)
        if _rn == 'self':
            return False
        for _ev in (_domain_ev.get(_rn) or []):
            if isinstance(_ev, _REF_VALUE_NODES):
                return False
            if isinstance(_ev, CallExpr) \
                    and isinstance(_ev.func, IdentExpr) \
                    and _as_str(_ev.func.name) in _REF_CALL_BUILTINS:
                return False
        return True

    def _walk_body(_body, _tl) -> None:
        _nodes = gimple_exprtypes._walk_ast(_body or [])
        # Nodes under a nested def/class belong to the nested scope: skip
        # them (the same `inside` construction `_pv_bind_local_structs`
        # uses), except the def/class node itself, whose NAME the enclosing
        # body's flag decides.
        _inside: set = set()
        for _n in _nodes:
            if isinstance(_n, (FunctionDef, StructDef, TraitDef)):
                for _k in gimple_exprtypes._walk_ast(_n):
                    if _k is not _n:
                        _inside.add(gimple_exprtypes._nid(_k))
        for _n in _nodes:
            if gimple_exprtypes._nid(_n) in _inside:
                continue
            if isinstance(_n, AssignStmt):
                _target_writes(_n.target, _n.value, _tl)
            elif isinstance(_n, AugAssignStmt):
                _target_writes(_n.target, None, _tl)
            elif isinstance(_n, MultiAssignStmt):
                for _t in (_as_list(getattr(_n, 'targets', None) or [])):
                    _target_writes(_t, None, _tl)
            elif isinstance(_n, VarDecl):
                _note_write(_as_str(getattr(_n, 'name', '')),
                            getattr(_n, 'value', None), _tl)
            elif isinstance(_n, (ForStmt, Generator, ComptimeForStmt)):
                _target_writes(getattr(_n, 'target', None), None, _tl)
            elif isinstance(_n, WithItem):
                _target_writes(getattr(_n, 'alias', None), None, _tl)
            elif isinstance(_n, ExceptHandler):
                if getattr(_n, 'name', None):
                    _note_write(_as_str(_n.name), None, _tl)
            elif isinstance(_n, WalrusExpr):
                _note_write(getattr(_n, 'name', ''),
                            getattr(_n, 'value', None), _tl)
            elif isinstance(_n, (FunctionDef, StructDef, TraitDef,
                                 LambdaExpr)):
                if _tl:
                    _note_write(getattr(_n, 'name', ''), None, _tl)
            elif isinstance(_n, ComptimeVarStmt):
                if _tl:
                    _note_write(getattr(_n, 'target', ''), None, _tl)
            elif isinstance(_n, ImportStmt):
                if _tl:
                    _ia = getattr(_n, 'alias', None)
                    _note_write(_as_str(_ia) if _ia
                                else _as_str(getattr(_n, 'module', ''))
                                .split('.')[0], None, _tl)

    _walk_body(module_stmts, True)
    for _s in (all_functions or []):
        if isinstance(_s, FunctionDef):
            _walk_body(getattr(_as_funcdef_node(_s), 'body', None), False)
    for _s in (all_structs_for_methods or []):
        if isinstance(_s, StructDef):
            for _m in (_as_list(getattr(_as_structdef_node(_s),
                                        'methods', None) or [])):
                _walk_body(getattr(_as_funcdef_node(_m), 'body', None),
                           False)

    _out: set = set()
    for _nm in writes:
        _rows = writes[_nm]
        if not any(_tl for (_r, _tl) in _rows):
            continue
        _ok = True
        for (_r, _tl) in _rows:
            if not _is_dict_read(_r) or not _receiver_ok(_r):
                _ok = False
                break
        if _ok:
            _out.add(_nm)
    return _out


def param_tagged_defaults(func, names: set[str]) -> dict:
    """`{parameter name: default expression}` for each of `names` that has a
    declared default. `emit_infra._box_param_call_args` boxes an OMITTED
    argument's padded default by this node, so the pad is the same box a
    passed value of that kind would be."""
    # Typed views and a presence test: `getattr(...) or {}` is an untyped word
    # on the self-hosted path, `.get(...)` of a miss is the boxed None (truthy,
    # `is not None`), and the untyped `for _pn in names` read list slots as
    # strings: the compiled compiler died here on the first program with a
    # defaulted parameter.
    _defs: dict = _as_dict(getattr(func, 'param_defaults', None) or {})
    out: dict = {}
    # `names: set[str]` (the signature, both callers pass `param_default_none_names`'s
    # set): the loop variable is then a real `char *`. `list(names)` + an index read
    # made each name a boxed word, and `.lstrip('*')` on it was a strlen of garbage.
    for _pn in names:
        _pk = _pn.lstrip('*')
        if _pk in _defs:
            out[_pn] = _defs[_pk]
    return out


def record_none_defaults(gen, key: str, func, defaults: dict) -> None:
    """Flag, in `gen._param_none_defaults`, each parameter of `func` (callee
    `key`) among `defaults` whose declared default is the literal `None`."""
    for _pn in defaults:
        if gimple_exprtypes.is_none_literal_expr(
                _as_dict(getattr(func, 'param_defaults', None) or {}).get(
                    _as_str(_pn).lstrip('*'))):
            gen._param_none_defaults[_as_str(key) + '\x1f' + _as_str(_pn)] = 1


def param_default_none_names(gen, func, func_key: str = None) -> set:
    """The UNANNOTATED parameters of `func` that must hold the TAGGED word.

    The tagged word is the representation the runtime already has
    (`mojo_box_none` / `mojo_box_int` / `mojo_box_from_bool`, read by
    `mojo_word_is_none`, `mojo_repr_boxed`, `mojo_truthy_word`): a call site
    boxes the argument by its kind and the body's stores and reads dispatch on
    the box's kind. Three sources of evidence put a parameter in the set:

      * declared `= None`: None and the integer 0 are the same bits, and
        `if value is None` / `== 0` must tell them apart;
      * declared a bool literal (`recursive=False`): an omitted argument pads
        the bare 0/1 and `str()` of it prints the integer;
      * a call site in the module passes a bool or None LITERAL for it
        (`callsite_tagged_literal_params`): `g(True)` must reach the body
        as a True, not as the 1 that `str()` would print;
      * declared an integer literal AND validated with `isinstance(p, int)`
        (`param_default_int_tested_names`, `lineno=0`): the omitted pad and
        an explicit `f(0)` are the bare word 0, which the runtime kind test
        answers as None, so the body's own validation rejected its default.

    The later sources apply only to ordinary functions: a generator or
    async def has a coroutine ABI whose slots the coro tables own.

    Excluded when the parameter resolved to a declared C type that already has
    a distinct absent value (an annotated parameter keeps its annotation, and
    an UNANNOTATED one that usage inference or its call sites resolved to a
    pointer/container, a nullable `char *` where None is NULL, keeps that
    type). Only a slot that would otherwise be the plain `int64_t` word is
    boxed."""
    out: set = set()
    _fname = _as_str(getattr(func, 'name', ''))
    _key = _as_str(func_key) if func_key is not None else _fname
    # Typed views, explicit loops, presence tests (see `param_tagged_defaults`):
    # the comprehension, the `.get(_key) or ()` and `_pn in _calls` on the boxed
    # None were `mojo_list_contains_str` on a non-list in the compiled compiler.
    _ann_has: dict = {}      # parameter name -> True when it carries an annotation
    _coro_fn = bool(getattr(func, 'is_generator', False)
                    or getattr(func, 'is_async', False))
    from mojo.middle.funcs_shared import number_params
    _numbers: set = number_params(func)     # a float argument is a box
    if _numbers:
        gen._number_words = True
        out |= _numbers
    _plist: list = _as_list(getattr(func, 'params', None) or [])
    for _pi in range(len(_plist)):
        _p: list = _as_list(_plist[_pi])
        # `object` is no representation decision: "any value", so it carries the
        # tagged word exactly as an unannotated parameter does (decision rule 2).
        _ann_has[_as_str(_p[0])] = (len(_p) > 1 and not _ann_absent(_p[1])
                                    and _as_str(_p[1]).strip() != 'object')
    _cst: dict = _as_dict(getattr(gen, '_callsite_tagged_params', None) or {})
    _calls: set = set()
    if _key in _cst:
        _calls = _as_set(_cst[_key])
    # The int-default kind-tested source (`param_default_int_tested_names`
    # carries its own plain-slot and ordinary-function gates, so its members
    # enter directly): computed once per call, shared by its callers in
    # `param_boxed_names` (through this set) and module_gen's kind table.
    _int_tested: set = param_default_int_tested_names(gen, func, func_key)
    for _pn in _ann_has:
        if _ann_has[_pn] or _as_str(_pn).startswith('*'):
            continue
        if _as_str(_pn) in _int_tested:
            out.add(_as_str(_pn))
            continue
        _none = param_default_is_none(func, _pn)
        if not _none:
            if _coro_fn:
                continue
            if not (param_default_is_bool(func, _pn) or _pn in _calls):
                continue
        if not _plain_word_slot(gen, func, _key, _pn):
            continue
        out.add(_as_str(_pn))
    return out


def param_none_default_word_names(gen, func, func_key: str = None) -> set:
    """ANNOTATED parameters declared `= None` whose slot resolved to the plain
    word (`Optional[Int] = None`, `Optional[String] = None` is a pointer and
    is excluded).

    `param_default_none_names` deliberately keeps annotated parameters out of
    the TAGGED-word set: making the slot a box turns every arithmetic use of
    it into a dynamic-word operation, and boxing the annotated
    `Optional[Int]` parameters of `std/collections/{list,deque,interval}.mojo`
    and `std/os/{os,process}.mojo` re-broke all five (measured 2026-11-21 and
    again on this change). But the None QUESTION is still theirs: an omitted
    argument pads `mojo_box_none()` (`calls_shared._default_expr_to_pair`'s
    `IdentExpr('None')` arm), so the body's `if x is None` must read the
    box's kind — while every other use keeps the plain word the annotation
    declares. This set is exactly that test's evidence; it marks nothing on
    the value (`WordFacts` stays untouched), so no arithmetic changes."""
    out: set = set()
    _fname = _as_str(getattr(func, 'name', ''))
    _key = _as_str(func_key) if func_key is not None else _fname
    for _p in _as_list(getattr(func, 'params', None) or []):
        _p = _as_list(_p)
        _pn = _as_str(_p[0])
        if not _pn or _pn.startswith('*'):
            continue
        _ann = _p[1] if len(_p) > 1 else None
        if _ann is None or _ann_absent(_ann) or _as_str(_ann).strip() == 'object':
            continue
        if not param_default_is_none(func, _pn):
            continue
        if not _plain_word_slot(gen, func, _key, _pn):
            continue
        out.add(_pn)
    return out


def _plain_word_slot(gen, func, key, pname) -> bool:
    """True when an unannotated parameter's resolved C type is the plain
    `int64_t` word (or still unresolved), i.e. the slot a tagged word may take.
    A slot usage inference or the call-site kind scan typed as a pointer or
    container keeps that type."""
    # The signature the declaration pass registered (`func_param_types`,
    # positional, receiver included) is the type the CALL SITES were compiled
    # against. A slot it resolved to a pointer (`Scope(None)` beside
    # `Scope(self.closure_scope)`: `Scope *`) keeps it even when the usage
    # inference left the slot `int64_t` and the call-site pass could not prove
    # the arguments' kind: boxing it would declare `int64_t parent` while every
    # caller passes the `Scope *` (gimple_lint `arg-int-ptr`).
    # Call sites that pass BOTH a scalar and a reference (`pick(1, "")`, `pick(1, 0)`,
    # `pick(1, None)`) make the slot the tagged word whatever usage inference typed it:
    # a `char *` inferred from the one str argument is not the slot's kind. (GIR 5c, rule 2.)
    if gen._param_value_class(_as_str(key), _as_str(pname)) == 'mixed':
        return True
    _reg = getattr(gen, 'func_param_types', None)
    _reg_sig = _as_dict(_reg).get(_as_str(key)) if _reg is not None else None
    if _reg_sig is not None and func is not None:
        _fps: list = _as_list(getattr(func, 'params', None) or [])
        for _fi in range(len(_fps)):
            _fp: list = _as_list(_fps[_fi])
            if _as_str(_fp[0]) == _as_str(pname):
                if _fi < len(_reg_sig):
                    _rct = _reg_sig[_fi]
                    if isinstance(_rct, str) and gimple_ctypes.TypeLattice.ends_in_star(_rct):
                        return False
                break
    _all = getattr(gen, '_inferred_param_types', None) or {}
    # No `hasattr(d, 'get')` guards here: the compiled compiler answers False
    # for one on a dict it cannot type, which hid every inferred pointer type
    # and boxed `ppid` in `for pid, parent in ppid.items()`.
    _fn_types = _as_dict(_all).get(_as_str(key))
    _ct = _as_dict(_fn_types).get(_as_str(pname)) if _fn_types is not None else None
    if isinstance(_ct, str) and not gimple_ctypes.TypeLattice.is_int_word(_ct):
        return False
    if not isinstance(_ct, str):
        # The other resolver `_param_ctype` consults for an unannotated
        # parameter is the whole-module call-site kind scan. A slot every
        # call site passes a str/float for is that type, not the box.
        try:
            import mojo.middle.coro as _coro
            _ck = _coro._CALLSITE_PARAM_KINDS.get(
                _as_str(getattr(func, 'name', '')), {}).get(_as_str(pname))
            if isinstance(_ck, str) and not gimple_ctypes.TypeLattice.is_int_word_or_none(_coro._KIND_TO_SLOT_CTYPE.get(
                    _ck)):
                return False
        except Exception:
            pass
    return True


# The value kind an `isinstance(p, T)` type argument names, by the BUILTIN
# name `T` carries (a tuple of names is read as all of them). The same
# container-vs-scalar split the annotation twin draws, so `selected =
# [selected]` beside `isinstance(selected, str)` is the method-free spelling
# of the annotation lie the detector exists for.
_PARAM_ISINSTANCE_KIND = {
    'str': 'str',
    'bytes': 'bytes', 'bytearray': 'bytes',
    'int': 'int', 'bool': 'bool', 'float': 'float',
    'list': 'list', 'tuple': 'list',
    'dict': 'dict', 'frozendict': 'dict',
    'set': 'set', 'frozenset': 'set',
}

# The one-argument reads of a parameter that name a kind: the string-only
# method set is `mojo.middle.types`' own (`is_string_only_method`, shared
# with the method dispatch on an unknown-kind receiver), and `decode`/`hex`
# are `_infer_param_types`'s BYTES_ONLY_METHODS — the only member calls
# that exist on exactly one builtin kind, so `p.strip()` beside `p = [p]`
# is the method-call spelling of the `isinstance` read above.
_PARAM_BYTES_ONLY_METHODS = ('decode', 'hex')


def _param_binds_kind_other_than(gen, body: list, pname: str, kind: str) -> bool:
    """Does a binding in `body` (not inside a nested def) assign `pname` a
    value whose provable kind (`_param_value_binding_kind`) contradicts `kind`?

    `None` (unknown) and `'none'` are compatible with every kind, and the
    numeric family (`int`/`bool`) is one kind. Used for a DEFAULT-VALUE
    evidence question (`funcs_shared._default_literal_param_ctype`): a
    container-literal default no longer describes the slot when the body
    rebinds the parameter to a value of another kind (a string beside `()`)."""
    for n in _each_binding(body or []):
        value = None
        if isinstance(n, AssignStmt):
            if not isinstance(n.target, IdentExpr) or _as_str(n.target.name) != pname:
                continue
            value = n.value
        elif isinstance(n, VarDecl):
            if _as_str(getattr(n, 'name', '')) != pname:
                continue
            value = n.value
        else:
            continue
        val_kind = _param_value_binding_kind(gen, value)
        if val_kind is None or val_kind == 'none' or val_kind == kind:
            continue
        if _param_kinds_are_numeric(kind, val_kind):
            continue
        return True
    return False


def _untyped_param_mixed_kinds(gen, pname: str, body, defaults=None) -> str | None:
    """The category of disagreement an UNANNOTATED parameter's OWN body use
    proves between the kinds it holds, or None.

    The annotation-less twin of `_param_annotation_conflict`. That rule
    compares the annotation's kind against the body's provable bindings;
    with no annotation there is nothing to contradict, so BOTH sides come
    from the body: a BINDING of the parameter to a kind (`selected =
    [selected]` — the container the body stores through the slot) beside a
    READ of it as a named kind (`isinstance(selected, str)`, a string-only
    or bytes-only method call). Two kinds that do not agree is the same
    "no single C type" shape the annotation rule covers, and the tagged
    `int64_t` word is the same answer, with the same categories, so the
    declaration (`funcs_shared._param_ctype`), the body's stores and reads
    (`emit_infra.boxed_param_names`) and the call sites (`param_boxed_names`)
    apply one rule instead of two.

    Kind-neutral uses contribute nothing: a membership test, truthiness, an
    iterable-consuming builtin (`frozenset(selected)` accepts a str and a
    list alike) and a bare `print` each say which KINDS are possible, not
    which one the value is. `None` means no provable disagreement: fewer
    than two kinds, a same-family numeric pair (`True` beside `5`), or a
    container beside a container (both arms are already bare words).
    """
    _pn = _as_str(pname)
    _kinds: set = set()
    # The declared DEFAULT is the parameter's first binding: a container
    # default beside a body store of a scalar (`def g(r=()): r = "a"`) is the
    # same mixed-kind slot as two body bindings, and needs the same tag.
    _pdefs = defaults or {}
    if _pn in _pdefs:
        _dk = _param_value_binding_kind(gen, _pdefs[_pn])
        if _dk is not None and _dk != 'none':
            _kinds.add(_dk)
    for n in _each_binding(body or []):
        value = None
        if isinstance(n, gimple_ctypes.AssignStmt):
            if isinstance(n.target, gimple_ctypes.IdentExpr) \
                    and _as_str(n.target.name) == _pn:
                value = n.value
        elif isinstance(n, gimple_ctypes.VarDecl):
            if _as_str(getattr(n, 'name', '')) == _pn:
                value = n.value
        else:
            continue
        _k = _param_value_binding_kind(gen, value)
        if _k is not None and _k != 'none':
            _kinds.add(_k)
    # `_walk_ast`, not a hand walk: it is the one whole-node traversal this
    # file already trusts for pre-pass scans (`_seed_addressed_locals`), it
    # is memoized per node, and descending into a nested def is right, not
    # an overreach — a closure that reads the parameter names a real use.
    for n in gimple_exprtypes._walk_ast(body or []):
        if not isinstance(n, gimple_ctypes.CallExpr):
            continue
        _fn = n.func
        if isinstance(_fn, gimple_ctypes.IdentExpr) \
                and _as_str(_fn.name) == 'isinstance' \
                and len(n.args or []) == 2:
            _arg0 = n.args[0]
            if isinstance(_arg0, gimple_ctypes.IdentExpr) \
                    and _as_str(_arg0.name) == _pn:
                _targ = n.args[1]
                _tnames = []
                if isinstance(_targ, gimple_ctypes.TupleExpr):
                    _tnames = list(_targ.elements or [])
                else:
                    _tnames = [_targ]
                for _t in _tnames:
                    if isinstance(_t, gimple_ctypes.IdentExpr):
                        _tk = _PARAM_ISINSTANCE_KIND.get(_as_str(_t.name))
                        if _tk is not None:
                            _kinds.add(_tk)
        elif isinstance(_fn, gimple_ctypes.MemberExpr):
            _obj = _fn.obj
            if isinstance(_obj, gimple_ctypes.IdentExpr) \
                    and _as_str(_obj.name) == _pn:
                _m = _as_str(_fn.member)
                if gimple_ctypes.is_string_only_method(_m):
                    _kinds.add('str')
                elif _m in _PARAM_BYTES_ONLY_METHODS:
                    _kinds.add('bytes')
    if len(_kinds) < 2:
        return None
    _scalars = {k for k in _kinds if not _param_kind_is_container(k)}
    _has_container = any(_param_kind_is_container(k) for k in _kinds)
    if _has_container and _scalars:
        return 'value'
    if not _has_container:
        # All scalar. Collapse the numeric family the annotation twin does:
        # `True` beside `5` is one kind, not a disagreement.
        _distinct = {('num' if (gimple_ctypes.TypeLattice.is_c_int(k) or gimple_ctypes.TypeLattice.is_cpp_bool(k)) else k) for k in _scalars}
        if len(_distinct) > 1:
            return 'scalar'
    return None


def _untyped_param_mixed_kinds_cached(gen, pname: str, body, defaults=None) -> str | None:
    """`_untyped_param_mixed_kinds`, memoized per (body identity, name).

    The signature, the forward declaration, the return-type seeds and the
    call-site registry all ask this same question for the same parameter
    (`_param_ctype` is reached from every one of them), and a large
    function's body walk is not free. Cached on the generator the way
    `_param_annotation_cached` is, with the same key: one compile keeps
    every body list alive, so identity cannot be recycled underneath it,
    and a fresh compile is a fresh generator."""
    cache = getattr(gen, '_untyped_param_conflict_cache', None)
    if cache is None:
        cache = {}
        gen._untyped_param_conflict_cache = cache
    # The key is two STRINGS, not the body's raw address beside the name: an int
    # slot holding a live container's address is read by the runtime as that
    # container (a nested tuple), and a list cannot be a dict key -- on the
    # self-hosted path that raised `unhashable type: 'list'` for every program
    # with a function. The address is a unique spelling of the body's identity.
    key = (str(id(body)) if body is not None else '<none>', _as_str(pname),
           str(id(defaults)) if defaults else '<none>')
    got = cache.get(key)
    if got is not None:
        return got if got != '<none>' else None
    ans = _untyped_param_mixed_kinds(gen, pname, body or [], defaults)
    cache[key] = '<none>' if ans is None else ans
    return ans


def untyped_param_mixed_kinds(gen, pname: str, body, defaults=None) -> str | None:
    """Public spelling of `_untyped_param_mixed_kinds_cached` for the
    codegen's parameter-type resolver and boxed-name scans (the middle tier
    owns the rule; the backend only consumes its answer, so the
    binding/read classification cannot drift between the two). `defaults` is
    the function's `param_defaults` map: the declared default is a binding
    like any in the body."""
    return _untyped_param_mixed_kinds_cached(gen, pname, body, defaults)


def _untyped_param_names(params) -> set:
    """UNANNOTATED, non-star parameter names of a FunctionDef's `params`."""
    out: set = set()
    for _p in (params or []):
        _pn = _as_str(_p[0] if isinstance(_p, (tuple, list)) else _p)
        if _pn.startswith('*'):
            continue
        _ann = _p[1] if isinstance(_p, (tuple, list)) and len(_p) > 1 else None
        if _ann_absent(_ann):
            out.add(_pn)
    return out


def _untyped_param_usage(body, untyped: set) -> tuple:
    """The body uses, in ONE walk, that decide an unannotated parameter's
    None-word convention: the names tested against `None`, and the names
    used as a reference (attribute read, subscript, `for` iterable)."""
    _none_tested: set = set()
    _reference_used: set = set()
    for _n in gimple_exprtypes._walk_ast(body or []):
        if isinstance(_n, gimple_ctypes.BinaryOp) and _as_str(_n.op) in ('is', 'is not', '==', '!='):
            for _a, _b in ((_n.left, _n.right), (_n.right, _n.left)):
                if isinstance(_a, gimple_ctypes.IdentExpr) \
                        and _as_str(_a.name) in untyped \
                        and (isinstance(_b, gimple_ctypes.NoneLiteral)
                             or (isinstance(_b, gimple_ctypes.IdentExpr)
                                 and gimple_ctypes.TypeLattice.is_none_type(_as_str(_b.name)))):
                    _none_tested.add(_as_str(_a.name))
        elif isinstance(_n, gimple_ctypes.MemberExpr) \
                and isinstance(_n.obj, gimple_ctypes.IdentExpr) \
                and _as_str(_n.obj.name) in untyped:
            _reference_used.add(_as_str(_n.obj.name))
        elif isinstance(_n, gimple_ctypes.SubscriptExpr) \
                and isinstance(_n.obj, gimple_ctypes.IdentExpr) \
                and _as_str(_n.obj.name) in untyped:
            _reference_used.add(_as_str(_n.obj.name))
        elif isinstance(_n, gimple_ctypes.ForStmt) \
                and isinstance(_n.iterable, gimple_ctypes.IdentExpr) \
                and _as_str(_n.iterable.name) in untyped:
            _reference_used.add(_as_str(_n.iterable.name))
    return _none_tested, _reference_used


def reference_used_untyped_params(body, untyped: set) -> set:
    """The unannotated parameter names (from `untyped`) `body` uses as a
    REFERENCE (attribute/subscript/for). Used by the body-side None compare
    of a function whose parameter set was already established."""
    if not untyped:
        return set()
    _, _ref = _untyped_param_usage(body or [], untyped)
    return _ref


def param_none_box_names(gen, func) -> set:
    """UNANNOTATED, non-star parameters whose `None` crosses an imported
    call as the shared None BOX: every unannotated parameter the body does
    NOT use as a reference.

    This is the imported-callee superset of `param_none_test_names`: the
    importer must keep a literal `None` boxed for a parameter whose body
    prints/consumes the word even when the body never asks `is None`
    (`show_pair(None, 0)` printed `0` for the None argument when the
    importer unboxed it to the bare 0). Parameters used as a reference keep
    the NULL/0 convention, where the bare 0 IS None (`v[0]` must still
    dereference a NULL/0 None), so they are excluded exactly as
    `param_none_test_names` excludes them."""
    _untyped = _untyped_param_names(getattr(func, 'params', None) or [])
    if not _untyped:
        return set()
    _, _reference_used = _untyped_param_usage(
        getattr(func, 'body', None) or [], _untyped)
    out: set = set()
    for _pn in _untyped:
        if _pn not in _reference_used:
            out.add(_pn)
    return out


def _annotated_scalar_param_names(params) -> set:
    """The ANNOTATED, non-star parameter names whose annotation is a plain
    scalar (the int/float/bool vocabulary, Mojo or Python spelling): the slots
    a call site can hand the shared None BOX to even though the annotation
    names a value type -- Python enforces nothing, so `def f(x: int)` receives
    what `f(d.get('z'))` actually passes.

    Excluded: `object` (no representation decision -- its call sites decide,
    and the untyped/dyn machinery already covers it), `Optional[...]`/
    `Union[...]`/`|` spellings (the erased-representation rules own those,
    `param_none_default_word_names` for the `= None` default), and anything
    that is not a scalar annotation (a pointer/struct slot keeps its NULL
    convention, where the bare 0 IS None)."""
    out: set = set()
    for _p in (params or []):
        _pn = _as_str(_p[0] if isinstance(_p, (tuple, list)) else _p)
        if not _pn or _pn.startswith('*'):
            continue
        _ann = _p[1] if isinstance(_p, (tuple, list)) and len(_p) > 1 else None
        if _ann_absent(_ann) or not isinstance(_ann, str):
            continue
        _a = _ann.strip()
        if not _a or _a == 'object':
            continue
        if 'Optional' in _a or 'Union' in _a or '|' in _a:
            continue
        if gimple_ctypes.is_scalar_annotation(_a):
            out.add(_pn)
    return out


def param_none_test_names(gen, func) -> set:
    """Parameter names whose body asks a question only the TAGGED word can
    answer: an identity/equality test against `None`
    (`x is None`, `x is not None`, `x == None`, `x != None`).

    `param_boxed_names` INCLUDES these, for the same reason it includes a
    `= None` default: `None` and the integer 0 are the same bare word, so the
    only way the callee can tell them apart is the box the call site hands it.
    Without this the call site UNBOXED the None (`_emit_call`'s
    `mojo_unbox_plain`) and the body's test became `word == 0`, which answers
    True for the integer 0: `def type_name(v): if v is None: ...` reported the
    integer 0 as NoneType where CPython says int (params/29).

    The test must be on the parameter NAME itself. The parameter is UNANNOTATED
    or ANNOTATED SCALAR (`_annotated_scalar_param_names`: item 4 of
    the dict-read-of-zero-is-None remainder -- an annotation is a
    claim the call sites can violate, so `def f(x: int)` handed a missing dict
    read receives the shared None BOX and the body's test must ask the box's
    kind instead of folding to the constant False the proven-int fold answers
    for a declared scalar). An annotated `Optional[...]` slot keeps its own
    (erased) representation, which every other rule already handles.

    A parameter that the body uses as a REFERENCE — an attribute read off it
    (`node.left`), a subscript, or a `for` iterable — is NOT included, even
    when it is also tested against None. `None` for a reference word is the
    NULL pointer, which the call site passes as the bare 0 and which the
    callee's own word compare already answers; boxing it would turn the NULL
    into a heap cell that is not the shared None box and the test would then
    answer False for the tree's empty child (classes/13_binary_tree_inorder
    dereferenced address 0). The box is the answer only for a WORD whose
    kinds are all values (`def type_name(v): ... type(v) ...`)."""
    out: set = set()
    _untyped = _untyped_param_names(getattr(func, 'params', None) or [])
    _names = _untyped | _annotated_scalar_param_names(
        getattr(func, 'params', None) or [])
    if not _names:
        return out
    _none_tested, _reference_used = _untyped_param_usage(
        getattr(func, 'body', None) or [], _names)
    for _pn in _none_tested:
        if _pn not in _reference_used:
            out.add(_pn)
    return out


def param_none_box_question_params(gen, func) -> set:
    """The ANNOTATED SCALAR parameters of `func` whose body asks a None
    question about the parameter itself -- the callee-side half of
    `param_none_test_names`'s annotated extension.

    The three `_reset_func` call sites union this into
    `none_default_params` (`infra_infer.param_none_default_word_names`'s
    output): the body's `x is None` then asks the box's kind
    (`_lbt_boxed_none_compare`'s `_none_default` arm) and the proven-int fold
    (`_lbt_proven_int_is_none`) stays silent for the parameter, because a call
    site can hand it the shared None BOX whatever its annotation says. The
    unannotated None-tested parameters need no seeding (the untyped-parameter
    machinery already marks them), and `= None`-defaulted ones are already in
    `param_none_default_word_names`."""
    _cand = _annotated_scalar_param_names(getattr(func, 'params', None) or [])
    _cand -= _untyped_param_names(getattr(func, 'params', None) or [])
    if not _cand:
        return set()
    _none_tested, _reference_used = _untyped_param_usage(
        getattr(func, 'body', None) or [], _cand)
    return {_pn for _pn in _none_tested if _pn not in _reference_used}


# The calls whose argument is asked about its KIND, not its value. `type(x)`
# and `isinstance(x, T)` are the question itself; `str`/`repr`/`print`/`bool`
# are renderings the runtime dispatches on a box too.
_KIND_NEUTRAL_CALLS = ('type', 'str', 'repr', 'print', 'bool')
_KIND_NEUTRAL_NONE_OPS = ('is', 'is not', '==', '!=')


def param_kind_test_names(gen, func) -> set:
    return _param_kind_test_names_of(
        list(getattr(func, 'params', None) or []), list(getattr(func, 'body', None) or []))


def _param_kind_test_names_of(_params: list, _body0: list) -> set:
    """UNANNOTATED parameter names that the body only ever asks the KIND of:
    `isinstance(x, T)` or `type(x)`.

    Such a parameter has to reach the callee as the TAGGED word, the same rule
    `param_none_test_names` states for `x is None`: on a bare word,
    `isinstance(0, int)` is False (0 is also the NULL/None word) and
    `isinstance(False, int)` is False too (False is the word 0), where CPython
    says True for both — `filter(lambda x: isinstance(x, int), [0, 1, None,
    False])` dropped the 0 and the False (funcs/17). The box carries the kind
    and `mojo_isinstance_p` reads it.

    Conservative on purpose: EVERY occurrence of the parameter must be a
    neutral position — the first argument of `isinstance`, the operand of
    `type`/`str`/`repr`/`print`/`bool`, a truthiness position (the bare body,
    an `if` test, `not x`), or a comparison against `None`. Any other use
    (arithmetic, ordering, an attribute read, a subscript, a `for` iterable,
    an argument to some other call) answers "this body wants the VALUE", and
    a tagged word would then be pointer bits — so the parameter is not
    included and nothing changes for it."""
    out: set = set()
    _untyped: set = set()
    for _p in _params:
        _pn = _as_str(_p[0] if isinstance(_p, (tuple, list)) else _p)
        if _pn.startswith('*'):
            continue
        _ann = _p[1] if isinstance(_p, (tuple, list)) and len(_p) > 1 else None
        if _ann_absent(_ann):
            _untyped.add(_pn)
    if not _untyped:
        return out
    _body = _body0
    # Identity-free bookkeeping: per-name COUNTS of every reference to an
    # untyped name and of every neutral reference, not `id()`-keyed sets. The
    # id-keyed version marked `x` in `type(x)` as neutral, but the later bare
    # check did not find that node's id among the allowed ids on the
    # self-hosted path, so `x` was disqualified and the callback-kind table
    # stayed empty (funcs/34: `seen.append(type(x).__name__)`). A count needs
    # no node identity across two walks.
    _tested: set = set()
    _refs: dict = {}
    _neutral: dict = {}
    for _n in gimple_exprtypes._walk_ast(_body):
        if isinstance(_n, gimple_ctypes.IdentExpr):
            _in = _as_str(_n.name)
            if _in in _untyped:
                _refs[_in] = _refs.get(_in, 0) + 1
            continue
        if isinstance(_n, gimple_ctypes.CallExpr) \
                and isinstance(_n.func, gimple_ctypes.IdentExpr):
            _fname = _as_str(_n.func.name)
            _args = list(getattr(_n, 'args', None) or [])
            if _fname == 'isinstance' and _args:
                _a0 = _args[0]
                if isinstance(_a0, gimple_ctypes.IdentExpr) \
                        and _as_str(_a0.name) in _untyped:
                    _an0 = _as_str(_a0.name)
                    _tested.add(_an0)
                    _neutral[_an0] = _neutral.get(_an0, 0) + 1
            elif _fname == 'type' and _args:
                _a0 = _args[0]
                if isinstance(_a0, gimple_ctypes.IdentExpr) \
                        and _as_str(_a0.name) in _untyped:
                    _an0 = _as_str(_a0.name)
                    _tested.add(_an0)
                    _neutral[_an0] = _neutral.get(_an0, 0) + 1
            elif _fname in _KIND_NEUTRAL_CALLS:
                for _ai in range(len(_args)):
                    _a = _args[_ai]
                    if isinstance(_a, gimple_ctypes.IdentExpr) \
                            and _as_str(_a.name) in _untyped:
                        _an = _as_str(_a.name)
                        _neutral[_an] = _neutral.get(_an, 0) + 1
        elif isinstance(_n, gimple_ctypes.BinaryOp) \
                and _as_str(_n.op) in _KIND_NEUTRAL_NONE_OPS:
            _other_none = (isinstance(_n.left, gimple_ctypes.NoneLiteral)
                           or isinstance(_n.right, gimple_ctypes.NoneLiteral))
            if _other_none:
                _sides = [_n.left, _n.right]
                for _si in range(2):
                    _a = _sides[_si]
                    if isinstance(_a, gimple_ctypes.IdentExpr) \
                            and _as_str(_a.name) in _untyped:
                        _an = _as_str(_a.name)
                        _neutral[_an] = _neutral.get(_an, 0) + 1
        elif isinstance(_n, gimple_ctypes.UnaryOp) \
                and _as_str(_n.op) == 'not' \
                and isinstance(_n.operand, gimple_ctypes.IdentExpr) \
                and _as_str(_n.operand.name) in _untyped:
            _an = _as_str(_n.operand.name)
            _neutral[_an] = _neutral.get(_an, 0) + 1
    if not _tested:
        return out
    # A name is disqualified when ANY of its references is not a neutral
    # position (a truthiness use, an arithmetic operand, a call's callee, a
    # subscript base, ...): the flat walk counts all of them, and only the
    # neutral positions were counted in `_neutral`.
    _disq: set = set()
    for _pn in _untyped:
        if _refs.get(_pn, 0) != _neutral.get(_pn, 0):
            _disq.add(_pn)
    for _pn in _tested:
        if _pn in _disq:
            continue
        out.add(_pn)
    return out


def _is_identity_view_helper(name: str) -> bool:
    """True for the no-op static-retype helpers (`_as_str` and its per-module twins).
    Plain comparisons, not a module-level frozenset: a module-level constant is not reliably
    readable in the self-hosted compiler."""
    return (name == '_as_str' or name == '_cm_as_str' or name == '_ggc_as_str'
            or name == '_gmm_as_str' or name == '_gmi_as_str' or name == '_as_list'
            or name == '_as_dict' or name == '_as_set' or name == '_as_int')


def forwarded_param_names(gen, func, boxed_map: dict = None) -> set:
    """The parameters of `func` that are merely FORWARDED to a callee
    parameter carrying the tagged word (`param_boxed_names`).

    A callee whose body tests `p is None` lowers that test to
    `mojo_word_is_none(p)`, which answers true only for a box — the bare word
    0 is the integer 0. A value that only PASSES THROUGH this function is at
    that function's own parameter slot, so its box has to survive the
    forwarding hop: the parameter must be flagged here, and every call site of
    THIS function then boxes it (or forwards an existing box through the
    `_cur_untyped_params` pass-through in `box_word_value`).

    Real: CPython's `glob.py`, `_glob2(dirname, pattern, dir_fd, dironly)`
    only forwards `dir_fd` to `_isdir(pathname, dir_fd)`, whose body tests
    `if dir_fd is None:`. Called as `_glob2(root, '**', None, False)` the
    literal None reached `_isdir` as the bare 0, `dir_fd is None` answered
    False, and `os.stat(pathname, dir_fd=0)` failed with
    `AttributeError: st_mode` (globcompiled's recursive `**` walk).

    One hop per call: the caller iterates to a fixpoint (`module_gen`'s
    population pass), which is what resolves a chain of forwards from the end
    of the chain backwards. Callees are the module's FREE functions
    (`gen._func_param_names`, which is also what aligns a positional argument
    with a parameter name); a method call's receiver-relative resolution is a
    different table and is left alone.

    A parameter is flagged only when EVERY reference to it in the body is a
    position a tagged word is still a word in — a call argument (positional or
    keyword), a `return` value, or a `yield` value. A parameter the body also
    does typed arithmetic on (`x + 1`) must keep the raw word its own codegen
    assumes, so it is disqualified; the box is lost across that hop rather
    than corrupting an arithmetic operation, which is the pre-existing
    behaviour and the safe direction."""
    body = getattr(func, 'body', None) or []
    if not body:
        return set()
    _pnames = [_as_str(p[0] if isinstance(p, (tuple, list)) else p)
               for p in (getattr(func, 'params', None) or [])]
    params = {n for n in _pnames
              if n and not n.startswith('*') and n not in ('self', 'cls')}
    if not params:
        return set()
    fpn = getattr(gen, '_func_param_names', None) or {}
    bmap = (boxed_map if boxed_map is not None
            else (getattr(gen, '_param_box_names', None) or {}))
    out: set = set()

    def _forwarded(node):
        return (isinstance(node, gimple_ctypes.IdentExpr)
                and _as_str(node.name) in params)

    # Every node that is a whole argument / return / yield value: a reference
    # to the parameter AS THAT NODE is kind-agnostic, any other reference is
    # not. Keyed by id() because these are the very objects the flat walk
    # yields (a compound expression such as `x + 1` is its own node, so the
    # `x` inside it is not in this set and disqualifies the parameter).
    _ok = set()
    for _n in gimple_exprtypes._walk_ast(body):
        if isinstance(_n, gimple_ctypes.CallExpr):
            for _a in (getattr(_n, 'args', None) or []):
                _ok.add(id(_a))
            for _kw in (getattr(_n, 'kwargs', None) or []):
                if len(_kw) > 1:
                    _ok.add(id(_kw[1]))
        elif isinstance(_n, gimple_ctypes.ReturnStmt):
            if getattr(_n, 'value', None) is not None:
                _ok.add(id(_n.value))
        elif isinstance(_n, (gimple_ctypes.YieldExpr,
                             gimple_ctypes.YieldFromExpr)):
            if getattr(_n, 'value', None) is not None:
                _ok.add(id(_n.value))

    for _n in gimple_exprtypes._walk_ast(body):
        if not isinstance(_n, gimple_ctypes.CallExpr):
            continue
        _callee = getattr(_n, 'func', None)
        if not isinstance(_callee, gimple_ctypes.IdentExpr):
            continue
        _cn = _as_str(_callee.name)
        # An IDENTITY VIEW helper (`_as_str(x)` and its per-module twins) is a static retype
        # of the same word, not a consumer that tests it for None: forwarding a parameter
        # into one is no evidence the parameter needs the tagged word. Flagging it boxed
        # every str argument of `starred_slot_name(slot)` (body `_as_str(slot).strip()`) and
        # `_emit_word_copy`'s type params, so the callee read the box's tag byte `\x01` as
        # its text (T1 `canon.leaf leaf=\x01`, funcs_04 + ~11 programs).
        if _is_identity_view_helper(_cn):
            continue
        _cnames = fpn.get(_cn)
        _boxed = bmap.get(_cn)
        if not _cnames or not _boxed:
            continue
        for _i, _a in enumerate(getattr(_n, 'args', None) or []):
            if (_i < len(_cnames) and _as_str(_cnames[_i]) in _boxed
                    and _forwarded(_a)):
                out.add(_as_str(_a.name))
        for _kw in (getattr(_n, 'kwargs', None) or []):
            if len(_kw) < 2:
                continue
            if _as_str(_kw[0]) in _boxed and _forwarded(_kw[1]):
                out.add(_as_str(_kw[1].name))
    if not out:
        return out
    _bad = set()
    for _n in gimple_exprtypes._walk_ast(body):
        if (isinstance(_n, gimple_ctypes.IdentExpr)
                and _as_str(_n.name) in out and id(_n) not in _ok):
            _bad.add(_as_str(_n.name))
    return out - _bad


def call_has_name_argument(call) -> bool:
    """Does `call` pass a whole name (an `IdentExpr`) as any argument? Only such
    an argument can forward a tagged word (`forwarded_tagged_dest_names`), so a
    call without one needs no caller-side evaluation at all."""
    for _a in (getattr(call, 'args', None) or []):
        if isinstance(_a, IdentExpr):
            return True
    for _kw in (getattr(call, 'kwargs', None) or []):
        if len(_kw) > 1 and isinstance(_kw[1], IdentExpr):
            return True
    return False


def forwarded_tagged_dest_names(src_boxed: set, call, callee_fd) -> set:
    """The parameters of `callee_fd` that `call` FORWARDS a tagged word into.

    The destination half of the hop `forwarded_param_names` covers from the
    other end. There, a parameter that is forwarded to a tagged callee parameter
    is flagged so its own box survives. Here the SOURCE is already tagged (its
    own call sites pass a bool/None literal, or it is itself a forwarding
    destination), and the callee parameter the box lands in is not: `g(x, False)`
    inside `h(x)` with `h(True)` boxed `x`, and `def g(a, b)` never sees a
    literal for `a`. Without this rule the hop unboxes `x` to the bare word and
    `g` prints `1` where CPython prints `True`.

    `src_boxed` is the caller's tagged parameter set (`param_boxed_names` plus
    any propagated names). A whole-name argument (an `IdentExpr` naming one of
    them) forwards its box into the callee parameter it binds: positional
    slots are aligned up to the first `*` parameter (a `*` argument ends the
    alignment), a keyword argument by name. Only UNANNOTATED parameters take
    the tag (the same `object`-is-unannotated reading `param_default_none_names`
    uses), and a generator or async callee keeps its coroutine ABI, so neither
    is a destination. A destination that the body does typed arithmetic on is
    deliberately NOT excluded: a tagged parameter already does arithmetic and
    truthiness through the runtime's box helpers (`gimple_tagged_param_arithmetic_and_truth`),
    so a box in that slot reads as CPython's value where the bare word did not.

    Returns the destination names; the caller records them as call-site
    evidence (`gen._callsite_tagged_params`), which `param_default_none_names`
    then gates by the same rules every other tagged parameter passes."""
    out: set = set()
    if not src_boxed:
        return out
    if (bool(getattr(callee_fd, 'is_generator', False))
            or bool(getattr(callee_fd, 'is_async', False))):
        return out
    _pos: list = []        # names aligned with positional arguments
    _untyped: set = set()  # every parameter name a tag may land in
    _star_seen = False
    for _p in (getattr(callee_fd, 'params', None) or []):
        _pn = _as_str(_p[0] if isinstance(_p, (tuple, list)) else _p)
        if _pn.startswith('*'):
            _star_seen = True
            continue
        _ann = _p[1] if isinstance(_p, (tuple, list)) and len(_p) > 1 else None
        _has_ann = (not _ann_absent(_ann)
                    and _as_str(_ann).strip() != 'object')
        if not _has_ann:
            _untyped.add(_pn)
        if not _star_seen:
            _pos.append(_pn)
    for _i, _a in enumerate(getattr(call, 'args', None) or []):
        if isinstance(_a, UnaryOp) and _as_str(_a.op) in ('*', '**'):
            break
        if _i >= len(_pos):
            break
        if (isinstance(_a, IdentExpr) and _as_str(_a.name) in src_boxed
                and _pos[_i] in _untyped):
            out.add(_pos[_i])
    for _kw in (getattr(call, 'kwargs', None) or []):
        if len(_kw) < 2:
            continue
        _kn = _as_str(_kw[0])
        _kv = _kw[1]
        if (_kn in _untyped and isinstance(_kv, IdentExpr)
                and _as_str(_kv.name) in src_boxed):
            out.add(_kn)
    return out


def kwonly_param_names(fd) -> set:
    """The KEYWORD-ONLY parameter names of a `FunctionDef` (or method node).

    `def f(w, *, h=1)` AND every parameter after a `*args` (`def g(*parts,
    sep=" ")`) are keyword-only in Python, while the parser's own `kwonly` list
    records only the bare-star spelling. Free functions and methods both
    register their set with this, so the two tables cannot disagree."""
    _kw_set = set()
    for _kn in (getattr(fd, 'kwonly', None) or []):
        _kw_set.add(_as_str(_kn))
    _after_star = False
    for _kpn, _kpt in (fd.params or []):
        _kpn_s = _as_str(_kpn)
        if _kpn_s.startswith('*'):
            _after_star = True
            continue
        if _after_star:
            _kw_set.add(_kpn_s)
    return _kw_set


def param_boxed_names(gen, func, func_key: str = None,
                     include_forwarded: bool = True) -> set:
    """The parameter names of `func` that need the tagged word: an
    ANNOTATION the body contradicts (a scalar beside a container, or two
    different scalar kinds), NO annotation whose own body use proves the
    same mixed kind (`untyped_param_mixed_kinds`, the annotation-less twin —
    the usage inference picks one kind and the body disproves it), or an
    UNANNOTATED parameter declared `= None` (`param_default_none_names`,
    where None and the integer 0 would otherwise be the same bits).

    Used by the call site to box the argument by its own kind, so the callee
    receives a word that still says what it is. A container-vs-container
    disagreement needs no box (both are already words) and is excluded, as is
    a same-family numeric rebinding."""
    out: set = set()
    body = getattr(func, 'body', None) or []
    for _p in (getattr(func, 'params', None) or []):
        _pn = _as_str(_p[0] if isinstance(_p, (tuple, list)) else _p)
        if _pn.startswith('*'):
            continue
        _ann = _p[1] if isinstance(_p, (tuple, list)) and len(_p) > 1 else None
        if _ann_absent(_ann):
            try:
                _conf = untyped_param_mixed_kinds(
                    gen, _pn, body, getattr(func, 'param_defaults', None))
            except Exception:
                _conf = None
        elif _pn in (getattr(func, '_mojo_dynamic_params', None) or ()):
            # A DYNAMIC-word parameter of a moved generator (`coro._lower_
            # escaping_generators` stamps these): the caller must keep the box a
            # bool or str capture arrives in, or `mojo_unbox_plain` flattens a
            # `False` to the integer 0 before the callee can print it.
            out.add(_pn)
            continue
        else:
            try:
                _ann_ct = gen._resolve_type(_ann)
            except Exception:
                continue
            _conf = _param_annotation_conflict(gen, _pn, _ann_ct, body)
        if _conf == 'value' or _conf == 'scalar':
            out.add(_pn)
    out |= param_default_none_names(gen, func, func_key)
    out |= param_none_test_names(gen, func)
    out |= param_kind_test_names(gen, func)
    # A parameter this function only FORWARDS to a tagged callee parameter
    # (see `forwarded_param_names`) must keep its box across the hop. The
    # caller iterates the forwarding closure to a fixpoint, so chains settle
    # (`module_gen._gmh_record_param_box_names`); `include_forwarded=False` is
    # that caller's per-callee static half.
    if include_forwarded:
        out |= forwarded_param_names(gen, func)
    return out

def _lambda_param_names(lam) -> list:
    """`[(name, None), ...]` for a LambdaExpr's parameters, read by index:
    each entry is a `(pname, default)` 2-tuple (fire_compiler.LambdaExpr)."""
    out = []
    for _li in range(len(lam.params or [])):
        _lp = lam.params[_li]
        out.append((_as_str(_lp[0]), None))
    return out


def callback_kind_param_names(gen, all_functions, module_stmts) -> dict:
    """Which of a function's PARAMETERS receive a first-class callable whose
    own parameter only asks a value's KIND, keyed `{function: {param_name}}`.

    A call `for_each(items, callback)` passes a lambda, and inside `for_each`
    the forwarding call `callback(x)` goes through a function VALUE — where the
    call site cannot see the callee's C ABI and therefore UNBOXES a tagged
    word. For a callback whose body is `type(x).__name__` / `isinstance(x, T)`
    that loses the kind: `False` arrives as the bare 0 and `type(x).__name__`
    says "int" (funcs/34). The lambda is visible at the CALL SITE, so the fact
    is recorded here, before any body is emitted, and the forwarding call keeps
    the box.

    Only a literal lambda argument is read (a name bound to one is a second
    hop this rule deliberately does not chase); a parameter marked by ANY such
    call site is treated as kind-transmitting for the whole function, which is
    the conservative direction for a box (a word is still a word)."""
    _pn_by_fn: dict = {}
    for s in all_functions:
        if isinstance(s, gimple_ctypes.FunctionDef):
            _fd = _as_funcdef_node(s)
            _names = []
            # Index-based, NOT `for _p in ...` plus tuple unpacking: the
            # parameter entries are 2-tuples and the self-hosted compiler
            # boxes names read out of unpacked pairs (see _lambda_param_names).
            for _pi in range(len(_fd.params or [])):
                _p = _fd.params[_pi]
                _pn = _as_str(_p[0] if isinstance(_p, (tuple, list)) else _p)
                _names.append(_pn)
            _pn_by_fn[_as_str(_fd.name)] = _names
    out: dict = {}
    for _n in gimple_exprtypes._walk_ast(list(module_stmts or [])):
        if not (isinstance(_n, gimple_ctypes.CallExpr)
                and isinstance(_n.func, gimple_ctypes.IdentExpr)):
            continue
        _cn = _as_callexpr_node(_n)
        _fname = _as_str(_as_ident_node(_cn.func).name)
        _pnames = _pn_by_fn.get(_fname)
        if not _pnames:
            continue
        _args = list(getattr(_cn, 'args', None) or [])
        for _j in range(min(len(_args), len(_pnames))):
            _an = _args[_j]
            if not isinstance(_an, gimple_ctypes.LambdaExpr):
                continue
            _lam = _as_lambda_node(_an)
            # The params and body go straight in: building a synthetic `FunctionDef(...)` here came
            # back as the null word in the compiled compiler (`func=0` reached the callee), so the
            # callback-kind table was always empty (funcs/34).
            _kt = _param_kind_test_names_of(_lambda_param_names(_lam), [_lam.body])
            if not _kt:
                continue
            _param = _pnames[_j]
            if _param.startswith('*'):
                continue
            out.setdefault(_fname, set()).add(_param)
    return out


def _bind_target_names(target) -> list:
    """The bare names an assignment/for/with target REBINDS: an IdentExpr's
    own name, and every IdentExpr inside a tuple/list unpack target. A
    MemberExpr/SubscriptExpr target (`fn.attr = x`, `fn[0] = x`) mutates the
    value the name holds, it does not rebind the name, so it contributes
    nothing here."""
    _t = type(target).__name__
    if _t == 'IdentExpr':
        return [_as_str(target.name)]
    if _t == 'TupleExpr' or _t == 'ListExpr':
        _out: list = []
        for _el in (getattr(target, 'elements', None) or []):
            _out.extend(_bind_target_names(_el))
        return _out
    return []


def _body_binding_census(fd) -> dict:
    """{name: {'assign': [value nodes], 'other': int}} — every BINDING FORM
    in a function body, per name: the value node of each plain assignment to
    it, and a count of every other form that binds the name (augmented
    assignment, declaration, for/with/except/comprehension target, import,
    walrus, del, global/nonlocal, tuple-unpack target).

    Nested scopes are walked too, which is over-conservative (a nested scope's
    own binding cannot rebind the outer name) but never wrong. Readers:
    `monomorphic_func_value_bindings`, for both of its shapes."""
    _census: dict = {}

    def _add(_nm, _kind, _val=None):
        if not _nm:
            return
        _rec = _census.setdefault(_nm, {'assign': [], 'other': 0})
        if _kind == 'assign':
            _rec['assign'].append(_val)
        else:
            _rec['other'] += 1

    for _n in gimple_exprtypes._walk_ast(getattr(fd, 'body', None) or []):
        _t = type(_n).__name__
        if _t == 'AssignStmt':
            for _nm in _bind_target_names(getattr(_n, 'target', None)):
                _add(_nm, 'assign', getattr(_n, 'value', None))
        elif _t == 'MultiAssignStmt':
            for _tg in (getattr(_n, 'targets', None) or []):
                for _nm in _bind_target_names(_tg):
                    _add(_nm, 'other')
        elif _t == 'AugAssignStmt':
            for _nm in _bind_target_names(getattr(_n, 'target', None)):
                _add(_nm, 'other')
        elif _t == 'VarDecl':
            _add(_as_str(getattr(_n, 'name', '')), 'other')
        elif _t == 'ForStmt':
            for _nm in _bind_target_names(getattr(_n, 'target', None)):
                _add(_nm, 'other')
        elif _t == 'Generator':
            _add(_as_str(getattr(_n, 'target', '')), 'other')
        elif _t == 'WithItem':
            for _nm in _bind_target_names(getattr(_n, 'alias', None)):
                _add(_nm, 'other')
        elif _t == 'ExceptHandler':
            _add(_as_str(getattr(_n, 'name', '') or ''), 'other')
        elif _t == 'WalrusExpr':
            _add(_as_str(getattr(_n, 'name', '')), 'other')
        elif _t == 'ImportStmt':
            _al = getattr(_n, 'alias', None)
            if _al:
                _add(_as_str(_al), 'other')
            else:
                # `import a.b` binds the first component.
                _mod = _as_str(getattr(_n, 'module', ''))
                _parts = _mod.split('.')
                if len(_parts) > 1:
                    _add(_parts[0], 'other')
        elif _t == 'FromImportStmt':
            for _pair in (getattr(_n, 'names', None) or []):
                if isinstance(_pair, (tuple, list)):
                    _nm2 = _pair[1] if (len(_pair) > 1 and _pair[1]) else _pair[0]
                else:
                    _nm2 = _pair
                _add(_as_str(_nm2), 'other')
        elif _t == 'GlobalStmt' or _t == 'NonlocalStmt':
            for _nm in (getattr(_n, 'names', None) or []):
                _add(_as_str(_nm), 'other')
        elif _t == 'DelStmt':
            for _tg in (getattr(_n, 'targets', None) or []):
                for _nm in _bind_target_names(_tg):
                    _add(_nm, 'other')
    return _census


def monomorphic_func_value_bindings(module_stmts) -> dict:
    """{enclosing_function: {value_name: bound_function_name}} — the function
    VALUES this compile can prove a SINGLE callee for, so a call through the
    value can carry that callee's return facts. (Nested dicts, not tuple
    keys: a tuple key hashes by heap address once self-hosted.)

    The indirect-call remainder of the self-host gap list (item 5, deleted
    with its fixes): a call through a function VALUE had no callee name to
    consult, so its result kept the unknown-kind answer (`_word_mark_dyn`) and the
    `is None` question fell to the word compare — an integer 0 read as None
    (`show(pick, 0)` printed the None branch where CPython prints the value).
    Two shapes recover the name, and both are the same statement about a
    different spelling of the callee:

      * a PARAMETER monomorphically bound at every visible call site
        (`show(pick, 1)`; inside `show`, `fn(arg)`): every call of the
        enclosing function contributes the SAME known function at that
        position — positionally, by keyword, or (when a call omits the
        position) from the parameter's declared bare-name default;
      * a LOCAL assigned a known function in the function's own body
        (`f = pick`; later `f(1)`): every assignment of the name is the same
        known function, and no other binding form touches it.

    The read side (`emit_calls._bound_func_callee`) keys the table by the
    ENCLOSING function's own name and the value's source name, and marks the
    call result exactly the way a direct call to the bound function is marked
    (`emit_calls._mark_bound_fnptr_result` mirrors the named-call word block).

    Soundness guards — every one that fails REMOVES the binding, which is
    exactly today's unknown-kind answer, never a wrong mark:

      * the bound callee is a top-level plain (non-generic) FunctionDef of
        THIS compile: the read-side facts (`_callee_returns_plain_int` and
        the return-slot tables) are the callee's own body, which only this
        compile can see. An imported or nested callee keeps the unknown
        answer;
      * the enclosing function ESCAPES as a value nowhere — every occurrence
        of its name in the module is a direct call's callee: an escaped
        function can be called (from here or from another compile) with a
        different value at the position, and those call sites are not this
        compile's to see;
      * the enclosing function is undecorated: a decorator can invoke the
        body with arguments this compile never sees;
      * the value name is rebound by no OTHER binding form anywhere in the
        enclosing function's body — assignments, augmented assignments,
        declarations, for/with/except/comprehension targets, imports, walrus,
        del, global/nonlocal. Nested scopes are included, which is
        over-conservative (a nested scope's own binding cannot rebind the
        outer name) but never wrong. The PARAMETER shape's version of this
        guard is looser and still sound: the body may assign the position
        only the SAME function the call sites bind (then the position holds
        it before AND after the assignment); any other assignment, or any
        other binding form, voids the binding;
      * a call site with a `*`/`**` spread, an unnameable positional slot or
        an unexpected keyword argument removes the binding: the position
        cannot be mapped;
      * the local shape also requires the bound name to be unbound anywhere
        in the function (a same-named local would shadow the global function
        the value actually is) and the value name to not be a parameter of
        the enclosing function (a parameter is bound by the caller, and the
        two shapes would disagree about which binding wins).

    Known limits, all answering "no binding" (today's answer), never a wrong
    mark: a call site whose argument is a LOCAL bound to the function (a
    second hop this rule deliberately does not chase — the same rule
    `callback_kind_param_names` states for its lambda arguments), a lambda
    argument, a binding consumed inside a NESTED def (a lifted closure's
    current name is the lifted one, so the read side's key misses), and a
    CROSS-MODULE call of the enclosing function passing a different value at
    the position (another compile's call site — the same exposure
    `callback_kind_param_names` accepts for its own table).
    """
    _stmts = list(module_stmts or [])
    # The top-level plain function defs of this compile: the only names a
    # binding may point at.
    _toplevel: dict = {}
    for _st in _stmts:
        if type(_st).__name__ != 'FunctionDef':
            continue
        _fd = _as_funcdef_node(_st)
        _nm = _as_str(_fd.name)
        if not _nm or getattr(_fd, 'comptime_params', None):
            continue
        _toplevel.setdefault(_nm, _fd)
    if not _toplevel:
        return {}
    _nodes = gimple_exprtypes._walk_ast(_stmts)

    # -- The escape census: a top-level function whose name occurs ANYWHERE
    # other than a direct call's callee can be called with values this
    # compile never sees (passed on, stored, decorated, read as data).
    _call_func_ids: set = set()
    for _n in _nodes:
        if type(_n).__name__ != 'CallExpr':
            continue
        _fn = getattr(_n, 'func', None)
        if type(_fn).__name__ == 'IdentExpr':
            _call_func_ids.add(gimple_exprtypes._nid(_fn))
    _escaped: set = set()
    for _n in _nodes:
        if type(_n).__name__ != 'IdentExpr':
            continue
        _nm = _as_str(_n.name)
        if _nm in _toplevel and gimple_exprtypes._nid(_n) not in _call_func_ids:
            _escaped.add(_nm)

    # -- The body census of every top-level function: the binding forms each
    # body uses, per name. Both shapes read it -- the parameter shape to void
    # a position the body rebinds, the local shape to find the one name its
    # body assigns the same function everywhere.
    _censuses: dict = {}
    for _st in _stmts:
        if type(_st).__name__ != 'FunctionDef':
            continue
        _cfd = _as_funcdef_node(_st)
        _cfn = _as_str(_cfd.name)
        if _cfn and _cfn not in _censuses:
            _censuses[_cfn] = _body_binding_census(_cfd)

    # -- The parameter shape: per (callee, parameter), the contributions of
    # EVERY visible call site. A contribution is the argument/default NODE
    # for the position, or None when the site cannot be mapped or does not
    # contribute a name this compile knows. NESTED dicts, not tuple keys: a
    # tuple key hashes by heap address once self-hosted (module_gen's
    # `_pair_key` note), so an equal-but-distinct tuple would miss.
    _sites: dict = {}

    def _site_contrib(_fd, _fname, _args, _kwargs):
        """One call site's contributions, or None for the whole function when
        the site's shape cannot be mapped at all."""
        _params = getattr(_fd, 'params', None) or []
        _kwonly = set(_as_str(_k) for _k in (getattr(_fd, 'kwonly', None) or []))
        _pnames = [_as_str(_p[0]) for _p in _params]
        # A spread argument cannot be mapped to a position.
        for _a in _args:
            if (type(_a).__name__ == 'UnaryOp'
                    and _as_str(getattr(_a, 'op', '')) in ('*', '**')):
                return None
        _pos_slots = [_pn for _pn in _pnames
                      if not _pn.startswith('*') and _pn not in _kwonly]
        _has_varargs = any(_pn.startswith('*') for _pn in _pnames)
        _contrib: dict = {}
        for _i in range(len(_args)):
            if _i < len(_pos_slots):
                _contrib[_pos_slots[_i]] = _args[_i]
            elif not _has_varargs:
                # More positionals than parameters and no `*args`: the binder
                # refuses the call, so its shape cannot be trusted.
                return None
        # Index-based, NOT `for _kn, _kv in _kwargs`: the self-hosted compiler
        # boxes names read out of unpacked pairs (the `_pn_by_fn` note above).
        for _ki in range(len(_kwargs)):
            _kp = _kwargs[_ki]
            _kn = _as_str(_kp[0] if isinstance(_kp, (tuple, list)) else _kp)
            _kv = _kp[1] if isinstance(_kp, (tuple, list)) and len(_kp) > 1 else None
            if _kn in _pnames:
                _contrib[_kn] = _kv
            elif not any(_pn.startswith('**') for _pn in _pnames):
                # An unexpected keyword and no `**kwargs`: the binder refuses
                # the call, so its shape cannot be trusted.
                return None
        # A parameter this site does not contribute: its declared bare-name
        # default is the contribution (a non-name default, or no default, is
        # None -- the position is unknown here).
        _dflts = getattr(_fd, 'param_defaults', None) or {}
        for _pn in _pnames:
            if _pn.startswith('*') or _pn in _contrib:
                continue
            _d = _dflts.get(_pn)
            _contrib[_pn] = _d if (_d and type(_d).__name__ == 'IdentExpr') else None
        return _contrib

    for _n in _nodes:
        if type(_n).__name__ != 'CallExpr':
            continue
        _fn = getattr(_n, 'func', None)
        if type(_fn).__name__ != 'IdentExpr':
            continue
        _callee = _as_str(_fn.name)
        _fd = _toplevel.get(_callee)
        if not _fd or _callee in _escaped:
            continue
        if getattr(_fd, 'decorators', None):
            # A decorator can invoke the body with arguments this compile
            # never sees: the position is not monomorphic.
            continue
        _contrib = _site_contrib(_fd, _callee,
                                  list(getattr(_n, 'args', None) or []),
                                  list(getattr(_n, 'kwargs', None) or []))
        _params = getattr(_fd, 'params', None) or []
        _pnames = [_as_str(_p[0]) for _p in _params]
        if _contrib is None:
            # An unmappable site voids EVERY position of this function.
            _per = _sites.setdefault(_callee, {})
            for _pn in _pnames:
                if not _pn.startswith('*'):
                    _per.setdefault(_pn, []).append(None)
            continue
        _per = _sites.setdefault(_callee, {})
        for _pn in _pnames:
            if _pn.startswith('*'):
                continue
            _per.setdefault(_pn, []).append(_contrib.get(_pn))

    _out: dict = {}
    for _fname, _per in _sites.items():
        for _pn, _contribs in _per.items():
            if not _contribs:
                continue
            _g_first = ''
            _ok = True
            for _c in _contribs:
                if not _c or type(_c).__name__ != 'IdentExpr':
                    _ok = False
                    break
                _g = _as_str(_c.name)
                if _g not in _toplevel:
                    # Not a function of this compile (a local, an import, a
                    # literal): the position is not monomorphic on a known
                    # name.
                    _ok = False
                    break
                if not _g_first:
                    _g_first = _g
                elif _g != _g_first:
                    _ok = False
                    break
            if not _ok or not _g_first:
                continue
            # The REBIND guard: the body assigning the position another
            # function makes the call-site binding stale (the assignment wins
            # from that statement on). The binding survives only when every
            # assignment of the name in the body is the SAME function the
            # call sites bind -- then the position holds it before AND after
            # the assignment. Any other binding form voids it.
            _rec = (_censuses.get(_fname) or {}).get(_pn)
            if _rec:
                _rebind_ok = not _rec['other']
                for _av in _rec['assign']:
                    if (not _av or type(_av).__name__ != 'IdentExpr'
                            or _as_str(_av.name) != _g_first):
                        _rebind_ok = False
                        break
                if not _rebind_ok:
                    continue
            _out.setdefault(_fname, {})[_pn] = _g_first

    # -- The local shape: a local of a top-level function's own body assigned
    # the same known function everywhere, with no other binding form on the
    # name and no binding form on the bound name (a shadow).
    for _st in _stmts:
        if type(_st).__name__ != 'FunctionDef':
            continue
        _fd = _as_funcdef_node(_st)
        _fname = _as_str(_fd.name)
        if not _fname:
            continue
        _census = _censuses.get(_fname) or {}
        _param_names = set()
        for _p in (getattr(_fd, 'params', None) or []):
            _param_names.add(_as_str(_p[0] if isinstance(_p, (tuple, list)) else _p))
        for _pn, _rec in _census.items():
            if _pn in _param_names:
                # A parameter is bound by the caller; the two shapes would
                # disagree about which binding wins.
                continue
            if _rec['other'] or not _rec['assign']:
                continue
            _g_first = ''
            _g_ok = True
            for _av in _rec['assign']:
                if not _av or type(_av).__name__ != 'IdentExpr':
                    _g_ok = False
                    break
                _g = _as_str(_av.name)
                if _g not in _toplevel or _g in _param_names:
                    _g_ok = False
                    break
                if not _g_first:
                    _g_first = _g
                elif _g != _g_first:
                    _g_ok = False
                    break
            if not _g_ok or not _g_first:
                continue
            # The bound name must be unbound in this function: a same-named
            # local would shadow the global function the value actually is.
            if _g_first in _census:
                continue
            # (The two shapes are disjoint by construction: this loop only
            # binds names that are NOT parameters, and the parameter shape
            # above only binds parameters.)
            _out.setdefault(_fname, {})[_pn] = _g_first
    return _out


def _seed_addressed_locals(gen, body: list):
    """Pre-scan `body` (BEFORE any statement in it compiles) for every
    plain-call `UnsafePointer(to=x)` / `Pointer(to=x)` / `OwnedPointer(
    to=x)` / `ArcPointer(to=x)` (the keyword-argument constructor shape
    with no `[T]` subscript -- see `_lower_call`'s own handling of it in
    gimple_gen_calls.py) whose `to=` target is a bare identifier, and
    record that name in `self._addressed_locals` up front.

    Must run as a genuine whole-body PRE-pass, not a mark-as-you-go step
    at the address-of call site itself: `-fgimple`'s addressability
    restriction is WHOLE-FUNCTION, not flow-sensitive, so a read of the
    same name occurring TEXTUALLY BEFORE its own `UnsafePointer(to=...)`
    call needs the exact same `_lower_IdentExpr` materialization
    treatment as one occurring after (confirmed via std/collections/
    list.mojo's SIMD `extend` overload, whose `assert count <= value.
    size` reads `value` several lines before its own `UnsafePointer(to=
    value)` -- marking only at the call site left that earlier read
    unprotected, a real regression this pre-pass fixes). No type lookup
    is needed here (unlike `_seed_mut_captured_local_types`'s heap-
    boxing, which must declare a concrete pointee ctype up front):
    `_lower_IdentExpr` already computes each name's ctype itself, at
    the point it materializes a read of it."""
    _nodes = gimple_exprtypes._walk_ast(body)
    for node in _nodes:
        if not isinstance(node, CallExpr):
            continue
        # `_as_callexpr_node(node).args` / `len(...) == 0`, NOT `not
        # node.args`: an empty args MojoList is a NON-NULL pointer, so
        # `not node.args` is FALSE self-hosted and this skipped every
        # no-positional-arg pointer ctor — see the `to=` note below.
        _cn = _as_callexpr_node(node)
        if not isinstance(_cn.func, IdentExpr):
            continue
        if len(_cn.args or []) != 0:
            continue
        # `_as_str(_as_ident_node(node.func).name)`: `node` is an untyped
        # element of `_walk_ast`'s output, so `node.func.name` is a reflective
        # read; without the tags the membership test below missed and the
        # whole `to=` pre-registration silently no-op'd.
        if _as_str(_as_ident_node(node.func).name) not in _POINTER_CTOR_NAMES:
            continue
        # Index-based, NOT `for k, v in node.kwargs:` — the 2-tuple unpack
        # boxes both slots to int64_t self-hosted, so `k == 'to'` never
        # matched and `value` was never added to `_addressed_locals`. Then
        # `_lower_call`'s addressed-local fast path missed and
        # `UnsafePointer(to=value)` emitted `(uint64_t *)0` (a null pointer)
        # instead of `&value` (repro: std/test/memory/uninit_check/
        # test_uninit_check_float64_poison). Same trap family as the
        # `_to_expr` extraction in `_lower_call`.
        _kw = getattr(node, 'kwargs', None) or []
        for _ki in range(len(_kw)):
            _kp = _kw[_ki]
            if _as_str(_kp[0]) == 'to' and isinstance(_kp[1], IdentExpr):
                gen._addressed_locals.add(_as_str(_as_ident_node(_kp[1]).name))
    # PART 6 (2026-10-23, family D piece 2): a ref-scalar CONSTRUCTOR argument
    # is a second class of address-taker — `_Product2(TestCopyIterator(
    # copy_a), ...)` passes `&copy_a` (the callee param lowered to a scalar
    # pointer by funcs_shared._param_ctype's ref-scalar branch), so `copy_a`
    # needs the same WHOLE-FUNCTION protection as the `to=` targets above:
    # its later reads (`assert_equal(copy_a, 0)`) must materialize through a
    # fresh temp or -fgimple rejects the function. The candidate resolution
    # here is the SAME one the emit-side arg builder uses (module_gen's
    # Pass-2b-bis table), so the pre-scan and the emit cannot disagree about
    # which argument is addressed; every lookup is self-host-safe (boxed
    # reads no-op to "not addressed", the pre-subpath behavior).
    from mojo.middle.calls_shared import _ref_scalar_param_ctype
    _sft = getattr(gen, 'struct_field_types', None) or {}
    _sms = getattr(gen, '_struct_method_signatures', None) or {}
    for node in _nodes:
        if not isinstance(node, CallExpr):
            continue
        _cn = _as_callexpr_node(node)
        if not isinstance(_cn.func, IdentExpr):
            continue
        _bname = _as_str(_as_ident_node(_cn.func).name)
        if _bname not in _sft:
            continue
        _cands = _sms.get(_sms_key(_bname, '__init__'))
        if not _cands:
            continue
        try:
            _chosen = gen._resolve_overload(_cands, _cn.args,
                                            getattr(_cn, 'kwargs', None) or [])
        except Exception:
            continue
        if _chosen is None:
            continue
        for _pi in range(len(_cn.args or [])):
            if _ref_scalar_param_ctype(_chosen, _pi) is None:
                continue
            if isinstance((_cn.args or [])[_pi], IdentExpr):
                gen._addressed_locals.add(_as_str(
                    _as_ident_node((_cn.args or [])[_pi]).name))
        for _ki in range(len(getattr(_cn, 'kwargs', None) or [])):
            _kp = (getattr(_cn, 'kwargs', None) or [])[_ki]
            _pname = _as_str(_kp[0])
            _pidx = None
            _pn2 = _chosen.get('param_names') or []
            for _ni in range(len(_pn2)):
                if _as_str(_pn2[_ni]) == _pname:
                    _pidx = _ni
                    break
            if _pidx is None:
                continue
            if _ref_scalar_param_ctype(_chosen, _pidx) is None:
                continue
            if isinstance(_kp[1], IdentExpr):
                gen._addressed_locals.add(_as_str(_as_ident_node(_kp[1]).name))

def _generator_value_ctype_for_next(gen, arg) -> str:
    """The value ctype `next(<arg>)` will produce, or '' when `arg` does
    not resolve to a registered generator api.

    The four registries, in the order that can actually answer, and what each
    one is keyed by -- they are not interchangeable, which is the reason this
    is one function rather than four inline lookups:

      * `_generator_var_api`  — the handle VALUE (`_tN`). Populated by
        `_emit_generator_start_call` at EMISSION time, so it is the only one
        that covers a generator assigned to a local first
        (`g = mk(); next(g)`). Worth consulting first: it is keyed by the
        very handle the lowering will drive, so it cannot disagree with it.
      * `_generator_api`      — the generator FUNCTION name, including the
        post-desugar wrapper spelling the A3 coroutine path renamed it to.
      * `_generator_method_api` — `(StructName, method)` for a generator
        METHOD (`next(b.render())`). Resolving the receiver needs the same
        `var_types`-names-a-registered-struct gate `_quick_type`'s own method
        row uses, so a user class can define a method named anything.
      * `_imported_generator_bindings` / `_fn_returns_generator` — a
        cross-module generator alias, and a generator whose identity is known
        only from the enclosing function's `for x in gen(...)`.

    '' means "not a generator this pass knows", and the caller keeps today's
    answer. That is the important direction: this function only ever adds
    certainty."""
    # Every registry read is a membership test + indexed read into a TYPED
    # dict view, and the answer a `str` ('' = none): a `.get()` miss is the
    # truthy None box in the self-hosted compiler, which `is not None` / `or`
    # read as a hit (the caller then dereferenced it; compiling any module
    # with `x = next(...)` died with `KeyError('<x>')`, mojoc88).
    _gav: dict = _as_dict(getattr(gen, '_generator_var_api', None) or {})
    _gapi: dict = _as_dict(getattr(gen, '_generator_api', None) or {})
    _gimp: dict = _as_dict(getattr(gen, '_imported_generator_bindings', None) or {})
    if isinstance(arg, gimple_ctypes.IdentExpr):
        _an: str = _as_str(arg.name)
        _cn: str = _an
        _cnames: dict = _as_dict(gen._c_names)
        if _an in _cnames:
            _cn = _as_str(_cnames[_an])
        if _cn in _gav:
            return _gvc_value_ctype(_gav[_cn])
        _vc: str = _gvc_tbl_value_ctype(_gapi, _an)
        if not _vc:
            _vc = _gvc_tbl_value_ctype(_gimp, _an)
        if _vc:
            return _vc
        _fnret: dict = _as_dict(getattr(gen, '_fn_returns_generator', None) or {})
        if _an in _fnret:
            _prov: str = _as_str(_fnret[_an])
            if _prov:
                _vc = _gvc_tbl_value_ctype(_gapi, _prov)
                if _vc:
                    return _vc
        return ''
    if isinstance(arg, gimple_ctypes.CallExpr):
        if isinstance(arg.func, gimple_ctypes.IdentExpr):
            _fn: str = _as_str(arg.func.name)
            _vc = _gvc_tbl_value_ctype(_gapi, _fn)
            if not _vc:
                _vc = _gvc_tbl_value_ctype(_gimp, _fn)
            if _vc:
                return _vc
            return ''
        if isinstance(arg.func, gimple_ctypes.MemberExpr) and isinstance(arg.func.obj, gimple_ctypes.IdentExpr):
            _vts: dict = _as_dict(gen.var_types)
            _onm: str = _as_str(arg.func.obj.name)
            _ot = _elem_name(_as_str(_vts[_onm]) if _onm in _vts else '')
            if not gimple_ctypes.TypeLattice.ends_in_star(_ot):
                return ''
            _sn = gimple_exprtypes._struct_name_of(_ot)
            if _sn not in gen.struct_field_types:
                return ''
            _mapi: dict = _as_dict(getattr(gen, '_generator_method_api', None) or {})
            _mkey = (_sn, _as_str(arg.func.member))
            if _mkey in _mapi:
                _vc = _gvc_value_ctype(_mapi[_mkey])
                if _vc:
                    return _vc
    return ''


def _gvc_value_ctype(entry) -> str:
    """`entry['value_ctype']` for a generator-api record, '' when the record
    is not a dict or carries none (see `_generator_value_ctype_for_next`)."""
    if not isinstance(entry, dict):
        return ''
    _e: dict = _as_dict(entry)
    if 'value_ctype' not in _e:
        return ''
    return _as_str(_e['value_ctype'])


def _gvc_tbl_value_ctype(tbl: dict, name: str) -> str:
    """`tbl[name]['value_ctype']`, '' on any miss."""
    if name not in tbl:
        return ''
    return _gvc_value_ctype(tbl[name])


def _list_iter_next_value_ctype(gen, arg) -> str:
    """The value ctype `next(<arg>)` produces when `<arg>` is a LIST-iterator
    cursor, or '' when the element type is not statically known.

    The list-cursor twin of `_generator_value_ctype_for_next`. `it =
    iter(<list>)` lowers to the container plus a companion cursor
    (`emit_stmts._try_bind_iter_cursor`), and `next(it)` reads one element
    and declares the result `itcursor.element_ctype(rec)` -- the
    `itcursor.slot_ctype` of the list's element type
    (`emit_calls._lower_next_iter_cursor`). The type estimator had no row
    for that shape, so it answered the scalar box `int64_t` and the
    element's kind was lost at the one consumer that reads the ESTIMATE
    rather than the lowered value: the enclosing function's inferred
    return type. Measured: `def g(): it = iter([False, True]); return
    next(it)` declared `int64_t g(void)` and the `_Bool` element was
    widened to 0/1 through the return slot, so the caller printed `0` for
    `False` (the direct `x = next(it)` assignment was already correct via
    `_bool_valued`, and a `-> Bool` annotation bypasses the estimate
    entirely).

    Two argument shapes resolve, both gated on the same facts the cursor
    binding itself gates on (`_try_bind_iter_cursor`): a bare name bound
    by `name = iter(<expr>)` anywhere in this function's OWN body, and
    the direct `next(iter(<expr>))` call form. `<expr>`'s element type
    comes from the list literal's own inference (`_infer_list_elem_type`
    -- the same function the lowered literal records) or, for a name bound
    to a list local, the element-type table the container pre-pass seeds.
    The answer is mapped through `itcursor.slot_ctype`, the lowering's own
    element-to-value mapping, so the two cannot disagree.

    '' means "not statically answerable" -- a parameter's list, a call
    result, a shadowed `iter`, a binding whose element type no table
    recorded, or two bindings that disagree -- and the caller keeps
    today's answer. Like the generator helper, this only ever adds
    certainty."""
    if gen._locally_binds_name('iter'):
        return ''
    if isinstance(arg, gimple_ctypes.IdentExpr):
        _nm = _as_str(arg.name)
        if not _nm:
            return ''
        # A module-global name is not a cursor local: the binding gate in
        # `_try_bind_iter_cursor` refuses it, and `next(<global>)` goes
        # through the word/struct-protocol paths instead (the
        # module-global-read shape is its own separate bug).
        _gvt: dict = _as_dict(getattr(gen, '_global_var_types', None) or {})
        if _nm in _gvt:
            return ''
        _answers: list = []
        for _n in gimple_exprtypes._walk_own_body(
                getattr(gen, '_cur_func_body', None) or []):
            _src = _iter_call_bound_source(_n, _nm)
            if _src is None:
                continue
            _e = _list_source_elem_ctype(gen, _src)
            if not _e:
                # A binding this pass cannot resolve the element type of:
                # no certainty about the cursor, so no answer (today's
                # behaviour), rather than a guess from a DIFFERENT binding.
                return ''
            _answers.append(_e)
        if not _answers:
            return ''
        # Every binding must agree: a rebind to a differently-typed list
        # (`it = iter([False, True])` then `it = iter(xs)`) leaves the
        # answer unknowable here, and the lowering's own rebind gate makes
        # "which binding the cursor follows" a different question again.
        _first = _answers[0]
        for _a in _answers:
            if _a != _first:
                return ''
        return itcursor.slot_ctype(_first)
    if (isinstance(arg, gimple_ctypes.CallExpr)
            and isinstance(arg.func, gimple_ctypes.IdentExpr)
            and _as_str(arg.func.name) == 'iter'
            and len(arg.args or []) == 1
            and not getattr(arg, 'kwargs', None)):
        _e = _list_source_elem_ctype(gen, arg.args[0])
        if not _e:
            return ''
        return itcursor.slot_ctype(_e)
    return ''


def _iter_call_bound_source(node, name: str):
    """The `<expr>` of a `name = iter(<expr>)` binding statement, or None
    when `node` is not one.

    Mirrors `_try_bind_iter_cursor`'s shape gate (a bare-IdentExpr target,
    a one-argument no-kwargs `iter` call) so the inference side and the
    lowering side cannot disagree about what counts as a cursor binding.
    A `var` declaration counts the same as an assignment: both bind the
    name to the cursor. Member targets (`self._iter = iter(...)`) are not
    this shape -- they bind a struct field, not a function local."""
    if isinstance(node, gimple_ctypes.AssignStmt):
        if not isinstance(node.target, gimple_ctypes.IdentExpr):
            return None
        if _as_str(node.target.name) != name:
            return None
        val = node.value
    elif isinstance(node, gimple_ctypes.VarDecl):
        if _as_str(getattr(node, 'name', '')) != name:
            return None
        val = getattr(node, 'value', None)
    else:
        return None
    if (isinstance(val, gimple_ctypes.CallExpr)
            and isinstance(val.func, gimple_ctypes.IdentExpr)
            and _as_str(val.func.name) == 'iter'
            and len(val.args or []) == 1
            and not getattr(val, 'kwargs', None)):
        return val.args[0]
    return None


def _list_source_elem_ctype(gen, expr) -> str:
    """The element C type of the list `iter(<expr>)` views, '' when unknown.

    A list/tuple literal answers from its own element inference -- the same
    `_infer_list_elem_type` the lowered literal records through `_elem_put`,
    so the two agree by construction. A bare name answers from the
    element-type table: the `_scan_container_elems` pre-pass seeds it
    (keyed by the Python name) before return-type inference runs, and the
    lowering's `_elem_put` seeds it during emission (keyed by the C name),
    so both keys are tried. Anything else -- a call result, a parameter, a
    comprehension -- is not statically answerable here."""
    if isinstance(expr, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr)):
        return _as_str(gen._infer_list_elem_type(expr.elements))
    if isinstance(expr, gimple_ctypes.IdentExpr):
        _nm = _as_str(expr.name)
        _et: dict = _as_dict(getattr(gen, '_elem_types', None) or {})
        if _nm in _et:
            return _elem_name(_et[_nm])
        _cnames: dict = _as_dict(getattr(gen, '_c_names', None) or {})
        if _nm in _cnames:
            _cn = _as_str(_cnames[_nm])
            if _cn in _et:
                return _elem_name(_et[_cn])
    return ''


def _closure_info_for_ident(gen, name: str) -> ClosureInfo:
    """Resolve a bare identifier reference to the ClosureInfo of the
    nested function it names, or None if `name` is not a closure in
    scope. Checks the current function's own registered closures (a
    closure referenced from its own enclosing body — e.g. `return add`
    inside `make_adder`) and, while compiling a lifted closure or
    lambda body, the ENCLOSING function's closures too (a sibling
    nested function referenced as a value — the same scoping
    `_lower_call`'s `_lower_outer_closure_call` already gets via
    `_lambda_outer_closures`)."""
    # Membership, then indexing, never `.get(...)` + `is not None`: a miss
    # returns the shared None box, a NON-ZERO word, which the self-hosted
    # `is not None` reads as a ClosureInfo. Its fields then read as NULL
    # (the `sig` declared-NULL miss in module_loader.py) and a closure value
    # is dereferenced from the box (`closure_value` SEGV).
    _all = _as_dict(getattr(gen, '_all_closures', None) or {})
    _fn = gen.current_func_name
    if _fn in _all:
        _cur = _as_dict(_all[_fn])
        if name in _cur:
            return _cur[name]
    _outer = _as_dict(getattr(gen, '_lambda_outer_closures', None) or {})
    if name in _outer:
        return _outer[name]
    return None


def _closure_value_ctype_for_ident(gen, name: str) -> str:
    """`value_ctype()` of the closure `name`, or '' when not in scope.

    The string answer exists so callers never test a ClosureInfo WORD
    with `is not None`: at a delegate call site the word is erased to
    int64_t, its miss is the NULL pointer return, and the box-kind None
    test reads NULL as a present ClosureInfo -- `_ci.value_ctype()` then
    dispatched on 0 (`AttributeError: value_ctype`, a20n493 locus 4).
    Here the guard is truthiness on the pointer-typed local this
    module's own definition returns: NULL miss is False, a real
    ClosureInfo is True. `value_ctype()` never answers '' itself."""
    _ci = _closure_info_for_ident(gen, name)
    if not _ci:
        return ''
    return _ci.value_ctype()

def _collect_return_types(gen, stmts: list, acc: list, arms: list = None):
    """Collect return-expression C types from all ReturnStmt nodes.

    `arms` (optional) receives the arm NODES in the same order as `acc`, so a
    caller can tell `return None` (the null pointer) and a scalar literal
    from a `String`/container whose C type is the same erased `int64_t`. A
    bare `return` contributes `None` there, keeping the two lists aligned."""
    for node in stmts:
        if isinstance(node, gimple_ctypes.ReturnStmt):
            # `ReturnStmt.value` is an untyped `object` field: a bare `return` (or
            # `return None`) reads back as the erased word 0 on the self-hosted
            # path, where `is None` is unreliable (see `_is_none_return_arm`).
            # Truthiness of an AST node is identity (no node defines __bool__ or
            # __len__), so `not` is the same answer on both paths.
            acc.append('void' if not node.value else gen._quick_type(node.value))
            if arms is not None:
                arms.append(node.value)
        elif isinstance(node, gimple_ctypes.IfStmt):
            # Inside `if isinstance(x, T):` a read of `x` IS a `T *`, and
            # that is the only way a field read whose name is ambiguous
            # across structs (`value` is a `double` in FloatLiteral and an
            # int64_t in half this compiler's own AST nodes) can be typed at
            # all: `_quick_type` resolves the receiver through `var_types`,
            # which saw only the erased parameter. Without the narrowing
            # `comptime.eval_const`'s `return node.value` read as int64_t, the
            # float arm was invisible to the return-type join, and the whole
            # fix below never fired for the one function that motivated it.
            # The overlay is exactly the one the lowering installs at the
            # same guard (`_narrowed_exprs`), so the arm types the scan sees
            # and the types the body emits cannot disagree.
            _nw: list = []
            try:
                gen._collect_isinstance_narrowings(node.condition, _nw)
            except Exception:
                _nw = []
            # name -> the entry it had (None when it had none), plus the set
            # of names that DID have one. Dicts of strings, not a list of
            # (name, value, had) tuples: on the self-hosted path a tuple
            # element read back is an int64_t word, so the value would stop
            # being a C type string (see `_apply_isinstance_narrowings`' own
            # note on indexing its 3-tuples).
            _saved: dict = {}
            _had: set = set()
            for _ni in range(len(_nw)):
                _key = _as_str(_nw[_ni][0])
                if not _key.startswith('i:'):
                    continue
                _nm = _key[2:]
                if _nm not in _saved:
                    if _nm in gen.var_types:
                        _saved[_nm] = _elem_name(gen.var_types[_nm])
                        _had.add(_nm)
                    else:
                        _saved[_nm] = None
                _var_put(gen, _nm, _as_str(_nw[_ni][1]))
            try:
                gen._collect_return_types(node.then_body, acc, arms)
            finally:
                for _nm in _saved:
                    if _nm in _had:
                        _var_put(gen, _nm, _saved[_nm])
                    else:
                        gen.var_types.pop(_nm, None)
            for _ec, eb in node.elifs:
                # An `elif` body is guarded by its own condition too, and by
                # the negations before it; only its own narrowing is applied
                # here (a negative narrowing is not modelled anywhere).
                _enw: list = []
                try:
                    gen._collect_isinstance_narrowings(_ec, _enw)
                except Exception:
                    _enw = []
                _esaved: dict = {}
                _ehad: set = set()
                for _ni in range(len(_enw)):
                    _key = _as_str(_enw[_ni][0])
                    if not _key.startswith('i:'):
                        continue
                    _nm = _key[2:]
                    if _nm not in _esaved:
                        if _nm in gen.var_types:
                            _esaved[_nm] = _elem_name(gen.var_types[_nm])
                            _ehad.add(_nm)
                        else:
                            _esaved[_nm] = None
                    _var_put(gen, _nm, _as_str(_enw[_ni][1]))
                try:
                    gen._collect_return_types(eb, acc, arms)
                finally:
                    for _nm in _esaved:
                        if _nm in _ehad:
                            _var_put(gen, _nm, _esaved[_nm])
                        else:
                            gen.var_types.pop(_nm, None)
            if node.else_body:
                gen._collect_return_types(node.else_body, acc, arms)
        elif isinstance(node, (gimple_ctypes.WhileStmt, gimple_ctypes.ForStmt)):
            gen._collect_return_types(node.body, acc, arms)
            if node.else_body:
                gen._collect_return_types(node.else_body, acc, arms)
        elif isinstance(node, gimple_ctypes.MatchStmt):
            # A function whose `return`s are all inside `match` arms had NO return statement as
            # far as this scan could see, so it was typed `void` (or `int64_t`) and handed back 0.
            for _mc in node.cases:
                gen._collect_return_types(_mc.body, acc, arms)
        elif isinstance(node, gimple_ctypes.TryStmt):
            gen._collect_return_types(node.body, acc, arms)
            for h in node.handlers:
                gen._collect_return_types(h.body, acc, arms)
            if node.else_body:
                gen._collect_return_types(node.else_body, acc, arms)
            if node.finally_body:
                gen._collect_return_types(node.finally_body, acc, arms)
        elif isinstance(node, gimple_ctypes.WithStmt):
            gen._collect_return_types(node.body, acc, arms)

def _is_none_return_arm(node) -> bool:
    """Is this return arm Python's None (the NULL pointer in this model)?

    `None` must never be read as scalar evidence: `return None` beside a
    pointer arm is the ordinary nullable-pointer shape, and widening it to a
    boxed word would change the signature of every function that has an early
    `return None`."""
    if not node:
        return True
    if isinstance(node, gimple_ctypes.NoneLiteral):
        return True
    return (isinstance(node, gimple_ctypes.IdentExpr)
            and gimple_ctypes.TypeLattice.is_none_type(_as_str(node.name)))


def _return_arms_need_boxed_word(acc: list, arms: list, joined: str = None, gen=None) -> bool:
    """Does an unannotated function whose arms joined to a POINTER really mix
    a pointer with a scalar, so its return type must be the boxed word?

    No C arm type holds both, and `TypeLattice.join` answers such a pair with
    the pointer (it is C's rule for pointer+integer arithmetic, which is what
    `join` is written for). For a RETURN that answer is wrong: every scalar
    arm was then cast to the pointer, so `return a == b` handed the caller
    address 1 and `return 7` handed it address 7. Measured in this
    compiler's own `myinterpreter.py`: `Interpreter._apply_binary_op` returns
    `MojoString *`, `int64_t`, `double` and `_Bool` from different arms and
    was emitted as `MojoString *` with `(MojoString *)_t167` on the `_Bool`
    arm (gimple-lint's `cast-narrow-int-to-ptr`).

    WHICH scalar arms count is the whole subtlety, and it is the same rule
    the return emitter already applies to annotated pointer returns
    (`exprtypes.scalar_shape_arm_kind`, whose two readers this is the second
    of): an `int64_t` arm is not necessarily an integer. A String/bytes/
    container value is an erased `int64_t` box and `None` is the NULL word,
    so widening every int64_t arm would turn every nullable-pointer and every
    `-> String`-style function into a boxed word. So only

      * `_Bool` and a float — C types no pointer value can have; and
      * an int/int64_t arm whose SOURCE SHAPE is unambiguously scalar
        (a literal, a comparison, `not`, a sign on a literal, `//`); and
      * an int/int64_t arm that is a SUBSCRIPT of a named container, when the
        join is the STRING pointer — `return d[k]` beside `return "missing"`.
        The slot is the dict/list's own word (`mojo_dict_slot_boxed`): an
        integer for an int slot and the string itself for a str slot. Cast
        to `char *`, the int 1 became address 1 and the caller dereferenced
        it (the `try: return d[k]` / `except: return "missing"` crash). The
        gates are load-bearing: a dict-of-sets subscript beside a `MojoSet *`
        arm really is that pointer, and `s.split('.')[-1]` (a subscript of a
        CALL) really is a string, so widening either loses a real type.

    are evidence. An IdentExpr or a call is not: `return result^` (String)
    and `return len(x)` are both named `int64_t` here, and only the first
    must stay legal. `None` is never evidence. `void` (a bare `return`) is
    ignored, as the join ignores it.

    `acc` and `arms` are index-aligned; `arms` may be shorter when a caller
    did not ask for nodes, in which case there is no node evidence. `joined`
    is the arm join the caller already computed (the joined pointer the
    subscript arm is compared against), or None to compute it here."""
    _joined = _as_str(joined) if joined is not None else _as_str(
        gimple_ctypes.TypeLattice.join_all(acc))
    # A str arm beside a LITERAL container arm (`return 'one'` / `return
    # ('a', 'b')`): two pointer representations no one pointer type can
    # describe, and the container cast to `char *` printed its header bytes.
    # Both arms' kinds are certain from their source shape, so this cannot be
    # a guess about an erased word.
    if (any(isinstance(_a, gimple_ctypes.StringLiteral) for _a in arms)
            and any(isinstance(_a, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr,
                                    gimple_ctypes.DictExpr, gimple_ctypes.SetExpr))
                    for _a in arms)):
        return True
    for _i in range(len(acc)):
        _t = _as_str(acc[_i])
        if gimple_ctypes.TypeLattice.is_void(_t) or gimple_ctypes.TypeLattice.is_pointer(_t):
            continue
        _node = arms[_i] if _i < len(arms) else None
        if _is_none_return_arm(_node):
            continue
        if (gimple_ctypes.TypeLattice.is_bool(_t) or gimple_ctypes.TypeLattice.is_double(_t) or gimple_ctypes.TypeLattice.is_c_float(_t)):
            return True
        if gimple_ctypes.TypeLattice.is_int_word(_t):
            if gimple_exprtypes.scalar_shape_arm_kind(_node) is not None:
                return True
            # A bare-name container subscript beside a STRING arm
            # (`return d[key]` with `return "missing"`) is the slot's own word
            # of unknown kind: an int slot's integer, a str slot's pointer.
            # Cast to the joined `char *` the int slot's `1` became address 1
            # and the caller dereferenced it. Named containers only (not a
            # call result or a member), and only when the join is the string
            # pointer: a subscript of a dict of sets beside a `MojoSet *` arm
            # really is that pointer (`_conforms_to_bases`), and widening it
            # would lose the container type for every caller, and a
            # `p.split('.')[-1]` (a subscript of a CALL) really is a string.
            if (gimple_ctypes.TypeLattice.is_cstr(_joined)
                    and isinstance(_node, gimple_ctypes.SubscriptExpr)
                    and isinstance(_node.obj, gimple_ctypes.IdentExpr)):
                return True
            # A dispatch through a FUNCTION-VALUED local/parameter (`fn(a, b)`
            # where fn came from a dict of defs) returns whatever that callee
            # returned -- int, None or str. Its `int64_t` is an erased word,
            # not scalar evidence; casting it to the joined `char *` handed
            # printf a box header or a small integer. The callee is not a
            # known function name, so the arm is a dispatch and must widen.
            if (gen is not None and gimple_ctypes.TypeLattice.is_cstr(_joined)
                    and isinstance(_node, gimple_ctypes.CallExpr)
                    and isinstance(_node.func, gimple_ctypes.IdentExpr)):
                _fnn = _as_str(_node.func.name)
                # Presence tests on the two DECLARED dict fields, not
                # `getattr(gen, .., None) or {}`: an untyped word on the self-hosted path.
                if _fnn not in _as_dict(gen.func_return_types) and _fnn in _as_dict(gen.var_types):
                    return True
    return False


def _mentions_name(node, name: str) -> bool:
    """Does any identifier in `node` (a statement or expression) spell `name`?"""
    for n in gimple_exprtypes._walk_ast(node):
        if isinstance(n, gimple_ctypes.IdentExpr) and _as_str(n.name) == name:
            return True
    return False


def _local_is_provably_int(body: list, name: str) -> bool:
    """Is the local `name` an integer wherever it is read in `body`?

    Yes when ALL of these hold, which together make its kind a fact about the
    source and not a guess about a C type:

      * a statement directly in `body` (not under an `if`/loop) assigns it an
        integer literal, and no statement before that one mentions the name
        (so it cannot be a parameter or an earlier binding's value);
      * every other binding of it, anywhere in `body` outside nested defs, is
        `name = <int literal>` or `name op= <int literal>` with `op` one of
        `+ - * // %`;
      * it is not a `for` target, a `with`/`except ... as` name, a tuple
        target, or a declaration.

    This is what lets `return i` count as scalar evidence (`find` below), where
    a bare name otherwise cannot: its C type `int64_t` is also what an erased
    String or struct pointer is spelled.

        def find(items, target):
            i = 0
            for x in items:
                if x == target:
                    return i
                i += 1
            return None
    """
    first = -1
    for k in range(len(body)):
        st = body[k]
        if isinstance(st, gimple_ctypes.AssignStmt) \
                and isinstance(st.target, IdentExpr) \
                and _as_str(st.target.name) == name \
                and gimple_ctypes.TypeLattice.is_c_int(gimple_exprtypes.scalar_shape_arm_kind(st.value)):
            first = k
            break
        if _mentions_name(st, name):
            return False
    if first < 0:
        return False
    bindings = _each_binding(body)
    for b in bindings:
        if isinstance(b, gimple_ctypes.AssignStmt):
            if isinstance(b.target, IdentExpr) and _as_str(b.target.name) == name:
                if not gimple_ctypes.TypeLattice.is_c_int(gimple_exprtypes.scalar_shape_arm_kind(b.value)):
                    return False
            elif _mentions_name(b.target, name):
                return False
        elif isinstance(b, gimple_ctypes.AugAssignStmt):
            if isinstance(b.target, IdentExpr) and _as_str(b.target.name) == name:
                if _as_str(b.op).rstrip('=') not in ('+', '-', '*', '//', '%'):
                    return False
                if not gimple_ctypes.TypeLattice.is_c_int(gimple_exprtypes.scalar_shape_arm_kind(b.value)):
                    return False
            elif _mentions_name(b.target, name):
                return False
        elif isinstance(b, gimple_ctypes.ForStmt):
            if _mentions_name(b.target, name):
                return False
        elif isinstance(b, gimple_ctypes.MultiAssignStmt):
            for t in (b.targets or []):
                if _mentions_name(t, name):
                    return False
        elif isinstance(b, gimple_ctypes.VarDecl):
            if _as_str(b.name) == name:
                return False
        elif isinstance(b, gimple_ctypes.WithStmt):
            if _mentions_name(b.items, name):
                return False
        elif isinstance(b, gimple_ctypes.TryStmt):
            for h in (b.handlers or []):
                if _as_str(getattr(h, 'name', '') or '') == name:
                    return False
    return True


def _return_arms_are_int_or_none(acc: list, arms: list, body: list = None) -> bool:
    """Does an unannotated function return `None` on one path and a PROVABLY
    scalar value (an int/bool literal, a comparison) on another?

    Its return type is then the tagged word: `None` is the shared None box,
    not the NULL word, because the NULL word is also the integer 0 and the
    caller could not tell `find(xs, 0)` returning 0 from "not found". The
    evidence rule is `_return_arms_need_boxed_word`'s, and for the same
    reason: an `int64_t` arm that is a name or a call may be an erased
    String or struct pointer, whose None really is the NULL word, so only a
    scalar SHAPE (`scalar_shape_arm_kind`) counts. A function with no `None`
    arm is not touched."""
    _has_none = False
    _has_scalar = False
    for _i in range(len(acc)):
        _t = _as_str(acc[_i])
        _node = arms[_i] if _i < len(arms) else None
        if not gimple_ctypes.TypeLattice.is_void(_t) and _is_none_return_arm(_node):
            _has_none = True
        elif (gimple_ctypes.TypeLattice.is_number_scalar(_t) or gimple_ctypes.TypeLattice.is_c_float(_t)) \
                and gimple_exprtypes.scalar_shape_arm_kind(_node) is not None:
            _has_scalar = True
        elif gimple_ctypes.TypeLattice.is_int_word(_t) and body is not None \
                and isinstance(_node, IdentExpr) \
                and _local_is_provably_int(body, _as_str(_node.name)):
            _has_scalar = True
    return _has_none and _has_scalar


def _boxed_local_binding_kinds(gen, body: list) -> dict:
    """Local name -> the set of provable value-kinds bound to it in `body`.

    A local bound to two incompatible kinds is a BOX word at emission time
    (the store paths tag each value), so a `return <that local>` arm carries
    the box word whatever `_quick_type` guessed from one of its bindings.
    """
    out: dict = {}
    for n in _each_binding(body or []):
        nm = ''
        val = None
        if isinstance(n, gimple_ctypes.AssignStmt) \
                and isinstance(n.target, gimple_ctypes.IdentExpr):
            nm = _as_str(n.target.name)
            val = n.value
        elif isinstance(n, gimple_ctypes.VarDecl):
            nm = _as_str(getattr(n, 'name', ''))
            val = getattr(n, 'value', None)
        elif isinstance(n, gimple_ctypes.MatchStmt):
            # A bare capture binds like `name = subject`: record the
            # subject's kind for the capture name, so a capture rebound to
            # another kind inside the arm reads as the mixed binding it
            # is. A bool-typed subject (a bool local) is 'bool' here even
            # though `_param_value_binding_kind` only trusts literals.
            for _mc in (getattr(n, 'cases', None) or []):
                for _pat in (getattr(_mc, 'patterns', None) or []):
                    if (isinstance(_pat, gimple_ctypes.IdentExpr)
                            and _as_str(_pat.name) != '_'):
                        _cnm = _as_str(_pat.name)
                        _ck = _param_value_binding_kind(gen, n.subject)
                        if _ck is None:
                            try:
                                _cqt = _as_str(gen._quick_type(n.subject))
                            except Exception:
                                _cqt = ''
                            if gimple_ctypes.TypeLattice.is_bool(_cqt):
                                _ck = 'bool'
                            elif gimple_ctypes.TypeLattice.is_float(_cqt):
                                _ck = 'float'
                            elif gimple_ctypes.TypeLattice.is_cstr(_cqt):
                                _ck = 'str'
                        if _ck is not None:
                            out.setdefault(_cnm, set()).add(_ck)
            continue
        if not nm:
            continue
        k = _param_value_binding_kind(gen, val)
        if k is not None:
            out.setdefault(nm, set()).add(k)
    return out


def _acc_mixes_cstr(acc: list) -> bool:
    """Do the return-arm types `acc` include a C string AND more than one distinct
    type? A plain loop: a generator expression inside `any(...)`/`set(...)` is not
    something the compiled compiler lowers."""
    seen: set = set()
    has_cstr = False
    for a in acc:
        t: str = _as_str(a)
        seen.add(t)
        if gimple_ctypes.TypeLattice.is_cstr(t):
            has_cstr = True
    return has_cstr and len(seen) > 1


def _return_arm_is_boxed_local(gen, arms: list, body: list, acc: list = None) -> bool:
    """True when a returned name is bound to two incompatible kinds here."""
    kinds = _as_dict(_boxed_local_binding_kinds(gen, body))
    untyped: set = gen._cur_untyped_params   # a declared GimpleGen field (gimple_codegen)
    for arm in (arms or []):
        if isinstance(arm, gimple_ctypes.IdentExpr):
            # Membership then index, and an element-wise test in place of `ks <= {...}`: an
            # untyped `.get` miss is the None box, so the self-hosted `<=` raised
            # "'<=' not supported between 'int' and 'set'" for every function with a
            # `return <name>` (stage2's `.ci` came out empty).
            _an = _as_str(arm.name)
            if _an in kinds:
                ks = _as_set(kinds[_an])
                if len(ks) > 1 and not _kinds_within(ks, ('int', 'bool', 'float')):
                    return True
            # A pass-through of UNANNOTATED parameters: each argument is boxed
            # by its call sites, so a bare-name arm carries the tagged word
            # even though _quick_type guessed a pointer from another arm.
            if _as_str(arm.name) in untyped and acc is not None \
                    and _acc_mixes_cstr(acc):
                return True
        if isinstance(arm, gimple_ctypes.TernaryExpr):
            branches = [getattr(arm, 'then_val', None), getattr(arm, 'else_val', None)]
            bs = set()
            for br in branches:
                k = _param_value_binding_kind(gen, br)
                if k is None and gimple_exprtypes.scalar_shape_arm_kind(br) is not None:
                    k = 'int'
                if k is None and br is not None \
                        and not isinstance(br, (gimple_ctypes.NoneLiteral,
                                                gimple_ctypes.StringLiteral,
                                                gimple_ctypes.ListExpr,
                                                gimple_ctypes.TupleExpr,
                                                gimple_ctypes.DictExpr,
                                                gimple_ctypes.SetExpr)):
                    k = 'unknown_scalar'
                if k is not None:
                    bs.add(k)
            if len(bs) > 1 and not _kinds_within(bs, ('int', 'bool', 'float', 'unknown_scalar')):
                return True
    return False


def _kinds_within(kinds: set, allowed: tuple) -> bool:
    """Is every kind in `kinds` one of `allowed`? (`kinds <= set(allowed)`, spelled as a loop.)"""
    for k in kinds:
        if _as_str(k) not in allowed:
            return False
    return True


def _infer_return_type_core(gen, body: list) -> str:
    """Infer return type by scanning body for ReturnStmt nodes."""
    acc: list[str] = []
    arms: list = []
    gen._collect_return_types(body, acc, arms)
    if acc:
        # Arms that mix UNRELATED struct pointers and containers (a node, a list
        # of nodes, `None`): no single C type holds them, and `join_all` answered
        # whichever arm came last (`Leaf *`), so the local bound to the call was
        # typed `Leaf *` and `isinstance(r, list)` on it was a constant false.
        # The word it is (`funcs_shared.returns_struct_union`, types only here:
        # no callees are known yet). The call sites mark the result raw-pointer.
        import mojo.middle.funcs_shared as _rsu_fs
        if len(acc) > 1 and _rsu_fs.returns_struct_union(gen, acc, arms, '', set()):
            return 'int64_t'
        _rt = gimple_ctypes.TypeLattice.join_all(acc)
        # A returned LOCAL bound to two incompatible kinds IS the tagged word
        # at emission time (each store boxes by kind), whatever its declared
        # C type says. Returning it as a pointer cast the box header to char*
        # and printf read its magic byte as text (`print(describe(True))`
        # printed a control byte or segfaulted). Widen the ABI to the word;
        # do NOT add the body to `_mixed_return_bodies` -- these arms are
        # already boxed by their stores, and re-boxing them here would box a
        # box.
        if (_return_arm_is_boxed_local(gen, arms, body, acc)
                and not gimple_ctypes.TypeLattice.is_word(_rt)):
            return 'int64_t'
        # A pointer beside a scalar has no arm type that can hold both; see
        # `_return_arms_need_boxed_word`. The function returns the TAGGED WORD
        # instead, and body identity is recorded so the return emitter boxes
        # exactly the functions this decision widened, rather than re-deriving
        # the mix from a differently-seeded type table.
        if (gimple_ctypes.TypeLattice.is_pointer(_rt)
                and _return_arms_need_boxed_word(acc, arms, _rt, gen)) \
                or (gimple_ctypes.TypeLattice.is_int_word(_rt)
                    and _return_arms_are_int_or_none(acc, arms, body)):
            # `_nid(body)`, not `id(body)`: the body is a LIST, so its bare address
            # is also the registry key of the live list and a set holding it is
            # classified by the list, not the integer (see `exprtypes._nid`).
            gen._mixed_return_bodies.add(gimple_exprtypes._nid(body))
            return 'int64_t'
        # `int` is this compiler's INTERNAL marker for "a _Bool met an int"
        # (see `_dict_val_of`), but it is also the C storage type of a
        # module-level int-literal global. A method that `return G`s such a
        # global inferred `int` here and was emitted as `int C_get(C *)`;
        # a caller inside a `__GIMPLE` function (every lifted nested `def`)
        # then failed the verifier with "invalid conversion in gimple call"
        # because its own call temp is the word type. Python integers are
        # 64-bit, so widen the marker to the word type for a RETURN type --
        # a genuine `_Bool`/`int` join still widens the same way a C
        # arithmetic conversion would.
        if gimple_ctypes.TypeLattice.is_c_int(_rt):
            _rt = 'int64_t'
        return _rt
    # A function that can only RAISE (an abstract method: `raise
    # NotImplementedError`) never produces a value, but a subclass overrides it
    # and every call through the base reads one: a word, not `void`.
    if (body and isinstance(body[-1], gimple_ctypes.RaiseStmt)
            and not _as_str(gen.current_func_name or '').startswith('__mgco')):
        return 'int64_t'
    return 'void'

# A local bound to a CONTAINER LITERAL, and the ctype that literal is.
# Deliberately only these four node types: a container is a real pointer,
# so guessing wrong is not a small imprecision but a pointer coerced
# through a scalar slot (same bit pattern on this target, no crash, and a
# caller that treats the value as a scalar gets an address). Scalars are
# NOT included -- they are what the int64_t default is for, and adding
# them would change many existing signatures for no bug fix.
_CONTAINER_LITERAL_CTYPES: dict = {
    'DictExpr': 'MojoDict *',
    'ListExpr': 'MojoList *',
    'SetExpr': 'MojoSet *',
    'TupleExpr': 'MojoList *',   # a tuple lowers to a real MojoList
}



def _container_literal_ctype(value) -> str:
    """The container C type a LITERAL-constructing expression produces, or
    None if it is not one.

    `_CONTAINER_LITERAL_CTYPES` cannot hold the comprehension case on its
    own: a `Comprehension` node carries its kind as an ATTRIBUTE, not as a
    node type, so all three of `{...}`, `[...]` and `{k: v ...}` share the
    one class name and the three answers (`MojoDict *` / `MojoList *` /
    `MojoSet *`) cannot be keyed by `type(...).__name__`. Dispatching on
    `kind` here is the same decision `_quick_type` /
    `_lower_comprehension` already make, which is the point: this table
    exists to OVERLAY what `_quick_type` would say about a local once the
    table can see the local's bindings, so the two must not disagree about
    which node shapes are containers.

    Without it, `s = {x for x in y}` bound a local that no pass here could
    type, so a function returning it inferred its return type from its
    OTHER return statements alone: `def f(names, kind): if kind == 1: return
    names; ...; return ignored` inferred `MojoList *` (from `names`) and
    the body then had to store a real `MojoSet *` into that `MojoList *`
    return slot — refused honestly by `_sce_simple_emit`'s container-kind
    guard (`Apple/__main__.py`'s `lib_platform_files`, `Tools/build/
    umarshal.py`'s `r_object`)."""
    t = _CONTAINER_LITERAL_CTYPES.get(type(value).__name__)
    if t:
        return t
    if isinstance(value, gimple_ctypes.Comprehension):
        if value.kind == 'dict':
            return 'MojoDict *'
        if value.kind == 'set':
            return 'MojoSet *'
        # 'list', and 'generator' — a generator expression lowers to a
        # materialized list (`_lower_comprehension`'s own table).
        return 'MojoList *'
    return None


def _builtin_container_ctor_ctype(value) -> str | None:
    """The container C type a BUILTIN constructor call produces -- `set(x)`,
    `list(x)`, `dict(x)`, `sorted(x)` ... -- read from the same table the
    codegen lowers those calls by (`types._BUILTIN_RET_CTYPES`), or None.

    `_container_literal_ctype` answers for the displays (`{...}`, `[...]`,
    comprehensions) only, so a local bound by `s = set(xs)` was invisible to
    `_prebound_local_ctypes` and a parameter it stores into kept whatever
    usage guess the function's other statements produced. Only container
    results are answered: `len(x)` and `int(x)` are scalars, which this
    overlay does not record (the int64_t default is for them)."""
    if not (isinstance(value, CallExpr) and isinstance(value.func, IdentExpr)):
        return None
    t = gimple_ctypes._BUILTIN_RET_CTYPES.get(_as_str(value.func.name))
    return t if t in gimple_ctypes._CONTAINER_KIND_TYPES else None


def _bare_returned_params(body: list, names: set, out: set) -> None:
    """Add to `out` every name in `names` that some `return <name>` hands back
    VERBATIM — a bare name, not `name[k]` and not `f(name)`.

    `out` is an explicit parameter mutated in place rather than a nested
    recursive closure accumulating into a captured set, for the reason
    `boundnames._lbn_walk` states: a self-hosted lifted closure carrying a
    captured set across its own recursive calls is not reliably allocated, and
    this file is in the self-host closure.

    Recurses through control flow and never into a nested `FunctionDef` (whose
    returns belong to its own scope — the same boundary `_each_binding` and
    `mutated_free_names` use), and is deliberately NOT a generator: this file
    is in the self-host closure, where a `yield` becomes a real stack-switching
    coroutine (see `_each_binding`'s note for the measurement).

    One walker rather than one per consumer, because a `return` walk that
    recursed through `elif` and one that did not is exactly how the three
    local-type overlays drifted before `_each_binding` unified them."""
    for node in body or []:
        if isinstance(node, gimple_ctypes.ReturnStmt):
            v = node.value
            if isinstance(v, gimple_ctypes.IdentExpr) \
                    and _as_str(v.name) in names:
                out.add(_as_str(v.name))
        elif isinstance(node, gimple_ctypes.FunctionDef):
            continue
        elif isinstance(node, gimple_ctypes.IfStmt):
            _bare_returned_params(node.then_body, names, out)
            for _cond, arm in (node.elifs or []):
                _bare_returned_params(arm, names, out)
            _bare_returned_params(node.else_body, names, out)
        elif isinstance(node, (gimple_ctypes.WhileStmt,
                               gimple_ctypes.ForStmt)):
            _bare_returned_params(node.body, names, out)
            if getattr(node, 'else_body', None):
                _bare_returned_params(node.else_body, names, out)
        elif isinstance(node, gimple_ctypes.TryStmt):
            _bare_returned_params(node.body, names, out)
            for h in (node.handlers or []):
                _bare_returned_params(h.body, names, out)
            _bare_returned_params(node.else_body, names, out)
            _bare_returned_params(node.finally_body, names, out)
        elif isinstance(node, gimple_ctypes.WithStmt):
            _bare_returned_params(node.body, names, out)


def _returned_param_containers(func) -> dict[str, str]:
    """`{param name: ctype}` for every parameter of `func` that a DECLARED
    container return annotation pins, because the body hands it straight back.

    A `-> dict` is not decoration: every `return` in the function is coerced to
    it, and `emit_resolve._sce_simple_emit` REFUSES a container-kind mismatch
    outright. So when a `return <param>` meets that annotation, the parameter's
    type is already decided — the build either agrees or is already a hard
    `cannot coerce`. Reading the same fact here, where the type is first
    invented, is what makes the two halves agree instead of one of them
    guessing.

    Three conditions, each load-bearing:

      * the return annotation names a CONTAINER — read with the same
        `gimple_ctypes._mojo_type` every other annotation reader in this file
        uses, and admitted only if it lands in `_CONTAINER_KIND_TYPES`, the
        same set `emit_resolve._sce_simple_emit` chokes on. A scalar or `void`
        return says nothing a container parameter's type can be read from;
      * the parameter is UNANNOTATED — an annotation on the parameter itself is
        the more direct statement of the same fact and already wins upstream;
      * the body hands it back verbatim AND never rebinds it, so the object
        leaving is the object that arrived. A rebound name is excluded because
        the annotation then describes a value the parameter no longer holds
        (`def f(x) -> dict: x = [1]; return x` returns a list, and the honest
        answer there is the refusal the return site already raises).

    Sibling of `funcs_shared._param_ctype`'s three default-value rules — a `str`
    default makes its parameter `char *`, a container-literal default makes it
    that container — and the same argument: a declared value the call site
    pads in is type evidence as strong as an annotation. This is the RETURN
    half of that, and it lives here rather than beside them because this is
    where the guess it replaces is made.

    The motivating case is `elaborate.py::_fill_erased_params(template_src,
    params, binding) -> dict`, whose `binding[p] = ERASED_TYPE_ARG` has a key
    (`p`, a comprehension loop variable) no local analysis can prove is a
    string — so the subscript signal reached its `MojoList *` last resort, and
    the `return binding` refused the whole self-host closure. See
    `_infer_param_types`'s arm for what that took down."""
    rt = getattr(func, 'return_type', None)
    if not rt:
        return {}
    ctype = gimple_ctypes._mojo_type(rt)
    if ctype not in gimple_ctypes._CONTAINER_KIND_TYPES:
        return {}
    names = set()
    for pname, ptype in (getattr(func, 'params', None) or []):
        if _ann_absent(ptype) and not pname.startswith('*') \
                and _as_str(pname) not in ('self', 'cls'):
            names.add(_as_str(pname))
    if not names:
        return {}
    returned: set = set()
    _bare_returned_params(getattr(func, 'body', None), names, returned)
    if not returned:
        return {}
    # `bound_names_in_order` with NO params is exactly "the names this body
    # binds", from the ONE name-binding walk `mojo/middle/boundnames` exists
    # to hold — not a second private walker here.
    rebound = bound_name_set(getattr(func, 'body', None) or [])
    out: dict = {}
    for n in returned:
        if n not in rebound:
            out[n] = ctype
    return out


def _rebound_param_containers(gen, func) -> dict[str, str]:
    """`{param name: ctype}` for every UNANNOTATED parameter of `func` that the
    body REBINDS to a container of one definite kind, read from the first
    binding `_prebound_local_ctypes` already decides for every local.

    The motivating shape is `def walk(stmts, live): live = set(live); ...`.
    `set(live)` is iteration evidence for `live` (`set` is in
    `_ITERABLE_CONSUMING_BUILTINS`), so `_infer_param_types` reaches its
    last-resort container guess, `MojoList *`, for a parameter whose body
    stores a `MojoSet *` into it. The parameter is then declared a list and
    the store is refused: "cannot coerce MojoSet * to MojoList * (incompatible
    container kinds) ... dest='live'". At module scope the call site's
    `walk({3})` grounds the guess afterwards, which is why the same program
    compiled there; a nested `def` gets no call-site evidence, so it kept the
    wrong guess. Pinned by `test_gimple.py`'s
    `test_nested_def_rebound_param_takes_the_container_it_stores`.

    The same argument as `_returned_param_containers`: the rebinding is a store
    the codegen already coerces into the parameter's type and refuses on a
    container-kind mismatch, so reading it here cannot turn a program that
    compiles today into one that does not. A name whose bindings disagree on
    the kind is the box (`int64_t` in `_prebound_local_ctypes`) and is not
    recorded here, because no single container type describes it."""
    names = set()
    for pname, ptype in (getattr(func, 'params', None) or []):
        if _ann_absent(ptype) and not pname.startswith('*') \
                and _as_str(pname) not in ('self', 'cls'):
            names.add(_as_str(pname))
    if not names:
        return {}
    bound = _prebound_local_ctypes(gen, getattr(func, 'body', None) or [])
    return {n: bound[n] for n in names
            if bound.get(n) in gimple_ctypes._CONTAINER_KIND_TYPES}


def _each_binding(body: list, include_defs: bool = False) -> list:
    """Every statement in `body` that can BIND a local, as a LIST, recursing
    through control flow and never into a nested `FunctionDef` (which has its
    own locals and its own return inference -- the same boundary
    `mutated_free_names` uses).

    `include_defs` yields the nested `FunctionDef` statements themselves, still
    without descending into them, for the one consumer that wants the DEF as a
    binding rather than its body: `_lambda_call_ret_locals`, which has to know
    what calling a nested def produces. It is a parameter rather than a second
    walker because the traversal below is the thing that had already drifted
    once -- the container overlay walked `elif` bodies and the dict overlay did
    not -- and a second copy of it is how that happened.

    ONE walker for the three local-type overlays below. Each of them used to
    carry its own copy, and they had already drifted: the container copy
    walked `elif` bodies and the dict copy did not. The unified walk takes
    the superset (every branch that can bind is walked), which for the dict
    overlay is strictly more evidence of the same kind -- it exists to give
    `_quick_type` a better type for a local, and a binding inside an `elif`
    is exactly as real as one inside the `else`.

    Deliberately NOT a generator (it used to be, and so did the nested
    `walk`): a `yield`/`yield from` function compiles to a REAL
    stack-switching coroutine in this codegen, and this file is in the
    self-host closure, so a coroutine here is one the compiled compiler
    cannot lower in place -- its symbols would be referenced but never
    defined, and the binary this very module is compiled into segfaults on
    the first real walk. `test_selfhost.py`'s `closure_coroutines_are_lowerable`
    names the pair exactly ("the stack-switch lowering left _each_binding,
    walk"), and `mojo/middle/coro.py`'s `_walk` is the same conversion for
    the same reason, with the fuller reasoning (a `mojo_raise()` from a
    try/except elsewhere in this pipeline can longjmp across a suspended
    coroutine's separate fiber stack). Same pre-order sequence either way.
    """
    out: list = []
    def walk(stmts):
        for s in (stmts or []):
            if isinstance(s, gimple_ctypes.FunctionDef):
                if include_defs:
                    out.append(s)
                continue
            out.append(s)
            if isinstance(s, gimple_ctypes.IfStmt):
                walk(s.then_body)
                walk(getattr(s, 'else_body', None))
                for _cond, eb in (getattr(s, 'elifs', None) or []):
                    walk(eb)
            elif isinstance(s, (gimple_ctypes.WhileStmt,
                                gimple_ctypes.ForStmt)):
                walk(getattr(s, 'body', None))
                walk(getattr(s, 'else_body', None))
            elif isinstance(s, gimple_ctypes.WithStmt):
                walk(s.body)
            elif isinstance(s, gimple_ctypes.TryStmt):
                walk(s.body)
                for h in (getattr(s, 'handlers', None) or []):
                    walk(getattr(h, 'body', None))
                walk(getattr(s, 'else_body', None))
                walk(getattr(s, 'finally_body', None))
            elif isinstance(s, gimple_ctypes.MatchStmt):
                # Case bodies bind this function's locals like any branch:
                # without this the binding-kind overlays below could not
                # see a capture rebound inside an arm.
                for _mc in (getattr(s, 'cases', None) or []):
                    walk(getattr(_mc, 'body', None))
    walk(body)
    return out


def annotated_local_names(body: list) -> set:
    """The names declared with a TYPE ANNOTATION in `body`, as a fresh set.

    An annotation is a DELIBERATE single C type, so it outranks every
    body-derived mixed-kind verdict: the declaration pass reads it as the
    local's type (`_infer_local_var_types_core`'s VarDecl arm) and the mixed
    scans must not turn such a name into the box. ONE walker for that
    question, because the declaration and the scans deciding it separately is
    how a name could be declared for its annotation and boxed by the body, or
    the reverse — `_scalar_mixed_prescan` and the None-box declaration rule in
    `resolve_shared` both ask here.

    # The `VarDecl` half (`var x: T = ...`) is the one the scans have always
    # read. A body-level annotated assignment arrives as an ANNOTATED
    # `AssignStmt` (`x: T = v` is desugared, not a VarDecl), and it is
    # deliberately NOT included: the scans' `annotated` set has never carried
    # it, and widening it here would change which names `mixed_scalar_locals` /
    # `mixed_value_locals` box — a separate decision from this walker's
    # spelling."""
    out: set = set()
    for s in _each_binding(body):
        if isinstance(s, gimple_ctypes.VarDecl):
            if (getattr(s, 'type_ann', None) is not None
                    and isinstance(getattr(s, 'name', None), str)):
                out.add(_as_str(s.name))
    return out


def _prebound_local_ctypes(gen, body: list) -> dict:
    """`{local name: ctype}` for every local in `body` whose FIRST binding
    is already POINTER-SHAPED evidence about the value, recursing through
    control flow but never into a nested `FunctionDef` (which has its own
    locals and its own return inference -- the same boundary
    `mutated_free_names` uses).

    First-binding-wins, matching this codegen's `_declare_var`
    first-decl-wins rule. A later rebinding to a DIFFERENT kind therefore
    keeps the first container type, which is the same answer the
    declaration itself will give at codegen time, so the estimate and the
    body agree.

    ONE exception, and it is the difference between a CONTAINER and a
    STRUCT: a local rebound to a different CONTAINER kind keeps its first
    one because `d = {}` then `d = []` is a retyping of the same slot, but
    a local rebound to a different STRUCT kind is not a retyping at all --
    it is a value of no single C type, and the honest answer is the box.
    So a name is recorded only while every pointer-shaped binding of it
    agrees (see `_conflicting` below), and a name whose bindings do NOT
    agree is recorded as the box rather than dropped -- the box is the
    answer, and recording it is the only way it reaches the consumer (the
    `note` body's own comment says why dropping it was not the same thing).

    That exception is not a refinement, it is the whole ballgame for
    `fire_compiler.Parser._parse_expr`. Its `left` is first bound by the
    `not` branch's `left = UnaryOp(op="not", operand=operand)`, so
    first-binding-wins typed it `UnaryOp *`, and `return left` therefore
    inferred the whole PARSER's `UnaryOp * (Parser *, int64_t)` -- which
    disagrees with the `int64_t` that three separate hand-written tables
    (`gimple_codegen._SELFHOST_FUNC_RETURN_TYPES`, module_gen.py's `_sh_ret`
    and its `_is_selfhost_file` forward-decl block) declare for
    cross-module callers. Every one of the ~50 call sites then assigned a
    `UnaryOp *` to an `int64_t` local:

        assignment to 'int64_t' from 'UnaryOp *' makes integer from
        pointer without a cast [-Wint-conversion]

    while `left` goes on to hold CompareChain/BinaryOp/WalrusExpr/
    TernaryExpr too as the operator loop refines it, so the answer was
    never `UnaryOp *` in the first place. `_scan_body_for_local_field_access`
    (module_gen.py) already refuses a name rebound to different node types
    for the mirror-image reason -- "a name rebound to different node types in
    one function ... must not mint fields on ANY of them" -- and this is the
    same rule applied to the type instead of to the fields."""
    out: dict = {}
    # Names whose pointer-shaped bindings DISAGREE. Checked before `out`,
    # so a name that conflicts once can never be recorded again by a later
    # round (the alias arm below re-reads `out` on every pass).
    conflicting: set = set()

    def note(n):
        if isinstance(n, gimple_ctypes.AssignStmt):
            if not isinstance(n.target, gimple_ctypes.IdentExpr):
                return
            name = _as_str(n.target.name)
            _val = n.value
        elif isinstance(n, gimple_ctypes.VarDecl):
            # `var v = ...` is a VarDecl, not an AssignStmt -- same binding
            # shape (one name, one value), same hazard: a float SIMD
            # constructor's local erased to int64_t across the return.
            name = _as_str(getattr(n, 'name', '') or '')
            if not name:
                return
            _val = n.value
        else:
            return
        if name in conflicting:
            return
        cand = None
        if isinstance(_val, gimple_ctypes.StringLiteral):
            # A string/bytes literal is the SAME hazard a container literal
            # is, not the "genuine scalar" this function's own docstring
            # excludes: it is a real POINTER, so a caller-side int64_t
            # default reads a `char *`/`MojoBytes *` bit pattern as a
            # number instead of failing loudly. `def f(): s = 'abc'; return
            # s` printed the pointer's decimal address instead of "abc"
            # until this case was added; the container literals below
            # already had an identical fix.
            cand = 'MojoBytes *' if getattr(_val, 'is_bytes', False) else 'char *'
        elif isinstance(_val, gimple_ctypes.FloatLiteral):
            # A `double` local, which is the ONE scalar this map used to
            # have no answer for at all — the docstring above calls scalars
            # "not included, they are what the int64_t default is for" — and
            # the int64_t default is a TRUNCATION for this one, not a box.
            # Nothing downstream can recover it: `(int64_t)5.0` is `5`, and
            # no table can tell that from a genuine 5, so a `double` that
            # crosses an inference boundary loses its type with no recovery
            # path, unlike every pointer-shaped value here (which `_to_int64`
            # can re-derive through `_actual_types`).
            #
            # Measured shape (`def g(): q = 2.5; fn = lambda: q * 2; return
            # fn()` prints `5` where CPython prints `5.0`): `q` read as
            # int64_t, `q * 2` joined to int64_t, nothing recorded.
            #
            # Only `FloatLiteral` — the one RHS that is unambiguous evidence
            # of `double` with no inference in between. A `double` from a
            # call, an annotated `VarDecl`, or an arithmetic expression is
            # NOT added, for the reason the docstring gives for every other
            # exclusion: each would be a second, independently-drifting
            # inference, and the conflict rule below is already the
            # conservative answer for a name rebound to two kinds.
            cand = 'double'
        else:
            t = (_container_literal_ctype(_val)
                 or _builtin_container_ctor_ctype(_val))
            if t:
                cand = t
            else:
                # A local bound from a call whose RESULT is a struct THIS
                # compile knows: `p = P("a")` (a constructor) and `p = mk()`
                # (a factory) are both a real `P *` pointer, as much evidence
                # as the literals above. Restricted to a struct this compile
                # registered, so an opaque imported class -- whose
                # constructor/factory this codegen does not inline -- keeps
                # the int64_t default exactly as before, and no scalar,
                # container or `char *` answer is touched.
                #
                # This is what makes a METHOD CALL on a local resolvable:
                # the return-type inference types `p.__repr__()` by looking
                # the receiver's C type up in `gen.var_types` and finding the
                # callee's registered return type under its mangled name
                # (`_quick_type`'s `CallExpr`/`MemberExpr` struct-receiver
                # arm) -- and at return-inference time `var_types` does not
                # yet hold this function's locals, so the receiver read as
                # an unknown, the enclosing function was declared `int64_t`,
                # and the caller's `print` formatted the returned `char *`
                # as a decimal address. See
                # bugs/CODEGEN_return_type_not_inferred_from_a_method_call_
                # result.md. `_quick_type` is the SAME estimator that call
                # site uses, so the two agree by construction rather than by
                # a second hand-written rule.
                _v = _val
                if isinstance(_v, gimple_ctypes.CallExpr):
                    _vt = gen._quick_type(_v)
                    if gimple_ctypes.TypeLattice.ends_in_star(_vt) and gimple_ctypes._base_ctype(_vt) in gen.struct_field_types:
                        cand = _vt
                    # Also accept other runtime pointer types returned by calls,
                    # e.g. MojoBoundMethod *, MojoGenerator *, MojoAsync *,
                    # MojoList *, MojoDict *, MojoSet *, char *, MojoBytes *.
                    # The struct-pointer check above only covers user structs.
                    elif gimple_ctypes.TypeLattice.ends_in_star(_vt):
                        cand = _vt
                    # `next(<generator>)` is a POINTER result that is not a
                    # struct -- `char *` for a string-yielding generator, and
                    # the struct-pointer test above can never see it. So
                    # `def h(): r = next(mk()); return r` inferred
                    # `int64_t` and printed the yielded string's address,
                    # while `def h(): return next(mk())` was already correct:
                    # the same fact, asked one step later.
                    #
                    # Asked through `gen._generator_value_ctype_for_next`,
                    # the SAME resolver `_quick_type`'s `next` row uses, so
                    # the two cannot disagree about what a generator yields.
                    # Narrow by construction: it answers only for a registered
                    # generator api, and only when `next` is not shadowed, so
                    # nothing about a scalar- or opaque-class-valued call
                    # changes.
                    elif (isinstance(_v.func, gimple_ctypes.MemberExpr)
                          and (gimple_ctypes.TypeLattice.is_set(_vt) or gimple_ctypes.TypeLattice.is_dict(_vt) or gimple_ctypes.TypeLattice.is_cstr(_vt) or gimple_ctypes.TypeLattice.is_list(_vt))
                          and gen._module_attr_call_return_type(_v) == _vt):
                        # `c = m.f(...)` through a bare-import module binding
                        # whose defining unit published a pointer return: a
                        # local bound to it is that pointer, so `return c`
                        # must not infer the int64_t default (the string
                        # printed as its address). Gated on the SAME helper
                        # `_quick_type` answers the call with, never on the
                        # member name alone.
                        cand = _vt
                    elif (isinstance(_v.func, gimple_ctypes.IdentExpr)
                          and _as_str(_v.func.name) == 'next'
                          and not gen._locally_binds_name('next')):
                        _nargs = _v.args or []
                        _nv = None
                        if len(_nargs) >= 1:
                            _nv = gen._generator_value_ctype_for_next(_nargs[0])
                        if _nv:
                            cand = _nv
                    elif (isinstance(_v.func, gimple_ctypes.SubscriptExpr)
                          and isinstance(_v.func.obj, gimple_ctypes.IdentExpr)
                          and _as_str(_v.func.obj.name) in ('SIMD', 'Scalar')):
                        # A float `SIMD[dtype, N](...)` / `Scalar[dtype](...)`
                        # constructor is scalar-erased to its dtype's C type,
                        # and the body already declares `float v;` for it -- so
                        # a `return v` must infer `float`, not the int64_t
                        # default (the caller would read the float's bit
                        # pattern as an integer). Same resolver the constructor
                        # arm and `_resolve_type` use.
                        _idx = getattr(_v.func, 'index', None)
                        _els = getattr(_idx, 'elements', None)
                        if _els is None:
                            _els = [_idx]
                        if _els and _els[0] is not None:
                            _dt = ''
                            if hasattr(gen, '_type_expr_to_ann'):
                                _dt = gen._type_expr_to_ann(_els[0])
                            _sct = gimple_ctypes._dtype_token_ctype(str(_dt))
                            if (gimple_ctypes.TypeLattice.is_fp16(_sct) or gimple_ctypes.TypeLattice.is_double(_sct) or gimple_ctypes.TypeLattice.is_c_float(_sct)):
                                cand = _sct
                if cand is None and not isinstance(_v, (gimple_ctypes.IdentExpr, gimple_ctypes.StringLiteral)):
                    # A STRING-valued expression bound to a local: `a = str(n)`,
                    # `a = d + "x"`, `a = d.strip()`, `a = os.path.join(d, f)`.
                    # `return a` from a function with no return annotation
                    # inferred the int64_t default, so the function was
                    # declared `int64_t`, the body laundered the `char *`
                    # through it, and the caller's `print` formatted the
                    # string's ADDRESS as a decimal number -- silently wrong
                    # output with a clean build. `return d + "x"` directly
                    # was already right: `_quick_type` types the returned
                    # expression, but not a local that was bound from it,
                    # because this map only accepted literals, containers,
                    # struct constructors and `next()` as pointer evidence.
                    # Asked through `gen._quick_type`, the SAME estimator the
                    # `return` is typed with, so the two agree by
                    # construction; only a `char *` answer is taken, so no
                    # scalar, container or struct answer changes.
                    if gimple_ctypes.TypeLattice.is_cstr(gen._quick_type(_v)):
                        cand = 'char *'
                if cand is None:
                    # `q = p` -- a local bound from ANOTHER local this map
                    # already knows, which is the same value under a second
                    # name (`p = P("a"); q = p; return q.__repr__()`). One
                    # extra round of the walk below is what makes the order
                    # irrelevant; an alias never CONFLICTS, because it takes
                    # the type it aliases rather than a type of its own.
                    if isinstance(_v, gimple_ctypes.IdentExpr):
                        _src = _as_str(_v.name)
                        if _src in out and _src != name:
                            cand = out[_src]
        if cand is None:
            return
        prev = out.get(name)
        if prev is not None and prev != cand:
            # Two pointer-shaped bindings of one name, and they disagree: the
            # name holds values of more than one C type, so there is no
            # pointer type to record — and the answer is the box, which this
            # now RECORDS rather than dropping.
            #
            # Dropping it used to mean "whatever `var_types` already says",
            # and `var_types` is seeded for a PARAMETER from usage evidence
            # alone (`_infer_param_types`), which cannot see a binding at all.
            # So a parameter rebound to two container kinds took the guess:
            # `def probe(box, kind): if kind == 1: box = [1, 2] else: box =
            # {"a": 1}; return box` inferred `MojoList *`, and the caller
            # then read the dict through `mojo_repr_list_ints` — another
            # container's memory, out of bounds, printing `[0]` where CPython
            # prints `{'a': 1}`. The box is what the docstring above already
            # calls "the honest answer"; recording it is what makes it reach
            # the consumer instead of being overwritten by a narrower guess.
            #
            # It stays a conflict for the rest of the walk (the name is never
            # re-typed), and `_infer_return_type_with_locals` treats an
            # `int64_t` entry here as authoritative over `var_types` — the
            # join of two kinds cannot be beaten by any narrower answer, and
            # every other ctype this function records is a real pointer.
            out[name] = 'int64_t'
            conflicting.add(name)
            return
        out[name] = cand

    for _n in _each_binding(body):
        note(_n)
    # Repeat until the maps stop changing, so an alias binds even when it is
    # visited before the statement that gives its source its type (a branch
    # visited first, or a `for` body) and a conflict discovered in one round
    # still disqualifies the name in the next. `note` is idempotent, `out`
    # only ever gains names or loses them to `conflicting`, and `conflicting`
    # only grows, so this terminates; the bound is a backstop, not the
    # mechanism.
    for _round in range(4):
        _before = (len(out), len(conflicting))
        for _n in _each_binding(body):
            note(_n)
        if (len(out), len(conflicting)) == _before:
            break
    return out


def _dict_value_locals(gen, body: list) -> tuple[dict, dict]:
    """`({dict name: value_ctype}, {dict name: elem_ctype})` for every dict
    in `body` that is STORE-INTO with a value of a known type.

    The second dict records the element type of that value (so `d["k"][i]`
    can be typed when `d["k"]` holds a list or a string). First-store-wins
    for both, and they are overlaid together so they cannot disagree about
    which `d` they describe.

    The companion to `_prebound_local_ctypes`, for the subscript case: a
    container literal bound to a NAME is found by the former, but a
    `d[k] = v` store gives the type of `d`'s VALUES, and
    `return d[k]` reads one.

    `gen._dict_val_types` already carries this information, but it is EMPTY by
    the time return inference runs: `resolve_shared.py`'s pre-pass does
    `gen._dict_val_types = {}` while rebuilding `var_types`. So the scan is
    redone here for the body under inference and overlaid in the same
    save/restore window `_prebound_local_ctypes` already uses.

    A container literal store is mapped through `_CONTAINER_LITERAL_CTYPES`
    (a tuple is a real `MojoList`), because `_quick_type` has no body context
    and answers the int64_t box for all four -- which is why a dict populated
    with tuples recorded nothing at all.

    First-store-wins, matching the declaration-time first-binding rule, and
    only values whose type is a real pointer or a known scalar are recorded:
    an unknown store must not pin the dict to the box and suppress a later,
    better-evidenced one.
    """
    out_vt: dict = {}
    out_et: dict = {}

    def note(n):
        if not isinstance(n, gimple_ctypes.AssignStmt):
            return
        t = n.target
        if not (isinstance(t, gimple_ctypes.SubscriptExpr)
                and isinstance(t.obj, gimple_ctypes.IdentExpr)):
            return
        name = _as_str(t.obj.name)
        if name in out_vt:
            return                       # first store wins
        vt = gen._quick_type(n.value)
        if gimple_ctypes.TypeLattice.is_word(vt):
            lit = _container_literal_ctype(n.value)
            if lit is not None:
                vt = lit
        if vt and ((gimple_ctypes.TypeLattice.is_bytes(vt) or gimple_ctypes.TypeLattice.is_list(vt) or gimple_ctypes.TypeLattice.is_cstr(vt) or gimple_ctypes.TypeLattice.is_dict(vt) or gimple_ctypes.TypeLattice.is_set(vt) or gimple_ctypes.TypeLattice.is_double(vt))
                   or gimple_ctypes.TypeLattice.ends_in_star(vt)):
            out_vt[name] = vt
            # Element type of the value: for a list literal, the element type
            # of the container; for a char* (string), subscript yields char*;
            # otherwise the value type itself (scalar, never subscripted).
            if isinstance(n.value, gimple_ctypes.ListExpr):
                et = gen._infer_list_elem_type(n.value.elements)
            else:
                et = vt
            out_et[name] = et

    for n in _each_binding(body):
        note(n)
    return out_vt, out_et


def _lambda_call_ret_locals(gen, body: list) -> dict:
    """`{local name: ctype}` for every local in `body` bound to a LAMBDA or to
    a NESTED DEF, naming what CALLING it produces.

    A lambda created and called in the same statement list is never
    materialized: `_lower_LambdaExpr` records it in `gen._inlined_lambdas`
    and `_lower_inlined_lambda_call` emits its body straight into the
    enclosing function, so the call's own value is the body's real
    (ctype, expr) pair. The enclosing function's RETURN type was a
    different question, asked earlier and answered from the AST alone, and
    there a call through a lambda-bound local is an unknown callee — so it
    inferred `int64_t` and the correctly-typed inlined value was truncated
    on the way out:

        def g():
            q = 2.5
            fn = lambda: q * 2
            return fn()          # int64_t g(void) — 5.0 became 5

    The same loss for a `char *` body, which prints as the pointer's own
    decimal. Only the RETURN boundary loses it: `fn = lambda: q * 2` then
    `print(fn)` is unaffected, because that path materializes the lambda.

    A NESTED DEF is the same question asked through a different door. Its
    body is its own function with its own `return`s, so
    `_infer_return_type_core` answers it exactly as it answers any other
    function — but nothing was calling that on it, because the enclosing
    function's signature is written before any nested def is emitted:

        def a1():
            p = 'mm'
            def inner():
                return p
            return inner()       # int64_t a1(void) — the char * printed
                                  # as 4378056936

    So it goes in the SAME table rather than a second one: one question (what
    does calling this local produce), one consumer (`resolve_shared._quick_type`
    's call case), one conflict rule. Two tables for one question is how the
    three overlays this file already had drifted apart in the first place.

    It is NOT `_callable_ret_types` (the runtime table the MATERIALIZED path
    uses): that one is keyed by lowered VALUE as well as by name and is
    populated during emission, which is too late for a signature whose forward
    declaration has already been written from. Keeping the two apart is also
    what stops an emission-time entry from leaking into unrelated inference.

    Only a body whose type is NOT the `int64_t` default is recorded, since
    a recorded `int64_t` would say nothing the fallback does not already
    say; and a name rebound to a different shape keeps its FIRST lambda,
    matching `_declare_var`'s first-decl-wins rule.

    NO recursion guard, and the reason is worth stating because a guard is the
    obvious thing to reach for: nothing here follows a CALL. The nested def's
    return type comes from `_infer_return_type` over its OWN `return`
    statements, and `_quick_type` on a call to a sibling nested def reads
    `_lambda_call_ret_types`, which is still the outer table at that moment
    (the new entries are only merged in after this function returns). So two
    mutually recursive nested defs each infer `int64_t` — the `int64_t`
    default, which is what mutual recursion inferred before this table
    existed — and the recursion is bounded by AST nesting depth in any case.
    A guard would be guarding against nothing, and it would be the kind of
    thing that later gets removed for being unreachable.
    """
    out: dict = {}

    def note(n):
        if not isinstance(n, gimple_ctypes.AssignStmt):
            return
        t = n.target
        if not isinstance(t, gimple_ctypes.IdentExpr):
            return
        name = _as_str(t.name)
        if name in out:
            return                       # first binding wins
        lam = n.value
        if not isinstance(lam, gimple_ctypes.LambdaExpr):
            return
        bt = gen._quick_type(lam.body)
        if bt and not gimple_ctypes.TypeLattice.is_word(bt):
            out[name] = bt

    def note_def(fd):
        name = _as_str(fd.name)
        if not name or name in out:
            return
        bt = _infer_return_type(gen, fd.body)
        if bt and not gimple_ctypes.TypeLattice.is_word(bt):
            out[name] = bt

    for n in _each_binding(body):
        note(n)
    for n in _each_binding(body, include_defs=True):
        if isinstance(n, gimple_ctypes.FunctionDef):
            note_def(n)
    return out


def _lambda_call_ret_table(gen, body: list) -> dict:
    """The `_lambda_call_ret_types` table in force while `body` is inferred:
    the enclosing table's entries plus this body's own `_lambda_call_ret_locals`.
    Additive, so a name already in the outer table keeps its entry. The
    caller saves the table it replaces and restores it when done.

    One helper for both readers of the table: return-type inference, and the
    local-variable pre-pass (`resolve_shared._infer_local_var_types`), which
    types `r = f()` from the same call and must answer the same question."""
    _lambda_rets = _lambda_call_ret_locals(gen, body)
    _saved_lr = getattr(gen, '_lambda_call_ret_types', None)
    _merged_lr: dict = gen._scratch_dict_copy(_saved_lr if _saved_lr else {})
    for _n, _t in _lambda_rets.items():
        if _n not in _merged_lr:
            _merged_lr[_n] = _t
    return _merged_lr


def _infer_return_type_with_locals(gen, body: list, func_def=None) -> str:
    """`_infer_return_type`, but with the body's own pointer-valued locals
    visible to it (see `_prebound_local_ctypes`).

    Needed because `_collect_return_types` types each `return` expression
    with `_quick_type`, which resolves a bare `IdentExpr` through
    `gen.var_types` -- and at return-inference time that table holds only
    what earlier passes seeded, NOT this function's locals (they are
    declared by their own statements later, during body codegen). So
    `return env` for a local built from a `{}` literal inferred the scalar
    `int64_t`, and the body then emitted
    `_t = (void *)env; _t2 = (int64_t)_t; return _t2;` -- a real pointer
    laundered through a scalar. That happens to survive on a 64-bit
    target and is genuinely wrong: it made `wasi_sdk_env(context)` return
    an `int64_t` where a `MojoDict *` was expected, and the caller's
    `env_additions | wasi_sdk_env(context)` then passed an integer to
    `mojo_dict_union` (a hard `-Wint-conversion` error in
    `Tools/wasm/wasi/__main__.py`).

    When `func_def` (the body's own `FunctionDef`) is given, the body's
    full local table is made visible the same way. That is the OTHER
    scalar the `int64_t` default erases: a local the body declares
    `double` (a true-division or float-arithmetic result: `x = 9; x /= 2`
    or `y = x * 0.5`) whose `return x` read the name it had not bound yet
    and inferred `int64_t f(void)` over a `double` local, casting 4.5 back
    to 4 at the return. The table merged here is the SAME computation the
    codegen declares each local from (`resolve_shared._infer_local_var_
    types`), so the return slot and the local's own declaration cannot
    disagree; it is merged strictly additive (a name an earlier pass
    decided for keeps that answer) and computed fresh, because every
    caller of this entry point passes a body at a different pass, and the
    tables these passes hold for the same body are what this function
    exists to make irrelevant.

    The body's PythonObject box locals ride the same window: `return a / 2`
    with box local `a` must stay the int64 box the emitter's box arm
    returns, and `_quick_type`'s true-division gate reads the box set the
    emission will build, which is computed from the body here (see
    `resolve_shared._body_pybox_locals`).

    A local whose ctype is `MojoGenerator *` is deliberately NOT merged.
    A function that returns a generator HANDLE has always been declared
    with the erased word (`int64_t`) unless its returns are all literal
    generator calls (the `_fn_returns_generator` pre-pass in module_gen,
    which is what records the resume/value/destroy api on the call temp —
    see emit_calls' `ret_type == 'MojoGenerator *'` arm). Merging the
    local's handle ctype made an unannotated function like glob.py's
    `iglob` (`it = _iglob(...); return it`) infer `MojoGenerator *`, and a
    static consumer then trusts it: `list(iglob(...))` takes
    `_compr_generator_loop`, which has no api for a handle that came out
    of an ordinary call and emits an EMPTY list.  The erased word is the
    correct answer there, not merely the old one: `it` may not even be the
    named generator — glob.iglob rebinds it to `itertools.chain((s,), it)`
    for a leading `**` — so its runtime kind is what the dynamic
    `_materialize_as_list` path must dispatch on.

    The overlay is temporary and additive: a name already in `var_types`
    keeps the type an earlier pass decided for it — with ONE exception. An
    `int64_t` entry is `_prebound_local_ctypes`' CONFLICT verdict (the only
    way that function produces `int64_t`), i.e. this body binds the name to
    two pointer types that disagree, and it overrides. The earlier entry is,
    for a parameter, usage evidence from `_infer_param_types`, which cannot
    see a binding at all and so cannot know the name is retyped; for a local
    it is whatever a pre-pass guessed. Neither can be right once the body has
    been read, and the narrower of the two answers is the dangerous one: a
    function whose `return`s disagree inferred `MojoList *` and the caller
    then read a `MojoDict` through `mojo_repr_list_ints`, out of bounds.
    Every other ctype recorded here is a real pointer, so the rule cannot
    fire for anything else."""
    _locals = _prebound_local_ctypes(gen, body)
    _dict_vals, _dict_elems = _dict_value_locals(gen, body)
    # No early-out on "all three empty" here, because `_lambda_call_ret_locals`
    # is the one overlay that has to be computed INSIDE the window below: it
    # asks `_quick_type` about the lambda's own body, so it has to see this
    # body's locals (`fn = lambda: s` types `fn` by what `s` is, and `s` is
    # only in `var_types` because of the `_prebound_local_ctypes` overlay
    # above).
    _saved = gen.var_types
    _scratch_mark_ml: int = gen._scan_scratch_top
    _merged: dict = gen._scratch_dict_copy(_saved)
    for _n, _t in _locals.items():
        if _n not in _merged or gimple_ctypes.TypeLattice.is_word(_t):
            _merged[_n] = _t
    # The body's own local table (see the docstring): strictly additive —
    # a name an earlier pass already put in `var_types` (a parameter, or a
    # prebound pointer local the loop above just recorded) keeps that
    # answer. A failed scan is the pre-existing behaviour (no overlay),
    # never a reason the return inference itself should raise.
    if func_def is not None:
        try:
            from mojo.middle.resolve_shared import _infer_local_var_types as _lt_scan
            _lt_table = _lt_scan(gen, func_def)
        except Exception as _e12:
            _lt_table = None
        if _lt_table:
            for _ln, _lt in _as_dict(_lt_table).items():
                _lt_s = _as_str(_lt)
                # A generator handle is not return-slot evidence (see the
                # docstring): it stays the erased word so the dynamic
                # iteration path, which dispatches on the handle's runtime
                # kind, keeps owning the value.
                if _ln not in _merged and not gimple_ctypes.TypeLattice.is_generator(_lt_s):
                    _merged[_ln] = _lt_s
    gen.var_types = _merged
    # Same window, second table: `_quick_type`'s SubscriptExpr case reads
    # `_dict_val_types` to type a `return d[k]`. Additive, and a name already
    # in the table keeps the type an earlier pass decided for it. Pooled like
    # `var_types` above, for the same reason and with the same mark: a fresh
    # `dict(...)` per call is a leak on the self-hosted binary (no collector),
    # and this runs once per function per nesting level.
    _saved_dv = getattr(gen, '_dict_val_types', None)
    _merged_dv: dict = gen._scratch_dict_copy(_saved_dv if _saved_dv else {})
    # The function's own dict-parameter value contract (`_param_dict_val_types`:
    # the call sites' unanimous evidence for what `d[k]` reads). The definers
    # seed it into `_dict_val_types` before they infer (`gen_func`'s `_pdv`
    # block, `_gen_struct_method`'s `_mpdv` twin), so at the DEFINITION a
    # `return d[k]` arm types as the recorded value; an inference PASS, which
    # never seeded it, typed the same arm the `int64_t` word and could answer
    # a different return type for the same body -- module_gen's
    # `_subst_ident_tree` inferred `MojoList *` in the passes (the
    # `mapping[...]` arm a word, no struct arm, no widening) and `int64_t` at
    # its definition (`IdentExpr *` arm, struct-union widening), and the
    # caller emitted before the definition took the pass's answer
    # (gimple-lint `copy-int-ptr`). Same window, same order the definers use
    # (overwrite, then the body's own locals additive below); '' (disagreeing
    # call sites) seeds nothing, exactly as they do — see `gen_func`'s `_pdv`.
    if func_def is not None:
        _pdv_all = _as_dict(getattr(gen, '_param_dict_val_types', None) or {})
        _fd_name = _as_str(getattr(func_def, 'name', ''))
        _pdv_keys = [_fd_name]
        _csn = _as_str(getattr(gen, '_current_struct_name', '') or '')
        if _csn and _fd_name:
            _pdv_keys.append(_csn + '_' + _fd_name)
        for _pdvk in _pdv_keys:
            for _pn, _pt in _as_dict(_pdv_all.get(_pdvk) or {}).items():
                _pt_s = _as_str(_pt)
                if _pt_s:
                    _merged_dv[_as_str(_pn)] = _pt_s
    for _n, _t in _dict_vals.items():
        if _n not in _merged_dv:
            _merged_dv[_n] = _t
    gen._dict_val_types = _merged_dv
    # Second table, paired with the value-type overlay above: the element type
    # of a dict's values, so `d["k"][i]` can be typed without guessing.
    _saved_de = getattr(gen, '_dict_val_elem_types', None)
    _merged_de: dict = gen._scratch_dict_copy(_saved_de if _saved_de else {})
    for _n, _t in _dict_elems.items():
        if _n not in _merged_de:
            _merged_de[_n] = _t
    gen._dict_val_elem_types = _merged_de
    # Third table, same window: what CALLING a lambda-bound local produces
    # (`_lambda_call_ret_locals`). Additive for the same reason — a name
    # already carrying a real return type keeps it.
    _saved_lr = getattr(gen, '_lambda_call_ret_types', None)
    gen._lambda_call_ret_types = _lambda_call_ret_table(gen, body)
    # The body's box locals, same window: installed so `_quick_type`'s
    # true-division gate (and `_py_box_expr` in general) answers for this
    # body the way the emission of it will, then restored.
    _saved_pb = getattr(gen, '_pybox_vars', None)
    _saved_pd = getattr(gen, '_pybox_double_vars', None)
    from mojo.middle.resolve_shared import _body_pybox_locals
    _pb_names, _pb_dbl = _body_pybox_locals(gen, body)
    gen._pybox_vars = (set() if _saved_pb is None else set(_saved_pb)) | _pb_names
    gen._pybox_double_vars = (set() if _saved_pd is None else set(_saved_pd)) | _pb_dbl
    # The UNANNOTATED parameters of the function whose return type is being
    # inferred (`_return_arm_is_boxed_local` reads them). They must be THIS
    # function's, not whatever `_cur_untyped_params` held from the function being
    # emitted when the question came up: the definition's inference and a call
    # site's earlier estimate then asked it about different functions, got
    # different return types for one function, and the self-hosted closure's own
    # `builtin_method` was `int64_t` at its definition and `char *` at its callers
    # (gcc: "invalid conversion in gimple call"). Same window as the tables above.
    _saved_up = gen._cur_untyped_params
    _up: set = set()
    if func_def is not None:
        for _fp in (func_def.params or []):
            if len(_fp) > 1 and _ann_absent(_fp[1]) and not _as_str(_fp[0]).startswith('*'):
                _up.add(_as_str(_fp[0]))
    gen._cur_untyped_params = _up
    # Same window: `_cur_func_body` is what the estimator's own-body scans
    # (the mixed-container slice check in resolve_shared._quick_type)
    # ask about THIS function; without it they scan whichever body was
    # being emitted when the question came up (or none) and answer for
    # the wrong function (tarfile _Stream__read slice typing).
    _saved_cfb = getattr(gen, '_cur_func_body', None)
    gen._cur_func_body = body
    try:
        _rt12 = _infer_return_type_core(gen, body)
        return _rt12
    finally:
        gen._cur_func_body = _saved_cfb
        gen._cur_untyped_params = _saved_up
        gen.var_types = _saved
        gen._scan_scratch_top = _scratch_mark_ml
        gen._dict_val_types = _saved_dv
        gen._dict_val_elem_types = _saved_de
        gen._lambda_call_ret_types = _saved_lr
        gen._pybox_vars = _saved_pb
        gen._pybox_double_vars = _saved_pd


def _infer_return_type(gen, body: list, func_def=None) -> str:
    """`gen`'s public return-type inference: the core scan, with the
    body's own pointer-valued locals and, when the body's `FunctionDef`
    node is passed as `func_def`, its full local table made visible.
    Every consumer (free functions, struct methods, lifted closures,
    lambdas) goes through this one entry point, so the fix cannot be
    half-applied. Lambdas and synthetic bodies pass only the body and get
    exactly the pre-local-table behaviour."""
    return _infer_return_type_with_locals(gen, body, func_def=func_def)


def multi_kind_locals(gen) -> set:
    """The locals of the function `gen` is CURRENTLY emitting that
    `resolve_shared._infer_local_var_types` found bound to containers/structs
    of more than one kind — the names whose declared C type must be the box
    rather than any one of those kinds.

    One resolver because the two sides spell the same function differently and
    neither spelling is wrong: the pre-pass records it as the source-level
    name (`_r_object` for a method, `r_object` for a same-named free
    function), while the consumer is mid-body and holds
    `gen.current_func_name`, the mangled C symbol (`Reader__r_object`).

    Every candidate spelling is UNIONed rather than the first hit taken, which
    matters because a struct method and a free function can share a name — a
    real collision in `Tools/build/umarshal.py`, where the method is
    `Reader._r_object` and a plain `r_object` also exists. First-hit-wins
    would silently drop whichever one it did not pick.
    """
    tbl = getattr(gen, '_multi_kind_locals', None) or {}
    fname = _as_str(getattr(gen, 'current_func_name', '') or '')
    cands = [fname]
    if '__' in fname:
        cands.append(fname.replace('__', '_', 1))
    if '_' in fname:
        cands.append(fname.rsplit('_', 1)[0])
    out: set = set()
    for c in cands:
        got = tbl.get(c)
        if got:
            out |= set(got)
    return out


def alias_multi_kind_locals(gen, key: str, func) -> None:
    """Re-file `_infer_local_var_types`' `_multi_kind_locals` entry for `func`
    under `key` as well.

    `_infer_local_var_types` is handed a bare `FunctionDef`, so for a struct
    METHOD it only knows the method's own name (`_r_object`) — but the
    consumer is mid-body and holds `gen.current_func_name`, the mangled C
    symbol (`Reader__r_object`, i.e. `f"{Struct}_{method}"`). The caller that
    DOES know both is the one building `_inferred_var_types`, and it already
    computes exactly this key for the sibling table, so the alias is filed
    there rather than guessed at from the method name (guessing is what made an
    earlier attempt of this resolver miss: `Reader__r_object` split on `__`
    yields `r_object`, not `_r_object`).
    """
    tbl = getattr(gen, '_multi_kind_locals', None)
    if tbl is None:
        return
    got = tbl.get(_as_str(getattr(func, 'name', '')))
    if got:
        tbl.setdefault(_as_str(key), set()).update(got)


def _prepass_list_elem(gen, elements) -> str | None:
    """Element type of a container literal for the pre-pass, or None when the
    literal carries NO element evidence. Mirrors `_infer_list_elem_type` but
    resolves identifier elements through the local container-element map
    instead of var_types (empty during Pass 2c) — e.g. `return ctype, cval`
    where cval was unpacked from an earlier char*-tuple call.

    An EMPTY literal answers None, not `'int64_t'`, and that is the whole
    difference between this and `_infer_list_elem_type`. This function is the
    EVIDENCE half of container-element inference — its only caller is
    `_quick_container_elem`, whose answer is a claim about what a value
    holds, and every reader of that claim (`_collect_return_elems` ->
    `_return_elem_types`, the `TernaryExpr` arm's join) treats a non-None
    answer as positively known. `_infer_list_elem_type`'s `'int64_t'` is a
    STORAGE default for a local's declaration, which is the right answer
    there and a false one here: `def a2(i): if i: return [<a str comprehension>];
    return []` inferred `'int64_t'` from the empty literal alone (the
    comprehension's own element contributes nothing — see below), and that
    positive claim reached the call site as `_return_elem_types['a2']`, so
    `print(a2(1))` routed to `mojo_repr_list_ints` and printed the two `char *`
    slots as pointer decimals. Measured in bugs/
    CODEGEN_comprehension_in_a_branch_loses_its_result_elem_type; the same
    program WITHOUT the trailing `return []` answers None and prints right,
    which is what made the branch look like the trigger when the empty literal
    is what carries the false claim.
    """
    if not elements:
        return None
    types = []
    for e in elements:
        if isinstance(e, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr)):
            # A ROW: this literal's element is itself a container, so its
            # element type is `MojoList *`. The row's OWN slots are the row's
            # elements, not this list's (`[(it, it + "!") for it in items]`
            # answered the slots' `char *`, so a caller iterating the list read
            # each row as a string).
            types.append('MojoList *')
            continue
        le = gen._quick_container_elem(e)
        types.append(le if le is not None else gen._quick_type(e))
    return gimple_ctypes.TypeLattice.join_all(types) if types else 'int64_t'

def opaque_container_locals(body: list) -> set:
    """The locals of `body` bound (anywhere in it, closures included) to a
    value that is NOT a container display (`{...}`/`[...]`/`{a, b}`) or
    `None`: a copy of an untyped dict (`dict(info or {})`), a call result, a
    parameter, an attribute read.

    Such a container's EXISTING contents are of a kind nothing recorded, so
    one `d[k] = <str>` store into it is not evidence about its other values.
    Both value-type recorders -- this pre-pass's `d[k] = v` arm and the
    codegen-time store in `_gen_stmt_AssignStmt` -- used to treat it as
    such, and a later `d.get(k2)` was then read through the `char *`
    accessor: `funcs_shared.register_imported_symbol`'s
    `_info = dict(info or {}); _info['original_name'] = _orig` made every
    `_info.get('c_parameters')` a string, and the compiled compiler iterated
    the LIST's header bytes as characters (five garbage parameter types for a
    zero-parameter import)."""
    out: set = set()

    def walk(stmts):
        for n in (stmts or []):
            if isinstance(n, gimple_ctypes.AssignStmt) and isinstance(n.target, gimple_ctypes.IdentExpr):
                _v = n.value
                if not (isinstance(_v, (gimple_ctypes.DictExpr, gimple_ctypes.ListExpr,
                                        gimple_ctypes.SetExpr, gimple_ctypes.NoneLiteral))
                        or (isinstance(_v, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(_v.name))):
                    out.add(_as_str(n.target.name))
            if isinstance(n, gimple_ctypes.IfStmt):
                walk(n.then_body)
                if isinstance(n.else_body, list):
                    walk(n.else_body)
                for _cond, _eb in (n.elifs or []):
                    walk(_eb)
            elif isinstance(n, gimple_ctypes.TryStmt):
                walk(n.body)
                for _h in (n.handlers or []):
                    _hb = getattr(_h, 'body', None)
                    if isinstance(_hb, list):
                        walk(_hb)
                if isinstance(n.else_body, list):
                    walk(n.else_body)
                if isinstance(n.finally_body, list):
                    walk(n.finally_body)
            elif isinstance(n, (gimple_ctypes.WhileStmt, gimple_ctypes.ForStmt,
                                gimple_ctypes.WithStmt, gimple_ctypes.FunctionDef)):
                _b = getattr(n, 'body', None)
                if isinstance(_b, list):
                    walk(_b)
                _eb2 = getattr(n, 'else_body', None)
                if isinstance(_eb2, list):
                    walk(_eb2)

    walk(body)
    return out


def _scan_container_elems(gen, body: list) -> tuple[dict, dict, dict]:
    """Best-effort static element-type map for local containers in a body.

    Returns (elem, nested, dict_val): var name -> element C type, (when the
    element is itself a list) var name -> the inner list's element C type,
    and var name -> dict value C type. Derived by replaying list-literal
    assignments, `.append(...)` calls, and `d[k] = v` subscript assignments.
    Used to build the cross-call element-type contract: a caller knows
    `bodies` is a list of double-lists; the callee param must inherit that
    so `bodies[i][j]` reads with the right getter instead of silently
    defaulting to int.

    Recurses into every nested compound statement, INCLUDING a nested
    `FunctionDef` (a closure) — it has its own `.body` list attribute, so
    the generic `for attr in (...)` walk below descends into it same as
    an `if`/`for`/`try` block. This matters: this whole pre-pass exists
    to run BEFORE any codegen for this function OR its closures, so a
    dict/list only ever written inside a nested closure (e.g.
    replace_multiline_strings's `repl()` doing `string_cache[ph] = ...`)
    still gets its value type recorded under the STABLE outer variable
    name, visible to a read anywhere else in the same function (inside
    or outside the closure) regardless of codegen ordering — unlike the
    reactive, codegen-time AssignStmt-lowering bookkeeping alone would
    be: that only records a dict/list's value type at its own
    assignment site, keyed by whatever C variable/temp is in scope
    *there* — for a variable captured into a nested closure, a read of
    it anywhere outside that closure uses a completely different C
    temp (see _lower_IdentExpr's captures branch), so a write recorded
    only reactively, from inside the closure, would never be visible to
    that outside read regardless of which one gets codegen'd first.
    Scanning for the write ahead of time and keying the result on the
    stable *Python* variable name sidesteps the whole ordering problem.
    """
    elem: dict[str, str] = {}
    nested: dict[str, str] = {}
    dict_val: dict[str, str] = {}
    # See `opaque_container_locals`: a store into one of these is not
    # evidence about the dict's other values.
    _opaque = opaque_container_locals(body)

    def note_list_literal(v: str, lit: gimple_ctypes.ListExpr):
        _e = gen._infer_list_elem_type(lit.elements)
        # See _literal_elements_include_none's docstring (_lower_list_
        # literal's identical guard, which THIS pre-pass duplicates the
        # underlying inference of): don't seed an int64_t-joined list's
        # element type here either when the literal spells out a
        # `None` among its elements, or _list_repr_fn would still route
        # print(name)/repr(name) through mojo_repr_list_ints (no None-
        # sentinel check) via this pre-pass's seeded entry, even though
        # _lower_list_literal's own (later) codegen-time assignment
        # correctly left it unset.
        if not (gimple_ctypes.TypeLattice.is_word(_e) and gen._literal_elements_include_none(lit.elements)):
            elem[v] = _e
        if lit.elements and isinstance(lit.elements[0], gimple_ctypes.ListExpr):
            elem[v] = 'MojoList *'
            nested[v] = gen._infer_list_elem_type(lit.elements[0].elements)

    def _note_ctor_elem(v, val):
        """`v = List[T]()` / `Set[T]()` / `Array[T, N]()` -> element type of `v`.

        The cross-call element contract is fed from this pre-pass, but it only
        replayed LITERALS and `.append(...)`: a container built by a TYPED
        CONSTRUCTOR carried no element type, so a caller of a function
        returning `List[Float32]` read `a[0]` with `mojo_list_get_int` and
        printed the double's bit pattern. One shape, and the element type comes
        from the same helper the VarDecl/AssignStmt paths use.
        """
        if not isinstance(val, CallExpr):
            return
        f = val.func
        _els = None
        if isinstance(f, SubscriptExpr) and isinstance(f.obj, IdentExpr):
            if _as_str(f.obj.name) not in ('List', 'list', 'Set', 'set',
                                           'Array', 'FixedSizeArray'):
                return
            _idx = getattr(f, 'index', None)
            _els = getattr(_idx, 'elements', None)
            if _els is None and _idx is not None:
                _els = [_idx]
        elif isinstance(f, IdentExpr):
            if _as_str(f.name) not in ('List', 'list', 'Set', 'set'):
                return
        else:
            return
        if not _els:
            return
        _ann = gen._type_expr_to_ann(_els[0]) if hasattr(gen, '_type_expr_to_ann') else ''
        if not _ann:
            return
        try:
            from mojo.middle.stmts_shared import _annotation_container_elem_type
        except Exception:
            return
        _base = (_as_str(f.obj.name) if isinstance(f, SubscriptExpr)
                 else _as_str(f.name))
        _ct = _annotation_container_elem_type(
            gen, '%s[%s]' % (_base, _ann),
            'MojoList *' if _base in ('List', 'list', 'Array', 'FixedSizeArray')
            else 'MojoSet *')
        if _ct:
            elem[_as_str(v)] = _ct

    def walk(stmts):
        for n in stmts:
            if isinstance(n, VarDecl):
                # `var l = List[Float32]()` -- a VarDecl, not an AssignStmt;
                # same one-name/one-value binding shape.
                _note_ctor_elem(getattr(n, 'name', ''), getattr(n, 'value', None))
                # A local declared with a container annotation (`e: list[str] = []`)
                # carries its element type in the annotation, even when the initializer
                # is an empty literal that says nothing.
                _v = getattr(n, 'name', '')
                _ann = getattr(n, 'type_ann', None)
                _val = getattr(n, 'value', None)

                # If this is a VarDecl with a container annotation and a list/set literal value
                if not _ann_absent(_ann) and isinstance(_val, gimple_ctypes.ListExpr):
                    # The annotation might be 'list[str]' or just 'str'
                    # We need to extract the inner type if it's a container annotation
                    _ann_str = _as_str(_ann)
                    if '[' in _ann_str:
                        # Extract inner type, e.g., 'str' from 'list[str]'
                        base, rest = _ann_str.split('[', 1)
                        inner = rest.rstrip(']').strip()
                        if inner:  # Only if there's an inner type
                            _ct = gen._resolve_type(inner)
                            if _ct and not gimple_ctypes.TypeLattice.is_word(_ct):
                                elem[_v] = _ct
                elif not _ann_absent(_ann) and isinstance(_val, gimple_ctypes.SetExpr):
                    _ann_str = _as_str(_ann)
                    if '[' in _ann_str:
                        base, rest = _ann_str.split('[', 1)
                        inner = rest.rstrip(']').strip()
                        if inner:
                            _ct = gen._resolve_type(inner)
                            if _ct and not gimple_ctypes.TypeLattice.is_word(_ct):
                                elem[_v] = _ct
                continue
            if isinstance(n, AssignStmt) and isinstance(n.target, IdentExpr):
                _note_ctor_elem(n.target.name, n.value)
                v, val = n.target.name, n.value

                if isinstance(val, gimple_ctypes.ListExpr):
                    note_list_literal(v, val)
                elif isinstance(val, gimple_ctypes.SetExpr):
                    # The set twin of `note_list_literal`, and missing for the
                    # same reason: this pre-pass replayed only LIST literals,
                    # so a local `s = {'r', 'q'}` carried no element type into
                    # the cross-call contract even though the codegen-time
                    # `_lower_set_literal` records one for the same literal
                    # (`gen._elem_types[<temp>]`). Same helper, so the two
                    # cannot disagree about the set they describe.
                    #
                    # What that cost is the whole remaining half of the set
                    # story: with the container KIND right (see
                    # `gen_module_impl`'s container-kind contract and
                    # `funcs_shared.param_binding_ctype`) but no element type,
                    # a `for` over the parameter iterated a real `MojoSet *` in
                    # insertion order and read each element through
                    # `mojo_set_iter_val_int` — a pointer decimal per string.
                    # The `None` guard inside `note_list_literal` is kept by
                    # reuse rather than restated; it is the same question
                    # about the same element list.
                    note_list_literal(v, val)
                elif (isinstance(val, gimple_ctypes.BinaryOp) and val.op == '*'
                        and isinstance(val.left, gimple_ctypes.ListExpr)):
                    # `gx = [0.0] * n` — a REPEAT is the literal's element
                    # type (the runtime's mojo_list_repeat copies the
                    # elements verbatim). Without this the local stayed
                    # untyped, so the cross-call contract below could not
                    # hand the callee an element type for it and the
                    # callee read a list of doubles as int64 bits.
                    note_list_literal(v, val.left)
                elif isinstance(val, gimple_ctypes.IdentExpr) and val.name in elem:
                    elem[v] = elem[val.name]
                    if val.name in nested:
                        nested[v] = nested[val.name]
                elif isinstance(val, gimple_ctypes.DictExpr):
                    # The dict-literal twin of `note_list_literal` above, and
                    # missing for the same reason: this pre-pass only ever
                    # replayed LIST literals, so a local `d = {"x": "1"}`
                    # carried no value type into the cross-call contract even
                    # though the codegen-time `_lower_dict_literal` records
                    # one for the same literal. Same shared rule, so the two
                    # cannot disagree about the dict they describe.
                    dict_val[v] = gimple_exprtypes.dict_literal_val_ctype(gen, val.pairs)
                elif isinstance(val, gimple_ctypes.TupleExpr):
                    # Tuple-literal binding: record the joined element type so
                    # `_quick_type`'s subscript-of-IdentExpr lookup can answer
                    # the slot type (e.g. `args = ("a","b"); return args[0]`
                    # must be `char *`, not int64_t). The lowering records per-
                    # slot types in `_tuple_slot_types` only at emit time, after
                    # this pre-pass; seeding `elem` here is the cross-call /
                    # return-type contract for the tuple's elements.
                    elem[v] = gen._infer_list_elem_type(val.elements)
                elif isinstance(val, gimple_ctypes.IdentExpr) and val.name in dict_val:
                    dict_val[v] = dict_val[val.name]
                # Handle annotated assignment like `e: list[str] = []`.
                # This runs AFTER the literal branches so the annotation's
                # element type overrides `note_list_literal`'s int64_t default
                # for an empty literal.
                if getattr(n, 'type_ann', None) is not None:
                    _ann_str = _as_str(n.type_ann)
                    if '[' in _ann_str:
                        # Extract inner type, e.g., 'str' from 'list[str]'
                        base, rest = _ann_str.split('[', 1)
                        inner = rest.rstrip(']').strip()
                        if inner:  # Only if there's an inner type
                            _ct = gen._resolve_type(inner)
                            if _ct and not gimple_ctypes.TypeLattice.is_word(_ct):
                                elem[v] = _ct
            elif (isinstance(n, gimple_ctypes.AssignStmt) and isinstance(n.target, gimple_ctypes.SubscriptExpr)
                    and isinstance(n.target.obj, gimple_ctypes.IdentExpr)):
                v = n.target.obj.name
                vt = gen._quick_type(n.value)
                if v not in _opaque and vt and ((gimple_ctypes.TypeLattice.is_list(vt) or gimple_ctypes.TypeLattice.is_cstr(vt) or gimple_ctypes.TypeLattice.is_dict(vt) or gimple_ctypes.TypeLattice.is_set(vt) or gimple_ctypes.TypeLattice.is_double(vt))
                           or gimple_ctypes.TypeLattice.ends_in_star(vt)):
                    # The same rule `_join_dict_store` applies at codegen
                    # time: an `int64_t` already recorded for this dict is the
                    # empty-literal STORAGE default, not evidence of an int
                    # value domain, so a pointer store replaces it. Without
                    # this, `d = {}; d[k] = SomeStruct(...)` kept the
                    # literal's int64_t in the cross-call contract and the
                    # callee's `d.get(k, 'char *')` stringified the struct
                    # pointer as a decimal address instead of returning it.
                    _prev_dv = dict_val.get(v)
                    if (_prev_dv is not None
                            and gimple_ctypes.TypeLattice.is_int_word(_prev_dv)
                            and gimple_ctypes.TypeLattice.ends_in_star(vt)
                            and not gimple_ctypes.TypeLattice.is_cstr(vt)):
                        dict_val[v] = vt
                    else:
                        dict_val.setdefault(v, vt)
                    # `lst[i] = <float>` is a LIST store when the key is
                    # not a string literal, and it is the only evidence
                    # there is for a list this codegen built by writing
                    # slots in a loop rather than by a literal or an
                    # append (`gq[j] = ...` in a per-index pass). Without
                    # it the list stays untyped, the cross-call contract
                    # has nothing to hand a callee, and the callee reads
                    # the doubles back as int64 bits. setdefault, so a
                    # literal/append's own stronger answer still wins.
                    _nkey = n.target.index
                    if not isinstance(_nkey, gimple_ctypes.StringLiteral):
                        elem.setdefault(v, vt)
            elif isinstance(n, gimple_ctypes.ExprStmt) and isinstance(n.value, gimple_ctypes.CallExpr):
                c = n.value
                if (isinstance(c.func, gimple_ctypes.MemberExpr) and c.func.member == 'append'
                        and isinstance(c.func.obj, gimple_ctypes.IdentExpr) and c.args):
                    v, a = c.func.obj.name, c.args[0]
                    if isinstance(a, gimple_ctypes.ListExpr):
                        elem[v] = 'MojoList *'
                        nested[v] = gen._infer_list_elem_type(a.elements)
                    elif isinstance(a, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_list(elem.get(a.name)):
                        elem[v] = 'MojoList *'
                        if a.name in nested:
                            nested[v] = nested[a.name]
            # recurse into compound statements (explicit branches so the
            # self-hosted backend, which can't lower getattr(n, <loop var>)
            # + isinstance(sub, list), still descends into control flow)
            if isinstance(n, gimple_ctypes.IfStmt):
                walk(n.then_body)
                if isinstance(n.else_body, list):
                    walk(n.else_body)
                for _cond, _eb in (n.elifs or []):
                    walk(_eb)
            elif isinstance(n, gimple_ctypes.TryStmt):
                walk(n.body)
                for _h in (n.handlers or []):
                    _hb = getattr(_h, 'body', None)
                    if isinstance(_hb, list):
                        walk(_hb)
                if isinstance(n.else_body, list):
                    walk(n.else_body)
                if isinstance(n.finally_body, list):
                    walk(n.finally_body)
            elif isinstance(n, (gimple_ctypes.WhileStmt, gimple_ctypes.ForStmt,
                                gimple_ctypes.WithStmt, gimple_ctypes.FunctionDef)):
                _b = getattr(n, 'body', None)
                if isinstance(_b, list):
                    walk(_b)
                _eb2 = getattr(n, 'else_body', None)
                if isinstance(_eb2, list):
                    walk(_eb2)

    walk(body)
    return elem, nested, dict_val

def _is_known_field(gen, member: str) -> bool:
    """True if `member` is a field of at least one struct in
    struct_field_types — i.e. a boxed handle carrying it is (very likely)
    a real struct instance whose `.member` is a genuine field, not an
    identity/type-value access. Used by _lower_MemberExpr to decide
    whether a boxed scalar receiver should go through the runtime
    tag-dispatch field read (A5 part 2) instead of the `.value`/opaque
    identity shortcuts."""
    for _fm in gen.struct_field_types.values():
        if member in _fm:
            return True
    return False

def _known_field_type(gen, member: str) -> str | None:
    """The static C type of `member` when it is a field of structs in
    struct_field_types and ALL of them agree on that type; None if the
    member is unknown or its type varies across structs (e.g. `value`:
    int64_t in ReturnStmt/ExprStmt but char* in Token, double in
    FloatLiteral, _Bool in BoolLiteral). A boxed handle's field read can
    only be returned with a single static C type, so only fields with an
    unambiguous type are typed here; the rest keep the int64_t default."""
    # Iterate keys + index (with an ANNOTATED `_fm: dict` local), NOT
    # `for _fm in ...values()`: the self-hosted compiler could not infer
    # the value-element type of `struct_field_types` (a dict-of-dicts), so
    # `_fm` was typed int64_t, `member in _fm` lowered to a `/* TODO: 'in'
    # for int64_t */ = 0` no-op, and this function ALWAYS returned None in
    # compiled mojoc — every boxed AST `.name`/`.member`/`.value` read
    # stayed int64_t. A list (not a set + `.pop()`, also unlowered) keeps
    # the compiled control flow simple.
    # `_as_str` on both the struct-name key and the field-type value: on
    # the self-hosted path `struct_field_types` (a dict-of-dicts) erases
    # its inner value type to int64_t, so `_v` came back a boxed pointer
    # and the `f'({_boxed_ft}){raw}'` cast at the call site emitted a raw
    # ASLR pointer decimal as the cast type (`_t16 = (47634928176)_t15;`)
    # — a stage2-vs-stage3 idempotency failure. Dedup by string VALUE
    # (`in` over a list of real `char *` does strcmp) so a genuinely
    # type-varying member still returns None regardless of key order.
    _types: list = []
    for _sn0 in gen.struct_field_types:
        _fm: dict = gen.struct_field_types[_as_str(_sn0)]
        if member in _fm:
            _v = _as_str(_fm[member])
            if _v not in _types:
                _types.append(_v)
    if len(_types) == 1:
        return _as_str(_types[0])
    return None

def _classattr_member_ctype(gen, member: str) -> str | None:
    """The DECLARED C type of a class-body attribute named `member`, or None
    when this module's class bodies declare no such attribute (or declare it
    with more than one type).

    `cls.kind`, where `cls` is a class OBJECT held in a plain word, has no
    static class, so the `_class_attrs` site in `_lower_MemberExpr` cannot
    resolve it and the C type came from `_known_field_type` — a name-only scan
    over EVERY struct in the compilation, including the compiler's own AST
    nodes. `Comprehension.kind` is a `char *` (the node table in
    `mojo/backend_gimple/module_gen.py`), so an INT class-body attribute was
    typed as a string: `[cls.kind for cls in [Base, Child]]` appended through
    `mojo_list_append_str`, and a value too large for `mojo_print`'s small-int
    check was dereferenced as a string (SIGSEGV, exit 139; the small-value
    spelling printed 0 as `None` because NULL is the "no string" sentinel).

    The author is the run-time class table's own answer: a reader registered
    by `mojo_register_classattr_reader` hands back the word stored in
    `_classattr_<Cls>__<attr>`, and that global's declared type is recorded in
    `_global_var_types` (with `_class_attr_words`'s own column as the
    fallback). Names are matched ACROSS classes because the receiver is a
    variable; classes must agree, exactly like `_known_field_type`'s rule.

    A `double` attribute is deliberately None: the reader hands back a BOX
    (`mojo_box_from_double`), so casting that box pointer to `double` would
    read the box header as the value. Those keep the boxed-word path
    (`_word_may_be_box`).

    Read from `_class_attrs` (class -> attr -> `_classattr_<Cls>__<attr>`
    global) rather than from `_class_attr_words`: the words row is filled by
    the classattr-globals pass, which runs AFTER the module body is lowered,
    so that table was empty at every member read that needed it (measured:
    `rows: []` while `_global_var_types` already named both globals). The
    words row stays the fallback for a class published from an import.
    """
    _decl_types = getattr(gen, '_global_var_types', None) or {}
    _class_attrs = getattr(gen, '_class_attrs', None) or {}
    _found = None
    for _cls_key in _class_attrs:
        _cattrs: dict = _class_attrs[_as_str(_cls_key)]
        if member not in _cattrs:
            continue
        _ct = _as_str(_decl_types.get(_as_str(_cattrs[member]))) or ''
        if _ct == '':
            continue
        if _found is None:
            _found = _ct
        elif _found != _ct:
            return None
    if _found is None:
        _words = getattr(gen, '_class_attr_words', None) or []
        for _row in _words:
            if _as_str(_row[1]) != member:
                continue
            _ct = _as_str(_decl_types.get(_as_str(_row[2]))) or _as_str(_row[3])
            if _ct == '':
                continue
            if _found is None:
                _found = _ct
            elif _found != _ct:
                return None
    if _found is None or gimple_ctypes.TypeLattice.is_double(_found):
        return None
    return _found


def _resolve_member_expr_type(gen, node) -> str | None:
    """Resolve the actual C type of a nested member expression like self.parent.
    Returns the C type (e.g. 'Scope*') or None if it can't be resolved."""
    if isinstance(node, gimple_ctypes.IdentExpr):
        # Base case: resolve identifier to its type
        if node.name in gen.var_types:
            return _elem_name(gen.var_types[node.name])
        # Check struct field types (class names)
        if node.name in gen.struct_field_types:
            return node.name + '*'
        return None
    elif isinstance(node, gimple_ctypes.MemberExpr):
        # Recursive case: resolve obj.member
        obj_type = gen._resolve_member_expr_type(node.obj)
        if obj_type:
            # Strip pointer if present
            base_type: str
            base_type = gimple_exprtypes._struct_name_of(obj_type)
            if base_type in gen.struct_field_types:
                field_map = gen.struct_field_types[base_type]
                if node.member in field_map:
                    return field_map[node.member]
        return None
    return None

def _function_has_reachable_fallthrough(fn) -> bool:
    """True if `fn`'s body can fall off its own end (not every path ends
    in an explicit return/raise/break/continue) — reuses
    ownership_check.py's own `_terminates` logic so "does this function
    have a genuine fallthrough exit" is answered identically to how that
    module already decides it for its OWN diagnostics, rather than a
    second, possibly-diverging notion of the same question."""
    return not _block_terminates(fn.body)

def _is_free_eligible_function(fn) -> bool:
    """True if `fn` (a fire_compiler.FunctionDef) contains no nested `def`/
    `async def` and no `lambda` ANYWHERE in its body — see the section
    banner above for why each disqualifies. A `try`/`except` in `fn`'s own
    body no longer disqualifies it (doc/OWNERSHIP_MODEL.md's TODO item 3,
    landed 2026-09-15): the cleanup-thunk registry (`maybe_push_owned_
    local`/`mojo_cleanup_checkpoint_save`/`mojo_raise`'s unwind, see
    runtime/fire_runtime.c) now makes a candidate's constructing
    assignment and its return/fallthrough free safe to straddle a `try`
    in the SAME function, exactly the same way it already made them safe
    to straddle a callee's own exception. A nested `def`/`lambda` still
    disqualifies because a closure's capture could extend a binding's
    real lifetime past this function's own return — an unrelated,
    still-open problem (the async/coroutine cross-cutting section).

    Also excludes `fn` itself being `async`/a generator (`fn.is_async` /
    `fn.is_generator`) — NOT just nested ones. A coroutine/generator body's
    `return e` is rewritten by gimple_gen_coro.py into `__mojo_coro_set_
    return(...)` + falling off, a genuinely different lowering than the
    plain `return` this wiring was written and validated against (see
    doc/OWNERSHIP_MODEL.md's async/coroutine cross-cutting section) — this
    was a real gap found DURING that section's own investigation (the
    original check only ever walked for a NESTED FunctionDef, never
    checked whether `fn` itself carried these flags), fixed before it
    could matter rather than after."""
    if getattr(fn, 'is_async', False) or getattr(fn, 'is_generator', False):
        return False
    for n in gimple_exprtypes._walk_ast(fn.body):
        if isinstance(n, (FunctionDef, LambdaExpr)):
            return False  # any nested FunctionDef disqualifies regardless
                           # of its own is_async/is_generator flags
    return True

def _build_analysis_funcs(stmts: list) -> dict:
    """The module-level functions the ownership analysis may resolve a call
    to, `{name: FunctionDef}`. A name is included only if the analysis can
    be sure a call spelled `name(...)` in this module reaches THAT body:
    defined exactly once anywhere in the module (an overload, a conditional
    or nested redefinition, or a same-named method all poison the name),
    not rebound by an import, and the function is a plain one (not
    decorated, async, a generator, or comptime-parametric). Anything else is
    simply absent, which makes a call to it an unresolved call — the
    analysis' conservative default."""
    counts = {}
    for n in gimple_exprtypes._walk_ast(stmts):
        if isinstance(n, FunctionDef):
            counts[n.name] = counts.get(n.name, 0) + 1
        elif isinstance(n, FromImportStmt):
            for _fip in (getattr(n, 'name_alias_strs', None) or []):
                counts[gimple_ctypes._fi_name(_fip)] = 2
                _al = gimple_ctypes._fi_alias(_fip)
                if _al:
                    counts[_al] = 2
        elif isinstance(n, ImportStmt):
            _ial = getattr(n, 'alias', None)
            if _ial:
                counts[_ial] = 2
    out = {}
    for s in stmts:
        if (isinstance(s, FunctionDef) and counts.get(s.name) == 1
                and not s.decorators and not s.is_async and not s.is_generator
                and not s.comptime_params):
            out[s.name] = s
    return out

def _build_analysis_structs(stmts: list) -> dict:
    """The module's structs the ownership analysis may reason about,
    `{struct name: {method name: FunctionDef}}`. A struct is included only if a
    constructor call `Name(...)` provably builds a fresh instance and its
    methods can be resolved by name: the name is defined exactly once in the
    module (as a struct, function or import), the struct has no base class (an
    inherited `__init__`/method is not in its own method list), and it defines
    no `__new__` (which may return an existing object). Within a struct, only
    plain, uniquely named, undecorated methods with a `self` parameter are
    listed; a method that is missing from the table makes every call to it an
    unresolved call, the analysis' conservative default."""
    counts = {}
    for n in gimple_exprtypes._walk_ast(stmts):
        if isinstance(n, (FunctionDef, StructDef)):
            counts[n.name] = counts.get(n.name, 0) + 1
        elif isinstance(n, FromImportStmt):
            for _fip in (getattr(n, 'name_alias_strs', None) or []):
                counts[gimple_ctypes._fi_name(_fip)] = 2
                _al = gimple_ctypes._fi_alias(_fip)
                if _al:
                    counts[_al] = 2
        elif isinstance(n, ImportStmt):
            _ial = getattr(n, 'alias', None)
            if _ial:
                counts[_ial] = 2
    out = {}
    for s in stmts:
        if not isinstance(s, StructDef) or counts.get(s.name) != 1:
            continue
        table = struct_method_table(s)
        if table is not None:
            out[s.name] = table
    return out

def struct_method_table(s: StructDef):
    """The analysable method table of ONE `StructDef`, `{method name: FunctionDef}`,
    or None when the struct is not analysable at all: it has a base class (an
    inherited method is not in its own list) or defines `__new__` (which may
    return an existing object). The caller has already established that the
    name is unambiguous. Shared by `_build_analysis_structs` (this module's own
    structs) and the imported-struct fallback in `emit_infra`, so the two agree
    on what a method table is."""
    if s.bases:
        return None
    # Typed `dict[str, int]` and `in` + indexed read: `.get()` on an untyped
    # dict answers a truthy box on a miss in the compiled compiler.
    mcounts: dict[str, int] = {}
    for _m0 in s.methods:
        m = _as_funcdef_node(_m0)
        _mn: str = _as_str(m.name)
        if _mn in mcounts:
            mcounts[_mn] = mcounts[_mn] + 1
        else:
            mcounts[_mn] = 1
    if '__new__' in mcounts:
        return None
    table = {}
    for _m1 in s.methods:
        m = _as_funcdef_node(_m1)
        _mn2: str = _as_str(m.name)
        if (mcounts[_mn2] == 1 and m.params and not m.decorators
                and not m.is_async and not m.is_generator):
            table[m.name] = m
    return table

def _fn_def_returns_closure(fn) -> bool:
    """Does this one `FunctionDef` hand back a closure on every `return`:
    a nested `def` of its own body by name, or a `lambda`? The FunctionDef
    twin of `cpp_core._cpp_fn_returns_closure` (which resolves a module
    function by name through `_analysis_funcs`): `@staticmethod` /
    `@classmethod` are admissible here (a factory METHOD is the shape
    `CbWrap.create_cb_wrapper` takes), any other decorator is not."""
    if fn is None or getattr(fn, 'is_generator', False) or getattr(fn, 'is_async', False):
        return False
    if getattr(fn, 'comptime_params', None):
        return False
    for _d in (getattr(fn, 'decorators', None) or []):
        _dn = None
        if isinstance(_d, str):
            _dn = _d
        elif isinstance(_d, (gimple_ctypes.IdentExpr, gimple_ctypes.MemberExpr)):
            _dn = getattr(_d, 'name', None) or getattr(_d, 'member', None)
        elif getattr(_d, 'func', None) is not None:
            _f = _d.func
            _dn = getattr(_f, 'name', None) or getattr(_f, 'member', None)
        if _as_str(_dn) not in ('staticmethod', 'classmethod'):
            return False
    nested = set()
    for n in gimple_exprtypes._walk_ast(fn.body):
        if isinstance(n, gimple_ctypes.FunctionDef) and n is not fn:
            nested.add(n.name)
    rets = []
    for n in gimple_exprtypes._walk_own_body(fn.body):
        if isinstance(n, gimple_ctypes.ReturnStmt):
            rets.append(n)
    if not rets:
        return False
    for r in rets:
        v = r.value
        if isinstance(v, gimple_ctypes.LambdaExpr):
            continue
        if isinstance(v, gimple_ctypes.IdentExpr) and v.name in nested:
            continue
        return False
    return True

def _cri_mro(name: str, sdef_by: dict, bases_map: dict, seen=None) -> list:
    """The struct's MRO names over `bases_map` (DFS pre-order, first
    occurrence wins). Module-level, mirroring module_gen's `_gmp_mro` —
    the same shape the self-hosted path compiles."""
    if seen is None:
        seen = set()
    if name not in sdef_by:
        return []
    if name in seen:
        return [name]
    seen.add(name)
    out = [name]
    for b in bases_map.get(name, []):
        for x in _cri_mro(b, sdef_by, bases_map, seen):
            if x not in out:
                out.append(x)
    return out


def _cri_find_method(struct_name, method_name, mros: dict, sdef_by: dict):
    """`(declaring struct name, FunctionDef)` for `struct_name`'s resolved
    implementation of `method_name`, or `(None, None)` — the first definer
    in MRO order wins, so a subclass override shadows the base body."""
    for cn in mros.get(struct_name, [struct_name]):
        sd = sdef_by.get(cn)
        if sd is None:
            continue
        for m in sd.methods:
            if m.name == method_name:
                return cn, m
    return None, None


def _build_closure_returning_methods(stmts: list) -> dict:
    """`{(struct name, method name): FunctionDef}` for struct methods whose
    every call hands back a closure (see `_fn_def_returns_closure`). The
    method-level twin of `_build_analysis_funcs`' plain-function table,
    WITHOUT its `self`-parameter / undecorated restrictions: a
    `@staticmethod` factory has neither, and `_build_analysis_structs`
    therefore never lists it. A name is included only when the struct and
    the method are each defined exactly once in the module, so a call
    `S.m(...)` / `obj.m(...)` (obj's struct known) provably reaches that
    body; anything else is absent, the conservative default.

    Inherited keys: a SUBCLASS that does not override the method resolves
    to the same declaring body, so `(Sub, m)` is registered alongside
    `(Base, m)` whenever Sub's MRO-first definer of `m` is Base's node
    (the `_gmp_find_method` pattern module_gen uses for generator
    methods). This is the Lib/contextlib.py layout: `AsyncContextDecorator`
    defines `__call__` returning the nested async `inner`, and the
    decorator instance has the SUBCLASS's struct — a declaring-struct-only
    key made `d(foo)` in a coroutine body miss the closure-returning
    assignment typing entirely. An override in the subclass (or anywhere
    above the declaring struct in its MRO) shadows the base body and gets
    no inherited key."""
    counts = {}
    for n in gimple_exprtypes._walk_ast(stmts):
        if isinstance(n, (FunctionDef, StructDef)):
            counts[n.name] = counts.get(n.name, 0) + 1
        elif isinstance(n, FromImportStmt):
            for _fip in (getattr(n, 'name_alias_strs', None) or []):
                counts[gimple_ctypes._fi_name(_fip)] = 2
                _al = gimple_ctypes._fi_alias(_fip)
                if _al:
                    counts[_al] = 2
        elif isinstance(n, ImportStmt):
            _ial = getattr(n, 'alias', None)
            if _ial:
                counts[_ial] = 2
    out = {}
    for s in stmts:
        if not isinstance(s, StructDef) or counts.get(s.name) != 1:
            continue
        mcounts = {}
        for m in s.methods:
            mcounts[m.name] = mcounts.get(m.name, 0) + 1
        for m in s.methods:
            if mcounts.get(m.name) != 1:
                continue
            if _fn_def_returns_closure(m):
                out[(s.name, m.name)] = m
    if out:
        _sdef_by = {}
        _bases_map = {}
        for s in stmts:
            if isinstance(s, StructDef) and counts.get(s.name) == 1:
                _sdef_by[s.name] = s
                _bases_map[s.name] = list(getattr(s, 'bases', None) or [])
        if _sdef_by:
            _mros = {}
            for _nm in _sdef_by:
                _mros[_nm] = _cri_mro(_nm, _sdef_by, _bases_map)
            _decls = []
            for _k in out:
                _decls.append((_k[0], _k[1], out[_k]))
            for _decl_name, _mname, _fn in _decls:
                for _recv_name in _sdef_by:
                    if _recv_name == _decl_name:
                        continue
                    _owner, _found = _cri_find_method(
                        _recv_name, _mname, _mros, _sdef_by)
                    if _found is _fn:
                        out[(_recv_name, _mname)] = _fn
    return out

def _build_global_callable_names(stmts: list, methods: dict = None, extra_fns: dict = None) -> set:
    """`{name}` for MODULE-LEVEL globals every top-level binding of which
    provably hands back a closure: a callable WORD a compiled coroutine
    body may call through `mojo_dyn_call` exactly like a callable-valued
    parameter or word local (contextlib inner part11: `g = make()`,
    `@asynccontextmanager`-decorated helpers, `@Dec()`-decorated async
    functions — all called/awaited by bare name from coroutine bodies).

    Proven shapes, per top-level binding (anything else poisons the name):
      - `name = <lambda>` / `name: T = <lambda>`;
      - `name = factory(...)` where `factory` is a top-level function
        defined exactly once whose every return is a closure
        (`_fn_def_returns_closure` — `make`, `make_cm`,
        `asynccontextmanager` in a single-module compile);
      - `name = other` where `other` is itself proven here (fixpoint);
      - a decorated `def name(...)` whose EVERY decorator is either a
        struct-instance application `Dec(...)` with `(Dec, '__call__')`
        in `methods`, or a bare factory function returning a closure
        (decorators reach this builder desugared to
        `name = Dec()(name__undecorated)` / `name = deco(name__undecorated)`
        assignments, whose identical shapes are proven above).

    A plain undecorated `def`, any import binding, a struct of the same
    name, a `global name` store anywhere in the module, or any unproven
    binding shape keeps the name out — the conservative default, since a
    dynamic call through a value that is not a closure word would be a
    wild call, not the `TypeError` CPython raises."""
    if methods is None:
        methods = _build_closure_returning_methods(stmts)
    fn_by_name = {}
    fn_dup = set()
    struct_names = set()
    for s in stmts:
        if isinstance(s, FunctionDef):
            _nm = _as_str(s.name)
            if _nm in fn_by_name:
                fn_dup.add(_nm)
            else:
                fn_by_name[_nm] = s
        elif isinstance(s, StructDef):
            struct_names.add(_as_str(s.name))
    for _nm in fn_dup:
        if _nm in fn_by_name:
            del fn_by_name[_nm]
    # Imported factory functions (the post-merge caller passes the
    # imported modules' top-level defs): an own-module binding
    # `managed = asynccontextmanager(...)` proves through the IMPORTED
    # factory's own body exactly as through a same-module one. Own names
    # win; a name defined twice among the imports is dropped.
    if extra_fns:
        for _nm in extra_fns:
            if _nm in fn_by_name:
                continue
            _fn2 = extra_fns[_nm]
            if _fn2 is None:
                continue
            fn_by_name[_nm] = _fn2

    def _factory_returns_closure(_fn) -> bool:
        # `_fn_def_returns_closure`, plus the desugared-decorator shape it
        # cannot see: a nested def reaches this builder as
        # `helper__undecorated` while `return helper` reads the decorated
        # binding assigned `helper = wraps(func)(helper__undecorated)` in
        # the body (Lib/contextlib.py's `asynccontextmanager` helper).
        # A decorator-factory application `D(args)(nested)` derives a
        # closure name by the decorator contract; any other derivation
        # (`x = len(inner)`) derives nothing.
        if _fn is None:
            return False
        if _fn_def_returns_closure(_fn):
            return True
        if getattr(_fn, 'is_generator', False) or getattr(_fn, 'is_async', False):
            return False
        if getattr(_fn, 'comptime_params', None):
            return False
        if getattr(_fn, 'decorators', None):
            return False
        _derived = set()
        for _n in gimple_exprtypes._walk_ast(_fn.body):
            if isinstance(_n, gimple_ctypes.FunctionDef) and _n is not _fn:
                _derived.add(_as_str(_n.name))
        for _n in gimple_exprtypes._walk_own_body(_fn.body):
            if (isinstance(_n, AssignStmt) and isinstance(_n.target, IdentExpr)):
                # The desugared application arrives cast-wrapped
                # (`helper = (word)wraps(func)(helper__undecorated)`):
                # unwrap casts before the shape test.
                _v2 = _n.value
                for _ in range(4):
                    if isinstance(_v2, gimple_ctypes.CastExpr):
                        _v2 = getattr(_v2, 'value', None)
                    else:
                        break
                if isinstance(_v2, CallExpr) and isinstance(_v2.func, CallExpr):
                    for _a in (_v2.args or []):
                        if isinstance(_a, IdentExpr) and _as_str(_a.name) in _derived:
                            _derived.add(_as_str(_n.target.name))
                            break
        _rets = []
        for _n in gimple_exprtypes._walk_own_body(_fn.body):
            if isinstance(_n, gimple_ctypes.ReturnStmt):
                _rets.append(_n)
        if not _rets:
            return False
        for _r in _rets:
            _v = _r.value
            if isinstance(_v, gimple_ctypes.LambdaExpr):
                continue
            if isinstance(_v, IdentExpr) and _as_str(_v.name) in _derived:
                continue
            return False
        return True

    def _deco_proven(_d) -> bool:
        if isinstance(_d, CallExpr) and isinstance(_d.func, IdentExpr):
            _sn = _as_str(_d.func.name)
            return _sn in struct_names and (_sn, '__call__') in methods
        if isinstance(_d, IdentExpr):
            _fn = fn_by_name.get(_as_str(_d.name))
            return _fn is not None and _factory_returns_closure(_fn)
        return False

    def _value_shape(_v):
        # 'proven' / 'alias:<name>' / 'bad'
        # Decorator applications reach this builder cast-wrapped
        # (`managed = (word)asynccontextmanager(managed__undecorated)`):
        # unwrap casts before the shape test (bounded).
        for _ in range(4):
            if isinstance(_v, gimple_ctypes.CastExpr):
                _v = getattr(_v, 'value', None)
            else:
                break
        if isinstance(_v, LambdaExpr):
            return 'proven'
        if isinstance(_v, CallExpr) and isinstance(_v.func, IdentExpr):
            _fn = fn_by_name.get(_as_str(_v.func.name))
            if _fn is not None and _factory_returns_closure(_fn):
                return 'proven'
            return 'bad'
        if (isinstance(_v, CallExpr) and isinstance(_v.func, CallExpr)
                and isinstance(_v.func.func, IdentExpr)):
            # A decorator application `Dec()(foo)` reaching this builder
            # already desugared (`foo__undecorated` + this assignment):
            # the outer call goes through the fresh instance's `__call__`,
            # proven when that method is closure-returning.
            _sn = _as_str(_v.func.func.name)
            if _sn in struct_names and (_sn, '__call__') in methods:
                return 'proven'
            return 'bad'
        if isinstance(_v, IdentExpr):
            return 'alias:' + _as_str(_v.name)
        return 'bad'

    _bindings = {}
    _alias_of = {}
    _poisoned = set()
    for _s in stmts:
        if isinstance(_s, FunctionDef):
            _nm = _as_str(_s.name)
            _decos = getattr(_s, 'decorators', None) or []
            _ok = bool(_decos)
            for _d in _decos:
                if not _deco_proven(_d):
                    _ok = False
            _bindings.setdefault(_nm, []).append(_ok)
            if not _ok:
                _poisoned.add(_nm)
        elif isinstance(_s, AssignStmt) and isinstance(_s.target, IdentExpr):
            _nm = _as_str(_s.target.name)
            _shape = _value_shape(_s.value)
            if _shape == 'proven':
                _bindings.setdefault(_nm, []).append(True)
            elif _shape.startswith('alias:'):
                _bindings.setdefault(_nm, []).append(True)
                _alias_of[_nm] = _shape[6:]
            else:
                _bindings.setdefault(_nm, []).append(False)
                _poisoned.add(_nm)
        elif isinstance(_s, VarDecl) and _s.value is not None:
            _nm = _as_str(_s.name)
            _shape = _value_shape(_s.value)
            if _shape == 'proven':
                _bindings.setdefault(_nm, []).append(True)
            elif _shape.startswith('alias:'):
                _bindings.setdefault(_nm, []).append(True)
                _alias_of[_nm] = _shape[6:]
            else:
                _bindings.setdefault(_nm, []).append(False)
                _poisoned.add(_nm)
        elif isinstance(_s, (ImportStmt, FromImportStmt)):
            for _bn in bound_name_set([_s]):
                _poisoned.add(_as_str(_bn))
    for _n in gimple_exprtypes._walk_ast(stmts):
        if isinstance(_n, GlobalStmt):
            for _gn in (getattr(_n, 'names', None) or []):
                _poisoned.add(_as_str(_gn))
    out = set()
    for _nm in _bindings:
        if _nm in _poisoned or _nm in struct_names:
            continue
        if all(_bindings[_nm]):
            out.add(_nm)
    # Alias propagation: `h = g` proven only once `g` itself is proven
    # (and stays unproven when `g` is poisoned or unknown).
    _changed = True
    while _changed:
        _changed = False
        for _nm in list(out):
            _tgt = _alias_of.get(_nm)
            if _tgt is not None and _tgt not in out:
                out.discard(_nm)
                _changed = True
        for _nm in _alias_of:
            if _nm not in out and _nm not in _poisoned and _nm in _bindings \
                    and all(_bindings[_nm]) and _alias_of[_nm] in out \
                    and _nm not in struct_names:
                out.add(_nm)
                _changed = True
    return out

# Annotation spellings treated as a string field.
_STR_ANN_SPELLINGS = ('str', 'char *')

def _build_str_field_table(stmts: list, structs: dict) -> dict:
    """`{struct name: {field names proven string-typed}}` for the structs in
    `structs` (the `_build_analysis_structs` table: uniquely named, no base,
    no `__new__`). A field is proven iff it is declared `str`/`char *` in the
    struct's field list or stored at least once, EVERY `self.<field>` store
    in EVERY method of the StructDef (decorated/async/generator methods
    included -- the full `s.methods` list is scanned, not the analysable
    subset) is provably string against that method's `str` parameters or is
    itself annotated `str`/`char *`, and no method augments the field or
    calls `setattr`. Anything else declines: a member `encode()` credit
    frees the encode result in the caller, which is a use-after-free if the
    field can hold bytes (whose encode lowering returns the receiver)."""
    out = {}
    if not structs:
        return out
    for s in stmts:
        if not isinstance(s, StructDef):
            continue
        sn = _as_str(s.name)
        if sn not in structs:
            continue
        stores_ok: dict[str, bool] = {}
        stores_n: dict[str, int] = {}
        poisoned = set()
        declared: set = set()
        for _fd in (s.fields or []):
            if isinstance(_fd, VarDecl) and _fd.type_ann in _STR_ANN_SPELLINGS:
                declared.add(_as_str(_fd.name))
        setattr_seen = False
        for _m0 in (s.methods or []):
            _mm = _as_funcdef_node(_m0)
            _mstr = set()
            for _pnn, _paa in (_mm.params or []):
                if _paa in _STR_ANN_SPELLINGS:
                    _mstr.add(_as_str(_pnn).lstrip('*'))
            for _st in gimple_exprtypes._walk_ast(_mm.body):
                if isinstance(_st, AssignStmt) and isinstance(_st.target, MemberExpr) \
                        and isinstance(_st.target.obj, IdentExpr) \
                        and _as_str(_st.target.obj.name) == 'self':
                    _fld = _as_str(_st.target.member)
                    _prov = _st.type_ann in _STR_ANN_SPELLINGS or ownership_destruct._provably_str_expr(
                        _st.value, _mstr)
                    _prev_ok = True
                    if _fld in stores_ok:
                        _prev_ok = bool(stores_ok[_fld])
                    stores_ok[_fld] = _prev_ok and bool(_prov)
                    _prev_n = 0
                    if _fld in stores_n:
                        _prev_n = int(stores_n[_fld])
                    stores_n[_fld] = _prev_n + 1
                elif isinstance(_st, AugAssignStmt) and isinstance(_st.target, MemberExpr) \
                        and isinstance(_st.target.obj, IdentExpr) \
                        and _as_str(_st.target.obj.name) == 'self':
                    poisoned.add(_as_str(_st.target.member))
                elif isinstance(_st, CallExpr) and isinstance(_st.func, IdentExpr) \
                        and _as_str(_st.func.name) == 'setattr':
                    setattr_seen = True
        proven = set()
        for _fld2 in stores_ok:
            if _fld2 in poisoned or setattr_seen:
                continue
            if stores_ok[_fld2] and stores_n[_fld2] > 0:
                proven.add(_fld2)
        for _fld3 in declared:
            if _fld3 in poisoned or setattr_seen:
                continue
            if _fld3 not in stores_ok or stores_ok[_fld3]:
                proven.add(_fld3)
        out[sn] = proven
    return out


def _build_fresh_returning(funcs: dict, structs: dict = None, str_fields: dict = None) -> set:
    """Names in the analysis table whose every call provably returns a
    brand-new container (ownership_destruct.analyze_returns_fresh). A failure
    inside the analysis drops the name: an optional optimisation must never
    fail a build, and "not proven" is the conservative answer."""
    out = set()
    # One verdict cache for the whole pass: `funcs`/`structs` do not change in it.
    proved: dict = {}
    for name in funcs:
        try:
            if ownership_destruct.analyze_returns_fresh(funcs[name], funcs, {}, structs, str_fields, proved):
                out.add(name)
        except Exception:
            pass
    return out

def _build_fresh_closure_returning(funcs: dict) -> set:
    """Names in the analysis table whose every call provably returns a brand-
    new CAPTURING closure (ownership_destruct.returns_fresh_closure) — a value
    the caller can own and free with its environment and the `{mut}` boxes it
    holds (mojo_closure_free). The escaping counterpart of `_build_fresh_
    returning` (a fresh container). Same fail-open-to-"not proven" contract: a
    failure inside the analysis drops the name, which keeps today's leak and
    never a use-after-free."""
    out = set()
    for name in funcs:
        try:
            if ownership_destruct.returns_fresh_closure(funcs[name]):
                out.add(name)
        except Exception:
            pass
    return out

def _compute_owned_free_candidates(fn, funcs: dict = None, structs: dict = None) -> set:
    """Returns the set of local names in `fn` safe to `mojo_*_free` at
    every return/fallthrough point, or an empty set if `fn` isn't eligible
    at all (see `_is_free_eligible_function`) or the analysis found none.
    `funcs` is the module's `_build_analysis_funcs` table (free functions
    a call can be proven to reach); an absent name is an unresolved call,
    which is the analysis' conservative default. Struct methods are not
    resolved here (`{}` methods table) — a real widening for later."""
    if not _is_free_eligible_function(fn):
        return set()
    try:
        return ownership_destruct.analyze_function(fn, funcs or {}, {}, structs)
    except Exception:
        # This is an OPTIONAL memory-usage improvement, not a correctness
        # requirement of compiling the program at all — a bug in the
        # (still-new) analysis must never fail a build. Silently skip
        # freeing anything for this function instead (today's pre-existing
        # leak, unchanged) rather than raise through gen_func.
        return set()

def _compute_str_accumulators(fn) -> set:
    """The owned string accumulators of `fn` (ownership_destruct.analyze_str_
    accumulators: a string local built up by `x = x + e` whose previous value
    the reassignment may free), or an empty set if `fn` is not eligible. Same
    fail-open contract as its siblings: an analysis error keeps today's leak
    and never a free."""
    if not _is_free_eligible_function(fn):
        return set()
    try:
        return ownership_destruct.analyze_str_accumulators(fn)
    except Exception:
        return set()

def _compute_exc_free_names(fn) -> set:
    """The handler-bound names of `fn` whose exception object may be freed at
    the handler's fall-through exit (ownership_destruct.analyze_exc_bindings),
    or an empty set if `fn` is not eligible. Same fail-open contract as its
    siblings: an analysis error keeps today's leak and never a free."""
    if not _is_free_eligible_function(fn):
        return set()
    try:
        return ownership_destruct.analyze_exc_bindings(fn)
    except Exception:
        return set()

def _compute_exc_free_bare(fn) -> list:
    """The `exc_handler_key`s of `fn`'s nameless handlers (bare `except:` / typed with
    no `as`) whose exception object may be freed at fall-through
    (ownership_destruct.analyze_bare_exc_handlers), or an empty list if `fn`
    is not eligible. Same fail-open contract as its siblings."""
    if not _is_free_eligible_function(fn):
        return []
    try:
        return ownership_destruct.analyze_bare_exc_handlers(fn)
    except Exception:
        return []

def _compute_scoped_free_candidates(fn, whole: set, funcs: dict = None, structs: dict = None) -> set:
    """The locals of `fn` that are owned by a LOOP BODY rather than the whole
    function (ownership_destruct.analyze_scoped_locals), or an empty set if
    `fn` is not eligible or the analysis found none. `whole` is
    `_compute_owned_free_candidates(fn)`, excluded so no name is owned at two
    levels. Same fail-open-to-"free nothing" contract as its sibling: a bug in
    this optional analysis must never fail a build."""
    if not _is_free_eligible_function(fn):
        return set()
    try:
        return ownership_destruct.analyze_scoped_locals(fn, funcs or {}, {}, whole, structs)
    except Exception:
        return set()

# The annotation vocabulary's two spellings of the integer type. NOT a C type
# tuple: `_TYPE_MAP` maps only `Int` to `int64_t`, so `type_map_get('int')`
# answers '' — the question here is which annotation text was written, not
# what C type it lowers to.
_INT_KEY_ANNOTATIONS = ('Int', 'int')


def _is_int_keyed_dict_annotation(ann) -> bool:
    """`ann` is `Dict[Int, V]`/`dict[int, V]` (an integer key type)."""
    if not isinstance(ann, str):
        return False
    s = ann.strip()
    if not (s.startswith('Dict[') or s.startswith('dict[')):
        return False
    parts = gimple_ctypes._split_top_level_commas(s.split('[', 1)[1].rstrip(']').strip())
    return len(parts) >= 2 and parts[0].strip() in _INT_KEY_ANNOTATIONS

_IDENT_TOKEN_RE = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')

def _bound_names_in(x, out: set) -> None:
    """Every identifier in a binding target: a str (`k`, `(a, b)`), an
    IdentExpr, or a tuple/list of those."""
    if isinstance(x, str):
        for m in _IDENT_TOKEN_RE.findall(x):
            out.add(m)
    elif isinstance(x, IdentExpr):
        out.add(x.name)
    elif isinstance(x, (list, tuple)):
        for e in x:
            _bound_names_in(e, out)
    elif hasattr(x, 'elements'):
        _bound_names_in(x.elements, out)

def _int_dict_scan(node, ok: set, other: set) -> None:
    """Every node under `node` through `_walk_ast`, not a recursion over
    `node.__dict__.values()`: the compiled compiler has no instance
    `__dict__`, so there the scan saw the function node alone and no local
    was ever int-keyed (`_generator_fns: dict[int, FunctionDef]` iterated its
    keys as strings)."""
    for _n in gimple_exprtypes._walk_ast(node):
        _int_dict_note(_n, ok, other)


def _int_dict_note(node, ok: set, other: set) -> None:
    """`_int_dict_scan`'s per-node half: what ONE node binds."""
    if isinstance(node, VarDecl):
        if ',' not in node.name and _is_int_keyed_dict_annotation(node.type_ann):
            ok.add(node.name)
        else:
            _bound_names_in(node.name, other)
    elif isinstance(node, AssignStmt):
        if isinstance(node.target, IdentExpr) and _is_int_keyed_dict_annotation(node.type_ann):
            ok.add(node.target.name)
        else:
            _bound_names_in(node.target, other)
    elif isinstance(node, MultiAssignStmt):
        _bound_names_in(node.targets, other)
    elif isinstance(node, ForStmt):
        _bound_names_in(node.target, other)
    elif isinstance(node, WalrusExpr):
        other.add(node.name)
    elif isinstance(node, BinaryOp) and getattr(node, 'op', None) == ':=' and isinstance(node.left, IdentExpr):
        other.add(node.left.name)
    elif isinstance(node, (GlobalStmt, NonlocalStmt)):
        _bound_names_in(node.names, other)
    elif isinstance(node, FunctionDef):
        for pn, pt in node.params:
            if _is_int_keyed_dict_annotation(pt):
                ok.add(pn)
            else:
                other.add(pn)
    elif isinstance(node, Comprehension):
        for g in node.generators:
            _bound_names_in(g, other)
    elif hasattr(node, 'alias') and not isinstance(node, (ImportStmt, FromImportStmt)):
        _bound_names_in(node.alias, other)
    elif hasattr(node, 'handlers'):
        for h in node.handlers:
            _bound_names_in(h.name, other)

def _compute_int_keyed_dicts(fn) -> set:
    """The locals/params of `fn` that are provably `Dict[Int, V]`: every place
    the name is bound in the function (nested scopes included) is an annotated
    `Dict[Int, V]` declaration or parameter. A dict iterated through such a
    name hands its keys back as integers; any name this cannot vouch for keeps
    the string keys it has always had. A failure answers "none"."""
    try:
        ok, other = set(), set()
        _int_dict_scan(fn, ok, other)
        return ok - other
    except Exception:
        return set()

def _key_views_ok(body, name: str) -> bool:
    """A dict/set local may be freed without dangling a key it handed out (see
    ownership_destruct.key_views_consumed). A failure inside the check answers False."""
    try:
        return ownership_destruct.key_views_consumed(body, name)
    except Exception:
        return False

def _compute_closure_candidates(fn) -> set:
    """The locals of `fn` bound to a CAPTURING LAMBDA that this function alone
    can free (ownership_destruct.lambda_value_owned).

    Deliberately NOT routed through `_is_free_eligible_function`, which
    refuses any function containing a `lambda` — the rule it guards is about
    CONTAINERS, and inside a closure the receiver rules that make `d[k]`,
    `d.x`, `d[a:b]` and `for x in d` safe are not safe (that lifting is a
    separate piece of work, and this rule asks nothing about containers). Same
    fail-open-to-"free nothing" contract as its siblings: a bug in this optional
    analysis must never fail a build."""
    if getattr(fn, 'is_async', False) or getattr(fn, 'is_generator', False):
        return set()
    try:
        in_loop = _lambda_names_in_loop_bodies(fn)
        return {nm for nm in _lambda_bindings(fn)
                if nm not in in_loop and _lambda_owned(fn.body, nm)}
    except Exception:
        return set()

def _lambda_names_in_loop_bodies(fn) -> set:
    """The names bound to a lambda by a DIRECT child statement of a loop body.
    Those are owned by the BODY, not the function: a declaration inside a loop
    is simply not there on the path that reaches the function's fallthrough
    before the first iteration, so the function-level free would run on an
    uninitialised pointer. `_compute_scoped_closure_candidates` credits them
    instead, and the two are disjoint by construction."""
    out = set()
    bodies = []
    ownership_destruct._collect_loop_bodies(fn.body, bodies)
    for body in bodies:
        for st in body:
            if isinstance(getattr(st, 'value', None), LambdaExpr):
                nm = ownership_destruct._decl_name(st)
                if nm != '':
                    out.add(nm)
    return out

def _compute_scoped_closure_candidates(fn, whole: set) -> set:
    """`fn`'s lambda locals owned by a LOOP BODY rather than the whole function,
    on `analyze_scoped_locals`' terms (one direct-child declaration per body,
    no `else:`, mentioned nowhere outside). The two ownership levels are
    mutually exclusive by `whole`, so a name is freed at exactly one."""
    if getattr(fn, 'is_async', False) or getattr(fn, 'is_generator', False):
        return set()
    try:
        out = set()
        bodies = []
        ownership_destruct._collect_loop_bodies(fn.body, bodies)
        for nm in sorted(_lambda_bindings(fn)):
            if nm in whole:
                continue
            if not _lambda_owned(fn.body, nm):
                continue
            decls = 0
            region = 0
            ok = True
            for body in bodies:
                first = -1
                in_body = 0
                for idx in range(len(body)):
                    if (ownership_destruct._decl_name(body[idx]) == nm
                            and isinstance(getattr(body[idx], 'value', None), LambdaExpr)):
                        in_body += 1
                        if first < 0:
                            first = idx
                if in_body > 1:
                    ok = False
                if first >= 0:
                    decls += 1
                    for j in range(first, len(body)):
                        region += ownership_destruct._count_name(body[j], nm)
            if ok and decls >= 1 and _lambda_binding_count(fn, nm) == decls \
                    and ownership_destruct._count_name(fn.body, nm) == region:
                out.add(nm)
        return out
    except Exception:
        return set()

def _is_fresh_closure_binding(stmt, fresh_closure_returning) -> bool:
    """True iff `stmt` is a `var x = f(...)`/`x = f(...)` whose callee `f` is
    proven to return a fresh closure (`fresh_closure_returning`) — the shape a
    caller owns with `mojo_closure_free`. A shadowed name (a local of this
    function named `f`) is not the module callee, so it is not a binding."""
    val = getattr(stmt, 'value', None)
    if val is None or not isinstance(val, CallExpr):
        return False
    if not isinstance(val.func, IdentExpr):
        return False
    return _as_str(val.func.name) in fresh_closure_returning

def _compute_scoped_fresh_closure_candidates(fn, fresh_closure_returning) -> set:
    """The locals of `fn` bound to a call that provably returns a fresh
    closure, owned by a LOOP BODY (declared directly in it and only called,
    `ownership_destruct.call_value_owned`), so the caller owns the value and
    frees it with `mojo_closure_free` at the body's exit. The escaping
    counterpart of `_compute_scoped_closure_candidates` (a local lambda). Same
    fail-open-to-"free nothing" contract: a bug in this optional analysis must
    never fail a build, and "not proven" keeps today's leak, never a use-after-
    free. An empty `fresh_closure_returning` (no such callee in the module) is
    the common case and costs one set lookup."""
    if getattr(fn, 'is_async', False) or getattr(fn, 'is_generator', False):
        return set()
    if not fresh_closure_returning:
        return set()
    try:
        out = set()
        bodies = []
        ownership_destruct._collect_loop_bodies(fn.body, bodies)
        for body in bodies:
            for st in body:
                nm = ownership_destruct._decl_name(st)
                if nm == '':
                    continue
                if not _is_fresh_closure_binding(st, fresh_closure_returning):
                    continue
                if not ownership_destruct.call_value_owned(fn.body, nm):
                    continue
                out.add(nm)
        return out
    except Exception:
        return set()

def _lambda_bindings(fn) -> set:
    """Every name `fn` binds to a `lambda` expression, however deeply — the
    whole-program node walk `exprtypes._walk_ast` already provides, not a
    second generic walker."""
    names = set()
    for n in gimple_exprtypes._walk_ast(fn.body):
        if isinstance(n, VarDecl) and isinstance(n.value, LambdaExpr):
            names.add(ownership_destruct._as_str(n.name))
        elif (isinstance(n, AssignStmt) and isinstance(n.target, IdentExpr)
                and isinstance(n.value, LambdaExpr)):
            names.add(ownership_destruct._as_str(n.target.name))
    return names

def _lambda_binding_count(fn, name: str) -> int:
    """How many statements in `fn` bind `name` to a lambda, whole function."""
    n = 0
    for x in gimple_exprtypes._walk_ast(fn.body):
        if isinstance(x, VarDecl) and isinstance(x.value, LambdaExpr) \
                and ownership_destruct._as_str(x.name) == name:
            n += 1
        elif (isinstance(x, AssignStmt) and isinstance(x.target, IdentExpr)
                and isinstance(x.value, LambdaExpr)
                and ownership_destruct._as_str(x.target.name) == name):
            n += 1
    return n

def _lambda_owned(body, name: str) -> bool:
    """A capturing-lambda local may be freed with its environment only if the
    only mention of it after the binding is the call it is written for (see
    ownership_destruct.lambda_value_owned). A failure inside the check answers
    False, so an unanalysable body keeps the value alive."""
    try:
        return ownership_destruct.lambda_value_owned(body, name)
    except Exception:
        return False


def _call_value_owned(body, name: str) -> bool:
    """A local bound to the return value of a fresh-closure-returning call may
    be freed at its end-of-scope only if the binding is a CallExpr whose callee
    is such a fn, and the name is neither read nor written again afterwards
    (see ownership_destruct.call_value_owned). A failure inside the check
    answers False, so an unanalysable body keeps the value alive."""
    try:
        return ownership_destruct.call_value_owned(body, name)
    except Exception:
        return False


def _own_body_nodes(body) -> list:
    """Every AST node that belongs to `body` itself. The walk enters all of a
    nested `def`'s fields EXCEPT its statement body: that def is yielded (it is
    a closure this body creates), but the statements inside it belong to the
    def's own body, which `_body_closures_owned` asks about on its own. Lambda
    bodies are entered, since a lambda inside a lambda is this body's too."""
    out = []
    stack = [body]
    while stack:
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(node)
            continue
        if not ownership_destruct._is_node(node):
            continue
        out.append(node)
        for f in dataclasses.fields(node):
            if isinstance(node, FunctionDef) and f.name == 'body':
                continue
            stack.append(getattr(node, f.name))
    return out

def _body_closures_owned(body) -> bool:
    """True iff every closure CREATED BY `body` itself cannot outlive the call
    that runs `body`: each lambda `body` builds is an owned binding
    (`lambda_value_owned`, asked of `body`), no lambda `body` builds is a bare
    value, and each nested `def` `body` holds is owned by `body`
    (`nested_def_env_owned`), with the same rule applied to that def's own body.
    A closure is judged by the body it is lowered in, so a lambda inside an
    owned nested `def` is not a reason to refuse `body`. A def that is
    returned, stored, or sits inside an if/loop/try is not owned, and refuses.
    Sound for a `{mut}` box of the outermost body: a closure inside an owned
    closure dies when that closure's call returns, which is when the outer call
    returns at the latest."""
    nodes = _own_body_nodes(body)
    bound_ids = set()
    bound_names = []
    for n in nodes:
        if isinstance(n, (VarDecl, AssignStmt)) and isinstance(n.value, LambdaExpr):
            bound_ids.add(id(n.value))
            if isinstance(n, VarDecl):
                bound_names.append(ownership_destruct._as_str(n.name))
            elif isinstance(n.target, IdentExpr):
                bound_names.append(ownership_destruct._as_str(n.target.name))
            else:
                return False        # `obj.f = lambda`: a stored value, not a local
    for n in nodes:
        if isinstance(n, LambdaExpr) and id(n) not in bound_ids:
            # An unbound lambda may be passed on and kept; be conservative.
            return False
    for nm in bound_names:
        if not _lambda_owned(body, nm):
            return False
    for n in nodes:
        if isinstance(n, FunctionDef):
            if not ownership_destruct.nested_def_env_owned(body, _as_str(n.name)):
                return False
            if not _body_closures_owned(n.body):
                return False
    return True

def _no_closure_escapes(fn) -> bool:
    """True iff no closure created in `fn` can outlive the call, i.e. every
    lambda binding is owned (`lambda_value_owned`) and every nested `def`'s
    environment is owned (`nested_def_env_owned`). When True, a function's
    `{mut}`-captured locals' heap boxes (whose lifetime is the CLOSURE's)
    may be freed at the function's exit, since no closure survives to
    dereference them. Fail-closed: any unanalysable or escaping closure
    keeps the boxes alive (today's leak, never a use-after-free)."""
    if getattr(fn, 'is_async', False) or getattr(fn, 'is_generator', False):
        return False
    try:
        # A name bound to a lambda twice anywhere in `fn` (in two bodies, say)
        # is two values with independent lifetimes; refuse rather than reason
        # about which binding a mention refers to.
        for nm in _lambda_bindings(fn):
            if _lambda_binding_count(fn, nm) != 1:
                return False
        return _body_closures_owned(fn.body)
    except Exception:
        return False

def _list_elements_ok(body, name: str) -> bool:
    """A list local that owns its own string elements (a `split()` result) may
    be freed WITH them only if no element of it is ever named — see
    ownership_destruct.list_elements_owned. A failure inside the check answers
    False, so an unanalysable body keeps the plain `mojo_list_free`."""
    try:
        return ownership_destruct.list_elements_owned(body, name)
    except Exception:
        return False

def _string_uses_ok(body, name: str) -> bool:
    """Every method call on `name` in `body` has its result consumed at once
    (ownership_destruct.receiver_results_consumed), so a string local cannot be
    aliased through one. A failure inside the check answers False."""
    try:
        return ownership_destruct.receiver_results_consumed(body, name, False)
    except Exception:
        return False

def _is_ctor_display(node) -> bool:
    """`node` is a container constructor (`[..]`, `{..}`, `dict()`/`list()`/
    `set()`): a value that is a brand-new container by construction, as
    opposed to a call/slice/`+` that only MAY be one."""
    return ownership_destruct._is_constructor_expr(node)

def _scope_decl_name(stmt) -> str:
    """The local a plain single-target `var x = ...`/`x = ...` statement
    binds, '' for any other statement (ownership_destruct._decl_name)."""
    return ownership_destruct._decl_name(stmt)

def _empty_ctor_ctype(node) -> str | None:
    """`node` (an AssignStmt/VarDecl's `.value`) is an EMPTY container
    constructor -> its ctype ('MojoDict *'/'MojoList *'/'MojoSet *'), else
    None. Covers the same four shapes `ownership_destruct._is_constructor_
    expr` recognizes, narrowed to the empty case (see banner above)."""
    if isinstance(node, DictExpr):
        return 'MojoDict *' if not node.pairs else None
    if isinstance(node, ListExpr):
        return 'MojoList *' if not node.elements else None
    if isinstance(node, SetExpr):
        return 'MojoSet *' if not node.elements else None
    if (isinstance(node, CallExpr) and isinstance(node.func, IdentExpr)
            and not node.args and len(node.kwargs or []) == 0):
        return {'dict': 'MojoDict *', 'list': 'MojoList *', 'set': 'MojoSet *'}.get(node.func.name)
    if (isinstance(node, CallExpr) and isinstance(node.func, SubscriptExpr)
            and isinstance(node.func.obj, IdentExpr)
            and not node.args and len(node.kwargs or []) == 0):
        return {'Dict': 'MojoDict *', 'List': 'MojoList *', 'Set': 'MojoSet *'}.get(node.func.obj.name)
    return None


# ---------------------------------------------------------------------------
# Dependencies extracted with the shared API (originally gimple_gen_infra.py)
# ---------------------------------------------------------------------------

# --- dependency _FC_SEP (from gimple_gen_infra.py) ---
_FC_SEP = '\x1f'

# --- dependency _POINTER_CTOR_NAMES (from gimple_gen_infra.py) ---
_POINTER_CTOR_NAMES = frozenset({'UnsafePointer', 'OwnedPointer', 'ArcPointer', 'Pointer'})


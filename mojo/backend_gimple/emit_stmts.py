# Moved from gimple_gen_stmts.py - gimple C/GIMPLE backend (mojo/backend_gimple).
# Shared analysis lives in mojo/middle/*; this file is emission.
"""Statement lowering for the GIMPLE backend.

Function-extraction architecture: former GimpleGen methods as module-level
functions taking `gen` first; delegates remain on the class; cross-module
references are qualified (single-emission closure rule).
"""
from __future__ import annotations

from fire_compiler import _ann_absent
import os
import re

from fire_compiler import (
    IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral,
    EllipsisLiteral, NoneLiteral,
    IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr,
    SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr,
    ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension, Generator,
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
    _as_str, _as_set, _pair_key,
)
import regex_compile
import ownership_destruct
import mlir
# Direct imports of fire_compiler's target helpers (not `gimple_ctypes.X`): the
# re-export is invisible to the self-hosted call lowering while this module is
# inside the compiler's own import cycle, and the call became a weak
# "unavailable in compiled mode" stub returning 0.
from fire_compiler import (for_target_is_tuple, for_target_single_name,
                           for_target_names, for_target_tree, target_slots)
import mojo.middle.types as gimple_ctypes
# Top-level, not function-local: the match lowering below reads
# `formal_model.match_pattern_kind` etc. through this alias, and in the
# compiled self-host closure a function-local `from formal import
# diagnostics` binds a module object that does not carry the classifier
# (`compile_to_gimple failed: match_pattern_kind`, gate-ab-native class
# D) -- the same qualified top-level pattern every other cross-module
# call in this tier uses. `formal.diagnostics` imports nothing at module
# level (its fire_compiler read is lazy), so this is not the circular
# import the old function-local form was defending against; that cycle
# was with `formal.model`, which diagnostics was extracted to avoid.
from formal import diagnostics as formal_model
from mojo.middle.types import _var_put
from mojo.middle.types import _elem_name, _elem_put, _var_spelling
import mojo.ir.build as build
import mojo.middle.solvers as gimple_solvers
import mojo.middle.comptime as comptime_eval


def _lower_stmt_arg(gen, a):
    # `ggc._box_escaping_dict_slot_read`, not a module-level
    # `from ...emit_calls import ...`: emit_calls imports gimple_codegen, which
    # imports THIS module, so a top-level import from it makes
    # `import mojo.backend_gimple.emit_calls` fail outright ("cannot import name
    # ... from partially initialized module ... most likely due to a circular
    # import") -- the backend entry-point probe in test_suite.py is the thing
    # that catches it. The module alias `ggc` (below) is bound by the time any
    # function here RUNS, and every other emit_calls helper in this file is
    # already reached the same way.
    t, v = gen.lower_expr(a)
    return ggc._box_escaping_dict_slot_read(gen, a, t, v)
import mojo.middle.exprtypes as gimple_exprtypes
import mojo.middle.funcs_shared as funcs_shared
import mojo.middle.module_shared as msh
import mojo.middle.itcursor as itc
import gimple_codegen
import mojo.backend_gimple.emit_methods as gmp
import mojo.backend_gimple.emit_calls as ggc
import mojo.backend_gimple.emit_infra as ginf

# Re-export shared helpers from mojo.middle.stmts_shared via explicit imports.
# (Was globals().update(dir(_shared)); self-hosted globals() is a
# weak stub returning NULL — see runtime/fire_runtime.c _globals.)
from mojo.middle.stmts_shared import *  # noqa: F401,F403
from mojo.middle.stmts_shared import _note_rtobj_binding
from mojo.middle.stmts_shared import (
    _annotation_container_elem_type, _annotation_dict_nested_val_type, _annotation_dict_val_type, _as_str, _assign_target, _collect_isinstance_narrowings, _handler_bind_name,
    _handler_exc_name, _is_except_as_member_target, _is_genexp, _isinstance_narrow_struct, _iter_ast, _narrow_key_for_expr,
    _note_dict_read_src, _note_dict_rebind, _pair_key, _seed_genexp_list_narrowing, _with_item_alias_name
)
from mojo.middle.types import _is_empty_container_literal, _is_scalar_return_ann
from mojo.middle.infra_infer import _rebound_to_other_container
from mojo.middle.calls_shared import _is_pointer_ctype
from mojo.middle.calls_shared import FRAME_SETTABLE_IDS
from mojo.middle.calls_shared import _py_box_expr
from mojo.middle.calls_shared import _struct_operator_receiver, _STRUCT_OP_DUNDER
# `ZipLongestFillRefusal` and nothing else from there: the class has to be the
# SAME object `emit_loops.py` raises and this module's `zip_longest` arm
# re-raises, and `emit_loops` cannot be imported here (it goes through
# `gimple_codegen`, which imports this module). See the class's own docstring
# for why the two arms treat it differently from a plain `ValueError`.
from mojo.middle.loops_shared import (ZipLongestFillRefusal, desugar_loop_else,
                                     _emit_starred_slot_list,
                                     starred_slot_index, starred_slot_name,
                                     template_items)

_ENUM_BASES = {'Enum', 'IntEnum', 'StrEnum', 'Flag', 'IntFlag', 'ReprEnum'}


def _list_store_decision(gen, vtype: str, elem: str, vname: str = '') -> tuple:
    """`(suffix, kind_byte)` for a slot write of a VALUE whose lowered C
    type is `vtype` (the temp `vname`), into a list that records `elem`
    as its element type. `kind_byte` is the kinds-alphabet byte the
    chosen setter stamps for this value ('i'/'d'/'p'/'b'/'s'/'l'), or ''
    when only the runtime can see it (a may-be-box word, an opaque
    `void *`): `_note_list_store_kinds` compares it against the element
    type's byte to learn whether the list has become kind-mixed.

    The setter is chosen from the VALUE, never from `elem` (kept in the
    signature for the callers that pass it): a slot's kind byte must
    describe what the slot now HOLDS, and each typed setter stamps its
    own kind. Choosing from the list's element type was the bug —
    `a = [1, 2, 3]; a[0] = "y"` emitted `mojo_list_set_int`, so the
    string's bits landed under kind 'i' and printed as a decimal
    address; `a[0] = 2.5` truncated the double to 2; `5` into a double
    list became a `5.0` slot; `"y"` into a double list and `2.5` into a
    str list did not compile at all. A value whose kind is statically
    known takes its typed setter (`int`/`double`/`str` — byte-identical
    to the old emission whenever the kinds match, so the fast paths do
    not move). Everything else takes `'word'`: `mojo_list_set_word`
    stamps the kind the stored word itself carries, the same
    classification `mojo_list_append_word` applies on the append path.

    A CONTAINER or BYTES value is a pointer WORD whose kind only its
    registry knows (a list of 2-tuples is exactly that: the compiled
    compiler's `arg_pairs[i] = (ctype, value)` stores a `MojoList *`
    into a list whose tracked element type a heterogeneous literal
    promoted to `char *` — `set_str` then took the tuple's address as a
    C string, the whole-closure gcc error `passing argument 3 of
    'mojo_list_set_str' from incompatible pointer type`). `vname` covers
    the case the LOWERED type does not: a tuple expression reports
    whatever the JOINED type of its elements is (a `(str, str)` pair
    reports `char *`) while its temp is declared `MojoList *`, and the
    declaration is what the C compiler sees. So the declaration — and
    the `_actual_types` record, which is where a word var's boxed
    `char *` / raw `char` byte is written down — are consulted whenever
    they are known, not only for a word-typed value."""
    _decl = ''
    _actual = ''
    if vname:
        _decl = _as_str(_elem_name(gen.var_types.get(_as_str(vname))) or '')
        _actual = _as_str(gen._actual_types.get(_as_str(vname)) or '')
    for _t in (vtype, _decl, _actual):
        if _t and gimple_ctypes.TypeLattice.is_bytes(_t):
            return 'word', 's'
        if (_t and (gimple_ctypes.TypeLattice.is_list(_t) or gimple_ctypes.TypeLattice.is_dict(_t) or gimple_ctypes.TypeLattice.is_set(_t))):
            return 'word', 'l'
    # A string value: a `char *` by lowered, declared or actual type
    # alike, or a raw `char` byte (only string indexing produces that
    # C type, and `_cast_for_list`'s str arm turns the byte back into
    # the 1-character string it came from).
    if (gimple_ctypes.TypeLattice.is_cstr(vtype) or gimple_ctypes.TypeLattice.is_cstr(_decl) or gimple_ctypes.TypeLattice.is_cstr(_actual)
            or gimple_ctypes.TypeLattice.is_char(vtype) or gimple_ctypes.TypeLattice.is_char(_actual)):
        return 'str', 'p'
    # A bool is the 0/1 word an int is; only its `_Bool` type separates
    # them, so it takes the word path and `_cast_for_list` boxes it for
    # `mojo_list_set_word` to stamp 'b'.
    if gimple_ctypes.TypeLattice.is_bool(vtype) or gimple_ctypes.TypeLattice.is_bool(_decl) or gimple_ctypes.TypeLattice.is_bool(_actual):
        return 'word', 'b'
    if gimple_ctypes.TypeLattice.is_float(vtype) or gimple_ctypes.TypeLattice.is_float(_decl) or gimple_ctypes.TypeLattice.is_float(_actual):
        return 'double', 'd'
    if gimple_ctypes.TypeLattice.is_int(vtype) or gimple_ctypes.TypeLattice.is_int(_decl) or gimple_ctypes.TypeLattice.is_int(_actual):
        # The untyped word (`int64_t`) is an int only when nothing says
        # it may carry a box: a may-be-box word (a generator's loop
        # variable, a heterogeneous slot read) holds its kind in the
        # box, and the int cast would truncate a boxed double before
        # the store could stamp 'd'. Those take the raw word instead.
        _vn = _as_str(vname)
        if (gimple_ctypes.TypeLattice.is_word(vtype) and _vn and gen._word_may_be_box(_vn)
                and not gen._word_is_int_word(_vn)):
            return 'word', ''
        return 'int', 'i'
    # No static kind proves this value (an opaque pointer, a word of
    # unknown provenance, an empty type): the runtime decides from the
    # word itself. A CONCRETE pointer type (a struct pointer) is the
    # one exception: `_word_slot_store` classifies it 'i' (no registry
    # owns it), so its byte is known even though its setter is 'word'.
    for _t in (vtype, _decl, _actual):
        if _t and gimple_ctypes.TypeLattice.ends_in_star(_t) and not gimple_ctypes.TypeLattice.is_voidp(_t):
            return 'word', 'i'
    return 'word', ''


def _opt_elem_value(gen, vtype: str, v, elem: str) -> tuple:
    """The value to store into a list whose elements are boxed `Optional`s."""
    if gimple_ctypes.is_opt_box(elem) and vtype != elem:
        return elem, gen._coerce_to_type(vtype, elem, v)
    return vtype, v


def _list_store_suffix(gen, vtype: str, elem: str, vname: str = '') -> str:
    """The `mojo_list_set_<suf>` accessor for a slot write — see
    `_list_store_decision`, which also answers the kind byte the setter
    stamps."""
    return _list_store_decision(gen, vtype, elem, vname)[0]


def _note_list_store_kinds(gen, lst: str, elem: str, vtype: str,
                           vname: str, suf: str, field=None) -> None:
    """Record, at compile time, that the list named `lst` may now hold a
    slot whose kind differs from its recorded element type — the fact
    `_ls_list` reads to route a later subscript read through
    `mojo_list_get_boxed` (which asks the runtime kinds row) instead of
    the uniform element accessor.

    The store side of this bug was only half of it: `a[0] = 2.5` stored
    the double's bits under kind 'd' correctly, but `print(a[0])` still
    read the slot through `mojo_list_get_int_checked` — the accessor
    the list's `int64_t` element type names — and printed the bits as
    an integer. `print(a)` was right only because the uniform repr
    walkers defer to the kinds row at RUN time. A same-kind store
    (byte equal to `slot_kind_byte(elem)`, the fast paths) records
    nothing and its reads do not move; a store whose kind only the
    word carries (byte '') always records, because the runtime row it
    stamps may disagree with every static answer. `field`, when given,
    is the `(struct_name, field_name)` behind a backing-field list
    whose reads arrive by fresh member temps. The append path records
    the same fact at its own sites (`emit_methods`); this is its
    subscript-store twin, and the two must agree."""
    _name = _as_str(lst)
    if not _name:
        return
    _byte = _list_store_decision(gen, vtype, elem, vname)[1]
    if _byte and _byte == gimple_ctypes.TypeLattice.slot_kind_byte(elem):
        return
    gen._word_mark_slot_kinds(_name)
    ginf.note_field_slot_kinds(gen, _name, field)


def _is_enum_class_def(node):
    try:
        bases = getattr(node, 'bases', None) or []
        for b in bases:
            if isinstance(b, str) and b in _ENUM_BASES:
                return True
    except Exception:
        pass
    return False


def gen_stmt(gen, node):
    # Emit #line directive to track source location. Critical for debugging:
    # optimizations intermix and reorder code from different lines and files.
    # Only emit if we haven't emitted this exact (filename, line) pair before.
    node_kind = type(node).__name__
    # Python-level frames: record the line about to run in this function's frame, so
    # `f_lineno` (of this frame, or of a caller reading it through `f_back`) is the
    # statement being executed. Nothing is emitted unless the function is instrumented.
    if (gen._frame_func and hasattr(node, 'line') and node.line and node.line > 0
            and gen.current_func_name == gen._frame_func):
        gen._void_call('mojo_frame_set_line', [('int64_t', gen._cast('int64_t', f"{int(node.line)}"))])
    # Every physical line this statement emits -- its own lines, its compound
    # header's, and the lines of any synthetic lowering -- is stamped with this
    # statement's directive by `emit_infra._emit_raw`, so GCC numbers it from
    # the statement's own source line. A statement with no line (a synthetic
    # node) inherits its enclosing statement's directive. Restored on exit, so
    # a nested statement's lines are stamped with the nested line and the
    # enclosing statement's remaining lines with its own again.
    _outer_line_directive = getattr(gen, '_stmt_line_directive', None)
    if hasattr(node, 'line') and node.line and node.line > 0:
        # `_line_src_file` overrides `_current_filename` for the duration of
        # one enclosing unit (a base class's method body re-emitted as a
        # SUBCLASS method by the inheritance merge, whose nodes physically
        # belong to the base's module). Without it every such statement was
        # tagged with the subclass's filename and the base's line NUMBER —
        # e.g. Lib/weakref.py's inherited `Mapping.__eq__` reported as
        # "weakref.py:962" when weakref.py is only 574 lines long and the
        # real source is _collections_abc.py:819. A pure diagnostics defect
        # (the emitted C itself was correct). FIXED; regression test
        # `inherited_method_line_directive_names_its_own_module` in
        # test_gimple.py. (The bug report that recorded it,
        # bugs/hard/CODEGEN_function_scoped_import_rettype_and_literal_cast_
        # mismatches.md, was removed 2026-09-26 once verified; its remaining
        # live residue is bugs/hard/CODEGEN_function_scoped_import_module_not_
        # inlined.md, which is a different mechanism and does not own this.)
        # Typed field reads, not `getattr(gen, name, '')`: the compiled compiler
        # gave `getattr` with a default back as an erased word, and the
        # directive came out `#line 2 "6171866099"` (a string's address).
        filename = _as_str(gen._line_src_file)
        if not filename:
            filename = _as_str(gen._current_filename)
        gen._stmt_line_directive = (f"#line {node.line} \"{filename}\"" if filename
                                    else f"#line {node.line}")

    # Static dispatch: an explicit isinstance chain (one branch per
    # statement kind), NOT getattr(self, name)(node) on _STMT_DISPATCH.
    # getattr's dynamic indirect call compiles to a no-op when this file
    # is itself compiled into the mojoc binary, silently dropping every
    # statement body; the isinstance chain compiles to plain branch
    # checks (the same pattern _cpp_stmt uses successfully).
    if isinstance(node, gimple_ctypes.PassStmt):
        gen._gen_stmt_PassStmt(node)
    elif isinstance(node, gimple_ctypes.VarDecl):
        _lower_declaration(gen, node)
    elif isinstance(node, gimple_ctypes.AssignStmt):
        if (isinstance(node.target, IdentExpr)
                and ginf.maybe_stack_alloc_owned_ctor(
                    gen, node.target.name, node.value,
                    getattr(node, 'type_ann', None))):
            pass  # fully handled — see gimple_gen_infra.py's Phase 6 section
        else:
            gen._decl_value_node = node.value
            gen._decl_rhs_val = ''
            gen._gen_stmt_AssignStmt(node)
            if isinstance(node.target, IdentExpr):
                ginf.maybe_push_owned_local(gen, node.target.name, node.value)
            gen._decl_value_node = None
    elif isinstance(node, gimple_ctypes.AugAssignStmt):
        gen._gen_stmt_AugAssignStmt(node)
    elif isinstance(node, gimple_ctypes.MultiAssignStmt):
        gen._gen_stmt_MultiAssignStmt(node)
    elif isinstance(node, gimple_ctypes.ReturnStmt):
        gen._gen_stmt_ReturnStmt(node)
    elif isinstance(node, gimple_ctypes.IfStmt):
        gen._gen_stmt_IfStmt(node)
    elif isinstance(node, gimple_ctypes.WhileStmt):
        gen._gen_stmt_WhileStmt(node)
    elif isinstance(node, gimple_ctypes.ForStmt):
        _for_mark = len(gen._scope_live)
        gen._gen_stmt_ForStmt(node)
        ginf.emit_statement_temp_frees(gen, _for_mark)
    elif isinstance(node, gimple_ctypes.BreakStmt):
        gen._gen_stmt_BreakStmt(node)
    elif isinstance(node, gimple_ctypes.ContinueStmt):
        gen._gen_stmt_ContinueStmt(node)
    elif isinstance(node, gimple_ctypes.ExprStmt):
        gen._gen_stmt_ExprStmt(node)
    elif isinstance(node, gimple_ctypes.AssertStmt):
        gen._gen_stmt_AssertStmt(node)
    elif isinstance(node, gimple_ctypes.RaiseStmt):
        gen._gen_stmt_RaiseStmt(node)
    elif isinstance(node, gimple_ctypes.TryStmt):
        gen._gen_stmt_TryStmt(node)
    elif isinstance(node, gimple_ctypes.WithStmt):
        gen._gen_stmt_WithStmt(node)
    elif isinstance(node, gimple_ctypes.FunctionDef):
        gen._gen_stmt_FunctionDef(node)
    elif isinstance(node, gimple_ctypes.ImportStmt):
        gen._gen_stmt_ImportStmt(node)
    elif isinstance(node, gimple_ctypes.FromImportStmt):
        gen._gen_stmt_FromImportStmt(node)
    elif isinstance(node, gimple_ctypes.ComptimeIfStmt):
        gen._gen_stmt_ComptimeIfStmt(node)
    elif isinstance(node, gimple_ctypes.ComptimeForStmt):
        gen._gen_stmt_ComptimeForStmt(node)
    elif isinstance(node, gimple_ctypes.ComptimeVarStmt):
        gen._gen_stmt_ComptimeVarStmt(node)
    elif isinstance(node, gimple_ctypes.GlobalStmt):
        gen._gen_stmt_GlobalStmt(node)
    elif isinstance(node, NonlocalStmt):
        gen._gen_stmt_NonlocalStmt(node)
    elif isinstance(node, gimple_ctypes.MatchStmt):
        gen._gen_stmt_MatchStmt(node)
    elif isinstance(node, gimple_ctypes.DelStmt):
        gen._gen_stmt_DelStmt(node)
    elif isinstance(node, gimple_ctypes.StructDef):
        gen._gen_stmt_StructDef(node)
    else:
        gimple_ctypes._debug_note('unknown statement dropped', node_kind)
        build.comment(gen, f"/* TODO: {node_kind} */")

    gen._stmt_line_directive = _outer_line_directive




def _gen_stmt_PassStmt(gen, node):
    return






def _try_bind_iter_cursor(gen, name, value, is_decl=False):
    """`it = iter(<container-expr>)` — bind `it` to the container plus a
    companion int64_t cursor temp so `next(it)` advances a genuine position
    and a following `for x in it:` resumes from it (single-pass Python
    iterator semantics), rather than modelling `iter()` as a bare identity
    (which restarts every scan from element 0 and leaves `next()` with no
    real lowering at all). Mirrors gimple_cpp_core.py's `_cpp_list_iter_
    cursor` for the old cpp coroutine path; here it also covers an A3
    stack-switch generator body, whose statements go through this ordinary
    codegen. Returns True iff it claimed the assignment.

    Two container kinds, and the admission test for the second is the tree's
    own `_struct_data_field` rather than a hardcoded `Span`:
    `emit_calls._lower_subscript`'s struct-pointer arm already treats "a
    struct pointer with a `_data`/`data` field AND a `_len`" as an indexable
    buffer and reads it through `_mojo_at_<T>`. `iter()` on such a value is the
    same container viewed as a sequence, so admitting it here makes
    `next(iter(span))` agree with `span[i]` by construction instead of by a
    second list of type names. That is what `test/collections/test_span.mojo`'s
    `var it = iter(span); next(it)` needs, and it was refused for exactly the
    reason ROUND 4 (a) of
    the user-iterator next() bug (doc deleted in db724c4d6)
    records: the cursor mechanism gated on `MojoList *`, so a `Span *` — which
    IS a real sequence with a real length — got no cursor, and `next()` then
    had no receiver to dispatch on.

    The element type comes from `_elem_types`, the side-table the Span
    constructor already populates; an untracked element (a raw byte buffer) is
    int64_t, which is what every consumer assumed before.
    """
    if not (isinstance(name, str) and name and ',' not in name
            and isinstance(value, CallExpr)
            and isinstance(value.func, IdentExpr)
            and value.func.name == 'iter'
            and len(value.args) == 1 and not getattr(value, 'kwargs', None)
            and not gen._locally_binds_name('iter')
            and name not in gen._global_var_types):
        return False
    # A `var` that redeclares a bound name is a NEW binding in its own block
    # (`ginf._bind_local_decl` gives it a fresh C name); it is never a cursor
    # bound to the outer name, however the rebinding path below evolves.
    if is_decl and name in gen.var_types:
        return False
    # A name that is ALREADY declared qualifies only as the rebinding
    # `items = iter(items)` of a parameter/earlier local that holds a plain
    # container, which is the same container viewed through a fresh cursor.
    # It must not already be a cursor itself: `iter(<iterator>)` is the
    # iterator, and restarting its cursor at 0 would rewind it.
    _rebind = name in gen.var_types
    if _rebind and itc.has_cursor(gen, gen._cname(name)):
        # `it = iter(it)` over the cursor itself is the iterator, and the
        # identity lowering of `iter()` leaves the record untouched
        # (restarting its cursor at 0 would rewind it). Every other
        # `it = iter(<expr>)` is a rebind to a fresh container, which the
        # record cannot describe: its 'src', 'full', 'cursor' and element
        # kind still name the first container, so a later or branch-merged
        # `next(it)` reads the wrong storage and kind. Refuse honestly so
        # the module falls back to source (where the program is right)
        # instead of emitting a silent wrong answer.
        _arg0 = value.args[0]
        if not (isinstance(_arg0, IdentExpr)
                and _as_str(_arg0.name) == _as_str(name)):
            raise RuntimeError(
                f"cannot compile module: iterator `{name}` is rebound to a "
                "different iterable while it already has a cursor; a cursor "
                "cannot be rebound to a new container (the element kind and "
                "cursor position belong to the first one) -- falling back to "
                "interpreting this module from source instead")
        return False
    at, av = gen.lower_expr(value.args[0])
    at = gen._get_actual_type(at, av)
    # The iterator is handed to another function (`_parse_varint(it)`): a C-local
    # cursor cannot cross the call, so bind a first-class runtime iterator word
    # instead. `next(it)` / `for x in it` on a word go through mojo_next_word /
    # mojo_iter_word, which consume it from the same position.
    if (not _rebind and not is_decl and gimple_ctypes.TypeLattice.is_list(at)
            and itc.iter_name_escapes_into_call(gen._cur_func_body, name)
            and not gimple_ctypes.TypeLattice.is_word_or_none(gimple_ctypes._elem_type_of(gen, av))):
        # An iterator over strings/floats handed to a function: the word the callee
        # gets back from next() carries no kind, so it would print as an integer.
        # Refuse (the module falls back to source) rather than answer wrong.
        raise RuntimeError(
            f"cannot compile module: list iterator `{name}` over {gen._elem_of(av)} "
            "elements is passed to a function; only integer-element iterators can "
            "cross a call (the element kind is lost) -- falling back to interpreting "
            "this module from source instead")
    if (not _rebind and not is_decl and gimple_ctypes.TypeLattice.is_list(at)
            and itc.iter_name_escapes_into_call(gen._cur_func_body, name)):
        _liw = gen._call_expr('int64_t', 'mojo_listiter_new', [(at, av)])
        gen._declare_var(name, 'int64_t')
        gen._copy(f"{gen._write_dest(name)}", _liw)
        gen._dyn_word_locals.add(name)
        return True
    if _rebind and ((not gimple_ctypes.TypeLattice.is_list(gimple_ctypes._var_of(gen, name))) or not gimple_ctypes.TypeLattice.is_list(at)):
        return False
    data = None
    if gimple_ctypes.TypeLattice.is_list(at):
        kind = 'list'
    elif gimple_ctypes.TypeLattice.is_int_word_or_voidp(at):
        kind = 'list'
        av = gen._coerce_to_type('int64_t', 'MojoList *', gen._to_int64(at, av))
        at = 'MojoList *'
    else:
        fname, ftype = gen._struct_data_field(at)
        sname = gimple_exprtypes._struct_name_of(at) if fname else ''
        if not fname or '_len' not in gen.struct_field_types.get(sname, {}):
            return False
        kind = 'span'
        data = (fname, ftype)
    elem = gen._elem_of(av)
    if not _rebind:
        gen._declare_var(name, at)
    gen._copy(f"{gen._write_dest(name)}", av)
    cname = gen._cname(name)
    cur = gen._new_temp('int64_t')
    gen._cast_into(cur, 'int64_t', '0')
    # The TOTAL length, read once here rather than at each use: see
    # mojo/middle/itcursor.py's `remaining` for why re-reading it per
    # condition is a different program.
    if kind == 'span':
        full = gen._new_val('int64_t', f"{av}->_len")
    else:
        full = gen._call_expr('int64_t', 'mojo_list_len', [(at, av)])
    rec = {'kind': kind, 'src': cname, 'cursor': cur, 'full': full,
           'elem': elem, 'vct': itc.slot_ctype(elem)}
    if data is not None:
        rec['data'] = data
    gen._list_iter_cursor[cname] = rec
    if elem and not gimple_ctypes.TypeLattice.is_word(elem):
        _elem_put(gen, cname, elem)
    return True









def _maybe_narrow_genexp_local(gen, name, value) -> bool:
    """If `name = (<genexp>)` was marked by `_seed_genexp_list_narrowing`
    and `name` already has a non-list C storage type (a parameter, or a
    local previously typed otherwise — the fresh-local case already works
    via ordinary inference), materialise the genexp as a list, store it
    into the existing slot as an opaque pointer, and register `name` in
    `_genexp_list_locals` so later reads lower as `MojoList *`. Returns
    True iff it claimed the assignment."""
    if not (isinstance(name, str) and name in gen._genexp_narrow_names
            and _is_genexp(value)):
        return False
    if (_elem_name(gen.var_types.get(name)) is None
            or gimple_ctypes.TypeLattice.is_list(gimple_ctypes._var_of(gen, name))):
        return False
    # Lower the genexp AS a list comprehension.
    _saved_kind = value.kind
    value.kind = 'list'
    try:
        vtype, v = gen.lower_expr(value)
    finally:
        value.kind = _saved_kind
    dst = _elem_name(gen.var_types[name])
    gen._safe_coerce_emit(vtype, dst, v, gen._write_dest(name))
    elem = gen._elem_of(v)
    gen._genexp_list_locals[name] = elem if elem else 'int64_t'
    gen._genexp_narrow_names.discard(name)
    return True


def _bool_value_verdict(gen, value) -> bool:
    """The `_record_bool_valued` verdict for a binding's VALUE: does it hold
    a Python bool? One implementation, shared by the record site
    (`_record_bool_valued`) and the store-mirror site
    (`_mirror_own_global_bool`), so the two can never answer differently for
    one value.

    No try/except inside: both callers wrap the call in their own
    best-effort handler, exactly as `_record_bool_valued` always wrapped the
    whole chain -- a node `_quick_type` cannot type raises, and the record
    keeps its previous answer rather than being cleared on a question the
    compiler could not answer."""
    # A local captured by a nested def is boxed: its first binding became
    # `__mojo_box_new_i64(<init>)`, so look through the box to the value.
    if (isinstance(value, gimple_ctypes.CallExpr)
            and isinstance(value.func, gimple_ctypes.IdentExpr)
            and _as_str(value.func.name) == '__mojo_box_new_i64' and len(value.args) == 1):
        value = value.args[0]
    if isinstance(value, gimple_ctypes.BoolLiteral):
        return True
    if gimple_ctypes.TypeLattice.is_bool(gen._quick_type(value)):
        return True
    # The quick-type test cannot see a bool VALUE whose declared type is a
    # plain int word: a local rebound from int to a bool (`b = 5; b = True`)
    # keeps its `int64_t` slot, so `_quick_type` on the name answers
    # `int64_t` while the name IS in `_bool_valued` -- and a binding from
    # that name (a match capture `case w:` over `b`) then printed `1` where
    # `print(b)` said `True` (measured 2026-12-14). The shared predicate
    # (`is_python_bool_expr`, the one every repr consumer consults) sees
    # that evidence, a bool field or imported-global bool, and a
    # `_Bool`-returning call; recording its answer keeps a copied name's
    # formatting in agreement with the expression it was copied from.
    return bool(gimple_exprtypes.is_python_bool_expr(gen, value))


def _mirror_own_global_bool(gen, name, value, force_bool=False) -> None:
    """Apply a store's bool verdict to `_own_global_bool` -- the record a
    bare non-local read of an own-module global consults
    (`exprtypes.is_python_bool_expr`). Called at the sites that WRITE the
    module's globals field for the name, so the record a later read sees
    always describes what the field holds: the seed pass
    (`module_gen._gmp_seed_own_global_bools`) ran before any function body
    was lowered, and a store that rebinds the global afterwards -- a
    `global`-declared store, a toplevel store, or the AssignStmt global-
    routing branch's read-then-write store (`g = g + 1` in a function whose
    name is this module's global) -- has to clear (or set) the record the
    same way `_record_bool_valued` clears `_bool_valued`, or
    `def f(): global g; g = 7; print(g)` would still print False from the
    seed's `g = False`.

    The set is mutated through the `_as_set` view and keyed by the name's
    TEXT for the same reasons as `_bool_valued` (see `_record_bool_valued`).
    `force_bool` carries a positive verdict from the LOWERED value (a
    `_Bool` result, which the AST-only `_bool_value_verdict` cannot see
    before lowering), the same way `_record_bool_valued` takes it.
    Best-effort by contract: a name this module never concluded a type for
    is not an own global and is left alone."""
    try:
        key = _as_str(name)
        _ogvt = getattr(gen, '_own_global_var_types', None) or {}
        if key not in _ogvt:
            return
        _own_names = getattr(gen, '_own_global_bool', None)
        if _own_names is None:
            return
        _own_view = _as_set(_own_names)
        _is_bool = (_bool_value_verdict(gen, value) if not force_bool
                    else True)
        if _is_bool:
            _own_view.add(key)
        else:
            _own_view.discard(key)
    except Exception:
        # Same best-effort posture as `_record_bool_valued`: a record this
        # cannot decide simply keeps its previous answer.
        pass


def _record_bool_valued(gen, name: str, value, force_bool=False) -> None:
    """Remember that `name` holds a bool, so `print` can format it as
    True/False.

    A bool's C type is a plain `int` here (BoolLiteral lowers to int, and
    any/all/isinstance return a C int on purpose), so the print dispatch's
    static-type check cannot see it and `print(True)`, `print(b)` for
    `b = True`, `print(any(xs))` all printed `1`/`0`. Keyed by NAME and
    consulted only by the print dispatch, so this adds no claim to the type
    lattice itself."""
    try:
        # Keyed by the name's TEXT through the same `_as_str` view the lookup
        # side (`is_python_bool_expr`, via `_name_set_has`) reads with: the
        # record side's target read and the lookup side's `IdentExpr.name`
        # read can hand back different erased handles for one name, and only
        # the text view makes the two sides agree on one key. The set itself
        # is mutated through the `_as_set` view, the same view the lookup's
        # membership test goes through (a bare `.add`/`.discard` on an erased
        # set handle does not dispatch as a set method on the compiled path,
        # and a bare `in` over it lowers as a list membership over the set
        # header -- the defect `_name_set_has` was written for).
        key = _as_str(name)
        bool_names = _as_set(gen._bool_valued)
        # The verdict (BoolLiteral / quick-type / shared-predicate chain)
        # lives in `_bool_value_verdict`, shared with the store-mirror site
        # so the two records can never disagree about one value. A
        # `force_bool` says the LOWERED value already proved it a `_Bool`
        # result (e.g. `next()` over a bool iterator).
        _is_bool = (_bool_value_verdict(gen, value) if not force_bool
                    else True)
        if _is_bool:
            bool_names.add(key)
        else:
            bool_names.discard(key)
        # Mirror the verdict into the own-module-global record when this
        # bind ACTUALLY REBINDS a module global -- a toplevel bind, or a
        # `global`-declared name inside a function. (The AssignStmt
        # global-routing branch mirrors its own store at the write site --
        # `_mirror_own_global_bool` there -- which also covers the
        # read-then-write bare-name store.) A LOCAL bind
        # of a global-shaped name (no `global` declaration) is not a
        # rebind under Python scoping and is left alone -- the read side's
        # `var_types` gate already refuses the record for it.
        if (getattr(gen, '_in_toplevel_gen', False)
                or gimple_exprtypes._name_set_has(
                    getattr(gen, '_func_declared_globals', None), name)):
            _mirror_own_global_bool(gen, name, value, force_bool)
    except Exception:
        # _quick_type is best-effort by contract; a node it cannot type
        # simply leaves the name unmarked (the old behaviour).
        pass


def _is_bare_optional(value) -> bool:
    return (isinstance(value, gimple_ctypes.CallExpr)
            and isinstance(value.func, gimple_ctypes.IdentExpr)
            and _as_str(value.func.name) == 'Optional' and len(value.args) == 1
            and len(value.kwargs or []) == 0)


def _typed_optional(gen, value):
    """`var z = Optional(x)` with `x` statically a value scalar, spelled
    `Optional[T](x)` so it is boxed; otherwise `value` itself."""
    arg = value.args[0]
    spelled = ''
    if isinstance(arg, gimple_ctypes.BoolLiteral):
        spelled = 'Bool'
    elif isinstance(arg, gimple_ctypes.FloatLiteral):
        spelled = 'Float64'
    elif isinstance(arg, gimple_ctypes.IntLiteral):
        spelled = 'Int'
    elif isinstance(arg, gimple_ctypes.IdentExpr):
        name = _as_str(arg.name)
        declared = _as_str(gen.var_types.get(name) or '')
        if gimple_ctypes.TypeLattice.is_bool(declared):
            spelled = 'Bool'
        elif gimple_ctypes.TypeLattice.is_double(declared):
            spelled = 'Float64'
        elif (gimple_ctypes.TypeLattice.is_int_word(declared)
              and ginf._proven_plain_number(gen, _as_str(gen._cname(name)))):
            spelled = 'Int'
    if spelled == '':
        return value
    ctor = gimple_ctypes.SubscriptExpr(
        obj=gimple_ctypes.IdentExpr(name='Optional'),
        index=gimple_ctypes.IdentExpr(name=spelled))
    return gimple_ctypes.CallExpr(func=ctor, args=value.args)


def _note_opt_containers(gen, name: str, ann, value) -> object:
    """For a `.mojo` declaration of a container of value-scalar `Optional`s:
    record a `Dict`'s boxed value type, and answer `value` with each element of
    a `List[Optional[T]]` literal wrapped as `Optional[T](element)`."""
    if not _as_str(getattr(gen, '_current_filename', '') or '').endswith('.mojo'):
        return value
    text = _as_str(ann) if isinstance(ann, str) else ''
    if not text and _is_bare_optional(value):
        return _typed_optional(gen, value)
    if not text and isinstance(value, gimple_ctypes.CallExpr) and isinstance(value.func, gimple_ctypes.SubscriptExpr):
        base = value.func.obj
        index = value.func.index
        if (isinstance(base, gimple_ctypes.IdentExpr) and _as_str(base.name) == 'Dict'
                and isinstance(index, gimple_ctypes.TupleExpr) and len(index.elements) == 2
                and isinstance(index.elements[1], gimple_ctypes.IdentExpr)):
            boxed = gimple_ctypes.opt_box_ctype_of(_as_str(index.elements[1].name))
            if boxed:
                gen._opt_dict_locals[name] = boxed
        return value
    boxed = gimple_ctypes.opt_box_ctype_of_dict(text)
    if boxed:
        gen._opt_dict_locals[name] = boxed
    if (isinstance(value, gimple_ctypes.ListExpr) and text.startswith('List[Optional[')
            and text.endswith(']]')):
        payload = text[14:-2].strip()
        if gimple_ctypes.opt_box_ctype_of(payload):
            wrapped = []
            for element in value.elements:
                ctor = gimple_ctypes.SubscriptExpr(
                    obj=gimple_ctypes.IdentExpr(name='Optional'),
                    index=gimple_ctypes.IdentExpr(name=payload))
                args = [] if gen._is_none_literal(element) else [element]
                wrapped.append(gimple_ctypes.CallExpr(func=ctor, args=args))
            return gimple_ctypes.ListExpr(elements=wrapped)
    return value


def _lower_declaration(gen, node) -> None:
    """A `var` statement: in caller storage when its constructor allows that,
    else `_gen_stmt_VarDecl`."""
    original = node.value
    value = original
    if value is not None and isinstance(node.name, str):
        value = _note_opt_containers(gen, _as_str(node.name), node.type_ann, original)
    wrapped = value is not original
    if wrapped:
        node = gimple_ctypes.VarDecl(name=node.name, type_ann=node.type_ann,
                                     value=value, line=node.line)
    if isinstance(node.name, str) and ginf.maybe_stack_alloc_owned_ctor(
            gen, node.name, node.value, getattr(node, 'type_ann', None)):
        pass  # fully handled — see gimple_gen_infra.py's Phase 6 section
    else:
        gen._decl_value_node = node.value
        gen._decl_rhs_val = ''
        gen._gen_stmt_VarDecl(node)
        ginf.maybe_push_owned_local(gen, node.name, node.value)
        gen._decl_value_node = None
    if wrapped and isinstance(value, gimple_ctypes.ListExpr):
        # The literal's elements are cells; the list's name has to say so.
        _elem_put(gen, _as_str(gen._cname(node.name)),
                  gimple_ctypes.opt_box_ctype_of(_as_str(node.type_ann)[14:-2].strip()))


def _gen_stmt_VarDecl(gen, node):
    if node.value is not None and _try_bind_iter_cursor(
            gen, node.name, node.value, is_decl=True):
        return
    # Flow-sensitive None tracking for VarDecl
    try:
        if isinstance(node.name, str) and ',' not in node.name and getattr(node, 'value', None) is not None:
            _fs = getattr(gen, '_flow_none_state', None)
            if _fs is None:
                gen._flow_none_state = {}
                _fs = gen._flow_none_state
            _val = node.value
            _is_none_assign = False
            try:
                from fire_compiler import NoneLiteral
                if isinstance(_val, NoneLiteral):
                    _is_none_assign = True
            except Exception:
                pass
            if not _is_none_assign and isinstance(_val, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(getattr(_val, 'name', None)):
                _is_none_assign = True
            if _is_none_assign:
                _fs[_as_str(node.name)] = True
            else:
                _fs.pop(_as_str(node.name), None)
    except Exception:
        pass
    # A box-producing initializer (2026-10-21 part 4, further,
    # test_python_object): `var py_float = PythonObject(0.123...)` stores
    # the literal's BITS (recorded in _pybox_double_vars so a later
    # `Float64(py=<local>)` ctor site bitcasts instead of value-converts),
    # and every other box expression (`var x = PythonObject(34)`, `var c =
    # a + b` with box operands) records the local in _pybox_vars so a
    # later binary op on it routes to the runtime's boxed-word dispatch.
    # Name-only tracking: the box word flows into exactly this one local
    # per declaration.
    if (isinstance(node.name, str) and ',' not in node.name
            and node.value is not None):
        _bx, _dbl = _py_box_expr(gen, node.value)
        if _bx:
            gen._pybox_vars.add(node.name)
            if _dbl:
                gen._pybox_double_vars.add(node.name)
            else:
                # A non-double box value REBINDS the local: drop a stale
                # double-bits flag (`c = a / b; c = a % b; c %= 3` — the
                # third op must not see c as double bits; measured:
                # test_with_python_dunder_methods' `c %= 3` passed a_dbl=1
                # and fmod(bitcast(4), 3) answered 4 instead of 1).
                gen._pybox_double_vars.discard(node.name)
        elif getattr(node, 'type_ann', None) == 'PythonObject':
            # `var list_obj: PythonObject = [1, 2]` — an ANNOTATED box
            # local initialized from a container/string/number literal:
            # the value is not a PythonObject(...) call so _py_box_expr
            # misses it, yet the codegen boxes it to the same int64 word.
            # Without this the local's ops fall through to raw C (measured:
            # the inplace helper's `list_obj *= 2` did pointer arithmetic
            # and String(py=...) printed an empty string). Double-bits is
            # deliberately NOT set: only the explicit PythonObject(<float
            # literal>) ctor is measured to store bits.
            gen._pybox_vars.add(node.name)
            gen._pybox_double_vars.discard(node.name)
    # `var name = value` where `name` is heap-boxed (some nested
    # closure captures it BY REFERENCE -- see _seed_mut_captured_
    # local_types's docstring): `_declare_var` already emitted the
    # POINTER declaration (`{ctype} * name;`) before this statement
    # ever runs, and the box ITSELF is allocated once in the function
    # prologue (see _emit_mut_local_box_allocs -- allocating here made
    # the box per-statement-execution instead of per-call, which both
    # missed plain-AssignStmt first bindings entirely (real Python
    # source: analyzer.py's `nonlocal next_opcode`) and re-malloc'd a
    # fresh cell on every loop iteration, silently splitting the
    # nonlocal binding). Just store the (coerced) initial value through
    # the already-allocated box's dereference.
    if (isinstance(node.name, str) and node.name in gen._boxed_mut_locals
            and node.value is not None):
        ctype = gen._boxed_mut_locals[node.name]
        cname = gen._cname(node.name)
        vtype, v = gen.lower_expr(node.value)
        vtype, v = ginf.boxed_capture_none_store(gen, node.name, node.value, vtype, v)
        gen._safe_coerce_emit(vtype, ctype, v, f'*{cname}')
        return
    # Tuple VarDecl: parser sets name='a,b' for `a, b = expr`. Lower as individual
    # assignments to avoid GIMPLE's implicit multi-value decl which causes
    # "redeclaration with no linkage" when the names were already declared.
    if isinstance(node.name, str) and ',' in node.name and node.value is not None:
        # Bracket-aware split: a naive `.split(',')` tore a nested slot
        # `(b, c)` into the bogus fragments `(b` / `c)` (declared verbatim
        # as C identifiers). One name per TOP-LEVEL slot keeps the
        # position-to-_tuple_elem_value mapping intact.
        names = [n.strip() for n in gimple_ctypes._split_top_level_commas(node.name)
                 if n.strip()]
        vtype, v = gen.lower_expr(node.value)
        for i, n in enumerate(names):
            if n == '_':
                continue
            # _tuple_elem_value resolves the element accessor from the
            # (possibly int64_t-boxed) tuple's real element type, so a
            # char*-tuple VarDecl declares real char* locals instead of
            # storing pointer decimals in int64_t ones.
            et, ev = gen._tuple_elem_value(vtype, v, i)
            # A target already registered as the int64_t DEFAULT is not a
            # decision — it is the absence of one, and this slot read is
            # real evidence about what the name holds. Re-declaring it is
            # safe precisely because the old type carries no information:
            # `_declare_var` is first-decl-wins, so without this the real
            # slot type was thrown away and the value was immediately
            # coerced BACK to int64_t on the store (a `Config *` slot read
            # through `(Config *)` then `(void *)` then `(int64_t)`).
            if gimple_ctypes.TypeLattice.is_int_word(gimple_ctypes._var_of(gen, n)) and not gimple_ctypes.TypeLattice.is_int_word(et):
                _redecl_upgrade_default(gen, n, et)
            gen._declare_var(n, et)
            gen._safe_coerce_emit(et, _elem_name(gen.var_types[n]), ev, gen._write_dest(n))
            gen._track_pointer_actual_type(n, _elem_name(gen.var_types[n]), ev, et)
        return
    # BUG-2026-037: a top-level `var` binding of THIS module's own global
    # declares the module binding, not a `_toplevel` local. The store side
    # already routes to the globals-struct field (`_write_dest`'s
    # `_in_toplevel_gen` arm, and the `actual_dst` global coercion below),
    # but the local declaration this method used to make unconditionally
    # shadowed it on the READ side: `bare_global_read_plan`'s gate is
    # `name not in var_types`, so a later top-level read (the bug's
    # `g.append(5)` after `var g: List[Int] = List[Int]()`) resolved to the
    # never-assigned local and dereferenced garbage — SIGSEGV during module
    # init on both the `fire build` and `fire dylib` paths. Declaring no
    # local keeps reads and writes on the SAME storage (the field), exactly
    # like the plain-AssignStmt top-level arm (`_gen_stmt_AssignStmt`'s
    # `_in_toplevel_gen` branch), which never declares anything and whose
    # reads already resolve through the globals window.
    _gbanner = (isinstance(node.name, str) and ',' not in node.name
                and gen._in_toplevel_gen
                and node.name in gen._global_var_types)
    if node.type_ann in gen.struct_field_types and node.value is not None:
        layout = gen._struct_layout.get(node.name, gimple_solvers.LayoutSolver.HEAP)
        gen._layout_hint = layout
    if node.value is not None:
        vtype, v = gen.lower_expr(node.value)
        # An owned string accumulator (ownership_destruct.analyze_str_accumulators)
        # starts from a heap copy of its literal, so the reassignments that free
        # what they replace never free static text (ginf.str_accumulator_store).
        if (isinstance(node.name, str) and _as_str(node.name) in gen._str_accumulators
                and gimple_ctypes.TypeLattice.is_cstr(vtype)):
            v = ginf.str_accumulator_value(gen, v)
        # A `var`-declared name bound to more than one scalar kind in this
        # function is the int64_t box, exactly as its plain-assignment twin
        # (`ginf.mixed_scalar_locals`): box the initializer by its kind.
        # `_ann_absent`, not `type_ann is None`: on the compiled path an
        # unannotated VarDecl's annotation slot reaches this lowering as
        # the erased word 0, which `is None` reads as annotated -- every
        # unannotated container/string local then declared `int64_t`
        # where the reference declares `MojoList *`/`char *` from the
        # initializer's own type (gate-ab-native class E).
        _mixed_box = (_ann_absent(node.type_ann) and isinstance(node.name, str)
                      and ',' not in node.name
                      and ginf.mixed_box_name(gen, node.name))
        if _mixed_box:
            v, vtype = ginf.box_mixed_store(gen, node.value, vtype, v, node.name)
        # Type inference: if no annotation, use the value's type instead of 'int'
        if _ann_absent(node.type_ann):
            ctype = vtype
            # An unannotated integer local is Int (64-bit), not the C
            # `int` an int32-range literal lowers to: the pre-pass
            # (`_infer_local_var_types`) already widened it, so honour
            # that hint exactly as the plain-assignment path does.
            if (gimple_ctypes.TypeLattice.is_c_int(ctype) and isinstance(node.name, str)
                    and node.name not in gen.var_types):
                _hint = gen._inferred_var_types.get(
                    gen.current_func_name, {}).get(node.name)
                if gimple_ctypes.TypeLattice.is_word(_hint):
                    ctype = 'int64_t'
        else:
            ctype = gen._resolve_type(node.type_ann)
            if isinstance(ctype, str) and ctype.startswith('MojoTuple_'):
                gen._ensure_tuple_struct(node.type_ann)
        # MOJO_DEBUG diagnostic (gate-ab-native class E): the chosen
        # ctype vs the initializer's own vtype, with the annotation slot
        # as read on THIS path -- the erased-absent shape the compiled
        # binary hands this gate is what the note exists to record.
        if os.environ.get('MOJO_DEBUG'):
            gimple_ctypes._debug_note(
                'VarDecl ctype',
                f'name={node.name!r} type_ann={node.type_ann!r} '
                f'vtype={vtype!r} ctype={ctype!r}')
        # The plain-AssignStmt factory pin, at its VarDecl twin: a
        # `var g = mk_str("<")` factory result lowers to the word, and
        # declaring the slot `int64_t` routes `g(">")` through the fnptr
        # arm whose return lookup answers a stale same-name global record
        # (measured: `True` for the str result, identical to the assign
        # shape). The evidence is the callee's return record, read by the
        # one helper both sites share; the name-keyed carry below
        # (`carry_callable_ret_from_call`) runs after this declaration and
        # cannot choose the slot type.
        if (not _gbanner and _ann_absent(node.type_ann)
                and gimple_ctypes.TypeLattice.is_int_word(ctype)
                and (v in gen._bound_method_ret_types
                     or ginf.factory_bound_method_ret(gen, node.value))):
            ctype = 'MojoBoundMethod *'
        if not _gbanner:
            ginf._bind_local_decl(gen, node.name, ctype)
        # Use the actual declared type (may differ if variable was already declared
        # in an earlier branch with a different inferred type)
        actual_dst = _var_spelling(gen, node.name, ctype)
        if _mixed_box and not _gbanner:
            # Register the box-holding local so every consumer reads it by
            # kind (print/str/repr, `==`, arithmetic, `len`); see
            # `ginf.mixed_scalar_locals`. The DECLARATION is `int64_t` because
            # `_mixed`/`_inferred_var_types` above chose the box.
            _vn = gen._cname(node.name)
            gen._word_mark_boxed(_vn)
            gen._word_mark_tagged(_vn)
            gen._dyn_word_locals.add(node.name)
        # A module-level `var name = value`/`var name: T = value` (this
        # module's OWN top-level statement, or a nested `global name`
        # declaration) writes to the module-globals STRUCT FIELD, whose
        # real declared C type can differ from the semantic `ctype`
        # (a MojoDict*/MojoList*/MojoSet* global is boxed as int64_t at
        # the struct-field level — see gen_module's global-scan DictExpr/
        # ListExpr/SetExpr cases) — mirrors _gen_stmt_AssignStmt's
        # identical `_global_c_decl_types.get(...)` coercion a few
        # hundred lines below in this file. Missing this meant `var
        # g_cooking_recipes = list()` at module scope emitted a raw,
        # uncoerced `_mod_globals.g_cooking_recipes = <MojoList *>;` into
        # a field GCC now (correctly) declares `int64_t` — "assignment to
        # 'int64_t' from 'MojoList *' makes integer from pointer without
        # a cast" — found via box.3d/game/lib/recipes.mojo.
        if ((gen._in_toplevel_gen or node.name in getattr(gen, '_func_declared_globals', ()))
                and node.name in gen._global_var_types):
            actual_dst = gen._global_dst_ctype(node.name)
        # The binding's OWN annotation, when it names a container ELEMENT type
        # (`List[String]` -> `char *`). An empty-literal initializer's element
        # record is the STORAGE default `_lower_list_literal` pins on every
        # `[]` — "a STORAGE default, not evidence", in that function's own
        # words — so when the annotation answers, that default must not be
        # carried onto the name: the copy below is gated on
        # `not _init_is_empty`, the annotation seed further down writes the
        # annotation's own answer, and `_track_pointer_actual_type` below is
        # told not to carry the default either. Without this,
        # `var kept: List[String] = []` — filled only from a callee, so no
        # append in THIS function ever refined the record — reached the
        # subscript reads as `int64_t` and printed its string slots as
        # pointer decimals.
        _ann_et = _annotation_container_elem_type(gen, node.type_ann, actual_dst)
        _init_is_empty = (_ann_et is not None
                          and _is_empty_container_literal(node.value))
        _record_bool_valued(gen, node.name, node.value,
                            gimple_ctypes.TypeLattice.is_bool(vtype))
        if ((gimple_ctypes.TypeLattice.is_set(ctype) or gimple_ctypes.TypeLattice.is_list(ctype))
                and v in gen._elem_types and not _init_is_empty):
            _elem_put(gen, node.name, gen._elem_types[v])
            if v in gen._nested_elem_types:
                gen._nested_elem_types[node.name] = gen._nested_elem_types[v]
        if gimple_ctypes.TypeLattice.is_dict(ctype):
            if v in gen._elem_types:
                _elem_put(gen, node.name, gen._elem_types[v])
                if v in gen._nested_elem_types:
                    gen._nested_elem_types[node.name] = gen._nested_elem_types[v]
            if v in gen._dict_val_types:
                gen._dict_val_types[node.name] = gen._dict_val_types[v]
                if v in gen._dict_nested_val_types:
                    gen._dict_nested_val_types[node.name] = gen._dict_nested_val_types[v]
        # If value has element type tracking (e.g. split result), propagate to inferred var
        if _ann_absent(node.type_ann) and v in gen._elem_types:
            _elem_put(gen, node.name, gen._elem_types[v])
            if v in gen._nested_elem_types:
                gen._nested_elem_types[node.name] = gen._nested_elem_types[v]
        # Same propagation for a `struct.unpack(...)` result's PER-SLOT
        # kinds: `var m = struct.unpack('<if', buf)` records them on the
        # unpack temp, and the subscript on `m` needs them under `m`'s own
        # name. Without this the mixed-format fix silently does nothing for
        # the local-variable spelling (only a bare
        # `struct.unpack(...)[1]` would see it). Mirrors _elem_types
        # exactly, including the `type_ann is None` guard.
        if _ann_absent(node.type_ann) and v in gen._struct_slot_kinds:
            gen._struct_slot_kinds[node.name] = gen._struct_slot_kinds[v]
        # And the companion marker for the reads the per-slot kinds cannot
        # answer — iteration and a computed subscript — which need the
        # runtime's own record on the value. Same guard, same reason: it is
        # the local name the read is keyed on, not the unpack temp.
        if _ann_absent(node.type_ann) and gen._word_has_slot_kinds(v):
            gen._word_mark_slot_kinds(node.name)
        # Same propagation for a `struct.Struct(...)` handle's format string,
        # which is what lets `var s = struct.Struct('<if')` then
        # `s.unpack(buf)` recover the per-slot kinds. Same shape, same
        # `type_ann is None` guard, same reason: without it only the inline
        # `struct.Struct('<if').unpack(buf)` spelling would know its format.
        if _ann_absent(node.type_ann) and v in gen._struct_formats:
            gen._struct_formats[node.name] = gen._struct_formats[v]
        # `var g = counter(3)` / `var task = create_task(f())` — the
        # `var`-keyword spelling of a declaration lowers through THIS
        # method (VarDecl), not the plain AssignStmt path a few lines
        # below in this file, which already carries the generator/async
        # "value -> api" side-table entries across a `g = counter(3)`-
        # style (no `var`) assignment (see that method's own comment on
        # self._generator_var_api/self._async_var_api). Mirrored here
        # for the exact same reason — without it, `var task =
        # create_task(f())` followed by `task.wait()` found no entry
        # for `task` and fell through to a bogus generic method-
        # dispatch fallback instead of the real _lower_method_call
        # `.wait()` handling.
        if gimple_ctypes.TypeLattice.is_generator(actual_dst) and v in gen._generator_var_api:
            gen._generator_var_api[node.name] = gen._generator_var_api[v]
            # A named local now holds the handle and may be read again
            # (another consumption, or simply falling out of scope): the
            # drains of this value must not destroy it (see
            # _generator_value_owned).
            gen._generator_value_owned[node.name] = False
        if gimple_ctypes.TypeLattice.is_async(actual_dst) and v in gen._async_var_api:
            gen._async_var_api[node.name] = gen._async_var_api[v]
        # `var f = <closure value>` / `var f = lambda: False` (see
        # _lower_IdentExpr's closure-value materialization and
        # _lower_LambdaExpr): carry what the callable REALLY returns onto the
        # variable, so a later `f()` (_lower_bound_method_call /
        # _lower_fnptr_call_value) narrows the result correctly instead of
        # assuming the homogenized `int64_t` — without it `print(f())` printed
        # `0` for a `lambda: False`. One shared carry for all three callable
        # tables (`var f = <bound method>`, `var f = <lambda>`, and the dict's
        # own single agreed record), because the AssignStmt path below had the
        # same three tables hand-copied and the two module-global store
        # branches had none of them — a copy that is silently forgotten is a
        # wrong value with exit 0, not a build error.
        ginf.carry_callable_ret_types(gen, v, node.name)
        ginf.carry_callable_ret_from_call(gen, getattr(node, 'value', None), node.name)
        # `append = l.append` (a builtin-container method bound as a
        # value, see _lower_builtin_method_value): carry the recorded
        # (receiver, method) binding from the RHS temp onto the variable,
        # mirroring the _bound_method_ret_types propagation just above —
        # a later `append(...)` call dispatches on the VARIABLE's name.
        if v in gen._builtin_method_values:
            gen._builtin_method_values[node.name] = gen._builtin_method_values[v]
        # `var tg = TaskGroup()` -- mirrors the `MojoAsync *` case just
        # above exactly (see `_lower_call`'s `TaskGroup()` construction
        # docstring / `self._taskgroup_var_api`'s own docstring).
        if gimple_ctypes.TypeLattice.is_list(actual_dst) and v in gen._taskgroup_var_api:
            gen._taskgroup_var_api[node.name] = gen._taskgroup_var_api[v]
        # BUG-2026-023 residual: annotated `parts: List[String] = ...` with
        # an INITIALIZER takes this branch (not the else-branch below), so
        # seed the element type from the annotation here too — otherwise a
        # list filled via insert()/index-stores reads back as raw int64_t
        # handles (same gap as the no-initializer path's seeding below).
        if gimple_ctypes.TypeLattice.is_list(actual_dst) or gimple_ctypes.TypeLattice.is_set(actual_dst):
            _et = _annotation_container_elem_type(gen, node.type_ann, actual_dst)
            if _et and node.name not in gen._elem_types:
                _elem_put(gen, node.name, _et)
        # `var s: Set[Int] = {}` — an empty `{}` display carries no evidence
        # for ANY container kind (an empty dict, list and set are equally
        # "nothing"), and its default lowering is a DICT, so coercing it to
        # the declared `MojoSet *` either reinterprets the header (the
        # silent-wrong-value shape: `s.add(i)` became a no-op and the set
        # printed `{}` forever) or, once anything in the body needs the set's
        # real kind, hard-refuses with "cannot coerce MojoDict * to MojoSet *".
        # Build the kind the destination declares instead. Same
        # `reify_empty_container_literal` call, same reason, as the
        # plain-assignment path below — which is the shape the
        # `parts: List[String] = ...` rewriter produces, so the `var` spelling
        # was the only one still missing it.
        _reified = gimple_ctypes.reify_empty_container_literal(
            gen, vtype, actual_dst, node.value)
        if _reified is not None:
            vtype, v = actual_dst, _reified
        # `var k = 3000000000` IS a store, so it goes through the SAME
        # chokepoint the plain AssignStmt path and the tuple-declaration path
        # already use. This method carried `_elem_types` / `_dict_val_types`
        # / `_struct_slot_kinds` / the callable tables by hand across the
        # statements above and was missing the one table that decides whether
        # a value is a plain INTEGER — so `var k = 3000000000` (at any scope,
        # local or module-level) left `k` unrecorded and `d[k] = 1` was
        # handed to `mojo_dict_set_int_kw`, where the runtime's range-only
        # discriminator calls address 3000000000 a `char *` and the program
        # SIGSEGVs. The chokepoint's `discard` branch keeps it sound: a
        # `var` whose initializer the codegen cannot vouch for clears the
        # record instead of leaving a stale one. See
        # bugs/RUNTIME_int64_key_above_2gb_dereferenced_as_pointer.md.
        gen._track_pointer_actual_type(node.name, actual_dst, v, vtype,
                                       rhs_is_none=gen._is_none_literal(node.value),
                                       carry_elem=not _init_is_empty)
        if _gbanner:
            # BUG-2026-037: the store below lands on the globals-struct
            # FIELD (`_write_dest`'s `_in_toplevel_gen` arm), so carry the
            # value's type knowledge onto the global's NAME with the same
            # helper both `_gen_stmt_AssignStmt` global arms use — a later
            # top-level read of the name (`_lie_global_window` copies these
            # entries onto the read-back temp) must dispatch on the
            # container the field really holds, not fall back to the
            # annotation-derived gtype alone.
            _note_global_store_types(gen, node.name, vtype, v, node.value)
        if not _gbanner:
            # BUG-2026-035 residual D: record the pre-store fw state for the
            # block-shadow undo (a `var` redeclaration inside a block shadows
            # the outer binding; `_close_block_scope` restores what it had).
            ginf._fw_note_vardecl(gen, node.name)
        gen._safe_coerce_emit(vtype, actual_dst, v, gen._write_dest(node.name))
        if not _gbanner:
            # BUG-2026-035 residual D: the store hook's re-add half. `_write_dest`
            # (inside the call above) discarded the name's fw provenance; a
            # fixed-width-ANNOTATED declaration seeds it when the initializer
            # is not a bignum producer (`var s: Int = 0` — the comptime-for
            # test's shape), and any fw-evidenced RHS re-asserts it
            # (`var x = a + 1`, `var x = a`). Constants never re-assert on
            # their own (flow/20), and a global store is not a local store.
            from mojo.backend_gimple import emit_exprs as _gex_fw
            _fw_seed = False
            if (isinstance(node.type_ann, str)
                    and _as_str(node.type_ann) in _gex_fw._FW_INT_DTYPE_ANN):
                _cv = _gex_fw._const_int_fold_text(gen, node.value)
                _fw_seed = (v in gen._fw_temps
                            or _gex_fw._fw_store_evidence(gen, node.value, v)
                            or _cv != '')
            else:
                _fw_seed = _gex_fw._fw_store_evidence(gen, node.value, v)
                if not _fw_seed:
                    # Single-store analysis (the 2026-12-07 constant-locals fix):
                    # an unannotated declaration whose name is stored exactly
                    # ONCE in the whole function — this declaration — is that
                    # constant everywhere: no later store can change it and no
                    # overflow loop can reach it, so the arithmetic on it IS
                    # the arithmetic on a constant the evidence rules already
                    # accept. The contract rule is enforced BY the census, not
                    # bypassed: `var x = 1 + 2` followed by a reassigning loop
                    # is two stores (flow/20's shape, `const_expr_init_not_fw`
                    # in test_regress), and closure-capture writes, block
                    # shadows, loop/branch stores, walrus and comprehension
                    # targets all put the count at 2 or mark the name
                    # ineligible (`boundnames.single_store_names`).
                    _cv = _gex_fw._const_int_fold_text(gen, node.value)
                    if (_cv != ''
                            and _as_str(node.name)
                            in _gex_fw._fw_single_store_names(gen)):
                        # The TWO-SET design: the mark goes to
                        # `_fw_const_locals`, NOT `_fw_locals`. Arithmetic
                        # EVIDENCE consults both (the name IS its one declared
                        # constant — `var m = STRIDE; a * m` goes native);
                        # the CONTRACT side does not: the shift arm's gate
                        # reads `_fw_locals` alone, so `1 << n` with a
                        # census-seeded n = 63 still answers 2**63 through the
                        # helper, not the native wrap (measured: seeding
                        # `_fw_locals` made the contract gate fire and the
                        # shift answer INT64_MIN).
                        gen._fw_const_locals.add(_as_str(node.name))
            ginf._fw_set_local(gen, node.name, _fw_seed)
    else:
        ctype = gen._resolve_type(node.type_ann)
        if isinstance(ctype, str) and ctype.startswith('MojoTuple_'):
            gen._ensure_tuple_struct(node.type_ann)
        if not _gbanner:
            # BUG-2026-037: the no-initializer twin of the guard above — a
            # top-level `var g: List[Int]` (or `var w: W`, auto-allocated a
            # few lines below through `_write_dest`) declares the module
            # binding, never a local shadow of the globals-struct field.
            gen._declare_var(node.name, ctype)
            # BUG-2026-035 residual D: a valueless declaration binds NO
            # value — record the pre-store fw state for the block-shadow undo
            # and clear the name (the binding this declaration creates has no
            # provenance; the auto-alloc branches below store through
            # `_write_dest`, whose central discard covers them, but a plain
            # scalar declaration stores nothing at all).
            ginf._fw_note_vardecl(gen, node.name)
            ginf._fw_set_local(gen, node.name, False)
        # BUG-2026-030: a default-constructed struct local (`var w: W`, no
        # initializer) used to leave `w` a bare, never-allocated `W *` --
        # reading/writing through it is undefined behavior (usually a
        # segfault, sometimes silent heap corruption when the garbage bit
        # pattern happens to land in mapped memory). This is the exact same
        # shape of gap the "()"-suffix List[T]/Dict/Set auto-alloc a few
        # lines below in this function already fixes for those container
        # types (see its own long comment, box.3d/game's
        # DYLIB_string_copy_append_return_segv.md) -- give a struct local
        # real storage the same way an explicit `W()` constructor call does
        # (`_lower_struct_constructor`): call the `_alloc_W()` helper so the
        # struct's `__mojo_type_id` tag and any class-attribute-seeded
        # fields are initialized too, not just a raw `malloc` with no field
        # initialization. Struct-by-value RETURNS ride on the same local
        # (`return w`), so this also fixes that shape.
        _sann = gen._c_kw_struct_renames.get(node.type_ann, node.type_ann) \
            if isinstance(node.type_ann, str) else node.type_ann
        if isinstance(_sann, str) and _sann in gen.struct_field_types:
            gen._struct_allocs_needed.add(_sann)
            gen._rt_into(gen._write_dest(node.name), f"_alloc_{_sann}", [])
        _dv = gen._annotation_dict_val_type(node.type_ann)
        if _dv is not None:
            gen._dict_val_types[node.name] = _dv
        # BUG-2026-023 residual (box.3d/game's FileSystem.current_dir_path):
        # seed the ELEMENT type of an explicitly-annotated List[T] local from
        # its own annotation, mirroring `_dv` above for dicts. Without this,
        # a `parts: List[String]` that is only ever filled via
        # insert()/index-stores (no .append for _scan_container_elems to
        # learn from) read back through mojo_list_get_int — every element
        # came back as a raw pointer handle printed as a decimal blob.
        #
        # The THIRD consumer of the shared helper, and the reason the
        # helper exists: this copy was written out inline and identically
        # here as well as on the two initializer-bearing paths, and only
        # the latter two were consolidated. The observable difference the
        # consolidation makes is the container KIND — the inline form
        # tested `ctype == 'MojoList *'` and so silently skipped a
        # `var s: Set[String]` filled only by `insert`, which is the same
        # int-elements-read-back shape for a set.
        _et_noinit = _annotation_container_elem_type(gen, node.type_ann, ctype)
        if _et_noinit:
            _elem_put(gen, node.name, _et_noinit)
        # Auto-allocate an empty container for a no-initializer binding
        # whose annotation resolves to a container pointer type -- both
        # the "()"-suffix idiom (`var x: list()`) and the bracketed
        # typed spelling (`var x: List[Int]`, `var x: Dict[K, V]`,
        # `var x: Set[T]`). The interpreter binds a fresh empty
        # container for every such no-initializer List/Dict/Set binding
        # (see `_container_field_default`), and the struct-FIELD half of
        # this same root cause is already seeded the same way; leaving
        # the pointer unallocated here made the first use (append,
        # subscript, len, ...) dereference garbage and SIGSEGV on the
        # compiled path. A local must be fresh per call, so this uses the
        # per-binding `gen._new_val(ctype, _alloc)` emission (NOT the
        # field fix's per-class global). Module-level globals take the
        # same branch via `_in_toplevel_gen` and are handled by the
        # `actual_dst` global coercion below.
        if (gimple_ctypes.TypeLattice.is_set(ctype) or gimple_ctypes.TypeLattice.is_dict(ctype) or gimple_ctypes.TypeLattice.is_list(ctype)):
            _alloc = {'MojoList *': 'mojo_list_new ()',
                      'MojoDict *': 'mojo_dict_new ()',
                      'MojoSet *': 'mojo_set_new ()'}.get(ctype)
            if _alloc is not None:
                v = gen._new_val(ctype, _alloc)
                actual_dst = _var_spelling(gen, node.name, ctype)
                if ((gen._in_toplevel_gen or node.name in getattr(gen, '_func_declared_globals', ()))
                        and node.name in gen._global_var_types):
                    actual_dst = gen._global_dst_ctype(node.name)
                gen._safe_coerce_emit(ctype, actual_dst, v, gen._write_dest(node.name))
    gen._layout_hint = gimple_solvers.LayoutSolver.HEAP


def _dyn_word_locals_add(gen, name: str) -> None:
    """Record NAME as a word whose runtime kind is unknown (see
    `_gen_for_list`'s identical mark): its truthiness, stringification and
    `is None` must ask the runtime, never the raw bits."""
    gen._dyn_word_locals.add(name)


def _track_pointer_actual_type(gen, tname: str, dst: str, v: str, vtype: str,
                               rhs_is_none: bool = False,
                               carry_elem: bool = True) -> None:
    """When storing a pointer value into an int64_t-declared local (either
    because the local's own type was widened joining another assignment
    site in the same function, or it's simply this codegen's
    boxed-pointer storage convention), remember its real pointer type in
    _actual_types so a later read (len(), x[i], x.attr, etc.) recovers
    the right runtime dispatch instead of guessing MojoList*. Shared by
    both the plain scalar AssignStmt path and the tuple-unpack path
    (_assign_target) — the latter used to skip this tracking entirely,
    which is why `prefix, rest = raw[:n], raw[n:]`-style tuple
    assignments (unlike an equivalent plain `rest = raw[n:]`) left
    `rest` with no actual-type record at all: found via
    fire_compiler.py's own _strip_string_prefix_and_quotes, where
    `len(rest)`/`rest[0]` on the tuple-unpacked `rest` misread it as a
    MojoList* and segfaulted deep in mojo_list_get_int.

    `carry_elem=False` suppresses the `_elem_types`/`_nested_elem_types`
    carry from the VALUE below. The binding paths pass it when the RHS is
    a syntactically EMPTY container literal and the binding's own
    annotation names the container's element type: that record is the
    STORAGE default `_lower_list_literal` pins on every `[]` ("a STORAGE
    default, not evidence" — see its comment), and carrying it onto the
    name overwrote the annotation the binding had just seeded, so
    `var kept: List[String] = []` — filled only from a callee, so no
    append ever refined the record — read back through
    `mojo_list_get_int_checked` and printed its string slots as pointer
    decimals. The annotation's element type is the evidence; the empty
    literal's default is not.

    `_as_str(tname)` — a CHOKEPOINT guard (the same pattern `_new_temp`
    uses for `ctype`). `tname` here is an IdentExpr's `.name` FIELD read
    (`tgt.name` at the call site), not a local variable — and a struct
    field of static type `str` apparently still round-trips through this
    self-hosted backend's generic int64_t erasure in a way plain string
    locals/params don't: `==`/`.startswith()` against it worked (byte
    contents intact) but `len()` on it returned 0 and every dict lookup
    keyed by it missed, even immediately after inserting a `char` entry
    UNDER that exact key in this exact call (confirmed with
    `/tmp/mojo_repro/t1.py`'s `c = s[0]; if c == 'x': ...` — the minimal
    repro: `gen._actual_types['c'] = 'char'` here, followed one
    statement later by `gen._actual_types.get('c')` at the comparison
    site, returned None on self-host despite an identical-content key).
    This is very likely the SAME root cause behind the ~696/779-file
    CI-DIFF the aside/bside sweep found across the whole stdlib, since
    `_actual_types`-by-identifier-name tracking is used pervasively for
    char/string dispatch. See bugs/CODEGEN_selfhost_actual_types_
    identifier_field_key.md for the still-open general form of this."""
    tname = _as_str(tname)
    # The complement of everything below: carry the POSITIVE integer record
    # across the assignment, so `k = 3000000000` then `d[k]` is still known
    # to be an integer at the dict site rather than handed to the runtime's
    # range-only discriminator (see `gen._int_word_vals`). `discard` on the
    # other branch is what keeps this sound rather than optimistic — `k = "s"`
    # later must NOT leave `k` marked, and every RHS this codegen cannot
    # vouch for takes that branch.
    #
    # `rhs_is_none`: `None` lowers to the literal `'0'`, which is the SAME
    # spelling an integer `0` has, so `v in _int_word_vals` is true for it
    # whenever any `0` literal was seen earlier in the function. A `None` is
    # a null pointer, not an integer, so it must take the discard branch —
    # otherwise `callee = None` after `callee = name` marks a `char *` local
    # as an integer, and its later `in` key is bit-cast into an int word and
    # released with the pointer as its `orig` (`mojo_cstr_or_int_release`
    # `-Wint-conversion`, compiling mojo/backend_gimple/cpp_core.py).
    if gen._word_is_int_word(v) and not rhs_is_none:
        gen._word_mark_int_word(tname)
    else:
        gen._word_unmark_int_word(tname)
    if not gimple_ctypes.TypeLattice.is_word(dst):
        if v in gen._struct_field_owners:
            gen._struct_field_owners[tname] = list(gen._struct_field_owners[v])
        if (carry_elem and gimple_ctypes.TypeLattice.is_list(dst)
                and v in gen._elem_types):
            _elem_put(gen, tname, gen._elem_types[v])
            if v in gen._nested_elem_types:
                gen._nested_elem_types[tname] = gen._nested_elem_types[v]
        # The dict-value twin of the arm above. Without it this function's
        # `dst != 'int64_t'` block had exactly ONE container arm, so the one
        # alias shape whose type lives in `_dict_val_types` rather than
        # `_elem_types` fell off the end of it: `e = d` inside a function
        # read `e[k]` through `mojo_dict_get_int` even with `d`'s value type
        # known (`f(d)` where every call site passes `{'x': '1'}` printed an
        # address, while the same call reading `d[k]` directly printed `1`).
        if gimple_ctypes.TypeLattice.is_dict(dst) and v in gen._dict_val_types:
            gen._dict_val_types[tname] = gen._dict_val_types[v]
            if v in gen._dict_nested_val_types:
                gen._dict_nested_val_types[tname] = gen._dict_nested_val_types[v]
        # ...and the dict's KEY DOMAIN, which is the third piece of per-dict
        # metadata and travels on exactly the same route: `d = {"a": 1}` records
        # the domain on the LITERAL's temp, and without this carry a later
        # `d.keys()` sees no domain and reads the view through the
        # runtime-kinded (boxed) accessors — correct, but not the answer the
        # literal's own stores gave.
        if gimple_ctypes.TypeLattice.is_dict(dst) and v in gen._dict_key_types:
            gen._dict_key_types[tname] = gen._dict_key_types[v]
        # ...and the dict's RECORDED struct repr, which is the one piece of
        # per-dict metadata that is not a TYPE and so was left behind by every
        # arm above. It matters because it is not recoverable at the read:
        # `mojo_dict_values` hands the recorded function to the list it builds
        # (and `mojo_dict_items` to each pair), so the value list's repr
        # walker is decided by it, and a local alias of the dict asked that
        # question under a key nothing had ever written. Measured:
        # `e = {"k": p}; print(e.values())` printed a pointer decimal where
        # `p = P("a"); d = {}; d['k'] = p; print(d.values())` printed `[R<a>]`
        # -- the literal's `_dict_val_types` entry is `int64_t` (the
        # dict-value rule cannot name a struct), so the alias reached the INT
        # repr walker for a list the runtime was about to hand to the struct's
        # own shim.
        if v in gen._dict_val_repr:
            gen._dict_val_repr[tname] = gen._dict_val_repr[v]
        return
    if v in gen._actual_types:
        gen._actual_types[tname] = gen._actual_types[v]
    elif gimple_ctypes.TypeLattice.ends_in_star(vtype):
        gen._actual_types[tname] = vtype
        if v in gen._elem_types:
            _elem_put(gen, tname, gen._elem_types[v])
            if v in gen._nested_elem_types:
                gen._nested_elem_types[tname] = gen._nested_elem_types[v]
        if v in gen._dict_val_types:
            gen._dict_val_types[tname] = gen._dict_val_types[v]
            if v in gen._dict_nested_val_types:
                gen._dict_nested_val_types[tname] = gen._dict_nested_val_types[v]
    elif gimple_ctypes.TypeLattice.is_char(vtype):
        gen._actual_types[tname] = 'char'
    # `e = d` where `d` is a BOXED dict parameter: `vtype` is `int64_t`
    # because the parameter is declared `int64_t`, so the
    # `vtype.endswith(' *')` arm above cannot fire — yet `_dict_val_types`
    # holding an entry for `v` is itself proof that `v` is a dict, which is
    # all this carry needs. Measured: with `f(d)`'s value type known from its
    # call sites, reading `d[k]` in `f` printed the string while the alias's
    # `e[k]` one line earlier printed the pointer's digits.
    if v in gen._dict_val_types:
        gen._dict_val_types[tname] = gen._dict_val_types[v]
        if v in gen._dict_nested_val_types:
            gen._dict_nested_val_types[tname] = gen._dict_nested_val_types[v]
    # The KEY DOMAIN on the same alias route (see the typed arm above): an
    # `e = d` alias of a dict parameter must answer `.keys()` the way `d` does.
    if v in gen._dict_key_types:
        gen._dict_key_types[tname] = gen._dict_key_types[v]
    if v in gen._struct_field_owners:
        gen._struct_field_owners[tname] = list(gen._struct_field_owners[v])
    if tname in gen._actual_types:
        actual_type = gen._actual_types[tname]
        if gimple_ctypes.TypeLattice.is_list(actual_type) and v in gen._elem_types:
            _elem_put(gen, tname, gen._elem_types[v])
            if v in gen._nested_elem_types:
                gen._nested_elem_types[tname] = gen._nested_elem_types[v]
            if v in gen._nested_elem_types:
                gen._nested_elem_types[tname] = gen._nested_elem_types[v]
        elif gimple_ctypes.TypeLattice.is_dict(actual_type):
            if v in gen._elem_types:
                _elem_put(gen, tname, gen._elem_types[v])
                if v in gen._nested_elem_types:
                    gen._nested_elem_types[tname] = gen._nested_elem_types[v]
            if v in gen._dict_val_types:
                gen._dict_val_types[tname] = gen._dict_val_types[v]
                if v in gen._dict_nested_val_types:
                    gen._dict_nested_val_types[tname] = gen._dict_nested_val_types[v]
            if v in gen._dict_key_types:
                gen._dict_key_types[tname] = gen._dict_key_types[v]






def _emit_dynattr_setattr_dispatch(gen, member: str, vtype: str, v: str,
                                    ot: str, ov: str) -> None:
    """Emit a `_mojo_dispatch_setattr(obj, "member", val)` call — the
    same emission Sub-cases A/B/C already duplicate at each of their own
    write-side call sites (AssignStmt/AugAssignStmt/MultiAssignStmt), now
    shared here so the new except-as-bound-exception-object case (see
    `_is_except_as_member_target`) doesn't add a FOURTH copy of it."""
    if gimple_ctypes.TypeLattice.is_cstr(vtype):
        # Record so a later read of this same attribute name (see
        # `self._except_attr_str_fields`'s own docstring) can cast the
        # generic boxed-int64_t dispatch result back to `char *`.
        gen._except_attr_str_fields.add(member)
    key_slit = gen._intern_string(gimple_ctypes._c_escape(member))
    key_tmp = gen._new_val('char *', f"{key_slit}")
    v64 = ginf.dispatch_store_word(gen, _as_str(member), vtype, v)
    obj64 = gen._to_int64(ot, ov)
    vp_tmp = gen._cast('void *', obj64)
    gen._emit_call('void', '', '_mojo_dispatch_setattr',
                    [('void *', vp_tmp), ('char *', key_tmp), ('int64_t', v64)])


def _join_dict_store(gen, key: str, value_node, vtype: str):
    """Record a dict store's value kind under `key` (a C name or a source name), joined with what is recorded (the
    one store-side writer: every dict store comes through here). Returns the recorded kind, or None when this store
    says nothing about the dict's value type.

    A store whose kind the compiler does not know (`dict_value_kind` None) joins nothing, and a container or str/float
    store falls back to its C type. A None store is a kind of its own, remembered per (function, name), so a later
    known-kind store joins it: `d['n'] = None` then `d['f'] = 1.5` is 'mixed'. Two different known kinds are 'mixed'
    (`exprtypes.dict_kind_join`).
    """
    _kind = gimple_exprtypes.dict_value_kind(gen, value_node)
    if _kind is None and ((gimple_ctypes.TypeLattice.is_list(vtype) or gimple_ctypes.TypeLattice.is_cstr(vtype) or gimple_ctypes.TypeLattice.is_dict(vtype) or gimple_ctypes.TypeLattice.is_set(vtype) or gimple_ctypes.TypeLattice.is_double(vtype))
                          or gimple_ctypes.TypeLattice.ends_in_star(vtype)):
        _kind = vtype
    _prev_vt = gen._dict_val_types.get(key)
    _seen_key = (_as_str(gen.current_func_name), _as_str(key))
    if _kind == 'none':
        gen._dict_none_seen.add(_seen_key)
    if _kind == 'none' and _prev_vt is None:
        # The only thing this dict is known to hold is `None`, and the store
        # boxed it (kind 'n'). 'mixedbox' is the answer that makes a read
        # take the boxed accessor and `d[k] is None` ask the slot's kind
        # instead of comparing the word with 0 (stage 5c).
        gen._dict_val_types[key] = 'mixedbox'
        return 'mixedbox'
    if _kind is None:
        return None
    # The join itself — including the `int64_t`-beside-a-struct-pointer rule
    # (a recorded `int64_t` is the STORAGE default, not evidence, so a struct
    # pointer replaces it; otherwise `players["ann"].win()` lost its class
    # method, classes/15) — lives in `exprtypes.dict_store_kind_join`, because
    # Phase 1.7's global store-hit join must reach the identical answer for a
    # module-level dict. What stays here is the per-function ordering this
    # path and only this path has: the `None`-seen bookkeeping.
    _joined_vt = gimple_exprtypes.dict_store_kind_join(_prev_vt, _kind)
    if _seen_key in gen._dict_none_seen and _joined_vt not in (None, 'none'):
        # A boxed `None` is one of the kinds this dict holds: only that
        # fact makes the None convention the box (see
        # `_DICT_VAL_MIXEDBOX_MARKER`).
        _joined_vt = 'mixedbox'
    gen._dict_val_types[key] = _joined_vt
    return _joined_vt


def _note_global_dict_store(gen, target_obj, vtype: str) -> None:
    """Record a dict store's value type under the SOURCE name of a module-scope
    dict receiver.

    A bare read of a module global loads its field into a FRESH temp
    (`_lower_IdentExpr`), so a record keyed by the store's lowered temp is
    never seen by the next `d[k]` read. `_lower_IdentExpr` copies
    `_dict_val_types[<source name>]` onto every such temp, which is the
    channel a later read uses. Keyed by name only when the bare name really
    reads a global (`bare_global_read_plan`), so a local dict is untouched.
    """
    if (isinstance(target_obj, IdentExpr)
            and msh.bare_global_read_plan(gen, target_obj.name)[0]):
        gen._dict_val_types[target_obj.name] = vtype


def _note_global_store_types(gen, tname: str, vtype: str, v: str,
                             value_node=None) -> None:
    """Carry a value stored into a module global's type knowledge forward to
    the global's NAME, so the read path can dispatch on the container it
    really holds.

    Both arms of "this assignment writes a globals-struct field" — the
    `global x` store inside a function body and the module-level store in
    `_toplevel()` — call this. They were two hand-maintained copies of the
    same three facts, and they had already drifted: the `_in_toplevel_gen`
    arm carried the `_actual_types` propagation and the `_func_declared_
    globals` arm did not, so a `global N = <list>` followed by a read of `N`
    in the same function read the boxed `int64_t` back with no kind at all.

    `_actual_types` is the whole point. Without it a boxed `MojoDict *` /
    `MojoList *` stored in a global loads back as a plain `int64_t` and the
    subscript dispatch falls through to the generic `MojoList *` cast path
    (BUG-2026-044). With it, `_lower_IdentExpr`'s global-read arm copies the
    name's entry onto the read-back temp, which is what lets the next line
    slice a list that the previous line made a list.

    The CALLABLE return-type tables are the fourth fact, and both arms need
    it for the same reason both arms need `_actual_types`: this function
    RETURNS right here, so without the carry every store to a
    `global`-declared name returns with all three tables still keyed on the
    RHS TEMP rather than on the global's name. A module-level
    `f = lambda: False` reached through either arm then printed `0` — the
    `_func_declared_globals` arm's copy of this was the one that existed
    first, and the `_in_toplevel_gen` arm is where an ordinary module-level
    `f = lambda: False` goes, so it is the one a real program hits. See
    `ginf.carry_callable_ret_types`.
    """
    if gimple_ctypes.TypeLattice.is_dict(vtype):
        if v in gen._dict_val_types:
            gen._dict_val_types[tname] = gen._dict_val_types[v]
            if v in gen._dict_nested_val_types:
                gen._dict_nested_val_types[tname] = gen._dict_nested_val_types[v]
        # An EMPTY `{}` initialiser is a storage default, not evidence of an
        # int64 value type. When Phase 1.7's store-hit join already recorded
        # the global dict's value type (`_global_dict_val_types`, e.g. a
        # function stores `d["x"] = 2.5`), seed the name from that instead:
        # otherwise the module-level read after the function call saw the
        # default int64 and took the boxed subscript accessor, casting the
        # box word to double. Mirrors the list arm above.
        if (_as_str(tname) in gen._global_dict_val_types
                and value_node is not None
                and _is_empty_container_literal(value_node)):
            gen._dict_val_types[_as_str(tname)] = \
                _as_str(gen._global_dict_val_types[_as_str(tname)])
        # ...and the KEY DOMAIN, for the same reason and by the same route: a
        # later `d.keys()` reads the global back into a fresh temp
        # (`_lower_IdentExpr` copies this entry onto it), and without it an
        # int-keyed global would hand out text keys.
        if v in gen._dict_key_types:
            gen._dict_key_types[tname] = gen._dict_key_types[v]
    elif gimple_ctypes.TypeLattice.is_list(vtype):
        if v in gen._elem_types:
            # An EMPTY literal (`seen = []`) is a storage default, not evidence
            # of the element type. When the global already has one on record
            # (a function's append refined it: `global seen` / lambda appends,
            # recorded in `_global_elem_types` by `_refine_list_elem`), the
            # store keeps that record; otherwise the module-level read takes
            # the int walker over the string pointers appended later. The
            # toplevel store is lowered after the function bodies, so the
            # refinement is already on record when it runs.
            if (tname in gen._global_elem_types and value_node is not None
                    and _is_empty_container_literal(value_node)):
                _elem_put(gen, tname, gen._global_elem_types[tname])
            else:
                _elem_put(gen, tname, gen._elem_types[v])
            if v in gen._nested_elem_types:
                gen._nested_elem_types[tname] = gen._nested_elem_types[v]
    if v in gen._actual_types:
        gen._actual_types[tname] = gen._actual_types[v]
    # ...and a SET value's element kinds (`note_set_elem_kind`): the literal
    # temp `s = {None}` carries the 'n' row, and without carrying it onto
    # the global's NAME the read-back temp minted for `for x in s` has no
    # row and `set_may_contain_none` answers False (module-scope None set
    # iterated as the int 0). Share the row object, the same aliasing
    # `carry_value_info` uses for a bound local; a store whose value has no
    # set row replaces the global's old value, so clear the stale row.
    if v in gen._set_elem_kinds:
        gen._set_elem_kinds[tname] = gen._set_elem_kinds[v]
    else:
        gen._set_elem_kinds.pop(tname, None)
    # ...and a TUPLE value's per-slot record. A module-level `t = ({...}, 3)`
    # is lowered as a tuple temp `v`, and the global's field is then a boxed
    # word; without this carry the name has no slot kinds, so `a, b = t`,
    # `t[0]` and `f(*t)` read the dict slot as a plain word and print its
    # ADDRESS (or pack it wrongly). The store REPLACES the global's value, so
    # a store whose value carries no record must clear the name's old one
    # rather than leave the previous tuple's slots describing this value.
    # Same rule the read-back arm in `_lower_IdentExpr` follows.
    for _tbl in (gen._tuple_slot_types, gen._tuple_slot_tagged,
                 gen._elem_tuple_slots):
        if v in _tbl:
            _tbl[tname] = _tbl[v]
        else:
            _tbl.pop(tname, None)
    # …and the container KIND itself, which the two arms above do not cover
    # because they are about the value's ELEMENT / VALUE type and a `|` result
    # may have neither: `_dict_union_val_type` propagates only an AGREEMENT
    # between the two operands' dict-value types, so `e = {}; d = {'PATH':
    # '/a'}; m = e | d` merges a dict of strings with a dict of NOTHING and
    # records no value type at all. The kind needs no such agreement — the
    # RHS's own lowered type IS the answer — and without it the global reads
    # back with no kind whatsoever, so `print(m)` formatted the boxed
    # `MojoDict *` with `%s` and printed its address.
    #
    # `setdefault`, because an earlier pass's own conclusion for this name (a
    # parameter usage guess, say) is not something a store site may overturn.
    if (gimple_ctypes.TypeLattice.is_set(vtype) or gimple_ctypes.TypeLattice.is_dict(vtype) or gimple_ctypes.TypeLattice.is_list(vtype)):
        gen._actual_types.setdefault(tname, vtype)
    elif (isinstance(vtype, str) and gimple_ctypes.TypeLattice.ends_in_star(vtype)
            and vtype[:-2] in getattr(gen, '_intu_prereg_structs', ())):
        # An in-TU iterator-factory wrapper stored into a module global
        # (`z = enumerate(x)` at module level after the lift). The
        # setdefault above deliberately cannot reach it (the kind list is
        # the three runtime containers), and the `v in _actual_types`
        # propagation at the top recorded nothing either, because the
        # factory dispatch returns the wrapper pointer's own ctype for its
        # temp without registering an overlay entry. Without a record the
        # read-back stays a boxed int64_t, the print/len/list consumers see
        # no pointer kind, and a module-level `print(z)` repr'd the struct
        # header as a garbage list (measured: test_gimple_runner's
        # gimple_global_from_enumerate_call printed nothing). Assignment,
        # NOT setdefault, on purpose: any earlier pass's conclusion for the
        # name is the pre-pass's static `MojoList *` table guess — stale for
        # exactly this value — and the emitted ctype is ground truth, the
        # same trust rule as the plain-AssignStmt first-bind fix below.
        gen._actual_types[tname] = vtype
    # The same carry, for the same reason, one table over: "this value is a
    # plain integer" (`gen._int_word_vals`) has to survive the store or a
    # module-level key is asked of the runtime's range-only discriminator,
    # which calls every positive int64 in [2^31, 2^47) a `char *` — so
    # `K = 3000000000` at module scope followed by `d[K] = 1` on the next
    # line was a `strcmp` of address 3000000000. Same `discard`-on-unknown
    # discipline as `_track_pointer_actual_type`, which is why `K = "s"` on
    # the next line still clears it rather than leaving a stale record.
    # See bugs/RUNTIME_int64_key_above_2gb_dereferenced_as_pointer.md.
    if gen._word_is_int_word(v):
        gen._word_mark_int_word(tname)
    else:
        gen._word_unmark_int_word(tname)
    # …and the None-convention facts of the stored WORD, the same hop the
    # int-word proof above takes: a field read marks its temp (`maybe_none`
    # for a field some store gives `None` to -- `emit_exprs._lme_struct_field`
    # -- `refs_none` beside it for a refs field), and this function RETURNS
    # right here, so without the carry the globals-struct store loses them
    # and the read mints a fresh temp with none: the toplevel
    # `x = g.sol; if x:` read the shared None BOX's address as truthy
    # (bugs/mid/CODEGEN_none_in_word_field_reads_true) while the same store
    # inside a function kept the mark through the store's `_copy`/carry.
    # Both facts travel together and are never cleared here: the read side's
    # `is None` union arm needs `refs_none` beside `maybe_none` to stay
    # sound for a refs field's bare-0 None, and a kept mark answers every
    # later word by kind (`mojo_truthy_word` / `mojo_word_is_none`), which
    # is correct for whatever the name is rebound to -- the same add-only
    # rule the local path's carry follows.
    if gen._word_is_maybe_none(v):
        gen._word_mark_maybe_none(tname)
    if gen._word_is_refs_none(v):
        gen._word_mark_refs_none(tname)
    ginf.carry_callable_ret_types(gen, v, tname)
    ginf.carry_callable_ret_from_call(gen, value_node, tname)
    # A bound METHOD stored into a module global. The globals-struct FIELD is
    # `int64_t` (`_global_dst_ctype`), whatever the value's own type is, so the
    # call site's `_get_actual_type` has nothing to dispatch on, routes the
    # call to `mojo_fnptr_call_N`, and that helper calls the RAW method symbol
    # with no `self` — a call with the wrong arity, which happened to print
    # `1` for `f = m.truthy; print(f())` rather than crash. The identical
    # spelling bound to a LOCAL is right, because there the destination keeps
    # its `MojoBoundMethod *` type.
    #
    # The kind is known here and nowhere else: `_bound_method_ret_types` holds
    # a `MojoBoundMethod *` and nothing else, and the carry just above put
    # `tname` in it precisely when this value is one. So the presence of that
    # entry IS the answer, and it goes in the same `_actual_types` overlay the
    # local path already consults (see `_lower_call`'s
    # `_get_actual_type(_fname_var_ctype, fname_raw) ==
    # 'MojoBoundMethod *'` guard). Keyed on `tname`, not on `v`: the RHS temp
    # is a per-function name that recycles, and a stale entry on it is
    # exactly the bug class this table's own comment warns about. Harmless
    # when the field really is a `MojoBoundMethod *`, because `_get_actual_type`
    # only consults `_actual_types` for an `int64_t`-declared slot.
    if gimple_ctypes.TypeLattice.is_bound_method(vtype) and tname in gen._bound_method_ret_types:
        gen._actual_types[tname] = 'MojoBoundMethod *'
    # …and the WHOLE-PROGRAM half of the same fact. `carry_callable_ret_types`
    # writes the per-function tables, which are keyed by the lowered VALUE, and
    # this function RETURNS right here — so a store into a globals-struct field
    # loses them the same way. A call through `_root_globals.<name>` still
    # knows the NAME, which is what `_note_global_callable_store` is keyed on.
    ginf._note_global_callable_store(gen, tname, v)
    _note_global_generator_store(gen, tname, vtype, v)
    _note_global_slot_kinds(gen, tname, v)


def _note_global_slot_kinds(gen, tname: str, v: str) -> None:
    """Remember the element kinds of a value stored into a module global, keyed by
    the GLOBAL'S name. A global read mints a fresh temp, so the per-value tables
    (`_maybe_kinds_vals`, `_elem_types`, `_struct_slot_kinds`) that the
    subscript and loop lowerings consult are gone by then. Without this a
    mixed list held in a global read its doubles' bits as ints (`b = a[:]` at
    module scope printed `4612811918334230528`). The record is the last store's;
    a read compiled before any store has no record, as before.
    """
    info = {}
    if gen._word_has_slot_kinds(v):
        info['mk'] = True
    if v in gen._elem_types:
        info['et'] = gen._elem_types[v]
    if v in gen._struct_slot_kinds:
        info['sk'] = gen._struct_slot_kinds[v]
    if info:
        gen._global_slot_info[tname] = info
    else:
        gen._global_slot_info.pop(tname, None)


def _note_global_generator_store(gen, tname: str, vtype: str, v: str) -> None:
    """Record which compiled generator/coroutine a module global was bound to,
    so a later read of the global can be driven as that generator.

    The local path carries `_generator_var_api` from the call's SSA temp onto
    the assigned variable's name (see the `g = counter(3)` carry in the
    AssignStmt path). A global store returns before that carry, and reading a
    global mints a fresh temp, so every consumer of a module-level generator
    (`g.close()`, `next(g)`) found no api and refused — most visibly
    `_collections_abc`'s `_coro = _coro(); _coro.close()`, which the bug
    roadmap records as the first module rejection of 17 stdlib build rows.

    A name is trusted only while its binding is ONE fact, because a wrong api
    is not a refusal, it is another generator's resume/value ABI. So any of
    these POISON the name, which then keeps the old refusal:

    * a store from inside a function body. Every function body is emitted
      before `_toplevel`, so this is always seen before the toplevel read it
      would invalidate;
    * a toplevel store of a different generator (different `base`), or of
      anything with no known generator api, over a name already tracked.

    A first store of `None`/an int is NOT a poison — `g = None` then
    `g = gen()` is the lazy-init shape and the second store is the binding a
    later read sees. The residual a static answer cannot close is a read that
    PRECEDES a later toplevel rebinding to a different generator in a loop
    body; it is the same trade the local path already makes.
    """
    # Keyed by the DEFINING module, so a same-bare-name global of another
    # module (the tables are shared across the whole compile) is a different
    # fact. See `ginf.global_generator_key`.
    key = ginf.global_generator_key(
        gimple_ctypes._c_field_name(gen._current_module_ctx or "root"), tname)
    if key in gen._global_generator_api_poisoned:
        return
    if not gen._in_toplevel_gen:
        gen._global_generator_api_poisoned.add(key)
        return
    api = None
    if gimple_ctypes.TypeLattice.is_generator(vtype) and v in gen._generator_var_api:
        api = gen._generator_var_api[v]
        # The handle is about to live in a module global: whatever drains
        # it later does so through a fresh read-back temp (marked False at
        # the read site), never through this one — so no consumer of this
        # temp may destroy it either (see _generator_value_owned).
        gen._generator_value_owned[v] = False
    if api is None:
        if key in gen._global_generator_api:
            gen._global_generator_api_poisoned.add(key)
        return
    if key in gen._global_generator_api:
        known = gen._global_generator_api[key]
        if known['base'] != api['base']:
            gen._global_generator_api_poisoned.add(key)
        return
    gen._global_generator_api[key] = api


def _tagged_opt_is_some_expr(gen, value_node, target_node, ot, ov, op,
                             struct_name, safe_field):
    """PART 6 (2026-10-22, family C): the C expression for the `is_some`
    side-band of a tagged-Optional field STORE. The word store already
    happened; this answers the tag:
      - a None RHS stores None -> '0';
      - an `Optional[...]` constructor: a value arg wraps Some -> '1', an
        empty call is None -> '0';
      - a `.copy()` on a READ OF THE SAME TAGGED FIELD (the spliced copy
        constructor `self._x = copy._x.copy()`) -> the bare source-field
        expression (a raw-word `!= 0` would mis-tag Some(0));
      - anything else is a value store (an element, `next(...)`, a
        fieldwise-init parameter holding `Optional(element)`): always
        Some -> '1'. A stored Optional-typed value word that is genuinely
        None or Some(0) is the documented value-level boundary (the raw
        word carries no tag across a call boundary); no measured spliced
        body stores one.

    The RETURN VALUE is consumed by the caller as a GIMPLE operand, so it
    is either the single-digit constant '0'/'1' or a bare component-ref
    expression — never parenthesized: a `__GIMPLE`-tagged function's body
    must already BE valid raw GIMPLE, where a parenthesized expression is
    a hard frontend error ("expected expression before '(' token") and a
    cast may not sit directly on a component ref (see `_new_val`'s own
    docstring for the measured negative-literal analogue). The caller
    routes the value through a same-type `_Bool` temp before the plain
    field store, the one shape gimple's verifier accepts."""
    v = value_node
    if isinstance(v, NoneLiteral):
        return '0'
    if isinstance(v, IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(v.name):
        return '0'
    if isinstance(v, CallExpr):
        _fn = v.func
        _fn_name = None
        if isinstance(_fn, IdentExpr):
            _fn_name = _fn.name
        elif isinstance(_fn, MemberExpr):
            _fn_name = _as_str(_fn.member)
        if _fn_name == 'Optional':
            return '1' if getattr(v, 'args', None) else '0'
        if (isinstance(_fn, MemberExpr) and _fn_name == 'copy'
                and isinstance(_fn.obj, MemberExpr)
                and _as_str(_fn.obj.member) == target_node.member):
            # `copy.<field>.copy()` — copy the source field's side-band.
            _st, _sv = gen.lower_expr(_fn.obj.obj)
            _sf = gimple_ctypes._safe_field(_as_str(_fn.obj.member))
            return f"{_sv}{op}{_sf}_is_some"
    return '1'


def _lower_out_param_store(gen, node) -> bool:
    """`r = value` where `r` is an `out` parameter of the function being
    emitted: the caller owns the object, so copy the value's contents into it
    rather than rebinding the local pointer (which the caller never sees).
    Struct results only (`Name *`); returns False for anything else."""
    _cur = getattr(gen, '_current_func_node', None)
    if _cur is None or not isinstance(node.target, gimple_ctypes.IdentExpr):
        return False
    _tn = _as_str(node.target.name)
    # `out self` (a constructor or method result) is not a free-function out
    # parameter; leave it on the path it already has.
    if _tn == 'self' or (getattr(_cur, 'param_convs', None) or {}).get(_tn) != 'out':
        return False
    # Free functions only: a method's own `out` results are not handled here.
    if not any(st is _cur for st in (getattr(gen, '_current_module_stmts', None) or [])):
        return False
    _vct, _vav = gen.lower_expr(node.value)
    _vb = _as_str(_vct)
    if not gimple_ctypes.TypeLattice.ends_in_star(_vb) or _vb[:-2].strip() not in gen.struct_field_types:
        return False
    # The parameter must itself be declared as that struct: a generic result
    # (`out task: Task[...]`) whose C slot is a word is not a pointer to it.
    _ann = None
    for _p in (getattr(_cur, 'params', None) or []):
        if _as_str(_p[0]) == _tn and len(_p) > 1 and not _ann_absent(_p[1]):
            _ann_full = _as_str(_p[1]).strip()
            # A generic annotation (`Task[...]`) elaborates to a word, not a pointer.
            _ann = None if '[' in _ann_full else _ann_full
    if _ann != _vb[:-2].strip():
        return False
    build.assign(gen, f'*{gen._c_names.get(_tn, _tn)}', f'*{_vav}')
    return True


def _ost_opaque_list_store(gen, obj_v: str, idx_v: str, vtype: str, v: str,
                           it: str) -> None:
    """`<opaque word>[i] = v` as a MojoList element store.

    One spelling for the three call sites that make this decision (a static
    list, the runtime dispatch's list arm, and nothing else), so the element
    type / accessor choice cannot drift between them. `obj_v` is an int64_t
    word holding the list pointer; `it` is the key's lowered C type, unused
    here but kept in the signature so the two halves of the store pair are
    interchangeable at a call site (see `_ost_opaque_dict_store`)."""
    ip = gen._new_temp('int64_t')
    gen._cast_into(ip, 'int64_t', f"{obj_v}")
    lp = gen._coerce_to_type('int64_t', 'MojoList *', ip)
    idx64 = gen._cast('int64_t', idx_v)
    # Get element type from the nested list
    # First try _elem_of, then check _nested_elem_types, then default to int64_t
    elem = gen._elem_of(obj_v)
    if not elem or gimple_ctypes.TypeLattice.is_word(elem):
        if obj_v in gen._elem_types:
            elem = gen._elem_types[obj_v]
        elif obj_v in gen._nested_elem_types:
            elem = gen._nested_elem_types[obj_v]
    elem = elem or 'int64_t'
    vtype, v = _opt_elem_value(gen, vtype, v, elem)
    suf = _list_store_suffix(gen, vtype, elem, v)
    ev_cast = gen._cast_for_list(vtype, v, suf)
    _note_list_store_kinds(gen, obj_v, elem, vtype, v, suf)
    gen._rt_void(f"mojo_list_set_{suf}", [f"{lp}", f"{idx64}", ev_cast])


def _ost_opaque_dict_store(gen, obj_v: str, idx_v: str, vtype: str, v: str,
                           it: str, value_node, target_obj, key_node=None) -> None:
    """`<opaque word>[k] = v` as a MojoDict value store.

    The ONE store the statically-typed dict arm also uses
    (`_emit_dict_int_value_store`); only the dict handle is a coerced int
    here. It also records the module-global store's value type — a
    module-scope dict is boxed as int64_t, so its store comes through THIS
    shape and not the typed one, and without the record a later read of the
    same global prints the stored double's bits.

    `key_node` is the key EXPRESSION, passed on to `_char_to_cstr` so a bool
    key records its OBJECT (`_DictSlot.keybool`) — the word is an integer 1 at
    this point and nothing else can tell."""
    ip = gen._new_temp('int64_t')
    gen._cast_into(ip, 'int64_t', f"{obj_v}")
    dp = gen._coerce_to_type('int64_t', 'MojoDict *', ip)
    _, key_tmp = gen._char_to_cstr(it, idx_v, True, True, key_node)
    gen._emit_dict_int_value_store(dp, 'char *', key_tmp, vtype, v, value_node)
    if isinstance(target_obj, IdentExpr) and msh.bare_global_read_plan(gen, target_obj.name)[0]:
        _gjoined = _join_dict_store(gen, _as_str(target_obj.name), value_node, vtype)
        if _gjoined is not None:
            _note_global_dict_store(gen, target_obj, _gjoined)
        # ...and the KEY DOMAIN, on the same route: the receiver reads back as a
        # boxed word, so the only name a later `d.keys()` can find is the
        # global's. `it`/`idx_v` are the key operand's pre-conversion type and
        # value, which is what the domain is decided from.
        gen._join_dict_key(_as_str(target_obj.name), None, it, idx_v)


def _gen_stmt_AssignStmt(gen, node: gimple_ctypes.AssignStmt) -> None:
    # `self = <value>` inside a constructor is a WHOLE-VALUE reinitialization
    # of the `out self` parameter, not a rebinding of one local to another
    # object. `self` is a `StructName *` parameter here, so the ordinary
    # local-assignment path emitted `self = <new struct>;` — the caller's
    # object was never touched and every later field read saw its original
    # (zeroed) storage. Measured on master (2026-12-09) with three programs
    # real Mojo answers `7` to and this compiler answered `0` to (pinned by
    # test_self_assign_in_init.py): a construction (`self = A()`), a copy
    # ctor (`self = copy` with `copy: Self`), and a local of the receiver's
    # own type (`var t = P(); ...; self = t` — the std/utils/index.mojo:231
    # spelling). Mojo's `self` is a reference in every method, so a
    # same-struct assignment writes THROUGH it. Scoped to `__init__` because
    # that is where the stdlib spells a receiver store this way, AND to a
    # parameter the source declares `out self`: a Python-family class's
    # `__init__(self, ...)` has a plain (no-convention) self, where `self =
    # ...` IS an ordinary local rebinding (measured 2026-12-09: without the
    # conv check, `class Foo: def __init__(self, v): self = Foo()` flipped
    # from rebind to pointee-copy).
    _cur_fn = getattr(gen, '_current_func_node', None)
    if (isinstance(node.target, gimple_ctypes.IdentExpr)
            and _as_str(node.target.name) == 'self'
            and '__init__' in _as_str(gen.current_func_name or '')
            and _cur_fn is not None
            and _as_str((getattr(_cur_fn, 'param_convs', None)
                         or {}).get('self') or '') == 'out'
            and gimple_ctypes.TypeLattice.ends_in_star(
                gen.var_types.get('self'))):
        # `var_types` holds interned `Type` objects (stage 4); every text
        # edge reads the spelling through `_elem_name` (mojo/middle/types.py).
        _self_t = _elem_name(gen.var_types['self'])
        _val = getattr(node, 'value', None)
        _is_ctor = isinstance(_val, gimple_ctypes.CallExpr)
        if not _is_ctor and isinstance(_val, gimple_ctypes.IdentExpr):
            # A local or parameter already typed as this struct (`self =
            # other` with `other: Self`) is a value copy too. (An older base
            # also missed a local whose DECLARED C type eroded to `int64_t`
            # — the `var t = Self()` shape; master's VarDecl declares such a
            # local as the struct pointer, so it is recognized here.)
            _vt = _elem_name(gen.var_types.get(_as_str(_val.name)) or '')
            _va = gen._get_actual_type(_vt, _as_str(_val.name))
            _is_ctor = (_vt == _self_t or _as_str(_va) == _self_t)
        if _is_ctor:
            _rv_t, _rv_v = gen.lower_expr(node.value)
            # The erased constructor call's own result is recorded as
            # `int64_t` (its value is the struct pointer, boxed) — coerce it
            # to the self type, exactly the cast the ordinary local-
            # assignment path used, and then copy the pointee instead of
            # rebinding the parameter. `_ensure_local` copies the `self`
            # pointer into a register temp (GIMPLE wants registers on the
            # RHS), and the copy through IT reaches the caller's object.
            _dst = gen._ensure_local(_self_t, 'self')
            _sv = gen._new_temp(_self_t)
            gen._safe_coerce_emit(_as_str(_rv_t), _self_t, _rv_v, _sv)
            build.assign(gen, f'*{_dst}', f'*{_sv}')
            return
    if _lower_out_param_store(gen, node):
        return
    # `globals()[key] = value` at module scope: a store through the module's
    # namespace dict, which in the compiled path IS the `_<mod>_globals`
    # struct. Lowered to a name dispatch over the statically-known module
    # names (the same set `globals()` itself snapshots) — see
    # `emit_infra.lower_module_globals_setitem`. Must run before the generic
    # subscript store, which would only mutate the snapshot's temporary dict
    # (and would never see a live view of the module).
    if (isinstance(node.target, gimple_ctypes.SubscriptExpr)
            and ginf.is_module_globals_call(gen, node.target.obj)):
        ginf.lower_module_globals_setitem(gen, node)
        return
    # Box tracking (part 4, further, test_python_object): a box-producing
    # VALUE records its target local (`c = a / b` makes c a box — a
    # truediv result, so a double-bits one too) for later binary-op
    # dispatch. Purely a set write: no emission, no early return.
    if (isinstance(node.target, gimple_ctypes.IdentExpr)
            and getattr(node, 'value', None) is not None):
        # Try to record as comptime binding (alias/local alias bindings
        # not always visible to comptime folding)
        try:
            _ct_target = _as_str(node.target.name) if hasattr(node.target, 'name') else _as_str(node.target)
            _ctv = gen._eval_const(node.value)
            # Only a string or a truthy value is recorded. Self-built, a folded
            # zero and "did not fold" are the same word, so no test may tell them
            # apart. And `_ctv` is never rebound to None: that makes the
            # compiled `is not None` take the raw 0 of "did not fold" for a
            # value, and every such local was then recorded as 0.
            # `folded_truth_state`, not `bool(_ctv)`: compiled, that was
            # `_ctv != 0`, true for a boxed False, so `x = False` was recorded
            # here and only the self-built compiler folded later reads of `x`.
            _record = (isinstance(_ctv, str)
                       or comptime_eval.folded_truth_state(_ctv) == 1)
            if not _record and _ct_target in getattr(gen, '_comptime_propagated', ()):
                del gen._comptime_vals[_ct_target]
                gen._comptime_propagated.discard(_ct_target)
            if _record:
                if hasattr(gen, '_comptime_vals'):
                    if isinstance(_ctv, str):
                        if hasattr(gen, '_comptime_str_names'):
                            gen._comptime_str_names.add(_ct_target)
                    gen._comptime_vals[_ct_target] = _ctv
                    # BUG-2026-035: this record is the POST-STORE value of a
                    # RUNTIME local (a constant-propagation cache for comptime
                    # asserts/diagnostics), not a comptime binding — record
                    # the name so `_eval_const_int_fold` declines any fold
                    # that reads it as an operand value. Without the record,
                    # `for _ in range(40): x = x * 3` constant-folded its own
                    # loop body (the store recorded x=3 before the RHS was
                    # lowered, and the fold consumed 3 as x's value). The
                    # table is declared in GimpleGen.__init__, never lazily.
                    gen._comptime_propagated.add(_ct_target)
            else:
                # Follow alias chain
                _rhs = node.value
                if isinstance(_rhs, gimple_ctypes.IdentExpr):
                    _rhs_name = _as_str(_rhs.name)
                    if hasattr(gen, '_comptime_vals') and _rhs_name in gen._comptime_vals:
                        _aliased = gen._comptime_vals[_rhs_name]
                        if isinstance(_aliased, str) or bool(_aliased):
                            gen._comptime_vals[_ct_target] = _aliased
                            # Same record for the alias copy: `_ct_target` is
                            # a runtime local too, whatever value it copied.
                            gen._comptime_propagated.add(_ct_target)
        except Exception:
            pass
        _bx, _dbl = _py_box_expr(gen, node.value)
        if _bx:
            gen._pybox_vars.add(node.target.name)
            if _dbl:
                gen._pybox_double_vars.add(node.target.name)
            else:
                gen._pybox_double_vars.discard(node.target.name)
        elif (node.target.name in getattr(gen, '_pybox_vars', ())
                and type(node.value).__name__ == 'IntLiteral'):
            # A tracked box local rebound to a plain int literal holds a
            # raw number word (never double bits) — clear a stale flag.
            gen._pybox_double_vars.discard(node.target.name)
    if isinstance(node.target, gimple_ctypes.IdentExpr) \
            and getattr(node, 'value', None) is not None:
        _record_bool_valued(gen, node.target.name, node.value)
        # Track frozendict.fromkeys assignment
        try:
            _rhs = node.value
            if isinstance(_rhs, gimple_ctypes.MemberExpr) and isinstance(_rhs.obj, gimple_ctypes.IdentExpr):
                if _rhs.obj.name == 'frozendict' and _rhs.member == 'fromkeys' and not gen._locally_binds_name(_rhs.obj.name):
                    gen._frozendict_fromkeys_callables.add(node.target.name)
                    try: gen._frozendict_fromkeys_callables.add(gen._cname(node.target.name))
                    except Exception: pass
            elif isinstance(_rhs, gimple_ctypes.MemberExpr) and isinstance(_rhs.obj, gimple_ctypes.IdentExpr):
                if _rhs.obj.name in ('dict', 'OrderedDict') and _rhs.member == 'fromkeys' and not gen._locally_binds_name(_rhs.obj.name):
                    gen._dict_fromkeys_callables.add(node.target.name)
                    try: gen._dict_fromkeys_callables.add(gen._cname(node.target.name))
                    except Exception: pass
        except Exception:
            pass
    if (isinstance(node.target, gimple_ctypes.IdentExpr)
            and getattr(node, 'value', None) is not None and len(gen._frames_mods) > 0):
        if gmp._is_frame_expr(gen, node.value):
            gen._frame_vars.add(_as_str(node.target.name))
        else:
            gen._frame_vars.discard(_as_str(node.target.name))
    if (isinstance(node.target, gimple_ctypes.IdentExpr)
            and getattr(node, 'value', None) is not None
            and _try_bind_iter_cursor(gen, node.target.name, node.value)):
        return
    if (isinstance(node.target, gimple_ctypes.IdentExpr)
            and getattr(node, 'value', None) is not None
            and _maybe_narrow_genexp_local(gen, node.target.name, node.value)):
        return
    # Tuple unpacking: a, b, c = x, y, z  (targets may nest: (a,b),(c,d) = ...)
    # A list-pattern target (`[a] = ...`, `[a, b] = ...`) is the same
    # construct with the other Python spelling — identical `.elements`
    # shape — and is decomposed by the identical logic below.
    if isinstance(node.target, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)):
        targets = node.target.elements
        # Extended unpacking: one target may be starred (`*row, last =
        # data` / `first, *rest = data` — real Python syntax, parses as
        # UnaryOp(op='*', operand=<real target>) inside `elements`, see
        # fire_compiler.py). The starred target collects whatever's
        # left over after the non-starred targets on either side have
        # each claimed one element — mirrors the interpreter's
        # identical before/star/after split in myinterpreter.py's
        # _assign_target. Scoped to a MojoList*-typed RHS (the
        # realistic real-world shape, e.g. Tools/c-analyzer's
        # `*row, declaration = _render_known_row(decl)`); a starred
        # target against a literal tuple RHS is rare enough in real
        # source to leave unhandled here (falls through unchanged,
        # same honest-if-unsupported posture as before this fix for
        # that narrower shape).
        # `-1`, not `None`: an index-0 star (`*init, last = xs`) is the word 0,
        # and `0 is not None` is false self-hosted (None and 0 share bits), so
        # the starred target was lowered as a plain 2-target unpack.
        _star_idx: int = -1
        for _si in range(len(targets)):
            _t = targets[_si]
            if isinstance(_t, gimple_ctypes.UnaryOp) and _t.op == '*':
                _star_idx = _si
                break
        if _star_idx >= 0:
            vtype, v = gen.lower_expr(node.value)
            # A starred unpack of a NAMEDTUPLE would materialize the struct
            # pointer as a list and fail at RUN time ("TypeError: object is not
            # iterable", measured); the class has named fields and no tuple
            # protocol, so refuse it by name like every other tuple operation
            # on one. The plain `a, b = nt` form IS lowered (field reads, see
            # `_unpack_namedtuple_fields`).
            ggc._refuse_namedtuple_tuple_use(gen, vtype, 'unpacking')
            # DESIGN.html R1/R5: shares _materialize_as_list with all()/
            # any()/enumerate()/*.join() - `*a, b = some_dict` is real
            # Python (unpacks the dict's keys).
            lp = gen._materialize_as_list(vtype, v)
            before, after = targets[:_star_idx], targets[_star_idx + 1:]
            star_target = targets[_star_idx].operand
            n_before, n_after = len(before), len(after)
            # `a, *b, c = xs` needs at least one element per non-starred target
            # (CPython raises ValueError from the unpack itself, not from the
            # slice); the starred remainder then takes whatever is left.
            _unpack_len_guard(gen, 'MojoList *', f"{lp}", n_before + n_after, mode=2)
            elem_type = gen._elem_of(lp)
            suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, lp))
            set_et = elem_type if elem_type != 'unknown' else 'int64_t'
            for i, tgt in enumerate(before):
                idx64 = gen._cast('int64_t', f"{i}")
                sev = gen._rt_call(set_et, f"mojo_list_get_{suf}", [f"{lp}", f"{idx64}"])
                gen._assign_target(tgt, set_et, sev)
            total = gen._rt_call('int64_t', 'mojo_list_len', [f"{lp}"])
            star_start = gen._cast('int64_t', f"{n_before}")
            # GIMPLE (-fgimple) requires both operands of a binary expr to
            # have the identical type, so each literal operand must go
            # through its own int64_t temp — a bare C `int` literal next to
            # an int64_t SSA name is a hard gcc verifier error ("type
            # mismatch in binary expression"), not a warning.
            n_after64 = gen._cast('int64_t', f"{n_after}")
            star_stop = gen._binop('int64_t', total, '-', f"{n_after64}")
            star_v = gen._rt_call('MojoList *', 'mojo_list_slice', [f"{lp}", star_start, star_stop])
            # A slice of a TUPLE is a tuple, but the starred remainder of an
            # unpack target is always a LIST (`*init, last = (5, 6, 7)` gives
            # `init == [5, 6]`), so drop the marker the slice inherited.
            gen._void_call('mojo_list_unmark_tuple', [('MojoList *', star_v)])
            if gen._word_has_slot_kinds(lp):
                gen._word_mark_slot_kinds(star_v)
                if lp in getattr(gen, '_struct_slot_kinds', {}):
                    gen._struct_slot_kinds[star_v] = gen._struct_slot_kinds[lp]
                else:
                    gen._struct_slot_kinds.pop(star_v, None)
                gen._elem_types.pop(star_v, None)
            else:
                _elem_put(gen, star_v, elem_type)
            gen._assign_target(star_target, 'MojoList *', star_v)
            for j, tgt in enumerate(after):
                j64 = gen._cast('int64_t', f"{j}")
                idx64 = gen._binop('int64_t', star_stop, '+', f"{j64}")
                sev = gen._rt_call(set_et, f"mojo_list_get_{suf}", [f"{lp}", f"{idx64}"])
                gen._assign_target(tgt, set_et, sev)
            return
        if isinstance(node.value, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)) \
                and len(node.value.elements) == len(targets):
            # RHS is a tuple/list literal. PYTHON EVALUATES THE WHOLE RHS
            # BEFORE ANY STORE, so every element is lowered into its own
            # value first and only then assigned. Lowering and assigning one
            # pair at a time made `a, b = b, a` emit `a = b; b = a` — the
            # second read saw the NEW `a`, so a swap left both names holding
            # the same value (containers/23: `two two` where CPython prints
            # `two 1`). Same rule for any target whose evaluation reads a
            # name an earlier target writes.
            # Each value must also be SNAPSHOTTED, not just lowered: lowering
            # a bare name yields the name itself (`b`), and assigning that
            # later would still re-read whatever the earlier target stored.
            # `_ensure_local` copies every non-temp into a fresh temp, which
            # is exactly the "evaluate the RHS once" snapshot Python takes.
            _pairs = []
            _none_tis = []
            for _ri, _rhs in enumerate(node.value.elements):
                if gen._is_none_literal(_rhs):
                    # A slot declared with a pointer type has its own None
                    # (the null pointer). The box cast to `char *` is a
                    # non-NULL string of garbage.
                    _tg = targets[_ri]
                    if isinstance(_tg, gimple_ctypes.IdentExpr):
                        # Not declared yet: the type `_assign_target` would
                        # declare it with is the inferred one.
                        _tn = _as_str(_tg.name)
                        _dt = gen.var_types.get(_tn)
                        if _dt is None:
                            _dt = gen._inferred_var_types.get(
                                gen.current_func_name, {}).get(_tn)
                        _dtn = '' if _dt is None else _as_str(_elem_name(_dt))
                        if gimple_ctypes.TypeLattice.ends_in_star(_dtn):
                            _pairs.append((_dtn, gen._cast(_dtn, '0')))
                            continue
                    # `x, y, z = (0, "", None)`: the None slot binds the
                    # shared None BOX — the same value a single `z = None`
                    # does — so `z is None` asks the box's kind and `print(z)`
                    # spells `None`. Binding the bare 0 word (which is also
                    # the integer 0) made the identity test False and printed
                    # `0` (containers/23).
                    _pairs.append(('int64_t', gen._call_expr(
                        'int64_t', 'mojo_box_none', [])))
                    _none_tis.append(_ri)
                    continue
                _et, _ev = gen.lower_expr(_rhs)
                _ev = gen._ensure_local(_et, _ev)
                _pairs.append((_et, _ev))
            for _ti in range(len(targets)):
                gen._assign_target(targets[_ti],
                                   _as_str(_pairs[_ti][0]),
                                   _as_str(_pairs[_ti][1]))
                # The None-bound target is a WORD whose runtime kind is a
                # box, so it is truthy-unknown, not an integer: `in_str = None`
                # in `parts, buf, in_str, depth = [], [], None, 0` is a real
                # shape, and `if in_str:` read the box's ADDRESS as True —
                # the string splitter then never left its "inside a string"
                # state and `containers/14`'s input was never split
                # (test_gimple_runner's gimple_erase_slot_holding_a_string).
                if _ti in _none_tis and isinstance(targets[_ti], gimple_ctypes.IdentExpr):
                    _dyn_word_locals_add(gen, _as_str(targets[_ti].name))
                    # The value this slot binds IS the shared None box, so a
                    # name whose OTHER bindings make it box-holding must read
                    # this one by kind too, exactly as the single-name
                    # `x = None` store marks it (`_keep_tagged_box`'s arm
                    # above). Without the mark `c == in_str` on
                    # `parts, buf, in_str, depth = [], [], None, 0` reached the
                    # comparison's may-be-box coercion with the name still
                    # plain, so the box address was strcmp'd (or handed to
                    # `mojo_cstr_cmp_word`, which answers "not equal" for any
                    # box) and a `;` inside a quoted string was never split.
                    # The mark is the READ side only: which stores box is
                    # `mixed_box_name`'s answer, unchanged here.
                    _cust = _as_str(targets[_ti].name)
                    if ginf.mixed_box_name(gen, _cust):
                        _cust_cn = gen._cname(_cust)
                        gen._word_mark_boxed(_cust_cn)
                        gen._word_mark_tagged(_cust_cn)
        else:
            # RHS is a single iterable — lower it, then index each element
            vtype, v = gen.lower_expr(node.value)
            # A namedtuple value unpacks by FIELD, not by slot (see the
            # helper); every other tuple operation on one is still refused.
            if _unpack_namedtuple_fields(gen, vtype, v, targets):
                return
            ggc._refuse_namedtuple_tuple_use(gen, vtype, 'unpacking')
            # CPython's unpack raises ValueError on a length mismatch instead of
            # reading past the end / dropping the excess (see _unpack_len_guard).
            # A tagged nested generator tuple packs [tag, word] pairs, so the
            # guard must halve the physical list length before comparing
            # (`pairs=True`) when the value is a tagged-gen-tuple box.
            _unpack_len_guard(gen, vtype, v, len(targets),
                              pairs=v in getattr(gen, '_tagged_gen_tuple_locals', ()))
            _slot_tags = gen._tuple_slot_tagged.get(v)
            if _slot_tags is None and isinstance(node.value, gimple_ctypes.CallExpr) \
                    and isinstance(node.value.func, gimple_ctypes.IdentExpr):
                _slot_tags = gen._return_ret_for(
                    _as_str(node.value.func.name), (gen._return_slot_tagged,))
            _skinds = gen._struct_slot_kinds.get(v)
            for i, tgt in enumerate(targets):
                # A slot whose kind is `none` is the shared None box; the
                # target NAME must keep it, so record the name before the
                # bind (which would otherwise `mojo_unbox_plain` it to 0).
                if (_skinds is not None and i < len(_skinds)
                        and _skinds[i] in ('none', 'n')
                        and isinstance(tgt, gimple_ctypes.IdentExpr)):
                    _tnt = getattr(gen, '_tuple_none_targets', None)
                    if _tnt is None:
                        _tnt = set()
                        gen._tuple_none_targets = _tnt
                    _tnt.add(_as_str(tgt.name))
                # _tuple_elem_value resolves an int64_t-boxed tuple handle
                # (a call result — the codegen's own `-> tuple[str, str]`
                # annotated methods return these) to its real MojoList*
                # element type, so char* tuples unpack via get_str instead
                # of reading pointers as int64_t decimals.
                et, ev = gen._tuple_elem_value(vtype, v, i)
                gen._assign_target(tgt, et, ev)
                # A module-scope target is a globals-struct field (declared as a
                # boxed word whatever the slot holds), so the slot's kind has to
                # be carried onto the NAME exactly as a plain store carries it
                # (`_note_global_store_types`), or the read of the name prints
                # the dict's address. Same scope test as `_gen_stmt_AssignStmt`'s
                # module-scope arm.
                if (isinstance(tgt, gimple_ctypes.IdentExpr) and gen._in_toplevel_gen
                        and _as_str(tgt.name) in gen._global_var_types):
                    _note_global_store_types(gen, _as_str(tgt.name), et, ev)
                # Stage 5c: a slot that held a closure whose lifted body
                # returns a scalar beside None (`_return_slot_tagged`) makes
                # the unpacked NAME a tagged callable, so a later `pop_a()`
                # marks its result a tagged word.
                if (_slot_tags and i < len(_slot_tags) and _slot_tags[i]
                        and isinstance(tgt, gimple_ctypes.IdentExpr)):
                    _stn = _as_str(tgt.name)
                    _stn_c = _stn
                    try:
                        _stn_c = _as_str(gen._cname(_stn))
                    except Exception:
                        _stn_c = _stn
                    if gimple_ctypes.TypeLattice.is_bound_method(et):
                        gen._bound_method_tagged.add(_stn)
                        if _stn_c != _stn:
                            gen._bound_method_tagged.add(_stn_c)
                    else:
                        gen._callable_tagged.add(_stn)
                        if _stn_c != _stn:
                            gen._callable_tagged.add(_stn_c)
        return
    # `obj.prop = value` where the receiver's struct defines a `@prop.setter`
    # (renamed `__setprop_<prop>` by `_gmi_rename_property_setters`) is a CALL
    # of that setter, not a field store: the store used to write a field the
    # struct does not have, or be dropped.
    if (isinstance(node.target, gimple_ctypes.MemberExpr)
            and isinstance(node.target.obj, gimple_ctypes.IdentExpr)
            and getattr(node, 'value', None) is not None):
        _sp_t = _var_spelling(gen, node.target.obj.name, '')
        if not gimple_ctypes.TypeLattice.ends_in_star(_sp_t):
            _sp_t = gen.lower_expr(node.target.obj)[0]
        if gimple_ctypes.TypeLattice.ends_in_star(_sp_t):
            _sp_s = gimple_exprtypes._struct_name_of(_sp_t)
            _sp_n = '__setprop_' + _as_str(node.target.member)
            if _sp_n in gen._struct_method_names.get(_sp_s, ()):
                gen._gen_stmt_ExprStmt(ExprStmt(
                    value=gimple_ctypes.CallExpr(
                        func=gimple_ctypes.MemberExpr(
                            obj=node.target.obj, member=_sp_n,
                            line=node.line, col=node.col),
                        args=[node.value], line=node.line, col=node.col),
                    line=node.line, col=node.col))
                return
    # `frame.f_trace = x` / `f_trace_lines` / `f_trace_opcodes`: a stored word on the frame record.
    if (isinstance(node.target, gimple_ctypes.MemberExpr) and len(gen._frames_mods) > 0
            and _as_str(node.target.member) in ('f_trace', 'f_trace_lines', 'f_trace_opcodes')
            and getattr(node, 'value', None) is not None):
        _fo_t, _fo_v = gen.lower_expr(node.target.obj)
        _fv_t, _fv_v = gen.lower_expr(node.value)
        _ft_name = _as_str(node.target.member)
        if _ft_name != 'f_trace' and not gimple_exprtypes.is_python_bool_expr(gen, node.value):
            # CPython: `f_trace_lines` / `f_trace_opcodes` accept only a bool ("attribute value
            # type must be bool"). Raise for any non-bool value (including variables holding ints).
            gen._emit_call('void', '', 'mojo_raise_type_error',
                           [('char *', gen._intern_string(
                               gimple_ctypes._c_escape("attribute value type must be bool")))])
            return
        gen._void_call('mojo_frame_set_attr',
                       [('int64_t', gen._to_int64(_fo_t, _fo_v)),
                        ('int64_t', gen._cast('int64_t', f"{FRAME_SETTABLE_IDS[_as_str(node.target.member)]}")),
                        ('int64_t', gen._to_int64(_fv_t, _fv_v))])
        return
    vtype, v = gen.lower_expr(node.value)
    if (isinstance(node.target, gimple_ctypes.IdentExpr)
            and gimple_ctypes.TypeLattice.is_bool(vtype)):
        # The lowered value is a `_Bool` (e.g. `next(it)` over a bool
        # iterator or a comparison): tell the bool-value record, which the
        # AST-only walk above cannot see through a call. The slot type may
        # still be an int word (the arithmetic-safe representation), so the
        # record is what keeps print/repr spelling it True/False.
        _record_bool_valued(gen, node.target.name, node.value, True)
    if (isinstance(node.target, gimple_ctypes.IdentExpr)
            and _as_str(node.target.name) in gen._str_accumulators):
        # Reassigning an owned string accumulator: free the value it replaces
        # (ginf.str_accumulator_store). The store below is unchanged.
        v = ginf.str_accumulator_store(gen, node.target, vtype, v)
    if isinstance(node.target, gimple_ctypes.IdentExpr):
        # `_as_str`: the `.name` field is an untyped word on the self-hosted
        # path, and as a `var_types` key it must be the canonical `char *`
        # string (the same normalisation the sibling sites apply). Unnormalised,
        # the declared name and the later `gen.var_types[tname]` read hashed
        # differently and the read raised KeyError: sig on module_loader.py.
        tname = _as_str(node.target.name)
        # A box-holding name (`ginf.mixed_box_name`): bound to more than one
        # scalar kind, or to a tagged generator word beside plain values. It
        # has no single C type, so it is the `int64_t` box and every store
        # into it is boxed by kind (`ginf.box_mixed_store`). Asked for every
        # simple-name store (cheap: the per-function walks are cached).
        _mixed_box = ginf.mixed_box_name(gen, tname)
        # A None stored into a heap-boxed capture cell is the shared None box
        # (see boxed_capture_none_store), not the bare word 0.
        vtype, v = ginf.boxed_capture_none_store(gen, tname, node.value, vtype, v)
        # Both per-name dict records propagate-or-clear at this binding: the
        # slot-read mapping (later reads/prints of the name recover the
        # slot's runtime kind) and the read-SOURCE pair (the None-identity /
        # `==`-double / `not` / truthiness consumers re-read through the
        # tagged twin) -- see the helper's docstring for the measured shapes
        # it repairs -- `x = d[k]` then `if x:` / `not x` / `x == 0` /
        # `x is None` all answered off the box's ADDRESS, because the boxed
        # accessor answers a double/bool/None slot with a non-zero box and
        # the records stayed on the subscript's temp. One implementation,
        # shared with the `_assign_target` (tuple-unpack) binding site in
        # `mojo/middle/stmts_shared.py`.
        _note_dict_read_src(gen, tname, v)
        # Track frozendict/dict fromkeys callable values
        try:
            if v in gen._frozendict_fromkeys_callables:
                gen._frozendict_fromkeys_callables.add(tname)
                try:
                    gen._frozendict_fromkeys_callables.add(gen._cname(tname))
                except Exception:
                    pass
            if v in gen._dict_fromkeys_callables:
                gen._dict_fromkeys_callables.add(tname)
                try:
                    gen._dict_fromkeys_callables.add(gen._cname(tname))
                except Exception:
                    pass
        except Exception:
            pass
        # Flow-sensitive None tracking
        try:
            _fs = getattr(gen, '_flow_none_state', None)
            if _fs is None:
                gen._flow_none_state = {}
                _fs = gen._flow_none_state
            # Check if assigning None
            _val = getattr(node, 'value', None)
            _is_none_assign = False
            try:
                from fire_compiler import NoneLiteral
                if isinstance(_val, NoneLiteral):
                    _is_none_assign = True
            except Exception:
                pass
            if not _is_none_assign and isinstance(_val, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(getattr(_val, 'name', None)):
                _is_none_assign = True
            if _is_none_assign:
                _fs[_as_str(tname)] = True
            else:
                # If assigning non-None, it's no longer definitely None
                _fs.pop(_as_str(tname), None)
        except Exception:
            pass
        # A name bound to a word of UNKNOWN kind (`d = os.path.split(b'a/b')[0]`,
        # a list element of a bytes split) is one too: its later reads are the
        # name itself, so its truthiness and its `or`/`and` ask the runtime
        # (`_dyn_word_locals`) rather than `!= 0`, which called an empty bytes
        # object true.
        if gimple_ctypes.TypeLattice.is_word(vtype) and gen._word_is_dyn(v):
            gen._dyn_word_locals.add(_as_str(tname))
        # A generator handle bound to a local whose slot is a plain word (it also
        # holds a list on another path: `dirs = _iglob(...)` / `dirs = [dirname]`,
        # then `for d in dirs`): the run time has to be told which generator it is
        # for the `for` over the word to drain it.
        _tdecl = _elem_name(gen.var_types.get(tname))
        if _tdecl is None and gimple_ctypes.TypeLattice.is_generator(vtype):
            # first assignment: the slot is declared from the pre-pass verdict
            if tname in ginf.mixed_container_locals(gen):
                _tdecl = 'int64_t'
            else:
                _fk = gen.current_func_name
                _tdecl = (getattr(gen, '_inferred_var_types', {}).get(_fk, {}) or {}).get(tname)
        if (gimple_ctypes.TypeLattice.is_generator(vtype) and v in gen._generator_var_api
                and _tdecl is not None and not gimple_ctypes.TypeLattice.is_generator(_tdecl)):
            _gapi2 = gen._generator_var_api[v]
            if _as_str(_gapi2.get('base') or '').startswith('__mgco_'):
                _vk2 = {'int64_t': 0, '_Bool': 1, 'double': 2, 'char *': 3}.get(
                    _as_str(_gapi2.get('value_ctype') or 'int64_t'))
                if _vk2 is not None:
                    gen._gen_handle_word_locals.add(_as_str(tname))
                    _hw2 = gen._to_int64(vtype, v)
                    _kv2 = gen._new_val('int64_t', str(_vk2))
                    v = gen._call_expr('int64_t', 'mojo_gen_note_a3',
                                       [('int64_t', _hw2), ('int64_t', _kv2)])
                    vtype = 'int64_t'
        # A slot read that may be a BOX (`mojo_list_get_boxed`: `v = t[1]` off
        # a tuple whose kinds are only known at run time) is unwrapped when it
        # is bound to a name. The temp is tracked in `_boxed_vals`; the local
        # is not, so a local that kept the box answered `v is None` false for
        # a None slot (the box is a non-NULL heap cell) and handed every later
        # consumer the box's address. The compiled compiler did exactly that
        # in `_mojo_classattr_init`'s `v = _cfd[1]` (`_class_field_decl`'s
        # `(name, None)`), dropping every no-initializer container class
        # attribute the reference emits. `mojo_box_word` keeps a float box (no
        # int64_t spelling) and returns every other kind's own word, so the
        # local is a word of unknown kind -- which is what `_dyn_word_locals`
        # records, so its `str()`/`==` ask the runtime.
        # A TAGGED generator word (`x = next(g)` on a mixed-kind generator,
        # `_tagged_word_vals`) is the exception: unwrapping it loses the yield's
        # kind, so `print(x)` then shows a bool as `1` or a str as an address.
        # The local keeps the box and is registered in `_boxed_vals` exactly as
        # a for-loop target over such a generator is (emit_loops), so every
        # consumer resolves the box by kind. Only a name whose every binding is
        # a tagged word of one generator keeps it (`tagged_next_bind_name`):
        # a box-holding local that is later stored a bare word would be read as
        # a box. A local already declared as something other than a word keeps
        # the unwrap below, which is the behaviour it always had.
        # A copy `x = v` of a for-loop target over a tagged generator keeps
        # the box the same way: the loop stored the box in `v` (`_boxed_vals`,
        # emit_loops' generator for-target arm), and `tagged_for_target_name`
        # is what makes every store into `x` a box.
        #
        # Every fact read on this path is the BIND side of the record
        # (`_word_bind_box` / `_word_bind_tagged`, `mojo/middle/valueinfo.py`),
        # not `may_be_box` / `is_tagged`: whether a NAME is represented as a
        # box is a decision about the name, and a box that arrived at the RHS
        # through a plain copy does not claim it. The READ side (`may_be_box`,
        # `is_tagged`) is what the renderers/arithmetic ask, and it travels
        # with the copy.
        _copy_src = (_as_str(node.value.name)
                     if isinstance(node.value, gimple_ctypes.IdentExpr) else None)
        _for_copy = (_copy_src is not None
                     and gimple_ctypes.TypeLattice.is_word(vtype)
                     and gen._word_bind_box(v)
                     and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, _copy_src))
                     and ginf.tagged_for_target_name(gen, _copy_src))
        # A call to a float+pointer function is a tagged word too
        # (`lower_expr` marks its temp in `_tagged_word_vals`), and binding it
        # to a name must keep the box: `mojo_box_word` below would hand a
        # double box on unchanged but a LIST box's word as an int, and the
        # name would lose the kind every later consumer dispatches on. Unlike
        # the generator cases the RHS itself is proof for THIS store, so the
        # name-level "every binding is tagged" walk is not needed.
        _in_get_boxed = _as_str(v) in getattr(gen, '_dict_get_boxed_temps', ())
        _call_tagged = (
            gimple_ctypes.TypeLattice.is_word(vtype)
            and isinstance(node.value, gimple_ctypes.CallExpr)
            and not _in_get_boxed
            and (gen._word_bind_tagged(v)
                 or (isinstance(node.value.func, gimple_ctypes.IdentExpr)
                     and _as_str(node.value.func.name)
                     in getattr(gen, '_ret_may_hold_mixed', ()))))
        # A ternary with a `None` branch and a word/scalar other branch lowers
        # to the tagged word (`_lower_TernaryExpr` boxes the None branch when
        # the joined type is a word). The RHS itself is proof for THIS store,
        # exactly like a call to a mixed-return function, so the bind keeps the
        # box: `x = v if c else None` then prints None, not 0.
        _tern_none_rhs = (
            isinstance(node.value, gimple_ctypes.TernaryExpr)
            and (gen._is_none_literal(node.value.then_val)
                 != gen._is_none_literal(node.value.else_val))
            and gimple_ctypes.TypeLattice.is_word(vtype)
            and gen._word_bind_tagged(v))
        # A receive-only name (`x = yield`, every binding of it) keeps the
        # resume word's box too: `x = yield` after `next(it)` is the None box,
        # and the name must render it as None (`tagged_recv_name`).
        # An element read of an UNTYPED list (`a = args[i]` on a `list`
        # parameter) whose slot kind is only known at run time: the read is a
        # box (`mojo_list_get_boxed`, `_ldm`-style dyn word). Unwrapping it
        # with `mojo_box_word` at the bind leaves a str slot as a bare pointer,
        # which every later `rest.append(a)` stores as an int. The name keeps
        # the box and reads it by kind, like a tagged name.
        _untyped_elem_box = (isinstance(node.value, gimple_ctypes.SubscriptExpr)
                             and gimple_ctypes.TypeLattice.is_word(vtype)
                             and gen._word_bind_box(v) and gen._word_is_dyn(v))
        # Will THIS store land in the module-global field? The same three
        # shapes the two global-store branches below route on (toplevel,
        # a `global` declaration in this function, and BUG-2026-018's
        # bare-name write to an own global no local shadows), decided NOW,
        # before the keep-box arm below can declare a shadowing local and
        # change the answer.
        _will_global_store = ginf.bare_write_targets_global(gen, _as_str(tname))
        # A box-holding global destination keeps the box: unwrapping a None
        # box with `mojo_box_word` below stores the bare word 0 in the
        # field, and every later read (now marked a box read by the seeded
        # `_box_global_names`) would spell that 0 as its own bits — a plain
        # `x = None` into a toplevel box global, a `global x; x = None`, or
        # the BUG-2026-018 bare-name form all printed `0`
        # (CODEGEN_none_literal_unboxed_positions remainders 1 and 2).
        _box_global_dest = (_will_global_store
                            and _as_str(tname) in getattr(gen, '_box_global_names', ()))
        # `x = self.d.get(k)` on an int-valued dict: a miss is the None box,
        # and unwrapping it below would store 0, a value of the dict. The
        # receiver is a field here, which `tagged_next_bind_name` (a plain
        # name receiver) does not see.
        _int_read_bind = (gen._word_is_int_read(v)
                          and not _will_global_store
                          and ginf.every_binding_is_dict_read(gen, _as_str(tname)))
        _keep_tagged_box = (gimple_ctypes.TypeLattice.is_word(vtype)
                            and (gen._word_bind_tagged(v)
                                 or _for_copy or _call_tagged or _untyped_elem_box)
                            and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, tname, 'int64_t'))
                            and (_call_tagged or _untyped_elem_box or _tern_none_rhs
                                 or _int_read_bind
                                 or _as_str(tname) in getattr(gen, '_tuple_none_targets', ())
                                 or ginf.tagged_next_bind_name(gen, _as_str(tname))
                                 or ginf.tagged_recv_name(gen, _as_str(tname))
                                 or (_box_global_dest and gen._word_bind_box(v))))
        # A MIXED name (`x = 0` beside `x = v` over a tagged generator) is a
        # box-holding local too, so every int64 store into it must be a box:
        # a plain value is boxed here (`mojo_box_int`), and the local keeps
        # the box of whichever store ran last. A store that is not int64 is
        # not boxed (its C type is not the local's), as it always was.
        # A tagged word and a non-int64 name never mix: see
        # MIXED_NAME_NON_INT64_REFUSAL. Refused here, before any store is
        # emitted, rather than unwrapping the box into a str/float slot.
        # A no-default `d.get(k)` on an UNKNOWN value domain is boxed so that
        # a miss prints None (`emit_methods._ldm_get`). Stored into a name
        # already declared a container/pointer, the name's consumers read its
        # declared C type, not a box, so this word is unwrapped below
        # (`mojo_box_word`) exactly as every `.get` result was before the miss
        # gained the None representation. Only a tagged word the NAME-level
        # rule keeps as a box is a representation conflict and refused.
        _declared_t = _as_str(_elem_name(gen.var_types.get(_as_str(tname))) or '')
        _boxed_get_into_container = (
            gimple_ctypes.TypeLattice.ends_in_star(_declared_t)
            and not (gimple_ctypes.TypeLattice.is_const_cstr(_declared_t) or gimple_ctypes.TypeLattice.is_cstr(_declared_t))
            and _as_str(v) in getattr(gen, '_dict_get_boxed_temps', ()))
        # The same conflict ONE HOP LATER, through a copy: the name a boxed
        # dict read was bound to keeps its box (FLAG_INT_READ rides the carry
        # and `_int_read_bind` keeps the box at the bind), so a copy `y = x`
        # of that name hands this store a bind-tagged word -- and a
        # container/pointer-declared target unwraps the temp's box above, so
        # it must unwrap the copy's too, not refuse. Real: the compiler's own
        # `_emit_call` binds `mangled_sig = gen._mangled_signature_ctypes
        # .get(fname)` and then `param_types = mangled_sig` -- a MojoList*-
        # declared name one assignment away from the read, which the refusal
        # below fired on (gimple_check, emit_infra.py, 2026-12-29).
        _boxed_read_copy_into_container = (
            gimple_ctypes.TypeLattice.ends_in_star(_declared_t)
            and not (gimple_ctypes.TypeLattice.is_const_cstr(_declared_t) or gimple_ctypes.TypeLattice.is_cstr(_declared_t))
            and _copy_src is not None
            and gen._word_is_int_read(v) and gen._word_may_be_box(v))
        # BIND side again (`bind_tagged`, not `is_tagged`): a tagged word that
        # reached this store through a copy (an `or` merge's temp, a coercion)
        # is not a claim that the name is represented as a box, so it neither
        # refuses a container-typed name nor keeps the box -- exactly as when
        # such a copy was carried as a `DynWord`.
        # A copy of an ordinary local that keeps a box for its own readers
        # (`payload = self._payload; ...; bpayload = payload`,
        # email.message's `get_payload`), into a container-declared name that
        # is not itself box-holding: the same unwrap. A tagged GENERATOR word
        # or a `= None` default is excluded and stays refused.
        _boxed_local_copy_into_container = (
            gimple_ctypes.TypeLattice.ends_in_star(_declared_t)
            and not (gimple_ctypes.TypeLattice.is_const_cstr(_declared_t) or gimple_ctypes.TypeLattice.is_cstr(_declared_t))
            and _copy_src is not None
            and not _for_copy
            and ginf.plain_boxed_copy_source(gen, _copy_src))
        _tagged_bind = ((gen._word_bind_tagged(v)
                         and not _boxed_get_into_container
                         and not _boxed_read_copy_into_container
                         and not _boxed_local_copy_into_container)
                        or _for_copy or _call_tagged)
        # A float/str/bool/int store into a box-holding name is boxed by its
        # kind here, BEFORE any refusal below reads the value's C type, so it
        # is carried by the box rather than refused. A container stored into a
        # tagged-mixed name is refused (the tagged box has no container kind);
        # remember the original type across boxing so that refusal still fires.
        # A float and a str stored into the same name of one function
        # (`val = d["key"]` on a float dict, then `val = "text"`): no
        # representation holds both kinds, and the second store would cast a
        # double to a pointer, which gcc rejects. Refuse the function at the
        # store that brings the second kind. A box-holding name is the
        # exception: it is the int64_t box, and stores are boxed by kind.
        if (gimple_ctypes.TypeLattice.is_cstr(vtype) or gimple_ctypes.TypeLattice.is_double(vtype)) and not _mixed_box:

            _sk_key = (_as_str(gen.current_func_name), _as_str(tname))
            _sk_prev = gen._stored_kinds.get(_sk_key)
            if _sk_prev is not None and _sk_prev != vtype:
                raise RuntimeError(
                    f"{tname!r}: {ginf.mixed_name_non_int64_refusal(vtype)}")
            gen._stored_kinds[_sk_key] = vtype
        _decl_t_before = _elem_name(gen.var_types.get(tname))
        if _mixed_box and not _keep_tagged_box:
            v, vtype = ginf.box_mixed_store(gen, node.value, vtype, v, tname)
            if gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, _as_str(tname), 'int64_t')):
                _keep_tagged_box = True
        # A name bound to a tagged generator word beside plain values is a
        # box-holding local (`mixed_box_name` -> `tagged_mixed_name`): its C
        # slot is the `int64_t` box, and a container is carried in that slot
        # as its bare pointer word (`box_word_value`'s container arm, read
        # back by kind through `mojo_len_word` / `mojo_cstr_or_int_str` ...),
        # exactly as a container beside a scalar already is. So a container
        # store into such a name, and a tagged word into a name that was
        # declared a container, are not a representation conflict any more:
        # both are carried by the one slot. The refusal below is left for a
        # tagged word that reaches a container-declared name WITHOUT the name
        # being box-holding, which no declaration rule produces today but
        # which would otherwise be a silent C type mismatch.
        _box_holding = ginf.mixed_box_name(gen, tname)
        # Container/struct pointers (other than str `char *`) declared for a
        # name that is not box-holding cannot take a tagged word.
        _unboxable_ptr = (
            _decl_t_before is not None
            and gimple_ctypes.TypeLattice.ends_in_star(str(_decl_t_before))
            and not (gimple_ctypes.TypeLattice.is_const_cstr(_decl_t_before) or gimple_ctypes.TypeLattice.is_cstr(_decl_t_before)))
        # A COPY from a name that holds None on every read (`p = None; arg =
        # p`) is the same store: `p` is None on every path, so its value is
        # the None the NULL spelling stands for. Its box (`p` is box-holding,
        # its one binding being None) must not reach a pointer slot, or the
        # tagged-copy refusal below fires for a program CPython runs.
        _none_copy = (isinstance(node.value, gimple_ctypes.IdentExpr)
                      and _as_str(node.value.name) in ginf.pure_none_locals(gen))
        if (_unboxable_ptr and not _box_holding
                and (gen._is_none_literal(node.value) or _none_copy)):
            # A DIRECT `x = None` into a pointer-declared name is the NULL
            # spelling in that slot, not a tagged-generator claim on it:
            # `_lower_NoneLiteral`'s temp is bind-tagged (the word-destination
            # keep-box rule above needs that), but a `MojoList *` slot cannot
            # hold the box, and the name's other stores (`args = dec.args`
            # beside `args = None` in `Parser._validate_align_decorators`)
            # stopped the whole module
            # compiling at the refusal below. Replace the value with the
            # plain word 0 the pre-boxing lowering emitted (`info = 0LL`):
            # the store coerces it to the NULL pointer, exactly as before,
            # and a word-typed destination never reaches here (`_var_of`
            # above already refused keep-box for a pointer declaration).
            # A pointer GLOBAL field needs no conversion: its branches
            # below route through `_safe_coerce_emit`, which unwraps a
            # boxed word to 0 before casting to the pointer type.
            # A boxed Optional takes a typed NULL: the word 0 is `Some(0)`.
            _null_t = 'int64_t'
            if gimple_ctypes.is_opt_box(_as_str(_decl_t_before)):
                _null_t = _as_str(_decl_t_before)
                v = gen._new_val(_null_t, '(' + _null_t + ')0')
            else:
                v = gen._new_val('int64_t', '0')
            vtype = _null_t
            _tagged_bind = False
        if _tagged_bind and _unboxable_ptr and not _box_holding:
            raise RuntimeError(
                f"{tname!r} (in {_as_str(gen.current_func_name)}, line {int(getattr(node, 'line', 0) or 0)}): a name bound to a container or pointer value "
                f"(container value of C type '{_decl_t_before}') elsewhere in "
                f"this function and also to a tagged generator word here "
                f"cannot also hold a value of another C type; no "
                f"representation holds both; refused")
        if (not _keep_tagged_box and _copy_src is not None
                and ginf.tagged_next_bind_name(gen, _as_str(tname))):
            # The local is registered as a box by every store (the static
            # rule says all of them are tagged), so this store must keep the
            # box too: a bare word here would be read as a box.
            raise RuntimeError(
                f"internal: copy of a tagged for-loop target into {tname!r} "
                f"did not keep the box (source {_copy_src!r})")
        if _keep_tagged_box and _will_global_store:
            # A store into a module GLOBAL keeps the box in the global's own
            # field (the global-store branch below writes it). `_will_
            # global_store` covers the toplevel store, a `global`-declared
            # store in a function, and the BUG-2026-018 bare-name route —
            # all three write the field, so none of them may declare the
            # shadowing local the `elif` below declares for a genuine local.
            # Declaring a local here as well made the name two storages: the
            # store went to `_root_globals.<name>` while every later bare read
            # of the name resolved to the stray local, which was never
            # assigned (CODEGEN_none_literal_unboxed_positions: a toplevel
            # `x = [None][0]` printed a raw address). So no local is declared;
            # the global is recorded as box-holding and each read of it is
            # marked a box by `_lie_global_window`.
            gen._box_global_names.add(_as_str(tname))
        elif _keep_tagged_box:
            if tname not in gen.var_types:
                gen._declare_var(tname, 'int64_t')
            _tn = gen._cname(tname)
            gen._word_mark_boxed(_tn)
            gen._word_mark_tagged(_tn)
            gen._dyn_word_locals.add(_as_str(tname))
        elif gimple_ctypes.TypeLattice.is_word(vtype) and gen._word_bind_box(v):
            # The unbox half of the same bind-side predicate: the word was a
            # box this backend observed at its producer, so the name gets the
            # plain word (`mojo_box_word` keeps a double/id box and returns
            # every other kind's own word). A box that only arrived through a
            # copy keeps travelling as the box (its KIND is carried): the name
            # then reads it by kind (`_dyn_word_locals` below), which is what
            # a copy of a box answered before the Box kind was carried at all.
            _bw = gen._new_temp('int64_t')
            gen._rt_into(_bw, 'mojo_box_word', [f"{v}"])
            v = _bw
            gen._word_mark_dyn(v)
        # A word of unknown kind bound to a local makes the LOCAL one too
        # (`leaf = getattr(node, fname)`): its later `str()` / `==` have to ask
        # the runtime, exactly as the temp's would have. See `_dyn_word_vals`.
        if gen._word_is_dyn(v):
            gen._dyn_word_locals.add(_as_str(tname))
        _note_rtobj_binding(gen, _as_str(tname), vtype, v)
        # Rebinding a genexp-materialised local to a non-genexp value (the
        # RHS was just lowered above, still seeing the list-typed window)
        # ends that window — later reads use the slot's own declared type.
        if tname in gen._genexp_list_locals and not _is_genexp(node.value):
            gen._genexp_list_locals.pop(tname, None)
        _dv = gen._annotation_dict_val_type(getattr(node, 'type_ann', None))
        if _dv is not None:
            gen._dict_val_types[tname] = _dv
        folded = gen._try_const_fold_str(node.value)
        if folded is not None:
            gen._const_str_locals[_pair_key(gen.current_func_name, tname)] = folded
        # Write to module struct when `global x` was declared in this function,
        # at module scope, or for a bare-name assignment whose RHS already
        # read this module's global during this function's lowering (the
        # BUG-2026-018 read-then-write parity shape `_passed = _passed + 1`).
        # Always target THIS module's own struct (self._current_module_ctx),
        # never `_global_to_module.get(tname)` — that map is a SHARED,
        # whole-tree, "first module to claim this bare name wins" map, so
        # it can misdirect the write to a DIFFERENT module that happens to
        # declare its own same-named global (see the `_in_toplevel_gen`
        # branch right below, already fixed this exact way, and
        # _write_dest's identical fix — bugs/hard/CODEGEN_module_globals_
        # cross_contamination_via_imported_stmts.md's write-side addendum).
        # A `global tname` statement unambiguously means THIS function's
        # own enclosing module's global under real Python scoping.
        # Ownership guard mirrors the IdentExpr read path exactly
        # (_global_to_module is None or ours), so this can never redirect a
        # genuine local into some OTHER inlined module's same-named global.
        # A write-only binding of a global-shaped name stays a LOCAL: with no
        # prior global read in this function, Python scoping and fire.py's
        # interpreter both bind a fresh local and leave the module global
        # untouched.
        if ginf.bare_write_targets_global(gen, tname):
            safe_module = gimple_ctypes._c_field_name(gen._current_module_ctx or "root")
            field_ref = f"_{safe_module}_globals.{gimple_ctypes._c_field_name(tname)}"
            # The struct field's REAL declared C type can differ from the
            # semantic _global_var_types entry (e.g. a MojoDict* global not
            # in _dispatch_names is boxed as `int64_t` at the C level, see
            # the global-scan's DictExpr/ListExpr/SetExpr cases) — coerce to
            # that actual declared type, not the semantic one, or GIMPLE
            # rejects the direct pointer/int64_t mismatch. `_global_dst_
            # ctype` additionally trusts THIS module's own Phase 1.7 scalar
            # conclusion over the whole-program-shared dicts, which a
            # later-scanned same-bare-name global may have overwritten.
            gtype = gen._global_dst_ctype(tname)
            vtype, v = ginf.number_global_store(gen, tname, gtype, vtype, v)
            gen._safe_coerce_emit(vtype, gtype, v, field_ref)
            # Propagate dict/list/set value-type tracking for global variables.
            # Without this, _dict_val_types[name] is never set for globals,
            # and d["key"] on a global dict falls back to mojo_dict_get_int
            # instead of mojo_dict_get_str — see BUG-2026-043.
            _note_global_store_types(gen, tname, vtype, v, node.value)
            # This store wrote the globals field: keep the own-module-global
            # bool record (`_own_global_bool`) describing what the field now
            # holds, so a later bare read of the name formats True/False off
            # the value actually stored. Covers the `global`-declared store
            # AND this branch's read-then-write bare-name store (the
            # read-then-write arm of the gate above) — the write is the
            # event, so the mirror belongs here rather than predicted at the
            # `_record_bool_valued` call earlier in this method.
            _mirror_own_global_bool(gen, tname, node.value,
                                    gimple_ctypes.TypeLattice.is_bool(vtype))
            return
        # Genuine module-scope statement (we're generating THIS module's own
        # _toplevel()/_{module}_toplevel() body — see _in_toplevel_gen) whose
        # target is a tracked global: actually execute the initializer and
        # store it into this module's globals struct field, rather than the
        # previous behavior of silently skipping the assignment altogether
        # ("module globals are initialized in struct definition, not in
        # _toplevel" — true only for simple literals; a computed initializer
        # like `CAS_DIR = os.path.join(GMOJO_HOME, 'cas')` in cas.py was never
        # actually run, leaving the field permanently zero). Always target
        # self._current_module_ctx (this module), not
        # _global_to_module.get(tname) — that map is name-keyed only and
        # "first module wins" when two different inlined files declare a
        # same-named global (e.g. every file's own `HERE = os.path.dirname(...)`),
        # so trusting it here could redirect this module's own write into a
        # different module's struct.
        #
        # current_func_name is NOT a usable signal for "are we at module
        # scope" here — _gen_toplevel sets it to '_toplevel'/'_{module}_toplevel'
        # so it's non-empty even for genuine top-level statements. Use the
        # dedicated _in_toplevel_gen flag instead. Inside a *real* Python
        # function body (_in_toplevel_gen is False there), Python scoping
        # makes an assignment without `global` a fresh local no matter what
        # name it uses — even if do_imports=True's flat, unnamespaced
        # _global_var_types happens to contain the same name from a
        # completely different inlined file's module scope (e.g. this
        # function's local `src` vs. another inlined file's module-level
        # `src`) — so that case still falls through to the regular local
        # path below, and must not be redirected to any global struct.
        if gen._in_toplevel_gen and tname in gen._global_var_types:
            safe_module = gimple_ctypes._c_field_name(gen._current_module_ctx or "root")
            field_ref = f"_{safe_module}_globals.{gimple_ctypes._c_field_name(tname)}"
            # See the _func_declared_globals branch above: coerce to the
            # struct field's real declared C type, not the semantic one.
            gtype = gen._global_dst_ctype(tname)
            vtype, v = ginf.number_global_store(gen, tname, gtype, vtype, v)
            gen._safe_coerce_emit(vtype, gtype, v, field_ref)
            # Same tracking as the `_func_declared_globals` branch above —
            # one helper for both, because they are two arms of the same
            # decision (a store into this module's globals struct) and the
            # `_func_declared_globals` arm was missing the `_actual_types`
            # half that this one had. The callable return-type tables are in
            # there too, for the reason the helper's own docstring gives.
            _note_global_store_types(gen, tname, vtype, v, node.value)
            # Same field-write mirror as the branch above (idempotent with
            # the toplevel gate in `_record_bool_valued`): this store wrote
            # the globals field, so the own-global bool record must
            # describe what it now holds.
            _mirror_own_global_bool(gen, tname, node.value,
                                    gimple_ctypes.TypeLattice.is_bool(vtype))
            return
        # Regular local variable assignment
        # Set True below when the RHS is a syntactically EMPTY container
        # literal and the binding's annotation names the element type: the
        # literal's record is the storage default, not evidence, so the
        # value->name element carries below must not let it outrank the
        # annotation (same gate as the VarDecl path's `_init_is_empty`).
        _init_is_empty = False
        if tname not in gen.var_types:
            # A name bound to more than one distinct container kind has no
            # container pointer type at all, so it is declared as the box and
            # every store coerces into it — BEFORE any of the ground-truth
            # rules below, which would otherwise pick the first value's kind
            # and leave the second store to hit `_sce_simple_emit`'s
            # container-kind chokepoint as a hard "cannot coerce" build
            # failure. This is the container half of the rule
            # `_prebound_local_ctypes` states for structs (a name is recorded
            # only while every pointer-shaped binding of it agrees; a
            # disagreement disqualifies it and the box is the answer), and it
            # has to come first because every rule below is a "trust this one
            # value" rule, which is exactly what a mixed name must not be
            # trusted for. Real: `gen_module_impl`'s `_lens` is a dict at
            # line 1257 and a set at line 6114, and the self-host closure
            # could not be generated until this existed.
            # A box-holding name is declared int64_t whatever the pre-pass
            # joined its bindings to: a container-mixed name, or a name bound
            # to a scalar of more than one kind or to a tagged generator word
            # beside plain values (`ginf.mixed_box_name`). Without the last
            # half the pre-pass's `double` hint declared `x` a double at its
            # first store, and the tagged copy inside the loop was refused.
            _mixed = (tname in ginf.mixed_container_locals(gen)
                      or ginf.mixed_box_name(gen, tname))
            if _mixed:
                ctype = 'int64_t'
            else:
                # Check for inferred variable type (from analysis of all assignments)
                func_key = gen.current_func_name
                if func_key and hasattr(gen, '_inferred_var_types'):
                    if func_key in gen._inferred_var_types and tname in gen._inferred_var_types[func_key]:
                        ctype = gen._inferred_var_types[func_key][tname]
                        # Stage 5c: a name bound to a no-default `d.get(k)` on
                        # a DOUBLE domain is the tagged word, not the `double`
                        # the pre-pass inferred from the dict's value type.
                        # The miss is the None box and a hit is a 'd' box, so
                        # the slot must be the word; a `double` consumer
                        # unboxes with `mojo_box_double`.
                        if ginf.dict_get_call_is_tagged(gen, node.value) \
                                and gimple_ctypes.TypeLattice.is_word(vtype):
                            ctype = 'int64_t'
                        # The pre-pass's builtin table still lists the
                        # iterator-factory family (`enumerate`/`take`/...)
                        # as `MojoList *` (the old materialized pair-list
                        # model), but the lifted factory dispatch emits an
                        # in-TU wrapper struct pointer — the freshly-lowered
                        # ctype is ground truth, and the VarDecl twin above
                        # (`node.type_ann is None: ctype = vtype`) already
                        # trusts it. Pinning the stale `MojoList *` here
                        # cast the wrapper into a list header: `len(z)`
                        # read a struct field as a length and `print(z)`
                        # walked garbage (measured: test_gimple_runner's
                        # gimple_enumerate_value_printed printed the
                        # pointer bits `4376269232` instead of `2`).
                        if (isinstance(node.value, gimple_ctypes.CallExpr)
                                and isinstance(vtype, str)
                                and gimple_ctypes.TypeLattice.ends_in_star(vtype)
                                and ctype != vtype
                                and vtype[:-2] in getattr(gen, '_intu_prereg_structs', ())):
                            ctype = vtype
                        # A BY-VALUE struct value (part 4: zip's `__next__`
                        # hands back the synthesized `MojoTuple_*` element
                        # tuple, and `_ = it.__next__()` inside
                        # `with assert_raises():` is the measured spelling)
                        # cannot be boxed into the inferred `int64_t` box —
                        # gcc: `aggregate value used where an integer was
                        # expected` on `_ = (int64_t)_t46;`. The first
                        # assignment gives the local the value's own struct
                        # type, the by-value twin of the in-TU-struct-pointer
                        # correction above.
                        if (gimple_ctypes.TypeLattice.is_int_word(ctype)
                                and isinstance(vtype, str)
                                and vtype in gen.struct_field_types):
                            ctype = vtype
                    else:
                        ctype = vtype
                else:
                    ctype = vtype
            # The pre-pass cannot always see a nested subscript's element type
            # (it runs before the cross-call element contract), so it can hint
            # an integer for what is really a double read. A local assigned a
            # double value is a double — don't silently truncate it.
            #
            # NOT for a conflicting name (`_multi_kind_locals`): its `int64_t`
            # is the BOX, not a stale scalar hint, and narrowing it to
            # `double` here left the later container store as `double = list*`
            # — "pointer value used where a floating-point was expected". Real:
            # `q = 2.5; if q > 1: q = [1, 2]; return q`, the one shape of a
            # local rebound from a scalar to a container that refused to build.
            if (gimple_ctypes.TypeLattice.is_int_word(ctype) and gimple_ctypes.TypeLattice.is_double(vtype)
                    and tname not in ginf.multi_kind_locals(gen)):
                ctype = 'double'
            # The single-precision twin of the rule above: `x = Scalar[DType.
            # float32](1.5)` lowers to a C `float`, but the pre-pass hints the
            # name `int64_t`, and the store then truncated it (measured:
            # `print(x)` gave `1`, CPython `1.5`; `*args` packing of `x` gave
            # `(1,)`). The `var` and annotated spellings never reach this
            # hint, so they were right; the bare spelling must take the same
            # answer as the value it stores.
            if (gimple_ctypes.TypeLattice.is_int_word(ctype)
                    and gimple_ctypes.TypeLattice.is_c_float(vtype)
                    and tname not in ginf.multi_kind_locals(gen)):
                ctype = 'float'
            # `a = Scalar[DType.uint8](250)` — the plain-assignment spelling
            # of a narrow-dtype local. The pre-pass cannot see the ctor's
            # dtype (it has no SIMD/Scalar rule) and hints the word, but the
            # freshly-lowered value's ctype is the dtype's own width: pin the
            # slot to it, exactly as the double rule above pins `q = 2.5`.
            # Without it the value is widened to the word at this store and
            # the arithmetic below computes in 64-bit (measured: `250 + 10`
            # printed 260 where the width answer is 4). Same multi-kind
            # exclusion: a name rebound to two kinds keeps the honest box.
            if (gimple_ctypes.TypeLattice.is_int_word(ctype)
                    and vtype in gimple_ctypes._NARROW_INT_CTYPES
                    and tname not in ginf.multi_kind_locals(gen)):
                ctype = vtype
            # Every "trust ground truth" rule below reads the pre-pass's
            # `int`/`int64_t` hint as a STALE SCALAR that the freshly-lowered
            # value refines, and pins the slot to this value's kind. That
            # reading is wrong for a name the pre-pass found bound to
            # containers/structs of MORE THAN ONE kind: there its `int64_t`
            # is not a stale scalar but the honest join of conflicting
            # containers, this assignment site is only the FIRST of several,
            # and pinning to its kind makes every later branch's store a
            # container-kind coercion `_sce_simple_emit` refuses.
            # `gen._multi_kind_locals` (filled by `_infer_local_var_types`) is
            # the one place that distinguishes the two meanings of that
            # `int64_t`. Real: `Tools/build/umarshal.py`'s `r_object`, whose
            # `retval` is a list, a dict, a set, a frozenset and a `Code` on
            # five different branches.
            #
            # One gate for all of them rather than a check per rule: they are
            # three steps of one decision, and an earlier attempt guarded only
            # the container one and was immediately undone by the
            # generalized-pointer one right below it.
            #
            # It gates on BOTH halves of the box name, and the `_mixed` half
            # is the one that was MISSING — so the box installed four lines
            # above was installed and then immediately undid by this group,
            # and the second store of a rebound name reached
            # `_sce_simple_emit`'s container-kind chokepoint exactly as if
            # neither rule existed. `multi_kind_locals` alone is not enough
            # because it is a DIFFERENT predicate that does not always name
            # the same names: it is the PRE-PASS's `_multi_kind_locals`
            # verdict (`_infer_local_var_types` is handed bare `FunctionDef`s
            # and records its answer under every spelling it can derive),
            # while `_mixed` is THIS function's own walk of `_cur_func_body`.
            # A name bound to two container kinds inside a LIFTED CLOSURE is
            # found by the latter and missed by the former — measured, both
            # consulted for one closure in the same run, `_mixed` naming the
            # local and `multi_kind_locals` answering empty.
            #
            # The two are still not merged as PREDICATES, and this is not
            # widening the box: a `_mixed` name is already boxed above, so
            # adding it here changes nothing about WHICH names are boxed and
            # only stops this group from taking one back out. (Widening
            # `multi_kind_locals` into `_mixed` is the thing that would box
            # names on evidence `_mixed` never had; that remains undone, and
            # it is why `multi_kind_locals` — not `_mixed` — is what decides
            # the box for a name only the pre-pass found.)
            #
            # Real, and the shape of `argparse`'s
            # `_parse_known_args.consume_optional`: `args` is a dict literal in
            # one arm and a list in two others, so the whole module is
            # dropped from an ordinary stdlib closure with `cannot coerce
            # MojoList * to MojoDict * (incompatible container kinds) ...
            # value='_tN' dest='args'`. See
            # bugs/INTERFACE_REQUEST_1_to_middle_infra_infer.md.
            _pin_to_ground_truth = (tname not in ginf.multi_kind_locals(gen)
                                    and not _mixed)
            # 'int' (bare) is the hallucination marker — no real answer. If the
            # value is actually a container pointer (e.g. a dict read whose value
            # type is a dict/list/set), trust ground truth so a later
            # .get()/subscript dispatches on the right container.
            if _pin_to_ground_truth and gimple_ctypes.TypeLattice.is_c_int(ctype) and (gimple_ctypes.TypeLattice.is_set(vtype) or gimple_ctypes.TypeLattice.is_dict(vtype) or gimple_ctypes.TypeLattice.is_list(vtype)):
                ctype = vtype
            # Same rule, one step further: the pre-pass hint is a POINTER
            # that disagrees with a container value. `int` is the
            # hallucination marker, but `char *` becomes one by the same
            # route whenever a subscript-of-a-slice makes the pre-pass read
            # the name as string-shaped, so the "int only" form of the rule
            # above let it win. A `MojoList *` / `MojoDict *` / `MojoSet *`
            # VALUE is ground truth about which container this is, and a
            # string hint cannot express that; the disagreement is the
            # pre-pass being wrong, not a refinement. Real: `ids =
            # VOCAB.encode(CORPUS)[:5]` declared `char * ids` for a list of
            # ints, so `ids[1:]` lowered to `mojo_cstr_slice` and `ids[1]`
            # to `_mojo_at_char` dereferenced as a `char` — the
            # int+list concat on the next line became `char * + MojoList *`
            # and gimple died with "internal compiler error: in build2".
            #
            # A multi-kind name is excluded from it deliberately, by the ONE
            # gate declared above rather than by `_mixed`: every rule in this
            # group is "trust THIS value", which is the one thing a name
            # holding two container kinds cannot be trusted for, and letting it
            # through here would undo the box.
            #
            # The two predicates are NOT the same predicate and are not merged
            # here, because they answer from different evidence and each has
            # its own real repro: `_mixed` is this function's own walk of
            # `_cur_func_body` (a container kind disagreement, and it is what
            # decides the box), while `_pin_to_ground_truth` is the PRE-PASS's
            # `_infer_local_var_types` verdict, which also covers known struct
            # pointers and which `resolve_shared` records under every spelling
            # of the function's name. Widening one into the other would box
            # names on evidence the other never had; the gate above is the one
            # that must win, because it is the one whose false positives the
            # `len(set(...))` fix in `_infer_local_var_types` removed.
            if _pin_to_ground_truth and (gimple_ctypes.TypeLattice.is_set(vtype) or gimple_ctypes.TypeLattice.is_dict(vtype) or gimple_ctypes.TypeLattice.is_list(vtype)) \
                    and ctype != vtype:
                ctype = vtype
            # Same "trust ground truth" principle, generalized to ANY pointer
            # type (not just Mojo containers) — this pre-pass hint
            # (_inferred_var_types, Pass 1.3b) runs BEFORE Pass 1.3d's
            # cross-call parameter-type propagation corrects an unannotated
            # callee's real return type, so a local assigned straight from
            # such a call (`y = g("a", "b")` where g's inferred return type
            # only became char* once Pass 1.3d saw g's string call sites) can
            # still carry a stale int64_t/int hint here even though the
            # actual value just lowered is a real pointer. Declaring `y` as
            # int64_t against that pointer value would truncate/reinterpret
            # it as an integer at the coercion below. See
            # CODEGEN_untyped_param_string_passthrough_wrong.
            if _pin_to_ground_truth and gimple_ctypes.TypeLattice.is_int_word(ctype) \
                    and not gimple_ctypes.TypeLattice.is_int_word(vtype) and gimple_ctypes.TypeLattice.ends_with_star(vtype):
                ctype = vtype
            # A bound-method VALUE (a factory call result, `g =
            # mk_str("<")`) whose lowered type is the word: the factory's
            # declared return is the word (its own return-type inference
            # cannot name the closure), so the pin above cannot see the
            # pointer — but the value's bound-method record can.
            # Declaring the local `int64_t` routed its later call through
            # the plain-fnptr arm, whose return-type lookup found the
            # stale same-name record from an unrelated toplevel binding
            # (`g = lambda x: x > 1` at module scope, `_Bool`) and printed
            # `True` for the str result (a20n467 regression via
            # 0e1e956f7's write-only-local routing, which stopped the
            # store from overwriting the global record that used to
            # mask this). The value's own record is ground truth: pin
            # the slot to `MojoBoundMethod *` so the call dispatches as
            # the bound call it is. The temp itself is NOT in
            # `_bound_method_ret_types` on the merged tree (measured: the
            # table is empty at this site; only the callee's return record
            # in `_return_bound_method_ret_types` knows) -- the carry below
            # (`carry_callable_ret_from_call`) reads that record onto the
            # NAME after this declaration, which is too late to choose the
            # slot type, so this pin reads it here too
            # (`factory_bound_method_ret`, the one helper both sites share).
            if _pin_to_ground_truth and gimple_ctypes.TypeLattice.is_int_word(ctype) \
                    and (v in gen._bound_method_ret_types
                         or ginf.factory_bound_method_ret(gen, node.value)):
                ctype = 'MojoBoundMethod *'
            # `s: Set[Int] = {}` — an ANNOTATED assignment declares a
            # container kind, and an empty `{}` is a dict DISPLAY: evidence
            # for the dict and nothing else. Without this the annotation is
            # honoured for the element/value type (the `_dv` / `List[T]`
            # blocks below) but not for the container KIND itself, so `s`
            # was declared and stack-allocated as a `MojoDict`, `s.add(i)`
            # became a no-op against a dict header, `i in s` was False and
            # `len(s)` was 0 — silently, exit 0. Same premise as the
            # VarDecl path (which resolves `node.type_ann` outright) and as
            # `reify_empty_container_literal` just below: the declared kind
            # wins, because the literal is empty.
            _ann_ctype = ginf.ann_container_ctype(gen,
                                                  getattr(node, 'type_ann', None))
            if _ann_ctype is not None:
                ctype = _ann_ctype
            # `x = None` lowers to ('int', '0'): a 32-bit `int` of no kind, and
            # `_declare_var` is first-declaration-wins, so a local whose FIRST
            # binding is the None placeholder was declared `int` for the whole
            # function and every LATER pointer store into it was truncated to
            # its low 32 bits. The pre-pass hint covers a top-level function,
            # but a lifted closure has no `_inferred_var_types` row: `cand =
            # None` ... `cand = 'MojoList *'` in `_prebound_local_ctypes`'s
            # `note` came back as 0x76ea40 where the string lives at
            # 0x10076ea40, which `join_all` then handed `strcmp` -- every
            # self-hosted compile of a function with a `return <container
            # local>` died there. None is the null WORD, so it takes the word
            # type.
            if gimple_ctypes.TypeLattice.is_c_int(ctype) and (
                    isinstance(node.value, gimple_ctypes.NoneLiteral)
                    or (isinstance(node.value, gimple_ctypes.IdentExpr)
                        and gimple_ctypes.TypeLattice.is_none_type(node.value.name))):
                ctype = 'int64_t'
            # `ptype: str = None` ANNOTATES the variable as a string-or-None,
            # so its slot is a `char *` whatever the pre-pass hinted for the
            # name, and a tuple built from it records a str kind (whose null
            # word reprs as None) instead of an int kind (which reprs the same
            # word as `0`).
            #
            # `str | None` / `Optional[str]` say the same thing and are the
            # spelling a None-initialised accumulator naturally carries
            # (`acc_val: str | None = None` in the `%`-format and f-string
            # lowerings, whose slot the pre-pass otherwise joined to the
            # int64_t box and the compiled compiler then formatted as a
            # decimal address into `mojo_str_cat (<addr>, ...)`).
            _ann_s = _as_str(getattr(node, 'type_ann', None))
            if ((_ann_s in ('str', 'String')
                    or (_ann_s and gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._mojo_type(_ann_s))))
                    and (isinstance(node.value, gimple_ctypes.NoneLiteral)
                         or (isinstance(node.value, gimple_ctypes.IdentExpr)
                             and gimple_ctypes.TypeLattice.is_none_type(node.value.name)))):
                ctype = 'char *'
            gen._declare_var(tname, ctype)
            # BUG-2026-023 residual (box.3d/game FileSystem.current_dir_path):
            # the rewriter turns `parts: List[String] = ...` into an
            # AssignStmt carrying type_ann (this file's VarDecl handler never
            # sees body declarations). Seed the list ELEMENT type from that
            # annotation so insert()/index-stores + later subscript reads
            # dispatch on the real element instead of int64_t handles.
            _ann_as = getattr(node, 'type_ann', None)
            _et = _annotation_container_elem_type(gen, _ann_as, ctype)
            if _et:
                _elem_put(gen, tname, _et)
                if _is_empty_container_literal(node.value):
                    # The RHS is a syntactically EMPTY container literal: its
                    # element record is the storage default, not evidence, so
                    # the value->name carries below are gated on it and the
                    # annotation's answer above is what the reads see.
                    _init_is_empty = True
        # A heap-boxed mutable capture: _write_dest returns `*name` (the
        # deref, pointee-typed lvalue), so the coercion target must be
        # the POINTEE ctype, not the box pointer ctype — otherwise the
        # value gets pointer-cast and assigned into a non-pointer lvalue
        # (test_locks.mojo's `_ = time_function(...)`).
        if tname in gen._boxed_mut_locals:
            dst = gen._boxed_mut_locals[tname]
        else:
            dst = _elem_name(gen.var_types[tname])

        # `var x: Set[String] = {}` (or List/Dict-declared-elsewhere):
        # `{}`'s syntax can't express "empty set", so it always lowers to
        # mojo_dict_new() — construct the variable's real declared kind
        # instead of coercing/casting the wrong one. See
        # gimple_ctypes.reify_empty_container_literal's own docstring
        # (DESIGN.html R1: shared with the MemberExpr field-write branch
        # below and _lower_dict_method's `.get(k, default)`).
        _reified = gimple_ctypes.reify_empty_container_literal(gen, vtype, dst, node.value)
        if _reified is not None:
            vtype, v = dst, _reified

        if ((gimple_ctypes.TypeLattice.is_set(dst) or gimple_ctypes.TypeLattice.is_list(dst))
                and v in gen._elem_types and not _init_is_empty):
            _elem_put(gen, tname, gen._elem_types[v])
            if v in gen._nested_elem_types:
                gen._nested_elem_types[tname] = gen._nested_elem_types[v]
            # Also propagate nested element types (for lists of lists)
            if v in gen._nested_elem_types:
                gen._nested_elem_types[tname] = gen._nested_elem_types[v]
            # And per-slot tuple element types (for lists of heterogeneous
            # tuples, e.g. `to_check = [(all_missing, "missing", msg), ...]`
            # — _lower_list_literal already computes and records this on
            # the RHS temp `v` (see its own `_tuple_slot_types[t] =
            # _tuple_slot_types[ev]` propagation from each tuple element
            # into the list literal temp), but that record was never
            # carried from the temp onto the assigned variable name here,
            # so a later `for name_list, what, message in to_check:`
            # (_gen_for_list) found no entry for `to_check` and fell back
            # to the joined `_nested_elem_types` pair type (int64_t),
            # declaring the list[str] slot `name_list` as a plain
            # int64_t. The inner `for name in name_list:` then dispatched
            # on that stale int64_t type as a STRING iteration
            # (mojo_strlen/_mojo_at_char on an int64_t list pointer) —
            # "makes pointer from integer without a cast". See
            # COMPILE_FAIL_Tools_check-c-api-docs_main.
            if v in gen._tuple_slot_types:
                gen._tuple_slot_types[tname] = gen._tuple_slot_types[v]
            if v in gen._elem_tuple_slots:
                gen._elem_tuple_slots[tname] = gen._elem_tuple_slots[v]
            elif tname in gen._elem_tuple_slots:
                gen._elem_tuple_slots.pop(tname, None)
            if v in gen._tuple_bool_slots:
                gen._tuple_bool_slots[tname] = gen._tuple_bool_slots[v]
            elif tname in gen._tuple_bool_slots:
                del gen._tuple_bool_slots[tname]
        if gimple_ctypes.TypeLattice.is_dict(dst):
            if v in gen._elem_types:
                _elem_put(gen, tname, gen._elem_types[v])
                if v in gen._nested_elem_types:
                    gen._nested_elem_types[tname] = gen._nested_elem_types[v]
            if v in gen._dict_val_types:
                gen._dict_val_types[tname] = gen._dict_val_types[v]
                if v in gen._dict_nested_val_types:
                    gen._dict_nested_val_types[tname] = gen._dict_nested_val_types[v]
        # `f = self.b` (a bound-method value, see _lower_bound_method_value):
        # carry the method's real return type along with the variable so a
        # later `f()` (_lower_bound_method_call) narrows the result
        # correctly instead of assuming int64_t. The same carry for every
        # OTHER callable kind is the shared one just below — one definition,
        # because three hand-written copies of it is how the two module-global
        # store branches came to omit all of it.
        ginf.carry_callable_ret_types(gen, v, tname)
        ginf.carry_callable_ret_from_call(gen, getattr(node, 'value', None), tname)
        # A `MojoBoundMethod *` value stored into a local whose declared C
        # type is NOT `MojoBoundMethod *` — the var-type-inference join
        # with another branch's plain fn-pointer / lambda value collapsed
        # the slot to `void *`/`int64_t` (`if c: f = lambda: 42 else: f =
        # self.tell; f()`). The call site can't tell statically which kind
        # of callable is live, so record the name for dynamic dispatch
        # (mojo_maybe_bound_call_N) — see _lower_maybe_bound_call. Its return
        # type rides along on the shared carry immediately above, which covers
        # the `_Bool` a `lambda: 42`-vs-`self.tell` join would otherwise
        # narrow to `int64_t`.
        if gimple_ctypes.TypeLattice.is_bound_method(vtype) and not gimple_ctypes.TypeLattice.is_bound_method(dst):
            gen._bm_tainted_locals.add(tname)
        # `append = l.append` (a builtin-container method bound as a
        # value, see _lower_builtin_method_value): carry the recorded
        # (receiver, method) binding from the RHS temp onto the variable,
        # mirroring the _bound_method_ret_types propagation just above —
        # a later `append(...)` call dispatches on the VARIABLE's name.
        if v in gen._builtin_method_values:
            gen._builtin_method_values[tname] = gen._builtin_method_values[v]
        # `g = counter(3)` / `g = obj.countdown(n)`: the generator-call
        # lowering above recorded which extern "C" resume/value/destroy
        # API this coroutine uses, keyed by the CALL SITE's own SSA temp
        # (see self._generator_var_api's docstring) — that key goes out
        # of scope the moment the value is assigned to a real local, so
        # propagate it onto the assigned variable's own name too,
        # mirroring the exact same "carry the side-table entry across an
        # assignment" pattern used above for MojoList*/MojoDict*/
        # MojoBoundMethod* (_elem_types/_dict_val_types/_bound_method_
        # ret_types). Without this, `for x in g:` / `next(g)` anywhere
        # after this assignment finds no entry for `g` and falls back to
        # the honest "no known API" refusal — see bugs/CODEGEN_compiled_
        # generator_not_first_class_value.md.
        if gimple_ctypes.TypeLattice.is_generator(dst) and v in gen._generator_var_api:
            gen._generator_var_api[tname] = gen._generator_var_api[v]
            # A named local now holds the handle and may be read again
            # (another consumption, or simply falling out of scope): the
            # drains of this value must not destroy it (see
            # _generator_value_owned).
            gen._generator_value_owned[tname] = False
        # Step I: `var task = create_task(f())` -- mirrors the
        # MojoGenerator* carry-through immediately above exactly (see
        # self._async_var_api's own docstring for the identical "value
        # -> api" side-table rationale, just for `MojoAsync *` instead
        # of `MojoGenerator *`).
        if gimple_ctypes.TypeLattice.is_async(dst) and v in gen._async_var_api:
            gen._async_var_api[tname] = gen._async_var_api[v]
        # The per-slot-KIND side tables, carried from the RHS temp onto the
        # assigned name — the exact mirror of the three same-shaped blocks in
        # this file's VarDecl path (see the `var m = struct.unpack('<if', b)`
        # / `var s = struct.Struct('<if')` comments there), and for the same
        # reason. All three are keyed by the NAME a value is read under, and
        # that name is the RHS temp only until this assignment replaces it:
        #
        #   b = [1, 2.5]     ->  b[0] read 5e-324 (the int slot's bits as a
        #   for x in b          denormal double) and `for x in b` printed
        #                         5e-324 / 2.5, exit 0 — while the `var b =
        #                         [1, 2.5]` spelling of the very same value was
        #                         exactly right, because the VarDecl path
        #                         already carried the marker across.
        #   t = struct.unpack('<if', buf)  ->  same, for the same reason.
        #   s = struct.Struct('<if')       ->  `s.unpack(buf)` found no format
        #                         on `s`, so the per-slot kinds the format
        #                         names were never recovered for the unpack.
        #
        # `_maybe_kinds_vals` is the load-bearing one: a heterogeneous
        # container's tracked element type is its PROMOTED one ('double' for
        # `[1, 2.5]`), which is exactly the answer that is wrong for its int
        # slot, and this marker is what routes the read to the runtime's own
        # per-slot record instead (see the `_maybe_kinds_vals` check in
        # `_lower_Subscript`'s list branch and in `_gen_for_list`).
        #
        # Same absent-annotation guard as the VarDecl path: an ANNOTATED
        # local is declared as some other container on purpose, so the
        # initializer's own side tables describe a value it is not.
        if getattr(node, 'type_ann', None) is None:
            if v in gen._struct_slot_kinds:
                gen._struct_slot_kinds[tname] = gen._struct_slot_kinds[v]
            if gen._word_has_slot_kinds(v):
                gen._word_mark_slot_kinds(tname)
            if v in gen._struct_formats:
                gen._struct_formats[tname] = gen._struct_formats[v]
        gen._track_pointer_actual_type(tname, dst, v, vtype,
                                       rhs_is_none=gen._is_none_literal(node.value),
                                       carry_elem=not _init_is_empty)
        # A NULL pointer is the `None` a pointer-returning callee answers. In a
        # box-holding word it has to be spelled as the None box: bare 0 is not
        # None to `mojo_word_is_none`, so `if x is None` went on to use it.
        if (gimple_ctypes.TypeLattice.is_word(dst)
                and gimple_ctypes.TypeLattice.ends_in_star(_as_str(vtype))
                and ginf.mixed_box_name(gen, tname)):
            v = gen._call_expr('int64_t', 'mojo_box_none_if_null',
                               [('int64_t', gen._to_int64(vtype, v))])
            vtype = 'int64_t'
        gen._safe_coerce_emit(vtype, dst, v, gen._write_dest(tname))
        # BUG-2026-035 residual D: the store hook. `_write_dest` (inside the
        # call above) just discarded this name's fw provenance — the store
        # may have written ANY value. Re-assert it ONLY when the stored value
        # is itself fw-evidenced (an fw temp, an fw local/param read); a
        # constant RHS never re-asserts (flow/20: `x = 1` must not make the
        # loop-carried `x` native — `_fw_store_evidence`'s own docstring).
        # This is how `var x = a + 1` (case16) and `var x = a` (case22) keep
        # the chain native: the fw temp the RHS produced re-asserts the name.
        from mojo.backend_gimple import emit_exprs as _gex_fw
        _fw_assign_seed = _gex_fw._fw_store_evidence(gen, node.value, v)
        if not _fw_assign_seed:
            # Single-store analysis (the 2026-12-07 constant-locals fix),
            # the first-assignment twin of the VarDecl hook: `x = STRIDE` as
            # this function's ONLY store of x — in a straight-line position —
            # makes x that constant everywhere from here on. The seed lands
            # at THIS statement in lowering order, so reads before it see the
            # unseeded name; any later store (or any store anywhere in a
            # nested/conditional position, which the census marks ineligible)
            # puts the count at 2 and disqualifies both sides. The contract
            # rule holds: flow/20's `x = 1` + reassigning loop is two stores.
            _cv = _gex_fw._const_int_fold_text(gen, node.value)
            if (_cv != ''
                    and _as_str(tname) in _gex_fw._fw_single_store_names(gen)):
                # Two-set design, as the VarDecl hook above: `_fw_const_locals`
                # (arithmetic evidence), NOT `_fw_locals` (the contract side
                # the shift arm reads).
                gen._fw_const_locals.add(_as_str(tname))
        ginf._fw_set_local(gen, tname, _fw_assign_seed)
    elif isinstance(node.target, gimple_ctypes.MemberExpr):
        # `sys.argv = [...]` — a whole-list rebind. Reads lower to
        # mojo_get_argv() (see _lower_MemberExpr's sys/argv case), so the
        # write needs the matching runtime store or it is silently
        # dropped: fire.py's own CLI strips its `--dump`/`--dump-full`
        # flags exactly this way before `input_file = sys.argv[1]`, and
        # without this the compiled binary kept the unstripped argv and
        # used the FLAG as the input filename (bootstrap stage 2/3 wrote
        # `--dump.ci` instead of `<basename>.ci` for every file).
        if (isinstance(node.target.obj, gimple_ctypes.IdentExpr)
                and node.target.obj.name == 'sys'
                and node.target.member == 'argv'):
            _av = v if gimple_ctypes.TypeLattice.is_list(vtype) else gen._coerce_to_type(
                vtype, 'MojoList *', v)
            gen._emit_call('void', '', 'mojo_replace_argv',
                            [('MojoList *', _av)])
            return
        # `Cls.attr = value` / `cls.attr = value` for an attribute the class body never
        # declares: the run-time class table (what `setattr(Cls, ...)` writes too).
        _wst = ggc._class_struct_of_arg(gen, node.target.obj)
        if (_wst is not None
                and node.target.member not in gen._class_attrs.get(_wst, {})
                and node.target.member not in gen._struct_method_names.get(_wst, ())
                and node.target.member not in gen.struct_field_types.get(_wst, {})):
            _wtag = gen._new_val('int64_t', f'{gimple_exprtypes._struct_type_id(_wst)}LL')
            _ww = (gen._call_expr('int64_t', 'mojo_box_from_double', [('double', v)])
                   if gimple_ctypes.TypeLattice.is_double(vtype) else gen._to_int64(vtype, v))
            gen._void_call('mojo_class_setattr',
                           [('int64_t', _wtag),
                            ('char *', gen._intern_string(_as_str(node.target.member))),
                            ('int64_t', _ww)])
            return
        # `f.attr = value` where `f` is a free function memoizing a
        # value on itself -- see the `_func_attrs` pre-scan's docstring
        # (gen_module, Phase 1) and `_lower_MemberExpr`'s matching read-
        # side branch. Checked BEFORE `self.lower_expr(node.target.obj)`
        # below: lowering a bare function-name identifier boxes it as a
        # `void *` (a function can't be a bare rvalue under -fgimple),
        # and this branch's normal struct-field-write path would then
        # try to write through that `void *` as if it pointed at a real
        # struct instance -- invalid, since a function has no fields
        # (confirmed regression: jit/arm64.py's `_toolchain_id._cached =
        # cached` / `_compiler_id._cached = cached`, GCC "request for
        # member '_cached' in something not a structure or union").
        _fattrs_w = gen._func_attrs
        if (_fattrs_w and isinstance(node.target.obj, gimple_ctypes.IdentExpr)
                and node.target.obj.name in _fattrs_w
                and node.target.member in _fattrs_w[node.target.obj.name]):
            mangled = _fattrs_w[node.target.obj.name][node.target.member]
            gtype = gen._global_var_types.get(mangled, 'int64_t')
            gen._safe_coerce_emit(vtype, gtype, v, mangled)
            return
        _cattr_w = gmp._resolve_class_attr_write_target(gen, node.target)
        if _cattr_w is not None:
            gtype, gname = _cattr_w
            if (gimple_ctypes.TypeLattice.is_int_word(gtype)
                    and not gimple_ctypes.TypeLattice.is_int_word(vtype)
                    and (gimple_ctypes.TypeLattice.is_list(vtype)
                         or gimple_ctypes.TypeLattice.is_dict(vtype)
                         or gimple_ctypes.TypeLattice.is_set(vtype)
                         or gimple_ctypes.TypeLattice.is_bytes(vtype))):
                # The global's recorded type is the word placeholder the
                # field-typing pass leaves for a container; the value has
                # its real container type, and the global is declared as
                # that container. Store the pointer, not a boxed word (which
                # would assign int64_t to a MojoList * global).
                gtype = vtype
            gen._safe_coerce_emit(vtype, gtype, v, gname)
            return
        _dv = gen._annotation_dict_val_type(getattr(node, 'type_ann', None))
        if _dv is not None:
            gen._dict_val_types[node.target.member] = _dv
        ot, ov = gen.lower_expr(node.target.obj)
        if _dv is not None:
            # _dict_val_types is reset per function (_reset_func), so the
            # annotation-seeded value type must ALSO live in the shared
            # per-struct-field table for reads in OTHER functions to see
            # it (the _lower_MemberExpr field-read propagates it onto the
            # read temp). Keyed by the struct owning the field.
            _dsn = gimple_exprtypes._struct_name_of(ot)
            gen._field_dict_val_types.setdefault(_dsn, {})[node.target.member] = _dv
        elif v in gen._dict_val_types:
            # `self.d = d` where the RIGHT-HAND SIDE's dict value type is
            # already known — a dictionary literal passed straight to the
            # constructor, or a parameter the cross-call contract resolved.
            # Same carry as the annotation arm above, same table, same reader:
            # without it the field is left untyped, so `self.d[k]` in every
            # OTHER method reads the slot through `mojo_dict_get_int` and
            # hands back the stored `char *`'s own bits. Gated on `v` already
            # being a recorded dict, which is itself proof the value is one.
            _dsn2 = gimple_exprtypes._struct_name_of(ot)
            if _dsn2:
                gen._field_dict_val_types.setdefault(_dsn2, {})[node.target.member] = gen._dict_val_types[v]
        _rtobj_inst_assign = False
        if isinstance(node.target.obj, gimple_ctypes.IdentExpr):
            _ton = node.target.obj.name
            if getattr(gen, '_rtobj_kinds', {}).get(('l', _ton)) == 'inst' or getattr(gen, '_rtobj_kinds', {}).get(('v', _ton)) == 'inst':
                _rtobj_inst_assign = True
        if _rtobj_inst_assign or gimple_ctypes.TypeLattice.is_int_word_or_voidp(ot):
            # Opaque Python object (e.g. `s.field = val` where `s`'s
            # static type isn't narrowed past a runtime isinstance()
            # check — this compiler doesn't track that): dispatch via
            # _mojo_dispatch_setattr, which reads the runtime type tag
            # and routes to the right struct's real setter. Calling the
            # bare mojo_setattr() runtime stub directly (the previous
            # behavior) silently did nothing at all — it's an
            # intentional no-op fallback for values with NO type tag,
            # not a real implementation; found via
            # `s._fieldwise_ctor_synthesized = True` in
            # _synthesize_fieldwise_inits (fire_compiler.py) never taking
            # effect once compiled.
            member_str = node.target.member
            key_slit = gen._intern_string(gimple_ctypes._c_escape(member_str))
            key_tmp = gen._new_val('char *', f"{key_slit}")
            v64 = ginf.dispatch_store_word(gen, _as_str(member_str), vtype, v)
            obj64 = gen._to_int64(ot, ov)
            vp_tmp = gen._cast('void *', obj64)
            gen._emit_call('void', '', '_mojo_dispatch_setattr',
                            [('void *', vp_tmp), ('char *', key_tmp), ('int64_t', v64)])
        elif (gimple_exprtypes._struct_name_of(ot) in gimple_ctypes._FIXED_RUNTIME_STRUCT_NAMES
              and node.target.member not in gen.struct_field_types.get(gimple_exprtypes._struct_name_of(ot), {})):
            # Step 4 (bugs/hard/CODEGEN_dynamic_attribute_on_generic_
            # object.md): `ot` is one of this codegen's own fixed-layout
            # runtime structs (MojoBoundMethod, ...) and `node.target.
            # member` isn't one of its real, hardcoded C fields — the
            # direct-field-write path just below would blindly emit
            # `ov->member = val`, which GCC rejects for a struct with no
            # such member. Route through the same dynamic-attribute
            # dispatch the fully-opaque branch above uses (real
            # per-object storage via mojo_setattr), mirroring that
            # branch's own emission exactly. Confirmed real instance:
            # `inner.__name__ = 'read_nonlocal'` / `__del__._slotted =
            # True` on a `MojoBoundMethod` value.
            member_str = node.target.member
            key_slit = gen._intern_string(gimple_ctypes._c_escape(member_str))
            key_tmp = gen._new_val('char *', f"{key_slit}")
            v64 = ginf.dispatch_store_word(gen, _as_str(member_str), vtype, v)
            obj64 = gen._to_int64(ot, ov)
            vp_tmp = gen._cast('void *', obj64)
            gen._emit_call('void', '', '_mojo_dispatch_setattr',
                            [('void *', vp_tmp), ('char *', key_tmp), ('int64_t', v64)])
        elif gen._is_except_as_member_target(node.target.obj):
            # A caught exception object (`except OSError as err: ...
            # err.filename = ...`) — `ot` is a bare `char *` (this
            # runtime models an exception's payload as a plain message
            # string, not a real struct/object), so it's neither Sub-case
            # A/B above nor Sub-case C's fixed-runtime-struct set. Routed
            # here SYNTACTICALLY (`node.target.obj` is a name introduced
            # by an `except ... as name:` clause — see
            # `_is_except_as_member_target`/`self._except_as_names`), not
            # by broadening the `ot in (...)` check above to include
            # `char *` in general, which would also match every ordinary
            # string variable in this codegen. Confirmed real instance:
            # Lib/pathlib/_os.py's `err.filename = source_f.name`. See
            # “setting/getting an arbitrary attribute on a generically-typed object”'s
            # "Residual gap: caught exception objects" section.
            gen._emit_dynattr_setattr_dispatch(node.target.member, vtype, v, ot, ov)
        else:
            op = '->' if '*' in _as_str(ot) else '.'
            struct_name = gimple_exprtypes._struct_name_of(ot)
            known_fields = gen.struct_field_types.get(struct_name, {})
            _is_user_struct = struct_name in gen.struct_field_types
            if (( _is_user_struct and node.target.member not in known_fields)
                    or (not _is_user_struct and '*' in _as_str(ot))):
                # A member write on a receiver whose DECLARED type has no
                # such field — either a KNOWN user struct genuinely
                # lacking the member, or a container/opaque pointer type
                # (MojoList *, MojoDict *, ...) that is not a user struct
                # at all. The old unconditional `ov->member = val`
                # emission was a hard GCC error ("'X' has no member named
                # 'Y'") whenever the declaration lost a cross-branch type
                # unification — real: Tools/build/umarshal.py's
                # `_r_object`, whose single `retval` local is declared
                # from the FIRST branch's list shape (`MojoList *`) but
                # is written with 16 `co_*` Code fields in the Type.CODE
                # branch (where it really does hold a tagged `Code`
                # instance at runtime). Route through the same
                # dynamic-attribute dispatch the fully-opaque branch
                # above uses: `_mojo_dispatch_setattr` reads the object's
                # RUNTIME type tag, so when this path executes with a
                # receiver whose actual type does have the field (Code
                # here), the write lands correctly; on any other runtime
                # type it degrades to per-object dynamic storage / no-op
                # exactly like Python-level attribute assignment on an
                # arbitrary object would.
                member_str = node.target.member
                key_slit = gen._intern_string(gimple_ctypes._c_escape(member_str))
                key_tmp = gen._new_val('char *', f"{key_slit}")
                v64 = ginf.dispatch_store_word(gen, _as_str(member_str), vtype, v)
                obj64 = gen._to_int64(ot, ov)
                vp_tmp = gen._cast('void *', obj64)
                gen._emit_call('void', '', '_mojo_dispatch_setattr',
                                [('void *', vp_tmp), ('char *', key_tmp), ('int64_t', v64)])
                return
            field_type = known_fields.get(node.target.member, vtype)
            # `self.x = {}` where `x`'s declared type is a container kind
            # other than dict (e.g. `Set[String]`) — see
            # gimple_ctypes.reify_empty_container_literal (confirmed via
            # TestSuite.skip_list: Set[String] = {}).
            _reified = gimple_ctypes.reify_empty_container_literal(gen, vtype, field_type, node.value)
            if _reified is not None:
                vtype, v = field_type, _reified
            # A nullable receiver (a padded `zip_longest` slot that can hold
            # the model's NULL `None`, recorded in `_nullable_ptrs` by the
            # zip_longest loop lowering) must not be dereferenced raw on a
            # member WRITE either: CPython raises AttributeError for
            # `None.field = v`, and a raw `output->peek = t` on a NULL slot
            # is a segfault (measured 2026-10-27: the merge's own regression
            # gimple_zip_longest_struct_padded_slot_member_read_is_none_
            # aware, `input.peek = output.peek = True` over a padded
            # `StackItem` slot, exited -11). This is the write twin of the
            # None-aware read dispatch `_lower_MemberExpr` added by the same
            # work, whose comment scoped the fix to reads ("Writes are
            # unaffected") and so left this dereference behind.
            if (isinstance(node.target.obj, gimple_ctypes.IdentExpr)
                    and node.target.obj.name in getattr(gen, "_nullable_ptrs", ())
                    and '*' in _as_str(ot)):
                _nul = gen._new_temp('void *')
                gen._cast_into(_nul, 'void *', ov)
                _msg = "'NoneType' object has no attribute '" + node.target.member + "'"
                _isnull = gen._bool_not('void *', f"{_nul}")
                _bb_raise = gen._new_bb()
                _bb_after = gen._new_bb()
                gen._cond_goto(_isnull, _bb_raise, _bb_after)
                gen._emit_label(_bb_raise)
                gen._rt_void('mojo_raise_attribute_error', [gen._intern_string(_msg)])
                gen._emit_label(_bb_after)
            # Stage 5c: a literal `None` stored into a MIXED field (a scalar
            # beside `None`) is the shared None box, so a later read tells it
            # from the integer 0. Every other store is the bare word.
            _mixed_target = ginf.mixed_field_read(gen, struct_name, node.target.member)
            # …and a BOX-HOLDING PARAMETER (`self.extra = extra`, where
            # `extra` was classified by the field's own mixed decision) is
            # already the box: the call site boxed its argument by kind, and
            # `_lower_IdentExpr` unboxed it only for the body's ordinary
            # reads. Storing that unboxed word here dropped the None box back
            # to `0` (`classes/02_mixed_field_types`: the constructor gets
            # `None`, the field read printed `0`). The raw parameter word IS
            # the box.
            if (_mixed_target
                    and isinstance(node.value, gimple_ctypes.IdentExpr)
                    and _as_str(node.value.name) in ginf.boxed_param_names(gen)):
                # A plain copy, NOT `_to_int64`: that helper's job is to take
                # a box apart for an integer consumer (`mojo_box_int`), which
                # is what flattened this store back to 0. The fresh temp is
                # also unmarked, so `_safe_coerce_emit`'s "boxed word into a
                # pointer slot" arm does not `mojo_box_word` it either.
                _raw_box = gen._new_temp('int64_t')
                # `build.copy`, not `gen._copy`: the latter carries the
                # source's box fact onto the temp (`carry_value_info`), and
                # then `_safe_coerce_emit`'s pointer arm unboxes it right
                # back. This statement is the box moving into its slot.
                build.copy(gen, _raw_box, _as_str(node.value.name))
                v, vtype = _raw_box, 'int64_t'
            elif (ginf.is_none_literal_node(node.value)
                    and gimple_ctypes.TypeLattice.is_word(field_type)
                    and _mixed_target):
                v, vtype = ginf.box_word_value(gen, node.value, vtype, v)
            elif (ginf.is_none_literal_node(node.value)
                    and gimple_ctypes.TypeLattice.is_word(field_type)
                    and ginf.field_value_class(
                        gen, struct_name, node.target.member, 0) == 'refs'):
                # Stage 5c rule 1: a REFS-ONLY field (every non-None store is
                # a reference) represents None as the bare NULL word, because
                # a live reference is never 0. The read side already spells
                # that word as None (`_lower_MemberExpr`'s `refs_none` mark)
                # and the `is None` test compares it with `0`; storing the
                # shared None box here instead made `self.x is None` False
                # after `self.x = None` and `self.x = "..."` in a method
                # (`__init__` / `go` pattern), so the first `os.path.join`
                # ran on the box's bytes.
                v, vtype = '0', 'int64_t'
            # Stage 5c (field-to-field): `x.f = y.g` copies the word verbatim,
            # and the two fields may spell `None` differently -- `g`'s None the
            # bare 0 (a refs field, rule 1) and `f`'s the shared box (a word
            # field with None evidence) -- so the stored word is None under the
            # source's convention and the integer 0 under the destination's,
            # and every later reader of `f` misreads it
            # (CODEGEN_field_to_field_store_mixes_none_conventions, doc
            # deleted with the fix).
            # Convert at the store, and only where the two conventions are
            # PROVEN to differ (`field_store_none_conversion` asks both fields'
            # `field_value_class` / `field_may_hold_none`): the source's bare 0
            # becomes the box in the destination, and the mirror turns a None
            # box back into the bare 0. Fields that keep one convention end to
            # end (the classes/12 refs-none family) answer '' and keep the
            # verbatim copy. The conversion is a WORD operation: a float/double
            # word has no int64_t spelling that survives `_to_int64` (it
            # truncates), and a float field read is not a None-convention
            # question anyway, so it is skipped.
            _f2f = ginf.field_store_none_conversion(
                gen, struct_name, node.target.member, node.value)
            if _f2f and (gimple_ctypes.TypeLattice.is_int_word(vtype)
                         or gimple_ctypes.TypeLattice.ends_in_star(vtype)):
                _f2f_w = gen._to_int64(vtype, v)
                if _f2f == 'refs_to_box':
                    v = gen._call_expr('int64_t', 'mojo_box_none_if_null',
                                       [('int64_t', _f2f_w)])
                else:
                    v = gen._call_expr('int64_t', 'mojo_none_box_to_null',
                                       [('int64_t', _f2f_w)])
                vtype = 'int64_t'
            vtype, v = ginf.number_field_store(gen, struct_name, node.target.member, vtype, v)
            gen._safe_coerce_emit(vtype, field_type, v, f"{ov}{op}{gimple_ctypes._safe_field(node.target.member)}")
            gimple_ctypes.presence_set_emit(gen, gen._struct_name_owner.get(struct_name), node.target.member, ov, op)
            # BUG CODEGEN_fw_provenance_struct_fields: the field-store hook —
            # the `_write_dest` central-discard reasoning applied to fields.
            # A store whose value is not provably a plain int64 word (a bignum
            # box, a call result, a dynamic expression) demotes the field, so
            # every later source-7 read of it keeps the overflow-checked helper
            # and answers the stored bignum instead of going native on a box
            # pointer. The pre-lowering census is the COMPLETE answer (it saw
            # this store before any body was lowered); this hook is the
            # defense-in-depth twin for store shapes the census's static check
            # cannot model, and it only ever ADDS demotions (a plain store
            # never re-asserts — the census may have demoted the field on a
            # store this site cannot see).
            from mojo.backend_gimple import emit_exprs as _gex_fw
            _gex_fw._fw_note_field_store(gen, struct_name, node.target.member,
                                         node.value, v)
            # PART 6 (2026-10-22, family C): the tagged-Optional side-band
            # store — the word store above is the payload; the adjacent
            # `_Bool <f>_is_some` records Some/None so a Some(0) payload is
            # not misread as None by the boolean-context reads. Gated on the
            # field having been marked tagged (in-TU struct, non-pointer
            # scalar Optional payload), so no other store is touched.
            if (struct_name in gen._tagged_optional_fields
                    and node.target.member in gen._tagged_optional_fields[struct_name]):
                _sf = gimple_ctypes._safe_field(node.target.member)
                _some = _tagged_opt_is_some_expr(
                    gen, node.value, node.target, ot, ov, op,
                    struct_name, _sf)
                # GIMPLE strict mode: the store's RHS must be a register —
                # a constant, a cast, or a component ref all need their own
                # same-type `_Bool` temp first (measured: `p->b = (0)`,
                # `p->b = 0`, `p->b = (_Bool)0`, `p->b = (p->b)` are all
                # hard gimple-frontend errors in a `__GIMPLE`-tagged fn;
                # `t = ...; p->b = t;` is not — see `_new_val`'s docstring
                # and the gimple_test6/8 matrix in the part-6 record).
                if _some in ('0', '1'):
                    _some_t = gen._new_val('_Bool', _some)
                else:
                    _some_t = gen._new_temp('_Bool')
                    gen._copy(_some_t, f"{_some}")
                build.assign(gen, f'{ov}{op}{_sf}_is_some', f'{_some_t}')
            # Propagate elem/dict-val types from value to field name so
            # later field loads (in _lower_MemberExpr) can recover the
            # element type for subscript/list-iter dispatch — without this,
            # f.scopes[0] on a list-of-dicts field always returns int64_t
            # (see BUG-2026-044).  Keyed by field name (not variable name)
            # since that's what _lower_MemberExpr looks up.
            if gimple_ctypes.TypeLattice.is_list(field_type) and v in gen._elem_types:
                # Never DOWNGRADE a field's element type to the "no answer"
                # word: a parameter's own `_elem_types` entry is often just
                # `int64_t` (the storage default), and letting it overwrite a
                # real STRUCT element type recorded from the constructor's own
                # call sites made `self.children` lose `Node *` and every read
                # of it an untyped word — the recursive-method walk in
                # `classes/39` then dispatched every call at run time.
                # The SPELLING: `_elem_types` holds `Type` objects and
                # `_field_elem_types` is a str table, whose readers compare
                # entries (`_known_field_elem_type`); the self-hosted `in`
                # compares two stored `Type`s as text and found all equal.
                _fld_new_el = gen._elem_of(v)
                _fld_old_el = gen._field_elem_types.get(struct_name, {}).get(node.target.member)
                if not (gimple_ctypes.TypeLattice.is_word(_fld_new_el)
                        and gimple_ctypes.TypeLattice.ends_in_star(_fld_old_el)
                        and not gimple_ctypes.TypeLattice.is_cstr(_fld_old_el)):
                    gen._field_elem_types.setdefault(struct_name, {})[node.target.member] = _fld_new_el
                # Also store the dict value type for list-of-dicts fields
                # so f.scopes[0]["key"] dispatches to mojo_dict_get_str
                # instead of mojo_dict_get_int.
                if gimple_ctypes.TypeLattice.is_dict(gimple_ctypes._elem_stored(gen, v)) and v in gen._dict_val_types:
                    gen._field_dict_val_types.setdefault(struct_name, {})[node.target.member] = gen._dict_val_types[v]
    elif isinstance(node.target, gimple_ctypes.SubscriptExpr):
        # Fixed-size-array struct field write: `obj.field[idx] = ...` /
        # `obj.field[idx] += ...` (whole-element assignment, e.g. a
        # constructor-call RHS). See _array_field_elem_ptr's docstring —
        # must run before the generic `self.lower_expr(node.target.obj)`
        # below, which has no notion of the fixed-array field shape.
        _arr_tgt = (gen._array_field_elem_ptr(node.target.obj)
                    if isinstance(node.target.obj, gimple_ctypes.MemberExpr) else None)
        if _arr_tgt is not None:
            ot, obj_v = _arr_tgt
        else:
            ot, obj_v = gen.lower_expr(node.target.obj)
        it, idx_v  = gen.lower_expr(node.target.index)
        # A POINTER element designator as a STORE target (`p[i] =`,
        # `p[unsafe_offset=i] =`, `p[] =`): write through the element's
        # address. The pointer may be one ERASED `int64_t` word, so the
        # element type is the PROVEN Mojo pointer type's (see
        # emit_methods._pointer_element_address). Without this the word took
        # the list store branch below and called `mojo_list_set_int` on a
        # pointer (measured: std.builtin.sort's `array[unsafe_offset=j-1] =
        # ...`).
        if (getattr(node.target, 'attrs', None)
                or (isinstance(node.target.index, gimple_ctypes.IntLiteral)
                    and getattr(node.target.index, 'raw', None) == '')):
            _ptw = gmp._pointer_element_address_at(gen, node.target, ot, obj_v, idx_v, 1)
            if _ptw is not None and not gmp._elem_is_struct_ctype(_ptw[2]):
                _ptw_sv = gen._new_temp(_ptw[2])
                gen._safe_coerce_emit(vtype, _ptw[2], v, _ptw_sv)
                build.assign(gen, f'*{_ptw[1]}', f'{_ptw_sv}')
                return
        _dsw_sn = gen._dict_subclass_of(ot)
        # A USER-STRUCT instance whose class defines `__setitem__`: the
        # write is protocol dispatch to that method, not a container
        # store (see _lower_struct_subscript_dunder). vtype/v and the
        # index are already lowered above, so this keeps the statement's
        # single-evaluation guarantee.
        _setitem_r = gmp._lower_struct_subscript_dunder(
            gen, ot, obj_v, '__setitem__', [(it, idx_v), (vtype, v)])
        if _setitem_r is not None:
            return
        # Extra aggressive: try direct call (more specific)
        try:
            _sn_try = gimple_exprtypes._struct_name_of(ot) if gimple_ctypes.TypeLattice.ends_in_star(ot) else None
            if _sn_try and hasattr(gen, '_struct_method_signatures'):
                # Only try if there's actually a method registered for THIS struct
                import mojo.backend_gimple.emit_calls as gmp_calls
                try:
                    from mojo.backend_gimple.emit_methods import _gmm_sms_key
                    k_exact = _gmm_sms_key(_sn_try, '__setitem__')
                    if k_exact in gen._struct_method_signatures and gen._struct_method_signatures[k_exact]:
                        try:
                            import mojo.backend_gimple.emit_funcs as _ggf2
                            mangled = _ggf2._struct_method_csym(gen, _sn_try, '__setitem__', '')
                            if mangled:
                                all_pairs = [(ot, obj_v), (it, idx_v), (vtype, v)]
                                gen._emit_call('void', '', mangled, all_pairs)
                                return
                        except Exception:
                            pass
                except Exception:
                    pass
        except Exception:
            pass
        # Constant-index write into a synthesized `Tuple[...]` value
        # (part 4: the zip `__next__` body's `res[i] = next(...)` — the
        # spliced body's canonical one-line subscript assignment): a
        # member write with the element ctype straight off the registered
        # field table, mirroring `_lower_subscript`'s read side. An
        # augmented tuple subscript is a DIFFERENT statement
        # (AugAssignStmt) and falls through to the old path unmeasured,
        # as before.
        if (isinstance(ot, str) and ot.startswith('MojoTuple_')
                and isinstance(node.target.index, gimple_ctypes.IntLiteral)):
            _tf = gen.struct_field_types.get(ot, {})
            _ef = f'_{int(node.target.index.value)}'
            if _ef in _tf:
                gen._safe_coerce_emit(vtype, _tf[_ef], v, f'{obj_v}.{_ef}')
                return
        if gimple_ctypes.TypeLattice.is_list(ot):
            elem = gen._elem_of(obj_v)
            vtype, v = _opt_elem_value(gen, vtype, v, elem)
            suf  = _list_store_suffix(gen, vtype, elem, v)
            idx64 = ginf.index_int64(gen, idx_v)
            ev_cast = gen._cast_for_list(vtype, v, suf)
            _note_list_store_kinds(gen, obj_v, elem, vtype, v, suf)
            gen._rt_void(f"mojo_list_set_{suf}", [f"{obj_v}", f"{idx64}", ev_cast])
        elif gimple_ctypes.TypeLattice.is_bytes(ot):
            # `ba[i] = v` — bytearray element store (bytes is immutable in
            # Python, but the C type is shared; a store to a genuine
            # `bytes` value is a TypeError real code never reaches).
            idx64 = ginf.index_int64(gen, idx_v)
            v64 = gen._to_int64(vtype, v)
            gen._rt_void('mojo_bytearray_setitem', [f"{obj_v}", idx64, v64])
        elif gimple_ctypes.TypeLattice.is_dict(ot):
            # Record the dict's value type so later reads recover it (esp.
            # pointer values: dict-of-dicts/lists/sets, or a plain struct
            # instance). Homogeneous assumption, matching list element-type
            # tracking. Originally only recognized the hardcoded container
            # types, silently dropping any OTHER struct pointer (e.g.
            # `d[k] = SomeStruct(...)`) — later reads then had no
            # _dict_val_types entry and fell back to the char*-values
            # default, misreading the boxed struct pointer as a raw C
            # string and corrupting memory on the first `.attr` access.
            # Found via fire_compiler.py's own `_parse_postfix`'s
            # `keywords: dict = {}` (populated with parsed expression AST
            # nodes, then read back via `keywords.items()`) segfaulting
            # once self-hosted.
            # Join, not overwrite (exprtypes.dict_kind_join): a dict whose stores disagree (`d['n'] = None` then
            # `d['f'] = 1.5`, or `d['s'] = 'x'` then `d['k'] = 2`) has no one value type, and every store, literal
            # or subscript, joins the same way. A store whose kind the compiler does not know (`_kind` None) joins
            # nothing, and an int store is recorded when it is a known int, which before it never was.
            if obj_v not in getattr(gen, '_opaque_container_locals', ()):
                _joined_vt = _join_dict_store(gen, obj_v, node.value, vtype)
                if _joined_vt is not None:
                    _note_global_dict_store(gen, node.target.obj, _joined_vt)
                # ...and the KEY DOMAIN, from the key operand's own lowered
                # type/value (`it`/`idx_v`), before the conversion below turns
                # both into a `char *`. A later `d.keys()`/`sorted(d)` types its
                # list from this.
                gen._join_dict_key(obj_v, node.target.index, it, idx_v)
            # dict[key] = val → mojo_dict_set_str_* (key coerced via
            # _char_to_cstr, the single dict-key-to-string conversion
            # used by both read and write sides — see its docstring).
            if gen._is_none_literal(node.target.index):
                # `d[None] = v`: the None-key domain, not the integer 0 that
                # `None` lowers to (see `emit_dict_none_key_store`).
                ginf.emit_dict_none_key_store(gen, obj_v, vtype, v, node.value)
                key_tmp = None
            elif gimple_ctypes.TypeLattice.is_bytes(it):
                # A bytes KEY is its own key domain in the runtime (see
                # _DictSlot.keykind), not a char* one: routing it through
                # _char_to_cstr cast the MojoBytes POINTER to char*, so the
                # stored key was an address — a later `d[b'x']` read built a
                # different address and always missed, and two entries could
                # never collide or compare equal.
                gen._emit_dict_int_value_store(obj_v, 'MojoBytes *', idx_v,
                                                vtype, v, node.value)
                key_tmp = None
            else:
                _, key_tmp = gen._char_to_cstr(it, idx_v, True, True, node.target.index)
            if key_tmp is not None:
                # THE store, for every value kind — `emit_dict_int_value_store`
                # (whose docstring is this arm's spec: a `char *` through the
                # str setter so the slot is `kind == 2`, a float through the
                # double setter, a `None` through `mojo_dict_set_none`, a bool
                # through `mojo_dict_set_bool` so THAT slot's repr says
                # True/False, the stored callable's return type noted, the
                # store through `_emit_call` so `_char_to_cstr`'s placeholder
                # key resolves). It used to be re-spelled here against the
                # whole-dict marker `mojo_mark_dict_bool_values`, which the
                # runtime DELETED when the per-slot kind replaced it — so
                # `d['a'] = True` compiled to a call to a function that does
                # not exist ("implicit declaration" in the generated C, a hard
                # build failure), and the bytes-keyed sibling two lines up
                # called a `gen.` name that was never a delegate and raised
                # AttributeError instead. Both were this arm's bug, and both
                # are gone now that there is one spelling of the store — which
                # is also what gave the `char *` value a `kind == 2` here and in
                # the dict literal, where before it had one spelling in one
                # place and none in the others.
                gen._emit_dict_int_value_store(obj_v, 'char *', key_tmp,
                                              vtype, v, node.value)
        else:
            # Opaque int-typed container: check if it's a list or dict
            if gimple_ctypes.TypeLattice.is_int_word(ot):
                # Check if this is actually a list (from nested access) or dict
                actual_type = gen._get_actual_type(ot, obj_v)
                # Mirror the READ side's rule EXACTLY (`_lower_subscript` in
                # gimple_gen_calls.py): an opaque container is a dict only
                # when its resolved type says so, or when the KEY is
                # string-shaped; otherwise it is a list. This used to
                # default to dict while the read defaulted to list, so
                # `val[i]` and `val[i] = ...` on the same opaque local
                # disagreed: the read emitted `mojo_list_get_int(val, i)`
                # and the write `mojo_dict_set_int((MojoDict *)val,
                # mojo_str_from_int(i), ...)`. Writing through a MojoList
                # reinterpreted as a MojoDict scribbles over the list
                # header, and the next _dict_grow free()s a `slots`
                # pointer the allocator never handed out — a
                # POINTER_BEING_FREED_WAS_NOT_ALLOCATED abort. Real repro:
                # ast_rewriter._rewrite_node's `val[i] = _rewrite_node(...)`
                # inside its `isinstance(val, list)` branch, which only
                # became reachable once isinstance stopped truncating
                # pointers (see mojo_isinstance).
                _idx_is_str = ((gimple_ctypes.TypeLattice.is_str(it) or gimple_ctypes.TypeLattice.is_cstr(it))
                               or gimple_ctypes.TypeLattice.is_cstr(gen._get_actual_type(it, idx_v)))
                _static_dict = gimple_ctypes.TypeLattice.is_dict(actual_type)
                _static_other = (gimple_ctypes.TypeLattice.is_set(actual_type)
                                 or gimple_ctypes.TypeLattice.is_list(actual_type))
                _is_dict = _static_dict or (_idx_is_str and not _static_other)
                if _static_dict:
                    _ost_opaque_dict_store(gen, obj_v, idx_v, vtype, v, it,
                                           node.value, node.target.obj,
                                           node.target.index)
                elif _static_other:
                    _ost_opaque_list_store(gen, obj_v, idx_v, vtype, v, it)
                else:
                    # NO static answer: the word's real kind is a RUNTIME fact,
                    # and the registries that answer it are the same three the
                    # read side asks (DESIGN.html R1/R5). Guessing from the KEY
                    # was the remaining crash in this class: a nested container
                    # built by a helper (`tree.setdefault(dept, {})`, then
                    # `tree[dept][person] = ...`) reached the store as an
                    # OPAQUE word while its key was a STRING held in an int64_t
                    # slot, so `_idx_is_str` was false, the guess said "list",
                    # and `mojo_list_set_int` wrote into a dict header
                    # (containers/37 SIGSEGV). A registered set is not
                    # assignable by subscript at all, which is CPython's
                    # TypeError rather than a header write.
                    ip = gen._new_temp('int64_t')
                    gen._cast_into(ip, 'int64_t', f"{obj_v}")
                    isd = gen._call_expr('int', 'mojo_is_registered_dict', [('int64_t', ip)])
                    bb_dict = gen._new_bb(); bb_not_dict = gen._new_bb()
                    bb_list = gen._new_bb(); bb_not_list = gen._new_bb()
                    bb_set = gen._new_bb(); bb_fallback = gen._new_bb()
                    bb_after = gen._new_bb()
                    gen._cond_goto(isd, bb_dict, bb_not_dict)
                    gen._emit_label(bb_dict)
                    _ost_opaque_dict_store(gen, obj_v, idx_v, vtype, v, it,
                                           node.value, node.target.obj,
                                           node.target.index)
                    gen._goto(bb_after)
                    gen._emit_label(bb_not_dict)
                    isl = gen._call_expr('int', 'mojo_is_registered_list', [('int64_t', ip)])
                    gen._cond_goto(isl, bb_list, bb_not_list)
                    gen._emit_label(bb_list)
                    _ost_opaque_list_store(gen, obj_v, idx_v, vtype, v, it)
                    gen._goto(bb_after)
                    gen._emit_label(bb_not_list)
                    iss = gen._call_expr('int', 'mojo_is_registered_set', [('int64_t', ip)])
                    gen._cond_goto(iss, bb_set, bb_fallback)
                    gen._emit_label(bb_set)
                    gen._emit_call('void', '', 'mojo_raise_type_error',
                                   [('char *', gen._intern_string(
                                       "'set' object does not support item assignment"))])
                    gen._goto(bb_after)
                    gen._emit_label(bb_fallback)
                    # Not one of the three registered containers: keep the
                    # pre-existing heuristic answer for such a word.
                    if _is_dict:
                        _ost_opaque_dict_store(gen, obj_v, idx_v, vtype, v, it,
                                               node.value, node.target.obj,
                                               node.target.index)
                    else:
                        _ost_opaque_list_store(gen, obj_v, idx_v, vtype, v, it)
                    gen._goto(bb_after)
                    gen._emit_label(bb_after)
            elif _dsw_sn and not gen._struct_defines_method(_dsw_sn, '__setitem__'):
                # `d[k] = v` on a builtin-`dict` subclass with no
                # `__setitem__` override: store into the backing MojoDict.
                _dsw_dp = gen._new_val('MojoDict *', f"{obj_v}->_data")
                # Record the value type and KEY DOMAIN under the instance name,
                # mirroring the plain-dict arm above: the domain is keyed off
                # the instance (the name the for-loop/keys() lookup resolves),
                # not the backing _data temp, and must be recorded before the
                # cstr conversion below turns the key into a `char *`. Without
                # the key join a `for k in d` over the subclass takes the
                # untracked text path and loses a bool key's boolness.
                if obj_v not in getattr(gen, '_opaque_container_locals', ()):
                    _joined_vt = _join_dict_store(gen, obj_v, node.value, vtype)
                    if _joined_vt is not None:
                        _note_global_dict_store(gen, node.target.obj, _joined_vt)
                    gen._join_dict_key(obj_v, node.target.index, it, idx_v)
                _dsw_kt, _dsw_kv = gen._char_to_cstr(it, idx_v, True, True, node.target.index)
                # The ONE store, like the two arms above (this one had its own
                # `char *` line and its own `mojo_dict_set_int` for everything
                # else, so a float here stored the integer 1 and a bool value
                # lost its `kind == 3` tag).
                gen._emit_dict_int_value_store(_dsw_dp, 'char *', _dsw_kv,
                                              vtype, v, node.value)
            else:
                # Try to find any backing container field for user structs
                _sn_cand = gimple_exprtypes._struct_name_of(ot) if isinstance(ot, str) and gimple_ctypes.TypeLattice.ends_in_star(ot) else None
                _backed = False
                if _sn_cand and not gen._struct_defines_method(_sn_cand, '__setitem__'):
                    sft_c = gen.struct_field_types.get(_sn_cand, {})
                    for _bf in ('_data', 'data', '_array', 'array', 'buffer', 'storage', 'values', '_values', 'items', '_items', 'container', 'inner', '_inner'):
                        if _bf in sft_c:
                            _bft = sft_c[_bf]
                            if isinstance(_bft, str) and gimple_ctypes.TypeLattice.is_dict(_bft):
                                _bdp = gen._new_val('MojoDict *', f"{obj_v}->{gimple_ctypes._safe_field(_bf)}")
                                _, _bkv = gen._char_to_cstr(it, idx_v, True, True, node.target.index)
                                gen._emit_dict_int_value_store(_bdp, 'char *', _bkv, vtype, v, node.value)
                                _backed = True
                                break
                            elif isinstance(_bft, str) and gimple_ctypes.TypeLattice.is_list(_bft):
                                _bpath = f"{obj_v}->{gimple_ctypes._safe_field(_bf)}"
                                elem_b = gen._elem_of(_bpath) or gen._elem_types.get(_bpath) or 'int64_t'
                                _blist = gen._new_val('MojoList *', _bpath)
                                suf_b = _list_store_suffix(gen, vtype, elem_b, v)
                                idx64_b = gen._cast('int64_t', idx_v)
                                ev_cast_b = gen._cast_for_list(vtype, v, suf_b)
                                _note_list_store_kinds(gen, _blist, elem_b, vtype, v, suf_b, (_sn_cand, _bf))
                                gen._rt_void(f"mojo_list_set_{suf_b}", [_blist, f"{idx64_b}", ev_cast_b])
                                _backed = True
                                break
                    # Also try any field that's a container
                    if not _backed:
                        for _bf, _bft in sft_c.items():
                            if isinstance(_bft, str):
                                if gimple_ctypes.TypeLattice.is_dict(_bft):
                                    _bdp = gen._new_val('MojoDict *', f"{obj_v}->{gimple_ctypes._safe_field(_bf)}")
                                    _, _bkv = gen._char_to_cstr(it, idx_v, True, True, node.target.index)
                                    gen._emit_dict_int_value_store(_bdp, 'char *', _bkv, vtype, v, node.value)
                                    _backed = True
                                    break
                                elif gimple_ctypes.TypeLattice.is_list(_bft):
                                    _bpath = f"{obj_v}->{gimple_ctypes._safe_field(_bf)}"
                                    elem_b = gen._elem_of(_bpath) or gen._elem_types.get(_bpath) or 'int64_t'
                                    _blist = gen._new_val('MojoList *', _bpath)
                                    suf_b = _list_store_suffix(gen, vtype, elem_b, v)
                                    idx64_b = gen._cast('int64_t', idx_v)
                                    ev_cast_b = gen._cast_for_list(vtype, v, suf_b)
                                    _note_list_store_kinds(gen, _blist, elem_b, vtype, v, suf_b, (_sn_cand, _bf))
                                    gen._rt_void(f"mojo_list_set_{suf_b}", [_blist, f"{idx64_b}", ev_cast_b])
                                    _backed = True
                                    break
                if _backed:
                    pass  # handled
                elif not gen._emit_struct_subscript_write(obj_v, ot, idx_v, v, vtype):
                    # GIMPLE strict: raw pointer subscript write needs address in a register.
                    # e.g. int64_t *ptr; ptr[i] = 0  must use _mojo_at_int64_t helper.
                    if gimple_ctypes.TypeLattice.ends_in_star(ot):
                        elem_t = ot[:-2].rstrip()  # e.g. 'int64_t' from 'int64_t *'
                        if elem_t in gen.struct_field_types:
                            # Struct values can't sit in GIMPLE registers, so an
                            # aggregate `*addr = v` is not emittable; copy the
                            # struct into the slot field by field instead.
                            fields = gen.struct_field_types[elem_t]
                            if fields and vtype == f'{elem_t} *':
                                gen._ptr_helpers_needed.add(elem_t)
                                idx64 = gen._cast('int64_t', idx_v)
                                ptr_typed = gen._cast(ot, f"{obj_v}")
                                addr = gen._rt_call(ot, f"_mojo_at_{gimple_ctypes._c_id(elem_t)}", [f"{ptr_typed}", f"{idx64}"])
                                for fname, ftype in fields.items():
                                    safe_fn = gimple_ctypes._safe_field(fname)
                                    if gimple_ctypes.re.match(r'^.+\[\d+\]$', ftype):
                                        # Fixed-size-array field (marker
                                        # "ElemCtype[N]", see
                                        # _FIXED_ARRAY_ANN_RE): the field
                                        # is a real embedded C array, not
                                        # a scalar/pointer value — it
                                        # can't be read into a GIMPLE
                                        # register via `_new_val` (that
                                        # emitted an illegal
                                        # `int64_t[6] _tN;` local
                                        # declaration) nor assigned with
                                        # plain `=` (C arrays aren't
                                        # assignable). A whole-array
                                        # `memcpy` is the correct C
                                        # equivalent of Mojo's by-value
                                        # array-field copy semantics.
                                        # The byte count must be a
                                        # SIMPLE operand (a literal or a
                                        # plain variable) — `-fgimple`
                                        # rejects `sizeof(addr->field)`
                                        # ("expected expression before
                                        # 'sizeof'": its sizeof grammar
                                        # only accepts a bare TYPE NAME,
                                        # never an arbitrary expression;
                                        # see _gen_stmt_VarDecl's boxed-
                                        # mut-local allocator comment for
                                        # the same finding). Resolve the
                                        # element ctype + count from
                                        # self._array_field_sizes (the
                                        # authoritative source populated
                                        # at struct registration) rather
                                        # than re-parsing `ftype`.
                                        _ainfo = gen._array_field_sizes.get(elem_t, {}).get(fname)
                                        if _ainfo:
                                            _ect, _acnt = _ainfo
                                        else:
                                            _am = gimple_ctypes.re.match(r'^(.+)\[(\d+)\]$', ftype)
                                            _ect, _acnt = (_am.group(1), int(_am.group(2))) if _am else ('int64_t', 1)
                                        if gen._has_scalar_ctype_size(_ect):
                                            # Scalar element type: `sizeof(int64_t)` itself
                                            # is rejected by GIMPLE's sizeof grammar (see
                                            # above), so use a literal byte count computed
                                            # in Python instead.
                                            _nbytes = gen._scalar_ctype_size(_ect, 8) * _acnt
                                        else:
                                            # Struct element type: unlike a scalar typedef,
                                            # `sizeof(StructName)` (a bare aggregate type
                                            # name) IS accepted by GIMPLE — this is the same
                                            # pattern already used for `calloc(1, sizeof(...))`
                                            # struct allocation elsewhere in this codegen.
                                            _esz = gen._new_val('int64_t', f"(int64_t) sizeof({_ect})")
                                            _nbytes = gen._binop('int64_t', _esz, '*', f"{_acnt}")
                                        build.call_void(gen, 'memcpy',
                                            [f'{addr}->{safe_fn}',
                                             f'{v}->{safe_fn}', f'{_nbytes}'], True)
                                        continue
                                    fv = gen._new_val(ftype, f"{v}->{safe_fn}")
                                    build.assign(gen, f'{addr}->{safe_fn}', f'{fv}')
                                # The presence words are not in `fields` (see
                                # StructDef.presence_fields): copy them too, so
                                # the copy answers hasattr as its source does.
                                gimple_ctypes.presence_copy_emit(
                                    gen, gen._struct_name_owner.get(elem_t), addr, v, '->')
                            else:
                                # Last-resort: try to dispatch to __setitem__ if the
                                # method exists but wasn't caught by earlier checks.
                                #
                                # `obj_v` is bound on BOTH arms of the
                                # `_arr_tgt` test above, so the former
                                # `'obj_v' in locals()` probe read True there
                                # in real Python and its `or True` made the
                                # condition constant anyway. It is spelled
                                # plainly here because a bare `locals()` call
                                # is one of the builtins the compiled path
                                # still cannot lower: the self-host closure
                                # emitted an `unavailable in compiled mode`
                                # weak stub for it, and evaluating the probe
                                # tested `'obj_v' in <stub's 0>` before the
                                # `or True` short-circuit could discard it.
                                # Pinned by test_selfhost_no_locals_pin.py.
                                _fallback_r = gmp._lower_struct_subscript_dunder(
                                    gen, ot if gimple_ctypes.TypeLattice.ends_in_star(ot) else f'{elem_t} *',
                                    obj_v,
                                    '__setitem__', [(it, idx_v), (vtype, v)])
                                if _fallback_r is not None:
                                    return  # handled by __setitem__
                                gimple_ctypes._debug_note('struct subscript write dropped',
                                            f'{elem_t}[...] = {vtype}')
                                raise RuntimeError(
                                    f"cannot compile module: `{elem_t}[...] = ...` "
                                    f"subscript store on user-defined struct "
                                    f"{elem_t!r} (no `__setitem__` method and "
                                    "no backing container field) — this codegen "
                                    "can't represent it as compiled C without "
                                    "silently dropping the store; falling back "
                                    "to interpreting this module from source instead")
                        else:
                            gen._ptr_helpers_needed.add(elem_t)
                            idx64 = gen._cast('int64_t', idx_v)
                            # Cast obj_v to the pointer type (it may be stored as integer)
                            ptr_typed = gen._cast(ot, f"{obj_v}")
                            addr = gen._rt_call(ot, f"_mojo_at_{gimple_ctypes._c_id(elem_t)}", [f"{ptr_typed}", f"{idx64}"])
                            v_cast = gen._new_temp(elem_t)
                            gen._safe_coerce_emit(vtype, elem_t, v, v_cast)
                            build.assign(gen, f'*{addr}', f'{v_cast}')
                    elif (isinstance(ot, str)
                          and ot in gimple_ctypes._DTYPE_SCALAR_CTYPES
                          and not gimple_ctypes.TypeLattice.is_word(ot)):
                        # Scalar-erased SIMD/Scalar lane WRITE (same model and
                        # reason as the read arm in `_lower_subscript`, and as
                        # the MultiAssign chain's copy): the erased value IS the
                        # lane, so assign the slot instead of emitting
                        # `scalar[i] = x`, which gcc rejects. Every dtype C
                        # type is here, not just the floats: an integer SIMD
                        # value is one narrow C scalar too.
                        if vtype == ot:
                            gen._copy(f"{obj_v}", f"{v}")
                        else:
                            _wv = gen._new_temp(ot)
                            gen._safe_coerce_emit(vtype, ot, v, _wv)
                            gen._copy(f"{obj_v}", _wv)
                    else:
                        build.assign(gen, f'{obj_v}[{idx_v}]', f'{v}')
    elif isinstance(node.target, gimple_ctypes.SliceExpr):
        # `x[a:b] = y` / `x[:] = y` / `x[::k] = y` — a real in-place splice
        # of a list, matching Python semantics (remove the slice's slots,
        # insert `y`'s elements at `start`, growing/shrinking the list).
        # Before this branch existed the trailing `else: pass` below
        # silently dropped the whole store — no error, no mutation
        # (“CODEGEN: bounded/full slice-assignment (`x[a:b] = y`”). The bounded
        # case shares the exact bound-normalization (`_lower_slice_bounds`)
        # of slice READS and `del x[a:b]`, and the same MojoList*-or-assume
        # ambiguity handling as `del x[a:b]`.
        stgt = node.target
        ot, obj_v = gen.lower_expr(stgt.obj)
        if gimple_ctypes.TypeLattice.is_str(ot) or gimple_ctypes.TypeLattice.is_cstr(ot):
            # `s[a:b] = ...` is not valid Python (str is immutable).
            raise RuntimeError(
                "cannot compile module: slice-assignment to a string "
                "target is not valid (strings are immutable) — falling "
                "back to interpreting this module from source instead")
        if gimple_ctypes.TypeLattice.is_bytes(ot):
            # `ba[a:b] = <bytes>` — bytearray slice-assign (splice). Only
            # the unstepped form is valid Python for a size-changing RHS;
            # a stepped bytearray slice-assign requires matching lengths
            # and is rare — handle the common case, fall through otherwise.
            if gimple_ctypes.TypeLattice.is_bytes(vtype):
                _rhs_b = v
            elif gimple_ctypes.TypeLattice.is_list(vtype):
                _rhs_b = gen._rt_call('MojoBytes *', 'mojo_bytes_from_list', [f"{v}"])
            else:
                _rhs_b = gen._coerce_to_type('int64_t', 'MojoBytes *', gen._to_int64(vtype, v))
            if not stgt.step:
                start_v, stop_v = gen._lower_slice_bounds(stgt)
                gen._rt_void('mojo_bytearray_splice', [f"{obj_v}", f"{start_v}", f"{stop_v}", f"{_rhs_b}"])
                return
        lp = obj_v if gimple_ctypes.TypeLattice.is_list(ot) else gen._coerce_to_type(
            'int64_t', 'MojoList *', gen._to_int64(ot, obj_v))
        # RHS (`vtype`, `v`) is already lowered above. Both splice paths
        # read it as a MojoList* (raw int64_t element slots) — a list/tuple
        # literal or any list-typed expression. `x[:] = some_dict` is real
        # Python too (splices in the dict's keys) — DESIGN.html R1/R5,
        # shares _materialize_as_list with the tuple/list-unpack targets.
        rhs = gen._materialize_as_list(vtype, v)
        if not stgt.step:
            # `x[:] = y` / `x[a:b] = y` — a real element-shifting splice
            # (delete [start:stop), insert y's elements at start, grow or
            # shrink). Shares `_lower_slice_bounds` (and thus the exact
            # negative-index / omitted-stop normalization) with slice READS
            # and `del x[a:b]`.
            start_v, stop_v = gen._lower_slice_bounds(stgt)
            # The kind of the slots `rhs` contributes, for the target's
            # kinds row (`_kinds_splice_range`): `rhs`'s own row wins at run
            # time, so this static element kind only describes an rhs that
            # carries none (`x[0:1] = [7.5]`). 0 = not known.
            _rhs_ct = gen._elem_types.get(_as_str(v))
            _rhs_kind = (ginf._TUPLE_SLOT_KIND_BYTE.get(_as_str(_rhs_ct))
                         if _rhs_ct else None)
            gen._rt_void('mojo_list_splice',
                         [f"{lp}", f"{start_v}", f"{stop_v}", rhs,
                          f"'{_rhs_kind}'" if _rhs_kind else '0'])
        else:
            # `x[a:b:k] = y` — an "extended slice" assignment: no size
            # change, each selected slot overwritten in order, and Python
            # requires len(y) to equal the slot count (the runtime helper
            # reports + exits on a mismatch). `has_start`/`has_stop` let
            # the runtime tell an omitted bound from an explicit 0, which
            # matters for the sign of `k` (Python's slice.indices rules).
            step_t, step_v = gen.lower_expr(stgt.step)
            step64 = gen._to_int64(step_t, step_v)
            if stgt.start:
                st_t, st_v = gen.lower_expr(stgt.start)
                start64 = gen._to_int64(st_t, st_v)
                has_start = '1'
            else:
                start64, has_start = '0', '0'
            if stgt.stop:
                sp_t, sp_v = gen.lower_expr(stgt.stop)
                stop64 = gen._to_int64(sp_t, sp_v)
                has_stop = '1'
            else:
                stop64, has_stop = '0', '0'
            gen._rt_void('mojo_list_assign_step', [f"{lp}", f"{has_start}", f"{start64}", f"{has_stop}", f"{stop64}", step64, rhs])
    elif (isinstance(node.target, gimple_ctypes.CallExpr)
            and isinstance(node.target.func, gimple_ctypes.MemberExpr)
            and not node.target.args
            and not getattr(node.target, 'kwargs', None)):
        # `recv.accessor() = value` where `accessor` is a zero-argument
        # method returning `ref[self.<field>]` (Node.next/prev in
        # LinkedList.append: `addr[].next() = ...`,
        # `self._tail.value()[].next() = addr`). The store goes to the
        # field the accessor references, with the MemberExpr arm's own
        # coercion. Without this arm the statement fell through the
        # whole chain: the RHS was lowered (side effects and all) and
        # the store itself vanished, leaving every node's links at
        # their calloc zeros (measured: append linked nothing, so a
        # 3-element list iterated as empty/1-long). Declines (returns
        # without storing) unless the method's registered candidate
        # carries a `ref_field` (a `-> ref[self.<field>]` accessor whose
        # body is the single `return self.<field>`, recorded at
        # registration in module_gen -- the parser strips the `ref[...]`
        # prefix from `ret_ann`, so the field is not recoverable there)
        # and the field is known.
        _ot_r, _ov_r = gen.lower_expr(node.target.func.obj)
        _sn_r = (gimple_exprtypes._struct_name_of(_ot_r)
                 if isinstance(_ot_r, str)
                 and gimple_ctypes.TypeLattice.ends_in_star(_ot_r) else '')
        _field_r = ''
        if _sn_r:
            from mojo.backend_gimple.emit_methods import _gmm_sms_key
            _mname_r = _as_str(node.target.func.member)
            for _cand_r in gen._struct_method_signatures.get(
                    _gmm_sms_key(_sn_r, _mname_r), []):
                if _cand_r.get('param_ctypes'):
                    continue
                _field_r = _as_str(_cand_r.get('ref_field') or '')
                if not _field_r:
                    _rm_r = re.match(r'\s*ref\[\s*self\.([A-Za-z_]\w*)\s*\]',
                                     _as_str(_cand_r.get('ret_ann') or ''))
                    if _rm_r:
                        _field_r = _rm_r.group(1)
                if _field_r:
                    break
        _ft_r = (gen.struct_field_types.get(_sn_r, {}).get(_field_r)
                 if _field_r else None)
        if _ft_r:
            _op_r = '->' if gimple_ctypes.TypeLattice.ends_in_star(_ot_r) else '.'
            gen._safe_coerce_emit(
                vtype, _ft_r, v,
                f'{_ov_r}{_op_r}{gimple_ctypes._safe_field(_field_r)}')
            gimple_ctypes.presence_set_emit(
                gen, gen._struct_name_owner.get(_sn_r), _field_r, _ov_r, _op_r)
            return
    elif isinstance(node.target, gimple_ctypes.CallExpr) and isinstance(node.target.func, gimple_ctypes.IdentExpr) \
            and node.target.func.name == '__get_address_as_uninit_lvalue' \
            and node.target.args:
        # __get_address_as_uninit_lvalue(addr) = val  →  *(T *)addr = val
        # addr is an int64_t holding raw pointer bits; val is the value to store.
        addr_t, addr_v = gen.lower_expr(node.target.args[0])
        ptr_tmp = gen._new_temp('int64_t *')
        gen._safe_coerce_emit(addr_t, 'int64_t *', addr_v, ptr_tmp)
        val_tmp = gen._new_temp(vtype)
        gen._safe_coerce_emit(vtype, vtype, v, val_tmp)
        build.assign(gen, f'*{ptr_tmp}', f'{val_tmp}')
    else:
        pass


def _gen_stmt_AugAssignStmt(gen, node):
    base_op = node.op[:-1]
    # `flag = True; flag += 1` is the INTEGER 2 in Python: the augmented
    # arithmetic REBINDS the target to the operator's result, so the bool
    # print mark the first store set must be cleared by the same rule every
    # plain store uses (flow/25 printed True for 2).
    if isinstance(node.target, gimple_ctypes.IdentExpr):
        _record_bool_valued(gen, node.target.name, gimple_ctypes.BinaryOp(
            op=base_op, left=node.target, right=node.value,
            line=getattr(node, 'line', 0), col=getattr(node, 'col', 0)))
    # Box tracking (part 4, further, test_python_object): `c += 100` on a
    # box local lowers through the fake BinaryOp below, so the box
    # expression check runs on that op — `c` stays a box (and a truediv
    # keeps its double-bits flag through the rebind).
    if (isinstance(node.target, gimple_ctypes.IdentExpr)
            and base_op in ('+', '-', '*', '/', '%', '**')):
        _fake = gimple_ctypes.BinaryOp(op=base_op,
                                       left=node.target, right=node.value)
        _bx, _dbl = _py_box_expr(gen, _fake)
        if _bx:
            gen._pybox_vars.add(node.target.name)
            if _dbl:
                gen._pybox_double_vars.add(node.target.name)
            else:
                gen._pybox_double_vars.discard(node.target.name)
    # For augmented assignments, use lower_expr with a fake BinaryOp to get proper type handling
    # This includes string concatenation, list concatenation, etc.
    # '@' (matrix-multiply, `a @= b`) must go through this path too — it
    # has no native C operator, so falling into the `else` branch below
    # (which builds a raw `{lv} {c_op} {rv}` C expression via _BIN_OPS,
    # whose .get(base_op, base_op) fallback returns the literal '@' verbatim
    # since _BIN_OPS has no '@' entry) emitted a bare `@` token straight
    # into the GIMPLE C output — invalid syntax ("stray '@' in program" /
    # "expected ';' before 'b'", real repro: Lib/operator.py's
    # `def imatmul(a, b): a @= b; return a`). Routing through lower_expr's
    # BinaryOp path instead reaches _lower_binary's own `if node.op == '@':
    # return self._lower_matmul(node)` case, the same dunder-dispatch
    # `a.__matmul__(b)` lowering plain `a @ b` already uses.
    # `s OP= v` on a struct that defines `__iOP__` is that in-place method,
    # which mutates the receiver and rebinds nothing.
    _inplace = _struct_operator_receiver(gen, base_op, node.target, True)
    if _inplace is not None:
        gen.lower_expr(gimple_ctypes.CallExpr(
            gimple_ctypes.MemberExpr(node.target, _inplace, node.line, node.col),
            [node.value], [], node.line, node.col))
        return
    # Runtime objects: try in-place or regular method dispatch
    _rt_dunder = _STRUCT_OP_DUNDER.get(base_op)
    if _rt_dunder is not None and isinstance(node.target, gimple_ctypes.IdentExpr):
        _tname = node.target.name
        if getattr(gen, '_rtobj_kinds', {}).get(('l', _tname)):
            try:
                # Try __iop__ first if it makes sense, else __op__
                _iop = '__i' + _rt_dunder[2:] if len(_rt_dunder) > 2 else None
                # Try iop first
                if _iop:
                    try:
                        gen.lower_expr(gimple_ctypes.CallExpr(
                            gimple_ctypes.MemberExpr(node.target, _iop, node.line, node.col),
                            [node.value], [], node.line, node.col))
                        return
                    except Exception:
                        pass
                res = gen.lower_expr(gimple_ctypes.CallExpr(
                    gimple_ctypes.MemberExpr(node.target, _rt_dunder, node.line, node.col),
                    [node.value], [], node.line, node.col))
                # (A "rebind the target" call to `gen._assign_to_name` stood here,
                # guarded by `hasattr`. No such method exists, so in Python the guard
                # was always False; the compiled compiler lowers the call itself and
                # the stage2 link failed on `_GimpleGen__assign_to_name`. The result
                # of the dunder call is the object the operator produced, so there is
                # nothing to rebind.)
                return
            except Exception:
                pass
    # `lst += other` is Python's IN-PLACE `list.__iadd__`: it extends the
    # SAME list object, which aliasing observes — `alias = lst;
    # alias += [9]; print(lst is alias, lst)` printed
    # `False [1, 2, 3, 1, 2, 3]` where CPython prints the extended list and
    # True (flow/25). The fake BinaryOp below is `lst = lst + other`, a
    # CONCAT, which builds a new list.
    if (base_op == '+'
            and isinstance(node.target, gimple_ctypes.IdentExpr)
            and gimple_ctypes.TypeLattice.is_list(
                _as_str(gen._type_of(node.target.name)))):
        _it_t, _it_v = gen.lower_expr(node.target)
        _ir_t, _ir_v = gen.lower_expr(node.value)
        if gimple_ctypes.TypeLattice.is_list(_as_str(_ir_t)):
            gen._rt_void('mojo_list_extend',
                         [f"{_as_str(_it_v)}", f"{_as_str(_ir_v)}"])
            return
    # `s |= other` on a set is Python's IN-PLACE `set.__ior__`: it adds `other`'s elements to the
    # SAME set. The fake BinaryOp below is `s = s | other`, which builds a whole new set (every
    # element re-added, strings strdup'd) and leaves the old one behind; the compiler's own
    # accumulation loops (`acc |= walk(child)`, 108 of them) were quadratic in that, and the
    # self-hosted binary never frees the discarded copies (a live-allocation sample of
    # `--dump-full fire.py` put ~2 GB of 25 in `mojo_set_union` alone).
    if (base_op == '|'
            and isinstance(node.target, gimple_ctypes.IdentExpr)
            and gimple_ctypes.TypeLattice.is_set(_as_str(gen._type_of(node.target.name)))):
        _st_t, _st_v = gen.lower_expr(node.target)
        _sr_t, _sr_v = gen.lower_expr(node.value)
        if gimple_ctypes.TypeLattice.is_set(_as_str(_sr_t)):
            gen._rt_void('mojo_set_update', [f"{_as_str(_st_v)}", f"{_as_str(_sr_v)}"])
            return
    if base_op in ('//', '**', '+', '-', '*', '/', '%', '|', '&', '^', '<<', '>>', '@'):
        if (base_op == '|'
                and isinstance(node.target, gimple_ctypes.IdentExpr)
                and gimple_ctypes.TypeLattice.is_dict(gen._type_of(node.target.name))):
            gen._rt_void('mojo_frozendict_check_no_mut_method',
                         [f"{gen._cname(node.target.name)}", '"__ior__"'])
        fake  = gimple_ctypes.BinaryOp(op=base_op, left=node.target, right=node.value)
        vtype, v = gen.lower_expr(fake)
    else:
        c_op = gimple_ctypes._BIN_OPS.get(base_op, base_op)
        rtype, rv = gen.lower_expr(node.value)
        if isinstance(node.target, gimple_ctypes.IdentExpr):
            tname  = node.target.name
            ttype  = gen._type_of(tname)
            arith  = gimple_ctypes.TypeLattice.join(ttype, rtype)
            lv_a   = gen._cname(tname)
            rv_a   = rv
            if ttype != arith:
                ct = gen._cast(arith, f"{gen._cname(tname)}")
                lv_a = ct
            if rtype != arith:
                ct = gen._cast(arith, rv)
                rv_a = ct
            tmp = gen._binop(arith, f"{lv_a}", f"{c_op}", f"{rv_a}")
            vtype, v = arith, tmp
        else:
            # Skip emitting comment to avoid GIMPLE global-passing issues
            return
    if isinstance(node.target, gimple_ctypes.IdentExpr):
        tname = node.target.name
        # If the target is a heap-boxed mutable capture, _write_dest
        # returns the DEREFERENCED box (`*name`, an lvalue of the
        # pointee type) — the coercion target must be the POINTEE
        # ctype, not the box pointer ctype, or the value gets
        # pointer-cast and assigned into a non-pointer lvalue
        # (GCC: "assignment to 'int64_t' from 'int64_t *'" — real bug
        # found via test_locks.mojo's `_ = time_function(test_atomic)`
        # where `_` is boxed because a nested async closure reassigns
        # it). _type_of normally returns the pointee, but its
        # `name not in self._captures` guard skips the boxed branch
        # when the name is ALSO a regular env capture, so resolve the
        # pointee explicitly here.
        if tname in getattr(gen, '_boxed_mut_locals', {}):
            dst = gen._boxed_mut_locals[tname]
        elif (tname in gen._global_var_types
                and (gen._in_toplevel_gen
                     or tname in getattr(gen, '_func_declared_globals', ()))):
            # Mirror _write_dest's own "is this write actually landing
            # on the module globals struct?" check: _type_of only ever
            # consults var_types (LOCAL variable types), never
            # _global_var_types/_global_c_decl_types, so for a genuine
            # module-level global (no enclosing function needed for a
            # plain top-level statement — see _write_dest's identical
            # `_in_toplevel_gen` check) it silently fell back to its
            # generic 'int64_t' default. _write_dest's OWN lvalue is
            # correctly typed (the real struct field, e.g. `char *`),
            # so coercing the computed value as if the destination
            # were int64_t produced a genuine, real type mismatch —
            # "assignment to 'char *' from 'int64_t'" — for something
            # as ordinary as a top-level `X += " world"` on a string
            # global (found via Tools/build/generate_token.py's own
            # `token_h_template += """..."""`).
            dst = gen._global_dst_ctype(tname)
        else:
            dst = gen._type_of(tname)
        # `k += 1` IS an assignment, so it goes through the SAME chokepoint
        # the plain AssignStmt path uses (`_track_pointer_actual_type` is
        # what carries `_actual_types`, `_elem_types`, `_dict_val_types`
        # and `_int_word_vals` from the value being stored onto the name
        # being stored into). This path was the one write-side site that
        # skipped it, which is silent rather than loud: `k = 3000000000`
        # then `k += 1` loses the "this value is a plain integer" record
        # that `_lower_IntLiteral` seeded, so `d[k] = 1` goes to
        # `mojo_dict_set_int_kw` and the runtime's range-only
        # discriminator calls address 3000000001 a `char *`
        # (bugs/RUNTIME_int64_key_above_2gb_dereferenced_as_pointer.md) —
        # a SIGSEGV in the middle of a perfectly ordinary increment loop.
        # The chokepoint's own `discard` branch is what keeps it sound:
        # `k += "x"` clears the record rather than leaving it.
        # A BOX-HOLDING local (`x = 9` then `x /= 2`, or a bool beside an
        # int) is the `int64_t` word: the augmented store is a store of a NEW
        # kind into it, so it boxes by kind exactly as the plain-assignment
        # path does. Without this a double result was C-cast into the box
        # slot (`y += 0.5` printed 13 for 13.5, min/float_arith).
        # A MODULE-LEVEL name is a struct field with its own declared C type
        # and its own read path (`_global_dst_ctype`); the box rule is for
        # locals. Boxing a global's store put a heap word into an int64_t
        # field the global reader never unboxes (`x = 9; x /= 2; print(x)`
        # printed the box's address, the
        # gimple_float_augmented_assignment_widens_a_module_global runner row).
        _is_mod_global = (
            tname in gen._global_var_types
            and (getattr(gen, '_in_toplevel_gen', False)
                 or tname in getattr(gen, '_func_declared_globals', ())))
        if _is_mod_global:
            vtype, v = ginf.number_global_store(gen, tname, dst, vtype, v)
        if not _is_mod_global and ginf.mixed_box_name(gen, tname):
            v, vtype = ginf.box_mixed_store(gen, node.value, vtype, v, tname)
            _bv = gen._cname(tname)
            gen._word_mark_boxed(_bv)
            gen._word_mark_tagged(_bv)
            gen._dyn_word_locals.add(tname)
            dst = 'int64_t'
        gen._track_pointer_actual_type(tname, dst, v, vtype)
        gen._safe_coerce_emit(vtype, dst, v, gen._write_dest(tname))
        # The augmented store REBINDS the target to the operator's result --
        # a value that is never a copy of a recorded `d[k]` read -- so both
        # per-name dict records must not survive it: an un-cleared record
        # made every consumer plus the repr answer off the OLD entry (the
        # measured `z = d["f"]; z += 1; print(z)` printing False for the
        # `mojo_add_words` result 1 that is correctly on the word). The
        # in-place arms above (`lst += other`, `s |= other`, a struct
        # `__iOP__`) return before this store and rebind nothing, so their
        # name keeps its value and any record with it.
        _note_dict_read_src(gen, tname, v)
        # BUG-2026-035 residual D: the aug store hook. The fake BinaryOp's
        # result `v` was just lowered — if THIS operation went native (both
        # operands fw-evidenced), `v` is an fw temp and the target keeps its
        # provenance (`h += 1` in the game's loop); anything else (a helper
        # result, a container/string op) leaves the central `_write_dest`
        # discard standing. Globals are not locals — skipped.
        if not _is_mod_global and v in gen._fw_temps:
            ginf._fw_set_local(gen, tname, True)
    elif isinstance(node.target, gimple_ctypes.MemberExpr):
        # `sys.argv = [...]` — a whole-list rebind. Reads lower to
        # mojo_get_argv() (see _lower_MemberExpr's sys/argv case), so the
        # write needs the matching runtime store or it is silently
        # dropped: fire.py's own CLI strips its `--dump`/`--dump-full`
        # flags exactly this way before `input_file = sys.argv[1]`, and
        # without this the compiled binary kept the unstripped argv and
        # used the FLAG as the input filename (bootstrap stage 2/3 wrote
        # `--dump.ci` instead of `<basename>.ci` for every file).
        if (isinstance(node.target.obj, gimple_ctypes.IdentExpr)
                and node.target.obj.name == 'sys'
                and node.target.member == 'argv'):
            _av = v if gimple_ctypes.TypeLattice.is_list(vtype) else gen._coerce_to_type(
                vtype, 'MojoList *', v)
            gen._emit_call('void', '', 'mojo_replace_argv',
                            [('MojoList *', _av)])
            return
        _cattr_w = gmp._resolve_class_attr_write_target(gen, node.target)
        if _cattr_w is not None:
            gtype, gname = _cattr_w
            if (gimple_ctypes.TypeLattice.is_int_word(gtype)
                    and not gimple_ctypes.TypeLattice.is_int_word(vtype)
                    and (gimple_ctypes.TypeLattice.is_list(vtype)
                         or gimple_ctypes.TypeLattice.is_dict(vtype)
                         or gimple_ctypes.TypeLattice.is_set(vtype)
                         or gimple_ctypes.TypeLattice.is_bytes(vtype))):
                # The global's recorded type is the word placeholder the
                # field-typing pass leaves for a container; the value has
                # its real container type, and the global is declared as
                # that container. Store the pointer, not a boxed word (which
                # would assign int64_t to a MojoList * global).
                gtype = vtype
            gen._safe_coerce_emit(vtype, gtype, v, gname)
            return
        _dv = gen._annotation_dict_val_type(getattr(node, 'type_ann', None))
        if _dv is not None:
            gen._dict_val_types[node.target.member] = _dv
        ot, ov = gen.lower_expr(node.target.obj)
        if gimple_ctypes.TypeLattice.is_int_word(ot):
            # See the AssignStmt MemberExpr branch above for why this
            # calls _mojo_dispatch_setattr, not the bare mojo_setattr
            # runtime stub (a no-op fallback, not a real implementation).
            member_str = node.target.member
            key_slit = gen._intern_string(gimple_ctypes._c_escape(member_str))
            key_tmp = gen._new_val('char *', f"{key_slit}")
            v64 = ginf.dispatch_store_word(gen, _as_str(member_str), vtype, v)
            vp_tmp = gen._cast('void *', ov)
            gen._emit_call('void', '', '_mojo_dispatch_setattr',
                            [('void *', vp_tmp), ('char *', key_tmp), ('int64_t', v64)])
        elif (gimple_exprtypes._struct_name_of(ot) in gimple_ctypes._FIXED_RUNTIME_STRUCT_NAMES
              and node.target.member not in gen.struct_field_types.get(gimple_exprtypes._struct_name_of(ot), {})):
            # Step 4 (bugs/hard/CODEGEN_dynamic_attribute_on_generic_
            # object.md), augmented-assignment analogue of the plain
            # AssignStmt MemberExpr branch above — same fixed-layout
            # runtime struct (e.g. MojoBoundMethod), unknown field:
            # route through dynamic-attribute dispatch instead of a
            # direct `->member = v` GCC would reject.
            member_str = node.target.member
            key_slit = gen._intern_string(gimple_ctypes._c_escape(member_str))
            key_tmp = gen._new_val('char *', f"{key_slit}")
            v64 = ginf.dispatch_store_word(gen, _as_str(member_str), vtype, v)
            vp_tmp = gen._cast('void *', ov)
            gen._emit_call('void', '', '_mojo_dispatch_setattr',
                            [('void *', vp_tmp), ('char *', key_tmp), ('int64_t', v64)])
        elif gen._is_except_as_member_target(node.target.obj):
            # Augmented-assignment analogue of the AssignStmt MemberExpr
            # branch above (`err.filename += ...` on a caught exception
            # object) — see `_is_except_as_member_target`/
            # `self._except_as_names` and bugs/hard/
            # CODEGEN_dynamic_attribute_on_generic_object.md's "Residual
            # gap: caught exception objects" section.
            gen._emit_dynattr_setattr_dispatch(node.target.member, vtype, v, ot, ov)
        else:
            # Mirrors _gen_stmt_AssignStmt's identical MemberExpr
            # struct-field branch: look up the field's REAL declared C
            # type and coerce the computed value to it instead of a raw
            # `->member = v` emit. Without this, `self.is_docstring |=
            # is_docstring` (a bool dataclass field, declared plain
            # `int` per this codegen's bool representation) — where the
            # RHS is computed via the BinaryOp `|` path a few lines up
            # and widened to `int64_t` (an unannotated `is_docstring=
            # False` keyword param defaults to int64_t) — assigned that
            # int64_t straight into the `int` field with no cast, a
            # hard GIMPLE verifier rejection ("non-trivial conversion
            # in 'var_decl'"), since -fgimple requires an explicit
            # narrowing cast, unlike ordinary C. Real repro: Tools/
            # i18n/pygettext.py's `Message.add_location`. See
            # COMPILE_FAIL_Tools_i18n_pygettext.
            op = '->' if '*' in _as_str(ot) else '.'
            struct_name = gimple_exprtypes._struct_name_of(ot)
            field_type = gen.struct_field_types.get(struct_name, {}).get(node.target.member, vtype)
            vtype, v = ginf.number_field_store(gen, struct_name, node.target.member, vtype, v)
            gen._safe_coerce_emit(vtype, field_type, v, f"{ov}{op}{gimple_ctypes._safe_field(node.target.member)}")
            gimple_ctypes.presence_set_emit(gen, gen._struct_name_owner.get(struct_name), node.target.member, ov, op)
            # BUG CODEGEN_fw_provenance_struct_fields: the AugAssign field-
            # store hook — op-aware, because the stored value is `f op RHS`,
            # not the RHS alone. For the ops the native fw arm covers, the
            # result is plain exactly when the RHS is (the field's own read is
            # evidenced by source 7 while it is undemoted; a demoted field's
            # read keeps the helper, which preserves the box — so the RHS check
            # is the whole question). `//`/`%` go native ONLY with a literal
            # divisor (`_fw_lit_divmod`); a non-literal divisor routes through
            # the checked helper, whose INT64_MIN // -1 answer is a bignum, so
            # anything but a literal divisor demotes. Every other op (`/` is a
            # double, `**` a bignum producer) demotes unconditionally.
            from mojo.backend_gimple import emit_exprs as _gex_fw
            # `node.op` is the FULL augmented token (`'+='`); the base
            # operator is it without the trailing `=` (the `node.op[:-1]`
            # emit_stmts' own AugAssign handler uses).
            _fw_aug_op = _as_str(node.op)
            if _fw_aug_op.endswith('='):
                _fw_aug_op = _fw_aug_op[:-1]
            if _fw_aug_op in ('+', '-', '*', '&', '|', '^', '<<', '>>'):
                _gex_fw._fw_note_field_store(gen, struct_name,
                                             node.target.member, node.value, v)
            else:
                _fw_cv = _gex_fw._const_int_fold_text(gen, node.value)
                _fw_ldm = (_fw_cv != '' and _fw_cv != '0' and _fw_cv != '-1')
                if not (_fw_aug_op in ('//', '%') and _fw_ldm):
                    _gex_fw._fw_note_field_store_force(gen, struct_name,
                                                       node.target.member)
    elif isinstance(node.target, gimple_ctypes.SubscriptExpr):
        # Fixed-size-array struct field write: `obj.field[idx] = ...` /
        # `obj.field[idx] += ...` (whole-element assignment, e.g. a
        # constructor-call RHS). See _array_field_elem_ptr's docstring —
        # must run before the generic `self.lower_expr(node.target.obj)`
        # below, which has no notion of the fixed-array field shape.
        _arr_tgt = (gen._array_field_elem_ptr(node.target.obj)
                    if isinstance(node.target.obj, gimple_ctypes.MemberExpr) else None)
        if _arr_tgt is not None:
            ot, obj_v = _arr_tgt
        else:
            ot, obj_v = gen.lower_expr(node.target.obj)
        it, idx_v  = gen.lower_expr(node.target.index)
        # Augmented-assignment analogue of the AssignStmt pointer-store arm
        # above (same shape, same reasoning).
        if (getattr(node.target, 'attrs', None)
                or (isinstance(node.target.index, gimple_ctypes.IntLiteral)
                    and getattr(node.target.index, 'raw', None) == '')):
            _ptw = gmp._pointer_element_address_at(gen, node.target, ot, obj_v, idx_v, 1)
            if _ptw is not None and not gmp._elem_is_struct_ctype(_ptw[2]):
                _ptw_sv = gen._new_temp(_ptw[2])
                gen._safe_coerce_emit(vtype, _ptw[2], v, _ptw_sv)
                build.assign(gen, f'*{_ptw[1]}', f'{_ptw_sv}')
                return
        _dsa_sn = gen._dict_subclass_of(ot)
        # Augmented-assignment analogue of the AssignStmt branch above:
        # `obj[key] += v` on a user struct defining `__setitem__` stores
        # through that method; the read half already dispatched to
        # `__getitem__` via the fake-BinaryOp subscript lowering.
        _setitem_r = gmp._lower_struct_subscript_dunder(
            gen, ot, obj_v, '__setitem__', [(it, idx_v), (vtype, v)])
        if _setitem_r is not None:
            return
        try:
            _sn_try = gimple_exprtypes._struct_name_of(ot) if gimple_ctypes.TypeLattice.ends_in_star(ot) else None
            if _sn_try and hasattr(gen, '_struct_method_signatures'):
                try:
                    from mojo.backend_gimple.emit_methods import _gmm_sms_key
                    k_exact = _gmm_sms_key(_sn_try, '__setitem__')
                    if k_exact in gen._struct_method_signatures and gen._struct_method_signatures[k_exact]:
                        try:
                            import mojo.backend_gimple.emit_funcs as _ggf2
                            mangled = _ggf2._struct_method_csym(gen, _sn_try, '__setitem__', '')
                            if mangled:
                                all_pairs = [(ot, obj_v), (it, idx_v), (vtype, v)]
                                gen._emit_call('void', '', mangled, all_pairs)
                                return
                        except Exception:
                            pass
                except Exception:
                    pass
        except Exception:
            pass
        if gimple_ctypes.TypeLattice.is_list(ot):
            elem = gen._elem_of(obj_v)
            vtype, v = _opt_elem_value(gen, vtype, v, elem)
            suf  = _list_store_suffix(gen, vtype, elem, v)
            idx64 = ginf.index_int64(gen, idx_v)
            # The cast the AssignStmt arm applies: the suffix now follows
            # the VALUE's kind, so a raw result temp of another C type
            # (a double result into an int list, a word result) must
            # convert — passing it raw is a GIMPLE type error there.
            ev_cast = gen._cast_for_list(vtype, v, suf)
            _note_list_store_kinds(gen, obj_v, elem, vtype, v, suf)
            gen._rt_void(f"mojo_list_set_{suf}", [f"{obj_v}", idx64, ev_cast])
        elif gimple_ctypes.TypeLattice.is_dict(ot):
            # `d[k] += val` etc. — mirrors _gen_stmt_AssignStmt's MojoDict*
            # branch (this one had no dict case at all: any dict-subscript
            # augmented assignment fell through to the raw-pointer/MojoList
            # branches below, e.g. `_mojo_at_MojoDict` array-offset codegen
            # on a dict pointer — invalid GIMPLE, "non-register as LHS of
            # unary operation". Found via mojolib BUG-2026-031: a closure
            # capturing an outer dict and doing `counts[key] += 1` inside it.
            _, key_tmp = gen._char_to_cstr(it, idx_v, True, True, node.target.index)
            if gimple_ctypes.TypeLattice.is_cstr(vtype):
                gen._emit_call('void', '', 'mojo_dict_set_str',
                                [('MojoDict *', obj_v), ('char *', key_tmp), ('char *', v)])
            else:
                gen._emit_call('void', '', 'mojo_dict_set_int',
                                [('MojoDict *', obj_v), ('char *', key_tmp), (vtype, v)])
        elif gimple_ctypes.TypeLattice.is_int_word(ot):
            # Opaque int/int64_t used as subscript target — could be a
            # list OR a dict (e.g. a closure-captured env field, or a
            # stubbed constructor like `collections.Counter[str]()`,
            # whose static type isn't tracked). Dispatch EXACTLY like
            # the subscript READ path (_lower_subscript's opaque-int
            # case), because an augmented subscript assignment is a
            # read-modify-write: the read half already picks dict when
            # the index is string-typed ("no list is indexable by a
            # string"), and this write half used to dispatch on the
            # actual-type check ALONE — falling into its MojoList
            # fallback for any not-statically-dict container. A
            # str-keyed `stats[k] += v` on such a container then READ
            # mojo_dict_get_int (dict) but STORED via
            # mojo_list_set_int(list) — a GCC int-conversion hard error
            # at best (v a char*), silent header-as-list memory
            # corruption at worst (v an int; real repro:
            # Tools/scripts/summarize_stats.py's load_raw_data, whose
            # `stats` is a stubbed Counter and which segfaulted as a
            # minimal 6-line repro before erroring there).
            actual_type = gen._get_actual_type(ot, obj_v)
            idx_is_str = ((gimple_ctypes.TypeLattice.is_str(it) or gimple_ctypes.TypeLattice.is_cstr(it))
                          or gimple_ctypes.TypeLattice.is_cstr(gen._get_actual_type(it, idx_v)))
            if gimple_ctypes.TypeLattice.is_dict(actual_type) or (idx_is_str and not (gimple_ctypes.TypeLattice.is_set(actual_type) or gimple_ctypes.TypeLattice.is_list(actual_type))):
                ip = gen._new_temp('int64_t')
                gen._cast_into(ip, 'int64_t', f"{obj_v}")
                dp = gen._coerce_to_type('int64_t', 'MojoDict *', ip)
                _, key_tmp2 = gen._char_to_cstr(it, idx_v, True, True, node.target.index)
                if gimple_ctypes.TypeLattice.is_cstr(vtype):
                    gen._emit_call('void', '', 'mojo_dict_set_str',
                                    [('MojoDict *', dp), ('char *', key_tmp2), ('char *', v)])
                else:
                    gen._emit_call('void', '', 'mojo_dict_set_int',
                                    [('MojoDict *', dp), ('char *', key_tmp2), (vtype, v)])
            else:
                ip = gen._cast('int64_t', f"{obj_v}")
                lp = gen._coerce_to_type('int64_t', 'MojoList *', ip)
                elem = gen._elem_of(obj_v)
                vtype, v = _opt_elem_value(gen, vtype, v, elem)
                suf = _list_store_suffix(gen, vtype, elem, v)
                idx64 = ginf.index_int64(gen, idx_v)
                ev_cast = gen._cast_for_list(vtype, v, suf)
                _note_list_store_kinds(gen, obj_v, elem, vtype, v, suf)
                gen._rt_void(f"mojo_list_set_{suf}", [lp, idx64, ev_cast])
        elif (isinstance(ot, str)
              and ot in gimple_ctypes._DTYPE_SCALAR_CTYPES
              and not gimple_ctypes.TypeLattice.is_word(ot)):
            # Scalar-erased SIMD/Scalar lane WRITE for `value[i] += x` too:
            # the erased value IS the lane, so the read-modify-write result
            # (`v`, already computed through the fake BinaryOp above) is
            # assigned to the slot. Without this, gcc sees `uint8_t[i]` and
            # rejects it with "subscripted value is neither array nor pointer
            # nor vector" (real: philox's `self._counter[0] += lo`).
            if vtype == ot:
                gen._copy(obj_v, v)
            else:
                _wv = gen._new_temp(ot)
                gen._safe_coerce_emit(vtype, ot, v, _wv)
                gen._copy(obj_v, _wv)
        elif _dsa_sn and not gen._struct_defines_method(_dsa_sn, '__setitem__'):
            # `d[k] += v` on a builtin-`dict` subclass: read-modify-write
            # through the backing MojoDict (the read half already went
            # through _lower_subscript's dict-subclass branch).
            _dsa_dp = gen._new_val('MojoDict *', f"{obj_v}->_data")
            _dsa_kt, _dsa_kv = gen._char_to_cstr(it, idx_v, True, True, node.target.index)
            if gimple_ctypes.TypeLattice.is_cstr(vtype):
                gen._emit_call('void', '', 'mojo_dict_set_str',
                                [('MojoDict *', _dsa_dp), ('char *', _dsa_kv),
                                 ('char *', v)])
            else:
                gen._emit_call('void', '', 'mojo_dict_set_int',
                                [('MojoDict *', _dsa_dp), ('char *', _dsa_kv),
                                 (vtype, v)])
        elif gimple_ctypes.TypeLattice.ends_in_star(ot) and gimple_exprtypes._struct_name_of(ot) not in gen.struct_field_types:
            # Raw C pointer: use _mojo_at_ helper (GIMPLE doesn't allow ptr arithmetic)
            if not gen._emit_struct_subscript_write(obj_v, ot, idx_v, v, vtype):
                elem_t = gimple_ctypes._elem_type(ot)
                cn = gimple_ctypes._c_id(elem_t)
                gen._ptr_helpers_needed.add(elem_t)
                idx64 = ginf.index_int64(gen, idx_v)
                ptr_t = gen._cast(ot, f"{obj_v}")
                addr = gen._rt_call(ot, f"_mojo_at_{cn}", [f"{ptr_t}", idx64])
                v_cast = gen._new_temp(elem_t)
                gen._safe_coerce_emit(vtype, elem_t, v, v_cast)
                build.assign(gen, f'*{addr}', f'{v_cast}')
        else:
            if not gen._emit_struct_subscript_write(obj_v, ot, idx_v, v, vtype):
                # Try __setitem__ as last resort
                _fallback_r2 = gmp._lower_struct_subscript_dunder(
                    gen, ot, obj_v, '__setitem__', [(it, idx_v), (vtype, v)])
                if _fallback_r2 is not None:
                    pass  # handled
                else:
                    # A KNOWN USER struct with no `__setitem__` and no _data
                    # container field has no correct lowering for a subscript
                    # store — the instance is not an array. The raw C emit
                    # below is only valid for a genuine raw-pointer/array
                    # lvalue; on a struct pointer it silently wrote garbage
                    # (or, once loop slots stopped being blanket-int64_t,
                    # became GCC's "array subscript is not an integer" —
                    # real: Counter.__iadd__'s `self[elem] += count`, whose
                    # class subclasses builtin dict but registers neither
                    # dunder here). Refuse honestly so gen_module falls back
                    # to interpreting this module from source.
                    _w_sn = gimple_exprtypes._struct_name_of(ot)
                    if gimple_ctypes.TypeLattice.ends_in_star(ot) and _w_sn:
                        try:
                            _fallback_r3 = gmp._lower_struct_subscript_dunder(
                                gen, ot, obj_v, '__setitem__', [(it, idx_v), (vtype, v)])
                            if _fallback_r3 is not None:
                                pass
                            elif _w_sn in gen.struct_field_types:
                                # Try to directly call __setitem__ by constructing mangled name
                                try:
                                    import mojo.backend_gimple.emit_funcs as _ggf2
                                    mangled = _ggf2._struct_method_csym(gen, _w_sn, '__setitem__', '')
                                    if mangled:
                                        all_pairs = [(ot, obj_v), (it, idx_v), (vtype, v)]
                                        try:
                                            gen._emit_call('void', '', mangled, all_pairs)
                                        except Exception:
                                            raise RuntimeError(
                                                f"cannot compile module: `{_w_sn}[...] = ...` "
                                                f"subscript store on user-defined struct {_w_sn!r} "
                                                "(no `__setitem__` method and no backing container "
                                                "field) — this codegen can't represent it as "
                                                "compiled C without emitting silently wrong code; "
                                                "falling back to interpreting this module from "
                                                "source instead")
                                    else:
                                        raise RuntimeError(
                                            f"cannot compile module: `{_w_sn}[...] = ...` "
                                            f"subscript store on user-defined struct {_w_sn!r} "
                                            "(no `__setitem__` method and no backing container "
                                            "field) — this codegen can't represent it as "
                                            "compiled C without emitting silently wrong code; "
                                            "falling back to interpreting this module from "
                                            "source instead")
                                except RuntimeError:
                                    raise
                                except Exception:
                                    raise RuntimeError(
                                        f"cannot compile module: `{_w_sn}[...] = ...` "
                                        f"subscript store on user-defined struct {_w_sn!r} "
                                        "(no `__setitem__` method and no backing container "
                                        "field) — this codegen can't represent it as "
                                        "compiled C without emitting silently wrong code; "
                                        "falling back to interpreting this module from "
                                        "source instead")
                            else:
                                build.assign(gen, f'{obj_v}[{idx_v}]', f'{v}')
                        except RuntimeError:
                            raise
                        except Exception:
                            if _w_sn in gen.struct_field_types:
                                # Last ditch: try to call __setitem__ directly
                                try:
                                    import mojo.backend_gimple.emit_funcs as _ggf2
                                    mangled = _ggf2._struct_method_csym(gen, _w_sn, '__setitem__', '')
                                    if mangled:
                                        all_pairs = [(ot, obj_v), (it, idx_v), (vtype, v)]
                                        gen._emit_call('void', '', mangled, all_pairs)
                                    else:
                                        raise RuntimeError(
                                            f"cannot compile module: `{_w_sn}[...] = ...` "
                                            f"subscript store on user-defined struct {_w_sn!r} "
                                            "(no `__setitem__` method and no backing container "
                                            "field) — this codegen can't represent it as "
                                            "compiled C without emitting silently wrong code; "
                                            "falling back to interpreting this module from "
                                            "source instead")
                                except RuntimeError:
                                    raise
                                except Exception:
                                    raise RuntimeError(
                                        f"cannot compile module: `{_w_sn}[...] = ...` "
                                        f"subscript store on user-defined struct {_w_sn!r} "
                                        "(no `__setitem__` method and no backing container "
                                        "field) — this codegen can't represent it as "
                                        "compiled C without emitting silently wrong code; "
                                        "falling back to interpreting this module from "
                                        "source instead")
                            else:
                                build.assign(gen, f'{obj_v}[{idx_v}]', f'{v}')
                    else:
                        build.assign(gen, f'{obj_v}[{idx_v}]', f'{v}')
    else:
        pass  # complex aug-assign target: no-op


def _redecl_upgrade_default(gen, name: str, ctype: str) -> None:
    """Re-type a local already declared as the int64_t DEFAULT, when a
    later read proves what it really holds.

    `_declare_var` is deliberately first-decl-wins (see its docstring) and
    that guard is load-bearing for the case it was written for — two sibling
    `for` loops reusing a target name with different element types, where
    the FIRST declaration is the intended one. This is the other case: the
    first declaration was not a decision at all but the "no evidence" box,
    and the multi-value-destructuring slot read that follows is exactly the
    evidence that was missing.

    So the upgrade is gated on the old type being the default box, which no
    inference path ever chooses deliberately, and the already-emitted C
    declaration is rewritten in place rather than appended (the decls list
    is C text, and a second declaration of the same name would not compile).
    The C identifier is reused — `_declare_var` will see the name present
    and no-op, so `var_types` is what actually carries the new type.
    """
    c_name = gen._c_names.get(name, name)
    _var_put(gen, name, ctype)
    gen._elem_types.pop(name, None)
    for _di in range(len(gen.decls)):
        _d = gen.decls[_di]
        if _d.strip() == f"int64_t {c_name};" or _d.strip() == f"int {c_name};":
            _ind = _d[:len(_d) - len(_d.lstrip())]
            gen.decls[_di] = f"{_ind}{ctype} {c_name};"
            return


def _is_mixed_return(gen) -> bool:
    """Is the body being emitted one whose return type inference widened to
    the TAGGED WORD because its arms mix a pointer with a value no pointer can
    hold (a float, a `_Bool`, or an unambiguous scalar arm)?

    The answer comes from `_mixed_return_bodies`, the set
    `infra_infer._infer_return_type_core` records against the SAME body object,
    so this emitter cannot disagree with the declared return type: the body is
    only in the set because inference widened it to `int64_t`, and `func_ret_type`
    is that answer here. A body not in the set keeps every arm's own spelling
    exactly as before."""
    if (not gimple_ctypes.TypeLattice.is_word(_as_str(getattr(gen, 'func_ret_type', '') or ''))):
        return False
    _body = getattr(gen, '_cur_func_body', None)
    # `_nid`, the odd key `infra_infer` records (a bare list address is its registry
    # key); a declared GimpleGen set, so the compiled reader and writer share it.
    return _body is not None and gimple_exprtypes._nid(_body) in gen._mixed_return_bodies


def _box_mixed_return_arm(gen, vtype: str, v: str) -> tuple[str, str]:
    """Box one return arm of a mixed-return function into the tagged word.

    Every arm that has no `int64_t` spelling is boxed by its own kind, so a
    consumer that only sees the word (`mojo_repr_boxed`, the list kind
    reader) still renders the value: `_Bool` -> 'b', `double` -> 'd',
    `char *` -> 'p', `MojoList *` (tuple or list) -> 'l', `MojoBytes *` ->
    's'. An `int`/`int64_t` arm is already a plain word and passes through
    unchanged.

    Any OTHER pointer kind — a dict, a set, a struct — has no box kind that
    renders it (a box's "container" kind renders through the LIST repr, so
    reading a dict pointer out of it would walk dict memory as a slot array).
    It travels as its RAW word instead: `mojo_repr_boxed` falls back to the
    integer rendering for a word it does not recognise, and every unboxing
    consumer (`mojo_box_word`) passes it through unchanged, so a raw pointer
    is never reinterpreted. That is the only answer an inferred mix can give
    when one of its arms is a class the runtime has no box for — the shape
    this compiler's own `_apply_binary_op` has, mixing `MojoString *` with
    int/bool/float arms."""
    vt = _as_str(vtype)
    if gimple_ctypes.TypeLattice.is_int_word(vt):
        # A plain integer has an int64_t spelling, so it IS the word.
        return vtype, v
    if gimple_ctypes.TypeLattice.is_bool(vt):
        # A bool is its OWN kind in the tagged word: the raw 1/0 prints as an
        # integer, and CPython prints True/False.
        return 'int64_t', gen._call_expr(
            'int64_t', 'mojo_box_from_bool',
            [('int64_t', gen._to_int64('_Bool', v))])
    if (gimple_ctypes.TypeLattice.is_double(vt) or gimple_ctypes.TypeLattice.is_c_float(vt)):
        dv = v if gimple_ctypes.TypeLattice.is_double(vt) else gen._cast('double', v)
        return 'int64_t', gen._call_expr('int64_t', 'mojo_box_from_double',
                                         [('double', dv)])
    if gimple_ctypes.TypeLattice.is_cstr(vt):
        return 'int64_t', gen._call_expr('int64_t', 'mojo_box_from_str',
                                         [('char *', v)])
    if gimple_ctypes.TypeLattice.is_list(vt):
        return 'int64_t', gen._call_expr('int64_t', 'mojo_box_from_list',
                                         [('MojoList *', v)])
    if gimple_ctypes.TypeLattice.is_bytes(vt):
        return 'int64_t', gen._call_expr('int64_t', 'mojo_box_from_bytes',
                                         [('void *', v)])
    return 'int64_t', gen._coerce_to_type(vt, 'int64_t', v)


_NON_POINTER_SCALAR_ARM_CTYPES = ('double', 'float', 'int', 'int64_t', '_Bool')

# A declaration whose scalar arm is legitimate: the annotation ITSELF is a
# scalar value type (Bool, Int, Codepoint, SIMD[...]). Its C type may still be
# a struct pointer (`Bool *`), but a `_Bool`/int arm is the value, not a
# mistyped pointer.
_SCALAR_ANNOTATION_FAMILY = {
    'Bool': 'bool', 'BoolLiteral': 'bool',
    'Int': 'int', 'Int8': 'int', 'Int16': 'int', 'Int32': 'int',
    'Int64': 'int', 'UInt': 'int', 'UInt8': 'int', 'UInt16': 'int',
    'UInt32': 'int', 'UInt64': 'int', 'Codepoint': 'int', 'Byte': 'int',
    'Index': 'int', 'c_int': 'int', 'c_uint': 'int', 'c_long': 'int',
    'c_ulong': 'int', 'c_short': 'int', 'c_ushort': 'int',
    'c_ssize_t': 'int', 'c_size_t': 'int', 'c_ptrdiff_t': 'int',
    'Float16': 'float', 'Float32': 'float', 'Float64': 'float',
    'FloatLiteral': 'float',
}


def _annotation_scalar_family(ann: str) -> str | None:
    """The scalar family a return ANNOTATION names, or None when it is not a
    scalar value type. `SIMD[DType.bool, 4]` and `Scalar[DType.int32]` are
    scalars too: their bracket carries the dtype, so the base alone is not
    enough."""
    base = (ann or '').split('[', 1)[0].strip()
    if base in _SCALAR_ANNOTATION_FAMILY:
        return _SCALAR_ANNOTATION_FAMILY[base]
    if base in ('SIMD', 'Scalar', 'DTypePointer'):
        _inner = (ann or '').lower()
        for name, fam in (('bool', 'bool'), ('float', 'float'),
                          ('int', 'int'), ('uint', 'int')):
            if name in _inner:
                return fam
    return None


def _scalar_shape_arm_kind(node) -> str | None:
    """The scalar family a return arm is BY ITS SOURCE SHAPE, or None.

    ONE definition, in `mojo.middle.exprtypes`, because the inference side
    needs the same answer when it decides whether an inferred pointer join is
    a real pointer/scalar mix (`infra_infer._return_arms_need_boxed_word`).
    See that function for the rule and why the C type cannot answer it."""
    return gimple_exprtypes.scalar_shape_arm_kind(node)


def _check_float_arm_into_annotated_pointer(gen, vtype, node=None) -> None:
    """Refuse a scalar return arm in a function whose return type is a pointer.

    A pointer C return type reaches this emitter only from an ANNOTATION
    (`-> String`, `-> MojoList *`, ...): an inferred scalar+pointer join is
    widened to the tagged word before we get here (`_is_mixed_return`).
    So a scalar arm is a contradiction of a static type, and Mojo rejects it
    as a type error. The old spelling, `(char *)<scalar>` cast into the
    pointer, compiled (gcc warns, not errors) and silently handed the caller
    the raw bits as the pointer (`print(pick(0))` dereferenced address 7 for
    `return 7`). The diagnostic is the honest answer: it names the function,
    the arm's type and the annotated return type.

    The C TYPE is authoritative for float arms only. For int/bool arms it is
    not: `return result^` (String) and `return None` (a NULL pointer) both
    emit int64_t/int, and a `-> Bool` method's comparison arm is `_Bool`; the
    first two are ordinary pointer arms and the third matches its scalar
    annotation. 2026-11-12: reading the C type for int/bool turned all of
    those into errors and made 83 stdlib files fail. So an int/bool arm is
    refused only when its SOURCE SHAPE is unambiguously scalar (see
    `_scalar_shape_arm_kind`) and the annotation is not a scalar of that
    family."""
    _rt = _as_str(getattr(gen, 'func_ret_type', '') or '')
    _vt = _as_str(vtype)
    if not gimple_ctypes.TypeLattice.ends_in_star(_rt):
        return
    if gimple_ctypes.is_opt_box(_rt):
        return  # the value is boxed into the `Optional`, not cast to a pointer
    if (gimple_ctypes.TypeLattice.is_double(_vt) or gimple_ctypes.TypeLattice.is_c_float(_vt)):
        raise TypeError(
            f"function {_as_str(getattr(gen, 'current_func_name', '') or '?')!r} "
            f"is annotated to return {_rt!r} but has a return arm of type "
            f"{_vt!r}; a float cannot be returned as a pointer "
            f"(fix the annotation or the returned value)")
    _kind = _scalar_shape_arm_kind(node) if node is not None else None
    if _kind is None:
        return
    _ann_family = _annotation_scalar_family(
        _as_str(getattr(gen, 'current_func_ret_ann', '') or ''))
    if _ann_family == _kind:
        return
    raise TypeError(
        f"function {_as_str(getattr(gen, 'current_func_name', '') or '?')!r} "
        f"is annotated to return {_rt!r} but has a return arm of type "
        f"{_vt!r}; a scalar of that type cannot be returned as a pointer "
        f"(fix the annotation or the returned value)")


def _note_return_bool_slots(gen, fname: str, v: str) -> None:
    """Fold one `return`'s bool slots into `gen._return_bool_slots[fname]`."""
    flags: list = []
    if v in gen._tuple_slot_types:
        for _st in gen._tuple_slot_types[v]:
            flags.append('1' if gimple_ctypes.TypeLattice.is_bool(_as_str(_st)) else '0')
    prev = gen._return_bool_slots.get(fname)
    if prev is not None:
        joined: list = []
        if len(prev) == len(flags):
            for _i in range(len(flags)):
                joined.append('1' if _as_str(prev[_i]) == '1' and _as_str(flags[_i]) == '1' else '0')
        flags = joined
    gen._return_bool_slots[fname] = flags


def _join_return_slot_types(prev: list, new: list) -> list | None:
    """Join two `return` arms' per-slot C types into the one record a call
    site may trust, or None when no single record is sound (the caller then
    withdraws it and the value's runtime kinds row decides).

    The join is PER SLOT, and only inside one storage class: the integer
    word's spellings (`int64_t` for a variable arm, `int` for a literal arm,
    `_Bool` for a bool arm, `char` for a byte arm) are one storage
    (`mojo_list_append_int` in, `mojo_list_get_int` out) under three names,
    so they join to `int64_t`. Any other disagreement in a slot — a pointer
    against a word, a double against an int — varies the storage itself,
    and no static accessor is sound for it, so the whole record is withdrawn
    (None), exactly as the old all-or-nothing test did. What changes is only
    that test's reach: `return complete, names` beside `return False, names`
    disagrees on slot 0's SPELLING while agreeing on slot 1's `MojoSet *`,
    and withdrawing the record for the spelling threw the unanimous pointer
    slot away with it — a later caller's `names |= n` then read the set
    through the boxed word path instead of as a set
    (ownership_destruct.py's `_nested_capture_names`)."""
    if len(prev) != len(new):
        return None
    _joined = []
    for _i in range(len(prev)):
        _a = _as_str(prev[_i])
        _b = _as_str(new[_i])
        if _a == _b:
            _joined.append(_a)
        elif ((gimple_ctypes.TypeLattice.is_int_word(_a)
               or gimple_ctypes.TypeLattice.is_bool(_a)
               or gimple_ctypes.TypeLattice.is_char(_a)
               or gimple_ctypes.TypeLattice.is_uword(_a))
              and (gimple_ctypes.TypeLattice.is_int_word(_b)
                   or gimple_ctypes.TypeLattice.is_bool(_b)
                   or gimple_ctypes.TypeLattice.is_char(_b)
                   or gimple_ctypes.TypeLattice.is_uword(_b))):
            _joined.append('int64_t')
        else:
            return None
    return _joined


def _note_repr_return(gen, fresh: bool) -> None:
    """Record one `return` of the function being generated against its
    `__repr__` freshness answer (`gen._repr_returns_fresh`, see gimple_codegen).

    A `__repr__` owns the string it returns only when EVERY return hands back
    a fresh allocation: the repr shim frees the user's result, and a literal,
    a field, or a bare `return` (`None`) would be a `free` of memory nobody
    allocated. Only ever ANDed down, so a return the proof cannot see leaves
    the method unowned, which is the safe direction (the shim then copies and
    keeps the original, exactly as before). Any other function is not in the
    table and is untouched.
    """
    _rf = gen._repr_returns_fresh
    _cur = _as_str(getattr(gen, 'current_func_name', None))
    if _cur in _rf and not fresh:
        _rf[_cur] = False


def _lower_return_brace_struct(gen, value):
    """A brace literal in RETURN position whose declared return type is a
    struct: `return {Pointer(to=self)}` in `LinkedList.__reversed__`,
    `return {self^, 0}` in the owned iterators, `return {unsafe_ptr =
    data, length = len(self)}` in Span. In Mojo that spelling is a struct
    construction (the return type is the expected type), but the parser
    has no node for it -- it arrives as a `SetExpr` (positional) or a
    `DictExpr` (field=value) -- so it lowered as a SET/DICT literal: the
    `__reversed__` body built a `MojoSet *` by hashing `self` and
    returned it cast to the iterator pointer. Measured on
    `LinkedList.__reversed__` (its `forward=False` instantiation
    materialized by the bracket-kwarg binding fix, its body still a set).

    Gated before anything is emitted: the function's declared return
    type must be a registered struct pointer and an `__init__` overload
    must resolve for the element count/names (side-effect-free
    `_resolve_overload`, the same gate `_lower_struct_constructor`
    applies). Anything else declines (None) and the caller lowers the
    literal exactly as before -- a genuine set/dict return declares
    `MojoSet *`/`MojoDict *`, never a struct pointer, so it is never
    diverted."""
    if not isinstance(value, (SetExpr, DictExpr)):
        return None
    ret = _as_str(getattr(gen, 'func_ret_type', '') or '')
    if not gimple_ctypes.TypeLattice.ends_in_star(ret):
        return None
    base = gimple_exprtypes._struct_name_of(ret)
    if not base or base not in (getattr(gen, 'struct_field_types', None) or {}):
        return None
    args = []
    kwargs = []
    if isinstance(value, SetExpr):
        for _el in value.elements:
            if isinstance(_el, UnaryOp) and _as_str(_el.op) == '*':
                return None
            args.append(_el)
    else:
        for _k, _v in (value.pairs or []):
            if isinstance(_k, IdentExpr):
                _kn = _as_str(_k.name)
            elif isinstance(_k, StringLiteral):
                _kn = _as_str(_k.value)
            else:
                return None
            kwargs.append((_kn, _v))
    from mojo.backend_gimple.emit_methods import _gmm_sms_key
    _cands = (getattr(gen, '_struct_method_signatures', None) or {}).get(
        _gmm_sms_key(base, '__init__'))
    if not _cands:
        return None
    if gen._resolve_overload(_cands, args, kwargs) is None:
        return None
    return gen._lower_struct_constructor(base, args, kwargs)


def _word_param_holds_container(gen, value) -> bool:
    """Is `value` a parameter without annotation that the body binds to a
    container? Its slot is the bare word, whatever the caller handed in."""
    if not isinstance(value, gimple_ctypes.IdentExpr):
        return False
    name: str = _as_str(value.name)
    return (name in gen._cur_untyped_params
            and _rebound_to_other_container(gen._cur_func_body or [], name, ''))


def _gen_stmt_ReturnStmt(gen, node: gimple_ctypes.ReturnStmt):
    # doc/OWNERSHIP_MODEL.md Phase 3 codegen wiring (TODO item 1) — see
    # gimple_gen_infra.py's "Public entry points" section for the whole
    # feature.
    #
    # IMPORTANT: for a `return <value>`, this call must run AFTER
    # `gen.lower_expr(node.value)` below, not before it — see the second
    # call site further down. A candidate can never be the returned VALUE
    # ITSELF (rule 3 disqualifies `return d`/`return d, x`), but rule 3
    # does NOT — and was never meant to — disqualify a candidate merely
    # READ from in the return expression (`return d["x"]`, `return
    # d.get(k)`, `return len(d)`, ...): `_scan_expr`'s subscript/member
    # safe-receiver carve-outs correctly say this doesn't make `d`
    # ESCAPE, but escaping and "still needed to compute the value on
    # THIS statement" are different questions. Freeing `d` before
    # evaluating `d["x"]` was a real, confirmed use-after-free (found
    # 2026-09-15 investigating Phase 6, reproduced as a `MallocScribble`
    # segfault via `d = {}; d["x"] = 1; return d["x"]`, which used to
    # free `d` in the generated C, THEN read `mojo_dict_get_int(d, ...)`
    # from it, on the same line) — worked "by accident" in every case
    # exercised before that, because a freed small allocation isn't
    # necessarily corrupted before it's read back on this allocator.
    # A bare `return` (no value) has no such expression to protect, so
    # its call site (below, in the `if node.value is None` branch) is
    # unaffected and unchanged.
    # Truthiness (an AST node defines no `__bool__`): `ReturnStmt.value` is an
    # `object` field whose bare-`return` None is the erased word 0 self-hosted,
    # where `is None` lied and a bare `return` lowered `None` as an expression.
    if (isinstance(node.value, gimple_ctypes.TernaryExpr) and _is_mixed_return(gen)
            and funcs_shared.returns_number(gen._current_func_node)):
        # `return a / n if n else 0`: each arm is boxed by its own kind, as two returns are;
        # the expression itself has one C type.
        gen.gen_stmt(gimple_ctypes.IfStmt(
            condition=node.value.condition,
            then_body=[gimple_ctypes.ReturnStmt(value=node.value.then_val, line=node.line, col=node.col)],
            elifs=[],
            else_body=[gimple_ctypes.ReturnStmt(value=node.value.else_val, line=node.line, col=node.col)],
            line=node.line, col=node.col))
        return
    if not node.value:
        _note_repr_return(gen, False)
        ginf.emit_return_frees(gen)
        gmp._cattr_leave(gen)
        # A bare `return` is `return None`, and in a tagged function a None is
        # the shared None box, not the NULL word (which `mojo_repr_boxed` would
        # read as the integer 0).
        if _is_mixed_return(gen):
            _nv = gen._call_expr('int64_t', 'mojo_box_none', [])
            gen._ret(_nv)
            return
        # If function returns non-void, return default value
        if gen.func_ret_type and not gimple_ctypes.TypeLattice.is_void(gen.func_ret_type):
            ret = gen.func_ret_type
            # A bare `return` (Python's implicit `return None`) inside a
            # function whose OTHER paths return a real value must still
            # emit a same-typed placeholder for THIS path — but a bare,
            # uncast integer literal `return 0;` only actually type-
            # checks under `-fgimple` when `ret` is plain `int` (the
            # literal's own default C type) or a pointer type (`0` is
            # also a valid null-pointer constant there). Any OTHER
            # declared return type — most commonly `int64_t`, this
            # codegen's default "boxed scalar" representation used far
            # more often than plain `int` (see _quick_type's own int64_t
            # defaults throughout), also `_Bool`/`double`/etc. — left a
            # bare `int`-typed `0` returned from a differently-typed
            # function, which GIMPLE (unlike ordinary C) does NOT
            # implicitly convert: GCC's honest "invalid conversion in
            # return statement". Real: turtle.py's `TPen.pencolor`/
            # `.fillcolor`, each with an early bare `return` (`if color
            # == self._pencolor: return`) alongside another branch
            # returning `self._color(...)`'s real int64_t-typed value —
            # the function's own inferred return type is int64_t, so the
            # bare-return path's naked `return 0;` mismatched.
            if gimple_ctypes.TypeLattice.is_c_int(ret) or gimple_ctypes.TypeLattice.ends_in_star(ret):
                gen._ret('0')
            else:
                tmp = gen._new_temp(ret)
                zero_lit = '0.0' if gimple_ctypes.TypeLattice.is_double(ret) else '0'
                gen._cast_into(tmp, ret, f"{zero_lit}")
                gen._ret(tmp)
        else:
            gen._ret_void()
    else:
        # Declared `str` BEFORE the unpack: `lower_expr`'s tuple result comes
        # back as an untyped pair once self-hosted, so an undeclared `v` was an
        # `int64_t`, and the `f"  return {v};"` below formatted the temp's
        # ADDRESS as a decimal (`return 515548663312;`) for every function that
        # returns a non-literal.
        vtype: str = ''
        v: str = ''
        # Brace-init in return position (`return {Pointer(to=self)}` in
        # `LinkedList.__reversed__`): Mojo elides the constructor name when
        # the expected type is a struct, but a `{...}` literal otherwise
        # lowers as a SET — `__reversed__` built a `MojoSet` of its own
        # list and returned the set's address as an int64_t (measured in
        # the linked client C: `mojo_set_new` + `mojo_set_add_struct` in
        # every `___reversed__` body). When the declared return type is a
        # materialized struct, the brace's elements ARE the constructor
        # arguments, so lower the call the elided name denotes. A real set
        # return keeps the set lowering (`MojoSet *` is not a member of
        # `struct_field_types`), as does any unresolved return type.
        # Stack composition (xhard land-all): the factored helper (also
        # covering DictExpr braces) gates before emitting anything, so
        # declining here falls back to the inline SetExpr logic below.
        _brace = _lower_return_brace_struct(gen, node.value)
        if _brace is None:
            _brace = None
            if isinstance(node.value, SetExpr):
                _ret_brace = _as_str(gen.func_ret_type)
                _rbase_brace = (gimple_exprtypes._struct_name_of(_ret_brace)
                                if _ret_brace else None)
                _elems_brace = getattr(node.value, 'elements', None) or []
                if (_rbase_brace and _elems_brace
                        and _rbase_brace in (getattr(gen, 'struct_field_types', {})
                                             or {})):
                    _brace = gen.lower_expr(gimple_ctypes.CallExpr(
                        func=gimple_ctypes.IdentExpr(name=_rbase_brace),
                        args=list(_elems_brace),
                        line=getattr(node.value, 'line', 0) or 0))
        if _brace is not None:
            vtype, v = _brace
        else:
            vtype, v = gen.lower_expr(node.value)
        _check_float_arm_into_annotated_pointer(gen, vtype, node.value)
        # A dict slot read whose runtime kind is on the slot: box it so the
        # kind survives a return (callers cannot see this frame's dict/key
        # temps). The SAME helper the call-argument and print-argument paths
        # use — one implementation of the re-emission, so a key-kind fix (the
        # word-key `_kw` twin of BUG-2026-032) lands here too instead of only
        # at a mirrored copy of its arms.
        vtype, v = ggc._box_escaping_dict_slot_read(gen, node.value, vtype, v)
        # A generator handle leaving a function, in EITHER shape of return slot.
        # The run time has to be told which generator it is before the handle
        # escapes, because a consumer that sees only the word has no other way
        # to learn the yield's kind:
        #   * a plain-word slot (`def iglob(...): it = _iglob(...); return it`,
        #     consumed as `list(iglob(...))`) hands over the note's answer, an
        #     int64_t carrying the handle;
        #   * a `MojoGenerator *` slot (`def make(v): return fr(v)`) hands over
        #     the handle itself, which the consumer can only drive through the
        #     GENERIC `__mojo_gen_resume` / `__mojo_gen_value` pair -- and those
        #     carry no value-kind. Registering it here is what lets
        #     `mojo_gen_handle_value` box a double/bool yield by its kind
        #     instead of leaving the double's BIT PATTERN in the loop target
        #     (`print(x)` showed 4602678819172646912 for 0.5). The note's
        #     side effect is all this shape wants, so `v` stays the handle.
        if gimple_ctypes.TypeLattice.is_generator(vtype) and v in gen._generator_var_api:
            _gapi = gen._generator_var_api[v]
            if _as_str(_gapi.get('base') or '').startswith('__mgco_'):
                _vk = {'int64_t': 0, '_Bool': 1, 'double': 2, 'char *': 3}.get(
                    _as_str(_gapi.get('value_ctype') or 'int64_t'))
                if _vk is not None:
                    _hw = gen._to_int64(vtype, v)
                    _kv = gen._new_val('int64_t', str(_vk))
                    _vout = gen._call_expr('int64_t', 'mojo_gen_note_a3',
                                           [('int64_t', _hw), ('int64_t', _kv)])
                    if not gimple_ctypes.TypeLattice.is_generator(_as_str(gen.func_ret_type)):
                        v = _vout
                        vtype = 'int64_t'
        # A function that is used as a VALUE (passed or stored, never only
        # called) is invoked by a consumer that cannot know its return type,
        # so a string/float list it returns carries its slot kind (the
        # consumer reads it through `mojo_list_get_boxed`). Functions only
        # ever called by name stay untagged: their callers are typed.
        if (_as_str(getattr(gen, 'current_func_name', None))
                in getattr(gen, '_value_used_funcs', ())
                and gimple_ctypes.TypeLattice.is_list(_as_str(gen._get_actual_type(vtype, v)))):
            _rk = {'char *': 'p', 'double': 'd'}.get(
                _elem_name(gen._elem_types.get(_as_str(v))))
            if _rk:
                gen._emit_call('void', '', 'mojo_list_set_kinds_uniform',
                               [('MojoList *', _as_str(v)), ('char', "'" + _rk + "'")])
        _note_repr_return(gen, v in gen._fresh_vals or v in gen._fresh_str_tmps)
        # See this function's own top comment: must run AFTER the value is
        # computed, not before — a candidate can still be legitimately
        # READ from (subscript/member/method) while computing `v` above.
        ginf.emit_return_frees(gen)
        gmp._cattr_leave(gen)
        # Record the returned container's element type so CALL SITES can
        # unpack/iterate it with the right accessor. The old condition
        # required vtype == 'MojoList *' (only fired for `return <list
        # variable>`); a TUPLE return (`return ctype, cval`, the codegen's
        # own ubiquitous pattern — lower_expr/_lower_* all return
        # (ctype, cval) string pairs) lowers with vtype = the tuple's
        # ELEMENT type ('char *'), so it was never recorded and callers
        # unpacked the tuple via mojo_list_get_int, reading char* pointers
        # as int64_t and f-string-interpolating them as decimal addresses
        # (every basic statement's variable/value names printed as garbage
        # heap addresses in the native .ci). Just checking `v` is a tracked
        # container is enough — the returned value's element type is what
        # matters, regardless of how the value's own C type reads.
        #
        # NOT for an EMPTY container literal. `_lower_list_literal` /
        # `_lower_tuple_literal` / `_lower_dict_literal` record their temp's
        # element type from `_infer_list_elem_type`, whose answer for an empty
        # literal is `'int64_t'` — a STORAGE default (the list variable needs a
        # declaration), not evidence about what it holds. Publishing it as the
        # FUNCTION's return element type is a false claim with real
        # consequences: this write is last-write-wins, so
        #
        #     def f(i):
        #         if i: return [t for t in ["a", "b"]]
        #         return []
        #
        # published `int64_t` from the trailing `[]` (the comprehension
        # contributes nothing of its own — its loop target is not in
        # `_prepass_local_elems`, so `_quick_container_elem` answers None for
        # it), and `print(f(1))` routed to `mojo_repr_list_ints`, which reads
        # each slot with the integer accessor, and printed both `char *` slots
        # as pointer decimals. The same program WITHOUT the trailing
        # `return []` was already right, which is what made the `if` look like
        # the trigger instead of the empty literal. See bugs/
        # CODEGEN_comprehension_in_a_branch_loses_its_result_elem_type.md.
        #
        # The element-type table itself still gets its `'int64_t'`: `l = []`
        # followed by `l.append(x)` — including through a module-level global,
        # where nothing else seeds the table — reads it there, and removing it
        # regressed `test_gimple_runner.py`'s
        # `gimple_genexp_struct_receiver_still_correct`.
        # A list drained from a tagged-word generator carries its own per-slot
        # kinds at run time: record that THIS FUNCTION returns such a list, so
        # a call site marks its result runtime-kinded too (`ginf._RUNTIME_KINDED_ROW`).
        # The flag is the value's own fact; the row test stays for rows no
        # writer has paired.
        if (gen._word_is_runtime_kinded(v)
                or gen._struct_slot_kinds.get(v) is ginf._RUNTIME_KINDED_ROW):
            gen._return_runtime_kinded.add(gen.current_func_name)
        if (v in gen._elem_types and not _is_empty_container_literal(node.value)
                and not _is_scalar_return_ann(gen.current_func_ret_ann)):
            # `_elem_types` holds interned `Type`s; `_return_elem_types` is a
            # `dict[str, str]` of SPELLINGS. Storing the `Type` object itself
            # put a non-str into a str-valued table, which the self-hosted
            # binary read back as a box, so every call site recorded a
            # garbage element type for the call result and `print(f(0))`
            # took the generic `_mojo_repr_list` (containers/01).
            # `gen._elem_of(v)` (membership, `_elem_stored`, `_elem_name`), not the raw index
            # `_elem_name(gen._elem_types[v])`: that read is a boxed word compiled and the
            # spelling came out EMPTY, so the call site recorded no element type and every
            # `print(obj.method_returning_a_list())` took the generic `_mojo_repr_list`
            # (T2 `call.method ret_elem=` empty; classes_09/12).
            gen._return_elem_types[gen.current_func_name] = gen._elem_of(v)
            # A list of CONTAINERS (a list of tuples, `[(k, v) for ...]`, or a
            # generator expression materialised as one) also has its inner
            # element type recorded on the returned value. Carry it with the
            # outer one, or a call site knows the rows are lists but not what
            # their slots are, and `for e in f(): e[0]` reads each slot through
            # the unknown-element default. The same shape as a local list of
            # tuples (`_nested_elem_types`), keyed by function like
            # `_return_elem_types`.
            if v in gen._nested_elem_types:
                gen._return_nested_elem_types[gen.current_func_name] = gen._nested_elem_types[v]
        # A `return` whose value is a container of a DIFFERENT kind than an
        # earlier `return` in this same function: the function has no single
        # container type, so its return slot is the box and a call site cannot
        # know which container it holds. Recorded so the call site asks the
        # runtime registries instead of guessing one kind and reading another
        # one's memory — see `gen._multi_kind_return_funcs`.
        _fk = gen.current_func_name
        if (_fk and (gimple_ctypes.TypeLattice.is_set(vtype) or gimple_ctypes.TypeLattice.is_dict(vtype) or gimple_ctypes.TypeLattice.is_list(vtype))
                and gimple_ctypes.TypeLattice.is_word(gen.func_ret_type)):
            _seen = gen._multi_kind_return_kinds.setdefault(_fk, [])
            if vtype not in _seen:
                _seen.append(vtype)
                if len(_seen) > 1:
                    gen._multi_kind_return_funcs[_fk] = True
        elif (_fk and gimple_ctypes.TypeLattice.is_word(gen.func_ret_type)
                and (v in ginf.multi_kind_locals(gen)
                     or v in ginf.mixed_container_locals(gen)
                     or gen._word_is_boxed_container(v))):
            # The returned value is a LOCAL BOUND TO CONTAINERS OF MORE THAN
            # ONE KIND, so it lowers to the box and the `vtype in (...)` arm
            # above never sees a second kind: `def probe(box, kind): if kind
            # == 1: box = [1, 2] else: box = {"a": 1}; return box` returned
            # `box` on BOTH paths, so the disagreement lives in the local,
            # not in the returns.
            #
            # The call site then took the `int64_t`-returning branch's
            # DEFAULT — `_actual_types[t] = 'MojoList *'` — and read the dict
            # through `mojo_repr_list_ints`: another container's memory, out
            # of bounds, printing `[0]` where CPython prints `{'a': 1}`. The
            # registry dispatch is the answer the caller has to be told
            # about, and this is the same fact from the callee's side.
            #
            # All THREE predicates name the value, and each is needed because
            # each is the only one that sees a different way the disagreement
            # arrives (the first two for the same reason the declaration
            # site's gate consults both — see the comment on
            # `_pin_to_ground_truth`: `mixed_container_locals` is this
            # function's own `_cur_func_body` walk and is the only one of the
            # two that finds a rebound local inside a LIFTED CLOSURE, whose
            # name `resolve_shared._infer_local_var_types` never recorded
            # under any spelling).
            #
            # `_boxed_container_vals` is the third and closes the remaining
            # hole: a function that FORWARDS a box rather than owning one
            # (`def outer(flag): return consume(flag)`) has no multi-kind
            # local of its own for the first two to name — but its result is
            # a container of unknown kind all the same, and it was relabelled
            # `MojoList *` at the caller for exactly that reason. Without this
            # the box is reported by the function that made it and dropped by
            # every function it passes through, so a one-line forwarding hop
            # is enough to lose it. A box the callee installs but does not
            # report is worse than no box: it reads as a wrong answer at the
            # call site instead of refusing at the store.
            gen._multi_kind_return_funcs[_fk] = True
        # A word parameter that the body binds to a container holds what the
        # caller handed in on one path and the container on the other.
        if (_fk and gimple_ctypes.TypeLattice.is_word(gen.func_ret_type)
                and _word_param_holds_container(gen, node.value)):
            gen._multi_kind_return_funcs[_fk] = True
        # Same for a multi-value return's PER-SLOT types: `return cfg, Model(cfg)`
        # is a heterogeneous tuple (two different struct pointers) whose
        # single joined element type is the useless int64_t, so a caller's
        # `cfg, m = build(...)` read both slots as int64_t and assigned
        # them into `Config *` / `Model *` locals — which GIMPLE rejects
        # outright ("internal compiler error: in build2, at tree.cc:5208"),
        # since unlike plain C it does not implicitly convert.
        #
        # The record is only sound while every `return` of the function
        # states JOINABLE per-slot types (`_join_return_slot_types`): a body
        # with two tuple returns of different shapes has no single answer,
        # and the last one emitted used to stand for all of them: `min_max`
        # returns `None, None` on its empty branch and `min(xs), max(xs)`
        # otherwise, so the caller read the string branch's slots through
        # whichever branch happened to be emitted last, and `r[0] + r[1]`
        # added two string pointers (containers/38). A disagreement the join
        # refuses — different arity, or a slot whose STORAGE class varies —
        # withdraws the record: the value's runtime kinds row then decides,
        # which is right because the branch taken is a run-time fact. A
        # disagreement of SPELLING inside the integer word (`int64_t` here,
        # `int` on a literal arm) joins instead, per slot, so it cannot take
        # an agreeing slot's type down with it.
        if gen.current_func_name:
            _note_return_bool_slots(gen, gen.current_func_name, v)
        if gen.current_func_name and v in gen._tuple_slot_types:
            _fk_slots = gen._tuple_slot_types[v]
            _fk_prev = gen._return_slot_types.get(gen.current_func_name)
            if gen.current_func_name in gen._return_slot_types_conflict:
                pass
            elif _fk_prev is None:
                gen._return_slot_types[gen.current_func_name] = _fk_slots
            else:
                _fk_joined = _join_return_slot_types(_fk_prev, _fk_slots)
                if _fk_joined is None:
                    gen._return_slot_types.pop(gen.current_func_name, None)
                    gen._return_slot_types_conflict.add(gen.current_func_name)
                else:
                    gen._return_slot_types[gen.current_func_name] = _fk_joined
        # A returned WORD of unknown kind (a `pair[0]` subscript on an untyped
        # parameter, a dyn read): the caller must know the word may carry a
        # BOX. The value facts do not survive the `return`, so without this
        # the caller's `is None` compared the box's ADDRESS with 0 and
        # answered False for a None slot (`first_of(lookup("b")) is None`,
        # params/35_tuple_with_none_items). By FUNCTION name, module-scoped,
        # and read at the call site as a boxed/maybe-none/dyn word.
        if (gen.current_func_name
                and gimple_ctypes.TypeLattice.is_word(_as_str(vtype))
                # The DECLARED C return type must be the word too: a `-> bool`
                # body coerces the arm to `_Bool`, which drops any box, so the
                # caller must not read it as one (flow/35's `read_flags` printed
                # `1` through mojo_repr_boxed).
                and gimple_ctypes.TypeLattice.is_word(
                    _as_str(getattr(gen, 'func_ret_type', '') or ''))
                and (gen._word_may_be_box(_as_str(v)) or gen._word_is_dyn(_as_str(v)))):
            gen._ret_boxed_word_funcs.add(gen.current_func_name)
        # A returned word carrying the maybe-none FLAG (but not a box/dyn kind):
        # a method returning a field that may hold None, or a method
        # forwarding an already maybe-none result. Recorded separately so
        # the free-function channel's boxed+tagged+dyn triple never applies
        # to these names; the method call site consults this set and marks
        # the result `maybe_none` (same mark as the boxed arm).
        if (gen.current_func_name
                and gimple_ctypes.TypeLattice.is_word(_as_str(vtype))
                and gimple_ctypes.TypeLattice.is_word(
                    _as_str(getattr(gen, 'func_ret_type', '') or ''))
                and gen._word_is_maybe_none(_as_str(v))
                and not (gen._word_may_be_box(_as_str(v))
                         or gen._word_is_dyn(_as_str(v)))):
            gen._ret_maybe_none_flagged_word_funcs.add(gen.current_func_name)
        # A returned word carrying the maybe-none FLAG (but not a box/dyn
        # kind): a method returning a field that may hold None, or a method
        # forwarding an already maybe-none result. Recorded separately so the
        # free-function channel's boxed+tagged+dyn triple never applies to
        # these names; the method call site consults this set and marks the
        # result `maybe_none` (same mark as the boxed arm).
        if (gen.current_func_name
                and gimple_ctypes.TypeLattice.is_word(_as_str(vtype))
                and gimple_ctypes.TypeLattice.is_word(
                    _as_str(getattr(gen, 'func_ret_type', '') or ''))
                and gen._word_is_maybe_none(_as_str(v))
                and not (gen._word_may_be_box(_as_str(v))
                         or gen._word_is_dyn(_as_str(v)))):
            gen._ret_maybe_none_flagged_word_funcs.add(gen.current_func_name)
        # Same idea for a returned CALLABLE: `def mk(): return lambda: False`
        # hands back a `void *`, and the `mk()(...)` call site would then read
        # the homogenized int64_t box. The lowered value is what
        # `_lower_LambdaExpr` recorded the real type against, so this is the
        # one site that can see it.
        if gen.current_func_name and v in gen._callable_ret_types:
            gen._return_callable_ret_types[gen.current_func_name] = \
                gen._callable_ret_types[v]
        # A returned CAPTURING closure is a `MojoBoundMethod *` value, which
        # its lowering recorded in `_bound_method_ret_types` (not the table
        # above), so the factory's return type is read from there.
        if gen.current_func_name and v in gen._bound_method_ret_types:
            gen._return_bound_method_ret_types[gen.current_func_name] = \
                gen._bound_method_ret_types[v]
        # Stage 5c: the tagged-word twin of the two carries above.
        if gen.current_func_name and v in getattr(gen, '_bound_method_tagged', ()):
            gen._return_bound_method_tagged[gen.current_func_name] = 1
        if gen.current_func_name and v in getattr(gen, '_callable_tagged', ()):
            gen._return_callable_tagged[gen.current_func_name] = 1
        if gen.current_func_name and v in getattr(gen, '_tuple_slot_tagged', {}):
            gen._return_slot_tagged[gen.current_func_name] = gen._tuple_slot_tagged[v]
        if gen.current_func_name and v in gen._func_value_names:
            gen._return_func_value_names[gen.current_func_name] = \
                gen._func_value_names[v]
        # A mixed-return function returns the TAGGED WORD: box this arm by
        # its kind so the declared `int64_t` return carries the value instead
        # of truncating it into the pointer the old join chose. AFTER the
        # bookkeeping above, which is about the value's own container shape and
        # still wants the unboxed `v`.
        if _is_mixed_return(gen):
            if isinstance(node.value, gimple_ctypes.NoneLiteral) or (
                    isinstance(node.value, gimple_ctypes.IdentExpr)
                    and gimple_ctypes.TypeLattice.is_none_type(_as_str(node.value.name))):
                # `return None` lowers as the word 0, which is an int slot's
                # value, not the shared None box the kind reader looks for.
                # The parser spells it as either a NoneLiteral or the bare
                # identifier `None` (the same pair `coro.py` checks).
                vtype, v = 'int64_t', gen._call_expr('int64_t',
                                                     'mojo_box_none', [])
            elif isinstance(node.value, gimple_ctypes.BoolLiteral):
                # A bool arm lowers to the same `int` 1/0 an int arm does, so
                # without the kind the word prints `1` where CPython prints
                # `True`. `mojo_box_from_bool` is the tagged-word spelling.
                vtype, v = 'int64_t', gen._call_expr(
                    'int64_t', 'mojo_box_from_bool',
                    [('int64_t', gen._to_int64(vtype, v))])
            else:
                vtype, v = _box_mixed_return_arm(gen, vtype, v)
        ret = gen.func_ret_type
        # A BOX-HOLDING local returned where the declared type is a FLOAT: the
        # word is a double BOX, and a C cast reads its address
        # (`print(g())` for `x = 9; x /= 2; return x` printed 4.3e9,
        # min/true_division_truncates). `mojo_box_double` is the de-boxer the
        # arithmetic already uses for exactly this word.
        if (ret
                and gimple_ctypes.TypeLattice.is_word(_as_str(vtype))
                and (gimple_ctypes.TypeLattice.is_double(_as_str(ret))
                     or gimple_ctypes.TypeLattice.is_c_float(_as_str(ret)))
                and (gen._word_may_be_box(_as_str(v)) or gen._word_is_dyn(_as_str(v)))):
            tmp = gen._new_temp(_as_str(ret))
            gen._safe_coerce_emit(
                'double', _as_str(ret),
                gen._call_expr('double', 'mojo_box_double',
                               [('int64_t', f"{v}")]), tmp)
            gen._ret(tmp)
            if not gen._block_scope_frames:
                gen._function_ended = True
            return
        # A word returned as `str` may be a string box (a value out of a mixed
        # container, passed through `def _as_str(e: object) -> str`): hand the
        # caller the string, not the box.
        if (ret and gimple_ctypes.TypeLattice.is_cstr(_as_str(ret))
                and gimple_ctypes.TypeLattice.is_word(_as_str(vtype))):
            vtype, v = 'char *', gen._call_expr('char *', 'mojo_word_str_view',
                                                [('int64_t', v)])
        if gimple_ctypes.TypeLattice.is_void(ret):
            gen._ret_void()
        elif ret and not gimple_ctypes.TypeLattice.is_void(ret) and vtype != ret:
            tmp = gen._new_temp(ret)
            gen._safe_coerce_emit(vtype, ret, v, tmp)
            gen._ret(tmp)
        else:
            gen._ret(f"{v}")
        # If this ReturnStmt is at the top level of the function body (not nested
        # inside any block), the function ends here.
        if not gen._block_scope_frames:
            gen._function_ended = True


def _ensure_bool_cond(gen, ctype: str, val: str) -> str:
    """Convert val to a GIMPLE-safe _Bool for use in if/while conditions."""
    # A condition whose `lower_expr` returned an UNKNOWN type leaves
    # `ctype` as the real Python `None` — which reaches the string-keyed
    # `ctype in gen._CONTAINER_LEN_FN` membership test just below and, on
    # the self-hosted path, SIGSEGVs in strcmp inside mojo_dict_contains
    # with a NULL key (the identical failure mode the `_real_ctype is not
    # None` guard further down already documents). Normalize to the empty
    # string so every `in`/`==`/`.endswith` below is a safe string
    # operation and the unknown type falls through to the generic
    # nonzero-int truthiness path (CPython never sees None here — it would
    # have raised on `None.endswith` — so this is compiled-path-only).
    if ctype is None:
        ctype = ''
    if gimple_ctypes.TypeLattice.is_bool(ctype):
        return val
    # A module-level container global (`x: set = set()`) is deliberately
    # reported here as `ctype == 'int64_t'` — its C struct field is boxed
    # int64_t by design (see _lower_IdentExpr's global-read branch: "Globals
    # are stored at C level as int64_t (boxed pointers)"), with the REAL
    # Mojo type tracked separately in `gen._actual_types[val]` for callers
    # that need it. Without consulting that overlay here, `if <container
    # -global>:` compiled to a raw `!= 0` pointer-nullness check instead of
    # an emptiness check — always true once the global's `set()`/`{}`/`[]`
    # initializer allocated it, regardless of whether it had any elements.
    # Concrete failure: gimple_gen_coro.py's module-level `_NATIVE_FUTURE_
    # CLASSES: set = set()` — `if _NATIVE_FUTURE_CLASSES:` (gated on
    # non-empty) was always truthy on the compiled backend, so `register()`
    # unconditionally set `gen._native_future_bridge = True` for every
    # program (even one with zero coroutines/futures), spuriously pulling
    # in ~40 unrelated `extern __mojo_*` coroutine-shim declarations into
    # gen_module_impl's boilerplate assembly on EVERY `MOJO_NO_SHIM=1`
    # compile and crashing downstream.
    if gimple_ctypes.TypeLattice.is_word(ctype):
        _real_ctype = gen._actual_types.get(val)
        # `_real_ctype is not None and ...`, not a bare `in` check: `val`
        # is usually NOT a key in `_actual_types` (that dict only tracks
        # globals/specially-typed temps), so `.get(val)` returning the
        # real Python `None` is the COMMON case here — and checking
        # `None in gen._CONTAINER_LEN_FN` (a dict of string keys) on the
        # compiled backend doesn't safely evaluate to False the way real
        # Python does: it reached the same string-keyed dict membership
        # machinery with a NULL "key" and SIGSEGV'd in strcmp inside
        # mojo_dict_contains, on virtually any `if <cond>:`/`while <cond>:`
        # whose scalar int64_t condition simply isn't a tracked container
        # value — i.e. almost every ordinary boolean condition in a real
        # program (surfaced only once compiling fire.py's own full source
        # actually reached a deeply-nested closure this small test corpus
        # never exercised).
        if _real_ctype is not None and _real_ctype in gen._CONTAINER_LEN_FN:
            # `val` is still C-level `int64_t` (the boxed-pointer storage
            # type) — GIMPLE needs the pointer cast to go through `void *`
            # first (the same two-step sequence every other int64_t<->
            # pointer boxing site in this file uses), or gcc rejects the
            # direct `int64_t` -> `MojoSet *` argument as "makes pointer
            # from integer without a cast".
            _vp = gen._cast('void *', val)
            val = gen._cast(_real_ctype, _vp)
            ctype = _real_ctype
    if ctype in gen._CONTAINER_LEN_FN:
        n = gen._call_expr('int64_t', gen._CONTAINER_LEN_FN[ctype], [(ctype, val)])
        b = gen._new_temp('_Bool')
        zero = gen._new_temp('int64_t')
        gen._cast_into(zero, 'int64_t', '0')
        gen._binop_into(b, n, '!=', zero)
        return b
    # A dict entry read (`if d[k]:`, or `if x:` over an `x = d[k]` binding):
    # the read's word IS the value — the boxed subscript accessor answers a
    # kind-1/3/4 slot (double, bool, None) with its own box and an int/str
    # slot with its bare word — so truthiness asks `mojo_truthy_word` of THAT
    # word, which dispatches by kind (a box recurses into its payload, a
    # char* by emptiness, a container by length, any other word by nonzero).
    # This used to RE-READ the entry through the tagged twin: the re-read
    # answers the entry's CURRENT value, so a mutation between the read and
    # the test changed the answer — measured 2026-12-14 (reference-compiled
    # vs CPython): `x = d["f"]; d["f"] = True; if x:` printed truthy for the
    # stored False, and the `not` arm (which delegates here) answered false
    # too. The re-read was left from the layout where the subscript handed
    # back the raw slot; the word carries the kind itself (the same principle
    # as `_box_escaping_dict_slot_read`'s fix). The record is still the gate:
    # it says this word came from a `d[k]` read whose kind is a runtime fact.
    #
    # The record arm sits BEFORE the char*/pointer arms, and answers for
    # every non-floating static type: the forced handler binding
    # (`except ... as e:` binds `e` as `char *` for the handler's extent —
    # `_emit_except_handler`) keeps that `char *` static type after the body
    # rebinds `e = d["f"]`, so the word in the slot is a box pointer cast to
    # `char *`; the old placement (word-ctypes only, after the cstr arm)
    # truth-tested it as a C string (`mojo_truthy_cstr`), reading the box's
    # non-empty header bytes as truthy for a stored False. The record is keyed
    # by the presented word (`_dict_record_keys`) and says the word is a
    # kind-carrying read, whichever static type the slot carries. A double /
    # float slot is excluded: the assignment already converted the read to
    # the numeric value (not the kind-carrying word), so its own `!= 0.0`
    # arm is the correct test.
    _dsrc = (getattr(gen, '_dict_read_src', None) or {}).get(_as_str(val))
    if (_dsrc is not None
            and not (gimple_ctypes.TypeLattice.is_double(ctype)
                     or gimple_ctypes.TypeLattice.is_c_float(ctype))):
        _dw = val if gimple_ctypes.TypeLattice.is_word(ctype) else gen._cast('int64_t', val)
        _dtn = gen._call_expr('int', 'mojo_truthy_word', [('int64_t', _dw)])
        _dtb = gen._new_temp('_Bool')
        gen._binop_into(_dtb, _dtn, '!=', '0')
        return _dtb
    if gimple_ctypes.TypeLattice.is_cstr(ctype):
        n = gen._call_expr('int', 'mojo_truthy_cstr', [('char *', val)])
        b = gen._new_temp('_Bool')
        gen._binop_into(b, n, '!=', '0')
        return b
    if (gimple_ctypes.TypeLattice.is_double(ctype) or gimple_ctypes.TypeLattice.is_c_float(ctype)):
        # Python's truthiness for a float is `x != 0.0`, NOT "its integer
        # part is nonzero": the int64_t fallback below casts the value to
        # int64_t first, so every float with |x| < 1 (`0.5`, `0.0001`) read
        # as falsy — a real `if 0.0001:` took the else arm. Compare in the
        # value's own type; gcc -fgimple accepts a double comparison (only
        # inline float DIVISION has the expmed_mode_index ICE).
        zero = gen._new_val(ctype, '0.0f' if gimple_ctypes.TypeLattice.is_c_float(ctype) else '0.0')
        b = gen._new_temp('_Bool')
        gen._binop_into(b, val, '!=', zero)
        return b
    if gimple_ctypes.TypeLattice.is_voidp(ctype) or (gimple_ctypes.TypeLattice.ends_in_star(ctype) and not gimple_ctypes.TypeLattice.is_bool(ctype)):
        # A USER-CLASS instance answers to its own protocol first (`__bool__`,
        # then `__len__`) — see `ginf.struct_instance_truthiness`.
        _tsn = gimple_exprtypes._struct_name_of(ctype)
        if _tsn and _tsn in gen.struct_field_types:
            _tb = ginf.struct_instance_truthiness(gen, _tsn, ctype, val)
            if _tb is not None:
                return _tb
        ip   = gen._new_temp('int64_t')
        zero = gen._new_temp('int64_t')
        b    = gen._new_temp('_Bool')
        gen._cast_into(ip, 'int64_t', val)
        gen._cast_into(zero, 'int64_t', '0')
        gen._binop_into(b, ip, '!=', zero)
        return b
    # (The dict-read-source record arm is above the cstr/pointer arms.)
    if gimple_ctypes.TypeLattice.is_word(ctype) and (
            gen._word_is_dyn(val) or val in gen._dyn_word_locals
            or val in gen._cur_untyped_params
            or val in gen._capture_word_reads
            or val in ginf.boxed_param_names(gen)
            or (gen._word_is_maybe_none(val)
                and val not in gen._tagged_opt_read)):
        # A word of unknown kind: Python truthiness depends on WHAT it is (an
        # empty container or string is false, None is false, 0 is false), and
        # only the runtime knows. `word != 0` called every empty `{}`/`[]`/""
        # true -- the compiled compiler's `if _sib_qualifier and not
        # sym_info:` never fired for an import its exports did not name, and
        # it emitted `extern int64_t NonlocalStmt (...)` for a class.
        # MAYBE-NONE too (a typed read of a field some store gives `None`
        # to, `emit_exprs._lme_struct_field`): its None is the shared BOX --
        # a non-zero pointer `!= 0` read as truthy, so `if obj.field:`
        # printed for a field holding None
        # (bugs/mid/CODEGEN_none_in_word_field_reads_true). A tagged
        # Optional's read keeps its is_some side-band (the arm below):
        # Some(0) is truthy where any word dispatch answers falsy.
        n = gen._call_expr('int', 'mojo_truthy_word', [('int64_t', val)])
        b = gen._new_temp('_Bool')
        gen._binop_into(b, n, '!=', '0')
        return b
    if gimple_ctypes.TypeLattice.is_word(ctype):
        # PART 6 (2026-10-22, family C): a temp holding a READ of a tagged
        # Optional field tests the is_some side-band, not the raw word —
        # the whole point is that Some(0) (word 0) is truthy, where the
        # generic `!= 0` below would read it as None.
        _tag = gen._tagged_opt_read.get(val)
        if _tag is not None:
            _ov, _op, _sf = _tag
            b = gen._new_temp('_Bool')
            # Same-type component-ref read into the `_Bool` temp, NO
            # parens: `t = (p->b)` is a gimple-frontend error in a
            # `__GIMPLE`-tagged function, `t = p->b` is not (m4 shape).
            build.assign(gen, f'{b}', f'{_ov}{_op}{_sf}_is_some')
            return b
        zero = gen._new_temp('int64_t')
        b    = gen._new_temp('_Bool')
        gen._cast_into(zero, 'int64_t', '0')
        gen._binop_into(b, f"{val}", '!=', zero)
        return b
    # int and other integer types: avoid GIMPLE type-mismatch by going through int64_t
    if not gimple_ctypes.TypeLattice.is_bool(ctype):
        b = gen._new_temp('_Bool')
        v64 = gen._new_temp('int64_t')
        z64 = gen._new_temp('int64_t')
        gen._cast_into(v64, 'int64_t', val)
        gen._cast_into(z64, 'int64_t', '0')
        gen._binop_into(b, v64, '!=', z64)
        return b
    return val








def _apply_isinstance_narrowings(gen, cond) -> dict:
    """Lower each `isinstance`-guarded expression once, cast it to the
    guarded struct-pointer type, and register it in `_narrowed_exprs` for
    the guarded body. Returns {key: prior_value_or_None} for _restore."""
    narrowings: list = []
    gen._collect_isinstance_narrowings(cond, narrowings)
    saved: dict = {}
    # Index the 3-tuple, NOT `for key, ptr_ct, expr in narrowings`: the
    # unpack boxes `ptr_ct` (a C type string like 'ExprStmt *') on the
    # self-hosted path, so `f'({ptr_ct}){vp}'` emitted a raw pointer
    # decimal AS THE CAST TYPE (`_t16 = (47828682656)_t15;`) — invalid C
    # on the shimless `--dump`.
    for _nw in narrowings:
        key = _as_str(_nw[0])
        ptr_ct = _as_str(_nw[1])
        expr = _nw[2]
        if key in saved:
            continue
        ot, ov = gen.lower_expr(expr)
        # Narrow unless the value ALREADY has exactly the guarded type.
        # `isinstance(x, T)` is positive RUNTIME evidence that x is a T for
        # the whole guarded body, so it outranks whatever static type the
        # value happens to carry — including a wrong one. This used to skip
        # any value already typed as some concrete pointer, on the theory
        # that such a type is "either right already or narrowed by an outer
        # guard"; but a loop variable mis-typed by first-decl-wins element
        # inference (`for _ms in module_stmts:` binding `FunctionDef *`
        # because an earlier loop in the same function used that name) is
        # neither. There, `elif isinstance(_ms, StructDef): for _m in
        # _ms.methods:` silently kept the WRONG struct type, so `.methods`
        # missed StructDef's field map, fell to the boxed dynamic-getattr
        # path, and the loop degraded to a runtime dict-or-list dispatch.
        # Casting to the guarded type is safe even when the prior type was
        # genuinely unrelated: the body only executes when the runtime tag
        # actually matches.
        if ot == ptr_ct:
            continue
        vp = gen._cast('void *', ov)
        cast = gen._cast(ptr_ct, vp)
        saved[key] = gen._narrowed_exprs.get(key)
        gen._narrowed_exprs[key] = (ptr_ct, cast)
    return saved


def _restore_isinstance_narrowings(gen, saved: dict) -> None:
    for key, prior in saved.items():
        if prior is None:
            gen._narrowed_exprs.pop(key, None)
        else:
            gen._narrowed_exprs[key] = prior


def _gen_stmt_IfStmt(gen, node):
    # A plain `if` on a GPU target query is a host constant: lower it as the
    # comptime branch it is, so the dead arm (GPU asm) is never emitted.
    if ginf.is_gpu_target_query_condition(node.condition):
        return gen._gen_stmt_ComptimeIfStmt(node)
    # Handle pattern match if: if case pattern = value:
    cond = node.condition
    # Fresh-operand snapshot for the post-truthiness free after the common
    # `_ensure_bool_cond` below: set ONLY on the plain (non-pattern) path,
    # so a pattern binding -- which re-reads the value into the arm body --
    # is never freed out from under that body.
    _truth_node = None
    _truth_val = ''
    _truth_type = ''
    if type(cond).__name__ == 'MatchCaseIf' or getattr(getattr(cond, '__class__', None), '__name__', '') == 'MatchCaseIf':
        try:
            pattern = cond.pattern
            value_node = cond.value
            # Try to extract binding for .Some(ref x) or .Some(x)
            binding_name = None
            try:
                if hasattr(pattern, 'args'):
                    CONV = {'ref', 'out', 'mut', 'var', 'inout', 'borrowed', 'owned', 'deinit', 'read', 'imm'}
                    for i, a in enumerate(pattern.args):
                        if hasattr(a, 'name') and a.name in CONV:
                            if i+1 < len(pattern.args):
                                b = pattern.args[i+1]
                                if hasattr(b, 'name') and b.name != '_':
                                    binding_name = b.name
                                    break
                        elif hasattr(a, 'name') and a.name not in CONV and a.name != '_':
                            binding_name = a.name
                            break
                # Also check if pattern is CallExpr with DottedLiteral func like .Some
                if binding_name is None and hasattr(pattern, 'func'):
                    func = pattern.func
                    args = getattr(pattern, 'args', []) or []
                    CONV = {'ref', 'out', 'mut', 'var', 'inout', 'borrowed', 'owned', 'deinit', 'read', 'imm'}
                    for i, a in enumerate(args):
                        if hasattr(a, 'name') and a.name in CONV:
                            if i+1 < len(args) and hasattr(args[i+1], 'name') and args[i+1].name != '_':
                                binding_name = args[i+1].name
                                break
                        elif hasattr(a, 'name') and a.name not in CONV and a.name != '_':
                            binding_name = a.name
                            break
            except Exception:
                pass
            # Try simple truthiness check first for Optional-like patterns
            cond_type, cond_v = gen.lower_expr(value_node)
            try:
                cond_v = gen._ensure_bool_cond(cond_type, cond_v)
            except Exception:
                pass
            bb_true = gen._new_bb()
            bb_merge = gen._new_bb()
            _n_elifs = len(node.elifs) if node.elifs else 0
            _n_else = len(node.else_body) if node.else_body else 0
            has_else = _n_elifs > 0 or _n_else > 0
            bb_false = gen._new_bb() if has_else else bb_merge
            gen._cond_goto(f"{cond_v}", bb_true, f"{bb_false}")
            gen._emit_label(bb_true)
            _narrowed = gen._apply_isinstance_narrowings(node.condition)
            _bscope = ginf._open_block_scope(gen)
            try:
                p = cond.pattern
                bname = None
                if hasattr(p, 'args'):
                    CONV = {'ref', 'out', 'mut', 'var', 'inout', 'borrowed', 'owned', 'deinit', 'read', 'imm'}
                    for i,a in enumerate(p.args):
                        if hasattr(a,'name') and a.name in CONV and i+1 < len(p.args):
                            b = p.args[i+1]
                            if hasattr(b,'name') and b.name != '_':
                                bname = b.name
                                break
                        elif hasattr(a,'name') and a.name not in CONV and a.name != '_':
                            bname = a.name
                            break
                if bname is None and hasattr(p, 'func'):
                    args = getattr(p, 'args', []) or []
                    CONV = {'ref', 'out', 'mut', 'var', 'inout', 'borrowed', 'owned', 'deinit', 'read', 'imm'}
                    for i,a in enumerate(args):
                        if hasattr(a,'name') and a.name in CONV and i+1 < len(args):
                            b = args[i+1]
                            if hasattr(b,'name') and b.name != '_':
                                bname = b.name
                                break
                        elif hasattr(a,'name') and a.name not in CONV and a.name != '_':
                            bname = a.name
                            break
                if bname:
                    try:
                        btype, bev = gen.lower_expr(cond.value)
                        try:
                            btype = gen._get_actual_type(btype, bev)
                        except Exception:
                            pass
                        if gimple_ctypes.TypeLattice.is_word(btype):
                            try:
                                btype = getattr(gen, '_actual_types', {}).get(bev, btype)
                            except Exception:
                                pass
                            try:
                                if bev in getattr(gen, 'var_types', {}) and gimple_ctypes._var_of(gen, bev) and (not gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, bev))):
                                    btype = _elem_name(gen.var_types.get(bev))
                            except Exception:
                                pass
                        try:
                            gen._declare_var(bname, btype)
                        except Exception:
                            pass
                        try:
                            gen._track_pointer_actual_type(bname, btype, bev, btype)
                        except Exception:
                            pass
                        try:
                            bname_c = gen._cname(bname)
                        except Exception:
                            bname_c = bname
                        try:
                            gen._copy(f"{bname_c}", bev)
                        except Exception:
                            gen._copy(f"{bname}", bev)
                    except Exception:
                        try:
                            gen._declare_var(bname, 'int64_t')
                            _, ev = gen.lower_expr(cond.value)
                            try:
                                bname_c = gen._cname(bname)
                            except Exception:
                                bname_c = bname
                            try:
                                gen._copy(f"{bname_c}", f"{ev}")
                            except Exception:
                                gen._copy(f"{bname}", f"{ev}")
                        except Exception:
                            pass
            except Exception:
                pass
            for s in node.then_body:
                gen.gen_stmt(s)
            ginf._close_block_scope(gen, _bscope)
            gen._restore_isinstance_narrowings(_narrowed)
            if not gen._last_was_terminal:
                gen._goto(bb_merge)
            current_false = bb_false
            elifs = list(node.elifs)
            _ei = 0
            while _ei < len(elifs):
                ec, eb = elifs[_ei]
                _ei += 1
                gen._emit_label(current_false)
                has_more = (len(elifs) - _ei) > 0 or _n_else > 0
                next_false = gen._new_bb() if has_more else bb_merge
                next_true = gen._new_bb()
                if type(ec).__name__ == 'MatchCaseIf' or getattr(getattr(ec, '__class__', None), '__name__', '') == 'MatchCaseIf':
                    ec_t, ev = gen.lower_expr(ec.value)
                    try:
                        ev = gen._ensure_bool_cond(ec_t, ev)
                    except Exception:
                        pass
                else:
                    ec_t, ev = gen.lower_expr(ec)
                    try:
                        ev = gen._ensure_bool_cond(ec_t, ev)
                    except Exception:
                        pass
                gen._cond_goto(f"{ev}", next_true, f"{next_false}")
                gen._emit_label(next_true)
                _bscope = ginf._open_block_scope(gen)
                if type(ec).__name__ == 'MatchCaseIf' or getattr(getattr(ec, '__class__', None), '__name__', '') == 'MatchCaseIf':
                    try:
                        p = ec.pattern
                        bname = None
                        if hasattr(p, 'args'):
                            CONV = {'ref', 'out', 'mut', 'var', 'inout', 'borrowed', 'owned', 'deinit', 'read', 'imm'}
                            for i,a in enumerate(p.args):
                                if hasattr(a,'name') and a.name in CONV and i+1 < len(p.args) and hasattr(p.args[i+1],'name') and p.args[i+1].name != '_':
                                    bname = p.args[i+1].name
                                    break
                                elif hasattr(a,'name') and a.name not in CONV and a.name != '_':
                                    bname = a.name
                                    break
                        if bname is None and hasattr(p, 'func'):
                            args = getattr(p, 'args', []) or []
                            CONV = {'ref', 'out', 'mut', 'var', 'inout', 'borrowed', 'owned', 'deinit', 'read', 'imm'}
                            for i,a in enumerate(args):
                                if hasattr(a,'name') and a.name in CONV and i+1 < len(args) and hasattr(args[i+1],'name') and args[i+1].name != '_':
                                    bname = args[i+1].name
                                    break
                                elif hasattr(a,'name') and a.name not in CONV and a.name != '_':
                                    bname = a.name
                                    break
                        if bname:
                            try:
                                btype, bev = gen.lower_expr(ec.value)
                                try:
                                    btype = gen._get_actual_type(btype, bev)
                                except Exception:
                                    pass
                                if gimple_ctypes.TypeLattice.is_word(btype):
                                    try:
                                        btype = getattr(gen, '_actual_types', {}).get(bev, btype)
                                    except Exception:
                                        pass
                                    try:
                                        if bev in getattr(gen, 'var_types', {}) and gimple_ctypes._var_of(gen, bev) and (not gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, bev))):
                                            btype = _elem_name(gen.var_types.get(bev))
                                    except Exception:
                                        pass
                                try:
                                    gen._declare_var(bname, btype)
                                except Exception:
                                    pass
                                try:
                                    gen._track_pointer_actual_type(bname, btype, bev, btype)
                                except Exception:
                                    pass
                                gen._copy(f"{bname}", bev)
                            except Exception:
                                try:
                                    try:
                                        gen._declare_var(bname, 'int64_t')
                                    except Exception:
                                        pass
                                    _, ev = gen.lower_expr(ec.value)
                                    try:
                                        bname_c = gen._cname(bname)
                                    except Exception:
                                        bname_c = bname
                                    try:
                                        gen._copy(f"{bname_c}", f"{ev}")
                                    except Exception:
                                        gen._copy(f"{bname}", f"{ev}")
                                except Exception:
                                    pass
                    except Exception:
                        pass
                for s in eb:
                    gen.gen_stmt(s)
                ginf._close_block_scope(gen, _bscope)
                if not gen._last_was_terminal:
                    gen._goto(bb_merge)
                current_false = next_false
            if _n_else > 0 and node.else_body:
                gen._emit_label(current_false)
                _bscope = ginf._open_block_scope(gen)
                for s in node.else_body:
                    gen.gen_stmt(s)
                ginf._close_block_scope(gen, _bscope)
            gen._emit_label(bb_merge)
            return
        except Exception:
            pass
    else:
        cond_type, cond_v = gen.lower_expr(node.condition)
        _truth_node = node.condition
        _truth_val = cond_v
        _truth_type = cond_type
    cond_v  = gen._ensure_bool_cond(cond_type, cond_v)
    if _truth_node is not None:
        # The truthiness read is emitted; a fresh condition temp's only
        # consumer was that read, so it is freed here, before the branch.
        ginf.free_fresh_read_operand(gen, _truth_node, _truth_type, _truth_val)
    bb_true     = gen._new_bb()
    bb_merge    = gen._new_bb()
    # Explicit length tests, NOT `bool(node.elifs or node.else_body)` — an
    # `or` of two list attributes folds to a falsy int64_t on the
    # self-hosted compiled path even when a list is non-empty, so an
    # `if: ... elif: ...` with no `else:` mis-computed `has_else = False`,
    # aimed the main condition's false-edge straight at bb_merge and
    # never tested the elif at all.
    _n_elifs = len(node.elifs) if node.elifs else 0
    _n_else  = len(node.else_body) if node.else_body else 0
    has_else    = _n_elifs > 0 or _n_else > 0
    bb_false    = gen._new_bb() if has_else else bb_merge

    # `bb_merge` is reachable via a condition's false-edge unless a real
    # `else:` block consumes the last one; otherwise only a
    # non-terminating branch body keeps it live.
    _merge_reachable = _n_else == 0

    # Save flow state before branches
    _flow_saved = dict(getattr(gen, '_flow_none_state', {}) or {})
    _branch_end_states = []

    gen._cond_goto(f"{cond_v}", bb_true, f"{bb_false}")
    gen._emit_label(bb_true)
    _narrowed = gen._apply_isinstance_narrowings(node.condition)
    _bscope = ginf._open_block_scope(gen)
    # Restore to saved state for this branch
    gen._flow_none_state = dict(_flow_saved)
    for s in node.then_body:
        gen.gen_stmt(s)
    ginf._close_block_scope(gen, _bscope)
    gen._restore_isinstance_narrowings(_narrowed)
    # Save end state of this branch
    _branch_end_states.append(dict(getattr(gen, '_flow_none_state', {}) or {}))
    # No `goto {bb_merge}` when the body already ended in `return`/`goto`:
    # a dead `goto` after `return` is not just noise — when GCC INLINES
    # this function it can follow that trailing `goto` (to the next
    # isinstance check) instead of the return, so a branch that computed
    # the right answer falls through to a later `return set()`. This is
    # exactly why the self-hosted `_used_idents_node` returned an empty
    # set for a closure body once it got inlined into `_scan_for_closures`.
    if not gen._last_was_terminal:
        gen._goto(bb_merge)
        _merge_reachable = True

    current_false = bb_false
    elifs = list(node.elifs)
    _ei = 0
    while _ei < len(elifs):
        ec, eb = elifs[_ei]
        _ei += 1
        gen._emit_label(current_false)
        has_more   = (len(elifs) - _ei) > 0 or _n_else > 0
        next_false = gen._new_bb() if has_more else bb_merge
        next_true  = gen._new_bb()
        ec_t, ev = gen.lower_expr(ec)
        # Apply the same truthiness conversion as the main condition — the
        # elif branch used to skip _ensure_bool_cond, so a char* elif
        # (`elif result_var:` in _emit_call) compiled to a RAW POINTER
        # truthiness test (`if (result_var)`), treating the empty string ""
        # as truthy and emitting `  = call (...)` with an empty LHS (the
        # list_ops/list_append corruption).
        _ec_val0 = ev
        ev = gen._ensure_bool_cond(ec_t, ev)
        ginf.free_fresh_read_operand(gen, ec, ec_t, _ec_val0)
        gen._cond_goto(f"{ev}", next_true, f"{next_false}")
        gen._emit_label(next_true)
        _elif_narrowed = gen._apply_isinstance_narrowings(ec)
        _bscope = ginf._open_block_scope(gen)
        gen._flow_none_state = dict(_flow_saved)
        for s in eb:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
        gen._restore_isinstance_narrowings(_elif_narrowed)
        _branch_end_states.append(dict(getattr(gen, '_flow_none_state', {}) or {}))
        if not gen._last_was_terminal:
            gen._goto(bb_merge)
            _merge_reachable = True
        current_false = next_false

    if _n_else > 0:
        gen._emit_label(current_false)
        _bscope = ginf._open_block_scope(gen)
        gen._flow_none_state = dict(_flow_saved)
        for s in node.else_body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
        _branch_end_states.append(dict(getattr(gen, '_flow_none_state', {}) or {}))
        if not gen._last_was_terminal:
            gen._goto(bb_merge)
            _merge_reachable = True
    else:
        # No else branch - fall-through path keeps saved state
        _branch_end_states.append(dict(_flow_saved))

    if _merge_reachable:
        gen._emit_label(bb_merge)
        gen._last_was_terminal = False
        # Merge flow states. A name held in a POINTER local (`char *`, a
        # container) is known to be None after the join only if it is None at
        # the end of EVERY path: None is NULL there, so a later `x in d` can
        # test the pointer at run time, and calling a maybe-None str "None"
        # lowered the test as a None-membership one (printed False for a str
        # key that was present). A name in a WORD local (`int64_t`) cannot be
        # told from 0 at run time, so it stays None when ANY path leaves it
        # None (the lenient rule for a plain word local: a box-holding local,
        # the representation a None/scalar, None/container or None/unproven-
        # binding reassignment gets, is answered by its runtime kind instead).
        merged = {}
        _vt = getattr(gen, 'var_types', {}) or {}
        for state in _branch_end_states:
            for k, v in state.items():
                if v is not True or k in merged:
                    continue
                _ct = _elem_name(_vt.get(k))
                if isinstance(_ct, str) and gimple_ctypes.TypeLattice.ends_with_star(_ct):
                    if all(st.get(k) is True for st in _branch_end_states):
                        merged[k] = True
                else:
                    merged[k] = True
        for k, v in _flow_saved.items():
            if v is True and k not in merged:
                _ct = _elem_name(_vt.get(k))
                if not (isinstance(_ct, str) and gimple_ctypes.TypeLattice.ends_with_star(_ct)):
                    merged[k] = True
        gen._flow_none_state = merged
    else:
        # Every branch returned/jumped — anything the caller emits after
        # this `if` is unreachable. Drop the orphan `bb_merge` label
        # (GIMPLE rejects a label with no predecessors) and let the
        # caller's own `_last_was_terminal` handling suppress dead code.
        gen._last_was_terminal = True


def _gen_stmt_StructDef(gen, node: gimple_ctypes.StructDef) -> None:
    """A `class` statement, reached only when it sits inside a function body
    (a module-level StructDef is emitted by gen_module, never through
    gen_stmt). The class body runs when the statement executes, so each
    class-level attribute is stored into its `_classattr_` global HERE, as
    `ClassName.attr = <value>`, evaluated in the function's own scope.

    Without this the statement lowered to the `/* TODO: StructDef */`
    no-op and the global was never assigned: a class attribute whose value
    names an enclosing local (`def f(version=5): class A: __version__ =
    version`) read 0 at exit 0. module_gen seeds the global at module scope
    only for literal values, which that scope can evaluate; a non-literal
    value is left to this store.

    The registry decides WHICH attributes are class attributes
    (`gen._class_attrs[node.name]`, filled by module_gen), so the
    classification is not repeated here. Only attributes that carry a value
    are stored: a no-initializer container field has its default seeded by
    the allocator, and must not be overwritten with a missing value.

    Per-execution storage: a NON-constant value of a function-scoped class
    lives in a cell that this execution allocates (`_cattr_cell_type`), and
    the `_classattr_` global is pointed at it first. An instance keeps the cell
    it was built under (its hidden `_clscell_` field, seeded by the allocator),
    so an instance built in one call and read after a later call still sees its
    own value. Residual, written down in the bug doc: a class object that
    escapes its function (`return Tag`) and is used in a later call reads that
    later call's cell.
    """
    if _is_enum_class_def(node):
        try:
            bases = getattr(node, 'bases', None) or []
            if bases:
                base_name = bases[0]
                name = node.name
                base_ident = gimple_ctypes.MemberExpr(obj=gimple_ctypes.IdentExpr(name='enum'), member=base_name, line=getattr(node,'line',0))
                mcls_call = gimple_ctypes.CallExpr(func=gimple_ctypes.IdentExpr(name='type', line=getattr(node,'line',0)), args=[base_ident], line=getattr(node,'line',0))
                mcls_assign = gimple_ctypes.AssignStmt(target=gimple_ctypes.IdentExpr(name=f'_{name}_mcls', line=getattr(node,'line',0)), value=mcls_call, line=getattr(node,'line',0))
                gen._gen_stmt_AssignStmt(mcls_assign)
                ns_items = []
                for field in getattr(node, 'fields', []) or []:
                    if isinstance(field, gimple_ctypes.AssignStmt) and isinstance(field.target, gimple_ctypes.IdentExpr):
                        ns_items.append((gimple_ctypes.StringLiteral(value=field.target.name, line=getattr(field,'line',0)), field.value))
                ns_dict = gimple_ctypes.DictExpr(pairs=ns_items, line=getattr(node,'line',0))
                ns_assign = gimple_ctypes.AssignStmt(target=gimple_ctypes.IdentExpr(name=f'_{name}_ns', line=getattr(node,'line',0)), value=ns_dict, line=getattr(node,'line',0))
                gen._gen_stmt_AssignStmt(ns_assign)
                type_new_call = gimple_ctypes.CallExpr(
                    func=gimple_ctypes.MemberExpr(obj=gimple_ctypes.IdentExpr(name='type', line=getattr(node,'line',0)), member='__new__', line=getattr(node,'line',0)),
                    args=[gimple_ctypes.IdentExpr(name=f'_{name}_mcls', line=getattr(node,'line',0)), 
                          gimple_ctypes.StringLiteral(value=name, line=getattr(node,'line',0)),
                          gimple_ctypes.TupleExpr(elements=[base_ident], line=getattr(node,'line',0)),
                          gimple_ctypes.IdentExpr(name=f'_{name}_ns', line=getattr(node,'line',0))],
                    line=getattr(node,'line',0)
                )
                cls_assign = gimple_ctypes.AssignStmt(target=gimple_ctypes.IdentExpr(name=name, line=getattr(node,'line',0)), value=type_new_call, line=getattr(node,'line',0))
                gen._gen_stmt_AssignStmt(cls_assign)
                return
        except Exception:
            pass
    cattrs = gen._class_attrs.get(node.name)
    if not cattrs:
        return
    _ref_attrs = getattr(gen, '_class_ref_attrs', None) or {}
    for field in node.fields:
        if isinstance(field, gimple_ctypes.AssignStmt) \
                and isinstance(field.target, gimple_ctypes.IdentExpr):
            aname = field.target.name
        elif isinstance(field, gimple_ctypes.VarDecl) and field.value is not None:
            aname = field.name
        else:
            continue
        if aname not in cattrs:
            continue
        # A BY-REFERENCE capture of an enclosing local: the class attribute
        # is the local's heap box, not a copy of its value. The enclosing
        # function was made to box the name (`_class_ref_captures`), so the
        # box pointer already exists; install THAT as the per-execution cell
        # (`ctype *` global, pointed at by every instance built here) instead
        # of allocating a fresh cell and storing the current value. The
        # method's `self._cap_n` read then dereferences the box, so it sees
        # the variable's current contents -- Python's late binding.
        if cattrs[aname] in _ref_attrs:
            _src = field.value
            _src_name = ''
            if isinstance(_src, gimple_ctypes.IdentExpr):
                _src_name = _as_str(_src.name)
            # The box exists in the C function this capture was boxed in. For
            # a class written directly in that function, the boxed name is a
            # local (`_boxed_mut_locals`). For a class inside a nested `def`,
            # the class statement is emitted in the LIFTED function, where the
            # name arrives through the closure env: `_gimple_mut_ptr` holds
            # the preloaded BOX POINTER for a by-reference capture (its env
            # field is `T *`), so install that. A name with neither is not a
            # capture here (it is a local of the lifted function); fall
            # through to the ordinary by-value cell for it.
            _box_expr = ''
            if _src_name != '':
                if _src_name in getattr(gen, '_boxed_mut_locals', {}):
                    _box_expr = gen._cname(_src_name)
                else:
                    _box_expr = (getattr(gen, '_gimple_mut_ptr', None)
                                 or {}).get(_src_name) or ''
            if _box_expr != '':
                gen._copy(f"{cattrs[aname]}", f"{_box_expr}")
                continue
        # A per-execution cell (module_gen registration): this execution gets its
        # OWN storage, and the global is pointed at it before the store below, so
        # the store and every class-name read in this call reach it, and the
        # instance built next keeps it. A plain global needs no allocation.
        _cell_t = gmp._cattr_cell_type(gen, cattrs[aname])
        if _cell_t is not None:
            _cp = gen._new_temp(f'{_cell_t} *')
            _cell_h = gen._c_cell_alloc_helper(_cell_t)
            _cell_hd = gen._c_helper_def(_cell_h)
            if _cell_hd:
                # The accessor's definition, once per TU (see `_c_helper_def`).
                gen._elaborated_externs.append(_cell_hd)
                gen._elaborated_externs.append('')
            gen._rt_into(_cp, f"{_cell_h}", [])
            gen._copy(f"{cattrs[aname]}", _cp)
        gen._gen_stmt_AssignStmt(gimple_ctypes.AssignStmt(
            target=gimple_ctypes.MemberExpr(
                obj=gimple_ctypes.IdentExpr(name=node.name, line=node.line),
                member=aname, line=node.line),
            value=field.value, line=node.line))


def _emit_dict_item_del(gen, dict_val: str, index_node, key_pair=None) -> None:
    """`del d[k]` on a dict whose C value is `dict_val` (a `MojoDict *`).
    
    CPython's item deletion: a miss RAISES, unlike `d.pop(k, 0)` (whose miss
    answers the default and made the statement a silent no-op). A bytes key
    lives in its own key domain in the runtime (see `_DictSlot.keykind`), so it
    goes to `mojo_dict_del_item_bytes`; every other key is spelled as text and
    goes to `mojo_dict_del_item`. The two call sites in `_gen_stmt_DelStmt`
    (a statically-typed dict, the dynamic-container dispatch, and the
    dict-subclass `_data` arm) share this so the key-domain decision cannot
    drift between them.
    
    `key_pair` is an ALREADY-LOWERED `(ctype, value)` for the key, for a
    caller that lowered the index expression itself and must not lower it a
    second time — a side-effecting key (`del d[f()]`) would evaluate twice.
    `index_node` is still needed for `_char_to_cstr`'s bool-key spelling even
    when a pair is given."""
    if key_pair is None:
        key_pair = gen.lower_expr(index_node)
    key_type, key_val = key_pair
    if gimple_ctypes.TypeLattice.is_bytes(key_type):
        gen._emit_call('void', '', 'mojo_dict_del_item_bytes',
                       [('MojoDict *', dict_val), ('MojoBytes *', key_val)])
        return
    key_type, key_val = gen._char_to_cstr(key_type, key_val, True, True, index_node)
    gen._emit_call('void', '', 'mojo_dict_del_item',
                   [('MojoDict *', dict_val), (key_type, key_val)])


def _gen_stmt_DelStmt(gen, node):
    """`del a[b]`, `del a[b:c]`, `del a[b], c[d]` — one DelStmt per
    statement, node.targets holding each comma-separated target (see
    fire_compiler.py's DelStmt docstring).

    Previously COMPLETELY unimplemented: gen_stmt's dispatch chain had
    no DelStmt case at all, so it silently fell through to the generic
    "unknown statement dropped" fallback (a bare `/* TODO */` comment,
    no-op). This was flat-out WRONG, not just incomplete, for
    fire_compiler.py's own `_process_nested_tstrings`: its
    `del result[-len(prefix):]` (removing a stray prefix character
    already appended to `result` char-by-char before the scanner
    realized it was actually part of a string literal's prefix) never
    ran once self-hosted, so that prefix character stayed in `result`
    AND the string-with-its-own-prefix got appended right after it —
    e.g. an f-string literal came out as `ff"..."` (the leading `f`
    duplicated) in every self-hosted-compiled program, not just this
    compiler's own source. Root-caused chasing `make bootstrap`'s
    `verify` byte-identity failures back to actual token-level
    corruption (confirmed via a minimal 3-line repro dumped through a
    freshly-built stage2/mojo).

    Only `del container[key-or-slice]` is implemented (list index/slice,
    dict key, or — when the container's real type isn't known until
    runtime, e.g. myinterpreter.py's own generic `del obj[idx]` in
    execute_DelStmt — a runtime dispatch on the actual object, mirroring
    _gen_for_iter's identical boxed-int64_t dict-vs-list dispatch). Bare
    `del name` / `del obj.attr` are NOT reachable anywhere in this
    codebase's own self-hosted closure (grep-confirmed across
    fire_compiler.py/myinterpreter.py/fire.py/mojo_main.py/
    module_loader.py/generated_dispatch.py) and would need much
    broader "this variable/attribute can become undefined" plumbing to
    support correctly in a compiled — not interpreted — target; left as
    an explicit, logged gap rather than silently doing nothing for them
    specifically.
    """
    for target in node.targets:
        # `del frame.f_trace` / `f_trace_lines` / `f_trace_opcodes` in a frame-instrumented module:
        # the runtime decides what a delete means for each (see mojo_frame_del_attr).
        if (isinstance(target, gimple_ctypes.MemberExpr) and len(gen._frames_mods) > 0
                and _as_str(target.member) in FRAME_SETTABLE_IDS):
            _dt_t, _dt_v = gen.lower_expr(target.obj)
            gen._void_call('mojo_frame_del_attr',
                           [('int64_t', gen._to_int64(_dt_t, _dt_v)),
                            ('int64_t', gen._cast('int64_t', f"{FRAME_SETTABLE_IDS[_as_str(target.member)]}"))])
            continue
        # A bare single-slice subscript (`x[a:b]`) parses as a SliceExpr
        # with .obj attached directly, NOT wrapped in a SubscriptExpr —
        # see fire_compiler.py's own `_parse_postfix`: "if len(items) ==
        # 1: if isinstance(only, SliceExpr): only.obj = expr; expr =
        # only" (a single non-slice index DOES still wrap in
        # SubscriptExpr — that path is unaffected). `del result[-len(
        # prefix):]` (this method's own motivating bug) takes exactly
        # this bare-SliceExpr shape, so it must be checked before (not
        # inside) the SubscriptExpr branch below.
        if isinstance(target, gimple_ctypes.SliceExpr):
            ot, ov = gen.lower_expr(target.obj)
            start_v, stop_v = gen._lower_slice_bounds(target)
            # Only lists support slice deletion (a dict has no notion of
            # a slice) — an ambiguous/untracked boxed value is assumed to
            # be a list here, mirroring _lower_slice's own MojoList*
            # branch reasoning for the same ambiguity.
            lp = ov if gimple_ctypes.TypeLattice.is_list(ot) else gen._coerce_to_type(
                'int64_t', 'MojoList *', gen._to_int64(ot, ov))
            gen._rt_void('mojo_list_del_slice', [f"{lp}", f"{start_v}", f"{stop_v}"])
            continue
        if not isinstance(target, gimple_ctypes.SubscriptExpr):
            gimple_ctypes._debug_note('DelStmt target not supported (only container[key]/[slice])',
                        type(target).__name__)
            build.comment(gen, f"/* TODO: del {type(target).__name__} not supported */")
            continue
        # `del globals()[key]` at module scope: a deletion through the module's
        # namespace, not through the snapshot dict `globals()` returns. Must run
        # before the generic subscript path, which would delete from that
        # temporary snapshot and leave the module binding in place (silently).
        # See `emit_infra.lower_module_globals_delitem`.
        if ginf.is_module_globals_call(gen, target.obj):
            ginf.lower_module_globals_delitem(gen, target)
            continue
        ot, ov = gen.lower_expr(target.obj)
        if isinstance(target.index, gimple_ctypes.SliceExpr):
            start_v, stop_v = gen._lower_slice_bounds(target.index)
            lp = ov if gimple_ctypes.TypeLattice.is_list(ot) else gen._coerce_to_type(
                'int64_t', 'MojoList *', gen._to_int64(ot, ov))
            gen._rt_void('mojo_list_del_slice', [f"{lp}", f"{start_v}", f"{stop_v}"])
            continue
        if gimple_ctypes.TypeLattice.is_bytes(ot):
            # `del ba[i]` — bytearray element removal.
            idx_type, idx_val = gen.lower_expr(target.index)
            idx64 = gen._to_int64(idx_type, idx_val)
            gen._rt_void('mojo_bytearray_delitem', [ov, idx64])
            continue
        # Computed once for the chain's dict-subclass arm below — the store
        # arm (`_gen_stmt_AssignStmt`) computes `_dsw_sn` the same way, before
        # its chain.
        _dds_sn = gen._dict_subclass_of(ot)
        if gimple_ctypes.TypeLattice.is_dict(ot):
            _emit_dict_item_del(gen, ov, target.index)
        elif _dds_sn:
            # `del d[k]` on a builtin-`dict` subclass instance: the struct
            # type (`D *`) matches NONE of the container checks below, so this
            # used to fall to the final else and the delete was a SILENT NO-OP
            # (bug:CODEGEN_del_on_dict_subclass_is_noop) — and `del
            # d["missing"]` raised nothing where CPython raises KeyError.
            # Mirror the store arm's shape: the subclass's OWN `__delitem__`
            # (or an inherited one, via the merged-methods view) is protocol
            # dispatch; with no override the delete goes to the hidden `_data`
            # backing store, exactly where the store/read arms write and read.
            # The key is lowered ONCE here — for the dunder probe and, on the
            # no-override path, handed to `_emit_dict_item_del` as a pair —
            # so a side-effecting key evaluates exactly once. CPython's item
            # deletion does NOT consult `__missing__` (that is the READ's
            # protocol), so a miss is a KeyError, not a `"miss"` answer.
            _dds_it, _dds_iv = gen.lower_expr(target.index)
            _dds_r = gmp._lower_struct_subscript_dunder(
                gen, ot, ov, '__delitem__', [(_dds_it, _dds_iv)])
            if _dds_r is None and not gen._struct_defines_method(_dds_sn, '__delitem__'):
                _dds_dp = gen._new_val('MojoDict *', f"{ov}->_data")
                _emit_dict_item_del(gen, _dds_dp, target.index,
                                    key_pair=(_dds_it, _dds_iv))
        elif gimple_ctypes.TypeLattice.is_list(ot):
            idx_type, idx_val = gen.lower_expr(target.index)
            idx64 = gen._to_int64(idx_type, idx_val)
            # mojo_list_delitem, not mojo_list_pop_at: `del t[0]` and
            # `t.pop(0)` remove the same slot but are different Python
            # operations, and CPython refuses them differently on a tuple
            # (TypeError "doesn't support item deletion" vs AttributeError
            # "has no attribute 'pop'"). See mojo_list_delitem's definition.
            gen._emit_call('int64_t', '', 'mojo_list_delitem',
                             [('MojoList *', ov), ('int64_t', idx64)])
        elif gimple_ctypes.TypeLattice.is_int_word_or_voidp(ot):
            # Fully dynamic: the container's real type isn't known until
            # runtime (e.g. myinterpreter.py's `del obj[idx]`, where
            # `obj` is whatever value the INTERPRETED program's own
            # runtime object happens to be) — dispatch on the actual
            # object, mirroring _gen_for_iter's identical boxed-int64_t
            # "for x in <unknown container>:" dict-vs-list branch.
            it64 = gen._to_int64(ot, ov)
            bb_dict = gen._new_bb(); bb_not_dict = gen._new_bb()
            bb_list = gen._new_bb(); bb_after = gen._new_bb()
            isd = gen._call_expr('int', 'mojo_is_registered_dict', [('int64_t', it64)])
            gen._cond_goto(isd, bb_dict, bb_not_dict)
            gen._emit_label(bb_not_dict)
            isl = gen._call_expr('int', 'mojo_is_registered_list', [('int64_t', it64)])
            gen._cond_goto(isl, bb_list, bb_after)
            gen._emit_label(bb_dict)
            dp = gen._coerce_to_type('int64_t', 'MojoDict *', it64)
            _emit_dict_item_del(gen, dp, target.index)
            gen._goto(bb_after)
            gen._emit_label(bb_list)
            lp = gen._coerce_to_type('int64_t', 'MojoList *', it64)
            lidx_type, lidx_val = gen.lower_expr(target.index)
            lidx64 = gen._to_int64(lidx_type, lidx_val)
            # mojo_list_delitem, matching the statically-typed branch above
            # — this is still `del x[i]`, not `x.pop(i)`.
            gen._emit_call('int64_t', '', 'mojo_list_delitem',
                             [('MojoList *', lp), ('int64_t', lidx64)])
            gen._goto(bb_after)
            gen._emit_label(bb_after)
        else:
            gimple_ctypes._debug_note('DelStmt subscript on unsupported container type', ot)
            build.comment(gen, f"/* TODO: del on {ot} not supported */")


def _resolve_dotted_case_pattern(gen, subj_type: str, pattern):
    """`case .NAME:` as `S.NAME` against a struct-typed subject, or None.

    `.NAME` is Mojo's type-relative spelling of `S.NAME`, where `S` is the type
    of the matched value. This path knows that type: `subj_type` is the
    subject's C pointer type (`S *`, e.g. `self` in a method of `S`), and when
    `S` declares `NAME` as a struct-level comptime alias (`comptime NAME =
    Self(0)`), the spelled-out reading is the one the source means, and the
    arm is the ordinary `subject == S.NAME` that the value path lowers. That
    `==` is `S.__eq__` (see `_user_eq_struct` in emit_exprs.py), which is the
    comparison Mojo's `case` makes.

    None when the subject is not a struct with that alias, or the struct has no
    `__eq__` to compare by. The caller then keeps the refusal, because a `==`
    with nothing to call would be the pointer comparison.
    """
    sname = gimple_exprtypes._struct_name_of(subj_type) if gimple_ctypes.TypeLattice.ends_in_star(subj_type) else None
    if not sname or pattern.path not in gen._struct_comptime_aliases.get(sname, {}):
        return None
    if '__eq__' not in gen._struct_method_names.get(sname, ()):
        return None
    return gimple_ctypes.MemberExpr(obj=gimple_ctypes.IdentExpr(name=sname),
                                    member=pattern.path)


def _is_python_source(gen) -> bool:
    return gimple_ctypes.is_python_source(gen)


def _flatten_or_patterns(patterns) -> list:
    """`[A | B, C]` -> `[A, B, C]`: the alternatives of every `|` or-pattern, in order."""
    out: list = []
    for pat in patterns:
        _flatten_or_pattern_into(pat, out)
    return out


def _flatten_or_pattern_into(pat, out: list) -> None:
    if isinstance(pat, gimple_ctypes.BinaryOp) and pat.op == '|':
        _flatten_or_pattern_into(pat.left, out)
        _flatten_or_pattern_into(pat.right, out)
    else:
        out.append(pat)



def _pattern_class_struct_name(gen, func):
    """Resolve the struct name a class pattern's constructor names, or None."""
    if isinstance(func, gimple_ctypes.IdentExpr):
        return _as_str(func.name)
    if isinstance(func, gimple_ctypes.MemberExpr):
        # e.g. module.Class or pkg.mod.Class: best-effort last component.
        return _as_str(getattr(func, 'member', '') or '') or None
    return None


def _collect_structdefs(coll, seen: set, out: list) -> None:
    """Append every `StructDef` in `coll` to `out`, in walk order.

    The collector behind `_iter_structdefs`. It is a module-level function
    taking its state as parameters, not a generator nested in another
    function: a nested generator that reads an enclosing-scope variable is a
    shape the coroutine path cannot compile (it has no capture model for
    one), so the self-host closure emitted a weak stub named `_yield_from`
    for it and the compiled compiler skipped every call under it. No
    generator is needed here at all — `out` is appended as the walk
    proceeds.
    """
    if not coll:
        return
    # dict module_name -> stmts
    if isinstance(coll, dict):
        for v in coll.values():
            _collect_structdefs(v, seen, out)
        return
    try:
        for s in coll:
            if isinstance(s, gimple_ctypes.StructDef):
                sid = id(s)
                if sid in seen:
                    continue
                seen.add(sid)
                out.append(s)
    except TypeError:
        return


def _iter_structdefs(gen):
    """Yield StructDef objects visible to this generator, best-effort."""
    seen = set()
    found = []
    for name in ('_module_stmts', 'module_stmts', '_all_transitive_stmts_ordered',
                 '_all_struct_defs', 'all_struct_defs', 'stmts', '_stmts',
                 '_parsed_stmts', '_root_stmts'):
        _collect_structdefs(getattr(gen, name, None), seen, found)
    # Also scan any list-valued attrs that look like stmt lists as last resort.
    try:
        for k, v in list(getattr(gen, '__dict__', {}).items()):
            if isinstance(v, list) and v and isinstance(v[0], (gimple_ctypes.StructDef,)):
                _collect_structdefs(v, seen, found)
    except Exception:
        pass
    for s in found:
        yield s


def _structdef_for_name(gen, name):
    if not name:
        return None
    for s in _iter_structdefs(gen):
        if _as_str(getattr(s, 'name', '')) == name:
            return s
    return None


def _extract_match_args_from_structdef(gen, sd, n_given, cname):
    """Return (names, explicit_or_dataclass) or (None, reason)."""
    if sd is None:
        # Fallback: if generator already knows it as a dataclass-like struct via
        # field types, we cannot safely synthesize explicit __match_args__ here.
        # But we can try comptime aliases stored on gen.
        ca_all = getattr(gen, '_struct_comptime_aliases', {}) or {}
        ca = ca_all.get(cname, {}) if cname else {}
        if '__match_args__' in ca:
            val = ca['__match_args__']
            if isinstance(val, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)):
                names = []
                ok = True
                for el in getattr(val, 'elements', []) or []:
                    if isinstance(el, gimple_ctypes.StringLiteral):
                        names.append(el.value)
                    else:
                        ok = False
                        break
                if ok:
                    return names, 'explicit'
            return None, 'nonliteral'
        # dataclass heuristic from struct_field_types when decorators unknown: refuse,
        # as we cannot prove init-order vs __match_args__ without StructDef.
        if cname and cname in getattr(gen, 'struct_field_types', {}):
            # try to detect dataclass via known decorator tables
            decs = None
            for attr in ('_struct_decorators', 'struct_decorators'):
                dmap = getattr(gen, attr, None) or {}
                if cname in dmap:
                    decs = dmap[cname]
                    break
            if decs is not None:
                decs_s = [str(d) for d in decs]
                if 'dataclass' in decs_s or '@dataclass' in decs_s:
                    # Use declaration order from struct_field_types.
                    fields = list((getattr(gen, 'struct_field_types', {}) or {}).get(cname, {}).keys())
                    # Cannot prove init=False for dataclass fields without StructDef.
                    return None, 'unknown'
            # No explicit __match_args__ known
            return None, 'missing'
        return None, 'unknown'
    # Explicit __match_args__ = ('x', 'y') as class-level assignment in fields/body.
    for f in getattr(sd, 'fields', []) or []:
        if isinstance(f, gimple_ctypes.AssignStmt):
            tgt = getattr(f, 'target', None)
            if isinstance(tgt, gimple_ctypes.IdentExpr) and tgt.name == '__match_args__':
                val = getattr(f, 'value', None)
                if isinstance(val, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)):
                    names = []
                    ok = True
                    for el in getattr(val, 'elements', []) or []:
                        if isinstance(el, gimple_ctypes.StringLiteral):
                            names.append(el.value)
                        else:
                            ok = False
                            break
                    if ok:
                        return names, 'explicit'
                    return None, 'nonliteral'
                return None, 'nonliteral'
    # comptime alias form
    ca = getattr(sd, 'comptime_aliases', None) or {}
    if '__match_args__' in ca:
        val = ca['__match_args__']
        if isinstance(val, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)):
            names = []
            ok = True
            for el in getattr(val, 'elements', []) or []:
                if isinstance(el, gimple_ctypes.StringLiteral):
                    names.append(el.value)
                else:
                    ok = False
                    break
            if ok:
                return names, 'explicit'
        return None, 'nonliteral'
    # dataclass: synthesize from __init__-participating fields in declaration order.
    decs = [str(d) for d in (getattr(sd, 'decorators', []) or [])]
    # also check gen decorator maps
    if not (('dataclass' in decs) or ('@dataclass' in decs)):
        for attr in ('_struct_decorators', 'struct_decorators'):
            dmap = getattr(gen, attr, None) or {}
            if cname and cname in dmap:
                decs2 = [str(d) for d in dmap[cname]]
                if 'dataclass' in decs2 or '@dataclass' in decs2:
                    decs = decs2
                    break
    if 'dataclass' in decs or '@dataclass' in decs:
        names = []
        for f in getattr(sd, 'fields', []) or []:
            if isinstance(f, gimple_ctypes.VarDecl):
                fname = getattr(f, 'name', None)
                if fname is None:
                    continue
                # If compiler cannot prove init=False, refuse rather than guess.
                if getattr(f, 'init', True) is False:
                    continue
                names.append(_as_str(fname))
            elif isinstance(f, gimple_ctypes.AssignStmt):
                tgt = getattr(f, 'target', None)
                if isinstance(tgt, gimple_ctypes.IdentExpr):
                    tname = _as_str(tgt.name)
                    if tname.startswith('__') and tname.endswith('__'):
                        continue
                    names.append(tname)
        # CPython's __match_args__ is the __init__ signature: base-class
        # attributes of a NON-dataclass base and `field(init=False, ...)`
        # fields are not in it. The `sd.fields` walk above sees the merged
        # layout (base attributes first — the `Node.context` shape), so
        # filter against the same provenance table the constructor path
        # uses (module_gen's `_struct_noninit_fields`), or `case
        # parser.InstDef(name)` binds the base slot instead of the first
        # real init field.
        _nif = getattr(gen, '_struct_noninit_fields', None)
        if _nif is not None and cname in _nif:
            _excl = _nif[cname]
            if _excl:
                _excl_set = set()
                for _en in _excl:
                    _excl_set.add(_as_str(_en))
                _names2 = []
                for _nm in names:
                    if _nm not in _excl_set:
                        _names2.append(_nm)
                names = _names2
        return names, 'dataclass'
    # No __match_args__ and not dataclass
    return None, 'missing'


def _resolve_class_match_args(gen, func, args, line):
    """Return list of attribute names to bind for positional class subpatterns."""
    n = len(args)
    cname = _pattern_class_struct_name(gen, func)
    sd = _structdef_for_name(gen, cname) if cname else None
    names, reason = _extract_match_args_from_structdef(gen, sd, n, cname)
    display = cname or formal_model.spelled(func)
    if reason == 'unknown' or reason == 'nonliteral':
        raise formal_model.CodegenError(
            f"cannot resolve __match_args__ for '{display}' in class pattern "
            f"(needed for {n} positional sub-pattern{'s' if n != 1 else ''})")
    if reason == 'missing':
        raise formal_model.CodegenError(
            f"TypeError: {display}() accepts 0 positional sub-patterns ({n} given)")
    if n > len(names):
        raise formal_model.CodegenError(
            f"TypeError: {display}() accepts {len(names)} positional sub-pattern{'s' if len(names) != 1 else ''} ({n} given)")
    return names[:n]


def _mapping_pattern_refuse(gen, top_pattern, match_case):
    raise formal_model.CodegenError(formal_model.match_pattern_refusal(
        "mapping pattern", formal_model.spelled(top_pattern),
        getattr(gen, 'function_name', '<module>'),
        getattr(top_pattern, 'line', 0) or getattr(match_case, 'line', 0) or 0))


def _pattern_test_bail(gen, ctype, cval, fail_bb):
    cv = gen._ensure_bool_cond(ctype, cval)
    build.cond_br(gen, f'!{cv}', fail_bb)


def _pattern_is_literal_key(node) -> bool:
    if isinstance(node, (StringLiteral, IntLiteral, FloatLiteral,
                         BoolLiteral, NoneLiteral)):
        return True
    return (isinstance(node, UnaryOp)
            and isinstance(getattr(node, 'operand', None),
                           (IntLiteral, FloatLiteral)))


def _mapping_pattern_bind(gen, bindings, seen, name, ctype, cval,
                          top_pattern, match_case):
    if name == '_':
        return
    if name in seen:
        raise formal_model.CodegenError(
            f"multiple assignments to name '{name}' in pattern")
    seen.add(_as_str(name))
    bindings.append((name, ctype, cval))


def _match_mapping_value(gen, subj_ref, subj_type, subpat, fail_bb,
                         bindings, seen, top_pattern, match_case):
    """Test one mapping-pattern VALUE sub-pattern against the temp
    `subj_ref`, bailing to `fail_bb` on mismatch and recording captures in
    `bindings` (name, ctype, value-name) for the caller to copy out only once
    every test of the whole pattern has passed: CPython retains no binding
    from a case whose pattern (or nested key test) failed."""
    if isinstance(subpat, IdentExpr):
        # Bare name (incl. `_`): a capture, never a comparison (PEP 634).
        _mapping_pattern_bind(gen, bindings, seen, _as_str(subpat.name),
                              subj_type, _as_str(subj_ref.name),
                              top_pattern, match_case)
        return
    if isinstance(subpat, DictExpr):
        _match_mapping_dict(gen, subj_ref, subj_type, subpat, fail_bb,
                            bindings, seen, top_pattern, match_case)
        return
    if isinstance(subpat, CallExpr):
        # Class pattern `str(x)` / `list(x)` / `int()`: an isinstance test
        # on the value, with an optional single bare-name capture.
        args = getattr(subpat, 'args', []) or []
        if (getattr(subpat, 'kwargs', []) or len(args) > 1
                or not isinstance(getattr(subpat, 'func', None),
                                  (IdentExpr, MemberExpr))):
            _mapping_pattern_refuse(gen, top_pattern, match_case)
        isn = CallExpr(func=IdentExpr(name='isinstance'),
                       args=[subj_ref, subpat.func])
        ict, icv = gen._lower_builtin_isinstance(isn)
        _pattern_test_bail(gen, ict, icv, fail_bb)
        if args:
            a0 = args[0]
            if not isinstance(a0, IdentExpr):
                _mapping_pattern_refuse(gen, top_pattern, match_case)
            _mapping_pattern_bind(gen, bindings, seen, _as_str(a0.name),
                                  subj_type, _as_str(subj_ref.name),
                                  top_pattern, match_case)
        return
    if (isinstance(subpat, (StringLiteral, IntLiteral, FloatLiteral,
                            BoolLiteral, NoneLiteral, MemberExpr,
                            DottedLiteral))
            or (isinstance(subpat, UnaryOp)
                and isinstance(getattr(subpat, 'operand', None),
                               (IntLiteral, FloatLiteral)))):
        ct, cv = gen.lower_expr(BinaryOp(op='==', left=subj_ref,
                                         right=subpat))
        _pattern_test_bail(gen, ct, cv, fail_bb)
        return
    _mapping_pattern_refuse(gen, top_pattern, match_case)


def _match_mapping_dict(gen, subj_ref, subj_type, pattern, fail_bb,
                        bindings, seen, top_pattern, match_case):
    """Lower one `{"k": sub, ...}` mapping pattern: the subject must be a
    dict carrying every key, each value matching its sub-pattern. Extra
    subject keys are allowed (PEP 634). Unsupported sub-shapes refuse by
    name rather than lowering as a dict-display equality."""
    if getattr(pattern, 'struct_fields', None):
        _mapping_pattern_refuse(gen, top_pattern, match_case)
    _statically_dict = gimple_ctypes.TypeLattice.is_dict(_as_str(subj_type))
    if not _statically_dict:
        try:
            _statically_dict = bool(gen._dict_subclass_of(_as_str(subj_type)))
        except Exception:
            _statically_dict = False
    if not _statically_dict:
        isn = CallExpr(func=IdentExpr(name='isinstance'),
                       args=[subj_ref, IdentExpr(name='dict')])
        ict, icv = gen._lower_builtin_isinstance(isn)
        _pattern_test_bail(gen, ict, icv, fail_bb)
    for _k, _v in (getattr(pattern, 'pairs', None) or []):
        if _k is None or not _pattern_is_literal_key(_k):
            _mapping_pattern_refuse(gen, top_pattern, match_case)
        pt, pv = gen.lower_expr(BinaryOp(op='in', left=_k, right=subj_ref))
        _pattern_test_bail(gen, pt, pv, fail_bb)
        vt, vv = gen.lower_expr(SubscriptExpr(obj=subj_ref, index=_k))
        _match_mapping_value(gen, IdentExpr(name=vv), vt, _v, fail_bb,
                             bindings, seen, top_pattern, match_case)


def _match_capture_decl_type(gen, name, src_type):
    """The C type a match capture's FIRST declaration takes.

    The capture's own lowered type (`src_type`) alone truncates a later
    rebind to a wider or different kind -- the capture is final at its
    declaration (`match 7: case v: v = 3000000000` declared `int v`).
    A plain local instead declares the function-wide joined type from
    `_infer_local_var_types` (which now joins the capture binding and
    the arm bodies' rebinds the same way), so the capture declares that
    hint when there is one. A name bound to more than one kind has no
    single C type at all: it declares the `int64_t` box, and its capture
    store is boxed by kind (`_match_capture_store`), exactly like a
    plain mixed local's stores."""
    if ginf.mixed_box_name(gen, name):
        return 'int64_t'
    _inferred = getattr(gen, '_inferred_var_types', None) or {}
    _hint = (_inferred.get(gen.current_func_name, {}) or {}).get(name)
    if _hint:
        return _as_str(_hint)
    return src_type


def _match_capture_store(gen, name, value_node, src_type, src_v):
    """`(src_type, src_v)` ready to store into capture `name`: boxed by
    kind when the name is a box-holding (mixed-kind) local, unchanged
    otherwise. Mirrors the assignment arm's `box_mixed_store` call."""
    if ginf.mixed_box_name(gen, name):
        _bv, _bt = ginf.box_mixed_store(gen, value_node, src_type, src_v, name)
        return _bt, _bv
    return src_type, src_v


def _match_bound_names(gen):
    """The names a bare pattern name reads as a VALUE rather than a
    capture: locals declared so far, globals, parameters, and the
    builtin type spellings. One implementation, shared by the comptime
    fast path's capture test (`_match_stmt_const_arm`) and the runtime
    lowering's classifier bound set in `_gen_stmt_MatchStmt`."""
    _bound = set(getattr(gen, 'var_types', set()) or ())
    _bound |= set(getattr(gen, '_global_var_types', {}).keys())
    _bound |= set(getattr(gen, '_own_global_var_types', {}).keys())
    _bound |= set(getattr(gen, 'func_param_names', []) or ())
    _bound |= {'Int', 'UInt', 'Int8', 'UInt8', 'Int16', 'UInt16', 'Int32', 'UInt32', 'Int64', 'UInt64',
               'Float16', 'Float32', 'Float64', 'Bool', 'String', 'NoneType', 'type'}
    return _bound


def _match_stmt_const_arm(gen, node):
    """Decide a `match` at compile time, or decline to.

    The comptime fast path's whole job is to emit the ONE body the
    runtime lowering would emit for a constant subject (the
    `comptime __match dtype:` shape), so its contract is a proof, not
    a heuristic: return the matched case node only when the arm is
    proven (every earlier case proven non-matching, this case's
    pattern proven matching with no binding to make, its guard proven
    true or absent); return None only when every case is proven
    non-matching; anything else -- a capture (which binds, and the
    fast path binds nothing), a class pattern, a pattern or guard the
    folder cannot decide, a dotted pattern over a non-dtype subject --
    returns False and the caller falls through to the runtime
    lowering, which is the one implementation of those shapes.

    Two pieces of evidence are deliberately NOT trusted:

    - `_comptime_propagated` names. `_comptime_vals` mixes true
      comptime bindings with the post-store cache of RUNTIME locals
      (`n = 7` records n=7; a later non-constant rebind never deletes
      the record), so a propagated name is neither a compile-time
      subject nor compile-time pattern evidence -- the same
      conservative decline `_eval_const_int_fold` makes (BUG-2026-035).
      The subject and every pattern/guard fold against the bindings
      MINUS those names.
    - A case body's own guess. The pre-fix fast path skipped whatever
      it could not classify and its no-match fallback emitted the
      first wildcard arm, which is how `case v:` in front of `case _:`
      printed the wildcard arm for every constant subject spelling and
      an undecidable guard printed the wildcard arm for both guard
      values (measured 2026-12-13; pin
      `test_match_comptime_fastpath.py`).

    Value patterns are decided by the folder's own `subject ==
    pattern` fold over the subject SPELLING, not by comparing two
    folded constants: that fold is the arm that compares DType
    spellings by name, so `DType.float32` against `.float16` folds
    False where the raw markers `('DType', 'float32')` and `('.',
    'float16')` would merely differ and the pre-fix permissive
    first-dotted-wins matched the wrong case.
    """
    try:
        import mojo.middle.comptime as _comptime_mod
        _all_bindings = getattr(gen, '_comptime_vals', {}) or {}
        _propagated = getattr(gen, '_comptime_propagated', None) or ()
        _bindings = {}
        for _k in _all_bindings:
            if _k in _propagated or _as_str(_k) in _propagated:
                continue
            _bindings[_k] = _all_bindings[_k]
        _subj_const = _comptime_mod.eval_const(node.subject, _bindings)
        if _subj_const is None:
            return False
        _bound = _match_bound_names(gen)
        _subj_is_dtype = _comptime_mod._is_dtype_value(_subj_const) or (
            isinstance(_subj_const, tuple) and len(_subj_const) == 2
            and _subj_const[0] == '.')
        for _mc in getattr(node, 'cases', []) or []:
            _patterns = _flatten_or_patterns(getattr(_mc, 'patterns', []) or [])
            _matched = False
            for _pat in _patterns:
                if isinstance(_pat, gimple_ctypes.IdentExpr):
                    if _pat.name == '_':
                        _matched = True
                        break
                    if _pat.name not in _bound:
                        # Capture: irrefutable, and it BINDS the subject.
                        # The fast path emits a body and binds nothing,
                        # so this arm is the runtime lowering's.
                        return False
                elif isinstance(_pat, gimple_ctypes.DottedLiteral):
                    if not _subj_is_dtype:
                        # `.NAME` over a non-dtype const subject: the
                        # runtime lowering resolves it against the
                        # subject's struct type or refuses it by name.
                        # Guessing here would silence that refusal.
                        return False
                elif isinstance(_pat, gimple_ctypes.CallExpr) or isinstance(_pat, gimple_ctypes.DictExpr):
                    # Class patterns bind captures / test isinstance;
                    # mapping patterns are refused by name. Both belong
                    # to the runtime lowering (or its refusal).
                    return False
                elif isinstance(_pat, gimple_ctypes.BinaryOp) and _pat.op in ('as', '|'):
                    return False
                _fold = _comptime_mod.eval_const(
                    gimple_ctypes.BinaryOp(op='==', left=node.subject, right=_pat),
                    _bindings)
                if _fold is None:
                    return False
                if _fold:
                    _matched = True
                    break
            if not _matched:
                continue
            if getattr(_mc, 'guard', None) is not None:
                _g = _comptime_mod.eval_const_bool_state(
                    getattr(_mc, 'guard'), _bindings)
                if _g == 0:
                    # CONST_FALSE: this arm cannot run; next case.
                    continue
                if _g != 1:
                    # CONST_UNKNOWN: the runtime guard decides.
                    return False
            return _mc
        return None
    except Exception:
        return False


def _gen_stmt_MatchStmt(gen, node):
    """`match subject: case p1: ... case p2, p3: ... case _: ...`

    Switch-style equality dispatch (see fire_compiler.py's MatchStmt
    docstring for why this isn't full structural pattern matching):
    lowered as a chain of one `if (subject == p) goto arm; else goto next;`
    block per pattern (no `||`/`&&`: not valid GIMPLE), reusing the existing `==` lowering
    (_lower_BinaryOp already knows how to compare strings via
    mojo_str_eq/strcmp vs. plain value equality for everything else)
    rather than duplicating that type dispatch here. The subject is
    lowered exactly once, up front, into a temp — each pattern comparison
    references that temp via a synthetic IdentExpr rather than re-lowering
    `node.subject`, since re-lowering would re-evaluate it (with side
    effects) once per pattern."""
    # Try to resolve as comptime match first (e.g. comptime match dtype:).
    # `_match_stmt_const_arm` returns the one proven arm (emit its body
    # only), None when no arm can match (emit nothing), or False to
    # decline to the runtime lowering below -- the one implementation of
    # captures, class patterns, guards and every undecidable shape.
    _const_arm = _match_stmt_const_arm(gen, node)
    if _const_arm is not False:
        if _const_arm is not None:
            _bscope = ginf._open_block_scope(gen)
            for _s in getattr(_const_arm, 'body', []) or []:
                gen.gen_stmt(_s)
            ginf._close_block_scope(gen, _bscope)
        return

    # The pattern classifier and its refusal sentences come from
    # `formal.diagnostics` (the module-level `formal_model` import at the
    # top of this file), NOT `formal.model`: importing the 50,000-line
    # model here put all of it in the self-host closure.

    subj_type, subj_v = gen.lower_expr(node.subject)
    if subj_v not in gen.var_types:
        # `lower_expr` hands back literal TEXT for a literal subject
        # (`7`, `1.5`, ...), and the synthetic IdentExpr below would
        # re-read that text as an undeclared variable -- `(int64_t)0
        # /* ct param or undeclared: 7 */`, so `match 7: case 7 if x > 0:`
        # compared 0 == 7 and took the wildcard arm (measured 2026-12-13;
        # the comptime fast path used to mask it by guessing that arm).
        # Materialize the subject into a temp, once, as any other
        # multiply-read operand is. A declared temp/local subject keeps
        # its name: the dict read-source record the bare-capture arm
        # propagates is keyed by that word.
        subj_v = gen._new_val(subj_type, subj_v)
    subj_ref = gimple_ctypes.IdentExpr(name=subj_v)

    bb_merge = gen._new_bb()
    case_bbs = [gen._new_bb() for _ in node.cases]
    next_check_bb = gen._new_bb() if node.cases else bb_merge
    gen._goto(f"{next_check_bb}")
    for i, match_case in enumerate(node.cases):
        gen._emit_label(next_check_bb)
        has_more = i + 1 < len(node.cases)
        next_check_bb = gen._new_bb() if has_more else bb_merge

        # The gimple path must decide per-pattern: wildcard (_) is always true
        # and ends the pattern list; bare bound name is a comparison; bare
        # unbound name is a capture (assign subject and irrefutable); structural
        # patterns are refused by name.
        #
        # Each pattern is its own test block: `if (test) goto arm; else goto
        # <next pattern>`. `||` / `&&` on a condition are not GIMPLE, and a
        # `__GIMPLE` body (every struct method, closure and lifted body) is
        # checked as GIMPLE. A guard is its own block after the patterns, so it
        # runs only once a pattern matched. A wildcard or capture is
        # irrefutable and ends the pattern list.
        guard_bb = gen._new_bb() if match_case.guard is not None else None
        arm_bb = guard_bb if guard_bb is not None else case_bbs[i]
        patterns = match_case.patterns
        # In a Python source `case A | B | C:` is an OR-PATTERN (PEP 634): the arm runs when the
        # subject matches any alternative. The parser reads it as the `|` operator, so the leaves
        # are flattened into the alternatives of a comma list (`case A, B, C:`), which is exactly
        # what this chain already tests one block at a time.
        patterns = _flatten_or_patterns(patterns)
        if not patterns:
            gen._goto(f"{next_check_bb}")
        for j, pattern in enumerate(patterns):
            fail_bb = gen._new_bb() if j + 1 < len(patterns) else next_check_bb
            # `.NAME` against a struct-typed subject resolves against that type
            # here, before the formal model's refusal below, which has no type.
            if isinstance(pattern, gimple_ctypes.DottedLiteral):
                _resolved = _resolve_dotted_case_pattern(gen, subj_type, pattern)
                if _resolved is None:
                    # Unresolved `.NAME` (no struct alias, or no `__eq__` to make
                    # the arm a comparison): lowering it as a value would compare
                    # the subject with nothing, so it is refused by name.
                    raise formal_model.CodegenError(formal_model.match_pattern_refusal(
                        'enum pattern', formal_model.spelled(pattern),
                        getattr(gen, 'function_name', '<module>'),
                        getattr(pattern, 'line', 0) or getattr(match_case, 'line', 0) or 0))
                pattern = _resolved
            # Ask the formal model whether this pattern is allowed here.
            _bound = _match_bound_names(gen)
            kind = formal_model.match_pattern_kind(pattern, _bound)
            if kind == "class pattern (type test)":
                # `case C():` or positional-capture-only `case C(x):` — isinstance
                # guard; positional args bind from C.__match_args__ (CPython).
                isinstance_node = gimple_ctypes.CallExpr(
                    func=gimple_ctypes.IdentExpr(name="isinstance"),
                    args=[subj_ref, pattern.func],
                )
                ict, icv = gen._lower_builtin_isinstance(isinstance_node)
                cv = gen._ensure_bool_cond(ict, icv)
                args = getattr(pattern, 'args', []) or []
                if args:
                    _dup = formal_model.class_pattern_duplicate_capture(pattern)
                    if _dup is not None:
                        raise formal_model.CodegenError(
                            f"multiple assignments to name '{_dup}' in pattern")
                    # Only bind when the isinstance guard holds: bail to fail_bb
                    # otherwise, so the attribute read never runs on a non-instance.
                    build.cond_br(gen, f'!{cv}', fail_bb)
                    _ma_names = _resolve_class_match_args(gen, pattern.func, args,
                                                          getattr(pattern, 'line', 0) or getattr(match_case, 'line', 0) or 0)
                    for _ma_i, subpat in enumerate(args):
                        cname = getattr(subpat, 'name', None)
                        attr_name = _ma_names[_ma_i]
                        if cname is not None and cname != '_':
                            _attr_node = gimple_ctypes.MemberExpr(obj=subj_ref, member=attr_name)
                            at, av = gen.lower_expr(_attr_node)
                            if cname not in gen.var_types:
                                gen._declare_var(_as_str(cname),
                                                 _match_capture_decl_type(gen, cname, at))
                            _cat, _cav = _match_capture_store(gen, cname, _attr_node, at, av)
                            gen._safe_coerce_emit(_cat, _var_spelling(gen, cname, _cat), _cav,
                                                  gen._cname(cname))
                            # A positional capture REBINDS the name to a
                            # lowered value that is never a copy of a
                            # recorded `d[k]` read, so both per-name dict
                            # records must not survive it -- the same
                            # propagate-or-clear rule the assignment, with
                            # leaf, for-target and walrus binds take.
                            # Un-cleared, every consumer plus the repr
                            # answered off the OLD entry (measured
                            # 2026-12-13, reference-compiled vs CPython:
                            # `x = d["f"]; match o: case C(x): if x:` printed
                            # falsy and `print(x)` printed False for the
                            # captured 7; `n = d["n"]` re-read the entry for
                            # `x is None`). The store goes through the
                            # C-keyword rename and the record is keyed by
                            # the name, which is what the consumers present.
                            _note_dict_read_src(gen, cname, av)
                            # The bool-evidence record, as at the bare
                            # capture below: a bool field captured into an
                            # int-typed local must still print `True`.
                            _record_bool_valued(gen, cname, _attr_node)
                    gen._goto(f"{arm_bb}")
                    cv = None
            elif kind == "mapping pattern":
                # `case {"k": sub, ...}:` — PEP 634 mapping pattern (the
                # Lib/pdb.py `_PdbServer` protocol dispatch). The subject
                # must be a dict carrying every key; each value is tested
                # against its sub-pattern (capture / literal / class test /
                # nested mapping). Captures are copied only on the
                # fallthrough past every test, so a failed case binds
                # nothing, as CPython does. Unsupported sub-shapes refuse
                # by name from `_match_mapping_dict`.
                _mbindings = []
                _mseen = set()
                _match_mapping_dict(gen, subj_ref, subj_type, pattern,
                                    fail_bb, _mbindings, _mseen, pattern,
                                    match_case)
                for _cname, _cat, _cav in _mbindings:
                    if _cname not in gen.var_types:
                        gen._declare_var(_cname,
                                         _match_capture_decl_type(gen, _cname, _cat))
                    gen._safe_coerce_emit(
                        _cat, _var_spelling(gen, _cname, _cat),
                        _cav, _cname)
                gen._goto(f"{arm_bb}")
                cv = None
            elif kind in formal_model.MATCH_REFUSED_KINDS:
                # Emit a refusal error message and raise.
                raise formal_model.CodegenError(formal_model.match_pattern_refusal(
                    kind, formal_model.spelled(pattern),
                    getattr(gen, 'function_name', '<module>'),
                    getattr(pattern, 'line', 0) or getattr(match_case, 'line', 0) or 0))
            elif kind == "wildcard":
                # Irrefutable, binds nothing.
                gen._goto(f"{arm_bb}")
                break
            elif kind == "capture":
                # Unbound bare name: assign subject to it, then this arm always
                # runs (the pattern list stops here). The formal emitter's
                # _lower_one_case has already bound this name in its local set,
                # but this path declares the C local itself: without the
                # declaration the store below emitted `y = _t;` for a name the
                # function never declares, so `match o: case y:` failed to
                # gimplify ("'y' undeclared", measured 2026-12-13). The store
                # goes through the C-keyword rename, and the capture is a
                # name binding like any other: it takes the same
                # propagate-or-clear rule as the assignment/walrus stores, so
                # `match d["f"]: case y: if y:` re-reads the entry the
                # subject's recorded read describes instead of testing the
                # box's address.
                if pattern.name not in gen.var_types:
                    gen._declare_var(pattern.name,
                                     _match_capture_decl_type(gen, pattern.name, subj_type))
                _cst, _csv = _match_capture_store(gen, pattern.name, node.subject,
                                                  subj_type, subj_v)
                gen._safe_coerce_emit(
                    _cst, _var_spelling(gen, pattern.name, _cst),
                    _csv, gen._cname(pattern.name))
                _note_dict_read_src(gen, pattern.name, subj_v)
                # The bool-evidence record every other name binding takes
                # (the assignment/VarDecl/augassign stores all call
                # `_record_bool_valued`): a bool-valued subject whose
                # lowering type is a plain int word -- a `True`/`False`
                # literal, a `bool(x)` call, a local rebound from int to a
                # bool -- captures into an int local, and without the mark
                # the repr consumers format that `1`/`0` as an int where
                # `print` of the subject itself says `True`/`False`
                # (measured 2026-12-14). The declaration keeps the lowered
                # (wide) type, so a later rebind of the capture widens and
                # clears the mark by the assignment rule, exactly as a
                # plain bool local's does.
                _record_bool_valued(gen, pattern.name, node.subject)
                gen._goto(f"{arm_bb}")
                break
            else:
                # 'name' or 'value': compare subject with pattern via ==.
                ct, cv = gen.lower_expr(gimple_ctypes.BinaryOp(op='==', left=subj_ref, right=pattern))
                cv = gen._ensure_bool_cond(ct, cv)
            if cv is not None:
                gen._cond_goto(f"{cv}", f"{arm_bb}", f"{fail_bb}")
            if j + 1 < len(patterns):
                gen._emit_label(fail_bb)
        if guard_bb is not None:
            gen._emit_label(guard_bb)
            gt, gv = gen.lower_expr(match_case.guard)
            gv = gen._ensure_bool_cond(gt, gv)
            gen._cond_goto(f"{gv}", f"{case_bbs[i]}", f"{next_check_bb}")

    for i, match_case in enumerate(node.cases):
        gen._emit_label(case_bbs[i])
        _bscope = ginf._open_block_scope(gen)
        for s in match_case.body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
        gen._goto(bb_merge)

    gen._emit_label(bb_merge)


def _gen_stmt_WhileStmt(gen, node):
    if node.else_body:
        for _le_st in desugar_loop_else(node):
            gen.gen_stmt(_le_st)
        return
    _flow_saved = dict(getattr(gen, '_flow_none_state', {}) or {})
    bb_cond  = gen._new_bb()
    bb_body  = gen._new_bb()
    bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    cond_type, cond_v = gen.lower_expr(node.condition)
    _cond_val0 = cond_v
    cond_v = gen._ensure_bool_cond(cond_type, cond_v)
    # Freed behind the truthiness read, in the condition block itself: the
    # loop jumps back to bb_cond, so each iteration's fresh temp is freed
    # by its own iteration's free.
    ginf.free_fresh_read_operand(gen, node.condition, cond_type, _cond_val0)
    gen._cond_goto(f"{cond_v}", bb_body, bb_after)
    gen._loop_depth += 1
    gen._emit_label(bb_body, f'count(guessed_local({10 ** gen._loop_depth}))')
    gen.loop_stack.append((bb_cond, bb_after))
    gen._flow_none_state = dict(_flow_saved)
    gen._gen_loop_body(node.body)
    _body_end_state = dict(getattr(gen, '_flow_none_state', {}) or {})
    gen.loop_stack.pop()
    gen._loop_depth -= 1
    gen._goto(bb_cond)
    gen._emit_label(bb_after)
    # Join: keep None on any path (zero or more iterations).
    _merged = dict(_flow_saved)
    for _k, _v in _body_end_state.items():
        if _v is True:
            _merged[_k] = True
    gen._flow_none_state = _merged


def _gen_stmt_MultiAssignStmt(gen, node):
    vtype, v = gen.lower_expr(node.value)
    for target in node.targets:
        if isinstance(target, gimple_ctypes.IdentExpr):
            tname = target.name
            _track_pointer_actual_type(gen, tname, 'int64_t', v, vtype,
                                       rhs_is_none=gen._is_none_literal(node.value))
            # A chained assignment's IdentExpr target(s) can be a real
            # GLOBAL exactly like _gen_stmt_AssignStmt's single-target
            # case (either via an explicit `global x` inside a real
            # function, or as a genuine module-level/script statement
            # during _gen_toplevel) — this loop used to treat EVERY
            # IdentExpr target as a plain local unconditionally,
            # regardless of whether Phase 1.7/the global-declaration
            # scan already knows it's a real module global. That was
            # silently "safe" only by accident, back when a chained-
            # assignment-only global was invisible to those scans too
            # (so nothing else expected it to be a global either) —
            # now that both scans recognize such globals (see
            # bugs/hard/CODEGEN_multi_assign_local_var_type_not_
            # inferred.md), skipping this check meant a global boxed
            # as int64_t at the C level (e.g. a MojoDict*/MojoList*
            # global not in _dispatch_names) got its real pointer
            # value written into a plain LOCAL variable declared
            # straight as the semantic pointer type instead of the
            # struct field's actual boxed-int64_t C type — "assignment
            # to 'int64_t' from 'MojoDict *' makes integer from
            # pointer without a cast" at the field's OTHER (correctly-
            # routed) write/read sites, or a value invisible to any
            # other function reading the same name as a global.
            # Mirrors _gen_stmt_AssignStmt's own two global-write
            # branches exactly (same field-ref construction, same
            # _global_c_decl_types coercion, same dict/list/actual-type
            # propagation), falling back to the ordinary local-variable
            # path below only when neither applies. Always targets THIS
            # module's own struct directly (self._current_module_ctx),
            # not `_global_to_module.get(tname)` — see
            # _gen_stmt_AssignStmt's identical branch for why.
            if ginf.bare_write_targets_global(gen, tname):
                # Same routing as _gen_stmt_AssignStmt's branch above: a
                # declared/toplevel store or the BUG-2026-018 read-then-write
                # parity shape lands on this module's globals struct; a
                # write-only bare-name binding stays a local.
                safe_module = gimple_ctypes._c_field_name(gen._current_module_ctx or "root")
                field_ref = f"_{safe_module}_globals.{gimple_ctypes._c_field_name(tname)}"
                gtype = gen._global_dst_ctype(tname)
                _gvt, _gv = ginf.number_global_store(gen, tname, gtype, vtype, v)
                gen._safe_coerce_emit(_gvt, gtype, _gv, field_ref)
                if gimple_ctypes.TypeLattice.is_dict(vtype):
                    if v in gen._dict_val_types:
                        gen._dict_val_types[tname] = gen._dict_val_types[v]
                        if v in gen._dict_nested_val_types:
                            gen._dict_nested_val_types[tname] = gen._dict_nested_val_types[v]
                elif gimple_ctypes.TypeLattice.is_list(vtype):
                    if v in gen._elem_types:
                        _elem_put(gen, tname, gen._elem_types[v])
                        if v in gen._nested_elem_types:
                            gen._nested_elem_types[tname] = gen._nested_elem_types[v]
                continue
            if gen._in_toplevel_gen and tname in gen._global_var_types:
                safe_module = gimple_ctypes._c_field_name(gen._current_module_ctx or "root")
                field_ref = f"_{safe_module}_globals.{gimple_ctypes._c_field_name(tname)}"
                gtype = gen._global_dst_ctype(tname)
                _gvt, _gv = ginf.number_global_store(gen, tname, gtype, vtype, v)
                gen._safe_coerce_emit(_gvt, gtype, _gv, field_ref)
                if gimple_ctypes.TypeLattice.is_dict(vtype):
                    if v in gen._dict_val_types:
                        gen._dict_val_types[tname] = gen._dict_val_types[v]
                        if v in gen._dict_nested_val_types:
                            gen._dict_nested_val_types[tname] = gen._dict_nested_val_types[v]
                elif gimple_ctypes.TypeLattice.is_list(vtype):
                    if v in gen._elem_types:
                        _elem_put(gen, tname, gen._elem_types[v])
                        if v in gen._nested_elem_types:
                            gen._nested_elem_types[tname] = gen._nested_elem_types[v]
                if gimple_ctypes.TypeLattice.ends_in_star(vtype) and v in gen._actual_types:
                    gen._actual_types[tname] = gen._actual_types[v]
                elif v in gen._actual_types:
                    gen._actual_types[tname] = gen._actual_types[v]
                continue
            if tname not in gen.var_types:
                # Same whole-body-type hint _assign_target already consults
                # for a single-target assignment's first declaration: this
                # function-wide pre-pass joins the types of EVERY assignment
                # to this name, so a chained `CRC = compress_size =
                # file_size = 0` whose later statements reassign a wider
                # value (`file_size = 0xffffffff`, ZipInfo.FileHeader)
                # declares the locals int64_t instead of the bare RHS
                # literal's C `int` -- which -fgimple then rejects outright
                # ("non-trivial conversion in 'integer_cst'") at the wider
                # reassignment rather than silently truncating. Declaring
                # from the raw RHS type here (ignoring the hint) was exactly
                # the drift bugs/hard/CODEGEN_multi_assign_local_var_type_
                # not_inferred.md's single-target fix predated.
                hint = gen._inferred_var_types.get(gen.current_func_name, {}).get(tname) \
                    if hasattr(gen, '_inferred_var_types') else None
                gen._declare_var(tname, hint or vtype)
            dst = _elem_name(gen.var_types[tname])
            gen._safe_coerce_emit(vtype, dst, v, gen._write_dest(tname))
        elif isinstance(target, gimple_ctypes.MemberExpr):
            ot, ov = gen.lower_expr(target.obj)
            # `cls.__slot_names__ = value` etc. as ONE of a chained
            # assignment's targets (`slotnames = cls.__slot_names__ =
            # []`) — mirrors _gen_stmt_AssignStmt's single-target
            # MemberExpr branch's own opaque-object/fixed-runtime-
            # struct dispatch (bugs/hard/CODEGEN_dynamic_attribute_on_
            # generic_object.md): this loop previously had NEITHER
            # check at all, so a chained assignment onto an opaque
            # `cls`/`self` value (Sub-case A/B) or a fixed-layout
            # runtime struct like MojoBoundMethod (Sub-case C) always
            # fell straight to the raw `->field = v` write below,
            # regardless of `ot` — confirmed via this doc's own minimal
            # repro (`slotnames = cls.__slot_names__ = []`, a chained
            # assignment), which reached exactly this path.
            if gimple_ctypes.TypeLattice.is_int_word_or_voidp(ot):
                member_str = target.member
                key_slit = gen._intern_string(gimple_ctypes._c_escape(member_str))
                key_tmp = gen._new_val('char *', f"{key_slit}")
                v64 = ginf.dispatch_store_word(gen, _as_str(member_str), vtype, v)
                obj64 = gen._to_int64(ot, ov)
                vp_tmp = gen._cast('void *', obj64)
                gen._emit_call('void', '', '_mojo_dispatch_setattr',
                                [('void *', vp_tmp), ('char *', key_tmp), ('int64_t', v64)])
                continue
            sn = gimple_exprtypes._struct_name_of(ot)
            if (sn in gimple_ctypes._FIXED_RUNTIME_STRUCT_NAMES
                    and target.member not in gen.struct_field_types.get(sn, {})):
                member_str = target.member
                key_slit = gen._intern_string(gimple_ctypes._c_escape(member_str))
                key_tmp = gen._new_val('char *', f"{key_slit}")
                v64 = ginf.dispatch_store_word(gen, _as_str(member_str), vtype, v)
                obj64 = gen._to_int64(ot, ov)
                vp_tmp = gen._cast('void *', obj64)
                gen._emit_call('void', '', '_mojo_dispatch_setattr',
                                [('void *', vp_tmp), ('char *', key_tmp), ('int64_t', v64)])
                continue
            if gen._is_except_as_member_target(target.obj):
                # Chained-assignment analogue (`slotnames = err.filename
                # = value`) of the caught-exception-object case in
                # _gen_stmt_AssignStmt — see
                # `_is_except_as_member_target`/`self._except_as_names`.
                gen._emit_dynattr_setattr_dispatch(target.member, vtype, v, ot, ov)
                continue
            op = '->' if '*' in _as_str(ot) else '.'
            # Coerce to the field's real declared C type (mirrors
            # _gen_stmt_AssignStmt's single-target MemberExpr branch just
            # above) instead of emitting a raw, uncoerced `->field = v`.
            # A chained assign to a struct field whose declared type
            # differs from the RHS's type (e.g. `self.k = self.ck =
            # compile_keymap(...)` where the field is boxed as a
            # generic 'int' but the call result is int64_t/a pointer)
            # otherwise produces a direct type-mismatched store that
            # gcc's -fgimple frontend rejects outright ("invalid
            # conversion in gimple call"/assignment) — not merely a
            # warning, a hard compile failure.
            field_type = gen.struct_field_types.get(sn, {}).get(target.member, vtype)
            # Nullable-receiver guard: the chained-assignment twin of the
            # identical check in _gen_stmt_AssignStmt's MemberExpr branch
            # just above — a padded `zip_longest` slot is a NULL struct
            # pointer on the short sequence's extra iterations, and a raw
            # `output->field = v` there is a segfault where CPython raises
            # AttributeError (`input.peek = output.peek = True` is a
            # MultiAssignStmt, which is why this branch needed its own copy).
            if (isinstance(target.obj, gimple_ctypes.IdentExpr)
                    and target.obj.name in getattr(gen, "_nullable_ptrs", ())
                    and '*' in _as_str(ot)):
                _nul = gen._new_temp('void *')
                gen._cast_into(_nul, 'void *', ov)
                _msg2 = "'NoneType' object has no attribute '" + target.member + "'"
                _isnull2 = gen._bool_not('void *', f"{_nul}")
                _bb_raise2 = gen._new_bb()
                _bb_after2 = gen._new_bb()
                gen._cond_goto(_isnull2, _bb_raise2, _bb_after2)
                gen._emit_label(_bb_raise2)
                gen._rt_void('mojo_raise_attribute_error', [gen._intern_string(_msg2)])
                gen._emit_label(_bb_after2)
            _nvt, _nv = ginf.number_field_store(gen, sn, target.member, vtype, v)
            gen._safe_coerce_emit(_nvt, field_type, _nv, f"{ov}{op}{gimple_ctypes._safe_field(target.member)}")
            gimple_ctypes.presence_set_emit(gen, gen._struct_name_owner.get(sn), target.member, ov, op)
        elif isinstance(target, gimple_ctypes.SubscriptExpr):
            ot, obj_v = gen.lower_expr(target.obj)
            it2, idx_v = gen.lower_expr(target.index)
            if gimple_ctypes.TypeLattice.is_list(ot):
                elem = gen._elem_of(obj_v)
                vtype, v = _opt_elem_value(gen, vtype, v, elem)
                suf  = _list_store_suffix(gen, vtype, elem, v)
                idx64 = ginf.index_int64(gen, idx_v)
                ev_cast = gen._cast_for_list(vtype, v, suf)
                _note_list_store_kinds(gen, obj_v, elem, vtype, v, suf)
                gen._rt_void(f"mojo_list_set_{suf}", [obj_v, f"{idx64}", ev_cast])
            elif gimple_ctypes.TypeLattice.is_dict(ot):
                _, key_tmp = gen._char_to_cstr(it2, idx_v, True, True)
                gen._emit_dict_int_value_store(obj_v, 'char *', key_tmp,
                                              vtype, v, node.value)
            elif gimple_ctypes.TypeLattice.is_int_word(ot):
                actual_type = gen._get_actual_type(ot, obj_v)
                # Same read/write-symmetry rule as the other two subscript
                # stores in this file (see the AssignStmt branch's comment):
                # an opaque container is a dict only when its resolved type
                # says so or the KEY is string-shaped, never merely because
                # the container's type is unknown.
                _idx_is_str2 = ((gimple_ctypes.TypeLattice.is_str(it2) or gimple_ctypes.TypeLattice.is_cstr(it2))
                                or gimple_ctypes.TypeLattice.is_cstr(gen._get_actual_type(it2, idx_v)))
                if not (gimple_ctypes.TypeLattice.is_dict(actual_type)
                        or (_idx_is_str2 and not (gimple_ctypes.TypeLattice.is_set(actual_type) or gimple_ctypes.TypeLattice.is_list(actual_type)))):
                    ip = gen._new_temp('int64_t')
                    gen._cast_into(ip, 'int64_t', obj_v)
                    lp = gen._coerce_to_type('int64_t', 'MojoList *', ip)
                    idx64 = gen._cast('int64_t', idx_v)
                    elem = gen._elem_of(obj_v) or 'int64_t'
                    vtype, v = _opt_elem_value(gen, vtype, v, elem)
                    suf = _list_store_suffix(gen, vtype, elem, v)
                    ev_cast = gen._cast_for_list(vtype, v, suf)
                    _note_list_store_kinds(gen, obj_v, elem, vtype, v, suf)
                    gen._rt_void(f"mojo_list_set_{suf}", [lp, f"{idx64}", ev_cast])
                else:
                    ip = gen._new_temp('int64_t')
                    gen._cast_into(ip, 'int64_t', obj_v)
                    dp = gen._coerce_to_type('int64_t', 'MojoDict *', ip)
                    _, key_tmp2 = gen._char_to_cstr(it2, idx_v, True, True)
                    gen._emit_dict_int_value_store(dp, 'char *', key_tmp2,
                                                  vtype, v, node.value)
            elif gimple_ctypes.TypeLattice.ends_in_star(ot) and gimple_exprtypes._struct_name_of(ot) not in gen.struct_field_types:
                # Raw C pointer: use _mojo_at_ helper (GIMPLE doesn't allow
                # ptr arithmetic) — mirrors _gen_stmt_AugAssignStmt's
                # equivalent branch, which this one was missing entirely,
                # falling through to plain (invalid in strict GIMPLE)
                # subscript syntax for a genuine buffer pointer (e.g.
                # `buf[i] = src[i] = 2` once alloc[UInt8] correctly
                # returns uint8_t * instead of a boxed int64_t).
                if not gen._emit_struct_subscript_write(obj_v, ot, idx_v, v, vtype):
                    elem_t = gimple_ctypes._elem_type(ot)
                    cn = gimple_ctypes._c_id(elem_t)
                    gen._ptr_helpers_needed.add(elem_t)
                    idx64 = ginf.index_int64(gen, idx_v)
                    ptr_t = gen._cast(ot, obj_v)
                    addr = gen._rt_call(ot, f"_mojo_at_{cn}", [f"{ptr_t}", f"{idx64}"])
                    v_cast = gen._new_temp(elem_t)
                    gen._safe_coerce_emit(vtype, elem_t, v, v_cast)
                    build.assign(gen, f'*{addr}', f'{v_cast}')
            elif (isinstance(ot, str)
                  and ot in gimple_ctypes._DTYPE_SCALAR_CTYPES
                  and not gimple_ctypes.TypeLattice.is_word(ot)):
                # Scalar-erased SIMD/Scalar lane WRITE, mirroring the read arm
                # in `_lower_subscript` (and for the same reason: a scalar has
                # no legal Mojo subscript, so this is a lane of the erased
                # value). The erased value IS the lane, so assign the slot
                # instead of emitting `scalar[i] = x`, which gcc rejects with
                # "subscripted value is neither array nor pointer nor vector".
                # Every dtype C type takes this arm, not just the floats.
                if vtype == ot:
                    gen._copy(obj_v, v)
                else:
                    _wv = gen._new_temp(ot)
                    gen._safe_coerce_emit(vtype, ot, v, _wv)
                    gen._copy(obj_v, _wv)
            elif not gen._emit_struct_subscript_write(obj_v, ot, idx_v, v, vtype):
                build.assign(gen, f'{obj_v}[{idx_v}]', f'{v}')
        else:
            pass  # complex multi-assign target: no-op


def _range_neg_one():
    """`-1` as `UnaryOp('-', IntLiteral(1))`, NOT `IntLiteral(-1)`:
    `_gen_for_range` special-cases the UnaryOp form for a negative step, and a
    bare negative IntLiteral lowers to invalid `-fgimple` C ("expected
    expression before '-' token")."""
    return gimple_ctypes.UnaryOp('-', gimple_ctypes.IntLiteral(1))


def _range_minus_one(e):
    """`e - 1`, for `reversed(range(...))`'s rewritten bounds."""
    return gimple_ctypes.BinaryOp('-', e, gimple_ctypes.IntLiteral(1))


def _gen_stmt_ForStmt(gen, node):
    # A loop with an `else` clause: desugared to a flag + the loop + `if flag: else-body` (see
    # loops_shared.desugar_loop_else). No loop lowering emitted the clause, so it was dropped.
    if node.else_body:
        for _le_st in desugar_loop_else(node):
            gen.gen_stmt(_le_st)
        return
    # A PARENTHESISED SINGLE NAME — `for (a) in b:` — is one binding, spelled
    # `'(a)'` by the parser, while the 1-tuple `for (a,) in b:` is `'(a,)'` and
    # DOES unpack (fire_compiler.py's "Unpacking-target representation"; see
    # CODEGEN_for_loop_target_one_tuple_vs_paren_single_name). Peel the
    # redundant parens HERE, once, so every `_gen_for_*` below — and every
    # `_declare_var` they call — sees a bare C identifier for a one-name
    # target.
    #
    # Normalizing at the entry rather than in each lowering is the point: each
    # of them used to answer "is this target a group?" with its own
    # `startswith('(')` test, and that test cannot see the trailing comma, so
    # it read `for (a,) in ...` as a one-name target too. With the parens gone
    # by the time they run, `for_target_is_tuple` is the only thing any of them
    # has to know, and it is the one that knows about the comma.
    #
    # Idempotent, so a module compiled twice (as an import and again inline)
    # lands on the same target both times.
    if isinstance(node.target, str) and not for_target_is_tuple(node.target):
        node.target = for_target_single_name(node.target)
    node.iterable = template_items(gen, node.iterable)
    # The loop REBINDS every target name to iteration elements -- values that
    # are never copies of a recorded `d[k]` read -- so a record the name
    # carried from an earlier binding cannot survive the loop: the consumers
    # would re-read the old entry for a name that has moved off (measured
    # 2026-12-12: `x = d["f"]; for x in [1, 2]: pass; if x:` printed the
    # re-read entry where CPython prints the element's answer, and
    # `print(x)` printed the entry instead of the element). This is the one
    # point before any path binds, so every for path (range / enumerate /
    # zip / zip_longest / generic / unrolled / regex) is covered, and any
    # record a path itself makes for element reads -- made after this --
    # stands. A starred leaf binds its name without the star.
    for _drt in for_target_names(node.target):
        _note_dict_rebind(gen, _drt[1:].strip() if _drt.startswith('*') else _drt)
    # `for i in reversed(range(...))` — rewrite to an equivalent descending
    # `range(...)` ForStmt and take the fast integer-loop path, instead of
    # `_lower_builtin_reversed` (which only materializes list/str/bytes and
    # otherwise refuses — `range` isn't a first-class value here). Covers
    # `reversed(range(n))` / `reversed(range(a, b))` and the step==1
    # 3-arg form; any other step falls through to the generic path.
    _riter = node.iterable
    if (isinstance(_riter, gimple_ctypes.CallExpr)
            and isinstance(_riter.func, gimple_ctypes.IdentExpr)
            and _riter.func.name == 'reversed'
            and not gen._locally_binds_name('reversed')
            and len(_riter.args) == 1
            and isinstance(_riter.args[0], gimple_ctypes.CallExpr)
            and isinstance(_riter.args[0].func, gimple_ctypes.IdentExpr)
            and _riter.args[0].func.name == 'range'):
        _rng = _riter.args[0]
        # Module-level builders, not `_IL = gimple_ctypes.IntLiteral` aliases
        # called from lambdas: a CLASS bound to a local is a value the
        # compiled path does not model (`_IL` lowered to 0, so the lambdas
        # called address 0), and whether such a lambda captured the alias at
        # all differed between the reference and the compiled compiler.
        _ra = _rng.args
        _new_args = None
        if len(_ra) == 1:
            _new_args = [_range_minus_one(_ra[0]), _range_neg_one(), _range_neg_one()]
        elif len(_ra) == 2:
            _new_args = [_range_minus_one(_ra[1]), _range_minus_one(_ra[0]), _range_neg_one()]
        elif len(_ra) == 3 and isinstance(_ra[2], gimple_ctypes.IntLiteral) and _ra[2].value == 1:
            _new_args = [_range_minus_one(_ra[1]), _range_minus_one(_ra[0]), _range_neg_one()]
        if _new_args is not None:
            _desc = gimple_ctypes.ForStmt(
                node.target,
                gimple_ctypes.CallExpr(gimple_ctypes.IdentExpr('range'), _new_args),
                node.body,
                getattr(node, 'else_body', None))
            gen._gen_for_range(_desc)
            return
    if (isinstance(node.iterable, gimple_ctypes.CallExpr) and
            isinstance(node.iterable.func, gimple_ctypes.IdentExpr) and
            node.iterable.func.name == 'range'):
        gen._gen_for_range(node)
    elif (isinstance(node.iterable, gimple_ctypes.CallExpr) and
            isinstance(node.iterable.func, gimple_ctypes.IdentExpr) and
            node.iterable.func.name == 'enumerate'):
        gen._gen_for_enumerate(node)
    elif (isinstance(node.iterable, gimple_ctypes.CallExpr) and
            isinstance(node.iterable.func, gimple_ctypes.IdentExpr) and
            node.iterable.func.name == 'zip' and
            not gen._locally_binds_name('zip')):
        # Transactional, same pattern as the zip_longest attempt below: any
        # shape `_gen_for_zip` can't prove supported raises, we roll back
        # whatever it emitted, and fall through to the generic path.
        body_mark, decls_mark = len(gen.body_lines), len(gen.decls)
        scope_mark = len(gen._scope_live)
        try:
            gen._gen_for_zip(node)
            return
        except Exception as e:
            del gen.body_lines[body_mark:]
            del gen.decls[decls_mark:]
            # `_gen_for_zip` claims its fresh operands for the statement's end;
            # the lines that registered them are gone, so drop the claims too.
            ginf.truncate_scope_live(gen, scope_mark)
            gimple_ctypes._debug_note('zip lowering failed, falling back', e)
        gen._gen_for_iter(node)
    elif (isinstance(node.iterable, gimple_ctypes.CallExpr) and
            isinstance(node.iterable.func, gimple_ctypes.MemberExpr) and
            node.iterable.func.member == 'zip_longest' and
            isinstance(node.iterable.func.obj, gimple_ctypes.IdentExpr) and
            node.iterable.func.obj.name == 'itertools' and
            not gen._locally_binds_name('itertools')):
        # Transactional: roll back any partially-emitted lines/decls if the
        # shape turns out unsupported partway, then fall through to the
        # pre-existing generic path unchanged (same pattern as
        # _gen_for_iter's regex-finditer attempt above).
        body_mark, decls_mark = len(gen.body_lines), len(gen.decls)
        try:
            gen._gen_for_zip_longest(node)
            return
        except ZipLongestFillRefusal:
            # NOT rolled back and NOT fallen back from. The generic path drops
            # the loop and emits `mojo_unsupported_iter`, so a program prints
            # nothing and exits 0 — a wrong answer with no diagnostic, which is
            # what the shape this exception names used to produce: a padded
            # `double` slot read `0.0` where CPython says `None`, and a
            # `fillvalue` of the wrong type was stored in a slot of another and
            # printed its own bits. The message is the answer for a shape this
            # model cannot represent, so it reaches the build rather than a
            # loop that never runs. Every OTHER failure still falls back: this
            # one class is a decision, the rest are gaps in the narrowing.
            raise
        except Exception as e:
            del gen.body_lines[body_mark:]
            del gen.decls[decls_mark:]
            gimple_ctypes._debug_note('zip_longest lowering failed, falling back', e)
        gen._gen_for_iter(node)
    else:
        gen._gen_for_iter(node)


def _loop_continue_bb(gen) -> str:
    """The innermost loop's continue target (basic-block label). The `->
    str` return annotation is load-bearing for the self-hosted compiler:
    `loop_stack`'s `(str, str)` tuple element type does not survive the
    struct-field `.append`, so a bare `loop_stack[-1][0]` read is typed
    int64_t and an f-string interpolation of it emits the label pointer's
    integer value (`goto 37359235440;`). Coercing on return through this
    declared `char *` restores it — the label really is a char* string."""
    return gen.loop_stack[-1][0]


def _loop_break_bb(gen) -> str:
    """The innermost loop's break target — see `_loop_continue_bb`."""
    return gen.loop_stack[-1][1]


def _emit_try_loop_exit_exc_pops(gen) -> None:
    """Everything a `break`/`continue` owes the `try` regions it jumps out
    of: one `mojo_exc_pop()` per exited protected region, plus that region's
    `finally` body when it has one.

    A `try` counts when its entry `len(loop_stack)` is >= the current depth
    (the loop it jumps out of was already open at try-entry; a loop opened
    INSIDE the try stays put and needs no pop). Replaces the
    `gen._emit = intercepted_emit` nested closure in `_gen_stmt_TryStmt`,
    which the self-hosted backend did not run — `mojo.mojo`'s REPL loop
    silently lost the `mojo_exc_pop()` before a `break`/`continue` inside a
    `try`.

    The `finally` hop is the other half of real Python's rule that a
    `finally` runs on EVERY way out of the `try` — including `break` and
    `continue`. It was missing: `for i in ...: try: ... break ...
    finally: release()` skipped the release entirely, and the pop-only
    behavior is why `g.close()`-style cleanup vanished on that path too.
    Emitted AFTER all the pops (so an exception raised by a `finally` body
    propagates outward rather than being caught by the `try` it is leaving,
    matching CPython) and innermost-region-first (nested `try`/`finally`
    blocks unwind inside-out)."""
    if not gen.loop_stack:
        return
    _npops = 0
    _exited: list = []
    _depth = len(gen.loop_stack)
    for _i, _d in enumerate(gen._try_loop_protect):
        if _depth <= _d:
            _npops += 1
            _exited.append(_i)
    for _i in range(_npops):
        gen._rt_void('mojo_exc_pop', [])
    # Innermost first: the regions are recorded outermost-first.
    _bodies = getattr(gen, '_try_finally_bodies', None) or []
    for _i in reversed(_exited):
        if _i < len(_bodies) and _bodies[_i]:
            _bscope = ginf._open_block_scope(gen)
            for _s in _bodies[_i]:
                gen.gen_stmt(_s)
            ginf._close_block_scope(gen, _bscope)


def _gen_stmt_BreakStmt(gen, node):
    if gen.loop_stack:
        ginf.emit_loop_exit_frees(gen)
        _emit_try_loop_exit_exc_pops(gen)
        gen._goto(f"{gen._loop_break_bb()}")
    else:
        # Skip emitting comment to avoid GIMPLE global-passing issues
        pass


def _gen_stmt_ContinueStmt(gen, node):
    if gen.loop_stack:
        ginf.emit_loop_exit_frees(gen)
        _emit_try_loop_exit_exc_pops(gen)
        gen._goto(f"{gen._loop_continue_bb()}")
    else:
        # Skip emitting comment to avoid GIMPLE global-passing issues
        pass


def _free_discarded_call_result(gen, call_node, lowered):
    """Free what a bare, value-discarding statement call returned, when the
    lowering PROVED the result is a value nothing else can reference.

    `lowered` is the `(ctype, value)` pair the call lowering returned. The
    guard is mandatory, not defensive: `owned_free_fn_for` answers for a C
    TYPE (`char *` -> `free`, a list type -> `mojo_list_free`), not for this
    value, so asking it directly would free a BORROWED result — a parameter,
    a container a name already owns, a string literal's pool entry. Every
    statement-call route that produces a value temp lowers through this
    (the fresh-returning bare call, the `next`/`list`/`tuple`/builtin arms,
    and the method-call fall-through), and each would otherwise repeat the
    test. A `void` result lowers to `('void', '')`, which the guard declines.
    `free_fresh_container` forgets the value, so a later consumer cannot free
    it a second time.
    """
    _ctype, _val = lowered
    if ginf.is_fresh_container_operand(gen, call_node, _val):
        ginf.free_fresh_container(gen, _val, _ctype)


def _gen_stmt_ExprStmt(gen, node):
    if isinstance(node.value, gimple_ctypes.CallExpr) and isinstance(node.value.func, gimple_ctypes.IdentExpr):
        raw_name = gen._ident_call_name(node.value.func)
        # CPython's argument-binding errors, on the ONE call path that never
        # reaches `_lower_named_call` (a bare value-discarding statement call).
        # The arguments are lowered first, in source order, because Python
        # evaluates them before it binds; the raise then longjmps to the
        # enclosing try frame, so `try: f(1, 2) except TypeError:` runs
        # (funcs/29). Same helper and same rules as the value path.
        _bind_msg = ggc._direct_call_binding_message(gen, raw_name, node.value)
        if _bind_msg:
            for _ba in (node.value.args or []):
                gen.lower_expr(_ba)
            for _bk, _bv in (getattr(node.value, 'kwargs', None) or []):
                gen.lower_expr(_bv)
            ggc._emit_binding_type_error(gen, _bind_msg)
            return
        # `constrained(cond, msg)` in statement position: this bare-call fast
        # path never reaches _lower_call, so route through the shared
        # compile-time checker before any other statement lowering.
        _constrained_res = ggc._try_lower_constrained(gen, node.value)
        if _constrained_res:
            return
        # A bare, value-discarding call to a function this module's own
        # ownership analysis proved returns a BRAND-NEW container/string
        # (`make()` where `make` builds and returns a list). The general
        # path at the bottom of this function hands `_emit_call` an EMPTY
        # result slot, so the result was not even named, let alone freed —
        # `make ();`, a per-call leak of everything such a function built.
        # The value path binds the result and records it in `gen._fresh_vals`
        # (`gimple_codegen._lower_call`), so route there and release what it
        # produced. The guard is `_lower_call`'s own local-shadow test, for
        # the same reason: a local/parameter named like the module function
        # is a different value (a function pointer), whose result the
        # analysis says nothing about.
        if raw_name in gen._fresh_returning and raw_name not in gen.var_types:
            _free_discarded_call_result(gen, node.value,
                                        gen._lower_call(node.value))
            return
        # A bare call to a GENERIC function with inferred parameters
        # (`invalid(Foo())`, no bracket): the instantiation is decided by
        # `_lower_call`'s `_elaborate_generic_call` arm, which this
        # statement fast path never reaches. Without this the call fell to
        # the generic call-building path below as a plain extern named
        # after the template (`invalid (_t1);`), which links against a
        # weak "unavailable in compiled mode" stub: the program built, ran,
        # and silently skipped the call -- including a call whose
        # instantiation the elaborator REJECTS (bugs/
        # DIAGNOSTICS_formatting_modular-part5: invalid_downcast_error.mojo
        # built clean instead of reporting the missing witness table).
        # Locally-bound names are excluded: a parameter or local shadowing
        # the template is an ordinary call.
        #
        # SIBLING generics (monomorphize.instantiate's `generic_paths`) need
        # the same routing: inside an isolated instantiation TU a bare call
        # to a sibling of the instantiated module (`_sort`'s body calling
        # `_insertion_sort(span, cmp_fn)` in std.builtin.sort) is not in
        # `_imported_generics` — it is in `_sibling_generic_paths`, which
        # is only ever non-empty inside such a TU — and without this it
        # falls to the weak stub below, silently skipping the real helper.
        # The SHADOW test is a REAL shadow (a local/param of this body, this
        # module's own top-level def, a module-level global value) — NOT
        # `gen._locally_binds_name`, which also answers True for a name this
        # module's own `from M import f` brought in (`_own_imported_func_home`).
        # An imported generic is not a shadow of itself, and treating it as one
        # meant this fast path could never elaborate an imported generic called
        # bare in statement position (measured: `sort(p)` and std.memory's
        # `unsafe_memcpy(dest=…, src=…, count=…)`, both emitted as bare
        # variadic-extern calls nothing defines).
        #
        # `_carry`: only a compile that CAN carry the instance object is routed
        # here — link mode (its `_link_objects` reach the driver) and an
        # elaborated instantiation unit (whose caller links its dependencies).
        # The single-unit in-process path cannot deliver an instance, and
        # routing its statement calls here was measured to turn six stdlib
        # modules red (gcc errors in the elaborated call's text), so it keeps
        # the stub it always had.
        _carry = bool(getattr(gen, 'link_imports', False)
                      or getattr(gen, '_is_elaborated_instantiation', False))
        _stmt_gen_name = node.value.func.name
        _stmt_shadowed = (_stmt_gen_name in gen.var_types
                          or _stmt_gen_name in getattr(gen, '_local_top_level_func_names', ())
                          or _stmt_gen_name in getattr(gen, '_global_var_types', {}))
        if (_stmt_gen_name in gen._imported_generics
                or _stmt_gen_name in (getattr(gen, '_sibling_generic_paths', None) or {})) \
                and _carry and not _stmt_shadowed:
            gen._lower_call(node.value)
            return
        # The single-unit half of that routing: the instance object cannot
        # be carried here (see `_carry` above), so the call keeps its stub
        # lowering -- but a PROVEN bound violation is a diagnostic, not an
        # emission, and checking it costs nothing when the call is valid.
        # `_check_bare_generic_call_bounds` lowers nothing and declines
        # every unprovable shape silently (moco_4400: `needs_iterator(s)`
        # with `s: S[NotMovable]`).
        if (_stmt_gen_name in gen._imported_generics
                or _stmt_gen_name in (getattr(gen, '_sibling_generic_paths', None) or {})) \
                and not _stmt_shadowed:
            gen._check_bare_generic_call_bounds(node.value)
        # A bare, value-discarding call to an offloaded DEVICE function.
        # This handler has its own fast path for statement-position calls and
        # never reaches _lower_call, so without this the launch hook only
        # fired for calls in value position and the ordinary
        # `kernel(a, b, out, n)` line silently became a weak stub call.
        if raw_name in getattr(gen, '_device_kernels', ()):
            ggc._lower_device_launch(gen, node.value)
            return
        if raw_name == 'print':
            gen._gen_print(node.value.args, node.value.kwargs)
            return
        # `dealloc(ThinAllocation(unsafe_owned_ptr=p).unsafe_with_layout(..))`
        # as a statement: this fast path never reaches _lower_call.
        if raw_name == 'dealloc' and gen._lower_dealloc_thin_allocation(node.value) is not None:
            return
        # `typing.cast(type, value)` as a bare statement: CPython discards
        # its result here too, so only the value argument is evaluated for
        # its side effects — the statement-level twin of _lower_call's
        # identical interception (this fast path never reaches _lower_call,
        # so without this the call would still bind to the weak "unavailable
        # in compiled mode" stub). See emit_infra.is_typing_cast_call.
        if ginf.is_typing_cast_call(gen, node.value):
            gen.lower_expr(node.value.args[1])
            return
        # std.collections `check_bounds` as a bare statement: this fast
        # path never reaches `_lower_call`, so route through the shared
        # call-site lowering before the generic direct-call path below
        # binds the weak "unavailable in compiled mode" stub -- the
        # statement-level twin of `_lower_call`'s identical interception
        # (see `emit_calls._lower_check_bounds_call`).
        if ggc._lower_check_bounds_call(gen, node.value):
            return
        # `write_sequence_to(writer, element_fn)` as a statement, same reason.
        if ggc._lower_write_sequence_to(gen, node.value):
            return
        # `fut.add_done_callback(cb)` / `.remove_done_callback(cb)` as a
        # bare statement (the async-body hook in gimple_gen_coro lowers
        # the method call to this 2-arg `__mojo_future_*` shim call). The
        # generic call-building path below would pad the missing 3rd
        # argument (the callable-kind tag) with a literal 0, mis-invoking
        # a bound-method / closure callback as a bare function pointer.
        # Route to the shared handler that derives the tag from the
        # lowered C type of the callback value -- the statement-level twin
        # of _lower_call's identical interception.
        if (raw_name in ('__mojo_future_add_done_callback',
                         '__mojo_future_remove_done_callback')
                and len(node.value.args) == 2):
            ggc._lower_future_done_callback(gen, node.value)
            return
        # Step B: a bare, value-DISCARDING call to a supported compiled
        # async function (`f()` with no assignment/use of the result) —
        # construct (`<base>_start`) and immediately destroy, WITHOUT
        # ever calling mojo_async_schedule_ready/_run_until_complete, so
        # the coroutine is never actually scheduled and its body never
        # runs — see _lower_call's async branch (the value-CONSUMING
        # counterpart) for the full rationale; this is the one place
        # this narrow step's "calling f() must not run the body
        # immediately" correctness bar is genuinely observable from
        # Mojo source (see test_gimple_async_runner.py's laziness test).
        # A nested async closure (see the identical, value-CONSUMING
        # case in _lower_call) called as a bare, value-discarding
        # statement — same construct-then-immediately-destroy-without-
        # scheduling convention as the plain top-level async case just
        # below.
        _acl_key = (gen.current_func_name, raw_name)
        if _acl_key in gen._async_closure_api:
            handle, _vct = gen._lower_async_closure_construct(_acl_key, node.value)
            gen._rt_void(f"{gen._async_closure_api[_acl_key]['base']}_destroy", [f"{handle}"])
            return
        if raw_name in gen._async_api:
            api = gen._async_api[raw_name]
            arg_pairs = [_lower_stmt_arg(gen, a) for a in node.value.args]
            base = api['base']
            handle = gen._call_expr('MojoAsync *', f"{base}_start", arg_pairs)
            gen._rt_void(f"{base}_destroy", [f"{handle}"])
            return
        if raw_name in ('strided_load', 'strided_store') and node.value.args:
            gen._lower_strided(node.value, store=(raw_name == 'strided_store'))
            return
        # A bare, value-discarding STRUCT-CONSTRUCTOR call
        # (`SubclassWithKwargs(newarg=1)` standing alone — test_deque.py's
        # TestSubclassWithKwargs). The generic call-building path below
        # has no constructor knowledge: it emitted the raw struct NAME as
        # if it were an ordinary function (`SubclassWithKwargs ();`), a
        # hard GIMPLE parse error ("expected expression before
        # 'SubclassWithKwargs'") since the name resolves to the struct
        # TYPE, not any function. Route through lower_expr so the value-
        # CONSUMING constructor path (_lower_struct_constructor, which
        # already handles kwargs) lowers it, discarding the instance.
        if raw_name in gen.struct_field_types:
            gen.lower_expr(node.value)
            return
        # A bare, value-discarding `len(x)` statement (e.g. the
        # `try: len(t) except TypeError: ...` type-probe idiom —
        # see Tools/unicode/gencodec.py's hexrepr()). Without this,
        # `len` fell all the way to the generic call-building path
        # below, which has no type-aware dispatch at all and just
        # calls the runtime `mojo_len` directly with the argument's
        # raw (possibly non-pointer, e.g. int64_t) type/value — "passing
        # argument 1 of 'mojo_len' makes integer from pointer without a
        # cast". `_lower_builtin_len` (the value-CONSUMING twin every
        # other `len()` call site already routes through, in
        # `_lower_call`) has the real per-type dispatch
        # (MojoStr*/MojoList*/MojoDict*/MojoSet*/char*/int64_t-widened);
        # reuse it here and simply discard its result.
        if raw_name == 'len' and len(node.value.args) == 1:
            gen._lower_builtin_len(node.value)
            return
        # A bare, value-discarding `next(g)` statement — the generator
        # protocol's "advance one step, ignore the value" spelling (e.g.
        # draining a generator toward exhaustion, or a `try: next(g)
        # except StopIteration:` probe). Same shape as the `len` case
        # above: the value-CONSUMING dispatch lives in `_lower_call`, and
        # the generic call-building path further down has no notion of the
        # generator `next` at all — it emitted a call to a `next` function
        # that exists nowhere, failing at LINK time with "Undefined
        # symbols: _next" (found via `next(g)` as a statement inside a
        # try/except StopIteration, where the enclosing `print(next(g))`
        # form worked and hid the gap).
        if (raw_name == 'next' and 1 <= len(node.value.args) <= 2
                and not gen._locally_binds_name('next')):
            _free_discarded_call_result(gen, node.value,
                                        gen._lower_call(node.value))
            return
        # A bare, value-discarding `list(x)` / `tuple(x)` statement
        # (e.g. `tuple(g())` used to force/drain a generator for its
        # side effects — Lib/test/crashers/gc_inspection.py). Without
        # this, `list`/`tuple` fell all the way to the generic
        # call-building path below, which maps the builtin name straight
        # to `mojo_make_list`/`mojo_make_tuple` (the 0-ARG empty-
        # container constructors, per BUILTIN_VALUE_MAP) with no regard
        # for the actual argument — "too many arguments to function
        # 'mojo_make_tuple'; expected 0, have 1". `_lower_builtin_list`
        # (the value-CONSUMING twin every other `list()`/`tuple(<=1 arg)`
        # call site already routes through at `_lower_call`'s own
        # `fname_raw in ('list', 'tuple')` check) has the real
        # iterable-conversion lowering; reuse it here and simply discard
        # its result, mirroring the identical `len` fix just above.
        if raw_name in ('list', 'tuple') and len(node.value.args) <= 1:
            _free_discarded_call_result(gen, node.value,
                                        gen._lower_builtin_list(node.value))
            return
        # A bare call to a Python builtin is value-discarding, but the builtin's
        # dispatch lives in the value form (`_lower_call` -> `_lower_named_call`):
        # the 2/3-arg `str(bytes, encoding[, errors])` decode, `pow`'s 3-arg form,
        # `hasattr`, `sorted`, ... Lowering the call here through BUILTIN_VALUE_MAP
        # alone emitted `mojo_str(b, enc)` for `str(b"\xff", "ascii")` as a
        # statement ("too many arguments to function 'mojo_str'"). Route it through
        # the one value-form builtin path and discard the result; the call is still
        # emitted (every call lowers to a temp). `print` returned above.
        if raw_name in ggc._PY_BUILTIN_NAMES and not gen._locally_binds_name(raw_name):
            _free_discarded_call_result(gen, node.value,
                                        gen._lower_call(node.value))
            return
        # A statement `setattr(obj, name, v)` / `delattr(obj, name)`: the same
        # lowering the expression form gets in `_lower_call`, which stores
        # through the struct's own field dispatch (`_mojo_dispatch_setattr`).
        # The generic path below mapped the name through BUILTIN_VALUE_MAP to
        # the runtime's side-table `mojo_setattr`, so a store to a REAL field
        # went to a table no field read consults -- the self-hosted
        # compiler's `ast_rewriter._rewrite_node` replaced every rewritten
        # child that way, and none of the replacements was ever seen.
        if (raw_name in ('setattr', 'delattr')
                and len(node.value.args) >= (3 if raw_name == 'setattr' else 2)
                and not gen._locally_binds_name(raw_name)):
            gen._lower_call(node.value)
            return
        # Recursive call from inner function to itself. Bare-statement
        # twin of _lower_recursive_self_call — routed through
        # _emit_call (like the sibling-closure-call branch just below)
        # so arguments get coerced to the callee's declared param
        # types instead of passed raw. See _lower_recursive_self_call's
        # own comment for why this was a real, previously-invisible gap.
        if raw_name == gen._inner_func_name and gen._env_param:
            lifted   = gen.current_func_name
            env_var  = gen._env_param
            arg_pairs = [_lower_stmt_arg(gen, a) for a in node.value.args]
            env_type = gen.func_param_types.get(lifted, ['void *'])[0]
            full_arg_pairs = [(env_type, env_var)] + arg_pairs
            fname_c  = gimple_ctypes._safe_name(lifted)
            gen._emit_call('void', '', fname_c, full_arg_pairs)
            return
        # Check closure call (nested function defined in this scope)
        if raw_name in gen._closure_envs:
            # The statement-level closure call is `_lower_closure_call` with
            # its value discarded -- ONE binding of positional / keyword /
            # default arguments (`_bind_closure_kwargs`). This used to be a
            # third copy that padded against `func_param_types[lifted]` minus
            # one for the env, and the compiled compiler padded every
            # `_mkrf(a, b, c, d)` with a fifth argument there.
            gen._lower_closure_call(raw_name, node.value)
            return
        # Sibling-closure call, bare-statement twin of _lower_call's
        # identical `_lambda_outer_closures` fallback a few hundred
        # lines up. `self._closure_envs` just above only covers
        # closures nested directly in THIS closure's own body -- a
        # closure calling one of its SIBLINGS (another nested `def` in
        # the same enclosing function, e.g. Lib/tokenize.py's `_main()`
        # defining both `perror()` and `error()`, with `error()` then
        # calling `perror(...)` as a bare, value-discarding statement)
        # was never checked here at all, so it fell all the way through
        # to the generic-name handling below and was emitted as a bare,
        # unqualified `perror (...)` call -- colliding with libc's own
        # `perror` (a real "conflicting types for 'perror'" GCC error;
        # for a non-colliding name it would instead silently call
        # whatever unrelated same-named symbol happens to exist, or
        # fail to link). The value-CONSUMING call path (`_lower_call`)
        # already had this fallback; this bare-statement path just
        # never got the same fix.
        _outer_ci = getattr(gen, '_lambda_outer_closures', {}).get(raw_name)
        if _outer_ci:
            # Reuse the value-CONSUMING path (`_lower_outer_closure_call`),
            # discarding the result. It forwards the callee's env — copying
            # each captured field from THIS closure's own `_env` where the
            # name matches — instead of the always-NULL env this branch used
            # to pass. Critical for mutually-recursive sibling closures that
            # share an env struct (`_infer_param_types`'s `scan_nodes`
            # calling its sibling `scan_expr` as a bare statement): a NULL
            # env there SEGV'd on the first `accessed_fields.add(...)`.
            gen._lower_outer_closure_call(raw_name, _outer_ci, node.value)
            return
        # Redirect calls to user's main() to its renamed symbol (root ->
        # _gimple_main; sub-module -> _{module}_main), matching gen_func.
        # If raw_name is a local (or captured) variable holding a function
        # value (e.g., a Mojo function-type parameter stored as int64_t),
        # calling it directly in GIMPLE is invalid — needs the same
        # mojo_fnptr_call_N() indirection _lower_call's identical guard
        # already uses via _lower_fnptr_call. This statement-level twin
        # previously only evaluated the call's ARGUMENTS (for side
        # effects) and then silently dropped the call itself — a real,
        # standalone bug (not merely "unsupported"): a bare, value-
        # discarding statement calling a captured function-type parameter
        # (e.g. `func()` as a nested closure's entire body — see
        # bugs/CODEGEN_device_context_captured_function_parameter_
        # closures_broken.md's Repro 2) silently compiled to a no-op,
        # never actually invoking the captured function at all. See
        # _lower_call's own identical guard a few hundred lines up for
        # the same fix already proven correct there.
        _var_ctype = _var_spelling(gen, raw_name, '')
        # Statement-level twin of _lower_named_call's builtin-container
        # bound-method guard (`append = l.append; append(x)` with the
        # value discarded) — must precede the fnptr guard below for the
        # same reason: the boxed handle var is int64_t-declared, and the
        # fnptr path would call through an opaque getattr box. See
        # _lower_builtin_method_value / _lower_builtin_bound_method_call.
        if raw_name in gen._builtin_method_values:
            gen._lower_builtin_bound_method_call(raw_name, node.value)
            return
        if gimple_ctypes.TypeLattice.is_bound_method(gen._get_actual_type(_var_ctype, raw_name)):
            # A closure/bound-method VALUE stored in a local and called
            # as a bare statement — mirrors _lower_call's identical
            # guard, so `add5(37)` (value discarded) re-supplies the
            # bundled env/receiver instead of being silently dropped.
            gen._lower_bound_method_call(raw_name, node.value, _var_ctype)
            return
        # Statement-level twin of _lower_call's own membership half of
        # the fnptr guard (`fname_raw in gen.var_types`): ANY name that
        # is a local VARIABLE here — not just one whose declared type is
        # already one of the four scalar boxes — must be called through
        # mojo_fnptr_call_N, never as a bare C function named after the
        # variable. Real: Tools/wasm/wasi/__main__.py's build_steps —
        # `for step in steps: step(context)` where the generic for-iter
        # arm declared the loop var `char *` (its dict-key convention),
        # so only the ctype-list check was consulted, missed, and the
        # call fell through to a literal `step (context);` C call on a
        # char* ("invalid call to non-function before ';' token"). In
        # any VALID Python a locally-bound name called as a function IS
        # a callable value, so the indirection is semantics-preserving;
        # see _lower_call's own comment for why a misleading
        # first-decl-wins `char *` decl can't disqualify it.
        # The module-global half is the same as _lower_call's (a decorated
        # `def` rebound to a global is a value, not a C symbol), so both
        # call paths ask the one predicate.
        if ggc._callee_is_fnptr_value(gen, raw_name):
            gen._lower_fnptr_call(raw_name, _var_ctype, node.value)
            return
        # Same guard as _lower_CallExpr: don't redirect an *imported*
        # 'main' (e.g. `from foo import main; main()`) to the
        # synthesized entry point — only this module's own main.
        if (raw_name == 'main' and gen.current_func_name != 'main'
                and raw_name not in gen.imported_symbols
                and raw_name not in gen._unresolved_import_aliases):
            if gen.emit_entry_points:
                fname = gimple_ctypes._safe_name('_gimple_main')
            else:
                import mojo.backend_gimple.emit_funcs as _ggf_ownmain
                fname = gimple_ctypes._safe_name(
                    _ggf_ownmain._module_main_symbol(gen.module_name))
            # Mirror the identical fix in _lower_call's own copy of this
            # exact redirect guard: _emit_call below looks up expected
            # param/return types under the RENAMED key (`fname`), but
            # they were only ever registered under 'main' itself — so
            # without this, `func_param_types.get(fname)` returned None,
            # _emit_call had nothing to coerce arguments against, and a
            # pointer argument (e.g. a MojoList* from `main(sys.argv[
            # 1:])`) was passed straight into main's own int64_t
            # parameter with NO cast at all — "passing argument 1 of
            # '_gimple_main' makes integer from pointer without a cast"
            # (a hard GIMPLE error, not just a warning). Found via
            # Doc/includes/ndiff.py's/Tools/build/generate_token.py's/
            # generate_re_casefix.py's own top-level `main(...)` calls
            # (this bare-statement path, `_gen_stmt_ExprStmt`, not
            # _lower_call — `main(...)` as its own statement, result
            # discarded, never reaches _lower_call at all).
            if 'main' in gen.func_param_types and fname not in gen.func_param_types:
                gen.func_param_types[fname] = gen.func_param_types['main']
            if 'main' in gen.func_return_types and fname not in gen.func_return_types:
                gen.func_return_types[fname] = gen.func_return_types['main']
        else:
            # An imported function whose REAL name is `main` is emitted by
            # `gen_func` as `_<module>_main` (`_func_csym` pins `main`
            # unmangled), so the bare statement call must name the same
            # symbol. See `emit_funcs.imported_main_symbol`.
            import mojo.backend_gimple.emit_funcs as _ggf_impsym
            _imp_main = _ggf_impsym.imported_main_symbol(gen, raw_name)
            if _imp_main:
                fname = _imp_main
            # Mirror the rename logic in _lower_call: only rename _C_RESERVED_FUNCS
            # names when they are locally defined OR imported — otherwise keep the
            # C stdlib name (e.g. abort() from a monomorphized template that has no
            # import statement should stay as abort(), not become mojo_abort()).
            elif (raw_name in gimple_ctypes._C_RESERVED_FUNCS
                    and raw_name not in gen.func_return_types
                    and raw_name not in gimple_ctypes._FORCE_RENAME_RESERVED
                    and (raw_name not in gen.imported_symbols
                         or raw_name in gen._unresolved_import_aliases)):
                if raw_name in gen._unresolved_import_aliases:
                    # Statement-level twin of _lower_named_call's identical
                    # unresolved-alias branch: a relative/external import this
                    # compile could never resolve (`from .os_helper import
                    # unlink`) must bind its call site to the SAME weak-stub
                    # symbol (`_func_csym` → `mojo_unlink`) the preamble's
                    # stub pass emitted — not the raw reserved name, which
                    # silently retargeted libc's undeclared same-named
                    # function ("implicit declaration of function 'unlink'",
                    # a hard error).
                    fname = gen._func_csym(raw_name)
                else:
                    fname = gen.BUILTIN_VALUE_MAP.get(raw_name, raw_name)
            else:
                # _func_csym applies the overload suffix to match the definition.
                fname = gen.BUILTIN_VALUE_MAP.get(raw_name, gen._func_csym(raw_name))
            if fname == 'main' and raw_name in gen._unresolved_import_aliases:
                # See _lower_named_call's identical branch and
                # bugs/hard/CODEGEN_aliased_external_import_no_backing_
                # symbol.md.
                fname = '_unresolved_import_main'
        # Statement-level twin of _lower_named_call's identical libc
        # self-extern registration: a bare `mkdir(name, mode)` /
        # `rmdir(name)` / `execv(file, args)` statement (os.py's own
        # wrappers are exactly that) never reaches _lower_named_call at
        # all, so without this its prototype was never recorded and the
        # call stayed an implicit declaration.
        ggc._ensure_libc_self_extern(gen, raw_name)
        # A `**` spread in statement position binds by parameter NAME through
        # the value-consuming path's binder (`_lower_named_call` routes it
        # to `_try_lower_call_with_dict_spreads` before lowering anything);
        # this generic path has no spread dict, so it passed the mapping as
        # a positional argument or dropped it (`f(1, **{"a": 2})` ran with
        # a=1 where CPython raises the multiple-values TypeError, and a
        # clean `f(**{"a": 1})` never bound `a` from the dict). Every
        # special-cased callee above (async, closures, builtins, fnptrs)
        # has already returned, so the remaining names are exactly the
        # plain named calls `_lower_call` owns; discard its result.
        if ggc._call_has_double_star_spread(node.value):
            _free_discarded_call_result(gen, node.value,
                                        gen._lower_call(node.value))
            return
        # The same argument lowering the value-consuming call path uses
        # (`_lower_named_call` -> `lower_call_args`): a tuple-recorded or
        # literal `*spread` expands to per-slot pairs here too. This used to
        # be its own one-pair-per-argument loop, so a bare `f(*t)` handed the
        # whole tuple to `_expand_sole_spread_into_fixed_slots`'s packing
        # path, which read a dict slot back as an int word (`f(*({"k": 1}, 3))`
        # printed `{'0<byte>': 3, ...} 0`, while `return f(*t)` was right).
        # One expansion is the rule; the packing path only sees an argument
        # list `lower_call_args` left unexpanded (its unknown-arity case).
        _lcap = ggc.lower_call_arg_pairs(gen, node.value.args)
        arg_pairs = _lcap[0]
        arg_kinds = _lcap[1]
        # An imported name its home module defines more than once: name the overload
        # the call selects, by the argument C types just lowered (the same chooser
        # `_lower_named_call` uses).
        import mojo.backend_gimple.emit_calls as _ec_stmt
        _imp_ov = _ec_stmt._imported_overload_call_symbol(
            gen, raw_name, node.value, [_t for _t, _v in arg_pairs])
        if _imp_ov is not None:
            fname = _imp_ov

        # exit(msg)/quit(msg) as a bare statement — see _lower_named_
        # call's identical check (this is that fix's statement-level
        # twin: a bare `exit("...")` line never reaches _lower_call at
        # all, exactly like the kwarg-padding duplication noted above).
        if raw_name in ('exit', 'quit') and len(arg_pairs) == 1:
            _ex_t, _ex_v = arg_pairs[0]
            if not gimple_ctypes.TypeLattice.is_int_word_or_bool(_ex_t):
                _msg = gen._stringify_value(_ex_t, _ex_v)
                gen._emit_call('void', '', 'mojo_print_stderr', [('char *', _msg)])
                gen._rt_void('exit', ['1'])
                return

        # Handle keyword arguments for regular function calls
        kwargs = getattr(node.value, 'kwargs', []) or []
        # The keyword NAMES go through the same same-module `str` view the
        # value-receiving path uses (`_lower_named_call`'s `kwarg_dict` build,
        # emit_calls `_ggc_as_str`). Without it a name keeps the erased word
        # type the self-hosted compiled path gives a `(str, Expr)` tuple
        # element, so `'b' in kwarg_dict` misses in the padding loop below,
        # `b`'s default lands in its slot, and `my_func(x, b=20)` as a bare
        # statement passes 10 instead of 20 (funcs/26_kwargs_sorted_items).
        kwarg_dict = {ggc._ggc_as_str(kname): gen.lower_expr(kexpr)
                      for kname, kexpr in kwargs}
        # The ORIGINAL nodes, for the same reason the value-receiving call
        # path keeps them: `None`/`False`/a container lower to words the C
        # type cannot distinguish, and `_pack_kwargs_dict` needs the
        # expression to pick the kind-aware setter.
        _kwarg_exprs = {ggc._ggc_as_str(kname): kexpr for kname, kexpr in kwargs}

        # `def f(fixed, *args, trailing_kwonly=default, ...)` called as
        # a bare, value-discarding statement (e.g. importlib/_bootstrap.
        # py's `_verbose_message('import {!r} # {!r}', spec.name,
        # spec.loader)`, whose None return is discarded) — this is the
        # statement-level twin of `_lower_named_call`'s identical
        # packing; see `_pack_vararg_trailing_params`'s docstring for
        # the full rationale. Without this, this function's own
        # general-call-building path below coerces the extra positional
        # args 1:1 against the trailing params' concrete C types
        # instead of packing them, e.g. "passing argument 2 of
        # '_verbose_message' makes pointer from integer without a cast".
        _call_has_spread = _ec_stmt._call_has_star_spread(node.value)
        if not _call_has_spread:
            # Statement-level twin of `_lower_named_call`'s keyword-only check:
            # a bare `area(3, 4)` never reaches that path, so the surplus
            # positional was silently dropped here and the call ran
            # (params/08). Emitted after the arguments are lowered, which is
            # when CPython raises too.
            _kw_r = _ec_stmt._lnc_keyword_only_check(gen, raw_name, node.value)
            if _kw_r is not None:
                return
        arg_pairs, kwarg_dict = gen._pack_kwargs_slot_call(
            fname, raw_name, arg_pairs, kwarg_dict, _call_has_spread,
            _kwarg_exprs)
        arg_pairs, kwarg_dict = gen._pack_vararg_trailing_params(
            fname, raw_name, arg_pairs, kwarg_dict, _call_has_spread,
            call_node=node.value)

        # General: pad missing args with kwargs when expected param count is
        # known — see _lower_call's identical logic (this is the
        # statement-level twin: a call whose return value is discarded,
        # e.g. `memcpy(dest=.., src=.., count=..)` standing alone as its
        # own statement, never reaches _lower_call at all). Falling back
        # to `_KNOWN_SIGS`'s real arity when func_param_types has no entry
        # is what fixed the memcpy-in-isolated-compile bug investigated
        # 2026-07-15 without over-firing for a struct constructor called
        # with stale/vestigial kwargs (not in _KNOWN_SIGS, so untouched).
        # BUG-2026-024 tiered truth, statement-level twin of the identical
        # `_ggf_eff._effective_param_types` lookup in _lower_named_call:
        # the raw bare-name `func_param_types` slot permanently oscillates
        # between sibling homonyms in a whole-program closure (whichever
        # module's registration pass ran last owns it), so padding arity
        # against it silently retargeted THIS unit's own same-named def's
        # call sites at ANOTHER module's signature. Real instance:
        # re/_compiler.py's `_compile(code, pattern, flags)` — three bare
        # ExprStmt-level recursive calls — padded out to FIVE arguments
        # with codeop.py's unrelated homonym's trailing defaults
        # (`incomplete_input=True, *, flags=0`), i.e. GCC "too many
        # arguments to function '__compiler__compile_132aaf'; expected 3,
        # have 5" at all 20 recursive call sites, whenever codeop was in
        # the same program's transitive closure. Tier order here must
        # mirror _func_csym's (which picked this very call site's mangled
        # symbol) so arity and symbol can't disagree.
        import mojo.backend_gimple.emit_funcs as _ggf_stmt_eff
        # Statement-level twin of `_lower_named_call`'s record-first rule: a
        # call whose value is discarded is still checked by gcc against the
        # declaration, so it has to coerce against the SAME emitted-signature
        # list (exact mangled symbol; a miss keeps the tiers below).
        _adopted_ret = ggc._adopt_emitted_sig(gen, fname)
        if _adopted_ret is not None:
            expected_params = gen.func_param_types.get(_as_str(fname), [])
        else:
            expected_params = _ggf_stmt_eff._effective_param_types(gen, raw_name)
            if not expected_params:
                expected_params = gen.func_param_types.get(raw_name, [])
            if not expected_params and fname in gen._KNOWN_SIGS:
                expected_params = gen._KNOWN_SIGS[fname][1]
        # `f(*iterable)` unpacking against a fixed-arity callee — shared
        # with _lower_named_call's identical expansion (see there).
        arg_pairs = gen._expand_sole_spread_into_fixed_slots(
            node.value, fname, raw_name, arg_pairs, expected_params, arg_kinds)
        if expected_params and len(arg_pairs) < len(expected_params):
            # BUG-2026-020: pad with the callee's DECLARED DEFAULTS first —
            # this statement-level twin previously only knew kwargs-then-0,
            # so every bare, value-discarding call that omitted a defaulted
            # argument (`check("one-arg")`, `greet()`) passed literal 0 and
            # phantom-failed under --jit (43/170 in test_furnace.mojo).
            # Mirrors _lower_named_call's identical padding, including the
            # trailing-run offset (`param_defaults` only holds entries for
            # params THAT HAVE one, starting at the first defaulted
            # position).
            # The recorded defaults through `_pdefs_for`'s typed-local
            # presence tests, exactly as `_lnc_pad_args` reads them: an
            # untyped `.get(a) or .get(b) or []` chain stops at a miss,
            # whose None box is truthy in the compiled compiler (see
            # `_pdefs_for`'s own docstring). Measured in the self-hosted
            # binary: this twin's omitted-default slots padded with the
            # next slot's default (subscript build) or with 0 (unpacking
            # build), while the value twin — `_pdefs_for` source, plain
            # unpacked keys, `_as_str` lookup — pads its own defaults
            # correctly (`identical` on a value-position omitted-default
            # probe against the same binary). Mirror those forms here.
            _dflts = ggc._pdefs_for(gen, fname, raw_name)
            _n_req = len(expected_params) - len(_dflts)
            kwarg_values = list(kwarg_dict.values()) if kwarg_dict else []
            # By parameter NAME when the callee's names line up with its C
            # parameters -- see `_kwarg_param_names` (this twin used to append
            # keyword values in call-site order, to whatever slot was next).
            _kwn_names = gen._kwarg_param_names(raw_name, fname,
                                                len(expected_params), kwarg_dict)
            # Defaults by parameter NAME, aligned with the C slots: the tail
            # index `_pos - _n_req` below is only right when the defaults are
            # the tail of the C list (see `_lnc_pad_args`'s identical lookup).
            _slot_names_s, _star_s = ggc._callee_slot_layout(gen, raw_name, len(expected_params))
            # The registration table is the fallback vararg-slot source,
            # exactly as `_lnc_pad_args` (see there).
            if _star_s < 0:
                _star_s = gen._func_vararg_slot.get(fname, -1)
                if _star_s < 0:
                    _star_s = gen._func_vararg_slot.get(raw_name, -1)
            # UNPACK each pair (`for _dpn_s, _dpv_s in _dflts`), never
            # subscript it (`_dp[0]` / `_dp[1]`), and key by the plain
            # unpacked name — the value twin `_lnc_pad_args`'s exact build
            # (`{pn: _dv for pn, _dv in _dflts}`, lookup `_as_str(...)`
            # below). The recorded pairs are built by
            # `param_default_pairs`' explicit loop-append; reading those
            # loop-built pairs back by subscript is measured-misaligning
            # in the self-hosted binary (an omitted `b` padded with `c`'s
            # default, funcs/41 `_t8`/`_t14` and funcs/43 likewise), and
            # routing the unpacking build's key/lookup through the
            # cross-module `ggc._ggc_as_str` view missed outright
            # (omitted slots padded 0) against the same binary — while
            # the value twin's plain-key/`_as_str` forms pad correctly
            # there. A miniature of this loop (loop-built pairs +
            # subscript comprehension + runtime-string slot lookup) is
            # likewise WRONG/CRASH under the reference compiler while
            # the unpacking form is OK.
            _dflt_by_pos_s = {_dpn_s: _dpv_s for _dpn_s, _dpv_s in _dflts}
            _pos = len(arg_pairs)
            while _pos < len(expected_params):
                # A `'...'` packing sentinel is not a fillable parameter —
                # see `_lnc_pad_args`'s identical skip: the vararg packing
                # pass emits the `MojoList *` pair for this slot, and
                # padding it with 0 made a bare `show("a")` statement hand
                # the callee a one-element `[0]` pack. Skip the slot and
                # keep padding the trailing keyword-only params after it.
                if _as_str(expected_params[_pos]) == '...':
                    _pos += 1
                    continue
                if _pos == _star_s and gimple_ctypes.TypeLattice.is_list(
                        _as_str(expected_params[_pos])):
                    # The CONCRETE `*args` slot, still unfilled because
                    # neither packer ran for this bare call: pad it with
                    # the EMPTY tuple CPython passes, never the typed
                    # NULL/0 the generic pad below would bind (see
                    # `_lnc_pad_args`'s identical arm).
                    _empty_s = gen._rt_call('MojoList *', 'mojo_list_new', [])
                    ggc._mark_varargs_pack(gen, _empty_s)
                    arg_pairs.append(('MojoList *', _empty_s))
                    _pos += 1
                    continue
                if _kwn_names is not None:
                    # LOOKUP name in the same same-module `str` view as the
                    # dict keys above (`ggc._ggc_as_str`, the value twin's
                    # emit_calls `_kwn_here` line): the imported `_as_str`
                    # quick-types its result as an erased word in the
                    # self-hosted binary, so `in kwarg_dict` missed and `b`
                    # took its default for `my_func(5, b=20)` as a statement.
                    _kwn_here = ggc._ggc_as_str(_kwn_names[_pos])
                    if _kwn_here in kwarg_dict:
                        arg_pairs.append(kwarg_dict[_kwn_here])
                        _pos += 1
                        continue
                elif kwarg_values:
                    arg_pairs.append(kwarg_values.pop(0))
                    _pos += 1
                    continue
                _dv = None
                if _slot_names_s is not None:
                    # `_as_str` lookup, the value twin's form (see the
                    # build comment above): the plain unpacked keys and
                    # this lookup agree in the self-hosted binary, as
                    # `_lnc_pad_args`'s identical pair does.
                    _dv = _dflt_by_pos_s.get(_as_str(_slot_names_s[_pos]))
                elif _dflts and 0 <= _pos - _n_req < len(_dflts):
                    _dv = _dflts[_pos - _n_req][1]
                # The declared parameter type decides the shape of "no
                # value": a POINTER slot has to be padded with a typed NULL,
                # because an integer 0 handed to a `char *` is coerced
                # through `mojo_cstr_or_int_str` into the one-character
                # string "0" — a true, non-null pointer. Same fix and same
                # reason as `_lower_named_call`'s identical loop (see
                # `_default_expr_to_pair`'s `param_ctype`); this is the
                # statement-level twin, so a bare `f()` that discards its
                # result needs it too.
                _pct = (expected_params[_pos]
                        if 0 <= _pos < len(expected_params) else None)
                if _dv is not None:
                    arg_pairs.append(gen._default_expr_to_pair(_dv, param_ctype=_pct))
                elif _is_pointer_ctype(_pct):
                    arg_pairs.append((_pct, '0'))
                else:
                    arg_pairs.append(('int', '0'))
                _pos += 1
        if kwarg_dict and not arg_pairs:
            # An ALL-KEYWORD statement call to a callee whose parameter list this
            # unit does not know — the statement-level twin of `_lower_named_call`'s
            # same arm. `unsafe_memcpy(dest=…, src=…, count=…)` in std.memory is
            # the measured shape: the generic declined, `expected_params` was
            # empty, and every keyword argument was dropped, so the call was
            # emitted as the bare `unsafe_memcpy ()` of a variadic extern (a
            # silent miscompile, and one of the undefined symbols that stopped
            # `sort(p)` linking). Pass them in the order WRITTEN; a call written
            # out of the callee's declaration order then fails at gcc visibly.
            arg_pairs = list(kwarg_dict.values())
        # Same float-box rule as `_lower_named_call` (see `_box_float_call_args`),
        # and the same tagged-word rule (see `_box_param_call_args`): a bare
        # `f(None)` / `f(True)` whose parameter is the tagged word must box its
        # argument by kind, or the callee reads the bare word it was given.
        # The contract row is asked with THIS call's resolved signature (the
        # same record-first rule the padding above uses), for the same
        # overload-set reason as `_lower_named_call`'s call.
        arg_pairs = ginf._box_float_call_args(gen, raw_name, arg_pairs,
                                              ret_type=_adopted_ret,
                                              param_ctypes=expected_params)
        arg_pairs = ginf._box_param_call_args(gen, raw_name, arg_pairs,
                                              getattr(node.value, 'args', None),
                                              getattr(node.value, 'kwargs', None))
        ginf._tag_mixed_list_call_args(gen, raw_name, arg_pairs)

        if fname in gen._KNOWN_SIGS:
            ret_type = gen._KNOWN_SIGS[fname][0]
            gen._emit_call(ret_type, '', fname, arg_pairs)
        else:
            # Auto-stub completely unknown names (bracket params, implicit fnptrs)
            # Skip the self-host hardcoded forward-declared symbols — the
            # `_is_selfhost_file` block declares those concretely; a variadic
            # stub here would conflict ("conflicting types").
            _is_unknown_stmt = (raw_name not in gen.func_return_types
                                and raw_name not in gen.imported_symbols
                                and fname not in gen._KNOWN_SIGS
                                and raw_name not in gen.BUILTIN_VALUE_MAP
                                and raw_name not in gimple_ctypes._C_RESERVED_FUNCS
                                and fname not in gimple_codegen._SELFHOST_HARDCODED_FUNCS
                                and raw_name not in gimple_codegen._SELFHOST_HARDCODED_FUNCS)
            if _is_unknown_stmt and fname not in gen._auto_stubbed:
                _stub_guard = gimple_ctypes._stub_guard_name(fname)
                if raw_name in gen._unresolved_import_aliases:
                    # See _lower_named_call's identical branch (and
                    # bugs/hard/CODEGEN_aliased_external_import_no_
                    # backing_symbol.md) — a name imported from a
                    # module load_module() couldn't resolve never gets
                    # a real definition anywhere in this compile, so a
                    # bare forward decl here just moves the failure to
                    # an undefined-symbol link error instead.
                    _stub = (f'#ifndef {_stub_guard}\n#define {_stub_guard}\n'
                             f'__attribute__((weak)) int64_t {fname} (...) '
                             f'{{ mojo_print ((char *)"{raw_name}: unavailable in compiled mode '
                             f'(imported from an unresolved external/relative module)"); '
                             f'return (int64_t)0; }}\n#endif')
                else:
                    # See _lower_named_call's identical branch for the
                    # full reasoning: anything reaching _is_unknown_stmt
                    # is, by construction, never going to get a real
                    # definition anywhere in this compile (a genuine
                    # same-TU forward reference can't reach here — every
                    # top-level function's return type is pre-registered
                    # well before any body is lowered), so a bare decl
                    # only postpones today's failure from compile-time to
                    # an equally inevitable link-time "undefined symbols"
                    # error for any such name actually called at runtime.
                    _stub = (f'#ifndef {_stub_guard}\n#define {_stub_guard}\n'
                             f'__attribute__((weak)) int64_t {fname} (...) '
                             f'{{ mojo_print ((char *)"{raw_name}: unavailable in compiled mode"); '
                             f'return (int64_t)0; }}\n#endif')
                if _stub not in gen._elaborated_externs:
                    gen._elaborated_externs.append(_stub)
                gen._auto_stubbed.add(fname)
            # For user-defined functions, still use _emit_call to handle type coercion
            ret_type = gen.func_return_types.get(raw_name, 'void')
            # `yield x` of a loop variable read as a BOX (an element of a list that records
            # its own per-slot kinds): the consumer wants the word inside, not the box.
            if (raw_name in ('__mojo_coro_yield_i', '__mojo_coro_yield_p')
                    and len(arg_pairs) == 2 and len(node.value.args) == 2
                    and isinstance(node.value.args[1], gimple_ctypes.IdentExpr)
                    and gen._word_may_be_box(_as_str(arg_pairs[1][1]))):
                _uw = gen._call_expr('int64_t', 'mojo_box_word', [('int64_t', arg_pairs[1][1])])
                arg_pairs = [arg_pairs[0], ('int64_t', _uw)]
            # The call's own argument nodes, as `_call_expr` is given them, so a literal
            # `None` argument reaches a `str` parameter as NULL (see `_emit_call`). Only
            # when the nodes line up with the pairs one for one.
            _stmt_arg_nodes = (node.value.args
                               if len(node.value.args) == len(arg_pairs) else None)
            gen._emit_call(ret_type, '', fname, arg_pairs, _stmt_arg_nodes)
            # The bare-statement twin of `_lower_named_call`'s free: a fresh
            # argument of a non-escaping parameter of this unit's local def
            # is owed a free once the call has returned.
            _ec_stmt._free_fresh_args_of_local_call(gen, raw_name, fname, node.value, arg_pairs)
    else:
        _free_discarded_call_result(gen, node.value,
                                    gen.lower_expr(node.value))


def _comptime_assert_fail(gen, node, msg):
    if getattr(gen, '_comptime_runtime_depth', 0) > 0:
        gimple_ctypes._debug_note(
            f'comptime assert false in runtime-degraded comptime-if branch: {msg}')
        return False
    # A `comptime assert` is checked against the body it is written in. Its
    # failure is DEFERRED (a trap in the body, the diagnostic recorded for the
    # callers) only for a METHOD of a generic struct, or of an elaborated
    # instance of one: Mojo checks such a method's assert only when that method
    # is instantiated, and the SIMD/CoordLike methods carry asserts that are
    # false for the instance but never called. Everywhere else the failure is a
    # compile error. That includes a module-level function instance: it exists
    # only because a call made it, so its provably false assert is diagnosed at
    # the call (`f[1]()` with `comptime assert False` in `f`), and a generic
    # function template with a provably false assert is not exempt either.
    _in_method = (getattr(gen, '_in_struct_method_body', 0) > 0
                  or getattr(gen, '_in_custom_self_method', 0) > 0)
    _parametric = (getattr(gen, '_is_elaborated_instantiation', False)
                   or bool(getattr(gen, '_current_struct_type_params', None)))
    if _in_method and _parametric:
        _v = getattr(node, 'value', None)
        # Suppress literal `False` (poison-pill guards)
        if type(_v).__name__ == 'BoolLiteral' and getattr(_v, 'value', None) is False:
            gimple_ctypes._debug_note(
                f'comptime assert(False) suppressed in function body: {msg}')
            return False
        # For computed-false asserts (e.g. CompilationTarget predicates), also
        # defer: emit a trap and record for callers rather than failing the
        # whole module.
        _csym = getattr(gen, '_current_method_csym', '') or getattr(gen, '_func_csym', '')
        loc = ''
        fn = getattr(gen, '_current_filename', '') or ''
        line = getattr(node, 'line', 0) or 0
        col = getattr(node, 'col', 0) or 0
        if fn and line:
            loc = f'{fn}:{line}:{col}: '
        elif line:
            loc = f'{line}:{col}: '
        _text = f'{loc}comptime assertion failed: {msg}'
        if _csym and getattr(gen, '_is_elaborated_instantiation', False):
            gimple_ctypes._debug_note(
                f'comptime assert false in an elaborated instance method, deferred to its callers: {msg}')
            _deferred = getattr(gen, '_deferred_method_asserts', None) or {}
            _deferred[_csym] = _text
            gen._deferred_method_asserts = _deferred
            gen._emit_call('void', '', 'mojo_print_stderr',
                           [('char *', gen._new_val('char *', gen._intern_string(
                               gimple_ctypes._c_escape(_text + '\n'))))])
            gen._rt_void('__builtin_trap', [])
            _bb_after = gen._new_bb()
            gen._goto(_bb_after)
            gen._emit_label(_bb_after)
            return False
        # For non-elaborated functions, also defer: emit trap in the function
        # body so it fails at runtime if called, but don't fail compilation.
        if _csym:
            _deferred = getattr(gen, '_deferred_method_asserts', None) or {}
            _deferred[_csym] = msg
            gen._deferred_method_asserts = _deferred
            gen._emit_call('void', '', 'mojo_print_stderr',
                           [('char *', gen._new_val('char *', gen._intern_string(
                               gimple_ctypes._c_escape(msg + '\n'))))])
            gen._rt_void('__builtin_trap', [])
            _bb_after = gen._new_bb()
            gen._goto(_bb_after)
            gen._emit_label(_bb_after)
            return False
    loc = ''
    fn = getattr(gen, '_current_filename', '') or ''
    line = getattr(node, 'line', 0) or 0
    col = getattr(node, 'col', 0) or 0
    if fn and line:
        loc = f'{fn}:{line}:{col}: '
    elif line:
        loc = f'{line}:{col}: '
    _text = f'{loc}comptime assertion failed: {msg}'
    raise RuntimeError(_text)


def _eval_comptime_assert_msg(gen, node):
    msg = None
    msg_node = getattr(node, 'msg', None)
    if msg_node is not None:
        try:
            import mojo.middle.comptime as _comptime_eval
            m = _comptime_eval.eval_const(msg_node, getattr(gen, '_comptime_vals', {}) or {},
                                          conforms_to_pred=ggc._comptime_conforms_to_pred(gen))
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
        msg = 'comptime assertion failed'
    return msg


def _gen_stmt_AssertStmt(gen, node):
    # `comptime assert` is a COMPILE-TIME check in Mojo — it has no runtime
    # semantics. When the condition is provably false, fail compilation with
    # a diagnostic (modular test cases and user code rely on this). When the
    # condition cannot be evaluated at compile time, emit no runtime code:
    # lowering an unknown comptime constraint to a value-path branch has
    # caused real miscompiles (see the prior drop-iterator note below).
    if getattr(node, 'is_comptime', False):
        import mojo.middle.comptime as _comptime_eval
        cvals = getattr(gen, '_comptime_vals', {}) or {}
        _cpred = ggc._comptime_conforms_to_pred(gen)
        try:
            _res = _comptime_eval.eval_const_bool(getattr(node, 'value'), cvals,
                                                  conforms_to_pred=_cpred)
        except Exception:
            _res = None
        if _res is False:
            if _comptime_assert_fail(gen, node, _eval_comptime_assert_msg(gen, node)) is False:
                return
        if _res is None:
            try:
                _st = _comptime_eval.eval_const_bool_state(getattr(node, 'value'), cvals,
                                                           conforms_to_pred=_cpred)
            except Exception:
                _st = None
            if _st == 0:  # CONST_FALSE
                if _comptime_assert_fail(gen, node, _eval_comptime_assert_msg(gen, node)) is False:
                    return
        gimple_ctypes._debug_note(
            'comptime assert: condition not provable at compile time; '
            'no runtime lowering emitted')
        return
    # The condition's truthiness is the same read an `if` arm makes
    # (`_ensure_bool_cond`: `mojo_truthy_cstr` for a string, a length test for
    # a container) -- not a branch on the raw value, which tested a string's
    # or container's pointer nullness and passed `assert ""`/`assert []`.
    _cond_type, _cond_v = gen.lower_expr(node.value)
    _cond_b = gen._ensure_bool_cond(_cond_type, _cond_v)
    # The read is emitted; a fresh condition temp's only consumer was that
    # read, so it is freed here, before the branch, as the `if` arm does. The
    # trap block never reads the condition, so the free needs no edge of its own.
    ginf.free_fresh_read_operand(gen, node.value, _cond_type, _cond_v)
    bb_trap = gen._new_bb()
    bb_ok   = gen._new_bb()
    gen._cond_goto(_cond_b, bb_ok, bb_trap)
    gen._emit_label(bb_trap)
    # `stderr`/`stdout` are macOS macros (`__stderrp`) that are not legal in
    # -fgimple's restricted subset, so the message goes through the runtime's
    # mojo_print_stderr helper (which does its own fflush) rather than a
    # fprintf/printf call in generated code.
    gen._emit_call('void', '', 'mojo_print_stderr',
                   [('char *', gen._new_val('char *', gen._intern_string(gimple_ctypes._c_escape('Assert Error: '))))])
    if node.msg is not None:
        mt, mv = gen.lower_expr(node.msg)
        gen._emit_call('void', '', 'mojo_print_stderr',
                       [('char *', gen._stringify_value(mt, mv, node.msg))])
    gen._emit_call('void', '', 'mojo_print_stderr',
                   [('char *', gen._new_val('char *', gen._intern_string(gimple_ctypes._c_escape('\n'))))])
    gen._rt_void('__builtin_trap', [])
    gen._goto(bb_ok)
    gen._emit_label(bb_ok)


def _is_module_class_ref(gen, func) -> bool:
    """`mod.Name` where `mod` is an import binding and `Name` is spelled as a
    class. A raised call to it names an exception class even when this
    translation unit never saw the class (`formal_model.CodegenError`);
    without this the raise set no type or message and re-raised stale ones."""
    obj = _as_str(func.obj.name)
    imported = getattr(gen, 'imported_symbols', None) or {}
    name = _as_str(func.member).lstrip('_')
    return obj in imported and obj not in gen.var_types and name[:1].isupper()


def _is_func_ref(gen, func) -> bool:
    """Whether the callee `func` of a raised call is a known free function, bare
    or named through its module, rather than an exception class."""
    if isinstance(func, gimple_ctypes.IdentExpr):
        name = _as_str(func.name)
    elif (isinstance(func, gimple_ctypes.MemberExpr)
            and isinstance(func.obj, gimple_ctypes.IdentExpr)):
        name = _as_str(func.member)
    else:
        return False
    if gen._is_exc_class_name(name):
        return False
    return name in gen.func_return_types


def _gen_stmt_RaiseStmt(gen, node):
    # Bare `raise` (re-raise): the currently-live exception's type tag,
    # message, and object were already set when it was first raised (or
    # by the handler binding below), so just propagate.
    if node.value is None:
        gen._rt_void('mojo_raise', [])
        return
    val = node.value

    # `raise e` where `e` is a USER EXCEPTION INSTANCE (a struct-typed local
    # or a struct-bound `except ... as e`): CPython derives the type from the
    # object, so the compiled runtime slots have to be told about it. The
    # re-raise arm below assumed "the type tag set when this was originally
    # raised is still live", which is false for an instance built by a plain
    # `e = LimitError(...)`: the tag was 0 and the object slot stale, and a
    # handler casting the slot to `LimitError *` dereferenced it (a hard
    # SIGSEGV). Setting both from the value is the same pairing the
    # constructor form above records.
    if isinstance(val, gimple_ctypes.IdentExpr):
        _rv_t = _as_str(gen._quick_type(val))
        if gimple_ctypes.TypeLattice.ends_in_star(_rv_t):
            _rv_sn = gimple_exprtypes._struct_name_of(_rv_t)
            if (_rv_sn and _rv_sn in gen.struct_field_types
                    and gimple_ctypes._is_user_exception_class(gen, _rv_sn)):
                _rv_vt, _rv_vv = gen.lower_expr(val)
                gen._rt_void('mojo_exc_type_set', [f"{gen._exc_type_id(_rv_sn)}"])
                gen._rt_void('mojo_exc_obj_set', [gen._cast('void *', f"{_rv_vv}")])
                gen._rt_void('mojo_raise', [])
                return

    # `raise <UserExcClass>(args...)` where the class is a registered struct
    # with fields of its own: the exception travels as a real INSTANCE, not as
    # a message string. `except LimitError as e: e.value` reads a struct field,
    # and the handler casts the runtime object slot to `LimitError *`
    # (`_emit_except_handler`'s rule: a field-bearing exception class binds as
    # its struct), so an object slot holding the message text was read as that
    # struct's fields -- garbage for every attribute, and `print(e)` printed
    # the pointer (`flow/17_custom_exception` printed
    # `limit: 77051896 858595386 0`). Constructing the instance here runs the
    # class's own `__init__`, which is what fills those fields.
    #
    # The message is NOT dropped: `Exception.__init__(self, msg)` records it
    # through `mojo_exc_msg_set` (see `_lower_method_call`'s arm), and the
    # type tag is set AFTER construction because `mojo_exc_value_set` state
    # does not matter here but `mojo_exc_type_set` must not be undone.
    _ie_call = val
    if (isinstance(val, gimple_ctypes.CallExpr)
            and isinstance(val.func, gimple_ctypes.MemberExpr)
            and isinstance(val.func.obj, gimple_ctypes.IdentExpr)
            and _is_module_class_ref(gen, val.func)):
        # `raise mod.ShapeError(x)` constructs the instance like the bare name.
        _ie_call = gimple_ctypes.CallExpr(
            func=gimple_ctypes.IdentExpr(name=val.func.member, line=val.line),
            args=val.args, kwargs=val.kwargs, line=val.line)
    if (isinstance(_ie_call, gimple_ctypes.CallExpr)
            and isinstance(_ie_call.func, gimple_ctypes.IdentExpr)):
        _ie_name = _as_str(_ie_call.func.name)
        if (_ie_name in gen.struct_field_types
                and len(gen.struct_field_types[_ie_name]) > 0
                and gimple_ctypes._is_user_exception_class(gen, _ie_name)
                and not gen._locally_binds_name(_ie_name)):
            _ie_t, _ie_v = gen.lower_expr(_ie_call)
            gen._rt_void('mojo_exc_type_set', [f"{gen._exc_type_id(_ie_name)}"])
            gen._rt_void('mojo_exc_obj_set', [gen._cast('void *', f"{_ie_v}")])
            gen._rt_void('mojo_raise', [])
            return

    # `raise ExcName(...)` / `raise ExcName` (constructor call or bare
    # class reference): tag the runtime's exception slot with a stable
    # per-class id (see _exc_type_id) so a multi-handler try/except can
    # dispatch on which exception this actually is, instead of always
    # running the first handler. Exception *constructors* still can't be
    # generally lowered to GIMPLE, but a single string argument is a
    # common enough case (str(e) / the message) to special-case.
    exc_name = None
    msg_arg = None
    # `raise make_error(a, b)` / `raise mod.make_error(a)`: a FUNCTION that
    # returns the exception. Its name is not a class, so the value it returns
    # is what is raised.
    _from_value = isinstance(val, gimple_ctypes.CallExpr) and _is_func_ref(gen, val.func)
    if (not _from_value and isinstance(val, gimple_ctypes.CallExpr)
            and isinstance(val.func, gimple_ctypes.IdentExpr)):
        exc_name = val.func.name
        if len(val.args) == 1:
            msg_arg = val.args[0]
    elif (not _from_value and isinstance(val, gimple_ctypes.CallExpr)
            and isinstance(val.func, gimple_ctypes.MemberExpr)
            and isinstance(val.func.obj, gimple_ctypes.IdentExpr)
            and (gen._is_exc_class_name(val.func.member)
                 or _is_module_class_ref(gen, val.func))):
        # `raise mod.SomeError(msg)`: the class is named through its module
        # (`gimple_exprtypes._UnsupportedGeneratorShape(...)`). It is the same
        # exception as the bare spelling and is caught by the same name, so it
        # takes the same type tag and carries the same message; before this the
        # raise set neither, and the handler's `str(e)` was empty.
        exc_name = val.func.member
        if len(val.args) == 1:
            msg_arg = val.args[0]
    elif isinstance(val, gimple_ctypes.IdentExpr) and gen._is_exc_class_name(val.name):
        # `raise SomeExceptionClass` with no call — legal Python,
        # equivalent to `raise SomeExceptionClass()`.
        exc_name = val.name
    # else: `raise e` re-raising a bound variable — the type tag set
    # when `e` was originally raised (and copied onto it in the handler
    # below) is still live in the runtime slot; leave it alone. A variable
    # holding an exception VALUE (`x = ValueError("q"); raise x`) carries its
    # class in the text block's header, which the live slot does not know:
    # ask the runtime for the tag and restore the type/object/message slots
    # from x before raising. A word that is not a registered exception text
    # keeps the existing re-raise behaviour (its slots are untouched).
    if exc_name is None and (_from_value or isinstance(val, gimple_ctypes.IdentExpr)):
        _rv_t, _rv_v = gen.lower_expr(val)
        _rv_ts = _as_str(_rv_t)
        if (gimple_ctypes.TypeLattice.is_cstr(_rv_ts)
                or gimple_ctypes.TypeLattice.is_word(_rv_ts)
                or gimple_ctypes.TypeLattice.ends_in_star(_rv_ts)):
            _rv_word = gen._to_int64(_rv_ts, _rv_v)
            _exc_tag = gen._new_temp('int64_t')
            gen._rt_into(_exc_tag, 'mojo_exc_text_type', [_rv_word])
            _exc_zero = gen._new_val('int64_t', '0')
            _is_exc_val = gen._cmp(_exc_tag, '!=', _exc_zero)
            _bb_from_val = gen._new_bb()
            _bb_raise_val = gen._new_bb()
            gen._cond_goto(_is_exc_val, _bb_from_val, _bb_raise_val)
            gen._emit_label(_bb_from_val)
            gen._rt_void('mojo_exc_type_set', [_exc_tag])
            _exc_vp = gen._cast('void *', _rv_v)
            gen._rt_void('mojo_exc_obj_set', [_exc_vp])
            if gimple_ctypes.TypeLattice.is_cstr(_rv_ts):
                _exc_mp = _rv_v
            else:
                _exc_mp = gen._cast('char *', _rv_v)
            gen._rt_void('mojo_exc_msg_set', [_exc_mp])
            gen._goto(_bb_raise_val)
            gen._emit_label(_bb_raise_val)
            gen._rt_void('mojo_raise', [])
            return

    # Evaluate the message argument ONCE, before tagging the exception:
    # CPython evaluates the constructor argument first, so a call message
    # (`raise ValueError(mk())`, `str(e)`, `"...".format(...)`, a subscript)
    # runs before the raise is tagged, and an exception raised BY that
    # evaluation keeps its own type instead of being tagged as this one.
    # The lowered value is reused for `StopIteration(x)`'s value word below
    # rather than lowering the argument a second time (a call message with
    # side effects would otherwise run twice).
    #
    # Which messages are evaluated: for a plain exception class, ANY
    # expression shape -- the result type is checked before use (below),
    # which is what the old literal/name/concatenation gate approximated by
    # shape. For a struct-field class the old shapes only are kept: its
    # object slot is meant to hold an instance, and evaluating an arbitrary
    # call there is what reached never-lowered code in
    # `std/python/python_object`'s `raise Error(String.format(...,
    # _get_type_name(self)))` (a gcc int-from-pointer error). A struct
    # class keeps that behaviour exactly; builtin exceptions (the shapes
    # `str(e)` is read through `char *`) take the general path.
    _struct_exc = False
    if exc_name and exc_name in gen.struct_field_types \
            and len(gen.struct_field_types[exc_name]) > 0:
        _struct_exc = True
    # Only Mojo's `Error` is raised with such calls. A struct class reaching
    # here by another name is one whose bases this unit never saw (an imported
    # `CodegenError`): its message is evaluated like any exception's, else the
    # handler read whatever the previous raise had left.
    _old_msg_shape = exc_name != 'Error' or isinstance(
        msg_arg, (gimple_ctypes.StringLiteral, gimple_ctypes.IdentExpr,
                  gimple_ctypes.BinaryOp))
    _orig_t = ''
    _orig_v = ''
    _msg_v = ''
    _has_text = False
    if msg_arg is not None and (not _struct_exc or _old_msg_shape
                                or exc_name == 'StopIteration'):
        _orig_t, _orig_v = gen.lower_expr(msg_arg)
        if gimple_ctypes.TypeLattice.is_cstr(_orig_t):
            _msg_v = _orig_v
            _has_text = True
        elif not _struct_exc and (
                gen._is_none_literal(msg_arg)
                or gimple_ctypes.TypeLattice.is_tstr_template(_orig_t)
                or gimple_ctypes.TypeLattice.is_tstr_interpolation(_orig_t)
                or gimple_ctypes.TypeLattice.is_bool(_orig_t)
                or gimple_ctypes.TypeLattice.is_int_word(_orig_t)
                or gimple_ctypes.TypeLattice.is_c_int(_orig_t)
                or gimple_ctypes.TypeLattice.is_i8(_orig_t)
                or gimple_ctypes.TypeLattice.is_i16(_orig_t)
                or gimple_ctypes.TypeLattice.is_i32(_orig_t)
                or gimple_ctypes.TypeLattice.is_u8(_orig_t)
                or gimple_ctypes.TypeLattice.is_u16(_orig_t)
                or gimple_ctypes.TypeLattice.is_u32(_orig_t)
                or gimple_ctypes.TypeLattice.is_uword(_orig_t)
                or gimple_ctypes.TypeLattice.is_fp16(_orig_t)
                or gimple_ctypes.TypeLattice.is_double(_orig_t)
                or gimple_ctypes.TypeLattice.is_c_float(_orig_t)
                or gimple_ctypes.TypeLattice.is_bytes(_orig_t)
                or gimple_ctypes.TypeLattice.is_memoryview(_orig_t)
                or gimple_ctypes.TypeLattice.is_list(_orig_t)
                or gimple_ctypes.TypeLattice.is_set(_orig_t)
                or gimple_ctypes.TypeLattice.is_dict(_orig_t)
                or (gimple_ctypes.TypeLattice.ends_in_star(_orig_t)
                    and gimple_exprtypes._struct_name_of(_orig_t)
                    in gen.struct_field_types)):
            # A non-string single argument: CPython's `str(e)` is
            # `str(arg)`, which is `_stringify_value`'s contract. Restricted
            # to the types that helper spells with a dedicated branch --
            # the scalar/bytes/container spellings and, for a struct type
            # this compile registered, its `__str__`/`__repr__` dispatch --
            # so an unregistered pointer message drops to the empty text
            # below instead of a guess.
            _msg_v = gen._stringify_value(_orig_t, _orig_v, msg_arg)
            _has_text = True
    if exc_name:
        # A raise with NO usable message text (`raise StopIteration`,
        # `raise ValueError()`, or a message that yielded no text above)
        # still needs an exception object: the handler binds it as the empty
        # text. Setting only the type left the object and message slots holding
        # whatever the previous raise set, so `str(e)` read stale text, or NULL
        # printed as `None`. A struct-field class (its object is an instance,
        # built below / bound as that struct) keeps the type-only path.
        if not _has_text and not _struct_exc:
            gen._rt_void('mojo_exc_set_empty', [f"{gen._exc_type_id(exc_name)}"])
        else:
            gen._rt_void('mojo_exc_type_set', [f"{gen._exc_type_id(exc_name)}"])
    if exc_name == 'StopIteration' and isinstance(val, gimple_ctypes.CallExpr) and len(val.args) == 1:
        # `raise StopIteration(x)`: `ex.value` is x (set AFTER the type, which clears it).
        if _orig_t and not gimple_ctypes.TypeLattice.is_double(_orig_t):
            gen._void_call('mojo_exc_value_set', [('int64_t', gen._to_int64(_orig_t, _orig_v))])
    if exc_name == 'SystemExit' and not _struct_exc:
        # SystemExit carries its exit code for the uncaught handler (mojo_raise).
        # An int/bool code, or no-arg/None, exits with that code (None/no-arg => 0);
        # a string/other code means "print message, exit 1". Store the int code in
        # exc_value (after the type set, which clears it) so mojo_raise can tell
        # them apart. sys.exit() is lowered to raise SystemExit, so this is what
        # makes uncaught sys.exit(3) exit 3 rather than print a traceback.
        if msg_arg is None or gen._is_none_literal(msg_arg):
            gen._void_call('mojo_exc_value_set', [('int64_t', gen._new_val('int64_t', '(int64_t)0'))])
        elif _orig_t and (gimple_ctypes.TypeLattice.is_int_word(_orig_t)
                          or gimple_ctypes.TypeLattice.is_c_int(_orig_t)
                          or gimple_ctypes.TypeLattice.is_bool(_orig_t)
                          or gimple_ctypes.TypeLattice.is_i8(_orig_t)
                          or gimple_ctypes.TypeLattice.is_i16(_orig_t)
                          or gimple_ctypes.TypeLattice.is_i32(_orig_t)
                          or gimple_ctypes.TypeLattice.is_u8(_orig_t)
                          or gimple_ctypes.TypeLattice.is_u16(_orig_t)
                          or gimple_ctypes.TypeLattice.is_u32(_orig_t)
                          or gimple_ctypes.TypeLattice.is_uword(_orig_t)):
            gen._void_call('mojo_exc_value_set', [('int64_t', gen._to_int64(_orig_t, _orig_v))])
    if _has_text:
        # The message must OUTLIVE the raise. An f-string / concatenation is
        # a fresh heap temp (and a message held in a local is owned by its
        # frame), and the unwind that follows `mojo_raise` frees both -- so
        # `str(e)` / `e.args[0]` read freed memory (garbage text, or empty).
        # The exception object and the runtime's message slot get their own
        # registered copy. Any expression is handled, not just a literal or
        # a name: `raise X(f"...")` and `raise X(a + b)` carried no message
        # at all before.
        # Build exception object with args list (root cause: args must travel
        # with object). The object is the message text with the args list in a
        # header before it (`mojo_exc_text_new`), so the handler's bound `e` is
        # the string every consumer expects and `e.args` is still reachable.
        exc_text = ggc._build_exc_text(gen, exc_name if exc_name else '', _msg_v)
        gen._rt_void('mojo_exc_obj_set', [exc_text])
        gen._rt_void('mojo_exc_msg_set', [exc_text])
        # The exception keeps only the registered dup `mv` above, never the
        # lowered argument itself. When the text IS that argument and it is
        # a fresh temp (`raise ValueError(s[1:4])`), nothing else references
        # it, and the unwind would leak it: free it here, once the dup and
        # the exception text have been built from it. The non-text arms
        # (`_stringify_value`) produce their own temp and are not freed here.
        if _msg_v == _orig_v and ginf.is_fresh_container_operand(gen, msg_arg, _msg_v):
            ginf.free_fresh_container(gen, _msg_v, 'char *')

    gen._rt_void('mojo_raise', [])




def _exc_key_listed(keys: list, key: str) -> bool:
    """Whether `key` (a handler's `exc_handler_key` text) is in `keys`. Typed `str`
    parameters on purpose: a `==` over untyped strings compares ADDRESSES in the
    compiled compiler, and every key is a freshly built f-string."""
    for _i in range(len(keys)):
        if _as_str(keys[_i]) == key:
            return True
    return False


def _handler_exc_all_names(gen, h):
    """Every exception type name a handler catches. A single-type handler
    yields one name; a parenthesized `except (A, B):` yields all of them."""
    if isinstance(h.exc_type, list):
        return h.exc_type
    one = gen._handler_exc_name(h)
    if one is None:
        return []
    return [one]




def _emit_except_handler(gen, handler, node, bb_after: str):
    """Emit one except-handler's binding + body + finally + exit goto.
    A plain method (not a closure nested in _gen_stmt_TryStmt): this file
    self-hosts, and a large method with several nested `def`s pushed
    _gen_stmt_TryStmt's own compiled form into a code path that mishandled
    it — kept flat here instead."""
    had_c_name = False
    restore_c_name = None
    was_except_as_char = False
    added_except_as = False
    bound_except_tag = False
    had_except_tag = False
    restore_except_tag = None
    had_var_type = False
    restore_var_type = None
    # `_as_str`, not the bare call result: `_handler_bind_name` has
    # multiple return paths (`h.name`, `h.exc_type`, `None`), and the
    # self-hosted backend's whole-function type-unification erased its
    # return type to int64_t instead of `str | None`. Every dict write
    # below keyed off the erased `bind_name` (`gen.var_types[bind_name]
    # = exc_ctype`, `gen._c_names[bind_name] = bound`) then stored under
    # a garbage/stringified-pointer key instead of the real name (e.g.
    # "e") — so a later `note(e)` call-argument lookup for the literal
    # string "e" always missed both dicts and fell back to a plain
    # `(int64_t)0` default instead of reading the correctly-bound
    # `char *` temp holding the caught exception's value. Confirmed via
    # a --dump-full fire.py sibling-import diff (mojo_exc_obj_get()'s
    # result silently discarded at every `except Exception as e:` call
    # site referencing `e`) and reproduced standalone with a 2-line
    # `except Exception as e: note(e)`.
    bind_name = _as_str(gen._handler_bind_name(handler))
    _exc_obj_bound = False
    # The caught exception object to free at this handler's fall-through
    # exit (`mojo_exc_free`), or '' when this handler keeps it alive: a
    # struct-bound exception (not a message block), a boxed name (the box
    # outlives the handler), or a binding the ownership analysis did not
    # prove non-escaping. Set at the binding below; emitted after the
    # inline finally copy, on the fall-through path only.
    _exc_free_ptr = ''
    if bind_name:
        # Exception handlers are typed as pointers to exception objects.
        exc_type_name = gen._handler_exc_name(handler)
        # A user exception class WITHOUT fields of its own (`class Shape(Exception):
        # pass`) is raised as a plain message object like a builtin one
        # (`_gen_stmt_RaiseStmt` builds a MojoExc, never a `Shape`), so it is
        # bound as the message too: casting that object to `Shape *` made
        # `str(e)` read freed or foreign memory.
        if (exc_type_name and exc_type_name in gen.struct_field_types
                and len(gen.struct_field_types[exc_type_name]) > 0):
            exc_ctype = f"{exc_type_name} *"
            # A struct-bound exception object is str()ed as the message its
            # `__init__` recorded (`Exception.__init__` -> the runtime msg
            # slot). `_gen_print` needs to know which NAMES are such objects:
            # printing the receiver itself as a `%s` would print its address,
            # which is what flow/17's `print("limit:", e, ...)` did. Recorded
            # for exactly this handler body and dropped after it, like
            # `_except_as_names` below.
            gen._exc_obj_names.add(bind_name)
            _exc_obj_bound = True
        else:
            # Builtin exceptions (ValueError, KeyError, ...) and bare
            # `except as e` have no struct: the object slot is populated
            # as a bare message string (see _gen_stmt_RaiseStmt), so bind
            # as char * — matches what is actually stored instead of an
            # opaque void * that would print as a raw address.
            exc_ctype = 'char *'
            # Track that `bind_name` is, for the extent of this handler's
            # body, an except-as-bound `char *` exception object — see
            # `self._except_as_names`'s own docstring for why this is
            # needed (a caught exception has no struct type for ordinary
            # MemberExpr dispatch to key off). Save/restore exactly like
            # `had_c_name`/`restore_c_name` just below, so a second,
            # sequential `except ... as e:` in the same function (or a
            # nested one shadowing an outer binding) can't leave a stale
            # entry once this handler's body is done.
            was_except_as_char = bind_name in gen._except_as_names
            if not was_except_as_char:
                gen._except_as_names.add(bind_name)
                added_except_as = True
            # Snapshot the caught exception's type tag while it is the live
            # exception: `type(e).__name__` reads it (the bound value is the
            # message `char *`, which would otherwise classify as "str"), and
            # a nested handler in this body can overwrite `_mojo_exc_type`.
            had_except_tag = bind_name in gen._except_as_name_tags
            restore_except_tag = gen._except_as_name_tags.get(bind_name)
            _etag_tmp = gen._new_temp('int64_t')
            gen._rt_into(_etag_tmp, 'mojo_exc_type_get', [])
            gen._except_as_name_tags[bind_name] = _etag_tmp
            bound_except_tag = True

        # Bind through a fresh, guaranteed-unique C temp rather than
        # declaring `handler.name` itself as a plain local: GCC's raw
        # -GIMPLE parser trips when the same plain local is assigned from
        # two different, non-dominating basic blocks — which is exactly
        # what happens when two separate try/except statements in the
        # same function both bind the same name (commonly `e`). It
        # re-interprets the second assignment as an implicit-int
        # redeclaration instead of a plain store (found self-hosting
        # gimple_codegen.py's own _compile_imported_module, which has two
        # sequential `except Exception as e:` blocks). _c_names — the
        # same rename table _declare_var uses for keyword/shadow
        # collisions — redirects every reference to `handler.name` inside
        # this handler's body to the fresh temp, and is restored after so
        # an unrelated same-named binding elsewhere in the function is
        # unaffected.
        # FORCE (not setdefault) bind_name's var_types entry to
        # exc_ctype for the extent of this handler's body, saving/
        # restoring exactly like `_c_names`/`had_c_name`/
        # `restore_c_name` just below. `setdefault` was wrong: if
        # `bind_name` (commonly `e`) was already used earlier in this
        # SAME function for an unrelated, differently-typed local (e.g.
        # a plain assignment `e, self._inject_exc = self._inject_exc,
        # None` above this try/except -- see
        # _ThreadedGenerator._resume, myinterpreter.py), `var_types
        # [bind_name]` already existed (typically `int64_t`, the
        # generic boxed default) and setdefault left it untouched.
        # `_c_names` already correctly redirects every REFERENCE inside
        # this handler's body to the fresh, correctly-typed `bound`
        # temp below, but `lower_expr(IdentExpr(bind_name))` reports
        # its TYPE from `var_types`, not from the C variable it
        # resolves to -- so a caller like `_emit_call` computing
        # argument-coercion casts saw the STALE `int64_t` type tag
        # paired with the correctly-cast `char *`-typed C value, read
        # `ptype == atype` (both nominally `int64_t`) as "no coercion
        # needed", and silently passed the raw pointer bits where the
        # callee's own declared `int64_t` parameter expected a real
        # int64_t -- invisible under a `__GIMPLE`-tagged caller (raw
        # GIMPLE bypasses gcc's normal call-argument type checking),
        # exposed as a hard "-Wint-conversion" error only once the
        # calling method genuinely lost `__GIMPLE` for an unrelated,
        # correct reason (containing its own real `setjmp`). See
        # “setting/getting an arbitrary attribute on a generically-typed object”'s
        # "Segfault root-caused" section for the full mechanism.
        had_var_type = bind_name in gen.var_types
        restore_var_type = _elem_name(gen.var_types.get(bind_name))
        _var_put(gen, bind_name, exc_ctype)
        had_c_name = bind_name in gen._c_names
        restore_c_name = gen._c_names.get(bind_name)
        # BUG-2026-035 residual D: the caught object is never an fw int —
        # discard any fw provenance the name carried for the handler body's
        # extent. The `_c_names` redirect below points reads at the fresh
        # `bound` temp and the original slot is never written, so the
        # permanent discard is sound (conservative: after the handler, the
        # restored binding keeps no fw evidence — it only ever loses it).
        ginf._fw_set_local(gen, bind_name, False)

        # Retrieve the exception object from the runtime.
        # Use a temp to avoid casting function call results in GIMPLE.
        temp_var = gen._new_temp('void *')
        gen._rt_into(temp_var, 'mojo_exc_obj_get' if _exc_obj_bound
                     else 'mojo_exc_obj_or_msg', [])
        bound = gen._new_temp(exc_ctype)
        build.assign(gen, f'{bound}', f'({exc_ctype}) {temp_var}')
        # The name is a heap box when a nested closure or a class declared in
        # THIS function captures it by reference. References inside the
        # handler go through `bound` above, but the box is what the capture
        # reads, so the caught object has to land there too; without this the
        # method read the box's uninitialised payload. Resolve the box lvalue
        # BEFORE the `_c_names` redirect below, or `_write_dest` follows that
        # redirect and dereferences the handler temp instead of the box.
        _box_dest = None
        if bind_name in getattr(gen, '_boxed_mut_locals', {}):
            _box_dest = gen._write_dest(bind_name)
        gen._c_names[bind_name] = bound
        if _box_dest is not None:
            _box_ct = gen._boxed_mut_locals[bind_name]
            build.assign(gen, f'{_box_dest}', f'({_box_ct}) {bound}')
        # Free the message block at fall-through only when the analysis
        # proved every mention of this name is a sanctioned read inside a
        # handler binding it (analyze_exc_bindings) -- never for a struct
        # instance or a boxed name, whose pointer outlives this handler.
        if not _exc_obj_bound and _box_dest is None \
                and bind_name in gen._exc_free_names:
            _exc_free_ptr = bound
    elif _exc_key_listed(gen._exc_free_bare, ownership_destruct.exc_handler_key(handler)):
        # A nameless handler (bare `except:` / typed with no `as`) the
        # analysis cleared (analyze_bare_exc_handlers): capture the live
        # exception object now, at handler entry, so the fall-through free
        # releases THIS block even if a nested handler inside the body
        # overwrites the globals with its own exception meanwhile.
        _bare_temp = gen._new_temp('void *')
        gen._rt_into(_bare_temp, 'mojo_exc_obj_get', [])
        _bare_bound = gen._new_temp('char *')
        build.assign(gen, f'{_bare_bound}', f'(char *) {_bare_temp}')
        _exc_free_ptr = _bare_bound
    gen._last_was_terminal = False
    # An early `return` INSIDE a handler must run the `finally` before it
    # returns, exactly like one in the try body (`_gen_stmt_TryStmt`'s own
    # `bb_finally` frame). The handler body used to be emitted with no frame,
    # so `except X: return -1` emitted the `return` where it stood and the
    # `finally` copy below became unreachable dead code:
    # `try: ... except ZeroDivisionError: return -1 ... finally: print(...)`
    # printed nothing for the handler's own finally (flow/15's `nested(0)`).
    # The frame rewrites each return to `mojo_exc_pop (); goto <handler
    # finally>;`, the landing pad below runs the finally once and returns the
    # saved value. The fall-through path still runs the inline copy, and the
    # landing pad is emitted AFTER it, so neither path runs it twice.
    _hframe = None
    if node.finally_body:
        _hframe = ginf.new_emit_frame('try')
        _hframe.bb_finally = gen._new_bb()
        # The try's region was popped at the `bb_exc` landing before this
        # handler ran, so a return here must not pop it a second time.
        _hframe.region_open = False
        ginf.push_emit_frame(gen, _hframe)
    try:
        _bscope = ginf._open_block_scope(gen)
        # Names the try body binds to a statically resolved import cannot
        # fail to import, so this handler is dead for them: its re-import
        # must not rebind them (see `_collect_body_import_arms`).
        import mojo.backend_gimple.emit_funcs as _ggf_dead
        _ggf_dead._push_dead_handler_imports(
            gen, _ggf_dead._statically_bound_import_names(
                gen, list(node.body or []) + list(getattr(node, 'else_body', None) or [])))
        for s in handler.body:
            gen.gen_stmt(s)
        _ggf_dead._pop_dead_handler_imports(gen)
        ginf._close_block_scope(gen, _bscope)
    finally:
        if _hframe is not None:
            ginf.pop_emit_frame(gen)
    if node.finally_body:
        _bscope = ginf._open_block_scope(gen)
        for s in node.finally_body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
    # Only emit goto if the exception handler didn't end with a return.
    # The fall-through also frees the caught exception object when the
    # ownership analysis proved this handler's reference is the only one
    # (`_exc_free_ptr`, set at the binding above): after the inline finally
    # copy, so a finally body still sees the live exception, and only on
    # this path -- a return/break/continue/raise exit from the handler
    # jumps elsewhere and keeps today's leak, the safe direction.
    if not gen._last_was_terminal:
        if _exc_free_ptr:
            gen._rt_void('mojo_exc_free', [_exc_free_ptr])
        gen._goto(bb_after)
    # The early-return landing pad (see `_hframe` above): the handler body
    # jumped here with the return value saved, and the finally copy just
    # emitted is not on this path.
    if _hframe is not None and _hframe.saw_return:
        gen._emit_label(_hframe.bb_finally)
        _bscope = ginf._open_block_scope(gen)
        for s in node.finally_body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
        if _hframe.has_return_value:
            gen._ret(f"{_hframe.return_value}")
        else:
            # A valueless `return;` in the handler: `_gen_stmt_ReturnStmt`
            # rewrites a non-void `return` to a typed `return 0`/None temp,
            # so this arm is the void (generator) body, exactly as
            # `_gen_stmt_TryStmt`'s own deferred-return block documents.
            gen._ret_void()
    if bind_name:
        if had_c_name:
            gen._c_names[bind_name] = restore_c_name
        else:
            del gen._c_names[bind_name]
        if had_var_type:
            _var_put(gen, bind_name, restore_var_type)
        else:
            del gen.var_types[bind_name]
        if added_except_as:
            gen._except_as_names.discard(bind_name)
        if bound_except_tag:
            if had_except_tag:
                gen._except_as_name_tags[bind_name] = restore_except_tag
            else:
                gen._except_as_name_tags.pop(bind_name, None)
    if _exc_obj_bound:
        gen._exc_obj_names.discard(bind_name)


def _unpack_word_container_guard(gen, w: str, pred: str, lenfn: str, ctype: str,
                                 n64: str, m64: str, mode: int,
                                 bb_done: str) -> None:
    """One word-container arm of `_unpack_len_guard`: if `w` really is a
    `ctype` (per the runtime registry `pred`), raise CPython's ValueError when
    its length (`lenfn`) disagrees with `n64`, else fall through to the next
    predicate. `n64`/`m64` are the caller's pre-made literal temps (see that
    function); `bb_done` is the shared exit the successful arm jumps to.

    Split out of `_unpack_len_guard` so the three container kinds are three
    calls with LITERAL strings rather than a loop over a tuple table — a
    multi-target `for` over tuples re-boxes every string on the self-hosted
    path, which would hand `pred`/`lenfn`/`ctype` to the emitters as decimal
    addresses.
    """
    _is_c = gen._call_expr('int', pred, [('int64_t', w)])
    _bb_try = gen._new_bb(); _bb_next = gen._new_bb()
    gen._cond_goto(_is_c, _bb_try, _bb_next)
    gen._emit_label(_bb_try)
    _cp = gen._coerce_to_type('int64_t', ctype, w)
    _ln = gen._rt_call('int64_t', lenfn, [_cp])
    _is_ok = gen._new_temp('_Bool')
    gen._binop_into(_is_ok, _ln, '>=' if mode == 2 else '==', n64)
    _bb_ok = gen._new_bb(); _bb_bad = gen._new_bb()
    gen._cond_goto(_is_ok, _bb_ok, _bb_bad)
    gen._emit_label(_bb_bad)
    gen._rt_void('mojo_raise_unpack_error', [f'{n64}', f'{_ln}', f'{m64}'])
    gen._goto(_bb_ok)
    gen._emit_label(_bb_ok)
    gen._goto(bb_done)
    gen._emit_label(_bb_next)


def _raise_unpack_value_error(gen, msg: str) -> None:
    """Raise `ValueError(msg)` with `str(e)` EXACTLY `msg`.

    The runtime's `mojo_raise_unpack_error` helper builds the same two texts
    and likewise stores the bare detail (the "ValueError: " prefix belongs
    only to the uncaught form, rebuilt from the tag by `mojo_raise`'s
    printer), so the two spellings agree on `str(e)`. This emits the same
    sequence a program's own `raise ValueError("...")` lowers to
    (`_gen_stmt_RaiseStmt`), which is prefix-free and keeps the message
    owned for the handler."""
    _mv = gen._call_expr('char *', 'mojo_str_dup_registered',
                         [('char *', gen._intern_string(
                             gimple_ctypes._c_escape(msg)))])
    _args = gen._new_temp('MojoList *')
    gen._rt_into(_args, 'mojo_list_new', [])
    gen._rt_void('mojo_list_append_str', [_args, _mv])
    _tag = gen._new_val('int64_t', f"{gen._exc_type_id('ValueError')}")
    _exc = gen._call_expr('char *', 'mojo_exc_text_new',
                          [('int64_t', _tag), ('char *', _mv),
                           ('MojoList *', _args)])
    gen._rt_void('mojo_exc_obj_set', [_exc])
    gen._rt_void('mojo_exc_msg_set', [_exc])
    gen._rt_void('mojo_raise', [])


def _unpack_namedtuple_fields(gen, vtype, v, targets: list) -> bool:
    """`a, b, c = <namedtuple value>` — read the class's fields IN ORDER into
    the targets. True when `vtype` is a namedtuple class this module lowered
    (so the statement is handled), False otherwise.

    A namedtuple value has named fields and no tuple protocol: indexing it read
    struct storage as a tuple (`p[0]` printed a stack address), which is why
    every other tuple operation on one is still refused. UNPACKING is the one
    operation the lowered class can serve exactly — the field order is the
    class's own — and CPython's own semantics are pure field access. Keyed on
    the value's STATIC C type (not on a tracked name), so it also reaches a
    namedtuple RETURNED by a call: platform.py's
    `system, release, _ , _ = ios_ver()` unpacks `IOSVersionInfo(...)` through
    `ios_ver`'s return type, which no name tracking at the desugar can see.

    A target count that differs from the field count is CPython's ValueError
    ("too many values to unpack (expected N)" / "not enough values to unpack
    (expected N, got M)"), raised at this statement so an enclosing
    `except ValueError:` catches it; `mojo_raise_unpack_error` takes the
    TARGET count as `expected` and the VALUE length as `got`, exactly the
    counts CPython prints."""
    if not isinstance(vtype, str):
        return False
    base = vtype.rstrip(' *')
    if base not in (getattr(gen, '_namedtuple_class_names', None) or ()):
        return False
    _fields = list((gen.struct_field_types.get(base) or {}).keys())
    # A synthesized type-id member is storage, not a namedtuple field.
    _fields = [_f for _f in _fields if _as_str(_f) != '__mojo_type_id']
    if not _fields:
        return False
    # A STARRED target (`a, *rest = nt`) needs the tuple protocol for the
    # middle fields, and the class has none. Refuse it (the caller's
    # `_refuse_namedtuple_tuple_use` names the reason) rather than lowering a
    # list whose element kinds a namedtuple's mixed field types cannot all
    # carry: built naively that path raised `TypeError: object is not
    # iterable` at RUN time, which is worse than a compile-time refusal.
    for _st_t in targets:
        if isinstance(_st_t, gimple_ctypes.UnaryOp) and _as_str(_st_t.op) == '*':
            return False
    _n = len(targets)
    if _n != len(_fields):
        # CPython names the TARGET count as "expected" and the VALUE length as
        # "got": a 4-field value unpacked into 2 names is "too many values to
        # unpack (expected 2)".
        if len(_fields) > _n:
            _msg = 'too many values to unpack (expected %d)' % _n
        else:
            _msg = 'not enough values to unpack (expected %d, got %d)' % (
                _n, len(_fields))
        _raise_unpack_value_error(gen, _msg)
        # The raise never returns; bind the targets anyway so every later read
        # of them still has a declared C type to lower against.
        for _t in targets:
            if isinstance(_t, gimple_ctypes.IdentExpr):
                gen._assign_target(_t, 'int64_t',
                                   gen._new_val('int64_t', '0'))
        return True
    for _i in range(_n):
        _fname = _as_str(_fields[_i])
        _ftype = gen.struct_field_types[base][_fname]
        _t = gen._new_temp(_ftype)
        gen._copy(f"{_t}", f"{v}->{gimple_ctypes._safe_field(_fname)}")
        gen._assign_target(targets[_i], _ftype, _t)
    return True


def _unpack_len_guard(gen, vtype: str, v: str, n_targets: int,
                      mode: int = 0, pairs: bool = False) -> None:
    """Emit CPython's `ValueError` when the iterable being unpacked has the
    wrong length: `mode` 0 = exactly `n_targets`, 2 = at least (starred target).
    The runtime picks the exact text from the two counts (see
    `mojo_raise_unpack_error`).

    The single-iterable unpack path below indexes each target's slot with no
    length test, so a short iterable read past its end and a long one dropped
    the excess -- both silently. `left, right = text.split(",")` on "10"
    produced a garbage `right` (read as 0), so flow/16's `parse_pair("10")`
    took a ZeroDivisionError branch where CPython raises ValueError from the
    unpack itself. Emitted only for the containers whose length this runtime
    can ask; a generator or an erased word keeps the old behaviour rather than
    being materialized on a path that was never measured.

    `pairs` is for a tagged nested generator tuple box ([tag, word] pairs):
    the logical length is half the physical list length (see the list arm).
    """
    # The two literal arguments go through REAL temps each, at the top:
    # `_rt_void` takes VALUES, and an int64_t temp is what the WORD arm
    # below needs before the type dispatch runs. The temps are declared
    # int64_t, so the initializer needs no cast — a cast spelled in the
    # text would be a cast-as-text (and -fgimple rejects a cast as a call
    # operand).
    n64 = gen._new_val('int64_t', str(n_targets))
    _m64 = gen._new_val('int64_t', str(mode))
    if gimple_ctypes.TypeLattice.is_list(vtype):
        ln = gen._rt_call('int64_t', 'mojo_list_len', [f"{v}"])
        if pairs:
            # A tagged nested generator tuple box packs [tag, word] pairs
            # (`__mojo_tuple_box_tag_K`), so its physical length is TWICE
            # the logical tuple length CPython counts. Halve before the
            # compare (and before the error text reads `got`): comparing
            # the physical length against the target count raised
            # "too many values to unpack" on every well-formed tagged
            # unpack (`nm, = args` over a 1-tuple whose box has 2 slots).
            _half = gen._new_temp('int64_t')
            _two = gen._new_val('int64_t', '2')
            gen._binop_into(_half, ln, '/', _two)
            ln = _half
    elif gimple_ctypes.TypeLattice.is_cstr(vtype):
        # A str unpacks its CHARACTERS, so the count is the codepoint count,
        # not strlen of a UTF-8 byte sequence.
        ln = gen._rt_call('int64_t', 'mojo_str_codepoint_len', [f"{v}"])
    elif gimple_ctypes.TypeLattice.is_bytes(vtype):
        ln = gen._rt_call('int64_t', 'mojo_bytes_len', [f"{v}"])
    elif gimple_ctypes.TypeLattice.is_dict(vtype):
        ln = gen._rt_call('int64_t', 'mojo_dict_len', [f"{v}"])
    elif gimple_ctypes.TypeLattice.is_set(vtype):
        ln = gen._rt_call('int64_t', 'mojo_set_len', [f"{v}"])
    elif gimple_ctypes.TypeLattice.is_int_word_or_voidp(vtype):
        # A WORD whose runtime kind is a CONTAINER (a dict subscript, a boxed
        # member, a call result typed `int64_t`): CPython's unpack raises
        # ValueError on a length mismatch, but with no static container type
        # the slot reads went straight past the end — `description, argspecs,
        # _ = commands[cmdname]` on a one-element list raised IndexError
        # instead (the c-analyzer's CLI wall). Probe the registry for each
        # container kind this runtime can measure; a word that is none of them
        # (a generator, an opaque handle) keeps the old behaviour, because it
        # has no slot layout here to guard.
        #
        # Three calls with LITERAL strings, not a loop over a tuple table: a
        # `for pred, lenfn, ct in (...)` target unpacks boxes on the
        # self-hosted path, and the f-string/predicate arguments would be
        # decimal addresses (the trap this file's other emission loops avoid).
        _w = gen._to_int64(vtype, v)
        _bb_done = gen._new_bb()
        _unpack_word_container_guard(gen, _w, 'mojo_is_registered_list',
                                     'mojo_list_len', 'MojoList *',
                                     n64, _m64, mode, _bb_done)
        _unpack_word_container_guard(gen, _w, 'mojo_is_registered_dict',
                                     'mojo_dict_len', 'MojoDict *',
                                     n64, _m64, mode, _bb_done)
        _unpack_word_container_guard(gen, _w, 'mojo_is_registered_set',
                                     'mojo_set_len', 'MojoSet *',
                                     n64, _m64, mode, _bb_done)
        gen._emit_label(_bb_done)
        return
    else:
        return
    ok = gen._new_temp('_Bool')
    gen._binop_into(ok, ln, '>=' if mode == 2 else '==', n64)
    bb_ok = gen._new_bb()
    bb_bad = gen._new_bb()
    gen._cond_goto(f"{ok}", bb_ok, bb_bad)
    gen._emit_label(bb_bad)
    # `n64`/`_m64` are the temps declared at the top (a cast as a call operand
    # is rejected by -fgimple); reachable whenever a STARRED target unpacks a
    # list/str/bytes/dict/set (`*values, _ = cls._parse(raw)`,
    # Tools/c-analyzer/c_common/tables.py), which was 188 gcc errors in the
    # c-analyzer build before this.
    gen._rt_void('mojo_raise_unpack_error', [f'{n64}', f'{ln}', f'{_m64}'])
    # `mojo_raise` never returns, but -fgimple wants every branch to name its
    # successor explicitly (the same rule every other raiser call obeys).
    gen._goto(bb_ok)
    gen._emit_label(bb_ok)


def _absent_from_import_module(gen, stmt) -> str:
    """The absent-accelerator module name a try-body `from X import ...`
    names, or '' when X resolves to a real home in this compile.

    Only a RELAXED compile asks (the dylib driver's real-Lib rule in
    `build_stdlib_dylib.compile_module_to_c`): a Lib translator has no
    interpreter fallback, so a from-import of a CPython builtin C
    accelerator the compiled world does not carry (`_warnings` in
    Lib/warnings.py) previously fake-succeeded -- it emitted no C at
    all, the try body ran its success path, and the source's own
    pure-Python fallback (`except ImportError: _setup_defaults()`)
    never ran. Resolvable means any source home this compiler can
    already find for the name: `_parsed_import`'s candidate paths
    (which include the host Lib roots for a dylib member, the
    emit_resolve round-6 rule) or a local sibling's exports. Relative
    imports and the runtime-provided `sys`/`builtins` never qualify.
    """
    if not getattr(gen, 'relaxed_imports', False):
        return ''
    _mod = _as_str(stmt.module)
    if not _mod or _mod.startswith('.'):
        return ''
    if _mod == 'sys' or _mod == 'builtins':
        return ''
    if _mod in getattr(gen, '_compiled_modules', {}):
        return ''
    try:
        _pi = gen._parsed_import(_mod)
    except Exception:
        return ''
    if _pi and _as_str(_pi[0]):
        return ''
    try:
        _exp = gen._local_sibling_module_exports(_mod)
    except Exception:
        _exp = None
    if _exp and _exp[0]:
        return ''
    return _mod


def _try_catches_import_error(gen, node) -> bool:
    """True when some handler of this TryStmt would catch the
    ModuleNotFoundError an absent from-import raises: a bare handler,
    `except ImportError`/`ModuleNotFoundError` (the descendant-tag
    dispatch matches the subclass), or the universal Exception /
    BaseException catch-alls."""
    for _h in (node.handlers or []):
        if _h.exc_type is None:
            return True
        if gen._handler_exc_name(_h) is None:
            return True
        for _nm in _handler_exc_all_names(gen, _h):
            _n = _as_str(_nm)
            if (_n == 'ImportError' or _n == 'ModuleNotFoundError'
                    or _n == 'Exception' or _n == 'BaseException'):
                return True
    return False


def _gen_stmt_TryStmt(gen, node: gimple_ctypes.TryStmt):
    # See _reset_func's own comment on `_func_used_setjmp` -- this
    # function's body is about to emit a real `setjmp`, so whichever
    # enclosing `__GIMPLE`-tagged emitter (_gen_struct_method /
    # _gen_lifted_closure) is generating this statement must drop
    # `__GIMPLE` from its signature.
    gen._func_used_setjmp = True
    # Loop nesting at try-entry: a `break`/`continue` inside the try body
    # only leaves this try's setjmp region if it targets a loop that was
    # ALREADY open here (a loop OUTSIDE the try). A loop opened inside the
    # try body keeps its `continue` within the protected region — popping
    # there is a spurious `mojo_exc_pop()` every iteration, which is
    # exactly what walked `_mojo_exc_top` negative across a full self-host
    # run (`ModuleLoader.load_module_from_path`'s `try: ... for _l in
    # src.split(): ... continue`).
    _entry_loop_depth = len(getattr(gen, 'loop_stack', []))
    gen._try_flow_saved = dict(getattr(gen, '_flow_none_state', {}) or {})
    sj_ret = gen._new_temp('int')
    cond_t = gen._new_temp('_Bool')
    bb_try   = gen._new_bb()
    bb_exc   = gen._new_bb()
    # The "this exception is not handled here" path: run the `finally`, then
    # let the exception keep propagating. Needed for BOTH shapes that reach
    # it — a `try/except/finally` whose handlers all declined to match, and a
    # `try/finally` with no `except` at all.
    bb_exc_reraise = gen._new_bb()
    bb_else  = gen._new_bb() if node.else_body else None
    bb_after = gen._new_bb()

    # Emit setjmp directly in the generated function (not via mojo_try_push
    # wrapper) so the setjmp frame stays live for longjmp from mojo_raise.
    # Use proper GIMPLE pattern with temporaries for increment and address.
    temp_top1 = gen._new_temp('int')
    temp_inc = gen._new_temp('int')
    temp_top2 = gen._new_temp('int')
    temp_addr = gen._new_temp('void *')  # jmp_buf is int[48], use void* to avoid type mismatch
    build.assign(gen, f'{temp_top1}', f'_mojo_exc_top')
    gen._binop_into(temp_inc, temp_top1, '+', '1')
    build.assign(gen, f'_mojo_exc_top', f'{temp_inc}')
    build.assign(gen, f'{temp_top2}', f'_mojo_exc_top')
    # Snapshot the cleanup-thunk stack depth this level unwinds back down to
    # on an exception (doc/OWNERSHIP_MODEL.md's exception-handling option 2)
    # — must happen after the _mojo_exc_top bump above (it indexes the
    # checkpoint table by that level) and before setjmp.
    gen._rt_void('mojo_cleanup_checkpoint_save', [])
    # The cell pointers this region's handler restores (see the bb_exc block
    # below). Taken before setjmp, so the values survive the longjmp.
    _cell_snap = gmp._cattr_snapshot(gen)
    # GIMPLE: pass array element directly to setjmp (decays to int*)
    gen._rt_into(sj_ret, 'setjmp', [f"_mojo_exc_stack[{temp_top2}]"])
    gen._binop_into(cond_t, sj_ret, '!=', '0')
    gen._cond_goto(cond_t, bb_exc, bb_try)

    bb_finally = gen._new_bb() if node.finally_body else None
    bb_finally_done = gen._new_bb() if node.finally_body else None
    bb_do_return = gen._new_bb()  # Label to do the actual return after finally

    gen._emit_label(bb_try)
    _had_terminal = False
    # Save/restore the protected-region list around this body rather than a
    # bare append/pop: a nested function or nested try compiled from this
    # body can leave the list in a different state (a stray pop) before
    # this try returns, which made the bare `pop()` raise
    # `IndexError: pop from empty list` and abort the whole module compile.
    _saved_tlp = list(gen._try_loop_protect)
    _saved_tfb = list(gen._try_finally_bodies)
    gen._try_loop_protect.append(_entry_loop_depth)
    gen._try_finally_bodies.append(node.finally_body if node.finally_body else None)
    # Every line the body emits passes through this region's frame: an early
    # `return` becomes `mojo_exc_pop (); goto {bb_finally};` (or the return
    # itself, after the pop, when there is no `finally`), and the value is
    # kept for the deferred return below. break/continue out of the region
    # are `_emit_try_loop_exit_exc_pops`' job (they read `_try_loop_protect`).
    # See emit_infra.EmitFrame for why this is a frame and not an emitter
    # override.
    _frame = ginf.new_emit_frame('try')
    if bb_finally:
        _frame.bb_finally = bb_finally
    ginf.push_emit_frame(gen, _frame)
    _bscope = ginf._open_block_scope(gen)
    # An absent-accelerator from-import directly in the try body (see
    # `_absent_from_import_module`) raises ModuleNotFoundError here --
    # the failure CPython would deliver for the missing C module --
    # instead of the no-C fake success that used to run the try body's
    # success path. Only when a handler actually catches ImportError:
    # the source already wrote the fallback, this makes it reachable.
    _imp_catch = _try_catches_import_error(gen, node)
    for s in node.body:
        _absent_mod = ''
        if _imp_catch and isinstance(s, FromImportStmt):
            _absent_mod = _absent_from_import_module(gen, s)
        if _absent_mod:
            gen.gen_stmt(RaiseStmt(CallExpr(
                IdentExpr('ModuleNotFoundError'),
                [StringLiteral(_as_str("No module named '" + _absent_mod + "'"))])))
            # The RaiseStmt dispatch sets no terminal flag, so the try
            # body's remaining success-path statements would still emit
            # after `mojo_raise ()` (unreachable, but dead C the handler
            # never needed): stop the body here.
            gen._last_was_terminal = True
        else:
            gen.gen_stmt(s)
        if gen._last_was_terminal:
            _had_terminal = True
            break
    ginf._close_block_scope(gen, _bscope)
    ginf.pop_emit_frame(gen)
    _return_value = _frame.return_value if _frame.has_return_value else None
    _saw_return = [_frame.saw_return]

    gen._try_loop_protect = _saved_tlp
    gen._try_finally_bodies = _saved_tfb

    # Normal fall-through out of the try body: no exception, no early
    # return. `finally` must run EXACTLY ONCE here, then control continues
    # to the `else` clause (which runs its own `finally` afterwards) or
    # straight to `bb_after`. Crucially this path must NOT fall into the
    # early-return `finally` block emitted just below — jump over it.
    # (The previous structure let control fall through the `bb_finally`
    # label AND then re-run the finally body inline, so every plain
    # `try: ... finally: ...` that fell off the end of its try body ran
    # its finally twice — over-counting any counter the finally mutated,
    # and, in a `while` loop around the try, skipping loop iterations.)
    if not _had_terminal:
        gen._rt_void('mojo_exc_pop', [])
        if bb_else:
            gen._goto(f"{bb_else}")
        elif node.finally_body:
            gen._goto(f"{bb_finally_done}")
        else:
            gen._goto(bb_after)

    # Early-`return`-inside-try path: intercepted_emit rewrote each
    # `return X` in the body to `mojo_exc_pop (); goto {bb_finally};`.
    # Run `finally`, then perform the deferred return.
    if bb_finally:
        gen._emit_label(bb_finally)
        _bscope = ginf._open_block_scope(gen)
        for s in node.finally_body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
        if _return_value is not None:
            gen._ret(f"{_return_value}")
        elif _saw_return[0]:
            # A valueless `return;` was intercepted in the try body. Only
            # a void-returning body (a generator body is one) lowers a
            # bare `return` to a literal `return;` — _gen_stmt_ReturnStmt
            # already rewrites the non-void case to `return 0;`/a typed
            # temp, which takes the branch above. So emitting `return;`
            # here is correct and needed: it ends the (generator) body.
            gen._ret_void()
        else:
            # Dead code: no `return` at all in the try body, so nothing
            # jumps to bb_finally. Fall through to bb_after rather than
            # emitting a bare `return;` that would fail -Wreturn-mismatch
            # in a non-void function (real: device_graph.mojo's `region`).
            gen._goto(bb_after)

    # Normal-path `finally` landing pad (only when there is no `else`
    # clause — with an `else`, bb_else runs the finally itself).
    if not _had_terminal and node.finally_body and not bb_else:
        gen._emit_label(bb_finally_done)
        _bscope = ginf._open_block_scope(gen)
        for s in node.finally_body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
        gen._goto(bb_after)

    # Reset terminal state for caller
    if not _had_terminal:
        gen._last_was_terminal = False

    gen._emit_label(bb_exc)
    gen._rt_void('mojo_exc_pop', [])
    # An exception that unwound out of a call may have left a nested execution's
    # cell in a function-scoped class's global (see emit_methods._cattr_restore_
    # begin). This function's own cells are restored here, before any handler
    # or re-raise can read them.
    gmp._cattr_restore_emit(gen, _cell_snap)

    handlers = node.handlers
    if not handlers:
        # `try: ... finally: ...` (no `except`): the exception was never
        # going to be handled here, so it must keep propagating — but only
        # AFTER the finally has run. Falling through instead (which is what
        # this used to do, since the handler-dispatch code below emits
        # nothing when there are no handlers) dropped the exception on the
        # floor entirely: `try: raise ValueError("x") finally: print("c")`
        # printed neither the cleanup nor anything else, and exited 0.
        gen._goto(bb_exc_reraise)
    # `except Exception`/`except BaseException` must catch *anything* —
    # in real Python every raised type is an Exception subclass, but the
    # tag-equality dispatch below has no notion of inheritance, so
    # without this special case `except Exception as e:` only matched a
    # literal Exception tag and let every other exception type (e.g. the
    # very common `except Exception: <log and continue>` guarding a
    # SyntaxError from a speculative/lookahead parse) propagate straight
    # past it — a regression from the old "run whatever handler is here
    # unconditionally" behavior, where this happened to work by
    # accident. Treated as a catch-all (`bare`) the same as a
    # type-less `except:`.
    _UNIVERSAL_CATCH_NAMES = ('Exception', 'BaseException')
    typed = [h for h in handlers
             if gen._handler_exc_name(h) is not None
             and gen._handler_exc_name(h) not in _UNIVERSAL_CATCH_NAMES]
    bare = [h for h in handlers
            if gen._handler_exc_name(h) is None
            or gen._handler_exc_name(h) in _UNIVERSAL_CATCH_NAMES]

    if not typed:
        # Only bare handler(s) (or none) — nothing to dispatch on.
        for handler in bare[:1]:
            gen._emit_except_handler(handler, node, bb_after)
    else:
        # Real per-exception-type dispatch (see mojo_exc_type_set /
        # _exc_type_id): each typed handler matches only its own tag —
        # including when it's the sole handler, so e.g. `except KeyError`
        # correctly lets an unrelated ValueError propagate instead of
        # swallowing it (the old behavior ran whatever single handler was
        # there unconditionally). Tag 0 (untagged: a raise site that
        # couldn't be statically identified, or a bare re-raise of
        # something never tagged) is treated leniently and matches the
        # first typed handler, so pre-existing untyped raises don't
        # regress from "always caught" to "always propagates". A bare
        # handler (no exc_type) matches anything and — mirroring
        # Python's own rule that a bare except must be last — is tried
        # only after every typed handler, regardless of source position.
        # If nothing matches, this try wasn't meant to catch it:
        # propagate to the enclosing frame instead of guessing.
        exc_type_t = gen._new_temp('int64_t')
        gen._declare_var(exc_type_t, 'int64_t')
        gen._rt_into(exc_type_t, 'mojo_exc_type_get', [])

        # Plain loop, not `{id(h): gen._new_bb() for h in handlers}` — a
        # dict comprehension with int keys (`id(h)`) and str VALUES: the
        # self-hosted backend didn't track the value type, so a later
        # `handler_bbs[id(h)]` read came back an erased int64_t (the bb-
        # name string's address) and emitted `goto <decimal address>;` —
        # invalid C, different every run (confirmed via a real --dump-full
        # fire.py determinism diff at myinterpreter.py:634's `except
        # (GeneratorExit, StopIteration):`). Build it explicitly and
        # `_as_str`-guard every read.
        handler_bbs: dict = {}
        for _hbb in handlers:
            handler_bbs[id(_hbb)] = gen._new_bb()
        bb_no_match = gen._new_bb()

        # A bare int literal (e.g. `== 12345`) defaults to plain `int`
        # in C, mismatching the int64_t exc_type_t in this dialect's
        # stricter comparison check — and the cast has to land in its
        # own temp first, since raw GIMPLE also rejects an inline cast
        # *inside* a comparison (same two-step pattern _new_val uses).
        n_typed = len(typed)
        for i, h in enumerate(typed):
            # `except BaseError:` must also match a raised *subclass* of
            # BaseError (struct/class inheritance — see
            # _compute_exc_descendants), not just an exact tag match:
            # OR the equality check across every known descendant's tag,
            # not just the handler's own type.
            handler_name = gen._handler_exc_name(h)
            # A list with explicit de-duplication, not `set()` + `|=` + `sorted(set)`: the compiled
            # compiler lowered that empty set to a NULL and `sorted` segfaulted in `mojo_set_sorted`
            # for every typed `except` handler.
            descendant_list = []
            for _hn in gen._handler_exc_all_names(h):
                _dl = [_hn]
                if _hn in gen._exc_descendants:
                    _dl = gen._exc_descendants[_hn]
                for _dn in _dl:
                    _dn = _as_str(_dn)
                    if _dn not in descendant_list:
                        descendant_list.append(_dn)
            if len(descendant_list) == 0:
                descendant_list.append(_as_str(handler_name))
            is_match = None
            for dname in sorted(descendant_list):
                tid = gen._exc_type_id(dname)
                tid_t = gen._new_temp('int64_t')
                gen._cast_into(tid_t, 'int64_t', f"{tid}")
                one_match = gen._new_temp('_Bool')
                gen._binop_into(one_match, exc_type_t, '==', tid_t)
                if is_match is None:
                    is_match = one_match
                else:
                    combined = gen._new_temp('_Bool')
                    gen._binop_into(combined, f"{is_match}", '|', one_match)
                    is_match = combined
            if i == 0:
                # Untagged (0) is treated leniently and falls to the
                # first typed handler — see the rationale above. Two
                # separate comparisons combined via a temp bool rather
                # than an inline `||`: this file's raw-GIMPLE dialect
                # wants one comparison per statement.
                zero_t = gen._new_temp('int64_t')
                gen._cast_into(zero_t, 'int64_t', '0')
                is_untagged = gen._new_temp('_Bool')
                gen._binop_into(is_untagged, exc_type_t, '==', zero_t)
                combined = gen._new_temp('_Bool')
                # Bitwise, not `||`: both operands are already plain 0/1
                # _Bool values, and this file's raw-GIMPLE dialect wants
                # one simple binary op per statement, not a short-circuit
                # operator (see the and/or eager-evaluation note in
                # PLAN.md for the same underlying constraint).
                gen._binop_into(combined, is_untagged, '|', f"{is_match}")
                is_match = combined
            # Raw-GIMPLE wants both branches of every conditional
            # explicit — no implicit fallthrough — so each check needs
            # its own "else keep checking" label.
            if i + 1 < n_typed:
                next_bb = gen._new_bb()
            else:
                next_bb = _as_str(handler_bbs[id(bare[0])]) if bare else bb_no_match
            gen._cond_goto(f"{is_match}", _as_str(handler_bbs[id(h)]), f"{next_bb}")
            if i + 1 < n_typed:
                gen._emit_label(next_bb)

        for h in typed + bare[:1]:
            gen._emit_label(_as_str(handler_bbs[id(h)]))
            gen._emit_except_handler(h, node, bb_after)

        gen._emit_label(bb_no_match)
        # No handler claimed it: run the finally (a caught exception runs
        # it inline in _emit_except_handler, so without this hop an
        # unhandled-by-any-handler exception skipped the cleanup entirely),
        # then keep propagating.
        gen._goto(bb_exc_reraise)

    # Finally-then-propagate block (see bb_exc_reraise's declaration).
    gen._emit_label(bb_exc_reraise)
    if node.finally_body:
        _bscope = ginf._open_block_scope(gen)
        for s in node.finally_body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
    gen._rt_void('mojo_raise', [])

    if bb_else:
        gen._emit_label(bb_else)
        _bscope = ginf._open_block_scope(gen)
        for s in node.else_body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
        if node.finally_body:
            _bscope = ginf._open_block_scope(gen)
            for s in node.finally_body:
                gen.gen_stmt(s)
            ginf._close_block_scope(gen, _bscope)
        # Only emit goto if the else block didn't end with a return
        if not gen._last_was_terminal:
            gen._goto(bb_after)

    gen._emit_label(bb_after)

    # Flow-sensitive join: keep None on any path through the try.
    _try_flow_saved = dict(getattr(gen, '_try_flow_saved', {}) or {})
    _merged = dict(_try_flow_saved)
    for _k, _v in (getattr(gen, '_flow_none_state', {}) or {}).items():
        if _v is True:
            _merged[_k] = True
    gen._flow_none_state = _merged


def _with_emit_exits(gen, _ex_ts, _ex_vs, _ex_sns, _ex_gbases, _ex_gvs, _on_exc=False):
    """Emit every `with`-item's teardown (`__exit__` call, generator
    resume/destroy, or a placeholder comment), in REVERSE index order —
    last acquired, first released. On the exception path (_on_exc), a
    generic generator-context-manager handle uses the exception-aware
    runtime exit so cleanup semantics are preserved.

    HOISTED out of `_gen_stmt_WithStmt` (was a nested closure reading the
    enclosing function's `_ctx_ts`/`_ctx_vs`/`_ctx_sns`/`_gctx_bases`/
    `_gctx_vs` locals directly). As a nested closure it emitted NOTHING
    after the self-hosted binary compiled the compiler: a real
    stage1-vs-stage2 `make bootstrap` divergence (fire_main.py/mojo.mojo
    emitted `/* with: __exit__ (int64_t) */` and the python3 reference
    emitted it, the native side omitted it entirely), while the same
    function's `__enter__`/alias-binding path — which runs in the
    ENCLOSING scope, not a closure — emitted correctly. Threading the
    lists as explicit parameters while leaving it nested did NOT fix it,
    so the failure is the nested-closure lifting itself, not the capture
    values; hoisting to module level (this project's standard remedy —
    see `_gmi_scan_import_modules`, `_register_imported_structs`'s
    `collect`) removes it.

    Index walk over parallel lists, NOT
    `for (ct, cv, sn), gctx in zip(contexts, gen_ctxs)` — the
    nested-tuple `for` target has no self-hosted lowering (emits
    mojo_unsupported_iter, the loop ran zero times so `with` blocks
    never emitted their __exit__ / generator teardown in the compiled
    compiler's own output).

    The walk runs BACKWARDS because that is the order the items were
    ACQUIRED in: `with A() as a, B():` calls `A.__enter__` then
    `B.__enter__`, and Python releases them in the mirror of that —
    `B.__exit__` then `A.__exit__` — which is the whole point of nesting,
    since an inner context manager's teardown may depend on the outer
    one's state still being live. This emitted forward, so a multi-item
    `with` released the outer manager first (exit 6 / exit 7 where CPython
    prints exit 7 / exit 6; see
    so the OUTER one was released first). One walk,
    five call sites — the normal tail, the `return`/loop-exit interceptor,
    and the exception arm — so every exit route unwinds in the same order.

    A generator item's teardown is its final `resume()` + `_destroy()`,
    which IS its `__exit__`, so reversing moves that pair after the outer
    items' `__exit__`s only when the generator was acquired first — the
    same relative order the acquisition order gives, which is what CPython
    does for `@contextlib.contextmanager` items too.
    """
    # `_as_str` on every element read out of a plain (element-type-
    # untracked) list parameter — otherwise the str slot erases to
    # int64_t and `f"({sn})"` emitted the pointer's DECIMAL address
    # (`/* with: __exit__ (4376542048) */`) instead of `int64_t`.
    for _xi in range(len(_ex_ts) - 1, -1, -1):
        ct = _as_str(_ex_ts[_xi])
        cv = _as_str(_ex_vs[_xi])
        sn = _as_str(_ex_sns[_xi])
        _gbase = _ex_gbases[_xi]
        _gval = _ex_gvs[_xi]
        # Truth, not `is not None`: the self-built compiler reads this slot's None as a
        # box, and called `_resume`/`_destroy` on an ordinary context manager.
        if _gbase:
            _gbase = _as_str(_gbase)
            _gval = _as_str(_gval)
            # Generator context manager: the final resume() runs the
            # body from its bare yield to co_return (= __exit__), then
            # the coroutine frame is destroyed. On exception path, throw the
            # pending exception into the generator (contextmanager protocol).
            if _gbase == '__mojo_gen_cm':
                _hw = gen._new_temp('int64_t')
                gen._safe_coerce_emit('MojoGenerator *', 'int64_t', _gval, _hw)
                _exit_fn = 'mojo_gen_cm_exit_exc' if _on_exc else 'mojo_gen_cm_exit_normal'
                gen._emit_call('void', '', _exit_fn, [('int64_t', _hw)])
            elif _gbase == '__mojo_dyn_cm':
                # Word-held manager: runtime class-tag dispatch (also
                # delegates registered generator handles).
                _exit_fn = 'mojo_dyn_cm_exit_exc' if _on_exc else 'mojo_dyn_cm_exit_normal'
                gen._emit_call('void', '', _exit_fn, [('int64_t', _gval)])
            elif _on_exc:
                _hw = gen._new_temp('int64_t')
                gen._safe_coerce_emit('MojoGenerator *', 'int64_t', _gval, _hw)
                if _gbase.startswith('__mgco_'):
                    # Stack-switch generator: use runtime throw API.
                    _et = gen._call_expr('int64_t', 'mojo_exc_type_get', [])
                    _em = gen._call_expr('char *', 'mojo_exc_msg_get', [])
                    _eo = gen._call_expr('void *', 'mojo_exc_obj_get', [])
                    _emw = gen._new_temp('int64_t')
                    gen._safe_coerce_emit('char *', 'int64_t', _em, _emw)
                    _eow = gen._new_temp('int64_t')
                    gen._safe_coerce_emit('void *', 'int64_t', _eo, _eow)
                    gen._emit_call('void', '', 'mojo_exc_pending_set', [('int', '0')])
                    gen._emit_call('int64_t', '', '__mojo_gen_throw',
                                   [('int64_t', _hw), ('int64_t', _et),
                                    ('int64_t', _emw), ('int64_t', _eow)])
                else:
                    # C++20 compiled generator: arm throw state, then resume.
                    _et = gen._call_expr('int64_t', 'mojo_exc_type_get', [])
                    _em = gen._call_expr('char *', 'mojo_exc_msg_get', [])
                    _eo = gen._call_expr('void *', 'mojo_exc_obj_get', [])
                    gen._emit_call('void', '', 'mojo_gen_throw_set',
                                   [('int64_t', _hw), ('int64_t', _et),
                                    ('char *', _em), ('void *', _eo)])
                    gen._emit_call('void', '', 'mojo_exc_pending_set', [('int', '0')])
                    done_t = gen._new_temp('_Bool')
                    gen._rt_into(done_t, f"{_gbase}_resume", [f"{_gval}"])
                gen._emit_call('void', '', f"{_gbase}_destroy",
                               [('MojoGenerator *', _gval)])
            else:
                done_t = gen._new_temp('_Bool')
                gen._rt_into(done_t, f"{_gbase}_resume", [f"{_gval}"])
                gen._emit_call('void', '', f"{_gbase}_destroy",
                               [('MojoGenerator *', _gval)])
            continue
        # `__exit__` is commonly OVERLOADED (`def __exit__(self)` beside
        # `def __exit__(self, error)`), in which case neither spelling of
        # the bare name is defined and the call must name ONE concrete
        # overload. Pick by the arity this statement passes: the greatest
        # declared non-self parameter count up to the 3 Python exception
        # info slots, and pass a zero for each.
        _exit_cands = gmp._struct_method_candidates(gen, sn, '__exit__')
        _exit_oid = ''
        _exit_ret = None
        _n_extra = 3
        if _exit_cands:
            _best_n = -1
            for _ec in _exit_cands:
                _en = len(_ec.get('param_ctypes') or [])
                if _en <= 3 and _en > _best_n:
                    _best_n = _en
                    _exit_oid = _as_str(_ec.get('overload_id', '')) or ''
                    _exit_ret = _ec.get('ret_type')
            if _best_n < 0:
                _best_n = 0
            _n_extra = _best_n
        exit_fn = gen._struct_method_csym(sn, '__exit__', _exit_oid)
        if (exit_fn in gen.func_return_types
                or f"{sn}___exit__" in gen.func_return_types
                or _exit_cands):
            # __exit__(self, exc_type, exc_val, exc_tb) — real
            # Python's protocol always passes 3 exception-info
            # args (None/None/None on the normal-exit path). This
            # codegen doesn't thread real per-with-statement
            # exception objects through to here on the exceptional
            # path either (both paths pass 0/0/0) — always calling
            # with the correct ARITY, matching whatever exception
            # info happens to be available, was previously simply
            # missing altogether ("too few arguments to function
            # ...__exit__; expected 4, have 1", a hard compile
            # failure, not just imprecise semantics).
            #
            # Real Mojo (unlike Python) does NOT require __exit__
            # to accept the 3 exception-info params — plain
            # resource-cleanup-only `def __exit__(self):` is a
            # legitimate, common shape too (e.g. std/io/io.mojo's
            # `_fdopen`). Padding unconditionally to 4 args broke
            # that shape ("too many arguments... expected 1, have
            # 4") — pad only up to however many params THIS
            # exit_fn's own real signature actually declares.
            if not _exit_cands:
                _exit_params = gen.func_param_types.get(exit_fn)
                if _exit_params is None:
                    _exit_params = gen.func_param_types.get(f"{sn}___exit__")
                _n_extra = max(len(_exit_params) - 1, 0) if _exit_params is not None else 3
            _extra_args = [('int64_t', '0')] * min(_n_extra, 3)
            ret_t = (_as_str(_exit_ret) if _exit_ret is not None
                     else gen.func_return_types.get(exit_fn, '_Bool'))
            gen._emit_call(ret_t, '', exit_fn, [(ct, cv)] + _extra_args)
        else:
            build.comment(gen, f"/* with: __exit__ ({sn}) */")


def _with_is_assert_raises(expr):
    """`with assert_raises():` — the std.testing error-expectation marker.

    The struct is IMPORTED into the test TU (the tests spell `from
    std.testing import ...`), so its `__enter__`/`__exit__` are never
    elaborated into this TU: the generic context-protocol path finds no
    methods (the struct name erases to the plain type), emits placeholder
    comments, and runs the body with NO setjmp frame at all. The expected
    failure then calls `mojo_raise()` with `_mojo_exc_top < 0`, which the
    runtime treats as an uncaught exception and `exit(1)`s — the test
    cannot continue past the `with` and value-level checking is impossible.

    Recognized by source spelling only: a call spelled `assert_raises`
    (optionally dotted), because the import scan mangles the symbol name
    (bare vs `std_testing___init___`-prefixed) while the source spelling
    is stable. Callers must additionally verify the struct's `__exit__` is
    NOT visible in `gen.func_return_types`, so a TU where the struct is
    genuinely elaborated (a real in-TU `__exit__`) keeps the existing
    generic-protocol lowering untouched.
    """
    if type(expr).__name__ != 'CallExpr':
        return False
    fn = expr.func
    if type(fn).__name__ == 'IdentExpr':
        return getattr(fn, 'name', None) == 'assert_raises'
    if type(fn).__name__ == 'MemberExpr':
        return getattr(fn, 'member', None) == 'assert_raises'
    return False


def _with_bind_leaf(gen, name: str, val_type, val) -> None:
    """Bind ONE name of a `with ... as` target to `(val_type, val)`."""
    name = _as_str(name).strip()
    if name.startswith('*'):
        # A starred slot is not a name; `_with_bind_tree` routes it through
        # the list/star machinery before we get here. Treating the text as a
        # name is what produced `int64_t *rest;` in the for-loop twin.
        name = name[1:].strip()
    if name not in gen.var_types:
        gen._declare_var(name, val_type)
    # BUG-2026-035 residual D: a `with ... as` target binds the manager
    # object — never fw-evidenced — and this store bypasses `_write_dest`,
    # so the central discard cannot see it. Clear any stale provenance.
    ginf._fw_set_local(gen, name, False)
    # The store's lvalue is the name's C identifier, not the source name: a
    # target named after a C keyword is declared `_kw_<name>` (`_declare_var`,
    # `_param_safe_name`), and writing the source spelling emitted invalid C
    # (`with Ctx() as int:` failed to gimplify with "expected identifier or
    # '(' before '='", measured 2026-12-13).
    gen._safe_coerce_emit(val_type, _elem_name(gen.var_types[name]), val,
                          gen._cname(name))
    # The `as` store REBINDS the name to `__enter__`'s result -- a value
    # that is never a copy of a recorded `d[k]` read -- so both per-name
    # dict records must not survive it: an un-cleared record made every
    # consumer plus the repr answer off the OLD entry (measured
    # 2026-12-12, reference-compiled vs CPython: `x = d["f"]; with Ctx(7)
    # as x: if x:` printed falsy and `print(x)` printed False for 7, and
    # `n = d["n"]; with Ctx(0) as n: if n is None:` printed yes). This
    # leaf is the one store every with-target spelling funnels through
    # (plain, tuple-tree leaves via `_with_bind_tree`), and it takes the
    # same propagate-or-clear `_note_dict_read_src` the assignment and
    # augassign stores take, keyed by the word reads present.
    _note_dict_read_src(gen, name, val)


def _with_bind_tree(gen, tree, val_type, val) -> None:
    """Bind a `with ... as` target TREE (see `fire_compiler.for_target_tree`)."""
    if isinstance(tree, list):
        _star = starred_slot_index(tree)
        if _star < 0:
            for _i, _child in enumerate(tree):
                _et, _ev = gen._tuple_elem_value(val_type, val, _i)
                _with_bind_tree(gen, _child, _et, _ev)
            return
        # Extended unpacking: the starred slot takes the remainder as a list,
        # and every slot after it is measured from the END of the item, so the
        # length has to be read once. Same arithmetic as `_gen_for_list`
        # (`mojo/middle/loops_shared.starred_slot_index`).
        _lp = gen._materialize_as_list(val_type, val)
        _ln = gen._new_val('int64_t', gen._rt_call('int64_t', 'mojo_list_len',
                                                   [f"{_lp}"]))
        _after = len(tree) - _star - 1
        for _i, _child in enumerate(tree):
            if _i < _star:
                _et, _ev = gen._tuple_elem_value('MojoList *', _lp, _i)
                _with_bind_tree(gen, _child, _et, _ev)
            elif _i == _star:
                _start = gen._new_val('int64_t', gen._cast('int64_t', f"{_i}"))
                _stop = f"({_ln} - {_after})" if _after else f"{_ln}"
                # The starred slot bypasses `_with_bind_leaf` (it binds a
                # fresh remainder list inside `_emit_starred_slot_list`),
                # so it takes the rebind clear itself: a record the name
                # carried (`y = d["f"]; with Ctx() as (x, *y): print(y)`)
                # re-read the old entry for the list (measured 2026-12-12:
                # printed False). The fresh list's word is minted inside
                # the helper -- not a lowered expression word available
                # here -- which is `_note_dict_rebind`'s exact case.
                _note_dict_rebind(gen, starred_slot_name(_child))
                _emit_starred_slot_list(gen, _lp, starred_slot_name(_child),
                                        f"{_start}", _stop,
                                        gen._elem_of(_lp))
            else:
                _ev = gen._rt_call('int64_t', 'mojo_list_get_boxed',
                                   [f"{_lp}", f"({_ln} - {len(tree) - _i})"])
                _with_bind_leaf(gen, _child, 'int64_t', _ev)
        return
    _with_bind_leaf(gen, tree, val_type, val)


def _with_bind_alias(gen, alias, val_type, val) -> None:
    """Bind a `with ... as <target>` target to `(val_type, val)`.

    A plain NAME takes the value (declared at `val_type`, coerced if the name
    already holds another type). A TUPLE/LIST target UNPACKS it — real Python
    `with open_source(...) as (lines, filename):`, the c-analyzer's
    `c_parser/preprocessor/pure.py:9`. That shape used to reach
    `_with_item_alias_name`, which answers the NODE's text for anything that is
    not an IdentExpr, so it declared a variable literally named
    `(lines, filename)` and emitted `(lines, filename) = ...` — gcc's
    "expected ')' before ',' token" and "lvalue required as left operand of
    assignment" in that unit.

    The parser spells a parenthesized target as a STRING (`'(lines,
    filename)'`, the same representation every for-target consumer reads
    through `for_target_tree`); a hand-built AST may instead carry a
    TupleExpr/ListExpr, so both are handled.
    """
    if isinstance(alias, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)):
        _tgts = list(getattr(alias, 'elements', None) or [])
        for _i, _tgt in enumerate(_tgts):
            _et, _ev = gen._tuple_elem_value(val_type, val, _i)
            gen._assign_target(_tgt, _et, _ev)
        return
    if isinstance(alias, str) and for_target_is_tuple(alias):
        _tree = for_target_tree(alias)
        if _tree is not None:
            _with_bind_tree(gen, _tree, val_type, val)
            return
    _with_bind_leaf(gen, _with_item_alias_name(alias), val_type, val)


def _gen_stmt_WithStmt(gen, node):
    # `async with` is lowered by the stack-switch pre-pass (coro.py's
    # `_async_with_stmts`, which rewrites it to the await protocol before any
    # body reaches this emitter). One that arrives HERE was not rewritten, and
    # running it through the sync arms below would bind the alias to the bare
    # manager object and never call __aenter__/__aexit__ -- refuse it by name.
    if getattr(node, 'is_async', False):
        raise RuntimeError(
            "cannot compile module: `async with` reached the sync with-lowering "
            "(not inside a compiled async function body the stack-switch pass "
            "rewrites) -- falling back to interpreting this module from source")
    # `contexts` tracks the ORIGINAL context-manager value (`ctx_v`,
    # `ctx_t`) for each item, separately from the user-visible bound
    # name (`alias`, real Python's `with X() as v:` binds `v` to
    # `X().__enter__()`'s RETURN value, not to the `X()` instance
    # itself) — __exit__ must always be called on the context manager
    # object, never on whatever __enter__ happened to return.
    # 3 index-parallel lists rather than a list of 3-tuples — the
    # self-hosted backend boxes `contexts[i][k]` tuple-element access.
    _ctx_ts = []
    _ctx_vs = []
    _ctx_sns = []
    # parallel per-item generator-context info: base name (or None) + the
    # coroutine handle value. Two lists, not a list of (v, base) tuples.
    _gctx_bases = []
    _gctx_vs = []
    for item in node.items:
        et, ev = gen.lower_expr(item.expr)
        ctx_t, ctx_v = et, ev
        struct_name = gimple_exprtypes._struct_name_of(et)
        # A @contextlib.contextmanager-decorated generator method/function
        # call lowers to a compiled-coroutine handle ('MojoGenerator *',
        # registered in _generator_var_api by its start-call emission).
        # Drive it directly: first resume() runs the body to the first
        # yield (= __enter__), the second (after the body) runs it to
        # completion (= __exit__); <base>_value(g) is what `as` binds.
        # Before this, both protocol steps were placeholder comments and
        # the coroutine body NEVER RAN — cwriter.py's header_guard
        # (the motivating real shape) compiled clean but silently wrote
        # nothing. The exceptional path (body raises → skip the final
        # resume + destroy) is deliberately not threaded through the
        # setjmp machinery here: the status quo this replaces ran NO body
        # code at all, so normal-path correctness is strictly better and
        # no previously-working behavior changes.
        gen_api = (gen._generator_var_api.get(ctx_v)
                   if gimple_ctypes.TypeLattice.is_generator(ctx_t) else None)
        if gen_api is not None:
            base = gen_api['base']
            resume_t = gen._new_temp('_Bool')
            gen._rt_into(resume_t, f"{base}_resume", [f"{ctx_v}"])
            if item.alias is not None:
                # `_with_bind_alias`, not a name-only bind: the yielded value
                # can be a TUPLE (`_open_source(...)` yields `(lines,
                # filename)`), and the name-only path declared a variable
                # literally called `(lines, filename)`.
                val_t = gen._call_expr('int64_t', f"{base}_value",
                                       [('MojoGenerator *', ctx_v)])
                _with_bind_alias(gen, item.alias, 'int64_t', val_t)
            _gctx_bases.append(base)
            _gctx_vs.append(ctx_v)
            _ctx_ts.append(ctx_t)
            _ctx_vs.append(ctx_v)
            _ctx_sns.append(None)
            continue
        # A MojoGenerator* used as a context manager but not statically tracked
        # in _generator_var_api (e.g. stored in a container and retrieved). If
        # it is a registered generator handle, drive it via the runtime's
        # generic generator-context-manager helpers.
        if gimple_ctypes.TypeLattice.is_generator(ctx_t) and gen_api is None:
            _hw = gen._new_temp('int64_t')
            gen._safe_coerce_emit('MojoGenerator *', 'int64_t', ctx_v, _hw)
            if item.alias is not None:
                val_t = gen._call_expr('int64_t', 'mojo_gen_cm_enter',
                                       [('int64_t', _hw)])
                _with_bind_alias(gen, item.alias, 'int64_t', val_t)
            else:
                gen._emit_call('int64_t', '', 'mojo_gen_cm_enter', [('int64_t', _hw)])
            # Mark as generic generator-cm: use special sentinel base so
            # _with_emit_exits can emit runtime-driven exit.
            _gctx_bases.append('__mojo_gen_cm')
            _gctx_vs.append(ctx_v)
            _ctx_ts.append(ctx_t)
            _ctx_vs.append(ctx_v)
            _ctx_sns.append(None)
            continue
        # A word-typed manager expression (a dynamic call's result, a
        # container-stored manager): no static struct to dispatch
        # __enter__/__exit__ on, so drive the protocol through the
        # runtime's class-tag dispatch (`mojo_dyn_cm_enter` also
        # delegates registered generator handles). Without this the
        # word was bound raw and __enter__ never ran (contextlib inner
        # part15: `with managed(21)` over a dyn-call result).
        if struct_name not in gen.struct_field_types and (gimple_ctypes.TypeLattice.is_word(ctx_t)
                or gimple_ctypes.TypeLattice.ends_in_star(ctx_t)):
            if item.alias is not None:
                val_t = gen._call_expr('int64_t', 'mojo_dyn_cm_enter',
                                       [('int64_t', ctx_v)])
                _with_bind_alias(gen, item.alias, 'int64_t', val_t)
            else:
                gen._emit_call('int64_t', '', 'mojo_dyn_cm_enter',
                               [('int64_t', ctx_v)])
            _gctx_bases.append('__mojo_dyn_cm')
            _gctx_vs.append(ctx_v)
            _ctx_ts.append(ctx_t)
            _ctx_vs.append(ctx_v)
            _ctx_sns.append(None)
            continue
        enter_fn    = gen._struct_method_csym(struct_name, '__enter__', '')
        has_enter = (enter_fn in gen.func_return_types
                     or f"{struct_name}___enter__" in gen.func_return_types)
        # __enter__'s return value, not the context manager itself, is
        # what gets bound to the `as` target — previously this called
        # __enter__ purely for its side effects and discarded the
        # result, binding the alias to the raw ctx-manager object
        # instead (the compiled-path analogue of the interpreter bug
        # fixed in myinterpreter.py's execute_WithStmt — see bugs/
        # INTERP_with_as_binding_for_loop_keyerror.md). Found via
        # Tools/ftscalingbench/ftscalingbench.py's MyContextManager.
        enter_ret_t = gen.func_return_types.get(enter_fn, et) if has_enter else et
        if has_enter and gimple_ctypes.TypeLattice.is_void(enter_ret_t):
            # A void-returning __enter__ (a legitimate, common Mojo
            # shape — no explicit return, side-effects only, e.g.
            # test/tempfile/test_tempfile.mojo's TempEnvWithCleanup)
            # has no value to capture; `void _t = f();` is invalid C.
            # Call it as a statement instead. There is nothing
            # meaningful to bind an `as` target to in this shape
            # either — real code with a void __enter__ never uses one
            # (this real-world file's own `with TempEnvWithCleanup
            # (...):` has none) — fall back to the ctx manager value
            # itself rather than crash if it somehow does.
            gen._emit_call('void', '', enter_fn, [(et, ctx_v)])
            enter_v = ctx_v
            enter_ret_t = et
        elif has_enter:
            enter_v = gen._call_expr(enter_ret_t, enter_fn, [(et, ctx_v)])
        else:
            build.comment(gen, f"/* with: __enter__ ({struct_name}) */")
            enter_v = ctx_v
            enter_ret_t = et
        # Register the item for its TEARDOWN before deciding anything about
        # the `as` target, which is what the generator arm just above does.
        # These five appends used to sit INSIDE `if item.alias is not None:`,
        # so `with ctx():` — no `as` — appended nothing at all: `has_exit`
        # below stayed False, no `setjmp`-protected region was emitted, and
        # `_with_emit_exits` walked an empty list. `__enter__` was called, the
        # body ran, and the teardown was never emitted. Not a wrong `__exit__`
        # argument and not a missing `mojo_exc_pop` — no teardown at all, with
        # exit 0, on every `with` whose context manager has one.
        #
        # Real Python calls `__exit__` for `with C():` too, so this is a
        # compiled-path-only divergence, and `test_runtime_diff.py`'s A/B engine
        # comparison cannot see it either: the two engines differ on the
        # OUTPUT, and here the output can be identical (the body worked) while
        # the teardown never ran.
        #
        # It was found on a LOCK: `build_stdlib_dylib`'s publish lock, where
        # `with _OutputLock(out):` silently never released it and wedged every
        # other process wanting the same lock for the life of the tree —
        # exactly the cross-process situation the lock exists for. Any
        # resource with an `__exit__` (a temp file, a transaction, a
        # subprocess) leaks per iteration.
        #
        # `has_exit` and `_with_emit_exits` need no change: they already
        # consume exactly these lists, and index-parallelism is the
        # convention the generator arm established (which is why it is three
        # lists and not a list of tuples).
        _ctx_ts.append(ctx_t)
        _ctx_vs.append(ctx_v)
        _ctx_sns.append(struct_name)
        _gctx_bases.append(None)   # keep index-parallel
        _gctx_vs.append(None)
        if item.alias is not None:
            _with_bind_alias(gen, item.alias, enter_ret_t, enter_v)

    # `with assert_raises():` — the items loop above already emitted the
    # marker CALL (driver-side `assert_raises` arms the expectation) and a
    # placeholder `__enter__` comment, because the imported struct's methods
    # are not in-TU. The generic protocol cannot build a setjmp frame here
    # (no `__exit__` to find), so take over now and lower the block to the
    # same setjmp idiom as _gen_stmt_TryStmt, with the marker's swallowing
    # semantics:
    #   body raises        -> bb_exc: pop the frame, SWALLOW, continue —
    #                         the block is REQUIRED to raise, and it did,
    #                         so the statement's assertion is satisfied
    #   body returns       -> assert_raises_no_raise() (driver aborts: the
    #                         block failed to raise), then the return
    #   body breaks/continues -> same no_raise call, then the loop jump
    #   body falls through -> assert_raises_no_raise() + continue
    # The `assert_raises_no_raise` extern goes into gen.decls, which is
    # flushed at the top of the function body before any statement — the
    # file-scope import preamble cannot know about a symbol this statement
    # invents (see _reset_func's decls handling). Message matching for
    # `assert_raises(contains=...)` / error-type arguments is NOT verified:
    # the driver's marker takes no arguments; documented simplification.
    # Scoped to a single bare `with assert_raises():` whose struct has no
    # in-TU `__exit__` — anything else (multi-context, `as` binding, a
    # genuinely elaborated struct) keeps the existing lowering.
    if (len(node.items) == 1
            and node.items[0].alias is None
            and _with_is_assert_raises(node.items[0].expr)):
        _ar_sn = _ctx_sns[0] if _ctx_sns else None
        _ar_has_exit = _ar_sn is not None and (
                gen._struct_method_csym(_ar_sn, '__exit__', '') in gen.func_return_types
                or f"{_ar_sn}___exit__" in gen.func_return_types)
        if not _ar_has_exit:
            # Same setjmp/__GIMPLE hazard as the has_exit branch below: a
            # function whose body emits a real setjmp must not be tagged
            # __GIMPLE (see _reset_func's _func_used_setjmp comment).
            gen._func_used_setjmp = True
            _ar_extern = '  extern void assert_raises_no_raise (void);'
            if _ar_extern not in gen.decls:
                gen.decls.append(_ar_extern)
            sj_ret = gen._new_temp('int')
            cond_t = gen._new_temp('_Bool')
            bb_try   = gen._new_bb()
            bb_exc   = gen._new_bb()
            bb_after = gen._new_bb()
            temp_top1 = gen._new_temp('int')
            temp_inc  = gen._new_temp('int')
            temp_top2 = gen._new_temp('int')
            build.assign(gen, f'{temp_top1}', f'_mojo_exc_top')
            gen._binop_into(temp_inc, temp_top1, '+', '1')
            build.assign(gen, f'_mojo_exc_top', f'{temp_inc}')
            build.assign(gen, f'{temp_top2}', f'_mojo_exc_top')
            _ar_cell_snap = gmp._cattr_snapshot(gen)
            # Checkpoint the cleanup-thunk stack exactly like the try/
            # except idiom: on the longjmp the runtime unwinds to it.
            gen._rt_void('mojo_cleanup_checkpoint_save', [])
            gen._rt_into(sj_ret, 'setjmp', [f"_mojo_exc_stack[{temp_top2}]"])
            gen._binop_into(cond_t, sj_ret, '!=', '0')
            gen._cond_goto(cond_t, bb_exc, bb_try)

            gen._emit_label(bb_try)
            _bscope = ginf._open_block_scope(gen)
            for s in node.body:
                if type(s).__name__ == 'ReturnStmt':
                    # A `return` out of the block is normal control flow:
                    # the block did NOT raise, so the expectation fails.
                    # (Pop first, so the stack is balanced if the driver
                    # no_raise call ever becomes a no-op.)
                    gen._rt_void('mojo_exc_pop', [])
                    gen._rt_void('assert_raises_no_raise', [])
                # break/continue lower to a bare `goto <loop label>;` and
                # leave this protected region without raising — the block
                # failed to raise, so no_raise before the jump (same leak
                # pattern the has_exit branch handles with its teardown).
                original_emit = gen._emit
                def intercepted_emit(line, rv=None, rt=None):
                    stripped = line.strip()
                    if gen.loop_stack and stripped in (
                        f"goto {gen._loop_continue_bb()};",
                        f"goto {gen._loop_break_bb()};"):
                        original_emit("  mojo_exc_pop ();")
                        original_emit("  assert_raises_no_raise ();")
                        original_emit(line)
                        return
                    original_emit(line)
                gen._emit = intercepted_emit
                gen.gen_stmt(s)
                gen._emit = original_emit
            ginf._close_block_scope(gen, _bscope)

            if not gen._last_was_terminal:
                gen._rt_void('mojo_exc_pop', [])
                gen._rt_void('assert_raises_no_raise', [])
                gen._goto(bb_after)

            gen._emit_label(bb_exc)
            gen._rt_void('mojo_exc_pop', [])
            gmp._cattr_restore_emit(gen, _ar_cell_snap)
            # The block raised, as required: swallow and continue. The
            # exception state (type tag / message) is left as-is — the
            # marker's driver-side bookkeeping owns it, and the next
            # assert site reads no exception state.
            gen._goto(bb_after)

            gen._emit_label(bb_after)
            return

    has_exit = False
    for _hxi in range(len(_ctx_sns)):
        _hsn = _ctx_sns[_hxi]
        if _hsn is not None and (
                gen._struct_method_csym(_hsn, '__exit__', '') in gen.func_return_types
                or f"{_hsn}___exit__" in gen.func_return_types):
            has_exit = True
            break
    # A GENERATOR context manager has no `__exit__` to find that way — its
    # teardown is the final `resume()` + `destroy()` in `_with_emit_exits`,
    # which the normal-exit emission below already calls. So this pre-scan
    # used to read the generator arm as "no teardown", leave `has_exit`
    # False, skip the whole setjmp region, and the teardown then existed ONLY
    # on the fallthrough path: a body that raised propagated straight out with
    # the generator still parked at its `yield`, so everything after the
    # `yield` — which for `@contextlib.contextmanager` is the `finally` that
    # releases the resource — never ran. Silent, and invisible from the
    # program's own output (the body's work all happened).
    #
    # Measured on this tree, a `@contextmanager` whose `finally` prints:
    #
    #     with tracked("a"): print("body a"); raise ValueError
    #
    # compiled to `enter a / body a / caught / done` — Python's answer has
    # `exit a` between `body a` and `caught`. The `bb_exc` block below
    # already calls `_with_emit_exits` before `mojo_raise()`; it was simply
    # never generated for this arm.
    #
    # The arm's own comment when it was added said the exceptional path was
    # "deliberately not threaded through the setjmp machinery here", which was
    # true when the alternative was emitting NO body code at all. It is not a
    # reason to leave a resource unreleased now that the arm is what ordinary
    # `@contextlib.contextmanager` code lowers to.
    if not has_exit:
        for _hgi in range(len(_gctx_bases)):
            if _gctx_bases[_hgi] is not None:
                has_exit = True
                break

    if has_exit:
        # See _reset_func's own comment on `_func_used_setjmp` -- same
        # setjmp/__GIMPLE hazard as _gen_stmt_TryStmt, here for a
        # `with`-block whose context manager has a real `__exit__`.
        gen._func_used_setjmp = True
        sj_ret = gen._new_temp('int')
        cond_t = gen._new_temp('_Bool')
        bb_try   = gen._new_bb()
        bb_exc   = gen._new_bb()
        bb_after = gen._new_bb()
        # Emit setjmp directly in the generated function (not via mojo_try_push
        # wrapper) so the setjmp frame stays live for longjmp from mojo_raise.
        # Use proper GIMPLE pattern with temporaries for increment and address.
        temp_top1 = gen._new_temp('int')
        temp_inc = gen._new_temp('int')
        temp_top2 = gen._new_temp('int')
        temp_addr = gen._new_temp('void *')  # jmp_buf is int[48], use void* to avoid type mismatch
        build.assign(gen, f'{temp_top1}', f'_mojo_exc_top')
        gen._binop_into(temp_inc, temp_top1, '+', '1')
        build.assign(gen, f'_mojo_exc_top', f'{temp_inc}')
        build.assign(gen, f'{temp_top2}', f'_mojo_exc_top')
        # See _gen_stmt_TryStmt's identical checkpoint-save call for why.
        gen._rt_void('mojo_cleanup_checkpoint_save', [])
        # GIMPLE: pass array element directly to setjmp (decays to int*)
        gen._rt_into(sj_ret, 'setjmp', [f"_mojo_exc_stack[{temp_top2}]"])
        gen._binop_into(cond_t, sj_ret, '!=', '0')
        gen._cond_goto(cond_t, bb_exc, bb_try)

        gen._emit_label(bb_try)
        # Set when the interceptor below has ALREADY emitted this region's
        # teardown on an early-exit path, so the tail block below does not emit
        # it a second time as unreachable code. A one-element list rather than
        # a `nonlocal`, for the self-hosted compiled path.
        _teardown_done = [False]
        _bscope = ginf._open_block_scope(gen)
        for s in node.body:
            # break/continue lower to a bare `goto <loop label>;` and jump
            # out of this with's protected region same as an early return
            # — same leak as in _gen_stmt_TryStmt if unaccounted for.
            #
            # Both of those paths popped the exception stack and emitted
            # NOTHING else, so the teardown never ran on them either: a
            # `return` out of a `with` body, or a `continue`/`break` out of
            # one, left the context manager's `__exit__` uncalled. That is
            # pre-existing and hit the `as` spelling too — but the tail block
            # below emits its teardown AFTER the body, i.e. after the `return`,
            # so the very lines meant to clean up were themselves dead. The
            # teardown has to be emitted BEFORE the statement that leaves.
            #
            # The `return` teardown now lives in the frame itself
            # (emit_infra._emit_cf's with-ret arm, hoisted module-level
            # after the nested-closure self-host divergence recorded in
            # _with_emit_exits's docstring): the value is already lowered
            # when the frame sees the return, so exits run after the
            # return expression evaluates — the ordering CPython has.
            # A break/continue out of the body pops the region and runs the
            # teardown first: this region's frame does it (emit_infra.
            # EmitFrame -- a frame, not an emitter override, for the reason
            # recorded there). The frame is pushed BEFORE the return
            # pre-evaluation below so the value lowers in the same context
            # the statement itself would have seen.
            _wframe = ginf.new_emit_frame('with')
            _wframe.ctx_ts = _ctx_ts
            _wframe.ctx_vs = _ctx_vs
            _wframe.ctx_sns = _ctx_sns
            _wframe.gctx_bases = _gctx_bases
            _wframe.gctx_vs = _gctx_vs
            ginf.push_emit_frame(gen, _wframe)
            # A `return` out of the body is handled by the frame itself
            # (emit_infra._emit_cf's with-ret arm: value already lowered,
            # then pop + teardown + deferred return) — no statement-level
            # pre-emission here, which ran __exit__ before the return
            # expression evaluated (contextlib inner part15).
            gen.gen_stmt(s)
            ginf.pop_emit_frame(gen)
            if _wframe.teardown_done:
                _teardown_done[0] = True
        ginf._close_block_scope(gen, _bscope)
        # Only emit cleanup and goto if the with body didn't end with a
        # return — but an early return still leaves the protected region
        # and must pop the exception stack (_mojo_exc_top) exactly like
        # the normal-exit path does (see the matching fix and comment in
        # _gen_stmt_TryStmt — this is the same leak, in the `with`
        # codegen instead of `try`). It does NOT re-emit the teardown when the
        # interceptor already did it above (`_teardown_done`).
        if not gen._last_was_terminal:
            gen._rt_void('mojo_exc_pop', [])
            _with_emit_exits(gen, _ctx_ts, _ctx_vs, _ctx_sns, _gctx_bases, _gctx_vs)
            gen._goto(bb_after)
        elif not _teardown_done[0]:
            gen._rt_void('mojo_exc_pop', [])
            _with_emit_exits(gen, _ctx_ts, _ctx_vs, _ctx_sns, _gctx_bases, _gctx_vs)

        gen._emit_label(bb_exc)
        gen._rt_void('mojo_exc_pop', [])
        # The body's exception arrived by longjmp (mojo_raise), which does not set
        # the pending flag: it is in flight by definition here. Mark it, so the
        # re-raise check after the exits sees it. Only a generator context
        # manager that swallows the exception clears it, and that is the one
        # suppression the check exists to honour. Without the mark the exception
        # was dropped silently, and the enclosing `try` never ran its handler.
        gen._rt_void('mojo_exc_pending_set', ['1'])
        _with_emit_exits(gen, _ctx_ts, _ctx_vs, _ctx_sns, _gctx_bases, _gctx_vs, True)
        # A context manager may suppress the exception (e.g. a
        # @contextlib.contextmanager generator that catches and does not
        # re-raise). Propagate only if an exception is still pending after
        # exits.
        _pend = gen._call_expr('int', 'mojo_exc_pending_get', [])
        _has_pend = gen._new_temp('_Bool')
        gen._binop_into(_has_pend, _pend, '!=', '0')
        _bb_reraise = gen._new_bb()
        _bb_supp = gen._new_bb()
        gen._cond_goto(_has_pend, _bb_reraise, _bb_supp)
        gen._emit_label(_bb_reraise)
        gen._rt_void('mojo_raise', [])
        if not gen._last_was_terminal:
            gen._goto(bb_after)
        gen._emit_label(_bb_supp)
        gen._goto(bb_after)

        gen._emit_label(bb_after)
    else:
        _bscope = ginf._open_block_scope(gen)
        for s in node.body:
            gen.gen_stmt(s)
        ginf._close_block_scope(gen, _bscope)
        _with_emit_exits(gen, _ctx_ts, _ctx_vs, _ctx_sns, _gctx_bases, _gctx_vs)

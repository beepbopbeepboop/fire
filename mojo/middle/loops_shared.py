"""Shared middle-end extracted from gimple_gen_loops.py.

These helpers perform AST analysis / name+type resolution with no
C/GIMPLE emission. The original module keeps the emission paths and
imports this module for the shared pieces.
"""
from __future__ import annotations

from __future__ import annotations
import os
import re
from fire_compiler import ExceptHandler, MatchCase, IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral, EllipsisLiteral, NoneLiteral, IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr, SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr, ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension, VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt, ReturnStmt, RaiseStmt, BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt, ImportStmt, FromImportStmt, IfStmt, WhileStmt, ForStmt, FunctionDef, TryStmt, WithStmt, ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt, GlobalStmt, NonlocalStmt, DelStmt, MatchStmt, StructDef, TraitDef, YieldExpr, YieldFromExpr, AwaitExpr, _as_str, _pair_key, _as_dict, _as_list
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
# Direct imports of fire_compiler's target helpers (not `gimple_ctypes.X`): the
# re-export is invisible to the self-hosted call lowering while this module is
# inside the compiler's own import cycle, and the call became a weak
# "unavailable in compiled mode" stub returning 0.
from fire_compiler import for_target_is_tuple, for_target_names
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _elem_name, _var_spelling
from mojo.middle.types import _elem_put
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes

def _bool_slot_value(gen, v: str, lp: str, idx: int, idx64: str):
    """Slot `idx` read as a `_Bool` when the callee that built `v` puts a bool
    there on every return (`gen._tuple_bool_slots`), else None."""
    flags = gen._tuple_bool_slots.get(v)
    if flags is None or not (0 <= idx < len(flags)) or _as_str(flags[idx]) != '1':
        return None
    word = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
    return gen._cast('_Bool', word)


def _tuple_elem_value(gen, vtype: str, v: str, idx: int) -> tuple[str, str]:
    """Read element `idx` of a tuple value (vtype, v), returning
    (elem_ctype, value). A tuple literal lowers with vtype 'MojoList *';
    a tuple RETURNED BY A CALL lowers with vtype 'int64_t' (the handle is
    boxed — this codegen's own `-> tuple[str, str]` annotation resolves to
    int64_t via _mojo_type), its real type only recoverable through
    _actual_types. The old consumers only handled the MojoList* case, so
    call-returned tuples were indexed with mojo_list_get_int — reading the
    (ctype, cval) string-pair tuples this codegen returns everywhere as
    decimal pointers. Resolve the actual type first, then pick the
    accessor from the element type, mirroring the MojoList* branch."""
    real = gen._get_actual_type(vtype, v)
    idx64 = gen._cast('int64_t', f"{idx}")
    if gimple_ctypes.TypeLattice.is_list(real):
        elem = gen._elem_of(v)
        suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, v))
        if vtype == real:
            lp = v
        else:
            # The C storage is int64_t (boxed handle); cast to a real
            # MojoList* temp before the accessor call, or GIMPLE rejects
            # "passing int64_t where MojoList * expected".
            lp = gen._coerce_to_type('int64_t', 'MojoList *', v)
        # A slot whose STATIC kind is `none` is the shared None box; the
        # static fact wins over the generic runtime-kinded read below, which
        # flattens the box to 0 for a destructured target.
        _sk0 = gen._struct_slot_kinds.get(v)
        if _sk0 is not None and 0 <= idx < len(_sk0) \
                and _sk0[idx] in ('none', 'n'):
            _nv0 = gen._rt_call('int64_t', 'mojo_list_get_boxed', [f"{lp}", idx64])
            gen._word_mark_boxed(_nv0)
            gen._word_mark_tagged(_nv0)
            return 'int64_t', _nv0
        # A POINTER slot (a set, a class instance, a dict) is read back as its
        # recorded ctype: the list stores its word, and the boxed reader below
        # would hand it back as an `int64_t` that then fails to compile where
        # the name is used as a pointer (`c, n = g()` with `g` returning
        # `(bool, set)`). The per-slot record is what the literal and the call
        # site both carry.
        _bv = _bool_slot_value(gen, v, lp, idx, idx64)
        if _bv is not None:
            return '_Bool', _bv
        _pst = gen._tuple_slot_types.get(_as_str(v))
        if _pst is None:
            _pst = gen._tuple_slot_types.get(_as_str(lp))
        if _pst is not None and 0 <= idx < len(_pst):
            _pct = _as_str(_pst[idx])
            if gimple_ctypes.TypeLattice.is_bool(_pct):
                _bw = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
                return '_Bool', gen._cast('_Bool', _bw)
            if gimple_ctypes.TypeLattice.ends_in_star(_pct):
                _pw = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
                _ptyped = gen._new_temp(_pct)
                gen._cast_into(_ptyped, _pct, _pw)
                return _pct, _ptyped
        # If the list is marked as having per-slot kinds that must be read
        # via mojo_list_get_boxed (e.g. a dict's keys materialized through
        # the opaque boxed path), use the boxed reader for every slot.
        _mkv = (gen._word_has_slot_kinds(v) or
                gen._word_has_slot_kinds(lp) or
                gen._word_has_slot_kinds(_as_str(v)) or
                gen._word_has_slot_kinds(_as_str(lp)))
        if _mkv:
            _ev = gen._rt_call('int64_t', 'mojo_list_get_boxed', [f"{lp}", idx64])
            gen._word_mark_boxed(_ev)
            gen._word_mark_dyn(_ev)
            # Destructuring keeps a None slot's BOX (the binder's own
            # `mojo_unbox_plain` would flatten it to 0) — see
            # `mojo_unbox_keep_none`.
            _kn = getattr(gen, '_keep_none_unbox_vals', None)
            if _kn is None:
                _kn = set()
                gen._keep_none_unbox_vals = _kn
            _kn.add(_as_str(_ev))
            return 'int64_t', _ev
        # A `struct.unpack(...)` result has ONE container ctype but a
        # per-slot real kind, statically known from the format string. The
        # subscript path already prefers that per-slot kind (emit_calls.py's
        # MojoList branch); this is the SAME preference for the other
        # statically-indexed read of a tuple, the `a, b = t` destructuring
        # target, which read every slot with `mojo_list_get_int` and so handed
        # `a, b = struct.unpack('<if', buf)` the float's raw IEEE-754 bits.
        # `idx` is always a literal here (the target list is walked in order),
        # so the slot kind is a compile-time fact — unlike a computed
        # subscript, which genuinely has none.
        _sk = gen._struct_slot_kinds.get(v)
        if _sk is not None and 0 <= idx < len(_sk):
            if _sk[idx] == 'none' or _sk[idx] == 'n':
                # A None slot is the shared box (stage 5c); read it back as
                # the box, not the integer 0.
                _nv = gen._rt_call('int64_t', 'mojo_list_get_boxed',
                                   [f"{lp}", idx64])
                gen._word_mark_boxed(_nv)
                gen._word_mark_tagged(_nv)
                return 'int64_t', _nv
            if gimple_ctypes.TypeLattice.is_double(_sk[idx]):
                return 'double', gen._rt_call('double', 'mojo_list_get_double', [f"{lp}", idx64])
            if _sk[idx] == 'bytes':
                # A bytes slot is a `MojoBytes *` stored in the raw int64_t
                # slot (see fire_runtime.h's MojoList comment), so the read
                # goes back through the coercion chokepoint rather than an
                # ad-hoc pointer cast — DESIGN.html R2/R3.
                _bp = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
                return 'MojoBytes *', gen._coerce_to_type(
                    'int64_t', 'MojoBytes *', _bp)
            if _sk[idx] == 'str':
                # A `char *` slot: the raw word IS the pointer, so this is
                # the string accessor and not a coercion. Only a
                # heterogeneous list LITERAL carries this kind — a
                # `struct.unpack` format cannot — including one that reached
                # this value through a `return`
                # (`gen._return_value_slot_kinds`).
                return 'char *', gen._rt_call('char *', 'mojo_list_get_str', [f"{lp}", idx64])
            return 'int64_t', gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
        # Per-slot types recorded for this exact value, when it has them:
        # a heterogeneous tuple literal, or a multi-value return's tuple
        # re-keyed onto the call result (see gen._return_slot_types). Each
        # slot is then read with ITS OWN type instead of the container's
        # single joined element type — which for `(cfg, model)` is the
        # useless int64_t, and produced a `Config *` local assigned an
        # int64_t read (GIMPLE: "internal compiler error: in build2").
        _pst = gen._tuple_slot_types.get(v)
        if _pst is not None and 0 <= idx < len(_pst):
            _pc = _pst[idx]
            if gimple_ctypes.TypeLattice.is_double(_pc):
                return 'double', gen._rt_call('double', 'mojo_list_get_double', [f"{lp}", idx64])
            if gimple_ctypes.TypeLattice.is_cstr(_pc):
                return 'char *', gen._rt_call('char *', 'mojo_list_get_str', [f"{lp}", idx64])
            if (gimple_ctypes.TypeLattice.is_number_scalar(_pc) or gimple_ctypes.TypeLattice.is_char(_pc) or gimple_ctypes.TypeLattice.is_unsolved(_pc)):
                return 'int64_t', gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
            # Any other slot type is a boxed pointer: read the raw slot and
            # put it back through the coercion chokepoint rather than an
            # ad-hoc cast (same rule as the bytes slot above).
            _pr = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
            return _pc, gen._coerce_to_type('int64_t', _pc, _pr)
        if suf == 'str':
            return 'char *', gen._rt_call('char *', 'mojo_list_get_str', [f"{lp}", idx64])
        if gimple_ctypes.TypeLattice.is_double(suf):
            return 'double', gen._rt_call('double', 'mojo_list_get_double', [f"{lp}", idx64])
        if gimple_ctypes.TypeLattice.is_int_word_or_bool(elem):
            _ev = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
            # `_elem_of`'s int64_t is also its "nothing recorded" default: a
            # value with no element record at all is a word whose kind only
            # the runtime knows (see `_dyn_word_vals`).
            if v not in gen._elem_types and lp not in gen._elem_types:
                gen._word_mark_dyn(_ev)
            return 'int64_t', _ev
        # Pointer elem that isn't char* (e.g. a nested MojoList*): read the
        # opaque int64_t then cast, matching the old 'int'-suffix handling.
        # An UNKNOWN/empty element type (the tuple handle's elem type was
        # never tracked) reads back as int64_t with NO cast — the previous
        # `({elem}){raw}` produced an empty `()` cast
        # (`a = ()_t5;` — not even valid C; repro:
        # std/test/builtin/test_int.mojo's `a, b = divmod(...)`).
        if not elem or elem == 'unknown':
            _ev = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
            gen._word_mark_dyn(_ev)
            return 'int64_t', _ev
        raw = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
        return elem, gen._cast(elem, raw)
    # Non-container / untracked: despite this function's name, its real
    # callers include plain multi-assign unpacking (`a, b = x`) over ANY
    # iterable, not just a syntactic tuple/call-return — `a, b = some_dict`
    # is real, valid Python (unpacks the dict's keys) and reaches here with
    # `vtype == 'MojoDict *'` directly (found via a real crash: DESIGN.html
    # R1/R5, shares _materialize_as_list with all()/any()/enumerate()/
    # *.join()/the list-pattern-target branch above in gimple_gen_stmts.py).
    lp = gen._materialize_as_list(vtype, v)
    _bv = _bool_slot_value(gen, v, lp, idx, idx64)
    if _bv is not None:
        return '_Bool', _bv
    _mkv = (gen._word_has_slot_kinds(lp) or
            gen._word_has_slot_kinds(_as_str(lp)))
    if _mkv:
        _ev = gen._rt_call('int64_t', 'mojo_list_get_boxed', [f"{lp}", idx64])
        gen._word_mark_boxed(_ev)
        gen._word_mark_dyn(_ev)
        _kn = getattr(gen, '_keep_none_unbox_vals', None)
        if _kn is None:
            _kn = set()
            gen._keep_none_unbox_vals = _kn
        _kn.add(_as_str(_ev))
        return 'int64_t', _ev
    elem = gen._elem_of(lp)
    suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, lp))
    if suf == 'str':
        return 'char *', gen._rt_call('char *', 'mojo_list_get_str', [f"{lp}", idx64])
    if gimple_ctypes.TypeLattice.is_double(suf):
        return 'double', gen._rt_call('double', 'mojo_list_get_double', [f"{lp}", idx64])
    _ev = gen._rt_call('int64_t', 'mojo_list_get_int', [f"{lp}", idx64])
    if lp not in gen._elem_types:
        gen._word_mark_dyn(_ev)
    return 'int64_t', _ev

def _try_const_fold_int(gen, expr) -> int | None:
    if isinstance(expr, gimple_ctypes.IntLiteral):
        return expr.value
    return None

def _tuple_unpack_slot_elems(gen, it_val: str, nslots: int) -> list:
    """Per-slot C element types for a tuple-UNPACKING loop target
    (`for k, v in <pairs>:`), from whatever container metadata is
    tracked for the iterable value: dict-items pairs have a char* key
    slot and the dict's own value-type value slot; a heterogeneous
    tuple-literal list carries its per-slot types (_elem_tuple_slots, the
    list's ELEMENT-tuple record); anything else falls back to the pair
    element type / int64_t."""
    is_dict_items = it_val in gen._dict_items_val_elems
    value_elem = gen._dict_items_val_elems.get(it_val) if is_dict_items else None
    slot_types = gen._elem_tuple_slots.get(it_val)
    # Presence test then indexed read, not `.get(it_val, 'int64_t')`: an
    # untyped `.get()` miss in the compiled compiler is the truthy None box,
    # so the default never applied and every slot got the box as its type.
    pair_elem = gen._nested_elem_types[it_val] if it_val in gen._nested_elem_types else 'int64_t'
    # A `zip(a, b)` / `enumerate(x)` RESULT records a pair-spec LIST
    # `[first, second]` in `_nested_elem_types`, not the joined ctype the
    # fallback below assumes -- handing that list to `list_suffix` crashed
    # `for i, (a, b) in enumerate(zip(...)):` (and the comprehension twin)
    # with `'list' object has no attribute 'strip'`. Read it through the
    # same `_as_dict` untyped view `_nested_pair_spec` (backend emit_infra)
    # uses: the table is declared `dict[str, str]` yet holds a list here,
    # so a typed read boxes/truncates it on the self-hosted path. Slot i's
    # type is then spec[i], falling back to int64_t past the spec's end.
    _pair_spec = []
    _pair_tbl: dict = _as_dict(gen._nested_elem_types)
    if it_val in _pair_tbl:
        _pv = _pair_tbl[it_val]
        if isinstance(_pv, list):
            _pair_spec = _as_list(_pv)
    elems = []
    # `_as_str` on every appended slot type: the source metadata dicts
    # (_tuple_slot_types / _nested_elem_types / _dict_items_val_elems)
    # can hand back a boxed/garbage value on the self-hosted path, and
    # `_declare_var`'s `mojo_str_cat` then ran `strlen()` on it — a hard
    # segfault on the single-TU `--dump myinterpreter.py`.
    for i in range(nslots):
        if is_dict_items:
            elems.append(('int64_t' if (it_val in gen._dict_items_int_keys
                                        or it_val in gen._dict_items_mixed_keys)
                          else 'char *') if i == 0
                         else _as_str(value_elem or 'int64_t'))
        elif slot_types is not None and i < len(slot_types):
            # The recorded slot type of a small-int literal is `int` -- the
            # 32-bit C spelling `_lower_IntLiteral` answers -- and a list of
            # tuple literals records those static ctypes on the OUTER list
            # (`_lower_list_literal`'s tuple-slot inheritance). A tuple-
            # UNPACK binding needs the 64-bit WORD, not the literal's
            # storage: the slot's kind is a runtime fact (the inner tuple's
            # kinds row -- the list can be mutated after the record), int 0
            # is the one ambiguous word (it is also the None word of an
            # absent optional), and a box cannot be held in 32 bits. The
            # accessor dispatch (`list_suffix`) reads both spellings
            # identically; the boxed-slot bind's `is_word` gate
            # (`_emit_boxed_slot_bind`'s callers) and the declaration do
            # not. The test is the lattice predicate, not `== 'int'`: on the
            # self-hosted path the table hands back a word, and `==` there
            # is an ADDRESS compare (the `_str_eq` reasoning).
            # bugs/CODEGEN_tuple_slot_is_none_nested.
            _st = _as_str(slot_types[i])
            elems.append('int64_t' if gimple_ctypes.TypeLattice.is_int_word(_st) else _st)
        elif _pair_spec:
            elems.append(_as_str(_pair_spec[i]) if i < len(_pair_spec) else 'int64_t')
        else:
            elems.append(_as_str(pair_elem))
    return elems

def _tuple_slot_types_plain_int(gen, it_val) -> bool:
    """True when the iterable's recorded tuple-slot types are ALL plain-int
    words (`TypeLattice.is_int_word`: `int` / `int64_t`) -- the one recorded
    shape a list of tuples can carry: every other kind's row marks the inner
    tuple mixed, and the record is dropped at the literal's append
    (`_lower_list_literal`'s `_ev_mixed`), leaving the no-slot-record case
    the boxed arms already cover.

    Such a slot's STATIC type says int, but the bind still cannot trust it
    for the kind question: the inner tuple's runtime kinds row is the truth
    (the list can be mutated after the record), and int 0 is the one
    ambiguous word -- it is also the None word of an absent optional, so a
    bare-word bind made `a is None` answer True for the integer 0. The
    boxed-slot bind (`_emit_boxed_slot_bind`) answers exactly this: the
    tagged read boxes the zero as the shared 'v' VALUE box, so `is None`
    asks the box (`mojo_word_is_none`) and the integer 0 answers False.
    Presence test then indexed read, never `.get()` plus `is None` on a
    default (the compiled compiler's miss is the truthy None box) -- the
    bare `.get()` + `is None` shape `_fl_no_slot_record` already uses. The
    spelling test is the lattice predicate, NOT a `==` on the entry: on the
    self-hosted path the table hands back a word, and `==` there is an
    ADDRESS compare that never matches (the `_str_eq` reasoning).
    """
    _tbl: dict = _as_dict(gen._elem_tuple_slots)
    _key: str = _as_str(it_val)
    if _key not in _tbl:
        return False
    _sts: list = _as_list(_tbl[_key])
    if len(_sts) == 0:
        return False
    for _i in range(len(_sts)):
        if not gimple_ctypes.TypeLattice.is_int_word(_as_str(_sts[_i])):
            return False
    return True

def starred_slot_index(slots: list) -> int:
    """Which slot of an unpacking target is `*`-starred, or -1 for none.

    Python's extended unpacking (`for first, *rest in ...`) puts the star in
    the SLOT TEXT, and `fire_compiler.for_target_names` keeps it there on
    purpose — "a starred leaf keeps its star ... the binding rules for it are
    the consumer's". Two consumers already read it: `boundnames`' binder
    strips it for the bound-name set, and the interpreter's
    `_bind_comprehension_target` finds it and does the before/star/after
    arithmetic. A third one did not, and used a slot as a variable name
    verbatim — so `*rest` reached the C declarator as `int64_t *rest;` and
    the assignment that followed was `*rest = _t22;`, a store through an
    UNINITIALISED pointer. It did not always crash: the slot landed in
    whatever the frame held, so `for first, *rest in [(1,2,3)]` printed
    `1 0` where CPython prints `1 [2, 3]`.

    By POSITION, which is what makes the rest of the rule expressible: every
    slot before the star is measured from the front of the item, every slot
    after it from the END, and the star takes what is left between them
    (`a, *mid, z` over a 4-item row gives `mid == [2, 3]`). Scanning names
    for a `*` character cannot express that; the interpreter's `star_idx` is
    the model.

    The first star wins. A second one is a CPython `SyntaxError` ("multiple
    starred expressions in assignment"), so it cannot come from real source —
    only from a hand-built AST, where treating the extra `*name` as an
    ordinary slot name is at least not a silent misreading of valid code.
    """
    for _i in range(len(slots)):
        _s = _as_str(slots[_i]).strip()
        if _s.startswith('*'):
            return _i
    return -1


def enumerate_start_nodes(node) -> list:
    """The `start=` expression of an `enumerate(...)` call, as a one-element
    list, or `[]` when the call has no start.

    Both spellings Python allows: a second POSITIONAL argument and the
    `start=` KEYWORD. The keyword one was silently dropped by the
    `for`-statement and comprehension lowerings (only `node.args` was read), so
    `for i, ch in enumerate(letters, start=1)` counted from 0 — containers/30
    printed `0 'c'` where CPython prints `1 'c'`, with no error anywhere.

    Returns a list rather than the node or None: in the self-hosted compiler
    an untyped `None` return is the erased word 0, so a caller's
    `node is not None` test answered True and lowered the `NoneType` as an
    expression (`/* TODO: unknown expr NoneType */`, and enumerate counted
    from a bogus start). A list's truthiness is reliable there.
    """
    _args = getattr(node, 'args', None) or []
    if len(_args) >= 2:
        return [_args[1]]
    for _k, _v in (getattr(node, 'kwargs', None) or []):
        if _as_str(_k) == 'start':
            return [_v]
    return []


def loop_elem_needs_kinded_read(gen, it_val: str, list_ptr: str) -> bool:
    """True when an iterable's slots are described per slot at RUNTIME, so a
    loop target must be the KINDED WORD `mojo_list_get_boxed` answers rather
    than a value read through the single accessor its promoted element type
    names.

    The one rule, shared by the `for` statement (`_gen_for_list`), `enumerate`
    (`_gen_for_enumerate`) and the comprehension `for` clause
    (`_compr_enumerate_loop`): `_gen_for_list` had it and the two enumerate
    paths did not, so `for i, v in enumerate(["", 0, None])` read every value
    with `mojo_list_get_str` — the list's joined element type is `char *` —
    which turned the int slot into `(char *)-1` (truthy, and a wild pointer
    repr dereferenced: containers/30 SIGSEGV) and printed the None slot as
    `''`. A slot no accessor can name is exactly what the runtime row is for.

    An iterable whose element type the codegen knows NOTHING about is included
    for the same reason `_gen_for_list` includes it: the value may carry a row
    only the runtime can read (a returned list, a generator's drained output),
    and a list with no row answers the identical word from
    `mojo_list_get_boxed`, so the boxed read costs nothing there.
    """
    if (gen._word_has_slot_kinds(_as_str(it_val))
            or gen._word_has_slot_kinds(_as_str(list_ptr))):
        return True
    return (_as_str(it_val) not in gen._elem_types
            and _as_str(list_ptr) not in gen._elem_types)


def starred_slot_name(slot: str) -> str:
    """The name a starred target slot binds: `'*rest'` -> `'rest'`. A slot
    with no star is returned unchanged, so a caller that has already found
    the star by position can hand every slot through this."""
    _s = _as_str(slot).strip()
    if _s.startswith('*'):
        return _s[1:].strip()
    return _s


def _emit_boxed_slot_bind(gen, cvn: str, ptr: str, idx: str) -> None:
    """Bind ONE unknown-kind tuple slot to its target C name `cvn`.

    The ONE rule the tuple-slot binders share -- `_gen_for_list`'s
    `_emit_target_assign`, `_compr_list_loop`'s `_emit_slot_assign`,
    `_zip_bind_slot`'s nested arm, and the two enumerate twins -- for the
    slot whose compile-time kind nothing recorded: a list of tuples carries
    no per-slot types the bind can TRUST on the outer list. The record a
    tuple-literal list does inherit (`_tuple_slot_types_plain_int`) is the
    literal's static storage, not proof the word is never a box -- int 0 is
    the one ambiguous word -- and every other kind's row drops the record
    at the literal's append (`_ev_mixed`), or nothing recorded it at all (a
    parameter, a call result). The inner tuples carry runtime kinds rows no
    table here keys by the outer name. The slot's kind is therefore a
    RUNTIME fact, and the read is the single-target kinds arm's
    (`mojo_list_get_boxed_tagged`, see `_gen_for_list`'s `_mkv` arm and
    `_compr_list_loop`'s kinds arm): an int slot answers with its bare word
    EXCEPT zero -- the one ambiguous value, it is also the NULL/None word of
    an absent optional -- which comes back as the shared 'v' VALUE box.

    The marks are the single-target arm's three: boxed (the name represents
    its word as a box), boxed_container (the container-kind dispatch
    renderer that knows a dict from an int -- a nested container slot comes
    back as its bare POINTER, and `mojo_cstr_or_int_str`'s only container
    arm is a LIST, so without it a dict value printed as its address), and
    -- the half this helper exists for -- maybe-none: an `is None` on the
    target must ask the box (`mojo_word_is_none`), and a boxed-but-unmarked
    target fell back to the bare-word compare against 0, which answered
    True for the integer 0 (bugs/CODEGEN_tuple_slot_is_none_nested).
    Deliberately NOT `_word_mark_tagged`: a str slot's read is the bare
    `char *`, and a tagged mark made print/f-string spell it via
    `mojo_repr_boxed`, which prints a heap string's ADDRESS (the same
    exclusion the single-target kinds arm documents).

    `idx` is the slot index as an already-spelled C expression (a literal
    index or an emitted temp name): `_rt_args` joins its args as text and
    `_as_str` is deliberately identity, so a Python int here would raise
    inside `_rt_call` (see `_zip_bind_slot`'s nested-arm note). Callers
    spell it `f"{i}"` / `str(j)` / the index temp, as they always did.
    """
    _raw = gen._rt_call('int64_t', 'mojo_list_get_boxed_tagged',
                        [_as_str(ptr), _as_str(idx)])
    gen._word_mark_boxed(cvn)
    gen._word_mark_boxed_container(cvn)
    gen._word_mark_maybe_none(cvn)
    # A rebind ends what an earlier assignment said the word holds: kept, a
    # `char *` record cast the box itself to a string (`'G.' + fn`).
    gen._actual_types.pop(_as_str(cvn), None)
    gen._copy(f"{cvn}", f"{_raw}")


def _emit_starred_slot_list(gen, list_ptr: str, name: str, start: str,
                            stop: str, slot_elem, boxed: bool = False) -> None:
    """`name = <list_ptr>[start:stop]`, emitted as a real counted loop.

    GIMPLE has no slice expression and no variable-length array, so the
    remainder is built the only way it can be: a fresh list, an index from
    `start`, and one append per element up to `stop`. `start`/`stop` are
    already-emitted int64_t operand NAMES, not literals, because a starred
    slot's own bounds depend on the item's runtime length (the slots after
    the star are counted from its end) — see `starred_slot_index`.

    The element accessor is the per-slot rule every non-starred slot uses
    (`mojo_list_get_str` for a `char *` slot, the int accessor otherwise),
    so the list the body goes on to read has the same element type as the
    row it came from.

    `boxed=True` is the runtime-dispatched source: a container whose slots
    have no static type of their own (a dict's tuple KEY in a mixed domain).
    Each element is read BOXED and appended under its own kind
    (`mojo_list_get_boxed` / `mojo_list_append_word`), so a str element stays
    a str and an int stays an int, and `slot_elem` is ignored — the list
    records no element type, and every reader asks the runtime what each
    element is.

    Declares `name` as a `MojoList *` and records its element type: the body
    must be able to print/iterate/len it as the list Python bound, which is
    the whole point of the star. The declaration is NOT forced — each site's
    own pre-pass declares the stripped name first (that is where the C
    declarations are emitted, before the loop opens), and `_declare_var` is
    first-decl-wins, so this call only fills the entry in when a site has not
    declared it yet.
    """
    _lp = _as_str(list_ptr)
    _nm = _as_str(name)
    gen._declare_var(_nm, 'MojoList *')
    if not boxed and slot_elem and not gimple_ctypes.TypeLattice.is_word(slot_elem):
        _elem_put(gen, _nm, slot_elem)
    _dst = gen._cname(_nm)
    _lst = gen._new_temp('MojoList *')
    gen._rt_into(_lst, 'mojo_list_new', [])
    gen._copy(f"{_dst}", _lst)
    _i = gen._new_val('int64_t', _as_str(start))
    _cond = gen._new_bb(); _body = gen._new_bb(); _after = gen._new_bb()
    gen._loop_head(_i, _as_str(stop), _cond, _body, '', _after, False)
    if boxed:
        _rd = gen._rt_call('int64_t', 'mojo_list_get_boxed', [_lp, _i])
        gen._void_call('mojo_list_append_word', [('MojoList *', _dst), ('int64_t', _rd)])
    elif gimple_ctypes.TypeLattice.list_suffix(slot_elem) == 'str':
        _rd = gen._rt_call('char *', 'mojo_list_get_str', [_lp, _i])
        gen._void_call('mojo_list_append_str', [('MojoList *', _dst), ('char *', _rd)])
    elif gimple_ctypes.TypeLattice.is_double(gimple_ctypes.TypeLattice.list_suffix(slot_elem)):
        _rd = gen._rt_call('double', 'mojo_list_get_double', [_lp, _i])
        gen._void_call('mojo_list_append_double', [('MojoList *', _dst), ('double', _rd)])
    else:
        _rd = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [_lp, _i])
        gen._void_call('mojo_list_append_int', [('MojoList *', _dst), ('int64_t', _rd)])
    gen._loop_tail(_i, _cond, '', _after, False)


def _emit_starred_slot_from_value(gen, name: str, value_ctype: str,
                                  value: str, slot_elem: str) -> None:
    """`name = [value]` — a starred slot whose remainder is exactly ONE value.

    The shape is `enumerate`/`zip`, which yield a 2-tuple per iteration, so
    `for i, *rest in enumerate(xs)` binds `rest` to a one-element LIST
    (`rest == [7]`, not `7`). These two lowerings have no shared row to slice
    — the pair is synthesized slot by slot — so this is the
    `_emit_starred_slot_list` counterpart for "the remainder is a value, not
    a range".

    `value_ctype` is the already-lowered value's C type and `value` its
    operand name; the element type recorded on the new list is `slot_elem`,
    which is the SEQUENCE's element type (what the value holds), not the
    value's C storage.
    """
    _nm = _as_str(name)
    gen._declare_var(_nm, 'MojoList *')
    if slot_elem and not gimple_ctypes.TypeLattice.is_word(slot_elem):
        _elem_put(gen, _nm, slot_elem)
    _dst = gen._cname(_nm)
    _lst = gen._new_temp('MojoList *')
    gen._rt_into(_lst, 'mojo_list_new', [])
    gen._copy(f"{_dst}", _lst)
    if gimple_ctypes.TypeLattice.list_suffix(slot_elem) == 'str':
        gen._void_call('mojo_list_append_str',
                       [('MojoList *', _dst), ('char *', _as_str(value))])
    elif gimple_ctypes.TypeLattice.is_double(gimple_ctypes.TypeLattice.list_suffix(slot_elem)):
        gen._void_call('mojo_list_append_double',
                       [('MojoList *', _dst), ('double', _as_str(value))])
    else:
        _iv = gen._cast('int64_t', _as_str(value))
        gen._void_call('mojo_list_append_int',
                       [('MojoList *', _dst), ('int64_t', _iv)])


def _register_bare_tuple_target(gen, vn: str, slot_elems: list) -> None:
    """Record the element facts of a tuple bound to ONE name — the bare
    target of `for p in zip(xs, ys)` / `[p for p in zip(xs)]`, and the
    single target of `for p in enumerate(xs)` / `[p for p in enumerate(xs)]`:
    `_elem_types[vn]` is the joined slot type (the homogeneous one when every
    slot agrees, else the int64_t word the mixed row's slots share) and
    `_tuple_slot_types` the per-slot list, exactly the pair a tuple LITERAL
    records on its temp (emit_exprs `_lower_tuple_literal`). The comprehension
    append propagates both onto its result, which is what routes the result's
    repr to the tuple-aware helpers; a subscript on the bare name reads its
    slot accessor from `_tuple_slot_types`."""
    _joined = _as_str(slot_elems[0]) if slot_elems else 'int64_t'
    for _e in slot_elems:
        if _as_str(_e) != _joined:
            _joined = 'int64_t'
    if slot_elems and _joined:
        _elem_put(gen, vn, _joined)
    _sts = []
    for _e in slot_elems:
        _sts.append(_as_str(_e) if _e else 'int64_t')
    gen._tuple_slot_types[vn] = _sts


def _emit_enumerate_pair(gen, idx_expr: str, val_expr: str, val_ctype: str,
                         kinded_value: bool = False) -> str:
    """Build one `(index, value)` pair for a SINGLE-target `enumerate` loop as
    a fresh `MojoList *` marked as a tuple, with its per-slot kinds recorded
    so the generic tuple repr/index paths see the same value CPython binds.

    CPython binds the whole `(index, element)` pair to a single loop target;
    the pair is the marked 2-slot list representation this area already uses
    (`_lower_builtin_enumerate_value`, `mojo_zip`, `_zip_synthesize_tuple`).
    Slot 0 is the (start-offset) index under 'i'; slot 1 goes under the kind
    `val_ctype` names — str, double, bool, bytes and every other kind each
    have a kinded appender, so a `MojoList` pair built here renders slot 1 by
    its real kind instead of its address/bits. `kinded_value` is for a
    runtime-described list slot (`loop_elem_needs_kinded_read`): the value is
    already a tagged word and `mojo_list_append_word` records the kind it
    carries. Returns the pair temp's C name; callers copy it to the target."""
    TL = gimple_ctypes.TypeLattice
    pair = gen._new_temp('MojoList *')
    gen._rt_into(pair, 'mojo_list_new', [])
    gen._emit_call('void', '', 'mojo_list_append_kinded',
                   [('MojoList *', pair), ('int64_t', _as_str(idx_expr)),
                    ('char', "'i'"), ('char', "'i'")])
    _vx = _as_str(val_expr)
    _vc = _as_str(val_ctype) if val_ctype else ''
    if kinded_value:
        gen._emit_call('void', '', 'mojo_list_append_word',
                       [('MojoList *', pair), ('int64_t', _vx)])
    elif TL.is_cstr(_vc) or TL.is_str(_vc):
        gen._emit_call('void', '', 'mojo_list_append_str_kinded',
                       [('MojoList *', pair), ('const char *', _vx)])
    elif TL.is_double(_vc):
        gen._emit_call('void', '', 'mojo_list_append_double_kinded',
                       [('MojoList *', pair), ('double', _vx),
                        ('char', "'i'")])
    elif TL.is_bool(_vc):
        _bw = _vx if TL.is_word(_vc) else gen._cast('int64_t', _vx)
        gen._emit_call('void', '', 'mojo_list_append_kinded_bool',
                       [('MojoList *', pair), ('int64_t', _bw)])
    elif TL.is_bytes(_vc):
        _byw = _vx if TL.is_word(_vc) else gen._cast('int64_t', _vx)
        gen._emit_call('void', '', 'mojo_list_append_kinded_bytes',
                       [('MojoList *', pair), ('int64_t', _byw)])
    else:
        _kind = TL.slot_kind_byte(_vc if _vc else 'int64_t')
        _wv = _vx if TL.is_word(_vc) else gen._cast('int64_t', _vx)
        gen._emit_call('void', '', 'mojo_list_append_kinded',
                       [('MojoList *', pair), ('int64_t', _wv),
                        ('char', "'" + _kind + "'"), ('char', "'i'")])
    gen._rt_void('mojo_mark_as_tuple', [f"{pair}"])
    return pair


def _single_loop_target_name(target):
    """The ONE name a loop target binds, or None when it binds more than one.

    A `for` target arrives as a source string, and `(x,)` is how a ONE-slot
    unpacking target is spelled: `for x, in seq:` binds `x` and nothing else,
    because the trailing comma is a spelling rather than a second slot (see
    `fire_compiler.target_slots`, which is where that comma is paid for once).
    A lowering that reads ONE value per iteration has to see through it,
    because `int64_t (x,);` is not a C declaration at all — gcc answers
    "expected ')' before ',' token" — and emitting one is how a program
    compiled: `Tools/c-analyzer/c_parser/preprocessor/__init__.py` writes
    `for patterns, in _resolve_file_values(...)` and
    `[i for i, in _resolve_file_values(...)]`, and both reached the generator
    consumer below with the literal string `'(patterns,)'`, which it declared
    as a variable name.

    `None` for a target that binds two or more names: the caller then knows the
    mismatch is not a spelling and has to decide what to do about it (a
    consumer that reads one value per iteration cannot answer it, and the
    generator path's own answer to that is filed rather than guessed).
    """
    if not for_target_is_tuple(target):
        return target
    leaves = for_target_names(target)
    if len(leaves) == 1:
        return leaves[0]
    return None


def _emit_starred_slot_from_cstr(gen, name: str, cstr: str, start, stop,
                                 dynamic: bool = False) -> None:
    """`name = [cstr[i] for i in range(start, stop)]` — the starred slot of a
    for target whose item is a C STRING, one 1-character string per element.

    The shape is `for k, *rest in <dict>` and `for k, *rest in d.items()`'s
    sibling over a string item: CPython unpacks the item, a key is a `str`, and
    indexing a `str` yields a 1-character `str`, so the remainder is a list of
    1-character STRINGS — `for k, *rest in {"abc": 1}` gives `rest == ['b',
    'c']`, not `rest == "bc"` and not a list of ints. `mojo_cstr_slice(s, i,
    i + 1)` is therefore both the element producer and the reason this is a
    counted loop rather than one call: GIMPLE has no comprehension and no slice
    expression.

    This is the third member of one family and the shape of the first two, so it
    is written as the same three steps they are: declare `name` as a
    `MojoList *` and record its element type (the body must be able to print and
    len it as the list Python bound — that is the whole point of the star), make
    a fresh list, then append one element per index from `start` up to `stop`.
    `start`/`stop` are already-emitted int64_t operand NAMES rather than
    literals, for the reason `starred_slot_index` gives: a starred slot's bounds
    depend on the item's RUNTIME length, and the slots after the star are counted
    from its end.

    `cstr` is the item as a C string. It is `const char *` on the dict-key path
    (`mojo_dict_iter_key`), and `mojo_cstr_slice` takes `char *`, so the
    const is cast away here rather than at the call site.

    `dynamic=True` is the mixed-domain text fallback: the same characters, but
    the list's element type is left unrecorded, because the other branch of
    the same loop fills this one name with boxed tuple elements
    (`_emit_starred_slot_list(boxed=True)`). Each character is appended as a
    str, which the runtime's kinds row records, so readers dispatch on it.
    """
    _nm = _as_str(name)
    gen._declare_var(_nm, 'MojoList *')
    if not dynamic:
        _elem_put(gen, _nm, 'char *')
    _dst = gen._cname(_nm)
    _lst = gen._new_temp('MojoList *')
    gen._rt_into(_lst, 'mojo_list_new', [])
    gen._copy(f"{_dst}", _lst)
    _src = gen._cast('char *', _as_str(cstr))
    _i = gen._new_val('int64_t', _as_str(start))
    _cond = gen._new_bb(); _body = gen._new_bb(); _after = gen._new_bb()
    gen._goto(_cond)
    gen._emit_label(_cond)
    _c = gen._cmp(_i, '<', _as_str(stop))
    gen._cond_goto(_c, _body, _after)
    gen._emit_label(_body)
    _one = gen._new_val('int64_t', "1LL")
    _next = gen._binop('int64_t', _i, '+', _one)
    _stop = gen._new_val('int64_t', f"{_next}")
    _chr = gen._rt_call('char *', 'mojo_cstr_slice', [_as_str(_src), _i, _as_str(_stop)])
    gen._void_call('mojo_list_append_str',
                   [('MojoList *', _dst), ('char *', _as_str(_chr))])
    gen._copy(_i, _next)
    gen._goto(_cond)
    gen._emit_label(_after)


def _gfl_declare_target_name(gen, shadow_name, vn: str, se: str) -> None:
    """Hoisted out of `_gen_for_list` (recursive nested closure) — the
    lifted-closure-env determinism fix; `gen`/`shadow_name` threaded."""
    if vn.startswith('(') and vn.endswith(')'):
        for _nv in gen._split_top_level_comma(vn[1:-1].strip()):
            _gfl_declare_target_name(gen, shadow_name, _nv, 'int64_t')
    else:
        gen._declare_var(vn, se, force=(vn == shadow_name)
                         or _var_spelling(gen, vn, se) != se)


class ZipLongestFillRefusal(ValueError):
    """A `zip_longest` `fillvalue` — or an ABSENT one — this value model
    cannot put in a loop-target slot.

    It lives here rather than in `emit_loops.py` because TWO modules have to
    agree about it: the lowering raises it and `_gen_stmt_ForStmt` in
    `emit_stmts.py` decides what to do with it, and that decision is the whole
    point of the class.

    A `ValueError` subclass, and the distinction is load-bearing rather than
    cosmetic: a plain `ValueError` out of `_gen_for_zip_longest` means "this
    narrowing does not handle the shape, fall back to the generic path", and
    the generic path DROPS the loop and emits `mojo_unsupported_iter` — a
    program that prints nothing and exits 0, which is a wrong answer with no
    diagnostic. This class is the other case: the shape WAS understood and the
    value it needs has no representation here, so the message IS the answer
    and the caller re-raises instead of falling back.

    Raised only where the fill can REACH the slot (`_zip_longest_reaches` in
    `emit_loops.py`), so a slot whose own sequence is long enough that the
    fill is never selected raises nothing.
    """


# ── `for ... else` / `while ... else` ─────────────────────────────────────────
# The `else` clause of a loop runs when the loop ends WITHOUT a `break`. The lowerings of
# the loop forms never emitted it (a list/dict/str/range/while loop with an `else` ran its
# body and silently dropped the clause), so it is desugared here, once, ahead of all of
# them:
#
#     ok = True
#     for x in it:            # every `break` OWNED by this loop becomes `ok = False; break`
#         ...
#     if ok:
#         <else clause>
#
# `break`s owned by this loop are those not inside a nested loop's BODY (they belong to
# that loop), a nested def, or a lambda; a `break` in a nested loop's own `else` clause
# does belong to this loop. The original nodes are never mutated (a module can be compiled
# twice): new statement nodes are built.

def _loop_else_flag_name(line, col) -> str:
    # Named by the loop's own source position, not by a module-level counter:
    # a flag is function-local, and a position is unique among the loops of one
    # file, so no global state is needed. The counter was read-modify-written
    # through a module list; under the self-hosted binary every for-else in a
    # function got `_loop_ok_1` (the bump did not persist), so the flags
    # aliased, and the reference's numbering depended on what compiled earlier
    # in the process.
    return '_loop_ok_L' + str(line) + '_C' + str(col)


def _loop_else_rewrite_breaks(stmts: list, flag: str) -> list:
    out: list = []
    for st in (stmts or []):
        out.append(_loop_else_rewrite_stmt(st, flag))
    return out


def _loop_else_rewrite_stmt(st, flag: str):
    if isinstance(st, BreakStmt):
        return IfStmt(condition=BoolLiteral(value=True, line=st.line, col=st.col),
                      then_body=[AssignStmt(target=IdentExpr(name=flag, line=st.line, col=st.col),
                                            value=BoolLiteral(value=False, line=st.line, col=st.col),
                                            line=st.line, col=st.col),
                                 BreakStmt(line=st.line, col=st.col)],
                      elifs=[], else_body=None, line=st.line, col=st.col)
    if isinstance(st, IfStmt):
        new_elifs: list = []
        for _el in (st.elifs or []):
            new_elifs.append((_el[0], _loop_else_rewrite_breaks(_el[1], flag)))
        return IfStmt(condition=st.condition,
                      then_body=_loop_else_rewrite_breaks(st.then_body, flag),
                      elifs=new_elifs,
                      else_body=(_loop_else_rewrite_breaks(st.else_body, flag)
                                 if st.else_body else st.else_body),
                      line=st.line, col=st.col)
    if isinstance(st, TryStmt):
        new_handlers: list = []
        for _h in (st.handlers or []):
            new_handlers.append(ExceptHandler(exc_type=_h.exc_type, name=_h.name,
                                              body=_loop_else_rewrite_breaks(_h.body, flag),
                                              line=_h.line, col=_h.col))
        return TryStmt(body=_loop_else_rewrite_breaks(st.body, flag), handlers=new_handlers,
                       else_body=(_loop_else_rewrite_breaks(st.else_body, flag)
                                  if st.else_body else st.else_body),
                       finally_body=(_loop_else_rewrite_breaks(st.finally_body, flag)
                                     if st.finally_body else st.finally_body),
                       line=st.line, col=st.col)
    if isinstance(st, WithStmt):
        return WithStmt(items=st.items, body=_loop_else_rewrite_breaks(st.body, flag),
                        is_async=st.is_async, line=st.line, col=st.col)
    if isinstance(st, MatchStmt):
        new_cases: list = []
        for _c in (st.cases or []):
            new_cases.append(MatchCase(patterns=_c.patterns,
                                       body=_loop_else_rewrite_breaks(_c.body, flag),
                                       guard=_c.guard, line=_c.line, col=_c.col))
        return MatchStmt(subject=st.subject, cases=new_cases, line=st.line, col=st.col)
    if isinstance(st, ForStmt):
        # its body's breaks are its own; a break in its ELSE clause is ours
        return ForStmt(target=st.target, iterable=st.iterable, body=st.body,
                       else_body=(_loop_else_rewrite_breaks(st.else_body, flag)
                                  if st.else_body else st.else_body),
                       is_async=st.is_async, line=st.line, col=st.col)
    if isinstance(st, WhileStmt):
        return WhileStmt(condition=st.condition, body=st.body,
                         else_body=(_loop_else_rewrite_breaks(st.else_body, flag)
                                    if st.else_body else st.else_body),
                         line=st.line, col=st.col)
    return st


#: The member of a Template that no source can name: what iterating it gives.
_TEMPLATE_PARTS = '<parts>'


def template_items(gen, node):
    """`node`, the expression a loop goes over, or its parts as a list when it
    is a Template (PEP 750): its nonempty texts and its interpolations."""
    if gimple_ctypes.TypeLattice.is_tstr_template(_as_str(gen._quick_type(node))):
        return gimple_ctypes.MemberExpr(node, _TEMPLATE_PARTS)
    return node


def desugar_loop_else(node) -> list:
    """The statements a `for`/`while` WITH an `else` clause stands for (see above); the loop
    inside has no `else` of its own."""
    line = node.line
    col = node.col
    flag = _loop_else_flag_name(line, col)
    body = _loop_else_rewrite_breaks(node.body, flag)
    if isinstance(node, ForStmt):
        loop = ForStmt(target=node.target, iterable=node.iterable, body=body, else_body=None,
                       is_async=node.is_async, line=line, col=col)
    else:
        loop = WhileStmt(condition=node.condition, body=body, else_body=None, line=line, col=col)
    return [AssignStmt(target=IdentExpr(name=flag, line=line, col=col),
                       value=BoolLiteral(value=True, line=line, col=col), line=line, col=col),
            loop,
            IfStmt(condition=IdentExpr(name=flag, line=line, col=col),
                   then_body=node.else_body, elifs=[], else_body=None, line=line, col=col)]

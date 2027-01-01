# Moved from gimple_ctypes.py - shared middle-end (mojo/middle).
# Import rewrite performed via AST; original docstring/comments preserved below.
"""Shared C-type utilities and leaf constants for the GIMPLE backend.

Mechanically extracted from gimple_codegen.py (Wave-2 integration, M1).
Leaf-most module: stdlib imports only; every other gimple_* module may
import from here without cycles. Definitions are verbatim moves;
gimple_codegen re-imports them so unqualified internal references and
external `from gimple_codegen import X` keep working unchanged.
"""
from __future__ import annotations

# `_RUNTIME_FUNCS` (runtime function name -> C return type) is defined ONCE,
# in gimple_codegen.py, and re-exported here: this file previously held
# a second, STALE copy that had drifted (it was missing eight entries,
# so a new runtime function added to the real table was invisible to
# anything reading this one). gimple_codegen is the module the rest of
# the compiler imports the name from, so it stays the definition and
# this is a re-export rather than the reverse.
import os
import re
import sys
import dataclasses
from fire_compiler import split_top_level_commas, target_slots, for_target_is_tuple, for_target_names, for_target_single_name, IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral, EllipsisLiteral, DottedLiteral, NoneLiteral, CastExpr, IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr, SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr, ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension, Generator, VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt, ReturnStmt, RaiseStmt, BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt, ImportStmt, FromImportStmt, IfStmt, WhileStmt, ForStmt, FunctionDef, TryStmt, WithStmt, ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt, GlobalStmt, NonlocalStmt, DelStmt, MatchStmt, MatchCase, StructDef, TraitDef, YieldExpr, YieldFromExpr, AwaitExpr, py_tokenize, Parser, _as_str, _as_int, _as_intlit_node, _as_boollit_node, _as_floatlit_node, _float_c_literal, _signed_int64, _signed_int64_c_literal, decode_c_escapes, _ptr_slot_in_range
from module_loader import load_module, get_symbol_type
import ast_rewriter
import mlir
import regex_compile
from generated_dispatch import _SIGNED as _GD_SIGNED, _UNSIGNED as _GD_UNSIGNED, _FLOAT as _GD_FLOAT, _BIN_OPS as _GD_BIN_OPS, _CMP_OPS as _GD_CMP_OPS, _STMT_DISPATCH, _EXPR_DISPATCH
import mojo.ir.types as gir_types


def _as_type(t):
    """A `Type` passes through; everything else is a C-type spelling.

    Stage 4's bridge: predicates accept either form, so a table already
    migrated to `Type` stops round-tripping through `.name` while the rest
    of the backend still passes strings. Text goes through `spelled()`, so
    no predicate's answer changes for a string input.
    """
    if gir_types.type_spelling_of(t):
        return t
    return gir_types.spelled(t)


def _elem_stored(gen, name: str):
    """The stored element-type value for `name`, or `None` when nothing usable
    is recorded (GIR stage 4).

    Bridges the table's three shapes: a `Type` is returned as is; `None` and
    the self-hosted erased-slot sentinel are "nothing recorded"; a spelling is
    returned as `_as_str` (so `''`/`'unknown'` survive as the sentinels the
    readers understand). The range guard is the self-hosted one documented in
    `_elem_of`: a metadata slot whose dict value type unified to `int64_t`
    hands back a tiny integer as `char *`, and `_declare_var`'s `mojo_str_cat`
    would `strlen()` it.
    """
    if name not in gen._elem_types:
        return None
    v = gen._elem_types[name]
    # `type_spelling_of` (a bare-name isinstance INSIDE mojo/ir/types.py), not
    # `isinstance(v, gir_types.Type)`: that module-attribute test is False in the
    # self-hosted compiler, every stored `Type` fell through to `_as_str(v)` and came
    # back as its box pointer read as text ("Z("), so call sites recorded no element
    # type and print() took the generic `_mojo_repr_list` (classes_09/12/28).
    if gir_types.type_spelling_of(v):
        return v
    if v is None:
        return None
    if isinstance(v, list):
        # A pair-spec LIST (`[first, second, ...]`), carried here when a
        # nested-element entry was copied into `_elem_types` (e.g. the
        # assigned `z = list(zip(...))` result): no single element C type
        # exists to answer, and handing the list to `_ptr_slot_in_range`
        # crashed codegen comparing it with ints. `_nested_elem_text`
        # answers '' for the same shape in the nested table.
        return None
    if not _ptr_slot_in_range(v):
        return None
    return _as_str(v)


def _elem_type_of(gen, name: str):
    """The element type for `name` as a `Type` (GIR stage 4, L3 steps 1-3).

    `_elem_of` (backend) answers the C SPELLING for the many consumers that
    feed C-type contexts (`_declare_var`'s ctype, `_cast`, `_actual_types`,
    a subscript's result type). The consumers that want the type itself —
    the `TypeLattice` predicates, `list_suffix`/`slot_kind_byte` and the kind
    maps — accept either form through `_as_type`, and this hands them the
    `Type`. Absence and the two sentinels answer `int64_t`, exactly
    `_elem_of`'s arithmetic default.

    Lives here, not in `emit_infra`, so the middle tier
    (`loops_shared`/`stmts_shared`/`itcursor`) can reach it without importing
    the backend.
    """
    v = _elem_stored(gen, name)
    if gir_types.type_spelling_of(v):
        return v
    if not v or v == 'unknown':
        return gir_types.type_named('int64_t')
    return gir_types.type_named(_as_str(v))


def _var_put(gen, name: str, value) -> None:
    """The ONE writer of `gen.var_types` (GIR stage 4, step 3, landing W0).

    `var_types` maps a value name to its C type, stored as the `Type` object
    (W2; W0 installed the chokepoint with the spelling).

    The spelling is no longer stored: canonicalising it as TEXT was measured
    unsafe (the codegen's `'char * *'` normalises to `'char **'`, and the
    consumers that slice it — `ot[:-2]`, `rstrip(' *')` — misparsed it, which
    broke 5 stdlib files). Storing the interned `Type` and reading the
    spelling only at a text edge (`.name` / `_elem_name`) makes the
    representation explicit; `_var_of` is the Type accessor.

    `None` is not an entry — absence is how "not declared" is said, and every
    membership test (`name in gen.var_types`) means declared — so a `None`
    write removes the key instead of storing a sentinel a reader would treat
    as a C type.
    """
    if value is None:
        gen.var_types.pop(name, None)
        return
    if isinstance(value, gir_types.Type):
        gen.var_types[name] = value
        return
    if isinstance(value, str):
        if not value:
            gen.var_types[name] = value
            return
        gen.var_types[name] = gir_types.type_named(value)
        return
    gen.var_types[name] = value

def _var_of(gen, name: str, default=None):
    """The C type `gen.var_types` records for `name`, as a `Type` (stage 4
    step 3, landing W1).

    `var_types` stores the `Type` object (W2); a spelling can still arrive
    from a caller's `default`, so this answers the `Type` for either form and
    the `TypeLattice` predicates never depend on which one they were handed.
    A missing name answers `default` — which may itself be a spelling — so the
    absent-key semantics callers rely on (`is_word_or_none(...)` answering
    False for an undeclared name) are preserved exactly: `None` stays `None`.
    """
    v = gen.var_types.get(name, default)
    if v is None or isinstance(v, gir_types.Type):
        return v
    if isinstance(v, str):
        if not v:
            return v
        return gir_types.type_named(v)
    return v


def _var_update(gen, mapping) -> None:
    """Merge `mapping` into `gen.var_types` through `_var_put`.

    The dict-merge writers (a closure's `outer_scope`, the scratch table's
    `func_return_types`) used `.update(...)`/`.setdefault(...)` and bypassed
    the chokepoint, so they stored the raw spelling while every other entry
    held the `Type`. Readers tolerate both through `_elem_name`, but "the
    table holds the type" is a one-representation claim, so the merges go
    through here too.
    """
    for k, v in (mapping or {}).items():
        _var_put(gen, k, v)


def _var_setdefault(gen, name, value) -> None:
    """`var_types.setdefault` with the chokepoint's normalisation: write only
    when the name has no entry at all, so an existing declaration wins."""
    if name not in gen.var_types:
        _var_put(gen, name, value)


def _base_ctype(t) -> str:
    """The type with EVERY trailing pointer star (and the spaces before them)
    removed: `Span *` -> `Span`, `char **` -> `char`, `char * *` -> `char`.

    The base-name view the struct-method/symbol composers want. The callers
    used `spelling[:-2]`, which assumed the one `' *'` shape; stage 4's
    `Type` -> `.name` view produces the canonical `char **`, where `[:-2]`
    leaves `'char '` (and eats a character of `char*`). A `Type` input is
    answered by its `.name`; the trailing-star strip is a loop so any depth
    and any spacing agrees."""
    s = _elem_name(t)
    if not s:
        return ''        # no static type: matches no struct or method key
    while s and (s[-1] == '*' or s[-1] == ' '):
        s = s[:-1]
    return s.strip()


def captures_dict(captures: list) -> dict:
    """`dict(ci.captures)` for a list of `(name, type)` pairs, as an explicit typed loop.

    `dict(x)` on an untyped `x` is lowered by the compiled compiler as a copy of a DICT, and `ci.captures`
    is a LIST of pairs: `mojo_dict_copy` then walked list cells as key objects and segfaulted in
    `_dict_key_object_copy` (bootstrap-stage2-dumps:fire_compiler.py). Index, not unpack: a tuple
    unpack re-boxes the slots."""
    out: dict = {}
    for _cap in captures:
        out[_as_str(_cap[0])] = _cap[1]
    return out


def _elem_name(elem) -> str:
    """The C spelling of a value that may be a `Type` or a string.

    The stage-4 tables now store the interned `Type` (`_elem_put`,
    `_var_put`); a string can still arrive from a caller's default, a
    spelling-defaulted scope merge, or a `Type`-unaware AST literal. `.name`
    is the exact inverse of `type_named` for the spellings the tables hold,
    so every text edge takes this rather than guessing."""
    # The Type test and the `.name` read both live in mojo/ir/types.py, where
    # `Type` is a bare name (see `type_spelling_of`). Doing the isinstance here
    # as `gir_types.Type` made it False in the self-hosted compiler, and the
    # Type object then went down the text path below and came out as the box
    # pointer read as a string ("Z(" in a lambda's parameter list).
    _sp = gir_types.type_spelling_of(elem)
    if _sp:
        return _sp
    return _as_str(elem)


def _struct_import_alias(gen, name: str) -> str:
    """`name` resolved through `gen._struct_import_aliases` (`from m import C as D`
    makes `D` denote `C`), or `name` itself when it is no alias.

    A membership test and an index on the DECLARED table, not
    `(getattr(gen, '_struct_import_aliases', None) or {}).get(name, name)`: the
    compiled compiler lowers that expression to untyped boxed-dict calls whose
    miss answer is the box sentinel (`"\\x01"`), so a constructor call's name was
    replaced by it and the lookup crashed inside the dict (every program that
    builds a class instance)."""
    aliases: dict = gen._struct_import_aliases
    if name in aliases:
        return _as_str(aliases[name])
    return name


def _struct_c_rename(gen, name: str) -> str:
    """`name` through `gen._c_kw_struct_renames` (a class whose name is a C
    keyword was renamed), or itself. Same typed-read reasoning as
    `_struct_import_alias`."""
    renames: dict = gen._c_kw_struct_renames
    if name in renames:
        return _as_str(renames[name])
    return name


def _var_spelling(gen, name: str, default: str) -> str:
    """The C spelling of `gen.var_types[name]`, or `default` when `name` has no
    entry.

    Written as a membership test and an index, never as
    `_elem_name(gen.var_types.get(name, default))`: `var_types` holds `Type`
    objects and `default` is a `str`, so the compiled compiler gives the `.get`
    expression a tagged-word type, a recorded `Type` comes back inside a box,
    `_elem_name`'s `Type` test fails on the box, and the spelling is the box's
    bytes (an empty cast `()x` on `for i in range(-2, 4): d[i] = i * i`,
    containers/15). The index of a name known to be present keeps the table's
    own value type."""
    if name in gen.var_types:
        return _elem_name(gen.var_types[name])
    return default


def _declared_as_other(gen, name: str, ctype) -> bool:
    """True iff `name` is already declared in `gen.var_types` as a C type other
    than `ctype` -- a rebind that needs a fresh C variable (`force=`).

    An absent name is not a retype. Written as a membership test rather than
    `_elem_name(gen.var_types.get(name)) not in (None, ctype)`: in the
    self-hosted binary an absent key's `.get()` is the erased word 0, which is
    not `None`, so the first loop over a name read as a retype and minted a
    `_shadowN_<name>` duplicate of the variable it had just declared (funcs/19,
    params/33). `ctype` may be a spelling or a `Type`; `_elem_name` answers the
    spelling for either, so the comparison is always between two spellings."""
    if name not in gen.var_types:
        return False
    return _elem_name(gen.var_types[name]) != _elem_name(ctype)


def _elem_put(gen, name: str, value) -> None:
    """The ONE writer of `gen._elem_types` (GIR stage 4, step 2, L3 step 4).

    `_elem_types` maps a value name to its ELEMENT C type, stored as an
    interned `Type` (`mojo.ir.types`) — the table's final representation.
    Every spelling consumer reads the SPELLING through `_elem_of` (a `.name`
    view over `_elem_type_of`), and every type consumer takes the `Type`, so
    no reader needs the table's raw value as text.

    * `None` means "no element type": the key is REMOVED, because absence is
      how this table says it (`_declare_var`'s `elem is None` arm pops it);
    * `''` and `'unknown'` are stored as the strings they are: both are
      sentinels the predicates answer for, and `type_named` would invent a
      spelling for them;
    * a `str` becomes `type_named(str)` (interned);
    * a `Type` is stored as is; anything else is stored unchanged, so an
      unexpected value stays visible instead of being silently turned into a
      name.
    """
    if value is None:
        gen._elem_types.pop(name, None)
        return
    if isinstance(value, gir_types.Type):
        gen._elem_types[name] = value
        return
    if isinstance(value, str):
        if value == '' or value == 'unknown':
            gen._elem_types[name] = value
            return
        gen._elem_types[name] = gir_types.type_named(value)
        return
    gen._elem_types[name] = value


import mojo.ir.build as _ir_build
import mojo.middle.simd_width as _simd_width
import mojo.middle.float8_dtype as _float8_dtype
from mojo.middle.global_ctypes import dispatch_table_global_ctype  # the table lives in a leaf module, see global_ctypes.py

def _debug_note(where: str, detail: object='') -> None:
    """Report a deliberately-swallowed error on stdout when MOJO_DEBUG is set.

    Codegen degrades gracefully on some failures (module imports, type
    inference, generic instantiation).  Those paths intentionally continue
    with reduced information; this hook makes them diagnosable without
    changing compiler behavior for normal runs.

    `print(..., flush=True)` to plain stdout, NOT `file=sys.stderr`: the
    self-hosted backend has no lowering for `sys.stderr`/`sys.stderr.write`
    (see `_compile_imported_module`'s own identical fix in
    gimple_gen_resolve.py) — it faults at the `sys.stderr` attribute access
    itself. That fault is a real, catchable exception under this runtime's
    setjmp-based exception protocol, so it doesn't crash outright; instead
    it becomes a NEW exception raised from inside whatever `except:` block
    had just called `_debug_note` to report the ORIGINAL failure. If that
    surrounding `except` has nothing further to catch it, the new exception
    propagates in its place -- but the global exception MESSAGE slot
    (`mojo_exc_msg_set`) is never overwritten by the stderr fault itself, so
    the propagated exception still carries the original failure's message
    text, making the real cause (this line) invisible from the outside.
    Concretely: `_gen_stmt_ForStmt`'s zip-loop fallback (gimple_gen_stmts.py)
    calls this on a caught `ValueError`, and self-hosted `--dump-full fire.py`
    would silently DROP an entire sibling module (gimple_gen_coro.py) whose
    `for (a, b), c in zip(...)` shape hit that fallback, with only a
    misleadingly-labeled "# ERROR: ...: zip() lowering needs a tuple loop
    target" reaching the module-level catch-all in
    `_compile_imported_module` -- the real point of failure was here, not
    the original (correctly-handled) ValueError.
    """
    if os.environ.get('MOJO_DEBUG'):
        print(f'[gimple_codegen] {where}: {detail}', flush=True)

def _params_have_vararg(params: list) -> bool:
    """True if any `(name, type)` pair in `params` is a `*args`/`**kwargs`
    slot (name starts with `*`).

    Indexed, NOT `any(pn.startswith('*') for pn, _ in params)` — a
    generator-expression target unpack over a `list[tuple[str, str]]`'s
    elements boxes both slots to int64_t on the self-hosted path, which
    GCC then rejects outright as undeclared C identifiers (`'pn'
    undeclared`) — a hard compile failure, not just a silently-wrong
    value, first exposed when an unrelated edit forced this file's
    CAS-cached object to be recompiled from scratch. This single
    helper replaces ~8 duplicated copies of the same broken idiom across
    gimple_module_gen.py.
    """
    if not params:
        return False
    for i in range(len(params)):
        if params[i][0].startswith('*'):
            return True
    return False

def _param_names_stripped(params: list) -> list:
    """`[pn.lstrip('*') for pn, _ in (params or [])]` — as a plain unpack
    LOOP, not a comprehension: a comprehension's target unpack over a
    `list[tuple[str, str]]` boxes both slots to int64_t self-hosted (see
    `_params_have_vararg`'s sibling note and
    identifier-field-key identity). Shared
    here instead of re-deriving the loop at each call site."""
    out = []
    for pn, _pt in params or []:
        out.append(pn.lstrip('*'))
    return out

def is_star_spread(node) -> bool:
    """True for a `*expr` element of a list/tuple/set display.

    The one discriminator for "this element EXTENDS the container instead of
    being APPENDED to it", shared by every site that has to know: the list and
    tuple lowerings in `mojo/backend_gimple/emit_exprs.py` (which emit the
    extend), and `_infer_list_elem_type` in `mojo/middle/resolve_shared.py`
    (which must not let a spread's operand type into the literal's element-type
    join — see that function's own note).

    `op == '*'` and not `op in ('*', '**')`: `**x` inside a list or tuple
    display is not a spread in Python, and this codegen does not extend for
    one, so a `**` element really does occupy exactly one slot and its kind
    byte belongs in the kinds string. Spelling the test as `'*'` only is what
    keeps those two facts the same fact at all four sites.
    """
    return isinstance(node, UnaryOp) and node.op == '*'


# The API suffixes `TypeLattice.list_suffix` selects (`mojo_list_get_<suffix>`).
# A suffix is a name for a reader, not a C type, so it has its own constants.
LIST_SUFFIX_INT = 'int'
LIST_SUFFIX_DOUBLE = 'double'
LIST_SUFFIX_STR = 'str'


class TypeLattice:
    """Numeric type promotion lattice for Mojo → C lowering.

    join(t1, t2) implements C11 usual-arithmetic-conversion rules:
      - If either operand is float, float wins; wider float wins.
      - If both are signed ints, wider wins.
      - If both are unsigned ints, wider wins.
      - If mixed signed/unsigned: if unsigned rank >= signed rank → unsigned; else signed.
    """
    # No class-level aliases of the generated rank tables: nothing reads
    # `TypeLattice._SIGNED` and an alias of a `dict` global was the one class
    # attribute whose C slot (`int64_t`) disagreed with the owner's `MojoDict *`.

    @classmethod
    def is_float(cls, t) -> bool:
        # `if not t` first: the compiled path can hand these predicates a
        # NULL/empty type string where the reference never does, and
        # `None in <dict>`/`'*' in None` lower to a runtime `in` whose
        # `strcmp` then dereferences the NULL (SIGSEGV in `_dict_lookup`
        # via `mojo_in_dispatch_str`). Repro: std/runtime/tracing.mojo's
        # `join(t1=NULL, ...)`.
        if not t:
            return False
        return _as_type(t).is_ranked_float()

    @classmethod
    def is_signed(cls, t) -> bool:
        if not t:
            return False
        return _as_type(t).is_ranked_signed()

    @classmethod
    def is_unsigned(cls, t) -> bool:
        if not t:
            return False
        return _as_type(t).is_ranked_unsigned()

    @classmethod
    def is_int(cls, t) -> bool:
        if not t:
            return False
        return _as_type(t).is_ranked_int()

    @classmethod
    def is_int64(cls, t) -> bool:
        """Ranked 64-bit integer (signed or unsigned): the width-8 arm of
        the cross-unit module-global registry spelling test."""
        if not t:
            return False
        ty = _as_type(t)
        return ty.is_ranked_int() and ty.bits == 64

    @classmethod
    def is_numeric(cls, t) -> bool:
        return cls.is_float(t) or cls.is_int(t)

    @classmethod
    def is_pointer(cls, t) -> bool:
        if not t:
            return False
        if isinstance(t, gir_types.Type):
            return t.is_pointer()
        # Keep the structural test on raw text: `spelled()` normalises
        # `char*` to `char *` and answers OPAQUE, which would change this
        # predicate's answer for a spelling it used to accept.
        return '*' in t

    @classmethod
    def is_cstr(cls, t) -> bool:
        """`t` is the C spelling of a string value (`char *`). The one place
        that spells the test, so stage 4 (the GIR plan) can change what a string
        type IS without touching its callers."""
        if not t:
            return False
        return _as_type(t).is_cstr()

    @classmethod
    def is_str(cls, t) -> bool:
        """`t` is the C spelling of a lazy `MojoStr` string VALUE
        (`MojoStr *`). Distinct from `is_cstr`, which is the EAGER C string
        (`char *`): the two are different representations, so a test that wants
        "either string" asks both."""
        if not t:
            return False
        return _as_type(t).is_mojo_str()

    @classmethod
    def is_span(cls, t) -> bool:
        """`t` is the C spelling of a Mojo `Span` (`Span *`). Its element type
        is erased from the C type, so a consumer that needs it must prove the
        Mojo type elsewhere (`emit_resolve`'s span proof)."""
        if not t:
            return False
        return _as_type(t).is_mojo_span()

    @classmethod
    def ends_in_star(cls, t) -> bool:
        """`t` is spelled as a pointer to something (`... *`): a struct, list,
        string or other handle. Narrower than `is_pointer`, which also accepts
        function-pointer spellings that merely contain a `*`."""
        if not t:
            return False
        if isinstance(t, gir_types.Type):
            return t.ends_in_star()
        # One definition, shared with `Type.ends_in_star`: a trailing `*` is a
        # pointer however it is spaced. The old `endswith(' *')` rejected the
        # canonical pointer-to-pointer spelling `char **` (and `char*`), which
        # stage 4's `Type` -> name view now produces for a table that used to
        # hold `char * *`.
        return gir_types.ends_in_star_spelling(t)

    @classmethod
    def is_list(cls, t) -> bool:
        """`t` is the C spelling of a list/tuple value (`MojoList *`)."""
        if not t:
            return False
        return _as_type(t).is_mojo_list()

    @classmethod
    def is_dict(cls, t) -> bool:
        """`t` is the C spelling of a dict value (`MojoDict *`)."""
        if not t:
            return False
        return _as_type(t).is_mojo_dict()

    @classmethod
    def is_set(cls, t) -> bool:
        """`t` is the C spelling of a set value (`MojoSet *`)."""
        if not t:
            return False
        return _as_type(t).is_mojo_set()

    @classmethod
    def is_bytes(cls, t) -> bool:
        """`t` is the C spelling of a bytes value (`MojoBytes *`)."""
        if not t:
            return False
        return _as_type(t).is_mojo_bytes()

    # Tuple-membership predicates (GIR stage 4). Each one answers
    # exactly what the tuple test it replaces answered, `None` included where
    # the tuple lists it; `tools/type_string_codemod.py` maps each tuple to it.
    @classmethod
    def is_int_word_or_bool(cls, t) -> bool:
        """frozen: no new callers; compose class predicates instead.
        `t in ('int', 'int64_t', '_Bool')`."""
        if not t:
            return False
        ty = _as_type(t)
        return ty.is_int_word() or ty.is_c_bool()

    @classmethod
    def is_int_word_or_voidp(cls, t) -> bool:
        """frozen: no new callers; compose class predicates instead.
        `t in ('int', 'int64_t', 'void *')`."""
        return cls.is_int_word(t) or cls.is_voidp(t)

    @classmethod
    def is_py_scalar(cls, t) -> bool:
        """`t in ('int64_t', 'double', '_Bool', 'char *')`: the C spellings of
        Python's int, float, bool and str."""
        if not t:
            return False
        ty = _as_type(t)
        return ty.is_word() or ty.is_double() or ty.is_c_bool() or ty.is_cstr()

    @classmethod
    def is_word_or_cstr(cls, t) -> bool:
        """frozen: no new callers; compose class predicates instead.
        `t in ('int64_t', 'char *')`."""
        if not t:
            return False
        ty = _as_type(t)
        return ty.is_word() or ty.is_cstr()

    @classmethod
    def is_int_word_or_none(cls, t) -> bool:
        """frozen: no new callers; compose class predicates instead.
        `t in (None, 'int', 'int64_t')`: also True for a missing type."""
        if t is None:
            return True
        return _as_type(t).is_int_word()

    @classmethod
    def is_word_or_none(cls, t) -> bool:
        """frozen: no new callers; compose class predicates instead.
        `t in (None, 'int64_t')`: also True for a missing type."""
        if t is None:
            return True
        return _as_type(t).is_word()

    @classmethod
    def is_word_or_bytes(cls, t) -> bool:
        """frozen: no new callers; compose class predicates instead.
        `t in ('int64_t', 'MojoBytes *')`."""
        if not t:
            return False
        ty = _as_type(t)
        return ty.is_word() or ty.is_mojo_bytes()

    @classmethod
    def is_word_or_list(cls, t) -> bool:
        """frozen: no new callers; compose class predicates instead.
        `t in ('int64_t', 'MojoList *')`."""
        if not t:
            return False
        ty = _as_type(t)
        return ty.is_word() or ty.is_mojo_list()

    # The UNSOLVED marker (GIR stage 4 tail). `''` and `'unknown'` are
    # the two spellings the inference leaves behind when it has no answer, and
    # callers that want "no answer" must ask this rather than re-spell one of
    # them — one of them was already written beside the other in a single
    # tuple (`loops_shared`'s slot-kind test), which is the evidence that they
    # are one fact. A MISSING table entry (`None`) is deliberately NOT this:
    # it is a separate predicate (`is_int_word_or_none`, `is_word_or_none`),
    # because a `not in` test that must reject an absent entry would otherwise
    # start accepting it.
    @classmethod
    def is_unsolved(cls, t) -> bool:
        """`t` is the inference's "no answer" marker: `''` or `'unknown'`."""
        if t is None:
            return False
        return t == '' or t == 'unknown'

    @classmethod
    def is_no_type(cls, t) -> bool:
        """`t` is the empty "no type" marker `''`, and only that. `is_unsolved`
        also takes `'unknown'`; a tuple that names only `''` asks this, so the
        `'unknown'` it would add is not accepted by accident."""
        if t is None:
            return False
        return t == ''

    @classmethod
    def is_word_or_unsolved(cls, t) -> bool:
        """frozen: no new callers; compose class predicates instead.
        The word, or no type at all: `t in ('int64_t', '', 'unknown')`."""
        return cls.is_word(t) or cls.is_unsolved(t)

    @classmethod
    def is_int_word_or_unsolved(cls, t) -> bool:
        """frozen: no new callers; compose class predicates instead.
        `t in ('int', 'int64_t', '', 'unknown')`."""
        return cls.is_int_word(t) or cls.is_unsolved(t)

    # The representation CLASSES below compose the single-type predicates
    # above rather than re-spelling their memberships: each is the answer to
    # one question about the value model, and `tools/type_string_codemod.py`
    # emits them (or a disjunction of them) for the tuples that spelled the
    # same union by hand. Composition matters for correctness as well as for
    # one-place-ness: a class that later gains a member (a new container
    # handle, say) is then gained at every call site at once.
    @classmethod
    def is_boxable(cls, t) -> bool:
        """A Python value that occupies exactly one boxed slot: the untyped
        word, a float, a bool, a string, or a container handle.
        `t in ('int64_t', 'double', '_Bool', 'char *', 'MojoList *',
        'MojoDict *', 'MojoSet *')`."""
        return (cls.is_word(t) or cls.is_double(t) or cls.is_bool(t)
                or cls.is_cstr(t) or cls.is_list(t) or cls.is_dict(t)
                or cls.is_set(t))

    @classmethod
    def is_word_value(cls, t) -> bool:
        """A value held in one machine word that is NOT a float or a bool: the
        untyped word, a string, or a container handle. (A double travels in a
        real C double and a bool in a `_Bool`, so neither is a word value.)
        `t in ('int64_t', 'char *', 'MojoList *', 'MojoDict *', 'MojoSet *')`."""
        return (cls.is_word(t) or cls.is_cstr(t) or cls.is_list(t)
                or cls.is_dict(t) or cls.is_set(t))

    @classmethod
    def is_c_scalar(cls, t) -> bool:
        """A scalar the C lowering can declare, cast and pass as itself: the
        4-byte int, the word, a double, a bool or a string.
        `t in ('int', 'int64_t', 'double', '_Bool', 'char *')`."""
        return (cls.is_int_word(t) or cls.is_double(t) or cls.is_bool(t)
                or cls.is_cstr(t))

    @classmethod
    def is_number_scalar(cls, t) -> bool:
        """A scalar that is not a string: the 4-byte int, the word, a double or
        a bool. `t in ('int', 'int64_t', 'double', '_Bool')`."""
        return cls.is_int_word(t) or cls.is_double(t) or cls.is_bool(t)

    @classmethod
    def is_int_word(cls, t) -> bool:
        """`t` is the C spelling of a plain int or the untyped word: exactly
        `int` or `int64_t`, the pair the lowering tests with `in ('int', 'int64_t')`."""
        if not t:
            return False
        return _as_type(t).is_int_word()

    @classmethod
    def is_word(cls, t) -> bool:
        """`t` is the untyped 64-bit word (`int64_t`). The one place that spells
        the test (stage 4, the GIR plan)."""
        if not t:
            return False
        return _as_type(t).is_word()

    @classmethod
    def is_uword(cls, t) -> bool:
        """`t` is the UNSIGNED machine word (`uint64_t`) — `is_word`'s unsigned
        twin, for a value that is a count or an index and may have been tagged
        unsigned (the bswap/bit-length paths and the list/bytes repeat counts)."""
        if not t:
            return False
        return _as_type(t).is_uword()

    # NO `t: str` ANNOTATION on any predicate here: `var_types` stores `Type`
    # objects, and the self-hosted compiler converts an argument to the
    # annotated `str` with `str()` -- the predicate then compared the box's
    # decimal address and answered False (a generator passed to a function
    # was iterated as a list, only in the self-built binary).

    # The handle and pointer spellings the backend names directly. Each is a
    # plain equality (like `is_c_int`), so it answers EXACTLY its own spelling:
    # `is_generator` does not take a subclass, an erased word, or a missing
    # type. They exist so the stage-4 ratchet's remaining `== '<Handle> *'`
    # tests have one spelling to ask instead of re-spelling the handle.
    @classmethod
    def is_generator(cls, t) -> bool:
        """`t` is exactly `MojoGenerator *`."""
        if not t:
            return False
        return _elem_name(t) == 'MojoGenerator *'

    @classmethod
    def is_async(cls, t) -> bool:
        """`t` is exactly `MojoAsync *` (the coroutine handle, distinct from
        `MojoGenerator *`: a generator yields, an async runs)."""
        if not t:
            return False
        return _elem_name(t) == 'MojoAsync *'

    @classmethod
    def is_bound_method(cls, t) -> bool:
        """`t` is exactly `MojoBoundMethod *`."""
        if not t:
            return False
        return _elem_name(t) == 'MojoBoundMethod *'

    @classmethod
    def is_memoryview(cls, t) -> bool:
        """`t` is exactly `MojoMemoryView *`."""
        if not t:
            return False
        return _elem_name(t) == 'MojoMemoryView *'

    @classmethod
    def is_struct_fmt(cls, t) -> bool:
        """`t` is exactly `MojoStructFmt *` (the `struct` module's handle)."""
        if not t:
            return False
        return _elem_name(t) == 'MojoStructFmt *'

    @classmethod
    def is_siter_bytes(cls, t) -> bool:
        """`t` is exactly `_SIterBytes *` (the bytes iterator handle)."""
        if not t:
            return False
        return _elem_name(t) == '_SIterBytes *'

    @classmethod
    def is_module_loader(cls, t) -> bool:
        """`t` is exactly `ModuleLoader *`."""
        if not t:
            return False
        return _elem_name(t) == 'ModuleLoader *'

    @classmethod
    def is_tstr_template(cls, t) -> bool:
        """`t` is exactly `MojoTStrTemplate *` (a PEP 750 Template handle)."""
        if not t:
            return False
        return _elem_name(t) == 'MojoTStrTemplate *'

    @classmethod
    def is_tstr_interpolation(cls, t) -> bool:
        """`t` is exactly `MojoTStrInterpolation *` (a PEP 750 Interpolation handle)."""
        if not t:
            return False
        return _elem_name(t) == 'MojoTStrInterpolation *'

    @classmethod
    def is_vararg_fn(cls, t) -> bool:
        """`t` is exactly `MojoVarargFn *` (a vararg callable handle)."""
        if not t:
            return False
        return _elem_name(t) == 'MojoVarargFn *'

    @classmethod
    def is_word_ptr(cls, t) -> bool:
        """`t` is exactly `int64_t *` — a POINTER TO a word, not the word
        itself (`is_word`) and not any other pointer (`is_pointer`)."""
        if not t:
            return False
        return _elem_name(t) == 'int64_t *'

    @classmethod
    def is_const_cstr(cls, t) -> bool:
        """`t` is exactly `const char *`, the read-only C string a runtime
        signature declares. Distinct from `is_cstr`'s mutable `char *`."""
        if not t:
            return False
        return _elem_name(t) == 'const char *'

    @classmethod
    def is_short(cls, t) -> bool:
        """`t` is exactly `short` (the C short spelling, not `int16_t`)."""
        if not t:
            return False
        return _elem_name(t) == 'short'

    @classmethod
    def is_ushort(cls, t) -> bool:
        """`t` is exactly `unsigned short` (not `uint16_t`)."""
        if not t:
            return False
        return _elem_name(t) == 'unsigned short'

    @classmethod
    def is_unsigned_int(cls, t) -> bool:
        """`t` is exactly `unsigned int` (not `uint32_t`)."""
        if not t:
            return False
        return _elem_name(t) == 'unsigned int'

    @classmethod
    def is_fp16(cls, t) -> bool:
        """`t` is exactly `__fp16`, the half-precision C spelling. `is_float`
        is the whole float class (`double`, `float`, `__fp16`)."""
        if not t:
            return False
        return _elem_name(t) == '__fp16'

    @classmethod
    def is_bf16(cls, t) -> bool:
        """`t` is exactly `__bf16`, the bfloat16 C spelling. A sibling width
        of `__fp16` with its own runtime converter (`is_narrow_float` is the
        pair question, this is the one-spelling question)."""
        if not t:
            return False
        return _elem_name(t) == '__bf16'

    @classmethod
    def is_narrow_float(cls, t) -> bool:
        """`t` is one of the narrow float C spellings, `__bf16` or `__fp16`.
        They have no libm entry of their own, so a call on one is made at
        `float` and narrowed back (see `emit_methods`' `__floor__` arm).
        Composed from the two single-spelling predicates so the pair has
        one definition alongside them."""
        return cls.is_fp16(t) or cls.is_bf16(t)

    @classmethod
    def is_none_type(cls, t) -> bool:
        """`t` is exactly `None` — the Mojo `None` TYPE annotation as it
        reaches the backend's string vocabulary. Distinct from the absent
        table entry (`None` itself) and from `is_void`."""
        if not t:
            return False
        return _elem_name(t) == 'None'

    @classmethod
    def ends_with_star(cls, t: str) -> bool:
        """`t` ends in a `*` with or without the space (`char *`, `char*`).
        Narrower than `is_pointer` (which accepts a `*` anywhere, including a
        function-pointer spelling) and wider than `ends_in_star` (which
        requires the canonical `... *` spelling). Safe on a non-string: the
        call sites this replaced were guarded by `isinstance(t, str)`."""
        if not isinstance(t, str):
            return False
        return t.endswith('*')

    @classmethod
    def is_char(cls, t) -> bool:
        """`t` is the single-byte character scalar (`char`, not `char *`).
        Distinct from `is_int_word`: a `char` is narrower than the word and
        needs widening before it is appended, cast or compared as an int."""
        if not t:
            return False
        return _as_type(t).is_char()

    @classmethod
    def is_u8(cls, t) -> bool:
        """`t` is the unsigned byte scalar (`uint8_t`). Distinct from `is_char`
        (a signed C `char`): both are one byte but only `char` is the string
        byte the indexing paths produce."""
        if not t:
            return False
        return _as_type(t).is_u8()

    # The remaining single C integer spellings (GIR stage 4, the exact
    # rewrites). Each one is a plain equality, so it answers exactly its own
    # spelling: a tuple test that named several integer widths is an `or` of
    # these, and `is_int` (the whole integer table, `unsigned int` included)
    # is not a substitute for it.
    @classmethod
    def is_c_int(cls, t) -> bool:
        """`t` is exactly `int` (the 4-byte C int). `is_int_word` also takes `int64_t`."""
        if not t:
            return False
        return _elem_name(t) == 'int'

    @classmethod
    def is_i8(cls, t) -> bool:
        """`t` is exactly `int8_t`."""
        if not t:
            return False
        return _elem_name(t) == 'int8_t'

    @classmethod
    def is_i16(cls, t) -> bool:
        """`t` is exactly `int16_t`."""
        if not t:
            return False
        return _elem_name(t) == 'int16_t'

    @classmethod
    def is_i32(cls, t) -> bool:
        """`t` is exactly `int32_t`."""
        if not t:
            return False
        return _elem_name(t) == 'int32_t'

    @classmethod
    def is_u16(cls, t) -> bool:
        """`t` is exactly `uint16_t`."""
        if not t:
            return False
        return _elem_name(t) == 'uint16_t'

    @classmethod
    def is_u32(cls, t) -> bool:
        """`t` is exactly `uint32_t`."""
        if not t:
            return False
        return _elem_name(t) == 'uint32_t'

    @classmethod
    def is_c_long(cls, t) -> bool:
        """`t` is the bare C `long` spelling — the declared return type of a
        runtime call such as `sysconf` (`gimple_codegen._KNOWN_SIGS`). It is
        deliberately not in the promotion lattice (`_TYPE_SIGNED`): a `long` is
        formatted and cast as a scalar, but it must not be promoted as a Mojo
        integer width."""
        if not t:
            return False
        return _as_type(t).is_c_long()

    @classmethod
    def is_type_param(cls, t) -> bool:
        """`t` is the C spelling of a compile-time type parameter carried as a
        value (`DType *`, `DType`, or any `*DType` spelling)."""
        if not t:
            return False
        return t in ('DType *', 'DType') or t.endswith('DType')

    @classmethod
    def is_void(cls, t) -> bool:
        """`t` is exactly `void` (no value), as opposed to `is_voidp`'s
        untyped pointer (`void *`) or a missing/unsolved type."""
        if not t:
            return False
        return _as_type(t).is_void()

    @classmethod
    def is_voidp(cls, t) -> bool:
        """`t` is the untyped pointer (`void *`) — the C spelling of `None` and
        of an opaque handle whose real type the body cannot name."""
        if not t:
            return False
        return _as_type(t).is_void_ptr()

    @classmethod
    def is_double(cls, t) -> bool:
        """`t` is exactly `double` (not `float`; see `is_float` for both)."""
        if not t:
            return False
        return _as_type(t).is_double()

    @classmethod
    def is_c_float(cls, t) -> bool:
        """`t` is exactly `float` (not `double`, and not `__fp16`: `is_float` takes all three)."""
        if not t:
            return False
        return _elem_name(t) == 'float'

    @classmethod
    def is_bool(cls, t) -> bool:
        if not t:
            return False
        return _as_type(t).is_c_bool()

    @classmethod
    def is_cpp_bool(cls, t) -> bool:
        """`t` is the C++ spelling of a bool (`bool`, where C spells it
        `_Bool`). The main backend's vocabulary is `_Bool` — `_TYPE_MAP` and
        `_c_to_cpp_scalar_type` translate on the way into `.cpp` text — so
        `is_bool` deliberately stays the C question (200+ call sites depend on
        that); this is the C++ emitter's twin. A `bool`-annotated MOJO field is
        not this: `_TYPE_MAP` lowers that one to `int`."""
        if not t:
            return False
        return _as_type(t).is_cpp_bool()

    @classmethod
    def is_cpp_int_scalar(cls, t) -> bool:
        """`t` is one of the C++ emitter's integer-like scalars:
        `t in ('int', 'int64_t', '_Bool', 'bool')` — `is_int_word` composed
        with the two bool spellings. These are the values that emitter lowers
        through `(int64_t)` at a call argument or in a `*args` pack."""
        return cls.is_int_word(t) or cls.is_bool(t) or cls.is_cpp_bool(t)

    @classmethod
    def join(cls, t1: str, t2: str) -> str:
        """LUB for binary arithmetic result type."""
        if t1 == t2:
            return t1
        if cls.is_bool(t1):
            t1 = 'int'
        if cls.is_bool(t2):
            t2 = 'int'
        if t1 == t2:
            return t1
        if cls.is_pointer(t1) or cls.is_pointer(t2):
            if cls.is_pointer(t1) and cls.is_pointer(t2):
                if cls.is_voidp(t1) or cls.is_voidp(t2):
                    return 'void *'
                if cls.is_cstr(t1) or cls.is_cstr(t2):
                    return 'char *'
                return 'int64_t'
            return t1 if cls.is_pointer(t1) else t2
        if cls.is_float(t1) or cls.is_float(t2):
            r1 = _TYPE_FLOAT.get(t1, 0)
            r2 = _TYPE_FLOAT.get(t2, 0)
            if r1 == 0:
                return t2
            if r2 == 0:
                return t1
            return t1 if r1 >= r2 else t2
        rs1 = _TYPE_SIGNED.get(t1, 0)
        rs2 = _TYPE_SIGNED.get(t2, 0)
        ru1 = _TYPE_UNSIGNED.get(t1, 0)
        ru2 = _TYPE_UNSIGNED.get(t2, 0)
        if rs1 and rs2:
            return t1 if rs1 >= rs2 else t2
        if ru1 and ru2:
            return t1 if ru1 >= ru2 else t2
        if rs1 and ru2:
            return t2 if ru2 >= rs1 else t1
        if ru1 and rs2:
            return t1 if ru1 >= rs2 else t2
        return 'int64_t'

    @classmethod
    def join_all(cls, types: list) -> str:
        """LUB of a list of types (e.g. for return type inference)."""
        if not types:
            return 'void'
        result = types[0]
        for t in types[1:]:
            if cls.is_void(result):
                result = t
            elif not cls.is_void(t):
                result = cls.join(result, t)
        return result

    @classmethod
    def coerce(cls, src: str, dst: str, val: str) -> str:
        """Return `val` cast to `dst` if types differ.
        NOTE: GIMPLE only allows single-level casts on simple variables.
        This method must be called only when val is guaranteed to be a simple
        variable name, not a function call or compound expression.
        """
        if src == dst:
            return val
        if ((cls.is_int_word(src) or cls.is_bool(src))
                and (cls.is_int_word(dst) or cls.is_bool(dst))):
            if src == dst:
                return val
            return f'({dst}){val}'
        if cls.is_bool(src):
            if cls.is_c_int(dst):
                return f'(int){val}'
            return f'({dst}){val}'
        if cls.is_bool(dst):
            return f'(_Bool){val}'
        if cls.ends_in_star(src) and cls.is_word(dst):
            if cls.is_voidp(src):
                return f'(int64_t){val}'
            return f'(int64_t)(void *){val}'
        if cls.is_word(src) and cls.ends_in_star(dst):
            if cls.is_voidp(dst):
                return f'(void *){val}'
            raise TypeError(f'UNSAFE CAST: int64_t → {dst} requires type validation in _actual_types. Call must verify via _actual_types[{val}] before casting. Use (void *){val} as intermediate if truly generic.')
        return f'({dst}){val}'

    @classmethod
    def list_suffix(cls, elem) -> str:
        """Select 'int'/'double'/'str' API suffix based on element C type.

        `elem` may be a spelling string or a `Type` (stage 4 step 2: the
        element-type table stores `Type`s). `_TYPE_FLOAT` is a set of
        SPELLINGS, so the membership test reads `.name`; the predicates take
        either form through `_as_type`."""
        _elem = _as_type(elem)
        if _elem.name in _TYPE_FLOAT:
            return LIST_SUFFIX_DOUBLE
        if cls.is_cstr(_elem):
            return LIST_SUFFIX_STR
        return LIST_SUFFIX_INT

    @classmethod
    def slot_kind_byte(cls, elem) -> str:
        """The one byte per list slot of `mojo_list_set_kinds`' alphabet that
        an element of C type `elem` holds — see that function's docstring in
        runtime/fire_runtime.c for the alphabet and the MOJO_KIND_* names.

        A MojoList slot is a raw int64_t, so every consumer that has to know
        what a slot HOLDS (the repr, the per-slot readers, the sorters) needs
        this one mapping rather than its own; the runtime's own default for an
        undescribed slot is 'i', so an unrecognised element type maps there too
        instead of inventing a letter.

        `None` is NOT decided here — it is indistinguishable from 0 once
        lowered, so a caller that can still see the expression (a list
        literal) detects it there, as _list_literal_slot_kind does.

        `elem` may be a spelling string or a `Type` (stage 4 step 2), so the
        `_TYPE_FLOAT` membership reads `.name` and the predicates take
        either form."""
        _elem = _as_type(elem)
        if _elem.name in _TYPE_FLOAT:
            return 'd'
        if cls.is_cstr(_elem) or cls.is_str(_elem):
            return 'p'
        if cls.is_bytes(_elem):
            return 's'
        # A SET and a DICT have no letter of their own, and 'l' is the
        # nested-LIST arm: the repr walks a 'l' slot as a MojoList, so a set or
        # dict pointer under it printed garbage / its address (`({'q'}, 'f1')`
        # in a tuple). 'o' is the runtime's "kind unknown, dispatch on the
        # value" slot, and the value dispatch (mojo_repr_word ->
        # mojo_repr_boxed) renders a registered set or dict from its contents.
        if cls.is_set(_elem) or cls.is_dict(_elem):
            return 'o'
        if cls.is_list(_elem):
            return 'l'
        return 'i'

    # The MOJO_KIND_* constant each alphabet byte is named by in
    # runtime/fire_runtime.h, so generated C says `MOJO_KIND_STR` rather than a
    # bare `'p'`. The header is the one definition of the letters; this is the
    # one definition of their names.
    SLOT_KIND_CONST = {'i': 'INT', 'd': 'DOUBLE', 's': 'BYTES',
                       'p': 'STR', 'l': 'LIST', 'n': 'NONE', 'o': 'OBJ'}

    @classmethod
    def slot_kind_const(cls, b: str) -> str:
        """`MOJO_KIND_<NAME>` for alphabet byte `b`, as C text. A function
        rather than an f-string over `SLOT_KIND_CONST[b]` at each call site:
        a class-attribute dict's VALUE is a word of unknown kind in the
        self-hosted compiler, and the f-string printed the name's address
        (`MOJO_KIND_4321104256`)."""
        # An explicit chain, not `cls.SLOT_KIND_CONST[b]`: a class-attribute dict
        # literal is not populated in the compiled compiler (the lookup raised
        # `KeyError: i` on the first `list.sort()`/`reverse()` it lowered).
        # `SLOT_KIND_CONST` above stays the documented table; the two agree.
        name: str = ''
        if b == 'i':
            name = 'INT'
        elif b == 'd':
            name = 'DOUBLE'
        elif b == 's':
            name = 'BYTES'
        elif b == 'p':
            name = 'STR'
        elif b == 'l':
            name = 'LIST'
        elif b == 'n':
            name = 'NONE'
        elif b == 'o':
            name = 'OBJ'
        else:
            raise KeyError(b)
        return 'MOJO_KIND_' + name

    @classmethod
    def printf_fmt(cls, ctype: str) -> str:
        if cls.is_double(ctype) or cls.is_c_float(ctype) or cls.is_fp16(ctype):
            return '%g'
        if cls.is_cstr(ctype):
            return '%s'
        if cls.is_char(ctype):
            return '%c'
        if cls.is_word(ctype):
            return '%ld'
        if cls.is_uword(ctype):
            return '%lu'
        if (cls.is_unsigned_int(ctype) or cls.is_u32(ctype)
                or cls.is_u16(ctype) or cls.is_u8(ctype)):
            return '%u'
        return '%d'
_TYPE_MAP: dict[str | None, str] = {'Int': 'int64_t', 'Int8': 'int8_t', 'Int16': 'int16_t', 'Int32': 'int32_t', 'Int64': 'int64_t', 'UInt': 'uint64_t', 'UInt8': 'uint8_t', 'UInt16': 'uint16_t', 'UInt32': 'uint32_t', 'UInt64': 'uint64_t', 'Float16': '__fp16', 'Float32': 'float', 'Float64': 'double', 'Float': 'double', 'Double': 'double', 'float': 'double', 'Bool': '_Bool', 'bool': '_Bool', 'String': 'char *', 'str': 'char *', 'List': 'MojoList *', 'list': 'MojoList *', 'Dict': 'MojoDict *', 'dict': 'MojoDict *', 'Set': 'MojoSet *', 'set': 'MojoSet *', 'Str': 'MojoStr *', 'bytes': 'MojoBytes *', 'bytearray': 'MojoBytes *', 'memoryview': 'MojoMemoryView *', 'None': 'void', 'object': 'int64_t'}


def type_map_has(name: str) -> bool:
    """`name in _TYPE_MAP`, as a function. Other modules reach this table
    through here instead of `gimple_ctypes._TYPE_MAP`: a module-global DICT read
    across the compiler's own import cycle lowers to a NULL `(int64_t)0`
    ("ct param or undeclared") in the self-hosted binary, so every
    `_TYPE_MAP.get(x)` / `x in _TYPE_MAP` there answered "absent"."""
    return name in _TYPE_MAP


def type_map_get(name: str) -> str:
    """`_TYPE_MAP[name]`, or '' when absent (see `type_map_has`)."""
    if name in _TYPE_MAP:
        return _as_str(_TYPE_MAP[name])
    return ''
# Python builtin name -> the C type it evaluates to. ONE table, because
# two consumers need it and they were two lists: `_quick_type` (which
# types the enclosing function's PROTOTYPE and every local) and
# `_gmi_collect_self_assigns` (which types `self.<field> = <builtin>(...)`).
# The second list was missing every builtin here that is not a literal
# ctor — `sorted`, `reversed`, `map`, `filter`, `range`, `tuple`,
# `enumerate`, `zip` — so `self.itos = sorted(set(text))` declared the
# field `int64_t`, the MojoList* was boxed on the store, and every later
# read of `self.itos` went through the dynamic tagged path with no element
# type: `for i, c in enumerate(self.itos)` bound `c` as int64_t and passed
# those raw pointer bits to `stoi[c] = i`, which gimple rejects outright
# ("invalid argument to gimple call" — mojo_dict_set_int takes char *).
_BUILTIN_RET_CTYPES = {
    'set': 'MojoSet *', 'dict': 'MojoDict *', 'list': 'MojoList *',
    # sorted()/reversed() both materialise a MojoList*
    # (see _lower_builtin_sorted / _lower_builtin_reversed).
    'sorted': 'MojoList *', 'reversed': 'MojoList *',
    # enumerate() in VALUE position builds a list of (index, value)
    # pair-lists; as a `for` target it is an iterator instead, but that
    # path dispatches on the call's own shape, not on this type.
    'enumerate': 'MojoList *',
    # zip() chains mojo_zip, which walks MojoLists and returns a new one
    # of pair-lists.
    'zip': 'MojoList *',
    # mojo_range/mojo_range3 return a MojoList*.
    'range': 'MojoList *',
    # tuple(x) lowers to the same MojoList as list(x).
    'tuple': 'MojoList *',
    # map(f, xs) / filter(f, xs) build their result in the CODEGEN
    # (_build_per_element_list), not in the runtime: mojo_map/mojo_filter
    # are identity stubs because a char* function pointer cannot call back
    # into a GIMPLE-compiled body. Both really do produce a MojoList of
    # results / kept elements.
    'map': 'MojoList *', 'filter': 'MojoList *',
    # Bytes/bytearray materialize a MojoBytes*, not a container.
    'bytes': 'MojoBytes *', 'bytearray': 'MojoBytes *',
    # Naming the runtime constructors too, so a `self.x = mojo_list_new()`
    # -shaped call is answered from the same place.
    'mojo_list_new': 'MojoList *', 'mojo_dict_new': 'MojoDict *',
    'mojo_set_new': 'MojoSet *',
    # The Mojo spellings of the container types.
    'DynamicVector': 'MojoList *', 'Dict': 'MojoDict *', 'Set': 'MojoSet *',
    'frozenset': 'MojoSet *',
}

# Scalar builtins whose result type is fixed by the builtin alone, whatever
# the arguments are. Read by `_quick_type` (resolve_shared.py) for the call's
# type, and by the module-scope class-attribute gate (module_gen.py), which
# must accept exactly the calls `_quick_type` can type from the builtin rather
# than from a guess. One table, so the two cannot disagree.
#
# `abs(x)` is NOT here: it returns its argument's own type, so it is answered
# where the argument is available. Same for every other name that needs its
# arguments. Each entry is only used when the name is not shadowed by a
# module-level def or import (`_locally_binds_name`).
#
# `isinstance()`/`all()`/`any()` always return a plain Python bool regardless
# of their arguments' types, so they are `_Bool` here. The real emission
# (_lower_builtin_isinstance/_lower_builtin_all_any) produces a C `int`, but
# `_Bool` matches every other boolean-producing case in `_quick_type` (BinaryOp
# compare/'in', CompareChain, UnaryOp 'not', BoolLiteral) and avoids joining as
# an opaque int64_t/pointer against a sibling return path of a real pointer
# type (the comprehension return-type int64_t-default bug: a comprehension
# returned from a function whose sibling return path is a pointer).
_BUILTIN_SCALAR_RET_CTYPES = {
    'float': 'double', 'int': 'int64_t', 'str': 'char *',
    'len': 'int64_t', 'ord': 'int64_t', 'chr': 'char *',
    'bool': '_Bool', 'repr': 'char *',
    'isinstance': '_Bool', 'all': '_Bool', 'any': '_Bool',
}

_SCALAR_INT_TYPES =frozenset({'int', 'char', '_Bool', 'int8_t', 'int16_t', 'int32_t', 'int64_t', 'uint8_t', 'uint16_t', 'uint32_t', 'uint64_t'})
# Structs this codegen models as an ERASED tagged word EVERYWHERE (`Optional[Int]`
# is a raw int64 slot, 0 = None; a `Pointer` is a bare pointer), so materializing
# one as a real struct would disagree with every other site that reads the word:
# `test_optional`'s `a[]` is the measured casualty (`Optional_..___getitem__`
# called with the wrong arity). ONE table with two readers — the in-TU route
# (`elab_intu._positional_bracket_ctor_args` and friends) and the `.o` route's
# annotation materializer (`emit_resolve._materialize_generic_struct_mentions`) —
# because the two routes must decline the same bases: when the 2-argument
# `Pointer[T, origin]` bracket started binding, the annotation hook materialized
# `Pointer[Bool, MutOrigin]` as a real struct in `std/memory/pointer.mojo`'s
# instance TU and the instance died on `int64_t _Bool * _t3 = _t4;`.
ERASED_WORD_STRUCTS = frozenset(('Optional', 'OptionalReg', 'Pointer',
                                 'UnsafePointer'))
# The SCALAR-erased builtin type constructors. `SIMD[dtype, N]` and
# `Scalar[dtype]` are one C scalar of the element dtype (`_DTYPE_CTYPE`),
# whatever N — the answer `_mojo_type` gives their annotation, the `SIMD`/
# `Scalar` arm of `_lcx_generic_ctor` gives their constructor, and the scalar
# method arms give their receiver. The stdlib's `struct SIMD` is therefore
# never a real struct here: EVERY dtype's instance fails gcc (`-> Self`
# resolves to `int64_t`, so `__floor__`'s `__builtin_floor` result is assigned
# to an integer — "invalid conversion in gimple call"), which is why building
# the instance is not a capability gap to fall back from but a miscompile to
# refuse (it was the std/simd.mojo dylib skip).
ERASED_SCALAR_STRUCTS = frozenset(('SIMD', 'Scalar'))
# Every base this codegen never represents as a real struct: the members of
# both erased families above. ONE table for the decision, read by the
# annotation materializer (`emit_resolve._materialize_generic_struct_mentions`
# and `_param_struct_paths`) and by the in-TU route (`elab_intu`), because the
# routes must decline the same bases — a materialized instance disagrees with
# every annotation and call site that reads the erased value. The `.o` route's
# elaboration entry (`emit_resolve._ensure_generic_struct`) refuses the scalar
# half here and leaves the word-struct family's remaining ctor-path behaviour
# alone (see there).
NEVER_MATERIALIZED_STRUCTS = ERASED_WORD_STRUCTS | ERASED_SCALAR_STRUCTS
# The FAT-POINTER structs this codegen erases to one `Span *` C type: std's
# `Span` and the stdlib's own aliases of it with the origin mutability fixed
# (`ImmSpan`/`MutSpan`, and `StringSlice`). Their fields are `_data`/`_len`
# (module_gen seeds exactly that layout) and every mention is a `Span *`, so a
# materialized instance's methods CAN take a receiver of the erased type — which
# is why this is the one family `emit_resolve._register_generic_struct` will
# register per method instead of refusing when a method name is overloaded.
# ONE table, two readers (the `_mojo_type` erasure below and the registration).
ERASED_SPAN_STRUCTS = frozenset(('Span', 'ImmSpan', 'MutSpan', 'StringSlice'))
# The plain SIGNED subset: the operand types for which `a / b` is true division
# (Float64). One definition, read by the plain tail (emit_exprs.py), the
# coroutine emitter (cpp_core.py) and the static result-type inference
# (exprtypes.py), so a yielded `n / 2` is slotted as a double, not truncated.
_SIGNED_INT_TRUE_DIV_TYPES = frozenset({'int', 'char', '_Bool', 'int8_t', 'int16_t', 'int32_t', 'int64_t'})
# The floating counterparts, next to _SCALAR_INT_TYPES and for the same
# reason: a builtin that has to branch on "is this argument numeric, and
# if so which" (abs, min, max) should not each re-spell the two sets.
# `float` is a real C float here and `double` is this compiler's default
# for a Python float, so both are in it.
_SCALAR_FLOAT_TYPES = frozenset({'float', 'double', '__fp16', '__bf16'})
_CONTAINER_KIND_TYPES = frozenset({'MojoDict *', 'MojoList *', 'MojoSet *', 'MojoBytes *'})
# The Mojo container types a module-level global is DECLARED with. Every one of
# them is stored in the `_<mod>_globals` struct as a boxed `int64_t`, which is
# the rule the bare-name global read, its `submod.GLOBAL` sibling and the
# comprehension-target shadow predicate all share. It lives HERE rather than in
# the backend's `emit_exprs.py` because those three are not all in that one
# file any more: the read's decision was extracted to
# `mojo/middle/module_shared.py::bare_global_read_plan` (so the comprehension
# lowering could ask the SAME question instead of re-deriving a weaker one), and
# a second copy of the list there would be exactly the drift this replaces.
_BOXED_CONTAINER_CTYPES = ('MojoDict *', 'MojoList *', 'MojoSet *')
_EMPTY_CONTAINER_CTOR = {'MojoDict *': 'mojo_dict_new ()', 'MojoList *': 'mojo_list_new ()', 'MojoSet *': 'mojo_set_new ()'}

def _true_div_cotype(op, lt, rt):
    """The C type of `op` on the two operand types, or None when the pair
    triggers no special rule.

    The one rule: `/` between two signed-integer operands answers
    `double` — Python's int / int is a float, never an integer. Shared by
    the estimator's two arms (`resolve_shared._quick_type`'s BinaryOp and
    `_aug_assign_value_type`) and the emitter's own gate
    (`emit_exprs._lower_binary_tail`'s `int_true_div`), so the three cannot
    drift: the estimator must answer exactly what the emitter lowers, or a
    local declared from the estimate is stored through a cast that truncates
    the emitter's real value (4.5 stored into an int64_t slot prints 4).

    Box operands are the CALLER's gate: a PythonObject word is routed to the
    runtime's boxed-word dispatch, which returns the int64 box (a truediv's
    DOUBLE BITS live in the box), so a caller that sees a box operand must
    keep the join's `int64_t` rather than take this answer (check
    `calls_shared._py_box_expr` first)."""
    if (op == '/' and lt in _SIGNED_INT_TRUE_DIV_TYPES
            and rt in _SIGNED_INT_TRUE_DIV_TYPES):
        return 'double'
    return None


def augmented_result_ctype(base_op, target_ctype, value_ctype) -> str:
    """The C type `target OP= value` binds the target to, for a `base_op`
    such as `'/'` (the augmented operator without its `=`).

    The one rule every answer to "what does an augmented assignment do to its
    target's type" goes through: `resolve_shared._aug_assign_value_type` (the
    local-type pre-pass and the module-global widening pass) and
    `module_loader`'s export scan for a `.py` global, which has no AST and
    types the same rebinding from the literal RHS it can read. True division
    answers `double` (`_true_div_cotype`); anything else is the lattice join of
    the target and the value. The caller joins the result back against the
    target, as `_phase17_apply_augmented_global_types` does."""
    td = _true_div_cotype(base_op, target_ctype, value_ctype)
    if td is not None:
        return td
    return TypeLattice.join(target_ctype, value_ctype)


def _seedable_local_ctype(t) -> bool:
    """True when `_infer_local_var_types`' answer for a local is real
    EVIDENCE and may therefore be seeded into `var_types` so a
    `return <local>` (and the local's own uses) stop falling to the
    int64_t default.

    The rule is "any POINTER-shaped answer", which is the one class that
    cannot BE the no-evidence default: `_quick_type` returns the bare
    `int64_t` default — never a pointer — for everything it cannot resolve,
    so a `*`-suffixed ctype is a resolved struct field, container, builtin
    result or `char *`. This generalises what the three call sites had each
    written out separately as a literal `== 'MojoBytes *'` (two in
    `module_gen`'s Pass 2b / `_struct_method_signatures`, one in
    `emit_funcs._gen_struct_method`), which was the COMPILE_FAIL_zipfile
    bytes-accumulator case and nothing else: the same `t = self.<field>;
    return t` shape with a `char *` or `MojoList *` field lost the type
    identically and silently, printing the pointer as a decimal address.

    Deliberately still excludes every SCALAR answer, including `double` and
    `_Bool`. Those are where `_infer_local_var_types` is most likely reading
    a genuinely ambiguous name (a parameter, an opaque receiver, a builtin
    whose result type is only a guess), and a wrong scalar declaration
    silently changes arithmetic — whereas a wrong pointer declaration was
    already the status quo for everything but bytes, so this widens nothing
    that was previously correct.

    Lives here — the shared C-type-shape module both `module_gen` and
    `emit_funcs` already import — because the two of them both need it and
    `module_gen` imports `emit_funcs` (either of those as a home would be a
    circular import)."""
    _ts = _as_str(t)
    return TypeLattice.ends_in_star(_ts)


def container_kind(ctype: str) -> str | None:
    """DESIGN.html R1's canonical predicate: 'dict'/'list'/'set'/'bytes' for
    one of this codegen's container pointer ctypes, else None (not a
    container, or an unrecognized/opaque type). This is step one of R1 (a
    single place that answers "what kind of container is this") — most of
    the ~300 sites that independently DECIDE a container's ctype from
    scratch (AST shape, call signature, method name, ...) still do not
    route through a shared decision function, because their inputs are too
    varied to unify mechanically; that migration is a separate, much larger
    follow-on. What IS centralized here and in `reify_empty_container_
    literal` below is the narrower, already-identified recurring pattern:
    treating an unprovable/mismatched EMPTY literal as if guessing one
    concrete kind were safe."""
    if ctype not in _CONTAINER_KIND_TYPES:
        return None
    return {'MojoDict *': 'dict', 'MojoList *': 'list', 'MojoSet *': 'set', 'MojoBytes *': 'bytes'}[ctype]

_SCALAR_RETURN_ANN = frozenset(('int', 'bool', 'float', 'Int', 'Bool', 'Float64'))

def _is_scalar_return_ann(ann) -> bool:
    """A `-> int` / `-> bool` / `-> float` function returns no container, so no
    returned value may give its call sites an element type."""
    return _as_str(ann) in _SCALAR_RETURN_ANN


def _is_empty_container_literal(node) -> bool:
    """True when `node` is a SYNTACTICALLY EMPTY container literal — `[]`,
    `()`, `{}`, `set()` — which carries no evidence of what it would hold.

    The same shape `reify_empty_container_literal` recognises, and for the
    same reason it needs its own test rather than reusing that one: an empty
    literal still has a STORAGE element type (`_infer_list_elem_type([])` is
    `'int64_t'`, so a local can be declared), it is just not a statement about
    the values. The consumer that needs the distinction is
    `_gen_ReturnStmt`'s publish of `_return_elem_types`, where treating that
    storage default as evidence routed a str-valued result through
    `mojo_repr_list_ints` and printed its slots as pointer decimals — see
    “A comprehension inside an `if` body loses its RESULT list's element type”.
    """
    if isinstance(node, (DictExpr, ListExpr, SetExpr, TupleExpr)):
        return not (getattr(node, 'elements', None)
                    or getattr(node, 'pairs', None))
    return False


def reify_empty_container_literal(gen, value_type: str, declared_type: str, value_node) -> str | None:
    """If `value_node` is a syntactically-EMPTY container literal (`{}`,
    `[]`, `set()`, `()`) whose default lowering (`value_type`) doesn't
    match the REAL declared/needed container kind (`declared_type`),
    return a freshly-constructed value of `declared_type` — the empty-
    literal shape carries no real evidence for ANY particular kind (an
    empty dict, list, and set are equally "nothing"), so building the
    kind the destination actually needs is always safe, unlike coercing
    (reinterpret-casting) the wrong one. Returns None when this doesn't
    apply (caller falls through to its normal coercion/cast path).

    Centralizes what were 3 independently-written copies of this same
    check (`_gen_stmt_AssignStmt` x2 in gimple_gen_stmts.py for a var-decl
    and a struct-field write, and `_lower_dict_method`'s `.get(k, default)`
    in gimple_gen_methods.py) — see commit 634852c, DESIGN.html R1/R2/R4."""
    if value_type == declared_type or declared_type not in _EMPTY_CONTAINER_CTOR:
        return None
    if not isinstance(value_node, (DictExpr, ListExpr, SetExpr, TupleExpr)):
        return None
    if getattr(value_node, 'elements', None) or getattr(value_node, 'pairs', None):
        return None
    return gen._new_val(declared_type, _EMPTY_CONTAINER_CTOR[declared_type])
_FLOAT_TYPES = {'double', 'float', '__fp16'}
# The `struct` module's module-level function surface, mapped to the C type
# each call's VALUE has. This is the SINGLE source of that answer, consulted by
# BOTH the authoritative lowering (`_lower_struct_module_call` in
# mojo/backend_gimple/emit_methods.py, which gates on these keys and returns
# these values) and the side-effect-free type ESTIMATOR (`_quick_type` in
# mojo/middle/resolve_shared.py, which writes the C prototype via
# `_collect_return_types`/`_infer_return_type`).
#
# The two MUST agree, and the reason is a value-identity bug, not a tidiness
# one: the estimator runs FIRST and its answer becomes the declared return
# type, so the body is then obliged to CONVERT its real value to whatever the
# prototype says. With no row consulted by the estimator, a function whose only
# `return` is `struct.Struct("<HH")` was declared `int64_t`, its body boxed the
# real `MojoStructFmt *` through `void *` to satisfy that prototype, and every
# consumer of the returned handle — including the `s.size` attribute read that
# emit_exprs.py routes to `mojo_struct_size` — degraded to
# `_mojo_dispatch_getattr` on an untyped value and raised AttributeError. A
# table only the lowering consulted would reopen exactly that hole the next
# time a function returns one of these calls.
#
# `calcsize` is listed even though `int64_t` is also the estimator's fallback:
# it is the lowering's real answer, and keeping it here is what lets the two
# sides be checked for agreement by construction rather than by coincidence.
_STRUCT_MODULE_FN_RETVALS = {
    'Struct': 'MojoStructFmt *',
    'calcsize': 'int64_t',
    'pack': 'MojoBytes *',
    'unpack': 'MojoList *',
    'unpack_from': 'MojoList *',
    'iter_unpack': 'MojoList *',
    'pack_into': 'int',
}
def _struct_value_codes(fmt: str | None):
    """The per-VALUE format codes of a const-foldable struct format string
    ('4h' -> ['h','h','h','h'], 'x' padding dropped, '10s' -> ['s']), or
    None if the format isn't statically known. Used to pick the right
    MojoList append (int vs double vs bytes-pointer) per argument and the
    element type of an unpack result.

    THE single implementation of the struct-format grammar. Mirrors the
    runtime's own format compiler (runtime/fire_runtime.c's
    mojo_struct_compile) code for code, so a codegen answer and a runtime
    answer cannot disagree; the runtime is the one that has to be right when
    they do, which is why its per-slot kinds are the ones recorded on the
    value (mojo_list_set_kinds) and this table is only ever used to decide
    statically.

    WHY THE BODY LIVES HERE AND NOT IN A DELEGATE. Merging integ (which
    introduced `_struct_format_codes` as the canonical name) with metal
    (which had relocated these three helpers into this module) briefly left
    TWO copies of the parser. Collapsing the duplicate by making THIS name a
    tail-call delegate to `_struct_format_codes` compiles standalone but
    breaks the whole-closure `mojoc`/`selfhost` build with

        resolve_shared.py:98: error: assignment to 'int64_t' from 'MojoList *'
        makes integer from pointer without a cast [-Wint-conversion]

    on `codes = _struct_value_codes(gen._try_const_fold_str(fmt_node))`.
    The self-hosted return-type inference reads a list LITERAL (`codes = []`
    below) as direct evidence that the result is a `MojoList *`; a function
    whose only `return` is a call to another function gives it nothing local
    to read, the local falls back to the int64_t default, and the assignment
    then mismatches. So the inference needs the `codes = []` to be in the
    function whose own return type is being decided -- which is why the
    duplicate was collapsed in THIS direction rather than the other.
    `_struct_format_codes` below delegates here, keeping both spellings
    working for their existing callers (`types.py` internally, and
    `emit_methods.py`'s shim).
    """
    if not isinstance(fmt, str):
        return None
    codes = []
    i, n = 0, len(fmt)
    if i < n and fmt[i] in '<>=!@':
        i += 1
    while i < n:
        c = fmt[i]
        if c in ' \t\n':
            i += 1
            continue
        count = None
        if c.isdigit():
            count = 0
            while i < n and fmt[i].isdigit():
                count = count * 10 + int(fmt[i]); i += 1
            if i >= n:
                return None
            c = fmt[i]
        i += 1
        if c not in 'xbBhHiIlLqQfds?c':
            return None
        if c in 'sc':
            codes.append('s')
        elif c == 'x':
            continue
        else:
            codes.extend([c] * (1 if count is None else count))
    return codes


def _struct_slot_kinds(codes):
    """Per-slot element kind for an unpack format: one of 'int'/'double'/
    'bytes' per value, in wire order.

    A `MojoList` holds ONE element ctype, which is why a format mixing ints
    and floats used to degrade wholesale to int64 slots — the float came
    back as its raw IEEE bits (`struct.unpack('<if', ...)` giving
    `1 4607182418800017408`). But the format string is a compile-time
    constant here, so each slot's real kind is statically known and only
    the CONTAINER is untyped. Recording the per-slot kinds lets every
    statically-indexed read of the result pick the right accessor for that
    slot: the subscript (emit_calls.py's MojoList branch), the `a, b = t`
    destructuring target (loops_shared._tuple_elem_value), and the
    whole-result repr (`_list_repr_fn` -> `mojo_repr_list_kinds`). It is a
    property of the VALUE, not of whether it was bound to a local; a read
    with no compile-time slot index (iteration, a computed subscript) still
    has no single right C type. That residue was closed in the RUNTIME, by
    moving the per-slot kinds onto the live `MojoList` (a side table keyed on
    its address) and boxing a read with no compile-time index — see
    `mojo_list_set_kinds` / `mojo_list_get_boxed` / `mojo_repr_boxed` in
    runtime/fire_runtime.c and `_lower_LambdaExpr`'s env-field block in
    emit_calls.py for the consumers.
    """
    out = []
    for c in codes or ():
        if c in 'fd':
            out.append('double')
        elif c == 's' or c == 'c':
            out.append('bytes')
        else:
            out.append('int')
    return out


def _struct_elem_ctype(codes):
    """Uniform MojoList element ctype for an unpack tuple, or 'int64_t'
    when the codes are mixed / unknown (the common integer-format case is
    exact; a genuinely mixed int+float format degrades to int64 slots).

    That degradation is now confined to reads with no compile-time slot
    index: `_struct_slot_kinds` carries the real per-slot kinds, and the
    subscript, the `a, b = t` destructuring target and the whole-result repr
    all consult it. See `_struct_slot_kinds` / `_struct_attr_format` in
    mojo/backend_gimple/emit_methods.py, which are where those consumers are
    written."""
    if not codes:
        return 'int64_t'
    kinds = set()
    for c in codes:
        if c in 'fd':
            kinds.add('double')
        elif c == 's':
            kinds.add('bytes')
        else:
            kinds.add('int')
    if kinds == {'double'}:
        return 'double'
    if kinds == {'bytes'}:
        return 'MojoBytes *'
    return 'int64_t'


# Python `math` name -> the C type that function returns in C, for the
# libm functions whose Python and C signatures are identical. The C symbol
# is the same name, so this table is ALSO the identity map that tells the
# backend which real symbol to call — gimple_codegen builds its
# BUILTIN_VALUE_MAP entries from these keys rather than restating the
# names, so "which C function" and "what does it return" cannot drift.
#
# `math` is not a resolvable module in this project
# (module_loader's `can_resolve_module_path('math')` is False), so these
# had no lowering at all: the name fell through `_safe_name` to a
# `mojo_<name>` stub that nothing defines, which linked only against the
# auto-stub (answering 0) and failed to link in a whole-closure build.
#
# Only functions that are genuinely 1:1 belong here. Deliberately ABSENT,
# each for a concrete reason:
#   - `round`    Python rounds half-to-EVEN and returns int for one arg;
#                C `round` rounds half-away-from-zero and returns double.
#   - `trunc`    kept (C trunc IS Python's math.trunc), but note `int()`
#                is the floor-based one — different function, different name.
#   - `degrees`/`radians`/`gcd`/`factorial`/`fsum`/`isqrt`/`dist`/`comb`/
#     `perm`/`prod`   no same-named C function; mapping them would be a lie.
#   - `frexp`/`modf`   return `double *` through an out-parameter, which
#                this single-type table cannot express.
#   - `pow` with integer arguments and `hypot` with >2 args are fine as
#     double (C promotes), so both stay.
_LIBM_FN_RETVALS = {
    'sqrt': 'double', 'exp': 'double', 'log': 'double', 'log2': 'double',
    'log10': 'double', 'sin': 'double', 'cos': 'double', 'tan': 'double',
    'asin': 'double', 'acos': 'double', 'atan': 'double', 'atan2': 'double',
    'sinh': 'double', 'cosh': 'double', 'tanh': 'double',
    'asinh': 'double', 'acosh': 'double', 'atanh': 'double',
    'pow': 'double', 'fabs': 'double', 'floor': 'double', 'ceil': 'double',
    'trunc': 'double', 'fmod': 'double', 'expm1': 'double', 'log1p': 'double',
    'cbrt': 'double', 'hypot': 'double', 'copysign': 'double',
    'erf': 'double', 'erfc': 'double', 'lgamma': 'double', 'tgamma': 'double',
    'ldexp': 'double', 'remainder': 'double', 'nextafter': 'double',
    'fma': 'double',
    # C returns int; Python returns bool, and _Bool would be the closer
    # match, but `int` is what the surrounding scalar conventions use for
    # a truth value and converts to either without a cast.
    'isnan': 'int', 'isinf': 'int', 'isfinite': 'int',
}




# ---------------------------------------------------------------------------
# Modules whose CALLS this compiler answers from the SOURCE TEXT, at compile
# time, so the runtime value of a call on the module MARKER is never observed.
# ---------------------------------------------------------------------------

# `re` is the one today: `_gmi_phase17`'s `X = re.compile("...")` scan records
# the PATTERN against `X` (`gen._regex_patterns`), and `.finditer()` /
# `.findall()` on `X` are then lowered against that recorded pattern with
# `mojo_regex_*` — the value stored in `X` is a token and is never read.
#
# This table exists because that fact is load-bearing somewhere ELSE, and the
# somewhere else used to get it wrong. `import re` binds a module MARKER: an
# `int64_t` global initialised to 0 (`_root_globals.re = 0`), because
# `module_loader.can_resolve_module_path('re')` is false — that predicate asks
# whether there is MOJO SOURCE for a module under `TEST_PATH` or `std*`, and
# the real Python stdlib is neither. So `re.compile(...)` is genuinely stubbed
# to the marker, i.e. to 0, in the generated C — and that is CORRECT, because
# nothing reads it.
#
# `_uncompiled_module_marker`'s raise (see
# commit 319ab932c (DELETED)) therefore
# has to exclude these modules: it answers “is this a marker for a module this
# compile never compiled”, which is true for `re` and irrelevant, because the
# compile-time recogniser already holds the answer. Raising there turned
# `for m in re.compile(r'[a-z]+').finditer(src)` into
# `NotImplementedError: re.compile: module 're' is not compiled into this
# binary` — on master that program prints its matches, so this is a regression
# caught by `test_silent_noop_iter.py::finditer_still_lowered`.
#
# ONE table, read by the recogniser that fills `_regex_patterns` AND by the
# predicate that decides not to raise, so “which modules are compile-time
# handled” has one answer. A second module only enters by being implemented
# here and in the recogniser together — which is the point.
_COMPILE_TIME_CALL_MODULES = frozenset({'re', 'gettext'})


def compile_time_call_module(module: str) -> bool:
    """Does this compiler answer `module.<name>(...)` from the SOURCE TEXT?

    True for `re` today — see `_COMPILE_TIME_CALL_MODULES`. A module in this
    set binds a 0 marker and every call on it is answered by a lowering that
    read the call's own arguments, so neither the marker's value nor the call's
    return value is observable. See that set's comment for the two readers
    that must agree and the regression that comes of it when they do not."""
    return module in _COMPILE_TIME_CALL_MODULES


def _decl_scan_space(c) -> bool:
    """`c` is one of the characters a regex `\\s` matches in this compiler's
    own sources (ASCII whitespace)."""
    return (c == ' ' or c == '\t' or c == '\n' or c == '\r'
            or c == '\f' or c == '\v')


def source_decl_ends(text: str, keywords: list, name: str, openers: str,
                     line_start: bool = False) -> list[int]:
    """The end offsets of `source_decl_spans`' matches (see it for the scan)."""
    ends: list[int] = []
    for sp in source_decl_spans(text, keywords, name, openers, line_start):
        ends.append(sp[1])
    return ends


def source_decl_spans(text: str, keywords: list, name: str, openers: str,
                      line_start: bool = False) -> list:
    """The `(start, end)` offsets -- `m.start()`, `m.end()` -- of every match,
    in order; the end offsets of every `<keyword>\\s+<name>\\s*<opener>` in `text`, in
    order: what `[m.end() for m in re.finditer(rf'\\b(?:kw1|kw2)\\s+
    {re.escape(name)}\\s*[<openers>]', text)]` answers (`^` instead of `\\b`,
    with MULTILINE, when `line_start`).

    THE source-text declaration scan, without a regex. The compiler asks this
    question -- "does this module's text define NAME as a generic / an
    overloaded function / a struct?" -- at a dozen routing sites, and every
    one of them spelled it as a regex built at RUN time around the name. The
    compiled compiler has no run-time regex engine (a pattern becomes program
    tables only when it is known at compile time), so in the self-hosted
    binary each of those calls was stubbed: `re.search` answered 0 and
    `re.findall` raised `module 're' is not compiled into this binary`,
    which aborted the stage2 closure compile of `emit_loops.py`. Plain
    `find`/`startswith` scanning is the same answer on both paths.

    `keywords` is a list of words (`['fn', 'def']`), `openers` the set of
    single characters that may follow (`'('`, `'[:'`)."""
    ends: list = []
    n = len(text)
    nl = len(name)
    if nl == 0:
        return ends
    pos = text.find(name)
    while pos >= 0:
        j = pos + nl
        while j < n and _decl_scan_space(text[j]):
            j += 1
        if j < n and openers.find(text[j:j + 1]) >= 0:
            k = pos - 1
            while k >= 0 and _decl_scan_space(text[k]):
                k -= 1
            if k < pos - 1:
                for kw in keywords:
                    kws = _as_str(kw)
                    start = k + 1 - len(kws)
                    if start < 0 or not text.startswith(kws, start):
                        continue
                    if line_start:
                        ok = start == 0 or text[start - 1] == '\n'
                    else:
                        ok = start == 0 or not (text[start - 1].isalnum()
                                                or text[start - 1] == '_')
                    if ok:
                        ends.append((start, j + 1))
                        break
        pos = text.find(name, pos + 1)
    return ends


def _decl_scan_word_char(c) -> bool:
    """`c` is a regex `\\w` character (ASCII letters, digits, `_`)."""
    return c.isalnum() or c == '_'


def _c_ident_char(c) -> bool:
    """`c` is an ASCII C-identifier character (`[A-Za-z0-9_]`)."""
    return (('a' <= c and c <= 'z') or ('A' <= c and c <= 'Z')
            or ('0' <= c and c <= '9') or c == '_')


def word_starts(text: str, word: str) -> list[int]:
    """The start offsets of every `\\b<word>\\b` in `text` for an identifier
    `word` -- `[m.start() for m in re.finditer(rf'\\b{re.escape(word)}\\b',
    text)]` without a run-time regex (see `source_decl_ends`)."""
    out: list[int] = []
    n = len(text)
    wl = len(word)
    if wl == 0:
        return out
    pos = text.find(word)
    while pos >= 0:
        end = pos + wl
        if ((pos == 0 or not _decl_scan_word_char(text[pos - 1]))
                and (end >= n or not _decl_scan_word_char(text[end]))):
            out.append(pos)
        pos = text.find(word, pos + 1)
    return out


def replace_word(text: str, word: str, repl: str, before_close: bool = False) -> str:
    """`re.sub(rf'\\b{re.escape(word)}\\b', repl, text)` for an identifier
    `word` and a literal `repl`, without a run-time regex. `before_close`
    adds the lookahead `(?=\\s*[,)])`: only an occurrence followed by
    optional whitespace and then `,` or `)` is replaced."""
    starts = word_starts(text, word)
    if not starts:
        return text
    n = len(text)
    wl = len(word)
    parts: list[str] = []
    last = 0
    for _st in starts:
        st = int(_st)
        if before_close:
            j = st + wl
            while j < n and _decl_scan_space(text[j]):
                j += 1
            if not (j < n and (text[j] == ',' or text[j] == ')')):
                continue
        parts.append(text[last:st])
        parts.append(repl)
        last = st + wl
    parts.append(text[last:])
    return ''.join(parts)


def drop_qualifier_words(text: str, words: list) -> str:
    """`re.sub(r'\\b(w1|w2|...)\\s+(?=\\w)', '', text)` without a run-time
    regex: each of `words` that is followed by whitespace and then a word goes,
    with that whitespace. The pattern's lookahead is beyond the compiled
    compiler's regex engine, which left the text unchanged."""
    for word in words:
        w: str = word
        n = len(text)
        parts: list[str] = []
        last = 0
        for _st in word_starts(text, w):
            st = int(_st)
            j = st + len(w)
            k = j
            while k < n and _decl_scan_space(text[k]):
                k += 1
            if k > j and k < n and (text[k] == '_' or text[k].isalnum()):
                parts.append(text[last:st])
                last = k
        parts.append(text[last:])
        text = ''.join(parts)
    return text


def name_in_import_list(names_text: str, name: str) -> bool:
    """`re.search(rf'(?:^|[\\s,(]){re.escape(name)}(?:[\\s,)]|$)', names_text)`:
    `name` appears in an import's name list as a whole entry, delimited by
    start/end, whitespace, `,` or a paren -- without a run-time regex."""
    n = len(names_text)
    nl = len(name)
    if nl == 0:
        return False
    pos = names_text.find(name)
    while pos >= 0:
        end = pos + nl
        _pre_ok = pos == 0
        if not _pre_ok:
            c = names_text[pos - 1]
            _pre_ok = _decl_scan_space(c) or c == ',' or c == '('
        _post_ok = end >= n
        if not _post_ok:
            c2 = names_text[end]
            _post_ok = _decl_scan_space(c2) or c2 == ',' or c2 == ')'
        if _pre_ok and _post_ok:
            return True
        pos = names_text.find(name, pos + 1)
    return False


def source_declares(text: str, keywords: list, name: str, openers: str) -> bool:
    """`source_decl_ends(...)` is non-empty: `re.search` of the same pattern."""
    return len(source_decl_ends(text, keywords, name, openers)) > 0


def source_declares_global(text: str, name: str) -> bool:
    """True if `text` binds `name` as a module-level DATA global at
    column 0 whose C type is decidable from the binding's own text:
    `NAME: ANN = ...` / bare `NAME: ANN` (the annotation names the
    type, struct or scalar), or `NAME = <literal>` (number, string,
    list/set/dict display, `True`/`False`/`None`, signed number).
    The column-0 line grammar is module_loader's `_ml_scalar_global`
    (`NAME[: ANN] = RHS`, a plain `=`, not `==`), spelled here as a
    whole-text scan beside `source_declares`: the link-mode import
    classifier asks this about a sibling module's source it has not
    parsed, and this module is the shared scan vocabulary both the
    interpreted and self-hosted compilers run. Routing only, so it
    over-approximates like the other decl scans (a `NAME = ...` line
    inside a triple-quoted literal counts; inlining a sibling module
    that needed no inlining is harmless, missing one is a link error).

    Deliberately excluded: an unannotated CALL (or bare-name) RHS --
    `g = _mk()`. Its value's kind is not in the text (the sibling scan
    withholds exactly these, `_ml_py_global_ctype` answering ''), and
    the factory-returned-function shape is pinned to the loud
    dispatch refusal in test_link_mode's
    `nested_def_is_not_a_module_level_fn_export`: inlining for it
    would compile the module in and change that refusal's mechanism
    without making the read work. An augmented-only binding
    (`NAME += ...`) likewise does not count: CPython refuses it as
    unbound, so a plain binding of the same name exists above it."""
    n = len(text)
    nl = len(name)
    if nl == 0:
        return False
    pos = text.find(name)
    while pos >= 0:
        if pos == 0 or text[pos - 1:pos] == '\n':
            j = pos + nl
            # The name must END the identifier (`BOX` must not match the
            # head of `BOXES = ...`).
            if j >= n or not _decl_scan_word_char(text[j]):
                while j < n and (text[j] == ' ' or text[j] == '\t'):
                    j += 1
                if j < n and text[j] == ':':
                    # Annotated decl: an annotation opens with an
                    # identifier (or a quoted forward reference); a `:`
                    # opening anything else binds nothing.
                    k = j + 1
                    while k < n and (text[k] == ' ' or text[k] == '\t'):
                        k += 1
                    if k < n and (text[k].isalpha() or text[k] == '_'
                                  or text[k] == '"' or text[k] == '['):
                        return True
                elif j < n and text[j] == '=' and (j + 1 >= n or text[j + 1] != '='):
                    # Unannotated binding: only a literal RHS decides
                    # the global's kind from the text (see docstring).
                    k = j + 1
                    while k < n and (text[k] == ' ' or text[k] == '\t'):
                        k += 1
                    if k < n:
                        c = text[k]
                        if (('0' <= c and c <= '9') or c == '"' or c == "'"
                                or c == '[' or c == '{' or c == '-' or c == '+'
                                or c == '.'):
                            return True
                        for _kw in ('True', 'False', 'None'):
                            if text.startswith(_kw, k):
                                _e = k + len(_kw)
                                if _e >= n or not _decl_scan_word_char(text[_e]):
                                    return True
        pos = text.find(name, pos + 1)
    return False


def regex_prog_for(gen, pattern: str) -> dict:
    """Compile `pattern` into `gen`'s emitted regex-program tables, reusing the
    one already built for that exact pattern text.

    THE one place a compile-time-known pattern becomes program tables, because
    three lowerings need it (`finditer`/`findall` in emit_loops, and every
    `P.<method>(...)` arm in emit_methods) and each of them open-coding the
    "already compiled? reuse : compile" step is how they came to disagree about
    WHICH tables a given pattern gets — two programs for one pattern text means
    two `static const ARRAY[]` declarations of the same shape, and the second
    one's name is a fresh `re<N>` the first lowering never heard of.

    It lives HERE, not in `emit_loops`, because that module imports
    `emit_methods` and the reverse import would be a cycle; this module is
    imported by both (as `gimple_ctypes`) and already owns the regex-compile
    dependency. `emit_loops._regex_prog_for` is a thin delegate to it.
    """
    if pattern not in gen._regex_progs:
        prog_id = f"re{len(gen._regex_progs)}"
        gen._regex_progs[pattern] = regex_compile.compile_pattern(pattern, prog_id)
    return gen._regex_progs[pattern]


_SCALAR_CTORS = {'Float32': 'float', 'Float64': 'double', 'Float16': '__fp16', 'BFloat16': '__fp16', 'Int8': 'int8_t', 'Int16': 'int16_t', 'Int32': 'int32_t', 'Int64': 'int64_t', 'UInt8': 'uint8_t', 'UInt16': 'uint16_t', 'UInt32': 'uint32_t', 'UInt64': 'uint64_t', 'Int': 'int64_t', 'UInt': 'uint64_t', 'Bool': '_Bool', 'socklen_t': 'uint32_t'}
_STR_WRAPPER_CTORS = frozenset({'StringSlice', 'StaticString'})

def _split_top_level_commas(s: str) -> list[str]:
    """Split `s` on commas that are not nested inside ([{ }]). Used to pull
    just the element-type segment out of a multi-arg bracket annotation like
    `UnsafePointer[X, SomeOrigin]` without splitting inside a nested `X` that
    itself contains a bracketed, comma-bearing type arg (e.g. `Tuple[Int, Int]`).

    This is fire_compiler.split_top_level_commas under the name this module's
    ~25 callers already use, and it is an ALIAS rather than a second copy: the
    same bracket-aware split serves a bracket annotation AND an
    unpacking-target string, and a trailing-comma 1-tuple target is only
    expressible if every reader drops the empty slot it leaves (see
    fire_compiler.py's "Unpacking-target representation" section). Two copies
    would be free to disagree about exactly that."""
    return split_top_level_commas(s)

def _class_attr_ctype(v) -> str | None:
    """C pointer type for a container-valued class-body attribute initializer
    (`MojoSet *` / `MojoDict *` / `MojoList *`), or None if the initializer
    isn't a container value. Handles both container LITERALS (set `{...}`,
    dict `{...}`, list `[...]`, tuple `(...)`) and container CONSTRUCTOR calls
    (`set(...)`, `frozenset(...)`, `dict(...)`, `list(...)`, and the runtime
    helpers) — the class-body `_X = frozenset({...})` pattern used all over
    this file for membership-test class attrs. Mirrors the container
    classification in `_collect_self_assigns` (CallExpr branch) so every site
    agrees on one answer."""
    if isinstance(v, SetExpr):
        return 'MojoSet *'
    if isinstance(v, DictExpr):
        return 'MojoDict *'
    if isinstance(v, (ListExpr, TupleExpr)):
        return 'MojoList *'
    if isinstance(v, CallExpr) and isinstance(v.func, IdentExpr):
        cn = v.func.name
        if cn in ('set', 'Set', 'frozenset', 'mojo_set_new'):
            return 'MojoSet *'
        if cn in ('dict', 'Dict', 'mojo_dict_new'):
            return 'MojoDict *'
        if cn in ('list', 'DynamicVector', 'mojo_list_new'):
            return 'MojoList *'
    if (isinstance(v, CallExpr) and isinstance(v.func, MemberExpr) and isinstance(v.func.obj, IdentExpr)
            and v.func.obj.name == 'dict' and v.func.member == 'fromkeys'):
        return 'MojoDict *'
    if isinstance(v, CallExpr) and isinstance(v.func, MemberExpr) and isinstance(v.func.obj, IdentExpr) and (v.func.obj.name == 'struct') and (v.func.member == 'Struct'):
        return 'MojoStructFmt *'
    return None


def _struct_format_codes(fmt):
    """The per-VALUE format codes of a const-foldable struct format string
    ('4h' -> ['h','h','h','h'], 'x' padding dropped, '10s' -> ['s']), or
    None if the format isn't statically known.

    A THIN DELEGATE to `_struct_value_codes` beside it, which holds the one
    implementation of the grammar. This is the spelling
    `mojo/backend_gimple/emit_methods.py`'s shim uses; kept so the merge with
    integ need not touch its call sites, and so the grammar cannot come to
    exist in two places. See `_struct_value_codes` for why the implementation
    sits there rather than here."""
    return _struct_value_codes(fmt)

def _struct_literal_format(a) -> str | None:
    """The format string a `struct.*` call's format ARGUMENT node literally
    carries, or None for anything that is not a plain non-bytes string
    literal.

    The one place the "is this format statically known" bar is defined, for
    both callers: `struct.unpack(fmt, buf)`'s first argument and
    `struct.Struct(fmt)`'s single argument are the same question with the
    same answer, so they must not each grow their own reading of what a
    literal node looks like — that is how `_returns_kinds_valued` came to
    reach for `.value` on whatever node it was handed and crash with
    `AttributeError: 'IdentExpr' object has no attribute 'value'` on
    `struct.unpack(fmt, buf)` where `fmt` is a variable (zipfile,
    shutil, tempfile, importlib/resources/*).

    A bytes literal is None on purpose: `struct.unpack(b'<if', buf)` takes
    its format as bytes, and none of the callers' callers want to reason
    about that spelling here."""
    if isinstance(a, StringLiteral):
        val = a.value
        return val if isinstance(val, str) and not a.is_bytes else None
    return None


def _struct_format_is_mixed(fmt) -> bool:
    """True when a const-foldable struct format has values of more than one
    kind, i.e. its unpack result is a heterogeneous container. The
    condition the whole per-slot-kinds mechanism exists for: a uniform
    format's answer is the same through any accessor, so a format this
    rejects costs nothing."""
    codes = _struct_format_codes(fmt)
    if not codes:
        return False
    kinds = set()
    for c in codes:
        if c in 'fd':
            kinds.add('d')
        elif c == 's':
            kinds.add('s')
        else:
            kinds.add('i')
    return len(kinds) > 1


def _struct_ctor_format(v) -> str | None:
    """The const-folded format string of a `struct.Struct('<fmt>')`
    initializer, or None for anything else.

    A `struct.Struct` handle is a runtime `MojoStructFmt *`: the format
    travels inside it, not in the C type. A codegen that can read the
    format back out of the SOURCE recovers the per-slot kinds of that
    handle's `unpack` result, which is what a mixed format's float slot
    needs to be read as a float rather than as its raw IEEE-754 bits
    (`self.F.unpack(data)` with `var F = struct.Struct('<if')` is the case
    that motivated this: a class-attribute handle has no local name for the
    codegen to have recorded the format against).

    Only a literal format is answered, which is the same
    compile-time-constant bar the module-level `struct.unpack('<if', b)`
    path already uses. A computed format yields None, and the caller then
    has no static kinds — where the runtime's own record of the unpack
    result's per-slot kinds (runtime/fire_runtime.c's
    `mojo_list_set_kinds`) is what keeps the answer right."""
    if not (isinstance(v, CallExpr) and isinstance(v.func, MemberExpr)
            and isinstance(v.func.obj, IdentExpr)
            and v.func.obj.name == 'struct' and v.func.member == 'Struct'):
        return None
    if len(v.args) != 1 or getattr(v, 'kwargs', None):
        return None
    return _struct_literal_format(v.args[0])
_FIXED_ARRAY_ANN_RE = re.compile('^\\[\\s*([A-Za-z_][A-Za-z0-9_]*)\\s*;\\s*([A-Za-z_0-9]+)\\s*\\]$')


def _is_dataclasses_module_ref(obj) -> bool:
    """True for an AST expression referencing the `dataclasses` module,
    written either bare (`dataclasses`) or through the
    `gimple_ctypes.dataclasses` alias `mojo/middle/resolve_shared.py` uses
    (`import mojo.middle.types as gimple_ctypes`). The
    `dataclasses.fields`/`is_dataclass`/`replace` interception and the
    `for f in dataclasses.fields(x)` loop tracking previously matched ONLY
    the bare-IdentExpr form, so the aliased form fell through to dynamic
    attribute access — `f.name` then raised `AttributeError('name')` and
    the compile silently bailed to an EMPTY `.ci` (repro:
    std/collections/deque.mojo, std/collections/bitset.mojo, many others)."""
    if isinstance(obj, IdentExpr):
        return obj.name == 'dataclasses'
    if isinstance(obj, MemberExpr) and isinstance(obj.obj, IdentExpr):
        return obj.member == 'dataclasses'
    return False

def _is_copy_module_ref(obj) -> bool:
    """True for an AST expression referencing the `copy` module, bare or
    through a hub alias (`gimple_ctypes.copy`) -- the same two spellings
    `_is_dataclasses_module_ref` accepts, for the same reason."""
    if isinstance(obj, IdentExpr):
        return obj.name == 'copy'
    if isinstance(obj, MemberExpr) and isinstance(obj.obj, IdentExpr):
        return obj.member == 'copy'
    return False

# name -> bracketed element text, recorded on every `_tuple_cname` call.
# The part-4 integration safety net in `module_gen.gen_module_impl` consults
# this to register a `MojoTuple_*` struct that reached the C through a path
# that computed the name here but never called `_ensure_tuple_struct`
# (trait-vtable function-pointer fields, by-value struct method params,
# in-TU monomorphized-extern returns, comptime-fn returns). The stored text
# is exactly what this function received, so `Tuple[{stored}]` reconstructs
# the annotation that produced the name (same extraction:
# `ann.split('[', 1)[1].rstrip(']').strip()`), guaranteeing the recomputed
# name matches. A name is a pure function of its element text, so the same
# name always maps to the same text across modules in a process.
_TUPLE_ANN_BY_NAME: dict = {}


def _tuple_key_hex(key: str) -> str:
    """12 hex digits of a polynomial hash of `key`. Hand-rolled, like
    `_method_overload_id`: the self-hosted compiler has no `hashlib.blake2b`,
    and named every tuple struct after the hash of nothing."""
    _h = 0
    _i = 0
    _n = len(key)
    while _i < _n:
        _ch = key[_i]
        _h = (_h * 131 + ord(_ch)) & 0xFFFFFFFFFFFF
        _i = _i + 1
    _out = ''
    _k = 0
    while _k < 12:
        _d = _h % 16
        _h = _h // 16
        if _d < 10:
            _out = chr(48 + _d) + _out
        else:
            _out = chr(87 + _d) + _out
        _k = _k + 1
    return _out


def _tuple_cname(ann: str) -> str:
    """The C name of the SYNTHESIZED by-value struct representing a
    `Tuple[...]` value (measured 2026-10-21, part 4: the `chain`/`zip`
    out-parameter wrappers' `_iterators`/`_values` tuple-of-inners fields,
    and the value tuples zip's `__next__` hands back).

    `ann` is the annotation's bracketed element text (`a, b, ...`, as the
    caller got it from `ann.split('[', 1)`). The name is derived from the
    element MENTIONS — single-spaced, top-level-comma split, order and
    count both part of the key — so the same annotation resolves to the
    same name at every site (the struct-field pass, the local-var pass,
    the method-return pass, the subscript) and two element lists that
    differ in any way get distinct structs. `module_gen._ensure_tuple_
    struct` registers the struct (one field `_0`..`_N-1` per element) in
    `struct_field_types`, which both feeds the dependency-ordered
    typedef emission and gives `_lower_subscript` the per-element ctypes."""
    elems = [' '.join(e.split()) for e in _split_top_level_commas(ann)]
    key = '|'.join(elems)
    name = 'MojoTuple_' + _tuple_key_hex(key)
    _TUPLE_ANN_BY_NAME.setdefault(name, ann)
    return name


def _body_builds_struct_tuple(body) -> bool:
    """True when a method body declares a `var <x>: Tuple[...]` local —
    the part-4 struct-tuple construction (zip's `__next__`:
    `var res: Tuple[Int, String]` ... field writes ... `return res^`).

    Every OTHER `Tuple[...]`-returning method in the measured std/iter
    wrappers builds its tuple as a RUNTIME (list-backed) tuple literal —
    the `bounds()` family (`return final_lb, final_ub`), whose value is a
    `MojoList *` (mark_as_tuple'd). Such a method CANNOT return the
    synthesized by-value struct: the return lowering would emit a
    struct-cast of a list pointer, which is invalid C (measured 2026-10-21
    part 4, gcc -fgimple on `_ListIterOwned_..._bounds`:
    `_t9 = (MojoTuple_3c5b7a34fbfa)_t5;`). Those methods keep the
    list-backed `MojoList *` return — the multi-assign unpack of their
    result already reads it that way (`(MojoList *)_t8` +
    `mojo_list_get_int`, see `_gen_stmt_MultiAssignStmt`'s tuple arm), so
    only the declared return ctype had to move.

    Consulted by BOTH the signature pass (module_gen's method loop) and
    the body-definition pass (`emit_funcs._gen_struct_method`, which
    re-derives `ret_type` from the annotation and would otherwise
    overwrite the signature pass's answer into `func_return_types`):
    decided from the parsed body, deterministic per (struct, method), so
    every reader of `func_return_types` — prototype, definition, call
    sites — agrees."""
    stack = list(body or [])
    while stack:
        n = stack.pop()
        if n is None or isinstance(n, (str, int, float, bool)):
            continue
        if isinstance(n, (list, tuple)):
            stack.extend(n)
            continue
        if isinstance(n, VarDecl):
            ann = getattr(n, 'type_ann', None)
            if isinstance(ann, str) and ann.strip().split('[', 1)[0].strip() \
                    in ('Tuple', 'tuple'):
                return True
        # `vars(n)` in a guard, NOT bare: some node classes carry no
        # `__dict__` at all (slot-based / boxed), and `vars()` raises
        # `TypeError` on them (measured 2026-10-21 part 4 integration:
        # std/sys/_amdgpu's import body crashed the whole generation
        # through this walker). `vars` still handles dict-valued nodes
        # the way the bare call did.
        try:
            _nd = vars(n)
        except TypeError:
            _nd = None
        if _nd:
            stack.extend(_nd.values())
    return False


# One dtype spelling -> scalar C type table. A `Scalar[DType.uint32]` is a
# 32-bit unsigned word, not the 64-bit word every unknown `Scalar` erased to,
# and the float entries are the same answer floats have always had. This is the
# ONE table for the mapping: `_mojo_type` / `_simd_dtype_ctype` below,
# `emit_calls._dtype_cast_ctype` / `_float_dtype_arg_ctype` and the
# `Scalar` / `SIMD` arm of `infra_infer._resolve_type` (reached as
# `GimpleGen._resolve_type`) all resolve through `_dtype_token_ctype`, so the
# annotation resolver and the constructor lowerer cannot drift apart.
_DTYPE_CTYPE = {
    'bool': '_Bool',
    'int8': 'int8_t', 'uint8': 'uint8_t',
    'int16': 'int16_t', 'uint16': 'uint16_t',
    'int32': 'int32_t', 'uint32': 'uint32_t',
    'int64': 'int64_t', 'uint64': 'uint64_t',
    'index': 'int64_t', 'uindex': 'uint64_t',
    'float16': '__fp16',
    'float32': 'float', 'float64': 'double',
    'bfloat16': '__bf16',
}

#: Every C type above is a scalar-erased dtype value: a `SIMD[dtype, N]` of
#: one is one C scalar regardless of N, so `value[i]` is the value itself (a
#: lane READ/WRITE, not pointer arithmetic). Derived from the one table so a
#: dtype added there cannot be left out of the lane arms.
_DTYPE_SCALAR_CTYPES = frozenset(_DTYPE_CTYPE.values())

# The fixed-width integer C types STRICTLY BELOW the 64-bit word: a
# `Scalar[DType.*]` of one of these is the dtype's own width, so the codegen
# casts arithmetic back to it after the operation (C integer promotion would
# widen it) and compares it directly as that type (an unsigned dtype above
# 2^31 is not compared as a negative signed value). `int64_t` is the word
# this backend uses for every untyped integer, and its operations are
# unchanged — hence the exclusion. Derived from the one table `_DTYPE_CTYPE`
# (the integer dtypes, `int64` and its `index` alias left out).
_NARROW_INT_CTYPES = frozenset(
    _DTYPE_CTYPE[d] for d in ('int8', 'uint8', 'int16', 'uint16',
                              'int32', 'uint32', 'uint64'))


def _dtype_token_ctype(tok):
    """Scalar C type for a dtype TOKEN, or None when the token names no dtype
    this resolver knows.

    One resolver for every spelling a dtype can reach these lookups in: a
    `('DType', 'float32')` TUPLE, the REPR of that tuple as a string
    (`gen._comptime_vals` stores `comptime dt = DType.float32` as
    `"('DType', 'float32')"`), a `DType.float32` / `dtype.float32` / leading-dot
    spelling, or a bare `float32` / `Float32` / `f32` / `f64`.  Reads the one
    table `_DTYPE_CTYPE`, so the annotation resolver
    (`infra_infer._resolve_type`) and the constructor lowerer
    (`emit_calls`' `SIMD`/`Scalar` arm) cannot drift apart.

    A float8 dtype the compiler has no rule for (`mojo.middle.float8_dtype`'s
    family) answers that module's private C type, not None: the annotation
    must not be erased to an integer, because that is what let a conversion
    out of the dtype and an operation with it compute silently. The refusals
    themselves are in `_safe_coerce_emit`/`_lower_binary_tail`.
    """
    if tok is None:
        return None
    if isinstance(tok, (list, tuple)) and len(tok) == 2:
        if tok[0] in ('.', 'DType', 'dtype'):
            tok = tok[1]
        else:
            return None
    s = str(tok).strip()
    if not s:
        return None
    _f8 = _float8_dtype.float8_spelling(s)
    if _f8 is not None:
        return _float8_dtype.float8_ctype(_f8)
    if s.startswith('DType.'):
        s = s[len('DType.'):]
    elif s.startswith('dtype.'):
        s = s[len('dtype.'):]
    if s.startswith('.'):
        s = s[1:]
    m = re.match(r"^\(\s*'([^']*)'\s*,\s*'([^']*)'\s*\)$", s)
    if m and m.group(1) in ('.', 'DType', 'dtype'):
        s = m.group(2)
    sl = s.lower()
    if sl == 'f32':
        sl = 'float32'
    elif sl == 'f64':
        sl = 'float64'
    return _DTYPE_CTYPE.get(sl)


def _simd_dtype_ctype(inner: str) -> str | None:
    """For a `SIMD[<dtype>, N]` or `Scalar[<dtype>]` bracket, return the
    scalar C type of `<dtype>`, or None when the spelling names no dtype this
    codegen gives its own C type (the caller keeps the conservative `int64_t`
    fallback)."""
    parts = _split_top_level_commas(inner)
    if not parts:
        return None
    return _dtype_token_ctype(parts[0].strip())


def _mlir_bracket_pieces(inner: str) -> list | None:
    """Split the argument list of a `__mlir_type[...]` bracket into
    `('lit', text)` pieces (a backtick-quoted MLIR fragment) and
    `('expr', text)` pieces (a Mojo expression interpolated between them).
    None when the list is malformed."""
    out = []
    i, n = 0, len(inner)
    while i < n:
        c = inner[i]
        if c in ' \t\n,':
            i += 1
            continue
        if c == '`':
            j = inner.find('`', i + 1)
            if j < 0:
                return None
            out.append(('lit', inner[i + 1:j]))
            i = j + 1
            continue
        j, depth = i, 0
        while j < n:
            ch = inner[j]
            if ch in '([{':
                depth += 1
            elif ch in ')]}':
                depth -= 1
            elif ch == ',' and depth == 0:
                break
            j += 1
        out.append(('expr', inner[i:j].strip()))
        i = j
    return out


def _mlir_bracket_type_ctype(ann: str) -> str | None:
    """The C type of a `__mlir_type[`...`]` bracket spelling — the form a
    stdlib struct alias takes when it names an MLIR type from Mojo values:

        comptime _mlir_type = __mlir_type[`!kgen.simd<`, Self.length._mlir_value,
                                          `, `, Self.dtype._mlir_value, `>`]

    `resolve_struct_aliases` folds a TYPE alias by substituting the instance's
    type arguments into its text, so the field's annotation keeps this bracket
    spelling and not the dotted `__mlir_type.<name>` form `_mojo_type` already
    maps. Without this, the bracket spelling fell through to the `int64_t`
    default and every float-returning intrinsic on the value (`__floor__`,
    `__ceil__`, `__round__`) was typed as an integer (gcc: "invalid conversion
    in gimple call").

    A `!kgen.simd<N, D>` is scalar-erased exactly as `SIMD[D, N]` is (one C
    scalar whatever N), so its C type is the scalar C type of the element
    dtype D. Returns None for any other MLIR spelling, or a dtype with no C
    type here (the caller keeps its conservative fallback).
    """
    body = ann.strip()
    if not (body.startswith('__mlir_type[') and body.endswith(']')):
        return None
    pieces = _mlir_bracket_pieces(body[len('__mlir_type['):-1])
    if pieces is None:
        return None
    spelling = ''.join(v if k == 'lit' else '{}' for k, v in pieces)
    exprs = [v for k, v in pieces if k == 'expr']
    if spelling != '!kgen.simd<{}, {}>' or len(exprs) != 2:
        return None
    dtype = exprs[1]
    if dtype.endswith('._mlir_value'):
        dtype = dtype[:-len('._mlir_value')]
    return _dtype_token_ctype(dtype)


# `Optional[T]` of a value scalar `T` is a pointer to a one-word cell holding
# the value, 0 for None: the bare word of `T` cannot tell `Some(0)` from None.
# Every other `Optional[T]` is the word of `T` (a pointer payload's NULL is
# already None). The C type carries the payload type, so each conversion into a
# slot of this type can box and each read can load.
OPT_BOX_PREFIX = 'MojoOpt_'


def opt_box_ctype_of(payload: str) -> str:
    """The boxed-Optional C type for `Optional[payload]`, or '' when the
    payload is not a value scalar."""
    ct = _SCALAR_CTORS.get(payload, '')
    if payload == 'Byte':
        ct = 'uint8_t'
    if not ct and (payload.startswith('Scalar[') or payload.startswith('SIMD[')):
        ct = _mojo_type(payload)
        if ct not in _SCALAR_CTORS.values():
            return ''
    if not ct:
        return ''
    return OPT_BOX_PREFIX + ct + ' *'


def opt_box_ctype_of_dict(ann: str) -> str:
    """The boxed C type `Dict[K, V].get` answers for the annotation or
    constructor spelling `ann`, or '' when `V` is not a value scalar."""
    ann = ann.strip()
    if not (ann.startswith('Dict[') and ann.endswith(']')):
        return ''
    parts = _split_top_level_commas(ann[5:-1])
    return opt_box_ctype_of(parts[1].strip()) if len(parts) == 2 else ''


def is_opt_box(ctype: str) -> bool:
    """A boxed `Optional` itself; a pointer to such a slot is not one."""
    return (isinstance(ctype, str) and ctype.startswith(OPT_BOX_PREFIX)
            and ctype.find('*') == len(ctype) - 1)


def opt_box_payload(ctype: str) -> str:
    """The payload C type of a boxed-Optional C type."""
    return ctype[len(OPT_BOX_PREFIX):-2]


def opt_box_kind(ctype: str) -> int:
    """The `mojo_opt_str` / `mojo_opt_eq` payload letter of a boxed Optional."""
    payload = opt_box_payload(ctype)
    if TypeLattice.is_c_float(payload):
        return ord('f')
    if TypeLattice.is_double(payload) or TypeLattice.is_fp16(payload):
        return ord('d')
    if TypeLattice.is_bool(payload):
        return ord('b')
    if payload.startswith('u'):
        return ord('u')
    return ord('i')


def _mojo_type(ann: str | type | None) -> str:
    if not ann:
        return 'int64_t'
    if isinstance(ann, type):
        ann = ann.__name__
    if isinstance(ann, str) and ann.startswith('__mlir_type.'):
        c = mlir.type_to_c(ann[len('__mlir_type.'):])
        if c is not None:
            return c
    if isinstance(ann, str) and ann.startswith('__mlir_type['):
        c = _mlir_bracket_type_ctype(ann)
        if c is not None:
            return c
    if ' | ' in ann:
        parts = [p.strip() for p in ann.split(' | ')]
        non_none = [p for p in parts if p != 'None']
        if non_none:
            # `str | tuple` holds either a C string or a container: no one
            # pointer type describes both, and declared `char *` a tuple's
            # `v[0]` read one character. The boxed word does.
            bases = [p.split('[', 1)[0].strip() for p in non_none]
            if 'str' in bases:
                for base in bases:
                    if base in ('tuple', 'list', 'dict', 'set'):
                        return 'int64_t'
            first = _mojo_type(non_none[0])
            return first
        return 'int64_t'
    if isinstance(ann, str) and ann.endswith('()') and ('[' not in ann):
        base = ann[:-2].strip()
        if base in ('list', 'List', 'DynamicVector', 'Array'):
            return 'MojoList *'
        if base in ('dict', 'Dict'):
            return 'MojoDict *'
        if base in ('set', 'Set'):
            return 'MojoSet *'
    if isinstance(ann, str):
        _m = _FIXED_ARRAY_ANN_RE.match(ann.strip())
        if _m:
            return 'MojoList *'
    if '[' in ann:
        base, rest = ann.split('[', 1)
        inner = rest.rstrip(']').strip()
        if base == 'Scalar':
            # `Scalar[X]` is a scalar of dtype X: the same C type the annotation resolver
            # gives it, so a pointer to it and a parameter of it agree.
            _sdt = _dtype_token_ctype(_split_top_level_commas(inner)[0].strip())
            if _sdt is not None:
                return _sdt
        if base in ('UnsafePointer', 'OwnedPointer', 'ArcPointer', 'Pointer'):
            elem = _mojo_type(_split_top_level_commas(inner)[0].strip())
            return f'{elem} *'
        if base in ('List', 'list', 'InlineArray', 'Array', 'FixedSizeArray'):
            # `List[T]`/`list[T]`, `InlineArray[T, N]`, `Array[T, N]` and
            # `FixedSizeArray[T, N]` — Mojo's fixed-size arrays — are LISTs
            # at this representation level: one `MojoList *` with an element
            # type, no separate fixed-size struct. `FixedSizeArray` used to be
            # missing here, so its annotation erased to `int64_t` and a
            # parameter declared `int64_t a` (then cast to `MojoList *` at
            # the call).
            return 'MojoList *'
        if base in ('Dict', 'dict'):
            return 'MojoDict *'
        if base in ('Set', 'set'):
            return 'MojoSet *'
        if base in ('Tuple', 'tuple'):
            # `Tuple[a, b, ...]` — the SYNTHESIZED by-value struct, one
            # field per element (`_tuple_cname` + module_gen's
            # `_ensure_tuple_struct`, measured 2026-10-21 part 4: the
            # chain/zip out-parameter wrappers). Pre-subpath this branch
            # did not exist and the annotation erased to `int64_t` — the
            # wrapper's `_iterators` field read back garbage.
            #
            # EXCEPT when an element names a GENERIC type parameter
            # (`Tuple[Self.T, Self.T]`): at every instantiation of the
            # generic the value is a RUNTIME word (a MojoList * tuple
            # box), and no single synthesized struct can be its type —
            # the pre-part-4 erasure to `int64_t` was the honest shape.
            # Measured 2026-10-21 part 4 integration: interval's
            # `insert(mut self, interval: Tuple[Self.T, Self.T], ...)`
            # refined the param to `MojoTuple_9ff8579fc1d0` while the
            # definition's body consumes the word — the callsite cast a
            # constructor slot to the struct and gcc rejected the TU
            # (`unknown type name 'MojoTuple_9ff8579fc1d0'`).
            if 'Self.' not in inner:
                return _tuple_cname(inner)
            return 'int64_t'
        # `ImmSpan` / `MutSpan` are the stdlib's aliases of `Span` with the
        # origin mutability fixed (std/collections/span.mojo); left out, a
        # parameter `digits: ImmSpan[Byte, _]` was an untyped word and
        # `for b in digits` lowered to a runtime dict walk.
        if base in ERASED_SPAN_STRUCTS:
            return 'Span *'
        if base == 'Optional':
            _payload = _split_top_level_commas(inner)[0].strip()
            _box = opt_box_ctype_of(_payload)
            if _box:
                return _box
            return _mojo_type(_payload)
        if base == 'SIMD':
            # `SIMD[<dtype>, N]` (any N) is scalar-erased to the C type of the
            # dtype. Integer and unresolvable dtypes fall through to the
            # `int64_t` box only when the dtype spelling is unknown; a known
            # one is a scalar whatever its width (a SIMD value is one C scalar
            # in this representation). `Scalar[...]` resolves above.
            #
            # The lane count is validated here as well as at the constructor
            # (`emit_calls._lower_call`): an ANNOTATION is the other spelling
            # that builds a `SIMD[dtype, width]` type, so `var x:
            # SIMD[DType.float32, 3]` must be rejected even when no
            # constructor call is lowered. A symbolic width is not decided.
            _parts = _split_top_level_commas(inner)
            if len(_parts) >= 2:
                _w = _simd_width.concrete_width(_parts[1])
                if _w is not None:
                    _simd_width.reject_invalid_width(_w, _parts[0])
            dt = _simd_dtype_ctype(inner)
            if dt is not None:
                return dt
        if base in ('Literal', 'typing.Literal'):
            # `Literal["a", "b"]` (typing.Literal over string literals):
            # the value IS one of the spelled-out constants, so the slot
            # holds a str exactly as a plain `str` annotation would.
            # Measured (CPython Tools/cases_generator/parsing.py, `kind:
            # Literal["inst", "op"]` on the InstHeader/InstDef dataclasses):
            # the annotation fell through to the `ann = base` tail and
            # `_TYPE_MAP`'s int64_t default, so the struct declared
            # `int64_t kind` while the constructor stored the token-text
            # pointer and every read compared the boxed word against a
            # string. All string-literal elements -> the str type; any
            # other element keeps the old int64_t fallback (early return
            # either way: `Literal` is in no other branch's table).
            _lit_elems = []
            for _le in _split_top_level_commas(inner):
                _le = _le.strip()
                if _le:
                    _lit_elems.append(_le)
            if _lit_elems:
                _all_str = True
                for _le in _lit_elems:
                    if (len(_le) < 2 or _le[0] != _le[-1]
                            or (_le[0] != '"' and _le[0] != "'")):
                        _all_str = False
                        break
                if _all_str:
                    return 'char *'
            return 'int64_t'
        ann = base
    if isinstance(ann, str) and len(ann) > 1 and (ann[0] == '*') and (ann[1] != '*'):
        inner = ann[1:].strip()
        if inner in _TYPE_MAP:
            return f'{_TYPE_MAP[inner]} *'
    # A float8 dtype the compiler has no conversion/arithmetic rule for is a
    # real scalar type for the resolver (see mojo.middle.float8_dtype); it
    # lowers to that module's private C type rather than the int64_t default,
    # so the annotation is not silently erased to an integer.
    _f8 = _float8_dtype.float8_ctype(ann)
    if _f8 is not None:
        return _f8
    t = _TYPE_MAP.get(ann)
    return t if t is not None else 'int64_t'

# The string-wrapper annotations whose BARE spelling is a real C string
# parameter. Bracketed forms (`StringSlice[_]`, `Span[...]`) are NOT in this
# set: those are the fat-pointer `Span *` (see _mojo_type's Span branch).
_BARE_STRING_PARAM_ANNS = frozenset(
    {'StaticString', 'StringLiteral', 'StringRef', 'StringSlice'})


def is_bare_string_param_annotation(ann) -> bool:
    """True for the BARE compile-time string annotations (`StringSlice`, not
    `StringSlice[_]`), whose parameter C type is a real `char *` — see
    `param_annotation_ctype`."""
    return isinstance(ann, str) and ann in _BARE_STRING_PARAM_ANNS


def param_annotation_ctype(ann) -> str:
    """The C type a PARAMETER annotated `ann` has, from the annotation alone.

    This is the stateless half of the parameter rule `funcs_shared.
    _param_ctype` applies, stated ONCE so the export scanners (module_loader's
    text scan and reflect.py's signature emitter) cannot drift from it:
    a bare compile-time string type is a NUL-terminated `char *` (the general
    resolver boxes it as an opaque int64_t handle), everything else is
    `_mojo_type`'s answer.

    It exists because those two scanners used to box `StringSlice` (bare AND
    bracketed) to `int64_t *` so an extern could name it without a `Span`
    typedef. Every generated translation unit now carries
    `typedef struct Span Span;` in its prelude, and the box was silently a
    DIFFERENT C type from the one the defining module emitted — so the
    importer hashed a different `overload_suffix_for` and called a
    `_std_*_<hex>` symbol that does not exist (the stdlib-dylib
    undefined-reference red). Returns a parameter type only: a `StringSlice`
    RETURN is still `_mojo_type`'s boxed int64_t, exactly as the codegen's
    return-type path resolves it.

    Callers that have a GimpleGen must still use `_param_ctype` — it also
    applies inferred types, literal defaults and parameter convs; this is the
    annotation rule for the scanners, which have no gen."""
    if isinstance(ann, str) and ann in _BARE_STRING_PARAM_ANNS:
        return 'char *'
    return _mojo_type(ann)

def _result_type(t1: str, t2: str) -> str:
    return TypeLattice.join(t1, t2)
_PTR_OUT_PARAM_SCALAR_ELEMS = frozenset({'int8_t', 'uint8_t', 'int16_t', 'uint16_t', 'int32_t', 'uint32_t', 'int64_t', 'uint64_t', 'int', 'unsigned', 'long', 'size_t', 'float', 'double', '_Bool'})


# The Python spellings of the scalar annotations. `_TYPE_MAP` carries the
# Mojo spellings (`Int`, `Float64`, `Bool`) and also `float`/`bool`, but NOT
# lowercase `int` (only `Int`): `int` reaches `int64_t` through `_mojo_type`'s
# fallback, which is also the answer for a user type, so the map alone cannot
# prove it scalar. Naming the Python vocabulary here makes
# `is_scalar_annotation` the one answer for both spellings, so callers ask it
# instead of re-spelling a type tuple at each site
# (`test_type_string_ratchet.py` counts those).
_PY_SCALAR_ANNOTATIONS = frozenset({'int', 'float', 'bool'})


# The annotation of a slot that holds an int at one time and a float at another. Its C type
# is the word: an int is itself and a float is its 'd' box, so each prints as what it is.
# `cross_module.type_module` writes it into the slots the exact solve proves to be one.
NUMBER_UNION_ANN = 'int | float'


def is_number_union(ann: object) -> bool:
    """Is the annotation `ann` a union of `int` and `float` and nothing else?"""
    return _number_union_members(ann) == 'if'


def is_boxed_number_ann(ann: object) -> bool:
    """Is `ann` a union that a C `double` cannot hold: `float` beside `int`, `None` or both?"""
    m: str = _number_union_members(ann)
    return 'f' in m and m != 'f'


_ANN_INT = 'int'
_ANN_FLOAT = 'float'

def _number_union_members(ann: object) -> str:
    """The members of the union annotation `ann`, of 'i' int, 'f' float and 'n' None, in that
    order; '' when it is no union or has another member."""
    if not isinstance(ann, str):
        return ''
    text: str = _as_str(ann).strip()
    if text.startswith('typing.'):
        text = text[7:]
    if text.startswith('Union[') and text.endswith(']'):
        text = text[6:-1].replace(',', '|')
    elif text.startswith('Optional[') and text.endswith(']'):
        text = text[9:-1] + '|None'
    if '|' not in text:
        return ''
    has_int = False
    has_float = False
    has_none = False
    for part in text.split('|'):
        p: str = part.strip()
        if p == _ANN_INT:
            has_int = True
        elif p == _ANN_FLOAT:
            has_float = True
        elif p == 'None':
            has_none = True
        else:
            return ''
    return ('i' if has_int else '') + ('f' if has_float else '') + ('n' if has_none else '')


def is_scalar_annotation(ann: str) -> bool:
    """True when the annotation text `ann` is a plain scalar annotation: a
    Python scalar spelling (`_PY_SCALAR_ANNOTATIONS`), or a spelling that
    resolves (through `_TYPE_MAP`) to a plain scalar C type
    (`_PTR_OUT_PARAM_SCALAR_ELEMS` or `char`). A function,
    because other modules read these two module globals across the import
    cycle, where the self-hosted binary sees NULL (see `type_map_has`)."""
    if ann in _PY_SCALAR_ANNOTATIONS:
        return True
    if ann not in _TYPE_MAP:
        return False
    _ct = _as_str(_TYPE_MAP[ann])
    return _ct in _PTR_OUT_PARAM_SCALAR_ELEMS or TypeLattice.is_char(_ct)

def _elem_type(ptr_type: str) -> str:
    """Strip one level of pointer to get element type.

    Drops the trailing `*` and the spaces before it, not a fixed `[:-2]`:
    with `ends_in_star` accepting the canonical `char **`/`char*` spellings,
    `[:-2]` would leave `char ` (or eat a real character of `char*`)."""
    if TypeLattice.ends_in_star(ptr_type):
        return ptr_type[:-1].rstrip()
    if '*' in ptr_type:
        return ptr_type.replace('*', '').strip()
    return 'int64_t'
_STR_RETURNING_METHODS = {'replace', 'strip', 'lstrip', 'rstrip', 'lower', 'upper', 'format', 'zfill', 'capitalize', 'title', 'join', 'swapcase', 'expandtabs', 'casefold', 'center', 'ljust', 'rjust', 'removeprefix', 'removesuffix'}
_LIST_RETURNING_METHODS = {'split', 'rsplit', 'splitlines'}
_C_ID_MAP = {'char *': 'charptr', 'void *': 'voidptr', '_Bool': 'bool'}

def _c_id(ctype: str) -> str:
    """Convert a C type to a valid identifier suffix (for helper function names)."""
    return _C_ID_MAP.get(ctype, ctype.replace(' ', '_').replace('*', 'ptr'))
_FNPTR_CTYPE_RE = re.compile('^(.*)\\(\\*\\)\\((.*)\\)$')

def _c_var_decl(ctype: str, name: str) -> str:
    """A variable declaration for `ctype name` (no trailing `;`) — almost
    always just `f"{ctype} {name}"`, EXCEPT a function-pointer ctype (e.g.
    `'void (*)(int64_t)'`, this file's own spelling for the resume_fn/
    destroy_fn parameters of runtime/fire_async_runtime.h's
    AsyncRT_DeviceContext_enqueueHostFunction(Range) stubs — see
    _LIBC_SIGS' entries for those two names), whose C declarator syntax
    embeds the variable NAME INSIDE the parentheses (`void (*name)
    (int64_t)`), not after the whole type spelling like every other C
    type. Every declaration site in this file (_new_temp, the one central
    spot every GIMPLE temp's declaration text is built) used to do the
    naive `f"{ctype} {name}"` unconditionally, which is syntactically
    invalid for a function-pointer ctype and corrupted GCC's parse of the
    rest of the file (a real, hand-verified bug, not a hypothetical one —
    found wiring up device_context.mojo's `_coro_resume_fn`/
    `_coro_destroy_fn` values through to this exact call site)."""
    m = _FNPTR_CTYPE_RE.match(ctype)
    if m:
        ret, params = (m.group(1).rstrip(), m.group(2))
        return f'{ret} (*{name})({params})'
    return f'{ctype} {name}'

def _printf_fmt(ctype: str) -> str:
    return TypeLattice.printf_fmt(ctype)

def _strip_mojo_param_modifiers(pname: str) -> str:
    """Strip Mojo parameter modifiers (inout, borrowed, owned, etc.) from parameter name.

    These modifiers are not valid in C and must be removed for code generation.
    Examples: 'inout self' → 'self', 'borrowed x' → 'x', 'owned data' → 'data'
    """
    modifiers = ('inout', 'borrowed', 'owned', 'borrow', 'out', 'mut', 'ref', 'read', 'copy')
    for mod in modifiers:
        if pname.startswith(mod + ' '):
            return pname[len(mod) + 1:].strip()
    return pname
_type_walk_cache: dict[int, str] = {}

def _walk_type_expr(node) -> str:
    """Recursively serialize an AST type expression to a canonical string.

    NOTE: intentionally NO `id(node)`-keyed memo cache. An earlier version
    cached results by `id(node)`, which is address-dependent: on the
    self-hosted path a freed node's address can be reused by a different
    node, so the cache returned the WRONG type string and two distinct
    method overloads hashed to the same/different suffix non-reproducibly
    (e.g. `NoneType___init___3cbddd` reference vs `_be49df` self-hosted for
    the same `Self._mlir_type` param, while the single-param overload
    matched). `_walk_type_expr` is tiny and only called during overload-id
    computation, so the cache bought little.
    """
    if node is None:
        return 'any'
    if isinstance(node, str):
        return node
    if isinstance(node, IdentExpr):
        result = node.name
    elif isinstance(node, SubscriptExpr):
        base = _walk_type_expr(node.obj)
        idx = node.index
        if isinstance(idx, TupleExpr):
            inner = ','.join((_walk_type_expr(e) for e in idx.elements))
        else:
            inner = _walk_type_expr(idx)
        result = f'{base}[{inner}]'
    elif isinstance(node, MemberExpr):
        result = f'{_walk_type_expr(node.obj)}.{node.member}'
    elif isinstance(node, TupleExpr):
        result = '(' + ','.join((_walk_type_expr(e) for e in node.elements)) + ')'
    elif isinstance(node, (IntLiteral, FloatLiteral)):
        result = str(node.value)
    elif isinstance(node, StringLiteral):
        result = f'"{node.value}"'
    else:
        # `FunctionDef.params` stores each type annotation as a PLAIN STRING
        # (not a parsed node) for the overwhelmingly common case. The
        # leading `isinstance(node, str)` above is unreliable self-hosted —
        # a `char *` argument frequently does NOT match the `str` runtime
        # tag — so a string annotation reached here and the old
        # `type(node).__name__` fallback produced the literal string
        # `'<type>'`. That made overload ids diverge
        # (`NoneType___init___be49df` vs the reference `_3cbddd`, sig
        # `self:any,value:<type>` vs `self:any,value:Self._mlir_type`).
        # `_as_str` re-views the value as a `char *`; for the (rare)
        # non-string fallback it is at worst the previous behaviour.
        result = _as_str(node)
    return result

def _param_sig_str(params: tuple) -> str:
    """Produce a canonical signature string from a (pname, ptype) tuple of params."""
    parts = []
    for pname, ptype in params:
        bare = pname.lstrip('*') if pname else ''
        type_str = _walk_type_expr(ptype)
        parts.append(f'{bare}:{type_str}')
    return ','.join(parts)
_overload_hash_registry: dict[str, str] = {}

def _method_overload_id(param_types: tuple, struct_name: str='', method_name: str='') -> str:
    """Generate a short stable hash ID for a method overload from its param types.

    Walks each param's type expression recursively, hashes the canonical
    string, and returns the first 6 hex digits as the suffix.
    Also registers the mapping in _overload_hash_registry for demangling.

    The hash is a hand-rolled polynomial over the signature's bytes, NOT
    `hashlib.md5` — the compiled/self-hosted backend has no md5 (it stubs),
    so EVERY overload of a name got the SAME suffix once `mojoc` ran its own
    codegen: `CStringSlice___init___cbf29c`, `_cbf29c_2`, `_cbf29c_3` where
    the reference emits distinct `_d264de`/`_76edc3`/`_10ada0`. Same shape
    and rationale as `emit_funcs.overload_suffix_for` (which already made
    this switch for free functions); both sides now agree because both use
    this function.
    """
    sig = _param_sig_str(param_types)
    _h = 0
    _i = 0
    _n = len(sig)
    while _i < _n:
        _ch = sig[_i]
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
    full = f'{struct_name}.{method_name}({sig})' if struct_name else sig
    _overload_hash_registry[_out] = full
    return f'_{_out}'

def _crc32_str(s: str) -> int:
    """Pure-Python CRC-32 (IEEE 802.3, reflected, poly 0xEDB88320) over a
    string's bytes — IDENTICAL to `zlib.crc32(s.encode())`.

    `zlib.crc32` is not available in the compiled/self-hosted backend (it
    stubs), so `_exc_type_id` returned 1 for EVERY exception class, emitting
    `mojo_exc_type_set (1)` where the reference emits the real crc32
    (`... (471634805)`; repro: std/test/builtin/test_issue_1004). The runtime
    HARDCODES crc32 tags for the builtin exceptions
    (runtime/fire_runtime.c), so the ids must stay real crc32 values — this
    reproduces them exactly on both paths. `ord()`/`& 0xFF` and the
    `while`-free inner 8-bit fold are all shapes the compiled backend already
    lowers (see overload_suffix_for / _method_overload_id)."""
    _crc = 0xFFFFFFFF
    for _ch in s:
        _b = ord(_ch) & 0xFF
        _crc = _crc ^ _b
        _bit = 0
        while _bit < 8:
            if _crc & 1:
                _crc = (_crc >> 1) ^ 0xEDB88320
            else:
                _crc = _crc >> 1
            _bit = _bit + 1
    return _crc ^ 0xFFFFFFFF

def demangle_overload(c_name: str) -> str:
    """Demangle a C function name with an overload hash suffix back to Mojo form.

    E.g. 'Bool___init___76baef' → 'Bool.__init__(self:any)'
    Returns the original c_name unchanged if no match is found.
    """
    import re as _re
    m = _re.search('___([0-9a-f]{6})$', c_name)
    if not m:
        return c_name
    h = m.group(1)
    sig = _overload_hash_registry.get(h)
    if not sig:
        return c_name
    base = c_name[:-7]
    return f'{base} ({sig})'
_BIN_OPS = _GD_BIN_OPS
_CMP_OPS = _GD_CMP_OPS
_TYPE_SIGNED = _GD_SIGNED
_TYPE_UNSIGNED = _GD_UNSIGNED
_TYPE_FLOAT = _GD_FLOAT
_COMMON_METHOD_NAMES = frozenset({'write_to', 'write_text', 'write', 'format', 'copy', 'fdopen', '__contains__', '__str__', '__repr__', '__len__', '__iter__', '__next__', '__eq__', '__ne__', '__lt__', '__le__', '__gt__', '__ge__', '__bool__', '__init__', '__copyinit__', '__moveinit__', '__del__', '__hash__', '__getitem__', '__setitem__', '__add__', '__sub__', '__mul__', '__call__'})
_C_KEYWORDS = frozenset({'auto', 'break', 'case', 'char', 'const', 'continue', 'default', 'do', 'double', 'else', 'enum', 'extern', 'float', 'for', 'goto', 'if', 'inline', 'int', 'long', 'register', 'restrict', 'return', 'short', 'signed', 'sizeof', 'static', 'struct', 'switch', 'typedef', 'union', 'unsigned', 'void', 'volatile', 'while', '_Bool', '_Complex', '_Imaginary', '_Alignas', '_Alignof', '_Atomic', '_Generic', '_Noreturn', '_Static_assert', '_Thread_local', 'nullptr', 'constexpr', 'thread_local', 'static_assert', 'typeof_unqual'})
_CPP_KEYWORD_FIELDS = frozenset({'operator', 'new', 'delete', 'class', 'template', 'typename', 'namespace', 'public', 'private', 'protected', 'virtual', 'this', 'try', 'catch', 'throw', 'const', 'true', 'false', 'and', 'or', 'not', 'xor', 'bool', 'compl', 'nullptr'})
_C_PARAM_EXTRA_KEYWORDS = frozenset({'asm', '__asm__', 'typeof', '__typeof__'})
_C_MACRO_NAMES = frozenset({'true', 'false', 'NULL', 'EOF', 'SEEK_SET', 'SEEK_CUR', 'SEEK_END', 'TMP_MAX', 'FILENAME_MAX', 'FOPEN_MAX', 'BUFSIZ', 'L_tmpnam', 'L_ctermid', 'stdin', 'stdout', 'stderr'})
_PSEUDO_DUNDER_ATTRS = frozenset({'__class__', '__dict__', '__module__', '__name__', '__qualname__', '__doc__', '__bases__', '__base__', '__mro__', '__annotations__', '__slots__', '__weakref__', '__flags__', '__basicsize__', '__dictoffset__'})


# Module attributes that have a real, CONTAINER or string C representation
# (as opposed to the scalar `int64_t` the generic dynamic-getattr dispatch
# reports for an attribute read on an unresolved module marker).
#
# Why this table exists at all, and why it is keyed here rather than left
# implicit in the two consumers: `_quick_type` (a static estimate consumed
# by return-type inference, call-site typing, and the `and`/`or` type
# join) and `_lower_MemberExpr` (the actual lowering) MUST agree about an
# expression's C type. When they disagree the result is not a clean error
# but a coercion of a real pointer through a scalar slot -- same bit
# pattern, no crash, silently wrong. Each has grown its own ad-hoc cases
# (see `_lower_MemberExpr`'s `sys.argv`, `os.sep`, `signal.SIGTERM` arms);
# an entry belongs HERE whenever the case is a plain "this attribute is
# this ctype" fact that both need, so neither restates it.
#
# Keys are `(module_name, member)`. Add an entry only when BOTH the type
# AND the emitted expression are settled; a case needing its own emit logic
# (a list built element-by-element, a call, a computed constant) stays in
# `_lower_MemberExpr` and must be given a matching `_quick_type` arm.
_MODULE_ATTR_CTYPES: dict = {
    # `os.environ` as a whole mapping. Lowered to a runtime call
    # (`mojo_environ_dict()`, a process-wide singleton) -- see
    # `_lower_MemberExpr`'s own comment for why this is NOT an
    # `ast_rewriter` rule. The per-key idioms are rewritten away before
    # either consumer sees them.
    ('os', 'environ'): 'MojoDict *',
}


def _module_attr_ctype(module_name, member) -> str:
    """The agreed C type of a modelled module attribute, or `''`."""
    if not module_name or not member:
        return ''
    return _MODULE_ATTR_CTYPES.get((module_name, member), '')

def cattr_cell_field(attr: str) -> str:
    """Name of the hidden instance field that holds an instance's OWN cell for
    the function-scoped class attribute `attr` (see module_gen's cell
    registration and emit_methods' `_cattr_instance_read`). One name, used by
    the registrar, the allocator seed and the read site, so they cannot drift.
    """
    return '_clscell_' + attr


def cattr_unwind_push(gname: str) -> str:
    """Name of the untagged C accessor that pushes `gname`'s class-attribute
    unwind record (see module_gen's cell declaration and
    emit_methods._cattr_restore_begin). One name, used by the emitter of the
    accessor and its call site, so they cannot drift.

    The accessor exists because the record's slot is the ADDRESS of the cell
    global, and `-fgimple` rejects `&<variable>` inside a `__GIMPLE`-tagged
    body — which every struct method is. The accessor's own body is plain C,
    so it can take the address there; the tagged body only calls it.
    """
    return '_cattr_unwind_push_' + gname


def _safe_field(name: str) -> str:
    """Sanitize struct field and parameter names that are C keywords or
    platform-macro names (see _C_MACRO_NAMES's `stdin`/`stdout`/`stderr`
    entries — a field named identically to a Darwin <stdio.h> object-like
    macro gets silently text-substituted before GCC/G++ parses it, exactly
    the same failure mode _c_field_name already guards for module globals
    and gimple_gen_infra.py's local-variable declarator already guards for
    locals; this is that same chokepoint for struct fields/parameters).
    Also covers C++-ONLY keywords (_CPP_KEYWORD_FIELDS): a field named
    `delete` (real: Lib/tempfile.py's `_TemporaryFileCloser.delete`) is a
    valid C identifier, so the .ci side compiles clean, but the compiled-
    generator .cpp preamble re-emits the same typedef and g++ rejects
    `bool delete;` outright ("expected unqualified-id before 'delete'").
    Every field emission AND every field access goes through this one
    function on both sides, so the rename is applied uniformly."""
    if name in _C_KEYWORDS or name in _C_PARAM_EXTRA_KEYWORDS or name in _C_MACRO_NAMES or (name in _CPP_KEYWORD_FIELDS):
        return f'_kw_{name}'
    return name


# Presence bits for compiler-minted fields (StructDef.presence_fields).
# A minted field exists in every instance's storage, so an instance that was
# never assigned it must still answer `hasattr(obj, name)` False. The bit
# lives in a hidden word array that is NOT a field: it is absent from
# struct_field_types, _mojo_fieldnames_ and repr, and it is zeroed by the
# struct's own memset/calloc and carried by every whole-struct memcpy, so a
# copy keeps the presence it was copied with.
PRESENCE_WORD = '__mojo_present'


def presence_bit(sdef: StructDef, member: str):
    """(word index, bit index) of `member`'s presence bit in `sdef`, or None
    when `member` is not a presence-tracked (minted) field of `sdef`.

    `sdef` is ANNOTATED: unannotated, the self-hosted compile read `sdef.presence_fields`
    as a dynamic getattr on a boxed word and the compiler died on its first compile with
    `AttributeError: presence_fields`."""
    if sdef is None or member not in sdef.presence_fields:
        return None
    k = sdef.presence_fields.index(member)
    return (k // 64, k % 64)


def presence_word_count(sdef: StructDef) -> int:
    """Number of 64-bit presence words `sdef`'s C struct carries (0: none)."""
    if sdef is None:
        return 0
    return (len(sdef.presence_fields) + 63) // 64


def presence_set_stmt(sdef: StructDef, member: str, obj_c: str, op: str) -> str:
    """C text (not GIMPLE) that marks `member` present on `obj_c`, or '' when
    the member is not presence-tracked. For the plain-C and C++ emitters.
    `op` is '->' for a pointer receiver and '.' for a value receiver."""
    bit = presence_bit(sdef, member)
    if bit is None:
        return ''
    return f"{obj_c}{op}{PRESENCE_WORD}[{bit[0]}] |= (uint64_t)1 << {bit[1]};"


def presence_set_emit(gen, sdef: StructDef, member, obj_c, op) -> None:
    """Emit the GIMPLE for marking `member` present on `obj_c` (no-op when the
    member is not presence-tracked). GIMPLE strict mode rejects a compound
    `|=` on a component reference, so the read-modify-write goes through
    typed temps, the same way the codegen's other component stores do.

    `sdef` is ANNOTATED, like `presence_bit`'s: its callers pass an untyped
    `gen._struct_name_owner.get(...)`, and compiled a miss there is a boxed None
    that `sdef is not None` accepts, so `sdef.name` below raised
    `AttributeError: name` and dropped the whole module being compiled."""
    bit = presence_bit(sdef, member)
    if bit is None:
        # A store emitted with no bit. If the field is minted LATER (a module
        # compiled after this one, in an import cycle, is where the struct is
        # defined and its phantom fields are found), reads emitted from then on
        # would be guarded by a bit this store never sets: `AttributeError` on
        # a field that was assigned. `_mark_presence_field` refuses to mint a
        # field recorded here.
        if sdef is not None:
            gen._stores_without_presence.add(_as_str(sdef.name) + '\x1f' + _as_str(member))
        return
    cur = gen._new_temp('uint64_t')
    _ir_build.assign(gen, cur, f"{obj_c}{op}{PRESENCE_WORD}[{bit[0]}]")
    nxt = gen._new_temp('uint64_t')
    gen._binop_into(nxt, f"{cur}", '|', f"{1 << bit[1]}ULL")
    _ir_build.assign(gen, f"{obj_c}{op}{PRESENCE_WORD}[{bit[0]}]", nxt)


def presence_check_emit(gen, sdef: StructDef, member, obj_c, op, class_name) -> None:
    """Emit the GIMPLE guard for a DIRECT read of `member` on `obj_c`: raise
    AttributeError when this instance's presence bit is clear, as CPython does
    for a minted attribute the instance never received. No-op when `member`
    is not presence-tracked. Emitted before the field load, so the load of a
    never-stored slot (zero storage) is never reached. Read-only: a store
    sets the bit (`presence_set_emit`) and must not be guarded."""
    bit = presence_bit(sdef, member)
    if bit is None:
        return
    cur = gen._new_temp('uint64_t')
    _ir_build.assign(gen, cur, f"{obj_c}{op}{PRESENCE_WORD}[{bit[0]}]")
    got = gen._new_temp('uint64_t')
    gen._binop_into(got, f"{cur}", '&', f"{1 << bit[1]}ULL")
    msg = f"'{class_name}' object has no attribute '{member}'"
    # GIMPLE has no `if (c) call();` statement form, so the raise sits in its
    # own basic block (the same goto shape `_lower_IfExpr` uses).
    bb_raise = gen._new_bb()
    bb_ok = gen._new_bb()
    gen._cond_goto(f"{got} == 0ULL", bb_raise, bb_ok)
    gen._emit_label(bb_raise)
    gen._emit_call('void', '', 'mojo_raise_attribute_error',
                   [('char *', gen._intern_string(msg))])
    gen._emit_label(bb_ok)


def presence_copy_emit(gen, sdef, dst_c, src_c, op) -> None:
    """Emit the GIMPLE that copies every presence word of `sdef` from `src_c`
    to `dst_c` (a whole-struct field-wise copy does not cover them: they are
    not in struct_field_types). A byte `memcpy`, the same shape the codegen
    already uses for embedded array fields, because a component-to-component
    assignment is not a legal GIMPLE store."""
    _n = presence_word_count(sdef)
    if _n:
        _ir_build.call_void(gen, 'memcpy', [f"{dst_c}{op}{PRESENCE_WORD}", f"{src_c}{op}{PRESENCE_WORD}", str(8 * _n)], tight=True)
_C_RESERVED_FUNCS = frozenset({'exit', 'abort', 'write', 'read', 'close', 'malloc', 'calloc', 'realloc', 'free', 'printf', 'fprintf', 'snprintf', 'sprintf', 'dprintf', 'puts', 'putchar', 'memcpy', 'memmove', 'memset', 'memcmp', 'memchr', 'strlen', 'strcmp', 'strncmp', 'strcpy', 'strncpy', 'strcat', 'strncat', 'strchr', 'strrchr', 'strstr', 'strtok', 'strerror', 'atoi', 'atol', 'atoll', 'atof', 'strtol', 'strtoll', 'strtod', 'strtof', 'setvbuf', 'setbuf', 'remainderf', 'remainderl', 'posix_spawn', 'posix_spawnp', 'index', 'rindex', 'cos', 'cosf', 'sin', 'sinf', 'tan', 'tanf', 'acos', 'acosf', 'asin', 'asinf', 'atan', 'atanf', 'atan2', 'atan2f', 'ceil', 'ceilf', 'floor', 'floorf', 'round', 'roundf', 'trunc', 'truncf', 'sqrt', 'sqrtf', 'cbrt', 'cbrtf', 'pow', 'powf', 'exp', 'expf', 'exp2', 'exp2f', 'log', 'logf', 'log2', 'log2f', 'log10', 'log10f', 'fabs', 'fabsf', 'fmod', 'fmodf', 'erf', 'erff', 'erfc', 'erfcf', 'tgamma', 'lgamma', 'ldexp', 'ldexpf', 'frexp', 'frexpf', 'modf', 'modff', 'sinh', 'sinhf', 'cosh', 'coshf', 'tanh', 'tanhf', 'asinh', 'acosh', 'atanh', 'asinhf', 'acoshf', 'atanhf', 'nextafter', 'nextafterf', 'copysign', 'copysignf', 'nan', 'nanf', 'hypot', 'hypotf', 'fma', 'fmaf', 'remainder', 'expm1', 'expm1f', 'log1p', 'log1pf', 'scalb', 'scalbf', 'scalbn', 'scalbnf', 'logb', 'logbf', 'j0', 'j1', 'y0', 'y1', 'getenv', 'setenv', 'unsetenv', 'putenv', 'realpath', 'open', 'fopen', 'fclose', 'fread', 'fwrite', 'fseek', 'ftell', 'rewind', 'fflush', 'getline', 'getdelim', 'fgets', 'fputs', 'feof', 'ferror', 'clearerr', 'vprintf', 'vfprintf', 'vsnprintf', 'vsprintf', 'fdopen', 'popen', 'pclose', 'remove', 'rename', 'rand', 'srand', 'random', 'srandom', 'getuid', 'getgid', 'getpid', 'getppid', 'waitpid', 'fork', 'execv', 'symlink', 'readlink', 'link', 'mkdir', 'chmod', 'chown', 'unlink', 'rmdir', 'ioctl', 'fcntl', 'dup', 'dup2', 'pipe', 'dlopen', 'dlsym', 'dlclose', 'dlerror', 'access', 'stat', 'lstat', 'fstat', 'qsort', 'bsearch', 'abs', 'labs', 'llabs', 'fabsf', 'fmodf', 'sqrtf', 'powf', 'ceilf', 'floorf', 'roundf', 'truncf', 'isfinite', 'isinf', 'isnan', 'isnormal', 'signbit', 'fpclassify', 'isalpha', 'isdigit', 'isalnum', 'isspace', 'isupper', 'islower', 'toupper', 'tolower', 'strdup', 'strndup', 'strtok_r', # `clock_gettime` is deliberately NOT here: it takes a `struct timespec*`,
# and a struct is a frame blob that cannot cross the Mojo/C boundary --
# the same reason formal/hostmods/time.mojo omits localtime/gmtime/mktime.
# Its stdlib caller declares a mismatched signature, which a real
# prototype in scope turns into `conflicting types for 'clock_gettime'`.
'time', 'clock', 'difftime', 'clock_gettime_nsec_np',
    'mach_absolute_time', 'mktime', 'strftime', 'gmtime', 'localtime', 'signal', 'raise', '_end'})
_FORCE_RENAME_RESERVED = frozenset({'index', 'rindex', 'getenv', 'atol', 'frexp', 'abort'})
_IDENT_CHARS = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_'

def _replace_first_ident(text: str, old: str, new: str) -> str:
    """Replace the first STANDALONE occurrence of identifier `old` in `text`
    with `new`, preserving every other byte — the compiled-backend-safe
    replacement for `re.sub(r'\\b' + re.escape(old) + r'\\b', new, text,
    count=1)`.

    Under the self-hosted backend that regex silently replaced NOTHING:
    `re.escape` had no lowering at all and returned 0, so the pattern lost
    the identifier it was meant to anchor on, and the compiled `re.sub`
    runs through POSIX `regcomp`, where `\\b` isn't a word boundary on
    macOS (verified: `regexec` returns no-match for `\\bfoo\\b`, while the
    BSD spelling `[[:<:]]foo[[:>:]]` matches). The visible symptom was a
    bare `extern void assert_equal (...)` in the self-hosted output against
    the defining module's real `std_testing___init___assert_equal` — the
    largest single shim-vs-noshim `--dump` divergence class (see
    commit e8a7135b8).

    Plain `str.find`/slicing is identical on both sides, so callers no
    longer depend on the regex engine at all."""
    if not old:
        return text
    _l = len(old)
    _i = text.find(old)
    while _i >= 0:
        _j = _i + _l
        _ok_l = _i == 0 or _IDENT_CHARS.find(text[_i - 1:_i]) < 0
        _ok_r = _j >= len(text) or _IDENT_CHARS.find(text[_j:_j + 1]) < 0
        if _ok_l and _ok_r:
            return text[:_i] + new + text[_j:]
        _i = text.find(old, _j)
    return text

def _safe_name(name: str) -> str:
    if name.startswith('`') and name.endswith('`') and (len(name) > 2):
        name = name[1:-1]
        if name and name[0].isdigit():
            name = '_' + name
        import re as _re
        name = _re.sub('[^a-zA-Z0-9_]', '_', name)
    if name in _C_KEYWORDS or name in _C_RESERVED_FUNCS:
        # The runtime owns `mojo_read` and these others, so a user `def read()`
        # renamed that way failed to build with "conflicting types". A plain
        # `==` chain: a module-level set is unreliable self-hosted.
        if (name == 'read' or name == 'write' or name == 'open'
                or name == 'close' or name == 'strlen'):
            return f'mojo_fn_{name}'
        return f'mojo_{name}'
    return name

def _stub_guard_name(name: str) -> str:
    """Canonical `_MOJO_STUB_<name>` C-preprocessor guard macro used
    throughout this file's auto-stub/extern-suppression scheme (weak
    function stubs, forward-decl externs, ctor stubs, struct typedefs all
    share ONE guard namespace so that a real definition/typedef for a
    symbol always wins over a later auto-generated stub of that SAME
    symbol — see every call site's own comment for the specific collision
    it guards against).

    Case-PRESERVING by design: `name` here is already a real, exact C
    identifier (a mangled function symbol or a struct name), and every
    call site's matching half compares against that same exact string —
    the shared-guard scheme has never relied on case-insensitive matching.
    Previously every call site independently upper-cased `name` before
    building the guard purely for SCREAMING_SNAKE_CASE macro style; that
    incidentally made the guard namespace case-INSENSITIVE, so two
    genuinely different symbols that only differ in case (e.g. the struct
    `Deque` — a local subclass — and the unrelated function `deque` — an
    unresolved `from collections import deque`) collided: the struct's
    `#define _MOJO_STUB_DEQUE` (emitted first) silently suppressed the
    `deque` function's own `#ifndef _MOJO_STUB_DEQUE` weak-stub block
    later in the same translation unit, leaving `deque` completely
    undeclared and producing `implicit declaration of function 'deque'`
    at every call site. See bugs/CODEGEN_generator_function_Lib_test_test_
    deque.md. Preserving case here removes the false collision while
    leaving every genuine (exact-name) dedup case unaffected."""
    return f'_MOJO_STUB_{name}'

def _c_field_name(name: str) -> str:
    """Convert a Mojo variable/module name to a valid C struct field name.
    Dots in module paths (e.g. 'std.sys') become underscores ('std__sys').

    Also renames names that collide with C preprocessor macros (e.g. a Mojo
    global named `SEEK_CUR`) or C keywords, mirroring the rename `_declare_var`
    already does for local variables. Without this, the field name is emitted
    verbatim into the generated struct (e.g. `int SEEK_CUR;` / `.SEEK_CUR = 1,`)
    and the *textual* macro substitution from <stdio.h> (`SEEK_CUR` -> `1`)
    turns it into invalid C (`int 1;`) before GCC ever parses it."""
    safe = re.sub('[^a-zA-Z0-9_]', '_', name)
    if safe in _C_PARAM_EXTRA_KEYWORDS or safe in _C_MACRO_NAMES:
        return f'_kw_{safe}'
    if safe in _C_KEYWORDS:
        return f'_{safe}'
    return safe

def _env_field_ctype(ci: ClosureInfo, vname: str) -> str:
    """The C type of closure `ci`'s ENV FIELD for `vname`.

    A capture the closure (or, for a shared sibling env, any member of the
    group) can REASSIGN is stored BY REFERENCE: `ClosureInfo.mut_names`
    holds its name, and the field is a POINTER to the owner's heap box, not
    the value. So the field's C type is the capture's declared type with one
    `*` on top — `count = 0` captured by a sibling that does `count += 1`
    is `int64_t * count`, not `int64_t count`.

    Every site that DECLARES a field or STORES into one has to agree on
    that, which is why the answer lives here rather than being spelled out
    at each of them: a struct emitted with one spelling and filled with
    another is a hard `-Wint-conversion` pair at every store, and the
    store is a different file from the typedef.

    Real, in `mojo/middle/offload.py`'s `rewrite_fused_loop`: `fusable`
    and `walk` are siblings that call each other, so `discover_closures`
    gives them ONE shared env whose `count` field is the by-reference
    `int64_t *`, and `_lower_outer_closure_call` — the sibling-to-sibling
    env copy — was loading `_env->count` into a temp typed from
    `ci.captures` (`int64_t`). The struct was right and the code was
    wrong, which gcc reports as a bare pointer/integer mismatch at
    `fused = fusable(st)`, thousands of lines from either half.
    """
    _mut = ci.mut_names
    for _cap in ci.captures:
        if _as_str(_cap[0]) == vname:
            _ct = _as_str(_cap[1])
            if vname in _mut:
                return f'{_ct} *'
            return _ct
    # Not a declared capture: the only question left is whether the name is
    # a by-reference one the capture list never spelled out.
    if vname in _mut:
        return 'int64_t *'
    return 'int64_t'

_CPP_OPAQUE_PTR_STRUCTS = frozenset({'MojoList', 'MojoDict', 'MojoSet', 'MojoStr', 'MojoStrIter', 'MojoListIter', 'MojoDictIter', 'MojoSetIter', 'MojoGenerator', 'MojoAsync', 'MojoBoundMethod', 'PyObject', 'MojoCompletedProcess', 'MojoFileHandle'})
_FIXED_RUNTIME_STRUCT_NAMES = frozenset({'MojoBoundMethod', 'MojoGenerator', 'MojoAsync'})

def _import_targets(node) -> list:
    """All `(module, alias)` targets of an ImportStmt: the primary
    `node.module`/`node.alias` plus every extra comma-separated target from
    `import a, b, c` (`node.extra`). Every ImportStmt consumer that binds/
    declares a name must walk this full list, not just the primary target —
    shared here instead of re-deriving `[(module, alias)] + extra` at each
    call site."""
    out = [(_as_str(node.module), _as_str(node.alias))]
    for _pair in getattr(node, 'extra', None) or []:
        out.append((_as_str(_pair[0]), _as_str(_pair[1])))
    return out

def _import_local_names(node: ImportStmt) -> list:
    """The bound local name for each target of an ImportStmt — `alias or
    module` — as a plain `list[str]`.

    `node: ImportStmt` (NOT an unannotated param): on the self-hosted
    compiled path an unannotated `node` is `int64_t`, so `node.alias` /
    `node.module` below still lowered to a `_mojo_dispatch_getattr` whose
    boxed result `_as_str` could not recover — every top-level `import X`
    then registered a garbage local name (or none), so `_lower_IdentExpr`'s
    bare-name global-read branch never saw `X` and a `X.attr` receiver read
    fell to `(int64_t)0` (`import sys` in t1.mojo/t_argv.mojo/mojo_main.py,
    stage1-vs-stage2 parity break under MOJO_NO_SHIM=1).

    `_import_targets` returns `(module, alias)` tuples; a consumer that only
    needs the local name and does `alias if alias else module` on the
    UNPACKED tuple slots hits a self-hosted bug: the tuple's `None` alias
    slot boxes to a stray non-NULL pointer, so the ternary picks it and the
    "local name" becomes a decimal heap address. Reading `node.alias`
    DIRECTLY (not through a tuple) keeps `None` `None`. Homogeneous
    `list[str]` return preserves each entry as `char *`."""
    _al = _as_str(node.alias)
    out = [_al if _al else _as_str(node.module)]
    for _pair in getattr(node, 'extra', None) or []:
        _pa = _as_str(_pair[1])
        out.append(_pa if _pa else _as_str(_pair[0]))
    return out

def _fi_name(entry) -> str:
    """Name half of a `name|alias` composite (FromImportStmt.name_alias_strs).

    Built by explicit character concatenation, NOT `_s[:_i]` slicing:
    `_as_str()` on the slice result does NOT fix this (tried and
    confirmed still broken) -- `_as_str` is a compile-time type-hint
    with CPython identity semantics, not a runtime re-box, so it cannot
    repair a value whose underlying representation is genuinely
    different from an ordinarily-constructed string. A sliced string
    came back with a working `==`/correct `len()` but a corrupted dict-
    key hash self-hosted (confirmed via a per-file aside/bside sweep on
    gimple_exprtypes.py --dump: `exports.get(name)` missed for every
    ALIASED import name -- the ones needing this slice -- while plain,
    unsliced names looked up fine). Concatenating one character at a
    time is the established safe construction shape elsewhere this
    session (see gimple_gen_exprs.py's `_lower_StringLiteral`/`_lit_
    bytes` fixes)."""
    _s = _as_str(entry)
    _i = _s.find('|')
    if _i < 0:
        return _s
    _out = ''
    for _ci in range(_i):
        _out += _s[_ci]
    return _out

def _fi_alias(entry) -> str:
    """Alias half of a `name|alias` composite, or None when unaliased.
    Built by explicit character concatenation -- see `_fi_name`'s
    docstring for why, not `_s[_i+1:]` slicing."""
    _s = _as_str(entry)
    _i = _s.find('|')
    if _i < 0:
        return None
    _out = ''
    for _ci in range(_i + 1, len(_s)):
        _out += _s[_ci]
    if _out:
        return _out
    return None

def _fromimport_names(node) -> list:
    """`[(name, alias|None), ...]` for a FromImportStmt, every slot
    `_as_str`-viewed — `FromImportStmt.names` is `list[(str, str|None)]` but
    the alias slot erases to int64_t on the self-hosted backend, so a
    consumer unpacking `for name, alias in stmt.names:` reads a boxed
    pointer and feeds it to `_stub_guard_name(...)` / `imported_symbols[...]`
    as a decimal-stringified address (non-deterministic garbage C
    identifiers). Mirrors `_import_targets` for ImportStmt."""
    out = []
    for _pair in getattr(node, 'names', None) or []:
        out.append((_as_str(_pair[0]), _as_str(_pair[1])))
    return out

def _absolutize_import_module(importer_module: str, module: str) -> str:
    """Resolve a RELATIVE import spelling against the importing module's own
    dotted name; an absolute spelling is returned unchanged.

    Used where a bound module's GLOBALS STRUCT is looked up: `from . import
    info` binds `.info`, and two packages can both spell their `info.py` that
    way, while each module's `_module_globals` entry is keyed by the name the
    module was compiled under (often the package-qualified spelling). Only
    the lookup key is canonicalized here; symbol qualifiers keep their own
    (stricter, bootstrap-verified) spelling."""
    if not module or not module.startswith('.') or not importer_module:
        return module
    suffix = module.lstrip('.')
    level = len(module) - len(suffix)
    parts = importer_module.split('.')
    # Relative imports resolve against the importing module's PACKAGE: for
    # `pkg/mod.py` that is `pkg`; for `pkg/__init__.py` it is `pkg` itself.
    if parts and parts[-1] != '__init__':
        parts = parts[:-1]
    up = level - 1
    if up > 0:
        parts = parts[:-up] if up < len(parts) else []
    if suffix:
        parts = parts + suffix.split('.')
    return '.'.join(parts)


def _join_import_member(mod: str, name: str) -> str:
    """Canonical dotted string naming what `from mod import name` binds —
    the exact string _module_candidate_paths/_compile_imported_module must
    resolve (and the string _generator_home_api keys are built from), so a
    binding site and a defining module's own compile always derive the SAME
    module identity from one `from X import Y` statement.

    For an ABSOLUTE `mod` this is plain `mod + '.' + name` (`pkg` +
    `sub` -> `pkg.sub`) — unchanged from the historical f-string shape.

    For a RELATIVE `mod` consisting ONLY of leading dots, appending another
    separator dot would double-count the depth: `from . import sibling`
    (mod='.') spelled '.' + '.' + 'sibling' as '..sibling' reads as a
    level-2 name and resolves one directory TOO HIGH (or nowhere). Real
    Python binds `sibling` in the level-1 package — so concatenate
    directly: '.' + 'sibling' == '.sibling' (level 1) and '..' +
    'sibling2' == '..sibling2' (level 2). A suffixed relative mod keeps
    the separator: '.mod' + '.' + 'name' == '.mod.name' (level 1, suffix
    'mod.name') — exactly how myinterpreter.py's own relative-import rule
    splits dots-then-suffix."""
    if mod and (not mod.replace('.', '')):
        return mod + name
    return f'{mod}.{name}'

# Every spelling of a NUL character in a literal's text, as one token. `\\\\`
# is matched first so a doubled backslash followed by `0` is not an escape.
_NUL_SPELLING = re.compile(
    r'\\\\|\x00|\\x00|\\u0{4}|\\U0{8}|\\N\{NULL\}|\\0{1,3}(?![0-7])')


def is_python_source(gen) -> bool:
    """True when the source currently being lowered is Python (`.py`).

    The source language is decided by the source filename, the same rule the
    interpreter uses (`self.filename.endswith('.py')`): a `.mojo` source — or
    no filename, for a synthesized/bootstrap unit — is Mojo."""
    return _as_str(getattr(gen, '_current_filename', '') or '').endswith('.py')


def _c_escape(s: str) -> str:
    """Escape a Mojo string-literal's content for the body of a C string literal.

    The source already uses C-style escapes (`\\n`, `\\t`, `\\\\`, ...), so those are
    passed through unchanged rather than having their backslash doubled — the old
    code did `replace('\\\\','\\\\\\\\')` first, turning `\\n` into a literal
    backslash-n in the output. Lone backslashes, quotes, and raw control chars are
    escaped. Non-ASCII bytes pass through untouched.

    `\\uXXXX`, `\\UXXXXXXXX` and an octal run are passed through too, because C
    decodes all three natively (a `char[]` literal gets the UTF-8 bytes of the
    universal character name) — without this they fell to the lone-backslash arm
    and became a literal `\\u00e9`, six characters where CPython makes one.
    `\\N{NAME}` has NO C spelling, so it is decoded here through
    `fire_compiler.decode_c_escapes` (the tree's one decoder) and its bytes are
    emitted directly; an unknown name raises, as CPython's own lookup does."""
    # A str holds its NUL as C0 80 (modified UTF-8, see the runtime's
    # `mojo_str_put_n`): a C string cannot hold a 0 byte, and every `char *`
    # reader stops at one, so `"\\x00"` was an empty string and
    # `len("a\\x00b")` was 1. Each spelling of U+0000 becomes the two octal
    # escapes of C0 80, which C never runs on into a following digit.
    s = _NUL_SPELLING.sub(lambda m: m.group(0) if m.group(0) == '\\\\' else '\\300\\200', s)
    known = set('ntr"\\\'0abfv')
    out = []
    i, n = (0, len(s))
    while i < n:
        ch = s[i]
        if ch == '\\' and i + 1 < n and (s[i + 1] in known):
            out.append(ch)
            out.append(s[i + 1])
            i += 2
            continue
        if ch == '\\' and i + 1 < n and (s[i + 1] == 'x'):
            # Python's `\xHH` is EXACTLY two digits and C's `\x` run is
            # greedy: `'\x01b'` passed through as C `"\x01b"` is the one byte
            # 0x1b, not 0x01 followed by `b`. So the two-digit form is
            # re-spelled as a three-digit octal escape, which C stops after
            # by definition.
            #
            # The value is a CODE POINT (U+00HH), not a byte: CPython stores
            # `"\xe9"` as the two UTF-8 bytes `c3 a9`, and C would store the
            # single raw byte 0xE9 for it. So the code point is UTF-8 encoded
            # and each byte goes out as an octal escape, which is what keeps
            # `"\xc0\x80"` (U+00C0 U+0080, four bytes) distinct from the NUL
            # spelling `C0 80` above.
            if (i + 3 < n and s[i + 2] in '0123456789abcdefABCDEF'
                    and s[i + 3] in '0123456789abcdefABCDEF'):
                _xv = int(s[i + 2:i + 4], 16)
                for _b in chr(_xv).encode('utf-8'):
                    out.append('\\%03o' % _b)
                i += 4
                continue
            if i + 2 < n and s[i + 2] in '0123456789abcdefABCDEF':
                out.append(ch)
                out.append(s[i + 1])
                i += 2
                continue
            else:
                out.append('\\\\x')
                i += 2
                continue
        if ch == '\\' and i + 1 < n and s[i + 1] in '1234567':
            # An octal run. A leading `0` is in `known` and passes through; C
            # continues an octal run across it the same way (`\01` and `\0`+`1`
            # are the same two characters). C decodes the run itself, so the
            # backslash and its first digit pass through and the remaining
            # digits flow as ordinary text.
            out.append(ch)
            out.append(s[i + 1])
            i += 2
            continue
        if ch == '\\' and i + 1 < n and s[i + 1] in ('u', 'U'):
            digits = 4 if s[i + 1] == 'u' else 8
            ok = i + 1 + digits <= n
            if ok:
                k = i + 2
                while k < i + 2 + digits:
                    if s[k] not in '0123456789abcdefABCDEF':
                        ok = False
                        break
                    k += 1
            if ok:
                out.append(ch)
                out.append(s[i + 1])
                i += 2
                continue
            # A short/non-hex run is not an escape: keep the backslash literal.
            out.append('\\\\')
            i += 1
            continue
        if ch == '\\' and i + 1 < n and s[i + 1] == 'N' \
                and i + 2 < n and s[i + 2] == '{':
            close = s.find('}', i + 3)
            if close != -1:
                decoded = decode_c_escapes(s[i:close + 1])
                for dc in decoded:
                    if dc == '"':
                        out.append('\\"')
                    elif dc == '\\':
                        out.append('\\\\')
                    elif dc == '\n':
                        out.append('\\n')
                    elif dc == '\r':
                        out.append('\\r')
                    elif dc == '\x00':
                        out.append('\\300\\200')
                    else:
                        out.append(dc)
                i = close + 1
                continue
            out.append('\\\\')
            i += 1
            continue
        if ch == '\\':
            out.append('\\\\')
            i += 1
            continue
        if ch == '"':
            out.append('\\"')
        elif ch == '\n':
            out.append('\\n')
        elif ch == '\t':
            out.append('\\t')
        elif ch == '\r':
            out.append('\\r')
        elif ch == '?':
            out.append('\\?')
        else:
            out.append(ch)
        i += 1
    return ''.join(out)

def _str_literal_interp_flag(lit) -> str:
    """`'1'` when `lit` is an interpolated (f/t) `StringLiteral`, `''` when it is
    not — the string shape `resolve_shared._decode_str_literal_text` returns its
    second slot in, and the same shape because that function's callers have to
    hand the two back to the same tuple-unpacking helpers.

    The answer is the AST's own `is_interpolated` field, never a sniff of
    `lit.value`: an ordinary literal's value is its BODY and a body can start
    with `f"` all by itself (`s = 'f"n"'`), which is how
    `f"n"`/`t'x'`/`r"x"` were each read as a prefix token. The parser decides
    from the source token and the node carries the decision, so every reader
    asks the node.

    `''` for anything that is not a `StringLiteral` and for a node the
    self-hosted path hands over without the field, which is the same
    `getattr(..., False)` convention `is_bytes` is read with."""
    if getattr(lit, 'is_interpolated', False):
        return '1'
    return ''

def _extract_init_expr(stmt_value) -> str:
    """Generate C initialization code for a module-level assignment RHS."""
    if stmt_value is None:
        return '0'
    if isinstance(stmt_value, IntLiteral):
        _il = _as_intlit_node(stmt_value)
        _v64 = _signed_int64(_as_int(_il.value))
        if -0x80000000 <= _v64 <= 0x7FFFFFFF:
            _raw = _as_str(_il.raw)
            if _raw:
                return _raw
            return str(_v64)
        return _signed_int64_c_literal(_v64)
    if isinstance(stmt_value, BoolLiteral):
        return '1' if _as_boollit_node(stmt_value).value else '0'
    if isinstance(stmt_value, FloatLiteral):
        return _float_c_literal(_as_floatlit_node(stmt_value).value)
    if isinstance(stmt_value, DictExpr):
        if not stmt_value.pairs:
            return 'mojo_dict_new()'
        return '0'
    elif isinstance(stmt_value, ListExpr):
        if not stmt_value.elements:
            return 'mojo_list_new()'
        return '0'
    elif isinstance(stmt_value, SetExpr):
        if not stmt_value.elements:
            return 'mojo_set_new()'
        return '0'
    elif isinstance(stmt_value, StringLiteral):
        if _str_literal_interp_flag(stmt_value) == '1':
            return '0'
        return f'"{_c_escape(stmt_value.value)}"'
    elif isinstance(stmt_value, (CallExpr, IdentExpr)):
        return '0'
    else:
        return '0'

def _module_toplevel_name(module_name: str) -> str:
    """Generate a unique C function name for a module's initializer."""
    import re
    safe = re.sub('[^A-Za-z0-9_]', '_', module_name)
    if safe and safe[0].isdigit():
        safe = '_' + safe
    return f'_{safe}_toplevel'

def _module_init_name(module_name: str) -> str:
    """Public, documented C symbol name for a *library* module's module-scope
    initializer (DYLIB_module_scope_never_executes, box.3d/game repo).

    A `fire dylib` build (emit_entry_points=False) never emits any `main()` —
    there is nothing in the produced .dylib's ABI that calls the module's own
    `_<module>_toplevel()` (see `_module_toplevel_name`), so every module-scope
    `var x = f()` / bare statement silently never ran. Two independent fixes
    ride on this same name: (1) it's exported so a C host has a documented,
    callable "run this module's scope now" entry point, and (2) it's also
    invoked automatically from a `__attribute__((constructor))` so a host that
    does nothing special still gets correct behavior (matches how the
    executable path already runs top-level code unconditionally at process
    start — see gen_module's `int main` wrapper). Both routes funnel through
    the SAME underlying `_<module>_toplevel()`, which is itself guarded by a
    one-shot static flag (see `_gen_toplevel`) so calling both the ctor and
    the exported name (or calling the exported name more than once) is safe,
    not a double-init bug."""
    import re
    safe = re.sub('[^A-Za-z0-9_]', '_', module_name)
    if safe and safe[0].isdigit():
        safe = '_' + safe
    return f'{safe}_init'

def _used_idents_node(node) -> set[str]:
    """All IdentExpr names referenced in node; does NOT cross FunctionDef or
    LambdaExpr boundaries.

    Two rules, and the second one is what this function's structure exists to
    enforce:

    1. A name bound inside the subtree is not free. The explicit branches below
       handle the shapes that need that said out loud (Comprehension subtracts
       its generator targets, AssignStmt counts its target as a use, IfStmt
       walks elifs and else), because a generic field walk cannot tell a
       binding from a reference.
    2. A node type with no explicit branch is walked GENERICALLY over its
       dataclass fields, never silently reported as using nothing.

    Rule 2 was added 2026-09-30 because the function used to end in a bare
    `return set()`, which made an unhandled node type an UNDER-approximation:
    the free names inside it vanished, and `discover_closures` feeds this set
    straight into a closure's capture list (`used - inner_declared`), so a
    `comptime if`, a `comptime for`, a `match`, an `await` or a `yield` nested
    in a nested `def` with no explicit `[capture ...]` list produced a closure
    that did not capture what its body reads. 39 of the 67 AST dataclass node
    types had no branch. An over-approximation costs a slightly larger env and
    is absorbed by the existing `inner_declared` subtraction; an
    under-approximation is a wrong capture and a wrong read. Deliberately the
    same direction as ForStmt, which also does not subtract its loop variable.

    The generic walk must still not cross into a nested function or lambda, so
    those two return early above and are never reached by the fallback.
    """
    if node is None:
        return set()
    if isinstance(node, (list, tuple, set, frozenset)):
        rl: set = set()
        for item in node:
            rl |= _used_idents_node(item)
        return rl
    if isinstance(node, IdentExpr):
        return {node.name}
    if isinstance(node, FunctionDef):
        return set()
    if isinstance(node, LambdaExpr):
        # A closure boundary, for the same reason FunctionDef is one: the
        # nested callable's own capture analysis is a separate pass, and
        # counting its body's names here would make the ENCLOSING function
        # capture variables only the lambda needs.
        return set()
    if isinstance(node, BinaryOp):
        return _used_idents_node(node.left) | _used_idents_node(node.right)
    if isinstance(node, CompareChain):
        r = set()
        for o in node.operands:
            r |= _used_idents_node(o)
        return r
    if isinstance(node, UnaryOp):
        return _used_idents_node(node.operand)
    if isinstance(node, CallExpr):
        r = _used_idents_node(node.func)
        for a in node.args:
            r |= _used_idents_node(a)
        # The keyword arguments' VALUES are uses too. Without them a nested
        # def whose only read of an enclosing name was `f(k=name)` captured
        # nothing, and every closure built from it read the slot as 0 --
        # ast_rewriter's `_sys_stream_write(fd)` rules all wrote to fd 0.
        for _kw in (node.kwargs or []):
            r |= _used_idents_node(_kw[1])
        return r
    if isinstance(node, MemberExpr):
        return _used_idents_node(node.obj)
    if isinstance(node, SubscriptExpr):
        return _used_idents_node(node.obj) | _used_idents_node(node.index)
    if isinstance(node, SliceExpr):
        r = _used_idents_node(node.obj)
        if node.start:
            r |= _used_idents_node(node.start)
        if node.stop:
            r |= _used_idents_node(node.stop)
        return r
    if isinstance(node, TernaryExpr):
        return _used_idents_node(node.condition) | _used_idents_node(node.then_val) | _used_idents_node(node.else_val)
    if isinstance(node, WalrusExpr):
        return {node.name} | _used_idents_node(node.value)
    if isinstance(node, (ListExpr, SetExpr, TupleExpr)):
        r: set = set()
        for e in node.elements:
            r |= _used_idents_node(e)
        return r
    if isinstance(node, DictExpr):
        r2: set = set()
        for _kv in node.pairs:
            r2 |= _used_idents_node(_kv[0]) | _used_idents_node(_kv[1])
        return r2
    if isinstance(node, Comprehension):
        r3 = _used_idents_node(node.element)
        if getattr(node, 'key', None) is not None:
            r3 |= _used_idents_node(node.value)
        gen_vars: set = set()
        for g in node.generators:
            r3 |= _used_idents_node(g.iterable)
            tgt = g.target
            if isinstance(tgt, str):
                gen_vars.add(tgt)
            elif isinstance(tgt, (list, tuple)):
                for item in tgt:
                    if isinstance(item, str):
                        gen_vars.add(item)
                    elif hasattr(item, 'name'):
                        gen_vars.add(item.name)
            elif hasattr(tgt, 'name'):
                gen_vars.add(tgt.name)
        r3 -= gen_vars
        return r3
    if isinstance(node, (PassStmt, BreakStmt, ContinueStmt)):
        return set()
    if isinstance(node, ReturnStmt):
        return _used_idents_node(node.value) if node.value else set()
    if isinstance(node, RaiseStmt):
        return _used_idents_node(node.value) if node.value else set()
    if isinstance(node, ExprStmt):
        return _used_idents_node(node.value)
    if isinstance(node, AssertStmt):
        return _used_idents_node(node.value)
    if isinstance(node, VarDecl):
        return _used_idents_node(node.value) if node.value else set()
    if isinstance(node, AssignStmt):
        return _used_idents_node(node.target) | _used_idents_node(node.value)
    if isinstance(node, AugAssignStmt):
        return _used_idents_node(node.target) | _used_idents_node(node.value)
    if isinstance(node, MultiAssignStmt):
        r4 = _used_idents_node(node.value)
        for t in node.targets:
            r4 |= _used_idents_node(t)
        return r4
    if isinstance(node, IfStmt):
        r5 = _used_idents_node(node.condition)
        for s in node.then_body:
            r5 |= _used_idents_node(s)
        for _elif in node.elifs:
            for s in _elif[1]:
                r5 |= _used_idents_node(s)
        if node.else_body:
            for s in node.else_body:
                r5 |= _used_idents_node(s)
        return r5
    if isinstance(node, MatchStmt):
        rm = _used_idents_node(node.subject)
        for case in node.cases:
            rm |= _used_idents_node(case)
        return rm
    if isinstance(node, MatchCase):
        # The guard and the body are free uses. The patterns contribute their
        # EVALUATED parts and then give back their bindings, which is what makes
        # `case mod.CONST` keep `mod` (a real read) while `case Int(v)` gives
        # back both `Int` and `v`. Getting this the other way round is what the
        # generic fallback would have done: a bare `case Int(v)` contributes
        # `Int` (a type name) and `v` (a fresh binding) as if the enclosing
        # function read both, and `discover_closures` would try to CAPTURE them.
        rc = _used_idents_node(node.patterns)
        if node.guard is not None:
            rc |= _used_idents_node(node.guard)
        for s in node.body:
            rc |= _used_idents_node(s)
        return rc - _match_pattern_bound(node.patterns)
    if isinstance(node, WhileStmt):
        r6 = _used_idents_node(node.condition)
        for s in node.body:
            r6 |= _used_idents_node(s)
        return r6
    if isinstance(node, ForStmt):
        r7 = _used_idents_node(node.iterable)
        for s in node.body:
            r7 |= _used_idents_node(s)
        return r7
    if isinstance(node, TryStmt):
        r8: set = set()
        for s in node.body:
            r8 |= _used_idents_node(s)
        for h in node.handlers:
            for s in h.body:
                r8 |= _used_idents_node(s)
        if node.else_body:
            for s in node.else_body:
                r8 |= _used_idents_node(s)
        if node.finally_body:
            for s in node.finally_body:
                r8 |= _used_idents_node(s)
        return r8
    if isinstance(node, WithStmt):
        r9: set = set()
        for item in node.items:
            r9 |= _used_idents_node(item.expr)
        for s in node.body:
            r9 |= _used_idents_node(s)
        return r9
    return _used_idents_generic(node)


def _match_pattern_bound(patterns) -> set[str]:
    """The names a `case`'s patterns BIND, which are therefore not free uses.

    Follows `match` semantics rather than guessing: a bare name in a pattern is
    an irrefutable CAPTURE, not a comparison. So `case _`, `case other`,
    `case Int(v)`, `case [x, y, *rest]`, `case {"k": z}` and `case a as b` all
    bind every IdentExpr they contain, and none of those is a use of an
    enclosing name. A pattern that does compare against an existing name spells
    it as a dotted value pattern -- `case mod.CONST` -- and that is the one
    shape whose base must be KEPT, because `mod` really is read from the
    enclosing scope. It arrives as a MemberExpr, whose `member` is a plain str
    (the bound name, so nothing to add) and whose `obj` is the use, so
    MemberExpr is deliberately not descended into.

    Without this, every `match` in the new-modular syntax leaked its type names
    and its bindings into the enclosing function's free-name set.
    """
    bound: set = set()

    def go(p) -> None:
        if p is None or isinstance(p, (str, bytes, int, float, bool)):
            return
        if isinstance(p, (list, tuple)):
            for item in p:
                go(item)
            return
        if isinstance(p, IdentExpr):
            bound.add(p.name)
            return
        if isinstance(p, MemberExpr):
            return          # value pattern: obj is a use, member is the binding
        if dataclasses.is_dataclass(p):
            for f in dataclasses.fields(p):
                go(getattr(p, f.name, None))

    for pat in (patterns or ()):
        go(pat)
    return bound


def _used_idents_generic(node) -> set[str]:
    """Rule 2: walk an unhandled node's dataclass fields for IdentExpr names.

    Split out from `_used_idents_node` so the recursion is obviously total: this
    is the only exit from that function that does not depend on the node's type
    matching one of the branches above.

    Every child goes back through `_used_idents_node`, never through itself.
    That is the whole trick, and getting it wrong is silent: recursing into
    `_used_idents_generic` instead walks an `IdentExpr` as a dataclass, finds
    its `name` is a str, and returns NOTHING for it — so the generic path
    reported zero free names and looked like a clean, plausible result. Strings,
    ints, bools and None are not nodes and contribute nothing here, which is what
    makes a blind field walk safe: a `VarDecl.name` or an annotation spelled as a
    str cannot invent a use.

    Because children re-enter `_used_idents_node`, a handled grandchild still
    gets its specialised treatment (a `MatchStmt`'s case bodies reach ExprStmt
    and AssignStmt that way), and an unhandled great-grandchild falls back here
    again. Every step descends the tree, so this terminates.
    """
    if node is None or isinstance(node, (str, bytes, int, float, bool)):
        return set()
    if isinstance(node, (list, tuple, set, frozenset)):
        r: set = set()
        for item in node:
            r |= _used_idents_node(item)
        return r
    if not dataclasses.is_dataclass(node) or isinstance(node, (FunctionDef, LambdaExpr)):
        return set()
    out: set = set()
    for f in dataclasses.fields(node):
        out |= _used_idents_node(getattr(node, f.name, None))
    return out

def _exc_parent_of(name: str) -> str:
    """The builtin parent of exception `name`, or '' at a root. An explicit
    membership test: `.get(name, '')` on a miss is a truthy box in the compiled
    compiler, so `while anc:` kept walking past the root and put a garbage name
    in every ancestor's descendant set."""
    if name in _BUILTIN_EXC_PARENT:
        return _as_str(_BUILTIN_EXC_PARENT[name])
    return ''


def _exc_desc_add(descendants: dict, key: str, val: str) -> None:
    """Add `val` to `key`'s descendant LIST, de-duplicated by TEXT. Lists of typed-`str` compares,
    not sets of names: the names are built at run time, and the compiled compiler's set
    membership/`add` and untyped `==` compare ADDRESSES, so a set silently kept duplicates
    and dropped members (flow/13's tag chain lost UnicodeError and its subclasses)."""
    if key not in descendants:
        descendants[key] = [key]
    _cur: list[str] = descendants[key]
    for _i in range(len(_cur)):
        if _cur[_i] == val:
            return
    _cur.append(val)


def _is_user_exception_class(gen, name: str) -> bool:
    """Is the compiled struct `name` an exception class (a subclass, however
    indirectly, of `Exception`/`BaseException` or of a known builtin
    exception)? Walked over the compile's own `_struct_bases` table, so
    `class LimitError(Exception)` and `class MyErr(LimitError)` both answer
    True. `_exc_descendants` cannot be used here: it only keys an ancestor a
    builtin exception declares as a parent (`OSError`, `LookupError`, ...) and
    `Exception` itself has no such entry."""
    _bases = getattr(gen, '_struct_bases', None) or {}
    _known = getattr(gen, '_KNOWN_EXCEPTION_NAMES', ())
    _todo = [name]
    _seen: dict = {}
    while _todo:
        _cur = _as_str(_todo.pop())
        if _cur in _seen:
            continue
        _seen[_cur] = True
        for _b in (_bases.get(_cur) or []):
            _b = _as_str(_b)
            if _b in ('Exception', 'BaseException') or _b in _known:
                return True
            _todo.append(_b)
    return False


def _compute_exc_descendants(all_struct_defs: list) -> dict:
    """For each struct name, the sorted LIST of all struct names that transitively
    inherit from it (including itself) — used so a compiled `except
    BaseError:` handler matches any raised subclass of BaseError, not just
    an exact type-tag match (see _gen_stmt_TryStmt's typed-dispatch loop).
    The interpreter gets the equivalent behavior by walking a MojoClass's
    `.bases` chain at catch time (myinterpreter.py's _matches_exc_type);
    the compiled path has no such runtime walk available (dispatch is
    static int comparisons against a fixed tag), so this precomputes the
    same answer once, at compile time, instead. Plain loops and lists, not
    comprehensions and sets: this function is self-compiled."""
    by_name = {}
    for s in all_struct_defs:
        if isinstance(s, StructDef):
            by_name[_as_str(s.name)] = s
    descendants = {}
    for name in by_name:
        descendants[name] = [name]
    for name in by_name:
        s = by_name[name]
        stack = list(getattr(s, 'bases', None) or [])
        seen: list[str] = []
        while stack:
            base_name = _as_str(stack.pop())
            if _exc_name_listed(seen, base_name):
                continue
            seen.append(base_name)
            if base_name in by_name:
                _exc_desc_add(descendants, base_name, name)
                stack.extend(getattr(by_name[base_name], 'bases', None) or [])
    # The BUILTIN exception hierarchy: `except OSError:` must catch a raised
    # `FileNotFoundError` (the runtime raises one for a missing path), and
    # `except LookupError:` a `KeyError`. Static tags are compared by
    # equality, so each builtin ancestor's descendant list has to be listed
    # here -- and a user class deriving from a builtin joins its base's list
    # and every ancestor's.
    for child in _BUILTIN_EXC_PARENT:
        anc = _exc_parent_of(child)
        while anc:
            if anc not in by_name:
                _exc_desc_add(descendants, anc, child)
            anc = _exc_parent_of(anc)
    for name in by_name:
        s = by_name[name]
        stack = list(getattr(s, 'bases', None) or [])
        seen: list[str] = []
        while stack:
            base_name = _as_str(stack.pop())
            if _exc_name_listed(seen, base_name):
                continue
            seen.append(base_name)
            anc = base_name
            while anc and anc in _BUILTIN_EXC_PARENT_OR_ROOT:
                if anc not in by_name:
                    _exc_desc_add(descendants, anc, name)
                anc = _exc_parent_of(anc)
    # Sorted at the end, as the original descendant-list fix had it (and as
    # test_gir_selfhost_worklist_part1_part1 pins): the typed-except consumers
    # sort again before dispatch, but the table itself is sorted, deduplicated
    # lists so no reader has to know insertion order. The b27 rewrite to
    # _exc_desc_add dropped this step; `sorted(<list>)` on a descendant list
    # lowers to mojo_sorted_kind over a MojoList, never mojo_set_sorted.
    # Typed `str` keys and a typed list read: the untyped `for key in
    # descendants: descendants[key]` lowered the subscript to
    # mojo_dict_subscript_int in the compiled compiler and raised
    # `KeyError: None` on every program that defines a class.
    _dkeys: list[str] = []
    for _dk in descendants:
        _dkeys.append(_as_str(_dk))
    for _ki in range(len(_dkeys)):
        _dkey: str = _dkeys[_ki]
        _dlist: list[str] = descendants[_dkey]
        descendants[_dkey] = sorted(_dlist)
    return descendants


def _exc_name_listed(names: list[str], name: str) -> bool:
    for _i in range(len(names)):
        if names[_i] == name:
            return True
    return False

# child -> parent for the builtin exceptions: CPython's full builtin
# hierarchy (`BaseException` is the root; `object` above it is not an
# exception and stays out). Two consumers: `_compute_exc_descendants`
# above (compiled `except` matching) and, mirrored row for row, the
# runtime class-table registration in runtime/fire_runtime.c
# (`_builtin_exc_rows`, which also files `BaseException` under `object`
# and the `IOError` alias under `OSError`) — builtin exception classes
# read as VALUES carry their `_struct_type_id` tag, and the runtime
# table is what answers `isinstance(c, type)` / `issubclass(c, Warning)`
# for such a word, so the two tables must not drift.
_BUILTIN_EXC_PARENT = {
    'Exception': 'BaseException',
    'SystemExit': 'BaseException', 'KeyboardInterrupt': 'BaseException',
    'GeneratorExit': 'BaseException',
    'StopIteration': 'Exception', 'StopAsyncIteration': 'Exception',
    'ArithmeticError': 'Exception', 'AssertionError': 'Exception',
    'AttributeError': 'Exception', 'BufferError': 'Exception',
    'EOFError': 'Exception', 'ImportError': 'Exception',
    'LookupError': 'Exception', 'MemoryError': 'Exception',
    'NameError': 'Exception', 'OSError': 'Exception',
    'ReferenceError': 'Exception', 'RuntimeError': 'Exception',
    'SyntaxError': 'Exception', 'TypeError': 'Exception',
    'ValueError': 'Exception', 'Warning': 'Exception',
    'FileNotFoundError': 'OSError', 'PermissionError': 'OSError',
    'FileExistsError': 'OSError', 'NotADirectoryError': 'OSError',
    'IsADirectoryError': 'OSError', 'TimeoutError': 'OSError',
    'BlockingIOError': 'OSError', 'InterruptedError': 'OSError',
    'ChildProcessError': 'OSError', 'ProcessLookupError': 'OSError',
    'ConnectionError': 'OSError', 'IOError': 'OSError',
    'BrokenPipeError': 'ConnectionError',
    'ConnectionAbortedError': 'ConnectionError',
    'ConnectionRefusedError': 'ConnectionError',
    'ConnectionResetError': 'ConnectionError',
    'KeyError': 'LookupError', 'IndexError': 'LookupError',
    'ModuleNotFoundError': 'ImportError',
    'UnboundLocalError': 'NameError',
    'NotImplementedError': 'RuntimeError', 'RecursionError': 'RuntimeError',
    'IndentationError': 'SyntaxError', 'TabError': 'IndentationError',
    'UnicodeError': 'ValueError', 'UnicodeEncodeError': 'UnicodeError',
    'UnicodeDecodeError': 'UnicodeError',
    'UnicodeTranslateError': 'UnicodeError',
    'ZeroDivisionError': 'ArithmeticError', 'OverflowError': 'ArithmeticError',
    'FloatingPointError': 'ArithmeticError',
    'DeprecationWarning': 'Warning',
    'PendingDeprecationWarning': 'Warning', 'SyntaxWarning': 'Warning',
    'RuntimeWarning': 'Warning', 'UserWarning': 'Warning',
    'FutureWarning': 'Warning', 'ImportWarning': 'Warning',
    'UnicodeWarning': 'Warning', 'BytesWarning': 'Warning',
    'ResourceWarning': 'Warning',
}
# A dict keyed by name (membership by hash of the text), not a set of strings.
_BUILTIN_EXC_PARENT_OR_ROOT = {'OSError': 1, 'LookupError': 1, 'ArithmeticError': 1}
for _k in _BUILTIN_EXC_PARENT:
    _BUILTIN_EXC_PARENT_OR_ROOT[_k] = 1

def _unpack_target_leaf_names(target: str) -> list:
    """Flatten a tuple-unpack target string (`'(a, b)'`,
    `'(a, (b, (c, d)))'`, ... — the exact text _parse_unpack_target
    preserves) into its LEAF variable names.

    `fire_compiler.for_target_names` under the name this module's callers
    already use, and an alias rather than a second walk: this is a
    representation fire_compiler.py OWNS (see its "Unpacking-target
    representation" section), and a second recursion over the same text is
    exactly where the `(a,)` / `(a)` confusion came from — this copy stripped
    the outer parens and recursed unconditionally, so it read a
    parenthesised single NAME as a one-slot group and a 1-tuple as the same
    thing. It is also what knows about the trailing comma."""
    return for_target_names(target)

def _declared_vars_body(stmts: list) -> set[str]:
    """Variables declared in a statement list (does not cross FunctionDef boundaries)."""
    result: set = set()
    for node in stmts:
        if isinstance(node, VarDecl):
            result.add(node.name)
        elif isinstance(node, ForStmt):
            tgt = node.target
            name = tgt if isinstance(tgt, str) else getattr(tgt, 'name', '')
            # Every target shape through the ONE leaf-name reader, with no
            # "is it parenthesised?" test of its own. That test is what this
            # used to do, and it is the reason a 1-tuple `'(a,)'` and a
            # parenthesised name `'(a)'` were indistinguishable here: both
            # took the paren branch and both produced the same one-element
            # set, which happened to be right for NAMES and is why the
            # distinction had to be pushed down to `for_target_is_tuple`
            # rather than fixed here.
            if isinstance(name, str) and name:
                result.update(_unpack_target_leaf_names(name))
            result |= _declared_vars_body(node.body)
        elif isinstance(node, IfStmt):
            result |= _declared_vars_body(node.then_body)
            for _elif in node.elifs:
                result |= _declared_vars_body(_elif[1])
            if node.else_body:
                result |= _declared_vars_body(node.else_body)
        elif isinstance(node, (WhileStmt, WithStmt)):
            result |= _declared_vars_body(node.body)
        elif isinstance(node, TryStmt):
            result |= _declared_vars_body(node.body)
            for h in node.handlers:
                if h.name:
                    result.add(h.name)
                result |= _declared_vars_body(h.body)
            if node.else_body:
                result |= _declared_vars_body(node.else_body)
            if node.finally_body:
                result |= _declared_vars_body(node.finally_body)
    return result
def _c_type_to_cpp(t: str) -> str:
    """Normalize a pythonic ctype name for C++ emission: the bare `'int'`
    and a missing (None) type both mean `int64_t`."""
    if TypeLattice.is_c_int(t):
        t = 'int64_t'
    if t is None:
        return 'int64_t'
    return t


def callable_ctype(params, ret='int64_t', ret_ctype=None, param_ctypes=None):
    """Build a `std::function<R(P...)>` ctype string for a callable slot.

    `params` may be a list of ctypes, a list of `(name, ctype)` pairs, a bare
    ctype string, or `None`; `ret` is the return ctype, with the pythonic
    `'int'` (and a missing type) normalized to `'int64_t'`. `ret_ctype`
    overrides `ret` when the declared return is the int64_t default, and
    `param_ctypes` supplies precomputed ctypes when `params` is an empty
    list (both call conventions the closure factory and the foreign
    callable table use)."""
    if ret_ctype is not None and TypeLattice.is_word(ret):
        ret = ret_ctype
    # Support both calling conventions for flexibility
    if param_ctypes is not None and params == []:
        params = param_ctypes
    if isinstance(params, str):
        params = [params]
    if params is None:
        params = []
    ptypes = []
    for p in params:
        if isinstance(p, (tuple, list)) and len(p) >= 2:
            ptypes.append(_c_type_to_cpp(_as_str(p[1])))
        else:
            ptypes.append(_c_type_to_cpp(_as_str(p)))
    ps = ', '.join(ptypes)
    return f'std::function<{_c_type_to_cpp(_as_str(ret))}({ps})>'


def c_client_callable_ctype(ct):
    """Map a C++-only callable value type to the C runtime word type.

    A callable is boxed as an `int64_t` word in the C runtime
    (`mojo_dyn_call((int64_t)(intptr_t)(callee), ...)`); `std::function<...>`
    is only expressible in cpp coroutine units, where the callable is
    actually invoked through C++ syntax. Imported-function signatures and
    arg temporaries emitted into a C translation unit (the link-mode client,
    extern prototypes) must therefore spell the slot as `int64_t`. Idempotent
    and safe for any non-callable ctype."""
    if isinstance(ct, str) and ct.startswith('std::function<'):
        return 'int64_t'
    return ct


def c_client_sanitize_signature_text(sig: str) -> str:
    """Replace `std::function<...>` parameter/return types in a C signature
    string with the runtime's boxed word type (`int64_t`).

    Used at the C-emission boundary for extern/prototype text that may have
    been derived from a cpp-typed callable slot. A simple non-nested scan is
    sufficient for the `std::function<R(P...)>` shapes this compiler emits.
    """
    if not isinstance(sig, str) or 'std::function<' not in sig:
        return sig
    out = []
    i = 0
    needle = 'std::function<'
    n = len(sig)
    while i < n:
        j = sig.find(needle, i)
        if j < 0:
            out.append(sig[i:])
            break
        out.append(sig[i:j])
        # consume balanced <...> of std::function (no nested templates in our shapes)
        k = j + len(needle)
        depth = 1
        while k < n and depth > 0:
            if sig[k] == '<':
                depth += 1
            elif sig[k] == '>':
                depth -= 1
            k += 1
        out.append('int64_t')
        i = k
    return ''.join(out)


_CPP_CALLABLE_CTYPE = callable_ctype([], 'int64_t')
_CPP_CALLABLE_CTYPE_1ARG = callable_ctype(['int64_t'], 'int64_t')
# The `*args` / `**kwargs` family. C++ cannot subscript a native variadic
# parameter list (`int64_t... a` has no `a[0]`), so a lambda's `*a` / `**k`
# parameter is modeled as a single CONTAINER parameter, mirroring the plain
# (lifted-function) GIMPLE path's convention — `*args` packed into a
# `MojoList *`, `**kwargs` into a `MojoDict *` — and the value's nameable
# declared type is the std::function of that fixed signature. The call-site
# packing (the `mojo_list_new` / `mojo_dict_set_*` IIFE) lives in
# cpp_core's CallExpr declared-callable-local case. `Tools/c-analyzer/
# c_common/fsutil.py`'s `get_files = lambda *a, **k: ...` is the motivating
# occurrence; see bugs/hard/
# the (since-fixed) c_common/fsutil.py compile failure.
_CPP_CALLABLE_CTYPE_STARARGS = callable_ctype(['MojoList *'], 'int64_t')
_CPP_CALLABLE_CTYPE_KWARGS = callable_ctype(['MojoDict *'], 'int64_t')
_CPP_CALLABLE_CTYPE_STAR_KW = callable_ctype(['MojoList *', 'MojoDict *'], 'int64_t')

# Foreign-callable signature table (step 1 of the tables.py plan). Maps a
# callable's qualified name to its declared ctype (from the _CPP_CALLABLE_CTYPE
# family). Used by _infer_param_types to bind a parameter whose default is a
# known foreign callable, instead of the int64_t fallback.
# Extended to optionally carry iterator element ctype for for-loop lowering.
_FOREIGN_CALLABLES = {
    'csv.reader': _CPP_CALLABLE_CTYPE,
    'make_reader': _CPP_CALLABLE_CTYPE,
    '_get_reader_list': _CPP_CALLABLE_CTYPE,
    'os.walk': _CPP_CALLABLE_CTYPE,
    'glob.glob': _CPP_CALLABLE_CTYPE,
    'glob.iglob': _CPP_CALLABLE_CTYPE,
    # Builtin open: modeled as a file-handle-producing callable for
    # callable-valued parameters and context-manager lowering in compiled
    # generator bodies (the tables.py `read_table` `with open(...)` fix).
    'open': _CPP_CALLABLE_CTYPE,
}
_FOREIGN_CALLABLE_ITER_ELEM = {
    'csv.reader': 'MojoList *',
    # os.walk / glob.* yield elements as runtime words/containers; generic
    # iteration over the result is correct without a specific scalar element ctype.
    'os.walk': 'int64_t',
    'glob.glob': 'int64_t',
    'glob.iglob': 'int64_t',
}


def _get_qualified_name(expr):
    """Extract a dotted qualified name from an expression (IdentExpr or MemberExpr chain)."""
    if isinstance(expr, IdentExpr):
        return expr.name
    if isinstance(expr, MemberExpr):
        obj_name = _get_qualified_name(expr.obj)
        if obj_name is None:
            return None
        return obj_name + '.' + expr.member
    return None


def _cpp_lambda_ctype(lam):
    """The callable-value declared ctype for a coroutine-body `lambda`
    literal, or None when the shape is not admitted.

    One source of truth shared by `_cpp_expr`'s own VALUE emission
    (cpp_core) and the AssignStmt first-assignment typing (cpp_async's
    `_cpp_is_callable_value_expr`): the two must agree which shape has
    which nameable type, and this file used to encode that agreement as
    two separately-edited predicates.

    Admitted: no parameters; ONE plain parameter with no default; a bare
    `*args`; a bare `**kwargs`; and the `*args, **kwargs` pair. Everything
    else is None — the emitter refuses honestly rather than guess a
    signature: a plain parameter LEADING a `*args`, a DEFAULT on any
    parameter (filling an omitted argument would need call-site padding
    this emitter does not have), a plain keyword-only parameter, or two
    `*args`/`**kwargs`. The parser records the starred names `*a`/`**k`
    with the prefix, so the C parameter takes the stripped name (`a`/`k`)
    — the one the body references.

    Exception (step 3): a default whose value is a known foreign callable
    (from _FOREIGN_CALLABLES) is admitted.
    """
    def _foreign_callable_qualname(default):
        try:
            if isinstance(default, IdentExpr):
                return _as_str(getattr(default, 'name'))
            if isinstance(default, MemberExpr):
                mems = []
                cur = default
                while isinstance(cur, MemberExpr):
                    mems.append(_as_str(getattr(cur, 'member')))
                    cur = getattr(cur, 'obj')
                if isinstance(cur, CallExpr):
                    try:
                        func = getattr(cur, 'func')
                        if isinstance(func, IdentExpr) and _as_str(getattr(func, 'name')) == '__import__':
                            args = getattr(cur, 'args') or []
                            if args:
                                arg = args[0]
                                if hasattr(arg, 'value'):
                                    mod = _as_str(arg.value)
                                    mems.reverse()
                                    if mems:
                                        return mod + '.' + '.'.join(mems)
                    except Exception:
                        pass
                if isinstance(cur, IdentExpr):
                    mems.append(_as_str(getattr(cur, 'name')))
                    mems.reverse()
                    return '.'.join(mems)
        except Exception:
            pass
        return None

    params = lam.params or []
    _plain = []
    _star = []
    _kw = []
    _foreign_default_ctype = None
    _foreign = _FOREIGN_CALLABLES
    for _p in params:
        _n = _p[0]
        _d = _p[1]
        # `*a`/`**k` cannot have a default, and self-built the slot of one read
        # as present (CPython's `lambda *_: rows` was refused), so it is not read.
        if _d is not None and not (isinstance(_n, str) and _n.startswith('*')):
            # Admit default if it's a known foreign callable (robust extraction)
            _qname = _foreign_callable_qualname(_d)
            if _qname is None:
                _qname = _get_qualified_name(_d)
            if _qname and _qname in _FOREIGN_CALLABLES:
                _foreign_default_ctype = _FOREIGN_CALLABLES[_qname]
                continue  # treat as having no blocking default for shape purposes
            return None
        if isinstance(_n, str) and _n.startswith('**'):
            _kw.append(_n)
        elif isinstance(_n, str) and _n.startswith('*'):
            _star.append(_n)
        else:
            _plain.append(_n)
    if len(params) == 0:
        if _foreign_default_ctype is not None:
            return _foreign_default_ctype
        return _CPP_CALLABLE_CTYPE
    if len(_plain) == 1 and not _star and not _kw:
        if _foreign_default_ctype is not None:
            return _foreign_default_ctype
        return _CPP_CALLABLE_CTYPE_1ARG
    if len(_star) == 1 and not _plain and not _kw:
        if _foreign_default_ctype is not None:
            return _foreign_default_ctype
        return _CPP_CALLABLE_CTYPE_STARARGS
    if len(_kw) == 1 and not _plain and not _star:
        if _foreign_default_ctype is not None:
            return _foreign_default_ctype
        return _CPP_CALLABLE_CTYPE_KWARGS
    if len(_star) == 1 and len(_kw) == 1 and not _plain:
        if _foreign_default_ctype is not None:
            return _foreign_default_ctype
        return _CPP_CALLABLE_CTYPE_STAR_KW
    if _foreign_default_ctype is not None:
        return _foreign_default_ctype
    return None


# Methods that exist ONLY on Python str (never on list/dict/set): a call to
# one is unambiguous evidence its receiver is a string. Read by the parameter
# inference (`infra_infer._infer_param_types`) and by the method dispatch for a
# receiver of unknown kind (emit_methods), so the two cannot disagree.
_STRING_ONLY_METHODS = frozenset({
    'find', 'rfind', 'startswith', 'endswith', 'strip', 'lstrip',
    'rstrip', 'split', 'rsplit', 'splitlines', 'replace', 'lower',
    'upper', 'format', 'isalnum', 'isdigit', 'isspace', 'isupper',
    'islower', 'isalpha', 'zfill', 'capitalize', 'title', 'join',
    'partition', 'rpartition', 'swapcase', 'expandtabs', 'casefold',
    'isidentifier', 'isprintable', 'isnumeric', 'istitle',
})


def is_string_only_method(name: str) -> bool:
    return name in _STRING_ONLY_METHODS


# Builtin-container method names that a word receiver may dispatch to at run
# time (`_WORD_CONTAINER_GUESS_METHODS`'s container arms plus the string and
# sequence methods). A compiled struct is free to define a method with one of
# these names (a field predicate `get`/`count`/`find` returning bool), so a
# static method-return lookup for an ERASED-word receiver must not claim the
# struct's answer while the word might be a builtin container: the two call
# shapes would otherwise disagree about the result's rendering. The search
# family (`find`/`rfind`/`rindex`/`index`) is included because those have a
# real `_lower_str_method` lowering and a boxed receiver used to fall to the
# scalar echo stub (SIGBUS in the self-hosted compiler).
_WORD_CONTAINER_GUESS_METHODS = frozenset((
    'keys', 'values', 'items', 'get', 'pop', 'copy', 'setdefault',
    'append', 'extend', 'sort', 'reverse',
    'add', 'discard',
    'startswith', 'endswith', 'strip', 'lstrip', 'rstrip',
    'split', 'join', 'replace', 'find', 'lower', 'upper',
    'format', 'encode', 'count',
    'index', 'rfind', 'rindex',
))

_BUILTIN_METHOD_NAMES = (
    _WORD_CONTAINER_GUESS_METHODS
    | _STRING_ONLY_METHODS
    | frozenset(_STR_RETURNING_METHODS)
    | frozenset(_LIST_RETURNING_METHODS)
    | frozenset((
        'insert', 'remove', 'clear', 'popitem', 'fromkeys', 'update',
        'union', 'intersection', 'difference', 'symmetric_difference',
        'issubset', 'issuperset', 'isdisjoint', 'difference_update',
        'intersection_update', 'symmetric_difference_update', 'decode',
        'center', 'ljust', 'rjust', 'center', 'translate', 'maketrans',
        'removeprefix', 'removesuffix', 'splitlines', 'rsplit',
        'partition', 'rpartition', 'isidentifier', 'isnumeric',
        'isdecimal', 'isalpha', 'isdigit', 'isalnum', 'isspace',
        'isupper', 'islower', 'title', 'capitalize', 'swapcase', 'zfill',
        'expandtabs', 'casefold', 'bit_length', 'to_bytes',
    ))
)


def is_builtin_method_name(name: str) -> bool:
    return name in _BUILTIN_METHOD_NAMES

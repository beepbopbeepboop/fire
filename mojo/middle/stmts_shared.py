"""Shared middle-end extracted from gimple_gen_stmts.py.

These helpers perform AST analysis / name+type resolution with no
C/GIMPLE emission. The original module keeps the emission paths and
imports this module for the shared pieces.
"""
from __future__ import annotations

from __future__ import annotations
import os
import re
from fire_compiler import IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral, EllipsisLiteral, NoneLiteral, IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr, SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr, ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension, Generator, VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt, ReturnStmt, RaiseStmt, BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt, ImportStmt, FromImportStmt, IfStmt, WhileStmt, ForStmt, FunctionDef, TryStmt, WithStmt, ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt, GlobalStmt, NonlocalStmt, DelStmt, MatchStmt, StructDef, TraitDef, YieldExpr, YieldFromExpr, AwaitExpr, _as_str, _pair_key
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
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _elem_name
from mojo.middle.types import _elem_put
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes

# With-alias naming lives in the light mojo.middle.boundnames module
# (formal imports that directly; this file re-exports so emit_stmts'
# `from mojo.middle.stmts_shared import _with_item_alias_name` keeps working).
from mojo.middle.boundnames import _with_item_alias_name

# The fixed-width integer dtypes whose elements travel as plain int64
# words. Mirrors `_FW_INT_DTYPE_ANN` in mojo/backend_gimple/emit_exprs.py
# (the middle tier cannot import the backend tier; keep the two in step).
# A plain `Int` is deliberately absent: unbounded.
_FW_INT_DTYPE_ANN_MID = frozenset({
    'Int8', 'Int16', 'Int32', 'Int64',
    'UInt8', 'UInt16', 'UInt32', 'UInt64',
})

def _annotation_container_elem_type(gen, ann, ctype: str) -> str | None:
    """`list[T]` / `List[T]` / `set[T]` / `Set[T]` / `tuple[T, ...]`
    annotation → the container's ELEMENT C type (`T`), else None.

    The dict counterpart is `_annotation_dict_val_type` above (which answers
    the SECOND type argument, because a dict's value type is what its reads
    need); this one answers the first, and only for a container whose
    resolved `ctype` really is a list or a set, so a `Dict[K, V]` can never
    be read as "elements are K".

    `int64_t` is never returned for a generic annotation that resolves to
    it: it is the fallback every element read already assumes, so such an
    annotation carries no information and must not overwrite a real
    answer. The exception is a fixed-width integer dtype (`List[Int64]`):
    it resolves to `int64_t` too, but RECORDING it matters -- an
    unrecorded element type routes the subscript to the untyped boxed
    read (dyn-marked, bignum helpers downstream), while the recording
    routes it to the checked int accessor under the annotation's
    contract. A plain `Int` element still declines: unbounded elements
    may be 'I' boxes.

    This is the ONE place the `List[String]`-shaped annotation is turned
    into an element ctype, and there are FOUR paths that can consume a
    binding statement, so all four go through it:

    * `_gen_stmt_VarDecl` with an initializer,
    * `_gen_stmt_VarDecl` with a bracketed declaration and NO initializer
      (real Mojo's "must assign before use" form, bound by a later
      statement),
    * `_gen_stmt_AssignStmt` (the bare annotated spelling the `parts:
      List[String]` rewriter produces),
    * `maybe_stack_alloc_owned_ctor` in `mojo/backend_gimple/emit_infra.py`,
      which swallows a binding statement WHOLE — `kept: List[String] = []`
      takes this path, because `[]` is an empty constructor and the local
      is an ownership candidate — and so runs none of the other three.

    The first three each had the rule written out inline; the fourth had
    no copy at all, and that omission is a silent wrong value: a
    `List[String]` filled only from a callee came back as ints, because
    the element type of a list is otherwise recorded by the `append` sites,
    and a caller that only sees the list through a call has none. The
    inline copies had also drifted — the no-initializer one tested
    `ctype == 'MojoList *'` and so answered for a list but not a set.
    """
    if not (gimple_ctypes.TypeLattice.is_set(ctype) or gimple_ctypes.TypeLattice.is_list(ctype)):
        return None
    # A typed `str` view before any string operation: `ann` arrives
    # unannotated (a str, None or an AST node), and on a bare word the
    # compiled compiler's `'[' not in ann` / `.split` are not string ops.
    if not isinstance(ann, str):
        return None
    _ann: str = _as_str(ann)
    if '[' not in _ann or _ann.startswith('['):
        return None
    _inner = _bracket_inner(_ann)
    if not _inner:
        return None
    _parts = gimple_ctypes._split_top_level_commas(_inner)
    if not _parts:
        return None
    try:
        _et = gen._resolve_type(_parts[0].strip())
    except Exception:
        return None
    if _et and not gimple_ctypes.TypeLattice.is_word(_et):
        return _et
    if _et and _parts[0].strip() in _FW_INT_DTYPE_ANN_MID:
        return _et
    return None

def _bracket_inner(s: str) -> str:
    """The text between `s`'s FIRST `[` and its final `]`. Not
    `s.split('[', 1)[1].rstrip(']')`, which strips EVERY trailing bracket:
    `dict[str,dict[str,tuple[str,int]]]` came apart as
    `str,dict[str,tuple[str,int`, an unbalanced fragment the reference and
    the self-hosted compiler resolved differently."""
    _lb = s.find('[')
    if _lb < 0:
        return s
    if s.endswith(']'):
        return s[_lb + 1:len(s) - 1].strip()
    return s[_lb + 1:].strip()


def _annotation_dict_val_type(gen, ann) -> str | None:
    """`dict[K, V]` / `Dict[K, V]` annotation → the dict's VALUE C type,
    else None. Seeds _dict_val_types so dict.items()/d[k] reads pick the
    right accessor for a string-valued dict (without it, `self._str_pool:
    dict[str, str]` in __init__ left the value type unknown, and the
    self-hosted string-pool loop read the boxed value slot via get_int,
    emitting `static char * <address> = "<address>"` instead of
    `_slit_N = "text"`)."""
    if isinstance(ann, str):
        s = ann.strip()
        if s.startswith('dict[') or s.startswith('Dict['):
            inner = _bracket_inner(s)
            parts = gimple_ctypes._split_top_level_commas(inner)
            if len(parts) >= 2:
                return gen._resolve_type(parts[1].strip())
    return None

def _annotation_dict_nested_val_type(gen, ann) -> str | None:
    """For `dict[K, dict[K2, V2]]` → the inner dict's value C type (`V2`);
    for `dict[K, list[E]]` / `dict[K, set[E]]` → the inner container's
    ELEMENT C type (`E`). So a `field[k]` / `field.get(k, ...)` /
    `field.items()` read one level down carries a real type instead of
    boxing. None otherwise."""
    if isinstance(ann, str):
        s = ann.strip()
        if s.startswith('dict[') or s.startswith('Dict['):
            inner = _bracket_inner(s)
            parts = gimple_ctypes._split_top_level_commas(inner)
            if len(parts) >= 2:
                v = parts[1].strip()
                vbase = v.split('[', 1)[0].strip()
                if vbase in ('dict', 'Dict') and '[' in v:
                    vparts = gimple_ctypes._split_top_level_commas(
                        _bracket_inner(v))
                    if len(vparts) >= 2:
                        return gen._resolve_type(vparts[1].strip())
                if vbase in ('list', 'List', 'set', 'Set', 'frozenset') and '[' in v:
                    eparts = gimple_ctypes._split_top_level_commas(
                        _bracket_inner(v))
                    if len(eparts) == 1 and eparts[0].strip():
                        _e = gen._resolve_type(eparts[0].strip())
                        return _e if _e and not gimple_ctypes.TypeLattice.is_word(_e) else None
    return None

def _iter_ast(n):
    """Return `n` and every AST descendant (attribute + list-attribute
    children), as a list, in the same pre-order sequence a recursive
    `yield`/`yield from` walk would produce. Mirrors gimple_gen_coro._walk.

    Deliberately NOT a generator (it used to be): a `yield`/`yield from`
    function compiles to a REAL stack-switching coroutine in this
    codegen, and this runtime's own docs (runtime/fire_runtime.h) already
    flag that "a coroutine body can't use setjmp/longjmp directly" — the
    C stack frame that ran `setjmp()` for some OTHER try/except elsewhere
    in this compiler's own pipeline no longer exists once a coroutine has
    suspended onto its own separate fiber stack, so a `mojo_raise()`
    firing while this walk is mid-iteration can longjmp across that fiber
    boundary — undefined behavior. Found via bugs/
    commit e8a7135b8: a zip()-nested-
    tuple ValueError (gimple_gen_loops.py's `_gen_for_zip`, meant to be
    caught locally by `_gen_stmt_ForStmt`'s try/except and fall back
    gracefully) instead escaped to the module-level handler ONLY when
    self-hosted — confirmed via lldb that the raise fires from inside
    `__mojo_coro_yield` while this exact function (as a compiled
    coroutine, `__mgco__iter_ast_body`) is suspended mid-walk.

    None of this function's 8 call sites need laziness (each one -
    `for`/list-comp/`sum(1 for ...)`/set-comp - fully consumes the
    result), so building a real list up front with an explicit stack
    avoids the coroutine machinery entirely for this internal walk."""
    result = []
    stack = [n]
    while stack:
        cur = stack.pop()
        result.append(cur)
        d = getattr(cur, '__dict__', None)
        if not d:
            continue
        children = []
        for v in d.values():
            if isinstance(v, list):
                for x in v:
                    if hasattr(x, '__dict__'):
                        children.append(x)
            elif hasattr(v, '__dict__'):
                children.append(v)
        # Push in reverse so children still pop (and thus visit their
        # own full subtrees) in original left-to-right order.
        stack.extend(reversed(children))
    return result

def _seed_genexp_list_narrowing(gen, func_node):
    """Pre-pass: find `name = (<generator expression>)` local assignments
    whose `name` is then consumed EXACTLY ONCE, in an iterating position
    (`for _ in name`, or `... for x in name ...` inside another
    comprehension), and mark `name` for materialisation as a real list.

    A generator expression consumed a single time by a forward iteration is
    semantically identical to the equivalent list comprehension, and the
    scalar codegen model has no lazy-generator-object-in-a-local
    representation. Deliberately conservative: a name read more than once,
    never iterated, or used where laziness matters is left untouched (its
    existing behaviour / honest refusal stands). See
    bugs/COMPILE_FAIL_zipfile___init__.md blocker 3.
    """
    body = getattr(func_node, 'body', None) or []
    # Names the function pins via `global`/`nonlocal` are out of scope.
    pinned = set()
    for n in _iter_ast(func_node):
        if isinstance(n, (GlobalStmt, NonlocalStmt)):
            for nm in (getattr(n, 'names', None) or []):
                pinned.add(_as_str(nm))

    def _assign_target_ids(root):
        out = set()
        for n in _iter_ast(root):
            tgts = []
            if isinstance(n, (AssignStmt, AugAssignStmt, ForStmt)):
                tgts = [n.target]
            elif isinstance(n, MultiAssignStmt):
                tgts = list(getattr(n, 'targets', []) or [])
            for t in tgts:
                if isinstance(t, IdentExpr):
                    out.add(id(t))
        return out

    def _reads_of(root, name, skip_ids):
        return [n for n in _iter_ast(root)
                if isinstance(n, IdentExpr) and n.name == name
                and id(n) not in skip_ids]

    # Flow-ordered scan over the function's TOP-LEVEL statement list: for a
    # `name = (<genexp>)` assignment, the FIRST later sibling that reads
    # `name` must read it exactly once, as a `for`/comprehension iterable.
    for i, stmt in enumerate(body):
        if not (isinstance(stmt, AssignStmt) and isinstance(stmt.target, IdentExpr)
                and _is_genexp(stmt.value)):
            continue
        name = stmt.target.name
        if name in pinned:
            continue
        # `name` must not be a genexp target more than once anywhere.
        if sum(1 for n in _iter_ast(func_node)
               if isinstance(n, AssignStmt) and isinstance(n.target, IdentExpr)
               and n.target.name == name and _is_genexp(n.value)) != 1:
            continue
        narrow_ids = {id(x) for x in _iter_ast(stmt.value)}
        consumer = None
        for later in body[i + 1:]:
            if _reads_of(later, name, narrow_ids):
                consumer = later
                break
        if consumer is None:
            continue
        skip = _assign_target_ids(consumer) | narrow_ids
        reads = _reads_of(consumer, name, skip)
        if len(reads) != 1:
            continue
        the_read = reads[0]
        ok_iter = any(
            isinstance(n, (Generator, ForStmt))
            and getattr(n, 'iterable', None) is the_read
            for n in _iter_ast(consumer))
        if ok_iter:
            gen._genexp_narrow_names.add(name)

def _note_rtobj_binding(gen, name, vtype, val):
    """A local bound to a class made at run time, or to an instance of one, keeps that kind
    (`gen._rtobj_kinds`); any other value rebinding the name drops it, because the name is no
    longer known to hold one."""
    kind = gen._rtobj_kinds.get(('v', val))
    if kind is not None and gimple_ctypes.TypeLattice.is_word(vtype):
        gen._rtobj_kinds[('l', name)] = kind
    else:
        gen._rtobj_kinds.pop(('l', name), None)

def _dict_record_keys(gen, name):
    """The keys a per-name dict record for `name` must live under: the name
    itself AND the word a read of the name currently presents
    (`gen._c_names`' redirect -- `_cname`'s own one-line rule).

    The consumers key their lookup by the OPERAND WORD (`_as_str(lv)` in the
    `==` twin, `_ensure_bool_cond`'s truthiness arm), which for a plain local
    IS the name -- one key suffices there. Under a redirect the presented
    word is a different string: a parameter named `int` is declared under
    `_kw_int` (`_param_safe_name`), so `int = d["f"]; if int:` stored its
    record under `'int'` while consumers presented `_kw_int` -- the
    truthiness arm missed and read the stored False's box as truthy
    (measured 2026-12-13, reference-compiled vs CPython; the repr answered
    correctly through its name second-stage lookup, which hid the gap).
    An `except ... as e:` handler binds through a fresh temp the same
    way; its consumers are word-keyed too, and the handler-forced `char *`
    name's dict-read truthiness now consults the record through an arm that
    precedes the cstr/pointer arms (fixed 2026-12-15; pinned by
    test_dict_read_source_propagation.py test 24).
    Storing under both keys makes the record reachable in both spellings;
    the word-keyed entry simply orphans when a redirect ends (temps are
    never re-presented). Without a redirect the two keys are equal and
    every store/pop below is idempotent."""
    _n = _as_str(name)
    _cn = getattr(gen, '_c_names', None)
    _w = _as_str(_cn.get(_n, _n)) if _cn is not None else _n
    return (_n, _w)

def _dict_record_carried(gen, keys):
    """True when `keys` (from `_dict_record_keys`) names a live entry in
    either per-name dict record -- the name currently holds a recorded
    `d[k]` read's value under one of its spellings."""
    _drsrc = getattr(gen, '_dict_read_src', None)
    if _drsrc is not None and (keys[0] in _drsrc or keys[1] in _drsrc):
        return True
    _dsr = getattr(gen, '_dict_slot_reads', None)
    return _dsr is not None and (keys[0] in _dsr or keys[1] in _dsr)

def _mark_dict_word_unknown(gen, name):
    """Mark `name`'s word as a runtime kind for the consumers that ask
    (`_word_is_maybe_none` for the `is None` / `== None` gate,
    `_dyn_word_locals` for the truthiness arm): the marks a name gets when
    a binding CLEARS a record it carried. Without them the cleared name's
    consumers fall to the plain word compare against the None word `0`,
    so a rebind to the plain word `0` answered `is None` yes (measured
    2026-12-12: `n = d["n"]; n = 0; if n is None:` -- and the call-result
    and augassign spellings of the same rebind). The runtime answers both
    questions by kind (`mojo_word_is_none` / `mojo_truthy_word`), which
    is correct for a plain element word and for the box a carried read
    left behind alike.

    The marks are keyed by every word a read of the name presents
    (`_dict_record_keys`) -- the same pair the RECORDS live under. A
    name-only mark was unreachable for the consumers when the name is
    redirected (`_c_names`): they ask by the presented word. Measured
    2026-12-13 (reference-compiled vs CPython): `def probes(int): int =
    d["n"]; if (int := 0) is None:` printed yes (the plain `0` vs `0`
    word compare -- the walrus operand is not an IdentExpr, so the
    untyped-parameter arm does not cover it), and `int = d["f"]; for int
    in []: pass; if int:` printed truthy (the stale box's address read
    by the raw `!= 0`). The runtime answers both correctly once the
    presented word is marked."""
    _keys = _dict_record_keys(gen, name)
    gen._word_mark_maybe_none(_keys[0])
    gen._dyn_word_locals.add(_keys[0])
    if _keys[1] != _keys[0]:
        gen._word_mark_maybe_none(_keys[1])
        gen._dyn_word_locals.add(_keys[1])

def _note_dict_read_src(gen, name, val):
    """`name` is being bound to the lowered value word `val`: BOTH per-name
    dict records travel with the copy, and a binding that is NOT a recorded
    read CLEARS them, so a stale record can never re-read an entry the name
    has moved off.

    The two records are the subscript reads' pair of facts about the same
    read. `_dict_read_src` (`_record_dict_read_src`'s (dict, key, key
    ctype) pair) is the GATE the consumers -- the None-identity and
    double-equality arms (`_lbt_boxed_none_compare`, the `==` twin), the
    `not` arm and `_ensure_bool_cond`'s truthiness arm -- test to know the
    word is a `d[k]` read of runtime kind; they then ask the runtime about
    the word the read ALREADY produced (`mojo_word_is_none` / `mojo_box_eq` /
    `mojo_truthy_word`), which carries the value's kind, rather than re-reading
    the entry (a re-read answers the entry's CURRENT value, so a mutation
    between the read and the consumption changed the answer -- measured
    2026-12-14).
    `_dict_slot_reads` (`_mark_unknown_dict_value`'s (dict, key, key kind))
    is the same gate for repr/stringify, which likewise render the word by its
    own kind (`mojo_repr_word` / `mojo_repr_boxed`) instead of re-reading the
    slot. Unpropagated, the read-source record stayed on the subscript's own
    temp -- correct for the direct shape (`if d[k]:`, the containers/18
    family) and wrong for every name the read was bound to: the boxed
    accessor answers a kind-1/3/4 slot (double, bool, None) with a BOX,
    whose address is non-zero, so `x = d[k]; if x:` read a stored False as
    truthy and `x = d[k]; if x is None:` read a stored None as "not None"
    (measured 2026-12-12, reference-compiled vs CPython; the tuple-unpack
    binding via `_assign_target` was the same gap). The sibling
    `_dict_slot_reads` record was propagated by an inline block next to this
    call for the same reason -- which is why the repr of the same read was
    always correct; the two blocks are now this one implementation, each
    table propagating or clearing on its own membership test (the tables
    are recorded at slightly different subscript sites, so one read can be
    in one and not the other). One implementation, every binding site.
    Both records are keyed by the name AND by the word a read of it
    presents (`_dict_record_keys`): under an `_c_names` redirect (a
    C-keyword parameter's `_kw_` spelling) the consumers present the
    redirect, not the name, and a name-only key was unreachable there
    (measured 2026-12-13: `def probes(int): int = d["f"]; if int:` read
    the box's address as truthy while the repr -- which has a name
    second-stage lookup -- answered correctly).

    A binding that CLEARS a record the name carried also marks the name's
    word unknown (`_mark_dict_word_unknown`): the clear alone left the
    `is None` consumer on its plain word compare against the `0` None
    word, so `n = d["n"]; n = 0; if n is None:` (likewise a call-result
    rebind, an augassign to `0`, and a `with ... as n` binding `0`)
    answered yes where CPython says no -- measured 2026-12-12. A binding
    that PROPAGATES a fresh read needs no mark (the read-source arm answers
    those consumers off the word the read produced, which carries its kind)."""
    _keys = _dict_record_keys(gen, name)
    _drsrc = getattr(gen, '_dict_read_src', None)
    _carried = _dict_record_carried(gen, _keys)
    _propagated_src = _drsrc is not None and _as_str(val) in _drsrc
    if _drsrc is not None:
        _k = _as_str(val)
        if _k in _drsrc:
            for _key in _keys:
                _drsrc[_key] = _drsrc[_k]
        else:
            for _key in _keys:
                _drsrc.pop(_key, None)
    _dsr = getattr(gen, '_dict_slot_reads', None)
    if _dsr is not None:
        if val in _dsr:
            for _key in _keys:
                _dsr[_key] = _dsr[val]
        else:
            for _key in _keys:
                _dsr.pop(_key, None)
    if _carried and not _propagated_src:
        _mark_dict_word_unknown(gen, name)

def _note_dict_rebind(gen, name):
    """`name` is being rebound by a site whose value is not a lowered
    expression word -- a for-loop target (or a comptime-for target, or a
    `with ... as` starred slot), bound to iteration elements / a fresh
    remainder list the binding machinery reads inside the loop. Neither
    record can survive the rebind: the name's value from the loop on is an
    element of whatever the iterable holds, never a copy of a recorded
    `d[k]` read, so both are CLEARED here -- the one point in
    `_gen_stmt_ForStmt` before any path binds, which covers every for path
    and leaves any record the path itself makes for element reads (made
    after this) standing; `_gen_stmt_ComptimeForStmt`'s entry is the same
    one point for its arms. The consumers then answer off the name's own
    word through the marks the loop machinery already sets for a target
    (`_dyn_word_locals`, the boxed/slot-kinds marks) -- the same arms an
    unrecorded for-target takes. Both records are cleared under the name
    AND under the word a read of it presents (`_dict_record_keys`) -- a
    rebind inside an `except ... as e:` handler presents the bound temp.

    Measured 2026-12-12 (reference-compiled vs CPython, this worktree):
    the un-cleared record made `x = d["f"]; for x in [1, 2]: pass; if x:`
    print the re-read entry (falsy) where CPython prints the element's
    answer (truthy), and `print(x)` after the loop printed the entry
    instead of the element; the same staleness broke `not`, `==` and
    `is None` after the loop, and every consumer plus the repr after an
    augmented-assignment rebind (`z = d["f"]; z += 1` printed False for 1,
    the `mojo_add_words` result being correct on the word).

    A name that CARRIED a record gets the MAYBE_NONE mark before the clear:
    its current word may be a box (the recorded read's value -- a kind-1/3/4
    slot answers with a BOX) that a loop which never runs leaves in place,
    and the `is None` / `== None` consumers must ask that box's kind. The
    dyn marks the loop machinery sets for a target are deliberately excluded
    from the None-identity gate (an erased pointer's NULL IS None while a
    container slot's None is the shared box -- see
    `_lbt_boxed_none_compare`'s NOTE), so without the mark the stale box
    word-compared "not None" (measured: `n = d["n"]; for n in []; if n is
    None:` printed no where CPython says yes). MAYBE_NONE is the narrow mark
    for exactly that question, and `mojo_word_is_none` answers a plain
    element word "not None", so the mark is correct for a loop that runs and
    one that does not."""
    _keys = _dict_record_keys(gen, name)
    _drsrc = getattr(gen, '_dict_read_src', None)
    _dsr = getattr(gen, '_dict_slot_reads', None)
    if _dict_record_carried(gen, _keys):
        # The generic for path already declares its target a word of unknown
        # kind (`_dyn_word_locals`, so the truthiness arm asks
        # `mojo_truthy_word`); the range/zip paths do not, and their raw
        # `!= 0` read the stale box as truthy (measured: `x = d["f"]; for x
        # in range(0): pass; if x:` printed truthy for the stored False).
        # A recorded name gets the same marks the generic path gives every
        # target -- the name's value from here on is an element or the old
        # box, a runtime kind in both cases (see `_mark_dict_word_unknown`,
        # which marks the name AND the word a read of it presents).
        _mark_dict_word_unknown(gen, name)
    if _drsrc is not None:
        for _key in _keys:
            _drsrc.pop(_key, None)
    if _dsr is not None:
        for _key in _keys:
            _dsr.pop(_key, None)

def _assign_target(gen, tgt, et, ev):
    """Assign a lowered value (et, ev) to one unpack target, which may be a
    plain name or a nested tuple (e.g. (a, b), (c, d) = ...). Recurses for
    nested tuples by indexing the inner iterable."""
    if isinstance(tgt, gimple_ctypes.IdentExpr):
        if (gen._in_toplevel_gen and tgt.name not in gen.var_types
                and tgt.name in gen._global_var_types):
            # A module-level unpacking (`A, B = ...` at the top level) binds
            # module GLOBALS: `_write_dest` routes the store to the globals
            # struct, and a `_toplevel` local of the same name would only
            # shadow nothing. The value is coerced to the field's own C type.
            # The owner-first destination type (one rule for every store; see gimple_codegen).
            _gdt = gen._global_dst_ctype(tgt.name)
            gen._safe_coerce_emit(et, _gdt, ev, gen._write_dest(tgt.name))
            return
        if tgt.name not in gen.var_types:
            hint = gen._inferred_var_types.get(gen.current_func_name, {}).get(tgt.name) \
                if hasattr(gen, '_inferred_var_types') else None
            # `or 'int64_t'` fallback: an unpack element whose real type could
            # not be resolved arrives as '' here, and declaring a local with
            # the EMPTY type produced `a = ()_t5;` (an empty cast — not even
            # valid C) at the later assignment. Repro:
            # std/test/builtin/test_int.mojo's `var a, b = divmod(7, 3)`.
            #
            # The hint is a FALLBACK, not an override. `_inferred_var_types`
            # says int64_t for any local whose type nothing proved, and it
            # used to beat the slot read's real answer: `cfg, m = build(...)`
            # declared `int64_t cfg`, so the correctly-typed `Config *` slot
            # value was immediately coerced back through `(void *)` to
            # int64_t, and the next `cfg.d_model` assigned a bit pattern into
            # a `Config *` — which GIMPLE rejects outright ("internal
            # compiler error: in build2, at tree.cc:5208"). The hint's own
            # purpose is upgrading a target off the int64_t default, so it
            # must yield to any type that is not the default itself.
            _decl_t = et if et and not gimple_ctypes.TypeLattice.is_int_word(et) else (hint or et or 'int64_t')
            gen._declare_var(tgt.name, _decl_t)
        # A `None` / `False` / `True` / NULL-string slot read out of a
        # kind-mixed tuple is a BOX, a non-zero heap cell, but the local that
        # receives it is a plain word whose consumers (`x is None`, `if x:`,
        # `x or d`, a parameter test in the callee) read it as 0 / 1. Bind the
        # plain word and leave every other box as it was (a double or a string
        # keeps its kind). The compiled compiler's own `is_generator, ids =
        # _detect_generator(body)` bound a False box, so every function it
        # parsed was a generator; `for pn, pt in params: self._param_ctype(pn,
        # pt, s)` handed an unannotated parameter's None annotation to
        # `strdup` as a "type".
        #
        # `_word_bind_box`, not `_word_may_be_box`: the unbox is this NAME's
        # representation decision, and a box that arrived through a plain copy
        # does not make it (see `mojo/middle/valueinfo.py`'s bind/read split).
        _keep_none_box = (_as_str(tgt.name) in getattr(gen, '_tuple_none_targets', ()))
        if _keep_none_box and gimple_ctypes.TypeLattice.is_word(et):
            # An unpack slot whose kind is `none` IS the shared None box; the
            # generic `mojo_unbox_plain` below would flatten it to 0.
            gen._word_mark_tagged(_as_str(tgt.name))
            gen._word_mark_boxed(_as_str(tgt.name))
            gen._dyn_word_locals.add(_as_str(tgt.name))
        elif gimple_ctypes.TypeLattice.is_word(et) and gen._word_bind_box(ev):
            _un = gen._new_temp('int64_t')
            # A boxed element read out of a kind-carrying container keeps its
            # None as the shared None box (`_tuple_elem_value` flags those
            # reads); every other bind flattens as before. See
            # `mojo_unbox_keep_none`.
            _unbox_fn = ('mojo_unbox_keep_none'
                         if _as_str(ev) in getattr(gen, '_keep_none_unbox_vals', ())
                         else 'mojo_unbox_plain')
            gen._rt_into(_un, _unbox_fn, [f"{ev}"])
            if gen._word_is_dyn(ev):
                gen._word_mark_dyn(_un)
            gen._word_mark_boxed(_un)
            # A tagged word stays tagged through the bind: the local holds the
            # same box, and the arithmetic/comparison selectors key off
            # `_tagged_word_vals` to read it by kind. Without this a call
            # result bound to a name (`l = eval_const(x)`) was boxed for
            # printing but read as a plain integer by `l + r`. The NAME is
            # recorded too, not just the temp: a later read of a plain local
            # lowers to the name itself, so a temp-only marker never reached
            # the operand (`a = f(0); print(a * 2)` printed the box address).
            if gen._word_is_tagged(ev):
                gen._word_mark_tagged(_un)
                if (isinstance(tgt, IdentExpr)
                        and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, _as_str(tgt.name), 'int64_t'))):
                    _tn = _as_str(tgt.name)
                    gen._word_mark_tagged(_tn)
                    gen._word_mark_boxed(_tn)
            ev = _un
        gen._track_pointer_actual_type(tgt.name, _elem_name(gen.var_types[tgt.name]), ev, et)
        gen._safe_coerce_emit(et, _elem_name(gen.var_types[tgt.name]), ev, gen._write_dest(tgt.name))
        # A word of unknown kind landing in an int64_t local: the local is
        # that word now (see `_dyn_word_locals`).
        if gen._word_is_dyn(ev) and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, tgt.name)):
            gen._dyn_word_locals.add(tgt.name)
        else:
            gen._dyn_word_locals.discard(tgt.name)
        # Both per-name dict records (the slot-read mapping and the
        # read-source pair) propagate-or-clear at this binding: see the
        # helper's docstring.
        _note_dict_read_src(gen, tgt.name, ev)
        _note_rtobj_binding(gen, tgt.name, et, ev)
        # A `MojoBoundMethod *` value stored into a local whose declared C
        # type is NOT `MojoBoundMethod *` (a var-type-inference join with
        # another branch's plain fn-pointer / lambda value collapsed it to
        # `void *`/`int64_t`, e.g. `if c: f = lambda: 42 else: f =
        # self.tell`). A later `f()` must dispatch dynamically: a bound
        # method needs `self` re-supplied, a plain fnptr must not. Record
        # the name so _lower_call routes it through mojo_maybe_bound_call_N.
        if gimple_ctypes.TypeLattice.is_bound_method(et) and not gimple_ctypes.TypeLattice.is_bound_method(gimple_ctypes._var_of(gen, tgt.name)):
            gen._bm_tainted_locals.add(tgt.name)
            _brt = gen._bound_method_ret_types.get(ev)
            if _brt:
                gen._bound_method_ret_types[tgt.name] = _brt
    elif isinstance(tgt, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)):
        # A list-pattern target (`[a] = ...` / `[a, b] = ...`) is
        # semantically identical to the tuple-pattern spelling (`a, = ...`
        # / `a, b = ...`) — same `.elements` shape, same unpack — so it
        # shares this branch exactly rather than a parallel implementation.
        # ev is itself an iterable; view it as a MojoList* and unpack by
        # index. DESIGN.html R1/R5: shares _materialize_as_list with all()/
        # any()/enumerate()/*.join() - `a, b = some_dict` is real Python
        # (unpacks the dict's keys), not just an ambiguous boxed handle.
        lp = gen._materialize_as_list(et, ev)
        for i, sub in enumerate(tgt.elements):
            idx64 = gen._cast('int64_t', f"{i}")
            elem_type = gen._elem_of(lp)
            suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, lp))
            set_et = elem_type if elem_type != 'unknown' else 'int64_t'
            sev = gen._rt_call(set_et, f"mojo_list_get_{suf}", [lp, f"{idx64}"])
            # No element record for the unpacked value at all: each slot is a
            # word whose kind only the runtime knows (`r, p, m = TABLE[k]`
            # over a dict of tuples, `m` a str or None).
            if (gimple_ctypes.TypeLattice.is_word(set_et) and gen._elem_types.get(lp) is None
                    and lp not in gen._tuple_slot_types
                    and lp not in gen._nested_elem_types):
                gen._word_mark_dyn(sev)
            gen._assign_target(sub, set_et, sev)
    elif isinstance(tgt, (gimple_ctypes.MemberExpr, gimple_ctypes.SubscriptExpr)):
        # `obj.a, obj.b = t` / `d[k], x = t`: an attribute or item slot as an
        # unpack target. There was no arm for either, so the slot was READ out
        # of the tuple and then silently dropped -- the store never happened.
        # The compiled compiler is built on exactly this shape
        # (`gen.var_types, gen._elem_types, ... = _saved` restores the type
        # tables after every hermetic scan in resolve_shared), so every scan
        # left them pointing at a pooled scratch dict that the next scan
        # reused, and type facts leaked between unrelated functions.
        #
        # The value is bound to a fresh local and the ordinary single-target
        # assignment does the store, so every rule that path applies to an
        # attribute/item write (struct field coercion, dict setters, global
        # routing, ownership) applies here unchanged instead of being
        # re-implemented for the unpack case.
        # The translation-unit counter the self-shadowing loop targets use
        # (`_shadow_seq_box`): one monotonic sequence, so a name minted here
        # can never collide with another in the same function.
        gen._shadow_seq_box[0] += 1
        _tmp = f"_unpk{gen._shadow_seq_box[0]}"
        _tt = et if et else 'int64_t'
        gen._declare_var(_tmp, _tt)
        gen._safe_coerce_emit(et, _elem_name(gen.var_types[_tmp]), ev, gen._write_dest(_tmp))
        if gen._word_is_dyn(ev) and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, _tmp)):
            gen._dyn_word_locals.add(_tmp)
        if ev in gen._elem_types:
            _elem_put(gen, _tmp, gen._elem_types[ev])
        gen._gen_stmt_AssignStmt(gimple_ctypes.AssignStmt(
            target=tgt,
            value=gimple_ctypes.IdentExpr(name=_tmp, line=getattr(tgt, 'line', 0)),
            line=getattr(tgt, 'line', 0)))

def _is_except_as_member_target(gen, obj_node) -> bool:
    """True when `obj_node` (a MemberExpr's `.obj`) is a bare identifier
    currently bound by an enclosing `except <ExcType> as <name>:` clause
    — see `self._except_as_names`'s own docstring. Deliberately keyed off
    this SYNTACTIC fact (which name was introduced by an except-as
    binding), not the receiver's C type (`char *`), so this can never
    accidentally match an ordinary string variable that merely happens
    to share a name — an ordinary string is never added to
    `_except_as_names` in the first place. See bugs/hard/
    commit 272f268b2's "Residual gap"
    section for why the type-keyed alternative was rejected."""
    return (isinstance(obj_node, gimple_ctypes.IdentExpr)
            and obj_node.name in gen._except_as_names)

def _narrow_key_for_expr(gen, e) -> str:
    """The `_narrowed_exprs` key for an expression the compiler can track
    across an `isinstance` guard — an IdentExpr, or a MemberExpr whose base
    is an IdentExpr (`node.target`, `self.x`). "" for anything else."""
    if isinstance(e, gimple_ctypes.IdentExpr):
        return f'i:{e.name}'
    if (isinstance(e, gimple_ctypes.MemberExpr)
            and isinstance(e.obj, gimple_ctypes.IdentExpr)):
        return f'm:{e.obj.name}.{e.member}'
    return ''

def _isinstance_narrow_struct(gen, type_arg) -> str:
    """If `type_arg` names a single struct known to this codegen (a bare
    `IdentExpr('IdentExpr')` or the `gimple_ctypes.IdentExpr` MemberExpr
    spelling this codebase uses), return that bare struct name, else "".
    A tuple of types yields "" (no single type to narrow to)."""
    tn = ''
    if isinstance(type_arg, gimple_ctypes.IdentExpr):
        tn = type_arg.name
    elif (isinstance(type_arg, gimple_ctypes.MemberExpr)
          and isinstance(type_arg.obj, gimple_ctypes.IdentExpr)):
        tn = type_arg.member
    if tn and tn in gen.struct_field_types:
        return tn
    return ''

def _collect_isinstance_narrowings(gen, cond, out: list) -> None:
    """Walk `cond` for `isinstance(E, Struct)` tests (bare, or joined by
    `and`) and append (narrow_key, 'Struct *', E) for each trackable E."""
    if isinstance(cond, gimple_ctypes.BinaryOp) and cond.op == 'and':
        gen._collect_isinstance_narrowings(cond.left, out)
        gen._collect_isinstance_narrowings(cond.right, out)
        return
    if (isinstance(cond, gimple_ctypes.CallExpr)
            and isinstance(cond.func, gimple_ctypes.IdentExpr)
            and cond.func.name == 'isinstance'
            and len(cond.args) == 2
            and not gen._locally_binds_name('isinstance')):
        key = gen._narrow_key_for_expr(cond.args[0])
        sn = gen._isinstance_narrow_struct(cond.args[1])
        if key and sn:
            # `_MojoFloat8Value` is a float8 box word, not a struct pointer: the
            # narrowed value is the word (emit_calls._lower_float8_value_box).
            if sn == '_MojoFloat8Value':
                out.append((key, 'int64_t', cond.args[0]))
            else:
                out.append((key, sn + ' *', cond.args[0]))

def _handler_exc_name(gen, h) -> str:
    if h.exc_type is None:
        return None
    # `except (A, B):` stores a list of type-name strings; use the first
    # as the representative name (typed/bare classification, binding
    # type). The full OR-match across all types is done via
    # _handler_exc_all_names in the dispatch loop.
    if isinstance(h.exc_type, list):
        if len(h.exc_type) > 0:
            return h.exc_type[0]
        return None
    if hasattr(h.exc_type, 'name'):
        return h.exc_type.name
    if isinstance(h.exc_type, str):
        # Step I (create_task/Task/TaskGroup/RaisingTask project):
        # real Mojo's `except e:` idiom — a BARE identifier with no
        # `as` — means "catch anything, bind it to e" (there is no
        # Python-style class named "e" being referenced; Mojo's
        # grammar reuses the same "type or name?" position Python's
        # `except <expr>:` uses, but a bare lowercase identifier that
        # ISN'T a real, known exception type is conventionally the
        # bind-all shorthand instead — confirmed via a hand repro
        # against this project's own interpreter: `except e: print(e)`
        # after `raise Error(...)` silently never caught anything
        # before this fix, exactly mirroring the bug this method's own
        # bare-string branch had). fire_compiler.py's parser has no
        # symbol table at parse time, so it can't distinguish these
        # up front — it always stores a bare identifier in `exc_type`
        # (see _parse_try's "the common case is a single ... exception
        # type" comment) — so the distinction has to be made HERE,
        # where struct_field_types/_KNOWN_EXCEPTION_NAMES are actually
        # available: only a name _is_exc_class_name confidently
        # recognizes as a real exception type (a builtin like
        # ValueError, or a user-defined struct) is treated as a real
        # type at all; anything else (test_raising_asyncrt.mojo's own
        # `except e:`/`except caught_err:`-style handlers) is
        # reported as untyped (None) here, which _gen_stmt_TryStmt's
        # typed/bare classification then correctly treats as a
        # catch-all — see _emit_except_handler's own mirrored fix for
        # the BINDING half of this (the name still needs to reach the
        # handler body as a real local, which `handler.name` alone
        # doesn't carry for this shape).
        if not gen._is_exc_class_name(h.exc_type):
            return None
        return h.exc_type
    return None

def _handler_name_text(x) -> str:
    """`x` (an `ExceptHandler.name`) as text, '' for an absent name. The `isinstance`
    is the only None test that holds on the compiled path (see `_handler_bind_name`)."""
    if isinstance(x, str):
        return x
    return ''


def _handler_bind_name(gen, h) -> str:
    """The real local variable name this handler's body should bind the
    caught exception to, or '' if it doesn't bind one at all. Usually
    just `h.name` (an explicit `except ... as e:`) — but Mojo's `except
    e:` idiom (a bare identifier, no `as`) parses the name into
    `h.exc_type` instead (fire_compiler.py has no symbol table at parse
    time to tell "real type" and "bind-all name" apart — see
    _handler_exc_name's own docstring for the full rationale), so when
    `h.name` is empty but `h.exc_type` is a string _handler_exc_name
    does NOT recognize as a real exception type, THAT string is the
    intended bind name instead."""
    # `_handler_name_text`, not `if h.name:`: a nameless handler stores None in the
    # `str` field, which the self-hosted compiler holds as the None BOX behind a
    # non-null `char *` -- truthy, so every nameless handler took the named-binding
    # branch and lost its `mojo_exc_free` (flow/14, 15, 18, funcs/20, min/try_except).
    _nm: str = _handler_name_text(h.name)
    if _nm:
        return _nm
    if isinstance(h.exc_type, str) and gen._handler_exc_name(h) is None:
        return h.exc_type
    # '' (not None): `-> str` returning None self-hosts as a non-null garbage
    # `char *`, so the caller's `if bind_name:` took the named-binding branch
    # for a nameless handler and skipped the nameless-handler `mojo_exc_free`
    # (params/08, funcs/20).
    return ''


# ---------------------------------------------------------------------------
# Dependencies extracted with the shared API (originally gimple_gen_stmts.py)
# ---------------------------------------------------------------------------

# --- dependency _is_genexp (from gimple_gen_stmts.py) ---
def _is_genexp(node) -> bool:
    return isinstance(node, Comprehension) and node.kind == 'generator'


# ---------------------------------------------------------------------------
# Dependencies extracted with the shared API (originally gimple_gen_stmts.py)
# ---------------------------------------------------------------------------


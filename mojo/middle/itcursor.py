# The resumable-iterator CURSOR: one registry, one set of accessors.
#
# `it = iter(<container>)` is a real single-pass iterator in Mojo/Python, and
# modelling it as a bare identity (the container, re-scanned from element 0 on
# every use) is wrong in a way no later pass can repair. So the binding lowers
# to the container plus a companion `int64_t` cursor temp, and every later use
# of that local — `next(it)`, `next(it, default)`, `for x in it:`, `len(it)`,
# `it.__next__()`, `[... for x in it]` — has to agree about what that cursor
# means.
#
# It is here, in the middle tier, because there are SIX such consumers spread
# over four back-end files (`emit_stmts` binds it; `emit_calls` reads it three
# ways; `emit_loops` reads it once; `emit_infra` reads it once), and
# `emit_infra` — which owns the registry's own creation in `_reset_func` —
# IMPORTS `emit_calls`, so it cannot be imported back. A helper in any back-end
# file would therefore have to be duplicated or reached through a cycle. Every
# read of `gen._list_iter_cursor` outside this module goes through these
# functions, which is what keeps the length, the element read, and the
# exhaustion test from drifting apart.
#
# The record. `gen._list_iter_cursor[cname]` is a dict with:
#
#   'kind'   'list' | 'span' — the container's storage, and nothing else. It
#            selects the element READ below; it is not a general tag, and a
#            third kind is not expected: every container this codegen gives a
#            real length AND a real indexed read is either a `MojoList *`
#            (the runtime's `mojo_list_len` / `mojo_list_get_*`) or a struct
#            with the `{_data, _len}` sugar shape the tree already recognises
#            in `emit_calls._struct_data_field` (Span, StringSlice, and the
#            stdlib's own byte-buffer structs).
#   'src'    the C expression holding the container (always a local's name).
#   'cursor' the `int64_t` temp: the index of the next UNCONSUMED element.
#   'full'   a C expression for the container's TOTAL length, read at BIND
#            time rather than at each use. Caching it is not an optimization:
#            a `for` loop body may append to the very container it is
#            iterating, and re-reading `mojo_list_len` per condition would then
#            walk into the appended tail — a different (and silently
#            different-answer) program.
#   'elem'   the element's C type, or None when nothing tracked one (a raw
#            byte buffer), in which case reads are byte/int-shaped.
#   'data'   for 'span', the `(field, ctype)` of the `_data`/`data` sugar
#            field; absent for 'list'.
#   'vct'    the C type ONE ELEMENT reads as — what `next(it)` returns and what
#            a `for` target is declared. Derived once, from 'elem', so the
#            consumers cannot each compute a different answer.
#
# Self-host note, because it is a constraint on this file and not a style
# preference: the self-hosted compiler compiles this source, so nothing here
# may be a generator, a default argument, or a name whose value came out of a
# `set` iteration. Every value interpolated into an f-string is therefore
# hoisted into a local and passed through `_as_str` first — the boxed-name
# hazard the back-end files spell out at length (e.g.
# `_compr_list_loop`'s "the returned temp NAME is erased to int64_t on the
# self-hosted path").
from __future__ import annotations

import mojo.middle.types as gimple_ctypes
import mojo.middle.exprtypes as gimple_exprtypes
from fire_compiler import _as_str, _as_dict


def has_cursor(gen, cname) -> bool:
    """True when `cname` has a cursor record. THE test callers must use:
    `cursor_for(...) is not None` does not compile to a None test on the
    self-hosted path -- `cursor_for`'s return is typed `MojoDict *` there
    and the None answer is the shared None BOX cast to that pointer, so
    the pointer test is always true and `remaining` subscripted the box
    (`KeyError: 'full'` on the first plain `len(args)` the stage-2 binary
    lowered). Membership on the registry dict answers the same question
    with a real _Bool on both paths (the `_bare_list_is_single_pass`
    precedent)."""
    _all = _as_dict(getattr(gen, '_list_iter_cursor', None) or {})
    return cname in _all


def cursor_for(gen, cname):
    """The cursor record for a C name, or None when it is not a cursor local.
    Callers gate on `has_cursor` (see its docstring for why a None-test on
    this result does not survive compilation); this None answer is for
    the reference path and for guarded fetches.

    The record is handed back through `_as_dict`: a `dict.get(k)` with no default
    on an untyped value domain is the BOXED read in the compiled compiler, and
    `remaining`/`read_at` subscript the record as a dict. Handed on boxed, the
    box's magic word was read as the dict header (`mojo_dict_subscript_boxed`
    crashed on 0x4d4a424f58311b01 compiling `len(it)`). Membership first,
    so a missing name never reaches the boxed read at all."""
    _all = _as_dict(getattr(gen, '_list_iter_cursor', None) or {})
    # Membership, not `.get()` + `is None`: on the self-hosted path a
    # `.get()` miss on an untyped value domain hands back the boxed None
    # (a nonzero word), so `_rec is None` is false, `_as_dict` of the box
    # is a null dict pointer, and `remaining` then KeyErrors on
    # `rec['full']` for an ordinary `len(<list>)` (lldb: rec=0x0 at
    # itcursor.py:179 from _lower_builtin_len). Dict membership hashes
    # the key text on both paths, so it agrees with the registry's own
    # stores.
    if cname not in _all:
        return None
    _rec = _all.get(cname)
    return _as_dict(_rec)


def slot_ctype(elem):
    """The C type one element of element-type `elem` reads as. `None` (nothing
    tracked), a `void` element and the two special representations all land
    somewhere this codegen can hold: a byte buffer with no tracked element type
    reads as `int64_t` per element, exactly the reading `_lower_subscript`'s
    struct-pointer arm has always given such a span. The split between the
    representations lives in `read_at`, not here."""
    if gimple_ctypes.TypeLattice.is_double(elem):
        return 'double'
    if gimple_ctypes.TypeLattice.is_cstr(elem):
        return 'char *'
    if gimple_ctypes.TypeLattice.is_bool(elem):
        # A bool list stores its elements as the shared 0/1 int word, but
        # the element's SEMANTIC type is `_Bool`: keeping it here is what
        # lets `next(it)` (and a for/comprehension over the cursor) hand a
        # bool to print/repr instead of losing the kind to the raw word.
        return '_Bool'
    # Container elements (pair-lists from enumerate/zip, nested lists/dicts)
    # store their pointer as an int64_t word; the cursor must present them
    # typed as the container, not as a bare integer.
    if elem and ('MojoList *' in elem or 'MojoDict *' in elem or
                 'MojoSet *' in elem or 'MojoBytes *' in elem or
                 'MojoStr *' in elem or gimple_ctypes.TypeLattice.ends_in_star(elem)):
        return elem
    return 'int64_t'


def element_ctype(rec):
    """The C type one element of this cursor reads as."""
    return rec.get('vct') or 'int64_t'


def read_at(gen, rec, idx):
    """`(vct, c_expr)` for the element at `idx`, WITHOUT emitting anything.

    The caller owns the emission because `next()` needs the read inside one
    basic block with its own result temp, while a `for` loop reads directly
    into its target. Both ask this one question, so they cannot answer it
    differently.

    A 'list' cursor reads through the runtime's per-slot accessor, whose
    SUFFIX carries the element's representation — the same `list_suffix`
    choice `_lower_next_iter_cursor` and `_gen_for_iter_cursor` each used to
    make separately. A 'span' cursor reads through the tree's own
    `_mojo_at_<T>` scaled-arithmetic helper and dereferences it, registering
    the element type so the helper is emitted: the same two steps
    `_lower_subscript`'s struct-pointer arm already performs for `span[i]`, so
    no second pointer-arithmetic convention is introduced here. An untracked
    span element falls back to the `_data` field's own C element type, which
    for a byte buffer is `char`.
    """
    vct = element_ctype(rec)
    if rec.get('kind') == 'span':
        _data = rec['data']
        _src = _as_str(rec['src'])
        _idx = _as_str(idx)
        elem = rec.get('elem') or gimple_ctypes._elem_type(_data[1])
        if gimple_ctypes.TypeLattice.is_void(elem):
            elem = 'char'
        gen._ptr_helpers_needed.add(elem)
        et_ptr = elem + ' *'
        cn = gimple_ctypes._c_id(elem)
        idx64 = _as_str(gen._new_val('int64_t', f"(int64_t) {_idx}"))
        addr = gen._rt_call(et_ptr, f"_mojo_at_{cn}", [f"({et_ptr}){_src}->{_data[0]}", idx64])
        # No cast to `vct` here: for a struct-typed element that cast is not C,
        # and for a scalar one the dereference already has the element type.
        return vct, gen._new_val(vct, f"(*{_as_str(addr)})")
    _src2 = _as_str(rec['src'])
    _idx2 = _as_str(idx)
    elem = rec.get('elem')
    suf = (gimple_ctypes.TypeLattice.list_suffix(elem)
           if elem else 'int')
    # Container elements (MojoList *, MojoDict *, etc.) store their pointer as
    # an int64_t word. `mojo_list_get_int` reads the word, and a cast applied
    # directly to a call result in an assignment RHS is rejected by
    # gcc -fgimple, so read through a temp: first grab the int word, then cast
    # the temp (not a call rhs).
    #
    # `suf == 'int'` is the guard that keeps the branch honest: it fires
    # exactly when the per-slot getter reads a WORD. `char *` is a pointer
    # element that ends in ` *` but is NOT a container — its slots hold the
    # string pointer itself and `list_suffix` gives it the 'str' getter
    # (`mojo_list_get_str`), which returns the pointer, not a word. Letting
    # `endswith(' *')` route it here declared the word temp `int64_t` and
    # gcc refused the `char *`-into-`int64_t` assignment (measured 2026-10-27
    # on test/iter/test_next.mojo's `assert_equal(next(it2), "hi")` over
    # `l2 = ["hi", "hey", "hello"]` — the sweep's only next()-over-a-string-
    # list; the pre-merge build read it as a plain `char *` via the final
    # return below). Every container the branch was written for (MojoList *,
    # MojoDict *, MojoSet *, MojoBytes *, MojoStr *, struct pointers) has
    # `suf == 'int'`, so this changes nothing for them.
    if elem and gimple_ctypes.TypeLattice.ends_in_star(elem) and gimple_ctypes.TypeLattice.is_c_int(suf):
        raw = gen._rt_call('int64_t', f"mojo_list_get_{suf}", [_src2, _idx2])
        return elem, gen._cast(elem, raw)
    if gimple_ctypes.TypeLattice.is_bool(vct):
        # A bool slot is stored as the raw 0/1 word: read it through an
        # int64_t temp (the call result is not a valid cast operand in
        # GIMPLE) and convert to `_Bool` so the caller keeps the type.
        raw = gen._rt_call('int64_t', f"mojo_list_get_{suf}", [_src2, _idx2])
        return vct, gen._cast(vct, raw)
    return vct, gen._rt_call(vct, f"mojo_list_get_{suf}", [_src2, _idx2])


def remaining(gen, rec):
    """A temp holding how many elements are UNCONSUMED: `full - cursor`,
    floored at 0.

    This is what `len(it)` means for a partially consumed iterator, and it is
    the one thing the previous implementation got wrong on the LIST cursor too:
    `len()` dispatched on the local's storage type and answered
    `mojo_list_len(it)` — the container's total length, unchanged by every
    `next()` — so `len(it)` after consuming all of `[1,2,3,4,5]` said 5.
    Silent, exit 0, and wrong in the direction a caller notices last.
    """
    _full = _as_str(rec['full'])
    _cur = _as_str(rec['cursor'])
    total = gen._new_temp('int64_t')
    gen._copy(total, _full)
    left = gen._new_temp('int64_t')
    gen._binop_into(left, total, '-', _cur)
    zero = gen._new_val('int64_t', "(int64_t)0")
    over = gen._new_temp('_Bool')
    gen._binop_into(over, left, '<', zero)
    out = gen._new_temp('int64_t')
    bb_neg = gen._new_bb(); bb_ok = gen._new_bb(); bb_merge = gen._new_bb()
    gen._cond_goto(over, bb_neg, bb_ok)
    gen._emit_label(bb_neg)
    gen._copy(out, zero)
    gen._goto(bb_merge)
    gen._emit_label(bb_ok)
    gen._copy(out, left)
    gen._goto(bb_merge)
    gen._emit_label(bb_merge)
    return out

# ── An iterator that crosses a call ─────────────────────────────────────────
# A cursor is a C-local temp, so it cannot be handed to another function. When
# `it = iter(<list>)` is passed to a user function (`_parse_varint(it)` in
# Lib/dis.py), `it` is bound to a runtime list-iterator WORD instead
# (`mojo_listiter_new`; `next`/`for` consume it through `mojo_next_word` /
# `mojo_iter_word`). The caller's binding (emit_stmts) and the callee's
# parameter typing (module_gen's call-site contract) must agree on which names
# those are, so both ask this one function.

# Calls that look at an iterator without keeping it or consuming it elsewhere.
ITER_NON_ESCAPING_CALLS = frozenset((
    'next', 'iter', 'list', 'tuple', 'set', 'dict', 'len', 'sum', 'min', 'max', 'sorted',
    'enumerate', 'zip', 'any', 'all', 'print', 'reversed', 'map', 'filter', 'str', 'repr'))


# Per-body memo: `escaping_iter_names(body)` is asked once per CALL ARGUMENT of a
# module (module_gen's call-site contract) and once per `iter(...)` binding, and a
# walk of the whole body each time is quadratic in the module's size (it made
# `fire.py --dump-full` several times slower). Keyed by id(body): a body list
# lives for the whole compile and is never mutated in the passes that ask.
_ESCAPING_ITER_CACHE: dict = {}


# Builtins whose result is a single-pass iterator in Python, though this
# codegen materializes them to a list. `next()` over a name bound from one of
# these is a real iterator step; `next()` over any other list is a TypeError in
# CPython and must not be answered as the first element.
SINGLE_PASS_BUILDERS = frozenset(('map', 'filter', 'filterfalse'))


def single_pass_names(body) -> set:
    """Names bound by `name = map(...)` / `filter(...)` / `filterfalse(...)`
    (bare, or as a `module.filterfalse(...)` member call) anywhere in `body`."""
    out: set = set()
    for _n in gimple_exprtypes._walk_ast(body or []):
        if (type(_n).__name__ == 'AssignStmt' and type(_n.target).__name__ == 'IdentExpr'
                and type(_n.value).__name__ == 'CallExpr'):
            _f = _n.value.func
            _fn = (_as_str(_f.name) if type(_f).__name__ == 'IdentExpr'
                   else _as_str(_f.member) if type(_f).__name__ == 'MemberExpr' else '')
            if _fn in SINGLE_PASS_BUILDERS:
                out.add(_as_str(_n.target.name))
    return out


def escaping_iter_names(body) -> set:
    """Names bound by `name = iter(...)` in `body` that also appear as a bare
    argument of a call to a function other than the builtins above."""
    key = gimple_exprtypes._nid(body)    # not the bare list address (see `exprtypes._nid`)
    hit = _ESCAPING_ITER_CACHE.get(key)
    if hit is not None and hit[0] is body:
        return hit[1]
    bound: set = set()
    passed: set = set()
    for _n in gimple_exprtypes._walk_ast(body or []):
        _tn = type(_n).__name__
        if (_tn == 'AssignStmt' and type(_n.target).__name__ == 'IdentExpr'
                and type(_n.value).__name__ == 'CallExpr'
                and type(_n.value.func).__name__ == 'IdentExpr'
                and _as_str(_n.value.func.name) == 'iter'):
            bound.add(_as_str(_n.target.name))
        elif (_tn == 'CallExpr' and type(_n.func).__name__ == 'IdentExpr'
                and _as_str(_n.func.name) not in ITER_NON_ESCAPING_CALLS):
            for _a in _n.args:
                if type(_a).__name__ == 'IdentExpr':
                    passed.add(_as_str(_a.name))
    out = bound & passed
    _ESCAPING_ITER_CACHE[key] = (body, out)
    return out


def iter_name_escapes_into_call(body, name):
    """True when `name` appears as a bare argument of a call to some function
    other than the builtins above, anywhere in `body`. (Callers that have also
    established the binding use `name_is_escaping_iter`.)"""
    for _n in gimple_exprtypes._walk_ast(body or []):
        if (type(_n).__name__ == 'CallExpr' and type(_n.func).__name__ == 'IdentExpr'
                and _as_str(_n.func.name) not in ITER_NON_ESCAPING_CALLS):
            for _a in _n.args:
                if type(_a).__name__ == 'IdentExpr' and _as_str(_a.name) == name:
                    return True
    return False


def name_is_escaping_iter(body, name):
    """`name` is bound by `name = iter(...)` in `body` AND escapes into a call."""
    return name in escaping_iter_names(body)

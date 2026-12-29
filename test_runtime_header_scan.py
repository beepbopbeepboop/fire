#!/usr/bin/env python3
"""test_runtime_header_scan.py -- `reflect.collect_runtime_exports_h` must see
every function the runtime headers declare, including the pointer-returning ones.

Found while implementing FORMAL.md phase 0 (make the sqlite runtime unit a real
linked part of the build). The phase needed a trustworthy list of which symbols
a runtime header promises to define, and the function that produces that list
was silently dropping 44% of them.

The bug
-------
`reflect._PROTO_RE`'s return-type group is `([\\w][\\w\\s\\*]*?)` — non-greedy,
and it can contain a `*`. The separator between the return type and the function
name used to be a bare `\\s+`. C writes a pointer return as `char *name(...)`,
with the `*` attached to the type and NO space before the name, so the regex
stopped the return group at `char`, `\\s+` ate the space, and the next character
was `*` where a function name was required. No match. Every pointer-returning
declaration was invisible.

Measured, before the fix:

| header | declared | found | missing |
|---|---|---|---|
| `fire_runtime.h` | 470 | 260 | 210 |
| `fire_sqlite3.h` | 22 | 15 | 7 |
| `fire_zlib.h` | 6 | 2 | 4 |
| `fire_ssl.h` | 13 | 9 | 4 |
| `fire_ncurses.h` | 18 | 16 | 2 |
| `fire_python.h` | 15 | 6 | 9 |

Every loss was a pointer return: `mojo_str_new`, `mojo_c_getenv`,
`mojo_path_join`, `mojo_chr`, `mojo_get_argv`, `int64_t_basename`, and all of
`mojo_sqlite3_open` / `_query` / `_query_dict`.

Why it mattered beyond the audit
--------------------------------
`build_stdlib_dylib.py:750-751` builds the stdlib dylib's reflection table with
this function. So the shipped dylib was advertising 260 of its own 459 runtime
entry points: a C client resolving `mojo_c_getenv` through reflection was told
the symbol did not exist. This is on the gimple path and predates FORMAL.md.

The fix is one optional `\\*?` in the separator. After it, on the 2026-09-27 tree
it read 459 / 22 / 6 / 13 / 18 / 15 — a DATED reading, kept as the record of
that fix, and not the scanner's current output: `fire_runtime.h` has grown
since, and the ladder in `test_every_declaration_is_seen` is the current one.
The only remaining gaps were `static inline` helpers (which have no external
symbol and are correctly absent) and one name that appears only in a comment.

`test_the_quoted_census_is_the_live_census` at the bottom is the check that
keeps the OTHER copies of these numbers honest: five places in the tree quote
the census in prose, and every one of them had gone stale at the same time,
because nothing compared them with the headers they describe. That check now
runs in both directions — `python3 test_runtime_header_scan.py --fix` writes the
live census into every one of those quotes from the same table the check reads,
so the two ends of this file cannot drift apart, and a commit that adds a
runtime declaration does not have to remember which six sentences quoted the
number it changed. (`FORMAL_known_limits` quotes the census in more
sentences than the five above; every one of them is in the table, which is why
a change to that document's wording can now fail this file.)

Every census-derived figure `test_formal_doc_truth.py` checks is one `--fix`
writes, too — including the ones OUTSIDE §2.2's table that the first version
of this table missed: §1's size of `runtime/fire_runtime.c`, §11's restatement
of the word-in/word-out pair, §6's "not the N of §2.2", and §6's unexported
gap. Those were the figures every `gate-formal-doc-truth` repair had to edit
by hand, and the 2026-11-15 red was filed against `2e6186887`, whose §1 size
and §11 pair were stale with no tool to move them (repaired by hand in
`a8e4f64bc`; `--fix` on that tree now rewrites all of them and leaves
`test_formal_doc_truth.py` at 454/454). `test_the_size_and_restatements_are_
fixable_quotes` is the pin: it doctors each sentence and requires the fixer to
put the live figure back.

These are pinned BY NAME, not by count. A count assertion would have to be
rewritten every time the runtime grows a function, and would fail for a reason
that has nothing to do with the defect.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

RUNTIME = os.path.join(HERE, 'runtime')
RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)


def exports(header):
    import reflect
    return {e['name'] for e in reflect.collect_runtime_exports_h(
        os.path.join(RUNTIME, header))}


def test_pointer_returns_are_seen():
    """The regression itself: one name per distinct pointer-return shape."""
    rt = exports('fire_runtime.h')
    for sym, why in (
            ('mojo_str_new',     'MojoStr * — a runtime-typed box'),
            ('mojo_c_getenv',    'char *'),
            ('mojo_path_join',   'char *'),
            ('mojo_chr',         'char *'),
            ('mojo_get_argv',    'MojoList *'),
            ('int64_t_basename', 'char *, the os.path.basename shim'),
    ):
        check(sym in rt, f'fire_runtime.h: {sym} is scanned ({why})')

    sq = exports('fire_sqlite3.h')
    for sym in ('mojo_sqlite3_open', 'mojo_sqlite3_query',
                'mojo_sqlite3_query_dict', 'mojo_sqlite3_column_text',
                'mojo_sqlite3_errmsg', 'mojo_sqlite3_prepare'):
        check(sym in sq, f'fire_sqlite3.h: {sym} is scanned (pointer return)')

    # The count in test_every_declaration_is_seen moved 465 -> 476 for these;
    # the composition is verified here rather than trusted from the total, in
    # the same spirit as the `mojo_type` note above — a runtime symbol with no
    # in-tree caller can still be reachable from GENERATED code, and every one
    # of these is emitted by the compiler, not called from the runtime.
    for sym in ('mojo_vararg_fn_new',      # _lower_LambdaExpr / _lower_IdentExpr
                'mojo_is_vararg_fn',       # inside every mojo_fnptr_call_N
                'mojo_vararg_call_0',      # reached from the inline helpers
                'mojo_vararg_call_4',
                'mojo_vararg_call_8'):
        check(sym in rt, f'fire_runtime.h: {sym} is scanned (variadic callable)')


def test_attribute_prefixed_declarations_are_seen():
    """A leading `__attribute__` is part of the declaration, not a return type.

    `runtime/fire_runtime.h` declares the formal backend's allocator as
    `__attribute__((used)) void *heap_malloc(int64_t size);`. The scanner read
    `__attribute__` as the base type, found `((used))` where a declarator name
    belongs, and dropped the whole prototype — so the one runtime entry point
    `formal/arm64_codegen.py` emits itself (`_emit_heap_alloc`) was the one name
    `runtime_abi()` did not have, and the runtime-link test counted it among
    the names the dylib exports with "no header declaration".

    Both halves are checked: the name is scanned, and the types are the ones
    the header writes — an attribute skipped as text but a return type lost
    would pass a name-only check and still be wrong.
    """
    import reflect
    got = {e['name']: e for e in reflect.collect_runtime_exports_h(
        os.path.join(RUNTIME, 'fire_runtime.h'))}
    check('heap_malloc' in got,
          'fire_runtime.h: heap_malloc is scanned (its return type carries a '
          'leading __attribute__)')
    if 'heap_malloc' in got:
        check(got['heap_malloc']['ret'] == 'void *',
              'and its return type is the header\'s `void *`, not the '
              'attribute', got['heap_malloc']['ret'])
        check(got['heap_malloc']['params'] == 'int64_t size',
              'and its parameter list is the header\'s',
              got['heap_malloc']['params'])
    check(not any(n.startswith('__attribute') for n in got),
          'no name beginning `__attribute` is invented', str(sorted(got)[:5]))


def test_every_declaration_is_seen():
    """Header-by-header completeness against an independent count.

    The expected numbers are the declaration counts, written down rather than
    recomputed with the regex under test — a test that computes its own oracle
    with the code it is testing asserts nothing. They are also the cheapest
    possible tripwire for the NEXT declaration shape the scanner cannot parse:
    a new form that is missed shows up here as a count that no longer matches.

    The tripwire cuts both ways, and it has now fired in both directions.
    459 -> 447: seven prototypes that no object in the tree defines and no
    generated C calls were removed from `fire_runtime.h` (`mojo_type`,
    `mojo_obj_enter`, `mojo_obj_exit`, `int___enter__`, `int___exit__`,
    `MojoList__write_to`, `tuple` — see the note in that header), and the header
    scanner then stopped reporting five `mojo_fnptr_call_N` names it had been
    inventing out of a `return mojo_fnptr_call_0(f);` line inside a `static
    inline` body. The steps are separately attributable: 459->452 is the
    header, 452->447 is the scanner.

    447 -> 448: `mojo_type` went BACK IN, and it is the sixth name on that list
    whose removal was wrong. The zero-caller evidence for removing it was `nm`
    on the runtime OBJECT, and the caller is not in the runtime:
    `gimple_codegen._RUNTIME_FUNCS` maps the Mojo builtin `type` to this C
    function, so generated C emits a reference to it, and with the declaration
    gone the self-hosted compile of the compiler's own closure failed with
        myinterpreter.py: error: 'mojo_type' undeclared here (not in a
        function); did you mean '_mojo_type'?
    "not in a function" is the tell that the reference is in a DECLARATION —
    a prototype the imported-symbol extern block emits for a builtin it
    resolved to this name — and not a call. So the lesson generalises past this
    one symbol: a runtime symbol with no in-tree caller can still be reachable
    from GENERATED code, and `nm` on the runtime cannot see that. It is
    re-added as `int mojo_type(int obj)` rather than the old `int
    mojo_type(...)`, because a `(...)` with no named parameter before it is a
    hard error in clang, which is what the removal was for in the first place.
    """
    # 450 (before the 451 note below). Three different numbers have been asserted here and all three were
    # right on the tree that produced them, which is why this is measured
    # rather than adjusted:
    #
    #   459  the original regex-based scanner, original header.
    #   456  after [3] rewrote `reflect._PROTO_RE` into a real parser. It moved
    #        DOWN while the scanner got strictly more correct, in both
    #        directions at once:
    #          -5  `mojo_fnptr_call_0..4` are `static inline`
    #              (fire_runtime.h:116) with no external symbol, so they must
    #              NOT be exported. The regex counted them anyway, which made
    #              the old 459 inconsistent with the exclusion rule asserted
    #              elsewhere in this file.
    #          +2  `mojo_re_sub_fn` and `mojo_regex_sub_fn` take a
    #              FUNCTION-POINTER parameter, `char *(*callback)(void *, char
    #              *)`, and the regex's `([^)]*)` parameter group stopped at
    #              the first `)` -- which is inside the function-pointer type.
    #              It could not see them at all.
    #   448  [1]+[2]'s figure, on THEIR header. It is not comparable to 456:
    #        [1] and [2] edit fire_runtime.{h,c} themselves (they removed five
    #        dead declarations and restored `mojo_type`), and they measured
    #        with the OLD scanner, because [3]'s reflect.py was not in their
    #        tree -- [1]'s own message says so.
    #
    # So 450 is 456 with [1]+[2]'s header under [3]'s scanner, and the other
    # five headers are unchanged at 22/6/13/18/15 across every version. The
    # composition is verified, not just the total: `mojo_type` is present with
    # the non-variadic `int mojo_type(int obj)` prototype, the five `static
    # inline` helpers are still excluded, both function-pointer entry points
    # are still included, and all five removed declarations are still absent.
    # 450 -> 451 (2026-09-28): `mojo_cstr_or_int_release`, the free half of
    # `mojo_cstr_or_int_str`'s ownership contract (doc/MEMORY.html section 4).
    # 465 -> 466: mojo_stream_write, the fd-keyed `sys.stdout.write` entry point
    # (a POSIX fd boxed as an opaque handle, so `.write()` on it has to resolve
    # against the fd rather than a FILE*; without it the call fell through to
    # `int_write(1, s)`, treating the integer 1 as a FILE*).
    # 464 -> 465 (2026-09-29): mojo_dict_slot_key, the accessor that builds an integer
    # key's decimal string on demand (generated repr code read the field directly).
    # 465 -> 476 (2026-09-29): the VARIADIC callable entry points —
    # `mojo_vararg_fn_new` and `mojo_is_vararg_fn`, plus
    # `mojo_vararg_call_0..8`. All eleven are real (non-`static`) declarations
    # in fire_runtime.c and all eleven are reachable from GENERATED code, which
    # is the lesson this file has already paid for twice over `mojo_type`:
    # `mojo_vararg_fn_new` is emitted by `_lower_LambdaExpr` (and, for a named
    # `*args`/`**kwargs` function, by `_lower_IdentExpr`), and
    # `mojo_vararg_call_N` is what the `mojo_fnptr_call_N` / `mojo_maybe_bound_
    # call_N` inline helpers call. The 20 new `mojo_fnptr_call_kw_N` /
    # `mojo_maybe_bound_call_kw_N` / arity-5..8 helpers are `static inline`
    # and are correctly NOT counted, exactly like the arity-0..4 family they
    # extend — `test_non_exports_stay_excluded` now pins that too.
    # 462 -> 464 (2026-09-28): mojo_dict_iter_key_int and mojo_dict_items_int, the
    # integer-key readers for a loop over a Dict[Int, V].
    # 452 -> 462 (2026-09-28): the ten `mojo_dict_*_kw` entry points (integer dict
    # keys passed as a raw word; doc/MEMORY.html section 10.4).
    # 451 -> 452 (2026-09-28): `mojo_cleanup_push_ptr`, the cleanup-stack kind
    # for an owned struct instance (doc/MEMORY.html section 3.B).
    # 465 -> 475. Two independent additions, so the counts ADD rather than
    # either side winning:
    #   465 -> 474 (integ, 2026-09-29): the per-slot-kind side table on a
    #   MojoList (`mojo_list_set_kinds` / `_get_kinds` / `_slot_kind` /
    #   `_inherit_kinds`) and the box that carries an element kind out of a
    #   slot whose index is not a compile-time constant (`mojo_list_get_boxed`,
    #   `mojo_is_boxed`, `mojo_box_double`, `mojo_box_int`, `mojo_repr_boxed`)
    #   -- the mechanism for a heterogeneous element read is documented at
    #   those definitions in runtime/fire_runtime.c.
    #   465 -> 466 (metal): one more entry point, from the self-host closure
    #   work in d446f5be.
    # Verified by COUNTING the merged header, not by adding the two deltas:
    # `reflect.collect_runtime_exports_h('runtime/fire_runtime.h')` returns 480
    # on the merged tree. Take this number from that call, not from the
    # arithmetic -- that is the whole point of the check.
    #
    # 479 -> 480 (2026-09-30): `mojo_str_from_double`, the float dict-key
    # formatter. It was defined in fire_runtime.c and CALLED by generated code
    # (emit_infra.py's dict-key path) with no declaration in the header, so the
    # emitted `.ci` prototype came from the compiler's own inference rather
    # than from the header this scan reads -- the exact gap the scan exists to
    # close, found by the scan rather than by a link error.
    #
    # 475 -> 479 (2026-09-30): the four container value-equality entry points
    # (`mojo_list_eq` / `mojo_dict_eq` / `mojo_set_eq` / `mojo_value_eq`). They
    # are declared here rather than in their container's own section because
    # unlike every other comparison primitive all three container types have to
    # be complete first -- see “CODEGEN: `==` / `!=` between two containers is POINTER identity”.
    #
    # 479 -> 521 (2026-10-01): three finished branches merged over this tree,
    # each of which added runtime entry points -- the bytes/memoryview surface
    # (`mojo_bytes_*`), the tuple-mutability guards and the vararg-lambda
    # dispatch behind `MojoVarargFn`. The delta is NOT derived from the three
    # branches' own arithmetic, which is the mistake this check exists to
    # catch: `reflect.collect_runtime_exports_h('runtime/fire_runtime.h')`
    # returns 521 on the merged header, and that call is where the number comes
    # from.
    # 521 -> 526 (2026-10-01, `compiled-silent`): the `double`-returning twins
    # of the function-pointer dispatch helpers (`mojo_fnptr_call_d0..d4`), plus
    # the sort primitive the `list.sort()` fix moved four orderings onto.
    # Again taken from the call, not from the arithmetic.
    # 526 -> 531 (2026-10-01, `memory-ownership`): the two frees for the two
    # things a bound method can be — `mojo_bound_method_free` and
    # `mojo_closure_free` — and their cleanup thunks. Taken from the call.
# 531 -> 532 (2026-10-01, merging batch 1 in): `mojo_str_from_double`, the
    # 479 -> 480 entry above, which no branch that landed on THIS side of the
    # merge had. One name, and it is the whole delta -- which is exactly why
    # the number is read off the call and never added up: 531 + 1 is right here and
    # would have been wrong on any other pair of sides.
    # 532 -> 537 (2026-10-01, `bugs-container-compare`): the container ORDERING
    # entry points, which are to `<` / `<=` / `>` / `>=` between containers what
    # `mojo_*_eq` / `mojo_value_eq` were to `==` / `!=` --
    # `mojo_list_cmp`, `mojo_set_cmp`, `mojo_value_cmp`, `mojo_cmp_fold`, and
    # `mojo_bytes_cmp` (the three-way sibling of `mojo_bytes_eq`, needed for a
    # bytes ELEMENT of an ordered container). Five, taken from the call.
    # 537 -> 539 (2026-10-01, `bugs-container-compare` again, the tuple dict-key
    # work): `mojo_dict_key_for` and `mojo_dict_key_free` — the CONTENT key a
    # tuple used as a dict key is stored and looked up under, replacing the
    # object's address. Two, taken from the call.
    # 539 -> 541 (2026-10-01, the rest of the bug batch, merged over the two
    # container-compare entries above): two names in and one net change out, so
    # the total is NOT theirs plus these:
    #   +1  `mojo_int_str_transient` (`bugs-segfaults`) — the decimal spelling
    #       of an integer dict key above 2 GiB, which cannot be a borrowed
    #       8-byte buffer and needs its own allocator's lifetime.
    #   +1  `mojo_repr_list_slotkinds` (`bugs-silent-values-b`) — the repr of a
    #       list whose per-slot kinds now travel with the value.
    #   +2/-2, net zero (`bugs-silent-values-a`): `mojo_dict_set_bool` and
    #       `mojo_dict_set_bytes_bool` REPLACE `mojo_is_bool_dict` and
    #       `mojo_mark_dict_bool_values`. The pair that went away marked a dict
    #       as bool-valued and read the flag off it; the pair that arrived sets
    #       the value's kind at the store, which is what stops one bool value
    #       from poisoning its neighbours' repr.

    # 541 -> 543 (2026-10-02, `bugs3-codegen-5-r2`), for the container ELEMENT
    # repr: `mojo_list_set_elem_repr` (what the codegen emits on every
    # list/tuple literal whose element type is a registered struct) and
    # `mojo_list_repr_elem` (what both repr walkers ask per slot). Two,
    # taken from the call.
    # 543 -> 545 (2026-10-02, `bugs4-6-c`), for a dict slot that holds a
    # Python `None`: `mojo_dict_set_none` and its bytes-key twin
    # `mojo_dict_set_bytes_none`. Two, not one, for the same reason
    # `mojo_dict_set_bytes_bool` exists beside `mojo_dict_set_bool` — a bytes
    # key is its own key domain (`_DictSlot.keykind`), so it needs its own
    # setter. The value kind they tag (`kind == 4`) is what lets `{'z': 0}`
    # print `0` while `{'n': None}` prints `None` from one generic value
    # repr, whose `val == 0` arm has to answer "None" for a NULL pointer
    # slot; before this, every plain zero in every dict printed as `None`.
    #
    # NOT 544 in between: neither of these two needs a `-bytes_` DOUBLE twin
    # for its own sake, because the float setter that already existed is
    # dispatched by the shared `emit_dict_int_value_store` on `key_ctype`
    # (`mojo_dict_set_bytes_double` was in the header already). A new value
    # KIND needs a new setter; a value shape that already had one does not
    # get a second spelling of it.
    # 545 -> 551 (2026-10-02, `bugs4-6-c`), for a STRUCT stored as a dict
    # value: `mojo_dict_set_struct` / `mojo_dict_set_val_repr` /
    # `mojo_dict_repr_val` and the pair `mojo_dict_set_bytes_struct` /
    # `mojo_dict_set_bytes_other_struct` — six, taken from the call. The
    # `other_struct` pair exists because the dict records ONE repr function
    # (a property of the dict) while the tag is per SLOT, so a second struct
    # type needs its own tag (`kind == 6`) rather than being handed the first
    # type's repr; without it `{'a': p, 'b': q}` printed q's repr twice, which
    # is a wild read and not merely a wrong string. Four of the six are
    # `_bytes_` twins of the same shape as `mojo_dict_set_bytes_bool`, so the
    # key DOMAIN keeps exactly one spelling per value shape.
    #
    # NOT 542 in between: `bugs3-codegen-1-r2` added
    # `mojo_require_str_arg`, the runtime half of a str-annotated parameter
    # given an int RAISING a catchable TypeError, and that is a different
    # answer to the same question `codegen-3-r2`'s `_stringify_value`
    # lowering already answers correctly -- CPython prints `5` for
    # `Dialog(5)` because a parameter annotation there is documentation, not
    # a cast, so refusing is a divergence from the oracle and stringifying is
    # not. One fix, one spelling: the runtime function went with the lowering
    # it was written for, and its ledger line with it.
    #
    # 543 -> 544 (merging master into the bugs3 tree): `mojo_char_at_str`, from
    # 5ba5a8aa ("a character is an immortal table entry, not a malloc per
    # character") -- the commit that fixed the char-scan leak. It added one
    # declaration line to fire_runtime.h and did not bump this ladder, so
    # `rthdrscan` went red in the same commit. Which is the whole argument for
    # reading this number off the call rather than trusting the commit that
    # changed the header: the commit that adds a declaration is exactly the
    # commit that has to remember to. It arrived on the OTHER side of this
    # merge and was never on this one, so 544 is this side's 543 plus that one
    # name -- read off `reflect.collect_runtime_exports_h` on the merged header
    # (544), not added up from the two sides.
    #
    # A sibling branch's header grew by SEVEN instead, for the SAME ordering fix
    # in its own spelling: `MOJO_ORD_INCOMPARABLE`, `mojo_value_order`,
    # `mojo_list_order`, `mojo_set_order`, `mojo_dict_order`,
    # `mojo_value_order_op`, and an operator-less `mojo_list_cmp` /
    # `mojo_set_cmp`. None of those names is in this header -- the ordering
    # entry points here are the three-way `mojo_*_cmp` plus `mojo_cmp_fold`,
    # with `op` threaded down -- so it is not counted twice. One implementation
    # of a fix is one set of names, and the runtime file records which spelling
    # won and why.
    #
    # `py_tokenize_named` is deliberately NOT an entry, and two separate merges
    # have now settled that rather than adding one. It is not in
    # `_NO_OVERLOAD_MANGLE` (only `py_tokenize` is), so a generated call would
    # reach it under a mangled name and a bare-name declaration here could never
    # be that call's prototype -- and nothing calls it from generated code at
    # all, its callers being Python (formal/build.py, the lexing tests), which
    # take the prototype from the definition. Declaring it would put a fact in
    # this header that nothing checks and nothing could use. See the header's own
    # comment.
    #
    # 544 -> 546: `mojo_open` and `mojo_close`, declared under the same
    # `#ifndef __MOJO_STDLIB_MODE__` guard `mojo_write` uses
    # (`runtime/fire_runtime.h`, and `FORMAL_runtime_library_on_the_link_line`
    # §0.2 for why they were left out and what decided it). Both are DEFINED by
    # `fire_runtime.c` in both arms of its `#if USE_PYTHON`, with the signature
    # declared here, so both cross the export-trie intersection and both are
    # callable from a formal image -- `mojo_close`; `mojo_open`'s `void *`
    # return is the ceiling-3 shape and is still refused. Read off the CALL
    # (546), the same way every other number in this ledger was.
    #
    # 546 -> 550 (2026-10-02, `bugs4-2`): the `d.pop(k, default)` value
    # domains on the str-key side — `mojo_dict_pop_str` / `mojo_dict_pop_double`
    # and their `_kw` twins. `mojo_dict_pop_int` gained the `dflt` parameter
    # Python's two-argument `pop` needs and did so by CHANGING that one
    # signature rather than adding a parallel `..._dflt` name; the four new
    # names are the str and double readers the same family needed, so that a
    # str-valued dict pops its value as a `char *` instead of a pointer
    # decimal (“A dict's value accessor is guessed from the DEFAULT argument”,
    # “CODEGEN: `d.pop(k, default)` returns 0 on a MISS”). Read off the CALL
    # on the MERGED header (550 = this side's 546 plus those four), which is
    # the point the ledger exists to record: bugs4-2 counted from its own
    # base's 543, so its `547` was right for its tree and wrong for this one.
    #
    # 550 -> 552 (2026-10-02, `bugs4-3`): iterating a value whose container
    # KIND is a runtime fact, decided by the runtime instead of by the
    # codegen's guess. `mojo_iter_boxed_list` is the call the shared
    # chokepoint's not-a-container arm makes (a boxed string becomes its
    # characters, anything else raises `TypeError` rather than answering an
    # empty list), and `mojo_str_chars` is `list(<a str>)`, split out
    # because it is answerable without knowing anything about the value. Two,
    # read off the call on the MERGED header -- bugs4-3 counted from its own
    # base's 543 and wrote `545`, which was right for its tree and wrong here.
    #
    # Every entry here is read off the CALL, never added up, and the count is
    # read off the merged header rather than being any one branch's total plus
    # its own new names: two branches that each added names did not each add
    # them to THIS header. That is the whole reason this list is a ledger and
    # not a formula -- a name in the header that no line accounts for is the
    # only way this count can go wrong silently.
    # 552 -> 560 (2026-10-02, `bugs4-6`): the dict's own VALUE kinds. The
    # store moved from one integer setter to one per kind, so the runtime grew
    # `mojo_dict_set_none` (a bare `None`, which is int64_t 0 — the same word a
    # plain `0` stores, so only a tag tells them apart), `mojo_dict_set_struct` /
    # `mojo_dict_set_other_struct` (a struct VALUE, tagged per slot, with the
    # second form for "a struct this dict's repr does not describe"),
    # `mojo_dict_set_val_repr` (the recorded repr function) and
    # `mojo_dict_repr_val` (what the dict's own walker asks), plus the
    # `bytes_`-keyed twin of the None one. Eight, read off the call on the
    # MERGED header; bugs4-6 counted from its own base's 543 and wrote `551`,
    # which was right for its tree and wrong here.
    #
    # 560 -> 561 (2026-10-02, `bugs4-8`): `mojo_sprintf_ptr` — the
    # `<function f at 0x...>` spelling `print(f)` needs, because a function
    # value is a `void *` and `TypeLattice.printf_fmt` has no format for a
    # pointer, so `print(f)` used to `sprintf` one with `%d` (undefined
    # behaviour; a decimal address on this target). One name: the codegen half
    # is a `print` dispatch arm, which adds no runtime entry point. bugs4-8
    # counted from its own base's 543 and wrote `544`.
    # 565 -> 578 (2026-10-04, the merge of `work/gatefix9`, `work/bugs6-1`
    # and `work/bugs6-2`). ONE row for THIRTEEN names, because the five this ledger had been short by
    # were RECOVERED rather than rounded off. What each is for:
    #   +4  `mojo_str_count_from`, `mojo_str_endswith_from`,
    #       `mojo_str_rfind_from`, `mojo_str_startswith_from` — the
    #       `[start[, end]]` WINDOW of `str.count`/`endswith`/`rfind`/
    #       `startswith` (`a35765a0`). The codegen half is one argument
    #       threaded through four `print`-dispatch arms, so nothing else in
    #       the header answers to it.
    #   +1  `mojo_regex_split` — a COMPILED pattern's `.split()` (`d8cdca63`).
    #       Public because the compiled-pattern methods are a runtime table,
    #       and a `split` with no entry was a refusal at compile time.
    #       (These five are the gap `bugs4-9`'s row left behind, and they were
    #       found by MEASURING rather than by arithmetic: walking
    #       `git log master -- runtime/fire_runtime.h` and counting
    #       `reflect.collect_runtime_exports_h` per commit gives 565 at
    #       24f1e5e8, 569 at a35765a0 and 570 at d8cdca63, and those are the
    #       two commits whose names are the difference.)
    #   +1  `mojo_id` — the identity token (`gatefix9`). The codegen half is a
    #       change to the `id` STUB rather than a new entry point: the stub
    #       `static int64_t id (int64_t x)` that every generated program emits
    #       used to return its argument, which for a container is the live
    #       handle, so the container registries read an `id()` token as that
    #       container (`the stage2 empty-dump bug (its doc was deleted with the fix)`).
    #   +1  `mojo_dict_slot_repr` — the ONE implementation of "what a dict
    #       slot's value looks like", from the (word, kind) pair the store
    #       recorded (`work/bugs6-1`). The codegen's emitted `_mojo_repr_dict`
    #       had its own six-arm chain and `mojo_dict_items`' pairs had NO
    #       reader at all, so `.items()` of a zero printed `None` and of a
    #       float SIGSEGV'd.
    #   +4  `mojo_dict_set_bool_kw` / `_none_kw` / `_struct_kw` /
    #       `_other_struct_kw`. `_KW_DICT_FNS` tests the setter's NAME, so a
    #       setter with no `_kw` twin was not refused — it fell through to the
    #       plain-char*-key arm and wrote the entry in a different key DOMAIN
    #       from the `_kw` read that looks it up, so `d[("a",)] = True` was one
    #       source-level assignment and two dict entries.
    #
    # The total is written as MEASURED (578) rather than as this merge's own
    # arithmetic, because a count that reads as a formula when it is an
    # observation is the failure this file exists to prevent.
    #
    #   +1  `mojo_is_registered_bytes` — the fourth and last member of the
    #       container-registry family (`work/bugs6-2`). A boxed
    #       `MojoBytes *` is pointer-shaped and is none of a list, dict, set or
    #       box, so `mojo_boxed_is_str` classified it as a STRING — harmless
    #       until `len()` on a polymorphic parameter read the answer through
    #       that classification (`emit_infra._len_of_boxed`), where
    #       `mojo_strlen` walked the bytes payload for a NUL and got a length
    #       right only because `MojoBytes.len` sits at `MojoList.len`'s
    #       offset. One name, taken from the call; the codegen half
    #       (`_len_of_boxed`'s block layout) adds no runtime entry point, and
    #       the registry entry itself is file-local.
    #
    # 573 -> 572 (2026-10-05, this merge), MINUS ONE: `mojo_len_of_word` is
    # gone, because `mojo_len_of_word` and `emit_infra._len_of_boxed` were two
    # implementations of one question -- "what is this type-erased word, and
    # therefore how long is it?" -- and the difference between them was not a
    # difference in the answer. `_len_of_boxed` emits the same registry chain
    # the repr side (`_repr_boxed_container`) already walks, so `len` and
    # `print` cannot disagree about what a boxed word holds, and it adds the
    # BYTES arm that `mojo_boxed_is_str` makes load-bearing (`mojo_strlen` over
    # a bytes object answers a length right only by the accident that
    # `MojoBytes.len` sits at `MojoList.len`'s offset). Its last arm is the same
    # `mojo_list_len` the pre-fix lowering used unconditionally, so an input no
    # registry recognises keeps the answer it had -- which is what makes it a
    # strict improvement rather than a change of behaviour. The runtime helper
    # had the opposite last arm (0), so deleting it puts the unrecognised-word
    # path back on the conservative answer.
    # The defect this replaces is `len()` on a type-erased slot, whose doc is
    # deleted with its fix, so it is named here by the mechanism: every static
    # spelling of `len` was a direct call to the one accessor the codegen picked
    # for the operand's DECLARED C type, and a slot whose call sites disagree
    # got exactly one of them.
    # `gimple_len_of_param_called_with_list_and_str` is the row that is run
    # REPEATED, because the old answer was heap-dependent.
    # 740 -> 742 (2026-11-01, merging master into the closure-env branch): the
    # branch adds ONE name, `mojo_bound_method_add_box` (records a `{mut}` box
    # on a bound method so `mojo_closure_free` frees it). Master had grown the
    # header by one more name since the 740 rung without bumping it (the
    # scanner read 741 on master), so the figure is read off the MERGED header
    # and not added up from the two sides.
    #
    # 806 -> 807 (2026-11-11): `mojo_dict_slot_boxed_kw`, the BOXED read's `_kw`
    # twin. `mojo_dict_slot_boxed` keeps a slot's own kind (a bool stays a
    # boxed bool, a None stays None), so an integer KEY could not use
    # `mojo_dict_get_int_kw` — that hands back the raw word and
    # `print(d[True])` would say `1` where CPython says `True`. The twin runs
    # `_kw_kind`'s three-arm dispatch and answers through `_dict_slot_boxed`,
    # so `d[i]` on a `Dict[Int, Int]` reads the same boxed value the char*
    # spelling produces with nothing formatted to get there. The codegen half
    # is ONE set entry (`emit_infra._KW_DICT_FNS`), which `_apply_kw_keys`
    # renames through — the same mechanism as the other fourteen twins.
    #
    # 807 -> 810 (2026-11-12): the `str`-box predicates `mojo_is_str_box` and
    # `mojo_word_is_text`, plus the accessor `mojo_str_box_word` (73076be07,
    # "codegen: a str stored into a mixed tagged name is a box (step 2 part
    # 3)"). A `str` stored into a name that also holds a tagged generator word
    # is boxed with a kind-'p' box, so `len(x)` and `x + "!"` have to ask
    # whether a word is such a box; all three are word-shaped (an `int64_t` in
    # and a word or `int` out), which is why the word figure moves 415 -> 418
    # with them. The commit added the declarations without a rung — the drift
    # this ladder exists to catch — so the number is read off the call (810),
    # not added up.
    #
    # 810 -> 821 (2026-11-12, the gate fix for `rthdrscan` at 203fd5ea3c):
    # ELEVEN names, none of which bumped this ladder, so the job was red on
    # 810 vs 821 (and already on 810 vs 817 at the gate commit, where seven of
    # them had landed) and the prose copies of the census were stale with it.
    # Read off the call (821), the whole delta, in four commits:
    #   +6  `mojo_gen_cm_is_handle` / `mojo_gen_cm_enter` /
    #       `mojo_gen_cm_exit_normal` / `mojo_gen_cm_exit_exc` and
    #       `mojo_gen_throw_set` / `mojo_gen_throw_take` (b04aaf28c,
    #       "codegen: lower contextmanager generators used in `with`") — the
    #       handle test, the enter/exit entries, and the throw state an
    #       exception escaping a `with` leaves for `__exit__` to inspect.
    #   +1  `mojo_getattr_default` (37c877f7c, "codegen: a runtime-named
    #       getattr in a compiled generator dispatches, not refuses") — the
    #       three-argument `getattr(obj, name, default)` miss arm.
    #   +1  `mojo_str_word_fresh` (75931501a, "codegen: str(int) and
    #       String(int) results are owned") — the owned conversion whose one
    #       use can be freed, rather than the borrowed transient.
    #   +3  `mojo_dict_set_other_struct_repr` /
    #       `mojo_dict_set_bytes_other_struct_repr` /
    #       `mojo_dict_repr_other_slot` (46d36b17f, "dict keys and dict value
    #       reprs: tuple keys read back, items pairs print, struct values per
    #       slot") — a dict slot holding a struct type the dict's recorded repr
    #       does not describe, in both key domains, and the walker's reader.
    # Seven are word-shaped (the five generator entries, `getattr_default` and
    # `str_word_fresh`) and four are box-shaped (`throw_take` and the three
    # dict entries), which is the whole 418 -> 425 word and 502 -> 506 box
    # movement in the quoted figures — `--fix` wrote those from this scan.
    # 821 -> 822 (2026-11-12): ONE name, read off the call on the live header.
    # `mojo_mul_word` (63dd14dda, "codegen: handle str-box ops in tagged
    # generator words") — the `*`/str-repeat word picker. Word-shaped (two
    # int64_t in, one int64_t out), so the word figure moves 425 -> 426 and
    # the box figure stays at 506, total 931 -> 932. The declaration landed
    # without a ladder rung, which this check exists to catch; `formal-doc-truth`
    # and `rthdrscan` both went red on the same drift and were fixed in parallel.
    # 822 -> 826 (2026-11-12, the gate fix for `formal-doc-truth` at 827020b319):
    # THREE names, all read off the call on the live header, all from
    # 29aa3f763 ("codegen: a float beside a pointer return travels as a
    # tagged word"), which landed on master via 95227994d after the 822 rung:
    #   +1  `mojo_box_from_list` — box the list/tuple arm of a tagged
    #       mixed return as a kind-'l' word. Box-shaped: its first argument is
    #       a `MojoList *` the boundary cannot pass by value (the
    #       argument-crosses-as-a-box rule), so the word figure does NOT move
    #       for it — the whole box figure 507 -> 508, total 933 -> 934.
    #   +1  `mojo_box_from_bytes` — box the bytes arm as a kind-'s' word.
    #       Word-shaped (a `void *` parameter is one 64-bit word and is not a
    #       named container type), word 426 -> 427, total 934 -> 935.
    #   +1  `mojo_word_subscript` — `w[i]` on a word of unknown kind, the
    #       receiver dispatching by kind (list/tuple, str, bytes). Word-shaped
    #       (two int64_t in, int64_t out), word 427 -> 428, total 935 -> 936.
    # The declarations landed without a ladder rung, which this check exists
    # to catch; `formal-doc-truth` went red on the same drift and this rung
    # closes it. fire_runtime.c grew with them (785 -> 790 KB).
    # 826 -> 829 (2026-11-12, the gate fix for `formal-doc-truth` at 77937cfa2):
    # THREE names, all read off the calls on the live header, all from
    # 9d97fb1d9 ("codegen: kind-dispatch member calls and `in` on a tagged
    # mixed-return word") and 364787542 (re.sub capturing lambda), which landed
    # after the 826 rung:
    #   +1  `mojo_word_contains` — `needle in <tagged word>`. Word-shaped (two
    #       int64_t in, int in), word 428 -> 429, total 936 -> 937.
    #   +1  `mojo_word_as_list` — the list a tagged word holds for the member
    #       call lowering. Box-shaped: it returns a `MojoList *`, which the
    #       boundary cannot hand back by value, so the box figure 508 -> 509,
    #       total 937 -> 938.
    #   +1  `mojo_word_as_text` — the `char *` a tagged word holds. Word-shaped
    #       (one int64_t in, one `char *` out, both one word), word 429 -> 430,
    #       total 938 -> 939.
    # `mojo_bound_method_fn` / `mojo_bound_method_self` are `static inline`,
    # which the scanner does not count, so they move nothing.
    # fire_runtime.c grew by 62 lines with the three (811763 bytes, 793 KB).
    # 829 -> 830 (2026-11-13, the gate fix for `formal-doc-truth` at 4eba365d99):
    # ONE name, read off the call on the live header, from a912f5987 ("codegen:
    # model open() as context manager in compiled generator with-stmts"),
    # which landed after the 829 rung without one:
    #   +1  `mojo_open_file_ex` — `open()` with optional mode and newline
    #       (`newline == NULL` means "not provided"). Word-shaped (three `char *`
    #       in, one int64_t out, every one a single word), word 430 -> 431,
    #       total 939 -> 940. Box figure unchanged.
    # fire_runtime.c grew by 70 lines with it (814067 bytes, 795 KB).
    # 830 -> 832 (7553dd570, "codegen: a float's bit accessors and bitcast are
    # bit reinterpretations"): TWO names, read off the live header:
    #   +1  `mojo_float_from_bits` (int64_t in, float out)
    #   +1  `mojo_float_to_bits`   (float in, int64_t out)
    #       Both carry a float across the boundary, so neither is word-shaped:
    #       total 940 -> 942, word 431 unchanged, box 509 -> 511.
    # 832 -> 834 (2026-11-14, the gate fix for `rthdrscan` at e13c0d2506):
    # TWO names, read off the call on the live header, from be6de3790
    # ("issubclass: lower it instead of emitting the weak stub"), which landed
    # after the 832 rung without one:
    #   +1  `mojo_is_classword` (int64_t in, int out) — "is this word a class?",
    #       the `object` arm of `issubclass` for a value the hierarchy cannot
    #       answer statically.
    #   +1  `mojo_issubclass_rtclass` (two int64_t in, int out) — the runtime
    #       class-table arm, which reuses `_class_derives` rather than walking
    #       the hierarchy a second time.
    # Both are word-shaped: no float and no named container crosses the
    # boundary, so word 431 -> 433 and total 942 -> 944; box stays 511.
    # `--fix` wrote this rung and every quoted figure above from that one scan.
    # 834 -> 837 (2026-11-15, the master-side merge a8e4f64bc): THREE names,
    # read off the call on the live header after the merge, from a0dfc3b0f
    # ("Fix compiled file-object iteration, cpp string equality, generator
    # defaults"), which landed on master without a rung. The merge resolution
    # took the live figure (837) and recorded no ladder entry for them:
    #   +1  `mojo_is_registered_file` (int64_t in, int out) — "is this address
    #       a file the runtime opened?" — and `mojo_open_default` (three
    #       int64_t in, one int64_t out) — `open()` with mode/newline defaults.
    #       Both are word-shaped: word 433 -> 435, total 944 -> 947.
    #   +1  `mojo_file_lines` — the list a file's lines are materialized into.
    #       Box-shaped: it returns `MojoList *`, which the boundary cannot hand
    #       back by value, so box 511 -> 512.
    # 837 -> 856 (2026-11-18, the gate fix for `rthdrscan`): NINETEEN names,
    # all read off the call on the live header, in three commits that landed
    # after the 837 figure without rungs. Word 435 -> 448 (+13) and box
    # 512 -> 518 (+6) are exactly the shapes below; `--fix` wrote this rung and
    # every quoted figure above from one scan.
    #   +4  4ded7f5f3 ("gpu-offload-6: float8 has real numeric rules; the
    #       self-hosted compiler can hold float8 values"):
    #         `mojo_f8_spelling` (int64_t in, `const char *` out) and
    #         `mojo_is_f8_box` (int64_t in, int out) are word-shaped;
    #         `mojo_box_from_f8` (double in) and `mojo_f8_round` (double in,
    #         double out) are box-shaped — a `double` is not one word.
    #   +8  0c7b94fd4 ("rotate_bits_right[2](104) printed 0: llvm_intrinsic had
    #       no CPU lowering and fell to a silent stub") — the bit-intrinsic
    #       lowering: `mojo_bswap`, `mojo_ctlz`, `mojo_ctpop`, `mojo_cttz`,
    #       `mojo_fshl`, `mojo_fshr` and `mojo_usub_sat` (all int64_t in,
    #       int64_t out), plus `mojo_unsupported_intrinsic` (`const char *` in,
    #       void out). All eight are word-shaped.
    #   +7  6c661dd89 ("tools/cases_generator analyzer: byte-identical compiled
    #       output on Python/bytecodes.c"): `mojo_builtin_list_append`
    #       (`void *self` is one pointer), `mojo_cleanup_pad_checkpoint` (two
    #       int in) and `mojo_int_of_word` (one int64_t in) are word-shaped;
    #       `mojo_dict_set_opt_int` (`MojoDict *` in),
    #       `mojo_list_get_double_checked` (`MojoList *` in, double out),
    #       `mojo_list_get_int_checked` (`MojoList *` in) and
    #       `mojo_list_get_str_checked` (`MojoList *` in, `char *` out) are
    #       box-shaped.
    # 856 -> 857 (2026-11-19, `05016b34d`, "codegen: read an escaped
    # generator's value by its registered yield kind"): ONE name landed with
    # that commit's own rung.
    # 857 -> 859 (2026-11-20, the gate fix for `rthdrscan`): TWO names, read
    # off the call on the live header, from two commits that landed after the
    # 857 rung without one:
    #   +1  17686c02f ("codegen: repr() of a char * None prints None, not ''"):
    #       `mojo_repr_str_or_none` (`char *` in, `char *` out) — the repr
    #       resolver's None-preserving arm. Word-shaped (both sides one word),
    #       word 449 -> 450, total 967 -> 968.
    #   +1  ae81bbf68 ("codegen: textwrap.dedent runtime helper; c_common/tables.py
    #       builds and runs again"): `mojo_textwrap_dedent` (`char *` in,
    #       `char *` out) — CPython 3.14's dedent. Word-shaped, word
    #       450 -> 451, total 968 -> 969; box stays 518.
    # `--fix` wrote this rung and every quoted figure above from one scan.
    # 885 -> 888 (2026-11-21, landing `CODEGEN_del_missing_dict_key_does_not_raise`):
    # THREE names on the live header. One is master's own drift below the 885
    # figure — `mojo_list_append_kinded`, the kinded append added after that
    # rung was written and not counted by it — and TWO are from the fix that
    # made `del d[k]` raise on an absent key instead of lowering to the
    # defaulted pop and doing nothing:
    #   +1  `mojo_dict_del_item` (`MojoDict *`, `char *` in, void out) — the
    #       str-key deletion: frozen raises the item-deletion TypeError, an
    #       absent key raises the catchable KeyError, a present one removes
    #       the slot.
    #   +1  `mojo_dict_del_item_kw` (`MojoDict *`, `int64_t` in, void out) —
    #       its `_kw` twin. All three are BOX-shaped by the live rule: the
    #       receiver is a named container type, so box 536 -> 539 and word
    #       stays 459; total 995 -> 998. `--fix` wrote this rung and every
    #       quoted figure from the same scan.
    # 888 -> 892 (2026-11-21, landing the None-prints-as-0 fix: a no-default
    # `d.get(k)` answers the shared None box on a miss):
    # FOUR names on the live header, the no-default `d.get(k)` reads that
    # answer the slot's own word on a hit and the shared None box on a miss:
    #   +1  `mojo_dict_get_boxed` (`MojoDict *`, `char *` in, int64_t out) —
    #       the str-key read.
    #   +1  `mojo_dict_get_boxed_bytes` (`MojoDict *`, `MojoBytes *` in,
    #       int64_t out) — its bytes-key twin.
    #   +1  `mojo_dict_get_boxed_none` (`MojoDict *` in, int64_t out) — the
    #       None-key read.
    #   +1  `mojo_dict_get_boxed_kw` (`MojoDict *`, `int64_t` in, int64_t out)
    #       — the integer/content-key twin. All four are BOX-shaped by the
    #       live rule: the receiver is a named container type, so box
    #       539 -> 543 and word stays 459; total 998 -> 1002. `--fix` wrote
    #       this rung and every quoted figure from the same scan.
    # 892 -> 896 (2026-11-27, landing the stage 5c container store fix): FOUR
    # names, the box-holding-word dict stores. A mixed struct field's read (a
    # scalar beside `None`) is an `int64_t` word whose kind is the box's, so
    # the store has to ask the box instead of assuming an integer:
    #   +1  `mojo_dict_set_word` (`MojoDict *`, `char *`, `int64_t` in, void
    #       out) — the str-key store: the slot's `_DictSlot.kind` comes from
    #       the box (`_dict_box_slot_kind`, the inverse of `_dict_slot_boxed`),
    #       so `{'k': c.s}` says None where the int store said `0`.
    #   +1  `mojo_dict_set_word_kw` (`MojoDict *`, two `int64_t` in) — its
    #       integer/content-key twin, with the same three-arm `_kw_kind`
    #       dispatch every other setter has.
    #   +1  `mojo_dict_set_bytes_word` (`MojoDict *`, `MojoBytes *`,
    #       `int64_t` in) — the bytes-key twin.
    #   +1  `mojo_dict_set_none_key_word` (`MojoDict *`, `int64_t` in) — the
    #       `d[None] = c.s` store, whose kind travels the same way.
    # All four are BOX-shaped by the live rule (the receiver is a named
    # container type), so box 543 -> 547 and word stays 459; total
    # 1002 -> 1006. `--fix` wrote this rung's figure and every quoted one
    # from the same scan.
    # 896 -> 897 (2026-11-27, landing the stage 5c list-slot read fix): ONE
    # name, `mojo_list_pop_at_boxed` (`MojoList *`, `int64_t` in, `int64_t`
    # out) — `lst.pop(i)` on a list that describes its own slots answers the
    # popped value as the tagged word its kind calls for, so a None/bool
    # element stops reading as the integer its payload shares bits with. Box
    # 547 -> 548, word stays 459; total 1006 -> 1007. `--fix` wrote this
    # rung's figure and every quoted one from the same scan.
    # 897 -> 898 (2026-11-27, the stage 5c equality read): ONE name,
    # `mojo_box_eq` (`int64_t`, `int64_t` in, `int` out) — `==` where a side is
    # a tagged word (`None == 0` False, `0.0 == 0` True, a str box by
    # content). Box 548 -> 549, word stays 459; total 1007 -> 1008. `--fix`
    # wrote this rung's figure and every quoted one from the same scan.
    # 898 -> 899 (2026-11-28, H2 refs-only print): ONE name,
    # `mojo_word_str_or_none` (`int64_t` in, `char *` out) — a refs-only word's
    # `print` where the bare 0 IS None (stage 5c rule 1). Both the parameter
    # and the pointer RETURN are one 64-bit word by the live rule, so word
    # 460 -> 461, box stays 548; total 1008 -> 1009. `--fix` wrote the quoted
    # figures (FORMAL.md, formal/build.py, formal/model/builtins.py) from this
    # scan.
    # 899 -> 901 (2026-11-28, zip pair kinds): TWO names, both box-shaped by
    # the live rule (the receiver is a `void *` the callee walks):
    #   +1 `mojo_zip2_kinds` (`void *`, `void *`, `char`, `char` in) — `zip(a,b)`
    #      builds each pair under the two inputs' element kinds, so an integer
    #      0 slot renders `0`, not the generic walker's None;
    #   +1 `mojo_zip1_kinds` (`void *`, `char` in) — the one-input `zip(a)`
    #      one-slot tuples the generic 2-arg chain silently made empty.
    # Box 550 -> 552, word stays 461; total 1009 -> 1011. `--fix` wrote the
    # quoted figures from this scan.
    # 1006 -> live (2026-12-08, `bug-land-codegen-dict-key-slot-loses-key`,
    # the dict key OBJECT/domain fix). Measured by the branch on a 998 base, so
    # its +5 names below are relative to that base; the figure `--fix` writes on
    # the merged tree is master's 1006 plus this landing's net, not 1009.
    # FIVE names for the dict key OBJECT/domain fix, all read off the call
    # (four are `MojoDict *`/`MojoList *` receivers, which the live rule calls
    # box-shaped, and `mojo_dict_slot_key_repr` returns `char *`):
    #   +1 `mojo_bool_str_transient` — the transient decimal spelling of a BOOL
    #      dict key, pooled apart from the integer one so its "this key is
    #      True/False" mark cannot be inherited by a later integer key.
    #   +1 `mojo_dict_key_word` — the DICT-KEY spelling of a word (a bool box
    #      keys as integer 1 but still PRINTs `True`, so print and key cannot
    #      share `mojo_cstr_or_int_str`).
    #   +1 `mojo_dict_slot_key_repr` — the one key-object renderer, so the
    #      emitted dict walker, `.keys()` and `.items()` cannot disagree.
    #   +2 `mojo_list_append_kinded_bool` / `_bytes` — the kinded appenders the
    #      key views use for the two domains whose object is not their word.
    # NOTE the base was already 998, not the 993 this ladder said: FIVE
    # pre-existing unledgered landing(s) are included in the 1003 (the same
    # drift this check exists to catch), and `--fix` wrote every quoted figure
    # above from the live scan.
    # 1151 -> 1153 (2026-12-24, codegen exception values: ONE name,
    # `mojo_exc_text_type` (`int64_t`, one `int64_t` parameter), the word ->
    # exception type tag question in `_isinstance_word`, `type(e)` and
    # `raise x`; `--fix` wrote every quoted figure from the live scan, which
    # also absorbed one pre-existing unledgered declaration).
    # 1165 -> 1166 (2026-12-26, mojo_word_str_view for `-> str` returns).
    # 1162 -> 1165 (2026-12-26, Mojo-source t-strings render TString text):
    # THREE names, the runtime render helpers the formal emitters call for a
    # `.mojo` t-string's fields: `mojo_tstring_render_part_int` (int64_t in,
    # char * out) and `_bool` (int64_t in, char * out) are word-shaped, and
    # `_double` (double in, char * out) is box-shaped by the live rule (a
    # double crosses as a box). Word 641 -> 643, box 642 -> 643, total
    # 1283 -> 1286. `--fix` wrote every quoted figure from the live scan.
    # 1166 -> 1167 (2026-12-27, mojo_needle_str: the left operand of `in <str>`).
    # 1184 -> 1185 (2026-12-29, mojo_unicodedata_lookup, `char *` in and out).
    # 1185 -> 1191 (2026-12-29, the unknown-domain no-default pop typed-path
    # fix, doc deleted with it):
    # SIX names — the unknown-domain no-default pop family (its miss raises the
    # real catchable KeyError CPython's no-default pop raises, its hit answers
    # the slot's own boxed kind) and the unknown-domain scalar setdefault, over
    # the three key domains plus the two word-key twins:
    # `mojo_dict_pop_boxed_raise` / `mojo_dict_pop_bytes_boxed_raise` /
    # `mojo_dict_pop_none_key_boxed_raise` / `mojo_dict_pop_boxed_raise_kw` and
    # `mojo_dict_setdefault_boxed` / `mojo_dict_setdefault_boxed_kw`. All six
    # are box-shaped by the live rule (the `MojoDict *` receiver crosses as a
    # box), so box 644 -> 650 and total 1306 -> 1312, the word figure unmoved;
    # `--fix` wrote every quoted figure from the live scan.
    # 1191 -> 1192 (2026-12-29, mojo_exc_obj_or_msg, word-shaped).
    # 1192 -> 1193 (2026-12-29, dict.popitem() returned 0 / never raised):
    # ONE name, `mojo_dict_popitem` (MojoList * out, MojoDict * in), the
    # last-inserted (key, value) pair pop with the real empty-dict KeyError.
    # Box-shaped by the live rule (MojoDict * in, MojoList * out), so box
    # 650 -> 651 and total 1313 -> 1314; `--fix` wrote every quoted figure
    # from the live scan.
    # 1193 -> 1199 (2026-12-29, setdefault no-arg/None/double default):
    # SIX names — the no-arg/None-default setdefault (inserts None, answers
    # the slot's boxed word) and the double-default setdefault (typed and
    # boxed-for-unknown-domain), over the str key plus their word-key twins:
    # `mojo_dict_setdefault_none` / `mojo_dict_setdefault_double` /
    # `mojo_dict_setdefault_boxed_double` /
    # `mojo_dict_setdefault_none_kw` / `mojo_dict_setdefault_double_kw` /
    # `mojo_dict_setdefault_boxed_double_kw`. All six are box-shaped by the
    # live rule (the `MojoDict *` receiver crosses as a box), so box 651 ->
    # 657 and total 1314 -> 1320, the word figure unmoved; `--fix` wrote every
    # quoted figure from the live scan.
    for header, want in (('fire_runtime.h', 1199),   # --fix writes the live figure
    # 1132 -> 1133 (2026-12-16, syncing the census after the bytes-enumerate
    # pair repr fix): ONE name, `mojo_repr_list_pairs_b` (`char *`, one
    # `MojoList *` parameter), the box-shaped sibling of the int/str/double
    # pair renderers that routes a bytes second slot through `mojo_bytes_repr`
    # instead of the int fallback reading the pointer word. Word stays 617,
    # box 635 -> 636, total 1252 -> 1253 and the word share 49.3% -> 49.2%;
    # `runtime/fire_runtime.c` grew to 1420 KB.
    # 1131 -> 1132 (2026-12-15, landing the file-flush fix): ONE name, read
    # off the call on the live header: `mojo_flush` (`void`, one
    # `MojoFileHandle` parameter) -- the runtime half of `f.flush()` on an
    # open() handle, which had no lowering arm in either file-handle path
    # and raised AttributeError from the unknown-receiver stub compiled.
    # Word-shaped by the live rule (a `void *` parameter is one word), so
    # word 616 -> 617, box stays 635, total 1251 -> 1252; it is defined in
    # the core runtime unit in both `#if USE_PYTHON` arms, so the §6
    # exported row moves with the word row (520 -> 521) and, taking a
    # `void *` parameter, the handle count with it (76 -> 77), reachable
    # unchanged at 444 and the unexported gap unchanged at 96. Declared
    # OUTSIDE the `__MOJO_STDLIB_MODE__` guard its neighbours use, because
    # nothing in the Mojo stdlib defines `mojo_flush` (the guard exists
    # for the stdlib-defined open/close pair), so a stdlib-mode unit that
    # lowers `.flush()` must still see the prototype.
    # 1080 -> 1101 (2026-12-13, the `gate-formal-doc-truth` census repair):
    # TWENTY-ONE net declarations, read off the header by diffing the scan
    # at the 1080 rung (33c2ea2ff) against HEAD -- 21 added, none removed,
    # none of them this repair's work. Added: the dataclass-construction
    # trio (`mojo_dc_construct_registered`, `mojo_dc_construct_words`,
    # `mojo_register_dc_construct`), the dynamic context-manager triples
    # (`mojo_dyn_cm_enter`, `mojo_dyn_cm_exit_exc`, `mojo_dyn_cm_exit_normal`),
    # `mojo_dyn_gen_throw`, the module-global pair
    # (`mojo_module_global_try_get`, `mojo_register_module_global`),
    # `mojo_register_struct_alloc`, `mojo_struct_alloc_by_tag`,
    # `mojo_struct_set_data_field`, the list pack/unpack pair
    # (`mojo_pack_list_elems`, `mojo_unpack_list_elems`),
    # `mojo_argv0`, `mojo_box_none_if_null`, `mojo_path_parents`,
    # `mojo_raise_too_many_positional`, `mojo_sys_modules`,
    # `mojo_sys_warnoptions` and `mojo_word_subscript_str` (15 word-shaped,
    # 5 of them taking a `void *` parameter). Net: word 584 -> 599,
    # box 616 -> 622, total 1200 -> 1221; `--fix` wrote every quoted figure
    # from this scan, and the §2.2 percentage moved 48.7% -> 49.1% with it.
    # The §6 triple moved with the word row, measured (not scanned) by
    # `test_formal_runtime_link.py` on both architectures: 584/505/434 ->
    # 599/520/444, handles 71 -> 76 (the five added `void *`-parameter
    # words), so the unexported gap stays 79 -- which is why --fix's
    # derived gap figure needed the measured exports row under it.
    # 1080 -> 1101 (2026-12-13, the gate fix for `rthdrscan`): TWENTY-ONE
    # names, none removed and none re-signed, read off the header by diffing
    # the scan at 5946b8ffa (the rung below) against HEAD, in eight commits
    # that landed after that rung without one — the drift this ladder exists
    # to catch, and the red the gate ledger filed at 264098acae (first bad
    # 9f94e7ad95, last good 6239255672). Word 584 -> 599 (+15), box 616 ->
    # 622 (+6), total 1200 -> 1221; `--fix` wrote every quoted figure from
    # this scan.
    #   +7  511416538 (summarize_stats round 6, alloc-by-tag registry +
    #       os.name/parents): `mojo_argv0`, `mojo_module_global_try_get`,
    #       `mojo_register_module_global`, `mojo_register_struct_alloc`,
    #       `mojo_struct_alloc_by_tag` and `mojo_struct_set_data_field` are
    #       word-shaped; `mojo_path_parents` returns a `MojoList *` (box).
    #   +5  fbd90085e (the a20n91 dataclass-fields landing):
    #       `mojo_dc_construct_registered`, `mojo_dc_construct_words` and
    #       `mojo_register_dc_construct` are word-shaped;
    #       `mojo_sys_modules` (`MojoDict *` out) and `mojo_sys_warnoptions`
    #       (`MojoList *` out) are box-shaped.
    #   +3  7342f4a79 (dyn-cm dispatch for word managers):
    #       `mojo_dyn_cm_enter` / `_exit_normal` / `_exit_exc`, all
    #       word-shaped.
    #   +1  479916de6 (sync-generator throw at the yield):
    #       `mojo_dyn_gen_throw` — box-shaped (its `int64_t *out_yielded`
    #       out-parameter crosses as a box).
    #   +2  820f02255 (prelude sort, integer Scalar elements):
    #       `mojo_pack_list_elems` / `mojo_unpack_list_elems`, both
    #       box-shaped.
    #   +1  903067cce (unknown-arity spread consumer):
    #       `mojo_raise_too_many_positional`, word-shaped.
    #   +1  ccb869dd9 (cpp backend, str-keyed subscripts):
    #       `mojo_word_subscript_str`, word-shaped.
    #   +1  a6ab8d09e (self-host recover from upstream churn):
    #       `mojo_box_none_if_null`, word-shaped.
    # All twenty-one are defined in `runtime/fire_runtime.c`, the core
    # runtime unit, so the §6 exported row moves with the word row; five
    # of the fifteen new word-shaped names take a `void *` parameter
    # (`mojo_register_module_global`, `mojo_register_struct_alloc`,
    # `mojo_struct_set_data_field`, `mojo_dc_construct_words`,
    # `mojo_register_dc_construct`), so the heap-handle set grows by five
    # with them — the §6 triple is re-measured by
    # `test_formal_runtime_link.py`, not scanned here.
    # 1054 -> 1080 (2026-12-12, the `gate-formal-doc-truth` census repair):
    # TWENTY-SIX net declarations, read off the header by diffing the scan
    # at the 1054 rung (cd8265f2c) against HEAD -- 29 added, 3 removed, none
    # of them this repair's work. Added: the dict None-key pop family
    # (`mojo_dict_pop_none_key_{boxed,double,int,str,tagged}`), the
    # sep-or-none pair (`mojo_str_sep_or_none`, `mojo_bytes_sep_or_none`),
    # the hasher updates (`mojo_hasher_update_{bytes,double,float}`), the
    # fp16/bfloat16 bit readers (`mojo_half_to_bits`,
    # `mojo_bfloat16_to_bits`), `mojo_bytes_free`,
    # `mojo_builtin_type_handle`, `mojo_dict_adopt_key`,
    # `mojo_dict_union_spread`, `mojo_func_value_repr`, `mojo_open_vf`,
    # `mojo_percent_int_word`, `mojo_raise_key_error_{int,none}`,
    # `mojo_raise_unexpected_keyword`, `mojo_re_getattr_ex`,
    # `mojo_register_setattr_dispatch`, `mojo_register_struct_str`,
    # `mojo_setattr_any`, `mojo_str_struct_word`,
    # `mojo_unbox_keep_none_bool` and `mojo_unbox_ptr` (11 word-shaped).
    # Removed: `mojo_bytes_translate_del` (box-shaped), `mojo_sprintf_ptr`
    # and `mojo_open_default` (both word-shaped). Net: word 575 -> 584,
    # box 599 -> 616, total 1174 -> 1200; `--fix` wrote every quoted figure
    # from this scan, and the §2.2 percentage moved 49.0% -> 48.7% with it.
    # The §6 triple moved with the word row, measured (not scanned) by
    # `test_formal_runtime_link.py` on both architectures: 575/496/426 ->
    # 584/505/434, handles 70 -> 71 (the two added `void *`-parameter words
    # `mojo_func_value_repr` / `mojo_setattr_any` less the removed
    # `mojo_sprintf_ptr`), so the unexported gap stays 79 -- which is why
    # --fix's derived gap figure needed the measured exports row under it.
    # 1047 -> 1054 (2026-12-10, the lazy-range family, landed on master while
    # the runtime-link census repair was being landed): SEVEN declarations —
    # `mojo_range_lazy`, `mojo_range_len`, `mojo_range_get`,
    # `mojo_is_lazy_range`, `mojo_range_repr`, `mojo_range_contains_words`,
    # `mojo_range_contains_double_words` — of which SIX are word-shaped (the
    # seventh takes a `double` parameter; word 569 -> 575, total 1167 ->
    # 1174). All six are in the core runtime unit, so the dylib exports them
    # all and the §6 triple moved 569/490/423 -> 575/496/426: three of the six
    # (`mojo_range_lazy`, `mojo_is_lazy_range`, `mojo_range_contains_words`,
    # no `void *` parameter) are reachable, the other three take a `void *`
    # handle (the handle set 67 -> 70). The unexported gap is unchanged at 79.
    # 1041 -> 1047 (2026-12-10, the runtime-link census repair): SIX names over
    # the 1041 figure. FIVE landed on master after that rung without one — the
    # same unledgered-declaration drift this check exists to catch, and what
    # `--fix` rewrote the literal to 1046 for — and the SIXTH is `heap_malloc`:
    # declared in `fire_runtime.h` as
    # `__attribute__((used)) void *heap_malloc(int64_t size);`, which the
    # scanner read as base `__attribute__` and dropped. It is the formal
    # backend's own allocator (`arm64_codegen._emit_heap_alloc` emits the call),
    # so it was the one entry point the ABI table was missing while the dylib
    # exported it. Attribute-prefixed declarations are scanned now, and
    # `test_attribute_prefixed_declarations_are_seen` is the pin. It adds 1 to
    # the word / exported / reachable rows at once (a `void *` return, no
    # `void *` parameter), which is why the §6 triple moved 568/489/422 ->
    # 569/490/423 with the unexported gap unchanged at 79.
    # 1025 -> 1026 (2026-12-09, the empty-message exception raise): ONE name,
    # `mojo_exc_set_empty` (`int64_t` in, void out -- word-shaped), the type tag
    # plus the empty message and object every message-less StopIteration/raise
    # now sets. The word figure moved 557 -> 558 and the total 1145 -> 1146;
    # `--fix` wrote every quoted figure from the scan.
    # 1026 -> 1041 (landing the mixed-struct generator yield work): FIFTEEN
    # names over the 1026 figure, in two groups read off the live header.
    #   +12  landed on master after the 1026 rung without one -- the drift
    #        this job was disabled for carrying: `mojo_exc_free`,
    #        `mojo_raise_name_error` and `mojo_str_own` are word-shaped
    #        (word 558 -> 561); the nine box-shaped are the `in`-membership
    #        pair (`mojo_list_contains_int_in_double_list`,
    #        `mojo_list_contains_double_in_double_list`), the globals-overflow
    #        pair (`mojo_globals_overflow_get_boxed`,
    #        `mojo_globals_overflow_merge`) and the five `mojo_set_*_struct`
    #        entry points (box 588 -> 597).
    #   +3   this landing: `mojo_box_from_ptr` and `mojo_box_ptr_word`
    #        (`int64_t` in, `int64_t` out) and `mojo_str_word` (`void *` in,
    #        `char *` out) -- all word-shaped (word 561 -> 564, total
    #        1146 -> 1161).
    # `--fix` wrote every quoted figure from this scan, and the rthdrscan
    # job's `disabled=` marker comes off in the same commit: the scan is
    # green again, so there is nothing left for the switch-off to declare.
    # 993 -> 1006 (2026-12-08, the coercion-site sweep, landed 2026-12-09):
    # TWO names from this landing, `mojo_int_of_double` (`int64_t` out,
    # `double` in -- word-shaped by the live rule, the exact `int(float)`
    # conversion) and `mojo_raise_overflow_error` (`char *` argument --
    # box-shaped, the OverflowError twin of `mojo_raise_value_error`). The
    # other TEN are pre-existing unledgered drift from master's own commits
    # (live 1004 on master against this rung's 993) and are not this
    # landing's; `--fix` wrote the rung and every quoted figure from the
    # same scan.
    # 986 -> 987 (2026-12-05): ONE name, `mojo_os_path_getmtime` (a3f31789e,
    # "compiled os.path.getmtime: runtime mojo_os_path_getmtime + lowering"),
    # which landed without a rung — the drift this check exists to catch. It
    # is box-shaped (a `double` return crosses the boundary), so the box figure
    # moved 566 -> 567 and the total 1102 -> 1103; `--fix` wrote every quoted
    # figure from this scan.
    # 976 -> 986 (2026-12-05, landing BUG-2026-032): TEN names, read off the
    # call. THREE are this landing's — the `_kw` twins of the readers of a
    # RECORDED dict slot read, all receiver-`MojoDict *` (box-shaped by the
    # live rule): `mojo_dict_repr_slot_kw` / `mojo_dict_str_slot_kw` (`char *`
    # out) and `mojo_dict_subscript_tagged_kw` (`int64_t` out). The codegen's
    # (dict, key, kind) record now carries a word key under a 'word' kind, and
    # each twin runs `_kw_kind`'s three-arm dispatch where the char* spelling
    # cast the word to a C string pointer and dereferenced it — the escaping
    # read's SIGSEGV. The other SEVEN are pre-existing unledgered drift this
    # landing's `--fix` repaired: the six `mojo_template_*` t-string entries
    # (0578c9397, PEP 750) and `mojo_interpolation_new` (6159f08cc) merged
    # without a rung, so the ladder said 976 while the live header read 983 —
    # rthdrscan was red on the count alone before this landing.
    # 920 -> 923 (2026-12-02, the funcs class): `mojo_list_append_list_key` (a tuple sort key
    # ordered elementwise) and `mojo_min_kinded` / `mojo_max_kinded` (min/max by element kind).
    # 918 -> 920 (2026-12-02, stage 5c E2): the word-key twins `mojo_dict_get_int_or_kw`
    # and `mojo_dict_get_or_tagged_kw` of the two defaulted getters.
    # 916 -> 918 (2026-12-02, stage 5c E2): `mojo_dict_subscript_tagged` (every kind boxed
    # for an identity or truth test on a dict entry) and `mojo_dict_get_int_or` /
    # `mojo_dict_get_or_tagged` (d.get(key, default) in one lookup, int and mixed domains).
    # 915 -> 916 (2026-12-01, stage 5c E1): ONE name, `mojo_word_is_bool`, the
    # identity test for `x is True` / `x is False` on a tagged word.
    # 914 -> 915 (2026-12-01, the None test on a dict entry): ONE name,
    # `mojo_dict_subscript_tagged`, the dict read with every kind boxed.
    # 913 -> 914 (2026-12-01, the None-keeping untyped element read for `== None`
    # against a box): ONE name, `mojo_list_get_untyped_keep_none`, the twin of
    # `mojo_list_get_untyped` that keeps a None element as its box.
    # 909 -> 913 (2026-12-01, the self-hosted codegen fixes b148273ce, fbe410968,
    # 61a69d2ee): FOUR names, read off the header by diffing the scan at
    # c75e75fbf^ (908) against HEAD (913), none removed:
    #   +1  `mojo_register_struct_repr` (b148273ce) — the cross-module struct
    #       repr hook, `fn(word)` -> the struct's repr text or NULL.
    #   +1  `mojo_repr_box` (b148273ce) — repr() of a tagged box word, NULL
    #       when the word is not a box.
    #   +1  `mojo_repr_struct_word` (fbe410968, "struct values in a dict print
    #       as structs") — no header comment; the commit subject is the record.
    #   +1  `mojo_dict_str_slot` (61a69d2ee, "dict str() of a slot: its own text,
    #       not its repr") — no header comment; the commit subject is the record.
    # The prose figures were rewritten from this scan by `--fix`.
    # 622 -> 623 (2026-10-30, merging master in): ONE name, read off the call
    # on the MERGED header, which is the whole delta — the two sides of this
    # merge share the other 622, and the branch's 616 -> 622 rung above already
    # accounts for the six master had merged in before this branch cut:
    #   +1  `mojo_cleanup_push_cattr` (3f44ffd96, "CODEGEN: class-attr instance
    #       reads fall back to the class; unwind restores class-attr cells") —
    #       the unwind thunk that writes a class-attribute cell's entry value
    #       back to its global when the exception unwinds past it. It is the
    #       ONLY declaration master added past this branch's base, which is why
    #       the branch's note for the integrator predicted this exact step:
    #       622 -> 623, 725 -> 726, 425 -> 426, word stays 300, and `--fix`
    #       wrote the numbers into every quote from this scan. Box-shaped by
    #       the live rule: its `void **slot` is pointer depth 2 — an address
    #       the callee dereferences and writes through — and depth 2 is the
    #       out-parameter shape this path cannot name (`_ctype_is_word`'s
    #       depth-exact rule), so it is the whole 425 -> 426 movement and the
    #       word row does not move.
    # 616 -> 622 (2026-10-30, gate fixup; rthdrscan red on 616 vs 622 at the
    # 4a845151 gate): SIX names, all read off the call at 9b1fa9066, and the
    # whole delta — the last --fix sync (80cb5cb62) carries none of them:
    #   +1  `mojo_list_set_kinds_uniform` (47e56285b, "CODEGEN_
    #       materialized_container_has_no_element_type: fix opaque arm") — the
    #       uniform-kind store the opaque-arm bb_dict branch emits once a
    #       container's element type is known; it landed, was REVERTED
    #       (4668f0d5e) with its first fix, and came back with the re-fix, so
    #       the header carries the name from the re-land, not the original.
    #   +2  `mojo_cstr_slice_n` / `mojo_cstr_region_eq_n` (d86e43269, "runtime:
    #       add length-aware ...", root-cause fix for the quadratic tokenizer
    #       scan) — the length-aware twins of `mojo_cstr_slice` / region-eq for
    #       a caller that already holds the string length, so the scan does not
    #       re-walk from byte 0; the emission side (emit_calls.py) still owes
    #       the `_n` call sites, so this is a partial fix's census again.
    #   +1  `mojo_raise_zero_division` (0bb162ea6, "Integer division by zero
    #       raises ZeroDivisionError on the compiled path") — the raiser
    #       `mojo_int_divisor()` routes its divisor through, so `x // 0`,
    #       `x / 0` and `x % 0` raise a real, catchable ZeroDivisionError
    #       instead of the bare C division that answered 0 on arm64.
    #   +1  `mojo_box_from_double` (d18e106c6, "codegen: box a float passed to
    #       an int64_t parameter beside integers") — the double -> box bridge
    #       the argument coercion emits when a possibly-double actual meets an
    #       int64_t parameter.
    #   +1  `mojo_float_arith_select` (9b1fa9066, "a float-possible parameter's
    #       + - * answers a double when it is one") — the run-time picker
    #       between the precomputed integer and double answers of + - * whose
    #       one operand is a float-possible parameter: a double box when either
    #       raw operand word is a double box, the integer otherwise.
    # Three of the six are word-shaped (the two `_n` string readers and the
    # raiser) and three box-shaped (the two double bridges and the uniform-kind
    # store), which is the whole 297 -> 300 word and 422 -> 425 box movement in
    # the quoted figures — a pure renumbering `--fix` wrote from this scan, not
    # an addition. `mojo_int_divisor` is NOT in the count: it is `static
    # inline` in fire_runtime.h (its body is the inline that every integer
    # `/`, `%` and `//` routes its divisor through), so it has no external
    # symbol and is exactly like the other inline helpers this scan excludes.
    # 610 -> 615 (2026-10-27, gate fixup on the integ batch 08e9229bf):
    # TWO names, both read off the call at 2cf8a3358 ("Partial fix for dict
    # slot read root cause") — `mojo_dict_slot_kind` (the MOJO_KIND byte of
    # one `_DictSlot.kind`, the per-slot-kind read the dict repr now asks
    # through) and `mojo_dict_repr_slot` (the same slot's rendered value).
    # The codegen temp-tracking half of that campaign is still open in its
    # doc, so this is a partial fix's census, not a closure. This rung also
    # closes a PRE-BATCH drift, measured rather than inferred: the literal
    # was 610 while the live scan read 613 at the pre-batch tip 6c8aba839 —
    # the ledger's newest rung above is 594 (2026-10-23), and the names
    # between 594 and 613 are the unledgered growth this file exists to
    # surface (rthdrscan was red on 610 vs 613 before the batch; the batch's
    # two are the 613 -> 615 step).
    # 593 -> 594 (2026-10-23, part 6 family S): `mojo_str_first_codepoint`
    # — the 1/2/3/4-byte lead-byte decode (NUL/empty -> 0) the spelling+
    # arity-gated `Codepoint.ord(<string>)` branch reaches, so `ord` on a
    # real char* answers the ordinal instead of the 0 stub the pre-branch
    # lowering gave a word receiver. One name; `--fix` closed the drift.
    # 581 -> 582 (2026-10-19, f79e8b2f): `mojo_str_codepoint_len` — the UTF-8
    # codepoint count the compiled `len()` now routes through for a `str`, so
    # `len("…")` counts characters instead of bytes (the fix for
    # `CODEGEN_len_of_a_non_ascii_string_counts_bytes`). One name; the commit
    # that added the declaration did not touch this ladder, so `--fix` closed
    # the drift.
    # 580 -> 581 (2026-10-10, 38d19a52): `mojo_str_register` — the registration
    # a codegen-emitted `_mojo_register_str_pool` startup constructor makes once
    # per `__rodata` literal, so `mojo_boxed_is_str` can answer a string's
    # provenance (registered pool or live heap block) instead of its range
    # shape. One name, read off the call as always: the commit that added the
    # declaration did not touch this ladder, which is the drift this check
    # exists to catch, and `--fix` closed it.
    # 571 -> 573 (2026-10-04, `work/bugs7-1`), TWO names, and both are the
    # consolidation this file exists to make possible:
    #   +1  `mojo_repr_slot_kind`, THE renderer for "a slot of kind `kind` holds
    #       the word `v` -- what does that look like?". There were THREE copies
    #       of that answer -- `mojo_repr_list_kinds`' kind switch, the generated
    #       `_mojo_repr_pair` walker and the generated `_mojo_repr_dict` value
    #       chain -- and they had already drifted. One arm here now serves all
    #       three callers, and it OWNS its return on every arm so a caller can
    #       `free` without asking which one it got.
    #   +1  `mojo_dict_kind_byte`, the MOJO_KIND_* byte for one `_DictSlot.kind`.
    #       The two tag vocabularies exist because they answer different
    #       questions -- `_DictSlot.kind` is "which setter ran", the alphabet is
    #       "what is in the word" -- and this is the one place they meet.
    # Neither adds behaviour to a program, which is why the census figures that
    # follow are a pure renumbering: `--fix` wrote 573, 676, 269 and 503 into
    # every sentence that quotes them, from this scan and not from arithmetic.
    # 565 -> 570 (2026-10-04), FIVE names over two commits, neither of which
    # touched this ledger — which is the point of `--fix`, added with this
    # entry:
    #   +4  `mojo_str_startswith_from`, `mojo_str_endswith_from`,
    #       `mojo_str_rfind_from` and `mojo_str_count_from` (a35765a0, "str's
    #       [start[, end]] window was dropped"). The window family went from one
    #       three-argument `mojo_str_find_from` to a plain form plus an `_from`
    #       twin per method, mirroring the bytes-side search helpers: the
    #       windows were silently DROPPED, so `s.startswith(p, i)` compared
    #       from byte 0 — which is how the self-hosted tokenizer's
    #       `src.startswith(delim, j)` ended up testing the whole source
    #       against a one-character prefix. `mojo_str_find_from` is not a NEW
    #       name (it existed with three parameters), which is why the delta is
    #       four and not five.
    #   +1  `mojo_regex_split` (d8cdca63), `re.Pattern.split(text)`: the pieces
    #       between matches, with each participating capturing group emitted in
    #       place.
    # This rung is the one `bugs/CODEGEN_the_runtime_export_ladder_is_five_
    # behind.md` filed for, together with the five PROSE copies of the census
    # in `formal/model.py`, `build_stdlib_dylib.py` and
    # `FORMAL_known_limits`. Both are closed by the same thing: this
    # entry, its ladder rung, and `--fix`, which writes the live scan into
    # every quote from the table above rather than leaving five hand-typed
    # copies of a computed number to agree with each other. The doc went with
    # the fix.
    # Read off the call as always — `python3 test_runtime_header_scan.py
    # --fix` writes this number from the same scan — and NOT added up from the
    # two commits' own arithmetic, which is the mistake the 2026-10-02 merge
    # entries below record twice.
    # 561 -> 565 (2026-10-02, `bugs4-9`), FOUR names on the merged header
    # (its own ledger said five, from its base's 543 -> 548):
    #   +1  `mojo_str_cat_free`, the left-operand-releasing cat every repr
    #       walker is a chain of. It was a file-local `_cat_free` in
    #       fire_runtime.c and is now PUBLIC because the repr walkers the
    #       CODEGEN emits into every generated program are the same chain and
    #       were leaking the same N-1 buffers per printed container; a second
    #       copy emitted into the preamble would have been two
    #       implementations of one rule in two languages.
    #   +1  `mojo_dict_slot_double`, the double twin of `mojo_dict_slot_key`,
    #       for the same caller: the emitted dict repr walks slots by INDEX and
    #       `mojo_dict_get_double` takes a KEY, so a `kind == 1` slot had no
    #       reader and went to the generic element repr, which dereferences a
    #       word above 65536 — a double's IEEE-754 bits. `print({"c": 3.5})`
    #       was a SIGSEGV.
    #   +2  `mojo_raise_not_implemented` (the sixth typed raiser, beside the
    #       five above) and `mojo_module_not_compiled`, the codegen's half of
    #       it: a method call on a bare-imported module this compile never
    #       compiled used to return the module marker (an int64_t 0) unchanged,
    #       so `argparse.ArgumentParser(...)` "constructed" a parser that is not
    #       one and every later method echoed it back, silently, until an
    #       unrelated attribute read died naming an attribute of a class the
    #       program never built. Raising at the CALL is where it becomes true,
    #       and it is catchable.
    # The fifth, `mojo_char_at`, is NOT in this count: it is the same helper
    # master already had under the name `mojo_char_at_str` (5ba5a8aa, one day
    # after bugs4-9's base), and this merge keeps ONE of the two — master's
    # name, with bugs4-9's body, whose bounds are `mojo_cstr_slice`'s. Two
    # names for one immortal-table character accessor would have been two
    # implementations of one rule, which is what this file exists to catch.
                         ('fire_sqlite3.h', 22),
                         ('fire_zlib.h', 6),
                         ('fire_ssl.h', 13),
                         ('fire_ncurses.h', 18),
                         ('fire_python.h', 15)):
        got = exports(header)
        check(len(got) == want, f'{header}: {want} declarations scanned',
              f'got {len(got)}')


def test_non_exports_stay_excluded():
    """The fix must not start admitting things that are not exports.

    `static inline` helpers in the header have bodies and no external symbol;
    exporting them would put a name in the reflection table that the dylib
    cannot satisfy. Private and C-library names are excluded by contract
    (doc/ABI.md's public-symbol rule), and the scanner's own filter is what
    enforces it.
    """
    rt = exports('fire_runtime.h')
    for sym in ('mojo_bound_method_call_0',   # static inline
                'mojo_bound_method_call_8',   # static inline (variadic arity)
                'mojo_fnptr_call_kw_4',       # static inline (keyword twin)
                'mojo_fnptr_call_8',          # static inline (variadic arity)
                'mojo_maybe_bound_call_kw_0', # static inline (keyword twin)
                'mojo_uint64_from_int64',     # static inline
                '_Bool_select',                # static inline
                '__mojo_floordiv',             # static inline
                '_mojo_getline',               # static inline, leading _
                ):
        check(sym not in rt, f'fire_runtime.h: {sym} is correctly NOT exported')
    for sym in ('printf', 'malloc', 'free', 'strlen', 'memcpy'):
        check(sym not in rt, f'fire_runtime.h: C-library {sym} is not re-exported')


# Every place in the tree that QUOTES the census in prose, and which figure of
# it each one quotes. This table exists because five such places had all gone
# stale at the same time, in the same way, for the same reason: the census is
# computed (`formal.model.runtime_abi`, off the headers) and a COMMENT is a
# second copy of a computed number, so the copy drifts and nothing fails. The
# check below reads each figure out of the file it lives in and compares it with
# the live table, which is the difference between a comment and a derived
# figure — a comment cannot be derived, so the next best thing is to refuse to
# let it disagree.
#
# (path, a regex whose groups are the figures to compare, what those groups are)
# The regexes are deliberately specific — each names the SENTENCE, not just a
# number — because "some comment in this file contains 668" is not a check, and
# a loose one would pass on a stale figure sitting next to a correct one.
CENSUS_QUOTES = (
    ('formal/model/builtins.py',
     r'the shape answers the same question for all (\d+) entry\s*\n'
     r'# points the headers declare',
     ('total',)),
    ('formal/model/builtins.py',
     r'a rule that refuses all (\d+) entry points for that reason',
     ('total',)),
    # the round-1 correction: the split by RETURN TYPE alone, which is a
    # different question from the table's (every type crossing the boundary)
    # and so a different pair of figures -- quoted here because the doc quotes
    # it, and derived with `model`'s own word rule rather than by arithmetic.
    # `FORMAL.md` §2.2's census table and its `N of M` sentence. **This is the
    # gap whose bug doc was `FORMAL_phase2_export_ceiling_is_four_behind`**,
    # deleted with its fix on 2026-10-05 (fixed at commit 9e79c79e: the ten entry
    # points this describes are now in `FORMAL.md`, the `word` row is checked by
    # `test_formal_runtime_link.py` as well as here, and `test_runtime_header_scan.py
    # --fix` keeps `FORMAL.md` §2.2 and `formal/build.py`'s docstring in step —
    # so the doc's name is no longer citable and this comment carries the
    # history instead), and the reason it went unnoticed is worth recording: §6's
    # phase-2 table IS checked, by `test_formal_runtime_link.py` — but that job is
    # in the `proofs` bucket only, so the gate never ran it, and §2.2's copy of
    # the same census was in no table at all. Ten entry points landed,
    # `fire_runtime.h` grew 565 → 580, and every published figure stayed where it
    # was.
    #
    # §6's phase-2 `exported`/`reachable` rows are deliberately NOT here: they
    # are `runtime_abi() ∩ (the dylib's own export table)`, which needs a built
    # library, and `live_census()` reads headers only. `test_formal_runtime_link.py`
    # is the check for those two, and the `word` row is in both.
    ('FORMAL.md',
     r'\| entry points across \*\*\d+\*\* headers \| \*\*(\d+)\*\* \|',
     ('total',)),
    ('FORMAL.md',
     r'\| `fire_runtime\.h` (\d+), `fire_sqlite3\.h`',
     ('fire_runtime_h',)),
    # The per-header breakdown's OTHER moved figure. `fire_runtime_h` above
    # was the only per-header count in this table, so when
    # `fire_async_runtime.h` grew 16 -> 19 (the dyn-async registry,
    # 8bb30c2fe) `--fix` could not write it and `formal-doc-truth` stayed red
    # on a figure no tool owned: master's own recount (1125 / 550 / 1006,
    # landed 2026-12-09) moved every figure --fix DOES own and left this one
    # at 16, the exact gap this row closes. The three new names:
    # `mojo_dyn_async_register` (the ops struct crosses in) and
    # `mojo_dyn_async_lookup` (it crosses out as the return) are box-shaped,
    # `mojo_dyn_async_unregister` (`void *` in, void out) is word-shaped.
    ('FORMAL.md',
     r'`fire_async_runtime\.h` (\d+)',
     ('fire_async_runtime_h',)),
    # The REST of the per-header breakdown, for the same reason as the two rows
    # above: `formal-doc-truth` checks every count in that note, and a count no
    # row owns is a count a human edits at merge time. `fire_coro.h` sat at 11
    # while the header declared 12 until these rows existed, and the section's
    # other eight counts had never been owned at all. Each pattern is anchored
    # on the NEXT header in the note so it cannot match a count quoted
    # elsewhere in the document.
    ('FORMAL.md',
     r'`fire_sqlite3\.h` (\d+), `fire_ncurses\.h`',
     ('hdr_fire_sqlite3_h',)),
    ('FORMAL.md',
     r'`fire_ncurses\.h` (\d+), `fire_python\.h`',
     ('hdr_fire_ncurses_h',)),
    ('FORMAL.md',
     r'`fire_python\.h` (\d+), `fire_async_runtime\.h`',
     ('hdr_fire_python_h',)),
    ('FORMAL.md',
     r'`fire_ssl\.h` (\d+), `fire_coro\.h`',
     ('hdr_fire_ssl_h',)),
    ('FORMAL.md',
     r'`fire_coro\.h` (\d+), `fire_cuda\.h`',
     ('hdr_fire_coro_h',)),
    ('FORMAL.md',
     r'`fire_cuda\.h` (\d+), `fire_metal\.h`',
     ('hdr_fire_cuda_h',)),
    ('FORMAL.md',
     r'`fire_metal\.h` (\d+), `fire_zlib\.h`',
     ('hdr_fire_metal_h',)),
    ('FORMAL.md',
     r'`fire_zlib\.h` (\d+), `fire_alloc_census\.h`',
     ('hdr_fire_zlib_h',)),
    ('FORMAL.md',
     r'`fire_coro_ctx\.h` (\d+), `fire_compiler_rt\.h`',
     ('hdr_fire_coro_ctx_h',)),
    ('FORMAL.md',
     r'`fire_compiler_rt\.h` (\d+);',
     ('hdr_fire_compiler_rt_h',)),
    ('FORMAL.md',
     r'\| \*\*word in, word out\*\* \| \*\*(\d+)\*\* \|',
     ('word',)),
    ('FORMAL.md',
     r'\| not word-shaped \| \*\*(\d+)\*\* \|',
     ('box',)),
    # The same sentence's PERCENTAGE is a third derived figure, and the one the
    # fixer used to leave behind: 9bd4ce75c moved the total 940 -> 942 with
    # `word` unchanged, `--fix` rewrote the two counts it could see, and the
    # published share stayed at 45.9% — the ratio of the OLD pair — until
    # formal-doc-truth went red on it. A derived figure a tool does not write is
    # a figure a human has to remember.
    ('FORMAL.md',
     r'So \*\*(\d+) of (\d+) \(([\d.]+)%\)\*\* is the reachable-surface ceiling',
     ('word', 'total', 'word_pct')),
    # The RESTATEMENTS of the census outside §2.2's table (§3.2's non-word
    # sentence, §5's "N of the box-crossing", §6's phase-2 word row and the two
    # sentences below it). They are in this table because they were exactly what
    # a hand refresh missed: a rung that adds a word-shaped entry point moves
    # `word` and leaves `box` alone, and the §3.2 sentence quotes `box` where
    # §2.2's table is the thing a person edits. They are read with the same
    # `live_census()` the table's own rows use, and `--fix` writes them, so a
    # refresh cannot stop at the table again.
    ('FORMAL.md',
     r'So the \*\*(\d+)\*\* non-word entry points',
     ('box',)),
    ('FORMAL.md',
     r'the (\d+)\s*\nbox-crossing entry points of §2\.2',
     ('box',)),
    ('FORMAL.md',
     r'and the (\d+) become callable',
     ('box',)),
    ('FORMAL.md',
     r'\| word-shaped entry points \(`runtime_abi`\) \| (\d+) \| (\d+) \|',
     ('word', 'word')),
    ('FORMAL.md',
     r'gaps between the\s+(\d+) of the row above',
     ('word',)),
    ('FORMAL.md',
     r'\*\*(\d+) of the (\d+)\*\* the dylib\s+does not export',
     ('export_gap', 'word')),
    ('formal/build.py',
     r'§3\.1 for the word-shaped surface \((\d+) entry points, (\d+) of them '
     r'word-shaped,',
     ('total', 'word')),
    ('build_stdlib_dylib.py',
     r"of `fire_runtime\.h`'s (\d+)\n\s*entry points",
     ('fire_runtime_h',)),
    # The three figures OUTSIDE §2.2's table that a census refresh still has
    # to move, each added after a gate repair did it by hand: §1's size of the
    # runtime translation unit (the header grew, the .c grew with it, and
    # `799 -> 803 KB` is a figure `formal-doc-truth` checks), §11's restatement
    # of the word-in/word-out pair, and §6's "not the N of §2.2". All three are
    # derived from data `live_census()` already has, so leaving them out made
    # `--fix` hand a human three numbers at merge-conflict time — which is the
    # mechanism of the `gate-formal-doc-truth` reds, not a separate concern.
    ('FORMAL.md',
     r'`runtime/fire_runtime\.c` \((\d+) KB\)',
     ('fire_runtime_c_kb',)),
    ('FORMAL.md',
     r'\*\*(\d+) of (\d+)\*\* entry points are word-in/word-out',
     ('word', 'total')),
    ('FORMAL.md',
     r'not the \**(\d+)\** of §2\.2',
     ('word',)),
)

# The same table plus the count this file asserts on `fire_runtime.h` itself.
# It is a LITERAL IN CODE rather than prose, so it is not checked a second time
# (`test_every_declaration_is_seen` already compares that number against the
# live scan, by a better route) — but it IS rewritten by `--fix`, because a
# figure a tool has to leave to a human is a figure that gets edited in some of
# its five places.
LADDER_QUOTE = (
    'test_runtime_header_scan.py',
    r"\('fire_runtime\.h', (\d+)\)",
    ('fire_runtime_h',),
)
FIXABLE_QUOTES = CENSUS_QUOTES + (LADDER_QUOTE,)


def live_census():
    """Every figure the prose quotes, read off the headers exactly once.

    `return_word`/`return_box` are the split the round-1 correction in
    `FORMAL_known_limits` quotes: the RETURN type alone, with the
    argument list not counted. That is a different question from the table's
    ("every type crossing the boundary"), so it is a different pair of numbers
    from the same table -- asked with `model`'s own word rule rather than by
    arithmetic on the table's figures, because the two questions are answered
    by two different predicates and subtracting one from the other would
    answer neither.

    `word_pct` is the share §2.2 publishes beside those two counts. It is
    derived HERE, from the same two figures the table publishes, with the same
    one-decimal rounding `test_formal_doc_truth.py` checks against — because a
    percentage written down beside a count is a second copy of the ratio, and
    the copy that no tool writes is the copy that goes stale.

    `fire_runtime_c_kb` is §1's size of the runtime translation unit, which is
    not an entry-point count at all but moves with the same scan: a header that
    gained three declarations got a `.c` that grew by seven lines, and
    `formal-doc-truth` checks the published KB against the file. It is derived
    from the file itself rather than restated, for the same reason as above.

    `export_gap` is §6 phase 2's "N of the M the dylib does not export at all",
    and it is the ONE figure here that is arithmetic on the DOCUMENT rather
    than read off the tree: N = M - the published `exports` row. That row is a
    measurement of the built library (`test_formal_runtime_link.py`, proofs
    only), so re-measuring it here would mean building the dylib in a check
    that must stay import-and-compare. Deriving N from the two published
    figures keeps the document internally consistent when `--fix` moves M —
    without it, refreshing M leaves N describing the old pair, which is the
    exact red `gate-formal-doc-truth` was filed for. If the `exports` row ever
    moves, the link test is the one that fails, and it owns that number.
    """
    sys.path.insert(0, HERE)
    from formal import model as M
    abi = M.runtime_abi()
    total = len(abi)
    word = sum(1 for e in abi.values() if e['word'])
    box = total - word
    sqlite = {k: e for k, e in abi.items() if 'sqlite' in k}
    return_word = 0
    for e in abi.values():
        base, depth = M._parse_ctype(e['ret'])
        if M._ctype_is_word(base, depth, in_return=True):
            return_word += 1
    import reflect
    hdr_dir = M._runtime_header_dir()
    try:
        published = open(os.path.join(HERE, 'FORMAL.md'),
                         encoding='utf-8').read()
    except OSError:
        published = ''
    exported = re.search(r'actually \*\*exports\*\* \| (\d+) \|', published)
    return {
        'total': total,
        'word': word,
        'box': box,
        'word_pct': round(100 * word / total, 1) if total else 0.0,
        'fire_runtime_c_kb': round(os.path.getsize(
            os.path.join(HERE, 'runtime', 'fire_runtime.c')) / 1024),
        'export_gap': word - int(exported.group(1)) if exported else None,
        'return_word': return_word,
        'return_box': total - return_word,
        'sqlite_word': sum(1 for e in sqlite.values() if e['word']),
        'sqlite_total': len(sqlite),
        'fire_runtime_h': len(reflect.collect_runtime_exports_h(
            os.path.join(hdr_dir, 'fire_runtime.h'))),
        'fire_async_runtime_h': len(reflect.collect_runtime_exports_h(
            os.path.join(hdr_dir, 'fire_async_runtime.h'))),
        # §2.2's per-header breakdown, one key per header, because every count
        # in that note is checked and therefore every count needs an owner.
        # `hdr_fire_alloc_census_h` is deliberately not a quote row: that header
        # is behind a build flag and `runtime_abi()` excludes it, so it is not
        # part of the total and must not be rewritten from a scan of it.
        **{('hdr_' + h.replace('.', '_')): len(
               reflect.collect_runtime_exports_h(os.path.join(hdr_dir, h)))
           for h in sorted(os.listdir(hdr_dir)) if h.endswith('.h')},
    }


def rewrite_quoted_figures():
    """Write the live census into every place that quotes it. Returns the
    number of files whose text changed.

    This is the OTHER half of `test_the_quoted_census_is_the_live_census`, and
    it exists because a check that can only say "no" sends the person who
    broke it to the header, reads the number off it by hand, and edits five
    files — which is exactly the manual step that let all five go stale at
    same moment in the first place. `--fix` performs the substitution the check
    would have performed, from the same regexes, so the two cannot disagree
    about which sentence is the quote.

    It is NOT called by the check. The check compares; this rewrites. Keeping
    them one function would make the gate's verdict depend on whether the tree
    was writable, and would make a stale figure self-healing — which is how a
    figure stops being checked at all.
    """
    live = live_census()
    touched = []
    # One pass per FILE, not per row: several rows name the same file, and the
    # in-memory helper applies them in table order to the text it is building,
    # so the write happens once and cannot interleave with itself.
    for path in dict.fromkeys(p for p, _pattern, _keys in FIXABLE_QUOTES):
        full = os.path.join(HERE, path)
        try:
            with open(full, encoding='utf-8') as f:
                text = f.read()
        except OSError as e:
            print(f'skip  {path}: {e}')
            continue
        for pattern in (pat for p, pat, _keys in FIXABLE_QUOTES
                        if p == path):
            if re.search(pattern, text) is None:
                print(f'skip  {path}: no text matches {pattern!r} — the quote '
                      f'is gone, and a tool cannot put prose back')
        new, moves = quoted_figure_fixes(text, path, live)
        if new == text:
            continue
        with open(full, 'w', encoding='utf-8') as f:
            f.write(new)
        touched.append(path)
        print(f'fixed {path}: ' + ', '.join(
            f'{key} {old} -> {value}' for old, key, value in moves))
    return len(touched)


def quoted_figure_fixes(text, path, live=None):
    """`(text, moves)` with every quote row for one file spliced to `live`.

    `moves` is `[(old, key, new)]` for the figures a row captures that did not
    already read the live value, in table order. This is the ONE
    implementation of "which sentence is the quote, and which figure in it is
    which number": `rewrite_quoted_figures` writes the result to disk, and
    `test_the_size_and_restatements_are_fixable_quotes` asserts it rewrites a
    doctored sentence, so the two cannot disagree about coverage. A row for
    another file is ignored here rather than asserted on, which is what lets
    the test hand this function the whole of `FORMAL.md`.
    """
    if live is None:
        live = live_census()
    moves = []
    for want, pattern, keys in FIXABLE_QUOTES:
        if want != path:
            continue
        if any(live.get(key) is None for key in keys):
            # A figure the tree cannot derive right now (the published
            # `exports` row is missing, say). Writing it would put `None` in a
            # document, so the row is left alone and the CHECK reports the
            # unreadable input instead.
            continue
        m = re.search(pattern, text)
        if m is None:
            continue
        moves += [(m.group(i), key, live[key])
                  for i, key in enumerate(keys, start=1)
                  if m.group(i) != str(live[key])]
        text = splice_quoted_figures(text, m, keys, live)
    return text, moves


def splice_quoted_figures(text, m, keys, live):
    """`text` with each captured figure replaced by its live value, and every
    other character — including the prose around and between the figures —
    left exactly as it was.

    The figures are of different WIDTHS (668 -> 673, 414 -> 500), so this
    cannot be done by string replacement of the captured digits: the second
    group's offset moves as soon as the first is rewritten. Splicing each
    group over its own span, carrying `last` forward, is what makes a
    four-figure sentence correct rather than nearly correct.
    """
    pieces = []
    last = 0
    for i, key in enumerate(keys, start=1):
        s, e = m.span(i)
        pieces.append(text[last:s])
        pieces.append(str(live[key]))
        last = e
    pieces.append(text[last:])
    return ''.join(pieces)


def test_the_fixer_touches_only_the_figures():
    """`--fix` rewrites the numbers and nothing else.

    The splicer is the one piece of this file that WRITES, so it is the piece
    whose bug would be expensive: an off-by-one in `last` does not fail a
    check, it corrupts a docstring in `formal/model.py`. Both properties are
    asserted here on a synthetic sentence rather than on a real file — the
    real figures are `673`/`266`/`407` today and would be wrong in the test
    the moment a declaration is added, which is the rot this file exists to
    stop.
    """
    text = 'It is **262 of 668** that converts, and 262 by return alone.'
    m = re.search(r'\*\*(\d+) of (\d+)\*\* that converts, and (\d+) by',
                   text)
    live = {'word': 266, 'total': 673, 'box': 407}
    got = splice_quoted_figures(text, m, ('word', 'total', 'word'), live)
    check(got == 'It is **266 of 673** that converts, and 266 by return alone.',
          'the splicer rewrites three figures of different widths in place',
          f'got {got!r}')
    check(splice_quoted_figures(text, m, ('word', 'total', 'word'),
                                {'word': 262, 'total': 668}) == text,
          'the splicer is a no-op when every figure is already live')
    long, short = 1000, 7
    txt2 = f'from {long} to {short}'
    m2 = re.search(r'from (\d+) to (\d+)', txt2)
    check(splice_quoted_figures(txt2, m2, ('total', 'box'),
                                {'total': 9, 'box': 123456}) == 'from 9 to 123456',
          'a figure that GROWS moves the group after it correctly',
          'the narrower figure was spliced at a stale offset')


def test_the_word_share_is_a_fixable_quote():
    """The §2.2 percentage is a DERIVED figure, so `--fix` must rewrite it.

    The census refresh at 9bd4ce75c moved the total 940 -> 942 with `word`
    unchanged and left `45.9%` behind: 431/940 is 45.85% (45.9) and 431/942 is
    45.75% (45.8), so FORMAL.md published the share of a pair that no longer
    existed and `formal-doc-truth` went red on that one figure. The sentence's
    two counts were in the quote table below and its percentage was not, which
    is the whole defect: the half a tool could not write is the half that went
    stale, and it left a human to notice a ratio the tool had the inputs for.
    This pins the ratio into that same table row.
    """
    live = live_census()
    check('word_pct' in live,
          'live_census() publishes the word-shaped share')
    sentence = (r'So \*\*(\d+) of (\d+) \(([\d.]+)%\)\*\* is the '
                r'reachable-surface ceiling')
    rows = [keys for _path, pattern, keys in CENSUS_QUOTES
            if 'reachable-surface ceiling' in pattern]
    check(any('word_pct' in keys for keys in rows),
          'the §2.2 word share is a figure `--fix` rewrites',
          'no CENSUS_QUOTES row for the §2.2 sentence captures the '
          'percentage, so a census refresh leaves it describing the old pair')
    text = (f'So **{live["word"]} of {live["total"]} (99.9%)** is the '
            f'reachable-surface ceiling')
    m = re.search(sentence, text)
    check(m is not None, 'the §2.2 word-share sentence has its fixable shape')
    if m is not None and 'word_pct' in live:
        got = splice_quoted_figures(text, m, ('word', 'total', 'word_pct'),
                                    live)
        want = (f'So **{live["word"]} of {live["total"]} '
                f'({live["word_pct"]}%)** is the reachable-surface ceiling')
        check(got == want,
              'the fixer rewrites the word share to the live ratio',
              f'got {got!r}, want {want!r}')


def test_the_size_and_restatements_are_fixable_quotes():
    """The census figures OUTSIDE §2.2's table are `--fix`'s too.

    Every gate repair of `formal-doc-truth` finished by hand before this,
    because `--fix` could only write the sentences in its own table: the
    2026-11-14 repair (4246372a8) moved §1's `runtime/fire_runtime.c` size
    (795 -> 796 KB), §11's `N of M entry points are word-in/word-out` pair and
    §6's "not the N of §2.2" by hand, and the 2026-11-15 red was filed against
    `2e6186887`, where those same three figures were stale while no tool could
    have moved them. All three are derived from the scan `--fix` already runs,
    so the hand edit is not a judgement call, it is a hole in the table — and
    a figure a tool cannot write is a figure a human has to remember at
    merge-conflict time, which is when it is remembered least.

    Each sentence is doctored with a figure no scan can return, and the fixer
    has to put the LIVE figure back with the right figure in it (a row whose
    keys are swapped would clear the bogus number and still be wrong). That
    makes the coverage a property of the table rather than a promise in a
    comment.
    """
    live = live_census()
    check('fire_runtime_c_kb' in live,
          'live_census() publishes the runtime translation unit size')
    check(live.get('export_gap') is not None,
          'live_census() derives §6 phase 2\'s export gap from the published '
          '`exports` row', 'that row could not be read')
    text = open(os.path.join(HERE, 'FORMAL.md'), encoding='utf-8').read()
    for what, pattern, keys in (
            ("§1's `runtime/fire_runtime.c` size",
             r'`runtime/fire_runtime\.c` \((\d+) KB\)',
             ('fire_runtime_c_kb',)),
            ("§11's word-in/word-out pair",
             r'\*\*(\d+) of (\d+)\*\* entry points are word-in/word-out',
             ('word', 'total')),
            ('§6\'s "not the N of §2.2" restatement',
             r'not the \**(\d+)\** of §2\.2',
             ('word',)),
            ("§6's unexported gap",
             r'\*\*(\d+) of the (\d+)\*\* the dylib\s+does not export',
             ('export_gap', 'word'))):
        m = re.search(pattern, text)
        check(m is not None, f'FORMAL.md still has {what} for --fix to own',
              'the sentence was reworded, so this test can no longer see the '
              'figure a census refresh has to move')
        if m is None:
            continue
        bogus = f'bogus{len(keys)}'
        doctored = splice_quoted_figures(text, m, (bogus,) * len(keys),
                                         {bogus: 99999})
        fixed, _moves = quoted_figure_fixes(doctored, 'FORMAL.md', live)
        check('99999' not in fixed,
              f'--fix rewrites {what}',
              'no CENSUS_QUOTES row matches the sentence, so the figure is '
              'left to a hand edit')
        m2 = re.search(pattern, fixed)
        got = (tuple(m2.group(i) for i in range(1, len(keys) + 1))
               if m2 is not None else None)
        want = tuple(str(live[key]) for key in keys if key in live)
        check(len(want) == len(keys) and got == want,
              f'--fix writes the live figure into {what}',
              f'got {got}, want {want}')


def test_every_per_header_count_is_a_fixable_quote():
    """§2.2's per-header breakdown is `--fix`'s from end to end.

    `formal-doc-truth` checks each count in that note against the header it
    names, and until this test only `fire_runtime.h` and
    `fire_async_runtime.h` had a `CENSUS_QUOTES` row. So when
    `fire_coro.h` grew 11 -> 12 the check reported a figure no tool could
    write, and the other eight counts were one runtime declaration away from
    the same red. The property asserted here is the coverage itself: doctor
    EVERY count in the note, run the fixer, and require the whole note back.

    `fire_alloc_census.h` is exempt, and exempt in the same way
    `formal-doc-truth` exempts it: every declaration in that header is behind
    `MOJO_ALLOC_CENSUS`, `runtime_abi()` leaves the header out entirely, and a
    count of an opt-in header is not a count of the ABI. `fire_wd.h` has no
    count to own — it is published as "scans to **zero**".
    """
    from formal.model.builtins import _OPT_IN_RUNTIME_HEADERS
    path = os.path.join(HERE, 'FORMAL.md')
    text = open(path, encoding='utf-8').read()
    row = re.search(r'\| entry points across.*?\n', text)
    check(row is not None, 'FORMAL.md §2.2 still has its per-header breakdown')
    if row is None:
        return
    note = row.group(0)

    # Every `header.h <count>` pair is doctored to a figure no scan can return,
    # except the opt-in header's, which is doctored to a DIFFERENT impossible
    # figure precisely to assert the fixer leaves it alone.
    broken = re.sub(r'(`[\w.]+\.h`)\s+\d+', r'\1 99999', note)
    for h in sorted(_OPT_IN_RUNTIME_HEADERS):
        m = re.search(re.escape(f'`{h}`') + r'\s+\d+', broken)
        if m is not None:
            broken = broken.replace(m.group(0), f'`{h}` 99998')
    check('99999' in broken,
          'the per-header breakdown is doctored for the fixer to repair')
    fixed, _moves = quoted_figure_fixes(text.replace(note, broken),
                                        'FORMAL.md', live_census())
    fixed_note = re.search(r'\| entry points across.*?\n', fixed).group(0)
    check('99999' not in fixed_note,
          '--fix rewrites every per-header count in §2.2',
          'a count in that note has no CENSUS_QUOTES row, so a runtime '
          'declaration leaves it to a hand edit')
    for h in sorted(_OPT_IN_RUNTIME_HEADERS):
        check(f'`{h}` 99998' in fixed_note,
              f'--fix leaves the opt-in {h} count alone, as it is not ABI',
              'a count of an opt-in header is not a count of runtime_abi()')


def test_the_quoted_census_is_the_live_census():
    """Every prose copy of the ABI census agrees with `runtime_abi()`.

    The figures come from ONE place — `formal.model.runtime_abi()`, which reads
    every header in `runtime/` through `reflect.collect_runtime_exports_h` — and
    this check is what stops the tree from carrying a second, drifting answer.
    It is the check the five stale quotes were missing, and it is here rather
    than in a formal suite because the thing being checked is a COMMENT's
    agreement with a header scan, which is a question about this file's own
    scanner.

    A quote that cannot be found is a FAILURE and not a skip. A missing quote is
    how this table rots: someone edits the sentence, the regex stops matching,
    and a check that quietly stops checking is worse than no check at all.
    """
    live = live_census()
    for path, pattern, keys in CENSUS_QUOTES:
        full = os.path.join(HERE, path)
        try:
            with open(full, encoding='utf-8') as f:
                text = f.read()
        except OSError as e:
            check(False, f'{path}: the census quote is readable', str(e))
            continue
        m = re.search(pattern, text)
        if m is None:
            check(False, f'{path}: the census quote is still there',
                  f'no text matches {pattern!r} — a quote that cannot be found '
                  f'is a stale TABLE, not a passing check')
            continue
        for i, key in enumerate(keys, start=1):
            # `word_pct` is the one ratio in the table, so it is read as a
            # float; every other figure is a count.
            got = (float(m.group(i)) if key == 'word_pct'
                   else int(m.group(i)))
            check(got == live[key],
                  f'{path}: the quoted {key} figure is {live[key]}',
                  f'the text says {got}; `runtime_abi()` says {live[key]}')


def test_call_arity_families_are_whole():
    """Every `mojo_*_call_N` the header declares has a `_KNOWN_SIGS` row.

    The dispatch helpers come in FAMILIES — `mojo_bound_method_call_0..8`,
    `mojo_fnptr_call_0..8`, `mojo_fnptr_call_kw_0..8`,
    `mojo_maybe_bound_call_0..8`, `mojo_maybe_bound_call_kw_0..8` — and they
    were widened from arity 4 to 8 in one commit. `_KNOWN_SIGS` is what
    `_emit_call` reads to coerce an argument to the callee's declared type,
    so a family that is one row short is one arity where a caller that does
    NOT pre-widen gets no coercion at all: `param_types` falls back to
    `[]`, and `ptype` becomes `atype`, silently.

    It happened. The widening commit added 5..8 for four of the five
    families and left `mojo_bound_method_call_5..8` behind, so this check is
    written as a FAMILY test rather than as four more pinned names: a pinned
    name cannot notice a sixth family, and the cost of noticing this one was
    a diff between this dict and this header done by reading.

    `mojo_vararg_call_N` is deliberately excluded: those take the callable
    VALUE plus a MojoList, not N positional arguments, so their arity is not
    the same axis and the family is checked by its own rows above.
    """
    import re
    import gimple_codegen
    hdr = open(os.path.join(RUNTIME, 'fire_runtime.h')).read()
    declared = set(re.findall(r'\b(mojo_\w*call(?:_kw)?_\d+)\s*\(', hdr))
    vararg = {d for d in declared if d.startswith('mojo_vararg_call_')}
    declared -= vararg
    sigs = gimple_codegen.GimpleGen._KNOWN_SIGS
    missing = sorted(d for d in declared if d not in sigs)
    check(not missing,
          'every declared mojo_*_call_N / _call_kw_N arity has a _KNOWN_SIGS row',
          f'missing {missing}')
    # ...and the converse: a row for a name the header no longer declares is
    # just as stale, and just as invisible, in the other direction.
    stale = sorted(d for d in sigs
                   if re.fullmatch(r'mojo_\w*call(?:_kw)?_\d+', d)
                   and d not in declared and d not in vararg)
    check(not stale, 'no _KNOWN_SIGS row names an arity the header dropped',
          f'stale {stale}')


def main():
    if '--fix' in sys.argv:
        n = rewrite_quoted_figures()
        print(f"\n{n} file(s) rewritten from the live census; re-run without "
              f"--fix to check")
        return 0
    test_pointer_returns_are_seen()
    test_attribute_prefixed_declarations_are_seen()
    test_every_declaration_is_seen()
    test_non_exports_stay_excluded()
    test_the_fixer_touches_only_the_figures()
    test_the_word_share_is_a_fixable_quote()
    test_the_size_and_restatements_are_fixable_quotes()
    test_every_per_header_count_is_a_fixable_quote()
    test_the_quoted_census_is_the_live_census()
    test_call_arity_families_are_whole()
    npass = sum(1 for ok, _w in RESULTS if ok)
    nfail = len(RESULTS) - npass
    print(f"\n{npass} passed, {nfail} failed, {len(RESULTS)} checks")
    return 1 if nfail else 0


if __name__ == '__main__':
    sys.exit(main())

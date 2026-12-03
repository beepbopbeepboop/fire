# CODEGEN: corpus programs in `containers/` are WRONG or CRASH (dict/list/set containers (mixed kinds, views, tuple keys, pop/setdefault))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/containers/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `15_dict_int_keys.py` | 11 | `[-2, -1, 0, 1, 2, 3]` | `['-1', '-2', '0', '1', '2', '3']` |
| WRONG | `16_dict_tuple_keys.py` | 10 | `[(-1, 0), (0, 0), (0, 1), (1, 0)]` | `['T1100032I100030I100030', 'T1100032I100030I100031', 'T1100032I100031I100030', 'T1100032I20002d31I100030']` |

Status: open, re-measured 2026-12-02. This round closed `containers/19_dict_iter_views.py` and moved the FIRST difference of three more rows past the constructs it fixed:

- `15_dict_int_keys.py` 8 -> 11: an integral float now keys as its integer (`mojo_double_key_str`), so `1.0 in squares`, `squares.get(2.0)` and `squares[1.0] = ...` reach the integer domain.
- `36_dict_membership_views.py` 8 -> 17: a container needle (`("apple", 3) in d.items()`) compares by CONTENT (`mojo_list_contains_value` + `mojo_value_eq`) instead of by pointer; what remains there is the truthiness of a mixed dict value in a generator (`not v` on an int64 word whose runtime kind is a string).
- `23_tuple_unpack_swap.py` 2 -> 3: a tuple-literal RHS is now fully evaluated and SNAPSHOTTED before any target is stored, so `a, b = b, a` really swaps; and the starred remainder of an unpack target is un-marked as a tuple (`*init, last = (5, 6, 7)` gives `[5, 6]`). What remains is the `None` element of `x, y, z = (0, "", None)`: binding the shared None box there broke `if in_str:` (a box word is nonzero), so the box arm was reverted and the element still lowers to the literal 0; the fix is the None-typed binding that `_track_pointer_actual_type(rhs_is_none=True)` records for single-target assignments, extended to unpack targets.
- `mojo_list_sorted_str` now keeps and obeys a list's per-slot kinds row instead of dropping it (a sorted list with an integer 0 slot printed `None`).

The int-key/str-key key-DOMAIN change remains the next big item; its two sides are designed below, and returning key objects from `mojo_dict_keys` was measured this session to SIGSEGV without the codegen half (the codegen still types `d.keys()` as `char *`).

## Design note 2026-12-02: the int-key / str-key domain (rows 15, 16, 19, 36; params/23)

Measured state of this cluster before any code change, so the next round starts from the
facts rather than a guess:

- `mojo_dict_keys` returns the key TEXT of every entry (`_DictSlot.key`, the decimal spelling
  for an integer slot), so `sorted(d.keys())` on an int-keyed dict prints `['1', '2', ...]`
  with quotes (`params/23`), and `sorted(squares.keys())` sorts the spellings (`['-1','-2',
  '0','1']`).
- `_canon_int` (runtime) stores a STRING key that looks like a canonical decimal in the
  INTEGER slot domain, deliberately: `d[5]` and `d["5"]` are one entry and the last key
  spelling written wins. CPython keeps them distinct (`{1: 'one', '1': 1}`), which is the
  `strings/19` row. The redirection exists because the codegen routinely passes an INTEGER
  key to the STR-keyed runtime entry points (`mojo_dict_set_int` / `get_int` / `contains`)
  as its decimal text, so removing it without fixing the call sites would file those lookups
  in the string domain and every `d[i]` would miss.
- `1.0 in d` (a float key) misses an integer entry even though Python treats them as equal
  (`containers/15` line 12): the float's text is `"1.0"`, which is not canonical.

A correct change is therefore two-sided and cannot be half-landed:

1. Codegen: emit the INTEGER-key runtime entry points (`mojo_dict_set_ik` /
   `mojo_dict_get_ik_or` / `mojo_dict_contains_ik` / `mojo_dict_pop_ik`) whenever the KEY
   OPERAND's static type is an integer word, instead of decimalising it and calling the
   string-key API. A float key that is integral (`1.0`) goes through a narrowing test at the
   call site (or a `_num` entry point) for the same reason.
2. Runtime: drop `_canon_int` from `_dict_find_k` / `_dict_lookup` / the store, so a str key
   is always a string slot, and make `mojo_dict_keys` / `mojo_dict_sorted_keys` /
   `mojo_dict_items` build their lists with per-slot kinds from the slot
   (`2` -> integer word + `'i'`, `0/1` -> the key text + `'p'`/`'s'`), so a keyed sort orders
   ints numerically and repr prints them unquoted.

The tests that would prove it: `containers/15`, `16`, `19`, `36`, `strings/19`, `params/23`
via `tools/pydiff.py --show`, plus `gimple_dict_*` in `test_gimple_runner.py`, the full
`compile_stdlib.py`, and — because this is the compiler's own most-used runtime structure —
a bootstrap-level check before landing (the owner's call, not an agent's).

## 2026-12-02 round: by-value container membership, returned-tuple slot kinds

Closed this round (`19_dict_iter_views`, `24_tuple_list_sort`,
`38_tuple_return_multi`); measured at `bef5e4339` + this tree:
`31 programs OK of 42 (3 CRASH, 2 ERROR, 8 WRONG)`, from 26 OK / 16 failing.

- `19`, `24`: `x in list`, `list.index(x)`, `count(x)` and `remove(x)` compare a
  CONTAINER needle BY VALUE. The `_int` entry points compared the two container
  POINTERS, so `(0, "a") in [(0, "a")]` and `pairs.index((0, "a"))` answered
  False / -1 for freshly built, equal tuples. Runtime:
  `mojo_list_index_value` / `_contains_value` / `_count_value` / `_remove_value`
  share one `_slot_eq` scan (a container slot with no kinds-row byte takes its
  kind from the registry — the same rule `_slot_eq`'s INT arm already used);
  codegen routes a container-typed needle to them (`in` in `emit_exprs`,
  `index`/`count`/`remove` in `emit_methods`).
- `38`: a callee whose `return`s state DIFFERENT per-slot types or kinds has no
  single static answer, and the last return emitted used to stand for all of
  them. `min_max` returns `None, None` on one branch and `min(xs), max(xs)` on
  another, so `r[0] + r[1]` added two string pointers and `print(r)` printed
  them as decimals. `_infer_return_maybe_kinds` now JOINS the returns' per-slot
  kinds (`_join_slot_kinds`; `[]` when they disagree, the boolean half still
  marking the result as runtime-kinded) and `emit_stmts`' return handler
  withdraws `_return_slot_types` for a disagreeing function
  (`_return_slot_types_conflict`). A literal slot whose word kind is not
  provable is appended with `mojo_list_append_word`, so the tuple carries the
  runtime kinds row; `mojo_add_words` treats a kind-'p' string BOX as a string
  (it rejected every box, so a boxed str slot's `+` was integer addition).
- Related: `min(xs)` / `max(xs)` over a str-element list returns the slot's own
  `char *` (not an `int64_t`), and a comprehension over a list with per-slot
  kinds declares its target `int64_t` and reads it boxed, exactly as the `for`
  statement over the same list does.

Still open (13): CRASH 29, 30, 37; ERROR 21, 22; WRONG 05, 15, 16, 18, 23, 25,
34, 36. `29`/`30`/`37` and `21`/`22` are being worked as separate lanes; the
dict-key cluster (15, 16, 19 remainder, 36) is the design note above.

## 2026-12-02 round (2): falsy mixed values, set methods, container copy

Closed `18_dict_falsy_values`, `25_set_ops_sorted`, `34_list_copy_independent`,
`36_dict_membership_views`. Corpus at this point: 33 OK / 42 (3 CRASH, 2 ERROR,
4 WRONG: 05, 15, 16, 23).

- `18`, `36`: truthiness and equality of a MIXED dict's value. `not d[k]` on a
  word read now goes through `_ensure_bool_cond` (it consults `_dict_read_src`
  and re-reads the entry tagged), the `==` word arm covers a dict read / a
  maybe-box word against an integer (via `mojo_word_eq`), and `mojo_word_eq`
  delegates a BOXED operand to `mojo_box_eq` (`False == 0`, `1.0 == 1`, `None`
  only to itself). `mojo_value_eq` unboxes a kind-'l' container word and
  answers a non-container pair through `_slot_eq`. A comprehension target over
  a list with no recorded element kind is marked as a word of unknown kind,
  exactly as `_gen_for_list` already did.
- `25`: `set.issubset` / `issuperset` / `isdisjoint` / `union` /
  `intersection` / `difference` fell through `_lower_set_method`'s unknown-method
  stub and answered the literal 0. They now go through
  `mojo_set_from_iterable` (a set, list/tuple, str or bytes) + the operator
  forms; the predicates return `_Bool` so `print` spells True/False.
- `34`: `x.copy()` on a list/dict/set was the `_lmc_copy` blanket identity, so
  `by_copy_method = original.copy(); original[0] = 100` left the "copy" at 100.
  Containers now get `mojo_list_copy` / `mojo_dict_copy` / `mojo_set_copy`
  (a shallow copy, sharing the elements, as CPython's is).

## 2026-12-02 round (3): the None element of a tuple-literal unpack

Closed `23_tuple_unpack_swap`: the tuple-LITERAL unpack fast path
(`x, y, z = (0, "", None)`, emit_stmts' `_lower_assign`) assigned each RHS
element straight to its target, so the `None` element bound the bare 0 word —
the integer 0 in the same word — and `z is None` asked
`mojo_word_is_none(0)` = False, printing `0` where CPython prints `None`.
The element now binds the shared None box (`mojo_box_none()`), the same value
a single `z = None` binds.

Corpus at this point: 34 OK / 42 (3 CRASH 29/30/37, 2 ERROR 21/22, 3 WRONG
05/15/16). The three WRONG rows are the dict-key-domain cluster; the state of
each and the exact next step are below, so the next round does not have to
re-derive them.

## 15/16: `d.keys()` must return key OBJECTS (two-sided; runtime half alone segfaults)

Measured state:

- `_DictSlot` already keeps the integer of an integer key (`ikey`, `keykind
  == 2`); tuple keys are stored only as their spelling (`T1100032I100030...`)
  in `key`.
- `mojo_dict_keys` returns the TEXT of every key, so `sorted(d.keys())` of an
  int-keyed dict sorts the spellings and prints them quoted, and a tuple-keyed
  dict prints those `T...` strings (`containers/15`, `containers/16`).
- The codegen types `d.keys()` as `char *` (`_ldm_keys`), and the only
  int-key knowledge it has is `gen._int_keyed_dicts`, which names an annotated
  `Dict[Int, V]` local or parameter (infra_infer's `_compute_int_keyed_dicts`).
  The corpus's `squares = {}` + `squares[i] = i*i` is NOT annotated, so that
  set does not cover it.
- Returning key objects from `mojo_dict_keys` was tried and reverted: the
  codegen still typed the result `char *`, so a loop walked the integer as a
  string pointer and SIGSEGV'd (`gimple_dict_key_computed_reaches_every_dict_consumer`).

Plan (both halves in one change):

1. Runtime: `mojo_dict_keys` appends `sl->ikey` (`keykind 2`), the None box
   (`keykind 3`) or the text, and builds a per-slot kinds row exactly as
   `mojo_dict_values` already does; `mojo_dict_sorted_keys` inherits it.
2. Codegen: a KEY-DOMAIN table on the dict (`_dict_key_types`, written where a
   key is stored: int-word keys and integral float keys -> `int`, str -> `str`,
   both -> `mixed`), because the annotated-name set is not enough. `_ldm_keys`
   then records `int64_t` for an `int` dict, `char *` for a `str` dict, and
   marks the result runtime-kinded for `mixed`.
3. Tuple keys (`containers/16`): the slot needs the KEY OBJECT — an owned
   `MojoList *` word on `_DictSlot`, freed with the slot and carried by
   grow/copy/merge — with the text key kept for hashing and repr. `_slot_key`
   stays the identity of the entry; only `keys()`/iteration hand out the
   object.

## 05: the integer 0 inside an untyped parameter

`describe(item)` is called with each element of `[1, "one", 0, "", -5,
"zero"]`, and `isinstance(0, int)` is answered by `mojo_isinstance_p`, whose
int arm deliberately says False for the bare 0 word (5f5842951: untyped
parameters and absent optionals rely on it, and changing it breaks the
self-hosted seed). So the int 0 is classified `other` while 1/-5 are ints —
the ONLY remaining difference in `containers/05`.

The sound fix is a TAGGED int: a new box kind (not `'i'`, which is reserved
for `id()` tokens) meaning "the integer payload", produced where an int value
is handed to an untyped consumer (a call to an untyped parameter, a mixed
list's int slot read for such a call), with `mojo_isinstance_p`, `str`,
arithmetic and `print` reading it by kind. That is the same represenation
change `CODEGEN_pydiff_funcs.md`'s subpart 2 describes for mixed parameters;
it is not a local fix to this corpus and must not be half-landed.

## 2026-12-02 round (4): `dict.pop` answers by slot kind; `update()` takes a pair list and **kw

Closed `21_dict_del_pop` and `22_dict_setdefault_update` (landed from the
`pd-dict-methods` lane, commit `d09e4992e`).

- `d.pop(key[, default])` no longer refuses a default in another value domain,
  and no longer reads a MIXED dict's slots with one typed accessor. The answer
  is a TAGGED word: `mojo_dict_pop_tagged` (slot read by `_dict_slot_tagged`,
  default boxed by its own kind through `box_word_value`) covers a mixed dict
  with a default, a cross-domain default (`{"x": 1}.pop("nope", "default")`)
  and a `None` default; `mojo_dict_pop_boxed` (the `mojo_dict_get_boxed` twin)
  covers a mixed dict with no default. `.get` was already this convention; pop
  was the arm that refused. The refusal survives only where a tagged word
  cannot carry the answer — a struct-valued dict (its repr is the dict's
  `val_repr` shim, not the word) and a `{}`/`set()` default (a per-TU generated
  repr, so a tagged word would spell an address). `d.pop(k, [])` on a
  container-valued dict no longer refuses either: `reify_empty_container_literal`
  declines exactly the same-kind case it has nothing to do for, and the default
  is used as-is.
- `d.update(x)` dispatches on the ARGUMENT: a list/tuple of pairs goes to
  `mojo_dict_update_pairs`, which stores each pair under its own key domain and
  slot kind from the pair's kinds row (integer key, bytes key, None key,
  double/None/bool value all land in the slot their readers expect); `**kw` is
  stored through `_emit_dict_pair_store` and recorded through `_join_dict_store`,
  and `_lower_dict_method` takes the call's `kwargs` as `_lower_list_method`
  already did. `mojo_dict_from_pairs` is that same walk into a fresh dict, which
  also fixes `dict([(1, "one")])` (SIGSEGV — the integer key reached `strcmp`)
  and `dict([("f", None)])` / `dict([("f", 1.5)])` (raw word stored, printed
  `0` / the integer bits).

Measured, whole pydiff corpus (288 programs): OK 210 → 212, and no program went
from OK to anything. `containers/` after this pass and the three rounds above:
36 OK of 42 — the remaining six rows are 05, 15, 16 (design notes above) and
29, 30, 37 (the crash lane).

Not fixed, measured, and outside pop/update: `{"a": True}.pop("a")` prints `1`
where `d["a"]` prints `True` — a bool-valued dict records its domain as
`int64_t` (`dict_literal_val_ctype` maps bool to int64_t), so the typed pop
cannot see slot kind 3; the fix is a bool marker on the recorded domain, the
shape `'mixedbox'` already gives `None`.

## 2026-12-02 round (5): per-slot kinds decide min/max, enumerate and opaque stores

Closed `29_sum_min_max`, `30_sorted_reversed_enumerate`, `37_nested_dict_list`
(landed from the `pd-crashes` lane, commit `9a6deb8c4`). All three had one
shape: the C type or accessor the codegen chose from a value disagreed with
what the runtime holds, and the per-slot kinds row that says the truth was not
consulted where the decision was made.

- `29`: a `str` was missing from `_lnc_minmax`'s iterable shapes, so
  `min("hello")` handed the string pointer to `mojo_min` as a `MojoList *`
  header (SIGSEGV in `_mojo_sort_kind`); it now materializes the characters and
  takes the element kind from the materialized list. The same round made
  `min`/`max` of a MIXED numeric list answer the winning slot's own kind
  (`mojo_{min,max}_word`), honoured `default=` for an empty iterable (with and
  without `key=`; it was dropped, printing `0`), and made `mojo_sum_double`
  add each slot by its own kind (`sum([0.5, 1])` was `0.5`).
- `30`: `enumerate` chose its element accessor from the list's joined element
  type and ignored the per-slot kinds row, so `["", 0, None]` read the int slot
  as `(char *)-1` (truthy) and its repr dereferenced a wild pointer. The rule
  `_gen_for_list` already had is now `loops_shared.loop_elem_needs_kinded_read`,
  shared with the `for`-statement enumerate, the comprehension clause and
  `list(enumerate(...))`; `enumerate(x, start=n)` honours the keyword form, and
  `_materialize_as_list` consumes an in-TU iterator wrapper.
- `37`: an opaque (`int64_t`) subscript STORE guessed list-vs-dict from the
  KEY's static shape; the key was a string held in an `int64_t` slot, so it
  emitted `mojo_list_set_int` into a `MojoDict` header. The store now
  dispatches on `mojo_is_registered_dict/list/set` (raising CPython's
  `TypeError` for a set) — the same registry evidence the read side asks.

Corpus after this round (and the four above): **39 OK of 42**. The only
remaining rows are `05`, `15`, `16`, whose design notes are above; whole-corpus
pydiff also moved `funcs/24_genexpr_join_max.py` WRONG -> OK, with no program
going from OK to anything and `test_gimple_runner.py` 709 passed / 0 failed.

A stray observation, not part of this round: a subscript store on a
statically-typed `MojoSet *` argument (`def put(x): x[0] = 3` called with
`{1, 2}`) is a GCC error — "conversion to non-scalar type requested" from
`_mojo_at_MojoSet` + struct copy; it fails identically on the commit before
this round.

## 2026-12-02 round (6): an int read out of a kinded list is a tagged integer VALUE

Closed `05_mixed_list`. The remaining difference was `describe(item)`'s
`isinstance(item, int)` answering False for the mixed list's `0`: the read
hands an int slot back as the bare word, and a bare 0 is also the NULL/None
word of an absent optional, which `mojo_isinstance_p`'s int arm must keep
answering False for (5f5842951 — the self-hosted compiler's untyped walks
depend on it). There was no way for the CALLEE to tell the two apart, so the
tag has to travel with the value.

- `mojo_list_get_boxed_tagged` — the codegen's kinded read, every slot as a
  tagged word; an int slot is a kind-'v' box (an integer VALUE whose value is
  its PAYLOAD, deliberately not `mojo_id`'s kind 'i', whose value is its own
  box word). Cached per (list, slot) on the kinds row like every other box,
  so a loop does not allocate one per iteration.
- Used by the `for` statement's and the comprehension's mixed-kind read. The
  runtime's own walkers (repr, sort, len) keep the plain read, which is why
  the first attempt — boxing int slots inside `mojo_list_get_boxed` itself —
  broke sort keys, `enumerate` and `len` (measured: 5 rows).
- `mojo_isinstance_p` answers int for a 'v' box; `mojo_unbox_plain` returns
  its payload; every int-slot store (`_int_slot_word`) keeps the payload, so
  a value read back into a list slot, used as a sort key or stored in a dict
  never leaves the box address behind.

Measured: containers/ 39 -> 40 OK (only 15/16 remain, see above), no other
row changed; test_container_equality 25/25, ordering 50/50, membership 18/18,
dict_tuple_key 17/17, runtime_diff 69/69; compile_stdlib 610/610 with 0
unexpected and 0 skips.

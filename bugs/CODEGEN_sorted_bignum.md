# CODEGEN: the runtime's list-ordering machinery compares 'I' box WORDS — `sorted([2**100, 5, 2**99])` comes back in heap-address order, and list-form min/max flip between builds

Status: open. Measured 2026-12-06 on master (after the cmp-order landing
of the same day). Same family as the ordering-comparison gap fixed the
same day (the comparison TAIL and min/max's INT fold now route may-be-box
orderings through `mojo_cmp_ord`), but the sites below never re-enter
codegen per comparison — they live in the runtime's sort/extreme C, which
the codegen arm cannot see.

## Measured state

| shape | CPython | `fire build` (compiled) | verdict |
|---|---|---|---|
| `sorted([2 ** 100, 5, 2 ** 99])` | `[5, 633825300114114700748351602688, 1267650600228229401496703205376]` | **`[5, 1267650600228229401496703205376, 633825300114114700748351602688]`** | WRONG — the two bignums keep their heap-address order |
| `max([2 ** 100, 2 ** 99])` | 1267650600228229401496703205376 | **FLIPS between builds** — one build answered 2**100, another 2**99, same program | WRONG — and NONDETERMINISTIC |
| `sorted([5, 3, 1])` | `[1, 3, 5]` | `[1, 3, 5]` | ok — plain words |
| `min(2**100, 2**99)`, `max(-2**100, -5)` (SCALAR form) | exact | exact | ok — the INT fold, fixed by the cmp-order landing |

Every WRONG row exits 0. The wrongness is heap-address order: stable
within a run, and it MOVES with allocation pattern — the list-form max
answer above was measured twice, in two builds of equivalent programs,
with different answers. That nondeterminism is the worst property of the
class: no single-run test can pin it, only a value assertion against
CPython can.

## Root cause (sites, all measured or read; the sweep must be complete before fixing)

The ordering comparisons of the runtime's list machinery compare the
element WORDS raw:

1. `_mojo_sort_cmp` (runtime/fire_runtime.c): the INT/OBJ/0 and default
   arms fall through to `a < b ? -1 : (a > b ? 1 : 0)` on the words — an
   'I' box compares as its limb-vector POINTER. Reached by
   `mojo_list_sort` (list.sort / sorted's list path) and by
   `_mojo_extreme_index` — the list-form min()/max() comparison — through
   `_mojo_sort_cmp_at`.
2. `mojo_sorted` (the generic int64-payload sort `sorted(xs)` lowers to
   for the non-str/non-set/non-dict/non-bytes element kinds — the dispatch
   is `_lower_builtin_sorted`, mojo/backend_gimple/emit_calls.py): its
   own payload comparison, to be read before assuming it shares
   `_mojo_sort_cmp`.
3. The prelude quicksort family (the `_quicksort_1_T_3_Int...`
   monomorphized units the gimple/prelude machinery emits) — same
   question: which comparison does its element path use.
4. OPEN QUESTION the fix round must measure first: what KIND character a
   list's per-slot kinds row records for an 'I' slot (is a bignum
   element recorded as MOJO_KIND_INT 'i'?), and what `_mojo_sort_kind` /
   the mixed-kinds numeric path (`_mojo_slot_as_double`) do with an 'I'
   slot — the mixed path has its own promotion gap of the same class.

## Fix plan

1. Measure first (the doc's lesson and the cmp-order doc's): every site
   above, with a bignum list through each of sorted / .sort / min(list) /
   max(list), plus the mixed-kinds path.
2. The comparison core gains an 'I' dispatch: when either compared word
   is an 'I' box, order through the limb comparison (`mojo_cmp_word`'s
   'I' arm — the same answer the comparison tail gives). Plain words keep
   the native fast path. 'I'-vs-'d' (mixed int/float lists) needs the
   exact comparison or an honest note — `bugs/CODEGEN_int_float_compare_
   exactness.md` owns the exactness mechanism (`_bi_cmp_double`).
3. Stability: Python's sort is stable — equal bignums compare 0 and the
   existing tie behavior must not change.
4. The kinds-row recording for 'I' slots (question 4) is part of the fix,
   not an afterthought: a list whose row says 'i' for a bignum slot is a
   row that lies about the slot's word.

## Tests that prove the fix

- The measured table as a pydiff corpus row: sorted of plain, bignum and
  mixed lists; `reverse=True`; a `key=` shape; list-form min/max; and a
  REPEAT run of the same program (the nondeterminism row — one build
  answering correctly once is not a pin).
- A test_runtime_diff three-engine row (the interpreter is pure Python
  and already right).
- A stability row: equal bignums keep their input order.
- The existing gimple prelude_sort and sort-related cases stay green
  (plain-word sorts untouched).
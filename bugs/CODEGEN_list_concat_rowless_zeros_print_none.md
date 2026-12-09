# CODEGEN: `a + b` over a row-less INT side prints its `0` slots as `None`

Status: open, measured 2026-12-08 while fixing `gate:pydiff-ratchet` (that
job is green -- 291/291 -- and this is NOT one of its cases; the ratchet
corpus has no concat-of-a-row-less-int-list-with-a-zero over a uniform
other-side program, so the gate never saw it). Filed per the worker rule
"file bugs you hit but do not fix."

## Repro (`tools/pydiff.py`, one file each; all WRONG on current master)

    def main():
        print([0] + [None])     # CPython [0, None]      compiled [None, None]
        print([0] + ["a"])      # CPython [0, 'a']       compiled [None, 'a']
        print([0, 1] + [None])  # CPython [0, 1, None]   compiled [None, 1, None]
    main()

A positive int in the row-less side survives (`[0, 1] + [None]` keeps the
`1`); only the `0` slots are lost. That asymmetry is the clue.

## Second manifestation: a listed generator tuple (measured 2026-12-09)

The same regression shows with no `+` at all: a generator yielding integer
tuples, collected into a list and printed, loses a `0` slot to `None`.
`test_gimple_generator_runner.py`'s `generator_tuple_of_ints_repr_keeps_parens`
is red on master because of it — a 5th failing case beyond the four in
`bugs/SUITE_gimple_generator_runner_4_failing.md`:

    def walk(n):
        for i in range(2):
            yield i, i * 2
    def main():
        print(list(walk(3)))
    main()

CPython / expected `[(0, 0), (1, 2)]`, compiled `[(0, None), (1, 2)]`: the
FIRST tuple's SECOND slot (an int `0` following an int `0`) prints `None`;
the first slot's `0` survives and the second tuple `(1, 2)` is correct. The
asymmetry differs from the concat shape (there the uniform prior mislabels
EVERY `0` on the row-less side; here only the slot after a `0` is lost), so
whatever desyncs the inner tuple's kind record is a second face of the same
`w == 0` / row-less-invariant regression. Verify a candidate fix flips this
case too before closing this doc.

Bisect (single-case driver on pristine `git archive` exports, 2026-12-09):
`ea081a1c3` (be2d55e0e's parent) PASSES, `be2d55e0e` FAILS — commit-level
confirmation of this doc's "REGRESSION of be2d55e0e" claim on the
generator-tuple path as well as the concat path. The case was green at
`ba32494a6` (2026-12-08), the SUITE ledger's baseline.

## Mechanism

`mojo_list_concat` (runtime/fire_runtime.c ~6084) builds the result's kinds
row by laying the two source rows end to end. A side with NO row of its own
inherits the OTHER side's kind when that row is UNIFORM, via `_fill`:

    char _fill = 'i';
    if (!kb && ka && _la_uniform(ka, na)) _fill = ka[0];
    else if (!ka && kb && _la_uniform(kb, nb)) _fill = kb[0];
    ...
    kk[_i] = (_i < _la && ka[_i]) ? ka[_i] : _slot_kind_derive(a->data[_i], _fill);

For `[0] + [None]`: `a=[0]` is row-less (the all-'i' row invariant, be2d55e0e,
stores no row for an all-int list), `b=[None]` is uniform `'n'`, so
`_fill='n'`. `a`'s slot 0 is derived by `_slot_kind_derive(0, 'n')`, whose
first arm is `if (w == 0) return prior;` -- so the int `0` is labelled `'n'`
and the repr prints `None`.

This is a REGRESSION of be2d55e0e, not a pre-existing edge: before the
invariant, `a=[0]` carried the row `"i"`, so `ka[0]='i'` won and the slot was
correct. The invariant removed the row that used to protect the zero.

## Why it is not fixed in the pydiff-ratchet branch

The ratchet is the task's gate and it is green; this case is outside its
corpus. The fix also is not a one-liner, because `w == 0` is the genuinely
ambiguous word (int 0 vs a boxed None) and `_slot_kind_derive` is shared by
`_list_word_push` row re-derivation and by concat, so changing its `w == 0`
arm trades one ambiguity for another:

- The row invariant says a REAL None always carries a row ('n'), so a `0` in
  a ROW-LESS list is an int 0. That argues concat should derive a row-less
  side's `0` as `'i'`.
- But `_slot_kind_derive(0, prior)` cannot know the list is row-less, and in
  `_list_word_push`'s re-derivation of an UNCOVERED slot of a list that DOES
  have a row (the desync case, see
  the list-kinds row desync on the plain-append path, fixed by 67466c398) a `0` could be a
  None. Blanketing `w == 0 -> 'i'` there would mislabel it.

## Candidate directions (pick one, then verify)

1. Make the row-less-ness explicit at the concat call site rather than in
   `_slot_kind_derive`: for a side whose own row is NULL, its `0` slots are
   int by the invariant, so pass `'i'` (not `_fill`) as the prior for THAT
   side, or special-case `data[_i] == 0` there. `_fill` then still covers the
   uniform-str case -- though note `_slot_kind_derive` now classifies a str /
   bytes / list / boxed word by VALUE regardless of prior (21e400051), so a
   row-less STR side's slots already derive correctly without `_fill`; the
   `gimple_list_plus_on_unpacked_call_result` measurement in the comment above
   may no longer need `_fill` at all. Check that before keeping it.
2. Give `_slot_kind_derive` a "this list is row-less" flag so its `w == 0`
   arm can answer `'i'` there and `prior` only for a row-carrying list's
   uncovered slot.

## Done when

A `tools/pydiff.py` case for `[0] + [None]`, `[0] + ["a"]`, `[0, 1] + [None]`
prints CPython's answer, AND the full `test_pydiff_ratchet.py` stays 291/0
AND `test_runtime_diff.py` / `test_ptr_registry.py` stay green (the `_fill`
and `_slot_kind_derive` paths are shared). Adding the three programs to
`tools/pydiff_ok.txt` locks them in. AND
`test_gimple_generator_runner.py`'s `generator_tuple_of_ints_repr_keeps_parens`
(the second manifestation above) flips green.

## Relation to the ratchet fix

The five commits on `work/fix-gate-pydiff-ratchet` (1ff632e0d, ad5acc153,
dca1c94a8, 21e400051, bd8fab4f8) closed the ratchet's 15 failures -- all the
row-invariant / repr-precedence fallout the gate covers. 21e400051
(`_slot_kind_derive` classifies the word) already fixed the POSITIVE-int half
of this same concat bug; the `w == 0` half documented here is what remains,
and it is invisible to the ratchet.
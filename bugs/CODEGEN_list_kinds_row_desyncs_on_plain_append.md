# CODEGEN: a plain `mojo_list_append_str`/`append_int` does not extend an existing kinds row, so a later `_list_word_push` describes the slot with a garbage byte

Status: open, measured 2026-12-08 while checking the consumers of the new
dict-loop key object (`for k in d` now binds a boxed word). PRE-EXISTING: the
repro below uses `d.keys()`, which that round did not touch; it is only
reachable from `for k in d` as well now.

Measured (`tools/pydiff.py`, one file):

    def walk(d):
        out = []
        for name in d.keys():
            out.append(name.upper())   # emits mojo_list_append_str
            out.append(name[0])        # emits mojo_list_append_word
        print(out)

    def main():
        walk({"a": 1, "bb": 2})
    main()

    CPython  : ['A', 'a', 'BB', 'b']
    compiled : ['A', 'a', 4306023648, 'b']      # the third slot, as a decimal

Iteration 1: `append_str("A")` (no row), then `append_word("a")` →
`_list_word_push` builds a row `"pp"` for len 2.

Iteration 2: `append_str("BB")` appends slot 2 and does NOT touch the row, so
the row still ends at index 2 (its NUL); then `append_word("b")` runs
`_list_word_push` with `n = 3`, and its no-grow branch writes `buf[n] = kind`
and `buf[n+1] = '\0'` — index 3 — leaving the old NUL at index 2 in place.
The row now reads `"pp\0p"` while the list has 4 slots. `mojo_list_slot_kind`
treats a slot at/past the terminator as `'i'` (its own comment: a shorter row
"is an int"), so `mojo_repr_list_kinds` prints slot 2's `char *` as a decimal
address. In the grow branch the same gap copies `old[i]` for the skipped
slots: the first reads the old NUL and derives a kind from the VALUE (right by
luck), any further ones read uninitialized buffer bytes.

Root cause is the one invariant the row MUST keep — `kinds` has exactly one
byte per list slot — and only the kinded appenders (`_list_word_push`,
`mojo_list_append_kinded_int/none`) maintain it. `mojo_list_append_int`
(and its `append_str`/`append_double` wrappers) is the hot path and
deliberately leaves the row alone.

Next step:
1. In `mojo_list_append_int`, when the list HAS a row (`_kinds_row_for_write`'s
   entry exists and `kinds != NULL`), append `'i'` at index `n` and extend the
   buffer the way `_list_word_push` does. Same for `append_str` (`'p'`) and
   `append_double` (`'d'`). The all-int, no-row case must stay allocation-free.
2. `_list_word_push` calls `mojo_list_append_int` itself; give it a private
   data-append (`l->data[l->len++] = raw` after `mojo_list_require_mutable_list`
   + `_list_grow`) so the public appender's new row step cannot double-extend,
   or pass a flag.
3. Add a `python3 test_ptr_registry.py --group kinds_table` case: a list with
   row `"pp"`, one `mojo_list_append_str`, one `mojo_list_append_word`, then
   `mojo_list_slot_kind(l, 2) == 'p'` and a repr check.
4. Test both the repr and the slot-read path: the bug shows in `print(list)`
   and in any `mojo_list_slot_kind` consumer (sort, compare, repr).

`bugs/GIR_selfhost_compiled_output_diverges-part3.md` plans to stop creating a
row for an all-`i` list. That does not remove this bug (`'p'`/`'l'` rows stay),
and this invariant is a precondition for that doc's "a missing row means all
`i`" model, so land them together or land this one first.

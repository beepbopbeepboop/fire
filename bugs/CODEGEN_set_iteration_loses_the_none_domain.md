# CODEGEN: iterating a set containing `None` reads it as the int 0

Status: open, measured 2026-12-09 on
`work/bug-codegen-bytes-set-comprehension-lose` while fixing
`CODEGEN_bytes_set_comprehension_loses_elements` (that doc is now deleted; its
fix made `_compr_set_loop` dispatch bytes / str / int correctly, which is what
exposed the missing fourth domain here). Found, not fixed.

## What was run

`python3 fire.py run <probe>` vs
`python3 tools/memslot.py --gb 8 --label x -- python3 fire.py --jit <probe>`.

Probe A, the `for` STATEMENT over a set:

```
def main():
    for x in {None}:
        print(x)
    s = {None}
    for x in s:
        print(x == None)
    print(None in s)

main()
```

- interpreter: `None` / `True` / `True`
- compiled:    `0`    / `False` / `True`  (DIVERGES)

Probe B, the COMPREHENSION over a set, plus the list-source control:

```
def main():
    s = {None, 1}
    c = {x for x in s}
    print(len(c), None in c, 1 in c, 0 in c)
    d = {x for x in [None, 1]}
    print(len(d), None in d, 1 in d, 0 in d)
    print(len([x for x in s]))

main()
```

- interpreter: `2 True True False` / `2 True True False` / `2`
- compiled:    `2 False True True` / `2 True True False` / `2`  (first line only)

## What was expected

Iteration yields the `None` OBJECT for a tag-3 slot, so probe A prints `None`
then `True`, and probe B's first line matches the second. The compiled path
reads a tag-3 slot as the int 0, so a comprehension over a SET converts the
`None` member into `0` (the same set then has no `None` member and does have a
`0` member).

The list-source line of probe B is CORRECT, and that is the evidence for where
the defect is: a list slot with kind 'n' handed through the boxed/tagged read
already carries the None tag, and `_gen_compr_append`'s
`mojo_set_add_word` arm stores it under its own domain. So the comprehension's
append side is fine; the SET-ITERATION READ is what loses the value.

## Root cause

The two set-iteration lowerings pick the element read from the set's recorded
element type by asking only "bytes?" / "str?" and otherwise taking the int
view:

- `_gen_for_set` (`mojo/backend_gimple/emit_loops.py`, the
  `_se = gen._elem_of(it_val)` block near line 4009) binds `int64_t` and
  calls `mojo_set_iter_val_int` for every non-bytes/non-str set.
- `_compr_set_loop` (`mojo/backend_gimple/emit_infra.py`, near line 10675)
  makes the identical choice for a set comprehension; that is how probe B's
  first line gets 0 from a genuinely-tagged slot.

A tag-3 (`mojo_set_add_none`) slot has `val_i == 0` by construction, and
`mojo_set_iter_val_int` (`runtime/fire_runtime.c`, "Both accessors follow the
int/str view-equivalence rule") only has a cross-view arm for tag 1, so a
`None` member reads as `0`. The SLOT is right — `None in s` is True (a tag-3
probe) and `mojo_set_print` renders it `None` (it reads `sl->tag == 3`
directly). Only the element READ is wrong.

## Exact next step

1. Add a tag-aware BOXED read to the runtime, the set counterpart of
   `mojo_list_get_boxed` / `mojo_list_get_boxed_tagged`: one accessor returning
   an `int64_t` word for the current set element where tag 0 is the raw int,
   tag 1 a boxed/str word, tag 2 a bytes box, and tag 3 the boxed None word
   (`mojo_box_none`/whatever the list path's kind-'n' slot is built from — read
   `_gen_for_list`'s `mojo_list_get_boxed_tagged` arm and
   `_compr_list_loop`'s `_iv_has_kinds` arm first, and reuse their word, mark
   and repr machinery rather than inventing a second None representation).
2. Route BOTH lowerings to it when the set's domain is not uniform:
   `_compr_list_loop` already answers this question with
   `gen._word_has_slot_kinds(_iv)` and then
   `_word_mark_boxed` + `_word_mark_maybe_none`; `_gen_for_set` and
   `_compr_set_loop` never ask. Note a pure-`{None}` set records only the 'n'
   element kind (`ginf.note_set_elem_kind`), which does NOT set the kinds row,
   so either record a None ELEMENT TYPE for an all-None set in
   `_lower_set_literal` (it currently skips `_elem_put` for a word) or teach
   the domain decision about `gen._set_elem_kinds`.
3. Pin with `test_gimple_matches_cpython` on both probes above, single-element
   output only (a multi-element set's iteration order is CPython-hash-
   dependent). The natural home is beside
   `test_none_member_of_a_set_is_not_the_int_zero`
   (`test_gimple_runner.py`, `test_none_member_of_a_set_is_not_the_int_zero`),
   which covers MEMBERSHIP only and is why this went unnoticed.
4. Run `python3 tools/memslot.py --gb 8 --label x -- python3
   test_gimple_runner.py`; it exercises both `_gen_for_set` and
   `_compr_set_loop`.

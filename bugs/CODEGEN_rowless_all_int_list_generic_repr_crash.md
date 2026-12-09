# CODEGEN: a row-less all-int list from `d.keys()` / a set prints through the generic repr and dereferences its ints

Status: open, measured 2026-12-09 on this tree while fixing
`gate:classattr-comprehension` (that job is green; its `sorted(D)` print
carries a static int element type, so it never reaches the walker below).
Filed per the worker rule "file bugs you hit but do not fix." Sibling of the
row-less concat `0`-slot bug (`[0] + [None]` printed `[None, None]`; fixed
2026-12-09 by deriving a row-less side's slots with prior `'i'` — the same
invariant, but a different mechanism and a different fix site).

## Repro (compiled path: `compile_to_gimple` + link `runtime/fire_runtime.c`,
## the harness in `test_classattr_comprehension.py`; all exit 139)

    d = {100000: 1, 3: 2}
    print(list(d.keys()))          # CPython [100000, 3]; compiled SIGSEGV

    print(sorted({100000, 3, 0}))  # CPython [0, 3, 100000]; compiled SIGSEGV

    d = {100000: 1, 3: 2, 0: 3}
    ks = list(d.keys())
    ks.sort()
    print(ks)                      # CPython [0, 3, 100000]; compiled SIGSEGV

All three crash the same way: SIGSEGV in the codegen-emitted
`_mojo_repr_list` (`+572` in the measured builds), i.e. in the PRINT, not in
the sort or the copy — `sorted({100000, 3, 0})` orders correctly through
`mojo_set_sorted` → `mojo_sorted`'s discriminator before the repr dies.
An int at or below the walker's `65536` guard survives (small ints, and `0`
via its explicit arm), which is why this is invisible under the threshold.

## Mechanism

`be2d55e0e` (no `_KindRow` for a list whose slots are all `i`) pruned the
all-`'i'` kinds row that the kinded builders used to record:
`mojo_dict_keys` appends int keys with `mojo_list_append_kinded_int` and
`mojo_set_to_list` with `_list_word_push(l, 'i', ...)`. Before the invariant
those lists carried `"ii"`/`"iii"`; `mojo_list_copy` /
`mojo_list_inherit_kinds` propagated it, and the generic repr walker took
its kinds arm (`mojo_repr_list_kinds`) and printed ints.

Now the list is row-less, and for these shapes the codegen carries no static
element type onto the result (`list(...)` over a dict view, `sorted(<set>)`
whose element type is a word, so `_lower_builtin_sorted`'s set arm does not
`_elem_put` it), so `print` uses `_mojo_repr_list`. With no row it falls to
`_mojo_generic_elem_repr(_e)` per slot, whose dispatch treats a word
`> 65536` as a struct/container pointer (`_mojo_dispatch_repr` / type-tag
read) — for the bare integer `100000` that is a wild dereference. The
`sorted(dict)` shape in `test_classattr_comprehension.py` does not hit it:
`_dict_key_list_elem` types that result `int64_t`, so its print takes the
typed int repr.

## Next step

Pick one (or both), then verify against the three programs above:

1. Carry the static element type onto these results in the codegen — the
   `sorted(dict)` arm already does this via `_dict_key_list_elem` +
   `_word_mark_slot_kinds`; the `list(d.keys())` copy branch and the
   `sorted(<set>)` arm are the missing carries. This fixes the print for
   values whose type IS statically known.
2. Make `_mojo_generic_elem_repr`'s `> 65536` struct dispatch ask the sound
   discriminator first — the precedent is `bd8fab4f8`
   (`mojo_list_contains_str` skips a row-less list's non-string slots via
   `mojo_boxed_is_str`, explicitly for this invariant): a bare integer is
   neither a registered string, a heap block, nor a struct-tagged word, so
   answering "int" there is sound for these producers. Check the genuine
   struct-list arm (a list of instances with no static elem type is this
   walker's reason to exist) before changing the order — `_mojo_is_struct_word`
   is the existing tag test to reuse rather than a new guess.

## Done when

The three programs above print CPython's stdout and exit 0, and
`test_classattr_comprehension.py`, `test_container_ordering.py` and
`test_ptr_registry.py --group kinds_table` stay green (the last pins the
row invariant this must not undo).

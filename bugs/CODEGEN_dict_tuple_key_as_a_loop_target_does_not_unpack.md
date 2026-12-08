# CODEGEN: `for a, b in <tuple-keyed dict>` raises instead of unpacking the TUPLE key

Status: open, measured 2026-12-08 while checking the tuple-target arm of the
dict-loop key-domain round. PRE-EXISTING (the tuple target keeps the text
iterator in that round, so this shape's lowering did not change).

Measured (`tools/pydiff.py`):

    def main():
        grid = {(0, 1): "origin", (2, 3): "east"}
        for a, b in grid:
            print(a, b)
    main()

    CPython  : 0 1 / 2 3        (iterating a dict yields its KEYS; a tuple is
                                 iterable, so the target unpacks it)
    compiled : exit 1, uncaught ValueError from mojo_raise_value_error
               (`not enough values to unpack ... got a shorter string`)

`emit_loops._gen_for_dict`'s starless tuple arm checks
`mojo_dict_iter_key_kind` and raises for every non-str key kind, then measures
the KEY TEXT's length against the target arity (`mojo_strlen` of the content
key / `_slot_key`). For a CONTAINER key the slot HAS the object
(`_DictSlot.keyobj`, the tuple), which is exactly what is iterable, but this
arm never asks for it. `for k, v in grid` (one name per key) and
`for k in grid: a, b = k` both behave; only the tuple TARGET over the dict is
wrong.

The obvious shortcut — "iterate `grid.keys()` instead, `_gen_for_list`'s tuple
arm already unpacks sub-lists" — is NOT sound for this shape either: a
tuple-keyed `grid.keys()` loop works, but the SAME list loop over a STR-keyed
dict crashes, because a str key's view element is a boxed string and the
tuple arm indexes it as a `MojoList`:

    for a, b in {"xy": 1}.keys(): print(a, b)   # CPython x y
    # compiled: exit 1, IndexError in mojo_list_get_boxed

(pre-existing too, and fixed by the same step 1: ask the element's KIND
before unpacking it).

Next step:
1. In the starless tuple arm, when the current key's `keykind` is a container
   and the slot has `keyobj`, unpack the tuple object (`mojo_list_len` /
   `mojo_list_get_boxed` on it, the same per-slot walk `_gen_for_list`'s tuple
   arm does with `_tuple_unpack_slot_elems`) with CPython's arity errors
   ("too many/not enough values to unpack" measured on the TUPLE's length).
   The integer key stays the existing TypeError (`cannot unpack non-iterable
   int object`), and the str key keeps the character split.
2. Expose the object from the runtime: `mojo_dict_iter_key_boxed` (or reuse
   the `mojo_dict_keys` view's element, which this round's `mixed` loop
   already builds) — with the KIND checked first, so a str key still takes
   the character split.
3. Regression case beside `gimple_dict_iteration_yields_key_objects`: the
   program above, plus a 3-slot target over a 2-tuple (CPython ValueError)
   and an int-keyed dict (CPython TypeError).

## Done when

`test_gimple_matches_cpython` on the program above (and its two arity/type
variants) passes.

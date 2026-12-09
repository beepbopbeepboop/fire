# CODEGEN: a starless loop TARGET over a bytes-keyed dict refuses; CPython unpacks the bytes into its integer byte values

Status: open, measured 2026-12-09 while landing the dict-key OBJECT fix (the
commit that added `test_gimple_runner.py`'s
`gimple_dict_key_slot_keeps_the_key_object`). Until that landing a bytes key
kept no `keyobj`, so this shape reached the same refusal; the landing gave a
bytes key its `MojoBytes` in `_DictSlot.keyobj` (so `.keys()`/`.items()`/repr/
`for k in d` yield the object) and that briefly made the loop-target path read
the `MojoBytes` as a `MojoList` — a SILENT wrong value. The `keykind != 0`
guard `mojo_dict_iter_key_obj` now applies (see its definition) restores the
refusal; this doc is the remaining gap, not the regression.

Measured (`tools/pydiff.py`, one file):

    def main():
        d = {b"xy": 1}
        for a, b in d:
            print(a, b)
    main()
    CPython  : 120 121                # iterating b"xy" yields its byte ints
    compiled : TypeError: cannot unpack non-iterable int object (exit 1)

    # the same shape over .keys()
    for p, q in {b"xy": 1}.keys(): print(p, q)      # compiled: same refusal

    # for comparison, a str key IS unpacked into characters ...
    for a, b in {"xy": 1}: print(a, b)              # compiled: x y, as CPython
    # ... and a tuple key into its elements
    for a, b in {(1, 2): "x"}: print(a, b)          # compiled: 1 2, as CPython

The generated loop already has the rule: `_gen_for_dict`'s mixed-domain arm
(`mojo/backend_gimple/emit_loops.py`, the `_bb_cont_dc`/`_bb_text_dc` block)
unpacks the key OBJECT as a list when there is one, splits a str key into
characters otherwise, and refuses a non-str kind. A bytes key is the one
iterable-key domain with no arm.

Exact next step:

1. Runtime: nothing new is needed — `mojo_bytes_len(MojoBytes *)` and
   `mojo_bytes_get(MojoBytes *, int64_t)` (both word-in/word-out, already in
   `runtime/fire_runtime.h`) answer the arity and the i-th byte int.
2. Codegen: in that block, ask `mojo_dict_iter_key_kind(iter_t)` BEFORE the
   container test. `1` (bytes) takes a new arm: arity `mojo_bytes_len`, the
   same two arity errors the str arm raises (CPython's "too many"/"not enough
   values to unpack"), then one slot per byte with
   `mojo_bytes_get(obj, i)` copied in as a plain int64_t word (no
   `_word_mark_boxed`: the word IS the integer, the same way the tuple arm's
   int elements end up). `0` with a non-NULL object stays the container arm;
   `2`/`3` keep the refusal.
3. Keep `mojo_dict_iter_key_obj`'s contract as it now is (container only) or
   retire it for an accessor that says "the list a target unpacks"; do not
   let a `MojoBytes` out of an accessor whose caller treats the answer as a
   `MojoList`.
4. Test: a `test_gimple_matches_cpython` case next to
   `gimple_dict_key_slot_keeps_the_key_object` with both arities (correct
   length, and a `ValueError` for the wrong one) over a direct dict and over
   a saved `.keys()` list; `tools/pydiff.py` must say OK.

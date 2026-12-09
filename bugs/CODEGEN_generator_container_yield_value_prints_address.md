# CODEGEN: a container yielded by a generator prints as its address

**Status (2026-12-09, partial):** the SET case is fixed, both as a scalar
yield and inside a tuple yield. `yield s` for a set `s` prints `{'q'}` /
`{1}`, and `yield (s, 'f1')` prints `({'q'}, 'f1')`, not the set's address.
The fix has four parts, all pinned by `run_generator_container_yield_tests`
in `test_gimple_generator_runner.py` (each case fails on the prior tree and
passes now; the file's only other failures are the three
`bugs/SUITE_gimple_generator_runner_4_failing.md` cases):
- `mojo/middle/types.py` `slot_kind_byte`: a set element maps to the `'o'`
  (kind unknown, dispatch on the value) slot, not `'l'`, which is the
  nested-list arm and walked a set pointer as a list. `slot_kind_const`
  knows `'o'`.
- `runtime/fire_runtime.c` `_word_slot_store`: a registered set word is
  stored under `'o'` (it was `'i'`), so a tuple built by
  `mojo_list_append_word` (a generator's `__mojo_tuple_box_N`) records it
  as a container.
- `mojo/backend_gimple/emit_exprs.py` `_append_set_element`: a set-typed
  element of a list or tuple literal goes through `mojo_list_append_word`
  instead of the typed int append.
- `mojo/backend_gimple/module_gen.py` `_mojo_generic_elem_repr`: a
  registered set arm (the codegen-emitted generic walker had list and dict
  arms only).
- `mojo_cstr_or_int_str` (runtime) has a registered-set arm, and its release
  path frees that fresh string.

Still open (this doc stays until these land):

1. **Scalar DICT yield** (the doc's first repro): no runtime renderer exists
   for a dict. `_mojo_repr_dict` is codegen-emitted per module, and the
   repr cluster that holds it is dropped by `_repr_cluster_reachable`
   (module_gen.py) when the consumer never names it, so a runtime arm
   cannot call it. Options, with the readings:
   - (A) producer-typed yield: have `_static_env`/`_yield_kind`
     (mojo/middle/coro.py) report a container kind for a dict-typed local,
     and have the consumer type `v` as `MojoDict *`, so `print(v)` names
     `_mojo_repr_dict` and the cluster is reachable by construction. Compile-
     time, no runtime duplication. Needs the consumer-side ctype plumbing,
     which today is runtime-decided for every scalar yield (`v` is int64_t).
   - (B) runtime dict walker: a second copy of `_mojo_repr_dict`. Rejected by
     CLAUDE.md's no-duplicate rule unless `_mojo_repr_dict` is rewritten to
     call it.
   - (C) register a dict-repr hook from the cluster and force the cluster in
     any module that prints an int64 word: measured cost is every
     print-of-a-word module carries ~the whole repr cluster. Not recommended.
   Recommendation: (A). Exact files: mojo/middle/coro.py (`_yield_kind` /
   `_static_env` dict arm, `_KIND_CTYPE`), the generator consumer's for-target
   ctype in mojo/backend_gimple (find where `v = _t3` is declared),
   gimple_codegen `_repr_cluster_reachable` (verify `_mojo_repr_dict` is
   reached). Test: the scalar dict repro above, oracle-compared.
2. **Tuple form, DICT only** (`yield (x, 'f1')` with `x` a dict): the set
   tuple form is fixed (see Status). A dict slot is still classified as
   `'l'` by `slot_kind_byte`, and it reaches `_word_slot_store` as an
   int word. Once item 1 gives a dict a renderer, the dict arm goes in the
   same places as the set arm: `slot_kind_byte`, `_word_slot_store`,
   `_append_set_element`'s sibling in `emit_exprs.py`, and the generic
   walker in `module_gen.py`.

**Origin:** found 2026-12-09 while fixing the sibling loop-target retype in
`_emit_generator_tuple_unpack`. It is independent of that retype: the scalar
`yield` repro does not involve a tuple unpack.

## Symptom

When a compiled generator yields a container VALUE, the consumer receives
the container's pointer as an integer and prints the address instead of the
container:

    def gen():
        x = {'a': 1}
        yield x

    def main():
        for v in gen():
            print(v)
    main()

CPython: `{'a': 1}`
compiled: `4351849008` (exit 0, no diagnostic; the number is the pointer).

The same value inside a tuple yield:

    def gen():
        x = {'a': 1}
        yield (x, 'f1')

    def main():
        for v in gen():
            print(v)
    main()

CPython: `({'a': 1}, 'f1')`
compiled: `(4311937712, 'f1')`.

A `set` behaves the same way in these two contexts (`(4345049776, 'f1')`).
A `list` and `bytes` are correct, and a set read through a tuple-unpack
(`for row, fname in gen(): print(row, fname)`) IS correct, because that
consumer binds the slot through the tagged-word path in
`_emit_generator_tuple_unpack`. So the gap is the generator's value channel
(and the plain tuple repr) losing the container KIND.

## Root cause / next step

The yielded value travels as one `int64_t` (`_yield_shim` /
`__mojo_gen_value`), and the consumer's static ctype for the value decides
how it is printed. For a container the static ctype is lost (the dict's
`MojoDict *` becomes a word), so nothing marks it as a container to the
repr. The tagged-word machinery (`_word_mark_boxed` /
`_word_mark_tagged`, `mojo_list_get_boxed`'s kind byte) already tells a
list/dict/set slot apart from an int in the tuple-unpack path; the same
classification needs to reach the scalar yield consumer.

Exact next step: compile the scalar repro with `--dump-full`, look at the
generated `_gimple_gen_*` promise type and the consuming `print(v)` ctype,
then compare with the tuple-unpack case that works. Either the producer
must box a container yield by kind (`mojo_list_append_word` already records
'list'-style kinds) or the consumer must read the handle's kind at run time
(`mojo_value_kind`, the way `mojo_list_get_boxed` does) before printing.

## Quick test

Add the two programs above next to the tuple-yield cases in
`test_gimple_generator_runner.py` (oracle-compared against CPython):

    python3 test_gimple_generator_runner.py

wrapped in `python3 tools/memslot.py --gb 8 --label x --`.

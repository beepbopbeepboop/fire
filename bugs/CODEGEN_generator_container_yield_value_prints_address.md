# CODEGEN: a container yielded by a generator prints as its address

**Status (2026-12-09, partial):** the SCALAR SET case is fixed. `yield s`
for a set `s` now prints `{'q'}` / `{1}` instead of the set's address:
`mojo_cstr_or_int_str` (runtime/fire_runtime.c) has a registered-set arm that
renders the set through `mojo_repr_boxed`, and its release path frees that
fresh string. Pinned by `run_generator_container_yield_tests` in
`test_gimple_generator_runner.py` (both cases failed before the change,
both pass after; the full file's only failures are the three
`bugs/SUITE_gimple_generator_runner_4_failing.md` cases, which fail
identically on a pristine HEAD export).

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
2. **Tuple form** (`yield (x, 'f1')`): the tuple's slots are built by
   `__mojo_tuple_box_N` -> `mojo_list_append_word` -> `_word_slot_store`
   (runtime/fire_runtime.c), which classifies a registered dict or set word as
   kind 'i', so the repr prints it as an integer. The same defect shows in a
   PLAIN tuple literal (see `bugs/CODEGEN_tuple_literal_container_element_prints_wrong.md`).
   A fix needs new slot kinds for dict and set in `_word_slot_store`, its
   sibling classifiers, `mojo_list_get_boxed` (raw word, like LIST), and
   `mojo_repr_list_kinds`; for a set, the renderer already exists
   (`mojo_repr_boxed`); for a dict it hits item 1.

**Status:** open, not started. Found 2026-12-09 while fixing the sibling
loop-target retype in `_emit_generator_tuple_unpack`. It is an independent,
pre-existing defect: it reproduces on the unmodified tree and needs no
reused loop target (the scalar-`yield` repro does not even involve a tuple
unpack). Re-verified still-open 2026-12-09 against master at the ADAPT
landing of the c-analyzer remaining-plan branch: both repros below fail
exactly as described (the dict's address printed, in the scalar and the
tuple-yield form).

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

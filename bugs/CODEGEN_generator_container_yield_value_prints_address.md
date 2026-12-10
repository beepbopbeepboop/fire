# CODEGEN: a container yielded by a generator prints as its address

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

# CODEGEN: a tuple literal holding a dict or set prints the container as a number

**Status:** open, not started. Found 2026-12-09 while fixing the scalar set
yield in `bugs/CODEGEN_generator_container_yield_value_prints_address.md`: the
same word-kind gap reaches a PLAIN tuple, with no generator involved.

## Symptom

    def main():
        s = {'q'}
        print((s, 2))
        t = ({'a': 1}, 'f1')
        print(t)
    main()

CPython:

    ({'q'}, 2)
    ({'a': 1}, 'f1')

compiled (exit 0, no diagnostic):

    ([4294967295], 2)
    ([0], 'f1')

The container's pointer is recorded as an integer slot. A list element inside a
tuple is correct, so only dict and set elements are affected.

## Root cause

A tuple is a `MojoList` built by `mojo_list_append_word`, which calls
`_word_slot_store` (runtime/fire_runtime.c). `_word_slot_store` classifies a
registered list pointer as `MOJO_KIND_LIST` but has no arm for a registered
dict or set, so it falls through to kind `'i'`. The tuple repr then prints the
slot as an integer. The dict/set renderer gap is the same one described in
`CODEGEN_generator_container_yield_value_prints_address.md` (item 1: there is
no runtime dict renderer; set has `mojo_repr_boxed`).

## Next step

Work the tuple slot-kind fix described in
`CODEGEN_generator_container_yield_value_prints_address.md` (item 2) together
with that doc's dict-renderer decision. Quick test: add the two programs above
to `test_gimple_generator_runner.py` (or a plain-program runner beside it), both
oracle-compared against CPython, and require both to pass.

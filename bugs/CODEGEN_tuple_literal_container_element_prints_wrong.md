# CODEGEN: a tuple literal holding a dict prints the dict as a number

**Status (2026-12-09, partial):** the SET element is fixed. `(s, 2)` with a
set `s` prints `({'q'}, 2)`, and the pin is `container_tuple_literal_set` in
`test_gimple_generator_runner.py`. The cause was two things: the tuple
literal appended a set element through the typed int append, and
`slot_kind_byte` gave a set the `'l'` (nested list) kind. The fix is in
`bugs/CODEGEN_generator_container_yield_value_prints_address.md` (Status).

The DICT element still prints its address: `({'a': 1}, 'f1')` gives
`([0], 'f1')` (the dict's pointer is an int slot). There is no runtime
dict renderer, and this is the same decision as item 1 of that doc.

## Symptom (dict)

    def main():
        t = ({'a': 1}, 'f1')
        print(t)
    main()

CPython: `({'a': 1}, 'f1')`
compiled: `([0], 'f1')` (exit 0, no diagnostic).

## Next step

Resolve the dict-renderer decision in the generator doc (item 1), then extend
the set arms to dict: `slot_kind_byte` (dict to `'o'`), `_word_slot_store`
(registered dict to `'o'`), `_append_set_element` (dict elements too), and the
generic walker in `mojo/backend_gimple/module_gen.py`. Quick test: add
`({'a': 1}, 'f1')` to `run_generator_container_yield_tests` (oracle-compared
against CPython).

# CODEGEN: a fieldless struct with a user `__repr__` prints its address in a set

Found 2026-12-09 while re-verifying the fieldless-struct user-`__repr__` fix
(commit b38e55f46) against current master. That fix made list, dict, tuple,
direct `print`/`repr`/`str` render a fieldless struct through its user
`__repr__` (regression test `gimple_fieldless_struct_user_repr_in_container`
in `test_gimple_runner.py`). A *set* still does not.

## Repro

    class L:
        def __repr__(self):
            return "L<lit>"

    def main():
        print({L()})

    main()

CPython prints `{L<lit>}`. The compiled program (master + b38e55f46) prints
`{4339217072}` -- the object's address as a decimal, exit 0. The same class
in `[L()]`, `{"j": L()}`, `(L(),)`, `print(L())`, `repr(L())` and `str(L())`
all render through `__repr__`/`__str__` correctly after that fix. A struct
WITH a field prints correctly in a set (`{F()}` -> `{F<k>}`).

(Adding user `__eq__`/`__hash__` to either a fieldless or a fielded struct
fails compilation with a conflicting-types error for `<S>___eq__`; that is a
separate, pre-existing signature bug affecting both shapes equally and is
not this report.)

## Expected

A fieldless struct with a user `__repr__` renders through it inside a set,
the same as inside a list or dict and the same as a fielded struct.

## Where to look

The set renderer is not the list/dict route: `_mojo_repr_set` in
`mojo/backend_gimple/module_gen.py` renders tag-4 slots via
`mojo_set_struct_slot_repr` and everything else as `mojo_repr_int(val_i)`,
with no `mojo_repr_struct_word` fallback of the kind the dict renderer
applies to kind-0 slots. The struct set store
(`set_struct_elem_operands`/`emit_set_add_struct` in
`mojo/backend_gimple/emit_infra.py`) only takes the tag-4 route when
`struct_set_eq_shim` (`mojo/backend_gimple/emit_methods.py`) returns a
comparator -- which requires user `__eq__` AND `__hash__` -- so a repr-only
fieldless struct is stored as a plain int word. A fielded one survives via
the generic tagged-struct repr hooks; a fieldless one has no field dump and
(before b38e55f46) was excluded from `reflect_emitted`, and even now the set
renderer never consults that hook. Confirm with a generated-C dump: check
whether `_mojo_repr_L` is emitted (it should be, post-fix) and which slot
tag/kind the set store gives the element.

## Next step

1. Dump the generated C for the repro; identify the set store site's slot
   tag for `L()` and why the fielded case takes a different route.
2. Give the set repr route the same fallback the dict route uses, or admit
   a user-`__repr__` struct to the set struct store with its elem-repr shim
   (`struct_has_user_repr` in `mojo/middle/exprtypes.py` is the existing
   one-predicate gate) -- whichever the dump shows is missing; do not
   special-case the input.
3. Add a quick test next to `gimple_fieldless_struct_user_repr_in_container`
   in `test_gimple_runner.py` (expected output from CPython on the same
   source) and register it in the `__main__` block.

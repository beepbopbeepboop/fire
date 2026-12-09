# CODEGEN: a struct with no fields and a user `__repr__` prints its address in a container

Found 2026-12-09 while fixing the struct repr shim leak (the `str()`/`repr()` route
ownership fix, which closed the repr-shim leak report).

## Repro

    class L:
        def __repr__(self):
            return "L<lit>"

    def main():
        print([L()])
        print({"j": L()})

    main()

CPython prints `[L<lit>]` and `{'j': L<lit>}`. The compiled program prints the
object's address as a decimal, e.g. `[4306312304]` and `{'j': 4306312304}`,
exit 0. (`print(L())` on its own is not checked here.)

Adding a field (`def __init__(self): self.k = 0`) makes it print correctly, so
the trigger is a struct with no fields and no `__init__`.

## Expected

Every struct with a user `__repr__` renders through it, field or not, inside a
container, the same as with a field.

## Where to look

The struct repr shim and its element shim are emitted by
`_emit_reflection_dispatch` in `mojo/backend_gimple/module_gen.py`. The shim is
gated on `reflect_structs` (a struct with fields, filtered by
`_emitted_structs`/`_struct_allocs_needed`), so a fieldless struct probably gets
no `_mojo_elem_repr_<S>` and no `_mojo_repr_<S>`. The list walker then falls to
the generic `_mojo_generic_elem_repr`, whose tag dispatch finds no tagged
struct for a value allocated with no fields (the same "no runtime type tag"
case the `_mojo_repr_list` comment describes). Confirm which of these holds
before changing anything: compile the repro with `gimple_codegen` and grep the
generated C for `_mojo_elem_repr_L` / `_mojo_repr_L`.

## Next step

1. Dump the generated C for the repro and check whether a `_mojo_elem_repr_L`
   or `_mojo_repr_L` exists.
2. If not, make the shim gate accept a fieldless struct that has a user
   `__repr__` (the gate should be the same `_erep_ok` the shim already uses),
   and add a quick test next to `test_bytes_keyed_dict_second_struct_repr` in
   `test_gimple_runner.py`, expected output from CPython on the same source.

# CODEGEN: `print(<dataclass instance>)` prints the pointer as a decimal

**Status: open. Found 2026-12-09 while pinning `@dataclass` value equality /
struct set membership (`test_dataclass_value_eq_set_membership.py`). Not a
regression from that fix: the repr of the same instance is correct everywhere
else (`print([p])`, `print({p})`, `str(p)`), only the direct single-argument
`print(p)` form is wrong.**

## What was run

    # .tmp/probe_print_p.py
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class P:
        x: int
        y: str

    def main() -> None:
        a = P(1, "a")
        print(a)

    main()

compiled with `python3 fire.py build -o probe_print_p_bin .tmp/probe_print_p.py`.

## What was seen

    CPython:   P(x=1, y='a')
    compiled:  1840623160          (the instance pointer)

`print([a])` and the set/dict repr paths are correct because they call the
generated `_mojo_repr_P`. The direct form lowers to the generic numeric tail of
`emit_infra.py`'s print lowering (`sprintf(buf, "%d", a)`) — the generated
`.ci` shows `_slit_10001 = "%d"` immediately followed by
`sprintf (_t7, _t9, a)`.

## Where

`mojo/backend_gimple/emit_infra.py`, the print argument's type chain (around
the `is_list`/`is_dict`/`is_bytes`/`is_set` arms, ~line 12980-13010): there is
no arm for a user-struct-pointer `atype`, so it falls to the final
`sprintf(..., printf_fmt(atype), ...)` tail. A Mojo `struct` with a user
`__str__` does not hit this (its print path goes through `__str__`); a
`@dataclass` has no `__str__`, only the reflection-generated `_mojo_repr_<S>`.

## Exact next step

1. Add a struct-pointer arm before the generic numeric tail: when `atype` is
   `ends_in_star` and `gimple_exprtypes._struct_name_of(atype)` has fields in
   `gen.struct_field_types`, call `_mojo_repr_<S>(obj)` (the same helper the
   list/set repr walkers use) and print its owned result. The forward
   declaration already exists in the reflection preamble for every reflected
   struct.
2. Pin it in `test_dataclass_value_eq_set_membership.py` by adding
   `print(a)` and its CPython-matching line to the embedded source (the test
   compares compiled stdout with CPython byte for byte).
3. Then delete this doc in the same commit.

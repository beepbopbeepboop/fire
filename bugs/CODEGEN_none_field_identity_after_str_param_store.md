# CODEGEN: `self.x is None` is wrong when `x` is also stored from a `str` parameter

Found 2026-12-10 while fixing `CODEGEN_os_path_join_word_attribute_with_fstring_arg`
(the `None`-then-reference store fix in `emit_stmts.py` does not reach this shape).

## Repro

    class K:
        def __init__(self):
            self.name = None
        def set_name(self, v: str):
            self.name = v

    def main():
        k = K()
        print(k.name is None, k.name is not None)
        k.set_name("abc")
        print(k.name is None, k.name is not None)

    main()

- CPython: `True False` then `False True`.
- Compiled (HEAD and with the 2026-12-10 fix): `False True` then `False True`.

## What the generated C shows

`K___init__` stores the shared None box into the field:
`self->name = mojo_box_none()`. The field is `int64_t name` (word), and its
`is None` read compares the word with `mojo_box_word(mojo_box_none())` == `0`,
so the box is not None.

The field is not classified `refs`, so the 2026-12-10 store fix (a refs-only
field writes the NULL word) does not apply. `value_class_of` answers `unknown`
for the store `self.name = v` because `v` is an annotated `str` parameter whose
class comes from `param_value_class`, and that returns no evidence for it.
The same field with a *literal* string store (`self.tag = "t"`) IS classified
`refs` and is correct after the fix (`test_gimple_runner.py`,
`gimple_none_field_identity_after_str_store_in_method`).

## Next step

1. Measure `param_value_class(gen, 'K_set_name', 'v')` for `v: str` with a
   literal-string call site. Expected `refs`; if it answers `unknown`, the
   parameter arm of `value_class_of` (`emit_infra.py`) is the defect.
2. If the parameter class is right and the field still says `unknown`, the
   `mixed_field_names` / `field_value_class` path needs the parameter store
   counted the same way as a literal store.
3. Add `gimple_none_field_identity_after_param_store` to `test_gimple_runner.py`
   next to `gimple_none_field_identity_after_str_store_in_method`, with the
   CPython output above as the expectation.

# `Dict.get` on a struct field or a returned dict answers the erased word

`Optional[T]` of a value type is boxed (`types.opt_box_ctype_of`: NULL for
None, else a cell). `Dict.get` boxes its result only when the receiver is a
local or parameter declared `Dict[K, T]`
(`emit_methods._dict_get_opt_ctype`). Any other receiver still answers the
bare word, so a stored 0 is falsy.

## Status

Open (measured 2026-12-30, `fire.py build`, `.mojo` source). With
`self.d["a"] = 0` in a struct whose field is `Dict[String, Int]`, and
`m = make()` for a `def make() -> Dict[String, Int]` holding the same:

    var h = self.d.get("a")
    if h:                        # skipped, Mojo takes it
    var q = m.get("a")
    if q:                        # skipped, Mojo takes it

Printing either is right, and so is a typed destination
(`var x: Optional[Int] = s.d.get("a")`).

## Plan

`_dict_get_opt_ctype` asks for the receiver's `Dict` annotation: add the two
missing sources, the struct field's declared annotation and the callee's
declared return annotation (both survive only as C types today, where
`Int` and an unknown value type are the same `int64_t`). Tests: the program
above, against `tools/mojo run`.

## Done when

`test_dict_get_box_on_field_or_call.py` passes — the program above, against
`tools/mojo run`.

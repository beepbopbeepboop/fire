# A dict subscript with a fresh slice key miscompiles (and leaks the key)

Part 12 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc, plus the
correctness defect it exposes: a fresh key temp consumed by a subscript must both be USED correctly and freed
afterwards.

## Goal

Measured on the current tree with `d: dict[str, int]`, `d = {"bcd": 42}`, `s = "abcdef"`:

- `d[s[1:4]]` miscompiles. `compile_to_gimple` shows no dict lookup at all: the slice bounds are added to the
  dict pointer (`_t3 = (MojoDict *)(_t4 + _t5)`) and the result is that pointer read back as an `int64_t`.
  A linked run prints `4382091681` where CPython prints `42`.
- The neighbouring shapes are correct but leak: `d[k]` (named) and `d["bcd"]` (literal) lower through
  `mojo_dict_subscript_boxed` / `mojo_dict_slot_boxed`, and `d[s.upper()]` also looks up correctly — but the
  `string_upper` temp is never freed.

So the dict arm of `emit_calls._lower_subscript` routes a slice-key expression down the integer-index path
(pointer arithmetic on the dict) instead of the boxed string-key path the literal/named/`upper()` keys take.
Find why the slice node's type/shape misses the string-key dispatch, route it to the same boxed lookup, and
free a fresh `char *` key temp (slice, `upper()`, concat — measure each shape) after the lookup through
`emit_infra.free_fresh_read_operand`, so a named key variable keeps its owner.

Measure first with `compile_to_gimple` on `d["bcd"]`, `d[k]`, `d[s.upper()]`, `d[s[1:4]]` and a linked run of
the slice-key shape before changing anything.

## Acceptance

- `d[s[1:4]]` with the inputs above returns `42` in a linked run (CPython's answer), and the generated C
  contains the boxed dict lookup, not pointer arithmetic on the dict.
- The fresh slice/`upper()` key temp is freed after the lookup; a named key is not freed.
- `d["bcd"]` and `d[k]` keep their current correct lowering and results.
- A 1000-iteration linked run over slice keys prints the CPython sum with no crash.

## Done when

Test: `test_dict_subscript_slice_key_regress.py` (new; `compile_to_gimple` shape assertions plus linked
`program_stdout_linked` runs asserting `42` and the loop sum).
Command: `python3 test_dict_subscript_slice_key_regress.py`
Red before the change (wrong linked answer `4382091681`, no free), green after.

Pins that must stay green: `test_dict_slot_read_regression.py`, `test_dict_none_key.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).

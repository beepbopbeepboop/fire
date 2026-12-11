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

## Status (2026-12-11)

**Landed (routing fix, the miscompile):** `emit_calls._lower_subscript`'s regular-slice arm
overwrote `node.index.obj` with the outer receiver unconditionally. For `d[s[1:4]]` the parser
gives `SubscriptExpr(obj=d, index=SliceExpr(obj=s, ...))` (the nested-slice shape its `x[y[1:]]`
comment describes), so the key's object became the dict and the bounds became pointer arithmetic on
it. The arm now attaches the object only when `node.index.obj is None`; a slice that already has its
object lowers as the key expression, and reaches `_ls_dict`'s boxed string-key lookup.
Measured before the fix: the linked `print(d[s[1:4]])` exited 139 (segfault), and the generated C
had `_t9 = (MojoDict *)_t12` (dict + offset). After: the linked run prints `42` and the 1000-iteration
sum matches. `test_dict_subscript_slice_key_regress.py` covers both, plus `d["bcd"]`, `d[k]`,
`d[s.upper()]` keeping the boxed lookup. Pins `test_dict_slot_read_regression.py`,
`test_dict_none_key.py` and `test_subscript_of_slice_frees_fresh_receiver.py` are green.

**Not landed: freeing the fresh key temp.** The key cannot be freed right after
`mojo_dict_subscript_boxed`. `_ls_dict` records the key (`_record_dict_read_src`,
`_mark_unknown_dict_value` with key kind `str`), and consumers re-read the slot later by the key's
C name: `mojo_dict_slot_boxed(d, _tN)` (`emit_infra` escape boxing), `mojo_dict_str_slot` (print/str),
and the `x = d[k]` alias that copies the record onto `x` (`emit_stmts`). A free at the lookup would
make `x = d[s[1:4]]; print(x)` read freed memory. This is reasoned from the code; I did not
reproduce the use-after-free. The free needs the key to outlive its last recorded reader. The
options are: (a) a scope-exit free registered with the enclosing block's cleanup stack, the way
`mojo_cleanup_push_*` handles named locals (`emit_infra` ~14800-15470); or (b) the record owns a copy of
the key. Next step: choose one, then measure `x = d[s[1:4]]; print(x)` and a loop body with the key
read after its block, then free the fresh `char *` key (slice, `upper()`, concat) through
`free_fresh_read_operand` once the lifetime is covered. A named key must stay unfreed.

**Still open:** the Acceptance bullet "fresh key temp freed after the lookup" (the leak remains for
slice, `upper()` and concat keys). The doc stays open for that free.

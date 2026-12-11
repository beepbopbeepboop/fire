# GIR spread call to a free function with a defaulted fixed parameter before `*extra` mis-binds the vararg list and re-boxes bool defaults

Found 2026-12-10 while landing `bug-gir-selfhost-worklist-part8-part2` (its
keyword-only shapes are fixed; see `test_gir_selfhost_worklist_part8_part2.py`).
This doc is the sibling the binder still gets wrong: a `*` spread against a
callee whose FIXED parameter has a default and which is followed by `*extra`
(no `**kwargs`). Method calls are `GIR_selfhost_worklist-part8-part3`.

## Measured (2026-12-10, on master + the part8-part2 binder change)

Each program is compiled with `test_gimple_runner.compile_mojo_to_gimple_exe`
and run; expected values are CPython's.

| program | expected | master | with the binder change |
|---|---|---|---|
| `def k(a=3, *extra)` / `k(*[])` | `3 0` | `[] 0` | `3 1` |
| `def k(a=3, *extra)` / `k(*[7])` | `7 0` | `[7] 0` | `7 1` |
| `def k(flag=False, *extra)` / `k(*[])` | `False 0` | `[] 0` | `True 1` |
| `def k(flag=False, *extra)` / `k(*[True])` | `True 0` | `[True] 0` | `True 1` |
| `def k(a, *extra)` / `k("x", *[1, 2])` | `x 2` | `x 2` | `x 2` (correct both) |

So master is wrong for all defaulted-fixed shapes; the binder change fixes the
first slot's value for `a` but leaves `*extra` with one phantom element, and it
leaves a bool fixed default boxed twice.

## Root causes (read from the generated GIMPLE for `h(*[])`, `def h(flag=False, *extra)`)

1. **Phantom `*extra` element.** A single-`*` spread does not reach
   `_expand_sole_spread_into_fixed_slots` before the call's own packing:
   `_lower_named_call` runs `gen._pack_vararg_trailing_params(...)` at
   `mojo/backend_gimple/emit_calls.py:16304` and only then the expansion at
   `:16334`. `_spread_bound` (`:16155`) covers only `**` spreads. The binder
   (`_bind_spread_vararg_call`, `:14321`) returns `_expanded + _trailing`
   with the `*extra` rest as one `MojoList *` pair, and for a callee with no
   `**kwargs` the value path then packs that pair again into a one-element
   list (`mojo_list_append_int(_t13, _t14)` where `_t14` is the rest list).
   The `*args`-with-kwonly shape does not hit this, which is why the kwonly
   tests pass.
2. **Double box of a bool fixed default.** The fixed-slot default arm of
   `_bind_spread_vararg_call` (the `_dflt_by_name` branch, ~`:14420`) copies
   `_spread_default_value(...)`, which is already `mojo_box_from_bool(0)`.
   `_box_param_call_args` (`mojo/backend_gimple/emit_infra.py:12924`) then
   treats the slot as OMITTED (its index is not in `_by_slot`) and boxes its
   pad by the default node again: `_t11 = mojo_box_from_bool(_t5)` where
   `_t5 = mojo_box_from_bool(0)`. A box of a box is nonzero, so `False`
   prints `True`.
   The keyword-only path avoided this by marking its temp
   `gen._word_mark_tagged(_slot)` (`_kwonly_slot_from_dict_or_default`). That
   cannot be copied to the fixed-slot loop as is: that loop's `_slot` also
   holds a BARE word on the list-element and dict-int reads, and the name
   facts are flow-insensitive, so marking the slot would un-box those.

## Next step

- Decide the arm for (1): the single-`*` spread against an `*args` callee
  should bind through the late route only when `_pack_vararg_trailing_params`
  has been told the call carries a spread (`call_has_spread`), or the binder
  should run before the packer and return a result the packer leaves alone.
  Check the `h(*[])` GIMPLE after either change; `len(extra)` must be `0`.
- For (2): give the fixed-slot default its own temp (`_dslot`), mark only that
  temp tagged, and copy it into `_slot` on the default branch, so the list and
  dict-int reads keep their bare-word facts. Then `flag=False` with `*[]` and
  `*[True]` print `False 0` and `True 0`.
- Pin both with `test_gir_selfhost_worklist_part8_part2.py`-style compile-and-run
  cases (`k(*[])`, `k(*[7])`, `h(*[])`, `h(*[True])` above), and keep the four
  existing cases there green.
- Verify with the narrow tests only: `test_gir_selfhost_worklist_part8_part2.py`,
  `test_regression_unpack_spread.py`, `test_dict_spread_unexpected_key.py`,
  `test_spread_string_regression.py`. (`test_regression_param_callee_unpack_spread.py`
  and the params30 test in `test_gir_selfhost_worklist_part8.py` already fail on
  master; they are not this bug.)

# A fresh slice argument to a builtin `str` method is never freed

Part 14 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary consumed by a call that does not let it escape must be freed after the call.

## Goal

Measured with `compile_to_gimple` on the current tree: `return s.replace("a", s[1:2])` lowers to
`_t4 = mojo_cstr_slice_cp (s, ...)` then `_t5 = _char_replace_impl (..., _t4)`, `return _t13` — `_t4` is never
freed. `_char_replace_impl` always returns a copy (the lowering already registers its RESULT fresh, see the
`gen._fresh_vals.add(_rep)` comment in `mojo/backend_gimple/emit_methods.py`), and it reads the replacement
argument without retaining it. Measure the sibling read-only str-method arms the same way —
`find`/`index`, `startswith`/`endswith` (the `mojo_str_startswith*` arms in `emit_methods.py`), and `split`
with a fresh separator (`s.split(s[1:2])`, where the runtime reads the separator and returns a new list) —
and free the fresh `char *` argument after the call at each arm that leaks, through
`emit_infra.free_fresh_read_operand` (or the fresh-char* predicate the other arms use), so a named string
argument keeps its owner.

Do not touch the struct-method path: a fresh argument to a direct static method call is already freed
(Status 2026-12-09e of the hard doc; `make().m(s[1:4])` shows the free). This part is only the builtin
str-method arms in `emit_methods.py`. If a measured arm's runtime DOES retain its argument, leave that arm
alone and say so in the commit/test — only free what the runtime demonstrably copies or merely reads.

Measure first with `compile_to_gimple` on `s.replace("a", s[1:2])`, `s.find(s[1:3])`,
`s.startswith(s[1:2])` and `s.split(s[1:2])` before changing anything.

## Acceptance

- Each leaking arm frees the fresh slice argument after its runtime call; the method results are unchanged.
- A named string argument (`s.replace("a", t)`) is not freed.
- A 1000-iteration linked run over the freed shapes prints the CPython answers.

## Done when

Test: `test_str_method_frees_fresh_arg.py` (new; `compile_to_gimple` shape assertions per arm plus a linked
1000-iteration runtime check, following `test_slice_frees_fresh_receiver.py`).
Command: `python3 test_str_method_frees_fresh_arg.py`
Red before the change on the leaking arms, green after.

Pins that must stay green: `test_call_arg_nonescaping_frees.py`, `test_join_frees_fresh_operand.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).

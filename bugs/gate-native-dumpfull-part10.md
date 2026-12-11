# `dict.get` / `list.pop` on a fresh display leaves the display unfreed

Part 10 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary consumed by a call that does not let it escape must be freed after the call.

## Goal

Measured with `compile_to_gimple` on the current tree: `{"a": 1}.get("a", 0)` builds the dict display `_t1`,
calls `mojo_dict_get_int_or (_t1, ...)` and returns with no `mojo_dict_free`; `[1, 2, 3].pop()` builds the list
display `_t1`, calls `mojo_list_pop_at (_t1, ...)` and returns with no `mojo_list_free`. The `get` reads a value
out (an int copy, or the default); `pop` returns one element and leaves the shell — neither retains the display.
The relevant arms are in `mojo/backend_gimple/emit_methods.py` (`mojo_dict_get_int_or` and the `mojo_list_pop_at`
/ `mojo_list_pop_at_boxed` calls).

Free the fresh display receiver after the call through `emit_infra.free_fresh_read_operand` / the display-arm
predicate the other consumers use, so a named receiver (`d.get(...)`, `xs.pop()`) keeps its owner. Shell-only
free for the dict and for the popped list: a `str` value returned by `get`/`pop` aliases storage the display's
slots reference, so an owned-strings free would dangle it — measure the returned-value shapes (`dict[str, str]`,
`list[str]`) before choosing, and keep the conservative guard the `min`/`max` arms use for pointer elements if
the measure says the shell free is not the safe one. Also measure a fresh key argument (`d.get(s[1:4])`): if it
leaks the same way, free it at the same site; if it does not, leave that shape to part 12's dict-subscript work.

Measure first with `compile_to_gimple` on the two snippets above (and the `str`-valued variants) before
changing anything.

## Acceptance

- `{"a": 1}.get("a", 0)` frees the dict display after the get; `[1, 2, 3].pop()` frees the list display after
  the pop; both return the CPython values.
- A named dict/list receiver of `get`/`pop` is not freed, and mutating semantics are unchanged (a `pop` on a
  named list still shrinks it).
- A 1000-iteration linked run over both shapes prints the CPython answers, including a `pop` that empties a
  fresh display.

## Done when

Test: `test_dict_get_list_pop_free_fresh_receiver.py` (new; `compile_to_gimple` shape assertions plus a linked
1000-iteration runtime check, following `test_minmax_frees_fresh_operand.py`).
Command: `python3 test_dict_get_list_pop_free_fresh_receiver.py`
Red before the change on the leak cases, green after.

Pins that must stay green: `test_call_arg_nonescaping_frees.py`, `test_slice_frees_fresh_receiver.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).

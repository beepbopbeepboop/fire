# INTERP: `except ... as e` binds the error OBJECT in the interpreter and the MESSAGE TEXT in the compiled path

Found 2026-12-10 while fixing CODEGEN_list_element_from_except_binding
(deleted), commit `63bd31472`: that doc's repro names
`fire.py run` as an alternate runner, and the interpreter fails on it with a
DIFFERENT error than the compiled path's symptom. The two engines bind the
handler name to different things, and only `print(e)` / `str(e)` happens to
agree between them.

## Repro

    def boom(n: Int) raises:
        raise Error("zero")

    def main():
        try:
            boom(0)
        except Error as e:
            print(e)
            print(len(e))

Compiled (`test_gimple_runner.compile_mojo_to_gimple_exe` / `fire.py build`):
prints `zero` then `4` — `e` is the message `char *`, so `len` is the message
length. The compiled path's own tests encode this:
`gimple_handler_return_with_finally_repeated_calls` does `len(e) + 100`, and
`test_caught_exception_prints_its_message`'s docstring records the deliberate
change — "The object is now the registered message text, with the args list
in a header before it."

Interpreter (`python3 fire.py run`, same text): prints `zero`, then dies:

    TypeError: object of type 'MojoError' has no len()

`e` is bound to the raised `MojoError` object
(`myinterpreter.py` `eval_Try`: `bound_value = self._raised_mojo_value if
isinstance(e, MojoRaisedException) else e`, ~line 10130; the stash is set in
the raise path, ~line 10057). `print(e)` agrees only because `MojoError`'s
own str IS the message.

The doc's original repro diverges harder: `kept.append(e)` then
`kept[0] + "|" + kept[1]` — the interpreter appends the `MojoError` object and
the `+` raises `TypeError: unsupported operand type(s) for +: 'MojoError' and
'MojoString'`; the compiled path appends the message string and prints
`zero|zero`.

## What this is NOT

Not the deleted `CODEGEN_list_element_from_except_binding` bug: that was the
compiled path's element-type tracking at the binding site (fixed and pinned by
`gimple_list_element_from_except_binding` /
`gimple_list_element_annotated_empty_init_callee_filled` in
`test_gimple_runner.py`). This doc is the interpreter/compiled SEMANTICS
divergence for the same syntax, which that fix does not touch.

## Why nothing catches it

`test_interp_oracle.py` (the both-engines oracle) runs its corpus through
`python3 fire.py run` AND the compiled path and requires identical stdout +
exit code — but its only `except ... as e` case (the `Counter`/`reversed`
program, ~line 443) does `print(e)`, the ONE operation where the two bindings
coincide. No corpus program does `len(e)`, `e + <str>`, or appends `e` to a
list.

## Expected / the decision needed

CPython binds the exception INSTANCE (`len(e)` raises there too unless the
type defines `__len__`), so the interpreter matches CPython and the compiled
path is the deviation — but the compiled path's deviation is deliberate and
tested (`len(e) + 100`, `test_caught_exception_prints_its_message`). Picking
an answer is a design call:

1. Keep the compiled path's message-text binding and change the interpreter to
   bind the message (then CPython-divergent programs like `len(e)` keep
   working, and the oracle gains real coverage); or
2. Move the compiled path to instance-binding (CPython-shaped) — then
   `gimple_handler_return_with_finally_repeated_calls` and any stdlib code
   doing `len(e)`/string ops on the binding break, and `e` needs a
   message-exposing API (`str(e)` already agrees).

## Next step

1. Get the decision (above). Either way the fix is one engine's binding site:
   interpreter — `myinterpreter.py` `eval_Try`'s `bound_value` (~10130);
   compiled — the except-handler binding the `_except_as_names` mark feeds
   (`mojo/backend_gimple/emit_stmts.py`, the `was_except_as_char` site ~8076,
   which lowers the name to `(char *) mojo_exc_obj_get ()`).
2. Add oracle cases to `test_interp_oracle.py` that exercise the divergent
   operations (`len(e)`, `e + "|"`, `kept.append(e)` + element read) so the
   engines cannot drift silently again.
3. Pin with the chosen engine's test next to
   `test_caught_exception_prints_its_message` in `test_gimple_runner.py`
   (compiled) / the oracle (both).
## Status (2026-12-10): decision input from ground truth

Re-run on master: the repro still diverges (compiled prints `zero`, `4`;
interpreter prints `zero` then `TypeError: object of type 'MojoError' has no
len()`). No code changed.

New evidence for the decision, from the real Mojo compiler (`tools/mojo`):
the `except ... as e` form does not parse in real Mojo (`expected ':' after
'except'`). With the `except e:` form, real Mojo binds `e` as `Error`, and
`len(e)` is rejected: `Error` does not conform to `Sized` or `SizedRaising`.
So real Mojo matches the interpreter's instance binding, and the compiled
path's message-text binding (`len(e) + 100` in
`gimple_handler_return_with_finally_repeated_calls`) is a deviation from
Mojo, not just from CPython. Option 2 (compiled path binds the `Error`
object, with `str(e)` as the message API) is the Mojo-faithful reading. It
still needs an owner call because it breaks the tests and any stdlib code
that does `len(e)` or string ops on the binding.

Next step once decided: option 2 changes the compiled binding site
(`mojo/backend_gimple/emit_stmts.py`, `was_except_as_char` ~8076). Then add the
oracle cases from Next step 2 and pin with
`test_caught_exception_prints_its_message` (rewritten to the Error-object
behaviour).

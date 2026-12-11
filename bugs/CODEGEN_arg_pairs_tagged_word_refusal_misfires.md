# CODEGEN: the mixed-name refusal fires on `arg_pairs` in `_lower_named_call`, so emit_calls.py does not compile

Found while landing `GIR_selfhost_worklist-part2-part1-part2`. The reference compiler refuses its
own source file `mojo/backend_gimple/emit_calls.py`, which blocks every test that needs the whole
file's emitted C.

## What I ran

    python3 tools/memslot.py --gb 8 --label x -- python3 -c "import gimple_codegen; gimple_codegen.compile_to_gimple(open('mojo/backend_gimple/emit_calls.py').read(), do_imports=False, filename='mojo/backend_gimple/emit_calls.py')"

## What I saw

    RuntimeError: 'arg_pairs': a name bound to a container or pointer value (container value of C type
    'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold
    a value of another C type; no representation holds both; refused

raised from `mojo/backend_gimple/emit_stmts.py` (`_gen_stmt_AssignStmt`, the `_tagged_bind and
_unboxable_ptr and not _box_holding` refusal, added by commit 1c98f49d0 "CODEGEN: name tagged-generator/
container mixed-type refusal").

Bisecting by top-level function (compiling each `def` of emit_calls.py alone): the refusal is raised ONLY by `_lower_named_call` (emit_calls.py:16211). The other
42 functions that mention `arg_pairs` compile.

In `_lower_named_call`, `arg_pairs` is stored from these sites (lines as of 0960086de):

- `arg_pairs = _spread_bound` (16495)
- `arg_pairs = _pre_args` (16498)
- `arg_pairs, arg_kinds = lower_call_arg_pairs(gen, _args)` (16501), a tuple destructure
- `arg_pairs = [('int64_t', '0')] + _wid` (16566)

Every one of these is a Python list at runtime. The refusal reads one of them as a tagged generator word.
The word is probably the result of the `lower_call_arg_pairs` tuple destructure or of `_spread_bound`, but
this is not confirmed.

## What I expected

`_lower_named_call` compiles, as every other function in the file does. None of its `arg_pairs` bindings
holds a generator; `arg_pairs` is a `list` of `(ctype, value)` pairs throughout.

## Why it matters

Any reference-path test that compiles `mojo/backend_gimple/emit_calls.py` whole (the part-2 test, the
part-3 test, the integrator's self-host chain) fails on this refusal before its own assertions run.

## Not reproduced in isolation

Small shapes do not trigger it (tuple-destructure of a list-returning call, then a list concat, then a
list store: all compile). The trigger needs whatever in `_lower_named_call` makes one binding
`_word_bind_tagged` or `_call_tagged`.

## Exact next step

1. Copy `_lower_named_call` (emit_calls.py:16211 to its end) into a scratch module, with the same imports,
   and compile it alone. It reproduces (the bisect shows that).
2. Delete trailing statements until the refusal goes away. The last statement that must stay identifies the
   tagged store. Print `gen._word_bind_tagged(v)` and `gen._call_tagged` for that store.
3. Decide the fix from that reading. If the store is a tuple destructure of a list-returning
   `lower_call_arg_pairs` call, the fix is in how the destructure's element is tagged (`emit_stmts`'s
   `_call_tagged` for tuple unpacking), not in `_lower_named_call`. Do not special-case `arg_pairs`.
4. Quick test: `python3 test_gir_selfhost_worklist_part2_part1_part2.py` (its whole-file compile is the
   reproduction). Plus a small regression next to `test_gimple_generator_runner.py` (the file that covers
   commit 1c98f49d0).

# CODEGEN: `dict.fromkeys`/`frozendict.fromkeys` segfaults on a non-integral float key (compiled path)

Filed 2026-12-29 by the reviewer of `CODEGEN_frozendict_fromkeys_segfault`
(that doc's int-key crash is fixed by dd9bd9133 and the doc deleted with the
fix). Different trigger, same function `_dict_fromkeys_set` in
`runtime/fire_runtime.c`; pre-existing on master and unchanged by dd9bd9133.

## Measured (2026-12-29)

Each program below was generated with `gimple_codegen.compile_to_gimple_with_cpp`
(the shape `test_gimple_runner.compile_mojo_to_gimple_exe` uses) and built
against `runtime/fire_runtime.c` at master and at dd9bd9133. All crash
identically on BOTH (exit 139, SIGSEGV in `_str_hash` with addr = the double's
own bits — e.g. 0x3ff8000000000000 for 1.5 — reached from `_dict_fromkeys_set`);
CPython 3.15.2 accepts all of them:

    dict.fromkeys([1.5], 0)         # CPython: {1.5: 0}
    dict.fromkeys([1, 2.5], 0)      # CPython: {1: 0, 2.5: 0}
    ds = []; ds.append(1.5); ds.append(2.5)
    dict.fromkeys(ds, 0)            # CPython: {1.5: 0, 2.5: 0}
    frozendict.fromkeys([1.5], 0)   # CPython: frozendict({1.5: 0})

Root cause (reading; the fixer should confirm): a float key list carries a
kinds row with 'd' slots, so `_dict_fromkeys_set` takes the
`MOJO_KIND_DOUBLE` branch. An integral-valued float converts to the int-key
path and works (`[2.0]` -> key 2, no crash); a NON-integral double falls
through to the legacy string path — the function's own comment says
"non-integral float key: rare in fromkeys; fall through to string" — which
reads the double's bits as a `char *` and hashes it.

Not a regression from dd9bd9133: every shape above crashes the same way on
master. The int-key fix only changed the `kinds == NULL` case; these lists
carry a row — proof: the branch runtime, which treats a missing row as
all-int, still crashes on all of them via the string path.

What the dict model already does with float keys elsewhere (measured): the
dict LITERAL `{1.5: "a"}` compiles and runs — the key is stored as the string
`'1.5'` (compiled `print(d)` says `{'1.5': 'a'}` where CPython says
`{1.5: 'a'}`, and `d[1.5]` finds it on both). So the runtime does not crash
on float keys in literals; it coerces them. fromkeys is the inconsistent
site: same key type, one path coerces, the other hashes the raw bits.

Secondary observations in the same function (a CPython-comparison test for
the fix will hit these immediately):

- integral float and bool keys are stored as plain ints, so the repr
  diverges: compiled `print(dict.fromkeys([2.0], 0))` says `{2: 0}` where
  CPython says `{2.0: 0}` (lookups `d[2]`/`d[2.0]` work on both); a list
  with `True` appended prints `{1: 0, 2: 0}` vs CPython's `{True: 0, 2: 0}`.
- the int-key fix (dd9bd9133) relies on "a missing kinds row means all-int
  keys" for fromkeys' key list. Every float/double shape measured here
  carried a row, but `_list_slot_kind_in_double_list`'s comment
  (runtime/fire_runtime.c) warns that some construction paths append a
  double to a row-less list without adding a row. Confirm which list shapes
  fromkeys can receive before reusing that assumption beyond int keys.

## Next step

Decide the semantics for a non-integral float key in `_dict_fromkeys_set`
(runtime/fire_runtime.c) and implement: either mirror what the dict-literal
path already does (coerce the key to its string repr — find where the
literal lowering coerces, codegen or runtime, and reuse that spelling), or
raise a clean runtime error naming the limitation. NOT the current
fall-through, which hashes the key's bits as a string pointer. Then add the
four crashing shapes above plus the repr observations as
`test_gimple_matches_cpython` cases in `test_regress_gimple_frozendict.py`
(or a new `test_regress_gimple_dict_fromkeys.py`).

## Test

The four programs under Measured, each generated and built against
`runtime/fire_runtime.c` and run: currently exit 139 on the compiled path
(master and dd9bd9133 alike), exit 0 on CPython. No existing test covers a
float key in fromkeys — `test_regress_gimple_frozendict.py`'s fromkeys cases
are int/string/bytes/None/range/tuple keyed only (verified 2026-12-29 by
grep over test_*.py).
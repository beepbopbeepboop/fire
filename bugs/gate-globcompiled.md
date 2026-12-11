# Gate: globcompiled is red on master

**Job:** `globcompiled`. Filed by the full gate at `98ac35f5d7`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py globcompiled`), then fix the cause.

## Gate ledger

- **Last known working:** `12ce879b62` integrate fix-replan-gate-native-dumpfull
- **First known not working:** `d516000d88` integrate bug-land-mid-gir-type-solver-2
- **Seen red in the full gate at:** `98ac35f5d7` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-98ac35f5.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-globcompiled.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Done when

`python3 test_glob_compiled.py` prints `PASS  glob.py + fnmatch.py compiled and run: 13 lines identical to CPython`. Then remove `disabled=` from the `globcompiled` registration in `tools/suite.py`, and `git rm` this doc in that same commit, followed by `python3 tools/dangling_doc_refs.py --ratchet`.

## Status (2026-12-11)

**Landed: the compile error (commit `12f68ec50`).** The regression was the solver answering a
generator expression `dyn`, which made S3 erasure return `int64_t` from
`_StringGlobber.scandir`. The enclosing function is now undecidable (`mojo/tsolve/summarize.py`,
`_comprehension`). Pinned by `test_tsolve.GeneratorExpressionReturn`: the two genexp-return tests fail
before (`dyn is not None`) and pass after. `test_tsolve.py` 166/166. The `link_inline_module.cpp`
"invalid conversion from 'int64_t' to 'MojoList*'" is gone: the repro now builds.

**Correction to the planning-round repro:** its `yield e + pat` raises `TypeError` under CPython too (`e` is a tuple),
so it has no CPython output to match. Use `bugs/CODEGEN_genexp_returned_by_call_iterates_as_list.md`'s repro (`e[0] + pat`).

**Still red: wrong output, not a compile error.** Measured with `fire.py build` on
`bugs/CODEGEN_genexp_returned_by_call_iterates_as_list.md`'s repro: the program builds and prints
bytes, not `ab-` / `abx-`. Generated C (`compile_to_gimple_with_cpp`):

```
entries = _mj_w(scandir_d719e0(_mj_w(path)));          /* MojoList *, no element type */
for (...) { e = mojo_list_get_str((MojoList *)(entries), i); ...  e[0] ... }   /* e read as char * */
```

Controls, all measured:
- A LOCAL list of tuples, `entries = [(it, it + "!") for it in items]`, then `for e in entries: yield e[0] + pat`: builds, prints `ab-` / `abx-`. Correct.
- The SAME list comprehension returned from a function and iterated by the caller: wrong, same `mojo_list_get_str`.
- The genexp form: wrong, same. The backend materialises a generator expression as a `MojoList` (`emit_exprs.py`,
  `_lower_comprehension`'s "convert to list for simplicity"), so the genexp is not a separate handle defect.

So the defect is **element typing of a `for` over a call's returned list**: the call's result is a bare `MojoList *`,
the loop variable's element is defaulted to `char *`, and a tuple element is then indexed as a string.

**Remaining job (not started; a real codegen piece).** Feed the solver's element type into the `for` loop's
element read. `mojo/tsolve` already answers the callee: `_ret(...)` on the list-comp form gives
`list[tuple[bot, str]]`, and `list[tuple[int, int]]` for int items. The loop's element read is
`emit_loops.py` (the plain-list path near line 2100 picks `mojo_list_get_str` from the element kind; the
tuple-element case needs a read of a boxed tuple and its `[0]`/unpacking). Next step: find where the loop's
`elem` comes from for an iterable that is a call (`emit_loops.py`, `_gen_for_list`'s element-kind decision),
make it take the callee's solver element type when the call is unannotated and decidable, and make a
tuple-typed element read as a tuple. Quick test: `test_glob_compiled.py`-shaped repro (the
`bugs/CODEGEN_genexp_returned_by_call_iterates_as_list.md` repro) must print `ab-` / `abx-`.

Then the Done-when test. This job stays `disabled=` until the Done-when test prints PASS.

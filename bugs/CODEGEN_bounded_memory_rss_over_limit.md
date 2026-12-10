# CODEGEN: two bounded-memory cases exceed their RSS limit (pre-existing)

Found 2026-12-09 while running the full `test_gimple_runner.py` against the
fieldless-struct user-`__repr__` fix (`struct_has_user_repr`).

## Repro

    python3 tools/memslot.py --gb 8 --minutes 60 --label x -- python3 test_gimple_runner.py

Both cases are `test_gimple_bounded_memory(...)` calls inside the top-level
`main()` of `test_gimple_runner.py` (lines ~6439 and ~7643). Full-file output
(the two lines below are the only FAIL lines in a 753-pass run):

    FAIL  gimple_loop_scoped_containers_freed_on_exception_unwind: stdout '15300000\n' (want '15300000\n'), peak RSS 48-51 MB (limit 40)
    FAIL  gimple_char_concat_never_frees_shared_character: stdout '100000\n(x[x{}x]) tokens\nacac\n' (want '100000\n(x[x{}x]) tokens\nacac\n'), peak RSS 155.4 MB (limit 60)

Stdout is correct in both. The failure is RSS only.

These fail identically on a clean checkout of `HEAD` (before the
fieldless-struct repr change), so they are not caused by that change.

## Expected

Each program's peak RSS stays under its `limit_mb` (40 and 60 MB). A leak in a
loop shows up as RSS proportional to the iteration count.

## Where to look

- `test_gimple_bounded_memory` at `test_gimple_runner.py:464`.
- Whether the first case leaks a container on exception unwind (its name says
  so) or the RSS limit is simply too tight for the measured baseline. Check
  the per-iteration growth before deciding which; a slope with the iteration
  count is a leak, a flat ~50 MB offset is a limit that is too small.
- The second case (`char` concat, "never frees shared character") is 155 MB
  against a 60 MB limit, a larger gap that looks like a real leak in string
  concatenation.

## Next step

Both cases were measured as real leaks (scaling with N), so the limits stay. Case B is
fixed (see Status). The next step is case A's plan, steps (a)-(d) in the Status section.

## Status (2026-12-09, round 2): case B FIXED; case A open, with a verified plan

Measured slope, peak RSS of the exact program in each test (`compile_mojo_to_gimple_exe`
+ the `test_gimple_bounded_memory` probe), at half / base / double the iteration count
(round 1; case B re-measured after round 2):

| case | 1/2 N | N | 2N | per-iteration |
|---|---|---|---|---|
| `gimple_loop_scoped_containers_freed_on_exception_unwind` (N=150000) | 28.0 MB | 51.5 MB | 97.0 MB | ~0.3 KB, linear: **a leak** (open) |
| `gimple_char_concat_never_frees_shared_character` (N=100000) | 78.4 MB | 155.4 MB → **12.9 MB** | 309.5 MB | was ~1.5 KB, now flat (fixed) |

Both scaled with N before the fixes, so the limits were never the problem.

### Case B: string accumulator (FIXED, round 2)

Landed as an owned-string-accumulator rule, the one the round-1 plan recommended:

- `ownership_destruct.analyze_str_accumulators` / `_sacc_qualifies`: a string local
  declared by a top-level `var x = <literal>` (or `String(<literal>)`) is an accumulator
  when EVERY mention of `x` in the body is one of: the declaration, `x = x + e` (with `e`
  not mentioning `x`), an operand of a read-only binary operator, `return x`, or an argument
  of `len`/`print`. Any other mention (alias, f-string, method receiver, iteration,
  call argument, nested def, plain reassignment, tuple rebinding) disqualifies the name.
  Counting is `_count_name`'s over-inclusive walk, so an unrecognised use can only disqualify.
- `_count_name` (the shared counter) now also counts a comma-joined binding list
  (`var x, y`), which it previously missed. That was a latent hole, and it is closed for
  every analysis that uses the counter, not only this one.
- Codegen (`emit_stmts.py`, `emit_infra.py`): the declaration copies its literal to the heap
  (`mojo_str_own`, new in `runtime/fire_runtime.c`); each reassignment copies a non-fresh
  new value, then frees the value it replaces after the cat and before the store
  (`str_accumulator_store`). The set is per function (`_reset_scope_state`,
  `begin_function`), reset for lifted closures and struct methods, and saved and restored
  around a lifted closure like `_scoped_free_candidates`.
- Verified: the repro's stdout is unchanged, peak RSS 12.9 MB under `MallocScribble`;
  edge-case programs (alias, f-string, call argument, self-concatenation, `strip()`,
  iteration) print the same text as CPython and generate no free for the disqualified name;
  the positive shapes (`while` loop, early `return`, `==`/`len` reads) free only the
  replaced value and match an independent Python model. Fixtures: `test_ownership_destruct.py`
  `STR_ACC_CASES` (11 cases, all pass); compiled-path regression:
  `gimple_str_accumulator_escapes_are_not_freed` in `test_gimple_runner.py`.

### Case A: exception-object lifetime (OPEN; the plan below was verified against the code)

Every `raise` allocates a fresh exception text block: `mojo_exc_text_new`
(`runtime/fire_runtime.c` ~1030) mallocs a `_MojoExcTextHdr` (magic, type, `args`) followed by
the message bytes, registers the text in `_reg_str`, and the global setters
`mojo_exc_obj_set` / `mojo_exc_msg_set` keep raw pointers to it. A handler's `e` is a plain
copy of `mojo_exc_obj_get()` (`emit_stmts.py` ~7941, `bound` temp). Nothing frees the block,
so each raise leaks one block plus its `args` list.

Round 2 read the code and recorded the hazards a free must handle, so they are not
rediscovered:

1. **Registry**: `_reg_str` is a `_PtrReg` and has `_pr_del` (`fire_runtime.c` ~1630). The
   free must `_pr_del` the text, or a later allocation at the same address is misclassified
   as a registered string.
2. **Raw globals**: `_mojo_exc_obj` and `_mojo_exc_msg` must be NULLed if they alias the
   block, or a later bare re-raise reads freed memory.
3. **Traceback snapshot key**: `_mojo_tb_snapshot` (~815) reuses the snapshot when
   `_mojo_exc_obj == _mojo_tb_key_obj && _mojo_exc_msg == _mojo_tb_key_msg`. A freed address
   reused by a new exception would match a stale key and attach the wrong traceback. The free
   must clear `_mojo_tb_key_obj` / `_mojo_tb_key_msg` when they name the block.
4. **`args`**: the list's elements can be static literals (`Error("boom")` passes its message
   as an element), so freeing the list's strings is unsafe. Plan: free the header and text only
   and leak the `args` list until its element ownership is known. That keeps some of the leak
   but never frees a shared string.
5. **Handler exits**: `return`, `break`, `continue` and the `finally` landing pads all leave
   the handler. Plan: free only on the fall-through exit, which is the one the test exercises.
   The other exits keep today's leak, the safe direction.

Plan, in order:

- (a) `runtime/fire_runtime.c`: `void mojo_exc_free(char *text)`, covering hazards 1-4
  (text and header only). Declare it in `fire_runtime.h`, then regenerate
  `mojo/middle/rt_sigs.py` with `tools/gen_rt_sigs.py`.
- (b) `ownership_destruct.py`: `analyze_exc_bindings(fn)`, using `_sacc_qualifies`'s
  shape: the handler's `e` may only appear as `print(e)` or a read-only operand in its handler
  body, must not be mentioned outside that body, and must not be assigned, returned, stored,
  passed, raised, or read as `str(e)` (which is the identity on a string, so it aliases).
  Wire it through `infra_infer.py` next to `_compute_str_accumulators`.
- (c) `emit_stmts.py` (`_gen_stmt_TryStmt`'s handler binding, ~7941) and the handler
  fall-through in the same function: emit `mojo_exc_free(bound)` only for a candidate `e` and
  only on the fall-through exit.
- (d) Tests, which must exist before (c) is called done: the named bounded case
  (`gimple_loop_scoped_containers_freed_on_exception_unwind`, N=150000, limit 40), a stdout test
  where a handler's `e` is stored (`kept.append(e)`) and read after the loop (must not be freed),
  a bare `raise` inside a later handler after a freed one, and a fixture case in
  `test_ownership_destruct.py` for each shape in (b).

Not done this round: (a)-(d). Nothing in case A is changed in code yet; the traceback partial
from round 1 (`_mojo_tb_snapshot` frees a superseded unexported snapshot, pinned by
`gimple_traceback_frame_survives_later_raises`) stays as it is.

### Done when

Both bounded-memory cases pass at their own limits (40 MB and 60 MB, unchanged):

    python3 tools/memslot.py --gb 8 --label x -- python3 -c "import test_gimple_runner as t; ..."

(the two `test_gimple_bounded_memory` calls at `test_gimple_runner.py` ~6439 and ~7643), and
`gimple_traceback_frame_survives_later_raises` still passes. Then delete this doc in the same
commit as the fix and run `python3 tools/dangling_doc_refs.py --ratchet`.

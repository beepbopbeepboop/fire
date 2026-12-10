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

1. Run each program with the iteration count halved and doubled and record
   peak RSS. If RSS scales with iterations, it is a leak: find the allocation
   that is not released in the loop body (the case's name names the
   suspected path) and fix it in codegen or the runtime.
2. If RSS is flat, the limit is wrong; raise it with a measured baseline and
   a comment, and do not special-case the input.

## Status (2026-12-09): both cases are real leaks; partial fix landed, neither case passes yet

Measured slope, peak RSS of the exact program in each test (`compile_mojo_to_gimple_exe`
+ the `test_gimple_bounded_memory` probe), at half / base / double the iteration count:

| case | 1/2 N | N | 2N | per-iteration |
|---|---|---|---|---|
| `gimple_loop_scoped_containers_freed_on_exception_unwind` (N=150000) | 28.0 MB | 51.5 MB | 97.0 MB | ~0.3 KB, linear: **a leak** |
| `gimple_char_concat_never_frees_shared_character` (N=100000) | 78.4 MB | 155.4 MB | 309.5 MB | ~1.5 KB, linear: **a leak** |

Both scale with N, so the limits are not the problem. Raising them would hide a leak.

### Case A: exception-object lifetime (root cause; NOT fixed)

Every `raise` in the compiled path allocates a fresh exception that nothing frees
(`mojo/backend_gimple/emit_stmts.py` ~7775 and ~8070 build it; `runtime/fire_runtime.c`
`mojo_exc_text_new` ~line 1030):

- a `_MojoExcTextHdr` + text block from `malloc` (`mojo_exc_text_new`), and its
  `mojo_str_register` entry in `_reg_str`;
- the `args` `MojoList` (`mojo_list_new` + `mojo_list_append_str`), owned by the header;
- the `mojo_str_dup_registered` copy of the message.

`mojo_exc_obj_set` / `mojo_exc_msg_set` overwrite the global pointer on the next raise, and
the handler's bound `e` (`emit_stmts.py` ~7930, ~8638) is a plain copy of that pointer, so
nothing knows when the old exception is dead. The test's `boom()` raises once per `scan()`
call (4 consecutive `k` always hit a multiple of 3), so this is one exception per iteration,
which accounts for the measured ~0.3 KB.

**Landed in this round (partial, real):** the traceback frame snapshot leak. `_mojo_tb_snapshot`
(`runtime/fire_runtime.c`) malloc'd a copy of the live frame stack on every new exception and
never freed the previous one. It now frees the superseded snapshot unless `mojo_traceback`
exported a pointer into it (`_mojo_tb_snap_exported`). That leak only exists in modules that
instrument frames (`_frames_mods`, `emit_methods.py`), so it does NOT move case A's RSS
(measured 51.5 -> 50.0 MB; the program does not instrument frames). Pinned by
`gimple_traceback_frame_survives_later_raises` (`test_gimple_runner.py`), which checks a frame
read from `e.__traceback__` stays valid across 1000 later raises. That test passes before and
after the change: it guards against over-freeing, it cannot fail on the leak.

**Decision needed for case A's real fix:** when may the runtime free an exception object?
- (1) Copy-on-bind plus free-on-handler-exit: the handler's `e` becomes an owned copy (header
  and args copied with it), the runtime's exception is freed when the handler exits. Sound
  only if `e` is an owned string local whose escape the ownership analysis can see.
- (2) Ownership analysis on `e` directly (`ownership_destruct.py`, the owned-string-local
  rules): free `e`'s exception at the end of its scope when it does not escape, leave it
  registered when it does. Same args/header handling.
Recommended: (2). It reuses the existing owned-local machinery instead of adding a copy on
every bind. Next step: add an `except ... as e` case to `ownership_destruct.py` (escape =
stored, appended, returned, passed to a non-proven callee), then free through a new
`mojo_exc_free` that releases the header, args list and registry entry together.

### Case B: string accumulator never frees its previous value (root cause; NOT fixed)

Generated C for `rebuild` (from `gimple_codegen.compile_to_gimple_with_cpp` on the test source):

    out = _slit_10000;                      /* static literal "" */
    ...
    ch = mojo_char_at_str_cp(text, i);
    out = mojo_str_cat(out, ch);            /* old `out` never freed */

`_emit_str_cat` (`mojo/backend_gimple/emit_infra.py` ~4404) already has `free_left`/`free_right`,
used only for operands that are provably fresh temporaries (`_is_fresh_operand`,
`emit_exprs.py` ~8643-8725). A reassigned LOCAL is not covered: `out` is initialised to a
static literal (must never be freed), and it escapes through `return out`, so the owned-local
rules (`ownership_destruct.py`) do not treat it as owned. Two parts are needed:
1. `out` must hold only heap values: either copy the literal (`mojo_str_dup`) on bind, or track
   a per-assignment "old value is owned" bit.
2. On reassignment of an owned string local, free the old value before the store (its only
   reference is `out`, proven by the same no-escape analysis), and transfer ownership on
   `return out`.
Next step: a small owned-string-accumulator rule in `ownership_destruct.py` covering
`x = x + <expr>` in a loop body, lowering `mojo_str_cat` with `free_left=True` when `x` is owned.
`CODEGEN_bounded_memory_rss_over_limit`'s named test is the regression for it.

### Done when

Both bounded-memory cases pass at their own limits (40 MB and 60 MB, unchanged):

    python3 tools/memslot.py --gb 8 --label x -- python3 -c "import test_gimple_runner as t; ..."

(the two `test_gimple_bounded_memory` calls at `test_gimple_runner.py` ~6439 and ~7643), and
`gimple_traceback_frame_survives_later_raises` still passes. Then delete this doc in the same
commit as the fix and run `python3 tools/dangling_doc_refs.py --ratchet`.

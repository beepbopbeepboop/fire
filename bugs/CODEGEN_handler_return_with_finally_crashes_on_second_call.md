# CODEGEN: `return` inside an `except` handler with a `finally` crashes on the second call

Found 2026-12-09 while verifying the fall-through `mojo_exc_free` fix for
`CODEGEN_bounded_memory_rss_over_limit` (that change is not the cause: the
crashing shape below emits zero `mojo_exc_free` calls when the handler binding
is stored instead of read-only, and crashes identically).

## Repro

    python3 tools/memslot.py --gb 8 --label x -- python3 -c "..."   # or test_gimple_stdout

    def boom(n: Int) raises:
        if n == 0:
            raise Error("zero")
        raise Error("one")

    def g(n: Int, kept: List[String]) -> Int:
        try:
            boom(n)
        except Error as e:
            kept.append(e)
            return len(e) + 100
        finally:
            print("fin")
        return 7

    def main():
        var kept: List[String] = []
        print(g(1, kept))
        print(g(0, kept))
        print(kept[0] + "|" + kept[1])

Expected stdout: `fin\n103\nfin\n104\none|zero\n`.

Actual: prints `fin\n103\n` (the first call completes correctly), then the
process exits 1 with a crash backtrace (`_gimple_main`) on the second call,
before the second `fin`. A single call to `g` works; the same handler shape
without `finally` works on repeated calls; a bare handler with `finally`
(fall-through, no `return`) works on repeated calls. Only the combination
handler-`return` + `finally` landing pad fails, on re-entry.

## Where to look

- `_emit_except_handler`'s `_hframe` early-return landing pad
  (`mojo/backend_gimple/emit_stmts.py`): the intercepted return jumps to
  `bb_finally`, which runs the finally copy and returns the saved value.
  Compare the exception-stack (`_mojo_exc_top`) and cleanup-stack
  (`_mojo_cleanup_top`) balance on that path against the try-body return
  path in `_gen_stmt_TryStmt`: `mojo_raise`'s uncaught-form printer exits(1)
  when `_mojo_exc_top < 0`, and a second entry through the same setjmp region
  is where an imbalance would surface.
- `mojo_cleanup_cancel_n`'s clamp comment in `runtime/fire_runtime.c`
  records a previous instance of exactly this shape (a cancel imbalance
  scribbling static data) -- check whether the handler landing pad cancels
  a cleanup thunk the fall-through path already consumed.

## Next step

Dump the generated C for the repro (`compile_to_gimple`) and diff the two
paths out of the handler (fall-through vs landing pad) for unbalanced
`mojo_exc_pop` / `mojo_cleanup_cancel_n` / checkpoint saves; the imbalance
is visible statically. Pin with a `test_gimple_stdout` case shaped like the
repro (two calls) in `test_gimple_runner.py` next to the traceback tests.

# CODEGEN_contextlib_aexit_dynamic_await_on_async_generator-part6: `_AsyncGeneratorContextManager.__aexit__`-shaped body compiles and runs end to end

Part 6 of 6 of the split replan of
`bugs/hard/CODEGEN_contextlib_aexit_dynamic_await_on_async_generator.md`.
Depends on parts 1-5; this is the integration part, not new machinery.

## Goal

A class whose `__aexit__` is the contextlib body — `await anext(self.gen)` in
the no-exception branch, `await self.gen.athrow(value)` in the exception
branch, and `await self.gen.aclose()` inside a `finally:` — compiles as an
async method and runs correctly through the compiled `async with` protocol.
The generator is held in the field `self.gen` and its type is not statically
known to the method.

The parent bug's exact refusal must be gone:

```
Unsupported shape(s): __aexit__: only `await asyncio.sleep(<seconds>)` (as a
bare statement), `await asyncio.sock_recv(<fd>)`, or `await <call to another
compiled async function this module already compiled>` is supported in a
compiled async function body (got CallExpr).
```

## Acceptance

Two programs, each compiled **and run**. Their class is the same in both; only
the generator and the driver differ.

```mojo
import asyncio

async def agen_ok():
    yield 1

class AGCM:
    def __init__(self):
        self.gen = agen_ok()
    async def __aenter__(self) -> Int:
        return await anext(self.gen)
    async def __aexit__(self, typ, value, traceback) -> Bool:
        if typ is None:
            try:
                await anext(self.gen)
            except StopAsyncIteration:
                return False
            else:
                try:
                    raise RuntimeError("generator didn't stop")
                finally:
                    await self.gen.aclose()
        else:
            try:
                await self.gen.athrow(value)
            except StopAsyncIteration:
                return False
            finally:
                await self.gen.aclose()
        return True
```

1. generator stops on the second `anext` (`agen_ok`), driver

   ```mojo
   async def drive() -> Int:
       async with AGCM() as v:
           print(v)
       return 0

   def main():
       print(asyncio.run(drive()))
   ```

   prints `1\n0\n` (the `StopAsyncIteration` path returns `False`).

2. generator does not stop (`agen_nostop` yields 1 then 2, and

   ```mojo
   except GeneratorExit:
       print("closed")
       raise
   ```

   around the yields), driver wraps the `async with` in
   `try: ... except RuntimeError: print("caught")`. Prints
   `1\nclosed\ncaught\n0\n`: the `else:`/`raise RuntimeError` path runs, the
   `finally:` `aclose` runs `GeneratorExit` (printing `closed`), and the
   `RuntimeError` still reaches the caller.

The `else:` (non-`None` `typ`) branch is compiled by both programs; this
backend's `async with` lowering calls `__aexit__(mgr, 0, 0, 0)`, so its runtime
behaviour is covered by part 4's own test, not here.

## Done when

`python3 test_codegen_contextlib_aexit_asyncgen.py`

New file `test_codegen_contextlib_aexit_asyncgen.py` (do **not** register it
in `tools/suite.py`): compile both programs with
`gimple_codegen.compile_to_gimple_with_cpp`, build them with the
`_build_async_program` harness from
`test_regress_codegen_async_with_aenter_boxed.py`, run them, and assert
`rc == 0` plus the exact stdout above. Both compiles must succeed — today the
first one fails with the parent refusal. Expected cost about 6-8 s, under 1 GB.

## Notes

- Requires all of: part 1 (stored-handle await), part 2 (`anext`), part 3
  (`aclose`), part 4 (`athrow`), part 5 (`await` in `finally`). Do not start
  before those are on master.
- The compiled `async with` protocol is the one caller that can invoke these
  methods today; awaiting an async method with a receiver
  (`await m.__aexit__(...)`) is a separate unsupported shape and is
  deliberately not used here. `test_regress_codegen_async_with_aenter_boxed.py`
  is the precedent that this protocol works for same-module compiled methods.
- `func(*args, **kwds)` in the real `__init__` is **not** part of this test and
  belongs to `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`.
  `__aenter__`/`__aexit__` dispatch through `async with` belongs to
  `bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md`
  but is used here only as an existing, working driver.
- The original doc's "Verification" program uses
  `class Gen: async def aclose(self): pass` and `self.gen = Gen()`, which is
  not an async generator and cannot satisfy `anext`; this part replaces it
  with a real `async def ... yield` generator, as required for a runtime
  observation. Do not copy the original stub into the test.
- Do not run the full `Lib/contextlib.py` compile as this part's test: that
  module is blocked by the sibling docs above and by unrelated module errors.
  The self-contained class above is the part's whole subject.

## Status (2026-12-08, re-measured): BLOCKED on part 4 only; planning round

No code landed this round. The sole remaining blocker is part 4 (`athrow`),
which is implemented on another worker's unmerged branch. Everything else in
the acceptance `__aexit__` body is proven to compile **and run** end to end;
the earlier bisect below reached two wrong conclusions (see "Corrected"
items). All measurements are compile+run probes via
`_build_async_program` (the harness in this doc's "Done when"), under
`memslot --gb 8`, on current master — not refusal-sniffing.

- **Part 4 (`athrow`) is the only blocker, and it is another lane's work.**
  `git grep -ln athrow master -- '*.py'` is empty and
  `git grep -ln athrow integ -- '*.py'` is empty, but the branch
  `work/bug-codegen-contextlib-aexit-dynamic-awa` carries the part-4
  implementation (`cpp_core.py`/`cpp_async.py`/`exprtypes.py` athrow arms plus
  `test_codegen_dyn_await_athrow.py`). It is claimed by that worktree
  (`control.py claims`), so per the swarm rules this lane must not edit it.
  With the spec's `__aexit__` verbatim, the full program is refused
  (`__aexit__: ... (got CallExpr)` — the `await self.gen.athrow(value)` arm,
  which does not exist yet), and that refusal cascades to
  `drive: async with requires compiled ...`. Nothing else refuses.
- **Both acceptance programs work with `athrow` substituted out.** Replacing
  only the `else`-branch `await self.gen.athrow(value)` with
  `await anext(self.gen)` (a supported shape) in the verbatim class:
  - program 1 (`agen_ok`) compiles and runs, printing `1\n0\n` — the
    `StopAsyncIteration`-returns-`False` path, exactly as specified.
  - program 2 (`agen_nostop`) compiles and runs, printing
    `1\nclosed\ncaught\n0\n` — the `else:`/`raise RuntimeError` path runs, the
    `finally:` `aclose` runs `GeneratorExit` (printing `closed`), and the
    `RuntimeError` still reaches the caller's `except RuntimeError`. Exactly
    as specified.
  So `anext` (part 2), `aclose` (part 3), await-in-`finally` (part 5), and the
  compiled `async with` protocol all compose inside this `__aexit__` shape
  today. `test_codegen_dyn_await_anext.py` and
  `test_codegen_dyn_await_aclose.py` each pass 12/12 on master.
- **Corrected: await-in-`finally` on a field receiver is NOT a blocker.** An
  async method doing `try: raise RuntimeError finally: await self.gen.aclose()`
  compiles and runs (`closed\ncaught\n0`), and both acceptance programs above
  carry `await self.gen.aclose()` inside `finally:` and run. The earlier
  bisect that blamed part 5 measured a whole-function fallback: those probe
  bodies still contained the `athrow` construct (or were read off an empty
  `.cpp`), so the entire `__aexit__` fell back and every construct in it
  looked refused. Do not re-investigate this.
- **Corrected: the refusal is NOT swallowed.** `compile_to_gimple_with_cpp`
  on the verbatim program raises a `RuntimeError` whose message carries both
  reasons — `Unsupported shape(s): __aexit__: ... (got CallExpr)` (the body
  refusal, naming the function and the refused construct class) and
  `drive: async with requires compiled async __aenter__/__aexit__ methods`
  (the cascade). The earlier probe that saw only the generic `async with`
  message was reading one layer of that combined message. (The refusal
  *text* still lists only sleep/sock_recv/compiled-call and omits the
  supported `anext`/`aclose`/stored-handle shapes — `cpp_core.py` ~7564 — a
  cosmetic wart, not part 6's blocker; no test pins the string.)

### Next steps, in order

1. Land part 4 (`athrow`) on master (the other lane's branch above; its gate
   is `test_codegen_dyn_await_athrow.py`). This is the entire remaining
   blocker for the programs in "Acceptance".
2. Once part 4 is on master, write `test_codegen_contextlib_aexit_asyncgen.py`
   exactly as in "Done when" (both programs verbatim from "Acceptance"), run
   it under `memslot --gb 8`, confirm `1\n0\n` and `1\nclosed\ncaught\n0\n`,
   then `git rm` this doc and run
   `python3 tools/dangling_doc_refs.py --ratchet` in the same commit. No code
   change is expected to be needed in this step — the probes above already
   run both programs modulo the one `athrow` await.

## Status (2026-12-08, part6 worker): regression test landed; doc stays open

Landed: `test_codegen_contextlib_aexit_asyncgen.py`, the Acceptance programs
verbatim, using `_build_async_program`. Run under `memslot --gb 8` on this
branch it FAILS for the reason the doc predicts: both programs are refused
with the parent `__aexit__` `(got CallExpr)` refusal plus the
`async with requires compiled` cascade. It is not registered in
`tools/suite.py`.

Blocker finding, measured in a scratch detached worktree of
`work/bug-codegen-contextlib-aexit-dynamic-awa-4` (part 4, unmerged, claimed by
another lane; worktree removed afterwards): part 4 does NOT yet make the
acceptance programs compile. Both fail in g++:

    prog_async.cpp: In function '_mojoasync___aexit___...':
    error: invalid conversion from 'int64_t' to 'char*' [-fpermissive]
      (co_await mojo_agen_athrow((((AGCM *)(intptr_t)(self))->gen),
        (int64_t)0, (value), ((void *)(value))));
    note: initializing argument 3 of 'mojo_agen_athrow(int64_t, int64_t,
      char*, void*)'

The `athrow` lowering passes the exception object `value` in the `char *msg`
slot of `mojo_agen_athrow(word, type_id, msg, obj)`. The `obj` argument is
already there, so the `msg` argument is wrong for a non-string exception
value (the `type_id`/`msg`/`obj` argument mapping in part 4's emitter).
Next step for whoever owns part 4: fix the emitted argument list so `value`
goes in `obj` (and `msg` is the message string, or null), then re-run
`test_codegen_contextlib_aexit_asyncgen.py`. That test is the gate for both
parts.

Remaining for this part, unchanged: once part 4 compiles this shape, confirm
`1\n0\n` and `1\nclosed\ncaught\n0\n`, then `git rm` this doc and run
`python3 tools/dangling_doc_refs.py --ratchet` in the same commit.

## Status (2026-12-08, part6 worker, round 2): root cause found on master; fix verified, not landable on this branch

Part 4 IS on master now (`2bb9f2e56`, "await g.athrow(exc)"; not an ancestor
of this branch, which is 195 commits behind master). The earlier "blocked on
unlanded part 4" statements above are stale. This branch still lacks the
`athrow` lowering, so `test_codegen_contextlib_aexit_asyncgen.py` is red here
(refused as `__aexit__ ... (got CallExpr)`).

Measured on a `git archive master` export with this branch's test file copied
in (run under `memslot --gb 8`): BOTH programs are refused by g++, not by the
codegen:

    prog_async.cpp: error: invalid conversion from 'int64_t' to 'char*'
      (co_await mojo_agen_athrow((((AGCM *)(intptr_t)(self))->gen),
        (int64_t)0, (value), ((void *)(value))));

**Root cause.** In `_cpp_athrow_exc_parts` (`mojo/backend_gimple/cpp_core.py`,
the held-exception-value fallback, ~line 13707) the message slot is built with
the raw expression `gen._cpp_expr(arg)`. For a held exception value `value`
(an untyped `__aexit__` parameter, lowered as `int64_t`) that is a word, not a
`char *`. The message is supposed to be built by the same shared lowering
`_cpp_raise_stmt` uses (`_cpp_exc_msg_cpp`, which already converts an int
through `mojo_str_from_int`, a cstr through unchanged, and so on). The fallback
bypasses it.

**Fix (verified).**

    -    return ("(int64_t)0", _as_ex(gen._cpp_expr(arg)))
    +    return ("(int64_t)0", _cpp_exc_msg_cpp(gen, arg))

Verified on the master export with that one line changed:
- `test_codegen_contextlib_aexit_asyncgen.py`: 6/6 PASS (both programs compile,
  run rc 0, exact stdout `1\n0\n` and `1\nclosed\ncaught\n0\n`), 6.6 s, 0.2 GB.
- `test_codegen_dyn_await_athrow.py`: 18/18 PASS (no regression in the part-4
  suite, including the `held value` case), 15.7 s, 0.2 GB.

**Next step (for whoever lands this).** On a branch that contains
`2bb9f2e56` (i.e. master, or after the integrator merges it), apply the
one-line change above in `mojo/backend_gimple/cpp_core.py`, add nothing else,
run `python3 test_codegen_contextlib_aexit_asyncgen.py` and
`python3 test_codegen_dyn_await_athrow.py` under `tools/memslot.py --gb 8`, then
`git rm` this doc and run `python3 tools/dangling_doc_refs.py --ratchet` in the
same commit. Do not delete the doc on a branch where the named test is still
red.

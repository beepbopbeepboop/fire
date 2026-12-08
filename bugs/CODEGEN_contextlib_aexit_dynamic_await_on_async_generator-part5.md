# CODEGEN_contextlib_aexit_dynamic_await_on_async_generator-part5: `await` inside a `finally:` block in a compiled async function

Part 5 of 6 of the split replan of
`bugs/hard/CODEGEN_contextlib_aexit_dynamic_await_on_async_generator.md`.
Independent of parts 1-4; needed by part 6 because
`_AsyncGeneratorContextManager.__aexit__` ends both branches with

```python
finally:
    await self.gen.aclose()
```

## Goal

An `await` statement inside a `finally:` block of a compiled `async def` is
translated and actually executes: on normal fallthrough, on `return` from the
`try` block, and while an exception unwinds. `finally` cleanup must still run
on every exit path, exactly as the current RAII guard does for await-free
bodies.

## Current behaviour (measured 2026-12-08)

```python
async def f() -> Int:
    try:
        return 1
    finally:
        await asyncio.sleep(0)
```

is refused with:

```
Unsupported shape(s): f: `yield`/`yield from` inside a `finally:` block is
not supported in a generator body.
```

The check (`mojo/backend_gimple/cpp_core.py`, ~13434-13438) is a text scan for
`co_await` in the rendered finally body and rejects it with a message that only
mentions `yield` — misleading, and worth correcting in the same commit.

## Acceptance

One program, compiled **and run**:

```mojo
import asyncio

async def inner() -> Int:
    await asyncio.sleep(0)
    return 5

async def normal() -> Int:
    try:
        return 1
    finally:
        v = await inner()
        print(v)

async def unwinding():
    try:
        raise ValueError("boom")
    finally:
        v = await inner()
        print(v)

async def guard() -> Int:
    try:
        await unwinding()
    except ValueError:
        print("caught")
    return 0

def main():
    print(asyncio.run(normal()))
    asyncio.run(guard())
```

prints exactly `5\n1\n5\ncaught\n`:

- first `5` and `1`: the awaiting finally ran before the `return 1` completed,
  and the return value survived the suspension;
- second `5` and `caught`: the awaiting finally ran while `ValueError`
  unwound, and the exception still reached the caller's handler.

## Done when

`python3 test_codegen_async_await_in_finally.py`

New file `test_codegen_async_await_in_finally.py` (do **not** register it in
`tools/suite.py`): compile/build/run the program with the
`_build_async_program` harness from
`test_regress_codegen_async_with_aenter_boxed.py`, assert `rc == 0` and exact
stdout `5\n1\n5\ncaught\n`. Expected cost about 3-4 s, under 1 GB.

## Implementation notes

- The existing finally lowering is an RAII guard: a `_MojoScopeExit` whose
  destructor runs the translated body (`_cpp_try_stmt`, `cpp_core.py` ~13405-13457,
  `scope_open`/`scope_close` IR). A destructor is not a coroutine, so a
  `co_await` can never live there; the text scan is a consequence of that, not
  an arbitrary restriction.
- Lower an **awaiting** finally by duplicating the translated finally body
  onto every exit path of the `try` block instead of using the guard:
  - normal fallthrough: body, then continue;
  - `return <expr>`: evaluate `<expr>` into a temporary **before** running the
    finally body, run the body, then `co_return <temp>` (this ordering is the
    part that is easy to get wrong, and the test's `return 1` checks it);
  - exception unwind: run the body before the existing catch-and-rethrow (or
    before the handler dispatch), keeping the exception value intact across the
    awaits;
  - `break`/`continue` leaving the `try` block: only if the try is inside a
    loop; if handling them cannot be done cleanly, refuse honestly rather than
    emit a body that runs on only some exits.
- Keep the RAII guard for finally bodies that contain no await — that path is
  proven, is what generators use, and must not regress (`yield`/`yield from`
  inside finally stays refused for the same non-coroutine-destructor reason).
- Do not implement this by making the whole function a hand-rolled state
  machine; this backend deliberately emits straight-line coroutine bodies, and
  duplication is the consistent mechanism already used for `try/else`.
- The duplication must preserve the current refusal for `yield` inside
  `finally`, and must give `await` a message that names `await` when it is
  still refused on a path this part does not cover.

## Out of scope

- `await` inside a `with` statement's cleanup path.
- `yield`/`yield from` inside `finally` (correctly still unsupported).
- Nested functions/lambdas defined in a finally body.

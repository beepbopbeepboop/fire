# CODEGEN: finish gate — Lib/contextlib.py compiles as one module (contextlib exit-wrapper part5-part7)

## Goal

The whole of CPython's `Lib/contextlib.py` compiles through the cpp coroutine
backend with no `cannot compile module` refusal, so the module is not dropped
to the interpreter fallback. This is the original part5 acceptance, and it is
the last part: the shape parts it depends on are
`CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part1` .. `-part6`,
plus the sibling parts `-part2` (builtin `type(x)`) and `-part3` (attribute
assignment target), with part4 (`async def __aenter__` returning a self field)
already landed.

## Measured (2026-12-10)

`compile_to_gimple_with_cpp(src, do_imports=False)` on
`/Users/mrs/net/Python-3.14.6/Lib/contextlib.py` takes about 0.3 s and refuses
with the shape list `__aexit__`, `__aexit__`, `aclose`,
`enter_async_context`. With the sibling parts' walls neutralised in a scratch
copy, the refusal chain is, in order (each one measured):

1. `enter_async_context`: `cls.__aenter__` class-level-attribute redirect
   (part1);
2. `enter_async_context`: `await _enter(cm)` callable-valued local (part2);
3. both `__aexit__`: `every return must carry a value of one consistent
   supported type` for a return naming the handler binding (part4);
4. `AsyncExitStack.__aexit__`: tuple-of-attributes `exc_details = ...`
   (part3);
5. `AsyncExitStack.__aexit__`: `cb(*exc_details)` / `await cb(*exc_details)`
   callable-valued local splat (part2);
6. `_AsyncGeneratorContextManager.__aexit__`: `await self.gen.athrow(value)`
   field-receiver await (part5);
7. `AsyncExitStack.__aexit__`: `_fix_exception_context(...)` nested helper
   (part6);
8. `aclose`: `await self.__aexit__(None, None, None)` — measured to compile
   once the two `__aexit__` bodies do, so it clears as a consequence.

The parent's original concern is not in the list: `_exit_wrapper` and `inner`
are not refused by this module compile.

## Acceptance

Module-level compile of `Lib/contextlib.py` returns cpp output containing
`co_await` with no `cannot compile module` refusal.

## Approach

No new codegen by design: run the module compile and fix whatever it names
that the shape parts did not cover. A named shape that is not a small edit is
filed as its own `-part5-partN` doc (with a reduced-shape test) rather than
being absorbed here, so this part stays an easy finish. The full
`fire.py build` of the module (about 3 minutes, and it pulls in the stdlib
closure) is an integrator run, not this part's done-when.

## Done when

Test: `test_regress_codegen_contextlib_part5_module_compiles.py`

    python3 test_regress_codegen_contextlib_part5_module_compiles.py

exits 0 and prints `PASS  Lib/contextlib.py compiles as one module`. The test
reads the source from `$CONTEXTLIB_SRC`, defaulting to
`/Users/mrs/net/Python-3.14.6/Lib/contextlib.py`; a missing file fails the
test rather than skipping it.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback-part5.md`.
Depends on: `-part5-part1` .. `-part5-part6`, and the sibling `-part2`
(`type(x)` builtin) and `-part3` (attribute assignment target).

## Status (2026-12-10): BLOCKED on unlanded dependencies — planning guide

This round changed no code: the one thing this part can do is finish after
its dependencies land, and none has. Measured on branch
`work/bug-codegen-contextlib-exit-wrapper-capt-9` at master `13829e507`:

- `python3 test_regress_codegen_contextlib_part5_module_compiles.py` exits 1
  with `cannot compile module: function(s) __aexit__, __aexit__, aclose,
  enter_async_context (async function(s), declared \`async def\`) ...`. This is
  the refusal list the Measured section names, unchanged.
- No dependency has landed. `git log master..<branch>` is empty for every
  sibling claim (`-part5-part1` .. `-part5-part6`, worker branches -1 .. -8).
  `CODEGEN_..._part2.md` (builtin `type(x)`) and `CODEGEN_..._part3.md`
  (attribute assignment target) are **unclaimed** by anyone (`control.py claims`
  lists only the `-part5-partN` docs). Their red tests fail on master:
  `test_regress_codegen_contextlib_part2_type_builtin.py` and
  `test_regress_codegen_contextlib_part3_attr_assign.py`, each `0 passed, 1 failed`.
- `test_regress_codegen_contextlib_part4_aenter_field_return.py` passes (part4 is
  landed).

Note: the test's exit code is its own (`sys.exit(0 if run_all() else 1)`);
piping it through `tail` hides that. Run it unpiped or check `PIPESTATUS`.

### Map: refusal item -> the doc that owns it

| Measured item (this doc) | Owning doc | Claim state |
|---|---|---|
| 1. `cls.__aenter__` class-level redirect (enter_async_context) | `-part5-part1` | claimed (worker -1) |
| 2. `await _enter(cm)` callable-valued local (enter_async_context) | `-part5-part2` | claimed (worker -2) |
| 3. `return` naming except-binding, both `__aexit__` | `-part5-part4` | claimed (worker -6) |
| 4. tuple-of-attributes `exc_details = ...` (AsyncExitStack.__aexit__) | `-part5-part3` | claimed (worker -5) |
| 5. `cb(*exc_details)` callable-valued local splat | `-part5-part2` | claimed (worker -2) |
| 6. `await self.gen.athrow(value)` field-receiver await | `-part5-part5` | claimed (worker -7) |
| 7. `_fix_exception_context(...)` nested helper | `-part5-part6` | claimed (worker -8) |
| 8. `aclose` `await self.__aexit__(...)` | clears once 3 and 4-7 land | none |
| sibling: builtin `type(x)` in coroutine body | `CODEGEN_..._part2.md` | **unclaimed, unlanded** |
| sibling: attribute assignment target | `CODEGEN_..._part3.md` | **unclaimed, unlanded** |
| `classmethod` `cls` local (part5-part1 shape) | `-part5-part1` | claimed |

The refusal is reported per function, so the test cannot say which wall inside
`__aexit__` is the `type()` or attribute-assignment wall; the sibling red tests
are the evidence those walls are live.

### What unblocks this part

1. Land `-part2` (`type(x)`) and `-part3` (attribute assignment). Nobody holds
   them. They are not this part's to fix from here: they are separate docs with
   their own tests, and the controller has to assign them. **Decision needed:**
   assign `-part2` and `-part3` to a lane (recommended: yes, before this part is
   re-run), or have this lane take them as its own claims. Under either answer,
   this lane's next step is unchanged.
2. Land `-part5-part1` .. `-part5-part6` (claimed; in flight).
3. Re-run the named test once all of 1 and 2 are on master:
   `python3 test_regress_codegen_contextlib_part5_module_compiles.py`.
   - If it exits 0 and prints `PASS  Lib/contextlib.py compiles as one module`:
     this part's done-when is met. `git rm` this doc, then
     `python3 tools/dangling_doc_refs.py --ratchet`, and commit both together
     (the `-part5` parent doc's SPLIT line is the only other reference to update).
   - If it still refuses: the new function list is the work. Each named shape
     that is not a small edit gets its own `-part5-partN` doc with a reduced-shape
     red test (per the Approach section). Do not absorb it here.

### Verification for the next round

Quick tests only, as the Approach section says: the named test above, plus
`test_regress_codegen_contextlib_part4_aenter_field_return.py` to confirm the
landed part4 shape still passes. The `fire.py build` of the module is an
integrator run, not this part's done-when.

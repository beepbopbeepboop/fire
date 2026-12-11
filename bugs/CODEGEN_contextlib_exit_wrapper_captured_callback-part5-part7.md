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
Depends on: `-part5-part1` .. `-part5-part6`, plus the two siblings — the
builtin `type(x)` shape and the attribute assignment target — which the
second round below fixed (their docs are deleted with their named tests).

## Status (2026-12-11, fourth round): aclose landed; module now refuses at `inner` (one named wall)

Landed on this branch:

- **`aclose` wall** (the `await self.<method>(...)` receiver wall; its doc was deleted in this commit):
  the await arm's receiver typing did not pass the owning struct, so a bare
  `self` typed None and `await self.__aexit__(...)` fell to an ambiguous
  unqualified lookup (two classes define `__aexit__`). Fixed in
  `cpp_core.py`'s method-await arm (`self_struct_ctype` from
  `_cpp_gen_self_struct`). Test: `test_regress_codegen_contextlib_aclose_self_await.py`
  (4/4; fails before). Note: the doc named `_AsyncGeneratorContextManager` as
  the owner; the `aclose` at contextlib line 703 is `AsyncExitStack.aclose`.
- **`async with` untyped manager** (new doc
  `bugs/CODEGEN_async_with_manager_exit_dispatch_by_dict_order.md`): the
  `async with` lowering picked `__aenter__`/`__aexit__` by dict order when the
  manager's type was unknown, which compiled `inner` to a silently wrong exit
  (`AbstractAsyncContextManager.__aexit__`). The `aclose` fix exposed it. Now it
  is refused (same unique-or-refuse rule as an untyped receiver). Test:
  `test_regress_codegen_async_with_untyped_manager_refuses.py` (fails before).

Measured in the integration-equivalent tree (master + this branch's patch):
`test_regress_codegen_contextlib_part5_module_compiles.py` now FAILS with a
single named wall: `inner` — `async with self._recreate_cm():` on an untyped
manager. That is the remaining done-when blocker for THIS parent. It is the
new doc's job (true dispatch by runtime class), not a reason to weaken this
test. `test_gimple_async_runner.py` 40/40 in the worktree.

Done-when is NOT met. This doc stays open.

## Status (2026-12-11, third round): sys.exception() landed; one wall left

The `sys.exception()` wall is lowered (commit 7b812c422; its doc was deleted with that fix).
Measured in the integration tree (master + branch commits + that patch), the module compile
now refuses only `aclose`: `await self.__aexit__(None, None, None)`, a method-await whose
receiver resolution misses. Filed as the `aclose` self-method-await wall (since fixed, see the fourth-round Status above).
This branch's own commit `94e3be295` is NOT on master yet; the module test needs it plus master.
Done-when is still open until that doc lands.

## Status (2026-12-10, second round): three walls landed; one named wall left

This round landed, on top of the earlier planning commit:

- **`-part2`** (builtin `type(x)` in a compiled coroutine body): the
  coroutine call arm now lowers the one-argument `type(x)` exactly as the
  ordinary GIMPLE path does (`mojo_type_of` when run-time classes exist, else
  `mojo_read_type_tag_safe`), yielding the class word `cls.__aenter__` reads.
  `test_regress_codegen_contextlib_part2_type_builtin.py` passes; the doc is
  deleted.
- **`-part3`** (attribute assignment target): the coroutine AssignStmt
  lowering gained the `obj.attr = val` arm the ordinary path already had, via
  a NEW runtime entry `mojo_setattr_any` — the write twin of the existing
  `mojo_getattr_any` read. Every module registers its own
  `_mojo_try_setattr` tag table (the existing `_mojo_dispatch_setattr` switch
  split into that `try` half and the in-unit void wrapper, so the ordinary
  path's emission is unchanged); the runtime asks them in turn, then falls
  back to `mojo_setattr`'s per-object table. Bare `mojo_setattr` is NOT
  enough: it compiles cleanly and prints the STALE field value (measured `1`
  where CPython prints `42`) — the strengthened named test
  `test_regress_codegen_contextlib_part3_attr_assign.py` now catches that
  with a build-and-RUN check. Doc deleted.
- **Field-receiver list methods and their tuple-unpack** (no doc existed; a
  separate bug found behind this gate): `self.<list>.pop()`/`.extend(...)`
  emitted invalid C++ (`->cbs.pop()`), and `is_sync, cb =
  self._exit_callbacks.pop()` was classed an unresolved call, binding every
  target to a literal 0. Now `pop`/`extend` on a list-typed member receiver
  lower through the runtime list helpers, the tuple-unpack reads the popped
  row's real slots, and the unpacked words are recorded as unknown-kind
  objects so `cb(*exc_details)` is a dynamic call. New test
  `test_regress_coroutine_field_list_pop.py` (compile + build/RUN vs CPython).

Re-measured after those three, in a scratch tree of **current master**
(`git archive 90778e011` + `git apply` of this branch's patch — the branch's
own base `13829e507` predates the landed siblings part1/part3(tuple)/part4/
part6/part5-part2, so this module test cannot run inside the branch itself):

    enter_async_context:  compiles
    _AsyncGeneratorContextManager.__aexit__:  compiles
    AsyncExitStack.__aexit__:  a call to unresolved callee
                              '_fix_exception_context(...)' ...
    aclose:  only `await ...` (got CallExpr)   [consequence of the above]

### The one named wall left

`AsyncExitStack.__aexit__` does `frame_exc = sys.exception()` and a nested
sync helper `_fix_exception_context(new_exc, old_exc)` captures `frame_exc`.
`sys.exception()` has no lowering in any compiled path; the coroutine body's
generic member-call fallback emits `(int64_t)0.exception()` (invalid C++), and
the untyped result is what makes the capturing helper unregisterable. Both
halves are measured, with the capture-typing proof, in
the `sys.exception()` invalid-C++ doc (deleted with its fix, commit 7b812c422) — which also carries
the exact next step (model `sys.exception()` as the current handler's word,
`None`/0 outside a handler, and type the target `int64_t`).

### Verification for the next round

Land the `sys.exception()` doc, then run
`test_regress_codegen_contextlib_part5_module_compiles.py`; when it prints
`PASS`, `git rm` this doc and run
`python3 tools/dangling_doc_refs.py --ratchet` in the same commit. Everything
below the wall is already on master. Checks run in this round:
`test_gimple_async_runner.py` 40/40, `test_codegen_contextlib_aexit_asyncgen.py`
6/6, `test_regress_codegen_contextlib_async_decorator_shape.py`,
`..._part4_aenter_field_return.py`, `..._part2_type_builtin.py`,
`..._part3_attr_assign.py` (2/2 incl. the run check), and
`test_regress_coroutine_field_list_pop.py` (2/2).

## Status (2026-12-10, first round): BLOCKED on unlanded dependencies — planning guide

*(Historical, superseded by the second-round section above: the siblings were
landed/fixed and the two remaining walls are now the `sys.exception()` one
named above and nothing else.)*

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
| sibling: builtin `type(x)` in coroutine body | the part2 doc (deleted) | **fixed in the second round above** |
| sibling: attribute assignment target | the part3 doc (deleted) | **fixed in the second round above** |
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

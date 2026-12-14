# CODEGEN: the negative nested-generator `yield from` refusal text moved; the pin is stale

**Test:** `test_nested_generator_yield_from_in_coroutine.py`
(`test_negative_unclaimed_nested_generator_shapes_stay_refused`, all three
negative shapes). **Job:** `reg-nested-generator-yield-from-in-coroutine`, in
the `regressions` bucket.

The job is RED on current master. It is not in `check` or `gate`
(`tools/suite.py --dry-run check` and `--dry-run gate` list neither the job nor
the `regressions` bucket), so the gate has not seen it; it only runs under
`python3 tools/suite.py regressions`.

## Reproduce

Measured on `62ae1ba77`:

    python3 tools/memslot.py --gb 8 --label nested-gen-refusal -- \
        python3 test_nested_generator_yield_from_in_coroutine.py

Result: 5 cases PASS (`pins`, `minimal`, `main-shape`, `main-trailer`,
`tagged`), the negative case FAILS at `negative-rebound`; the test stops there,
so the other two shapes were probed directly and fail the same way:

    FAIL  negative-rebound
    FAIL  negative-nonlocal
    FAIL  negative-kwarg
    # each: refusal missing expected text
    # "a call to unresolved callee 'section(...)' is not supported in a
    #  compiled generator/coroutine body".

Peak 1.0 GB, 3 min cold (the imported `driver` builds the stdlib dylib first;
warm it is sub-second).

## What it reports instead

All three shapes are rejected (so nothing compiles wrong), but the
unresolved-callee sentence is absent. The refusal is:

    Unsupported shape(s): fmt: 'section(...)': the consumed generator is not
    registered yet in this pass (it is defined later in the module, or it is
    not a generator this codegen supports); section: is a nested generator
    that reads enclosing-scope variable(s) items; the coroutine path has no
    capture model for a generator defined inside another function (threading
    the enclosing variables into the generator frame is the remaining work).

The second sentence (`_NEGATIVE_NO_CAPTURE`) is still present; only the first
(`_NEGATIVE_UNRESOLVED`) is missing.

## Root cause

The pin was added 2026-11-13 (`019723a8b`) against the message the fall-through
in `cpp_core._cpp_yield_from` produced. `ffa97f81c` (2026-12-02, "c-analyzer
compiles and links") added, in `_cpx_call_ident`:

    if fname in gen._all_generator_names:
        raise _UnsupportedGeneratorShape(
            f"'{fname}(...)': the consumed generator is not registered yet in
             this pass (it is defined later in the module, or it is not a
             generator this codegen supports)")

`section` is in `_all_generator_names` for all three negative shapes, so the
call now takes that raise instead of reaching the generic unresolved-callee
branch, and the module-level aggregation prefixes it with `fmt:`. The new
branch's own comment says "a generator that is unclaimed for a real shape
reason keeps the same honest refusal", but for these shapes it does not keep
it: the caller no longer sees the unresolved-callee sentence. The commit did
not update the negative pin.

## Decision needed, then the fix

Which sentence is the contract for these unclaimed-for-shape-reason cases?

1. **The new message is the contract** (favoured: it names the real reason, and
   the no-capture sentence is still beside it). Update `_NEGATIVE_UNRESOLVED`
   in the test to the new text and adjust the module docstring's part-3
   wording; the positive cases already pass. This is a one-file test change.
2. **The old unresolved-callee sentence is the contract.** Then the branch
   above must distinguish "defined later" from "unclaimed for a shape reason"
   and only refuse the former with the new text, falling through to the
   ordinary collection path (which produces the unresolved-callee sentence) for
   the latter. Note the fall-through must still refuse the module, so the
   shape analysis has to keep reporting it.

Either way the file's docstring (lines 8-18) and `_NEGATIVE_UNRESOLVED` must
agree with the code; re-run the command above and require 6/6.

## Coverage note

This job is a regression pin for a landed c-analyzer fix (`ab8b66adb`) and is
un-gated. If the decision is (1), also decide whether `regressions` belongs in
`check`, or whether this pin should move beside the generator tests that do run
in a gate bucket; a red no gate reports is a coverage hole, not a known
failure.

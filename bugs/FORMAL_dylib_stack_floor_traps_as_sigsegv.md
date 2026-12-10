# FORMAL dylib: a dylib export past its stack budget takes SIGSEGV, not the floor guard's exit 2

Row 3 of the former `formal-dylib` cluster (2026-12-09). Not yet investigated.

## What was run

```
python3 tools/memslot.py --gb 8 --label final-dylib -- python3 test_formal_dylib.py
```

## What was seen

```
FAIL  a dylib export traps at its stack floor, not a signal
      [arm64] deep(240) past the stack budget should exit 2 (the floor trap), got -11 (signal 11)
```

Test: `test_formal_dylib.py::test_a_dylib_export_traps_at_its_stack_floor`.

## Expected

The runtime's stack-floor guard fires and the process exits 2. The export must not
overrun the guard page first.

## Exact next step

1. Run the probe under lldb (the tree's recorded method: `tools/gdbtool`, lldb on arm64
   macOS) and find the faulting instruction and whether it is in the guard's check
   (`runtime/fire_runtime.c`, stack-floor code) or in the generated export prologue.
2. Decide: the guard's margin is too small for a dylib-loaded frame (fix the margin /
   check order in the runtime), or the emitter lays out the frame before the check
   (fix the prologue order). Do not pin `expect=` for this row.
3. Quick test: the existing `test_a_dylib_export_traps_at_its_stack_floor` row, run via
   `python3 .tmp/run_row.py` style single-test driver (see the link-row fix for the
   pattern: import `test_formal_dylib` and call the one test function with a tmpdir).

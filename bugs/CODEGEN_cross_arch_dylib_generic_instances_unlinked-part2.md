# CODEGEN: the dylib's target arch never reaches the elaborator's instantiate calls (cross-arch dylib part2)

## Goal

Thread the target architecture from `build_stdlib_dylib.build(..., arch=...)` through the per-module compile into the elaborator, so the `monomorphize.instantiate` calls it makes receive the arch. Part1 must already have added the `arch` argument to `instantiate`.

## Approach

The elaborator is built with `self.gcc` only (`elaborate.py:4066`), and the two `mm.instantiate(...)` calls are at `elaborate.py:4150` and `elaborate.py:4228`. The module compile in `build_stdlib_dylib.py` (the per-module worker whose result row carries `inst_objs`, read at about line 2070) builds that elaborator without knowing the arch.

1. Add `arch: str = None` to the elaborator constructor (`elaborate.py:4066`), store it on the instance, and pass `arch=self.arch` at both `mm.instantiate` calls.
2. Find the code that constructs the elaborator/GimpleGen for a module and give it the arch. Its caller chain is `build_stdlib_dylib.build` → the module-compile worker → `gimple_codegen`. Thread `arch` as a keyword with default `None`, so `compile_stdlib.py` and every other caller keep their current behaviour.
3. Do NOT change the `_inst_ok` gate in `build()` in this part. Only plumbing.

## Acceptance

- A module compiled with `arch='x86_64'` on a Darwin host calls `monomorphize.instantiate` with `arch='x86_64'` at every elaboration site.
- A module compiled with no arch calls it with `arch=None`, as before.
- No output C changes for the host path (the arch is None or the host arch, so the flags are unchanged).

## Done when

A new test file `test_elaborate_arch_plumb.py` (written by this part), run with:

    python3 test_elaborate_arch_plumb.py

It monkeypatches `monomorphize.instantiate` to record its keyword arguments, elaborates one small generic-call fixture (a generic function called with a concrete type) through the elaborator with `arch='x86_64'`, and asserts the recorded call carries `arch='x86_64'`. A second case with no arch asserts `arch` is `None`. It must not run a full dylib build.

# CODEGEN: monomorphize.instantiate ignores the target arch (cross-arch dylib part1)

## Goal

`monomorphize.instantiate` compiles every elaborated generic instance for the host toolchain only: its `gcc -fgimple` / `gcc -c` calls use `_OBJ_FLAGS` with no target flag, and its CAS key does not depend on an architecture. Give `instantiate` an `arch` argument, fold that architecture into the instantiation key, and pass the arch flags to the object compile. Nothing calls it with `arch` yet (part2 does that), so the default must keep today's host behaviour byte for byte.

## Approach

- Add `arch: str = None` to `monomorphize.instantiate` (after `generic_struct_paths`).
- When `arch` is not the host arch, the flags tuple becomes `_OBJ_FLAGS + ('-arch', arch)` (use `build_stdlib_dylib.arch_flags`'s rule, or move that helper to a shared module so `monomorphize` does not import `build_stdlib_dylib`; check for an import cycle first). Pass that tuple both to `cas.instantiation_key(...)` and to every `gcc`/`g++` compile in `instantiate` (the object build near `monomorphize.py:1721` and the companion `.cpp.o` build).
- For `arch=None` or the host arch, the flags tuple must equal `_OBJ_FLAGS` exactly, so every existing key stays unchanged and no cache is invalidated. Do not add a new key tag for the host case.
- Do not change `cas.instantiation_key` itself; passing the arch-bearing flags tuple already distinguishes the keys.

## Acceptance

- `instantiate(..., arch='x86_64')` on a Darwin host produces a different `inst/<hash>` key from `instantiate(...)` with no arch, and the same key as the no-arch call when `arch` is the host arch.
- The gcc argv used for the object compile contains `-arch x86_64` when `arch` is foreign, and does not when it is not.
- Calls with no `arch` argument are unchanged (same key, same argv).

## Done when

A new test file `test_monomorph_arch_key.py` (written by this part), run with:

    python3 test_monomorph_arch_key.py

It makes no compile calls. It monkeypatches `subprocess.run` inside `monomorphize` to record argv, asserts the three acceptance points above, and asserts the host-arch and no-arch keys are equal.

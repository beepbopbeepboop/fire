SPLIT: (its part1 landed and its doc left the queue with the fix: `0c2181b70` links generic-instance objects for every arch, on `a9334fe05`'s clang-compatible emitted C, and `26427f0be` + `b179b19c0`'s measured clang-fallback seam makes case 2c PASS end-to-end on a Darwin host)

# CODEGEN: build() drops generic-instance objects for a cross-arch dylib (cross-arch dylib part3)

## Goal

Remove the host-only gate in `build_stdlib_dylib.build()` so that the generic-instance objects are linked into a dylib for every architecture, and delete the "generic-instance objects not linked" message. Parts 1 and 2 must have landed, so the objects are built for the target arch.

## Acceptance

- `build_stdlib_dylib.build(modules, out, arch=<the other Darwin arch>)` links the instance objects. `nm -gU <out>` lists the mangled instance symbol (e.g. `polynomial_evaluate_...`) as defined, and `nm -u <out>` does not list it.
- The "generic-instance objects not linked" line is no longer printed for any arch.
- The host-arch path is unchanged: same objects, same link line.

## Approach

- In `build()` (`build_stdlib_dylib.py` near lines 2079-2146), remove `_inst_ok` and `_inst_cross`, and the branch that skips `_inst_objs` for a foreign arch. Keep the clash-localize logic, which is arch-neutral.
- `_defined_symbols_by_object` currently runs `nm` on the instance objects. Confirm it uses the target-arch `nm` (or the host `nm` can read the foreign object). On Darwin, `nm` reads universal and single-arch Mach-O objects for any arch; verify before relying on it.
- Keep the message that reports objects left off the link because a symbol could not be localized (`_inst_dropped`). That is a real, different condition.

## Done when

Add case 2c to `test_dylib_generic_instances.py`: the two-module fixture from case 2b, built with `arch` set to the other Darwin arch (`arm64` if the host is `x86_64`, and the reverse), checking `nm -gU` defines the mangled instance and `nm -u` does not list it. Run with:

    python3 test_dylib_generic_instances.py

Skip case 2c with an explicit message (not a silent pass) when the host is not Darwin or the foreign-arch toolchain is missing, and say so in the test output.

## Status (2026-12-10, planning round)

Blocked on parts 1 and 2, which have NOT landed. Checked on `c6fc9eeeb`:

- `monomorphize.instantiate` (`monomorphize.py:1366-1371`) has no `arch` parameter.
- `elaborate.py` has no `arch` anywhere, so both `mm.instantiate` call sites pass none.
- `test_monomorph_arch_key.py` and `test_elaborate_arch_plumb.py` do not exist.
- The part1 and part2 worktrees (`work-9379`, `work-9380`) are still at `c6fc9eeeb`, so no commits have landed on their branches.

Why this part must wait: today every instance object is compiled for the HOST toolchain (`monomorphize.py`'s `_OBJ_FLAGS` has no `-arch`). Deleting the `_inst_cross` gate now would feed host-arch Mach-O objects into a foreign-arch link, which fails the whole dylib link. That is a regression from the current clean "not linked" fallback. Do not remove the gate until part1 and part2 are merged.

Measured while planning:

- `nm -g -A -m` reads single-arch Mach-O objects of the OTHER arch on this Darwin host. Probe: `clang -arch arm64` and `clang -arch x86_64` each compiled a one-function object, and `nm -g -A -m` printed `external _f_inst` for both. So `_defined_symbols_by_object` needs no change; the `nm` question in the Approach is settled.
- The host here is `x86_64` (`uname -m`), so case 2c uses `arm64` as the foreign arch.

Implementation plan once parts 1 and 2 are on master:

1. `build_stdlib_dylib.py` `build()` (~lines 2074-2146): delete `_inst_ok` and `_inst_cross`. Compute `_inst_defs = _defined_symbols_by_object(_inst_objs)` unconditionally when `_inst_objs` is non-empty. Change the clash loop's `if _inst_ok:` guard to nothing, so the loop always runs. Delete the `if _inst_cross:` print block (~2143-2146). Keep the `_inst_dropped` message exactly as is.
2. Host path: the objects, the clash logic and the link line are unchanged, because `_inst_ok` was already True there.
3. Test, `test_dylib_generic_instances.py` case 2c: reuse the two-module fixture from case 2b. Call `B.build(modules, out, arch=foreign)` where `foreign` is `arm64` if `B.normalize_arch(None) == 'x86_64'`, else `x86_64`. Assert `nm -gU out` defines the mangled instance and `nm -u out` does not list it. Skip with an explicit `SKIP case 2c: ...` line (not a silent pass) if `platform.system() != 'Darwin'` or the foreign `clang -arch` probe fails.
4. Quick test: `python3 test_dylib_generic_instances.py` under `python3 tools/memslot.py --gb 8 --label x --`. This is the only heavy job; it compiles two small modules, so it is well under the 8 GB ceiling.

Ordering: part1 and part2 land first, then this part, which is then a three-line deletion plus case 2c.

## Status update (2026-12-10, worker re-check on `master` 0b5dfae2f)

- Part1 HAS landed on master: `aaf302e3e` (`monomorphize.instantiate` takes `arch`, `_target_extra_flags`), with `test_monomorph_arch_key.py`.
- Part2 has NOT landed on master. Its plumbing exists only as commit `25f574c6f` ("thread the dylib target arch into every generic instantiation"), which is on the part2 lane's branch (`work/bug-codegen-cross-arch-dylib-generic-ins-2`), not an ancestor of master. Master's `elaborate.py` still has no `arch`, and `test_elaborate_arch_plumb.py` is absent.
- This part's worktree branch (`-3`) is 34 commits behind master, so the part1 code is not visible in it.
- Part3 therefore stays blocked on part2 landing. Its three-line gate deletion and case 2c must not be done before part2 is on master, for the reason above. The controller should land part2 (`25f574c6f`) first, then rerun this part.

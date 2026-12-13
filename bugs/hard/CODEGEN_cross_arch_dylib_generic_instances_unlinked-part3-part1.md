SPLIT: CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1-part1, CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1-part2
SPLIT: (both halves landed and their docs left the queue with their fixes)
(part 1, the emitted-C clang compatibility that part 2 builds on, landed
as `a9334fe05`; part 2 landed as `26427f0be` + `b179b19c0`: the measured
clang-fallback seam (`build_stdlib_dylib._module_toolchain_for`) that makes a
foreign-arch dylib build define its generic-instance objects end-to-end —
case 2c PASSes, not SKIPs, on a Darwin host.)

# CODEGEN: remove the host-only gate on generic-instance objects in build_stdlib_dylib (cross-arch dylib part3, part1)

## Goal

Stop `build_stdlib_dylib.build()` from dropping generic-instance objects when the dylib targets a foreign Darwin arch. Delete the host-only gate (`_inst_ok`, `_inst_cross`) and the "generic-instance objects not linked" message, so the instance objects are linked for every arch. The clash-localize logic and the `_inst_dropped` message stay as they are.

This is the last piece of the cross-arch dylib generic-instance work (`0c2181b70` removed the host-only gate). Its prerequisites have landed:

- part1: `aaf302e3e` (`monomorphize.instantiate` takes `arch`, `_target_extra_flags`).
- part2: `25f574c6f` (threads the target arch through `elaborate.py`; `Elaborator.__init__` takes `arch`, and both `mm.instantiate` call sites pass `arch=self.arch`). It is an ancestor of master.

The part3 doc's Status section, which says part2 has not landed, is out of date. Read it as history only.

## Acceptance

- `build_stdlib_dylib.build(modules, out, arch=<the other Darwin arch>)` links the instance objects. `nm -gU <out>` lists the mangled instance symbol (for example `polynomial_evaluate_...`) as defined, and `nm -u <out>` does not list it.
- The "generic-instance objects not linked" line is no longer printed for any arch. `grep -n "not linked" build_stdlib_dylib.py` finds nothing.
- The host-arch path is unchanged: same objects, same clash handling, same link line.

## Approach

- In `build()` (`build_stdlib_dylib.py`, around lines 2140-2212):
  - Delete `_inst_ok` and `_inst_cross`.
  - Compute `_inst_defs = _defined_symbols_by_object(_inst_objs) if _inst_objs else {}` unconditionally.
  - Remove the `if _inst_ok:` guard around the `for _io in inst_objs:` loop, so the loop always runs.
  - Delete the `if _inst_cross:` print block.
  - Keep the `_inst_dropped` message exactly as it is. It reports a different condition: an object left off the link because a symbol could not be localized.
- Update the comment block above `_inst_objs` (around lines 2124-2133). It says these objects "are compiled by `monomorphize` for the HOST toolchain, so a cross-architecture dylib must not link them". That is no longer true, so rewrite it to say the objects are built for the dylib's target arch.
- `_defined_symbols_by_object` needs no change. A probe on this host showed `nm -g -A -m` reads single-arch Mach-O objects of either arch: `clang -arch arm64` and `clang -arch x86_64` each produced an object, and `nm` listed `external _f_inst` for both.

## Done when

Add case 2c to `test_dylib_generic_instances.py`. It reuses the two-module fixture from case 2b, built with `arch` set to the other Darwin arch: `foreign = 'x86_64' if B.normalize_arch(None) == 'arm64' else 'arm64'`. It asserts:

- `nm -gU <out>` defines the mangled instance symbol;
- `nm -u <out>` does not list it.

Skip case 2c with an explicit `SKIP case 2c: ...` line, not a silent pass, when `platform.system() != 'Darwin'` or the foreign-arch `clang -arch` probe fails. The test output must say which.

The quick test is:

    python3 tools/memslot.py --gb 8 --label dylib-2c -- python3 test_dylib_generic_instances.py

It compiles two small modules, so it stays under the 8 GB ceiling. Cases 1 through 5 must still pass. Case 2b covers the host path.

## Notes

- Do not run the stdlib compile or the full gate for this change. The integrator runs those.
- If the case-2c link fails, do not re-add the gate. Find out which objects are host-built, using `nm -g -A -m` on each instance object, and report that as the next step.

## Status (2026-12-11)

Landed (code, not yet proven for a foreign arch on this host):

- `build_stdlib_dylib.build()`: the host-only gate (`_inst_ok`, `_inst_cross`) and
  the "generic-instance objects not linked" message are deleted. The instance-object
  loop always runs; `_inst_dropped` is unchanged; the host path is unchanged
  (test cases 1-5 and 2b pass).
- `test_dylib_generic_instances.py`: case 2c added (foreign-arch link of the 2b
  fixture, asserts `nm -gU` defines the instance and `nm -u` does not list it).

Not yet done / why this is not closed:

- Case 2c SKIPS on this host: `gimple_driver_for('x86_64')` refuses, because
  `/opt/local/bin/gcc-mp-15` emits an arm64 object for `-arch x86_64`. The
  foreign build refuses before it reaches the link, so the removed gate is not
  exercised end-to-end here. The skip is the gimple-driver probe (stricter than the
  clang probe this doc named), because the build would refuse anyway.
- The doc is NOT deleted: its named quick test does not pass (it skips). Next step:
  on a machine whose GCC targets the other Darwin arch, run
  `python3 test_dylib_generic_instances.py` and require 2c to PASS (not SKIP). If the
  link fails, do not re-add the gate; use `nm -g -A -m` on each instance object to
  find which are host-built.

### 2026-12-11 (round 2): toolchain probe, no change to the verdict

Re-measured on this host (arm64 macOS, `uname -m` = arm64) to decide whether 2c
can ever PASS here:

- `/opt/local/bin/gcc-mp-15 -arch x86_64 -c`: warns `-arch` ignored, emits an
  arm64 object, exit 0 (so `_driver_targets` correctly refuses it).
- `/opt/local/bin/gcc-mp-15 -target x86_64-apple-darwin27`: `unrecognized
  command-line option '-target'`. No target flag exists to reach x86_64.
- `gcc -v`: `Target: aarch64-apple-darwin27`, configured with
  `--disable-multilib` and no x86 backend. `-print-search-dirs` lists only
  `aarch64-apple-darwin27` directories.
- `/opt/local/bin` and `/opt/homebrew/bin` hold no other GCC that targets x86_64
  (`aarch64-apple-darwin27-gcc-mp-15` is the same arm64-only build).
- `/usr/bin/clang -arch x86_64` does emit an x86_64 object, but module C is
  GCC-shaped (`-fgimple`, bare `...` decls), so clang cannot build the module
  objects. The `clang` route is not a substitute.

Verdict: case 2c cannot PASS on this host. It SKIPs with the reason above. The
removed gate is not exercised end-to-end here. Nothing on this host can change
that, so the doc stays open.

Named quick test on this host (`python3 tools/memslot.py --gb 8 --label dylib-2c
-- python3 test_dylib_generic_instances.py`): 17 passed, 0 failed, 1 SKIP (2c).

Next step (unchanged, now with the measurements): on a machine with a
GCC-family driver that targets x86_64 (for example a MacPorts/Homebrew gcc built
with the x86 backend), run the same command and require `PASS 2c: ...` (not
SKIP). If 2c's link fails, do not re-add the gate; run `nm -g -A -m` on each
object in `inst_objs` to find which are host-built.

### 2026-12-11 (round 3): case 2d landed, 2c still open

Case 2d (`test_dylib_generic_instances.py`) covers the removed gate's decision
without a foreign toolchain: `build(..., arch=<foreign>)` with the foreign driver
probe replaced by the host driver, the arch check no-op'd, and the final link
stubbed. It asserts the caller's foreign-arch instance object (the one whose
`nm -gU` defines the instance symbol) is on the captured `_dylink` argv, and that
the argv carries `arch_flags(<foreign>)`. Runs on every Darwin host; PASS on this
host. The stub suppresses only the final dylib CAS publish, so no placeholder can
reach the shared link-key cache.

Still open: case 2c, the end-to-end foreign link with a real x86_64-capable GCC.
It still SKIPs on this host (see round 2). Next step unchanged: run it on a
machine with such a driver and require `PASS 2c`.

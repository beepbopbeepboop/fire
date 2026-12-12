# CODEGEN: prove the foreign-arch dylib link line carries generic-instance objects, without a foreign GCC (cross-arch part3, part1, part1)

## Goal

The host-only gate on generic-instance objects in `build_stdlib_dylib.build()`
(`_inst_ok`, `_inst_cross`, and the "generic-instance objects not linked" line)
is already deleted on master. Nothing on this host exercises that code for a
foreign Darwin arch, because `gimple_driver_for('x86_64')` refuses here (the
only GCC, `/opt/local/bin/gcc-mp-15`, emits arm64 objects for `-arch x86_64`).
So test case 2c SKIPs, and the removed gate has no end-to-end check on this
machine.

This part adds a case that checks the decision the gate used to make: for
`arch=<foreign>`, `build()` puts the caller's generic-instance object on the
dylib link line. It does this without a foreign toolchain. The foreign
driver probe and the link are stubbed, and the link command is recorded.

The parent doc is `bugs/hard/CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1.md`.
Its prerequisites (`aaf302e3e`, `25f574c6f`) are on master.

## Acceptance

- `test_dylib_generic_instances.py` has a case 2d. It runs the 2b two-module
  fixture (`POLY` / `POLY_USE`) through `B.build(..., arch=_foreign)`. It
  monkeypatches the foreign-driver probe so `build()` proceeds with the host
  `gimple_driver_for(...)` result, and it stubs the final link so the
  `_dylink` argv is captured instead of run. It then asserts:
  - the instance object from the caller's `inst_objs` (the one whose
    `nm -gU` defines `poly_1_T_3_Int_12_coefficients`) is on the captured
    link argv;
  - the argv carries the foreign `arch_flags(_foreign)` (for example
    `-arch x86_64`), so the link really targets that arch.
- The case prints `PASS 2d: ...` and no SKIP on a Darwin host. It does not
  depend on whether a foreign GCC exists.
- The "not linked" message is still absent from `build_stdlib_dylib.py`
  (`grep -n "not linked" build_stdlib_dylib.py` finds nothing).
- Host-arch behaviour is unchanged: cases 1-5 and 2b still pass, and 2c still
  SKIPs with its existing reason on this host.

## Done when

    python3 tools/memslot.py --gb 8 --label dylib-2d -- python3 test_dylib_generic_instances.py

The run prints `PASS 2d: ...` and exits 0. Cases 1, 2b, 2c (SKIP) and 3-9 keep
their current results.

## Approach

- Add the case directly after the 2c block in `test_dylib_generic_instances.py`.
  Reuse `POLY`, `POLY_USE`, `_nm`, `check` and the `B.normalize_arch` /
  `_foreign` pattern from 2c. Do not add a new fixture.
- The seams are on the module object `B` (`build_stdlib_dylib`). Use
  `unittest.mock.patch.object` for each and restore them in a `finally`:
  - `B.gimple_driver_for` returns the host GCC (`B.find_gcc()` or the value
    the host path resolves) for the foreign arch. This only lets the build
    reach the link; it does not claim the objects are foreign.
  - `B._arch_or_die` is a no-op. The link is stubbed, so there is no output
    file to check.
  - `B.subprocess.run` (or `B._dylink`'s consumer) is wrapped so the argv
    whose first element is the driver and which contains `-dynamiclib` is
    recorded and returns a `CompletedProcess` with `returncode=0`. Every
    other call goes to the real `subprocess.run`, so module compiles still
    happen.
- Prefer patching `_dylink`'s return value only if it is simpler. Either way,
  the assertion is on the argv that `build()` hands to the link, not on a
  produced file.
- Find the instance object for the assertion by the same route 2b uses: the
  caller's `B._compile_module_job(upath, td, True)` row, index 6
  (`inst_objs`), whose `nm -gU` defines the instance symbol. Check the object
  is in the captured argv by path.
- If the stubbed link never receives the instance object, the gate is back or
  the loop is not reached. Do not re-add the gate. Report the captured argv
  in the commit message and in this doc's Status.

## Notes

- This part does not prove the foreign object is machine-code for the foreign
  arch. The stubbed link does not check that. Case 2c on a machine with an
  x86_64-capable GCC still does, and it stays the end-to-end check.
- Do not run the stdlib compile or the full gate. The integrator runs those.
- The stubbing is a test seam, not a fix. Do not add a production flag to
  bypass the probe.

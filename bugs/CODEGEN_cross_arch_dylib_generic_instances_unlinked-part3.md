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

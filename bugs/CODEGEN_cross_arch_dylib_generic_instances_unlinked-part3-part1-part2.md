# CODEGEN: add case 2c to test_dylib_generic_instances.py for foreign-arch dylib generic instances

## Goal

Add case 2c to `test_dylib_generic_instances.py` that verifies a foreign-arch Darwin dylib defines the generic instance objects linked into it. The case reuses the two-module fixture from case 2b, built with `arch` set to the other Darwin arch, and asserts that `nm -gU` defines the mangled instance symbol and `nm -u` does not list it.

## Acceptance

- Case 2c exists in `test_dylib_generic_instances.py`.
- When run with a foreign-arch toolchain, case 2c asserts: `nm -gU <out>` defines the mangled instance symbol and `nm -u <out>` does not list it.
- When the foreign-arch toolchain is missing, case 2c prints `SKIP case 2c: <reason>` with an explicit reason (not a silent pass).

## Done when

Run the test file and require case 2c to PASS (not SKIP) on a machine with a foreign-arch GCC, or print `SKIP case 2c: ...` with a reason on hosts without one:

    python3 tools/memslot.py --gb 8 --label dylib-2c -- python3 test_dylib_generic_instances.py


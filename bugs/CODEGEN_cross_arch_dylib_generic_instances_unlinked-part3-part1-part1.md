# CODEGEN: remove the host-only gate on generic-instance objects in build_stdlib_dylib.build()

## Goal

Stop `build_stdlib_dylib.build()` from dropping generic-instance objects when the dylib targets a foreign Darwin arch. Delete the host-only gate (`_inst_ok`, `_inst_cross`) and the "generic-instance objects not linked" message, so the instance objects are linked for every arch. The clash-localize logic and the `_inst_dropped` message stay as they are.

## Acceptance

- `build_stdlib_dylib.build(modules, out, arch=<the other Darwin arch>)` links the instance objects. `nm -gU <out>` lists the mangled instance symbol as defined, and `nm -u <out>` does not list it.
- The "generic-instance objects not linked" line is no longer printed for any arch. `grep -n "not linked" build_stdlib_dylib.py` finds nothing.
- The host-arch path is unchanged: same objects, same clash handling, same link line.

## Done when

Run the existing test suite and require all cases to pass (case 2c may SKIP on hosts without a foreign-arch GCC, that is Part 2's concern):

    python3 tools/memslot.py --gb 8 --label dylib-part1 -- python3 test_dylib_generic_instances.py


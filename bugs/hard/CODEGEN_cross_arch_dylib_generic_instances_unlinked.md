SPLIT: (part3 landed: `0c2181b70` deleted the `_inst_ok`/`_inst_cross` gate and its "generic-instance objects not linked" message in `build()`, keeping the `_inst_dropped` clash message and the host path; `a9334fe05` + `26427f0be`/`b179b19c0` then made case 2c in `test_dylib_generic_instances.py` PASS — not SKIP — for a real foreign-arch dylib)
(part1 landed: `monomorphize.instantiate` takes `arch=`, folds the target flags into its key and every object compile it makes; the arch-spelling helpers moved to `target_arch.py`; pinned by `test_monomorph_arch_key.py`. Part2 landed: `build()`'s module-compile worker and `GimpleGen` carry the target arch into every `elaborate.Elaborator` and therefore into both `monomorphize.instantiate` calls; pinned by `test_elaborate_arch_plumb.py`.)

# Cross-architecture stdlib dylib still leaves monomorphized generic instances undefined

## Symptom

`build_stdlib_dylib.build(modules, out, arch=<an arch other than this host's>)`
links a dylib whose module C still carries `extern` declarations for every
elaborated generic instance (the `polynomial_evaluate_...` /
`_horner_evaluate_...` family in `std/math`, for example) and no definitions,
so a client built for that architecture fails to bind them. A host-arch build
of the same modules defines them; the normal (host) path is fixed.

## Root cause

An elaborated generic call's body is compiled by `monomorphize.instantiate`
into a CAS object, and `build()` puts that object on the dylib's link line.
Parts 1 and 2 made that object, its CAS key and the elaborator's call sites
target-aware, so for a foreign arch the objects are now built correctly. What
is left is `build()` itself: `_inst_ok` still omits the objects whenever `arch`
differs from the host, which keeps the link from failing on a (now correctly
built) foreign object and prints one line:

```
(N generic-instance objects not linked: they are built for the host toolchain
 and this dylib targets <arch>)
```

The residual is exactly the pre-fix state of the host path — declarations with
no definitions — for the foreign-arch artifact only. The message's stated
reason is no longer true; the gate is.

## Next step

Part3 (its own doc): remove the `_inst_ok` / `_inst_cross` gate in `build()` so
the instance objects are linked for every architecture, and delete that
message. Pin it with a two-module fixture (the one in
`test_dylib_generic_instances.py` case 2b) built with `arch=<the other Darwin
arch>` on a machine where the toolchain can cross-compile, checking `nm -gU`
defines the mangled instance and `nm -u` does not list it.

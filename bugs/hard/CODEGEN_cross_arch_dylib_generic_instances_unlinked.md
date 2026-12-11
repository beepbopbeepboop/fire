SPLIT: CODEGEN_cross_arch_dylib_generic_instances_unlinked-part2, CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3
(part1 landed: `monomorphize.instantiate` takes `arch=`, folds the target flags into its key and every object compile it makes; the arch-spelling helpers moved to `target_arch.py`; pinned by `test_monomorph_arch_key.py`. Part2 is the caller that passes `arch`.)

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
into a CAS object, and `build()` now puts that object on the dylib's link line.
But `monomorphize` compiles it with `_OBJ_FLAGS` and the host `gcc` only — the
object's CAS key does not include the target architecture, and no `-arch` /
target flag reaches that compile. `build()` therefore omits the objects when
`arch` differs from the host (`_inst_ok` in `build()`), which keeps the link
from failing on a mismatched-arch object, and prints one line:

```
(N generic-instance objects not linked: they are built for the host toolchain
 and this dylib targets <arch>)
```

The residual is exactly the pre-fix state of the host path — declarations with
no definitions — for the foreign-arch artifact only.

## Next step

Thread the target architecture through the instance build rather than gating:

1. `monomorphize.instantiate` needs the target `arch`/flags it already receives
   indirectly nowhere: add them to its arguments, fold them into
   `cas.instantiation_key` (a foreign-arch object must never be served for a
   host build or vice versa), and pass `arch_flags(arch) + (opt_flag,)` to the
   `gcc -fgimple` / `g++` compiles at `monomorphize.py`'s object build.
2. `build()` can then stop gating on `arch == normalize_arch(None)` and link the
   objects for every architecture.
3. Pin it with a two-module fixture (the one in `test_dylib_generic_instances.py`
   case 2b) built with `arch=<the other Darwin arch>` on a machine where the
   toolchain can cross-compile, checking `nm -gU` defines the mangled instance
   and `nm -u` does not list it.

# CODEGEN: a foreign-arch stdlib dylib silently omits its module's own symbols

## Symptom

`build_stdlib_dylib.build([module.mojo], out, arch=<the other Darwin arch>)` on this
x86_64 host finishes, reports success, and writes a dylib whose module symbols are
absent. The module object was produced by the host driver (`gcc-mp-15` ignores
`-arch x86_64` and emits an arm64 object), and the link then discards it:

```
ld: warning: ignoring file '.../foreign.o': found architecture 'arm64', required architecture 'x86_64'
```

The dylib still reports x86_64 because the runtime objects are correct, so nothing
fails. Measured on master (2026-12-10) with a one-function module
`def foreign_add(x: Int) -> Int: return x + 1`, built with `arch='arm64'` on x86_64:
`nm -g -U <dylib>` does not list `_foreign_add`.

## Expected

Either the foreign build refuses (naming the target arch and the reason, e.g. no
driver here can emit a foreign gimple object), or it produces a dylib that really
defines the module. A silent drop is the bug.

## Found by

`test_dylib_generic_instances.py` case 5 (on the abandoned branch
`work/bug-land-mid-codegen-cross-arch-dylib-ge`, not landed). Run against master it
fails with `FAIL a foreign build either refuses or defines the module`.

## Relation to other docs

`CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3.md` removes the host-only
gate for generic-instance objects in `build()`. It does not cover the module object
itself: the module's own `.o` is compiled by the host driver and then discarded by
the linker. Part3's `nm`-based acceptance check would not catch this, because the
module's symbols are missing for the same reason.

## Next step

1. In `build()`'s per-module object path (`_compile_module_job` / `_compile_one_object`
   in `build_stdlib_dylib.py`), after the object compile, check the artifact's arch
   (`file -b` or `lipo -archs`) against the requested arch and raise `ArchError`
   naming the target when it differs. Off Darwin, or when the arch is the host's,
   the check is a no-op.
2. Pick the driver for a foreign target up front, or refuse before any compile when
   `gimple_toolchain_for(arch)` finds none. This matches what the abandoned branch
   tried; master's `target_arch.py` / `monomorphize._target_extra_flags` is the
   current design and should be the base.
3. Quick test: add a case to `test_dylib_generic_instances.py` that asserts a foreign
   `build()` either raises `ArchError` mentioning the target, or the output defines
   `_foreign_add` (`nm -g -U`). It must fail on master today.

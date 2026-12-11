# LAND part2: a foreign generic-instance object is measured and verified, never silently host-built (cross-arch dylib LAND branch, part2)

## Goal

Port the `monomorphize` half of branch commit `3e2d708e4`, adapted to master's
APIs: a foreign-arch generic-instance build must select a driver measured to
target the arch *and* accept `-fgimple`, must read the emitted object's arch
back before the object can enter the CAS, and must thread `arch=` through
`compile_fn` (which has no arch parameter on master today). A foreign
instantiation therefore yields a foreign object or refuses naming the target —
never a host object published under a foreign key. The host/no-arch path keeps
exactly today's flags and CAS keys.

## What the replan established (do not re-investigate)

- Master already threads the arch: `monomorphize._target_extra_flags`
  (`monomorphize.py:1282-1302`) folds `-arch <foreign>` into `_OBJ_FLAGS` /
  `_CPP_FLAGS` and into the instantiation key (`:1479-1481`); the instance
  generator gets `arch=arch` (`:1664-1665`), as do its nested instantiations;
  `_instance_module_object` compiles with the caller's flags and
  `compile_module_to_c(..., arch=gen._target_arch)` (`:1345-1347,1720`).
  Pinned by `test_monomorph_arch_key.py` (6 passed, 0 failed, measured
  2026-12-11) and `test_elaborate_arch_plumb.py`.
- What master lacks, all measured in the tree today:
  - no driver measurement in `monomorphize`: `instantiate` uses the caller's
    `gcc` or `find_gcc()` (`monomorphize.py:1475`) and never asks whether that
    driver can target the requested arch with `-fgimple`;
  - no read-back verification: `grep arches_of monomorphize.py` finds nothing,
    so a driver that accepts `-arch` and ignores it (gcc-mp-15 for the other
    Darwin arch) returns a host object under the foreign-folded key;
  - `compile_fn` (`monomorphize.py:1222`) has no `arch` parameter, its
    generator is built with no arch (`:1245`), and the overload call site in
    `elaborate.py:4322` passes only `gcc=`/`prelude_text=` — although
    `Elaborator` already carries `self.arch`. Overload-instance objects are
    host-built even in a foreign build today.
- The branch's names (`target_arch()`, `_object_toolchain`,
  `_verify_object_target`, `gimple_toolchain_for`) do not exist on master.
  Master's equivalents are the `target_arch` module, `_target_extra_flags`,
  `build_stdlib_dylib.gimple_driver_for` and `build_stdlib_dylib._arch_or_die`.
  Import `build_stdlib_dylib` inside the function, as the existing
  `_instance_module_object` builder does (`monomorphize.py:1323-1344`): a
  module-level import is a cycle.
- Why now: `build()`'s up-front `gimple_driver_for` refusal covers the module
  driver in the dylib path, but a direct `instantiate(arch=<foreign>)` has no
  such guard, and the `_inst_ok` gate removal tracked in
  `bugs/CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1.md`
  will put `compile_fn` objects on the foreign link line unchecked. The
  candidate search in LAND part1 of this split is welcome but **not** a
  prerequisite: measure with master's `gimple_driver_for(arch, gcc)` as it
  stands.

## Acceptance

- `monomorphize.instantiate(tmpl, targs, arch=<the other Darwin arch>)`: the
  returned object either really is for that arch (`arches_of` contains it) or
  the call raises before publishing anything, with the target arch named in
  the message (`ArchError` from the driver measurement or from the object
  read-back). It never returns a host-arch object. The C++ companion object
  is compiled with the same measured toolchain.
- `monomorphize.compile_fn(..., arch=<the other Darwin arch>)`: same contract.
  `elaborate.py`'s overload-instance call site passes `arch=self.arch`, and
  the unit's generator carries the target arch, so nested instantiations
  inherit it as `instantiate`'s already do.
- `_instance_module_object` for a foreign target: measured driver and the same
  read-back check on the object it builds (its flags/`arch=` threading on
  master stays as is).
- Host and no-arch paths are byte-identical in flags and CAS keys: the
  host-key-equals-no-arch-key pin in `test_monomorph_arch_key.py` stays green,
  and the read-back check is a no-op for the host arch.
- Off Darwin, a foreign arch is still refused rather than built for the host
  (existing `_target_extra_flags` behaviour and its pin stay).

## Approach

- In `monomorphize.py`, add the branch's two helpers against master's names:
  a toolchain choice that, for a foreign target only, resolves
  `gcc = build_stdlib_dylib.gimple_driver_for(tgt, gcc)` (inside-function
  import) and returns the existing `_OBJ_FLAGS + _target_extra_flags(arch)`
  (and the `_CPP_FLAGS` sibling for the companion); and a verify step calling
  `build_stdlib_dylib._arch_or_die(path, tgt, ...)` for a foreign target only.
  Run the verify *inside* each CAS `build()` closure, before the bytes are
  returned for publication, as the branch did — a wrong-arch object must never
  reach the CAS under the foreign key.
- Apply the toolchain choice at the top of `instantiate` (covering the unit
  `.o`, the `.cpp.o` and the `_instance_module_object` compiles it drives) and
  of `compile_fn`; verify each `.o` produced for the target. Add `arch=None`
  to `compile_fn`'s signature (appended last) and pass `arch=self.arch` at
  the `elaborate.py` call site.
- Do not touch `build()`'s `_inst_ok` gate: that removal is
  `CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1`, a
  separate doc.

## Done when

Update `test_monomorph_arch_key.py`, keeping every host/no-arch pin green:

- Replace the foreign fake-subprocess pin ("foreign-arch object compile
  carries `-arch <arch>`") with the measured contract, adapted from the
  branch's case 6: on Darwin, `instantiate(<simple template>, {'T': 'Int'},
  arch=<other arch>)` either returns an object whose `arches_of` contains the
  other arch, or raises with the other arch named in the message. Print an
  explicit `SKIP ...` line, not a silent pass, on non-Darwin hosts.
- Add the `compile_fn` equivalent: host-arch/`None` builds an object as today
  (its key/flags unchanged), and foreign either yields a foreign object or
  refuses naming the target.

The quick test is:

    python3 tools/memslot.py --gb 8 --label monomorph-foreign-verify -- python3 test_monomorph_arch_key.py

It must end 0 failed; record the pass count in the commit message. Note in
the commit that the foreign pin changed meaning (refuse-or-foreign-object
replaces carries-`-arch`). Do not run `make gate` or `compile_stdlib.py`.

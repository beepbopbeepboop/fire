# LAND part1: search the PATH drivers for a foreign gimple build, not just find_gcc()'s (cross-arch dylib LAND branch, part1)

## Goal

Port the candidate search from branch commit `3e2d708e4`
(`gimple_toolchain_for(arch)` in `work/bug-mid-codegen-cross-arch-dylib-generic-2`)
onto master's `gimple_driver_for` in `build_stdlib_dylib.py`: when the configured
driver cannot build a foreign-arch gimple object, try the other drivers on PATH
before refusing, and name what each candidate did when refusing. This is the one
behaviour commit `f712fa79d` explicitly left unported ("on this host every
candidate it would try fails the `-fgimple` probe, so it adds nothing here;
`find_gcc()` is the only real gimple driver. Its `-fgimple` probe is what this
commit ports").

This `-part1` is a new doc. The earlier
`LAND-mid-codegen-cross-arch-dylib-generic-2-part1` (the `-fgimple` probe port)
was deleted as fixed in `a3ec8971d` when `f712fa79d` landed; it is not this part.

## What the replan established (do not re-investigate)

- Master's `gimple_driver_for(arch, gcc=None)` (`build_stdlib_dylib.py:327-363`)
  probes exactly one driver: the explicit `gcc=` if given, else `find_gcc()`,
  via `_driver_targets(driver, arch, extra=('-fgimple',))` (line 356, the probe
  `f712fa79d` added). On refusal it names only that driver.
- `toolchain_for` (same file, lines 270-324) already implements the search shape
  this part needs for the runtime C driver: configured driver first, then
  `gcc`/`cc`/`clang` resolved with `shutil.which`, first passing candidate wins,
  and the `ArchError` carries a `tried` list naming each candidate's measured
  reason. Reuse that shape and the existing `_driver_targets` probe (its cache
  key already includes `extra`); do not add a second probe.
- Case 8 of `test_dylib_generic_instances.py` pins the explicit-driver contract:
  `gimple_driver_for(host_arch, gcc=<clang>)` raises `ArchError` naming
  `-fgimple`. An explicitly passed `gcc=` must stay exclusive — the search below
  is for the default (`gcc=None`) path only. Do not weaken or delete case 8.
- Measured 2026-12-11 on this tree: `test_dylib_generic_instances.py` passes
  18/0 under memslot, including case 8.

## Acceptance

- `gimple_driver_for(arch)` with no `gcc=`: `find_gcc()`'s driver is tried first;
  if its `_driver_targets(path, arch, extra=('-fgimple',))` probe fails, the
  resolved `gcc`, `cc`, `clang` on PATH are tried in that order (deduplicated by
  resolved path), and the first driver passing the probe is returned.
- Host-arch default path unchanged: when `find_gcc()` passes (the ordinary case)
  it is returned exactly as today, and no other candidate is probed.
- Explicit `gcc=` unchanged: only that driver is probed, and a driver that
  rejects `-fgimple` is still refused (case 8 stays green).
- Refusal on the default path: the `ArchError` names the target arch, keeps the
  `-fgimple` wording, and lists every candidate tried with its measured reason
  (the `toolchain_for` `tried` format), instead of only the configured driver.
- `build()` still refuses before compiling any module; this part changes which
  driver a foreign build may use, not when the refusal happens.

## Approach

- Edit only `gimple_driver_for` in `build_stdlib_dylib.py`. Build the candidate
  list as `[find_gcc(), 'gcc', 'cc', 'clang']` on the default path, resolve each
  with `shutil.which` (an absolute existing path passes through, as in
  `toolchain_for` line 296), skip unresolvable and duplicate paths, probe each
  with `_driver_targets(path, arch, extra=('-fgimple',))`, return the first pass;
  collect `f"{path}: {why}"` into `tried` and put it in the `ArchError` on total
  failure. Keep the explicit-`gcc=` branch exactly as it is today.
- Update `gimple_driver_for`'s docstring: it currently says the alternative
  producer "is a GCC that can target `arch`, which `find_gcc()` would have to
  return" — that is no longer the whole story once the search exists.

## Done when

Add case 9 to `test_dylib_generic_instances.py` (append it before the final
pass/fail print; if another case took number 9 first, use the next free number):

- Search success: monkeypatch `B.find_gcc` to return a driver that rejects
  `-fgimple` (the clang case-8 setup), put a stub `gcc` first on PATH that
  delegates to the real `find_gcc()` driver, and check
  `B.gimple_driver_for(B.normalize_arch(None))` returns the stub `gcc` path.
- Refusal names the candidates: on Darwin, `B.gimple_driver_for(<other arch>)`
  with no working candidate raises `ArchError` whose message names the target
  arch, mentions `-fgimple`, and names at least two distinct candidates tried
  (the configured driver and a PATH candidate). Skip with an explicit
  `SKIP case 9: ...` line, not a silent pass, if fewer than two candidates
  resolve on this machine.

The quick test is:

    python3 tools/memslot.py --gb 8 --label dylib-candidate-search -- python3 test_dylib_generic_instances.py

All pre-existing cases, including 5 (foreign build refuses or defines) and 8
(explicit clang refused), must still pass; record the new pass count in the
commit message. Do not run `make gate` or `compile_stdlib.py`.

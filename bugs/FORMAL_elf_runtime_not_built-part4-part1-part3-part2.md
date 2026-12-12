# FORMAL ELF: a word-shaped runtime call builds, binds and names the runtime in DT_NEEDED against a tree-emitted ELF runtime (host-independent)

Part 2 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part3.md (see its SPLIT line).
Prerequisites on master: the GNU-hash-only export reader in `formal/elf.py`, `runtime_manifest`'s
container-by-magic export read, the pinned selection in `test_formal_runtime_elf_select_{1,2,3}.py`,
and `test_formal_elf_needed_roundtrip.py`.

## Goal

The parent doc's Linux run would be the first proof that the ELF build's runtime wiring is coherent
end to end: the word-shaped call is detected, the runtime library is put on the link line, its
exports are manifested, the image's bind audit sees the name covered, and the image's `DT_NEEDED`
names the library. Every piece is pinned somewhere, but no test drives `compile_formal(...,
fmt="elf")` through all of them, because `runtime_library` refuses to hand back an ELF library on a
Darwin host. This part removes exactly ONE thing from that run — the toolchain build — by handing
the build a real ELF runtime shared object emitted by this tree's own writer
(`formal/elf.py::build_elf_dylib`) and manifested by `formal/build.py::runtime_manifest`. The
codegen, link-line construction, container audit, bind audit and `DT_NEEDED` writer are then the
production code, on any host, with no compiler. What remains unproved is therefore only what
part3 names: the real runtime built by a real Linux toolchain.

## Acceptance

The test drives `formal.build.compile_formal` on this host with two seams, restored in a `finally`:

- `sys.platform` set to `'linux'` for the duration. That is what makes `default_format`,
  `fmt_wants_macho` and `_publish_signed_image` take their non-Darwin paths (`_ad_hoc_sign` must
  not run `codesign` on an ELF image).
- `formal.build.runtime_library` replaced by a one-entry answer built from a real ELF library:
  `formal/elf.py::build_elf_dylib(b"", exports=[{"symbol": "mojo_strlen", "entry": ...},
  {"symbol": "heap_malloc", "entry": ...}], soname="libmojostdlib.so")` written to a temp dir,
  `formal.build.runtime_manifest(<path>)`, then
  `formal.build.load_dylib_manifests([<path>])[0]`. The manifest is what a link line reads, so the
  library must be manifested or the check proves nothing about the real path.

With those seams it asserts, all from the one `compile_formal(<the word-shaped helper program>,
arch="arm64", fmt="elf", prove=False, check=False)` result:

- The call does not raise `FormalBuildError` and returns a path whose first bytes are the ELF magic
  (`\x7fELF`).
- `"mojo_strlen"` is in `result["runtime_calls"]`, and the runtime library's basename is among
  `result["linked_dylibs"]` (the link-line account).
- `formal/elf.py::dt_needed_names` read back FROM THE FILE contains the runtime library's basename
  and `libc.so.6`, and every basename in `result["linked_dylibs"]` is a `DT_NEEDED` — the same
  five-fact shape `test_formal_elf_runtime_bind.py` checks on Linux, minus the real toolchain.
- The audit is LIVE, not vacuous: the same build with a library that exports `heap_malloc` but NOT
  `mojo_strlen` raises `FormalBuildError` whose message names `mojo_strlen`. A build that would
  only pass because the audit was quiet is the failure this half exists to exclude.

`PROGRAM` must be imported from `test_formal_elf_runtime_bind.py`, not copied; one program string,
one meaning.

If a line above is false, the defect is on the ELF path of `formal/build.py` or `formal/elf.py`
(selection, manifest, container audit, bind audit, `DT_NEEDED`) and is fixed in the same commit,
with this test as the proof. Do not patch the audit or the test's expectations to pass.

## Done when

New test `test_formal_elf_runtime_bind_wiring.py`, run as:

    python3 test_formal_elf_runtime_bind_wiring.py

It exits 0 on darwin and on Linux (in-process codegen only: no compiler, no `memslot`, no `lean`,
no executed image); its last line is `N/N checks passed`.

## Status

- Planned 2026-12-12 by the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part3.md.
  Nothing changed yet. Measured while planning on darwin/arm64 with this exact seam: the compile
  returns, `runtime_calls` is `['mojo_strlen', 'heap_malloc']`, `linked_dylibs` names the
  tree-emitted `libmojostdlib.so`, and `DT_NEEDED` reads back as
  `['libmojostdlib.so', 'libc.so.6']`; with `mojo_strlen` removed from the library's exports the
  same build raises `FormalBuildError` opening with `mojo_strlen is an entry point ...`. The test is
  a pin of production behaviour, not a fix.

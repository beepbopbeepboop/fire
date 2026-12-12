#!/usr/bin/env python3
"""test_formal_elf_runtime_bind_wiring.py -- the ELF runtime wiring, end to
end in-process, on any host.

`test_formal_elf_runtime_bind.py` proves a word-shaped runtime call builds,
binds and lands in `DT_NEEDED` on a Linux host with a real toolchain-built
runtime. Every piece of that path is pinned somewhere host-independently,
but no test drove `compile_formal(..., fmt="elf")` through all of them on a
Darwin host, because `formal/build.py::runtime_library` refuses to hand back
an ELF library there. This test removes exactly the toolchain build from
that run and nothing else:

  * `sys.platform` is set to `'linux'` for the duration, which is what makes
    `default_format`, `fmt_wants_macho` and `_publish_signed_image` take
    their non-Darwin paths (`_ad_hoc_sign` must not run `codesign` on an
    ELF image);
  * `formal.build.runtime_library` is replaced by a one-entry answer built
    from a real ELF library emitted by this tree's own writer
    (`formal/elf.py::build_elf_dylib`), manifested by
    `formal/build.py::runtime_manifest` and read back through
    `load_dylib_manifests` -- the manifest a link line reads, so the library
    is proved through the real path, not a hand-written dict.

It then asserts, from the one `compile_formal` result for the word-shaped
helper program (imported from `test_formal_elf_runtime_bind.py`, not copied):
the image is an ELF, `mojo_strlen` is bound (in `runtime_calls`), the
runtime library's basename is on the link line, and `DT_NEEDED` read back
from the file names that library and `libc.so.6`, with every linked library
a `DT_NEEDED`. It also asserts the audit is LIVE: the same build against a
library exporting `heap_malloc` but not `mojo_strlen` raises
`FormalBuildError` naming `mojo_strlen`, so the pass cannot be a quiet audit.

What remains unproved is only what a Linux run of the sibling test covers:
the real runtime built by a real Linux toolchain.

Runs on darwin and on Linux; in-process codegen only -- no compiler, no
`memslot` reservation of its own, no `lean`, no executed image:

    python3 test_formal_elf_runtime_bind_wiring.py

Its last line is `N/N checks passed`.
"""

import contextlib
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import formal.build as B  # noqa: E402
from formal import elf  # noqa: E402
from test_formal_elf_runtime_bind import PROGRAM  # noqa: E402

RESULTS = []

RUNTIME_SONAME = "libmojostdlib.so"
# `mojo_strlen` is the call the program makes; `heap_malloc` is the other
# runtime entry the same program's string literal reaches, so the tree
# library must export both for the bind audit to pass on the real path.
RUNTIME_EXPORTS = ("mojo_strlen", "heap_malloc")


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


def _tree_runtime_entry(work, exports):
    """Manifest one entry for a tree-emitted ELF runtime library.

    Builds `libmojostdlib.so` with `formal/elf.py::build_elf_dylib` under
    `work`, writes its manifest with `formal/build.py::runtime_manifest`,
    and returns `load_dylib_manifests([path])[0]` -- exactly what the real
    `runtime_library` returns for a built runtime.
    """
    lib_path = os.path.join(work, RUNTIME_SONAME)
    elf_exports = [
        {"symbol": name, "entry": elf.DYLIB_BASE + 0x1000 + 0x10 * i}
        for i, name in enumerate(exports)
    ]
    image = elf.build_elf_dylib(b"", exports=elf_exports, soname=RUNTIME_SONAME)
    with open(lib_path, "wb") as f:
        f.write(image)
    B.runtime_manifest(lib_path)
    return B.load_dylib_manifests([lib_path])[0]


@contextlib.contextmanager
def _elf_host_with_runtime(entry):
    """The two host seams, restored in a `finally` however the body ends."""
    real_platform = sys.platform
    real_runtime_library = B.runtime_library
    sys.platform = "linux"
    B.runtime_library = lambda arch, fmt: entry
    try:
        yield
    finally:
        sys.platform = real_platform
        B.runtime_library = real_runtime_library


def _compile_program(work, entry, stem):
    """`compile_formal` for PROGRAM against `entry`, seams applied."""
    src = os.path.join(work, f"{stem}.mojo")
    with open(src, "w") as f:
        f.write(PROGRAM)
    out = os.path.join(work, f"{stem}.elf")
    with _elf_host_with_runtime(entry):
        return B.compile_formal(src, output=out, arch="arm64", fmt="elf",
                                prove=False, check=False)


def test_word_call_builds_binds_and_names_runtime_in_dt_needed():
    with tempfile.TemporaryDirectory(prefix="formal_elf_wiring_") as work:
        entry = _tree_runtime_entry(work, RUNTIME_EXPORTS)
        try:
            result = _compile_program(work, entry, "elfwiring")
        except B.FormalBuildError as e:
            check(False, 'compile_formal(fmt="elf") with a tree-emitted ELF '
                         'runtime does not raise FormalBuildError', str(e))
            return
        check(True, 'compile_formal(fmt="elf") with a tree-emitted ELF '
                    'runtime returns an image')

        path = result.get("path") or ""
        with open(path, "rb") as f:
            image = f.read()
        check(image[:4] == b"\x7fELF",
              "the returned image starts with the ELF magic",
              f"first bytes {image[:4]!r} of {path!r}")

        check("mojo_strlen" in set(result.get("runtime_calls") or []),
              "mojo_strlen is in runtime_calls (bound, not left dangling)",
              repr(result.get("runtime_calls")))

        linked = [os.path.basename(p)
                  for p in result.get("linked_dylibs") or []]
        check(RUNTIME_SONAME in linked,
              "the runtime library's basename is on the link line "
              "(linked_dylibs)", repr(linked))

        needed = elf.dt_needed_names(image, path)
        check(RUNTIME_SONAME in needed,
              "DT_NEEDED read back from the file names the runtime library",
              repr(needed))
        check("libc.so.6" in needed,
              "DT_NEEDED read back from the file names libc.so.6",
              repr(needed))
        check(all(name in needed for name in linked),
              "every basename in linked_dylibs is a DT_NEEDED in the image",
              f"link line {linked!r}, DT_NEEDED {needed!r}")


def test_bind_audit_is_live_when_the_runtime_lacks_the_symbol():
    with tempfile.TemporaryDirectory(prefix="formal_elf_wiring_neg_") as work:
        # heap_malloc is exported, mojo_strlen is not: a build that passed
        # here would pass only because the audit was quiet.
        entry = _tree_runtime_entry(work, ("heap_malloc",))
        try:
            _compile_program(work, entry, "elfwiringneg")
        except B.FormalBuildError as e:
            check(True, "a runtime library without mojo_strlen makes the "
                        "same build raise FormalBuildError")
            check("mojo_strlen" in str(e),
                  "the FormalBuildError names mojo_strlen", str(e))
            return
        check(False, "a runtime library without mojo_strlen makes the same "
                     "build raise FormalBuildError",
              "compile_formal returned normally")


def main():
    for case in (test_word_call_builds_binds_and_names_runtime_in_dt_needed,
                 test_bind_audit_is_live_when_the_runtime_lacks_the_symbol):
        try:
            case()
        except Exception:
            check(False, f"{case.__name__} raised", traceback.format_exc())
    failed = [w for ok, w in RESULTS if not ok]
    passed = len(RESULTS) - len(failed)
    print(f"{passed}/{len(RESULTS)} checks passed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

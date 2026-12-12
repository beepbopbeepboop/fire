#!/usr/bin/env python3
"""test_formal_runtime_elf_select_2.py -- `_runtime_library_for` selects no
runtime library for an ELF image whose program calls no `mojo_*` helper and
has no capturing lambda.

Part 2 of the replan of `bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part2.md`
(FORMAL_elf_runtime_elf_select part 2). Parts 1 and 3 cover the
selection for a word-shaped call and the cross-host refusal; this part pins the
empty case, which must NOT put the runtime on the link line: a load command for
a library nothing calls moves the entry point and every address after it, for no
benefit.

Both host seams are injected so the test runs on any host and never builds a
toolchain runtime:

  * `formal.build.default_format` -> 'elf'  (an ELF image on a Linux host)
  * `formal.build.runtime_library` -> a fake core library, which must NOT be
    consulted: the empty-program short-circuit returns before the host seam,
    so the check below asserts both the empty selection AND that the fake
    library was never called.

Prints `N/N checks passed` as its last line; exits 0 only when all pass.
"""

import os
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import formal.build as B  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    mark = "PASS" if ok else "FAIL"
    suffix = f" -- {detail}" if detail and not ok else ""
    print(f"  [{mark}] {name}{suffix}", flush=True)


SOURCE = (
    "def empty() -> Int:\n"
    "    return 0\n"
)


def _prepared_functions(source):
    """The prepared function list `_runtime_library_for` receives, lowered the
    way a real build lowers it (the same route the sibling tests take)."""
    stmts = B.parse_module(source, filename="<elf_select_2>")
    functions, _structs, _symbols, _slots = B._prepare_functions(
        stmts, synthetic=True)
    return functions


FAKE_CORE = {
    "install_name": "libmojostdlib.so",
    "map": {"mojo_strlen": {"signature": "int mojo_strlen(const char*)", "kind": 0}},
}


def main():
    print("test_formal_runtime_elf_select_2: empty program on an ELF host")

    fake_core = mock.Mock(name="runtime_library", return_value=dict(FAKE_CORE))
    with mock.patch.object(B, "default_format", return_value="elf"), \
            mock.patch.object(B, "runtime_library", fake_core):
        ordered = _prepared_functions(SOURCE)
        libs, covered = B._runtime_library_for(ordered, "arm64", "elf")

    check("empty program selects no library, covers no names, and never "
          "consults runtime_library",
          (libs, covered) == ([], []) and not fake_core.called,
          f"got {(libs, covered)!r}, runtime_library called={fake_core.called}")

    passed = sum(1 for _, ok in RESULTS if ok)
    total = len(RESULTS)
    print(f"{passed}/{total} checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())

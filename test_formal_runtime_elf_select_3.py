#!/usr/bin/env python3
"""test_formal_runtime_elf_select_3.py -- the cross-host ELF ask gets NO runtime
library (`formal/build.py::_runtime_library_for`).

Part 3 of the replan of `bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part2.md`.
Parts 1 and 2 pin the selection on the matching host. This part pins the
refusal: an ELF image asked for on a macOS host (`default_format` returns
'macho') has no ELF linker and no Linux sysroot to build the runtime with, so
the function must return `([], [])` and let the downstream refusal name the
missing symbol. Returning a library here would put a Mach-O runtime manifest on
an ELF link line, which `_audit_link_line_containers` exists to refuse.

Both host seams are injected, so the test runs on any host and never builds a
toolchain runtime:

  * `formal.build.default_format` -> 'macho' (simulating a macOS host)
  * `formal.build.runtime_library` -> a fake core library covering
    `mojo_strlen`. If the refusal were broken, the function would return this
    fake library, which is what the check catches.

    python3 test_formal_runtime_elf_select_3.py

Exits 0 on darwin and on Linux; the last line is `1/1 checks passed`.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import formal.build as B

FAKE_CORE = {
    "install_name": "libmojostdlib.so",
    "map": {
        "mojo_strlen": {"signature": "int mojo_strlen(const char*)", "kind": 0},
    },
}

PROGRAM = '''
def caller() -> Int:
    return mojo_strlen("hello")
'''

RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


def prepared_functions(source):
    """The function list `_runtime_library_for` receives, lowered the way a
    real build lowers it (the same route the sibling tests take)."""
    stmts = B.parse_module(source, filename="<elf_select_3>")
    functions, _structs, _symbols, _slots = B._prepare_functions(
        stmts, synthetic=True)
    return functions


def test_cross_host_elf_ask_gets_no_runtime_library():
    """On a macOS host an ELF ask for a `mojo_strlen` caller must be refused
    with no library and no covered name, even though the core library WOULD
    cover the call on a matching host."""
    ordered = prepared_functions(PROGRAM)
    saved = (B.default_format, B.runtime_library)
    try:
        B.default_format = lambda arch: 'macho'
        B.runtime_library = lambda arch, fmt: FAKE_CORE
        got = B._runtime_library_for(ordered, 'arm64', 'elf')
    finally:
        B.default_format, B.runtime_library = saved
    check(got == ([], []),
          "cross-host ELF ask on a macOS host returns ([], [])",
          f"got {got!r}")


def main():
    test_cross_host_elf_ask_gets_no_runtime_library()
    npass = sum(1 for ok, _w in RESULTS if ok)
    nfail = len(RESULTS) - npass
    print(f"\n{npass}/{len(RESULTS)} checks passed")
    return 1 if nfail else 0


if __name__ == '__main__':
    sys.exit(main())

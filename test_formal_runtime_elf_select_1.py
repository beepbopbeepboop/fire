#!/usr/bin/env python3
"""test_formal_runtime_elf_select_1.py -- the runtime library SELECTION for an
ELF image that makes a word-shaped `mojo_*` call (FORMAL_elf_runtime_elf_select
part 1).

`formal/build.py::_runtime_library_for(ordered, arch, fmt)` decides which
runtime library goes on the link line for a word-shaped `mojo_*` call. On a
darwin host `default_format` is `'macho'`, so the ELF branch is unreachable
there and no test on that pool can see the selection for `fmt == 'elf'`.

This test injects the host seam instead of building anything:

  * `formal.build.default_format` returns `'elf'`, so `fmt` is the host's own
    container and the selection path is taken;
  * `formal.build.runtime_library` returns a fake core library whose map
    covers `mojo_strlen`, so no toolchain runtime is built.

It then asserts what the SELECTION returns for a function whose body calls
`mojo_strlen("hello")`: the fake core library is the first entry, and
`mojo_strlen` is among the covered names. It proves the selection, not that
the real Linux runtime builds.

Runs on darwin and on Linux, with no compiler, no proof and no lean:

    python3 test_formal_runtime_elf_select_1.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import formal.build as B  # noqa: E402

RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


# A function whose body calls a word-shaped runtime helper. `mojo_strlen`
# takes and returns one word, so it is in the runtime ABI's word-shaped set.
SOURCE = (
    "def main():\n"
    "    return mojo_strlen(\"hello\")\n"
)

FAKE_CORE = {
    "install_name": "libmojostdlib.so",
    "map": {
        "mojo_strlen": {"signature": "int mojo_strlen(const char*)", "kind": 0},
    },
}


def _prepared_functions(source):
    """The prepared function list for `source`, lowered the same way the
    formal build lowers it (see `test_formal_runtime_link.py::_prepared_functions`)."""
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'select1.mojo')
        with open(path, 'w') as f:
            f.write(source)
        with open(path) as f:
            stmts = B.parse_module(f.read(), filename=path)
    functions, _structs, _symbols, _slots = B._prepare_functions(
        stmts, synthetic=True)
    return functions


def test_elf_selection_offers_the_core_library():
    real_default_format = B.default_format
    real_runtime_library = B.runtime_library
    B.default_format = lambda arch: 'elf'
    B.runtime_library = lambda arch, fmt: FAKE_CORE
    try:
        ordered = _prepared_functions(SOURCE)
        libs, covered = B._runtime_library_for(ordered, 'arm64', 'elf')
    except Exception as e:  # a crash here is a failed check, not a test error
        check(False, 'selection ran without raising', repr(e))
        return
    finally:
        B.default_format = real_default_format
        B.runtime_library = real_runtime_library

    check(bool(libs) and libs[0] is FAKE_CORE and 'mojo_strlen' in covered,
          'ELF selection offers the fake core library first and covers mojo_strlen',
          f'libs={libs!r} covered={covered!r}')


def main():
    test_elf_selection_offers_the_core_library()
    npass = sum(1 for ok, _w in RESULTS if ok)
    nfail = len(RESULTS) - npass
    print(f"\n{npass}/{len(RESULTS)} checks passed")
    return 1 if nfail else 0


if __name__ == '__main__':
    sys.exit(main())

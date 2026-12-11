#!/usr/bin/env python3
"""test_formal_elf_needed_roundtrip.py -- the ELF `DT_NEEDED` writer and reader agree.

FORMAL ELF part 1 (the ELF runtime library is not built into the image's
`DT_NEEDED`): an ELF image built with the runtime library among its dependencies must carry that
library's SONAME as a `DT_NEEDED`, read back from the FILE, in the order
`formal/elf.py::elf_needed` gives. This pins the writer (`build_elf`,
`build_elf_dylib`) and the reader (`formal/elf.py::dt_needed_names`) against
`elf_needed` for each image shape the formal backend emits, so a `.dynamic`
that disagrees with the link line fails here on any host, with no toolchain:

    python3 test_formal_elf_needed_roundtrip.py

It needs no Linux toolchain and does not skip. Its last line is `N/N checks passed`.
"""

import sys
import traceback

from formal import elf

RUNTIME = "libmojostdlib.so"
CODE = b"\xc3"  # `ret`: the bytes are irrelevant here, only the dynamic section is

RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


def expect_roundtrip(what, image, deps, has_externs):
    """The DT_NEEDED read back from `image` equals `elf_needed(deps, has_externs)`."""
    want = elf.elf_needed(list(deps), has_externs)
    got = elf.dt_needed_names(image)
    check(got == want, what, f'read back {got!r}, elf_needed gives {want!r}')


def test_executable_with_runtime_extern():
    image = elf.build_elf(CODE, external_syms=["mojo_strlen"], deps=[RUNTIME])
    expect_roundtrip("ET_EXEC: an extern bound through the runtime library "
                     "reads back as elf_needed([runtime], True)",
                     image, [RUNTIME], True)


def test_shared_object_with_runtime_extern():
    entry = elf.DYLIB_BASE + 0x1000
    image = elf.build_elf_dylib(
        CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen"], deps=[RUNTIME])
    expect_roundtrip("ET_DYN: an export plus an extern through the runtime "
                     "library reads back as elf_needed([runtime], True)",
                     image, [RUNTIME], True)


def test_shared_object_several_deps_keep_order():
    deps = ["libalpha.so", RUNTIME, "libzeta.so"]
    entry = elf.DYLIB_BASE + 0x1000
    image = elf.build_elf_dylib(
        CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen", "mojo_abs"],
        deps=deps)
    expect_roundtrip("ET_DYN with three dependencies reads back all three, in "
                     "the order given, then libc last",
                     image, deps, True)


def test_explicit_libc_dep_is_not_duplicated():
    deps = [RUNTIME, elf.DEFAULT_LIBC]
    image = elf.build_elf(CODE, external_syms=["mojo_strlen"], deps=deps)
    expect_roundtrip("an explicit libc.so.6 dep appears once, not twice",
                     image, deps, True)


def test_no_externs_still_writes_the_deps():
    deps = [RUNTIME]
    entry = elf.DYLIB_BASE + 0x1000
    image = elf.build_elf_dylib(
        CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", deps=deps)
    expect_roundtrip("ET_DYN with deps and no externs reads back elf_needed(deps, False)",
                     image, deps, False)


def test_executable_no_externs_still_writes_the_deps():
    # An executable whose link line names a module library but whose code binds
    # nothing through it: the loader still maps that library and runs its
    # initializers (the module body), so the DT_NEEDED must be in the file.
    deps = [RUNTIME]
    image = elf.build_elf(CODE, deps=deps)
    expect_roundtrip("ET_EXEC with deps and no externs reads back elf_needed(deps, False)",
                     image, deps, False)


def test_executable_no_deps_no_externs_has_no_needed():
    image = elf.build_elf(CODE)
    expect_roundtrip("ET_EXEC with nothing to bind reads back no DT_NEEDED",
                     image, [], False)


def main():
    for case in (test_executable_with_runtime_extern,
                 test_shared_object_with_runtime_extern,
                 test_shared_object_several_deps_keep_order,
                 test_explicit_libc_dep_is_not_duplicated,
                 test_no_externs_still_writes_the_deps,
                 test_executable_no_externs_still_writes_the_deps,
                 test_executable_no_deps_no_externs_has_no_needed):
        try:
            case()
        except Exception:
            check(False, f'{case.__name__} raised', traceback.format_exc())
    failed = [w for ok, w in RESULTS if not ok]
    passed = len(RESULTS) - len(failed)
    print(f"{passed}/{len(RESULTS)} checks passed", flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""The x86-64 extern executable tiles its file and RUNS under Rosetta.

Filed 2026-12-09 as FORMAL_x86_64_extern_executable_overlapping_segments:
`build_macho_executable_extern` emitted `__DATA` and `__LINKEDIT` on the
same file bytes (both starting at 110592), and Rosetta refused the image
at load with `rosetta error: overlapping Mach-O segments` (exit 134)
before any symbol was looked at. The dummy `__DATA` page's file offset
was re-derived after `__LINKEDIT`'s had already been computed from
`__DATA_CONST`'s end, so the two segments claimed one page.

Expected (the filed doc's own words): an x86-64 extern executable runs
under `arch -x86_64` with no segment overlap, and every byte of the file
is claimed by exactly one segment.

`test_formal_x86_64_dylib.py::test_the_x86_64_extern_executable_tiles_its_file`
pins part of this on master (both arches, with and without globals, no
byte claimed twice). This file pins the parts that test does not:

  * the filed fixture's own shape -- a REAL x86-64 dylib built by
    `build_macho_dylib` at a tempdir install name, bound by one name --
    rather than a short fake install name;
  * EXACT tiling read back with an independent parser: the claimed
    ranges are contiguous from 0 to the file length, so an interior
    gap fails here, not only at the endpoints;
  * the regression arithmetic itself: `__DATA` ends where `__LINKEDIT`
    begins, in the file and in the VM map;
  * the loader's verdict: a reduced single-extern x86-64 image
    (`mov eax, 42; ret`, binding `_printf`) is signed and run under
    `arch -x86_64`, and must exit 42, not 134. This runnable half was in
    the original branch's test (commit ddfd2111d) and never reached
    master; the fire-built-path tests that do run under Rosetta go
    through a different linker, so nothing on master ran this builder's
    x86-64 output;
  * the PAIR's verdict: the real-pair executable CALLS its bound helper
    through the stub and must exit with the helper's result (7), under
    `arch -x86_64`. Filed 2026-12-10/12 as
    FORMAL_x86_64_extern_pair_refused_by_rosetta ("unsupported privilege
    level: 2", SIGABRT): that probe handed `build_macho_executable(...)`
    -- a WHOLE Mach-O image -- to `build_macho_executable_extern` as its
    `code` argument, so the entry point executed mach_header bytes as
    x86-64 instructions (`cf fa ed fe ...` = iret/cli/in/...), and
    Rosetta's translator aborted on the privileged sequence before any
    load command was reached. The shared fixture then also exported the
    helper at `TEXT_BASE + 16` -- inside the dylib's own mach_header --
    so a pair built to it could only ever execute header bytes. Neither
    is an image `build_macho_executable_extern` or `build_macho_dylib`
    accepts as code; with real helper code at the dylib's code offset
    and a `call` through the stub, the pair runs and exits 7 (measured:
    the bogus-inner-image shape reproduces the filed message verbatim,
    rc -6; the bind-but-never-call shape exits 42, so the pair's load
    commands, LC_RPATH and chained-fixup ordinal 2 were never refused).

Without the layout fix (`__LINKEDIT` placed after the always-emitted
`__DATA`), each case here fails: the build raises `two segments claim
the same file bytes ... overlap` from the build-time tiling check, the
independent segment-table check reports the `__DATA`/`__LINKEDIT`
overlap, and Rosetta refuses the runnable image at load.

    python3 tools/memslot.py --gb 8 --label t -- \
        python3 test_formal_x86_64_extern_pair_tiles_and_runs.py
"""

import os
import platform
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_formal_x86_64_dylib import (  # noqa: E402  (shared reader/runner)
    TestFailure,
    check,
    run_x86_64,
    segments_and_sections,
)
from exec_budget import run_captured  # noqa: E402

EXPECTED_SEGMENTS = ["__PAGEZERO", "__TEXT", "__DATA_CONST", "__DATA",
                     "__LINKEDIT"]


def assert_exact_tiling_and_layout(data, what):
    """Every file byte claimed exactly once; `__DATA` then `__LINKEDIT`.

    Read back with the independent parser in
    `test_formal_x86_64_dylib.py`, not with macho_linker's own reader,
    so a writer that agrees with itself about a wrong layout cannot
    pass. Returns the segments keyed by name.
    """
    _hdr, segs = segments_and_sections(data)
    names = [seg[0] for seg in segs]
    check(names == EXPECTED_SEGMENTS,
          f"{what}: segments are {names}, expected {EXPECTED_SEGMENTS} "
          f"(the chained fixups' starts array is sized for this order)")

    claimed = sorted((fileoff, fileoff + filesize)
                     for _n, _vm, _vs, fileoff, filesize, _s in segs
                     if filesize)
    check(claimed and claimed[0][0] == 0,
          f"{what}: first claimed byte is not at file offset 0")
    for (a_start, a_end), (b_start, _b_end) in zip(claimed, claimed[1:]):
        if b_start < a_end:
            detail = f"overlap by {a_end - b_start} byte(s)"
        else:
            detail = f"leave [{a_end}, {b_start}) unclaimed"
        check(b_start == a_end,
              f"{what}: segments claiming [{a_start}, {a_end}) and "
              f"[{b_start}, ...) {detail} -- a loader refuses this "
              f"image at load")
    check(claimed[-1][1] == len(data),
          f"{what}: segments claim up to {claimed[-1][1]} but the file "
          f"is {len(data)} bytes")

    # VM ranges ascend in segment order (the zero-filesize __PAGEZERO
    # maps nothing). `__LINKEDIT` mapped below the fixed-address
    # `__DATA` is the second half of the original layout defect.
    mapped = [(name, vm, vm + vmsize)
              for name, vm, vmsize, _fo, fs, _s in segs if fs]
    for (a_name, _a_vm, a_end), (b_name, b_vm, _b_end) in zip(mapped,
                                                             mapped[1:]):
        check(b_vm >= a_end,
              f"{what}: {b_name} is mapped at {b_vm:#x}, below/inside "
              f"{a_name} which runs to {a_end:#x} -- dyld reports a "
              f"segment out of order")

    by_name = {seg[0]: seg for seg in segs}
    data_seg, linkedit_seg = by_name["__DATA"], by_name["__LINKEDIT"]
    check(data_seg[3] + data_seg[4] == linkedit_seg[3],
          f"{what}: __DATA claims [{data_seg[3]}, "
          f"{data_seg[3] + data_seg[4]}) but __LINKEDIT starts at "
          f"{linkedit_seg[3]} -- the two must be adjacent, with "
          f"__LINKEDIT after the always-emitted __DATA")
    return by_name


def build_real_pair(tmpdir, shared, has_globals):
    from formal import macho_linker as ML

    kwargs = {}
    if has_globals:
        from formal.model import GlobalDataImage
        kwargs = {"globals_image": GlobalDataImage(
            blob=b"\x00" * 64, fixups=[], init_flag_offset=0)}
    return ML.build_macho_executable_extern(
        b"\x90" * 8, [shared["bind"]], "x86_64",
        dylibs=[{"install_name": shared["dylib_path"],
                 "symbols": {shared["bind"]}}],
        **kwargs)


def test_real_dylib_pair_tiles_no_globals(tmpdir, shared):
    """The filed fixture, no-globals path: the dummy `__DATA` page."""
    img = build_real_pair(tmpdir, shared, has_globals=False)
    assert_exact_tiling_and_layout(
        img, "the x86-64 dylib-pair executable (no globals)")


def test_real_dylib_pair_tiles_with_globals(tmpdir, shared):
    """The filed fixture, globals path: `__DATA` is the module slots."""
    img = build_real_pair(tmpdir, shared, has_globals=True)
    assert_exact_tiling_and_layout(
        img, "the x86-64 dylib-pair executable (with globals)")


def sign_and_run_x86_64(tmpdir, filename, img, what):
    """Write `img`, ad-hoc sign it, and run it under Rosetta.

    Returns the CompletedProcess. The signature is part of the run, not
    setup that can fail quietly: these images carry no LC_CODE_SIGNATURE
    (the extern builder reserves the slack for `codesign` to add one),
    and an unsigned image is refused before its entry point.
    """
    out = os.path.join(tmpdir, filename)
    with open(out, "wb") as f:
        f.write(img)
    os.chmod(out, 0o755)
    signed = run_captured(["codesign", "-s", "-", out], text=True)
    check(signed.returncode == 0,
          f"codesign refused {what}: "
          f"{(signed.stderr or signed.stdout).strip()[-300:]}")
    return run_x86_64(out)


def test_single_extern_x86_64_runs_exit_42(tmpdir, shared):
    """A runnable reduction exits 42 under Rosetta, not 134."""
    from formal import macho_linker as ML

    img = ML.build_macho_executable_extern(
        b"\xb8\x2a\x00\x00\x00\xc3", ["_printf"], "x86_64")  # mov eax,42; ret
    assert_exact_tiling_and_layout(img, "the single-extern x86-64 executable")

    got = sign_and_run_x86_64(tmpdir, "extern42.x86", img,
                              "the x86-64 extern executable")
    check("overlapping Mach-O segments" not in (got.stderr or ""),
          f"Rosetta refuses the x86-64 extern executable: "
          f"{(got.stderr or got.stdout).strip()[:300]}")
    check(got.returncode == 42,
          f"the x86-64 extern executable exited {got.returncode}, "
          f"expected 42 (the entry point is `mov eax, 42; ret`); "
          f"stderr {(got.stderr or '').strip()[:300]!r}")


def test_real_dylib_pair_runs_under_rosetta(tmpdir, shared):
    """The pair itself runs: entry `call`s the bound helper, exits 7.

    This is the filed bug's own fixture made runnable, and measured
    against the shape that filed it. What Rosetta refused with
    "unsupported privilege level: 2" (rc -6) was never this pair's load
    commands -- the same pair binding the helper but never calling it
    exits 42 -- it was code that was not code: a whole
    `build_macho_executable(...)` image passed as the extern builder's
    `code`, whose mach_header prefix (`cf fa ed fe ...`) the translator
    decoded as iret/cli/in. So the code here is six bytes of real
    instructions: `call rel32` to the helper's stub, then
    `ret`, whose eax dyld takes as the exit status exactly as in the
    single-extern case above. The displacement is derived from
    `externer_layout` at the pair's own entry offset, the same two
    facts the builder derives its stub placement from, so the target
    cannot drift from the stub the image emits.

    The chained import is asserted first (ordinal 2 -- libSystem is 1,
    the formal dylib follows -- naming the Mach-O symbol) because that
    was one of the filed suspects: if dyld bound against the wrong
    library the run below would say so, but a wrong ordinal would also
    be visible here without needing Rosetta to interpret it.
    """
    from formal import macho_linker as ML

    dylibs = [{"install_name": shared["dylib_path"],
               "symbols": {shared["bind"]}}]
    entryoff = ML.extern_entry_offset(dylibs)
    layout = ML.externer_layout(6, [shared["bind"]], "x86_64", entryoff)
    stub_vm = layout["stub_addrs"][shared["bind"]]
    disp = stub_vm - (ML.TEXT_BASE + entryoff + 5)  # end of `call rel32`
    code = b"\xe8" + disp.to_bytes(4, "little", signed=True) + b"\xc3"
    img = ML.build_macho_executable_extern(
        code, [shared["bind"]], "x86_64", dylibs=dylibs)
    assert_exact_tiling_and_layout(
        img, "the x86-64 dylib-pair executable (run case)")
    check(ML.chained_imports(img) == [(2, shared["bind"])],
          f"the pair's chained imports are {ML.chained_imports(img)}, "
          f"expected [(2, {shared['bind']!r})]: ordinal 1 is libSystem, "
          f"so the formal dylib's symbol must bind at ordinal 2")
    check(ML.load_dylib_names(img) ==
          ["/usr/lib/libSystem.B.dylib", shared["dylib_path"]],
          f"the pair loads {ML.load_dylib_names(img)}, expected libSystem "
          f"then the dylib at {shared['dylib_path']!r}")
    check(os.path.dirname(shared["dylib_path"]) in ML.load_rpaths(img),
          f"the pair's rpaths are {ML.load_rpaths(img)}, expected the "
          f"dylib's directory {os.path.dirname(shared['dylib_path'])!r} "
          f"among them")

    got = sign_and_run_x86_64(tmpdir, "pair7.x86", img,
                              "the x86-64 dylib-pair executable")
    check("unsupported privilege level" not in (got.stderr or ""),
          f"Rosetta refused the x86-64 dylib pair: "
          f"{(got.stderr or got.stdout).strip()[:300]}")
    check(got.returncode == shared["helper_result"],
          f"the x86-64 dylib pair exited {got.returncode}, expected "
          f"{shared['helper_result']} (the entry point calls the bound "
          f"helper, which is `mov eax, {shared['helper_result']}; ret`); "
          f"stderr {(got.stderr or '').strip()[:300]!r}")


TESTS = [
    ("real x86-64 dylib pair tiles its file (no globals)",
     test_real_dylib_pair_tiles_no_globals),
    ("real x86-64 dylib pair tiles its file (with globals)",
     test_real_dylib_pair_tiles_with_globals),
    ("single-extern x86-64 image runs under Rosetta, exit 42",
     test_single_extern_x86_64_runs_exit_42),
    ("real x86-64 dylib pair runs under Rosetta, exit 7",
     test_real_dylib_pair_runs_under_rosetta),
]


def setup_shared(tmpdir):
    """A real x86-64 dylib at a tempdir install name, as filed.

    The dylib carries real code -- `mov eax, 7; ret` -- and exports it at
    the address that code actually sits at (`TEXT_BASE + code_offset`).
    It used to carry `b""` and export `TEXT_BASE + 16`, which is inside
    its own mach_header (the ncmds/sizeofcmds/flags words): harmless for
    the tiling checks, which never call the symbol, and the reason a
    RUNNING pair built to that fixture could only execute header bytes.
    `helper_result` is the eax that code returns, named once here so the
    run case's expected exit status cannot drift from the bytes.
    """
    from formal import macho_linker as ML

    name = "helper_add_2dbb98"
    helper_result = 7
    helper_code = b"\xb8\x07\x00\x00\x00\xc3"  # mov eax, 7; ret
    dylib_path = os.path.join(tmpdir, "x86_helper.dylib")
    code_offset = ML.dylib_code_offset(dylib_path, False, [], False)
    dylib = ML.build_macho_dylib(
        helper_code, ML.TEXT_BASE + code_offset,
        [{"symbol": name, "entry": ML.TEXT_BASE + code_offset}],
        dylib_path, arch="x86_64")
    with open(dylib_path, "wb") as f:
        f.write(dylib)
    os.chmod(dylib_path, 0o755)
    return {"dylib_path": dylib_path, "bind": "_" + name,
            "helper_result": helper_result}


def main():
    if sys.platform != "darwin":
        print("SKIP: Mach-O images need a macOS host")
        return 0
    if platform.machine() not in ("arm64", "aarch64", "x86_64"):
        print(f"SKIP: no runner for this host machine ({platform.machine()})")
        return 0

    passed = failed = 0
    with tempfile.TemporaryDirectory(prefix="formal-x86extern-") as tmpdir:
        try:
            shared = setup_shared(tmpdir)
        except Exception as e:  # noqa: BLE001
            print(f"  FAIL  the real x86-64 dylib pair builds\n"
                  f"        {type(e).__name__}: {e}")
            print(f"\nformal x86-64 extern pair: PASS=0 FAIL={len(TESTS)}")
            return 1
        for name, fn in TESTS:
            try:
                fn(tmpdir, shared)
            except TestFailure as e:
                failed += 1
                print(f"  FAIL  {name}\n        {e}")
                continue
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"  ERROR {name}\n        {type(e).__name__}: {e}")
                continue
            passed += 1
            print(f"  PASS  {name}")

    print(f"\nformal x86-64 extern pair: PASS={passed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

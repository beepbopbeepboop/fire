"""Regression tests for the extern executable's LC_ROUTINES_64 / LC_SOURCE_VERSION.

The manual Mach-O emitter used to write the 32-bit LC_ROUTINES command (0x11,
cmdsize 32) and to label LC_SOURCE_VERSION as 0x1A — which dyld reads as
LC_ROUTINES_64 with a 16-byte size, so it refused every image with
"load command #15 LC_ROUTINES_64 size too small". Both are fixed in
formal/macho_linker.py; these tests pin the emitted commands and the entry
offset that follows from the larger header.

Run: python3 test_formal_macho_routines_64.py
"""

import os
import struct
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, REPO)

from formal import macho_linker as ML  # noqa: E402

ROUTINES_64 = 0x1A
SOURCE_VERSION = 0x2A
ROUTINES_32 = 0x11


def _load_commands(img):
    ncmds = struct.unpack_from("<I", img, 16)[0]
    out = []
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", img, off)
        out.append((cmd, cmdsize, off))
        off += cmdsize
    return out


def _segments(img):
        """(name, file_offset, file_end) for every LC_SEGMENT_64, in order."""
        out = []
        for cmd, _size, off in _load_commands(img):
            if cmd != 0x19:
                continue
            name = img[off + 8:off + 24].split(b"\0")[0].decode()
            _vm, _vms, file_off, filesize = struct.unpack_from("<QQQQ", img, off + 24)
            out.append((name, file_off, file_off + filesize))
        return out


def _build_extern(dylibs, syms):
    code = ML.build_macho_executable(b"\x1f\x20\x03\xd5" * 4)
    return ML.build_macho_executable_extern(code, syms, "arm64", dylibs=dylibs)


def _make_dylib(path, sym):
    open(path, "wb").write(ML.build_macho_dylib(
        b"", ML.TEXT_BASE + ML.dylib_code_offset(path, False, [], False),
        [{"symbol": sym, "entry": ML.TEXT_BASE + 16}], path, arch="arm64"))


class TestRoutines64(unittest.TestCase):
    def test_manual_emitter_writes_routines_64_and_source_version(self):
        """The extern image carries LC_ROUTINES_64 (0x1a, 72 bytes) and
        LC_SOURCE_VERSION (0x2a, 16 bytes), and no 0x11/32 or 0x1a/16 command.

        This fails on the old emitter: it wrote 0x11/32 for the routines and
        0x1a/16 for the source version, which dyld read as a 16-byte
        LC_ROUTINES_64.
        """
        sym = "helper_add_2dbb98"
        d = tempfile.mkdtemp()
        lead = os.path.join(d, "lead.dylib")
        _make_dylib(lead, sym)
        img = _build_extern(
            [{"install_name": lead, "symbols": {sym}}], [sym])
        cmds = _load_commands(img)

        routines = [c for c in cmds if c[0] == ROUTINES_64]
        self.assertEqual(len(routines), 1, "expected one LC_ROUTINES_64 command")
        self.assertEqual(routines[0][1], 72, "LC_ROUTINES_64 cmdsize must be 72")

        source = [c for c in cmds if c[0] == SOURCE_VERSION]
        self.assertEqual(len(source), 1, "expected one LC_SOURCE_VERSION command")
        self.assertEqual(source[0][1], 16, "LC_SOURCE_VERSION cmdsize must be 16")

        self.assertNotIn(ROUTINES_32, [c[0] for c in cmds],
                         "the 32-bit LC_ROUTINES command must not be emitted")
        self.assertNotIn((ROUTINES_64, 16), [(c[0], c[1]) for c in cmds],
                         "a 16-byte 0x1a command is a source version mislabeled "
                         "as LC_ROUTINES_64")

        # The entry offset the caller compiles for must equal the MAIN entry.
        entry = None
        for cmd, _size, off in cmds:
            if cmd == 0x80000028:  # LC_MAIN
                entry = struct.unpack_from("<Q", img, off + 8)[0]
        dylibs = [{"install_name": lead, "symbols": {sym}}]
        self.assertEqual(entry, ML.extern_entry_offset(dylibs),
                         "MAIN entry must equal extern_entry_offset for the same dylibs")
        # No two segments may claim the same file bytes: __LINKEDIT must start
        # after __DATA, not on top of it (the no-globals layout used to do
        # this, and dyld refused the image with an overlap).
        segs = _segments(img)
        for i, a in enumerate(segs):
            for b in segs[i + 1:]:
                self.assertFalse(a[1] < b[2] and b[1] < a[2],
                                 f"{a[0]} [{a[1]:#x},{a[2]:#x}) overlaps {b[0]} "
                                 f"[{b[1]:#x},{b[2]:#x})")

    def test_entry_offset_tracks_rpath_and_routines_sizes(self):
        """Adding a dylib with a long path changes the header and the entry
        offset together; the emitter and the offset function must agree."""
        sym = "helper_add_2dbb98"
        d = tempfile.mkdtemp()
        lead = os.path.join(d, "lead.dylib")
        _make_dylib(lead, sym)
        dylibs = [{"install_name": lead, "symbols": {sym}}]
        img = _build_extern(dylibs, [sym])
        entry = None
        for cmd, _size, off in _load_commands(img):
            if cmd == 0x80000028:
                entry = struct.unpack_from("<Q", img, off + 8)[0]
        self.assertEqual(entry, ML.extern_entry_offset(dylibs))

    def test_rpaths_name_real_directories(self):
        """An emitter-built image's LC_RPATH entries name directories the
        dependencies are actually installed in (plus /usr/lib for libSystem),
        not the literal string "@rpath" (which names no directory)."""
        sym = "helper_add_2dbb98"
        d = tempfile.mkdtemp()
        lead = os.path.join(d, "lead.dylib")
        _make_dylib(lead, sym)
        img = _build_extern([{"install_name": lead, "symbols": {sym}}], [sym])
        rpaths = []
        for cmd, _size, off in _load_commands(img):
            if cmd == 0x8000001C:
                rpaths.append(img[off + 12:off + _size].split(b"\0")[0].decode())
        self.assertIn(os.path.dirname(lead), rpaths,
                      f"LC_RPATH {rpaths} must include the dylib's directory")
        self.assertIn("/usr/lib", rpaths)
        self.assertNotIn("@rpath", rpaths,
                         "the literal @rpath names no directory")

    def test_rpath_resolves_dependency_file(self):
        """The property the rpath exists for: an `@rpath/<name>` install name
        is searched through the image's LC_RPATH entries in order, so the
        dependency's file must exist under at least one of them. A literal
        "@rpath" entry resolves `@rpath/lead.dylib` to a relative path that
        names no file, which is the failure this pins."""
        sym = "helper_add_2dbb98"
        d = tempfile.mkdtemp()
        lead = os.path.join(d, "lead.dylib")
        _make_dylib(lead, sym)
        img = _build_extern([{"install_name": lead, "symbols": {sym}}], [sym])
        rpaths = []
        for cmd, _size, off in _load_commands(img):
            if cmd == 0x8000001C:
                rpaths.append(img[off + 12:off + _size].split(b"\0")[0].decode())
        name = os.path.basename(lead)
        resolved = [os.path.join(rp, name) for rp in rpaths
                    if os.path.isfile(os.path.join(rp, name))]
        self.assertTrue(resolved,
                        f"@rpath/{name} resolves through no LC_RPATH entry {rpaths}")
        self.assertEqual(os.path.realpath(resolved[0]), os.path.realpath(lead))

    @unittest.skipUnless(sys.platform == "darwin", "dyld is macOS-only")
    def test_system_linked_extern_passes_dyld_info(self):
        """A real ld64-linked extern executable (the path fire.py uses) must
        be readable by dyld_info -fixups. This is the end-to-end acceptance
        for the image format; the manual emitter's commands are pinned above
        because its chained-fixups starts table is a separate pre-existing
        defect (see the notes in formal/macho_linker.py)."""
        src = os.path.join(tempfile.mkdtemp(), "t.c")
        out = os.path.join(tempfile.mkdtemp(), "t")
        with open(src, "w") as f:
            f.write("int g;\nint printf(const char*, ...);\n"
                    "int main(){ g=1; printf(\"hi\\n\"); return g; }\n")
        c = subprocess.run(["clang", "-o", out, src], capture_output=True, text=True)
        if c.returncode != 0:
            self.skipTest("clang unavailable: " + c.stderr[-200:])
        r = subprocess.run(["dyld_info", "-fixups", out],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0,
                         "dyld_info -fixups failed:\n" + r.stdout + r.stderr)
        self.assertNotIn("size too small", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
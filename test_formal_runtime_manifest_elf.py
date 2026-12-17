#!/usr/bin/env python3
"""test_formal_runtime_manifest_elf.py -- the runtime export manifest reads an
ELF shared object's exports, not only a Mach-O export trie.

`formal/build.py::runtime_manifest` built the manifest a formal link line reads
from `macho_dylib_exports`, which parses a Mach-O export trie. Handed an ELF
shared object that reader found no trie and raised, so an ELF runtime
library -- once one is built (`FORMAL_elf_runtime_not_built-part1`/`-part3`)
-- would have no manifest at all, and the bind audit would report every
`mojo_*` name as unprovided by a library that is present and correct.

What is pinned here, and why each case is a way the container choice can be
wrong:

  1. **The host toolchain's own `gcc -shared -fPIC` one-function library** (the
     case the part's `## Done when` names). On a Linux host this is an ELF
     `.so` and is the acceptance case; on a Mach-O host `gcc` is clang and
     the same command produces a Mach-O dylib, so the case asserts whichever
     container came out and says which. The host toolchain cannot make the
     other one (the split doc's `## Decision`), which is why the next two cases
     build the containers from THIS tree instead of from the host.

  2. **An ELF shared object with a `mojo_probe` export, and one with only a
     mangled name beside it.** Built by `formal/elf.py::build_elf_dylib`, which
     is pure Python and therefore runs on any host -- so the ELF branch is
     exercised on macOS too. The manifest must carry `mojo_probe` with `symbol
     == "mojo_probe"`: the ELF dynamic-symbol name IS the C name, and the
     Mach-O reader's leading-underscore step must not be applied here (which
     would record `ojo_probe`). A `__ZNSt...` mangled export stays out, the
     same filter the Mach-O path applies, while an export no runtime header
     declares stays IN with an empty signature -- the manifest is the library's
     table, not the header scanner's.

  3. **The Mach-O manifest's exports are exactly what they were.** A dylib
     built by `formal/macho_linker.py::build_macho_dylib` (also pure Python)
     must produce exactly the exports list `macho_dylib_exports` +
     `_c_export_name` produced before the container choice existed. This case
     runs on Linux too, where it is the only Mach-O coverage anything would
     have.

  4. **An ELF object that defines nothing yields an EMPTY export list and no
     error.** An empty table is a fact the manifest can record; the Mach-O
     reader refuses one ("exports nothing") and that contract stays as it was.

  5. **A gnu-hash-only ELF `.so`** -- the shape a Linux host linker emits
     when it is configured `--hash-style=gnu` (no SysV `DT_HASH` entry at
     all), which is therefore the shape `gcc -shared` would hand
     `runtime_manifest` for the real runtime on such a host. Built here by
     overwriting the tree emitter's SysV table in place with a
     loader-correct GNU hash table and retagging its dynamic entry, so the
     manifest must still carry the exports: the reader derives the
     `.dynsym` count from `DT_GNU_HASH` rather than asking for a `DT_HASH`
     that is not there.

No Lean, no proofs, no host compiler for cases 2-5:

    python3 tools/memslot.py --gb 8 --label formal-elf-manifest -- \\
        python3 test_formal_runtime_manifest_elf.py
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import formal.build as B                                   # noqa: E402
from formal import elf                                     # noqa: E402
from formal import macho_linker as ML                      # noqa: E402


class TestFailure(Exception):
    pass


def check(cond, msg):
    if not cond:
        raise TestFailure(msg)


PROBE_C = "int mojo_probe(int x) { return x + 1; }\n"


def build_host_probe(tmpdir):
    """The `gcc -shared -fPIC` library the part's `## Done when` names."""
    cc = None
    for candidate in (os.environ.get("CC"), "gcc", "cc", "clang"):
        if candidate and shutil.which(candidate):
            cc = shutil.which(candidate)
            break
    check(cc is not None, "no C compiler (gcc/cc/clang) on PATH")
    src = os.path.join(tmpdir, "probe.c")
    with open(src, "w") as f:
        f.write(PROBE_C)
    out = os.path.join(tmpdir, "libprobe-host.so")
    proc = subprocess.run([cc, "-shared", "-fPIC", "-o", out, src],
                          capture_output=True, text=True)
    check(proc.returncode == 0,
          f"{cc} -shared -fPIC failed with {proc.returncode}: "
          f"{(proc.stderr or proc.stdout).strip()[:800]}")
    return out


def build_elf(tmpdir, name, exports, namespace=False):
    """A real ELF shared object from this tree's emitter, on any host."""
    blob = elf.build_elf_dylib(b"", exports=exports,
                               soname=os.path.basename(name),
                               namespace=namespace)
    path = os.path.join(tmpdir, name)
    with open(path, "wb") as f:
        f.write(blob)
    return path


def build_macho(tmpdir, name, exports):
    """A real Mach-O dylib from this tree's emitter, on any host."""
    path = os.path.join(tmpdir, name)
    data = ML.build_macho_dylib(
        b"", ML.TEXT_BASE + ML.dylib_code_offset(path, False, [], False),
        exports, path, arch="arm64")
    with open(path, "wb") as f:
        f.write(data)
    return path


def _gnu_hash(name):
    """The GNU (djb2) hash `ld` writes into a DT_GNU_HASH table."""
    h = 5381
    for c in name.encode():
        h = (h * 33 + c) % (1 << 32)
    return h


def build_gnu_hash_only_elf(tmpdir, name, symbols, hashed=True, code=b""):
    """A gnu-hash-only ELF shared object exporting `symbols`, built from
    one of this tree's own SysV-hashed images by rewriting its hash table
    in place.

    The tree emitter writes a SysV `DT_HASH`. This fixture raises its
    bucket count while building so the reserved room is at least the
    smallest GNU table over the same `.dynsym`, overwrites the SysV bytes
    with a loader-correct GNU table (one bucket; every symbol chained;
    the last chain word's low bit set), and retags the dynamic entry
    `DT_HASH` -> `DT_GNU_HASH`. Nothing else moves, so what differs from
    `build_elf`'s fixture is exactly the hash-style question a Linux host
    linker answers differently. With `hashed=False` the table's
    `symoffset` is the total symbol count and its one bucket is zero --
    the shape carrying no hashed symbols at all. `code` is placed where
    `build_elf_dylib` puts it (the first export's entry, `DYLIB_BASE`), for
    a consumer that EXECUTES the fixture (`test_formal_elf_runtime_run.py`'s
    gnu-hash-only fake runtime); the default empty code keeps every other
    caller's bytes exactly as they were.
    """
    old_buckets = elf._HASH_BUCKETS
    elf._HASH_BUCKETS = 6
    try:
        blob = bytearray(elf.build_elf_dylib(
            code,
            exports=[{"symbol": s, "entry": elf.DYLIB_BASE + 16 * i}
                     for i, s in enumerate(symbols)],
            soname=name))
    finally:
        elf._HASH_BUCKETS = old_buckets
    data = bytes(blob)
    head = elf._read_header(data, name)
    hash_vaddr = elf.dyn_tag(elf._dyn_entries(data, head), elf.DT_HASH)
    hash_off = None
    for p_type, _flags, p_offset, p_vaddr, p_filesz, _memsz in \
            elf._program_headers(data, head):
        if p_type == elf.PT_LOAD \
                and p_vaddr <= hash_vaddr < p_vaddr + p_filesz:
            hash_off = p_offset + (hash_vaddr - p_vaddr)
            break
    check(hash_off is not None, "no PT_LOAD maps the fixture's hash table")
    nbucket, nchain = struct.unpack_from("<II", data, hash_off)
    # `_build_hash` writes the full loader-visible SysV table: nbucket+nchain
    # header, nbucket bucket heads, then nchain chain links INCLUDING chain[0].
    sysv_size = (2 + nbucket + nchain) * 4
    hashes = [_gnu_hash(s) for s in symbols]
    if hashed:
        symoffset, bucket = 1, 1
        chain = [h & ~1 for h in hashes]
        chain[-1] |= 1
    else:
        symoffset, bucket, chain = 1 + len(symbols), 0, []
    bloom = 0
    for h in hashes:
        bloom |= (1 << (h % 64)) | (1 << ((h >> 6) % 64))
    table = struct.pack("<IIIIQ", 1, symoffset, 1, 6, bloom)
    table += struct.pack("<I", bucket)
    if chain:
        table += struct.pack("<%dI" % len(chain), *chain)
    check(len(table) <= sysv_size,
          f"the GNU table ({len(table)} bytes) does not fit the SysV room "
          f"({sysv_size} bytes) this fixture reserved")
    blob[hash_off:hash_off + len(table)] = table
    # The literal, not the module constant: the fixture must be buildable
    # against a reader that has never heard of DT_GNU_HASH, so that such a
    # reader fails below at the EXPORT READ -- the defect -- rather than
    # here at fixture construction.
    gnu_tag = getattr(elf, "DT_GNU_HASH", 0x6FFFFEF5)
    for p_type, _flags, p_offset, _pv, p_filesz, _memsz in \
            elf._program_headers(bytes(blob), head):
        if p_type != elf.PT_DYNAMIC:
            continue
        for i in range(0, p_filesz - 15, 16):
            tag, _val = struct.unpack_from("<QQ", blob, p_offset + i)
            if tag == elf.DT_HASH:
                struct.pack_into("<Q", blob, p_offset + i, gnu_tag)
    path = os.path.join(tmpdir, name)
    with open(path, "wb") as f:
        f.write(bytes(blob))
    tags = {t for t, _v in elf._dyn_entries(bytes(blob), head)}
    check(elf.DT_HASH not in tags and gnu_tag in tags,
          f"the fixture's .dynamic tags are "
          f"{[hex(t) for t in sorted(tags)]}, not gnu-hash-only")
    return path


def manifest_exports(path):
    """Run `runtime_manifest` on `path` and return (manifest file, payload)."""
    manifest = B.runtime_manifest(path)
    with open(manifest) as f:
        return manifest, json.load(f)


def _ports(payload):
    return {e["name"]: e for e in payload["exports"]}


# ── 1. the host toolchain's library ──────────────────────────────────────────

def test_host_built_probe(tmpdir):
    """`gcc -shared -fPIC` -> a manifest carrying `mojo_probe` under its name.

    The container is asserted from the file rather than assumed, because the
    acceptance is written for a Linux host (ELF) and this test must also mean
    something on a Mach-O one (clang accepts the same command and emits a
    dylib). Either way the function's name has to come back spelled as the C
    name -- `mojo_probe`, never `_mojo_probe` (the Mach-O trie's spelling) and
    never `ojo_probe` (the Mach-O reader's underscore step applied to a name
    that never had one).
    """
    probe = build_host_probe(tmpdir)
    family = B._container_family(probe)
    check(family in ("elf", "macho"),
          f"the host compiler produced a {family} file, which neither reader "
          f"can read")
    manifest, payload = manifest_exports(probe)
    check(os.path.basename(manifest) ==
          os.path.basename(probe) + ".manifest.json",
          f"the manifest is {manifest!r}, not the sibling "
          f"{os.path.basename(probe)}.manifest.json")
    entries = _ports(payload)
    check("mojo_probe" in entries,
          f"a {family} library that defines mojo_probe produced exports "
          f"{sorted(entries)}")
    check(entries["mojo_probe"]["symbol"] == "mojo_probe",
          f"the export's symbol is {entries['mojo_probe']['symbol']!r}; the "
          f"C name is what a bind stream carries")
    check(entries["mojo_probe"]["module"] == "mojo_runtime",
          "the runtime manifest keeps the runtime's module identity")
    check(payload["install_name"] == "@rpath/" + os.path.basename(probe),
          f"install_name is {payload['install_name']!r}, "
          f"not @rpath/<basename>")
    check(payload["dylib"] == os.path.abspath(probe),
          "the manifest does not name the library it describes")


# ── 2. the ELF branch, on any host ───────────────────────────────────────────

def test_elf_exports_are_read_and_named_as_c(tmpdir):
    """An ELF `.so` is read by the ELF reader, and no underscore is removed."""
    path = build_elf(tmpdir, "libprobe.so",
                     [{"symbol": "mojo_probe", "entry": elf.DYLIB_BASE}])
    check(B._container_family(path) == "elf",
          f"the fixture is {B._container_family(path)}, not ELF")
    check("mojo_probe" in elf.elf_dylib_exports(path),
          "the fixture does not define mojo_probe in its .dynsym, so the "
          "manifest assertion below would be about the wrong thing")
    _manifest, payload = manifest_exports(path)
    entries = _ports(payload)
    check("mojo_probe" in entries,
          f"an ELF shared object exporting mojo_probe produced exports "
          f"{sorted(entries)}; the manifest reader is parsing it as the "
          f"other container")
    check(entries["mojo_probe"]["symbol"] == "mojo_probe",
          f"the export's symbol is {entries['mojo_probe']['symbol']!r}: the "
          f"ELF dynamic-symbol name is already the C name, and stripping "
          f"dyld's underscore from it produces a name nothing can bind")
    check(payload["install_name"] == "@rpath/libprobe.so",
          f"install_name is {payload['install_name']!r}, "
          f"not @rpath/<basename>")


def test_elf_mangled_exports_are_still_filtered(tmpdir):
    """A mangled export stays out of an ELF manifest, as it does on Mach-O."""
    path = build_elf(tmpdir, "libmixed.so",
                     [{"symbol": "__ZNSt3vectorIi", "entry": elf.DYLIB_BASE},
                      {"symbol": "mojo_probe", "entry": elf.DYLIB_BASE + 16}])
    _manifest, payload = manifest_exports(path)
    names = sorted(_ports(payload))
    check(names == ["mojo_probe"],
          f"an ELF library exporting a mangled name and mojo_probe produced "
          f"{names}; a name no C declaration can spell is not bindable, on "
          f"either container")


def test_elf_export_no_header_declares_is_still_listed(tmpdir):
    """A real export the runtime headers do not declare stays in the manifest.

    The manifest is the LIBRARY's table, not the header scanner's: `mojo_gc_*`,
    `compile_to_gimple` and friends are exported by the runtime and declared by
    no header, the Mach-O path has always listed them (with an empty
    `signature`), and an ELF reader that dropped them would offer an ELF image
    fewer bindable names than a Mach-O one for the same library. So this case
    pins the parity, and the empty `signature` is what says "real name, no
    declaration to quote".
    """
    path = build_elf(tmpdir, "libextra.so",
                     [{"symbol": "not_a_runtime_entry",
                       "entry": elf.DYLIB_BASE}])
    _manifest, payload = manifest_exports(path)
    entries = _ports(payload)
    check("not_a_runtime_entry" in entries,
          f"an ELF export no runtime header declares produced "
          f"{sorted(entries)}")
    check(entries["not_a_runtime_entry"]["signature"] == "",
          f"the signature is {entries['not_a_runtime_entry']['signature']!r}; "
          f"a header that does not declare the name has nothing to quote")
    check(entries["not_a_runtime_entry"]["symbol"] == "not_a_runtime_entry",
          "and the bind spelling is still the C name the library exports")


# ── 3. the Mach-O path did not move ──────────────────────────────────────────

def test_macho_manifest_is_unchanged(tmpdir):
    """The Mach-O manifest is exactly what the old code computed.

    `runtime_manifest` used to iterate `sorted(macho_dylib_exports(path))` and
    map each name through `_c_export_name`. The expected exports list below is
    that computation, written out here rather than calling the new helper, so
    the comparison is against the OLD algorithm and not against itself.
    """
    path = build_macho(tmpdir, "libprobe.dylib",
                       [{"symbol": "mojo_probe",
                         "entry": ML.TEXT_BASE + 16}])
    check(B._container_family(path) == "macho",
          f"the fixture is {B._container_family(path)}, not Mach-O")
    trie = B.macho_dylib_exports(path)
    check("_mojo_probe" in trie,
          f"the fixture's trie carries {sorted(trie)}, not the dyld spelling "
          f"of mojo_probe")
    abi = B.M.runtime_abi()
    expected = []
    for macho_name in sorted(trie):
        name = B._c_export_name(macho_name)
        if name is None:
            continue
        entry = abi.get(name)
        expected.append({
            "module": "mojo_runtime",
            "name": name,
            "symbol": name,
            "arity": None,
            "signature": entry["signature"] if entry else "",
            "kind": 0,
        })
    _manifest, payload = manifest_exports(path)
    # `write_dylib_manifest` normalizes each entry with the module-library keys
    # a runtime export has no value for (`call`, `declaration`, ...), so the
    # comparison is over the keys the OLD computation filled in -- which is
    # what "the Mach-O manifest did not change" means.
    got = [{k: e[k] for k in expected[0]} for e in payload["exports"]] \
        if payload["exports"] else []
    check(got == expected,
          f"the Mach-O manifest changed:\n  got      {got}\n"
          f"  expected {expected}")
    check(payload["install_name"] == "@rpath/libprobe.dylib",
          f"install_name is {payload['install_name']!r}")


# ── 4. an empty ELF table is an empty manifest, not an error ─────────────────

def test_empty_elf_exports_is_an_empty_manifest(tmpdir):
    """An ELF object that defines nothing exports nothing -- and says so."""
    path = build_elf(tmpdir, "libempty.so", [], namespace=True)
    check(elf.elf_dylib_exports(path) == {},
          "the fixture exports symbols, so this case is not about an empty "
          "table")
    _manifest, payload = manifest_exports(path)
    check(payload["exports"] == [],
          f"an ELF library with no exports produced {payload['exports']}")
    # The Mach-O reader's refusal stays where it was: an empty trie there is a
    # build that lost its API, and `macho_dylib_exports` still says so.
    empty_macho = build_macho(tmpdir, "libempty.dylib", [])
    try:
        B.runtime_manifest(empty_macho)
    except B.FormalBuildError as e:
        check("exports nothing" in str(e),
              f"the Mach-O refusal no longer names the empty export table: "
              f"{str(e)[:300]}")
    else:
        raise TestFailure(
            "an empty Mach-O dylib produced a manifest; the Mach-O reader's "
            "refusal was removed")


# ── 5. a gnu-hash-only ELF object ────────────────────────────────────────────

def test_gnu_hash_only_elf_exports_are_read(tmpdir):
    """An ELF `.so` with no `DT_HASH` yields its exports through the GNU table.

    This is the shape `gcc -shared` produces on a Linux host whose linker
    defaults to `--hash-style=gnu`, and therefore the shape
    `runtime_manifest` is handed for the real runtime library there. A
    reader that derives the `.dynsym` count only from a SysV `DT_HASH`
    finds no such entry; the manifest must instead carry the exports,
    spelled as C names, from the GNU table's own chain.
    """
    path = build_gnu_hash_only_elf(
        tmpdir, "libgnu.so", ["mojo_probe", "not_a_runtime_entry"])
    check("mojo_probe" in elf.elf_dylib_exports(path),
          "the fixture does not define mojo_probe in its .dynsym, so the "
          "manifest assertion below would be about the wrong thing")
    _manifest, payload = manifest_exports(path)
    entries = _ports(payload)
    check(sorted(entries) == ["mojo_probe", "not_a_runtime_entry"],
          f"a gnu-hash-only ELF object produced exports {sorted(entries)}")
    check(entries["mojo_probe"]["symbol"] == "mojo_probe",
          f"the export's symbol is {entries['mojo_probe']['symbol']!r}")
    check(payload["install_name"] == "@rpath/libgnu.so",
          f"install_name is {payload['install_name']!r}")


def test_gnu_hash_only_elf_with_no_hashed_symbols(tmpdir):
    """A GNU table whose buckets are all zero still yields the exports.

    `symoffset` is then the whole `.dynsym` count (every symbol sits
    below the hashed range), so deriving the count from the table must
    answer `symoffset` rather than stop at the first symbol -- a reader
    that treated an all-zero bucket array as an empty table would
    manifest a library that exports nothing.
    """
    names = ["mojo_probe", "mojo_strlen", "not_a_runtime_entry"]
    path = build_gnu_hash_only_elf(tmpdir, "libgnuempty.so", names,
                                   hashed=False)
    check(all(n in elf.elf_dylib_exports(path) for n in names),
          "the fixture does not define its symbols in .dynsym, so the "
          "manifest assertion below would be about the wrong thing")
    _manifest, payload = manifest_exports(path)
    check(sorted(_ports(payload)) == sorted(names),
          f"an unhashed gnu-hash ELF object produced "
          f"{sorted(_ports(payload))}")


TESTS = (
    ("a host-built probe library yields its export under the C name",
     test_host_built_probe),
    ("an ELF object's exports are read and named as C",
     test_elf_exports_are_read_and_named_as_c),
    ("mangled exports are still filtered out of an ELF manifest",
     test_elf_mangled_exports_are_still_filtered),
    ("an ELF export no runtime header declares is still listed",
     test_elf_export_no_header_declares_is_still_listed),
    ("the Mach-O manifest is unchanged",
     test_macho_manifest_is_unchanged),
    ("an ELF object with no exports yields an empty manifest, no error",
     test_empty_elf_exports_is_an_empty_manifest),
    ("a gnu-hash-only ELF object's exports are read through DT_GNU_HASH",
     test_gnu_hash_only_elf_exports_are_read),
    ("a gnu-hash-only ELF object with no hashed symbols yields its exports",
     test_gnu_hash_only_elf_with_no_hashed_symbols),
)


def main():
    passed = failed = 0
    with tempfile.TemporaryDirectory(prefix="formal-elf-manifest-") as tmpdir:
        for name, fn in TESTS:
            try:
                fn(tmpdir)
            except TestFailure as e:
                failed += 1
                print(f"  FAIL  {name}\n        {e}")
                continue
            except Exception as e:                       # noqa: BLE001
                failed += 1
                print(f"  ERROR {name}\n        {type(e).__name__}: {e}")
                continue
            passed += 1
            print(f"  PASS  {name}")
    print(f"\nformal runtime manifest (ELF): PASS={passed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

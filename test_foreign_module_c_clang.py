#!/usr/bin/env python3
"""The C a module emits must compile with Apple clang for a FOREIGN Darwin arch.

Every host and self-hosted build drives gcc with `-fgimple` and the
bare-variadic `(...)` declarations/definitions that mode requires. Apple clang
is the only driver on this host that targets the other Darwin arch, and it
needs the other spelling: it rejects `(...)` ("ISO C requires a named parameter
before '...'") and accepts the unprototyped `()`. `module_gen.
dual_spell_variadic_decls` therefore emits each such line twice under
`#if defined(__clang__)`/`#else`, and `build_stdlib_dylib.clang_module_flags`
is the ONE definition of the flag set that compiles it (no `-fgimple`,
`-D__GIMPLE=`, `-std=gnu17` — `()` must mean "unprototyped", not C23's zero
parameters). This file pins all of that:

1. clang tier — the fixture module's C (a struct, so the `__GIMPLE`-tagged
   `_alloc_*` body is exercised, plus ctor/util stub declarations and a weak
   "unavailable in compiled mode" definition) compiles with
   `/usr/bin/clang -arch <foreign>` into a real foreign Mach-O object that
   DEFINES the module's exported functions.
2. gcc tier — the same C still compiles for the host with `find_gcc()` and
   `_OBJ_FLAGS`, so the clang spelling did not cost the host path anything.
3. declaration-block tier — the emitted stub/import declaration blocks are
   extracted and compiled standalone under BOTH compilers. No runtime header
   is involved, so this pin holds even if the runtime side regresses; it also
   asserts the exact `#if defined(__clang__)`/`#else` shape AND that the gcc
   branch is the unmodified pre-clang declaration text (the clang twin with
   `()` in place of `(...)`).

Run:

    python3 tools/memslot.py --gb 8 --label foreign-module-c -- \\
        python3 test_foreign_module_c_clang.py
"""
import os
import platform
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_stdlib_dylib as B

PASS, FAIL = [], []


def check(name, cond):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name)


CLANG = shutil.which('clang') or '/usr/bin/clang'

_HERE = os.path.dirname(os.path.abspath(__file__))
_HOST = B.normalize_arch(None)
_FOREIGN = 'x86_64' if _HOST == 'arm64' else 'arm64' if _HOST == 'x86_64' else ''


def _defined_symbols(path):
    """Global defined symbols of a Mach-O object/dylib (`nm -gU`)."""
    r = subprocess.run(['nm', '-gU', path], capture_output=True, text=True)
    if r.returncode != 0:
        return set()
    out = set()
    for line in r.stdout.splitlines():
        line = line.rstrip()
        if line and not line.endswith(':'):
            out.add(line.split()[-1])
    return out


def _run(argv):
    return subprocess.run(argv, capture_output=True, text=True)


# A module with a struct (its construction emits the `__GIMPLE`-tagged
# `_alloc_<struct>` body clang must accept without `-fgimple`), ctor-using
# code (the builtin-ctor/util stub declaration tables), and a call to a name
# nothing defines (the weak "unavailable in compiled mode" DEFINITION, whose
# variadic parameter list clang also rejects).
FIXTURE = (
    'struct Point:\n'
    '    var x: Int\n'
    '    var y: Int\n'
    '\n'
    '    def __init__(out self, x: Int, y: Int):\n'
    '        self.x = x\n'
    '        self.y = y\n'
    '\n'
    '    def total(self) -> Int:\n'
    '        return self.x + self.y\n'
    '\n'
    '\n'
    'def make_point(x: Int, y: Int) -> Int:\n'
    '    var p = Point(x, y)\n'
    '    return p.total()\n'
    '\n'
    '\n'
    'def calls_unavailable(x: Int) -> Int:\n'
    '    return unavailable_helper(x, 2)\n'
)

# The emitted builtin-ctor block, verbatim: the shared stub/ctor guards the
# header has always used, the clang branch with the unprototyped `()`, and the
# gcc branch that is exactly the text emitted before the clang path existed.
STRING_CTOR_BLOCK = (
    '#ifndef _MOJO_STUB_String\n'
    '#ifndef _MOJO_CTOR_STRING\n'
    '#define _MOJO_CTOR_STRING\n'
    '#if defined(__clang__)\n'
    'int64_t String();\n'
    '#else\n'
    'int64_t String(...);\n'
    '#endif\n'
    '#endif\n'
    '#endif\n'
)


def _extract_dual_decl_blocks(c_text):
    """Every emitted `(...)` declaration block, and the number of lines that
    carry `(...);` but are NOT inside one (must be zero).

    The expected block shape is fixed here on purpose — a declaration line is
    valid only as the `#else` branch of the 5-line block, with its clang twin
    (same line, `()` instead of `(...)`) between `#if defined(__clang__)` and
    `#else`. That is what makes "the gcc branch is the exact pre-clang text"
    checkable without a golden whole-file dump.
    """
    lines = c_text.split('\n')
    blocks, loose = [], 0
    for i, line in enumerate(lines):
        if '(...);' not in line:
            continue
        if (i >= 3 and i + 1 < len(lines)
                and lines[i - 3] == '#if defined(__clang__)'
                and lines[i - 2] == line.replace('(...)', '()')
                and lines[i - 1] == '#else'
                and lines[i + 1] == '#endif'):
            blocks.append('\n'.join(lines[i - 3:i + 2]))
        else:
            loose += 1
    return blocks, loose


if platform.system() != 'Darwin' or not _FOREIGN or not os.path.exists(CLANG):
    print('SKIP: compiling the emitted module C for a foreign Darwin arch needs '
          'a Darwin host with clang (platform is %s, foreign arch %r)'
          % (platform.system(), _FOREIGN or None))
    print('0 passed, 0 failed (skipped)')
    sys.exit(0)

with tempfile.TemporaryDirectory(prefix='p9_foreign_module_c_') as td:
    src_path = os.path.join(td, 'p9_foreign.mojo')
    with open(src_path, 'w') as f:
        f.write(FIXTURE)
    c_text = B.compile_module_to_c(
        FIXTURE, src_path, 'p9_foreign', linkable=False)
    c_path = os.path.join(td, 'p9_foreign.c')
    with open(c_path, 'w') as f:
        f.write(c_text)

    # The fixture really does exercise both obstacles: its struct emits the
    # __GIMPLE-tagged allocator, and the unknown call emits the weak variadic
    # definition.
    check('the fixture emits a __GIMPLE-tagged _alloc_* body',
          '__GIMPLE static Point * _alloc_Point' in c_text)
    check('the fixture emits a weak variadic stub definition',
          '(...) {' in c_text)

    # ── tier 1: clang, foreign arch ──────────────────────────────────────────
    obj_path = os.path.join(td, 'p9_foreign.o')
    r = _run([CLANG, *B.clang_module_flags(_FOREIGN), '-c', c_path,
              '-o', obj_path])
    check('the module C compiles with clang for %s' % _FOREIGN,
          r.returncode == 0)
    if r.returncode != 0:
        print(r.stderr[-4000:])
    if r.returncode == 0:
        fout = _run(['file', obj_path]).stdout
        check('clang emitted a %s Mach-O object' % _FOREIGN,
              'Mach-O' in fout and _FOREIGN in fout)
        syms = _defined_symbols(obj_path)
        check('the %s object defines the struct method' % _FOREIGN,
              '_p9_foreign_Point_total' in syms)
        check('the %s object defines the struct constructor' % _FOREIGN,
              '_p9_foreign_Point___init__' in syms)
        check('the %s object defines the module free function' % _FOREIGN,
              any(s.startswith('_p9_foreign_make_point') for s in syms))

    # ── tier 2: gcc, host (the path every ordinary build takes) ──────────────
    r = _run([B.find_gcc(), *B._OBJ_FLAGS, '-fsyntax-only', c_path])
    check('the same C still compiles with the host gcc and _OBJ_FLAGS',
          r.returncode == 0)
    if r.returncode != 0:
        print(r.stderr[-4000:])

    # ── tier 3: the declaration blocks alone, under BOTH compilers ───────────
    check('the emitted builtin-ctor declaration block has the pinned shape',
          STRING_CTOR_BLOCK in c_text)
    blocks, loose = _extract_dual_decl_blocks(c_text)
    check('every emitted (...) declaration is inside a dual-spelling block',
          loose == 0)
    check('the declaration block covers the ctor/import stub tables',
          len(blocks) >= 40)
    if blocks and loose == 0:
        uniq = []
        for b in blocks:
            if b not in uniq:
                uniq.append(b)
        decl_file = os.path.join(td, 'decls.c')
        with open(decl_file, 'w') as f:
            f.write('#include <stdint.h>\n\n' + '\n'.join(uniq) + '\n')
        r = _run([CLANG, *B.clang_module_flags(_FOREIGN), '-fsyntax-only',
                  decl_file])
        check('the declaration block compiles standalone under clang',
              r.returncode == 0)
        if r.returncode != 0:
            print(r.stderr[-4000:])
        r = _run([B.find_gcc(), *B._OBJ_FLAGS, '-fsyntax-only', decl_file])
        check('the declaration block compiles standalone under gcc',
              r.returncode == 0)
        if r.returncode != 0:
            print(r.stderr[-4000:])

print("%d passed, %d failed" % (len(PASS), len(FAIL)))
sys.exit(1 if FAIL else 0)

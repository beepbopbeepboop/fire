"""Regression pin: a libc-named Mojo wrapper (`std.sys._libc`'s `dup`/`dup2`)
imported into a per-file TU must be called under its MANGLED home symbol,
never the unmangled `_safe_name` base (`mojo_dup`).

Measured defect (a20n503): in `std/io/io.mojo`'s per-file compile the call
emitted `mojo_dup (...)` (and a `_funcptr_mojo_dup` value slot) while the
extern was pinned to libc `extern int dup (int);` and the definition in the
`std.sys._libc` TU is `int64_t std_sys__libc_mojo_dup_9f63a2 (int64_t)` —
three spellings for one function, of which the call's is defined nowhere.
Every exe linking the stdlib dylib aborted pre-main:
`dyld: symbol not found in flat namespace '_mojo_dup'`.

Two halves conspired, both fixed:
- `_func_mangleable` returned False at its `_LIBC_DECLARED` short-circuit
  before the signature tier could recognise the imported wrapper (in a
  per-file TU the home-param tiers are unpopulated: no `_register_sym`
  snapshot ran).
- The `_NEEDS_SELF_EXTERN` libc pin in `emit_infra` overwrote the recorded
  param types with `['int']`, so even a mangled name would hash suffix
  `_0197ef` against the definition's `_9f63a2` (from `['int64_t']`).

This test compiles the real defining TU and the two real importer TUs
per-file (the dylib's own compile path) and requires call, extern and
definition to agree on the mangled symbol — and no bare `mojo_dup (` call
or funcptr slot anywhere.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import module_loader  # noqa: E402
from build_stdlib_dylib import compile_module_to_c  # noqa: E402

_STDLIB = module_loader.STDLIB_PATH

_BARE_ORPHAN = re.compile(r'\bmojo_dup2?\s*\(')
_BARE_FUNCPTR = re.compile(r'_funcptr_mojo_dup2?\b(?![_\w])')


def _compile(relpath, module_name):
    path = os.path.join(_STDLIB, *relpath.split('/'))
    assert os.path.exists(path), f"host Mojo stdlib module missing: {path}"
    with open(path) as f:
        src = f.read()
    return compile_module_to_c(src, path, module_name)


def test_libc_dup_wrapper_definition_and_importers_agree():
    # Definition TU: the mangled symbols at the export types.
    libc_c = _compile('std/sys/_libc.mojo', 'std.sys._libc')
    assert 'int64_t std_sys__libc_mojo_dup_9f63a2 (int64_t oldfd)' in libc_c, \
        'dup definition not emitted under its mangled symbol'
    assert 'int64_t std_sys__libc_mojo_dup2_2dbb98 (int64_t oldfd, int64_t newfd)' \
        in libc_c, 'dup2 definition not emitted under its mangled symbol'

    # Importer TU 1 (`std/io/io.mojo` calls imported `dup`): mangled extern
    # at the definition's types, mangled call, no orphan spelling.
    io_c = _compile('std/io/io.mojo', 'std.io.io')
    assert 'extern int64_t std_sys__libc_mojo_dup_9f63a2 (int64_t oldfd);' in io_c, \
        'io TU: imported dup extern is not the mangled definition prototype'
    assert 'std_sys__libc_mojo_dup_9f63a2 (' in io_c, \
        'io TU: imported dup call does not name the mangled definition'
    assert not _BARE_ORPHAN.search(io_c), \
        'io TU: bare mojo_dup call (the dyld flat-namespace orphan)'
    assert not _BARE_FUNCPTR.search(io_c), \
        'io TU: bare _funcptr_mojo_dup value slot'

    # Importer TU 2 (`std/testing/assert_aborts.mojo` calls imported
    # `dup2`): the twin.
    ab_c = _compile('std/testing/assert_aborts.mojo',
                    'std.testing.assert_aborts')
    assert 'extern int64_t std_sys__libc_mojo_dup2_2dbb98 (int64_t oldfd, int64_t newfd);' \
        in ab_c, 'assert_aborts TU: imported dup2 extern is not mangled'
    assert 'std_sys__libc_mojo_dup2_2dbb98 (' in ab_c, \
        'assert_aborts TU: imported dup2 call does not name the definition'
    assert not _BARE_ORPHAN.search(ab_c), \
        'assert_aborts TU: bare mojo_dup2 call (the dyld orphan)'


if __name__ == "__main__":
    test_libc_dup_wrapper_definition_and_importers_agree()
    print("OK")

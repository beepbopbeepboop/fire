#!/usr/bin/env python3
"""`monomorphize.instantiate(..., arch=...)` must build for the TARGET arch.

Before this, `instantiate` compiled every elaborated generic instance with
`_OBJ_FLAGS` and keyed it without any architecture, so a foreign-arch request
was served the host's object from the CAS (or, on a miss, built for the host).
Nothing passes `arch` yet (part 2 of CODEGEN_cross_arch_dylib_generic_instances
does), so the contract pinned here is:

  * `arch=None` and the host arch produce EXACTLY the no-arch key and argv, so
    no existing instantiation is invalidated;
  * a foreign arch produces a DIFFERENT key, and its object compile carries
    `-arch <arch>`;
  * off Darwin a foreign arch is refused, not silently built for the host.

No gcc is run: `subprocess.run` is replaced inside `monomorphize`, the object
compile's `-o` file is written by the fake, and every argv is recorded. The CAS
is a fresh directory so no earlier run can serve a hit.

Run: python3 test_monomorph_arch_key.py
"""
import os
import platform
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Fresh CAS before `cas` reads GMOJO_HOME at import time.
os.environ['GMOJO_HOME'] = tempfile.mkdtemp(prefix='monoarch_home_')

import cas  # noqa: E402
import monomorphize as mm  # noqa: E402
import build_stdlib_dylib as bsd  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=''):
    (PASS if cond else FAIL).append(name)
    print(('PASS ' if cond else 'FAIL ') + name + (f'  [{detail}]' if detail and not cond else ''))


_TEMPLATE = 'fn arch_key_probe[T](x: T) -> T:\n    return x\n'

_compile_argvs = []
_real_run = subprocess.run


def _fake_run(argv, *a, **kw):
    argv = list(argv)
    if '-c' in argv and '-o' in argv:
        _compile_argvs.append(argv)
        out = argv[argv.index('-o') + 1]
        with open(out, 'wb') as f:
            f.write(b'\x7fELF-fake')
    return subprocess.CompletedProcess(argv, 0, '', '')


_recorded_keys = []
_real_key = cas.instantiation_key


def _record_key(*a, **kw):
    k = _real_key(*a, **kw)
    _recorded_keys.append(k)
    return k


def _instantiate(arch):
    """Run instantiate once; return (key, compile argvs it produced)."""
    del _compile_argvs[:]
    del _recorded_keys[:]
    if arch is None:
        mm.instantiate(_TEMPLATE, {'T': 'Int64'})
    else:
        mm.instantiate(_TEMPLATE, {'T': 'Int64'}, arch=arch)
    return (_recorded_keys[-1] if _recorded_keys else None), list(_compile_argvs)


def main():
    subprocess.run = _fake_run
    cas.instantiation_key = _record_key
    try:
        host = bsd.normalize_arch(None)
        foreign = 'arm64' if host == 'x86_64' else 'x86_64'

        key_none, argv_none = _instantiate(None)
        check('no-arch instantiate computes a key', key_none is not None)
        check('no-arch object compile has no -arch flag',
              argv_none and all('-arch' not in a for a in argv_none),
              str(argv_none))
        check('no-arch object compile uses the unchanged host flags',
              argv_none and all(
                  tuple(a[1:1 + len(mm._OBJ_FLAGS)]) == mm._OBJ_FLAGS
                  for a in argv_none),
              str(argv_none))

        key_host, _ = _instantiate(host)
        check('host-arch key equals the no-arch key (no invalidation)',
              key_host == key_none, f'{key_host} vs {key_none}')

        if platform.system() == 'Darwin':
            key_foreign, argv_foreign = _instantiate(foreign)
            check('foreign-arch key differs from the no-arch key',
                  key_foreign is not None and key_foreign != key_none,
                  f'{key_foreign} vs {key_none}')
            check('foreign-arch object compile carries -arch <arch>',
                  argv_foreign and any(
                      any(a[i] == '-arch' and a[i + 1] == foreign
                          for i in range(len(a) - 1))
                      for a in argv_foreign),
                  str(argv_foreign))
        else:
            refused = False
            try:
                _instantiate(foreign)
            except ValueError:
                refused = True
            check('off Darwin a foreign arch is refused, not built for the host',
                  refused)
    finally:
        subprocess.run = _real_run
        cas.instantiation_key = _real_key

    print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())

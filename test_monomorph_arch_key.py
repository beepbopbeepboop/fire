#!/usr/bin/env python3
"""`monomorphize.instantiate`/`compile_fn` must build for the TARGET arch.

Before `arch` existed, every elaborated generic instance (and every overload
instance built by `compile_fn`) was compiled with the host driver and
`_OBJ_FLAGS`, and keyed without any architecture: a foreign-arch request was
served the host's object from the CAS (or, on a miss, built for the host). This
pins the measured contract:

  * `arch=None` and the host arch produce EXACTLY the no-arch key and argv, so
    no existing instantiation is invalidated;
  * a foreign arch selects a driver MEASURED to emit it (`gimple_driver_for`),
    folds that driver and the target flags into the CAS key, and reads the
    emitted object's arch back before it can be published — the object either
    really is for that arch (`arches_of`) or the call raises with the arch named,
    never a host object under a foreign key;
  * a driver that accepts `-arch` and ignores it is caught by the read-back
    (the `liar` case below), and nothing is published for it;
  * `compile_fn` follows the same contract (an overload body is an object on the
    dylib's link line too);
  * off Darwin a foreign arch is refused, not silently built for the host.

The compiles are real (a 1-line template / overload is cheap): a fake
subprocess could not answer what architecture the artifact actually is, and the
read-back is the half of the contract this file exists to pin. A `SKIP ...` line
is printed, never a silent pass, where a branch cannot be exercised on this
host.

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


_TEMPLATE = 'def arch_key_probe[T](x: T) -> T:\n    return x\n'
_FN = 'def cf_probe(x: Int64) -> Int64:\n    return x\n'

_compile_argvs = []
_real_run = subprocess.run


def _recording_run(argv, *a, **kw):
    """Record every `-c -o` argv (probe and object compiles) and really run it."""
    argv = list(argv)
    if '-c' in argv and '-o' in argv:
        _compile_argvs.append(argv)
    return _real_run(argv, *a, **kw)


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
        result = mm.instantiate(_TEMPLATE, {'T': 'Int64'})
    else:
        result = mm.instantiate(_TEMPLATE, {'T': 'Int64'}, arch=arch)
    return (result, _recorded_keys[-1] if _recorded_keys else None,
            list(_compile_argvs))


def _compile_fn(arch):
    del _compile_argvs[:]
    del _recorded_keys[:]
    if arch is None:
        result = mm.compile_fn(_FN)
    else:
        result = mm.compile_fn(_FN, arch=arch)
    return (result, _recorded_keys[-1] if _recorded_keys else None,
            list(_compile_argvs))


def _flag_pairs_flags(argv):
    return tuple(argv[1:1 + len(mm._OBJ_FLAGS)]) == mm._OBJ_FLAGS


def _driver_would_lie(gcc, arch):
    """Does `gcc` accept the target flag and still emit the host arch?

    This is the measured failure mode the read-back exists for (`gcc-mp-15`
    warns that `-arch x86_64` is ignored and emits arm64, exit 0). It is
    measured here rather than assumed, because on a host whose configured
    driver really targets `arch` there is no liar to pin and the branch is
    skipped instead of failing.
    """
    with tempfile.TemporaryDirectory(prefix='monoarch_probe_') as td:
        src = os.path.join(td, 'probe.c')
        out = os.path.join(td, 'probe.o')
        with open(src, 'w') as f:
            f.write('int monoarch_probe(void) { return 0; }\n')
        proc = _real_run([gcc, *mm._OBJ_FLAGS, *bsd.arch_flags(arch),
                          '-c', '-o', out, src], capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(out):
            return False
        return arch not in bsd.arches_of(out)


def main():
    subprocess.run = _recording_run
    cas.instantiation_key = _record_key
    try:
        host = bsd.normalize_arch(None)
        foreign = 'arm64' if host == 'x86_64' else 'x86_64'
        gcc = mm.find_gcc()

        # ── Host / no-arch paths: unchanged driver, flags and key. ──────────
        _tc = getattr(mm, '_object_toolchain', None)
        check('the host instance toolchain is exactly gcc + _OBJ_FLAGS + _CPP_FLAGS',
              _tc is not None
              and _tc(gcc, None) == (gcc, mm._OBJ_FLAGS, mm._CPP_FLAGS))

        (res_none, key_none, argv_none) = _instantiate(None)
        check('no-arch instantiate computes a key', key_none is not None)
        check('no-arch instantiate returns an object',
              res_none[1] is not None)
        check('no-arch object compile has no -arch flag',
              argv_none and all('-arch' not in a for a in argv_none),
              str(argv_none))
        check('no-arch object compile uses the unchanged host flags',
              argv_none and all(_flag_pairs_flags(a) for a in argv_none),
              str(argv_none))
        if res_none[1] is not None:
            check('no-arch object is really the host arch',
                  host in bsd.arches_of(res_none[1]),
                  str(bsd.arches_of(res_none[1])))

        (_, key_host, _) = _instantiate(host)
        check('host-arch key equals the no-arch key (no invalidation)',
              key_host == key_none, f'{key_host} vs {key_none}')

        # The overload-instance call site in `elaborate.py` is the other
        # producer of instance objects: it must hand the elaborator's target to
        # `compile_fn`, or a foreign dylib carries host-arch overload bodies.
        import elaborate  # noqa: E402
        _overload_src = ('def pick(x: Int64) -> Int64:\n    return x\n'
                         '\n'
                         'def pick(x: Int32) -> Int64:\n    return 1\n')
        _real_compile_fn = mm.compile_fn
        try:
            for want, check_name in (
                    ('x86_64', 'the overload-instance compile_fn call carries '
                               'the elaborator arch'),
                    (None, 'a no-arch elaborator passes arch=None to compile_fn')):
                seen = []

                def _recording_compile_fn(fn_src, gcc=None, prelude_text='',
                                          arch=None, _seen=seen):
                    _seen.append(arch)
                    return None, False

                mm.compile_fn = _recording_compile_fn
                info = elaborate.Elaborator(arch=want).elaborate_overload_call(
                    _overload_src, 'pick', ['int64_t'])
                check(check_name, bool(info) and seen == [want],
                      f'info={info!r} archs={seen!r}')
        finally:
            mm.compile_fn = _real_compile_fn

        (cf_none, cfkey_none, cfargv_none) = _compile_fn(None)
        try:
            (cf_host, cfkey_host, cfargv_host) = _compile_fn(host)
        except TypeError as e:
            cf_host, cfkey_host, cfargv_host = (None, None, [])
            check('compile_fn accepts an arch (host spelling)', False, str(e))
        check('no-arch compile_fn builds an object', cf_none[0] is not None)
        check('compile_fn host-arch key equals the no-arch key',
              cfkey_host == cfkey_none, f'{cfkey_host} vs {cfkey_none}')
        check('compile_fn object compile uses the unchanged host flags',
              cfargv_none and all(_flag_pairs_flags(a) for a in cfargv_none),
              str(cfargv_none))
        if cf_none[0] is not None:
            check('compile_fn object is really the host arch',
                  host in bsd.arches_of(cf_none[0]),
                  str(bsd.arches_of(cf_none[0])))

        # ── The foreign target: foreign object or a refusal naming it. ──────
        if platform.system() != 'Darwin' or host not in ('arm64', 'x86_64'):
            refused = False
            for call in (lambda: mm.instantiate(_TEMPLATE, {'T': 'Int64'},
                                                arch=foreign),
                         lambda: mm.compile_fn(_FN, arch=foreign)):
                try:
                    call()
                except ValueError as e:
                    refused = foreign in str(e)
                    if not refused:
                        break
            check('off Darwin a foreign arch is refused, not built for the host',
                  refused)
        else:
            try:
                (res_f, key_f, argv_f) = _instantiate(foreign)
            except (bsd.ArchError, TypeError) as e:
                check('a foreign instantiation yields a foreign object or refuses '
                      'naming the target',
                      foreign in str(e), str(e))
                check('the foreign instantiation refusal comes before any object '
                      'is published',
                      not _recorded_keys or cas.lookup(_recorded_keys[0], '.o') is None)
            else:
                obj_f = res_f[1]
                check('a foreign instantiation yields a foreign object or refuses '
                      'naming the target',
                      obj_f is not None and foreign in bsd.arches_of(obj_f),
                      str(bsd.arches_of(obj_f)) if obj_f else 'no object')
                check('the foreign-arch key differs from the no-arch key',
                      key_f is not None and key_f != key_none,
                      f'{key_f} vs {key_none}')

            try:
                (cf_f, cfkey_f, cfargv_f) = _compile_fn(foreign)
            except (bsd.ArchError, TypeError) as e:
                check('compile_fn yields a foreign object or refuses naming the target',
                      foreign in str(e), str(e))
                check('the compile_fn refusal comes before any object is published',
                      not _recorded_keys or cas.lookup(_recorded_keys[0], '.o') is None)
            else:
                obj_cf = cf_f[0]
                check('compile_fn yields a foreign object or refuses naming the target',
                      obj_cf is not None and foreign in bsd.arches_of(obj_cf),
                      str(bsd.arches_of(obj_cf)) if obj_cf else 'no object')
                check('the compile_fn foreign-arch key differs from the no-arch key',
                      cfkey_f is not None and cfkey_f != cfkey_none,
                      f'{cfkey_f} vs {cfkey_none}')

            # ── The read-back catch: a driver that accepts -arch and ignores it.
            if _driver_would_lie(gcc, foreign):
                _real_driver_for = bsd.gimple_driver_for
                bsd.gimple_driver_for = lambda arch, gcc=None: mm.find_gcc()
                try:
                    for what, call in (
                            ('instantiate', lambda: mm.instantiate(
                                _TEMPLATE, {'T': 'Int64'}, arch=foreign)),
                            ('compile_fn', lambda: mm.compile_fn(
                                _FN, arch=foreign))):
                        del _recorded_keys[:]
                        try:
                            result = call()
                        except (bsd.ArchError, TypeError) as e:
                            check(f'a lying driver is caught by the read-back for '
                                  f'{what} and the target is named',
                                  foreign in str(e), str(e))
                            check(f'nothing is published under the key for {what}',
                                  not _recorded_keys
                                  or cas.lookup(_recorded_keys[0], '.o') is None)
                        else:
                            obj = result[1] if what == 'instantiate' else result[0]
                            check(f'a lying driver is caught by the read-back for '
                                  f'{what} and the target is named', False,
                                  f'returned object for '
                                  f'{bsd.arches_of(obj) if obj else "None"}')
                finally:
                    bsd.gimple_driver_for = _real_driver_for
            else:
                print(f'SKIP the read-back refusal: {gcc} really targets '
                      f'{foreign}, so there is no lying driver on this host to '
                      f'pin the catch against')
    finally:
        subprocess.run = _real_run
        cas.instantiation_key = _real_key

    print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())

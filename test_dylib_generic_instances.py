#!/usr/bin/env python3
"""A generic FREE FUNCTION instantiated only by another module must get a
definition in the dylib, under the exact symbol the caller references.

Every module in the dylib is compiled ALONE, so a generic a module merely
declares has no concrete signature there and is never emitted. A caller in
another module whose call the elaborator cannot bind (its argument's C type is
an erased word, not a type it can name) falls back to the text-scan ERASED
signature — `p9_gena_poke_2dbb98` for `def poke[T](p: MutPointer[T, _], ...)` —
and nothing defined that symbol. The dylib then left it undefined and every
client silently fell back to source for it (the "generic free function
instantiated only by another module" class of the stdlib-dylib
lazy-undefined-references bug; this file pins its fix).

`build_stdlib_dylib._generic_instance_requests` closes it: it reads each
caller OBJECT's references (`nm -u`) and recompiles the DEFINING module once
with the requested instances appended, emitted under the caller's own symbol in
the defining module's own translation unit.

Also pins the two safety rules: a module that only DECLARES a generic (nobody
asks for an instance) still emits nothing for it and the dylib loads, and an
AMBIGUOUS same-name request is declined rather than resolved by source order.

And pins the OTHER route (case 2b): a call the elaborator CAN bind names a
concrete instantiation, which `monomorphize` compiles into its own CAS object.
That object must be on the dylib's link line; otherwise the dylib carries the
caller's `extern` and no definition, and every client that uses it fails with
`undefined reference to <mangled instance>` — the `@inline(.always)`
`polynomial_evaluate` failure in `std/math/math.mojo`. The test's own cold path
is compiled first so `build` takes the CAS-HIT path, which is the half that
reads the published instance-object sidecar.
"""
import os
import platform
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_stdlib_dylib as B
from gimple_codegen import GimpleGen

PASS, FAIL = [], []


def check(name, cond):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def _nm(argv):
    r = subprocess.run(argv, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("%s failed: %s" % (' '.join(argv), r.stderr))
    out = set()
    for line in r.stdout.splitlines():
        line = line.rstrip()
        if line and not line.endswith(':'):
            out.add(line.split()[-1])
    return out


# The definer declares `poke[T]` with its type parameter inside a pointer, so a
# call argument's C type (`int64_t` — MutPointer is erased) cannot bind T. The
# caller therefore names the erased signature.
GENA = (
    'def poke[T: AnyType](p: MutPointer[T, _], n: Int) -> Int:\n'
    '    return n\n'
)
GENB = (
    'from .p9_gena import poke\n'
    '\n'
    '\n'
    'def use(p: MutPointer[Int, _]) -> Int:\n'
    '    return poke(p, 3)\n'
)
SYMBOL = 'p9_gena_poke_2dbb98'


def _write(td):
    a = os.path.join(td, 'p9_gena.mojo')
    c = os.path.join(td, 'p9_genb.mojo')
    with open(a, 'w') as f:
        f.write(GENA)
    with open(c, 'w') as f:
        f.write(GENB)
    return a, c


with tempfile.TemporaryDirectory(prefix='p9_generic_instances_') as td:
    gena, genb = _write(td)

    # 1. The PRE-PASS sees the request. This is the mechanism itself: the
    #    caller's object references the erased symbol and the definer's generic
    #    is indexed as its home, so the request comes back with an instance.
    ra = B._compile_module_job(gena, td, True)
    rb = B._compile_module_job(genb, td, True)
    req = B._generic_instance_requests([gena, genb], [ra, rb])
    got = req.get(gena, {})
    check('the caller\'s erased reference is a recognized generic-instance request',
          SYMBOL in got)
    if SYMBOL in got:
        check('the instance is a concrete definition of the template',
              ('def %s(' % SYMBOL) in got[SYMBOL]
              and 'poke[' not in got[SYMBOL].splitlines()[0])

    # 2. The dylib DEFINES it. This is the bug: before the pre-pass the symbol
    #    was in `nm -u` and nothing defined it.
    both = os.path.join(td, 'both.dylib')
    B.build([gena, genb], both, jobs=1)
    check('the two-module dylib defines the requested instance',
          ('_' + SYMBOL) in _nm(['nm', '-g', '-U', both]))
    check('the two-module dylib no longer references it undefined',
          ('_' + SYMBOL) not in _nm(['nm', '-u', both]))

    # 3. A module that only DECLARES the generic, with no caller in the link,
    #    still emits nothing for it — and the dylib still links and loads.
    only = os.path.join(td, 'definer_only.dylib')
    B.build([gena], only, jobs=1)
    check('a template nobody instantiates is not emitted',
          ('_' + SYMBOL) not in _nm(['nm', '-g', '-U', only]))
    from tools.stdlib_dylib_ratchet import unresolved_stdlib_refs, dylib_load_error
    check('the definer-only dylib loads', dylib_load_error(only) is None)
    check('the definer-only dylib references no undefined stdlib symbol',
          not unresolved_stdlib_refs(only))

# 2b. The OTHER route: a call the elaborator CAN bind. `poly[T: AnyType, //,
# coefficients: List[Int]]` deduces `T` from the argument and takes the comptime
# VALUE argument from the explicit bracket, so the caller names a CONCRETE
# instantiation (`poly_1_T_3_Int_12_coefficients_2_cs`): codegen emits an
# `extern` declaration and hands the body to `monomorphize.instantiate`, which
# compiles it into its own CAS object. That object must be on the dylib's link
# line. Before the fix it was not, so the dylib carried the declaration and no
# definition and every client's link failed with `undefined reference to
# poly_1_T_3_Int_12_coefficients_2_cs` — the real case is `std/math/math.mojo`'s
# four `@inline(.always)` `polynomial_evaluate` instances (the
# `undefined reference to polynomial_evaluate_...` class; the decorator is
# incidental, every elaborated generic instance took this route).
POLY = (
    '@inline(.always)\n'
    'def poly[T: AnyType, //, coefficients: List[Int]](x: T) -> T:\n'
    '    return x + coefficients[1]\n'
)
POLY_USE = (
    'from .p9_poly import poly\n'
    '\n'
    'comptime cs: List[Int] = [10, 20, 30]\n'
    '\n'
    '\n'
    'def use(x: Int) -> Int:\n'
    '    return poly[cs](x)\n'
)

with tempfile.TemporaryDirectory(prefix='p9_poly_instance_') as td:
    ppath = os.path.join(td, 'p9_poly.mojo')
    upath = os.path.join(td, 'p9_poly_use.mojo')
    with open(ppath, 'w') as f:
        f.write(POLY)
    with open(upath, 'w') as f:
        f.write(POLY_USE)
    # The caller is compiled FIRST on purpose: the instance object is then
    # already in the CAS and the `build` below takes the HIT path, reading the
    # published instance-object sidecar. A cold-only test would miss that half.
    ru = B._compile_module_job(upath, td, True)
    inst = sorted(s for s in _nm(['nm', '-u', ru[2]])
                  if 'poly_1_T_3_Int_12_coefficients' in s)
    check('the caller references a concrete monomorphized instance symbol',
          len(inst) == 1)
    if len(inst) == 1:
        sym = inst[0]
        withinst = os.path.join(td, 'poly_instance.dylib')
        B.build([upath, ppath], withinst, jobs=1)
        check('the dylib DEFINES the caller\'s concrete instance',
              sym in _nm(['nm', '-g', '-U', withinst]))
        check('the dylib does not leave the concrete instance undefined',
              sym not in _nm(['nm', '-u', withinst]))
        from tools.stdlib_dylib_ratchet import dylib_load_error
        check('the dylib carrying the generic instance loads',
              dylib_load_error(withinst) is None)

# 2c. The SAME route as 2b, for a FOREIGN Darwin arch. Before the fix the
# instance objects were dropped from the link line whenever the dylib's arch was
# not the host's ("built for the host toolchain"), so a cross-arch dylib carried
# the caller's `extern` and no definition. The objects are built for the target
# arch (monomorphize.instantiate takes `arch`), so they must link for every arch.
# The mangled name does not depend on the arch, so it is read from a host-arch
# compile of the caller, as in 2b.
#
# The probe is the SEAM `build()` actually uses (`_module_toolchain_for`, with
# the same explicit `find_gcc()` driver `build` passes), not
# `gimple_driver_for` directly: on a host with no foreign gimple driver the
# seam's measured clang fallback is what builds the foreign module and
# instance objects, so probing only the gimple driver would SKIP the case on
# exactly the hosts where the fallback is the mechanism under test.
if platform.system() != 'Darwin':
    print('SKIP case 2c: foreign-arch link is a Darwin question '
          '(platform is %s)' % platform.system())
else:
    _host = B.normalize_arch(None)
    _foreign = 'x86_64' if _host == 'arm64' else 'arm64'
    _probe_ok = True
    _probe_why = ''
    try:
        B._module_toolchain_for(_foreign, B.find_gcc())
    except B.ArchError as e:
        _probe_ok = False
        _probe_why = str(e)
    if not _probe_ok:
        # ArchError's text already names the arch and the driver; print it once.
        print('SKIP case 2c: %s' % _probe_why)
    else:
        with tempfile.TemporaryDirectory(prefix='p9_poly_foreign_') as td:
            ppath = os.path.join(td, 'p9_poly.mojo')
            upath = os.path.join(td, 'p9_poly_use.mojo')
            with open(ppath, 'w') as f:
                f.write(POLY)
            with open(upath, 'w') as f:
                f.write(POLY_USE)
            ru = B._compile_module_job(upath, td, True)
            inst = sorted(s for s in _nm(['nm', '-u', ru[2]])
                          if 'poly_1_T_3_Int_12_coefficients' in s)
            check('2c: the caller references a concrete monomorphized instance',
                  len(inst) == 1)
            if len(inst) == 1:
                sym = inst[0]
                fout = os.path.join(td, 'poly_foreign.dylib')
                B.build([upath, ppath], fout, jobs=1, arch=_foreign)
                check('2c: the %s dylib DEFINES the caller\'s concrete instance'
                      % _foreign,
                      sym in _nm(['nm', '-gU', fout]))
                check('2c: the %s dylib does not leave the instance undefined'
                      % _foreign,
                      sym not in _nm(['nm', '-u', fout]))

# 2d. The 2c decision WITHOUT a foreign toolchain. 2c SKIPs on any host whose
# foreign-arch GCC is absent, which is this one, so nothing else checks that a
# foreign-arch build puts the caller's generic-instance object on the link line.
# Here the foreign driver probe is replaced by the host driver (this only lets
# `build` reach the link; it does NOT claim the objects are foreign), the
# per-object arch check is a no-op, and the final link is stubbed: `_dylink`'s
# argv is recorded and a placeholder is written to the staged output. The
# placeholder must NOT reach the shared CAS under the real link key, so the
# publish is suppressed for the duration. The assertion is on the argv `build`
# hands to the link, not on a produced file. Runs on every Darwin host.
if platform.system() != 'Darwin':
    print('SKIP case 2d: foreign-arch link is a Darwin question '
          '(platform is %s)' % platform.system())
else:
    from unittest import mock
    _host = B.normalize_arch(None)
    _foreign = 'x86_64' if _host == 'arm64' else 'arm64'
    _real_gimple_driver_for = B.gimple_driver_for
    _real_run = subprocess.run
    _host_driver = B.find_gcc()
    with tempfile.TemporaryDirectory(prefix='p9_poly_foreign_link_') as td:
        ppath = os.path.join(td, 'p9_poly.mojo')
        upath = os.path.join(td, 'p9_poly_use.mojo')
        with open(ppath, 'w') as f:
            f.write(POLY)
        with open(upath, 'w') as f:
            f.write(POLY_USE)
        ru = B._compile_module_job(upath, td, True)
        inst = sorted(s for s in _nm(['nm', '-u', ru[2]])
                      if 'poly_1_T_3_Int_12_coefficients' in s)
        check('2d: the caller references a concrete monomorphized instance',
              len(inst) == 1)
        if len(inst) == 1:
            sym = inst[0]
            captured = []
            _real_publish = B.cas.publish

            def _driver_for(arch, gcc=None):
                if B.normalize_arch(arch) == _foreign:
                    return _host_driver
                return _real_gimple_driver_for(arch, gcc)

            def _publish(key, ext, *a, **kw):
                # Only the final dylib publish is suppressed: it would store the
                # placeholder under the real link key. Object publishes return the
                # object's path and must go through.
                if ext == B._dylib_ext():
                    return None
                return _real_publish(key, ext, *a, **kw)

            def _run(argv, *a, **kw):
                if isinstance(argv, (list, tuple)) and '-dynamiclib' in argv:
                    captured.append(list(argv))
                    out = argv[argv.index('-o') + 1]
                    with open(out, 'wb') as f:
                        f.write(b'stub: link not run')
                    return subprocess.CompletedProcess(argv, 0)
                return _real_run(argv, *a, **kw)

            fout = os.path.join(td, 'poly_foreign_link.dylib')
            # The instance is keyed by arch, so the object `build` links for the
            # foreign arch is the one the FOREIGN-arch compile of the caller names
            # (a different CAS key from the host row `ru` above). Take it from the
            # same compile `build` makes, under the same seams.
            with mock.patch.object(B, 'gimple_driver_for', _driver_for), \
                 mock.patch.object(B, '_arch_or_die', lambda *a, **k: None), \
                 mock.patch.object(B.cas, 'publish', _publish), \
                 mock.patch.object(subprocess, 'run', _run):
                rf = B._compile_module_job(upath, td, True, B._OBJ_FLAGS + B.arch_flags(_foreign),
                                           arch=_foreign, gcc=_host_driver)
                inst_obj = [o for o in rf[6] if sym in _nm(['nm', '-gU', o])]
                check('2d: the caller\'s %s instance object defines the instance symbol'
                      % _foreign,
                      len(inst_obj) == 1)
                B.build([upath, ppath], fout, jobs=1, arch=_foreign)
            check('2d: build reached the dylib link exactly once',
                  len(captured) == 1)
            if len(captured) == 1:
                argv = captured[0]
                check('2d: the %s link line carries the caller\'s instance object'
                      % _foreign,
                      len(inst_obj) == 1 and inst_obj[0] in argv)
                # The regression this pins (CODEGEN_final_global_dedup_weak_clash):
                # the final dedup counted WEAK definitions as clashes, so the
                # instance object — which shares only the weak GPU stubs with
                # the caller/definer objects — joined the link as a localized
                # copy (`global_<basename>.local.o`) and its own path left the
                # line. The object itself must be there, not a copy of it.
                check('2d: no localized copy of the instance object is on the '
                      'link line',
                      len(inst_obj) == 1 and not any(
                          a != inst_obj[0]
                          and os.path.basename(inst_obj[0]) in a
                          for a in argv))
                check('2d: the link argv carries the %s arch flags' % _foreign,
                      all(f in argv for f in B.arch_flags(_foreign)))

# 2e. The seam's SELECTION, pinned without a foreign toolchain: gimple first
# (through the patchable `B.gimple_driver_for` global, which is what lets 2d's
# mock intercept it), the measured clang fallback on its ArchError, and a
# refusal naming the arch and both measurements when neither can target it.
# The host answer is pinned too: seam flags for the host arch are exactly
# `_OBJ_FLAGS + arch_flags(host)` under the explicit configured driver, so
# the host path (driver, flags, CAS keys) cannot move under the seam.
if platform.system() != 'Darwin':
    print('SKIP case 2e: the clang fallback is a Darwin question '
          '(platform is %s)' % platform.system())
else:
    from unittest import mock as _mock
    _host = B.normalize_arch(None)
    _foreign = 'x86_64' if _host == 'arm64' else 'arm64'
    _host_driver = B.find_gcc()

    def _no_gimple(arch, gcc=None):
        raise B.ArchError('no gimple driver here can target %s (measured)'
                          % arch)

    _drv, _fl = B._module_toolchain_for(_host, _host_driver)
    check('2e: the host-arch seam is the configured driver with _OBJ_FLAGS '
          'plus the host arch flags',
          _drv == _host_driver
          and _fl == B._OBJ_FLAGS + B.arch_flags(_host))

    with _mock.patch.object(B, 'gimple_driver_for',
                            lambda arch, gcc=None: _host_driver):
        _drv, _fl = B._module_toolchain_for(_foreign, _host_driver)
        check('2e: a gimple driver for the foreign arch is used as-is',
              _drv == _host_driver and '-fgimple' in _fl
              and all(f in _fl for f in B.arch_flags(_foreign)))

    if shutil.which('clang'):
        with _mock.patch.object(B, 'gimple_driver_for', _no_gimple):
            _drv, _fl = B._module_toolchain_for(_foreign, _host_driver)
            check('2e: a gimple refusal falls back to the measured clang '
                  'driver with the clang flag set',
                  'clang' in os.path.basename(_drv)
                  and '-fgimple' not in _fl and '-D__GIMPLE=' in _fl
                  and '-std=gnu17' in _fl
                  and '-D__MOJO_STDLIB_MODE__' in _fl
                  and all(f in _fl for f in B.arch_flags(_foreign)))
            with _mock.patch.object(B, '_driver_targets',
                                    lambda *a, **k: (False, 'measured no')):
                try:
                    B._module_toolchain_for(_foreign, _host_driver)
                except B.ArchError as e:
                    check('2e: when clang cannot target the arch either, the '
                          'refusal names the arch and the clang measurement',
                          _foreign in str(e) and 'clang' in str(e))
                else:
                    check('2e: when clang cannot target the arch either, the '
                          'refusal names the arch and the clang measurement',
                          False)
    else:
        print('SKIP case 2e clang half: no clang on PATH to measure against')

# 4. Overload selection is PROVABLE, and an ambiguous request is declined: two
#    same-name generic templates whose erased signatures differ must never be
#    resolved by source order (a wrong body under the caller's symbol is a
#    silent miscompile; no definition is the documented source-fallback state).
PAIR = (
    'def pick[T: AnyType](x: T) -> Int:\n'
    '    return 1\n'
    '\n'
    '\n'
    'def pick[T: AnyType](x: Span[T]) -> Int:\n'
    '    return 2\n'
)
SUF_INT = GimpleGen.overload_suffix_for(['int64_t'])
SUF_SPAN = GimpleGen.overload_suffix_for(['Span *'])
sel_int = B._select_generic_template(PAIR, 'pick', SUF_INT)
sel_span = B._select_generic_template(PAIR, 'pick', SUF_SPAN)
check('a typed request selects the template with that erased signature',
      bool(sel_int) and '(x: T)' in sel_int
      and bool(sel_span) and 'Span[T]' in sel_span)
check('a suffix-less (variadic) request with differing candidates is declined',
      B._select_generic_template(PAIR, 'pick', '') is None)
check('an unmatched suffix is declined',
      B._select_generic_template(PAIR, 'pick', '_abcdef') is None)
check('a name nothing declares is declined',
      B._select_generic_template(PAIR, 'absent', SUF_INT) is None)

# 5. A FOREIGN-arch build must not silently drop the module object. The
#    module's own `.o` is compiled by the host gimple driver: on this tree
#    that is gcc-mp-15, which for the other Darwin arch warns that `-arch`
#    is ignored, emits a HOST object and exits 0 — and the foreign link then
#    discards it (`ld: warning: ignoring file ...: found architecture
#    'arm64', required architecture 'x86_64'`), so the dylib reports the
#    foreign arch (its runtime objects are correct) while defining none of
#    its modules. Measured on master before the fix: `build(...,
#    arch='x86_64')` returned success and `nm -g -U` listed no foreign_add.
#    The first fix refused up front when the gimple driver cannot target
#    the arch (`gimple_driver_for`, measured — at the time clang could
#    target the arch but could not compile a module's generated C). The
#    seam (`_module_toolchain_for`) now takes the measured clang fallback
#    on that refusal, and the emitted C is clang-compilable (part 1's
#    dual spelling plus `clang_module_flags`), so on a Darwin host the
#    foreign build DEFINES the module — through a foreign gimple GCC where
#    one exists, through clang where it does not. It still refuses, naming
#    the arch, where neither can target it (and off Darwin). Either outcome
#    is pinned here; the silent third one — success with the module object
#    dropped — is the bug.
if platform.system() == 'Darwin' and B.normalize_arch(None) in ('arm64', 'x86_64'):
    foreign_arch = 'x86_64' if B.normalize_arch(None) == 'arm64' else 'arm64'
    with tempfile.TemporaryDirectory(prefix='p9_foreign_') as td:
        fpath = os.path.join(td, 'foreign.mojo')
        with open(fpath, 'w') as f:
            f.write('def foreign_add(x: Int) -> Int:\n    return x + 1\n')
        fout = os.path.join(td, 'foreign.dylib')
        try:
            B.build([fpath], fout, jobs=1, arch=foreign_arch)
        except B.ArchError as e:
            check('a foreign build either refuses or defines the module',
                  foreign_arch in str(e))
            check('a refused foreign build writes no dylib',
                  not os.path.exists(fout))
        else:
            check('a foreign build either refuses or defines the module',
                  any('foreign_add' in s
                      for s in _nm(['nm', '-g', '-U', fout])))
else:
    print('SKIP case 5: foreign-arch dylib build is a Darwin question')

# 8. The gimple driver must accept `-fgimple`, not just an `-arch`. Module
#    objects are compiled with `-fgimple` (`_OBJ_FLAGS`), and clang targets
#    every arch this host has but rejects that flag outright ("unknown
#    argument: '-fgimple'"). `gimple_driver_for` used to measure only the
#    arch, so a machine whose `find_gcc()` falls back to Apple clang would
#    pass the refusal and fail later, deep in module compilation. The probe
#    must refuse a driver that cannot compile GIMPLE, whatever its arch.
_clang = shutil.which('clang')
if _clang:
    try:
        B.gimple_driver_for(B.normalize_arch(None), gcc=_clang)
    except B.ArchError as e:
        check('a driver that rejects -fgimple is refused by gimple_driver_for',
              '-fgimple' in str(e))
    else:
        check('a driver that rejects -fgimple is refused by gimple_driver_for',
              False)
else:
    print('SKIP case 8: no clang on PATH to measure the -fgimple refusal against')

# 9. The default driver path must SEARCH, not merely measure `find_gcc()`. A
#    machine can have a GCC that targets the foreign arch on PATH while
#    `find_gcc()` (or a clang fallback) does not accept `-fgimple`; refusing
#    on the first candidate alone sends the reader to install a compiler that
#    is already installed. Two halves: the search finds a later candidate and
#    returns it, and a total failure names every candidate it measured.
_host_arch = B.normalize_arch(None)
_real_find_gcc = B.find_gcc

# 9a. monkeypatch `find_gcc` to a driver that rejects `-fgimple` (clang, case
#     8's setup), and put a stub `gcc` FIRST on PATH that is the real
#     configured driver under a different path, so only the search can
#     succeed. The returned path must be the stub, not clang.
if _clang:
    _stub_dir = tempfile.mkdtemp(prefix='p9_stub_')
    _stub = os.path.join(_stub_dir, 'gcc')
    _real_driver = _real_find_gcc()
    _old_path = os.environ.get('PATH', '')
    try:
        os.symlink(_real_driver, _stub)
    except OSError:
        shutil.rmtree(_stub_dir, ignore_errors=True)
        _stub = None
    if _stub:
        try:
            B.find_gcc = lambda: _clang
            os.environ['PATH'] = _stub_dir + os.pathsep + _old_path
            _got = B.gimple_driver_for(_host_arch)
        except B.ArchError as e:
            _got = None
            check('gimple_driver_for searches PATH when find_gcc() cannot build '
                  'gimple: %s' % e, False)
        else:
            check('gimple_driver_for searches PATH when find_gcc() cannot build '
                  'gimple', _got == _stub)
            if _got != _stub:
                print('  measured %r, expected the stub %r' % (_got, _stub))
        finally:
            B.find_gcc = _real_find_gcc
            os.environ['PATH'] = _old_path
            shutil.rmtree(_stub_dir, ignore_errors=True)
    else:
        print('SKIP case 9a: could not stage a stub gcc on PATH')
else:
    print('SKIP case 9a: no clang on PATH to make find_gcc() reject -fgimple')

# 9b. On a Darwin host the other arch has no gimple driver here, so the
#     refusal must name the target arch, keep the `-fgimple` wording, and
#     list every candidate actually measured — not just the configured one.
if platform.system() == 'Darwin' and _host_arch in ('arm64', 'x86_64'):
    _other_arch = 'x86_64' if _host_arch == 'arm64' else 'arm64'
    _cands, _seen = [], set()
    for _c in (_real_find_gcc(), 'gcc', 'cc', 'clang'):
        _p = shutil.which(_c) or (
            _c if os.path.isabs(_c) and os.path.exists(_c) else '')
        if not _p:
            continue
        _r = os.path.realpath(_p)
        if _r not in _seen:
            _seen.add(_r)
            _cands.append(_p)
    if len(_cands) < 2:
        print('SKIP case 9b: fewer than two gimple-driver candidates resolve '
              'on this machine (%r)' % (_cands,))
    else:
        try:
            _got = B.gimple_driver_for(_other_arch)
        except B.ArchError as e:
            _msg = str(e)
            check('a total driver-search failure names the arch and every '
                  'candidate tried',
                  _other_arch in _msg and '-fgimple' in _msg
                  and sum(1 for _c in _cands if _c in _msg) >= 2)
            print('  refusal: %s' % _msg)
        else:
            # A working foreign gimple driver exists here, which is the
            # search's success contract rather than a refusal to pin; say so
            # instead of silently passing.
            print('SKIP case 9b: this machine HAS a foreign gimple driver (%r)'
                  % (_got,))
else:
    print('SKIP case 9b: foreign-arch refusal is a Darwin question')

print("%d passed, %d failed" % (len(PASS), len(FAIL)))
sys.exit(1 if FAIL else 0)

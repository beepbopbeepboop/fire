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
instantiated only by another module" class of
CODEGEN_stdlib_dylib_lazy_undefined_refs; this file pins its fix).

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
if platform.system() != 'Darwin':
    print('SKIP case 2c: foreign-arch link is a Darwin question '
          '(platform is %s)' % platform.system())
else:
    _host = B.normalize_arch(None)
    _foreign = 'x86_64' if _host == 'arm64' else 'arm64'
    _probe_ok = True
    _probe_why = ''
    try:
        B.gimple_driver_for(_foreign)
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
#    The fix refuses up front when the gimple driver cannot target the
#    arch (`gimple_driver_for`, measured — clang can target the arch but
#    cannot compile a module's generated C); on a machine whose GCC can, the
#    same build must instead really define the module. Either outcome is
#    pinned here; the silent third one is the bug.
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

print("%d passed, %d failed" % (len(PASS), len(FAIL)))
sys.exit(1 if FAIL else 0)

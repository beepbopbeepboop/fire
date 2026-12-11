#!/usr/bin/env python3
"""The dylib's TARGET architecture must reach every `monomorphize.instantiate`.

Part 1 of CODEGEN_cross_arch_dylib_generic_instances gave `instantiate` an
`arch` argument and made it build (and CAS-key) the instance's objects for that
target. Nothing passed it: `build_stdlib_dylib.build(..., arch=...)` normalized
the architecture for the module's own compile flags and the runtime, but the
elaborator — the thing that DECIDES which generic instances a module's C
references — was constructed without it, so every instance object was built for
the host. A cross-arch dylib then either dropped those objects from the link
line (part 3 of the same bug) or, worse, would have linked host objects into a
foreign library.

This pins the plumbing from both ends:

  * `elaborate.Elaborator(arch=...)` forwards `arch` to BOTH instantiate sites
    (a generic FUNCTION call and a generic STRUCT constructor), and an
    elaborator with no arch forwards `None` — the exact host path that must
    stay unchanged;
  * a module compiled through `build_stdlib_dylib.compile_module_to_c(...,
    arch=...)` — the function the per-module dylib worker calls — reaches those
    sites with the target arch, including through the imported-module
    generator, for both instance kinds.

`monomorphize.instantiate` is replaced, so no object is compiled and no gcc is
run: the test only records the keyword arguments the real call would receive.
Run: python3 test_elaborate_arch_plumb.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import monomorphize as mm  # noqa: E402
import elaborate  # noqa: E402
import build_stdlib_dylib as B  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=''):
    (PASS if cond else FAIL).append(name)
    print(('PASS ' if cond else 'FAIL ') + name
          + (f'  [{detail}]' if detail and not cond else ''))


# ---- record `instantiate` arguments instead of compiling an object --------
_real_instantiate = mm.instantiate
_calls = []


def _recording_instantiate(template_src, type_args, **kwargs):
    _calls.append(dict(kwargs))
    # The real mangling/source computation, so the caller's own signature
    # parsing (elaborate._elab_signature) sees the concrete definition. No
    # object is built: the returned path is None, as a re-entrant cycle's is.
    mangled, _concrete = mm.monomorphize_source(template_src, type_args)
    return mangled, None, False, None


mm.instantiate = _recording_instantiate

_CALL_SRC = '''\
def identity[T](x: T) -> T:
    return x
'''
_STRUCT_SRC = '''\
struct Box[T: AnyType]:
    var value: T

    def get(self) -> T:
        return self.value
'''

try:
    # 1. Direct elaborator: a generic FUNCTION call.
    _calls.clear()
    info = elaborate.Elaborator(arch='x86_64').elaborate_generic_call(
        _CALL_SRC, 'identity', ['Int64'])
    check('a generic function elaborates with an explicit arch', bool(info))
    check('the generic-function instantiate call carries arch=x86_64',
          len(_calls) == 1 and _calls[0].get('arch') == 'x86_64',
          repr(_calls))

    # 2. Direct elaborator with NO arch: the host path, unchanged.
    _calls.clear()
    info = elaborate.Elaborator().elaborate_generic_call(
        _CALL_SRC, 'identity', ['Int64'])
    check('a generic function elaborates with no arch', bool(info))
    check('the no-arch generic-function call carries arch=None',
          len(_calls) == 1 and _calls[0].get('arch') is None,
          repr(_calls))

    # 3. Direct elaborator: a generic STRUCT constructor.
    _calls.clear()
    info = elaborate.Elaborator(arch='x86_64').elaborate_generic_struct(
        _STRUCT_SRC, 'Box', ['Int64'])
    check('a generic struct elaborates with an explicit arch', bool(info))
    check('the generic-struct instantiate call carries arch=x86_64',
          len(_calls) == 1 and _calls[0].get('arch') == 'x86_64',
          repr(_calls))

    # 4. Direct elaborator with NO arch: the host path, unchanged.
    _calls.clear()
    info = elaborate.Elaborator().elaborate_generic_struct(
        _STRUCT_SRC, 'Box', ['Int64'])
    check('a generic struct elaborates with no arch', bool(info))
    check('the no-arch generic-struct call carries arch=None',
          len(_calls) == 1 and _calls[0].get('arch') is None,
          repr(_calls))

    # 5. The module-compile entry the dylib's per-module worker calls. Both
    #    instance kinds in one caller module, so this covers both instantiate
    #    sites through the real import/elaboration path.
    _LIB = (
        'def twice[T](x: T) -> T:\n'
        '    return x\n'
        '\n'
        '\n'
        'struct Box[T: AnyType]:\n'
        '    var value: T\n'
        '\n'
        '    def get(self) -> T:\n'
        '        return self.value\n'
    )
    _USE = (
        'from .archplumb_lib import Box, twice\n'
        '\n'
        '\n'
        'def use(x: Int) -> Int:\n'
        '    var b = Box[Int](value=twice(x))\n'
        '    return b.get()\n'
    )
    with tempfile.TemporaryDirectory(prefix='archplumb_') as td:
        lib = os.path.join(td, 'archplumb_lib.mojo')
        use = os.path.join(td, 'archplumb_use.mojo')
        with open(lib, 'w') as f:
            f.write(_LIB)
        with open(use, 'w') as f:
            f.write(_USE)
        use_src = open(use).read()

        _calls.clear()
        c = B.compile_module_to_c(use_src, use, 'archplumb_use', arch='x86_64')
        check('the arch-targeted module still produces C', bool(c.strip()))
        check('the module compile elaborated both instance kinds',
              len(_calls) == 2, repr(_calls))
        check('every module-compile instantiate call carries arch=x86_64',
              bool(_calls) and all(k.get('arch') == 'x86_64' for k in _calls),
              repr(_calls))

        _calls.clear()
        c = B.compile_module_to_c(use_src, use, 'archplumb_use')
        check('the no-arch module still produces C', bool(c.strip()))
        check('the no-arch module elaborated both instance kinds',
              len(_calls) == 2, repr(_calls))
        check('every no-arch module instantiate call carries arch=None',
              bool(_calls) and all(k.get('arch') is None for k in _calls),
              repr(_calls))
finally:
    mm.instantiate = _real_instantiate

print()
print('elaborate arch plumbing: %d passed, %d failed' % (len(PASS), len(FAIL)))
if FAIL:
    print('FAILED: ' + ', '.join(FAIL))
sys.exit(1 if FAIL else 0)

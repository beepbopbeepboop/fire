"""Regression test: `set(x)` over a tuple/list value, and a `None`-sentinel
parameter's tri-state, compiled.

The self-hosted compiler emitted ZERO `__mojo_register_*` constructors for
every program (trivial `print(1)`: binary 0 vs reference 8; a20n460/a20n464,
closed by a20n470). The registration gates in module_gen ask
`len(self._ctor_no_mangle) == 0`, so the snapshot set must be empty for an
ordinary root gen. An exact-shape reference-compiled snippet measured two
compiled-path defects composing there:

1. `no_mangle: set[str] = ()` -- the `()` default travels as a tuple-list
   default CELL and reaches `set(no_mangle)` cast to `MojoSet *`;
   `mojo_set_copy` then read list-as-set slots and invented one phantom
   element (len 1 for the empty tuple). `mojo_set_copy` now dispatches on
   the registered kind and converts any other iterable exactly as
   `set(x)` does; a genuine set keeps the slot copy.
2. `emit_registration_functions: bool = None` (and `arch: str = None`) --
   the annotation typed the slot `_Bool`/`char *`, where the caller's
   padded `mojo_box_none()` coerces to TRUE / a non-NULL pointer and the
   body's `is None` test folds to constant False. A temp gen for an
   imported module (emit_struct_defs=False, sentinel omitted) therefore
   came out with registration functions ON. The real parameters are
   unannotated now (plain word slot; the test asks the box's kind), and
   this pin mirrors that shape.

Before the fix the linked run printed `len==0` as 0 for every omitted-
`no_mangle` shape and the temp shape's registration flag as 1. Runtime
check via `test_gimple.program_stdout_linked`; run under
`tools/memslot.py --gb 8` if the machine is busy.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# The signature mirrors GimpleGen.__init__'s relevant slots exactly:
# `set[str] = ()`, then the two unannotated `= None` sentinels.
SRC = """\
class Gen:
    def __init__(self, do_imports: bool = False, emit_str_pool: bool = True, emit_struct_defs: bool = True,
                 emit_entry_points: bool = True, module_name: str = "", link_imports: bool = False,
                 no_mangle: set[str] = (), relaxed_imports: bool = False,
                 auto_gpu: bool = True, stdlib_mode: bool = False,
                 gpu_target: str = 'metal', arch=None,
                 emit_registration_functions=None):
        self._ctor_no_mangle: set[str] = set(no_mangle)
        self._extra_no_mangle: set[str] = set(no_mangle)
        self.emit_registration_functions: bool = emit_struct_defs if emit_registration_functions is None else emit_registration_functions
        self._target_arch: str | None = arch

def make(do_imports, link_mode, auto_gpu, gpu_target):
    return Gen(do_imports=do_imports, link_imports=link_mode,
               auto_gpu=auto_gpu, gpu_target=gpu_target)

def report(tag, g):
    print(tag, int(len(g._ctor_no_mangle) == 0), int(g.emit_registration_functions),
          int(g._target_arch is None), len(g._extra_no_mangle))

report('root', make(False, True, True, 'metal'))
report('root2', make(True, False, False, 'metal'))
report('temp', Gen(do_imports=True, emit_str_pool=False, emit_struct_defs=False, emit_entry_points=False, module_name='mymod', relaxed_imports=True, gpu_target='metal', arch=None))
report('explF', Gen(emit_registration_functions=False))
report('explT', Gen(emit_registration_functions=True))
report('archX', Gen(arch='arm64'))
report('nomang', Gen(no_mangle=('onlyone',)))
report('nomangset', Gen(no_mangle={'s1', 's2'}))
_bad = 0
for _i in range(1000):
    if len(make(False, True, True, 'metal')._ctor_no_mangle) != 0:
        _bad = _bad + 1
print('loopbad', _bad)
"""

EXPECTED = [
    'root 1 1 1 0',
    'root2 1 1 1 0',
    'temp 1 0 1 0',
    'explF 1 0 1 0',
    'explT 1 1 1 0',
    'archX 1 1 0 0',
    'nomang 0 1 1 1',
    'nomangset 0 1 1 2',
    'loopbad 0',
]


def test_set_copy_and_none_sentinel_match_cpython():
    from test_gimple import program_stdout_linked
    stdout, _c_src, error = program_stdout_linked(SRC)
    assert not error, error
    assert stdout.splitlines() == EXPECTED, stdout


if __name__ == '__main__':
    test_set_copy_and_none_sentinel_match_cpython()
    print('PASS')

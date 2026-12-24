#!/usr/bin/env python3
"""Regression: a CopyCounter-CLASS element in `LinkedList[T]` links and runs
in the single-translation-unit path, with BARE inferred construction.

The element is a faithful local copy of stdlib `test_utils.CopyCounter`'s
shape: a generic struct whose type parameter defaults (`T = NoneType`,
`*trivial_copy: Bool = False`), three `__init__` overloads (default, value
-- carrying the comptime assert over `Self.T.__copy_ctor_is_trivial` -- and
the keyword copy constructor). Measured on current master (2026-12-13,
a20n97): the bare construction `CopyCounter(10)` materializes the plain
`CopyCounter` struct (`_alloc_CopyCounter()` + the value overload), NOT an
undefined bare extern -- the shape the `std.datatypes` spelling produced
(round-4 Status in bugs/CODEGEN_linked_list_reflection_and_struct_elements).
That spelling imports a module that does not exist in the current stdlib
checkout (the real definition lives in `test_utils/types.mojo`). The
IMPORTED half (a20n474): with the compiled file anchored IN the stdlib test
tree -- the `compile_stdlib.py` context, where `_resolve_test_relative_module`
(`mojo/middle/funcs_shared.py`) walks up from the file's directory and finds
`test/test_utils/` -- the same bare constructions materialize
(`_alloc_CopyCounter_1_T_5_Int64_...`, no bare extern) and run with exact
stdout. Out-of-tree the same source erases (no `_alloc_`, runtime
`AttributeError: value`): `test_utils` is a stdlib-internal test package,
locatable only in-tree, which is the scoping real Mojo has too. This pin
locks both halves; the anchor is a path string under
`STDLIB_PATH/test/collections/` (no file is created in the stdlib tree --
resolution anchors on the path, measured).

The build is the single-translation-unit path (`compile_module_to_c` +
gcc -fgimple + the runtime + a wrapper `main`, the
`test_linked_list_hash_values.py` harness): the link-mode pins currently
cannot run at all on master because every linked binary dies at load in
the stdlib dylib's `_colorize` toplevel (`__dataclass_fields__`, the
a20n58 partial landing) -- pre-existing and unrelated to this pin.

Run: `python3 test_linked_list_copycounter_element.py [both|local|imported]`
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc
from build_stdlib_dylib import compile_module_to_c
from exec_budget import COMPILE_TIMEOUT_S, run_captured

SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

MODULE_NAME = 'llcopycounter'

SOURCE = '''\
from std.collections import LinkedList

struct CopyCounter[
    T: ImplicitlyCopyable & Deinitable & Writable & Defaultable = NoneType,
    *,
    trivial_copy: Bool = False,
](Deinitable, ImplicitlyCopyable, Writable):
    comptime __copy_ctor_is_trivial = Self.trivial_copy

    var value: Self.T
    var copy_count: Int

    def __init__(out self):
        self.value = Self.T()
        self.copy_count = 0

    def __init__(out self, s: Self.T):
        comptime assert (
            Self.T.__copy_ctor_is_trivial or not Self.trivial_copy
        ), "trivial copy override"
        self.value = s
        self.copy_count = 0

    def __init__(out self, *, copy: Self):
        self.value = copy.value
        self.copy_count = copy.copy_count + 1

    def write_to(self, mut writer: Some[Writer]):
        writer.write("CopyCounter(", self.value, " ", self.copy_count, ")")

def main():
    var x = CopyCounter(10)
    print(x.value)
    var y = CopyCounter(copy=x)
    print(y.copy_count)
    var l = LinkedList[CopyCounter](CopyCounter(1), CopyCounter(2))
    for e in l:
        print(e.value)
    print(len(l))
'''
EXPECTED = '10\n1\n1\n2\n2\n'

IMPORTED_MODULE_NAME = 'llcopyimported'

# The real imported shape: `from test_utils import CopyCounter` (the stdlib
# test tree's package, re-exported from `test/test_utils/__init__.mojo`),
# bare `CopyCounter(10)` / `CopyCounter(copy=x)` constructions -- CopyCounter
# is generic with `T = NoneType` + `*trivial_copy: Bool = False` defaults, so
# the bare ctor infers `CopyCounter[Int]` (`_1_T_5_Int64_...` in the C).
IMPORTED_SOURCE = '''\
from std.collections import LinkedList
from test_utils import CopyCounter

def main():
    var x = CopyCounter(10)
    print(x.value)
    var y = CopyCounter(copy=x)
    print(y.copy_count)
    var l = LinkedList[CopyCounter](CopyCounter(1), CopyCounter(2))
    for e in l:
        print(e.value)
    print(len(l))
'''


def _run(cmd, what):
    r = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        print(f'FAIL  {what} exit {r.returncode}:\n{r.stderr[:2000]}')
        return False
    return True


def _check_program(source, module_name, src_path, expected, label) -> bool:
    """Compile `source` single-TU (anchored at `src_path`), require the
    CopyCounter instance to materialize (no bare extern), build and run,
    and require exact stdout. Returns True on PASS."""
    os.makedirs(SCRATCH, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        c = compile_module_to_c(source, src_path, module_name, linkable=False)
        # The bare inferred ctor must materialize the struct, not fall back
        # to the undefined bare extern (`extern int64_t CopyCounter (...)`
        # + `_t1 = CopyCounter (10);`).
        if 'extern int64_t CopyCounter' in c or '= CopyCounter (' in c:
            bad = [ln.strip() for ln in c.splitlines()
                   if 'CopyCounter (' in ln and ('extern' in ln or '= CopyCounter (' in ln)]
            print(f'FAIL  [{label}] bare CopyCounter ctor lowered to an '
                  'undefined extern:\n' + '\n'.join(bad[:5]))
            return False
        if '_alloc_CopyCounter' not in c:
            print(f'FAIL  [{label}] no CopyCounter instance materialized in the TU')
            return False
        m = re.search(r'int64_t _(\w+)_main \(void\)', c)
        if m is None or m.group(1) != module_name:
            print(f'FAIL  [{label}] no _{module_name}_main entry in the generated C')
            return False

        c_path = os.path.join(tmp, f'{module_name}.c')
        with open(c_path, 'w') as f:
            f.write(c)
        wrap_path = os.path.join(tmp, 'wrapper.c')
        with open(wrap_path, 'w') as f:
            f.write('#include <stdint.h>\n'
                    f'int64_t _{module_name}_main(void);\n'
                    'int main(void) { _' + module_name + '_main(); return 0; }\n')

        gcc = find_gcc()
        runtime_dir = os.path.join(HERE, 'runtime')
        prog_o = os.path.join(tmp, 'prog.o')
        wrap_o = os.path.join(tmp, 'wrapper.o')
        rt_o = os.path.join(tmp, 'fire_runtime.o')
        exe = os.path.join(tmp, f'{module_name}-bin')
        steps = [
            ([gcc, '-O0', '-fgimple', f'-I{runtime_dir}', '-c',
              '-o', prog_o, c_path], 'gcc -fgimple of the generated C'),
            ([gcc, '-O0', '-c', '-o', wrap_o, wrap_path],
             'gcc of the wrapper main'),
            ([gcc, '-O0', f'-I{runtime_dir}', '-c',
              '-o', rt_o, os.path.join(runtime_dir, 'fire_runtime.c')],
             'gcc of fire_runtime.c'),
            ([gcc, '-o', exe, prog_o, wrap_o, rt_o, '-lm'], 'link'),
        ]
        for cmd, what in steps:
            if not _run(cmd, what):
                return False

        ran = run_captured([exe])
        if ran.returncode != 0:
            print(f'FAIL  [{label}] binary exit {ran.returncode}: '
                  f'{ran.stderr[:500]}')
            return False
        if ran.stdout != expected:
            print(f'FAIL  [{label}] stdout {ran.stdout!r}, want {expected!r}')
            return False

        print(f'PASS  [{label}] LinkedList[CopyCounter] bare ctor + iteration run (single-TU)')
        return True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    selection = sys.argv[1] if len(sys.argv) > 1 else 'both'
    if selection not in ('both', 'local', 'imported'):
        print(f'usage: {sys.argv[0]} [both|local|imported]', file=sys.stderr)
        return 2

    if selection in ('both', 'local'):
        # Local half: the struct is defined in the TU itself, source file in a
        # scratch dir (the original pin's shape).
        os.makedirs(SCRATCH, exist_ok=True)
        local_tmp = tempfile.mkdtemp(dir=SCRATCH)
        try:
            local_src = os.path.join(local_tmp, f'{MODULE_NAME}.mojo')
            with open(local_src, 'w') as f:
                f.write(SOURCE)
            if not _check_program(SOURCE, MODULE_NAME, local_src, EXPECTED, 'local'):
                return 1
        finally:
            shutil.rmtree(local_tmp, ignore_errors=True)

    if selection in ('both', 'imported'):
        # Imported half: `from test_utils import CopyCounter` resolves only with
        # the compiled file anchored in the stdlib test tree (the
        # `compile_stdlib.py` context). The anchor is a path string; no file is
        # created in the stdlib tree (resolution walks up from the path).
        from module_loader import STDLIB_PATH
        anchor = os.path.join(STDLIB_PATH, 'test', 'collections',
                              'a20n474_probe_imported.mojo')
        if not _check_program(IMPORTED_SOURCE, IMPORTED_MODULE_NAME, anchor,
                               EXPECTED, 'imported'):
            return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

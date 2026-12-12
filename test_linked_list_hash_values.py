#!/usr/bin/env python3
"""Regression: compiled `hash()` of a LinkedList matches real Mojo's values.

`hash(x)` on a struct whose `__hash__` takes a hasher synthesizes a hasher
word (`mojo_hasher_new` ... `mojo_hasher_finish`). That word used to be an
FNV-1a state, so every compiled hash differed from Mojo's, and scalar
elements folded wrong per type: Float64/Float32/Int8/UInt64/Bool elements
hit the scalar-method stub (the value never entered the hash at all), and
String elements folded the `char *` POINTER (the receiver field read
through a ref-accessor retagged to `int64_t`). The hasher word now
replicates Mojo's default `AHasher[SIMD[.uint64, 4](0)]` bit-for-bit
(runtime/fire_runtime.c), integer lanes zero-extend from the element's
own width (`Int8(-1)` hashes as 255), floats fold their bit pattern with
`-0.0` folded to `0.0`, and strings fold their bytes through
`AHasher.update`. Float variadic elements pack through
`mojo_list_append_double` (bit-pattern slots) instead of truncating to
`int64_t` (`_lower_varargs_pack`), which had turned `1.5` into the lane 1.

The expected unsigned values below were measured from real Mojo
(`tools/mojo`, Mojo 1.3.0.dev2026110405) on the same program shapes. The
compiled `hash()` returns the same bits in an `int64_t`, so the binary
prints the signed reinterpretation; the test converts before comparing.

The build is the single-translation-unit path (`compile_module_to_c` +
gcc -fgimple + the runtime + a wrapper `main`): link mode cannot build
non-Int `LinkedList` instantiations at all yet (duplicate `Node[T]`
symbols -- a separate pre-existing defect, not this test's subject), and
the single-TU path exercises the identical codegen arms and runtime.

FAILS before the fix (float/bool/narrow elements stubbed, strings hashed
by address, ints FNV-hashed, float variadic elements truncated) and
passes after it.

Run: `python3 test_linked_list_hash_values.py`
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

MODULE_NAME = 'llhashvalues'

SOURCE = '''\
from std.collections import LinkedList

def main():
    print(hash(LinkedList[Int](1, 2, 3)))
    print(hash(LinkedList[Int](1, 2, 4)))
    print(hash(LinkedList[Int]()))
    print(hash(LinkedList[Int](42)))
    print(hash(LinkedList[Int](-5)))
    print(hash(LinkedList[String]("a", "b")))
    print(hash(LinkedList[String]("")))
    print(hash(LinkedList[String]("hello")))
    print(hash(LinkedList[Float64](1.5)))
    print(hash(LinkedList[Float64](-0.0)))
    print(hash(LinkedList[Float64](0.0)))
    print(hash(LinkedList[Float32](Float32(1.5))))
    print(hash(LinkedList[Float32](Float32(-0.0))))
    print(hash(LinkedList[Bool](True)))
    print(hash(LinkedList[Bool](False)))
    print(hash(LinkedList[UInt64](UInt64(42))))
    print(hash(LinkedList[Int8](Int8(-1))))
    print(hash(LinkedList[Int16](Int16(-1))))
    print(hash(LinkedList[UInt8](UInt8(255))))
    print(hash(LinkedList[Int32](Int32(-1))))
    var x = LinkedList[Int](1, 2, 3)
    var y = LinkedList[Int](1, 2, 3)
    print(hash(x) == hash(y))
    print(hash(x) == hash(LinkedList[Int](1, 2, 4)))
'''
# Measured with `tools/mojo run` (Mojo 1.3.0.dev2026110405) on this source:
# the UInt values real Mojo's `hash()` (returning UInt) prints.
EXPECTED_UNSIGNED = (
    '15835895694046543931\n'
    '7004839004512931939\n'
    '3490686451900604568\n'
    '6298619649789039366\n'
    '2170591193070825121\n'
    '4925734196656799469\n'
    '11583516797109448887\n'
    '15194610732995203403\n'
    '5099020174652265565\n'
    '14824966480498192933\n'
    '14824966480498192933\n'
    '13132675331935815936\n'
    '14824966480498192933\n'
    '7121024052126637824\n'
    '14824966480498192933\n'
    '6298619649789039366\n'
    '14422269892667380249\n'
    '11448219905088272650\n'
    '14422269892667380249\n'
    '3690585083486137738\n'
    'True\n'
    'False\n'
)


def _expected_stdout() -> str:
    """The unsigned Mojo values as the compiled binary prints them: the
    same bits in an `int64_t`, i.e. the signed reinterpretation."""
    out = []
    for line in EXPECTED_UNSIGNED.splitlines():
        try:
            v = int(line)
        except ValueError:
            out.append(line)
            continue
        out.append(str(v - 2**64 if v >= 2**63 else v))
    return '\n'.join(out) + '\n'


def _run(cmd, what):
    r = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        print(f'FAIL  {what} exit {r.returncode}:\n{r.stderr[:2000]}')
        return False
    return True


def main() -> int:
    os.makedirs(SCRATCH, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        src = os.path.join(tmp, f'{MODULE_NAME}.mojo')
        with open(src, 'w') as f:
            f.write(SOURCE)

        c = compile_module_to_c(SOURCE, src, MODULE_NAME, linkable=False)
        if '__hash__() stubbed' in c:
            bad = [ln.strip() for ln in c.splitlines()
                   if '__hash__() stubbed' in ln]
            print(f'FAIL  scalar __hash__ still stubbed:\n' + '\n'.join(bad[:5]))
            return 1
        m = re.search(r'int64_t _(\w+)_main \(void\)', c)
        if m is None or m.group(1) != MODULE_NAME:
            print(f'FAIL  no _{MODULE_NAME}_main entry in the generated C')
            return 1

        c_path = os.path.join(tmp, f'{MODULE_NAME}.c')
        with open(c_path, 'w') as f:
            f.write(c)
        wrap_path = os.path.join(tmp, 'wrapper.c')
        with open(wrap_path, 'w') as f:
            f.write('#include <stdint.h>\n'
                    f'int64_t _{MODULE_NAME}_main(void);\n'
                    'int main(void) { _' + MODULE_NAME + '_main(); return 0; }\n')

        gcc = find_gcc()
        runtime_dir = os.path.join(HERE, 'runtime')
        prog_o = os.path.join(tmp, 'prog.o')
        wrap_o = os.path.join(tmp, 'wrapper.o')
        rt_o = os.path.join(tmp, 'fire_runtime.o')
        exe = os.path.join(tmp, 'llhashvalues-bin')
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
                return 1

        ran = run_captured([exe])
        if ran.returncode != 0:
            print(f'FAIL  hash-values binary exit {ran.returncode}: '
                  f'{ran.stderr[:500]}')
            return 1

        expected = _expected_stdout()
        if ran.stdout != expected:
            print(f'FAIL  compiled LinkedList hashes {ran.stdout!r}, '
                  f'want (signed form of the real-Mojo values) {expected!r}')
            return 1

        print('PASS  compiled LinkedList hashes match real Mojo bit-for-bit')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())

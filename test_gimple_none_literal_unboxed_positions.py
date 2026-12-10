#!/usr/bin/env python3
"""Regression: a None value in a return / argument / container / global slot is the None box.

bugs/CODEGEN_none_literal_unboxed_positions (2026-12-09): the compiled path
boxed a None literal in assignment, call-argument and dict-literal positions,
but not in a direct `return`, a tuple-literal slot or a list-literal element,
where it became the bare word 0 or a raw address. Two more shapes fell out of
the same root: a TOPLEVEL name holding a box was stored into its module-global
field while a stray local of the same name shadowed every later read, so
`print(x)` and `x is None` read the uninitialised local.

The program below sweeps each position and prints it beside an `is None`
test, including the two shapes that needed the box-global set decided in
the Phase 1.7 pre-pass (functions are lowered before the toplevel body, so
a set filled by the toplevel store reached them too late): a FUNCTION body
reading a toplevel box global, a direct toplevel `x = None`, a
`global`-declared `x = None`, and a function-local name that shares a
toplevel global's name (`x = None; return x` beside a toplevel
`x = [None][0]`). The unpack / chained / ternary / copy / container-name /
negative-index global shapes ride along. The converse shape rides along
too (`align_like`): a direct `args = None` into a name the join declares a
container pointer, where None is the NULL pointer, not the box — the
tagged-bind refusal in `_gen_stmt_AssignStmt` rejected that module
outright until the store was recognised as the plain-word spelling.

It must build with `fire.py build`, run, and print exactly what CPython
prints. The output is compared line for line, so a position that prints 0, a
raw address, or the wrong `is None` answer fails the test.

Run: `python3 test_gimple_none_literal_unboxed_positions.py`   (~2 min cold, < 1 GB)
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

PROGRAM = r'''
def f():
    return None


def g():
    x = None
    return x


def p(v):
    print(v)


def local_scope():
    a = [None][0]
    b = (1, None)[1]
    print(a)
    print(b)
    print(a is None, b is None)


def read_gx():
    print(gx)
    print(gx is None)


def read_gt():
    print(gt)
    print(gt is None)


def read_xn():
    print(xn)
    print(xn is None)


def shadow_x():
    x = None
    return x


def set_gx_none():
    global gx
    gx = None


def read_ub():
    print(ub)
    print(ub is None)


def read_ca():
    print(ca)
    print(ca is None)


def read_tg():
    print(tg)
    print(tg is None)


def read_cp():
    print(cp)
    print(cp is None)


def read_le():
    print(le)
    print(le is None)


def read_ng():
    print(ng)
    print(ng is None)


def align_like(dec):
    # A direct `args = None` into a name the join declares a container
    # pointer (`args = dec` below): the pointer slot's None is NULL, not
    # the tagged box (which refused the whole module at the tagged-bind
    # refusal in _gen_stmt_AssignStmt — fire_compiler.py's
    # _validate_align_decorators is this shape). Prints -1/True for the
    # None path and the list length for the list path.
    args = None
    if isinstance(dec, list):
        args = dec
    # Print of a pointer-typed None printing `0`: `args` is the
    # int64_t word local (`dec` is an untyped parameter), its None store
    # the bare word 0, and `print` routed it through
    # `mojo_cstr_or_int_str`, printing `0` where CPython prints `None`.
    # The local's every binding is None or a reference (stage 5c rule 1),
    # so the read is marked refs-none and both spellings say None.
    print(args)
    print(str(args))
    print(args is None)
    if args is None:
        return -1
    return len(args)


print(f())
print(f() is None)
print(g())
print(g() is None)
p(None)
tx = [None][0]
print(tx)
print(tx is None)
d = {"a": None}
print(d["a"])
t = (1, None)[1]
print(t)
print(t is None)
print(None)
gx = [None][0]
read_gx()
gt = (1, None)[1]
read_gt()
xn = None
print(xn)
print(xn is None)
read_xn()
x = [None][0]
print(shadow_x())
print(shadow_x() is None)
print(x)
print(x is None)
set_gx_none()
print(gx)
print(gx is None)
read_gx()
ua, ub = (1, None)
print(ub)
print(ub is None)
read_ub()
ca = cb = None
print(ca)
print(cb)
print(ca is None, cb is None)
read_ca()
tg = None if True else 1
print(tg)
print(tg is None)
read_tg()
src = [None][0]
cp = src
print(cp)
print(cp is None)
read_cp()
L = [None]
le = L[0]
print(le)
print(le is None)
read_le()
ng = [1, None][-1]
print(ng)
print(ng is None)
read_ng()
local_scope()
print(align_like(None))
print(align_like([1, 2]))
'''


def main() -> int:
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        src = os.path.join(tmp, 'none_literal_positions.py')
        with open(src, 'w') as fh:
            fh.write(PROGRAM)

        ref = subprocess.run([sys.executable, '-I', src], capture_output=True, text=True,
                             timeout=120)
        if ref.returncode != 0:
            print(f'FAIL  test_gimple_none_literal_unboxed_positions  CPython exit '
                  f'{ref.returncode}: {ref.stderr[:500]}')
            return 1

        exe = os.path.join(tmp, 'none-literal-positions-bin')
        build = subprocess.run(
            [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'), '--gb', '8',
             '--label', 'none-literal-positions-build', '--',
             sys.executable, os.path.join(HERE, 'fire.py'), 'build', '-o', exe, src],
            capture_output=True, text=True, cwd=HERE, timeout=600)
        if build.returncode != 0 or any('error:' in ln for ln in (build.stdout + build.stderr).splitlines()):
            print(f'FAIL  test_gimple_none_literal_unboxed_positions  build exit '
                  f'{build.returncode}: {(build.stdout + build.stderr)[:500]!r}')
            return 1

        got = subprocess.run([exe], capture_output=True, text=True, timeout=60)
        if got.returncode != 0:
            print(f'FAIL  test_gimple_none_literal_unboxed_positions  binary exit '
                  f'{got.returncode}: {(got.stdout + got.stderr)[:500]!r}')
            return 1
        if got.stdout != ref.stdout:
            print('FAIL  test_gimple_none_literal_unboxed_positions  binary output differs '
                  'from CPython:\n'
                  f'  cpython: {ref.stdout!r}\n  binary:  {got.stdout!r}')
            return 1

        print('PASS  None in return / argument / container / global positions is the None box')
        return 0
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())

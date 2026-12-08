#!/usr/bin/env python3
"""A local bound to a container/pointer value AND to a tagged generator word.

A Mojo name has one C type, so a name bound to a container (`buf = b"abc"`,
a `MojoBytes *`) in one place and to a yield of a mixed-kind generator
(a tagged word, the `int64_t` box) in another used to be refused:
"a name bound to a container or pointer value ... cannot also hold a value of
another C type; no representation holds both; refused".

The fix: such a name is a box-holding local (`mixed_box_name` ->
`tagged_mixed_name`), so its one slot is the tagged word, and the container
lives in that slot as its bare pointer word -- the same representation a
container beside a scalar already has (`mixed_value_locals`, `box_word_value`'s
container arm). Every read dispatches by kind at run time.

Each case is compiled through the real GIMPLE pipeline and its stdout must
equal CPython's on the same text. Exit 0 when every case matches.

Usage:  python3 test_codegen_mixed_kind_local.py
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gimple_runner import compile_mojo_to_gimple_exe

TIMEOUT_S = 30

CASES = {
    # The shape from the bug doc: bytes in one branch, a generator-tagged value
    # in the other, the name read after the loop as well.
    'bytes_branch_and_tagged_loop': """\
def g():
    yield 1
    yield "x"
    yield 3

def f(flag: Bool):
    if flag:
        buf = b"abc"
        print(len(buf))
        print(buf)
    else:
        for v in g():
            buf = v
            print(v)
        print(buf)

def main():
    f(True)
    f(False)
main()
""",
    # A list in place of the bytes: the same binding pair, one function.
    'list_and_tagged_loop_same_function': """\
def g():
    yield 1
    yield None
    yield 2

def main():
    x = [1, 2]
    print(len(x))
    for v in g():
        x = v
        print(x)
    print(x)
main()
""",
    # Straight-line store of the container after the tagged loop.
    'tagged_loop_then_container_store': """\
def g():
    yield 1
    yield "x"

def main():
    buf = 0
    for v in g():
        buf = v
    buf = b"zz"
    print(len(buf))
    print(buf)
main()
""",
}


def _cpython_stdout(src: str, wd: str) -> str:
    p = os.path.join(wd, 'ref.py')
    with open(p, 'w') as f:
        f.write(src)
    r = subprocess.run([sys.executable, p], capture_output=True, text=True,
                       timeout=TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"the CPython reference program failed: {r.stderr}")
    return r.stdout


def _compiled_stdout(src: str) -> str:
    exe = compile_mojo_to_gimple_exe(src)
    r = subprocess.run([exe], capture_output=True, text=True, timeout=TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"the compiled program exited {r.returncode}: {r.stderr[:300]}")
    return r.stdout


def main() -> int:
    failed = 0
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as wd:
        for name, src in CASES.items():
            try:
                want = _cpython_stdout(src, wd)
                got = _compiled_stdout(src)
            except Exception as e:
                print(f"FAIL  {name}: {str(e)[:400]}")
                failed += 1
                continue
            if got != want:
                print(f"FAIL  {name}: compiled stdout {got!r} != CPython {want!r}")
                failed += 1
            else:
                print(f"PASS  {name}")
    print(f"{len(CASES) - failed}/{len(CASES)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

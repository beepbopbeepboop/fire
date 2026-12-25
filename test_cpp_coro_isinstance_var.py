"""Regression: cpp-coro isinstance must not take the class by spelling.

Inside a coroutine compiled with MOJO_CORO=cpp, `isinstance(x, cls)` where
`cls` is a variable holding a class must lower to the runtime word question
(mojo_isinstance_word), not to a spelling-based static check that folds to
constant false (spelling-based static check took the class by name and
folded to constant false for a class held in a variable).
"""
import os
import sys
import tempfile

os.environ.setdefault('MOJO_CORO', 'cpp')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from mojo.middle import coro
import gimple_codegen

SRC = r'''
class Box:
    def __init__(self, v: int):
        self.v = v

async def check():
    cls = Box
    x = Box(42)
    if isinstance(x, cls):
        return 1
    return 0

def main():
    print(check().result)
'''


def main():
    with tempfile.TemporaryDirectory(prefix='cpp_isi_var_') as wd:
        src_path = os.path.join(wd, 'prog.mojo')
        with open(src_path, 'w') as f:
            f.write(SRC)
        with coro.pinned('cpp'):
            _c, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(SRC, filename=src_path)
    assert cpp_code, "expected cpp coro output"
    # The variable `cls` is not a type name; the lowering must use the
    # runtime word question, not the old spelling-based static check that
    # folded this to a constant 0.
    assert 'mojo_isinstance_word' in cpp_code, (
        "cpp-coro isinstance(x, cls) with cls a variable must lower to "
        "mojo_isinstance_word; got no mojo_isinstance_word in generated cpp")
    assert 'if ((0)) {' not in cpp_code, (
        "cpp-coro isinstance(x, cls) folded to constant false")
    print('PASS test_cpp_coro_isinstance_var')


if __name__ == '__main__':
    main()

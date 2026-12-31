#!/usr/bin/env python3
"""Regression: `Dict.get` on a struct field or a returned dict answers the
boxed `Optional` (bugs/CODEGEN_dict_get_on_a_field_or_call_result_is_not_boxed).

`emit_methods._dict_get_opt_ctype` used to box the result only when the
receiver was a local or parameter declared `Dict[K, V]`, so `self.d.get(k)`
and `m.get(k)` (with `m = make()`, `make() -> Dict[K, V]`) answered the bare
word: a stored 0 was falsy, and Mojo's `if h:` took the wrong branch. The
two missing sources are the struct field's declared annotation and the
callee's declared return annotation.

Run: `python3 test_dict_get_box_on_field_or_call.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''
struct Holder:
    var d: Dict[String, Int]

    def __init__(out self):
        self.d = Dict[String, Int]()
        self.d["a"] = 0

    def probe(mut self):
        var h = self.d.get("a")
        if h:
            print("field truthy")
        else:
            print("field falsy")
        print(h)

def make() -> Dict[String, Int]:
    var d = Dict[String, Int]()
    d["a"] = 0
    return d

def main() raises:
    var s = Holder()
    s.probe()
    var m = make()
    var q = m.get("a")
    if q:
        print("call truthy")
    else:
        print("call falsy")
    print(q)
'''
EXPECTED = (
    'field truthy\n'
    '0\n'
    'call truthy\n'
    '0\n'
)


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='dict_get_box_')
    src_path = os.path.join(td, 'prog.mojo')
    with open(src_path, 'w') as f:
        f.write(SOURCE)
    out = os.path.join(td, 'prog')
    cwd = os.getcwd()
    os.chdir(td)
    try:
        try:
            rc = driver.compile_program(src_path, SOURCE, output=out, run=False)
        except driver.BuildFailed as e:
            print(f'FAIL  link-mode build failed:\n{str(e)[:2000]}')
            return 1
        if rc != 0 or not os.path.exists(out):
            print(f'FAIL  compile_program rc={rc}, binary exists={os.path.exists(out)}')
            return 1
        ran = run_captured([out])
        if ran.returncode != 0:
            print(f'FAIL  binary exit {ran.returncode}: {ran.stderr[:500]}')
            return 1
        if ran.stdout != EXPECTED:
            print(f'FAIL  stdout {ran.stdout!r}, want {EXPECTED!r}')
            return 1
    finally:
        os.chdir(cwd)

    print('PASS  Dict.get on a struct field or a returned dict is boxed')
    return 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Regression: a method returning a maybe-none-FLAGGED word marks its result.

Two shapes where the returned word carries the maybe-none FLAG rather than a
BOX/DYN kind, so the emit_stmts return handler's kind test never recorded the
function in `_ret_boxed_word_funcs`:

1. A method returning a field that can hold `None` (the field read is marked
   `maybe_none` -- a flag, kind PLAIN -- by `_lme_struct_field`'s
   `field_may_hold_none` arm).

2. A transitive method wrapper (`return self.a(k)` where `a` is recorded): the
   inner call site now marks the result `maybe_none`, but the handler's kind
   test did not see the flag, so `b` was not recorded.

Each case is compiled through the real GIMPLE pipeline and its stdout must
equal CPython's on the same text. Exit 0 when every case matches.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import run_captured
from test_gimple_runner import compile_mojo_to_gimple_exe

CASES = {
    'field_return': """\
class G:
    def __init__(self):
        self.sol = None
    def get_sol(self):
        return self.sol
g = G()
v = g.get_sol()
if not v:
    print('not-v-ok')
else:
    print('BAD')
print(v is None)
""",
    'transitive_wrapper': """\
class Store:
    def __init__(self):
        self.d = {}
    def a(self, k):
        return self.d.get(k)
    def b(self, k):
        return self.a(k)
s = Store()
s.d['a'] = None
v = s.b('a')
if not v:
    print('not-v-ok')
else:
    print('BAD')
print(v is None)
""",
}


def _cpython_stdout(src: str, wd: str) -> str:
    p = os.path.join(wd, 'ref.py')
    with open(p, 'w') as f:
        f.write(src)
    r = run_captured([sys.executable, p])
    if r.returncode != 0:
        raise RuntimeError(f"the CPython reference program failed: {r.stderr}")
    return r.stdout


def _compiled_stdout(src: str) -> str:
    exe = compile_mojo_to_gimple_exe(src)
    r = run_captured([exe])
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

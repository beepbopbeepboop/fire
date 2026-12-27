#!/usr/bin/env python3
"""Regression: a free function's boxed `None` result must not be unboxed at the bind.

`stored(k)` returns `D.get(k)`, whose miss (and a stored `None`) is the
shared None BOX. The free-function call site (`emit_calls._lnc_boxed_word_ret`)
marks the result boxed + maybe-none + dyn, but `mark_boxed` also sets the
BIND-side flag, and a bind of a BIND-box word takes the unwrap path
(`mojo_box_word`), which turns the None box into its bare 0 bits -- so
`print(v)` said `0` and `v is None` said False. The fix marks the kind
without the bind flag, so the bind keeps the word.

Each case is compiled through the real GIMPLE pipeline and its stdout must
equal CPython's on the same text. Exit 0 when every case matches.

Usage:  python3 test_free_func_none_result_unboxed_at_bind.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import run_captured
from test_gimple_runner import compile_mojo_to_gimple_exe

WRAPPER = """\
D = {}
def stored(k):
    return D.get(k)
"""

CASES = {
    # The bug doc's repro, module-level bind.
    'module_level_none': WRAPPER + """
D['a'] = None
v = stored('a')
print(v)
print(v is None)
""",
    # The same repro, local bind inside a function.
    'local_bind_none': WRAPPER + """
def main():
    D['a'] = None
    v = stored('a')
    print(v)
    print(v is None)
main()
""",
    # A hit prints its own value; the unwrap is identity for a non-box.
    'hit_value': WRAPPER + """
D['a'] = 5
v = stored('a')
print(v)
print(v is None)
""",
    # Direct bind into a condition.
    'direct_in_condition': WRAPPER + """
D['a'] = None
if not stored('a'):
    print('not-v-ok')
else:
    print('BAD')
""",
    # Truthiness consumers on a bound local.
    'truthiness': WRAPPER + """
D['a'] = None
v = stored('a')
print(bool(v))
print(not v)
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
PY
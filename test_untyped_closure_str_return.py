"""Untyped closure str return regression for CODEGEN_closure_str_return_is_lost."""
import sys, os, subprocess, tempfile
sys.path.insert(0, '.')
import gimple_codegen
from build_config import find_gcc
from exec_budget import COMPILE_TIMEOUT_S, run_captured, wall_timeout_lines
GCC = find_gcc()
_PROJECT_DIR = '.'
_RUNTIME_INC = os.path.join(_PROJECT_DIR, 'runtime')

def cpython_stdout(src):
    import tempfile, sys, subprocess
    with tempfile.NamedTemporaryFile('w', suffix='.py', delete=False) as f:
        f.write(src)
    try:
        result = subprocess.run([sys.executable, f.name], capture_output=True, text=True)
        return result.stdout
    finally:
        os.unlink(f.name)

def compiled_stdout(src, mode='single-TU'):
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'case.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        c_src = gimple_codegen._run_pipeline(
            src, filename=entry,
            **({'do_imports': True} if mode == 'single-TU'
               else {'link_mode': True}))[0]
        c_file = os.path.join(td, 'case.c')
        exe = os.path.join(td, 'case.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
             os.path.join(_RUNTIME_INC, 'fire_runtime.c')],
            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            return f"GCC_ERROR: {cc.stderr}"
        run = run_captured([exe], subject='the compiled case')
        return run.stdout

CASES = {
    'bound-name': '''\
def outer(p):
    def inner(x):
        return p + x
    return inner

def main():
    g = outer("<")
    print(g(">"))
main()
''',
    'chained': '''\
def outer(p):
    def inner(x):
        return p + x
    return inner

def main():
    print(outer("[")("]"))
main()
''',
    'direct-call-in-factory': '''\
def outer(p):
    def inner(x):
        return x + p
    return inner("a")

def main():
    print(outer("b"))
main()
''',
}

def test_every_run_is_cpu_bounded():
    """Regression pin for the gate's wall-budget-under-load defect (2026-12-09:
    a 0.15 s program reached a 120 s wall budget while its job passed alone).

    No child run in this file may carry a wall `timeout=`: a wall budget reads
    a loaded machine as a compile bug. The run goes through `run_captured`
    (CPU bound, wall backstop); `exec_budget.wall_timeout_lines` is the shared
    AST walk, so the check cannot drift from the call sites it pins.
    """
    import ast
    with open(os.path.abspath(__file__)) as f:
        wall = wall_timeout_lines(ast.parse(f.read()))
    assert not wall, (f"wall-clock timeout= at line(s) {wall}; route the run "
                      f"through run_captured")


if __name__ == '__main__':
    test_every_run_is_cpu_bounded()
    for name, src in CASES.items():
        want = cpython_stdout(src)
        for mode in ('single-TU', 'link-mode'):
            got = compiled_stdout(src, mode)
            assert got == want, f"FAIL {name} {mode}: {got!r} != {want!r}"
        print(f"PASS {name}: {want!r}")
    print("PASS")

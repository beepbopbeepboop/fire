#!/usr/bin/env python3
"""GIR self-host worklist part 7 part 2 part 1: the `print(..., file=sys.stderr)` corpus program.

`_gen_print` (mojo/backend_gimple/emit_infra.py) routes a print to `mojo_print_stderr` only when it
sees the AST shape `print(..., file=sys.stderr)` (`kw_name == 'file' and gen._is_sys_stderr(kw_val)`,
emit_infra.py:13378). The reference corpus had no program of that shape, so the cheap CPython-vs-gimple
comparison had nothing that could observe the arm at all.

This test pins the program part 1 lands, `tools/pydiff_corpus/funcs/42_print_file_stderr.py`:

  1. It exists and is listed in `tools/pydiff_ok.txt`.
  2. Its source keeps the shapes the arm needs -- `import sys`, a statement-level
     `print(..., file=sys.stderr)`, and a stdout `print(..., sep=..., end=...)` control -- and it
     reads no input and no files.
  3. Under `tools/pydiff.py` it prints exactly what CPython prints (`1 programs: OK 1`).

The regression it catches: deleting or unpinning the program, or a backend change that misroutes
`file=sys.stderr` to stdout (pydiff compares stdout, and the stderr line's absence from CPython's
stdout is what makes the misroute visible). The self-hosted verdict for the same program is part 2
part 2's test, not this one.

Run under `python3 tools/memslot.py --gb 8 --label t -- python3 test_gir_selfhost_worklist_part7_part2_part1.py`
(exit 0 = PASS).
"""
import ast
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs', '42_print_file_stderr.py')
RELPATH = 'funcs/42_print_file_stderr.py'
OK_LIST = os.path.join(HERE, 'tools', 'pydiff_ok.txt')
PYDIFF = os.path.join(HERE, 'tools', 'pydiff.py')


def is_sys_stderr(node) -> bool:
    """The shape `_is_sys_stderr` matches: `sys.stderr`, nothing else."""
    return (isinstance(node, ast.Attribute) and node.attr == 'stderr'
            and isinstance(node.value, ast.Name) and node.value.id == 'sys')


def is_print_call(node) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == 'print')


def check_registered() -> list:
    """The file exists and its pydiff_ok.txt line is there."""
    if not os.path.isfile(PROGRAM):
        return ['missing corpus program tools/pydiff_corpus/' + RELPATH]
    failures = []
    with open(OK_LIST, encoding='utf-8') as f:
        listed = [ln.strip() for ln in f if ln.strip() and not ln.startswith('#')]
    if RELPATH not in listed:
        failures.append(RELPATH + ' is not listed in tools/pydiff_ok.txt')
    return failures


def check_shape() -> list:
    """Every acceptance shape of the program, read off its AST."""
    with open(PROGRAM, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=PROGRAM)
    failures = []

    imports_sys = any(isinstance(n, ast.Import) and any(a.name == 'sys' for a in n.names)
                      for n in ast.walk(tree))
    if not imports_sys:
        failures.append('the program does not `import sys` (file= must be the real sys.stderr)')

    # A statement-level print("...", file=sys.stderr), not a call nested in an
    # expression where the arm would never see it.
    stmt_file = [n.lineno for n in ast.walk(tree)
                 if isinstance(n, ast.Expr) and is_print_call(n.value)
                 and any(kw.arg == 'file' and is_sys_stderr(kw.value)
                         for kw in n.value.keywords)]
    if not stmt_file:
        failures.append('no statement-level print(..., file=sys.stderr) call')

    # The stdout control: one print with both sep= and end= and no file=.
    sep_end = [n.lineno for n in ast.walk(tree)
               if is_print_call(n)
               and {'sep', 'end'} <= {kw.arg for kw in n.keywords}
               and not any(kw.arg == 'file' for kw in n.keywords)]
    if not sep_end:
        failures.append('no stdout print(..., sep=..., end=...) control call')

    # Deterministic, reads no input and no files (the pydiff contract).
    reads = [n.lineno for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id in ('input', 'open')]
    reads += [n.lineno for n in ast.walk(tree)
              if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
              and n.value.id == 'sys' and n.attr == 'stdin']
    if reads:
        failures.append('the program reads input/files at line(s) %s'
                        % ', '.join(str(x) for x in reads))
    return failures


def check_reference() -> list:
    r = subprocess.run([sys.executable, PYDIFF, PROGRAM],
                       capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0 or '1 programs: OK 1' not in r.stdout:
        return ['reference pydiff does not match CPython for funcs/42:\n'
                + r.stdout + r.stderr]
    return []


def main() -> int:
    failures = check_registered()
    if not os.path.isfile(PROGRAM):
        # Nothing else can be read; one clear message beats a traceback.
        for msg in failures:
            print('FAIL: ' + msg)
        return 1
    failures += check_shape() + check_reference()
    for msg in failures:
        print('FAIL: ' + msg)
    if failures:
        return 1
    print('PASS: funcs/42 has the file=sys.stderr shape, is registered, and matches CPython')
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""GIR self-host worklist part 7, part 2: pin the `file=sys.stderr` arm of `_gen_print`.

`_gen_print` (mojo/backend_gimple/emit_infra.py) routes `print(..., file=sys.stderr)` to
`mojo_print_stderr` and every other print to `mojo_print`. Its keyword loop reads each keyword NAME
through the same-module `str` view before comparing it: the self-hosted compiled path keeps a raw
`(str, Expr)` tuple element's name as an erased word, so a bare `kw_name == 'file'` misses and
`file=sys.stderr` prints to stdout with `end=`/`sep=` dropped. The normalisation is
`kw_name = ggc._ggc_as_str(kw_name)`, placed before the `'file'` comparison. Only the self-hosted
binary shows the defect; the reference path's names are already `str`.

Two halves:
  1. Structural guard (cheap, always runnable): parses `emit_infra.py`, finds `_gen_print`, and
     requires every `kw_name = ...` assignment inside it to be `ggc._ggc_as_str(...)` and to come
     before the first `'file'` comparison. Also requires the corpus program
     `funcs/42_print_file_stderr.py` to be registered in `tools/pydiff_ok.txt` (the program itself
     landed with part 1: `tools/pydiff_corpus/funcs/42_print_file_stderr.py` and its
     `tools/pydiff_ok.txt` line).
  2. Self-hosted probe (needs the built binary): with `SELFHOST_OUT=<dir>`, runs
     `tools/selfhost_probe.py probe <dir>` on funcs/42 and requires verdict `identical`. With
     `SELFHOST_OUT` unset the probe half FAILS, naming the variable: an unset variable must not
     read as a pass.

Acceptance provenance: the `file=sys.stderr` arm; `mojo_print_stderr` for the stderr statement and
`mojo_print` for the stdout ones (the `sep=`/`end=` control in funcs/42). Measured from
`python3 fire.py --dump-full` on the candidate program (28,022-line `.ci`).

Run:    python3 test_gir_selfhost_worklist_part7_part2.py
Probe:  SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part2.py
Exit 0 only when both halves pass.
"""
import ast
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_infra.py')
PROBE = os.path.join(HERE, 'tools', 'selfhost_probe.py')
PROGRAM_REL = 'funcs/42_print_file_stderr.py'
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', PROGRAM_REL)
OK_LIST = os.path.join(HERE, 'tools', 'pydiff_ok.txt')


def _is_ggc_as_str(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == '_ggc_as_str'
            and isinstance(node.func.value, ast.Name) and node.func.value.id == 'ggc')


def check_structure() -> int:
    with open(SRC, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == '_gen_print'), None)
    if fn is None:
        print('FAIL: _gen_print not found in emit_infra.py')
        return 1
    sites = [n for n in ast.walk(fn)
             if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == 'kw_name' for t in n.targets)]
    if not sites:
        print('FAIL: no `kw_name = ...` normalisation found in _gen_print')
        return 1
    for site in sites:
        if not _is_ggc_as_str(site.value):
            print('FAIL: line %d: keyword name is `%s`, not ggc._ggc_as_str(...)'
                  % (site.lineno, ast.unparse(site.value)))
            return 1
    file_cmps = [n.lineno for n in ast.walk(fn)
                 if isinstance(n, ast.Compare) and isinstance(n.left, ast.Name)
                 and n.left.id == 'kw_name'
                 and any(isinstance(c, ast.Constant) and c.value == 'file'
                         for c in n.comparators)]
    if not file_cmps:
        print("FAIL: no `kw_name == 'file'` comparison found in _gen_print")
        return 1
    if min(s.lineno for s in sites) > min(file_cmps):
        print("FAIL: kw_name normalisation (line %d) comes after the 'file' comparison (line %d)"
              % (min(s.lineno for s in sites), min(file_cmps)))
        return 1
    print('PASS: %d kw_name normalisation(s) in _gen_print use ggc._ggc_as_str, before the '
          "'file' comparison" % len(sites))

    if not os.path.isfile(PROGRAM):
        print('FAIL: missing corpus program ' + PROGRAM)
        return 1
    with open(OK_LIST, encoding='utf-8') as f:
        listed = {ln.strip() for ln in f if ln.strip() and not ln.startswith('#')}
    if PROGRAM_REL not in listed:
        print('FAIL: %s is not in tools/pydiff_ok.txt' % PROGRAM_REL)
        return 1
    print('PASS: %s is registered in tools/pydiff_ok.txt' % PROGRAM_REL)
    return 0


def check_probe() -> int:
    out_dir = os.environ.get('SELFHOST_OUT', '')
    if not out_dir:
        print('FAIL: SELFHOST_OUT is unset; point it at the directory holding a built '
              'mojo_selfhost (tools/selfhost_probe.py build <dir>)')
        return 1
    if not os.path.isfile(os.path.join(out_dir, 'mojo_selfhost')):
        print('FAIL: no mojo_selfhost binary in SELFHOST_OUT=%s' % out_dir)
        return 1
    name = os.path.splitext(os.path.basename(PROGRAM))[0]
    r = subprocess.run([sys.executable, PROBE, 'probe', out_dir, PROGRAM],
                       capture_output=True, text=True)
    print(r.stdout, end='')
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith(name + ' ')]
    if r.returncode != 0 or not lines:
        print('FAIL: probe reported a difference (or did not report %s)' % name)
        return 1
    if 'identical' not in lines[-1]:
        print('FAIL: verdict for %s is not identical: %s' % (name, lines[-1]))
        return 1
    print('OK: %s matches the reference' % name)
    return 0


def main() -> int:
    structural = check_structure()
    probe = check_probe()
    return 1 if (structural or probe) else 0


if __name__ == '__main__':
    sys.exit(main())

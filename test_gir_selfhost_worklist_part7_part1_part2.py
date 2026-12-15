#!/usr/bin/env python3
"""GIR self-host worklist part 7 part 1 part 2: the defaults dict mirrors the value twin.

`_gen_stmt_ExprStmt`'s by-name padding loop (mojo/backend_gimple/emit_stmts.py)
fills an omitted parameter from the callee's declared defaults through
`_dflt_by_pos_s`, a dict keyed by parameter name. Measured against a from-tree
self-hosted binary, this loop's defaults path must mirror the value twin
`_lnc_pad_args` (emit_calls.py) exactly: the recorded pairs read through
`ggc._pdefs_for` (typed-local presence tests), UNPACKED into the dict keyed by
the plain name, looked up by `_as_str(slot_name)`. The earlier statement-twin
forms all misaligned in the binary: subscripting the loop-built pairs padded
an omitted parameter with the NEXT slot's default, and routing the unpacking
build's key/lookup through the cross-module `ggc._ggc_as_str` view missed
outright (omitted slots padded 0) -- while the value twin's forms probe
`identical` in value position against the same binary (same slot layout, same
recorded pairs). The kwarg LOOKUP (`_kwn_here`, part 1) keeps
`ggc._ggc_as_str`; only the defaults dict takes the value twin's forms.

Two halves:
  1. Structural + reference (cheap, always runnable): parses emit_stmts.py,
     requires the `_dflt_by_pos_s` build to unpack each pair keyed by the plain
     name from `ggc._pdefs_for`, its `.get(...)` lookup to be `_as_str(...)`,
     and requires
     `funcs/43_kwargs_statement_default_view.py` (statement-level keyword
     calls whose omitted parameters carry `str` defaults, in by-name,
     trailing and post-`*args` slots) to be registered in
     `tools/pydiff_ok.txt` and to match CPython under `tools/pydiff.py`.
  2. Self-hosted probe (needs the built binary): with `SELFHOST_OUT=<dir>`,
     runs `tools/selfhost_probe.py probe <dir>` on funcs/43 and requires the
     verdict `identical`. With `SELFHOST_OUT` unset the probe half FAILS,
     naming the variable: an unset variable must not read as a pass.

Run:    python3 test_gir_selfhost_worklist_part7_part1_part2.py
Probe:  SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py
Exit 0 only when both halves pass (the reference half alone does not prove
the part; it only proves the corpus case is well formed).
"""
import ast
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_stmts.py')
PROBE = os.path.join(HERE, 'tools', 'selfhost_probe.py')
PYDIFF = os.path.join(HERE, 'tools', 'pydiff.py')
PROGRAM_REL = 'funcs/43_kwargs_statement_default_view.py'
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', PROGRAM_REL)
OK_LIST = os.path.join(HERE, 'tools', 'pydiff_ok.txt')


def _is_as_str(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == '_as_str')


def _is_pdefs_for(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == '_pdefs_for'
            and isinstance(node.func.value, ast.Name) and node.func.value.id == 'ggc')


def check_structure() -> int:
    with open(SRC, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == '_gen_stmt_ExprStmt'), None)
    if fn is None:
        print('FAIL: _gen_stmt_ExprStmt not found in emit_stmts.py')
        return 1

    builds = [n for n in ast.walk(fn)
              if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == '_dflt_by_pos_s'
                      for t in n.targets)]
    if not builds:
        print('FAIL: no `_dflt_by_pos_s = ...` defaults dict found in _gen_stmt_ExprStmt')
        return 1
    for site in builds:
        v = site.value
        if not isinstance(v, ast.DictComp) or len(v.generators) != 1:
            print('FAIL: line %d: defaults dict is `%s`, not a one-generator dict comprehension'
                  % (site.lineno, ast.unparse(v)))
            return 1
        gen = v.generators[0]
        if not isinstance(gen.target, ast.Tuple) or len(gen.target.elts) != 2:
            print('FAIL: line %d: defaults-dict comprehension iterates `%s` without unpacking '
                  'the (name, default) pair' % (site.lineno, ast.unparse(gen.target)))
            return 1
        if ast.unparse(v.key) != ast.unparse(gen.target.elts[0]):
            print('FAIL: line %d: defaults-dict key is `%s`, not the plain unpacked name `%s`'
                  % (site.lineno, ast.unparse(v), ast.unparse(gen.target.elts[0])))
            return 1
        if ast.unparse(v.value) != ast.unparse(gen.target.elts[1]):
            print('FAIL: line %d: defaults-dict value is `%s`, not the unpacked default `%s`'
                  % (site.lineno, ast.unparse(v.value), ast.unparse(gen.target.elts[1])))
            return 1
        for sub in ast.walk(v):
            if isinstance(sub, ast.Subscript):
                print('FAIL: line %d: defaults-dict build subscripts a recorded pair: `%s`'
                      % (site.lineno, ast.unparse(v)))
                return 1
    srcs = [n for n in ast.walk(fn)
            if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == '_dflts' for t in n.targets)]
    if not srcs:
        print('FAIL: no `_dflts = ...` recorded-defaults source found in _gen_stmt_ExprStmt')
        return 1
    for site in srcs:
        if not _is_pdefs_for(site.value):
            print('FAIL: line %d: recorded defaults come from `%s`, not '
                  'ggc._pdefs_for(gen, fname, raw_name)' % (site.lineno, ast.unparse(site.value)))
            return 1
    print('PASS: %d defaults-dict build(s) unpack each pair keyed by the plain name, '
          'from ggc._pdefs_for' % len(builds))

    lookups = [n for n in ast.walk(fn)
               if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == 'get'
               and isinstance(n.func.value, ast.Name)
               and n.func.value.id == '_dflt_by_pos_s']
    if not lookups:
        print('FAIL: no `_dflt_by_pos_s.get(...)` lookup found in _gen_stmt_ExprStmt')
        return 1
    for site in lookups:
        if not site.args or not _is_as_str(site.args[0]):
            print('FAIL: line %d: defaults-dict lookup is `%s`, not _as_str(...)'
                  % (site.lineno, ast.unparse(site)))
            return 1
    print('PASS: %d defaults-dict lookup(s) use _as_str' % len(lookups))

    if not os.path.isfile(PROGRAM):
        print('FAIL: missing corpus program ' + PROGRAM)
        return 1
    with open(OK_LIST, encoding='utf-8') as f:
        listed = {ln.strip() for ln in f if ln.strip() and not ln.startswith('#')}
    if PROGRAM_REL not in listed:
        print('FAIL: %s is not in tools/pydiff_ok.txt' % PROGRAM_REL)
        return 1
    r = subprocess.run([sys.executable, PYDIFF, PROGRAM], capture_output=True, text=True)
    if r.returncode != 0 or '1 programs: OK 1' not in r.stdout:
        print('FAIL: reference pydiff does not match CPython for funcs/43:\n' + r.stdout + r.stderr)
        return 1
    print('PASS: funcs/43 is registered and the reference matches CPython')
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

#!/usr/bin/env python3
"""Pinning regression for two c-analyzer consumer failures in the C++
(coroutine-companion) and link paths.

Both were found by building one real consumer program instead of one module
path at a time, and both are defects of THIS compiler, not of the c-analyzer.

Case 1 — an imported module's coroutine companion could not compile at all.
`c_common/scriptutil.py`'s `_iter_filenames` delegates to
`fsutil.process_filenames(filenames, relroot=relroot)`, whose keyword-only
`include` / `exclude` parameters are inferred `MojoSet *` from the body. The
shared generator-call binder padded the omitted defaults with
`_default_expr_to_pair`'s UNTYPED answer (`mojo_box_none()`, an int64_t), so
the companion emitted

    _mojogen_fsutil_process_filenames_start(..., mojo_box_none(), ...)

against `MojoSet *` slots: g++ "invalid conversion from 'int64_t' to
'MojoSet*'", the companion object was dropped, and a program that merely
`import c_common.scriptutil` failed to link with undefined
`_mojogen_c_common_scriptutil__iter_filenames_*`. The binder now types every
padded default by the CALLEE's own slot (and a boxed None is also TRUTHY, so
`if include:` used to see a value where Python passes None). The same
untyped-padding omission was closed in the other three coroutine-body padding
sites in `cpp_core.py`.

Case 2 — one module reached by two spellings missed its own generators.
`_generator_home_api` is keyed by a module QUALIFIER, and its writers
disagreed about the spelling: the C++ path filed under the per-compile
canonical spelling (`_func_qualifier`), the A3 (stack-switch) path filed
under `module_qualifier(gen.module_name)`, while a reader files its lookup
under the spelling its OWN import binding derived. With
`import c_analyzer.match` in the program, `c_common.strutil`'s canonical
spelling is `c_common.strutil` (it was reached as `import c_common.strutil`),
so its A3 generator `_iter_significant_lines` was filed as
`c_common_strutil::...`, while `c_common/tables.py`'s `from . import strutil`
looks up `strutil::...`. The miss made
`next(strutil._iter_significant_lines(infile))` an "unresolved callee", which
dropped `read_table`/`parse_table` out of the compiled path into their weak
"unavailable in compiled mode" stubs. Both writers now file every spelling
this compile can derive (`funcs_shared.generator_home_spellings`).

Case 2's program also exercises the cross-module generator routing and the
read_table/parse_table/filter_forward consumer paths that the c-analyzer
rounds landed, in ONE program (the shape a real consumer has).

Case 3 is the same program with the second loop's target REUSING the first
loop's name (`row`). The first loop binds `row` to a string, so the
tuple-unpack of `parse_table`'s `(row, filename)` rows must retype the name
rather than store a `MojoList *` into a `char *` (or boxed-word) declaration
kept by first-decl-wins. Before the fix the second loop printed the row's
element pointers as integers (`(502691856464, 502691856480)`).

The consumer sources are the REAL c-analyzer modules; expected stdout comes
from CPython running the same program, so nothing is hard-coded. SKIPs (exit
0) when the CPython source tree is absent.

Run: `python3 test_c_analyzer_plan_shapes_pinned.py`  (~30 s)
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIRE = HERE / 'fire.py'
CA_SRC = Path(os.environ.get('PYTHON_SRC', '/Users/mrs/net/Python-3.14.6')) / 'Tools' / 'c-analyzer'

IMPORT_ONLY = """\
import c_common.scriptutil


def main():
    print('ok')


main()
"""

CONSUMER = """\
import c_common.scriptutil
from c_analyzer.match import filter_forward
from c_common.tables import parse_table, read_table


def main():
    for row in read_table('data.tsv', 'a\\tb'):
        print(row)
    for row, fname in parse_table(['a\\tb', '1\\t2'], '\\t'):
        print(row)
    for _ in filter_forward([], markpublic=True):
        pass
    print('done')


main()
"""


def _run(argv, cwd):
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True)


def _build_and_run(src_dir, name):
    """Build `name`.py with the compiled path and run it; return
    (ok, built_ok, stdout, detail)."""
    src = src_dir / f'{name}.py'
    out = src_dir / f'{name}_bin'
    built = _run([sys.executable, str(FIRE), 'build', str(src), '-o', str(out)],
                 cwd=src_dir)
    if built.returncode != 0 or not out.exists():
        return False, False, '', (built.stdout + built.stderr)[-4000:]
    got = _run([str(out)], cwd=src_dir)
    return True, True, got.stdout, (got.stderr or '')


def main() -> int:
    if not CA_SRC.is_dir():
        print(f'SKIP: missing source tree {CA_SRC}')
        return 0
    scratch = HERE / '.tmp'
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as td:
        ca = Path(td) / 'ca'
        shutil.copytree(CA_SRC, ca, ignore=shutil.ignore_patterns('__pycache__'))
        (ca / 'data.tsv').write_text('a\tb\n1\t2\n3\t4\n')
        (ca / 'import_only.py').write_text(IMPORT_ONLY)
        (ca / 'consumer.py').write_text(CONSUMER)

        # Case 1: the imported module's own coroutine companion must compile
        # and link (before the fix this link failed on the process_filenames
        # symbols of the dropped companion object).
        ok, built_ok, got, detail = _build_and_run(ca, 'import_only')
        if not (ok and got == 'ok\n'):
            print('FAIL: importing c_common.scriptutil did not build/run\n'
                  + detail)
            return 1

        # Case 2: the consumer program's stdout must equal CPython's.
        ref = _run([sys.executable, str(ca / 'consumer.py')], cwd=ca)
        if ref.returncode != 0:
            print('FAIL: CPython reference run failed\n' + ref.stderr)
            return 1
        ok, built_ok, got, detail = _build_and_run(ca, 'consumer')
        if not ok:
            print('FAIL: consumer build/link failed '
                  '(an undefined _mojogen_* symbol is case 1; a refusal is '
                  'case 2)\n' + detail)
            return 1
        if got != ref.stdout:
            print('FAIL: consumer stdout differs from CPython\n'
                  f'  CPython: {ref.stdout!r}\n'
                  f'  compiled: {got!r}')
            return 1
    print('PASS  test_c_analyzer_plan_shapes_pinned')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

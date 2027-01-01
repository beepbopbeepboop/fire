#!/usr/bin/env python3
"""Regressions for the import-extern PREAMBLE's two halves: the mangled NAME
and the declared SIGNATURE must be the ones the call site / definition use.

Case 1 — a FUNCTION-SCOPED non-aliased import bound inside a CLASS METHOD
(`from sub import f` in a method body) must let the import-extern preamble
declare the SAME mangled C name the call site uses, even though the preamble
(`gen_module`'s import-extern stub pass) runs AFTER the function scope that
bound the import has been popped.

Case 2 — an UNANNOTATED imported function must be declared with the
DEFINER's inferred return, not `module_loader`'s text-scan `int64_t`
default, even when the defining unit is not part of this translation unit.

Case 3 — the same order gap with a VOID definer: an unannotated function with
no value return emits `void f(...)`, and an `int64_t` importer extern against
that definition is the same `conflicting types` error. `void` must therefore be
carried across, not discarded as "no answer".

Run:  python3 test_gimple_function_scoped_import_extern.py
"""
import os
import re
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import build_config  # noqa: E402
import gimple_codegen  # noqa: E402
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402

RUNTIME_INC = os.path.join(_HERE, 'runtime')

FILES = {
    'sub.py': (
        'def f(x) -> String:\n'
        '    return "v" + String(x)\n'
    ),
    'main.py': (
        'class M:\n'
        '    def go(self):\n'
        '        from sub import f\n'
        '        return f(3)\n'
        '\n'
        'def main():\n'
        '    print("ok")\n'
        '\n'
        'main()\n'
    ),
}

RETURN_FILES = {
    'z_def.py': (
        'def f(x):\n'
        '    a = [x]\n'
        '    b = [x + 1]\n'
        '    return a, b\n'
    ),
    'a_uses.py': (
        'from z_def import f\n'
        '\n'
        'def go():\n'
        '    a, b = f(1)\n'
        '    return a\n'
    ),
}

VOID_FILES = {
    'v_def.py': (
        'def f(x):\n'
        '    print(x)\n'
    ),
    'b_uses.py': (
        'from v_def import f\n'
        '\n'
        'def go():\n'
        '    f(1)\n'
        '    return 0\n'
    ),
}


def _compile_single_tu(entry_src, entry_path):
    return gimple_codegen._run_pipeline(
        entry_src, filename=entry_path, do_imports=True)[0]


def _gcc_syntax(c_src, td, name):
    c_file = os.path.join(td, name)
    with open(c_file, 'w') as fh:
        fh.write(c_src)
    return subprocess.run(
        [build_config.find_gcc(), '-fgimple', '-fsyntax-only', '-Os', '-g',
         '-ftrivial-auto-var-init=zero', f'-I{RUNTIME_INC}', c_file],
        capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)


def _call_decl_case(failures):
    with tempfile.TemporaryDirectory() as td:
        for rel, body in FILES.items():
            fp = os.path.join(td, rel)
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            with open(fp, 'w') as fh:
                fh.write(body)
        entry = os.path.join(td, 'main.py')
        c_src = _compile_single_tu(FILES['main.py'], entry)

        m = re.search(r'_t1 = (\w+) \(_t2\)', c_src)
        if not m:
            failures.append('could not find the call to f inside M.go')
        else:
            callee = m.group(1)
            if not re.search(
                    r'(?:extern\s+)?[\w *]+\s*%s\s*\(' % re.escape(callee),
                    c_src):
                failures.append(
                    f'no declaration or definition names the call-site '
                    f'symbol `{callee}`')

        cc = _gcc_syntax(c_src, td, 'import_extern.c')
        if 'implicit declaration' in cc.stderr or 'int-conversion' in cc.stderr \
                or 'makes pointer from integer' in cc.stderr:
            failures.append('gcc: ' + cc.stderr.strip()[:800])
        elif cc.returncode != 0:
            failures.append('gcc -fsyntax-only failed: ' + cc.stderr.strip()[:800])


def _unannotated_return_case(failures):
    with tempfile.TemporaryDirectory() as td:
        for rel, body in RETURN_FILES.items():
            with open(os.path.join(td, rel), 'w') as fh:
                fh.write(body)
        sys.path.insert(0, td)
        try:
            importer = gimple_codegen._run_pipeline(
                RETURN_FILES['a_uses.py'], filename=os.path.join(td, 'a_uses.py'),
                do_imports=False)[0]
            definer = _compile_single_tu(
                RETURN_FILES['z_def.py'], os.path.join(td, 'z_def.py'))
        finally:
            sys.path.remove(td)

        m = re.search(r'(_t\d+) = (\w+) \(_t\d+\);', importer)
        if not m:
            failures.append('could not find the call to f inside go()')
        else:
            temp, callee = m.group(1), m.group(2)
            ext = re.search(
                r'extern\s+([\w *]+?)\s+%s\s*\(' % re.escape(callee), importer)
            if not ext:
                failures.append(f'no extern declaration for `{callee}`')
            elif ext.group(1).strip() != 'MojoList *':
                failures.append(
                    f'extern `{callee}` declared `{ext.group(1).strip()}`, '
                    f'expected the definer\'s `MojoList *`')
            if not re.search(r'MojoList \* %s;' % re.escape(temp), importer):
                failures.append(
                    f'call temp `{temp}` is not declared `MojoList *`')

        if not re.search(r'MojoList \* \w+ \(\w+ x\)', definer):
            failures.append('definer prototype is not `MojoList *`')

        cc = _gcc_syntax(importer, td, 'unannotated_return.c')
        if 'conflicting types' in cc.stderr:
            failures.append('gcc: ' + cc.stderr.strip()[:800])
        elif 'int-conversion' in cc.stderr \
                or 'makes pointer from integer' in cc.stderr \
                or 'integer from pointer' in cc.stderr:
            failures.append('gcc: ' + cc.stderr.strip()[:800])
        elif cc.returncode != 0:
            failures.append('gcc -fsyntax-only failed: ' + cc.stderr.strip()[:800])


def _void_return_case(failures):
    with tempfile.TemporaryDirectory() as td:
        for rel, body in VOID_FILES.items():
            with open(os.path.join(td, rel), 'w') as fh:
                fh.write(body)
        sys.path.insert(0, td)
        try:
            importer = gimple_codegen._run_pipeline(
                VOID_FILES['b_uses.py'], filename=os.path.join(td, 'b_uses.py'),
                do_imports=False)[0]
            definer = _compile_single_tu(
                VOID_FILES['v_def.py'], os.path.join(td, 'v_def.py'))
        finally:
            sys.path.remove(td)

        m = re.search(r'(\w+) \(_t\d+\);', importer)
        if not m:
            failures.append('could not find the call to f inside go()')
        else:
            callee = m.group(1)
            ext = re.search(
                r'extern\s+([\w *]+?)\s+%s\s*\(' % re.escape(callee), importer)
            if not ext:
                failures.append(f'no extern declaration for `{callee}`')
            elif ext.group(1).strip() != 'void':
                failures.append(
                    f'extern `{callee}` declared `{ext.group(1).strip()}`, '
                    f'expected the definer\'s `void`')

        if not re.search(r'void \w+ \(\w+ x\)', definer):
            failures.append('definer prototype is not `void`')


def main():
    failures = []
    _call_decl_case(failures)
    _unannotated_return_case(failures)
    _void_return_case(failures)
    if failures:
        for f in failures:
            print('FAIL  function_scoped_import_extern:', f)
        return 1
    print('PASS  function_scoped_import_extern')
    return 0


if __name__ == '__main__':
    sys.exit(main())
PY
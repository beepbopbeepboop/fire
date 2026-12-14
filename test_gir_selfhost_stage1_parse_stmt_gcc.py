#!/usr/bin/env python3
"""GIR self-host worklist part 2 part 1 part 2 part 1: `return
self._parse_funcdef([])` in a class method must emit gcc-clean GIMPLE.

Filed from the stage1 gcc run: lines in the generated C for
`Parser._parse_stmt` (`fire_compiler.py`) reported `expected expression
before '(' token` on `self._advance(); return self._parse_funcdef([])` and
`return self._parse_assert()`, plus `invalid argument to gimple call`.
The generating lowering now routes bool-default / zero word-literal
padding through SSA temps (`fcd1628a9`; this repro fails with exactly
those diagnostics at `fcd1628a9^`); this pins that at the
`compile_to_gimple(..., do_imports=False)` surface named in the bug doc
with a real `gcc -fsyntax-only` verdict rather than a text-only check.

Run:  python3 tools/memslot.py --gb 8 --label stage1-parse-stmt -- \
        python3 test_gir_selfhost_stage1_parse_stmt_gcc.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_config  # noqa: E402
import gimple_codegen  # noqa: E402

RUNTIME_INC = os.path.join(HERE, 'runtime')

REPRO_SRC = (
    'class Parser:\n'
    '    def _advance(self):\n'
    '        return None\n'
    '    def _parse_funcdef(self, decorators=None, is_async=False):\n'
    '        return "funcdef"\n'
    '    def _parse_assert(self, is_comptime=False):\n'
    '        return "assert"\n'
    '    def _parse_stmt(self, kind):\n'
    '        if kind == "def":\n'
    '            self._advance(); return self._parse_funcdef([])\n'
    '        if kind == "assert": return self._parse_assert()\n'
    '        return "other"\n'
    '\n'
    'print(Parser()._parse_stmt("def"))\n'
    'print(Parser()._parse_stmt("assert"))\n'
)


def main() -> int:
    failures = []
    tmp_root = os.path.join(HERE, '.tmp')
    os.makedirs(tmp_root, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp_root) as td:
        repro = os.path.join(td, 'repro.mojo')
        with open(repro, 'w') as f:
            f.write(REPRO_SRC)

        c_src = gimple_codegen.compile_to_gimple(
            REPRO_SRC, do_imports=False, filename=repro)

        c_file = os.path.join(td, 'repro.c')
        with open(c_file, 'w') as f:
            f.write(c_src)
        cc = subprocess.run(
            [build_config.find_gcc(), '-fgimple', '-fsyntax-only', '-Os', '-g',
             '-ftrivial-auto-var-init=zero', f'-I{RUNTIME_INC}', c_file],
            capture_output=True, text=True, timeout=600)
        for diag in ('expected expression', 'invalid argument to gimple call'):
            if diag in cc.stderr:
                failures.append('gcc diagnostic %r present:\n%s'
                                % (diag, cc.stderr.strip()[:800]))
        if cc.returncode != 0:
            failures.append('gcc -fsyntax-only failed rc=%d:\n%s'
                            % (cc.returncode, cc.stderr.strip()[:1200]))

    if failures:
        for msg in failures:
            print('FAIL:', msg)
        return 1
    print('PASS: return self._parse_funcdef([]) / self._parse_assert() '
          'emit gcc-clean GIMPLE (gcc -fsyntax-only exits 0, no '
          'expected-expression diagnostic)')
    return 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""GIR self-host worklist part 2 part 1 part 2 part 2: the delegating
`binder_bound=binder_bound` wrapper call must not emit a `-` / `-2` fragment.

Filed from the stage1 gcc run (`gimple_codegen.py:5696` "expected expression
before '-' token", `:5697` "non-trivial conversion in 'integer_cst'"): the
generated C for `GimpleGen._expand_sole_spread_into_fixed_slots` delegates to
the module function `ggc._expand_sole_spread_into_fixed_slots`, omitting its
`hint_names=None` / `hint_star=-2` defaults and writing only the trailing
`binder_bound=binder_bound` keyword, whose value is a bare name. The padded
`-2` default was spelled as cast-of-negative-literal text, which gcc rejects
in GIMPLE. The generating lowering now routes negative word literals through
the magnitude-temp-plus-negate spelling (`_is_int_literal_for_word` in
`mojo/backend_gimple/emit_resolve.py`); this pins that at the
`compile_to_gimple(..., do_imports=False)` surface named in the bug doc,
with a real `gcc -fsyntax-only` verdict rather than a text-only check.

Run:  python3 tools/memslot.py --gb 8 --label stage1-binder-bound -- \
        python3 test_gir_selfhost_stage1_binder_bound_gcc.py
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

MOD_SRC = (
    'def expand(self, node, fname, fname_raw, arg_pairs, expected_params, '
    'arg_kinds, hint_names=None, hint_star=-2, binder_bound=False):\n'
    '    return hint_star\n'
)

REPRO_SRC = (
    'import mod as ggc\n'
    '\n'
    'class W:\n'
    '    def _expand_sole_spread_into_fixed_slots(self, node, fname, '
    'fname_raw, arg_pairs, expected_params, arg_kinds, '
    'binder_bound=False):\n'
    '        return ggc.expand(self, node, fname, fname_raw, arg_pairs, '
    'expected_params, arg_kinds, binder_bound=binder_bound)\n'
    '\n'
    'print(W()._expand_sole_spread_into_fixed_slots(1, 2, 3, 4, 5, 6, True))\n'
)


def main() -> int:
    failures = []
    tmp_root = os.path.join(HERE, '.tmp')
    os.makedirs(tmp_root, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp_root) as td:
        with open(os.path.join(td, 'mod.py'), 'w') as f:
            f.write(MOD_SRC)
        repro = os.path.join(td, 'repro.mojo')
        with open(repro, 'w') as f:
            f.write(REPRO_SRC)

        c_src = gimple_codegen.compile_to_gimple(
            REPRO_SRC, do_imports=False, filename=repro)

        # No cast-of-negative-literal spelling anywhere in the emitted C.
        for bad in ('(int64_t)-', '(int)-'):
            if bad in c_src:
                failures.append('emitted C contains cast text %r' % bad)

        # The wrapper's own call must not carry the `-` / `-2` fragment:
        # locate the actual call (not the extern declaration) and inspect
        # the statements emitted immediately before it for the padding.
        lines = c_src.splitlines()
        call_idx = [i for i, ln in enumerate(lines)
                    if 'mod_expand' in ln and '= mod_expand' in ln]
        if not call_idx:
            failures.append('no mod_expand call found in emitted C')
        else:
            window = '\n'.join(lines[max(0, call_idx[0] - 12):call_idx[0] + 1])
            if '-2' in window or '(int64_t)-' in lines[call_idx[0]] \
                    or '(int)-' in lines[call_idx[0]]:
                failures.append(
                    'wrapper call still carries the - / -2 fragment:\n' + window)
            if 'binder_bound' not in window:
                failures.append(
                    'wrapper call window does not bind binder_bound:\n' + window)

        c_file = os.path.join(td, 'repro.c')
        with open(c_file, 'w') as f:
            f.write(c_src)
        cc = subprocess.run(
            [build_config.find_gcc(), '-fgimple', '-fsyntax-only', '-Os', '-g',
             '-ftrivial-auto-var-init=zero', f'-I{RUNTIME_INC}', c_file],
            capture_output=True, text=True, timeout=600)
        for diag in ('expected expression', 'non-trivial conversion'):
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
    print('PASS: binder_bound=binder_bound wrapper emits no - / -2 fragment '
          'and gcc -fsyntax-only exits 0 with neither diagnostic')
    return 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Regression pin on the compiler's own sources: comptime alias calls
lower to the defining module's qualified symbol, never bare.

Historical defect (the `_conforms_to` half of the self-host link's two
undefined symbols): function-body `import mojo.middle.comptime as
_comptime_eval` aliases were invisible inside lifted lambdas, the
receiver fell through to a `(int64_t)0 /* ct param or undeclared */`
placeholder, and the call emitted the bare member name — an undefined
symbol at link. The fix records plain `import M as A` targets for
lifted closures and answers the module marker in `_lower_IdentExpr`;
the synthetic pin is
`test_codegen_selfhost_link_two_unqualified_calls_part1.py`.

Current source shape: the original lifted `_conforms_to_pred` lambda
(`lambda t, tr, _b=bases: _comptime_eval.conforms_to(t, tr, _b)`) was
later refactored into a `ConformancePredicate` whose lambdas call
same-module helpers, so there is no lifted conforms_to body to inspect
anymore. What remains on real sources — and what this pin checks — is
the same defect class at the alias call sites that still exist:
`emit_calls.py` calls `_comptime_eval.eval_const*` from function
bodies and `emit_infra.py` calls `comptime_eval.eval_const*`. A
single-translation-unit compile of each must lower every such call to
`mojo_middle_comptime_eval_const<member>_<hash>` with a matching
extern, must not emit a bare `eval_const*(...)` / `conforms_to(...)`
call, and must not lower the alias to the undeclared placeholder.

Run:  python3 test_codegen_selfhost_conforms_to_real_sources.py
"""
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import gimple_codegen  # noqa: E402

FILES = [
    'mojo/backend_gimple/emit_calls.py',
    'mojo/backend_gimple/emit_infra.py',
]

# C type words that only appear in a declaration's parameter list, never
# in a call's argument list (the historical bare call was
# `conforms_to (t, tr, _t2)` -- plain identifiers).
_TYPE_WORDS = (
    'int64_t', 'char', 'void', '_Bool', 'float', 'double', 'MojoDict',
    'MojoList', 'MojoSet', 'MojoString', 'int32_t', 'uint64_t', 'size_t',
)


def _strip_strings(c_src):
    return re.sub(r'"(?:\\.|[^"\\])*"', '""', c_src)


def _bare_calls(stripped, name):
    """Bare `name(args)` hits that are calls, not declarations.

    Typed parameter lists (`conforms_to(int64_t a, int64_t b);` -- a
    weak-stub declaration) are excluded; a call's arguments are plain
    identifiers/expressions."""
    hits = []
    for m in re.finditer(r'(?<![\w.])%s\s*\(([^()]*)\)' % re.escape(name),
                         stripped):
        args = m.group(1)
        if any(re.search(r'\b%s\b' % w, args) for w in _TYPE_WORDS):
            continue
        hits.append(args.strip()[:80])
    return hits


def _check_file(failures, rel):
    path = os.path.join(_HERE, rel)
    with open(path) as fh:
        src = fh.read()
    members = sorted(set(
        m for m in re.findall(r'\b_?comptime_eval\.(eval_const\w*)', src)))
    if not members:
        failures.append(f'{rel}: no comptime_eval.eval_const* call in the '
                        'source; this pin would pass vacuously')
        return
    c_src = gimple_codegen._run_pipeline(
        src, filename=path, do_imports=False)[0]
    stripped = _strip_strings(c_src)

    if re.search(r'(?:ct param|undeclared):\s*_?comptime_eval\b', c_src):
        failures.append(f'{rel}: a comptime_eval alias is lowered as an '
                        'undeclared/ct-param placeholder')

    for name in ('conforms_to', 'eval_const', 'eval_const_bool',
                 'eval_const_bool_state', 'eval_const_int'):
        hits = _bare_calls(stripped, name)
        # eval_const prefix spellings are covered by their full names
        # above; a bare `eval_const(` is the exact member too.
        if hits:
            failures.append(f'{rel}: bare {name}(...) call(s) emitted: '
                            f'{hits[:3]}')

    for member in members:
        pat = r'\b(mojo_middle_comptime_%s_[0-9a-f]+)\s*\(' % member
        called = sorted(set(re.findall(pat, stripped)))
        if not called:
            failures.append(
                f'{rel}: no qualified call to mojo_middle_comptime_{member}_* '
                f'for the source alias call comptime_eval.{member}')
            continue
        for symbol in called:
            if not re.search(r'extern [^\n;]*\b%s\s*\(' % re.escape(symbol),
                             stripped):
                failures.append(
                    f'{rel}: {symbol} is called but has no extern '
                    'declaration in the output')


def main():
    failures = []
    for rel in FILES:
        _check_file(failures, rel)
    if failures:
        for f in failures:
            print('FAIL  selfhost_conforms_to_real_sources:', f)
        return 1
    print('PASS  selfhost_conforms_to_real_sources')
    return 0


if __name__ == '__main__':
    sys.exit(main())

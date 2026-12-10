#!/usr/bin/env python3
"""Return-annotation gates must treat an erased absent annotation as absent.

The return-type twin of `test_erased_param_annotation_gates.py`. An ABSENT
return annotation (`FunctionDef.return_type`) reaches the compiled compiler as
the word 0, not Python's None ("None and 0 share bits", GIR stage 5c — see
`fire_compiler._ann_absent`). A `return_type is None` gate therefore reads an
unannotated function as ANNOTATED there, and a `return_type is not None` gate
reads it as declared. Every such gate is converted to the shared absence
contract: truthiness (`not return_type` is "absent", `return_type` is
"declared"). A real annotation is a non-empty string or an AST node, both
truthy, so the reference path decides exactly as before.

The module-level rewrite `out_result.lower_pointer_out_results` is the
directly testable one: it is gated on `fs.return_type is not None` and skips
the erased spelling. Its behaviour is pinned below. The remaining gates
converted in the same change are pinned by the source scan at the bottom,
which names each of them so the audit cannot silently drift back.

Converted gates (file:function, the spelling before -> after):
  mojo/middle/out_result.py      lower_pointer_out_results   `is not None` -> truthy
  mojo/middle/closures.py        closure lifting              `is not None` -> truthy
  mojo/middle/solvers.py         stmt/method scan (2 gates)   `is not None` -> truthy
  mojo/backend_gimple/module_gen.py  (8 gates: the return-type inference
                                 passes, annotated-tuple recording, the
                                 struct-method return pass, the `_rm` reexport
                                 guard, and the init-defaults method table)
  mojo/backend_gimple/emit_loops.py  lambda/closure return emission
  mojo/backend_gimple/emit_funcs.py  reexported-closure return, function and
                                 method return-type decision (3 gates)
  mojo/backend_gimple/emit_methods.py  method return lookup

Every gate above is a declared-vs-inferred decision on the same slot, so none
is a dataclass field outside the measured erased class; all are converted.

Run:  python3 test_erased_return_annotation_gates.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fire_compiler import FunctionDef, ReturnStmt, _ann_absent
from mojo.middle import out_result

# What an absent return annotation is in the compiled compiler: the word 0.
ERASED_ABSENT = 0


def _mk(rt):
    return FunctionDef(
        name='f',
        params=[('outv', 'Pointer[Int]')],
        return_type=rt,
        body=[ReturnStmt(value=None)],
        param_convs={'outv': 'out'},
    )


def _rewrite(rt):
    stmts = [_mk(rt)]
    out_result.lower_pointer_out_results(stmts)
    fs = stmts[0]
    return fs.return_type, list(fs.params)


def test_erased_absent_rewrites_like_none():
    none_result = _rewrite(None)
    erased_result = _rewrite(ERASED_ABSENT)
    # The reference spelling must actually be rewritten, or the pair proves
    # nothing: the `out` parameter is removed and the return type is the
    # pointee's pointer spelling.
    assert none_result == ('Pointer[Int]', []), none_result
    assert erased_result == none_result, (erased_result, none_result)


def test_real_return_annotation_is_left_alone():
    assert _rewrite('Int') == ('Int', [('outv', 'Pointer[Int]')]), _rewrite('Int')


def test_absence_contract_matches_none_and_erased():
    assert _ann_absent(None)
    assert _ann_absent(ERASED_ABSENT)
    assert not _ann_absent('Int')


CONVERTED_SITES = [
    ('mojo/middle/out_result.py', r'\bfs\.return_type\b'),
    ('mojo/middle/closures.py', r'\binner\.return_type\b'),
    ('mojo/middle/solvers.py', r'\bstmt\.return_type\b'),
    ('mojo/middle/solvers.py', r'\bmethod\.return_type\b'),
    ('mojo/backend_gimple/module_gen.py', r'\bm\.return_type\b'),
    ('mojo/backend_gimple/module_gen.py', r'\b_p3b_raw\.return_type\b'),
    ('mojo/backend_gimple/module_gen.py', r'\bs\.return_type\b'),
    ('mojo/backend_gimple/module_gen.py', r'\b_rm\.return_type\b'),
    ('mojo/backend_gimple/emit_loops.py', r'\bnode\.return_type\b'),
    ('mojo/backend_gimple/emit_funcs.py', r'\b_rx_fn\.return_type\b'),
    ('mojo/backend_gimple/emit_funcs.py', r'\bnode\.return_type\b'),
    ('mojo/backend_gimple/emit_methods.py', r'\bfm\.return_type\b'),
]

# A `.return_type` compared with `is None` / `is not None` anywhere in a
# converted file is a gate the erased spelling would skip.
_IS_NONE_GATE = re.compile(r'\.return_type\s+is\s+(not\s+)?None\b')


def test_converted_files_have_no_is_none_return_gate():
    root = os.path.dirname(os.path.abspath(__file__))
    files = sorted({path for path, _ in CONVERTED_SITES})
    offenders = []
    for rel in files:
        with open(os.path.join(root, rel), encoding='utf-8') as fh:
            for lineno, line in enumerate(fh, 1):
                if _IS_NONE_GATE.search(line):
                    offenders.append(f'{rel}:{lineno}: {line.strip()}')
    assert not offenders, 'return_type is None gates remain:\n' + '\n'.join(offenders)


def main():
    tests = [
        test_erased_absent_rewrites_like_none,
        test_real_return_annotation_is_left_alone,
        test_absence_contract_matches_none_and_erased,
        test_converted_files_have_no_is_none_return_gate,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except AssertionError as e:
            failed += 1
            print(f'FAIL {t.__name__}: {e}')
    print(f'{len(tests) - failed}/{len(tests)} passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())

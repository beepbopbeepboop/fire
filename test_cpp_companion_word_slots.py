#!/usr/bin/env python3
"""The C++ companion unit's word-slot conversions compile.

Two g++ rejections in the c-analyzer corpus (`c_parser/__main__.py`'s and
`c_common/tables.py`'s companion units), both from the one-pointer-sized-word
model this backend uses for container/string values whose real kind is only
decided at run time:

1. `mojo_str((void *)([&]() { struct _W { ... }; return _W{...}; }()))` —
   the tuple-copy/f-string word lambda. When its `_W` carries BOTH
   `operator char *()` and `operator MojoList *()`, a cast to `void *` has two
   equally good user-defined conversions and g++ refuses:
   `conversion from '...::_W' to 'void*' is ambiguous` (candidate 1: `char*`,
   candidate 2: `MojoList*`). An exact `operator void *()` outranks both
   (identity beats pointer conversion), so the cast resolves while the
   `(char *)` / `(MojoList *)` casts still pick their own exact operators.

2. `_sep = rawsep;` where `_sep` is declared `char *` and `rawsep` is an
   unannotated parameter (a word, `int64_t`): g++ refuses the plain C++
   conversion — `invalid conversion from 'int64_t' to 'char *'
   [-fpermissive]`. The assignment site reinterprets through
   `(char *)(intptr_t)(...)`, the same one-word model in the other direction.

Both fragments are emitted by the real lowering functions and compiled here
as one translation unit with the tree's own g++, so a regression shows up as
a compile failure rather than as a silently dropped companion object.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gxx
import fire_compiler as N
import gimple_codegen
from gimple_codegen import GimpleGen
from mojo.ir.instr import render_lines
import mojo.backend_gimple.cpp_core as cpp

_PASS = 0
_FAIL = 0


def check(name, cond, detail=''):
    global _PASS, _FAIL
    if cond:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}  {detail}")
        _FAIL += 1


def _tuple_word_lambda_text() -> str:
    """The `tuple(x)`/f-string word lambda exactly as `_cpx_call_ident` builds
    it: a `_W` with `operator char *` AND `operator MojoList *` (the two
    conversions that made a `void *` cast ambiguous)."""
    ops = ("operator char *() const { return (char *)w; } "
           "operator MojoList *() const { return (MojoList *)w; }")
    lam = cpp._cpp_struct_word_lambda(
        ops,
        [cpp._cpp_instr('return',
                        cpp._cpp_brace_ex('_W', ['(int64_t)0'], True))])
    return lam.show()


def _word_into_pointer_assignment_text() -> str:
    """`_sep = rawsep` with `_sep` declared `char *` and `rawsep` an int64_t
    word (the c-analyzer's `parse_table(..., rawsep=None)` shape)."""
    gen = GimpleGen()
    gen._cpp_declared = {'rawsep': 'int64_t', '_sep': 'char *'}
    stmt = N.AssignStmt(target=N.IdentExpr('_sep'), value=N.IdentExpr('rawsep'))
    rendered = render_lines(cpp._cps_assign_stmt(gen, stmt,
                                                 {'_sep': 'char *'}, '    '))
    return rendered[-1].strip()


def _compile_unit(text: str) -> tuple:
    src = (
        '#include <cstdint>\n'
        '#include <cstring>\n'
        'struct MojoList { int64_t w; };\n'
        'static char *mojo_str (void *p) { return (char *)p; }\n'
        'int main () {\n'
        '    int64_t rawsep = 0;\n'
        '    char *_sep = nullptr;\n'
        + text +
        '\n    return (int)(intptr_t)_sep;\n'
        '}\n')
    wd = tempfile.mkdtemp(prefix='mojo_cpp_word_slots_')
    cf = os.path.join(wd, 'word_slots.cpp')
    of = os.path.join(wd, 'word_slots.o')
    with open(cf, 'w') as f:
        f.write(src)
    r = subprocess.run([find_gxx(), '-std=c++20', '-fPIC', '-c', '-o', of, cf],
                       capture_output=True, text=True)
    return r.returncode, (r.stderr or r.stdout or ''), cf


def test_word_lambda_has_an_exact_void_pointer_conversion() -> bool:
    text = _tuple_word_lambda_text()
    check('tuple word lambda declares operator void *',
          'operator void *() const' in text, text[:300])
    check('tuple word lambda still declares char * and MojoList *',
          'operator char *() const' in text
          and 'operator MojoList *() const' in text, text[:300])
    return 'operator void *() const' in text


def test_word_into_pointer_assignment_is_reinterpreted() -> bool:
    line = _word_into_pointer_assignment_text()
    check('word -> char * assignment casts through intptr_t',
          '(char *)(intptr_t)' in line, line)
    return '(char *)(intptr_t)' in line


def test_emitted_fragments_compile_in_one_unit() -> bool:
    unit = ('    _sep = ' + _tuple_word_lambda_text() + ';\n'
            '    return (int)(intptr_t)mojo_str((void *)(('
            + _tuple_word_lambda_text() + ')));')
    rc, err, cf = _compile_unit(unit)
    ok = rc == 0
    if not ok:
        interesting = [ln for ln in err.splitlines() if 'error:' in ln]
        print('  emitted unit failed to compile:', cf)
        for ln in interesting[:6]:
            print('   ', ln[:200])
    check('the emitted word-lambda + word-slot unit compiles with g++', ok)
    return ok


def test_pointer_word_assignment_compiles() -> bool:
    unit = ('    ' + _word_into_pointer_assignment_text()
            + '\n    return (int)(intptr_t)_sep;')
    rc, err, cf = _compile_unit(unit)
    ok = rc == 0
    if not ok:
        interesting = [ln for ln in err.splitlines() if 'error:' in ln]
        print('  emitted assignment failed to compile:', cf)
        for ln in interesting[:6]:
            print('   ', ln[:200])
    check('the emitted word -> pointer assignment compiles with g++', ok)
    return ok


def main() -> int:
    test_word_lambda_has_an_exact_void_pointer_conversion()
    test_word_into_pointer_assignment_is_reinterpreted()
    test_emitted_fragments_compile_in_one_unit()
    test_pointer_word_assignment_compiles()
    print(f"Results: {_PASS} passed, {_FAIL} failed")
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())

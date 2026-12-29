#!/usr/bin/env python3
"""Regression: an INDIRECT call (function VALUE) carries the bound callee's
return facts — the item-5 remainder of
bugs/mid/CODEGEN_selfhost_workarounds_hide_compiler_gaps.md.

A call through a function value (`show(fn, arg)` with `fn(arg)` inside, a
local `f = pick; f(1)`, a default-bound `def show(fn=pick)`) had no callee
name to consult, so its result kept the unknown-kind answer (`_word_mark_dyn`)
and the `is None` question fell to the word compare — an integer 0 read as
None (`show(pick, 0)` printed the None branch where CPython prints 8).

The fix (`infra_infer.monomorphic_func_value_bindings`, read by
`emit_calls._bound_func_callee`) recovers the callee name when the compile
can prove a SINGLE one, and marks the result exactly the way a direct call to
that callee is marked. Every soundness guard that fails removes the binding —
which is exactly the pre-fix unknown-kind answer, never a wrong mark — so the
guard cases below pin BOTH directions: the fixed shapes match CPython, and
the voided shapes stay on today's answer (case 6 is the soundness pin: a
binding that survived a rebind to a DIFFERENT function would mark a None as
a proven plain int).

Run:  python3 test_codegen_indirect_call_callee_return_facts.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc
from gimple_codegen import compile_to_gimple

RUNTIME = os.path.join(HERE, 'runtime')

# (name, program, expected stdout) — every program is valid Python too, so
# CPython is the reference on the same text.
PROGRAMS = [
    # 1. Parameter shape, None-or-int callee: the mark is the tagged box,
    #    so `is None` reads the kind (None box -> 9, bare 0 -> 8).
    ('param_mixed', r'''
def pick(n):
    if n:
        return None
    return 0

def show(fn, arg):
    v = fn(arg)
    print(9 if v is None else 8)

show(pick, 1)
show(pick, 0)
''', '9\n8\n'),
    # 2. Parameter shape, proven plain-int callee: the mark is int_word, so
    #    the fold answers (0 is not None -> 8).
    ('param_plain_int', r'''
def pick_int(n):
    return 0

def show(fn, arg):
    v = fn(arg)
    print(9 if v is None else 8)

show(pick_int, 1)
show(pick_int, 0)
''', '8\n8\n'),
    # 3. Local shape: the name is assigned the function once in the body.
    ('local_shape', r'''
def pick(n):
    if n:
        return None
    return 0

def main():
    f = pick
    v = f(1)
    print(9 if v is None else 8)
    w = f(0)
    print(9 if w is None else 8)

main()
''', '9\n8\n'),
    # 4. Default shape: the position is contributed by the declared default.
    ('default_shape', r'''
def pick(n):
    if n:
        return None
    return 0

def show(fn=pick, arg=1):
    v = fn(arg)
    print(9 if v is None else 8)

show()
show(arg=0)
''', '9\n8\n'),
    # 5. Polymorphic: two callees void the binding; the answers here are
    #    correct even on the unknown-kind path (a None box and a 7).
    ('polymorphic_voided', r'''
def pick(n):
    if n:
        return None
    return 0

def pick2(n):
    return 7

def show(fn, arg):
    v = fn(arg)
    print(9 if v is None else 8)

show(pick, 1)
show(pick2, 0)
''', '9\n8\n'),
    # 6. SOUNDESS pin: the body rebinds fn to a DIFFERENT function, so the
    #    call-site binding is stale and must be voided. Had it survived, the
    #    int_word mark from pick_int would fold `None is None` to False.
    ('rebind_different_voided', r'''
def pick_int(n):
    return 0

def pick2(n):
    return None

def show(fn, arg):
    fn = pick2
    v = fn(arg)
    print(9 if v is None else 8)

show(pick_int, 1)
''', '9\n'),
    # 7. The body rebinds fn to the SAME function the call sites bind: the
    #    position holds it before AND after the assignment, so the binding
    #    survives and the answer stays correct.
    ('rebind_same_kept', r'''
def pick_int(n):
    return 0

def show(fn, arg):
    fn = pick_int
    v = fn(arg)
    print(9 if v is None else 8)

show(pick_int, 1)
''', '8\n'),
]

_PASS = 0
_FAIL = 0


def _run_compiled(src, tag):
    tmp = tempfile.mkdtemp(prefix='indirect_ret_')
    src_path = os.path.join(tmp, tag + '.mojo')
    with open(src_path, 'w') as f:
        f.write(src)
    c = compile_to_gimple(src, filename=src_path)
    cfile = os.path.join(tmp, 't.c')
    exe = os.path.join(tmp, 't')
    with open(cfile, 'w') as f:
        f.write(c)
    r = subprocess.run([find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe,
                        cfile, os.path.join(RUNTIME, 'fire_runtime.c')],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None, 'gcc failed: ' + r.stderr[-400:]
    p = subprocess.run([exe], capture_output=True, text=True, cwd=tmp)
    return (p.returncode, p.stdout), ''


def _e2e():
    global _PASS, _FAIL
    for tag, prog, want in PROGRAMS:
        # CPython reference on the same text.
        tmp = tempfile.mkdtemp(prefix='indirect_ret_py_')
        src_path = os.path.join(tmp, 't.py')
        with open(src_path, 'w') as f:
            f.write(prog)
        py = subprocess.run([sys.executable, src_path],
                            capture_output=True, text=True, cwd=tmp)
        if py.returncode != 0 or py.stdout != want:
            print('FAIL  %s: the CPython reference itself is %r (want %r)'
                  % (tag, (py.returncode, py.stdout), want))
            _FAIL += 1
            continue
        got, why = _run_compiled(prog, tag)
        if why:
            print('FAIL  %s: build: %s' % (tag, why))
            _FAIL += 1
        elif got[1] != want:
            print('FAIL  %s: compiled %r != CPython/want %r'
                  % (tag, got, (py.returncode, want)))
            _FAIL += 1
        else:
            print('PASS  %s' % tag)
            _PASS += 1


def _bindings(src):
    """The binding table `monomorphic_func_value_bindings` computes for a
    freshly parsed module (the walk memo is reset first, so the analysis
    never reads a stale descent from an earlier compile in this process)."""
    from fire_compiler import parsed_source
    import mojo.middle.exprtypes as _et
    from mojo.middle.infra_infer import monomorphic_func_value_bindings
    _et._walk_ast_reset()
    return monomorphic_func_value_bindings(parsed_source(src))


def _analysis():
    """The guards, pinned at the analysis level: a voided binding is the
    pre-fix answer, and a present one is the fix."""
    global _PASS, _FAIL

    def check(name, src, want):
        global _PASS, _FAIL
        got = _bindings(src)
        if got == want:
            print('PASS  %s' % name)
            _PASS += 1
            return True
        print('FAIL  %s: bindings %r != want %r' % (name, got, want))
        _FAIL += 1
        return False

    # Monomorphic parameter: every call site passes the same function.
    check('analysis_param_monomorphic', r'''
def pick(n):
    return 0

def other(n):
    return 1

def show(fn, arg):
    v = fn(arg)

show(pick, 1)
show(pick, 0)
''', {'show': {'fn': 'pick'}})
    # Polymorphic: two different functions void the position.
    check('analysis_param_polymorphic', r'''
def pick(n):
    return 0

def other(n):
    return 1

def show(fn, arg):
    v = fn(arg)

show(pick, 1)
show(other, 0)
''', {})
    # A non-function argument at one site voids the position.
    check('analysis_param_nonfunction_site', r'''
def pick(n):
    return 0

def show(fn, arg):
    v = fn(arg)

show(pick, 1)
show(5, 0)
''', {})
    # The body rebinds the position to a DIFFERENT function: voided.
    check('analysis_param_rebind_different', r'''
def pick(n):
    return 0

def other(n):
    return 1

def show(fn, arg):
    fn = other
    v = fn(arg)

show(pick, 1)
''', {})
    # The body rebinds the position to the SAME function: kept.
    check('analysis_param_rebind_same', r'''
def pick(n):
    return 0

def show(fn, arg):
    fn = pick
    v = fn(arg)

show(pick, 1)
''', {'show': {'fn': 'pick'}})
    # The enclosing function escapes as a value: voided (it can be called
    # with a different value where this compile cannot see). Stored in a
    # list rather than passed to a helper, so the only binding candidate in
    # the module is the voided one.
    check('analysis_escape', r'''
def pick(n):
    return 0

def show(fn, arg):
    v = fn(arg)

show(pick, 1)
handlers = [show]
''', {})
    # A decorated enclosing function: voided (a decorator can invoke the
    # body with unseen arguments).
    check('analysis_decorated', r'''
def deco(f):
    return f

def pick(n):
    return 0

@deco
def show(fn, arg):
    v = fn(arg)

show(pick, 1)
''', {})
    # A spread call site cannot be mapped: voided.
    check('analysis_spread_site', r'''
def pick(n):
    return 0

def show(fn, arg):
    v = fn(arg)

args = [pick, 1]
show(*args)
''', {})
    # Too many positionals and no *args: the binder refuses the call, so the
    # site's shape cannot be trusted: voided.
    check('analysis_toomany_site', r'''
def pick(n):
    return 0

def show(fn, arg):
    v = fn(arg)

show(pick, 1, 2)
''', {})
    # The local shape: one assignment of a known function, no other form.
    check('analysis_local_single', r'''
def pick(n):
    return 0

def main():
    f = pick
    v = f(1)

main()
''', {'main': {'f': 'pick'}})
    # The local shape rebound to a different function: voided.
    check('analysis_local_rebind', r'''
def pick(n):
    return 0

def other(n):
    return 1

def main():
    f = pick
    f = other
    v = f(1)

main()
''', {})
    # The local shape with a same-named local shadowing the bound name:
    # voided (the value is the local, not the global function).
    check('analysis_local_shadow', r'''
def pick(n):
    return 0

def main():
    f = pick
    pick = 5
    v = f(1)

main()
''', {})
    # The default contribution: a call that omits the position contributes
    # the declared bare-name default.
    check('analysis_default_contribution', r'''
def pick(n):
    return 0

def show(fn=pick, arg=1):
    v = fn(arg)

show()
''', {'show': {'fn': 'pick'}})
    # A keyword contribution maps the position by name.
    check('analysis_kw_contrib', r'''
def pick(n):
    return 0

def show(fn, arg):
    v = fn(arg)

show(fn=pick, arg=1)
''', {'show': {'fn': 'pick'}})


def main():
    global _PASS, _FAIL
    _e2e()
    _analysis()
    print('Results: %d passed, %d failed' % (_PASS, _FAIL))
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
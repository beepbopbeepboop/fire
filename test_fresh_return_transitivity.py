"""Regression test: `analyze_returns_fresh` is transitive through a plain
function call, so a wrapper that returns another fresh-returning function's
result is itself credited fresh and read-once consumers of ITS result free it.

Before this, a returned call result was deliberately not accepted
(`ownership_destruct.py`'s `analyze_returns_fresh` docstring: "whether it is
fresh is exactly the question being asked"), so every wrapper shape leaked:
`def mk2(s): return mk(s)` with `mk` returning `s.encode()` was declined even
though `mk` provably returns a brand-new MojoBytes on every path, and
`len(mk2(s))` leaked the temp per call -- measured with the unit probe
(`analyze_returns_fresh` False for direct, local-bound and two-hop transitive
shapes) and with `compile_to_gimple` probes (no free emitted).

The credit recurses into the callee's OWN analysis (`funcs` table, plain
identifier callees only), so every existing bound carries across the hop: a
callee that returns its parameter, is decorated/async/a generator, falls off
a path, or returns a non-fresh value on any path keeps the wrapper declined;
a call cycle (direct or mutual) declines instead of recursing forever.

Built on `ownership_destruct.analyze_returns_fresh` for the unit verdicts,
on `test_returns_fresh_bytes_credit`'s shape helpers (`compile_to_gimple`,
no build) for the emitted free, and on `test_gimple.program_stdout_linked`
for the runtime check that credited results are freed safely across a loop
and that the declined identity shape never frees its caller's list.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fire_compiler as N
from ownership_destruct import analyze_returns_fresh

from test_returns_fresh_bytes_credit import _assert_credited, _assert_not_credited


def _fresh_verdict(src, fname):
    stmts = N.Parser(N.py_tokenize(src)).with_filename("<test>").parse_module()
    funcs = {}
    target = None
    for st in stmts:
        if isinstance(st, N.FunctionDef):
            funcs[st.name] = st
            if st.name == fname:
                target = st
    assert target is not None, fname
    return analyze_returns_fresh(target, funcs, {}, None)


# --- credited shapes (unit verdicts) -------------------------------------------

def test_direct_transitive_bytes_is_fresh():
    assert _fresh_verdict(
        'def mk(s: str) -> bytes:\n'
        '    return s.encode()\n'
        '\n'
        'def mk2(s: str) -> bytes:\n'
        '    return mk(s)\n', "mk2") is True


def test_local_bound_transitive_bytes_is_fresh():
    assert _fresh_verdict(
        'def mk(s: str) -> bytes:\n'
        '    return s.encode()\n'
        '\n'
        'def mk2(s: str) -> bytes:\n'
        '    b = mk(s)\n'
        '    return b\n', "mk2") is True


def test_two_hop_transitive_bytes_is_fresh():
    assert _fresh_verdict(
        'def mk(s: str) -> bytes:\n'
        '    return s.encode()\n'
        '\n'
        'def mk2(s: str) -> bytes:\n'
        '    return mk(s)\n'
        '\n'
        'def mk3(s: str) -> bytes:\n'
        '    return mk2(s)\n', "mk3") is True


def test_three_hop_transitive_bytes_is_fresh():
    assert _fresh_verdict(
        'def mk(s: str) -> bytes:\n'
        '    return s.encode()\n'
        '\n'
        'def mk2(s: str) -> bytes:\n'
        '    return mk(s)\n'
        '\n'
        'def mk3(s: str) -> bytes:\n'
        '    return mk2(s)\n'
        '\n'
        'def mk4(s: str) -> bytes:\n'
        '    return mk3(s)\n', "mk4") is True


def test_chain_past_four_names_declines():
    # The accumulated fresh chain (threaded through _summarize_params too,
    # a20n456) caps at 4 names: a six-hop wrapper declines instead of
    # recursing without bound (the uncapped ping-pong measured 80 analyze
    # levels and RecursionError on fire_compiler.py).
    src = ('def mk(s: str) -> bytes:\n'
           '    return s.encode()\n')
    prev = "mk"
    for i in range(2, 8):
        src += ('\ndef mk%d(s: str) -> bytes:\n'
                '    return %s(s)\n' % (i, prev))
        prev = "mk%d" % i
    assert _fresh_verdict(src, "mk7") is False


def test_direct_transitive_list_display_is_fresh():
    assert _fresh_verdict(
        'def mk() -> List[Int]:\n'
        '    return [1, 2]\n'
        '\n'
        'def mk2() -> List[Int]:\n'
        '    return mk()\n', "mk2") is True


# --- credited shapes (emitted free behind the len read) -------------------------

def test_len_of_direct_transitive_result_frees_it():
    _assert_credited(
        'def mk(s: str) -> bytes:\n'
        '    return s.encode()\n'
        '\n'
        'def mk2(s: str) -> bytes:\n'
        '    return mk(s)\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk2(s))\n')


def test_len_of_local_bound_transitive_result_frees_it():
    _assert_credited(
        'def mk(s: str) -> bytes:\n'
        '    return s.encode()\n'
        '\n'
        'def mk2(s: str) -> bytes:\n'
        '    b = mk(s)\n'
        '    return b\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk2(s))\n')


# --- declined shapes -------------------------------------------------------------

def test_transitive_through_identity_callee_declines():
    # `mk` returns its parameter, so a caller's free of `mk2(x)` would free
    # `x` itself; the hop must not launder that.
    _assert_not_credited(
        'def mk(b: bytes) -> bytes:\n'
        '    return b\n'
        '\n'
        'def mk2(b: bytes) -> bytes:\n'
        '    return mk(b)\n'
        '\n'
        'def f(b: bytes) -> int:\n'
        '    return len(mk2(b))\n')
    assert _fresh_verdict(
        'def mk(l: List[Int]) -> List[Int]:\n'
        '    return l\n'
        '\n'
        'def mk2(l: List[Int]) -> List[Int]:\n'
        '    return mk(l)\n', "mk2") is False


def test_wrapper_with_a_nonfresh_return_path_declines():
    assert _fresh_verdict(
        'def mk(s: str) -> bytes:\n'
        '    return s.encode()\n'
        '\n'
        'def mk2(s: str, fallback: bytes) -> bytes:\n'
        '    if s:\n'
        '        return mk(s)\n'
        '    return fallback\n', "mk2") is False


def test_unknown_callee_declines():
    # Unit level only: an undeclared callee name does not compile at all
    # (`use of unknown declaration`), so there is no generated shape to read.
    assert _fresh_verdict(
        'def mk2(s: str) -> bytes:\n'
        '    return nosuch(s)\n', "mk2") is False


def test_mutual_recursion_declines():
    assert _fresh_verdict(
        'def a(s: str) -> bytes:\n'
        '    return b(s)\n'
        '\n'
        'def b(s: str) -> bytes:\n'
        '    return a(s)\n', "a") is False


def test_self_recursion_declines():
    assert _fresh_verdict(
        'def a(s: str) -> bytes:\n'
        '    return a(s)\n', "a") is False


def test_decorated_callee_declines():
    assert _fresh_verdict(
        'def deco(fn):\n'
        '    return fn\n'
        '\n'
        '@deco\n'
        'def mk(s: str) -> bytes:\n'
        '    return s.encode()\n'
        '\n'
        'def mk2(s: str) -> bytes:\n'
        '    return mk(s)\n', "mk2") is False


def test_method_call_return_declines():
    # Only plain identifier callees in `funcs` are followed; a method call's
    # receiver type (hence which body runs) is not proved here.
    assert _fresh_verdict(
        'class C:\n'
        '    def m(self) -> List[Int]:\n'
        '        return [1, 2]\n'
        '\n'
        'def mk2(c: C) -> List[Int]:\n'
        '    return c.m()\n', "mk2") is False


# --- runtime ---------------------------------------------------------------------

def test_runtime_transitive_freed_and_identity_kept():
    from test_gimple import program_stdout_linked
    src = ('def mk(s: str) -> bytes:\n'
           '    return s.encode()\n'
           '\n'
           'def mk2(s: str) -> bytes:\n'
           '    return mk(s)\n'
           '\n'
           'def ident(l: List[Int]) -> List[Int]:\n'
           '    return l\n'
           '\n'
           'def wrap(l: List[Int]) -> List[Int]:\n'
           '    return ident(l)\n'
           '\n'
           'def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len(mk2("abcd"))\n'
           '    xs = [1, 2, 3]\n'
           '    for i in range(1000):\n'
           '        total = total + len(wrap(xs))\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == str(1000 * 4 + 1000 * 3), stdout


if __name__ == "__main__":
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
    print("PASS")

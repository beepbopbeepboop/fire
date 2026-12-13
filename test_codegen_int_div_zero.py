"""Integer division by zero raises ZeroDivisionError on the compiled path.

Before this, `x // 0`, `x / 0` and `x % 0` lowered to a bare C division, which
on arm64 silently answers 0 — so `try: ... except ZeroDivisionError:` never
fired. Both lowerings now route the divisor through `mojo_int_divisor`
(runtime/fire_runtime.h), which raises. The generator case is the bare
expression statement `1/0` from Lib/test/test_frame.py's `g`.
"""
import subprocess, sys, os

def run_jit(src):
    p = '.tmp/_int_div_zero.mojo'
    os.makedirs('.tmp', exist_ok=True)
    with open(p, 'w') as f:
        f.write(src)
    r = subprocess.run([sys.executable, 'fire.py', '--jit', p],
                       capture_output=True, text=True)
    return r.stdout.strip(), r.returncode

def test_zero_divisor_raises_in_plain_function():
    src = ('def main():\n'
           '    x = 7\n'
           '    y = 0\n'
           '    try:\n'
           '        z = x // y\n'
           '        print("no exception", z)\n'
           '    except ZeroDivisionError:\n'
           '        print("caught floordiv")\n'
           '    try:\n'
           '        w = x / y\n'
           '        print("no exception", w)\n'
           '    except ZeroDivisionError:\n'
           '        print("caught div")\n'
           '    try:\n'
           '        v = x % y\n'
           '        print("no exception", v)\n'
           '    except ZeroDivisionError:\n'
           '        print("caught mod")\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == 'caught floordiv\ncaught div\ncaught mod', repr(out)

def test_nonzero_integer_division_unchanged():
    # Nonzero divisors must still divide as before. `8 / b` is true division,
    # which answers the Float64 `4.0` (see test_int_true_division_is_float).
    src = ('def main():\n'
           '    a = 7\n'
           '    b = 2\n'
           '    n = -7\n'
           '    print(a // b, a % b, n // b, 8 / b)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == '3 1 -4 4.0', repr(out)

def test_int_true_division_is_float():
    # Int / Int is true division, a Float64 in Python and Mojo: `7 / 2` is
    # 3.5, not the C integer quotient 3. Locals, literals and a computed
    # operand all take the same path.
    src = ('def main():\n'
           '    a = 7\n'
           '    b = 2\n'
           '    print(a / b, 8 / 4, a / 4, (a + 1) / b)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == '3.5 2.0 1.75 4.0', repr(out)

def test_folded_constant_true_division_is_float():
    # The compile-time folder is the second front end for the same rule, and
    # it answered `/` as FLOOR division until 2026-12-13: `10 / 4 * 2` folded
    # to the integer 4 (10 // 4 == 2, then * 2), the int-literal fold path
    # emitted `4LL`, and the compiled program printed `4` where CPython
    # prints `5.0` (tools/pydiff_corpus/flow/23_mixed_int_float.py, the red
    # `pydiff-ratchet` gate). The in-process half runs in milliseconds; the
    # compiled half is the user-visible one.
    import fire_compiler as N
    from mojo.middle import comptime
    expr = N.BinaryOp('*', N.BinaryOp('/', N.IntLiteral(10), N.IntLiteral(4)),
                      N.IntLiteral(2))
    assert comptime.eval_const(expr, {}) == 5.0, comptime.eval_const(expr, {})
    # `/` is not an int operator, so the INT folder must decline it rather
    # than answer the floor quotient; a non-None answer here is what let the
    # `*`-fold consume `10 / 4` as an int operand.
    assert comptime.eval_const_int(expr, {}) is None, \
        comptime.eval_const_int(expr, {})
    src = ('def main():\n'
           '    print(10 / 4 * 2)\n'
           '    x = 9 / 2 * 2\n'
           '    print(x)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == '5.0\n9.0', repr(out)

def test_integer_modulo_floors_toward_divisor_sign():
    # Python's int `%` takes the divisor's sign (floor), where C's truncates.
    # The plain `%` lowering must correct a nonzero remainder whose sign
    # differs from the divisor's, for both `%` and `%=`.
    src = ('def main():\n'
           '    n = -7\n'
           '    p = 7\n'
           '    q = -2\n'
           '    e = -8\n'
           '    t = 3\n'
           '    print(n % 2, p % q, n % q, e % t, p % 2)\n'
           '    m = -7\n'
           '    m %= 2\n'
           '    print(m)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == '1 -1 -1 1 1\n1', repr(out)

def test_integer_modulo_floors_in_generator_body():
    # The same `%` inside a compiled generator (the `*, start=[]` shape that
    # gets a C++20 coroutine unit) takes the coroutine emitter's lowering in
    # cpp_core.py, which must floor exactly as the plain GIMPLE path does.
    src = ('def g(*, start=[]):\n'
           '    n = -7\n'
           '    yield n % 2\n'
           '    yield 7 % -2\n'
           'def main():\n'
           '    for v in g():\n'
           '        print(v)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == '1\n-1', repr(out)

def test_bare_zero_division_statement_in_generator():
    # test_frame.py's `g`: a bare `1/0` expression statement inside a try in a
    # generator body. It must raise (and so be caught), not be refused.
    src = ('def g():\n'
           '    try:\n'
           '        1/0\n'
           '    except ZeroDivisionError:\n'
           '        yield 1\n'
           '    yield 2\n'
           'def main():\n'
           '    for v in g():\n'
           '        print(v)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == '1\n2', repr(out)

def test_bool_true_division_is_float():
    # A bool operand (`_Bool`) must take the float path too (`True / 2 == 0.5`),
    # not truncate to 0.
    src = ('def main():\n'
           '    t = True\n'
           '    f = False\n'
           '    print(t / 2, f / 3)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == '0.5 0.0', repr(out)

def test_int_true_division_is_float_in_generator_body():
    # The coroutine emitter's own `/` lowering (cpp_core.py `_cpp_expr`) must
    # answer Float64 for Int / Int, as emit_exprs.py's plain tail does.
    src = ('def g(*, start=[]):\n'
           '    n = 7\n'
           '    yield n / 2\n'
           '    yield 8 / 4\n'
           'def main():\n'
           '    for v in g():\n'
           '        print(v)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == '3.5\n2.0', repr(out)

def test_unsigned_division_matches_real_mojo():
    # Real Mojo (tools/mojo, checked 2026-11-01): `UInt(7) / UInt(2)` and the
    # UInt8 form both print 3, so unsigned operands stay out of the Float64 gate
    # (_SIGNED_INT_TRUE_DIV_TYPES).
    src = ('def main():\n'
           '    a = UInt(7)\n'
           '    b = UInt(2)\n'
           '    print(a / b)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == '3', repr(out)

def test_struct_true_division_builds():
    # A struct operand keeps its own `/` even when the other operand is an int
    # (std/pathlib/path.mojo's `result /= segment`). The Int / Int gate must not
    # see the struct pointer after its int64_t coercion and turn the operation
    # into a double division of a pointer, which gcc rejects. This asserts the
    # file lowers to C that gcc accepts, not the run-time value: the int-typed
    # element of `*parts` is a separate gap, recorded in
    # commit history for the Int / Int true-division gate.
    import compile_stdlib
    from pathlib import Path
    src = ('struct P:\n'
           '    var s: String\n'
           '    def __init__(out self, s: String):\n'
           '        self.s = s\n'
           '    def __truediv__(self, suffix: StringSlice) -> Self:\n'
           '        return P(self.s + "/" + String(suffix))\n'
           '    def __itruediv__(mut self, suffix: StringSlice):\n'
           '        self.s = self.s + "/" + String(suffix)\n'
           '    def joinpath(self, *parts: StringSlice) -> P:\n'
           '        var result = self\n'
           '        for i in range(len(parts)):\n'
           '            result /= parts[i]\n'
           '        return result\n'
           'def main():\n'
           '    var p = P("a")\n'
           '    print(len(p.joinpath("b", "c").s) > 0)\n')
    os.makedirs('.tmp', exist_ok=True)
    p = '.tmp/_struct_true_div.mojo'
    with open(p, 'w') as f:
        f.write(src)
    ok, msg, _, _, _ref = compile_stdlib.compile_file(Path(p))
    assert ok, msg

def test_variadic_string_element_and_struct_itruediv_run():
    # `*parts: StringSlice` elements are `char *` (not int64_t), so
    # `result /= parts[i]` reaches the struct's own `__itruediv__` instead of
    # integer arithmetic on the pointer (which segfaulted at run time).
    # std/pathlib/path.mojo:558 is this statement. Each join mutates `result`,
    # which is the receiver itself here (no copy is made by `var result = self`),
    # so the test checks the first call only.
    src = ('struct P:\n'
           '    var s: String\n'
           '    def __init__(out self, s: String):\n'
           '        self.s = s\n'
           '    def __itruediv__(mut self, suffix: StringSlice):\n'
           '        self.s = self.s + "/" + String(suffix)\n'
           '    def joinpath(self, *parts: StringSlice) -> P:\n'
           '        var result = self\n'
           '        for i in range(len(parts)):\n'
           '            result /= parts[i]\n'
           '        return result\n'
           'def main():\n'
           '    var p = P("a")\n'
           '    var q = p.joinpath("b", "c")\n'
           '    print(len(q.s) > 0)\n'
           '    print(q.s)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == 'True\na/b/c', repr(out)

def test_struct_binary_operator_calls_its_dunder():
    # `p + 5` / `p / 7` on a user struct call `__add__` / `__truediv__`; they
    # were integer arithmetic on the struct pointer.
    src = ('struct P:\n'
           '    var n: Int\n'
           '    def __init__(out self, n: Int):\n'
           '        self.n = n\n'
           '    def __add__(self, o: Int) -> Self:\n'
           '        return P(self.n + o)\n'
           '    def __truediv__(self, o: Int) -> Self:\n'
           '        return P(self.n * 100 + o)\n'
           'def main():\n'
           '    var p = P(1)\n'
           '    var q = p + 5\n'
           '    print(q.n)\n'
           '    var r = p / 7\n'
           '    print(r.n)\n')
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == '6\n107', repr(out)

if __name__ == '__main__':
    test_zero_divisor_raises_in_plain_function()
    test_nonzero_integer_division_unchanged()
    test_int_true_division_is_float()
    test_folded_constant_true_division_is_float()
    test_bool_true_division_is_float()
    test_int_true_division_is_float_in_generator_body()
    test_unsigned_division_matches_real_mojo()
    test_struct_true_division_builds()
    test_variadic_string_element_and_struct_itruediv_run()
    test_struct_binary_operator_calls_its_dunder()
    test_integer_modulo_floors_toward_divisor_sign()
    test_integer_modulo_floors_in_generator_body()
    test_bare_zero_division_statement_in_generator()
    print("OK")

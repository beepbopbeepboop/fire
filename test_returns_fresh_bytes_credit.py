"""Regression test: a callee returning a fresh-bytes expression is credited
fresh by `ownership_destruct.analyze_returns_fresh`, so read-once consumers
of its result (`len(mk(...))`) release the result temp.

Before this credit, `def mk(s: str) -> bytes: return s.encode()` (and every
`bytes(...)`/`bytearray(...)`/`b"..."` return shape) was NOT credited: the
analysis accepted only container displays, fresh-string expressions and
display-assigned locals, so `len(mk(s))` leaked the MojoBytes temp on every
call -- measured with `compile_to_gimple` probes (no free emitted) for all
eight shapes below. The per-site credits of the previous round (`encode`/
`bytes()` results noted fresh where they are written) do not cross a
function boundary; this credit is at the analysis locus they substitute for.

The credit is `_is_fresh_bytes_expr` in `ownership_destruct.py`, used at
`analyze_returns_fresh`'s two sites (a direct return, and the all-display
fact for a single-assignment local). Its bounds are load-bearing and pinned
below as negatives:

  - `encode()` is credited only on a provably-string receiver (a
    `str`/`char *`-annotated parameter, a string literal, a slice/`+` of
    those, a local EVERY binding of which the census proved string --
    for/except/comprehension/walrus/tuple/augassign rebinds all poison --
    or a member whose field every store in the struct proved string). On a
    bytes receiver the lowering returns the receiver itself, and on a user
    struct it is the struct's own method, which may return stored storage
    -- a caller's free of either would be a use-after-free.
  - `bytes()`/`bytearray()` are credited only when the module defines no
    function of that name (`funcs`), where the call may be the user's -- or,
    since `analyze_returns_fresh` went transitive, when that user function
    itself provably returns fresh (the call is then credited through the
    callee's own proof, never through the builtin arm). A user `bytes`
    returning its parameter/field still declines below.
  - a bytes literal is credited because its one lowering allocates
    `mojo_bytes_new_lit` per evaluation (a plain string literal is pooled
    and is never credited).

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check that credited results are read correctly across a loop and that the
declined (aliasing) shapes still answer.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_scalar_conv_frees_fresh_operand import (
    _arg_temp,
    _assert_freed_once_after_read,
    _compile,
    _free_indices,
    _lines,
)


def _len_result_temp(src):
    lines = _lines(_compile(src))
    return lines, _arg_temp(lines, "mojo_bytes_len")


def _assert_credited(src):
    lines, tmp = _len_result_temp(src)
    _assert_freed_once_after_read(lines, tmp, fn="mojo_bytes_free")


def _assert_not_credited(src):
    lines, tmp = _len_result_temp(src)
    assert _free_indices(lines, tmp, fn="mojo_bytes_free") == [], "\n".join(lines)


# --- credited shapes -----------------------------------------------------------

def test_return_encode_of_str_param_is_credited():
    _assert_credited(
        'def mk(s: str) -> bytes:\n'
        '    return s.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_encode_of_slice_of_str_param_is_credited():
    _assert_credited(
        'def mk(s: str) -> bytes:\n'
        '    return s[1:4].encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_encode_of_literal_is_credited():
    _assert_credited(
        'def mk() -> bytes:\n'
        '    return "abc".encode()\n'
        '\n'
        'def f() -> int:\n'
        '    return len(mk())\n')


def test_local_encode_then_return_is_credited():
    _assert_credited(
        'def mk(s: str) -> bytes:\n'
        '    b = s.encode()\n'
        '    return b\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_bytes_ctor_of_str_is_credited():
    _assert_credited(
        'def mk(s: str) -> bytes:\n'
        '    return bytes(s, "utf-8")\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_bytes_copy_is_credited():
    _assert_credited(
        'def mk(b: bytes) -> bytes:\n'
        '    return bytes(b)\n'
        '\n'
        'def f(b: bytes) -> int:\n'
        '    return len(mk(b))\n')


def test_return_bytes_from_list_is_credited():
    _assert_credited(
        'def mk() -> bytes:\n'
        '    return bytes([1, 2, 3])\n'
        '\n'
        'def f() -> int:\n'
        '    return len(mk())\n')


def test_return_bytes_zeros_is_credited():
    _assert_credited(
        'def mk() -> bytes:\n'
        '    return bytes(3)\n'
        '\n'
        'def f() -> int:\n'
        '    return len(mk())\n')


def test_return_bytes_empty_is_credited():
    _assert_credited(
        'def mk() -> bytes:\n'
        '    return bytes()\n'
        '\n'
        'def f() -> int:\n'
        '    return len(mk())\n')


def test_return_bytearray_ctor_is_credited():
    _assert_credited(
        'def mk(s: str) -> bytes:\n'
        '    return bytearray(s, "utf-8")\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_bytes_literal_is_credited():
    _assert_credited(
        'def mk() -> bytes:\n'
        '    return b"ab"\n'
        '\n'
        'def f() -> int:\n'
        '    return len(mk())\n')


# --- declined shapes (aliasing receivers / shadowed builtin) -------------------

def test_return_encode_of_bytes_param_is_not_credited():
    # The lowering returns the receiver itself (`return b;` measured), so
    # crediting `mk` would let `len(mk(b))` free the caller's `b`.
    _assert_not_credited(
        'def mk(b: bytes) -> bytes:\n'
        '    return b.encode()\n'
        '\n'
        'def f(b: bytes) -> int:\n'
        '    return len(mk(b))\n')


def test_return_struct_encode_returning_field_is_not_credited():
    # `c.encode()` is the struct's own method returning stored storage.
    _assert_not_credited(
        'class C:\n'
        '    def __init__(self, v: bytes):\n'
        '        self.v = v\n'
        '    def encode(self) -> bytes:\n'
        '        return self.v\n'
        '\n'
        'def mk(c: C) -> bytes:\n'
        '    return c.encode()\n'
        '\n'
        'def f(c: C) -> int:\n'
        '    return len(mk(c))\n')


def test_return_encode_of_member_is_credited():
    # `c.v` where every store of `v` in C is the `str` __init__ parameter:
    # the field table proves the member a string receiver (a20n463).
    _assert_credited(
        'class C:\n'
        '    def __init__(self, v: str):\n'
        '        self.v = v\n'
        '\n'
        'def mk(c: C) -> bytes:\n'
        '    return c.v.encode()\n'
        '\n'
        'def f(c: C) -> int:\n'
        '    return len(mk(c))\n')


def test_return_encode_of_local_alias_is_credited():
    # `t = s`: the census proves every binding of `t` string (the one
    # binding, from a `str` parameter) and `t` is definitely assigned.
    _assert_credited(
        'def mk(s: str) -> bytes:\n'
        '    t = s\n'
        '    return t.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_encode_of_chained_local_is_credited():
    _assert_credited(
        'def mk(s: str) -> bytes:\n'
        '    t = s\n'
        '    u = t\n'
        '    return u.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_encode_of_annotated_local_is_credited():
    # A `str` annotation on the binding itself proves the local.
    _assert_credited(
        'def g() -> str:\n'
        '    return "xy"\n'
        '\n'
        'def mk() -> bytes:\n'
        '    t: str = g()\n'
        '    return t.encode()\n'
        '\n'
        'def f() -> int:\n'
        '    return len(mk())\n')


def test_return_encode_of_branch_local_is_credited():
    # Assigned on both arms before the encode: definitely assigned at the
    # one return (the global definite-assignment gate sees both arms).
    _assert_credited(
        'def mk(s: str, c: bool) -> bytes:\n'
        '    if c:\n'
        '        t = s\n'
        '    else:\n'
        '        t = "z"\n'
        '    return t.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s, True))\n')


def test_return_encode_of_maybe_unassigned_local_is_not_credited():
    # `t` is assigned on one arm only: the encode on the other path reads
    # an uninitialised local, so the definite-assignment gate declines.
    _assert_not_credited(
        'def mk(s: str, c: bool) -> bytes:\n'
        '    if c:\n'
        '        t = s\n'
        '    return t.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s, True))\n')


def test_return_encode_of_for_rebound_local_is_not_credited():
    # A `for` target rebinds `t` outside the assign census's proven forms.
    _assert_not_credited(
        'def mk(s: str, xs: list) -> bytes:\n'
        '    t = s\n'
        '    for t in xs:\n'
        '        pass\n'
        '    return t.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s, [1]))\n')


def test_return_encode_after_non_str_rebind_is_not_credited():
    _assert_not_credited(
        'def mk(s: str) -> bytes:\n'
        '    t = s\n'
        '    t = b"x"\n'
        '    return t.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_encode_of_bytes_alias_local_is_not_credited():
    _assert_not_credited(
        'def mk(b: bytes) -> bytes:\n'
        '    t = b\n'
        '    return t.encode()\n'
        '\n'
        'def f(b: bytes) -> int:\n'
        '    return len(mk(b))\n')


def test_return_encode_after_augassign_is_not_credited():
    _assert_not_credited(
        'def mk(s: str) -> bytes:\n'
        '    t = s\n'
        '    t += "x"\n'
        '    return t.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_encode_after_walrus_rebind_is_not_credited():
    _assert_not_credited(
        'def mk(s: str) -> bytes:\n'
        '    t = s\n'
        '    y = (t := b"z")\n'
        '    return t.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_encode_of_rebound_parameter_is_not_credited():
    # The local census overrides the parameter annotation once rebound.
    _assert_not_credited(
        'def mk(s: str) -> bytes:\n'
        '    s = b"x"\n'
        '    return s.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_encode_of_tuple_unpacked_local_is_credited():
    _assert_credited(
        'def mk(s: str) -> bytes:\n'
        '    t, u = s, "x"\n'
        '    return t.encode()\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_return_encode_of_member_bytes_field_is_not_credited():
    _assert_not_credited(
        'class C:\n'
        '    def __init__(self, v: bytes):\n'
        '        self.v = v\n'
        '\n'
        'def mk(c: C) -> bytes:\n'
        '    return c.v.encode()\n'
        '\n'
        'def f(c: C) -> int:\n'
        '    return len(mk(c))\n')


def test_return_encode_of_member_restored_bytes_is_not_credited():
    # A second method stores bytes into the field: the field table declines.
    _assert_not_credited(
        'class C:\n'
        '    def __init__(self, v: str):\n'
        '        self.v = v\n'
        '    def spoil(self) -> None:\n'
        '        self.v = b"x"\n'
        '\n'
        'def mk(c: C) -> bytes:\n'
        '    return c.v.encode()\n'
        '\n'
        'def f(c: C) -> int:\n'
        '    return len(mk(c))\n')


def test_return_encode_of_local_member_is_credited():
    _assert_credited(
        'class C:\n'
        '    def __init__(self, v: str):\n'
        '        self.v = v\n'
        '\n'
        'def mk() -> bytes:\n'
        '    c = C("ab")\n'
        '    return c.v.encode()\n'
        '\n'
        'def f() -> int:\n'
        '    return len(mk())\n')


def test_return_encode_of_member_slice_is_credited():
    _assert_credited(
        'class C:\n'
        '    def __init__(self, v: str):\n'
        '        self.v = v\n'
        '\n'
        'def mk(c: C) -> bytes:\n'
        '    return c.v[1:3].encode()\n'
        '\n'
        'def f(c: C) -> int:\n'
        '    return len(mk(c))\n')


def test_runtime_local_and_member_encode_shapes_answer():
    # The census-credited shapes run linked: each encode result is freed
    # after the len read, 1000 times, with the source strings intact.
    from test_gimple import program_stdout_linked
    src = ('class C:\n'
           '    def __init__(self, v: str):\n'
           '        self.v = v\n'
           '\n'
           'def mk_local(s: str) -> bytes:\n'
           '    t = s\n'
           '    return t.encode()\n'
           '\n'
           'def mk_member(c: C) -> bytes:\n'
           '    return c.v.encode()\n'
           '\n'
           'def main():\n'
           '    c = C("xyz")\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len(mk_local("abcd"))\n'
           '        total = total + len(mk_member(c))\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == str(1000 * 4 + 1000 * 3), stdout


def test_shadowed_bytes_definition_is_not_credited():
    # The module defines its own `bytes` returning its PARAMETER: the call
    # inside `mk` is that function, so crediting `mk` would let
    # `len(mk(b))` free the caller's `b`. The builtin arm declines (name in
    # `funcs`) and the transitive arm declines (the callee returns its
    # parameter, so it is not fresh-returning).
    _assert_not_credited(
        'def bytes(x: bytes) -> bytes:\n'
        '    return x\n'
        '\n'
        'def mk(b: bytes) -> bytes:\n'
        '    return bytes(b)\n'
        '\n'
        'def f(b: bytes) -> int:\n'
        '    return len(mk(b))\n')


def test_shadowed_bytes_proven_fresh_is_credited_transitively():
    # The module's own `bytes` returns a fresh literal on every path, so it
    # IS fresh-returning under the full analysis and `mk` inherits that
    # proof transitively (a20n456). Before transitivity this shape declined
    # purely on the name shadow, leaking per call.
    _assert_credited(
        'def bytes(x: str) -> bytes:\n'
        '    return b"z"\n'
        '\n'
        'def mk(s: str) -> bytes:\n'
        '    return bytes(s)\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(mk(s))\n')


def test_runtime_credited_and_declined_shapes_answer():
    # Credited: len(mk(s)) releases the encode result each pass. Declined:
    # the struct's encode returns its stored field, which must survive
    # every call (a wrongful free would release the field's storage).
    from test_gimple import program_stdout_linked
    src = ('class C:\n'
           '    def __init__(self, v: bytes):\n'
           '        self.v = v\n'
           '    def encode(self) -> bytes:\n'
           '        return self.v\n'
           '\n'
           'def mk(s: str) -> bytes:\n'
           '    return s.encode()\n'
           '\n'
           'def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len(mk("abcd"))\n'
           '    c = C(b"hello")\n'
           '    for i in range(1000):\n'
           '        total = total + len(c.encode())\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == str(1000 * 4 + 1000 * 5), stdout


if __name__ == "__main__":
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
    print("PASS")

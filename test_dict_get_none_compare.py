"""Regression test: `x = d.get(k); x is None` asks BOTH miss conventions.

On the compiled path a `.get()`-bound local's miss word is the get
lowering's own convention: NULL/0 for a typed get
(`mojo_dict_get_str`), the shared None box for a boxed get
(`mojo_dict_get_boxed`). The box-kind arm (`mojo_word_is_none` alone,
which 4d144243c widened via `_dyn_loc`) answers False for the NULL
miss, and the plain-integer fold answers False unconditionally -- so
`pc = SCALAR.get(p); if pc is None: ...; len(pc)` raised
`TypeError: object of type 'int' has no len()` on the miss, compiled.
Measured shapes (whole-program compile+link+run, HEAD before the fix
in `_lbt_boxed_none_compare`): the typed-dict fixture and a nested
dict-cache memo in the `_mkrf` shape both exited 1 int-has-no-len;
after the fix (a get-bound union arm: box-kind OR bare zero) all
print CPython's answer. The fold guards stay: a comprehension element
0 and a range target are still not None.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_gimple import program_stdout_linked  # noqa: E402

TYPED_GET_SRC = (
    'SCALAR = {"int64_t": "i", "_Bool": "b"}\n'
    '\n'
    'def f(param):\n'
    '    pc = SCALAR.get(param)\n'
    '    if pc is None:\n'
    '        return 0\n'
    '    return len(pc)\n'
    '\n'
    'print(f("void *"))\n'
    'print(f("int64_t"))\n'
)

BOXED_GET_SRC = (
    'def g(d, k):\n'
    '    v = d.get(k)\n'
    '    if v is None:\n'
    '        return "miss"\n'
    '    return v\n'
    '\n'
    'print(g({"a": 1}, "b"))\n'
    'print(g({"a": 1}, "a"))\n'
)

CACHE_SRC = (
    'def outer():\n'
    '    cache: dict = {}\n'
    '    def mkrf(name):\n'
    '        kinds = cache.get(name)\n'
    '        if kinds is None:\n'
    '            kinds = ("MojoList *",)\n'
    '            cache[name] = kinds\n'
    '        return len(kinds)\n'
    '    a = mkrf("f")\n'
    '    b = mkrf("f")\n'
    '    print(a)\n'
    '    print(b)\n'
    '    return 0\n'
    '\n'
    'outer()\n'
)

FOLD_GUARD_SRC = (
    'print([1 for n in [0, 7] if n is None])\n'
    'print([n for n in range(3) if n is None])\n'
)


def _check(src, want):
    got, _c_src, err = program_stdout_linked(src)
    assert not err, err
    assert got == want, f'{got!r} != {want!r}'


def test_typed_get_miss_is_none():
    _check(TYPED_GET_SRC, '0\n1\n')


def test_boxed_get_miss_is_none():
    _check(BOXED_GET_SRC, 'miss\n1\n')


def test_nested_cache_get_is_none():
    _check(CACHE_SRC, '1\n1\n')


def test_plain_int_zero_is_not_none():
    _check(FOLD_GUARD_SRC, '[]\n[]\n')


if __name__ == '__main__':
    test_typed_get_miss_is_none()
    test_boxed_get_miss_is_none()
    test_nested_cache_get_is_none()
    test_plain_int_zero_is_not_none()
    print('PASS: .get()-bound is-None asks both miss conventions; '
          'plain int 0 still is not None')

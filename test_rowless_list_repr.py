#!/usr/bin/env python3
"""A row-less all-int list prints its ints, not a dereference of them.

`be2d55e0e` stopped recording a kinds row for a list whose slots are all
`int64_t`, so `list(d.keys())`, `sorted(<set>)` and `ks.sort()` on such a list
print through the codegen-emitted `_mojo_repr_list` ->
`_mojo_generic_elem_repr` pair, which has no kinds row to consult. That pair
classified every word above 65536 as a string and handed it to `mojo_repr_str`,
so a bare integer such as 100000 was dereferenced: SIGSEGV in the PRINT.

Small ints (<= 65536) and every value below the walker's guard printed fine,
which is why the bug only shows for keys like 100000 (a SIGSEGV, exit 139,
in the print of `list(d.keys())` over a dict keyed by 100000).

The guards below keep the other side of the same walker honest: a row-less
STRING list must still print its strings, and a struct/list/dict word must not
be re-read as an int.

Every case is a whole program run twice, once compiled through the GIMPLE
backend and once by CPython on the same text; stdout and exit status must
agree. The expected values are Python's, so a divergence is the compiler's.

Run:  python3 test_rowless_list_repr.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_classattr_comprehension import _compare

CASES = {
    'dict-keys-big-int': (
        "d = {100000: 1, 3: 2}\n"
        "print(list(d.keys()))\n"
    ),
    'set-sorted-big-int': (
        "print(sorted({100000, 3, 0}))\n"
    ),
    'sort-big-int': (
        "d = {100000: 1, 3: 2, 0: 3}\n"
        "ks = list(d.keys())\n"
        "ks.sort()\n"
        "print(ks)\n"
    ),
    'above-2gib-int': (
        "d = {3000000000: 1, 5: 2}\n"
        "print(list(d.keys()))\n"
    ),
    'row-less-str-list-kept': (
        "xs = ['a', 'c']\n"
        "print(xs)\n"
        "print(xs[0] + 'b')\n"
    ),
    # The type names the runtime returns are STATIC C literals ("bool",
    # "NoneType"). They must still print as strings in a row-less list, which
    # the discriminator can only know by their registration (funcs/34). This is
    # funcs/34's own shape: the list lives in a function and is appended from a
    # callback.
    'type-name-literals-in-list': (
        "def for_each(items, callback):\n"
        "    for x in items:\n"
        "        callback(x)\n"
        "def main():\n"
        "    seen = []\n"
        "    for_each([1, ''], lambda x: seen.append(type(x).__name__))\n"
        "    print(seen)\n"
        "main()\n"
    ),
    # A literal whose elements mix a str with a non-str (`[0, '', False]`)
    # used to join to `char *`, and the callee's `for x in items` read every
    # slot as a string pointer: the False was named "int" (or the answer
    # depended on whether a second call site with other element types existed,
    # which is what made the parameter kind-mixed in the corpus). Alone in the
    # program the call site is the only evidence, so it must still answer
    # 'bool' for the False, whatever else the program does.
    'type-name-bool-in-mixed-str-list': (
        "def for_each(items, callback):\n"
        "    for x in items:\n"
        "        callback(x)\n"
        "def main():\n"
        "    seen = []\n"
        "    for_each([0, '', False], lambda x: seen.append(type(x).__name__))\n"
        "    print(seen)\n"
        "main()\n"
    ),
    # The same shape at MODULE level. The store `seen = []` records the
    # empty literal's int64_t default, and the lambda's append refines it to
    # char * on the name; a global read must carry that refinement, not the
    # stale store-time default, or print takes the int walker and prints the
    # string pointers as integers (a module-level list printed as ints when
    # its elements are appended with both int and str values).
    'module-level-type-name-literals-in-list': (
        "def for_each(items, callback):\n"
        "    for x in items:\n"
        "        callback(x)\n"
        "seen = []\n"
        "for_each([1, ''], lambda x: seen.append(type(x).__name__))\n"
        "print(seen)\n"
    ),
    # A module-level list refined by a DIRECT append (no lambda). The append
    # refines the element type of its read-back receiver temp; that must reach
    # the global NAME, or `print(seen)`'s fresh read takes the store-time
    # `int64_t` and prints the string pointer as an integer.
    'module-level-direct-append-int-then-str': (
        "seen = []\n"
        "seen.append(1)\n"
        "seen.append('a')\n"
        "print(seen)\n"
    ),
    'module-level-direct-append-type-names': (
        "seen = []\n"
        "seen.append(type(1).__name__)\n"
        "seen.append(type('a').__name__)\n"
        "print(seen)\n"
    ),
    # The same refinement made inside a function that declares the list
    # `global`: the append's elem must be recorded on the global name, and
    # must survive the per-function reset (`_global_elem_types`), or the
    # module-level read after the call takes the empty `seen = []` store's
    # int64_t default and prints the string pointer as an integer.
    'global-in-function-append-str': (
        "seen = []\n"
        "def g():\n"
        "    global seen\n"
        "    seen.append('x')\n"
        "g()\n"
        "print(seen)\n"
    ),
    # The name-keyed refinement must never fire for a same-named LOCAL: the
    # local `seen` in `g` is a different list from the module global, so its
    # str append must not record `char *` on the global (the module-level
    # append of `1` and its print would then walk the int as a string).
    'global-append-refinement-skips-same-named-local': (
        "seen = []\n"
        "def g():\n"
        "    seen = []\n"
        "    seen.append('x')\n"
        "    print(seen)\n"
        "g()\n"
        "seen.append(1)\n"
        "print(seen)\n"
    ),
    # The lambda shape: the lambda's parameter `x` is a str only through the
    # call `cb('x')` inside `f`, so its append must be typed char * from that
    # evidence (a lambda handed to a higher-order call). Without it
    # the append takes the int branch and print walks the string as an int.
    'global-list-lambda-callback-str': (
        "def f(cb):\n"
        "    cb('x')\n"
        "seen = []\n"
        "def g():\n"
        "    global seen\n"
        "    f(lambda x: seen.append(x))\n"
        "g()\n"
        "print(seen)\n"
    ),
    # The same lambda shape with `seen` a LOCAL of the function that makes the
    # higher-order call: the callback evidence must reach the lambda here too.
    'local-list-lambda-callback-str': (
        "def f(cb):\n"
        "    cb('x')\n"
        "def g():\n"
        "    seen = []\n"
        "    f(lambda x: seen.append(x))\n"
        "    print(seen)\n"
        "g()\n"
    ),
    # Non-literal argument: `cb(name)` passes the VARIABLE `name`, whose one
    # binder in f's scope is a string literal. The callee receives that literal's value,
    # so the lambda's parameter is `char *` exactly as for `cb('x')`.
    'global-list-lambda-callback-name': (
        "seen = []\n"
        "def f(cb):\n"
        "    name = 'x'\n"
        "    cb(name)\n"
        "def g():\n"
        "    global seen\n"
        "    f(lambda x: seen.append(x))\n"
        "g()\n"
        "print(seen)\n"
    ),
    'local-list-lambda-callback-name': (
        "def f(cb):\n"
        "    name = 'x'\n"
        "    cb(name)\n"
        "def g():\n"
        "    seen = []\n"
        "    f(lambda x: seen.append(x))\n"
        "    print(seen)\n"
        "g()\n"
    ),
    # Forwarded callable: `h` hands its own parameter `cb` to `f`, which calls
    # it with a string. The lambda's parameter is `char *` through two hops.
    'global-list-lambda-callback-forwarded': (
        "seen = []\n"
        "def f(cb):\n"
        "    cb('x')\n"
        "def h(cb):\n"
        "    f(cb)\n"
        "def g():\n"
        "    global seen\n"
        "    h(lambda x: seen.append(x))\n"
        "g()\n"
        "print(seen)\n"
    ),
    'local-list-lambda-callback-forwarded': (
        "def f(cb):\n"
        "    cb('x')\n"
        "def h(cb):\n"
        "    f(cb)\n"
        "def g():\n"
        "    seen = []\n"
        "    h(lambda x: seen.append(x))\n"
        "    print(seen)\n"
        "g()\n"
    ),
}


def main():
    problems = []
    for label, src in CASES.items():
        _compare(label, src, problems)
    if problems:
        for p in problems:
            print('FAIL  ' + p)
        return 1
    print('PASS  rowless_list_repr: a row-less int list prints its ints, '
          'and a row-less str list still prints its strings')
    return 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Pin: a function that takes or returns a float is right when called through a VALUE.

A free function whose C signature keeps a `double` — `/` makes the RETURN a
`double` whatever the evidence says, while an unannotated parameter that
escapes as a value stays an int64_t word (`exact.open_params` for
`value_fns`) — was called through a function value from the wrong registers on
both sides: the word-ABI dispatch (`mojo_fnptr_call_N` / the `_funcptr_<sym>`
static) passed and read integer registers, so `apply(half, 3.0)` printed the
garbage a `double`-in-xmm0 return left in rax, and the body's bare `(double)`
cast of the word parameter read a double box's ADDRESS (`fs[0](3.0)` printed
2186332472.0 for 1.5). The float-function-called-through-a-value bug.

The fix gives free functions the entry bound methods already have:
`module_gen._float_value_word_entry` emits `_mojo_word_<sym>` — a static
wrapper that takes and returns int64_t words and boxes a `double` — and points
`_funcptr_<sym>` at it; the call sites' `double`-argument and `double`-return
typed twins are gone (the word family + the wrapper is the one ABI), and a
double-returning function's word parameters are marked may-be-box so the body
reads them with `mojo_box_double`.

Every program is built the way `build_stdlib_dylib.build` builds a module set
(shared harness: `test_codegen_imported_method_none_return.run_per_file`), run,
and compared with CPython.

Run: python3 tools/memslot.py --gb 8 --label float-fn-value -- \
     python3 test_codegen_float_function_value.py
"""

import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc  # noqa: E402
from test_codegen_imported_method_none_return import (  # noqa: E402
    RUNTIME_C, RUNTIME_DIR, run_per_file)

# The doc's own fixture: `half` escapes as a value, so its parameter is a
# word while `/` keeps its return a raw `double`.
DOC_HELPER = '''\
def apply(f, x):
    return f(x)
def half(x):
    return x / 2
'''

# name -> ({module: source}, expected stdout)
CASES = {
    # The doc's measured program: the forwarded call printed a large integer
    # (the garbage rax) where CPython prints 1.5.
    'doc_fixture': ({'helper': DOC_HELPER, 'main': '''\
from helper import apply, half
print(apply(half, 3.0), half(5.0))
'''}, '1.5 2.5\n'),
    # The doc's second measurement: a function value read out of a list.
    # The call site knew the return was a `double` (the container's recorded
    # callable ret), so this went through the `double`-return twin — whose
    # word argument the body then read with a bare `(double)` cast: the box's
    # ADDRESS, printed as a float.
    'list_value': ({'helper': '''\
def half(x):
    return x / 2
''', 'main': '''\
from helper import half
fs = [half]
print(fs[0](3.0))
'''}, '1.5\n'),
    # (CODEGEN_function_value_result_kind_is_guessed) A list of functions
    # with DIFFERENT results: the list recorded its FIRST function's result
    # type (`half`'s `double`) and every call through it was read as a
    # double — `fs[1](-3)` printed 3.0 for `abs(-3)`. `abs` as a value has
    # no recorded result type (a builtin read as a value goes through
    # `_lie_builtin_value_map_fastpath`, which notes the name in
    # `_func_value_names` but records no return type), so the container-wide
    # unanimity join never saw it. An unknown-typed element now POISONS the
    # container's entry (`note_container_callable_ret`), and the call keeps
    # the box and its runtime kind. `fs[0](3.0)` is the control: the typed
    # element still reads right in the poisoned list.
    'mixed_ret_list': ({'main': '''\
def half(x):
    return x / 2
fs = [half, abs]
print(fs[1](-3))
print(fs[0](3.0))
'''}, '3\n1.5\n'),
    # The same join in the OTHER store order: an unknown-typed element that
    # arrives FIRST must poison too — the container-wide answer may not be
    # recorded just because a typed element arrives afterwards.
    'mixed_ret_list_reversed': ({'main': '''\
def half(x):
    return x / 2
fs = [abs, half]
print(fs[0](-3))
print(fs[1](3.0))
'''}, '3\n1.5\n'),
    # The same value through a local name.
    'local_value': ({'helper': '''\
def half(x):
    return x / 2
''', 'main': '''\
from helper import half
f = half
print(f(3.0))
'''}, '1.5\n'),
    # A callee whose PARAMETER is the raw `double` (annotated, so it stays a
    # double even though it escapes): the `double`-argument twin passed the
    # right register but read the `double` return from rax.
    'double_param_forwarded': ({'helper': '''\
def apply(f, x):
    return f(x)
def g(x: float):
    return x * 2.0
''', 'main': '''\
from helper import apply, g
print(apply(g, 3.0))
'''}, '6.0\n'),
    # The lifted-lambda twin of the doc fixture: the lambda's word parameter
    # held a double box the body read with a bare cast.
    'lambda_div': ({'main': '''\
f = lambda x: x / 2
print(f(3.0))
'''}, '1.5\n'),
    # The `double`-return lambda the old `_d` twin existed for: it must keep
    # printing 1.5 through the word family + wrapper.
    'lambda_double_ret': ({'main': '''\
d = lambda: 1.5
print(d())
'''}, '1.5\n'),
    # A libc function as a value: `sqrt` is `double sqrt(double)`, and the
    # `double`-argument twin read its `double` return from rax.
    'sqrt_value': ({'main': '''\
from math import sqrt
f = sqrt
print(f(2.5))
'''}, '1.5811388300841898\n'),
    # A lambda with a `double` result as a sort key: its word is a box, whose
    # address the keys list ordered by.
    'lambda_double_key': ({'main': '''\
xs = [0.9, 0.1, 0.5]
ws = [3, 1, 2]
print(sorted(xs, key=lambda x: x), sorted(xs, key=lambda x: x, reverse=True))
print(min(xs, key=lambda x: -x), max(xs, key=lambda x: -x))
print(sorted(ws, key=lambda w: w / 2), sorted(ws, key=lambda w: -w / 2))
xs.sort(key=lambda x: -x)
print(xs)
'''}, '[0.1, 0.5, 0.9] [0.9, 0.5, 0.1]\n0.9 0.1\n[1, 2, 3] [3, 2, 1]\n[0.9, 0.5, 0.1]\n'),
    # A float a NAMED key function returns: `neg`'s unannotated parameter is
    # the word of a double-returning function, whose body reads it box-aware
    # (the float/word boundary contract), so the synthesized key call passes
    # the double element as its BOX. Cast straight to the int64_t slot it
    # truncated instead: every key was `(int64_t)0.9 == 0` and the sort
    # returned the input order (min and max alike), exit 0.
    'named_function_float_key': ({'main': '''\
def neg(x): return -x * 1.0
xs = [0.9, 0.1, 0.5]
print(sorted(xs, key=neg))
print(min(xs, key=neg), max(xs, key=neg))
ys = [0.9, 0.1, 0.5]
ys.sort(key=neg)
print(ys)
'''}, '[0.9, 0.5, 0.1]\n0.9 0.1\n[0.9, 0.5, 0.1]\n'),
    # A float a key lambda reads out of a TUPLE SLOT: the slot the tuple
    # records as a double comes back from the runtime's boxed read as its
    # 'd' BOX (a double has no int64_t spelling), and the key had to be
    # unboxed and appended under 'd' — not appended as the box's ADDRESS,
    # which ordered the sort by the heap: the input order for `sorted`, the
    # allocation order for min/max, exit 0.
    'tuple_slot_float_key': ({'main': '''\
ts = [("a", 2.5), ("b", 0.5), ("c", 1.5)]
print(sorted(ts, key=lambda t: t[1]))
print(min(ts, key=lambda t: t[1]), max(ts, key=lambda t: t[1]))
'''}, "[('b', 0.5), ('c', 1.5), ('a', 2.5)]\n('b', 0.5) ('a', 2.5)\n"),
    # The same slot key over an INLINE literal — the list never takes a name,
    # so the per-slot record has to ride the literal's own propagation, not
    # a named local's pre-pass record.
    'tuple_slot_float_key_inline': ({'main': '''\
print(sorted([("a", 2.5), ("b", 0.5), ("c", 1.5)], key=lambda t: t[1]))
'''}, "[('b', 0.5), ('c', 1.5), ('a', 2.5)]\n"),
    # A MIXED tuple list's element-slot record belongs to `_elem_tuple_slots`
    # (the list's element tuples), not `_tuple_slot_types` (a tuple value's
    # OWN slots): putting it there made `records[0]` read slot 0 of the tuple
    # as the list's element (`mojo_list_get_str_checked` on a tuple handle),
    # so the gate's containers/24 printed garbage after the in-place sort.
    'tuple_list_index_after_sort': ({'main': '''\
def main():
    records = [("bob", 3), ("al", 3), ("cy", 1), ("al", 0)]
    records.sort()
    print(records[0])
    print(records[-1])
    print(records[0][0], records[0][1])
    print(sorted(records, key=lambda r: r[1]))
    for name, n in records:
        print(name, n)
main()
'''}, "('al', 0)\n('cy', 1)\nal 0\n[('al', 0), ('cy', 1), ('al', 3), ('bob', 3)]\nal 0\nal 3\nbob 3\ncy 1\n"),
    # A direct call of `float` takes a `char *`; the word wrapper of `f = float` read
    # a string of the heap as a number: its address.
    'float_of_a_string': ({'main': '''\
def parse(s):
    return float(s)
line = "1.5,2.25,-3e2"
parts = line.split(",")
t = 0.0
for p in parts:
    t += float(p)
print(t, parse(parts[1]), float(line[0:3]), [float(p) for p in parts])
fs = [float, ord, len]
print(fs[0]("1.5"), fs[1]("b"), fs[2]("abc"))
'''}, '-296.25 2.25 1.5 [1.5, 2.25, -300.0]\n1.5 98 3\n'),
    # The box of a call's result was converted by its address: a declared float, `g() + r`,
    # a float field, and a parameter whose default is a function.
    'declared_float': ({'main': '''\
def main():
    g = lambda: 1.5
    r: float = g()
    print(r)
    h = lambda x: x / 2
    s: float = h(3)
    print(s + r)
main()
'''}, '1.5\n3.0\n'),
    'float_slot_of_an_unknown_call': ({'main': '''\
def half(x):
    return x / 2

class P:
    def __init__(self, f):
        self.f = f
        self.v: float = 0.0
    def go(self, x):
        self.v = self.f(x)
        return self.v

def app(f, x):
    r: float = f(x)
    return r

p = P(half)
print(p.go(3), p.v + 1)
print(app(half, 3))
def twice(items, f=half):
    out = []
    for i in items:
        out.append(f(i))
    return out
print(twice([1, 2]), twice([3], half))
'''}, '1.5 2.5\n1.5\n[0.5, 1.0] [1.5]\n'),
    # `map` stored a `double` result as an integer.
    'map_double_result': ({'main': '''\
xs = [0.9, 0.1]
ys = list(map(lambda x: x * 2.0, xs))
print(ys, ys[0] + 1, sum(ys), list(map(float, ["1", "2.5"])), list(map(float, [3, 1])))
for v in map(lambda w: w / 2, [3, 1]):
    print(v, v + 1)
'''}, '[1.8, 0.2] 2.8 2.0 [1.0, 2.5] [3.0, 1.0]\n1.5 2.5\n0.5 1.5\n'),
    # `atof` answered 0.0 for "zz" and 1.5 for "1.5,2".
    'float_text': ({'main': '''\
def show(t):
    try:
        print(float(t))
    except ValueError as e:
        print(e)
for t in [" 2 ", "-3e2", "1_000.5", "1__0", "1_", ".5", "5.", ".", "", "1e", "1e+5", "0x10", "inf", "-Infinity", "NaN", "zz", "1.5,2"]:
    show(t)
'''}, "2.0\n-300.0\n1000.5\ncould not convert string to float: '1__0'\ncould not convert string to float: '1_'\n0.5\n5.0\ncould not convert string to float: '.'\ncould not convert string to float: ''\ncould not convert string to float: '1e'\n100000.0\ncould not convert string to float: '0x10'\ninf\n-inf\nnan\ncould not convert string to float: 'zz'\ncould not convert string to float: '1.5,2'\n"),
    # The bound-method twin of the doc fixture (the bound-method double-
    # forwarding bug): `m`'s unannotated
    # parameter stays a word, `/` keeps its return a raw `double`, and the
    # FORWARDING call inside `apply` went through the word family into the
    # raw method — a double box on the argument side, xmm0 on the return side.
    'bound_method_forwarded': ({'helper': '''\
class B:
    def m(self, x):
        return x / 2
def apply(f, x):
    return f(x)
''', 'main': '''\
from helper import B, apply
b = B()
print(apply(b.m, 3.0))
'''}, '1.5\n'),
    # The same bound method through a local name: the one spelling that was
    # already right (`_lower_bound_method_call_value`'s `_d` twin). Must stay
    # right once the forwarding path moves to the word family.
    'bound_method_local': ({'helper': '''\
class B:
    def m(self, x):
        return x / 2
''', 'main': '''\
from helper import B
b = B()
f = b.m
print(f(3.0))
'''}, '1.5\n'),
    # A bound method whose parameter is an ANNOTATED float: the parameter is
    # a raw `double` (the annotation pins it), so the argument side differs.
    'bound_method_double_param_forwarded': ({'helper': '''\
class B:
    def m(self, x: float):
        return x * 2.0
def apply(f, x):
    return f(x)
''', 'main': '''\
from helper import B, apply
b = B()
print(apply(b.m, 3.0))
'''}, '6.0\n'),
}


def _runtime_object(td: str) -> str:
    obj = os.path.join(td, 'fire_runtime.o')
    subprocess.run([find_gcc(), f'-I{RUNTIME_DIR}', '-c', RUNTIME_C, '-o', obj],
                   check=True)
    return obj


def test_float_function_called_through_value() -> int:
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        runtime_obj = _runtime_object(tmp)
        for name, (files, want) in CASES.items():
            case_dir = os.path.join(tmp, name)
            os.mkdir(case_dir)
            try:
                run_per_file(name, files, want, case_dir, runtime_obj)
            except AssertionError as e:
                failed += 1
                print(f'FAIL {name}: {str(e)[:600]}')
            else:
                print(f'PASS {name}')
    return failed


def main() -> int:
    failed = test_float_function_called_through_value()
    print(f'Results: {len(CASES) - failed} passed, {failed} failed')
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
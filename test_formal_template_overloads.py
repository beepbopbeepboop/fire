#!/usr/bin/env python3
"""Two templates of one name, told apart by their bracket parameters.

`pick[Int](1)` means `pick[T: AnyType]` and `pick[7](1)` means `pick[n: Int]`;
`pick[String]` means `pick[T: Stringable]` and not `pick[T: Intable]`. The
formal path instantiates by name and binds a value specialization by name, so
it took whichever definition came first (or last)."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
TYPE = '''def pick[T: AnyType](x: Int) -> Int:
    return 100
'''
VALUE = '''def pick[n: Int](x: Int) -> Int:
    return 200 + n
'''
VALUE_TWO = '''def pick[n: Int](x: Int, y: Int) -> Int:
    return 300 + n + y
'''
INTABLE = '''def pick[T: Intable](x: T) -> Int:
    return 100
'''
STRINGABLE = '''def pick[T: Stringable](x: T) -> Int:
    return 200
'''
MAIN = '''def main():
    var a: Int = pick[Int](1)
    print(a)
    var b: Int = pick[7](1)
    print(b)
'''


def build(d, files):
    for name, source in files.items():
        with open(os.path.join(d, name), 'w') as f:
            f.write(source)
    return subprocess.run(
        [sys.executable, os.path.join(ROOT, 'fire.py'), 'build', '--formal',
         '--no-prove', 'm.mojo', '-o', 'm.exe'],
        cwd=d, capture_output=True, text=True, timeout=600)


class TemplateOverload(unittest.TestCase):
    def runs(self, files, out):
        with tempfile.TemporaryDirectory() as d:
            r = build(d, files)
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
            run = subprocess.run([os.path.join(d, 'm.exe')], capture_output=True,
                                 text=True, timeout=60)
            self.assertEqual(run.stdout, out)

    def refuses(self, source, why):
        with tempfile.TemporaryDirectory() as d:
            r = build(d, {'m.mojo': source})
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(why, r.stdout + r.stderr)

    def test_value_template_in_either_order(self):
        for parts in ((TYPE, VALUE), (VALUE, TYPE)):
            self.runs({'m.mojo': '\n\n'.join((*parts, MAIN))}, '100\n207\n')

    def test_two_value_templates_told_apart_by_runtime_arguments(self):
        main = '''def main():
    var a: Int = pick[7](1)
    print(a)
    var b: Int = pick[7](1, 5)
    print(b)
'''
        self.runs({'m.mojo': '\n\n'.join((VALUE, VALUE_TWO, TYPE, main))},
                  '207\n312\n')

    def test_inside_the_declaring_library_of_an_import(self):
        lib = '\n\n'.join((VALUE, TYPE, '''def run() -> Int:
    var a: Int = pick[7](1)
    var b: Int = pick[Int](1)
    return a * 1000 + b
'''))
        main = '''from lib import run

def main():
    var r: Int = run()
    print(r)
'''
        self.runs({'lib.mojo': lib, 'm.mojo': main}, '207100\n')

    def test_trait_bound_the_type_does_not_meet_is_skipped(self):
        for call in ('pick[String](s)', 'pick(s)'):
            main = f'''def main():
    var s: String = "a"
    var r: Int = {call}
    print(r)
'''
            self.runs({'m.mojo': '\n\n'.join((INTABLE, STRINGABLE, main))},
                      '200\n')

    def test_a_declared_bound_is_preferred_to_anytype(self):
        other = '''def pick[T: Intable](x: Int) -> Int:
    return 300
'''
        main = '''def main():
    var a: Int = pick[Int](1)
    print(a)
'''
        self.runs({'m.mojo': '\n\n'.join((TYPE, other, main))}, '300\n')

    def test_a_type_meeting_both_bounds_is_ambiguous(self):
        self.refuses('\n\n'.join((INTABLE, STRINGABLE, '''def main():
    var a: Int = pick[Int](1)
    print(a)
''')), '`pick[Int]` is ambiguous between overloaded templates')

    def test_an_enclosing_type_parameter_in_a_default(self):
        other = '''def pick[n: Int](x: Int) -> Int:
    return 7
'''
        main = '''def outer[T: AnyType](x: Int, y: Int = pick[T](1)) -> Int:
    return y

def main():
    print(1)
'''
        # A default the bracket parameter leaves open is not asked which
        # template it means until the function is instantiated.
        self.runs({'m.mojo': '\n\n'.join((TYPE, other, main))}, '1\n')

    def test_an_imported_alias_is_a_type(self):
        other = '''def pick[n: Int](x: Int) -> Int:
    return 7
'''
        lib = 'comptime Byte = UInt8\n'
        main = '''from lib import Byte

def main():
    var r: Int = pick[Byte](1)
    print(r)
'''
        self.runs({'lib.mojo': lib,
                   'm.mojo': '\n\n'.join((TYPE, other, main))}, '100\n')

    def test_max_of_a_method_call_that_returns_an_int(self):
        main = '''struct S:
    var n: Int

    def __init__(out self, n: Int):
        self.n = n

    def less(self, x: Int) -> Int:
        print(x)
        return self.n - x

def main():
    var s = S(10)
    var head = 3
    head = max(head, s.less(2))
    print(head)
    print(max(s.less(1), s.less(4)))
'''
        self.runs({'m.mojo': main}, '2\n8\n1\n4\n9\n')

    def test_a_file_with_no_main_whose_first_function_returns_a_struct(self):
        lib = '''struct P:
    var a: Int
    var b: Int

    def __init__(out self, a: Int, b: Int):
        self.a = a
        self.b = b

def make(x: Int) -> P:
    return P(x, x)
'''
        self.runs({'m.mojo': lib}, '')

    def test_a_library_compiles_an_optimiser_hint(self):
        lib = '''def expect[T: TrivialRegisterPassable, //, expected_val: T](val: T) -> T:
    if __is_run_in_comptime_interpreter:
        return val
    return llvm_intrinsic["llvm.expect", T, has_side_effect=False](
        val, expected_val
    )

def unlikely(val: Bool) -> Bool:
    return expect[False](val)
'''
        main = '''from lib import unlikely

def main():
    var x = True
    if unlikely(x):
        print(1)
'''
        self.runs({'lib.mojo': lib, 'm.mojo': main}, '1\n')

    def test_a_bracket_naming_the_enclosing_value_parameter(self):
        main = '''def pick[n: Int](x: Int) -> Int:
    return n * 100 + x

def wrap[m: Int](x: Int) -> Int:
    return pick[m](x)

def main():
    var r: Int = wrap[7](1)
    print(r)
'''
        self.runs({'m.mojo': main}, '701\n')

    def test_a_bracket_naming_a_comptime_constant(self):
        main = '''comptime M = 7

def pick[n: Int](x: Int) -> Int:
    return n * 100 + x

def main():
    var r: Int = pick[M](1)
    print(r)
    comptime k = 3
    var s: Int = pick[k](2)
    print(s)
'''
        self.runs({'m.mojo': main}, '701\n302\n')

    def test_an_imported_struct_is_judged_by_what_it_declares(self):
        lib = '''struct Name(Stringable):
    var n: Int

    def __init__(out self, n: Int):
        self.n = n
'''
        main = '''from lib import Name

def main():
    var r: Int = pick[Name](1)
    print(r)
'''
        other = '''def pick[T: Intable](x: Int) -> Int:
    return 100

def pick[T: Stringable](x: Int) -> Int:
    return 200
'''
        # The instantiation reads the template module's text alone and would
        # make the other body, so the call is refused rather than run.
        with tempfile.TemporaryDirectory() as d:
            r = build(d, {'lib.mojo': lib, 'm.mojo': other + '\n' + main})
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('brackets do not tell', r.stdout + r.stderr)

    def test_len_of_a_generic_struct_an_imported_function_returns(self):
        lib = '''struct Box[T: AnyType]:
    var a: Int
    var b: Int

    def __init__(out self, a: Int, b: Int):
        self.a = a
        self.b = b

    def __len__(self) -> Int:
        return self.a + self.b

def mk() -> Box[Int]:
    return Box[Int](3, 4)
'''
        main = '''from lib import mk, Box

def main():
    var v = mk()
    var n: Int = len(v)
    print(n)
'''
        self.runs({'lib.mojo': lib, 'm.mojo': main}, '7\n')


if __name__ == '__main__':
    unittest.main()

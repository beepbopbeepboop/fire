"""Runtime class creation by calling a metaclass VALUE held in a name.

`Meta = type` (or a function returning a metaclass, or a class made at run
time with `type('Meta', ...)`) then `C = Meta("C", (), {"x": 1})` must create
the class through the same runtime path as the literal `type(name, bases,
ns)` form, recording `Meta` as the new class's metaclass -- not be refused
with "creates a class at run time", and not be silently replaced by a plain
`type` call (which would lose `type(C) is Meta` and metaclass attribute
answering).
"""
import sys

import test_gimple_runner as R

CASES = {
    'type_alias_value_call': """\
def main():
    Meta = type
    C = Meta("C", (), {"x": 1})
    print(C().x)
    print(C.x)
main()
""",
    'function_returning_type_value_call': """\
def get_meta():
    return type

def main():
    Meta = get_meta()
    C = Meta("C", (), {"x": 1})
    print(C().x)
    print(C.x)
main()
""",
    'runtime_metaclass_value_call': """\
def main():
    Meta = type('Meta', (type,), {'tag': 7})
    C = Meta("C", (), {"x": 2})
    print(C().x, C.tag)
    print(type(C) is Meta)
main()
""",
    'runtime_metaclass_value_call_computed_namespace': """\
def main():
    Meta = type('Meta', (type,), {'tag': 7})
    ns = {'x': 3}
    C = Meta("C", (), ns)
    print(C().x, C.tag)
main()
""",
    'metaclass_returned_and_called_in_one_expression': """\
def get_meta():
    return type

def main():
    C = get_meta()("C", (), {"x": 5})
    print(C().x)
main()
""",
    'static_stdlib_named_metaclass_call': """\
class NamedTupleMeta(type):
    pass

class _TypedDictMeta(type):
    pass

def main():
    C = NamedTupleMeta("C", (), {"x": 6})
    print(C().x)
    D = _TypedDictMeta("D", (), {"x": 7})
    print(D().x)
main()
""",
    'run_time_class_instance_call_unchanged': """\
def init(self, a, b, c):
    self.t = a + b + c

def main():
    Foo = type('Foo', (), {'__init__': init})
    print(Foo(1, 2, 3).t)
main()
""",
    'literal_type_form_unchanged': """\
def main():
    C = type("C", (), {"x": 1})
    print(C().x)
main()
""",
    'type_dunder_new_metaclass_arm_unchanged': """\
def main():
    Meta = type('Meta', (type,), {'tag': 7})
    C = type.__new__(Meta, 'C', (), {'x': 4})
    print(C().x, C.tag)
main()
""",
}


def main():
    for name, src in CASES.items():
        R.test_gimple_matches_cpython(name, src)
    print(f'\n{R._PASS} passed, {R._FAIL} failed')
    return 1 if (R._FAIL or R._TIMEOUT) else 0


if __name__ == '__main__':
    sys.exit(main())

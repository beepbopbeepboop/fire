"""Reflection dispatch registration block: one append, not a unary `+`.

`module_gen._emit_reflection_dispatch` builds the registration chunk --
the `__mojo_register_getattr` constructor, `_mojo_dispatch_is_dataclass`
and `_mojo_dispatch_shallow_copy` -- as ONE `parts.append(...)` gated on
`emit_registration_functions`. Commit 52c18ea01 closed that append after
the constructor chunk, leaving the following chunks as unary-`+`
expressions: every `compile_to_gimple` with registration functions on
(the default) raised

    TypeError: bad operand type for unary +: 'str'

at the `_mojo_dispatch_is_dataclass` line, before any device/GPU code
was reached. These tests pin the concatenated block: a plain program
and a struct program both compile in-process, and the generated C
carries all three definitions.

Everything here is in-process (`gimple_codegen.compile_to_gimple` to C
text; no C compile, no link), so run it directly under
`tools/memslot.py --gb 8`.

The a20n446 additions pin the emission GATE, not just the block: eaec095e1
gated the whole `_emit_reflection_dispatch` call on
`emit_registration_functions and not self._extra_no_mangle`, but that set
is MUTATED during lowering (coro.register adds every generator body name
to it), so any module lowering a generator lost every static dispatch /
virt / repr definition while their prototypes stayed -- `used but never
defined` in the argparse dylib TU and an ld fixup error against
`_mojo_repr_dict`. The gate now reads a construction-time snapshot
(`_ctor_no_mangle`), and the static definitions are unconditional; only
the `__mojo_register_*` constructors are gated.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import build_stdlib_dylib  # noqa: E402
import gimple_codegen  # noqa: E402

PLAIN = """\
def main():
    print("hi")
"""

STRUCT = """\
struct Point:
    var x: Int
    var y: Int

def main():
    var p = Point(3, 4)
    print(p.x + p.y)
"""


def _compile(src: str) -> str:
    return gimple_codegen.compile_to_gimple(
        src, do_imports=False, filename='reflection_gate.mojo',
        auto_gpu=False, gpu_target='metal')


class ReflectionDispatchRegistrationGateTest(unittest.TestCase):
    def test_plain_program_compiles_and_emits_the_registration_block(self) -> None:
        text = _compile(PLAIN)
        self.assertIn('mojo_register_getattr_dispatch(_mojo_dispatch_getattr)', text)
        self.assertIn('static int _mojo_dispatch_is_dataclass (void *obj)', text)
        self.assertIn('static int64_t _mojo_dispatch_shallow_copy (void *obj)', text)

    def test_struct_program_emits_tagged_dispatch_bodies(self) -> None:
        text = _compile(STRUCT)
        self.assertIn('static int _mojo_dispatch_is_dataclass (void *obj)', text)
        self.assertIn('static int64_t _mojo_dispatch_shallow_copy (void *obj)', text)
        # The struct's tag cases interpolate into the same block.
        self.assertIn('_mojo_dispatch_is_dataclass', text)
        self.assertIn('Point', text)


# A generator-bearing .py module: lowering registers the generator body
# names into `gen._extra_no_mangle`, which must NOT suppress the static
# dispatch definitions (the eaec095e1 gate read that mutated set).
_GEN_SRC = """\
class Point:
    def __init__(self, x):
        self.x = x
    def get(self):
        return self.x

def gen(n):
    for i in range(n):
        yield i
"""


class ReflectionDispatchGateShapeTest(unittest.TestCase):
    def test_generator_module_keeps_dispatch_definitions(self) -> None:
        text = build_stdlib_dylib.compile_module_to_c(
            _GEN_SRC, str(ROOT / 'gate_probe.py'), 'gate_probe')
        self.assertIn('static int64_t _mojo_dispatch_getattr (void *obj, char *attr)', text)
        self.assertIn('static int _mojo_dispatch_is_dataclass (void *obj)', text)
        self.assertIn('static int64_t _mojo_dispatch_shallow_copy (void *obj)', text)
        self.assertIn('static MojoList * _mojo_dispatch_fields (void *obj)', text)

    def test_instance_shape_keeps_definitions_drops_constructors(self) -> None:
        # A generic-instance TU (construction-time no_mangle, registration
        # functions off): static definitions stay (its own bodies call
        # them), the duplicate-prone registration constructors go.
        text = build_stdlib_dylib.compile_module_to_c(
            _GEN_SRC, str(ROOT / 'gate_probe.py'), 'gate_probe',
            no_mangle=('Point_get',), emit_registration_functions=False)
        self.assertIn('static int64_t _mojo_dispatch_getattr (void *obj, char *attr)', text)
        self.assertIn('static int _mojo_dispatch_is_dataclass (void *obj)', text)
        self.assertNotIn('mojo_register_getattr_dispatch(_mojo_dispatch_getattr)', text)
        self.assertNotIn('__mojo_register_classes', text)


if __name__ == '__main__':
    unittest.main()

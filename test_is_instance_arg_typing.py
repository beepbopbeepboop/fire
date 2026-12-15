"""Regression test: `<MojoClass>.interpreter._is_instance(f, '<literal>')`
passes the literal as `char *`, not as an int64_t word.

The self-host build (`fire.py build fire.py`, link mode) failed at gcc
with exactly 7 errors, all one message (a20n470, corroborated by three
sibling lanes at the same HEAD):

    passing argument 3 of 'myinterpreter_Interpreter__is_instance'
    makes pointer from integer without a cast [-Wint-conversion]

at the seven external call sites in myinterpreter.py (MojoClass.__call__
and _mojo_host_layout_size), while every `self._is_instance` call inside
Interpreter passed `char *` clean. Root cause, measured on a minimal
do_imports reproduction (this test's snippet): the temp-gen registration
for an imported module records the unannotated `class_name` slot as the
`int64_t` placeholder -- the getattr-name body evidence only resolves
once the defining module is inlined -- and external call sites lowered
before the definition emit the literal through a `(void *)`/`(int64_t)`
cast chain into that registered type. The definition itself spells
`char *`. Annotating the parameter (`class_name: str` in
myinterpreter.py, mirrored in the snippet below) pins every
registration to `char *` and the external sites pass the string-literal
temp directly.

This pin fails if the annotation is removed from either the snippet or
myinterpreter.py: the external call's third argument is then an
`(int64_t)`-cast temp instead of the `_slit_` literal temp.
"""
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# MojoClass deliberately precedes Interpreter, as in myinterpreter.py
# (MojoClass at ~4615, Interpreter._is_instance at ~8110): the external
# call sites are lowered before the definition in emission order.
HELPER = """\
import os as N

class MojoClass:
    def __init__(self, name, fields, methods, interpreter, bases=None,
                 comptime_aliases=None, static_methods=None, class_methods=None,
                 def_scope=None):
        self.name = name
        self.fields = fields
        self.methods = methods
        self.interpreter = interpreter
        self.def_scope = def_scope
        self.bases = bases or []
        self.comptime_aliases = comptime_aliases or {}
        self.static_methods = static_methods or set()
        self.class_methods = class_methods or set()
    def check(self, f):
        for x in self.fields:
            if self.interpreter._is_instance(x, 'VarDecl'):
                return 1
        return 0

class Interpreter:
    def _is_instance(self, obj, class_name: str):
        cls = getattr(N, class_name, None)
        return cls is not None and isinstance(obj, cls)
    def selfcheck(self, f):
        return self._is_instance(f, 'VarDecl')

def main():
    h = MojoClass('C', [], {}, Interpreter())
    print(h.check(1))
"""

MAIN = """\
from helper_pin import Interpreter, MojoClass

def main():
    h = MojoClass('C', [], {}, Interpreter())
    print(h.check(1))
"""

_CALL = re.compile(
    r'(\w+) = (\w+_Interpreter__is_instance) \((\w+), (\w+), (\w+)\);')
_ASSIGN = re.compile(r'\s*(\w+) = (_slit_\d+);')


def _compile_do_imports() -> str:
    import gimple_codegen
    with tempfile.TemporaryDirectory() as td:
        with open(os.path.join(td, 'helper_pin.mojo'), 'w') as fh:
            fh.write(HELPER)
        entry = os.path.join(td, 'main_pin.mojo')
        with open(entry, 'w') as fh:
            fh.write(MAIN)
        return gimple_codegen.compile_to_gimple(
            MAIN, do_imports=True, filename=entry)


def test_external_is_instance_literal_arg_is_char_star():
    c_src = _compile_do_imports()
    # The definition and its prototype spell arg 3 char *.
    assert re.search(
        r'_Bool \w+_Interpreter__is_instance \(Interpreter \*, int64_t, char \*\);',
        c_src), 'prototype does not spell class_name char *'
    literal_temps = {}
    for line in c_src.splitlines():
        m = _ASSIGN.match(line)
        if m:
            literal_temps[m.group(1)] = m.group(2)
    external = []
    for line in c_src.splitlines():
        m = _CALL.search(line)
        if m and m.group(3) != 'self':
            external.append((m.group(3), m.group(5)))
    assert external, 'no external _is_instance call in generated C:\n' + c_src[:2000]
    for _recv, arg3 in external:
        # Arg 3 must BE the string-literal temp (char *), not an
        # (int64_t)-cast of it.
        assert arg3 in literal_temps, (
            f'external _is_instance arg3 temp {arg3} is not the char * '
            f'literal temp (cast chain?):\n{c_src[c_src.find(arg3) - 200:][:400]}')


def test_myinterpreter_is_instance_param_is_annotated():
    # The load-bearing annotation in the real compiler source: removing
    # it reintroduces the 7-error self-host build wall above.
    src = open(os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        'myinterpreter.py')).read()
    assert 'def _is_instance(self, obj, class_name: str):' in src, (
        'myinterpreter._is_instance lost its class_name: str annotation')


if __name__ == '__main__':
    test_external_is_instance_literal_arg_is_char_star()
    test_myinterpreter_is_instance_param_is_annotated()
    print('PASS')

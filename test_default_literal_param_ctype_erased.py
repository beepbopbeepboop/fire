#!/usr/bin/env python3
"""Default-literal parameter evidence must fire for an erased absent annotation.

`mojo/middle/funcs_shared.py::_default_literal_param_ctype` types an
UNANNOTATED parameter from its default literal (`prefix=''` -> `char *`,
`b''` -> `MojoBytes *`, `scale=0.5` -> `double`, `xs=[]` -> `MojoList *`).
`_param_ctype` (the definition) and `module_gen`'s forward-declaration pass
(the prototype) both consult it, and they must answer identically.

On the self-hosted compiled path an absent annotation reaches the callee as
the word 0 (None and 0 share bits, GIR stage 5c -- see
`fire_compiler._ann_absent`), so a `ptype is None` gate never holds there:
`0 is None` is false. The reference passes `None` and the evidence fires, so
the reference declares `char * greet... (char * prefix)` while the compiled
compiler declares `int64_t` -- an `.ci` divergence of exactly the class
`ab-native` reports. `_param_ctype`'s own gates were converted to
`_ann_absent(ptype)` for this reason; the helper it delegates to (and the
prototype loop's bytes/inferred gates) were not.

The erased word is simulated directly: 0 is what the tuple slot hands the
compiled callee. Every erased case below is RED on the unfixed tree.

Run:  python3 test_default_literal_param_ctype_erased.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fire_compiler import DictExpr, FloatLiteral, ListExpr, SetExpr, StringLiteral, TupleExpr
from gimple_codegen import compile_to_gimple
from mojo.middle import funcs_shared

# What an absent annotation is in the compiled compiler: the word 0.
ERASED_ABSENT = 0


def _apply(ctype, pname, ptype, default):
    return funcs_shared._default_literal_param_ctype(
        ctype, pname, ptype, {pname: default})


def test_erased_absent_annotation_fires_default_evidence():
    """(a) The erased word 0 must take the same branches `None` takes."""
    cases = [
        # (ctype, default, expected) -- one per evidence branch.
        ('int64_t', StringLiteral(''), 'char *'),
        ('int64_t', StringLiteral('', is_bytes=True), 'MojoBytes *'),
        ('char *', StringLiteral('', is_bytes=True), 'MojoBytes *'),
        ('int64_t', FloatLiteral(0.5), 'double'),
        ('int64_t', ListExpr([]), 'MojoList *'),
        ('int64_t', TupleExpr([]), 'MojoList *'),
        ('int64_t', SetExpr([]), 'MojoSet *'),
        ('int64_t', DictExpr([]), 'MojoDict *'),
    ]
    for ctype, default, expected in cases:
        got = _apply(ctype, 'p', ERASED_ABSENT, default)
        assert got == expected, (
            f"(a) erased absent annotation: ctype={ctype!r} "
            f"default={type(default).__name__} -> {got!r}, want {expected!r}")


def test_reference_none_still_fires():
    """(b) The CPython reference spelling (`None`) is unchanged."""
    assert _apply('int64_t', 'p', None, StringLiteral('')) == 'char *'
    assert _apply('int64_t', 'p', None, FloatLiteral(0.5)) == 'double'


def test_annotated_parameter_is_not_overridden():
    """(c) An annotation outranks default evidence, erased or not."""
    for ptype in ('char *', 'int64_t'):
        got = _apply('int64_t', 'p', ptype, StringLiteral(''))
        assert got == 'int64_t', (
            f"(c) annotated ptype={ptype!r} was overridden by the default "
            f"evidence ({got!r})")


def test_container_default_rebound_to_scalar_keeps_the_word():
    """(c2) A container default beside a body binding of another kind (a
    string) is the boxed word, not the container pointer: the one slot holds
    both values and needs a runtime tag. The helper must not answer the
    default's container type there."""
    import fire_compiler
    stmts = fire_compiler.Parser(fire_compiler.py_tokenize(
        'def g(r=()):\n    r = "a"\n    return r\n'
        'def k(r={}):\n    r = [1]\n')).parse_module()
    fns = [s for s in stmts if isinstance(s, fire_compiler.FunctionDef)]
    got_g = funcs_shared._default_literal_param_ctype(
        'int64_t', 'r', None, fns[0].param_defaults, fns[0].body)
    got_k = funcs_shared._default_literal_param_ctype(
        'int64_t', 'r', None, fns[1].param_defaults, fns[1].body)
    assert got_g == 'int64_t', (
        f"string rebound beside a tuple default -> {got_g!r}, want 'int64_t'")
    assert got_k == 'int64_t', (
        f"list rebound beside a dict default -> {got_k!r}, want 'int64_t'")


def test_reference_declares_default_string_param_char_star():
    """(d) On the reference path both halves of the signature agree: the
    prototype and the definition declare the default-string parameter
    `char *`. This is the output the compiled compiler must match."""
    src = (
        'def greet(prefix=""):\n'
        '    return prefix + "!"\n'
        '\n'
        'def main():\n'
        '    print(greet())\n'
        '\n'
        'main()\n'
    )
    c_src = compile_to_gimple(src, do_imports=False, filename='greet.mojo')
    assert re.search(r'char \* greet_[0-9a-f]+ \(char \*\);', c_src), (
        "(d) reference prototype does not declare the parameter char *")
    assert re.search(r'char \* greet_[0-9a-f]+ \(char \* prefix\)', c_src), (
        "(d) reference definition does not declare the parameter char *")


if __name__ == '__main__':
    test_erased_absent_annotation_fires_default_evidence()
    test_reference_none_still_fires()
    test_annotated_parameter_is_not_overridden()
    test_container_default_rebound_to_scalar_keeps_the_word()
    test_reference_declares_default_string_param_char_star()
    print("PASS: default-literal param evidence fires for an erased absent annotation")

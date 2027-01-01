#!/usr/bin/env python3
"""Regression: the two call sites migrated for the type-string ratchet.

The `type-string-ratchet` gate failure (fixed by e88cfbd15, whose bug
doc was deleted in the same commit) was the ratchet job going red when
8e2e1d6fb3 landed two `== '<C type>'` comparisons:

  - `emit_calls._unknown_or_fits`:  `c_client_callable_ctype(_a) == 'int64_t'`
    became `TypeLattice.is_word(...)`
  - `emit_infra._mg_arm_guard`:     `field_t == 'char *'`
    became `TypeLattice.is_cstr(field_t)`

`test_type_string_ratchet.py` counts the spellings (0 allowed) and
`test_type_lattice_predicates.py` pins the predicates in isolation, but
neither pins WHICH predicate these two sites chose. Swapping `is_word`
for `is_int_word` (or `is_cstr` for `is_str`) would keep the census at 0
and keep both predicates correct, yet change generated code: an `int`
argument would start fitting any overload parameter, or a `MojoStr *`
global field would take the text-word arm. This test pins the sites
directly.

The same pin for `emit_infra._pv_annotation_class`, migrated at the
`794e379893` ledger close: the site spelled the Python scalar annotations
as a tuple, which the census counts as a type tuple, so it now asks
`is_scalar_annotation` -- extended in `mojo/middle/types.py` with the
Python spellings (`_PY_SCALAR_ANNOTATIONS`) that `_TYPE_MAP` lacked for
`int`. These cases pin which answers that site keeps for each spelling:
a predicate swap, or dropping the extension, would keep the census at 0
yet misclassify an annotated `int`/`str`/`object` parameter.

The `Type`-form cases are the ones that fail on the pre-fix code: the
old `== 'int64_t'` / `== 'char *'` comparisons answer False for a
`mojo.ir.types.Type` value, while the predicates answer the same for a
`Type` as for its spelling (stage 4's bridge, `_as_type`). The string
cases pass before and after and pin that the migration preserved them.

The same pin for the PEP 750 t-string sites migrated when the ratchet
went red again at bc40b63501 (landed on master as 6782f7c81, predicates
`TypeLattice.is_tstr_template` / `is_tstr_interpolation`):

  - `emit_infra._stringify_value`: `et == 'MojoTStrTemplate *'` became
    `is_tstr_template(et)` (and likewise for the interpolation handle)
  - `emit_resolve._repr_value`: the same two handle tests

`test_type_lattice_predicates.py` pins those predicates in isolation,
but not which predicate these sites chose: swapping template for
interpolation would keep the census at 0, keep both predicates correct,
and print a Template through `mojo_interpolation_repr`. These cases pin
the sites directly, in both spellings.

The same pin for the `type_of(x)(from_bits=v)` word arm migrated when
the ratchet went red again at the plugin-hook comptime landing
(97ba91b77; the gate job's own ledger entry was deleted with its fix,
2026-12-10):

  - `emit_calls._lower_call`'s from_bits arm: `_ot == 'int64_t'` became
    `TypeLattice.is_word(_ot)`, the one spelling of the word.

An `is_int_word` swap at this site would keep the census at 0 and take
the word arm for a 4-byte `int` (casting where the lowering must fall
through to the generic fnptr dispatch); the old `== 'int64_t'` answers
False for a `Type` value, which the stage-4 bridge must accept. Both
wrong choices fail one of the cases below. The unsigned word and a
missing type likewise take no arm. (The rescue branch for this fix,
cbd393a9c, pinned the same sites against a real `GimpleGen`; its
Type-form unsigned/missing-type cases are adapted into the fake-gen
form below, which asserts the exact fall-through.)

The same pin for the runtime-call return arm of
`cpp_core._cpp_receiver_ctype`, migrated when the ratchet went red
again at 2361498605 (the hit landed with 95c96d6da):

  - `cpp_core._cpp_receiver_ctype`: `_rs[0] == 'char *'` (the return
    spelling in RT_SIGS) became `TypeLattice.is_cstr(_rs[0])`.

An `ends_in_star` swap at this site would keep the census at 0 and
type every pointer-returning runtime helper (`calloc`, a `MojoStr *`
factory) as a char* receiver, dispatching chained calls through the
char* method family; an `is_str` swap would do the same for lazy
`MojoStr *` returns. The string cases pin those answers against the
real RT_SIGS table. The Type-form case (a CHARP return in the table,
restored after the check) fails on the pre-fix code: `== 'char *'`
answers False for a `Type`, the predicate answers True.

The same pin for the narrow-float bit accessors of
`emit_methods._lower_float_bit_accessor` (and their gate in
`_lmc_scalar_receiver`), migrated when the ratchet went red again at
00750ac4c7 (the casesgen sibling build): `ot == '__fp16'` /
`ot == '__bf16'` became `TypeLattice.is_fp16` / `is_bf16` (the latter
new, beside is_fp16) and `ot in ('__fp16', '__bf16')` became
`is_narrow_float`. An is_narrow_float swap at either single-spelling
arm would keep the census at 0 yet run Float16 receivers through the
bfloat16 converter (or the reverse); the Type forms fail on the
pre-fix comparisons, which answer False for a `Type`. The census
regex also learned `__bf16`, which it previously did not count.

The same pin for the coroutine path's module-global write
(`cpp_core._cpp_global_assign_lines`), migrated when the ratchet went red
again at ed87ab9ba1 (the coroutine global-write arm landed with
`ftype not in ('double', 'float', 'long double')`): the tuple became
`TypeLattice.is_float`, the one spelling of "a float-valued C scalar".
A `is_numeric` swap would launder an `int64_t` field's value through
`intptr_t`; an `is_double` swap would leave `float` there; the Type forms
fail on the pre-fix membership test, which answers False for a `Type`.

The same pin for the variadic `consume_elements` lowering
(`emit_methods._lower_variadic_consume_elements`), migrated when the
ratchet went red again at 847f30dc58 (the fix commit 878cb23be):

  - the receiver test `_as_str(gen._quick_type(recv)) != 'MojoList *'`
    became `TypeLattice.is_list(...)`;
  - the element-fetch arm `_suf == 'double'` became
    `TypeLattice.is_double(_suf)`, where `_suf` is
    `TypeLattice.list_suffix(elt_t)` (`'double'` / `'str'` / `'int'`).

`_as_str` is the identity in CPython (a static `str` view for the
self-hosted path), so the old receiver test answered True ("decline")
for a `Type`-form `MojoList *` -- a `Type` is not the string -- where
the predicate accepts it: that Type-form case is the one that fails
on the pre-fix code. The string cases pin the answers both spellings
share: only an exact `MojoList *` receiver takes the arm (an
`ends_in_star` swap would take a `MojoDict *` too, a missing type
crashes nothing), a `double` element fetches `mojo_list_get_double`
with no coercion, a `float` element fetches the same double slot and
coerces down to `float`, a `char *` element fetches
`mojo_list_get_str`, and every other element fetches
`mojo_list_get_int_fast_lenient` as an `int64_t` word (coerced when
the declared element type is narrower). The `_fast_lenient` accessor
is the deliberate loop-internal twin of `mojo_list_get_int` (00775d970c):
identical semantics but inlinable, so a loop-controlled element load
does not pay a registry-probing call per element.

The same pin for the two sites migrated when the ratchet went red at f9f8be47a2:

  - `emit_calls._lower_write_sequence_to`: the writer word test
    `gen._quick_type(node.args[0]) != 'int64_t'` became
    `TypeLattice.is_word(...)`;
  - `emit_infra._comptime_call_probe`: the sig-ret test
    `_comptime_sig_ret(fn_src, name) != 'char *'` became
    `not TypeLattice.is_cstr(...)`.

  - `emit_calls._lower_write_sequence_to(writer int64_t)` takes the arm;
    `writer Type(int64_t)` takes the arm (the stage-4 bridge — an
    `== 'int64_t'` comparison answers False for a `Type`, dropping the bits value);
    `writer int` / `writer None` / `writer char *` decline.
  - `emit_infra._comptime_call_probe(sig 'char *')` skips evaluation;
    `sig Type(char *)` skips too; `sig 'int64_t'` evaluates to 42;
    `sig MojoStr *` evaluates (an `is_str` swap would skip it and return
    `[0, 0]`); missing source declines. The string cases pin that the
    migration preserved the old answers: only the exact word takes the
    write_sequence_to arm (an `is_int_word` swap would take an `int`
    writer), and only the eager C string skips the comptime evaluation
    (an `is_str` swap would skip a lazy `MojoStr *` too).

The same pin for the call-site return-type probe
(`gimple_codegen.GimpleGen._func_return_type_for_call`), migrated when
the ratchet went red again at 797742323 (the import-source return probe
landed with `_cur in ('int64_t', 'int', 'unknown')`): the tuple became
`TypeLattice.is_int_word(_cur) or TypeLattice.is_unsolved(_cur)`.
`is_int_word` answers exactly the pair the tuple named (`int`/`int64_t`,
the module_loader default), and `is_unsolved` is the sanctioned
"no answer" question -- `''` and `'unknown'` are one fact, and the
pre-fix tuple named only `'unknown'`. An `is_int` swap (the lattice's
whole integer table) would keep the census at 0 yet probe a real
inferred `int32_t`/`uint64_t` return and override it with the source's
re-inference; the cases below pin that a stored answer outside the pair
is returned as is. The `''` and Type-form cases fail on the pre-fix
tuple, which answers False for both.

Run: `python3 test_type_string_ratchet_call_sites.py` (imports only,
no compile).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fire_compiler as fc
import gimple_codegen
import mojo.ir.types as gir_types
from mojo.backend_gimple import cpp_core
from mojo.backend_gimple.cpp_core import _cpp_global_assign_lines, _cpp_receiver_ctype
from mojo.backend_gimple.emit_methods import _lower_float_bit_accessor, _lower_variadic_consume_elements, _lmc_scalar_receiver
from mojo.backend_gimple.emit_calls import _lower_call, _unknown_or_fits, _lower_write_sequence_to
from mojo.backend_gimple.emit_infra import _mg_arm_guard, _pv_annotation_class, _stringify_value, _comptime_call_probe
from mojo.backend_gimple.emit_resolve import _repr_value


def main() -> int:
    bad = []

    def check(label, thunk, want):
        try:
            got = thunk()
        except Exception as e:  # a crash is a failure, not a silent pass
            bad.append('%s: raised %s: %s' % (label, type(e).__name__, e))
            return
        if got != want:
            bad.append('%s: got %r, want %r' % (label, got, want))

    # _unknown_or_fits(gen, arg_ctypes, pts): `gen` is unused.
    # The word (string or Type spelling) fits any parameter type.
    check("_unknown_or_fits(['int64_t'], ['double'])",
          lambda: _unknown_or_fits(None, ['int64_t'], ['double']), True)
    check("_unknown_or_fits([I64], ['double'])",
          lambda: _unknown_or_fits(None, [gir_types.I64], ['double']), True)
    check("_unknown_or_fits([I64, 'char *'], ['double', 'char *'])",
          lambda: _unknown_or_fits(None, [gir_types.I64, 'char *'],
                                   ['double', 'char *']), True)
    # is_word is applied after c_client_callable_ctype, so a callable
    # spelling still maps onto the word and fits any parameter.
    check("_unknown_or_fits(['std::function<int64_t()>'], ['double'])",
          lambda: _unknown_or_fits(None, ['std::function<int64_t()>'],
                                   ['double']), True)
    # 'int' is NOT the word: no shortcut past a mismatched parameter,
    # but the overload-choice mapping still equates it with 'int64_t'.
    # (An is_int_word swap at this site would fail the first of these.)
    check("_unknown_or_fits(['int'], ['double'])",
          lambda: _unknown_or_fits(None, ['int'], ['double']), False)
    check("_unknown_or_fits(['int'], ['int64_t'])",
          lambda: _unknown_or_fits(None, ['int'], ['int64_t']), True)
    # Non-word arguments must match their parameter exactly.
    check("_unknown_or_fits(['char *'], ['char *'])",
          lambda: _unknown_or_fits(None, ['char *'], ['char *']), True)
    check("_unknown_or_fits(['char *'], ['double'])",
          lambda: _unknown_or_fits(None, ['char *'], ['double']), False)
    check("_unknown_or_fits(['int64_t'], ['double', 'int64_t']) (len mismatch)",
          lambda: _unknown_or_fits(None, ['int64_t'],
                                   ['double', 'int64_t']), False)
    # Missing types are not the word and must not crash the predicate.
    check("_unknown_or_fits([None], ['double'])",
          lambda: _unknown_or_fits(None, [None], ['double']), False)
    check("_unknown_or_fits([''], ['double'])",
          lambda: _unknown_or_fits(None, [''], ['double']), False)

    # _mg_arm_guard(field_t, val_t)
    # Integer word into a text field: string and Type spellings alike.
    check("_mg_arm_guard('char *', 'int64_t')",
          lambda: _mg_arm_guard('char *', 'int64_t'), 'text-word')
    check("_mg_arm_guard(CHARP, 'int64_t')",
          lambda: _mg_arm_guard(gir_types.CHARP, 'int64_t'), 'text-word')
    # Exact spelling only: 'char*' is not 'char *', and a lazy MojoStr
    # is not an eager C string. (An is_str / ends_in_star swap at this
    # site would fail one of these.)
    check("_mg_arm_guard('char*', 'int64_t')",
          lambda: _mg_arm_guard('char*', 'int64_t'), None)
    check("_mg_arm_guard('MojoStr *', 'int64_t')",
          lambda: _mg_arm_guard('MojoStr *', 'int64_t'), None)
    # Integer word into an integer field.
    check("_mg_arm_guard('int64_t', 'int64_t')",
          lambda: _mg_arm_guard('int64_t', 'int64_t'), 'int-word')
    check("_mg_arm_guard('int', 'int64_t')",
          lambda: _mg_arm_guard('int', 'int64_t'), 'int-word')
    # Agreeing types store plainly; incompatible kinds take no arm.
    check("_mg_arm_guard('char *', 'char *')",
          lambda: _mg_arm_guard('char *', 'char *'), 'plain')
    check("_mg_arm_guard('double', 'double')",
          lambda: _mg_arm_guard('double', 'double'), 'plain')
    check("_mg_arm_guard('char *', 'double')",
          lambda: _mg_arm_guard('char *', 'double'), None)
    check("_mg_arm_guard('double', 'int64_t')",
          lambda: _mg_arm_guard('double', 'int64_t'), None)
    check("_mg_arm_guard(None, 'int64_t')",
          lambda: _mg_arm_guard(None, 'int64_t'), None)

    # The PEP 750 t-string dispatch sites. A fake gen whose `_call_expr`
    # names the runtime helper it was asked for, so the chosen predicate
    # is observable without compiling anything. `enode` stays None, so
    # neither site reaches a gen method before its handle arms.
    class _FakeGen:
        def __init__(self):
            # `_stringify_value` reads the function-value word table
            # (`gen._func_value_names`, added when builtin names used as
            # values learned to print their handle); empty here, so no
            # operand is a function word and the t-string arms decide.
            self._func_value_names = {}

        def _call_expr(self, _ret, fn, args):
            return '%s(%s)' % (fn, ','.join(v for _t, v in args))

    _gen = _FakeGen()
    _tmpl_ty = gir_types.type_named('MojoTStrTemplate *')
    _interp_ty = gir_types.type_named('MojoTStrInterpolation *')
    check("_stringify_value('MojoTStrTemplate *', 'tmpl')",
          lambda: _stringify_value(_gen, 'MojoTStrTemplate *', 'tmpl'),
          'mojo_template_repr(tmpl)')
    check("_stringify_value(Type('MojoTStrTemplate *'), 'tmpl')",
          lambda: _stringify_value(_gen, _tmpl_ty, 'tmpl'),
          'mojo_template_repr(tmpl)')
    check("_stringify_value('MojoTStrInterpolation *', 'interp')",
          lambda: _stringify_value(_gen, 'MojoTStrInterpolation *', 'interp'),
          'mojo_interpolation_repr(interp)')
    check("_stringify_value(Type('MojoTStrInterpolation *'), 'interp')",
          lambda: _stringify_value(_gen, _interp_ty, 'interp'),
          'mojo_interpolation_repr(interp)')
    check("_repr_value('MojoTStrTemplate *', 'tmpl')",
          lambda: _repr_value(_gen, 'MojoTStrTemplate *', 'tmpl'),
          'mojo_template_repr(tmpl)')
    check("_repr_value(Type('MojoTStrTemplate *'), 'tmpl')",
          lambda: _repr_value(_gen, _tmpl_ty, 'tmpl'),
          'mojo_template_repr(tmpl)')
    check("_repr_value('MojoTStrInterpolation *', 'interp')",
          lambda: _repr_value(_gen, 'MojoTStrInterpolation *', 'interp'),
          'mojo_interpolation_repr(interp)')
    check("_repr_value(Type('MojoTStrInterpolation *'), 'interp')",
          lambda: _repr_value(_gen, _interp_ty, 'interp'),
          'mojo_interpolation_repr(interp)')

    # The `type_of(x)(from_bits=v)` word arm. A fake gen answers `x_type`
    # for `x` and a word for the bits value; the fall-through past the arm
    # (the callee is a call, so `_lower_call` ends in `_lc_non_ident_callee`'s
    # fnptr dispatch, which this gen catches with a sentinel) makes "no arm
    # taken" a return value rather than a crash. The arm's predicate choice is
    # observable in what comes back: the word arm casts, the fall-through does
    # not.
    class _BitsGen:
        def __init__(self, x_type):
            self._x_type = x_type
            self.casts = []

        def _locally_binds_name(self, _name):
            return False

        def _lower_dealloc_thin_allocation(self, _node):
            # `_lower_call` asks every gen about thin-allocation deallocs
            # before its arms; this callee is not one.
            return None

        def _maybe_lower_mlir_op(self, _node):
            # Same for the MLIR-op route: `type_of(...)` is not one.
            return None

        def lower_expr(self, node):
            if isinstance(node, fc.CallExpr):
                # The inner `type_of(...)` call, lowered only on the
                # fall-through past the from_bits arm.
                return 'int', 'inner'
            if getattr(node, 'name', None) == 'x':
                return self._x_type, 'x'
            return 'int64_t', 'b'  # the from_bits value

        def _cast(self, t, v):
            self.casts.append((t, v))
            return '(%s)(%s)' % (t, v)

        def _lower_fnptr_call_value(self, _t, _v, _node, _ret):
            return 'FNPTR', 'FNPTR'

    def _bits_node():
        return fc.CallExpr(
            func=fc.CallExpr(func=fc.IdentExpr(name='type_of'),
                             args=[fc.IdentExpr(name='x')]),
            kwargs=[('from_bits', fc.IdentExpr(name='b'))])

    _gen_w = _BitsGen('int64_t')
    check("type_of(x)(from_bits=b), x int64_t -> the word arm casts",
          lambda: _lower_call(_gen_w, _bits_node()), ('int64_t', '(int64_t)(b)'))
    check("the word arm cast the bits value once",
          lambda: _gen_w.casts, [('int64_t', 'b')])
    # The stage-4 bridge: a `Type` value for x takes the arm too (the old
    # `== 'int64_t'` answered False for it, dropping the bits value).
    _gen_t = _BitsGen(gir_types.I64)
    check("type_of(x)(from_bits=b), x Type(I64) -> the word arm casts",
          lambda: _lower_call(_gen_t, _bits_node())[0], gir_types.I64)
    # 'int' is NOT the word: no arm, the call falls through to the generic
    # fnptr dispatch and casts nothing (an is_int_word swap would cast here).
    _gen_i = _BitsGen('int')
    check("type_of(x)(from_bits=b), x int -> no word arm",
          lambda: _lower_call(_gen_i, _bits_node()), ('FNPTR', 'FNPTR'))
    check("the fall-through casts nothing", lambda: _gen_i.casts, [])
    # The Type spelling of the non-word int: an is_int_word swap takes
    # this arm too (the predicates answer alike for a Type and its
    # spelling), so the string case above does not pin it alone.
    _gen_ti = _BitsGen(gir_types.INT)
    check("type_of(x)(from_bits=b), x Type(INT) -> no word arm",
          lambda: _lower_call(_gen_ti, _bits_node()), ('FNPTR', 'FNPTR'))
    check("the Type(INT) fall-through casts nothing", lambda: _gen_ti.casts, [])
    # The unsigned word is not THE word, in either spelling: `is_uword`
    # is is_word's unsigned twin, and a site that accepted both would
    # cast a UInt64 target's bits through the signed word arm.
    _gen_u = _BitsGen('uint64_t')
    check("type_of(x)(from_bits=b), x uint64_t -> no word arm",
          lambda: _lower_call(_gen_u, _bits_node()), ('FNPTR', 'FNPTR'))
    check("the uint64_t fall-through casts nothing", lambda: _gen_u.casts, [])
    _gen_tu = _BitsGen(gir_types.U64)
    check("type_of(x)(from_bits=b), x Type(U64) -> no word arm",
          lambda: _lower_call(_gen_tu, _bits_node()), ('FNPTR', 'FNPTR'))
    check("the Type(U64) fall-through casts nothing", lambda: _gen_tu.casts, [])
    # A missing type is not the word and must not crash the arm test.
    _gen_n = _BitsGen(None)
    check("type_of(x)(from_bits=b), x None -> no word arm",
          lambda: _lower_call(_gen_n, _bits_node()), ('FNPTR', 'FNPTR'))
    check("the None fall-through casts nothing", lambda: _gen_n.casts, [])

    # _pv_annotation_class(gen, caller_key, param_name): the annotation a
    # `self.<f> = <param>` store carries. A fake gen carries only the two
    # tables the function reads. The Python scalar spellings are the
    # migrated arm: before the `is_scalar_annotation` extension, `int`
    # answered 'unknown' there (it is not in `_TYPE_MAP`), so these pin
    # the extension as well as the site's other answers.
    class _AnnGen:
        def __init__(self, anns, structs=None):
            self._pv_param_ann = {'K_set': anns}
            self._pv_structs = structs or {}

    def _ann_class(ann, structs=None):
        return _pv_annotation_class(_AnnGen({'v': ann}, structs), 'K_set', 'v')

    for _spelling in ('int', 'float', 'bool', 'Int', 'Float64', 'Bool'):
        check("_pv_annotation_class(%r) is scalar" % _spelling,
              lambda s=_spelling: _ann_class(s), 'scalar')
    check("_pv_annotation_class('str') is refs",
          lambda: _ann_class('str'), 'refs')
    check("_pv_annotation_class('bytes') is refs",
          lambda: _ann_class('bytes'), 'refs')
    check("_pv_annotation_class(struct name) is refs",
          lambda: _ann_class('Node', {'Node': object()}), 'refs')
    # `object` is excluded BEFORE the scalar predicate, even though
    # `is_scalar_annotation('object')` is True through `_TYPE_MAP`: "any
    # value" is not a representation decision, so dropping the exclusion
    # would misclassify it as scalar.
    check("_pv_annotation_class('object') is unknown",
          lambda: _ann_class('object'), 'unknown')
    check("_pv_annotation_class(unknown user type) is unknown",
          lambda: _ann_class('Whatever'), 'unknown')
    check("_pv_annotation_class(missing param) is unknown",
          lambda: _pv_annotation_class(_AnnGen({'w': 'int'}), 'K_set', 'v'),
          'unknown')
    check("_pv_annotation_class(missing callee) is unknown",
          lambda: _pv_annotation_class(_AnnGen({'v': 'int'}), 'K_other', 'v'),
          'unknown')

    # cpp_core._cpp_receiver_ctype(gen, e): a call to a bare runtime
    # helper used as a receiver. A fake gen carries only the declared
    # locals the function reads first (`_cpp_declared`); the arm consults
    # the real RT_SIGS table. `getenv`/`input` return 'char *' there.
    class _RecvGen:
        def __init__(self, declared=None):
            self._cpp_declared = declared

    def _recv_ret(name, declared=None):
        return _cpp_receiver_ctype(
            _RecvGen(declared),
            fc.CallExpr(func=fc.IdentExpr(name=name),
                        args=[fc.IdentExpr(name='x')]))

    check("_cpp_receiver_ctype(getenv(...)) is char *",
          lambda: _recv_ret('getenv', {}), 'char *')
    check("_cpp_receiver_ctype(input(...)) is char *",
          lambda: _recv_ret('input', {}), 'char *')
    # No declared-locals table at all (`declared is None`) takes the arm too.
    check("_cpp_receiver_ctype(getenv(...), declared None) is char *",
          lambda: _recv_ret('getenv', None), 'char *')
    # Pointer returns that are not char* take no arm: an `ends_in_star`
    # swap would type these as char* receivers, an `is_str` swap would
    # take the MojoStr * factory.
    check("_cpp_receiver_ctype(calloc(...)) [void *] is None",
          lambda: _recv_ret('calloc', {}), None)
    check("_cpp_receiver_ctype(mojo_str_concat(...)) [MojoStr *] is None",
          lambda: _recv_ret('mojo_str_concat', {}), None)
    check("_cpp_receiver_ctype(atoi(...)) [int] is None",
          lambda: _recv_ret('atoi', {}), None)
    check("_cpp_receiver_ctype(mojo_dict_kind_byte(...)) [char] is None",
          lambda: _recv_ret('mojo_dict_kind_byte', {}), None)
    check("_cpp_receiver_ctype(unknown runtime fn) is None",
          lambda: _recv_ret('no_such_runtime_fn_xyz', {}), None)
    # A declared local shadows the runtime name: the arm is not taken.
    check("_cpp_receiver_ctype(getenv(...)) with getenv declared is None",
          lambda: _recv_ret('getenv', {'getenv': 'int64_t'}), None)

    # The Type-form case: a CHARP return in the table answers False to
    # the old `== 'char *'` and True to is_cstr, the stage-4 bridge the
    # other sites in this file pin. RT_SIGS holds C spellings today, so
    # the entry is planted for the check and removed again (in a finally,
    # so a failing check cannot leak it into later cases).
    def _charp_typed_ret():
        _saved = cpp_core._RT_SIGS.get('fake_charp_fn')
        cpp_core._RT_SIGS['fake_charp_fn'] = [gir_types.CHARP]
        try:
            return _recv_ret('fake_charp_fn', {})
        finally:
            if _saved is None:
                cpp_core._RT_SIGS.pop('fake_charp_fn', None)
            else:
                cpp_core._RT_SIGS['fake_charp_fn'] = _saved

    check("_cpp_receiver_ctype(fake Type(char *) return) is char *",
          _charp_typed_ret, 'char *')

    # cpp_core._cpx_member_expr, the body-local `cls` arm (contextlib's
    # `cls = type(cm)`; `cls.__aenter__`): a `cls` whose declared type is
    # the class WORD reads the run-time class table through its tag. The
    # arm asked `== 'int64_t'`, which answers False for a `Type` value, so
    # a Type-form word fell through to the raw-pointer `mojo_getattr_any`.
    # It asks `TypeLattice.is_word`, which answers the same for both forms.
    class _ClsGen:
        def __init__(self, declared):
            self._cpp_declared = declared
            self._cpp_gen_cls_receiver = False
            self._cpp_gen_self_struct = None
            self._cpp_struct_narrow = {}
            self._class_attrs = {}
            self._struct_method_names = {}
            self.struct_field_types = {}

        def _cpp_struct_ptr_local(self, _name):
            return None

    def _cls_attr(declared):
        return cpp_core._cpx_member_expr(
            _ClsGen(declared),
            fc.MemberExpr(obj=fc.IdentExpr(name='cls'), member='x')).show()

    class_word = 'mojo_class_getattr(mojo_classobj_tag(cls), "x")'
    check("_cpx_member_expr(cls.x, declared 'int64_t') is the class-word read",
          lambda: _cls_attr({'cls': 'int64_t'}), class_word)
    check("_cpx_member_expr(cls.x, declared I64) is the class-word read",
          lambda: _cls_attr({'cls': gir_types.I64}), class_word)

    # emit_methods._lower_float_bit_accessor and the _lmc_scalar_receiver
    # gate: the narrow-float bit accessors. A fake gen records the builder
    # instructions the lowering emits, so the converter each arm picks —
    # and whether the gate takes the accessor arm at all — is observable
    # without compiling anything.
    class _BitsAccessGen:
        def __init__(self, var_types=None):
            self.var_types = var_types or {}
            self._module_alias_names = ()
            self._stmt_line_directive = ''
            self.body_lines = []
            self._last_was_terminal = False
            self.temps = 0

        def _new_temp(self, _t):
            self.temps += 1
            return '_t%d' % self.temps

        def _ensure_local(self, _t, v):
            return v

        def _stub_result(self, ctype, value, _note):
            return ctype, value

        def emitted(self):
            return '\n'.join(i.line() for i in self.body_lines)

    def _bit_call(method):
        return fc.CallExpr(func=fc.MemberExpr(obj=fc.IdentExpr(name='x'),
                                             member=method),
                           args=[], kwargs=[])

    # `_lower_float_bit_accessor(gen, ov_local, ot, method)`: one runtime
    # reinterpret per spelling, and the signed read sign-extends from 16 bits.
    for _ot, _sym in (('__fp16', 'mojo_half_to_bits'),
                      ('__bf16', 'mojo_bfloat16_to_bits'),
                      ('float', 'mojo_float_to_bits'),
                      ('double', 'mojo_double_to_bits')):
        _g = _BitsAccessGen()
        check("_lower_float_bit_accessor(%r) returns the int64_t word" % _ot,
              lambda g=_g, t=_ot: _lower_float_bit_accessor(g, 'x', t, 'to_bits')[0],
              'int64_t')
        check("_lower_float_bit_accessor(%r) calls %s" % (_ot, _sym),
              lambda g=_g, s=_sym: s in g.emitted(), True)
    _g = _BitsAccessGen()
    _lower_float_bit_accessor(_g, 'x', '__fp16', '_to_bits_signed')
    check("the signed __fp16 read sign-extends from 16 bits",
          lambda: '(int16_t)(mojo_half_to_bits (x))' in _g.emitted(), True)
    _g = _BitsAccessGen()
    _lower_float_bit_accessor(_g, 'x', '__bf16', '_to_bits_signed')
    check("the signed __bf16 read sign-extends from 16 bits (not the half converter)",
          lambda: '(int16_t)(mojo_bfloat16_to_bits (x))' in _g.emitted()
          and 'mojo_half_to_bits' not in _g.emitted(), True)
    # The Type forms fail on the pre-fix `==` comparisons (a Type is not
    # the string), and pass on the predicates.
    def _acc_emitted(ot):
        _g = _BitsAccessGen()
        _lower_float_bit_accessor(_g, 'x', ot, 'to_bits')
        return _g.emitted()

    check("half to_bits (Type form) uses the half converter",
          lambda: 'mojo_half_to_bits (x)' in _acc_emitted(gir_types.F16), True)
    check("bf16 to_bits (Type form) uses the bfloat16 converter",
          lambda: 'mojo_bfloat16_to_bits (x)' in _acc_emitted(gir_types.BF16), True)

    # `_lmc_scalar_receiver`: the accessor gate must take all four float
    # spellings (the two narrow ones through `is_narrow_float`) and none of
    # the integer spellings. An `is_fp16` swap at the gate leaves `__bf16`
    # on the identity stub; an `is_float` swap would also answer for a
    # spelling `_lower_float_bit_accessor` has no arm for.
    for _ot, _sym in (('__fp16', 'mojo_half_to_bits'),
                      ('__bf16', 'mojo_bfloat16_to_bits'),
                      ('float', 'mojo_float_to_bits'),
                      ('double', 'mojo_double_to_bits')):
        _node = _bit_call('to_bits')
        _g = _BitsAccessGen({'x': _ot})
        check("_lmc_scalar_receiver(%r).to_bits takes the accessor arm" % _ot,
              lambda g=_g, n=_node, t=_ot: _lmc_scalar_receiver(
                  g, n, n.func, 'to_bits', t, 'x')[0], 'int64_t')
        check("_lmc_scalar_receiver(%r).to_bits calls %s" % (_ot, _sym),
              lambda g=_g, s=_sym: s in g.emitted(), True)
    for _ot in ('int64_t', 'int', 'uint8_t'):
        _node = _bit_call('to_bits')
        _g = _BitsAccessGen({'x': _ot})
        check("_lmc_scalar_receiver(%r).to_bits takes no accessor arm" % _ot,
              lambda g=_g, n=_node, t=_ot: _lmc_scalar_receiver(
                  g, n, n.func, 'to_bits', t, 'x'), (_ot, 'x'))

    # cpp_core._cpp_global_assign_lines: `name = value` inside a coroutine
    # body writes the module-globals field, with the `(T)(intptr_t)` leg
    # only for a NON-float field (a float has no integer word to launder
    # the value through). A fake gen answers the field's ctype, so which
    # arm the site picks for each spelling is observable without a compile.
    class _GlobalAssignGen:
        module_name = 'm'
        _current_module_ctx = None

        def __init__(self, field_ctype):
            self._field_ctype = field_ctype
            self._cpp_module_global_refs = set()

        def _cpp_expr(self, _node):
            return 'VAL'

        def _module_global_field_type(self, _mod, _name):
            return self._field_ctype, 'mt'

    def _global_write(field_ctype):
        s = fc.AssignStmt(target=fc.IdentExpr(name='g'),
                          value=fc.IntLiteral(value=1))
        return _cpp_global_assign_lines(
            _GlobalAssignGen(field_ctype), s, 'g', '  ')[0].show()

    # A float field takes the value directly -- for `double` (what the
    # module-global scan freezes today) AND for `float`, which an
    # own-overlay conclusion can carry (`_own_overlay_global_ctype`'s
    # rule 2 names `float` explicitly). An `is_double` swap at this site
    # would leave `float` on the intptr_t leg.
    check("_cpp_global_assign_lines('double') stores directly",
          lambda: _global_write('double'), '_m_globals.g = VAL;')
    check("_cpp_global_assign_lines('float') stores directly",
          lambda: _global_write('float'), '_m_globals.g = VAL;')
    # The stage-4 bridge: a Type-form float takes the same arm (the old
    # membership test answers False for a `Type`).
    check("_cpp_global_assign_lines(Type(F64)) stores directly",
          lambda: _global_write(gir_types.F64), '_m_globals.g = VAL;')
    # A non-float field keeps the laundering leg. An `is_numeric` (or
    # `is_word_value`) swap would drop it for the word, and the pointer
    # and bool cases would likewise lose their conversion.
    for _ct in ('int64_t', 'int', 'char *', '_Bool', 'MojoList *'):
        check("_cpp_global_assign_lines(%r) goes through intptr_t" % _ct,
              lambda t=_ct: _global_write(t),
              '_m_globals.g = (%s)(intptr_t)(VAL);' % _ct)

    # emit_methods._lower_variadic_consume_elements(gen, node):
    # `recv^.consume_elements(handler)` on a `MojoList *` receiver,
    # lowered as `for i in range(len(recv)): handler(i, recv[i])`. A
    # fake gen carries the closure registration the function looks the
    # handler up in, answers the receiver's quick type, and records
    # the runtime fetches, the coercions and the handler call, so
    # which fetch suffix / raw type each element spelling picks -- and
    # whether the arm is taken at all -- is observable without a
    # compile. The result snapshot is
    # (return, rt_calls, coercions, void_calls).
    class _ConsumeCI:
        lifted_name = 'lifted_handler'

    class _ConsumeGen:
        def __init__(self, recv_type, elt_t, env=False, registered=True):
            self._recv_type = recv_type
            self._closure_envs = {'handler': 'env_var'} if env else {}
            self._all_closures = (
                {'sess': {'handler': _ConsumeCI()}} if registered
                else {'sess': {}})
            self.current_func_name = 'sess'
            self.func_param_types = {
                'lifted_handler': (['env_t', 'int64_t', elt_t] if env
                                   else ['int64_t', elt_t])}
            self.rt_calls = []
            self.coercions = []
            self.void_calls = []

        def _quick_type(self, _obj):
            return self._recv_type

        def lower_expr(self, _node):
            return self._recv_type, 'recv_val'

        def _ensure_local(self, _t, v):
            return v

        def _rt_call(self, t, fn, args):
            self.rt_calls.append((t, fn, tuple(args)))
            return '%s(%s)' % (fn, ','.join(args))

        def _new_val(self, _t, v):
            return v

        def _new_temp(self, _t):
            return 'elt_tmp'

        def _new_bb(self):
            return 'bb'

        def _loop_head(self, *_a):
            pass

        def _loop_tail(self, *_a):
            pass

        def _safe_coerce_emit(self, src_t, dst_t, raw, elt):
            self.coercions.append((src_t, dst_t, raw, elt))

        def _void_call(self, fn, pairs):
            self.void_calls.append((fn, tuple(pairs)))

    def _consume_result(recv_type, elt_t, env=False, registered=True):
        gen = _ConsumeGen(recv_type, elt_t, env, registered)
        node = fc.CallExpr(
            func=fc.MemberExpr(obj=fc.IdentExpr(name='recv'),
                               member='consume_elements'),
            args=[fc.IdentExpr(name='handler')], kwargs=[])
        ret = _lower_variadic_consume_elements(gen, node)
        return ret, gen.rt_calls, gen.coercions, gen.void_calls

    _ZERO = ('int64_t', '(int64_t)0')
    _LEN_CALL = ('int64_t', 'mojo_list_len', ('recv_val',))
    # A `double` element: the double fetch, no coercion, and the
    # handler receives the fetched text. (An `int`-word arm here reads
    # the slot bits through `mojo_list_get_int`.)
    check("consume_elements('MojoList *', 'double') fetches double",
          lambda: _consume_result('MojoList *', 'double'),
          (_ZERO,
           [_LEN_CALL, ('double', 'mojo_list_get_double',
                        ('recv_val', '(int64_t)0'))],
           [],
           [('lifted_handler',
             (('int64_t', '(int64_t)0'),
              ('double', 'mojo_list_get_double(recv_val,(int64_t)0)')))]))
    # The stage-4 bridge: a Type-form `MojoList *` receiver takes the
    # same arm. The pre-fix `_as_str(...) != 'MojoList *'` answers True
    # for a `Type` (`_as_str` is the identity, and a Type is not the
    # string), so this case declines (None, no calls) on the pre-fix
    # code -- it is the assertion that fails without the branch's fix.
    check("consume_elements(Type('MojoList *'), 'double') fetches double",
          lambda: _consume_result(gir_types.type_named('MojoList *'),
                                  'double'),
          (_ZERO,
           [_LEN_CALL, ('double', 'mojo_list_get_double',
                        ('recv_val', '(int64_t)0'))],
           [],
           [('lifted_handler',
             (('int64_t', '(int64_t)0'),
              ('double', 'mojo_list_get_double(recv_val,(int64_t)0)')))]))
    # A `float` element rides the double fetch (`list_suffix` maps
    # every float spelling onto the double slot) and coerces down.
    # (Testing the declared element type against 'double' instead of
    # the suffix would fetch it as an int word.)
    check("consume_elements('MojoList *', 'float') fetches double, coerces",
          lambda: _consume_result('MojoList *', 'float'),
          (_ZERO,
           [_LEN_CALL, ('double', 'mojo_list_get_double',
                        ('recv_val', '(int64_t)0'))],
           [('double', 'float',
             'mojo_list_get_double(recv_val,(int64_t)0)', 'elt_tmp')],
           [('lifted_handler',
             (('int64_t', '(int64_t)0'), ('float', 'elt_tmp')))]))
    # A `char *` element fetches through the str suffix as `char *`.
    check("consume_elements('MojoList *', 'char *') fetches str",
          lambda: _consume_result('MojoList *', 'char *'),
          (_ZERO,
           [_LEN_CALL, ('char *', 'mojo_list_get_str',
                        ('recv_val', '(int64_t)0'))],
           [],
           [('lifted_handler',
             (('int64_t', '(int64_t)0'),
              ('char *', 'mojo_list_get_str(recv_val,(int64_t)0)')))]))
    # Every other element fetches the int word as `int64_t` via the
    # lenient inlinable loop-internal twin (00775d970c: same semantics as
    # mojo_list_get_int, but the load stays in-TU so a loop-controlled
    # element read does not pay a registry-probing call per element);
    # a narrower declared element coerces from it.
    check("consume_elements('MojoList *', 'int64_t') fetches int",
          lambda: _consume_result('MojoList *', 'int64_t'),
          (_ZERO,
           [_LEN_CALL, ('int64_t', 'mojo_list_get_int_fast_lenient',
                        ('recv_val', '(int64_t)0'))],
           [],
           [('lifted_handler',
             (('int64_t', '(int64_t)0'),
              ('int64_t', 'mojo_list_get_int_fast_lenient(recv_val,(int64_t)0)')))]))
    check("consume_elements('MojoList *', 'int') fetches int, coerces",
          lambda: _consume_result('MojoList *', 'int'),
          (_ZERO,
           [_LEN_CALL, ('int64_t', 'mojo_list_get_int_fast_lenient',
                        ('recv_val', '(int64_t)0'))],
           [('int64_t', 'int',
             'mojo_list_get_int_fast_lenient(recv_val,(int64_t)0)', 'elt_tmp')],
           [('lifted_handler',
             (('int64_t', '(int64_t)0'), ('int', 'elt_tmp')))]))
    # A closure-captured handler shifts the element parameter one slot
    # and is passed the environment variable first; the fetch choice
    # is unchanged.
    check("consume_elements('MojoList *', 'double', env) passes env first",
          lambda: _consume_result('MojoList *', 'double', env=True),
          (_ZERO,
           [_LEN_CALL, ('double', 'mojo_list_get_double',
                        ('recv_val', '(int64_t)0'))],
           [],
           [('lifted_handler',
             (('env_t', 'env_var'), ('int64_t', '(int64_t)0'),
              ('double', 'mojo_list_get_double(recv_val,(int64_t)0)')))]))
    # Only an exact `MojoList *` receiver takes the arm. (An
    # `ends_in_star` / `is_pointer` swap at the receiver test would
    # take the `MojoDict *` and `char *` receivers into the loop; the
    # unspaced spelling declines in both.)
    for _rt in ('MojoDict *', 'char *', 'MojoList*', gir_types.type_named('MojoDict *')):
        check("consume_elements(%r, 'double') declines" % (_rt,),
              lambda t=_rt: _consume_result(t, 'double'),
              (None, [], [], []))
    # A missing receiver type declines without crashing the predicate.
    check("consume_elements(None, 'double') declines",
          lambda: _consume_result(None, 'double'), (None, [], [], []))
    # An unregistered handler declines even on a list receiver: the
    # caller then takes the old path unchanged.
    check("consume_elements('MojoList *', 'double', unregistered) declines",
          lambda: _consume_result('MojoList *', 'double',
                                  registered=False),
          (None, [], [], []))

    # emit_calls._lower_write_sequence_to: `write_sequence_to(writer,
    # element_fn)` lowers to the runtime's mojo_write_sequence_to only for
    # the erased writer word. A fake gen answers the writer's quick type,
    # lowers both args, and records the runtime call, so whether the arm
    # is taken -- and how the writer and the element fn travel -- is
    # observable without compiling anything.
    class _WriteSeqGen:
        def __init__(self, writer_ty):
            self.writer_ty = writer_ty
            self.imported_symbols = {
                'write_sequence_to': {'module': 'std.format._utils'}}
            self._local_top_level_func_names = ()
            self.var_types = {}
            self._global_var_types = {}
            self.calls = []

        def _quick_type(self, _node):
            return self.writer_ty

        def lower_expr(self, _node):
            return self.writer_ty, 'w'

        def _to_int64(self, _t, v):
            return v

        def _cast(self, _t, v):
            return '(%s)' % v

        def _new_val(self, _t, v):
            return v

        def _intern_string(self, s):
            return '"%s"' % s

        def _emit_call(self, ret, _name, fn, call_args):
            self.calls.append((ret, fn, tuple(call_args)))

    def _write_seq(writer_ty):
        gen = _WriteSeqGen(writer_ty)
        node = fc.CallExpr(func=fc.IdentExpr(name='write_sequence_to'),
                           args=[fc.IdentExpr(name='writer'),
                                 fc.IdentExpr(name='element_fn')],
                           kwargs=[])
        return _lower_write_sequence_to(gen, node), gen.calls

    _WS_CALL = ('void', 'mojo_write_sequence_to',
                (('int64_t', 'w'), ('void *', '(w)'),
                 ('char *', '"["'), ('char *', '"]"'), ('char *', '", "')))
    check("write_sequence_to(writer int64_t) takes the arm",
          lambda: _write_seq('int64_t'), (('void', ''), [_WS_CALL]))
    # The stage-4 bridge: a Type-form word writer takes the same arm. The
    # pre-fix `!= 'int64_t'` answers True for a `Type` (a Type is not the
    # string), so this declines on the pre-fix code -- it is the
    # assertion that fails without the branch's change.
    check("write_sequence_to(writer Type(int64_t)) takes the arm",
          lambda: _write_seq(gir_types.I64), (('void', ''), [_WS_CALL]))
    # Only the word takes the arm: an is_int_word swap at this site would
    # lower a 4-byte `int` writer through the word arm.
    check("write_sequence_to(writer int) declines",
          lambda: _write_seq('int'), (None, []))
    check("write_sequence_to(writer char *) declines",
          lambda: _write_seq('char *'), (None, []))
    # A missing writer type declines without crashing the predicate.
    check("write_sequence_to(writer None) declines",
          lambda: _write_seq(None), (None, []))

    # emit_infra._comptime_call_probe: an imported call folds at compile
    # time only when its source's declared return is not the eager C
    # string. Fake `comptime`/`elaborate` modules (installed in
    # sys.modules for the duration of one call, so the function's own
    # importlib.import_module finds them) answer a controlled sig ret and
    # a fixed evaluate(), so which ret spellings skip the evaluation --
    # and which take it -- is observable without the comptime machinery.
    import types as _pytypes

    def _probe_with_sig(sig):
        _saved_ct = sys.modules.get('comptime')
        _saved_el = sys.modules.get('elaborate')
        _ct = _pytypes.ModuleType('comptime')
        _ct._comptime_sig_ret = lambda _src, _name: sig
        _ct.evaluate = lambda _src, _name, _args: 42
        _el = _pytypes.ModuleType('elaborate')
        _el.extract_fn_source = lambda _src, _name: 'def probe_fn_xyz(a): pass'
        sys.modules['comptime'] = _ct
        sys.modules['elaborate'] = _el

        class _ProbeGen:
            _imported_fn_sources = {'probe_fn_xyz': __file__}

        try:
            return _comptime_call_probe(_ProbeGen(), 'probe_fn_xyz', [1])
        finally:
            if _saved_ct is None:
                sys.modules.pop('comptime', None)
            else:
                sys.modules['comptime'] = _saved_ct
            if _saved_el is None:
                sys.modules.pop('elaborate', None)
            else:
                sys.modules['elaborate'] = _saved_el

    check("_comptime_call_probe(sig 'char *') skips evaluation",
          lambda: _probe_with_sig('char *'), [0, 0])
    # The stage-4 bridge: a Type-form cstr sig ret skips too. The pre-fix
    # `!= 'char *'` answers True for a `Type`, so this takes the
    # evaluation (and returns [1, 42]) on the pre-fix code -- it is the
    # assertion that fails without the branch's change.
    check("_comptime_call_probe(sig Type(char *)) skips evaluation",
          lambda: _probe_with_sig(gir_types.CHARP), [0, 0])
    check("_comptime_call_probe(sig 'int64_t') evaluates",
          lambda: _probe_with_sig('int64_t'), [1, 42])
    # Only the eager C string skips: a lazy MojoStr return still folds (an
    # is_str swap at this site would skip it and return [0, 0]).
    check("_comptime_call_probe(sig 'MojoStr *') evaluates",
          lambda: _probe_with_sig('MojoStr *'), [1, 42])
    check("_comptime_call_probe(sig None) evaluates",
          lambda: _probe_with_sig(None), [1, 42])
    # A name with no registered source path declines before any of this.
    class _NoSrcGen:
        _imported_fn_sources = {}
    check("_comptime_call_probe(no source) declines",
          lambda: _comptime_call_probe(_NoSrcGen(), 'probe_fn_xyz', [1]),
          [0, 0])

    # gimple_codegen.GimpleGen._func_return_type_for_call: the return
    # type a call site uses for `bare_name`. The stored answer being the
    # module_loader default (the int pair) or the inference's "no answer"
    # sentinels is what makes the defining module's source consulted
    # (797742323's conflicting-types fix); the pre-fix type tuple turned
    # the type-string ratchet red. A fake gen answers the stored return
    # and the source memo (`_imported_src_return_types`, consulted
    # before any parsing), so whether the probe runs -- and which answer
    # wins -- is observable without compiling anything. Full reasoning in
    # the module docstring's pin paragraph.
    class _RetProbeGen:
        def __init__(self, stored, src_ret='MojoList *', imported=True,
                     local=False, missing=False):
            self.func_return_types = {} if missing else {'f': stored}
            self.imported_symbols = (
                {'f': {'module': 'm'}} if imported else {})
            self._local_top_level_func_names = ('f',) if local else ()
            # `_func_qualifier`'s tier 1 reads these for a locally defined
            # name (the fake's own module); the other tiers find nothing.
            self.module_name = 'm_cur'
            self._inline_module_qualifiers = {}
            # The memo the source probe consults before it parses any
            # source: the definer's inferred return, or None for "no
            # answer" (an annotated definer, or none found).
            self._imported_src_return_types = {'m::f': src_ret}

    def _ret_probe(stored, **kw):
        return gimple_codegen.GimpleGen._func_return_type_for_call(
            _RetProbeGen(stored, **kw), 'f')

    # The default / no-answer stored answers consult the definer's source:
    # the word, the 4-byte int (the pair is_int_word answers), the
    # inference's "no answer" sentinels, and a missing entry (the
    # `func_return_types` default is the word itself).
    check("_ret_probe(stored 'int64_t') consults the source",
          lambda: _ret_probe('int64_t'), 'MojoList *')
    check("_ret_probe(stored 'int') consults the source",
          lambda: _ret_probe('int'), 'MojoList *')
    check("_ret_probe(stored 'unknown') consults the source",
          lambda: _ret_probe('unknown'), 'MojoList *')
    # `''` is the other spelling of the same fact (is_unsolved's
    # docstring: the two sentinels are one fact). The pre-fix tuple named
    # only 'unknown', so this case fails on the pre-fix code.
    check("_ret_probe(stored '') consults the source",
          lambda: _ret_probe(''), 'MojoList *')
    # The stage-4 bridge: a Type-form pair member consults too (the
    # pre-fix tuple answers False for a Type). These fail on the pre-fix
    # code.
    check("_ret_probe(stored Type(I64)) consults the source",
          lambda: _ret_probe(gir_types.I64), 'MojoList *')
    check("_ret_probe(stored Type(INT)) consults the source",
          lambda: _ret_probe(gir_types.INT), 'MojoList *')
    check("_ret_probe(missing entry) consults the source",
          lambda: _ret_probe('int64_t', missing=True), 'MojoList *')
    # A stored answer OUTSIDE the pair is a real inference, not the
    # default: the probe does not run and the stored type is returned as
    # is. (An `is_int` swap would probe these -- a width the tuple never
    # named -- and could override the real answer with the source's
    # re-inference.)
    check("_ret_probe(stored 'uint64_t') keeps the stored answer",
          lambda: _ret_probe('uint64_t'), 'uint64_t')
    check("_ret_probe(stored 'int32_t') keeps the stored answer",
          lambda: _ret_probe('int32_t'), 'int32_t')
    check("_ret_probe(stored Type(U64)) keeps the stored answer",
          lambda: _ret_probe(gir_types.U64), gir_types.U64)
    # A pointer or float return is a real answer too.
    check("_ret_probe(stored 'char *') keeps the stored answer",
          lambda: _ret_probe('char *'), 'char *')
    check("_ret_probe(stored 'double') keeps the stored answer",
          lambda: _ret_probe('double'), 'double')
    # The guards around the probe: only an imported name this module does
    # not define consults the source, and a source with no answer leaves
    # the stored default.
    check("_ret_probe(not imported) keeps the stored answer",
          lambda: _ret_probe('int64_t', imported=False), 'int64_t')
    check("_ret_probe(local top-level name) keeps the stored answer",
          lambda: _ret_probe('int64_t', local=True), 'int64_t')
    check("_ret_probe(source has no answer) keeps the stored answer",
          lambda: _ret_probe('int64_t', src_ret=None), 'int64_t')

    for b in bad:
        print('  FAIL  ' + b)
    print('passed: %d failure(s)' % len(bad))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())

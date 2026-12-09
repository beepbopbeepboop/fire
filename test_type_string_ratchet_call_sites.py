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

Run: `python3 test_type_string_ratchet_call_sites.py` (imports only,
no compile).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import mojo.ir.types as gir_types
from mojo.backend_gimple.emit_calls import _unknown_or_fits
from mojo.backend_gimple.emit_infra import _mg_arm_guard, _stringify_value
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

    for b in bad:
        print('  FAIL  ' + b)
    print('passed: %d failure(s)' % len(bad))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())

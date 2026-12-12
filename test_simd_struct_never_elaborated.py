#!/usr/bin/env python3
"""Regression: the scalar-erased `SIMD`/`Scalar` builtins are never structs.

`SIMD[dtype, N]` / `Scalar[dtype]` are erased to ONE C scalar of the element
dtype by `types._mojo_type` (and by every constructor/method arm), so the
stdlib `SIMD` struct is never a real struct in this backend. Two routes used to
elaborate it anyway as an imported generic struct:

  * the constructor arm of `emit_calls._lower_call` asks
    `_elaborate_generic_struct_call` FIRST, so a `SIMD[.bfloat16, 2](...)`
    inside std/simd.mojo's own compile built the whole SIMD instance, whose
    `-> Self` returns resolve to `int64_t` (`__floor__`'s `__builtin_floor`
    into an `int64_t` temp: gcc "invalid conversion in gimple call");
  * the annotation materializer (`_materialize_generic_struct_mentions`) on a
    `SIMD[...]` field/return mention.

Every one of those instances fails gcc, so the module is recorded DEGRADED and
`build_stdlib_dylib` skips it (the `skip ../…/std/simd.mojo: elaboration: N
generic struct elaboration(s) failed` line whose gcc stderr carries the
`error:` lines that failed the casesgen build drivers). A full stdlib dylib
rebuild therefore broke; a warm-stamp build never reached it, which is the
intermittent shape the bug doc reports.

This test pins both halves:

  1. `_ensure_generic_struct` refuses the base WITHOUT consulting the
     elaborator (the elaborator is patched to raise, so a hit is a failure),
     and records no degradation;
  2. compiling std/simd.mojo itself in stdlib mode produces no degraded
     generic-struct elaboration.

FAILS before the fix (part 1 records `SIMD[.bfloat16, 2] …` as a degradation;
part 2 lists the two std/simd.mojo failures) and passes after it.

Run: `python3 test_simd_struct_never_elaborated.py`
"""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def _check_ensure_refuses() -> str | None:
    """`_ensure_generic_struct('SIMD', [...])` must decline, silently."""
    import elaborate
    import mojo.backend_gimple.emit_resolve as er

    calls = []
    orig = elaborate.Elaborator.elaborate_generic_struct

    def boom(self, module_src, struct_name, type_args, nested=None):
        calls.append((struct_name, list(type_args)))
        raise AssertionError('elaborator consulted for %r' % (struct_name,))

    elaborate.Elaborator.elaborate_generic_struct = boom
    try:
        for base, args in (('SIMD', ['.bfloat16', '2']),
                           ('SIMD', ['.float32', '4']),
                           ('Scalar', ['.float32'])):
            gen = types.SimpleNamespace(
                _intu_struct_args={},
                _mojoc_structs={},
                _imported_generic_structs={base: '/nonexistent/simd.mojo'},
                _target_arch=None,
                _generic_struct_elaboration_failures=[],
                _link_objects=[],
            )
            got = er._ensure_generic_struct(gen, base, args)
            if got is not None:
                return (f'_ensure_generic_struct({base}, {args!r}) returned '
                        f'{got!r}, want None')
            if gen._generic_struct_elaboration_failures:
                return (f'_ensure_generic_struct({base}, {args!r}) recorded a '
                        f'degradation: '
                        f'{gen._generic_struct_elaboration_failures[0][:200]!r}')
    finally:
        elaborate.Elaborator.elaborate_generic_struct = orig
    if calls:
        return f'the elaborator was consulted: {calls!r}'
    return None


def _check_simd_module_compiles() -> str | None:
    """std/simd.mojo's own compile must have no failed elaboration."""
    import build_stdlib_dylib as bsd
    from module_loader import STDLIB_PATH, module_name_for_path

    if not STDLIB_PATH:
        return None            # no stdlib checkout beside this tree
    path = os.path.join(STDLIB_PATH, 'std', 'simd.mojo')
    if not os.path.isfile(path):
        return None
    with open(path) as f:
        src = f.read()
    bsd.compile_module_to_c(src, path, module_name_for_path(path),
                            linkable=False)
    degraded = bsd.last_degradations()
    if degraded:
        first = degraded[0].splitlines()[0] if degraded[0] else ''
        return (f'std/simd.mojo: {len(degraded)} degraded generic-struct '
                f'elaboration(s); first: {first[:300]}')
    return None


def main() -> int:
    for name, check in (('ensure_generic_struct refuses SIMD/Scalar',
                         _check_ensure_refuses),
                        ('std/simd.mojo compiles with no degraded elaboration',
                         _check_simd_module_compiles)):
        err = check()
        if err:
            print(f'FAIL  {name}: {err}')
            return 1
        print(f'PASS  {name}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

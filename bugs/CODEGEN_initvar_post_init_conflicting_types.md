# CODEGEN: a `__post_init__` with InitVar parameters emits two conflicting C signatures

**Area:** dataclass `__post_init__` / InitVar handling. Found 2026-12-24 while
landing the part2 float-class-attribute fix (unrelated to it); the defect is
pre-existing on master and outside that task.

Related: `bugs/hard/CODEGEN_dataclass_defaults_remainder.md` Status,
2026-12-22: "A `__post_init__` that takes `InitVar` parameters is still not
called (`funcs_shared.has_post_init` answers False for it): the constructor
does not pass an `InitVar` argument on." The symptom has EVOLVED since that
note: the build no longer silently skips the call — it now fails to compile,
because two emitters disagree about the method's signature.

## What was run

    python3 tools/memslot.py --gb 8 --label dc-rem-postinit -- \
        python3 test_codegen_dataclass_defaults_remainder.py \
        --case post_init_with_initvar

(master 7548e7968, and again after the part2 landing 5f84c788c — identical.)

The case (case 8 of `test_codegen_dataclass_defaults_remainder.py`) builds
one file:

    from dataclasses import dataclass, InitVar

    @dataclass
    class D:
        x: int
        scale: InitVar[int] = 2
        y: int = 0

        def __post_init__(self, scale):
            self.y = self.x * scale

    print(D(3).y)
    print(D(3, 4).y)
    print(D(3))
    print(D(3) == D(3, 2))
    print(D(3) == D(3, 9))
    print(D(3, scale=5).y)
    print(D(x=4, y=1).y)

## What was seen

`gcc -fgimple` rejects the generated C:

    xdefn_use.py:576:6: error: conflicting types for 'D___post_init__';
      have 'void(D *, int64_t)' {aka 'void(D *, long long int)'}
    xdefn_use.py:563:6: note: previous declaration of 'D___post_init__'
      with type 'void(D *)'
    xdefn_use.py:697:15: error: conflicting types for 'D___post_init__';
      have 'void(D *, int64_t)' {aka 'void(D *, long long int)'}
    xdefn_use.py:563:6: note: previous declaration of 'D___post_init__'
      with type 'void(D *)'

So one emitter declares/calls `D___post_init__` as `void(D *)` (self only,
the pre-InitVar shape) while another defines it as `void(D *, int64_t)`
(self + the InitVar parameter, read from the Python signature).

## What was expected

The build compiles and prints what CPython prints (the test compares against
CPython via `cpython_one`): `6`, `12`, then the repr/equality lines.

## Pointers (measured, not guessed)

- `mojo/backend_gimple/module_gen.py:10186-10192` — "Prototype and call for
  the dataclass `sn`'s `__post_init__(self)`": the `void(D *)`-shaped
  declaration/call site; it assumes the self-only signature and gates on
  `funcs_shared.has_post_init`.
- `mojo/middle/funcs_shared.py:2136` — `has_post_init`: the hard doc says it
  answers False for an InitVar-taking `__post_init__`; whatever it answers
  now, the two signature sources above still disagree.
- `mojo/backend_gimple/emit_calls.py:22158-22174` — the ctor-side call site
  that builds `_post_args` and calls `_call_own_method(..., '__post_init__',
  _post_args)`; this is where InitVar arguments would have to be passed.

## Exact next step

Make ONE signature authority for `__post_init__`: read the method's real
Python parameter list (minus `self`) — InitVar parameters included — and use
it for (a) the prototype/call site at module_gen.py:10186, (b) the method
definition emitter, and (c) the ctor-side argument list at
emit_calls.py:22158, so the constructor passes each InitVar value (default
when the caller omitted it) in declaration order. Keep the no-InitVar shape
(`void(D *)`) working unchanged: the plain `__post_init__(self)` case is green
today (hard doc Status, `post_init` row of `test_codegen_dataclass_defaults.py`).

Pinning test: the case above —
`python3 tools/memslot.py --gb 8 --label dc-rem-postinit -- python3
test_codegen_dataclass_defaults_remainder.py --case post_init_with_initvar`
(FAILs on master 7548e7968 with the gcc errors above; it must PASS and match
CPython after). Re-run `test_codegen_dataclass_defaults.py` (the `post_init`
row) to keep the plain case green.

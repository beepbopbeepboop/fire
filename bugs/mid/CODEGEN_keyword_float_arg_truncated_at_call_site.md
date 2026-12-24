# CODEGEN: a float passed by KEYWORD is never typed or boxed — the call site plain-casts it

Found 2026-12-23 while fixing the generator-construction call-site-evidence
bug (that fix landed on this branch; the observation walk's GENERATOR
resolution is in it). This is a different gap in the SAME walk: the
per-argument walk records keyword arguments' container/elem/dict-value/
kind observations but contributes NOTHING to `_scalar_obs`, so a float
passed by keyword never reaches the scalar contract. Measured on master
(reference GIMPLE backend, compile + run vs CPython on the same text;
plain functions — the gap is backend-wide, the generator twin below shows
the same values).

## Measured (plain `def g(a): print(a)`)

```python
def g(a):
    print(a)
g(a=1.5)
```
- CPython `1.5`; compiled `1`. (The positional twin `g(1.5)` prints `1.5`.)

```python
def g(a):
    print(a)
g(a=1.5)
g(2)
```
- CPython `1.5\n2`; compiled `1\n2`.

Generator twin (same body with `yield 0`, `it = g(a=1.5); next(it)` etc.):
`1\n2` — identical, because the walk below is shared.

## Why: the kwarg loop does not record `_scalar_obs`

The per-argument observation walk in `gen_module_impl`
(`mojo/backend_gimple/module_gen.py`, the `for caller_name, body in
_caller_bodies:` loop) has two halves per call:

- the POSITIONAL loop computes `st = _gmh_arg_scalar_type(...)`, applies the
  literal arms (Int/Bool/NoneLiteral -> `int64_t`, container literal ->
  `void *`), and records `st` into `_scalar_obs[callee][pname]` (the
  `if st:` block with the typed-local setdefault split);
- the KWARG loop (`for _kw in (getattr(call, 'kwargs', None) or []):`,
  right after the positional one) records `_gmh_record_param_elem`,
  `_gmh_record_param_dict_val`, `_record_param_container`,
  `_gmh_record_param_noncontainer` and `_note_arg_kind` — but never
  `_scalar_obs`.

So `g(a=1.5)` contributes no scalar observation:

- mixed shape (`g(a=1.5); g(2)`): `_int64_may_hold_float['g']` is never
  registered, `_box_float_call_args` boxes nothing at the call site, and
  the double is plain-cast into the `int64_t` slot (`(int64_t)1.5` -> 1);
- unanimous shape (`g(a=1.5)` alone): `_inferred_param_types['g']['a']`
  is never set to `double`, so the parameter keeps the `int64_t` default
  and the same truncation applies.

The positional path's two shapes both work (measured above), which is the
proof the gap is the kwarg half specifically.

## Next step

Mirror the positional loop's scalar recording in the kwarg loop: for each
kwarg whose name is in `pnames`, compute `st` exactly as the positional
loop does (`_gmh_arg_scalar_type(self, caller_name, _kw[1])` plus the
Int/Bool/NoneLiteral and container-literal arms), and record it into
`_scalar_obs[callee][pname]` with the same typed-local setdefault split the
positional `if st:` block uses (the chained form's intermediate results
have no static type on the self-hosted path — see that block's comment).
The parameter name is already resolved there (`for _ki in range(len(pnames)):
if pnames[_ki] == _kwn:`).

Then check the method-scalar walk (`_collect_method_scalar_obs`) for the
same gap on `obj.m(a=1.5)` — it is a separate loop with its own recording.

Verification: `g(a=1.5); g(2)` prints `1.5\n2` and `g(a=1.5)` alone prints
`1.5`, for a plain function AND a generator (`yield 0` body); the
`gimplegenerators` suite failure set stays the pre-existing one recorded in
`bugs/gate-gimplegenerators.md`.
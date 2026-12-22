# CODEGEN: a keyword argument to a bound-method VALUE call is dropped (positional-only helper)

Found while probing the callable-value call shapes during the GIR part2-part2
adaptation round (2026-12-12). PRE-EXISTING ON MASTER, measured there; not
caused by, and not part of, the static-`*`-spread work (the ordinary
spelling below has no spread at all).

## What was run

Reference GIMPLE backend (`test_gimple_runner.compile_mojo_to_gimple_exe` +
`gcc -fgimple` + run), vs CPython on the same text, on master
(07630bd1f) and on the part2-part2 branch:

```python
class A:
    def m(self, a, b=5):
        return a + b

def main():
    o = A()
    f = o.m
    print(f(1, b=9))
main()
```

- CPython: `10`, exit 0.
- master AND the branch: `4297624577` (a raw pointer), exit 0 — the keyword
  is not merely dropped, the call reads past the positional slots it passed.
- The DIRECT spelling `print(o.m(1, b=9))` prints `10` correctly, so the gap
  is the bound-method-VALUE path, not method calls in general.
- The spread spelling `f(*[1], b=9)` (a bound-method value called with a
  static spread AND a keyword) shows the same wrong output: after the
  part2-part2 adaptation expands the spread's positional part, the keyword
  still leaks.

## Root read

`_lower_bound_method_call_value` (`mojo/backend_gimple/emit_methods.py`)
widens `node.args` into the positional slots of `mojo_bound_method_call_N`
and never reads `node.kwargs` — the arity helper has no keyword channel.
The sibling paths do have one: the maybe-bound local path uses a
`mojo_maybe_bound_call_kw_N` twin, and the fnptr spread path packs keywords
into a `MojoDict *` (`mojo_kwargs_merge_word`) for `mojo_dyn_call`. There is
no `mojo_bound_method_call_kw_N` in `runtime/fire_runtime.h`.

## Exact next step

Decide between (a) a runtime `mojo_bound_method_call_kw_N` twin that takes
the packed kwargs dict and binds by name in the lifted-function dispatcher,
and (b) routing a kwargs call through the existing `mojo_dyn_call` packing
the fnptr spread path already uses. Then pin: the ordinary spelling above,
`f(*[1], b=9)` through a bound-method value, and a `**`-spread kwargs call
through a bound-method value (that last one is the GIR part-4 `**dict`
spread binder family's shape at a value callee — coordinate with that
worklist's lane before changing the `**` side). Measure the verdict per
shape against CPython; record it here.
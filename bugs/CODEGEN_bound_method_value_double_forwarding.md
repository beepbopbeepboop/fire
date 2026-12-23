# CODEGEN: a BOUND-METHOD value forwarded with a double argument is wrong on both sides

Found 2026-12-23 while fixing the float-function-called-through-a-value bug
(its doc is deleted with that fix; this is the residue that fix deliberately
did NOT land). Measured in the per-file build
(`test_codegen_imported_method_none_return.run_per_file`, compared with CPython):

```python
# helper.py
class B:
    def m(self, x):
        return x / 2
def apply(f, x):
    return f(x)
# main.py
from helper import B, apply
b = B()
print(apply(b.m, 3.0))       # CPython: 1.5
```

## Measured

Per file: `3.0` after the float-function-value fix (before it: `4308160160` —
also wrong, a different garbage). The LOCAL spelling of the same value is right
both before and after (`f = b.m; print(f(3.0))` prints `1.5`), and the DIRECT
call (`b.m(3.0)`) is right — only the FORWARDING call through a higher-order
parameter is wrong.

## Cause (traced, not yet fixed)

`m`'s C signature is `double helper_B_m(B * self, int64_t x)`: the unannotated
parameter that escapes as a value stays a word (`exact.open_params`), `/` keeps
the return a raw `double`. The free-function fix redirects `_funcptr_<sym>` for
such signatures to a word entry — but bound-method symbols are EXCLUDED from
that redirect (`_bound_method_fnptr_syms`, marked in `_lower_bound_method_value`):
their static feeds `mojo_bound_method_new`, whose dispatch supplies the receiver
itself, and the free-function wrapper has no receiver slot. So `bm->fn` stays
the raw method, and the forwarding call `f(x)` inside `apply` (x typed `double`
by the evidence) now takes the word family (the `double`-argument twin was
retired with the free-function fix):

1. ARGUMENT side: `mojo_fnptr_call_1` -> `mojo_bound_method_call_1` ->
   `bm->fn(bm->self, boxed)` hands the method's word parameter a double BOX,
   and the method BODY reads it with a bare `(double)` cast — the box's
   ADDRESS. The body-side may-be-box marking the free-function fix added
   (`gen_func` in emit_funcs.py, `_gen_lifted_closure_body` in emit_loops.py)
   does NOT cover struct-method bodies (`_gen_struct_method`), so `m`'s body
   still casts the word raw.
2. RETURN side: the raw method returns a `double` in xmm0 while
   `mojo_bound_method_call_1` reads the `int64_t` register — the same
   wrong-register read the free-function word entry exists to fix.

The LOCAL spelling works because `_lower_bound_method_call_value` (emit_methods)
still selects the `double`-return twin `mojo_bound_method_call_d1` for it —
word argument, double return, which matches the raw signature exactly. That is
the one bound-method path that is right, and it is why the fix above must not
simply redirect the symbol: the redirect would break the `_d`-twin path the
same way it broke `method_div_value` during the fix's development (measured:
`0.0`), unless the twin path moves to the word family in the same change.

## Next step

Give bound-method values the treatment the free functions got, as ONE change
(the three pieces disagree unless they land together):

1. METHOD BODY marking: the method-side twin of the `gen_func` mark — in
   `_gen_struct_method`, mark every word parameter may-be-box when the method's
   C return type is a `double` (same trigger, same `_word_mark_boxed` calls,
   bare + C spellings). `m`'s body then reads the box with `mojo_box_double`.
2. RECEIVER-FORM word entry for the method's value: `_word_entry` already
   builds it (`_float_method_sigs`, receiver slot first) for the getattr arm —
   the bound-method `_funcptr_<sym>` static must point at the same wrapper.
   The importer records `_float_method_sigs` too (per-file gate), so the
   wrapper is emittable there; the `_bound_method_fnptr_syms` exclusion then
   narrows to "exclude only while (2) is not in place", i.e. it goes away.
3. `_lower_bound_method_call_value`'s family selection: the `double`-return
   twin (`mojo_bound_method_call_dN`) must stop being selected once `bm->fn`
   is the wrapper (the wrapper returns the boxed word — the twin would read
   xmm0 and print garbage again): route those calls through the word family
   like `_lower_fnptr_call_value` now does. Check the capturing-lambda factory
   shape (`def outer(): s = 9.5; return (lambda: s)` then `outer()()`, pinned
   by `gimple_nested_def_capturing_lambda_call_is_typed` in test_gimple_runner.py)
   in the same pass — its value goes through `_mojo_fnaddr_` +
   `mojo_bound_method_new`, so piece (3) touches it too.

Quick test: the per-file fixture above (want `1.5`), plus the local spelling
(`f = b.m; f(3.0)` — must stay `1.5`) and the factory pin. A whole-program
spelling (`class B` + `apply` in one file) should be added to
test_codegen_float_function_value.py or a new file next to it.

Not measured / open: whether a method whose parameter is an ANNOTATED float
(`def m(self, x: float)`) reaches the same shape — its parameter stays a raw
`double` (annotation pins it), so the argument side differs; check before
assuming piece (1)'s trigger covers it.
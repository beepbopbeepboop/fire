# A free function's boxed None result is UNBOXED at the bind: `print(v)` says `0`, `v is None` says False

The free-function channel for `_ret_boxed_word_funcs`
(`emit_calls._lnc_boxed_word_ret`) marks the call result
boxed+maybe_none+dyn so "is-None, print and arithmetic ask that kind rather
than the word bits" (its own docstring). But `mark_boxed` sets the BIND-side
flag, and a bind of a BIND-box word takes the unwrap path
(`mojo_box_word`) — which turns the None box into its bare 0 bits. The
struct-union variant of this was excluded (the
`_ret_struct_union` guard, see the docstring of
`test_gimple_runner.py::test_struct_union_with_a_none_arm_bound_locally_matches_cpython`,
which documents the exact `r = mojo_box_word (<call>)` emission), but a
pure boxed-word function still unwraps:

    D = {}
    D['a'] = None
    def stored(k):
        return D.get(k)

    v = stored('a')
    print(v)
    print(v is None)

Measured 2026-12-27 (post-fix tree), module-level bind: compiled
`0 / False`, CPython `None / True`. Local bind inside a function
(`def main(): v = stored('a') ...`): compiled `0 / True`, CPython `None /
True` — the print is wrong in both, `is None` only at module level (the
local's compare takes an arm the module-global's does not; the exact split
is unmeasured). A HIT (`D['a'] = 5`) prints `5` correctly — the unwrap is
identity for a non-box, so only the None arm (and any box arm) is hit.
Instrumented: `stored` IS in `_ret_boxed_word_funcs` post-emission.

The same unwrap conflates every box kind at the bind, not just None: a
function returning a boxed str/container result would hand the bind its raw
box pointer spelled as digits — the failure mode the struct-union guard was
added for.

## Next step

Make the bind of a `_ret_boxed_word_funcs` result KEEP the word (the
channel's own stated intent): either stop setting the BIND-box flag for
these results (mark the kind without `FLAG_BIND_BOX`, the way `carry`
already splits the two halves), or make the bind's unwrap path re-box what
it unwrapped. Verify against the shapes the triple was built for
(params/35 `first_of(lookup("b")) is None`, the repr/arithmetic/list-store
consumers named in `_lnc_boxed_word_ret`'s docstring) and against the
struct-union guard's test, which must stay green.

Quick test: the repro above (print + `is None`, module-level and local
binds) compared with CPython on the same text.
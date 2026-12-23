# CODEGEN method call: keyword-bearing calls are not judged against the callee shape

Found 2026-12-22 (round 18 of the GIR worklist, on branch
`work/bug-mid-gir-selfhost-worklist-part2-part`) while extending the constructor's
keyword judgement. Re-measured on master 2026-12-22 (this doc was carried over
from that branch, whose emit_calls rewrite was not landed).

The constructor and free-function paths now judge a keyword-bearing call's
binding errors statically (`_cpython_call_binding_message`, `emit_calls.py`).
A DIRECT METHOD CALL (`A().m(...)`) still has no static judgement of its
keywords. Measured on master, reference GIMPLE backend (compile + run vs
CPython on the same text; callee `def m(self, a, b)` on `class A`):

| shape | CPython (uncaught) | this compiler on master | verdict |
|---|---|---|---|
| M1 `A().m(1, 2, b=3)` | `A.m() got multiple values for argument 'b'` | exit 0, prints `1 2` — the keyword is DROPPED and the call binds | silent wrong answer (measured) |
| M2 `A().m(1, z=2)` | `A.m() got an unexpected keyword argument 'z'` | not re-measured on master; raised "missing required" text on the pre-fix tree | unverified on master |
| M3 `A().m(a=1)` | `A.m() missing 1 required positional argument: 'b'` | not re-measured on master; pre-fix tree named both `a` and `b` missing | unverified on master |

Controls that bind correctly (pin that a fix keeps them): `A().m(1, b=2)` and
`A().m(a=1, b=2)` both print `1 2`.

M1 is the serious shape: it raises nothing. The method path has no arm for a
keyword that duplicates a positional slot, so the call binds and the keyword
value is lost.

## Root read (code path)

`_lower_struct_method_call` (`mojo/backend_gimple/emit_methods.py`):

1. A keyword-bearing call engages `_resolve_overload` (`mojo/middle/calls_shared.py`),
   which counts `call_arity = len(args) + len(kwargs)` and declines a candidate
   whose shape the call does not fit.
2. With no candidate resolved, the call falls to the plain-positional branch,
   which reads only `node.args` and ignores `node.kwargs` (see the comment
   near the plain-positional fallback that describes the same drop).

## Next step

Add the single-candidate static judgement to `_lower_struct_method_call`,
mirroring the constructor gate (`_lower_struct_constructor`, the `_ar_*`
block in `emit_calls.py`): build the facts from the sole registered candidate
(parameter names, the receiver excluded, `has_dflt`, `has_kwargs`), `given`
from the call's keyword names (same-module `str` view, `_ggc_as_str`), a
`**`-node scan of `node.args` for the dstar flag, then call
`_cpython_call_binding_message(gen, 'A.m', names, kwonly, has_star, has_kwargs,
has_dflt, judge_required, node.args, node.kwargs, 1)` — `self_slots=1` gives
CPython's count that includes the receiver — and emit its text through the
method path's raise. Run it BEFORE the `_resolve_overload` fallback, and keep
`_resolve_overload` for genuine overload choice. Do not copy the arms into a
second function.

The "multiple values" arm that the constructor and free-function paths now
share (added on master for `f(1, 2, b=3)`) applies to methods unchanged.

## Tests that prove it

Extend `test_ctor_method_arity_binding.py` (the file that pins the constructor
and free-function binding shapes): add M1 as a caught shape (fails before:
stdout `1 2` vs CPython's `caught`), M2/M3 as uncaught-message pins (compared
to CPython's text as the existing pins are), and the two binding controls
above.

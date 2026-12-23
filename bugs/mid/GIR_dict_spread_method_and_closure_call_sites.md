# GIR `**dict` spread on METHOD and CLOSURE call sites: the mapping lands in a positional slot

Split out of the free-function decline-path worklist (its `bugs/` doc was
deleted on master 2026-12-22 when that doc's acceptance tests passed — the
free-function decline path itself is landed: d50b295e2's `_decline_spread_dict_pair`
rewrite plus the 2026-12-22 keyword-only round). That split said it measured
only the free-function path; this is the measurement it named as still open,
taken 2026-12-12 on the then-tree. This doc was carried across a master rebase
on 2026-12-22 (rescue of the dead branch's work) and re-measured there — see
the dated addendum below: the METHOD half and two of the three CLOSURE shapes
have since been fixed by other work; ONE shape remains open.

The free-function call path has two `**` owners: the by-name binder
`_try_lower_call_with_dict_spreads` and, when that binder declines (a
non-literal `*` spread), `_expand_sole_spread_into_fixed_slots`. A method call
and a closure call each build their argument list in a *different* function and
neither reached either owner for every shape, so the `**` operand's lowered
`MojoDict *` pair became an ordinary POSITIONAL argument.

## Measured (2026-12-12, `python3 fire.py build` + run vs `python3`)

`fire.py run` (the interpreter) is correct on every program below; only the
compiled path differs.

```
struct C:
    def m(self, a=0, b=0, c=0):
        return a + b + c
c = C()
args = [1]
print(c.m(*args, **{"b": 2, "c": 3}))
```
CPython `6`; compiled printed a heap number (`1061424820336`).

```
struct C:
    def m(self, a=0, b=0, c=0):
        return str(a) + "|" + str(b) + "|" + str(c)
c = C()
args = [1]
print(c.m(*args, **{"c": 3}))
```
CPython `1|0|3`; compiled `[1]|514234984448|0` — the `*args` list itself in
`a`, the dict in `b`.

```
struct C:
    def m(self, a, **kw):
        return str(a) + "|" + str(len(kw))
c = C()
args = [1]
print(c.m(*args, **{"b": 2, "c": 3}))
```
CPython `1|2`; compiled `[1]|2`.

```
def outer():
    def inner(a=0, b=0, c=0):
        return a + b + c
    return inner(**{"a": 1, "b": 2, "c": 3})

print(outer())
```
CPython `6`; compiled printed a heap number (`518098626560`). The same closure
with `inner(*[1], **{"b": 2, "c": 3})` and with `inner(*args, **d)` also
diverges; `**` alone is enough, so this is not only the non-literal-`*` decline.

What already worked, so the change was narrow:

- `c.m(**d)` alone binds by name (`_lsmc_dict_spread_pairs`, the method arm of
  the binder; pinned by `test_dict_spread_method_call.py`).
- `c.m(*[1], **{"b": 2, "c": 3})` (LITERAL `*`) binds too: the binder expands
  a literal `*` and then binds by name.
- `m(*args, **d)` with a NON-literal `*` was the one method shape measured
  broken: the binder declines there and the method path had no decline twin.

## Re-measured on master (2026-12-22, master 28659b87a; same probes)

| shape | 2026-12-12 | 2026-12-22 on master |
|---|---|---|
| method `c.m(*args, **{"b": 2, "c": 3})` (sum) | heap number | `6` — FIXED |
| method `c.m(*args, **{"c": 3})` (strings) | `[1]<heap>|0` | `1\|0\|3` — FIXED |
| method `c.m(*args, **{"b": 2, "c": 3})` into `(a, **kw)` | `[1]\|2` | `1\|2` — FIXED |
| closure `inner(**{"a": 1, "b": 2, "c": 3})` | heap number | `6` — FIXED |
| closure `inner(*[1], **{"b": 2, "c": 3})` (literal `*`) | diverged | `6` — FIXED |
| closure `inner(*args, **d)` (NON-literal `*`) | diverged | **`4322257297` vs CPython `6` — OPEN** |

The method half and the closure `**`-only / literal-`*` shapes were fixed by
work that landed after this doc was written: the method spread dispatch fixes
(a20n433, merged f64d0b1be 2026-12-15) and the nested-closure spread binding
(a20n236, 5d2ca3206/61818e598, 2026-12-13/14 — `_try_lower_closure_spread`
hands the free-function binder the lifted closure's env-stripped slots, wired
into both `_lower_closure_call` and `_lower_outer_closure_call`). The a20n236
commit says the quiet part out loud: "top-level *xs+kwarg remains its own
gap" — that gap is the one open shape below.

## Where the pair is lost (the OPEN shape only)

Closure, non-literal `*` + `**` (`_lower_closure_call` /
`_lower_outer_closure_call`, `mojo/backend_gimple/emit_calls.py`): the call
site tries `_try_lower_closure_spread` (the binder over the lifted closure's
slots) when the call has a `**` spread; the binder DECLINES a non-literal `*`
(the positional count is a run-time value), and the fall-through has no
expander twin: `_try_expand_closure_star_args` covers the `*`-only shapes, then
`node.args` is lowered one-for-one, `_bind_closure_kwargs` binds explicit
`name=value` kwargs only, and `_pack_closure_star_slots` deliberately returns
the list unchanged for ANY spread. The `UnaryOp('**')` node's dict pair is
therefore passed through as an ordinary positional argument — the compiled
`inner(*args, **d)` printed a heap word (`4322257297`) where CPython prints
`6`.

The METHOD arm no longer needs this: its decline dispatch is landed (the
re-measurement above). The free-function expander
(`_expand_sole_spread_into_fixed_slots`) already owns non-literal `*` + `**`
for a fixed-arity callee — including the keyword-only default and leftover
`**kwargs` semantics its 2026-12-22 round fixed — so the closure decline path
has an existing owner to call rather than a second implementation to write.

## Done when

New `test_gir_dict_spread_closure_decline_callsites.py` holds the open shape
(`inner(*args, **d)` with `d` and `args` locals — the probe above), the
literal-`*` control (`inner(*[1], **{"b": 2, "c": 3})`), the `**`-only control
(`inner(**{"a": 1, "b": 2, "c": 3})`), and the sibling-closure spelling
(`_lower_outer_closure_call`'s path, a call from inside another closure), and
runs them through `fire.py run`, `python3` (these programs are valid Python)
and the compiled path; every compiled output must equal CPython's.

## Exact next step

1. **Closure decline.** Where `_lower_closure_call` /
   `_lower_outer_closure_call` fall through after `_try_lower_closure_spread`
   returns None (and `_try_expand_closure_star_args` did not take the shape),
   detect `_call_has_double_star_spread(node)` and hand the shape to
   `_expand_sole_spread_into_fixed_slots` with the closure's env-stripped
   slots — the same layout `_try_lower_closure_spread` already computes
   (`_closure_call_layout`: user slots, names, `kwslot`, `star_slot`,
   kwonly), so the facts are extracted there rather than re-derived. The
   expander returns the completed pairs; the env pointer stays PREPENDED
   after it, which is the contract both call sites already follow for the
   binder's output.
2. The expander's decline read is the free-function one
   (`_decline_spread_dict_pair` + the by-name fill with the keyword-only
   default and leftover rules); do NOT copy it into the closure path —
   a second argument-binding implementation is the bug this codebase keeps
   re-fixing.
3. Verify against the three controls in the Done-when test plus
   `test_dict_spread_nested_closure.py` (the a20n236 pin) staying green.

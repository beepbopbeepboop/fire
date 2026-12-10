# CODEGEN: a None literal in a direct `return` / tuple slot / list element is not boxed — the program prints `0` or an address where python prints `None`

Found 2026-12-09 while probing the GIR type solver's `void` freeze
(`bugs/GIR_type_solver.md`, Status 2026-12-09). Not a solver bug: it reproduces
with NO import cycle, on the reference path (`fire.py build`, python3-interpreted
codegen), with the solver making no decision at all (ledger `early=0
conflict=0`). It dominates the output of any probe whose function returns None.

## What was run

```python
def f():
    return None
def g():
    x = None
    return x
print(f())
print(g())
```

`python3 main.py` prints `None` / `None`. `fire.py build` + run prints **`0`** / `None`.

The generated C (`.tmp/noneprobe/out.c` shape):

```c
int64_t f (void)
{
  int64_t _t1;
  _t1 = 0LL;            /* the None literal became the integer zero */
  return _t1;
}

int64_t g (void)
{
  int64_t _t1;
  int64_t x;
  _t1 = mojo_box_none ();   /* the assignment path boxes correctly */
  x = _t1;
  return x;
}
```

`0` is the integer zero word (`mojo_word_is_none` reads the tag; a bare `0` is
"not None", and `print` renders it as `0`). The runtime's None word is
`mojo_box_none()` ("None in a tagged word: renders None (one shared box)",
`runtime/fire_runtime.h:1029`).

## Position sweep (same session, one program)

```python
def p(v):
    print(v)
p(None)              # -> None      OK: a call argument is boxed
x = [None][0]
print(x)             # -> 6123222440   WRONG: a raw ADDRESS (list literal element)
d = {"a": None}
print(d["a"])        # -> None      OK: a dict literal value is boxed
t = (1, None)[1]
print(t)             # -> 0         WRONG: a tuple literal slot is not boxed
print(None)          # -> None      OK
```

So the None literal is boxed in assignment, call arguments and dict-literal
values, but NOT in: a direct `return` expression (`0LL`), a tuple-literal slot
(`0`), a list-literal element (a raw address — the printed value differs per
build; it is not a None word). Unmeasured: `x is None` on those words (almost
certainly False), the self-host path (no bootstrap artifact on this lane),
`return`-of-a-call whose value is None (see
`bugs/hard/GIR_selfhost_compiled_output_diverges.md` for the self-host side of
None-as-call-argument, and the same program's compiled output printing `0`).

## What is expected

Every position that yields a value prints `None`, as CPython does, because the
None word is `mojo_box_none()` everywhere.

## Relation to the existing None-word family (do not duplicate)

- `boxed_capture_none_store` (`mojo/backend_gimple/emit_infra.py`, used from
  `emit_stmts.py`) boxes a literal None stored into a heap-boxed word cell —
  landed for the nonlocal-optional raise (`bugs/CODEGEN_globals_subscript_store_new_module_global.md`).
  The mechanism to reuse; the positions this doc names do not reach it.
- The deleted `CODEGEN_a_none_held_in_an_int64_local...` doc was the
  membership/needle shape (None in a set/dict needle read as int 0), fixed on
  master; its unlanded rescue branch
  `work/fix-rescue-codegen-a-none-held-in-an-int64-local-is-indistin` covers the
  set `discard`/`remove`/`&`/`-` needles — a different shape.
- `bugs/hard/GIR_selfhost_compiled_output_diverges.md` covers None as a CALL
  ARGUMENT where the reference boxes and the SELF-HOST build does not. This doc
  is the reference path's own gap, in return and container-literal positions.

## Exact next step

Find where a `ReturnStmt`'s value expression is lowered and where list/tuple
literal elements are emitted (`mojo/backend_gimple/emit_exprs.py` — grep
`NoneLiteral`; the assignment path that boxes is the model: find the condition
under which it emits `mojo_box_none()` and why the return/literal paths do not
meet it), route the None literal through the same boxing in those positions, and
pin with a runner test over the five shapes above plus an `is None` comparison on
each. Verify the four-line probe prints `None` on both engines, and re-run the
None-position sweep.

## Done when

The probe program prints `None`/`None`/`None`/`None`/`None` from the compiled
build on every position swept above, pinned by a committed test that fails at
this doc's HEAD.

## Status 2026-12-09 (reviewer pass on work/bug-codegen-none-literal-unboxed-positio — doc restored, NOT fixed)

The branch (`e98c1121a` + dangling-ref cleanup `17edbaec6`) adds
`_lower_NoneLiteral` (`mojo_box_none()`, tagged) routed from `lower_expr`
for `NoneLiteral`/`IdentExpr("None")`. Measured with `fire.py build`
(link mode) on the doc's verbatim probe, branch vs master:

| position | master | branch | CPython |
|---|---|---|---|
| `print(f())`, `f` returns `None` directly | `0` | `None` | `None` |
| `print(g())`, `g` assigns `x=None` then returns `x` | `0` | `0` | `None` |
| `p(None)` argument print | `None` | `None` | `None` |
| toplevel `x=[None][0]; print(x)` | address | `0` | `None` |
| `d={"a":None}; print(d["a"])` | `None` | `None` | `None` |
| toplevel `t=(1,None)[1]; print(t)` | `0` | address | `None` |
| `print(None)` | `None` | `None` | `None` |

So the branch fix is real but partial: it fixes the direct-`return`
position (and function-local list/tuple positions — a local-scope probe of
`[None][0]`/`(1,None)[1]`/`z=None` prints `None` and `is None` correctly on
the branch; on master the local tuple printed `0`). It does NOT meet this
doc's Done-when. Two distinct remainders, both measured in the link-mode C
(`gimple_codegen.compile_linked` output for the sweep program):

1. **Toplevel read resolution for none/boxed-typed names.** The store goes
   to the globals struct (`_root_globals.x = _t30;`) but the boxed print /
   `is None` consumers read a bare local (`mojo_repr_boxed (x);`,
   `mojo_word_is_none (x);`) — and the toplevel prologue declares an
   uninitialized `int64_t x;` beside the struct field. Reads therefore see
   garbage (address print, `is None` False). Int/str toplevel reads are
   global-consistent and work; the boxed-word consumer lowering resolves
   the operand through the local table instead. This, not element boxing
   (the branch C appends with `mojo_list_append_word (_t25, mojo_box_none())`
   correctly), is what keeps the toplevel list/tuple positions wrong.
2. **`g()` assign-then-return prints `0` on master too** (the doc's "OK"
   claim does not reproduce in link mode): `x = None` is lowered
   `_t2 = mojo_box_word (_t1)` — the shared none box unwrapped to the NULL
   word — returned as `0`, and the print consumer `mojo_cstr_or_int_str`
   spells it `0`. The value is the plain-word None; only a none/boxed-typed
   print consumer would spell it `None`.

Exact next step: fix the operand resolution in the boxed print /
`mojo_word_is_none` consumer lowering so a toplevel name reads
`_root_globals.<name>` like its store (and check the same path for the
assign-return print consumer), then pin the doc's verbatim probe plus an
`is None` per position with a committed test that fails at master
(`e98c1121a`'s parent). A reviewer test written for this pass
(`test_gimple_none_literal_unboxed_positions.py`, CPython-vs-binary over
return/assign/arg/list/dict/tuple with `is None` each) fails on the branch
exactly as the table above: binary `None/ret-is-none/0/assign-is-none/
None/arg-is-none/8278841120/list-not-none/None/dict-is-none/
8278838960/tuple-not-none/None` vs CPython all-`None`/`-is-none`. It was
not landed because it is red on the branch that deletes this doc.
## Status 2026-12-09 (round 2 — remainder 1 landed; doc stays open)

Landed (real behaviour change, the doc's remainder 1 for TOPLEVEL names):

- `mojo/backend_gimple/emit_stmts.py`: a module-level store (`_in_toplevel_gen`)
  into a module GLOBAL that keeps a box no longer declares a stray local of the
  same name. That local shadowed every later read (`_lower_IdentExpr` takes the
  `var_types` arm), while the store went to `_root_globals.<name>`: the cause of
  the uninitialised `int64_t x;` read by `mojo_repr_boxed (x)`.
- `gimple_codegen.py`: `_box_global_names` (per-module set of box-holding globals).
- `mojo/backend_gimple/emit_exprs.py` `_lie_global_window`: a read of a
  box-holding global is marked boxed+tagged, so `print` and `is None` see the box.
- `test_gimple_none_literal_unboxed_positions.py` (new): CPython-vs-binary over
  the return / argument / list / tuple / dict / `is None` positions, toplevel
  names renamed to `tx`/`t`/`d` so they do not shadow the function locals. It
  FAILS at the branch HEAD (`tx` prints a raw address `6122908528`, `g()` prints
  `0`) and PASSES with this change (`fire.py run` output == CPython).

NOT landed (still open — the doc's Done-when is NOT met, so the doc stays):

1. **Function bodies reading a toplevel box global.** `_box_global_names` is
   filled while `_toplevel` is lowered, and functions are lowered BEFORE it
   (in the C text `_toplevel` follows every function). So
   `def h(): print(gx); print(gx is None)` after a toplevel `gx = [None][0]`
   prints `None` then `False` (CPython `True`). Probe: `read_global_in_fn` in
   the round-2 development program. Next step: decide box-holding module
   globals in the PRE-PASS, next to `_none_init_globals` /
   `_gmp_reconcile_reassigned_globals` (`mojo/backend_gimple/module_gen.py`),
   so the set is complete before any body is lowered. The toplevel store then
   only has to agree with it.
2. **A function-local name that shares a toplevel global's name.** With a
   toplevel `x = [None][0]`, `def g(): x = None; return x` writes the GLOBAL
   (the BUG-2026-018 write routing in `_write_dest` / the AssignStmt global
   branch: a bare write to an own global with no `global` declaration goes to
   the struct) and unwraps the box (`_t2 = mojo_box_word (_t1)`), so
   `print(g())` prints `0`. Without a toplevel `x` it prints `None`. Next step:
   the store must keep the box when the destination is a box-holding global
   (depends on remainder 1's set), and the BUG-2026-018 routing must be
   re-checked against Python scoping for a name the function assigns — it is a
   Python-semantics deviation, not just a box issue.

Quick test: `python3 test_gimple_none_literal_unboxed_positions.py` (passes
now; the Done-when additionally needs remainders 1 and 2 in the same program).

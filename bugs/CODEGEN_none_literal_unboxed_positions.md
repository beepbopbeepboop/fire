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
  landed for the nonlocal-optional raise (commit `d1dc1b738`, found while
  fixing the `globals()` store bug whose doc is deleted with that fix).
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
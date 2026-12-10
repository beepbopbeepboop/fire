# `Self()` as a value in a local struct's method lowers to an undefined `{Struct}___new` at link

## What was run (2026-12-09, master a919d90d6, single-TU pin harness)

```mojo
struct P:
    var a: Int
    def __init__(out self):
        self.a = 0
    def __init__(out self, copy: Int):
        var t = Self()
        t.a = copy
        self = t

def main():
    var p = P(7)
    print(p.a)
```

Compiled with `build_stdlib_dylib.compile_module_to_c(src, ..., linkable=False)`
(the harness `test_generic_struct_local_linked_list.py` and the many
`-fgimple` test files use), wrapped with a `main`, and linked with
`gcc -fgimple -I runtime` + `runtime/fire_runtime.c`.

## What was seen

```
Undefined symbols for architecture arm64:
  "_P___new", referenced from:
      _selfassign_p_P___init___535378 in ccMtRyBk.o
ld: symbol(s) not found for architecture arm64
```

The explicit-type spelling of the SAME program (`var t = P()`) compiles,
links and runs (it printed `0` before the receiver-store fix of the same
round; `7` after). Only the `Self()` alias spelling produces the dangling
`P___new` reference.

## What was expected

`Self()` inside a method constructs the receiver's struct — real Mojo runs
the program and prints `7`. The generated `__init__` should not reference a
symbol nothing defines.

## Reading of the code (not yet instrumented)

`emit_calls._lower_self_ctor` (~10539) lowers `Self()` to a
`{sname}___new` call and records `gen._self_ctor_stubs[sname] = True`;
`module_gen` (~14479) emits those as DECL-ONLY stubs
(`int64_t P___new(...);`) — nothing in this tree ever DEFINES a
`{Struct}___new`. The inline construction path (alloc + the `__init__`
overload the real argument types select, boxed like the historical `___new`
result) fires only for `sname in gen._intu_structs` or the erased Span set
(the 2026-10-22 CopyCounter fix). A plain local struct spelled `Self()`
reaches neither, or reaches the inline path and falls through to the stub
call because `_resolve_overload` selected nothing — WHICH of the two happened
for `P` is not yet measured; both candidates are in the same `if`.

## Exact next step

1. Instrument `_lower_self_ctor` (or replicate the decision in a debug
   driver): for the repro above, print `sname`, `sname in gen._intu_structs`,
   `_struct_method_signatures.get(_sms_key(sname, '__init__'))` and the
   `_resolve_overload` result at the `Self()` site. That says whether the
   gap is membership or overload selection.
2. Fix the measured half:
   - membership: a struct DEFINED in this module is never going to get a
     `___new` definition from another unit, so the inline path's gate should
     be "this unit will not emit `{sname}___new`" (same-module structs),
     not just `_intu_structs`/Span;
   - overload selection: with no arguments the default `__init__` overload is
     the only candidate — if selection returns None for it, that is the bug
     to fix, and the fallthrough-to-stub comment ("the call site would fail
     the same resolution") is wrong for the zero-arg case.
3. Pin with the repro program above (compile+link+RUN, expect `7`), next to
   `test_self_assign_in_init.py` (the receiver-store fix of the same round
   pins the `self = t` half of this program; this doc owns the `Self()`
   spelling half).
4. Owed after any `_lower_self_ctor` change: the `stdlib-syntax` `U` count
   and `stdlib-dylib` skip count (the integrator's jobs), and a census of
   stdlib `Self()`-as-value sites (`std/collections` spells them heavily —
   the LinkedList end-to-end run, item 3 of the reflection doc, is blocked
   in the same family).

## Scope note

Measured in the single-TU harness only. A full `fire.py build` (link mode)
was NOT run (heavy; owed to the integrator). The decl-only stub is a
dangling link reference in ANY unit that links this one, so link mode is
expected to fail the same way unless it synthesizes `___new` definitions
somewhere this reading did not find — grep first.

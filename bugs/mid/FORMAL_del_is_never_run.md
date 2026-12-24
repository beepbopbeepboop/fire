# FORMAL: a struct's `__del__` is never run

On the formal path (`fire.py build --formal`) nothing calls `__del__`, in Mojo
or in Python code, on either architecture. The build says nothing and the
program exits 0 with the destructor's effects missing.

    struct D:
        var a: Int
        def __init__(out self, a: Int):
            self.a = a
        def __del__(deinit self):
            print(9)

    def main():
        var d = D(3)
        print(d.a)

prints `3`; Mojo prints `3` and `9`. The Python form (`class D` with
`def __del__(self): print("del")`) prints `3` where CPython prints `3` and
`del`.

Refusing a struct that declares `__del__` is not the answer: most of std's
owning types declare one, and a program whose destructor only frees memory is
right without it.

## What a fix needs

- Mojo ends a value after its last use, CPython when the last reference goes.
  The call has to be placed by a liveness pass over the function's holders
  (`_frame_receivers` in `formal/build.py` knows which names hold a frame) and
  skipped for a value that was moved (`^`), returned or stored.
- An imported struct's `__del__` can be left out of its library
  (`formal/uncompiled.py`). The implicit call must then be refused like any
  other use, and that would refuse programs that build today, so the lowering
  needs those destructors compiled first.
- Tests: the two programs above, an early `return`, a loop that rebinds the
  name, a moved value.

## Done when

`python3 test_formal_destructors.py` passes in full, both architectures, with
no `RefusalTests` case left asserting a refusal the fix has removed. That file's
`EndToEnd` cases are the ones landed so far; the refused shapes below are not
yet built end-to-end.

## Status

**2026-12-24 — partial fix landed.** `formal/destructors.py` places the implicit
`__del__()` call after a local's last use, for a Mojo (`.mojo`) source, when the
struct is defined in the module being built. The call is written as the same
statement the author would write (`d.__del__()`), so the one existing method-call
lowering handles it. It is wired into `formal/build.py`'s per-function loop right
after `match` lowering and before `with` lowering and the method-call rewrite.

Landed and verified (`test_formal_destructors.py`, arm64 and x86_64, expectations
checked against `tools/mojo run`): the program above prints `3` then `9`; a later
statement prints after the destructor (`3 9 7`, not `3 7 9`); an unused local is
destroyed straight after its declaration (`9 5`); a two-field (framed) struct's
destructor reads its fields. A two-local case ending at one `print` runs the destructors in reverse
declaration order, as Mojo does (`1 2`, `2`, `1`). Nine AST cases pin which
candidates are placed and which are refused, and why.

**Measured, and it changed the design.** Mojo ends a value at its last use, not
at the end of the statement, and which one depends on how the use is spelled:
`print(d.a)` keeps `d` alive through the call (`3` then `9`), but
`print(x.a + y.a)` and `print(q.get())` end the value before the call runs
(`1 2 3 4`, `6 60`). Statement-end placement is right for the first and wrong for
the second, so the pass refuses the second shape (`MID_STATEMENT_END`) instead of
placing it late.

**Still open (refused by `formal/destructors.py`, left silent, so these still
print what they print today):**

- a bare use of the local: a move (`d^`), an assignment into it, a closure
  capture, or a call argument (`BARE_USE`);
- a method that consumes its receiver, `owned`/`var`/`deinit` self
  (`CONSUMING_METHOD`);
- a last use inside a compound statement (`if`, `for`, `with`, …) or inside a
  temporary expression (`MID_STATEMENT_END`) — needs placement inside the block
  or mid-statement;
- a `return`, `raise`, or a `break`/`continue` leaving the block between the
  declaration and the call (`EARLY_EXIT`) — the destructor must run before the
  exit, not be skipped;
- a Python (`.py`) source — CPython keeps a local alive until its frame ends,
  which is a different rule (`enabled=False`);
- an IMPORTED struct's `__del__` (`formal/uncompiled.py` can leave it out of its
  library): deliberately not a candidate, so an import is not refused;
- several locals ending inside ONE temporary expression (`print(x.a + y.a)`)
  are in the `MID_STATEMENT_END` refusal; their order there is Mojo's, not ours.

**Not yet checked:** the stdlib compile (`compile_stdlib.py`, `build_stdlib_dylib.py`).
Standard-library owning types declare `__del__`, so a stdlib function with a
destructible local whose last use is a plain call argument will now get a
`__del__()` call it did not have before. Each of those is a change in behaviour,
and whether any stdlib module's destructor is safe to run at that point (for
example one that frees memory another value still reaches) is the question the
integrator's gate is for.

### 2026-12-24 — planning round: EARLY_EXIT needs path-sensitive liveness

This round landed no code. It measured the early-exit shape (the next item
listed above) and found that the obvious placement is wrong, so the round's
output is the design below. `formal/destructors.py` still refuses
`EARLY_EXIT`, and `test_formal_destructors.py` still passes 14/14 (arm64,
8.4 s under `memslot --gb 8`).

**Measurement** (`bash tools/mojo run`, file in the worktree's `.tmp/er/`;
`D.__del__` prints `9`):

```
def f(c: Bool):             # early.mojo
    var d = D(3)
    if c:
        print(1)
        return
    print(d.a)
    print(7)
f(True)  -> 9, 1        # d dies at its declaration: no use on the exit path
f(False) -> 3, 9, 7

def g(c: Bool):             # early2.mojo
    var d = D(3)
    if c:
        print(d.a)
        return
    print(d.a)
    print(7)
g(True)  -> 3, 9        # d dies after the last use ON THE EXIT PATH, before return

def h(c: Bool):
    var d = D(4)
    if c:
        print(1)
    print(d.a)
    print(8)
h(True)  -> 1, 4, 9, 8  # ordinary statement-end placement, after the join
h(False) -> 4, 9, 8
```

So Mojo's end-of-life point is per control-flow path, not per textual
position. Two consequences that rule out the simple fix ("insert
`d.__del__()` before each `return`/`raise`/`break`/`continue` in the range"):

- `f`: with no use of `d` on the exit path, the simple fix prints `1, 9`;
  Mojo prints `9, 1`. The call belongs at the start of the branch, before
  `print(1)`.
- `g`: the simple fix is right here (`3, 9`), but only because the exit path
  has a use. The rule has to be derived per path, not per exit.

**Decision needed:** none. The design below is what the measurements require;
the only judgement is how far to take it in one round.

**Design (next round):**

1. `formal/destructors.py`: add a liveness pass over the function body that
   answers, for a local `name` declared at `stmts[i]`, "is `name` read on some
   path from this point?" Use the existing `_mentions`/`_has_bare_use` as the
   per-statement gen/kill facts. Model `if`/`elif`/`else` as branches,
   `for`/`while` as loops (a use anywhere in the body keeps the value alive
   across the back edge), and `return`/`raise` as exits with no successor.
2. Where `name` becomes dead on an edge, place `name.__del__()` there:
   - after the last statement of a block when control falls through to the
     join (the current `_plan` placement, which becomes the special case where
     all paths agree);
   - at the START of a branch arm that does not read `name` (`f`'s `if c:` arm);
   - immediately after the last use, before a `return`/`raise`/`break`/`continue`
     that leaves the range, when the exit path reads `name` (`g`'s arm).
   Multiple calls landing at one point use the existing reverse-declaration
   order.
3. Keep the refusals that remain true: a bare use (`BARE_USE`), a consuming
   method, and a mid-statement last use stay refused. A `return` whose value
   expression reads `name` is refused as `EARLY_EXIT` until the value is
   evaluated before the call (Mojo's order there is not yet measured).
4. Remove the `EARLY_EXIT` refusal only for shapes the new pass covers, and
   pin each shape in `test_formal_destructors.py`:
   - `RefusalTests`: the `return` whose expression mentions `d` stays refused;
   - `RefusalTests`: `test_early_return_before_the_last_use_is_refused` changes
     to a placement test (the call at the start of the `if c:` arm, the
     `if c:` arm's `return` left as written);
   - `EndToEnd`: `early_return_no_use_on_exit_path` expects `9, 1, 3, 9, 7` for
     `f(True)`/`f(False)`-shaped code, and `early_return_use_on_exit_path`
     expects `3, 9` for `g(True)`, each built with `fire.py build --formal` for
     both backends and compared with the `tools/mojo run` output above.

**Not in this round's scope:** the other open items (bare uses, consuming
methods, mid-statement last uses, imported structs, `.py` sources, the stdlib
compile). The doc's "Done when" stays open until all of them are settled.

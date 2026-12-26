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
  declaration and the call (`EARLY_EXIT`) — **narrowed 2026-12-24**: the
  arm shapes (an exit inside an `if`/`elif`/`else` arm, a loop body, or a
  nested arm) are now PLACED by the liveness scan below; an unreachable
  mention after a top-level exit is no longer treated as a live use (the m10
  shape is placed at the last live use / declaration). **Narrowed
  2026-12-25**: a nested exit inside an arm that already has one is placed
  too (see the entry below). What is still refused is an exit inside a
  `with` body / `try` handler / `match` case / nested `def` (parts the pass
  cannot plumb a call into), a `return`/`raise` whose own value reads the
  name (including a top-level one), and a `break`/`continue` not inside a
  loop of its own;
 - a Python (`.py`) source — LANDED 2026-12-25: `formal/destructors.py`'s
   `insert_destructor_calls_python` places each candidate's `__del__()` at
   frame end (end of the function body, reverse declaration order), matching
   CPython's keep-alive-until-frame-ends rule. Verified on the simple case
   (`3` then `del`) and the trailing-statement case (`3`, `7`, `del`);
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

### 2026-12-24 — EARLY_EXIT arm shapes landed: the liveness scan

The design above is implemented in `formal/destructors.py`. A candidate whose
region (declaration..last use) holds an exit is no longer refused by it: a
path-sensitive scan (`_region_placements` → `_compound_placements` →
`_arm_placements`) places the call on the paths that leave through an exit.
Placement rules, each measured against `tools/mojo run` this round (files in
`.tmp/er2/`, `D.__del__` prints `9`):

- **an arm that leaves without reading the name** gets the call at its START
  (`f`: `9, 1` for the taken arm, `3, 9, 7` for the fall-through — the `9`
  precedes the arm's own `print(1)`);
- **an arm that reads and leaves** gets the call after the arm's last read,
  before the exit (`g`: `3, 9`); the read must be a simple statement whose
  end is exact, else `COMPOUND_LAST_USE` / `MID_STATEMENT_END` as before;
- **an exit after the last use is irrelevant** — the value still ends at its
  last use (`3, 9, 5, 1`: the call is after `print(d.a)`, the `if`/`return`
  come later);
- **nested arms recurse**: a falling-through arm whose nested arm leaves gets
  the call at the nested arm's start (`9` / `1, 3, 9, 7` / `3, 9, 7`);
- **loops**: an exiting arm inside a loop body is placed the same way (`9` /
  `1, 1, 3, 9, 7`), and a declaration inside the loop body is planned inside
  that body's own block, per iteration (`9` / `3, 9, 3, 9`). A `break` inside
  a loop is not an exit: the value lives on after the loop;
- **`raise` behaves like `return`**: measured with `def f(c: Bool) raises` —
  the destructor runs before the exception propagates (`9`, then the
  exception);
- **reverse declaration order holds across nesting levels**: a local declared
  in an arm and one declared before the `if`, dying at the same statement
  inside it, destroy arm-local first (`1 2` / `20` / `1`). Mechanically: the
  scan records its nested placements in a `pending` map keyed by the arm
  list's identity, and each arm's own `_block` merges its entry while it
  rebuilds — own (arm-local, declared later) calls first, incoming (outer,
  declared earlier) after, which IS reverse declaration order.

Still refused (left silent, as before): an exit directly in the declaring
block (m10 — the real compiler prints `9` there; where the value ends with an
unreachable tail is not a shape this pass places); the m4 shape (last use
inside the arm, none on the fall-through — the real compiler destroys at the
join there, `3, 9, 6` / `9, 7`; stays `COMPOUND_LAST_USE`); a nested exit
inside an arm that already has one; an exit inside a `with` body, `try`
handler, `match` case or nested `def`; a `return`/`raise` whose own value
reads the name; a stray `break`/`continue` outside a loop.

Tests: `python3 test_formal_destructors.py` — 28/28 (8 end-to-end through
`fire.py build --formal` on both backends, 20 AST), 9.5 s under
`memslot --gb 8`. The 10 new placement tests (3 end-to-end, 7 AST) were
checked to FAIL against the pre-fix module (every one an `EARLY_EXIT`
refusal) and pass after; the doc's two named end-to-end shapes are
`early_return_no_use_on_exit_path` (`9, 1, 3, 9, 7`) and
`early_return_use_on_exit_path` (`3, 9`). The five refusal assertions that
remain true (return-value, nested-exit-in-exiting-arm, top-level-return, move,
consuming) are pinned unchanged.

### 2026-12-24 — unreachable mentions after a top-level exit no longer extend the lifetime

The m10 shape named above (`var d = D(3); return; print(d.a)`, measured: the
real compiler prints `9`) was refused as `EARLY_EXIT` because the scan took the
`print(d.a)` after the `return` as the last use, then saw the `return` between
the declaration and that "use". The mention is unreachable dead code, not a live
use. `_plan` now stops the last-use scan at a top-level exit
(`return`/`raise`/`break`/`continue`), so an unreachable mention after it cannot
extend `k`; the exit's own value is still counted (so `return d.a` stays
refused). The destructor is therefore placed at the last LIVE use: at the
declaration when there is no live use (`9`), or after the live use before the
return (`3, 9`), leaving the unreachable tail alone. Two AST tests and two
end-to-end cases pin this (both backends); the old
`test_top_level_return_between_declaration_and_use_is_refused` became
`test_unreachable_mention_after_a_top_level_return_is_ignored`.

"Done when" stays open: the other items (bare uses, consuming methods,
mid-statement last uses, imported structs, `.py` sources, the stdlib compile)
plus the narrowed EARLY_EXIT remainders above.

### 2026-12-25 — nested exits inside an exiting arm: PLACED

The EARLY_EXIT remainder the entries above left open — "a nested exit inside
an arm that already has one" — is placed in `formal/destructors.py`'s arm
scan. Seven programs were measured against `tools/mojo run` this round
(`D.__del__` prints `9`); the shapes and the rule each placement follows:

```
def g(c: Bool, x: Bool):          def h(c: Bool, x: Bool):
    var d = D(3)                      var d = D(3)
    if c:                             if c:
        if x:                             if x:
            return                           return
        print(1)                         print(d.a)
        return                           return
    print(d.a)                       print(d.a)
    print(7)
g(T,T) -> 9    g(T,F) -> 9 1       h(T,T) -> 9    h(T,F) -> 3 9
g(F,F) -> 3 9 7                    h(F,F) -> 3 9
```

- **an arm that leaves through its own exit and never reads the name** gets
  the ONE call at its START: the value is dead at the arm's entry on every
  path inside it, so the nested exit arm needs no call of its own — a second
  call inside the nested arm would destroy twice (measured: the `9` precedes
  the arm's own `print(1)`, and the taken nested arm prints `9` and nothing
  else).
- **an arm that reads and then leaves, with a nested exit above the read**:
  the nested arm's path gets its own placement inside it (at the nested arm's
  start when it never reads), and the arm's own exit goes after the arm's
  last direct read (measured: `9` / `3 9` / `3 9`). Two nested exit arms
  compose the same way, each getting its start call (`9` / `9` / `3 9` /
  `3 9`).
- **the arm's last direct read inside a compound that exits from within**
  (`if x: print(d.a); return` then the arm's own `return`): the call goes
  after the compound — measured, the read destroys mid-compound (`3 9`) and
  the fall-through path that skipped the compound destroys after it (`9`),
  with the declaring block's later top-level use still placing after itself
  (`7 3 9`) — but only when every path through the compound that reads the
  name leaves it through an exit inside it (`_compound_reads_exit_inside`:
  an `if` with no `else`/`elif` whose arm holds a top-level `return`/`raise`).
  A compound whose fall-through path READS stays refused: measured, the real
  compiler destroys at the read, mid-compound (`if x: print(d.a); print(1)`
  prints `3 9 1`, and the no-read fall-through destroys at the join, `9 7`),
  which this pass cannot place — `COMPOUND_LAST_USE` stands for that shape,
  and with it the top-level refusal of a last use inside a compound (the
  "last use inside a compound statement" item, still open).
- An arm that leaves through an exit whose own value reads the name stays
  refused (`EARLY_EXIT`), as does everything else the entries above left
  open.

Tests: `python3 test_formal_destructors.py` — 40/40 (14 end-to-end through
`fire.py build --formal` on both backends, 26 AST), 14.5 s under
`memslot --gb 8`. The 8 new placement tests (4 end-to-end carrying the
measured outputs above, 4 AST) were checked to FAIL against the pre-fix
module — the end-to-end ones build and run with the destructor's effects
missing (`3 3` where `9 9 3 9 3 9` is expected: the original bug's silence),
the AST ones refuse — and pass after. Per the doc's "Done when",
`test_nested_exit_inside_an_exiting_arm_is_refused` became
`test_nested_exit_inside_an_exiting_arm_is_placed` (no RefusalTests case may
assert a refusal the fix has removed), and
`test_compound_read_that_falls_through_is_still_refused` pins the new
refusal boundary.

"Done when" stays open: bare uses, consuming methods, mid-statement last
uses, last uses inside compounds (the join-point and mid-compound shapes
measured above are part of it), imported structs, `.py` sources, the stdlib
compile, and the narrowed EARLY_EXIT remainders (exits in a `with` body /
`try` handler / `match` case / nested `def`, return-values that read the
name, stray `break`/`continue`).

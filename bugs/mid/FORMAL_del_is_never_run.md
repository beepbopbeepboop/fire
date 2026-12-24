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

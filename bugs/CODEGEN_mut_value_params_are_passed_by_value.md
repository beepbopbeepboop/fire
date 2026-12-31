# `mut` parameters of a value type are passed by value

A `mut` parameter whose C value is the thing itself (an `Int`, a `String`, a
list name being rebound) is a copy in the callee, so the caller never sees the
new value. Struct and container MUTATION (`c.n += 1`, `xs.append(..)`) does
reach the caller, because the value is a pointer.

## Status

PARTIALLY FIXED (2026-12-30). The four FREE-FUNCTION programs below -- the
shape this doc was measured on -- now propagate to the caller. Mechanism:
`mojo/middle/mut_params.py` (`assigned_mut_params` fact +
`lower_mut_value_param_returns`), wired into `gimple_codegen._run_pipeline`.
A `def f(mut p: T)` that rebinds ONE value parameter and returns nothing is
lowered to a value-returning function (`return p` appended, `T` as the return
type, the `mut` conv dropped), and each statement-position call with a single
local argument becomes `p = f(p)` -- the new value comes back through the
ordinary, ownership-aware call-result path. Pinned by
`test_mut_value_params.py`: red on master (caller printed `1` / `a` / `[1]` /
`""`), green after (`2` / `ay` / `[9]` / `x`, matching `tools/mojo run`).

The lowering is return-based, NOT the Plan's out-slot copy-out: the out slot
is read back by the caller OUTSIDE the ownership-aware assignment path, and a
`String`/`List` the callee rebinds to is a freshly-allocated heap object the
caller's cleanup stack does not own -- a plain `arg = slot` read-back
double-frees or leaks it. Routing the value through the RETURN uses the
ordinary call-result assignment, which already transfers ownership correctly.
A container-safe copy-out (for the non-void / multi-parameter shapes below)
has to solve that same ownership transfer.

STILL OPEN -- these keep the old by-value behavior, so the doc is kept:
  * METHODS: a `mut` value parameter on a struct method. The call site is
    `obj.m(x)` (a MemberExpr, not a bare name), method names collide across
    structs, and `self` complicates the parameter count; the lowering's pass 1
    walks only top-level FunctionDefs and pass 2 only rewrites bare-name calls.
  * IMPORTED MODULES: `from b import f; f(x)` -- the fact that `f` was lowered
    must cross the module boundary; the import signature spec does not carry
    it, and the lowering runs before imports are inlined.
  * More than one assigned `mut` value parameter, an explicit `return` anywhere
    in the body, or a non-void return type (the return value is taken, so it
    cannot also return the rebound parameter).
  * Call sites whose argument is not a bare local (field, subscript, rvalue),
    or the call is in value position.
  * INTERPRETER DIVERGENCE: `myinterpreter.py` still binds `mut` params by
    value (Python semantics) AND has no `String.write` at all
    (bugs/INTERP_string_write_unsupported.md), so `fire.py run` and
    `fire.py build` now DISAGREE on these programs -- compiled propagates,
    interpreter does not (and crashes on `put`). Interpreter-side copy-out is
    open here too.

Measured originally (2026-12-30, `fire.py build`, `.mojo` source); the
free-function column is now fixed:

    def inc(mut n: Int):           # caller printed 1, Mojo 2      -- now 2
        n += 1
    def add(mut s: String):        # caller printed "a", Mojo "ay" -- now "ay"
        s += "y"
    def reset(mut xs: List[Int]):  # caller printed [1], Mojo [9]  -- now [9]
        xs = [9]
    def put(mut w: String):        # caller printed "", Mojo "x"   -- now "x"
        w.write("x")

## Plan

Copy-out. A function or method with a `mut` parameter of one of these types
that is assigned in its body (`x = ..`, `x += ..`, `x.write(..)` on a
`String`) returns the new value through a per-signature out slot: the callee
stores the parameter before every return (and on the raise path), and the
caller, after a direct call whose argument is an lvalue (local, field,
subscript), reads the slot back into it. The "does this body assign its `mut`
parameter" fact belongs in `mojo/middle` next to the other parameter facts so
that free functions, methods, imported modules (the signature spec has to
carry it) and overloads agree; indirect calls through a function value keep
today's behaviour and need a diagnostic. Passing the address instead does not
work: `-fgimple` rejects an address-taken local that is later cast, which is
why closures box their `mut` captures.

Tests: the four programs above, each against real Mojo (`tools/mojo run`),
plus the same through a method and through an imported module.

## Done when

`test_mut_value_params.py` is green: the four programs above in free-function
form print what real Mojo prints (2 / ay / [9] / x) through `fire.py build`.
It is green as of the partial fix in Status (it was red on master).

The doc is deletable only when the SAME four shapes also propagate through a
METHOD (`obj.f(x)`) and an IMPORTED module (`from b import f; f(x)`), and
`fire.py run` (interpreter) agrees with `fire.py build` on them -- closing the
still-open list in Status and the engine divergence.

# `mut` parameters of a value type are passed by value

A `mut` parameter whose C value is the thing itself (an `Int`, a `String`, a
list name being rebound) is a copy in the callee, so the caller never sees the
new value. Struct and container MUTATION (`c.n += 1`, `xs.append(..)`) does
reach the caller, because the value is a pointer.

## Status

Open (measured 2026-12-30, `fire.py build`, `.mojo` source):

    def inc(mut n: Int):           # caller prints 1, Mojo 2
        n += 1
    def add(mut s: String):        # caller prints "a", Mojo "ay"
        s += "y"
    def reset(mut xs: List[Int]):  # caller prints [1], Mojo [9]
        xs = [9]
    def put(mut w: String):        # caller prints "", Mojo "x"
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

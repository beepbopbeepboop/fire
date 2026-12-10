# CODEGEN: `x in <set of frozen-dataclass values>` compares by identity, not by value

**Status: open. Found 2026-12-09 while chasing the compiled analyzer's
`check_escaping_calls` failure (the module-scope `globals()[k] = v` store work). Not the cause of that analyzer failure: the
analyzer's escaping-call raise was the captured-Optional None bug, fixed on this branch
(`test_nonlocal_optional_none.py`). This membership gap is real and separate.**

## What was run

    # .tmp/probe/inset.py (compiled with `python3 fire.py build -o insetbin inset.py`)
    from dataclasses import dataclass

    @dataclass(slots=True, frozen=True)
    class Token:
        filename: str
        kind: str
        text: str
        begin: tuple[int, int]
        end: tuple[int, int]

    a = Token("f", "IDENTIFIER", "foo", (1, 0), (1, 3))
    b = Token("f", "IDENTIFIER", "bar", (2, 0), (2, 3))
    c = Token("f", "IDENTIFIER", "foo", (3, 0), (3, 3))
    d = Token("f", "IDENTIFIER", "foo", (1, 0), (1, 3))   # equal to a, a different object
    calls = {a}
    hits = 0
    for t in [a, b, c, d]:
        if t in calls:
            hits += 1
    print(hits)
    print(b in calls, a in calls, c in calls, d in calls)
    print(len(calls))

## What was seen

    CPython:   2 / False True False True / 1
    compiled:  1 / False True False False / 1

`d == a` by value (same fields), so CPython's set membership is True for `d`.
The compiled set answers False: membership compares object identity, not the
dataclass's value equality.

## Where

`mojo/backend_gimple/emit_exprs.py` (the `in` lowering, the `is_set(rt)`
branch): a struct needle is not `str`, `bytes`, `None` or a word, so it falls to
`mojo_set_contains_int(rt, gen._to_int64(xt, xv))`, i.e. the struct's pointer
bits. The runtime set (`runtime/fire_runtime.h`: `mojo_set_add_int`,
`mojo_set_add_str`, `mojo_set_add_bytes`, `mojo_set_add_none`) has no element
kind for a struct, so a struct element is stored by pointer and matched by
pointer.

## What was expected

CPython's semantics: a set of hashable values, where a member is found by its
`__hash__` / `__eq__`. For a frozen dataclass that is the field-wise value.

## Exact next step

1. Decide the representation. A struct element needs a hash and an equality the
   set runtime can call. Two shapes: (a) the struct gets a generated
   `hash`/`eq` pair (per dataclass, field-wise, using each field's own kind),
   and the set stores a `(hash, struct*)` slot with a comparator; (b) a set of
   struct values is refused loudly at compile time until (a) exists, instead of
   answering by pointer. (b) is a one-line guard and should land first, so the
   wrong answer becomes a refusal.
2. The quick test: the program above as a `test_*.py` compiled-vs-CPython
   comparison (copy `test_module_globals_compiled.py`'s pattern). It fails now
   (`1` vs `2`).
3. Check `set.add`, `set.discard`, `set(...)` construction and `len` on struct
   elements in the same test, since they share the same runtime element kind.

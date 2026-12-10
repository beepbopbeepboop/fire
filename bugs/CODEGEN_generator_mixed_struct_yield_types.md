# CODEGEN: a generator that yields two different struct types falls back to the int64 stack-switch lowering

## Symptom

A generator whose `yield`s produce pointers to two different user structs, with
a consumer that dispatches with `match item:` / `case Table():`, does not get
the C++20 coroutine lowering. `compile_to_gimple_with_cpp` returns an EMPTY C++
companion unit (`cpp` length 0). Only the stack-switch trampolines
(`__mgco_iter_items_start/_resume/_value`, `int64_t` values) are emitted, so the
struct-typed payload is carried as a bare int64 word.

Reproducer (`test_regress_codegen_generator_closure_factory.py`'s
`MIXED_STRUCT_YIELD_SRC`, present on the archived branch only):

```python
class Table:
    title: str
    mode: int
    def __init__(self, title: str, mode: int):
        self.title = title; self.mode = mode

class Section:
    title: str
    mode: int
    def __init__(self, title: str, mode: int):
        self.title = title; self.mode = mode

def iter_items(base: int):
    for i in range(2):
        if i % 2 == 0:
            yield Table("table", i)
        else:
            yield Section("section", i)

def consume():
    for item in iter_items(0):
        match item:
            case Table():
                t = item.title
                print(f"table {t} {item.mode}")
            case Section():
                t = item.title
                print(f"section {t} {item.mode}")
        yield 0

def main():
    for _ in consume():
        pass

main()
```

Expected (CPython): `table table 0` then `section section 1`.

## Status (2026-12-09)

Measured on master (`b92f324c5`), `gimple_codegen.compile_to_gimple_with_cpp(SRC,
do_imports=False)` under `tools/memslot.py --gb 8`:

- `len(cpp) == 0`: no C++ companion unit. The generators `iter_items` and
  `consume` are lowered only through the stack-switch path.
- The program was NOT built or run on master in this round.

An earlier attempt is archived at
`refs/archive/work/bug-compile-fail-tools-scripts-summarize-2` (commit
`94cbde8dc`, "Fix mixed struct-pointer yields in generators"). It added
`'o:<Struct>'` struct-pointer yield kinds in `mojo/middle/coro.py:_yield_kind`,
a struct-pointer tag in `cpp_async.py:_cpp_tag_yield_sites`, and tagged-word
field access in `cpp_core.py`. Its own test,
`test_generator_mixed_struct_yield_types_compile_and_run`, STILL FAILS on that
branch tip with `source did not produce a C++ companion unit`, so the attempt
was never a working fix. It is 6691 commits behind master and conflicts with
the later closure-factory work, so it is not landed (see the decision in the
commit that deleted the branch's landing doc, 2026-12-09).

## Why it matters

`bugs/COMPILE_FAIL_Tools_scripts_summarize_stats.md` lists `iter_*` generators
over `Stats`/`Rows` structs as the open refusal. Whether this struct-yield gap is
one of those blockers has not been checked against master; the summarize doc's
own blockers (factory gate, nested capture, typed params) are the ones measured
there.

## Exact next step

1. Reproduce with the one-module build or with the snippet above, and capture
   the `_yield_kind` / `_generator_value_kind` decision for each `yield` in
   `coro.py`. Confirm that a yield of a struct constructor call is classified
   as a non-scalar and drops the generator out of the C++ path.
2. Decide the lowering: either teach `_yield_kind` the struct-pointer kind
   (`o:<Struct>`) and have the C++ promise carry a tagged word that `match` can
   dispatch on, or document the stack-switch int64 payload as the supported shape
   and make the `match` consumer read through it.
3. Quick test: the snippet above, `_build_and_run`-style, must print
   `table table 0` / `section section 1`, and `compile_to_gimple_with_cpp` must
   return a non-empty C++ unit. Put it in
   `test_regress_codegen_generator_closure_factory.py` next to the closure-factory
   cases.

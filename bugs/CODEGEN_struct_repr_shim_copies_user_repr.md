# CODEGEN: struct repr shims copy the user `__repr__` result and leak a fresh one

Status (2026-12-09): the crash fix landed earlier (rescued gimplerunner-21
branch). The container leak below is now FIXED by option 2 (see "What landed
in the leak fix"). The single-value print/repr leak and the field-dump copy
are still open; see "Still open".

## What landed (crash fix, earlier)

A struct's generated repr shims (`_mojo_repr_<S>` and `_mojo_elem_repr_<S>`,
emitted by `_emit_reflection_dispatch` in `mojo/backend_gimple/module_gen.py`)
passed the user `__repr__` return straight through. The container walkers
(`_mojo_repr_dict`, `_mojo_repr_list`, the pair walkers) free every string a
shim returns, so a `__repr__` that returns a string LITERAL (`return "R<a>"`,
a static `_slit_N`) was freed and aborted: `pointer being freed was not
allocated`, exit 134. The single-value `print(R())` never frees, so it passed.

The shims now return `strdup(<user __repr__>(...))`, which gives the walkers
the owned string they assume. Measured after that change:

    print([R(), R()])               -> [R<a>, R<a>]          (was exit 134)
    print({"k": R()})               -> {'k': R<a>}           (was exit 134)
    print({b"k": R(), b"p": Q()})   -> {b'k': R<a>, b'p': Q<b>}  (was exit 134)

Pinned by `test_bytes_keyed_dict_second_struct_repr` in `test_gimple_runner.py`.

The copy is correct for a literal and for a field, but it leaked the user's
own result whenever `__repr__` returned a string it ALLOCATED (an f-string, a
concatenation): the original was never freed. The root cause is that the
walkers' contract (every shim result is owned) and the user `__repr__` return
convention (ownership unspecified: literal, field or fresh) disagree. Fixed
for the container path below.

## What landed in the leak fix (2026-12-09)

The shim now frees the user's result when that result is provably owned:

- `gimple_codegen.py` `_repr_returns_fresh`: per `__repr__` C function, whether
  EVERY `return` handed back a fresh allocation. `emit_stmts._note_repr_return`
  ANDs it down at each `return` (a literal, a field, a bare `return`, or any
  value not in `_fresh_vals`/`_fresh_str_tmps` clears it). Set to True in
  `emit_funcs._gen_struct_method` for the plain `__repr__` overload.
- `module_gen._repr_shim_tail`: the repr shim (`_mojo_repr_<S>` and
  `_mojo_elem_repr_<S>`) still copies the user result for the walker to free;
  when the flag is set it also frees the user's allocation after the copy.
  Unowned methods keep the copy-only shape, so a literal is never freed.

Design choice: the doc's option 2 (prove freshness per body), not option 1.
Option 1 changes the callee contract for every consumer of a user dunder
(print, str, f-string, repr(), direct calls), which is the wider change and
is what the "Still open" section needs anyway. Option 2 is confined to the
walker boundary and cannot change the result of any non-container consumer.

Measured (`_run_child_peak_rss_kb`, 300 x `str(xs)` over 100 elements, each
`__repr__` returning a fresh 1 KB string):

    before: peak 35 MB       after: peak 4 MB      literal-return baseline: 3.5 MB

Pinned by `test_struct_repr_fresh_string_is_not_leaked_per_element` (fails on
the pre-fix tree, passes after). `test_struct_repr_mixed_return_shapes_matches_cpython`
pins that a method mixing literal, field and fresh returns still prints as
CPython does under MallocScribble (it passes before and after; it guards the
"never free a literal" side).

## Still open

1. **Single-value print / repr / str of a struct whose `__repr__` returns a
   fresh string leaks one string per call.** Measured 2026-12-09:
   `r = R(); for i in range(30000): print(r)` peaks at 32 MB, and the same loop
   with `len(repr(r))` also 32 MB, before AND after the leak fix (the consumers
   go through `user_dunder_repr_call`, which does not free the result).
   Next step: the consumers already own a release mechanism: `_own_repr` /
   `_owned_reprs` in `emit_infra._gen_print`. The struct arm (~line 12819,
   `user_dunder_repr_call(...)`) can append its result to `_owned_reprs` when the
   dunder's freshness is proven. The proof needs `_repr_returns_fresh` known at
   a call site that may be emitted BEFORE the `__repr__` body, so either a
   pre-pass over struct methods, or option 1 (callee owns the result, which
   makes every call site an owner). Write the RED test first:
   `test_struct_repr_fresh_single_value_not_leaked` (30000 x `print(r)`, peak
   under 16 MB), then make it pass.
2. **Field dumps copy the dispatch result and leak it.** The per-field
   `strdup(_mojo_dispatch_repr(...))` in `module_gen` (~line 3108, ~3123) copies
   a struct's `_mojo_repr_<S>` result when that struct has a user `__repr__`.
   That result is already an owned copy from the shim, so the field copy leaks
   it. Not measured. Fixing it needs `_mojo_dispatch_repr` to have one ownership
   answer across all of its arms (its other arms return the shared
   `mojo_repr_obj` buffer and the static `"None"`).

## Done when

Both "Still open" items are closed: the single-value test above passes and a
field-dump test (a struct holding a fresh-repr struct field, 30000 prints, peak
under 16 MB) passes. Then `git rm` this doc and run
`python3 tools/dangling_doc_refs.py --ratchet`.

## Separate bug found while testing

A struct with NO fields and no `__init__`, whose `__repr__` returns a literal,
prints its ADDRESS inside a container: `print([L()])` gives `[4306312304]`, not
`[L<lit>]`. Filed as `bugs/CODEGEN_fieldless_struct_user_repr_prints_address.md`.

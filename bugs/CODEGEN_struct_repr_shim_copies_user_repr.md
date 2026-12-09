# CODEGEN: struct repr shims copy the user `__repr__` result and leak a fresh one

Status (2026-12-09): the crash fix landed earlier (rescued gimplerunner-21
branch). The container leak is FIXED by option 2 (see "What landed in the
leak fix"). The single-value `print` leak is FIXED (commit 1b050cd7b). The
`str()`/`repr()` route leak is still open; see "Still open".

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

## Status 2026-12-09 (single-value print landed; item 2 re-diagnosed)

Landed: `print(r)` on a struct with a fresh-returning `__repr__` now frees
the string after the print (commit 1b050cd7b). `_gen_print`'s struct arm asks
`user_dunder_repr_owner` which dunder wins; when it is `__repr__` and
`_repr_owned_by_callee` is proven (the method is fully emitted, and every
return was fresh), the result is appended to `_owned_reprs` and the NULL arm
is `strdup("None")`. Pinned by `test_struct_repr_fresh_single_value_not_leaked`
(30000 prints: 32 MB before, 2 MB after).

## Still open

1. **`str()`, `repr()`, `%r`, `!r` and f-string consumers of a struct value
   leak the dunder's or the dump's result.** Measured 2026-12-09:

   | program (30000 iterations) | peak |
   |---|---|
   | `print(h)`, `H.r: R` (R fresh `__repr__`) | 2 MB |
   | `print(h)`, `H.k: K` (K 12 int fields, dataclass, no `__repr__`) | 2 MB |
   | `len(str(h))`, `H.r: R` | 32 MB |
   | `len(str(h))`, `H.k: K` (12 fields) | 11 MB |

   The leak is the `len(str(h))` consumer not releasing the temp. The str
   route's struct arm is `_stringify_value`'s `_mojo_dispatch_repr` call
   (`mojo/backend_gimple/emit_infra.py`, the `_rsn in gen.struct_field_types`
   branch, ~line 9020), and the user-dunder arm is `user_dunder_repr_call`
   without `owned`. Generated C (`len(str(h))` loop) confirms: `_t10 =
   _mojo_dispatch_repr(_t9); _t11 = mojo_str_codepoint_len(_t10);` with no
   free. Consumers free a value only when it is in `gen._fresh_vals` and its
   node kind is a producer (`is_fresh_container_operand`, emit_infra ~2619).

2. **Corrected diagnosis of the old item "field dumps copy the dispatch
   result and leak it".** Not reproduced. The per-field
   `strdup(_mojo_dispatch_repr(...))` (`module_gen.py` ~3128/~3143) does not
   leak in the print path: both field-dump programs above peak at 2 MB. The
   leak the old text described is the item-1 leak on the str route, above.
   Remove this from the plan and track the str route instead.

### Implementation plan for item 1 (remaining consumers)

Decision (recommended): option (a), not a uniform-owned `_mojo_dispatch_repr`.
- (a) For a statically typed struct value `S *`: when `S` is one the compile
  reflects (has a `_mojo_repr_S` dump, see `_reflect_struct_names` in
  module_gen.py, ~2713), call `_mojo_repr_S` directly, as the field-dump
  already does for `field_repr_names`: `(v ? _mojo_repr_S((S *)v) :
  _mojo_repr_none())`. That result is always owned (every dump returns a
  fresh buffer, and the repr shim copies). Register the select temp in
  `gen._fresh_vals` so the consumer frees it. Unreflected structs keep the
  dispatch unchanged (shared/leaky as now, documented).
- (b) Uniform-owned `_mojo_dispatch_repr` needs five callers to release:
  emit_infra `_stringify_value`, emit_resolve `_repr_value` (two arms,
  ~3677 and ~3776), the runtime struct-repr hook (`_mojo_try_repr_struct`,
  fire_runtime.c ~3801), and the field dumps. Its shared arms
  (`mojo_repr_obj`, "None") also need `strdup`. Larger and riskier; not
  recommended for this step.
- User dunder arm: `user_dunder_repr_call(..., owned=True)` with the result
  added to `_fresh_vals`, only when `user_dunder_repr_owner` is `__repr__`
  and `_repr_owned_by_callee` holds. The `_fresh_vals` membership must match
  the `owned` flag exactly: a non-owned NULL arm must never be freed.

Files and functions: `mojo/backend_gimple/emit_infra.py` (`_stringify_value`,
~8990-9025), `mojo/backend_gimple/emit_resolve.py` (`_repr_value`, ~3635-3780),
`mojo/middle/calls_shared.py` (`user_dunder_repr_call`, already has `owned`).

Tests (write RED first, in `test_gimple_runner.py` next to
`test_struct_repr_fresh_single_value_not_leaked`):
- `test_struct_field_dump_fresh_repr_field_not_leaked` is the str-route
  program `H(R())` + `len(str(h))` x 30000, peak under 16 MB. It was RED
  (32 MB) on this tree; it was removed from the file so the branch stays
  green, and it should be re-added with this doc's measurement. Its program:
  `class R` with `__repr__` returning `f"R<{self.x}>" + "y" * 1000`, a
  `@dataclass class H: r: R`, and `total = total + len(str(h))` in a loop.
- Add `len(str(r))` and `len(repr(r))` loops on a bare fresh-repr struct
  (expected RED, 32 MB), and a mixed-shape `__repr__` that must still print
  as CPython does under MallocScribble (the never-free-a-literal side).

Quick verification: `test_gimple_runner.py` struct-repr tests only, under
`tools/memslot.py --gb 8`. The stdlib compile is the integrator's.

## Done when

Both "Still open" items are closed: the single-value print test
(`test_struct_repr_fresh_single_value_not_leaked`, passing) and the str-route
test described under "Still open" 1 (a holder of a fresh-repr struct,
`len(str(h))` x 30000, peak under 16 MB) pass, plus the `len(str(r))` and
`len(repr(r))` variants. Then `git rm` this doc and run
`python3 tools/dangling_doc_refs.py --ratchet`.

## Separate bug found while testing

A struct with NO fields and no `__init__`, whose `__repr__` returns a literal,
prints its ADDRESS inside a container: `print([L()])` gives `[4306312304]`, not
`[L<lit>]`. Filed as `bugs/CODEGEN_fieldless_struct_user_repr_prints_address.md`.

SPLIT: gate-native-dumpfull-part8, gate-native-dumpfull-part9 landed (keyed min/max and keyed sorted free their keys list and fresh operand; doc deleted), gate-native-dumpfull-part11, gate-native-dumpfull-part12, gate-native-dumpfull-part13, gate-native-dumpfull-part14, gate-native-dumpfull-part15

# Gate: `native-dumpfull` is red because the native compiler's output differs from the reference's

**Job:** `native-dumpfull`. Filed 2026-11-25 by the full gate at `ec1c68c09` (165 passed, 5 failed; the other three were fixed the same day).
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green.

The self-hosted `mojoc` now builds, starts and writes valid text (`selfhost` and `mojoc` pass), but its `.ci` is not the
reference's, so this job fails: see the fresh-operand free census (commit history, 2026-12-08) for the measured divergences, the
debugging method (`tools/selfhost_probe.py`, `lldb` with ASLR on) and the next step. This job was green on 2026-10-25, when the
bootstrap chain last passed; the changes since that touch what the compiled compiler does are the presence bits (11-01), the IR
(11-13..11-21), stage 5c tagged parameters (11-20..) and the solver (11-24).

Not disabled on purpose: the gate should keep saying it is red. Reproduce: `python3 tools/suite.py native-dumpfull`.

## Status 2026-12-09 — still red; one increment of the root cause landed

The job is red for the reason the hard doc gives: `./mojoc --dump-full fire.py` does not finish under the memory
ceiling, because the live set is unreclaimed temporaries (the fresh-operand free census (commit history, 2026-12-08),
Status 2026-12-08b/c). This round landed the next increment of design (1): fresh call arguments that a local
callee does not let escape are freed after the call (`test_call_arg_nonescaping_frees.py`). The job is not green
and the doc stays. The full `native-dumpfull` run is the integrator's to measure.

## Status 2026-12-09b — forwarding calls are judged through the module's function table (still red)

Design (1) of the hard doc, next increment: `emit_infra.free_fresh_nonescaping_call_args` now passes the
module's `_analysis_funcs` table to `ownership_destruct._summarize_params` instead of an empty one. A
parameter handed on to another module-level function is therefore judged by that function's own summary:
`fwd(s)` that calls the reader `count(s)` no longer keeps its argument, and `fwd(s[1:4])` is freed after the
call. A forwarded parameter that reaches a keeper (returned, stored, or passed to a function that keeps it)
still keeps its owner. Pins: `test_call_arg_nonescaping_frees.py` (the forwarding-reader case was red before
this change, now green; the forwarding-keeper case and a linked 1000-iteration forwarded run are new),
with the three sibling free pins: 38 passed. The job itself is not measured here; the full
`./mojoc --dump-full fire.py` run is the integrator's. Not yet covered: methods (`obj.m(s[1:4])`), and a
`raise` out of the callee still leaks the argument (see the hard doc, 2026-12-09b, items (a)-(c)).

## Status 2026-12-09d — planning round: method-callee guide committed (still red, no code this round)

The next increment of the hard doc's design (1) is METHOD callees (`obj.m(s[1:4])`). Its implementation map, the
override hazard (a subclass that stores the argument must block the free), and the tests are in
the fresh-operand free census (commit history, 2026-12-08) Status 2026-12-09d. No code changed this round.

## Status 2026-12-09e — design (1) open item (a): METHOD callees are freed (still red)

The planning guide's item (a) landed as code. A direct call to the STATIC binding of a method
(`c.m(s[1:4])` lowers to `Counter_m (c, _t)`) now frees a fresh argument that `m` does not let escape,
after the call. `emit_methods._lower_struct_method_call` calls `_free_fresh_args_of_static_method_call`
on the two plain emission arms only, and only when `_virt_dispatch_plan` is None (no override can run),
the receiver is an instance (not `Cls.m` / `cls.m`), and the method is not a generator. The callee is
`gen._analysis_structs[struct][method]`, so structs with bases, decorated methods and overloads are
excluded by the table itself. `emit_infra.free_fresh_nonescaping_call_args` gained a `methods=` form
(argument i is parameter i+1; the summary gets the struct's method row, and a fresh memo because the
memo is keyed by bare name).

Pins in `test_call_arg_nonescaping_frees.py`: the reading method's slice is freed once after the call
(RED before the change, GREEN after); a method that returns its parameter keeps it; a base-typed
receiver whose subclass overrides `m` keeps it; a 1000-iteration linked run prints 3000. Sibling
pins `test_truthiness_frees_fresh_temp.py`, `test_print_frees_fresh_temp.py`,
`test_statement_call_result_free.py`: 29 passed. Not run: stdlib compile, self-host build, the
`native-dumpfull` job (the integrator's). The doc stays: the job is not measured green.

Still open: (b) the raise path, (c) the remaining consumer classes, and the cross-module method case
(a method of an imported struct is not in this unit's `_analysis_structs`, so it is not freed).

## Status 2026-12-09f — design (1) consumer class: a fresh operand of `in` / `not in` is freed (still red)

Measured first with `compile_to_gimple` on snippets: `s in t[1:4]`, `s[1:4] in t` and `s in s.split(",")` each
leaked their fresh operand (only a display operand `x in [1, 2]` was released, and only in the plain path). Landed:
`emit_exprs._lower_in_impl_values` frees a fresh right operand and a fresh left operand after the membership test
has read them, through `emit_infra.free_fresh_read_operand` (renamed from `free_fresh_truthiness_operand`: it now
serves the `in` operands too, and its six truthiness call sites are unchanged apart from the name). The display
branch became the same generic call. A compare chain (`a in b < c`) is NOT touched: its middle operand is the next
link's left operand, and it calls `_lower_in_dispatch` directly. The plain path passes `left_node` through the
`gimple_codegen.py` method wrapper (new keyword, default None).

Pin: `test_in_frees_fresh_operand.py` (9 cases). RED before, 5 failed / 4 passed (the four non-regression pins are
the display, named-operand, chain and linked-run cases); GREEN after, 9 passed. Sibling free pins
(`test_truthiness_frees_fresh_temp.py`, `test_print_frees_fresh_temp.py`, `test_statement_call_result_free.py`,
`test_call_arg_nonescaping_frees.py`) 51 passed with it. Runtime check: a 1000-iteration linked loop over a slice
on each side of `in` prints 2000 (CPython's answer).

NOT verified here, owed to the integrator: the stdlib compile, the self-host build (`emit_exprs.py` and
`gimple_codegen.py`'s wrapper are compiled by the compiled compiler, so the new keyword default and the
`free_fresh_read_operand` call on a `left_node` must be checked there), and `native-dumpfull` itself. The doc stays:
the job is not measured green.

Still open: the remaining design-(1) consumer classes from the hard doc's 2026-12-09 entry (`repr(<fresh>)`,
`join`/`sorted`/`sum`/`min`/`max` inputs, slice-of-call receivers, subscript-of-slice), (a) cross-module methods,
(b) the raise path.

## Status 2026-12-10 — design (1) consumer class: `sum(<fresh list>)` is freed (still red)

`emit_calls._lc_sum_one` frees a fresh LIST operand after the total is computed (`ginf.free_fresh_read_operand`).
`mojo_sum` / `mojo_sum_word` / `mojo_sum_double` read the slots and keep neither the list nor its elements. The
total itself moved into `_lc_sum_total` unchanged. A bytes operand and an operand that `_materialize_as_list`
rebuilt (a set, a dict, a generator) are not freed, as in the join arm.

Pin: `test_sum_frees_fresh_operand.py` (4 cases). RED before: 2 failed (split-owned and display operands), 2 passed
(named operand, linked 1000-iteration run). GREEN after: 4 passed. `test_gimple.py` (the file that covers the sum
lowering): `Results: 483 passed, 2 failed`, the same two failures as before this change
(`test_aliased_and_reexported_imports...` `_full_param_names`, and `func_state_snapshot_covers_reset_func`).

NOT verified here, owed to the integrator: stdlib compile, the self-host build (`emit_calls.py` is compiled by the
compiled compiler, so the split of `_lc_sum_one` / `_lc_sum_total` must be checked there), and `native-dumpfull`
itself. The doc stays: the job is not measured green.

Still open from the design-(1) list: `sorted` / `min` / `max` inputs, `%r`/`!r` operands, slice-of-call receivers,
subscript-of-slice, the raise path (b), and cross-module methods (a).

## Status 2026-12-10d — design (1) consumer class: a fresh `%`-format piece is freed (still red)

`emit_exprs._lower_percent_format` joined its pieces with a bare `mojo_str_cat`, so `"%s!" % s[1:4]` lowered to a
cat whose slice operand was never released (measured: `mojo_cstr_slice_cp` -> `mojo_str_cat` with no `free`). The loop
now flags each piece with `ginf.is_fresh_container_operand(gen, operand_node, part_val)` and joins through
`gen._emit_str_cat(acc, part, acc_fresh, part_fresh)`, the same chokepoint the `+` operator and the f-string cat use.
A borrowed list element (`s.split(",")[0]`) and a named operand are declined by the predicate; a `%d` piece is not the
operand's own value, so it is also left alone (its conversion string is still unfreed: a separate, unaddressed case).

Pin: `test_percent_format_frees_fresh_operand.py` (5 cases). RED before: 2 failed (single slice, tuple of slices),
3 passed (named operand, borrowed element, linked 1000-iteration run). GREEN after: 5 passed. `python3 test_gimple.py`
after the change: `Results: 483 passed, 2 failed`, the same two pre-existing failures
(`test_aliased_and_reexported_imports...` `_full_param_names`, `func_state_snapshot_covers_reset_func`).

NOT verified here, owed to the integrator: stdlib compile, self-host build (`emit_exprs.py` is compiled by the compiled
compiler, so the new `acc_fresh` / `part_fresh` locals and the `_emit_str_cat` call must be checked there), and
`native-dumpfull` itself. The doc stays: the job is not measured green.

Still open from the design-(1) list: `sorted` / `min` / `max` inputs (a free of the list is only safe when its elements
are not owned by it), `%d`-style conversion pieces, slice-of-call receivers beyond the cases in 2026-12-10c,
subscript-of-slice, the raise path (b), and cross-module methods (a). Also: `%s` of a non-string container operand
(`"%s" % xs`) stringifies through a walker whose operand temp is not freed here.

## Status 2026-12-10e — design (1) consumer class: a `%d`-family piece's buffer is freed (still red)

Measured first: `"%d!" % n` lowered to `malloc (256)` + `sprintf` into that buffer, then `mojo_str_cat`, and the buffer was
never freed (the `%d` conversion string the 2026-12-10d entry called "still unfreed"). `_format_percent_spec` renders every
`d i o u x X f F e E g G` conversion through `_sprintf_n`, which always mallocs, so the piece is a new string whatever the
operand is (a named int included). `_lower_percent_format` now marks such a piece fresh (`_PERCENT_SPRINTF_CONVS`, a tuple)
and the cat frees it after copying. A single piece (`"%d" % n`) is still returned to the caller, not freed.

Pin: `test_percent_format_frees_fresh_operand.py` (4 new cases: named int, int + slice pieces, single piece returned,
linked 1000-iteration run). RED before (reverted only the freshness line): 2 failed (the two leak cases), 7 passed.
GREEN after: 9 passed. `python3 test_gimple.py`: `Results: 483 passed, 2 failed`, the same two pre-existing failures
(`test_aliased_and_reexported_imports...` `_full_param_names`, `func_state_snapshot_covers_reset_func`).

NOT verified here, owed to the integrator: stdlib compile and self-host build (`emit_exprs.py` is compiled by the compiled
compiler: the new tuple constant and the `conv in` test must be checked there), and `native-dumpfull` itself. The doc
stays: the job is not measured green.

Still open from the design-(1) list: `sorted` / `min` / `max` inputs, `%r` / `%5s` of a fresh operand (the inner `repr` or
`stringify` result is consumed by the sprintf and leaked), `%c`, a lone `%d` piece returned as a value (it is a fresh result
no consumer frees: `print("%d" % n)` still leaks), subscript-of-slice, the raise path (b), and cross-module methods (a).

## Status 2026-12-10h — design (1) consumer class: a fresh receiver of a character subscript is freed (still red)

Measured first with `compile_to_gimple`: `return s.upper()[1]` lowered to `string_upper` -> `mojo_char_at_str_cp` with no
free of the upper() temp, and `return s[1:4][0]` likewise leaked the slice temp. `mojo_char_at_str_cp` reads its receiver and
never returns it (its result is a new one-character string or a static table entry), so the receiver is released behind the
read. Landed: `emit_calls._lower_subscript`'s char-codepoint arm (`is_char(et)`, the path a `char *` receiver takes) calls
`ginf.free_fresh_read_operand(gen, node.obj, 'char *', ov)` after the read. A named receiver (`t = s.upper(); t[1]`) is
declined by the predicate and keeps its single local-cleanup free.

Not changed: the boxed-str arm (`mojo_str_data(ov)`) of the same function. It was reached by no measured shape here, so it
was left alone rather than changed unverified; a boxed-str receiver is still unfreed.

Pin: `test_subscript_frees_fresh_string_receiver.py` (4 cases). RED before (free removed): 2 failed (`s.upper()[1]`,
`s[1:4][0]`), 2 passed (named receiver, linked loop). GREEN after: 4 passed. Sibling pins
`test_slice_frees_fresh_receiver.py`, `test_truthiness_frees_fresh_temp.py`: 26 passed with it.
`python3 test_gimple.py`: `Results: 483 passed, 2 failed`, the same two pre-existing failures
(`test_aliased_and_reexported_imports...` `_full_param_names`, `func_state_snapshot_covers_reset_func`).

NOT verified here, owed to the integrator: stdlib compile and self-host build (`emit_calls.py` is compiled by the compiled
compiler), and `native-dumpfull` itself. The doc stays: the job is not measured green.

Still open from the design-(1) list: `sorted` / `min` / `max` inputs, the boxed-str arm of the char subscript, the bytes path's
`mojo_bytes_from_cstr` intermediate, a lone width piece returned as a value, the raise path (b), and cross-module methods (a).

## Done when

The job is green: `python3 tools/suite.py native-dumpfull` passes on the integrator's full run, and the doc is
deleted in the same commit as that pass. The quick pins that must stay green meanwhile are
`test_call_arg_nonescaping_frees.py`, `test_truthiness_frees_fresh_temp.py`, `test_print_frees_fresh_temp.py`
and `test_statement_call_result_free.py`.

## Status 2026-12-09g — design (1) consumer class: `repr(<fresh>)` operand is freed (still red)

`emit_calls._lc_repr_arm` frees a fresh operand after `_repr_value` has read it (`ginf.free_fresh_read_operand`).
Measured first: `return repr(s[1:4])` lowered to `mojo_cstr_slice_cp` -> `mojo_repr_str_or_none` with no free.
The repr result is always a new string, so the operand can be released behind it. A named operand
(`t = s[1:4]; repr(t)`) and a string literal are unchanged.

Pin: `test_repr_frees_fresh_operand.py` (6 cases: slice, split with owned strings, list display, named operand,
literal, linked 1000-iteration run). RED before: 3 failed (the three leak cases), 3 passed. GREEN after: 6 passed.
`python3 test_gimple.py` (the script runner) finished under memslot in the background: `Results: 483 passed, 2 failed`, exit 0 from the chain (the runner's own exit is 1, as it is on the prior tree). The same count was recorded for this file before this change, but this run's output does not name the two failing tests, so they are not identified here. Under pytest the file gives 43 passed and 6 collection errors on helper functions (`test_contains`, `test_raises`, `test_c_shape`, `test_tag_leads_every_definition`, and two more), which pytest collects as tests.

Not verified here, owed to the integrator: stdlib compile, self-host build (`emit_calls.py` is compiled by the
compiled compiler), and `native-dumpfull` itself. The doc stays: the job is not measured green.

Still open from the consumer list: `join`/`sorted`/`sum`/`min`/`max` inputs, `%r` / `!r` operands, slice-of-call
receivers, subscript-of-slice, the raise path (b), and cross-module methods (a).

## Status 2026-12-09h — design (1) consumer class: `str.join(<fresh iterable>)` is freed (still red)

`emit_methods._lower_str_method`'s `join` arm frees a fresh iterable after `mojo_str_join` returns
(`ginf.free_fresh_read_operand`). `mojo_str_join` copies every element into a new buffer and keeps neither the list
nor its strings, so `",".join(s.split(";"))` and `",".join(["a", "b"])` release their list behind the join. A name
(`t = s.split(";"); ",".join(t)`) keeps its owner. An iterable that `_materialize_as_list` rebuilt (a dict's keys, a
set, a generator) is not in `_fresh_vals` under the new value, so it is declined there (its source is left as it
was: a separate, unaddressed case).

Pin: `test_join_frees_fresh_operand.py` (5 cases). RED before: 3 failed (split-owned strings, slice-split, display),
2 passed (named operand, linked 1000-iteration run). GREEN after: 5 passed.

NOT verified here, owed to the integrator: stdlib compile, the self-host build (`emit_methods.py` is compiled by the
compiled compiler), and `native-dumpfull` itself. The doc stays: the job is not measured green.

Still open from the design-(1) list: `sorted`/`sum`/`min`/`max` inputs, `%r`/`!r` operands, slice-of-call receivers
(`s.replace(...)[1:3]`), subscript-of-slice, the raise path (b), and cross-module methods (a).

`python3 test_gimple.py` after this change: `Results: 483 passed, 2 failed` (exit 1 from the runner). The two failures are
the same pre-existing ones recorded in 2026-12-09b (`test_aliased_and_reexported_imports...` `_full_param_names`
AttributeError, and `func_state_snapshot_covers_reset_func`), so this increment adds no new failure.

## Status 2026-12-10b — design (1) consumer class: an f-string `!r` / `!a` operand is freed (still red)

`emit_exprs.py`'s f-string conversion arms read the interpolated value through `_repr_value` and keep nothing of it
(the repr is a new string). `f"{s[1:4]!r}"` leaked its slice temp on every evaluation. Both the `!r` arm and the
`!a` arm now call `ginf.free_fresh_read_operand` on the operand after the repr has read it (`!a` already freed its
repr temp; it did not free the operand). A repr that returns the operand itself is never released (`part_val != ev`
/ `_repr_val != ev`). A plain `{x}` interpolation is unchanged: the cat already frees a fresh right part.

Pin: `test_fstring_conversion_frees_fresh_operand.py` (5 cases). RED before: 2 failed (`!r` and `!a` of a slice),
3 passed (plain interpolation, named operand, linked 1000-iteration run). GREEN after: 5 passed. Sibling
`test_repr_frees_fresh_operand.py`: 6 passed (11 passed for the two files together).

NOT verified here, owed to the integrator: stdlib compile and self-host build (`emit_exprs.py` is compiled by the
compiled compiler), and `native-dumpfull` itself. The doc stays: the job is not measured green.

Still open from the design-(1) list: `sorted` / `min` / `max` inputs (NOTE: `min`/`max`/`sorted` return elements
of their input list, so a free of the list is only safe when the elements are not owned by it: a naive free of
`max(s.split(","), key=...)` would free the winning string), `%`-format operands, slice-of-call receivers,
subscript-of-slice, the raise path (b), and cross-module methods (a).

## Status 2026-12-10c — design (1) consumer class: a fresh receiver of a slice is freed (still red)

`emit_calls._lower_slice`'s two `char *` arms (`mojo_cstr_slice_cp` and the stepped `mojo_cstr_slice_step`) free a
fresh receiver after the slice call has read it (`ginf.free_fresh_read_operand`). Both runtime helpers malloc a new
string on every path and never return their receiver, so `s.upper()[1:3]`, `s.replace("a", "b")[::2]` and
`s[1:4][1:2]` (the inner slice, read only by the outer one) release their temp behind the copy. A named receiver
(`t = s.upper(); t[1:3]`) is not freed by this change: its one free is the local's own cleanup, and the pin
checks that a second free does not appear.

Pin: `test_slice_frees_fresh_receiver.py` (5 cases). RED before: 3 failed (the three fresh-receiver shapes), 2
passed (named receiver, linked loop). GREEN after: 5 passed (the linked 1000-iteration loop prints 4000, CPython's
answer).

Still open from the design-(1) list: `sorted` / `min` / `max` inputs, `%r`-format operands, subscript-of-slice (a
list subscript returns a borrowed element, so the receiver is not freed there), the raise path (b), and
cross-module methods (a).

## Status 2026-12-10f — design (1) consumer class: the width forms of `%s`/`%r`/`%c` free their buffer and the operand/render they consumed (still red)

Measured first with `compile_to_gimple` on snippets: `"%5s!" % s[1:4]` lowered to
`mojo_cstr_slice_cp` -> `sprintf` (malloc 256) -> `mojo_str_cat` with NO free at all — the slice AND
the 256-byte buffer leaked per evaluation. `"%5r!"` leaked the slice, the repr result and the buffer;
a bare `"%r!"` leaked the slice the repr read (the repr result was already freed by the cat);
`"%s" % [1, 2]` leaked the list the walker read. Landed:

- `emit_resolve._format_percent_spec`'s width/precision `%s`/`%r` arms free the render
  (`_stringify_value`/`_repr_value` result, via the new `emit_infra.free_fresh_render_temp`) and the
  operand (via `free_fresh_read_operand`) after `_sprintf_n` has copied them, and register the buffer
  fresh (`note_fresh_result`) so the cat that copies it releases it. The bare `%s` arm frees the
  operand when the render is not the operand itself (`"%s" % [1, 2]`); the bare `%r` arm frees the
  operand the repr read (the `repr()` builtin and f-string `!r` arms already did). The `%c` arm's
  `*`-width buffers register fresh too; its static-width paths return the operand or a static-table
  pointer (`mojo_char_to_str`, fire_runtime.c `_mojo_char_tbl`) and are untouched — not a leak, but
  they DROP the width (`"%5c" % 72` printed `H`; since fixed, `test_percent_c_static_width.py`).
- `emit_exprs._lower_percent_format`'s `part_fresh` gained the membership term
  `part_val in gen._fresh_vals` (the same question the f-string cat asks of its right part), so a
  registered buffer is freed whatever the operand node's shape (`"%5s!" % t` frees the buffer, keeps
  `t`).
- `emit_infra.free_fresh_render_temp` (new): frees a fresh `char *` render temp by registry membership
  alone (no operand node to judge — the render is the lowering's own product).

Pin: `test_percent_format_frees_fresh_operand.py` extended with 9 cases (the width-form buffers, the
`%r`/container operands, the named/borrowed non-regressions, the `%*c` buffer, and a linked
1000-iteration width run). RED before: 8 failed (the leak shapes), 10 passed. GREEN after: 18 passed.
Sibling free pins (`test_call_arg_nonescaping_frees.py`, `test_truthiness_frees_fresh_temp.py`,
`test_print_frees_fresh_temp.py`, `test_statement_call_result_free.py`,
`test_repr_frees_fresh_operand.py`, `test_fstring_conversion_frees_fresh_operand.py`,
`test_in_frees_fresh_operand.py`, `test_join_frees_fresh_operand.py`,
`test_sum_frees_fresh_operand.py`, `test_slice_frees_fresh_receiver.py`): 76 passed.
`python3 test_gimple.py`: `Results: 483 passed, 2 failed` — the same two pre-existing failures
(`test_aliased_and_reexported_imports...` `_full_param_names` AttributeError, and
`func_state_snapshot_covers_reset_func`), so this increment adds no new failure.

NOT verified here, owed to the integrator: stdlib compile, self-host build (`emit_resolve.py`,
`emit_exprs.py` and `emit_infra.py` are compiled by the compiled compiler, so the new
`free_fresh_render_temp` call, the `note_fresh_result` registration and the
`part_val in gen._fresh_vals` term must be checked there), and `native-dumpfull` itself. The doc
stays: the job is not measured green.

Still open from the design-(1) list: `sorted` / `min` / `max` inputs (a free of the list is only safe
when its elements are not owned by it), the bytes path's `mojo_bytes_from_cstr` intermediate (never
freed), a lone width piece returned as a value (`print("%5s" % s)` — same class as the lone `%d`),
subscript-of-slice, the raise path (b), and cross-module methods (a).

## Status 2026-12-10g — design (1) consumer class: a lone numeric `%`-piece is freed by its consumer (still red)

Measured first: `print("%d" % n)` lowered to `malloc (256)` + `sprintf` + `mojo_print` with no free. `print("%5s" % s)`
was already freed, because the width forms register their buffer fresh; the plain numeric arms of
`emit_resolve._format_percent_spec` (`%d`-family and `%f`-family) did not, and `_lower_percent_format` papered over that
with a conversion-letter tuple (`_PERCENT_SPRINTF_CONVS`). Landed: both numeric arms now call `ginf.note_fresh_result` on
their buffer, like every other sprintf piece, and the tuple and its term in `emit_exprs._lower_percent_format` are gone
(the membership test covers them). A lone `"%d" % n` returned from a function is still handed to the caller unfreed
(`test_percent_single_d_piece_is_returned_not_freed`); a lone `print` consumer now releases it.

Pin: `test_percent_format_frees_fresh_operand.py::test_percent_lone_d_piece_printed_is_freed_after_print` (RED without the
registration: 1 failed; GREEN: passes) and `::test_runtime_lone_percent_d_print_loop_is_unchanged_by_the_free` (linked
1000-iteration print of `%d` and `%.2f`, CPython's text). Sibling free pins (11 files, 96 passed incl. the percent file).

NOT verified here, owed to the integrator: stdlib compile and self-host build (`emit_resolve.py` and `emit_exprs.py` are
compiled by the compiled compiler: the two `note_fresh_result` calls and the removed module-level tuple must be checked
there), and `native-dumpfull` itself. The doc stays: the job is not measured green.

Still open from the design-(1) list: `sorted` / `min` / `max` inputs, the bytes path's `mojo_bytes_from_cstr` intermediate,
a lone width piece returned as a value (the same class as a returned `%d`), subscript-of-slice, the raise path (b), and
cross-module methods (a).

## Status 2026-12-10j — design (1) consumer class: a fresh list operand of `sorted` is freed after the sort (still red)

Measured first: `len(sorted([3, 1, 2]))` lowered to `mojo_list_new` + `mojo_sorted_kind` with no free of the display
temp. Every keyless sorter the list arms pick (`mojo_sorted_kind`, `mojo_list_sorted_str`) COPIES the operand
(`mojo_list_copy`) and returns the copy, so the operand is dead once the call returns. Landed:
`emit_calls._lower_builtin_sorted` records the lowered operand (`_src_at`, `_src_av`) after `_resolve_container_kind`, and
before its return calls `ginf.free_fresh_read_operand(gen, arg0, ...)` for the list arms. Two guards: an operand whose
elements the list OWNS (`_owned_str_elem_vals`, a split result) is left alone, because the sorted copy shares those strings
and the owned-strings free would dangle them; and an operand that `_materialize_as_list` rebuilt (a set, a dict, a
generator) is skipped, as in the sum and join arms.

Not changed: the KEYED path `sorted(x, key=f)` (`_lower_builtin_sorted_keyed` → `mojo_sorted_by_keys`), which builds its own
keys list and was not measured here; its operand is still unfreed. The keyless `reverse=True` form reaches the keyless
sorter first, so it is covered.

Pin: `test_sorted_frees_fresh_operand.py` (4 cases). RED before: 1 failed (`len(sorted([3, 1, 2]))`: the display temp
was not freed), 3 passed (named operand, owned-strings split operand, linked 1000-iteration run). GREEN after: 4 passed.
Sibling pin `test_sum_frees_fresh_operand.py` was not re-run this round.

NOT verified here, owed to the integrator: stdlib compile and the self-host build (`emit_calls.py` is compiled by the
compiled compiler, so the `_src_at`/`_src_av` capture must be checked there), and `native-dumpfull` itself. The doc stays:
the job is not measured green.

Still open from the design-(1) list: the keyed `sorted(x, key=f)` operand, `min` / `max` inputs (their results can alias
an element of the list, so they need an element-aliasing check first, not a plain free), the bytes path's
`mojo_bytes_from_cstr` intermediate, a lone width piece returned as a value, subscript-of-slice, the raise path (b), and
cross-module methods (a).

## Status 2026-12-10k — design (1) consumer class: a lone width piece returned as a value (part5, already correct; resolved)

Measured first with `compile_to_gimple` on `def f(x: str) -> str: return "%5s" % x` with `print(f("a"))` in `main`: the
callee sprintf's into a malloc'd buffer and returns it with no free; the caller prints and frees it once. `"%5s|" % x`
returned: the cat copies the buffer and the buffer is freed in the callee after the cat, the cat result is returned.
Let-bound `t = "%5s" % x; return t` and `t = f("a"); print(t)` both hand the buffer over with no double free (the local's
cleanup frees it once, after the print). So the ownership transfer this part asked for was already in place.

Pin: `test_width_piece_returned_ownership.py` (6 cases: the returned piece, the literal-suffix piece, the printed piece, the
caller of a returned piece, the let-bound caller, and a linked 1000-iteration loop). GREEN on this tree; it pins the
behaviour rather than fixing a red. Sibling pins (`test_print_frees_fresh_temp.py`, `test_call_arg_nonescaping_frees.py`,
`test_percent_format_frees_fresh_operand.py`): 48 passed with the new file.

Still open from the design-(1) list (not part5): the keyed `sorted(x, key=f)` operand, `min` / `max` inputs, the bytes
path's `mojo_bytes_from_cstr` intermediate, subscript-of-slice, the raise path (b), and cross-module methods (a).

## Status 2026-12-13 — design (1) consumer classes: scalar conversions of a fresh string, and `len(<fresh bytes>)` (still red)

`hash(s[1:4])`, `int(s[1:4])`, `float(s[1:4])` and `int(s[1:4], 16)` leaked their slice temp: the runtime
helpers read the characters and answer a scalar, so the temp is dead behind the call. `_lc_hash`'s `char *`
arm, the generic named-call tail (guarded on the emitted `mojo_make_int`/`mojo_make_float` symbol, so a
shadowed builtin keeps its argument) and `int(x, base)` now free a fresh operand behind the parse.
`len(s.encode())` leaked the MojoBytes temp: `str.encode` (`emit_methods.py`) and `bytes()` (`_lc_bytes_ctor`)
now note their results fresh — every arm allocates a new MojoBytes — and `len`'s `_LEN_FNS` arm releases a
fresh bytes operand (`mojo_bytes_free`). Named/pooled operands keep their owner (predicate declines);
probed print/truthiness/`in`/named/return shapes free each temp at most once.

Pin: `test_scalar_conv_frees_fresh_operand.py` (14 cases). RED before, GREEN after; sibling free pins 58
passed under pytest plus the script-runner pins. `test_gimple.py` 486/10 on both this tree and a clean
`b02161c90` baseline (identical 10 names, none added); `suite.py stdlib` exit 0 (`stdlib-syntax` passed,
`stdlib-dylib` DISABLED upstream); `compile_stdlib.py` `FAILED: 0 (0 expected, 0 unexpected)` on both.
NOT verified here, owed to the integrator: the self-host build, the `stdlib-dylib` skip count, and
`native-dumpfull` itself. Detail in the fresh-operand free census (commit history, 2026-12-08) Status 2026-12-13.

Still open: the general bytes subscript receiver (`s.encode()[0]`), bytes concat operands (the `_as_bytes`
intermediate), the `bytearray()` fresh credit, `analyze_returns_fresh` not crediting a callee that returns
`encode()`/`bytes(...)`, subscript-of-slice remnants, the raise path (b), and cross-module methods (a).

## Status 2026-12-13b — planning round (branch `work/a20n27-gate-native-dumpfull`, base `965af0246`): ancestry measured, named pins green, closure still needs the gate run (no code changed)

This round ran NO gate/native job (lane directive: disposition rests on ancestry + named spot checks
only). The Done-when above requires the integrator's full `python3 tools/suite.py native-dumpfull` pass;
no such verdict is recorded on this tree, and the registry entry is a plain job (`mem=module`, `excl`,
`deps=['mojoc']`, in the `native` and `gate` buckets) carrying no expect marker and no disabled marker, so
nothing here measures the job green and the doc stays. Closure cannot be claimed from ancestry plus pins:
the pins cover four consumer classes, not the whole-closure `--dump-full` byte identity.

Ancestry measured on HEAD `965af0246` (`git merge-base --is-ancestor` on each fix commit): every SPLIT
part 8–15 has landed on this tree and its part doc been deleted with it — part8 `*` repeat (str
`906cbec39`, list `48909835a`; `28788199b` is an unlanded parallel variant of the same fix), part9 keyed
min/max and keyed sorted (`aa6d22f09`), part10 dict.get/list.pop (`f634a7b2b`), part11 subscript of a call
result (`95396da8e`), part12 dict subscript with a fresh key (`a298806b3`, `2d6faa16d`), part13
zip/enumerate over a fresh iterable (`2fac06fc4`), part14 fresh slice arg to builtin str methods
(`96bc90646`), part15 fresh assert condition (`4ffcc9f44`). The page-1 SPLIT line still names part11–part15
as if open; that is stale — no part doc exists in this tree — and the landing stack may rewrite the line.

Not on this tree: the scalar-conversion increment `daf668522` (`hash`/`int`/`float` of a fresh string,
`len(<fresh bytes>)`) and the round-2 bytes checkpoint `36610b9c4` with its park record `4c2fc656c` live
only on branch `work/a20by-gir-selfhost-compiled-`; their pins `test_scalar_conv_frees_fresh_operand.py`
and `test_bytes_subscript_concat_frees.py` are absent here. (The the fresh-operand free census (commit history, 2026-12-08)
Status 2026-12-13 describes `daf668522` from that branch's viewpoint; its code is compiled by the compiled
compiler, so its self-host probes remain owed there.)

Named spot checks (the Done-when quick pins), this tree, under `tools/memslot.py --gb 8`: 42 passed
(`test_call_arg_nonescaping_frees.py`, `test_truthiness_frees_fresh_temp.py`,
`test_print_frees_fresh_temp.py`, `test_statement_call_result_free.py`).

Exact remaining, in order:

1. Land the `work/a20by-gir-selfhost-compiled-` increments (or replay `daf668522` + `36610b9c4`) — not this
   lane. Its own owed list (xhard doc, PARKED "Exact remaining" items 2–4): reference-vs-self-hosted
   probes on the pin shapes (`tools/selfhost_probe.py probe`), `test_gimple.py` failure-set vs the
   `b02161c90` baseline worktree, and `python3 tools/suite.py stdlib`. Self-host build #3 itself completed
   (`4c2fc656c` addendum: all touched files compile self-hosted and link).
2. Still-open design-(1) classes after that branch, per its list (loci `mojo/backend_gimple/emit_calls.py`,
   `emit_methods.py`, `emit_exprs.py`, `emit_infra.py`'s `free_fresh_read_operand`, and
   `ownership_destruct.py`'s param/returns-fresh summaries): subscript-of-slice remaining receiver shapes,
   the raise path (b), cross-module methods (a), `analyze_returns_fresh` transitivity, and member/local-derived
   `encode()` receivers (declined by design; leak only).
3. Proving test: `python3 tools/suite.py native-dumpfull` on the integrator's full run (the registered
   `mojoc` dependency builds the self-hosted binary first). PASS -> delete this doc in the same commit and
   run `python3 tools/dangling_doc_refs.py --ratchet`. FAIL -> the `.ci` diff against the reference,
   localized with `tools/selfhost_probe.py` per the xhard doc's method, is the next measurement and this
   doc stays with the new increment named.

No code changed this round.

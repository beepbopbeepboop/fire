SPLIT: CODEGEN_selfhost_stage2_attributeerror_comptimevar_node-part1 (fixed 2026-11-23: an unannotated scalar-literal global is exported as its definer types it, `module_loader._ml_py_literal_ctype`; doc deleted), CODEGEN_selfhost_stage2_attributeerror_comptimevar_node-part3 (fixed 2026-11-23: a module attribute that is itself a module, read as a VALUE, is now resolved through `funcs_shared.module_receiver_ref`; doc deleted), CODEGEN_selfhost_stage2_attributeerror_comptimevar_node-part4 (part 2 landed 2026-11-23 — the alias-qualified global read, `h.CONST` through the accessor — and its doc is gone)

# CODEGEN: the stage2 binary raises `AttributeError: _as_comptimevar_node` on every dump

Found 2026-11-21 while running `make bootstrap` on master plus the stage 5b WordFacts work.
Stage1 (`stage1/fire.ci`) now links and stage2 (`stage2/mojo`) links and starts, but
every `bootstrap-stage2-dumps` job exits 1 with:

    Unhandled exception: AttributeError: _as_comptimevar_node

## Where

- `mojo/middle/comptime.py:85`: `_as_comptimevar_node = _fc._as_comptimevar_node`, where `_fc`
  is the `fire_compiler` module. The comment above it says a field read off a boxed handle
  does not carry the struct, so the module attribute is used instead.
- `fire_compiler.py:4815` defines `_as_comptimevar_node`.
- `mojo/backend_gimple/emit_funcs.py:32` also imports it by name.
- Introduced by `010f47e2b` (comptime: fold an APPLICATION of a generic comptime alias, 2026-11-17)
  and the `_as_comptimevar_node` helper in `e8a7135b8`.

## Measured

- `bootstrap-stage2-dumps:v.mojo`, `abfulltest_leaf.mojo`, `bootstrap-validate.mojo` and others fail
  at 1-2 s with the message above.
- Not yet checked: whether this fails on master before the WordFacts work. Run
  `make bootstrap` on a worktree at `010f47e2b^` to decide that.

## Done when

1. **Quick (the pin):**

        python3 tools/memslot.py --gb 8 --label x -- python3 test_codegen_module_alias_function_value.py

   passes. It builds fixture modules through `build_stdlib_dylib.compile_module_to_c` (the per-file
   `do_imports=False` shape), links each with `runtime/fire_runtime.c`, runs it, and compares with
   CPython. It fails on master: a module-alias function VALUE (`f = h.double_it`) lowers to
   `_mojo_dispatch_getattr(NULL, "double_it")`, which raises at run time. The doc's symptom
   (`AttributeError: _as_comptimevar_node` from `_fc._as_comptimevar_node`) has the same shape;
   that link is inferred from the error text, not reproduced end to end.
2. **Full:** `make bootstrap` gets past `bootstrap-stage2-dumps` (stage2 dumps all exit 0), then
   `bootstrap-verify` compares stage1 and stage2 byte for byte. Delete this doc in the same commit
   as the full chain going green. (Quick criterion 1 alone does not close the doc.)

## Status 2026-11-22: the quick pin passes, and the reported AttributeError is
## no longer reachable in the self-host compile

Two independent checks on current master:

1. The pin, exactly as written above --
   `python3 tools/memslot.py --gb 8 --label x --
   python3 test_codegen_module_alias_function_value.py` --
   PASS: "a function VALUE read through a module alias is a real function value
   in the per-file compile (18 shapes)", peak 0.2 GB, child exit 0.
2. The self-host whole-closure compile (`mojoc`, see
   `bugs/hard/GATE_recover_land_remainder.md`) now gets PAST
   `mojo/middle/comptime.py` -- its failure is later, at
   `float8_dtype.py:249` (fixed in `27809e6ef`) and then a `WordFacts`
   reference. So `_fc._as_comptimevar_node` is no longer raised on that path.

Per the doc's own rule this still does NOT close it: the full criterion is
`make bootstrap` getting past `bootstrap-stage2-dumps` and `bootstrap-verify`
matching stage1/stage2 byte for byte. What it does settle is that the specific
reported symptom is gone, and the `from fire_compiler import _as_comptimevar_node`
line is verified rather than unverified.

## Status 2026-11-21

- Upstream has DISABLED `bootstrap-stage1-transitive` and `bootstrap-stage2-cc` on master (their gate docs
  are the switch: the stage1-transitive gate doc was deleted with its fix, the stage2-cc one still lives in `bugs/mid/`). So the
  stage2 dump jobs now run against a PARTIAL `stage1/fire.ci` (604 KB, not the ~135 MB closure). The
  `AttributeError` seen in that run is from the partial stage1, not a measured stage2 fact.
- Tried: `mojo/middle/comptime.py` now `from fire_compiler import _as_comptimevar_node` (as `emit_funcs.py`
  does). Lint and a pydiff repro pass. The bootstrap run did not reach a full stage2, so this is unverified.
  It is NOT committed yet.
- Next: re-enable `bootstrap-stage1-transitive` (delete its doc only when green), regenerate the full closure,
  then rerun the stage2 dumps.

## Status 2026-11-22 (root cause fixed; full chain still open)

- **Root cause (landed on `work/bug-codegen-selfhost-stage2-attributeerr`):** a module-alias member
  read as a VALUE (`f = h.double_it`, `f = h.dt`, a parameter default, a function-scoped import) in
  the per-file `do_imports=False` compile fell to `_mojo_dispatch_getattr` on the NULL module marker,
  which is the fatal `AttributeError`. `_fc._as_comptimevar_node` was exactly such a read. The fix
  is in the lowering: `funcs_shared.register_module_member_function` is the one writer for
  "`<alias>.<member>` is a function of the held module", used by both the call path and the value
  path (`calls_shared._callable_value_symbol`), resolving through one hop walk so a renaming
  re-export gets the definer's symbol.
- **Quick test, measured:** `test_codegen_module_alias_function_value.py` FAILS on a `git archive`
  snapshot of master (`AttributeError: double_it`, `AttributeError: dt`, `NotImplementedError:
  helper.dt ...`) and PASSES on the branch (6 shapes print CPython's answer).
- **Measured, covering:** `test_link_mode.py` (see the commit report for the count).
- **Not measured here:** the full chain (`bootstrap-stage1-transitive` and `bootstrap-stage2-cc`
  are still disabled upstream, so `stage1/fire.ci` is partial). Criterion 2 is the integrator's to
  run after those two jobs are re-enabled. Until then the doc stays open.
- Master's `comptime.py` already imports `_as_comptimevar_node` directly (`5128d44f3`), so the exact
  `_fc._as_comptimevar_node` read named above is gone from master; the fix covers the general shape
  that produced it.
- Adjacent open shapes (not needed for this doc's criterion 1): a module-alias CALL `h.f(...)` whose
  name a same-named class or local def also holds (fixed 2026-11-22: the CALL spelling is keyed by the
  module-qualified C symbol and pinned by `test_codegen_module_alias_function_value.py`).
  The value, class-body and class-as-value shapes of the same per-file read are fixed (pinned by
  `test_codegen_module_alias_function_value.py`).

## Status 2026-11-23 (fix is on master; only the full chain is open)

- The root-cause fix is on master: `111cf3afa` (CODEGEN: module-qualified CALL `h.f(...)` answers the
  module) and the value path through `funcs_shared.register_module_member_function`. The
  `work/bug-codegen-selfhost-stage2-attributeerr` branch named in the 2026-11-22 entry does not exist
  here; read that entry's branch name as "master" instead.
- Checked at HEAD: `mojo/middle/comptime.py:85` imports `_as_comptimevar_node` by name, and no
  `_fc._as_comptimevar_node` read remains in the compiler. The quick pin
  `python3 test_codegen_module_alias_function_value.py` PASSES (18 shapes, peak 0.2 GB, exit 0).
- Still open: criterion 2 (`make bootstrap` past `bootstrap-stage2-dumps`, then `bootstrap-verify`
  byte-identical). Integrator to run it once `bootstrap-stage1-transitive` and `bootstrap-stage2-cc`
  are re-enabled. Delete this doc in the commit where that chain goes green.

## Status 2026-12-01: the dumps corpus audited on a current self-hosted binary

Criterion 1 (the stage2 dumps) measured directly, with a binary built from this
tree by the reference compiler — which is what `stage2/mojo` is, since
`stage1/fire.ci` is itself a reference-compiled closure. The 35 inputs of
`tools/suite.py::BOOTSTRAP_INPUTS`, run as the fanout runs them
(`./mojo --dump ../{file}`, reject `mojo_unsupported_iter|unavailable in
compiled mode`):

    33 ok, 1 slow (myinterpreter.py: > 420 s), 1 crashing

The crash was `fire_compiler.py`, and its root is NOT the module-alias read this
doc is about — it is the parser's implicit-tuple reassignment join:

    def f(node):
        yield 1, 2

crashed the `.ast` dump with SIGSEGV in `_mojo_repr_list`. `_parse_yield_expr`
did `val = self._parse_expr(0)` (an opaque box, int64_t) and then
`val = TupleExpr(elements=..., line=val.line, col=val.col)`; the join types the
local `TupleExpr *`, so the two reads went through that layout and the emitted
node carried a corrupt `elements` list. Fixed with `_parse_return`'s
documented separate-local pattern, at all four implicit-tuple sites
(`_parse_yield_expr`, `_parse_var_decl` x2, `_parse_type_ann`'s fallback).
Measured after: `yield 1, 2` / `yield node.body, 1` / a comprehension yield all
dump rc=0 with a correct `.ast` and a real `.ci`, and `fire_compiler.py` dumps
rc=0 with a 2 MB `.ast`.

What that exposes, and what is left for criterion 1: `fire_compiler.py`'s `.ci`
is **0 bytes** — the codegen raises `KeyError: 0` (hidden until now behind the
crash; the handler's `traceback.print_exc(file=sys.stderr)` cannot be lowered by
the compiled binary, so only the message survives). A 0-byte `.ci` with exit 0
is exactly the silent shape the dumps fanout's own comment warns about, so
`bootstrap-verify` would compare empty against empty. Next: reproduce that
`KeyError: 0` (print the traceback to stdout in a probe build), fix it, and
`fire_compiler.py`'s dump becomes real.

Criterion 2 (the full chain) is unchanged and remains the integrator's:
this tree carries the stale partial artifacts (`stage1/fire.ci` 604 KB,
no `stage2/mojo`), so it cannot be measured here. The registry has
`bootstrap-verify` and `bootstrap-validate` in `[gate, bootstrap]` with no
`expect=`/`disabled=` marker.

## Status 2026-12-01 (later): the chain behind `fire_compiler.py`'s 0-byte `.ci`

Dumping `fire_compiler.py` with the compiled compiler exposed three defects in
sequence; the first two are fixed and the third is the live one.

1. **SIGSEGV in the `.ast` repr** — the parser's implicit-tuple reassignment
   join (`yield 1, 2`). Fixed (`2688d7764`): a separate local at all four sites
   (`_parse_yield_expr`, `_parse_var_decl` x2, `_parse_type_ann`).
2. **`TypeError: argument is not iterable`** from
   `_gmp_generator_returning_methods`' nested `_mro` closure: a captured dict
   came back as a word, so `name not in _sdef_by` became `mojo_word_contains`.
   Fixed (`db3d2c040`) by hoisting `_mro`/`_find_method` to module level with
   their maps as parameters (lldb: `mojo_word_contains` <-
   `_gmp_generator_returning_methods__mro`).
3. **`KeyError: 0` from `coro._generator_tuple_slots`** — the live blocker.
   lldb: `mojo_dict_subscript_str` <- `_generator_tuple_slots`, and a
   `MOJO_DEBUG` note shows the offending kind is the INTEGER 0:
   `_KIND_TO_SLOT_CTYPE[k]` with `k == 0`. So `_generator_tuple_unify` produced
   a kind of 0, i.e. `_tuple_slot_kind`/`_yield_kind` (or the `_static_env`
   entry it reads) answered an integer where one of 'w'/'i'/'b'/'p'/'d'/None
   was expected.

   A `.get(k, 'int64_t')` fallback was tried and REVERTED: it turns the
   `KeyError` into a compile that proceeds with an erased slot for a value the
   analysis could not classify, and the next thing the binary does on
   `fire_compiler.py` is SIGSEGV deeper in the generator lowering. So the fix
   belongs at the producer of the 0, not at the table lookup. Next round: print
   the element expression and the `_static_env` entry alongside the 0 in
   `_tuple_slot_kind` (a `MOJO_DEBUG` note), find the boxed read, and fix that.

A 0-byte `.ci` with exit 0 is the silent shape the dumps fanout's own comment
warns about, so this must be fixed before criterion 1 can be called met for
`fire_compiler.py` — the other 33 inputs dump real `.ci` files.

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
   `bugs/focus/GATE_recover_land_remainder.md`) now gets PAST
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

## Status 2026-12-13: PARKED (owner directive) — cold-resume state

Parked by owner directive 2026-12-13; work resumes later from this xhard
writeup. Claim `a20c-7-codegen` (registered by the parent for 24h via
`tools/control.py`; NOT released/renewed by this worker). Worktree
`work/a20c-7-codegen`, branch
`work/a20c-7-codegen`, based on master HEAD `cf4aa5a36` at claim time.
This doc was moved `bugs/hard/` -> `bugs/xhard/` in the park commit
(see below); its content above this section is unchanged.

### Commits on this branch (one round, 2026-12-12/13)

- `f2b6d3ad3` CODEGEN stage2 comptimevar: drop duplicate bare-name
  qualified-ctor branch; pin checks dispatch callsites — the only code/test
  commit of this round. 2 files, +39/-31:
  - `mojo/backend_gimple/emit_methods.py`: deleted the 24-line
    `mod.SystemType(...)` qualified-constructor branch in
    `_lower_method_call` (added by `e3c638ebe`, 2026-12-03, no test landed
    with it; `git log -L 5976,6050` over that file shows it). It tested
    only `func.member in gen.struct_field_types` (the TU-wide bare-name
    table), bypassing the `module_member_is_struct` guard that the
    `mod_a.Dialog(...)` branch immediately below it carries (that guard is
    `111cf3afa`'s fix for exactly this shape). The removed branch was a
    subset of the guarded branch except for bypassing the guard.
  - `test_codegen_module_alias_function_value.py`: replaced the
    dynamic-getattr text check (mere co-presence of
    `_mojo_dispatch_getattr` — always present in the prelude — and
    `"double_it"` anywhere in the TU) with a call-site check that resolves
    `_slit_N = "name"` globals and `_tN = _slit_N;` temps and flags only an
    actual `_mojo_dispatch_getattr(...)` call carrying a member name
    (`double_it`/`dt`/`Widget`). Runtime-vs-CPython oracle unchanged.
- Park commit (this doc move + this section only): see `git log` on this
  branch for its hash; subject begins `bugs/xhard:`.

### What landed / measured this round

The doc's named quick pin
(`python3 tools/memslot.py --gb 8 --label a20c-7-codegen -- python3
test_codegen_module_alias_function_value.py`, 18 shapes):

- **On entry HEAD `cf4aa5a36` it FAILED on 2 of 18 shapes**, contradicting
  the 2026-11-23 Status above ("PASSES (18 shapes)"): both are Dec-2026
  regressions landed after that status was written.
  1. `call_class_shadows_module_function` — REAL codegen regression.
     Fixture: `import helper as h; class double_it: pass;
     print(h.double_it(21))`. Generated C called `_alloc_double_it()`
     (the importer's class constructor) and printed a pointer decimal
     (`77419296`, varying per run) instead of `42`. Root cause: the
     `e3c638ebe` branch above, checked before the guarded branch.
  2. `class_attr_local_function_value` — TEXT-ONLY false positive, program
     itself correct. Fixture: local `def double_it`, `class C: f =
     double_it`, `print(C.f(21))`. Generated C stores
     `_funcptr_main_double_it_9f63a2` into `_classattr_C__f` and calls it
     (prints 42), but since `ffe8f6b5d` (2026-12-03, function values carry
     attributes for `functools.wraps`) the store also emits
     `mojo_func_note(word, "double_it")`, i.e. `_slit_10000 = "double_it"`,
     which the old co-presence check read as a dynamic-getattr string.
- **After `f2b6d3ad3`: PASS, 18 shapes** ("a function VALUE read through a
  module alias is a real function value in the per-file compile (18
  shapes); each program runs and prints CPython's answer"), peak 0.2 GB,
  via the memslot-wrapped command above. Probe of the call-shadow fixture
  after the fix: C now reads `extern int64_t helper_double_it_9f63a2
  (int64_t x); /* from helper */` and `_t1 = helper_double_it_9f63a2
  (_t2);` — the module-qualified symbol, no `_alloc_double_it()`.
- Background `mojoc` build (`python3 tools/suite.py -j1 mojoc`, started
  2026-12-12 to verify the self-hosted `fire_compiler.py` dump / the
  `KeyError: 0` chain above): **cancelled unverified** — the server
  restarted and the shell reported it cancelled; no `mojoc` artifact was
  produced/confirmed in this worktree by this round. Do not treat any
  self-hosted result as measured.

### Exact remaining items (in order)

1. **Stdlib + targeted verification of `f2b6d3ad3` (not run; parked first).**
   This round touched `mojo/backend_gimple/emit_methods.py`, so per
   CLAUDE.md it owes: `python3 tools/suite.py stdlib` in the worktree
   (exit 0, `U` not grown, dylib skip count not grown — note `stdlib-dylib`
   is currently `disabled=` in the registry, so judge by the syntax step
   and whatever the suite reports), plus targeted runs for the touched
   path: `test_link_mode.py` (module-qualified construction/call shapes,
   incl. the same-bare-name `Dialog` collision cases the guarded branch
   serves), and the gimple suites that exercise `_lower_method_call`
   (`test_gimple.py` / `test_gimple_runner.py` subsets as time allows).
   If stdlib regresses, the first suspect is the deleted branch's only
   non-redundant effect: a genuine `mod.Class(...)` whose struct is
   inlined under a qualified cname such that `_module_member_home(gen,
   ..., 'struct')` (`funcs_shared.py:1812`, via
   `gen._find_struct_home_module`) answers False while the bare name is in
   `struct_field_types`; the fix then is to restore the branch WITH the
   `module_member_is_struct(gen, func.obj.name, func.member)` conjunct
   added, not to restore it bare.
2. **Self-hosted dump measurement (the `KeyError: 0` chain above).**
   Build `mojoc` (`python3 tools/suite.py mojoc`, single job; the job is
   `mem='module'`/excl and CAS-cached by content — our `emit_methods.py`
   change invalidates the fingerprint), then in a scratch dir run
   `./mojoc --dump <worktree>/fire_compiler.py` and check: exit code,
   stderr free of `KeyError`, and `fire_compiler.ci` non-empty (the
   2026-12-01 status's 0-byte `.ci` is the silent shape). Note
   `d50a89fe1` (2026-12-12, already on master at claim time) rewrote
   `_generator_tuple_unify`/`_generator_tuple_slots` in
   `mojo/middle/coro.py` (typed `_ks: str` reads, `''` unknown sentinel)
   for the boxed-kind `KeyError('\x01')`/`KeyError: 0` — so the first
   question on resume is whether that landed fix already clears the dump,
   or the failure has moved. If it persists, follow the 2026-12-01
   instruction: `MOJO_DEBUG` note in `_tuple_slot_kind`
   (`coro.py:1260`) printing the element expression + `_static_env` entry
   when the kind is not a known string, find the boxed read (suspect
   loci if the tuple-slot unify is clean: `emit_c`'s
   `_KIND_CTYPE[kind]` at `coro.py:10623` where `kind` comes from
   `meta_entry.get('value_kind', 'i')` out of a kind-mixed dict, and
   `_lower_one_async`'s `_KIND_CTYPE[kind]` at `coro.py:5640`). Do NOT
   re-land a `.get(k, 'int64_t')` fallback at the lookup — the 2026-12-01
   status records that was tried, reverted (SIGSEGV deeper), and why.
3. **Full criterion 2 (`make bootstrap` past `bootstrap-stage2-dumps`,
   `bootstrap-verify` byte-identical) is NOT met and was not attempted**
   (agent policy: no `make bootstrap`/gate). It is also currently blocked
   upstream independent of this doc: `bootstrap-stage1-transitive` (its
   gate doc was DELETED with its fix) and `bootstrap-stage2-dumps`
   (under `bugs/gate-bootstrap-stage2-dumps.md`) are `disabled=` in
   `tools/suite.py` (the latter's current blockers:
   `myinterpreter.py` segfault history, `fire.py` dump timeout,
   `ownership_destruct.py:1446 names |= n` gcc error at HEAD per its
   2026-12-03 status). Delete THIS doc only in the commit where the full
   chain goes green; the quick pin passing (now restored) does not close
   it, per the doc's own Done-when.
4. On unpark, re-run the pin first (exact command above) to confirm
   `f2b6d3ad3` still lands green on then-current master after the landing
   stack moves it; the two Dec-03 regressions are the kind that recur
   silently because the pin may not be in any suite bucket by that name —
   check `python3 tools/suite.py --list | grep module_alias` on resume
   and, if unregistered, register it (the landing stack owns registry
   regeneration per the park directive; this round did not touch it).

### Blockers / caveats

- Unverified caveats: stdlib suite, `test_link_mode.py`, and any
  self-hosted (`mojoc`/stage2) measurement of `f2b6d3ad3` — none ran.
  The only measured evidence is the pin: FAIL (2 shapes) before, PASS
  (18 shapes) after, both this round on this tree.
- No other files were changed this round; scratch probes live outside
  the worktree under the opencode temp dir (`a20c7/probe.py`,
  `a20c7/case_callshadow`, `a20c7/case_classattr`) and are not committed.
- Tree was otherwise clean at park time apart from the two checkpointed
  files and this doc move.

## Status 2026-12-13 (a20n87 resume): pin + stdlib-syntax green; mojoc itself does not build at HEAD, so the self-hosted dump and criterion 2 remain blocked upstream

Resume lane `a20n87-codegen-selfhost-stage2-attrib`, branch
`work/a20n87-codegen-selfhost-stage2-attrib`. Doc moved back
`bugs/xhard/` -> `bugs/hard/` (`80ffa91ce`, rename only). No code
change this round: the checkpointed fix `f2b6d3ad3` (drop the duplicate
bare-name qualified-ctor branch in `emit_methods._lower_method_call`;
pin checks dispatch callsites) is already an ancestor of HEAD/master,
verified with `git merge-base --is-ancestor f2b6d3ad3 HEAD`.

Measured this round, on this tree:

- **Quick pin PASS (18/18):**
  `python3 tools/memslot.py --gb 8 --label a20n87 -- python3 test_codegen_module_alias_function_value.py`
  -> "a function VALUE read through a module alias is a real function
  value in the per-file compile (18 shapes)", peak 0.3 GB, exit 0.
  The pin is registered (`reg-module-alias-function-value` in the
  `regressions` bucket, per `tools/suite.py --list`), so the
  2026-12-03 regressions the PARKED section feared recurring silently
  are now watched by that registration.
- **`suite stdlib-syntax` PASS:** `python3 tools/suite.py stdlib-syntax`
  -> 1 passed, peak 4.4 GB, exit 0. (`stdlib-dylib` remains
  `disabled=` upstream under its own gate doc; not run.)
- **`suite linkmode` FAIL at HEAD (baseline, not this branch):**
  `python3 tools/suite.py linkmode` -> 6 passed, 60 failed, every
  failure rc=1 with empty stdout, peak 1.1 GB. This branch's only
  commit vs master is the doc rename (`git diff master...HEAD` = the
  doc move only), so this red is the tree's HEAD state, consistent
  with the `mojoc` build failure below. Recorded, not chased here
  (out of this doc's scope).
- **Self-hosted dump NOT measurable: `mojoc` does not build at HEAD.**
  Two attempts:
  1. Manual `memslot --gb 30` build (`fire.py build fire.py -O2 -g0
     -o <abs scratch>/mojoc`): killed by memcap's 20-min wall at
     peak 8.5 GB under heavy machine load (TIME failure, no verdict).
  2. `python3 tools/suite.py mojoc`: FAIL, 1431 s, peak 17.9 GB,
     `make: *** [mojoc] Error 1` — `gcc -fgimple` rejects the
     reference-dumped closure (`expected expression before '('` at
     `fire_compiler.py:10841` et al., `invalid argument to gimple
     call` at `fire_compiler.py:11241` / `myinterpreter.py:5266`,
     `expected expression before '-'` at `gimple_codegen.py:5696`,
     missing `_clscell_*` members in `myinterpreter.py:1504` et al.).
  So there is no self-hosted binary from this tree to run
  `./mojoc --dump fire_compiler.py` with, and whether `d50a89fe1`'s
  typed `_generator_tuple_unify`/`_generator_tuple_slots` rewrite
  cleared the `KeyError: 0` / 0-byte `.ci` chain remains UNVERIFIED.
- Criterion 2 (`make bootstrap` past `bootstrap-stage2-dumps`,
  `bootstrap-verify` byte-identical) is still blocked upstream,
  independent of this doc: `bootstrap-stage2-dumps` is `disabled=`
  in `tools/suite.py` under `bugs/gate-bootstrap-stage2-dumps.md`
  (its 2026-12-13 status: `fire.py` and `myinterpreter.py` still
  fail in the compiled binary). Not attempted here (no gate work).

Exact integrator steps, in order:

1. Land/fix the HEAD `mojoc` gcc-`-fgimple` failures above (reference
   codegen sites), so `python3 tools/suite.py mojoc` goes green;
   the `linkmode` 6/66 red at HEAD is the same tree state and should
   be re-measured after that fix.
2. Build `mojoc` (suite step or `memslot --gb 30` manual build with
   a >20-min memcap allowance), then in a scratch dir run
   `./mojoc --dump <tree>/fire_compiler.py`: require exit 0, stderr
   free of `KeyError`, and a non-empty `fire_compiler.ci`. If
   `KeyError: 0` recurs, follow the 2026-12-01 instruction
   (`MOJO_DEBUG` note in `_tuple_slot_kind`, find the boxed read);
   do NOT re-land a `.get(k, 'int64_t')` fallback at the lookup.
3. Full criterion 2 only via the gate owner once
   `bugs/gate-bootstrap-stage2-dumps.md` clears: `make bootstrap`
   past `bootstrap-stage2-dumps`, then `bootstrap-verify`
   byte-identical stage1 == stage2. Delete this doc only in the
   commit where that chain goes green (the pin passing does not
   close it, per Done-when above).

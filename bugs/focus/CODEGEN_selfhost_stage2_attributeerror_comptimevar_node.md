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
2. The self-host whole-closure compile (`mojoc`, the
   recover-land remainder, fixed by 57470e80b) now gets PAST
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

## Status 2026-12-15 (a20n457 census): every named prerequisite is landed except the a20n446 ec65 fix; the pin is red at HEAD on ec65-owned shapes, the `KeyError: 0` chain is clean on the reference half and unmeasurable on the binary half

Resume lane `a20n457-codegen-selfhost-stage2-attrib`, branch
`work/a20n457-codegen-selfhost-stage2-attrib`, base HEAD `27a0351e1`.
This round is census + reference-half measurement only: no production
code is changed, because the two defects measured below are owned by
lane a20n446 and duplicating its fix here is prohibited. Census
committed first, before any code was touched (none was).

### Ancestry census (every prerequisite the doc names, vs this base)

Verified with `git merge-base --is-ancestor <h> HEAD` this round.
ANCIENT/already-landed (all present at HEAD): `010f47e2b` (comptime
alias fold, the introducer), `e8a7135b8` (`_as_comptimevar_node`
helper origin), `5128d44f3` (master direct import),
`111cf3afa` (module-qualified CALL `h.f(...)`), `ffe8f6b5d`
(function values carry attributes), `2688d7764` (parser separate
locals at the four implicit-tuple sites; verified present, e.g.
`fire_compiler.py` `_parse_yield_expr` builds a separate
`tuple_expr` local), `db3d2c040` (hoist `_mro`/`_find_method`),
`d50a89fe1` (typed `_generator_tuple_unify`/`_generator_tuple_slots`:
verified at `mojo/middle/coro.py:1372-1446`, `''` unknown sentinel,
typed `_ks` reads), `f2b6d3ad3` (drop the duplicate bare-name
qualified-ctor branch in `emit_methods._lower_method_call`; the
guarded `module_member_is_struct(gen, func.obj.name, func.member)`
branch stands at `emit_methods.py:6949-6996`), `e3c638ebe` (origin of
the branch `f2b6d3ad3` deleted — ancestor, branch gone), `27809e6ef`
(`float8_dtype` annotation), `80ffa91ce` (unpark rename). The SPLIT
part1/part3/part4 docs named in line 1 are deleted (fixed
2026-11-23); only this doc matches the stem in `bugs/focus/`.
Code loci re-verified at HEAD lines: `mojo/middle/comptime.py:88`
`from fire_compiler import _as_comptimevar_node` (the only remaining
`_fc._as_comptimevar_node` strings are two comments,
`mojo/middle/funcs_shared.py:1613` and
`mojo/backend_gimple/emit_exprs.py:3780`); definition
`fire_compiler.py:5272`; `emit_funcs.py:33` by-name import;
`mojo/middle/funcs_shared.py:1599`
`register_module_member_function` and `:2704` `module_receiver_ref`.

NOT landed (exists, not an ancestor, verified both ways):
`b563ef100` (a20n446 locus C) and `b1931a1a9` (a20n446 locus E + C
correction) — present only on branch
`work/a20n446-codegen-python-stdlib-closure`. Their stack at the
snapshot used below is merge-base `9c89e4d3f` plus `5fe576079`
(A+B), `b563ef100` (C), `a39b3261e` (D), `b1931a1a9` (E).

### External block, pre-registered verbatim (this doc's binary loci touch it)

gb30 self-host builds are currently LINK-RED on undefined `__mojo_dispatch_*`/`__mojo_repr_*`/`__mojo_elem_repr_*` prelude symbols (referenced from fire.o) — ec65f01d9c merge-resolution regression; mechanism pinned by a20n449/a20n452/a20n453: eaec095e1 added `and not self._extra_no_mangle` to the reflection-dispatch gate at six module_gen.py sites (~31263). Fix commits exist on lane a20n446's branch (b563ef100 + b1931a1a9, not yet landed). Do NOT duplicate that fix; a stage2-AttributeError locus measured through a fresh binary will hit this wall — discriminate reference-half vs binary-half precisely (reference dump DOES emit the definitions; self-hosted build loses them) and land census + all closable loci as committed partial progress with the exact closing sequence (a20n446 lands → sole gb30 build → probe → Done-when → delete doc + ratchet).

At HEAD the six statement sites are `mojo/backend_gimple/module_gen.py`
`:3805, :20098, :21272, :21336, :31263, :31548` (continuation
occurrences at `:20107` and `:21198`), per the a20n452 census in
`the container-repr worklist doc (deleted, closed 2026-12-22)`. `ec65f01d9c` and `eaec095e1` are
both ancestors of HEAD (verified); `b563ef100`/`b1931a1a9` are not.

### Locus 1 — Done-when criterion 1 (the pin): OPEN at HEAD, ec65-owned

Exact command from Done-when, `python3 tools/memslot.py --gb 8
--label a20n457-pin -- python3
test_codegen_module_alias_function_value.py`: **FAIL, 2 of 18
shapes** (peak 0.2 GB, exit 1) — a regression since the 2026-12-13
a20n87 PASS (18/18). The two failures are
`call_unannotated_param_definer_types_from_body` and
`from_import_unannotated_param_definer_types_from_body`
(fixture: `def f(p): for c in p: pass; return 42`, called with
`"abc"`); both die in the built program with
`TypeError: object is not iterable` at `mojo_iter_boxed_list`
called from `helper_f`. The other 16 shapes are not listed failed.

Reference-half cause at HEAD, measured in-process (memslot gb8):
`build_stdlib_dylib.compile_module_to_c` on both fixture modules
emits an EMPTY string-pool constructor — 0
`mojo_str_register(_slit_N)` calls, ctor body `'\n'` only — because
HEAD `_gmp_emit_str_pool_registration` (`module_gen.py`, def at
`:19711`) appends the `__mojo_register_str_pool_<mod>` ctor opener
and immediately `}` with no register loop. That is `b1931a1a9`'s
locus-E defect verbatim at HEAD (the loop it restores from parent2
`b051cb759`).

Discrimination, not a landing proof: the same pin on an archived
`git archive b1931a1a9` snapshot (scratch dir outside the worktree)
PASSES 18/18, peak 0.3 GB, exit 0. Caveat: that snapshot's base is
`9c89e4d3f`, 62 commits behind HEAD, plus the four a20n446 commits —
it proves the pin is green with the a20n446 fixes in tree at that
base, not that a verbatim cherry-pick onto HEAD suffices. Closing
sequence step 2 re-runs the pin at the post-landing base.

Registration: the pin is registered as
`reg-module-alias-function-value` (`tools/suite.py:5860`,
`regressions` bucket), so PARKED item 4 is closed upstream. The pin
passing alone still does not close this doc (Done-when rule).

### Locus 2 — reference vs binary discrimination for the ec65 definitions

Measured this round in-process (memslot gb8, peak 0.1 GB,
`gimple_codegen.compile_to_gimple(do_imports=False)`):

- PLAIN program (no generator): `_mojo_dispatch_getattr` /
  `_is_dataclass` / `_shallow_copy` / `_fields` each have a static
  BODY (1 each) and the register ctor is present. The reference
  emits the definitions for an ordinary TU.
- GEN shape (generator-bearing module: a class plus a `yield`
  function): all four have bodies=0, prototypes only, register ctor
  absent. `compile_module_to_c` on the same shape agrees (bodies=0).
  So the reference half loses the definitions precisely for
  generator-bearing TUs — the `eaec095e1` gate reads the mutated
  `_extra_no_mangle` set (coro registration adds generator body
  names during lowering) — while ordinary TUs emit them. This
  refines, and does not contradict, the pre-registered block above:
  the definitions survive in generator-free TUs and are withheld in
  generator-bearing ones, which is why the monolith/link build
  (every TU that calls them through a generator-bearing module)
  goes link-red while a plain probe does not.

### Locus 3 — the `KeyError: 0` / 0-byte `.ci` chain: reference half CLEAN, binary half unmeasurable

Reference dump measured this round (memslot gb16, peak 0.3 GB,
exit 0, scratch cwd): `python3 <tree>/fire.py --dump
<tree>/fire_compiler.py` → `fire_compiler.ci` 10,061,451 bytes
(non-empty; cf. the binary's historical 0-byte shape),
`fire_compiler.ast` 2,191,171 bytes, no `KeyError` on stderr/log.
So with `d50a89fe1` landed, the reference path no longer reproduces
the chain. In that `.ci` the dispatch symbols are prototype-only
(`_mojo_dispatch_getattr`: 2 declarations, 722 mentions, 0 bodies —
`fire_compiler.py` is generator-bearing, Locus 2), which is the
ec65 gate again, not the tuple-kind chain.

Binary half: a fresh binary from this tree is required to re-run
`./mojo --dump fire_compiler.py` (exit 0, no `KeyError`, non-empty
`.ci`) and the Done-when criterion-2 chain. (Build verdict for this
base: see the addendum appended after the sole gb30 build below.)
If `KeyError: 0` recurs on the binary after the ec65 fix lands,
follow the 2026-12-01 instruction: `MOJO_DEBUG` note in
`_tuple_slot_kind` (`mojo/middle/coro.py:1333` at HEAD) printing the
element expression and `_static_env` entry; suspect loci at HEAD
lines are `emit_c`'s `_KIND_CTYPE[kind]` (`coro.py:6617`),
`_lower_one_async`'s (`coro.py:5640` in the 2026-12-01 numbering;
`_KIND_CTYPE[kind]` reads now at `:6617`, `:11907`, `:12076`). Do
NOT re-land a `.get(k, 'int64_t')` fallback at the lookup (tried,
reverted, SIGSEGV deeper — 2026-12-01 status).

### Locus 4 — PARKED item 1 verification of `f2b6d3ad3`: closed by a20n87, no new code here

`f2b6d3ad3` is an ancestor (above). a20n87 measured the pin PASS
and `suite stdlib-syntax` PASS at its base; `linkmode` was FAIL
6 passed / 60 failed at that HEAD (baseline, recorded there) and
`mojoc` did not build (gcc `-fgimple` rejections). This round
changes no production code, so no new stdlib verdict is owed and
none is claimed; `test_gimple.py` baseline on master is
499 passed / 19 failed (a20n446/ec65-owned) — delta this round is
zero by construction (doc-only commits).

### Locus 5 — Done-when criterion 2 (full bootstrap chain): OPEN, externally blocked, not attempted

`make bootstrap` past `bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical remains the gate owner's (agent policy: no
gate/bootstrap/native here). It is also blocked upstream
independent of this doc: `bootstrap-stage2-dumps` is `disabled=`
in `tools/suite.py` (`:3557`) under
`bugs/gate-bootstrap-stage2-dumps.md`, whose current measured
blockers in the stage2 binary are `fire.py` (`compile_to_gimple
failed: object is not subscriptable`) and `myinterpreter.py`
(`object is not an iterator`). No verdict is claimed for it here.

### Exact closing sequence (in order)

1. Lane a20n446 lands its ec65 fix stack (`5fe576079`, `b563ef100`,
   `a39b3261e`, `b1931a1a9`, rebased as needed) on master. Re-verify
   ancestry against the then-base first; do not duplicate it here.
2. Re-run the pin at the new base (exact Done-when command,
   memslot gb8): must PASS 18/18. Same 2-shape failure ⇒ the
   rebase dropped a locus; stop and bisect the a20n446 stack diff,
   do not patch around it in this doc's lane.
3. Sole gb30 fleet-form build from that tree, absolute out dir, no
   nested memcap, no sibling/CAS binary as proof, no `--no-cache`:
   `tools/memslot.py --gb 30 --minutes 240 -- python3
   tools/selfhost_probe.py build <ABS-out>`. The binary must appear
   as `<ABS-out>/mojo_selfhost`; the `__mojo_dispatch_*` link family
   ⇒ fix not landed — stop there.
4. Binary probe: in a scratch dir,
   `<ABS-out>/mojo_selfhost --dump <tree>/fire_compiler.py` must
   exit 0 with no `KeyError` on stderr and a non-empty
   `fire_compiler.ci`; plus `selfhost_probe.py probe <ABS-out>`
   verdicts `identical` (not `DIFFERENT`) on the probe shapes it
   covers. This is the binary clause Done-when criterion 2 needs
   from this lane.
5. Gate owner runs the full chain once
   `bugs/gate-bootstrap-stage2-dumps.md` clears: `make bootstrap`
   past `bootstrap-stage2-dumps`, then `bootstrap-verify`
   byte-identical stage1 == stage2.
6. Only in the commit where step 5 goes green: delete this doc,
   and run `python3 tools/dangling_doc_refs.py --ratchet` to
   exit 0 with zero NEW citations.

Verdict this round: **partial** (census above committed; closable
reference loci measured — pin discrimination, GEN/PLAIN dispatch
discrimination, reference `fire_compiler.py` dump non-empty; binary
and full-chain loci blocked by the pre-registered a20n446/ec65
block and the `gate-bootstrap-stage2-dumps` doc). This doc stays.

### Addendum 2026-12-15 (a20n457): sole gb30 build at this base LINK-RED — binary half unmeasurable, no probe claimed

Sole from-tree fleet-form build (doc-only census commit `20ffe49f4`
on `27a0351e1`, so the code built is exactly `27a0351e1`):
`tools/memslot.py --gb 30 --minutes 240 --label a20n457-build --
python3 tools/selfhost_probe.py build
<abs-worktree>/build/selfhost-a20n457`, no nested memcap, no
sibling/CAS binary as proof, no `--no-cache`. **Exit 1 at link,
peak 15.9 GB, no `mojo_selfhost` produced** (out dir empty; log
`build/selfhost-a20n457-build.log` in this worktree). `ld: symbol(s)
not found for architecture arm64` on 67 unique undefined symbols,
every one referenced from `fire.o`: `__mojo_dispatch_asdict/
fields/getattr/is_dataclass/repr_owned/setattr/shallow_copy`,
`__mojo_generic_elem_repr`, `__mojo_repr_dict/list/set`, and 56
`__mojo_elem_repr_<Node>` symbols (AssignStmt, CallExpr,
FunctionDef, GimpleGen, ...). This is the pre-registered ec65
family verbatim, at this base — identical in shape to a20n452's
(`fbce96c0a`, peak 15.7 GB) and a20n453's measurements. No cas.py
bug is proven or claimed (the build reached the real link stage).

Therefore the `./mojo_selfhost --dump fire_compiler.py` check and
every `selfhost_probe.py probe` `identical` verdict for this doc
remain unmeasured at this base, exactly as Locus 3 above records.
Closing sequence steps 3-4 stand unchanged: a20n446 lands → sole
gb30 build → binary dump/probe `identical` + non-empty `.ci` →
gate-owner bootstrap chain → delete this doc + ratchet. Do not
re-attempt the gb30 build on a pre-a20n446 base; it re-measures
this same link wall.

## Status 2026-12-15 (a20n462): ancestry + pin green at post-ec65 base; gb30 build next

Resume lane `a20n462-codegen-selfhost-stage2-attrib`, branch
`work/a20n462-codegen-selfhost-stage2-attrib`, base HEAD `dc5c085f8`.

Closing-sequence step 1 (ancestry), re-verified with
`git merge-base --is-ancestor <h> HEAD` this round: `b563ef100`
(a20n446 locus C), `b1931a1a9` (locus E + C correction), `f08ffd1dd`
(ec65 fix landing), `5fe576079` (A+B), `a39b3261e` (D), and the
regression origins `ec65f01d9c`/`eaec095e1` are ALL ancestors.

Closing-sequence step 2 (pin), exact Done-when command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py`: **PASS 18/18**
("a function VALUE read through a module alias is a real function
value in the per-file compile (18 shapes)"), peak 0.3 GB, exit 0.
This closes the a20n457 Locus-1 red (FAIL 2/18, empty str-pool ctor)
at the post-landing base; no production code is changed here.

Step 5 precondition checked: `bugs/gate-bootstrap-stage2-dumps.md`
lives in `bugs/` root (NOT `bugs/focus/`), and `bootstrap-stage2-dumps`
is still `disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` at this base (its 2026-12-13 status: `fire.py`
`object is not subscriptable`, `myinterpreter.py` `object is not an
iterator` in the stage2 binary). Per the lane directive, that single
gate-owner clause is recorded as the external remainder if steps
3-4 pass; this doc is NOT deleted until Done-when criterion 2
(the full bootstrap chain) is met per the doc's own terms.

Next, in order: (3) sole gb30 fleet-form build
`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>` (no nested memcap, no
sibling/CAS binary as proof, no `--no-cache`); (4) binary dump of
`fire_compiler.py` (exit 0, no `KeyError`, non-empty `.ci`) +
`selfhost_probe.py probe` `identical` verdicts + reference
`--dump fire_compiler.py` exit 0 sanity.

### Addendum 2026-12-15 (a20n462 build round): sole gb30 build FAILS at gcc compile on the conflicting-types family — ec65 link family CLEARED, binary half blocked by a NEW named external locus, doc stays

Sole fleet-form build from this tree (bonus: base `dc5c085f8` +
the pin commit above, doc-only delta):
`python3 tools/memslot.py --gb 30 --minutes 240 --label
a20n462-build -- python3 tools/selfhost_probe.py build
<abs-worktree>/build/selfhost-a20n462`, no nested memcap, no
sibling/CAS binary as proof, no `--no-cache`.
**BUILD_RC=1, peak 17.4 GB, no `mojo_selfhost` produced**
(out dir empty; log `build/selfhost-a20n462-build.log` in this
worktree, 610,630 lines).

This is NOT the ec65 link signature — the linker never ran:

- gcc failed compiling the generated whole-closure TU
  (`Compilation failed:` at the log head), so there is no
  undefined-symbol block: the only
  `Undefined symbols:`/`symbol(s) not found for architecture
  arm64: _` hits in the log are source comments
  (`build/selfhost-a20n462-build.log` lines 194203/193471).
  Zero errors name the ec65 dispatch family
  (`__mojo_dispatch_*` etc.): the `f08ffd1dd` fix DID clear
  that family on this base (ancestry step 1 above; contrast
  a20n457's addendum: 67 undefined `__mojo_*` symbols at
  link, peak 15.9 GB).
- Instead: **415 `error: conflicting types for ...` lines,
  233 unique symbols** (counted from the log this round),
  every one a first-parameter `GimpleGen *` vs `void *`
  spelling disagreement between a previous declaration and
  a definition. First instance verbatim, IDENTICAL to
  a20n459's first instance:

      mojo/middle/rt_call.py:457:13: error: conflicting types for
      'mojo_backend_gimple_emit_infra__emit_cf_6b5e66'; have
      'void(void *, char *, char *, char *, int64_t)'
      mojo/backend_gimple/emit_resolve.py:84:13: note: previous
      declaration of 'mojo_backend_gimple_emit_infra__emit_cf_6b5e66'
      with type 'void(GimpleGen *, char *, char *, char *, int64_t)'

Corroboration, not a new claim: lane a20n459 measured this
exact wall independently on base `f780077b9` and recorded it
in `the list-literal-spread worklist doc (deleted, closed 2026-12-22)`
(Status 2026-12-15 build round: BUILD_RC=1, peak 17.2 GB,
415 conflicting-types lines, 233 unique symbols, same first
instance) — that Status explicitly named "sibling gb30 builds
a20n461/a20n462 ... corroboration pending". This build is
that corroboration. Its discrimination stands: the mismatch
locus is the prototype/definition self-parameter spelling
machinery (`funcs_shared` home-struct adoption /
`module_gen` prototype emission; candidate introducer
`a39b3261e` locus D, named candidate only, not proven).
No cas.py bug is proven or claimed (build reached real gcc;
no `--no-cache` used). No production code changed in this
lane, so no stdlib/test_gimple delta is owed or claimed.

Reference-half sanity re-measured this round (memslot gb8,
scratch cwd): `python3 <tree>/fire.py --dump
<tree>/fire_compiler.py` → exit 0, peak 0.3 GB,
`fire_compiler.ci` 10,378,453 bytes (non-empty),
`fire_compiler.ast` 2,191,171 bytes, 0 `KeyError` lines in
the log. So Locus 3's reference half stays CLEAN; the binary
half (`./mojo_selfhost --dump fire_compiler.py`, every
`selfhost_probe.py probe` `identical` verdict) remains
unmeasurable — no binary exists from this base.

Verdict this round: **partial** (pin locus closed
18/18 and committed `40d5356c1`; ec65 family discriminated
CLEARED at the build stage; binary locus blocked by the
named external conflicting-types block owned by
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`).
Step 5's gate clause remains separately external under
`bugs/gate-bootstrap-stage2-dumps.md` (bugs/ root, still
`disabled=` in `tools/suite.py`). This doc is NOT deleted:
Done-when criterion 2 (full bootstrap chain) is unmet and
criterion 1's binary half is unmeasured.

Exact closing sequence, updated: (a) the conflicting-types
locus lands on master (owner doc above); re-verify ancestry
against the then-base; (b) re-run the pin (exact Done-when
command, gb8) — must stay 18/18; (c) sole gb30 fleet-form
build, absolute out dir — binary must appear as
`<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts;
(e) gate owner clears `bugs/gate-bootstrap-stage2-dumps.md`
and runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status 2026-12-15 (a20n481): pin 18/18 PASS and reference dump clean at `fe0e2e9a3`; sole gb30 build RED on exactly the 7 `_is_instance` errors — binary half and criterion 2 remain external, doc stays (partial)

Resume lane `a20n481-codegen-selfhost-stage2-attrib`, branch
`work/a20n481-codegen-selfhost-stage2-attrib`, base HEAD `fe0e2e9a3c`.
No production code is changed in this lane (bugs/focus only); this
entry is the closable measurement + the exact remainder.

Ancestry, re-verified with `git merge-base --is-ancestor <h> HEAD`
before the build AND again after it (master had moved to
`f1578972a` by then; the verdicts are unchanged): `f08ffd1dd`
(ec65 fix landing) YES, `c4450e721` (prototype-spelling fix) YES,
`ac0b60267` (a20n470 ctor locus) YES. The `_is_instance` wall fix
`126e6bd29` ("annotate `Interpreter._is_instance` `class_name: str`")
is **NOT** an ancestor of HEAD or of master — it is the sole commit
ahead of master on `work/a20n470-gir-selfhost-compiled-output-d`.
At this base `myinterpreter.py:8110` is still
`def _is_instance(self, obj, class_name):` (unannotated), and
`git diff HEAD..master -- myinterpreter.py` is empty.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py`: **PASS 18/18**,
peak 0.3 GB, exit 0 — unchanged from a20n462.

Sole gb30 fleet-form build from this tree (bonus: base `fe0e2e9a3c`,
doc-only delta; no nested memcap, no sibling/CAS binary as proof,
no `--no-cache`):
`python3 tools/memslot.py --gb 30 --minutes 240 --label
a20n481-build -- python3 tools/selfhost_probe.py build
<abs-worktree>/build/selfhost-a20n481`
(log `build/selfhost-a20n481-build.log` in this worktree,
608,675 lines). **BUILD_RC=1, peak 17.3 GB, no `mojo_selfhost`
produced** (out dir empty). The foreground shell was interrupted
by a server restart mid-build; the build tree itself (memslot →
memcap → `selfhost_probe.py`, identified by exact pid) survived,
was awaited to completion, and was NOT re-run — this remains the
sole build.

Discrimination of the failure, counted from the log this round:
the only gcc diagnostics carrying an absolute worktree path are
**exactly 7**, every one
`passing argument 3 of 'myinterpreter_Interpreter__is_instance'
makes pointer from integer without a cast [-Wint-conversion]` at
`myinterpreter.py:4706` (x2), `:4752`, `:4775` (x3), `:6061` —
the `126e6bd29` wall verbatim. Zero actual conflicting-types
errors (the 3 `conflicting types for` hits are source comments in
the TU) and zero ec65 dispatch-family symbols: both earlier walls
(`c4450e721` prototype spelling, 415 errors at a20n462; ec65 link
family at a20n457) are cleared at this base, and the linker never
ran (`Compilation failed:` at the gcc stage). No cas.py bug is
proven or claimed (build reached real gcc; no `--no-cache` used).

Therefore the binary half — `./mojo_selfhost --dump
fire_compiler.py` exit 0 with no `KeyError` and a non-empty `.ci`,
and every `selfhost_probe.py probe` `identical` verdict — remains
**unmeasured**: no binary exists from this base, and none is
claimed from a sibling build.

Reference half re-measured fresh this round (memslot gb8, scratch
cwd outside the worktree): `python3 <tree>/fire.py --dump
<tree>/fire_compiler.py` → exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,377,174 bytes** (non-empty),
`fire_compiler.ast` 2,191,171 bytes, 0 `KeyError` lines. Locus 3's
reference half stays CLEAN at `fe0e2e9a3c`.

Gate clause (criterion 2), checked without editing anything
outside `bugs/focus/`: `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py:3606`, and that doc (bugs/ root) still records
its 2026-12-13 blockers (`fire.py`: `object is not subscriptable`;
`myinterpreter.py`: `object is not an iterator` in the stage2
binary). Criterion 2 is therefore still externally gated, exactly
as a20n462 recorded; no verdict is claimed for it here.

Verdict this round: **partial** (pin locus closed 18/18,
reference-half locus clean and fresh, both earlier build walls
discriminated CLEARED; binary locus blocked by the named external
`_is_instance` locus `126e6bd29`, gate-owned by lane a20n470).
This doc is NOT deleted: Done-when criterion 2 (full bootstrap
chain past `bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical) is unmet and criterion 1's binary half is
unmeasured. No production code changed, so no stdlib/`test_gimple`
delta is owed or claimed.

Exact closing sequence, updated: (a) `126e6bd29` (or its landed
equivalent) lands on master; re-verify ancestry against the
then-base first — do not duplicate `class_name: str` here;
(b) re-run the pin (exact Done-when command, gb8) — must stay
18/18; (c) sole gb30 fleet-form build, absolute out dir — binary
must appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`, plus
`selfhost_probe.py probe` `identical` verdicts; (e) gate owner
clears `bugs/gate-bootstrap-stage2-dumps.md` and runs
`make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this doc
in the same commit and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status 2026-12-15 (a20n489): all four build walls CLEARED at ancestry+link (sole gb30 rc0, peak 20.0 GB) and pin/reference stay green, but the linked binary compiles NOTHING (`_fwg_children` family) — probe corpus 0/18 identical, binary `fire_compiler.py` dump rc1 with no `.ci`; criterion 2 still gate-disabled; doc stays (partial)

Resume lane `a20n489-codegen-selfhost-stage2-attrib`, branch
`work/a20n489-codegen-selfhost-stage2-attrib`, base HEAD
`f1e74b1f8177b59fad6fbdda8d798b50be2feee1` (= master at claim).
No production code is changed in this lane (bugs/focus only);
this entry is the closable measurement + the exact remainder.

Ancestry, re-verified with `git merge-base --is-ancestor <h> HEAD`
before the build: `f08ffd1dd` (ec65) YES, `c4450e721`
(prototype spelling) YES, `ac0b60267` (ctor locus) YES,
`126e6bd29` (`_is_instance` `class_name: str`) YES, and the
landing merge `c9de66bc4` YES. The annotation is present at
`myinterpreter.py:8119`. Closing-sequence steps (a) of a20n481
is therefore done; do not duplicate it here.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label a20n489-pin -- python3
test_codegen_module_alias_function_value.py`: **PASS 18/18**,
peak 0.3 GB, exit 0 — unchanged from a20n481.

Sole gb30 fleet-form build from this tree (no nested memcap, no
sibling/CAS binary as proof, no `--no-cache`):
`python3 tools/memslot.py --gb 30 --minutes 240 --label
a20n489-build -- python3 tools/selfhost_probe.py build
<abs-worktree>/build/selfhost-a20n489`
(log `build/selfhost-a20n489-build.log` in this worktree).
**BUILD_RC=0, peak 20.0 GB, `mojo_selfhost` produced**
(21 MB). The linker ran and succeeded: steps (a)-(c) of the
a20n481 sequence are closed at this base — contrast a20n462
(415 conflicting-types, linker never ran), a20n481 (exactly 7
`_is_instance` errors at gcc), a20n457 (67 undefined ec65
symbols at link). No cas.py bug is proven or claimed (build
reached real gcc/link; no `--no-cache` used).

Binary half, measured on that sole binary — **RED, not
identical**:

- Binary dump: `mojo_selfhost --dump <tree>/fire_compiler.py`
  (memslot gb8, scratch cwd): **rc=1, peak 0.3 GB**,
  `compile_to_gimple failed: ` (blank message) then
  `traceback.print_exc: module 'traceback' is not compiled
  into this binary` / `Unhandled exception:
  NotImplementedError: traceback.print_exc...`. **No
  `fire_compiler.ci` produced** (only `fire_compiler.ast`
  2,191,211 bytes and `fire_compiler.tok` 3,248,471 bytes);
  0 `KeyError` lines literally, but the non-empty-`.ci` /
  exit-0 clause is unmet. On the trivial `print(1)` program
  the same binary's `--dump` names the underlying failure:
  `compile_to_gimple failed: _fwg_children`.
- Probe corpus: `python3 tools/memslot.py --gb 8 --label
  a20n489-probe -- python3 tools/selfhost_probe.py probe
  <abs-out> corpus` (log `build/selfhost-a20n489-probe.log`):
  **PROBE_RC=1, 0 identical / 18 DIFFERENT** (peak 0.1 GB).
  Verbatim stderr classes: 4x `AttributeError: _fwg_children`
  (m1/m2/m4/m7; stack `GimpleGen_gen_module + 140` on the
  trivial re-run, deterministic over 3 runs, `--dump-full`
  rc=1), 12x `TypeError: object of type 'int' has no len()`,
  1x `AttributeError: kind` (m3), 1x q4 rc=139
  `BACKTRACE signal=11 ... mojo_tsolve_solve__Solver_run`.
  So the linked binary currently compiles no program at all,
  trivial included — this is not a probe-shape divergence.

Discrimination: the four named build/link walls are CLEARED
(above), but a compiled-output locus is OPEN and precedes
every probe verdict. Candidate locus, measured at HEAD but
NOT root-caused or fixed in this lane:
`mojo/backend_gimple/module_gen.py:18535`
(`_gmp_seed_global_dict_read_records`:
`_gex_gdr_children = _gex_gdr._fwg_children` — a
function-scoped module-alias member VALUE read taken from
`emit_exprs`, whose definition is at
`mojo/backend_gimple/emit_exprs.py:7563`; a call-form sibling
read stands at `module_gen.py:18691`). Candidate introducer
by `git log -S _fwg_children` on those files: `4766b6f51`
(the global-dict-read seed) — candidate only, not proven.
This contradicts a20n470's "probes identical / corpus 18/18"
on its pre-merge base `63123f506`: the landing merge
`c9de66bc4` brought 92 files of master (`91944e3ef..c9de66bc4`
diff) that base did not have, `_fwg_children`'s seed walker
among them, and no lane had re-measured probes on the merged
tree until this round. The `TypeError: int has no len()`,
`AttributeError: kind`, and q4 segfault shapes above are
recorded verbatim and unattributed here (separate or
downstream of the `_fwg_children` locus is for its owner to
discriminate). Owner doc for compiled-output probe identity:
the fresh-operand free census (commit history, 2026-12-08) (its
last Status is a20n470's, pre-merge-base probes) — not edited
in this lane.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd): `python3 <tree>/fire.py --dump
<tree>/fire_compiler.py` → exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,374,719 bytes** (non-empty),
`fire_compiler.ast` 2,191,171 bytes, 0 `KeyError` lines.
Locus 3's reference half stays CLEAN at `f1e74b1f8`.

Gate clause (criterion 2), checked without editing anything
outside `bugs/focus/`: `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py:3608`, and that doc (bugs/ root) still
records its 2026-12-13 blockers (`fire.py`:
`object is not subscriptable`; `myinterpreter.py`:
`object is not an iterator` in the stage2 binary).
Criterion 2 is therefore still externally gated, exactly as
a20n481 recorded; no verdict is claimed for it here. Note
`fire_compiler.py` is itself a `BOOTSTRAP_INPUTS` item
(`tools/suite.py:258,339`), so this round's binary-dump red
is inside that fanout's scope, not a side shape.

Verdict this round: **partial** (ancestry step (a) closed,
pin 18/18, sole gb30 build links rc0 at peak 20.0 GB —
ec65 / prototype / ctor / `_is_instance` families all
discriminated CLEARED at the build stage; reference dump
clean and fresh). This doc is NOT deleted: Done-when
criterion 2 (full bootstrap chain past
`bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical) is unmet, criterion 1's binary half is
measured RED (0/18 identical, no `.ci` from the binary dump),
and the gate clause remains disabled. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
`_fwg_children` locus (and, if separate, the `int has no
len()` / `kind` / q4 shapes) lands on master under its owner
doc above; re-verify ancestry against the then-base first —
do not duplicate a fix for `module_gen.py:18535` here;
(b) re-run the pin (exact Done-when command, gb8) — must stay
18/18, plus the trivial ladder (`print(1)` `--dump-full`
rc=0) on the new binary; (c) sole gb30 fleet-form build,
absolute out dir — binary must appear as
`<ABS-out>/mojo_selfhost` (already true this round; redo it
after (a), do not reuse this round's binary as proof);
(d) binary `--dump fire_compiler.py` exit 0 + no `KeyError`
+ non-empty `.ci`, plus `selfhost_probe.py probe` `identical`
verdicts; (e) gate owner clears
`bugs/gate-bootstrap-stage2-dumps.md` and runs
`make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status 2026-12-15 (a20n507): compiled-binary walls re-checked on master `c03e7d778` and STAND (emit_loops x13 zero commits since `b44d5772e`; int-len fixed4 verdict owed, sibling gb30 live in the a20n493 lane, untouched); `_mojo_dup` CLEARED; pin PASS 20 shapes + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n507-codegen-selfhost-stage2-attrib`, branch
`work/a20n507-codegen-selfhost-stage2-attrib`, base HEAD
`c03e7d778c931a520b5998fdc1a6cbbe511ab647` (= `master` at claim,
and unchanged at the pre-decision re-check). No production code
is changed in this lane (bugs/focus only).

Ancestry checks first, with `git merge-base --is-ancestor <h>
HEAD`, repeated immediately before the build decision (verdicts
unchanged; also `HEAD == master` both times):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- a20n493 compiled-output loci ALL landed as ancestry:
  `1bc63a1c6` (locus1, `_fwg_children` seed) YES, `38352a9bb`
  (locus2) YES, `576045936` (locus3, int-len) YES, `85bff83a3`
  (locus4) YES, `dee12e47b` (interim) YES.
- a20n493 follow-ons: **none**. Branch tip is still
  `85bff83a32fb0f3932db5acb9ca5b6fd4332769f`;
  `git log 85bff83a3..work/a20n493-gir-selfhost-compiled-output-d`
  is empty, and the tip is 0-ahead of HEAD/master.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..HEAD` (count 0, re-checked pre-decision), so the
  wall STANDS unaddressed on master; lane a20n493 owns it.
- int-len fixed-rebuild binary verdict: **still OWED, not
  cleared**. In the a20n493 worktree
  (`/Users/mrs/net/chatgpt/claude/a20-a20n493-gir-selfhost-compiled-output-d`,
  clean at `85bff83a3`): `build/selfhost-a20n493-fixed4/` is
  EMPTY (total 0) and `build/selfhost-a20n493-fixed4-build.log`
  is still 2 lines (memslot-wait line + memcap header only, no
  binary, no verdict) — identical to the a20n505/a20n506
  measurement. New this round: that fixed4 gb30 build is LIVE
  in that lane (identified by `ps` at 13:40-13:41 PST,
  elapsed ~22 min: memslot/memcap/`selfhost_probe.py build`
  pids in that worktree's tree, high CPU/RSS). It was NOT
  killed, waited on, or claimed here (exact-pid rule; another
  lane's work), and its eventual verdict is not a master-tree
  verdict until recorded as such. The fixed3 binary there
  remains pre-locus4 (a20n506 reading), not proof.

Per the brief and the a20n489 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and stand by ancestry,
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n507-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. The
brief's "18/18 expected" is superseded by the pin's growth
18->20 in a20n493 locus1 (`1bc63a1c6`); 20/20 is the current
green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.4 GB,
`fire_compiler.ci` **10,652,385 bytes** (non-empty),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines. Locus 3's reference half
stays CLEAN at `c03e7d778` (size grew from a20n489's
10,374,719 B as master moved). Binary half remains
unmeasured from this base: no binary was built here, and no
sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and the
four a20n493 loci discriminated landed at ancestry; binary
locus blocked by the standing emit_loops x13 wall and the
owed int-len fixed-rebuild verdict, gate clause still
disabled). This doc is NOT deleted: Done-when criterion 2
(full bootstrap chain) is unmet and criterion 1's binary half
is unmeasured. No production code changed, so no
stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the int-len fixed-rebuild (fixed4 or
successor) binary verdict recorded on a master tree;
re-verify ancestry against the then-base first, do not
duplicate fixes here; (b) re-run the pin (exact Done-when
command, gb8) — must stay green (20/20 at this base), plus
the trivial ladder on the new binary; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n514): walls STAND re-checked on master `61705e74a` (emit_loops x13 zero commits since `b44d5772e`; int-len fixed4 verdict owed, sibling gb30 cc1 live untouched); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n514-codegen-selfhost-stage2-attrib`, branch
`work/a20n514-codegen-selfhost-stage2-attrib`, base HEAD
`61705e74a828fde0f517b4f0aa86f9c1205c5784` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times).
No production code is changed in this lane (bugs/focus only).

Ancestry checks first, with `git merge-base --is-ancestor <h>
HEAD`, repeated immediately before the build decision (verdicts
unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4) and `dee12e47b` (interim).
- a20n493 follow-ons: **none**. Branch tip is still
  `85bff83a32fb0f3932db5acb9ca5b6fd4332769f`;
  `git log 85bff83a3..work/a20n493-gir-selfhost-compiled-output-d`
  is empty (count 0), and the tip is 0-ahead of HEAD/master.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..HEAD` (count 0, re-checked pre-decision) and
  zero in `b44d5772e..work/a20n493-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n493 owns it.
- int-len fixed-rebuild binary verdict: **still OWED, not
  cleared**. In the a20n493 worktree
  (`/Users/mrs/net/chatgpt/claude/a20-a20n493-gir-selfhost-compiled-output-d`):
  `build/selfhost-a20n493-fixed4/` is EMPTY (total 0) and
  `build/selfhost-a20n493-fixed4-build.log` is still 2 lines
  (memslot-wait line + memcap header only, no binary, no
  verdict) — identical to the a20n507 measurement. New this
  round: that fixed4 gb30 build is still LIVE in that lane,
  identified read-only by `ps` (elapsed 43:14 at the last
  measure: bash pid 35565 -> memslot 35578 -> memcap 48282 /
  `selfhost_probe.py build` 48284, RSS 5,789,584 KB -> gcc
  69376 -> cc1 69377, elapsed 16:46, 100% CPU, RSS
  10,118,096 KB, compiling
  `.../tmpg_uac5l5/.fire.build/fire.ci`; cc1 had already
  shown 15:08 elapsed at the first measure). It was NOT
  killed, waited on, or claimed here (exact-pid rule; another
  lane's work), and its eventual verdict is not a master-tree
  verdict until recorded as such. The fixed3 binary there
  remains pre-locus4 (a20n507 reading), not proof.

Per the brief and the a20n507 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and stand by ancestry,
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n514-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,652,385 bytes** (non-empty; same size
as a20n507's fresh measure at `c03e7d778`),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines. Locus 3's reference half
stays CLEAN at `61705e74a`. Binary half remains unmeasured
from this base: no binary was built here, and no sibling/CAS
binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the four a20n493 loci discriminated landed
at ancestry; binary locus blocked by the standing emit_loops
x13 wall and the owed int-len fixed-rebuild verdict, gate
clause still disabled). This doc is NOT deleted: Done-when
criterion 2 (full bootstrap chain) is unmet and criterion 1's
binary half is unmeasured. No production code changed, so no
stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the int-len fixed-rebuild (fixed4 or
successor) binary verdict recorded on a master tree;
re-verify ancestry against the then-base first, do not
duplicate fixes here; (b) re-run the pin (exact Done-when
command, gb8) — must stay green (20/20 at this base), plus
the trivial ladder on the new binary; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n519): walls STAND re-checked on master `0105ae316` (emit_loops x13 zero commits since `b44d5772e`; int-len fixed4 build finished rc0 in the sibling lane during this round but its corpus probe verdict is still owed/recorded by that lane, not a master-tree verdict here); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n519-codegen-selfhost-stage2-attrib`, branch
`work/a20n519-codegen-selfhost-stage2-attrib`, base HEAD
`0105ae3169911fcdaf3c32b5e6f4d277d79af663` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times).
No production code is changed in this lane (bugs/focus only).

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4) and `dee12e47b` (interim).
- a20n493 follow-ons: **none**. Branch tip is still
  `85bff83a32fb0f3932db5acb9ca5b6fd4332769f` — not beyond
  `85bff83a3` (`git log 85bff83a3..work/a20n493-gir-selfhost-compiled-output-d`
  count 0; tip 0-ahead of HEAD/master).
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, re-checked pre-decision) and
  zero in `b44d5772e..work/a20n493-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n493 owns it.
- int-len fixed-rebuild (fixed4): **transitioned during this
  round, verdict still not claimed here**. At the first
  read-only measures this round, in the a20n493 worktree
  (`/Users/mrs/net/chatgpt/claude/a20-a20n493-gir-selfhost-compiled-output-d`,
  tip `85bff83a3`): `build/selfhost-a20n493-fixed4/` was EMPTY
  (total 0) and `build/selfhost-a20n493-fixed4-build.log` was
  still 2 lines (memslot-wait + memcap header only); that gb30
  build was LIVE, identified read-only by `ps` (bash 35565 ->
  memslot 35578 -> memcap 48282 / `selfhost_probe.py build`
  48284, RSS 5,789,584 KB -> gcc-mp-15 69376 compiling
  `.../tmpg_uac5l5/.fire.build/fire.ci`, elapsed 27:55, with
  assembler/clang-cc1as descendants) — identical in shape to
  the a20n514 live-cc1 measure (cc1 69377 then). It was NOT
  killed, waited on, or touched here (read-only ps/log only;
  exact-pid rule; another lane's work). At the pre-decision
  re-check the same log was 5 lines ending
  `memcap: done, peak 17.3 GB ..., child exit 0`, with
  `build/selfhost-a20n493-fixed4/mojo_selfhost` present in
  that sibling lane, and its corpus probe was then LIVE
  (read-only `ps`: memslot gb8 `--label a20n493-fixed4-corpus`
  -> memcap -> `selfhost_probe.py probe ...fixed4`, with a
  `mojo_selfhost --dump-full` child). So the fixed4 *build*
  verdict in that lane is rc0, but the int-len *probe* verdict
  is still owed/recorded by the a20n493 owner lane, and
  neither the sibling binary nor its in-flight probe files
  are claimed here as a master-tree verdict (per a20n507 /
  a20n514). The fixed4 build finishing does not clear the
  emit_loops wall above, which by itself keeps step (a) open.

Per the brief and the a20n514 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n519-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.4 GB,
`fire_compiler.ci` **10,652,385 bytes** (non-empty; same size
as the a20n507/a20n514 fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, no `KeyError` on the run's stderr. Locus 3's
reference half stays CLEAN at `0105ae316`. Binary half remains
unmeasured from this base: no binary was built here, and no
sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the four a20n493 loci discriminated landed
at ancestry, fixed4 sibling build rc0 noted read-only;
binary locus blocked by the standing emit_loops x13 wall and
the still-owed/recorded int-len probe verdict, gate clause
still disabled). This doc is NOT deleted: Done-when
criterion 2 (full bootstrap chain) is unmet and criterion 1's
binary half is unmeasured from this base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the int-len fixed-rebuild (fixed4 or
successor) probe verdict recorded on a master tree;
re-verify ancestry against the then-base first, do not
duplicate fixes here; (b) re-run the pin (exact Done-when
command, gb8) — must stay green (20/20 at this base), plus
the trivial ladder on the new binary; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n525): walls STAND re-checked on master `13977be82` (emit_loops x13 zero commits since `b44d5772e`; n493 tip moved during this round to `f33b2f55b` locus5, 1-ahead not on master, touch set excludes emit_loops, and no fixed4 corpus-verdict commit appears in read-only git log); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n525-codegen-selfhost-stage2-attrib`, branch
`work/a20n525-codegen-selfhost-stage2-attrib`, base HEAD
`13977be828f56b9d9e704d309c3d04995affe0a0` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times).
No production code is changed in this lane (bugs/focus only).
Sibling lane a20n493 was checked read-only via git only this
round — its worktree files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged, see the tip move below):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4) and `dee12e47b` (interim).
- a20n493 branch tip: at the first check this round it was
  still exactly `85bff83a32fb0f3932db5acb9ca5b6fd4332769f`
  (0 beyond `85bff83a3`, 0-ahead of master). At the
  pre-decision re-check — after the pin/reference measures
  below — it had moved during this round to
  `f33b2f55b` (locus5: `_infer_param_types` lookup arms read
  by presence; `mojo/middle/infra_infer.py` +
  `test_infer_param_presence.py` + `tools/suite.py`): 1 commit
  beyond `85bff83a3`, 1-ahead of master, **not** an ancestor of
  master, and its touch set excludes `emit_loops.py`.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n493-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n493 owns it.
- int-len fixed-rebuild (fixed4) corpus verdict: **still OWED
  as a master-tree verdict, not cleared here**. The fixed4
  *build* verdict in the sibling lane is rc0-linked
  (sibling-measured, recorded by a20n519; not re-claimed or
  re-checked here — read-only git only per this lane's brief).
  The only commit beyond `85bff83a3` in read-only git log is
  locus5 `f33b2f55b` above; no fixed4 corpus-probe verdict
  commit is among them, so that verdict remains owed/recorded
  by the a20n493 owner lane and is not a master-tree verdict
  until landed/recorded as such. Locus5 landing alone would
  not clear the separate emit_loops wall in any case.

Per the brief and the a20n519 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n525-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,652,385 bytes** (non-empty; same size
as the a20n507/a20n514/a20n519 fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines. Locus 3's reference half
stays CLEAN at `13977be82`. Binary half remains unmeasured
from this base: no binary was built here, and no sibling/CAS
binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the four a20n493 loci discriminated landed
at ancestry, n493 tip move to locus5 during the round noted
read-only; binary locus blocked by the standing emit_loops
x13 wall and the still-owed int-len/locus5 successor probe
verdict, gate clause still disabled). This doc is NOT
deleted: Done-when criterion 2 (full bootstrap chain) is
unmet and criterion 1's binary half is unmeasured from this
base. No production code changed, so no stdlib/`test_gimple`
delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the int-len fixed-rebuild (fixed4 or
locus5 successor) probe verdict recorded on a master tree;
re-verify ancestry against the then-base first, do not
duplicate fixes here; (b) re-run the pin (exact Done-when
command, gb8) — must stay green (20/20 at this base), plus
the trivial ladder on the new binary; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n530): walls STAND re-checked on master `959f38975` (emit_loops x13 zero commits since `b44d5772e`; n493 tip exactly `f33b2f55b` locus5, zero beyond, 0 unique vs master, no fixed5 corpus-verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n530-codegen-selfhost-stage2-attrib`, branch
`work/a20n530-codegen-selfhost-stage2-attrib`, base HEAD
`959f389751344e1dcfea695114eddcc14f073134` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times).
No production code is changed in this lane (bugs/focus only).
Sibling lane a20n493 was checked read-only via git only this
round — its worktree files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim) and
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim).
- a20n493 branch tip: still exactly
  `f33b2f55b2fe5560fd2124d83bb328f854ba5fa7` (locus5:
  `_infer_param_types` lookup arms read by presence) —
  `git log f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d`
  count 0, and 0-ahead of master (the tip is now an ancestor of
  master, so 0 unique vs master). No follow-on commits beyond
  locus5 in read-only git.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n493-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n493 owns it.
- int-len fixed-rebuild (fixed5 / successor) corpus verdict:
  **still OWED as a master-tree verdict, not cleared here**.
  Read-only git only: no fixed5 corpus-probe verdict commit
  appears on the a20n493 branch (tip is `f33b2f55b` locus5,
  above; `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions, no verdict commit). That verdict
  remains owed/recorded by the a20n493 owner lane and is not a
  master-tree verdict until landed/recorded as such. Locus5
  landing alone would not clear the separate emit_loops wall
  in any case.

Per the brief and the a20n525 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n530-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,652,385 bytes** (non-empty; same size
as the a20n507/a20n514/a20n519/a20n525 fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines. Locus 3's reference half
stays CLEAN at `959f38975`. Binary half remains unmeasured
from this base: no binary was built here, and no sibling/CAS
binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry; binary locus blocked by the standing emit_loops
x13 wall and the still-owed int-len/fixed5 successor probe
verdict, gate clause still disabled). This doc is NOT
deleted: Done-when criterion 2 (full bootstrap chain) is
unmet and criterion 1's binary half is unmeasured from this
base. No production code changed, so no stdlib/`test_gimple`
delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the int-len fixed-rebuild (fixed5 or
successor) probe verdict recorded on a master tree;
re-verify ancestry against the then-base first, do not
duplicate fixes here; (b) re-run the pin (exact Done-when
command, gb8) — must stay green (20/20 at this base), plus
the trivial ladder on the new binary; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n535): walls STAND re-checked on master `df3265f24` (emit_loops x13 zero commits since `b44d5772e`; n493 tip exactly `f33b2f55b` locus5, zero beyond, 0 unique vs master, no fixed5 corpus-verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n535-codegen-selfhost-stage2-attrib`, branch
`work/a20n535-codegen-selfhost-stage2-attrib`, base HEAD
`df3265f2461f585fe834e7a2c40aab2992348ef3` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times).
No production code is changed in this lane (bugs/focus only).
Sibling lane a20n493 was checked read-only via git only this
round — its worktree files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim) and
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim).
- a20n493 branch tip: still exactly
  `f33b2f55b2fe5560fd2124d83bb328f854ba5fa7` (locus5:
  `_infer_param_types` lookup arms read by presence) —
  `git log f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d`
  count 0, and 0-ahead of master (the tip is an ancestor of
  master, so 0 unique vs master). No follow-on commits beyond
  locus5 in read-only git.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n493-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n493 owns it.
- int-len fixed-rebuild (fixed5 / successor) corpus verdict:
  **still OWED as a master-tree verdict, not cleared here**.
  Read-only git only: no fixed5 corpus-probe verdict commit
  appears on the a20n493 branch (tip is `f33b2f55b` locus5,
  above; `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions and the `2f5f7fa28` interim subject
  "fixed5 building", no verdict commit). Per the lane brief the
  fixed5 rebuild is in flight in the a20n493 lane (stdlib U
  delta 0 recorded there, ladder pending) — in any case that
  verdict remains owed/recorded by the a20n493 owner lane and
  is not a master-tree verdict until landed/recorded as such,
  and no sibling tree/process was touched or read as proof
  here. Locus5 landing alone would not clear the separate
  emit_loops wall in any case.

Per the brief and the a20n530 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n535-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,652,385 bytes** (non-empty; same size
as the a20n507/a20n514/a20n519/a20n525/a20n530 fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at `df3265f24`. Binary half remains
unmeasured from this base: no binary was built here, and no
sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry; binary locus blocked by the standing emit_loops
x13 wall and the still-owed int-len/fixed5 successor probe
verdict, gate clause still disabled). This doc is NOT
deleted: Done-when criterion 2 (full bootstrap chain) is
unmet and criterion 1's binary half is unmeasured from this
base. No production code changed, so no stdlib/`test_gimple`
delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the int-len fixed-rebuild (fixed5 or
successor) probe verdict recorded on a master tree;
re-verify ancestry against the then-base first, do not
duplicate fixes here; (b) re-run the pin (exact Done-when
command, gb8) — must stay green (20/20 at this base), plus
the trivial ladder on the new binary; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n540): walls STAND re-checked on master `336356636` (emit_loops x13 zero commits since `b44d5772e`; n493 tip exactly `f33b2f55b` locus5, zero beyond, 0 unique vs master, no fixed5 corpus-verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n540-codegen-selfhost-stage2-attrib`, branch
`work/a20n540-codegen-selfhost-stage2-attrib`, base HEAD
`336356636d1da850dce527792b55f67b276d51f5` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times).
No production code is changed in this lane (bugs/focus only).
Sibling lane a20n493 was checked read-only via git only this
round — its worktree files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim) and
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim).
- a20n493 branch tip: still exactly
  `f33b2f55b2fe5560fd2124d83bb328f854ba5fa7` (locus5:
  `_infer_param_types` lookup arms read by presence) —
  `git log f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d`
  count 0, and 0-ahead of master (the tip is an ancestor of
  master, so 0 unique vs master). No follow-on commits beyond
  locus5 in read-only git; the branch tip is not beyond
  `f33b2f55b`.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n493-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n493 owns it.
- int-len fixed-rebuild (fixed5 / successor) corpus verdict:
  **still OWED as a master-tree verdict, not cleared here**.
  Read-only git only: no fixed5 corpus-probe verdict commit
  appears on the a20n493 branch (tip is `f33b2f55b` locus5,
  above; `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions and the `2f5f7fa28` interim subject
  "fixed5 building", no verdict commit). Per the lane brief the
  fixed5 rebuild is in flight in the a20n493 lane (stdlib U
  delta 0 recorded there, ladder pending) — in any case that
  verdict remains owed/recorded by the a20n493 owner lane and
  is not a master-tree verdict until landed/recorded as such,
  and no sibling tree/process was touched or read as proof
  here. Locus5 landing alone would not clear the separate
  emit_loops wall in any case.

Per the brief and the a20n535 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n540-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.4 GB,
`fire_compiler.ci` **10,652,385 bytes** (non-empty; same size
as the a20n507/a20n514/a20n519/a20n525/a20n530/a20n535 fresh
measures), `fire_compiler.ast` 2,191,171 bytes,
`fire_compiler.tok` 3,248,471 bytes, 0 `KeyError` lines in the
dump log. Locus 3's reference half stays CLEAN at
`336356636`. Binary half remains unmeasured from this base:
no binary was built here, and no sibling/CAS binary is claimed
as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry; binary locus blocked by the standing emit_loops
x13 wall and the still-owed int-len/fixed5 successor probe
verdict, gate clause still disabled). This doc is NOT
deleted: Done-when criterion 2 (full bootstrap chain) is
unmet and criterion 1's binary half is unmeasured from this
base. No production code changed, so no stdlib/`test_gimple`
delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the int-len fixed-rebuild (fixed5 or
successor) probe verdict recorded on a master tree;
re-verify ancestry against the then-base first, do not
duplicate fixes here; (b) re-run the pin (exact Done-when
command, gb8) — must stay green (20/20 at this base), plus
the trivial ladder on the new binary; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n543): walls STAND re-checked on master `ca1272479` (emit_loops x13 zero commits since `b44d5772e`; n493 verdict now RECORDED by `b691a7ea9` landed `ca1272479` but dispositioned RED for this doc — fixed5 corpus 10/18 identical, recount 86/314, remaining BinOp/tsolve/subscriptable families, emit_loops/`_mojo_dup` dispositioned as later-master walls absent at its base); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n543-codegen-selfhost-stage2-attrib`, branch
`work/a20n543-codegen-selfhost-stage2-attrib`, base HEAD
`ca1272479f166f73064014ec8c147a331d00bf7a` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times).
No production code is changed in this lane (bugs/focus only).
Sibling lane a20n493 was checked read-only via git only this
round — its worktree files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim) and
  now `b691a7ea9` (the a20n493 final Status, landed
  `ca1272479`).
- a20n493 tip beyond `f33b2f55b`: **exactly one commit**,
  `b691a7ea9` — a doc-only Status on the owner doc
  the fresh-operand free census (commit history, 2026-12-08)
  (150 insertions, 1 file; `git log f33b2f55b..b691a7ea9` is
  that commit alone). It is an ancestor of HEAD/master (its
  branch name no longer resolves locally; the object is
  contained in master and in the successor lane branch
  `work/a20n542-gir-selfhost-compiled-output-d`, now at
  `ca1272479`). Its touch set excludes `emit_loops.py`.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..b691a7ea9`, so the wall STANDS unaddressed on
  master; lane a20n493/a20n542 owns it.
- int-len/fixed5 corpus verdict: **now RECORDED, and its
  verdict is RED/partial for this doc, not cleared**. `b691a7ea9`
  (landed `ca1272479`) records on its owner doc: fixed5 builds
  rc0 (peak 18.4 GB, base `6181c3fbf`); trivial `print(1)` and
  strings/17, /19, /20 identical; corpus **10/18 identical**
  (m3 m6 m7 o1 o2 o3 o4 q2 q3 q5), 7 rc0-DIFFERENT small (the
  BinOp LEFT-operand-drop class: m1 m2 m4 m5 q1 t5 tc), q4
  SIGSEGV; recount **86 identical / 228 DIFFERENT / 0 refused**
  (314 total; the land subject abbreviates it 86/296).
  Remaining families named there: (1) rc0 BinOp left-drop
  diffs, (2) tsolve NULL-STy q4 segfault (x13 in the recount),
  (3) subscriptable x29 / unpack x3 / `AttributeError: path` x1
  remainders. Crucially for this doc, `b691a7ea9` dispositions
  the emit_loops x13 and `_mojo_dup` walls as **later-master
  walls NOT at its base** (`6181c3fbf` builds linked rc0 five
  times there) that "gate the CURRENT master's binary, not
  this tree's" — so the fixed5 binary is not a master-tree
  verdict at `ca1272479`, and `b691a7ea9` claims **no** binary
  `--dump fire_compiler.py` verdict (exit 0 / no `KeyError` /
  non-empty `.ci`) for this doc's criterion 1 binary half.
  The owed-verdict item from a20n540 is therefore closed as a
  *recorded* verdict whose content keeps closing-sequence
  step (d) (`identical` probes + binary dump) unmet, on top
  of the standing emit_loops wall that blocks any master-tree
  binary build at this base.

Per the brief and the a20n540 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n543-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,608,509 bytes** (non-empty),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at `ca1272479`. Binary half remains
unmeasured from this base: no binary was built here, and no
sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, fixed5 corpus verdict now recorded landed; binary
locus blocked by the standing emit_loops x13 wall AND by the
remaining compiled-output families the recorded fixed5 verdict
dispositions open (BinOp left-drop, tsolve q4, subscriptable/
unpack), gate clause still disabled). This doc is NOT
deleted: Done-when criterion 2 (full bootstrap chain) is
unmet and criterion 1's binary half (binary dump + `identical`
probes) is unmeasured from this base and RED as recorded at
the pre-emit_loops base. No production code changed, so no
stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n552): walls STAND re-checked on master `817fee6c2` (emit_loops x13 zero commits since `b44d5772e`; successor lane a20n542 tip exactly `ca1272479`, zero beyond, 0 unique vs master, compiled-output doc zero commits `ca1272479..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n552-codegen-selfhost-stage2-attrib`, branch
`work/a20n552-codegen-selfhost-stage2-attrib`, base HEAD
`817fee6c24536180b8adad9a6ba263cdd8b1b26c` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim) and
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`).
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is still exactly
  `ca1272479f166f73064014ec8c147a331d00bf7a` — **not beyond
  `ca1272479`** (`git log ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty), and the compiled-output doc has zero commits in
  `ca1272479..master`. No follow-on commits in read-only git.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543: `b691a7ea9` (landed `ca1272479`) records fixed5
  corpus **10/18 identical**, recount **86/314** (86/296 in the
  land subject), remaining BinOp LEFT-operand-drop class, tsolve
  q4 segfault, and subscriptable/unpack remainders, with
  emit_loops/`_mojo_dup` dispositioned as later-master walls
  absent at its `6181c3fbf` base and no binary `--dump
  fire_compiler.py` verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus `b691a7ea9`
  itself — no fixed5+ successor verdict commit, and no commit on
  master or on the a20n542 branch beyond `ca1272479` (above). The
  BinOp-left-drop + q4 remainders therefore remain in a20n542
  scope, and the recorded verdict keeps closing-sequence step
  (d) (`identical` probes + binary dump) unmet on top of the
  standing emit_loops wall.

Per the brief and the a20n543 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n552-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,608,509 bytes** (non-empty; same size
as a20n543's fresh measure at `ca1272479`),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at `817fee6c2`. Binary half remains
unmeasured from this base: no binary was built here, and no
sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip unchanged at `ca1272479`; binary
locus blocked by the standing emit_loops x13 wall AND by the
remaining compiled-output families the recorded fixed5 verdict
dispositions open (BinOp left-drop, tsolve q4, subscriptable/
unpack), gate clause still disabled). This doc is NOT
deleted: Done-when criterion 2 (full bootstrap chain) is
unmet and criterion 1's binary half (binary dump + `identical`
probes) is unmeasured from this base and RED as recorded at
the pre-emit_loops base. No production code changed, so no
stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n557): walls STAND re-checked on master `f05cb699a` (emit_loops x13 zero commits since `b44d5772e`; successor lane a20n542 tip exactly `ca1272479`, zero beyond, 0 unique vs master, compiled-output doc zero commits `ca1272479..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n557-codegen-selfhost-stage2-attrib`, branch
`work/a20n557-codegen-selfhost-stage2-attrib`, base HEAD
`07e6efb28aa337eed86a692980c173e7ea404523` (= `master` at claim;
master had moved to
`f05cb699aadb8e2c794f0ea62ed5700e775496dc` by the pre-decision
re-check — verdicts below are unchanged on both).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim) and
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`).
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is still exactly
  `ca1272479f166f73064014ec8c147a331d00bf7a` — **not beyond
  `ca1272479`** (`git log ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty), and the compiled-output doc has zero commits in
  `ca1272479..master`. No follow-on commits in read-only git.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552: `b691a7ea9` (landed `ca1272479`) records
  fixed5 corpus **10/18 identical**, recount **86/314** (86/296
  in the land subject), remaining BinOp LEFT-operand-drop class,
  tsolve q4 segfault, and subscriptable/unpack remainders, with
  emit_loops/`_mojo_dup` dispositioned as later-master walls
  absent at its `6181c3fbf` base and no binary `--dump
  fire_compiler.py` verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself — no fixed5+ successor verdict commit, and
  no commit on master or on the a20n542 branch beyond
  `ca1272479` (above). The BinOp-left-drop + q4 remainders
  therefore remain in a20n542 scope, and the recorded verdict
  keeps closing-sequence step (d) (`identical` probes + binary
  dump) unmet on top of the standing emit_loops wall.

Per the brief and the a20n552 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n557-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,608,509 bytes** (non-empty; same size
as a20n543's/a20n552's fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at `07e6efb28`. Binary half remains
unmeasured from this base: no binary was built here, and no
sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip unchanged at `ca1272479`; binary
locus blocked by the standing emit_loops x13 wall AND by the
remaining compiled-output families the recorded fixed5 verdict
dispositions open (BinOp left-drop, tsolve q4, subscriptable/
unpack), gate clause still disabled). This doc is NOT
deleted: Done-when criterion 2 (full bootstrap chain) is
unmet and criterion 1's binary half (binary dump + `identical`
probes) is unmeasured from this base and RED as recorded at
the pre-emit_loops base. No production code changed, so no
stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n562): walls STAND re-checked on master `d9f3fc0c8` at claim, moved to `e2ede796b` by the pre-decision re-check (emit_loops x13 zero commits since `b44d5772e`; successor lane a20n542 tip moved during this round from exactly `ca1272479` to `d61a6751a`, 1 beyond, 1 unique vs master, touches emit_calls/emit_infra/emit_stmts only, excludes emit_loops and the compiled-output doc, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n562-codegen-selfhost-stage2-attrib`, branch
`work/a20n562-codegen-selfhost-stage2-attrib`, base HEAD
`d9f3fc0c82e3f934795a772527e4b5787021fa86` (= `master` at claim;
master had moved to
`e2ede796b476f3dc042ccedd54c404b5af8b08c5` by the pre-decision
re-check — the ancestry verdicts below were recomputed against
the `master` ref there and are unchanged on both).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged, see the tip move below):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim) and
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`).
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip at the first check this round was still exactly
  `ca1272479f166f73064014ec8c147a331d00bf7a` — **not beyond
  `ca1272479`** (`git log ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master. At the pre-decision re-check —
  after the pin/reference measures below — it had moved during
  this round to `d61a6751a` ("codegen: factory-result local pin
  reads callee return record; no speculative callee lowering at
  `_lower_call` tail"; `emit_calls.py`, `emit_infra.py`,
  `emit_stmts.py`): 1 commit beyond `ca1272479`, 1-ahead of /
  unique vs master `e2ede796b`, **not** an ancestor of master
  or HEAD, and its touch set excludes `emit_loops.py` and the
  compiled-output doc (zero commits for that doc in
  `ca1272479..master` and in `ca1272479..d61a6751a`).
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`
  (at both tips `ca1272479` and `d61a6751a`), so the wall
  STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557: `b691a7ea9` (landed `ca1272479`)
  records fixed5 corpus **10/18 identical**, recount **86/314**
  (86/296 in the land subject), remaining BinOp
  LEFT-operand-drop class, tsolve q4 segfault, and
  subscriptable/unpack remainders, with emit_loops/`_mojo_dup`
  dispositioned as later-master walls absent at its
  `6181c3fbf` base and no binary `--dump fire_compiler.py`
  verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself — no fixed5+ successor verdict commit;
  the one new a20n542 commit `d61a6751a` above is code-only
  (no doc, no verdict). The BinOp-left-drop + q4 remainders
  therefore remain in a20n542 scope, and the recorded verdict
  keeps closing-sequence step (d) (`identical` probes + binary
  dump) unmet on top of the standing emit_loops wall.

Per the brief and the a20n557 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n562-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,608,509 bytes** (non-empty; same size
as a20n543's/a20n552's/a20n557's fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at `d9f3fc0c8`. Binary half remains
unmeasured from this base: no binary was built here, and no
sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3598`, disabled at
`:3608` — the same lines on master `e2ede796b`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip move to `d61a6751a` during the round
noted read-only; binary locus blocked by the standing
emit_loops x13 wall AND by the remaining compiled-output
families the recorded fixed5 verdict dispositions open (BinOp
left-drop, tsolve q4, subscriptable/unpack), gate clause still
disabled). This doc is NOT deleted: Done-when criterion 2
(full bootstrap chain) is unmet and criterion 1's binary half
(binary dump + `identical` probes) is unmeasured from this
base and RED as recorded at the pre-emit_loops base. No
production code changed, so no stdlib/`test_gimple` delta is
owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n567): walls STAND re-checked on master `e8acd5029` at claim, moved to `41213fef9` by the pre-decision re-check (emit_loops x13 zero commits since `b44d5772e`; successor lane a20n542 tip exactly `0eb929bdb` landed, zero beyond, 0 unique vs master, touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n567-codegen-selfhost-stage2-attrib`, branch
`work/a20n567-codegen-selfhost-stage2-attrib`, base HEAD
`e8acd5029ac7367e351f055f9f6333e0ac4589c4` (= `master` at claim;
master had moved to
`41213fef936e34426b627dcb33f9b923e756a2b7` by the pre-decision
re-check — the ancestry verdicts below were recomputed against
the `master` ref there and are unchanged on both).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and now `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` — **not beyond
  `0eb929bdb`** (`git log 0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty; the tip is an ancestor of master at both
  `e8acd5029` and `41213fef9`), and the compiled-output doc has
  zero commits in `ca1272479..master` and in
  `0eb929bdb..master`. The two landed a20n542 commits beyond
  `ca1272479` are `d61a6751a` (code-only: `emit_calls.py`,
  `emit_infra.py`, `emit_stmts.py`) and `0eb929bdb` (doc-deletes
  of two other docs, both deleted by `0eb929bdb`):
  the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  **neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict**. No follow-on
  commits beyond `0eb929bdb` in read-only git.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks, on both master
  tips) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562: `b691a7ea9` (landed
  `ca1272479`) records fixed5 corpus **10/18 identical**,
  recount **86/314** (86/296 in the land subject), remaining
  BinOp LEFT-operand-drop class, tsolve q4 segfault, and
  subscriptable/unpack remainders, with emit_loops/`_mojo_dup`
  dispositioned as later-master walls absent at its
  `6181c3fbf` base and no binary `--dump fire_compiler.py`
  verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" — no fixed5+ successor verdict commit, and
  no commit on master or on the a20n542 branch beyond
  `0eb929bdb` (above; `d61a6751a`/`0eb929bdb` carry no verdict).
  The BinOp-left-drop + q4 remainders therefore remain in
  a20n542 scope, and the recorded verdict keeps
  closing-sequence step (d) (`identical` probes + binary dump)
  unmet on top of the standing emit_loops wall.

Per the brief and the a20n562 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n567-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.4 GB,
`fire_compiler.ci` **10,535,984 bytes** (non-empty),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at base `e8acd5029` (size differs
from a20n562's 10,608,509 B measure at `d9f3fc0c8` as master
moved). Binary half remains unmeasured from this base: no
binary was built here, and no sibling/CAS binary is claimed
as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3601`, disabled at
`:3611` — the same lines on master `41213fef9`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` landed with 0 beyond /
0 unique and no verdict carried; binary locus blocked by the
standing emit_loops x13 wall AND by the remaining
compiled-output families the recorded fixed5 verdict
dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n572): walls STAND re-checked on master `a166d2ea2` at claim, moved to `d037dfabc` by the pre-decision re-check (emit_loops x13 zero commits since `b44d5772e`; successor lane a20n542 tip exactly `0eb929bdb` landed, zero beyond, 0 unique vs master, touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n572-codegen-selfhost-stage2-attrib`, branch
`work/a20n572-codegen-selfhost-stage2-attrib`, base HEAD
`a166d2ea27a890791edc545a994718484feaef16` (= `master` at claim;
master had moved to
`d037dfabc6762dac1aa9506b0166a6faba9f4173` by the pre-decision
re-check — the ancestry verdicts below were recomputed against
the `master` ref there and are unchanged on both).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` — **not beyond
  `0eb929bdb`** (`git log 0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty; the tip is an ancestor of master at both
  `a166d2ea2` and `d037dfabc`), and the compiled-output doc has
  zero commits in `ca1272479..master` and in
  `0eb929bdb..master`. The two landed a20n542 commits beyond
  `ca1272479` are `d61a6751a` (code-only: `emit_calls.py`,
  `emit_infra.py`, `emit_stmts.py`) and `0eb929bdb` (doc-deletes
  of two other docs, both deleted by `0eb929bdb`):
  the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  **neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict**. No follow-on
  commits beyond `0eb929bdb` in read-only git.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks, on both master
  tips) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562/a20n567: `b691a7ea9` (landed
  `ca1272479`) records fixed5 corpus **10/18 identical**,
  recount **86/314** (86/296 in the land subject), remaining
  BinOp LEFT-operand-drop class, tsolve q4 segfault, and
  subscriptable/unpack remainders, with emit_loops/`_mojo_dup`
  dispositioned as later-master walls absent at its
  `6181c3fbf` base and no binary `--dump fire_compiler.py`
  verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" — no fixed5+ successor verdict commit, and
  no commit on master or on the a20n542 branch beyond
  `0eb929bdb` (above; `d61a6751a`/`0eb929bdb` carry no verdict).
  The BinOp-left-drop + q4 remainders therefore remain in
  a20n542 scope, and the recorded verdict keeps
  closing-sequence step (d) (`identical` probes + binary dump)
  unmet on top of the standing emit_loops wall.

Per the brief and the a20n567 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n572-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.4 GB,
`fire_compiler.ci` **10,535,984 bytes** (non-empty; same size
as a20n567's fresh measure at `e8acd5029`),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at base `a166d2ea2`. Binary half
remains unmeasured from this base: no binary was built here,
and no sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3601`, disabled at
`:3611`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` landed with 0 beyond /
0 unique and no verdict carried; binary locus blocked by the
standing emit_loops x13 wall AND by the remaining
compiled-output families the recorded fixed5 verdict
dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n577): walls STAND re-checked on master `fa4200a9a` (emit_loops x13 zero commits since `b44d5772e`; successor lane a20n542 tip exactly `0eb929bdb` landed, zero beyond, 0 unique vs master, touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n577-codegen-selfhost-stage2-attrib`, branch
`work/a20n577-codegen-selfhost-stage2-attrib`, base HEAD
`fa4200a9a7c27d122db6fcd8330a5a9a6cee985c` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times,
master unchanged between them).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round \u2014 its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` \u2014 **not beyond
  `0eb929bdb`** (`git log 0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty; the tip is an ancestor of master), and the
  compiled-output doc has zero commits in `ca1272479..master`
  and in `0eb929bdb..master`. The two landed a20n542 commits
  beyond `ca1272479` are `d61a6751a` (code-only: `emit_calls.py`,
  `emit_infra.py`, `emit_stmts.py`) and `0eb929bdb`
  (doc-deletes of two other docs, both deleted by `0eb929bdb`):
  the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  **neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict**. No follow-on
  commits beyond `0eb929bdb` in read-only git.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`,
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed \u2014 not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562/a20n567/a20n572: `b691a7ea9`
  (landed `ca1272479`) records fixed5 corpus **10/18 identical**,
  recount **86/314** (86/296 in the land subject), remaining
  BinOp LEFT-operand-drop class, tsolve q4 segfault, and
  subscriptable/unpack remainders, with emit_loops/`_mojo_dup`
  dispositioned as later-master walls absent at its
  `6181c3fbf` base and no binary `--dump fire_compiler.py`
  verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" \u2014 no fixed5+ successor verdict commit, and
  no commit on master or on the a20n542 branch beyond
  `0eb929bdb` (above; `d61a6751a`/`0eb929bdb` carry no verdict).
  The BinOp-left-drop + q4 remainders therefore remain in
  a20n542 scope, and the recorded verdict keeps
  closing-sequence step (d) (`identical` probes + binary dump)
  unmet on top of the standing emit_loops wall.

Per the brief and the a20n572 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n577-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,536,133 bytes** (non-empty),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at base `fa4200a9a` (size differs
from a20n572's 10,535,984 B measure at `a166d2ea2` as master
moved; a first scratch invocation failed rc2 on a relative
memslot path \u2014 this lane's error, no artifact \u2014 and the
successful re-run with absolute paths is the measure above).
Binary half remains unmeasured from this base: no binary was
built here, and no sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3601`, disabled at
`:3611`), and that doc (bugs/ root) still records its
2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` landed with 0 beyond /
0 unique and no verdict carried; binary locus blocked by the
standing emit_loops x13 wall AND by the remaining
compiled-output families the recorded fixed5 verdict
dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs \u2014 concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) \u2014 must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) \u2014 binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n581): walls STAND re-checked on master `e29e545fa` at claim, moved to `9c424ef19` by the pre-decision re-check (emit_loops x13 zero commits since `b44d5772e` on master and on successor tip; successor lane a20n542 tip exactly `0eb929bdb` landed, zero beyond, 0 unique vs master, no NEW commit touching `emit_loops.py` on that branch — the `-> int` annotation fix noted uncommitted/build2-testing at last measure is not a landed commit by git-tip evidence — touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n581-codegen-selfhost-stage2-attrib`, branch
`work/a20n581-codegen-selfhost-stage2-attrib`, base HEAD
`e29e545fa558c4db158f40491fa3a9eff04f1a8d` (= `master` at claim;
master had moved to
`9c424ef19099b06bad5e1deb2ddabaa3854e0155` by the pre-decision
re-check — the ancestry verdicts below were recomputed against
the `master` ref there and are unchanged on both).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` — **not beyond
  `0eb929bdb`** (`git log 0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty; the tip is an ancestor of master at both
  `e29e545fa` and `9c424ef19`), and the compiled-output doc has
  zero commits in `ca1272479..master` and in
  `0eb929bdb..master`. The two landed a20n542 commits beyond
  `ca1272479` are `d61a6751a` (code-only: `emit_calls.py`,
  `emit_infra.py`, `emit_stmts.py`) and `0eb929bdb` (doc-deletes
  of two other docs, both deleted by `0eb929bdb`):
  the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  **neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict**. No follow-on
  commits beyond `0eb929bdb` in read-only git, and in
  particular **no NEW commit on that branch touching
  `emit_loops.py`** (see the wall bullet below) — so the
  `-> int` emit_loops annotation fix that was in-tree
  uncommitted/build2-testing at the last measure is, by
  git-tip evidence, not landed.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks, on both master
  tips) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`
  (and zero in `0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`),
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562/a20n567/a20n572/a20n577:
  `b691a7ea9` (landed `ca1272479`) records fixed5 corpus
  **10/18 identical**, recount **86/314** (86/296 in the land
  subject), remaining BinOp LEFT-operand-drop class, tsolve q4
  segfault, and subscriptable/unpack remainders, with
  emit_loops/`_mojo_dup` dispositioned as later-master walls
  absent at its `6181c3fbf` base and no binary `--dump
  fire_compiler.py` verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" — no fixed5+ successor verdict commit
  (`--grep=fixed6` hits 0), and no commit on master or on the
  a20n542 branch beyond `0eb929bdb` (above; `d61a6751a`/
  `0eb929bdb` carry no verdict). The BinOp-left-drop + q4
  remainders therefore remain in a20n542 scope, and the
  recorded verdict keeps closing-sequence step (d)
  (`identical` probes + binary dump) unmet on top of the
  standing emit_loops wall.

Per the brief and the a20n577 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n581-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,536,133 bytes** (non-empty; same size
as a20n577's fresh measure at `fa4200a9a`),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at base `e29e545fa`. Binary half
remains unmeasured from this base: no binary was built here,
and no sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3601`, disabled at
`:3611` — the same lines on master `9c424ef19`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`: `object is not
subscriptable`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` landed with 0 beyond /
0 unique and no new emit_loops commit or verdict carried;
binary locus blocked by the standing emit_loops x13 wall AND
by the remaining compiled-output families the recorded fixed5
verdict dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n585): walls STAND re-checked on master `4c605e079` at claim, moved to `b6f87cf0e` by the pre-decision re-check (emit_loops x13 zero commits since `b44d5772e` on master and on successor tip; successor lane a20n542 tip exactly `0eb929bdb` landed, zero beyond, 0 unique vs master, no NEW commit touching `emit_loops.py` on that branch — the `-> int` annotation fix noted uncommitted/build2-testing at last measure is not a landed commit by git-tip evidence — touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n585-codegen-selfhost-stage2-attrib`, branch
`work/a20n585-codegen-selfhost-stage2-attrib`, base HEAD
`4c605e079af2e38c93dbe3195d6c37ef9bd2901f` (= `master` at claim;
master had moved to
`b6f87cf0e9023d7edcd1f21b7331b566f2f599a1` by the pre-decision
re-check — the ancestry verdicts below were recomputed against
the `master` ref there and are unchanged on both; 289 commits
in `b44d5772e..master` at claim, 293 at the re-check).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` — **not beyond
  `0eb929bdb`** (`git log 0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty; the tip is an ancestor of master), and the
  compiled-output doc has zero commits in `ca1272479..master`
  and in `0eb929bdb..master`. The two landed a20n542 commits
  beyond `ca1272479` are `d61a6751a` (code-only: `emit_calls.py`,
  `emit_infra.py`, `emit_stmts.py`) and `0eb929bdb`
  (doc-deletes of two other docs, both deleted by `0eb929bdb`):
  the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  **neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict**. No follow-on
  commits beyond `0eb929bdb` in read-only git, and in
  particular **no NEW commit on that branch touching
  `emit_loops.py`** (see the wall bullet below) — so the
  `-> int` emit_loops annotation fix that was in-tree
  uncommitted/build2-testing at the last measure is, by
  git-tip evidence, not landed. Commits since `b44d5772e` on
  the a20n542 tip touching `emit_loops.py`: count 0, checked
  again at the pre-decision re-check.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`
  (and zero in `0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`),
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562/a20n567/a20n572/a20n577/a20n581:
  `b691a7ea9` (landed `ca1272479`) records fixed5 corpus
  **10/18 identical**, recount **86/314** (86/296 in the land
  subject), remaining BinOp LEFT-operand-drop class, tsolve q4
  segfault, and subscriptable/unpack remainders, with
  emit_loops/`_mojo_dup` dispositioned as later-master walls
  absent at its `6181c3fbf` base and no binary `--dump
  fire_compiler.py` verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" — no fixed5+ successor verdict commit
  (`--grep=fixed6` hits 0), and no commit on master or on the
  a20n542 branch beyond `0eb929bdb` (above; `d61a6751a`/
  `0eb929bdb` carry no verdict). The BinOp-left-drop + q4
  remainders therefore remain in a20n542 scope, and the
  recorded verdict keeps closing-sequence step (d)
  (`identical` probes + binary dump) unmet on top of the
  standing emit_loops wall.

Per the brief and the a20n577 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n585-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,536,133 bytes** (non-empty; same size
as a20n577's/a20n581's fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at base `4c605e079`. Binary half
remains unmeasured from this base: no binary was built here,
and no sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3601`, disabled at
`:3611` — the same lines on master `b6f87cf0e`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` landed with 0 beyond /
0 unique and no new emit_loops commit or verdict carried;
binary locus blocked by the standing emit_loops x13 wall AND
by the remaining compiled-output families the recorded fixed5
verdict dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n589): walls STAND re-checked on master `a8cf9671c` (emit_loops x13 zero commits since `b44d5772e` on master and on successor tip; successor lane a20n542 tip exactly `0eb929bdb` landed, zero beyond, 0 unique vs master, no NEW commit touching `emit_loops.py` on that branch — the `-> int` annotation fix noted uncommitted/build2-testing at last measure is not a landed commit by git-tip evidence — touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n589-codegen-selfhost-stage2-attrib`, branch
`work/a20n589-codegen-selfhost-stage2-attrib`, base HEAD
`a8cf9671c10e16fc1258472d3717b1eef37cdac3` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times,
master unchanged between them; 300 commits in
`b44d5772e..master` at both checks).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` — **not beyond
  `0eb929bdb`** (`git log 0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty; the tip is an ancestor of master), and the
  compiled-output doc has zero commits in `ca1272479..master`
  and in `0eb929bdb..master`. The two landed a20n542 commits
  beyond `ca1272479` are `d61a6751a` (code-only: `emit_calls.py`,
  `emit_infra.py`, `emit_stmts.py`) and `0eb929bdb`
  (doc-deletes of two other docs, both deleted by `0eb929bdb`):
  the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  **neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict**. No follow-on
  commits beyond `0eb929bdb` in read-only git, and in
  particular **no NEW commit on that branch touching
  `emit_loops.py`** (see the wall bullet below) — so the
  `-> int` emit_loops annotation fix that was in-tree
  uncommitted/build2-testing at the last measure is, by
  git-tip evidence, not landed. Commits since `b44d5772e` on
  the a20n542 tip touching `emit_loops.py`: count 0, checked
  again at the pre-decision re-check.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`
  (and zero in `0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`),
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562/a20n567/a20n572/a20n577/a20n581/a20n585:
  `b691a7ea9` (landed `ca1272479`) records fixed5 corpus
  **10/18 identical**, recount **86/314** (86/296 in the land
  subject), remaining BinOp LEFT-operand-drop class, tsolve q4
  segfault, and subscriptable/unpack remainders, with
  emit_loops/`_mojo_dup` dispositioned as later-master walls
  absent at its `6181c3fbf` base and no binary `--dump
  fire_compiler.py` verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" — no fixed5+ successor verdict commit
  (`--grep=fixed6` hits 0), and no commit on master or on the
  a20n542 branch beyond `0eb929bdb` (above; `d61a6751a`/
  `0eb929bdb` carry no verdict). The BinOp-left-drop + q4
  remainders therefore remain in a20n542 scope, and the
  recorded verdict keeps closing-sequence step (d)
  (`identical` probes + binary dump) unmet on top of the
  standing emit_loops wall.

Per the brief and the a20n585 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n589-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,536,133 bytes** (non-empty; same size
as a20n577's/a20n581's/a20n585's fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at base `a8cf9671c`. Binary half
remains unmeasured from this base: no binary was built here,
and no sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3601`, disabled at
`:3611` — the same lines on master `a8cf9671c`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` landed with 0 beyond /
0 unique and no new emit_loops commit or verdict carried;
binary locus blocked by the standing emit_loops x13 wall AND
by the remaining compiled-output families the recorded fixed5
verdict dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n594): walls STAND re-checked on master `30bbdeaae` (emit_loops x13 zero commits since `b44d5772e` on master and on successor tip; successor lane a20n542 tip exactly `0eb929bdb` landed, zero beyond, 0 unique vs master, no NEW commit touching `emit_loops.py` on that branch — the `-> int` annotation fix noted uncommitted/build2-testing at last measure is not a landed commit by git-tip evidence — touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n594-codegen-selfhost-stage2-attrib`, branch
`work/a20n594-codegen-selfhost-stage2-attrib`, base HEAD
`30bbdeaae0b07fa8dddea6d8e7b7328d7be25ee0` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times,
master unchanged between them; 314 commits in
`b44d5772e..master` at both checks).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` — **not beyond
  `0eb929bdb`** (`git log 0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty; the tip is an ancestor of master), and the
  compiled-output doc has zero commits in `ca1272479..master`
  and in `0eb929bdb..master`. The two landed a20n542 commits
  beyond `ca1272479` are `d61a6751a` (code-only: `emit_calls.py`,
  `emit_infra.py`, `emit_stmts.py`) and `0eb929bdb`
  (doc-deletes of two other docs, both deleted by `0eb929bdb`):
  the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  **neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict**. No follow-on
  commits beyond `0eb929bdb` in read-only git, and in
  particular **no NEW commit on that branch touching
  `emit_loops.py`** (see the wall bullet below) — so the
  `-> int` emit_loops annotation fix that was in-tree
  uncommitted/build2-testing at the last measure is, by
  git-tip evidence, not landed. Commits since `b44d5772e` on
  the a20n542 tip touching `emit_loops.py`: count 0, checked
  again at the pre-decision re-check.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`
  (and zero in `0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`),
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562/a20n567/a20n572/a20n577/a20n581/a20n585/a20n589:
  `b691a7ea9` (landed `ca1272479`) records fixed5 corpus
  **10/18 identical**, recount **86/314** (86/296 in the land
  subject), remaining BinOp LEFT-operand-drop class, tsolve q4
  segfault, and subscriptable/unpack remainders, with
  emit_loops/`_mojo_dup` dispositioned as later-master walls
  absent at its `6181c3fbf` base and no binary `--dump
  fire_compiler.py` verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" — no fixed5+ successor verdict commit
  (`--grep=fixed6` hits 0), and no commit on master or on the
  a20n542 branch beyond `0eb929bdb` (above; `d61a6751a`/
  `0eb929bdb` carry no verdict). The BinOp-left-drop + q4
  remainders therefore remain in a20n542 scope, and the
  recorded verdict keeps closing-sequence step (d)
  (`identical` probes + binary dump) unmet on top of the
  standing emit_loops wall.

Per the brief and the a20n589 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n594-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,536,133 bytes** (non-empty; same size
as a20n577's/a20n581's/a20n585's/a20n589's fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines in the dump log. Locus 3's
reference half stays CLEAN at base `30bbdeaae`. Binary half
remains unmeasured from this base: no binary was built here,
and no sibling/CAS binary is claimed as proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3602`, disabled at
`:3612` — the same lines on master `30bbdeaae`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` landed with 0 beyond /
0 unique and no new emit_loops commit or verdict carried;
binary locus blocked by the standing emit_loops x13 wall AND
by the remaining compiled-output families the recorded fixed5
verdict dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n598): walls STAND re-checked on master `afc97504a` at claim, moved to `7204a34dd` by the pre-decision re-check (emit_loops x13 zero commits since `b44d5772e` on master and on successor tip; successor lane a20n542 tip exactly `0eb929bdb` landed, zero beyond, 0 unique vs master, no NEW commit touching `emit_loops.py` on that branch — the `-> int` annotation fix noted uncommitted/build2-testing at last measure is not a landed commit by git-tip evidence — touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n598-codegen-selfhost-stage2-attrib`, branch
`work/a20n598-codegen-selfhost-stage2-attrib`, base HEAD
`afc97504a1d5331c36837d5bebb8c40ca5a3663d` (= `master` at claim;
master had moved to
`7204a34dd396eba9e10a8938ee85d8f8dfeb85ac` by the pre-decision
re-check — the ancestry verdicts below were recomputed against
the `master` ref there and are unchanged on both; 325 commits
in `b44d5772e..master` at claim, 327 at the re-check).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` — **not beyond
  `0eb929bdb`** (`git log 0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty; the tip is an ancestor of master), and the
  compiled-output doc has zero commits in `ca1272479..master`
  and in `0eb929bdb..master`. The two landed a20n542 commits
  beyond `ca1272479` are `d61a6751a` (code-only: `emit_calls.py`,
  `emit_infra.py`, `emit_stmts.py`) and `0eb929bdb`
  (doc-deletes of two other docs, both deleted by `0eb929bdb`):
  the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  **neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict**. No follow-on
  commits beyond `0eb929bdb` in read-only git, and in
  particular **no NEW commit on that branch touching
  `emit_loops.py`** (see the wall bullet below) — so the
  `-> int` emit_loops annotation fix that was in-tree
  uncommitted/build2-testing at the last measure is, by
  git-tip evidence, not landed. Commits since `b44d5772e` on
  the a20n542 tip touching `emit_loops.py`: count 0, checked
  again at the pre-decision re-check.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks, on both master
  tips) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`
  (and zero in `0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`),
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562/a20n567/a20n572/a20n577/a20n581/a20n585/a20n589/a20n594:
  `b691a7ea9` (landed `ca1272479`) records fixed5 corpus
  **10/18 identical**, recount **86/314** (86/296 in the land
  subject), remaining BinOp LEFT-operand-drop class, tsolve q4
  segfault, and subscriptable/unpack remainders, with
  emit_loops/`_mojo_dup` dispositioned as later-master walls
  absent at its `6181c3fbf` base and no binary `--dump
  fire_compiler.py` verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" — no fixed5+ successor verdict commit
  (`--grep=fixed6` hits 0), and no commit on master or on the
  a20n542 branch beyond `0eb929bdb` (above; `d61a6751a`/
  `0eb929bdb` carry no verdict). The BinOp-left-drop + q4
  remainders therefore remain in a20n542 scope, and the
  recorded verdict keeps closing-sequence step (d)
  (`identical` probes + binary dump) unmet on top of the
  standing emit_loops wall.

Per the brief and the a20n594 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n598-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,536,133 bytes** (non-empty; same size
as a20n577's/a20n581's/a20n585's/a20n589's/a20n594's fresh
measures), `fire_compiler.ast` 2,191,171 bytes,
`fire_compiler.tok` 3,248,471 bytes, 0 `KeyError` lines in the
dump log. Locus 3's reference half stays CLEAN at base
`afc97504a`. Binary half remains unmeasured from this base: no
binary was built here, and no sibling/CAS binary is claimed as
proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3602`, disabled at
`:3612` — the same lines on master `7204a34dd`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` landed with 0 beyond /
0 unique and no new emit_loops commit or verdict carried;
binary locus blocked by the standing emit_loops x13 wall AND
by the remaining compiled-output families the recorded fixed5
verdict dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n604): walls STAND re-checked on master `6b7292089` (emit_loops x13 zero commits since `b44d5772e` on master and on successor tip; successor lane a20n542 tip exactly `0eb929bdb` landed, zero beyond, 0 unique vs master, no NEW commit touching `emit_loops.py` on that branch — the `-> int` annotation fix noted uncommitted/build2-testing at last measure is not a landed commit by git-tip evidence — touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n604-codegen-selfhost-stage2-attrib`, branch
`work/a20n604-codegen-selfhost-stage2-attrib`, base HEAD
`6b72920897f81383c37d9b3b0a43abef2644d716` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times,
master unchanged between them; 336 commits in
`b44d5772e..master` at both checks).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` — **not beyond
  `0eb929bdb`** (`git log 0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty; the tip is an ancestor of master), and the
  compiled-output doc has zero commits in `ca1272479..master`
  and in `0eb929bdb..master`. The two landed a20n542 commits
  beyond `ca1272479` are `d61a6751a` (code-only: `emit_calls.py`,
  `emit_infra.py`, `emit_stmts.py`) and `0eb929bdb`
  (doc-deletes of two other docs, both deleted by `0eb929bdb`):
  the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  **neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict**. No follow-on
  commits beyond `0eb929bdb` in read-only git, and in
  particular **no NEW commit on that branch touching
  `emit_loops.py`** (see the wall bullet below) — so the
  `-> int` emit_loops annotation fix that was in-tree
  uncommitted/build2-testing at the last measure is, by
  git-tip evidence, not landed (its branch tip is still
  `0eb929bdb` and carries zero `emit_loops.py` commits since
  `b44d5772e`). Commits since `b44d5772e` on
  the a20n542 tip touching `emit_loops.py`: count 0, checked
  again at the pre-decision re-check.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`
  (and zero in `0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`),
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562/a20n567/a20n572/a20n577/a20n581/a20n585/a20n589/a20n594/a20n598:
  `b691a7ea9` (landed `ca1272479`) records fixed5 corpus
  **10/18 identical**, recount **86/314** (86/296 in the land
  subject), remaining BinOp LEFT-operand-drop class, tsolve q4
  segfault, and subscriptable/unpack remainders, with
  emit_loops/`_mojo_dup` dispositioned as later-master walls
  absent at its `6181c3fbf` base and no binary `--dump
  fire_compiler.py` verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" — no fixed5+ successor verdict commit
  (`--grep=fixed6` hits 0), and no commit on master or on the
  a20n542 branch beyond `0eb929bdb` (above; `d61a6751a`/
  `0eb929bdb` carry no verdict). The BinOp-left-drop + q4
  remainders therefore remain in a20n542 scope, and the
  recorded verdict keeps closing-sequence step (d)
  (`identical` probes + binary dump) unmet on top of the
  standing emit_loops wall.

Per the brief and the a20n598 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n604-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,536,133 bytes** (non-empty; same size
as a20n577's/a20n581's/a20n585's/a20n589's/a20n594's/a20n598's
fresh measures), `fire_compiler.ast` 2,191,171 bytes,
`fire_compiler.tok` 3,248,471 bytes, 0 `KeyError` lines in the
dump log. Locus 3's reference half stays CLEAN at base
`6b7292089`. Binary half remains unmeasured from this base: no
binary was built here, and no sibling/CAS binary is claimed as
proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3602`, disabled at
`:3612` — the same lines on master `6b7292089`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` landed with 0 beyond /
0 unique and no new emit_loops commit or verdict carried;
binary locus blocked by the standing emit_loops x13 wall AND
by the remaining compiled-output families the recorded fixed5
verdict dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n609): walls STAND re-checked on master `d4153f7c2` at claim, moved to `52e989302` by the pre-decision re-check (emit_loops x13 zero commits since `b44d5772e` on master and on successor tip; successor lane a20n542 tip exactly `0eb929bdb` landed, zero beyond, 0 unique vs master, no NEW commit touching `emit_loops.py` on that branch — the `-> int` annotation fix noted uncommitted/build2-testing at last measure is not a landed commit by git-tip evidence — touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n609-codegen-selfhost-stage2-attrib`, branch
`work/a20n609-codegen-selfhost-stage2-attrib`, base HEAD
`d4153f7c2f8b3fd5aa5a2aabfb11ce572766750d` (= `master` at claim;
master had moved to
`52e989302879b0c5117ca992f77aa6db12dcd8bc` by the pre-decision
re-check — the a20n608 umbrella doc commits only, touching
neither `emit_loops.py` nor the compiled-output doc — and the
ancestry verdicts below were recomputed against the `master`
ref there and are unchanged on both; 348 commits in
`b44d5772e..master` at claim, 351 at the re-check).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` — **not beyond
  `0eb929bdb`** (`git log 0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`
  count 0), 0-ahead of master (`git log master..work/a20n542-...`
  empty; the tip is an ancestor of master, 172 behind at
  claim), and the compiled-output doc has zero commits in
  `ca1272479..master` and in `0eb929bdb..master`. The two landed
  a20n542 commits beyond `ca1272479` are `d61a6751a` (code-only:
  `emit_calls.py`, `emit_infra.py`, `emit_stmts.py`) and
  `0eb929bdb` (doc-deletes of two other docs, both deleted by
  `0eb929bdb`): the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  **neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict**. No follow-on
  commits beyond `0eb929bdb` in read-only git, and in
  particular **no NEW commit on that branch touching
  `emit_loops.py`** (see the wall bullet below) — so the
  `-> int` emit_loops annotation fix that was in-tree
  uncommitted/build2-testing at the last measure is, by
  git-tip evidence, not landed (its branch tip is still
  `0eb929bdb` and carries zero `emit_loops.py` commits since
  `b44d5772e`). Commits since `b44d5772e` on
  the a20n542 tip touching `emit_loops.py`: count 0, checked
  again at the pre-decision re-check.
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks, on both master
  tips) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`
  (and zero in `0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d`),
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562/a20n567/a20n572/a20n577/a20n581/a20n585/a20n589/a20n594/a20n598/a20n604:
  `b691a7ea9` (landed `ca1272479`) records fixed5 corpus
  **10/18 identical**, recount **86/314** (86/296 in the land
  subject), remaining BinOp LEFT-operand-drop class, tsolve q4
  segfault, and subscriptable/unpack remainders, with
  emit_loops/`_mojo_dup` dispositioned as later-master walls
  absent at its `6181c3fbf` base and no binary `--dump
  fire_compiler.py` verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" — no fixed5+ successor verdict commit
  (`--grep=fixed6` hits 0), and no commit on master or on the
  a20n542 branch beyond `0eb929bdb` (above; `d61a6751a`/
  `0eb929bdb` carry no verdict). The BinOp-left-drop + q4
  remainders therefore remain in a20n542 scope, and the
  recorded verdict keeps closing-sequence step (d)
  (`identical` probes + binary dump) unmet on top of the
  standing emit_loops wall.

Per the brief and the a20n604 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n609-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,536,133 bytes** (non-empty; same size
as a20n577's/a20n581's/a20n585's/a20n589's/a20n594's/a20n598's/
a20n604's fresh measures), `fire_compiler.ast` 2,191,171 bytes,
`fire_compiler.tok` 3,248,471 bytes, 0 `KeyError` lines in the
dump log. Locus 3's reference half stays CLEAN at base
`d4153f7c2`. Binary half remains unmeasured from this base: no
binary was built here, and no sibling/CAS binary is claimed as
proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3602`, disabled at
`:3612` — the same lines on master `52e989302`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` landed with 0 beyond /
0 unique and no new emit_loops commit or verdict carried;
binary locus blocked by the standing emit_loops x13 wall AND
by the remaining compiled-output families the recorded fixed5
verdict dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n614): walls STAND re-checked on master `b2ab9bd4b` at first check, moved to `829953c7a` by the pre-decision re-check (emit_loops x13 zero commits since `b44d5772e` on master; successor lane a20n542 tip was exactly `0eb929bdb` at the first and pre-decision checks, then moved during this round to `dc2381982` (the emit_loops `-> int` fix: 1 beyond `0eb929bdb`, 1 unique vs master, NOT an ancestor of master, so the wall still stands on master; that lane's claimed gb30 rebuild in its commit message is not a master-tree verdict here), touch set of `dc2381982` is `gimple_codegen.py`+`emit_loops.py` and touch sets of `d61a6751a`/`0eb929bdb` exclude emit_loops and the compiled-output doc, compiled-output doc zero commits `ca1272479..master` and `0eb929bdb..master`, no fixed5+ successor verdict commit in read-only git); `_mojo_dup` CLEARED; `_fwg_children` landed; pin PASS 20/20 + reference dump clean fresh; no gb30 burned; doc stays (partial)

Resume lane `a20n614-codegen-selfhost-stage2-attrib`, branch
`work/a20n614-codegen-selfhost-stage2-attrib`, base HEAD
`4155935b444e0212112fd7e4a97d30d1e9ac9869`;
`master` at the first check was
`b2ab9bd4bc517a165ba0109b36062729e4fc7f06` (363 commits in
`b44d5772e..master`), and by the pre-decision re-check it had
moved to
`829953c7a53c4168e8564819c19a21b72a4e4b8a` (365 commits) —
the intervening commits are the a20n615 part4 doc commits
only, touching `the container-repr worklist doc (deleted, closed 2026-12-22)`,
neither `emit_loops.py` nor the compiled-output doc — and
the ancestry verdicts below were recomputed against the
`master` ref there and are unchanged on both.
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry checks first, with `git merge-base --is-ancestor <h>
master` (and HEAD), repeated immediately before the build
decision (verdicts on master unchanged):

- `_mojo_dup` **CLEARED**, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of HEAD/master.
- `_fwg_children` **landed**: `1bc63a1c6` (a20n493 locus1) is an
  ancestor, as are `38352a9bb` (locus2), `576045936` (locus3,
  int-len), `85bff83a3` (locus4), `dee12e47b` (interim),
  `f33b2f55b` (locus5, landed via the `2f5f7fa28` interim),
  `b691a7ea9` (the a20n493 final Status, landed `ca1272479`),
  `d61a6751a` and `0eb929bdb`.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  at the first check and again at the pre-decision re-check the
  tip was exactly
  `0eb929bdb54bd28a5b6491150914d00965434135` — not beyond
  `0eb929bdb` (count 0), 0-ahead of master (the tip was then an
  ancestor of master). At the final pre-commit re-check, after
  the pin/reference measures below, the tip had **moved during
  this round** to
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` ("codegen: pin
  `_gen_for_list` return -> int (emit_loops x13 self-host build
  wall)"): 1 commit beyond `0eb929bdb`, 1 unique vs master
  (`git rev-list --count master..work/a20n542-...` = 1), and
  **NOT an ancestor of master**
  (`git merge-base --is-ancestor dc2381982 master` fails), so
  by ancestry the emit_loops wall **still stands on master**.
  Its touch set is `gimple_codegen.py` + `emit_loops.py` only
  — it does not touch the compiled-output doc and carries no
  fixed5 successor probe verdict; its commit message claims a
  sole gb30 fleet-form rebuild exit 0 (peak 17.3 GB) in that
  lane, which is recorded here read-only from git and is NOT
  claimed here as a master-tree verdict (this lane is
  bugs/focus only and burned no gb30 of its own). The two
  earlier landed a20n542 commits beyond `ca1272479` remain
  `d61a6751a` (code-only: `emit_calls.py`, `emit_infra.py`,
  `emit_stmts.py`) and `0eb929bdb` (doc-deletes of two other
  docs): the chained-str-factory wrong-value bug and the
  int-on-struct dispatch-missing bug (named deleted here);
  neither touches `emit_loops.py` nor the compiled-output
  doc, and neither carries a probe verdict. Commits since
  `b44d5772e` on the a20n542 tip touching `emit_loops.py`:
  count 0 at the first/pre-decision checks, count 1 at the
  final re-check (`dc2381982` alone) — but count still 0 in
  `b44d5772e..master`, which is the wall that matters for
  closing-sequence step (a).
- emit_loops x13 char* wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has **ZERO commits** in
  `b44d5772e..master` (count 0, both checks, on both master
  tips) and zero in
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d`
  at the first/pre-decision checks (count 1 there at the final
  re-check, `dc2381982` alone, not on master — see the bullet
  above),
  so the wall STANDS unaddressed on master; lane a20n542 owns it.
- int-len/fixed5 corpus verdict: **recorded RED at its pre-wall
  base, no successor verdict landed — not cleared**. As recorded
  by a20n543/a20n552/a20n557/a20n562/a20n567/a20n572/a20n577/a20n581/a20n585/a20n589/a20n594/a20n598/a20n604/a20n609:
  `b691a7ea9` (landed `ca1272479`) records fixed5 corpus
  **10/18 identical**, recount **86/314** (86/296 in the land
  subject), remaining BinOp LEFT-operand-drop class, tsolve q4
  segfault, and subscriptable/unpack remainders, with
  emit_loops/`_mojo_dup` dispositioned as later-master walls
  absent at its `6181c3fbf` base and no binary `--dump
  fire_compiler.py` verdict claimed. Read-only git this round:
  `git log --all --grep=fixed5` hits only other lanes'
  census/status mentions of that recorded verdict plus
  `b691a7ea9` itself and the `2f5f7fa28` interim subject
  "fixed5 building" — no fixed5+ successor verdict commit
  (`--grep=fixed6` hits 0), and no successor verdict commit on
  master or on the a20n542 branch (`dc2381982`, above, carries
  a gb30 claim in its message but no fixed5 probe verdict and
  is not on master; `d61a6751a`/`0eb929bdb` carry no verdict
  either). The BinOp-left-drop + q4
  remainders therefore remain in a20n542 scope, and the
  recorded verdict keeps closing-sequence step (d)
  (`identical` probes + binary dump) unmet on top of the
  standing emit_loops wall.

Per the brief and the a20n609 closing sequence, **no gb30
build was burned in this lane**: the walls were re-checked
immediately before the build decision and the emit_loops
wall stands by ancestry (zero commits since `b44d5772e`),
so steps (c)-(d) are not attempted on this base. No
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n614-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the current green expectation (the a20n493 locus1 growth
18->20) and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,536,133 bytes** (non-empty; same size
as a20n577's/a20n581's/a20n585's/a20n589's/a20n594's/a20n598's/
a20n604's/a20n609's fresh measures), `fire_compiler.ast` 2,191,171 bytes,
`fire_compiler.tok` 3,248,471 bytes, 0 `KeyError` lines in the
dump log. Locus 3's reference half stays CLEAN at base
`4155935b4`. Binary half remains unmeasured from this base: no
binary was built here, and no sibling/CAS binary is claimed as
proof.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3602`, disabled at
`:3612` — the same lines on master `829953c7a`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`: `object is not
subscriptable` at `:100`; `myinterpreter.py`: `object is not an
iterator` in the stage2 binary at `:109`). Criterion 2 is
therefore still externally gated; no verdict is claimed for it
here.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green at 20/20,
reference-half locus clean and fresh, `_mojo_dup` and
`_fwg_children` / the five a20n493 loci discriminated landed
at ancestry, a20n542 tip `0eb929bdb` at the first/pre-decision
checks then moved during the round to `dc2381982` (the
emit_loops `-> int` fix, 1 beyond `0eb929bdb`, 1 unique vs
master and not an ancestor of master, with no fixed5 probe
verdict carried — so the wall still stands on master);
binary locus blocked by the standing emit_loops x13 wall AND
by the remaining compiled-output families the recorded fixed5
verdict dispositions open (BinOp left-drop, tsolve q4,
subscriptable/unpack), gate clause still disabled). This doc
is NOT deleted: Done-when criterion 2 (full bootstrap chain)
is unmet and criterion 1's binary half (binary dump +
`identical` probes) is unmeasured from this base and RED as
recorded at the pre-emit_loops base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the compiled-output
loci land on master under their owner docs — concretely an
emit_loops x13 fix AND the remaining fixed5 families (BinOp
left-drop, tsolve q4 segfault, subscriptable/unpack
remainders) with a successor probe verdict recorded on a
master tree; re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay green (20/20 at this
base), plus the trivial ladder on the new binary; (c) sole
gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — binary must
appear as `<ABS-out>/mojo_selfhost`; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts; (e)
gate owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n619): emit_loops x13 fix `dc2381982` LANDED on master (via parent interim `abf8ed030`); pin PASS 20/20, sole gb30 build rc0 peak 19.0 GB and trivial ladder rc0, but binary `fire_compiler.py` dump rc1 with no `.ci` and probe corpus still 10/18 identical (fixed5 RED families verbatim: 7 rc0-DIFFERENT BinOp-left-drop class + q4 rc139 tsolve); criterion-2 gate clause still disabled; doc stays (partial)

Resume lane `a20n619-codegen-selfhost-stage2-attrib`, branch
`work/a20n619-codegen-selfhost-stage2-attrib`, base HEAD
`c0b473824494066b17179827f4a2a7169b5cede6` (= `master` at claim).
Master had moved to
`83d96eed46eb100f115c86b7975a09d25dc3aa8e` by the post-build
re-check (unrelated gate/doc landings; the `disabled=` line for
criterion 2 is unchanged in substance, see the gate clause below).
No production code is changed in this lane (bugs/focus only).

Ancestry, re-verified with `git merge-base --is-ancestor <h> HEAD`
and against `master` FIRST this round (and again after the build):
`dc2381982` ("codegen: pin `_gen_for_list` return -> int
(emit_loops x13 self-host build wall)") YES on both HEAD and
current master — it landed on master via the parent interim
`abf8ed030` ("land: a20n542 interim emit_loops ->int pin (gb30
links rc0 in-lane; lane continues)", same touch set
`gimple_codegen.py` + `mojo/backend_gimple/emit_loops.py`); also
`1bc63a1c6` (`_fwg_children`) and `f08fd5e7d` (`_mojo_dup`, landed
`a7e7ae49a`) remain ancestors. `dc2381982` is the sole
`emit_loops.py` commit in `b44d5772e..master` (count 1, vs count 0
in every prior round), and the sole gb30 build below links rc0 —
so the emit_loops x13 wall is CLEARED at the gcc/link stage at
this base (contrast a20n499's x13 char* diagnostics). Do not
duplicate the fix here.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n619-pin`): **PASS, 20 shapes**, peak 0.3 GB, exit 0.
20/20 is the green expectation and it is met.

Sole gb30 fleet-form build from this tree (base `c0b473824`,
doc-only delta; no nested memcap, no sibling/CAS binary as proof,
no `--no-cache`):
`python3 tools/memslot.py --gb 30 --minutes 240 --label
a20n619-build -- python3 tools/selfhost_probe.py build
<abs-worktree>/build/selfhost-a20n619`
(log `build/selfhost-a20n619-build.log` in this worktree).
**BUILD_RC=0, peak 19.0 GB, `mojo_selfhost` produced** (21 MB).
Closing-sequence step (c) is met at this base as a build; the
binary half (step (d)) is measured RED below. No cas.py bug is
proven or claimed (build reached real gcc/link; no `--no-cache`
used).

Binary half, measured on that sole binary:

- Trivial ladder: `print(1)` `--dump-full` (memslot gb8, scratch
  cwd): **rc=0**, peak 0.0 GB, `t.ci` 31,332 bytes — contrast
  a20n489, where the trivial program died with
  `AttributeError: _fwg_children`.
- Binary dump: `mojo_selfhost --dump <tree>/fire_compiler.py`
  (memslot gb8, scratch cwd): **rc=1, peak 0.1 GB**,
  `compile_to_gimple failed: ` (blank message) then
  `traceback.print_exc: module 'traceback' is not compiled into
  this binary` / `Unhandled exception: NotImplementedError:
  traceback.print_exc...`. **No `fire_compiler.ci` produced**
  (only `fire_compiler.ast` 2,191,211 bytes and
  `fire_compiler.tok` 3,248,471 bytes); 0 `KeyError` lines
  literally, but the exit-0 / non-empty-`.ci` clause is unmet.
- Probe corpus: `python3 tools/memslot.py --gb 8 --label
  a20n619-probe -- python3 tools/selfhost_probe.py probe
  <abs-out> corpus` (log `build/selfhost-a20n619-probe.log`):
  **PROBE_RC=1, 10 identical / 8 DIFFERENT** (peak 0.2 GB).
  Identical verbatim: `m3 m6 m7 o1 o2 o3 o4 q2 q3 q5`.
  DIFFERENT verbatim: `m1 rc=0 (35 diff lines)`, `m2 rc=0 (89)`,
  `m4 rc=0 (80)`, `m5 rc=0 (31)`, `q1 rc=0 (9)`, `t5 rc=0 (15)`,
  `tc rc=0 (103)` — the rc0 BinOp LEFT-operand-drop class per
  the owner doc the fresh-operand free census (commit history, 2026-12-08)
  (its fixed5 Status: same 7 rc0-DIFFERENT with the same diff-line
  counts, "binary drops the BinaryOp LEFT operand in returns");
  and `q4 rc=139 (1469 diff lines)` with
  `BACKTRACE signal=11 ... mojo_tsolve_solve__Solver_run + 1320`
  (the tsolve q4 segfault family). This is the fixed5 RED set
  unchanged: the landed emit_loops pin unblocked the build but
  did not move any probe verdict. Done-when criterion 1's
  binary half needs `identical` probes — **unmet at 10/18**.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,536,133 bytes** (non-empty; same size
as a20n598/a20n604/a20n609/a20n614's fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines. Locus 3's reference half
stays CLEAN at `c0b473824`.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout registration at `:3602`, disabled at
`:3612` — on moved master `83d96eed4` the same registration is at
`:3611`, disabled at `:3621`, checked via
`git show master:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable` at
`:100`; `myinterpreter.py`: `compile_to_gimple failed: object
is not an iterator` at `:109-110`). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here, and
no gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (step (a)'s emit_loops half
closed by ancestry — `dc2381982` on master via `abf8ed030` —
pin green 20/20, sole gb30 build rc0 peak 19.0 GB, trivial
ladder rc0, reference dump clean and fresh; binary locus
blocked by the remaining compiled-output families: the rc0
BinOp-left-drop class (7 corpus probes) and the tsolve q4
segfault, which keep the probe corpus at the fixed5 10/18, plus
the blank-message binary `fire_compiler.py` dump rc1 with no
`.ci`; gate clause still disabled). This doc is NOT deleted:
Done-when criterion 2 (full bootstrap chain past
`bootstrap-stage2-dumps` + `bootstrap-verify` byte-identical)
is unmet and criterion 1's binary half (binary dump + `identical`
probes) is measured RED from this base. No production code
changed, so no stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) the remaining compiled-output
families land on master under their owner doc
(the fresh-operand free census (commit history, 2026-12-08)) —
concretely the BinOp LEFT-operand-drop rc0 class and the tsolve
q4 segfault (and the subscriptable/unpack remainders that doc
names) with a successor probe verdict recorded on a master tree;
the emit_loops x13 half of the old step (a) is DONE
(`dc2381982`); re-verify ancestry against the then-base first,
do not duplicate fixes here; (b) re-run the pin (exact Done-when
command, gb8) — must stay 20/20 (trivial ladder already rc0 this
round); (c) sole gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`) — redo it after (a);
do not reuse this round's binary as proof; (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty `.ci`,
plus `selfhost_probe.py probe` `identical` verdicts (all corpus
shapes, not 10/18); (e) gate owner clears
`bugs/gate-bootstrap-stage2-dumps.md` and runs `make bootstrap`
past `bootstrap-stage2-dumps` + `bootstrap-verify` byte-identical;
(f) only then delete this doc in the same commit, fix the
then-live citers above, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status 2026-12-15 (a20n626): n542 follow-ons beyond `dc2381982` = 0 (tip exactly `dc2381982`, 0 unique vs master, re-checked pre-decision vs moved master `51b6f4ec3`); emit_loops CLEARED stands; remaining binary walls verified standing by ancestry (BinOp-left-drop `_eci` presence fix at `comptime.py:~2237` still uncommitted-only in sibling tree / not on tip or master — HEAD `comptime.py:2237` still `v = bindings.get(node.name)` — refuse-multi-slot coro misfire, print-separator/`_slit` family, q4 tsolve segv, subscriptable/unpack, all in a20n542 compiled-output scope); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n626-codegen-selfhost-stage2-attrib`, branch
`work/a20n626-codegen-selfhost-stage2-attrib`, base HEAD
`efe31c4464b9e2bd6ae15061ad0ba7eab5a13368` (= `master` at claim).
Master had moved to
`51b6f4ec324b1b10d3a20ece26b7fe857aba4b96` by the pre-decision
re-check (modcache re-enable only, commit `aaeb6da60`:
already fixed upstream, client back under the 6KB guard,
`tools/suite.py` + its gate-ledger doc removed at that
re-enable; relevant compiler-file count
`efe31c446..master` = 0; the criterion-2 `disabled=` line is
unchanged in substance there, see the gate clause below).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry FIRST, with `git merge-base --is-ancestor <h> master`
(and HEAD), repeated immediately before the build decision
(verdicts unchanged on moved master):

- emit_loops x13 **CLEARED** stands: `dc2381982` is an ancestor
  of HEAD/master via `abf8ed030`, and is the sole
  `emit_loops.py` commit in `b44d5772e..master` (count 1).
- `_mojo_dup` **CLEARED**: `f08fd5e7d` (landed `a7e7ae49a`) is
  an ancestor. `_fwg_children` **landed**: `1bc63a1c6` is an
  ancestor.
- Successor a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is still exactly
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` — **0 commits
  beyond `dc2381982`**, 0 unique vs master
  (`git rev-list --count master..work/a20n542-...` = 0), so
  there is **no NEW n542 commit** carrying the `_eci` presence
  fix or any other remaining-family fix. The compiled-output
  doc has 0 commits in `ca1272479..master` (last touch
  `b691a7ea9`). At HEAD `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)` inside `_eci` (def at `:2222`)
  — the presence fix named in the brief is not landed by
  git-tip evidence; per the brief it was uncommitted-only in
  the sibling tree at last measure.
- Intervening-backend discrimination since the a20n619/a20n620
  sole-gb30 build base `c0b473824`: diff in
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and `mojo/backend_gimple/emit_loops.py`
  between `c0b473824..HEAD` is **0 lines**. The only backend
  touches in that span are the pydiff-ratchet None-compare fix
  (`ca4b6eb12` via `628896016`: `emit_exprs.py`/`emit_infra.py`/
  `emit_methods.py`/`module_gen.py`) and the arms-extracted
  AST-identical moves (`01d71809d`: `emit_calls.py`/
  `emit_exprs.py`) — neither is an a20n542 locus commit and
  neither names the `_eci`, coro-refuse, print-separator or
  tsolve loci. `ff9cc4057..master` relevant count = 0.

**No gb30 burned in this lane, justification recorded:** the
binary walls were re-checked immediately before the decision
by the ancestry above and stand on master (n542 tip frozen at
`dc2381982`, no successor commit, `_eci` locus untouched).
The last master-tree gb30 measures are therefore still the
operative disposition: a20n619 (sole gb30 rc0 peak 19.0 GB at
`c0b473824`: corpus **10/18 identical**, RED verbatim
`m1/m2/m4/m5/q1/t5/tc rc=0` BinOp-left-drop DIFFERENT +
`q4 rc=139` tsolve segv; binary `fire_compiler.py` dump rc1,
no `.ci`) and a20n620 (sole gb30 rc0 peak 20.8 GB at the same
base: `26 rc=1 coro_refuse_multi_slot_target_over_nontuple_generator`
2679 diff lines, `41 rc=0` 32 / `43 rc=0` 87 print-separator
`_slit` family DIFFERENT, extended shapes all DIFFERENT).
Done-when criterion 1's binary half needs `identical` probes —
unmet at that recorded disposition, and a fresh build here
on a base with zero n542 follow-ons would only re-measure it.
No binary half is claimed fresh this round; no sibling/CAS
binary is claimed as proof; no `--no-cache` used; no cas.py
bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n626-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,538,829 bytes** (non-empty),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines. Locus 3's reference half
stays CLEAN at `efe31c446`.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3611`, disabled at `:3621` on
HEAD; on moved master `51b6f4ec3` disabled at `:3620`, checked
via `git show master:tools/suite.py`), and that doc (bugs/
root) still records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable` at
`:100`; `myinterpreter.py`: `compile_to_gimple failed: object
is not an iterator` at `:109-110`). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here,
and no gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green 20/20 fresh,
reference-half locus clean and fresh, emit_loops/`_mojo_dup`/
`_fwg_children` discriminated landed at ancestry, n542
0-beyond-`dc2381982` re-verified pre-decision; binary locus
blocked by the standing a20n542 families — BinOp-left-drop,
coro refuse-multi-slot misfire, print-separator/`_slit`, q4
tsolve, subscriptable/unpack — at their recorded a20n619/
a20n620 RED disposition, gate clause still disabled). This
doc is NOT deleted: Done-when criterion 2 (full bootstrap
chain past `bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical) is unmet and criterion 1's binary half
(binary dump rc0 + non-empty `.ci` + `identical` probes) is
unmet as recorded and unmeasured fresh this round. No
production code changed, so no stdlib/`test_gimple` delta is
owed or claimed.

Exact closing sequence, updated: (a) the remaining
a20n542 compiled-output families land on master under their
owner doc (the fresh-operand free census (commit history, 2026-12-08))
— concretely the `_eci` presence fix (BinOp LEFT-operand-drop
rc0 class), the coro refuse-multi-slot misfire, the
print-separator/`_slit` family, the tsolve q4 segfault and
the subscriptable/unpack remainders, with a successor probe
verdict recorded on a master tree; the emit_loops x13 half of
the old step (a) is DONE (`dc2381982`); re-verify ancestry
against the then-base first (n542 tip beyond `dc2381982`?),
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay 20/20; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested memcap,
no sibling/CAS binary as proof, no `--no-cache`) — redo it
after (a); do not reuse a20n619's binary as proof; (d) binary
`--dump fire_compiler.py` exit 0 + no `KeyError` + non-empty
`.ci`, plus `selfhost_probe.py probe` `identical` verdicts
(all corpus shapes, not 10/18) and the a20n620 shapes
(funcs/26 refuse, funcs/41+43 print-sep) now `identical`;
(e) gate owner clears `bugs/gate-bootstrap-stage2-dumps.md`
and runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n632): n542 follow-ons beyond `dc2381982` = 0 (tip exactly `dc2381982`, 0 unique vs master `9f4fd38fb`, re-checked pre-decision); emit_loops CLEARED stands; remaining binary walls verified standing by ancestry (BinOp-left-drop `_eci` presence fix at `comptime.py:2237` still `bindings.get` HEAD/tip, coro DBG53 0 hits HEAD/tip, print-sep/`_slit`, q4 tsolve, subscriptable/unpack all in a20n542 scope); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n632-codegen-selfhost-stage2-attrib`, branch
`work/a20n632-codegen-selfhost-stage2-attrib`, base HEAD
`7d6ef6f1c4dcfd56f65afec528414ab9f4f60184`. `master` at both
checks was
`9f4fd38fbe2e3b6ebd613170fc0db8557f97bf87` (3 commits ahead of
HEAD, the a20n631 doc-only landings; ancestry verdicts below
recomputed against that ref and HEAD, unchanged). No production
code is changed in this lane (bugs/focus only). Successor lane
a20n542 was checked read-only via git only this round — its
worktree, files and processes were not touched, read as proof,
or waited on.

Ancestry FIRST, with `git merge-base --is-ancestor <h> master`
(and HEAD), repeated immediately before the build decision
(verdicts unchanged):

- emit_loops x13 **CLEARED** stands: `dc2381982` is an ancestor
  of HEAD/master via `abf8ed030`, and is the sole
  `emit_loops.py` commit in `b44d5772e..master` (count 1).
- `_mojo_dup` **CLEARED**: `f08fd5e7d` (landed `a7e7ae49a`) is
  an ancestor. `_fwg_children` **landed**: `1bc63a1c6` is an
  ancestor.
- Successor a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is still exactly
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` — **0 commits
  beyond `dc2381982`**, 0 unique vs master
  (`git rev-list --count master..work/a20n542-...` = 0), so
  there is **no NEW n542 commit** carrying the `_eci` presence
  fix or any other remaining-family fix. The compiled-output
  doc has 0 commits in `ca1272479..master` and in
  `dc2381982..master`. At HEAD (and at the n542 tip)
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)` inside `_eci` (def at `:2222`)
  — the presence fix named in the brief is not landed by
  git-tip evidence; per the brief it was uncommitted-only in
  the sibling tree at last measure. `DBG53` has **0 hits** in
  `*.py` at HEAD and at the n542 tip (`git grep DBG53 <rev> --
  '*.py'` = 0/0), so the coro refuse-multi-slot DBG53 fix is
  likewise uncommitted-only by git-tip evidence.
- Intervening-backend discrimination since the a20n619/a20n620
  sole-gb30 build base `c0b473824`: diff in
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and `mojo/backend_gimple/emit_loops.py`
  between `c0b473824..HEAD` is **0 lines**, and between
  `dc2381982..HEAD` and `dc2381982..master` likewise **0
  lines**. The only backend touches in `c0b473824..HEAD` are
  the arms-extracted AST-identical moves (`01d71809d` /
  `de091df8f`: `emit_calls.py`/`emit_exprs.py`) and the
  mutator-none convention (`ca4b6eb12` via `628896016`:
  `emit_exprs.py`/`emit_methods.py`/`module_gen.py`) — neither
  is an a20n542 locus commit and neither names the `_eci`,
  coro-refuse, print-separator/`_slit` or tsolve loci.

**No gb30 burned in this lane, justification recorded:** the
binary walls were re-checked immediately before the decision
by the ancestry above and stand on master (n542 tip frozen at
`dc2381982`, no successor commit, `_eci` locus untouched, all
relevant diffs 0 lines). The last master-tree gb30 measures
are therefore still the operative disposition: a20n619 (sole
gb30 rc0 peak 19.0 GB at `c0b473824`: corpus **10/18
identical**, RED verbatim `m1/m2/m4/m5/q1/t5/tc rc=0`
BinOp-left-drop DIFFERENT + `q4 rc=139` tsolve segv; binary
`fire_compiler.py` dump rc1, no `.ci`) and a20n620 (sole gb30
rc0 peak 20.8 GB at the same base: `26 rc=1
coro_refuse_multi_slot_target_over_nontuple_generator` 2679
diff lines, `41 rc=0` 32 / `43 rc=0` 87 print-separator
`_slit` family DIFFERENT, extended shapes all DIFFERENT).
Done-when criterion 1's binary half needs `identical` probes
— unmet at that recorded disposition, and a fresh build here
on a base with zero n542 follow-ons would only re-measure it.
No binary half is claimed fresh this round; no sibling/CAS
binary is claimed as proof; no `--no-cache` used; no cas.py
bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n632-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.3 GB,
`fire_compiler.ci` **10,538,829 bytes** (non-empty),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines. Locus 3's reference half
stays CLEAN at `7d6ef6f1c`.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3610`, disabled at `:3620` on
both HEAD and moved master `9f4fd38fb`, checked via
`git show <rev>:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable`;
`myinterpreter.py`: `compile_to_gimple failed: object is not
an iterator` in the stage2 binary). Criterion 2 is therefore
still externally gated; no verdict is claimed for it here,
and no gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green 20/20 fresh,
reference-half locus clean and fresh, emit_loops/`_mojo_dup`/
`_fwg_children` discriminated landed at ancestry, n542
0-beyond-`dc2381982` re-verified pre-decision; binary locus
blocked by the standing a20n542 families — BinOp-left-drop,
coro refuse-multi-slot misfire, print-separator/`_slit`, q4
tsolve, subscriptable/unpack — at their recorded a20n619/
a20n620 RED disposition, gate clause still disabled). This
doc is NOT deleted: Done-when criterion 2 (full bootstrap
chain past `bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical) is unmet and criterion 1's binary half
(binary dump rc0 + non-empty `.ci` + `identical` probes) is
unmet as recorded and unmeasured fresh this round. No
production code changed, so no stdlib/`test_gimple` delta is
owed or claimed.

Exact closing sequence, updated: (a) the remaining
a20n542 compiled-output families land on master under their
owner doc (the fresh-operand free census (commit history, 2026-12-08))
— concretely the `_eci` presence fix (BinOp LEFT-operand-drop
rc0 class), the coro refuse-multi-slot misfire, the
print-separator/`_slit` family, the tsolve q4 segfault and
the subscriptable/unpack remainders, with a successor probe
verdict recorded on a master tree; the emit_loops x13 half of
the old step (a) is DONE (`dc2381982`); re-verify ancestry
against the then-base first (n542 tip beyond `dc2381982`?),
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay 20/20; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested memcap,
no sibling/CAS binary as proof, no `--no-cache`) — redo it
after (a); do not reuse a20n619's binary as proof; (d) binary
`--dump fire_compiler.py` exit 0 + no `KeyError` + non-empty
`.ci`, plus `selfhost_probe.py probe` `identical` verdicts
(all corpus shapes, not 10/18) and the a20n620 shapes
(funcs/26 refuse, funcs/41+43 print-sep) now `identical`;
(e) gate owner clears `bugs/gate-bootstrap-stage2-dumps.md`
and runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n637): n542 follow-ons beyond `dc2381982` = 0 (tip exactly `dc2381982`, 0 unique vs master `a6244a93d`, re-checked pre-decision); emit_loops CLEARED stands; remaining binary walls verified standing by ancestry (BinOp-left-drop `_eci` presence fix at `comptime.py:2237` still `bindings.get` HEAD/tip/master, coro DBG53 0 hits HEAD/tip, print-sep/`_slit`, q4 tsolve, subscriptable/unpack all in a20n542 scope); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n637-codegen-selfhost-stage2-attrib`, branch
`work/a20n637-codegen-selfhost-stage2-attrib`, base HEAD
`a6244a93d7b4983bfa0428e60b9666a4055a0bf4` (= `master` at claim
and at the pre-decision re-check; `HEAD == master` both times).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry FIRST, with `git merge-base --is-ancestor <h> master`
(and HEAD), repeated immediately before the build decision
(verdicts unchanged):

- emit_loops x13 **CLEARED** stands: `dc2381982` is an ancestor
  of HEAD/master via `abf8ed030`, and is the sole
  `emit_loops.py` commit in `b44d5772e..master` (count 1).
- `_mojo_dup` **CLEARED**: `f08fd5e7d` (landed `a7e7ae49a`) is
  an ancestor. `_fwg_children` **landed**: `1bc63a1c6` is an
  ancestor.
- Successor a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is still exactly
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` — **0 commits
  beyond `dc2381982`**, 0 unique vs master
  (`git rev-list --count master..work/a20n542-...` = 0), so
  there is **no NEW n542 commit** carrying the `_eci` presence
  fix or any other remaining-family fix. The compiled-output
  doc has 0 commits in `ca1272479..master` and in
  `dc2381982..master`. At HEAD, at the n542 tip and at master
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)` inside `_eci` (def at `:2222`)
  — the presence fix named in the brief is not landed by
  git-tip evidence; per the brief it was uncommitted-only in
  the sibling tree at last measure. `DBG53` has **0 hits** in
  `*.py` at HEAD and at the n542 tip (`git grep DBG53 <rev> --
  '*.py'` = 0/0), so the coro refuse-multi-slot DBG53 fix is
  likewise uncommitted-only by git-tip evidence.
- Intervening-backend discrimination since the a20n619/a20n620
  sole-gb30 build base `c0b473824`: diff in
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and `mojo/backend_gimple/emit_loops.py`
  between `c0b473824..HEAD` is **0 lines**, and between
  `dc2381982..HEAD`, `dc2381982..master` and
  `c0b473824..master` likewise **0 lines**. The only backend
  touches in `c0b473824..HEAD` are the arms-extracted
  AST-identical moves (`01d71809d` / `de091df8f`:
  `emit_calls.py`/`emit_exprs.py`) and the mutator-none
  convention (`ca4b6eb12` via `628896016`:
  `emit_exprs.py`/`emit_methods.py`/`module_gen.py`) — neither
  is an a20n542 locus commit and neither names the `_eci`,
  coro-refuse, print-separator/`_slit` or tsolve loci.

**No gb30 burned in this lane, justification recorded:** the
binary walls were re-checked immediately before the decision
by the ancestry above and stand on master (n542 tip frozen at
`dc2381982`, no successor commit, `_eci` locus untouched, all
relevant diffs 0 lines). The last master-tree gb30 measures
are therefore still the operative disposition: a20n619 (sole
gb30 rc0 peak 19.0 GB at `c0b473824`: corpus **10/18
identical**, RED verbatim `m1/m2/m4/m5/q1/t5/tc rc=0`
BinOp-left-drop DIFFERENT + `q4 rc=139` tsolve segv; binary
`fire_compiler.py` dump rc1, no `.ci`) and a20n620 (sole gb30
rc0 peak 20.8 GB at the same base: `26 rc=1
coro_refuse_multi_slot_target_over_nontuple_generator` 2679
diff lines, `41 rc=0` 32 / `43 rc=0` 87 print-separator
`_slit` family DIFFERENT, extended shapes all DIFFERENT).
Done-when criterion 1's binary half needs `identical` probes
— unmet at that recorded disposition, and a fresh build here
on a base with zero n542 follow-ons would only re-measure it.
No binary half is claimed fresh this round; no sibling/CAS
binary is claimed as proof; no `--no-cache` used; no cas.py
bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n637-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree): `python3 <tree>/fire.py
--dump <tree>/fire_compiler.py` -> exit 0, peak 0.4 GB,
`fire_compiler.ci` **10,538,829 bytes** (non-empty),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, 0 `KeyError` lines. Locus 3's reference half
stays CLEAN at `a6244a93d`.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3610`, disabled at `:3620` on
both HEAD and master `a6244a93d`, checked via
`git show <rev>:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable` at
`:100`; `myinterpreter.py`: `compile_to_gimple failed: object
is not an iterator` in the stage2 binary at `:109-110`).
Criterion 2 is therefore still externally gated; no verdict
is claimed for it here, and no gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green 20/20 fresh,
reference-half locus clean and fresh, emit_loops/`_mojo_dup`/
`_fwg_children` discriminated landed at ancestry, n542
0-beyond-`dc2381982` re-verified pre-decision; binary locus
blocked by the standing a20n542 families — BinOp-left-drop,
coro refuse-multi-slot misfire, print-separator/`_slit`, q4
tsolve, subscriptable/unpack — at their recorded a20n619/
a20n620 RED disposition, gate clause still disabled). This
doc is NOT deleted: Done-when criterion 2 (full bootstrap
chain past `bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical) is unmet and criterion 1's binary half
(binary dump rc0 + non-empty `.ci` + `identical` probes) is
unmet as recorded and unmeasured fresh this round. No
production code changed, so no stdlib/`test_gimple` delta is
owed or claimed.

Exact closing sequence, updated: (a) the remaining
a20n542 compiled-output families land on master under their
owner doc (the fresh-operand free census (commit history, 2026-12-08))
— concretely the `_eci` presence fix (BinOp LEFT-operand-drop
rc0 class), the coro refuse-multi-slot misfire, the
print-separator/`_slit` family, the tsolve q4 segfault and
the subscriptable/unpack remainders, with a successor probe
verdict recorded on a master tree; the emit_loops x13 half of
the old step (a) is DONE (`dc2381982`); re-verify ancestry
against the then-base first (n542 tip beyond `dc2381982`?),
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay 20/20; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested memcap,
no sibling/CAS binary as proof, no `--no-cache`) — redo it
after (a); do not reuse a20n619's binary as proof; (d) binary
`--dump fire_compiler.py` exit 0 + no `KeyError` + non-empty
`.ci`, plus `selfhost_probe.py probe` `identical` verdicts
(all corpus shapes, not 10/18) and the a20n620 shapes
(funcs/26 refuse, funcs/41+43 print-sep) now `identical`;
(e) gate owner clears `bugs/gate-bootstrap-stage2-dumps.md`
and runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n641): n542 follow-ons beyond `dc2381982` = 0 (tip exactly `dc2381982`, 0 unique vs master `3e223df04`, re-checked pre-decision); emit_loops CLEARED stands; remaining binary walls verified standing by ancestry (BinOp-left-drop `_eci` presence fix at `comptime.py:2237` still `bindings.get` HEAD/tip/master, coro DBG53 0 hits HEAD/tip/master, print-sep/`_slit`, q4 tsolve, subscriptable/unpack all in a20n542 scope); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n641-codegen-selfhost-stage2-attrib`, branch
`work/a20n641-codegen-selfhost-stage2-attrib`, base HEAD
`783fd86c2ecb1081227def314d247135a25a4ec3`. `master` at both
checks was
`3e223df04c7844e02b5540011a0d026f49010f0f` (3 commits ahead of
HEAD, the a20n639 doc-only landings; ancestry verdicts below
recomputed against that ref and HEAD, unchanged;
`HEAD..master` loci diff 0 lines). No production code is
changed in this lane (bugs/focus only). Successor lane
a20n542 was checked read-only via git only this round — its
worktree, files and processes were not touched, read as proof,
or waited on.

Ancestry FIRST, with `git merge-base --is-ancestor <h> master`
(and HEAD), repeated immediately before the build decision
(verdicts unchanged):

- emit_loops x13 **CLEARED** stands: `dc2381982` is an ancestor
  of HEAD/master via `abf8ed030`, and is the sole
  `emit_loops.py` commit in `b44d5772e..master` (count 1).
- `_mojo_dup` **CLEARED**: `f08fd5e7d` (landed `a7e7ae49a`) is
  an ancestor. `_fwg_children` **landed**: `1bc63a1c6` is an
  ancestor.
- Successor a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is still exactly
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` — **0 commits
  beyond `dc2381982`**, 0 unique vs master
  (`git rev-list --count master..work/a20n542-...` = 0; master
  284 ahead of the tip), so there is **no NEW n542 commit**
  carrying the `_eci` presence fix or any other
  remaining-family fix. The compiled-output doc has 0 commits
  in `ca1272479..master` and in `dc2381982..master`. At HEAD,
  at the n542 tip and at master
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)` inside `_eci` (def at `:2222`)
  — the presence fix named in the brief is not landed by
  git-tip evidence (check of branch tip beyond `dc2381982`
  found nothing new); per the brief it was uncommitted-only in
  the sibling tree at last measure. `DBG53` has **0 hits** in
  `*.py` at HEAD, at the n542 tip and at master
  (`git grep DBG53 <rev> -- '*.py'` = 0/0/0), so the coro
  refuse-multi-slot DBG53 fix is likewise uncommitted-only by
  git-tip evidence.
- Intervening-backend discrimination since the a20n619/a20n620
  sole-gb30 build base `c0b473824`: diff in
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and `mojo/backend_gimple/emit_loops.py`
  between `c0b473824..master` is **0 lines**, and between
  `dc2381982..HEAD`, `dc2381982..master`, `HEAD..master`
  likewise **0 lines**. The only backend touches in
  `c0b473824..HEAD` are the arms-extracted AST-identical moves
  (`01d71809d` / `de091df8f`: `emit_calls.py`/`emit_exprs.py`)
  and the mutator-none convention (`ca4b6eb12` via
  `628896016`: `emit_exprs.py`/`emit_methods.py`/
  `module_gen.py`) — neither is an a20n542 locus commit and
  neither names the `_eci`, coro-refuse,
  print-separator/`_slit` or tsolve loci.

**No gb30 burned in this lane, justification recorded:** the
binary walls were re-checked immediately before the decision
by the ancestry above and stand on master (n542 tip frozen at
`dc2381982`, no successor commit, `_eci` locus untouched, all
relevant diffs 0 lines). The last master-tree gb30 measures
are therefore still the operative disposition: a20n619 (sole
gb30 rc0 peak 19.0 GB at `c0b473824`: corpus **10/18
identical**, RED verbatim `m1/m2/m4/m5/q1/t5/tc rc=0`
BinOp-left-drop DIFFERENT + `q4 rc=139` tsolve segv; binary
`fire_compiler.py` dump rc1, no `.ci`) and a20n620 (sole gb30
rc0 peak 20.8 GB at the same base: `26 rc=1
coro_refuse_multi_slot_target_over_nontuple_generator` 2679
diff lines, `41 rc=0` 32 / `43 rc=0` 87 print-separator
`_slit` family DIFFERENT, extended shapes all DIFFERENT).
Done-when criterion 1's binary half needs `identical` probes
— unmet at that recorded disposition, and a fresh build here
on a base with zero n542 follow-ons would only re-measure
a20n619/a20n620 RED, not a funcs/28 verdict. No binary half
is claimed fresh this round; no sibling/CAS binary is claimed
as proof; no `--no-cache` used; no cas.py bug proven or
claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n641-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree, absolute paths): `python3
<tree>/fire.py --dump <tree>/fire_compiler.py` -> exit 0,
peak 0.3 GB, `fire_compiler.ci` **10,538,829 bytes**
(non-empty), `fire_compiler.ast` 2,191,171 bytes,
`fire_compiler.tok` 3,248,471 bytes, 0 `KeyError` lines (a
first scratch invocation failed rc2 on a relative memslot
path — this lane's error, no verdict — and the successful
absolute-path re-run is the measure above). Locus 3's
reference half stays CLEAN at `783fd86c2`.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3610`, disabled at `:3620` on
both HEAD and master `3e223df04`, checked via
`git show <rev>:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable` at
`:100`; `myinterpreter.py`: `compile_to_gimple failed: object
is not an iterator` in the stage2 binary at `:109-110`).
Criterion 2 is therefore still externally gated; no verdict
is claimed for it here, and no gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green 20/20 fresh,
reference-half locus clean and fresh, emit_loops/`_mojo_dup`/
`_fwg_children` discriminated landed at ancestry, n542
0-beyond-`dc2381982` re-verified pre-decision; binary locus
blocked by the standing a20n542 families — BinOp-left-drop,
coro refuse-multi-slot misfire, print-separator/`_slit`, q4
tsolve, subscriptable/unpack — at their recorded a20n619/
a20n620 RED disposition, gate clause still disabled). This
doc is NOT deleted: Done-when criterion 2 (full bootstrap
chain past `bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical) is unmet and criterion 1's binary half
(binary dump rc0 + non-empty `.ci` + `identical` probes) is
unmet as recorded and unmeasured fresh this round. No
production code changed, so no stdlib/`test_gimple` delta is
owed or claimed.

Exact closing sequence, updated: (a) the remaining
a20n542 compiled-output families land on master under their
owner doc (the fresh-operand free census (commit history, 2026-12-08))
— concretely the `_eci` presence fix (BinOp LEFT-operand-drop
rc0 class), the coro refuse-multi-slot misfire, the
print-separator/`_slit` family, the tsolve q4 segfault and
the subscriptable/unpack remainders, with a successor probe
verdict recorded on a master tree; the emit_loops x13 half of
the old step (a) is DONE (`dc2381982`); re-verify ancestry
against the then-base first (n542 tip beyond `dc2381982`?),
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay 20/20; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested memcap,
no sibling/CAS binary as proof, no `--no-cache`) — redo it
after (a); do not reuse a20n619's binary as proof; (d) binary
`--dump fire_compiler.py` exit 0 + no `KeyError` + non-empty
`.ci`, plus `selfhost_probe.py probe` `identical` verdicts
(all corpus shapes, not 10/18) and the a20n620 shapes
(funcs/26 refuse, funcs/41+43 print-sep) now `identical`;
(e) gate owner clears `bugs/gate-bootstrap-stage2-dumps.md`
and runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n646): n542 follow-ons beyond `dc2381982` = 0 (tip exactly `dc2381982`, 0 unique vs master `4babe220d`, re-checked pre-decision); emit_loops CLEARED stands; remaining binary walls verified standing by ancestry (BinOp-left-drop `_eci` presence fix at `comptime.py:2237` still `bindings.get` HEAD/tip/master, coro DBG53 0 hits HEAD/tip/master, print-sep/`_slit`, q4 tsolve, subscriptable/unpack all in a20n542 scope); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n646-codegen-selfhost-stage2-attrib`, branch
`work/a20n646-codegen-selfhost-stage2-attrib`, base HEAD
`4babe220d46a7f89d88a01cedb3704b348c4407e` (= `master` at
claim and at the pin/reference measures; `HEAD == master`
then. `master` moved mid-round to `cdf95f7ef` (a20n645
doc-only landing); re-checked pre-decision against that ref
— verdicts below unchanged, loci/gate diff
`4babe220d..cdf95f7ef` 0 lines). No production code is changed in
this lane (bugs/focus only). Successor lane a20n542 was
checked read-only via git only this round — its worktree,
files and processes were not touched, read as proof, or
waited on.

Ancestry FIRST, with `git merge-base --is-ancestor <h> master`
(and HEAD), repeated immediately before the build decision
(verdicts unchanged):

- emit_loops x13 **CLEARED** stands: `dc2381982` is an ancestor
  of HEAD/master via `abf8ed030`, and is the sole
  `emit_loops.py` commit in `b44d5772e..master` (count 1).
- `_mojo_dup` **CLEARED**: `f08fd5e7d` (landed `a7e7ae49a`) is
  an ancestor. `_fwg_children` **landed**: `1bc63a1c6` is an
  ancestor.
- Successor a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is still exactly
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` — **0 commits
  beyond `dc2381982`**, 0 unique vs master
  (`git rev-list --count master..work/a20n542-...` = 0; master
  293 ahead of the tip), so there is **no NEW n542 commit**
  carrying the `_eci` presence fix or any other
  remaining-family fix. The compiled-output doc has 0 commits
  in `ca1272479..master` and in `dc2381982..master`. At HEAD,
  at the n542 tip and at master
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)` inside `_eci` (def at `:2222`)
  — the presence fix named in the brief is not landed by
  git-tip evidence (check of branch tip beyond `dc2381982`
  found nothing new); per the brief it was uncommitted-only in
  the sibling tree at last measure. `DBG53` has **0 hits** in
  `*.py` at HEAD, at the n542 tip and at master
  (`git grep DBG53 <rev> -- '*.py'` = 0/0/0), so the coro
  refuse-multi-slot DBG53 fix is likewise uncommitted-only by
  git-tip evidence.
- Intervening-backend discrimination since the a20n619/a20n620
  sole-gb30 build base `c0b473824`: diff in
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and `mojo/backend_gimple/emit_loops.py`
  between `c0b473824..master` is **0 lines**, and between
  `dc2381982..HEAD`, `dc2381982..master`, `HEAD..master`
  likewise **0 lines**. The only backend touches in
  `c0b473824..HEAD`/`..master` are the arms-extracted
  AST-identical moves (`01d71809d` / `de091df8f`:
  `emit_calls.py`/`emit_exprs.py`, landed via
  `e49fbd5be`/`56b03802d`) and the mutator-none convention
  (`ca4b6eb12` via `628896016`/`a78afda8e`: `emit_exprs.py`/
  `emit_methods.py`/`module_gen.py`) — neither is an a20n542
  locus commit and neither names the `_eci`, coro-refuse,
  print-separator/`_slit` or tsolve loci (diff grep for
  `_eci|DBG53|coro_refuse|_slit|refuse_multi` over
  `c0b473824..master` backend = 0).

**No gb30 burned in this lane, justification recorded:** the
binary walls were re-checked immediately before the decision
by the ancestry above and stand on master (n542 tip frozen at
`dc2381982`, no successor commit, `_eci` locus untouched, all
relevant diffs 0 lines). The last master-tree gb30 measures
are therefore still the operative disposition: a20n619 (sole
gb30 rc0 peak 19.0 GB at `c0b473824`: corpus **10/18
identical**, RED verbatim `m1/m2/m4/m5/q1/t5/tc rc=0`
BinOp-left-drop DIFFERENT + `q4 rc=139` tsolve segv; binary
`fire_compiler.py` dump rc1, no `.ci`) and a20n620 (sole gb30
rc0 peak 20.8 GB at the same base: `26 rc=1
coro_refuse_multi_slot_target_over_nontuple_generator` 2679
diff lines, `41 rc=0` 32 / `43 rc=0` 87 print-separator
`_slit` family DIFFERENT, extended shapes all DIFFERENT).
Done-when criterion 1's binary half needs `identical` probes
— unmet at that recorded disposition, and a fresh build here
on a base with zero n542 follow-ons would only re-measure
a20n619/a20n620 RED, not a funcs/28 verdict. No binary half
is claimed fresh this round; no sibling/CAS binary is claimed
as proof; no `--no-cache` used; no cas.py bug proven or
claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n646-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree, absolute paths): `python3
<tree>/fire.py --dump <tree>/fire_compiler.py` -> exit 0,
peak 0.4 GB, `fire_compiler.ci` **10,538,829 bytes**
(non-empty; same size as a20n641's fresh measure),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, no `KeyError` on the run's stderr (memcap
lines only). Locus 3's reference half stays CLEAN at
`4babe220d`.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3610`, disabled at `:3620` on
both HEAD `4babe220d` and master `cdf95f7ef`
(`tools/suite.py` diff 0 lines between them), checked via
`git show <rev>:tools/suite.py`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable` at
`:100`; `myinterpreter.py`: `compile_to_gimple failed: object
is not an iterator` in the stage2 binary at `:109-110`).
Criterion 2 is therefore still externally gated; no verdict
is claimed for it here, and no gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green 20/20 fresh,
reference-half locus clean and fresh, emit_loops/`_mojo_dup`/
`_fwg_children` discriminated landed at ancestry, n542
0-beyond-`dc2381982` re-verified pre-decision; binary locus
blocked by the standing a20n542 families — BinOp-left-drop,
coro refuse-multi-slot misfire, print-separator/`_slit`, q4
tsolve, subscriptable/unpack — at their recorded a20n619/
a20n620 RED disposition, gate clause still disabled). This
doc is NOT deleted: Done-when criterion 2 (full bootstrap
chain past `bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical) is unmet and criterion 1's binary half
(binary dump rc0 + non-empty `.ci` + `identical` probes) is
unmet as recorded and unmeasured fresh this round. No
production code changed, so no stdlib/`test_gimple` delta is
owed or claimed.

Exact closing sequence, updated: (a) the remaining
a20n542 compiled-output families land on master under their
owner doc (the fresh-operand free census (commit history, 2026-12-08))
— concretely the `_eci` presence fix (BinOp LEFT-operand-drop
rc0 class), the coro refuse-multi-slot misfire, the
print-separator/`_slit` family, the tsolve q4 segfault and
the subscriptable/unpack remainders, with a successor probe
verdict recorded on a master tree; the emit_loops x13 half of
the old step (a) is DONE (`dc2381982`); re-verify ancestry
against the then-base first (n542 tip beyond `dc2381982`?),
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay 20/20; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested memcap,
no sibling/CAS binary as proof, no `--no-cache`) — redo it
after (a); do not reuse a20n619's binary as proof; (d) binary
`--dump fire_compiler.py` exit 0 + no `KeyError` + non-empty
`.ci`, plus `selfhost_probe.py probe` `identical` verdicts
(all corpus shapes, not 10/18) and the a20n620 shapes
(funcs/26 refuse, funcs/41+43 print-sep) now `identical`;
(e) gate owner clears `bugs/gate-bootstrap-stage2-dumps.md`
and runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n654): n542 follow-ons beyond `dc2381982` = 0 (tip exactly `dc2381982`, 0 unique vs master `856d23dcd`, re-checked pre-decision); emit_loops CLEARED stands; remaining binary walls verified standing by ancestry (BinOp-left-drop `_eci` presence fix at `comptime.py:2237` still `bindings.get` HEAD/tip/master, coro DBG53 0 hits HEAD/tip/master, print-sep/`_slit`, q4 tsolve, subscriptable/unpack all in a20n542 scope); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n654-codegen-selfhost-stage2-attrib`, branch
`work/a20n654-codegen-selfhost-stage2-attrib`, base HEAD
`856d23dcd594fee9076c1bc35857822c341bf8f7` (= `master` at
claim, at the pin/reference measures, and at the pre-decision
re-check; `HEAD == master` throughout). No production code is
changed in this lane (bugs/focus only). Successor lane
a20n542 was checked read-only via git only this round — its
worktree, files and processes were not touched, read as proof,
or waited on.

Ancestry FIRST, with `git merge-base --is-ancestor <h> master`
(and HEAD), repeated immediately before the build decision
(verdicts unchanged):

- emit_loops x13 **CLEARED** stands: `dc2381982` is an ancestor
  of HEAD/master via `abf8ed030`, and is the sole
  `emit_loops.py` commit in `b44d5772e..master` (491 commits
  in the range, 1 touching that file).
- `_mojo_dup` **CLEARED**: `f08fd5e7d` (landed `a7e7ae49a`) is
  an ancestor. `_fwg_children` **landed**: `1bc63a1c6` is an
  ancestor (as are `38352a9bb`, `576045936`, `85bff83a3`).
- Successor a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is still exactly
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` — **0 commits
  beyond `dc2381982`**, 0 unique vs master
  (`git rev-list --count master..work/a20n542-...` = 0; master
  314 ahead of the tip), so there is **no NEW n542 commit**
  carrying the `_eci` presence fix or any other
  remaining-family fix. The compiled-output doc has 0 commits
  in `ca1272479..master` and in `dc2381982..master`. At HEAD,
  at the n542 tip and at master
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)` inside `_eci` (def at `:2222`)
  — the presence fix named in the brief is not landed by
  git-tip evidence (check of branch tip beyond `dc2381982`
  found nothing new); per the brief it was uncommitted-only in
  the sibling tree at last measure. `DBG53` has **0 hits** in
  `*.py` at HEAD, at the n542 tip and at master
  (`git grep DBG53 <rev> -- '*.py'` = 0/0/0), so the coro
  refuse-multi-slot DBG53 fix is likewise uncommitted-only by
  git-tip evidence.
- Intervening-backend discrimination since the a20n619/a20n620
  sole-gb30 build base `c0b473824`: diff in
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and `mojo/backend_gimple/emit_loops.py`
  between `c0b473824..master` is **0 lines**, and between
  `dc2381982..HEAD`, `dc2381982..master`, `HEAD..master`
  likewise **0 lines**. The only backend touches in
  `c0b473824..HEAD` are the arms-extracted AST-identical moves
  (`01d71809d` / `de091df8f`: `emit_calls.py`/`emit_exprs.py`)
  and the mutator-none convention (`ca4b6eb12` via
  `628896016`: `emit_exprs.py`/`emit_methods.py`/
  `module_gen.py`) — neither is an a20n542 locus commit and
  neither names the `_eci`, coro-refuse,
  print-separator/`_slit` or tsolve loci.

**No gb30 burned in this lane, justification recorded:** the
binary walls were re-checked immediately before the decision
by the ancestry above and stand on master (n542 tip frozen at
`dc2381982`, no successor commit, `_eci` locus untouched, all
relevant diffs 0 lines). The last master-tree gb30 measures
are therefore still the operative disposition: a20n619 (sole
gb30 rc0 peak 19.0 GB at `c0b473824`: corpus **10/18
identical**, RED verbatim `m1/m2/m4/m5/q1/t5/tc rc=0`
BinOp-left-drop DIFFERENT + `q4 rc=139` tsolve segv; binary
`fire_compiler.py` dump rc1, no `.ci`) and a20n620 (sole gb30
rc0 peak 20.8 GB at the same base: `26 rc=1
coro_refuse_multi_slot_target_over_nontuple_generator` 2679
diff lines, `41 rc=0` 32 / `43 rc=0` 87 print-separator
`_slit` family DIFFERENT, extended shapes all DIFFERENT).
Done-when criterion 1's binary half needs `identical` probes
— unmet at that recorded disposition, and a fresh build here
on a base with zero n542 follow-ons would only re-measure
a20n619/a20n620 RED, not a funcs/28 verdict. No binary half
is claimed fresh this round; no sibling/CAS binary is claimed
as proof; no `--no-cache` used; no cas.py bug proven or
claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n654-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree, absolute paths): `python3
<tree>/fire.py --dump <tree>/fire_compiler.py` -> exit 0,
peak 0.3 GB, `fire_compiler.ci` **10,538,829 bytes**
(non-empty; same size as a20n641's/a20n646's fresh measures),
`fire_compiler.ast` 2,191,171 bytes, `fire_compiler.tok`
3,248,471 bytes, no `KeyError` on the run's stderr (memcap
lines only). Locus 3's reference half stays CLEAN at
`856d23dcd`.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3610`, disabled at `:3620` on
both HEAD and master `856d23dcd`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable` at
`:100`; `myinterpreter.py`: `compile_to_gimple failed: object
is not an iterator` in the stage2 binary at `:109-110`).
Criterion 2 is therefore still externally gated; no verdict
is claimed for it here, and no gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green 20/20 fresh,
reference-half locus clean and fresh, emit_loops/`_mojo_dup`/
`_fwg_children` discriminated landed at ancestry, n542
0-beyond-`dc2381982` re-verified pre-decision; binary locus
blocked by the standing a20n542 families — BinOp-left-drop,
coro refuse-multi-slot misfire, print-separator/`_slit`, q4
tsolve, subscriptable/unpack — at their recorded a20n619/
a20n620 RED disposition, gate clause still disabled). This
doc is NOT deleted: Done-when criterion 2 (full bootstrap
chain past `bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical) is unmet and criterion 1's binary half
(binary dump rc0 + non-empty `.ci` + `identical` probes) is
unmet as recorded and unmeasured fresh this round. No
production code changed, so no stdlib/`test_gimple` delta is
owed or claimed.

Exact closing sequence, updated: (a) the remaining
a20n542 compiled-output families land on master under their
owner doc (the fresh-operand free census (commit history, 2026-12-08))
— concretely the `_eci` presence fix (BinOp LEFT-operand-drop
rc0 class), the coro refuse-multi-slot misfire, the
print-separator/`_slit` family, the tsolve q4 segfault and
the subscriptable/unpack remainders, with a successor probe
verdict recorded on a master tree; the emit_loops x13 half of
the old step (a) is DONE (`dc2381982`); re-verify ancestry
against the then-base first (n542 tip beyond `dc2381982`?),
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay 20/20; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested memcap,
no sibling/CAS binary as proof, no `--no-cache`) — redo it
after (a); do not reuse a20n619's binary as proof; (d) binary
`--dump fire_compiler.py` exit 0 + no `KeyError` + non-empty
`.ci`, plus `selfhost_probe.py probe` `identical` verdicts
(all corpus shapes, not 10/18) and the a20n620 shapes
(funcs/26 refuse, funcs/41+43 print-sep) now `identical`;
(e) gate owner clears `bugs/gate-bootstrap-stage2-dumps.md`
and runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n659): n542 follow-ons beyond `dc2381982` = 0 (tip exactly `dc2381982`, 0 unique vs master `2cd36ceb4`, re-checked pre-decision); emit_loops CLEARED stands; remaining binary walls verified standing by ancestry (BinOp-left-drop `_eci` presence fix at `comptime.py:2237` still `bindings.get` HEAD/tip/master, coro DBG53 0 hits HEAD/tip/master, print-sep/`_slit`, q4 tsolve, subscriptable/unpack all in a20n542 scope); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n659-codegen-selfhost-stage2-attrib`, branch
`work/a20n659-codegen-selfhost-stage2-attrib`, base HEAD
`2cd36ceb4da9806a6bbad81e67e3cced1106c5c2` (= `master` at
claim, at the pin/reference measures, and at the pre-decision
re-check; `HEAD == master` throughout). No production code is
changed in this lane (bugs/focus only). Successor lane
a20n542 was checked read-only via git only this round — its
worktree, files and processes were not touched, read as proof,
or waited on.

Ancestry FIRST, with `git merge-base --is-ancestor <h> master`
(and HEAD), repeated immediately before the build decision
(verdicts unchanged):

- emit_loops x13 **CLEARED** stands: `dc2381982` is an ancestor
  of HEAD/master via `abf8ed030`, and is the sole
  `emit_loops.py` commit in `b44d5772e..master` (503 commits
  in the range, 1 touching that file).
- `_mojo_dup` **CLEARED**: `f08fd5e7d` (landed `a7e7ae49a`) is
  an ancestor. `_fwg_children` **landed**: `1bc63a1c6` is an
  ancestor (as are `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`).
- Successor a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is still exactly
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` — **0 commits
  beyond `dc2381982`**, 0 unique vs master
  (`git rev-list --count master..work/a20n542-...` = 0; master
  326 ahead of the tip), so there is **no NEW n542 commit**
  carrying the `_eci` presence fix or any other
  remaining-family fix. The compiled-output doc has 0 commits
  in `ca1272479..master` and in `dc2381982..master`. At HEAD,
  at the n542 tip and at master
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)` inside `_eci` (def at `:2222`)
  — the presence fix named in the brief is not landed by
  git-tip evidence (check of branch tip beyond `dc2381982`
  found nothing new); per the brief it was uncommitted-only in
  the sibling tree at last measure. `DBG53` has **0 hits** in
  `*.py` at HEAD, at the n542 tip and at master
  (`git grep DBG53 <rev> -- '*.py'` = 0/0/0), so the coro
  refuse-multi-slot DBG53 fix is likewise uncommitted-only by
  git-tip evidence.
- Intervening-backend discrimination since the a20n619/a20n620
  sole-gb30 build base `c0b473824`: diff in
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and `mojo/backend_gimple/emit_loops.py`
  between `c0b473824..master` is **0 lines**, and between
  `dc2381982..HEAD`, `dc2381982..master`, `HEAD..master`
  likewise **0 lines**.

**No gb30 burned in this lane, justification recorded:** the
binary walls were re-checked immediately before the decision
by the ancestry above and stand on master (n542 tip frozen at
`dc2381982`, no successor commit, `_eci` locus untouched, all
relevant diffs 0 lines). The last master-tree gb30 measures
are therefore still the operative disposition: a20n619 (sole
gb30 rc0 peak 19.0 GB at `c0b473824`: corpus **10/18
identical**, RED verbatim `m1/m2/m4/m5/q1/t5/tc rc=0`
BinOp-left-drop DIFFERENT + `q4 rc=139` tsolve segv; binary
`fire_compiler.py` dump rc1, no `.ci`) and a20n620 (sole gb30
rc0 peak 20.8 GB at the same base: `26 rc=1
coro_refuse_multi_slot_target_over_nontuple_generator` 2679
diff lines, `41 rc=0` 32 / `43 rc=0` 87 print-separator
`_slit` family DIFFERENT, extended shapes all DIFFERENT).
Done-when criterion 1's binary half needs `identical` probes
— unmet at that recorded disposition, and a fresh build here
on a base with zero n542 follow-ons would only re-measure
a20n620 RED + a20n619 corpus RED on an rc0-linked binary,
not a funcs/28 verdict. No binary half is claimed fresh this
round; no sibling/CAS binary is claimed as proof; no
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n659-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree, absolute paths): `python3
<tree>/fire.py --dump <tree>/fire_compiler.py` -> exit 0,
peak 0.3 GB, `fire_compiler.ci` **10,538,829 bytes**
(non-empty; same size as a20n641's/a20n646's/a20n654's fresh
measures), `fire_compiler.ast` 2,191,171 bytes,
`fire_compiler.tok` 3,248,471 bytes, no `KeyError` on the
run's stderr (memcap lines only). Locus 3's reference half
stays CLEAN at `2cd36ceb4`.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3610`, disabled at `:3620` on
both HEAD and master `2cd36ceb4`), and that doc (bugs/ root)
still records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable` at
`:100`; `myinterpreter.py`: `compile_to_gimple failed: object
is not an iterator` in the stage2 binary at `:109-110`).
Criterion 2 is therefore still externally gated; no verdict
is claimed for it here, and no gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green 20/20 fresh,
reference-half locus clean and fresh, emit_loops/`_mojo_dup`/
`_fwg_children` discriminated landed at ancestry, n542
0-beyond-`dc2381982` re-verified pre-decision; binary locus
blocked by the standing a20n542 families — BinOp-left-drop,
coro refuse-multi-slot misfire, print-separator/`_slit`, q4
tsolve, subscriptable/unpack — at their recorded a20n619/
a20n620 RED disposition, gate clause still disabled). This
doc is NOT deleted: Done-when criterion 2 (full bootstrap
chain past `bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical) is unmet and criterion 1's binary half
(binary dump rc0 + non-empty `.ci` + `identical` probes) is
unmet as recorded and unmeasured fresh this round. No
production code changed, so no stdlib/`test_gimple` delta is
owed or claimed.

Exact closing sequence, updated: (a) the remaining
a20n542 compiled-output families land on master under their
owner doc (the fresh-operand free census (commit history, 2026-12-08))
— concretely the `_eci` presence fix (BinOp LEFT-operand-drop
rc0 class), the coro refuse-multi-slot misfire, the
print-separator/`_slit` family, the tsolve q4 segfault and
the subscriptable/unpack remainders, with a successor probe
verdict recorded on a master tree; the emit_loops x13 half of
the old step (a) is DONE (`dc2381982`); re-verify ancestry
against the then-base first (n542 tip beyond `dc2381982`?),
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay 20/20; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested memcap,
no sibling/CAS binary as proof, no `--no-cache`) — redo it
after (a); do not reuse a20n619's binary as proof; (d) binary
`--dump fire_compiler.py` exit 0 + no `KeyError` + non-empty
`.ci`, plus `selfhost_probe.py probe` `identical` verdicts
(all corpus shapes, not 10/18) and the a20n620 shapes
(funcs/26 refuse, funcs/41+43 print-sep) now `identical`;
(e) gate owner clears `bugs/gate-bootstrap-stage2-dumps.md`
and runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n665): n542 follow-ons beyond `dc2381982` = 0 (tip exactly `dc2381982`, 0 unique vs master `323e7aec6` at the pre-decision re-check; master moved mid-round from `37c6a0628`); emit_loops CLEARED stands; remaining binary walls verified standing by ancestry (BinOp-left-drop `_eci` presence fix at `comptime.py:2237` still `bindings.get` HEAD/tip/master, coro DBG53 0 hits HEAD/tip/master, print-sep/`_slit`, q4 tsolve, subscriptable/unpack incl. `module_gen.py:8594-8595` `_async_value_api` site unchanged HEAD/tip/master, all in a20n542 scope); new master emit_loops commits are the globcompiled `is-None` fold only, not a remaining-family fix; pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n665-codegen-selfhost-stage2-attrib`, branch
`work/a20n665-codegen-selfhost-stage2-attrib`, base HEAD
`37c6a062820907b31cd00224aa100c98538a482f` (= `master` at claim,
at the pin/reference measures; `HEAD == master` then. `master`
moved mid-round to
`323e7aec6dd6c6b9e1a76a90293ee4c6416dc2e5` (13 commits, globcompiled
landing stack); re-checked pre-decision against that ref —
verdicts below recomputed there and unchanged for the remaining
walls, with the new emit_loops commits discriminated explicitly).
No production code is changed in this lane (bugs/focus only).
Successor lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry FIRST, with `git merge-base --is-ancestor <h> master`
(and HEAD), repeated immediately before the build decision
(verdicts unchanged):

- emit_loops x13 **CLEARED** stands: `dc2381982` is an ancestor
  of HEAD/master via `abf8ed030`. At HEAD it is the sole
  `emit_loops.py` commit in `b44d5772e..HEAD` (526 commits in
  the range, 1 touching that file). At master
  `323e7aec6` the range is 539 commits with 3 touching that
  file: `dc2381982` plus `b78cb6562` (land: LAND-globcompiled
  ADAPT — scope plain-int is-None fold to proven ints) and
  `3a4250f47` (merge re-adapt of that landing). The new
  emit_loops diff (`37c6a0628..master`, 149 lines, sole loci
  file changed) is that globcompiled proven-integer `is None`
  fold for range/enumerate loop slots; it names none of the
  remaining loci (diff grep for
  `_eci|DBG53|coro_refuse|_slit|_async_value_api|refuse_multi|tsolve|subscript`
  = 0) and is not a remaining-family fix.
- `_mojo_dup` **CLEARED**: `f08fd5e7d` (landed `a7e7ae49a`) is
  an ancestor. `_fwg_children` **landed**: `1bc63a1c6` is an
  ancestor (as are `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`).
- Successor a20n542 (`work/a20n542-gir-selfhost-compiled-output-d`,
  owner of the fresh-operand free census (commit history, 2026-12-08)):
  tip is still exactly
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` — **0 commits
  beyond `dc2381982`**, 0 unique vs master
  (`git rev-list --count master..work/a20n542-...` = 0; master
  362 ahead of the tip at the pre-decision re-check, 349 at the
  first check), so there is **no NEW n542 commit** carrying the
  `_eci` presence fix or any other remaining-family fix. The
  compiled-output doc has 0 commits in `ca1272479..master` and
  in `dc2381982..master`. At HEAD, at the n542 tip and at master
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)` inside `_eci` (def at `:2222`)
  — the presence fix named in the brief is not landed by
  git-tip evidence (check of branch tip beyond `dc2381982`
  found nothing new); per the brief it was uncommitted-only in
  the sibling tree at last measure. `DBG53` has **0 hits** in
  `*.py` at HEAD, at the n542 tip and at master
  (`git grep DBG53 <rev> -- '*.py'` = 0/0/0), so the coro
  refuse-multi-slot DBG53 fix is likewise uncommitted-only by
  git-tip evidence. `mojo/backend_gimple/module_gen.py:8594-8595`
  is likewise identical at HEAD/tip/master
  (`_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:`) — the `_async_value_api` truthiness
  site named in the brief is unchanged by git-tip evidence;
  per the brief its fix is queued in the sibling tree after
  build6, not a landed commit.
- Intervening-backend discrimination since the a20n619/a20n620
  sole-gb30 build base `c0b473824`: diff in
  `mojo/middle/comptime.py`, `mojo/middle/coro.py` and
  `mojo/tsolve/` between `c0b473824..master`,
  `dc2381982..master`, `37c6a0628..master` and
  `c0b473824..HEAD` is **0 lines** each; `emit_loops.py` is
  0 lines `c0b473824..HEAD` and 149 lines
  `c0b473824..master` / `dc2381982..master` /
  `37c6a0628..master`, solely the globcompiled fold above.
  Diff grep for `_slit|coro_refuse|_eci|_async_value_api|DBG53`
  over `c0b473824..master` in `emit_calls.py`/`emit_exprs.py`/
  `module_gen.py`/`emit_loops.py` = 0 hits.

**No gb30 burned in this lane, justification recorded:** the
binary walls were re-checked immediately before the decision
by the ancestry above and stand on master (n542 tip frozen at
`dc2381982`, no successor commit, `_eci`/`_async_value_api`
loci untouched, comptime/coro/tsolve diffs 0 lines). The last
master-tree gb30 measures are therefore still the operative
disposition: a20n619 (sole gb30 rc0 peak 19.0 GB at
`c0b473824`: corpus **10/18 identical**, RED verbatim
`m1/m2/m4/m5/q1/t5/tc rc=0` BinOp-left-drop DIFFERENT +
`q4 rc=139` tsolve segv; binary `fire_compiler.py` dump rc1,
no `.ci`) and a20n620 (sole gb30 rc0 peak 20.8 GB at the same
base: `26 rc=1
coro_refuse_multi_slot_target_over_nontuple_generator` 2679
diff lines, `41 rc=0` 32 / `43 rc=0` 87 print-separator
`_slit` family DIFFERENT, extended shapes all DIFFERENT).
Done-when criterion 1's binary half needs `identical` probes
— unmet at that recorded disposition, and a fresh build here
on a base with zero n542 follow-ons would only re-measure
a20n620 RED + a20n619 corpus RED on an rc0-linked binary,
not a funcs/28 verdict. No binary half is claimed fresh this
round; no sibling/CAS binary is claimed as proof; no
`--no-cache` used; no cas.py bug proven or claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n665-pin`): **PASS, 20 shapes** ("a function VALUE
read through a module alias is a real function value in the
per-file compile (20 shapes)"), peak 0.3 GB, exit 0. 20/20 is
the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree, absolute paths): `python3
<tree>/fire.py --dump <tree>/fire_compiler.py` -> exit 0,
peak 0.3 GB, `fire_compiler.ci` **10,538,829 bytes**
(non-empty; same size as a20n641's/a20n646's/a20n654's/
a20n659's fresh measures), `fire_compiler.ast` 2,191,171
bytes, `fire_compiler.tok` 3,248,471 bytes, no `KeyError`
on the run's stderr (memcap lines only). Locus 3's reference
half stays CLEAN at `37c6a0628`.

Gate clause (criterion 2), state-checked read-only (nothing
outside bugs/focus edited): `bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3610`, disabled at `:3620` on
HEAD `37c6a0628`; fanout at `:3607`, disabled at `:3617` on
master `323e7aec6`, checked via `git show master:tools/suite.py`),
and that doc (bugs/ root) still records its 2026-12-13 blockers
(`fire.py`: `compile_to_gimple failed: object is not
subscriptable` at `:100`; `myinterpreter.py`:
`compile_to_gimple failed: object is not an iterator` in the
stage2 binary at `:109-110`). Criterion 2 is therefore still
externally gated; no verdict is claimed for it here, and no
gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are edited):
`bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files, 90
bare across 46 files, all at or below baseline); re-run after
this edit.

Verdict this round: **partial** (pin locus green 20/20 fresh,
reference-half locus clean and fresh, emit_loops/`_mojo_dup`/
`_fwg_children` discriminated landed at ancestry, n542
0-beyond-`dc2381982` re-verified pre-decision on both HEAD and
moved master; binary locus blocked by the standing a20n542
families — BinOp-left-drop, coro refuse-multi-slot misfire,
print-separator/`_slit`, q4 tsolve, subscriptable/unpack —
at their recorded a20n619/a20n620 RED disposition, gate clause
still disabled). This doc is NOT deleted: Done-when criterion
2 (full bootstrap chain past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical) is unmet and criterion 1's
binary half (binary dump rc0 + non-empty `.ci` + `identical`
probes) is unmet as recorded and unmeasured fresh this round.
No production code changed, so no stdlib/`test_gimple` delta
is owed or claimed.

Exact closing sequence, updated: (a) the remaining
a20n542 compiled-output families land on master under their
owner doc (the fresh-operand free census (commit history, 2026-12-08))
— concretely the `_eci` presence fix (BinOp LEFT-operand-drop
rc0 class), the coro refuse-multi-slot misfire, the
print-separator/`_slit` family, the tsolve q4 segfault and
the subscriptable/unpack remainders (incl. the
`module_gen.py:8594-8595` `_async_value_api` site), with a
successor probe verdict recorded on a master tree; the
emit_loops x13 half of the old step (a) is DONE (`dc2381982`);
re-verify ancestry against the then-base first (n542 tip
beyond `dc2381982`?), do not duplicate fixes here; (b) re-run
the pin (exact Done-when command, gb8) — must stay 20/20; (c)
sole gb30 fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested memcap,
no sibling/CAS binary as proof, no `--no-cache`) — redo it
after (a); do not reuse a20n619's binary as proof; (d) binary
`--dump fire_compiler.py` exit 0 + no `KeyError` + non-empty
`.ci`, plus `selfhost_probe.py probe` `identical` verdicts
(all corpus shapes, not 10/18) and the a20n620 shapes
(funcs/26 refuse, funcs/41+43 print-sep) now `identical`;
(e) gate owner clears `bugs/gate-bootstrap-stage2-dumps.md`
and runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete this
doc in the same commit, fix the then-live citers above, and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status 2026-12-15 (a20n672): `1d3fba2a5` NOT on master (n542 tip exactly it, 1 unique, 0 beyond, no successor); emit_loops CLEARED stands (`dc2381982` via `abf8ed030`, `b78cb6562` unrelated proven-int fold); remaining walls STAND on master `6306681e4` (`_eci` `bindings.get`, coro `callee is not None`, tsolve `rep is not None`, `module_gen.py:8594-8595` `_aapi is not None`, print-sep/`_slit` no diff); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n672-codegen-selfhost-stage2-attrib`, branch
`work/a20n672-codegen-selfhost-stage2-attrib`, base HEAD
`6306681e407c1588e17ce40d3856e47e1480510c` (= `master` at claim
and at both ancestry checks; `HEAD == master` both times).
No production code is changed in this lane (bugs/focus only).
Sibling lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on.

Ancestry FIRST, with `git merge-base --is-ancestor <h> master`
(and HEAD/FETCH_HEAD), repeated immediately before the build
decision (verdicts unchanged):

- `1d3fba2a5` **NOT landed**: it is not an ancestor of
  `master`, of HEAD, or of `FETCH_HEAD` (rc 1 each).
  `FETCH_HEAD` (`c0812fc19`) is itself an ancestor of master
  (12,445 behind, 0 ahead) and likewise does not contain it.
  The a20n542 tip
  (`work/a20n542-gir-selfhost-compiled-output-d`) is still
  exactly `1d3fba2a5515b2b2dbedc1e9065c4fd6d09f0146`
  ("compiled-binary: erased-None decline tests at three loci
  (BinOp fold, refuse pass, tsolve mul_of)"; parent
  `dc2381982`): **1 unique vs master**
  (`git rev-list --count master..work/a20n542-...` = 1, that
  commit alone), **0 commits beyond it**
  (`1d3fba2a5..work/a20n542-...` empty), so there is **no
  successor commit** on that branch yet. The only local
  branch containing it is the a20n542 branch. Its own diff
  vs its parent `dc2381982` is exactly the three erased-None
  loci its message names — `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/solve.py`
  (3 files, +46/-8) — verified identical on its build6
  there, not here; per the lane brief the parent lands it
  on master only when n542's build7 round completes
  (subscript `_aapi` truthiness fix in its tree awaiting
  build7, then test_gimple + compile_stdlib + recount).
- emit_loops x13 **CLEARED** stands: `dc2381982` is an
  ancestor of HEAD/master via `abf8ed030`. Master's later
  emit_loops touch `b78cb6562` (LAND-globcompiled ADAPT —
  scope plain-int is-None fold to proven ints) is likewise
  an ancestor and is the unrelated proven-int fold, not a
  remaining-family fix: `323e7aec6..master` (a20n665's
  pre-decision master) has **0 lines** in
  `emit_loops.py`.
- Remaining walls STAND on master, verbatim at HEAD
  (`git show master:<path>`): `mojo/middle/comptime.py:2237`
  (in `_eci`, def `:2222`) is still
  `v = bindings.get(node.name)` — the presence fix in
  `1d3fba2a5` is not on master; `mojo/middle/coro.py:1736`
  and `:1744` are still `if callee is not None:` (the
  refuse-multi-slot old form, both raise sites above);
  `mojo/tsolve/solve.py:352` and `:356` are still
  `if rep is not None:` (tsolve q4); and
  `mojo/backend_gimple/module_gen.py:8594-8595` is still
  `_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:` — the subscript `_aapi`
  truthiness fix named in the brief is, by git-tip
  evidence, not a landed commit (queued in the sibling
  tree after build6; `1d3fba2a5` does not touch
  `module_gen.py`). `DBG53` has **0 hits** in `*.py` on
  master (`git grep DBG53 master` rc 1). Intervening-master
  discrimination since a20n665's `323e7aec6`:
  diff in `comptime.py`/`coro.py`/`tsolve/` =
  **0 lines** `323e7aec6..master`; `module_gen.py` does
  differ there (115-line stat, the mixed-dict-bind landing
  `ae4027b8a`/`b60c2350d`) but its diff greps 0 for
  `_aapi|_async_value_api|_slit`, and the backend diff
  (`emit_calls.py`/`emit_exprs.py`/`module_gen.py`/
  `emit_loops.py`) greps 0 for
  `_slit|_aapi|DBG53|_eci|refuse_multi` — so the
  print-separator/`_slit` rc0 family (funcs/41/43 at
  a20n620) has no landed fix on master either, and no
  n542 successor commit touches it.

**No gb30 burned in this lane, justification recorded:**
the walls were re-checked immediately before the decision
by the ancestry above and stand on master (`1d3fba2a5`
unlanded with no successor, subscript fix uncommitted by
git-tip evidence, print-sep no diff), so closing-sequence
steps (c)-(d) are not attempted on this base. A build here
would only re-measure a20n620 RED + a20n619 corpus RED on
an rc0-linked binary lacking the unlanded fixes (BinOp
q1/t5, refuse x104, tsolve q4, print-sep funcs/41+43,
subscript/unpack) and cannot yield `identical` probes or
a binary `fire_compiler.py` dump rc0 — hence the skip, not
a fresh binary verdict. No sibling/CAS binary is claimed
as proof; no `--no-cache` used; no cas.py bug proven or
claimed.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n672-pin`): **PASS, 20 shapes** ("a function
VALUE read through a module alias is a real function value
in the per-file compile (20 shapes)"), peak 0.3 GB, exit
0. 20/20 is the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree, absolute paths):
`python3 <tree>/fire.py --dump <tree>/fire_compiler.py`
-> exit 0, peak 0.3 GB, `fire_compiler.ci`
**10,541,176 bytes** (non-empty), `fire_compiler.ast`
2,191,171 bytes, `fire_compiler.tok` 3,248,471 bytes,
0 `KeyError` lines. Locus 3's reference half stays CLEAN
at `6306681e4`. Binary half remains unmeasured from this
base: no binary was built here.

Gate clause (criterion 2), state-checked read-only
(nothing outside bugs/focus edited):
`bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3607`, disabled at `:3617`
on both HEAD and master `6306681e4`, checked via
`git show master:tools/suite.py`), and that doc (bugs/
root) still records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable`
at `:100`; `myinterpreter.py`: `compile_to_gimple failed:
object is not an iterator` in the stage2 binary at
`:109-110`). Criterion 2 is therefore still externally
gated; no verdict is claimed for it here, and no
gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are
edited): `bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after this edit.

Verdict this round: **partial** (pin locus green 20/20
fresh, reference-half locus clean and fresh, emit_loops
discriminated CLEARED at ancestry, `1d3fba2a5` ancestry
answered NO on master/HEAD/FETCH_HEAD with 0 successor
commits; binary locus blocked by the standing a20n542
families — BinOp-left-drop, coro refuse-multi-slot,
print-separator/`_slit`, tsolve q4, subscriptable/unpack
incl. the `module_gen.py:8594-8595` `_aapi` site — at
their recorded RED disposition, gate clause still
disabled). This doc is NOT deleted: Done-when criterion
2 (full bootstrap chain past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical) is unmet and criterion
1's binary half (binary dump rc0 + non-empty `.ci` +
`identical` probes) is unmet as recorded and unmeasured
fresh this round. No production code changed, so no
stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) `1d3fba2a5` or its
successor LANDS on master — concretely the parent lands
it when n542's build7 round completes (subscript `_aapi`
truthiness fix in-tree awaiting build7, then
test_gimple + compile_stdlib + recount) — AND the
subscript/print-separator loci are cleared on master;
re-verify ancestry against the then-base first (n542 tip
beyond `1d3fba2a5`? `1d3fba2a5` an ancestor of master?),
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay 20/20; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested
memcap, no sibling/CAS binary as proof, no `--no-cache`)
— redo it after (a); do not reuse a20n619's binary as
proof; (d) binary `--dump fire_compiler.py` exit 0 + no
`KeyError` + non-empty `.ci`, plus
`selfhost_probe.py probe` `identical` verdicts (all corpus
shapes, not 10/18) and the a20n620 shapes (funcs/26
refuse, funcs/41+43 print-sep) now `identical`; (e) gate
owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete
this doc in the same commit, fix the then-live citers
above, and run `python3 tools/dangling_doc_refs.py
--ratchet` to zero-NEW.

## Census 2026-12-15 (a20n677): ancestry FIRST, read-only git on sibling

Resume lane `a20n677-codegen-selfhost-stage2-attrib`, branch
`work/a20n677-codegen-selfhost-stage2-attrib`, base HEAD
`57721fa6d3f84aa31b6d7a3b8e37b4eef1f450e8` (= `master` at claim;
`HEAD == master`). No production code is changed in this lane
(bugs/focus only). Sibling lane a20n542 was checked read-only
via git only — its worktree, files and processes were not
touched, read as proof, or waited on.

- `1d3fba2a5` **NOT landed**: `git merge-base --is-ancestor
  1d3fba2a5 master` rc=1 (likewise HEAD). The a20n542 tip
  (`work/a20n542-gir-selfhost-compiled-output-d`) is still
  exactly `1d3fba2a5515b2b2dbedc1e9065c4fd6d09f0146`
  ("compiled-binary: erased-None decline tests at three loci
  (BinOp fold, refuse pass, tsolve mul_of)"; parent
  `dc2381982`): **1 unique vs master**, **0 commits beyond
  it** (`1d3fba2a5..work/a20n542-...` empty), **no NEW commits
  beyond it**, master 407 ahead of the tip. The only local
  branch containing it is the a20n542 branch. Its diff vs
  parent `dc2381982` is exactly
  `mojo/middle/comptime.py` + `mojo/middle/coro.py` +
  `mojo/tsolve/solve.py` (3 files, +46/-8).
- emit_loops x13 **CLEARED** stands: `dc2381982` is an
  ancestor of master via `abf8ed030`.
  `b44d5772e..master` has 584 commits, 3 touching
  `emit_loops.py`: `dc2381982` plus `b78cb6562` (the unrelated
  proven-int fold) and its merge `3a4250f47`.
- Remaining walls STAND on master, verbatim (`git show
  master:<path>` == HEAD, diff 0 lines): `comptime.py:2237`
  `v = bindings.get(node.name)` in `_eci` (def `:2222`);
  `coro.py:1736` and `:1744` `if callee is not None:`;
  `tsolve/solve.py:352` and `:356` `if rep is not None:`;
  `module_gen.py:8594-8595`
  `_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:` (untouched by `1d3fba2a5`, which
  does not touch `module_gen.py`). `DBG53` 0 hits in `*.py`
  on master. Since a20n672's base `6306681e4` (12 commits,
  all doc landings), diff in `comptime.py`/`coro.py`/
  `tsolve/`/`module_gen.py`/`emit_loops.py`/`emit_calls.py`/
  `emit_exprs.py` is **0 lines**, and the backend diff
  greps 0 for `_slit|_aapi|_async_value_api|DBG53|_eci|
  refuse_multi` — print-separator/`_slit` rc0 (funcs/41/43)
  has no landed fix on master either.
- Gate clause: `bootstrap-stage2-dumps` still
  `disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
  `tools/suite.py:3617` (fanout `:3607`). Ratchet pre-edit
  rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare
  across 46 files, at/below baseline).

Pin + reference dump + pre-decision re-check follow in the
Status below; no gb30 decision is taken on this census alone.

## Status 2026-12-15 (a20n677): `1d3fba2a5` NOT on master (n542 tip exactly it, 1 unique, 0 beyond, no successor, no NEW commits); emit_loops CLEARED stands (`dc2381982` via `abf8ed030`, `b78cb6562` unrelated proven-int fold); remaining walls STAND on master `57721fa6d` (`_eci` `bindings.get`, coro `callee is not None`, tsolve `rep is not None`, `module_gen.py:8594-8595` `_aapi is not None`, print-sep/`_slit` no diff); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n677-codegen-selfhost-stage2-attrib`, branch
`work/a20n677-codegen-selfhost-stage2-attrib`, base HEAD
`57721fa6d3f84aa31b6d7a3b8e37b4eef1f450e8` (= `master` at claim,
at the census commit `fafde25da`, at the pin/reference measures,
and at the pre-decision re-check; `master` unchanged mid-round).
No production code is changed in this lane (bugs/focus only).
Sibling lane a20n542 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on. Census above committed first
(`fafde25da`), before any measurement verdict was recorded.

Ancestry FIRST (census above, repeated immediately before the
build decision; verdicts unchanged): `1d3fba2a5` is NOT an
ancestor of `master` or HEAD (rc 1 each). The a20n542 tip is
still exactly `1d3fba2a5515b2b2dbedc1e9065c4fd6d09f0146`
(parent `dc2381982`; `comptime.py`/`coro.py`/`tsolve/solve.py`
only, +46/-8): **1 unique vs master, 0 commits beyond it, no
NEW commits beyond it**, master 407 ahead of the tip. Per the
lane brief the parent lands it only when n542's build7 round
completes (subscript `_aapi` truthiness fix in-tree awaiting
build7, then test_gimple + compile_stdlib + recount + doc
Status) — none of that is a landed commit by git-tip evidence.
emit_loops `dc2381982` CLEARED stands via `abf8ed030`;
`b44d5772e..master` is 584 commits with 3 touching
`emit_loops.py` (`dc2381982`, `b78cb6562` proven-int fold,
`3a4250f47` merge) — discriminated, not a remaining-family fix.

Remaining walls STAND on master, verbatim at the re-check
(`git show master:<path>`): `comptime.py:2237`
`v = bindings.get(node.name)` in `_eci` (def `:2222`);
`coro.py:1736`/`:1744` `if callee is not None:`;
`solve.py:352`/`:356` `if rep is not None:`;
`module_gen.py:8594-8595` `_aapi = _async_value_api(...)` /
`if _aapi is not None:` (untouched by `1d3fba2a5`). `DBG53`
0 hits on master. Since a20n672's base `6306681e4` the diff
in `comptime.py`/`coro.py`/`tsolve/`/`module_gen.py`/
`emit_loops.py`/`emit_calls.py`/`emit_exprs.py` is **0 lines**
and greps 0 for `_slit|_aapi|_async_value_api|DBG53|_eci|
refuse_multi` — no subscript or print-separator/`_slit`
(funcs/41/43) fix has landed on master.

**No gb30 burned in this lane, justification recorded
explicitly:** the spawn condition for the sole gb30 build —
"successor LANDED on master AND subscript/print-sep loci
cleared" — is false on both counts at the pre-decision
re-check (successor unlanded with 0 successors; `_aapi` and
print-sep old forms standing). A build here would only
re-measure a20n620 RED (funcs/26 rc1 refuse-multi-slot,
funcs/41 rc0 32-line + funcs/43 rc0 87-line print-sep
`_slit` DIFFERENT) + a20n619 corpus RED (BinOp q1/t5 rc0
left-drop, q4 rc139 tsolve segv) on an rc0-linked binary
lacking the unlanded fixes, and cannot yield `identical`
probes or a binary `fire_compiler.py` dump rc0. No
sibling/CAS binary is claimed as proof; no `--no-cache`
used (no cas.py bug proven or claimed); no gate/bootstrap/
native/full-check run.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n677-pin`): **PASS, 20 shapes** ("a function
VALUE read through a module alias is a real function value
in the per-file compile (20 shapes)"), peak 0.3 GB, exit 0.
20/20 is the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree, absolute paths):
`python3 <tree>/fire.py --dump <tree>/fire_compiler.py`
-> exit 0, peak 0.3 GB, `fire_compiler.ci`
**10,541,176 bytes** (non-empty), `fire_compiler.ast`
2,191,171 bytes, `fire_compiler.tok` 3,248,471 bytes,
0 `KeyError` lines. Locus 3's reference half stays CLEAN
at `57721fa6d`. Binary half remains unmeasured from this
base: no binary was built here.

Gate clause (criterion 2), state-checked read-only
(nothing outside bugs/focus edited):
`bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3607`, disabled at `:3617`
on master `57721fa6d`), and that doc (bugs/ root) still
records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable`
at `:100`; `myinterpreter.py`: `compile_to_gimple failed:
object is not an iterator` in the stage2 binary at
`:109-110`). Criterion 2 is therefore still externally
gated (owner scope); no verdict is claimed for it here,
and no gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are
edited): `bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after this edit.

Verdict this round: **partial** (pin locus green 20/20
fresh, reference-half locus clean and fresh, emit_loops
discriminated CLEARED at ancestry, `1d3fba2a5` ancestry
answered NO on master/HEAD with 0 successor/NEW commits;
binary locus blocked by the standing a20n542 families —
BinOp-left-drop, coro refuse-multi-slot,
print-separator/`_slit`, tsolve q4, subscriptable/unpack
incl. the `module_gen.py:8594-8595` `_aapi` site — at
their recorded RED disposition, gate clause still
disabled). This doc is NOT deleted: Done-when criterion
2 (full bootstrap chain past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical) is unmet and criterion
1's binary half (binary dump rc0 + non-empty `.ci` +
`identical` probes) is unmet as recorded and unmeasured
fresh this round. No production code changed, so no
stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) `1d3fba2a5` or its
successor LANDS on master — concretely the parent lands
it when n542's build7 round completes (subscript `_aapi`
truthiness fix in-tree awaiting build7, then
test_gimple + compile_stdlib + recount) — AND the
subscript/print-separator loci are cleared on master;
re-verify ancestry against the then-base first (n542 tip
beyond `1d3fba2a5`? `1d3fba2a5` an ancestor of master?),
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay 20/20; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested
memcap, no sibling/CAS binary as proof, no `--no-cache`)
— redo it after (a); do not reuse a20n619's binary as
proof; (d) binary `--dump fire_compiler.py` exit 0 + no
`KeyError` + non-empty `.ci`, plus
`selfhost_probe.py probe` `identical` verdicts (all corpus
shapes, not 10/18) and the a20n620 shapes (funcs/26
refuse, funcs/41+43 print-sep) now `identical`; (e) gate
owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete
this doc in the same commit, fix the then-live citers
above, and run `python3 tools/dangling_doc_refs.py
--ratchet` to zero-NEW.

## Census 2026-12-15 (a20n682): ancestry FIRST, read-only git on sibling

Resume lane `a20n682-codegen-selfhost-stage2-attrib`, branch
`work/a20n682-codegen-selfhost-stage2-attrib`, base HEAD
`5a01d21b6c70ba2cc1c9b4d2fc7d6f3b91e1ed49` (= `master` at claim;
`HEAD == master`). No production code is changed in this lane
(bugs/focus only). Sibling lane a20n542 was checked read-only
via git only — its worktree, files and processes were not
touched, read as proof, or waited on, and no sibling tree was
inspected.

- `1d3fba2a5` **NOT landed**: `git merge-base --is-ancestor
  1d3fba2a5 master` rc=1 (likewise HEAD). The a20n542 tip
  (`work/a20n542-gir-selfhost-compiled-output-d`) is still
  exactly `1d3fba2a5515b2b2dbedc1e9065c4fd6d09f0146`
  ("compiled-binary: erased-None decline tests at three loci
  (BinOp fold, refuse pass, tsolve mul_of)"; parent
  `dc2381982`): **1 unique vs master**, **0 commits beyond
  it** (`1d3fba2a5..work/a20n542-...` empty, count 0), **no
  NEW commits beyond it**, master 427 ahead of the tip. The
  only local branch containing it is the a20n542 branch. Its
  diff vs parent `dc2381982` is exactly
  `mojo/middle/comptime.py` + `mojo/middle/coro.py` +
  `mojo/tsolve/solve.py` (3 files, +46/-8).
- emit_loops x13 **CLEARED** stands: `dc2381982` is an
  ancestor of master via `abf8ed030` (both rc 0).
  `b44d5772e..master` has 604 commits, 3 touching
  `emit_loops.py`: `dc2381982` plus `b78cb6562` (the unrelated
  proven-int fold) and its merge `3a4250f47`.
- Remaining walls STAND on master, verbatim (`git show
  master:<path>` == HEAD): `comptime.py:2237`
  `v = bindings.get(node.name)` in `_eci` (def `:2222`);
  `coro.py:1736` and `:1744` `if callee is not None:`;
  `tsolve/solve.py:352` and `:356` `if rep is not None:`;
  `module_gen.py:8594-8595`
  `_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:` (untouched by `1d3fba2a5`, which
  does not touch `module_gen.py`). `DBG53` 0 hits in `*.py`
  on master (`git grep DBG53 master` rc 1). Since a20n677's
  base `57721fa6d`, the diff in `comptime.py`/`coro.py`/
  `tsolve/`/`emit_loops.py`/`emit_calls.py`/`emit_exprs.py`
  is 0 lines and `module_gen.py` differs by only the 5-line
  bool-return-retkind addition (`579986cd8`, at
  `module_gen.py:~22161`); that 16-line combined diff greps
  0 for `_slit|_aapi|_async_value_api|DBG53|_eci|
  refuse_multi` — no subscript or print-separator/`_slit`
  (funcs/41/43) fix has landed on master either.
- Gate clause: `bootstrap-stage2-dumps` still
  `disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
  `tools/suite.py:3617` (fanout `:3607`). Ratchet pre-edit
  rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare
  across 46 files, at/below baseline).

Pin + reference dump + pre-decision re-check follow in the
Status below; no gb30 decision is taken on this census alone.

## Status 2026-12-15 (a20n682): `1d3fba2a5` NOT on master (n542 tip exactly it, 1 unique, 0 beyond, no successor, no NEW commits); emit_loops CLEARED stands (`dc2381982` via `abf8ed030`, `b78cb6562` unrelated proven-int fold); remaining walls STAND on master `5a01d21b6` (`_eci` `bindings.get`, coro `callee is not None`, tsolve `rep is not None`, `module_gen.py:8594-8595` `_aapi is not None`, print-sep/`_slit` no locus diff); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n682-codegen-selfhost-stage2-attrib`, branch
`work/a20n682-codegen-selfhost-stage2-attrib`, base HEAD
`5a01d21b6c70ba2cc1c9b4d2fc7d6f3b91e1ed49` (= `master` at claim,
at the census commit `105d98983`, at the pin/reference measures,
and at the pre-decision re-check; `master` unchanged mid-round,
HEAD ahead only by the doc-only census commit). No production
code is changed in this lane (bugs/focus only). Sibling lane
a20n542 was checked read-only via git only this round — its
worktree, files and processes were not touched, read as proof,
or waited on, and no sibling tree was inspected. Census above
committed first (`105d98983`), before any measurement verdict
was recorded.

Ancestry FIRST (census above, repeated immediately before the
build decision; verdicts unchanged): `1d3fba2a5` is NOT an
ancestor of `master` or HEAD (rc 1 each). The a20n542 tip is
still exactly `1d3fba2a5515b2b2dbedc1e9065c4fd6d09f0146`
(parent `dc2381982`; `comptime.py`/`coro.py`/`tsolve/solve.py`
only, +46/-8): **1 unique vs master, 0 commits beyond it, no
NEW commits beyond it**, master 427 ahead of the tip. Per the
lane brief the parent lands it only when n542's build7 round
completes (subscript `_aapi` truthiness fix in-tree awaiting
build7, then test_gimple + compile_stdlib + recount + doc
Status) — none of that is a landed commit by git-tip evidence.
emit_loops `dc2381982` CLEARED stands via `abf8ed030`;
`b44d5772e..master` is 604 commits with 3 touching
`emit_loops.py` (`dc2381982`, `b78cb6562` proven-int fold,
`3a4250f47` merge) — discriminated, not a remaining-family fix.

Remaining walls STAND on master, verbatim at the re-check
(`git show master:<path>`): `comptime.py:2237`
`v = bindings.get(node.name)` in `_eci` (def `:2222`);
`coro.py:1736`/`:1744` `if callee is not None:`;
`solve.py:352`/`:356` `if rep is not None:`;
`module_gen.py:8594-8595` `_aapi = _async_value_api(...)` /
`if _aapi is not None:` (untouched by `1d3fba2a5`). `DBG53`
0 hits on master. Since a20n677's base `57721fa6d` the diff
in `comptime.py`/`coro.py`/`tsolve/`/`emit_loops.py`/
`emit_calls.py`/`emit_exprs.py` is 0 lines and
`module_gen.py` differs only by the 5-line bool-retkind
addition (`579986cd8`); that 16-line combined diff greps 0
for `_slit|_aapi|_async_value_api|DBG53|_eci|refuse_multi`
— no subscript or print-separator/`_slit` (funcs/41/43) fix
has landed on master.

**No gb30 burned in this lane, justification recorded
explicitly:** the spawn condition for the sole gb30 build —
"successor LANDED on master AND subscript/print-sep loci
cleared" — is false on both counts at the pre-decision
re-check (successor unlanded with 0 successors; `_aapi` and
print-sep old forms standing). A build here would only
re-measure a20n620 RED (funcs/26 rc1 refuse-multi-slot,
funcs/41 rc0 32-line + funcs/43 rc0 87-line print-sep
`_slit` DIFFERENT) + a20n619 corpus RED (BinOp q1/t5 rc0
left-drop, q4 rc139 tsolve segv) on an rc0-linked binary
lacking the unlanded fixes, and cannot yield `identical`
probes or a binary `fire_compiler.py` dump rc0. No
sibling/CAS binary is claimed as proof; no `--no-cache`
used (no cas.py bug proven or claimed); no gate/bootstrap/
native/full-check run.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n682-pin`): **PASS, 20 shapes** ("a function
VALUE read through a module alias is a real function value
in the per-file compile (20 shapes)"), peak 0.3 GB, exit 0.
20/20 is the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8):
`python3 <tree>/fire.py --dump <tree>/fire_compiler.py`
-> exit 0, peak 0.4 GB, `fire_compiler.ci`
**10,550,737 bytes** (non-empty), `fire_compiler.ast`
2,191,171 bytes, `fire_compiler.tok` 3,248,471 bytes,
0 `KeyError` lines. Locus 3's reference half stays CLEAN
at `5a01d21b6`. Binary half remains unmeasured from this
base: no binary was built here.

Gate clause (criterion 2), state-checked read-only
(nothing outside bugs/focus edited):
`bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3607`, disabled at `:3617`
on master `5a01d21b6`), and that doc (bugs/ root) still
records its 2026-12-13 blockers (`fire.py`:
`compile_to_gimple failed: object is not subscriptable`;
`myinterpreter.py`: `compile_to_gimple failed:
object is not an iterator` in the stage2 binary).
Criterion 2 is therefore still externally gated (owner
scope); no verdict is claimed for it here, and no
gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are
edited): `bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit and post-census: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after this edit.

Verdict this round: **partial** (pin locus green 20/20
fresh, reference-half locus clean and fresh, emit_loops
discriminated CLEARED at ancestry, `1d3fba2a5` ancestry
answered NO on master/HEAD with 0 successor/NEW commits;
binary locus blocked by the standing a20n542 families —
BinOp-left-drop, coro refuse-multi-slot,
print-separator/`_slit`, tsolve q4, subscriptable/unpack
incl. the `module_gen.py:8594-8595` `_aapi` site — at
their recorded RED disposition, gate clause still
disabled). This doc is NOT deleted: Done-when criterion
2 (full bootstrap chain past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical) is unmet and criterion
1's binary half (binary dump rc0 + non-empty `.ci` +
`identical` probes) is unmet as recorded and unmeasured
fresh this round. No production code changed, so no
stdlib/`test_gimple` delta is owed or claimed.

Exact closing sequence, updated: (a) `1d3fba2a5` or its
successor LANDS on master — concretely the parent lands
it when n542's build7 round completes (subscript `_aapi`
truthiness fix in-tree awaiting build7, then
test_gimple + compile_stdlib + recount) — AND the
subscript/print-separator loci are cleared on master;
re-verify ancestry against the then-base first (n542 tip
beyond `1d3fba2a5`? `1d3fba2a5` an ancestor of master?),
do not duplicate fixes here; (b) re-run the pin (exact
Done-when command, gb8) — must stay 20/20; (c) sole gb30
fleet-form build, absolute out dir
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested
memcap, no sibling/CAS binary as proof, no `--no-cache`)
— redo it after (a); do not reuse a20n619's binary as
proof; (d) binary `--dump fire_compiler.py` exit 0 + no
`KeyError` + non-empty `.ci`, plus
`selfhost_probe.py probe` `identical` verdicts (all corpus
shapes, not 10/18) and the a20n620 shapes (funcs/26
refuse, funcs/41+43 print-sep) now `identical`; (e) gate
owner clears `bugs/gate-bootstrap-stage2-dumps.md` and
runs `make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete
this doc in the same commit, fix the then-live citers
above, and run `python3 tools/dangling_doc_refs.py
--ratchet` to zero-NEW.

## Census 2026-12-15 (a20n689): ancestry FIRST, read-only git on sibling

Resume lane `a20n689-codegen-selfhost-stage2-attrib`, branch
`work/a20n689-codegen-selfhost-stage2-attrib`, base HEAD
`53ac6adb6adb53cd98284de5dfec961e292aef8d` (parent landing;
`master` at `73c93b4ca5302ae0bd6b6b63caf53f2135bfed2e` at this
census). No production code is changed in this lane
(bugs/focus only). Sibling lane a20n683 was checked
read-only via git only — its worktree, files and processes
were not touched, read as proof, or waited on (its module_gen
locus is uncommitted in its tree per the lane brief; not
inspected here).

- n542 erased-None stack **LANDED**: `7489e4820` is an
  ancestor of both `master` and HEAD, and so are
  `dc2381982` (emit_loops pin), `1d3fba2a5` (erased-None
  decline tests) and `6a561f16a` (`_funcptr_target` async-api
  guard). Cleared forms verified at HEAD/`master`:
  `_eci` presence test `if node.name in bindings:`
  (`comptime.py:2245`, def `:2222`); coro refuse truthiness
  `if callee:` (`coro.py:1744`, `:1754`); tsolve `if rep:`
  (`solve.py:359`, `:363`, zero `rep is not None` hits);
  subscript `_aapi` truthiness `if _aapi:` (`module_gen.py:8604`,
  assignment `:8594`). The a20n682 standing forms for
  `_eci`/coro-refuse/tsolve/`_aapi` are gone.
- a20n683 11-error fix **NOT landed**: branch tip is still
  exactly `c34dd3259709b940674f4a9837ae9c68321090e7`
  (census-only, +38 doc lines, 1 file), **not** an ancestor
  of `master` or HEAD: 1 unique vs `master`, 23 behind it.
- `7489e4820..master` is 33 commits. Over
  `gimple_codegen.py`/`myinterpreter.py`/`module_gen.py`/
  `coro.py`/`emit_loops.py` the only touches are the zip
  binds (`712d0b7d6`/`d841ae488`), the mutator-None extension
  (`ed63114a4`/`90eaf54bb`, `module_gen.py` only) and
  `f.flush()` (`ca2e38bf7`/`73c93b4ca`); the combined diff
  over `gimple_codegen.py`+`myinterpreter.py`+
  `module_gen.py`+`coro.py` greps **ZERO** for
  `ParamFlow_use_ok|Interpreter_invoke|_bind_bracket_comptime|_invoke|ParamFlow`,
  and `myinterpreter.py`/`coro.py` have zero diff lines in
  the range (diffstat is exactly `gimple_codegen.py`,
  `emit_loops.py`, `module_gen.py`). Wall forms stand
  verbatim, `master` == HEAD: `myinterpreter.py:4443`
  `return self.interpreter.invoke(f, *_merged, **kwargs)`,
  `:8788` `bound = self.invoke(decorator, bound)`, `:12073`
  and `:12081` `self.invoke(func, *args, **kwargs)`, `:12201`
  `_bound = self._bind_bracket_comptime(obj, _attrs)`, and
  `coro.py:1970` `def use_ok(self, fd: N.FunctionDef, pname:
  str, visiting: set) -> bool:`.
- HEAD build wall verbatim (n685, `ab015d7f3`): 11 gcc
  errors — `ParamFlow_use_ok` conflicting types x2 plus
  pointer-from-int x9 at the `Interpreter_invoke`/
  `_bind_bracket_comptime` sites above, sole gb30 exit 1,
  peak 17.0 GB, no binary. No locus addressing them has
  landed since `7489e4820` by the grep above.
- Gate clause: `bootstrap-stage2-dumps` still
  `disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
  `tools/suite.py:3618` (fanout `:3608`) on both HEAD and
  `master`. Ratchet pre-edit rc=0 (539 `bugs/`-prefixed
  across 130 files, 73 bare across 38 files, at/below
  baseline).

Pin + reference dump + pre-decision re-check follow in the
Status below; no gb30 decision is taken on this census alone.

## Status 2026-12-15 (a20n689): n542 erased-None loci CLEARED on master (`7489e4820` stack YES); n683 11-error fix NOT landed (tip exactly `c34dd3259` census-only, `7489e4820..master` locus diff ZERO hits, invoke/`use_ok` forms stand verbatim); pin PASS 20/20 + reference dump clean fresh; NO gb30 burned (justification below); doc stays (partial)

Resume lane `a20n689-codegen-selfhost-stage2-attrib`, branch
`work/a20n689-codegen-selfhost-stage2-attrib`, base HEAD
`53ac6adb6adb53cd98284de5dfec961e292aef8d` (parent landing;
`master` at `73c93b4ca5302ae0bd6b6b63caf53f2135bfed2e` at the
census, at the pin/reference measures, and at the
pre-decision re-check; `master` unchanged mid-round, HEAD
ahead only by the doc-only census commit `017a5536e`). No
production code is changed in this lane (bugs/focus only).
Sibling lane a20n683 was checked read-only via git only this
round — its worktree, files and processes were not touched,
read as proof, or waited on, and its uncommitted tree was
not inspected. Census above committed first (`017a5536e`),
before any measurement verdict was recorded.

Ancestry FIRST (census above, repeated immediately before
the build decision; verdicts unchanged): `7489e4820` is an
ancestor of `master` and HEAD, and so are `dc2381982`,
`1d3fba2a5` and `6a561f16a`. The a20n682 standing loci are
therefore CLEARED — verified forms at HEAD/`master`:
`_eci` presence test `if node.name in bindings:`
(`comptime.py:2245`); coro refuse truthiness `if callee:`
(`coro.py:1744`, `:1754`); tsolve `if rep:` (`solve.py:359`,
`:363`); subscript `_aapi` truthiness `if _aapi:`
(`module_gen.py:8604`). a20n682 closing-sequence step (a)
for those four loci is done; do not duplicate them here.

The HEAD build wall nevertheless STANDS, and the a20n683
fix for it has **NOT landed**: tip is still exactly
`c34dd3259709b940674f4a9837ae9c68321090e7` (census-only,
+38 doc lines), not an ancestor of `master`/HEAD — 1 unique
vs `master`, 23 behind it. `7489e4820..master` (33 commits)
over `gimple_codegen.py`/`myinterpreter.py`/
`module_gen.py`/`coro.py`/`emit_loops.py` touches only the
zip binds, the mutator-None extension and `f.flush()`; the
combined diff greps ZERO for
`ParamFlow_use_ok|Interpreter_invoke|_bind_bracket_comptime|_invoke|ParamFlow`,
`myinterpreter.py` and `coro.py` have zero diff lines in
the range, and the wall forms stand verbatim `master` ==
HEAD: `myinterpreter.py:4443`
`self.interpreter.invoke(f, *_merged, **kwargs)`, `:8788`
`self.invoke(decorator, bound)`, `:12073`/`:12081`
`self.invoke(func, *args, **kwargs)`, `:12201`
`self._bind_bracket_comptime(obj, _attrs)`, and
`coro.py:1970` `def use_ok(self, fd: N.FunctionDef, pname:
str, visiting: set) -> bool:`. The wall verbatim (n685,
`ab015d7f3`): 11 gcc errors — `ParamFlow_use_ok`
conflicting types x2 plus pointer-from-int x9 at those
invoke/`_bind_bracket_comptime` sites, sole gb30 exit 1,
peak 17.0 GB, no binary.

**No gb30 burned in this lane, justification recorded
explicitly:** the spawn condition for the sole gb30 build —
"a20n683 fix landed on master" — is false at the
pre-decision re-check (tip census-only and unlanded; locus
diff zero hits; forms identical). A build here would exit 1
on the same 11 gcc errors n685 measured (peak 17.0 GB) and
cannot yield a binary dump rc0 or `identical` probes. No
sibling/CAS binary is claimed as proof; no `--no-cache`
used (no cas.py bug proven or claimed); no
gate/bootstrap/native/full-check run.

Pin (Done-when criterion 1), exact command
`python3 tools/memslot.py --gb 8 --label x -- python3
test_codegen_module_alias_function_value.py` (run as
`--label a20n689-pin`): **PASS, 20 shapes** ("a function
VALUE read through a module alias is a real function value
in the per-file compile (20 shapes)"), peak 0.3 GB, exit 0.
20/20 is the green expectation and it is met.

Reference half re-measured fresh this round (memslot gb8,
scratch cwd outside the worktree, absolute paths):
`python3 <tree>/fire.py --dump <tree>/fire_compiler.py`
-> exit 0, peak 0.4 GB, `fire_compiler.ci`
**10,548,556 bytes** (non-empty), `fire_compiler.ast`
2,191,171 bytes, `fire_compiler.tok` 3,248,471 bytes,
0 `KeyError` lines. Locus 3's reference half stays CLEAN
at `53ac6adb6`. Binary half remains unmeasured from this
base: no binary was built here.

Gate clause (criterion 2), state-checked read-only
(nothing outside bugs/focus edited):
`bootstrap-stage2-dumps` is still
`disabled='bugs/gate-bootstrap-stage2-dumps.md'` in
`tools/suite.py` (fanout at `:3608`, disabled at `:3618`
on both HEAD and master `73c93b4ca`), and that doc
(bugs/ root) still records its 2026-12-13 blockers
(`fire.py`: `compile_to_gimple failed: object is not
subscriptable` at `:100`; `myinterpreter.py`:
`compile_to_gimple failed: object is not an iterator` in
the stage2 binary at `:109-110`). Criterion 2 is therefore
still externally gated (owner scope); no verdict is
claimed for it here, and no gate/bootstrap was run.

Citers re-verified live (this doc stays, so none are
edited): `bugs/hard/README.md:32`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)`,
the recover-land remainder doc (deleted, fixed by 57470e80b),
`the container-repr worklist doc (deleted, closed 2026-12-22)`.
Ratchet pre-edit and post-census: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 73 bare across 38 files,
all at or below baseline); re-run after this edit.

Verdict this round: **partial** (pin locus green 20/20
fresh, reference-half locus clean and fresh, n542
erased-None loci discriminated CLEARED at ancestry+form;
binary locus blocked by the standing a20n683-owned
11-error build wall — `ParamFlow_use_ok` conflicting x2 +
invoke/`_bind_bracket_comptime` pointer-from-int x9 — with
its fix unlanded, gate clause still disabled). This doc is
NOT deleted: Done-when criterion 2 (full bootstrap chain
past `bootstrap-stage2-dumps` + `bootstrap-verify`
byte-identical) is unmet and criterion 1's binary half
(binary dump rc0 + non-empty `.ci` + `identical` probes)
is unmeasured fresh this round. No production code
changed, so no stdlib/`test_gimple` delta is owed or
claimed.

Exact closing sequence, updated: (a) the a20n683 11-error
fix LANDS on master — concretely the `ParamFlow_use_ok`
conflicting-types locus and the
`Interpreter_invoke`/`_bind_bracket_comptime`
pointer-from-int sites (its `module_gen.py` locus), with
any remaining compiled-output families it uncovers
dispositioned by its owner; re-verify ancestry against the
then-base first (n683 tip beyond `c34dd3259`? a fix commit
an ancestor of master? locus grep over the then-range
non-zero at those sites?), do not duplicate fixes here;
(b) re-run the pin (exact Done-when command, gb8) — must
stay 20/20; (c) sole gb30 fleet-form build, absolute out
dir (`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <ABS-out>`, no nested
memcap, no sibling/CAS binary as proof, no `--no-cache`)
— redo it after (a); (d) binary `--dump
fire_compiler.py` exit 0 + no `KeyError` + non-empty
`.ci`, plus `selfhost_probe.py probe` `identical`
verdicts; (e) gate owner clears
`bugs/gate-bootstrap-stage2-dumps.md` and runs
`make bootstrap` past `bootstrap-stage2-dumps` +
`bootstrap-verify` byte-identical; (f) only then delete
this doc in the same commit, fix the then-live citers
above, and run `python3 tools/dangling_doc_refs.py
--ratchet` to zero-NEW.

## Status 2026-12-30 — stage2's whole-closure compile does not finish

This blocks the doc: the bootstrap cannot reach stage3. Measured with the
stage1 `fire.ci` of `f803592bb`, `stage2/mojo --dump-full ../fire.py`.
Stage1 (Python) does the same compile in 26 min at 16 GB.

**Fixed already** (each was quadratic in the self-built binary only):
all-'i' list kinds released then rebuilt per append (`69c0ab880`); a region
compare rescanning a long string per call (`ffbfa6e83`).

**Still failing: memory.** With those fixes, `MOJO_GC_FACTOR=1`
`MOJO_GC_MB=2048` and an `-O2` runtime it ran 2 h and was killed at 55 GB
(cap 54), with 10.4 GB live in 138M objects at the last collection. At default
collector settings it passes 54 GB much sooner.

- Object count is the cost. The collector's block table is 16 bytes per slot at
  <=50% load, so 32-64 bytes per live object, and the pointer registries add
  more. In a 12 GB snapshot, `Malloc Large` (tables) was 6.3 GB and
  `Malloc Small` (objects) 3.7 GB.
- Frequent allocation sites seen in samples: `mojo_list_get_boxed` ->
  `_slot_box_cached` (a box kept per read slot), `mojo_set_add_str` ->
  `mojo_gc_strdup` under `infer._resolve_type`, `string_strip` ->
  `_str_fresh_copy`.
- `id(node) * 2 + 1` in `exprtypes._nid` lowers to `mojo_mul_word` /
  `mojo_add_words`, each classifying the word as maybe-string: `id()` is not
  inferred as an int.

**Next step:** find the live objects by site at a large point (a histogram in
`fire_gc.inc`'s sweep, by size and first word), then remove the largest source.
Candidates in order: the box cache, the fresh string copies, a smaller block
table entry.

**Open bug with `-O2` on the runtime** (`BOOTSTRAP_RT_OPT`, kept at `-O0`):
`# ERROR: compiling imported module 'mojo.middle.lambdareduce' ...
unsupported operand type(s) for +: 'str' and 'int'` (`cpp_core` in the next
run). Both `-O2` runs at default collector settings printed it; the `-O0` run
reached 40 GB without it. Likely the collector missing a live block; it may be
latent at `-O0`.

### Where the memory is (2026-12-31, `MOJO_GC_SITES=30`)

After 30 min (factor 1): 18.6 GB resident, 2.6 GB live in 38M objects; the run
is then still mostly parsing and solving. **No site dominates.** Largest:
`mojo_id` (256 MB table, 6M boxes, 5M of them from
`fire_compiler._scan_yield_bearing`); parser dicts under `_parse_funcdef`
(220 MB, 450k dicts); `Token` (140 MB, 3.7M); the rest is AST and solver nodes.
The 2.5 GB `MOJO_GC_FACTOR=1` allows as garbage, plus 16-32 B of block table and
registry per object and malloc rounding, make up the rest of the resident size.

So removing any one source cannot close the gap to stage1's 16 GB. The choice
is structural: (a) a runtime-owned size-class heap with mark bits beside the
blocks, replacing libc malloc plus a hashed block table (the collector's own
note calls this the larger shape); or (b) typed, compact representations for
the objects above (no box per `id()`, no dict per function node).

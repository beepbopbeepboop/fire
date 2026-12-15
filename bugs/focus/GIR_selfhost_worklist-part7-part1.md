SPLIT: GIR_selfhost_worklist-part7-part1-part1, GIR_selfhost_worklist-part7-part1-part2

# GIR self-host worklist part 7 part 1: the padding loop's keyword LOOKUP name must use the same `str` view as its key

Split from `bugs/focus/GIR_selfhost_worklist-part7.md` (hard). Part 7 normalised the keyword-argument
KEYS of a bare-statement call's `kwarg_dict` and `_kwarg_exprs` with the same-module `str` view
(`ggc._ggc_as_str`, commit 254d330b8, `mojo/backend_gimple/emit_stmts.py` ~7456-7467). The by-name
PADDING loop under it still reads its LOOKUP name through the imported `fire_compiler._as_str`
(`emit_stmts.py:7576`), while the value-receiving twin does that same read with `_ggc_as_str`
(`emit_calls.py:15331`). If `_as_str`'s `-> str` return type does not resolve at a module-level call
site in `emit_stmts.py` — the exact reason `_ggc_as_str` exists (its own docstring,
`emit_calls.py:2037-2044`) — the lookup name is an erased word and `_kwn_here in kwarg_dict` misses
even when the key is correct, so `my_func(5, b=20)` as a statement still passes `b`'s default (10).

The corpus cannot see this today, and part 7's own Done-when target is blind to it:
`tools/pydiff_corpus/funcs/26_kwargs_sorted_items.py` declares only `describe(**kwargs)` and
`keys_of(**kwargs)`, so every statement call in it is a `_pack_kwargs_slot_call` dict-packing call and
none reaches the padding loop. The minimal repro `test_kwargs_stmt.py` (`my_func(x, b=20)`) discards
the call's value and prints only `done`, so a wrong binding has no observable at all (it is an
`UNREGISTERED` estate entry in `test_suite.py` for that reason).

## Goal

Give the by-name padding half an observable corpus case, and make the loop's lookup name and its dict
key agree on one `str` view, so a statement-level call that binds a keyword to a DECLARED parameter
passes the keyword's value (`my_func(5, b=20)` prints 25, not the default's 15).

## Acceptance

- New `tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py` binds a keyword to a declared
  parameter at statement level in three shapes (in declaration order, out of order, omitted) and
  prints the bound value from the callee, so the default and the passed value are different lines of
  output. It is listed in `tools/pydiff_ok.txt`.
- `emit_stmts.py`'s padding loop normalises its LOOKUP name the way `emit_calls.py:15331` does
  (`ggc._ggc_as_str`), so key and lookup are one view; the reference output is unchanged (the
  reference's names are already `str`, so the helper is the identity there).
- The built self-hosted binary's `.ci` for funcs/41 is `identical` to the reference's, and funcs/26
  stays `identical`.
- The doc records which half of `_gen_stmt_ExprStmt` funcs/26 covers (dict packing through
  `_pack_kwargs_slot_call` → `_pack_kwargs_dict`) and which half funcs/41 covers (by-name padding
  into declared slots), with the measured verdicts.

## Done when

`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py` (the existing test, extended by this
part to probe funcs/26 AND funcs/41) prints `identical` for both programs and exits 0. It fails when
`SELFHOST_OUT` is unset, as it does today. The cheap, always-runnable reference half is
`python3 tools/pydiff.py tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py` → `1 programs: OK 1`.
The build the probe needs is the integrator's:
`python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>` (~15 min,
~10 GB); run the probe test under `python3 tools/memcap.py --limit-gb 8 -- ...`.

## Measured 2026-12-11 (this worktree)

- The reference compiled path is already correct for the three shapes: `python3 tools/pydiff.py` on
  the candidate program prints `1 programs: OK 1` (run under `tools/memslot.py --gb 8`, peak 0.2 GB),
  and `python3` on the same text prints `25`, `25`, `15`.
- The statement twin's lookup name is `emit_stmts.py:7576`
  `_kwn_here = _as_str(_kwn_names[_pos])`; the value twin's is `emit_calls.py:15331`
  `_kwn_here = _ggc_as_str(_kwn_names[_pos])`. Same assignment, different view — the asymmetry this
  part removes.
- `grep -rn "file=" tools/pydiff_corpus/` finds no `file=` keyword anywhere; the `print(file=...)`
  shape is part 2's case, not this one.

## Notes

- Keep part 7's funcs/26 probe: funcs/26 covers the `**kwargs` dict-packing half
  (`_pack_kwargs_dict`), and removing it would un-cover the landed 254d330b8 normalisation.
- Do not register `test_kwargs_stmt.py` and do not add it to `pydiff_ok.txt`: it has no observable
  (it prints `done` whatever the binding), which is why `test_suite.py` lists it as unregistered.
- If only the corpus + `_ggc_as_str` half can land here (the probe needs the integrator's binary),
  commit that and finish `CONTROL-STATUS: PARTIAL` naming the probe command above.

## Status (2026-12-11): partial fix landed, Done-when still open

Landed:

- `mojo/backend_gimple/emit_stmts.py` `_gen_stmt_ExprStmt`: the by-name padding loop's LOOKUP name
  `_kwn_here` is now `ggc._ggc_as_str(_kwn_names[_pos])`, the same view as the `kwarg_dict` keys
  and as the value twin's `emit_calls.py` `_kwn_here` line. It was `_as_str(...)`.
- `tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py`: `show(a, b=10, c=100)` bound at
  statement level in declaration order, out of order, omitted, and with one keyword. Registered in
  `tools/pydiff_ok.txt`. Reference (CPython and `tools/pydiff.py`) output is `1 20 30`, `1 20 30`,
  `1 10 100`, `1 20 100`, `1 10 7`, and `1 programs: OK 1`.
- `test_gir_selfhost_worklist_part7_part1.py` (quick, no compile): fails on the pre-fix source
  (lookup is `_as_str`) and passes now; also checks funcs/41 is registered and matches CPython.
- `test_gir_selfhost_worklist_part7.py` now probes funcs/26 AND funcs/41 with `SELFHOST_OUT`.
  Unset still FAILs.

Measured here: funcs/26 reference `1 programs: OK 1`. The fixed binary's `.ci` verdicts were not
measured (no self-host build in this lane).

Still open (the Done-when is not yet proven):

- Build the self-hosted binary and run the probe. Command:
  `python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>` (~15 min,
  ~10 GB), then
  `SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part7.py`.
  It must print `identical` for funcs/26 and funcs/41 and exit 0. Until then the doc stays.
- Once that passes, delete this doc with `git rm` and run `python3 tools/dangling_doc_refs.py --ratchet`.
- Not verified: whether the self-hosted `.ci` for funcs/41 is `identical` with the fix. The
  pre-fix self-hosted behavior (`my_func(5, b=20)` as a statement passing 10) is inferred from the
  doc's own measurement and the code path, not reproduced in this lane.
- Not changed, same shape, noted for the next pass: the padding loop's default-name lookup
  `_dflt_by_pos_s.get(_as_str(_slot_names_s[_pos]))` and its dict build `{_as_str(_dp[0]): ...}`
  still use `_as_str`. The value twin (`emit_calls.py`) also keeps `_as_str` there, so this
  change does not match it. Whether these need the same view is for the self-host probe to decide.

## Status (2026-12-13, lane a20n18-gir-selfhost-worklist-part7-pa): Done-when blocked by the self-host build, not by this loop

Measured on master `40f5fc509` (branch `work/a20n18-gir-selfhost-worklist-part7-pa`), no code
changed in this lane:

- The landed source half is present and pinned: `emit_stmts.py`'s padding loop reads
  `_kwn_here = ggc._ggc_as_str(_kwn_names[_pos])`, and
  `python3 test_gir_selfhost_worklist_part7_part1.py` (under `tools/memslot.py --gb 8`,
  peak 0.3 GB) PASSES both checks: the single padding lookup uses `ggc._ggc_as_str`, and
  funcs/41 is registered in `tools/pydiff_ok.txt` and matches CPython (`1 programs: OK 1`).
- A fresh self-host build from this HEAD does not produce a binary, so the probe cannot run:
  `python3 tools/memslot.py --gb 30 -- python3 tools/memcap.py --limit-gb 30 -- python3
  tools/selfhost_probe.py build <dir>` exits 1 with `build failed` — gcc rejects the
  generated `fire.ci`. Measured peak 17.8 GB against the 30 GB ceiling (a genuine compile
  failure, not a RESOURCE kill). First errors (repo-relative): `fire_compiler.py:10769`,
  `:10771`, `:10895`, `:11032` — `error: expected expression before '(' token` at
  semicolon-joined lines such as `self._advance(); return self._parse_funcdef([])`;
  further sites in `myinterpreter.py` (same shape, plus `error: invalid argument to gimple
  call` at `fire_compiler.py:11169`) and `gimple_codegen.py:5696-5697`. None of these is in
  the statement padding loop this doc owns; they are self-host build blockers in the
  generated closure, the same class sibling GIR lanes were fixing on 2026-12-13
  (branch `work/bug-gir-selfhost-worklist-part7-part1-pa`, commits `a1eee3275`/`a36daa727`,
  is the unlanded defaults-dict half — see below).
- A probe run against a copied binary from another lane's blocked tree was also measured
  and is NOT evidence for or against this doc: both programs came back `DIFFERENT` with
  thousands of diff lines, `KeyError: 'full'` on funcs/26 and non-UTF-8 output on funcs/41 —
  that binary's own lane records a universal crash. Discard it; only a binary built from
  the tree under test counts.

Still open, in order:

1. Land the self-host build blockers (the `fire_compiler.py`/`myinterpreter.py`/
   `gimple_codegen.py` gcc errors above) so `tools/selfhost_probe.py build <dir>` succeeds
   from master. This is the integrator/fleet step the doc already names; it is a programme
   of its own, not this part's ~1-hour scope.
2. Build once, then run `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`
   (funcs/26 dict-packing half AND funcs/41 by-name padding half). `identical` for both
   proves this doc; a `DIFFERENT` verdict's first diff lines name the remaining lookup.
   Note funcs/41 also exercises omitted defaults (`show(1)` -> `1 10 100`), which reach
   the deferred `_as_str` defaults dict at `emit_stmts.py` (`_dflt_by_pos_s` build and
   `.get(...)` probe) — that half is split out as
   `GIR_selfhost_worklist-part7-part1-part2` and its fix exists unlanded on branch
   `work/bug-gir-selfhost-worklist-part7-part1-pa` (`a1eee3275`, both sites to
   `ggc._ggc_as_str`); land it, or measure that it is not needed, before judging funcs/41.
3. Once both probes are `identical`, delete this doc in the same commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` (the chain closure in
   `GIR_selfhost_worklist-part7-part3` deletes this doc together with part 7 and part 2
   once funcs/42 also probes `identical`).

No behaviour was changed in this lane (the `_ggc_as_str` lookup fix and funcs/41 corpus
already landed 2026-12-11); this entry is the measurement and plan the next round needs.

## Status (2026-12-14, lane a20n286-gir-selfhost-worklist-part7-pa): reference re-verified, part-2 defaults fix now landed upstream, one gb30 build attempt TIME-killed before gcc

Measured on branch `work/a20n286-gir-selfhost-worklist-part7-pa` at `b9518ce5d`, no code
changed in this lane:

- Reference half, fresh: `python3 test_gir_selfhost_worklist_part7_part1.py` PASSES both
  checks (`1 padding lookup(s) ... use ggc._ggc_as_str`; funcs/41 registered and matches
  CPython). `python3 tools/pydiff.py tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py`
  and the same for `funcs/26_kwargs_sorted_items.py` both print `1 programs: OK 1`, exit 0.
  CPython on funcs/41 prints `1 20 30`, `1 20 30`, `1 10 100`, `1 20 100`, `1 10 7`.
  `python3 test_gir_selfhost_worklist_part7.py` with `SELFHOST_OUT` unset still FAILs
  (exit 1), as designed.
- Upstream change since the 2026-12-13 entry: step 2's predecessor is done. The part-2
  defaults-dict fix landed as `ed65308ad`, so all three sites in `emit_stmts.py` now use
  the one view: the `_dflt_by_pos_s` dict build (line 7969), the `_kwn_here` lookup
  (line 8000) and the defaults `.get(...)` probe (line 8011) are all `ggc._ggc_as_str`.
  Nothing in the padding loop still reads `_as_str`.
- One gb30 build attempt (the lane's single attempt): `python3 tools/memslot.py --gb 30 --
  python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build
  build/selfhost-a20n286`. Memslot queued first (92.0 of 96.0 GB in use, 2 ahead), then
  memcap killed it: `TIMEOUT ran 20.0 min > 20.0 min time limit`, peak 7.1 GB, exit 124,
  and the build directory stayed empty — no `mojo_selfhost` produced. This is a TIME
  failure, not a RESOURCE kill and not a gcc verdict: generation never finished, so no
  gcc diagnostics were reached and no `identical`/`DIFFERENT` probe verdict exists.
  First (only) errors from the build log, repo-relative, verbatim apart from the path
  prefix (printed twice):
  `# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13447): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused`
  Invocation disclosure: the nested memcap's default 20-minute wall was the limiter.
  The fleet blocker's own prescribed repro avoids the nesting:
  `python3 tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py build <dir>`
  ((the deleted CODEGEN self-host gcc-failures bug doc; fixed in 0df15425b), whose remaining families are the
  implicit-declaration, `(void *)` conversion and link-inline loci).

Still open, in order:

1. Re-run the build in the `--minutes 60` form above, from a tree whose binary is built
   by that build itself (no sibling/CAS binary as proof). If it is gcc-red, record the
   first gcc errors verbatim; they belong to the fleet blocker doc, not to this loop.
2. On a produced binary, run `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`
   (funcs/26 dict-packing half AND funcs/41 by-name padding half). `identical` for both
   proves this doc; a `DIFFERENT` verdict's first diff lines name any remaining lookup.
3. Once both probes are `identical`, delete this doc in the same commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` (the chain closure in
   `GIR_selfhost_worklist-part7-part3` deletes this doc together with part 7 and part 2
   once funcs/42 also probes `identical`).

No behaviour was changed in this lane (lookup fix, part-2 defaults fix and funcs/41 corpus
all landed earlier); this entry records the fresh reference verdicts, that the part-2
predecessor has landed, and the one build attempt's TIME verdict with the corrected
next command. No compiled-path code was touched, so no stdlib/test_gimple run is owed.

## Status (2026-12-14, lane a20n331-gir-selfhost-worklist-part7-pa, round 2): reference halves fresh-green, no gb30 (fleet green still unreported, a20n320 in flight), doc stays

Branch `work/a20n331-gir-selfhost-worklist-part7-pa` at base `2a30150fe`.
No code changed in this lane; the only edit is this Status. The landed
source half is unchanged and present: all three padding-loop sites in
`emit_stmts.py` use the one view (`_dflt_by_pos_s` build line 7969,
`_kwn_here` lookup line 8000, defaults `.get(...)` probe line 8011, all
`ggc._ggc_as_str`), and the earlier deleted gcc-failures blocker doc's
fix `0df15425b` is an ancestor of this base (named by hash only; that
doc's path is not cited here).

Regression check first, per scope: the regressed-build doc's latest
Status (a20n304 round 1) records the scan fix `b4c7e0669` landed on
master via `237042a19` (verified an ancestor of this base), the
per-module `full_arg_pairs` refusal gone, pin/neighbours/`stdlib-syntax`
green — but the fleet gb30 confirmation still pending, the doc not
deleted, and no fleet green reported. The sibling confirmation lane
a20n320's branch sits at that same land commit `237042a19` with no
confirming commit yet, so its gb30 build is still in flight on this
base lineage. Per scope the gb30 build is therefore NOT run this
round (it runs only once the regression doc reports fleet green on
master; running it now would duplicate the sibling lane's in-flight
same-base build). No probe verdict is claimed.

For the record, the still-unconfirmed regression's first diagnostic
verbatim (lane a20n296 measurement at base `828400795`, as filed in
that doc; not re-measured here because no build was run):

```
# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused
mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
```

Reference halves re-measured fresh on this tree today, unchanged:

- `python3 test_gir_selfhost_worklist_part7_part1.py` under an 8 GB
  memslot: PASS both checks (`1 padding lookup(s) ... use
  ggc._ggc_as_str`; funcs/41 registered and matches CPython), peak
  0.3 GB, child exit 0.
- `python3 tools/pydiff.py tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py`
  and the same for `funcs/26_kwargs_sorted_items.py`, each under an
  8 GB memslot: `1 programs: OK 1`, exit 0, peak 0.2 GB each.
  CPython on funcs/41 prints `1 20 30`, `1 20 30`, `1 10 100`,
  `1 20 100`, `1 10 7` (the by-name padding half); funcs/26 stays the
  `**kwargs` dict-packing half.
- `python3 test_gir_selfhost_worklist_part7.py` with `SELFHOST_OUT`
  unset still FAILs naming `SELFHOST_OUT`, exit 1, as designed.

Next step, unchanged and still exactly one build + probe once the
upstream self-host build is reported fleet green again (fix owned
outside this doc): rebuild with the fleet gb30 form
(`python3 tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py build <abs-out>`,
no nested `memcap.py` wrapper — nesting caused the a20n286 TIME
kill), then
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`
requiring `identical` for both funcs/26 and funcs/41. Only on that
observed verdict: delete this doc in the same commit and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero NEW citations
(the chain closure in `GIR_selfhost_worklist-part7-part3` deletes
this doc together with part 7 and part 2 once funcs/42 also probes
`identical`).

No behaviour was changed in this lane (lookup fix, part-2 defaults
fix `ed65308ad` and funcs/41 corpus all landed earlier); this entry
records the fresh reference verdicts and why no gb30 build was run.
No compiled-path code was touched, so no stdlib/test_gimple run is
owed.

## Status (2026-12-14, lane a20n403-gir-selfhost-worklist-part7-pa): sole gb30 build green, Done-when probe DIFFERENT for both — doc stays

Branch `work/a20n403-gir-selfhost-worklist-part7-pa` at base
`b051cb759`, whose ancestors include the fleet-green close
`3169f082c`. No code changed in this lane; the only edit is this
Status. The landed source half is present at the current loci in
`emit_stmts.py`: defaults-dict build line 7997, padding LOOKUP
line 8028 and defaults `.get(...)` probe line 8039, all
`ggc._ggc_as_str`.

Reference half, fresh on this tree:

- `python3 test_gir_selfhost_worklist_part7_part1.py` under an 8 GB
  memslot: PASS both checks (`1 padding lookup(s) ... use
  ggc._ggc_as_str`; funcs/41 registered and matches CPython), peak
  0.3 GB, exit 0.
- `python3 tools/pydiff.py` on funcs/41 and funcs/26 under an 8 GB
  memslot: `2 programs: OK 2`, exit 0, peak 0.4 GB. CPython on
  funcs/41 prints `1 20 30`, `1 20 30`, `1 10 100`, `1 20 100`,
  `1 10 7`.
- `python3 test_gir_selfhost_worklist_part7.py` with `SELFHOST_OUT`
  unset still FAILs naming `SELFHOST_OUT`, exit 1, as designed.

One sole build attempt (this lane's only build; reference green
first): `python3 tools/memslot.py --gb 30 --minutes 240 --
python3 tools/selfhost_probe.py build <abs-out-dir>` (no nested
memcap). Memslot queued first (60.0 of 96.0 GB in use, 5 ahead),
then the build succeeded: `built .../mojo_selfhost`, memcap peak
17.2 GB under the 30 GB ceiling, child exit 0, binary produced
from this tree (no sibling/CAS binary used). So the build is
green at this base; the probe below is the first from-tree
Done-when verdict for this doc.

Done-when probe, `SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part7.py` requiring `identical`:
exit 1, `DIFFERENT` for both programs —

```
26_kwargs_sorted_items       rc=0    utf8-ok DIFFERENT (721 diff lines)
41_kwargs_statement_fixed_param rc=0    utf8-ok DIFFERENT (8 diff lines)
FAIL: probe reported a difference (or did not report 26_kwargs_sorted_items)
FAIL: probe reported a difference (or did not report 41_kwargs_statement_fixed_param)
```

First diff lines verbatim for funcs/41 (the whole diff is these
two hunks; generated-file line numbers):

```
@@ -1457 +1457 @@
-  _t8 = (int64_t)10;
+  _t8 = (int64_t)100;
@@ -1473 +1473 @@
-  _t14 = (int64_t)10;
+  _t14 = (int64_t)100;
```

These are the two omitted-`b` shapes (`show(1)` at program line
8 and `show(1, c=7)` at program line 10): the self-hosted `.ci`
fills `b` with `c`'s default 100 instead of `b`'s 10. Every
explicit-keyword shape matches the reference (`b=20`/`c=30` in
both orders, and `show(1, b=20)` with `c` defaulting to 100), so
the padding LOOKUP this doc owns is observably working in the
self-hosted binary; the remaining funcs/41 defect is in the
omitted-default resolution (the defaults-dict build at line 7997
and/or its `.get(...)` probe at line 8039, or the provenance of
`_dflts`/`_slot_names_s` feeding them), not in the explicit-key
lookup.

First diff lines verbatim for funcs/26 (721 diff lines in all,
dominated by temporary-declaration type divergence):

```
@@ -2099 +2099 @@
-  MojoDict * _t2;
+  MojoList * _t2;
@@ -2101,7 +2101,7 @@
-  int64_t _t4;
-  char * _t5;
-  int64_t _t6;
-  char * _t7;
-  MojoDict * _t8;
+  MojoDict * _t4;
+  int64_t _t5;
+  char * _t6;
+  int64_t _t7;
+  char * _t8;
```

Still open, in order:

1. Next round, read the omitted-default path in
   `_gen_stmt_ExprStmt` first (`_dflts` provenance, the line-7997
   dict build and the line-8039 `.get(...)` probe): in the
   self-hosted binary the omitted-`b` lookup returns `c`'s
   default. Do not re-edit the landed LOOKUP line (8028) for
   this; it is proven by the explicit-key shapes above.
2. Diagnose the funcs/26 temporary-type divergence (721 diff
   lines) separately; it is broader than the defaults locus.
3. Rebuild once from the fixed tree (fleet gb30 form, no nested
   memcap), then `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part7.py` must print `identical`
   for both funcs/26 and funcs/41. Only on that observed verdict:
   delete this doc in the same commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero NEW
   citations, repairing the parent SPLIT line and citations of
   this doc to name the closing commit.

No behaviour was changed in this lane (lookup fix, part-2
defaults fix `ed65308ad` and funcs/41 corpus all landed
earlier); this entry records the first green from-tree build at
this base, the resulting DIFFERENT verdicts with their first
diff lines, and the locus they name. No compiled-path code was
touched, so no stdlib/test_gimple run is owed. No retry build
was run (sole-build scope for this lane).

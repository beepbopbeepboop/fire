# GIR self-host worklist part 9 part 3: `first_negative(items)` in params/21 keeps its untyped `items` as a list in the self-hosted binary

Split from `bugs/focus/GIR_selfhost_worklist-part9.md` (hard). The parent's acceptance names two corpus
programs. Part 2 covers `funcs/32_recursion_accumulator.py` (`digits`). This part covers
`params/21_early_returns.py` (`first_negative(items)`, an untyped list parameter), which the parent
measured only as "also a list" on the reference path. Its self-host chain was never read.

## Goal

Make `first_negative`'s untyped `items` parameter keep its list type under the self-hosted binary. Run
part 1's `chain` subcommand on it first, because the step that differs may be the same one part 2 finds
for `digits:acc` (then this part only needs its own test to pass once part 2 lands), or a different one.

## Acceptance

- `python3 tools/selfhost_probe.py chain <dir> first_negative:items --file
  tools/pydiff_corpus/params/21_early_returns.py` shows all four steps identical on both sides, after
  this part's change.
- Under the built self-hosted binary, `tools/selfhost_probe.py probe <dir>
  tools/pydiff_corpus/params/21_early_returns.py` reports `identical`.
- The reference output for params/21 is unchanged.

## Done when

New test `test_gir_selfhost_worklist_part9_first_negative.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/params/21_early_returns.py` and
asserts the verdict is `identical`. It fails when `SELFHOST_OUT` is unset and names the variable.
Run it with `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_first_negative`.

## Notes

- Ordering: start after part 2 is landed, or with part 2's `chain` reading in hand. If the reading is
  the same step as part 2's, do not fix it twice: part 2's commit should already make this program
  `identical`, and this part then lands only its test and deletes this doc.
- If it differs at a step part 2 did not touch, fix it at that step, in the same way part 2 is
  required to: one place, no second route to the container type.
- The parent's `test_gir_selfhost_worklist_part9.py` runs both programs and stays until this part and
  part 2 have both landed; then delete the parent doc in the same commit as the last of them.

## Status (2026-12-11, worker part9-part3): reference chain measured, test landed, self-host step still unread

Landed in this round (coverage, no compiler change):
- `test_gir_selfhost_worklist_part9_first_negative.py`: the Done-when test. With `SELFHOST_OUT`
  unset it fails and names the variable (verified). With it set it runs
  `tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/params/21_early_returns.py`
  and requires exit 0 and an ` identical ` verdict. It has NOT been run against a binary here.
- `test_gir_selfhost_worklist_part9_part3.py`: a second reference-path pin for
  `first_negative:items` (the trace landed in `12cae84a2`; this pins its output on params/21).
  Passes on the reference path (`python3 -m unittest test_gir_selfhost_worklist_part9_part3`, OK).

### Reference reading for params/21 (measured here, `fire.py --dump-full`, `GMH_PARAM_CHAIN=first_negative:items`)

    PARAM-CHAIN first_negative.items container_obs=['MojoList *'] noncontainer_obs=[] container_types='MojoList *' inferred='MojoList *'

How this differs from digits (the part-2 reading):

- All three call sites of `first_negative` are list literals in `main()` (`[]`, `[3, 0, -2, -9]`,
  `[1, 2]`). There is no forwarding call, so the parent doc's forwarding hypothesis
  (`digits(n // 10, acc)`) does not apply here at all.
- `noncontainer_obs` is empty, not `['n']`, so step 2 contributes nothing on the reference path.
- The whole answer comes from step 1: the `ListExpr` arm of `_static_arg_container`
  (`mojo/backend_gimple/module_gen.py` ~23231), which returns `'MojoList *'` before it touches
  any caller state or the `_fn_by_name` capture.

Consequence for the fix: digits and first_negative both reach the container answer through the
same literal arm. If the binary's step 1 is wrong, it is wrong for both programs, and the fix
belongs in that one place, shared with part 2. If step 1 matches on the binary, the difference
is at step 3 or 4, and the two parts may need different steps. That is the reading the integrator
must make, not this part.

### Decision and plan for the integrator (needs the self-host binary; not built here)

The binary is the only place the self-host values exist. This round did not build it (about 15 min,
10 GB, the integrator's run). `chain` (part 1) is not on master yet, so read the trace directly:

1. Build: `python3 tools/selfhost_probe.py build <dir>`.
2. On the binary, run the program with the same trace on:
   `GMH_PARAM_CHAIN=first_negative:items <dir>/mojo_selfhost run --dump-full 21_early_returns.py`
   (copied to a scratch dir), and take the `PARAM-CHAIN first_negative.items ...` line from stderr.
   Compare field by field with the reference line above. Also run the same for `digits:acc` to
   compare with part 2's reading.
3. Take the first differing field and act on it (chain order):
   - `container_obs` differs: the literal arm did not fire on the binary, or the call-site loop in
     `main()` was not walked. Read `_static_arg_container` and its call loop (~22380-22430).
   - `container_obs` equal, `noncontainer_obs` non-empty: something was recorded as a non-container
     argument for `first_negative`. Read `_gmh_is_noncontainer_arg` and `_confident_scalar_locals`.
   - `container_types` differs (None while obs is set): `_gmh_resolve_param_containers`, the
     `len(_types) == 1` check on the unanimous set (~13084).
   - `inferred` differs (None while types is set): the `for _fn in _pct` loop in
     `_gmh_reconcile_param_container_kinds` (~12444-12502), which reads `_pct` through
     `getattr(self, '_param_container_types', None) or {}`.
4. If all four fields match on the binary but `probe` still reports DIFFERENT, the defect is not in
   the chain. It is at step 5, `funcs_shared._param_ctype` (~738), or in the emitted signature. Then
   this doc's goal cannot be met by a chain fix. Report that and file the new step.
5. Whatever step is fixed, fix it in one place, with no second route to `MojoList *`. Do not loosen
   the `cur is None` veto in `_gmi_apply_call_site_param_evidence` (part 2's note).

Done when: the `probe` verdict is `identical` on the binary, both
`test_gir_selfhost_worklist_part9_first_negative.py` (with `SELFHOST_OUT`) and
`test_gir_selfhost_worklist_part9_part3.py` pass, and then `git rm` this doc and run
`python3 tools/dangling_doc_refs.py --ratchet` in that same commit. The parent
`test_gir_selfhost_worklist_part9.py` stays until part 2 also lands.

Not established by this round: any self-host value. Nothing about the binary is claimed here.

## Status (2026-12-11, worker part9-part3-2): step-by-step audit of the literal path; no compiler change; the binary probe is the only remaining step

This round landed the audit below and re-ran the existing tests. It changed no compiler
code, on the same principle the parent doc's fifth round applied: a change to the chain
without the probe result is a guess the gate cannot tell apart from a real fix. The audit
finds no step of THIS program's chain that can differ on the binary, so the expected
verdict is `identical` and the remaining measurement is confirmatory, not exploratory.

### Re-verified on this branch (no binary needed)

- `fire.py --dump-full tools/pydiff_corpus/params/21_early_returns.py` emits
  `int64_t first_negative_815e8f (MojoList * items)` — prototype (`.ci` line ~1053) and
  definition (~1157) agree. The reference is correct and unchanged.
- `GMH_PARAM_CHAIN=first_negative:items` prints the same line the Status above records:
  `container_obs=['MojoList *'] noncontainer_obs=[] container_types='MojoList *'
  inferred='MojoList *'`.
- Tests, each under `tools/memslot.py --gb 8`: `test_gir_selfhost_worklist_part9_part3.py`
  2/2 OK; `test_gir_selfhost_worklist_part9_part1.py` 7/7 OK — the step-5 fix `42900519d`
  is an ancestor of this branch's merge-base and intact; `test_gir_selfhost_worklist_part9_first_negative.py`
  fails with `SELFHOST_OUT` unset and names the variable (its designed behavior; the
  integrator runs it with the binary). `python3 tools/dangling_doc_refs.py --ratchet`: clean.

### Step-by-step audit of the chain this program actually exercises

params/21's three `first_negative` call sites are all list literals in `main()`, so the
chain takes the LITERAL path at every step. Each step checked against the self-host rules
this file documents and the runtime's actual `.get`/`in` semantics (reading only, no build):

1. **Collection** — `_static_arg_container` (module_gen.py ~23231), call loop ~24147-24190.
   The `ListExpr`/`TupleExpr` arm returns `'MojoList *'` before touching any state — no
   `_fn_by_name` capture, no `.get`. The caller loop `for caller_name, body in
   _caller_bodies:` is a plain multi-target unpack over a real list of `(name, body)`
   tuples — the one shape `mojo/middle/closures.py` ~536-549 records as "confirmed safe"
   (the broken shapes are a two-name target over `.items()`, a comprehension, or a `zip`
   pair — the fixes at ~13386-13389 and ~12795-12797). `_free_params.get(callee)` HITS for
   every callee this program records (`first_negative` is a program function). Builtins
   (`print`/`range`/`len`) miss it: on the reference the miss is `None` and the loop
   `continue`s; on the binary the miss is the truthy None box, so the loop runs on — but
   `_record_param_container` (~23208) records only the three container ctypes
   (`'MojoDict *'/'MojoList *'/'MojoSet *'`) and rejects everything else, and a builtin
   argument's `_static_arg_container` answer is `None` (a non-literal, non-Ident argument)
   or, for the IdentExpr arm reading a one-arg `.get` miss as the box (~23301-23303), a
   non-ctype word that is not one of the three. Either way nothing is recorded for a
   builtin on either path, so the only container evidence for `first_negative.items` is the
   three literals in `main()`, collected identically on both paths.
2. **Non-container recording** — `_gmh_is_noncontainer_arg` (~13320). A ListExpr argument
   gets the scalar walk's `void *` (the function's own docstring says so), which is
   neither `is_word` nor `is_c_int`/`is_cpp_bool`, so it returns False BEFORE the
   `_confident_scalar_locals` read. `noncontainer_obs` stays empty on both paths — the
   reference line confirms. (The parent doc's fifth-round claim that
   `_confident_scalar_locals` is "WRITTEN nowhere in mojo/" is stale —
   `mojo/middle/resolve_shared.py` ~2812-2815 writes it per function, since `82884f350`
   2026-11-18 — but it changes nothing here: a literal argument never reaches that read.)
3. **Resolve** — `_gmh_resolve_param_containers` (~13376): already membership-based
   (the ~13393-13397 fix); the unanimous set `{'MojoList *'}` resolves with the empty
   `_ncm`.
4. **Reconcile** — `_gmh_reconcile_param_container_kinds` (~12736): the second loop writes
   `_inferred_param_types['first_negative']['items'] = 'MojoList *'` through the membership
   form (~12828-12835). The `_pbns`/`_mkns` guards (~12775-12776, ~12815-12816) read a
   one-arg `.get(_fn)` miss — the shared None box on the binary, truthy — then test
   `_pname in _pbns`. That `in` lowers through the ordinary membership dispatch
   (`mojo_in_dispatch_int`/`_str`, runtime/fire_runtime.c ~13405/~13469): the None box is
   not 0, not a lazy range, not a registered dict/list/set, so every arm falls through to
   `return 0` — False — and the guard does not skip. (The tagged-word arm that would raise
   TypeError instead, `mojo_word_contains`, is only reached for a float/pointer-mixed or
   kind-mixed-yield container, not a `.get` result; and there is no try/except around the
   three reconcile call sites, so anything raised there would be visible, not a silent
   drop.) The evidence is written on both paths.
5. **Signature** — `funcs_shared._param_ctype` (~750): part 1's fix (`42900519d`, an
   ancestor of this branch) consults `_callsite_container_ctype` — the unanimous
   `_param_container_types` answer — at the bare-default point (~792-793), so the signature
   no longer depends on step 4 having run first. If the binary's steps 1-4 match the
   reference, the binary's signature is `MojoList *` with or without step 4's write.

### What this means for the integrator's measurement

No binary-divergence shape is identified anywhere on the literal path this program
exercises. Both candidates the parent doc's rounds left open are dead for THIS program:
the `.get(k, ())` rewrite (fifth round's own conclusion — a registered empty list cannot
answer `in` True), and the `_confident_scalar_locals` box (a literal argument never reaches
it). The expected reading is therefore: the binary's four chain fields match the reference
line above, and — with part 1's step-5 fix in the build — the probe reports `identical`.
This program may never have diverged on the binary at all: the parent measured `digits`
there but never this one, and `digits`' forwarding call (`digits(n // 10, acc)`) reaches
the `IdentExpr` arm and the non-container recorder, which this program's literal call sites
never touch.

The measurement that remains is confirmatory, and it is the one step this part cannot do
(the build is the integrator's, ~15 min / 10 GB):

1. `python3 tools/selfhost_probe.py build <dir>` (master's `chain` subcommand, `13d39d381`,
   is what this part's acceptance uses; it is not on this branch but is on master).
2. `python3 tools/selfhost_probe.py chain <dir> first_negative:items --file
   tools/pydiff_corpus/params/21_early_returns.py` — compare field by field with the
   reference line above. If a field differs, the decision tree in the Status above applies
   at that step; the audit above names the exact functions and the runtime arms each step
   rests on.
3. `python3 tools/selfhost_probe.py probe <dir> tools/pydiff_corpus/params/21_early_returns.py`
   and `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_first_negative`
   — both must report `identical`. Then `git rm` this doc and run
   `python3 tools/dangling_doc_refs.py --ratchet` in that same commit.

If the probe reports DIFFERENT while all four chain fields match, the defect is not in the
chain: step 5 is already fixed (`42900519d`), so it is in the emitted signature/prototype
itself — diff the `.ci` (`probe ... -v`) and file the new step. The parent
`test_gir_selfhost_worklist_part9.py` stays until part 2 (`funcs/32`, `digits`) also lands.

## Status (2026-12-11, worker part9-part3-3): root-cause fix for `_free_params.get()` crash on builtins

> **Corrected by the round below (2026-12-11, worker part9-part3-2).** The
> `.get()`-miss mechanism asserted here ("the shared None box is truthy, so
> `if not pnames` never declines and `len(pnames)` raises") is not what the
> compiled path does for these loops: when `_free_params`'s value type is
> inferred, `.get` lowers to `mojo_dict_get_int` and the miss is a NULL
> `MojoList *` (`mojo_list_len(NULL) == 0`), and when it is unknown the miss
> is a box read whose `if not` goes through `mojo_truthy_word` (kind 'n' → 0).
> The code change below is still a correct hardening; its premise and its
> regression test were not. Read the newest Status section for the measured
> account and what actually remains.

This round found and fixed a root-cause bug the previous audit missed. The audit correctly
analyzed that `_record_param_container` filters non-container types, but it did not consider
that `len(pnames)` would crash on self-host when `pnames` is the truthy None box from a
`.get()` miss on a builtin.

### The bug

In `mojo/backend_gimple/module_gen.py`, five call-site loops used the pattern:
```python
pnames = _free_params.get(callee)
if not pnames:
    continue
for i, a in enumerate(call.args):
    if i >= len(pnames):  # crashes here on self-host for builtins
```

On the reference path, `_free_params.get('print')` returns `None`, `if not None` is True,
and the loop skips. On the self-hosted binary, a one-arg `.get()` miss returns the shared
None box (kind 'n'), which is truthy. So `if not pnames` is False, the code proceeds, and
`len(pnames)` calls `mojo_len_word` which raises TypeError for None boxes ("object has no
len()"). This crash occurs when processing builtin calls like `print(...)` in `main()`,
potentially before the `first_negative` calls are processed, preventing container evidence
from ever being collected.

The loops affected:
- Line ~23751: element-type recording loop
- Line ~24155: container-evidence collection loop (the one for `first_negative.items`)
- Line ~24260: struct-forwarder loop  
- Line ~24281: caller-param forwarding check
- Line ~25849: generator-observation loop

### The fix

Changed all five locations to use membership tests instead of `.get()` + truthiness,
consistent with other fixes in the same file (lines ~13393, ~12828):
```python
if callee not in _free_params:
    continue
pnames = _free_params[callee]
```

Also fixed two related `.get()` patterns in the chain:
- `_static_arg_container` IdentExpr arm (~23301): `_fwd.get(_n)` → `_n in _fwd`
- `_gmh_reconcile_param_container_kinds` guards (~12815): `.get(_fn)` → membership test

### Verification (reference path, no binary needed)

- New regression test `test_gir_selfhost_worklist_part9_part3_regression.py` (3/3 OK):
  demonstrates the old pattern crashes with simulated self-host box, verifies the new
  pattern works, and checks the source no longer contains the bad pattern.
- Existing tests still pass:
  - `test_gir_selfhost_worklist_part9_part3.py` 2/2 OK (chain pins for digits/first_negative)
  - `test_gir_selfhost_worklist_part9_part2.py` 3/3 OK (reference output pins)
  - `test_gir_selfhost_worklist_part9_part1.py` 7/7 OK (step-5 fix intact)
  All run under `tools/memslot.py --gb 8`.

### Remaining step (integrator)

The fix addresses the root cause identified by code inspection: the `.get()` miss + `len()`
crash on builtins. The previous audit's conclusion that the literal path is safe assumed
the loops complete; this fix ensures they do complete on self-host by skipping builtins
correctly via membership.

The confirmatory binary measurement remains:
1. `python3 tools/selfhost_probe.py build <dir>`
2. `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_first_negative`
   — must report `identical`
3. `python3 tools/selfhost_probe.py chain <dir> first_negative:items --file
   tools/pydiff_corpus/params/21_early_returns.py` — compare with reference line:
   `container_obs=['MojoList *'] noncontainer_obs=[] container_types='MojoList *' inferred='MojoList *'`

If the probe reports `identical`, delete this doc (`git rm`) and run
`python3 tools/dangling_doc_refs.py --ratchet` in that commit. The parent
`test_gir_selfhost_worklist_part9.py` stays until part 2 (`funcs/32`, `digits`) also lands.

## Status (2026-12-11, worker part9-part3-2): chain reads by membership, measured; the `len()` crash premise corrected; binary probe still the proof

This round completed the `.get()`-removal on the readers the chain's own steps use
(1, 2, 4 and 5) and corrected the previous round's diagnosis with a measurement
rather than a reading. No claim about the binary is made here; the Done-when test
still needs `SELFHOST_OUT`.

### The previous round's crash is disproved by the generated C

`fire.py --dump-full` on a 40-line replica of the two shapes shows what a one-arg
`.get()` miss actually lowers to:

- `_free_params` is a LOCAL dict whose stores are lists, so its value type is
  inferred. `_free_params.get(callee)` lowers to
  `_t41 = mojo_dict_get_int (_free_params, callee); pnames = (MojoList *)_t41;`
  and `if not pnames:` to `mojo_list_len (pnames) != 0`. A miss is NULL, and
  `mojo_list_len(NULL)` is 0 (`runtime/fire_runtime.c`), so the loop skips. No
  `len()` on a None box, no crash.
- the same pattern on a dict PARAMETER (value type unknown) lowers `.get` to
  `mojo_dict_get_boxed` and `if not pnames:` to `mojo_truthy_word (pnames)`, which
  answers 0 for a kind-'n' box. The guard skips there too.

So the old `if not pnames:` was not the defect, and
`test_gir_selfhost_worklist_part9_part3_regression.py`'s old premise (a truthy
box that makes `not` false and `len` raise) was wrong. It has been replaced.

### The real hazard this chain has, and what landed

What has no single spelling across the two paths is a `.get()` miss followed by
`is None` (or by a second `.get`), on a table built as `getattr(...) or {}`:
with the value type inferred the miss is a NULL, with it unknown it is the shared
None box, and `x is None` answers False for the box, so the next line calls
`.get` ON it. That is the class `_gmh_resolve_param_containers`,
`_gmh_trace_lookup` and `_inferred_param_entry` already remove. Landed now, one
spelling per table, `key in table` then index:

- `mojo/middle/funcs_shared.py::_callsite_container_ctype` (step 5, the answer
  `_param_ctype` reads at the signature default) -- was `_pct.get(f)` +
  `_xcf is None` + `_xcf.get(p)`. Now membership on both levels.
- `module_gen._static_arg_container`'s `IdentExpr` arm (step 1): `_vts` / `_own`
  / `_fwd` looked up by membership; the value that comes back is unchanged
  (`_gmi_as_str` / its own truthiness rule, as before), only the lookup changed.
- `module_gen._gmh_is_noncontainer_arg` (step 2): `_confident_scalar_locals`
  looked up by membership and the hit arm returns directly. Deliberately NOT a
  `_conf = ()` fallback: that types the local `MojoList *`, and the `in` then
  lowers to `mojo_list_contains_str` against a slot that is really a SET. The
  hit form produces the dynamic `mojo_in_dispatch_str` (both checked in the
  generated C).
- `module_gen._gmh_reconcile_param_container_kinds` (step 4): BOTH guard loops
  (`_rn` loop, `_fn` loop) look their maps up by membership. The previous round
  fixed only the second.
- the five `_free_params` loops keep the membership form from `c6f4eb54c`, now
  with an accurate comment (no crash claim).

### Verified here (reference path only)

- `test_gir_selfhost_worklist_part9_part3_regression.py` rewritten: it drives the
  real `_callsite_container_ctype` and `_gmh_is_noncontainer_arg` with tables
  whose `.get()` REFUSES to run, so a reader that goes back to `.get()` fails.
  11/11 OK after; 8/11 FAIL against `master`'s versions of the two source files
  (written in from `git show master:...`, then the working copies restored) -- so
  the regression test does fail before this branch's change.
- `test_gir_selfhost_worklist_part9_part1.py` 7/7, `_part2.py` 3/3,
  `_part3.py` 2/2, each under `tools/memslot.py --gb 8`.
- `test_gir_selfhost_worklist_part9_first_negative.py` still fails with
  `SELFHOST_OUT` unset and names the variable (its designed behaviour).
- Reference output unchanged: `GMH_PARAM_CHAIN` on params/21 is
  `container_obs=['MojoList *'] noncontainer_obs=[] container_types='MojoList *'
  inferred='MojoList *'`, and the `.ci` still carries
  `int64_t first_negative_815e8f (MojoList * items)` in the prototype and the
  definition. funcs/32 still shows `digits.acc` with `noncontainer_obs=['n']` and
  `MojoList * digits_2f7ad9 (int64_t n, MojoList * acc)`.

### Remaining step (integrator; unchanged, and the only proof)

1. `python3 tools/selfhost_probe.py build <dir>` (master's `13d39d381` `chain`
   subcommand is not on this branch; `probe` is).
2. `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_first_negative`
   -- must report `identical`.
3. `python3 tools/selfhost_probe.py chain <dir> first_negative:items --file
   tools/pydiff_corpus/params/21_early_returns.py` -- compare with the reference
   line above. If a field differs, the decision tree in the first Status applies.

If the probe reports `identical`, delete this doc (`git rm`) and run
`python3 tools/dangling_doc_refs.py --ratchet` in that commit. The parent
`test_gir_selfhost_worklist_part9.py` stays until part 2 (`funcs/32`, `digits`)
also lands.

## Status (2026-12-12, LAND worker): branch landed on master via merge; binary probe still the proof

Decision: LAND (adapted only at the one conflict). The finished branch
`work/bug-gir-selfhost-worklist-part9-part3` (4 commits, merge-base
`618d840d0`) merged onto current master with a single conflict in
`mojo/backend_gimple/module_gen.py`, resolved keeping both sides: master's
`*`-spread slot walk (`066b97719`, `_spread_slot_nodes` / `_eff_pnames` /
`_pi`) stays, and above it the branch's membership lookup
(`if callee not in _free_params: continue` / `pnames = _free_params[callee]`)
replaces master's remaining `_free_params.get(callee)` + truthiness skip.
Everything else in the branch applied as-is (the other four `_free_params`
loops, `_gmh_reconcile_param_container_kinds`, `_gmh_is_noncontainer_arg`,
`_static_arg_container`, and `funcs_shared._callsite_container_ctype`); diff
against master is exactly the branch's diff. Master had NOT already taken
any of these membership changes, so the branch is not obsolete.

Verified at landing (reference path, each under `tools/memslot.py --gb 8`):
the regression test fails 8/11 against master's pre-merge sources and
passes 11/11 after; `test_gir_selfhost_worklist_part9_part3.py`,
`_part1.py` and `_part2.py` pass (see the LAND commit). Unchanged: the
binary probe above remains the only proof of the self-host verdict -- this
doc stays until the integrator runs it.

## Status (2026-12-13, worker a20n29-gir-selfhost-worklist-part9-pa): planning round -- binary build not admitted; exact integrator steps below

No code change. The source fixes are landed and verified present on current
HEAD (`1abba89da`); the only remaining step is the self-hosted build + probe,
which this round could not get admitted (measured). Per this lane's ~1-hour
scope that makes this a planning round, not a fifth re-verification.

### Verified on this tree (HEAD `1abba89da`, read-only / light checks only)

- Ancestry: the LAND merge `46ed96f91`, the `chain` subcommand `13d39d381`,
  and part 1's step-5 fix `42900519d` are all ancestors of HEAD.
- Loci present: the five membership loops are at `module_gen.py` lines
  24513, 24963, 25065, 25087, 26824; no `_free_params.get(callee)` code
  remains (only a comment at line 14195). `funcs_shared._callsite_container_ctype`
  (line 388) reads both levels by membership (lines 410-418).
- Since `40f5fc509` (the base the sibling lanes built from today),
  `module_gen.py`, `funcs_shared.py` and `resolve_shared.py` are UNCHANGED;
  `fire_compiler.py`, `emit_calls.py`, `emit_stmts.py` and `cpp_core.py`
  changed (257 insertions, 30 deletions across the four).
- Light checks run here: `test_gir_selfhost_worklist_part9_first_negative`
  with `SELFHOST_OUT` unset fails in 0.002 s naming the variable (its
  designed behaviour; no compile ran). `python3 tools/dangling_doc_refs.py
  --ratchet` at base: no file gained a citation (7 stale baseline entries,
  all in parked `bugs/xhard/`, are pre-existing ledger notes).

### Why the probe was not run here (measured, not assumed)

- No reusable binary for this tree. Binaries left by sibling lanes today
  (built ~13:41 and ~13:44 from trees at `40f5fc509` / `f1b4e10aa`) predate
  the `fire_compiler.py` / `emit_calls.py` / `emit_stmts.py` changes above,
  so a probe against one would not prove this tree (same refusal as the
  `a20n20` part7-part1-part1 round today).
- Own build admission is blocked machine-wide. At measurement time the
  memslot ledger held only 28 GB (4 jobs) of the 96 GB budget, yet the
  queue head -- a sibling lane's 30 GB self-host build -- had waited
  78.6 minutes unadmitted: the binding constraint is the 120 GB
  system-used admission cap (`tools/memslot.py` `SYSTEM_CAP_GB`), not the
  budget. This lane's reference tests queued as ticket 2581 (5 ahead) and
  likewise had not been admitted when this Status was written, so the
  reference half is re-pinned by step 1 below rather than claimed here.
  The Dec-12 LAND round's reference reading stands in the Status above,
  but `fire_compiler.py` has moved since, so it must be re-measured.

### Integrator steps (exact; unchanged acceptance, now with the queue caveat)

1. Reference pins on the build tree, each under memslot:
   `python3 tools/memslot.py --gb 8 --label <lane> -- python3 -m unittest
   test_gir_selfhost_worklist_part9_part3
   test_gir_selfhost_worklist_part9_part3_regression
   test_gir_selfhost_worklist_part9_part1` -- all must pass, and
   `GMH_PARAM_CHAIN=first_negative:items` on params/21 must still print the
   Dec-12 line (`container_obs=['MojoList *'] noncontainer_obs=[]`,
   `MojoList *` types and inferred).
2. Build once (8 GB under-reserves a build; sibling peaks are 13-16 GB and
   `selfhost_probe.py`'s own docstring specifies a 30 GB memcap):
   `python3 tools/memslot.py --gb 30 --minutes 60 --label <lane> --
   python3 tools/memcap.py --limit-gb 30 --time-limit-min 60 --label
   <lane> -- python3 tools/selfhost_probe.py build <dir>`.
   Expect a long queue wait while system-used is over the cap; that wait
   is the blocker measured above, not a hang.
3. `python3 tools/selfhost_probe.py chain <dir> first_negative:items
   --file tools/pydiff_corpus/params/21_early_returns.py` -- all four
   steps identical. On a differing field, the decision tree in the first
   Status applies at that step (functions named there).
4. `python3 tools/selfhost_probe.py probe <dir>
   tools/pydiff_corpus/params/21_early_returns.py` must report
   `identical`, and `SELFHOST_OUT=<dir> python3 -m unittest
   test_gir_selfhost_worklist_part9_first_negative` must pass. If all
   four chain fields match but the probe says DIFFERENT, the defect is
   past the chain (step 5 already landed): diff the `.ci` with `-v` and
   file the new step here.
5. On green, in the same commit: `git rm` this doc; delete this doc's row
   in `bugs/hard/README.md` (line 42 at writing) and strike
   `GIR_selfhost_worklist-part9-part3` from the SPLIT line in the parent
   doc; run `python3 tools/dangling_doc_refs.py --ratchet` until clean.
   Do not regenerate `bugs/OPEN_WORK.md` (the landing stack does).
   The parent doc and `test_gir_selfhost_worklist_part9.py` stay until
   part 2 (`funcs/32`, `digits`; parked in `bugs/xhard/`) also lands.

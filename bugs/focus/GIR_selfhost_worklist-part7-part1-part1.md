# GIR self-host worklist part 7 part 1 part 1: the remaining emit_calls keyword-name views

Reopened in narrow form after `79b0f1a35` ("GIR part7 chain close: 26/41/42/43
identical, delete six-doc chain") deleted this doc. That close proved the
doc's original acceptance on master: from-tree self-hosted builds gave
`identical` for funcs/26, funcs/41, funcs/42 and funcs/43, via the sibling
fixes to the statement defaults alignment and the `_callee_has_vararg` bool
read. What those four programs do not exercise is the rest of the
keyword-name view invariant in `mojo/backend_gimple/emit_calls.py`: the
same `_ggc_as_str`-keyed `kwarg_dict` that `_lower_named_call` builds (and
that the statement twin in `emit_stmts.py` builds) is looked up through the
imported `_as_str` -- or not viewed at all -- by the closure, generator,
vararg-trailing, fnptr and static binding-error paths. Per `_ggc_as_str`'s
own docstring in that file, the imported view does not resolve to `char *`
at a call site in `emit_calls.py` on the self-hosted path, so those lookups
compare pointer words against by-name keys and miss; the slot then silently
takes its default, the funcs/41 shape one call path over.

## Goal

Every keyword-name key/lookup pair in `emit_calls.py` (and the one
standalone build in `emit_methods.py`) agrees on the same-module `str`
view, so a from-tree self-hosted binary binds keywords by name on the
closure, generator, trailing-vararg, fnptr and binding-error paths exactly
as the reference does.

## Acceptance

- `test_gir_selfhost_worklist_part7_part1.py` (part 4 checks) pins every
  pair below structurally and exits 0. It exits 1 on master-before-this-fix
  (checks 1-3 of master's original three parts pass, every part-4 site
  fails).
- The self-hosted `.ci` for funcs/26 and funcs/41 stays `identical`
  (regression against the chain close), and extended-shape programs --
  a lifted closure called with out-of-order keywords plus a `**kw` extra,
  a generator binding `step=`/`start=` by name, `cfg(name, retries=3,
  *extra, verbose=False, **opts)` called by keyword out of order and by
  spread, a `*a, **k` lambda called through a variable, and the three
  binding-error shapes (missing keyword-only, unexpected keyword, missing
  positional) caught as `TypeError` -- are `identical` to the reference's.
- Defaults-dict key/lookup pairs are NOT part of this doc: they keep their
  measured `_as_str`/plain-name forms (master's part-2 guard in the same
  test file, and the part-1-part2 test, both still pass unchanged).

## Status — 2026-12-14 (rescue re-anchor, lane fix-rescue-gir-selfhost-worklist-part7-part1-part1)

Verdict first, against current master (`1e321a000`): master's own
`test_gir_selfhost_worklist_part7_part1.py` passes (5/5), and the chain
close `79b0f1a35` is an ancestor of master with its from-tree probe
evidence. The dead lane's extended test (checks for the sites below) run
against a clean master extract fails at every extended site (raw closure
comprehension keys, `_kwx` through `_as_str`, generator loop keys through
`_as_str`, raw `_gen_pnames[_pos]` lookups, downstream `_as_str` lookups,
raw fnptr `_kw_pairs` keys, spread-binder `_as_str` keys, 19 `_as_str`
views in the three binding-error functions), exit 1. So the original
acceptance is landed and this remainder was outstanding.

Landed here (ported from the dead lane's five commits on its old base,
adapted to master's current shapes -- the generator build is now an
explicit loop, `_pack_vararg_trailing_params` gained an `_fname2`
short-fill arm, and the maybe-bound kwargs build moved to
`emit_methods._bound_call_kw_dict`):

- `_try_lower_call_with_dict_spreads`: `kw_pairs` keyed by `_ggc_as_str(_kn)`.
- `_emit_generator_start_call`: loop-build keys, the pre-pack lookup
  (`_gen_pname_here`) and the post-pack fill lookup (`_pname2_kw`) viewed;
  the raw `_pname2` still feeds its defaults dict.
- `_bind_closure_kwargs` / `_pack_closure_star_slots`: keys, the
  `_pname_kw` lookup and the `_kname_view` stash/`_kw_pairs` keys viewed;
  the raw `_pname` still feeds `_dflt_by_name`.
- Downstream `kwarg_dict` consumers: `_slot_pair` (`_pn2_kw`), both
  trailing branches of `_pack_vararg_trailing_params` (`_tname_kw`) plus
  its `_fname2` arm (`_fname2_kw`), `_fill_named_slots_before_kwargs`
  (`_pn_kw` membership/read, viewed `_taken`, viewed leftover test; raw
  `_pn` still feeds `_dflt_by_name` and the plan), and
  `_pack_kwargs_slot_call` (`_sn_kw`; leftover exclusion against a viewed
  `_trail_viewed` list).
- Standalone `_kw_pairs` builds: `_lower_fnptr_spread_call`,
  `_lower_fnptr_call_value` in `emit_calls.py` and both arms of
  `_bound_call_kw_dict` in `emit_methods.py`, keyed by each file's
  same-module view.
- `_lnc_pad_args`: `_kwx` keys viewed.
- Binding-error checkers: `_lnc_keyword_only_check`,
  `_direct_call_binding_message` (viewed `_names_v` list, viewed
  `_kwonly`/`_given` sets, viewed star scans and messages) and
  `_binding_defaults`' fallback build -- no `_as_str` call remains in the
  three functions.

Verified on the reference path (the view is the identity there, so this
must be a no-op): the merged test passes 14/14 (fail-before measured
above, exit 1); `tools/pydiff.py` on funcs/26, funcs/41, funcs/42,
funcs/43, params/30 and params/31 prints `6 programs: OK 6`;
`test_dict_spread_missing_required.py` 15/15 and
`test_dict_spread_method_call.py` 12/12 engines agree; the part-2 test's
structural checks pass (its exit 1 is only the designed unset-`SELFHOST_OUT`
probe line); a synthetic exercising the closure, generator, trailing,
fnptr-lambda and three binding-error shapes produces byte-identical
output before/after (and identical generated `.ci` modulo the embedded
source path). One pre-existing diff vs CPython in that synthetic --
`*args` tuples print as lists -- is identical on master-before and is not
this doc's defect.

Still open, unchanged in kind from the original doc: only a from-tree
self-hosted binary can observe these views. The integrator's steps:

    python3 tools/memslot.py --gb 30 --label <build> -- python3 tools/selfhost_probe.py build <dir>
    SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part7.py
    # plus the extended-shape programs named under Acceptance, each
    # requiring `identical` from the same binary

On a green probe: delete this doc with `git rm` in the same commit, run
`python3 tools/dangling_doc_refs.py --ratchet`, and fix any citation it
names. If an extended shape is DIFFERENT, record the `.ci` diff here and
the lookup shape that still misses; do not change the viewed sites to make
the probe pass by symmetry -- read the diff first.

## Status — 2026-12-15 (a20n480 census, lane a20n480-gir-selfhost-worklist-part7-pa)

Census first, against branch `work/a20n480-gir-selfhost-worklist-part7-pa`
at `7d6befe37` (ancestor of master `ea7c63fb8`, one doc-only commit ahead;
master is not re-checked out here). `git merge-base --is-ancestor`
TRUE for every named prerequisite:

- `79b0f1a35` — GIR part7 chain close (26/41/42/43 identical, doc chain
  deleted at that time; this doc was reopened in narrow form by
  `c4dcaaedf`, also an ancestor).
- `6ae7a8f19` — rescue port: same-module str view on every kwarg_dict pair
  in `emit_calls.py`/`emit_methods.py`; `ddfb70d59` — the part-4 pins in
  `test_gir_selfhost_worklist_part7_part1.py`; both landed on master via
  `f0751a1f8` ("LAND … emit_calls/emit_methods keyword-name views merged"),
  which is an ancestor of HEAD. The reference fix named above is therefore
  already on this base; what remains is only the binary half.
- `ac0b60267` — a20n470 registration-ctor fix ("mojo_set_copy dispatches on
  runtime kind; GimpleGen None-sentinel params unannotated"): now an
  ancestor of HEAD and of master (it is the merge-base of HEAD and
  `work/a20n470-gir-selfhost-compiled-output-d`, whose tip it is). The
  known gcc `_is_instance` int-conversion wall (×7, recorded by a20n472
  `b01420602` pre-probe on a base where `ac0b60267` was absent) is owned by
  lane a20n470 (in flight; its gb30 build was holding a memslot at census
  time) and precedes any probe here.
- `27deb359c` — baseline tree for the isolated-verified `test_gimple`
  529/0 tally cited in the lane brief, and `1e321a000` — the prior rescue
  re-anchor base named in the Status above: both ancestors of HEAD.

No live citation of this doc's path was found outside the doc itself at
census (`grep -rn GIR_selfhost_worklist-part7-part1-part1 --include='*.md'`
hits only this file; the umbrella `GIR_selfhost_worklist.md` prose names
the part7-part1 family generically, not this leaf). Reference-half
re-measurement (gb8) and the sole gb30 fleet-form build follow in this
lane; no binary verdict is claimed by this census commit.

## Status — 2026-12-15 (a20n480 final: reference half fresh-green; sole gb30 build gcc-red pre-probe on the known `_is_instance` wall — doc stays)

Branch `work/a20n480-gir-selfhost-worklist-part7-pa`, base `7d6befe37`
plus the census commit above. No production code changed.

Reference half, re-measured fresh under gb8 memslot on this tree:

- `test_gir_selfhost_worklist_part7_part1.py`: 14/14 PASS, exit 0,
  peak 0.4 GB (checks 1-3 of the original three parts plus check 4, every
  part-4 site pinning a `_ggc_as_str`-viewed kwarg_dict key/lookup pair in
  `emit_calls.py`/`emit_methods.py`).
- `test_gir_selfhost_worklist_part7_part1_part2.py`: structural checks
  PASS (defaults-dict build unpacks pairs keyed by the plain name from
  `ggc._pdefs_for`, lookup by `_as_str`; funcs/43 registered and matching
  CPython under the reference), exit 1 only at the by-design unset
  `SELFHOST_OUT` probe line, peak 0.3 GB.
- `tools/pydiff.py` over funcs/26, funcs/41, funcs/42, funcs/43,
  params/30, params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
- `test_gimple.py` fresh (gb8): `Results: 529 passed, 0 failed`, exit 0,
  peak 1.9 GB — delta zero versus the isolated-verified 529/0 baseline at
  `27deb359c`.

Binary half — sole gb30 fleet-form build, MEASURED, red before any probe:

    python3 tools/memslot.py --gb 30 --minutes 240 --label a20n480-build -- python3 tools/selfhost_probe.py build /Users/mrs/net/chatgpt/claude/a20-a20n480-gir-selfhost-worklist-part7-pa/build/selfhost-a20n480

(no nested memcap, no `--no-cache`, no sibling/CAS binary; the launching
shell was interrupted by a server restart while the job queued, the
admitted memslot job survived, and this lane waited on its exact wrapper
pid to completion — one build only). **Exit 1, peak 17.2 GB** (ceiling
30.0), no `mojo_selfhost` produced (out dir empty), log
`build/selfhost-a20n480-build.log` in this worktree (608,966 lines).
Counted from the log: exactly **7 real `error:` diagnostics, 1 distinct
message**, first verbatim:
`myinterpreter.py:4706:58: error: passing argument 3 of
'myinterpreter_Interpreter__is_instance' makes pointer from integer
without a cast [-Wint-conversion]` (sites 4706:58, 4706:60, 4752:65,
4775:61 x2, 4775:65, 6061:61 — identical sites to a20n472's measurement in
`b01420602`). No real `ld:`/`collect2:` line (every such grep hit is a
source-context line in the gcc dump); the build died at C compile, before
link and before any probe. This is the known wall in the lane brief,
owned by lane a20n470 (in flight; its `ac0b60267` ctor fix is an ancestor
per the census above, but the `_is_instance` family is not cleared on
this base). No error names any `emit_calls.py`/`emit_methods.py`
keyword-name site pinned by check 4; the wall is external to this locus
and not fixed here (doc-only quick-close lane).

Disposition: **doc STAYS; citers untouched** (the census found no live
citation of this doc's path outside the doc itself; the umbrella prose
names the part7-part1 family generically). No shape is claimed
`identical` on a binary from this base.

Exact closing sequence (re-check ancestry first):

1. Lane a20n470's `_is_instance` gcc-error family lands on master
   (`ac0b60267` or its landed successor an ancestor of the then-base).
2. Re-run the reference half (part1 test 14/14; part2 structural PASS;
   pydiff 6/6; `test_gimple` 529/0 delta-zero) to confirm it is unchanged.
3. Sole gb30 fleet-form build exactly as above; the binary must appear
   at `<abs-dir>/mojo_selfhost`.
4. Probes per Acceptance, each requiring `identical` from that same
   binary: `SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part7.py` (funcs/26 and funcs/41,
   the regression pair), the part1_part2 probe (funcs/43), and the
   extended shapes named under Acceptance (lifted closure with
   out-of-order keywords plus a `**kw` extra; generator binding
   `step=`/`start=` by name;
   `cfg(name, retries=3, *extra, verbose=False, **opts)` by keyword out
   of order and by spread; `*a, **k` lambda through a variable; the
   three binding-error shapes caught as `TypeError`). If any shape is
   `DIFFERENT`, record the `.ci` diff and the still-missing lookup shape
   here and do not change the viewed sites to pass by symmetry.
5. Only on all-`identical`: `git rm` this doc in the same commit,
   re-check citers (none found at census), and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status — 2026-12-15 (a20n511: walls ancestry-checked on master `55f199392` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n511-gir-selfhost-worklist-part7-pa`, branch
`work/a20n511-gir-selfhost-worklist-part7-pa`, HEAD `55f199392`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  `git log b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` is EMPTY (count 0), and
  the same range on lane a20n493's branch is empty. Lane
  a20n493's tip beyond `85bff83a3`: `git log
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` is
  empty — the tip IS `85bff83a3` exactly, an ancestor of
  master with 0 unique commits vs master. The wall STANDS
  unaddressed; a master gb30 build on this base would be
  expected to die at the same gcc stage before any probe,
  exactly as a20n499's did.
- int-len fixed4 binary verdict: loci 1-4 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`; also `126e6bd29` `_is_instance`
  and `ac0b60267` ctor), but the fixed4 REBUILD verdict is
  still OWED, measured by reading only (sibling tree and
  processes untouched beyond ps/log identification, never
  killed or waited on): the build is still LIVE in memslot
  (label `a20n493-build-fixed4`; ps tree bash 35565 /
  memslot 35578 / memcap 48282 / `selfhost_probe.py build`
  48284, with gcc 69376 / `cc1` 69377 still compiling
  `fire.ci` at the re-check, etime 9:33), its out dir
  `build/selfhost-a20n493-fixed4/` is still empty, and its
  build log is still 2 lines (memslot wait + memcap header,
  no binary, no verdict). Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n511-*`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; this updates the
a20n480 sequence above): (1) an emit_loops x13 fix landed
on master AND the int-len fixed-rebuild (fixed4 or
successor) binary verdict recorded on a master tree; (2)
re-run the reference half (part1 test 14/14; part2
structural PASS; pydiff funcs/26,41,42,43 + params/30,31
6/6) to confirm it is unchanged; (3) one sole gb30
fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 --
python3 tools/selfhost_probe.py build <abs-out>`; the
binary must appear at `<abs-out>/mojo_selfhost`; (4)
probes per Acceptance, each requiring `identical` from
that same binary: `SELFHOST_OUT=<abs-out> python3
tools/memcap.py --limit-gb 8 -- python3
test_gir_selfhost_worklist_part7.py` (funcs/26 and
funcs/41, the regression pair), the part1_part2 probe
(funcs/43), and the extended shapes named under Acceptance
(lifted closure with out-of-order keywords plus a `**kw`
extra; generator binding `step=`/`start=` by name;
`cfg(name, retries=3, *extra, verbose=False, **opts)` by
keyword out of order and by spread; `*a, **k` lambda
through a variable; the three binding-error shapes caught
as `TypeError`); (5) only on all-`identical`: `git rm`
this doc in the same commit, re-check citers (none outside
this doc itself found this round; the umbrella prose in
`GIR_selfhost_worklist.md:511,523,533,609,628` names the
part7-part1-part1 family generically, not this leaf's
path), and run `python3 tools/dangling_doc_refs.py
--ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (checked this
round). This doc must not be deleted on reference-path
results alone.

## Status — 2026-12-15 (a20n516: walls ancestry-checked on master `af738407c` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n516-gir-selfhost-worklist-part7-pa`, branch
`work/a20n516-gir-selfhost-worklist-part7-pa`, HEAD `af738407c`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  `git log b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` is EMPTY (count 0), and
  the same range on lane a20n493's branch is empty. Lane
  a20n493's tip beyond `85bff83a3`: `git log
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` is
  empty — the tip IS `85bff83a3` exactly, an ancestor of
  master with 0 unique commits vs master. The wall STANDS
  unaddressed; a master gb30 build on this base would be
  expected to die at the same gcc stage before any probe,
  exactly as a20n499's did.
- int-len fixed4 binary verdict: loci 1-4 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`; also `126e6bd29` `_is_instance`
  and `ac0b60267` ctor), but the fixed4 REBUILD verdict is
  still OWED, measured by reading only (sibling tree and
  processes untouched beyond ps/log identification, never
  killed or waited on): the build is still LIVE in memslot
  (label `a20n493-build-fixed4`; ps tree bash 35565 /
  memslot 35578 / memcap 48282 / `selfhost_probe.py build`
  48284, with gcc 69376 / `cc1` 69377 still compiling
  `fire.ci` at 99.6% CPU, etime 22:31 at the re-check), its
  out dir `build/selfhost-a20n493-fixed4/` is still empty,
  and its build log is still 2 lines (memslot wait + memcap
  header, no binary, no verdict). Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n516-*`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.1 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n511 sequence above (re-check ancestry against
the then-master first; (1) emit_loops x13 fix landed on
master AND the int-len fixed-rebuild binary verdict
recorded on a master tree; (2) re-run the reference half
unchanged; (3) one sole gb30 fleet-form build, absolute
out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round;
the umbrella prose names the part7-part1-part1 family
generically, not this leaf's path). This doc must not be
deleted on reference-path results alone.

## Status — 2026-12-15 (a20n521: walls ancestry-checked on master `c330d0727` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n521-gir-selfhost-worklist-part7-pa`, branch
`work/a20n521-gir-selfhost-worklist-part7-pa`, HEAD `c330d0727`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because the briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  `git log b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` is EMPTY (count 0), and
  the same range on lane a20n493's branch is empty. Lane
  a20n493's tip beyond `85bff83a3`: `git log
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` is
  empty (count 0) — the tip IS `85bff83a3` exactly, an
  ancestor of master with 0 unique commits vs master, so
  there are no verdict Status commits on that branch beyond
  locus4. The wall STANDS unaddressed; a master gb30 build
  on this base would be expected to die at the same gcc
  stage before any probe, exactly as a20n499's did.
- int-len fixed4 binary verdict: loci 1-4 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`; also `126e6bd29` `_is_instance`
  and `ac0b60267` ctor). Since a20n516 the fixed4 BUILD
  itself finished rc0 in the sibling lane (sibling-measured
  in a20n519 on master: peak 17.3 GB, `mojo_selfhost`
  present there, corpus probe then live read-only), but
  the corpus PROBE verdict is still owed/recorded by the
  a20n493 owner lane and no such verdict Status commit
  exists on its branch tip beyond `85bff83a3` (git reads
  only this round; sibling tree and processes untouched,
  never waited on or killed). A sibling build rc0 is not a
  master-tree probe verdict. Not cleared; and the standing
  emit_loops wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n521-*`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n511 sequence above, with step (1) sharpened —
an emit_loops x13 fix landed on master AND the int-len
fixed-rebuild corpus-probe verdict (fixed4 or successor)
recorded on a master tree (the fixed4 build rc0 alone does
not satisfy it); then (2) re-run the reference half
unchanged; (3) one sole gb30 fleet-form build, absolute
out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round;
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md'` hits only this file, and no
`tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n527: walls ancestry-checked on master `84fee9201` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n527-gir-selfhost-worklist-part7-pa`, branch
`work/a20n527-gir-selfhost-worklist-part7-pa`, HEAD `84fee9201`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because the briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  `git log b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` is EMPTY (count 0), and
  the same range on lane a20n493's branch is empty (count 0).
  Lane a20n493's tip beyond `f33b2f55b`: `git log
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d` is
  empty (count 0) — the tip IS `f33b2f55b` exactly (locus5,
  landed on master via the `2f5f7fa28` interim), an ancestor
  of master with 0 unique commits vs master, so there are no
  verdict Status commits on that branch beyond locus5 and
  no emit_loops touch. The wall STANDS unaddressed; a master
  gb30 build on this base would be expected to die at the
  same gcc stage before any probe, exactly as a20n499's did.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), but the fixed5
  REBUILD corpus verdict is still OWED by the a20n493 owner
  lane: read-only git shows no verdict commit beyond
  `f33b2f55b` (the `2f5f7fa28` interim records "fixed5
  building"; the only later `fixed5` grep hits are sibling
  Status prose citing it as still owed), and no corpus-probe
  verdict Status commit exists on that branch tip. Sibling
  tree/processes were not touched this round (git reads
  only). A locus landing is not a master-tree probe verdict.
  Not cleared; and the standing emit_loops wall above keeps
  this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n527-*`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.2 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n521 sequence above, with step (1) sharpened —
an emit_loops x13 fix landed on master AND the int-len
fixed-rebuild corpus-probe verdict (fixed5 or successor)
recorded on a master tree (locus5 / fixed4 build rc0 alone
do not satisfy it); then (2) re-run the reference half
unchanged; (3) one sole gb30 fleet-form build, absolute
out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round;
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md'` hits only this file, and no
`tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n532: walls ancestry-checked on master `b9d89170a` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n532-gir-selfhost-worklist-part7-pa`, branch
`work/a20n532-gir-selfhost-worklist-part7-pa`, HEAD `b9d89170a`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because the briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  `git log b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` is EMPTY (count 0), and
  the same range on lane a20n493's branch is empty (count 0).
  Lane a20n493's tip beyond `f33b2f55b`: `git log
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d` is
  empty (count 0) — the tip IS `f33b2f55b` exactly (locus5,
  landed on master via the `2f5f7fa28` interim), an ancestor
  of master with 0 unique commits vs master, so there are no
  verdict Status commits on that branch beyond locus5 and
  no emit_loops touch. The wall STANDS unaddressed; a master
  gb30 build on this base would be expected to die at the
  same gcc stage before any probe, exactly as a20n499's did.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), but the fixed5
  REBUILD corpus verdict is still OWED by the a20n493 owner
  lane: read-only git shows no verdict commit beyond
  `f33b2f55b` (the `2f5f7fa28` interim records "fixed5
  building"; the only later `fixed5` grep hits are sibling
  Status prose citing it as still owed), and no corpus-probe
  verdict Status commit exists on that branch tip. Sibling
  tree/processes were not touched this round (git reads
  only). A locus landing is not a master-tree probe verdict.
  Not cleared; and the standing emit_loops wall above keeps
  this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n532-*`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.2 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n527 sequence above, with step (1) sharpened —
an emit_loops x13 fix landed on master AND the int-len
fixed-rebuild corpus-probe verdict (fixed5 or successor)
recorded on a master tree (locus5 / fixed4 build rc0 alone
do not satisfy it); then (2) re-run the reference half
unchanged; (3) one sole gb30 fleet-form build, absolute
out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round;
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md'` hits only this file, and no
`tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n537: walls ancestry-checked on master `39c744fc0` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n537-gir-selfhost-worklist-part7-pa`, branch
`work/a20n537-gir-selfhost-worklist-part7-pa`, HEAD `39c744fc0`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because the briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  `git log b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` is EMPTY (count 0), and
  the same range on lane a20n493's branch is empty (count 0).
  Lane a20n493's tip beyond `f33b2f55b`: `git log
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d` is
  empty (count 0) — the tip IS `f33b2f55b` exactly (locus5,
  landed on master via the `2f5f7fa28` interim), an ancestor
  of master with 0 unique commits vs master, so there are no
  verdict Status commits on that branch beyond locus5 and
  no emit_loops touch. The wall STANDS unaddressed; a master
  gb30 build on this base would be expected to die at the
  same gcc stage before any probe, exactly as a20n499's did.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), but the fixed5
  REBUILD corpus verdict is still OWED by the a20n493 owner
  lane (this round's brief records the fixed5 rebuild in
  flight there with stdlib UΔ0 recorded and the ladder
  pending): read-only git shows no verdict commit beyond
  `f33b2f55b` — `git log --all --grep=fixed5 -i` yields only
  the `2f5f7fa28` interim ("fixed5 building") and sibling
  Status prose citing it as still owed, and no corpus-probe
  verdict Status commit exists on that branch tip. Sibling
  tree/processes were not touched this round (git reads
  only). A locus landing is not a master-tree probe verdict.
  Not cleared; and the standing emit_loops wall above keeps
  this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n537-*`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.2 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n532 sequence above, with step (1) sharpened —
an emit_loops x13 fix landed on master AND the int-len
fixed-rebuild corpus-probe verdict (fixed5 or successor)
recorded on a master tree (locus5 / fixed4 build rc0 alone
do not satisfy it); then (2) re-run the reference half
unchanged; (3) one sole gb30 fleet-form build, absolute
out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round;
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md'` hits only this file, and no
`tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n549: walls ancestry-checked on master `8530db6c9` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n549-gir-selfhost-worklist-part7-pa`, branch
`work/a20n549-gir-selfhost-worklist-part7-pa`, HEAD `36012b3c9`
(master moved to `8530db6c9` mid-round; ancestry below is
checked against that newer master at the pre-decision
re-check, and again before any future build).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`); its branch
  tip beyond `ca1272479` is EMPTY (count 0) — the tip IS
  `ca1272479` exactly, 0 unique commits vs master, and that
  doc has 0 commits in `ca1272479..master`. `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0), and the same range on a20n542 is
  empty (count 0). The wall STANDS unaddressed; a master
  gb30 build on this base would be expected to die at the
  same gcc stage before any probe, exactly as a20n499's did.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is now RECORDED but RED-ish: `b691a7ea9`
  (landed as `ca1272479`, "corpus 86/296 recount") records
  fixed5 corpus 10/18 identical, recount 86/296 (`corpus
  pydiff:296` (314) in the body), with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `ca1272479` on
  a20n542 (above), 0 commits on the compiled-output doc in
  `ca1272479..master`, and `git log --all --grep=fixed5`
  yields only `b691a7ea9`/the landing and sibling Status
  prose citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict. Not cleared; and the standing emit_loops
  wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n549-*`, run in this
worktree): `test_gir_selfhost_worklist_part7_part1.py`
14/14 PASS, exit 0, peak 0.4 GB;
`test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n537 sequence above, with step (1) sharpened —
an emit_loops x13 fix landed on master AND a fixed5+
successor corpus verdict superseding the recorded RED
10/18 (86/296 recount; BinOp-left-drop and tsolve q4
remainders resolved or dispositioned by a20n542) recorded
on a master tree (locus5 / fixed4 build rc0 / the RED
fixed5 verdict itself do not satisfy it); then (2) re-run
the reference half unchanged; (3) one sole gb30 fleet-form
build, absolute out dir, no nested memcap/sibling/CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round,
and no `tools/suite.py` registration names this doc). This
doc must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n554: walls ancestry-checked on master `696b98e41` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n554-gir-selfhost-worklist-part7-pa`, branch
`work/a20n554-gir-selfhost-worklist-part7-pa`, HEAD `696b98e41`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`); its branch
  tip beyond `ca1272479` is EMPTY (count 0) — the tip IS
  `ca1272479` exactly, 0 unique commits vs master, and that
  doc has 0 commits in `ca1272479..master`. `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0), and the same range on a20n542 is
  empty (count 0). The wall STANDS unaddressed; a master
  gb30 build on this base would be expected to die at the
  same gcc stage before any probe, exactly as a20n499's did.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount")
  records fixed5 corpus 10/18 identical, recount 86/296
  (`corpus pydiff:296` (314) in the body), with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `ca1272479` on
  a20n542 (above), 0 commits on the compiled-output doc in
  `ca1272479..master`, and `git log --all --grep=fixed5`
  yields only `b691a7ea9`/the landing and sibling Status
  prose citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict. Not cleared; and the standing emit_loops
  wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n554-*`, run in this
worktree): `test_gir_selfhost_worklist_part7_part1.py`
14/14 PASS, exit 0, peak 0.4 GB;
`test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.2 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n549 sequence above, with step (1) sharpened —
an emit_loops x13 fix landed on master AND a fixed5+
successor corpus verdict superseding the recorded RED
10/18 (86/296 recount; BinOp-left-drop and tsolve q4
remainders resolved or dispositioned by a20n542) recorded
on a master tree (locus5 / fixed4 build rc0 / the RED
fixed5 verdict itself do not satisfy it); then (2) re-run
the reference half unchanged; (3) one sole gb30 fleet-form
build, absolute out dir, no nested memcap/sibling/CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round,
and no `tools/suite.py` registration names this doc). This
doc must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n559: walls ancestry-checked on master `75ee6de95` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n559-gir-selfhost-worklist-part7-pa`, branch
`work/a20n559-gir-selfhost-worklist-part7-pa`, HEAD `98f23f79c`
(master moved to `75ee6de95` mid-round, a doc-only landing
touching `GIR_selfhost_worklist-part4.md` only; ancestry
below is checked against that newer master at the
pre-decision re-check, and again before any future build).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`); its branch
  tip beyond `ca1272479` is EMPTY (count 0) — the tip IS
  `ca1272479` exactly, 0 unique commits vs master, and that
  doc has 0 commits in `ca1272479..master`. `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0), and the same range on a20n542 is
  empty (count 0). The wall STANDS unaddressed; a master
  gb30 build on this base would be expected to die at the
  same gcc stage before any probe, exactly as a20n499's did.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `ca1272479` on
  a20n542 (above), 0 commits on the compiled-output doc in
  `ca1272479..master`, and `git log --all --grep=fixed5`
  yields only `b691a7ea9`/the landing and sibling Status
  prose citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict. Not cleared; and the standing emit_loops
  wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n559-*`, run in this
worktree at `98f23f79c`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.2 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n554 sequence above (itself sharpened from
a20n549/a20n537), with step (1) — an emit_loops x13 fix
landed on master AND a fixed5+ successor corpus verdict
superseding the recorded RED 10/18 (86/296 recount in the
`ca1272479` landing subject; BinOp-left-drop and tsolve q4
remainders resolved or dispositioned by a20n542) recorded
on a master tree (locus5 / fixed4 build rc0 / the RED
fixed5 verdict itself do not satisfy it); then (2) re-run
the reference half unchanged; (3) one sole gb30 fleet-form
build, absolute out dir, no nested memcap/sibling/CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round,
and no `tools/suite.py` registration names this doc). This
doc must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n564: walls ancestry-checked on master `19a8ce8e3` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n564-gir-selfhost-worklist-part7-pa`, branch
`work/a20n564-gir-selfhost-worklist-part7-pa`, HEAD `19a8ce8e3`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`). Its tip at
  round start was `d61a6751a` exactly (1 beyond `ca1272479`,
  code-only: `emit_calls.py`/`emit_infra.py`/`emit_stmts.py`,
  no `emit_loops.py`), now an ancestor of master via the
  `19a8ce8e3` interim landing; the tip then MOVED mid-round
  to `0eb929bdb` (1 beyond `d61a6751a`, 1 unique vs master),
  a doc-only commit deleting two unrelated CODEGEN docs
  fixed by `d61a6751a` — still no `emit_loops.py` touch and
  0 commits on the compiled-output doc in either
  `ca1272479..master` or `ca1272479..0eb929bdb`. `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0), and the same range on a20n542 is
  empty (count 0) at both tips. The wall STANDS unaddressed;
  a master gb30 build on this base would be expected to die
  at the same gcc stage before any probe, exactly as
  a20n499's did. `d61a6751a` landing does not clear it.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows nothing beyond `d61a6751a` on a20n542
  except the doc-only `0eb929bdb` above, 0 commits on the
  compiled-output doc in `ca1272479..master` /
  `ca1272479..0eb929bdb`, and `git log --all --grep=fixed5`
  yields only `b691a7ea9`/the landing and sibling Status
  prose citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict (nor is `d61a6751a`, a factory-pin code fix
  with no corpus verdict). Not cleared; and the standing
  emit_loops wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision
(re-check again before any future build). No `--no-cache`
used anywhere this round. No shape is claimed `identical`
on a binary from this base, and ancestry alone is not a
binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n564-*`, run in this
worktree at `19a8ce8e3`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n559 sequence above, with step (1) as sharpened
there — an emit_loops x13 fix landed on master AND a fixed5+
successor corpus verdict superseding the recorded RED 10/18
(86/296 recount; BinOp-left-drop and tsolve q4 remainders
resolved or dispositioned by a20n542) recorded on a master
tree (`d61a6751a` / locus5 / fixed4 build rc0 / the RED
fixed5 verdict itself do not satisfy it); then (2) re-run
the reference half unchanged; (3) one sole gb30 fleet-form
build, absolute out dir, no nested memcap/sibling/CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round:
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md' --include='*.py'` hits only this file, and
no `tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n569: walls ancestry-checked on master `714df9003` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n569-gir-selfhost-worklist-part7-pa`, branch
`work/a20n569-gir-selfhost-worklist-part7-pa`, HEAD `714df9003`
(== master at round start and at the pre-decision re-check;
master moved to `740965069` late-round, a doc-only sibling
landing touching the stage2 doc only; ancestry re-checked
against that newer master, walls unchanged).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`). Its tip is
  `0eb929bdb` exactly (code-only `d61a6751a` plus the doc-only
  `0eb929bdb` deleting two unrelated CODEGEN docs), an
  ancestor of master with 0 unique commits vs master, and
  that compiled-output doc has 0 commits in
  `ca1272479..master` and in `ca1272479..0eb929bdb`. `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0), and the same range on a20n542 is
  empty (count 0). No follow-on emit_loops commits exist.
  The wall STANDS unaddressed; a master gb30 build on this
  base would be expected to die at the same gcc stage
  before any probe, exactly as a20n499's did. `d61a6751a` /
  `0eb929bdb` landing does not clear it.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `0eb929bdb` on
  a20n542 (0 unique vs master), 0 commits on the
  compiled-output doc in `ca1272479..master` /
  `ca1272479..0eb929bdb`, and `git log --all --grep=fixed5`
  yields only `b691a7ea9`/the landing and sibling Status
  prose citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict (nor is `d61a6751a`, a factory-pin code fix
  with no corpus verdict). Not cleared; and the standing
  emit_loops wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision
(re-check again before any future build). No `--no-cache`
used anywhere this round. No shape is claimed `identical`
on a binary from this base, and ancestry alone is not a
binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n569-*`, run in this
worktree at `714df9003`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.2 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n564 sequence above, with step (1) as sharpened
there — an emit_loops x13 fix landed on master AND a fixed5+
successor corpus verdict superseding the recorded RED 10/18
(86/296 recount; BinOp-left-drop and tsolve q4 remainders
resolved or dispositioned by a20n542) recorded on a master
tree (`d61a6751a`/`0eb929bdb` / locus5 / fixed4 build rc0 /
the RED fixed5 verdict itself do not satisfy it); then (2)
re-run the reference half unchanged; (3) one sole gb30
fleet-form build, absolute out dir, no nested memcap/sibling/CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round:
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md' --include='*.py'` hits only this file, and
no `tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n574: walls ancestry-checked on master `ac905676b` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n574-gir-selfhost-worklist-part7-pa`, branch
`work/a20n574-gir-selfhost-worklist-part7-pa`, HEAD `ac905676b`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`). Its tip is
  `0eb929bdb` exactly (code-only `d61a6751a` plus the doc-only
  `0eb929bdb` deleting two unrelated CODEGEN docs), an
  ancestor of master with 0 unique commits vs master and
  0 commits beyond `0eb929bdb`, and that compiled-output doc
  has 0 commits in `ca1272479..master`. `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0), and the same range on a20n542 is
  empty (count 0). No follow-on emit_loops commits exist
  since `b44d5772e` on either. The wall STANDS unaddressed;
  a master gb30 build on this base would be expected to die
  at the same gcc stage before any probe, exactly as
  a20n499's did. `d61a6751a` / `0eb929bdb` landing does not
  clear it.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `0eb929bdb` on
  a20n542 (0 unique vs master), 0 commits on the
  compiled-output doc in `ca1272479..master`, and
  `git log --all --grep=fixed5` yields only `b691a7ea9`/the
  landing and sibling Status prose citing that RED verdict
  as the standing state. A locus landing, and a RED corpus
  verdict measured at a pre-emit_loops-wall base, are not a
  cleared master-tree probe verdict (nor is `d61a6751a`, a
  factory-pin code fix with no corpus verdict). Not cleared;
  and the standing emit_loops wall above keeps this step
  open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision
(re-check again before any future build). No `--no-cache`
used anywhere this round. No shape is claimed `identical`
on a binary from this base, and ancestry alone is not a
binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n574-*`, run in this
worktree at `ac905676b`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n569 sequence above (itself unchanged from
a20n564, sharpened there) — (1) an emit_loops x13 fix landed
on master AND a fixed5+ successor corpus verdict superseding
the recorded RED 10/18 (86/296 recount; BinOp-left-drop and
tsolve q4 remainders resolved or dispositioned by a20n542)
recorded on a master tree (`d61a6751a`/`0eb929bdb` / locus5 /
fixed4 build rc0 / the RED fixed5 verdict itself do not
satisfy it); (2) re-run the reference half unchanged;
(3) one sole gb30 fleet-form build, absolute out dir, no
nested memcap/sibling/CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 --
python3 tools/selfhost_probe.py build <abs-out>`; (4) probes
per Acceptance, each `identical` from that same binary —
funcs/26+funcs/41 pair, funcs/43, and the extended shapes;
(5) only on all-`identical`: `git rm` this doc in the same
commit and ratchet to zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round:
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md' --include='*.py'` hits only this file, and
no `tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n579: walls ancestry-checked on master `d57636ba6` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n579-gir-selfhost-worklist-part7-pa`, branch
`work/a20n579-gir-selfhost-worklist-part7-pa`, HEAD `49e0376f6`
(== master at round start; master moved to `d57636ba6`
mid-round, a part4-doc landing plus formal re-export changes;
ancestry below re-checked against that newer master at the
pre-decision re-check, walls unchanged).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`). Its tip is
  `0eb929bdb` exactly (code-only `d61a6751a` plus the doc-only
  `0eb929bdb` deleting two unrelated CODEGEN docs), an
  ancestor of master with 0 unique commits vs master and
  0 commits beyond `0eb929bdb` — no follow-ons — and that
  compiled-output doc has 0 commits in
  `ca1272479..master`. `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0), and the same range on a20n542 is
  empty (count 0). No emit_loops.py commits exist since
  `b44d5772e` on either. The wall STANDS unaddressed;
  a master gb30 build on this base would be expected to die
  at the same gcc stage before any probe, exactly as
  a20n499's did. `d61a6751a` / `0eb929bdb` landing does not
  clear it.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `0eb929bdb` on
  a20n542 (0 unique vs master), 0 commits on the
  compiled-output doc in `ca1272479..master`, and
  `git log --all --grep=fixed5` yields only `b691a7ea9`/the
  landing and sibling Status prose (this lane's predecessors
  included) citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict (nor is `d61a6751a`, a factory-pin code fix
  with no corpus verdict). Not cleared; and the standing
  emit_loops wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision
(re-check again before any future build). No `--no-cache`
used anywhere this round. No shape is claimed `identical`
on a binary from this base, and ancestry alone is not a
binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n579-*`, run in this
worktree at `49e0376f6`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n574 sequence above (itself unchanged from
a20n569/a20n564, sharpened there) — (1) an emit_loops x13 fix
landed on master AND a fixed5+ successor corpus verdict
superseding the recorded RED 10/18 (86/296 recount;
BinOp-left-drop and tsolve q4 remainders resolved or
dispositioned by a20n542) recorded on a master tree
(`d61a6751a`/`0eb929bdb` / locus5 / fixed4 build rc0 / the
RED fixed5 verdict itself do not satisfy it); (2) re-run the
reference half unchanged; (3) one sole gb30 fleet-form build,
absolute out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240 --
python3 tools/selfhost_probe.py build <abs-out>`; (4) probes
per Acceptance, each `identical` from that same binary —
funcs/26+funcs/41 pair, funcs/43, and the extended shapes;
(5) only on all-`identical`: `git rm` this doc in the same
commit and ratchet to zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round:
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md' --include='*.py'` hits only this file, and
no `tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n586: walls ancestry-checked on master `a005168fd` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n586-gir-selfhost-worklist-part7-pa`, branch
`work/a20n586-gir-selfhost-worklist-part7-pa`, HEAD `b6f87cf0e`
(== master at round start; master moved to `a005168fd`
mid-round, the a20n585 stage2 Status landing; ancestry
below re-checked against that newer master at the
pre-decision re-check, walls unchanged).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`). Its tip is
  `0eb929bdb` exactly (code-only `d61a6751a` plus the doc-only
  `0eb929bdb` deleting two unrelated CODEGEN docs), an
  ancestor of master with 0 unique commits vs master and
  0 commits beyond `0eb929bdb` — no follow-ons, and no NEW
  `-> int` emit_loops commit on that tip (`--grep=emit_loops`
  hits are sibling Status prose only) — and that
  compiled-output doc has 0 commits in
  `ca1272479..master` and in `ca1272479..0eb929bdb`. `git log
  b44d5772e..a005168fd -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0 over 295 commits), and the same range on
  a20n542 is empty (count 0). No emit_loops.py commits exist
  since `b44d5772e` on either. The wall STANDS unaddressed;
  a master gb30 build on this base would be expected to die
  at the same gcc stage before any probe, exactly as
  a20n499's did. `d61a6751a` / `0eb929bdb` landing does not
  clear it.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `0eb929bdb` on
  a20n542 (0 unique vs master), 0 commits on the
  compiled-output doc in `ca1272479..master`, and
  `git log --all --grep=fixed5` yields only `b691a7ea9`/the
  landing and sibling Status prose (this lane's predecessors
  included) citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict (nor is `d61a6751a`, a factory-pin code fix
  with no corpus verdict). Not cleared; and the standing
  emit_loops wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision
(re-check again before any future build). No `--no-cache`
used anywhere this round. No shape is claimed `identical`
on a binary from this base, and ancestry alone is not a
binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n586-*`, run in this
worktree at `b6f87cf0e`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n579 sequence above (itself unchanged from
a20n574/a20n569/a20n564, sharpened there) — (1) an
emit_loops x13 fix landed on master AND a fixed5+ successor
corpus verdict superseding the recorded RED 10/18
(86/296 recount; BinOp-left-drop and tsolve q4 remainders
resolved or dispositioned by a20n542) recorded on a master
tree (`d61a6751a`/`0eb929bdb` / locus5 / fixed4 build rc0 /
the RED fixed5 verdict itself do not satisfy it); (2)
re-run the reference half unchanged; (3) one sole gb30
fleet-form build, absolute out dir, no nested
memcap/sibling/CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 --
python3 tools/selfhost_probe.py build <abs-out>`; (4)
probes per Acceptance, each `identical` from that same
binary — funcs/26+funcs/41 pair, funcs/43, and the extended
shapes; (5) only on all-`identical`: `git rm` this doc in
the same commit and ratchet to zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round:
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md' --include='*.py'` hits only this file, and
no `tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n591: walls ancestry-checked on master `b115ee889` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n591-gir-selfhost-worklist-part7-pa`, branch
`work/a20n591-gir-selfhost-worklist-part7-pa`, HEAD `bb2b55f09`
(master at `b115ee889`, two gate-ledger commits ahead, at
round start and at the pre-decision re-check; ancestry below
is checked against that master).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`). Its tip is
  still `0eb929bdb` exactly (code-only `d61a6751a` plus the
  doc-only `0eb929bdb` deleting two unrelated CODEGEN docs),
  an ancestor of master with 0 unique commits vs master and
  0 commits beyond `0eb929bdb` — no follow-ons, and no NEW
  `-> int` emit_loops commit on that tip (the in-tree
  uncommitted/build2-testing fix briefed last round has
  produced no commit on the n542 branch) — and that
  compiled-output doc has 0 commits in
  `ca1272479..master` and in `ca1272479..0eb929bdb`. `git log
  b44d5772e..b115ee889 -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0 over 307 commits), and the same range on
  a20n542 is empty (count 0). The `--all` emit_loops hits
  since `b44d5772e` (e.g. `810b0c9be` on
  `work/bug-land-gate-globcompiled`, a proven-int fold, not
  the x13 annotation fix) are not ancestors of master and
  are not on the n542 tip, so they do not clear the master
  wall. The wall STANDS unaddressed; a master gb30 build on
  this base would be expected to die at the same gcc stage
  before any probe, exactly as a20n499's did.
  `d61a6751a` / `0eb929bdb` landing does not clear it.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `0eb929bdb` on
  a20n542 (0 unique vs master), 0 commits on the
  compiled-output doc in `ca1272479..master`, and
  `git log master --grep=fixed5` yields only `b691a7ea9`/the
  landing and sibling Status prose (this lane's predecessors
  included) citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict (nor is `d61a6751a`, a factory-pin code fix
  with no corpus verdict). Not cleared; and the standing
  emit_loops wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision
(re-check again before any future build). No `--no-cache`
used anywhere this round. No shape is claimed `identical`
on a binary from this base, and ancestry alone is not a
binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n591-*`, run in this
worktree at `bb2b55f09`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n586 sequence above (itself unchanged from
a20n579/a20n574/a20n569/a20n564, sharpened there) — (1) an
emit_loops x13 fix landed on master AND a fixed5+ successor
corpus verdict superseding the recorded RED 10/18
(86/296 recount; BinOp-left-drop and tsolve q4 remainders
resolved or dispositioned by a20n542) recorded on a master
tree (`d61a6751a`/`0eb929bdb` / locus5 / fixed4 build rc0 /
the RED fixed5 verdict itself do not satisfy it); (2)
re-run the reference half unchanged; (3) one sole gb30
fleet-form build, absolute out dir, no nested
memcap/sibling/CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 --
python3 tools/selfhost_probe.py build <abs-out>`; (4)
probes per Acceptance, each `identical` from that same
binary — funcs/26+funcs/41 pair, funcs/43, and the extended
shapes; (5) only on all-`identical`: `git rm` this doc in
the same commit and ratchet to zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round:
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md' --include='*.py'` hits only this file, and
no `tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n596: walls ancestry-checked on master `807e6906e` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n596-gir-selfhost-worklist-part7-pa`, branch
`work/a20n596-gir-selfhost-worklist-part7-pa`, HEAD `807e6906e`
(== master at round start and at the pre-decision re-check;
ancestry below is checked against that master).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`). Its tip is
  still `0eb929bdb` exactly (code-only `d61a6751a` plus the
  doc-only `0eb929bdb` deleting two unrelated CODEGEN docs),
  an ancestor of master with 0 unique commits vs master and
  0 commits beyond `0eb929bdb` — no follow-ons, and no NEW
  `-> int` emit_loops commit on that tip (the in-tree
  uncommitted/build2-testing fix briefed last round has
  still produced no commit on the n542 branch) — and that
  compiled-output doc has 0 commits in
  `ca1272479..master` and in `ca1272479..0eb929bdb`. `git log
  b44d5772e..807e6906e -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0 over 320 commits), and the same range on
  a20n542 is empty (count 0). The `--all` emit_loops hits
  since `b44d5772e` (e.g. `810b0c9be` on
  `work/bug-land-gate-globcompiled`, a proven-int fold, not
  the x13 annotation fix) are not ancestors of master and
  are not on the n542 tip, so they do not clear the master
  wall. The wall STANDS unaddressed; a master gb30 build on
  this base would be expected to die at the same gcc stage
  before any probe, exactly as a20n499's did.
  `d61a6751a` / `0eb929bdb` landing does not clear it.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `0eb929bdb` on
  a20n542 (0 unique vs master), 0 commits on the
  compiled-output doc in `ca1272479..master`, and
  `git log master --grep=fixed5` yields only `b691a7ea9`/the
  landing and sibling Status prose (this lane's predecessors
  included) citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict (nor is `d61a6751a`, a factory-pin code fix
  with no corpus verdict). Not cleared; and the standing
  emit_loops wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision
(re-check again before any future build). No `--no-cache`
used anywhere this round. No shape is claimed `identical`
on a binary from this base, and ancestry alone is not a
binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n596-*`, run in this
worktree at `807e6906e`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n591 sequence above (itself unchanged from
a20n586/a20n579/a20n574/a20n569/a20n564, sharpened there) —
(1) an emit_loops x13 fix landed on master AND a fixed5+
successor corpus verdict superseding the recorded RED 10/18
(86/296 recount; BinOp-left-drop and tsolve q4 remainders
resolved or dispositioned by a20n542) recorded on a master
tree (`d61a6751a`/`0eb929bdb` / locus5 / fixed4 build rc0 /
the RED fixed5 verdict itself do not satisfy it); (2)
re-run the reference half unchanged; (3) one sole gb30
fleet-form build, absolute out dir, no nested
memcap/sibling/CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 --
python3 tools/selfhost_probe.py build <abs-out>`; (4)
probes per Acceptance, each `identical` from that same
binary — funcs/26+funcs/41 pair, funcs/43, and the extended
shapes; (5) only on all-`identical`: `git rm` this doc in
the same commit and ratchet to zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round:
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md' --include='*.py'` hits only this file, and
no `tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n602: walls ancestry-checked on master `7ed36462d` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n602-gir-selfhost-worklist-part7-pa`, branch
`work/a20n602-gir-selfhost-worklist-part7-pa`, HEAD `7ed36462d`
(== master at round start and at the pre-decision re-check;
ancestry below is checked against that master).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`). Its tip is
  still `0eb929bdb` exactly (code-only `d61a6751a` plus the
  doc-only `0eb929bdb` deleting two unrelated CODEGEN docs),
  an ancestor of master with 0 unique commits vs master and
  0 commits beyond `0eb929bdb` — no follow-ons, and no NEW
  `-> int` emit_loops commit on that tip (the in-tree
  uncommitted/build2-testing fix briefed in earlier rounds
  has still produced no commit on the n542 branch) — and that
  compiled-output doc has 0 commits in
  `ca1272479..master` and in `ca1272479..0eb929bdb`. `git log
  b44d5772e..7ed36462d -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0 over 334 commits), and the same range on
  a20n542 is empty (count 0). The `--all` emit_loops hits
  since `b44d5772e` (e.g. `810b0c9be` on other lanes, a
  proven-int fold, not the x13 annotation fix) are not
  ancestors of master and are not on the n542 tip, so they
  do not clear the master wall. The wall STANDS unaddressed;
  a master gb30 build on this base would be expected to die
  at the same gcc stage before any probe, exactly as
  a20n499's did. `d61a6751a` / `0eb929bdb` landing does not
  clear it.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `0eb929bdb` on
  a20n542 (0 unique vs master), 0 commits on the
  compiled-output doc in `ca1272479..master`, and
  `git log master --grep=fixed5` yields only `b691a7ea9`/the
  landing and sibling Status prose (this lane's predecessors
  included) citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict (nor is `d61a6751a`, a factory-pin code fix
  with no corpus verdict). Not cleared; and the standing
  emit_loops wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision
(re-check again before any future build). No `--no-cache`
used anywhere this round. No shape is claimed `identical`
on a binary from this base, and ancestry alone is not a
binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n602-*`, run in this
worktree at `7ed36462d`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.2 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.2 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n596 sequence above (itself unchanged from
a20n591/a20n586/a20n579/a20n574/a20n569/a20n564, sharpened
there) — (1) an emit_loops x13 fix landed on master AND a
fixed5+ successor corpus verdict superseding the recorded
RED 10/18 (86/296 recount; BinOp-left-drop and tsolve q4
remainders resolved or dispositioned by a20n542) recorded
on a master tree (`d61a6751a`/`0eb929bdb` / locus5 / fixed4
build rc0 / the RED fixed5 verdict itself do not satisfy
it); (2) re-run the reference half unchanged; (3) one sole
gb30 fleet-form build, absolute out dir, no nested
memcap/sibling/CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 --
python3 tools/selfhost_probe.py build <abs-out>`; (4)
probes per Acceptance, each `identical` from that same
binary — funcs/26+funcs/41 pair, funcs/43, and the extended
shapes; (5) only on all-`identical`: `git rm` this doc in
the same commit and ratchet to zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round:
`grep -rn GIR_selfhost_worklist-part7-part1-part1
--include='*.md' --include='*.py'` hits only this file, and
no `tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n606: walls ancestry-checked on master `1537376e6` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n606-gir-selfhost-worklist-part7-pa`, branch
`work/a20n606-gir-selfhost-worklist-part7-pa`, HEAD `1537376e6`
(== master at round start and at the pre-decision re-check;
ancestry below is checked against that master).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`). Its tip is
  still `0eb929bdb` exactly (code-only `d61a6751a` plus the
  doc-only `0eb929bdb` deleting two unrelated CODEGEN docs),
  an ancestor of master with 0 unique commits vs master and
  0 commits beyond `0eb929bdb` — no follow-ons, and no NEW
  `-> int` emit_loops commit on that tip (the in-tree
  uncommitted/build2-testing fix briefed in earlier rounds
  has still produced no commit on the n542 branch) — and that
  compiled-output doc has 0 commits in
  `ca1272479..master` and in `ca1272479..0eb929bdb`. `git log
  b44d5772e..1537376e6 -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0 over 341 commits), and the same range on
  a20n542 is empty (count 0). The `--all` emit_loops hits
  since `b44d5772e` (e.g. `810b0c9be` on other lanes, a
  proven-int fold, not the x13 annotation fix) are not
  ancestors of master and are not on the n542 tip, so they
  do not clear the master wall. The wall STANDS unaddressed;
  a master gb30 build on this base would be expected to die
  at the same gcc stage before any probe, exactly as
  a20n499's did. `d61a6751a` / `0eb929bdb` landing does not
  clear it.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `0eb929bdb` on
  a20n542 (0 unique vs master), 0 commits on the
  compiled-output doc in `ca1272479..master`, and
  `git log master --grep=fixed5` yields only `b691a7ea9`/the
  landing and sibling Status prose (this lane's predecessors
  included) citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict (nor is `d61a6751a`, a factory-pin code fix
  with no corpus verdict). Not cleared; and the standing
  emit_loops wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision
(re-check again before any future build). No `--no-cache`
used anywhere this round. No shape is claimed `identical`
on a binary from this base, and ancestry alone is not a
binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n606-*`, run in this
worktree at `1537376e6`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.2 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n602 sequence above — (1) an emit_loops x13 fix
landed on master AND a fixed5+ successor corpus verdict
superseding the recorded RED 10/18 (86/296 recount;
BinOp-left-drop and tsolve q4 remainders resolved or
dispositioned by a20n542) recorded on a master tree
(`d61a6751a`/`0eb929bdb` / locus5 / fixed4 build rc0 / the
RED fixed5 verdict itself do not satisfy it); (2) re-run
the reference half unchanged; (3) one sole gb30 fleet-form
build, absolute out dir, no nested memcap/sibling/CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside the doc itself found this round,
and no `tools/suite.py` registration names this doc). This
doc must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n611: walls ancestry-checked on master `9a5a169ce`/`8f97f34b2` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n611-gir-selfhost-worklist-part7-pa`, branch
`work/a20n611-gir-selfhost-worklist-part7-pa`, HEAD `9a5a169ce`
(== master at round start, 353 commits since `b44d5772e`;
master moved mid-round to `8f97f34b2`, 358 since
`b44d5772e`; ancestry below re-checked against that newer
master at the pre-decision re-check, walls unchanged).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).
No production code changed.

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, read-only git only — sibling
a20n542/n493 trees and processes never touched; checked at
round start and again immediately before the build decision):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites, `f4fc6cec1`):
  successor lane a20n542 owns the compiled-output doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`). Its tip is
  still `0eb929bdb` exactly (code-only `d61a6751a` plus the
  doc-only `0eb929bdb` deleting two unrelated CODEGEN docs),
  an ancestor of master with 0 unique commits vs master and
  0 commits beyond `0eb929bdb` — no follow-ons, and no NEW
  `-> int` emit_loops commit on that tip (the in-tree
  uncommitted/build2-testing fix briefed in earlier rounds
  has still produced no commit on the n542 branch) — and that
  compiled-output doc has 0 commits in
  `ca1272479..master` and in `ca1272479..0eb929bdb`. `git log
  b44d5772e..9a5a169ce -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0 over 353 commits; count 0 over 358 at
  the `8f97f34b2` pre-decision re-check), and the same range
  on a20n542 is empty (count 0). The `--all` emit_loops
  file-touching hits since `b44d5772e` (e.g. `810b0c9be` on
  other lanes, a proven-int fold, not the x13 annotation
  fix) are not ancestors of master and are not on the n542
  tip, so they do not clear the master wall. The wall STANDS
  unaddressed; a master gb30 build on this base would be
  expected to die at the same gcc stage before any probe,
  exactly as a20n499's did. `d61a6751a` / `0eb929bdb` landing
  does not clear it.
- int-len/fixed5 corpus verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the a20n493
  final verdict is RECORDED but RED at a pre-wall base:
  `b691a7ea9` (landed as `ca1272479`, "corpus 86/296 recount"
  in the landing subject, 86/314 in the `b691a7ea9` body)
  records fixed5 corpus 10/18 identical, with BinOp-left-drop
  rc0 diffs and the tsolve q4 segv still open in a20n542's
  scope. No fixed5+ successor verdict commit exists:
  read-only git shows 0 commits beyond `0eb929bdb` on
  a20n542 (0 unique vs master), 0 commits on the
  compiled-output doc in `ca1272479..master`, and the
  master `--grep=fixed5` hits are that landing/interim plus
  sibling census/Status prose (this lane's predecessors
  included) citing that RED verdict as the standing state.
  A locus landing, and a RED corpus verdict measured at a
  pre-emit_loops-wall base, are not a cleared master-tree
  probe verdict (nor is `d61a6751a`, a factory-pin code fix
  with no corpus verdict). Not cleared; and the standing
  emit_loops wall above keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision
(re-check again before any future build). No `--no-cache`
used anywhere this round. No shape is claimed `identical`
on a binary from this base, and ancestry alone is not a
binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n611-*`, run in this
worktree at `9a5a169ce`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.2 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence once BOTH walls clear: unchanged
from the a20n606 sequence above — (1) an emit_loops x13 fix
landed on master AND a fixed5+ successor corpus verdict
superseding the recorded RED 10/18 (86/296 recount;
BinOp-left-drop and tsolve q4 remainders resolved or
dispositioned by a20n542) recorded on a master tree
(`d61a6751a`/`0eb929bdb` / locus5 / fixed4 build rc0 / the
RED fixed5 verdict itself do not satisfy it); (2) re-run
the reference half unchanged; (3) one sole gb30 fleet-form
build, absolute out dir, no nested memcap/sibling/CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW).
Disposition: doc STAYS, citers untouched (the only outside
hit for this leaf's path this round is a historical filename
mention in `GIR_selfhost_worklist-part4.md:2968`, and no
`tools/suite.py` registration names this doc). This doc
must not be deleted on reference-path results alone.

## Status — 2026-12-15 (a20n620: emit_loops wall CLEARED on master, sole gb30 build rc0 — but every probe DIFFERENT verbatim, doc stays)

Lane `a20n620-gir-selfhost-worklist-part7-pa`, branch
`work/a20n620-gir-selfhost-worklist-part7-pa`, HEAD `c0b473824`
(== master at round start and at the pre-build re-check).
Verdict: **partial** (the briefed gb30 binary clause was
finally taken and MEASURED; all probes DIFFERENT, so the doc
must not be deleted). No production code changed.

Wall update, ancestry-checked FIRST and again immediately
before the build (`git merge-base --is-ancestor dc2381982
master` and `... HEAD` both TRUE): the emit_loops x13 fix
`dc2381982` ("pin _gen_for_list return -> int", landed on
master via parent interim `abf8ed030`, a20n542's tree having
measured sole gb30 rc0 linked) IS an ancestor of this base.
The wall that stopped every predecessor round above is
cleared on master. The briefed Fixed5 RED families
(BinOp-left-drop, q4 tsolve, in a20n542's compiled-output
scope) were NOT assumed cleared: the probes below were run
and are recorded verbatim instead of attributed by name
beyond their localized hunks.

Reference half, fresh (each `tools/memslot.py --gb 8
--minutes 60`, `--label a20n620-*`, run in this worktree):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.2 GB. The
five extended shapes (scratch files under
`build/a20n620-extended/`, not committed: lifted closure
called `inner(c=30, a=10, b=20, extra=7)` and
`inner(**{"b": 5, "a": 4})`; generator
`countdown(step=5, start=100, n=2)` /
`countdown(n=2, start=0, step=1)` over
`for i in range(n): yield x`; `cfg(name, retries=3, *extra,
verbose=False, **opts)` called keyword-out-of-order,
`cfg(*["y", 4, 5], **{"verbose": True, "z": 1})` and
`cfg("z", **{"retries": 7})`; `*a, **k` lambda
(`print(len(a), k.get("x", 0), k.get("y", 0))`) called
directly and through `g = f`; the three binding-error
shapes caught as `TypeError`) are reference-clean:
`tools/pydiff.py` over all five: `5 programs: OK 5`, exit 0,
peak 1.1 GB. Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No `--no-cache`
used anywhere this round.

Binary half — sole gb30 fleet-form build, MEASURED rc0:

    python3 tools/memslot.py --gb 30 --minutes 240 --label a20n620-build -- python3 tools/selfhost_probe.py build /Users/mrs/net/chatgpt/claude/a20-a20n620-gir-selfhost-worklist-part7-pa/build/selfhost-a20n620

(no nested memcap, no sibling/CAS binary). Exit 0, peak
20.8 GB (ceiling 30.0), `mojo_selfhost` present (21 MB) at
`<abs-out>/mojo_selfhost`; build log
`build/selfhost-a20n620-build.log` in this worktree. This
is the first binary verdict on a master tree since the
emit_loops wall cleared.

Probes from that SAME binary (each gb8 memslot) — every
one DIFFERENT, verbatim verdict lines:

    26_kwargs_sorted_items       rc=1    utf8-ok DIFFERENT (2679 diff lines)
    41_kwargs_statement_fixed_param rc=0    utf8-ok DIFFERENT (32 diff lines)

(`SELFHOST_OUT=<abs-out>` `test_gir_selfhost_worklist_part7.py`,
exit 1, peak 0.1 GB; the 26/41 pair in that order.)

    43_kwargs_statement_default_view rc=0    utf8-ok DIFFERENT (87 diff lines)

(`SELFHOST_OUT=<abs-out>` `test_gir_selfhost_worklist_part7_part1_part2.py`:
structural PASS x3, then the probe line above and
`FAIL: probe reported a difference`, exit 1, peak 0.2 GB.)

    ext_closure                  rc=0    utf8-ok DIFFERENT (135 diff lines)
    ext_generator                rc=1    utf8-ok DIFFERENT (1862 diff lines)
    ext_cfg                      rc=0    utf8-ok DIFFERENT (464 diff lines)
    ext_lambda                   rc=0    utf8-ok DIFFERENT (72 diff lines)
    ext_binding                  rc=0    utf8-ok DIFFERENT (312 diff lines)

(`tools/selfhost_probe.py probe <abs-out>` over the five
scratch shapes, exit 1, peak 0.1 GB.)

Localized diff character (verbatim cores; probe `-v` prints
the first 60 diff lines per program, logs in this worktree
as `build/a20n620-probe26.log`, `build/a20n620-probe41.log`,
`build/a20n620-probeextv.log`):

- funcs/41 (complete 32-line diff): confined to `show()`'s
  `print(a, b, c)` lowering and the string pool — reference
  `_t4 = _slit_10000; mojo_print (_t4);` (twice, the `" "`
  separator) vs self-hosted `mojo_print (0);` (twice), the
  end literal renumbered (`_slit_10001 = "\n"` in the
  reference pool vs `_slit_10000 = "\n"` self-hosted, no
  `" "` entry). No diff hunk touches a keyword call site
  in `main()`. funcs/43 (87 lines) shows the same
  `mojo_print (0)` separator core in both `show` and
  `place` bodies with `_slit` renumbering cascades. The
  rc0 extended shapes show that same separator core
  (`ext_closure`/`ext_cfg`/`ext_binding` first hunks) plus
  temp-renumber cascades; `ext_lambda` additionally shows
  truncated declarations in the self-hosted output
  (`-  int64_t _t10;` / `+   _t10;`, likewise `_t20`/`_t22`)
  and `_t15 = 0;` where the reference returns the print
  result path. No attribution beyond these hunks is
  claimed for the rc0 family here.
- funcs/26 and `ext_generator`: rc1, no `.ci` written
  (the 2679/1862 diff lines are the whole reference file
  missing). Direct binary run on the probe copy of
  funcs/26 verbatim (addresses ASLR-varying, symbols and
  offsets as printed): `Unhandled exception:` (empty
  message), frame 0 `mojo_raise + 400`, frame 1
  `mojo_middle_coro_refuse_multi_slot_target_over_nontuple_generator_815e8f + 1392`,
  frame 2 `gimple_codegen__run_pipeline_cedd63 + 376`.
  Neither program has a multi-slot target over a
  nontuple generator in source (26: `for k, v in
  sorted(kwargs.items())`; ext_generator: single-slot
  `for i in range(n)`), so the refusal itself misfires
  on the self-hosted path; recorded as measured, not
  traced further in this doc-only lane.

Disposition: doc STAYS, citers untouched (only outside hit
remains the historical `GIR_selfhost_worklist-part4.md:2968`
filename mention; no `tools/suite.py` registration names
this doc). No shape — pair, funcs/43, or extended — is
`identical` on this binary, so Acceptance is not met and
the doc was NOT deleted; the reference-path results alone
do not close it, exactly as every predecessor round held.

Exact remainders / closing sequence (re-check ancestry
against the then-master first): (1) the successor owner
lane (a20n542's compiled-output scope) lands fixes on
master for the two measured families above — the rc0
print-separator/`_slit` family (funcs/41's verbatim
`mojo_print (0)` core, with `ext_lambda`'s truncated
declarations dispositioned) and the rc1
`coro_refuse_multi_slot_target_over_nontuple_generator`
misfire on funcs/26/ext_generator — together with the
briefed Fixed5 remainders (BinOp-left-drop, q4 tsolve)
resolved or dispositioned there; this lane measured them
only. (2) Re-run the reference half (part1 test 14/14;
part2 structural PASS; pydiff funcs/26,41,42,43 +
params/30,31 6/6; extended shapes reference-clean) to
confirm it is unchanged. (3) One sole gb30 fleet-form
build, absolute out dir, no nested memcap/sibling/CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; the binary must appear at
`<abs-out>/mojo_selfhost`. (4) Probes per Acceptance, each
requiring `identical` from that same binary: the
funcs/26+funcs/41 pair, the funcs/43 probe, and the five
extended shapes. (5) Only on all-`identical`: `git rm`
this doc in the same commit and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status — 2026-12-15 (a20n627: n542 ancestry-checked FIRST and walls stand on master `a75047586` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n627-gir-selfhost-worklist-part7-pa`, branch
`work/a20n627-gir-selfhost-worklist-part7-pa`, HEAD
`a75047586` (== master at round start and at the
pre-decision re-check immediately before the build
decision). Verdict: **partial** (ancestry + fresh
reference evidence; the gb30 binary clause was NOT taken
because the remaining walls stand — see the explicit skip
justification below). No production code changed.

Walls, ancestry-checked FIRST (`git merge-base
--is-ancestor`, read-only git only — sibling a20n542 tree
and processes never touched, not read as proof, not waited
on; checked at round start and again at the pre-decision
re-check, master unmoved at `a75047586` at both):

- emit_loops x13 CLEARED (standing from a20n620):
  `dc2381982` is an ancestor of master (via `abf8ed030`),
  and a20n619/a20n620 measured sole gb30 builds rc0 linked
  from master trees.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-
  compiled-output-d`, owner of the compiled-output doc
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`) has NO
  follow-ons beyond `dc2381982`: `git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d`
  = 0 and its tip IS `dc2381982` exactly (0 unique commits
  vs master), and that compiled-output doc has 0 commits
  in `ca1272479..master`. The `_eci` presence fix is NOT
  on that tip or on master: at HEAD
  `mojo/middle/comptime.py:2237` still reads
  `v = bindings.get(node.name)` (the uncommitted-in-
  sibling fix briefed last round has produced no commit),
  and DBG53 instrumentation has 0 hits in `mojo/`. The
  relevant-file diff `c0b473824..master` over
  `comptime.py`, `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/` and
  `mojo/backend_gimple/emit_loops.py` is EMPTY; the only
  backend diffs in that range are `emit_calls.py` /
  `emit_exprs.py` via `01d71809d` (the gate-arms verbatim
  AST-identical extraction, behaviour-preserving by
  construction, no `_slit`/`coro_refuse`/BinOp subject) —
  not an n542 follow-on and not a successor verdict.
- Remaining families therefore STAND as measured RED by
  a20n619/a20n620 on master-tree gb30 binaries, all in
  a20n542's compiled-output scope and none cleared by any
  commit above: BinOp-left-drop rc0 diffs (a20n619 corpus
  10/18, m1/m2/m4/m5/q1/t5/tc) and q4 tsolve rc139;
  refuse-multi-slot coro misfire (funcs/26 rc1,
  `coro_refuse_multi_slot_target_over_nontuple_generator`
  2679 diff lines, plus generator shapes); print-separator /
  `_slit` rc0 family (funcs/41 32 lines, funcs/43 87);
  subscriptable/unpack remainders.

Per the brief, no gb30 build was burned — justified
explicitly: with 0 n542 follow-ons beyond `dc2381982` and
every remaining family standing RED on the last measured
master-tree binary (a20n620, whose base `c0b473824` differs
from this HEAD only by the verbatim arms extraction above
in the relevant backend files), a sole gb30 build from
this tree would only re-measure a20n620's RED probes, not
test any new fix. No `--no-cache` used anywhere this
round. No shape is claimed `identical` on a binary from
this base, and ancestry alone is not a binary verdict for
this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n627-*`, run in this
worktree at `a75047586`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.1 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=1 naming ONE
unrelated pre-existing over-baseline citation in the
stage2 comptimevar doc (a deleted gate doc, baseline 0) —
not this doc and not introduced here; re-run after and
confirm unchanged (zero NEW from this edit). No production
code touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence: unchanged from the a20n620
sequence above, with step (1) as it stands — the successor
owner lane (a20n542) lands fixes on master for the rc0
print-separator/`_slit` family, the rc1 coro-refuse
misfire, BinOp-left-drop (`_eci` presence fix committed,
not `bindings.get`), q4 tsolve and the
subscriptable/unpack remainders (emit_loops `dc2381982`
already cleared); then (2) re-run the reference half
unchanged; (3) one sole gb30 fleet-form build, absolute
out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW.
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside this doc itself and the
historical filename mentions in
`GIR_selfhost_worklist-part4.md:2968,3326` found this
round, and no `tools/suite.py` registration names this
doc). This doc must not be deleted on reference-path
results alone.

## Status — 2026-12-15 (a20n630: n542 ancestry-checked FIRST and walls stand on master `6d90ae1df` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n630-gir-selfhost-worklist-part7-pa`, branch
`work/a20n630-gir-selfhost-worklist-part7-pa`, HEAD
`a50529b72` (master `6d90ae1df` at round start and at the
pre-decision re-check immediately before the build
decision). Verdict: **partial** (ancestry + fresh
reference evidence; the gb30 binary clause was NOT taken
because the remaining walls stand — see the explicit skip
justification below). No production code changed.

Walls, ancestry-checked FIRST (`git merge-base
--is-ancestor`, read-only git only — sibling a20n542 tree
and processes never touched, not read as proof, not waited
on; checked at round start and again at the pre-decision
re-check, master unmoved at `6d90ae1df` at both):

- emit_loops x13 CLEARED (standing from a20n620):
  `dc2381982` is an ancestor of master (via `abf8ed030`),
  and a20n619/a20n620 measured sole gb30 builds rc0 linked
  from master trees.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-
  compiled-output-d`, owner of the compiled-output doc
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`) has NO
  follow-ons beyond `dc2381982`: `git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d`
  = 0 and its tip IS `dc2381982` exactly (0 unique commits
  vs master: `master..work/a20n542-...` = 0), and that
  compiled-output doc has 0 commits in
  `dc2381982..master`. The `_eci` presence fix is NOT
  on that tip or on master: at HEAD
  `mojo/middle/comptime.py:2237` still reads
  `v = bindings.get(node.name)` (the uncommitted-in-
  sibling fix briefed in earlier rounds has produced no
  commit), and DBG53 instrumentation has 0 hits in
  `mojo/`. The relevant-file diff `c0b473824..master`
  (a20n620's base) over `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/` and
  `mojo/backend_gimple/emit_loops.py` is EMPTY (0 commits);
  the only backend diffs in that range since the a20n627
  round are the same subjects widened — `emit_calls.py` /
  `emit_exprs.py` via `01d71809d` (the gate-arms verbatim
  AST-identical extraction, landed as `de091df8f`) and
  `emit_methods.py` / `module_gen.py` via the gate
  pydiff-ratchet mutator-none change (`ca4b6eb12` et al.) —
  neither touches the `_slit` print-separator core, the
  `coro_refuse` misfire, BinOp-left-drop/`_eci`, tsolve q4
  or the subscriptable/unpack subjects (diff grep for
  `_slit|coro_refuse|refuse_multi|_eci` empty) — not an
  n542 follow-on and not a successor verdict.
- Remaining families therefore STAND as measured RED by
  a20n619/a20n620 on master-tree gb30 binaries, all in
  a20n542's compiled-output scope and none cleared by any
  commit above: BinOp-left-drop rc0 diffs (a20n619 corpus
  10/18, m1/m2/m4/m5/q1/t5/tc) and q4 tsolve rc139;
  refuse-multi-slot coro misfire (funcs/26 rc1,
  `coro_refuse_multi_slot_target_over_nontuple_generator`
  2679 diff lines, plus generator shapes); print-separator /
  `_slit` rc0 family (funcs/41 32 lines, funcs/43 87);
  subscriptable/unpack remainders.

Per the brief, no gb30 build was burned — justified
explicitly: with 0 n542 follow-ons beyond `dc2381982` and
every remaining family standing RED on the last measured
master-tree binary (a20n620, whose base `c0b473824` differs
from this master only by the arms extraction and
mutator-none changes above in the relevant backend files,
and by doc/ledger commits elsewhere), a sole gb30 build
from this tree would only re-measure a20n620's RED probes,
not test any new fix. No `--no-cache` used anywhere this
round. No shape is claimed `identical` on a binary from
this base, and ancestry alone is not a binary verdict for
this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n630-*`, run in this
worktree at `a50529b72`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production
code touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence: unchanged from the a20n627
sequence above (itself from a20n620) — (1) the successor
owner lane (a20n542) lands fixes on master for the rc0
print-separator/`_slit` family, the rc1 coro-refuse
misfire, BinOp-left-drop (`_eci` presence fix committed,
not `bindings.get`), q4 tsolve and the
subscriptable/unpack remainders (emit_loops `dc2381982`
already cleared); then (2) re-run the reference half
unchanged; (3) one sole gb30 fleet-form build, absolute
out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW.
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside this doc itself and the
historical filename mentions in
`GIR_selfhost_worklist-part4.md:2968,3326` found this
round, and no `tools/suite.py` registration names this
doc). This doc must not be deleted on reference-path
results alone.

## Status — 2026-12-15 (a20n636: n542 ancestry-checked FIRST and walls stand on master `c8858f5fe` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n636-gir-selfhost-worklist-part7-pa`, branch
`work/a20n636-gir-selfhost-worklist-part7-pa`, HEAD
`343af6468` (== master at round start; master moved
mid-round to `c8858f5fe`, the a20n635/a20n637 doc-only
landings touching the part2/stage2 docs only — 2 md files,
relevant diff HEAD..master empty; ancestry below checked
against that newer master at the pre-decision re-check
immediately before the build decision, walls unchanged).
Verdict: **partial** (ancestry + fresh reference evidence;
the gb30 binary clause was NOT taken because the remaining
walls stand — see the explicit skip justification below).
No production code changed.

Walls, ancestry-checked FIRST (`git merge-base
--is-ancestor`, read-only git only — sibling a20n542 tree
and processes never touched, not read as proof, not waited
on; checked at round start and again at the pre-decision
re-check):

- emit_loops x13 CLEARED (standing from a20n620):
  `dc2381982` is an ancestor of master (via `abf8ed030`)
  and of HEAD; it is the sole `emit_loops.py` commit in
  `b44d5772e..master` (count 1), with 0 `emit_loops.py`
  commits in `dc2381982..master`, and a20n619/a20n620
  measured sole gb30 builds rc0 linked from master trees.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-
  compiled-output-d`, owner of the compiled-output doc
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`) has NO
  follow-ons beyond `dc2381982`: `git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d`
  = 0 and its tip IS `dc2381982` exactly (0 unique commits
  vs master: `master..work/a20n542-...` = 0, at both
  master tips), and that compiled-output doc has 0 commits
  in `dc2381982..master` and in `ca1272479..master`. The
  `_eci` presence fix is NOT on that tip or on master: at
  HEAD `mojo/middle/comptime.py:2237` still reads
  `v = bindings.get(node.name)` (and the HEAD..master diff
  over that file is empty), and DBG53 instrumentation has
  0 hits in `mojo/`. The relevant-file diff
  `c0b473824..master` (a20n620's base) over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and `mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits, 0 diff lines); the only backend
  diffs in that range are `emit_calls.py` / `emit_exprs.py`
  / `emit_methods.py` / `module_gen.py` via `01d71809d`
  (the gate-arms verbatim AST-identical extraction, landed
  as `de091df8f`) and the gate pydiff-ratchet mutator-none
  change (`ca4b6eb12` et al.) — neither touches the `_slit`
  print-separator core, the `coro_refuse` misfire,
  BinOp-left-drop/`_eci`, tsolve q4 or the
  subscriptable/unpack subjects (diff grep for
  `_slit|coro_refuse|refuse_multi|_eci` count 0) — not an
  n542 follow-on and not a successor verdict.
- Remaining families therefore STAND as measured RED by
  a20n619/a20n620 on master-tree gb30 binaries, all in
  a20n542's compiled-output scope and none cleared by any
  commit above: BinOp-left-drop rc0 diffs (a20n619 corpus
  10/18, m1/m2/m4/m5/q1/t5/tc) and q4 tsolve rc139;
  refuse-multi-slot coro misfire (funcs/26 rc1,
  `coro_refuse_multi_slot_target_over_nontuple_generator`
  2679 diff lines, plus generator shapes); print-separator /
  `_slit` rc0 family (funcs/41 32 lines, funcs/43 87);
  subscriptable/unpack remainders.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned — justified
explicitly: with 0 n542 follow-ons beyond `dc2381982` and
every remaining family standing RED on the last measured
master-tree binary (a20n620, whose base `c0b473824` differs
from this master only by the arms extraction and
mutator-none changes above in the relevant backend files,
and by doc/ledger commits elsewhere), a sole gb30 build
from this tree would only re-measure a20n620's RED probes,
not test any new fix. No `--no-cache` used anywhere this
round. No shape is claimed `identical` on a binary from
this base, and ancestry alone is not a binary verdict for
this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n636-*`, run in this
worktree at `343af6468`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.2 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.0 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production
code touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence: unchanged from the a20n630
sequence above (itself from a20n627/a20n620) — (1) the
successor owner lane (a20n542) lands fixes on master for
the rc0 print-separator/`_slit` family, the rc1
coro-refuse misfire, BinOp-left-drop (`_eci` presence fix
committed, not `bindings.get`), q4 tsolve and the
subscriptable/unpack remainders (emit_loops `dc2381982`
already cleared); then (2) re-run the reference half
unchanged; (3) one sole gb30 fleet-form build, absolute
out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW.
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside this doc itself and the
historical filename mentions in
`GIR_selfhost_worklist-part4.md:2968,3326` found this
round, and no `tools/suite.py` registration names this
doc). This doc must not be deleted on reference-path
results alone.

## Status — 2026-12-15 (a20n643: n542 ancestry-checked FIRST and walls stand on master `b5812482e` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n643-gir-selfhost-worklist-part7-pa`, branch
`work/a20n643-gir-selfhost-worklist-part7-pa`, HEAD
`beba4ca1a` (== master at round start; master moved
mid-round to `b5812482e`, the a20n641 stage2 doc-only
landing touching one stage2 md only — relevant diff
HEAD..master over comptime/coro/tsolve/emit_loops empty,
0 lines; ancestry below checked against that newer
master at the pre-decision re-check immediately before
the build decision, walls unchanged).
Verdict: **partial** (ancestry + fresh reference evidence;
the gb30 binary clause was NOT taken because the remaining
walls stand — see the explicit skip justification below).
No production code changed.

Walls, ancestry-checked FIRST (`git merge-base
--is-ancestor`, read-only git only — sibling a20n542 tree
and processes never touched, not read as proof, not waited
on; checked at round start and again at the pre-decision
re-check):

- emit_loops x13 CLEARED (standing from a20n620):
  `dc2381982` is an ancestor of master (via `abf8ed030`)
  and of HEAD; it is the sole `emit_loops.py` commit in
  `b44d5772e..master` (count 1), with 0 `emit_loops.py`
  commits in `dc2381982..master`, and a20n619/a20n620
  measured sole gb30 builds rc0 linked from master trees.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-
  compiled-output-d`, owner of the compiled-output doc
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`) has NO
  follow-ons beyond `dc2381982`: `git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d`
  = 0 and its tip IS `dc2381982` exactly (0 unique commits
  vs master: `master..work/a20n542-...` = 0, at both
  master tips), and that compiled-output doc has 0 commits
  in `dc2381982..master` and in `ca1272479..master`. The
  `_eci` presence fix is NOT on that tip or on master: at
  HEAD, at master and at the n542 tip
  `mojo/middle/comptime.py:2237` still reads
  `v = bindings.get(node.name)` (the uncommitted-in-
  sibling fix briefed in earlier rounds has produced no
  commit), and DBG53 instrumentation has 0 hits in
  `mojo/` at HEAD, at the n542 tip and at master. The
  relevant-file diff `c0b473824..master` (a20n620's base)
  over `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and `mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits, 0 diff lines); the only backend
  diffs in that range are `emit_calls.py` / `emit_exprs.py`
  / `emit_methods.py` / `module_gen.py` via `01d71809d`
  (the gate-arms verbatim AST-identical extraction, landed
  as `de091df8f`) and the gate pydiff-ratchet mutator-none
  change (`ca4b6eb12` et al.) — neither touches the `_slit`
  print-separator core, the `coro_refuse` misfire,
  BinOp-left-drop/`_eci`, tsolve q4 or the
  subscriptable/unpack subjects (diff grep for
  `_slit|coro_refuse|refuse_multi|_eci` count 0) — not an
  n542 follow-on and not a successor verdict.
- Remaining families therefore STAND as measured RED by
  a20n619/a20n620 on master-tree gb30 binaries, all in
  a20n542's compiled-output scope and none cleared by any
  commit above: BinOp-left-drop rc0 diffs (a20n619 corpus
  10/18, m1/m2/m4/m5/q1/t5/tc) and q4 tsolve rc139;
  refuse-multi-slot coro misfire (funcs/26 rc1,
  `coro_refuse_multi_slot_target_over_nontuple_generator`
  2679 diff lines, plus generator shapes); print-separator /
  `_slit` rc0 family (funcs/41 32 lines, funcs/43 87);
  subscriptable/unpack remainders.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned — justified
explicitly: with 0 n542 follow-ons beyond `dc2381982` and
every remaining family standing RED on the last measured
master-tree binary (a20n620, whose base `c0b473824` differs
from this master only by the arms extraction and
mutator-none changes above in the relevant backend files,
and by doc/ledger commits elsewhere), a sole gb30 build
from this tree would only re-measure a20n620's RED probes,
not test any new fix. No `--no-cache` used anywhere this
round. No shape is claimed `identical` on a binary from
this base, and ancestry alone is not a binary verdict for
this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n643-*`, run in this
worktree at `beba4ca1a`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production
code touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence: unchanged from the a20n636
sequence above (itself from a20n630/a20n627/a20n620) — (1)
the successor owner lane (a20n542) lands fixes on master
for the rc0 print-separator/`_slit` family, the rc1
coro-refuse misfire, BinOp-left-drop (`_eci` presence fix
committed, not `bindings.get`), q4 tsolve and the
subscriptable/unpack remainders (emit_loops `dc2381982`
already cleared); then (2) re-run the reference half
unchanged; (3) one sole gb30 fleet-form build, absolute
out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW.
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside this doc itself and the
historical filename mentions in
`GIR_selfhost_worklist-part4.md:2968,3326` found this
round, and no `tools/suite.py` registration names this
doc). This doc must not be deleted on reference-path
results alone.

## Status — 2026-12-15 (a20n650: n542 ancestry-checked FIRST and walls stand on master `de2a14ad6` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n650-gir-selfhost-worklist-part7-pa`, branch
`work/a20n650-gir-selfhost-worklist-part7-pa`, HEAD
`de2a14ad6` (== master at round start and at the
pre-decision re-check immediately before the build
decision). Verdict: **partial** (ancestry + fresh
reference evidence; the gb30 binary clause was NOT taken
because the remaining walls stand — see the explicit skip
justification below). No production code changed.

Walls, ancestry-checked FIRST (`git merge-base
--is-ancestor`, read-only git only — sibling a20n542 tree
and processes never touched, not read as proof, not waited
on; checked at round start and again at the pre-decision
re-check, master unmoved at `de2a14ad6` at both):

- emit_loops x13 CLEARED (standing from a20n620):
  `dc2381982` is an ancestor of master (via `abf8ed030`)
  and of HEAD; it is the sole `emit_loops.py` commit in
  `b44d5772e..master` (count 1), with 0 `emit_loops.py`
  commits in `dc2381982..master`, and a20n619/a20n620
  measured sole gb30 builds rc0 linked from master trees.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-
  compiled-output-d`, owner of the compiled-output doc
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`) has NO
  follow-ons beyond `dc2381982`: `git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d`
  = 0 and its tip IS `dc2381982` exactly (0 unique commits
  vs master: `master..work/a20n542-...` = 0, at both
  master tips checked), and that compiled-output doc has
  0 commits in `dc2381982..master` and in
  `ca1272479..master`. The `_eci` presence fix is NOT
  on that tip or on master: at HEAD, at master, at the
  n542 tip and at `dc2381982`
  `mojo/middle/comptime.py:2237` still reads
  `v = bindings.get(node.name)` (the uncommitted-in-
  sibling fix briefed in earlier rounds has produced no
  commit beyond `dc2381982`), and DBG53 instrumentation
  has 0 hits in `mojo/` at HEAD, at the n542 tip and at
  master. The relevant-file diff `c0b473824..master`
  (a20n620's base) over `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/` and
  `mojo/backend_gimple/emit_loops.py` is EMPTY (0 diff
  lines), and the same loci diff `dc2381982..master` is
  empty (0 lines); a diff grep for
  `_slit|coro_refuse|refuse_multi|_eci` over
  `mojo/backend_gimple/` in `c0b473824..master` counts 0
  — no n542 follow-on and no successor verdict.
- Remaining families therefore STAND as measured RED by
  a20n619/a20n620 on master-tree gb30 binaries, all in
  a20n542's compiled-output scope and none cleared by any
  commit above: BinOp-left-drop rc0 diffs (a20n619 corpus
  10/18, m1/m2/m4/m5/q1/t5/tc) and q4 tsolve rc139;
  refuse-multi-slot coro misfire (funcs/26 rc1,
  `coro_refuse_multi_slot_target_over_nontuple_generator`
  2679 diff lines, plus generator shapes); print-separator /
  `_slit` rc0 family (funcs/41 32 lines, funcs/43 87);
  subscriptable/unpack remainders.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned — justified
explicitly: with 0 n542 follow-ons beyond `dc2381982` and
every remaining family standing RED on the last measured
master-tree binary (a20n620, whose base `c0b473824` differs
from this master only in files outside the loci above —
the loci diffs are empty — and by doc/ledger commits
elsewhere), a sole gb30 build from this tree would only
re-measure a20n620's RED probes, not test any new fix.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n650-*`, run in this
worktree at `de2a14ad6`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.2 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production
code touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence: unchanged from the a20n643
sequence above (itself from a20n636/a20n630/a20n627/
a20n620) — (1) the successor owner lane (a20n542) lands
fixes on master for the rc0 print-separator/`_slit`
family, the rc1 coro-refuse misfire, BinOp-left-drop
(`_eci` presence fix committed, not `bindings.get`),
q4 tsolve and the subscriptable/unpack remainders
(emit_loops `dc2381982` already cleared); then (2) re-run
the reference half unchanged; (3) one sole gb30 fleet-form
build, absolute out dir, no nested memcap/sibling/CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW.
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside this doc itself and historical
filename mentions in `the call-spread worklist doc (deleted, closed 2026-12-22)`
and `GIR_selfhost_worklist-part4.md:2968,3326` found this
round, and no `tools/suite.py` registration names this
doc). This doc must not be deleted on reference-path
results alone.

## Status — 2026-12-15 (a20n656: n542 ancestry-checked FIRST and walls stand on master `a71c5f4c8` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n656-gir-selfhost-worklist-part7-pa`, branch
`work/a20n656-gir-selfhost-worklist-part7-pa`, HEAD
`a71c5f4c8` (== master at round start and at the
pre-decision re-check immediately before the build
decision). Verdict: **partial** (ancestry + fresh
reference evidence; the gb30 binary clause was NOT taken
because the remaining walls stand — see the explicit skip
justification below). No production code changed.

Walls, ancestry-checked FIRST (`git merge-base
--is-ancestor`, read-only git only — sibling a20n542 tree
and processes never touched, not read as proof, not waited
on; checked at round start and again at the pre-decision
re-check, master unmoved at `a71c5f4c8` at both):

- emit_loops x13 CLEARED (standing from a20n620):
  `dc2381982` is an ancestor of master (via `abf8ed030`)
  and of HEAD; it is the sole `emit_loops.py` commit in
  `b44d5772e..master` (count 1), with 0 `emit_loops.py`
  commits in `dc2381982..master`, and a20n619/a20n620
  measured sole gb30 builds rc0 linked from master trees.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-
  compiled-output-d`, owner of the compiled-output doc
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`) has NO
  follow-ons beyond `dc2381982`: `git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d`
  = 0 and its tip IS `dc2381982` exactly (0 unique commits
  vs master: `master..work/a20n542-...` = 0, at both
  master tips checked), and that compiled-output doc has
  0 commits in `dc2381982..master` and in
  `ca1272479..master`. The `_eci` presence fix is NOT
  on that tip or on master: at HEAD, at master and at the
  n542 tip `mojo/middle/comptime.py:2237` still reads
  `v = bindings.get(node.name)` (the uncommitted-in-
  sibling fix briefed in earlier rounds has produced no
  commit beyond `dc2381982`), and DBG53 instrumentation
  has 0 hits in `mojo/` at HEAD, at the n542 tip and at
  master. The relevant-file diff `c0b473824..master`
  (a20n620's base) over `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/` and
  `mojo/backend_gimple/emit_loops.py` is EMPTY (0 diff
  lines), and the same loci diff `dc2381982..master` is
  empty (0 lines); a diff grep for
  `_slit|coro_refuse|refuse_multi|_eci` over
  `mojo/backend_gimple/` in `c0b473824..master` and in
  `dc2381982..master` counts 0 — no n542 follow-on and
  no successor verdict.
- Remaining families therefore STAND as measured RED by
  a20n619/a20n620 on master-tree gb30 binaries, all in
  a20n542's compiled-output scope and none cleared by any
  commit above: BinOp-left-drop rc0 diffs (a20n619 corpus
  10/18, m1/m2/m4/m5/q1/t5/tc) and q4 tsolve rc139;
  refuse-multi-slot coro misfire (funcs/26 rc1,
  `coro_refuse_multi_slot_target_over_nontuple_generator`
  2679 diff lines, plus generator shapes); print-separator /
  `_slit` rc0 family (funcs/41 32 lines, funcs/43 87);
  subscriptable/unpack remainders.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned — justified
explicitly: with 0 n542 follow-ons beyond `dc2381982` and
every remaining family standing RED on the last measured
master-tree binary (a20n620, whose base `c0b473824` differs
from this master only in files outside the loci above —
the loci diffs are empty — and by doc/ledger commits
elsewhere), a sole gb30 build from this tree would only
re-measure a20n620's RED probes, not test any new fix.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n656-*`, run in this
worktree at `a71c5f4c8`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.1 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production
code touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence: unchanged from the a20n650
sequence above (itself from a20n643/a20n620) — (1) the
successor owner lane (a20n542) lands fixes on master for
the rc0 print-separator/`_slit` family, the rc1
coro-refuse misfire, BinOp-left-drop (`_eci` presence fix
committed, not `bindings.get`), q4 tsolve and the
subscriptable/unpack remainders (emit_loops `dc2381982`
already cleared); then (2) re-run the reference half
unchanged; (3) one sole gb30 fleet-form build, absolute
out dir, no nested memcap/sibling/CAS binary, no
`--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW.
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside this doc itself and historical
filename mentions in `the call-spread worklist doc (deleted, closed 2026-12-22)`
and `GIR_selfhost_worklist-part4.md:2968,3326` found this
round, and no `tools/suite.py` registration names this
doc). This doc must not be deleted on reference-path
results alone.

## Status — 2026-12-15 (a20n661: n542 ancestry-checked FIRST and walls stand on master `a91a55c35` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n661-gir-selfhost-worklist-part7-pa`, branch
`work/a20n661-gir-selfhost-worklist-part7-pa`, HEAD
`a91a55c35` (== master at round start and at the
pre-decision re-check immediately before the build
decision). Verdict: **partial** (ancestry + fresh
reference evidence; the gb30 binary clause was NOT taken
because the remaining walls stand — see the explicit skip
justification below). No production code changed.

Walls, ancestry-checked FIRST (`git merge-base
--is-ancestor`, read-only git only — sibling a20n542 tree
and processes never touched, not read as proof, not waited
on; checked at round start and again at the pre-decision
re-check, master unmoved at `a91a55c35` at both):

- emit_loops x13 CLEARED (standing from a20n620):
  `dc2381982` is an ancestor of master (via `abf8ed030`)
  and of HEAD; it is the sole `emit_loops.py` commit in
  `b44d5772e..master` (count 1), with 0 `emit_loops.py`
  commits in `dc2381982..master`, and a20n619/a20n620
  measured sole gb30 builds rc0 linked from master trees.
- Successor lane a20n542 (`work/a20n542-gir-selfhost-
  compiled-output-d`, owner of the compiled-output doc
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`) has NO
  follow-ons beyond `dc2381982`: `git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d`
  = 0 and its tip IS `dc2381982` exactly (0 unique commits
  vs master: `master..work/a20n542-...` = 0, at both
  master tips checked), and that compiled-output doc has
  0 commits in `dc2381982..master` and in
  `ca1272479..master`. The `_eci` presence fix is NOT
  on that tip or on master: at HEAD, at master and at the
  n542 tip `mojo/middle/comptime.py:2237` still reads
  `v = bindings.get(node.name)` (the uncommitted-in-
  sibling fix briefed in earlier rounds has produced no
  commit beyond `dc2381982`), and DBG53 instrumentation
  has 0 hits in `mojo/` at HEAD, at the n542 tip and at
  master. At HEAD, at master and at the n542 tip
  `mojo/backend_gimple/module_gen.py:8594-8595` still
  reads `_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:` — the briefed truthiness-site
  fix queued in the sibling tree after its build6 has
  likewise produced no commit beyond `dc2381982`. The
  relevant-file diff `c0b473824..master` (a20n620's base)
  over `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/` and
  `mojo/backend_gimple/emit_loops.py` is EMPTY (0 diff
  lines), and the same loci diff `dc2381982..master` is
  empty (0 lines); a diff grep for
  `_slit|_async_value_api|_eci|coro_refuse|refuse_multi`
  over `mojo/backend_gimple/emit_calls.py`,
  `emit_exprs.py` and `module_gen.py` in
  `c0b473824..master` and in `dc2381982..master` counts 0
  — no n542 follow-on and no successor verdict.
- Remaining families therefore STAND as measured RED by
  a20n619/a20n620 on master-tree gb30 binaries, all in
  a20n542's compiled-output scope and none cleared by any
  commit above: BinOp-left-drop rc0 diffs (a20n619 corpus
  10/18, m1/m2/m4/m5/q1/t5/tc) and q4 tsolve rc139;
  refuse-multi-slot coro misfire (funcs/26 rc1,
  `coro_refuse_multi_slot_target_over_nontuple_generator`
  2679 diff lines, plus generator shapes);
  print-separator / `_slit` rc0 family (funcs/41 32
  lines, funcs/43 87); subscriptable/unpack remainders
  (incl. the `module_gen.py:8594-8595` `_async_value_api`
  site above).
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (verified above).

Per the brief, no gb30 build was burned — justified
explicitly: with 0 n542 follow-ons beyond `dc2381982` and
every remaining family standing RED on the last measured
master-tree binary (a20n620, whose base `c0b473824` differs
from this master only in files outside the loci above —
the loci diffs are empty — and by doc/ledger commits
elsewhere), a sole gb30 build from this tree would only
re-measure a20n620's RED probes, not test any new fix.
No `--no-cache` used anywhere this round. No shape is
claimed `identical` on a binary from this base, and
ancestry alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n661-*`, run in this
worktree at `a91a55c35`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.1 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production
code touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence: unchanged from the a20n656
sequence above (itself from a20n650/a20n643/a20n620) — (1)
the successor owner lane (a20n542) lands fixes on master
for the rc0 print-separator/`_slit` family, the rc1
coro-refuse misfire, BinOp-left-drop (`_eci` presence fix
committed, not `bindings.get`), q4 tsolve and the
subscriptable/unpack remainders incl. the
`module_gen.py:8594-8595` `_async_value_api` site
(emit_loops `dc2381982` already cleared); then (2) re-run
the reference half unchanged; (3) one sole gb30 fleet-form
build, absolute out dir, no nested memcap/sibling/CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (4) probes per Acceptance, each `identical`
from that same binary — funcs/26+funcs/41 pair, funcs/43,
and the extended shapes; (5) only on all-`identical`:
`git rm` this doc in the same commit and ratchet to
zero-NEW.
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside this doc itself and historical
filename mentions in `the call-spread worklist doc (deleted, closed 2026-12-22)`
and `GIR_selfhost_worklist-part4.md:2968,3326` found this
round, and no `tools/suite.py` registration names this
doc). This doc must not be deleted on reference-path
results alone.

## Status — 2026-12-15 (a20n674: n542 ancestry-checked FIRST and walls stand on master `47871d587` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n674-gir-selfhost-worklist-part7-pa`, branch
`work/a20n674-gir-selfhost-worklist-part7-pa`, HEAD
`47871d587` (== master at round start and at the
pre-decision re-check immediately before the build
decision). Verdict: **partial** (ancestry + fresh
reference evidence; the gb30 binary clause was NOT taken
because the successor has not landed and the remaining
walls stand — see the explicit skip justification below).
No production code changed.

Walls, ancestry-checked FIRST (`git merge-base
--is-ancestor`, read-only git only — sibling a20n542 tree
and processes never touched, not read as proof, not waited
on; checked at round start and again at the pre-decision
re-check, master unmoved at `47871d587` at both):

- Successor lane a20n542 (`work/a20n542-gir-selfhost-
  compiled-output-d`) tip is exactly `1d3fba2a5`
  ("compiled-binary: erased-None decline tests at three
  loci (BinOp fold, refuse pass, tsolve mul_of)":
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/solve.py` only, +46/-8; verified identical
  on its build6 per the brief). It is NOT an ancestor of
  master (`git merge-base --is-ancestor 1d3fba2a5 master`
  fails at both checks), there are NO commits beyond it
  on that branch (`1d3fba2a5..work/a20n542-...` = 0, so
  no successor and no committed subscript `_aapi`
  truthiness fix from its build7 round), and it is the
  branch's sole unique commit vs master
  (`master..work/a20n542-...` = 1, master ahead by 399).
  The parent lands it only when n542's build7 round
  completes — not landed here, not claimed here.
- emit_loops x13 CLEARED (standing from a20n620):
  `dc2381982` is an ancestor of master (via `abf8ed030`)
  and of HEAD. Master's later `emit_loops.py` touches in
  `dc2381982..master` are `3a4250f47` (merge) and
  `b78cb6562` (proven-int is-None fold, an ancestor of
  master) — the unrelated fold discriminated in earlier
  rounds (0 loci hits), not a remaining-family fix.
- Remaining walls therefore STAND on master, in the exact
  pre-fix shapes (verified at HEAD == master above at
  both checks): `_eci` presence at
  `mojo/middle/comptime.py:2237` still
  `v = bindings.get(node.name)`; coro refuse at
  `mojo/middle/coro.py:1736,1744` still
  `if callee is not None:`; tsolve at
  `mojo/tsolve/solve.py:352,356` still
  `if rep is not None:`; subscriptable/unpack incl.
  `mojo/backend_gimple/module_gen.py:8594-8595` still
  `_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:`; print-separator/`_slit` rc0
  family (funcs/41, funcs/43 per a20n620) with 0 `_slit`
  hits in the `dc2381982..master` diff over
  `emit_calls.py`/`emit_exprs.py`/`module_gen.py`. The
  three erased-None loci fixed sibling-only by
  `1d3fba2a5` (BinOp fold q1/t5, refuse pass x104,
  tsolve q4) are absent from master by ancestry, so the
  a20n619/a20n620 RED families (BinOp-left-drop rc0
  corpus 10/18 + q4 rc139; coro refuse-multi-slot rc1
  funcs/26; print-sep/`_slit` rc0 funcs/41/43;
  subscriptable/unpack) stand unaddressed on master.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (standing from earlier rounds).
- `_fwg_children` fix LANDED, as briefed: locus1 `1bc63a1c6`
  is an ancestor of master (standing from earlier rounds).

Per the brief, no gb30 build was burned — justified
explicitly, re-checked immediately before the decision
(master unmoved, `1d3fba2a5` still not an ancestor, 0
successors beyond it): with the successor unlanded and
the subscript/print-separator loci uncleared, a sole
gb30 fleet-form build from this tree would only
re-measure a20n620's RED probes on an rc0-linked binary
lacking the unlanded fixes, and cannot yield the
Acceptance `identical` probes (funcs/26,41,42,43 +
extended shapes). No `--no-cache` used anywhere this
round. No shape is claimed `identical` on a binary from
this base, and ancestry alone is not a binary verdict
for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n674-*`, run in this
worktree at `47871d587`):
`test_gir_selfhost_worklist_part7_part1.py` 14/14 PASS,
exit 0, peak 0.4 GB; `test_gir_selfhost_worklist_part7_part1_part2.py`
structural checks PASS (defaults-dict build unpacks pairs
keyed by the plain name from `ggc._pdefs_for`, lookup by
`_as_str`; funcs/43 registered and matching CPython under
the reference), exit 1 only at the by-design unset
`SELFHOST_OUT` probe line, peak 0.3 GB; `tools/pydiff.py`
over funcs/26, funcs/41, funcs/42, funcs/43, params/30,
params/31: `6 programs: OK 6`, exit 0, peak 1.3 GB.
Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production
code touched; no stdlib/`test_gimple` delta owed.

Exact closing sequence: unchanged from the a20n661
sequence above, with step (1) sharpened by this round's
ancestry — (1) the successor `1d3fba2a5` or a successor
(incl. its build7 subscript `_aapi` truthiness fix) LANDS
on master AND the subscript/print-separator loci are
cleared there (emit_loops `dc2381982` already cleared);
then (2) re-run the reference half unchanged; (3) one
sole gb30 fleet-form build, absolute out dir, no nested
memcap/sibling/CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 --
python3 tools/selfhost_probe.py build <abs-out>`; (4)
probes per Acceptance, each `identical` from that same
binary — funcs/26+funcs/41 pair, funcs/43, and the
extended shapes; (5) only on all-`identical`: `git rm`
this doc in the same commit and ratchet to zero-NEW.
Disposition: doc STAYS, citers untouched (no live citation
of this doc's path outside this doc itself and historical
filename mentions in `the call-spread worklist doc (deleted, closed 2026-12-22)`
and `GIR_selfhost_worklist-part4.md:2968,3326` found this
round, and no `tools/suite.py` registration names this
doc). This doc must not be deleted on reference-path
results alone.

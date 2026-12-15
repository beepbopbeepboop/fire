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

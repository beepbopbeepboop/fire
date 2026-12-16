# SUITE: the dangling-doc walk still skips `.lean` sources — 23 citations dangle in `lib/`

**Area:** tools/dangling_doc_refs.py
**Filed:** 2026-12-15, while widening the walk from `.md`/`.py` to `.mojo`
for the sibling `.mojo` finding. The `.mojo` half is fixed there (the default
suffix set now covers `.md`, `.py` and `.mojo`); `.lean` was left out because
the owner decision named `.mojo` alone and the `.lean` corpus is larger.

## What was run

A scan of every tracked `.lean` file (25) with
`tools/dangling_doc_refs.py`'s `REF`, `candidates(suffixes=('.lean',))` and
`existing_docs()` resolution rules: 23 dangling `bugs/`-prefixed citations
across 6 files.

## What was seen

```
23 prefixed citations across 6 files
  lib/Extern.lean       1   FORMAL_known_limits
  lib/IEEE754.lean      2   FORMAL_native_decide_axiom
  lib/Peephole.lean     2   FORMAL_peephole_rules_without_proofs
  lib/ProofLib.lean     6   FORMAL_a_specification_layer_that_stops_at_a_finite_range,
                            FORMAL_arm64_smulh_has_no_model_arm, FORMAL_contract_ladder_reach,
                            FORMAL_wide_receiver_by_reference (also cited under bugs/formal/)
  lib/Refine.lean       4   FORMAL_wide_receiver_by_reference,
                            INTERFACE_REQUEST_4_to_3_contracts,
                            INTERFACE_REQUEST_4_to_formal_build
  lib/X86.lean          8   CODEGEN_x86_model_udivmod_disagrees_with_hardware,
                            FORMAL_x86_64_* family
```

All are comment/docstring prose pointing at docs that no longer exist
(`find()` resolves against `bugs/` and reports them dangling). `find()` now
scans `.md`, `.py` and `.mojo` in `SUFFIXES`; `.lean` is still outside it
because the widened set did not include `.lean`. The parked-path guard scans
`.lean` via `PARKED_GUARD_SUFFIXES`, so a stale parked-path citation there is
guarded, but an ordinary deleted-doc citation is not.

## What was expected

The same rule `CLAUDE.md` states for the ratchet — citations of deleted bug
docs are measured and cannot silently accumulate — should cover `.lean`
comment prose as well as `.mojo` and `.py` comment prose. A deleted doc leaves
23 citations in `lib/` with no job red.

## The exact next step

1. Decide whether to add `.lean` to `SUFFIXES` (one walk) or scan it in a
   separate pass. If added, first retarget the 23 citations in the six files
   listed above to prose naming the bug and its fix, as the `.mojo` fix did.
2. Run `python3 tools/dangling_doc_refs.py --write-baseline`; the `.lean`
   citers will otherwise be over their 0 ceilings on arrival.
3. Pin the widened behavior next to `test_dangling_doc_refs.MojoCitationsAreWalked`
   with a planted `.lean` citer (both prefixed and bare classes), then verify
   `test_dangling_doc_refs.py` and `--ratchet` in a quick run.

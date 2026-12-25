# Plan: Close all bugs/focus/*.md

## Principle
Each focus doc is an umbrella. Work one bounded locus at a time, land partial progress with a dated Status entry, commit, run compile_stdlib.py (610/0) + targeted pins, then move on. No time-boxing; partial progress counts.

## Current state (2026-12-24, linked_list Item 2 print/repr landed)
- linked_list: Item 2 steps 1+2 done (plain structs print/repr via write_to through a memory-backed writer word; repr() now renders via write_repr_to/write_to too). Item 2 step 3 (FormatStruct builder) open — planning guide added; 2026-12-24 probe (reverted) showed FormatStruct lowers through plain extern-call path (not imported-struct ctor), so intercept belongs in emit_calls plain-call arm + tracked-handle .params/.fields. Erased-Optional carrier requires full 6-step design (experiment reverted). Some[Hasher] feature-sized. Interpreter: Optional + LinkedList backed; repr(LinkedList(...)) now prints LinkedList(...).
- stdlib closure: bpayload 3 code changes landed (self-field, any-struct field, param field reads seeded from container kind). Remaining: free-function field reads of a parameter. Tokenlist proper dispatch open. mock/headerregistry/yield-delegate open.
- selfhost: externally blocked (ec65 cleared, _is_instance cleared, gb30 build running).
- formal: fnv1a (demand synthesis), library export (5 items), PEP 750 (Template/Interpolation types).
- GATE docs: gate recovery, meta-level.

## Priority order (tractability)
1. linked_list FormatStruct builder (step 3) — unlocked by steps 1+2; needs FormatStruct lowering.
2. linked_list erased-Optional carrier — 6-step design; implement as unit.
3. linked_list Some[Hasher] monomorphization — 4-step plan in doc.
4. linked_list interpreter safe-Pointer modeling.
5. stdlib closure tokenlist — proper dispatch on boxed param.
6. stdlib closure mock/headerregistry/yield-delegate.
7. formal fnv1a — demand synthesis for unbound SIMD.
8. formal library export remainders (5 items).
9. formal PEP 750 t-strings proof model.
10. selfhost — wait for gb30 build + gate owner.
11. GATE docs — owner runs gate.

## Per-locus workflow
1. Read the doc's Status + Remaining.
2. Implement one bounded step.
3. Run compile_stdlib.py (must stay 610/0) + targeted pins.
4. Run build_stdlib_dylib.py (rc0, 0 skipped).
5. Commit with dated Status entry in the doc.
6. Move to next locus.

## Verification
- compile_stdlib.py: 610 PASSED, 0 FAILED, 0 unexpected.
- build_stdlib_dylib.py: rc0, 254 modules, 0 skipped.
- Targeted pins for touched code.
- No full gate (owner's call).

## Blocked items (need user/owner)
- selfhost: gb30 build (running) + gate-bootstrap-stage2-dumps clearance.
- GATE docs: owner runs gate.
- erased-Optional carrier: 6-step unit (large; may need dedicated session).
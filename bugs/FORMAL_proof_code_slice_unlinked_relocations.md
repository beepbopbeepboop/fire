# FORMAL: the proof's code slice carries UNLINKED relocations, so every address-comparison theorem is false

Status (2026-12-09, filed from `bug:FORMAL_call_proof_gen_reds_behind_the_same_image_fix`
triage): measured on master with `lib/ProofLib.olean` built; not fixed, not attempted.
Three test entries in `test_formal_call_proof_gen.py` are red on this one cause:

- `TestStringValueInTheModel::test_the_generated_proofs_typecheck_on_both_machines`
  (subtests `printf_literal`/arm64, `return_literal`/arm64, `return_literal`/x86_64)
- `TestExternCallTheRunDoesNotReach::test_lean_accepts_both_probes_with_no_sorries`
  (probe `print1`/arm64)

Status (2026-12-09, round 2): a second manifestation is measured and it has the
same root. The overflow trap's unlinked `BL` (target = its own address) makes
the arm64 walk's `go_exit_step` hypothesis `tgt ≠ b_pc` false, which is what
`FORMAL_twoparams_frame_bound_omega.md`'s `omega` failure is. It also hits the
one-parameter `return n + 1` proof (`line 3909`). The plan that makes the
slice's relocations agree with the link is in
`bugs/FORMAL_call_proof_gen_reds_behind_the_same_image_fix.md`'s Status
(Option A). Not yet implemented.

## What was run

```
python3 -m pytest -q test_formal_call_proof_gen.py   (with lib/ProofLib.olean present)
```

plus direct `lean` runs on the regenerated proofs (`.tmp/eval_print1.py`: the proof
file with `#eval` appends; `check_proof_cached` for the verdicts).

## What was seen

The generated proof's `*_code` slice carries the PRE-LINK bytes: relocations the
emitter leaves for the linker are still zero there. Measured on `print1`
(`def print1(n): printf("hi"); return n`):

- `arm64_read_insn print1_code 4294969212` = `0x94000000` — the `BL` to `printf`
  with offset 0 (unlinked; `_unfollowable_calls` already classifies this form as
  `opaque`, and `_same_image_call_plan` now reads the same rule).
- `print1_pre_arg_0` (emitted by `_gen_extern_test`, `formal/arm64_proof_gen.py`
  ~line 15544) states
  `run_x0 {(Arm64State.init 10 4294969108) with x30 := …} print1_code 4294969212 200000
   = UInt64.ofNat 4294970079`,
  and Lean's `native_decide` rejects it: **is false**. The model's run actually
  returns `4294967296` (= `0x100000000`, the image base).
- The two sides of the equation come from different worlds:
  - the RHS `4294970079` (= `0x100000ADF`) is the generator's model term for the
    string literal — the address `info["str_addrs"]` publishes for `"hi"`;
  - the LHS run executes the slice's `ADRP`/`ADD` that load that address, and
    with the relocations unresolved they compute `pc & ~0xfff` + 0 = `0x100000000`.
- `printf_literal` (`printf("hi\n")` then `return 5`) fails the same way: same
  constant `4294970079`, same call site, `printf_literal-arm64_proof.lean:121`.
- `return_literal` (`return "small"`) fails on BOTH backends — arm64 at lines
  101/106/111/116/121/1648, x86_64 at 171/181/191/… — the end-to-end theorem
  compares the machine's result register against `mojo`, which is the interned
  address, and the machine computes the unresolved form.

So the class `TestStringValueInTheModel`'s fix (publish `str_addrs`, make the
model's literal term THAT address) closed the fabrication (`0`) but the machine
half still executes unresolved bytes: the two sides disagree by the relocation.

## What was expected

Either the theorem is true (the slice's bytes compute the published address), or
the generator does not emit an address-comparison theorem for a slice whose
relocations are unresolved — the `NO ARGUMENT THEOREM` note path in
`_gen_extern_test` (~line 15525) is the existing precedent for "the model cannot
state this argument's value, so no theorem is emitted".

## Exact next step

Decide where the proof's code bytes come from and make the two halves agree:

1. Find what `generate_arm64_proof` / the x86 twin receive as `code` (the
   `compile_formal` pipeline in `formal/build.py` passes the pre-link object
   bytes; the linked image is written separately). Option A: feed the proof
   generator the relocation-APPLIED bytes (the same bytes the linker consumed),
   so the model's run computes the real addresses. Before doing that, check the
   walk's decode of an extern `BL` whose target is now a runtime address OUTSIDE
   the slice — the `hnone`/trap-stop machinery (`_gen_universal_e2e_cfg`'s `bl`
   arm, `_trap_terminating`) already handles "target decodes to no word", but it
   has not been exercised on resolved extern targets.
2. Option B (smaller): keep the pre-link slice, and suppress every theorem that
   compares a machine-computed address against a published layout address when
   the slice's `ADRP`/`ADD`/`BL` for that address are unresolved — the
   `NO ARGUMENT THEOREM` note for `pre_arg`, and the same announcement shape for
   `return_literal`'s end-to-end theorem. This keeps the theorems honest but
   leaves the string programs unproved, which is what `test_formal.py`'s corpus
   markers would need to say.
3. Whichever lands: re-measure `return_literal` on BOTH backends and `print1` /
   `printf_literal` through `check_proof_cached`, and check whether corpus
   proofs that compare addresses (`formal/examples` stems in
   `test_formal.py::EXPECTED_FAILURES`) change verdict — the same defect is
   plausibly why some of them do not typecheck.

Do not pin these as `expect=` without a reason per test (the triage doc's rule).
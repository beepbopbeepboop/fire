# FORMAL PEP 750 x86_64: machine-side tie for the Template constructors (X86State contract + post-extern chain)

Part 2 of bugs/hard/FORMAL_PEP750_tstring_proof_model.md (see its SPLIT line).
Independent of part 1 for the text check; the Lean check of the chain needs
the constructor contracts, which this part adds itself.

## Goal

The x86_64 proof generator emits the Template model terms (`<fn>_template_*`)
but NOT the machine-side tie. `formal/x86_64_proof_gen.py` (~L915-926) says so
in a NOTE: "the machine-side tie ... is arm64-only until an X86State contract
exists". The arm64 side has `_gen_template_post_extern_chains`
(`formal/arm64_proof_gen.py` ~L15836), which concludes
`TemplateAt s_ret.mem s_ret.x0.toNat (<fn>_template_<k> ...)` from the
`TemplateNewReturns` / `InterpolationNewReturns` contracts in `lib/Extern.lean`
(~L436+), which are stated over `Arm64State`.

Give x86_64 the same tie: X86State constructor contracts, and an x86 chain
that concludes the same `TemplateAt` fact over the X86 return register.

## Acceptance

- `lib/X86.lean` (the X86State definitions, `x86_get_reg` at L81) plus the
  shared predicates in `lib/Extern.lean` give x86 constructor contracts:
  `CtorReturnX86`, `InterpolationNewReturnsX86`, `TemplateNewReturnsX86`, whose
  argument registers are the System V ones (`rdi, rsi, rdx, rcx` for
  `mojo_interpolation_new`, `rdi, rsi, rdx` for `mojo_template_new`) and whose
  result is `TemplateAt s'.mem (x86_get_reg s' 0).toNat (...)` (rax).
- NO second copy of the Arm64 contract text. Where the Arm64 and X86 contracts
  share the memory facts, factor them once over a register-reading accessor (a
  parameter `reg : σ → Nat → UInt64`, or the `ExternReturn`-style structure
  already used for Arm64) and instantiate it for both states. The Arm64 contract
  names must keep working; if you generalise them, update their call sites in the
  same commit.
- `formal/x86_64_proof_gen.py` emits a `<fn>_post_extern_template_<k>` theorem per
  `mojo_template_new` site, the same way `_gen_template_post_extern_chains` does
  for arm64, sharing the site-gating logic (count equality, segment purity,
  intern table) rather than re-implementing it. Where the arm64 function
  already takes an architecture-neutral form, call it; do not paste it.
- The "machine-side tie is arm64-only" NOTE in `formal/x86_64_proof_gen.py`
  is removed for the field-less shape, because the tie now exists there.

## Done when

Test: `test_formal_call_proof_gen.py::TestX86TemplateTie::test_x86_field_less_template_is_tied_and_lean_checked`
(a NEW class in that file). It generates the x86_64 proof for

    def main(n) -> Int:
        t = t"abc"
        return 0

through the existing `_generate(tmp, src, name, arch="x86_64")` helper, and asserts:
- the text contains `theorem main_post_extern_template_0` and `TemplateNewReturnsX86`
  (or the name the shared contract chose), and does NOT contain the "machine-side
  tie is arm64-only" NOTE;
- `_check_proof(p)` returns ok with 0 sorries (skip only if the Lean library is
  not built, as layer 4 of `test_a_tstring_value_proof_states_the_built_template`
  does).

Run it with:

    python3 tools/memslot.py --gb 12 --label x86-tstring-tie -- python3 -m pytest test_formal_call_proof_gen.py -k test_x86_field_less_template_is_tied_and_lean_checked -q

(12 GB, not 8: the `prooflib` build peaked at 9.6 GB in the fifth round.)

## Notes

- The with-field shape's FULL x86 file is not part of this Done-when. The arm64
  full file for that shape is blocked by
  `bugs/FORMAL_arm64_universal_theorem_cannot_discharge_two_out_of_image_calls.md`,
  and the x86 one inherits that limit. Only the field-less shape is required here.
- The x86 file's two existing trust-boundary sorries (fifth-round measurement,
  with-field x86_64) are a different question. Do not change them to make this
  test pass; the Done-when is the field-less shape only.
- Do not claim `TemplateAt` equality for x86 beyond what part 1 pins, which
  is why part 1 comes first when the x86 chain needs full field equality.

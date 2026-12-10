# FORMAL PEP 750 x86_64: the WITH-FIELD machine-side Template tie — per-call steps between the interpolation constructors over X86State

Part 5 of bugs/hard/FORMAL_PEP750_tstring_proof_model.md (see its SPLIT line).
This is the "with-field x86 tie" that doc's SPLIT line names as still remaining:
part 2 (landed, commit 3c6440635) gave x86_64 the tie for the FIELD-LESS shape
only. The arm64 twin already states the with-field chain end to end, and its
FULL file Lean-checks with 0 sorries (layer 6 of
`test_a_tstring_value_proof_states_the_built_template` in
test_formal_call_proof_gen.py).

## Goal

`formal/x86_64_proof_gen.py::_gen_template_post_extern_chains_x86` (L789)
renders the field-less shape only: a site with interpolation calls gets a NOTE
(L808-815, "this backend does not yet state the steps between their calls over
`X86State`"). Everything the with-field chain needs already exists; what is
missing is the RENDERER:

- `CtorReturnX86`, `InterpolationNewReturnsX86`, `TemplateNewReturnsX86` and
  the `template_new_returns_x86` consequence: lib/X86.lean L3856-3888, over the
  System V `x86CallView` (rdi/rsi/rdx/rcx in, rax out, L3845). No lib changes
  are expected.
- `x86_exec_go_exit` and its step/at/stuck lemmas: lib/X86.lean L3560-3605 —
  the stepping relation the chain's between-call hypotheses cite, the twin of
  arm64's `arm64_exec_go_exit`.
- The image-code def the chain steps through: `<fn>_code`, which the x86
  generator already emits (`_code_function`, x86_64_proof_gen.py L97; absolute
  addresses, `getD` past the image).
- The site mapping and its gates: `arm64_proof_gen._template_chain_sites`
  (L17890), architecture-neutral, already called by the x86 renderer. Its
  `sites` dicts carry `{k, site, info, interps, seg, addrs}` — everything the
  renderer consumes (interpolation terms, the intern-table addresses of each
  expression/spec, the segment's call addresses, the template site's address).
- The arm64 renderer to mirror: `_template_chain_text`
  (formal/arm64_proof_gen.py L17977) — hypothesis chain, binder shape,
  `exact h_T.res` conclusion.

State the x86 chain in the same shape, over `X86State`: for a site with `m`
interpolations, binders for every state (`s_i<r>` = each interp call's return
state, `s_p<r>` = the stepped state at interp r's next call for r >= 1, `s_mid`
= the state at the template site's call, `s_ret` = the template call's return
state, plus the parameter and `strs_addr`/`interps_addr` binders the field-less
chain already uses); per interp r an
`h_i<r> : InterpolationNewReturnsX86 <state> s_i<r> <value term> <expr addr>
<spec addr> (mojo_interpolation_new ...)`; per r a stepping hypothesis
`hstep<r> : x86_exec_go_exit s_i<r> <name>_code <next call address> <fuel> =
some <next state>` (next = `s_p<r+1>`, or `s_mid` for the last interp); then
`h_T : TemplateNewReturnsX86`, concluding
`TemplateAt s_ret.mem s_ret.rax.toNat (<name>_template_<k> ...) := by exact
h_T.res`.

States are THEOREM BINDERS, not pinned pre-defs: x86 emits no `<name>_pre_<i>`
definitions (the field-less chain's own docstring, x86_64_proof_gen.py
L828-832, says so — that is why the field-less tie takes `s_entry`/`s_ret` as
binders and "says exactly what the contract says and nothing about the call
that reached it"). The `hstep` hypotheses are what tie consecutive states
through the image code; the first call's entry state stays a binder. That is
the honest shape the field-less tie already set, extended — do NOT add
`<fn>_pre_<i>` emission machinery for this part.

Call addresses come from the shared extern scan (`AP._program_extern_calls`,
arm64_proof_gen.py L17592 — the x86 generator already calls it at
x86_64_proof_gen.py L931; its addresses are absolute on both backends). Do NOT
reuse arm64's 4-byte-`BL` layout arithmetic (`retpc = bl + 4`, `_tgt_of`):
x86 instructions are variable-length, and the return shape is what
`CtorReturnX86` itself states (`x86_ret_post`), so the x86 chain computes no
return address at all. Fuel in the `hstep` hypotheses is a stated given, not a
computation — arm64 states 200000, x86's own `x86_exec_exit` uses 100000;
either is fine, state one.

## Acceptance

- `_gen_template_post_extern_chains_x86` emits a chain theorem for every gated
  with-field site; the per-site NO-chain NOTE (L808-815) is gone for them. The
  gating (`_template_chain_sites`: count equality, segment purity, intern
  table) stays shared — no re-implementation, no second copy of the site logic.
- The generated x86_64 file for the Done-when source
  (`def main(n) -> Int:` / `t = t"n={n}"` / `return 0`) contains
  `theorem main_post_extern_template_0` citing `InterpolationNewReturnsX86`,
  `x86_exec_go_exit` and `TemplateNewReturnsX86`, concluding
  `TemplateAt ... s_ret.rax.toNat (main_template_0 n)`; the theorem's own text
  carries no `sorry` (the conclusion is `exact h_T.res`, as on arm64).
- The "machine-side tie ... NOT stated" NOTE (x86_64_proof_gen.py L1006-1015,
  gated on `_tie_emitted`) stops being emitted for this file, because the tie
  now exists.
- Layer 3 of `test_a_tstring_value_proof_states_the_built_template`
  (test_formal_call_proof_gen.py ~L690-699) currently asserts the tie's ABSENCE
  (`assertIn("machine-side tie", text)`); it is updated in the same commit to
  pin the tie's PRESENCE. A test that asserted absence and is left behind would
  be red against its own fix.
- Lean accepts the with-field x86 file with exactly the two documented
  trust-boundary sorries every x86-64 file carries (`main_compile_correct`,
  `main_compiles_correctly`) — the same count `TestX86TemplateTie`'s field-less
  test asserts (L4900-4906). Do not change those two to make this pass; they
  are the backend's boundary, not this chain's.

## Done when

Test: `test_formal_call_proof_gen.py::TestX86TemplateTie::test_x86_with_field_template_is_tied_and_lean_checked`
(a NEW test in the existing class, mirroring
`test_x86_field_less_template_is_tied_and_lean_checked` at L4877). It generates
the x86_64 proof for

    def main(n) -> Int:
        t = t"n={n}"
        return 0

through the existing `_generate(tmp, src, name, arch="x86_64")` helper, and
asserts:
- the text contains `theorem main_post_extern_template_0`,
  `InterpolationNewReturnsX86`, `x86_exec_go_exit`, `TemplateNewReturnsX86`
  and `import Extern`, and does NOT contain "is NOT stated for this image";
- `_check_proof(p)` returns ok with exactly 2 sorries (skip only if the Lean
  library is not built, exactly as the field-less sibling test does).

And the six-layer
`test_a_tstring_value_proof_states_the_built_template` still passes with its
layer 3 updated per Acceptance above.

Run it with:

    python3 tools/memslot.py --gb 12 --label x86-tstring-withfield-tie -- python3 -m pytest test_formal_call_proof_gen.py -k "TestX86TemplateTie or test_a_tstring_value_proof_states_the_built_template" -q

(12 GB, not 8: the `prooflib` library build peaked at 9.6 GB in the parent
doc's fifth round. Lean verdicts are content-cached by `formal/lean.py`, so a
repeat run of the same generated file is cheap.)

## Notes

- The arm64 chain, `lib/Extern.lean` and `lib/ProofLib.lean` are not touched by
  this part; it is the x86 renderer, the two test edits and nothing else. If a
  missing lemma blocks the chain's `exact h_T.res`, adding it to lib/X86.lean is
  in scope, but the contract names must not be renamed (the field-less tie and
  its test cite them).
- A site that fails a gate keeps its NOTE — the gates are the honesty mechanism
  ("skipped, never mapped by guesswork"); only gated-PASSING with-field sites
  get chains.
- Proof-level member reads (a proof stating `t.strings[0]`) are NOT this part:
  the model still refuses a READ of a Template binding, and doing that needs a
  heap-read model domain (the parent doc's unparted remainder). The chain
  concludes `TemplateAt` over the returned word, which is the shape the
  field-less tie already proved acceptable.
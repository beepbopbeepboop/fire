# FORMAL: the universal theorem cannot discharge TWO out-of-image calls — one halt address

Filed 2026-12-09 while landing the PEP 750 t-string proof model
(`bugs/FORMAL_PEP750_tstring_proof_model.md`). That bug's Done-when program
(`def main(n) -> Int: t = t"n={n}"; return 0`) makes TWO out-of-image calls
(`mojo_interpolation_new` then `mojo_template_new`), so it cannot get an
arm64 proof on this tree — and the blocker is not t-string-specific: it is
the framework's one-halt-address limit, measured on master with two
`print`s.

## What was run, what was seen

Measured on a pristine `git archive master` copy (2026-12-09), through
`formal.build.compile_formal(..., prove=True, check=False, arch="arm64")`:

* `def main(n) -> Int: print("hi"); print("bye"); return 0` — REFUSED:

      universal theorem: 2 calls this walk cannot follow
      (0x... -> 0x... (opaque), 0x... -> 0x... (opaque)), every one of them
      OUT OF THE IMAGE, and ONE halt address cannot discharge them.  The run
      reaches 0x... only on the paths that pass it, so a second call has
      paths of its own -- the honest statement would be a disjunction over
      the call addresses, which is one exit address more than this framework
      has.

* The same refusal for the t-string Done-when source (two constructor
  calls), measured on the t-string branch where the model side is complete.

* ONE out-of-image call IS discharged: `fn main(): print(42)` generates a
  proof on master, and a field-less t-string (`t = t"abc"`, one
  `mojo_template_new` call) generates a full proof on the t-string branch —
  0 sorries, Lean-checked. The limit is exactly the second call.

(Note: `print("hi")` — a STRING argument — is refused for a separate,
pre-existing reason on master too; this doc is about the call COUNT, and
the integer-argument program above is the control that shows the count is
what matters.)

## Where the refusal lives

`formal/arm64_proof_gen.py::generate_arm64_proof` — the `n_opaque > 1`
check whose text is quoted above. It is fed by `_program_extern_calls(info)`
→ `_unfollowable_calls`, which classifies a `BL` out of the walked range as
`opaque` — including the unlinked `BL #0` placeholder form the proof
generator's `code` carries (target reads as the `BL`'s own address; master's
`2d4d7aed6` made that form opaque rather than a same-image self-call).

## Why it is a framework gap, not a one-line fix

The universal theorem halts at ONE exit address, and the walk reaches it
only on paths that pass it. For the second out-of-image call the model
cannot execute the first call (the `BL` lands past the code slice, where
`arm64_step` answers `none`), so the run as the MODEL knows it never reaches
the second call — and the machine as it IS reaches both. The honest
statement is the disjunction the refusal names ("the run halts at call 1,
or — given call 1 returned — reaches call 2"), which needs one exit address
per call and a walk that closes each path at its own. Lifting the refusal
without that work was considered and rejected here: the walk's `else` arm
for a second opaque `BL` lands on the `trap-stop-hnone` NAMED LEAF
(`first | done | sorry`), i.e. the file would typecheck carrying a sorry in
exactly the block that needs the disjunction — a hole shaped like a proof,
which is what this codebase's refusal taxonomy exists to prevent.

## Expected

A program with N out-of-image calls on the entry's range gets an arm64
proof whose universal theorem states the honest terminal structure for all
N (reachability of the first, with the disjunction or per-call terminals
for the rest), and the t-string Done-when's arm64 half closes:
`def main(n) -> Int: t = t"n={n}"; return 0` generates a full proof whose
chain theorem (`<fn>_post_extern_template_0`, landed 2026-12-09) is cited
inside it.

## Next step

1. Decide the statement shape: one exit address per out-of-image call, with
   the universal theorem's conclusion a disjunction over the call addresses
   (`match` arms, one per terminal), OR per-call reachability theorems
   (the walk closes each path at the call that ends it, as the trap stop
   already does for `svc` tails). The trap-stop machinery
   (`elif ret in _trap:` in `_gen_universal_e2e_cfg`'s `bl` arm) is the
   existing precedent for closing a path at a terminal — the second call's
   path is the same shape one call deeper.
2. The walk's `bl` arm needs the second terminal's `hnone` fact stated over
   the concrete state (the named leaf's `sorry` is where it goes today).
3. Replace the `n_opaque > 1` refusal with the new statement; keep it for
   any shape the walk still cannot close (the refusal taxonomy: a named
   refusal beats a sorry-shaped proof).
4. Then close the t-string Done-when's arm64 half: the chain theorem is
   already emitted for the with-field shape (verified through Lean over
   stub pre-states in
   `test_formal_call_proof_gen.py::TestGeneratorSource::test_a_tstring_value_proof_states_the_built_template`,
   layer 5); what remains is the full file generating and Lean-checking.

## Done when

`test_formal_call_proof_gen.py::TestCallProofs.test_two_straight_line_calls_are_proved_
and_the_boundary_names_both` passes on

    def main(n) -> Int:
        print(1)
        print(2)
        return 0

— exactly one `main_reaches_call_at_<first>` theorem, the boundary note names
both call sites, and both `BL`s are proved as machine steps — and the t-string
Done-when's arm64 half,
`TestGeneratorSource.test_a_tstring_value_proof_states_the_built_template`
layer 6, generates the WITH-FIELD full file with `main_post_extern_template_0`
and Lean-checks it with no sorry.

## Status 2026-12-09 — fixed at the claim, not at the count

The refusal was wrong about what the theorem claims. `<fn>_reaches_call_at_<p>`
claims reachability of the FIRST out-of-image call, and the model has no bytes
for the callee, so no execution it follows reaches a later one: one halt
address serves any number of later calls. Each of those is still
machine-checked as its own `BL` step (`extern_*_step_*`), and every post-call
fact is stated conditionally on the callee returning
(`_post_extern_given_callee_returns`, the t-string chain). The `n_opaque > 1`
refusal is gone; the CONDITIONAL refusal (`_reached_without_a_condition`) is
unchanged and is now the only refusal a multi-call program can hit.

Measured with the fix: `print(1); print(2)` generates a proof with no sorry
(`main_reaches_call_at_0x…`, the boundary note names both sites); the
with-field t-string full file generates, carries
`main_post_extern_template_0`, and has no sorry in the text. Lean checking the
generated files needs the `lib/ProofLib.olean` build, which peaks **9.6 GB** —
over this worker's 8 GB ceiling — so the typecheck is the integrator's
(`make prooflib` + `test_formal_call_proof_gen.py::TestLean` and the t-string
test's layer 6).

The remaining shape is a first call on only ONE path, which needs a
disjunction over the paths; that is still refused by name and is not this
doc's count. A call after an `if`/`else` MERGE that is reached on every input
is a separate FALSE refusal, filed as
`bugs/FORMAL_conditional_call_after_a_merge_is_falsely_refused.md`.

## Interim state (what landed 2026-12-09 around this gap)

The t-string proof model itself is landed: the `Template`/`Interpolation`
constructor contracts (`lib/Extern.lean`: `TemplateAt`,
`InterpolationAt`, `TemplateNewReturns`, `InterpolationNewReturns`, the
agreement lemmas — no `sorry`), the model-side `Template` terms for dead
t-string bindings (`<fn>_template_*`), and the per-program chain theorems
(`<fn>_post_extern_template_*`). The field-less shape generates a full
arm64 proof (0 sorries, Lean-checked); the with-field shape's chain is
Lean-checked in the test's mini file; the x86_64 with-field shape generates
a full proof. Only the arm64 with-field FULL file is blocked by this doc's
limit.
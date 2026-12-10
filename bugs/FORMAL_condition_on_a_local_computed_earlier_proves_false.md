# FORMAL: a condition on a local COMPUTED IN AN EARLIER BLOCK generates a false `hcond`

Filed 2026-12-10 while landing the range facts for the reachable-call-after-a-merge
refusal (that refusal's doc was deleted with its own fix). The generator no longer
REFUSES those programs; the
proof it emits for the `WIDENING` row `a local in a condition` does not
typecheck, and the reason is not the overflow guard — it is how the branch's
source-condition fact is stated.

## What was run, what was seen

No Lean-checking test covers this shape, so it was measured by hand. The
smallest case with no call in it at all (so no `halt_only` involvement):

    def f(n) -> Int:
        a = (n & 0xFFFF)
        b = (a + 3) & 0xFFFF
        if b > 100:
            c = 1
        else:
            c = 2
        return c

`formal.build.compile_formal(..., prove=True, check=False, arch="arm64")`
writes a proof. Checking it (`formal.lean.check_proof_cached`) reports, on the
branch's `hcond`:

    error: The prover found a potentially spurious counterexample:
    - It abstracted the following unsupported expressions as opaque variables:
      [arm64_matches_condition 6 nzcv✝¹, arm64_matches_condition 2 nzcv✝²]

and, inserting `trace_state` before the closing `bv_decide`, the goal is

    ⊢ (s_2.x0 &&& 65535 + 0) + 0 + 0 ^^^ 9223372036854775808 ≤ …

`s_2.x0` is the value `a + 3` that block 2 computed; the right-hand side of the
`hcond` statement is the source expression in `n`. Nothing relates the two, so
the equivalence is false for some `s_2.x0` and Lean says so.

`WIDENING`'s `a local in a condition` row generates but fails the same check.
`test_formal_proof_fuzz.py::check_widening` uses `check=False` by design, so a
campaign cannot see this: it measures that the generator reached the proof
layer, not that the file typechecks.

## Where the false statement is made

Two places emitted, or can emit, the same gap:

1. `_gen_block_cond_fact` (the generic per-block fact the walk cites). Its
   statement renders the source condition in terms of the PARAMETERS (`n`), and
   binds only the source variables' registers (`hx_n : st.x19 = n`). When the
   branch's operand is a value an EARLIER block computed and left in a register
   (`s_2.x0`), the fact asserts that register equals the rendered expression,
   which the block's entry state does not say. **This half is now refused** by a
   backward slice (`_block_cond_inputs`): starting from the branch's tested
   register or flags, it walks the block's run in reverse and collects what is
   still needed from the entry state, resolving `STP`/`LDP` pairs and register
   moves, and the fact is emitted only when that is a subset of the `hx_*`
   registers. A register the block merely spills and reloads around its own
   computation is not an input, so the cut no longer loses the `hx`-clean facts
   the narrow-parameter tests pin (`sgt8`), which a coarser "any carried read"
   version did.
2. The per-path closer in `emit_block`'s `cbz` arm, `elif _hpriors:`. It unfolds
   only the CURRENT block (`def_names`) and the `hprior_{pb}_{v}` facts, which
   carry a source VARIABLE across a block (`(s_p).x19 = n`). It does not unfold
   the earlier blocks' `hsid`/`qS`/`qT` chains, so the carried register keeps
   its abstract value. The `_cset_bi != bi` sibling branch DOES unfold the chain
   (`_cs_defs`), but it is cut to the CSET shape and uses the initial state for
   spill resolution.

## Next step

Make the per-path closer carry the carried register's VALUE, one of:

1. **Unfold the path block by block.** In the `elif _hpriors:` branch emit, for
   each prior block from the branch's state backwards: `rw [hsid_k]` then
   `simp only [<that block's qS/qT defs>, arm64_reg, arm64_set_reg]`, then the
   spill `rw`s for that block. Sequential rewriting keeps the term small at each
   step; a SINGLE `simp only` over every prior def was tried (`_cs_defs` + `_init`
   for the spill state) and the kernel reported "excessive memory consumption"
   before `bv_decide` ran.
2. **Use the block state summaries.** `_gen_block_state_summaries` already emits
   `{name}_b{k}_sum_x{r} : arm64_reg r (<block exit>) = <last writer expr>`,
   generic in the entry state, and is deliberately not wired to the walk yet
   (the nested-walk frame-carry work: inline frame-step simps that should be
   named per block). A `hval_{pb}_{r} : (s_{pb}).x{r} = <expr>` obtained by
   `rw [hsid_{pb}]` and the summary, composed backwards to the parameters, is
   the same fact with a bounded term. This is the "wire the summaries" step
   that work asks for and is the recommended route.

Then the closer's `hcond` becomes true for the shape above and `bv_decide`
closes it with no abstracted atoms.

## Tests that prove it

- A new row in `test_formal_call_proof_gen.py` next to
  `TestAReachableCallBehindAnOverflowGuard`: the `f` program above, generated
  and then checked by `_check_proof` (skip loudly without Lean/`ProofLib.olean`,
  like every Lean assertion in that file). It must have `n_sorries == 0` and
  `ok`.
- `test_formal_proof_fuzz.py::check_widening`'s `a local in a condition` row
  still generates (it does today); after this fix its file must also typecheck,
  which `check_widening` cannot assert — the Lean check belongs in the test
  above.

## Status (2026-12-10)

Landed in the announcing commit: (a) the range-fact dead-edge work that lets the
`WIDENING` row be generated at all -- both of that row's arms end in the
compiler's overflow guard, one `B.VS` and one `CBNZ` on the `SMULH`/`MUL`/`ASR`/
`EOR` test; the second needed the new library fact
`smulh64_overflow_check_eq_zero_of_band` (`lib/ProofLib.lean`), because `LEAN`'s
bit-blaster cannot see through `smulh64`'s `Nat` division; and (b) the
`_block_cond_inputs` slice in (1) above. Measured after: the `WIDENING` row's
generated proof has exactly ONE error left, at the branch's `hcond` (7741 in
that file), and both overflow-guard `hguard`s typecheck.

NOT landed: the per-path closer's carried-value flow (2), so a generated proof
for this shape still fails Lean at the branch's `hcond`. The refusal this was
split from is fixed and its own doc is deleted with it: its Done-when test
(`check_widening` FAIL=0 plus the merge regression) passes.

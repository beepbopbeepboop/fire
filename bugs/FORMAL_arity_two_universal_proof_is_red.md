# FORMAL: an arity-2 universal proof is red (the condition fact binds `n1` to nothing)

Filed 2026-12-10 while landing the dead-overflow-guard range facts. The
`WIDENING` campaign only ever checks that a program reaches the proof LAYER
(`check_widening(..., check=False)`), so an arity-2 program can be "proof" there
while Lean rejects the file. Two defects were measured, both pre-existing on
`master` at `806da7ed0`.

## What was run, what was seen

    def main(n, m) -> Int:
        if m > 100:
            c = 1
        else:
            c = 2
        print(c)
        return 0

`formal.build.compile_formal(..., prove=True, check=False, arch="arm64")`
writes a proof; `formal.lean.check_proof_cached` on it reports

    error: The prover found a counterexample, consider the following assignment:
    ...
    n1 = ...

at `main_b2_cond`'s `bv_decide` (measured on `806da7ed0`, the file that also
carries the pre-fix generator). The theorem is

    theorem main_b2_cond (st : Arm64State) (hpc : st.pc = 4294969204) :
        (arm64_matches_condition 13 (({ main_b2_qT6 st with pc := … })).nzcv
          = true) ↔ ¬(((n1 ^^^ 0x8000000000000000) > (100 ^^^ …))) := by

and it has NO binder for `n1`: `_entry_arg_names` names the second entry
argument `n1` (the theorem's own binder), while `_gen_block_cond_fact` builds its
`vars_` list by matching the RENDERED source text (`n1 > 100`) against
`var_register_map`'s keys, which are the SOURCE parameter names (`n`, `m`). At
arity one the two names coincide (`n`), which is why every program in
`formal/examples` missed this. So the fact is stated over a free `n1` and is
false; the walk cites it, so the file does not typecheck.

After the `_block_cond_inputs` slice landed (same commit series), the fact is no
longer emitted for this shape and the proof fails later instead:

    error: (kernel) excessive memory consumption detected

at the `main_reaches_call_at_…` STATEMENT. That statement is byte-identical to
`806da7ed0`'s (diffed), so it is a second, independent defect: an arity-2
universal theorem is stated over `arm64_exec_go_exit` directly (not through
`runProg`), and the kernel cannot elaborate that record update for this image.

## Expected

An arity-2 program gets a file Lean accepts: the per-block condition fact binds
the entry argument it talks about, and the universal statement elaborates.

## Next step

1. **Bind the entry argument by its theorem name.** `_gen_block_cond_fact` must
   map each PARAMETER to the name `_entry_arg_names(arity)` gives it and use that
   as the `hx_` binder (`n`, `n1`, …), not the source identifier. It needs the
   parameter ORDER: pass `fn`/the parameter list in (the caller
   `_gen_universal_e2e_cfg` has `fn`), and build `vars_` as
   `[(entry_name, var_regs[param]) for i, param in enumerate(fn.params)]` filtered
   by the rendered text. The narrow-parameter binder (`nw`) has the same
   mapping. Then restore the fact (the slice will accept it once the needed
   register is in `hx_regs`).
2. **The statement elaboration.** Narrow which image the arity-2 statement
   executes: the `arm64_exec_go_exit { … with x1 := n1 …}` record literal is what
   the kernel reduces; a `let s0 : Arm64State := …` before the `match` (or the
   `runProg`-shaped spelling with a `Prog` whose init takes both arguments) is
   the likely fix. Measure with `lean` before and after; this one is not
   covered by any assertion today either.

## Tests that prove it

- A Lean-checked test next to `TestAReachableCallBehindAnOverflowGuard` for the
  program above (`_check_proof`, skip loudly without Lean/`ProofLib.olean`), with
  `ok` and `n_sorries == 0`.
- `TestAReachableCallBehindAnOverflowGuard`'s `masked_arithmetic_arms` row is
  arity ONE and does not cover this; `WIDENING`'s
  `a second parameter in a condition` row is the arity-2 shape, and
  `check_widening` can only assert that it generates.

## Status (2026-12-10)

Nothing fixed here. The range-fact commit's `_block_cond_inputs` slice stops the
generator emitting the FALSE `main_b2_cond` (a silent wrong theorem is worse than
a red proof), which is why the visible failure moved from the fact to the
statement. The arity-2 proof remains red either way.

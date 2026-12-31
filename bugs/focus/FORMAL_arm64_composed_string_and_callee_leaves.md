# FORMAL: arm64 — two admitted callee leaves, and composed strings with no model

Split out of the closed PEP 750 t-string proof-model work.  Model and
generator are in `formal/arm64_proof_gen.py`.

## Status

### 2026-12-31

**Landed.**  `print(f"n={n}")` proves `main_reaches_call_at_..` with no leaf,
and `len(str(n))` proves `main_reaches_out_of_image_call` through the recursion
leaf below (`_gen_recursive_helper_only_file`: no `mojo`, a composed string has
no word value).  The Fibonacci model is emitted only for that recurrence
(`_tree_fib_pattern`).  Test: `test_formal_call_proof_gen.py -k
composed_strings -k tree_model`.

**Also open, found 2026-12-31 (same on master before this work):**
`printf("%s", f"n={n}")` in a `.py` source generates an arm64 file Lean
rejects: a `main_pre_arg_5` theorem (`_gen_extern_test`, argument taken from
`_find_extern_call` by symbol name) is false under `native_decide`.  The
"25." pin in `test_a_tstring_member_read_is_stated_as_a_readback` still expects
a refusal there, so that test fails on master too.

**Open: the two admitted leaves** (`_gen_unwalked_callee_theorem`).  Neither
proof was attempted in Lean; what follows is the plan from the emitted code.

#### 1. `callee-recursion-contract`

The claim is only "reaches a stop", so no value and no register but the return
path is needed.  `_fire_say_int` for `n = str(n)`'s argument:

- `0 <= n < 10`: calls `_fire_say_digit` (straight-line compares, always
  returns) and returns to `x30` with `sp` restored.  No stop.
- otherwise: every path ends at a `strlen` stop after at most one self-call
  (`_fire_say_int(n / 10)` or `(-q)`), whose argument is non-negative and
  smaller in magnitude.

So one lemma per helper, stated over `arm64_runs`, then strong induction on the
argument:

    digit_returns : s.pc = D -> Pre s ->
      exists k s', arm64_runs code k s = some s' /\ s'.pc = s.x30 /\
        s'.sp = s.sp /\ FloorKept s s'
    int_contract : s.pc = I -> Pre s ->
      if s.x0 < 10 then (returns, as above) else exists k, reaches_stop k s

`Pre` is the stack-floor guard's premise: the floor word each prologue loads is
below `sp` by the frames still to come (at most 20 levels), and the stack
writes do not touch that word.  The entry theorem instantiates `int_contract`
at `main`'s call, then steps from the return to main's `strlen`.
Pieces to reuse: the per-block `_gen_run_cert` certificates are already generic
in the state.  Write the generator beside `_gen_unwalked_callee_theorem`; land
the two statements and the induction with the block obligations as named
leaves first, checking `Pre` against the concrete instances.  Note `print(f..)`
does not call the helper, so only `str(n)` and f-string values need this.

#### 2. `callee-range-loop-contract`

For `def f(n): total = 0; for i in range(n): total += i; return total`, `f`'s
loop is the same eight blocks as an entry loop.  `_gen_range_loop` takes
`model_name`; still missing:

1. the contract's exit is `arm64_exec_go` to the entry's exit.  A callee needs
   `exists k s', arm64_runs code k s = some s' /\ s'.pc = ret_to /\ s'.x0 =
   f_loop_model .. /\ callee-saved and sp restored`, with `ret_to` and the
   frame predicate per call visit (`_vk`), since `f(n) + f(n)` enters twice;
2. discovery of the loop in a followed callee (`_range_loop_pattern(callee)`
   at both sites in `_gen_universal_e2e_cfg` that now ask only about `fn`);
3. the back-edge tail emitted in flow order inside the callee's visit.

Done when `tstring_range_callee_{once,twice}` in the test file check with 0
sorries and `loop_range` pins are updated.

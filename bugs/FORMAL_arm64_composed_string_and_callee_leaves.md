# FORMAL: arm64 — two admitted callee leaves, and composed strings with no model

Split out of the closed PEP 750 t-string proof-model work.  Model and
generator are in `formal/arm64_proof_gen.py`.

## Status

### 2026-12-30

**Admitted leaves** (the statement is emitted, proved at concrete inputs by
running the model, and admitted for all inputs; `_gen_unwalked_callee_theorem`):

1. `callee-recursion-contract` — an f-string field (`s = f"n={n}"`) calls the
   recursive decimal helper `_fire_say_int`.  Closing it needs a contract for
   that helper in terms of `arm64_runs`: from its entry, the run returns for an
   input under 10 and otherwise stops at its `strlen`, by strong induction.
2. `callee-range-loop-contract` — a `for`-range loop in a followed callee.
   Closing it needs a loop contract that returns to the call site's `ret_to`
   with the caller's registers restored (`_gen_range_loop` states it over
   `arm64_exec_go` to the entry function's exit only), then the back-edge tail
   in flow order.  `_gen_range_loop` already takes `model_name`.

**No proof at all on arm64** (x86-64 generates for both):

- `print(f"n={n}")` in the entry: the model has no value for the literal `'n='`.
- `s = str(n); return len(s)`: the model has no memory for a composed string.

**Also seen:** `_count_self_calls(fn) >= 2` emits the Fibonacci model for ANY
function with two self-calls, so `_fire_say_int_model` is a definition that
says nothing about the helper.  No emitted theorem uses it for the shapes
above; a user function of another two-call shape gets a model Lean rejects.

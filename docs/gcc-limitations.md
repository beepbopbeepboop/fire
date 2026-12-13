# GCC limitations (measured, with evidence)

Entries here are performance gaps that are **gcc-responsible** in the
sense defined by `docs/rust-parity-performance-plan.md` (honesty rules):
the compiler's wiring is not at fault, no flag in the supported matrix
closes the gap, and closing it would require either a gcc change or a
semantics-changing workaround. Each entry carries the disassembly, the
flag matrix, and the quantified residual its claim needs. Losses that
are our wiring's fault do not belong here — fix those in the compiler.

Measurements are from `tools/rustbench/` on Apple M5 Max (arm64),
gcc-mp-15 (`-fgimple` front end), headline pair R3 (Rust `-O3`) vs G3
(Fire `-O3`). Absolute ns/op under machine contention (loadavg 10–43
during these runs) swing widely; ratios are the robust figure.

---

## GCC-LIMIT-1: tree vectorizer refuses loops containing a conditional deferral call

**Cases:** `data/index_sum` (ratio 6.2–9.9 across runs; flags leg
7.34× G3 / 7.39× G3n / 7.57× G3l), `arith/popcount64` (5.37×, Δcyc_est
2.00/op; repeat 5.52×, 2.15/op). JSON: `tools/rustbench/results/
phase1-index-sum.json`, `phase1-flags*.json`, `phase1-popcount.json`,
`phase1-lenient.json`.

**Flag matrix (index_sum, `phase1-flags*.json`):** G3 7.341× →
G3n (`-march=native -fno-math-errno`) 7.391× → G3l (+ `-flto`) 7.568×.
No supported flag moves it. (For contrast `f64_sqrt_sum` does respond:
1.170× → 1.108× → 1.121× — that loop has no call in it.)

**gcc's own verdict** (`gcc-mp-15 -O3 -march=native -fno-math-errno
-fgimple -fopt-info-vec-all` on the dumped TU): every loop in the TU
reports `not vectorized: unsupported control flow in loop`, and the
inner-loop analysis notes `statement clobbers memory:
mojo_list_get_int_checked (inp, i)` at `fire_runtime.h:1222` — the
slow-path call inside the `mojo_list_get_int_fast` inline. The outer
loop's identical message is expected (it contains the inner loop) and
is not part of this limitation.

**Disassembly** (`run_batch`, Fire G3 binary, inner loop): strictly
scalar, ~10 instructions per element — lazy-range magic compare
(`cmp x1, x25` / `b.eq` to the cold call), `len` load, negative-index
`csel`, bounds `cmp`/`ccmp` + `b.le` to the cold call, then
`ldr x0, [x1, x0, lsl #3]` / `add x19, x19, #1` / `add x20, x20, x0`.
No vector instructions. Side by side, the Rust R3 binary's inlined
same loop (`case::main`): four 128-bit accumulators, `add.2d` ×4 per
8 elements, `addp.2d` horizontal reduce on exit — about one
instruction per element.

**Controlled experiments** (same gcc/flags, minimal TUs):

| # | Loop body | Result |
|---|---|---|
| A | Hand-written GIMPLE goto-BB shape identical to the emitter's | refused: unsupported control flow |
| B | Plain C `for` + `mojo_list_get_int_fast` inline | refused identically — the goto/GIMPLE shape is **exonerated** |
| C | Plain C `for` + hoisted `int64_t *data` + `data[i]` | **inner loop vectorized** (16-byte vectors) |
| C2 | Plain C `for` + `inp->data[i]` (field load per iteration) | **inner loop vectorized** |
| D | Plain C `for` + `mojo_list_get_int_fast_lenient` | refused: conditional `mojo_list_get_int` call (`fire_runtime.h:1240`, clobbers memory) |

**Root cause:** any potentially-taken extern call in the loop body
makes the tree vectorizer abandon the loop ("statement clobbers
memory" → analysis failure, reported as unsupported control flow).
Our inlines carry conditional slow-path calls because exact semantics
require them: the checked subscript must raise `IndexError`
(shrinking the list mid-loop makes CPython raise too), and the
lenient loop read must defer lazy ranges (verified by dump probe:
`for x in r` over a range *variable* reaches `_gen_for_list` with a
lazy pointer) while preserving stale-slot mutation semantics.

**Why this is not a wiring fix today:** removing the branches would
change answers (no raise on OOB subscript; crash on lazy ranges).
The sound fixes are emitter-side loop versioning — a runtime guard
outside the loop with a raw-`data[]` fast clone and the current clone
as fallback — which needs safe body-generation duplication in
`_gen_for_list`, or a proven-real-list tracking table threaded from
the `_materialize_as_list` sites. Both are recorded as future work in
the plan's loop-lowering item; neither is a flag.

**Partial landing (G9, this round):** the proven-real half landed.
`_gen_for_list` takes a `proven_real` fact threaded only from call
sites audited to hand it a real `MojoList` by construction — fresh
runtime-built lists (findall result, `mojo_dict_keys`/`mojo_dict_items`/
`mojo_set_to_list`/`mojo_file_lines` results, a drained generator
handle's list, each reached only on its non-NULL branch) and the
registry-dispatched arms whose guard is the proof (`mojo_is_registered_list`
— lazy ranges register only in the range registry — and
`mojo_iter_word`/`mojo_iter_boxed_list`, every arm of which returns a
real list or raises). There the plain-int and tuple reads are a raw
field load (`data` reloaded per iteration) behind the lenient
semantics select `len != 0 ? slot : 0` — identical element values to
the lenient twin for loop indexes, including stale slots past a
shrunk list and 0 past an emptied one (`mojo_list_clear` zeroes no
slots, so the select is load-bearing). Two shape findings: the
named-temp select vectorizes in plain C where the direct ternary is
refused ("unsupported data-type", experiment D extended); and a
textual `data[idx]` subscript is rejected by `-fgimple`'s strict
parser in `__GIMPLE`-tagged bodies (monomorphized generics), so the
load goes through the backend's `_mojo_at_int64_t` helper + deref,
which gcc inlines at `-O3`. The direct `is_list` site (range
variables are typed `MojoList *` there) and the element-evidence
`_boxed_list_ptr` coercion deliberately keep the lenient call.

**What still blocks vectorisation in Fire TUs (measured after the
landing):** no seed case exercises a proven arm (`vec_push`'s consume
loop is the direct site — re-measured 2.94× under loadavg ~38, inside
its recorded ~2.3–3.6× band, unchanged by construction). On a TU that
does reach a proven arm (cross-module generator handle), the read is
no longer the blocker — gcc's verdict there is now "statement
clobbers memory: `mojo_add_words`" for the dispatch arms' word-add
body calls, and call-free emitter loops are still refused
("unsupported control flow in loop" on `f64_sqrt_sum`'s while+sqrt
loops, which contain no call at all). So experiment A's attribution
needs a correction: the goto-BB loop *shape* is a second, independent
refusal that the plain-C experiments (native `for` loops) cannot see.
Closing GCC-LIMIT-1 now needs (a) loop-shape work (or body-call
removal via fw provenance in dispatch arms) and (b) range-vs-list
discrimination at the direct site so plain list-variable loops can
take the raw read; the checked-subscript spellings (`index_sum`,
`popcount64`) additionally need a body-mutation proof.

**Residual:** index_sum Δcyc_est 1.37–2.24/op and popcount64
2.00–2.15/op remain until loop versioning lands. `vec_push`'s consume
phase (a `for` loop) is in the same class but already improved by the
inlined lenient read (5.73× → ~2.3–3.6×); its remaining gap is the
per-push append calls, addressed separately for the typed path.


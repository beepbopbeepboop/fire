# rustbench

Implements `docs/rust-parity-performance-plan.md` (Phases 0–1 landed;
see that doc for the programme, verdict bands, and honesty rules).

## Layout

- `run.py` — discovery, builds (content-hash cached under `build/`),
  checksum-first correctness gate, ABAB-interleaved timing, JSON +
  markdown table output. Profiles: Rust `debug/R2/R3/best`, Fire
  `debug(-O0)/G2/G3/Gs`. Note: `fire.py` forwards only `-O/-g` flags
  today, so there is no Fire LTO/`-march` profile yet (Phase 0 finding).
- `harness/bench_pre.rs` / `bench_post.rs` — counting allocator,
  splitmix64 inputs, calibration + 9-batch timing, one `RESULT` line.
- `harness/bench_fire_main.py` — mirror main appended to each Fire case.
- `harness/calibrate.rs` — macOS `cycles_est` calibration (SS6.4).
- `corpus/<cat>/<id>.{rs,py,toml}` — seed cases (mirror + families).
- `results/*.json` — immutable run records (env stamped, SS6.5).

## Case contract

Rust case: `type Input; fn setup(size: u64, seed: u64) -> Input;
fn run_batch(inp: &Input, reps: u64) -> u64` (wrapping checksum).
Fire case: `setup(size, seed)`, `run_batch(inp, reps) -> int` with the
same wrapping/masking semantics. The harness calls `run_batch(_, 1)`
for the correctness checksum (reps-independent), calibrates reps to a
≥50 ms batch, then times 9 batches. Manifest `ops_per_rep` (`"size"`
or `"1"`) converts ns/rep → ns/op in the runner.

**Anti-closed-form rule:** plain summation loops are closed-formed by
LLVM/gcc and measure ~0. Seed loops use a non-summable recurrence
(`acc = (acc + x) ^ (acc << 1)`) or data-dependent ops. If a future
case shows suspiciously perfect ns/op, suspect this first.

## Run

```
/opt/homebrew/bin/python3 tools/rustbench/run.py \
  --rust-profiles R3 --fire-profiles G3 --procs 5 \
  --out tools/rustbench/results/<name>.json
```

Fire builds dominate wall time (cold tiny-program build measured
4m17s on 2026-12-12, mostly runtime closure; builds are cached by
content hash afterwards). Run timing on an idle machine; the runner
records load average in the JSON env block.

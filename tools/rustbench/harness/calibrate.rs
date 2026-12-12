// Cycle-rate calibration for cycles_est on macOS (plan SS6.4): a dependent
// LCG chain (multiply-add; NOT closed-formable, unlike a plain counter
// which LLVM deletes) over a FIXED iteration count, timed outside the
// loop. Prints iterations/sec; run.py converts with an ASSUMED 4-cycle
// multiply latency (labelled in the JSON env block). cycles_est is an
// estimate (<=2 sig figs) until a perf_counter Linux runner gives true
// cycles.
use std::time::Instant;

fn main() {
    let n: u64 = 1 << 30;
    let mut x: u64 = 0x123456789;
    let t = Instant::now();
    for _ in 0..n {
        x = x.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
    }
    let secs = t.elapsed().as_nanos() as f64 / 1e9;
    std::hint::black_box(x);
    println!("{:.6}", n as f64 / secs / 1e9); // iterations/sec in GHz units
}

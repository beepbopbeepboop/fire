// Rustbench harness main (plan SS6.1): calibrate reps to >=50ms/batch,
// time 9 batches, print one RESULT line. Case provides:
//   type Input; fn setup(size: u64) -> Input
//   fn run_batch(inp: &Input, reps: u64) -> u64   (checksum, wrapping)
use std::time::Instant;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let size: u64 = args.get(1).and_then(|a| a.parse().ok()).unwrap_or(1024);
    let seed: u64 = args.get(2).and_then(|a| a.parse().ok()).unwrap_or(0xC0FFEE);
    let inp = setup(size, seed);

    // Overhead: a zero-rep call measures harness/call cost only.
    let t0 = Instant::now();
    for _ in 0..1000 { std::hint::black_box(run_batch(&inp, 0)); }
    let overhead_ns_per_call = t0.elapsed().as_nanos() as f64 / 1000.0;

    // Calibrate: double reps until one batch >= 50ms (cap 2^31).
    let mut reps: u64 = 1;
    loop {
        let t = Instant::now();
        std::hint::black_box(run_batch(&inp, reps));
        let el = t.elapsed().as_nanos();
        if el >= 50_000_000 || reps >= (1 << 31) { break; }
        reps = reps.saturating_mul(2).max(reps + 1);
    }

    // Correctness checksum is from ONE rep, so it is reps-independent
    // (calibration may pick different reps per side / per machine).
    let checksum_once = run_batch(&inp, 1);
    let (ac0, ab0) = alloc_snapshot();
    let mut batches: Vec<u128> = Vec::new();
    for _ in 0..9 {
        let t = Instant::now();
        std::hint::black_box(run_batch(&inp, reps));
        batches.push(t.elapsed().as_nanos());
    }
    let (ac1, ab1) = alloc_snapshot();
    let total_ops = reps as u128 * 9;
    let mut sorted = batches.clone();
    sorted.sort();
    let median_ns = sorted[sorted.len() / 2] as f64;
    let ns_per_op = median_ns / total_ops as f64 * 9.0; // per single run_batch unit is reps*size; caller scales by manifest "ops_per_rep"
    let batch_str: Vec<String> = batches.iter().map(|b| b.to_string()).collect();
    println!(
        "RESULT checksum={} ns_per_rep={:.4} overhead_ns={:.4} reps={} batches_ns={} allocs_total={} bytes_total={} ops_total={}",
        checksum_once,
        median_ns / reps as f64,
        overhead_ns_per_call,
        reps,
        batch_str.join(","),
        ac1 - ac0,
        ab1 - ab0,
        total_ops,
    );
    let _ = ns_per_op; // ns/op is computed by run.py: ns_per_rep / ops_per_rep(size)
}

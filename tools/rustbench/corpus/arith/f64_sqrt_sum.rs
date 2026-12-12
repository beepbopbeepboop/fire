type Input = Vec<u64>;

fn setup(size: u64, seed: u64) -> Input {
    seeded_values(seed, size)
        .into_iter()
        .map(|v| v & ((1u64 << 53) - 1))
        .collect()
}

fn run_batch(inp: &Input, reps: u64) -> u64 {
    let mut s = 0.0f64;
    for _ in 0..reps {
        for &v in inp.iter() {
            s += (v as f64).sqrt();
        }
    }
    s as u64
}

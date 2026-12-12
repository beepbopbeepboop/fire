type Input = Vec<i64>;

fn setup(size: u64, seed: u64) -> Input {
    seeded_values(seed, size)
        .into_iter()
        .map(|v| v as i64)
        .collect()
}

fn run_batch(inp: &Input, reps: u64) -> u64 {
    let mut acc: u64 = 0;
    for _ in 0..reps {
        let mut v = inp.clone();
        v.sort_unstable();
        for (i, &x) in v.iter().enumerate() {
            acc ^= (x as u64).wrapping_mul(i as u64 + 1);
        }
    }
    acc
}

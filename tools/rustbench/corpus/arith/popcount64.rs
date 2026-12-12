type Input = Vec<u64>;

fn setup(size: u64, seed: u64) -> Input {
    seeded_values(seed, size)
}

fn run_batch(inp: &Input, reps: u64) -> u64 {
    let mut acc: u64 = 0;
    for _ in 0..reps {
        for &v in inp.iter() {
            acc = acc.wrapping_add(v.count_ones() as u64);
        }
    }
    acc
}

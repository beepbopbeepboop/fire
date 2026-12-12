type Input = Vec<u64>;

fn setup(size: u64, seed: u64) -> Input {
    seeded_values(seed, size)
}

fn run_batch(inp: &Input, reps: u64) -> u64 {
    let mut acc: u64 = 0;
    for _ in 0..reps {
        let mut i = 0usize;
        while i < inp.len() {
            acc = acc.wrapping_add(inp[i]);
            i += 1;
        }
    }
    acc
}

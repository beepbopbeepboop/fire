type Input = u64;

fn setup(size: u64, _seed: u64) -> Input {
    size
}

fn run_batch(inp: &Input, reps: u64) -> u64 {
    let mut acc: u64 = 0;
    for _ in 0..reps {
        let mut v: Vec<u64> = Vec::new();
        for i in 0..*inp {
            v.push(i);
        }
        for &x in v.iter() {
            acc = acc.wrapping_add(x);
        }
    }
    acc
}

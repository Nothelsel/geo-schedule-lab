//! Wall-clock bench of the reorder on a mainnet-sized epoch:
//! 108,000 leader windows, 640 validators. Run with `cargo bench`.

use std::time::Instant;

use geo_core::{schedule, Location, Params, Validator};

struct Lcg(u64);
impl Lcg {
    fn below(&mut self, n: u64) -> u64 {
        self.0 = self
            .0
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        (self.0 >> 11) % n
    }
}

fn main() {
    let mut rng = Lcg(1);
    let cities = [
        Location::new(4_100_000, 500_000, 4_900_000),
        Location::new(3_900_000, 300_000, 5_000_000),
        Location::new(1_100_000, -4_800_000, 3_900_000),
        Location::new(-2_500_000, -4_600_000, 3_500_000),
        Location::new(-3_900_000, 3_300_000, 3_600_000),
        Location::new(-1_500_000, 6_200_000, 150_000),
    ];
    let validators: Vec<Validator> = (0..640)
        .map(|_| Validator {
            stake: 1 + rng.below(100_000_000),
            location: cities[rng.below(cities.len() as u64) as usize],
        })
        .collect();
    let base: Vec<u32> = (0..108_000).map(|_| rng.below(640) as u32).collect();

    for run_length in [1usize, 3, 7] {
        let p = Params::with_run_length(run_length);
        let t = Instant::now();
        let out = schedule(&base, &validators, 1099, p);
        let d = t.elapsed();
        println!(
            "run_length {run_length}: {:?} ({:.2} us/window, {} windows)",
            d,
            d.as_secs_f64() * 1e6 / base.len() as f64,
            out.len()
        );
    }
}

// Independent Rust equivalent of examples/algorithms/bitset-sieve.html.
fn main() {
    let limit: u64 = 127;
    let mut composite = [0u64; 2];
    composite[0] = 3;
    for p in 2u64..=11 {
        if p * p <= limit && ((composite[(p / 64) as usize] >> (p % 64)) & 1) == 0 {
            let mut m = p * p;
            while m <= limit {
                composite[(m / 64) as usize] |= 1u64 << (m % 64);
                m += p;
            }
        }
    }
    let mut count = 0u64;
    let mut sum = 0u64;
    for word in 0u64..=1 {
        for bit in 0u64..=63 {
            let n = word * 64 + bit;
            if n <= limit && ((composite[word as usize] >> bit) & 1) == 0 {
                println!("{n}");
                count += 1;
                sum += n;
            }
        }
    }
    println!("{count}\n{sum}");
}

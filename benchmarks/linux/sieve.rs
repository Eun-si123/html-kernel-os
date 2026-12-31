// Independent Rust reference for benchmarks/linux/sieve.html.
use std::io::Read;

fn main() {
    let mut input = String::new();
    if std::io::stdin().read_to_string(&mut input).is_err() {
        std::process::exit(1);
    }
    let n: u64 = match input.trim().parse() {
        Ok(value) => value,
        Err(_) => std::process::exit(1),
    };
    let mut composite = vec![0u64; (n / 64 + 1) as usize];
    composite[0] = 3;
    let mut p: u64 = 2;
    while p * p <= n {
        if ((composite[(p / 64) as usize] >> (p % 64)) & 1) == 0 {
            let mut m = p * p;
            while m <= n {
                composite[(m / 64) as usize] |= 1u64 << (m % 64);
                m += p;
            }
        }
        p += 1;
    }
    let mut count: u64 = 0;
    let mut sum: u64 = 0;
    let mut k: u64 = 2;
    while k <= n {
        if ((composite[(k / 64) as usize] >> (k % 64)) & 1) == 0 {
            count += 1;
            sum += k;
        }
        k += 1;
    }
    println!("{}", count);
    println!("{}", sum);
}

// Independent Rust reference for benchmarks/linux/fizzbuzz.html.
use std::io::{self, Write};

fn main() {
    let stdout = io::stdout();
    let mut out = io::BufWriter::new(stdout.lock());
    for i in 1..=1_000_000u64 {
        if i % 15 == 0 {
            out.write_all(b"FizzBuzz\n").unwrap();
        } else if i % 3 == 0 {
            out.write_all(b"Fizz\n").unwrap();
        } else if i % 5 == 0 {
            out.write_all(b"Buzz\n").unwrap();
        } else {
            writeln!(out, "{}", i).unwrap();
        }
    }
}

// Independent Rust reference for benchmarks/linux/wordcount.html.
use std::io::{self, Read};

fn main() {
    let mut data = Vec::new();
    io::stdin().read_to_end(&mut data).unwrap();
    let mut words: u64 = 0;
    let mut chars: u64 = 0;
    let mut in_word = false;
    for &b in &data {
        if b == b' ' || b == b'\n' || b == b'\t' || b == b'\r' || b == 0x0b || b == 0x0c {
            in_word = false;
        } else {
            chars += 1;
            if !in_word {
                words += 1;
                in_word = true;
            }
        }
    }
    println!("{}", words);
    println!("{}", chars);
}

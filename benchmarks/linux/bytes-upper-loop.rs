// Independent Rust reference for benchmarks/linux/bytes-upper-loop.html.
fn main() {
    let mut text = [0u8; 65536];
    for _ in 0..64 {
        for i in 0..65536usize {
            text[i] = (97 + (i % 26)) as u8;
        }
        for j in 0..65536usize {
            text[j] = text[j] - 32;
        }
    }
    println!("{}", text[0]);
    println!("{}", text[65535]);
}

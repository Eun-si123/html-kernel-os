// Independent Rust equivalent of examples/algorithms/crc32.html.
fn crc32_byte(crc: u32, octet: u32) -> u32 {
    let mut state = crc ^ octet;
    for _ in 0..8 {
        state = if state & 1 == 1 {
            (state >> 1) ^ 0xEDB8_8320
        } else {
            state >> 1
        };
    }
    state
}

fn main() {
    let data: [u32; 9] = [49, 50, 51, 52, 53, 54, 55, 56, 57];
    let length = 9u64;
    let mut crc = 0xFFFF_FFFFu32;
    let mut i = 0u64;
    while i < length {
        crc = crc32_byte(crc, data[i as usize]);
        i += 1;
    }
    println!("{}", crc ^ 0xFFFF_FFFF);
}

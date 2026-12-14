// Independent Rust equivalent of examples/algorithms/rle-roundtrip.html.
fn main() {
    let input: [u32; 8] = [65, 65, 65, 66, 66, 0, 255, 255];
    let length = 8u64;
    let mut values = [0u32; 32];
    let mut counts = [0u64; 32];
    let mut decoded = [0u32; 32];
    let mut runs = 0u64;
    let mut i = 0u64;
    while i < length {
        let octet = input[i as usize];
        if runs == 0 {
            values[0] = octet;
            counts[0] = 1;
            runs = 1;
        } else {
            let last = (runs - 1) as usize;
            if values[last] == octet {
                counts[last] += 1;
            } else {
                values[runs as usize] = octet;
                counts[runs as usize] = 1;
                runs += 1;
            }
        }
        i += 1;
    }
    println!("{runs}");
    let mut r = 0u64;
    let mut written = 0u64;
    while r < runs {
        println!("{}\n{}", values[r as usize], counts[r as usize]);
        let mut j = 0u64;
        while j < counts[r as usize] {
            decoded[written as usize] = values[r as usize];
            written += 1;
            j += 1;
        }
        r += 1;
    }
    println!("{written}");
    for k in 0..written {
        println!("{}", decoded[k as usize]);
    }
}

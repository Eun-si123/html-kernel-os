// Independent Rust equivalent of examples/algorithms/memory-pool.html.
fn main() {
    let ops: [u64; 10] = [1, 1, 3, 2, 2, 1, 3, 3, 4, 3];
    let args: [u64; 10] = [0, 0, 8, 8, 8, 0, 8, 16, 16, 16];
    let values: [u64; 10] = [11, 22, 0, 0, 0, 33, 0, 0, 44, 0];
    let length = 10usize;
    let mut live = [0u64; 8];
    let mut generation = [0u64; 8];
    let mut data = [0u64; 8];
    let mut size = 0u64;
    for p in 0..length {
        let op = ops[p];
        let arg = args[p];
        let mut status = 3u64;
        let mut result = 0u64;
        if op == 1 {
            status = 2;
            for i in 0..8usize {
                if live[i] == 0 && generation[i] < 2_305_843_009_213_693_951 {
                    generation[i] += 1;
                    live[i] = 1;
                    data[i] = values[p];
                    result = generation[i] * 8 + i as u64;
                    size += 1;
                    status = 0;
                    break;
                }
            }
        } else if op == 2 || op == 3 || op == 4 {
            let slot = (arg & 7) as usize;
            status = 1;
            if live[slot] == 1 && generation[slot] == arg / 8 {
                match op {
                    2 => {
                        live[slot] = 0;
                        data[slot] = 0;
                        size -= 1;
                    }
                    3 => result = data[slot],
                    4 => data[slot] = values[p],
                    _ => {}
                }
                status = 0;
            }
        }
        println!("{status}\n{result}");
    }
    println!("{size}");
    for i in 0..8usize {
        println!("{}\n{}\n{}", live[i], generation[i], data[i]);
    }
}

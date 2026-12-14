// Independent Rust equivalent of examples/algorithms/hash-table.html.
fn main() {
    let ops: [u64; 7] = [1, 1, 1, 2, 1, 2, 2];
    let keys: [u64; 7] = [0, 8, 16, 8, 8, 8, 24];
    let values: [u64; 7] = [10, 20, 30, 0, 99, 0, 0];
    let length = 7usize;
    let mut used = [0u64; 8];
    let mut table_keys = [0u64; 8];
    let mut table_values = [0u64; 8];
    let mut size = 0u64;
    let mut p = 0usize;
    while p < length {
        let op = ops[p];
        let key = keys[p];
        let mut slot = (key & 7) as usize;
        let mut status = 2u64;
        let mut result = 0u64;
        if op == 1 || op == 2 {
            for _ in 0..8 {
                if used[slot] == 0 {
                    if op == 1 {
                        used[slot] = 1;
                        table_keys[slot] = key;
                        table_values[slot] = values[p];
                        size += 1;
                        status = 0;
                    } else {
                        status = 1;
                    }
                    break;
                }
                if table_keys[slot] == key {
                    if op == 1 {
                        table_values[slot] = values[p];
                    } else {
                        result = table_values[slot];
                    }
                    status = 0;
                    break;
                }
                slot = (slot + 1) & 7;
            }
            if op == 2 && status == 2 {
                status = 1;
            }
        } else {
            status = 3;
        }
        println!("{status}\n{result}");
        p += 1;
    }
    println!("{size}");
}

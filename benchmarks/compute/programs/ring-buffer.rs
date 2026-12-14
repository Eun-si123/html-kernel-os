// Independent Rust equivalent of examples/algorithms/ring-buffer.html.
fn main() {
    let ops: [u64; 7] = [1, 1, 2, 1, 2, 2, 2];
    let values: [u64; 7] = [10, 20, 0, 30, 0, 0, 0];
    let length = 7usize;
    let mut buffer = [0u64; 8];
    let mut head = 0usize;
    let mut tail = 0usize;
    let mut size = 0usize;
    let mut p = 0usize;
    while p < length {
        let mut status = 3u64;
        let mut result = 0u64;
        match ops[p] {
            1 => {
                if size == 8 {
                    status = 2;
                } else {
                    buffer[tail] = values[p];
                    tail = (tail + 1) & 7;
                    size += 1;
                    status = 0;
                }
            }
            2 => {
                if size == 0 {
                    status = 1;
                } else {
                    result = buffer[head];
                    head = (head + 1) & 7;
                    size -= 1;
                    status = 0;
                }
            }
            _ => {}
        }
        println!("{status}\n{result}");
        p += 1;
    }
    println!("{size}");
    while size > 0 {
        println!("{}", buffer[head]);
        head = (head + 1) & 7;
        size -= 1;
    }
}

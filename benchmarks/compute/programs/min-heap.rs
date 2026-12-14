// Independent Rust equivalent of examples/algorithms/min-heap.html.
fn main() {
    let input: [u64; 8] = [9, 0, 5, 3, 5, u64::MAX, 2, 1];
    let length = 8usize;
    let mut heap = [0u64; 16];
    let mut size = 0usize;
    for &key in input.iter().take(length) {
        let mut i = size;
        size += 1;
        while i > 0 {
            let parent = (i - 1) / 2;
            if heap[parent] <= key {
                break;
            }
            heap[i] = heap[parent];
            i = parent;
        }
        heap[i] = key;
    }
    println!("{size}");
    while size > 0 {
        println!("{}", heap[0]);
        size -= 1;
        if size > 0 {
            let key = heap[size];
            let mut i = 0usize;
            loop {
                let mut child = 2 * i + 1;
                if child >= size {
                    break;
                }
                if child + 1 < size && heap[child + 1] < heap[child] {
                    child += 1;
                }
                if heap[child] >= key {
                    break;
                }
                heap[i] = heap[child];
                i = child;
            }
            heap[i] = key;
        }
    }
    println!("{size}");
}

// Independent Rust equivalent of examples/algorithms/sort-search.html.
fn main() {
    let mut items: [u64; 8] = [9, 0, 5, 3, 5, u64::MAX, 2, 1];
    let length = 8u64;
    let queries: [u64; 4] = [0, 5, 6, u64::MAX];
    let query_count = 4u64;
    let mut i = 1u64;
    while i < length {
        let key = items[i as usize];
        let mut j = i;
        while j > 0 {
            if items[(j - 1) as usize] <= key {
                break;
            }
            items[j as usize] = items[(j - 1) as usize];
            j -= 1;
        }
        items[j as usize] = key;
        i += 1;
    }
    for p in 0..length {
        println!("{}", items[p as usize]);
    }
    let mut q = 0u64;
    while q < query_count {
        let needle = queries[q as usize];
        let mut lo = 0u64;
        let mut hi = length;
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            if items[mid as usize] < needle {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        let found = if lo < length && items[lo as usize] == needle {
            lo
        } else {
            length
        };
        println!("{found}");
        q += 1;
    }
}

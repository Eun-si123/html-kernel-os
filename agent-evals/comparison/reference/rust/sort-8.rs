fn main() {
    let mut a: [u64; 8] = [7, 3, 9, 1, 4, 8, 2, 6];
    for _ in 0..8 {
        for j in 0..7 {
            if a[j] > a[j + 1] {
                a.swap(j, j + 1);
            }
        }
    }
    for value in a {
        println!("{}", value);
    }
}

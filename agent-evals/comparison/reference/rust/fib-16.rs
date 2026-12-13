fn main() {
    let mut a: u64 = 1;
    let mut b: u64 = 0;
    for _ in 0..16 {
        println!("{}", a);
        let next = a + b;
        b = a;
        a = next;
    }
}

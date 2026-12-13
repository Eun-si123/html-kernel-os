fn main() {
    let mut count: u64 = 0;
    let mut largest: u64 = 0;
    for n in 2u64..50 {
        let mut flag = true;
        for d in 2u64..=7 {
            if d < n && n % d == 0 {
                flag = false;
            }
        }
        if flag {
            count += 1;
            largest = n;
        }
    }
    println!("{}", count);
    println!("{}", largest);
}

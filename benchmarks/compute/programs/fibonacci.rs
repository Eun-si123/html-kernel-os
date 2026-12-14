// Independent Rust equivalent of examples/algorithms/fibonacci.html.
fn is_even(n: u64) -> u64 {
    u64::from(n % 2 == 0)
}

fn main() {
    println!("HTMLK Native x86-64 Demo: Fibonacci");
    let mut fib = [0u64; 10];
    fib[1] = 1;
    let mut i = 2u64;
    while i < 10 {
        fib[i as usize] = fib[(i - 1) as usize].wrapping_add(fib[(i - 2) as usize]);
        i += 1;
    }
    let mut even_sum = 0u64;
    let mut j = 0u64;
    while j < 10 {
        let v = fib[j as usize];
        println!("{v}");
        if is_even(v) == 1 {
            even_sum = even_sum.wrapping_add(v);
        }
        j += 1;
    }
    println!("Even sum:\n{even_sum}");
}

// Independent equivalent; explicit wrapping matches HTMLK u64 semantics.
fn next(s: &mut [u64; 4]) -> u64 {
    let r = s[1].wrapping_mul(5).rotate_left(7).wrapping_mul(9);
    let t = s[1] << 17;
    s[2] ^= s[0]; s[3] ^= s[1]; s[1] ^= s[2]; s[0] ^= s[3];
    s[2] ^= t; s[3] = s[3].rotate_left(45);
    r >> 48
}
fn main() {
    let mut seed = 20261212u64;
    let mut s = [0; 4];
    for v in &mut s {
        seed = seed.wrapping_add(0x9e3779b97f4a7c15);
        let mut z = seed;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
        *v = z ^ (z >> 31);
    }
    let mut inside = 0u32;
    for _ in 0..128 {
        let x = next(&mut s); let y = next(&mut s);
        inside += u32::from(x*x + y*y <= 65535u64*65535);
    }
    println!("--- Monte Carlo Pi Estimation (128 2D Pairs) ---\nInside Quarter-Circle: \n{}\nEstimated Pi * 10000 (Ideal ~31416): \n{}", inside, 40000*inside/128);
}

#![no_std]
#[no_mangle]
pub extern "C" fn htmlk_fn_mix(mut v: u64) -> u64 {
    let mut a = [0u64; 64];
    for i in 0..64usize {
        a[i] = (v ^ (v >> 17)).wrapping_mul(3).wrapping_add(i as u64);
        v = v.wrapping_mul(5).wrapping_add(1);
    }
    let mut j = v % 64;
    for _ in 0..64 {
        let t = a[j as usize];
        v = t ^ (t >> 7);
        a[j as usize] = v.wrapping_add(1);
        j = j + ((v & 7) + 1);
        if j >= 64 { j -= 64; }
    }
    v
}

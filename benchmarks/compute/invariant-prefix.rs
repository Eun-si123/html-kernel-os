#![no_std]
#[no_mangle]
pub extern "C" fn htmlk_fn_mix(x: u64) -> u64 {
    let mut v = x;
    let bias = (x ^ (x >> 17)).wrapping_mul(5).wrapping_add(7);
    for _ in 0..64 { v = (v ^ (v >> 7)).wrapping_add(bias); }
    v
}

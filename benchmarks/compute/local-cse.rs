#![no_std]
#[no_mangle]
pub extern "C" fn htmlk_fn_mix(mut v: u64) -> u64 {
    for _ in 0..64 { v = (v ^ (v >> 7)).wrapping_mul(6).wrapping_add(1); }
    v
}

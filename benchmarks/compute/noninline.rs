#![no_std]
#[inline(never)]
fn step(a: u64, b: u64) -> u64 {
    let t = a ^ b;
    t.wrapping_mul(3).wrapping_add(0x9e3779b97f4a7c15)
}
#[no_mangle]
pub extern "C" fn htmlk_fn_mix(mut v: u64) -> u64 {
    for _ in 0..64 { v = step(v, v >> 17); }
    v
}

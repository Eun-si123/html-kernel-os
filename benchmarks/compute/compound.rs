#![no_std]
#[no_mangle]
pub extern "C" fn htmlk_fn_mix(mut v: u64) -> u64 {
    for _ in 0..64 {
        v = if (v & 1 == 0 && v & 6 != 0) || v & 8 == 0 {
            (v >> 1) ^ 0x9e3779b97f4a7c15
        } else { v.wrapping_mul(3).wrapping_add(1) };
    }
    v
}

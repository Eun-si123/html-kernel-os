#![no_std]
#[no_mangle]
pub extern "C" fn htmlk_fn_mix(v: u64) -> u64 {
    let mut a = [v, v ^ 0x9e3779b97f4a7c15, 0, 0];
    for _ in 0..64 {
        a[2] = a[0].wrapping_add(a[1]);
        a[3] = a[2] ^ (a[1] >> 7);
        a[0] = a[3].wrapping_mul(3);
        a[1] = a[2] ^ (a[0] >> 11);
    }
    a[0] ^ a[1]
}

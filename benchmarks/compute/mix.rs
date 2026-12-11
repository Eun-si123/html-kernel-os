#![no_std]
#[no_mangle]
pub extern "C" fn htmlk_fn_mix(mut v: u64) -> u64 {
    for _ in 0..64 {
        v = (v ^ (v >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
        v = (v ^ (v >> 27)).wrapping_mul(0x94d049bb133111eb);
        v = (v ^ (v >> 31)).wrapping_add(0x9e3779b97f4a7c15);
    }
    v
}

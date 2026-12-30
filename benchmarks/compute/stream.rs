#![no_std]
#[no_mangle]
pub extern "C" fn htmlk_fn_mix(mut v: u64) -> u64 {
    let mut buf = [0u8; 1024];
    for i in 0..1024usize {
        buf[i] = ((v ^ (v >> 7)).wrapping_add(i as u64)) as u8;
        v = v.wrapping_mul(5).wrapping_add(1);
    }
    let mut s = 0u64;
    for _ in 0..8 {
        for k in 0..1024usize { s = s.wrapping_add(buf[k] as u64); }
    }
    s ^ v
}

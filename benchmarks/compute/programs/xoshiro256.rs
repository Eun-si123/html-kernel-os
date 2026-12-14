// Independent Rust equivalent of examples/algorithms/xoshiro256.html.
fn rotl64(x: u64, k: u64) -> u64 {
    let s = k % 64;
    if s == 0 {
        return x;
    }
    let inv = 64 - s;
    (x << s) | (x >> inv)
}

fn splitmix64_next(state: u64) -> u64 {
    state.wrapping_add(11_400_714_819_323_198_485)
}

fn splitmix64_mix(z: u64) -> u64 {
    let z1 = (z ^ (z >> 30)).wrapping_mul(13_787_848_793_156_543_929);
    let z2 = (z1 ^ (z1 >> 27)).wrapping_mul(10_723_151_780_598_845_931);
    z2 ^ (z2 >> 31)
}

fn xoshiro_out(s1: u64) -> u64 {
    rotl64(s1.wrapping_mul(5), 7).wrapping_mul(9)
}

fn popcount64(x: u64) -> u64 {
    let a = x.wrapping_sub((x >> 1) & 6_148_914_691_236_517_205);
    let b = (a & 3_689_348_814_741_910_323) + ((a >> 2) & 3_689_348_814_741_910_323);
    let c = (b + (b >> 4)) & 1_085_102_592_571_150_095;
    c.wrapping_mul(72_340_172_838_076_673) >> 56
}

fn main() {
    println!("=== HTMLK Xoshiro256** PRNG & Monte Carlo Verification ===");
    let seed: u64 = 20_261_212;
    let mut sm = seed;
    sm = splitmix64_next(sm);
    let mut s0 = splitmix64_mix(sm);
    sm = splitmix64_next(sm);
    let mut s1 = splitmix64_mix(sm);
    sm = splitmix64_next(sm);
    let mut s2 = splitmix64_mix(sm);
    sm = splitmix64_next(sm);
    let mut s3 = splitmix64_mix(sm);
    println!("Seed: \n{seed}");
    let mut samples = [0u64; 64];
    let mut bins = [0u64; 8];
    let mut mc_counts = [0u64; 2];
    let mut min_val = u64::MAX;
    let mut max_val = 0u64;
    let mut sum_hi = 0u64;
    let mut sum_lo = 0u64;
    let mut total_ones = 0u64;
    let mut total_draws = 0u64;
    let mut prev_r = 0u64;
    for _ in 0..4 {
        for _ in 0..64 {
            let r = xoshiro_out(s1);
            let ns0 = s0 ^ (s3 ^ s1);
            let ns1 = s1 ^ (s2 ^ s0);
            let ns2 = (s2 ^ s0) ^ (s1 << 17);
            let ns3 = rotl64(s3 ^ s1, 45);
            s0 = ns0;
            s1 = ns1;
            s2 = ns2;
            s3 = ns3;
            if total_draws < 64 {
                samples[total_draws as usize] = r;
            }
            if r < min_val {
                min_val = r;
            }
            if r > max_val {
                max_val = r;
            }
            let new_lo = sum_lo.wrapping_add(r);
            if new_lo < sum_lo {
                sum_hi += 1;
            }
            sum_lo = new_lo;
            let bin_idx = (r >> 61) as usize;
            bins[bin_idx] += 1;
            total_ones += popcount64(r);
            if total_draws % 2 == 1 {
                let px = prev_r >> 48;
                let py = r >> 48;
                let dist_sq = px.wrapping_mul(px) + py.wrapping_mul(py);
                if dist_sq <= 4_294_836_225 {
                    mc_counts[1] += 1;
                } else {
                    mc_counts[0] += 1;
                }
            }
            prev_r = r;
            total_draws += 1;
        }
    }
    println!("--- First 8 Generated u64 Values ---");
    for v in samples.iter().take(8) {
        println!("{v}");
    }
    let mean_u64 = (sum_hi << 56) | (sum_lo >> 8);
    println!("--- Summary Statistics (N = 256) ---");
    println!("Min u64: \n{min_val}");
    println!("Max u64: \n{max_val}");
    println!("Exact Mean u64: \n{mean_u64}");
    println!("Total 1-bits (out of 16384): \n{total_ones}");
    println!("--- 8-Bin Uniformity Histogram (Expected ~32 each) ---");
    for b in bins {
        println!("{b}");
    }
    let mc_pairs = mc_counts[0] + mc_counts[1];
    let pi_x10000 = (mc_counts[1] * 40000) / mc_pairs;
    println!("--- Monte Carlo Pi Estimation (128 2D Pairs) ---");
    println!("Inside Quarter-Circle: \n{}", mc_counts[1]);
    println!("Estimated Pi * 10000 (Ideal ~31416): \n{pi_x10000}");
}

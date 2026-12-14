// Independent Rust equivalent of examples/algorithms/rule30.html.
fn lcg_step(seed: u64) -> u64 {
    seed.wrapping_mul(6_364_136_223_846_793_005)
        .wrapping_add(1_442_695_040_888_963_407)
}

fn rule30_cell(left: u32, center: u32, right: u32) -> u32 {
    let pattern = (left << 2) | (center << 1) | right;
    if pattern == 1 || pattern == 2 || pattern == 3 || pattern == 4 {
        1
    } else {
        0
    }
}

fn rotl64(val: u64, shift: u32) -> u64 {
    let s = shift % 64;
    if s == 0 {
        return val;
    }
    let inv = 64 - s;
    (val << s) | (val >> inv)
}

fn main() {
    println!("=== HTMLK x86_64 Kernel Boot: Rule 30 Entropy Engine ===");
    let width: u64 = 31;
    let generations: u64 = 8;
    let mut seed: u64 = 1337;
    let mut cur_gen = [0u32; 31];
    let mut next_gen = [0u32; 31];
    let mut checksums = [0u64; 8];
    cur_gen[15] = 1;
    for i in 0..=30usize {
        seed = lcg_step(seed);
        if (seed & 7) == 0 {
            let bit = (seed >> 63) as u32;
            cur_gen[i] ^= bit;
        }
    }
    let mut gen = 0u64;
    while gen < generations {
        println!("GEN \n{gen}\n: ");
        let mut row_hash = 0u64;
        for col in 0..=30usize {
            let cell = cur_gen[col];
            if cell == 1 {
                println!("#");
            } else {
                println!(".");
            }
            row_hash ^= rotl64(u64::from(cell), col as u32);
            let left_idx = if col == 0 { width - 1 } else { col as u64 - 1 };
            let right_idx = if col as u64 == width - 1 { 0 } else { col as u64 + 1 };
            next_gen[col] = rule30_cell(cur_gen[left_idx as usize], cell, cur_gen[right_idx as usize]);
        }
        println!(" | HASH=\n{row_hash}\n\n");
        checksums[gen as usize] = row_hash;
        cur_gen = next_gen;
        gen += 1;
    }
    let mut final_digest = 0u64;
    let decay: i64 = -3;
    for g in 0..=7usize {
        let weighted = checksums[g].wrapping_add(decay as u64);
        final_digest = rotl64(final_digest, 5) ^ weighted;
    }
    println!("=== Final Kernel Boot Digest: \n{final_digest}\n ===");
}

// Independent Rust equivalent of examples/algorithms/tiny-cpu.html.
fn main() {
    let code: [u64; 9] = [4101, 4352, 4609, 8448, 12320, 24579, 20736, 17152, 0];
    let length = 9u64;
    let mut regs = [0u64; 4];
    let mut mem = [0u64; 16];
    let mut pc = 0u64;
    let mut steps = 0u64;
    let mut status = 4u64;
    for _ in 0..64 {
        if pc >= length {
            status = 1;
            break;
        }
        let word = code[pc as usize];
        pc += 1;
        steps += 1;
        if word > 65535 {
            status = 2;
            break;
        }
        let op = word >> 12;
        let a = ((word >> 8) & 15) as usize;
        let b = ((word >> 4) & 15) as usize;
        let imm = (word & 255) as usize;
        if op == 0 {
            status = if word == 0 { 0 } else { 2 };
            break;
        }
        if op > 7 {
            status = 2;
            break;
        }
        if a >= 4 {
            status = 3;
            break;
        }
        if op == 2 || op == 3 || op == 7 {
            if b >= 4 || (word & 15) != 0 {
                status = 3;
                break;
            }
        }
        if op == 4 || op == 5 {
            if imm >= 16 {
                status = 3;
                break;
            }
        }
        if op == 6 && imm as u64 >= length {
            status = 3;
            break;
        }
        match op {
            1 => regs[a] = imm as u64,
            2 => regs[a] = regs[a].wrapping_add(regs[b]),
            3 => regs[a] = regs[a].wrapping_sub(regs[b]),
            4 => regs[a] = mem[imm],
            5 => mem[imm] = regs[a],
            6 => {
                if regs[a] != 0 {
                    pc = imm as u64;
                }
            }
            7 => regs[a] ^= regs[b],
            _ => {}
        }
    }
    println!("{status}\n{steps}\n{pc}");
    for r in regs {
        println!("{r}");
    }
    for m in mem {
        println!("{m}");
    }
}

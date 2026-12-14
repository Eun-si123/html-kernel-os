// Independent C++ equivalent of examples/algorithms/tiny-cpu.html.
// A bounded 8-opcode 16-bit VM: nine words, four registers, sixteen cells.
#include <cstdint>
#include <cstdio>

int main() {
    uint64_t code[9] = {4101, 4352, 4609, 8448, 12320, 24579, 20736, 17152, 0};
    uint64_t length = 9;
    uint64_t regs[4] = {};
    uint64_t mem[16] = {};
    uint64_t pc = 0;
    uint64_t steps = 0;
    uint64_t status = 4;
    for (int tick = 0; tick < 64; ++tick) {
        if (pc >= length) {
            status = 1;
            break;
        }
        uint64_t word = code[pc];
        pc = pc + 1;
        steps = steps + 1;
        if (word > 65535) {
            status = 2;
            break;
        }
        uint64_t op = word >> 12;
        uint64_t a = (word >> 8) & 15;
        uint64_t b = (word >> 4) & 15;
        uint64_t imm = word & 255;
        if (op == 0) {
            if (word == 0) {
                status = 0;
            } else {
                status = 2;
            }
            break;
        }
        if (op > 7) {
            status = 2;
            break;
        }
        if (a >= 4) {
            status = 3;
            break;
        }
        if (op == 2 || op == 3 || op == 7) {
            if (b >= 4 || (word & 15) != 0) {
                status = 3;
                break;
            }
        }
        if (op == 4 || op == 5) {
            if (imm >= 16) {
                status = 3;
                break;
            }
        }
        if (op == 6 && imm >= length) {
            status = 3;
            break;
        }
        switch (op) {
            case 1:
                regs[a] = imm;
                break;
            case 2:
                regs[a] = regs[a] + regs[b];
                break;
            case 3:
                regs[a] = regs[a] - regs[b];
                break;
            case 4:
                regs[a] = mem[imm];
                break;
            case 5:
                mem[imm] = regs[a];
                break;
            case 6:
                if (regs[a] != 0) pc = imm;
                break;
            case 7:
                regs[a] = regs[a] ^ regs[b];
                break;
            default:
                break;
        }
    }
    std::printf("%llu\n%llu\n%llu\n", static_cast<unsigned long long>(status),
                static_cast<unsigned long long>(steps), static_cast<unsigned long long>(pc));
    for (uint64_t i = 0; i <= 3; ++i) std::printf("%llu\n", static_cast<unsigned long long>(regs[i]));
    for (uint64_t i = 0; i <= 15; ++i) std::printf("%llu\n", static_cast<unsigned long long>(mem[i]));
    return 0;
}

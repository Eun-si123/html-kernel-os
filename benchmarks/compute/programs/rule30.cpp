// Independent C++ equivalent of examples/algorithms/rule30.html.
// Rule 30 automaton, 31 cells wide, eight generations, LCG seeding and a
// rotated checksum digest. Wrapping u64 arithmetic matches HTMLK semantics.
#include <cstdint>
#include <cstdio>

namespace {
uint64_t lcg_step(uint64_t seed) {
    uint64_t mult = 6364136223846793005ULL;
    uint64_t inc = 1442695040888963407ULL;
    return seed * mult + inc;
}
uint32_t rule30_cell(uint32_t left, uint32_t center, uint32_t right) {
    uint32_t pattern = (left << 2) | (center << 1) | right;
    if (pattern == 1 || pattern == 2 || pattern == 3 || pattern == 4) return 1;
    return 0;
}
uint64_t rotl64(uint64_t val, uint32_t shift) {
    uint32_t s = shift % 64;
    if (s == 0) return val;
    uint32_t inv = 64 - s;
    return (val << static_cast<uint64_t>(s)) | (val >> static_cast<uint64_t>(inv));
}
}  // namespace

int main() {
    std::printf("=== HTMLK x86_64 Kernel Boot: Rule 30 Entropy Engine ===\n");
    uint64_t width = 31;
    uint64_t generations = 8;
    uint64_t seed = 1337;
    uint32_t cur_gen[31] = {};
    uint32_t next_gen[31] = {};
    uint64_t checksums[8] = {};
    cur_gen[15] = 1;
    for (uint64_t i = 0; i <= 30; ++i) {
        seed = lcg_step(seed);
        if ((seed & 7) == 0) {
            uint32_t bit = static_cast<uint32_t>(seed >> 63);
            cur_gen[i] = cur_gen[i] ^ bit;
        }
    }
    uint64_t gen = 0;
    while (gen < generations) {
        std::printf("GEN \n%llu\n: \n", static_cast<unsigned long long>(gen));
        uint64_t row_hash = 0;
        for (uint64_t col = 0; col <= 30; ++col) {
            uint32_t cell = cur_gen[col];
            if (cell == 1) {
                std::printf("#\n");
            } else {
                std::printf(".\n");
            }
            uint64_t shifted = rotl64(static_cast<uint64_t>(cell), static_cast<uint32_t>(col));
            row_hash = row_hash ^ shifted;
            uint64_t left_idx = 0;
            if (col == 0) {
                left_idx = width - 1;
            } else {
                left_idx = col - 1;
            }
            uint64_t right_idx = 0;
            if (col == width - 1) {
                right_idx = 0;
            } else {
                right_idx = col + 1;
            }
            uint32_t next_val = rule30_cell(cur_gen[left_idx], cell, cur_gen[right_idx]);
            next_gen[col] = next_val;
        }
        std::printf(" | HASH=\n%llu\n\n\n", static_cast<unsigned long long>(row_hash));
        checksums[gen] = row_hash;
        for (uint64_t k = 0; k <= 30; ++k) cur_gen[k] = next_gen[k];
        gen = gen + 1;
    }
    uint64_t final_digest = 0;
    int64_t decay = -3;
    for (uint64_t g = 0; g <= 7; ++g) {
        uint64_t weighted = checksums[g] + static_cast<uint64_t>(decay);
        final_digest = rotl64(final_digest, 5) ^ weighted;
    }
    std::printf("=== Final Kernel Boot Digest: \n%llu\n ===\n", static_cast<unsigned long long>(final_digest));
    return 0;
}

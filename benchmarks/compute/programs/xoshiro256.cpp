// Independent C++ equivalent of examples/algorithms/xoshiro256.html.
// 256 draws of the example's xoshiro256** variant, histogram, popcount and
// a paired 2D Monte Carlo estimate, all with u64 wraparound semantics.
#include <cstdint>
#include <cstdio>

namespace {
uint64_t rotl64(uint64_t x, uint64_t k) {
    uint64_t s = k % 64;
    if (s == 0) return x;
    uint64_t inv = 64 - s;
    return (x << s) | (x >> inv);
}
uint64_t splitmix64_next(uint64_t state) { return state + UINT64_C(11400714819323198485); }
uint64_t splitmix64_mix(uint64_t z) {
    uint64_t z1 = (z ^ (z >> 30)) * UINT64_C(13787848793156543929);
    uint64_t z2 = (z1 ^ (z1 >> 27)) * UINT64_C(10723151780598845931);
    return z2 ^ (z2 >> 31);
}
uint64_t xoshiro_out(uint64_t s1) { return rotl64(s1 * 5, 7) * 9; }
uint64_t popcount64(uint64_t x) {
    uint64_t a = x - ((x >> 1) & UINT64_C(6148914691236517205));
    uint64_t b = (a & UINT64_C(3689348814741910323)) + ((a >> 2) & UINT64_C(3689348814741910323));
    uint64_t c = (b + (b >> 4)) & UINT64_C(1085102592571150095);
    return (c * UINT64_C(72340172838076673)) >> 56;
}
}  // namespace

int main() {
    std::printf("=== HTMLK Xoshiro256** PRNG & Monte Carlo Verification ===\n");
    uint64_t seed = 20261212;
    uint64_t sm = seed;
    sm = splitmix64_next(sm);
    uint64_t s0 = splitmix64_mix(sm);
    sm = splitmix64_next(sm);
    uint64_t s1 = splitmix64_mix(sm);
    sm = splitmix64_next(sm);
    uint64_t s2 = splitmix64_mix(sm);
    sm = splitmix64_next(sm);
    uint64_t s3 = splitmix64_mix(sm);
    std::printf("Seed: \n%llu\n", static_cast<unsigned long long>(seed));
    uint64_t samples[64] = {};
    uint64_t bins[8] = {};
    uint64_t mc_counts[2] = {0, 0};
    uint64_t min_val = UINT64_C(18446744073709551615);
    uint64_t max_val = 0;
    uint64_t sum_hi = 0;
    uint64_t sum_lo = 0;
    uint64_t total_ones = 0;
    uint64_t total_draws = 0;
    uint64_t prev_r = 0;
    for (int round = 0; round < 4; ++round) {
        for (uint64_t i = 0; i <= 63; ++i) {
            uint64_t r = xoshiro_out(s1);
            uint64_t ns0 = s0 ^ (s3 ^ s1);
            uint64_t ns1 = s1 ^ (s2 ^ s0);
            uint64_t ns2 = (s2 ^ s0) ^ (s1 << 17);
            uint64_t ns3 = rotl64(s3 ^ s1, 45);
            s0 = ns0;
            s1 = ns1;
            s2 = ns2;
            s3 = ns3;
            if (total_draws < 64) samples[total_draws] = r;
            if (r < min_val) min_val = r;
            if (r > max_val) max_val = r;
            uint64_t new_lo = sum_lo + r;
            if (new_lo < sum_lo) sum_hi = sum_hi + 1;
            sum_lo = new_lo;
            uint64_t bin_idx = r >> 61;
            bins[bin_idx] = bins[bin_idx] + 1;
            total_ones = total_ones + popcount64(r);
            if ((total_draws % 2) == 1) {
                uint64_t px = prev_r >> 48;
                uint64_t py = r >> 48;
                uint64_t dist_sq = (px * px) + (py * py);
                if (dist_sq <= 4294836225) {
                    mc_counts[1] = mc_counts[1] + 1;
                } else {
                    mc_counts[0] = mc_counts[0] + 1;
                }
            }
            prev_r = r;
            total_draws = total_draws + 1;
        }
    }
    std::printf("--- First 8 Generated u64 Values ---\n");
    for (uint64_t k = 0; k <= 7; ++k) std::printf("%llu\n", static_cast<unsigned long long>(samples[k]));
    uint64_t mean_u64 = (sum_hi << 56) | (sum_lo >> 8);
    std::printf("--- Summary Statistics (N = 256) ---\nMin u64: \n%llu\nMax u64: \n%llu\n"
                "Exact Mean u64: \n%llu\nTotal 1-bits (out of 16384): \n%llu\n"
                "--- 8-Bin Uniformity Histogram (Expected ~32 each) ---\n",
                static_cast<unsigned long long>(min_val), static_cast<unsigned long long>(max_val),
                static_cast<unsigned long long>(mean_u64), static_cast<unsigned long long>(total_ones));
    for (uint64_t b = 0; b <= 7; ++b) std::printf("%llu\n", static_cast<unsigned long long>(bins[b]));
    uint64_t mc_pairs = mc_counts[0] + mc_counts[1];
    uint64_t pi_x10000 = (mc_counts[1] * 40000) / mc_pairs;
    std::printf("--- Monte Carlo Pi Estimation (128 2D Pairs) ---\nInside Quarter-Circle: \n%llu\n"
                "Estimated Pi * 10000 (Ideal ~31416): \n%llu\n",
                static_cast<unsigned long long>(mc_counts[1]), static_cast<unsigned long long>(pi_x10000));
    return 0;
}

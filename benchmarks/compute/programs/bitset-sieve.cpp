// Independent C++ equivalent of examples/algorithms/bitset-sieve.html.
// Bit 0 and bit 1 start marked composite; two u64 words cover 0..127.
#include <cstdint>
#include <cstdio>

int main() {
    uint64_t limit = 127;
    uint64_t composite[2] = {3, 0};
    for (uint64_t p = 2; p <= 11; ++p) {
        if (p * p <= limit && ((composite[p / 64] >> (p % 64)) & 1) == 0) {
            uint64_t m = p * p;
            while (m <= limit) {
                composite[m / 64] = composite[m / 64] | (UINT64_C(1) << (m % 64));
                m = m + p;
            }
        }
    }
    uint64_t count = 0;
    uint64_t sum = 0;
    for (uint64_t word = 0; word <= 1; ++word) {
        for (uint64_t bit = 0; bit <= 63; ++bit) {
            uint64_t n = word * 64 + bit;
            if (n <= limit && ((composite[word] >> bit) & 1) == 0) {
                std::printf("%llu\n", static_cast<unsigned long long>(n));
                count = count + 1;
                sum = sum + n;
            }
        }
    }
    std::printf("%llu\n%llu\n", static_cast<unsigned long long>(count),
                static_cast<unsigned long long>(sum));
    return 0;
}

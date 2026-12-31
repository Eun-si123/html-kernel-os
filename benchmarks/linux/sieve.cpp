// Independent C++20 reference for benchmarks/linux/sieve.html.
#include <cstdint>
#include <cstdio>
#include <vector>

int main() {
    unsigned long long n = 0;
    if (std::scanf("%llu", &n) != 1) {
        return 1;
    }
    std::vector<std::uint64_t> composite(n / 64 + 1, 0);
    composite[0] = 3;
    for (unsigned long long p = 2; p * p <= n; ++p) {
        if (((composite[p / 64] >> (p % 64)) & 1ULL) == 0) {
            for (unsigned long long m = p * p; m <= n; m += p) {
                composite[m / 64] |= 1ULL << (m % 64);
            }
        }
    }
    unsigned long long count = 0;
    unsigned long long sum = 0;
    for (unsigned long long k = 2; k <= n; ++k) {
        if (((composite[k / 64] >> (k % 64)) & 1ULL) == 0) {
            ++count;
            sum += k;
        }
    }
    std::printf("%llu\n%llu\n", count, sum);
    return 0;
}

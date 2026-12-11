// Independent equivalent of the fixed-seed HTMLK Monte Carlo example.
#include <cstdint>
#include <cstdio>
#include <bit>
int main() {
    uint64_t seed = 20261212, s[4];
    for (auto &v : s) {
        uint64_t z = (seed += UINT64_C(0x9e3779b97f4a7c15));
        z = (z ^ (z >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
        z = (z ^ (z >> 27)) * UINT64_C(0x94d049bb133111eb);
        v = z ^ (z >> 31);
    }
    auto next = [&]() {
        auto r = std::rotl(s[1] * uint64_t{5}, 7) * uint64_t{9};
        auto t = s[1] << 17;
        s[2] ^= s[0]; s[3] ^= s[1]; s[1] ^= s[2]; s[0] ^= s[3];
        s[2] ^= t; s[3] = std::rotl(s[3], 45);
        return r >> 48;
    };
    unsigned inside = 0;
    for (unsigned i = 0; i < 128; ++i) {
        auto x = next(); auto y = next();
        inside += x*x + y*y <= UINT64_C(65535)*65535;
    }
    std::printf("--- Monte Carlo Pi Estimation (128 2D Pairs) ---\nInside Quarter-Circle: \n%u\nEstimated Pi * 10000 (Ideal ~31416): \n%u\n", inside, 40000*inside/128);
}

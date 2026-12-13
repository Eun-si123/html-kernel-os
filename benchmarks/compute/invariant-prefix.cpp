#include <cstdint>
extern "C" uint64_t htmlk_fn_mix(uint64_t x) {
    uint64_t v = x;
    uint64_t bias = (x ^ (x >> 17)) * 5 + 7;
    for (unsigned i = 0; i < 64; ++i) v = (v ^ (v >> 7)) + bias;
    return v;
}

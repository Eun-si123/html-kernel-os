#include <cstdint>
extern "C" uint64_t htmlk_fn_mix(uint64_t v) {
    uint64_t a[64];
    for (unsigned i = 0; i < 64; ++i) {
        a[i] = (v ^ (v >> 17)) * 3 + i;
        v = v * 5 + 1;
    }
    uint64_t j = v % 64;
    for (unsigned r = 0; r < 64; ++r) {
        uint64_t t = a[j];
        v = t ^ (t >> 7);
        a[j] = v + 1;
        j = j + ((v & 7) + 1);
        if (j >= 64) j -= 64;
    }
    return v;
}

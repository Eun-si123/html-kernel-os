#include <cstdint>
extern "C" uint64_t htmlk_fn_mix(uint64_t v) {
    uint64_t a[4] = {v, v ^ UINT64_C(0x9e3779b97f4a7c15), 0, 0};
    for (unsigned i = 0; i < 64; ++i) {
        a[2] = a[0] + a[1];
        a[3] = a[2] ^ (a[1] >> 7);
        a[0] = a[3] * 3;
        a[1] = a[2] ^ (a[0] >> 11);
    }
    return a[0] ^ a[1];
}

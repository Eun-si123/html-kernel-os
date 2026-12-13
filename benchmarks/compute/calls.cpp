#include <cstdint>
static uint64_t step(uint64_t a, uint64_t b) {
    return (a ^ b) * 3 + UINT64_C(0x9e3779b97f4a7c15);
}
extern "C" uint64_t htmlk_fn_mix(uint64_t v) {
    for (unsigned i = 0; i < 64; ++i) v = step(v, v >> 17);
    return v;
}

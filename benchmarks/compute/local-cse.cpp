#include <cstdint>
extern "C" uint64_t htmlk_fn_mix(uint64_t v) {
    for (unsigned i = 0; i < 64; ++i) v = 6 * (v ^ (v >> 7)) + 1;
    return v;
}

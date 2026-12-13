#include <cstdint>
extern "C" uint64_t htmlk_fn_mix(uint64_t v) {
    for (unsigned i = 0; i < 64; ++i) v = (v ^ (v >> 7)) * 3 + 1;
    return v;
}

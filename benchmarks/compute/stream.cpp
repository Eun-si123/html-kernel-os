#include <cstdint>
extern "C" uint64_t htmlk_fn_mix(uint64_t v) {
    uint8_t buf[1024];
    for (unsigned i = 0; i < 1024; ++i) {
        buf[i] = static_cast<uint8_t>((v ^ (v >> 7)) + i);
        v = v * 5 + 1;
    }
    uint64_t s = 0;
    for (unsigned r = 0; r < 8; ++r)
        for (unsigned k = 0; k < 1024; ++k) s += buf[k];
    return s ^ v;
}

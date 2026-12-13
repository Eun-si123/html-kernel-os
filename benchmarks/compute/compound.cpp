#include <cstdint>
extern "C" uint64_t htmlk_fn_mix(uint64_t v) {
    for (unsigned i = 0; i < 64; ++i) {
        if (((v & 1) == 0 && (v & 6) != 0) || (v & 8) == 0)
            v = (v >> 1) ^ UINT64_C(0x9e3779b97f4a7c15);
        else v = 3 * v + 1;
    }
    return v;
}

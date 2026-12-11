#include <cstdint>
extern "C" uint64_t htmlk_fn_mix(uint64_t v) {
    for (unsigned i = 0; i < 64; ++i) {
        v = (v ^ (v >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
        v = (v ^ (v >> 27)) * UINT64_C(0x94d049bb133111eb);
        v = (v ^ (v >> 31)) + UINT64_C(0x9e3779b97f4a7c15);
    }
    return v;
}

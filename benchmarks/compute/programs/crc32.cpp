// Independent C++ equivalent of examples/algorithms/crc32.html.
// Reflected CRC-32/ISO-HDLC over the literal ASCII check string "123456789".
#include <cstdint>
#include <cstdio>

namespace {
uint32_t crc32_byte(uint32_t crc, uint32_t octet) {
    uint32_t state = crc ^ octet;
    for (int k = 0; k < 8; ++k) {
        if ((state & 1) == 1) {
            state = (state >> 1) ^ 0xEDB88320u;
        } else {
            state = state >> 1;
        }
    }
    return state;
}
}  // namespace

int main() {
    uint32_t data[9] = {49, 50, 51, 52, 53, 54, 55, 56, 57};
    uint64_t length = 9;
    uint32_t crc = 0xFFFFFFFFu;
    uint64_t i = 0;
    while (i < length) {
        crc = crc32_byte(crc, data[i]);
        i = i + 1;
    }
    std::printf("%lu\n", static_cast<unsigned long>(crc ^ 0xFFFFFFFFu));
    return 0;
}

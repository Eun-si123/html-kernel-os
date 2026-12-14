// Independent C++ equivalent of examples/algorithms/rle-roundtrip.html.
// Encode eight u32 bytes as (value, count) runs and decode them back.
#include <cstdint>
#include <cstdio>

int main() {
    uint32_t input[8] = {65, 65, 65, 66, 66, 0, 255, 255};
    uint64_t length = 8;
    uint32_t values[32] = {};
    uint64_t counts[32] = {};
    uint32_t decoded[32] = {};
    uint64_t runs = 0;
    uint64_t i = 0;
    while (i < length) {
        uint32_t octet = input[i];
        if (runs == 0) {
            values[0] = octet;
            counts[0] = 1;
            runs = 1;
        } else {
            uint64_t last = runs - 1;
            if (values[last] == octet) {
                counts[last] = counts[last] + 1;
            } else {
                values[runs] = octet;
                counts[runs] = 1;
                runs = runs + 1;
            }
        }
        i = i + 1;
    }
    std::printf("%llu\n", static_cast<unsigned long long>(runs));
    uint64_t r = 0;
    uint64_t written = 0;
    while (r < runs) {
        std::printf("%lu\n%llu\n", static_cast<unsigned long>(values[r]),
                    static_cast<unsigned long long>(counts[r]));
        uint64_t j = 0;
        while (j < counts[r]) {
            decoded[written] = values[r];
            written = written + 1;
            j = j + 1;
        }
        r = r + 1;
    }
    std::printf("%llu\n", static_cast<unsigned long long>(written));
    uint64_t k = 0;
    while (k < written) {
        std::printf("%lu\n", static_cast<unsigned long>(decoded[k]));
        k = k + 1;
    }
    return 0;
}

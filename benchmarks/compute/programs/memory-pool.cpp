// Independent C++ equivalent of examples/algorithms/memory-pool.html.
// Eight fixed slots; a handle is generation * 8 + slot, so stale handles fail.
#include <cstdint>
#include <cstdio>

int main() {
    uint64_t ops[10] = {1, 1, 3, 2, 2, 1, 3, 3, 4, 3};
    uint64_t args[10] = {0, 0, 8, 8, 8, 0, 8, 16, 16, 16};
    uint64_t values[10] = {11, 22, 0, 0, 0, 33, 0, 0, 44, 0};
    uint64_t length = 10;
    uint64_t live[8] = {};
    uint64_t generation[8] = {};
    uint64_t data[8] = {};
    uint64_t size = 0;
    uint64_t p = 0;
    while (p < length) {
        uint64_t op = ops[p];
        uint64_t arg = args[p];
        uint64_t status = 3;
        uint64_t result = 0;
        if (op == 1) {
            status = 2;
            for (uint64_t i = 0; i <= 7; ++i) {
                if (live[i] == 0 && generation[i] < UINT64_C(2305843009213693951)) {
                    generation[i] = generation[i] + 1;
                    live[i] = 1;
                    data[i] = values[p];
                    result = generation[i] * 8 + i;
                    size = size + 1;
                    status = 0;
                    break;
                }
            }
        } else if (op == 2 || op == 3 || op == 4) {
            uint64_t slot = arg & 7;
            status = 1;
            if (live[slot] == 1 && generation[slot] == arg / 8) {
                switch (op) {
                    case 2:
                        live[slot] = 0;
                        data[slot] = 0;
                        size = size - 1;
                        break;
                    case 3:
                        result = data[slot];
                        break;
                    case 4:
                        data[slot] = values[p];
                        break;
                    default:
                        break;
                }
                status = 0;
            }
        }
        std::printf("%llu\n%llu\n", static_cast<unsigned long long>(status),
                    static_cast<unsigned long long>(result));
        p = p + 1;
    }
    std::printf("%llu\n", static_cast<unsigned long long>(size));
    for (uint64_t i = 0; i <= 7; ++i) {
        std::printf("%llu\n%llu\n%llu\n", static_cast<unsigned long long>(live[i]),
                    static_cast<unsigned long long>(generation[i]),
                    static_cast<unsigned long long>(data[i]));
    }
    return 0;
}

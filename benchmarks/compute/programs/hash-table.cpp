// Independent C++ equivalent of examples/algorithms/hash-table.html.
// Linear-probing hash table with a separate occupancy array.
#include <cstdint>
#include <cstdio>

int main() {
    uint64_t ops[7] = {1, 1, 1, 2, 1, 2, 2};
    uint64_t keys[7] = {0, 8, 16, 8, 8, 8, 24};
    uint64_t values[7] = {10, 20, 30, 0, 99, 0, 0};
    uint64_t length = 7;
    uint64_t used[8] = {};
    uint64_t table_keys[8] = {};
    uint64_t table_values[8] = {};
    uint64_t size = 0;
    uint64_t p = 0;
    while (p < length) {
        uint64_t op = ops[p];
        uint64_t key = keys[p];
        uint64_t slot = key & 7;
        uint64_t status = 2;
        uint64_t result = 0;
        if (op == 1 || op == 2) {
            for (int attempt = 0; attempt < 8; ++attempt) {
                if (used[slot] == 0) {
                    if (op == 1) {
                        used[slot] = 1;
                        table_keys[slot] = key;
                        table_values[slot] = values[p];
                        size = size + 1;
                        status = 0;
                    } else {
                        status = 1;
                    }
                    break;
                }
                if (table_keys[slot] == key) {
                    if (op == 1) {
                        table_values[slot] = values[p];
                    } else {
                        result = table_values[slot];
                    }
                    status = 0;
                    break;
                }
                slot = (slot + 1) & 7;
            }
            if (op == 2 && status == 2) status = 1;
        } else {
            status = 3;
        }
        std::printf("%llu\n%llu\n", static_cast<unsigned long long>(status),
                    static_cast<unsigned long long>(result));
        p = p + 1;
    }
    std::printf("%llu\n", static_cast<unsigned long long>(size));
    return 0;
}

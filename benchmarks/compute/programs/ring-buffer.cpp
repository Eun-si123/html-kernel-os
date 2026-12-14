// Independent C++ equivalent of examples/algorithms/ring-buffer.html.
// Non-overwriting eight-slot FIFO: push, pop, and drain at the end.
#include <cstdint>
#include <cstdio>

int main() {
    uint64_t ops[7] = {1, 1, 2, 1, 2, 2, 2};
    uint64_t values[7] = {10, 20, 0, 30, 0, 0, 0};
    uint64_t length = 7;
    uint64_t buffer[8] = {};
    uint64_t head = 0;
    uint64_t tail = 0;
    uint64_t size = 0;
    uint64_t p = 0;
    while (p < length) {
        uint64_t status = 3;
        uint64_t result = 0;
        switch (ops[p]) {
            case 1:
                if (size == 8) {
                    status = 2;
                } else {
                    buffer[tail] = values[p];
                    tail = (tail + 1) & 7;
                    size = size + 1;
                    status = 0;
                }
                break;
            case 2:
                if (size == 0) {
                    status = 1;
                } else {
                    result = buffer[head];
                    head = (head + 1) & 7;
                    size = size - 1;
                    status = 0;
                }
                break;
            default:
                break;
        }
        std::printf("%llu\n%llu\n", static_cast<unsigned long long>(status),
                    static_cast<unsigned long long>(result));
        p = p + 1;
    }
    std::printf("%llu\n", static_cast<unsigned long long>(size));
    while (size > 0) {
        std::printf("%llu\n", static_cast<unsigned long long>(buffer[head]));
        head = (head + 1) & 7;
        size = size - 1;
    }
    return 0;
}

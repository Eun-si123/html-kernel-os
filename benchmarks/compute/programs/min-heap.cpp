// Independent C++ equivalent of examples/algorithms/min-heap.html.
// Binary min-heap: sift-up insertion of eight keys, then extract all.
#include <cstdint>
#include <cstdio>

int main() {
    uint64_t input[8] = {9, 0, 5, 3, 5, UINT64_C(18446744073709551615), 2, 1};
    uint64_t length = 8;
    uint64_t heap[16] = {};
    uint64_t size = 0;
    uint64_t p = 0;
    while (p < length) {
        uint64_t key = input[p];
        uint64_t i = size;
        size = size + 1;
        while (i > 0) {
            uint64_t parent = (i - 1) / 2;
            if (heap[parent] <= key) break;
            heap[i] = heap[parent];
            i = parent;
        }
        heap[i] = key;
        p = p + 1;
    }
    std::printf("%llu\n", static_cast<unsigned long long>(size));
    while (size > 0) {
        std::printf("%llu\n", static_cast<unsigned long long>(heap[0]));
        size = size - 1;
        if (size > 0) {
            uint64_t key = heap[size];
            uint64_t i = 0;
            for (;;) {
                uint64_t child = 2 * i + 1;
                if (child >= size) break;
                if (child + 1 < size && heap[child + 1] < heap[child]) child = child + 1;
                if (heap[child] >= key) break;
                heap[i] = heap[child];
                i = child;
            }
            heap[i] = key;
        }
    }
    std::printf("%llu\n", static_cast<unsigned long long>(size));
    return 0;
}

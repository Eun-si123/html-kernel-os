// Independent C++ equivalent of examples/algorithms/sort-search.html.
// Stable insertion sort on eight u64 values, then four lower-bound queries.
#include <cstdint>
#include <cstdio>

int main() {
    uint64_t items[8] = {9, 0, 5, 3, 5, UINT64_C(18446744073709551615), 2, 1};
    uint64_t length = 8;
    uint64_t queries[4] = {0, 5, 6, UINT64_C(18446744073709551615)};
    uint64_t query_count = 4;
    uint64_t i = 1;
    while (i < length) {
        uint64_t key = items[i];
        uint64_t j = i;
        while (j > 0) {
            if (items[j - 1] <= key) break;
            items[j] = items[j - 1];
            j = j - 1;
        }
        items[j] = key;
        i = i + 1;
    }
    uint64_t p = 0;
    while (p < length) {
        std::printf("%llu\n", static_cast<unsigned long long>(items[p]));
        p = p + 1;
    }
    uint64_t q = 0;
    while (q < query_count) {
        uint64_t needle = queries[q];
        uint64_t lo = 0;
        uint64_t hi = length;
        while (lo < hi) {
            uint64_t mid = lo + (hi - lo) / 2;
            if (items[mid] < needle) {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        uint64_t found = length;
        if (lo < length && items[lo] == needle) found = lo;
        std::printf("%llu\n", static_cast<unsigned long long>(found));
        q = q + 1;
    }
    return 0;
}

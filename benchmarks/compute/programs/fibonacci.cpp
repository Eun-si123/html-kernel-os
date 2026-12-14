// Independent C++ equivalent of examples/algorithms/fibonacci.html.
// Same fixed program: ten u64 terms, then the sum of the even ones.
#include <cstdint>
#include <cstdio>

namespace {
uint64_t is_even(uint64_t n) { return (n % 2) == 0 ? 1u : 0u; }
}  // namespace

int main() {
    std::printf("HTMLK Native x86-64 Demo: Fibonacci\n");
    uint64_t fib[10];
    fib[0] = 0;
    fib[1] = 1;
    uint64_t i = 2;
    while (i < 10) {
        fib[i] = fib[i - 1] + fib[i - 2];
        i = i + 1;
    }
    uint64_t even_sum = 0;
    uint64_t j = 0;
    while (j < 10) {
        std::printf("%llu\n", static_cast<unsigned long long>(fib[j]));
        if (is_even(fib[j]) == 1) even_sum = even_sum + fib[j];
        j = j + 1;
    }
    std::printf("Even sum:\n%llu\n", static_cast<unsigned long long>(even_sum));
    return 0;
}

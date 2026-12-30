// Independent C++20 reference for benchmarks/linux/fizzbuzz.html.
#include <cstdio>

int main() {
    for (unsigned long long i = 1; i <= 1000000; ++i) {
        if (i % 15 == 0) std::fputs("FizzBuzz\n", stdout);
        else if (i % 3 == 0) std::fputs("Fizz\n", stdout);
        else if (i % 5 == 0) std::fputs("Buzz\n", stdout);
        else std::printf("%llu\n", i);
    }
    return 0;
}

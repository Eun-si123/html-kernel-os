// Independent C++20 reference for benchmarks/linux/bytes-upper-loop.html.
#include <cstdio>

int main() {
    static unsigned char text[65536];
    for (unsigned long long round = 0; round < 64; ++round) {
        for (unsigned long long i = 0; i < 65536; ++i) {
            text[i] = static_cast<unsigned char>(97 + (i % 26));
        }
        for (unsigned long long j = 0; j < 65536; ++j) {
            text[j] = static_cast<unsigned char>(text[j] - 32);
        }
    }
    std::printf("%llu\n", static_cast<unsigned long long>(text[0]));
    std::printf("%llu\n", static_cast<unsigned long long>(text[65535]));
    return 0;
}

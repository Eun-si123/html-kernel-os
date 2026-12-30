// Independent C++20 reference for benchmarks/linux/wordcount.html.
#include <cstdio>

int main() {
    unsigned long long words = 0;
    unsigned long long chars = 0;
    bool in_word = false;
    int c;
    while ((c = std::getchar()) != EOF) {
        if (c == ' ' || c == '\n' || c == '\t' || c == '\r' || c == '\v' || c == '\f') {
            in_word = false;
        } else {
            chars += 1;
            if (!in_word) {
                words += 1;
                in_word = true;
            }
        }
    }
    std::printf("%llu\n%llu\n", words, chars);
    return 0;
}

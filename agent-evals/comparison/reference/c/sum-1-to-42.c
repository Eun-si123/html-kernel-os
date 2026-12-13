#include <stdio.h>

int main(void) {
    unsigned long long total = 0;
    for (int i = 1; i <= 42; i++) {
        total += (unsigned long long)i;
    }
    printf("%llu\n", total);
    return 0;
}

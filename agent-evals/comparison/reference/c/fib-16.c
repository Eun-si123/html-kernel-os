#include <stdio.h>

int main(void) {
    unsigned long long a = 1, b = 0;
    for (int i = 0; i < 16; i++) {
        printf("%llu\n", a);
        unsigned long long next = a + b;
        b = a;
        a = next;
    }
    return 0;
}

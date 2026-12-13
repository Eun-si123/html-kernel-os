#include <stdio.h>

int main(void) {
    unsigned long long a[8] = {7, 3, 9, 1, 4, 8, 2, 6};
    for (int i = 0; i < 8; i++) {
        for (int j = 0; j < 7; j++) {
            if (a[j] > a[j + 1]) {
                unsigned long long t = a[j];
                a[j] = a[j + 1];
                a[j + 1] = t;
            }
        }
    }
    for (int i = 0; i < 8; i++) {
        printf("%llu\n", a[i]);
    }
    return 0;
}

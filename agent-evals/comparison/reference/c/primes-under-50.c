#include <stdio.h>

int main(void) {
    unsigned long long count = 0, largest = 0;
    for (int n = 2; n < 50; n++) {
        int flag = 1;
        for (int d = 2; d <= 7; d++) {
            if (d < n && n % d == 0) {
                flag = 0;
            }
        }
        if (flag) {
            count++;
            largest = (unsigned long long)n;
        }
    }
    printf("%llu\n%llu\n", count, largest);
    return 0;
}

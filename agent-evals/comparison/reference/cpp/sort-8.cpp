#include <iostream>
#include <array>

int main() {
    std::array<unsigned long long, 8> a{7, 3, 9, 1, 4, 8, 2, 6};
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
        std::cout << a[i] << "\n";
    }
    return 0;
}

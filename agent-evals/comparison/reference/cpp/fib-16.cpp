#include <iostream>

int main() {
    unsigned long long a = 1, b = 0;
    for (int i = 0; i < 16; i++) {
        std::cout << a << "\n";
        unsigned long long next = a + b;
        b = a;
        a = next;
    }
    return 0;
}

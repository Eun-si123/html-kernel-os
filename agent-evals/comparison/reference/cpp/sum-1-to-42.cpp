#include <iostream>

int main() {
    unsigned long long total = 0;
    for (int i = 1; i <= 42; i++) {
        total += static_cast<unsigned long long>(i);
    }
    std::cout << total << "\n";
    return 0;
}

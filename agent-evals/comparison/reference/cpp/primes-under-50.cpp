#include <iostream>

int main() {
    unsigned long long count = 0, largest = 0;
    for (int n = 2; n < 50; n++) {
        bool flag = true;
        for (int d = 2; d <= 7; d++) {
            if (d < n && n % d == 0) {
                flag = false;
            }
        }
        if (flag) {
            count++;
            largest = static_cast<unsigned long long>(n);
        }
    }
    std::cout << count << "\n" << largest << "\n";
    return 0;
}

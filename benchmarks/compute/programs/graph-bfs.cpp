// Independent C++ equivalent of examples/algorithms/graph-bfs.html.
// Breadth-first distances from vertex 0 over an eight-vertex bit-mask graph.
#include <cstdint>
#include <cstdio>

int main() {
    uint64_t edges[8] = {6, 8, 24, 32, 32, 64, 0, 0};
    uint64_t start = 0;
    uint64_t dist[8] = {8, 8, 8, 8, 8, 8, 8, 8};
    uint64_t queue[8] = {};
    uint64_t head = 0;
    uint64_t tail = 1;
    queue[0] = start;
    dist[start] = 0;
    while (head < tail) {
        uint64_t u = queue[head];
        head = head + 1;
        for (uint64_t v = 0; v <= 7; ++v) {
            if (((edges[u] >> v) & 1) != 0 && dist[v] == 8) {
                dist[v] = dist[u] + 1;
                queue[tail] = v;
                tail = tail + 1;
            }
        }
    }
    std::printf("%llu\n", static_cast<unsigned long long>(tail));
    for (uint64_t i = 0; i <= 7; ++i) {
        std::printf("%llu\n", static_cast<unsigned long long>(dist[i]));
    }
    uint64_t i = 0;
    while (i < tail) {
        std::printf("%llu\n", static_cast<unsigned long long>(queue[i]));
        i = i + 1;
    }
    return 0;
}

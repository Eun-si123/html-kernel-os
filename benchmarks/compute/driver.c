#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
extern uint64_t htmlk_fn_mix(uint64_t);
static int parse(const char *s, uint64_t *out) {
    char *end;
    if (!s[0] || s[0] < '0' || s[0] > '9') return 0;
    errno = 0;
    *out = strtoull(s, &end, 10);
    return !errno && !*end;
}
static uint64_t ns(clockid_t clock) {
    struct timespec t;
    if (clock_gettime(clock, &t)) exit(3);
    return (uint64_t)t.tv_sec * UINT64_C(1000000000) + (uint64_t)t.tv_nsec;
}
int main(int argc, char **argv) {
    uint64_t seed, calls;
    if (argc != 3 || !parse(argv[1], &seed) || !parse(argv[2], &calls) || !calls || calls > 200000) return 2;
    uint64_t v = seed;
    uint64_t wall = ns(CLOCK_MONOTONIC_RAW), cpu = ns(CLOCK_PROCESS_CPUTIME_ID);
    for (uint64_t i = 0; i < calls; ++i) v = htmlk_fn_mix(v ^ i);
    cpu = ns(CLOCK_PROCESS_CPUTIME_ID) - cpu;
    wall = ns(CLOCK_MONOTONIC_RAW) - wall;
    printf("%" PRIu64 " %" PRIu64 " %" PRIu64 "\n", v, wall, cpu);
    return 0;
}

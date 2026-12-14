#ifndef HTMLK_CONSOLE_HISTORY_H
#define HTMLK_CONSOLE_HISTORY_H
#include "romfs.h"

/* One synchronous console session. A sequence identifies a completed run,
 * not a live PID. Only the kernel writes these records after user teardown.
 * A zero-initialized history is empty; no dynamic allocation or persistence. */
#define HTMLK_RUN_HISTORY_CAP 8U
enum htmlk_run_result {
    HTMLK_RUN_OK, HTMLK_RUN_NONZERO, HTMLK_RUN_FAULT,
    HTMLK_RUN_SYSCALL, HTMLK_RUN_TIMEOUT, HTMLK_RUN_RESULT_COUNT
};
struct htmlk_run_record {
    uint64_t sequence;
    enum htmlk_run_result result;
    uint8_t exit_code; /* meaningful only for OK/NONZERO */
    char path[HTMLK_ROMFS_MAX_PATH + 1U];
};
struct htmlk_run_history {
    uint64_t total;
    uint64_t counts[HTMLK_RUN_RESULT_COUNT];
    struct htmlk_run_record entries[HTMLK_RUN_HISTORY_CAP];
};
static inline bool htmlk_run_can_start(const struct htmlk_run_history *h) {
    return h != 0 && h->total != UINT64_MAX;
}
static inline unsigned htmlk_run_history_count(const struct htmlk_run_history *h) {
    return h == 0 ? 0U : h->total < HTMLK_RUN_HISTORY_CAP ?
           (unsigned)h->total : HTMLK_RUN_HISTORY_CAP;
}
/* Oldest retained record first. The sequence never wraps; callers must
 * consume this pointer before any append. */
static inline const struct htmlk_run_record *htmlk_run_history_at(
    const struct htmlk_run_history *h, unsigned index) {
    const unsigned count = htmlk_run_history_count(h);
    if (index >= count) return 0;
    return &h->entries[(h->total - count + index) % HTMLK_RUN_HISTORY_CAP];
}
static inline bool htmlk_run_record_append(struct htmlk_run_history *h,
                                          const char *path,
                                          enum htmlk_run_result result,
                                          uint8_t exit_code) {
    if (!htmlk_run_can_start(h) || !htmlk_romfs_path_valid(path) ||
        (unsigned)result >= HTMLK_RUN_RESULT_COUNT ||
        ((result == HTMLK_RUN_NONZERO) != (exit_code != 0))) return false;
    struct htmlk_run_record *record = &h->entries[h->total % HTMLK_RUN_HISTORY_CAP];
    for (unsigned i = 0; i <= HTMLK_ROMFS_MAX_PATH; ++i) record->path[i] = 0;
    for (unsigned i = 0; path[i] != 0; ++i) record->path[i] = path[i];
    record->sequence = h->total + 1;
    record->result = result;
    record->exit_code = exit_code;
    ++h->counts[result];
    ++h->total;
    return true;
}
#endif

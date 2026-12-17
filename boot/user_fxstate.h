#ifndef HTMLK_USER_FXSTATE_H
#define HTMLK_USER_FXSTATE_H
#include <stdbool.h>
#include <stdint.h>

/* Deliberately legacy x87/MMX/SSE only. No XSAVE/AVX, kernel TLS or SMP. */
struct htmlk_fxstate {
    _Alignas(16) uint8_t fx[512];
    uint64_t fs_base,gs_base;
    uint16_t fs,gs;
};
void htmlk_fxstate_reset(struct htmlk_fxstate *state);
void htmlk_fxstate_save(struct htmlk_fxstate *state);
void htmlk_fxstate_restore(const struct htmlk_fxstate *state);
/* Requires FXSAVE/SSE2/FSGSBASE; rejects preexisting OSXSAVE. The caller
 * runs with IRQs disabled and compiles kernel with general-regs-only. */
bool htmlk_fxstate_begin(void);
bool htmlk_fxstate_end(void);
#endif

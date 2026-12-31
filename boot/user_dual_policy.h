#ifndef HTMLK_USER_DUAL_POLICY_H
#define HTMLK_USER_DUAL_POLICY_H
#include <stdbool.h>
#include <stdint.h>

#include "user_fault_policy.h"

/* M5 dual-runtime CPL3 exception classification (header-only, host testable).
 *
 * The dual build does not link user_fault_policy.c, so the classification it
 * shares with the single-user recovery shell is inline. `user_dual.c` still
 * proves the exact hardware frame address on the active task's own kernel
 * stack (or IST2 for #PF), CPL3 selectors, RFLAGS and active private CR3
 * before retiring a task; these predicates only decide which architected
 * CPU exception words are owned user state.
 *
 * No-error-code vectors: #DE (0), #DB (1), #UD (6) and #NM (7) always carry a
 * zero error word; #MF (16) is only reachable when the opt-in per-task FX
 * build clears CR0.TS. #GP (13) is architected with either zero (privileged
 * instruction / non-canonical address), a legacy segment selector or a CPL3
 * `int n` IDT gate index (vector*8 + 2), and must admit all three forms the
 * single-user shell already retires. #PF (14) has its own IST2 frame and
 * error-word mask in user_dual.c. #SS (12) is the real-hardware/KVM vector
 * for a CPL3 non-canonical RSP/RBP stack reference: it shares the #GP
 * RSP0-48 error word / RSP0-40 frame layout but admits error word 0 only
 * (QEMU TCG misreports that fault as #GP(0)). Every other vector or word
 * stays fail-stop. */
static inline bool htmlk_m5_dual_noerr_vector(unsigned vector, bool fxstate) {
    return vector == 0U || vector == 1U || vector == 6U || vector == 7U ||
           (fxstate && vector == 16U);
}

/* True only for an error-code-carrying #GP user word, a CPL3 #SS with error
 * word 0, or a no-error-code vector with error zero. For any other vector
 * the answer is false (fail-stop). */
static inline bool htmlk_m5_dual_fault_error(unsigned vector, uint64_t error,
                                             bool fxstate) {
    if (vector == 13U) return htmlk_m5_gp_user_error_inline(error);
    if (vector == 12U) return htmlk_m5_ss_user_error_inline(error);
    return htmlk_m5_dual_noerr_vector(vector, fxstate) && error == 0U;
}
#endif

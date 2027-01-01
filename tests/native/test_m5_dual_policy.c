/* Host UBSan oracle for the M5 dual-runtime CPL3 exception classification.
 * The dual build does not link user_fault_policy.c; user_dual.c uses the
 * header-inline predicates checked here (#GP/#SS error words and no-error
 * vectors). */
#include "user_dual_policy.h"
#include <assert.h>
#include <stdio.h>
#include <stdint.h>

int main(void) {
    /* Exhaustive vector x error-word matrix for no-error-code vectors, #MF
     * (only in the opt-in FX build) and the #GP architected user words. */
    for (unsigned v = 0; v < 256U; ++v) {
        const bool noerr_base = v == 0U || v == 1U || v == 6U || v == 7U;
        for (unsigned e = 0; e < 256U; ++e) {
            const bool gp = v == 13U && htmlk_m5_gp_user_error_inline((uint64_t)e);
            const bool ss = v == 12U && e == 0U;
            assert(htmlk_m5_dual_noerr_vector(v, false) == noerr_base);
            assert(htmlk_m5_dual_noerr_vector(v, true) ==
                   (noerr_base || v == 16U));
            assert(htmlk_m5_dual_fault_error(v, (uint64_t)e, false) ==
                   (v == 13U ? gp : (v == 12U ? ss : (noerr_base && e == 0U))));
            assert(htmlk_m5_dual_fault_error(v, (uint64_t)e, true) ==
                   (v == 13U ? gp : (v == 12U ? ss :
                                     ((noerr_base || v == 16U) && e == 0U))));
        }
    }
    /* #DE (0) and the trap-class #DB (1) are owned CPL3 vectors: they carry
     * error zero and must be admitted exactly like #UD/#NM. */
    assert(htmlk_m5_dual_fault_error(0U, 0U, false));
    assert(htmlk_m5_dual_fault_error(0U, 0U, true));
    assert(htmlk_m5_dual_fault_error(1U, 0U, false));
    assert(htmlk_m5_dual_fault_error(1U, 0U, true));
    assert(!htmlk_m5_dual_fault_error(0U, 1U, true));
    assert(!htmlk_m5_dual_fault_error(1U, 1U, true));
    assert(!htmlk_m5_dual_fault_error(0U, UINT64_C(0x10000), true));
    assert(!htmlk_m5_dual_fault_error(1U, UINT64_C(0x10000), true));
    /* #MF (16) only with per-task FX state; #NM (7) and #UD (6) always. */
    assert(htmlk_m5_dual_fault_error(6U, 0U, false));
    assert(htmlk_m5_dual_fault_error(7U, 0U, false));
    assert(!htmlk_m5_dual_fault_error(16U, 0U, false));
    assert(htmlk_m5_dual_fault_error(16U, 0U, true));
    assert(!htmlk_m5_dual_fault_error(16U, 1U, true));
    /* #GP (13): error 0, every legacy selector form and all 256 architected
     * CPL3 `int n` IDT gate words (vector*8 + 2). */
    assert(htmlk_m5_dual_fault_error(13U, 0U, false));
    assert(htmlk_m5_dual_fault_error(13U, 0U, true));
    assert(htmlk_m5_dual_fault_error(13U, 0x4U, false)); /* selector 0x4..0x7 */
    assert(htmlk_m5_dual_fault_error(13U, 0x4U, true));
    assert(htmlk_m5_dual_fault_error(13U, 0x8U, false));
    assert(htmlk_m5_dual_fault_error(13U, 0x10U, false)); /* kernel DS */
    assert(htmlk_m5_dual_fault_error(13U, 0x28U, false)); /* selector 0x2b */
    assert(htmlk_m5_dual_fault_error(13U, 0xfff8U, false));
    for (unsigned n = 0; n <= 255U; ++n) {
        const uint64_t idt = (uint64_t)n * 8U + 2U;
        assert(htmlk_m5_dual_fault_error(13U, idt, false));
        assert(htmlk_m5_dual_fault_error(13U, idt, true));
    }
    /* Non-user #GP words stay fail-stop in both builds. */
    const uint64_t fatal_errors[] = {
        1U, 3U, 5U, 6U, 7U, 0x7fbU, 0x802U, 0x10000U, 0x1fffaU,
        UINT64_C(0x8000000000000002), UINT64_C(0xffffffffffffffff),
        UINT64_C(0xfffffffffffffffa)
    };
    for (unsigned i = 0; i < sizeof(fatal_errors) / sizeof(fatal_errors[0]);
         ++i) {
        assert(!htmlk_m5_dual_fault_error(13U, fatal_errors[i], false));
        assert(!htmlk_m5_dual_fault_error(13U, fatal_errors[i], true));
        for (unsigned v = 0; v < 32U; ++v)
            if (v != 13U) assert(!htmlk_m5_dual_fault_error(v, fatal_errors[i], true));
    }
    /* N-1: #SS (12) is the real-hardware/KVM vector for a CPL3 non-canonical
     * RSP/RBP stack reference. It shares #GP's RSP0-48 error word / RSP0-40
     * frame but admits error word 0 only; any nonzero #SS word, including the
     * selector and IDT words #GP admits, stays fail-stop in both builds. */
    assert(htmlk_m5_dual_fault_error(12U, 0U, false));
    assert(htmlk_m5_dual_fault_error(12U, 0U, true));
    assert(htmlk_m5_ss_user_error_inline(0U));
    const uint64_t ss_fatal_errors[] = {
        1U, 2U, 3U, 4U, 5U, 6U, 7U, 0x8U, 0x10U, 0x18U, 0x28U, 0x2bU,
        0x7fbU, 0x802U, 0xfff8U, 0x10000U, 0x1fffaU,
        UINT64_C(0x8000000000000002), UINT64_C(0xffffffffffffffff)
    };
    for (unsigned i = 0; i < sizeof(ss_fatal_errors) / sizeof(ss_fatal_errors[0]);
         ++i) {
        assert(!htmlk_m5_ss_user_error_inline(ss_fatal_errors[i]));
        assert(!htmlk_m5_dual_fault_error(12U, ss_fatal_errors[i], false));
        assert(!htmlk_m5_dual_fault_error(12U, ss_fatal_errors[i], true));
    }
    for (unsigned n = 0; n <= 255U; ++n) {
        const uint64_t idt = (uint64_t)n * 8U + 2U;
        assert(!htmlk_m5_ss_user_error_inline(idt));
        assert(!htmlk_m5_dual_fault_error(12U, idt, false));
        assert(!htmlk_m5_dual_fault_error(12U, idt, true));
    }
    /* Unlisted CPU vectors remain fail-stop even with error zero, in both
     * builds (e.g. #NMI 2, #BP 3 without a DPL3 gate, #OF 4, #BR 5, #DF 8,
     * #TS 10, #NP 11, #PF 14 is handled by the separate IST2 gate,
     * #AC 17, #XM 19, #CP 21). */
    const unsigned fatal_vectors[] = {
        2U, 3U, 4U, 5U, 8U, 9U, 10U, 11U, 15U, 17U, 18U, 19U, 20U, 21U,
        22U, 23U, 24U, 25U, 26U, 27U, 28U, 29U, 30U, 31U, 32U, 0x40U, 0xffU
    };
    for (unsigned i = 0; i < sizeof(fatal_vectors) / sizeof(fatal_vectors[0]);
         ++i) {
        for (unsigned fx = 0; fx < 2U; ++fx) {
            assert(!htmlk_m5_dual_fault_error(fatal_vectors[i], 0U, fx != 0U));
            assert(!htmlk_m5_dual_fault_error(fatal_vectors[i], 0x2U, fx != 0U));
        }
    }
    /* The dual retirement gate shares the header-inline RFLAGS predicate:
     * NT (POPFQ-settable at CPL3) is owned user state; IOPL/VM and a clear
     * reserved bit 1 are not. */
    assert(htmlk_m5_user_retire_rflags_inline(UINT64_C(0x202)));
    assert(htmlk_m5_user_retire_rflags_inline(UINT64_C(0x4202)));
    assert(htmlk_m5_user_retire_rflags_inline(UINT64_C(0x4302)));
    assert(!htmlk_m5_user_retire_rflags_inline(UINT64_C(0x4200)));
    assert(!htmlk_m5_user_retire_rflags_inline(UINT64_C(0x1202)));
    assert(!htmlk_m5_user_retire_rflags_inline(UINT64_C(0x2202)));
    assert(!htmlk_m5_user_retire_rflags_inline(UINT64_C(0x20202)));
    /* The dual resumable gate shares the strict resume-RFLAGS predicate:
     * reserved bit 1 set; IF=1 (dual tasks always run with IF set);
     * IOPL/NT/VM clear. NT=1 is retire-only and never resumable; missing
     * IF, IOPL!=0 and VM are non-resumable too. */
    assert(htmlk_m5_user_resume_rflags_inline(UINT64_C(0x202), true));
    assert(htmlk_m5_user_resume_rflags_inline(UINT64_C(0x246), true));
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x2), true));
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x200), true));
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x4202), true));
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x1202), true));
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x2202), true));
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x3202), true));
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x20202), true));
    for (uint64_t f = 0; f < (UINT64_C(1) << 19); ++f) {
        const bool retire = (f & UINT64_C(2)) != 0 &&
                            (f & (UINT64_C(3) << 12)) == 0 &&
                            (f & (UINT64_C(1) << 17)) == 0;
        const bool resume = (f & UINT64_C(0x202)) == UINT64_C(0x202) &&
                            (f & (UINT64_C(3) << 12 | UINT64_C(1) << 14 |
                                  UINT64_C(1) << 17)) == 0;
        assert(htmlk_m5_user_resume_rflags_inline(f, true) == resume);
        assert(!resume || retire); /* resumable implies retirement-owned */
        if ((f & (UINT64_C(1) << 14)) != 0) assert(!resume);
    }
    puts("M5 DUAL USER FAULT CLASSIFICATION PASS");
    return 0;
}

#include "user_fault_policy.h"
#include "user_pages.h"
#include <stdint.h>
#include <assert.h>
#include <stdio.h>

static bool ok(unsigned vec,uint64_t rip,uint64_t cs,uint64_t flags,
               uint64_t rsp,uint64_t ss,uint64_t err,uint64_t cr3,
               uint64_t root,uint64_t len) {
    return htmlk_m5_user_fault_frame_valid(vec,rip,cs,flags,rsp,ss,err,
                                            cr3,root,len);
}
#define GOOD(v,e) ok(v,HTMLK_M4_USER_BASE,0x2bU,0x2U,HTMLK_M4_USER_STACK-16U,0x33U,e,0x2000U,0x2000U,64U)
int main(void) {
    assert(GOOD(0U,0)); assert(GOOD(1U,0)); assert(GOOD(3U,0));
    assert(GOOD(6U,0)); assert(GOOD(13U,0));
    assert(GOOD(12U,0));
    assert(GOOD(14U,4)); assert(GOOD(14U,5));
    assert(GOOD(14U,6)); assert(GOOD(14U,7));
    assert(!GOOD(14U,0)); assert(!GOOD(14U,1));
    assert(!GOOD(14U,0x84)); assert(!GOOD(13U,1));
    assert(!GOOD(0U,1)); assert(!GOOD(1U,1)); assert(!GOOD(3U,1));
    /* N-1: a CPL3 non-canonical RSP/RBP stack reference is #SS(0) on real
     * hardware/KVM (QEMU TCG misreports it as #GP(0)). Vector 12 admits error
     * word 0 only; every nonzero #SS word, including the selector and IDT
     * forms #GP admits, stays fail-stop. */
    assert(GOOD(12U,0));
    for (uint64_t err=0; err<256U; ++err)
        assert(GOOD(12U,err) == (err == 0U));
    assert(!GOOD(12U,1U)); assert(!GOOD(12U,2U)); assert(!GOOD(12U,4U));
    assert(!GOOD(12U,0x10U)); assert(!GOOD(12U,0x10000U));
    assert(!GOOD(12U,UINT64_C(0x8000000000000000)));
    assert(!GOOD(12U,UINT64_C(0xffffffffffffffff)));
    for (unsigned vector=0;vector<=255U;++vector)
        assert(!GOOD(12U,(uint64_t)vector*8U+2U)); /* #GP IDT words */
    assert(!ok(12U,HTMLK_M4_USER_BASE,0x08,2,HTMLK_M4_USER_STACK-16,
               0x33,0,0x2000,0x2000,64));
    assert(!ok(12U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,
               0x10,0,0x2000,0x2000,64));
    assert(!ok(12U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,
               0x33,0,0x3000,0x2000,64));
    assert(!ok(12U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,
               0x33,0,0x2000,0x2000,0));
    assert(!ok(12U,HTMLK_M4_USER_BASE+64,0x2b,2,HTMLK_M4_USER_STACK-16,
               0x33,0,0x2000,0x2000,64)); /* fault-class RIP bound */
    assert(!ok(12U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_BASE+4096,
               0x33,0,0x2000,0x2000,64)); /* poisoned RSP is not strict */
    assert(!ok(12U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK+1,
               0x33,0,0x2000,0x2000,64));
    /* Strict #PF error word: exactly the four CPU P|W|U data forms this
     * kernel's private mappings can produce from an in-image CPL3 instruction.
     * RSVD/I/PK/SS bits (0x0c..0x7f with U=1) are never produced by valid user
     * code, so they must fail-stop rather than retire the task. */
    for (uint64_t err=0; err<256U; ++err)
        assert(GOOD(14U,err) == (err >= 4U && err <= 7U));
    assert(!GOOD(14U,UINT64_C(0x0c))); assert(!GOOD(14U,UINT64_C(0x0f)));
    assert(!GOOD(14U,UINT64_C(0x14))); assert(!GOOD(14U,UINT64_C(0x15)));
    assert(!GOOD(14U,UINT64_C(0x24))); assert(!GOOD(14U,UINT64_C(0x44)));
    assert(!GOOD(14U,UINT64_C(0x7c))); assert(!GOOD(14U,UINT64_C(0x7f)));
    assert(!GOOD(14U,UINT64_C(0x8000000000000007)));
    assert(!GOOD(14U,UINT64_C(0xffffffffffffffff)));
    /* No-error-code vectors only ever carry error word zero; #MF (16) keeps
     * the same strict zero-error contract. */
    for (uint64_t err=0; err<256U; ++err) {
        assert(GOOD(0U,err) == (err == 0U));
        assert(GOOD(1U,err) == (err == 0U));
        assert(GOOD(3U,err) == (err == 0U));
        assert(GOOD(6U,err) == (err == 0U));
        assert(GOOD(16U,err) == (err == 0U));
    }
    /* Frame boundary: code length 1..4064, and the last executable byte
     * (4063) versus one past the image (4064) for fault and trap classes. */
    assert(ok(0U,HTMLK_M4_USER_BASE+4063U,0x2b,2,HTMLK_M4_USER_STACK-16,
              0x33,0,0x2000,0x2000,4064));
    assert(!ok(0U,HTMLK_M4_USER_BASE+4064U,0x2b,2,HTMLK_M4_USER_STACK-16,
               0x33,0,0x2000,0x2000,4064));
    assert(ok(3U,HTMLK_M4_USER_BASE+4064U,0x2b,2,HTMLK_M4_USER_STACK-16,
              0x33,0,0x2000,0x2000,4064));
    assert(!ok(3U,HTMLK_M4_USER_BASE+4065U,0x2b,2,HTMLK_M4_USER_STACK-16,
               0x33,0,0x2000,0x2000,4064));
    assert(!ok(3U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,
               0x33,0,0x2000,0x2000,4065));
    assert(!ok(3U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,
               0x33,0,0x2000,0x2000,0));
    /* RSP interval is (BASE+4096, STACK]: the one-past-top value is legal,
     * the bottom of the code page and anything above STACK are not. */
    assert(ok(0U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK,
              0x33,0,0x2000,0x2000,64));
    assert(!ok(0U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK+1U,
               0x33,0,0x2000,0x2000,64));
    assert(!ok(0U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_BASE+4096U,
               0x33,0,0x2000,0x2000,64));
    assert(ok(0U,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_BASE+4097U,
              0x33,0,0x2000,0x2000,64));
    assert(ok(1U,HTMLK_M4_USER_BASE+64,0x2b,2,HTMLK_M4_USER_STACK-16,
              0x33,0,0x2000,0x2000,64)); /* INT1 trap at end */
    assert(ok(3U,HTMLK_M4_USER_BASE+64,0x2b,2,HTMLK_M4_USER_STACK-16,
              0x33,0,0x2000,0x2000,64)); /* INT3 trap at end */
    assert(!ok(0U,HTMLK_M4_USER_BASE+64,0x2b,2,HTMLK_M4_USER_STACK-16,
               0x33,0,0x2000,0x2000,64)); /* divide fault needs exact RIP */
    assert(!ok(3U,HTMLK_M4_USER_BASE+65,0x2b,2,HTMLK_M4_USER_STACK-16,
               0x33,0,0x2000,0x2000,64));
    assert(!GOOD(6U,4)); assert(!GOOD(8U,0));
    /* Shared CPL3 owner checks must apply equally to each new CPU trap. */
    const unsigned extra_vectors[] = {0U, 1U, 3U};
    for (unsigned i=0; i<3U; ++i) {
        const unsigned vec=extra_vectors[i];
        assert(!ok(vec,HTMLK_M4_USER_BASE,0x08,2,HTMLK_M4_USER_STACK-16,
                   0x33,0,0x2000,0x2000,64));
        assert(!ok(vec,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,
                   0x33,0,0x3000,0x2000,64));
        assert(!ok(vec,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_BASE+4096,
                   0x33,0,0x2000,0x2000,64));
        assert(!ok(vec,HTMLK_M4_USER_BASE,0x2b,0x3002,
                   HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0x2000,64));
    }
    assert(!ok(13,HTMLK_M4_USER_BASE,0x08,2,HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0x2000,64));
    assert(!ok(13,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,0x10,0,0x2000,0x2000,64));
    assert(!ok(13,HTMLK_M4_USER_BASE,0x2b,0x3002,HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0x2000,64));
    /* NT=1 is CPL3-settable (POPFQ): owned user state, not a forged frame. */
    assert(ok(13,HTMLK_M4_USER_BASE,0x2b,0x4002,HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0x2000,64));
    assert(!ok(13,HTMLK_M4_USER_BASE,0x2b,0x20002,HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0x2000,64));
    assert(!ok(13,HTMLK_M4_USER_BASE-1,0x2b,2,HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0x2000,64));
    assert(!ok(13,HTMLK_M4_USER_BASE+64,0x2b,2,HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0x2000,64));
    assert(!ok(13,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_BASE+4096,0x33,0,0x2000,0x2000,64));
    assert(!ok(13,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK+1,0x33,0,0x2000,0x2000,64));
    assert(!ok(13,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,0x33,0,0x3000,0x2000,64));
    assert(!ok(13,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0x2001,64));
    assert(!ok(13,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0,64));
    assert(!ok(13,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0x2000,0));
    assert(!ok(13,HTMLK_M4_USER_BASE,0x2b,2,HTMLK_M4_USER_STACK-16,0x33,0,0x2000,0x2000,4096));
    /* M5-E3-E: separate CPU five-word #UD frame on exact trusted RSP0.
     * Never mistake the older 160-byte syscall/IRQ frame for an exception;
     * reject an unowned/forged kernel CS, wrong CR3, or valid user RSP. */
    assert(htmlk_m5_bad_noerr_fault_vector(0U));
    assert(htmlk_m5_bad_noerr_fault_vector(6U));
    for (unsigned vector=1;vector<=31;++vector) {
        if (vector!=6U) assert(!htmlk_m5_bad_noerr_fault_vector(vector));
    }
    const uint64_t user_base = HTMLK_M4_USER_BASE;
    struct htmlk_m5_bad_noerr_owner ud = {
        .frame_address=UINT64_C(0xffff800000200000)-40U,
        .tss_rsp0=UINT64_C(0xffff800000200000),
        .rip=user_base+3U, .cs=0x2bU,.ss=0x33U,.rflags=0x202U,
        .user_rsp=0U,
        .active_cr3=0x2000U,.owned_cr3=0x2000U,
        .saved_cr3=0x3000U,.saved_main_rsp=UINT64_C(0xffff800000300000),
        .code_bytes=64U,.live_frames=6U,
        .has_active_app=true,.already_terminated=false,.expected_if=true,
    };
    assert(htmlk_m5_bad_noerr_stack_owned(&ud));
    ud.user_rsp=user_base+4096U;
    assert(htmlk_m5_bad_noerr_stack_owned(&ud));
    ud.user_rsp=HTMLK_M4_USER_STACK+1U;
    assert(htmlk_m5_bad_noerr_stack_owned(&ud));
    ud.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(!htmlk_m5_bad_noerr_stack_owned(&ud));
    ud.user_rsp=0U;
    ud.expected_if=false;
    assert(!htmlk_m5_bad_noerr_stack_owned(&ud));
    ud.rflags=2U;assert(htmlk_m5_bad_noerr_stack_owned(&ud));
    ud.expected_if=true;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));
    ud.rflags=0x202U;
    ud.cs=0x8U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.cs=0x2bU;
    ud.ss=0x10U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.ss=0x33U;
    ud.frame_address-=8U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.frame_address+=8U;
    ud.frame_address=ud.tss_rsp0-160U;
    assert(!htmlk_m5_bad_noerr_stack_owned(&ud));
    ud.frame_address=ud.tss_rsp0-40U;
    ud.rip=user_base+64U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.rip=user_base+3U;
    ud.rip=user_base-1U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.rip=user_base+3U;
    ud.rflags|=UINT64_C(3)<<12;
    assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.rflags=0x202U;
    /* NT (bit 14) is CPL3-settable with POPFQ: a retirement gate owns it. */
    ud.rflags|=UINT64_C(1)<<14;
    assert(htmlk_m5_bad_noerr_stack_owned(&ud));ud.rflags=0x202U;
    ud.rflags|=UINT64_C(1)<<17;
    assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.rflags=0x202U;
    ud.active_cr3=0x3000U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.active_cr3=0x2000U;
    ud.owned_cr3=0x2001U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.owned_cr3=0x2000U;
    ud.saved_cr3=0x2000U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.saved_cr3=0x3000U;
    ud.saved_main_rsp=0U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));
    ud.saved_main_rsp=UINT64_C(0xffff800000300000);
    ud.tss_rsp0=0U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));
    ud.tss_rsp0=UINT64_C(0xffff800000200000);
    ud.live_frames=5U;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.live_frames=6U;
    ud.has_active_app=false;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));ud.has_active_app=true;
    ud.already_terminated=true;assert(!htmlk_m5_bad_noerr_stack_owned(&ud));
    assert(!htmlk_m5_bad_noerr_stack_owned(NULL));
    /* #GP uses an error-code word at -48 and IRET frame at -40.
     * A five-word #UD frame may not be mistaken for a six-word #GP. */
    struct htmlk_m5_bad_gp_owner gp = {
        .frame=ud,
        .error_word_address=UINT64_C(0xffff800000200000)-48U,
        .error_code=0U,
    };
    gp.frame.already_terminated=false;
    assert(htmlk_m5_bad_gp_stack_owned(&gp));
    gp.error_code=1U;assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.error_code=0U;
    /* Word 0x0004 is the architected CPL3 #GP(selector) for selector 0x4..0x7
     * (LDT index 0, TI=1) when no LDT exists; it retires only the task. */
    gp.error_code=4U;assert(htmlk_m5_bad_gp_stack_owned(&gp));gp.error_code=0U;
    gp.error_word_address+=8U;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.error_word_address-=8U;
    gp.error_word_address-=8U;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.error_word_address+=8U;
    gp.frame.frame_address=gp.frame.tss_rsp0-48U;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));
    gp.frame.frame_address=gp.frame.tss_rsp0-40U;
    gp.frame.cs=0x08U;assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.frame.cs=0x2bU;
    gp.frame.ss=0x10U;assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.frame.ss=0x33U;
    gp.frame.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.frame.user_rsp=0U;
    gp.frame.rip=HTMLK_M4_USER_BASE+64U;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.frame.rip=HTMLK_M4_USER_BASE+3U;
    gp.frame.active_cr3=0x3000U;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.frame.active_cr3=0x2000U;
    gp.frame.live_frames=5U;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.frame.live_frames=6U;
    gp.frame.already_terminated=true;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.frame.already_terminated=false;
    gp.frame.has_active_app=false;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.frame.has_active_app=true;
    gp.frame.expected_if=false;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.frame.expected_if=true;
    gp.frame.rflags=0x3002U;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));gp.frame.rflags=0x202U;
    gp.frame.saved_main_rsp=0U;
    assert(!htmlk_m5_bad_gp_stack_owned(&gp));
    gp.frame.saved_main_rsp=UINT64_C(0xffff800000300000);
    assert(!htmlk_m5_bad_gp_stack_owned(NULL));

    /* M5-E3-P: a real CPL3 #GP(selector) word is admitted in its
     * architectural 16-bit selector form (EXT=0, IDT=0, any TI and index,
     * including word 0x0004 for LDT index 0) and stays fatal for every other
     * non-zero error word. */
    gp.error_code=0U;
    assert(htmlk_m5_bad_gp_stack_owned(&gp));
    const uint64_t selector_errors[] = {0x4U,0x8U,0x10U,0x14U,0x18U,0x28U,
                                        0xfff8U};
    for (unsigned i=0;i<sizeof(selector_errors)/sizeof(selector_errors[0]);++i) {
        gp.error_code=selector_errors[i];
        assert(htmlk_m5_gp_selector_error(selector_errors[i]));
        assert(htmlk_m5_bad_gp_stack_owned(&gp));
    }
    const uint64_t fatal_error_words[] = {0U,1U,3U,5U,6U,7U,0x2bU,
                                          0x10000U,UINT64_C(0xffffffffffffffff)};
    for (unsigned i=0;i<sizeof(fatal_error_words)/sizeof(fatal_error_words[0]);++i) {
        assert(!htmlk_m5_gp_selector_error(fatal_error_words[i]));
        assert(!htmlk_m5_gp_idt_error(fatal_error_words[i]));
        if (fatal_error_words[i] != 0U) {
            gp.error_code=fatal_error_words[i];
            assert(!htmlk_m5_bad_gp_stack_owned(&gp));
        }
    }
    gp.error_code=0U;
    /* M5-E3-U: every CPL3 `int n` gate fault is #GP with the IDT index word
     * (EXT=0, IDT=1, TI=0, vector*8+2). Vector 0 is the present DPL0 #DE gate
     * (`int $0`), vector 0x40/0xff are the timer/spurious gates when present,
     * and every other vector is an unpublished gate; all are two-byte
     * user-origin instructions and must retire only the calling task. */
    for (unsigned vector=0;vector<=255U;++vector) {
        const uint64_t idt_word=(uint64_t)vector*8U+2U;
        assert(htmlk_m5_gp_idt_error(idt_word));
        assert(!htmlk_m5_gp_selector_error(idt_word));
        assert(htmlk_m5_gp_user_error(idt_word));
        gp.error_code=idt_word;
        assert(htmlk_m5_bad_gp_stack_owned(&gp));
        /* The IDT form is #GP-only: no other guarded vector may take it. */
        assert(!GOOD(0U,idt_word)); assert(!GOOD(6U,idt_word));
        assert(!GOOD(14U,idt_word)); assert(GOOD(13U,idt_word));
    }
    /* The external-event bit, the TI bit, a 32-bit word and an index beyond the
     * 256 architected vectors stay fail-stop. */
    const uint64_t non_user_error_words[] = {0x3U,0x7fbU,0x7feU,0x802U,
                                             0x10002U,0x1fffaU,
                                             0x8000000000000002U,
                                             UINT64_C(0xfffffffffffffffa)};
    for (unsigned i=0;i<sizeof(non_user_error_words)/
                        sizeof(non_user_error_words[0]);++i) {
        assert(!htmlk_m5_gp_idt_error(non_user_error_words[i]));
        assert(!htmlk_m5_gp_user_error(non_user_error_words[i]));
        gp.error_code=non_user_error_words[i];
        assert(!htmlk_m5_bad_gp_stack_owned(&gp));
    }
    gp.error_code=0U;
    /* Exhaustive: every one of the 65536 16-bit error words is classified,
     * and only the three architected user forms pass the real #GP gate. */
    for (uint64_t word=0;word<=UINT64_C(0xffff);++word) {
        const bool idt=htmlk_m5_gp_idt_error(word);
        const bool sel=htmlk_m5_gp_selector_error(word);
        assert(htmlk_m5_gp_user_error(word)==(word==0U || idt || sel));
        if (idt) assert((word & UINT64_C(0x7))==UINT64_C(0x2) &&
                        word<=UINT64_C(0x7fa));
        if (!(word==0U || idt || sel)) {
            gp.error_code=word;
            assert(!htmlk_m5_bad_gp_stack_owned(&gp));
        }
    }
    gp.error_code=0U;
    /* The selector and IDT words are #GP-only forms: no other guarded vector
     * takes them, and the strict policy admits exactly the three user forms
     * (0, selector, IDT index) while every other word stays fail-stop. */
    assert(!GOOD(0U,0x10U)); assert(!GOOD(6U,0x10U));
    assert(!GOOD(14U,0x10U)); assert(GOOD(13U,0x10U));
    assert(GOOD(13U,0x18U)); assert(GOOD(13U,0xfff8U));
    assert(GOOD(13U,4U)); /* selector 0x4..0x7: LDT index 0, TI=1 */
    assert(!GOOD(13U,1U)); assert(!GOOD(13U,5U));
    assert(!GOOD(13U,6U)); assert(!GOOD(13U,7U));
    assert(!GOOD(13U,0x10000U));
    /* M5-E3-U: the CPL3 `int n` IDT index form is user-origin, so the strict
     * #GP policy must admit it for every architected vector as well. */
    for (unsigned vector=0;vector<=255U;++vector)
        assert(GOOD(13U,(uint64_t)vector*8U+2U));
    assert(!GOOD(13U,0x7fbU)); assert(!GOOD(13U,0x802U));
    assert(!GOOD(13U,0x1fffaU));

    /* N-1: CPL3 #SS(0) shares the #GP RSP0-48 error word / RSP0-40 frame
     * layout and bad-user-RSP owner proof, but admits error word 0 only. */
    gp.error_code=0U;
    assert(htmlk_m5_ss_user_error(0U));
    assert(htmlk_m5_bad_ss_stack_owned(&gp));
    const uint64_t ss_fatal_words[] = {
        1U, 2U, 3U, 4U, 5U, 6U, 7U, 0x8U, 0x10U, 0x18U, 0x28U, 0x2bU,
        0x7fbU, 0x802U, 0xfff8U, 0x10000U,
        UINT64_C(0x8000000000000002), UINT64_C(0xffffffffffffffff)
    };
    for (unsigned i=0;i<sizeof(ss_fatal_words)/sizeof(ss_fatal_words[0]);++i) {
        assert(!htmlk_m5_ss_user_error(ss_fatal_words[i]));
        gp.error_code=ss_fatal_words[i];
        assert(!htmlk_m5_bad_ss_stack_owned(&gp));
    }
    /* Exhaustive 16-bit matrix: only word 0 passes the real #SS gate, while
     * the #GP gate still admits its three architected user forms. */
    for (uint64_t word=0;word<=UINT64_C(0xffff);++word) {
        const bool want = word == 0U;
        assert(htmlk_m5_ss_user_error(word) == want);
        assert(htmlk_m5_ss_user_error_inline(word) == want);
        gp.error_code=word;
        assert(htmlk_m5_bad_ss_stack_owned(&gp) == want);
    }
    gp.error_code=0U;
    assert(!htmlk_m5_ss_user_error(UINT64_C(0x10000)));
    assert(!htmlk_m5_ss_user_error(UINT64_C(0x8000000000000000)));
    assert(!htmlk_m5_ss_user_error_inline(UINT64_C(0x10000)));
    /* Every frame geometry and owner axis rejects #SS as well. */
    gp.error_word_address+=8U;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.error_word_address-=8U;
    gp.error_word_address-=8U;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.error_word_address+=8U;
    gp.frame.frame_address=gp.frame.tss_rsp0-48U;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));
    gp.frame.frame_address=gp.frame.tss_rsp0-40U;
    gp.frame.cs=0x08U;assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.frame.cs=0x2bU;
    gp.frame.ss=0x10U;assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.frame.ss=0x33U;
    gp.frame.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.frame.user_rsp=0U;
    gp.frame.rip=HTMLK_M4_USER_BASE+64U;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.frame.rip=HTMLK_M4_USER_BASE+3U;
    gp.frame.active_cr3=0x3000U;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.frame.active_cr3=0x2000U;
    gp.frame.live_frames=5U;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.frame.live_frames=6U;
    gp.frame.has_active_app=false;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.frame.has_active_app=true;
    gp.frame.already_terminated=true;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.frame.already_terminated=false;
    gp.frame.expected_if=false;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.frame.expected_if=true;
    gp.frame.rflags=0x3002U;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));gp.frame.rflags=0x202U;
    gp.frame.saved_main_rsp=0U;
    assert(!htmlk_m5_bad_ss_stack_owned(&gp));
    gp.frame.saved_main_rsp=UINT64_C(0xffff800000300000);
    assert(!htmlk_m5_bad_ss_stack_owned(NULL));

    /* M5-E3-H: #PF has an ERROR word and MUST use trusted IST2 (not RSP0).
     * The shared owner gate alone never substitutes for exact IST2 frame. */
    ud.already_terminated=false;
    struct htmlk_m5_bad_pf_owner pf = {
        .frame=ud,
        .ist2_top=ud.tss_rsp0,
        .error_word_address=ud.tss_rsp0-48U,
        .error_code=5U,
        .cr2=UINT64_C(0xffffffff80001000),
    };
    assert(htmlk_m5_bad_pf_stack_owned(&pf));
    pf.error_code=7U;pf.cr2=user_base;
    assert(htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=user_base+4095U;assert(htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=user_base+4096U;assert(!htmlk_m5_bad_pf_stack_owned(&pf));
    /* A CPL3 store to a present supervisor page is the write form of error 5:
     * the same canonical-high CR2 bound is admitted. Low unmapped addresses,
     * the mapped guard page and the user-writable stack page are not. */
    pf.cr2=UINT64_C(0xffff800000000000);assert(htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=UINT64_C(0xffffffff80001000);assert(htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=UINT64_C(0xffff7fffffffffff);assert(!htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=UINT64_C(0x1000);assert(!htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=HTMLK_M4_USER_STACK;assert(!htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=HTMLK_M4_USER_STACK+4095U;assert(!htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=HTMLK_M4_USER_STACK-1U;assert(!htmlk_m5_bad_pf_stack_owned(&pf));
    pf.error_code=5U;
    pf.cr2=UINT64_C(0xffff800000000000);assert(htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=UINT64_C(0xffff7fffffffffff);assert(!htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=user_base;assert(!htmlk_m5_bad_pf_stack_owned(&pf));
    pf.error_code=5U;pf.cr2=UINT64_C(0xffffffff80001000);
    for (unsigned bad_error=0;bad_error<128U;++bad_error) {
        if (bad_error==5U || bad_error==7U) continue;
        pf.error_code=bad_error;
        assert(!htmlk_m5_bad_pf_stack_owned(&pf));
    }
    /* E3-J: exactly one unmapped page above the private stack, data only. */
    pf.cr2=HTMLK_M4_USER_STACK;
    for (unsigned err=0;err<128U;++err) {
        pf.error_code=err;
        assert(htmlk_m5_bad_pf_stack_owned(&pf)==(err==4U || err==6U));
    }
    for (unsigned err=4U;err<=6U;err+=2U) {
        pf.error_code=err;
        pf.cr2=HTMLK_M4_USER_STACK+4095U;assert(htmlk_m5_bad_pf_stack_owned(&pf));
        pf.cr2=HTMLK_M4_USER_STACK+4096U;assert(!htmlk_m5_bad_pf_stack_owned(&pf));
        pf.cr2=HTMLK_M4_USER_STACK-1U;assert(!htmlk_m5_bad_pf_stack_owned(&pf));
        pf.cr2=HTMLK_M4_USER_STACK;
        pf.frame.active_cr3=pf.frame.saved_cr3;assert(!htmlk_m5_bad_pf_stack_owned(&pf));
        pf.frame.active_cr3=pf.frame.owned_cr3;
        pf.frame.user_rsp=HTMLK_M4_USER_STACK-16U;assert(!htmlk_m5_bad_pf_stack_owned(&pf));
        pf.frame.user_rsp=0U;
        pf.frame.already_terminated=true;assert(!htmlk_m5_bad_pf_stack_owned(&pf));
        pf.frame.already_terminated=false;
        pf.error_word_address-=8U;assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.error_word_address+=8U;
    }
    pf.error_code=5U;pf.cr2=user_base;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));
    pf.cr2=UINT64_C(0xffffffff80001000);
    pf.error_word_address-=8U;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.error_word_address+=8U;
    pf.frame.frame_address-=8U;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.frame_address+=8U;
    pf.ist2_top+=16U;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.ist2_top-=16U;
    pf.frame.tss_rsp0+=16U;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.tss_rsp0-=16U;
    pf.frame.cs=0x08U;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.cs=0x2bU;
    pf.frame.ss=0x10U;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.ss=0x33U;
    pf.frame.active_cr3=pf.frame.saved_cr3;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.active_cr3=pf.frame.owned_cr3;
    pf.frame.live_frames=5U;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.live_frames=6U;
    pf.frame.has_active_app=false;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.has_active_app=true;
    pf.frame.already_terminated=true;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.already_terminated=false;
    pf.frame.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.user_rsp=0U;
    pf.frame.rflags|=UINT64_C(3)<<12;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.rflags=0x202U;
    pf.frame.rip=user_base+64U;
    assert(!htmlk_m5_bad_pf_stack_owned(&pf));pf.frame.rip=user_base+3U;
    assert(!htmlk_m5_bad_pf_stack_owned(NULL));
    /* M5-E3-V: the saved user RSP is already poisoned, so a real stack
     * instruction faults at an address its own pointer formed, not at the
     * guard page above the stack top. Same exact IST2 frame, error-word
     * position, CPL3 selectors, live owner, six frames and private CR3; only
     * the not-present data forms 4/6 and only a CR2 outside both mapped
     * private pages. CR2 itself is never dereferenced and nothing is retried. */
    struct htmlk_m5_bad_pf_owner sp = pf;
    sp.frame.user_rsp=0U;
    const uint64_t poisoned_cr2[] = {
        0U, UINT64_C(0xfffffffffffffff8), UINT64_C(0x1000),
        user_base-8U, HTMLK_M4_USER_STACK+4095U,
        HTMLK_M4_USER_STACK+4096U, UINT64_C(0xffff800000100000)
    };
    for (unsigned i=0;i<sizeof(poisoned_cr2)/sizeof(poisoned_cr2[0]);++i) {
        sp.error_code=4U;sp.cr2=poisoned_cr2[i];
        assert(htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
        sp.error_code=6U;
        assert(htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    }
    sp.cr2=0U;
    for (unsigned err=0;err<128U;++err) {
        sp.error_code=err;
        assert(htmlk_m5_bad_pf_poisoned_sp_owned(&sp)==(err==4U || err==6U));
    }
    /* The two mapped private pages are never a not-present target: admitting
     * them would let a forged frame describe a fault the page tables cannot
     * produce. Present forms 5/7 keep their own gate and are not widened. */
    sp.error_code=4U;
    sp.cr2=user_base;assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.cr2=user_base+4095U;assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.cr2=HTMLK_M4_USER_STACK-4096U;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.cr2=HTMLK_M4_USER_STACK-1U;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.error_code=6U;
    sp.cr2=HTMLK_M4_USER_STACK-4096U;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.error_code=5U;sp.cr2=UINT64_C(0xffffffff80001000);
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    assert(htmlk_m5_bad_pf_stack_owned(&sp));
    sp.error_code=7U;sp.cr2=user_base;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    assert(htmlk_m5_bad_pf_stack_owned(&sp));
    /* Present write 7 with a supervisor-high CR2 stays with the 5/7 gate and
     * is never admitted by the not-present poisoned-pointer gate. */
    sp.cr2=UINT64_C(0xffffffff80001000);
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    assert(htmlk_m5_bad_pf_stack_owned(&sp));
    sp.cr2=UINT64_C(0xffff7fffffffffff);
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    assert(!htmlk_m5_bad_pf_stack_owned(&sp));
    sp.error_code=4U;sp.cr2=UINT64_C(0xfffffffffffffff8);
    /* A valid user stack keeps the strict path and can never use the
     * poisoned-pointer fallback. */
    sp.frame.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.user_rsp=HTMLK_M4_USER_STACK+1U;
    assert(htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.user_rsp=0U;
    /* Forged or unowned contexts stay fail-stop on every axis. */
    sp.frame.frame_address-=8U;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.frame_address+=8U;
    sp.error_word_address-=8U;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.error_word_address+=8U;
    sp.ist2_top+=16U;assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.ist2_top-=16U;
    sp.frame.tss_rsp0+=16U;assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.tss_rsp0-=16U;
    sp.frame.cs=0x08U;assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.cs=0x2bU;
    sp.frame.ss=0x10U;assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.ss=0x33U;
    sp.frame.active_cr3=sp.frame.saved_cr3;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.active_cr3=sp.frame.owned_cr3;
    sp.frame.live_frames=5U;assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.live_frames=6U;
    sp.frame.has_active_app=false;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.has_active_app=true;
    sp.frame.already_terminated=true;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.already_terminated=false;
    sp.frame.rip=user_base+64U;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.rip=user_base+3U;
    sp.frame.rflags|=UINT64_C(3)<<12;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(&sp));
    sp.frame.rflags=0x202U;
    assert(!htmlk_m5_bad_pf_poisoned_sp_owned(NULL));
    /* The older gates are unchanged by this addition. */
    sp.frame.user_rsp=0U;sp.cr2=0U;sp.error_code=4U;
    assert(!htmlk_m5_bad_pf_stack_owned(&sp));
    sp.cr2=HTMLK_M4_USER_STACK;
    assert(htmlk_m5_bad_pf_stack_owned(&sp));
    /* NX stack instruction fetch must prove exact IST2 provenance and
     * matching stack RIP/CR2, never a generic out-of-code RIP recovery. */
    struct htmlk_m5_bad_pf_owner nx = pf;
    nx.error_code=21U;
    nx.cr2=user_base+4096U;
    nx.frame.rip=nx.cr2;
    nx.frame.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(htmlk_m5_nx_stack_fault_owned(&nx));
    nx.frame.user_rsp=0U;
    assert(htmlk_m5_nx_stack_fault_owned(&nx));
    for (unsigned e=0;e<128U;++e) {
        nx.error_code=e;
        assert(htmlk_m5_nx_stack_fault_owned(&nx)==(e==21U));
    }
    nx.error_code=21U;
    nx.cr2=HTMLK_M4_USER_STACK-1U;nx.frame.rip=nx.cr2;
    assert(htmlk_m5_nx_stack_fault_owned(&nx));
    nx.cr2=HTMLK_M4_USER_STACK;nx.frame.rip=nx.cr2;
    assert(!htmlk_m5_nx_stack_fault_owned(&nx));
    nx.cr2=user_base+4095U;nx.frame.rip=nx.cr2;
    assert(!htmlk_m5_nx_stack_fault_owned(&nx));
    nx.cr2=user_base+4096U;nx.frame.rip=nx.cr2+1U;
    assert(!htmlk_m5_nx_stack_fault_owned(&nx));nx.frame.rip=nx.cr2;
    nx.frame.cs=8U;assert(!htmlk_m5_nx_stack_fault_owned(&nx));nx.frame.cs=0x2bU;
    nx.frame.active_cr3=nx.frame.saved_cr3;
    assert(!htmlk_m5_nx_stack_fault_owned(&nx));nx.frame.active_cr3=nx.frame.owned_cr3;
    nx.frame.has_active_app=false;
    assert(!htmlk_m5_nx_stack_fault_owned(&nx));nx.frame.has_active_app=true;
    nx.frame.already_terminated=true;
    assert(!htmlk_m5_nx_stack_fault_owned(&nx));nx.frame.already_terminated=false;
    nx.error_word_address-=8U;
    assert(!htmlk_m5_nx_stack_fault_owned(&nx));nx.error_word_address+=8U;
    assert(!htmlk_m5_bad_pf_stack_owned(&nx));
    assert(!htmlk_m5_nx_stack_fault_owned(NULL));
    /* M5-E3-I: a genuine ICEBP/INT3 saves RIP AFTER the trap opcode.
     * Only #DB/#BP may accept one-past-code-end with an exactly positioned
     * 40-byte CPU frame, known active CR3 and *bad* user RSP. */
    struct htmlk_m5_bad_noerr_owner trap = ud;
    trap.rip=user_base+64U;
    trap.code_bytes=64U;
    assert(htmlk_m5_bad_trap_stack_owned(1U,&trap));
    assert(htmlk_m5_bad_trap_stack_owned(3U,&trap));
    assert(!htmlk_m5_bad_noerr_stack_owned(&trap));
    for (unsigned vec=0;vec<=31U;++vec) {
        if (vec!=1U && vec!=3U)
            assert(!htmlk_m5_bad_trap_stack_owned(vec,&trap));
    }
    trap.rip=user_base+65U;
    assert(!htmlk_m5_bad_trap_stack_owned(1U,&trap));
    trap.rip=user_base;
    assert(!htmlk_m5_bad_trap_stack_owned(3U,&trap));
    trap.rip=user_base+1U;
    assert(htmlk_m5_bad_trap_stack_owned(1U,&trap));
    trap.frame_address-=8U;
    assert(!htmlk_m5_bad_trap_stack_owned(1U,&trap));trap.frame_address+=8U;
    trap.frame_address=trap.tss_rsp0-160U;
    assert(!htmlk_m5_bad_trap_stack_owned(3U,&trap));trap.frame_address=trap.tss_rsp0-40U;
    trap.cs=0x08U;assert(!htmlk_m5_bad_trap_stack_owned(1U,&trap));trap.cs=0x2bU;
    trap.ss=0x10U;assert(!htmlk_m5_bad_trap_stack_owned(3U,&trap));trap.ss=0x33U;
    trap.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(!htmlk_m5_bad_trap_stack_owned(1U,&trap));trap.user_rsp=0U;
    trap.active_cr3=trap.saved_cr3;
    assert(!htmlk_m5_bad_trap_stack_owned(3U,&trap));trap.active_cr3=trap.owned_cr3;
    trap.live_frames=5U;assert(!htmlk_m5_bad_trap_stack_owned(1U,&trap));trap.live_frames=6U;
    trap.has_active_app=false;
    assert(!htmlk_m5_bad_trap_stack_owned(3U,&trap));trap.has_active_app=true;
    trap.already_terminated=true;
    assert(!htmlk_m5_bad_trap_stack_owned(1U,&trap));trap.already_terminated=false;
    trap.expected_if=false;
    assert(!htmlk_m5_bad_trap_stack_owned(3U,&trap));trap.expected_if=true;
    trap.rflags=0x3002U;
    assert(!htmlk_m5_bad_trap_stack_owned(1U,&trap));trap.rflags=0x202U;
    trap.saved_main_rsp=0;
    assert(!htmlk_m5_bad_trap_stack_owned(3U,&trap));
    assert(!htmlk_m5_bad_trap_stack_owned(1U,NULL));

    /* M5-E3-S: an owned CPL3 task may transfer control outside the verified
     * image. Only the zero-filled tail of its own read-only code page and, when
     * the CPU cannot mark it non-executable, its private stack page hold code
     * the CPU really executes; only the two architectural CPL3 instruction
     * fetch page faults count as a refused fetch. None of these gates inspects
     * the saved user RSP, which may be valid or already poisoned. */
    assert(!htmlk_m5_code_tail_rip(user_base,64U));
    assert(!htmlk_m5_code_tail_rip(user_base+63U,64U));
    assert(htmlk_m5_code_tail_rip(user_base+64U,64U));
    assert(htmlk_m5_code_tail_rip(user_base+4095U,64U));
    assert(!htmlk_m5_code_tail_rip(user_base+4096U,64U));
    assert(!htmlk_m5_code_tail_rip(user_base-1U,64U));
    assert(!htmlk_m5_code_tail_rip(0U,64U));
    assert(!htmlk_m5_code_tail_rip(UINT64_C(0xffffffff80000000),64U));
    assert(!htmlk_m5_code_tail_rip(user_base+64U,0U));
    assert(!htmlk_m5_code_tail_rip(user_base+64U,4096U));
    assert(htmlk_m5_exec_stack_rip(HTMLK_M4_USER_STACK-4096U,true));
    assert(htmlk_m5_exec_stack_rip(HTMLK_M4_USER_STACK-1U,true));
    assert(!htmlk_m5_exec_stack_rip(HTMLK_M4_USER_STACK-4097U,true));
    assert(!htmlk_m5_exec_stack_rip(HTMLK_M4_USER_STACK,true));
    assert(!htmlk_m5_exec_stack_rip(user_base,true));
    assert(!htmlk_m5_exec_stack_rip(HTMLK_M4_USER_STACK-1U,false)); /* NX active */
    assert(htmlk_m5_refused_user_fetch(0x14U,0x1000U,0x1000U));
    assert(htmlk_m5_refused_user_fetch(0x15U,UINT64_C(0xffffffff80000000),
                                       UINT64_C(0xffffffff80000000)));
    assert(!htmlk_m5_refused_user_fetch(0x14U,0x1000U,0x1001U));
    assert(!htmlk_m5_refused_user_fetch(0x15U,0x1000U,0x1001U));
    for (unsigned e=0;e<256U;++e) {
        if (e!=0x14U && e!=0x15U)
            assert(!htmlk_m5_refused_user_fetch(e,0x2000U,0x2000U));
    }
    /* M5 H-1: an instruction starting on the last bytes of an owned
     * executable page may fetch the rest of its encoding from the next page.
     * Only fetch errors 0x14/0x15, only from an owned executable RIP, only to
     * the first byte of the immediately following page, and only within the
     * 15-byte architectural maximum instruction length. */
    assert(htmlk_m5_spanning_user_fetch(0x15U,user_base+0xFFFU,user_base+0x1000U,
                                        64U,false));
    assert(htmlk_m5_spanning_user_fetch(0x14U,user_base+0xFFFU,user_base+0x1000U,
                                        64U,false));
    assert(htmlk_m5_spanning_user_fetch(0x15U,user_base+0xFF2U,user_base+0x1000U,
                                        64U,false)); /* 14 ahead: 15-byte instr */
    assert(!htmlk_m5_spanning_user_fetch(0x15U,user_base+0xFF1U,user_base+0x1000U,
                                         64U,false)); /* 15 ahead needs 16 bytes */
    assert(!htmlk_m5_spanning_user_fetch(0x15U,user_base+0xFF0U,user_base+0x1000U,
                                         64U,false)); /* 16 ahead: too far */
    assert(!htmlk_m5_spanning_user_fetch(0x15U,user_base+0xFFFU,user_base+0xFFEU,
                                         64U,false)); /* CR2 behind RIP */
    assert(!htmlk_m5_spanning_user_fetch(0x15U,user_base+0xFFFU,user_base+0xFFFU,
                                         64U,false)); /* RIP==CR2 is the other predicate */
    assert(!htmlk_m5_spanning_user_fetch(0x15U,user_base+0xFF8U,user_base+0xFF9U,
                                         64U,false)); /* same page, not a boundary */
    assert(!htmlk_m5_spanning_user_fetch(0x15U,user_base+0xFFFU,user_base+0x1001U,
                                         64U,false)); /* not the adjacent page start */
    assert(!htmlk_m5_spanning_user_fetch(0x15U,user_base+0xFFFU,
                                         user_base+0x1000U,0U,false)); /* no image */
    assert(!htmlk_m5_spanning_user_fetch(0x15U,user_base+3U,user_base+0x1000U,
                                         64U,false)); /* in-image RIP not in tail */
    assert(!htmlk_m5_spanning_user_fetch(4U,user_base+0xFFFU,user_base+0x1000U,
                                         64U,false)); /* data fault, not fetch */
    assert(!htmlk_m5_spanning_user_fetch(0x15U,user_base+4096U,
                                         user_base+4097U,64U,false)); /* not exec */
    assert(htmlk_m5_spanning_user_fetch(0x14U,HTMLK_M4_USER_STACK-1U,
                                        HTMLK_M4_USER_STACK,64U,true));
    assert(!htmlk_m5_spanning_user_fetch(0x14U,HTMLK_M4_USER_STACK-1U,
                                         HTMLK_M4_USER_STACK,64U,false)); /* NX */
    assert(!htmlk_m5_spanning_user_fetch(0x15U,UINT64_C(0xffffffff80000000),
                                         UINT64_C(0xffffffff80000001),64U,
                                         false)); /* supervisor half */
    struct htmlk_m5_bad_noerr_owner tail = ud;
    tail.rip=user_base+64U;      /* first byte past the verified image */
    tail.code_bytes=64U;
    tail.user_rsp=0U;            /* poisoned stack */
    tail.frame_address=tail.tss_rsp0-40U;
    tail.rflags=0x202U; tail.live_frames=6U; tail.expected_if=true;
    tail.active_cr3=tail.owned_cr3; tail.saved_cr3=0x3000U;
    tail.saved_main_rsp=UINT64_C(0xffff800000300000);
    tail.has_active_app=true; tail.already_terminated=false;
    assert(htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.user_rsp=HTMLK_M4_USER_STACK-16U;  /* a valid stack is owned here too */
    assert(htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    assert(!htmlk_m5_bad_noerr_stack_owned(&tail)); /* strict gate unchanged */
    tail.user_rsp=0U;
    tail.rip=user_base;
    assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false)); /* in image: not here */
    tail.rip=user_base+4096U;
    assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false)); /* one past code page: fault-class */
    tail.rip=UINT64_C(0xffffffff80000000);
    assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false)); /* supervisor half */
    tail.rip=HTMLK_M4_USER_STACK-8U;
    assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false)); /* NX: fetch refused */
    assert(htmlk_m5_offimage_noerr_owned(0U,&tail,true));   /* no NX: exec stack */
    tail.rip=user_base+64U;
    tail.cs=8U;assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));tail.cs=0x2bU;
    tail.ss=0x10U;assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));tail.ss=0x33U;
    tail.frame_address-=8U;assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.frame_address+=8U;
    tail.active_cr3=tail.saved_cr3;
    assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.active_cr3=tail.owned_cr3;
    tail.live_frames=5U;assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.live_frames=6U;
    tail.has_active_app=false;assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.has_active_app=true;
    tail.already_terminated=true;
    assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.already_terminated=false;
    tail.expected_if=false;assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.expected_if=true;
    tail.rflags|=UINT64_C(1)<<17;
    assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.rflags=0x202U;
    tail.saved_main_rsp=0U;assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.saved_main_rsp=UINT64_C(0xffff800000300000);
    tail.code_bytes=0U;assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.code_bytes=64U;
    assert(!htmlk_m5_offimage_noerr_owned(0U,NULL,false));
    assert(!htmlk_m5_offimage_noerr_owned(0U,NULL,true));
    /* M5 H-2: trap-class #DB/#BP save the post-instruction RIP, which can be
     * exactly one past the owned executable page (BASE+4096 after the code
     * page tail, STACK after the no-NX stack page). Only vectors 1 and 3 may
     * use that boundary and only when RIP-1 is an owned executable byte;
     * fault-class vectors 0/6/16 and every other vector keep rejecting it. */
    /* Under NX (stack_executable=false) BASE+4096 is one past the executable
     * code page: only trap-class vectors 1/3 own it. On a no-NX CPU that same
     * address is simply the first executable byte of the stack page, which
     * every no-error-code vector already owns through exec_stack_rip(). */
    tail.rip=user_base+4096U; tail.code_bytes=64U;
    assert(htmlk_m5_offimage_noerr_owned(1U,&tail,false));
    assert(htmlk_m5_offimage_noerr_owned(3U,&tail,false));
    assert(htmlk_m5_offimage_noerr_owned(1U,&tail,true));
    assert(htmlk_m5_offimage_noerr_owned(3U,&tail,true));
    assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    assert(!htmlk_m5_offimage_noerr_owned(6U,&tail,false));
    assert(!htmlk_m5_offimage_noerr_owned(16U,&tail,false));
    assert(htmlk_m5_offimage_noerr_owned(0U,&tail,true)); /* exec stack page */
    assert(htmlk_m5_offimage_noerr_owned(6U,&tail,true));
    assert(htmlk_m5_offimage_noerr_owned(16U,&tail,true));
    for (unsigned vec=0;vec<=31U;++vec) {
        if (vec!=1U && vec!=3U)
            assert(!htmlk_m5_offimage_noerr_owned(vec,&tail,false));
    }
    tail.rip=user_base+4096U;             /* boundary: RIP-1 is code tail */
    tail.code_bytes=4096U;                /* impossible image length: reject */
    assert(!htmlk_m5_offimage_noerr_owned(1U,&tail,false));
    tail.code_bytes=0U;
    assert(!htmlk_m5_offimage_noerr_owned(1U,&tail,false));
    tail.code_bytes=64U;
    tail.rip=user_base+4095U;             /* tail, not one past page: still owned */
    assert(htmlk_m5_offimage_noerr_owned(1U,&tail,false));
    assert(htmlk_m5_offimage_noerr_owned(0U,&tail,false));
    tail.rip=user_base+4097U;             /* two past the page: never one-past */
    assert(!htmlk_m5_offimage_noerr_owned(1U,&tail,false));
    assert(!htmlk_m5_offimage_noerr_owned(3U,&tail,false));
    assert(htmlk_m5_offimage_noerr_owned(1U,&tail,true));   /* no NX: stack page */
    tail.rip=user_base+4096U;
    tail.cs=8U;assert(!htmlk_m5_offimage_noerr_owned(1U,&tail,false));tail.cs=0x2bU;
    tail.ss=0x10U;assert(!htmlk_m5_offimage_noerr_owned(3U,&tail,false));tail.ss=0x33U;
    tail.frame_address-=8U;
    assert(!htmlk_m5_offimage_noerr_owned(1U,&tail,false));
    tail.frame_address+=8U;
    tail.active_cr3=tail.saved_cr3;
    assert(!htmlk_m5_offimage_noerr_owned(3U,&tail,false));
    tail.active_cr3=tail.owned_cr3;
    tail.live_frames=5U;assert(!htmlk_m5_offimage_noerr_owned(1U,&tail,false));
    tail.live_frames=6U;
    tail.has_active_app=false;
    assert(!htmlk_m5_offimage_noerr_owned(3U,&tail,false));
    tail.has_active_app=true;
    tail.already_terminated=true;
    assert(!htmlk_m5_offimage_noerr_owned(1U,&tail,false));
    tail.already_terminated=false;
    tail.expected_if=false;
    assert(!htmlk_m5_offimage_noerr_owned(3U,&tail,false));
    tail.expected_if=true;
    tail.rflags|=UINT64_C(1)<<17;
    assert(!htmlk_m5_offimage_noerr_owned(1U,&tail,false));
    tail.rflags=0x202U;
    tail.saved_main_rsp=0U;
    assert(!htmlk_m5_offimage_noerr_owned(3U,&tail,false));
    tail.saved_main_rsp=UINT64_C(0xffff800000300000);
    /* No-NX executable stack page: one-past-page RIP = HTMLK_M4_USER_STACK. */
    tail.rip=HTMLK_M4_USER_STACK; tail.code_bytes=64U;
    assert(htmlk_m5_offimage_noerr_owned(1U,&tail,true));
    assert(htmlk_m5_offimage_noerr_owned(3U,&tail,true));
    assert(!htmlk_m5_offimage_noerr_owned(1U,&tail,false)); /* NX: not executable */
    assert(!htmlk_m5_offimage_noerr_owned(3U,&tail,false));
    assert(!htmlk_m5_offimage_noerr_owned(0U,&tail,true));
    assert(!htmlk_m5_offimage_noerr_owned(6U,&tail,true));
    assert(!htmlk_m5_offimage_noerr_owned(16U,&tail,true));
    tail.rip=HTMLK_M4_USER_STACK+1U;      /* two past stack page: reject */
    assert(!htmlk_m5_offimage_noerr_owned(1U,&tail,true));
    assert(!htmlk_m5_offimage_noerr_owned(3U,&tail,true));
    struct htmlk_m5_bad_gp_owner gpt = gp;
    gpt.frame.rip=user_base+64U; gpt.frame.code_bytes=64U;
    gpt.frame.user_rsp=0U; gpt.frame.cs=0x2bU; gpt.frame.ss=0x33U;
    gpt.frame.rflags=0x202U; gpt.frame.live_frames=6U; gpt.frame.expected_if=true;
    gpt.frame.has_active_app=true; gpt.frame.already_terminated=false;
    gpt.frame.active_cr3=gpt.frame.owned_cr3; gpt.frame.saved_cr3=0x3000U;
    gpt.frame.saved_main_rsp=UINT64_C(0xffff800000300000);
    gpt.frame.frame_address=gpt.frame.tss_rsp0-40U;
    gpt.error_word_address=gpt.frame.tss_rsp0-48U;
    gpt.error_code=0U;
    assert(htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.frame.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(htmlk_m5_offimage_gp_owned(&gpt,false)); /* valid RSP is owned */
    gpt.frame.user_rsp=0U;
    gpt.error_code=0x8U;assert(htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.error_code=1U;assert(!htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.error_code=0U;
    gpt.error_word_address+=8U;assert(!htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.error_word_address-=16U;assert(!htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.error_word_address+=8U;
    gpt.frame.frame_address=gpt.frame.tss_rsp0-48U;
    assert(!htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.frame.frame_address=gpt.frame.tss_rsp0-40U;
    gpt.frame.rip=user_base+63U;assert(!htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.frame.rip=user_base+4096U;assert(!htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.frame.rip=user_base+64U;
    gpt.frame.cs=8U;assert(!htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.frame.cs=0x2bU;
    gpt.frame.live_frames=5U;assert(!htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.frame.live_frames=6U;
    gpt.frame.already_terminated=true;
    assert(!htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.frame.already_terminated=false;
    gpt.frame.has_active_app=false;
    assert(!htmlk_m5_offimage_gp_owned(&gpt,false));
    gpt.frame.has_active_app=true;
    assert(!htmlk_m5_offimage_gp_owned(NULL,false));
    assert(!htmlk_m5_offimage_gp_owned(NULL,true));
    /* N-1: out-of-image #SS(0) keeps the same RSP0-48 error word / RSP0-40
     * frame geometry and owner rules as out-of-image #GP, error word 0 only. */
    struct htmlk_m5_bad_gp_owner sst = gpt;
    assert(htmlk_m5_offimage_ss_owned(&sst,false));
    sst.frame.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(htmlk_m5_offimage_ss_owned(&sst,false)); /* valid RSP owned */
    sst.frame.user_rsp=0U;
    const uint64_t sst_fatal_words[] = {
        1U, 2U, 4U, 5U, 6U, 7U, 0x8U, 0x10U, 0x28U, 0x2bU, 0x7fbU, 0x802U,
        0x10000U, UINT64_C(0x8000000000000002), UINT64_C(0xffffffffffffffff)
    };
    for (unsigned i=0;i<sizeof(sst_fatal_words)/sizeof(sst_fatal_words[0]);
         ++i) {
        sst.error_code=sst_fatal_words[i];
        assert(!htmlk_m5_offimage_ss_owned(&sst,false));
    }
    for (uint64_t word=0;word<=UINT64_C(0xffff);++word) {
        sst.error_code=word;
        assert(htmlk_m5_offimage_ss_owned(&sst,false)==(word==0U));
    }
    sst.error_code=0U;
    sst.error_word_address+=8U;
    assert(!htmlk_m5_offimage_ss_owned(&sst,false));sst.error_word_address-=8U;
    sst.error_word_address-=8U;
    assert(!htmlk_m5_offimage_ss_owned(&sst,false));sst.error_word_address+=8U;
    sst.frame.frame_address=sst.frame.tss_rsp0-48U;
    assert(!htmlk_m5_offimage_ss_owned(&sst,false));
    sst.frame.frame_address=sst.frame.tss_rsp0-40U;
    sst.frame.rip=user_base+63U;
    assert(!htmlk_m5_offimage_ss_owned(&sst,false));
    sst.frame.rip=user_base+4096U;
    assert(!htmlk_m5_offimage_ss_owned(&sst,false)); /* NX: fetch refused */
    assert(htmlk_m5_offimage_ss_owned(&sst,true));   /* no NX: exec stack */
    sst.frame.rip=user_base+64U;
    sst.frame.cs=8U;assert(!htmlk_m5_offimage_ss_owned(&sst,false));
    sst.frame.cs=0x2bU;
    sst.frame.ss=0x10U;assert(!htmlk_m5_offimage_ss_owned(&sst,false));
    sst.frame.ss=0x33U;
    sst.frame.active_cr3=sst.frame.saved_cr3;
    assert(!htmlk_m5_offimage_ss_owned(&sst,false));
    sst.frame.active_cr3=sst.frame.owned_cr3;
    sst.frame.live_frames=5U;
    assert(!htmlk_m5_offimage_ss_owned(&sst,false));sst.frame.live_frames=6U;
    sst.frame.has_active_app=false;
    assert(!htmlk_m5_offimage_ss_owned(&sst,false));sst.frame.has_active_app=true;
    sst.frame.already_terminated=true;
    assert(!htmlk_m5_offimage_ss_owned(&sst,false));
    sst.frame.already_terminated=false;
    sst.frame.expected_if=false;
    assert(!htmlk_m5_offimage_ss_owned(&sst,false));sst.frame.expected_if=true;
    assert(!htmlk_m5_offimage_ss_owned(NULL,false));
    assert(!htmlk_m5_offimage_ss_owned(NULL,true));
    struct htmlk_m5_bad_pf_owner off = pf;
    off.ist2_top=UINT64_C(0xffff800000200000);
    off.frame.tss_rsp0=off.ist2_top;
    off.frame.frame_address=off.ist2_top-40U;
    off.error_word_address=off.ist2_top-48U;
    off.frame.rip=user_base+64U; off.frame.code_bytes=64U;
    off.frame.cs=0x2bU; off.frame.ss=0x33U; off.frame.rflags=0x202U;
    off.frame.user_rsp=0U; off.frame.live_frames=6U; off.frame.expected_if=true;
    off.frame.has_active_app=true; off.frame.already_terminated=false;
    off.frame.active_cr3=off.frame.owned_cr3; off.frame.saved_cr3=0x3000U;
    off.frame.saved_main_rsp=UINT64_C(0xffff800000300000);
    off.error_code=4U; off.cr2=0U;
    assert(htmlk_m5_offimage_pf_owned(&off,false)); /* code-tail data fault */
    off.error_code=6U; off.cr2=UINT64_C(0xffffffff80001000);
    assert(htmlk_m5_offimage_pf_owned(&off,false)); /* CR2 is not bounded */
    off.frame.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(htmlk_m5_offimage_pf_owned(&off,false)); /* a valid RSP is owned */
    off.frame.user_rsp=0U;
    off.cr2=0U;
    for (unsigned e=0;e<256U;++e) {
        off.error_code=e;
        const bool data_form = e==4U || e==5U || e==6U || e==7U;
        assert(htmlk_m5_offimage_pf_owned(&off,false)==data_form);
    }
    off.frame.rip=UINT64_C(0xffffffff80000000);
    off.cr2=off.frame.rip; off.error_code=0x15U;
    assert(htmlk_m5_offimage_pf_owned(&off,false)); /* present, supervisor */
    off.frame.rip=UINT64_C(0xffff800000000000);
    off.cr2=off.frame.rip; off.error_code=0x14U;
    assert(htmlk_m5_offimage_pf_owned(&off,false)); /* not present at all */
    off.cr2+=1U;
    assert(!htmlk_m5_offimage_pf_owned(&off,false)); /* RIP != CR2 and no boundary span */
    /* M5 H-1: page-spanning instruction fetch from the code-page tail into the
     * next (NX stack) page: RIP is the instruction start in the tail, CR2 is
     * the first byte of the next page. */
    off.frame.rip=user_base+0xFFFU; off.cr2=user_base+0x1000U;
    off.error_code=0x15U;
    assert(htmlk_m5_offimage_pf_owned(&off,false));
    off.error_code=0x14U;
    assert(htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(htmlk_m5_offimage_pf_owned(&off,false)); /* valid RSP owned too */
    off.frame.user_rsp=0U;
    off.frame.rip=user_base+0xFF2U;      /* 14 ahead: 15-byte instruction */
    off.error_code=0x15U;
    assert(htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.rip=user_base+0xFF1U;      /* 15 ahead needs a 16-byte instr */
    assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.rip=user_base+0xFF0U;      /* 16 ahead: too far */
    assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.rip=user_base+0xFFFU; off.cr2=user_base+0xFFEU;
    assert(!htmlk_m5_offimage_pf_owned(&off,false)); /* CR2 behind RIP */
    off.cr2=user_base+0x1010U;
    assert(!htmlk_m5_offimage_pf_owned(&off,false)); /* not the adjacent page start */
    off.cr2=user_base+0x1000U; off.error_code=4U;
    assert(htmlk_m5_offimage_pf_owned(&off,false)); /* code-tail data fault, CR2 free */
    off.error_code=0x15U;
    off.frame.rip=user_base+3U;          /* in-image RIP is not a spanning source */
    off.cr2=user_base+0x1000U;
    assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.rip=user_base+0xFFFU; off.cr2=user_base+0x1000U;
    off.frame.code_bytes=0U;
    assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.code_bytes=64U;
    off.frame.rip=HTMLK_M4_USER_STACK-2U; off.cr2=HTMLK_M4_USER_STACK;
    off.error_code=0x14U;
    assert(!htmlk_m5_offimage_pf_owned(&off,false)); /* NX stack: fetch refused */
    assert(htmlk_m5_offimage_pf_owned(&off,true));   /* no NX: spanning exec stack */
    off.frame.rip=UINT64_C(0xffffffff80000000);
    off.cr2=off.frame.rip+1U; off.error_code=0x15U;
    assert(!htmlk_m5_offimage_pf_owned(&off,false)); /* supervisor half not owned */
    off.frame.rip=user_base+64U; off.error_code=4U; off.cr2=0U;
    assert(htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.rip=UINT64_C(0xffff800000000000);
    off.cr2=off.frame.rip; off.error_code=0x14U;
    assert(htmlk_m5_offimage_pf_owned(&off,false)); /* not present at all */
    off.cr2=off.frame.rip;
    off.frame.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.user_rsp=0U;
    /* A data fault inside the verified image stays with the strict gates: this
     * gate owns out-of-image executable bytes only. (A fetch fault with an
     * in-image RIP==CR2 cannot happen because that page is executable.) */
    off.frame.rip=user_base+3U; off.error_code=4U; off.cr2=0U;
    assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.rip=user_base+64U; off.error_code=4U; off.cr2=0U;
    off.ist2_top+=16U;assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.ist2_top-=16U;
    off.frame.tss_rsp0+=16U;assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.tss_rsp0-=16U;
    off.frame.frame_address-=8U;assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.frame_address+=8U;
    off.error_word_address-=8U;assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.error_word_address+=8U;
    off.frame.cs=8U;assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.cs=0x2bU;
    off.frame.ss=0x10U;assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.ss=0x33U;
    off.frame.active_cr3=off.frame.saved_cr3;
    assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.active_cr3=off.frame.owned_cr3;
    off.frame.live_frames=5U;assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.live_frames=6U;
    off.frame.has_active_app=false;assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.has_active_app=true;
    off.frame.already_terminated=true;
    assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.already_terminated=false;
    off.frame.expected_if=false;assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.expected_if=true;
    off.frame.code_bytes=0U;assert(!htmlk_m5_offimage_pf_owned(&off,false));
    off.frame.code_bytes=64U;
    off.frame.rip=HTMLK_M4_USER_STACK-8U;
    assert(!htmlk_m5_offimage_pf_owned(&off,false)); /* NX: fetch refused */
    assert(htmlk_m5_offimage_pf_owned(&off,true));   /* no NX: exec stack */
    off.frame.rip=user_base+64U;
    assert(!htmlk_m5_bad_pf_stack_owned(&off));      /* strict gates unchanged */
    assert(!htmlk_m5_nx_stack_fault_owned(&off));
    assert(!htmlk_m5_offimage_pf_owned(NULL,false));
    assert(!htmlk_m5_offimage_pf_owned(NULL,true));
    /* The header-inline architected CPL3 #GP classifier shared with the dual
     * runtime must agree with the exported unit on every 16-bit error word and
     * reject any 64-bit word carrying bits outside the architected word. */
    const uint64_t inline_boundary_words[] = {
        UINT64_C(0x10000), UINT64_C(0x1fffa),
        UINT64_C(0x7fffffffffffffff), UINT64_C(0x8000000000000000),
        UINT64_C(0xffffffffffffffff), UINT64_C(0x00000000ffff0000),
        UINT64_C(0x0000000000010002)
    };
    for (uint64_t word=0; word<=UINT64_C(0xffff); ++word) {
        assert(htmlk_m5_gp_selector_error_inline(word) ==
               htmlk_m5_gp_selector_error(word));
        assert(htmlk_m5_gp_idt_error_inline(word) ==
               htmlk_m5_gp_idt_error(word));
        assert(htmlk_m5_gp_user_error_inline(word) ==
               htmlk_m5_gp_user_error(word));
    }
    for (unsigned i=0; i<sizeof(inline_boundary_words)/
                          sizeof(inline_boundary_words[0]); ++i) {
        const uint64_t word=inline_boundary_words[i];
        assert(!htmlk_m5_gp_selector_error_inline(word) &&
               !htmlk_m5_gp_selector_error(word));
        assert(!htmlk_m5_gp_idt_error_inline(word) &&
               !htmlk_m5_gp_idt_error(word));
        assert(!htmlk_m5_gp_user_error_inline(word) &&
               !htmlk_m5_gp_user_error(word));
    }
    /* Retirement-only RFLAGS ownership: every combination of the low 18
     * bits. Bit 1 must be set; IOPL (12-13) and VM (17) are never
     * CPL3-settable and stay fail-stop; NT (14) and the other user-settable
     * bits (CF..OF, TF, DF, IF, RF, AC) are admitted. */
    for (uint64_t f=0; f<(UINT64_C(1)<<19); ++f) {
        const bool want = (f & 2U) != 0 && (f & (UINT64_C(3)<<12)) == 0 &&
                          (f & (UINT64_C(1)<<17)) == 0;
        assert(htmlk_m5_user_retire_rflags_inline(f) == want);
    }
    assert(htmlk_m5_user_retire_rflags_inline(UINT64_C(0x4202)));
    assert(htmlk_m5_user_retire_rflags_inline(UINT64_C(0x44302)));
    assert(!htmlk_m5_user_retire_rflags_inline(UINT64_C(0x4200)));
    assert(!htmlk_m5_user_retire_rflags_inline(UINT64_C(0x5202)));
    assert(!htmlk_m5_user_retire_rflags_inline(UINT64_C(0x24202)));
    /* The strict resume predicate (single-shell syscall resume, dual
     * resumable, timeout and preempt guards) requires the same bits plus
     * the build's expected IF value, and rejects CPL3-settable NT=1; clean
     * resume RFLAGS pass. Timeout/dual always expect IF=1; a non-timeout
     * single shell enters CPL3 with IF=0 (boot/user_entry.S). */
    assert(htmlk_m5_user_resume_rflags_inline(UINT64_C(0x202), true));
    assert(htmlk_m5_user_resume_rflags_inline(UINT64_C(0x246), true));
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x2), true)); /* no IF */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x200), true)); /* bit1 */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x4202), true)); /* NT */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x1202), true)); /* IOPL1 */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x2202), true)); /* IOPL2 */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x3202), true)); /* IOPL3 */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x20202), true)); /* VM */
    assert(htmlk_m5_user_resume_rflags_inline(UINT64_C(0x2), false)); /* IF=0 ok */
    assert(htmlk_m5_user_resume_rflags_inline(UINT64_C(0x46), false));
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x202), false)); /* IF */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x246), false)); /* IF */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x0), false)); /* bit1 */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x4002), false)); /* NT */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x1002), false)); /* IOPL1 */
    assert(!htmlk_m5_user_resume_rflags_inline(UINT64_C(0x20002), false)); /* VM */
    for (uint64_t f=0; f<(UINT64_C(1)<<19); ++f) {
        const bool clear=(f&UINT64_C(0x2))!=0 &&
            (f&(UINT64_C(3)<<12|UINT64_C(1)<<14|UINT64_C(1)<<17))==0;
        assert(htmlk_m5_user_resume_rflags_inline(f,true)==
               (clear && (f&UINT64_C(0x200))!=0));
        assert(htmlk_m5_user_resume_rflags_inline(f,false)==
               (clear && (f&UINT64_C(0x200))==0));
        assert(!htmlk_m5_user_resume_rflags_inline(f,true) ||
               htmlk_m5_user_retire_rflags_inline(f));
        assert(!htmlk_m5_user_resume_rflags_inline(f,false) ||
               htmlk_m5_user_retire_rflags_inline(f));
    }
    /* The strict frame gate admits an NT=1 CPL3 exception for every owned
     * vector/error form, and still rejects IOPL/VM and a missing bit 1. */
#define NT_GOOD(v,e,fl) ok(v,HTMLK_M4_USER_BASE,0x2bU,fl,HTMLK_M4_USER_STACK-16U,0x33U,e,0x2000U,0x2000U,64U)
    assert(NT_GOOD(6U,0,0x4202U)); assert(NT_GOOD(0U,0,0x4202U));
    assert(NT_GOOD(1U,0,0x4302U)); assert(NT_GOOD(3U,0,0x4202U));
    assert(NT_GOOD(13U,0,0x4202U)); assert(NT_GOOD(13U,0x4U,0x4202U));
    assert(NT_GOOD(14U,7,0x4202U)); assert(NT_GOOD(16U,0,0x4202U));
    assert(NT_GOOD(12U,0,0x4202U)); assert(!NT_GOOD(12U,1,0x4202U));
    assert(!NT_GOOD(6U,0,0x4200U)); assert(!NT_GOOD(6U,0,0x7202U));
    assert(!NT_GOOD(6U,0,0x24202U)); assert(!NT_GOOD(13U,1,0x4202U));
    assert(!NT_GOOD(14U,0x14,0x4202U));
#undef NT_GOOD
    puts("M5-E1 USER EXCEPTION FRAME/CR3/SEL/ERR GUARDS PASS");
}

#include "user_fault_policy.h"
#include "user_pages.h"
#include "user_image.h"

bool htmlk_m5_user_fault_frame_valid(unsigned vector, uint64_t rip,
                                    uint64_t cs, uint64_t flags,
                                    uint64_t rsp, uint64_t ss,
                                    uint64_t error, uint64_t current_cr3,
                                    uint64_t user_cr3, uint64_t code_bytes) {
    /* A legitimate CPU exception from CPL3 requires a five-word IRET frame.
     * Never evaluate the RSP/SS fields of a CPL0 interrupt frame. */
    if (cs != UINT64_C(0x2b) || ss != UINT64_C(0x33) ||
        code_bytes == 0 || code_bytes > HTMLK_HKE_MAX_CODE_BYTES ||
        rip < HTMLK_M4_USER_BASE ||
        /* #DB/#BP are trap-class exceptions: saved RIP points *after*
         * ICEBP/INT3, possibly one-past-the-last code byte. #DE, #UD and
         * #MF and other fault-class vectors must refer to an executed
         * code byte: #MF reports the x87/WAIT instruction that detected
         * the pending error, never a not-yet-executed boundary. */
        ((vector == 1U || vector == 3U)
         ? rip - HTMLK_M4_USER_BASE > code_bytes
         : rip - HTMLK_M4_USER_BASE >= code_bytes) ||
        rsp <= HTMLK_M4_USER_BASE + 4096U ||
        rsp > HTMLK_M4_USER_STACK ||
        !htmlk_m5_user_retire_rflags_inline(flags) ||
        user_cr3 == 0 || (user_cr3 & UINT64_C(4095)) != 0 ||
        current_cr3 != user_cr3) return false;
    if (vector == 0U || vector == 1U || vector == 3U ||
        vector == 6U || vector == 16U)
        return error == 0;
    if (vector == 13U)
        /* Error 0 is the privileged-instruction form this gate has always
         * admitted; a legacy selector error word is a second, equally
         * user-origin form that must not fail-stop the shell; a CPL3
         * `int n` gate fault adds the IDT index form. */
        return htmlk_m5_gp_user_error(error);
    if (vector == 12U)
        /* On real hardware and KVM a CPL3 non-canonical RSP/RBP stack
         * reference is #SS(0), not #GP(0) (QEMU TCG misreports it, #928/#4205).
         * Only error word 0 is owned user state; every nonzero #SS word
         * stays fail-stop. */
        return htmlk_m5_ss_user_error(error);
    if (vector == 14U)
        /* Exactly the four CPL3 data forms this kernel's private page tables
         * can produce from an in-image instruction: not-present read/write
         * (4/6) and present protection read/write (5/7). RSVD, instruction
         * fetch, PK and SS bits can never come from valid user code here, so
         * they stay fail-stop instead of retiring a task over a kernel-side
         * page-table or provenance defect. */
        return error == 4U || error == 5U || error == 6U || error == 7U;
    return false;
}

/* Unlike INT80/x2APIC 160-byte frames, CPU #DE/#UD without error codes
 * enters with exactly five 64-bit CPU words: RIP, CS, RFLAGS, RSP, SS.
 * TSS.RSP0 and the original private-user CR3 are supervisor-owned values.
 * This narrow fallback MUST NOT rescue a kernel-origin or unexpected fault. */
/* Strictly two fault-class no-error-code vectors. Other no-error-code
 * exceptions (#DB/#BP) are traps with different saved RIP semantics;
 * error-code exceptions (#GP/#PF) use a different CPU frame size. */
bool htmlk_m5_bad_noerr_fault_vector(unsigned vector) {
    return vector == 0U || vector == 6U;
}

/* #MF is the third fault-class, no-error-code vector. It is classified
 * separately so the #DE/#UD proof keeps its exact two-vector contract. */
bool htmlk_m5_bad_fpu_fault_vector(unsigned vector) {
    return vector == 16U;
}

/* Shared strict provenance. Frame size/layout is checked separately by each
 * vector-specific wrapper; never turn this helper into a generic fault pass. */
static bool cpu_owner_valid(const struct htmlk_m5_bad_noerr_owner *c) {
    if (!c || !c->has_active_app || c->already_terminated ||
        c->live_frames != 6U ||
        c->tss_rsp0 < UINT64_C(48) ||
        (c->tss_rsp0 & UINT64_C(15)) != 0 ||
        (c->tss_rsp0 >> 48U) != UINT64_C(0xffff) ||
        (c->tss_rsp0 & (UINT64_C(1) << 47)) == 0 ||
        c->cs != UINT64_C(0x2b) || c->ss != UINT64_C(0x33) ||
        !htmlk_m5_user_retire_rflags_inline(c->rflags) ||
        (((c->rflags >> 9U) & UINT64_C(1)) != (uint64_t)c->expected_if) ||
        c->code_bytes == 0 || c->code_bytes > HTMLK_HKE_MAX_CODE_BYTES ||
        c->owned_cr3 == 0 || (c->owned_cr3 & UINT64_C(4095)) != 0 ||
        c->active_cr3 != c->owned_cr3 ||
        c->saved_cr3 == 0 || c->saved_cr3 == c->owned_cr3 ||
        c->saved_main_rsp == 0 ||
        (c->saved_main_rsp >> 48U) != UINT64_C(0xffff) ||
        (c->saved_main_rsp & (UINT64_C(1) << 47)) == 0)
        return false;
    return true;
}

static bool bad_rsp_owner_valid(const struct htmlk_m5_bad_noerr_owner *c) {
    if (!cpu_owner_valid(c) || c->rip < HTMLK_M4_USER_BASE ||
        c->rip - HTMLK_M4_USER_BASE >= c->code_bytes) return false;
    /* Only an actually bad user stack can use this exception-specific
     * fallback. Valid-stack CPU exceptions still use the strict policy. */
    return c->user_rsp <= HTMLK_M4_USER_BASE + UINT64_C(4096) ||
           c->user_rsp > HTMLK_M4_USER_STACK;
}

/* The original no-error-code proof still only accepts the exact five-word
 * frame and never enables #GP by itself. */
bool htmlk_m5_bad_noerr_stack_owned(const struct htmlk_m5_bad_noerr_owner *c) {
    return c && c->frame_address == c->tss_rsp0 - UINT64_C(40) &&
           bad_rsp_owner_valid(c);
}

/* #MF: identical exact five-qword frame and bad-user-RSP owner contract,
 * published as its own entry point so no other vector inherits it by
 * accident and a reviewer can see the #MF gate independently. */
bool htmlk_m5_bad_fpu_stack_owned(const struct htmlk_m5_bad_noerr_owner *c) {
    return c && c->frame_address == c->tss_rsp0 - UINT64_C(40) &&
           bad_rsp_owner_valid(c);
}

/* Trap-class #DB/#BP save RIP *after* the trap opcode, including the
 * exact one-past-end byte. Preserve all original strict owner checks and
 * special-case only the trusted CPU trap RIP bound in a local copy.
 * Fault-class #DE/#UD, #GP and #PF continue to reject code-end RIP. */
bool htmlk_m5_bad_trap_stack_owned(unsigned vector,
                                   const struct htmlk_m5_bad_noerr_owner *ctx) {
    if ((vector != 1U && vector != 3U) || !ctx ||
        ctx->frame_address != ctx->tss_rsp0 - UINT64_C(40) ||
        ctx->rip <= HTMLK_M4_USER_BASE)
        return false;
    struct htmlk_m5_bad_noerr_owner owner = *ctx;
    if (owner.code_bytes != 0 && owner.code_bytes <= HTMLK_HKE_MAX_CODE_BYTES &&
        owner.rip - HTMLK_M4_USER_BASE == owner.code_bytes) {
        owner.rip -= 1U; /* validate previous instruction within bound */
    }
    return bad_rsp_owner_valid(&owner);
}

/* #GP(selector) error word: bits 15:3 hold a 13-bit selector index and
 * bits 2:0 are TI/IDT/EXT. A CPL3 segment-register load can only present
 * a GDT/LDT selector form, so require a non-zero 16-bit word with EXT=0
 * and IDT=0; TI and the index may be anything. Index 0 with TI=1 (LDT
 * selector 0x4..0x7, no LDT) is architected CPL3 state and the CPU pushes
 * word 0x0004. Anything else (external-event bit, IDT bit, word 0,
 * non-16-bit value) is never produced by a user instruction and stays
 * fail-stop. */
bool htmlk_m5_gp_selector_error(uint64_t error) {
    return htmlk_m5_gp_selector_error_inline(error);
}

/* CPL3 `int n` with a gate this kernel does not publish for user calls: the
 * CPU reports the gate it could not use as vector*8 + 2 (EXT=0, IDT=1, TI=0).
 * A present-but-DPL0 gate and a not-present gate are the same two-byte
 * instruction, so both are owned user state and neither may fail-stop the
 * shell. Exactly bits 0..15, the low three bits are 0b010, and the index stays
 * inside the 256 architected IDT vectors; the external-event bit (EXT) and the
 * TI bit, a 32-bit word, and an out-of-range index stay fail-stop. */
bool htmlk_m5_gp_idt_error(uint64_t error) {
    return htmlk_m5_gp_idt_error_inline(error);
}

/* The three architected user-origin #GP error-word forms. Deliberately a
 * union and not a widening of either single-form predicate: a caller can still
 * ask for exactly one form, and every word outside this union stays fatal. */
bool htmlk_m5_gp_user_error(uint64_t error) {
    return htmlk_m5_gp_user_error_inline(error);
}

/* #SS(0) is the only CPL3 #SS form this kernel can raise. */
bool htmlk_m5_ss_user_error(uint64_t error) {
    return htmlk_m5_ss_user_error_inline(error);
}

/* CPU #GP pushes an extra 8-byte error word BEFORE five IRET words.
 * GCC passes f pointing at the first IRET word (RIP), NOT the error code.
 * Require both exact words relative to the *trusted* TSS.RSP0, plus a CPU
 * error word that is one of the three architected user-origin forms proven
 * by htmlk_m5_gp_user_error(): privilege/address 0, legacy selector, or the
 * IDT index of a CPL3 `int n` gate fault (M5-E3-U). */
bool htmlk_m5_bad_gp_stack_owned(const struct htmlk_m5_bad_gp_owner *ctx) {
    if (!ctx || ctx->frame.tss_rsp0 < UINT64_C(48) ||
        !htmlk_m5_gp_user_error(ctx->error_code) ||
        ctx->error_word_address != ctx->frame.tss_rsp0 - UINT64_C(48) ||
        ctx->frame.frame_address != ctx->frame.tss_rsp0 - UINT64_C(40) ||
        ctx->error_word_address != ctx->frame.frame_address - UINT64_C(8))
        return false;
    return bad_rsp_owner_valid(&ctx->frame);
}

/* #SS(0) pushes its error word at RSP0-48 and the five-word IRET frame at
 * RSP0-40, exactly like #GP. The frame geometry and bad-user-RSP owner proof
 * are identical; only error word 0 is admitted, so no #GP selector/IDT word
 * can ever enter through this gate. */
bool htmlk_m5_bad_ss_stack_owned(const struct htmlk_m5_bad_gp_owner *ctx) {
    if (!ctx || ctx->frame.tss_rsp0 < UINT64_C(48) ||
        !htmlk_m5_ss_user_error(ctx->error_code) ||
        ctx->error_word_address != ctx->frame.tss_rsp0 - UINT64_C(48) ||
        ctx->frame.frame_address != ctx->frame.tss_rsp0 - UINT64_C(40) ||
        ctx->error_word_address != ctx->frame.frame_address - UINT64_C(8))
        return false;
    return bad_rsp_owner_valid(&ctx->frame);
}

/* Only scoped user-origin #PF: present-page 5/7 (supervisor read, code-page
 * write or supervisor write) or nonpresent guard 4/6. A kernel fault or a
 * fault delivered to some other stack can never use this emergency
 * user-process retirement. */
static bool pf_frame_owned(const struct htmlk_m5_bad_pf_owner *ctx) {
    if (!ctx || ctx->ist2_top == 0 ||
        ctx->frame.tss_rsp0 != ctx->ist2_top ||
        ctx->frame.tss_rsp0 < UINT64_C(48) ||
        ctx->error_word_address != ctx->ist2_top - UINT64_C(48) ||
        ctx->frame.frame_address != ctx->ist2_top - UINT64_C(40) ||
        ctx->error_word_address != ctx->frame.frame_address - UINT64_C(8))
        return false;
    return cpu_owner_valid(&ctx->frame);
}

bool htmlk_m5_bad_pf_stack_owned(const struct htmlk_m5_bad_pf_owner *ctx) {
    if (!pf_frame_owned(ctx)) return false;
    if (ctx->error_code == 5U) {
        /* Read access from CPL3 to a privileged canonical high address. */
        if (ctx->cr2 < UINT64_C(0xffff800000000000)) return false;
    } else if (ctx->error_code == 7U) {
        /* CPL3 protection-violation write: its private mapped RX code page,
         * or any present supervisor page (the write form of the error-5
         * read above, e.g. a store to the inherited kernel mapping). */
        const bool code_page = ctx->cr2 >= HTMLK_M4_USER_BASE &&
                               ctx->cr2 - HTMLK_M4_USER_BASE < UINT64_C(4096);
        if (!code_page && ctx->cr2 < UINT64_C(0xffff800000000000)) return false;
    } else if (ctx->error_code == 4U || ctx->error_code == 6U) {
        /* Nonpresent user data access only to the immediately adjacent
         * unmapped guard page. The private page table wires only entries
         * 0 (code) and 1 (stack); no mapping or fault fixup is performed. */
        if (ctx->cr2 < HTMLK_M4_USER_STACK ||
            ctx->cr2 - HTMLK_M4_USER_STACK >= UINT64_C(4096)) return false;
    } else {
        return false;
    }
    return bad_rsp_owner_valid(&ctx->frame);
}

/* M5-E3-V: a poisoned stack pointer, not the guard page.
 *
 * Every earlier bad-user-RSP gate proves ownership without trusting a user
 * register; the #PF one additionally required CR2 to be the page above the
 * stack top (M5-E3-H/J). That bound only describes faults made by a task whose
 * RSP is still valid. Once the RSP itself is outside the task's two mapped
 * private pages, a real stack instruction faults wherever that pointer plus its
 * displacement lands: `push`/`call` with RSP = 0 write 0xFFFFFFFFFFFFFFF8,
 * `pop` reads 0, `mov 0x1000(%rsp),%rax` reads 0x1000, and RSP at the code page
 * base pushes into BASE-8. Real QEMU delivered each of those as a genuine CPL3
 * #PF (error 4 or 6, M3_IST_PF_STACK_OK) and the whole shell exited 45, because
 * no gate admitted a stack-derived address outside the single guard page.
 *
 * The provenance is unchanged and does not need CR2: the exact six-qword CPU
 * frame and error word sit at the trusted IST2 top, CS/SS are CPL3, the active
 * CR3 is the task's own private root, six frames are live, the saved kernel
 * CR3/stack are the trusted originals, no earlier retirement happened, and the
 * saved user RSP is already poisoned. A supervisor-origin #PF can never present
 * that frame and never carries U/S=1. So only the address bound changes here:
 * CR2 must be outside the two mapped private pages, and no mapping, fixup or
 * instruction retry is performed. Present-page forms keep their own gates. */
static bool pf_mapped_private_page(uint64_t address) {
    if (address - HTMLK_M4_USER_BASE < UINT64_C(4096)) return true;
    return address >= HTMLK_M4_USER_STACK - UINT64_C(4096) &&
           address < HTMLK_M4_USER_STACK;
}

bool htmlk_m5_bad_pf_poisoned_sp_owned(const struct htmlk_m5_bad_pf_owner *ctx) {
    if (!pf_frame_owned(ctx) ||
        (ctx->error_code != 4U && ctx->error_code != 6U) ||
        pf_mapped_private_page(ctx->cr2))
        return false;
    return bad_rsp_owner_valid(&ctx->frame);
}

/* Exact present/user/instruction-fetch protection error (P|U|I).
 * Unlike data faults, saved RIP is the attempted stack instruction;
 * never pretend it is a valid executable RIP or retry it. */
bool htmlk_m5_nx_stack_fault_owned(const struct htmlk_m5_bad_pf_owner *ctx) {
    return pf_frame_owned(ctx) && ctx->error_code == 21U &&
           ctx->frame.rip == ctx->cr2 &&
           ctx->cr2 >= HTMLK_M4_USER_BASE + UINT64_C(4096) &&
           ctx->cr2 < HTMLK_M4_USER_STACK;
}

/* M5-E3-S / 1: the executable tail of the task's own code page.
 *
 * The verified HKEX image occupies only the head of one private read-only
 * executable page; the loader zero-fills the remainder of that page. The CPU
 * does not know the image length, so a CPL3 branch into the tail really fetches
 * and executes those bytes. A fault there is still the owning task's own fault.
 * Exactly the tail is admitted here: an in-image RIP belongs to the strict and
 * bad-user-RSP gates already, and no address outside the code page (the private
 * hole, the stack page, the supervisor half) is ever admitted by this rule. */
bool htmlk_m5_code_tail_rip(uint64_t rip, uint64_t code_bytes) {
    if (code_bytes == 0 || code_bytes > HTMLK_HKE_MAX_CODE_BYTES ||
        rip < HTMLK_M4_USER_BASE ||
        rip - HTMLK_M4_USER_BASE >= UINT64_C(4096))
        return false;
    return rip - HTMLK_M4_USER_BASE >= code_bytes;
}

/* M5-E3-S / 2: the private stack page holds code only when the CPU cannot mark
 * it non-executable (no NX). On an NX CPU the fetch itself faults first and the
 * dedicated NX-stack gate owns it, so this range must never be admitted there.
 * The stack page is the one page directly below the trusted stack top. */
bool htmlk_m5_exec_stack_rip(uint64_t rip, bool stack_executable) {
    return stack_executable &&
           rip >= HTMLK_M4_USER_STACK - UINT64_C(4096) &&
           rip < HTMLK_M4_USER_STACK;
}

/* M5-E3-S / 3: the only two architectural CPL3 instruction-fetch page faults.
 * Not-present fetch is 0x14 (P=0,W=0,U=1,I=1) and a present but supervisor or
 * non-executable page is 0x15. A fetch fault saves the fetch address itself as
 * RIP, so RIP must equal CR2; no data access is involved and no reserved-bit
 * form (0x1c/0x1d) is admitted. */
bool htmlk_m5_refused_user_fetch(uint64_t error, uint64_t rip, uint64_t cr2) {
    return (error == UINT64_C(0x14) || error == UINT64_C(0x15)) && rip == cr2;
}

/* M5 H-1: a single x86-64 instruction may start on the last bytes of an owned
 * executable page and fetch the rest of its encoding (ModRM/immediate) from
 * the next page. The CPU then saves RIP at the instruction start and CR2 at
 * the first byte of the refused page, so RIP != CR2. Admit only a fetch fault
 * whose RIP is an owned executable user byte and whose CR2 is the first byte
 * of the immediately following page. The instruction byte at CR2 is the
 * (CR2 - RIP + 1)-th byte of that instruction, so CR2 - RIP must be at most 14
 * for the whole instruction to stay within the 15-byte x86-64 maximum length.
 * Non-fetch errors and far-away or backwards CR2 stay rejected; the unrelated
 * RIP == CR2 form keeps using the predicate above. */
bool htmlk_m5_spanning_user_fetch(uint64_t error, uint64_t rip, uint64_t cr2,
                                  uint64_t code_bytes, bool stack_executable) {
    if (error != UINT64_C(0x14) && error != UINT64_C(0x15)) return false;
    if (!htmlk_m5_code_tail_rip(rip, code_bytes) &&
        !htmlk_m5_exec_stack_rip(rip, stack_executable))
        return false;
    if (cr2 <= rip || cr2 - rip > UINT64_C(14)) return false;
    return cr2 == (rip | UINT64_C(0xFFF)) + UINT64_C(1);
}

/* M5 H-2: trap-class #DB/#BP save the post-instruction RIP, so an instruction
 * whose last byte is the last byte of an owned executable page reports RIP
 * exactly one page past it: BASE+4096 after the code-page tail, or STACK after
 * the no-NX executable stack page. Only those two exact boundary addresses,
 * only when RIP-1 is still an owned executable byte, and only for the two
 * trap-class vectors are admitted. Fault-class #DE/#UD/#MF keep rejecting
 * one-past-page RIPs. */
static bool offimage_trap_onepast_page(unsigned vector, uint64_t rip,
                                       uint64_t code_bytes,
                                       bool stack_executable) {
    if (vector != 1U && vector != 3U) return false;
    if (rip == HTMLK_M4_USER_BASE + UINT64_C(4096))
        return htmlk_m5_code_tail_rip(rip - UINT64_C(1), code_bytes);
    if (rip == HTMLK_M4_USER_STACK)
        return htmlk_m5_exec_stack_rip(rip - UINT64_C(1), stack_executable);
    return false;
}

/* No-error-code vector with an owned out-of-image executable RIP: the same
 * exact five-qword TSS.RSP0 frame and owner state as the strict gates, but the
 * saved user RSP is deliberately not inspected (valid or already poisoned). */
bool htmlk_m5_offimage_noerr_owned(unsigned vector,
                                   const struct htmlk_m5_bad_noerr_owner *ctx,
                                   bool stack_executable) {
    if (vector != 0U && vector != 1U && vector != 3U &&
        vector != 6U && vector != 16U)
        return false;
    return ctx && cpu_owner_valid(ctx) &&
           ctx->frame_address == ctx->tss_rsp0 - UINT64_C(40) &&
           (htmlk_m5_code_tail_rip(ctx->rip, ctx->code_bytes) ||
            htmlk_m5_exec_stack_rip(ctx->rip, stack_executable) ||
            offimage_trap_onepast_page(vector, ctx->rip, ctx->code_bytes,
                                       stack_executable));
}

/* #GP keeps its error word at RSP0-48 and its five-word frame at RSP0-40.
 * The admitted error words are the same three architected user-origin forms as
 * the strict #GP gate: privilege/address 0, legacy selector, IDT index. */
bool htmlk_m5_offimage_gp_owned(const struct htmlk_m5_bad_gp_owner *ctx,
                                bool stack_executable) {
    if (!ctx || !cpu_owner_valid(&ctx->frame) ||
        ctx->frame.tss_rsp0 < UINT64_C(48) ||
        !htmlk_m5_gp_user_error(ctx->error_code) ||
        ctx->error_word_address != ctx->frame.tss_rsp0 - UINT64_C(48) ||
        ctx->frame.frame_address != ctx->frame.tss_rsp0 - UINT64_C(40) ||
        ctx->error_word_address != ctx->frame.frame_address - UINT64_C(8))
        return false;
    return htmlk_m5_code_tail_rip(ctx->frame.rip, ctx->frame.code_bytes) ||
           htmlk_m5_exec_stack_rip(ctx->frame.rip, stack_executable);
}

/* Out-of-image #SS(0): same RSP0-48 error word / RSP0-40 frame geometry and
 * owner rules as the out-of-image #GP gate, but error word 0 only. */
bool htmlk_m5_offimage_ss_owned(const struct htmlk_m5_bad_gp_owner *ctx,
                                bool stack_executable) {
    if (!ctx || !cpu_owner_valid(&ctx->frame) ||
        ctx->frame.tss_rsp0 < UINT64_C(48) ||
        !htmlk_m5_ss_user_error(ctx->error_code) ||
        ctx->error_word_address != ctx->frame.tss_rsp0 - UINT64_C(48) ||
        ctx->frame.frame_address != ctx->frame.tss_rsp0 - UINT64_C(40) ||
        ctx->error_word_address != ctx->frame.frame_address - UINT64_C(8))
        return false;
    return htmlk_m5_code_tail_rip(ctx->frame.rip, ctx->frame.code_bytes) ||
           htmlk_m5_exec_stack_rip(ctx->frame.rip, stack_executable);
}

/* #PF is delivered to IST2. Two off-image forms are owned: a refused CPL3
 * instruction fetch (any target address, error 0x14/0x15, RIP == CR2, or a
 * page-spanning instruction whose CR2 is the next page) and a data fault
 * raised by the task's own out-of-image executable bytes (error 4..7). Such a
 * data fault's CR2 is whatever address those bytes addressed, so it is not
 * bounded here; the out-of-image executable RIP is the provenance. */
bool htmlk_m5_offimage_pf_owned(const struct htmlk_m5_bad_pf_owner *ctx,
                                bool stack_executable) {
    if (!pf_frame_owned(ctx)) return false;
    if (htmlk_m5_refused_user_fetch(ctx->error_code, ctx->frame.rip, ctx->cr2))
        return true;
    if (htmlk_m5_spanning_user_fetch(ctx->error_code, ctx->frame.rip,
                                     ctx->cr2, ctx->frame.code_bytes,
                                     stack_executable))
        return true;
    return (ctx->error_code == 4U || ctx->error_code == 5U ||
            ctx->error_code == 6U || ctx->error_code == 7U) &&
           (htmlk_m5_code_tail_rip(ctx->frame.rip, ctx->frame.code_bytes) ||
            htmlk_m5_exec_stack_rip(ctx->frame.rip, stack_executable));
}

#ifndef HTMLK_M5_USER_FAULT_POLICY_H
#define HTMLK_M5_USER_FAULT_POLICY_H
#include <stdbool.h>
#include <stdint.h>

/* Saved CPL3 RFLAGS that a *retirement* gate may treat as owned user state.
 * Reserved bit 1 must be set; IOPL (bits 12-13) and VM (bit 17) cannot be
 * changed by CPL3 code with IOPL 0, so a non-zero value there is kernel or
 * forged state and stays fail-stop. NT (bit 14) is different: POPF/POPFQ at
 * CPL3 may set it, so `pushfq; orq $0x4000,(%rsp); popfq` followed by any
 * fault is genuine self-inflicted user state. Exception and interrupt
 * delivery clear NT in the kernel's own RFLAGS, and no retirement path IRETs
 * through the retired task's saved frame, so admitting NT here never reaches
 * the IA-32e IRET NT #GP. Retirement is not resumption: every path that
 * would IRET back to CPL3 uses the strict counterpart
 * htmlk_m5_user_resume_rflags_inline() below (single-shell syscall resume,
 * dual-HKEX `resumable`, timeout and M4-D preempt frame checks), so an NT=1
 * task is retired, never resumed. IF is checked separately by each
 * retirement caller where it applies. */
static inline bool htmlk_m5_user_retire_rflags_inline(uint64_t flags) {
    return (flags & UINT64_C(0x2)) != 0 &&
           (flags & (UINT64_C(3) << 12 | UINT64_C(1) << 17)) == 0;
}
/* Saved CPL3 RFLAGS that a *resumption* gate may IRET back to.
 * The strict counterpart of the retirement proof above, shared inline by
 * every path that resumes CPL3 state: the single-shell INT 0x80 return, the
 * dual-HKEX `resumable` frame check, the x2APIC timeout frame validator and
 * the M4-D preempt frame guard. Reserved bit 1 must be set and IOPL
 * (bits 12-13), NT (bit 14) and VM (bit 17) must be clear. CPL3 POPFQ can set
 * NT, but IA-32e IRET of NT=1 is not a resumed state this kernel supports:
 * an NT=1 frame is retired by its owning gate, not resumed. IF (bit 9) must
 * equal `expected_if`: the single-shell entry leaves IF=0 unless
 * HTMLK_M5_USER_TIMEOUT enters with IF=1 (boot/user_entry.S), while the dual,
 * timeout and preempt validators always expect IF=1. Other flag bits
 * (CF..OF, TF, DF, RF, AC, ID) are left unrestricted. */
static inline bool htmlk_m5_user_resume_rflags_inline(uint64_t flags,
                                                       bool expected_if) {
    return (flags & UINT64_C(0x2)) != 0 &&
           (((flags >> 9U) & UINT64_C(1)) == (uint64_t)expected_if) &&
           (flags & (UINT64_C(3) << 12 | UINT64_C(1) << 14 |
                     UINT64_C(1) << 17)) == 0;
}
/* Pure validation; caller must additionally prove an active, owned process. */
bool htmlk_m5_user_fault_frame_valid(unsigned vector, uint64_t rip,
                                    uint64_t cs, uint64_t flags,
                                    uint64_t rsp, uint64_t ss,
                                    uint64_t error, uint64_t current_cr3,
                                    uint64_t user_cr3, uint64_t code_bytes);
/* Independently prove 5-word CPL3 #DE/#UD CPU frame on trusted TSS.RSP0.
 * Only a known live task with a BAD *user* RSP may be retired. No user
 * address is ever dereferenced; kernel/unowned/forged-origin faults fail. */
struct htmlk_m5_bad_noerr_owner {
    uint64_t frame_address, tss_rsp0, rip, cs, ss, rflags, user_rsp;
    uint64_t active_cr3, owned_cr3, saved_cr3, saved_main_rsp;
    uint64_t code_bytes;
    unsigned live_frames;
    bool has_active_app, already_terminated, expected_if;
};
bool htmlk_m5_bad_noerr_fault_vector(unsigned vector);
bool htmlk_m5_bad_noerr_stack_owned(const struct htmlk_m5_bad_noerr_owner *ctx);
/* #MF (x87 floating-point error, vector 16) is a fault-class, no-error-code
 * exception delivered on TSS.RSP0 like #DE/#UD. It only becomes reachable
 * once the task runs with CR0.NE set and an unmasked control word, so it
 * gets its own classifier and its own owner entry point instead of widening
 * the strictly two-vector #DE/#UD proof. */
bool htmlk_m5_bad_fpu_fault_vector(unsigned vector);
bool htmlk_m5_bad_fpu_stack_owned(const struct htmlk_m5_bad_noerr_owner *ctx);
/* Only genuine trap-class no-error-code #DB/#BP with the correct
 * 40-byte TSS.RSP0 frame; CPU-saved RIP may be ONE past code end. */
bool htmlk_m5_bad_trap_stack_owned(unsigned vector,
                                   const struct htmlk_m5_bad_noerr_owner *ctx);
/* A CPL3 #GP does not always carry error word 0. A user segment-register
 * load raises #GP(selector) with a legacy 16-bit selector error word
 * instead. Only that architectural form is admitted: a 16-bit non-zero
 * word with EXT and IDT clear, any TI bit and any selector index. Index 0
 * with TI=1 (selector 0x4..0x7, no LDT) is architected CPL3 state and the
 * CPU reports it as word 0x0004. Every other non-zero error word
 * (external events, IDT-bit forms, non-16-bit values) remains fail-stop. */
bool htmlk_m5_gp_selector_error(uint64_t error);
/* Header-inline copies of the three architected CPL3 #GP error-word forms.
 * The dual runtime (`boot/user_dual.c`) is built without `user_fault_policy.c`,
 * so the single shared classifier lives here as inline code and the exported
 * functions below (and their host UBSan proof) delegate to it. Identical
 * classification: error 0, legacy selector (16-bit, EXT=0, IDT=0, any index
 * and TI, including word 0x4), or a CPL3 `int n` IDT gate index (16-bit, low
 * bits 0b010, vector 0..255). Every other word stays fail-stop. */
static inline bool htmlk_m5_gp_selector_error_inline(uint64_t error) {
    return error != 0U && (error & ~UINT64_C(0xffff)) == 0 &&
           (error & UINT64_C(0x3)) == 0;
}
static inline bool htmlk_m5_gp_idt_error_inline(uint64_t error) {
    return (error & ~UINT64_C(0xffff)) == 0 &&
           (error & UINT64_C(0x7)) == UINT64_C(0x2) &&
           error <= (UINT64_C(255) * UINT64_C(8)) + UINT64_C(2);
}
static inline bool htmlk_m5_gp_user_error_inline(uint64_t error) {
    return error == 0U || htmlk_m5_gp_selector_error_inline(error) ||
           htmlk_m5_gp_idt_error_inline(error);
}
/* #SS (vector 12) carries an error code and uses the same TSS.RSP0-48 error
 * word / TSS.RSP0-40 five-word IRET frame as #GP. The only architected CPL3
 * #SS this kernel's memory model can provoke is the non-canonical RSP/RBP
 * stack reference (Intel SDM Vol1 3.3.7.1), which pushes error word 0. A
 * segment-selector #SS (nonzero error word) is unreachable with this GDT and
 * stays fail-stop: unlike #GP, no selector or IDT index word is ever admitted
 * for #SS. Shared inline with the dual runtime, which does not link
 * user_fault_policy.c. */
static inline bool htmlk_m5_ss_user_error_inline(uint64_t error) {
    return error == 0U;
}
/* CPL3 `int n` is a two-byte instruction, and every IDT gate this kernel does
 * not publish for user calls raises the same #GP with a different architected
 * error word: EXT=0, IDT=1, TI=0 and the IDT vector in bits 3..15
 * (vector*8 + 2). A present-but-DPL0 gate (vector 0, vector 0x40) and a
 * not-present gate (vector 0x81, vector 0xff) produce exactly this form, so it
 * is self-inflicted user state, not kernel or external hardware state. Only
 * bits 0..15 may carry it, the EXT external-event bit and the TI bit must stay
 * clear, and the index is bounded to the 256 architected IDT vectors. */
bool htmlk_m5_gp_idt_error(uint64_t error);
/* The complete set of architected CPL3 #GP error forms: privilege/non-canonical
 * address (0), legacy segment selector, and IDT gate index. Every other word
 * (external-event, reserved/reserved-bit, 32-bit, non-canonical index) stays
 * fail-stop. Callers must still prove frame position, CPL3 selectors, live
 * ownership and private CR3 separately. */
bool htmlk_m5_gp_user_error(uint64_t error);
/* #SS user-origin error word: exactly 0 (non-canonical stack/RBP reference). */
bool htmlk_m5_ss_user_error(uint64_t error);
/* x86 #GP pushes an error word at RSP0-48; the five-word IRET frame
 * starts at RSP0-40 (as given to GCC's interrupt function). Never use
 * this separate error-code proof for #PF/IST2 or other exception vectors. */
struct htmlk_m5_bad_gp_owner {
    struct htmlk_m5_bad_noerr_owner frame;
    uint64_t error_word_address, error_code;
};
bool htmlk_m5_bad_gp_stack_owned(const struct htmlk_m5_bad_gp_owner *ctx);
/* #SS(0) from a CPL3 non-canonical stack/RBP reference uses the identical
 * RSP0-48 error word / RSP0-40 frame layout and bad-user-RSP owner proof as
 * #GP, but admits error word 0 only. */
bool htmlk_m5_bad_ss_stack_owned(const struct htmlk_m5_bad_gp_owner *ctx);
/* #PF is delivered to independently selected TSS.IST2, never RSP0.
 * Error word is 8 bytes below the five-qword CPU frame. The policy
 * proves IST2 ownership, active user CR3 and CR2 + CPU U/S fault bits. */
struct htmlk_m5_bad_pf_owner {
    struct htmlk_m5_bad_noerr_owner frame; /* tss_rsp0 field = trusted IST2 top */
    uint64_t ist2_top, error_word_address, error_code, cr2;
};
bool htmlk_m5_bad_pf_stack_owned(const struct htmlk_m5_bad_pf_owner *ctx);
/* M5-E3-V: the *saved user RSP itself* is outside the task's two mapped
 * private pages, and the CPU reports a not-present CPL3 data fault (error 4
 * read or 6 write) for an address a real stack instruction formed from that
 * pointer. Such an address is not the page above the stack top: `push`/`call`
 * with RSP=0 fault at 0xFFFFFFFFFFFFFFF8, `pop` at 0, a stack-relative load can
 * fault at any displacement, and RSP at the code page base faults at BASE-8.
 * M5-E3-H/J only own the guard page above the stack, so every one of those
 * genuine user faults fail-stopped the whole shell.
 *
 * This gate keeps the same exact IST2 frame/error-word position, CPL3
 * selectors, RFLAGS, live owner, six frames, active private CR3 and trusted
 * supervisor return proofs, adds the unchanged poisoned-RSP precondition and
 * the in-image executable RIP, and requires CR2 to be outside both mapped
 * private pages. CR2 is otherwise diagnostic, exactly as in the strict gate,
 * which never bounds it. Present forms (5 reader of a supervisor page, 7 write
 * of the RX code page) stay with htmlk_m5_bad_pf_stack_owned and are never
 * accepted here. */
bool htmlk_m5_bad_pf_poisoned_sp_owned(const struct htmlk_m5_bad_pf_owner *ctx);
/* Caller must prove NX is active for this owned private stack page. */
bool htmlk_m5_nx_stack_fault_owned(const struct htmlk_m5_bad_pf_owner *ctx);
/* M5-E3-S: a proven-owned CPL3 task can transfer control outside the verified
 * HKEX image and still fault as itself. Two byte ranges can hold code the CPU
 * will really execute there: the zero-filled tail of the task's own read-only
 * code page, and, only when the CPU cannot mark the private stack non-executable
 * (no NX), that private stack page. A CPL3 instruction fetch the CPU refuses
 * (#PF with the I bit set and saved RIP == CR2) is the same kind of
 * self-inflicted transfer, and it may target the unmapped private space or the
 * supervisor half. An instruction starting on the last bytes of an owned
 * executable page may also span the page boundary: RIP stays at the
 * instruction start while CR2 is the first byte of the next page (error
 * 0x14/0x15). Trap-class #DB/#BP save the post-instruction RIP, which may be
 * one past the code page (BASE+4096) or one past the no-NX executable stack
 * page (STACK); fault-class vectors are never admitted there.
 *
 * These gates are published separately instead of widening the strict in-image
 * RIP bound or the bad-user-RSP proofs, and none of them inspects the saved user
 * RSP: it may be valid or poisoned and is never dereferenced. Frame position,
 * CPL3 selectors, RFLAGS, the live owned task, six frames, the active private
 * CR3 and the trusted supervisor return remain the same proofs. */
bool htmlk_m5_code_tail_rip(uint64_t rip, uint64_t code_bytes);
bool htmlk_m5_exec_stack_rip(uint64_t rip, bool stack_executable);
bool htmlk_m5_refused_user_fetch(uint64_t error, uint64_t rip, uint64_t cr2);
/* M5 H-1: page-spanning instruction fetch (error 0x14/0x15) whose RIP is an
 * owned executable user byte and whose CR2 is the first byte of the next page
 * at most 14 bytes ahead (the full instruction, including the refused byte,
 * stays within the 15-byte maximum length). */
bool htmlk_m5_spanning_user_fetch(uint64_t error, uint64_t rip, uint64_t cr2,
                                  uint64_t code_bytes, bool stack_executable);
/* Exact five-qword TSS.RSP0 frame for a no-error-code vector with an owned
 * out-of-image executable RIP. Only trap-class vectors 1/3 may report RIP one
 * past the owned executable page (H-2); fault-class vectors 0/6/16 may not. */
bool htmlk_m5_offimage_noerr_owned(unsigned vector,
                                   const struct htmlk_m5_bad_noerr_owner *ctx,
                                   bool stack_executable);
/* #GP at TSS.RSP0, error word at RSP0-48, out-of-image executable RIP. */
bool htmlk_m5_offimage_gp_owned(const struct htmlk_m5_bad_gp_owner *ctx,
                                bool stack_executable);
/* #SS at TSS.RSP0, error word at RSP0-48, out-of-image executable RIP,
 * error word 0 only. */
bool htmlk_m5_offimage_ss_owned(const struct htmlk_m5_bad_gp_owner *ctx,
                                bool stack_executable);
/* #PF on IST2, error word at IST2-48: an out-of-image executable RIP with a
 * data fault (error 4..7), a refused CPL3 instruction fetch (0x14/0x15 with
 * RIP == CR2) or a page-spanning instruction fetch (0x14/0x15 with CR2 at the
 * next page at most 14 bytes ahead of RIP). */
bool htmlk_m5_offimage_pf_owned(const struct htmlk_m5_bad_pf_owner *ctx,
                                bool stack_executable);
#endif

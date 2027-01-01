/* Opt-in x86-64 exception capture. Uses GCC interrupt ABI and the x86-64
 * baseline ISA (-mgeneral-regs-only, -mno-red-zone in the boot build).
 * By default all traps fail-stop. Separate M3/M4/M5 defines enable only
 * explicitly validated paging, user exception or timer-mode handlers.
 * This is not an SMP or general-purpose fault recovery subsystem.
 */
#include "exception_idt.h"
#if defined(HTMLK_M4_USER_PROBE) || defined(HTMLK_M4_USER_ISOLATION) || \
    defined(HTMLK_M5_USER_LOADER)
#include "user_probe.h"
#endif
#ifdef HTMLK_M4_USER_ISOLATION
#include "user_isolation.h"
#endif
#ifdef HTMLK_M4_X2APIC_PREEMPT
#include "preempt_x2apic.h"
#endif
#if defined(HTMLK_M4_USER_PREEMPT) || defined(HTMLK_M5_USER_TIMEOUT)
#include "user_preempt.h"
#endif
#ifdef HTMLK_M4_TIMER_PROBE
#include "timer_irq.h"
#endif
#ifdef HTMLK_M3_IST_STACK
#include "tss_ist.h"
#endif
#ifdef HTMLK_M3_PAGING_RECOVER_TEST
#include "paging_probe.h"
#endif
#include <stdint.h>

struct __attribute__((packed)) idtr {
    uint16_t limit;
    uint64_t base;
};
_Static_assert(sizeof(struct idtr) == 10, "x86-64 lidt pointer must be 10 bytes");

struct interrupt_frame {
    uint64_t rip;
    uint64_t cs;
    uint64_t rflags;
    uint64_t rsp;
    uint64_t ss;
};
_Static_assert(sizeof(struct interrupt_frame) == 40U,
               "x86-64 privilege-changing CPU exception frame is five qwords");

/* CPU exception entry does not clear RFLAGS.DF and GCC's `interrupt`
 * attribute emits no CLD in the prologue. CPL3 can execute `std` and then
 * fault, so every vector handler clears DF before any C helper runs
 * (notably GCC -O2 `rep stosq`/`rep movs`, which would otherwise walk
 * backwards through kernel memory). */
static __attribute__((always_inline)) inline void df_clear(void) {
    __asm__ volatile ("cld" ::: "memory");
}

static struct htmlk_idt_gate idt[256];

bool htmlk_idt_gate_make(struct htmlk_idt_gate *gate,
                         uint64_t handler_address, uint16_t cs_selector) {
    if (gate == 0 || handler_address == 0 || (cs_selector & 0xfffcU) == 0) {
        return false;
    }
    /* Long mode's 48-bit canonical-address rule for this 4-level build. */
    const uint64_t sign = (handler_address >> 47) & 1U;
    if ((handler_address >> 48) != (sign ? 0xffffU : 0U)) {
        return false;
    }
    gate->offset_low = (uint16_t)handler_address;
    gate->selector = cs_selector;
    gate->ist = 0;
    gate->type_attributes = 0x8e; /* present, DPL0, 64-bit interrupt gate */
    gate->offset_mid = (uint16_t)(handler_address >> 16);
    gate->offset_high = (uint32_t)(handler_address >> 32);
    gate->reserved = 0;
    return true;
}

static void io_char(uint8_t byte) {
    __asm__ volatile ("outb %0, %1" : :
                      "a"(byte), "Nd"((unsigned short)0xe9));
    __asm__ volatile ("outb %0, %1" : :
                      "a"(byte), "Nd"((unsigned short)0x3f8));
}

static void io_string(const char *message) {
    while (*message) io_char((uint8_t)*message++);
}

static void io_hex(uint64_t value, unsigned digits) {
    const char hex[] = "0123456789ABCDEF";
    while (digits > 0) {
        --digits;
        io_char((uint8_t)hex[(value >> (digits * 4U)) & 15U]);
    }
}

__attribute__((noreturn, noinline))
static void panic(unsigned vector, uint64_t rip, uint64_t error_code) {
    __asm__ volatile ("cli" ::: "memory");
    io_string("M3_EXCEPTION V=");
    io_hex(vector, 2);
    io_string("\nM3_RIP=0x");
    io_hex(rip, 16);
    io_string("\nM3_ERROR=0x");
    io_hex(error_code, 16);
    io_char('\n');
    if (vector == 14U) {
        uint64_t cr2;
        __asm__ volatile ("mov %%cr2, %0" : "=r"(cr2));
        io_string("M3_CR2=0x");
        io_hex(cr2, 16);
        io_char('\n');
    }
#ifdef HTMLK_QEMU_TEST_EXIT
    /* Non-success QEMU isa-debug-exit status: (0x16 << 1) | 1 = 45. */
    __asm__ volatile ("outb %0, %1" : :
                      "a"((uint8_t)0x16), "Nd"((unsigned short)0xf4));
#endif
    for (;;) {
        __asm__ volatile ("hlt" ::: "memory");
    }
}

/* CPU error-code vectors: 8, 10-14, 17, 21, 29, 30. All others
 * use the GCC no-error-code interrupt signature. These handlers are
 * intentionally fail-stop and never attempt iretq/recovery.
 */
__attribute__((interrupt)) static void vector_0(struct interrupt_frame *f) {
    df_clear();
#ifdef HTMLK_M5_DUAL_HKEX
    /* A CPL3 divide error (#DE) is owned user state in the dual runtime; the
     * caller's frame must be the exact five-word frame on its kernel stack. */
    (void)htmlk_m5_dual_fault(0U,(uintptr_t)f,f->cs,f->ss,f->rflags,0U);
#endif
#ifdef HTMLK_M5_USER_FAULT_RECOVER
    /* Only guard an owned CPL3 program; supervisor-origin traps still panic. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_user_fault(0U, f->rip, f->cs, f->rflags,
                                    f->rsp, f->ss, 0U, 0U))
        htmlk_m4_user_return();
    /* Like #UD, true CPL3 #DE has no error code: on a stack switch, its
     * five-word CPU frame is at trusted TSS.RSP0 - 40. Ignore poisoned
     * saved USER RSP only if an independently proven live owner exists. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_bad_user_rsp_noerr(0U, (uintptr_t)f,
                                           f->rip, f->cs, f->rflags,
                                           f->rsp, f->ss))
        htmlk_m4_user_return();
    /* M5-E3-S: a task that branched into the zero-filled tail of its own
     * executable code page still faults as itself. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_offimage_noerr(0U, (uintptr_t)f, f->rip, f->cs,
                                        f->rflags, f->rsp, f->ss))
        htmlk_m4_user_return();
#endif
    panic(0, f->rip, 0);
}

__attribute__((interrupt)) static void vector_1(struct interrupt_frame *f) {
    df_clear();
#ifdef HTMLK_M5_DUAL_HKEX
    /* Owned CPL3 debug trap (#DB, e.g. ICEBP or TF): trap-class RIP points
     * after the instruction; the dual runtime retires without resuming. */
    (void)htmlk_m5_dual_fault(1U,(uintptr_t)f,f->cs,f->ss,f->rflags,0U);
#endif
#ifdef HTMLK_M5_USER_FAULT_RECOVER
    /* Only guard an owned CPL3 program; supervisor-origin traps still panic. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_user_fault(1U, f->rip, f->cs, f->rflags,
                                    f->rsp, f->ss, 0U, 0U))
        htmlk_m4_user_return();
    /* A saved user RSP can be invalid while the CPU still uses the
     * exact trusted RSP0 five-qword trap frame. Saved RIP points after
     * the ICEBP/INT3 trap and may be one-past verified user code. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_bad_user_rsp_trap(1U,(uintptr_t)f,
                                          f->rip,f->cs,f->rflags,
                                          f->rsp,f->ss))
        htmlk_m4_user_return();
    /* M5-E3-S: same code-page-tail ownership for a trap-class #DB. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_offimage_noerr(1U, (uintptr_t)f, f->rip, f->cs,
                                        f->rflags, f->rsp, f->ss))
        htmlk_m4_user_return();
#endif
    panic(1, f->rip, 0);
}

__attribute__((interrupt)) static void vector_2(struct interrupt_frame *f) {
    df_clear();
    panic(2, f->rip, 0);
}

__attribute__((interrupt)) static void vector_3(struct interrupt_frame *f) {
    df_clear();
#ifdef HTMLK_M5_USER_FAULT_RECOVER
    /* Only guard an owned CPL3 program; supervisor-origin traps still panic. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_user_fault(3U, f->rip, f->cs, f->rflags,
                                    f->rsp, f->ss, 0U, 0U))
        htmlk_m4_user_return();
    /* A saved user RSP can be invalid while the CPU still uses the
     * exact trusted RSP0 five-qword trap frame. Saved RIP points after
     * the ICEBP/INT3 trap and may be one-past verified user code. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_bad_user_rsp_trap(3U,(uintptr_t)f,
                                          f->rip,f->cs,f->rflags,
                                          f->rsp,f->ss))
        htmlk_m4_user_return();
    /* M5-E3-S: same code-page-tail ownership for a trap-class #BP. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_offimage_noerr(3U, (uintptr_t)f, f->rip, f->cs,
                                        f->rflags, f->rsp, f->ss))
        htmlk_m4_user_return();
#endif
    panic(3, f->rip, 0);
}

__attribute__((interrupt)) static void vector_4(struct interrupt_frame *f) {
    df_clear();
    panic(4, f->rip, 0);
}

__attribute__((interrupt)) static void vector_5(struct interrupt_frame *f) {
    df_clear();
    panic(5, f->rip, 0);
}

__attribute__((interrupt)) static void vector_6(struct interrupt_frame *f) {
    df_clear();
#ifdef HTMLK_M5_DUAL_HKEX
    (void)htmlk_m5_dual_fault(6U,(uintptr_t)f,f->cs,f->ss,f->rflags,0U);
#endif
#ifdef HTMLK_M5_USER_FAULT_RECOVER
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_user_fault(6U, f->rip, f->cs, f->rflags,
                                    f->rsp, f->ss, 0U, 0U))
        htmlk_m4_user_return();
    /* The saved user RSP can be poisoned while CPU still switches onto
     * the trusted TSS.RSP0 for this no-error-code #UD exception. The
     * independent, exact 40-byte frame/owner proof must pass first. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_bad_user_rsp_noerr(6U, (uintptr_t)f,
                                        f->rip, f->cs, f->rflags,
                                        f->rsp, f->ss))
        htmlk_m4_user_return();
    /* M5-E3-S: same code-page-tail ownership for #UD. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_offimage_noerr(6U, (uintptr_t)f, f->rip, f->cs,
                                        f->rflags, f->rsp, f->ss))
        htmlk_m4_user_return();
#endif
    panic(6, f->rip, 0);
}

__attribute__((interrupt)) static void vector_7(struct interrupt_frame *f) {
    df_clear();
#ifdef HTMLK_M5_DUAL_HKEX
    (void)htmlk_m5_dual_fault(7U,(uintptr_t)f,f->cs,f->ss,f->rflags,0U);
#endif
    panic(7, f->rip, 0);
}

__attribute__((interrupt)) static void vector_8(struct interrupt_frame *f, unsigned long code) {
    df_clear();
#ifdef HTMLK_M3_IST_STACK
    uint64_t current_rsp;
    __asm__ volatile ("mov %%rsp, %0" : "=r"(current_rsp));
    io_string(htmlk_tss_on_double_fault_stack(current_rsp)
              ? "M3_IST_DF_STACK_OK\n" : "M3_IST_DF_STACK_BAD\n");
#endif
    panic(8, f->rip, (uint64_t)code);
}

__attribute__((interrupt)) static void vector_9(struct interrupt_frame *f) {
    df_clear();
    panic(9, f->rip, 0);
}

__attribute__((interrupt)) static void vector_10(struct interrupt_frame *f, unsigned long code) {
    df_clear();
    panic(10, f->rip, (uint64_t)code);
}

__attribute__((interrupt)) static void vector_11(struct interrupt_frame *f, unsigned long code) {
    df_clear();
    panic(11, f->rip, (uint64_t)code);
}

__attribute__((interrupt)) static void vector_12(struct interrupt_frame *f, unsigned long code) {
    df_clear();
#ifdef HTMLK_M5_USER_FAULT_RECOVER
    /* Defined in boot/user_probe.c and kept local to this handler so the #SS
     * path reuses the exact #GP error-word frame proof without widening the
     * shared user_probe.h interface. */
    bool htmlk_m5_accept_bad_user_rsp_ss(uintptr_t cpu_frame,
                                         uintptr_t cpu_error_word,
                                         uint64_t rip, uint64_t cs,
                                         uint64_t flags, uint64_t user_rsp,
                                         uint64_t ss, uint64_t error);
    bool htmlk_m5_accept_offimage_ss(uintptr_t cpu_frame,
                                     uintptr_t cpu_error_word,
                                     uint64_t rip, uint64_t cs,
                                     uint64_t flags, uint64_t user_rsp,
                                     uint64_t ss, uint64_t error);
#endif
#ifdef HTMLK_M5_DUAL_HKEX
    /* A CPL3 non-canonical RSP/RBP stack reference is #SS(0) on real hardware
     * and KVM (QEMU TCG misreports it as #GP(0)); nonzero #SS words, including
     * segment-selector faults, stay fail-stop in the dual policy. */
    (void)htmlk_m5_dual_fault(12U,(uintptr_t)f,f->cs,f->ss,f->rflags,(uint64_t)code);
#endif
#ifdef HTMLK_M5_USER_FAULT_RECOVER
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_user_fault(12U, f->rip, f->cs, f->rflags,
                                    f->rsp, f->ss, (uint64_t)code, 0U))
        htmlk_m4_user_return();
    /* #SS(0) has an extra CPU error-code word at f-8, identical to #GP.
     * Only retire the one current task with poisoned *user* RSP after
     * verifying BOTH the exact 48-byte CPU frame and owned CR3/TSS. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_bad_user_rsp_ss((uintptr_t)f,
                                        (uintptr_t)f - sizeof(uint64_t),
                                        f->rip, f->cs, f->rflags,
                                        f->rsp, f->ss, (uint64_t)code))
        htmlk_m4_user_return();
    /* M5-E3-S: #SS(0) raised while executing the code-page tail keeps the same
     * RSP0-48 error word / RSP0-40 frame layout. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_offimage_ss((uintptr_t)f,
                                     (uintptr_t)f - sizeof(uint64_t),
                                     f->rip, f->cs, f->rflags,
                                     f->rsp, f->ss, (uint64_t)code))
        htmlk_m4_user_return();
#endif
    panic(12, f->rip, (uint64_t)code);
}

__attribute__((interrupt)) static void vector_13(struct interrupt_frame *f, unsigned long code) {
    df_clear();
#ifdef HTMLK_M5_DUAL_HKEX
    (void)htmlk_m5_dual_fault(13U,(uintptr_t)f,f->cs,f->ss,f->rflags,(uint64_t)code);
#endif
#ifdef HTMLK_M5_USER_FAULT_RECOVER
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_user_fault(13U, f->rip, f->cs, f->rflags,
                                    f->rsp, f->ss, (uint64_t)code, 0U))
        htmlk_m4_user_return();
    /* A real CPL3 #GP has an extra CPU error-code word at f-8.
     * Only retire the one current task with poisoned *user* RSP after
     * verifying BOTH the exact 48-byte CPU frame and owned CR3/TSS. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_bad_user_rsp_gp((uintptr_t)f,
                                        (uintptr_t)f - sizeof(uint64_t),
                                        f->rip, f->cs, f->rflags,
                                        f->rsp, f->ss, (uint64_t)code))
        htmlk_m4_user_return();
    /* M5-E3-S: #GP raised while executing the code-page tail keeps the same
     * RSP0-48 error word / RSP0-40 frame layout. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_offimage_gp((uintptr_t)f,
                                     (uintptr_t)f - sizeof(uint64_t),
                                     f->rip, f->cs, f->rflags,
                                     f->rsp, f->ss, (uint64_t)code))
        htmlk_m4_user_return();
#endif
#if defined(HTMLK_M4_D2_FAULT) && defined(HTMLK_M4_D2_A_GP)
    struct htmlk_m4_d1_irq_frame *d2_survivor =
        htmlk_m4_d1_user_fault(13U, f->rip, f->cs, f->rsp, f->ss,
                                (uint64_t)code, 0U);
    if (d2_survivor) htmlk_m4_d1_switch_from_fault(d2_survivor);
#endif
#ifdef HTMLK_M4_USER_ISOLATION
    if (htmlk_m4_iso_accept_fault(13U, f->rip, f->cs, f->rsp, f->ss,
                                  (uint64_t)code, 0U))
        htmlk_m4_user_return(); /* abandon faulted user, trusted main stack */
#endif
    panic(13, f->rip, (uint64_t)code);
}

__attribute__((interrupt)) static void vector_14(struct interrupt_frame *f, unsigned long code) {
    df_clear();
#ifdef HTMLK_M5_DUAL_HKEX
    (void)htmlk_m5_dual_fault(14U,(uintptr_t)f,f->cs,f->ss,f->rflags,(uint64_t)code);
#endif
#ifdef HTMLK_M3_IST_STACK
    uint64_t current_rsp;
    __asm__ volatile ("mov %%rsp, %0" : "=r"(current_rsp));
    io_string(htmlk_tss_on_page_fault_stack(current_rsp)
              ? "M3_IST_PF_STACK_OK\n" : "M3_IST_PF_STACK_BAD\n");
#endif
#ifdef HTMLK_M5_USER_FAULT_RECOVER
    uint64_t m5_cr2;
    __asm__ volatile ("mov %%cr2,%0" : "=r"(m5_cr2));
    if ((f->cs & 3U) == 3U &&
        htmlk_tss_on_page_fault_stack(current_rsp) &&
        htmlk_m5_accept_user_fault(14U, f->rip, f->cs, f->rflags,
                                    f->rsp, f->ss, (uint64_t)code, m5_cr2))
        htmlk_m4_user_return();
    /* A genuine CPL3 #PF with damaged user RSP is delivered to IST2,
     * not RSP0. Verify exact IST2 error-code frame + CR2 provenance. */
    if ((f->cs & 3U) == 3U &&
        htmlk_tss_on_page_fault_stack(current_rsp) &&
        htmlk_m5_accept_bad_user_rsp_pf((uintptr_t)f,
                                        (uintptr_t)f - sizeof(uint64_t),
                                        f->rip, f->cs, f->rflags,
                                        f->rsp, f->ss, (uint64_t)code, m5_cr2))
        htmlk_m4_user_return();
    /* M5-E3-S: an owned CPL3 task that jumped into the zero-filled tail of its
     * code page, or whose instruction fetch the CPU itself refused, still
     * faults as itself on IST2. */
    if ((f->cs & 3U) == 3U &&
        htmlk_tss_on_page_fault_stack(current_rsp) &&
        htmlk_m5_accept_offimage_pf((uintptr_t)f,
                                     (uintptr_t)f - sizeof(uint64_t),
                                     f->rip, f->cs, f->rflags,
                                     f->rsp, f->ss, (uint64_t)code, m5_cr2))
        htmlk_m4_user_return();
#endif
#ifdef HTMLK_M3_PAGING_RECOVER_TEST
    uint64_t fault_address;
    __asm__ volatile ("mov %%cr2, %0" : "=r"(fault_address));
    if (htmlk_paging_recover_page_fault(fault_address, (uint64_t)code)) {
        return; /* architectural iretq retries the original CPU load */
    }
#endif
#ifdef HTMLK_M4_D2_FAULT
    uint64_t d2_cr2;
    __asm__ volatile ("mov %%cr2,%0" : "=r"(d2_cr2));
    if (!htmlk_tss_on_page_fault_stack(current_rsp))
        panic(14, f->rip, (uint64_t)code); /* never recover on wrong stack */
    struct htmlk_m4_d1_irq_frame *survivor =
        htmlk_m4_d1_user_fault(14U, f->rip, f->cs, f->rsp, f->ss,
                                (uint64_t)code, d2_cr2);
    if (survivor)
        htmlk_m4_d1_switch_from_fault(survivor);
#endif
#ifdef HTMLK_M4_USER_ISOLATION
    uint64_t fault_cr2;
    __asm__ volatile ("mov %%cr2,%0" : "=r"(fault_cr2));
    if (htmlk_m4_iso_accept_fault(14U, f->rip, f->cs, f->rsp, f->ss,
                                  (uint64_t)code, fault_cr2))
        htmlk_m4_user_return(); /* abandon IST frame and private CR3 */
#endif
    panic(14, f->rip, (uint64_t)code);
}

__attribute__((interrupt)) static void vector_15(struct interrupt_frame *f) {
    df_clear();
    panic(15, f->rip, 0);
}

__attribute__((interrupt)) static void vector_16(struct interrupt_frame *f) {
    df_clear();
#ifdef HTMLK_M5_DUAL_FXSTATE
    (void)htmlk_m5_dual_fault(16U,(uintptr_t)f,f->cs,f->ss,f->rflags,0U);
#endif
#ifdef HTMLK_M5_USER_FAULT_RECOVER
    /* M5-E3-Q: a genuine CPL3 x87 error (#MF) is fault-class and carries no
     * error code. Guard only an owned app; supervisor/forged frames panic. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_user_fault(16U, f->rip, f->cs, f->rflags,
                                    f->rsp, f->ss, 0U, 0U))
        htmlk_m4_user_return();
    /* Same exact 40-byte TSS.RSP0 frame as #DE/#UD for a damaged saved
     * user RSP, but through the separate #MF owner proof. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_bad_user_rsp_fpu((uintptr_t)f,
                                          f->rip, f->cs, f->rflags,
                                          f->rsp, f->ss))
        htmlk_m4_user_return();
    /* M5-E3-S: same code-page-tail ownership for #MF. */
    if ((f->cs & 3U) == 3U &&
        htmlk_m5_accept_offimage_noerr(16U, (uintptr_t)f, f->rip, f->cs,
                                        f->rflags, f->rsp, f->ss))
        htmlk_m4_user_return();
#endif
    panic(16, f->rip, 0);
}

__attribute__((interrupt)) static void vector_17(struct interrupt_frame *f, unsigned long code) {
    df_clear();
    panic(17, f->rip, (uint64_t)code);
}

__attribute__((interrupt)) static void vector_18(struct interrupt_frame *f) {
    df_clear();
    panic(18, f->rip, 0);
}

__attribute__((interrupt)) static void vector_19(struct interrupt_frame *f) {
    df_clear();
    panic(19, f->rip, 0);
}

__attribute__((interrupt)) static void vector_20(struct interrupt_frame *f) {
    df_clear();
    panic(20, f->rip, 0);
}

__attribute__((interrupt)) static void vector_21(struct interrupt_frame *f, unsigned long code) {
    df_clear();
    panic(21, f->rip, (uint64_t)code);
}

__attribute__((interrupt)) static void vector_22(struct interrupt_frame *f) {
    df_clear();
    panic(22, f->rip, 0);
}

__attribute__((interrupt)) static void vector_23(struct interrupt_frame *f) {
    df_clear();
    panic(23, f->rip, 0);
}

__attribute__((interrupt)) static void vector_24(struct interrupt_frame *f) {
    df_clear();
    panic(24, f->rip, 0);
}

__attribute__((interrupt)) static void vector_25(struct interrupt_frame *f) {
    df_clear();
    panic(25, f->rip, 0);
}

__attribute__((interrupt)) static void vector_26(struct interrupt_frame *f) {
    df_clear();
    panic(26, f->rip, 0);
}

__attribute__((interrupt)) static void vector_27(struct interrupt_frame *f) {
    df_clear();
    panic(27, f->rip, 0);
}

__attribute__((interrupt)) static void vector_28(struct interrupt_frame *f) {
    df_clear();
    panic(28, f->rip, 0);
}

__attribute__((interrupt)) static void vector_29(struct interrupt_frame *f, unsigned long code) {
    df_clear();
    panic(29, f->rip, (uint64_t)code);
}

__attribute__((interrupt)) static void vector_30(struct interrupt_frame *f, unsigned long code) {
    df_clear();
    panic(30, f->rip, (uint64_t)code);
}

__attribute__((interrupt)) static void vector_31(struct interrupt_frame *f) {
    df_clear();
    panic(31, f->rip, 0);
}

void htmlk_idt_install(void) {
    uint16_t cs;
    __asm__ volatile ("cli; mov %%cs, %0" : "=r"(cs) : : "memory");
    static const uint64_t handlers[32] = {
        (uint64_t)(uintptr_t)&vector_0,
        (uint64_t)(uintptr_t)&vector_1,
        (uint64_t)(uintptr_t)&vector_2,
        (uint64_t)(uintptr_t)&vector_3,
        (uint64_t)(uintptr_t)&vector_4,
        (uint64_t)(uintptr_t)&vector_5,
        (uint64_t)(uintptr_t)&vector_6,
        (uint64_t)(uintptr_t)&vector_7,
        (uint64_t)(uintptr_t)&vector_8,
        (uint64_t)(uintptr_t)&vector_9,
        (uint64_t)(uintptr_t)&vector_10,
        (uint64_t)(uintptr_t)&vector_11,
        (uint64_t)(uintptr_t)&vector_12,
        (uint64_t)(uintptr_t)&vector_13,
        (uint64_t)(uintptr_t)&vector_14,
        (uint64_t)(uintptr_t)&vector_15,
        (uint64_t)(uintptr_t)&vector_16,
        (uint64_t)(uintptr_t)&vector_17,
        (uint64_t)(uintptr_t)&vector_18,
        (uint64_t)(uintptr_t)&vector_19,
        (uint64_t)(uintptr_t)&vector_20,
        (uint64_t)(uintptr_t)&vector_21,
        (uint64_t)(uintptr_t)&vector_22,
        (uint64_t)(uintptr_t)&vector_23,
        (uint64_t)(uintptr_t)&vector_24,
        (uint64_t)(uintptr_t)&vector_25,
        (uint64_t)(uintptr_t)&vector_26,
        (uint64_t)(uintptr_t)&vector_27,
        (uint64_t)(uintptr_t)&vector_28,
        (uint64_t)(uintptr_t)&vector_29,
        (uint64_t)(uintptr_t)&vector_30,
        (uint64_t)(uintptr_t)&vector_31,
    };
    for (unsigned i = 0; i < 32; ++i) {
        if (!htmlk_idt_gate_make(&idt[i], handlers[i], cs)) {
            panic(13, 0, 0); /* impossible on a valid Limine long-mode handoff */
        }
    }
#ifdef HTMLK_M3_IST_STACK
    idt[8].ist = 1;  /* #DF uses its own dedicated stack even if RSP is broken */
    idt[14].ist = 2; /* #PF never shares the double-fault emergency stack */
#endif
#ifdef HTMLK_M4_TIMER_PROBE
    if (!htmlk_idt_gate_make(&idt[32],
            (uint64_t)(uintptr_t)&htmlk_m4_irq0_entry, cs)) {
        panic(13, 0, 0);
    }
#endif
#ifdef HTMLK_M4_X2APIC_PREEMPT
    if (!htmlk_idt_gate_make(&idt[HTMLK_M4_PREEMPT_VECTOR],
            (uint64_t)(uintptr_t)&htmlk_m4_x2apic_irq_entry, cs) ||
        !htmlk_idt_gate_make(&idt[0xffU],
            (uint64_t)(uintptr_t)&htmlk_m4_x2apic_spurious_entry, cs)) {
        panic(13, 0, 0);
    }
#endif
#ifdef HTMLK_M5_USER_TIMEOUT
    /* Shared with M4-D's proven 15-GPR Ring3 IRQ entry + spurious IRET. */
    if (!htmlk_idt_gate_make(&idt[0x40U],
            (uint64_t)(uintptr_t)&htmlk_m4_d1_irq_entry, cs) ||
        !htmlk_idt_gate_make(&idt[0xffU],
            (uint64_t)(uintptr_t)&htmlk_m4_d1_spurious, cs))
        panic(13,0,0);
#endif
#ifdef HTMLK_M4_USER_PREEMPT
    if (!htmlk_idt_gate_make(&idt[0x40U],
            (uint64_t)(uintptr_t)&htmlk_m4_d1_irq_entry, cs) ||
        !htmlk_idt_gate_make(&idt[0xffU],
            (uint64_t)(uintptr_t)&htmlk_m4_d1_spurious, cs))
        panic(13, 0, 0);
#endif
#ifdef HTMLK_M5_USER_FAULT_RECOVER
    /* Software INT3/ICEBP delivery: #BP gate must be callable from CPL3.
     * Keep the existing M3/M4 fail-stop IDT's default DPL0 unchanged. */
    idt[3].type_attributes = 0xeeU; /* DPL3 interrupt gate */
#endif
#if defined(HTMLK_M4_USER_PROBE) || defined(HTMLK_M4_USER_ISOLATION) || \
    defined(HTMLK_M5_USER_LOADER)
    if (!htmlk_idt_gate_make(&idt[0x80U],
            (uint64_t)(uintptr_t)&htmlk_m4_syscall_entry, cs)) {
        panic(13, 0, 0);
    }
    idt[0x80U].type_attributes = 0xeeU; /* DPL3 interrupt gate, CPL switch uses TSS.RSP0 */
#endif
#ifdef HTMLK_M5_DUAL_HKEX
    if (!htmlk_idt_gate_make(&idt[0x80U],
            (uint64_t)(uintptr_t)&htmlk_m5_dual_syscall_entry,cs))
        panic(13,0,0);
    idt[0x80U].type_attributes=0xeeU;
#endif
    const struct idtr pointer = { (uint16_t)(sizeof(idt) - 1), (uint64_t)(uintptr_t)idt };
    __asm__ volatile ("lidt %0" : : "m"(pointer) : "memory");
    io_string("M3_IDT_READY\n");
}

/* Explicitly test the real CPU's exception-dispatch path, not a fake call
 * to panic. A fault never returns to kernel_main (source-generated HTML).
 */
#if defined(HTMLK_M3_FAULT_UD) || defined(HTMLK_M3_FAULT_PF) || \
    defined(HTMLK_M3_FAULT_DE) || defined(HTMLK_M3_FAULT_GP)
void htmlk_idt_inject_test_fault(void) {
#ifdef HTMLK_M3_FAULT_UD
    __asm__ volatile ("ud2" ::: "memory");
#elif defined(HTMLK_M3_FAULT_PF)
    __asm__ volatile ("movabs $0x40000000, %%rax; mov (%%rax), %%rax"
                      : : : "rax", "memory");
#elif defined(HTMLK_M3_FAULT_DE)
    __asm__ volatile ("mov $1, %%rax; xor %%rdx, %%rdx; xor %%rcx, %%rcx; div %%rcx"
                      : : : "rax", "rcx", "rdx", "memory");
#elif defined(HTMLK_M3_FAULT_GP)
    __asm__ volatile ("movabs $0x0000800000000000, %%rax; mov (%%rax), %%rax"
                      : : : "rax", "memory");
#endif
    /* Fault injection unexpectedly returned: it must not pass QEMU tests. */
    panic(0xff, 0, 0);
}
#endif

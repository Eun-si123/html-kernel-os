/* M5 trusted test-only program: CPL3 POPFQ may set RFLAGS.NT (bit 14), so
 * NT=1 in a saved CPL3 exception frame is genuine user state. The following
 * UD2 raises #UD (vector 6) with NT=1 in the saved RFLAGS; the shell must
 * retire only this task instead of fail-stopping as if the frame were
 * kernel-origin. */
.section .text
.global htmlk_user_program_start
htmlk_user_program_start:
    pushfq
    orq $0x4000, (%rsp)
    popfq
    ud2
.section .note.GNU-stack,"",@progbits

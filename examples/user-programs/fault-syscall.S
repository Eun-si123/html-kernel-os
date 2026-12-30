/* M5 F-3 trusted test-only program: with EFER.SCE forced clear for the
 * app lifetime, a CPL3 SYSCALL is not recognized and raises #UD (vector 6)
 * instead of entering ring 0 without an IDT gate. The trailing UD2 only
 * reports that no fault was delivered. */
.section .text
.global htmlk_user_program_start
htmlk_user_program_start:
    syscall
    ud2
.section .note.GNU-stack,"",@progbits

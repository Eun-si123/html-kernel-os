/* M5-E3-P trusted test-only program: loading the kernel data selector 0x10
 * into DS from CPL3 raises a genuine CPU #GP(selector) with the legacy
 * 16-bit selector error word 0x10 while the user stack is still intact.
 * The trailing UD2 only reports that no fault was delivered. */
.section .text
.global htmlk_user_program_start
htmlk_user_program_start:
    movw $0x10, %ax
    movw %ax, %ds
    ud2
.section .note.GNU-stack,"",@progbits

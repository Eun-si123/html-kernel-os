/* M5 F-1 trusted test-only program: loading selector 0x4 into DS from CPL3
 * (LDT index 0, TI=1, no LDT loaded) raises a genuine CPU #GP(selector) with
 * the architected 16-bit error word 0x0004 while the user stack is intact.
 * Selectors 0x5..0x7 (RPL 1..3) report the same word 0x0004.
 * The trailing UD2 only reports that no fault was delivered. */
.section .text
.global htmlk_user_program_start
htmlk_user_program_start:
    movw $4, %ax
    movw %ax, %ds
    ud2
.section .note.GNU-stack,"",@progbits

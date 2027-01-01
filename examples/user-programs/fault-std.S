/* M5 trusted test-only program: CPL3 STD sets RFLAGS.DF=1 and UD2 then
 * raises #UD (vector 6) with DF still set. The CPU does not clear DF on
 * exception entry, so the kernel handler must clear it before any C code
 * (GCC -O2 string instructions) runs. */
.section .text
.global htmlk_user_program_start
htmlk_user_program_start:
    std
    ud2
.section .note.GNU-stack,"",@progbits

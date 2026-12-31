/* Real Ring3: nine numeric reports, then exit 0. HTML-app kernels no longer
 * cap the report count (owner decision 2026-12-31): reports stream, and the
 * mandatory x2APIC CPU-time limit bounds the run instead. The file name is
 * kept so earlier evidence links still resolve. */
.section .text
.global htmlk_user_program_start
htmlk_user_program_start:
    movl $0x1234,%edi
    xorl %eax,%eax
    int $0x80
    movl $2,%eax
    movl $777,%edi
    .rept 9
        int $0x80
    .endr
    movl $1,%eax
    xorl %edi,%edi
    int $0x80
    ud2
.section .note.GNU-stack,"",@progbits

#include "user_timeout_frame.h"
#include "user_fault_policy.h"
#include "user_pages.h"
#include <assert.h>
#include <stdint.h>
#include <string.h>

static _Alignas(16) uint8_t kstack[16384];
int main(void) {
    const uint64_t top=(uint64_t)(uintptr_t)(kstack+sizeof(kstack));
    struct htmlk_m4_d1_irq_frame *f=(void *)(uintptr_t)(top-sizeof(*f));
    memset(f,0,sizeof(*f));
    f->cs=0x2bU;
    f->ss=0x33U;
    f->rip=HTMLK_M4_USER_BASE+5U;
    f->rsp=HTMLK_M4_USER_STACK-16U;
    f->rflags=0x202U;
    const uint64_t root=UINT64_C(0x12345000);
#define ACCEPT() htmlk_m5_timeout_frame_valid(f,top,45U,root,root)
    assert(ACCEPT());
    f->cs=0x08U;assert(!ACCEPT());f->cs=0x2bU;
    f->ss=0x10U;assert(!ACCEPT());f->ss=0x33U;
    f->rflags=0x2U;assert(!ACCEPT());f->rflags=0x202U;
    f->rflags|=3ULL<<12;assert(!ACCEPT());f->rflags=0x202U;
    f->rflags|=1ULL<<14;assert(!ACCEPT());f->rflags=0x202U;
    f->rflags|=1ULL<<17;assert(!ACCEPT());f->rflags=0x202U;
    f->rip=HTMLK_M4_USER_BASE+45U;assert(!ACCEPT());f->rip=HTMLK_M4_USER_BASE+5U;
    f->rsp=HTMLK_M4_USER_BASE+4096U;assert(!ACCEPT());f->rsp=HTMLK_M4_USER_STACK-16U;
    /* Boundary: last code byte, one-past-top stack value and the 4064-byte
     * maximum code image are accepted; one byte outside each is rejected. */
    f->rip=HTMLK_M4_USER_BASE+44U;assert(ACCEPT());f->rip=HTMLK_M4_USER_BASE+5U;
    f->rsp=HTMLK_M4_USER_STACK;assert(ACCEPT());
    f->rsp=HTMLK_M4_USER_STACK+1U;assert(!ACCEPT());
    f->rsp=HTMLK_M4_USER_BASE+4097U;assert(ACCEPT());f->rsp=HTMLK_M4_USER_STACK-16U;
    f->rip=HTMLK_M4_USER_BASE+4063U;
    assert(htmlk_m5_timeout_frame_valid(f,top,4064U,root,root));
    assert(!htmlk_m5_timeout_frame_valid(f,top,4063U,root,root));
    f->rip=HTMLK_M4_USER_BASE+5U;
    assert(!htmlk_m5_timeout_frame_valid(f,top,45U,root+4096U,root));
    assert(!htmlk_m5_timeout_frame_valid(f,top,45U,root,root+4096U));
    assert(!htmlk_m5_timeout_frame_valid(f,top+8U,45U,root,root));
    assert(!htmlk_m5_timeout_frame_valid(f,top,0U,root,root));
    assert(!htmlk_m5_timeout_frame_valid(f,top,4065U,root,root));
    assert(!htmlk_m5_timeout_frame_valid((void *)((uintptr_t)f+8U),top,45U,root,root));
    assert(!htmlk_m5_timeout_frame_valid(0,top,45U,root,root));
    /* Unified strict resume-RFLAGS predicate (shared with single-shell
     * syscall resume, dual resumable and M4-D preempt guards): reserved
     * bit 1 set; IF matches this build's expected IF (true for timeout);
     * IOPL/NT/VM clear. The timeout validator must agree with it across
     * every low-19-bit combination, including NT=1 and IOPL!=0, while
     * accepting clean resume RFLAGS. */
    for (uint64_t fl=0; fl<(UINT64_C(1)<<19); ++fl) {
        const bool want=(fl&UINT64_C(0x202))==UINT64_C(0x202) &&
            (fl&(UINT64_C(3)<<12|UINT64_C(1)<<14|UINT64_C(1)<<17))==0;
        assert(htmlk_m5_user_resume_rflags_inline(fl,true)==want);
        f->rflags=fl;
        assert(ACCEPT()==want);
    }
    f->rflags=0x202U;
    assert(htmlk_m5_user_resume_rflags_inline(0x202U,true));
    assert(htmlk_m5_user_resume_rflags_inline(0x246U,true)); /* CF/PF/ZF */
    assert(!htmlk_m5_user_resume_rflags_inline(0x200U,true)); /* bit 1 */
    assert(!htmlk_m5_user_resume_rflags_inline(0x2U,true)); /* IF clear */
    assert(!htmlk_m5_user_resume_rflags_inline(0x4202U,true)); /* NT=1 */
    assert(!htmlk_m5_user_resume_rflags_inline(0x1202U,true)); /* IOPL=1 */
    assert(!htmlk_m5_user_resume_rflags_inline(0x2202U,true)); /* IOPL=2 */
    assert(!htmlk_m5_user_resume_rflags_inline(0x3202U,true)); /* IOPL=3 */
    assert(!htmlk_m5_user_resume_rflags_inline(0x20202U,true)); /* VM=1 */
    return 0;
}

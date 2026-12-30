#include "user_fxstate.h"
#include <stddef.h>

_Static_assert(offsetof(struct htmlk_fxstate,fx)==0 &&
               _Alignof(struct htmlk_fxstate)>=16, "FXSAVE alignment");
static struct htmlk_fxstate kernel;
static uint64_t old_cr0,old_cr4;
static bool running;
static uint64_t read_cr0(void) { uint64_t v; __asm__ volatile("mov %%cr0,%0":"=r"(v));return v; }
static uint64_t read_cr4(void) { uint64_t v; __asm__ volatile("mov %%cr4,%0":"=r"(v));return v; }
static void write_cr0(uint64_t v) { __asm__ volatile("mov %0,%%cr0"::"r"(v):"memory"); }
static void write_cr4(uint64_t v) { __asm__ volatile("mov %0,%%cr4"::"r"(v):"memory"); }
static uint64_t rdmsr(uint32_t m) {
    uint32_t a,d;__asm__ volatile("rdmsr":"=a"(a),"=d"(d):"c"(m));return ((uint64_t)d<<32)|a;
}
static void wrmsr(uint32_t m,uint64_t v) {
    __asm__ volatile("wrmsr"::"c"(m),"a"((uint32_t)v),"d"((uint32_t)(v>>32)):"memory");
}
void htmlk_fxstate_reset(struct htmlk_fxstate *s) {
    for(unsigned i=0;i<512;++i)s->fx[i]=0;
    s->fx[0]=0x7f;s->fx[1]=3; /* x87 control 037f, empty tags */
    s->fx[24]=0x80;s->fx[25]=0x1f; /* MXCSR 1f80 */
    s->fs_base=s->gs_base=0;s->fs=s->gs=0;
}
void htmlk_fxstate_save(struct htmlk_fxstate *s) {
    __asm__ volatile("fxsave64 %0":"=m"(s->fx)::"memory");
    __asm__ volatile("movw %%fs,%0;movw %%gs,%1":"=rm"(s->fs),"=rm"(s->gs));
    s->fs_base=rdmsr(0xc0000100U);s->gs_base=rdmsr(0xc0000101U);
}
void htmlk_fxstate_restore(const struct htmlk_fxstate *s) {
    __asm__ volatile("fxrstor64 %0"::"m"(s->fx):"memory");
    /* Reload selectors before bases: loading a selector may change base. */
    __asm__ volatile("movw %0,%%fs;movw %1,%%gs"::"rm"(s->fs),"rm"(s->gs):"memory");
    wrmsr(0xc0000100U,s->fs_base);wrmsr(0xc0000101U,s->gs_base);
}
bool htmlk_fxstate_begin(void) {
    uint32_t a,b,c,d;
    if(running)return false;
    __asm__ volatile("cpuid":"=a"(a),"=b"(b),"=c"(c),"=d"(d):"a"(0U),"c"(0U));
    if(a<7U)return false;
    __asm__ volatile("cpuid":"=a"(a),"=b"(b),"=c"(c),"=d"(d):"a"(1U),"c"(0U));
    const uint32_t required=1U|(1U<<24)|(1U<<25)|(1U<<26);
    if((d&required)!=required)return false;
    __asm__ volatile("cpuid":"=a"(a),"=b"(b),"=c"(c),"=d"(d):"a"(7U),"c"(0U));
    if(!(b&1U))return false;
    old_cr0=read_cr0();old_cr4=read_cr4();
    /* Refuse enabled XSAVE/PKRU or AMD fast FXSAVE (can omit XMM at CPL0). */
    if((old_cr4&((1ULL<<18)|(1ULL<<22))) || (rdmsr(0xc0000080U)&(1ULL<<14)))
        return false;
    const uint64_t cr0=(old_cr0&~12ULL)|0x22U; /* clear EM/TS, set MP/NE */
    /* M5 F-2: keep CR4.OSXMMEXCPT (bit 10) clear so an unmasked SSE
     * exception is delivered as #UD (vector 6, retired for the owning
     * task by the dual fault policy) instead of #XM (vector 19), which
     * has no CPL3 user-fault path and fail-stops real hardware. This
     * matches the single-user shell (boot/user_probe.c). */
    const uint64_t cr4=(old_cr4|(1ULL<<9)|(1ULL<<16))&~(1ULL<<10);
    write_cr0(cr0);write_cr4(cr4);
    if(read_cr0()!=cr0 || read_cr4()!=cr4)return false;
    htmlk_fxstate_save(&kernel);
    running=true;
    return true;
}
bool htmlk_fxstate_end(void) {
    if(!running)return false;
    htmlk_fxstate_restore(&kernel);
    struct htmlk_fxstate observed;
    htmlk_fxstate_save(&observed);
    if(observed.fs!=kernel.fs || observed.gs!=kernel.gs ||
       observed.fs_base!=kernel.fs_base || observed.gs_base!=kernel.gs_base)return false;
    /* Compare defined control fields and all XMM bytes. Empty x87 data
     * and reserved FXSAVE fields need not have meaningful values. */
    for(unsigned i=0;i<5;++i)if(observed.fx[i]!=kernel.fx[i])return false;
    for(unsigned i=24;i<28;++i)if(observed.fx[i]!=kernel.fx[i])return false;
    for(unsigned i=160;i<416;++i)if(observed.fx[i]!=kernel.fx[i])return false;
    const unsigned top=(kernel.fx[3]>>3)&7U;
    for(unsigned i=0;i<8;++i)
        if(kernel.fx[4]&(1U<<((i+top)&7U)))
            for(unsigned j=0;j<10;++j)
                if(observed.fx[32+i*16+j]!=kernel.fx[32+i*16+j])return false;
    write_cr4(old_cr4);write_cr0(old_cr0);
    running=false;
    return read_cr0()==old_cr0 && read_cr4()==old_cr4;
}

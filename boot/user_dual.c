/* Opt-in two-image single-vCPU integer-only HKEX scheduler.
 * No general process ABI, untrusted code certification or SIMD context. */
#include "user_preempt.h"
#include "user_dual.h"
#include "user_dual_policy.h"
#include "kernel_fifo.h"
#include "user_runtime_abi.h"
#ifdef HTMLK_M5_DUAL_FXSTATE
#include "user_fxstate.h"
#endif
#include "user_space.h"
#include "user_image.h"
#include "romfs.h"
#include "tss_ist.h"
#include <stddef.h>

enum { COUNT=2, KSTACK=2048, BUDGET=4, REPORT_LIMIT=8 };
enum block_kind { RUNNABLE, WAIT_CHILD, WAIT_MESSAGE };
_Static_assert(HTMLK_RUN_OK==0 && HTMLK_RUN_NONZERO==1 && HTMLK_RUN_FAULT==2 &&
               HTMLK_RUN_SYSCALL==3 && HTMLK_RUN_TIMEOUT==4 && HTMLK_RUN_CANCELLED==5,
               "runtime wait outcome encoding");
#define CANARY UINT64_C(0x48544d4c4455414c)
#define MSR_EOI 0x80bU
static uint64_t kstack[COUNT][KSTACK] __attribute__((aligned(16)));
static struct htmlk_frame_registry registry;
static struct htmlk_user_spaces spaces;
static struct {
    uint64_t handle, length, parent, wait_target;
    const char *path;
    struct htmlk_fifo inbox;
    enum block_kind blocked;
    const uint64_t *phys;
    struct htmlk_m4_d1_irq_frame *saved;
    unsigned ticks, reports;
    bool entered, live;
} tasks[COUNT];
static uint64_t old_cr3, old_rsp0, old_efer, old_cr0;
static unsigned active, live, completed, started;
static struct htmlk_dual_completion completions[HTMLK_DUAL_BATCH_LIMIT];
static bool drain_pending;
#ifdef HTMLK_M5_DUAL_FXSTATE
static struct htmlk_fxstate fx[COUNT];
static int loaded_fx=-1;
#endif
uint64_t *htmlk_m4_d1_main_rsp;
static void out(uint16_t port,uint8_t byte) {
    __asm__ volatile("outb %0,%1"::"a"(byte),"Nd"(port):"memory");
}
#ifdef HTMLK_M5_DUAL_CONSOLE
extern void htmlk_m5_console_byte(uint8_t byte);
static void emit(uint8_t b) { htmlk_m5_console_byte(b); }
#else
static void emit(uint8_t b) { out(0xe9U,b); }
#endif
static void log_text(const char *s) { while (*s) emit((uint8_t)*s++); }
static void number(uint64_t n) {
    char digits[20]; unsigned count=0;
    do { digits[count++]=(char)('0'+n%10); n/=10; } while(n);
    while(count) emit((uint8_t)digits[--count]);
}
static void event(unsigned id,const char *s) {
    log_text("M5_DUAL "); number(id); log_text(" "); log_text(s);
}
__attribute__((noreturn)) static void fail(const char *s) {
    __asm__ volatile("cli":::"memory");
    log_text(s);
#ifdef HTMLK_QEMU_TEST_EXIT
    out(0xf4U,0x1cU);
#endif
    for (;;) __asm__ volatile("hlt");
}
static uint64_t cr3(void) {
    uint64_t v; __asm__ volatile("mov %%cr3,%0":"=r"(v)); return v;
}
static uint64_t rdmsr(uint32_t m) {
    uint32_t lo,hi; __asm__ volatile("rdmsr":"=a"(lo),"=d"(hi):"c"(m));
    return ((uint64_t)hi<<32)|lo;
}
static void wrmsr(uint32_t m,uint64_t v) {
    __asm__ volatile("wrmsr"::"c"(m),"a"((uint32_t)v),"d"((uint32_t)(v>>32)):"memory");
}
static uint64_t top(unsigned id) {
    return (uintptr_t)&kstack[id][KSTACK];
}
static void timer_start(void) {
    uint32_t a,b,c,d;
    __asm__ volatile("cpuid":"=a"(a),"=b"(b),"=c"(c),"=d"(d):"a"(1U),"c"(0U));
    if (!(d&(1U<<9)) || !(c&(1U<<21)) || !(rdmsr(0x1b)&(1U<<11)))
        fail("M5_DUAL_X2APIC_REQUIRED\n");
    wrmsr(0x1b,rdmsr(0x1b)|(1U<<10));
    if ((rdmsr(0x1b)&(3ULL<<10))!=(3ULL<<10)) fail("M5_DUAL_X2APIC_NOT_ACTIVE\n");
    out(0x21,0xff);out(0xa1,0xff);
    wrmsr(0x808,0);wrmsr(0x80f,0x1ff);wrmsr(0x83e,3);
    /* A last syscall can retire the batch with an already pending timer
     * vector. Stop the source, then drain that vector on the next owned
     * entry without charging it to a new task. No kernel STI window. */
    wrmsr(0x832,0x30040);wrmsr(0x838,0);
    drain_pending=(rdmsr(0x822U)&1U)!=0; /* IRR bits 64..95, vector 0x40 */
    wrmsr(0x832,0x20040);
    if (!drain_pending) wrmsr(0x838,1000000);
}
static bool origin(unsigned id) {
    return id<COUNT && tasks[id].live && tasks[id].phys &&
        tasks[id].blocked==RUNNABLE && live>0 &&
        completed+live==started && started<=HTMLK_DUAL_BATCH_LIMIT &&
        registry.live==live*HTMLK_USER_SPACE_FRAMES &&
        htmlk_user_space_frames(&spaces,tasks[id].handle)==tasks[id].phys &&
        cr3()==tasks[id].phys[0] && htmlk_tss_rsp0()==top(id) &&
        kstack[id][0]==CANARY && htmlk_m4_d1_main_rsp;
}
/* Shared strict resume-RFLAGS predicate: reserved bit 1 set; IF=1 for dual
 * tasks; IOPL/NT/VM clear. An NT=1 task is retired, never resumed. */
static bool flags_valid(uint64_t flags) {
    return htmlk_m5_user_resume_rflags_inline(flags, true);
}
/* Provenance of an INT80/IRQ frame: the retirement RFLAGS proof (IF set,
 * IOPL/VM clear) admits CPL3-settable NT so an owned NT=1 frame is retired
 * by the caller instead of failing the whole batch as a forged origin.
 * `resumable` adds the strict shared resume-RFLAGS check (flags_valid): NT is
 * never resumed. */
static bool frame_owned(unsigned id,const struct htmlk_m4_d1_irq_frame *f) {
    return id<COUNT && tasks[id].live && kstack[id][0]==CANARY &&
        (uintptr_t)f==top(id)-sizeof(*f) && f->cs==0x2b && f->ss==0x33 &&
        (f->rflags&0x200U) && htmlk_m5_user_retire_rflags_inline(f->rflags);
}
static bool resumable(unsigned id,const struct htmlk_m4_d1_irq_frame *f) {
    return frame_owned(id,f) && flags_valid(f->rflags) &&
        f->rip>=HTMLK_M4_USER_BASE &&
        f->rip-HTMLK_M4_USER_BASE<tasks[id].length &&
        f->rsp>HTMLK_M4_USER_BASE+HTMLK_PAGE_SIZE && f->rsp<=HTMLK_M4_USER_STACK;
}
static struct htmlk_m4_d1_irq_frame *activate(unsigned id) {
    if (id>=COUNT || !tasks[id].phys || tasks[id].blocked!=RUNNABLE ||
        !resumable(id,tasks[id].saved) ||
        htmlk_user_space_frames(&spaces,tasks[id].handle)!=tasks[id].phys)
        fail("M5_DUAL_NEXT_INVALID\n");
#ifdef HTMLK_M5_DUAL_FXSTATE
    if (loaded_fx>=0 && tasks[loaded_fx].live) htmlk_fxstate_save(&fx[loaded_fx]);
    htmlk_fxstate_restore(&fx[id]);
    loaded_fx=(int)id;
#endif
    active=id;
    htmlk_tss_set_rsp0(top(id));
    __asm__ volatile("mov %0,%%cr3"::"r"(tasks[id].phys[0]):"memory");
    return tasks[id].saved;
}
static void finish_inactive(unsigned id, enum htmlk_run_result result,
                            const char *reason,uint64_t detail) {
    unsigned released=0;
    if (tasks[id].live || !tasks[id].phys ||
        !htmlk_user_space_release(&spaces,tasks[id].handle,cr3(),&released) ||
        released!=6 || registry.live!=live*6 ||
        htmlk_user_space_frames(&spaces,tasks[id].handle))
        fail("M5_DUAL_RECLAIM_FAIL\n");
    tasks[id].saved=0; tasks[id].phys=0;
    tasks[id].inbox=(struct htmlk_fifo){0};
#ifdef HTMLK_M5_DUAL_FXSTATE
    htmlk_fxstate_reset(&fx[id]);
#endif
    tasks[id].blocked=RUNNABLE;tasks[id].wait_target=0;
    if (completed>=HTMLK_DUAL_BATCH_LIMIT) fail("M5_DUAL_COMPLETION_OVERFLOW\n");
    completions[completed++]=(struct htmlk_dual_completion){
        .slot=id,.path=tasks[id].path,.handle=tasks[id].handle,.parent=tasks[id].parent,
        .result=result,.exit_code=result==HTMLK_RUN_NONZERO?(uint8_t)detail:0,
        .usage={tasks[id].reports,released,tasks[id].ticks,true}
    };
    event(id,reason); number(detail);log_text(" ticks=");number(tasks[id].ticks);
    log_text(" reports=");number(tasks[id].reports);log_text(" reclaimed=6\n");
}
static void wait_result(struct htmlk_m4_d1_irq_frame *f,
                        struct htmlk_dual_completion *record) {
    f->rax=IPC_OK;f->rdx=record->result;f->rsi=record->exit_code;
    record->collected=true;
}
static struct htmlk_m4_d1_irq_frame *retire(enum htmlk_run_result result,
                                            const char *reason,uint64_t detail) {
    const unsigned id=active, peer=id^1U;
    if (!origin(id)) fail("M5_DUAL_RETIRE_ORIGIN\n");
    tasks[id].live=false;
    --live;
    struct htmlk_m4_d1_irq_frame *next=0;
    const enum block_kind blocked=tasks[peer].blocked;
    if (live) {
        if (blocked==WAIT_CHILD && tasks[peer].wait_target!=tasks[id].handle)
            fail("M5_DUAL_WAIT_TARGET\n");
        tasks[peer].blocked=RUNNABLE;tasks[peer].wait_target=0;
        next=activate(peer);
    } else {
        wrmsr(0x832,0x30040);wrmsr(0x838,0);
        htmlk_tss_set_rsp0(old_rsp0);
        __asm__ volatile("mov %0,%%cr3"::"r"(old_cr3):"memory");
    }
    finish_inactive(id,result,reason,detail);
    if (next && blocked==WAIT_CHILD) {
        wait_result(next,&completions[completed-1]);event(peer,"child-woke\n");
    }
    else if (next && blocked==WAIT_MESSAGE) {
        next->rax=IPC_INVALID;event(peer,"peer-closed\n");
    }
    return next;
}
static void prepare(unsigned id,const struct htmlk_romfs_file *file,
                    const struct htmlk_hke_program *p,uint64_t parent);
static bool peer_matches(unsigned peer,uint64_t handle) {
    return handle && peer<COUNT && tasks[peer].live && tasks[peer].phys &&
        tasks[peer].handle==handle &&
        htmlk_user_space_frames(&spaces,handle)==tasks[peer].phys;
}
static struct htmlk_m4_d1_irq_frame *runtime_call(struct htmlk_m4_d1_irq_frame *f) {
    const unsigned id=active,peer=id^1U;
    tasks[id].saved=f;
    switch (f->rax) {
    case SYS_SELF: f->rax=tasks[id].handle;break;
    case SYS_PEER: f->rax=tasks[peer].live?tasks[peer].handle:0;break;
    case SYS_SPAWN: {
        const uint64_t index=f->rdi;
        f->rax=0;
        if (tasks[peer].live || started>=HTMLK_DUAL_BATCH_LIMIT ||
            index>=htmlk_romfs_image.count ||
            spaces.slots[peer].generation==HTMLK_USER_SPACE_MAX_GENERATION) break;
        const struct htmlk_romfs_file *file=&htmlk_romfs_image.files[index];
        struct htmlk_hke_program program;
        if (!htmlk_hke_validate(file->data,file->length,&program)) break;
        prepare(peer,file,&program,tasks[id].handle);
        f->rax=tasks[peer].handle;
        event(peer,"spawned\n");
        break;
    }
    case SYS_SEND:
        f->rax=IPC_INVALID;
        if (!peer_matches(peer,f->rdi)) break;
        if (tasks[peer].blocked==WAIT_MESSAGE) {
            if (!resumable(peer,tasks[peer].saved)) fail("M5_DUAL_RECV_FRAME\n");
            tasks[peer].saved->rdx=f->rsi;tasks[peer].saved->rax=IPC_OK;
            tasks[peer].blocked=RUNNABLE; f->rax=IPC_OK;
        } else {
            f->rax=htmlk_fifo_push(&tasks[peer].inbox,f->rsi)?IPC_OK:IPC_AGAIN;
        }
        break;
    case SYS_RECEIVE:
    case SYS_RECEIVE_WAIT: {
        bool blocking=f->rax==SYS_RECEIVE_WAIT;
        uint64_t value;
        if (htmlk_fifo_pop(&tasks[id].inbox,&value)) {
            f->rdx=value; f->rax=IPC_OK;
        } else if (blocking && tasks[peer].live && tasks[peer].blocked==RUNNABLE) {
            tasks[id].blocked=WAIT_MESSAGE;
            event(id,"wait-message\n");
            return activate(peer);
        } else f->rax=blocking && !tasks[peer].live?IPC_INVALID:IPC_AGAIN;
        break;
    }
    case SYS_YIELD:
        f->rax=IPC_OK;
        if (tasks[peer].live && tasks[peer].blocked==RUNNABLE) return activate(peer);
        break;
    case SYS_WAIT:
        for (unsigned i=0;i<completed;++i) {
            struct htmlk_dual_completion *r=&completions[i];
            if (r->handle==f->rdi && r->parent==tasks[id].handle && !r->collected) {
                wait_result(f,r); return f;
            }
        }
        f->rax=IPC_INVALID;
        if (peer_matches(peer,f->rdi) && tasks[peer].parent==tasks[id].handle) {
            f->rax=IPC_AGAIN;
            if (tasks[peer].blocked==RUNNABLE) {
                tasks[id].wait_target=f->rdi;tasks[id].blocked=WAIT_CHILD;
                event(id,"wait-child\n");
                return activate(peer);
            }
        }
        break;
    case SYS_CANCEL:
        f->rax=IPC_INVALID;
        if (peer_matches(peer,f->rdi) && tasks[peer].parent==tasks[id].handle) {
            tasks[peer].live=false;--live;
            finish_inactive(peer,HTMLK_RUN_CANCELLED,"cancelled=",0);
            f->rax=IPC_OK;
        }
        break;
    default: fail("M5_DUAL_RUNTIME_CALL\n");
    }
    return f;
}
struct htmlk_m4_d1_irq_frame *htmlk_m4_d1_on_irq(struct htmlk_m4_d1_irq_frame *f) {
    unsigned id=active;
    if (!origin(id) || !frame_owned(id,f)) fail("M5_DUAL_IRQ_ORIGIN\n");
    wrmsr(MSR_EOI,0);
    if (drain_pending) {
        drain_pending=false;
        wrmsr(0x838,1000000);
        if (!resumable(id,f)) return retire(HTMLK_RUN_FAULT,"bad-frame=",0);
        return f;
    }
    if (!resumable(id,f)) return retire(HTMLK_RUN_FAULT,"bad-frame=",0);
    tasks[id].saved=f;
    ++tasks[id].ticks;
    event(id,"irq=");number(tasks[id].ticks);log_text("\n");
    if (tasks[id].ticks>=BUDGET) return retire(HTMLK_RUN_TIMEOUT,"timeout=",0);
    return tasks[id^1U].live && tasks[id^1U].blocked==RUNNABLE?activate(id^1U):f;
}
/* Separate INT80 entry shares the proven GPR frame layout but never EOIs. */
struct htmlk_m4_d1_irq_frame *htmlk_m5_dual_syscall(struct htmlk_m4_d1_irq_frame *f) {
    unsigned id=active;
    if (!origin(id) || !frame_owned(id,f)) fail("M5_DUAL_SYSCALL_ORIGIN\n");
    const bool at_end=f->rip==HTMLK_M4_USER_BASE+tasks[id].length;
    if ((!resumable(id,f) && !(at_end && f->rax==1 &&
           f->rsp>HTMLK_M4_USER_BASE+HTMLK_PAGE_SIZE && f->rsp<=HTMLK_M4_USER_STACK)))
        return retire(HTMLK_RUN_SYSCALL,"syscall=",f->rax);
    if (f->rax==0 && f->rdi==0x1234 && !tasks[id].entered) {
        tasks[id].entered=true;
        return f;
    }
    if (f->rax==1 && f->rdi<=255 && tasks[id].entered && tasks[id].reports)
        return retire(f->rdi?HTMLK_RUN_NONZERO:HTMLK_RUN_OK,"exit=",f->rdi);
    if ((f->rax==2 || f->rax==4) && tasks[id].entered &&
        tasks[id].reports<REPORT_LIMIT) {
        ++tasks[id].reports;
        event(id,"value=");
        if(f->rax==4 && (f->rdi>>63)) {log_text("-");number(0-f->rdi);}
        else number(f->rdi);
        log_text("\n");
        return f;
    }
    if (tasks[id].entered && f->rax>=SYS_SELF && f->rax<=SYS_RECEIVE_WAIT)
        return runtime_call(f);
    return retire(HTMLK_RUN_SYSCALL,"syscall=",f->rax);
}
/* Called only from genuine CPU exception handlers on trusted stacks.
 * Admit the architected CPL3 exception words the single-user shell also owns:
 * no-error-code #DE/#DB/#UD/#NM (plus #MF under the opt-in FX build), every
 * architected user-origin #GP error word, a CPL3 #SS with error word 0
 * (non-canonical RSP/RBP stack reference on real hardware/KVM), and a user #PF
 * with supported error bits. Other exceptions, malformed provenance and
 * supervisor faults fail-stop. */
bool htmlk_m5_dual_fault(unsigned vector,uintptr_t address,uint64_t cs,
                         uint64_t ss,uint64_t flags,uint64_t error) {
    unsigned id=active;
    /* Retire-only RFLAGS proof: IF must be set and IOPL/VM clear, but NT is
     * CPL3-settable (POPFQ) and is admitted here. `resumable` uses the shared
     * strict resume-RFLAGS predicate, which rejects NT, so such a task is
     * retired and never resumed. */
    if (!origin(id) || cs!=0x2b || ss!=0x33 || !(flags&0x200U) ||
        !htmlk_m5_user_retire_rflags_inline(flags)) return false;
    if (vector==14) {
        if (address!=htmlk_tss_pf_ist2_top()-40U || !(error&4U) ||
            (error&~UINT64_C(0x17))) return false;
    } else {
        const bool fxstate =
#ifdef HTMLK_M5_DUAL_FXSTATE
            true;
#else
            false;
#endif
        /* Exact five hardware words on this task's own kernel stack; a #GP or
         * #SS error word is immediately below them. #DE/#DB/#UD/#NM carry
         * zero, #SS admits only error 0, while #GP admits error 0, a legacy
         * selector or a CPL3 `int n` IDT gate index (the same shared
         * classifier as the single-user shell). */
        if (address!=top(id)-40U ||
            !htmlk_m5_dual_fault_error(vector,error,fxstate)) return false;
    }
    htmlk_m5_dual_resume(retire(HTMLK_RUN_FAULT,"fault=",vector));
}
static void prepare(unsigned id,const struct htmlk_romfs_file *file,
                    const struct htmlk_hke_program *p,uint64_t parent) {
    if (id>=COUNT || tasks[id].live || tasks[id].saved || tasks[id].phys ||
        started>=HTMLK_DUAL_BATCH_LIMIT) fail("M5_DUAL_PREPARE_BUSY\n");
    tasks[id].parent=parent;tasks[id].path=file->path;
    tasks[id].entered=false;tasks[id].ticks=tasks[id].reports=0;
    tasks[id].blocked=RUNNABLE;tasks[id].wait_target=0;
    tasks[id].inbox=(struct htmlk_fifo){0};
#ifdef HTMLK_M5_DUAL_FXSTATE
    htmlk_fxstate_reset(&fx[id]);
#endif
    if (!htmlk_user_space_claim(&spaces,id,&tasks[id].handle) ||
        !(tasks[id].phys=htmlk_user_space_frames(&spaces,tasks[id].handle)))
        fail("M5_DUAL_ALLOC\n");
    const uint64_t *phys=tasks[id].phys;
    volatile uint64_t *root=(void *)(uintptr_t)(spaces.hhdm+phys[0]);
    volatile uint64_t *pdpt=(void *)(uintptr_t)(spaces.hhdm+phys[1]);
    volatile uint64_t *pd=(void *)(uintptr_t)(spaces.hhdm+phys[2]);
    volatile uint64_t *pt=(void *)(uintptr_t)(spaces.hhdm+phys[3]);
    volatile uint8_t *code=(void *)(uintptr_t)(spaces.hhdm+phys[4]);
    volatile uint8_t *stack=(void *)(uintptr_t)(spaces.hhdm+phys[5]);
    const volatile uint64_t *original=(const void *)(uintptr_t)(spaces.hhdm+old_cr3);
    for(unsigned j=0;j<512;++j) root[j]=original[j]&~HTMLK_M4_USER_BIT;
    for(unsigned j=0;j<HTMLK_PAGE_SIZE;++j) {
        code[j]=j<p->code_length?file->data[HTMLK_HKE_HEADER_BYTES+j]:0;
        stack[j]=0;
    }
    if (!htmlk_m4_user_wire(root,pdpt,pd,pt,phys)) fail("M5_DUAL_WIRE\n");
    pt[1]|=HTMLK_M4_USER_NX;
    for(unsigned j=0;j<KSTACK;++j) kstack[id][j]=0;
    kstack[id][0]=CANARY;
    tasks[id].saved=(void *)(uintptr_t)(top(id)-sizeof(*tasks[id].saved));
    tasks[id].saved->rip=HTMLK_M4_USER_BASE;
    tasks[id].saved->rsp=HTMLK_M4_USER_STACK-16;
    tasks[id].saved->cs=0x2b;tasks[id].saved->ss=0x33;tasks[id].saved->rflags=0x202;
    tasks[id].length=p->code_length;
    tasks[id].live=true;
    ++live;++started;
}
bool htmlk_m5_dual_run(const struct limine_memmap_response *map,
                       const struct limine_hhdm_response *addr,
                       const char *const paths[2], unsigned count,
                       struct htmlk_dual_completion out_records[HTMLK_DUAL_BATCH_LIMIT],
                       unsigned *out_count) {
    __asm__ volatile("cli":::"memory");
    if (!paths || !out_records || !out_count || !count || count>COUNT || live ||
        htmlk_m4_d1_main_rsp) fail("M5_DUAL_BUSY\n");
    const struct htmlk_romfs_file *files[COUNT]={0};
    struct htmlk_hke_program programs[COUNT];
    if (!htmlk_romfs_validate(&htmlk_romfs_image)) fail("M5_DUAL_ROMFS_INVALID\n");
    /* Both images validated before touching the page pool or timer. */
    for(unsigned i=0;i<count;++i) {
        if (!htmlk_romfs_path_valid(paths[i])) return false;
        for(size_t j=0;j<htmlk_romfs_image.count;++j) {
            const struct htmlk_romfs_file *f=&htmlk_romfs_image.files[j];
            size_t k=0;
            while(paths[i][k] && paths[i][k]==f->path[k]) ++k;
            if(paths[i][k]==0 && f->path[k]==0) files[i]=f;
        }
        if (!files[i] || !htmlk_hke_validate(files[i]->data,files[i]->length,&programs[i])) {
            event(i,"preflight-rejected\n");return false;
        }
    }
    uint64_t cr4;
    __asm__ volatile("mov %%cr4,%0":"=r"(cr4));
    if(!map || !addr || !map->entries || !map->entry_count ||
       map->entry_count>HTMLK_MAX_MEMORY_REGIONS || (cr4&((1ULL<<12)|(1ULL<<17))))
        fail("M5_DUAL_MEMMAP\n");
    struct htmlk_phys_range regions[HTMLK_MAX_MEMORY_REGIONS];
    for(uint64_t i=0;i<map->entry_count;++i) {
        if(!map->entries[i]) fail("M5_DUAL_NULL_REGION\n");
        regions[i]=(struct htmlk_phys_range){map->entries[i]->base,map->entries[i]->length,map->entries[i]->type};
    }
    struct htmlk_page_pool pool;
    old_cr3=cr3();old_rsp0=htmlk_tss_rsp0();
    if (!old_cr3 || (old_cr3&~HTMLK_M4_USER_PHYS_MASK) || !old_rsp0 ||
        addr->offset>UINT64_MAX-old_cr3-HTMLK_PAGE_SIZE ||
        !htmlk_page_pool_init(regions,map->entry_count,&pool))
        fail("M5_DUAL_POOL\n");
    if (!spaces.registry) {
        if (!htmlk_frames_init(&registry,&pool) ||
            !htmlk_user_spaces_init(&spaces,&registry,addr->offset))
            fail("M5_DUAL_POOL\n");
    } else if (registry.live || registry.base!=pool.first_phys ||
               spaces.hhdm!=addr->offset || !htmlk_user_spaces_valid(&spaces))
        fail("M5_DUAL_STALE_POOL\n");
    for(unsigned i=0;i<COUNT;++i) {
        if (tasks[i].live || tasks[i].phys || tasks[i].saved ||
            htmlk_user_space_frames(&spaces,tasks[i].handle))
            fail("M5_DUAL_STALE_TASK\n");
        tasks[i].entered=false;tasks[i].ticks=tasks[i].reports=0;
        tasks[i].length=0;
    }
    completed=started=0;
    uint32_t a,b,c,d;
    __asm__ volatile("cpuid":"=a"(a),"=b"(b),"=c"(c),"=d"(d):"a"(0x80000000U),"c"(0U));
    if(a<0x80000001U) fail("M5_DUAL_NX_REQUIRED\n");
    __asm__ volatile("cpuid":"=a"(a),"=b"(b),"=c"(c),"=d"(d):"a"(0x80000001U),"c"(0U));
    if(!(d&(1U<<20))) fail("M5_DUAL_NX_REQUIRED\n");
    /* M5 F-3: enable EFER.NXE for the NX stack and force EFER.SCE (bit 0)
     * clear for the whole batch. With SCE set, a CPL3 SYSCALL/SYSRET pair
     * bypasses the IDT gates and enters ring 0 on the user RSP; STAR/LSTAR
     * are inert once SCE is clear. old_efer is restored and checked below. */
    old_efer=rdmsr(0xc0000080U);
    const uint64_t guarded_efer=(old_efer|(1U<<11))&~1ULL;
    wrmsr(0xc0000080U,guarded_efer);
    const uint64_t active_efer=rdmsr(0xc0000080U);
    if (!(active_efer&(1U<<11))) fail("M5_DUAL_NX_NOT_ACTIVE\n");
    if (active_efer&1U) fail("M5_DUAL_SCE_ACTIVE\n");
    __asm__ volatile("mov %%cr0,%0":"=r"(old_cr0));
#ifdef HTMLK_M5_DUAL_FXSTATE
    if (loaded_fx!=-1 || !htmlk_fxstate_begin()) fail("M5_DUAL_FXSTATE_UNSUPPORTED\n");
    log_text("M5_DUAL_FXSTATE_READY\n");
#else
    /* TS prevents x87/MMX/SSE use (no per-task extended-state support). */
    uint64_t restricted=old_cr0|8U;
    __asm__ volatile("mov %0,%%cr0"::"r"(restricted):"memory");
    uint64_t check_cr0;
    __asm__ volatile("mov %%cr0,%0":"=r"(check_cr0));
    if (check_cr0!=restricted) fail("M5_DUAL_CR0_NOT_ACTIVE\n");
#endif
    for(unsigned i=0;i<count;++i) prepare(i,files[i],&programs[i],0);
    if(registry.live!=count*6 || !htmlk_user_spaces_valid(&spaces)) fail("M5_DUAL_OWNERS\n");
    log_text(count==2?"M5_DUAL_TWO_HKEX_READY\n":"M5_DUAL_ONE_HKEX_READY\n");
    timer_start();
    htmlk_m4_d1_start(activate(0));
    htmlk_m4_d1_main_rsp=0;
    if(completed!=started || completed<count || live || registry.live || cr3()!=old_cr3 || htmlk_tss_rsp0()!=old_rsp0 ||
       !htmlk_user_spaces_valid(&spaces)) fail("M5_DUAL_MAIN_RESTORE\n");
#ifdef HTMLK_M5_DUAL_FXSTATE
    if (!htmlk_fxstate_end()) fail("M5_DUAL_FXSTATE_RESTORE\n");
    loaded_fx=-1;
    log_text("M5_DUAL_FXSTATE_RESTORED\n");
    uint64_t check_cr0;
#else
    __asm__ volatile("mov %0,%%cr0"::"r"(old_cr0):"memory");
#endif
    wrmsr(0xc0000080U,old_efer);
    __asm__ volatile("mov %%cr0,%0":"=r"(check_cr0));
    if (check_cr0!=old_cr0 || rdmsr(0xc0000080U)!=old_efer)
        fail("M5_DUAL_ARCH_RESTORE\n");
    for(unsigned i=0;i<completed;++i) out_records[i]=completions[i];
    *out_count=completed;
    log_text("M5_DUAL_ALL_RECLAIMED\n");
    return true;
}
void htmlk_m4_user_preempt_probe(const struct limine_memmap_response *map,
                                const struct limine_hhdm_response *addr) {
    const char *paths[2]={"/dual-a.hke","/dual-b.hke"};
    struct htmlk_dual_completion records[HTMLK_DUAL_BATCH_LIMIT];
    unsigned n=0;
    (void)htmlk_m5_dual_run(map,addr,paths,2,records,&n);
}

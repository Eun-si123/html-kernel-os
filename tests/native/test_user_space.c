#include "user_space.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static _Alignas(4096) uint64_t backing[16][512];
int main(void) {
    const struct htmlk_page_pool pool = {0x1000,0x1000,0x11000};
    struct htmlk_frame_registry r;
    struct htmlk_user_spaces s;
    const uint64_t offset = (uintptr_t)backing - pool.first_phys;
    assert(htmlk_frames_init(&r,&pool));
    assert(!htmlk_user_spaces_init(&s,&r,1));
    assert(htmlk_user_spaces_init(&s,&r,offset));
    assert(htmlk_user_spaces_valid(&s));
    uint64_t a=0,b=0,out=99;
    assert(htmlk_user_space_claim(&s,0,&a) && a==2);
    assert(!htmlk_user_space_claim(&s,0,&out) && out==99);
    assert(!htmlk_user_spaces_init(&s,&r,offset));
    assert(!htmlk_user_space_claim(&s,2,&out) && out==99);
    const uint64_t *pa=htmlk_user_space_frames(&s,a);
    assert(pa && pa[0]==0x1000 && pa[5]==0x6000);
    uint64_t pressure[5];
    for(unsigned i=0;i<5;++i) assert(htmlk_frame_claim(&r,HTMLK_FRAME_DATA,&pressure[i]));
    assert(!htmlk_user_space_claim(&s,1,&out) && out==99);
    assert(r.live==11 && s.slots[1].generation==0 && htmlk_user_spaces_valid(&s));
    for(unsigned i=0;i<5;++i) assert(htmlk_frame_release(&r,HTMLK_FRAME_DATA,pressure[i]));
    assert(htmlk_user_space_claim(&s,1,&b) && b==3);
    const uint64_t *pb=htmlk_user_space_frames(&s,b);
    assert(pb && pb[0]==0x7000 && r.live==12);
    memset(backing,0xa5,sizeof(backing));
    unsigned released=99;
    assert(!htmlk_user_space_release(&s,a,pa[0],&released));
    assert(!htmlk_user_space_release(&s,a,pa[1]|7U,&released));
    assert(!htmlk_user_space_release(&s,a,0,&released));
    assert(released==99 && r.live==12 && backing[0][0]==UINT64_C(0xa5a5a5a5a5a5a5a5));
    /* Duplicate ownership and inconsistent registry metadata fail before writes. */
    uint64_t old=s.slots[1].phys[0];
    s.slots[1].phys[0]=pa[0];
    assert(!htmlk_user_spaces_valid(&s));
    assert(!htmlk_user_space_release(&s,a,0x200000,&released));
    s.slots[1].phys[0]=old;
    --r.live;
    assert(!htmlk_user_spaces_valid(&s) && !htmlk_user_space_release(&s,a,0x200000,&released));
    ++r.live;
    assert(htmlk_user_space_release(&s,a,pb[0],&released) && released==6);
    assert(!htmlk_user_space_frames(&s,a) && r.live==6);
    for(unsigned i=0;i<6;++i) for(unsigned j=0;j<512;++j) assert(backing[i][j]==0);
    for(unsigned i=6;i<16;++i) for(unsigned j=0;j<512;++j)
        assert(backing[i][j]==UINT64_C(0xa5a5a5a5a5a5a5a5));
    uint64_t fresh=0;
    assert(htmlk_user_space_claim(&s,0,&fresh) && fresh==4);
    assert(!htmlk_user_space_release(&s,a,pb[0],&released));
    assert(htmlk_user_space_release(&s,fresh,pb[0],&released));
    assert(htmlk_user_space_release(&s,b,0x200000,&released));
    assert(r.live==0 && htmlk_user_spaces_valid(&s));
    s.slots[0].generation=HTMLK_USER_SPACE_MAX_GENERATION-1;
    assert(htmlk_user_space_claim(&s,0,&fresh));
    assert(fresh==UINT64_MAX-1);
    assert(htmlk_user_space_release(&s,fresh,0x200000,&released));
    assert(!htmlk_user_space_claim(&s,0,&out) && out==99);
    assert(htmlk_user_spaces_init(&s,&r,UINT64_MAX & ~(HTMLK_PAGE_SIZE-1)));
    assert(!htmlk_user_space_claim(&s,0,&out) && out==99);
    assert(r.live==0 && s.slots[0].generation==0);
    puts("USER SPACE TRANSACTION/OWNERSHIP/SCRUB/REUSE PASS");
}

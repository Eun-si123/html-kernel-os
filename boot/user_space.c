#include "user_space.h"

_Static_assert(HTMLK_USER_SPACE_COUNT == 2U, "handle encoding");
_Static_assert(HTMLK_USER_SPACE_COUNT * HTMLK_USER_SPACE_FRAMES <= HTMLK_POOL_PAGES,
               "resident space capacity");
static enum htmlk_frame_owner kind(unsigned i) {
    return i < 4U ? HTMLK_FRAME_TABLE : HTMLK_FRAME_DATA;
}
static bool registry_valid(const struct htmlk_frame_registry *r) {
    if (!r || r->base < HTMLK_PAGE_SIZE ||
        (r->base & (HTMLK_PAGE_SIZE - 1U)) ||
        r->base > UINT64_MAX - HTMLK_POOL_PAGES * HTMLK_PAGE_SIZE ||
        r->live > HTMLK_POOL_PAGES) return false;
    unsigned live = 0;
    for (unsigned i = 0; i < HTMLK_POOL_PAGES; ++i) {
        if (r->owners[i] > HTMLK_FRAME_DATA) return false;
        if (r->owners[i] != HTMLK_FRAME_FREE) ++live;
    }
    return live == r->live;
}
static bool address_valid(uint64_t offset, uint64_t phys) {
    return phys && !(phys & ~HTMLK_M4_USER_PHYS_MASK) &&
           offset <= UINTPTR_MAX - phys - HTMLK_PAGE_SIZE;
}
bool htmlk_user_spaces_valid(const struct htmlk_user_spaces *s) {
    if (!s || !registry_valid(s->registry) || !s->hhdm ||
        (s->hhdm & (HTMLK_PAGE_SIZE - 1U))) return false;
    for (unsigned i = 0; i < HTMLK_USER_SPACE_COUNT; ++i) {
        const struct htmlk_user_space *p = &s->slots[i];
        if (p->generation > HTMLK_USER_SPACE_MAX_GENERATION) return false;
        if (!p->phys[0]) {
            for (unsigned j = 1; j < HTMLK_USER_SPACE_FRAMES; ++j)
                if (p->phys[j]) return false;
            continue;
        }
        if (!p->generation) return false;
        for (unsigned j = 0; j < HTMLK_USER_SPACE_FRAMES; ++j) {
            if (!address_valid(s->hhdm, p->phys[j]) ||
                !htmlk_frame_owned_by(s->registry, kind(j), p->phys[j]))
                return false;
            for (unsigned k = 0; k < j; ++k)
                if (p->phys[k] == p->phys[j]) return false;
            for (unsigned k = 0; k < i; ++k)
                for (unsigned l = 0; l < HTMLK_USER_SPACE_FRAMES; ++l)
                    if (s->slots[k].phys[l] == p->phys[j]) return false;
        }
    }
    return true;
}
bool htmlk_user_spaces_init(struct htmlk_user_spaces *s,
                            struct htmlk_frame_registry *r, uint64_t hhdm) {
    if (!s || !registry_valid(r) || r->live || !hhdm || (hhdm & (HTMLK_PAGE_SIZE-1U)))
        return false;
    *s = (struct htmlk_user_spaces){.registry=r, .hhdm=hhdm};
    return true;
}
static int resolve(const struct htmlk_user_spaces *s, uint64_t h) {
    if (!h || !htmlk_user_spaces_valid(s)) return -1;
    unsigned i = (unsigned)(h & 1U);
    return s->slots[i].phys[0] && s->slots[i].generation == (h >> 1) ?
           (int)i : -1;
}
const uint64_t *htmlk_user_space_frames(const struct htmlk_user_spaces *s, uint64_t h) {
    int i = resolve(s, h);
    return i < 0 ? 0 : s->slots[i].phys;
}
bool htmlk_user_space_claim(struct htmlk_user_spaces *s, unsigned i, uint64_t *handle) {
    if (!handle || !htmlk_user_spaces_valid(s) || i >= HTMLK_USER_SPACE_COUNT ||
        s->slots[i].phys[0] || s->slots[i].generation == HTMLK_USER_SPACE_MAX_GENERATION)
        return false;
    uint64_t phys[HTMLK_USER_SPACE_FRAMES];
    unsigned n = 0;
    while (n < HTMLK_USER_SPACE_FRAMES) {
        if (!htmlk_frame_claim(s->registry, kind(n), &phys[n])) break;
        ++n;
        if (!address_valid(s->hhdm, phys[n-1])) break;
    }
    /* Last frame can fail the HHDM bound even if all six claims succeeded. */
    if (n != HTMLK_USER_SPACE_FRAMES || !address_valid(s->hhdm, phys[n-1])) {
        while (n) {
            --n;
            (void)htmlk_frame_release(s->registry, kind(n), phys[n]);
        }
        return false;
    }
    struct htmlk_user_space *p = &s->slots[i];
    for (unsigned j = 0; j < HTMLK_USER_SPACE_FRAMES; ++j) p->phys[j] = phys[j];
    ++p->generation;
    *handle = (p->generation << 1) | i;
    return true;
}
bool htmlk_user_space_release(struct htmlk_user_spaces *s, uint64_t handle,
                               uint64_t current_cr3, unsigned *released) {
    int i = resolve(s, handle);
    if (i < 0 || !released || !current_cr3) return false;
    struct htmlk_user_space *p = &s->slots[i];
    const uint64_t root = current_cr3 & HTMLK_M4_USER_PHYS_MASK;
    if (!root) return false;
    for (unsigned j = 0; j < HTMLK_USER_SPACE_FRAMES; ++j)
        if (p->phys[j] == root) return false;
    /* Full ownership, distinctness and HHDM arithmetic were validated
     * before any mutation. No live CR3 may reference these private pages. */
    for (unsigned j = 0; j < HTMLK_USER_SPACE_FRAMES; ++j) {
        volatile uint64_t *page = (volatile uint64_t *)(uintptr_t)(s->hhdm + p->phys[j]);
        for (unsigned k = 0; k < HTMLK_PAGE_SIZE / sizeof(uint64_t); ++k) page[k] = 0;
    }
    unsigned n = 0;
    for (unsigned j = 0; j < HTMLK_USER_SPACE_FRAMES; ++j) {
        if (!htmlk_frame_release(s->registry, kind(j), p->phys[j])) return false;
        p->phys[j] = 0;
        ++n;
    }
    *released = n;
    return true;
}

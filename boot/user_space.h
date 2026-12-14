#ifndef HTMLK_USER_SPACE_H
#define HTMLK_USER_SPACE_H
#include "frame_owner.h"
#include "user_pages.h"

/* Trusted single-CPU manager. One manager per registry; callers serialize
 * mutations, own the HHDM mapping, and supply the actual current CR3 on
 * retirement. Handles are scoped to one initialized manager lifetime. */
#define HTMLK_USER_SPACE_COUNT 2U
#define HTMLK_USER_SPACE_FRAMES 6U
#define HTMLK_USER_SPACE_MAX_GENERATION (UINT64_MAX >> 1)
struct htmlk_user_space {
    uint64_t generation;
    uint64_t phys[HTMLK_USER_SPACE_FRAMES];
};
struct htmlk_user_spaces {
    struct htmlk_frame_registry *registry;
    uint64_t hhdm;
    struct htmlk_user_space slots[HTMLK_USER_SPACE_COUNT];
};
/* Initialize a fresh lifetime only against an empty registry. */
bool htmlk_user_spaces_init(struct htmlk_user_spaces *s,
                            struct htmlk_frame_registry *registry, uint64_t hhdm);
bool htmlk_user_spaces_valid(const struct htmlk_user_spaces *s);
bool htmlk_user_space_claim(struct htmlk_user_spaces *s, unsigned slot, uint64_t *handle);
const uint64_t *htmlk_user_space_frames(const struct htmlk_user_spaces *s, uint64_t handle);
/* Only for a retired, inactive address space: clear all owned pages before
 * release, reject stale handles and any current root inside its frame set.
 * On success report actual released frames and invalidate the old handle. */
bool htmlk_user_space_release(struct htmlk_user_spaces *s, uint64_t handle,
                               uint64_t current_cr3, unsigned *released);
#endif

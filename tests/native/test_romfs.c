#include "romfs.h"
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static const uint8_t alpha[] = {'A','B','C','D'};
static const uint8_t beta[] = {0,255,12};

int main(void) {
    const struct htmlk_romfs_file files[] = {
        {"/a", alpha, sizeof(alpha)},
        {"/config/build.txt", beta, sizeof(beta)},
        {"/zero", 0, 0},
    };
    const struct htmlk_romfs_volume volume = {files, 3};
    assert(htmlk_romfs_validate(&volume));
    assert(htmlk_romfs_path_valid("/valid/child-2.txt"));
    const char *invalid[] = {"", "a", "/", "//a", "/a/", "/a//b",
                             "/.", "/..", "/a/../b", "/a/./b",
                             "/a?b", "/a\\b", "/a\xc3\xa9"};
    for (size_t i = 0; i < sizeof(invalid)/sizeof(invalid[0]); ++i)
        assert(!htmlk_romfs_path_valid(invalid[i]));
    char too_long[HTMLK_ROMFS_MAX_PATH + 3] = {'/'};
    for (size_t i = 1; i < sizeof(too_long)-1; ++i) too_long[i] = 'a';
    assert(!htmlk_romfs_path_valid(too_long));
    /* Exact maximum path boundary: 63 bytes accepted, 64 rejected. */
    char max_path[HTMLK_ROMFS_MAX_PATH + 1];
    max_path[0] = '/';
    for (size_t i = 1; i < HTMLK_ROMFS_MAX_PATH; ++i) max_path[i] = 'a';
    max_path[HTMLK_ROMFS_MAX_PATH] = 0;
    assert(strlen(max_path) == HTMLK_ROMFS_MAX_PATH);
    assert(htmlk_romfs_path_valid(max_path));
    char over_path[HTMLK_ROMFS_MAX_PATH + 2];
    memcpy(over_path, max_path, sizeof(max_path));
    over_path[HTMLK_ROMFS_MAX_PATH] = 'a';
    over_path[HTMLK_ROMFS_MAX_PATH + 1] = 0;
    assert(strlen(over_path) == HTMLK_ROMFS_MAX_PATH + 1U);
    assert(!htmlk_romfs_path_valid(over_path));
    char trailing[HTMLK_ROMFS_MAX_PATH + 1];
    memcpy(trailing, max_path, sizeof(max_path));
    trailing[HTMLK_ROMFS_MAX_PATH - 1] = '/';
    assert(strlen(trailing) == HTMLK_ROMFS_MAX_PATH);
    assert(!htmlk_romfs_path_valid(trailing)); /* empty final segment */
    assert(htmlk_romfs_path_valid("/A-z_0.9/..hidden/a_b"));
    assert(!htmlk_romfs_path_valid("/a~b"));
    assert(!htmlk_romfs_path_valid("/a:b"));
    assert(!htmlk_romfs_path_valid("/a@b"));
    assert(!htmlk_romfs_path_valid("/a b"));
    assert(!htmlk_romfs_path_valid("/a\tb"));
    assert(!htmlk_romfs_path_valid("/a\x7f" "b"));

    uint8_t dst[7] = {0x55,0x55,0x55,0x55,0x55,0x55,0x55};
    size_t got = 99;
    assert(htmlk_romfs_read(&volume, "/a", 1, dst, 2, &got));
    assert(got == 2 && dst[0] == 'B' && dst[1] == 'C' && dst[2] == 0x55);
    assert(htmlk_romfs_read(&volume, "/config/build.txt", 0, dst, 3, &got));
    assert(got == 3 && dst[0] == 0 && dst[1] == 255 && dst[2] == 12);
    assert(htmlk_romfs_read(&volume, "/a", SIZE_MAX, dst, sizeof(dst), &got) && got == 0);
    assert(htmlk_romfs_read(&volume, "/a", sizeof(alpha), dst, sizeof(dst), &got) && got == 0);
    uint8_t full[4] = {0, 0, 0, 0};
    assert(htmlk_romfs_read(&volume, "/a", 0, full, SIZE_MAX, &got) &&
           got == sizeof(alpha) && full[3] == 'D');
    uint8_t one[1] = {0};
    assert(htmlk_romfs_read(&volume, "/a", sizeof(alpha) - 1U, one, sizeof(one), &got) &&
           got == 1 && one[0] == 'D');
    uint8_t untouched[2] = {0x11, 0x22};
    assert(htmlk_romfs_read(&volume, "/a", 0, untouched, 0, &got) && got == 0 &&
           untouched[0] == 0x11 && untouched[1] == 0x22);
    assert(!htmlk_romfs_read(&volume, "/ab", 0, dst, sizeof(dst), &got) && got == 0);
    assert(!htmlk_romfs_read(&volume, "/config", 0, dst, sizeof(dst), &got) && got == 0);
    assert(htmlk_romfs_read(&volume, "/zero", 0, dst, sizeof(dst), &got) && got == 0);
    assert(htmlk_romfs_read(&volume, "/a", 0, 0, 0, &got) && got == 0);
    assert(!htmlk_romfs_read(&volume, "/a", 0, 0, 1, &got) && got == 0);
    assert(!htmlk_romfs_read(&volume, "/missing", 0, dst, 3, &got) && got == 0);
    assert(!htmlk_romfs_read(&volume, "/../a", 0, dst, 3, &got) && got == 0);
    assert(!htmlk_romfs_read(&volume, "/a", 0, dst, 2, 0));
    assert(dst[3] == 0x55 && dst[4] == 0x55);

    const struct htmlk_romfs_file duplicate[] = {{"/a", alpha, 1}, {"/a", beta, 1}};
    const struct htmlk_romfs_file unsorted[] = {{"/z", alpha, 1}, {"/a", beta, 1}};
    const struct htmlk_romfs_file bad_path[] = {{"/a/../b", alpha, 1}};
    const struct htmlk_romfs_file bad_pointer[] = {{"/a", 0, 1}};
    const struct htmlk_romfs_file bad_length[] = {{"/a", alpha, HTMLK_ROMFS_MAX_FILE_BYTES + 1}};
    assert(!htmlk_romfs_validate(&(struct htmlk_romfs_volume){duplicate, 2}));
    assert(!htmlk_romfs_validate(&(struct htmlk_romfs_volume){unsorted, 2}));
    assert(!htmlk_romfs_validate(&(struct htmlk_romfs_volume){bad_path, 1}));
    assert(!htmlk_romfs_validate(&(struct htmlk_romfs_volume){bad_pointer, 1}));
    assert(!htmlk_romfs_validate(&(struct htmlk_romfs_volume){bad_length, 1}));
    assert(!htmlk_romfs_validate(&(struct htmlk_romfs_volume){files, 17}));
    assert(!htmlk_romfs_validate(&(struct htmlk_romfs_volume){files, 0}));
    assert(!htmlk_romfs_validate(0));
    struct htmlk_romfs_file aggregate[9];
    char names[9][4];
    for (size_t i = 0; i < 9; ++i) {
        names[i][0] = '/'; names[i][1] = 'a';
        names[i][2] = (char)('0' + i); names[i][3] = 0;
        aggregate[i] = (struct htmlk_romfs_file){names[i], alpha, 4096};
    }
    assert(htmlk_romfs_validate(&(struct htmlk_romfs_volume){aggregate, 8}));
    assert(!htmlk_romfs_validate(&(struct htmlk_romfs_volume){aggregate, 9}));
    aggregate[8].length = 0; /* exactly 32768 bytes plus a zero-length 9th */
    assert(htmlk_romfs_validate(&(struct htmlk_romfs_volume){aggregate, 9}));
    /* Byte-order sorting: "\0" sorts before '/', so "/a" < "/a/b". */
    const struct htmlk_romfs_file prefix_ok[] = {{"/a", alpha, 1}, {"/a/b", alpha, 1}};
    const struct htmlk_romfs_file prefix_bad[] = {{"/a/b", alpha, 1}, {"/a", alpha, 1}};
    const struct htmlk_romfs_volume prefix_volume = {prefix_ok, 2};
    assert(htmlk_romfs_validate(&prefix_volume));
    assert(!htmlk_romfs_validate(&(struct htmlk_romfs_volume){prefix_bad, 2}));
    assert(htmlk_romfs_read(&prefix_volume, "/a", 0, dst, 1, &got) && got == 1 && dst[0] == 'A');
    assert(htmlk_romfs_read(&prefix_volume, "/a/b", 0, dst, 1, &got) && got == 1 && dst[0] == 'A');
    /* Exactly the 16-file maximum is accepted; zero-length data may be non-NULL. */
    struct htmlk_romfs_file sixteen[16];
    char names16[16][5];
    for (size_t i = 0; i < 16; ++i) {
        names16[i][0] = '/'; names16[i][1] = 'f';
        names16[i][2] = (char)('a' + i / 10U);
        names16[i][3] = (char)('0' + i % 10U);
        names16[i][4] = 0;
        sixteen[i] = (struct htmlk_romfs_file){names16[i], alpha, i == 0 ? 0U : 1U};
    }
    assert(htmlk_romfs_validate(&(struct htmlk_romfs_volume){sixteen, 16}));
    assert(!htmlk_romfs_validate(&(struct htmlk_romfs_volume){sixteen, 17}));
    assert(htmlk_romfs_read(&(struct htmlk_romfs_volume){sixteen, 16}, "/fa0", 0,
                            dst, sizeof(dst), &got) && got == 0);
    assert(!htmlk_romfs_read(&(struct htmlk_romfs_volume){duplicate,2}, "/a",0,dst,3,&got));
    puts("M5 ROMFS HOST BOUNDS/NEGATIVES PASS");
    return 0;
}

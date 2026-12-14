/* Pure host proof: M5-D run command only exists in explicit combined mode. */
#include "serial_command.h"
#include "console_history.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static void check(const char *cmd, enum htmlk_console_command_kind expected,
                  const char *path) {
    struct htmlk_console_command got = htmlk_console_parse(cmd);
    assert(got.kind == expected);
    if (path) assert(got.path && strcmp(got.path,path)==0);
    else assert(got.path == 0);
}

static void history_contract(void) {
    struct htmlk_run_history h = {0};
    assert(htmlk_run_history_count(&h) == 0 && !htmlk_run_history_at(&h, 0));
    assert(!htmlk_run_record_append(&h, "/../bad", HTMLK_RUN_OK, 0));
    assert(!htmlk_run_record_append(&h, "/app", HTMLK_RUN_NONZERO, 0));
    assert(!htmlk_run_record_append(&h, "/app", HTMLK_RUN_FAULT, 7));
    assert(!htmlk_run_record_append(&h, "/app", HTMLK_RUN_RESULT_COUNT, 0));
    char path[] = "/app0";
    for (unsigned i = 0; i < 25; ++i) {
        path[4] = '0' + i % 10;
        enum htmlk_run_result result = (enum htmlk_run_result)(i % 5);
        assert(htmlk_run_record_append(&h, path, result, result == HTMLK_RUN_NONZERO ? 255 : 0));
    }
    path[4] = 'x';
    assert(h.total == 25 && htmlk_run_history_count(&h) == 8);
    for (unsigned i = 0; i < HTMLK_RUN_RESULT_COUNT; ++i) assert(h.counts[i] == 5);
    for (unsigned i = 0; i < 8; ++i) {
        const struct htmlk_run_record *r = htmlk_run_history_at(&h, i);
        assert(r && r->sequence == 18 + i && r->result == (enum htmlk_run_result)((17 + i) % 5));
        assert(r->path[4] == (char)('0' + (17 + i) % 10) && r->path[5] == 0);
    }
    assert(!htmlk_run_history_at(&h, 8));
    h.total = UINT64_MAX - 1;
    assert(htmlk_run_record_append(&h, "/last", HTMLK_RUN_OK, 0));
    assert(!htmlk_run_can_start(&h) && h.total == UINT64_MAX);
    assert(!htmlk_run_record_append(&h, "/next", HTMLK_RUN_OK, 0));
    assert(htmlk_run_history_at(&h, 7)->sequence == UINT64_MAX);
}
int main(void) {
    history_contract();
    check("status", HTMLK_CONSOLE_STATUS, 0);
    check("history", HTMLK_CONSOLE_HISTORY, 0);
    check("status extra", HTMLK_CONSOLE_UNKNOWN, 0);
    check("history ", HTMLK_CONSOLE_UNKNOWN, 0);
    check("run /apps/hello.hke", HTMLK_CONSOLE_RUN, "/apps/hello.hke");
    check("run /missing.hke", HTMLK_CONSOLE_RUN, "/missing.hke");
    check("run /", HTMLK_CONSOLE_BAD_PATH, 0);
    check("run /../welcome.txt", HTMLK_CONSOLE_BAD_PATH, 0);
    check("run /a//b", HTMLK_CONSOLE_BAD_PATH, 0);
    check("run /a/./b", HTMLK_CONSOLE_BAD_PATH, 0);
    check("run /bad name", HTMLK_CONSOLE_BAD_PATH, 0);
    check("run /good-name_3.hke", HTMLK_CONSOLE_RUN,"/good-name_3.hke");
    check("run", HTMLK_CONSOLE_UNKNOWN, 0);
    check("RUN /apps/hello.hke", HTMLK_CONSOLE_UNKNOWN, 0);
    check("run  /apps/hello.hke", HTMLK_CONSOLE_BAD_PATH, 0);
    check("run /apps/hello.hke ", HTMLK_CONSOLE_BAD_PATH, 0);
    check("cat /welcome.txt", HTMLK_CONSOLE_CAT, "/welcome.txt");
    check("help", HTMLK_CONSOLE_HELP, 0);
    check("ls", HTMLK_CONSOLE_LS, 0);
    check("exit", HTMLK_CONSOLE_EXIT, 0);
    puts("M5-D HOST RUN PARSER CANONICAL/INVALID PASS");
    return 0;
}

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
    const struct htmlk_user_run_usage usage = {1, 6, 4, true};
    assert(htmlk_run_history_count(&h) == 0 && !htmlk_run_history_at(&h, 0));
    assert(!htmlk_run_record_append(&h, "/../bad", HTMLK_RUN_OK, 0, usage));
    assert(!htmlk_run_record_append(&h, "/app", HTMLK_RUN_NONZERO, 0, usage));
    assert(!htmlk_run_record_append(&h, "/app", HTMLK_RUN_FAULT, 7, usage));
    assert(!htmlk_run_record_append(&h, "/app", HTMLK_RUN_RESULT_COUNT, 0, usage));
    char path[] = "/app0";
    for (unsigned i = 0; i < 25; ++i) {
        path[4] = '0' + i % 10;
        enum htmlk_run_result result = (enum htmlk_run_result)(i % 5);
        assert(htmlk_run_record_append(&h, path, result, result == HTMLK_RUN_NONZERO ? 255 : 0, usage));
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
    assert(!htmlk_run_history_find(&h, 0) && !htmlk_run_history_find(&h, 17) &&
           !htmlk_run_history_find(&h, 26) && !htmlk_run_history_find(NULL, 1));
    for (uint64_t id = 18; id <= 25; ++id) {
        const struct htmlk_run_record *r = htmlk_run_history_find(&h, id);
        assert(r == htmlk_run_history_at(&h, (unsigned)(id - 18)));
        assert(r->usage.reports == 1 && r->usage.reclaimed_frames == 6 &&
               r->usage.irq_ticks == 4 && r->usage.timer_enabled);
    }
    assert(!htmlk_run_record_append(&h, "/bad", HTMLK_RUN_OK, 0,
        (struct htmlk_user_run_usage){0,6,0,false}));
    assert(!htmlk_run_record_append(&h, "/bad", HTMLK_RUN_TIMEOUT, 0,
        (struct htmlk_user_run_usage){0,6,0,false}));
    assert(!htmlk_run_record_append(&h, "/bad", HTMLK_RUN_FAULT, 0,
        (struct htmlk_user_run_usage){0,5,0,false}));
    assert(!htmlk_run_record_append(&h, "/bad", HTMLK_RUN_FAULT, 0,
        (struct htmlk_user_run_usage){0,6,1,false}));
    assert(!htmlk_run_record_append(&h, "/bad", HTMLK_RUN_FAULT, 0,
        (struct htmlk_user_run_usage){9,6,0,true}));
    assert(!htmlk_run_record_append(&h, "/bad", HTMLK_RUN_FAULT, 0,
        (struct htmlk_user_run_usage){0,6,5,true}));
    assert(h.total == 25);
    h.total = UINT64_MAX - 1;
    assert(htmlk_run_record_append(&h, "/last", HTMLK_RUN_OK, 0, usage));
    assert(!htmlk_run_can_start(&h) && h.total == UINT64_MAX);
    assert(!htmlk_run_record_append(&h, "/next", HTMLK_RUN_OK, 0, usage));
    assert(htmlk_run_history_at(&h, 7)->sequence == UINT64_MAX);
}
int main(void) {
    history_contract();
    uint64_t id = 42;
    assert(htmlk_console_parse_sequence("18446744073709551615", &id) && id == UINT64_MAX);
    assert(!htmlk_console_parse_sequence("18446744073709551616", &id) && id == UINT64_MAX);
    assert(!htmlk_console_parse_sequence("01", &id));
    assert(!htmlk_console_parse_sequence("0", &id));
    assert(!htmlk_console_parse_sequence("1 ", &id));
    assert(!htmlk_console_parse_sequence("1", NULL));
    assert(!htmlk_console_parse_sequence(NULL, &id));
    check("inspect 1", HTMLK_CONSOLE_INSPECT, "1");
    check("inspect 18446744073709551615", HTMLK_CONSOLE_INSPECT, "18446744073709551615");
    check("inspect 18446744073709551616", HTMLK_CONSOLE_BAD_ID, 0);
    check("inspect 0", HTMLK_CONSOLE_BAD_ID, 0);
    check("inspect 01", HTMLK_CONSOLE_BAD_ID, 0);
    check("inspect -1", HTMLK_CONSOLE_BAD_ID, 0);
    check("inspect 1 extra", HTMLK_CONSOLE_BAD_ID, 0);
    check("inspect", HTMLK_CONSOLE_BAD_ID, 0);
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

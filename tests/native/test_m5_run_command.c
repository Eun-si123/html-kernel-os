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
    for (unsigned i = 0; i < HTMLK_RUN_RESULT_COUNT; ++i) assert(h.counts[i] == (i==HTMLK_RUN_CANCELLED?0U:5U));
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
        (struct htmlk_user_run_usage){9,6,0,false}));
    assert(!htmlk_run_record_append(&h, "/bad", HTMLK_RUN_FAULT, 0,
        (struct htmlk_user_run_usage){0,6,5,true}));
    assert(h.total == 25);
    h.total = UINT64_MAX - 1;
    assert(htmlk_run_record_append(&h, "/last", HTMLK_RUN_OK, 0, usage));
    assert(!htmlk_run_can_start(&h) && h.total == UINT64_MAX);
    assert(!htmlk_run_record_append(&h, "/next", HTMLK_RUN_OK, 0, usage));
    assert(htmlk_run_history_at(&h, 7)->sequence == UINT64_MAX);
    /* 63 bytes is the longest canonical path a record copies; 64 bytes or a
     * non-canonical 63-byte path is refused without changing the ring. */
    struct htmlk_run_history hlong = {0};
    char longpath[66];
    longpath[0] = '/';
    for (unsigned i = 1; i < 63U; ++i) longpath[i] = 'p';
    longpath[63] = 0;
    assert(strlen(longpath) == 63);
    assert(htmlk_run_record_append(&hlong, longpath, HTMLK_RUN_FAULT, 0, usage));
    assert(hlong.total == 1 && hlong.counts[HTMLK_RUN_FAULT] == 1);
    assert(strcmp(hlong.entries[0].path, longpath) == 0 &&
           hlong.entries[0].path[63] == 0);
    const struct htmlk_run_record *lr = htmlk_run_history_find(&hlong, 1);
    assert(lr && strcmp(lr->path, longpath) == 0);
    longpath[63] = 'p'; longpath[64] = 0;
    assert(strlen(longpath) == 64);
    assert(!htmlk_run_record_append(&hlong, longpath, HTMLK_RUN_FAULT, 0, usage));
    longpath[62] = '/'; longpath[63] = 0; /* 63 bytes ending with '/' */
    assert(strlen(longpath) == 63 && !htmlk_run_record_append(&hlong, longpath,
           HTMLK_RUN_FAULT, 0, usage));
    assert(hlong.total == 1);
}
int main(void) {
    history_contract();
    char first[64]="unchanged",second[64]="untouched";
    assert(!htmlk_console_parse_pair("/a /../b",first,second));
    assert(strcmp(first,"unchanged")==0 && strcmp(second,"untouched")==0);
    assert(!htmlk_console_parse_pair("/a  /b",first,second));
    assert(!htmlk_console_parse_pair("/a /b ",first,second));
    assert(!htmlk_console_parse_pair("/a",first,second));
    assert(!htmlk_console_parse_pair(NULL,first,second));
    assert(!htmlk_console_parse_pair("/a /b",first,first));
    assert(htmlk_console_parse_pair("/a /a",first,second));
    assert(strcmp(first,"/a")==0 && strcmp(second,"/a")==0);
    char pair[128];
    pair[0]='/'; pair[63]=' '; pair[64]='/'; pair[127]=0;
    for(unsigned i=1;i<63;++i) pair[i]='a';
    for(unsigned i=65;i<127;++i) pair[i]='b';
    assert(htmlk_console_parse_pair(pair,first,second));
    assert(strlen(first)==63 && strlen(second)==63);
    pair[63]='a';
    assert(!htmlk_console_parse_pair(pair,first,second));
#ifdef HTMLK_M5_DUAL_CONSOLE
    check("catalog",HTMLK_CONSOLE_CATALOG,0);
    check("runpair /a /b",HTMLK_CONSOLE_RUNPAIR,"/a /b");
    check("runpair /a /a",HTMLK_CONSOLE_RUNPAIR,"/a /a");
    check("runpair",HTMLK_CONSOLE_BAD_PATH,0);
    check("runpair /a /b /c",HTMLK_CONSOLE_BAD_PATH,0);
    check("runpair /a  /b",HTMLK_CONSOLE_BAD_PATH,0);
    pair[63]=' ';
    struct htmlk_console_line line;
    htmlk_console_line_clear(&line);
    for(const char *prefix="runpair ";*prefix;++prefix)
        assert(htmlk_console_line_feed(&line,(uint8_t)*prefix)==HTMLK_CONSOLE_WAIT);
    for(unsigned i=0;i<127;++i)
        assert(htmlk_console_line_feed(&line,(uint8_t)pair[i])==HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line,'\r')==HTMLK_CONSOLE_READY);
    assert(htmlk_console_parse(line.bytes).kind==HTMLK_CONSOLE_RUNPAIR);
#else
    check("catalog",HTMLK_CONSOLE_UNKNOWN,0);
    check("runpair /a /b",HTMLK_CONSOLE_UNKNOWN,0);
#endif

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

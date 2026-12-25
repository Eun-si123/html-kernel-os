#include "serial_command.h"
#include "romfs.h"
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static void enter(struct htmlk_console_line *line, const char *text) {
    htmlk_console_line_clear(line);
    for (; *text; ++text)
        assert(htmlk_console_line_feed(line, (uint8_t)*text) == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(line, '\r') == HTMLK_CONSOLE_READY);
}

int main(void) {
    struct htmlk_console_line line;
    htmlk_console_line_clear(&line);
    assert(line.length == 0 && line.bytes[0] == 0 && !line.invalid);
    assert(htmlk_console_line_feed(&line, '\r') == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(0, 'a') == HTMLK_CONSOLE_INVALID);
    htmlk_console_line_clear(0);
    enter(&line, "help");
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_HELP);
    enter(&line, "ls");
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_LS);
    enter(&line, "exit");
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_EXIT);
    enter(&line, "cat /config/build.txt");
    struct htmlk_console_command cmd = htmlk_console_parse(line.bytes);
    assert(cmd.kind == HTMLK_CONSOLE_CAT && strcmp(cmd.path,"/config/build.txt") == 0);
    enter(&line, "cat /missing.txt");
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_CAT);
    enter(&line, "cat /../welcome.txt");
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_BAD_PATH);
    enter(&line, "cat /");
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_BAD_PATH);
    enter(&line, "CAT /welcome.txt");
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_UNKNOWN);
    enter(&line, "cat");
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_UNKNOWN);
    enter(&line, "hepl");
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_UNKNOWN);
    assert(htmlk_console_parse(0).kind == HTMLK_CONSOLE_UNKNOWN);
    assert(htmlk_console_parse("status").kind == HTMLK_CONSOLE_UNKNOWN);
    assert(htmlk_console_parse("history").kind == HTMLK_CONSOLE_UNKNOWN);
    assert(htmlk_console_parse("inspect 1").kind == HTMLK_CONSOLE_UNKNOWN);

    htmlk_console_line_clear(&line);
    for (const char *text = "helxp"; *text; ++text)
        assert(htmlk_console_line_feed(&line, (uint8_t)*text) == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line, 8) == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line, 8) == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line, 'p') == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line, '\n') == HTMLK_CONSOLE_READY);
    assert(strcmp(line.bytes,"help") == 0);
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_HELP);

    htmlk_console_line_clear(&line);
    for (size_t i=0;i<HTMLK_CONSOLE_LINE_CAP-1;++i)
        assert(htmlk_console_line_feed(&line,'a') == HTMLK_CONSOLE_WAIT);
    assert(!line.invalid && line.length == HTMLK_CONSOLE_LINE_CAP-1);
    assert(htmlk_console_line_feed(&line,'b') == HTMLK_CONSOLE_WAIT);
    assert(line.invalid && line.length == HTMLK_CONSOLE_LINE_CAP-1);
    assert(htmlk_console_line_feed(&line,8) == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line,'c') == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line,'\r') == HTMLK_CONSOLE_INVALID);
    htmlk_console_line_clear(&line);
    assert(line.length == 0 && !line.invalid);
    assert(htmlk_console_line_feed(&line,'h') == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line,0) == HTMLK_CONSOLE_WAIT);
    assert(line.invalid && htmlk_console_line_feed(&line,'\r') == HTMLK_CONSOLE_INVALID);
    htmlk_console_line_clear(&line);
    assert(htmlk_console_line_feed(&line,255) == HTMLK_CONSOLE_WAIT);
    assert(line.invalid);
    htmlk_console_line_clear(&line);
    assert(htmlk_console_line_feed(&line,127) == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line,'x') == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line,'\r') == HTMLK_CONSOLE_READY);
    assert(strcmp(line.bytes,"x") == 0);

    /* Exact line-length boundary: 95 accepted characters are a real line, the
     * 96th byte invalidates it; NUL terminates at the final legal slot. */
    htmlk_console_line_clear(&line);
    for (size_t i = 0; i < HTMLK_CONSOLE_LINE_CAP - 1; ++i)
        assert(htmlk_console_line_feed(&line, 'a') == HTMLK_CONSOLE_WAIT);
    assert(line.length == HTMLK_CONSOLE_LINE_CAP - 1 && !line.invalid);
    assert(htmlk_console_line_feed(&line, '\r') == HTMLK_CONSOLE_READY);
    assert(line.bytes[HTMLK_CONSOLE_LINE_CAP - 1] == 0);
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_UNKNOWN);

    /* CRLF: the line is consumed once and cleared by the caller; the LF of a
     * CRLF pair is an empty line (WAIT), never a second READY or INVALID. */
    htmlk_console_line_clear(&line);
    assert(htmlk_console_line_feed(&line, '\r') == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line, '\n') == HTMLK_CONSOLE_WAIT);
    enter(&line, "exit");
    htmlk_console_line_clear(&line);
    assert(htmlk_console_line_feed(&line, '\n') == HTMLK_CONSOLE_WAIT);
    assert(line.length == 0 && !line.invalid);

    /* Delete (127) removes the previous character just like backspace. */
    htmlk_console_line_clear(&line);
    for (const char *text = "helpx"; *text; ++text)
        assert(htmlk_console_line_feed(&line, (uint8_t)*text) == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line, 127) == HTMLK_CONSOLE_WAIT);
    assert(htmlk_console_line_feed(&line, '\r') == HTMLK_CONSOLE_READY);
    assert(strcmp(line.bytes, "help") == 0);
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_HELP);

    /* Every other control byte and every non-ASCII byte invalidates the line
     * until the newline; DEL and BS are the only accepted control inputs. */
    const uint8_t rejected[] = {1, 2, 7, 9, 11, 12, 27, 31, 128, 200, 255};
    for (size_t i = 0; i < sizeof(rejected)/sizeof(rejected[0]); ++i) {
        htmlk_console_line_clear(&line);
        assert(htmlk_console_line_feed(&line, rejected[i]) == HTMLK_CONSOLE_WAIT);
        assert(line.invalid && line.length == 0);
        assert(htmlk_console_line_feed(&line, '\n') == HTMLK_CONSOLE_INVALID);
    }
    /* Printable 32..126 stays legal, including the boundary space and '~'. */
    htmlk_console_line_clear(&line);
    assert(htmlk_console_line_feed(&line, '~') == HTMLK_CONSOLE_WAIT);
    assert(!line.invalid && line.length == 1);
    assert(htmlk_console_line_feed(&line, '\r') == HTMLK_CONSOLE_READY);
    assert(htmlk_console_parse(line.bytes).kind == HTMLK_CONSOLE_UNKNOWN);

    /* cat path boundary: 63 bytes is the longest canonical ROMFS path. */
    char cat63[96];
    memcpy(cat63, "cat /", 5);
    for (size_t i = 5; i < 5 + 62; ++i) cat63[i] = 'a';
    cat63[5 + 62] = 0;
    assert(strlen(cat63) == 4 + HTMLK_ROMFS_MAX_PATH);
    assert(htmlk_console_parse(cat63).kind == HTMLK_CONSOLE_CAT);
    assert(strcmp(htmlk_console_parse(cat63).path, cat63 + 4) == 0);
    char cat64[96];
    memcpy(cat64, "cat /", 5);
    for (size_t i = 5; i < 5 + 63; ++i) cat64[i] = 'a';
    cat64[5 + 63] = 0;
    assert(strlen(cat64) == 4 + HTMLK_ROMFS_MAX_PATH + 1U);
    assert(htmlk_console_parse(cat64).kind == HTMLK_CONSOLE_BAD_PATH);
    assert(htmlk_console_parse("cat  /a").kind == HTMLK_CONSOLE_BAD_PATH);
    assert(htmlk_console_parse("cat /a ").kind == HTMLK_CONSOLE_BAD_PATH);
    assert(htmlk_console_parse("cat /a b").kind == HTMLK_CONSOLE_BAD_PATH);

    uint64_t seq = 0;
    assert(htmlk_console_parse_sequence("9999999999999999999", &seq) &&
           seq == UINT64_C(9999999999999999999));
    assert(htmlk_console_parse_sequence("10000000000000000000", &seq) &&
           seq == UINT64_C(10000000000000000000));
    assert(htmlk_console_parse_sequence("18446744073709551615", &seq) && seq == UINT64_MAX);
    assert(!htmlk_console_parse_sequence("18446744073709551616", &seq));
    assert(!htmlk_console_parse_sequence("999999999999999999999", &seq));
    assert(!htmlk_console_parse_sequence(" 1", &seq));
    assert(!htmlk_console_parse_sequence("+1", &seq));
    assert(!htmlk_console_parse_sequence("1\t", &seq));
    puts("M5 SERIAL PARSER HOST BOUNDS/RECOVERY PASS");
    return 0;
}

#include "serial_command.h"
#include "romfs.h"

void htmlk_console_line_clear(struct htmlk_console_line *line) {
    if (line == 0) return;
    line->length = 0;
    line->invalid = false;
    line->bytes[0] = 0;
}

enum htmlk_console_line_event htmlk_console_line_feed(struct htmlk_console_line *line,
                                                      uint8_t input) {
    if (line == 0) return HTMLK_CONSOLE_INVALID;
    if (input == '\r' || input == '\n') {
        if (line->invalid) return HTMLK_CONSOLE_INVALID;
        if (line->length == 0) return HTMLK_CONSOLE_WAIT;
        line->bytes[line->length] = 0;
        return HTMLK_CONSOLE_READY;
    }
    if (input == 8 || input == 127) {
        if (line->length != 0 && !line->invalid) --line->length;
        return HTMLK_CONSOLE_WAIT;
    }
    if (input < 32 || input > 126 || line->length >= HTMLK_CONSOLE_LINE_CAP - 1) {
        line->invalid = true;
        return HTMLK_CONSOLE_WAIT;
    }
    if (!line->invalid) line->bytes[line->length++] = (char)input;
    return HTMLK_CONSOLE_WAIT;
}

static bool equal(const char *a, const char *b) {
    if (a == 0 || b == 0) return false;
    for (size_t i = 0; i < HTMLK_CONSOLE_LINE_CAP; ++i) {
        if (a[i] != b[i]) return false;
        if (a[i] == 0) return true;
    }
    return false;
}

bool htmlk_console_parse_sequence(const char *text, uint64_t *out) {
    if (!text || !out || text[0] < '1' || text[0] > '9') return false;
    uint64_t value = 0;
    for (unsigned i = 0; i <= 20U; ++i) {
        unsigned char ch = (unsigned char)text[i];
        if (!ch) { *out = value; return true; }
        if (i == 20U || ch < '0' || ch > '9') return false;
        unsigned digit = ch - '0';
        if (value > (UINT64_MAX - digit) / 10U) return false;
        value = value * 10U + digit;
    }
    return false;
}

bool htmlk_console_parse_pair(const char *arg, char first[64], char second[64]) {
    if (!arg || !first || !second || first==second) return false;
    char a[64], b[64];
    unsigned i=0,j=0;
    while (arg[i] && arg[i]!=' ' && i<63U) { a[i]=arg[i];++i; }
    if (arg[i]!=' ') return false;
    a[i]=0;
    const char *tail=arg+i+1;
    while (tail[j] && j<63U) { b[j]=tail[j];++j; }
    if (tail[j]) return false;
    b[j]=0;
    if (!htmlk_romfs_path_valid(a) || !htmlk_romfs_path_valid(b)) return false;
    for(unsigned k=0;k<=i;++k) first[k]=a[k];
    for(unsigned k=0;k<=j;++k) second[k]=b[k];
    return true;
}
struct htmlk_console_command htmlk_console_parse(const char *line) {
    if (equal(line, "help")) return (struct htmlk_console_command){HTMLK_CONSOLE_HELP, 0};
    if (equal(line, "ls")) return (struct htmlk_console_command){HTMLK_CONSOLE_LS, 0};
    if (equal(line, "exit")) return (struct htmlk_console_command){HTMLK_CONSOLE_EXIT, 0};
    if (line != 0 && line[0] == 'c' && line[1] == 'a' &&
        line[2] == 't' && line[3] == ' ') {
        const char *path = &line[4];
        if (!htmlk_romfs_path_valid(path))
            return (struct htmlk_console_command){HTMLK_CONSOLE_BAD_PATH, 0};
        return (struct htmlk_console_command){HTMLK_CONSOLE_CAT, path};
    }
#if defined(HTMLK_M5_INTERACTIVE_RUN) || defined(HTMLK_M5_DUAL_CONSOLE)
#ifdef HTMLK_M5_DUAL_CONSOLE
    if (equal(line,"catalog")) return (struct htmlk_console_command){HTMLK_CONSOLE_CATALOG,0};
    if (equal(line,"runpair")) return (struct htmlk_console_command){HTMLK_CONSOLE_BAD_PATH,0};
    if (line && line[0]=='r' && line[1]=='u' && line[2]=='n' &&
        line[3]=='p' && line[4]=='a' && line[5]=='i' && line[6]=='r' && line[7]==' ') {
        char a[64],b[64];
        if (!htmlk_console_parse_pair(line+8,a,b))
            return (struct htmlk_console_command){HTMLK_CONSOLE_BAD_PATH,0};
        return (struct htmlk_console_command){HTMLK_CONSOLE_RUNPAIR,line+8};
    }
#endif
    if (equal(line, "status")) return (struct htmlk_console_command){HTMLK_CONSOLE_STATUS, 0};
    if (equal(line, "history")) return (struct htmlk_console_command){HTMLK_CONSOLE_HISTORY, 0};
    if (equal(line, "inspect")) return (struct htmlk_console_command){HTMLK_CONSOLE_BAD_ID, 0};
    if (line && line[0]=='i' && line[1]=='n' && line[2]=='s' &&
        line[3]=='p' && line[4]=='e' && line[5]=='c' && line[6]=='t' && line[7]==' ') {
        uint64_t sequence;
        if (!htmlk_console_parse_sequence(line + 8, &sequence))
            return (struct htmlk_console_command){HTMLK_CONSOLE_BAD_ID, 0};
        return (struct htmlk_console_command){HTMLK_CONSOLE_INSPECT, line + 8};
    }
    if (line != 0 && line[0] == 'r' && line[1] == 'u' &&
        line[2] == 'n' && line[3] == ' ') {
        const char *path = &line[4];
        if (!htmlk_romfs_path_valid(path))
            return (struct htmlk_console_command){HTMLK_CONSOLE_BAD_PATH, 0};
        return (struct htmlk_console_command){HTMLK_CONSOLE_RUN, path};
    }
#endif
    return (struct htmlk_console_command){HTMLK_CONSOLE_UNKNOWN, 0};
}

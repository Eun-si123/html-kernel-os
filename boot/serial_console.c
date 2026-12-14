/* M5-B: real guest CPU 16550 UART RX; no host-simulated command delivery. */
#include "serial_command.h"
#include "romfs.h"
#if defined(HTMLK_M5_INTERACTIVE_RUN) || defined(HTMLK_M5_DUAL_CONSOLE)
#include "console_history.h"
#include "user_image.h"
#ifdef HTMLK_M5_DUAL_CONSOLE
#include "user_dual.h"
#else
#include "user_probe.h"
#endif
#endif
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum { UART_BASE = 0x3f8, UART_LSR = UART_BASE + 5,
       UART_DATA_READY = 1, UART_TX_READY = 0x20 };

static uint8_t in_byte(uint16_t port) {
    uint8_t value;
    __asm__ volatile ("inb %1, %0" : "=a"(value) : "Nd"(port));
    return value;
}
static void out_byte(uint16_t port, uint8_t value) {
    __asm__ volatile ("outb %0, %1" : : "a"(value), "Nd"(port));
}

__attribute__((noreturn)) static void serial_fatal(void) {
    const char *message = "M5_CONSOLE_FATAL\n";
    while (*message) out_byte(0xe9, (uint8_t)*message++);
#ifdef HTMLK_QEMU_TEST_EXIT
    out_byte(0xf4, 0x1d); /* expected non-success 59 */
#endif
    for (;;) __asm__ volatile ("cli; hlt");
}

static void send(uint8_t byte) {
    out_byte(0xe9, byte);
    for (unsigned int attempts = 0; attempts < 1000000U; ++attempts) {
        if ((in_byte(UART_LSR) & UART_TX_READY) != 0U) {
            out_byte(UART_BASE, byte);
            return;
        }
    }
    serial_fatal();
}
#if defined(HTMLK_M5_INTERACTIVE_RUN) || defined(HTMLK_M5_DUAL_CONSOLE)
/* Kernel syscall diagnostics route to COM1 as well as debugcon. */
void htmlk_m5_console_byte(uint8_t byte) { send(byte); }
#endif
static void send_text(const char *text) {
    while (*text) send((uint8_t)*text++);
}
#if defined(HTMLK_M5_INTERACTIVE_RUN) && defined(HTMLK_M5_USER_EXIT_STATUS)
static void send_exit_status(uint8_t status) {
    if (status == 0U) { send_text("M5_RUN_DONE\n"); return; }
    send_text("M5_RUN_EXIT_CODE=");
    uint8_t digits[3];
    unsigned length=0U;
    do {
        digits[length++] = (uint8_t)('0'+status%10U);
        status = (uint8_t)(status/10U);
    } while (status != 0U);
    while (length != 0U) send(digits[--length]);
    send((uint8_t)10U);
}
#endif
static void send_uart_echo(uint8_t byte) {
    for (unsigned int attempts = 0; attempts < 1000000U; ++attempts) {
        if ((in_byte(UART_LSR) & UART_TX_READY) != 0U) {
            out_byte(UART_BASE, byte);
            return;
        }
    }
    serial_fatal();
}
static void init_uart(void) {
    if (in_byte(UART_LSR) == 0xffU) serial_fatal();
    out_byte(UART_BASE + 1, 0U);    /* disable UART interrupts */
    out_byte(UART_BASE + 3, 0x80U); /* DLAB */
    out_byte(UART_BASE + 0, 1U);    /* 115200 baud divisor */
    out_byte(UART_BASE + 1, 0U);
    out_byte(UART_BASE + 3, 3U);    /* 8 data, no parity, 1 stop */
    out_byte(UART_BASE + 2, 0xc7U); /* enable FIFO and clear stale RX */
    out_byte(UART_BASE + 4, 3U);    /* DTR / RTS */
}

static void cat(const char *path) {
    size_t offset = 0, got = 0;
    uint8_t chunk[17];
    if (!htmlk_romfs_read(&htmlk_romfs_image, path, 0, chunk,
                          sizeof(chunk), &got)) {
        send_text("M5_ERR_NOT_FOUND\n");
        return;
    }
    send_text("M5_CAT_BEGIN "); send_text(path); send_text("\n");
    for (;;) {
        if (!htmlk_romfs_read(&htmlk_romfs_image, path, offset,
                              chunk, sizeof(chunk), &got)) serial_fatal();
        if (got == 0) break;
        for (size_t i = 0; i < got; ++i) {
            if (chunk[i] != '\n' && (chunk[i] < 32U || chunk[i] > 126U)) {
                send_text("\nM5_ERR_BINARY_UNSUPPORTED\n");
                return;
            }
            send(chunk[i]);
        }
        offset += got;
    }
    send_text("M5_CAT_END\n");
}

#if defined(HTMLK_M5_INTERACTIVE_RUN) || defined(HTMLK_M5_DUAL_CONSOLE)
void htmlk_m5_serial_console(void);
static const struct limine_memmap_response *program_map;
static const struct limine_hhdm_response *program_hhdm;
static struct htmlk_run_history run_history;
static void send_u64(uint64_t value) {
    uint8_t digits[20];
    unsigned length = 0;
    do {
        digits[length++] = (uint8_t)('0' + value % 10U);
        value /= 10U;
    } while (value);
    while (length) send(digits[--length]);
}
static const char *result_name(enum htmlk_run_result result) {
    switch (result) {
    case HTMLK_RUN_OK: return "ok";
    case HTMLK_RUN_NONZERO: return "nonzero";
    case HTMLK_RUN_FAULT: return "fault";
    case HTMLK_RUN_SYSCALL: return "syscall";
    case HTMLK_RUN_TIMEOUT: return "timeout";
    case HTMLK_RUN_CANCELLED: return "cancelled";
    default: serial_fatal();
    }
}
static void show_status(void) {
    send_text("M5_STATUS completed="); send_u64(run_history.total);
#ifdef HTMLK_M5_DUAL_CONSOLE
    const unsigned count=HTMLK_RUN_RESULT_COUNT;
#else
    const unsigned count=HTMLK_RUN_CANCELLED; /* legacy output unchanged */
#endif
    for (unsigned i = 0; i < count; ++i) {
        send(' '); send_text(result_name((enum htmlk_run_result)i)); send('=');
        send_u64(run_history.counts[i]);
    }
    send_text("\n");
}
static void show_history(void) {
    const unsigned count = htmlk_run_history_count(&run_history);
    send_text("M5_HISTORY_BEGIN count="); send_u64(count); send('\n');
    for (unsigned i = 0; i < count; ++i) {
        const struct htmlk_run_record *r = htmlk_run_history_at(&run_history, i);
        send_text("M5_HISTORY id="); send_u64(r->sequence);
        send_text(" result="); send_text(result_name(r->result));
        send_text(" exit=");
        if (r->result == HTMLK_RUN_OK || r->result == HTMLK_RUN_NONZERO)
            send_u64(r->exit_code);
        else send_text("-");
        send_text(" path="); send_text(r->path); send('\n');
    }
    send_text("M5_HISTORY_END\n");
}
static void inspect_run(const char *arg) {
    uint64_t sequence;
    if (!htmlk_console_parse_sequence(arg, &sequence)) serial_fatal();
    const struct htmlk_run_record *r = htmlk_run_history_find(&run_history, sequence);
    if (!r) { send_text("M5_ERR_RUN_NOT_RETAINED\n"); return; }
    send_text("M5_INSPECT id="); send_u64(r->sequence);
    send_text(" result="); send_text(result_name(r->result));
    send_text(" exit=");
    if (r->result == HTMLK_RUN_OK || r->result == HTMLK_RUN_NONZERO)
        send_u64(r->exit_code);
    else send('-');
    send_text(" reports="); send_u64(r->usage.reports);
    send_text(" frames_reclaimed="); send_u64(r->usage.reclaimed_frames);
    send_text(" verified_irq_ticks=");
    if (r->usage.timer_enabled) send_u64(r->usage.irq_ticks);
    else send('-');
    send_text(" path="); send_text(r->path); send('\n');
}
#ifdef HTMLK_M5_DUAL_CONSOLE
static void run_batch(const char *first,const char *second) {
    const char *paths[2]={first,second};
    const unsigned count=second?2U:1U;
    if (run_history.total>UINT64_MAX-HTMLK_DUAL_BATCH_LIMIT) {
        send_text("M5_ERR_RUN_LIMIT\n");return;
    }
    struct htmlk_dual_completion records[HTMLK_DUAL_BATCH_LIMIT];
    unsigned completed=0;
    if (!htmlk_m5_dual_run(program_map,program_hhdm,paths,count,records,&completed)) {
        send_text("M5_ERR_BATCH_REJECTED\n");return;
    }
    if (completed<count || completed>HTMLK_DUAL_BATCH_LIMIT) serial_fatal();
    for(unsigned i=0;i<completed;++i) {
        const struct htmlk_dual_completion *r=&records[i];
        for(unsigned j=0;j<i;++j)
            if (records[j].handle==r->handle) serial_fatal();
        if (!r->handle ||
            !htmlk_run_record_append(&run_history,r->path,r->result,r->exit_code,r->usage))
            serial_fatal();
    }
    send_text("M5_BATCH_DONE\n");
}
static void run_program(const char *path) { run_batch(path,0); }
static void run_pair(const char *arg) {
    char first[64],second[64];
    if (!htmlk_console_parse_pair(arg,first,second)) serial_fatal();
    run_batch(first,second);
}
#else
static void run_program(const char *path) {
    uint8_t image[4096];
    size_t length = 0;
    if (!htmlk_romfs_read(&htmlk_romfs_image, path, 0,
                          image, sizeof(image), &length)) {
        send_text("M5_ERR_NOT_FOUND\n");
        return;
    }
    struct htmlk_hke_program metadata = {0};
    if (!htmlk_hke_validate(image, length, &metadata)) {
        send_text("M5_ERR_BAD_EXEC\n");
        return;
    }
    if (!htmlk_run_can_start(&run_history)) {
        send_text("M5_ERR_RUN_LIMIT\n");
        return;
    }
    send_text("M5_RUN_START "); send_text(path); send_text("\n");
    htmlk_m5_user_run(path, program_map, program_hhdm);
    /* The loader returns only after restoring CR3 and releasing all owned
     * frames. Do not record rejected images or fail-stop kernel faults. */
    enum htmlk_run_result result = HTMLK_RUN_OK;
    uint8_t exit_code = 0;
#ifdef HTMLK_M5_USER_FAULT_RECOVER
#ifdef HTMLK_M5_USER_TIMEOUT
    if (htmlk_m5_user_last_timed_out()) result = HTMLK_RUN_TIMEOUT;
    else
#endif
    if (htmlk_m5_user_last_faulted()) result = HTMLK_RUN_FAULT;
    else if (htmlk_m5_user_last_bad_syscall()) result = HTMLK_RUN_SYSCALL;
#endif
#ifdef HTMLK_M5_USER_EXIT_STATUS
    if (result == HTMLK_RUN_OK) {
        exit_code = htmlk_m5_user_last_exit_status();
        if (exit_code != 0) result = HTMLK_RUN_NONZERO;
    }
#endif
    struct htmlk_user_run_usage usage;
    if (!htmlk_m5_user_last_usage(&usage) ||
        !htmlk_run_record_append(&run_history, path, result, exit_code, usage))
        serial_fatal();
    switch (result) {
    case HTMLK_RUN_TIMEOUT: send_text("M5_ERR_USER_TIMEOUT\n"); break;
    case HTMLK_RUN_FAULT: send_text("M5_ERR_USER_FAULT\n"); break;
    case HTMLK_RUN_SYSCALL: send_text("M5_ERR_USER_SYSCALL\n"); break;
    case HTMLK_RUN_OK:
    case HTMLK_RUN_NONZERO:
#ifdef HTMLK_M5_USER_EXIT_STATUS
        send_exit_status(exit_code);
#else
        send_text("M5_RUN_DONE\n");
#endif
        break;
    default: serial_fatal();
    }
}
#endif
void htmlk_m5_serial_console_run(const struct limine_memmap_response *map,
                                  const struct limine_hhdm_response *hhdm) {
    program_map = map;
    program_hhdm = hhdm;
    htmlk_m5_serial_console();
}
#endif
void htmlk_m5_serial_console(void) {
    if (!htmlk_romfs_validate(&htmlk_romfs_image)) serial_fatal();
    init_uart();
    send_text("M5_CONSOLE_READY\nM5_PROMPT> ");
    struct htmlk_console_line line;
    htmlk_console_line_clear(&line);
    for (;;) {
        const uint8_t status = in_byte(UART_LSR);
        if ((status & UART_DATA_READY) == 0) {
            __asm__ volatile ("pause");
            continue;
        }
        if ((status & 0x1eU) != 0U) {
            (void)in_byte(UART_BASE); /* consume corrupt UART byte */
            line.invalid = true;
            continue;
        }
        uint8_t byte = in_byte(UART_BASE);
        enum htmlk_console_line_event event = htmlk_console_line_feed(&line, byte);
        if (byte == '\n' || byte == '\r') send_uart_echo('\n');
        else if (byte == 8 || byte == 127) {
            send_uart_echo(8); send_uart_echo(' '); send_uart_echo(8);
        } else if (byte >= 32 && byte <= 126 && !line.invalid) send_uart_echo(byte);
        if (event == HTMLK_CONSOLE_WAIT) continue;
        if (event == HTMLK_CONSOLE_INVALID) {
            send_text("M5_ERR_INVALID_LINE\n");
        } else {
            const struct htmlk_console_command command = htmlk_console_parse(line.bytes);
            switch (command.kind) {
                case HTMLK_CONSOLE_HELP:
#if defined(HTMLK_M5_INTERACTIVE_RUN) || defined(HTMLK_M5_DUAL_CONSOLE)
#ifdef HTMLK_M5_DUAL_CONSOLE
                    send_text("M5_HELP help ls cat /path run /path runpair /a /b catalog exit status history inspect ID\n");
#else
                    send_text("M5_HELP help ls cat /path run /path exit status history inspect ID\n");
#endif
#else
                    send_text("M5_HELP help ls cat /path exit\n");
#endif
                    break;
                case HTMLK_CONSOLE_LS:
                    for (size_t i = 0; i < htmlk_romfs_image.count; ++i) {
                        send_text("M5_FILE ");
                        send_text(htmlk_romfs_image.files[i].path);
                        send_text("\n");
                    }
                    break;
                case HTMLK_CONSOLE_CAT: cat(command.path); break;
#if defined(HTMLK_M5_INTERACTIVE_RUN) || defined(HTMLK_M5_DUAL_CONSOLE)
                case HTMLK_CONSOLE_RUN: run_program(command.path); break;
#ifdef HTMLK_M5_DUAL_CONSOLE
                case HTMLK_CONSOLE_RUNPAIR: run_pair(command.path); break;
                case HTMLK_CONSOLE_CATALOG:
                    for (size_t i=0;i<htmlk_romfs_image.count;++i) {
                        send_text("M5_APP_INDEX ");send_u64(i);send(' ');
                        send_text(htmlk_romfs_image.files[i].path);send('\n');
                    }
                    break;
#endif
                case HTMLK_CONSOLE_STATUS: show_status(); break;
                case HTMLK_CONSOLE_HISTORY: show_history(); break;
                case HTMLK_CONSOLE_INSPECT: inspect_run(command.path); break;
                case HTMLK_CONSOLE_BAD_ID: send_text("M5_ERR_INVALID_RUN_ID\n"); break;
#endif
                case HTMLK_CONSOLE_BAD_PATH:
                    send_text("M5_ERR_INVALID_PATH\n"); break;
                case HTMLK_CONSOLE_UNKNOWN:
                    send_text("M5_ERR_UNKNOWN_COMMAND\n"); break;
                case HTMLK_CONSOLE_EXIT:
                    send_text("M5_CONSOLE_EXIT\n"); return;
                default: serial_fatal();
            }
        }
        htmlk_console_line_clear(&line);
        send_text("M5_PROMPT> ");
    }
}

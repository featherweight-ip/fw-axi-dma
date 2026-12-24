/* The calls of a trace of tb_mem.sv (+trace=FILE), done again on the memory object of the C runtime: every call must find the same, give the same
 * data and leave the same bytes. The lines of the reports go to stdout; cmem.py compares them too. */
#include "zsp_mem.h"

static void line(void *arg, const char *text) { (void)arg; puts(text); }

int main(int argc, char **argv) {
    static uint8_t bytes[128];                          /* AW 7 in tb_mem.sv */
    static zsp_mem_t m;
    char     op[16];
    int      who, what, bad = 0;
    unsigned a, b, at, n = 0;
    unsigned long long size, data, strb, with;
    FILE *f = argc > 1 ? fopen(argv[1], "r") : NULL;
    if (!f) return 2;
    zsp_mem_init(&m, bytes, sizeof(bytes));
    m.on_report = line;
    m.stop = 0;
    while (fscanf(f, "%15s %d %x %x %llu %llx %llx %d %llx %x", op, &who, &a, &b, &size, &data, &strb, &what, &with, &at) == 10) {
        unsigned long long v = data;
        int same = 1;
        n++;
        if (!strcmp(op, "poke")) { bytes[a] = (uint8_t)data; continue; }
        if (!strcmp(op, "peek")) same = bytes[a] == data;
        else {
            if (!strcmp(op, "claim")) zsp_mem_claim(&m, who, a, size, (zsp_mem_mode_t)b);
            else if (!strcmp(op, "release")) zsp_mem_release(&m, who, a, size);
            else if (!strcmp(op, "read")) v = zsp_mem_read(&m, who, a, (unsigned)size);
            else if (!strcmp(op, "write")) zsp_mem_write(&m, who, a, data, strb, (unsigned)size);
            else if (!strcmp(op, "copy")) zsp_mem_copy(&m, who, a, b, size);
            else return 2;
            same = v == data && (int)m.r_what == what && m.r_with == with && m.r_at == at;
        }
        if (!same && bad++ < 5)
            fprintf(stderr, "call %u, %s by %d at %x: found %d with %llx at %x, data %llx; Verilator %d with %llx at %x, data %llx\n", n, op, who, a,
                    m.r_what, (unsigned long long)m.r_with, m.r_at, v, what, with, at, data);
    }
    if (!feof(f)) { fprintf(stderr, "call %u: not readable\n", n + 1); return 2; }
    fprintf(stderr, "END %u calls, %d differ\n", n, bad);
    return bad != 0;
}

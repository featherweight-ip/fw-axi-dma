/* The shared memory object (`model/mem_if.sv`) for the C of `gruns.py`: zsp_mem_t, and one of two times.
 * `timed` = 0: a time that only orders things. `now` is the number of calls of `eng_run`. A copy is over one call after it began, and a burst never
 * waits for a port: nothing says how long a copy takes.
 * `timed` = 1: `now` is in clocks. Copies take the ports by the rules of `mem_if` ("Time of a copy" there), with the same numbers. A burst of a detailed RAM
 * takes its port when it is free, and its data comes, or is stored, when all its beats have passed: in this C they move at once, so nothing else would
 * take time. The program must call `sim_mem_next` when nothing can move any more: it goes to the next clock in which something is due. */
#ifndef SIM_MEM_H
#define SIM_MEM_H
#include "zsp_mem.h"

enum { SIM_PORT_AW = 16, SIM_PORTS = 16, SIM_LATENCY = 26, SIM_WORD = 2, SIM_LEAD = 16 };   /* as the parameters of mem_if */
typedef struct {
    zsp_mem_t m; uint64_t now; unsigned word; /* bytes in a word */
    int timed;
    uint64_t next;                              /* the first clock for which a task waits, since the last `sim_mem_next` */
    uint64_t free_[SIM_PORTS][2];               /* [ram][is_write]: first clock in which the port has nothing to do yet */
    uint64_t due[SIM_PORTS][2];                 /* when the burst of a detailed RAM is over, for which it waits; 0: none */
    uint64_t wait[ZSP_MEM_PARTIES];             /* until when the copy of each party waits before its next slice */
} sim_mem_t;

static inline uint64_t sim_mem_max(uint64_t a, uint64_t b) { return a > b ? a : b; }
/* Goes to the next clock in which something is due; 0 if there is none. */
static inline int sim_mem_next(sim_mem_t *o) {
    uint64_t t = o->next;
    for (int i = 0; i < SIM_PORTS; i++) for (int k = 0; k < 2; k++) {
        if (o->due[i][k] <= o->now) o->due[i][k] = 0;
        else if (o->due[i][k] < t) t = o->due[i][k]; }
    o->next = UINT64_MAX;
    if (t == UINT64_MAX) return 0;
    if (t > o->now) o->now = t;
    return 1; }
static inline uint64_t sim_mem_now(sim_mem_t *o) { return o->now; }
static inline void sim_mem_claim(sim_mem_t *o, uint32_t who, uint32_t base, uint64_t size, unsigned mode) {
    zsp_mem_claim(&o->m, (int)who, base, size, mode ? ZSP_MEM_EXCLUSIVE : ZSP_MEM_SHARE); }
static inline void sim_mem_release(sim_mem_t *o, uint32_t who, uint32_t base, uint64_t size) { zsp_mem_release(&o->m, (int)who, base, size); }
static inline void sim_mem_copy(sim_mem_t *o, uint32_t who, uint32_t dst, uint32_t src, uint64_t size) { zsp_mem_copy(&o->m, (int)who, dst, src, size); }
static inline uint64_t sim_mem_read(sim_mem_t *o, uint32_t who, uint32_t addr) { return zsp_mem_read(&o->m, (int)who, addr, o->word); }
static inline void sim_mem_write(sim_mem_t *o, uint32_t who, uint32_t addr, uint64_t data, uint64_t strb) {
    zsp_mem_write(&o->m, (int)who, addr, data, strb, o->word); }
static inline uint64_t sim_mem_turn(sim_mem_t *o, unsigned is_write, uint32_t addr, uint32_t beats) {
    if (!o->timed) return o->now;
    const uint32_t ram = addr >> SIM_PORT_AW;
    uint64_t *f = &o->free_[ram][!!is_write];
    return o->due[ram][!!is_write] = *f = sim_mem_max(o->now, *f) + (uint64_t)beats * SIM_WORD; }
/* Tasks: 0 while they wait. */
static inline int sim_mem_until(sim_mem_t *o, uint64_t *state, uint64_t t) {
    (void)state;
    if (o->now >= t) return 1;
    if (t < o->next) o->next = t;
    return 0; }
/* Bus words of the bytes [done, done + n) of a range at `base` that its first `done` bytes have not touched yet. */
static inline uint64_t sim_mem_words(const sim_mem_t *o, uint32_t base, uint64_t done, uint64_t n) {
    const uint64_t first = done ? (base + done + o->word - 1) / o->word : base / o->word;
    return (base + done + n - 1) / o->word + 1 - first; }
/* `state`: 2 times the bytes that have their time already, plus 1 once it has begun; `*over`: when the last slice is over. A party has one copy here at a time. */
static inline int sim_mem_move(sim_mem_t *o, uint64_t *state, uint32_t who, uint32_t dst, uint32_t src, uint64_t size, uint64_t *over) {
    if (!(*state & 1)) {
        zsp_mem_start(&o->m);
        const int ok_s = zsp_mem_inside(&o->m, (int)who, src, size), ok_d = zsp_mem_inside(&o->m, (int)who, dst, size);
        if (!o->timed || !ok_s || !ok_d) { *over = o->now + (ok_s && ok_d); return 1; }
        *over = o->now; }
    const uint64_t ram = (uint64_t)1 << SIM_PORT_AW, ahead = SIM_LEAD * SIM_WORD;
    for (uint64_t done = *state >> 1;;) {
        if ((*state & 1) && !sim_mem_until(o, state, o->wait[who])) return 0;     /* the slice before `done` is under way */
        if (done >= size) break;
        uint64_t n = 16 * o->word;
        if (size - done < n) n = size - done;
        if (ram - ((src + done) & (ram - 1)) < n) n = ram - ((src + done) & (ram - 1));
        if (ram - ((dst + done) & (ram - 1)) < n) n = ram - ((dst + done) & (ram - 1));
        uint64_t *const rd = &o->free_[(src + done) >> SIM_PORT_AW][0], *const wr = &o->free_[(dst + done) >> SIM_PORT_AW][1];
        const uint64_t reads = sim_mem_words(o, src, done, n), rd_at = sim_mem_max(o->now, *rd);
        const uint64_t wr_at = sim_mem_max(rd_at + SIM_WORD * (reads > SIM_LEAD ? SIM_LEAD : reads), *wr);
        *rd = rd_at + reads * SIM_WORD;
        *wr = wr_at + sim_mem_words(o, dst, done, n) * SIM_WORD;
        *over = sim_mem_max(*rd, *wr);
        done += n;
        o->wait[who] = sim_mem_max(*rd + ahead, *over) - ahead;
        *state = done << 1 | 1; }
    *over += SIM_LATENCY;
    return 1; }

#endif

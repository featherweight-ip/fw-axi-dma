/* The shared memory object (`model/mem_if.sv`) for the C of `gruns.py`: zsp_mem_t, and a time that only orders things.
 * `now` is the number of calls of `eng_run`. A copy is over one call after it began, and a burst never waits for a port:
 * who has a port when is not modelled, so nothing here says how long a copy takes. */
#ifndef SIM_MEM_H
#define SIM_MEM_H
#include "zsp_mem.h"

typedef struct { zsp_mem_t m; uint64_t now; unsigned word; /* bytes in a word */ } sim_mem_t;

static inline uint64_t sim_mem_now(sim_mem_t *o) { return o->now; }
static inline void sim_mem_claim(sim_mem_t *o, uint32_t who, uint32_t base, uint64_t size, unsigned mode) {
    zsp_mem_claim(&o->m, (int)who, base, size, mode ? ZSP_MEM_EXCLUSIVE : ZSP_MEM_SHARE); }
static inline void sim_mem_release(sim_mem_t *o, uint32_t who, uint32_t base, uint64_t size) { zsp_mem_release(&o->m, (int)who, base, size); }
static inline void sim_mem_copy(sim_mem_t *o, uint32_t who, uint32_t dst, uint32_t src, uint64_t size) { zsp_mem_copy(&o->m, (int)who, dst, src, size); }
static inline uint64_t sim_mem_read(sim_mem_t *o, uint32_t who, uint32_t addr) { return zsp_mem_read(&o->m, (int)who, addr, o->word); }
static inline void sim_mem_write(sim_mem_t *o, uint32_t who, uint32_t addr, uint64_t data, uint64_t strb) {
    zsp_mem_write(&o->m, (int)who, addr, data, strb, o->word); }
static inline uint64_t sim_mem_turn(sim_mem_t *o, unsigned is_write, uint32_t addr, uint32_t beats) { (void)is_write; (void)addr; (void)beats; return o->now; }
/* Tasks: 0 while they wait. */
static inline int sim_mem_until(sim_mem_t *o, uint64_t *state, uint64_t t) { (void)state; return o->now >= t; }
static inline int sim_mem_move(sim_mem_t *o, uint64_t *state, uint32_t who, uint32_t dst, uint32_t src, uint64_t size, uint64_t *over) {
    (void)state;
    zsp_mem_start(&o->m);
    const int ok_s = zsp_mem_inside(&o->m, (int)who, src, size), ok_d = zsp_mem_inside(&o->m, (int)who, dst, size);
    *over = o->now + (ok_s && ok_d);
    return 1; }

#endif

// The words of a memory map: a region, and one memory access.
package mmap_pkg;
  typedef enum logic [2:0] {
    OFF,        // an unused entry: covers nothing
    MEM,        // storage: a read returns what was written
    REGS,       // registers: an access may have side effects
    ROUTE,      // goes on through `port`, at the same address if the route does not say otherwise
    ANY         // for an initiator: software decides which addresses in here it uses
  } kind_e;

  // Covers the 2**size bytes from `base`, which is a multiple of 2**size. The order of the regions in a map means nothing.
  typedef struct packed {
    kind_e       kind;
    logic [63:0] base;
    logic [6:0]  size;
    logic [7:0]  port;
  } region_t;

  // `bytes` bytes from `addr` up. `valid` is high for one cycle per access.
  typedef struct packed {
    logic        valid;
    logic        write;
    logic [63:0] addr;
    logic [15:0] bytes;
  } access_t;

  function automatic logic covers(region_t r, logic [63:0] addr);
    return r.kind != OFF && (addr >> r.size) == (r.base >> r.size);
  endfunction

  function automatic logic [63:0] last(access_t a);
    return a.addr + 64'(a.bytes) - 64'd1;
  endfunction

  // Two aligned power-of-two regions overlap only if one contains the other.
  function automatic logic overlap(region_t a, region_t b);
    return a.kind != OFF && b.kind != OFF && (covers(a, b.base) || covers(b, a.base));
  endfunction

  function automatic logic aligned(region_t r);
    return r.kind == OFF || (r.size <= 64 && ((r.base >> r.size) << r.size) == r.base);
  endfunction
endpackage

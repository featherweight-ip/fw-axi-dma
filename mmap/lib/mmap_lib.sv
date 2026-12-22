// The modules a design instances to state its memory map. Only mmap_decode is logic. The others have no outputs: they
// watch, and their assertions say when the design does not do what the map says.

// What every map must satisfy; each map module instances it. A bad map stops elaboration.
module mmap_rules import mmap_pkg::*; #(parameter int N = 1, parameter region_t [N-1:0] MAP = '0) ();
  for (genvar i = 0; i < N; i++) begin : g
    if (!aligned(MAP[i])) $error("mmap: the base of region %0d is not a multiple of its size", i);
    for (genvar j = 0; j < i; j++) begin : o
      if (overlap(MAP[i], MAP[j])) $error("mmap: regions %0d and %0d overlap", j, i);
    end
  end
endmodule

// Active map: it is the decoder.
module mmap_decode import mmap_pkg::*; #(parameter int N = 1, parameter region_t [N-1:0] MAP = '0)
  (input logic [63:0] addr, output logic hit, output logic [7:0] port);
  mmap_rules #(N, MAP) rules ();
  always_comb begin
    hit = 1'b0;
    port = '0;
    for (int i = 0; i < N; i++)
      if (covers(MAP[i], addr)) begin
        hit = 1'b1;
        port |= MAP[i].port;                // at most one region covers an address
      end
  end
endmodule

// Passive map of one interface: every access lies within one region.
module mmap_watch import mmap_pkg::*; #(parameter int N = 1, parameter region_t [N-1:0] MAP = '0)
  (input logic clk, rst, input access_t acc);
  mmap_rules #(N, MAP) rules ();
  logic inside_one;
  always_comb begin
    inside_one = 1'b0;
    for (int i = 0; i < N; i++) inside_one |= covers(MAP[i], acc.addr) && covers(MAP[i], last(acc));
  end
`ifndef SYNTHESIS
  always @(posedge clk) if (!rst && acc.valid)
    a_mapped: assert (inside_one) else $error("mmap %m: access at %h is not in the map", acc.addr);
`endif
endmodule

// The explicit "none": this interface never carries an access.
module mmap_none import mmap_pkg::*; (input logic clk, rst, input access_t acc);
`ifndef SYNTHESIS
  always @(posedge clk) if (!rst)
    a_none: assert (!acc.valid) else $error("mmap %m: access at %h where there should be none", acc.addr);
`endif
endmodule

// Passive route: what comes in at one port of an interconnect leaves through the port the map names, or is answered by the
// interconnect itself if no region covers it. The address it leaves with is the one it came with plus ADD of its region.
// `out` holds only accesses that came from `in`; `answer` is high for one cycle per finished access.
module mmap_route import mmap_pkg::*; #(parameter int N = 1, parameter region_t [N-1:0] MAP = '0, parameter int PORTS = 1,
                                             parameter bit [N-1:0][63:0] ADD = '0)
  (input logic clk, rst, input access_t in, input access_t [PORTS-1:0] out, input logic answer);
  mmap_rules #(N, MAP) rules ();

  // An access may leave through port p with this address.
  function automatic logic goes_to(logic [63:0] addr, int p);
    goes_to = 1'b0;
    for (int i = 0; i < N; i++) goes_to |= covers(MAP[i], addr - ADD[i]) && int'(MAP[i].port) == p;
  endfunction

  logic hit, split;
  int waiting, waiting_n;                   // in the map, not yet seen leaving
  int open, open_n;                         // left, or not in the map; not yet answered
  logic [63:0] add;                         // of the region of `in`
  logic [63:0] sum, sum_n;                  // addresses that should leave minus addresses that left
  always_comb begin
    hit = 1'b0;
    split = 1'b0;
    add = '0;
    for (int i = 0; i < N; i++) begin
      hit |= covers(MAP[i], in.addr);
      add |= covers(MAP[i], in.addr) ? ADD[i] : '0;
      split |= covers(MAP[i], in.addr) != covers(MAP[i], last(in));
    end
    waiting_n = waiting + int'(in.valid && hit);
    open_n = open + int'(in.valid && !hit) - int'(answer);
    sum_n = sum + (in.valid && hit ? in.addr + add : '0);
    for (int p = 0; p < PORTS; p++)
      if (out[p].valid) begin
        waiting_n -= 1;
        open_n += 1;
        sum_n -= out[p].addr;
      end
  end
  always_ff @(posedge clk)
    if (rst) begin
      waiting <= 0;
      open <= 0;
      sum <= '0;
    end else begin
      waiting <= waiting_n < 0 ? 0 : waiting_n;       // after a failure, go on from a legal state
      open <= open_n < 0 ? 0 : open_n;
      sum <= waiting_n <= 0 ? '0 : sum_n;
    end
`ifndef SYNTHESIS
  always @(posedge clk) if (!rst) begin
    a_whole: assert (!(in.valid && split)) else $error("mmap %m: access at %h crosses the edge of a region", in.addr);
    a_came_in: assert (waiting_n >= 0) else $error("mmap %m: an access left that did not come in, or is not in the map");
    a_left: assert (open_n >= 0) else $error("mmap %m: an access in the map was answered without leaving");
    // Not a fault of the map, so only a warning: the initiator went to a hole.
    a_hole: assert (!in.valid || hit) else $warning("mmap %m: access at %h is in no region, so nothing is behind it: a decode error", in.addr);
    a_same: assert (waiting_n != 0 || sum_n == 0) else $error("mmap %m: an access left with another address than the map gives");
  end
  for (genvar p = 0; p < PORTS; p++) begin : out_port
    always @(posedge clk) if (!rst && out[p].valid)
      a_port: assert (goes_to(out[p].addr, p)) else $error("mmap %m: access at %h left here, against the map", out[p].addr);
  end
`endif
endmodule

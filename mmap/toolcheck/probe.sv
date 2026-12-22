// The smallest decoder with a typed map, in the forms a map parameter could take (one FORM_* define at a time).
// The map goes through two levels of hierarchy, and in `top` it is computed from flat vectors, as the crossbar has them.
package probe_pkg;
  typedef enum logic [1:0] {NONE, MEM, REGS} kind_e;
`ifdef FORM_UNPACKED_STRUCT
  typedef struct {
`else
  typedef struct packed {
`endif
    kind_e      kind;
    logic [7:0] base;
    logic [3:0] size;     // log2 of the bytes
    logic [1:0] port;
  } region_t;
endpackage

`ifdef FORM_PACKED_ARRAY
  `define MAP_T(name) probe_pkg::region_t [N-1:0] name
`elsif FORM_PACKED_UP
  `define MAP_T(name) probe_pkg::region_t [0:N-1] name
`elsif FORM_UNSIZED
  `define MAP_T(name) probe_pkg::region_t name []
`else
  `define MAP_T(name) probe_pkg::region_t name [N]
`endif

module probe_map #(parameter int N = 1, parameter `MAP_T(MAP)) (
  input  logic [7:0] addr,
  output logic       hit,
  output logic [1:0] sel
);
  always_comb begin
    hit = 1'b0;
    sel = '0;
    for (int i = 0; i < N; i++)
      if (MAP[i].kind != probe_pkg::NONE && (addr >> MAP[i].size) == (MAP[i].base >> MAP[i].size)) begin
        hit = 1'b1;
        sel = MAP[i].port;
      end
  end
endmodule

module probe_mid #(parameter int N = 1, parameter `MAP_T(MAP)) (
  input logic [7:0] addr, output logic hit, output logic [1:0] sel);
  probe_map #(.N(N), .MAP(MAP)) map (.addr, .hit, .sel);
endmodule

module top (input logic [7:0] addr, output logic hit, hit_c, output logic [1:0] sel, sel_c);
  import probe_pkg::*;
  localparam int N = 3;
  // written out
  localparam `MAP_T(LIT) = '{'{kind: MEM,  base: 8'h00, size: 4'd6, port: 2'd2},
                             '{kind: REGS, base: 8'h40, size: 4'd4, port: 2'd1},
                             '{kind: MEM,  base: 8'h80, size: 4'd7, port: 2'd3}};
  probe_mid #(.N(N), .MAP(LIT)) lit (.addr, .hit, .sel);

`ifndef FORM_UNSIZED
  // computed from flat vectors
  localparam logic [N*8-1:0]  BASE = {8'h80, 8'h40, 8'h00};
  localparam logic [N*32-1:0] BITS = {32'd7, 32'd4, 32'd6};
  typedef `MAP_T(map_t);
  function automatic map_t from_flat();
    for (int i = 0; i < N; i++) begin
      from_flat[i].kind = MEM;
      from_flat[i].base = BASE[i*8 +: 8];
      from_flat[i].size = BITS[i*32 +: 4];
      from_flat[i].port = 2'(i);
    end
  endfunction
  localparam map_t CALC = from_flat();
  probe_mid #(.N(N), .MAP(CALC)) calc (.addr, .hit(hit_c), .sel(sel_c));
`else
  assign {hit_c, sel_c} = '0;
`endif
endmodule

`ifdef WITH_RV_IF
// A G-form module that uses a typed map: does the front end's ModuleMapper take it?
module probe_g #(parameter int N = 1, parameter `MAP_T(MAP)) (input logic clk, rst, rv_if.cons a, rv_if.prod b);
`ifdef INDEXED
  `define B MAP[1].base
`else
  localparam logic [7:0] B1 = MAP[1].base;
  `define B B1
`endif
  always_ff @(posedge clk)
    if (rst) begin end
    else if (a.has && b.room) begin : move
      b.load(a.item ^ `B);
      a.pop();
    end
endmodule
module gtop (input logic clk, rst);
  import probe_pkg::*;
  localparam int N = 2;
  localparam `MAP_T(TWO) = '{'{kind: MEM, base: 8'h11, size: 4'd4, port: 2'd1}, '{kind: MEM, base: 8'h2f, size: 4'd4, port: 2'd1}};
  rv_if #(.T(logic [7:0])) a (clk, rst);
  rv_if #(.T(logic [7:0])) b (clk, rst);
  probe_g #(.N(N), .MAP(TWO)) g (.clk, .rst, .a, .b);
endmodule
`endif

// AXI: how its traffic becomes memory accesses, and the map of the verilog-axi crossbar.

// The two address channels of one AXI interface as accesses. An access is reported once, when it is first offered.
module mmap_axi_view import mmap_pkg::*; #(parameter int ADDR_WIDTH = 32)
  (input logic clk, rst,
   input logic awvalid, awready, input logic [ADDR_WIDTH-1:0] awaddr,
   input logic [7:0] awlen, input logic [2:0] awsize, input logic [1:0] awburst,
   input logic arvalid, arready, input logic [ADDR_WIDTH-1:0] araddr,
   input logic [7:0] arlen, input logic [2:0] arsize, input logic [1:0] arburst,
   output access_t wr, rd);

  function automatic access_t view(logic valid, write, logic [63:0] addr, logic [7:0] len, logic [2:0] size, logic [1:0] burst);
    logic [15:0] beat, all, skip;
    beat = 16'd1 << size;
    all = (16'(len) + 16'd1) << size;
    skip = 16'(addr) & (beat - 16'd1);                // an unaligned start leaves out the first bytes
    case (burst)
      2'b00:   return '{valid, write, addr, beat - skip};                   // FIXED: one place, again and again
      2'b10:   return '{valid, write, addr & ~64'(all - 16'd1), all};       // WRAP: the whole aligned block
      default: return '{valid, write, addr, all - skip};                    // INCR
    endcase
  endfunction

  logic aw_seen, ar_seen;
  always_ff @(posedge clk) begin
    aw_seen <= !rst && awvalid && !awready;
    ar_seen <= !rst && arvalid && !arready;
  end
  assign wr = view(awvalid && !aw_seen, 1'b1, 64'(awaddr), awlen, awsize, awburst);
  assign rd = view(arvalid && !ar_seen, 1'b0, 64'(araddr), arlen, arsize, arburst);
endmodule

// The map of an `axi_crossbar`: instance it beside the crossbar with the same parameters and the same connections.
// The windows are worked out from the parameters, one mmap_route per initiator port and direction.
module mmap_axi_crossbar import mmap_pkg::*; #(
    parameter int S_COUNT = 4, M_COUNT = 4, ADDR_WIDTH = 32, S_ID_WIDTH = 8,
    parameter int M_ID_WIDTH = S_ID_WIDTH + $clog2(S_COUNT),
    parameter int M_REGIONS = 1,
    parameter bit [M_COUNT*M_REGIONS*ADDR_WIDTH-1:0] M_BASE_ADDR = '0,
    parameter bit [M_COUNT*M_REGIONS*32-1:0] M_ADDR_WIDTH = {M_COUNT{{M_REGIONS{32'd24}}}},
    parameter bit [M_COUNT*S_COUNT-1:0] M_CONNECT_READ = '1, M_CONNECT_WRITE = '1,
    parameter bit [M_COUNT-1:0] M_SECURE = '0)
  (input logic clk, rst,
   input logic [S_COUNT-1:0] s_axi_awvalid, s_axi_awready, s_axi_arvalid, s_axi_arready,
   input logic [S_COUNT*ADDR_WIDTH-1:0] s_axi_awaddr, s_axi_araddr,
   input logic [S_COUNT*8-1:0] s_axi_awlen, s_axi_arlen,
   input logic [S_COUNT*3-1:0] s_axi_awsize, s_axi_arsize,
   input logic [S_COUNT*2-1:0] s_axi_awburst, s_axi_arburst,
   input logic [S_COUNT-1:0] s_axi_bvalid, s_axi_bready, s_axi_rvalid, s_axi_rready, s_axi_rlast,
   input logic [M_COUNT-1:0] m_axi_awvalid, m_axi_awready, m_axi_arvalid, m_axi_arready,
   input logic [M_COUNT*M_ID_WIDTH-1:0] m_axi_awid, m_axi_arid,
   input logic [M_COUNT*ADDR_WIDTH-1:0] m_axi_awaddr, m_axi_araddr,
   input logic [M_COUNT*8-1:0] m_axi_awlen, m_axi_arlen,
   input logic [M_COUNT*3-1:0] m_axi_awsize, m_axi_arsize,
   input logic [M_COUNT*2-1:0] m_axi_awburst, m_axi_arburst);

  localparam int N = M_COUNT * M_REGIONS;
  if (M_SECURE != '0) $error("mmap: M_SECURE is not supported: a region cannot say who may use it");

  // Entry i is region i of the crossbar, as initiator s sees it.
  function automatic region_t [N-1:0] windows(int s, bit [M_COUNT*S_COUNT-1:0] connect);
    bit [ADDR_WIDTH-1:0] base, next, mask;
    bit [31:0] width;
    next = '0;
    windows = '0;
    for (int i = 0; i < N; i++) begin
      width = M_ADDR_WIDTH[i*32 +: 32];
      if (width != 0) begin
        mask = {ADDR_WIDTH{1'b1}} >> (ADDR_WIDTH - width);
        next = (next + mask) & ~mask;                 // with no base addresses given, the crossbar packs its windows
        base = M_BASE_ADDR != '0 ? M_BASE_ADDR[i*ADDR_WIDTH +: ADDR_WIDTH] : next;
        next = next + mask + 1'b1;
        if (connect[s + (i / M_REGIONS) * S_COUNT])
          windows[i] = '{ROUTE, 64'(base), 7'(width), 8'(i / M_REGIONS)};
      end
    end
  endfunction

  access_t [S_COUNT-1:0] s_wr, s_rd;
  access_t [M_COUNT-1:0] m_wr, m_rd;
  for (genvar m = 0; m < M_COUNT; m++) begin : m_port
    mmap_axi_view #(ADDR_WIDTH) view (.clk, .rst, .wr(m_wr[m]), .rd(m_rd[m]),
      .awvalid(m_axi_awvalid[m]), .awready(m_axi_awready[m]), .awaddr(m_axi_awaddr[m*ADDR_WIDTH +: ADDR_WIDTH]),
      .awlen(m_axi_awlen[m*8 +: 8]), .awsize(m_axi_awsize[m*3 +: 3]), .awburst(m_axi_awburst[m*2 +: 2]),
      .arvalid(m_axi_arvalid[m]), .arready(m_axi_arready[m]), .araddr(m_axi_araddr[m*ADDR_WIDTH +: ADDR_WIDTH]),
      .arlen(m_axi_arlen[m*8 +: 8]), .arsize(m_axi_arsize[m*3 +: 3]), .arburst(m_axi_arburst[m*2 +: 2]));
  end
  for (genvar s = 0; s < S_COUNT; s++) begin : s_port
    mmap_axi_view #(ADDR_WIDTH) view (.clk, .rst, .wr(s_wr[s]), .rd(s_rd[s]),
      .awvalid(s_axi_awvalid[s]), .awready(s_axi_awready[s]), .awaddr(s_axi_awaddr[s*ADDR_WIDTH +: ADDR_WIDTH]),
      .awlen(s_axi_awlen[s*8 +: 8]), .awsize(s_axi_awsize[s*3 +: 3]), .awburst(s_axi_awburst[s*2 +: 2]),
      .arvalid(s_axi_arvalid[s]), .arready(s_axi_arready[s]), .araddr(s_axi_araddr[s*ADDR_WIDTH +: ADDR_WIDTH]),
      .arlen(s_axi_arlen[s*8 +: 8]), .arsize(s_axi_arsize[s*3 +: 3]), .arburst(s_axi_arburst[s*2 +: 2]));

    // The crossbar puts the number of the initiator port above the ID it passes on.
    access_t [M_COUNT-1:0] mine_wr, mine_rd;
    always_comb begin
      mine_wr = m_wr;
      mine_rd = m_rd;
      for (int m = 0; m < M_COUNT; m++) begin
        mine_wr[m].valid = m_wr[m].valid && int'(m_axi_awid[m*M_ID_WIDTH +: M_ID_WIDTH] >> S_ID_WIDTH) == s;
        mine_rd[m].valid = m_rd[m].valid && int'(m_axi_arid[m*M_ID_WIDTH +: M_ID_WIDTH] >> S_ID_WIDTH) == s;
      end
    end
    mmap_route #(.N(N), .MAP(windows(s, M_CONNECT_WRITE)), .PORTS(M_COUNT)) wr (.clk, .rst, .in(s_wr[s]), .out(mine_wr),
      .answer(s_axi_bvalid[s] && s_axi_bready[s]));
    mmap_route #(.N(N), .MAP(windows(s, M_CONNECT_READ)), .PORTS(M_COUNT)) rd (.clk, .rst, .in(s_rd[s]), .out(mine_rd),
      .answer(s_axi_rvalid[s] && s_axi_rready[s] && s_axi_rlast[s]));
  end
endmodule

// The map of a component with one way in, s_axi, and one way out, m_axi. As it stands: every access is handed on unchanged, as by a register
// slice. For a bridge that translates: only what is in MAP comes in, and region i leaves with ADD[i] added to its addresses.
module mmap_axi_through import mmap_pkg::*; #(
    parameter int ADDR_WIDTH = 32, N = 1,
    parameter region_t [N-1:0] MAP = {N{region_t'{ROUTE, 64'h0, 7'(ADDR_WIDTH), 8'd0}}},
    parameter bit [N-1:0][63:0] ADD = '0)
  (input logic clk, rst,
   input logic s_axi_awvalid, s_axi_awready, s_axi_arvalid, s_axi_arready, m_axi_awvalid, m_axi_awready, m_axi_arvalid, m_axi_arready,
   input logic [ADDR_WIDTH-1:0] s_axi_awaddr, s_axi_araddr, m_axi_awaddr, m_axi_araddr,
   input logic [7:0] s_axi_awlen, s_axi_arlen, m_axi_awlen, m_axi_arlen,
   input logic [2:0] s_axi_awsize, s_axi_arsize, m_axi_awsize, m_axi_arsize,
   input logic [1:0] s_axi_awburst, s_axi_arburst, m_axi_awburst, m_axi_arburst,
   input logic s_axi_bvalid, s_axi_bready, s_axi_rvalid, s_axi_rready, s_axi_rlast);

  for (genvar i = 0; i < N; i++) begin : g
    localparam bit [63:0] FIRST = MAP[i].base + ADD[i], LAST = FIRST + ((64'd1 << MAP[i].size) - 64'd1);
    if (MAP[i].kind != OFF && ((FIRST >> ADDR_WIDTH) != 0 || (LAST >> ADDR_WIDTH) != 0)) $error("mmap: region %0d is moved out of the address space", i);
    if (ADD[i][11:0] != 0) $error("mmap: region %0d is not moved by a multiple of 4 KB, so bursts could cross such a boundary", i);
  end

  access_t s_wr, s_rd, m_wr, m_rd;
  mmap_axi_view #(ADDR_WIDTH) s_view (.clk, .rst, .wr(s_wr), .rd(s_rd),
    .awvalid(s_axi_awvalid), .awready(s_axi_awready), .awaddr(s_axi_awaddr), .awlen(s_axi_awlen), .awsize(s_axi_awsize), .awburst(s_axi_awburst),
    .arvalid(s_axi_arvalid), .arready(s_axi_arready), .araddr(s_axi_araddr), .arlen(s_axi_arlen), .arsize(s_axi_arsize), .arburst(s_axi_arburst));
  mmap_axi_view #(ADDR_WIDTH) m_view (.clk, .rst, .wr(m_wr), .rd(m_rd),
    .awvalid(m_axi_awvalid), .awready(m_axi_awready), .awaddr(m_axi_awaddr), .awlen(m_axi_awlen), .awsize(m_axi_awsize), .awburst(m_axi_awburst),
    .arvalid(m_axi_arvalid), .arready(m_axi_arready), .araddr(m_axi_araddr), .arlen(m_axi_arlen), .arsize(m_axi_arsize), .arburst(m_axi_arburst));
  mmap_route #(.N(N), .MAP(MAP), .ADD(ADD)) wr (.clk, .rst, .in(s_wr), .out(m_wr), .answer(s_axi_bvalid && s_axi_bready));
  mmap_route #(.N(N), .MAP(MAP), .ADD(ADD)) rd (.clk, .rst, .in(s_rd), .out(m_rd), .answer(s_axi_rvalid && s_axi_rready && s_axi_rlast));
endmodule

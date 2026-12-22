// Two 64 KB RAMs behind a crossbar of their own, with the pins of one RAM: a second level, to be put behind a port of another crossbar.
// Its maps are here and say nothing of what is outside. The crossbar passes addresses on whole, so its windows are the initiators' addresses;
// what it gets of them, the crossbar before it decides. With the defaults: 256 KB at BASE hold RAM 0, a hole, half of RAM 1 and a hole.
module cluster import mmap_pkg::*; #(
    parameter bit [31:0] BASE = 32'h0004_0000,
    parameter int M_REGIONS = 2,                              // windows per RAM
    // RAM 0 has a second window, 1 MB up. If the crossbar before this one sends nothing from there, nobody can use it.
    parameter bit [2*M_REGIONS*32-1:0] M_BASE_ADDR = {32'h0, BASE + 32'h2_0000, BASE + 32'h10_0000, BASE},
    parameter bit [2*M_REGIONS*32-1:0] M_ADDR_WIDTH = {32'd0, 32'd15, 32'd16, 32'd16},
    parameter bit [1:0] M_CONNECT_READ = 2'b11,
    parameter bit [1:0] M_CONNECT_WRITE = 2'b01)              // RAM 1 can only be read
  (input logic clk, rst,
   input logic [8:0] s_axi_awid, s_axi_arid, input logic [31:0] s_axi_awaddr, s_axi_araddr, input logic [7:0] s_axi_awlen, s_axi_arlen,
   input logic [2:0] s_axi_awsize, s_axi_arsize, s_axi_awprot, s_axi_arprot, input logic [1:0] s_axi_awburst, s_axi_arburst,
   input logic [3:0] s_axi_awcache, s_axi_arcache, input logic s_axi_awlock, s_axi_arlock, s_axi_awvalid, s_axi_arvalid,
   output logic s_axi_awready, s_axi_arready,
   input logic [31:0] s_axi_wdata, input logic [3:0] s_axi_wstrb, input logic s_axi_wlast, s_axi_wvalid, output logic s_axi_wready,
   output logic [8:0] s_axi_bid, s_axi_rid, output logic [1:0] s_axi_bresp, s_axi_rresp, output logic s_axi_bvalid, s_axi_rvalid, s_axi_rlast,
   output logic [31:0] s_axi_rdata, input logic s_axi_bready, s_axi_rready);

  logic [17:0] m_axi_awid, m_axi_arid, m_axi_bid, m_axi_rid;
  logic [63:0] m_axi_awaddr, m_axi_araddr, m_axi_wdata, m_axi_rdata;
  logic [15:0] m_axi_awlen, m_axi_arlen;
  logic [5:0] m_axi_awsize, m_axi_arsize, m_axi_awprot, m_axi_arprot;
  logic [3:0] m_axi_awburst, m_axi_arburst, m_axi_bresp, m_axi_rresp;
  logic [7:0] m_axi_wstrb, m_axi_awcache, m_axi_arcache;
  logic [1:0] m_axi_awlock, m_axi_arlock, m_axi_awvalid, m_axi_awready, m_axi_arvalid, m_axi_arready;
  logic [1:0] m_axi_wvalid, m_axi_wready, m_axi_wlast, m_axi_bvalid, m_axi_bready, m_axi_rvalid, m_axi_rready, m_axi_rlast;

  axi_crossbar #(.S_COUNT(1), .M_COUNT(2), .S_ID_WIDTH(9), .M_REGIONS(M_REGIONS), .M_BASE_ADDR(M_BASE_ADDR), .M_ADDR_WIDTH(M_ADDR_WIDTH),
      .M_CONNECT_READ(M_CONNECT_READ), .M_CONNECT_WRITE(M_CONNECT_WRITE)) xbar (.*,
    .s_axi_awqos('0), .s_axi_awuser('0), .s_axi_wuser('0),
    .s_axi_arqos('0), .s_axi_aruser('0),
    .s_axi_buser(), .s_axi_ruser(), .m_axi_awqos(), .m_axi_awregion(), .m_axi_awuser(), .m_axi_wuser(),
    .m_axi_arqos(), .m_axi_arregion(), .m_axi_aruser(), .m_axi_buser('0), .m_axi_ruser('0));
  mmap_axi_crossbar #(.S_COUNT(1), .M_COUNT(2), .S_ID_WIDTH(9), .M_REGIONS(M_REGIONS), .M_BASE_ADDR(M_BASE_ADDR), .M_ADDR_WIDTH(M_ADDR_WIDTH),
      .M_CONNECT_READ(M_CONNECT_READ), .M_CONNECT_WRITE(M_CONNECT_WRITE)) xbar_map (.*);

  for (genvar m = 0; m < 2; m++) begin : ram
    axi_ram #(.ADDR_WIDTH(16), .ID_WIDTH(9)) mem (.clk, .rst,
      .s_axi_awid(m_axi_awid[m*9 +: 9]), .s_axi_awaddr(m_axi_awaddr[m*32 +: 16]), .s_axi_awlen(m_axi_awlen[m*8 +: 8]),
      .s_axi_awsize(m_axi_awsize[m*3 +: 3]), .s_axi_awburst(m_axi_awburst[m*2 +: 2]), .s_axi_awlock(m_axi_awlock[m]),
      .s_axi_awcache(m_axi_awcache[m*4 +: 4]), .s_axi_awprot(m_axi_awprot[m*3 +: 3]),
      .s_axi_awvalid(m_axi_awvalid[m]), .s_axi_awready(m_axi_awready[m]),
      .s_axi_wdata(m_axi_wdata[m*32 +: 32]), .s_axi_wstrb(m_axi_wstrb[m*4 +: 4]), .s_axi_wlast(m_axi_wlast[m]),
      .s_axi_wvalid(m_axi_wvalid[m]), .s_axi_wready(m_axi_wready[m]),
      .s_axi_bid(m_axi_bid[m*9 +: 9]), .s_axi_bresp(m_axi_bresp[m*2 +: 2]),
      .s_axi_bvalid(m_axi_bvalid[m]), .s_axi_bready(m_axi_bready[m]),
      .s_axi_arid(m_axi_arid[m*9 +: 9]), .s_axi_araddr(m_axi_araddr[m*32 +: 16]), .s_axi_arlen(m_axi_arlen[m*8 +: 8]),
      .s_axi_arsize(m_axi_arsize[m*3 +: 3]), .s_axi_arburst(m_axi_arburst[m*2 +: 2]), .s_axi_arlock(m_axi_arlock[m]),
      .s_axi_arcache(m_axi_arcache[m*4 +: 4]), .s_axi_arprot(m_axi_arprot[m*3 +: 3]),
      .s_axi_arvalid(m_axi_arvalid[m]), .s_axi_arready(m_axi_arready[m]),
      .s_axi_rid(m_axi_rid[m*9 +: 9]), .s_axi_rdata(m_axi_rdata[m*32 +: 32]), .s_axi_rresp(m_axi_rresp[m*2 +: 2]),
      .s_axi_rlast(m_axi_rlast[m]), .s_axi_rvalid(m_axi_rvalid[m]), .s_axi_rready(m_axi_rready[m]));

    localparam region_t [0:0] MAP = '{'{MEM, 64'h0, 7'd16, 8'd0}};
    access_t wr, rd;
    mmap_axi_view #(16) view (.clk, .rst, .wr, .rd,
      .awvalid(m_axi_awvalid[m]), .awready(m_axi_awready[m]), .awaddr(m_axi_awaddr[m*32 +: 16]),
      .awlen(m_axi_awlen[m*8 +: 8]), .awsize(m_axi_awsize[m*3 +: 3]), .awburst(m_axi_awburst[m*2 +: 2]),
      .arvalid(m_axi_arvalid[m]), .arready(m_axi_arready[m]), .araddr(m_axi_araddr[m*32 +: 16]),
      .arlen(m_axi_arlen[m*8 +: 8]), .arsize(m_axi_arsize[m*3 +: 3]), .arburst(m_axi_arburst[m*2 +: 2]));
    mmap_watch #(1, MAP) wr_map (.clk, .rst, .acc(wr));
    mmap_watch #(1, MAP) rd_map (.clk, .rst, .acc(rd));
  end
endmodule

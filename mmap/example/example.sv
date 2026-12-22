// Two initiator ports, the unmodified verilog-axi crossbar, two 64 KB RAMs. The map modules stand beside what they describe.
module example import mmap_pkg::*; #(
    parameter bit MAPS = 1,                                   // 0: leave the map modules out, to see what they cost
    parameter int M_REGIONS = 1,
    parameter bit [2*M_REGIONS*32-1:0] M_BASE_ADDR = {32'h0004_0000, 32'h0001_0000},
    parameter bit [2*M_REGIONS*32-1:0] M_ADDR_WIDTH = {2*M_REGIONS{32'd16}},
    parameter bit [3:0] M_CONNECT_READ = 4'b1111,
    parameter bit [3:0] M_CONNECT_WRITE = 4'b0111,            // port 1 cannot write to RAM 1
    parameter int RAM_SIZE = 16)
  (input logic clk, rst,
   input  logic [7:0] s_axi_awid, s_axi_arid, input logic [63:0] s_axi_awaddr, s_axi_araddr,
   input  logic [15:0] s_axi_awlen, s_axi_arlen, input logic [5:0] s_axi_awsize, s_axi_arsize,
   input  logic [3:0] s_axi_awburst, s_axi_arburst, input logic [1:0] s_axi_awvalid, s_axi_arvalid,
   output logic [1:0] s_axi_awready, s_axi_arready,
   input  logic [63:0] s_axi_wdata, input logic [7:0] s_axi_wstrb, input logic [1:0] s_axi_wlast, s_axi_wvalid,
   output logic [1:0] s_axi_wready,
   output logic [7:0] s_axi_bid, s_axi_rid, output logic [3:0] s_axi_bresp, s_axi_rresp, output logic [63:0] s_axi_rdata,
   output logic [1:0] s_axi_bvalid, s_axi_rvalid, s_axi_rlast, input logic [1:0] s_axi_bready, s_axi_rready);

  logic [9:0] m_axi_awid, m_axi_arid, m_axi_bid, m_axi_rid;
  logic [63:0] m_axi_awaddr, m_axi_araddr, m_axi_wdata, m_axi_rdata;
  logic [15:0] m_axi_awlen, m_axi_arlen;
  logic [5:0] m_axi_awsize, m_axi_arsize, m_axi_awprot, m_axi_arprot;
  logic [3:0] m_axi_awburst, m_axi_arburst, m_axi_bresp, m_axi_rresp;
  logic [7:0] m_axi_wstrb, m_axi_awcache, m_axi_arcache;
  logic [1:0] m_axi_awlock, m_axi_arlock, m_axi_awvalid, m_axi_awready, m_axi_arvalid, m_axi_arready;
  logic [1:0] m_axi_wvalid, m_axi_wready, m_axi_wlast, m_axi_bvalid, m_axi_bready, m_axi_rvalid, m_axi_rready, m_axi_rlast;

  axi_crossbar #(.S_COUNT(2), .M_COUNT(2), .S_ID_WIDTH(4), .M_REGIONS(M_REGIONS), .M_BASE_ADDR(M_BASE_ADDR),
      .M_ADDR_WIDTH(M_ADDR_WIDTH), .M_CONNECT_READ(M_CONNECT_READ), .M_CONNECT_WRITE(M_CONNECT_WRITE)) xbar (.*,
    .s_axi_awlock('0), .s_axi_awcache('0), .s_axi_awprot('0), .s_axi_awqos('0), .s_axi_awuser('0), .s_axi_wuser('0),
    .s_axi_arlock('0), .s_axi_arcache('0), .s_axi_arprot('0), .s_axi_arqos('0), .s_axi_aruser('0),
    .s_axi_buser(), .s_axi_ruser(), .m_axi_awqos(), .m_axi_awregion(), .m_axi_awuser(), .m_axi_wuser(),
    .m_axi_arqos(), .m_axi_arregion(), .m_axi_aruser(), .m_axi_buser('0), .m_axi_ruser('0));

  if (MAPS) begin : maps
    mmap_axi_crossbar #(.S_COUNT(2), .M_COUNT(2), .S_ID_WIDTH(4), .M_REGIONS(M_REGIONS), .M_BASE_ADDR(M_BASE_ADDR),
      .M_ADDR_WIDTH(M_ADDR_WIDTH), .M_CONNECT_READ(M_CONNECT_READ), .M_CONNECT_WRITE(M_CONNECT_WRITE)) xbar_map (.*);
  end

  for (genvar m = 0; m < 2; m++) begin : ram
    axi_ram #(.ADDR_WIDTH(16), .ID_WIDTH(5)) mem (.clk, .rst,
      .s_axi_awid(m_axi_awid[m*5 +: 5]), .s_axi_awaddr(m_axi_awaddr[m*32 +: 16]), .s_axi_awlen(m_axi_awlen[m*8 +: 8]),
      .s_axi_awsize(m_axi_awsize[m*3 +: 3]), .s_axi_awburst(m_axi_awburst[m*2 +: 2]), .s_axi_awlock(m_axi_awlock[m]),
      .s_axi_awcache(m_axi_awcache[m*4 +: 4]), .s_axi_awprot(m_axi_awprot[m*3 +: 3]),
      .s_axi_awvalid(m_axi_awvalid[m]), .s_axi_awready(m_axi_awready[m]),
      .s_axi_wdata(m_axi_wdata[m*32 +: 32]), .s_axi_wstrb(m_axi_wstrb[m*4 +: 4]), .s_axi_wlast(m_axi_wlast[m]),
      .s_axi_wvalid(m_axi_wvalid[m]), .s_axi_wready(m_axi_wready[m]),
      .s_axi_bid(m_axi_bid[m*5 +: 5]), .s_axi_bresp(m_axi_bresp[m*2 +: 2]),
      .s_axi_bvalid(m_axi_bvalid[m]), .s_axi_bready(m_axi_bready[m]),
      .s_axi_arid(m_axi_arid[m*5 +: 5]), .s_axi_araddr(m_axi_araddr[m*32 +: 16]), .s_axi_arlen(m_axi_arlen[m*8 +: 8]),
      .s_axi_arsize(m_axi_arsize[m*3 +: 3]), .s_axi_arburst(m_axi_arburst[m*2 +: 2]), .s_axi_arlock(m_axi_arlock[m]),
      .s_axi_arcache(m_axi_arcache[m*4 +: 4]), .s_axi_arprot(m_axi_arprot[m*3 +: 3]),
      .s_axi_arvalid(m_axi_arvalid[m]), .s_axi_arready(m_axi_arready[m]),
      .s_axi_rid(m_axi_rid[m*5 +: 5]), .s_axi_rdata(m_axi_rdata[m*32 +: 32]), .s_axi_rresp(m_axi_rresp[m*2 +: 2]),
      .s_axi_rlast(m_axi_rlast[m]), .s_axi_rvalid(m_axi_rvalid[m]), .s_axi_rready(m_axi_rready[m]));

    if (MAPS) begin : maps
      localparam region_t [0:0] MAP = '{'{MEM, 64'h0, 7'(RAM_SIZE), 8'd0}};
      access_t wr, rd;
      mmap_axi_view #(16) view (.clk, .rst, .wr, .rd,
        .awvalid(m_axi_awvalid[m]), .awready(m_axi_awready[m]), .awaddr(m_axi_awaddr[m*32 +: 16]),
        .awlen(m_axi_awlen[m*8 +: 8]), .awsize(m_axi_awsize[m*3 +: 3]), .awburst(m_axi_awburst[m*2 +: 2]),
        .arvalid(m_axi_arvalid[m]), .arready(m_axi_arready[m]), .araddr(m_axi_araddr[m*32 +: 16]),
        .arlen(m_axi_arlen[m*8 +: 8]), .arsize(m_axi_arsize[m*3 +: 3]), .arburst(m_axi_arburst[m*2 +: 2]));
      mmap_watch #(1, MAP) wr_map (.clk, .rst, .acc(wr));
      mmap_watch #(1, MAP) rd_map (.clk, .rst, .acc(rd));
    end
  end
endmodule

// A CPU and the DMA share two 64 KB RAMs through the unmodified verilog-axi crossbar. Memory to memory: what the DMA reads, it writes.
//
// Two different facts are stated for the traffic of each initiator, on the same wires:
//   uses[i]   what it is meant to address. Software decides that, for the CPU and the DMA alike: any of the 32 bit space.
//   xbar_map  what it can address: the windows of the crossbar and which RAM each port is connected to.
module system import mmap_pkg::*; #(
    parameter int M_REGIONS = 1,                              // windows per RAM
    parameter bit [2*M_REGIONS*32-1:0] M_BASE_ADDR = {32'h0004_0000, 32'h0001_0000},
    parameter bit [2*M_REGIONS*32-1:0] M_ADDR_WIDTH = {2*M_REGIONS{32'd16}},
    parameter bit [3:0] M_CONNECT_READ = 4'b1111,
    parameter bit [3:0] M_CONNECT_WRITE = 4'b1101)            // the DMA cannot write to RAM 0
  (input logic clk, rst,
   // descriptors for the DMA
   input  logic [31:0] s_axis_read_desc_addr, s_axis_write_desc_addr, input logic [19:0] s_axis_read_desc_len, s_axis_write_desc_len,
   input  logic [7:0] s_axis_read_desc_tag, s_axis_write_desc_tag, input logic s_axis_read_desc_valid, s_axis_write_desc_valid,
   output logic s_axis_read_desc_ready, s_axis_write_desc_ready,
   output logic m_axis_read_desc_status_valid, m_axis_write_desc_status_valid,
   output logic [3:0] m_axis_read_desc_status_error, m_axis_write_desc_status_error);

  // The initiator side of the crossbar: port 0 is the CPU, port 1 the DMA.
  logic [15:0] s_axi_awid, s_axi_arid, s_axi_bid, s_axi_rid, s_axi_awlen, s_axi_arlen;
  logic [63:0] s_axi_awaddr, s_axi_araddr, s_axi_wdata, s_axi_rdata;
  logic [5:0] s_axi_awsize, s_axi_arsize;
  logic [3:0] s_axi_awburst, s_axi_arburst, s_axi_bresp, s_axi_rresp;
  logic [7:0] s_axi_wstrb;
  logic [1:0] s_axi_awvalid, s_axi_awready, s_axi_arvalid, s_axi_arready, s_axi_wvalid, s_axi_wready, s_axi_wlast;
  logic [1:0] s_axi_bvalid, s_axi_bready, s_axi_rvalid, s_axi_rready, s_axi_rlast;
  // The target side: port m is RAM m.
  logic [17:0] m_axi_awid, m_axi_arid, m_axi_bid, m_axi_rid;
  logic [63:0] m_axi_awaddr, m_axi_araddr, m_axi_wdata, m_axi_rdata;
  logic [15:0] m_axi_awlen, m_axi_arlen;
  logic [5:0] m_axi_awsize, m_axi_arsize, m_axi_awprot, m_axi_arprot;
  logic [3:0] m_axi_awburst, m_axi_arburst, m_axi_bresp, m_axi_rresp;
  logic [7:0] m_axi_wstrb, m_axi_awcache, m_axi_arcache;
  logic [1:0] m_axi_awlock, m_axi_arlock, m_axi_awvalid, m_axi_awready, m_axi_arvalid, m_axi_arready;
  logic [1:0] m_axi_wvalid, m_axi_wready, m_axi_wlast, m_axi_bvalid, m_axi_bready, m_axi_rvalid, m_axi_rready, m_axi_rlast;

  cpu_driver cpu (.clk,
    .m_axi_awid(s_axi_awid[0*8 +: 8]), .m_axi_awaddr(s_axi_awaddr[0*32 +: 32]), .m_axi_awlen(s_axi_awlen[0*8 +: 8]),
    .m_axi_awsize(s_axi_awsize[0*3 +: 3]), .m_axi_awburst(s_axi_awburst[0*2 +: 2]), .m_axi_awvalid(s_axi_awvalid[0]),
    .m_axi_awready(s_axi_awready[0]),
    .m_axi_wdata(s_axi_wdata[0*32 +: 32]), .m_axi_wstrb(s_axi_wstrb[0*4 +: 4]), .m_axi_wlast(s_axi_wlast[0]),
    .m_axi_wvalid(s_axi_wvalid[0]), .m_axi_wready(s_axi_wready[0]),
    .m_axi_bid(s_axi_bid[0*8 +: 8]), .m_axi_bresp(s_axi_bresp[0*2 +: 2]), .m_axi_bvalid(s_axi_bvalid[0]),
    .m_axi_bready(s_axi_bready[0]),
    .m_axi_arid(s_axi_arid[0*8 +: 8]), .m_axi_araddr(s_axi_araddr[0*32 +: 32]), .m_axi_arlen(s_axi_arlen[0*8 +: 8]),
    .m_axi_arsize(s_axi_arsize[0*3 +: 3]), .m_axi_arburst(s_axi_arburst[0*2 +: 2]), .m_axi_arvalid(s_axi_arvalid[0]),
    .m_axi_arready(s_axi_arready[0]),
    .m_axi_rid(s_axi_rid[0*8 +: 8]), .m_axi_rdata(s_axi_rdata[0*32 +: 32]), .m_axi_rresp(s_axi_rresp[0*2 +: 2]),
    .m_axi_rlast(s_axi_rlast[0]), .m_axi_rvalid(s_axi_rvalid[0]), .m_axi_rready(s_axi_rready[0]));

  logic [31:0] copy_tdata;                          // from the DMA's read side to its write side
  logic [3:0] copy_tkeep;
  logic copy_tvalid, copy_tready, copy_tlast, copy_tuser;
  axi_dma #(.AXI_DATA_WIDTH(32), .AXI_ADDR_WIDTH(32), .AXI_ID_WIDTH(8)) dma (.clk, .rst,
    .s_axis_read_desc_addr, .s_axis_read_desc_len, .s_axis_read_desc_tag, .s_axis_read_desc_valid, .s_axis_read_desc_ready,
    .s_axis_read_desc_id('0), .s_axis_read_desc_dest('0), .s_axis_read_desc_user('0),
    .m_axis_read_desc_status_tag(), .m_axis_read_desc_status_error, .m_axis_read_desc_status_valid,
    .s_axis_write_desc_addr, .s_axis_write_desc_len, .s_axis_write_desc_tag, .s_axis_write_desc_valid, .s_axis_write_desc_ready,
    .m_axis_write_desc_status_len(), .m_axis_write_desc_status_tag(), .m_axis_write_desc_status_id(), .m_axis_write_desc_status_dest(),
    .m_axis_write_desc_status_user(), .m_axis_write_desc_status_error, .m_axis_write_desc_status_valid,
    .m_axis_read_data_tdata(copy_tdata), .m_axis_read_data_tkeep(copy_tkeep), .m_axis_read_data_tvalid(copy_tvalid),
    .m_axis_read_data_tready(copy_tready), .m_axis_read_data_tlast(copy_tlast), .m_axis_read_data_tuser(copy_tuser),
    .m_axis_read_data_tid(), .m_axis_read_data_tdest(),
    .s_axis_write_data_tdata(copy_tdata), .s_axis_write_data_tkeep(copy_tkeep), .s_axis_write_data_tvalid(copy_tvalid),
    .s_axis_write_data_tready(copy_tready), .s_axis_write_data_tlast(copy_tlast), .s_axis_write_data_tuser(copy_tuser),
    .s_axis_write_data_tid('0), .s_axis_write_data_tdest('0),
    .read_enable(1'b1), .write_enable(1'b1), .write_abort(1'b0),
    .m_axi_awlock(), .m_axi_awcache(), .m_axi_awprot(), .m_axi_arlock(), .m_axi_arcache(), .m_axi_arprot(),
    .m_axi_awid(s_axi_awid[1*8 +: 8]), .m_axi_awaddr(s_axi_awaddr[1*32 +: 32]), .m_axi_awlen(s_axi_awlen[1*8 +: 8]),
    .m_axi_awsize(s_axi_awsize[1*3 +: 3]), .m_axi_awburst(s_axi_awburst[1*2 +: 2]), .m_axi_awvalid(s_axi_awvalid[1]),
    .m_axi_awready(s_axi_awready[1]),
    .m_axi_wdata(s_axi_wdata[1*32 +: 32]), .m_axi_wstrb(s_axi_wstrb[1*4 +: 4]), .m_axi_wlast(s_axi_wlast[1]),
    .m_axi_wvalid(s_axi_wvalid[1]), .m_axi_wready(s_axi_wready[1]),
    .m_axi_bid(s_axi_bid[1*8 +: 8]), .m_axi_bresp(s_axi_bresp[1*2 +: 2]), .m_axi_bvalid(s_axi_bvalid[1]),
    .m_axi_bready(s_axi_bready[1]),
    .m_axi_arid(s_axi_arid[1*8 +: 8]), .m_axi_araddr(s_axi_araddr[1*32 +: 32]), .m_axi_arlen(s_axi_arlen[1*8 +: 8]),
    .m_axi_arsize(s_axi_arsize[1*3 +: 3]), .m_axi_arburst(s_axi_arburst[1*2 +: 2]), .m_axi_arvalid(s_axi_arvalid[1]),
    .m_axi_arready(s_axi_arready[1]),
    .m_axi_rid(s_axi_rid[1*8 +: 8]), .m_axi_rdata(s_axi_rdata[1*32 +: 32]), .m_axi_rresp(s_axi_rresp[1*2 +: 2]),
    .m_axi_rlast(s_axi_rlast[1]), .m_axi_rvalid(s_axi_rvalid[1]), .m_axi_rready(s_axi_rready[1]));

  for (genvar i = 0; i < 2; i++) begin : uses
    localparam region_t [0:0] MAP = '{'{ANY, 64'h0, 7'd32, 8'd0}};
    access_t wr, rd;
    mmap_axi_view #(32) view (.clk, .rst, .wr, .rd,
      .awvalid(s_axi_awvalid[i]), .awready(s_axi_awready[i]), .awaddr(s_axi_awaddr[i*32 +: 32]),
      .awlen(s_axi_awlen[i*8 +: 8]), .awsize(s_axi_awsize[i*3 +: 3]), .awburst(s_axi_awburst[i*2 +: 2]),
      .arvalid(s_axi_arvalid[i]), .arready(s_axi_arready[i]), .araddr(s_axi_araddr[i*32 +: 32]),
      .arlen(s_axi_arlen[i*8 +: 8]), .arsize(s_axi_arsize[i*3 +: 3]), .arburst(s_axi_arburst[i*2 +: 2]));
    mmap_watch #(1, MAP) wr_map (.clk, .rst, .acc(wr));
    mmap_watch #(1, MAP) rd_map (.clk, .rst, .acc(rd));
  end

  axi_crossbar #(.S_COUNT(2), .M_COUNT(2), .S_ID_WIDTH(8), .M_REGIONS(M_REGIONS), .M_BASE_ADDR(M_BASE_ADDR), .M_ADDR_WIDTH(M_ADDR_WIDTH),
      .M_CONNECT_READ(M_CONNECT_READ), .M_CONNECT_WRITE(M_CONNECT_WRITE)) xbar (.*,
    .s_axi_awlock('0), .s_axi_awcache('0), .s_axi_awprot('0), .s_axi_awqos('0), .s_axi_awuser('0), .s_axi_wuser('0),
    .s_axi_arlock('0), .s_axi_arcache('0), .s_axi_arprot('0), .s_axi_arqos('0), .s_axi_aruser('0),
    .s_axi_buser(), .s_axi_ruser(), .m_axi_awqos(), .m_axi_awregion(), .m_axi_awuser(), .m_axi_wuser(),
    .m_axi_arqos(), .m_axi_arregion(), .m_axi_aruser(), .m_axi_buser('0), .m_axi_ruser('0));
  mmap_axi_crossbar #(.S_COUNT(2), .M_COUNT(2), .S_ID_WIDTH(8), .M_REGIONS(M_REGIONS), .M_BASE_ADDR(M_BASE_ADDR), .M_ADDR_WIDTH(M_ADDR_WIDTH),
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

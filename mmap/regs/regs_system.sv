// The system of mmap/system/system.sv with software in charge of the DMA: the CPU reaches the DMA's registers through a third port of the
// crossbar and an AXI-Lite adapter, and the DMA answers with an interrupt. The DMA has no path to its own registers.
module regs_system import mmap_pkg::*; #(
    parameter bit [3*32-1:0] M_BASE_ADDR = {32'h4000_0000, 32'h0004_0000, 32'h0001_0000},     // registers, RAM 1, RAM 0
    parameter bit [3*32-1:0] M_ADDR_WIDTH = {32'd12, 32'd16, 32'd16},
    parameter bit [5:0] M_CONNECT_READ = 6'b01_11_11,         // per target: DMA, CPU
    parameter bit [5:0] M_CONNECT_WRITE = 6'b01_11_01)        // nor can the DMA write to RAM 0
  (input logic clk, rst, output logic irq);

  // The initiator side of the crossbar: port 0 is the CPU, port 1 the DMA.
  logic [15:0] s_axi_awid, s_axi_arid, s_axi_bid, s_axi_rid, s_axi_awlen, s_axi_arlen;
  logic [63:0] s_axi_awaddr, s_axi_araddr, s_axi_wdata, s_axi_rdata;
  logic [5:0] s_axi_awsize, s_axi_arsize;
  logic [3:0] s_axi_awburst, s_axi_arburst, s_axi_bresp, s_axi_rresp;
  logic [7:0] s_axi_wstrb;
  logic [1:0] s_axi_awvalid, s_axi_awready, s_axi_arvalid, s_axi_arready, s_axi_wvalid, s_axi_wready, s_axi_wlast;
  logic [1:0] s_axi_bvalid, s_axi_bready, s_axi_rvalid, s_axi_rready, s_axi_rlast;
  // The target side: ports 0 and 1 are the RAMs, port 2 leads to the registers.
  logic [26:0] m_axi_awid, m_axi_arid, m_axi_bid, m_axi_rid;
  logic [95:0] m_axi_awaddr, m_axi_araddr, m_axi_wdata, m_axi_rdata;
  logic [23:0] m_axi_awlen, m_axi_arlen;
  logic [8:0] m_axi_awsize, m_axi_arsize, m_axi_awprot, m_axi_arprot;
  logic [5:0] m_axi_awburst, m_axi_arburst, m_axi_bresp, m_axi_rresp;
  logic [11:0] m_axi_wstrb, m_axi_awcache, m_axi_arcache;
  logic [2:0] m_axi_awlock, m_axi_arlock, m_axi_awvalid, m_axi_awready, m_axi_arvalid, m_axi_arready;
  logic [2:0] m_axi_wvalid, m_axi_wready, m_axi_wlast, m_axi_bvalid, m_axi_bready, m_axi_rvalid, m_axi_rready, m_axi_rlast;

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

  // Between the registers and the DMA.
  logic [31:0] rd_desc_addr, wr_desc_addr;
  logic [19:0] rd_desc_len, wr_desc_len;
  logic rd_desc_valid, wr_desc_valid, rd_desc_ready, wr_desc_ready, rd_sts_valid, wr_sts_valid;
  logic [3:0] rd_sts_error, wr_sts_error;
  logic [31:0] copy_tdata;                          // from the DMA's read side to its write side
  logic [3:0] copy_tkeep;
  logic copy_tvalid, copy_tready, copy_tlast, copy_tuser;
  axi_dma #(.AXI_DATA_WIDTH(32), .AXI_ADDR_WIDTH(32), .AXI_ID_WIDTH(8)) dma (.clk, .rst,
    .s_axis_read_desc_addr(rd_desc_addr), .s_axis_read_desc_len(rd_desc_len), .s_axis_read_desc_tag('0),
    .s_axis_read_desc_valid(rd_desc_valid), .s_axis_read_desc_ready(rd_desc_ready),
    .s_axis_read_desc_id('0), .s_axis_read_desc_dest('0), .s_axis_read_desc_user('0),
    .m_axis_read_desc_status_tag(), .m_axis_read_desc_status_error(rd_sts_error), .m_axis_read_desc_status_valid(rd_sts_valid),
    .s_axis_write_desc_addr(wr_desc_addr), .s_axis_write_desc_len(wr_desc_len), .s_axis_write_desc_tag('0),
    .s_axis_write_desc_valid(wr_desc_valid), .s_axis_write_desc_ready(wr_desc_ready),
    .m_axis_write_desc_status_len(), .m_axis_write_desc_status_tag(), .m_axis_write_desc_status_id(), .m_axis_write_desc_status_dest(),
    .m_axis_write_desc_status_user(), .m_axis_write_desc_status_error(wr_sts_error), .m_axis_write_desc_status_valid(wr_sts_valid),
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

  axi_crossbar #(.S_COUNT(2), .M_COUNT(3), .S_ID_WIDTH(8), .M_BASE_ADDR(M_BASE_ADDR), .M_ADDR_WIDTH(M_ADDR_WIDTH),
      .M_CONNECT_READ(M_CONNECT_READ), .M_CONNECT_WRITE(M_CONNECT_WRITE)) xbar (.*,
    .s_axi_awlock('0), .s_axi_awcache('0), .s_axi_awprot('0), .s_axi_awqos('0), .s_axi_awuser('0), .s_axi_wuser('0),
    .s_axi_arlock('0), .s_axi_arcache('0), .s_axi_arprot('0), .s_axi_arqos('0), .s_axi_aruser('0),
    .s_axi_buser(), .s_axi_ruser(), .m_axi_awqos(), .m_axi_awregion(), .m_axi_awuser(), .m_axi_wuser(),
    .m_axi_arqos(), .m_axi_arregion(), .m_axi_aruser(), .m_axi_buser('0), .m_axi_ruser('0));
  mmap_axi_crossbar #(.S_COUNT(2), .M_COUNT(3), .S_ID_WIDTH(8), .M_BASE_ADDR(M_BASE_ADDR), .M_ADDR_WIDTH(M_ADDR_WIDTH),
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

  // Port 2: a 4 KB window. The adapter turns AXI into AXI-Lite and passes the address on.
  logic [11:0] axil_awaddr, axil_araddr;
  logic [31:0] axil_wdata, axil_rdata;
  logic [3:0] axil_wstrb;
  logic [1:0] axil_bresp, axil_rresp;
  logic axil_awvalid, axil_awready, axil_wvalid, axil_wready, axil_bvalid, axil_bready;
  logic axil_arvalid, axil_arready, axil_rvalid, axil_rready;
  axi_axil_adapter #(.ADDR_WIDTH(12), .AXI_ID_WIDTH(9)) adapter (.clk, .rst,
    .s_axi_awid(m_axi_awid[2*9 +: 9]), .s_axi_awaddr(m_axi_awaddr[2*32 +: 12]), .s_axi_awlen(m_axi_awlen[2*8 +: 8]),
    .s_axi_awsize(m_axi_awsize[2*3 +: 3]), .s_axi_awburst(m_axi_awburst[2*2 +: 2]), .s_axi_awlock(m_axi_awlock[2]),
    .s_axi_awcache(m_axi_awcache[2*4 +: 4]), .s_axi_awprot(m_axi_awprot[2*3 +: 3]),
    .s_axi_awvalid(m_axi_awvalid[2]), .s_axi_awready(m_axi_awready[2]),
    .s_axi_wdata(m_axi_wdata[2*32 +: 32]), .s_axi_wstrb(m_axi_wstrb[2*4 +: 4]), .s_axi_wlast(m_axi_wlast[2]),
    .s_axi_wvalid(m_axi_wvalid[2]), .s_axi_wready(m_axi_wready[2]),
    .s_axi_bid(m_axi_bid[2*9 +: 9]), .s_axi_bresp(m_axi_bresp[2*2 +: 2]),
    .s_axi_bvalid(m_axi_bvalid[2]), .s_axi_bready(m_axi_bready[2]),
    .s_axi_arid(m_axi_arid[2*9 +: 9]), .s_axi_araddr(m_axi_araddr[2*32 +: 12]), .s_axi_arlen(m_axi_arlen[2*8 +: 8]),
    .s_axi_arsize(m_axi_arsize[2*3 +: 3]), .s_axi_arburst(m_axi_arburst[2*2 +: 2]), .s_axi_arlock(m_axi_arlock[2]),
    .s_axi_arcache(m_axi_arcache[2*4 +: 4]), .s_axi_arprot(m_axi_arprot[2*3 +: 3]),
    .s_axi_arvalid(m_axi_arvalid[2]), .s_axi_arready(m_axi_arready[2]),
    .s_axi_rid(m_axi_rid[2*9 +: 9]), .s_axi_rdata(m_axi_rdata[2*32 +: 32]), .s_axi_rresp(m_axi_rresp[2*2 +: 2]),
    .s_axi_rlast(m_axi_rlast[2]), .s_axi_rvalid(m_axi_rvalid[2]), .s_axi_rready(m_axi_rready[2]),
    .m_axil_awaddr(axil_awaddr), .m_axil_awprot(), .m_axil_awvalid(axil_awvalid), .m_axil_awready(axil_awready),
    .m_axil_wdata(axil_wdata), .m_axil_wstrb(axil_wstrb), .m_axil_wvalid(axil_wvalid), .m_axil_wready(axil_wready),
    .m_axil_bresp(axil_bresp), .m_axil_bvalid(axil_bvalid), .m_axil_bready(axil_bready),
    .m_axil_araddr(axil_araddr), .m_axil_arprot(), .m_axil_arvalid(axil_arvalid), .m_axil_arready(axil_arready),
    .m_axil_rdata(axil_rdata), .m_axil_rresp(axil_rresp), .m_axil_rvalid(axil_rvalid), .m_axil_rready(axil_rready));

  // The adapter's map: what comes in goes out, at the same address. It would split a burst into words, and a route is one access in, one
  // access out, so this map also states that software sends only single words here; the route complains about a burst.
  if (1) begin : adapter_map
    localparam region_t [0:0] MAP = '{'{ROUTE, 64'h0, 7'd12, 8'd0}};
    access_t in_wr, in_rd, out_wr, out_rd;
    mmap_axi_view #(12) in_view (.clk, .rst, .wr(in_wr), .rd(in_rd),
      .awvalid(m_axi_awvalid[2]), .awready(m_axi_awready[2]), .awaddr(m_axi_awaddr[2*32 +: 12]),
      .awlen(m_axi_awlen[2*8 +: 8]), .awsize(m_axi_awsize[2*3 +: 3]), .awburst(m_axi_awburst[2*2 +: 2]),
      .arvalid(m_axi_arvalid[2]), .arready(m_axi_arready[2]), .araddr(m_axi_araddr[2*32 +: 12]),
      .arlen(m_axi_arlen[2*8 +: 8]), .arsize(m_axi_arsize[2*3 +: 3]), .arburst(m_axi_arburst[2*2 +: 2]));
    mmap_axi_view #(12) out_view (.clk, .rst, .wr(out_wr), .rd(out_rd),              // AXI-Lite: always one word
      .awvalid(axil_awvalid), .awready(axil_awready), .awaddr(axil_awaddr), .awlen(8'd0), .awsize(3'd2), .awburst(2'd1),
      .arvalid(axil_arvalid), .arready(axil_arready), .araddr(axil_araddr), .arlen(8'd0), .arsize(3'd2), .arburst(2'd1));
    mmap_route #(1, MAP) wr (.clk, .rst, .in(in_wr), .out(out_wr), .answer(m_axi_bvalid[2] && m_axi_bready[2]));
    mmap_route #(1, MAP) rd (.clk, .rst, .in(in_rd), .out(out_rd), .answer(m_axi_rvalid[2] && m_axi_rready[2] && m_axi_rlast[2]));
  end

  // Its map is inside: the decoder.
  dma_regs regs (.clk, .rst,
    .s_axil_awaddr(axil_awaddr), .s_axil_awvalid(axil_awvalid), .s_axil_awready(axil_awready),
    .s_axil_wdata(axil_wdata), .s_axil_wstrb(axil_wstrb), .s_axil_wvalid(axil_wvalid), .s_axil_wready(axil_wready),
    .s_axil_bresp(axil_bresp), .s_axil_bvalid(axil_bvalid), .s_axil_bready(axil_bready),
    .s_axil_araddr(axil_araddr), .s_axil_arvalid(axil_arvalid), .s_axil_arready(axil_arready),
    .s_axil_rdata(axil_rdata), .s_axil_rresp(axil_rresp), .s_axil_rvalid(axil_rvalid), .s_axil_rready(axil_rready),
    .rd_desc_addr, .wr_desc_addr, .rd_desc_len, .wr_desc_len, .rd_desc_valid, .wr_desc_valid, .rd_desc_ready, .wr_desc_ready,
    .rd_sts_error, .wr_sts_error, .rd_sts_valid, .wr_sts_valid, .irq);
endmodule

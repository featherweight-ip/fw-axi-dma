// verilog-axi's register slice together with its map. The map is stated once, here, and comes along wherever the slice is used.
module axi_slice #(parameter int ADDR_WIDTH = 32, ID_WIDTH = 8)
  (input logic clk, rst,
   input  logic [ID_WIDTH-1:0] s_axi_awid, s_axi_arid, output logic [ID_WIDTH-1:0] m_axi_awid, m_axi_arid,
   input  logic [ADDR_WIDTH-1:0] s_axi_awaddr, s_axi_araddr, output logic [ADDR_WIDTH-1:0] m_axi_awaddr, m_axi_araddr,
   input  logic [7:0] s_axi_awlen, s_axi_arlen, output logic [7:0] m_axi_awlen, m_axi_arlen,
   input  logic [2:0] s_axi_awsize, s_axi_arsize, output logic [2:0] m_axi_awsize, m_axi_arsize,
   input  logic [1:0] s_axi_awburst, s_axi_arburst, output logic [1:0] m_axi_awburst, m_axi_arburst,
   input  logic s_axi_awvalid, s_axi_arvalid, output logic s_axi_awready, s_axi_arready,
   output logic m_axi_awvalid, m_axi_arvalid, input logic m_axi_awready, m_axi_arready,
   input  logic [31:0] s_axi_wdata, input logic [3:0] s_axi_wstrb, input logic s_axi_wlast, s_axi_wvalid, output logic s_axi_wready,
   output logic [31:0] m_axi_wdata, output logic [3:0] m_axi_wstrb, output logic m_axi_wlast, m_axi_wvalid, input logic m_axi_wready,
   output logic [ID_WIDTH-1:0] s_axi_bid, output logic [1:0] s_axi_bresp, output logic s_axi_bvalid, input logic s_axi_bready,
   input  logic [ID_WIDTH-1:0] m_axi_bid, input logic [1:0] m_axi_bresp, input logic m_axi_bvalid, output logic m_axi_bready,
   output logic [ID_WIDTH-1:0] s_axi_rid, output logic [31:0] s_axi_rdata, output logic [1:0] s_axi_rresp,
   output logic s_axi_rlast, s_axi_rvalid, input logic s_axi_rready,
   input  logic [ID_WIDTH-1:0] m_axi_rid, input logic [31:0] m_axi_rdata, input logic [1:0] m_axi_rresp,
   input  logic m_axi_rlast, m_axi_rvalid, output logic m_axi_rready);

  axi_register #(.ADDR_WIDTH(ADDR_WIDTH), .ID_WIDTH(ID_WIDTH)) register (.*,
    .s_axi_awlock('0), .s_axi_awcache('0), .s_axi_awprot('0), .s_axi_awqos('0), .s_axi_awregion('0), .s_axi_awuser('0), .s_axi_wuser('0),
    .s_axi_arlock('0), .s_axi_arcache('0), .s_axi_arprot('0), .s_axi_arqos('0), .s_axi_arregion('0), .s_axi_aruser('0),
    .s_axi_buser(), .s_axi_ruser(), .m_axi_buser('0), .m_axi_ruser('0),
    .m_axi_awlock(), .m_axi_awcache(), .m_axi_awprot(), .m_axi_awqos(), .m_axi_awregion(), .m_axi_awuser(), .m_axi_wuser(),
    .m_axi_arlock(), .m_axi_arcache(), .m_axi_arprot(), .m_axi_arqos(), .m_axi_arregion(), .m_axi_aruser());
  mmap_axi_through #(ADDR_WIDTH) through (.*);
endmodule

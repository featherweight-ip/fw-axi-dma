// A bridge that moves addresses: an access in region i of MAP goes on with ADD[i] added to its address, everything else is passed on as it is.
// No registers. It must only get accesses that are in MAP; any other goes on unmoved, and the map in here reports it.
module axi_translate import mmap_pkg::*; #(
    parameter int ID_WIDTH = 8, N = 1,
    parameter region_t [N-1:0] MAP = '0,
    parameter bit [N-1:0][63:0] ADD = '0)
  (input logic clk, rst,                                      // for the map only
   input  logic [ID_WIDTH-1:0] s_axi_awid, s_axi_arid, output logic [ID_WIDTH-1:0] m_axi_awid, m_axi_arid,
   input  logic [31:0] s_axi_awaddr, s_axi_araddr, output logic [31:0] m_axi_awaddr, m_axi_araddr,
   input  logic [7:0] s_axi_awlen, s_axi_arlen, output logic [7:0] m_axi_awlen, m_axi_arlen,
   input  logic [2:0] s_axi_awsize, s_axi_arsize, s_axi_awprot, s_axi_arprot, output logic [2:0] m_axi_awsize, m_axi_arsize, m_axi_awprot, m_axi_arprot,
   input  logic [1:0] s_axi_awburst, s_axi_arburst, output logic [1:0] m_axi_awburst, m_axi_arburst,
   input  logic [3:0] s_axi_awcache, s_axi_arcache, output logic [3:0] m_axi_awcache, m_axi_arcache,
   input  logic s_axi_awlock, s_axi_arlock, s_axi_awvalid, s_axi_arvalid, output logic m_axi_awlock, m_axi_arlock, m_axi_awvalid, m_axi_arvalid,
   output logic s_axi_awready, s_axi_arready, input logic m_axi_awready, m_axi_arready,
   input  logic [31:0] s_axi_wdata, input logic [3:0] s_axi_wstrb, input logic s_axi_wlast, s_axi_wvalid, output logic s_axi_wready,
   output logic [31:0] m_axi_wdata, output logic [3:0] m_axi_wstrb, output logic m_axi_wlast, m_axi_wvalid, input logic m_axi_wready,
   output logic [ID_WIDTH-1:0] s_axi_bid, s_axi_rid, output logic [1:0] s_axi_bresp, s_axi_rresp, output logic [31:0] s_axi_rdata,
   output logic s_axi_bvalid, s_axi_rvalid, s_axi_rlast, input logic s_axi_bready, s_axi_rready,
   input  logic [ID_WIDTH-1:0] m_axi_bid, m_axi_rid, input logic [1:0] m_axi_bresp, m_axi_rresp, input logic [31:0] m_axi_rdata,
   input  logic m_axi_bvalid, m_axi_rvalid, m_axi_rlast, output logic m_axi_bready, m_axi_rready);

  function automatic logic [31:0] moved(logic [31:0] addr);
    moved = addr;
    for (int i = 0; i < N; i++)
      if (covers(MAP[i], 64'(addr))) moved = 32'(64'(addr) + ADD[i]);
  endfunction
  assign m_axi_awaddr = moved(s_axi_awaddr);
  assign m_axi_araddr = moved(s_axi_araddr);

  assign {m_axi_awid, m_axi_awlen, m_axi_awsize, m_axi_awprot, m_axi_awburst, m_axi_awcache, m_axi_awlock, m_axi_awvalid, s_axi_awready}
       = {s_axi_awid, s_axi_awlen, s_axi_awsize, s_axi_awprot, s_axi_awburst, s_axi_awcache, s_axi_awlock, s_axi_awvalid, m_axi_awready};
  assign {m_axi_arid, m_axi_arlen, m_axi_arsize, m_axi_arprot, m_axi_arburst, m_axi_arcache, m_axi_arlock, m_axi_arvalid, s_axi_arready}
       = {s_axi_arid, s_axi_arlen, s_axi_arsize, s_axi_arprot, s_axi_arburst, s_axi_arcache, s_axi_arlock, s_axi_arvalid, m_axi_arready};
  assign {m_axi_wdata, m_axi_wstrb, m_axi_wlast, m_axi_wvalid, s_axi_wready} = {s_axi_wdata, s_axi_wstrb, s_axi_wlast, s_axi_wvalid, m_axi_wready};
  assign {s_axi_bid, s_axi_bresp, s_axi_bvalid, m_axi_bready} = {m_axi_bid, m_axi_bresp, m_axi_bvalid, s_axi_bready};
  assign {s_axi_rid, s_axi_rdata, s_axi_rresp, s_axi_rlast, s_axi_rvalid, m_axi_rready}
       = {m_axi_rid, m_axi_rdata, m_axi_rresp, m_axi_rlast, m_axi_rvalid, s_axi_rready};

  mmap_axi_through #(.N(N), .MAP(MAP), .ADD(ADD)) through (.*);
endmodule

// Stands in for a CPU: an AXI initiator whose traffic the testbench decides, by calling `write` and `read`.
module cpu_driver
  (input logic clk,
   output logic [7:0] m_axi_awid, m_axi_arid, output logic [31:0] m_axi_awaddr, m_axi_araddr, output logic [7:0] m_axi_awlen, m_axi_arlen,
   output logic [2:0] m_axi_awsize, m_axi_arsize, output logic [1:0] m_axi_awburst, m_axi_arburst,
   output logic m_axi_awvalid, m_axi_arvalid, input logic m_axi_awready, m_axi_arready,
   output logic [31:0] m_axi_wdata, output logic [3:0] m_axi_wstrb, output logic m_axi_wlast, m_axi_wvalid, input logic m_axi_wready,
   input logic [7:0] m_axi_bid, m_axi_rid, input logic [1:0] m_axi_bresp, m_axi_rresp, input logic [31:0] m_axi_rdata,
   input logic m_axi_bvalid, m_axi_rvalid, m_axi_rlast, output logic m_axi_bready, m_axi_rready);

  logic [31:0] wbuf [256], rbuf [256];              // the words of one burst
  initial {m_axi_awvalid, m_axi_wvalid, m_axi_bready, m_axi_arvalid, m_axi_rready} = '0;

  // `n` words from or to the buffer, as INCR bursts that stay within 4 KB blocks. One write and one read may run at the same time.
  // `resp` is every answer or-ed together.
  function automatic int burst(logic [31:0] addr, int n);
    int room;
    room = (4096 - int'(addr[11:0])) / 4;
    return n < room ? n : room;
  endfunction

  task automatic write(logic [31:0] addr, int n, output logic [1:0] resp);
    int at, len;
    resp = 0;
    for (at = 0; at < n; at += len) begin
      len = burst(addr + 4 * at, n - at);
      m_axi_awid <= 8'h11; m_axi_awaddr <= addr + 4 * at; m_axi_awlen <= 8'(len - 1); m_axi_awsize <= 2; m_axi_awburst <= 1;
      m_axi_awvalid <= 1;
      do @(posedge clk); while (!m_axi_awready);
      m_axi_awvalid <= 0;
      for (int i = 0; i < len; i++) begin
        m_axi_wdata <= wbuf[at + i]; m_axi_wstrb <= '1; m_axi_wlast <= i == len - 1; m_axi_wvalid <= 1;
        do @(posedge clk); while (!m_axi_wready);
      end
      m_axi_wvalid <= 0;
      m_axi_bready <= 1;
      do @(posedge clk); while (!m_axi_bvalid);
      m_axi_bready <= 0;
      resp |= m_axi_bresp;
    end
  endtask

  task automatic read(logic [31:0] addr, int n, output logic [1:0] resp);
    int at, len;
    resp = 0;
    for (at = 0; at < n; at += len) begin
      len = burst(addr + 4 * at, n - at);
      m_axi_arid <= 8'h22; m_axi_araddr <= addr + 4 * at; m_axi_arlen <= 8'(len - 1); m_axi_arsize <= 2; m_axi_arburst <= 1;
      m_axi_arvalid <= 1;
      do @(posedge clk); while (!m_axi_arready);
      m_axi_arvalid <= 0;
      m_axi_rready <= 1;
      for (int i = 0; i < len; i++) begin
        do @(posedge clk); while (!m_axi_rvalid);
        rbuf[at + i] = m_axi_rdata;
        resp |= m_axi_rresp;
      end
      m_axi_rready <= 0;
    end
  endtask
endmodule

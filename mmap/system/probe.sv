// One access at a time, from a list of addresses, and where it really ended up. Every word of every RAM holds its own place, so a read
// tells where the data came from; a write is found by looking for the words that changed. Knows nothing of the maps or the windows, nor
// which RAMs there are: a `ram_spy` is bound into each and says where it is.
//   +probes=FILE, lines: initiator (0 CPU, 1 DMA), 1 for write, address, address of the other end of the DMA's copy
module probe #(
    parameter int M_REGIONS = 1,
    parameter bit [2*M_REGIONS*32-1:0] M_BASE_ADDR = {32'h0004_0000, 32'h0001_0000},
    parameter bit [2*M_REGIONS*32-1:0] M_ADDR_WIDTH = {2*M_REGIONS{32'd16}});
  logic clk = 0, rst = 1;
  always #5 clk = ~clk;
  logic [31:0] s_axis_read_desc_addr, s_axis_write_desc_addr;
  logic [19:0] s_axis_read_desc_len = 4, s_axis_write_desc_len = 4;
  logic [7:0] s_axis_read_desc_tag = 0, s_axis_write_desc_tag = 0;
  logic s_axis_read_desc_valid = 0, s_axis_write_desc_valid = 0, s_axis_read_desc_ready, s_axis_write_desc_ready;
  logic m_axis_read_desc_status_valid, m_axis_write_desc_status_valid;
  logic [3:0] m_axis_read_desc_status_error, m_axis_write_desc_status_error;
  system #(.M_REGIONS(M_REGIONS), .M_BASE_ADDR(M_BASE_ADDR), .M_ADDR_WIDTH(M_ADDR_WIDTH)) dut (.*);

  int rams = 0;                                     // each spy takes a number
  event fill, report;

  // What the initiator is told.
  int who, wr, answers;
  logic [1:0] resp;
  logic [31:0] data;
  always @(posedge clk) if (!rst) begin
    if (wr != 0 ? dut.s_axi_bvalid[who] && dut.s_axi_bready[who] : dut.s_axi_rvalid[who] && dut.s_axi_rready[who]) begin
      answers++;
      resp = wr != 0 ? dut.s_axi_bresp[who*2 +: 2] : dut.s_axi_rresp[who*2 +: 2];
      data = dut.s_axi_rdata[who*32 +: 32];
    end
  end

  // The DMA's own report of each half of the copy: its error code, or -1 if it says nothing in 300 cycles.
  int status [2];
  task automatic dma(logic [31:0] from, to);
    status = '{-1, -1};
    s_axis_read_desc_addr <= from; s_axis_read_desc_valid <= 1;
    s_axis_write_desc_addr <= to; s_axis_write_desc_valid <= 1;
    for (int t = 0; t < 300 && (status[0] < 0 || status[1] < 0); t++) begin
      @(posedge clk);
      if (s_axis_read_desc_ready) s_axis_read_desc_valid <= 0;
      if (s_axis_write_desc_ready) s_axis_write_desc_valid <= 0;
      if (m_axis_read_desc_status_valid) status[0] = int'(m_axis_read_desc_status_error);
      if (m_axis_write_desc_status_valid) status[1] = int'(m_axis_write_desc_status_error);
    end
    s_axis_read_desc_valid <= 0;
    s_axis_write_desc_valid <= 0;
  endtask

  string name;
  int file;
  logic [31:0] addr, other;
  logic [1:0] ignore;
  initial begin
    void'($value$plusargs("probes=%s", name));
    file = $fopen(name, "r");
    while ($fscanf(file, "%d %d %h %h", who, wr, addr, other) == 4) begin
      rst <= 1;                                     // the crossbar does not recover from an access to a hole
      repeat (4) @(posedge clk);
      -> fill;
      answers = 0;
      rst <= 0;
      repeat (4) @(posedge clk);
      dut.cpu.wbuf[0] = 32'hC0DE_0000;
      if (who == 1) dma(wr != 0 ? other : addr, wr != 0 ? addr : other);
      else if (wr != 0) dut.cpu.write(addr, 1, ignore);
      else dut.cpu.read(addr, 1, ignore);
      repeat (4) @(posedge clk);
      -> report;                                    // one line from each RAM, then this one
      #1 $display("PROBE %0d %0d %h answers %0d resp %0d data %h status %0d %0d", who, wr, addr, answers, resp, data, status[0], status[1]);
    end
    $display("DONE");
    $finish;
  end
  initial begin #20ms; $display("TIMEOUT"); $finish; end
endmodule

// In each axi_ram: fills it, counts the accesses that arrive, in the direction of the probe, and tells which words changed.
module ram_spy (input logic clk, rst, wr, rd);
  int id, seen;
  initial begin
    id = probe.rams;
    probe.rams++;
  end
  function automatic logic [31:0] place(int i);
    return 32'hA500_0000 | 32'(id << 16) | 32'(i << 2);
  endfunction
  always @(probe.fill) begin
    for (int i = 0; i < 16384; i++) axi_ram.mem[i] = place(i);
    seen = 0;
  end
  always @(posedge clk) if (!rst) seen += int'(probe.wr != 0 ? wr : rd);
  always @(probe.report) begin
    $write("RAM %0d %m seen %0d changed", id, seen);
    for (int i = 0; i < 16384; i++)
      if (axi_ram.mem[i] != place(i)) $write(" %h=%h", 16'(i << 2), axi_ram.mem[i]);
    $write("\n");
  end
endmodule
bind axi_ram ram_spy spy (.clk, .rst, .wr(s_axi_awvalid && s_axi_awready), .rd(s_axi_arvalid && s_axi_arready));

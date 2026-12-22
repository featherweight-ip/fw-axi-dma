// One access at a time, from a list of addresses, and where it really ended up. Every word of both RAMs holds its own place, so a read
// tells where the data came from; a write is found by looking for the words that changed. Knows nothing of the maps or the windows.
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

  function automatic logic [31:0] place(int ram, int i);
    return 32'hA500_0000 | 32'(ram << 16) | 32'(i << 2);
  endfunction

  // What the initiator is told, and how many accesses each RAM sees, in the direction of the probe.
  int who, wr, answers, seen [2];
  logic [1:0] resp;
  logic [31:0] data;
  always @(posedge clk) if (!rst) begin
    if (wr != 0 ? dut.s_axi_bvalid[who] && dut.s_axi_bready[who] : dut.s_axi_rvalid[who] && dut.s_axi_rready[who]) begin
      answers++;
      resp = wr != 0 ? dut.s_axi_bresp[who*2 +: 2] : dut.s_axi_rresp[who*2 +: 2];
      data = dut.s_axi_rdata[who*32 +: 32];
    end
    for (int m = 0; m < 2; m++)
      seen[m] += int'(wr != 0 ? dut.m_axi_awvalid[m] && dut.m_axi_awready[m] : dut.m_axi_arvalid[m] && dut.m_axi_arready[m]);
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

  task automatic changed(int ram, int i, logic [31:0] now);
    if (now != place(ram, i)) $write(" %0d:%h=%h", ram, 16'(i << 2), now);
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
      for (int i = 0; i < 16384; i++) begin
        dut.ram[0].mem.mem[i] = place(0, i);
        dut.ram[1].mem.mem[i] = place(1, i);
      end
      answers = 0;
      seen = '{0, 0};
      rst <= 0;
      repeat (4) @(posedge clk);
      dut.cpu.wbuf[0] = 32'hC0DE_0000;
      if (who == 1) dma(wr != 0 ? other : addr, wr != 0 ? addr : other);
      else if (wr != 0) dut.cpu.write(addr, 1, ignore);
      else dut.cpu.read(addr, 1, ignore);
      repeat (4) @(posedge clk);
      $write("PROBE %0d %0d %h answers %0d resp %0d data %h seen %0d %0d status %0d %0d changed", who, wr, addr, answers, resp, data,
             seen[0], seen[1], status[0], status[1]);
      for (int i = 0; i < 16384; i++) begin
        changed(0, i, dut.ram[0].mem.mem[i]);
        changed(1, i, dut.ram[1].mem.mem[i]);
      end
      $write("\n");
    end
    $display("DONE");
    $finish;
  end
  initial begin #20ms; $display("TIMEOUT"); $finish; end
endmodule

// The CPU fills RAM 0, the DMA copies to RAM 1, the CPU reads it back; a copy within RAM 1 too. Prints one line per copy, and at the
// end how many accesses each interface saw: a map that is silent because nothing happened proves nothing.
module tb;
  import mmap_pkg::*;
  logic clk = 0, rst = 1;
  always #5 clk = ~clk;
  logic [31:0] s_axis_read_desc_addr, s_axis_write_desc_addr;
  logic [19:0] s_axis_read_desc_len, s_axis_write_desc_len;
  logic [7:0] s_axis_read_desc_tag = 0, s_axis_write_desc_tag = 0;
  logic s_axis_read_desc_valid = 0, s_axis_write_desc_valid = 0, s_axis_read_desc_ready, s_axis_write_desc_ready;
  logic m_axis_read_desc_status_valid, m_axis_write_desc_status_valid;
  logic [3:0] m_axis_read_desc_status_error, m_axis_write_desc_status_error;
  system dut (.*);

  localparam logic [31:0] RAM0 = 32'h0001_0000, RAM1 = 32'h0004_0000;
  int bad = 0;

  // The word the CPU writes to an address; differs at every address and in every pass.
  function automatic logic [31:0] word(int pass, logic [31:0] addr);
    return (addr * 32'h9E37_79B1) ^ (32'(pass) << 24) ^ 32'h5A5A_0000;
  endfunction

  task automatic dma(logic [31:0] from, to, int bytes);
    s_axis_read_desc_addr <= from; s_axis_read_desc_len <= 20'(bytes);
    s_axis_write_desc_addr <= to; s_axis_write_desc_len <= 20'(bytes);
    fork
      begin
        s_axis_read_desc_valid <= 1;
        do @(posedge clk); while (!s_axis_read_desc_ready);
        s_axis_read_desc_valid <= 0;
        do @(posedge clk); while (!m_axis_read_desc_status_valid);
        if (m_axis_read_desc_status_error != 0) bad++;
      end
      begin
        s_axis_write_desc_valid <= 1;
        do @(posedge clk); while (!s_axis_write_desc_ready);
        s_axis_write_desc_valid <= 0;
        do @(posedge clk); while (!m_axis_write_desc_status_valid);
        if (m_axis_write_desc_status_error != 0) bad++;
      end
    join
  endtask

  // `words` up to 256. The CPU writes elsewhere in RAM 0 while the DMA copies. The word after the copy must keep its old value.
  task automatic copy(int pass, logic [31:0] from, to, int words, bit guard);
    logic [1:0] resp;
    int wrong;
    wrong = 0;
    for (int i = 0; i < words; i++) dut.cpu.wbuf[i] = word(pass, from + 4 * i);
    dut.cpu.write(from, words, resp);
    if (resp != 0) wrong++;
    if (guard) begin
      dut.cpu.wbuf[0] = 32'hDEAD_0000 + pass;
      dut.cpu.write(to + 4 * words, 1, resp);
      if (resp != 0) wrong++;
    end
    fork
      dma(from, to, 4 * words);
      begin
        logic [1:0] other;
        dut.cpu.write(RAM0 + 32'h8000, 64, other);
        if (other != 0) wrong++;
      end
    join
    dut.cpu.read(to, words, resp);
    if (resp != 0) wrong++;
    for (int i = 0; i < words; i++) if (dut.cpu.rbuf[i] != word(pass, from + 4 * i)) wrong++;
    if (guard) begin
      dut.cpu.read(to + 4 * words, 1, resp);
      if (resp != 0 || dut.cpu.rbuf[0] != 32'hDEAD_0000 + pass) wrong++;
    end
    $display("COPY %h %h %0d wrong %0d", from, to, words, wrong);
  endtask

  int n [4][2];         // cpu, dma, ram 0, ram 1; writes, reads
  always @(posedge clk) if (!rst) for (int i = 0; i < 2; i++) begin
    n[i][0] += int'(dut.s_axi_awvalid[i] && dut.s_axi_awready[i]);
    n[i][1] += int'(dut.s_axi_arvalid[i] && dut.s_axi_arready[i]);
    n[2 + i][0] += int'(dut.m_axi_awvalid[i] && dut.m_axi_awready[i]);
    n[2 + i][1] += int'(dut.m_axi_arvalid[i] && dut.m_axi_arready[i]);
  end

  initial begin
    repeat (20) @(posedge clk);
    rst <= 0;
    repeat (2) @(posedge clk);
    copy(1, RAM0 + 32'h0100, RAM1 + 32'h0200, 16, 1);
    copy(2, RAM0,            RAM1,            1, 1);            // the first word of both windows
    copy(3, RAM0 + 32'hfc00, RAM1 + 32'hfc00, 256, 0);          // up to the last word of both
    copy(4, RAM0 + 32'h0ff0, RAM1 + 32'h1f04, 100, 1);          // across 4 KB boundaries, source and destination not aligned alike
    copy(5, RAM1 + 32'h3000, RAM1 + 32'h5000, 64, 1);           // within RAM 1
    repeat (20) @(posedge clk);
    foreach (n[i]) $display("COUNT %0d %0d %0d", i, n[i][0], n[i][1]);
    $display("DMAERR %0d", bad);
    $display("DONE");
    $finish;
  end
  initial begin #1ms; $display("TIMEOUT"); $finish; end

  // With +narrow: suppose the DMA's software promised to read from RAM 0 only. The last copy breaks that, though the crossbar allows it.
  logic narrow = 0;
  initial narrow = $test$plusargs("narrow") != 0;
  localparam region_t [0:0] PROMISE = '{'{ANY, 64'h1_0000, 7'd16, 8'd0}};
  mmap_watch #(1, PROMISE) promise (.clk, .rst(rst || !narrow), .acc(dut.uses[1].rd));
endmodule

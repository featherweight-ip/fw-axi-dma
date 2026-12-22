// Software's view of a copy: the CPU fills RAM 0, programs the DMA through its registers, waits for the interrupt, clears it, and reads
// the result in RAM 1. Every wrong step prints BAD. With +burst the CPU also reads two registers in one burst, which the adapter's map forbids.
module tb_system;
  logic clk = 0, rst = 1, irq;
  always #5 clk = ~clk;
  regs_system dut (.*);

  localparam logic [31:0] RAM0 = 32'h0001_0000, RAM1 = 32'h0004_0000, REGS = 32'h4000_0000;
  localparam logic [31:0] SRC = REGS + 'h00, DST = REGS + 'h04, LEN = REGS + 'h08, START = REGS + 'h0c, STATUS = REGS + 'h10, IRQ_EN = REGS + 'h14;

  task automatic expects(string what, logic [31:0] got, want);
    if (got !== want) $display("BAD %s: %h, not %h", what, got, want);
  endtask
  task automatic poke(logic [31:0] addr, data, logic [1:0] want = 0);
    logic [1:0] resp;
    dut.cpu.wbuf[0] = data;
    dut.cpu.write(addr, 1, resp);
    expects($sformatf("answer to a write to %h", addr), 32'(resp), 32'(want));
  endtask
  task automatic peek(logic [31:0] addr, want);
    logic [1:0] resp;
    dut.cpu.read(addr, 1, resp);
    expects($sformatf("answer to a read of %h", addr), 32'(resp), 0);
    expects($sformatf("word at %h", addr), dut.cpu.rbuf[0], want);
  endtask

  // `words` up to 255. The word after the copy must keep its old value.
  task automatic copy(int pass, logic [31:0] from, to, int words);
    logic [1:0] resp;
    for (int i = 0; i < words; i++) dut.cpu.wbuf[i] = (32'(pass) << 24) ^ (32'(i) * 32'h9E37_79B1);
    dut.cpu.write(from, words, resp);
    expects("answer to the fill", 32'(resp), 0);
    poke(to + 4 * words, 32'hDEAD_0000 + pass);
    poke(SRC, from);
    poke(DST, to);
    poke(LEN, 4 * words);
    poke(IRQ_EN, 1);
    expects("irq before the copy", 32'(irq), 0);
    poke(START, 1);
    if (words > 100) begin
      peek(STATUS, 32'h2);                          // busy
      poke(START, 1, 2);                            // refused
    end
    while (!irq) @(posedge clk);
    peek(STATUS, 32'h1);                            // done, no error
    expects("irq until it is cleared", 32'(irq), 1);
    poke(STATUS, 1);
    expects("irq after it is cleared", 32'(irq), 0);
    peek(STATUS, 32'h0);
    dut.cpu.read(to, words + 1, resp);
    expects("answer to the reading back", 32'(resp), 0);
    for (int i = 0; i < words; i++) expects("copied word", dut.cpu.rbuf[i], (32'(pass) << 24) ^ (32'(i) * 32'h9E37_79B1));
    expects("word after the copy", dut.cpu.rbuf[words], 32'hDEAD_0000 + pass);
    $display("COPY %0d", words);
  endtask

  // Accesses to the registers: at the crossbar's port, and at the block. Writes, reads.
  int n [2][2];
  always @(posedge clk) if (!rst) begin
    n[0][0] += int'(dut.m_axi_awvalid[2] && dut.m_axi_awready[2]);
    n[0][1] += int'(dut.m_axi_arvalid[2] && dut.m_axi_arready[2]);
    n[1][0] += int'(dut.axil_awvalid && dut.axil_awready);
    n[1][1] += int'(dut.axil_arvalid && dut.axil_arready);
  end

  initial begin
    repeat (20) @(posedge clk);
    rst <= 0;
    repeat (2) @(posedge clk);
    copy(1, RAM0 + 32'h0100, RAM1 + 32'h0200, 16);
    copy(2, RAM0, RAM1, 1);
    copy(3, RAM0 + 32'h0ff0, RAM1 + 32'h1f04, 200);
    if ($test$plusargs("burst") != 0) begin
      logic [1:0] resp;
      $display("BURST");
      dut.cpu.read(SRC, 2, resp);
    end
    repeat (20) @(posedge clk);
    foreach (n[i]) $display("COUNT %0d %0d", n[i][0], n[i][1]);
    $display("DONE");
    $finish;
  end
  initial begin #1ms; $display("TIMEOUT"); $finish; end
endmodule

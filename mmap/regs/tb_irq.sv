// The clearing write against the end of a second copy, on every edge around it. The first copy has ended and irq is high; the second one was
// started before the clear, which the handler should not do. One line CASE for each: when the second copy ended, counted in cycles from the
// clearing write (both as the core sees them; NEVER if there is no second copy), then the cycles until the answer is taken, and irq when the
// answer is first there, when it is taken, and at the end. One line T for each cycle with the state of the core, for irq.py to follow.
module tb_irq;
  import dma_regs_pkg::*;
  logic clk = 0, rst = 1;
  always #5 clk = ~clk;
  logic [11:0] s_axil_awaddr = 0, s_axil_araddr = 0;
  logic [31:0] s_axil_wdata = 0, s_axil_rdata, rd_desc_addr, wr_desc_addr;
  logic [19:0] rd_desc_len, wr_desc_len;
  logic [3:0] s_axil_wstrb = '1, rd_sts_error = 0, wr_sts_error = 0;
  logic [1:0] s_axil_bresp, s_axil_rresp;
  logic s_axil_awvalid = 0, s_axil_awready, s_axil_wvalid = 0, s_axil_wready, s_axil_bvalid, s_axil_bready = 0;
  logic s_axil_arvalid = 0, s_axil_arready, s_axil_rvalid, s_axil_rready = 1;
  logic rd_desc_valid, wr_desc_valid, rd_desc_ready = 1, wr_desc_ready = 1, rd_sts_valid = 0, wr_sts_valid = 0, irq;
  dma_regs dut (.*);
  localparam int NEVER = 999;

  int cycle = 0, cleared, ended, taken;
  bit seen, irq_first, irq_taken;
  always @(posedge clk) begin
    cycle <= cycle + 1;
    if (dut.aw.has && dut.w.has && dut.b.room && dut.aw.item.sel == STATUS) begin cleared <= cycle; seen <= 0; end
    if (dut.rd_sts.has && dut.wr_sts.has) ended <= cycle;
    if (s_axil_bvalid && !seen) begin seen <= 1; irq_first <= irq; end
    if (s_axil_bvalid && s_axil_bready) begin taken <= cycle; irq_taken <= irq; end
    if (rst) $display("RESET");
    else $display("T %h %h %h %h %h %h %h %h %h  %h %h %h %h  %h %h %h %h  %h %h %h %h  %h %h %h %h  %h %h %h %h  %h %h  %h %h  %h %h  %h %h",
      irq, dut.core.src, dut.core.dst, dut.core.len, dut.core.irq_en, dut.core.done, dut.core.busy, dut.core.rd_err, dut.core.wr_err,
      dut.aw.has, dut.aw.item, dut.aw.xfer, dut.aw.data, dut.w.has, dut.w.item, dut.w.xfer, dut.w.data,
      dut.ar.has, dut.ar.item, dut.ar.xfer, dut.ar.data,
      dut.rd_sts.has, dut.rd_sts.item, dut.rd_sts.xfer, dut.rd_sts.data, dut.wr_sts.has, dut.wr_sts.item, dut.wr_sts.xfer, dut.wr_sts.data,
      dut.b.room, dut.b.xfer, dut.r.room, dut.r.xfer, dut.rd_desc.room, dut.rd_desc.xfer, dut.wr_desc.room, dut.wr_desc.xfer);
  end

  task automatic write(logic [11:0] a, logic [31:0] d, int b_late = 0);
    s_axil_awaddr <= a; s_axil_awvalid <= 1; s_axil_wdata <= d; s_axil_wvalid <= 1;    // both channels are free here
    @(posedge clk);
    s_axil_awvalid <= 0; s_axil_wvalid <= 0;
    repeat (b_late) @(posedge clk);
    s_axil_bready <= 1;
    do @(posedge clk); while (!s_axil_bvalid);
    s_axil_bready <= 0;
    if (s_axil_bresp != OKAY) $display("BAD write of %h refused", a);
  endtask

  task automatic copy_ends(int apart = 0);
    rd_sts_valid <= 1; wr_sts_valid <= apart == 0;
    @(posedge clk);
    rd_sts_valid <= 0; wr_sts_valid <= 0;
    if (apart != 0) begin
      repeat (apart - 1) @(posedge clk);
      wr_sts_valid <= 1;
      @(posedge clk);
      wr_sts_valid <= 0;
    end
  endtask

  task automatic try(int second, int b_late);                // second: cycles from the start of the write to the copy's end, or NEVER
    rst <= 1; repeat (3) @(posedge clk); rst <= 0; @(posedge clk);
    write('h08, 64);
    write('h14, 1);
    write('h0c, 1);
    repeat (3) @(posedge clk);
    copy_ends(2);
    repeat (3) @(posedge clk);
    if (!irq) $display("BAD no irq after the first copy");
    if (second != NEVER) write('h0c, 1);
    repeat (3) @(posedge clk);
    fork
      begin repeat (4) @(posedge clk); write('h10, 1, b_late); end
      if (second != NEVER) begin repeat (second) @(posedge clk); copy_ends(); end
    join
    repeat (5) @(posedge clk);
    $display("CASE %0d %0d %b %b %b", second == NEVER ? NEVER : ended - cleared, taken - cleared, irq_first, irq_taken, irq);
  endtask

  initial begin
    for (int b_late = 0; b_late < 6; b_late += 5) begin
      try(NEVER, b_late);
      for (int second = 0; second < 13; second++) try(second, b_late);
    end
    $display("DONE");
    $finish;
  end
  initial begin #1ms; $display("TIMEOUT"); $finish; end
endmodule

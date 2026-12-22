// The register block alone, with a stand-in for the DMA that ends a copy when told to. Prints ACC for one write and one read of every
// word of the block's address space, and BAD for each thing that is not as the header of dma_regs.sv says.
module tb_block;
  logic clk = 0, rst = 1;
  always #5 clk = ~clk;
  logic [11:0] s_axil_awaddr, s_axil_araddr;
  logic [31:0] s_axil_wdata, s_axil_rdata, rd_desc_addr, wr_desc_addr;
  logic [19:0] rd_desc_len, wr_desc_len;
  logic [3:0] s_axil_wstrb, rd_sts_error = 0, wr_sts_error = 0;
  logic [1:0] s_axil_bresp, s_axil_rresp;
  logic s_axil_awvalid = 0, s_axil_awready, s_axil_wvalid = 0, s_axil_wready, s_axil_bvalid, s_axil_bready = 0;
  logic s_axil_arvalid = 0, s_axil_arready, s_axil_rvalid, s_axil_rready = 0;
  logic rd_desc_valid, wr_desc_valid, rd_desc_ready = 0, wr_desc_ready = 0, rd_sts_valid = 0, wr_sts_valid = 0, irq;
  dma_regs dut (.*);

  localparam logic [11:0] SRC = 'h00, DST = 'h04, LEN = 'h08, START = 'h0c, STATUS = 'h10, IRQ_EN = 'h14;
  logic [1:0] resp;
  logic [31:0] data;

  function automatic void expects(string what, logic [31:0] got, want);
    if (got !== want) $display("BAD %s: %h, not %h", what, got, want);
  endfunction

  // The address waits `aw_late` cycles, the data `w_late`, the answer is taken `b_late` cycles after both.
  task automatic write(logic [11:0] a, logic [31:0] d, logic [3:0] strb = '1, int aw_late = 0, w_late = 0, b_late = 0);
    fork
      begin
        repeat (aw_late) @(posedge clk);
        s_axil_awaddr <= a; s_axil_awvalid <= 1;
        do @(posedge clk); while (!s_axil_awready);
        s_axil_awvalid <= 0; s_axil_awaddr <= 'x;
      end
      begin
        repeat (w_late) @(posedge clk);
        s_axil_wdata <= d; s_axil_wstrb <= strb; s_axil_wvalid <= 1;
        do @(posedge clk); while (!s_axil_wready);
        s_axil_wvalid <= 0; s_axil_wdata <= 'x;
      end
    join
    repeat (b_late) @(posedge clk);
    s_axil_bready <= 1;
    do @(posedge clk); while (!s_axil_bvalid);
    s_axil_bready <= 0;
    resp = s_axil_bresp;
  endtask

  task automatic read(logic [11:0] a);
    s_axil_araddr <= a; s_axil_arvalid <= 1;
    do @(posedge clk); while (!s_axil_arready);
    s_axil_arvalid <= 0; s_axil_araddr <= 'x;
    s_axil_rready <= 1;
    do @(posedge clk); while (!s_axil_rvalid);
    s_axil_rready <= 0;
    resp = s_axil_rresp;
    data = s_axil_rdata;
  endtask

  task automatic holds(string what, logic [11:0] a, logic [31:0] want);
    read(a);
    expects({what, ", answer"}, 32'(resp), 0);
    expects(what, data, want);
  endtask

  task automatic writes(string what, logic [11:0] a, logic [31:0] d, logic [1:0] want, logic [3:0] strb = '1);
    write(a, d, strb);
    expects(what, 32'(resp), 32'(want));
  endtask

  // Takes both descriptors, then ends the copy; the two sides end `apart` cycles after each other.
  task automatic copy_ends(logic [31:0] from, to, logic [19:0] n, logic [3:0] rd_err, wr_err, int apart);
    expects("descriptors offered", {30'b0, rd_desc_valid, wr_desc_valid}, 3);
    expects("descriptor, from", rd_desc_addr, from);
    expects("descriptor, to", wr_desc_addr, to);
    expects("descriptor, length", {rd_desc_len[15:0], wr_desc_len[15:0]}, {n[15:0], n[15:0]});
    rd_desc_ready <= 1; wr_desc_ready <= 1;
    @(posedge clk);
    rd_desc_ready <= 0; wr_desc_ready <= 0;
    @(posedge clk);
    expects("one descriptor per start", {30'b0, rd_desc_valid, wr_desc_valid}, 0);
    rd_sts_valid <= 1; rd_sts_error <= rd_err;
    @(posedge clk);
    rd_sts_valid <= 0;
    repeat (apart) @(posedge clk);
    expects("not done before both sides are", 32'(irq), 0);
    wr_sts_valid <= 1; wr_sts_error <= wr_err;
    @(posedge clk);
    wr_sts_valid <= 0;
    repeat (3) @(posedge clk);
  endtask

  initial begin
    repeat (5) @(posedge clk);
    rst <= 0;
    @(posedge clk);
    // Every word. LEN stays 0 until it is written, START before that is refused, so give LEN a value first.
    writes("LEN", LEN, 32'hfff0_0040, 0);
    for (int i = 0; i < 1024; i++) begin
      write(12'(4 * i), 0);
      $display("ACC w %h %0d", 4 * i, resp);
      if (4 * i == int'(LEN)) writes("LEN", LEN, 64, 0);
      read(12'(4 * i));
      $display("ACC r %h %0d", 4 * i, resp);
    end
    rst <= 1; repeat (3) @(posedge clk); rst <= 0; @(posedge clk);

    if ($test$plusargs("behaviour") != 0) begin
      writes("start without a length", START, 1, 2);
      holds("still idle", STATUS, 0);
      write(SRC, 32'h1234_5678, .w_late(4));                  // address first
      write(DST, 32'h9abc_def0, .aw_late(4), .b_late(5));     // data first, answer taken late
      writes("LEN", LEN, 32'hfff0_0040, 0);
      holds("SRC", SRC, 32'h1234_5678);
      holds("DST", DST, 32'h9abc_def0);
      holds("LEN has 20 bits", LEN, 32'h40);
      writes("part of a word", SRC, 0, 2, 4'b0011);
      writes("a hole", 12'h100, 0, 2);
      holds("SRC unchanged", SRC, 32'h1234_5678);
      writes("enable", IRQ_EN, 1, 0);
      holds("IRQ_EN", IRQ_EN, 1);
      writes("start", START, 0, 0);
      writes("start while busy", START, 0, 2);
      holds("busy", STATUS, 2);
      writes("SRC for the next copy", SRC, 32'h55, 0);        // does not disturb the copy that waits
      copy_ends(32'h1234_5678, 32'h9abc_def0, 20'h40, 5, 7, 10);
      expects("irq after the copy", 32'(irq), 1);
      holds("done, with both errors", STATUS, 32'h751);
      writes("write 0 clears nothing", STATUS, 0, 0);
      expects("irq stays", 32'(irq), 1);
      writes("disable", IRQ_EN, 0, 0);
      expects("no irq when disabled", 32'(irq), 0);
      writes("enable", IRQ_EN, 1, 0);
      expects("irq again", 32'(irq), 1);
      writes("clear", STATUS, 1, 0);
      expects("irq is low once the clearing write is answered", 32'(irq), 0);
      holds("done is cleared, errors stay", STATUS, 32'h750);
      writes("start again", START, 0, 0);
      copy_ends(32'h55, 32'h9abc_def0, 20'h40, 0, 0, 0);
      holds("done, no error", STATUS, 1);
      $display("BEHAVED");
    end
    $display("DONE");
    $finish;
  end
  initial begin #1ms; $display("TIMEOUT"); $finish; end
endmodule

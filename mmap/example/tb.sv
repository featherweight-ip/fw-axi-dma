// Both ports write and read back at the same time, at the edges of every window and outside; one line per access.
module tb;
  logic clk = 0, rst = 1;
  always #5 clk = ~clk;
  logic [1:0][3:0] s_axi_awid, s_axi_arid, s_axi_bid, s_axi_rid, s_axi_wstrb;
  logic [1:0][31:0] s_axi_awaddr, s_axi_araddr, s_axi_wdata, s_axi_rdata;
  logic [1:0][7:0] s_axi_awlen, s_axi_arlen;
  logic [1:0][2:0] s_axi_awsize, s_axi_arsize;
  logic [1:0][1:0] s_axi_awburst, s_axi_arburst, s_axi_bresp, s_axi_rresp;
  logic [1:0] s_axi_awvalid = 0, s_axi_awready, s_axi_arvalid = 0, s_axi_arready, s_axi_wlast, s_axi_wvalid = 0, s_axi_wready;
  logic [1:0] s_axi_bvalid, s_axi_bready = 0, s_axi_rvalid, s_axi_rready = 0, s_axi_rlast;
`ifdef REGIONS2       // no base addresses: the crossbar places the windows, one of them switched off
  example #(.M_REGIONS(2), .M_BASE_ADDR('0), .M_ADDR_WIDTH({32'd12, 32'd16, 32'd0, 32'd13})) dut (.*);
`else
  example dut (.*);
`endif

  localparam int A = 14;
  localparam logic [31:0] ADDR [A] = '{32'h0, 32'hffc, 32'h1ffc, 32'h2000, 32'hfffc, 32'h1_0000, 32'h1_fffc, 32'h2_0000,
    32'h2_0ffc, 32'h2_1000, 32'h3_fffc, 32'h4_0000, 32'h4_fffc, 32'h5_0000};

  task automatic write(int s, logic [31:0] a, logic [7:0] len, logic [1:0] burst);
    s_axi_awid[s] <= 4'(a >> 12); s_axi_awaddr[s] <= a; s_axi_awlen[s] <= len; s_axi_awsize[s] <= 2; s_axi_awburst[s] <= burst;
    s_axi_awvalid[s] <= 1;
    do @(posedge clk); while (!s_axi_awready[s]);
    s_axi_awvalid[s] <= 0;
    for (int i = 0; i <= int'(len); i++) begin
      s_axi_wdata[s] <= a + i; s_axi_wstrb[s] <= '1; s_axi_wlast[s] <= i == int'(len); s_axi_wvalid[s] <= 1;
      do @(posedge clk); while (!s_axi_wready[s]);
    end
    s_axi_wvalid[s] <= 0;
    s_axi_bready[s] <= 1;
    do @(posedge clk); while (!s_axi_bvalid[s]);
    s_axi_bready[s] <= 0;
    $display("ACC %0d w %h %0d", s, a, s_axi_bresp[s]);
  endtask

  task automatic read(int s, logic [31:0] a, logic [7:0] len, logic [1:0] burst);
    s_axi_arid[s] <= 4'(a >> 12); s_axi_araddr[s] <= a; s_axi_arlen[s] <= len; s_axi_arsize[s] <= 2; s_axi_arburst[s] <= burst;
    s_axi_arvalid[s] <= 1;
    do @(posedge clk); while (!s_axi_arready[s]);
    s_axi_arvalid[s] <= 0;
    s_axi_rready[s] <= 1;
    do @(posedge clk); while (!(s_axi_rvalid[s] && s_axi_rlast[s]));
    s_axi_rready[s] <= 0;
    $display("ACC %0d r %h %0d", s, a, s_axi_rresp[s]);
  endtask

  // Single words, from the first word of a window also a burst (INCR), and a block of four words that wraps.
  // Accesses of one port and direction in here all get the same answer.
  task automatic visit(int s, logic [31:0] a);
    write(s, a, 0, 1);
    read(s, a, 0, 1);
    if (a[11:0] == 0) write(s, a, 7, 1);
    read(s, a, 3, 2);
  endtask

  // The crossbar counts a decode error as a finished transaction but not as a started one: from idle, the count goes below
  // zero and the port accepts nothing more. So after each error the test resets; +after_error shows the hang.
  logic error = 0;
  always @(posedge clk) if (|(s_axi_bvalid & s_axi_bready & {&s_axi_bresp[1], &s_axi_bresp[0]})
                            || |(s_axi_rvalid & s_axi_rready & {&s_axi_rresp[1], &s_axi_rresp[0]})) error = 1;
  task automatic reset();
    repeat (20) @(posedge clk);
    rst <= 1;
    repeat (4) @(posedge clk);
    rst <= 0;
    error = 0;
    @(posedge clk);
  endtask

  initial begin
    reset();
    if ($test$plusargs("after_error")) begin
      read(0, 32'h1_0000, 0, 1);
      read(0, 32'h0, 0, 1);
      read(0, 32'h1_0000, 0, 1);
    end else begin
      for (int i = 0; i < A; i++) begin
        fork visit(0, ADDR[i]); visit(1, ADDR[i]); join
        if (error) reset();
      end
      fork begin write(0, 32'h1_0100, 15, 1); write(0, 32'h1_f100, 0, 1); end
        begin read(0, 32'h1_0200, 15, 1); read(0, 32'h1_f100, 0, 1); end
        begin read(1, 32'h1_0200, 15, 1); read(1, 32'h1_0100, 0, 1); end join
      repeat (20) @(posedge clk);
    end
    $display("DONE");
    $finish;
  end
  initial begin #1ms; $display("TIMEOUT"); $finish; end
endmodule

`ifdef WRONG      // maps that differ from the design, each beside the same crossbar: each must be caught
`define XBAR(NAME, BASE, WIDTH, WRITE) bind example mmap_axi_crossbar #(.S_COUNT(2), .M_COUNT(2), .S_ID_WIDTH(4), \
  .M_BASE_ADDR(BASE), .M_ADDR_WIDTH(WIDTH), .M_CONNECT_WRITE(WRITE)) NAME (.*);
`XBAR(right,         64'h0004_0000_0001_0000, {32'd16, 32'd16}, 4'b0111)
`XBAR(wrong_base,    64'h0005_0000_0001_0000, {32'd16, 32'd16}, 4'b0111)
`XBAR(wrong_port,    64'h0001_0000_0004_0000, {32'd16, 32'd16}, 4'b0111)
`XBAR(too_small,     64'h0004_0000_0001_0000, {32'd15, 32'd16}, 4'b0111)
`XBAR(too_big,       64'h0004_0000_0001_0000, {32'd17, 32'd16}, 4'b0111)
`XBAR(wrong_connect, 64'h0004_0000_0001_0000, {32'd16, 32'd16}, 4'b1111)
`XBAR(split,         64'h0004_0000_0001_0000, {32'd16, 32'd4},  4'b0111)
bind example mmap_axi_crossbar #(.S_COUNT(2), .M_COUNT(2), .S_ID_WIDTH(4), .M_BASE_ADDR(64'h0004_0000_0001_0000),
  .M_ADDR_WIDTH({32'd16, 32'd16}), .M_CONNECT_WRITE(4'b0111)) moved (.*, .m_axi_awaddr(m_axi_awaddr ^ 64'h40));
bind example wrong_watch watch (.clk, .rst, .acc(ram[0].maps.rd));

module wrong_watch import mmap_pkg::*; (input logic clk, rst, input access_t acc);
  localparam region_t [0:0] SMALL = '{'{MEM, 64'h0, 7'd12, 8'd0}};
  mmap_watch #(1, SMALL) small_ram (.*);
  mmap_none none (.*);
endmodule
`endif

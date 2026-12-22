// The registers through which software drives the DMA, behind an AXI-Lite port. The map is the decoder.
//
//   0x00 SRC, 0x04 DST, 0x08 LEN   read and write; LEN is in bytes, 20 bits
//   0x0c START                     write only: any value starts a copy; refused while one runs, or if LEN is 0
//   0x10 STATUS                    [0] done: a copy ended; write 1 to clear   [1] busy   [7:4] read error   [11:8] write error
//   0x14 IRQ_EN                    [0] irq is high while this bit and done are both set
//
// Only whole words are written. What is refused, and every address not in the map, is answered with SLVERR and changes nothing.
package dma_regs_pkg;
  typedef enum bit [7:0] {SRC, DST, LEN, START, STATUS, IRQ_EN} reg_e;
  localparam bit [1:0] OKAY = 2'b00, SLVERR = 2'b10;
  typedef struct packed { bit hit; bit [7:0] sel; } sel_t;              // an address, as the map decodes it
  typedef struct packed { bit [31:0] data; bit [3:0] strb; } write_t;
  typedef struct packed { bit [31:0] data; bit [1:0] resp; } read_t;
  typedef struct packed { bit [31:0] addr; bit [19:0] len; } desc_t;
endpackage

// What the registers do, as guarded actions on channels. Knows no addresses, only which register is meant.
module dma_regs_core
  (input logic clk, input logic rst,
   rv_if.cons aw, rv_if.cons w, rv_if.prod b,               // sel_t, write_t, response
   rv_if.cons ar, rv_if.prod r,                             // sel_t, read_t
   rv_if.prod rd_desc, rv_if.prod wr_desc,                  // desc_t
   rv_if.cons rd_sts, rv_if.cons wr_sts);                   // error of the finished copy, 0 if none
  import dma_regs_pkg::*;

  bit [31:0] src, dst;
  bit [19:0] len;
  bit irq_en, done, busy;
  bit [3:0] rd_err, wr_err;

  always_ff @(posedge clk)
    if (rst) begin
      src <= '0; dst <= '0; len <= '0;
      irq_en <= 1'b0; done <= 1'b0; busy <= 1'b0;
      rd_err <= '0; wr_err <= '0;
    end else begin
      if (aw.has && w.has && b.room) begin : write
        bit ok;
        ok = aw.item.hit && w.item.strb == 4'hf;
        if (ok && aw.item.sel == START) ok = !busy && len != 0 && rd_desc.room && wr_desc.room;
        if (ok && aw.item.sel == SRC) src <= w.item.data;
        if (ok && aw.item.sel == DST) dst <= w.item.data;
        if (ok && aw.item.sel == LEN) len <= w.item.data[19:0];
        if (ok && aw.item.sel == START) begin
          rd_desc.load('{addr: src, len: len});
          wr_desc.load('{addr: dst, len: len});
          busy <= 1'b1;
        end
        if (ok && aw.item.sel == STATUS && w.item.data[0]) done <= 1'b0;
        if (ok && aw.item.sel == IRQ_EN) irq_en <= w.item.data[0];
        b.load(ok ? OKAY : SLVERR);
        aw.pop();
        w.pop();
      end
      if (ar.has && r.room) begin : read
        bit [31:0] data;
        data = '0;
        if (ar.item.sel == SRC) data = src;
        if (ar.item.sel == DST) data = dst;
        if (ar.item.sel == LEN) data = {12'b0, len};
        if (ar.item.sel == STATUS) data = {20'b0, wr_err, rd_err, 2'b0, busy, done};
        if (ar.item.sel == IRQ_EN) data = {31'b0, irq_en};
        r.load('{data: ar.item.hit ? data : 32'b0, resp: ar.item.hit ? OKAY : SLVERR});
        ar.pop();
      end
      // After `write`, so that a copy that ends while software clears `done` is not lost.
      if (rd_sts.has && wr_sts.has) begin : finish
        rd_err <= rd_sts.item;
        wr_err <= wr_sts.item;
        busy <= 1'b0;
        done <= 1'b1;
        rd_sts.pop();
        wr_sts.pop();
      end
    end
endmodule

// The pins. Addresses are decoded as they arrive, before anything is stored: so the map's address is the address of the port,
// which is how extract.py knows that these maps are the maps of s_axil.
module dma_regs import mmap_pkg::*, dma_regs_pkg::*; #(parameter int ADDR_WIDTH = 12)
  (input logic clk, rst,
   input logic [ADDR_WIDTH-1:0] s_axil_awaddr, input logic s_axil_awvalid, output logic s_axil_awready,
   input logic [31:0] s_axil_wdata, input logic [3:0] s_axil_wstrb, input logic s_axil_wvalid, output logic s_axil_wready,
   output logic [1:0] s_axil_bresp, output logic s_axil_bvalid, input logic s_axil_bready,
   input logic [ADDR_WIDTH-1:0] s_axil_araddr, input logic s_axil_arvalid, output logic s_axil_arready,
   output logic [31:0] s_axil_rdata, output logic [1:0] s_axil_rresp, output logic s_axil_rvalid, input logic s_axil_rready,
   output logic [31:0] rd_desc_addr, wr_desc_addr, output logic [19:0] rd_desc_len, wr_desc_len,
   output logic rd_desc_valid, wr_desc_valid, input logic rd_desc_ready, wr_desc_ready,
   input logic [3:0] rd_sts_error, wr_sts_error, input logic rd_sts_valid, wr_sts_valid,        // one pulse per copy, never held off
   output logic irq);

  localparam region_t [4:0] READS = '{
    '{REGS, 64'h00, 7'd2, SRC},
    '{REGS, 64'h04, 7'd2, DST},
    '{REGS, 64'h08, 7'd2, LEN},
    '{REGS, 64'h10, 7'd2, STATUS},
    '{REGS, 64'h14, 7'd2, IRQ_EN}};
  localparam region_t [5:0] WRITES = {READS, region_t'{REGS, 64'h0c, 7'd2, START}};

  sel_t aw_sel, ar_sel;
  mmap_decode #(6, WRITES) wr_map (.addr(64'(s_axil_awaddr)), .hit(aw_sel.hit), .port(aw_sel.sel));
  mmap_decode #(5, READS)  rd_map (.addr(64'(s_axil_araddr)), .hit(ar_sel.hit), .port(ar_sel.sel));

  rv_if #(.T(sel_t), .PUT_TASK(0))     aw (clk, rst);
  rv_if #(.T(write_t), .PUT_TASK(0))   w (clk, rst);
  rv_if #(.T(bit [1:0]), .GET_TASK(0)) b (clk, rst);
  rv_if #(.T(sel_t), .PUT_TASK(0))     ar (clk, rst);
  rv_if #(.T(read_t), .GET_TASK(0))    r (clk, rst);
  rv_if #(.T(desc_t), .GET_TASK(0))    rd_desc (clk, rst);
  rv_if #(.T(desc_t), .GET_TASK(0))    wr_desc (clk, rst);
  rv_if #(.T(bit [3:0]), .PUT_TASK(0)) rd_sts (clk, rst);
  rv_if #(.T(bit [3:0]), .PUT_TASK(0)) wr_sts (clk, rst);
  assign aw.valid = s_axil_awvalid;     assign aw.data = aw_sel;                        assign s_axil_awready = aw.ready;
  assign w.valid = s_axil_wvalid;       assign w.data = {s_axil_wdata, s_axil_wstrb};   assign s_axil_wready = w.ready;
  assign s_axil_bvalid = b.valid;       assign s_axil_bresp = b.data;                   assign b.ready = s_axil_bready;
  assign ar.valid = s_axil_arvalid;     assign ar.data = ar_sel;                        assign s_axil_arready = ar.ready;
  assign s_axil_rvalid = r.valid;       assign {s_axil_rdata, s_axil_rresp} = r.data;   assign r.ready = s_axil_rready;
  assign rd_desc_valid = rd_desc.valid; assign {rd_desc_addr, rd_desc_len} = rd_desc.data; assign rd_desc.ready = rd_desc_ready;
  assign wr_desc_valid = wr_desc.valid; assign {wr_desc_addr, wr_desc_len} = wr_desc.data; assign wr_desc.ready = wr_desc_ready;
  assign rd_sts.valid = rd_sts_valid;   assign rd_sts.data = rd_sts_error;
  assign wr_sts.valid = wr_sts_valid;   assign wr_sts.data = wr_sts_error;

  dma_regs_core core (.clk, .rst, .aw, .w, .b, .ar, .r, .rd_desc, .wr_desc, .rd_sts, .wr_sts);
  // Read from the core's state: the front end takes channels only, so the core cannot have a pin for a level.
  assign irq = core.done && core.irq_en;
`ifndef SYNTHESIS
  // One copy at a time, so there is always room for its status.
  always @(posedge clk) if (!rst)
    a_status: assert (!(rd_sts_valid && !rd_sts.ready) && !(wr_sts_valid && !wr_sts.ready)) else $error("dma_regs %m: a status is lost");
`endif
endmodule

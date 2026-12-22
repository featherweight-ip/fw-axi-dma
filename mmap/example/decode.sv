// The active map on its own, in simulation and synthesis. OVERLAP and MISALIGNED must not elaborate.
module decode import mmap_pkg::*; (input logic [15:0] addr, output logic hit, output logic [7:0] port);
  localparam region_t [2:0] MAP = '{
    '{MEM,  64'h0000, 7'd12, 8'd2},
`ifdef OVERLAP
    '{REGS, 64'h0800, 7'd4, 8'd1},
`elsif MISALIGNED
    '{REGS, 64'h1008, 7'd4, 8'd1},
`else
    '{REGS, 64'h1010, 7'd4, 8'd1},
`endif
    '{MEM,  64'h8000, 7'd15, 8'd3}};
  mmap_decode #(3, MAP) map (.addr(64'(addr)), .hit, .port);
endmodule

module decode_tb;
  logic [15:0] addr; logic hit; logic [7:0] port;
  decode d (.*);
  initial begin
    for (int i = 0; i < 65536; i++) begin
      addr = 16'(i); #1;
      if (hit !== (i < 'h1000 || (i >= 'h1010 && i < 'h1020) || i >= 'h8000)
          || port !== (i < 'h1000 ? 8'd2 : i >= 'h1010 && i < 'h1020 ? 8'd1 : i >= 'h8000 ? 8'd3 : 8'd0))
        $display("BAD %h %b %0d", addr, hit, port);
    end
    $display("DONE");
    $finish;
  end
endmodule

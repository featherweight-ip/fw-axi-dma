// Write status-entry channel wr_eng.ent -> wr_sts.ent: a depth-1 slot, as the
// class wr_sts_chan (wr_eng_pkg.sv).
module wr_sts_chan (input logic clk, input logic rst, rv_if.cons i, rv_if.prod o);
    rv_slot #(wr_eng_top_types_pkg::wr_ent_t) u_slot (.clk(clk), .rst(rst), .i(i), .o(o));
endmodule

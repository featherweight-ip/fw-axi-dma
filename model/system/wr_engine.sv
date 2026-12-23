// A write engine with channels at its ports: `wr_eng`, `wr_sts_chan` and `wr_sts`. Only connects.
module wr_engine
    import wr_eng_top_types_pkg::*;
#(
    parameter bit UNAL = 1'b0
) (
    input logic clk,
    input logic rst,
    rv_if.cons  desc,
    rv_if.cons  axis,
    rv_if.prod  aw,
    rv_if.prod  w,
    rv_if.cons  b,
    rv_if.prod  sts
);
    rv_if #(.T(wr_ent_t)) ent_e (clk, rst);
    rv_if #(.T(wr_ent_t)) ent_s (clk, rst);

    wr_eng      #(.UNAL(UNAL)) e (.clk(clk), .rst(rst), .desc(desc), .aw(aw), .axis(axis), .w(w), .ent(ent_e));
    wr_sts_chan                c (.clk(clk), .rst(rst), .i(ent_e), .o(ent_s));
    wr_sts                     s (.clk(clk), .rst(rst), .ent(ent_s), .b(b), .sts(sts));
endmodule

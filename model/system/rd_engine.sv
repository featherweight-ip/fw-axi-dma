// A read engine with channels at its ports: `rd_front` and `rd_data`. Only connects.
module rd_engine
    import rd_eng_top_types_pkg::*;
#(
    parameter bit UNAL = 1'b0
) (
    input logic clk,
    input logic rst,
    rv_if.cons  desc,
    rv_if.prod  ar,
    rv_if.cons  r,
    rv_if.prod  axis,
    rv_if.prod  sts
);
    rv_if #(.T(rd_cmd_t)) cmd (clk, rst);

    rd_front #(.UNAL(UNAL)) front (.clk(clk), .rst(rst), .desc(desc), .ar(ar), .cmd(cmd));
    rd_data  #(.UNAL(UNAL)) data  (.clk(clk), .rst(rst), .cmd(cmd), .r(r), .axis(axis), .sts(sts));
endmodule

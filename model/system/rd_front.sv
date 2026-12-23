// The front half of a read engine: addresses, and the commands for the data half behind their buffer. Only connects.
module rd_front
    import rd_eng_top_types_pkg::*;
#(
    parameter bit UNAL = 1'b0
) (
    input logic clk,
    input logic rst,
    rv_if.cons  desc,
    rv_if.prod  ar,
    rv_if.prod  cmd
);
    rv_if #(.T(rd_cmd_t)) cmd_a (clk, rst);

    rd_addr #(.UNAL(UNAL)) addr (.clk(clk), .rst(rst), .desc(desc), .cmd(cmd_a), .ar(ar));
    rd_cmd_chan            chan (.clk(clk), .rst(rst), .i(cmd_a), .o(cmd));
endmodule

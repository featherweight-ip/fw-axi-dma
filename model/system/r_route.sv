// Router for read data and for write answers (B), one memory to N channels (N = 1 to 8), G-form on the library rv_if: each item goes to the channel its ID names,
// without the ID. Output k is channel FIRST + k. An item waits for its own channel, and those behind it wait too.
// Each output has its action written out, as in ar_arb.
module r_route #(parameter int N = 8, parameter int FIRST = 0) (
    input logic clk,
    input logic rst,
    rv_if.cons  i,       // sys_r_t or sys_b_t
    rv_if.prod  o [N]    // rd_r_t or wr_b_t
);
    import sys_types_pkg::*;

`define GIVE(k) \
    if (!rst && k < N && i.has && i.item.ch == CHW'(FIRST + k) && o[k % N].room) begin : give``k \
        o[k % N].load(i.item.r); \
        i.pop(); \
    end

    always_ff @(posedge clk) begin
        `GIVE(0)
        `GIVE(1)
        `GIVE(2)
        `GIVE(3)
        `GIVE(4)
        `GIVE(5)
        `GIVE(6)
        `GIVE(7)
    end
`undef GIVE

    if (N < 1 || N > 8) $fatal(1, "r_route: N must be 1 to 8");
endmodule

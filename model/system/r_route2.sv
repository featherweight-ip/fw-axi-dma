// Read-data router, one memory to two channels, G-form on the library rv_if: each beat goes to the channel its ID names,
// without the ID. Output k is channel FIRST + k. A beat waits for its own channel, and those behind it wait too.
module r_route2 #(parameter int FIRST = 0) (
    input logic clk,
    input logic rst,
    rv_if.cons  i,    // sys_r_t
    rv_if.prod  o0,   // rd_r_t
    rv_if.prod  o1    // rd_r_t
);
    import sys_types_pkg::*;

    always_ff @(posedge clk) begin
        if (!rst && i.has && i.item.ch == CHW'(FIRST) && o0.room) begin : give0
            o0.load(i.item.r);
            i.pop();
        end
        if (!rst && i.has && i.item.ch == CHW'(FIRST + 1) && o1.room) begin : give1
            o1.load(i.item.r);
            i.pop();
        end
    end
endmodule

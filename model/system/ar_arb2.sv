// Read-request arbiter, two channels to one memory, G-form on the library rv_if: round robin, one AR at a time.
// Input k is channel FIRST + k; its number goes along as the ID. At most one action fires in a clock.
// fw_choice: which input goes first depends on when requests arrive, and any order is right.
(* fw_choice *)
module ar_arb2 #(parameter int FIRST = 0) (
    input logic clk,
    input logic rst,
    rv_if.cons  i0,   // rd_ar_t
    rv_if.cons  i1,   // rd_ar_t
    rv_if.prod  o     // sys_ar_t
);
    import sys_types_pkg::*;

    bit last;         // why: S  input 1 was served last, so input 0 goes first

    always_ff @(posedge clk)
        if (rst) last <= 1'b1;
        else begin
            if (i0.has && o.room && (last || !i1.has)) begin : take0
                o.load('{ch: CHW'(FIRST), ar: i0.item});
                i0.pop();
                last <= 1'b0;
            end
            if (i1.has && o.room && (!last || !i0.has)) begin : take1
                o.load('{ch: CHW'(FIRST + 1), ar: i1.item});
                i1.pop();
                last <= 1'b1;
            end
        end
endmodule

// Read-request arbiter, N channels to one memory (N = 1 to 8), G-form on the library rv_if: round robin, one AR at a time.
// Input k is channel FIRST + k; its number goes along as the ID. At most one action fires in a clock.
// SystemVerilog has only constant indices into an array of interfaces, so each input has its action written out; those from N on
// are never true and leave no logic (`% N` keeps their index legal).
// fw_choice: which input goes first depends on when requests arrive, and any order is right.
(* fw_choice *)
module ar_arb #(parameter int N = 8, parameter int FIRST = 0) (
    input logic clk,
    input logic rst,
    rv_if.cons  i [N],   // rd_ar_t
    rv_if.prod  o        // sys_ar_t
);
    import sys_types_pkg::*;
    typedef logic [CHW-1:0] idx_t;

    idx_t last;          // why: S  the input served last, which goes last now

    wire [N-1:0] has;
    for (genvar k = 0; k < N; k++) begin : g
        assign has[k] = i[k].has;
    end

    // the first input after `last` that has a request
    function automatic idx_t next(input bit [N-1:0] has, input idx_t last);
        idx_t k, first;
        bit   found;
        first = last;
        k     = last;
        found = 1'b0;
        for (int n = 0; n < N; n++) begin
            k = k == idx_t'(N - 1) ? '0 : k + idx_t'(1);
            if (!found && has[k]) begin
                first = k;
                found = 1'b1;
            end
        end
        return first;
    endfunction

    wire idx_t pick = next(has, last);

`define TAKE(k) \
    if (k < N && i[k % N].has && o.room && pick == idx_t'(k)) begin : take``k \
        o.load('{ch: CHW'(FIRST + k), ar: i[k % N].item}); \
        i[k % N].pop(); \
        last <= idx_t'(k); \
    end

    always_ff @(posedge clk)
        if (rst) last <= idx_t'(N - 1);
        else begin
            `TAKE(0)
            `TAKE(1)
            `TAKE(2)
            `TAKE(3)
            `TAKE(4)
            `TAKE(5)
            `TAKE(6)
            `TAKE(7)
        end
`undef TAKE

    if (N < 1 || N > 8) $fatal(1, "ar_arb: N must be 1 to 8");
endmodule

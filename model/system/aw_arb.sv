// Write arbiter, N channels to one memory (N = 1 to 8), G-form on the library rv_if: round robin, one burst at a time. An AW goes
// out with the number of its channel, FIRST + k, as the ID; then all W beats of that burst, up to the one marked last, before
// another channel gets its turn. W carries no ID: the memory takes the beats in the order of the AWs.
// During a burst only the channel that has the turn is asked. Each input has its actions written out, as in ar_arb.
// fw_choice: which input goes first depends on when requests arrive, and any order is right.
(* fw_choice *)
module aw_arb #(parameter int N = 8, parameter int FIRST = 0) (
    input logic clk,
    input logic rst,
    rv_if.cons  aw [N],   // wr_aw_t
    rv_if.cons  w [N],    // wr_w_t
    rv_if.prod  o_aw,     // sys_aw_t
    rv_if.prod  o_w       // wr_w_t
);
    import sys_types_pkg::*;
    typedef logic [CHW-1:0] idx_t;

    bit   run;           // why: S  the W beats of a burst are due
    idx_t last;          // why: S  the input served last (while run: being served), which goes last now

    wire [N-1:0] has;
    for (genvar k = 0; k < N; k++) begin : g
        assign has[k] = aw[k].has;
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
    if (k < N && !run && aw[k % N].has && o_aw.room && pick == idx_t'(k)) begin : take``k \
        o_aw.load('{ch: CHW'(FIRST + k), aw: aw[k % N].item}); \
        aw[k % N].pop(); \
        last <= idx_t'(k); \
        run <= 1'b1; \
    end \
    if (k < N && run && last == idx_t'(k) && w[k % N].has && o_w.room) begin : beat``k \
        o_w.load(w[k % N].item); \
        w[k % N].pop(); \
        if (w[k % N].item.last) run <= 1'b0; \
    end

    always_ff @(posedge clk)
        if (rst) begin
            run  <= 1'b0;
            last <= idx_t'(N - 1);
        end else begin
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

    if (N < 1 || N > 8) $fatal(1, "aw_arb: N must be 1 to 8");
endmodule

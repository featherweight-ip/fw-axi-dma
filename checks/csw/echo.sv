// Stand-ins for a memory in `split.py`: they answer each burst after a number of clocks that comes from a pin (`pace`), so that a later
// burst to another memory could overtake it. What they answer tells which memory (PLACE) had which address.
package echo_pkg;
    import wr_eng_top_types_pkg::*;
    typedef struct packed {
        wr_aw_t aw;
        wr_w_t  w;
    } log_t;            // a beat with the AW it belongs to
endpackage

module echo_rd #(parameter int PLACE = 0) (
    input logic clk,
    input logic rst,
    rv_if.cons  ar,     // rd_ar_t
    rv_if.cons  pace,   // logic [7:0]
    rv_if.prod  r       // rd_r_t
);
    import rd_eng_top_types_pkg::*;
    rd_ar_t    q;
    assign q = ar.item;
    bit        run;
    bit [27:0] addr;
    bit [7:0]  left;
    bit [7:0]  hold;

    always_ff @(posedge clk)
        if (rst) run <= 1'b0;
        else begin
            if (!run && ar.has && pace.has) begin : start
                addr <= 28'(q.addr);
                left <= q.len;
                hold <= pace.item;
                run  <= 1'b1;
                ar.pop();
                pace.pop();
            end
            if (run && hold != 0) begin : tick
                hold <= hold - 8'd1;
            end
            if (run && hold == 0 && r.room) begin : beat
                r.load('{data: {4'(PLACE), addr}, resp: addr[3:2]});
                addr <= addr + 28'd1;
                left <= left - 8'd1;
                if (left == 0) run <= 1'b0;
            end
        end
endmodule

module echo_wr #(parameter int PLACE = 0) (
    input logic clk,
    input logic rst,
    rv_if.cons  aw,     // wr_aw_t
    rv_if.cons  w,      // wr_w_t
    rv_if.cons  pace,   // logic [7:0]
    rv_if.prod  b,      // wr_b_t
    rv_if.prod  log     // log_t
);
    import echo_pkg::*;
    import wr_eng_top_types_pkg::*;
    bit       run;
    bit       ended;    // all beats are here
    wr_aw_t   q;
    bit [7:0] hold;

    always_ff @(posedge clk)
        if (rst) begin
            run   <= 1'b0;
            ended <= 1'b0;
        end else begin
            if (!run && aw.has && pace.has) begin : start
                q     <= aw.item;
                hold  <= pace.item;
                run   <= 1'b1;
                ended <= 1'b0;
                aw.pop();
                pace.pop();
            end
            if (run && !ended && w.has && log.room) begin : beat
                log.load('{aw: q, w: w.item});
                if (w.item.last) ended <= 1'b1;
                w.pop();
            end
            if (run && ended && hold != 0) begin : tick
                hold <= hold - 8'd1;
            end
            if (run && ended && hold == 0 && b.room) begin : answer
                b.load('{resp: q.addr[3:2]});
                run <= 1'b0;
            end
        end
endmodule

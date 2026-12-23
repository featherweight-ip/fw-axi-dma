// Between the write side of a channel and the arbiter: a burst goes on only when all its beats are here, G-form on the library rv_if.
// Without it copy channels can stop for good. An engine sends AW before it has the data. The arbiter then gives the write bus to
// channel A until its last beat, but A's data can stand behind read data for B, which B can't take as it waits for the write bus.
// With it whoever gets the bus can always finish. Costs a buffer of 2**LOG2 beats per channel, which must hold the longest burst
// (16 beats); twice that lets the next burst come in while one goes out.
// fw_choice: only when a burst goes on depends on when its beats come (`whole`, `put`); the items and their order never do.
(* fw_choice *)
module burst_hold #(parameter int LOG2 = 5) (
    input logic clk,
    input logic rst,
    rv_if.cons  aw,     // wr_aw_t
    rv_if.cons  w,      // wr_w_t
    rv_if.prod  o_aw,
    rv_if.prod  o_w
);
    import wr_eng_top_types_pkg::wr_w_t;
    typedef bit [LOG2:0] cnt_t;     // one bit more than an index: full and empty differ

    localparam int SIZE = 2**LOG2;

    wr_w_t beats [SIZE];

    cnt_t put;          // why: S  beats that came
    cnt_t got;          // why: S  beats that left
    cnt_t whole;        // why: S  bursts that are here to their last beat, or were
    cnt_t aw_sent;      // why: S  bursts whose AW left
    cnt_t w_sent;       // why: S  bursts whose last beat left

    always_ff @(posedge clk)
        if (rst) begin
            put     <= '0;
            got     <= '0;
            whole   <= '0;
            aw_sent <= '0;
            w_sent  <= '0;
        end else begin
            if (aw.has && o_aw.room && aw_sent != whole) begin : request
                o_aw.load(aw.item);
                aw.pop();
                aw_sent <= aw_sent + cnt_t'(1);
            end
            if (o_w.room && w_sent != whole) begin : send
                o_w.load(beats[got[LOG2-1:0]]);
                got <= got + cnt_t'(1);
                if (beats[got[LOG2-1:0]].last) w_sent <= w_sent + cnt_t'(1);
            end
            if (w.has && cnt_t'(put - got) != cnt_t'(SIZE)) begin : store
                beats[put[LOG2-1:0]] <= w.item;
                put <= put + cnt_t'(1);
                if (w.item.last) whole <= whole + cnt_t'(1);
                w.pop();
            end
        end
endmodule

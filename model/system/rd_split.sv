// Sends the read requests of one channel to one of several memories and brings the data back in the order of the requests, G-form on
// the library rv_if. Two memories, or four with `MEM4 defined (the ports for a memory have their own names, because those of
// several channels are put together per memory, and SystemVerilog can't build an array of interfaces from single ones).
// Memory k has 2**MEM_AW bytes from k << MEM_AW on. A request for an address in no memory goes to memory 0, which answers DECERR.
// Order: a request goes to another memory only when all data of the earlier ones is back. So the data can only come from one memory,
// `at`, and there is no memory whose data for this channel waits for another memory, with data for other channels behind it: with a
// queue of memory numbers instead, two channels could wait for each other for good. It costs a round trip per change of memory.
// fw_choice: only when a request goes on depends on when data comes (`got`); the items and their order never do.
(* fw_choice *)
module rd_split #(parameter int MEM_AW = 16, parameter int LOG2 = 8) (
    input logic clk,
    input logic rst,
    rv_if.cons  ar,       // rd_ar_t, from the channel
    rv_if.prod  r,        // rd_r_t
`ifdef MEM4
    rv_if.prod  o_ar2,
    rv_if.cons  i_r2,
    rv_if.prod  o_ar3,
    rv_if.cons  i_r3,
`endif
    rv_if.prod  o_ar0,    // rd_ar_t, to the arbiter of memory 0
    rv_if.cons  i_r0,     // rd_r_t
    rv_if.prod  o_ar1,
    rv_if.cons  i_r1
);
    import rd_eng_top_types_pkg::rd_ar_t;
`ifdef MEM4
    localparam int M = 4;
`else
    localparam int M = 2;
`endif
    localparam int LIMIT = 2**LOG2;
    typedef logic [1:0]    idx_t;
    typedef bit   [LOG2:0] cnt_t;   // holds LIMIT - 1 beats and one more burst of up to 256: LOG2 is 8 or more

    idx_t at;            // why: S  the memory of the last request
    cnt_t sent;          // why: S  beats asked for
    cnt_t got;           // why: S  beats that came back

    rd_ar_t q;
    assign q = ar.item;
    wire idx_t to   = (q.addr >> MEM_AW) < M ? idx_t'(q.addr >> MEM_AW) : '0;
    wire       none = sent == got;                              // everything is back
    wire       free = cnt_t'(sent - got) < cnt_t'(LIMIT);       // the counters can take another burst

`define MEMORY(k) \
    if (ar.has && o_ar``k.room && to == idx_t'(k) && (at == idx_t'(k) || none) && free) begin : send``k \
        o_ar``k.load(q); \
        ar.pop(); \
        at   <= idx_t'(k); \
        sent <= sent + cnt_t'(q.len) + cnt_t'(1); \
    end \
    if (i_r``k.has && at == idx_t'(k) && r.room) begin : give``k \
        r.load(i_r``k.item); \
        i_r``k.pop(); \
        got <= got + cnt_t'(1); \
    end

    always_ff @(posedge clk)
        if (rst) begin
            at   <= '0;
            sent <= '0;
            got  <= '0;
        end else begin
            `MEMORY(0)
            `MEMORY(1)
`ifdef MEM4
            `MEMORY(2)
            `MEMORY(3)
`endif
        end
`undef MEMORY

    if (LOG2 < 8) $fatal(1, "rd_split: LOG2 must be 8 or more");
endmodule

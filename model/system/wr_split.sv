// Sends the write bursts of one channel to one of several memories and brings the answers back in the order of the bursts, G-form on
// the library rv_if. Memories, ports and the order rule are those of `rd_split`: a burst goes to another memory only when all earlier
// ones are answered. W beats follow the AW of their burst, never ahead of it. Stands after `burst_hold`, which sends whole bursts.
// fw_choice: only when a burst goes on depends on when answers come (`got`); the items and their order never do.
(* fw_choice *)
module wr_split #(parameter int MEM_AW = 16, parameter int LOG2 = 4) (
    input logic clk,
    input logic rst,
    rv_if.cons  aw,       // wr_aw_t, from the channel
    rv_if.cons  w,        // wr_w_t
    rv_if.prod  b,        // wr_b_t
`ifdef MEM4
    rv_if.prod  o_aw2,
    rv_if.prod  o_w2,
    rv_if.cons  i_b2,
    rv_if.prod  o_aw3,
    rv_if.prod  o_w3,
    rv_if.cons  i_b3,
`endif
    rv_if.prod  o_aw0,    // wr_aw_t, to the arbiter of memory 0
    rv_if.prod  o_w0,     // wr_w_t
    rv_if.cons  i_b0,     // wr_b_t
    rv_if.prod  o_aw1,
    rv_if.prod  o_w1,
    rv_if.cons  i_b1
);
    import wr_eng_top_types_pkg::wr_aw_t;
`ifdef MEM4
    localparam int M = 4;
`else
    localparam int M = 2;
`endif
    localparam int LIMIT = 2**LOG2;
    typedef logic [1:0]    idx_t;
    typedef bit   [LOG2:0] cnt_t;   // holds LIMIT bursts

    idx_t at;            // why: S  the memory of the last burst
    cnt_t sent;          // why: S  bursts whose AW left
    cnt_t ended;         // why: S  bursts whose last beat left
    cnt_t got;           // why: S  bursts that are answered

    wr_aw_t q;
    assign q = aw.item;
    wire idx_t to   = (q.addr >> MEM_AW) < M ? idx_t'(q.addr >> MEM_AW) : '0;
    wire       none = sent == got;                              // everything is answered
    wire       due  = sent != ended;                            // beats of a burst whose AW left
    wire       free = cnt_t'(sent - got) < cnt_t'(LIMIT);

`define MEMORY(k) \
    if (aw.has && o_aw``k.room && to == idx_t'(k) && (at == idx_t'(k) || none) && free) begin : send``k \
        o_aw``k.load(q); \
        aw.pop(); \
        at   <= idx_t'(k); \
        sent <= sent + cnt_t'(1); \
    end \
    if (w.has && due && at == idx_t'(k) && o_w``k.room) begin : beat``k \
        o_w``k.load(w.item); \
        if (w.item.last) ended <= ended + cnt_t'(1); \
        w.pop(); \
    end \
    if (i_b``k.has && at == idx_t'(k) && b.room) begin : give``k \
        b.load(i_b``k.item); \
        i_b``k.pop(); \
        got <= got + cnt_t'(1); \
    end

    always_ff @(posedge clk)
        if (rst) begin
            at    <= '0;
            sent  <= '0;
            ended <= '0;
            got   <= '0;
        end else begin
            `MEMORY(0)
            `MEMORY(1)
`ifdef MEM4
            `MEMORY(2)
            `MEMORY(3)
`endif
        end
`undef MEMORY
endmodule

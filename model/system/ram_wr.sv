// Write side of a memory of 2**MEM_AW bytes at address 0, G-form on the library rv_if: takes an AW, stores its W beats, the
// bytes whose strobe is set, and answers with the same ID. INCR bursts of full beats, one after the other in the order of the
// AWs; a burst does not cross 4 KB, so its beats are all inside or all outside. Outside nothing is stored, and the answer is DECERR.
// The answer goes out with the last beat, so whoever has it finds the data stored.
module ram_wr #(parameter int MEM_AW = 16) (
    input logic clk,
    input logic rst,
    rv_if.cons  aw,   // sys_aw_t
    rv_if.cons  w,    // wr_w_t
    rv_if.prod  b     // sys_b_t
);
    import wr_eng_top_types_pkg::*;
    import sys_types_pkg::*;
    localparam int DW = ($bits(wr_w_t) - 1) * 8 / 9;   // data + strb (DW/8) + last
    localparam int STRB = DW / 8;
    localparam int BS = $clog2(STRB);
    localparam int WAW = MEM_AW - BS;   // address of a word

    bit [DW-1:0]  mem [2**WAW];

    sys_aw_t q;
    assign q = aw.item;

    bit           run;    // why: S  the beats of a burst are due
    bit [CHW-1:0] ch;     // why: S  its channel
    bit [WAW-1:0] word;   // why: S  next beat
    bit           none;   // why: F  the burst is outside the memory

    function automatic bit [DW-1:0] merge(input bit [DW-1:0] old, input wr_w_t x);
        bit [DW-1:0] v;
        v = old;
        for (int i = 0; i < STRB; i++)
            if (x.strb[i]) v[8*i +: 8] = x.data[8*i +: 8];
        return v;
    endfunction

    always_ff @(posedge clk)
        if (rst) run <= 1'b0;
        else begin
            if (aw.has && !run) begin : start
                ch   <= q.ch;
                word <= WAW'(q.aw.addr >> BS);
                none <= (q.aw.addr >> MEM_AW) != 0;
                run  <= 1'b1;
                aw.pop();
            end
            if (run && w.has && (!w.item.last || b.room)) begin : beat
                if (!none) mem[word] <= merge(mem[word], w.item);
                word <= word + WAW'(1);
                if (w.item.last) begin
                    b.load('{ch: ch, r: '{resp: none ? 2'b11 : 2'b00}});
                    run <= 1'b0;
                end
                w.pop();
            end
        end
endmodule

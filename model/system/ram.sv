// A memory of 2**MEM_AW bytes at address BASE << MEM_AW with a read side and a write side that work at the same time, G-form on the library
// rv_if. INCR bursts of full beats; each side takes its bursts one after the other. A burst does not cross 4 KB, so its beats
// are all inside or all outside. Outside there is nothing: reads give 0, writes are dropped, and both answer DECERR.
// The answer to a write goes out with the last beat, so whoever has it finds the data stored. A word that is read and
// written in the same clock gives the old data.
// fw_choice: what a read finds depends on when it comes, if a write to the same bytes is under way. As with AXI, who needs the
// new data waits for the answer to the write.
(* fw_choice *)
module ram #(parameter int MEM_AW = 16, parameter int BASE = 0) (
    input logic clk,
    input logic rst,
    rv_if.cons  ar,   // sys_ar_t
    rv_if.prod  r,    // sys_r_t
    rv_if.cons  aw,   // sys_aw_t
    rv_if.cons  w,    // wr_w_t
    rv_if.prod  b     // sys_b_t
);
    import wr_eng_top_types_pkg::wr_w_t;
    import sys_types_pkg::*;
    localparam int DW = ($bits(wr_w_t) - 1) * 8 / 9;   // data + strb (DW/8) + last
    localparam int STRB = DW / 8;
    localparam int BS = $clog2(STRB);
    localparam int WAW = MEM_AW - BS;   // address of a word

    bit [DW-1:0]  mem [2**WAW];

    sys_ar_t qr;
    sys_aw_t qw;
    assign qr = ar.item;
    assign qw = aw.item;

    bit           rd_run;    // why: S  a read burst is being answered
    bit [CHW-1:0] rd_ch;     // why: S  its channel
    bit [WAW-1:0] rd_word;   // why: S  next beat
    bit [7:0]     rd_left;   // why: S  beats after the next one
    bit           rd_none;   // why: F  the burst is outside the memory

    bit           wr_run;    // why: S  the beats of a write burst are due
    bit [CHW-1:0] wr_ch;     // why: S  its channel
    bit [WAW-1:0] wr_word;   // why: S  next beat
    bit           wr_none;   // why: F  the burst is outside the memory

    function automatic bit [DW-1:0] merge(input bit [DW-1:0] old, input wr_w_t x);
        bit [DW-1:0] v;
        v = old;
        for (int i = 0; i < STRB; i++)
            if (x.strb[i]) v[8*i +: 8] = x.data[8*i +: 8];
        return v;
    endfunction

    always_ff @(posedge clk)
        if (rst) begin
            rd_run <= 1'b0;
            wr_run <= 1'b0;
        end else begin
            if (ar.has && !rd_run) begin : rd_start
                rd_ch   <= qr.ch;
                rd_word <= WAW'(qr.ar.addr >> BS);
                rd_left <= qr.ar.len;
                rd_none <= (qr.ar.addr >> MEM_AW) != BASE;
                rd_run  <= 1'b1;
                ar.pop();
            end
            if (rd_run && r.room) begin : rd_beat
                r.load('{ch: rd_ch, r: '{data: rd_none ? '0 : mem[rd_word], resp: rd_none ? 2'b11 : 2'b00}});
                rd_word <= rd_word + WAW'(1);
                rd_left <= rd_left - 8'd1;
                if (rd_left == 0) rd_run <= 1'b0;
            end
            if (aw.has && !wr_run) begin : wr_start
                wr_ch   <= qw.ch;
                wr_word <= WAW'(qw.aw.addr >> BS);
                wr_none <= (qw.aw.addr >> MEM_AW) != BASE;
                wr_run  <= 1'b1;
                aw.pop();
            end
            if (wr_run && w.has && (!w.item.last || b.room)) begin : wr_beat
                if (!wr_none) mem[wr_word] <= merge(mem[wr_word], w.item);
                wr_word <= wr_word + WAW'(1);
                if (w.item.last) begin
                    b.load('{ch: wr_ch, r: '{resp: wr_none ? 2'b11 : 2'b00}});
                    wr_run <= 1'b0;
                end
                w.pop();
            end
        end
endmodule

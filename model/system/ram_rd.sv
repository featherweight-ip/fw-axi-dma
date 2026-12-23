// Read side of a memory of 2**MEM_AW bytes at address 0, G-form on the library rv_if: takes an AR, gives its R beats with
// the same ID. INCR bursts of full beats, one after the other in the order of the ARs; a burst does not cross 4 KB, so its
// beats are all inside or all outside. Outside there is nothing: data 0 and DECERR.
// The storage is only read here: who runs the model fills `mem`.
module ram_rd #(parameter int MEM_AW = 16) (
    input logic clk,
    input logic rst,
    rv_if.cons  ar,   // sys_ar_t
    rv_if.prod  r     // sys_r_t
);
    import rd_eng_top_types_pkg::*;
    import sys_types_pkg::*;
    localparam int DW = $bits(rd_r_t) - 2;
    localparam int AW = $bits(rd_ar_t) - 8;
    localparam int BS = $clog2(DW / 8);
    localparam int WAW = MEM_AW - BS;   // address of a word

    bit [DW-1:0]  mem [2**WAW];

    sys_ar_t q;
    assign q = ar.item;

    bit           run;    // why: S  a burst is being answered
    bit [CHW-1:0] ch;     // why: S  its channel
    bit [WAW-1:0] word;   // why: S  next beat
    bit [7:0]     left;   // why: S  beats after the next one
    bit           none;   // why: F  the burst is outside the memory

    always_ff @(posedge clk)
        if (rst) run <= 1'b0;
        else begin
            if (ar.has && !run) begin : start
                ch   <= q.ch;
                word <= WAW'(q.ar.addr >> BS);
                left <= q.ar.len;
                none <= (q.ar.addr >> MEM_AW) != 0;
                run  <= 1'b1;
                ar.pop();
            end
            if (run && r.room) begin : beat
                r.load('{ch: ch, r: '{data: none ? '0 : mem[word], resp: none ? 2'b11 : 2'b00}});
                word <= word + WAW'(1);
                left <= left - 8'd1;
                if (left == 0) run <= 1'b0;
            end
        end
endmodule

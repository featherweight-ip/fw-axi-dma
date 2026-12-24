// The second version of model/system/ram.sv: same ports, same clocks, but the bytes are in the shared memory object (model/mem_if.sv), where
// accelerators and the software side find them too, and every beat respects the claims there. A library of its own; a `config` chooses it with
// `cell ram use object.ram` (checks/csw/pick.py). For Verilator only.
// The object is the instance `shared` in a module above this one, such as the testbench: the name is looked for upwards, so the modules between need
// no port for it. The address there is the full one: BASE << MEM_AW and up. A channel names itself with its number.
// Read stands before write below: the object's calls act at once, and a word that is read and written in the same clock must give the old data.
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

    initial if (shared.DW != DW) $fatal(1, "%m: a word here has %0d bits, in the memory object %0d", DW, shared.DW);

    function automatic bit [31:0] address(input bit [WAW-1:0] word);
        return (32'(BASE) << MEM_AW) | (32'(word) << BS);
    endfunction

    function automatic bit [DW-1:0] fetch(input bit [CHW-1:0] ch, input bit [WAW-1:0] word, input bit none);
        if (none) return '0;        // no call: it would be checked
        return shared.read(int'(ch), address(word));
    endfunction

    sys_ar_t qr;
    sys_aw_t qw;
    assign qr = ar.item;
    assign qw = aw.item;

    // A burst starts when its port is free of accelerators (`turn`): at once if there are none.
    bit           rd_wait;   // why: S  the read burst at the input has its turn at `rd_at`
    bit [63:0]    rd_at;     // why: S  in clocks of the object
    bit           wr_wait;   // why: S  the same for the write burst
    bit [63:0]    wr_at;     // why: S

    // The first clock in which the burst at the input may start: asked once, and kept if it has to wait.
    function automatic bit [63:0] turn(input bit is_write, input bit waits, input bit [63:0] at, input bit none, input bit [31:0] addr, input bit [7:0] len);
        if (none)  return shared.now;
        if (waits) return at;
        return shared.turn(is_write, addr, int'(len) + 1);
    endfunction

    bit           rd_run;    // why: S  a read burst is being answered
    bit [CHW-1:0] rd_ch;     // why: S  its channel
    bit [WAW-1:0] rd_word;   // why: S  next beat
    bit [7:0]     rd_left;   // why: S  beats after the next one
    bit           rd_none;   // why: F  the burst is outside the memory

    bit           wr_run;    // why: S  the beats of a write burst are due
    bit [CHW-1:0] wr_ch;     // why: S  its channel
    bit [WAW-1:0] wr_word;   // why: S  next beat
    bit           wr_none;   // why: F  the burst is outside the memory

    always_ff @(posedge clk) begin
        if (rst) begin
            rd_wait <= 1'b0;
            wr_wait <= 1'b0;
            rd_run <= 1'b0;
            wr_run <= 1'b0;
        end else begin
            if (ar.has && !rd_run) begin : rd_start
                bit [63:0] at;
                at = turn(1'b0, rd_wait, rd_at, (qr.ar.addr >> MEM_AW) != BASE, qr.ar.addr, qr.ar.len);
                rd_at   <= at;
                rd_wait <= at > shared.now;
                if (at <= shared.now) begin
                rd_ch   <= qr.ch;
                rd_word <= WAW'(qr.ar.addr >> BS);
                rd_left <= qr.ar.len;
                rd_none <= (qr.ar.addr >> MEM_AW) != BASE;
                rd_run  <= 1'b1;
                ar.pop();
                end
            end
            if (rd_run && r.room) begin : rd_beat
                r.load('{ch: rd_ch, r: '{data: fetch(rd_ch, rd_word, rd_none), resp: rd_none ? 2'b11 : 2'b00}});
                rd_word <= rd_word + WAW'(1);
                rd_left <= rd_left - 8'd1;
                if (rd_left == 0) rd_run <= 1'b0;
            end
            if (aw.has && !wr_run) begin : wr_start
                bit [63:0] at;
                at = turn(1'b1, wr_wait, wr_at, (qw.aw.addr >> MEM_AW) != BASE, qw.aw.addr, qw.aw.len);
                wr_at   <= at;
                wr_wait <= at > shared.now;
                if (at <= shared.now) begin
                wr_ch   <= qw.ch;
                wr_word <= WAW'(qw.aw.addr >> BS);
                wr_none <= (qw.aw.addr >> MEM_AW) != BASE;
                wr_run  <= 1'b1;
                aw.pop();
                end
            end
            if (wr_run && w.has && (!w.item.last || b.room)) begin : wr_beat
                if (!wr_none) shared.write(int'(wr_ch), address(wr_word), w.item.data, w.item.strb);
                wr_word <= wr_word + WAW'(1);
                if (w.item.last) begin
                    b.load('{ch: wr_ch, r: '{resp: wr_none ? 2'b11 : 2'b00}});
                    wr_run <= 1'b0;
                end
                w.pop();
            end
        end
    end
endmodule

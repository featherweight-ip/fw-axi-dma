// Write engine, AW + W side, G-form on the library rv_if (modules/rv_if.sv in fw-hdl-spec).
// Before form for the overlap rule (--at beat): `plan` cuts the burst, `issue_aw` sends its AW, `beat` waits for that.
// Split by hand from model/gform/wr_eng.sv, which does the first two in one action.
// Same function as model/pform/wr_eng.sv (maths and the early-tlast gap are described there).
// The descriptor is held in desc until popped (lock-out); AW(k+1) waits for fin of W(k) (data);
// W(k) starts when AW(k) is loaded, not when it is taken (AXI).
module wr_eng #(parameter bit UNAL = 1'b0) (
    input logic clk,
    input logic rst,
    rv_if.cons  desc,   // wr_desc_t
    rv_if.prod  aw,     // wr_aw_t
    rv_if.cons  axis,   // wr_axis_t
    rv_if.prod  w,      // wr_w_t
    rv_if.prod  ent     // wr_ent_t
);
    import wr_eng_top_types_pkg::*;
    localparam int DW = ($bits(wr_w_t) - 1) * 8 / 9;   // data + strb (DW/8) + last
    localparam int AW = $bits(wr_aw_t) - 8;
    localparam int LEN_W = 20;
    localparam int STRB = DW / 8;
    localparam int BS = $clog2(STRB);
    localparam int OW = BS;
    localparam int CCW = LEN_W - BS + 1;
    localparam int MAXB = 16 << BS;
    localparam bit [LEN_W-1:0] OFF_MASK = UNAL ? LEN_W'(STRB - 1) : '0;
    localparam bit [AW-1:0] ADDR_MASK = UNAL ? '1 : ({AW{1'b1}} << BS);

    function automatic bit [LEN_W-1:0] burst_of(bit [AW-1:0] a, bit [LEN_W-1:0] left);
        bit [LEN_W-1:0] off, to_4k, b;
        off = LEN_W'(a) & OFF_MASK;
        to_4k = LEN_W'(13'h1000 - {1'b0, a[11:0]});
        b = LEN_W'(MAXB) - off;
        if (left < b) b = left;
        if (to_4k < b) b = to_4k;
        return b;
    endfunction

    // from the held descriptor
    wr_desc_t       d;
    assign d = desc.item;
    wire [LEN_W-1:0] d_off = LEN_W'(d.addr) & OFF_MASK;
    wire [OW:0]      sh  = (OW+1)'(STRB) - (OW+1)'(d_off);
    wire [OW:0]      ksh = ((OW+1)'(STRB) - (OW+1)'(OW'(d_off + d.len))) & (OW+1)'(STRB - 1);

    bit             run;       // why: S  descriptor started (its loop state is set)
    bit [AW-1:0]    addr;      // why: S  next burst
    bit [LEN_W-1:0] left;      // why: S  bytes not yet in a burst
    bit [CCW-1:0]   in_left;   // why: S  AXIS beats still to take
    bit             ended;     // why: S  tlast taken
    bit             fin;       // why: D  AW(k+1) depends on W(k): tlast taken and all its bytes written
    bit             bon;       // why: S  W beats of a burst outstanding
    bit             aw_done, w_done;
    bit [AW-1:0]    a_addr;
    bit [7:0]       a_len;
    bit [7:0]       out_left;  // why: S  W beats after the next one
    bit [STRB-1:0]  fmask;     // why: F  first-beat offset mask
    bit [DW-1:0]    rd, save;  // why: F  unaligned merge carries the previous beat
    bit [STRB-1:0]  ksave;     // why: F  same, strobes
    bit [7:0]       e_id, e_dest;  // why: F  last AXIS sideband, carried to the entry
    bit             e_user;        // why: F  same

    wire need_in = !ended && in_left != 0;
    wire bdone   = run && !bon && (left == 0 || fin);

    always_ff @(posedge clk)
        if (rst) begin
            run <= 1'b0; bon <= 1'b0; aw_done <= 1'b0; w_done <= 1'b0;
        end else begin
            if (desc.has && !run) begin : start
                addr    <= d.addr & ADDR_MASK;
                left    <= d.len;
                in_left <= CCW'((d.len + LEN_W'(STRB - 1)) >> BS);
                fmask   <= {STRB{1'b1}} << d_off;
                save    <= '0;
                ksave   <= '0;
                ended   <= 1'b0;
                fin     <= 1'b0;
                run     <= 1'b1;
            end
            if (run && !bon && left != 0 && !fin) begin : plan
                bit [LEN_W-1:0] b;
                bit [7:0] len;
                b = burst_of(addr, left);
                len = 8'((b + (LEN_W'(addr) & OFF_MASK) - 1) >> BS);
                a_addr <= addr; a_len <= len;
                addr     <= addr + AW'(b);
                left     <= left - b;
                out_left <= len;
                bon      <= 1'b1;
            end
            if (bon && !aw_done && aw.room) begin : issue_aw
                aw.load('{addr: a_addr, len: a_len});
                aw_done <= 1'b1;
            end
            if (bon && w_done && aw_done) begin : next
                bon <= 1'b0; w_done <= 1'b0; aw_done <= 1'b0;
            end
            if (bon && !w_done && w.room && (out_left != 0 || ent.room) && (!need_in || axis.has) && aw_done) begin : beat
                wr_axis_t      x;
                bit [DW-1:0]   r;
                bit [STRB-1:0] k;
                bit            en, glast, f;
                x = axis.item;
                r = need_in ? x.data : rd;
                k = need_in ? x.keep : '0;
                en = need_in ? x.last : ended;
                glast = left == 0 && out_left == 0;
                f = en && STRB'({{STRB{1'b0}}, k} >> sh) == 0;
                if (need_in) begin
                    axis.pop();
                    in_left <= in_left - 1;
                    e_id <= x.id; e_dest <= x.dest; e_user <= x.user;
                end
                w.load('{data: DW'({r, save} >> {sh, 3'b000}),
                         strb: STRB'({k, ksave} >> sh) & fmask & ({STRB{1'b1}} >> (glast ? ksh : '0)),
                         last: out_left == 0});
                rd <= r; save <= r; ksave <= k; fmask <= '1; ended <= en; fin <= f;
                if (out_left == 0) begin
                    ent.load('{len: d.len - left, tag: d.tag,
                               id: need_in ? x.id : e_id, dest: need_in ? x.dest : e_dest,
                               user: need_in ? x.user : e_user, last: left == 0 || f});
                    w_done <= 1'b1;
                end else out_left <= out_left - 1;
            end
            if (bdone && !ended && axis.has) begin : drop
                ended <= axis.item.last;
                axis.pop();
            end
            if (bdone && ended) begin : finish
                run <= 1'b0;
                desc.pop();
            end
        end
endmodule

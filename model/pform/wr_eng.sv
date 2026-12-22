// Write engine, AW + W side, P-form.
//
// Get a write descriptor; while bytes are left put AW {addr, awlen} (same burst
// maths as rd_addr), then that burst's W beats from AXIS, then one status entry
// per burst. AW and W stay in one process: the next AW goes only after the
// previous W burst, and an early tlast stops further AWs. AXIS beats after the
// descriptor's bytes are dropped up to tlast.
//
// Unaligned: output beat j = {in_j, in_j-1} >> (STRB - offset) bytes; strobes
// the same shift of tkeep, trimmed by the first-beat offset and the last-cycle
// offset; offset 0 shifts by STRB (pass-through). Beats after tlast have keep 0.
// Gap kept from the source: on an early tlast the status length is the bytes
// of the AWs issued, not the bytes received.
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

    always begin
        wr_desc_t       d;
        wr_aw_t         a;
        wr_axis_t       x;
        wr_w_t          o;
        wr_ent_t        e;
        bit [AW-1:0]    addr;
        bit [LEN_W-1:0] left;
        bit [LEN_W-1:0] off;
        bit [LEN_W-1:0] to_4k;
        bit [LEN_W-1:0] burst;
        bit [CCW-1:0]   in_left;   // AXIS beats still to take
        bit [7:0]       out_left;  // W beats left in the burst after this one
        bit [DW-1:0]    rd;
        bit [DW-1:0]    save;
        bit [STRB-1:0]  kin;
        bit [STRB-1:0]  ksave;
        bit [STRB-1:0]  fmask;     // first-beat offset mask
        bit [OW:0]      sh;        // (STRB - offset) bytes, offset 0 -> STRB
        bit [OW:0]      ksh;       // last-beat strobe shift, lco 0 -> 0
        bit             glast;
        bit             ended;     // tlast taken
        bit             fin;       // tlast taken and all its bytes written
        bit             more;

        desc.get(d);
        off = LEN_W'(d.addr) & OFF_MASK;
        sh = (OW+1)'(STRB) - (OW+1)'(off);
        ksh = ((OW+1)'(STRB) - (OW+1)'(OW'(off + d.len))) & (OW+1)'(STRB - 1);
        fmask = {STRB{1'b1}} << off;
        in_left = CCW'((d.len + LEN_W'(STRB - 1)) >> BS);
        addr = d.addr & ADDR_MASK;
        left = d.len;
        save = '0;
        ksave = '0;
        ended = 1'b0;
        fin = 1'b0;
        e.tag = d.tag;
        while (left != 0 && !fin) begin
            off = LEN_W'(addr) & OFF_MASK;
            to_4k = LEN_W'(13'h1000 - {1'b0, addr[11:0]});
            burst = LEN_W'(MAXB) - off;
            if (left < burst) burst = left;
            if (to_4k < burst) burst = to_4k;
            a.addr = addr;
            a.len = 8'((burst + off - 1) >> BS);
            aw.put(a);
            addr = addr + AW'(burst);
            left = left - burst;
            out_left = a.len;
            more = 1'b1;
            while (more) begin
                kin = '0;
                if (!ended && in_left != 0) begin
                    axis.get(x);
                    rd = x.data;
                    kin = x.keep;
                    ended = x.last;
                    in_left = in_left - 1;
                    e.id = x.id;
                    e.dest = x.dest;
                    e.user = x.user;
                end
                glast = left == 0 && out_left == 0;
                o.data = DW'({rd, save} >> {sh, 3'b000});
                o.strb = STRB'({kin, ksave} >> sh) & fmask
                       & ({STRB{1'b1}} >> (glast ? ksh : '0));
                o.last = out_left == 0;
                w.put(o);
                save = rd;
                ksave = kin;
                fmask = '1;
                fin = ended && STRB'({{STRB{1'b0}}, ksave} >> sh) == 0;
                more = out_left != 0;
                out_left = out_left - 1;
            end
            e.len = d.len - left;
            e.last = left == 0 || fin;
            ent.put(e);
        end
        while (!ended) begin       // drop the rest of the frame
            axis.get(x);
            ended = x.last;
        end
    end
endmodule

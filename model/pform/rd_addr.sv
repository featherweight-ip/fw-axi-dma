// Read engine, address side, P-form.
//
// Get a read descriptor; put one command for the data side (cycle counts,
// offsets, tag/id/dest/user); then while bytes are left put AR {addr, arlen}:
// burst = min(left, max burst - addr offset, bytes to the next 4 KB boundary).
// Widths come from rd_eng_top_types_pkg; UNAL = ENABLE_UNALIGNED.
module rd_addr #(parameter bit UNAL = 1'b0) (
    input logic clk,
    input logic rst,
    rv_if.cons  desc,   // rd_desc_t
    rv_if.prod  cmd,    // rd_cmd_t
    rv_if.prod  ar      // rd_ar_t
);
    import rd_eng_top_types_pkg::*;
    localparam int DW = $bits(rd_r_t) - 2;
    localparam int AW = $bits(rd_ar_t) - 8;
    localparam int LEN_W = 20;
    localparam int STRB = DW / 8;
    localparam int BS = $clog2(STRB);
    localparam int OW = BS;
    localparam int CCW = LEN_W - BS + 1;
    localparam int MAXB = 16 << BS;
    localparam bit [LEN_W-1:0] OFF_MASK = UNAL ? LEN_W'(STRB - 1) : '0;
    localparam bit [AW-1:0] ADDR_MASK = UNAL ? '1 : ({AW{1'b1}} << BS);

    always begin
        rd_desc_t       d;
        rd_cmd_t        c;
        rd_ar_t         a;
        bit [AW-1:0]    addr;
        bit [LEN_W-1:0] left;
        bit [LEN_W-1:0] off;
        bit [LEN_W-1:0] to_4k;
        bit [LEN_W-1:0] burst;

        desc.get(d);
        off = LEN_W'(d.addr) & OFF_MASK;
        c.offset = OW'(LEN_W'(STRB) - off) & OW'(OFF_MASK);
        c.bubble = c.offset != 0;
        c.last_cycle_offset = d.len[OW-1:0];
        c.in_cycles = CCW'((d.len + off - 1) >> BS);
        c.out_cycles = CCW'((d.len - 1) >> BS);
        c.tag = d.tag;
        c.id = d.id;
        c.dest = d.dest;
        c.user = d.user;
        cmd.put(c);
        addr = d.addr & ADDR_MASK;
        left = d.len;
        while (left != 0) begin
            off = LEN_W'(addr) & OFF_MASK;
            to_4k = LEN_W'(13'h1000 - {1'b0, addr[11:0]});
            burst = LEN_W'(MAXB) - off;
            if (left < burst) burst = left;
            if (to_4k < burst) burst = to_4k;
            a.addr = addr;
            a.len = 8'((burst + off - 1) >> BS);
            ar.put(a);
            addr = addr + AW'(burst);
            left = left - burst;
        end
    end
endmodule

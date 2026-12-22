// Read engine, data side, P-form.
//
// Per command: in_cycles+1 R beats in, out_cycles+1 AXIS beats out, then one
// status. Unaligned: a bubble beat fills `save` first; each output is
// {rdata, save} >> (STRB - offset) bytes (offset 0: rdata). When the R beats
// run out (bubble case) the last rdata is reused; those bytes are past tkeep.
// SLVERR/DECERR is sticky over the command; status error is
// {0, resp[1], 0, resp[1] & resp[0]} as in axi_dma_rd.v.
module rd_data #(parameter bit UNAL = 1'b0) (
    input logic clk,
    input logic rst,
    rv_if.cons  cmd,    // rd_cmd_t
    rv_if.cons  r,      // rd_r_t
    rv_if.prod  axis,   // rd_axis_t
    rv_if.prod  sts     // rd_sts_t
);
    import rd_eng_top_types_pkg::*;
    localparam int DW = $bits(rd_r_t) - 2;
    localparam int LEN_W = 20;
    localparam int STRB = DW / 8;
    localparam int BS = $clog2(STRB);
    localparam int OW = BS;
    localparam int CCW = LEN_W - BS + 1;
    localparam bit [OW-1:0] OFF_MASK = UNAL ? OW'(STRB - 1) : '0;

    always begin
        rd_cmd_t       c;
        rd_r_t         b;
        rd_axis_t      o;
        rd_sts_t       st;
        bit [DW-1:0]   rd;
        bit [DW-1:0]   save;
        bit [CCW-1:0]  in_left;
        bit [CCW-1:0]  out_left;
        bit            in_act;   // R beats still to take
        bit [1:0]      rresp;
        bit [OW:0]     sh;       // (STRB - offset) bytes, offset 0 -> STRB
        bit [OW:0]     ksh;      // tkeep shift on the last beat, lco 0 -> 0
        bit            first;

        cmd.get(c);
        rresp = 2'b00;
        in_left = c.in_cycles;
        in_act = 1'b1;
        sh = (OW+1)'(STRB) - (OW+1)'(c.offset & OFF_MASK);
        ksh = ((OW+1)'(STRB) - (OW+1)'(c.last_cycle_offset)) & (OW+1)'(STRB - 1);
        o.id = c.id;
        o.dest = c.dest;
        o.user = c.user;
        if (UNAL && c.bubble) begin
            r.get(b);
            if (b.resp[1]) rresp = b.resp;
            save = b.data;
            rd = b.data;
            in_act = in_left != 0;
            in_left = in_left - 1;
        end
        out_left = c.out_cycles;
        first = 1'b1;
        while (first || out_left != 0) begin
            if (!first) out_left = out_left - 1;
            first = 1'b0;
            if (in_act) begin
                r.get(b);
                if (b.resp[1]) rresp = b.resp;
                rd = b.data;
                in_act = in_left != 0;
                in_left = in_left - 1;
            end
            o.data = DW'({rd, save} >> {sh, 3'b000});
            save = rd;
            o.last = out_left == 0;
            o.keep = {STRB{1'b1}} >> (o.last ? ksh : '0);
            axis.put(o);
        end
        st.tag = c.tag;
        st.error = {1'b0, rresp[1], 1'b0, rresp[1] & rresp[0]};
        sts.put(st);
    end
endmodule

// Write engine, B side, P-form.
//
// One B per status entry; SLVERR/DECERR sticky over the descriptor's bursts;
// the descriptor's last entry puts the status (error 6 SLVERR, 7 DECERR).
module wr_sts (
    input logic clk,
    input logic rst,
    rv_if.cons  ent,    // wr_ent_t
    rv_if.cons  b,      // wr_b_t
    rv_if.prod  sts     // wr_sts_t
);
    import wr_eng_top_types_pkg::*;

    bit [1:0] bresp = 2'b00;   // across descriptors: cleared after each status

    always begin
        wr_ent_t e;
        wr_b_t   r;
        wr_sts_t s;

        ent.get(e);
        b.get(r);
        if (r.resp[1]) bresp = r.resp;
        if (e.last) begin
            s.len = e.len;
            s.tag = e.tag;
            s.id = e.id;
            s.dest = e.dest;
            s.user = e.user;
            s.error = {1'b0, bresp[1], bresp[1], bresp[1] & bresp[0]};
            sts.put(s);
            bresp = 2'b00;
        end
    end
endmodule

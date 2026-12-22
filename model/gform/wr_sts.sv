// Write engine, B side, G-form on the library rv_if. Same function as model/pform/wr_sts.sv.
// Join: an entry and a B are retired together, whichever arrives first.
module wr_sts (
    input logic clk,
    input logic rst,
    rv_if.cons  ent,    // wr_ent_t
    rv_if.cons  b,      // wr_b_t
    rv_if.prod  sts     // wr_sts_t
);
    import wr_eng_top_types_pkg::*;

    bit [1:0] bresp;   // why: F  error sticky over the descriptor's bursts

    wr_ent_t e;
    assign e = ent.item;

    always_ff @(posedge clk)
        if (rst) bresp <= 2'b00;
        else if (ent.has && b.has && (!e.last || sts.room)) begin : retire
            bit [1:0] br;
            br = b.item.resp[1] ? b.item.resp : bresp;
            if (e.last) begin
                sts.load('{len: e.len, tag: e.tag, id: e.id, dest: e.dest, user: e.user,
                           error: {1'b0, br[1], br[1], br[1] & br[0]}});
                bresp <= 2'b00;
            end else bresp <= br;
            ent.pop();
            b.pop();
        end
endmodule

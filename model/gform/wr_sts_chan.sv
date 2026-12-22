// Channel wr_eng.ent -> wr_sts.ent, G-form on the library rv_if: a pass-through (the class is a depth-1 slot;
// the stream is the same, the channel's own buffers give the capacity).
module wr_sts_chan (
    input logic clk,
    input logic rst,
    rv_if.cons  i,   // wr_ent_t
    rv_if.prod  o    // wr_ent_t
);
    import wr_eng_top_types_pkg::*;
    always_ff @(posedge clk)
        if (!rst && i.has && o.room) begin : pass
            o.load(i.item);
            i.pop();
        end
endmodule

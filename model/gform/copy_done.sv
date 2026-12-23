// Copy control, second half, G-form on the library rv_if: joins the statuses of both engines into one `done` for each job, in the
// order of the jobs. The write status says that all bytes are stored. The read engine's error goes first: the data was wrong
// already when it was written.
module copy_done (
    input logic clk,
    input logic rst,
    rv_if.cons  ent,    // copy_ent_t
    rv_if.cons  rd,     // rd_sts_t
    rv_if.cons  wr,     // wr_sts_t
    rv_if.prod  done    // copy_done_t
);
    import sys_types_pkg::*;

    copy_ent_t e;
    assign e = ent.item;

    always_ff @(posedge clk)
        if (!rst && ent.has && done.room && (e.none || (rd.has && wr.has))) begin : retire
            bit [3:0] error;
            error = 4'd0;
            if (!e.none) begin
                error = rd.item.error != 0 ? rd.item.error : wr.item.error;
                rd.pop();
                wr.pop();
            end
            done.load('{tag: e.tag, error: error});
            ent.pop();
        end
endmodule

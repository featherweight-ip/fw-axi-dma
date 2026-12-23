// Copy control, first half, G-form on the library rv_if: takes a job and gives one descriptor to each engine, with equal lengths,
// and an entry to `copy_done`. A job of length 0 goes to `copy_done` only: the engines have no answer for it.
// It does not wait for the job before: jobs that are under way together must not overlap, that is up to who submits them.
// With engines for aligned transfers both addresses are rounded down to a beat.
module copy_start (
    input logic clk,
    input logic rst,
    rv_if.cons  job,    // copy_job_t
    rv_if.prod  rd,     // rd_desc_t
    rv_if.prod  wr,     // wr_desc_t
    rv_if.prod  ent     // copy_ent_t
);
    import sys_types_pkg::*;

    copy_job_t j;
    assign j = job.item;

    always_ff @(posedge clk)
        if (!rst && job.has && ent.room && rd.room && wr.room) begin : start
            if (j.len != 0) begin
                rd.load('{addr: j.src, len: j.len, tag: j.tag, id: 8'd0, dest: 8'd0, user: 1'b0});
                wr.load('{addr: j.dst, len: j.len, tag: j.tag});
            end
            ent.load('{tag: j.tag, none: j.len == 0});
            job.pop();
        end
endmodule

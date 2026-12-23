// Copy control with channels at its ports: a job in, a descriptor to each engine, both statuses joined into `done`.
// `copy_start` and `copy_done`. Only connects.
module copy_ctl
    import sys_types_pkg::*;
(
    input logic clk,
    input logic rst,
    rv_if.cons  job,       // copy_job_t
    rv_if.prod  rd_desc,
    rv_if.prod  wr_desc,
    rv_if.cons  rd_sts,
    rv_if.cons  wr_sts,
    rv_if.prod  done       // copy_done_t
);
    rv_if #(.T(copy_ent_t)) ent (clk, rst);

    copy_start start (.clk(clk), .rst(rst), .job(job), .rd(rd_desc), .wr(wr_desc), .ent(ent));
    copy_done  fin   (.clk(clk), .rst(rst), .ent(ent), .rd(rd_sts), .wr(wr_sts), .done(done));
endmodule

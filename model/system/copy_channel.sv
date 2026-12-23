// One copy channel: a job in, a finished copy out. `copy_ctl`, the read engine and the write engine, whose data goes from one to
// the other. Only connects. To the memory it has the five AXI channels, without IDs.
module copy_channel
    import rd_eng_top_types_pkg::*;
    import wr_eng_top_types_pkg::*;
#(
    parameter bit UNAL = 1'b0
) (
    input logic clk,
    input logic rst,
    rv_if.cons  job,    // copy_job_t
    rv_if.prod  done,   // copy_done_t
    rv_if.prod  ar,
    rv_if.cons  r,
    rv_if.prod  aw,
    rv_if.prod  w,
    rv_if.cons  b
);
    rv_if #(.T(rd_desc_t)) rd_desc (clk, rst);
    rv_if #(.T(rd_sts_t))  rd_sts  (clk, rst);
    rv_if #(.T(wr_desc_t)) wr_desc (clk, rst);
    rv_if #(.T(wr_sts_t))  wr_sts  (clk, rst);
    rv_if #(.T(wr_axis_t)) data    (clk, rst);   // rd_axis_t is the same

    copy_ctl                 ctl (.clk(clk), .rst(rst), .job(job), .rd_desc(rd_desc), .wr_desc(wr_desc), .rd_sts(rd_sts), .wr_sts(wr_sts), .done(done));
    rd_engine #(.UNAL(UNAL)) rd  (.clk(clk), .rst(rst), .desc(rd_desc), .ar(ar), .r(r), .axis(data), .sts(rd_sts));
    wr_engine #(.UNAL(UNAL)) wr  (.clk(clk), .rst(rst), .desc(wr_desc), .axis(data), .aw(aw), .w(w), .b(b), .sts(wr_sts));
endmodule

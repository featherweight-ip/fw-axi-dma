// One copy channel and one memory. Jobs and `done` are pins.
// Define UNAL for unaligned transfers.
module copy_sys1
    import rd_eng_top_types_pkg::*;
    import wr_eng_top_types_pkg::*;
    import sys_types_pkg::*;
(
    input  logic       clk,
    input  logic       rst,
    input  logic       job_valid,
    output logic       job_ready,
    input  copy_job_t  job_data,
    output logic       done_valid,
    input  logic       done_ready,
    output copy_done_t done_data
);
`ifdef UNAL
    localparam bit UNAL = 1'b1;
`else
    localparam bit UNAL = 1'b0;
`endif

    rv_if #(.T(copy_job_t), .PUT_TASK(0))  job  (clk, rst);
    rv_if #(.T(copy_done_t), .GET_TASK(0)) done (clk, rst);

    assign job.valid = job_valid;    assign job.data = job_data;    assign job_ready = job.ready;
    assign done_valid = done.valid;  assign done_data = done.data;  assign done.ready = done_ready;

    // from the channel, an array of one as the arbiters and routers want it
    rv_if #(.T(rd_ar_t)) ar[1] (clk, rst);
    rv_if #(.T(rd_r_t))  r[1]  (clk, rst);
    rv_if #(.T(wr_aw_t)) aw[1] (clk, rst);
    rv_if #(.T(wr_w_t))  w[1]  (clk, rst);
    rv_if #(.T(wr_b_t))  b[1]  (clk, rst);

    copy_channel #(.UNAL(UNAL)) ch0 (.clk(clk), .rst(rst), .job(job), .done(done), .ar(ar[0]), .r(r[0]), .aw(aw[0]), .w(w[0]), .b(b[0]));

    // the memory
    rv_if #(.T(sys_ar_t)) mem_ar (clk, rst);
    rv_if #(.T(sys_r_t))  mem_r  (clk, rst);
    rv_if #(.T(sys_aw_t)) mem_aw (clk, rst);
    rv_if #(.T(wr_w_t))   mem_w  (clk, rst);
    rv_if #(.T(sys_b_t))  mem_b  (clk, rst);

    ar_arb  #(.N(1)) rd_arb   (.clk(clk), .rst(rst), .i(ar), .o(mem_ar));
    r_route #(.N(1)) rd_route (.clk(clk), .rst(rst), .i(mem_r), .o(r));
    aw_arb  #(.N(1)) wr_arb   (.clk(clk), .rst(rst), .aw(aw), .w(w), .o_aw(mem_aw), .o_w(mem_w));
    r_route #(.N(1)) wr_route (.clk(clk), .rst(rst), .i(mem_b), .o(b));
    ram              mem      (.clk(clk), .rst(rst), .ar(mem_ar), .r(mem_r), .aw(mem_aw), .w(mem_w), .b(mem_b));
endmodule

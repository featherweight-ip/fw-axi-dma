// Copy channels and one memory that they share. Jobs and `done` of each channel are pins.
// Define CH2, CH4 or CH8 for 2, 4 or 8 channels (else 1), and UNAL for unaligned transfers.
// Each channel is an instance with a name of its own, `ch0`, `ch1`, .., so that a `config` can choose another version for one of them.
`ifdef CH8
    `define COPY_SYS_4
`elsif CH4
    `define COPY_SYS_4
`endif
`ifdef COPY_SYS_4
    `define COPY_SYS_2
`elsif CH2
    `define COPY_SYS_2
`endif

`define PINS(k) \
    , input  logic       job``k``_valid \
    , output logic       job``k``_ready \
    , input  copy_job_t  job``k``_data \
    , output logic       done``k``_valid \
    , input  logic       done``k``_ready \
    , output copy_done_t done``k``_data

`define CHANNEL(k) \
    rv_if #(.T(copy_job_t), .PUT_TASK(0))  job``k  (clk, rst); \
    rv_if #(.T(copy_done_t), .GET_TASK(0)) done``k (clk, rst); \
    assign job``k.valid = job``k``_valid; \
    assign job``k.data = job``k``_data; \
    assign job``k``_ready = job``k.ready; \
    assign done``k``_valid = done``k.valid; \
    assign done``k``_data = done``k.data; \
    assign done``k.ready = done``k``_ready; \
    copy_channel #(.UNAL(UNAL)) ch``k (.clk(clk), .rst(rst), .job(job``k), .done(done``k), \
                                       .ar(ar[k]), .r(r[k]), .aw(aw[k]), .w(w[k]), .b(b[k])); \
    burst_hold hold``k (.clk(clk), .rst(rst), .aw(aw[k]), .w(w[k]), .o_aw(req_aw[k]), .o_w(req_w[k]));

module copy_sys
    import rd_eng_top_types_pkg::*;
    import wr_eng_top_types_pkg::*;
    import sys_types_pkg::*;
(
    input logic clk,
    input logic rst
    `PINS(0)
`ifdef COPY_SYS_2
    `PINS(1)
`endif
`ifdef COPY_SYS_4
    `PINS(2)
    `PINS(3)
`endif
`ifdef CH8
    `PINS(4)
    `PINS(5)
    `PINS(6)
    `PINS(7)
`endif
);
`ifdef CH8
    localparam int N = 8;
`elsif COPY_SYS_4
    localparam int N = 4;
`elsif COPY_SYS_2
    localparam int N = 2;
`else
    localparam int N = 1;
`endif
`ifdef UNAL
    localparam bit UNAL = 1'b1;
`else
    localparam bit UNAL = 1'b0;
`endif

    // between the channels and the arbiters and routers
    rv_if #(.T(rd_ar_t)) ar[N] (clk, rst);
    rv_if #(.T(rd_r_t))  r[N]  (clk, rst);
    rv_if #(.T(wr_aw_t)) aw[N] (clk, rst);
    rv_if #(.T(wr_w_t))  w[N]  (clk, rst);
    rv_if #(.T(wr_b_t))  b[N]  (clk, rst);

    // whole write bursts
    rv_if #(.T(wr_aw_t)) req_aw[N] (clk, rst);
    rv_if #(.T(wr_w_t))  req_w[N]  (clk, rst);

    `CHANNEL(0)
`ifdef COPY_SYS_2
    `CHANNEL(1)
`endif
`ifdef COPY_SYS_4
    `CHANNEL(2)
    `CHANNEL(3)
`endif
`ifdef CH8
    `CHANNEL(4)
    `CHANNEL(5)
    `CHANNEL(6)
    `CHANNEL(7)
`endif

    // the memory
    rv_if #(.T(sys_ar_t)) mem_ar (clk, rst);
    rv_if #(.T(sys_r_t))  mem_r  (clk, rst);
    rv_if #(.T(sys_aw_t)) mem_aw (clk, rst);
    rv_if #(.T(wr_w_t))   mem_w  (clk, rst);
    rv_if #(.T(sys_b_t))  mem_b  (clk, rst);

    ar_arb  #(.N(N)) rd_arb   (.clk(clk), .rst(rst), .i(ar), .o(mem_ar));
    r_route #(.N(N)) rd_route (.clk(clk), .rst(rst), .i(mem_r), .o(r));
    aw_arb  #(.N(N)) wr_arb   (.clk(clk), .rst(rst), .aw(req_aw), .w(req_w), .o_aw(mem_aw), .o_w(mem_w));
    r_route #(.N(N)) wr_route (.clk(clk), .rst(rst), .i(mem_b), .o(b));
    ram              mem      (.clk(clk), .rst(rst), .ar(mem_ar), .r(mem_r), .aw(mem_aw), .w(mem_w), .b(mem_b));
endmodule
`undef PINS
`undef CHANNEL
`undef COPY_SYS_2
`undef COPY_SYS_4

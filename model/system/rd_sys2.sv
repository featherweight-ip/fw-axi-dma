// Two read engines share one memory: rd_addr, rd_cmd_chan and rd_data twice, then ar_arb2 -> ram_rd -> r_route2.
// Descriptors, AXIS and status are pins. Flat, with a name for each instance: the front end does not take parts inside parts.
// Define UNAL for unaligned transfers.
module rd_sys2
    import rd_eng_top_types_pkg::*;
    import sys_types_pkg::*;
(
    input  logic     clk,
    input  logic     rst,
    input  logic     desc0_valid,
    output logic     desc0_ready,
    input  rd_desc_t desc0_data,
    output logic     axis0_valid,
    input  logic     axis0_ready,
    output rd_axis_t axis0_data,
    output logic     sts0_valid,
    input  logic     sts0_ready,
    output rd_sts_t  sts0_data,
    input  logic     desc1_valid,
    output logic     desc1_ready,
    input  rd_desc_t desc1_data,
    output logic     axis1_valid,
    input  logic     axis1_ready,
    output rd_axis_t axis1_data,
    output logic     sts1_valid,
    input  logic     sts1_ready,
    output rd_sts_t  sts1_data
);
`ifdef UNAL
    localparam bit UNAL = 1'b1;
`else
    localparam bit UNAL = 1'b0;
`endif

    // channel 0
    rv_if #(.T(rd_desc_t), .PUT_TASK(0)) desc0 (clk, rst);
    rv_if #(.T(rd_ar_t))                 ar0   (clk, rst);
    rv_if #(.T(rd_cmd_t))                cmd_a0(clk, rst);
    rv_if #(.T(rd_cmd_t))                cmd_d0(clk, rst);
    rv_if #(.T(rd_r_t))                  r0    (clk, rst);
    rv_if #(.T(rd_axis_t), .GET_TASK(0)) axis0 (clk, rst);
    rv_if #(.T(rd_sts_t), .GET_TASK(0))  sts0  (clk, rst);

    assign desc0.valid = desc0_valid;  assign desc0.data = desc0_data;  assign desc0_ready = desc0.ready;
    assign axis0_valid = axis0.valid;  assign axis0_data = axis0.data;  assign axis0.ready = axis0_ready;
    assign sts0_valid = sts0.valid;    assign sts0_data = sts0.data;    assign sts0.ready = sts0_ready;

    rd_addr     #(.UNAL(UNAL)) a0 (.clk(clk), .rst(rst), .desc(desc0), .cmd(cmd_a0), .ar(ar0));
    rd_cmd_chan                c0 (.clk(clk), .rst(rst), .i(cmd_a0), .o(cmd_d0));
    rd_data     #(.UNAL(UNAL)) d0 (.clk(clk), .rst(rst), .cmd(cmd_d0), .r(r0), .axis(axis0), .sts(sts0));

    // channel 1
    rv_if #(.T(rd_desc_t), .PUT_TASK(0)) desc1 (clk, rst);
    rv_if #(.T(rd_ar_t))                 ar1   (clk, rst);
    rv_if #(.T(rd_cmd_t))                cmd_a1(clk, rst);
    rv_if #(.T(rd_cmd_t))                cmd_d1(clk, rst);
    rv_if #(.T(rd_r_t))                  r1    (clk, rst);
    rv_if #(.T(rd_axis_t), .GET_TASK(0)) axis1 (clk, rst);
    rv_if #(.T(rd_sts_t), .GET_TASK(0))  sts1  (clk, rst);

    assign desc1.valid = desc1_valid;  assign desc1.data = desc1_data;  assign desc1_ready = desc1.ready;
    assign axis1_valid = axis1.valid;  assign axis1_data = axis1.data;  assign axis1.ready = axis1_ready;
    assign sts1_valid = sts1.valid;    assign sts1_data = sts1.data;    assign sts1.ready = sts1_ready;

    rd_addr     #(.UNAL(UNAL)) a1 (.clk(clk), .rst(rst), .desc(desc1), .cmd(cmd_a1), .ar(ar1));
    rd_cmd_chan                c1 (.clk(clk), .rst(rst), .i(cmd_a1), .o(cmd_d1));
    rd_data     #(.UNAL(UNAL)) d1 (.clk(clk), .rst(rst), .cmd(cmd_d1), .r(r1), .axis(axis1), .sts(sts1));

    // the memory
    rv_if #(.T(sys_ar_t)) mem_ar (clk, rst);
    rv_if #(.T(sys_r_t))  mem_r  (clk, rst);

    ar_arb2  arb   (.clk(clk), .rst(rst), .i0(ar0), .i1(ar1), .o(mem_ar));
    ram_rd   ram   (.clk(clk), .rst(rst), .ar(mem_ar), .r(mem_r));
    r_route2 route (.clk(clk), .rst(rst), .i(mem_r), .o0(r0), .o1(r1));
endmodule

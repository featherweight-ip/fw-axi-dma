// Two write engines that store to one memory. Descriptors, AXIS and status are pins.
// Define UNAL for unaligned transfers.
module wr_sys2
    import wr_eng_top_types_pkg::*;
    import sys_types_pkg::*;
(
    input  logic     clk,
    input  logic     rst,
    input  logic     desc0_valid,
    output logic     desc0_ready,
    input  wr_desc_t desc0_data,
    input  logic     axis0_valid,
    output logic     axis0_ready,
    input  wr_axis_t axis0_data,
    output logic     sts0_valid,
    input  logic     sts0_ready,
    output wr_sts_t  sts0_data,
    input  logic     desc1_valid,
    output logic     desc1_ready,
    input  wr_desc_t desc1_data,
    input  logic     axis1_valid,
    output logic     axis1_ready,
    input  wr_axis_t axis1_data,
    output logic     sts1_valid,
    input  logic     sts1_ready,
    output wr_sts_t  sts1_data
);
`ifdef UNAL
    localparam bit UNAL = 1'b1;
`else
    localparam bit UNAL = 1'b0;
`endif

    // to the memory and back
    rv_if #(.T(wr_aw_t))  aw[2]  (clk, rst);
    rv_if #(.T(wr_w_t))   w[2]   (clk, rst);
    rv_if #(.T(wr_b_t))   b[2]   (clk, rst);

    // channel 0
    rv_if #(.T(wr_desc_t), .PUT_TASK(0)) desc0 (clk, rst);
    rv_if #(.T(wr_axis_t), .PUT_TASK(0)) axis0 (clk, rst);
    rv_if #(.T(wr_sts_t), .GET_TASK(0))  sts0  (clk, rst);

    assign desc0.valid = desc0_valid;  assign desc0.data = desc0_data;  assign desc0_ready = desc0.ready;
    assign axis0.valid = axis0_valid;  assign axis0.data = axis0_data;  assign axis0_ready = axis0.ready;
    assign sts0_valid = sts0.valid;    assign sts0_data = sts0.data;    assign sts0.ready = sts0_ready;

    wr_engine #(.UNAL(UNAL)) e0 (.clk(clk), .rst(rst), .desc(desc0), .axis(axis0), .aw(aw[0]), .w(w[0]), .b(b[0]), .sts(sts0));

    // channel 1
    rv_if #(.T(wr_desc_t), .PUT_TASK(0)) desc1 (clk, rst);
    rv_if #(.T(wr_axis_t), .PUT_TASK(0)) axis1 (clk, rst);
    rv_if #(.T(wr_sts_t), .GET_TASK(0))  sts1  (clk, rst);

    assign desc1.valid = desc1_valid;  assign desc1.data = desc1_data;  assign desc1_ready = desc1.ready;
    assign axis1.valid = axis1_valid;  assign axis1.data = axis1_data;  assign axis1_ready = axis1.ready;
    assign sts1_valid = sts1.valid;    assign sts1_data = sts1.data;    assign sts1.ready = sts1_ready;

    wr_engine #(.UNAL(UNAL)) e1 (.clk(clk), .rst(rst), .desc(desc1), .axis(axis1), .aw(aw[1]), .w(w[1]), .b(b[1]), .sts(sts1));

    // the memory
    rv_if #(.T(sys_aw_t)) mem_aw (clk, rst);
    rv_if #(.T(wr_w_t))   mem_w  (clk, rst);
    rv_if #(.T(sys_b_t))  mem_b  (clk, rst);

    aw_arb  #(.N(2)) arb   (.clk(clk), .rst(rst), .aw(aw), .w(w), .o_aw(mem_aw), .o_w(mem_w));
    ram_wr           ram   (.clk(clk), .rst(rst), .aw(mem_aw), .w(mem_w), .b(mem_b));
    r_route #(.N(2)) route (.clk(clk), .rst(rst), .i(mem_b), .o(b));
endmodule

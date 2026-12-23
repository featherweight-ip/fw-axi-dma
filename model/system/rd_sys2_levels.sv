// `rd_sys2.sv` made of levels: each engine is one part, `rd_engine`, and arrays of channels go to the memory:
// `ar_arb` and `r_route` have ports that are arrays.
// Descriptors, AXIS and status are pins.
// Define UNAL for unaligned transfers.
module rd_sys2_levels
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

    // to the memory and back
    rv_if #(.T(rd_ar_t))  ar[2]  (clk, rst);
    rv_if #(.T(rd_r_t))   r[2]   (clk, rst);

    // channel 0
    rv_if #(.T(rd_desc_t), .PUT_TASK(0)) desc0 (clk, rst);
    rv_if #(.T(rd_axis_t), .GET_TASK(0)) axis0 (clk, rst);
    rv_if #(.T(rd_sts_t), .GET_TASK(0))  sts0  (clk, rst);

    assign desc0.valid = desc0_valid;  assign desc0.data = desc0_data;  assign desc0_ready = desc0.ready;
    assign axis0_valid = axis0.valid;  assign axis0_data = axis0.data;  assign axis0.ready = axis0_ready;
    assign sts0_valid = sts0.valid;    assign sts0_data = sts0.data;    assign sts0.ready = sts0_ready;

    rd_engine #(.UNAL(UNAL)) e0 (.clk(clk), .rst(rst), .desc(desc0), .ar(ar[0]), .r(r[0]), .axis(axis0), .sts(sts0));

    // channel 1
    rv_if #(.T(rd_desc_t), .PUT_TASK(0)) desc1 (clk, rst);
    rv_if #(.T(rd_axis_t), .GET_TASK(0)) axis1 (clk, rst);
    rv_if #(.T(rd_sts_t), .GET_TASK(0))  sts1  (clk, rst);

    assign desc1.valid = desc1_valid;  assign desc1.data = desc1_data;  assign desc1_ready = desc1.ready;
    assign axis1_valid = axis1.valid;  assign axis1_data = axis1.data;  assign axis1.ready = axis1_ready;
    assign sts1_valid = sts1.valid;    assign sts1_data = sts1.data;    assign sts1.ready = sts1_ready;

    rd_engine #(.UNAL(UNAL)) e1 (.clk(clk), .rst(rst), .desc(desc1), .ar(ar[1]), .r(r[1]), .axis(axis1), .sts(sts1));

    // the memory
    rv_if #(.T(sys_ar_t)) mem_ar (clk, rst);
    rv_if #(.T(sys_r_t))  mem_r  (clk, rst);

    ar_arb  #(.N(2)) arb   (.clk(clk), .rst(rst), .i(ar), .o(mem_ar));
    ram_rd           ram   (.clk(clk), .rst(rst), .ar(mem_ar), .r(mem_r));
    r_route #(.N(2)) route (.clk(clk), .rst(rst), .i(mem_r), .o(r));
endmodule

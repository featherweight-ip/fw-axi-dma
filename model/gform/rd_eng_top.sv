// Read engine top (on the library rv_if: G- and P-form modules plug in alike): rd_addr -> rd_cmd_chan -> rd_data, with the
// pinout the shell axi_dma_rd_shell.v expects.
// Define UNAL for unaligned transfers.
module rd_eng_top
    import rd_eng_top_types_pkg::*;
(
    input  logic     clk,
    input  logic     rst,
    output logic     a_ar_valid,
    input  logic     a_ar_ready,
    output rd_ar_t   a_ar_data,
    input  logic     a_desc_valid,
    output logic     a_desc_ready,
    input  rd_desc_t a_desc_data,
    output logic     d_axis_valid,
    input  logic     d_axis_ready,
    output rd_axis_t d_axis_data,
    input  logic     d_r_valid,
    output logic     d_r_ready,
    input  rd_r_t    d_r_data,
    output logic     d_sts_valid,
    input  logic     d_sts_ready,
    output rd_sts_t  d_sts_data
);
`ifdef UNAL
    localparam bit UNAL = 1'b1;
`else
    localparam bit UNAL = 1'b0;
`endif

    // channels; top-port sides are pins (*_TASK(0)), every internal channel is buffered both sides

    rv_if #(.T(rd_desc_t), .PUT_TASK(0)) desc (clk, rst);
    rv_if #(.T(rd_ar_t), .GET_TASK(0))   ar   (clk, rst);
    rv_if #(.T(rd_cmd_t))                 cmd_a(clk, rst);
    rv_if #(.T(rd_cmd_t))                 cmd_d(clk, rst);
    rv_if #(.T(rd_r_t), .PUT_TASK(0))    r    (clk, rst);
    rv_if #(.T(rd_axis_t), .GET_TASK(0)) axis (clk, rst);
    rv_if #(.T(rd_sts_t), .GET_TASK(0))  sts  (clk, rst);

    assign desc.valid = a_desc_valid;  assign desc.data = a_desc_data;  assign a_desc_ready = desc.ready;
    assign r.valid = d_r_valid;        assign r.data = d_r_data;        assign d_r_ready = r.ready;
    assign a_ar_valid = ar.valid;      assign a_ar_data = ar.data;      assign ar.ready = a_ar_ready;
    assign d_axis_valid = axis.valid;  assign d_axis_data = axis.data;  assign axis.ready = d_axis_ready;
    assign d_sts_valid = sts.valid;    assign d_sts_data = sts.data;    assign sts.ready = d_sts_ready;

    rd_addr     #(.UNAL(UNAL)) a (.clk(clk), .rst(rst), .desc(desc), .cmd(cmd_a), .ar(ar));
    rd_cmd_chan                c (.clk(clk), .rst(rst), .i(cmd_a), .o(cmd_d));
    rd_data     #(.UNAL(UNAL)) d (.clk(clk), .rst(rst), .cmd(cmd_d), .r(r), .axis(axis), .sts(sts));
endmodule

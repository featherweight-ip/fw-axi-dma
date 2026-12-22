// Write engine top (on the library rv_if: G- and P-form modules plug in alike): wr_eng -> wr_sts_chan -> wr_sts, with the
// pinout the shell axi_dma_wr_shell.v expects.
// Define UNAL for unaligned transfers.
module wr_eng_top
    import wr_eng_top_types_pkg::*;
(
    input  logic     clk,
    input  logic     rst,
    output logic     e_aw_valid,
    input  logic     e_aw_ready,
    output wr_aw_t   e_aw_data,
    input  logic     e_axis_valid,
    output logic     e_axis_ready,
    input  wr_axis_t e_axis_data,
    input  logic     e_desc_valid,
    output logic     e_desc_ready,
    input  wr_desc_t e_desc_data,
    output logic     e_w_valid,
    input  logic     e_w_ready,
    output wr_w_t    e_w_data,
    input  logic     s_b_valid,
    output logic     s_b_ready,
    input  wr_b_t    s_b_data,
    output logic     s_sts_valid,
    input  logic     s_sts_ready,
    output wr_sts_t  s_sts_data
);
`ifdef UNAL
    localparam bit UNAL = 1'b1;
`else
    localparam bit UNAL = 1'b0;
`endif

    // channels; top-port sides are pins (*_TASK(0)), every internal channel is buffered both sides

    rv_if #(.T(wr_desc_t), .PUT_TASK(0)) desc (clk, rst);
    rv_if #(.T(wr_aw_t), .GET_TASK(0))   aw   (clk, rst);
    rv_if #(.T(wr_axis_t), .PUT_TASK(0)) axis (clk, rst);
    rv_if #(.T(wr_w_t), .GET_TASK(0))    w    (clk, rst);
    rv_if #(.T(wr_ent_t))                 ent_e(clk, rst);
    rv_if #(.T(wr_ent_t))                 ent_s(clk, rst);
    rv_if #(.T(wr_b_t), .PUT_TASK(0))    b    (clk, rst);
    rv_if #(.T(wr_sts_t), .GET_TASK(0))  sts  (clk, rst);

    assign desc.valid = e_desc_valid;  assign desc.data = e_desc_data;  assign e_desc_ready = desc.ready;
    assign axis.valid = e_axis_valid;  assign axis.data = e_axis_data;  assign e_axis_ready = axis.ready;
    assign b.valid = s_b_valid;        assign b.data = s_b_data;        assign s_b_ready = b.ready;
    assign e_aw_valid = aw.valid;      assign e_aw_data = aw.data;      assign aw.ready = e_aw_ready;
    assign e_w_valid = w.valid;        assign e_w_data = w.data;        assign w.ready = e_w_ready;
    assign s_sts_valid = sts.valid;    assign s_sts_data = sts.data;    assign sts.ready = s_sts_ready;

    wr_eng      #(.UNAL(UNAL)) e (.clk(clk), .rst(rst), .desc(desc), .aw(aw), .axis(axis), .w(w), .ent(ent_e));
    wr_sts_chan                c (.clk(clk), .rst(rst), .i(ent_e), .o(ent_s));
    wr_sts                     s (.clk(clk), .rst(rst), .ent(ent_s), .b(b), .sts(sts));
endmodule

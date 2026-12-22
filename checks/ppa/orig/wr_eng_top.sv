// The original write engine (verilog-axi, axi_dma_wr.v, unchanged) with the pins of our wr_eng_top, so that run.py and place.py
// measure it as they measure ours. Parameters are the bench's. Constant sidebands (awid, size, burst, ...) are left open, as
// they are not in our engine either. status has no ready; abort is off.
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
    input  logic     s_sts_ready,  // unused
    output wr_sts_t  s_sts_data
);
    axi_dma_wr #(.AXI_DATA_WIDTH(`DW), .AXI_ADDR_WIDTH(`AW)) e (
        .clk(clk), .rst(rst), .enable(1'b1), .abort(1'b0),
        .s_axis_write_desc_addr(e_desc_data.addr), .s_axis_write_desc_len(e_desc_data.len),
        .s_axis_write_desc_tag(e_desc_data.tag), .s_axis_write_desc_valid(e_desc_valid),
        .s_axis_write_desc_ready(e_desc_ready),
        .m_axis_write_desc_status_len(s_sts_data.len), .m_axis_write_desc_status_tag(s_sts_data.tag),
        .m_axis_write_desc_status_id(s_sts_data.id), .m_axis_write_desc_status_dest(s_sts_data.dest),
        .m_axis_write_desc_status_user(s_sts_data.user), .m_axis_write_desc_status_error(s_sts_data.error),
        .m_axis_write_desc_status_valid(s_sts_valid),
        .s_axis_write_data_tdata(e_axis_data.data), .s_axis_write_data_tkeep(e_axis_data.keep),
        .s_axis_write_data_tvalid(e_axis_valid), .s_axis_write_data_tready(e_axis_ready),
        .s_axis_write_data_tlast(e_axis_data.last), .s_axis_write_data_tid(e_axis_data.id),
        .s_axis_write_data_tdest(e_axis_data.dest), .s_axis_write_data_tuser(e_axis_data.user),
        .m_axi_awid(), .m_axi_awaddr(e_aw_data.addr), .m_axi_awlen(e_aw_data.len), .m_axi_awsize(), .m_axi_awburst(),
        .m_axi_awlock(), .m_axi_awcache(), .m_axi_awprot(), .m_axi_awvalid(e_aw_valid), .m_axi_awready(e_aw_ready),
        .m_axi_wdata(e_w_data.data), .m_axi_wstrb(e_w_data.strb), .m_axi_wlast(e_w_data.last),
        .m_axi_wvalid(e_w_valid), .m_axi_wready(e_w_ready),
        .m_axi_bid(8'd0), .m_axi_bresp(s_b_data.resp), .m_axi_bvalid(s_b_valid), .m_axi_bready(s_b_ready));
endmodule

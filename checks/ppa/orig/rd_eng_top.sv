// The original read engine (verilog-axi, axi_dma_rd.v, unchanged) with the pins of our rd_eng_top, so that run.py and place.py
// measure it as they measure ours. Parameters are the bench's, except that tid and tdest are on: our engine always carries them.
// Constant sidebands (arid, size, burst, ...) are left open, as they are not in our engine either. status has no ready.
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
    input  logic     d_sts_ready,  // unused
    output rd_sts_t  d_sts_data
);
    axi_dma_rd #(.AXI_DATA_WIDTH(`DW), .AXI_ADDR_WIDTH(`AW), .AXIS_ID_ENABLE(1), .AXIS_DEST_ENABLE(1)) e (
        .clk(clk), .rst(rst), .enable(1'b1),
        .s_axis_read_desc_addr(a_desc_data.addr), .s_axis_read_desc_len(a_desc_data.len),
        .s_axis_read_desc_tag(a_desc_data.tag), .s_axis_read_desc_id(a_desc_data.id),
        .s_axis_read_desc_dest(a_desc_data.dest), .s_axis_read_desc_user(a_desc_data.user),
        .s_axis_read_desc_valid(a_desc_valid), .s_axis_read_desc_ready(a_desc_ready),
        .m_axis_read_desc_status_tag(d_sts_data.tag), .m_axis_read_desc_status_error(d_sts_data.error),
        .m_axis_read_desc_status_valid(d_sts_valid),
        .m_axis_read_data_tdata(d_axis_data.data), .m_axis_read_data_tkeep(d_axis_data.keep),
        .m_axis_read_data_tvalid(d_axis_valid), .m_axis_read_data_tready(d_axis_ready),
        .m_axis_read_data_tlast(d_axis_data.last), .m_axis_read_data_tid(d_axis_data.id),
        .m_axis_read_data_tdest(d_axis_data.dest), .m_axis_read_data_tuser(d_axis_data.user),
        .m_axi_arid(), .m_axi_araddr(a_ar_data.addr), .m_axi_arlen(a_ar_data.len), .m_axi_arsize(), .m_axi_arburst(),
        .m_axi_arlock(), .m_axi_arcache(), .m_axi_arprot(), .m_axi_arvalid(a_ar_valid), .m_axi_arready(a_ar_ready),
        .m_axi_rid(8'd0), .m_axi_rdata(d_r_data.data), .m_axi_rresp(d_r_data.resp),
        .m_axi_rlast(1'b0),  // the original does not read it
        .m_axi_rvalid(d_r_valid), .m_axi_rready(d_r_ready));
endmodule

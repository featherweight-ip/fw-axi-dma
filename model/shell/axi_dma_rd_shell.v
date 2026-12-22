// axi_dma_rd with the original's pins around our read engine (rd_eng_top, either form), so that
// verilog-axi's axi_dma.v takes it unchanged. Adds what the engine leaves out: enable gates the
// descriptor handshake; constant sidebands (id 0, size, INCR, cache 3, prot 2).
// Build with macros DW and AW equal to the parameters here.
// Module header (parameters, ports and their comments) from verilog-axi,
// Copyright (c) 2018 Alex Forencich, MIT license: see THIRD_PARTY.md.
module axi_dma_rd #
(
    // Width of AXI data bus in bits
    parameter AXI_DATA_WIDTH = 32,
    // Width of AXI address bus in bits
    parameter AXI_ADDR_WIDTH = 16,
    // Width of AXI wstrb (width of data bus in words)
    parameter AXI_STRB_WIDTH = (AXI_DATA_WIDTH/8),
    // Width of AXI ID signal
    parameter AXI_ID_WIDTH = 8,
    // Maximum AXI burst length to generate
    parameter AXI_MAX_BURST_LEN = 16,
    // Width of AXI stream interfaces in bits
    parameter AXIS_DATA_WIDTH = AXI_DATA_WIDTH,
    // Use AXI stream tkeep signal
    parameter AXIS_KEEP_ENABLE = (AXIS_DATA_WIDTH>8),
    // AXI stream tkeep signal width (words per cycle)
    parameter AXIS_KEEP_WIDTH = (AXIS_DATA_WIDTH/8),
    // Use AXI stream tlast signal
    parameter AXIS_LAST_ENABLE = 1,
    // Propagate AXI stream tid signal
    parameter AXIS_ID_ENABLE = 0,
    // AXI stream tid signal width
    parameter AXIS_ID_WIDTH = 8,
    // Propagate AXI stream tdest signal
    parameter AXIS_DEST_ENABLE = 0,
    // AXI stream tdest signal width
    parameter AXIS_DEST_WIDTH = 8,
    // Propagate AXI stream tuser signal
    parameter AXIS_USER_ENABLE = 1,
    // AXI stream tuser signal width
    parameter AXIS_USER_WIDTH = 1,
    // Width of length field
    parameter LEN_WIDTH = 20,
    // Width of tag field
    parameter TAG_WIDTH = 8,
    // Enable support for scatter/gather DMA
    // (multiple descriptors per AXI stream frame)
    parameter ENABLE_SG = 0,
    // Enable support for unaligned transfers
    parameter ENABLE_UNALIGNED = 0
)
(
    input  wire                       clk,
    input  wire                       rst,

    /*
     * AXI read descriptor input
     */
    input  wire [AXI_ADDR_WIDTH-1:0]  s_axis_read_desc_addr,
    input  wire [LEN_WIDTH-1:0]       s_axis_read_desc_len,
    input  wire [TAG_WIDTH-1:0]       s_axis_read_desc_tag,
    input  wire [AXIS_ID_WIDTH-1:0]   s_axis_read_desc_id,
    input  wire [AXIS_DEST_WIDTH-1:0] s_axis_read_desc_dest,
    input  wire [AXIS_USER_WIDTH-1:0] s_axis_read_desc_user,
    input  wire                       s_axis_read_desc_valid,
    output wire                       s_axis_read_desc_ready,

    /*
     * AXI read descriptor status output
     */
    output wire [TAG_WIDTH-1:0]       m_axis_read_desc_status_tag,
    output wire [3:0]                 m_axis_read_desc_status_error,
    output wire                       m_axis_read_desc_status_valid,

    /*
     * AXI stream read data output
     */
    output wire [AXIS_DATA_WIDTH-1:0] m_axis_read_data_tdata,
    output wire [AXIS_KEEP_WIDTH-1:0] m_axis_read_data_tkeep,
    output wire                       m_axis_read_data_tvalid,
    input  wire                       m_axis_read_data_tready,
    output wire                       m_axis_read_data_tlast,
    output wire [AXIS_ID_WIDTH-1:0]   m_axis_read_data_tid,
    output wire [AXIS_DEST_WIDTH-1:0] m_axis_read_data_tdest,
    output wire [AXIS_USER_WIDTH-1:0] m_axis_read_data_tuser,

    /*
     * AXI master interface
     */
    output wire [AXI_ID_WIDTH-1:0]    m_axi_arid,
    output wire [AXI_ADDR_WIDTH-1:0]  m_axi_araddr,
    output wire [7:0]                 m_axi_arlen,
    output wire [2:0]                 m_axi_arsize,
    output wire [1:0]                 m_axi_arburst,
    output wire                       m_axi_arlock,
    output wire [3:0]                 m_axi_arcache,
    output wire [2:0]                 m_axi_arprot,
    output wire                       m_axi_arvalid,
    input  wire                       m_axi_arready,
    input  wire [AXI_ID_WIDTH-1:0]    m_axi_rid,
    input  wire [AXI_DATA_WIDTH-1:0]  m_axi_rdata,
    input  wire [1:0]                 m_axi_rresp,
    input  wire                       m_axi_rlast,
    input  wire                       m_axi_rvalid,
    output wire                       m_axi_rready,

    /*
     * Configuration
     */
    input  wire                       enable
);

localparam AXI_BURST_SIZE = $clog2(AXI_STRB_WIDTH);

rd_eng_top_types_pkg::rd_desc_t desc;
rd_eng_top_types_pkg::rd_ar_t   ar;
rd_eng_top_types_pkg::rd_r_t    r;
rd_eng_top_types_pkg::rd_axis_t axis;
rd_eng_top_types_pkg::rd_sts_t  sts;
wire desc_ready;

always_comb begin
    desc = '0;
    desc.addr = s_axis_read_desc_addr;
    desc.len = s_axis_read_desc_len;
    desc.tag = s_axis_read_desc_tag;
    desc.id = s_axis_read_desc_id;
    desc.dest = s_axis_read_desc_dest;
    desc.user = s_axis_read_desc_user;
    r.data = m_axi_rdata;
    r.resp = m_axi_rresp;
end

assign s_axis_read_desc_ready = desc_ready && enable;
assign m_axi_arid = {AXI_ID_WIDTH{1'b0}};
assign m_axi_araddr = ar.addr;
assign m_axi_arlen = ar.len;
assign m_axi_arsize = AXI_BURST_SIZE[2:0];
assign m_axi_arburst = 2'b01;
assign m_axi_arlock = 1'b0;
assign m_axi_arcache = 4'b0011;
assign m_axi_arprot = 3'b010;
assign m_axis_read_data_tdata = axis.data;
assign m_axis_read_data_tkeep = axis.keep;
assign m_axis_read_data_tlast = axis.last;
assign m_axis_read_data_tid = axis.id;
assign m_axis_read_data_tdest = axis.dest;
assign m_axis_read_data_tuser = axis.user;
assign m_axis_read_desc_status_tag = sts.tag;
assign m_axis_read_desc_status_error = sts.error;

rd_eng_top u_eng (
    .clk(clk), .rst(rst),
    .a_desc_valid(s_axis_read_desc_valid && enable), .a_desc_ready(desc_ready), .a_desc_data(desc),
    .a_ar_valid(m_axi_arvalid), .a_ar_ready(m_axi_arready), .a_ar_data(ar),
    .d_r_valid(m_axi_rvalid), .d_r_ready(m_axi_rready), .d_r_data(r),
    .d_axis_valid(m_axis_read_data_tvalid), .d_axis_ready(m_axis_read_data_tready), .d_axis_data(axis),
    .d_sts_valid(m_axis_read_desc_status_valid), .d_sts_ready(1'b1), .d_sts_data(sts)
);

endmodule
